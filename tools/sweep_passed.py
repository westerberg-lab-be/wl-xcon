#!/usr/bin/env python3
"""Has a sweep already passed what this run would sweep?

    python3 tools/sweep_passed.py OWNER/REPO TREE PREPROC XTASKS [DAYS]
    python3 tools/sweep_passed.py --push OWNER/REPO TREE BEFORE [DAYS]

Prints `true` (and the run, on stderr) when a completed run of `ci.yml`, a scheduled one or a
hand dispatch, created within the last DAYS days (default 7), has a successful job named for it.
That job runs only after every shard of the run's sweep succeeded, and its name says what passed:
`mutation-full-passed-TREE-PREPROC-XTASKS` for a full sweep, `mutation-branch-passed-...` for a
branch's, which sweeps only what the branch changed. TREE is `git rev-parse HEAD^{tree}` of the
commit the sweep swept, so a merge whose tree equals a branch tip already swept counts; a tree
that differs by one byte does not.

**The first form is the monthly full sweep's question**: a full pass of this tree and these two
neighbor heads. A branch's pass never answers it.

**`--push` is a push to `main`'s question** (since 2026-12-24): were the functions this push
changed already judged? Yes when a full sweep passed this tree, or when a branch's sweep did and
the tip it swept already held BEFORE, the `main` this push replaced: then the sweep's range covers
the push's. Without that second condition a revert, whose tree is an older merge's, would match
that merge's sweep, which never judged what the revert changes. The neighbors' heads are not
compared: a push's gate selects by this repository's diff alone, so a neighbor's change never
made it judge anything, and a paired wl-xtasks merge gives its `main` a new head for the same
files. The push's own `test` job runs the whole suite against the neighbors as they are, and the
monthly full sweep judges every function against them.

It fails closed: any error (the API, a bad argument, a rate limit) exits non-zero and prints
nothing, and the workflow then sweeps. Only an exact, successful match prints `true`.
"""

from __future__ import annotations

import datetime
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_usage  # noqa: E402  (the same paged, retried `gh api` reader)

EVENTS = ("schedule", "workflow_dispatch")
SHA = re.compile(r"[0-9a-f]{40}")


def _sha(value: str) -> str:
    if not SHA.fullmatch(value):
        raise ValueError(f"not a 40-hex SHA: {value!r}")
    return value


def job_name(tree: str, preproc: str, xtasks: str) -> str:
    return f"mutation-full-passed-{_sha(tree)}-{_sha(preproc)}-{_sha(xtasks)}"


def _find(fetch, repo: str, since: str, counts: Callable[[dict, str], bool]) -> str | None:
    """The id of a sweep's run since `since` (a date) with a successful job whose name `counts`
    accepts for that run, or None."""
    runs, _ = ci_usage._pages(
        fetch, f"repos/{repo}/actions/workflows/ci.yml/runs?status=completed&created=>={since}",
        "workflow_runs",
    )
    for run in runs:
        if run["event"] not in EVENTS:
            continue
        jobs, _ = ci_usage._pages(fetch, f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest", "jobs")
        if any(j["conclusion"] == "success" and counts(run, j["name"]) for j in jobs):
            return str(run["id"])
    return None


def passed(fetch, repo: str, name: str, since: str) -> str | None:
    """The id of a run since `since` with a successful job called `name`, or None."""
    return _find(fetch, repo, since, lambda run, job: job == name)


def judged(
    fetch, repo: str, tree: str, before: str, since: str, holds: Callable[[str, str], bool]
) -> str | None:
    """The id of a run whose sweep judged what a push from `before` to `tree` changed, or None:
    a full pass of `tree`, or a branch's by a tip that `holds` `before`."""
    full = f"mutation-full-passed-{_sha(tree)}-"
    branch = f"mutation-branch-passed-{_sha(tree)}-"
    _sha(before)
    return _find(fetch, repo, since, lambda run, job: job.startswith(full) or (
        job.startswith(branch) and holds(before, run["head_sha"])))


def in_history(commit: str, tip: str) -> bool:
    """Whether `commit` is `tip` or an ancestor of it; False when git does not know either."""
    return subprocess.run(
        ["git", "merge-base", "--is-ancestor", commit, tip], capture_output=True
    ).returncode == 0


def main(argv: list[str]) -> int:
    push = argv[:1] == ["--push"]
    args, wanted = (argv[1:], 3) if push else (argv, 4)
    if len(args) not in (wanted, wanted + 1):
        print(__doc__, file=sys.stderr)
        return 2
    days = int(args[wanted]) if len(args) > wanted else 7
    since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    if push:
        repo, tree, before = args[:3]
        found = judged(ci_usage.gh_api, repo, tree, before, since, in_history)
    else:
        repo, tree, preproc, xtasks = args[:4]
        found = passed(ci_usage.gh_api, repo, job_name(tree, preproc, xtasks), since)
    if found:
        print(f"run {found} already swept this", file=sys.stderr)
        print("true")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
