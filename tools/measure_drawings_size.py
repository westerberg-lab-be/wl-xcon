#!/usr/bin/env python3
"""How big the once-per-task drawings description is, and what it adds to a telemetry frame (the
setting drawings plan's Call 2 and Task 5; `wl_xcon/drawings.describe`).

CLAUDE.md: no timing claim without a measurement. The description of a task's setting drawings
travels one of two ways, decided by the plan's written rule from this tool's verdict:

    every-frame    on every frame (`Telemetry.drawings`), if, in BOTH setups (direct view,
                   stereoscope), the description alone is at most 64 KiB (65536 bytes) of msgpack
                   AND adds at most 1 ms to the 99th percentile of `link.encode` plus `link.decode`
                   of the pop-out's frame;
    key-and-fetch  otherwise: a key on every frame and a fetch of the description.

64 KiB and 1 ms are engineering defaults, not requirements from the literature.

It measures, per setup, on a sim pop-out session (the wl-xtasks pop-out search on the simulators,
the training plan, a run started): the msgpack bytes of the description alone; of the frame
published at the run's third boundary as `link.encode` writes it; and of the same frame with the
description packed as one more field, `drawings`, which is what Task 6's field would be. Then
`--repeats` timings, interleaved so drift lands on both variants, of `link.encode` followed by
`link.decode` on that frame, without and with the field (`decode` reads the fields it knows by
name and ignores the extra key, so the "with" decode does unpack the description). **Since Task 6
built the field** (`Telemetry.drawings`), "without" is the frame with `drawings` `None` (its nil
the one byte the field then costs) and "with" the same frame carrying the description, each
through `link.encode` and `link.decode` as the wire does; the results committed at Task 5 were
taken before, by the script copy beside them. The added time
is the 99th percentile (nearest rank, rounded up) of the "with" repeats minus that of the
"without" ones.

**And `drawings.describe` itself** (the whole-build review's M7), timed `--repeats` times per
setup on the task loaded once, as `Session._describe` makes it at a run's first boundary, before
trial 0 (between runs, a run's first `_publish`); a cost no trial pays, now in a measurement.

**What this is not.** It is this machine's CPU on one frame of a simulator run, the cyclic
collector on as it is between trials. It is not a rig measurement, and not the wire's or the
page's time (the page gets the description once per change through the fragment diff either way).

    python3 tools/measure_drawings_size.py --out docs/measurements/dev-machine/2026-11-25-drawings-size
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wl_xcon import drawings, link  # noqa: E402 -- after the path, so the checkout's is measured
from wl_xcon.actor import Box  # noqa: E402
from wl_xcon.bounds import Bounds, Ceiling, Floor  # noqa: E402
from wl_xcon.cli import _load_allocation, _load_rig, _load_task  # noqa: E402
from wl_xcon.dio import Simulated as Card  # noqa: E402
from wl_xcon.geometry import stand_in_housings  # noqa: E402
from wl_xcon.link import Simulated, Stop  # noqa: E402
from wl_xcon.photometry import SRGB  # noqa: E402
from wl_xcon.run import Scripted  # noqa: E402
from wl_xcon.taskd import Session, SessionSpec  # noqa: E402
from wl_xcon.viewport import viewports  # noqa: E402
from wl_xcon.welfare import Deployment, Simulated as Pump  # noqa: E402

TASK = Path("tasks") / "popout_search.py"
ALLOCATION = ROOT / "tasks" / "allocation.py"
RIG_FILE = ROOT / "tasks" / "rig.py"
REPEATS = 200
#: The half-IPD the stereoscope setup takes: the tests' own stand-in (`tests/_rig.py`).
HALF_IPD_CM = 1.6
#: A nominal wall time for the run's record, as the tests use; no part of any measurement.
WALL_NOW = 1_700_000_000.0
#: The boundary whose frame is measured: the third, two trials into the run.
AT = 3
#: Call 2's two limits, engineering defaults.
SIZE_LIMIT_BYTES = 64 * 1024
ADDED_LIMIT_S = 0.001

SETUPS = ("direct", "stereoscope")
VARIANTS = ("without", "with")


def xtasks() -> Path | None:
    """The wl-xtasks checkout holding the pop-out, looked for as the tests look: the link at this
    repository's root, then beside it."""
    for candidate in (ROOT / "wl-xtasks", ROOT.parent / "wl-xtasks"):
        if (candidate / TASK).is_file():
            return candidate
    return None


def bounds() -> Bounds:
    """A bounded config as the tests' (`tests/_sessions.bounds`)."""
    return Bounds(
        subject="A",
        ceilings={"reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
                  "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s")},
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def rig_of(rig_file: Path = RIG_FILE):
    """The rig file's rig, its housings the stand-ins where it names none, as a demo takes them."""
    rig = _load_rig(rig_file)
    if not rig.housings:
        rig = replace(rig, housings=stand_in_housings(rig.panel_width_cm))
    return rig


def geometry_of(rig, setup: str):
    return rig.direct() if setup == "direct" else rig.stereoscope(half_ipd_cm=HALF_IPD_CM)


