"""The display's refresh loop, headless (build E's Task 5; its design §5.2-§5.3, §5.5).

`wlx-display offscreen --paced HZ` makes the display's region and runs the refresh loop paced by the
clock, drawing every refresh off-screen; a Python peer here plays the rig service through
`shm.Region`: it attaches, publishes layouts (`display.layout_message`), waits on each tick
(`wait_tick`) and writes the frame block (`write_frame`). What each refresh showed comes back two
ways: the report ring (`read_reports`, after the run) and, every K-th refresh, its codes written
beside the region (`--dump-every K`), held to `exact` as `tests/test_display_match.py` holds a single
frame.

**Each test runs at 120, 240 and 500 Hz** (design §9.1), on a small panel so that a refresh's draw
fits its period on a software device. **The rules are checked against what the peer did, never
against luck**: the peer times each write against the refresh's deadline, which it computes from
the start line exactly as the display does, so a frame it wrote in time must be shown at the next
refresh, and the one case of a late frame that must happen happens because the peer skips a
deadline on purpose. Only `test_frame_n_shows_at_the_refresh_after_its_tick` asks that nothing at
all be late or missed: that one is the rate held, a property of the computer it runs on, and at the
500 Hz stretch it reports what it saw rather than failing on it (`STRETCH_HZ`; design §9.1).

Every test here is `display_gpu`: it needs Linux on x86-64, the built program and a Vulkan device
(`tests/conftest.py`). Each makes its own region under `/dev/shm`, never at `shm.PATH`.
"""

from __future__ import annotations

import gc
import json
import os
import select
import subprocess
import sys
import time
import uuid
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

import _display_match as match
from _rig import DIRECT, RIG
from wl_xcon import display, look, screen, shm, viewport
from wl_xcon.geometry import Patch
from wl_xcon.photometry import SRGB, Gray
from wl_xcon.task import Stimulus, Trial

gpu_mark = pytest.mark.display_gpu
display_mark = pytest.mark.display

#: The rates every test runs at: the PI's desktop, the rig, the 500 Hz stretch (design §9.1).
RATES = (120.0, 240.0, 500.0)
#: **The panel the loop draws**: the rig's panel at a 64 × 36 grid (the same centimeters and
#: degrees, about a degree a pixel), small enough that a software device's draw fits a 500 Hz
#: refresh's half-period; 4 px patches, since the rig's 100 px ones do not fit.
PIXELS = (64, 36)
PATCH_PX = 4
SLOT_BYTES = 1 << 16
MAX_ITEMS = 8
#: How long the program may take to make its region and open its device.
START_TIMEOUT_S = 60


@pytest.fixture
def region_path():
    """A fresh region path, removed afterwards with every dump written beside it."""
    base = Path("/dev/shm") if Path("/dev/shm").is_dir() else Path(os.environ.get("TMPDIR", "/tmp"))
    path = base / f"wlx-display-loop-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    yield str(path)
    for leftover in base.glob(path.name + "*"):
        leftover.unlink(missing_ok=True)


SETUP = display.Setup(viewports=viewport.viewports(RIG, DIRECT, pixels=PIXELS), calibration=SRGB,
                      task_patch=Patch("bottom-left", PATCH_PX, PATCH_PX),
                      flip_patch=Patch("bottom-right", PATCH_PX, PATCH_PX), pixels=PIXELS)
SETUP_BYTES = display.encode_setup(SETUP, 1)
TASK_RECT = SETUP.task_patch.rect(PIXELS)
FLIP_RECT = SETUP.flip_patch.rect(PIXELS)


def _screen(*stimuli, frame_period: float) -> screen.Screen:
    trial = Trial(start="s", states=[], background=Gray(20.0))
    return screen.resolve({s.name: s for s in stimuli}, {}, trial, DIRECT, frame_period=frame_period,
                          frame=0, calibration=SRGB)


def _disc(name="disc", at=(-8.0, 3.0), size=8.0, gray=60.0) -> Stimulus:
    return Stimulus(name, at=at, looks=look.Look(shape=look.Circle(size=size), fill=look.Flat(color=Gray(gray))))


def _bar(name="bar", at=(10.0, -4.0)) -> Stimulus:
    return Stimulus(name, at=at, looks=look.Look(shape=look.Rect(width=6.0, height=3.0),
                                                 fill=look.Flat(color=Gray(45.0))))


