#!/usr/bin/env python3
"""What polling a live gaze source costs a frame (the eye-calibration block's plan, Task 9).

CLAUDE.md: no timing claim without a measurement. A frame reads its gaze through `eye.Newest.poll`,
which never waits (a thread does the waiting). This tool measures, in nanoseconds per call, what
that call takes a frame, beside what the call it replaces takes: `UdpSource.poll` made in the frame,
which sends a request and waits its timeout (2 ms) when the tracker has nothing to say. Four
scenarios, each `--frames` calls paced at `--hz`, one a frame:

    newest-answering   `Newest.poll`, its thread polling a loopback fake OpenIris that answers every
                       request with a datagram, so the thread is busy and a sample is new each frame;
    newest-silent      `Newest.poll`, the fake answering none, so the thread waits out its timeouts;
    newest-blocked     `Newest.poll`, a source whose poll blocks for the whole run;
    direct-silent      `UdpSource.poll` in the frame, the fake answering none (what the thread is
                       there to keep out of a frame).

Per scenario: the median, the 99th percentile (nearest rank, rounded up), and the largest of the
calls, the calls that took over 1 ms, and `gc` collections the run caused. **This is the
development machine, under whatever else it was running, and says nothing of a rig**: a rig's
computer, its operating system's timer and its tracker are other things. Run it alone:

    cd <tree> && python3 tools/measure_eye_poll.py \\
        --out docs/measurements/dev-machine/2026-12-13-eye-poll
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import platform
import shutil
import socket
import statistics
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve()
#: The tree this file is in, which is the tree it measures.
TREE = HERE.parents[1]
sys.path.insert(0, str(TREE))

SCENARIOS = ("newest-answering", "newest-silent", "newest-blocked", "direct-silent")
FRAMES = 2400
HZ = 240.0
SLOW_NS = 1_000_000


def _datagram() -> bytes:
    eye = {"FrameNumber": 1, "Pupil": {"Center": {"X": 320.0, "Y": 240.0},
                                         "Size": {"Width": 30.0, "Height": 28.0}},
           "CRs": [{"X": 300.0, "Y": 230.0}, {"X": 0.0, "Y": 0.0}, {"X": 0.0, "Y": 0.0},
                   {"X": 296.0, "Y": 227.0}]}
    return json.dumps({"Left": eye, "Right": eye}).encode()


class _Bench:
    """A fake OpenIris on loopback: answers each request with a datagram, or none."""

    def __init__(self, answering: bool) -> None:
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.settimeout(0.01)
        self.port = self.socket.getsockname()[1]
        self.answering = answering
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        datagram = _datagram()
        while not self._stop.is_set():
            try:
                _, who = self.socket.recvfrom(64)
            except OSError:
                continue
            if self.answering:
                self.socket.sendto(datagram, who)

    def close(self) -> None:
        self._stop.set()
        self._thread.join(2.0)
        self.socket.close()


class _Blocked:
    facts = None

    def __init__(self) -> None:
        self.release = threading.Event()

    def poll(self, at):
        self.release.wait(60.0)
        return None

    def close(self) -> None:
        self.release.set()


def _p99(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.99 * len(ordered)) - 1)]


def measure(scenario: str, frames: int, hz: float) -> dict:
    """`frames` calls of the scenario's poll, one a frame of `1 / hz` seconds, each timed."""
    from wl_xcon import eye

    bench = None if scenario == "newest-blocked" else _Bench(scenario == "newest-answering")
    source = _Blocked() if bench is None else eye.UdpSource(host="127.0.0.1", port=bench.port)
    if bench is not None:
        source.open()
    poll = source.poll if scenario == "direct-silent" else None
    newest = None
    if poll is None:
        newest = eye.Newest(source)
        poll = newest.poll
        time.sleep(0.05)
    period = 1.0 / hz
    clock = time.perf_counter
    took: list[int] = []
    gc.collect()
    gc.disable()
    collected = sum(stat["collections"] for stat in gc.get_stats())
    try:
        start = clock()
        for frame in range(frames):
            until = start + frame * period
            while clock() < until:
                time.sleep(0.0002)
            before = time.perf_counter_ns()
            poll(until)
            took.append(time.perf_counter_ns() - before)
        delivered = None if newest is None else newest.taken
        published = None if newest is None else newest.published
    finally:
        gc.enable()
        if newest is not None:
            newest.close()
        else:
            source.close()
        if bench is not None:
            bench.close()
    return {
        "scenario": scenario, "frames": frames, "median_ns": int(statistics.median(took)),
        "p99_ns": _p99(took), "max_ns": max(took), "over_1ms": sum(t > SLOW_NS for t in took),
        "gc_collections": sum(stat["collections"] for stat in gc.get_stats()) - collected,
        "taken": delivered, "published": published,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True, metavar="DIR")
    parser.add_argument("--frames", type=int, default=FRAMES)
    parser.add_argument("--hz", type=float, default=HZ)
    args = parser.parse_args(argv)
    if not args.frames > 0 or not args.hz > 0:
        raise SystemExit("refused: --frames and --hz are numbers above 0")
    started = datetime.now().astimezone()
    results = [measure(scenario, args.frames, args.hz) for scenario in SCENARIOS]
    ended = datetime.now().astimezone()
    args.out.mkdir(parents=True, exist_ok=True)
    shutil.copy(HERE, args.out / HERE.name)
    lines = [
        "This is the development machine, under whatever else it was running. It says nothing of a rig.",
        f"started {started:%Y-%m-%d %H:%M:%S %Z}, ended {ended:%Y-%m-%d %H:%M:%S %Z}",
        f"{platform.platform()}; Python {platform.python_version()}; "
        f"{args.frames} frames a scenario at {args.hz:g} Hz",
        "",
        f"{'scenario':<18}{'median ns':>11}{'p99 ns':>10}{'max ns':>10}{'>1 ms':>7}{'gc':>5}"
        f"{'taken':>8}{'published':>11}",
    ]
    for r in results:
        lines.append(f"{r['scenario']:<18}{r['median_ns']:>11}{r['p99_ns']:>10}{r['max_ns']:>10}"
                     f"{r['over_1ms']:>7}{r['gc_collections']:>5}"
                     f"{'' if r['taken'] is None else r['taken']:>8}"
                     f"{'' if r['published'] is None else r['published']:>11}")
    text = "\n".join(lines) + "\n"
    (args.out / "summary.txt").write_text(text, encoding="utf-8")
    (args.out / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
