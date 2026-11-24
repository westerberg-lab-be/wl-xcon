#!/usr/bin/env python3
"""**Build E's desktop proof** (Task 10; the design's §6 item 4 and §9.1): the pop-out, played by the
simulated eye through `taskd.Session` on `display.Display`, on `wlx-display direct` at 120 Hz, for at
least 1200 refreshes; every frame's work timed and every refresh's report kept.

```
python3 tools/display_proof.py --rig tools/display_proof_rig.py --refreshes 1200 --out DIR
                               [--no-present-timing] [--display "direct"] [--path P] [--seed N]
                               [--xtasks DIR] [--binary PATH] [--patch-px N]
python3 tools/display_proof.py --summarize DIR
```

**The pass mark** (§9.1, verbatim): "passes only with no late frame and each frame's work inside 4.17
ms at least 99.9% of the time", each frame's work being "the rig service's decision, the write to the
frame block, and the GPU's draw". Here:

- **a late frame** is a refresh the display flagged `LATE` while the rig streamed (the frame before
  repeated), as the session's own telemetry counts them;
- **a frame's work** is the rig's part -- from the moment the rig woke on the tick before it (for a
  trial's first frame, which follows no tick, from the trial's start) to the moment its frame block was
  written: the decision and the write -- plus the GPU's draw of the refresh that showed it (the
  report's `gpu_ns`, the device's own timestamps);
- **inside 4.17 ms** is inside the rig's 240 Hz frame, 1/240 s: `work_ns × 240 ≤ 10⁹`, so 4 166 666 ns
  fits and 4 166 667 does not;
- **at least 99.9%**: `fits × 1000 ≥ frames × 999`;
- **at least 1200 refreshes**: at least 1200 frames of trials.

**`PASS` only then, and only on `direct` with present timing, the evidence complete** (every frame
reported, no report lost, none past the arrays made for them). A run on anything but `direct` -- the
headless rehearsal, `offscreen --paced HZ` -- is "NOT THE PROOF", and must be written into a folder
whose name says "rehearsal"; one with `--no-present-timing` is reported with its late count and its
warning and "NO PASS MARK" (the plan's Step 3). **The 2.0 ms share** (a 500 Hz frame, `work_ns × 500 ≤
10⁹`) is the stretch: "reported, not a pass mark", with where the time goes, and it decides nothing.

**What it does.** It reads the formats the output offers (`wlx-display list --json`, which takes no
output), starts `wlx-display <--display> [--no-present-timing] --seconds S --path P` itself, waits for
its start line, attaches `display.Display`, and runs a session of the pop-out (wl-xtasks
`tasks/popout_search.py`, its plan's `training` block, the blank between trials and an error's
timeout at 0.25 s so each trial fits the display's report ring, the simulated eye's seed recorded) at
the mode the display reports, the collector held off for it, as the rig service's trials will hold it
(XC-047). The display is wrapped in a timing client (`Timed`) that writes each frame's times into
arrays made before the session; each trial's start is marked by wrapping `taskd.run_trial`, as
`tests/test_display_client.py` does. The reports are copied at each trial's boundary (never in a
frame), all but the newest quarter second's, whose first pixels may not have arrived (ADR-0013,
amended 2026-11-24), and the rest after the session. Once a boundary finds the frames asked for, the
session is stopped (`Stop`, by the box `tools/display_proof.py`), the display is stopped (SIGINT, as
Ctrl+C), and the files are written.

**What it writes into `--out`:** `frames.csv` (each trial frame: `FRAME_COLUMNS`), `refreshes.csv`
(every report read: `shm.ReportBuffer.COLUMNS`, the first pixel blank where it is not known),
`run.json` (the command, the mode, the display's start and end lines, the formats offered and used,
the warnings `warnlist.of_display` gives, the seed, the values, the sha256 of this script, its rig file
and the display binary, and `WLX_PROOF_COMMIT` where given), `display.jsonl` and `display.err` (the
display's own output), `list.json`, `session/` (the session's record), and **`summary.txt`**, its
first line the verdict. `--summarize DIR` writes `summary.txt` again from the files alone.

**Driver timestamps, not light**: every first pixel out here is the driver's report. No number in
the summary is anything beyond these files (CLAUDE.md).
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import gc
import hashlib
import json
import math
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: The pass mark's least number of frames (§6 item 4: "at least 1200 refreshes").
MIN_FRAMES = 1200
#: The pass mark's frame: the rig's 240 Hz frame, 4.17 ms (§9.1).
PASS_HZ = 240
#: The stretch's frame: 500 Hz, 2.0 ms (§9.1: reported, not a pass mark).
STRETCH_HZ = 500
#: "at least 99.9% of the time", per mille.
SHARE_PER_MILLE = 999
#: The report ring's flags (ADR-0013): a late refresh, and one while the rig was not streaming.
LATE, IDLE = 1 << 0, 1 << 4
#: `frames.csv`'s columns: the trial and frame, its kind (`first`: a trial's first frame, timed from
#: the trial's start; `onset`: a frame whose screen changed, resolved and published; `steady`), when
#: its work started and when its frame block was written (CLOCK_MONOTONIC ns), the rig's part, the
#: tick it was written after (-1 for a first frame), whether a report showed it and that report's
#: refresh and tick, the GPU's draw, the work (rig + GPU), the first pixel out (blank where not
#: known), and whether it was shown at the refresh after the tick it was written after.
FRAME_COLUMNS = ("trial", "frame", "kind", "start_ns", "written_ns", "rig_ns", "tick_before",
                 "reported", "refresh", "report_tick", "gpu_ns", "work_ns", "first_pixel_ns",
                 "shown_next")
REFRESH_COLUMNS = ("refresh", "tick", "frame", "generation", "first_pixel_ns", "gpu_ns", "flags")
#: The pop-out, in wl-xtasks; its plan's first block; the two values shortened so a trial fits the
#: report ring (`tests/test_display_client.py`'s `_popout_spec`).
TASK = "tasks/popout_search.py"
PLAN = "training"
VALUES = {"inter_trial": 0.25, "timeout": 0.25}
#: How long a display may take to print its start line (direct's warm-up frames included).
START_TIMEOUT_S = 60.0
#: How long a display may take to end once asked.
STOP_TIMEOUT_S = 30.0
#: The newest reports left for a later read at a boundary, in seconds of refreshes: their first
#: pixels may not have arrived yet.
LAG_S = 0.25


# ---------------------------------------------------------------------------------------------
# The summary: read from the files alone
# ---------------------------------------------------------------------------------------------


def fits(work_ns: int, hz: int) -> bool:
    """Whether a frame's work fits inside one frame at `hz`: `work_ns × hz ≤ 10⁹`, in integers."""
    return work_ns * hz <= 1_000_000_000


