#!/usr/bin/env python3
"""What one trial-stream offer costs at the trial boundary (wl-xlivefeed's plan, Task 2, Step 4).

CLAUDE.md: no timing claim without a measurement. `taskd.Session.run` offers each trial's line to
`trialstream.ZmqTrialStream` once a trial, right after `record.trial` writes it. This script times
each of those offers, with `time.perf_counter_ns` around the call, in a simulated session of the
pop-out search (wl-xtasks) on the simulated eye, in two conditions:

1. **no reader**: the stream bound and nobody connected;
2. **a reading reader**: one SUB holding a listed reader's key, in a process of its own on the same
   host (so it never competes for the trial process's interpreter, as the live PC's would not),
   joined before the session starts and reading throughout.

It writes `docs/measurements/<host-label>/<date>-trial-stream.md`: each condition's distribution
(count, min, median, 90th and 99th percentiles, max, in microseconds), the machine, Python,
pyzmq (and where it was installed from), libzmq, the host's load and the command. **This file is
the only place a number about the stream's cost may appear.**

**What this is not.** Not a rig measurement, and not a latency: it is the elapsed time the trial
process spends in `offer`, on the machine it ran on, under whatever else that machine was doing
(a call the operating system set aside counts its wait).
It says nothing about when a line reaches the live PC. The session runs unpaced on the simulators
(no display, no frames waited for), and the garbage collector runs as the session leaves it.

    python tools/measure_trial_stream.py --trials 500 --host-label dev-machine
"""

from __future__ import annotations

import argparse
import datetime
import os
import platform
import select
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "tests"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import zmq  # noqa: E402

from _rig import DIRECT  # noqa: E402 -- the tests' stand-in rig: its direct view, no hardware
from wl_xcon import trialstream  # noqa: E402
from wl_xcon.actor import Box  # noqa: E402
from wl_xcon.bounds import Bounds, Ceiling, Floor  # noqa: E402
from wl_xcon.dio import Simulated as Card  # noqa: E402
from wl_xcon.link import Simulated, Stop  # noqa: E402
from wl_xcon.photometry import SRGB  # noqa: E402
from wl_xcon.taskd import Session, SessionSpec  # noqa: E402
from wl_xcon.welfare import Deployment, Simulated as Pump  # noqa: E402

TASK = Path("tasks") / "popout_search.py"
FRAME = 1 / 240


class _Timed(trialstream.ZmqTrialStream):
    """The stream, each `offer` timed around the real one into a list allocated up front."""

    def __init__(self, *args, trials: int, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.took = [0] * trials
        self.n = 0

    def offer(self, line, **kwargs) -> None:
        start = time.perf_counter_ns()
        super().offer(line, **kwargs)
        took = time.perf_counter_ns() - start
        if self.n < len(self.took):
            self.took[self.n] = took
        self.n += 1


class _StopAt(Simulated):
    def __init__(self, stop: int) -> None:
        super().__init__()
        self.stop, self.drains = stop, 0

    def drain(self) -> list:
        self.drains += 1
        if self.drains == self.stop:
            self.queue(Stop(by=Box("tools/measure_trial_stream.py")))
        return super().drain()


def _xtasks(given: str | None) -> Path:
    for candidate in ([Path(given)] if given else [ROOT / "wl-xtasks", ROOT.parent / "wl-xtasks"]):
        if (candidate / TASK).is_file():
            return candidate
    raise SystemExit(f"measure_trial_stream: no wl-xtasks checkout holding {TASK}; give --xtasks")


def _session(root: Path, xtasks: Path, trials: int, seed: int, stream) -> Session:
    spec = SessionSpec(
        task=str(xtasks / TASK), allocation=str(ROOT / "tasks" / "allocation.py"), root=root,
        session_id="2027-01-14_01", subject="A", trials=1, frame_period=FRAME, seed=seed,
        values={}, bounds=Bounds(subject="A", ceilings={
            "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
            "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s")},
            minima={"daily_fluid": Floor(value=250.0, unit="mL")}),
        already_delivered_today=0.0, deployment=Deployment.RIG_FIXED, geometry=DIRECT,
        session_kind="training", calibration=SRGB, plan="training")
    session = Session(spec, card=Card(), pump=Pump(), link=_StopAt(trials + 1))
    session.trial_stream = stream
    session.wall_clock = lambda: 1_700_000_000.0 + session.now()
    session.left_cage(at=session.wall_now())
    session.head_fixed(at=session.wall_now())
    return session


