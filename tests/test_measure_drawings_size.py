"""`tools/measure_drawings_size.py` (the setting drawings plan's Task 5): the tool writes both
setups' sizes and timings and a verdict by Call 2's rule. The numbers it finds are what it exists to
find out, committed under `docs/measurements/`; what is tested is that it measures what it says.
Engine test material: no number here is a timing claim."""

from __future__ import annotations

import csv
import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "wlx_measure_drawings_size", ROOT / "tools" / "measure_drawings_size.py")
tool = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(tool)


def _needs_xtasks():
    if tool.xtasks() is None:
        if os.environ.get("WLX_REQUIRE_XTASKS") == "1":  # pragma: no cover - CI's
            pytest.fail("WLX_REQUIRE_XTASKS=1 but no wl-xtasks checkout holding "
                        "tasks/popout_search.py was found")
        pytest.skip("no wl-xtasks checkout holding tasks/popout_search.py")


def test_the_tool_writes_both_setups_and_a_verdict(tmp_path):
    _needs_xtasks()
    assert tool.main(["--out", str(tmp_path), "--repeats", "3"]) == 0

    sizes = list(csv.DictReader((tmp_path / "sizes.csv").read_text().splitlines()))
    for setup in tool.SETUPS:
        got = {r["measure"]: int(r["bytes"]) for r in sizes if r["setup"] == setup}
        assert set(got) == {"description", "frame_without", "frame_with"}
        assert got["description"] > 0
        assert got["frame_with"] > got["frame_without"] > 0
        # Less the nil `drawings` holds in the frame without one (`Telemetry.drawings`, Task 6).
        assert got["frame_with"] >= got["frame_without"] + got["description"] - 1

    timings = list(csv.DictReader((tmp_path / "timings.csv").read_text().splitlines()))
    assert {(r["setup"], r["variant"]) for r in timings} == {
        (s, v) for s in tool.SETUPS for v in ("without", "with")}
    assert len(timings) == 3 * len(tool.SETUPS) * 2
    assert all(int(r["ns"]) > 0 for r in timings)

    summary = (tmp_path / "summary.txt").read_text()
    assert "65536" in summary and "1 ms" in summary
    assert any(l in ("verdict: every-frame", "verdict: key-and-fetch")
               for l in summary.splitlines())
    for setup in tool.SETUPS:
        assert any(l.startswith(f"{setup} | ") for l in summary.splitlines())
    assert "commit: " in summary and "machine: " in summary
    assert (tmp_path / "measure_drawings_size.py").is_file()

    # `drawings.describe` itself, timed as the run's first boundary makes it (the whole-build
    # review's M7), `repeats` times in each setup.
    described = list(csv.DictReader((tmp_path / "describe.csv").read_text().splitlines()))
    assert sorted(r["setup"] for r in described) == sorted(list(tool.SETUPS) * 3)
    assert all(int(r["ns"]) > 0 for r in described)
    for setup in tool.SETUPS:
        (line,) = [l for l in summary.splitlines() if l.startswith(f"describe | {setup} | ")]
        assert len(line.split(" | ")) == 5


def _found(setup_bytes, adds_s):
    return {s: {"description": setup_bytes, "added_p99_s": adds_s} for s in tool.SETUPS}


def test_the_verdict_is_every_frame_only_when_both_setups_pass_both_limits():
    """Call 2's rule: both limits, both setups; one failing makes it key-and-fetch."""
    assert tool.verdict(_found(65_536, 0.001)) == "every-frame"
    assert tool.verdict(_found(65_537, 0.0)) == "key-and-fetch"
    assert tool.verdict(_found(100, 0.0011)) == "key-and-fetch"
    mixed = _found(100, 0.0)
    mixed[tool.SETUPS[1]]["added_p99_s"] = 0.002
    assert tool.verdict(mixed) == "key-and-fetch"
