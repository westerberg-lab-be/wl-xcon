"""The rig service's client of the display (build E's Task 6; its design §5.8, ADR-0013).

`display.Paced` paces a trial's world on a `display.Client`: on a frame whose screen changed it
resolves the screen once (`screen.Resolver`) and publishes its layout, then it writes the frame and
waits for the display's tick. **A frame whose screen did not change builds nothing**, measured two
ways, since neither sees all (the plan's Global Constraints): by `tests/_builds.py::built_on`, which
reads every Python function the frame runs and cannot see a C call allocate, and by `tracemalloc`'s
peak over 2000 frames, which sees what any call keeps.

The clients: `NoOp` (every simulated session's: every frame on time, nothing resolved), `Absent`
(refuses), and `Display`, the shared-memory client, run here against a region made by the test and a
paced peer: `wlx-peer post-ticks` (tests marked `display`, no GPU), or `wlx-display offscreen --paced`
itself (`display_gpu`). The `display` and `display_gpu` tests need Linux on x86-64 and the built
`display/` programs (`tests/conftest.py`); each makes its own region under `/dev/shm`.
"""

from __future__ import annotations

import gc
import json
import os
import select
import signal
import subprocess
import sys
import threading
import time
import tracemalloc
import uuid
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

import _display_match as match
from _builds import built_on
from _demo import XTASKS
from _rig import DIRECT, RIG
from wl_xcon import display, look, screen, shm, taskd, viewport
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.dio import Simulated as Card
from wl_xcon.geometry import Patch
from wl_xcon.actor import Box
from wl_xcon.link import SCHEMA, Simulated, Stop
from wl_xcon.photometry import SRGB, Gray
from wl_xcon.run import Fault, Quiet, run_trial
from wl_xcon.task import After, Hide, On, Outcome, Show, State, Stimulus, Trial, Update
from wl_xcon.taskd import Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump

display_mark = pytest.mark.display
gpu_mark = pytest.mark.display_gpu

FRAME = 1 / 240
#: The panel a display here draws: the rig's at a 64 × 36 grid, small enough for a software device to
#: draw a 500 Hz refresh in its half-period (as `tests/test_display_loop.py` draws it); 4 px patches.
PIXELS = (64, 36)
SETUP = display.Setup(viewports=viewport.viewports(RIG, DIRECT, pixels=PIXELS), calibration=SRGB,
                      task_patch=Patch("bottom-left", 4, 4), flip_patch=Patch("bottom-right", 4, 4),
                      pixels=PIXELS)
#: A layout slot that holds the setup (its transfer tables are most of a message: about 55 kB on
#: the standard) and a few items, and a frame block for 64.
SLOT_BYTES = 1 << 16
MAX_ITEMS = 64
#: How long a program may take to make its region and open its device.
START_TIMEOUT_S = 60


def _disc(name: str, at: tuple, gray: float = 60.0) -> Stimulus:
    return Stimulus(name, at=at, looks=look.Look(shape=look.Circle(size=2.0),
                                                 fill=look.Flat(color=Gray(gray))))


DISC, BAR = _disc("disc", (-4.0, 2.0)), _disc("bar", (5.0, -3.0), gray=45.0)
#: **A trial whose screen changes four times**: the disc on at frame 1, the bar beside it at the
#: frame after 50 ms, the disc off 50 ms later, the bar moved (an `Update`, which shows a new object
#: under the same name) 50 ms after that, then 50 ms with the bar alone; nothing else happens.
CHANGES = Trial(start="a", background=Gray(20.0), states=[
    State("a", enter=[Show(DISC)], go=[On(After(0.05), "b")]),
    State("b", enter=[Show(BAR)], go=[On(After(0.05), "c")]),
    State("c", enter=[Hide("disc")], go=[On(After(0.05), "d")]),
    State("d", enter=[Update("bar", at=(6.0, -2.0))], go=[On(After(0.05), Outcome.CORRECT)]),
])
#: Its change frames at `FRAME`: each state's entry actions take effect the frame after its edge.
CHANGE_FRAMES = (1, 13, 25, 37)
#: **A trial that shows one thing and waits**: the frames between its first and its end change
#: nothing, which is what the measures below need.
STILL = Trial(start="s", background=Gray(20.0), states=[
    State("s", enter=[Show(DISC), Show(BAR)], go=[On(After(60.0), Outcome.CORRECT)])])


def _resolver(trial: Trial, frame_period: float = FRAME) -> screen.Resolver:
    return screen.Resolver(trial, DIRECT, SRGB, frame_period)


class Drawing(display.NoOp):
    """**A no-op display that wants screens**, as `Display` does, and keeps each one shown: the
    frame each `show` was asked on and whether it was a change."""

    wants_screens = True

    def __init__(self, mode: display.Mode) -> None:
        super().__init__(mode)
        self.shown: list[tuple[int, bool]] = []

    def show(self, shown, *, change: bool) -> int:
        self.shown.append((shown.frame, change))
        return super().show(shown, change=change)


def _drawing() -> Drawing:
    return Drawing(display.NoOp.at_period(FRAME).mode())


def _rows(client, capacity: int = 4096) -> dict[str, np.ndarray]:
    into = shm.ReportBuffer(capacity)
    client.reports(into)
    n = into.count
    return {name: getattr(into, name)[:n].copy() for name in shm.ReportBuffer.COLUMNS}


# ---------------------------------------------------------------------------
# The no-op display and the absent one
# ---------------------------------------------------------------------------


def test_noop_runs_every_frame_on_time_and_resolves_nothing(monkeypatch):
    """**The no-op display** (the design's §5.1; the plan's Call 9): a trial paced on it runs every
    frame, each shown at the next refresh, once, in order, none late; and with `wants_screens` false
    nothing is resolved, on a change frame or any other, so no simulated session meets a resolve it
    never met before."""
    def refused(*args, **kwargs):
        raise AssertionError("the no-op display resolved a screen")

    monkeypatch.setattr(screen.Resolver, "resolve", refused)
    noop = display.NoOp.at_period(FRAME)
    paced = display.Paced(Quiet(), noop, _resolver(CHANGES))

    result = run_trial(CHANGES, paced, FRAME)
    paced.ended()

    assert result.outcome is Outcome.CORRECT and result.frames == 48
    rows = _rows(noop)
    # Every frame of the trial, then the between-trials screen, idle.
    trial = slice(0, result.frames)
    assert rows["frame"][trial].tolist() == list(range(1, result.frames + 1))
    assert rows["refresh"].tolist() == list(range(1, result.frames + 2))
    assert np.array_equal(rows["tick"], rows["refresh"] - 1)
    assert not (rows["flags"][trial] & (shm.LATE | shm.IDLE | shm.QUIET)).any()
    assert rows["flags"][-1] & shm.IDLE and rows["frame"][-1] == result.frames
    # One generation a change, the trial's first frame one of them.
    assert sorted(set(rows["generation"][trial].tolist())) == [1, 2, 3, 4]
    assert noop.alive() and noop.mode().frame_period == pytest.approx(FRAME, rel=1e-12)


def test_a_late_refresh_on_the_no_op_display_repeats_the_frame_before():
    """A late refresh, as the no-op display is made to show one (`late_at`), shows the frame
    before again, flagged `LATE`, and the frame written is shown at the refresh after: no frame
    number skipped, none shown twice but the repeat (the design's §2 item 6)."""
    noop = display.NoOp.at_period(FRAME).late_at(3, 7)
    paced = display.Paced(Quiet(), noop, _resolver(STILL))
    visible = {"disc": DISC, "bar": BAR}
    for frame in range(1, 11):
        paced.display(visible, frame)

    rows = _rows(noop)
    late = (rows["flags"] & shm.LATE) != 0
    assert rows["refresh"].tolist() == list(range(1, 13))
    assert np.flatnonzero(late).tolist() == [2, 6]
    assert rows["frame"].tolist() == [1, 2, 2, 3, 4, 5, 5, 6, 7, 8, 9, 10]
    assert rows["frame"][~late].tolist() == list(range(1, 11))