class _Capture(Simulated):
    """A link that keeps the frame published at the `AT`th boundary and queues a `Stop` for the
    next drain: the training plan runs on past any trial count."""

    def __init__(self):
        super().__init__()
        self.drains = 0
        self.frame = None

    def drain(self) -> list:
        self.drains += 1
        if self.drains == AT + 1:
            self.queue(Stop(by=Box("measure")))
        return super().drain()

    def publish(self, telemetry) -> None:
        super().publish(telemetry)
        if self.drains == AT and self.frame is None:
            self.frame = telemetry


def frame_of(setup: str, rig, checkout: Path, root: Path):
    """The pop-out's frame at the third boundary of a sim run in `setup`."""
    capture = _Capture()
    spec = SessionSpec(
        task=str(checkout / TASK), allocation=str(ALLOCATION), root=root,
        session_id="2027-01-14_01", subject="A", trials=6, frame_period=1 / 240, seed=1,
        values={"pairings": 66}, bounds=bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=geometry_of(rig, setup), session_kind="training",
        calibration=SRGB, plan="training")
    session = Session(spec, card=Card(), pump=Pump(), link=capture)
    session.wall_clock = lambda: WALL_NOW + session.now()
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=session.wall_now())
    session.world = lambda trial, values, index: Scripted({})
    session.run()
    if capture.frame is None:
        raise RuntimeError("the run ended before the boundary whose frame is measured")
    return capture.frame


def describe_of(setup: str, rig, checkout: Path) -> dict:
    """The description `Session` would hold for the pop-out in `setup`."""
    geometry = geometry_of(rig, setup)
    task = _load_task(checkout / "tasks" / "popout_search.py")
    return drawings.describe(task, viewports(rig, geometry), allocation=_load_allocation(ALLOCATION),
                             geometry=geometry)


def measure_setup(setup: str, rig, checkout: Path, repeats: int) -> tuple[list[dict], list[dict]]:
    """(size rows, timing rows) for one setup."""
    import msgpack

    with tempfile.TemporaryDirectory() as folder:
        published = frame_of(setup, rig, checkout, Path(folder))
    description = describe_of(setup, rig, checkout)
    description_bytes = len(msgpack.packb(description, use_bin_type=True))
    # The frame without a description, and the same frame with this setup's (`Telemetry.drawings`,
    # Task 6's field; the session here is built with no viewports, so its own is not this one).
    frame = replace(published, drawings=None)
    carried = replace(published, drawings=description)
    without = link.encode(frame)

    def encode_with() -> bytes:
        return link.encode(carried)

    with_bytes = encode_with()
    # Each comes back as sent.
    if link.decode(with_bytes) != carried or link.decode(without) != frame:
        raise RuntimeError("the frame with the description decoded to a different frame")
    sizes = [{"setup": setup, "measure": "description", "bytes": description_bytes},
             {"setup": setup, "measure": "frame_without", "bytes": len(without)},
             {"setup": setup, "measure": "frame_with", "bytes": len(with_bytes)}]
    rows = []
    for repeat in range(repeats):
        started = time.perf_counter_ns()
        link.decode(link.encode(frame))
        rows.append({"setup": setup, "variant": "without", "repeat": repeat,
                     "ns": time.perf_counter_ns() - started})
        started = time.perf_counter_ns()
        link.decode(encode_with())
        rows.append({"setup": setup, "variant": "with", "repeat": repeat,
                     "ns": time.perf_counter_ns() - started})
    return sizes, rows


def time_describe(setup: str, rig, checkout: Path, repeats: int) -> list[dict]:
    """`repeats` timings of `drawings.describe` of the pop-out in `setup`, the task, its allocation
    and the viewports made once, as a session holds them."""
    geometry = geometry_of(rig, setup)
    task = _load_task(checkout / "tasks" / "popout_search.py")
    allocation = _load_allocation(ALLOCATION)
    shown = viewports(rig, geometry)
    rows = []
    for repeat in range(repeats):
        started = time.perf_counter_ns()
        drawings.describe(task, shown, allocation=allocation, geometry=geometry)
        rows.append({"setup": setup, "repeat": repeat, "ns": time.perf_counter_ns() - started})
    return rows


def describe_lines(rows: list[dict]) -> list[str]:
    """The summary's lines for `describe`: per setup, its median, p99 and maximum, in seconds."""
    import statistics

    lines = ["drawings.describe, at a run's first boundary (before trial 0): "
             "describe | setup | median (s) | p99 (s) | max (s)"]
    for setup in SETUPS:
        ns = [r["ns"] for r in rows if r["setup"] == setup]
        lines.append(f"describe | {setup} | {statistics.median(ns) / 1e9:.6f} | {p99(ns):.6f} | "
                     f"{max(ns) / 1e9:.6f}")
    return lines


