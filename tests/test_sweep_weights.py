"""`tools/sweep_weights.py`: each mutant's seconds in a full sweep's log, in restored-suite runs.

The weights decide where the nightly's shards are cut (`tools/mutation_gate.py`'s
`--by-time`), so a misread log moves every boundary after it. These hold the reading
to a log written the way GitHub serves one.
"""

from __future__ import annotations

import importlib.util
import json
import statistics
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[1] / "tools" / "sweep_weights.py"
_SPEC = importlib.util.spec_from_file_location("wlx_sweep_weights", _TOOL)
weights = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(weights)


def _log(*lines: tuple[str, str]) -> str:
    """A job's log: each line `<timestamp>Z <text>`, seven fractional digits as GitHub
    writes them, a byte-order mark on the first."""
    return "﻿" + "".join(f"2026-12-01T{at}.1234567Z {text}\n" for at, text in lines)


#: A shard as sweep 50622833657 printed one: given the run's map, so no map line of its
#: own; each module's `restored:` line left to the caller; the gate's restored suite last.
_SHARD = _log(
    ("10:00:00", "Current runner version: '2.338.2'"),
    ("10:00:10", "map: .mutation-map/map.json, built from this tree by this run's map job"),
    ("10:00:11", "=== check (--all --only a,b --map .mutation-map/map.json wl_xcon/check.py) ==="),
    ("10:00:12", "baseline: 8815 passed in 3072.08s (the map's run, under coverage, 3081s)"),
    ("10:10:12", "  caught    a                                [selected 9 of 9160] 3 failed"),
    ("10:10:24", "  SURVIVED  b                                [full] 9000 passed"),
    ("10:10:24", "restored: left to the caller (--map)"),
    ("10:10:25", "=== link (--all --only c --map .mutation-map/map.json wl_xcon/link.py) ==="),
    ("10:10:26", "baseline: 8815 passed in 3072.08s (the map's run, under coverage, 3081s)"),
    ("10:10:56", "  TIMED OUT c                                timed out after 6162s"),
    ("10:10:56", "restored: left to the caller (--map)"),
    ("10:31:00", "=== restored (--restored) ==="),
    ("10:56:00", "restored: 9159 passed, 345 skipped in 1499.00s (0:24:59)"),
    ("10:56:01", "mutation gate passed: 2 module(s)"),
)


def _shard(restored: str | None, *mutants: tuple[str, str]) -> str:
    """One module's shard: its baseline at 10:00:00, then each `(time, function)` caught,
    then, given `restored` (the time its line printed), the gate's restored suite, its
    banner at 11:00:00. Without it, the log of a job cancelled before its restored suite."""
    lines = [
        ("09:59:59", "=== check (--all --only f --map .mutation-map/map.json wl_xcon/check.py) ==="),
        ("10:00:00", "baseline: 8815 passed in 3072.08s (the map's run, under coverage, 3081s)"),
    ]
    lines += [(at, f"  caught    {name}                                3 failed") for at, name in mutants]
    lines.append(("10:59:59", "restored: left to the caller (--map)"))
    if restored is not None:
        lines += [("11:00:00", "=== restored (--restored) ==="), (restored, "restored: 9159 passed")]
    return _log(*lines)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_each_mutant_is_timed_from_the_line_before_it_and_named_by_its_module():
    _, seen = weights.observations(_SHARD)
    assert seen == [("check.a", 600.0), ("check.b", 12.0), ("link.c", 30.0)]


def test_the_restored_suite_is_timed_from_its_banner_to_its_line():
    """The gate's restored suite, not a module's `restored: left to the caller` line
    before it, which prints in every module of a shard given its run's map."""
    assert weights.observations(_SHARD)[0] == 1500.0
    cancelled = _SHARD.split("=== restored (--restored) ===")[0]
    assert weights.observations(cancelled)[0] is None


def test_a_banner_stamped_late_is_timed_by_pytests_own_clock():
    """GitHub stamps a line when it reaches the log: sweep 47513514864's shard 18 has its
    banner and its summary both at 03:29:30, a span of 0.000075 s for a 1349.78 s suite."""
    late = _log(
        ("03:06:59", "  quick and full disagree: 0"),
        ("03:29:30", "=== restored (--restored) ==="),
        ("03:29:30", "restored: 7277 passed, 317 skipped, 143 deselected in 1349.78s (0:22:29)"),
    )
    assert weights.observations(late)[0] == 1349.78