class Paced:
    """`wlx-display offscreen --paced` running, and the peer's view of it."""

    def __init__(self, display_binary, path: str, hz: float, *, seconds: float | None,
                 dump_every: int = 0, stall_every: int = 0):
        command = [str(display_binary("wlx-display")), "offscreen", "--paced", str(hz), "--path", path,
                   "--pixels", f"{PIXELS[0]},{PIXELS[1]}", "--slot-bytes", str(SLOT_BYTES),
                   "--max-items", str(MAX_ITEMS), "--dump-every", str(dump_every),
                   "--stall-every", str(stall_every)]
        if seconds is not None:
            command += ["--seconds", str(seconds)]
        self.path = path
        self.proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        ready, _, _ = select.select([self.proc.stdout], [], [], START_TIMEOUT_S)
        line = self.proc.stdout.readline() if ready else ""
        if not line:
            self.proc.kill()
            _, err = self.proc.communicate()
            pytest.fail(f"wlx-display offscreen --paced did not start: {err.strip()}")
        self.start = json.loads(line)
        match.DEVICES.add((self.start["device"], self.start["device_type"]))
        self.mhz = self.start["refresh_mhz"]
        self.t0 = self.start["t0_ns"]
        self.deadline_ns = self.start["deadline_ns"]
        self.quiet = self.start["quiet_refreshes"]
        self.region: shm.Region | None = shm.Region.attach(path)
        self.summary: dict | None = None
        self.stderr = ""

    def deadline(self, tick: int) -> int:
        """When the display reads the frame block for refresh `tick + 1` (CLOCK_MONOTONIC ns): the
        display's own arithmetic."""
        return self.t0 + tick * 10**12 // self.mhz + self.deadline_ns

    def finish(self, timeout: float = 30.0) -> dict:
        """Waits for the run's end; its summary line."""
        out, self.stderr = self.proc.communicate(timeout=timeout)
        assert self.proc.returncode == 0, (self.proc.returncode, self.stderr)
        self.summary = json.loads(out.strip().splitlines()[-1])
        return self.summary

    def reports(self) -> dict[str, np.ndarray]:
        """Every report the run pushed, as columns (the ring holds four seconds of them)."""
        region = self.region or shm.Region.attach(self.path)
        buf = shm.ReportBuffer(region.layout.ring_len)
        region.read_reports(0, buf)
        assert buf.lost == 0
        n = buf.count
        return {name: getattr(buf, name)[:n].copy() for name in shm.ReportBuffer.COLUMNS}

    def dump(self, refresh: int) -> np.ndarray:
        """The codes refresh `refresh` showed, `(rows, cols, 3)`."""
        data = Path(f"{self.path}.refresh-{refresh}.u16").read_bytes()
        return np.frombuffer(data, dtype="<u2").reshape(PIXELS[1], PIXELS[0], 3)

    def has_dump(self, refresh: int) -> bool:
        return Path(f"{self.path}.refresh-{refresh}.u16").is_file()

    def close(self) -> None:
        if self.region is not None:
            self.region.close()
            self.region = None
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.communicate()


@pytest.fixture
def paced(display_binary, region_path):
    runs = []

    def start(hz, **kw):
        run = Paced(display_binary, region_path, hz, **kw)
        runs.append(run)
        return run

    yield start
    for run in runs:
        run.close()


class Log:
    """What the peer did at each tick it answered, kept in arrays made before the loop."""

    def __init__(self, capacity: int):
        self.tick = np.zeros(capacity, dtype=np.int64)
        self.frame = np.full(capacity, -1, dtype=np.int64)
        self.written_ns = np.zeros(capacity, dtype=np.int64)
        self.on_time = np.zeros(capacity, dtype=bool)
        self.beat = np.zeros(capacity, dtype=np.int64)
        self.n = 0

    def rows(self):
        return range(self.n)


def answer(run: Paced, log: Log, ticks: int, on_tick, *, timeout_s: float = 1.0) -> int:
    """**The peer's loop**: for the display's next `ticks` ticks, wait on each and call
    `on_tick(tick) -> frame or None` (None: nothing written), logging when each write finished and
    whether that was before the display's deadline. A tick the peer woke too late to see is not
    answered (and not logged). The collector is off inside the loop. Returns the last tick seen."""
    region = run.region
    last = region.tick()
    end = None
    gc.disable()
    try:
        while end is None or last < end:
            tick = region.wait_tick(last, timeout_s)
            assert tick >= 0, "the display stopped ticking"
            if end is None:
                end = tick + ticks - 1
            i = log.n
            log.tick[i] = tick
            log.beat[i] = region.heartbeat_ns()
            frame = on_tick(tick)
            done = time.monotonic_ns()
            if frame is not None:
                log.frame[i] = frame
                log.written_ns[i] = done
                log.on_time[i] = done < run.deadline(tick)
            log.n = i + 1
            last = tick
    finally:
        gc.enable()
    return last


def publish(run: Paced, shown: screen.Screen, *, change: bool) -> int:
    """`shown`'s layout published and its live numbers staged; its generation."""
    generation = run.region.publish_layout(display.layout_message(SETUP_BYTES, shown, change=change))
    display.live_numbers(shown, run.region.live())
    return generation


def mover(run: Paced, generation: int, *, base_x: float, item: int = 0, streaming: bool = True):
    """`on_tick` writing frame `tick` with item `item`'s direction moved a tenth of a degree a tick
    (so every frame's bounds and tiles change)."""
    live = run.region.live()
    k = item * len(shm.LIVE_FIELDS)

    def on_tick(tick):
        x = base_x + 0.1 * (tick % 20)
        live[k] = x
        live[k + 2] = x
        run.region.write_frame(tick, generation, streaming)
        return tick

    return on_tick


def by_tick(reports: dict) -> dict[int, int]:
    """Report row by the tick it answers."""
    return {int(t): i for i, t in enumerate(reports["tick"])}


def expected_codes(shown: screen.Screen | None, flags: int) -> np.ndarray:
    """The panel `exact` says a refresh shows: `shown` drawn (None: black), and each patch at full
    drive or none as the report's flags say."""
    if shown is None:
        codes = np.zeros((PIXELS[1], PIXELS[0], 3), dtype=np.uint16)
    else:
        codes = match.exact_codes(SETUP, shown, (0, 0, PIXELS[0], PIXELS[1]))
    for rect, bit in ((TASK_RECT, shm.TASK), (FLIP_RECT, shm.FLIP)):
        x0, y0, x1, y1 = rect
        codes[y0:y1, x0:x1] = 1023 if flags & bit else 0
    return codes