def test_absent_refuses_with_its_sentence():
    """**`Absent`** (CLAUDE.md: a safety component's absence fails): every use refuses with
    `Unwired`, its sentence the one it was made with, never a quiet nothing."""
    why = "the display process runs on Linux only"
    absent = display.Absent(why)
    uses = [
        lambda: absent.wants_screens, absent.mode, lambda: absent.begin(SETUP),
        lambda: absent.show(None, change=True), lambda: absent.frame(1, 1, None), absent.wait,
        absent.idle, lambda: absent.reports(shm.ReportBuffer(1)), absent.alive, absent.close,
        lambda: absent.missed, lambda: absent.restarts,
    ]
    for use in uses:
        with pytest.raises(display.Unwired, match=why):
            use()
    with pytest.raises(display.Unwired, match=why):
        display.Paced(Quiet(), absent, _resolver(STILL))


class _Beating:
    """A region as `Display`'s boundary reads it, and nothing more: its instance and its heartbeat
    (`shm.Region.heartbeat_ns`), so `alive` runs with no `/dev/shm`, no peer and no Linux."""

    instance = 7

    def __init__(self, beat_ns: int) -> None:
        self.beat_ns = beat_ns

    def heartbeat_ns(self) -> int:
        return self.beat_ns


def test_a_display_is_alive_only_while_its_heartbeat_is_fresh(monkeypatch):
    """**`alive()` reads the heartbeat's age** (`Display._beating`): a display whose region is still
    the one attached is alive while its last heartbeat is under `STALL_S` old, and not before its
    first one (0) or once it is older; **a display suspect since a stall is cleared only by a fresh
    heartbeat** at a boundary. Both were reached only by the `display_gpu` tests CI deselects."""
    monkeypatch.setattr(shm, "instance_at", lambda path: _Beating.instance)
    client = display.Display("/nonexistent/wlx-display-client-beating")
    stale = int(display.STALL_S * 1e9) + 1_000_000_000
    try:
        for beat, alive in ((time.monotonic_ns(), True), (0, False),
                            (time.monotonic_ns() - stale, False)):
            client._region = _Beating(beat)
            assert client.alive() is alive, (beat, alive)

        for beat, suspect in ((0, True), (time.monotonic_ns() - stale, True),
                              (time.monotonic_ns(), False)):
            client._region, client._suspect = _Beating(beat), True
            client.alive()
            assert client._suspect is suspect, (beat, suspect)
    finally:
        client._region = None


class _Detecting(Quiet):
    """A world with something of its own beyond a `run.World`'s methods, as `Tracked` has its
    detector."""

    detector = object()


def test_what_a_paced_world_is_asked_beyond_a_world_is_its_worlds():
    """**`Paced` hands on whatever else is asked of it to the world it wraps** (`Paced.__getattr__`:
    a `Tracked` world's detector, a demo's source), so a session reads its world through the pacing;
    a name the world lacks is an `AttributeError`, and a `Paced` not yet given its world (unpickled,
    or asked during its making) answers `AttributeError`, never recursing into itself."""
    world = _Detecting()
    paced = display.Paced(world, display.NoOp.at_period(FRAME), _resolver(STILL))

    assert paced.detector is world.detector
    with pytest.raises(AttributeError, match="no_such_thing"):
        paced.no_such_thing
    unmade = display.Paced.__new__(display.Paced)
    with pytest.raises(AttributeError, match="detector"):
        unmade.detector
    assert not hasattr(unmade, "world")


def test_a_change_resolves_once_and_publishes_once(monkeypatch):
    """**Only a frame whose screen changed resolves and publishes** (the design's §4 A): `show` is
    asked once on each onset or offset frame and on none of the frames between, and the screen is
    resolved exactly as often; then once more at the trial's boundary, for the screen between trials
    (`Resolver.between`: the trial's background, nothing on it, unless its task sets one; DISP-35)."""
    resolved = []
    real, real_between = screen.Resolver.resolve, screen.Resolver.between

    def counted(self, visible, values, frame=0, onsets=None):
        resolved.append(frame)
        return real(self, visible, values, frame, onsets)

    def counted_between(self, values, frame=0):
        resolved.append(frame)
        return real_between(self, values, frame)

    monkeypatch.setattr(screen.Resolver, "resolve", counted)
    monkeypatch.setattr(screen.Resolver, "between", counted_between)
    drawing = _drawing()
    paced = display.Paced(Quiet(), drawing, _resolver(CHANGES))

    result = run_trial(CHANGES, paced, FRAME)
    assert result.outcome is Outcome.CORRECT
    assert drawing.shown == [(frame, True) for frame in CHANGE_FRAMES]
    assert resolved == list(CHANGE_FRAMES)

    paced.ended()
    assert drawing.shown[-1] == (result.frames, True) and resolved[-1] == result.frames
    assert len(drawing.shown) == len(CHANGE_FRAMES) + 1


def test_a_frame_with_no_change_builds_nothing():
    """**Every function a frame with no change runs builds nothing** (CLAUDE.md: "Inside trial
    loops: no allocation"), read whole by `built_on`: `Paced.display`, what is shown compared by
    index, the frame written and the tick waited for on the no-op display, and the world's own
    `display`. The trial's first frame, a change, is played first."""
    paced = display.Paced(Quiet(), display.NoOp.at_period(FRAME), _resolver(STILL))
    visible = {"disc": DISC, "bar": BAR}
    paced.display(visible, 1)

    assert built_on(paced.display, visible, 2) == []
    assert built_on(paced.display, visible, 3) == []


#: Frames played, traced, before `tracemalloc` measures: the first a change, and enough after it
#: that every cache a frame fills is full.
TRACED_WARM_UP = 600
#: Where the code measured lives: what it keeps is read from the snapshots by file, so the
#: measure's own numbers (its frame count, the readings it takes) are never counted as a frame's.
_PACKAGE = str(Path(display.__file__).parent)


