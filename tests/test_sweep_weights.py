"""`tools/sweep_weights.py`: each mutant's seconds in a full sweep's log, in map-runs.

The weights decide where the nightly's shards are cut (`tools/mutation_gate.py`'s
`--by-time`), so a misread log moves every boundary after it. These hold the reading
to a log written the way GitHub serves one.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_TOOL = Path(__file__).resolve().parents[1] / "tools" / "sweep_weights.py"
_SPEC = importlib.util.spec_from_file_location("wlx_sweep_weights", _TOOL)
weights = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(weights)


def _log(*lines: tuple[str, str]) -> str:
    """A job's log: each line `<timestamp>Z <text>`, seven fractional digits as GitHub
    writes them, a byte-order mark on the first."""
    return "﻿" + "".join(f"2026-12-01T{at}.1234567Z {text}\n" for at, text in lines)


_SHARD = _log(
    ("10:00:00", "Current runner version: '2.338.2'"),
    ("10:00:10", "=== map (--build-map /tmp/x/map.json) ==="),
    ("10:20:10", "map: 7096 tests, 2053 of 2053 functions reached by a test, built in 1200s (...)"),
    ("10:20:11", "=== check (--all --only a,b --map /tmp/x/map.json wl_xcon/check.py) ==="),
    ("10:20:12", "baseline: 6912 passed in 1199.0s (the map's run, under coverage, 1200s)"),
    ("10:30:12", "  caught    a                                [selected 9 of 7096] 2 failed"),
    ("10:30:24", "  SURVIVED  b                                [full] 7000 passed"),
    ("10:30:25", "=== link (--all --only c --map /tmp/x/map.json wl_xcon/link.py) ==="),
    ("10:30:26", "baseline: 6912 passed in 1199.0s (the map's run, under coverage, 1200s)"),
    ("10:30:56", "  TIMED OUT c                                timed out after 2400s"),
    ("10:31:00", "=== restored (--restored) ==="),
)


def test_each_mutant_is_timed_from_the_line_before_it_and_named_by_its_module():
    map_seconds, seen = weights.observations(_SHARD)
    assert map_seconds == 1200
    assert seen == [("check.a", 600.0), ("check.b", 12.0), ("link.c", 30.0)]


def test_a_log_with_no_map_gives_nothing_and_a_mutant_before_a_baseline_is_not_timed():
    unmapped = _log(
        ("10:00:00", "=== check (--all --only a wl_xcon/check.py) ==="),
        ("10:00:05", "  caught    a                                1 failed"),
        ("10:05:00", "baseline: 6912 passed in 290.0s"),
        ("10:06:00", "  caught    b                                1 failed"),
    )
    assert weights.observations(unmapped) == (None, [("check.b", 60.0)])


def test_weights_are_map_runs_averaged_over_the_logs_that_timed_them(tmp_path):
    first = tmp_path / "sweep-1" / "s4.log"
    second = tmp_path / "sweep-2" / "s4.log"
    cancelled = tmp_path / "sweep-2" / "s5.log"
    first.parent.mkdir()
    second.parent.mkdir()
    first.write_text(_SHARD, encoding="utf-8")
    # A runner twice as slow: its map takes twice as long, and `a` three times (0.75).
    second.write_text(
        _log(
            ("10:00:00", "map: 7096 tests, built in 2400s (...)"),
            ("10:00:01", "=== check (--all --only a wl_xcon/check.py) ==="),
            ("10:00:02", "baseline: 6912 passed (the map's run, under coverage, 2400s)"),
            ("10:30:02", "  caught    a                                2 failed"),
        ),
        encoding="utf-8",
    )
    # A job under MAP_FROM: its modules' own baselines and verdicts, but no map to weigh by.
    cancelled.write_text(
        _log(
            ("10:00:00", "=== check (--all --only a wl_xcon/check.py) ==="),
            ("10:05:00", "baseline: 6912 passed in 290.0s"),
            ("10:06:00", "  caught    a                                1 failed"),
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"

    assert weights.main([str(out), str(first), str(second), str(cancelled)]) == 0

    written = json.loads((out / "weights.json").read_text())
    assert written["weights"] == {"check.a": 0.625, "check.b": 0.01, "link.c": 0.025}
    assert written["logs"] == ["sweep-1/s4.log", "sweep-2/s4.log"]
    rows = (out / "observations.tsv").read_text().splitlines()
    assert rows[0] == "log\tmap_seconds\tfunction\tseconds"
    assert rows[1:] == [
        "sweep-1/s4.log\t1200\tcheck.a\t600.0",
        "sweep-1/s4.log\t1200\tcheck.b\t12.0",
        "sweep-1/s4.log\t1200\tlink.c\t30.0",
        "sweep-2/s4.log\t2400\tcheck.a\t1800.0",
    ]