def moved(shown: screen.Screen, tick: int, base_x: float, item: int = 0) -> screen.Screen:
    """`shown` with item `item` where `mover` put it at `tick`."""
    x = base_x + 0.1 * (tick % 20)
    items = list(shown.items)
    old = items[item]
    items[item] = replace(old, at_left=(x, old.at_left[1]), at_right=(x, old.at_right[1]))
    return replace(shown, items=tuple(items))


def assert_on_time_frames_shown_next(log: Log, reports: dict) -> None:
    """**Every frame the peer wrote before its deadline is the one shown at the next refresh**, not
    late; whatever else happened around it."""
    rows = by_tick(reports)
    checked = 0
    for i in log.rows():
        if log.frame[i] < 0 or not log.on_time[i]:
            continue
        tick = int(log.tick[i])
        assert tick in rows, f"no report answers tick {tick}"
        r = rows[tick]
        assert reports["frame"][r] == log.frame[i], (tick, int(reports["frame"][r]), int(log.frame[i]))
        assert not reports["flags"][r] & shm.LATE, f"frame {log.frame[i]}, written in time, was flagged late"
        checked += 1
    assert checked, "the peer wrote no frame in time"


# ---------------------------------------------------------------------------
# Frame N at refresh N + 1: the rate held
# ---------------------------------------------------------------------------