def _peaks(build, visible, frames: int) -> tuple[int, int, list]:
    """**`tracemalloc` over the frames of the `Paced` that `build()` makes, traced from before it is
    made**, the collector off: after `TRACED_WARM_UP` frames, the peak above the memory traced as
    each window began, over a window of `frames // 10` frames and then over one of `frames`; and what
    `wl_xcon` holds after them that it did not before (`compare_to` by file, growth only).

    **Why it is built traced, and why each snapshot follows a collection** (build E's Task 7c): one
    frame's replacing another's counter must read as nothing kept. Since Python 3.14 a one-digit int
    comes from a freelist of freed ones (`_Py_FREELIST_POP(PyLongObject, ints)` in CPython's
    `Objects/longobject.c` at v3.14.0; none at v3.13.9), and `tracemalloc` moves a reused block's
    trace to where it is used again only if the block was traced already (`_PyTraceMalloc_TraceRef`
    in `Python/tracemalloc.c` at v3.14.0; all three read 2026-11-22). A counter made before
    tracing began is freed into that freelist untraced and handed on, untraced, to the next number
    made: `Region._seq` read as untraced at the first snapshot and traced at `shm.py`'s
    `self._seq = seq + 2` at the second, `+32 (+1)` in `shm.py`, nothing kept (wh-dws0, 3.14.8). So
    everything a frame touches is made with tracing on. And a freed number waiting in a freelist is
    still a traced block, counted where it was last used: the no-op display read `+32 (+1)` in
    `display.py` for one. A full collection empties the freelists (`_PyGC_ClearAllFreeLists` in
    `Python/gc.c` at v3.14.0), so each snapshot holds only what is live. A frame that keeps
    anything, numbers included, still reads as kept: what it keeps is live, and traced where it was
    made.

    **What it holds is nothing kept and a bounded peak** (build E's whole-build review, M8), which is
    the plan's chosen measure ("peak unchanged"), not "no allocation": an allocation made and freed
    inside one frame, in C, reads the same over 200 frames as over 2000, so neither this nor
    `built_on` sees it.

    **The windows run with no line tracer** (build E's sweep fix): under the mutation gate's map,
    coverage's C tracer (`core = ctrace`, `tools/suite_progress/coverage.ini`) files a line it sees
    for the first time in the test's context in its own data, and `tracemalloc` charges that
    allocation to the frame executing, the traced line's own file in `wl_xcon`, so no filter by file
    can set it apart. A line a frame first reaches inside the windows reads as kept: on the display
    `count=153 (+2)` on two of the 36 map runs of `a0afe393`'s sweep, where a paced peer's timing
    decides when a late refresh first comes, and at will on the no-op display, a late refresh made
    inside the windows (`test_a_late_refresh_first_met_inside_the_measure_keeps_nothing`). So the
    tracer (`sys.gettrace()`, `None` outside a coverage run) is set aside for the windows and put
    back after them: what is measured is a frame as the rig runs it, and the warm-up, traced, still
    shows the map what a frame reaches."""
    gc.collect()
    gc.disable()
    tracemalloc.start()
    try:
        paced = build()
        frame = 1
        while frame <= TRACED_WARM_UP:
            paced.display(visible, frame)
            frame += 1
        tracer = sys.gettrace()
        sys.settrace(None)
        try:
            gc.collect()
            before = tracemalloc.take_snapshot()
            excess = []
            for window in (frames // 10, frames):
                tracemalloc.reset_peak()
                base = tracemalloc.get_traced_memory()[0]
                stop = frame + window
                while frame < stop:
                    paced.display(visible, frame)
                    frame += 1
                excess.append(tracemalloc.get_traced_memory()[1] - base)
            gc.collect()
            after = tracemalloc.take_snapshot()
        finally:
            sys.settrace(tracer)
    finally:
        tracemalloc.stop()
        gc.enable()
    kept = [stat for stat in after.compare_to(before, "filename")
            if stat.size_diff > 0 and stat.traceback[0].filename.startswith(_PACKAGE)]
    return excess[0], excess[1], kept


def test_a_frame_allocates_nothing_at_its_peak():
    """**What a frame's calls allocate, C calls included** (`tracemalloc`, which `built_on` cannot
    replace): after a warm-up, the peak over 2000 frames with no change is the peak over their first
    200, and nothing is kept, on the no-op display."""
    visible = {"disc": DISC, "bar": BAR}

    early, late, kept = _peaks(
        lambda: display.Paced(Quiet(), display.NoOp.at_period(FRAME), _resolver(STILL)), visible,
        2000)

    assert kept == []
    assert late <= early, (early, late)


def test_a_late_refresh_first_met_inside_the_measure_keeps_nothing():
    """**A frame's late path, first run inside the measured windows, keeps nothing** -- the case a
    paced peer's jitter makes on the display at random (`_peaks`' last paragraph), made here at a
    refresh of the first window on the no-op display (`NoOp.late_at`), so the mutation gate's map,
    a coverage run, meets it every time: two of its lines, never reached in the warm-up, read as
    kept there until the windows ran untraced."""
    visible = {"disc": DISC, "bar": BAR}
    late_refresh = TRACED_WARM_UP + 50

    early, late, kept = _peaks(
        lambda: display.Paced(Quiet(), display.NoOp.at_period(FRAME).late_at(late_refresh),
                              _resolver(STILL)), visible, 2000)

    assert kept == []
    assert late <= early, (early, late)


# ---------------------------------------------------------------------------
# Telemetry: the reports at the boundary (design §5.2 item 4)
# ---------------------------------------------------------------------------


def _bounds() -> Bounds:
    return Bounds(
        subject="A",
        ceilings={"reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
                  "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s")},
        minima={"daily_fluid": Floor(value=250.0, unit="mL")})


def _spec(root: Path, **over) -> SessionSpec:
    fields = dict(
        task="tasks/fixation_detection.py", allocation="tasks/allocation.py", root=root,
        session_id="2027-01-14_01", subject="A", trials=2, frame_period=FRAME, seed=3,
        # Each trial inside the display's ring (four seconds of refreshes): its reports all read.
        values={"fix_acquisition": 2.0, "fix_hold": 0.3, "response_deadline": 0.6,
                "target_hold": 0.2},
        bounds=_bounds(), already_delivered_today=0.0, deployment=Deployment.RIG_FIXED,
        geometry=DIRECT, session_kind="training", calibration=SRGB)
    fields.update(over)
    return SessionSpec(**fields)


def _opened(spec: SessionSpec, **kw) -> Session:
    session = Session(spec, card=Card(), pump=Pump(), **kw)
    session.wall_clock = lambda: 1_700_000_000.0 + session.now()
    session.left_cage(at=session.wall_now())
    session.head_fixed(at=session.wall_now())
    return session


def test_late_frames_reach_telemetry_at_the_boundary(tmp_path):
    """**The display's reports reach telemetry, read at each boundary, never in a frame** (the
    design's §5.2 item 4): a no-op display made to show refreshes 5 and 9 late, both in the first
    trial. The frame published after it says 2 late in the last trial and 2 in the session; after the
    second trial, 0 in the last and still 2 in the session; none lost; the display alive, at the
    session's refresh, its format the no-op's; schema 25."""
    noop = display.NoOp.at_period(FRAME).late_at(5, 9)
    link = Simulated()
    session = _opened(_spec(tmp_path), link=link, display=noop)

    session.run()

    frames = [frame for frame in link.published if frame.display is not None]
    assert SCHEMA == 33 and all(frame.schema == 33 for frame in link.published)
    after_first = [frame for frame in frames if frame.trial_index == 1]
    assert after_first, [frame.trial_index for frame in frames]
    row = after_first[0].display
    assert (row.late_last_trial, row.late_session, row.unread_last_trial) == (2, 2, 0)
    assert (row.refresh_mhz, row.format, row.development, row.alive) == (
        240_000, display.NO_DISPLAY, False, True)
    last = frames[-1].display
    assert (last.late_last_trial, last.late_session, last.unread_session) == (0, 2, 0)


class _Missing(display.NoOp):
    """**A display that does not take some frames in time**: at each of its waits `at`, the frame
    is counted missed, as `Display.wait` counts a frame the display had not taken `CATCH_UP` ticks
    past the first."""

    def __init__(self, mode: display.Mode, *at: int) -> None:
        super().__init__(mode)
        self.at, self.waits, self.missed = frozenset(at), 0, 0

    def wait(self) -> int:
        self.waits += 1
        if self.waits in self.at:
            self.missed += 1
        return super().wait()


def test_frames_the_display_never_took_reach_telemetry_at_the_boundary(tmp_path):
    """**Build E's whole-build review, I1 (2)**: frames a display never took (`Client.missed`) are
    counted, read at each boundary, never in a frame: two in the first trial, so the frame after it
    says 2 in the last trial and 2 in the session; after the second, 0 and still 2."""
    link = Simulated()
    session = _opened(_spec(tmp_path), link=link,
                      display=_Missing(display.NoOp.at_period(FRAME).mode(), 3, 7))

    session.run()

    frames = [frame for frame in link.published if frame.display is not None]
    (row, *_) = [frame.display for frame in frames if frame.trial_index == 1]
    assert (row.missed_last_trial, row.missed_session) == (2, 2)
    last = frames[-1].display
    assert (last.missed_last_trial, last.missed_session) == (0, 2)


class _Restarting(display.NoOp):
    """**A display found restarted at the boundaries `at`** (counted as `Display` counts a new
    region attached in the place of the one it mapped), its old region's unread reports lost."""

    def __init__(self, mode: display.Mode, *at: int) -> None:
        super().__init__(mode)
        self.at, self.idles, self.restarts = frozenset(at), 0, 0

    def idle(self) -> None:
        self.idles += 1
        if self.idles in self.at:
            self.restarts += 1
        super().idle()


def test_a_display_restarted_between_trials_is_said_on_the_changes_feed(tmp_path):
    """**Build E's whole-build review, M3**: a display that restarted between trials -- found at the
    boundary, where the client attaches its new region and gives it the layout again -- is said on
    the changes feed, once, at the boundary that read it, naming the trial; a boundary with none
    says nothing."""
    session = _opened(_spec(tmp_path, trials=3), link=Simulated(),
                      display=_Restarting(display.NoOp.at_period(FRAME).mode(), 1))

    session.run()

    said = [said for kind, by, at, said in session.controls if kind == "display"]
    assert len(said) == 1, said
    assert said[0].startswith("trial 0: the display process is a new one since the last boundary")
    assert "counted lost" in said[0]


class _Pausing(display.NoOp):
    """**A display that goes on refreshing through a long pause between trials**: each time a
    boundary asks whether it is alive (every boundary's frame does), it reports a ring and more of
    idle refreshes, as a display does while the rig service waits longer than the ring holds."""

    def alive(self) -> bool:
        for _ in range(self._ring + 10):
            self.idle()
        return super().alive()