def _rank(values: list[int], q: float) -> int | None:
    """The nearest-rank percentile `q` (0-1) of `values`, or `None` for none."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def _spread(values: list[int]) -> dict:
    return {"n": len(values), "p50": _rank(values, 0.50), "p99": _rank(values, 0.99),
            "p99_9": _rank(values, 0.999), "max": max(values) if values else None}


def _int(text: str) -> int | None:
    return None if text == "" else int(text)


def summarize(folder: Path) -> dict:
    """**The proof's summary from `folder`'s `frames.csv`, `refreshes.csv` and `run.json` alone**: the
    counts, the shares, the spreads, the latencies, and the verdict with its reasons."""
    folder = Path(folder)
    run = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    with open(folder / "frames.csv", newline="") as f:
        frames = [{k: (v if k == "kind" else _int(v)) for k, v in row.items()}
                  for row in csv.DictReader(f)]
    with open(folder / "refreshes.csv", newline="") as f:
        refreshes = [{k: _int(v) for k, v in row.items()} for row in csv.DictReader(f)]

    n = len(frames)
    late = sum(1 for r in refreshes if r["flags"] & LATE and not r["flags"] & IDLE)
    unreported = [f for f in frames if not f["reported"]]
    measured = [f for f in frames if f["work_ns"] is not None]
    fits_pass = sum(1 for f in measured if fits(f["work_ns"], PASS_HZ))
    fits_stretch = sum(1 for f in measured if fits(f["work_ns"], STRETCH_HZ))
    not_next = [f for f in frames if f["reported"] and not f["shown_next"]]
    lost = int(run.get("reports_lost", 0))
    dropped = int(run.get("frames_dropped", 0))

    def spread_of(column: str, rows) -> dict:
        return _spread([r[column] for r in rows if r[column] is not None])

    kinds = {}
    for kind in ("first", "onset", "steady"):
        rows = [f for f in measured if f["kind"] == kind]
        kinds[kind] = {"work": spread_of("work_ns", rows), "rig": spread_of("rig_ns", rows),
                       "gpu": spread_of("gpu_ns", rows)}
    over = [f for f in measured if not fits(f["work_ns"], STRETCH_HZ)]
    where = {"n": len(over), "rig_p50": _rank([f["rig_ns"] for f in over], 0.5),
             "gpu_p50": _rank([f["gpu_ns"] for f in over], 0.5),
             "by_kind": {k: sum(1 for f in over if f["kind"] == k) for k in ("first", "onset", "steady")},
             "rig_over_alone": sum(1 for f in over if not fits(f["rig_ns"], STRETCH_HZ)),
             "gpu_over_alone": sum(1 for f in over if not fits(f["gpu_ns"], STRETCH_HZ))}
    known = [f for f in frames if f["first_pixel_ns"] is not None]
    from_write = [f["first_pixel_ns"] - f["written_ns"] for f in known]
    from_wake = [f["first_pixel_ns"] - f["start_ns"] for f in known if f["kind"] != "first"]

    reasons: list[str] = []
    if n < MIN_FRAMES:
        reasons.append(f"{n} frames, fewer than the {MIN_FRAMES} the proof needs")
    if late:
        reasons.append(f"{late} late refresh{'es' if late != 1 else ''} while the rig streamed "
                       f"(the proof allows none)")
    if fits_pass * 1000 < n * SHARE_PER_MILLE:
        reasons.append(f"{fits_pass} of {n} frames' work inside 4.17 ms, under the 99.9% the proof "
                       f"needs")
    if not_next:
        reasons.append(f"{len(not_next)} frames not shown at the refresh after the tick they were "
                       f"written after")
    incomplete = []
    if unreported:
        incomplete.append(f"{len(unreported)} frames no report showed")
    if lost:
        incomplete.append(f"{lost} reports lost before they were read")
    if dropped:
        incomplete.append(f"{dropped} frames past the arrays made for them")
    reasons += incomplete
    direct = bool(run.get("direct"))
    timed = bool(run.get("present_timing_asked")) and bool(run.get("mode", {}).get("present_timing"))
    if not direct:
        verdict = "NOT THE PROOF"
    elif not timed:
        verdict = "NO PASS MARK"
    elif n < MIN_FRAMES or incomplete:
        verdict = "NO PROOF"
    elif reasons:
        verdict = "MISS"
    else:
        verdict = "PASS"
    return {
        "verdict": verdict, "passed": verdict == "PASS", "reasons": reasons,
        "display": run.get("display"), "direct": direct, "present_timing": timed,
        "refresh_mhz": run.get("refresh_mhz"), "frames": n,
        "trials": len({f["trial"] for f in frames}), "late": late,
        "unreported": len(unreported), "lost": lost, "dropped": dropped,
        "shown_next": sum(1 for f in frames if f["reported"] and f["shown_next"]),
        "not_shown_next": [(f["trial"], f["frame"]) for f in not_next][:20],
        "fits_4_17": fits_pass, "share_4_17": fits_pass / n if n else None,
        "fits_2_0": fits_stretch, "share_2_0": fits_stretch / n if n else None,
        "work": spread_of("work_ns", measured), "rig": spread_of("rig_ns", measured),
        "gpu": spread_of("gpu_ns", measured), "kinds": kinds, "over_2_0": where,
        "first_pixels_known": len(known), "first_pixels_unknown": n - len(known),
        "latency_from_write": _spread(from_write), "latency_from_wake": _spread(from_wake),
        "refreshes": len(refreshes), "run": run,
    }


def _ms(ns) -> str:
    return "-" if ns is None else f"{ns / 1e6:.3f} ms"


def _spread_text(s: dict) -> str:
    return (f"n {s['n']}: p50 {_ms(s['p50'])}, p99 {_ms(s['p99'])}, p99.9 {_ms(s['p99_9'])}, "
            f"max {_ms(s['max'])}")


def _pct(share) -> str:
    return "-" if share is None else f"{100 * share:.3f}%"


def summary_text(s: dict) -> str:
    """`summary.txt`: the verdict first, then what was run and what it found."""
    run = s["run"]
    hz = (s["refresh_mhz"] or 0) / 1000
    shown = s["display"] or "?"
    if not s["present_timing"] and run.get("present_timing_asked") is False:
        shown += " --no-present-timing"
    marks = (f"{s['frames']} frames, {s['late']} late, {s['fits_4_17']} of {s['frames']} frames' "
             f"work inside 4.17 ms ({_pct(s['share_4_17'])})")
    if s["verdict"] == "NOT THE PROOF":
        head = (f"NOT THE PROOF: a headless rehearsal on `wlx-display {shown}` at {hz:g} Hz, which "
                f"shows the tool runs end to end and nothing about the desktop's display: {marks}")
    elif s["verdict"] == "NO PASS MARK":
        head = (f"NO PASS MARK (reported only: no present timing): `wlx-display {shown}` at {hz:g} "
                f"Hz: {marks}")
    else:
        head = (f"{s['verdict']}: the desktop proof on `wlx-display {shown}` at {hz:g} Hz: {marks} "
                f"(the pass mark: at least {MIN_FRAMES} frames, none late, at least 99.9% inside "
                f"4.17 ms)")
    lines = [head]
    if s["reasons"]:
        lines.append("why: " + "; ".join(s["reasons"]))
    lines.append("")
    mode = run.get("mode", {})
    lines.append(f"what: the pop-out ({run.get('task', TASK)}, plan {run.get('plan', PLAN)}, values "
                 f"{run.get('values', VALUES)}), the simulated eye's seed {run.get('seed')}, through "
                 f"taskd.Session on display.Display; rig file {run.get('rig', '?')}")
    if mode:
        lines.append(f"mode, as the display reports it: {mode.get('width_px')} × {mode.get('height_px')} "
                     f"px at {hz:.3f} Hz, format {mode.get('format')} ({mode.get('bits')} bits), "
                     f"dithered {mode.get('dithered')}, present timing {mode.get('present_timing')}, "
                     f"panel {mode.get('panel')!r}, GPU {mode.get('gpu')}, driver {mode.get('driver')}")
    start = run.get("start") or {}
    if start.get("pacing"):
        lines.append(f"pacing: {start.get('pacing')}; images {start.get('images')}; "
                     f"drawer {start.get('drawer')}, transfer {start.get('transfer')}")
    lines.append(f"formats offered: {', '.join(run.get('formats_offered') or ['not read'])}")
    lines.append(f"format used: {run.get('format_used')}")
    for code, said in run.get("warnings", []):
        lines.append(f"warning {code}: {said}")
    lines.append("")
    lines.append(f"frames: {s['frames']} in {s['trials']} trials (at least {MIN_FRAMES} needed); "
                 f"refreshes reported: {s['refreshes']}; frames no report showed: {s['unreported']}; "
                 f"reports lost: {s['lost']}; frames past the arrays: {s['dropped']}")
    lines.append(f"late (refreshes flagged late while the rig streamed): {s['late']} late")
    lines.append(f"frame N at refresh N+1 (shown at the refresh after the tick it was written after): "
                 f"{s['shown_next']} of {s['frames']}; exceptions: "
                 f"{s['not_shown_next'] or 'none'}")
    lines.append("")
    lines.append("work (the rig's decision and write, tick wake to frame block written, plus the GPU's "
                 "draw of the refresh that showed it):")
    lines.append(f"  inside 4.17 ms (1/240 s; the pass mark, at least 99.9%): {s['fits_4_17']} of "
                 f"{s['frames']} ({_pct(s['share_4_17'])})")
    lines.append(f"  inside 2.0 ms (1/500 s; the stretch, reported, not a pass mark): {s['fits_2_0']} "
                 f"of {s['frames']} ({_pct(s['share_2_0'])})")
    lines.append(f"  work, every frame: {_spread_text(s['work'])}")
    lines.append(f"  the rig's part: {_spread_text(s['rig'])}")
    lines.append(f"  the GPU's draw: {_spread_text(s['gpu'])}")
    for kind, said in (("first", "a trial's first frame, timed from the trial's start"),
                       ("onset", "a frame whose screen changed: resolved and published"),
                       ("steady", "every other frame")):
        k = s["kinds"][kind]
        lines.append(f"  {kind} ({said}): work {_spread_text(k['work'])}; rig p50 "
                     f"{_ms(k['rig']['p50'])}, max {_ms(k['rig']['max'])}; GPU p50 "
                     f"{_ms(k['gpu']['p50'])}, max {_ms(k['gpu']['max'])}")
    o = s["over_2_0"]
    lines.append(f"  where the time goes, in the {o['n']} frames over 2.0 ms (the stretch): the rig's "
                 f"part p50 {_ms(o['rig_p50'])}, the GPU's p50 {_ms(o['gpu_p50'])}; the rig's part "
                 f"alone over 2.0 ms in {o['rig_over_alone']}, the GPU's alone in "
                 f"{o['gpu_over_alone']}; by kind: first {o['by_kind']['first']}, onset "
                 f"{o['by_kind']['onset']}, steady {o['by_kind']['steady']}")
    lines.append("")
    lines.append("decision to first pixel out (driver timestamps, not light):")
    lines.append(f"  first pixels known: {s['first_pixels_known']} of {s['frames']} frames "
                 f"({s['first_pixels_unknown']} unknown: none under no present timing or headless, "
                 f"or not yet arrived when read)")
    lines.append(f"  from the frame block written (the decision done): "
                 f"{_spread_text(s['latency_from_write'])}")
    lines.append(f"  from the tick wake (the decision begun; first frames left out): "
                 f"{_spread_text(s['latency_from_wake'])}")
    lines.append("")
    lines.append("Driver timestamps, not light. No number here is anything beyond this folder's files, "
                 "made by tools/display_proof.py.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------------------------


class Timed:
    """**A display client that times each frame** around `display.Display`: `frame` and `wait`
    delegate and write the moment into arrays made before the session (no list grows in a frame);
    `begin_trial` marks a trial's start (from the `run_trial` wrapper, outside its frames); `reports`
    delegates, and then -- at a boundary, never in a frame -- copies the reports of this client's own
    reading of the ring, all but the newest `lag`, whose first pixels may not have arrived. Every other
    call is the display's own."""

    wants_screens = True

    def __init__(self, inner, capacity: int, lag: int) -> None:
        import numpy as np

        from wl_xcon import shm

        self.inner = inner
        self.capacity = capacity
        self.lag = lag
        self.trial = np.zeros(capacity, dtype=np.int64)
        self.frame_no = np.zeros(capacity, dtype=np.int64)
        self.onset = np.zeros(capacity, dtype=np.int64)
        self.start = np.zeros(capacity, dtype=np.int64)
        self.written = np.zeros(capacity, dtype=np.int64)
        self.tick_before = np.zeros(capacity, dtype=np.int64)
        self.n = 0
        self.dropped = 0
        self._trial = 0
        self._start = 0
        self._tick = -1
        #: Each trial's window of reports: the cursor at its start and the reports written at its end.
        self.windows: list[list[int]] = []
        self._buf = shm.ReportBuffer(256)
        self._cursor: int | None = None
        self.rows: list = []
        self.lost = 0

    # ---- the trial's frames ---------------------------------------------------------------------

    def frame(self, frame: int, generation: int, screen) -> None:
        self.inner.frame(frame, generation, screen)
        written = time.monotonic_ns()
        i = self.n
        if i < self.capacity:
            self.written[i] = written
            self.start[i] = self._start
            self.frame_no[i] = frame
            self.trial[i] = self._trial
            self.onset[i] = screen is not None
            self.tick_before[i] = self._tick
            self.n = i + 1
        else:
            self.dropped += 1

    def wait(self) -> int:
        tick = self.inner.wait()
        self._start = time.monotonic_ns()
        self._tick = tick
        return tick

    # ---- the boundaries ---------------------------------------------------------------------

    def begin_trial(self) -> None:
        self._trial += 1
        self._tick = -1
        region = self.inner._region
        since = self.inner._since if region is not None else 0
        self.windows.append([since, since])
        self._start = time.monotonic_ns()

    def end_trial(self) -> None:
        region = self.inner._region
        if region is not None and self.windows:
            self.windows[-1][1] = region.reports_written()

    def reports(self, into) -> int:
        if self._cursor is None:
            self._cursor = self.inner._since
        rows = self.inner.reports(into)
        self.collect(self.lag)
        return rows

    def collect(self, keep_back: int) -> None:
        """This client's own copy of the ring, from its own cursor, all but the newest
        `keep_back`; at a boundary, never in a frame."""
        import numpy as np

        region = self.inner._region
        if region is None or self._cursor is None:
            return
        buf = self._buf
        while True:
            written = region.reports_written()
            if written - self._cursor <= keep_back:
                return
            before = self._cursor
            self._cursor = region.read_reports(before, buf)
            self.lost += buf.lost
            if buf.count:
                index = np.arange(self._cursor - buf.count, self._cursor, dtype=np.int64)
                columns = [getattr(buf, c)[:buf.count].copy() for c in REFRESH_COLUMNS]
                self.rows.append(np.stack([index, *columns], axis=1))
            if self._cursor >= written:
                return

    # ---- the rest is the display's ---------------------------------------------------------

    def mode(self):
        return self.inner.mode()

    def begin(self, setup) -> None:
        self.inner.begin(setup)

    def show(self, screen, *, change: bool) -> int:
        return self.inner.show(screen, change=change)

    def idle(self) -> None:
        self.inner.idle()

    def alive(self) -> bool:
        return self.inner.alive()

    def close(self) -> None:
        self.inner.close()