#: **The stretch rate** (design §9.1, the PI's of 2026-11-20): the pass mark is 120 Hz, no late frame
#: and each frame's work inside 4.17 ms at least 99.9% of the time (design §6.4 and §9.1); 500 Hz is
#: a stretch whose share is reported and never fails a run. So at this rate the rate test reports
#: what it saw (ticks the peer never saw, writes past their deadline, refreshes the display missed)
#: and fails only on a functional error. Every other test is held at every rate.
STRETCH_HZ = 500.0


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_frame_n_shows_at_the_refresh_after_its_tick(paced, hz):
    """Frames written promptly after each tick, a second's worth, an item moving every frame: every
    report of them says `refresh == tick + 1`, shows frame `tick`, none late, the frames consecutive.
    The rate held: on the computer the test runs on, the peer answered every tick before its
    deadline and the display drew every refresh before its moment. **At the 500 Hz stretch**
    (`STRETCH_HZ`) the misses are counted and reported (the test's output and the suite's summary),
    and only a functional error fails it: frames shown out of order, or a frame written in time
    never shown."""
    run = paced(hz, seconds=2.0)
    shown = _screen(_disc(), _bar(), frame_period=1 / hz)
    generation = publish(run, shown, change=True)
    log = Log(int(hz) + 8)
    answer(run, log, int(hz), mover(run, generation, base_x=-8.0))
    summary = run.finish()
    reports = run.reports()
    first, last = int(log.frame[0]), int(log.frame[log.n - 1])
    mine = (reports["frame"] >= first) & (reports["frame"] <= last) & (reports["generation"] == generation)
    mine &= reports["tick"] <= last
    ticks, refreshes, frames = reports["tick"][mine], reports["refresh"][mine], reports["frame"][mine]
    if hz == STRETCH_HZ:
        unseen = int(log.tick[log.n - 1] - log.tick[0] + 1) - log.n
        past = int(sum(1 for i in log.rows() if not log.on_time[i]))
        missed = int(np.sum(refreshes != ticks + 1))
        late = int(np.sum((reports["flags"][mine] & shm.LATE) != 0))
        held = unseen == 0 and past == 0 and missed == 0 and late == 0
        line = (f"{'held' if held else 'not held'} over {log.tick[log.n - 1] - log.tick[0] + 1} ticks on "
                f"{run.start['device']}: {unseen} ticks the peer never saw, {past} writes past their "
                f"deadline, {missed} refreshes the display missed, {late} flagged late; work p50 "
                f"{summary['work_ns_p50']} ns, p99 {summary['work_ns_p99']} ns")
        match.STRETCH.append(line)
        print(f"500 Hz stretch: {line}")
        # Functional: shown in order, and every frame written in time shown.
        assert np.all(np.diff(frames) >= 0), "frames shown out of order"
        in_time = {int(log.frame[i]) for i in log.rows() if log.on_time[i]}
        assert in_time <= set(int(f) for f in frames), sorted(in_time - set(int(f) for f in frames))[:5]
        return
    assert len(frames) == last - first + 1, (len(frames), first, last, summary)
    assert np.array_equal(refreshes, ticks + 1), (refreshes[refreshes != ticks + 1][:5], summary)
    assert np.array_equal(frames, ticks)
    assert np.array_equal(np.diff(frames), np.ones(len(frames) - 1)), "frames not consecutive"
    assert not (reports["flags"][mine] & shm.LATE).any(), summary


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_a_refresh_makes_nothing_on_the_heap_while_items_move(paced, hz):
    """Two items, one moving every frame (its bounds and the tiles it lists in change every
    refresh), the frame block written every tick: **the refreshes that loaded no layout and wrote no
    dump made no heap allocation** (the program counts every one it makes)."""
    run = paced(hz, seconds=1.0)
    shown = _screen(_disc(), _bar(), frame_period=1 / hz)
    generation = publish(run, shown, change=True)
    log = Log(int(hz) + 8)
    answer(run, log, int(hz // 2), mover(run, generation, base_x=-20.0))
    summary = run.finish()
    reports = run.reports()
    drawn = set(int(f) for f in reports["frame"][reports["generation"] == generation])
    assert len(drawn) >= hz // 8, "the item did not move through many frames"
    assert summary["loads"] >= 1 and summary["steady_refreshes"] == summary["refreshes"] - summary["loads"], summary
    assert summary["steady_refreshes"] >= hz // 4, summary
    assert summary["steady_allocations"] == 0, summary


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_a_refresh_the_display_missed_is_reported_where_it_was_shown(paced, hz):
    """Every tenth refresh's draw is held past its moment (`--stall-every 10`): its report names the
    refresh after the one it was drawn for (`refresh == tick + 2`), the tick between is never posted,
    and the run counts each as missed. A report is the refresh a frame was shown at, never the one
    it was meant for."""
    run = paced(hz, seconds=1.0, stall_every=10)
    shown = _screen(_disc(), frame_period=1 / hz)
    generation = publish(run, shown, change=True)
    log = Log(int(hz) + 8)
    answer(run, log, int(hz // 2), mover(run, generation, base_x=-8.0))
    summary = run.finish()
    reports = run.reports()
    stalled = (reports["tick"] + 1) % 10 == 0
    assert stalled.sum() >= 5
    assert np.all(reports["refresh"][stalled] >= reports["tick"][stalled] + 2)
    ticks = set(int(t) for t in reports["tick"])
    assert not any(int(t) + 1 in ticks for t in reports["tick"][stalled]), "a tick after a missed refresh was posted"
    assert summary["missed"] >= int(stalled.sum())


# ---------------------------------------------------------------------------
# A late frame
# ---------------------------------------------------------------------------


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_a_late_frame_repeats_once_and_the_sequence_continues(paced, hz):
    """The peer writes frame n in time, then skips one deadline (writes nothing), then writes n + 1:
    the refresh after the skip is **one `LATE` report repeating frame n's content** (its codes are
    frame n's but for the flip patch), then n + 1, and no frame number is skipped."""
    run = paced(hz, seconds=1.5, dump_every=1)
    shown = _screen(_disc(), frame_period=1 / hz)
    generation = publish(run, shown, change=True)
    log = Log(int(hz) + 8)
    region, live = run.region, run.region.live()
    state = {"next": 0, "skipped": None, "warm": int(hz // 4)}

    def on_tick(tick):
        i = log.n
        # Skip the first deadline after a warm-up whose frame before it was written in time.
        if (state["skipped"] is None and i > state["warm"] and log.tick[i - 1] == tick - 1
                and log.frame[i - 1] >= 0 and log.on_time[i - 1]):
            state["skipped"] = tick
            return None
        frame = state["next"]
        live[0] = live[2] = -8.0 + 0.1 * (frame % 20)
        region.write_frame(frame, generation, True)
        state["next"] = frame + 1
        return frame

    answer(run, log, int(hz // 2), on_tick)
    run.finish()
    reports = run.reports()
    rows = by_tick(reports)
    skipped = state["skipped"]
    assert skipped is not None
    late = rows[skipped]
    answered = list(log.tick[:log.n])
    n = int(log.frame[answered.index(skipped) - 1])
    assert reports["flags"][late] & shm.LATE, "the skipped deadline was not flagged late"
    assert reports["frame"][late] == n
    # Its content is frame n's again: the refresh before it showed n, and the codes are the same but
    # for the flip patch, which alternates.
    before = rows[skipped - 1]
    assert reports["frame"][before] == n and not reports["flags"][before] & shm.LATE
    a, b = run.dump(int(reports["refresh"][before])), run.dump(int(reports["refresh"][late]))
    x0, y0, x1, y1 = FLIP_RECT
    a, b = a.copy(), b.copy()
    a[y0:y1, x0:x1] = b[y0:y1, x0:x1] = 0
    assert np.array_equal(a, b), "the late refresh did not repeat frame n's content"
    match.assert_within_one_level(run.dump(int(reports["refresh"][late])),
                                  expected_codes(moved(shown, n, -8.0), int(reports["flags"][late])))
    # Then n + 1, unless the peer itself was late with it (then it is late, and n + 1 follows).
    if skipped + 1 in answered and log.on_time[answered.index(skipped + 1)]:
        after = rows[skipped + 1]
        assert reports["frame"][after] == n + 1 and not reports["flags"][after] & shm.LATE
    # Exactly one late report around the skip when its neighbours were in time; every frame written
    # in time shown at the next refresh; no frame number skipped, in order.
    assert_on_time_frames_shown_next(log, reports)
    streaming = (reports["tick"] >= log.tick[0]) & (reports["tick"] <= log.tick[log.n - 1])
    shown_frames = reports["frame"][streaming]
    assert np.all(np.diff(shown_frames) >= 0), "frames out of order"
    written_in_time = {int(log.frame[i]) for i in log.rows() if log.frame[i] >= 0 and log.on_time[i]}
    assert written_in_time <= set(int(f) for f in shown_frames)
    # Late reports: the skip, and only where the peer itself was late or never saw the tick.
    late_rows = streaming & ((reports["flags"] & shm.LATE) != 0)
    peer_late = sum(1 for i in log.rows() if log.frame[i] >= 0 and not log.on_time[i])
    unseen = int(log.tick[log.n - 1] - log.tick[0] + 1) - log.n
    assert 1 <= int(late_rows.sum()) <= 1 + peer_late + unseen, (int(late_rows.sum()), peer_late, unseen)


# ---------------------------------------------------------------------------
# The patches
# ---------------------------------------------------------------------------


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_the_flip_patch_alternates_every_refresh(paced, hz):
    """The flip patch is lit at every even refresh and dark at every odd one, refresh after refresh,
    by its report's flag and by the codes the refresh showed: full drive or none."""
    run = paced(hz, seconds=1.0, dump_every=1)
    shown = _screen(_disc(), frame_period=1 / hz)
    generation = publish(run, shown, change=False)
    log = Log(int(hz) + 8)
    answer(run, log, int(hz // 2), mover(run, generation, base_x=-8.0))
    run.finish()
    reports = run.reports()
    session = reports["generation"] == generation
    assert session.sum() >= 16
    drawn_for = reports["tick"] + 1
    lit = (reports["flags"] & shm.FLIP) != 0
    assert np.array_equal(lit[session], drawn_for[session] % 2 == 0)
    # Consecutive refreshes alternate.
    consecutive = np.diff(drawn_for[session]) == 1
    assert consecutive.sum() >= 16
    assert np.all(lit[session][1:][consecutive] != lit[session][:-1][consecutive])
    x0, y0, x1, y1 = FLIP_RECT
    for r in np.flatnonzero(session):
        patch = run.dump(int(reports["refresh"][r]))[y0:y1, x0:x1]
        assert np.all(patch == (1023 if lit[r] else 0)), int(reports["refresh"][r])


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_the_task_patch_toggles_on_a_change_only(paced, hz):
    """The task patch toggles at the first refresh showing a generation whose message says `change`,
    and at no other: not for frames whose live numbers move an item, not for a generation published
    with `change` false. Its codes are full drive or none, as its flag says."""
    run = paced(hz, seconds=1.5, dump_every=1)
    one = _screen(_disc(), frame_period=1 / hz)
    two = _screen(_disc(), _bar(), frame_period=1 / hz)
    region, live = run.region, run.region.live()
    gens = {}
    plan = [(one, True), (two, False), (one, True), (two, False)]
    step = max(4, int(hz // 10))
    state = {"gen": 0}

    def on_tick(tick):
        i = log.n
        if i % step == 0 and i // step < len(plan):
            shown, change = plan[i // step]
            state["gen"] = publish(run, shown, change=change)
            gens[state["gen"]] = change
        live[0] = live[2] = -8.0 + 0.1 * (tick % 20)
        region.write_frame(tick, state["gen"], True)
        return tick

    log = Log(step * len(plan) + step + 8)
    answer(run, log, step * (len(plan) + 1), on_tick)
    run.finish()
    reports = run.reports()
    session = reports["generation"] > 0
    rows = np.flatnonzero(session)
    task = (reports["flags"] & shm.TASK) != 0
    expected, state_now, seen = [], False, set()
    for r in rows:
        g = int(reports["generation"][r])
        if g not in seen:
            seen.add(g)
            if gens[g]:
                state_now = not state_now
        expected.append(state_now)
    assert seen == set(gens), (seen, gens)
    assert list(task[rows]) == expected
    toggles = int(np.sum(np.diff(task[rows].astype(int)) != 0))
    assert toggles == sum(gens.values()) - 1  # the first toggle is from the run's start, dark
    x0, y0, x1, y1 = TASK_RECT
    for r in rows:
        patch = run.dump(int(reports["refresh"][r]))[y0:y1, x0:x1]
        assert np.all(patch == (1023 if task[r] else 0)), int(reports["refresh"][r])


# ---------------------------------------------------------------------------
# No session, between trials, a quiet rig service
# ---------------------------------------------------------------------------


_CLIENT = """
import sys, time
from wl_xcon import shm
region = shm.Region.attach(sys.argv[1])
region.publish_layout(bytes.fromhex(sys.argv[2]))
print("published", flush=True)
if sys.stdin.readline().strip() == "close":
    region.close()
    print("closed", flush=True)
time.sleep(60)
"""


@gpu_mark
@pytest.mark.parametrize("how", ["closed", "killed"])
@pytest.mark.parametrize("hz", RATES)
def test_with_no_session_the_screen_is_black(paced, hz, how, tmp_path):
    """Before any layout is published the screen is black, with no patches; a session shows its
    layout; and once its client has gone (closed its region, or been killed) and the display's
    check of its process (about once a second) has seen it, the screen is black again, the old
    layout not shown, every dumped code zero."""
    run = paced(hz, seconds=3.8, dump_every=4)
    # A client in another process, so that it can be killed.
    run.region.close()
    run.region = None
    shown = _screen(_disc(), frame_period=1 / hz)
    message = display.layout_message(SETUP_BYTES, shown, change=True)
    time.sleep(0.2)
    client = subprocess.Popen([sys.executable, "-c", _CLIENT, run.path, message.hex()],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              cwd=str(match.ROOT))
    try:
        assert client.stdout.readline().strip() == "published"
        published = time.monotonic_ns()
        time.sleep(0.5)
        if how == "closed":
            client.stdin.write("close\n")
            client.stdin.flush()
            assert client.stdout.readline().strip() == "closed"
        else:
            client.kill()
            client.wait()
        gone = time.monotonic_ns()
        run.finish()
    finally:
        client.kill()
        client.wait()
    reports = run.reports()
    start_of = lambda r: run.t0 + int(r) * 10**12 // run.mhz  # noqa: E731
    starts = np.array([start_of(t) for t in reports["tick"]])
    before = starts < published - 10**7
    during = (reports["generation"] > 0)
    after = starts > gone + 1_300_000_000
    assert before.sum() > 4 and during.sum() > 4 and after.sum() > 4, (before.sum(), during.sum(), after.sum())
    for part in (before, after):
        assert np.all(reports["generation"][part] == 0)
        assert not (reports["flags"][part] & (shm.FLIP | shm.TASK)).any()
        dumped = [r for r in reports["refresh"][part] if run.has_dump(int(r))]
        assert dumped
        for r in dumped:
            assert not run.dump(int(r)).any(), f"refresh {r} is not black"
    # The session between showed its layout.
    dumped = [i for i in np.flatnonzero(during) if run.has_dump(int(reports["refresh"][i]))]
    assert dumped
    i = dumped[-1]
    match.assert_within_one_level(run.dump(int(reports["refresh"][i])),
                                  expected_codes(shown, int(reports["flags"][i])))


def _client(path: str, shown: screen.Screen) -> subprocess.Popen:
    """A rig service in another process that attaches, publishes `shown`'s layout and waits."""
    message = display.layout_message(SETUP_BYTES, shown, change=True)
    client = subprocess.Popen([sys.executable, "-c", _CLIENT, path, message.hex()], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True, cwd=str(match.ROOT))
    assert client.stdout.readline().strip() == "published"
    return client


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_a_client_in_a_gone_ones_place_is_shown_its_own_layout(paced, hz):
    """A client killed and another attached in its place within the same second, before the
    display's check of the client has run: the new client's layout is shown from the refresh after
    it is published to the end, never black and never the old client's."""
    run = paced(hz, seconds=3.0, dump_every=4)
    run.region.close()
    run.region = None
    one, two = _screen(_disc(), frame_period=1 / hz), _screen(_bar(), frame_period=1 / hz)
    first = _client(run.path, one)
    try:
        time.sleep(0.3)
        first.kill()
        first.wait()
        second = _client(run.path, two)
        published = time.monotonic_ns()
        try:
            run.finish()
        finally:
            second.kill()
            second.wait()
    finally:
        first.kill()
        first.wait()
    reports = run.reports()
    starts = np.array([run.t0 + int(t) * 10**12 // run.mhz for t in reports["tick"]])
    after = starts > published + 10**7
    assert after.sum() >= 32, after.sum()
    assert np.all(reports["generation"][after] == 2), set(int(g) for g in reports["generation"][after])
    dumped = [i for i in np.flatnonzero(after) if run.has_dump(int(reports["refresh"][i]))]
    assert dumped
    for i in dumped[:: max(1, len(dumped) // 5)]:
        match.assert_within_one_level(run.dump(int(reports["refresh"][i])),
                                      expected_codes(two, int(reports["flags"][i])))


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_between_trials_nothing_is_late(paced, hz):
    """The rig service streams, then writes a frame with `streaming` off and nothing for a second
    (between trials), then streams again: every refresh of that second shows the layout as it stands
    with the last live numbers, flagged `IDLE`, never `LATE` or `QUIET`, the flip patch still
    alternating."""
    run = paced(hz, seconds=2.6, dump_every=3)
    shown = _screen(_disc(), frame_period=1 / hz)
    generation = publish(run, shown, change=True)
    log = Log(int(hz) + 8)
    region = run.region
    answer(run, log, int(hz // 4), mover(run, generation, base_x=-8.0))
    last_live = int(log.frame[log.n - 1])
    # At the next tick, a frame that is not streaming: the live numbers as they stand.
    answer(run, log, 1, lambda tick: (region.write_frame(tick, generation, False), tick)[1])
    idle_frame = int(log.frame[log.n - 1])
    idle_at = time.monotonic_ns()
    time.sleep(1.0)
    resumed_at = time.monotonic_ns()
    answer(run, log, int(hz // 4), mover(run, generation, base_x=-8.0))
    run.finish()
    reports = run.reports()
    idle = (reports["flags"] & shm.IDLE) != 0
    start_of = np.array([run.t0 + int(t) * 10**12 // run.mhz for t in reports["tick"]])
    between = (start_of > idle_at + 10**8) & (start_of < resumed_at)
    assert between.sum() >= 16
    assert idle[between].all()
    assert not (reports["flags"][between] & (shm.LATE | shm.QUIET)).any()
    assert np.all(reports["frame"][between] == idle_frame)
    lit = (reports["flags"][between] & shm.FLIP) != 0
    assert np.array_equal(lit, (reports["tick"][between] + 1) % 2 == 0)
    stands = moved(shown, last_live, -8.0)
    dumped = [i for i in np.flatnonzero(between) if run.has_dump(int(reports["refresh"][i]))]
    assert len(dumped) >= 4
    for i in dumped[:: max(1, len(dumped) // 6)]:
        match.assert_within_one_level(run.dump(int(reports["refresh"][i])),
                                      expected_codes(stands, int(reports["flags"][i])))
    # Streaming again: frames written in time are shown, not idle.
    assert_on_time_frames_shown_next(log, reports)


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_a_quiet_rig_service_leaves_the_background(paced, hz):
    """A rig service that stops writing while streaming: each refresh repeats the last frame, `LATE`,
    for the quiet span (`quiet_refreshes`, a quarter second at the rate), then shows each eye's
    background alone, `QUIET`, the patches as their flags say; the next frame written ends it."""
    run = paced(hz, seconds=2.2, dump_every=2)
    shown = _screen(_disc(), _bar(), frame_period=1 / hz)
    generation = publish(run, shown, change=True)
    assert run.quiet == int(np.ceil(0.25 * hz))
    log = Log(int(hz) + 8)
    answer(run, log, int(hz // 4), mover(run, generation, base_x=-8.0))
    stopped = int(log.tick[log.n - 1])
    time.sleep(0.25 + 0.5)
    answer(run, log, int(hz // 4), mover(run, generation, base_x=-8.0))
    resumed = int(log.tick[[i for i in log.rows() if log.tick[i] > stopped][0]])
    run.finish()
    reports = run.reports()
    rows = by_tick(reports)
    # The refresh that first showed the last frame before the quiet: the span counts from it.
    first = [i for i in range(len(reports["tick"]))
             if reports["frame"][i] == stopped and not reports["flags"][i] & shm.LATE
             and reports["generation"][i] == generation]
    assert first, "the last frame before the quiet was never shown"
    shown_tick = int(reports["tick"][first[0]])
    gap = [rows[t] for t in range(shown_tick + 1, resumed) if t in rows]
    assert len(gap) > run.quiet
    background = replace(shown, items=())
    quiet_seen = 0
    for r in gap:
        drawn_for = int(reports["tick"][r]) + 1
        f = int(reports["flags"][r])
        if drawn_for - (shown_tick + 1) <= run.quiet:
            assert f & shm.LATE and not f & shm.QUIET, (drawn_for, f)
            assert reports["frame"][r] == stopped
        else:
            assert f & shm.QUIET and not f & shm.LATE, (drawn_for, f)
            quiet_seen += 1
            refresh = int(reports["refresh"][r])
            if run.has_dump(refresh):
                match.assert_within_one_level(run.dump(refresh), expected_codes(background, f))
    assert quiet_seen > hz // 4
    # The frame written after the quiet ends it.
    i = list(log.tick[:log.n]).index(resumed)
    if log.on_time[i]:
        r = rows[resumed]
        assert reports["frame"][r] == resumed and not reports["flags"][r] & (shm.QUIET | shm.LATE)


# ---------------------------------------------------------------------------
# The heartbeat
# ---------------------------------------------------------------------------


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_the_heartbeat_moves_every_refresh(paced, hz):
    """Each tick the peer sees comes with a new heartbeat, later than the one before it, on the
    rig service's own CLOCK_MONOTONIC (`time.monotonic_ns`), no later than the moment it is read."""
    run = paced(hz, seconds=1.5)
    log = Log(int(hz) + 8)
    answer(run, log, int(hz // 2), lambda tick: None)
    now = time.monotonic_ns()
    run.finish()
    ticks, beats = log.tick[:log.n], log.beat[:log.n]
    assert np.all(np.diff(ticks) >= 1)
    assert np.all(np.diff(beats) > 0), "a tick came with no new heartbeat"
    assert beats[0] >= run.t0 and beats[-1] <= now
    # Each heartbeat is stored at its refresh's start or after it, never before.
    starts = np.array([run.t0 + int(t) * 10**12 // run.mhz for t in ticks])
    assert np.all(beats >= starts)
    assert run.summary["refreshes"] >= hz // 2


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_a_killed_display_stops_the_heartbeat(paced, hz):
    """A display killed mid-run: its heartbeat and its tick stop where they were, and a wait on the
    tick times out."""
    run = paced(hz, seconds=None)
    log = Log(64)
    last = answer(run, log, 32, lambda tick: None)
    run.proc.kill()
    run.proc.wait()
    beat, tick = run.region.heartbeat_ns(), run.region.tick()
    assert tick >= last
    time.sleep(0.3)
    assert run.region.heartbeat_ns() == beat
    assert run.region.tick() == tick
    assert run.region.wait_tick(tick, 0.2) == -1


# ---------------------------------------------------------------------------
# A live number
# ---------------------------------------------------------------------------


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_a_live_number_written_shows_on_the_next_frame(paced, hz):
    """An opacity changed in the frame block alone (no new layout): the refresh that shows that
    frame has `exact`'s codes with that `Item` replaced, and the refresh before it the old item's."""
    run = paced(hz, seconds=1.2, dump_every=1)
    shown = _screen(_disc(gray=80.0), frame_period=1 / hz)
    generation = publish(run, shown, change=True)
    region, live = run.region, run.region.live()
    opacity = shm.LIVE_FIELDS.index("opacity")
    state = {"changed": None}
    log = Log(int(hz) + 8)

    def on_tick(tick):
        i = log.n
        if state["changed"] is None and i > hz // 8:
            live[opacity] = 0.35
            state["changed"] = tick
        region.write_frame(tick, generation, True)
        return tick

    answer(run, log, int(hz // 4), on_tick)
    run.finish()
    reports = run.reports()
    changed = state["changed"]
    # The first refresh showing the changed frame (or, if the peer was late with it and the next
    # frame overwrote it, the first showing a frame after it: every one carries the new opacity),
    # and the last showing a frame before it (every one carries the old).
    session = reports["generation"] == generation
    after = int(np.flatnonzero(session & (reports["frame"] >= changed))[0])
    before = int(np.flatnonzero(session & (reports["frame"] < changed))[-1])
    assert before < after
    new = replace(shown, items=(replace(shown.items[0], opacity=0.35),))
    for r, expect in ((before, shown), (after, new)):
        match.assert_within_one_level(run.dump(int(reports["refresh"][r])),
                                      expected_codes(expect, int(reports["flags"][r])))
    # The two differ where the disc is: the comparison could fail.
    assert not np.array_equal(expected_codes(shown, 0), expected_codes(new, 0))


@gpu_mark
@pytest.mark.parametrize("hz", RATES)
def test_a_frame_read_before_its_layout_is_shown_with_its_numbers_when_the_layout_arrives(paced, hz):
    """A frame written for a generation not yet published (the disc moved by the frame's live
    numbers), the layout published a tick later with the disc elsewhere in its own numbers: the
    first refresh that shows the new generation shows that frame, the disc where the frame put it."""
    run = paced(hz, seconds=1.2, dump_every=1)
    one = _screen(_disc(), frame_period=1 / hz)
    two = _screen(_disc(at=(12.0, 3.0)), frame_period=1 / hz)
    first = publish(run, one, change=True)
    region, live = run.region, run.region.live()
    warm = int(hz // 8)
    state = {"frame": None}
    log = Log(int(hz) + 8)

    def on_tick(tick):
        i = log.n
        if i < warm:
            region.write_frame(tick, first, True)
            return tick
        if i == warm:
            live[0] = live[2] = -12.0
            region.write_frame(tick, first + 1, True)
            state["frame"] = tick
            return tick
        if i == warm + 1:
            region.publish_layout(display.layout_message(SETUP_BYTES, two, change=False))
            return None
        region.write_frame(tick, first + 1, True)
        return tick

    answer(run, log, int(hz // 4), on_tick)
    run.finish()
    reports = run.reports()
    shown = np.flatnonzero(reports["generation"] == first + 1)
    assert len(shown), "the new generation was never shown"
    r = int(shown[0])
    assert reports["frame"][r] >= state["frame"] and not reports["flags"][r] & shm.LATE
    where = moved(two, 0, -12.0)
    match.assert_within_one_level(run.dump(int(reports["refresh"][r])), expected_codes(where, int(reports["flags"][r])))
    assert not np.array_equal(expected_codes(where, 0), expected_codes(two, 0))


# ---------------------------------------------------------------------------
# A layout the display cannot draw, and the options
# ---------------------------------------------------------------------------


@gpu_mark
def test_a_layout_the_display_cannot_draw_is_black_and_said_once(paced):
    """A layout for another panel than the display's is refused: the screen is black with no
    patches, **each of its refreshes flagged `REFUSED`** naming the refused generation (build E's
    whole-build review, I1: what `display.Display.wait` faults the trial on), the sentence is on
    stderr once, and the next good layout is shown, never flagged."""
    hz = 240.0
    run = paced(hz, seconds=1.2, dump_every=4)
    other = display.Setup(viewports=viewport.viewports(RIG, DIRECT, pixels=(96, 54)), calibration=SRGB,
                          task_patch=Patch("bottom-left", PATCH_PX, PATCH_PX),
                          flip_patch=Patch("bottom-right", PATCH_PX, PATCH_PX), pixels=(96, 54))
    shown = _screen(_disc(), frame_period=1 / hz)
    bad = run.region.publish_layout(display.layout_message(display.encode_setup(other, 1), shown, change=True))
    display.live_numbers(shown, run.region.live())
    log = Log(256)
    answer(run, log, 48, lambda tick: (run.region.write_frame(tick, bad, True), tick)[1])
    good = publish(run, shown, change=True)
    answer(run, log, 48, lambda tick: (run.region.write_frame(tick, good, True), tick)[1])
    run.finish()
    reports = run.reports()
    refused = reports["generation"] == bad
    assert refused.sum() >= 24
    assert not (reports["flags"][refused] & (shm.FLIP | shm.TASK)).any()
    assert (reports["flags"][refused] & shm.REFUSED).all()
    assert (reports["frame"][refused] == 0).all()
    assert not (reports["flags"][~refused] & shm.REFUSED).any()
    for r in reports["refresh"][refused]:
        if run.has_dump(int(r)):
            assert not run.dump(int(r)).any()
    sentence = f"wlx-display: layout {bad} is not drawn: the layout is for a panel of 96 × 54 px, and this display draws 64 × 36 px"
    assert run.stderr.count(sentence) == 1, run.stderr
    assert (reports["generation"] == good).sum() >= 24


@display_mark
def test_paced_refuses_what_it_cannot_run_with_a_sentence(display_binary, region_path):
    """`offscreen --paced` refuses, before it opens a device or makes a region, a rate, a size or a
    span that is none, an option of the one-frame mode, and region parameters out of range."""
    cases = [
        (["--paced", "0"], "--paced is a refresh rate in hertz above 0"),
        (["--paced", "fast"], "--paced is a refresh rate in hertz, not \"fast\""),
        (["--paced", "240", "--pixels", "0,36"], "--pixels is W,H in whole pixels above 0"),
        (["--paced", "240", "--seconds", "-1"], "--seconds is a number of seconds above 0"),
        (["--paced", "240", "--max-items", "0"], "max_items must be positive"),
        (["--paced", "240", "--input", "x"], "--input is not an option of offscreen --paced"),
    ]
    for extra, sentence in cases:
        done = subprocess.run([str(display_binary("wlx-display")), "offscreen", "--path", region_path, *extra],
                              capture_output=True, text=True, timeout=60)
        assert done.returncode == 2, (extra, done.stdout, done.stderr)
        assert done.stderr.startswith("wlx-display: ") and sentence in done.stderr, (sentence, done.stderr)
        assert not Path(region_path).exists()