def test_a_pause_between_trials_is_none_of_the_trials_unread(tmp_path):
    """**The reports read after a trial are that trial's** (the design's §5.2 item 4): what the
    display reported between trials, here more than its ring holds, is read and let go before the
    next trial, so no trial's count says a report of its own was lost, and none late."""
    link = Simulated()
    session = _opened(_spec(tmp_path), link=link, display=_Pausing(display.NoOp.at_period(FRAME).mode()))

    session.run()

    rows = [frame.display for frame in link.published if frame.display is not None]
    assert rows and all(row.unread_last_trial == 0 and row.late_last_trial == 0 for row in rows)
    assert rows[-1].unread_session == 0


def test_a_session_paces_on_the_no_op_display_by_default(tmp_path):
    """**`Session`'s display is the no-op one at its frame period unless given one**, so every
    simulated session runs as it did: the trials run, and telemetry says what that display showed."""
    link = Simulated()
    session = _opened(_spec(tmp_path), link=link)

    assert isinstance(session.display, display.NoOp)
    assert session.display.mode().refresh_mhz == 240_000
    session.run()
    assert link.published[-1].display.late_session == 0


class _Refusing(Drawing):
    """A display whose slot holds no layout: each `show` refused as `Display.show` refuses one too
    large for its slot, its sentence naming both sizes."""

    def show(self, shown, *, change: bool) -> int:
        raise display.TooLarge("the layout is 70123 bytes and the display's layout slot holds 65536: "
                               "it is refused whole, never cut")


def test_a_layout_too_large_for_its_slot_faults_the_trial_with_a_sentence(tmp_path):
    """**Review Focus 5**: a layout the display's slot cannot hold ends its trial as `FAULT`, with
    the refusal's sentence, both sizes in it, on the changes feed; the display, still alive, does
    not pause the session, and the run goes on to its next trial."""
    link = Simulated()
    session = _opened(_spec(tmp_path, trials=2), link=link,
                      display=_Refusing(display.NoOp.at_period(FRAME).mode()), display_setup=SETUP)

    session.run()

    lines = [json.loads(line)
             for line in (session.directory / "trials.jsonl").read_text().splitlines()]
    assert [line["outcome"] for line in lines] == ["fault", "fault"]
    said = [said for kind, by, at, said in session.controls if kind == "display"]
    assert len(said) == 2 and all("70123 bytes" in s and "65536" in s for s in said), said
    assert "the trial's screen was not shown" in said[0]
    assert session.paused_at is None and session.display.alive()


def test_a_drawing_display_needs_the_sessions_setup(tmp_path):
    """A display that draws is given the run's setup as the run starts (`Client.begin`): a run on
    one with none given is refused with a sentence, before any trial."""
    session = _opened(_spec(tmp_path), display=_drawing())

    with pytest.raises(SystemExit, match="no setup"):
        session.run()


# ---------------------------------------------------------------------------
# `Display`, on a region the test makes and a paced peer (`display`)
# ---------------------------------------------------------------------------


@pytest.fixture
def region_path():
    """A fresh region path, removed afterwards with anything left beside it."""
    base = Path("/dev/shm") if Path("/dev/shm").is_dir() else Path(os.environ.get("TMPDIR", "/tmp"))
    path = base / f"wlx-display-client-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    yield str(path)
    for leftover in base.glob(path.name + "*"):
        leftover.unlink(missing_ok=True)


def _params(hz: float = 240.0, slot_bytes: int = SLOT_BYTES) -> shm.Params:
    mhz = round(hz * 1000)
    return shm.Params(slot_bytes, MAX_ITEMS, shm.ring_len_for(mhz), mhz)