def _reader(endpoint: str, key_file: str) -> int:
    """The reading reader, in a process of its own so it never competes with the trial process
    for its interpreter: connect with its reader's key, say `joined` once a probe arrives, read
    every message, and at the `end` probe print how many lines it read."""
    key = trialstream.read_reader_key(key_file)
    context = zmq.Context()
    sub = context.socket(zmq.SUB)
    sub.setsockopt(zmq.LINGER, 0)
    trialstream.keyed(sub, key)
    sub.setsockopt(zmq.SUBSCRIBE, b"")
    sub.connect(endpoint)
    lines, joined = 0, False
    try:
        while True:
            head = sub.recv_multipart()[0]
            if head == b"probe":
                if not joined:
                    joined = True
                    print("joined", flush=True)
            elif head == b"end":
                print(lines, flush=True)
                return 0
            else:
                lines += 1
    finally:
        sub.close(linger=0)
        context.term()


def _run(condition: str, xtasks: Path, trials: int, seed: int, hwm: int, key_files: tuple,
         work: Path) -> dict:
    rig_file, reader_file = key_files
    stream = _Timed("tcp://127.0.0.1:0", hwm=hwm, key=trialstream.read_rig_key(rig_file),
                    trials=trials)
    reader, read = None, None
    try:
        if condition == "a reading reader":
            reader = subprocess.Popen(
                [sys.executable, __file__, "--read", stream.endpoint, str(reader_file)],
                stdout=subprocess.PIPE, text=True)
            deadline = time.monotonic() + 20
            while not select.select([reader.stdout], [], [], 0.02)[0]:
                if time.monotonic() > deadline:
                    raise SystemExit("measure_trial_stream: the keyed reader never joined")
                stream._out.send_multipart([b"probe", b""])
            assert reader.stdout.readline().strip() == "joined"
        session = _session(work / condition.replace(" ", "-"), xtasks, trials, seed, stream)
        session.run()
        if reader is not None:
            deadline = time.monotonic() + 20
            while not select.select([reader.stdout], [], [], 0.05)[0]:
                if time.monotonic() > deadline:
                    raise SystemExit("measure_trial_stream: the reader never said what it read")
                stream._out.send_multipart([b"end", b""])
            read = int(reader.stdout.readline())
    finally:
        if reader is not None:
            reader.kill()
            reader.wait(timeout=10)
        stream.close()
    took = [ns / 1000 for ns in stream.took[:stream.n]]
    return {"condition": condition, "offers": stream.n, "sent": stream.sent,
            "dropped": stream.dropped, "failed": stream.failed, "read": read, "us": took}