def _sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _xtasks(given: str | None) -> Path:
    for candidate in ([Path(given)] if given else [ROOT / "wl-xtasks", ROOT.parent / "wl-xtasks"]):
        if (candidate / TASK).is_file():
            return candidate.resolve()
    raise SystemExit(f"display_proof: no wl-xtasks checkout holding {TASK} "
                     f"({given or 'at this repository root or beside it'})")


def _formats_offered(binary: Path, out: Path) -> tuple[list[str], dict | None]:
    """`wlx-display list --json` (it takes no output), kept as `list.json`: the formats the first
    output's surface offers, each `FORMAT COLOR_SPACE`."""
    try:
        done = subprocess.run([str(binary), "list", "--json"], capture_output=True, text=True,
                              timeout=120)
    except (OSError, subprocess.TimeoutExpired) as failed:
        return [f"not read: {failed}"], None
    if done.returncode != 0:
        return [f"not read: {done.stderr.strip()}"], None
    (out / "list.json").write_text(done.stdout, encoding="utf-8")
    listed = json.loads(done.stdout)
    for gpu in listed.get("gpus", []):
        for output in gpu.get("outputs", []):
            formats = output.get("surface", {}).get("formats", [])
            return ([f"{f['format']} {f['color_space']}" for f in formats]
                    or ["none listed"]), {"gpu": gpu.get("name"), "output": output.get("name")}
    return ["no output listed"], None