@pytest.fixture
def ticking(display_binary):
    """`ticking(path, hz, count)`: `wlx-peer post-ticks` on the region at `path`, in the background,
    posting `count` ticks at `hz` (the display's part, without a GPU); killed afterwards."""
    started = []

    def start(path: str, hz: float, count: int) -> subprocess.Popen:
        proc = subprocess.Popen([str(display_binary("wlx-peer")), "post-ticks", "--path", path,
                                 "--hz", str(hz), "--count", str(count)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        started.append(proc)
        return proc

    yield start
    for proc in started:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def _begun(path: str) -> display.Display:
    client = display.Display(path)
    client.begin(SETUP)
    return client


@display_mark
def test_a_frame_with_no_change_builds_nothing_on_the_display(region_path, ticking):
    """`test_a_frame_with_no_change_builds_nothing`, on `Display` paced by a peer's ticks: the frame
    written into the region's seqlock block, the tick waited for on its futex, nothing built by any
    function either runs."""
    made = shm.Region.create(region_path, _params())
    ticking(region_path, 1000.0, 5000)
    client = _begun(region_path)
    try:
        paced = display.Paced(Quiet(), client, _resolver(STILL))
        visible = {"disc": DISC, "bar": BAR}
        paced.display(visible, 1)
        paced.display(visible, 2)

        assert built_on(paced.display, visible, 3) == []
        assert built_on(paced.display, visible, 4) == []
    finally:
        client.close()
        made.close()


@display_mark
def test_a_frame_allocates_nothing_at_its_peak_on_the_display(region_path, ticking):
    """`test_a_frame_allocates_nothing_at_its_peak`, on `Display` paced by a peer at 2000 Hz: the
    futex wait (a `ctypes` call, which `built_on` cannot see into) and the seqlock write keep nothing,
    and the peak over 2000 frames is the peak over their first 200."""
    made = shm.Region.create(region_path, _params(hz=2000.0))
    ticking(region_path, 2000.0, 20_000)
    clients = []

    def build():
        clients.append(_begun(region_path))
        return display.Paced(Quiet(), clients[0], _resolver(STILL))

    try:
        early, late, kept = _peaks(build, {"disc": DISC, "bar": BAR}, 2000)

        assert kept == []
        assert late <= early, (early, late)
    finally:
        for client in clients:
            client.close()
        made.close()


@display_mark
def test_a_stalled_display_faults_the_trial(region_path, ticking):
    """**A display that stops ticking mid-trial ends the trial as `FAULT`** (the design's §5.7; the
    plan's Call 5): the peer killed a quarter second in, `run_trial` returns, no exception, the
    trial ended `FAULT` within `STALL_S` of the last tick, and the sentence names the stall."""
    made = shm.Region.create(region_path, _params())
    peer = ticking(region_path, 240.0, 100_000)
    client = _begun(region_path)
    # A second's trial, so a display that never faulted would end it, at its outcome, soon.
    second = Trial(start="s", background=Gray(20.0), states=[
        State("s", enter=[Show(DISC), Show(BAR)], go=[On(After(1.0), Outcome.CORRECT)])])
    try:
        paced = display.Paced(Quiet(), client, _resolver(second))
        threading.Timer(0.25, peer.send_signal, (signal.SIGKILL,)).start()
        started = time.monotonic()

        result = run_trial(second, paced, FRAME)

        took = time.monotonic() - started
        assert result.outcome is Outcome.FAULT, result
        assert display.STALL_S <= took < 0.25 + display.STALL_S + 2.0, took
        assert result.frames < 0.25 * 240 + 30
        assert "posted no refresh" in paced.fault and str(display.STALL_S) in paced.fault
    finally:
        client.close()
        made.close()


@display_mark
def test_a_restarted_display_is_attached_again_and_given_the_layout(region_path, ticking,
                                                                    display_binary):
    """**Review Focus 1**: the display restarts mid-trial (a new region, a new instance, the same
    path). The trial faults on the stall; at its boundary the client maps the new region, publishes
    there the layout that was up (with the run's setup, which each layout message carries) before
    the between-trials one, and writes its frame block, idle; **it never writes into the old region
    again** (but to clear its client line as it lets the mapping go, as every client's close does),
    and the new region's reports and generations start afresh."""
    old = shm.Region.create(region_path, _params())
    first = ticking(region_path, 240.0, 100_000)
    client = _begun(region_path)
    peer = str(display_binary("wlx-peer"))
    new = None
    try:
        # Two reports in the old region, read: the client's cursor there is past them.
        subprocess.run([peer, "write-reports", "--path", region_path, "--count", "2"], check=True,
                       capture_output=True)
        assert client.reports(shm.ReportBuffer(64)) == 2
        paced = display.Paced(Quiet(), client, _resolver(STILL))
        up = {"disc": DISC, "bar": BAR}

        def restart():
            nonlocal new
            first.send_signal(signal.SIGKILL)
            first.wait()
            time.sleep(0.05)
            new = shm.Region.create(region_path, _params())
            # The restarted display refreshes before the client finds it: five reports of no
            # session, which are no report of the client's.
            subprocess.run([peer, "write-reports", "--path", region_path, "--count", "5"],
                           check=True, capture_output=True)

        threading.Timer(0.25, restart).start()
        result = run_trial(STILL, paced, FRAME)
        assert result.outcome is Outcome.FAULT
        assert new is not None and new.instance != old.instance
        before = old._mm[:]
        layout_up = display.layout_message(client._setup_bytes,
                                           _resolver(STILL).resolve(up, {}, 1, {"disc": 1, "bar": 1}),
                                           change=True)

        paced.ended()

        # Nothing written into the old region since the restart: no layout, no frame. Its client
        # line alone is cleared, as closing a client's mapping clears it (`shm.Region.close`).
        line = slice(old.layout.client_offset, old.layout.client_offset + 8)
        after = bytearray(old._mm[:])
        assert int.from_bytes(after[line], "little") == 0
        after[line] = before[line]
        assert bytes(after) == before, "the client wrote into the old region after the restart"
        assert shm.instance_at(region_path) == new.instance
        latest = json.loads(subprocess.run(
            [peer, "read-layout-bytes", "--path", region_path], capture_output=True, text=True,
            check=True).stdout)
        between = display.layout_message(
            client._setup_bytes, _resolver(STILL).resolve({}, {}, result.frames, {}), change=True)
        # Generation 1, the layout that was up; generation 2, the screen between trials.
        assert latest["generation"] == 2 and bytes.fromhex(latest["hex"]) == between
        frames = subprocess.run([peer, "read-frames", "--path", region_path, "--count", "1",
                                 "--timeout-s", "2"], capture_output=True, text=True, check=True)
        (block,) = [json.loads(line) for line in frames.stdout.splitlines()
                    if '"frame"' in line]
        assert (block["generation"], block["streaming"]) == (2, False)
        assert len(layout_up) > 0
        # The first published there was the layout up: its slot, 0, still holds it.
        assert bytes(new._slot_data[0][:len(layout_up)]) == layout_up
        # The new region's reports are read from where it was attached: none from before, none at
        # the old region's cursor; then each one pushed since.
        assert client.reports(shm.ReportBuffer(8)) == 0, "a report from before it attached read"
        subprocess.run([peer, "write-reports", "--path", region_path, "--count", "3"], check=True,
                       capture_output=True)
        into = shm.ReportBuffer(8)
        assert client.reports(into) == 3 and into.lost == 0
        assert into.frame[:3].tolist() == [5, 6, 7], "the new region's reports since it attached"
    finally:
        client.close()
        old.close()
        if new is not None:
            new.close()


@display_mark
def test_display_refuses_a_layout_too_large_for_its_slot_with_both_sizes(region_path, ticking):
    """**Review Focus 5, on `Display`**: a screen whose layout outgrows the region's slot (40 items
    beside the setup's transfer tables) is refused by `show` with `TooLarge`, both sizes in its
    sentence; through `Paced` the trial ends `FAULT` on that frame with the sentence, and the display,
    still ticking, is alive."""
    made = shm.Region.create(region_path, _params())
    ticking(region_path, 240.0, 100_000)
    client = _begun(region_path)
    many = {f"d{i}": _disc(f"d{i}", (-20.0 + i, 0.0)) for i in range(40)}
    crowded = Trial(start="s", background=Gray(20.0), states=[
        State("s", enter=[Show(stimulus) for stimulus in many.values()],
              go=[On(After(1.0), Outcome.CORRECT)])])
    try:
        with pytest.raises(display.TooLarge, match=rf"bytes and the display's layout slot holds "
                                                    rf"{SLOT_BYTES}"):
            client.show(_resolver(crowded).resolve(many, {}, 1, {}), change=True)
        paced = display.Paced(Quiet(), client, _resolver(crowded))

        result = run_trial(crowded, paced, FRAME)

        assert (result.outcome, result.frames) == (Outcome.FAULT, 1)
        assert f"slot holds {SLOT_BYTES}" in paced.fault
    finally:
        client.close()
        made.close()


def _reports(path: str, peer: str, count: int, **named) -> None:
    """`wlx-peer write-reports`: `count` reports, each naming the `frame`, `generation` and `flags`
    given (the display's part, scripted)."""
    extra = [arg for name, value in named.items() for arg in (f"--{name}", str(value))]
    subprocess.run([peer, "write-reports", "--path", path, "--count", str(count), *extra],
                   check=True, capture_output=True)


@display_mark
def test_a_frame_never_taken_is_counted_and_a_refused_layout_raises(region_path, ticking,
                                                                    display_binary):
    """**Build E's whole-build review, I1, on `Display`**: the newest report naming another frame
    than the one written, `wait` waits `CATCH_UP` ticks more and, the frame still not taken, counts
    it (`missed`) and returns; a report naming another generation's refusal is no refusal of this
    one (counted the same); and the newest report saying the display drew this layout's generation
    black, `REFUSED`, raises `display.Refused` naming it, a `run.Fault`."""
    made = shm.Region.create(region_path, _params(hz=1000.0))
    ticking(region_path, 1000.0, 100_000)
    peer = str(display_binary("wlx-peer"))
    client = _begun(region_path)
    try:
        generation = client.show(_resolver(STILL).resolve({"disc": DISC}, {}, 1, {"disc": 1}),
                                 change=True)
        _reports(region_path, peer, 1, frame=0, generation=generation, flags=0)
        client.frame(1, generation, None)
        client.wait()
        assert client.missed == 1

        _reports(region_path, peer, 1, frame=0, generation=generation + 7, flags=shm.REFUSED)
        client.frame(2, generation, None)
        client.wait()
        assert client.missed == 2

        _reports(region_path, peer, 1, frame=0, generation=generation, flags=shm.REFUSED)
        client.frame(3, generation, None)
        with pytest.raises(display.Refused, match=rf"refused to draw its layout \(generation "
                                                  rf"{generation}\)") as refused:
            client.wait()
        assert isinstance(refused.value, Fault) and client.missed == 2
    finally:
        client.close()
        made.close()


@display_mark
def test_a_display_restarted_between_trials_is_counted_and_its_unread_reports_lost(
        region_path, ticking, display_binary):
    """**Build E's whole-build review, M3, on `Display`**: a display replaced between trials (a new
    region at the path) is counted once at the boundary that attaches it (`restarts`), and the four
    reports the old region held unread are counted lost by the next read, with that read's own."""
    old = shm.Region.create(region_path, _params())
    ticking(region_path, 240.0, 100_000)
    peer = str(display_binary("wlx-peer"))
    client = _begun(region_path)
    new = None
    try:
        client.show(_resolver(STILL).resolve({"disc": DISC}, {}, 1, {"disc": 1}), change=True)
        _reports(region_path, peer, 2)
        assert client.reports(shm.ReportBuffer(64)) == 2
        _reports(region_path, peer, 4)
        client.idle()
        assert client.restarts == 0, "the same region is no restart"
        new = shm.Region.create(region_path, _params())
        _reports(region_path, peer, 3)

        client.idle()

        assert client.restarts == 1
        into = shm.ReportBuffer(64)
        assert client.reports(into) == 0 and into.lost == 4
        client.idle()
        assert client.restarts == 1 and client.reports(into) == 0 and into.lost == 0
    finally:
        client.close()
        old.close()
        if new is not None:
            new.close()


# ---------------------------------------------------------------------------
# A Python session on the headless display, frame for frame (`display_gpu`)
# ---------------------------------------------------------------------------

#: The rates the session runs at: the PI's desktop, the rig, and the 500 Hz stretch (design §9.1),
#: where a late count is reported (Task 10), never failed on.
RATES = (120.0, 240.0, 500.0)
STRETCH_HZ = 500.0


class _Headless:
    """`wlx-display offscreen --paced HZ` on `path`, for the length of a test."""

    def __init__(self, display_binary, path: str, hz: float) -> None:
        command = [str(display_binary("wlx-display")), "offscreen", "--paced", str(hz), "--path",
                   path, "--pixels", f"{PIXELS[0]},{PIXELS[1]}", "--slot-bytes", str(SLOT_BYTES),
                   "--max-items", str(MAX_ITEMS)]
        self.proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True)
        ready, _, _ = select.select([self.proc.stdout], [], [], START_TIMEOUT_S)
        line = self.proc.stdout.readline() if ready else ""
        if not line:
            self.proc.kill()
            _, err = self.proc.communicate()
            pytest.fail(f"wlx-display offscreen --paced did not start: {err.strip()}")
        self.start = json.loads(line)
        match.DEVICES.add((self.start["device"], self.start["device_type"]))

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.communicate()


# ---------------------------------------------------------------------------
# The screen between trials: a setting per task (DISP-35; the PI, 2026-11-21)
# ---------------------------------------------------------------------------


class Kept(Drawing):
    """A drawing no-op display that keeps each screen it is shown."""

    def __init__(self, mode: display.Mode) -> None:
        super().__init__(mode)
        self.screens: list[screen.Screen] = []

    def show(self, shown, *, change: bool) -> int:
        self.screens.append(shown)
        return super().show(shown, change=change)


def test_the_screen_between_trials_is_the_trials_background_by_default():
    """**By default, exactly the screen between trials it was before it was a setting**: nothing on
    it, each eye's background, through the stereoscope too -- `screen.resolve` of nothing."""
    from _rig import STEREOSCOPE

    for trial, geometry in ((CHANGES, DIRECT),
                            (replace(STILL, view="stereoscope", background_left=Gray(5.0),
                                     background_right=Gray(30.0)), STEREOSCOPE)):
        assert trial.between is None
        kept = Kept(display.NoOp.at_period(FRAME).mode())
        resolver = screen.Resolver(trial, geometry, SRGB, FRAME)
        paced = display.Paced(Quiet(), kept, resolver)
        result = run_trial(CHANGES, paced, FRAME)
        paced.ended()
        between = kept.screens[-1]
        assert between == screen.resolve({}, {}, trial, geometry, frame_period=FRAME,
                                         frame=result.frames, calibration=SRGB)
        assert between.items == ()
    assert between.background_left != between.background_right


@pytest.mark.parametrize("between, values, light", [
    (Gray(5.0), {}, 5.0),
    (Gray(0.0), {}, 0.0),
    (Gray(screen.P("between_luminance")), {"between_luminance": 3.5}, 3.5),
    (screen.P("between_light"), {"between_light": Gray(12.0)}, 12.0),
])
def test_a_task_sets_the_screen_between_trials_in_its_backgrounds_terms(between, values, light):
    """**A task's own screen between trials** (`Trial.between`): an absolute light, as a background
    is written, or a parameter naming one -- a console setting -- shown to both eyes with nothing
    on it, at the trial's values; black at `Gray(0.0)`."""
    from wl_xcon.photometry import to_xyz

    trial = replace(CHANGES, between=between)
    kept = Kept(display.NoOp.at_period(FRAME).mode())
    paced = display.Paced(Quiet(), kept, _resolver(trial), values=values)
    run_trial(trial, paced, FRAME)
    paced.ended()
    shown = kept.screens[-1]
    want = to_xyz(screen._absolute(Gray(light), {}))
    assert shown.items == () and shown.background_left == shown.background_right == want
    assert shown.background_left != kept.screens[0].background_left, "not the trial's background"


#: **A reference task with a screen between trials of its own, as a console setting**: the
#: fixation detection's trial, its screen between trials `Gray(P("between_luminance"))`, declared
#: with its range and its meaning (a stimulus, no difficulty).
BETWEEN_TASK = """
import importlib.util
from dataclasses import replace
from pathlib import Path

from wl_xcon.photometry import Gray
from wl_xcon.task import NOT_DIFFICULTY, STIMULUS, Meaning, P, Param

_spec = importlib.util.spec_from_file_location("_fixation_detection_by_path", Path({base!r}))
_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_base)

detection = replace(
    _base.detection, between=Gray(P("between_luminance")),
    params=[*_base.detection.params,
            Param("between_luminance", unit="cd/m2", low=0.0, high=80.0, start=2.0,
                  why="white on the default calibration, the published sRGB 80 cd/m2")])
TASK = replace(_base.TASK, structures={{"detection": detection}}, meanings={{
    **_base.TASK.meanings,
    "between_luminance": Meaning(NOT_DIFFICULTY, STIMULUS, note="the screen between trials"),
}})
"""


def test_the_screen_between_trials_is_a_console_setting_reaching_the_layout(tmp_path):
    """**The value reaches `Paced.ended`'s layout through the settings path a console uses**: a
    session of a task whose screen between trials is `Gray(P("between_luminance"))` shows its
    start, 2 cd/m², after each trial, until a console sets 9 between trials, and 9 after every
    trial from then; a value outside its range is refused as any setting's is."""
    from wl_xcon.link import SetParameter
    from wl_xcon.photometry import to_xyz

    task = tmp_path / "between_task.py"
    task.write_text(BETWEEN_TASK.format(base=str(Path("tasks/fixation_detection.py").resolve())),
                    encoding="utf-8")

    class Setting(Simulated):
        def __init__(self) -> None:
            super().__init__()
            self.drains = 0

        def drain(self) -> list:
            self.drains += 1
            if self.drains == 2:
                self.queue(SetParameter(name="between_luminance", value=9.0, by=Box("jake")))
                self.queue(SetParameter(name="between_luminance", value=200.0, by=Box("jake")))
            return super().drain()

    from wl_xcon.cli import _load_task

    (appearance,) = [p for p in _load_task(task).params if p.name == "target_appearance"]
    spec = _spec(tmp_path, task=str(task), trials=3)
    spec.values["target_appearance"] = appearance.choices[0]
    kept = Kept(display.NoOp.at_period(FRAME).mode())
    session = _opened(spec, display=kept, display_setup=SETUP, link=Setting())
    session.run()

    between = [shown for shown in kept.screens if not shown.items]
    lights = [shown.background_left for shown in between]
    two, nine = (to_xyz(screen._absolute(Gray(v), {})) for v in (2.0, 9.0))
    assert lights[0] == two and lights[-1] == nine and set(lights) == {two, nine}
    assert lights.index(nine) >= 1
    assert all(shown.background_left == shown.background_right for shown in between)
    assert any("between_luminance" in why for _, _, why in session.refusals)


def test_the_load_check_holds_the_screen_between_trials_to_what_it_holds_a_background_to():
    """Declared, an absolute light, readable: `check` refuses an undeclared parameter, a contrast
    and a parameter with no range, naming "the trial's screen between trials"."""
    from wl_xcon import check
    from wl_xcon.photometry import Weber
    from wl_xcon.task import Param

    undeclared = replace(CHANGES, between=Gray(screen.P("dim")))
    assert any(f.code == "undeclared-parameter"
               and "the trial's screen between trials references parameter 'dim'" in f.detail
               for f in check.check(undeclared))
    relative = replace(CHANGES, between=Weber(0.5))
    assert any(f.code == "bad-block" and "screen between trials is Weber" in f.detail
               and "not an absolute light" in f.detail for f in check.check(relative))
    unread = replace(CHANGES, between=screen.P("dim"), params=[Param("dim", unit="cd/m2", start=1.0)])
    assert any("the trial's screen between trials is parameter 'dim'" in f.detail
               for f in check.check(unread))
    declared = replace(CHANGES, between=Gray(screen.P("dim")),
                       params=[Param("dim", unit="cd/m2", low=0.0, high=80.0, start=2.0)])
    assert [f for f in check.check(declared) if f.blocking] == []


# ---------------------------------------------------------------------------
# The screen between trials: a console setting on every task (DISP-35; the PI, 2026-11-21:
# "Make the between-trials screen a console setting: background only by default, or the task's
# own choice, such as a dimmer gray or a black screen")
# ---------------------------------------------------------------------------

#: The reference tasks' content hashes before every task carried the screen between trials (build
#: E's Task 7, ba54e7f8): a task that declares nothing keeps its hash. `calibration`'s is its own
#: since the eye-calibration block's Task 7 (2026-12-13) gave it its key, its reward entry and its
#: starts, and its merge with the reward structure (2026-12-23) its declaration of that entry as a
#: size; it was `sha256:8e62dd2c...cf3d8068c`, then `sha256:a2c3c8cf...39a6a223f`.
HASHES_BEFORE = {
    "adaptive_detection": "sha256:6292bc68ce117b20aba2e3fda852ef3493ea3116ff7e89aba71386508a468ab5",
    "calibration": "sha256:52c7a26e709a4a5c03e2a3866c16c3ebd868a73a3f4887909407fdf9becec823",
    "fixation_detection":
        "sha256:6a464d9c89f9d0227f68ab788f7e5857a1f8f751b38efbf5cdffad9089e76878",
    "visual_search": "sha256:f639465d5567be3cf37c616f0cb25da3b984274043756aaf4f046079acb3d827",
    "visual_search_training":
        "sha256:077b0e9b57ab584a0ecf991d7dbfa6a284d6c6ff1b5434c32b1ef8053620f2e1",
}


def test_every_task_carries_the_screen_between_trials_and_keeps_its_hash():
    """**Every task's settings end with the screen between trials** (`task.between_settings`): what
    it shows, the background by default, and its gray, 0 cd/m² (black) by default, each a box --
    on every reference task, which declares nothing of it, its content hash as it was, and no
    meaning of either in its content. A task's own `Trial.between` is offered and starts, its
    gray's luminance the gray's start."""
    from wl_xcon import task as task_mod
    from wl_xcon.cli import _load_task
    from wl_xcon.declarations import content, content_hash

    for name, before in HASHES_BEFORE.items():
        loaded = _load_task(Path("tasks") / f"{name}.py")
        # Then, on a task that fixates (each reference task does), the settle before
        # FIXATION_ACQUIRED (EYE-31), every task's own too.
        what, gray, settle = loaded.params[-3:]
        assert settle.name == task_mod.FIXATION_SETTLE
        assert (what.name, what.choices, what.start) == (
            "between_trials", ("background", "gray"), "background")
        assert (gray.name, gray.unit, gray.low, gray.high, gray.start) == (
            "between_trials_gray", "cd/m2", 0.0, None, 0.0)
        assert {what.section, gray.section} == {task_mod.BETWEEN_SECTION} == {"Stimuli"}
        assert (what.label, gray.label) == ("Between trials", "Gray between trials")
        assert content_hash(loaded) == before, name
        assert not set(task_mod.EVERY_TASKS) & set(content(loaded)["meanings"])
    own = task_mod.Task(structures={"t": replace(CHANGES, between=Gray(5.0))}, default="t")
    what, gray = own.params[-2:]
    assert (what.choices, what.start, gray.start) == (
        ("background", "task's own", "gray"), "task's own", 5.0)


@pytest.mark.parametrize("values, light", [
    ({}, 5.0),
    ({"between_trials": "task's own"}, 5.0),
    ({"between_trials": "gray", "between_trials_gray": 2.5}, 2.5),
    ({"between_trials": "gray", "between_trials_gray": 0.0}, 0.0),
    ({"between_trials": "background"}, 20.0),
])
def test_the_console_setting_chooses_among_background_the_tasks_own_and_a_gray(values, light):
    """**What the screen shows between trials, by the setting's word at the trial's values**: the
    task's own light (`Trial.between`, here 5 cd/m²) where it declares one and nothing says
    otherwise; a gray at the setting's luminance, black at 0; or the trial's background (20)."""
    from wl_xcon.photometry import to_xyz

    trial = replace(CHANGES, between=Gray(5.0))
    kept = Kept(display.NoOp.at_period(FRAME).mode())
    paced = display.Paced(Quiet(), kept, _resolver(trial), values=values)
    run_trial(trial, paced, FRAME)
    paced.ended()
    shown = kept.screens[-1]
    assert shown.items == ()
    assert shown.background_left == shown.background_right == to_xyz(
        screen._absolute(Gray(light), {}))


def test_the_screen_between_trials_is_a_console_setting_on_a_task_that_declares_nothing(
        tmp_path):
    """**The setting reaches `Paced.ended`'s layout on a task that declares nothing of it**: the
    reference fixation detection task's console shows both settings, each a box of its own, and the
    background between its trials until a console's one Apply of that box -- `gray` at 3 cd/m² --
    applies at the next boundary; from then each screen between trials is that gray. Each change
    is recorded as any setting's is (`parameter_changes.jsonl`), and a word the setting does not
    offer is refused."""
    from wl_xcon.link import ApplyMany, SetChoice, SetParameter
    from wl_xcon.photometry import to_xyz

    class Setting(Simulated):
        def __init__(self) -> None:
            super().__init__()
            self.drains = 0

        def drain(self) -> list:
            self.drains += 1
            if self.drains == 2:
                by = Box("jake")
                self.queue(SetChoice(name="between_trials", choice="task's own", by=by))
                self.queue(ApplyMany(changes=(
                    SetChoice(name="between_trials", choice="gray", by=by),
                    SetParameter(name="between_trials_gray", value=3.0, by=by)),
                    cid="box-1", by=by))
            return super().drain()

    from wl_xcon.cli import _load_task

    loaded = _load_task(Path("tasks/fixation_detection.py"))
    (appearance,) = [p for p in loaded.params if p.name == "target_appearance"]
    spec = _spec(tmp_path, trials=3)
    spec.values.update(target_appearance=appearance.choices[0], between_trials="background",
                       between_trials_gray=0.0)
    kept = Kept(display.NoOp.at_period(FRAME).mode())
    session = _opened(spec, display=kept, display_setup=SETUP, link=Setting())
    rows = {row[0]: row for row in session.parameters}
    assert rows["between_trials"][4] == "background" and rows["between_trials"][6] == (
        "background", "gray")
    assert rows["between_trials_gray"][4] == 0.0
    assert {rows[name][17] for name in ("between_trials", "between_trials_gray")} == {"Stimuli"}
    session.run()

    lights = [shown.background_left for shown in kept.screens if not shown.items]
    gray = to_xyz(screen._absolute(Gray(3.0), {}))
    background = to_xyz(screen._absolute(Gray(0.0), {})) if loaded.trial.background is None \
        else to_xyz(screen._absolute(loaded.trial.background, spec.values))
    assert lights[0] != gray and lights[-1] == gray and set(lights) <= {gray, background}
    assert any("between_trials" in why and "task's own" in why
               for _, _, why in session.refusals)
    changed = [json.loads(line) for line in
               (session.directory / "parameter_changes.jsonl").read_text().splitlines()]
    assert [(row["name"], row["was"], row["now"]) for row in changed] == [
        ("between_trials", "background", "gray"), ("between_trials_gray", 0.0, 3.0)]
    assert all(row["meaning"]["kind"] == "not a difficulty setting" for row in changed)


def test_a_task_may_not_declare_the_every_task_settings():
    """**`reserved-setting`**: a structure declaring `between_trials`, a group of the task's naming
    it, or a meaning the task gives it is refused at load, saying `Trial.between` is how a task
    chooses."""
    from wl_xcon import check
    from wl_xcon.task import NEITHER, NOT_DIFFICULTY, Group, Meaning, Param, Task

    declared = Task(structures={"t": replace(CHANGES, params=[
        Param("between_trials", unit="screen", choices=("a", "b"), start="a")])}, default="t")
    found = [f for f in check._every_tasks_faults(declared) if f.code == "reserved-setting"]
    assert found and "Trial.between" in found[0].detail and found[0].blocking
    grouped = Task(structures={"t": CHANGES}, default="t",
                   groups=(Group("Mine", ("between_trials_gray",)),),
                   meanings={"between_trials": Meaning(NOT_DIFFICULTY, NEITHER)})
    assert [f.code for f in check._every_tasks_faults(grouped)] == ["reserved-setting"] * 2
    assert check._every_tasks_faults(Task(structures={"t": CHANGES}, default="t")) == []


def test_a_gray_between_trials_the_panel_cannot_show_is_warned_where_it_is_set():
    """**The panel's reach** (`check.between_screen`, read by `check.laid_out`): a gray between
    trials past the panel's white -- the sRGB standard's, 80 cd/m² -- is the task's
    `unrealizable-color` warning, accepted in every kind, at a run's start and where a console sets
    it; one within reach, and any value while the screen shows the background, says nothing."""
    from wl_xcon import check
    from wl_xcon.findings import SESSION_KINDS
    from wl_xcon.task import Task

    task = Task(structures={"t": CHANGES}, default="t")
    (found,) = check.between_screen(task, {"between_trials": "gray", "between_trials_gray": 200.0},
                                    SRGB)
    assert found.code == "unrealizable-color" and not found.blocking
    assert tuple(found.accepted_in) == tuple(SESSION_KINDS)
    assert "the trial's screen between trials" in found.detail
    assert check.between_screen(task, {"between_trials": "gray", "between_trials_gray": 40.0},
                                SRGB) == []
    assert check.between_screen(task, {"between_trials_gray": 200.0}, SRGB) == []
    assert check.between_screen(task, {"between_trials": "gray", "between_trials_gray": 200.0},
                                None) == []
    laid = check.laid_out(task, {"between_trials": "gray", "between_trials_gray": 200.0},
                          calibration=SRGB)
    assert [f.code for f in laid if f.code == "unrealizable-color"] == ["unrealizable-color"]


class _OneTrial(Simulated):
    """A console that stops the run at its second boundary, after its first trial: the pop-out's
    plan has no end of its own (`endless-plan`), so a trainer ends its run."""

    def __init__(self) -> None:
        super().__init__()
        self.drains = 0

    def drain(self) -> list:
        self.drains += 1
        if self.drains == 2:
            self.queue(Stop(by=Box("jake")))
        return super().drain()


def _popout_spec(root: Path, hz: float) -> SessionSpec:
    """One trial of the pop-out (wl-xtasks), its plan's first block, at `hz`; the blank between
    trials and an error's timeout shortened, so the trial fits the display's four-second ring."""
    return _spec(root, task=str(XTASKS / "tasks" / "popout_search.py"), trials=1,
                 frame_period=1 / hz, seed=5, plan="training",
                 values={"inter_trial": 0.25, "timeout": 0.25})


@gpu_mark
@pytest.mark.skipif(XTASKS is None, reason="no wl-xtasks checkout holding the pop-out")
@pytest.mark.parametrize("hz", RATES)
def test_a_python_session_drives_the_headless_display_frame_for_frame(display_binary, region_path,
                                                                      tmp_path, monkeypatch, hz):
    """**A pop-out trial through `taskd.Session`, on `Display`, on `wlx-display offscreen --paced`**:
    the reports of the trial's refreshes name every frame once, in order, no frame number skipped,
    each late refresh flagged and repeating the frame before; at 120 and 240 Hz none late (the design's
    §2 item 6, §5.3). **At the 500 Hz stretch** (§9.1) the late count is reported (the suite's
    summary), and only a functional error fails it. The collector is held off while it runs, as the
    rig service's trials will hold it (XC-047)."""
    headless = _Headless(display_binary, region_path, hz)
    client = display.Display(region_path)
    reads: list[dict] = []
    real_reports = client.reports

    def kept(into):
        rows = real_reports(into)
        reads.append({name: getattr(into, name)[:rows].copy() for name in shm.ReportBuffer.COLUMNS})
        return rows

    client.reports = kept
    results = []
    real_run_trial = taskd.run_trial
    monkeypatch.setattr(taskd, "run_trial",
                        lambda *a, **k: results.append(real_run_trial(*a, **k)) or results[-1])
    session = _opened(_popout_spec(tmp_path, hz), display=client, display_setup=SETUP,
                      link=_OneTrial())
    gc.collect()
    gc.disable()
    try:
        session.run()
    finally:
        gc.enable()
        client.close()
        headless.close()

    (result,) = results
    assert result.outcome is not None and result.outcome is not Outcome.FAULT, result
    # The read after the trial: its refreshes, from the one that showed frame 1 to the first idle
    # (the between-trials screen), if the display has shown it by then. Its last frame's report is
    # in: `Display.wait` returned on that frame only once the display had taken it.
    rows = reads[1]
    flags, frames = rows["flags"], rows["frame"]
    assert (frames == 1).any(), "frame 1 was never shown"
    start = int(np.flatnonzero(frames == 1)[0])
    idle = np.flatnonzero((flags & shm.IDLE) != 0)
    stop = int(idle[idle > start][0]) if (idle > start).any() else len(frames)
    flags, frames = flags[start:stop], frames[start:stop]
    late = (flags & shm.LATE) != 0
    shown = frames[~late]
    assert shown.tolist() == list(range(1, result.frames + 1)), "a frame skipped or shown twice"
    assert np.array_equal(frames[1:][late[1:]], frames[:-1][late[1:]]), "a late one not a repeat"
    assert not ((flags & shm.QUIET) != 0).any()
    assert not late[0]
    print(f"{hz:g} Hz: {result.frames} frames, late after frames {frames[late].tolist()[:20]}")
    if hz == STRETCH_HZ:
        line = (f"a Python session's pop-out trial on {headless.start['device']}: "
                f"{int(late.sum())} of {result.frames} frames late")
        match.STRETCH.append(line)
        print(f"500 Hz stretch: {line}")
        return
    assert not late.any(), f"{int(late.sum())} of {result.frames} frames late at {hz:g} Hz"


def _drawn_values() -> dict:
    """The fixation task's values on a display that draws, its trials short: the target's look set
    (the task gives it no start; a no-op display never resolves it), its first choice."""
    from wl_xcon.cli import _load_task

    task = _load_task(Path("tasks/fixation_detection.py"))
    (appearance,) = [param for param in task.params if param.name == "target_appearance"]
    return {**_spec(Path(".")).values, "fix_acquisition": 0.25,
            "target_appearance": appearance.choices[0]}


@gpu_mark
def test_a_session_draws_at_the_resolution_the_display_reports_and_faults_on_a_refused_layout(
        display_binary, region_path, tmp_path):
    """**The PI's "Draw at the display's" (2026-11-24) and the whole-build review's I1, on
    `wlx-display offscreen --paced` itself**: a rig file that says 128 × 72 px, the display drawing
    64 × 36. A session given the setup `display.setup_for` makes from the display's reported mode
    (`service.Service._build`'s) draws: its trial is no fault, no refresh is `REFUSED`, its frames
    are shown. A session given the rig file's own pixels, as every session was before, has each
    layout refused by the display: the trial ends `FAULT` at once with the refusal on the changes
    feed, the display alive and the session not paused."""
    rig = replace(RIG, pixels=(128, 72), task_patch=Patch("bottom-left", 8, 8),
                  flip_patch=Patch("bottom-right", 8, 8))
    headless = _Headless(display_binary, region_path, 240.0)
    try:
        client = display.Display(region_path)
        drawn = display.setup_for(rig, DIRECT, SRGB, client.mode())
        assert drawn.pixels == PIXELS and drawn.task_patch == Patch("bottom-left", 4, 4)
        reads: list[dict] = []
        real_reports = client.reports

        def kept(into):
            rows = real_reports(into)
            reads.append({name: getattr(into, name)[:rows].copy()
                          for name in shm.ReportBuffer.COLUMNS})
            return rows

        client.reports = kept
        session = _opened(_spec(tmp_path / "drawn", trials=1, values=_drawn_values()),
                          display=client, display_setup=drawn, link=Simulated())
        session.run()
        client.close()

        lines = [json.loads(line) for line in
                 (session.directory / "trials.jsonl").read_text().splitlines()]
        assert [line["outcome"] for line in lines] != ["fault"], lines
        flags = np.concatenate([read["flags"] for read in reads])
        frames = np.concatenate([read["frame"] for read in reads])
        assert not (flags & shm.REFUSED).any() and (frames >= 1).any()
        assert not [s for kind, by, at, s in session.controls if kind == "display"]

        client = display.Display(region_path)
        at_rig = display.Setup(viewports=viewport.viewports(rig, DIRECT), calibration=SRGB,
                               task_patch=rig.task_patch, flip_patch=rig.flip_patch,
                               pixels=rig.pixels)
        session = _opened(_spec(tmp_path / "rig", trials=1, values=_drawn_values()),
                          display=client, display_setup=at_rig, link=Simulated())
        session.run()
        alive = client.alive()
        client.close()

        lines = [json.loads(line) for line in
                 (session.directory / "trials.jsonl").read_text().splitlines()]
        assert [line["outcome"] for line in lines] == ["fault"], lines
        (said,) = [s for kind, by, at, s in session.controls if kind == "display"]
        assert "refused to draw its layout" in said, said
        assert alive and session.paused_at is None and not session.system_paused
    finally:
        headless.close()