def _row(result: dict) -> str:
    us = sorted(result["us"])
    if not us:
        return f"| {result['condition']} | 0 | | | | | | |"
    cuts = statistics.quantiles(us, n=100, method="inclusive") if len(us) > 1 else us * 99
    read = "" if result["read"] is None else f"{result['read']}"
    return (f"| {result['condition']} | {len(us)} | {result['sent']} / {result['dropped']} / "
            f"{result['failed']} | {read} | {us[0]:.1f} | {statistics.median(us):.1f} | "
            f"{cuts[89]:.1f} | {cuts[98]:.1f} | {us[-1]:.1f} |")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--read"]:
        return _reader(argv[1], argv[2])
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--trials", type=int, required=True)
    parser.add_argument("--host-label", required=True)
    parser.add_argument("--seed", type=int, default=5)
    parser.add_argument("--hwm", type=int, default=1000)
    parser.add_argument("--xtasks")
    parser.add_argument("--out", help="the document to write; default "
                        "docs/measurements/<host-label>/<date>-trial-stream.md")
    a = parser.parse_args(argv)
    xtasks = _xtasks(a.xtasks)
    today = datetime.datetime.now().astimezone().strftime("%Y-%m-%d")
    out = Path(a.out) if a.out else (
        ROOT / "docs" / "measurements" / a.host_label / f"{today}-trial-stream.md")
    load_before = os.getloadavg()[0]
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch)
        key_files = (work / "rig.key", work / "reader.key")
        trialstream.make_rig_key(key_files[0])
        trialstream.make_reader_key(key_files[1], rig=key_files[0], name="measure")
        results = [_run(condition, xtasks, a.trials, a.seed, a.hwm, key_files, work)
                   for condition in ("no reader", "a reading reader")]
    load_after = os.getloadavg()[0]
    command = "python tools/measure_trial_stream.py " + " ".join(argv)
    machine = (f"{platform.platform()}, {platform.machine()}, {os.cpu_count()} CPUs "
               f"({platform.processor() or 'processor not reported'})")
    lines = [
        "# The trial stream's offer: what it costs the trial process at the boundary",
        "",
        "> **Not a rig measurement, and not a latency.** The elapsed time `taskd.Session.run` "
        "spends in `trialstream.ZmqTrialStream.offer`, once a trial, on the machine below, under "
        "whatever else it was doing: a call the operating system set aside counts the time it "
        "waited. Nothing here says when a line reaches the live-analysis PC.",
        "",
        f"**Date:** {today}.",
        f"**Command:** `{command}`.",
        f"**Code:** `tools/measure_trial_stream.py` and `wl_xcon/trialstream.py` as committed with "
        f"this document.",
        f"**Machine:** {machine}.",
        f"**Python:** {sys.version.split()[0]} ({platform.python_implementation()}).",
        f"**pyzmq:** {zmq.__version__}; **libzmq:** {zmq.zmq_version()}; CURVE: "
        f"{zmq.has('curve')}; from `{Path(zmq.__file__).parent}`.",
        f"**Load:** one-minute load average {load_before:.1f} before and {load_after:.1f} after "
        f"(`os.getloadavg`), not controlled: whatever else this host ran ran beside it.",
        "",
        "## What was measured",
        "",
        f"A simulated session of the pop-out search (wl-xtasks `{TASK.as_posix()}`, its "
        f"`training` plan, seed {a.seed}) on the simulated eye and the tests' stand-in rig, "
        f"stopped after {a.trials} trials, unpaced. Each offer timed with `time.perf_counter_ns` "
        f"around the call, the stream on `tcp://127.0.0.1:0` with `hwm` {a.hwm}, served with "
        f"the rig's key and listing one reader (CURVE). `offer` sends on the stream's "
        f"in-process PUSH; its PUB runs on a relay thread (`zmq.proxy`), with "
        f"`MAXMSGSIZE` {trialstream.MAX_INBOUND_BYTES}, `HANDSHAKE_IVL` "
        f"{trialstream.HANDSHAKE_MS} ms and heartbeats every {trialstream.HEARTBEAT_IVL_MS} ms "
        f"(timeout {trialstream.HEARTBEAT_TIMEOUT_MS} ms). Two sessions, one per condition: no "
        f"reader; one listed reader on this host, in a process of its own, joined before the "
        f"session and reading throughout. What reaches the reader, and when, is not measured.",
        "",
        "| condition | offers | sent / dropped / failed | read by the reader | min (us) | "
        "median (us) | p90 (us) | p99 (us) | max (us) |",
        "|---|---|---|---|---|---|---|---|---|",
        *(_row(result) for result in results),
        "",
    ]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print(out)
    for result in results:
        print(_row(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
