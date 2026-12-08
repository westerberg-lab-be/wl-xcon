"""What `.github/workflows/ci.yml` must keep doing, read as a runner reads it.

Build E's display tests run only on Linux with the `display/` binaries built, and a test that can
skip where it should run reads green. So CI is held to building the workspace, running its own Rust
tests, and running the suite with `WLX_REQUIRE_DISPLAY` set, which turns a missing binary into a
failure (`tests/conftest.py`). The mutation jobs too: `shm` is gated, and a mutant of it must meet
the tests that catch it.

And which wl-xtasks each job reads (2026-12-03): its branch named like the wl-xcon branch under
test, else its main, resolved by one script every such job runs, and that script run here by bash
against a stand-in `git`.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"


def _jobs() -> dict:
    import yaml  # the `contract` extra, which every CI job installs

    return yaml.safe_load(WORKFLOW.read_text())["jobs"]


def _runs(step: dict) -> list[str]:
    """A step's commands, one per line, each prefixed with the directory it runs in."""
    lines, where = [], step.get("working-directory", ".")
    for line in step.get("run", "").splitlines():
        line = line.strip()
        if line.startswith("cd "):
            where = line[3:].strip()
        elif line:
            lines.append(f"{where}: {line}")
    return lines


def _index(steps: list[dict], wanted) -> int | None:
    return next((i for i, step in enumerate(steps) if any(wanted(r) for r in _runs(step))), None)


def _suite_step(steps: list[dict], command: str) -> int | None:
    return _index(steps, lambda r: command in r)


def _requires_display(step: dict) -> bool:
    return str(step.get("env", {}).get("WLX_REQUIRE_DISPLAY", "")) in ("protocol", "1")


def test_ci_builds_the_display_workspace_and_requires_its_tests():
    jobs = _jobs()
    found = []
    for name, job in jobs.items():
        if "ubuntu" not in str(job.get("runs-on", "")):
            continue
        steps = job["steps"]
        build = _index(steps, lambda r: r.startswith("display: cargo build --release"))
        rust_tests = _index(steps, lambda r: r.startswith("display: cargo test"))
        suite = _suite_step(steps, "pytest")
        if build is None or rust_tests is None or suite is None:
            continue
        assert build < suite and rust_tests < suite, f"{name}: the suite runs before the build"
        assert _requires_display(steps[suite]), f"{name}: the suite runs without WLX_REQUIRE_DISPLAY"
        found.append(name)
    assert found, "no Linux job builds display/, runs cargo test there, and the suite after it"


@pytest.mark.parametrize("job", ["mutation", "mutation-full"])
def test_every_mutation_job_builds_the_display_and_requires_its_tests(job):
    steps = _jobs()[job]["steps"]
    build = _index(steps, lambda r: r.startswith("display: cargo build --release"))
    gate = _suite_step(steps, "tools/mutation_gate.py")
    assert build is not None and gate is not None and build < gate, job
    assert _requires_display(steps[gate]), f"{job}: shm's mutants would meet skipped tests"


# ---------------------------------------------------------------------------
# Which wl-xtasks (2026-12-03): the branch named like ours, else its main. A wl-xcon branch
# can need a wl-xtasks change not yet on its main (the setting drawings needed
# `drawings-revision`'s), and a job that read main there would fail for the wrong reason; one
# that read a branch on our `main` would test against work nobody merged.
# ---------------------------------------------------------------------------

XTASKS = "westerberg-lab-be/wl-xtasks"
XTASKS_URL = f"https://github.com/{XTASKS}.git"
BRANCH = "${{ github.head_ref || github.ref_name }}"
RESOLVED = "${{ steps.xtasks.outputs.sha }}"


def _xtasks_steps(steps: list[dict]) -> tuple[dict | None, dict | None]:
    """A job's `xtasks` resolving step and its wl-xtasks checkout, either None if absent."""
    resolve = [s for s in steps if s.get("id") == "xtasks"]
    checkout = [s for s in steps if s.get("with", {}).get("repository") == XTASKS]
    assert len(resolve) <= 1 and len(checkout) <= 1, (resolve, checkout)
    return (resolve or [None])[0], (checkout or [None])[0]


def test_every_job_reading_wl_xtasks_resolves_the_branch_named_like_ours_first():
    """Each job that checks out wl-xtasks either resolves its ref first, with the one script,
    and checks out that SHA, or (the nightly's shards and its map) checks out the SHA the plan resolved
    once. The plan resolves too. No checkout names `main` itself, and the branch reaches the
    script through `env:`, never pasted into it: a pull request's branch name is anyone's text."""
    jobs = _jobs()
    scripts, resolving = set(), []
    for name, job in jobs.items():
        steps = job.get("steps", [])
        resolve, checkout = _xtasks_steps(steps)
        if checkout is not None:
            assert checkout["with"].get("ref") != "main", name
        if resolve is None:
            if checkout is not None:
                # The sweep's shards and the run's one map (ci-savings-2, 2026-12-07) both
                # read the SHA the plan resolved, so the map is of the tree they sweep.
                assert name in ("mutation-full", "mutation-map"), f"{name} checks out wl-xtasks unresolved"
                assert checkout["with"]["ref"] == "${{ needs.nightly-plan.outputs.xtasks }}"
            continue
        resolving.append(name)
        assert resolve["env"] == {"BRANCH": BRANCH}, name
        assert "${{" not in resolve["run"], name
        scripts.add(resolve["run"])
        if checkout is not None:
            assert steps.index(resolve) < steps.index(checkout), name
            assert checkout["with"]["ref"] == RESOLVED, name
    assert sorted(resolving) == ["mutation", "nightly-plan", "test"]
    assert len(scripts) == 1, "the jobs resolve wl-xtasks by different scripts"


