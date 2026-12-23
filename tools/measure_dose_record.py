#!/usr/bin/env python3
"""What it costs a kiosk to have each dose on the disk before its pump is told (the kiosk design §5.5a;
the PI, 2026-12-13, asked in the UI).

CLAUDE.md: no timing claim without a measurement. A dose's trial frame hands it over
(`dosing.Recorded.deliver`), and a thread writes its line, syncs the file and only then gives the dose
to the pump. This tool gives `--doses` doses to a real `Recorded`, with its thread, the kiosk's own line
(`kiosk._intent`) and a pump that only notes the instant it is called, `--every` apart, and takes two
times for each with `time.perf_counter`:

    frame_us  how long `deliver` took in the caller: what a trial's frame spends on it;
    sent_ms   from `deliver`'s start to the pump being called: how much later the dose is given
              than if it had been sent in the frame.

The file is made under `--on`, so the disk measured is the one that folder is on: a kiosk's own
sessions folder, on a kiosk's computer. Nothing else runs in the program meanwhile, so a real trial's
drawing, which shares the interpreter with the thread, is not in these figures.

    cd <tree> && python3 tools/measure_dose_record.py --on <a folder on the disk> \\
        --out docs/measurements/dev-machine/2026-12-13-dose-record
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import math
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve()
#: The tree this file is in, which is the tree it measures.
TREE = HERE.parents[1]
sys.path.insert(0, str(TREE))

DOSES = 1000
EVERY_S = 0.05
ML = 0.0935


class Pump:
    """A pump that notes when it was called, and does nothing."""

    def __init__(self) -> None:
        self.called = 0.0

    def deliver(self, ml: float) -> None:
        self.called = time.perf_counter()


def measure(doses: int, every: float, folder: Path) -> list[dict]:
    """A row per dose: its number, `frame_us` and `sent_ms`."""
    from wl_xcon import dosing, kiosk

    number = 0

    def fill(handed, ml):
        handed.dose, handed.doses, handed.ml, handed.at = number, 1, ml, time.time()
        handed.earner, handed.drinker = ("ab01", "camera", None), None
        handed.trial, handed.press = number, None

    path = folder / "session" / "kiosk" / dosing.INTENTS
    path.parent.mkdir(parents=True)
    pump = Pump()
    recorded = dosing.Recorded(pump, path, fill, kiosk._intent)
    recorded.begin()
    rows = []
    for number in range(1, doses + 1):
        time.sleep(every)
        start = time.perf_counter()
        recorded.deliver(ML)
        handed = time.perf_counter()
        if recorded.settle() != {number: None}:
            raise SystemExit(f"dose {number} was not given; the measurement is void")
        rows.append({"dose": number, "frame_us": round((handed - start) * 1e6, 2),
                     "sent_ms": round((pump.called - start) * 1e3, 4)})
    recorded.close()
    if [row["dose"] for _, row in dosing.read(path)] != [row["dose"] for row in rows]:
        raise SystemExit("the file does not hold every dose; the measurement is void")
    return rows


def _nearest_rank(values: list[float], part: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(part * len(ordered)) - 1)]


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=TREE, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def summary_text(rows: list[dict], every: float, *, started: str, finished: str) -> str:
    lines = [
        "A kiosk's dose on the disk before its pump is told: what the frame spends, and how much later "
        "the pump is called",
        f"({len(rows)} doses, one every {every:g} s, nothing else running in the program)",
        "",
        "figure | median | 95th percentile | 99th percentile | max",
    ]
    for name, said in (("frame_us", "hand-over in the frame, us"),
                       ("sent_ms", "hand-over to the pump's call, ms")):
        values = [row[name] for row in rows]
        lines.append(f"{said} | {statistics.median(values):.3f} | {_nearest_rank(values, 0.95):.3f} | "
                     f"{_nearest_rank(values, 0.99):.3f} | {max(values):.3f}")
    lines += [
        "",
        f"machine: {platform.platform()}, {platform.machine()}, {os.cpu_count()} CPUs, "
        f"Python {platform.python_version()}",
        f"started: {started}",
        f"finished: {finished}",
        f"commit: {_git('rev-parse', 'HEAD')}",
        "git status --porcelain:",
        _git("status", "--porcelain") or "(clean)",
        f"script sha256: {hashlib.sha256(HERE.read_bytes()).hexdigest()}",
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True,
                        help="the folder rows.csv, summary.txt and the script go in")
    parser.add_argument("--on", type=Path, default=None,
                        help="a folder on the disk to measure (the system's temporary folder if none)")
    parser.add_argument("--doses", type=int, default=DOSES)
    parser.add_argument("--every", type=float, default=EVERY_S, help="seconds between doses")
    args = parser.parse_args(argv)
    if args.doses < 1:
        parser.error("--doses must be at least 1")
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    with tempfile.TemporaryDirectory(dir=args.on) as folder:
        rows = measure(args.doses, args.every, Path(folder).resolve())
    finished = datetime.now().astimezone().isoformat(timespec="seconds")
    text = summary_text(rows, args.every, started=started, finished=finished)
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "rows.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=["dose", "frame_us", "sent_ms"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "summary.txt").write_text(text, encoding="utf-8")
    shutil.copyfile(HERE, args.out / HERE.name)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
