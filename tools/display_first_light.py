#!/usr/bin/env python3
"""The test peer of build E's first on-screen run (Task 8, Step 5): it plays the rig service on a
running display's region, streaming a gray screen with a drifting grating, and writes what each
refresh showed.

```
python3 tools/display_first_light.py --out DIR [--path P] [--seconds S] [--patch-px N] [--wait-s W]
                                     [--display-pid PID]
```

It waits up to `--wait-s` (default 20) for a region at `--path` (default `shm.PATH`, where `wlx-display
direct` makes it), attaches as its one client, reads the region's mode, and publishes one layout at the
mode's pixels: a gray background (20 cd/m², the sRGB default calibration) with a sine grating 10° across
at the center, 1 cycle/°, 50% contrast about the gray, drifting at 2 Hz, and the rig's light-sensor
patches (`--patch-px`, default 100). The viewports are the rig file's direct view (`tasks/rig.py`, with
the stand-in housings the tests and a demo take where its own are unmeasured): **the centimeters and
degrees are the rig panel's, not the monitor's it may run on**, which matters to nothing here.

**Each refresh** (each tick the display posts, waited for on its futex) it writes frame `tick` into the
frame block, streaming, so the display draws that frame's grating phase for the next refresh, and logs
when the write finished and the heartbeat of the refresh it answered, in arrays made before the loop,
with the collector off. Every 30 ticks it copies the reports the display pushed, all but the newest 60,
whose first-pixel times may not have arrived yet (ADR-0013, amended 2026-11-24). It stops after
`--seconds` (default 10) or when the display stops ticking for a second (it ended), then writes the
frame block once more, idle, waits half a second, and copies the rest.

**What it writes into `--out`:** `peer.csv` (each tick answered: the tick, the frame written, the
heartbeat, when the write finished, and whether that was before half a period after the heartbeat, the
display's deadline), `reports.csv` (every report read, `shm.ReportBuffer.COLUMNS`, the first pixel out
blank where it is not known) and `summary.json`: the counts, **every frame written in time and not
shown at the next refresh** (`on_time_not_shown_next`, which must be 0: the report answering its tick
names another frame, or is late), and the gaps between successive first-pixel-out times, which are
**driver timestamps, not light**. It prints the summary.

**A display that dies ends it with a verdict** (XC-574's check here): given `--display-pid` (the
display process `tools/display_first_light.sh` started), it stops waiting for the region the moment
that process has ended, rather than after `--wait-s` (a display that ends while streaming stops
ticking, and a second without a tick ends the stream, as before); a run that answered no tick exits 2 saying "the display posted no refresh ...;
no first light" (its summary still written), so the script's verdict and the display's stderr say
why.
"""

from __future__ import annotations

import argparse
import csv
import gc
import importlib.util
import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from wl_xcon import display, look, screen, shm, viewport  # noqa: E402
from wl_xcon.geometry import Patch, stand_in_housings  # noqa: E402
from wl_xcon.photometry import SRGB, Gray, Michelson  # noqa: E402
from wl_xcon.task import Stimulus, Trial  # noqa: E402

#: How often the reports are copied during the run, in ticks, and how many of the newest are left for
#: later, their first pixels perhaps not yet written.
READ_EVERY = 30
LAG = 60
#: How long a tick is waited for before the display is taken to have ended.
TICK_TIMEOUT_S = 1.0