def _resolve(tmp_path, branch: str, refs: dict[str, str], fail_on: str = ""):
    """The `xtasks` step's script, run by bash as a runner runs a step (`bash -e`), with
    `BRANCH` set and a stand-in `git` on the PATH that answers `ls-remote --exit-code <url>
    <pattern>` from `refs` (ref name -> SHA, each answered when it ends with the pattern, as
    git's tail match does) and exits 2 when nothing matches, as git does; or, asked for the
    pattern `fail_on`, exits 128, as git does when the remote cannot be read."""
    (script,) = {
        step["run"]
        for job in _jobs().values()
        for step in job.get("steps", [])
        if step.get("id") == "xtasks"
    }
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    table = tmp_path / "refs"
    table.write_text("".join(f"{sha}\t{ref}\n" for ref, sha in refs.items()))
    fake = bin_dir / "git"
    fake.write_text(
        "#!/bin/sh\n"
        f"[ \"$1 $2 $3\" = {shlex.quote(f'ls-remote --exit-code {XTASKS_URL}')} ] || exit 3\n"
        + (f"[ \"$4\" = {shlex.quote(fail_on)} ] && exit 128\n" if fail_on else "")
        + f"out=$(awk -F '\\t' -v p=\"$4\" 'substr($2, length($2) - length(p) + 1) == p' "
        f"{shlex.quote(str(table))})\n"
        '[ -n "$out" ] || exit 2\nprintf \'%s\\n\' "$out"\n'
    )
    fake.chmod(0o755)
    output = tmp_path / "github_output"
    output.write_text("")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(output),
        "BRANCH": branch,
    }
    done = subprocess.run(
        ["bash", "-e", "-c", script], env=env, capture_output=True, text=True, timeout=30,
        cwd=tmp_path,
    )
    return done, output.read_text()


MAIN, DRAWINGS = "1" * 40, "2" * 40


@pytest.mark.parametrize(
    ("branch", "refs", "sha", "says"),
    [
        (
            "drawings",
            {"refs/heads/main": MAIN, "refs/heads/drawings": DRAWINGS},
            DRAWINGS,
            "its branch 'drawings', named like this wl-xcon branch",
        ),
        (
            "main",
            {"refs/heads/main": MAIN, "refs/heads/drawings": DRAWINGS},
            MAIN,
            "its branch 'main', named like this wl-xcon branch",
        ),
        ("feature", {"refs/heads/main": MAIN}, MAIN, "its main, as it has no branch named 'feature'"),
        # git's pattern matches a ref's tail, so `refs/heads/drawings` also finds this one,
        # which is not the branch: only an exact name counts.
        (
            "drawings",
            {"refs/heads/main": MAIN, "refs/heads/old/refs/heads/drawings": DRAWINGS},
            MAIN,
            "its main, as it has no branch named 'drawings'",
        ),
    ],
    ids=["namesake", "on-main", "no-namesake", "tail-match-only"],
)
def test_the_xtasks_step_takes_the_namesake_branch_else_main_and_says_which(
    tmp_path, branch, refs, sha, says
):
    done, written = _resolve(tmp_path, branch, refs)
    assert done.returncode == 0, done.stdout + done.stderr
    assert written.splitlines() == [f"sha={sha}"]
    assert f"wl-xtasks: {sha}, {says}" in done.stdout, done.stdout


@pytest.mark.parametrize(
    ("refs", "fail_on"),
    [
        ({"refs/heads/main": MAIN, "refs/heads/drawings": DRAWINGS}, "refs/heads/drawings"),
        ({"refs/heads/main": MAIN}, "refs/heads/main"),
        ({}, ""),
        ({"refs/heads/main": "main"}, ""),
    ],
    ids=["unreachable-branch", "unreachable-main", "no-main", "not-a-sha"],
)
def test_the_xtasks_step_fails_rather_than_guess(tmp_path, refs, fail_on):
    """A remote that cannot be read is not a remote without the branch: falling back to main
    there would test the wrong tree quietly. Nor is an empty or malformed answer a SHA."""
    done, written = _resolve(tmp_path, "drawings", refs, fail_on=fail_on)
    assert done.returncode != 0, done.stdout
    assert written == ""


def test_the_branch_name_is_data_to_the_xtasks_step(tmp_path):
    """A branch named to break out of a pasted string runs nothing."""
    done, written = _resolve(tmp_path, 'x";touch pwned;"$(touch pwned2)', {"refs/heads/main": MAIN})
    assert done.returncode == 0, done.stderr
    assert written.splitlines() == [f"sha={MAIN}"]
    assert not (tmp_path / "pwned").exists() and not (tmp_path / "pwned2").exists()