def p99(values: list[int]) -> float:
    """99th percentile (nearest rank, rounded up) in seconds."""
    ordered = sorted(values)
    return ordered[max(1, -(-99 * len(ordered) // 100)) - 1] / 1e9


def found_of(sizes: list[dict], rows: list[dict]) -> dict:
    """Per setup: the description's bytes, the two p99s and what the field adds."""
    found = {}
    for setup in SETUPS:
        got = {r["measure"]: r["bytes"] for r in sizes if r["setup"] == setup}
        p = {v: p99([r["ns"] for r in rows if r["setup"] == setup and r["variant"] == v])
             for v in VARIANTS}
        found[setup] = {"description": got["description"], "frame_without": got["frame_without"],
                        "frame_with": got["frame_with"], "p99_without_s": p["without"],
                        "p99_with_s": p["with"], "added_p99_s": p["with"] - p["without"]}
    return found


def verdict(found: dict) -> str:
    """Call 2's rule: `every-frame` if in both setups the description is at most 64 KiB and adds at
    most 1 ms at the 99th percentile; otherwise `key-and-fetch`."""
    ok = all(found[s]["description"] <= SIZE_LIMIT_BYTES and found[s]["added_p99_s"] <= ADDED_LIMIT_S
             for s in SETUPS)
    return "every-frame" if ok else "key-and-fetch"


def _csv(rows: list[dict], fields: list[str]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def _git(*args: str, where: Path = ROOT) -> str:
    try:
        done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError) as failed:
        return f"unavailable: {failed}"
    return done.stdout.strip()


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def summary_text(found: dict, *, repeats: int, started: str, finished: str, load_before,
                 load_after, checkout: Path | None, described: list[dict] | None = None) -> str:
    lines = [
        "the drawings description's size, and what it adds to the pop-out's telemetry frame",
        "not a rig measurement; this machine's CPU on one simulator frame",
        "",
        "Call 2's rule: every-frame if, in both setups, both limits hold; else key-and-fetch",
        f"limit 1 (an engineering default): description at most 64 KiB = {SIZE_LIMIT_BYTES} bytes",
        "limit 2 (an engineering default): adds at most 1 ms to the 99th percentile of "
        "encode + decode of the frame",
        f"repeats per setup and variant: {repeats}",
        "",
        "setup | description (bytes) | frame without (bytes) | frame with (bytes) | "
        "p99 without (s) | p99 with (s) | added (s) | size | time",
    ]
    for setup in SETUPS:
        got = found[setup]
        lines.append(
            f"{setup} | {got['description']} | {got['frame_without']} | {got['frame_with']} | "
            f"{got['p99_without_s']:.6f} | {got['p99_with_s']:.6f} | {got['added_p99_s']:.6f} | "
            f"{'within' if got['description'] <= SIZE_LIMIT_BYTES else 'over'} | "
            f"{'within' if got['added_p99_s'] <= ADDED_LIMIT_S else 'over'}")
    lines += [
        "",
        f"verdict: {verdict(found)}",
        "",
        *(describe_lines(described) + [""] if described else []),
        f"machine: {platform.platform()}, {platform.machine()}, {os.cpu_count()} CPUs, "
        f"Python {platform.python_version()}",
        f"load average before: {', '.join(f'{x:.2f}' for x in load_before)}",
        f"load average after: {', '.join(f'{x:.2f}' for x in load_after)}",
        f"started: {started}",
        f"finished: {finished}",
        f"commit: {_git('rev-parse', 'HEAD')}",
        f"xtasks commit: {_git('rev-parse', 'HEAD', where=checkout) if checkout else 'none'}",
        "git status --porcelain:",
        _git("status", "--porcelain") or "(clean)",
        f"script sha256: {_sha256(Path(__file__))}",
        f"command: python3 {' '.join(sys.argv)}",
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True,
                        help="the folder sizes.csv, timings.csv, describe.csv, summary.txt and the "
                             "script go in")
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--tasks", type=Path, default=None,
                        help="a wl-xtasks checkout (default: the link here, then beside it)")
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")
    checkout = args.tasks or xtasks()
    if checkout is None or not (checkout / TASK).is_file():
        parser.error(f"no wl-xtasks checkout holding {TASK} was found; name one with --tasks")

    rig = rig_of()
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    load_before = os.getloadavg()
    sizes: list[dict] = []
    rows: list[dict] = []
    described: list[dict] = []
    for setup in SETUPS:
        got_sizes, got_rows = measure_setup(setup, rig, checkout, args.repeats)
        sizes += got_sizes
        rows += got_rows
        described += time_describe(setup, rig, checkout, args.repeats)
    load_after = os.getloadavg()
    finished = datetime.now().astimezone().isoformat(timespec="seconds")

    text = summary_text(found_of(sizes, rows), repeats=args.repeats, started=started,
                        finished=finished, load_before=load_before, load_after=load_after,
                        checkout=checkout, described=described)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "describe.csv").write_text(_csv(described, ["setup", "repeat", "ns"]),
                                           encoding="utf-8")
    (args.out / "sizes.csv").write_text(_csv(sizes, ["setup", "measure", "bytes"]), encoding="utf-8")
    (args.out / "timings.csv").write_text(_csv(rows, ["setup", "variant", "repeat", "ns"]),
                                          encoding="utf-8")
    (args.out / "summary.txt").write_text(text, encoding="utf-8")
    shutil.copyfile(Path(__file__), args.out / "measure_drawings_size.py")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