def rig():
    """The rig file's rig, with the stand-in housings where its own are unmeasured (`tests/_rig.py`'s)."""
    spec = importlib.util.spec_from_file_location("_first_light_rig", ROOT / "tasks" / "rig.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return replace(module.RIG, housings=stand_in_housings(module.RIG.panel_width_cm))


def scene(pixels: tuple[int, int], patch_px: int, frame_period: float):
    """The setup at `pixels` and the gray screen with its drifting grating."""
    r = rig()
    direct = r.direct()
    setup = display.Setup(viewports=viewport.viewports(r, direct, pixels=pixels), calibration=SRGB,
                          task_patch=Patch("bottom-left", patch_px, patch_px),
                          flip_patch=Patch("bottom-right", patch_px, patch_px), pixels=pixels)
    grating = Stimulus("grating", at=(0.0, 0.0), looks=look.Look(
        shape=look.Circle(size=10.0),
        fill=look.SineGrating(sf=1.0, phase=0.0, tf=2.0, contrast=Michelson(0.5), mean=Gray(20.0))))
    shown = screen.resolve({grating.name: grating}, {}, Trial(start="s", states=[], background=Gray(20.0)),
                           direct, frame_period=frame_period, frame=0, calibration=SRGB)
    return setup, shown


def exited(pid: int | None) -> bool:
    """**Whether the display process `pid` has ended**: gone, or a zombie its parent (the script)
    has not yet reaped (Linux's `/proc/PID/stat`); never, without a PID."""
    if pid is None:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat[stat.rindex(")") + 2:].startswith(("Z", "X"))
    except FileNotFoundError:
        return True
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def died(pid: int) -> SystemExit:
    return SystemExit(f"display_first_light: the display process {pid} exited before it gave a "
                      f"region to stream into; no first light (its stderr says why)")


def attach(path: str, wait_s: float, display_pid: int | None = None) -> shm.Region:
    until = time.monotonic() + wait_s
    while True:
        if shm.instance_at(path) is not None:
            try:
                return shm.Region.attach(path)
            except shm.RegionRefused:
                if time.monotonic() > until:
                    raise
        elif exited(display_pid):
            raise died(display_pid)
        elif time.monotonic() > until:
            raise SystemExit(f"display_first_light: no display region at {path} after {wait_s} s")
        time.sleep(0.05)


class Reports:
    """Every report read, copied `READ_EVERY` at a time (never inside a refresh's work)."""

    def __init__(self):
        self.buf = shm.ReportBuffer(READ_EVERY)
        self.cursor = 0
        self.lost = 0
        self.rows: list[np.ndarray] = []

    def read(self, region: shm.Region, keep_back: int) -> None:
        """The reports at least `keep_back` behind the newest, in chunks of `READ_EVERY`; with
        `keep_back` 0, all of them."""
        buf = self.buf
        while True:
            behind = region.reports_written() - self.cursor
            if behind <= 0 or (keep_back and behind < keep_back + buf.capacity):
                return
            self.cursor = region.read_reports(self.cursor, buf)
            self.lost += buf.lost
            if buf.count:
                self.rows.append(np.stack([getattr(buf, c)[:buf.count] for c in buf.COLUMNS], axis=1))

    def table(self) -> np.ndarray:
        if not self.rows:
            return np.zeros((0, len(shm.ReportBuffer.COLUMNS)), dtype=np.int64)
        return np.concatenate(self.rows)


def run(path: str, seconds: float, patch_px: int, wait_s: float,
        display_pid: int | None = None) -> tuple[dict, np.ndarray, np.ndarray]:
    region = attach(path, wait_s, display_pid)
    mode = region.mode()
    mhz = region.layout.refresh_mhz
    period_ns = 10**12 // mhz
    pixels = (int(mode["width_px"]), int(mode["height_px"]))
    setup, shown = scene(pixels, patch_px, period_ns / 1e9)
    generation = region.publish_layout(display.layout_message(display.encode_setup(setup, 1), shown, change=True))
    display.live_numbers(shown, region.live())
    capacity = int(seconds * mhz / 1000) + 16
    log = np.zeros((capacity, 5), dtype=np.int64)  # tick, frame, heartbeat, written, on time
    reports = Reports()
    n = 0
    last = region.tick()
    end_ns = time.monotonic_ns() + int(seconds * 1e9)
    gc.collect()
    gc.disable()
    try:
        while n < capacity and time.monotonic_ns() < end_ns:
            tick = region.wait_tick(last, TICK_TIMEOUT_S)
            if tick < 0:
                break
            beat = region.heartbeat_ns()
            region.write_frame(tick, generation, True)
            done = time.monotonic_ns()
            log[n] = (tick, tick, beat, done, done < beat + period_ns // 2)
            n += 1
            last = tick
            if n % READ_EVERY == 0:
                reports.read(region, LAG)
    finally:
        gc.enable()
    region.write_frame(last, generation, False)
    time.sleep(0.5)
    reports.read(region, 0)
    log = log[:n]
    table = reports.table()
    region.close()
    return summarize(log, table, reports.lost, mode, mhz, seconds), log, table


def summarize(log: np.ndarray, table: np.ndarray, lost: int, mode: dict, mhz: int, seconds: float) -> dict:
    cols = {c: table[:, i] for i, c in enumerate(shm.ReportBuffer.COLUMNS)}
    by_tick = {int(t): i for i, t in enumerate(cols["tick"])}
    flags = cols["flags"]
    streaming = (flags & shm.IDLE) == 0
    on_time = log[:, 4] == 1
    wrong = []
    unanswered = 0
    for tick, frame in log[on_time][:, :2]:
        i = by_tick.get(int(tick))
        if i is None:
            unanswered += 1
        elif cols["frame"][i] != frame or flags[i] & shm.LATE:
            wrong.append(int(tick))
    known = cols["first_pixel_ns"] != shm.FIRST_PIXEL_UNKNOWN
    times = np.sort(cols["first_pixel_ns"][known])
    gaps = np.diff(times)
    period_ns = 10**12 / mhz
    after = cols["refresh"] - cols["tick"]
    return {
        "mode": mode, "refresh_mhz": mhz, "seconds_asked": seconds,
        "ticks_answered": int(len(log)), "written_in_time": int(on_time.sum()),
        "written_late": int((~on_time).sum()),
        "reports_read": int(len(table)), "reports_lost": int(lost),
        "late_while_streaming": int((((flags & shm.LATE) != 0) & streaming).sum()),
        "quiet": int(((flags & shm.QUIET) != 0).sum()), "idle": int((~streaming).sum()),
        "no_timing": int(((flags & shm.NO_TIMING) != 0).sum()),
        "on_time_not_shown_next": wrong[:50], "on_time_not_shown_next_count": len(wrong),
        "on_time_unanswered": unanswered,
        "refresh_after_tick": {str(int(k)): int(v) for k, v in zip(*np.unique(after, return_counts=True))},
        "first_pixels_known": int(known.sum()), "first_pixels_unknown": int((~known).sum()),
        "first_pixel_gap_ns": {
            "n": int(len(gaps)),
            "min": int(gaps.min()) if len(gaps) else None,
            "median": float(np.median(gaps)) if len(gaps) else None,
            "max": int(gaps.max()) if len(gaps) else None,
            "over_1_5_periods": int((gaps > 1.5 * period_ns).sum()),
        },
        "timestamps": "driver timestamps, not light",
    }


def write(out: Path, summary: dict, log: np.ndarray, table: np.ndarray) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "peer.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["tick", "frame", "heartbeat_ns", "written_ns", "in_time"])
        w.writerows(log.tolist())
    with open(out / "reports.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(shm.ReportBuffer.COLUMNS)
        k = shm.ReportBuffer.COLUMNS.index("first_pixel_ns")
        for row in table.tolist():
            row[k] = "" if row[k] == shm.FIRST_PIXEL_UNKNOWN else row[k]
            w.writerow(row)
    (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--path", default=shm.PATH)
    p.add_argument("--seconds", type=float, default=10.0)
    p.add_argument("--patch-px", type=int, default=100)
    p.add_argument("--wait-s", type=float, default=20.0)
    p.add_argument("--display-pid", type=int, help="the display process: stop waiting once it has ended")
    a = p.parse_args(argv)
    summary, log, table = run(a.path, a.seconds, a.patch_px, a.wait_s, a.display_pid)
    write(a.out, summary, log, table)
    print(json.dumps(summary))
    if summary["ticks_answered"] == 0:
        print("display_first_light: the display posted no refresh (it exited or stalled before its "
              "first); no first light (its stderr says why)", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
