#!/usr/bin/env python3
"""Has a full sweep already passed this exact tree and these neighbors?

    python3 tools/sweep_passed.py OWNER/REPO TREE PREPROC XTASKS [DAYS]

Prints `true` (and the run, on stderr) when some run of `ci.yml`, a nightly or a hand dispatch, within the last DAYS
days (default 7) has a `mutation-full-passed` job named for these three: `mutation-full-passed-
TREE-PREPROC-XTASKS`, the name the workflow gives that job (its `name:`), which runs only after
every shard of that run's sweep succeeded. TREE is `git rev-parse HEAD^{tree}` of the commit the
sweep swept, so a merge whose tree equals a branch tip already swept counts, and a rebased or
re-merged commit with the same files does too; a tree that differs by one byte does not.

It fails closed: any error (the API, a bad argument, a rate limit) exits non-zero and prints
nothing, and the workflow then sweeps. Only an exact, successful match prints `true`.
"""

from __future__ import annotations

import datetime
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_usage  # noqa: E402  (the same paged, retried `gh api` reader)

EVENTS = ("schedule", "workflow_dispatch")
SHA = re.compile(r"[0-9a-f]{40}")


def job_name(tree: str, preproc: str, xtasks: str) -> str:
    for part in (tree, preproc, xtasks):
        if not SHA.fullmatch(part):
            raise ValueError(f"not a 40-hex SHA: {part!r}")
    return f"mutation-full-passed-{tree}-{preproc}-{xtasks}"


def passed(fetch, repo: str, name: str, since: str) -> str | None:
    """The id of a run since `since` (a date) with a successful job called `name`, or None."""
    runs, _ = ci_usage._pages(
        fetch, f"repos/{repo}/actions/workflows/ci.yml/runs?status=completed&created=>={since}",
        "workflow_runs",
    )
    for run in runs:
        if run["event"] not in EVENTS:
            continue
        jobs, _ = ci_usage._pages(fetch, f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest", "jobs")
        if any(j["name"] == name and j["conclusion"] == "success" for j in jobs):
            return str(run["id"])
    return None


def main(argv: list[str]) -> int:
    if len(argv) not in (4, 5):
        print(__doc__, file=sys.stderr)
        return 2
    repo, tree, preproc, xtasks = argv[:4]
    days = int(argv[4]) if len(argv) == 5 else 7
    name = job_name(tree, preproc, xtasks)
    since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    found = passed(ci_usage.gh_api, repo, name, since)
    if found:
        print(f"run {found} swept this tree and these neighbors", file=sys.stderr)
        print("true")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