def test_weights_are_restored_suite_runs_averaged_over_the_logs_that_timed_them(tmp_path):
    # Restored 1500 s and 1000 s; `f` 150 s on the first runner and 50 s on the second.
    first = _write(tmp_path / "sweep-1" / "s4.log", _shard("11:25:00", ("10:02:30", "f")))
    second = _write(tmp_path / "sweep-2" / "s4.log", _shard("11:16:40", ("10:00:50", "f")))
    out = tmp_path / "out"

    assert weights.main([str(out), str(first), str(second)]) == 0

    written = json.loads((out / "weights.json").read_text())
    assert written["weights"] == {"check.f": round(statistics.mean([0.1, 0.05]), 4)}
    assert written["unit"] == (
        "restored-suite runs: a mutant's seconds over its job's restored suite seconds"
    )
    rows = (out / "observations.tsv").read_text().splitlines()
    assert rows == [
        "log\trestored_seconds\tcalibration\tfunction\tseconds",
        "sweep-1/s4.log\t1500.0\town\tcheck.f\t150.0",
        "sweep-2/s4.log\t1000.0\town\tcheck.f\t50.0",
    ]


def test_a_log_with_no_restored_suite_is_scaled_by_the_others_median(tmp_path):
    """A shard cancelled at six hours prints no restored suite, and its judged mutants are
    still the only times some functions have: they take the median of the others'."""
    logs = [
        _write(tmp_path / "sweep" / "s1.log", _shard("11:16:40", ("10:00:10", "a"))),
        _write(tmp_path / "sweep" / "s2.log", _shard("11:20:00", ("10:00:10", "b"))),
        _write(tmp_path / "sweep" / "s3.log", _shard("11:33:20", ("10:00:10", "c"))),
        _write(tmp_path / "sweep" / "s18.log", _shard(None, ("10:10:00", "g"))),
    ]

    rows, weighed = weights.weigh(logs)

    assert weighed.get("check.g") == 0.5
    assert [row for row in rows if row[0] == "sweep/s18.log"] == [
        ("sweep/s18.log", 1200.0, "median", "check.g", 600.0)
    ]
    assert {row[2] for row in rows if row[0] != "sweep/s18.log"} == {"own"}


def test_no_log_with_a_restored_suite_is_refused(tmp_path):
    log = _write(tmp_path / "sweep" / "s18.log", _shard(None, ("10:10:00", "g")))
    out = tmp_path / "out"

    with pytest.raises(SystemExit, match="restored suite"):
        weights.main([str(out), str(log)])
    assert not out.exists()


def test_fixed_is_each_closed_jobs_time_outside_its_restored_suite_and_mutants(tmp_path):
    """A job's time is its fixed part plus (1 + its mutants' restored-suite runs) times
    its restored suite: the four-hour bound's model, its fixed part read here."""
    rows = [
        ("sweep/s1.log", 1000.0, "own", "check.a", 5000.0),
        ("sweep/s1.log", 1000.0, "own", "check.b", 2500.0),
        ("sweep/s18.log", 1200.0, "median", "check.g", 600.0),
    ]
    jobs = [("sweep/s1.log", 10_000.0), ("sweep/s18.log", 21_600.0)]

    assert weights.fixed(jobs, rows) == [("sweep/s1.log", 10_000.0, 1000.0, 7.5, 1500.0)]


def test_the_jobs_file_is_read_by_shard_number_not_by_order(tmp_path):
    """`s10.log` sorts before `s2.log`, and the jobs API lists jobs in no shard order: a
    job is matched to its log by its `K` alone. The cancelled job is left out (`fixed`)."""
    two = _write(tmp_path / "sweep" / "s2.log", _shard("11:16:40", ("10:00:10", "a")))
    ten = _write(tmp_path / "sweep" / "s10.log", _shard("11:33:20", ("10:00:20", "b")))
    cancelled = _write(tmp_path / "sweep" / "s18.log", _shard(None, ("10:10:00", "g")))
    jobs = _write(
        tmp_path / "jobs.tsv",
        "name\tconclusion\tstarted_at\tcompleted_at\tseconds\n"
        "mutation-map\tsuccess\t2026-12-01T09:00:00Z\t2026-12-01T09:50:00Z\t3000\n"
        "mutation-full (2)\tsuccess\t2026-12-01T09:59:00Z\t2026-12-01T11:17:40Z\t4720\n"
        "mutation-full (18)\tcancelled\t2026-12-01T09:59:00Z\t2026-12-01T15:59:00Z\t21600\n"
        "mutation-full (10)\tsuccess\t2026-12-01T09:59:00Z\t2026-12-01T11:34:40Z\t5740\n",
    )
    out = tmp_path / "out"

    assert weights.main([str(out), str(two), str(ten), str(cancelled), "--jobs", str(jobs)]) == 0

    assert (out / "fixed.tsv").read_text().splitlines() == [
        "log\tjob_seconds\trestored_seconds\tweights\tfixed_seconds",
        "sweep/s2.log\t4720.0\t1000.0\t0.0100\t3710.0",
        "sweep/s10.log\t5740.0\t2000.0\t0.0100\t3720.0",
    ]
