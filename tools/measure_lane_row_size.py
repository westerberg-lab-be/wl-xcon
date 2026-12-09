#!/usr/bin/env python3
"""How many bytes a kiosk lane's refused record adds to the kiosk's session log, per trial (the kiosk
plan's Task 15b; the PI, 2026-12-09, asked in the UI: "Keep going, rebuild later").

CLAUDE.md: no size claim without a measurement. A lane whose own file refuses a row goes on, and
the row, and every later row of that file, is carried on the session log as a `lane_row` row
(`kiosk._LaneFiles`), so the session log grows by those rows while the file is behind. This tool
runs a simulated kiosk day (`tests/_cage.py`, the real `Kiosk` and `Service`) in which `ab01` runs
`--trials` trials, `cd02` one after every fifth of them, and measures, for each of `ab01`'s trials,
the bytes of the `lane_row` rows that trial and the boundary after it added to `session.jsonl` --
each row as written, newline included -- beside the bytes the same rows take in ab01's own files.
A trial's rows are whatever the kiosk writes for it: its trial line, and the gap row it owes when
time passed since its last trial ended (`record.Gap`). Two scenarios:

    trials   ab01's `trials.jsonl` alone refused (its trial lines and gap rows);
    all      every one of ab01's lane files refused (`record.LANE_FILES`).

Per scenario: the median, the 99th percentile (nearest rank, rounded up) and the largest bytes a
trial added, the median of its rows in the files, and the total. A trial's size depends on its task
and settings: this is the reference touch task (`tests/fixtures/touch_task.py`) on the simulated
cage, not a real task's day.

    cd <tree> && python3 tools/measure_lane_row_size.py \\
        --out docs/measurements/dev-machine/2026-12-09-lane-row-size
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve()
#: The tree this file is in, which is the tree it measures.
TREE = HERE.parents[1]
sys.path.insert(0, str(TREE))
sys.path.insert(0, str(TREE / "tests"))

TRIALS = 100
SCENARIOS = ("trials", "all")


def _p99(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.99 * len(ordered)) - 1)]


def _log_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def measure(scenario: str, trials: int, root: Path) -> list[dict]:
    """One simulated day of `scenario`; a row per trial of `ab01`'s: its number, the `lane_row` rows
    it added to the session log and their bytes there, and the same rows' bytes in its files."""
    if Path.cwd().resolve() != TREE:
        raise SystemExit(f"run from the root of the tree this measures: cd {TREE}")
    from test_kiosk_doses import _lanes, _opened
    from wl_xcon import hostclock, kiosk, record

    refused = (record.TRIALS,) if scenario == "trials" else record.LANE_FILES
    opened = record._opened

    def opening(path, mode):
        path = Path(path)
        if (path.parent.parent.name == "ab01" and str(path).startswith(str(root))
                and any(path.name == name or path.name.startswith(f".{name}.")
                        for name in refused)):
            raise PermissionError(13, "Permission denied", str(path))
        return opened(path, mode)

    # The simulated host clock the suite reads (`tests/conftest.py`'s `_host_clock`): a kiosk opens
    # only on a synchronized one, and no row measured here depends on this computer's.
    seams = (hostclock.for_row, hostclock.for_warning)
    hostclock.for_row = lambda _kind, read_at: hostclock.Reading("test", True, None, None, read_at)
    hostclock.for_warning = lambda read_at: hostclock.Reading("test", True, None, None, read_at)
    record._opened = opening
    try:
        cage, service = _opened(root)
        _lanes(service, cage, "ab01", "cd02")
        log = cage.sessions / service.kiosk.session_id / "kiosk" / kiosk.SESSION_LOG
        rows = []
        for trial in range(1, trials + 1):
            before = len(_log_lines(log))
            assert service.kiosk.turn("ab01", kiosk.Binding("ab01", "camera", None))
            service.kiosk.step()
            added = [line for line in _log_lines(log)[before:]
                     if json.loads(line)["kind"] == record.LANE_ROW]
            carried = [json.loads(line) for line in added]
            rows.append({
                "scenario": scenario, "trial": trial, "lane_rows": len(added),
                "log_bytes": sum(len((line + "\n").encode("utf-8")) for line in added),
                "file_bytes": sum(len((record.line_of(row["file"], row["row"]) + "\n")
                                      .encode("utf-8")) for row in carried),
            })
            if trial % 5 == 0:
                assert service.kiosk.turn("cd02", kiosk.Binding("cd02", "camera", None))
                service.kiosk.step()
        if service.kiosk.lanes["ab01"].state != kiosk.RUNNING:
            raise SystemExit(f"{scenario}: ab01's lane stopped; the measurement is void")
        return rows
    finally:
        record._opened = opened
        hostclock.for_row, hostclock.for_warning = seams


def found_of(rows: list[dict]) -> dict:
    found = {}
    for scenario in SCENARIOS:
        mine = [row for row in rows if row["scenario"] == scenario]
        added = [row["log_bytes"] for row in mine]
        found[scenario] = {
            "trials": len(mine), "median": statistics.median(added), "p99": _p99(added),
            "max": max(added), "total": sum(added),
            "file_median": statistics.median(row["file_bytes"] for row in mine),
            "rows_median": statistics.median(row["lane_rows"] for row in mine),
        }
    return found


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=TREE, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summary_text(found: dict, *, started: str, finished: str) -> str:
    lines = [
        "A kiosk lane's refused record on the session log: bytes of lane_row rows per trial of ab01's",
        "(the reference touch task on the simulated cage; cd02 one trial after every fifth)",
        "",
        "scenario | trials | lane_row rows per trial (median) | bytes per trial median | p99 | max | "
        "same rows in the files (median bytes) | total bytes",
    ]
    for scenario in SCENARIOS:
        got = found[scenario]
        lines.append(f"{scenario} | {got['trials']} | {got['rows_median']} | {got['median']} | "
                     f"{got['p99']} | {got['max']} | {got['file_median']} | {got['total']}")
    lines += [
        "",
        f"machine: {platform.platform()}, {platform.machine()}, {os.cpu_count()} CPUs, "
        f"Python {platform.python_version()}",
        f"started: {started}",
        f"finished: {finished}",
        f"commit: {_git('rev-parse', 'HEAD')}",
        "git status --porcelain:",
        _git("status", "--porcelain") or "(clean)",
        f"script sha256: {_sha256(HERE)}",
        f"command: python3 {' '.join(sys.argv)}",
        "",
    ]
    return "\n".join(lines)


def _csv(rows: list[dict], fields: list[str]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True,
                        help="the folder rows.csv, summary.txt and the script go in")
    parser.add_argument("--trials", type=int, default=TRIALS)
    args = parser.parse_args(argv)
    if args.trials < 1:
        parser.error("--trials must be at least 1")
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    rows: list[dict] = []
    for scenario in SCENARIOS:
        with tempfile.TemporaryDirectory() as root:
            rows += measure(scenario, args.trials, Path(root).resolve())
    finished = datetime.now().astimezone().isoformat(timespec="seconds")
    text = summary_text(found_of(rows), started=started, finished=finished)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "rows.csv").write_text(
        _csv(rows, ["scenario", "trial", "lane_rows", "log_bytes", "file_bytes"]), encoding="utf-8")
    (args.out / "summary.txt").write_text(text, encoding="utf-8")
    shutil.copyfile(HERE, args.out / HERE.name)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
