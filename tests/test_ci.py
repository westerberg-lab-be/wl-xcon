"""What `.github/workflows/ci.yml` must keep doing, read as a runner reads it.

Build E's display tests run only on Linux with the `display/` binaries built, and a test that can
skip where it should run reads green. So CI is held to building the workspace, running its own Rust
tests, and running the suite with `WLX_REQUIRE_DISPLAY` set, which turns a missing binary into a
failure (`tests/conftest.py`). The mutation jobs too: `shm` is gated, and a mutant of it must meet
the tests that catch it.
"""

from __future__ import annotations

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