def _first_line(path: Path, proc: subprocess.Popen, timeout_s: float) -> dict:
    until = time.monotonic() + timeout_s
    while time.monotonic() < until:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        if "\n" in text:
            return json.loads(text.splitlines()[0])
        if proc.poll() is not None:
            break
        time.sleep(0.05)
    proc.kill() if proc.poll() is None else None
    raise SystemExit(f"display_proof: the display printed no start line in {timeout_s:g} s "
                     f"(exit {proc.poll()})")


def _stop(proc: subprocess.Popen) -> int:
    if proc.poll() is None:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(STOP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    return proc.returncode


def _frames_table(timed: Timed, table) -> list[tuple]:
    """Each trial frame joined to the report that showed it: the first report in its trial's window,
    streaming and not late, naming its frame number."""
    import numpy as np

    index, refresh, tick, frame_col, flags = (table[:, 0], table[:, 1], table[:, 2], table[:, 3],
                                              table[:, 7])
    fp_col, gpu_col = table[:, 5], table[:, 6]
    shown_at: dict[tuple[int, int], int] = {}
    for t, (lo, hi) in enumerate(timed.windows, start=1):
        rows = np.flatnonzero((index >= lo) & (index < hi) & ((flags & (LATE | IDLE)) == 0))
        for r in rows:
            shown_at.setdefault((t, int(frame_col[r])), int(r))
    out = []
    for i in range(timed.n):
        trial, frame = int(timed.trial[i]), int(timed.frame_no[i])
        start, written, before = int(timed.start[i]), int(timed.written[i]), int(timed.tick_before[i])
        kind = "first" if before < 0 else ("onset" if timed.onset[i] else "steady")
        rig = written - start
        r = shown_at.get((trial, frame))
        if r is None:
            out.append((trial, frame, kind, start, written, rig, before, 0, "", "", "", "", "", 0))
            continue
        gpu = int(gpu_col[r])
        fp = int(fp_col[r])
        next_ok = int(refresh[r]) == int(tick[r]) + 1 and (before < 0 or int(tick[r]) == before)
        out.append((trial, frame, kind, start, written, rig, before, 1, int(refresh[r]), int(tick[r]),
                    gpu, rig + gpu, "" if fp == 0 else fp, int(next_ok)))
    return out


def run(a: argparse.Namespace) -> int:  # noqa: C901 - one run, in order
    import numpy as np

    from wl_xcon import display, shm, taskd, viewport, warnlist
    from wl_xcon.actor import Box
    from wl_xcon.bounds import Bounds, Ceiling, Floor
    from wl_xcon.cli import _load_rig
    from wl_xcon.dio import Simulated as Card
    from wl_xcon.geometry import Patch
    from wl_xcon.link import Simulated, Stop
    from wl_xcon.photometry import SRGB
    from wl_xcon.taskd import Session, SessionSpec
    from wl_xcon.welfare import Deployment, Simulated as Pump

    display_args = shlex.split(a.display)
    direct = display_args[:1] == ["direct"]
    out = Path(a.out)
    if not direct and "rehearsal" not in out.name:
        raise SystemExit(f"display_proof: a run on `wlx-display {a.display}` is a rehearsal, not the "
                         f"proof: write it into a folder whose name says so (\"rehearsal\"), not "
                         f"{out.name!r}")
    if a.no_present_timing and not direct:
        raise SystemExit("display_proof: --no-present-timing is an option of direct alone")
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"display_proof: {out} is not empty; a run writes into a folder of its own")
    out.mkdir(parents=True, exist_ok=True)
    binary = Path(a.binary)
    if not binary.is_file():
        raise SystemExit(f"display_proof: {binary} is not built (cargo build --release in display/)")
    rig_path = Path(a.rig).resolve()
    rig = _load_rig(rig_path)
    xtasks = _xtasks(a.xtasks)
    offered, listed = _formats_offered(binary, out)

    command = [str(binary), *display_args, *(["--no-present-timing"] if a.no_present_timing else []),
               "--seconds", f"{a.seconds:g}", "--path", a.path]
    print("display_proof: " + " ".join(shlex.quote(c) for c in command), flush=True)
    stdout = open(out / "display.jsonl", "w", encoding="utf-8")
    stderr = open(out / "display.err", "w", encoding="utf-8")
    proc = subprocess.Popen(command, stdout=stdout, stderr=stderr)
    timed = None
    failure = None
    try:
        start = _first_line(out / "display.jsonl", proc, START_TIMEOUT_S)
        client = display.Display(a.path)
        mode = client.mode()
        hz = mode.refresh_mhz / 1000
        capacity = a.refreshes + int(60 * hz)
        timed = Timed(client, capacity, lag=max(1, math.ceil(LAG_S * hz)))
        pixels = (mode.width_px, mode.height_px)
        direct_view = rig.direct()
        task_patch, flip_patch = rig.task_patch, rig.flip_patch
        if a.patch_px is not None:
            task_patch = Patch(task_patch.corner, a.patch_px, a.patch_px)
            flip_patch = Patch(flip_patch.corner, a.patch_px, a.patch_px)
        setup = display.Setup(viewports=viewport.viewports(rig, direct_view, pixels=pixels),
                              calibration=SRGB, task_patch=task_patch, flip_patch=flip_patch,
                              pixels=pixels)
        warnings = [(e.code, e.detail) for e in warnlist.of_display(mode, rig)]

        class Enough(Simulated):
            """Stops the run at the first boundary that finds the frames asked for."""

            stopped = False

            def drain(self) -> list:
                if not self.stopped and timed.n >= a.refreshes:
                    self.stopped = True
                    self.queue(Stop(by=Box("tools/display_proof.py")))
                return super().drain()

        bounds = Bounds(subject="A", ceilings={
            "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
            "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s")},
            minima={"daily_fluid": Floor(value=250.0, unit="mL")})
        values = dict(VALUES)
        spec = SessionSpec(
            task=str(xtasks / TASK), allocation=str(ROOT / "tasks" / "allocation.py"),
            root=out / "session", session_id=time.strftime("%Y-%m-%d") + "_01", subject="A",
            trials=10_000, frame_period=mode.frame_period, seed=a.seed, values=values, bounds=bounds,
            already_delivered_today=0.0, deployment=Deployment.RIG_FIXED, geometry=direct_view,
            session_kind="training", calibration=SRGB, plan=PLAN)
        session = Session(spec, card=Card(), pump=Pump(), link=Enough(), display=timed,
                          display_setup=setup)
        session.left_cage(at=session.wall_now())
        session.head_fixed(at=session.wall_now())

        real_run_trial = taskd.run_trial

        def run_trial(*args, **kw):
            timed.begin_trial()
            try:
                return real_run_trial(*args, **kw)
            finally:
                timed.end_trial()

        taskd.run_trial = run_trial
        gc.collect()
        gc.disable()
        try:
            session.run()
        finally:
            gc.enable()
            taskd.run_trial = real_run_trial
        time.sleep(max(0.5, 30 / hz))
        timed.collect(0)
        client.close()
    except SystemExit as refused:
        failure = str(refused)
    finally:
        code = _stop(proc)
        stdout.close()
        stderr.close()
        # `direct` removes its region as it ends; `offscreen --paced`, ended by the signal, leaves
        # it. The display this run started on this path has ended, so what is left there is its.
        Path(a.path).unlink(missing_ok=True)
    if failure is not None or timed is None:
        print(f"display_proof: {failure}", file=sys.stderr)
        return 2
    lines = (out / "display.jsonl").read_text(encoding="utf-8").splitlines()
    end = json.loads(lines[-1]) if len(lines) > 1 else None

    table = (np.concatenate(timed.rows) if timed.rows
             else np.zeros((0, 1 + len(REFRESH_COLUMNS)), dtype=np.int64))
    with open(out / "refreshes.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(REFRESH_COLUMNS)
        k = REFRESH_COLUMNS.index("first_pixel_ns")
        for row in table[:, 1:].tolist():
            row[k] = "" if row[k] == shm.FIRST_PIXEL_UNKNOWN else row[k]
            w.writerow(row)
    with open(out / "frames.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(FRAME_COLUMNS)
        w.writerows(_frames_table(timed, table))
    used = start.get("format") or mode.format
    record = {
        "display": a.display, "direct": direct, "present_timing_asked": not a.no_present_timing,
        "command": command, "display_exit": code, "start": start, "end": end,
        "mode": dataclasses.asdict(mode), "refresh_mhz": mode.refresh_mhz,
        "refreshes_asked": a.refreshes, "reports_lost": timed.lost, "frames_dropped": timed.dropped,
        "formats_offered": offered, "formats_listed_for": listed, "format_used": used,
        "warnings": warnings, "seed": a.seed, "task": f"wl-xtasks {TASK}", "plan": PLAN,
        "values": dict(VALUES), "rig": str(rig_path.relative_to(ROOT)) if rig_path.is_relative_to(ROOT)
        else str(rig_path), "pixels": list(pixels), "patch_px": [task_patch.width_px,
                                                                  flip_patch.width_px],
        "trials": len(timed.windows), "stopped_because": session.stopped_because,
        "script_sha256": _sha256(Path(__file__)), "rig_sha256": _sha256(rig_path),
        "binary_sha256": _sha256(binary), "commit": os.environ.get("WLX_PROOF_COMMIT"),
        "host": os.uname().nodename, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "timestamps": "driver timestamps, not light",
    }
    (out / "run.json").write_text(json.dumps(record, indent=1, default=repr) + "\n",
                                  encoding="utf-8")
    text = summary_text(summarize(out))
    (out / "summary.txt").write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--summarize", type=Path, help="write summary.txt again from a run's folder")
    p.add_argument("--rig", type=Path)
    p.add_argument("--refreshes", type=int, default=MIN_FRAMES)
    p.add_argument("--out", type=Path)
    p.add_argument("--no-present-timing", action="store_true")
    p.add_argument("--display", default="direct",
                   help='the display\'s mode and its options: "direct" (the proof), or '
                        '"offscreen --paced HZ [--pixels W,H]" (a rehearsal)')
    p.add_argument("--path", default="/dev/shm/wlx-display-proof")
    p.add_argument("--seed", type=int, default=5)
    p.add_argument("--seconds", type=float, default=120.0,
                   help="the display's own end, past which it stops by itself (and direct's "
                        "watchdog 15 s later); the run stops it sooner")
    p.add_argument("--xtasks")
    p.add_argument("--binary", default=str(ROOT / "display" / "target" / "release" / "wlx-display"))
    p.add_argument("--patch-px", type=int)
    a = p.parse_args(argv)
    if a.summarize is not None:
        text = summary_text(summarize(a.summarize))
        (a.summarize / "summary.txt").write_text(text, encoding="utf-8")
        print(text, end="")
        return 0
    if a.rig is None or a.out is None:
        p.error("--rig and --out are needed for a run")
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
