#!/usr/bin/env python3
"""Sum GitHub Actions job-hours by event and job, for a date range.

    python3 tools/ci_usage.py OWNER/REPO SINCE UNTIL [--markdown]

`SINCE` and `UNTIL` are dates (YYYY-MM-DD), both inclusive, in UTC (GitHub's day). Runs are
listed a day at a time (`repos/OWNER/REPO/actions/runs?created=DAY`, whose search-style
listing stops at 1000 results, so a day with more says so and the total is a lower bound),
then each run's jobs (`.../runs/ID/jobs?filter=all`, every attempt). A job that was skipped,
or never started or finished, adds nothing; a matrix job's name loses its ` (shard)` tail, so
`mutation-full (12)` counts as `mutation-full`. A job's hours are its `completed_at` less its
`started_at`: the runner time the plan's limit counts, not the queue wait.

Calls go through `gh api`, retried with a pause on a transient 5xx answer. The table is the
only thing the numbers rest on (CLAUDE.md: no throughput claim without a script's measurement).
"""

from __future__ import annotations

import collections
import datetime
import json
import re
import subprocess
import sys
import time
from typing import Callable

RETRIES = 4
PAUSE = 5.0
LIST_LIMIT = 1000

Fetch = Callable[[str], dict]


def gh_api(path: str, *, sleep: Callable[[float], None] = time.sleep) -> dict:
    """One `gh api` GET, retried when the answer is a 5xx; any other failure raises."""
    for attempt in range(RETRIES + 1):
        done = subprocess.run(["gh", "api", path], capture_output=True, text=True)
        if done.returncode == 0:
            return json.loads(done.stdout)
        transient = re.search(r"HTTP 5\d\d", done.stderr) is not None
        if not transient or attempt == RETRIES:
            raise RuntimeError(f"gh api {path} failed: {done.stderr.strip()}")
        sleep(PAUSE * (attempt + 1))
    raise AssertionError("unreachable")


def _pages(fetch: Fetch, path: str, key: str) -> tuple[list[dict], int]:
    """Every item under `key` across the pages of `path`, and the listing's total_count."""
    items: list[dict] = []
    total = 0
    sep = "&" if "?" in path else "?"
    page = 1
    while True:
        got = fetch(f"{path}{sep}per_page=100&page={page}")
        total = got.get("total_count", total)
        batch = got.get(key, [])
        items += batch
        if len(batch) < 100:
            return items, total
        page += 1


def days(since: str, until: str) -> list[str]:
    first = datetime.date.fromisoformat(since)
    last = datetime.date.fromisoformat(until)
    if last < first:
        raise ValueError(f"{until} is before {since}")
    return [(first + datetime.timedelta(d)).isoformat() for d in range((last - first).days + 1)]


def job_name(name: str) -> str:
    """A matrix job's name without its ` (shard)` tail."""
    return re.sub(r"\s*\(.*\)$", "", name)


def job_hours(job: dict) -> float | None:
    """A job's runner hours, or None for one that was skipped or has no start or end."""
    if job.get("conclusion") == "skipped":
        return None
    start, end = job.get("started_at"), job.get("completed_at")
    if not start or not end:
        return None
    parse = lambda s: datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return max((parse(end) - parse(start)).total_seconds(), 0.0) / 3600


def tally(jobs_by_run: list[tuple[str, list[dict]]]) -> dict[tuple[str, str], tuple[int, float]]:
    """`{(event, job): (jobs, hours)}` from `(event, jobs)` per run."""
    out: dict[tuple[str, str], list[float]] = collections.defaultdict(lambda: [0, 0.0])
    for event, jobs in jobs_by_run:
        for job in jobs:
            hours = job_hours(job)
            if hours is None:
                continue
            cell = out[(event, job_name(job["name"]))]
            cell[0] += 1
            cell[1] += hours
    return {k: (int(v[0]), v[1]) for k, v in out.items()}


def collect(fetch: Fetch, repo: str, since: str, until: str):
    """The tally for `repo`'s runs created from `since` to `until`, and the notes to print."""
    notes: list[str] = []
    runs: list[dict] = []
    for day in days(since, until):
        got, total = _pages(fetch, f"repos/{repo}/actions/runs?created={day}", "workflow_runs")
        if total > LIST_LIMIT:
            notes.append(f"{day}: {total} runs, the listing returns at most {LIST_LIMIT}: a lower bound")
        runs += got
    jobs_by_run = []
    for run in runs:
        jobs, _ = _pages(fetch, f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=all", "jobs")
        jobs_by_run.append((run["event"], jobs))
    return tally(jobs_by_run), len(runs), notes


def table(cells: dict[tuple[str, str], tuple[int, float]]) -> list[tuple[str, str, int, float, float]]:
    """Rows `(event, job, jobs, hours, share)`, the largest first."""
    total = sum(h for _, h in cells.values()) or 1.0
    rows = [(e, j, n, h, h / total) for (e, j), (n, h) in cells.items()]
    return sorted(rows, key=lambda r: (-r[3], r[0], r[1]))


def by_event(cells: dict[tuple[str, str], tuple[int, float]]) -> dict[str, float]:
    out: dict[str, float] = collections.defaultdict(float)
    for (event, _), (_, hours) in cells.items():
        out[event] += hours
    return dict(out)


def markdown(cells, runs: int, repo: str, since: str, until: str, notes: list[str]) -> str:
    rows = table(cells)
    total = sum(r[3] for r in rows)
    lines = [
        f"{repo}, runs created {since} to {until} (UTC): {runs} runs, {total:,.0f} job-hours.",
        "",
        "| Event | Job | Jobs | Job-hours | Share |",
        "|---|---|---:|---:|---:|",
    ]
    lines += [f"| {e} | {j} | {n} | {h:,.1f} | {s:.0%} |" for e, j, n, h, s in rows]
    lines += ["", "| Event | Job-hours | Share |", "|---|---:|---:|"]
    lines += [
        f"| {e} | {h:,.1f} | {h / (total or 1):.0%} |"
        for e, h in sorted(by_event(cells).items(), key=lambda kv: -kv[1])
    ]
    lines += [f"\nNote: {n}" for n in notes]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4) or (len(argv) == 4 and argv[3] != "--markdown"):
        print(__doc__, file=sys.stderr)
        return 2
    repo, since, until = argv[:3]
    cells, runs, notes = collect(gh_api, repo, since, until)
    print(markdown(cells, runs, repo, since, until, notes), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
