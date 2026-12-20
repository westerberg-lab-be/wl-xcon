"""Touch, the kiosk's second input, as a `World` (the kiosk design §5.4; its plan's Task 2).

`touch.World` answers `task.Touched(window)` from a `Panel` -- "the panel is down inside
`window`" -- and hands every other question to the world it wraps. A touch a guard decided on
strobes once (`strobe`, a kiosk's `RESPONSE_TOUCH`, whose number is asked of wl-xtasks and not
written here). `Evdev` reads the panel through the kernel's event interface with each event's own
kernel stamp, after setting that stamp's clock to `CLOCK_MONOTONIC` (agreed with wl-touchtrain on
2026-12-06; its interface note §6 at `f80f1b9`). What is held here: the guard inside its window
only; one word per decided touch, none while the finger rests; the demo pointer and the panel
agreeing on 20 points around a window's edge; the clock set before the first read; a recorded
byte stream decoded with its stamps; `Absent` refusing; and `happened` building nothing.

Engine test material: every clock is injected and nothing sleeps; no timing claim rests on any
number here (CLAUDE.md).
"""

from __future__ import annotations

import math
import struct
import tracemalloc
from pathlib import Path

import pytest

from _rig import DIRECT, RIG
from wl_xcon import dio, pointer, run, touch, viewport
from wl_xcon.codes import Allocation
from wl_xcon.task import (REMEMBERED, After, On, Outcome, Pressed, State, Touched, Touching,
                          Trial, Window)
from wl_xcon.touch import Absent, Evdev, OnPanel, Simulated, Touch, TouchAbsent, World

#: The panel's one viewport, direct view: a kiosk's screen is seen whole.
VP = viewport.viewports(RIG, DIRECT)[0]

#: A test's own number standing in for `RESPONSE_TOUCH`'s, **never an allocation**: the real one
#: is asked of wl-xtasks (`codes.UNNUMBERED`), so no number is written for it anywhere else.
STAND_IN = 32767

#: Windows by name, as a drawer places them: center (x, y) and radius, degrees.
PAD = (5.0, 3.0, 2.0)
FAR = (-8.0, 0.0, 2.0)
WINDOWS = {"pad": PAD, "far": FAR}


class _Clock:
    """The host's monotonic clock, injected: what `Simulated` reads."""

    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def _px(x_deg: float, y_deg: float) -> tuple[int, int]:
    """The pixel showing the position `(x_deg, y_deg)`, forward through `D · tan` per axis, as
    the drawer places a stimulus (`viewport`): rows run top to bottom, y is up."""
    x_cm = VP.distance_cm * math.tan(math.radians(x_deg))
    y_cm = VP.distance_cm * math.tan(math.radians(y_deg))
    col = (x_cm + VP.ahead_cm[0]) / VP.pitch_cm[0] + VP.width_px / 2 - 0.5
    row = VP.height_px / 2 - (y_cm + VP.ahead_cm[1]) / VP.pitch_cm[1] - 0.5
    return round(col), round(row)


def _deg(x_px: int, y_px: int) -> tuple[float, float]:
    """Where pixel `(x_px, y_px)`'s center is, in degrees, through `D · tan` per axis."""
    x_cm = (x_px + 0.5 - VP.width_px / 2) * VP.pitch_cm[0] - VP.ahead_cm[0]
    y_cm = (VP.height_px / 2 - (y_px + 0.5)) * VP.pitch_cm[1] - VP.ahead_cm[1]
    return (math.degrees(math.atan2(x_cm, VP.distance_cm)),
            math.degrees(math.atan2(y_cm, VP.distance_cm)))


def _around(cx: float, cy: float, reach: float, toward: float) -> tuple[float, float]:
    """The position `reach` degrees of true visual angle from `(cx, cy)`, toward `toward` degrees
    counterclockwise from rightward, in the window's own frame (`viewport.local_true_angle`'s)."""
    c = [math.tan(math.radians(cx)), math.tan(math.radians(cy)), 1.0]
    norm = math.sqrt(sum(v * v for v in c))
    c = [v / norm for v in c]
    ex = [1.0 - c[0] * c[0], -c[0] * c[1], -c[0] * c[2]]
    norm = math.sqrt(sum(v * v for v in ex))
    ex = [v / norm for v in ex]
    ey = [c[1] * ex[2] - c[2] * ex[1], c[2] * ex[0] - c[0] * ex[2], c[0] * ex[1] - c[1] * ex[0]]
    r, a = math.radians(reach), math.radians(toward)
    v = [math.cos(r) * c[i] + math.sin(r) * (math.cos(a) * ex[i] + math.sin(a) * ey[i])
         for i in range(3)]
    return math.degrees(math.atan2(v[0], v[2])), math.degrees(math.atan2(v[1], v[2]))


def _world(script, clock, inner=None, strobe=None) -> World:
    return World(Simulated(script, clock), OnPanel(VP, WINDOWS), inner or run.Quiet(),
                 strobe=strobe or (lambda: None))


def test_simulated_touch_answers_touched_inside_its_window_only():
    """`Touched(window)` holds while the panel is down inside that window and at no other time:
    not before the first touch, not on a lift inside it, not down in another window or between
    them. Every other guard, and where gaze is, are the inner world's."""
    pad, far, between = _px(*PAD[:2]), _px(*FAR[:2]), _px(0.0, 0.0)
    script = [Touch(*pad, True, 1.0), Touch(*pad, False, 2.0), Touch(*far, True, 3.0),
              Touch(*between, True, 4.0)]
    clock = _Clock(0.5)
    inner = run.Scripted(at_frame={Pressed("lever"): 3}, inside={2: "fix"})
    world = _world(script, clock, inner)

    answers = []
    for t in (0.5, 1.0, 1.5, 2.0, 3.0, 4.0):
        clock.t = t
        answers.append((world.happened(Touched("pad"), "s", 1),
                        world.happened(Touched("far"), "s", 1),
                        world.happened(Touched("nowhere"), "s", 1)))
    assert answers == [(False, False, False), (True, False, False), (True, False, False),
                       (False, False, False), (False, True, False), (False, False, False)]
    assert [world.happened(Pressed("lever"), "s", f) for f in (2, 3)] == [False, True]
    assert [world.in_window("fix", f) for f in (1, 2)] == [False, True]
    assert world.signal(1) == "ok"


def test_a_decided_touch_strobes_once():
    """**One word per touch a guard decided on, none while the finger rests** (§5.4): a finger
    put down inside the window and left there answers the guard on every frame it is asked and
    strobes once; lifted and put down outside, nothing; slid inside without a lift, the guard
    decides on it then, once. **A finger still resting as the next trial begins decides nothing**
    (the PI, 2026-12-07: it "must lift and touch again"); lifted and put down again, it decides
    afresh, on that trial's record. The card is a recorded one, its word looked up by name in the
    allocation (`touch.response_touch`)."""
    pad, outside = _px(*PAD[:2]), _px(0.0, 0.0)
    script = ([Touch(*pad, True, 6.0), Touch(*pad, False, 16.0), Touch(*outside, True, 21.0),
               Touch(*pad, True, 26.0)])
    card = dio.Simulated()
    clock = _Clock(1.0)
    world = _world(script, clock, strobe=touch.response_touch(
        card, Allocation(task_events={STAND_IN: "RESPONSE_TOUCH"})))
    assert world.decided is None

    world.began("s", 1)
    answered = []
    for frame in range(1, 36):
        clock.t = float(frame)
        world.display({}, frame)
        answered.append(world.happened(Touched("pad"), "s", frame))
    assert answered == [False] * 5 + [True] * 10 + [False] * 10 + [True] * 10
    assert card.codes == [STAND_IN, STAND_IN]
    assert world.decided is script[3], "the touch decided on, with its kernel stamp"

    world.began("s", 1)                # the next trial, the finger still resting inside
    world.display({}, 1)
    assert not world.happened(Touched("pad"), "s", 1)
    assert not world.happened(Touched("pad"), "s", 2)
    assert card.codes == [STAND_IN] * 2

    # A lift while no `Touched` guard is asked (a state waiting on a timer) still ends the
    # contact: the world looks at the panel every frame it displays.
    card = dio.Simulated()
    clock = _Clock(0.5)
    world = _world([Touch(*pad, True, 1.0), Touch(*pad, False, 4.0), Touch(*pad, True, 7.0)],
                   clock, strobe=touch.response_touch(
                       card, Allocation(task_events={STAND_IN: "RESPONSE_TOUCH"})))
    world.began("s", 1)
    for frame in range(1, 10):
        clock.t = float(frame)
        world.display({}, frame)
        if frame not in (4, 5, 6):
            assert world.happened(Touched("pad"), "s", frame)
    assert card.codes == [STAND_IN, STAND_IN]


def test_the_pointer_and_the_panel_agree_on_a_shared_table_of_points():
    """**The demo pointer and `touch.World` give the same answer** (§5.4, "`Simulated` and the demo
    pointer answer the same guard") for 20 points around a window's edge, 0.05° of true visual
    angle inside it and outside it in turn, each a pixel of the panel (about 0.02° here): the
    pointer is put at that pixel's center in degrees, its button pressed once the trial began,
    and the panel touched at the pixel. Half are inside, so agreeing is not both answering no. The
    window is 20° out, where
    a per-axis distance would make it 6% shorter than it is tall (`gaze.Tracked.in_window`), far
    more than the margin."""
    cx, cy, radius = 20.0, 4.0, 2.0
    trial = Trial(start="s", windows=[Window("pad", at=(cx, cy), radius=radius, on=REMEMBERED)],
                  states=[State("s", go=[On(Touched("pad"), Outcome.CORRECT),
                                         On(After(1.0), Outcome.NO_RESPONSE)])])
    table = []
    for k in range(20):
        reach = radius + (-0.05 if k % 2 == 0 else 0.05)
        table.append(_px(*_around(cx, cy, reach, 18.0 * k)))

    from test_pointer import FRAME, T0, _Clock as _Wall, _Page, frame_at

    by_pointer, by_panel = [], []
    for x_px, y_px in table:
        wall = _Wall()
        page = _Page(wall)
        source = pointer.Source(page.receive, seed=1, noise_deg=0.0)
        pace = pointer.Pace(FRAME, clock=wall, sleep=wall.sleep)
        x_deg, y_deg = _deg(x_px, y_px)
        # Up on the trial's first frame and pressed on its second: a press begun after the state
        # began, as a touch must be (`Touched`'s edge; the Task 13b review, I1).
        for frame in range(1, 4):
            page.pointer(frame_at(T0, frame), x_deg, y_deg, button=frame > 1)
        demo = pointer.worlds(source, pace=pace)(trial, {}, 0)
        demo.began("s", 1)
        for frame in range(1, 4):
            demo.display({}, frame)
            answer = demo.happened(Touched("pad"), "s", frame)
        by_pointer.append(answer)

        panel = World(Simulated([Touch(x_px, y_px, True, 1.0)], _Clock(2.0)),
                      OnPanel(VP, {"pad": (cx, cy, radius)}), run.Quiet(), strobe=lambda: None)
        by_panel.append(panel.happened(Touched("pad"), "s", 1))

    assert by_pointer == by_panel
    assert by_panel == [k % 2 == 0 for k in range(20)]


#: Linux's `input_event` on a 64-bit host, read from `include/uapi/linux/input.h`: a `timeval`
#: of two longs, then `type` and `code` (u16) and `value` (s32), 24 bytes, little-endian on the
#: kiosk's x86-64 or arm64 host.
_EVENT = struct.Struct("<qqHHi")


def _events(*rows) -> bytes:
    return b"".join(_EVENT.pack(*row) for row in rows)


#: A finger put down at (100, 200), moved to (110, 200), and lifted, with the kernel's stamps:
#: the single-touch axes and `BTN_TOUCH` a panel reports, a multitouch slot's own axis (another
#: value, passed over) and a miscellaneous event among them, each frame closed by `SYN_REPORT`,
#: and one frame that changes nothing the contact is.
RECORDED = _events(
    (10, 500_000, touch.EV_ABS, touch.ABS_X, 100),
    (10, 500_000, touch.EV_ABS, touch.ABS_MT_POSITION_X, 999),
    (10, 500_000, touch.EV_ABS, touch.ABS_Y, 200),
    (10, 500_000, touch.EV_KEY, touch.BTN_TOUCH, 1),
    (10, 500_000, 0x04, 0x05, 12345),
    (10, 500_000, touch.EV_SYN, touch.SYN_REPORT, 0),
    (10, 508_000, 0x04, 0x05, 12346),
    (10, 508_000, touch.EV_SYN, touch.SYN_REPORT, 0),
    (10, 516_000, touch.EV_ABS, touch.ABS_X, 110),
    (10, 516_000, touch.EV_SYN, touch.SYN_REPORT, 0),
    (10, 600_000, touch.EV_KEY, touch.BTN_TOUCH, 0),
    (10, 600_000, touch.EV_SYN, touch.SYN_REPORT, 0),
)


def test_parse_reads_a_recorded_byte_stream():
    """A recorded stream of `input_event` records decodes to one `Touch` a frame -- down, move,
    up -- each keeping its kernel stamp as `at`, the position carried across frames, read in two
    pieces cut mid-frame through one decoder's state, as a reader's reads may cut it. The record
    size is the header's; a piece that is not whole records is refused."""
    assert touch.EVENT_SIZE == _EVENT.size == 24
    out: list = []
    state = touch.Decoder()
    cut = 9 * _EVENT.size
    assert touch.parse(RECORDED[:cut], out, state) == 1
    assert touch.parse(RECORDED[cut:], out, state) == 2
    assert [(t.x_px, t.y_px, t.down) for t in out] == [(100, 200, True), (110, 200, True),
                                                      (110, 200, False)]
    assert [t.at for t in out] == pytest.approx([10.5, 10.516, 10.6], abs=1e-9)
    whole: list = []
    assert touch.parse(RECORDED, whole) == 3 and whole == out
    with pytest.raises(ValueError, match="24"):
        touch.parse(RECORDED[:30], [])


class _Device:
    """The kernel's side of an event device, faked: every call recorded in order, the reads
    answering `chunks` and then end of file."""

    def __init__(self, chunks=(), refuse_clock: bool = False) -> None:
        self.calls: list = []
        self.chunks = list(chunks)
        self.refuse_clock = refuse_clock

    def open(self, path, flags):
        self.calls.append(("open", path, flags))
        return 7

    def ioctl(self, fd, request, arg):
        self.calls.append(("ioctl", fd, request, arg))
        if self.refuse_clock:
            raise OSError(22, "Invalid argument")
        return 0

    def read(self, fd, size):
        self.calls.append(("read", fd))
        return self.chunks.pop(0) if self.chunks else b""

    def close(self, fd):
        self.calls.append(("close", fd))


def test_evdev_sets_the_monotonic_clock_before_reading():
    """**`EVIOCSCLOCKID` with `CLOCK_MONOTONIC` is the first thing done to the device**, before
    its first read: evdev stamps in the realtime clock by default, which steps under NTP. The
    request is `_IOW('E', 0xa0, int)` and its argument a pointer to the C int 1, which the kernel
    copies in (`drivers/input/evdev.c`), so a buffer holding it, never the bare integer. A device
    that refuses the clock is refused, closed and never read. The stream read is the panel's;
    at its end the reader stops, the panel is no longer alive and holds no finger."""
    assert touch.CLOCK_MONOTONIC == 1
    assert touch.EVIOCSCLOCKID == (1 << 30) | (4 << 16) | (ord("E") << 8) | 0xA0 == 0x400445A0

    device = _Device([RECORDED])
    panel = Evdev(Path("/dev/input/event5"), ioctl=device.ioctl, opener=device.open,
                  read=device.read, close=device.close)
    panel.start()
    panel.join(5.0)
    kinds = [call[0] for call in device.calls]
    assert kinds[:3] == ["open", "ioctl", "read"]
    assert device.calls[0][1] == "/dev/input/event5"
    _, fd, request, arg = device.calls[1]
    assert (fd, request) == (7, touch.EVIOCSCLOCKID)
    assert struct.unpack("@i", bytes(arg)) == (touch.CLOCK_MONOTONIC,)
    assert kinds[-1] == "close"
    assert panel.seen == 3
    assert not panel.alive() and panel.latest() is None

    refused = _Device([RECORDED], refuse_clock=True)
    panel = Evdev(Path("/dev/input/event5"), ioctl=refused.ioctl, opener=refused.open,
                  read=refused.read, close=refused.close)
    with pytest.raises(touch.ClockRefused, match="CLOCK_MONOTONIC"):
        panel.start()
    assert [call[0] for call in refused.calls] == ["open", "ioctl", "close"]
    assert not panel.alive()


def test_absent_refuses():
    """**No panel named is a refusal, never "nobody touching"**, which would read as an animal
    that never touched: every call refuses, and so does a world on it the moment a `Touched` guard
    is asked. A world is never built without its strobe, and a strobe is never built for an
    allocation that does not give `RESPONSE_TOUCH`: it refuses, naming the ask."""
    for call in (Absent().latest, Absent().alive):
        with pytest.raises(TouchAbsent, match="no touch panel"):
            call()
    world = World(Absent(), OnPanel(VP, WINDOWS), run.Quiet(), strobe=lambda: None)
    with pytest.raises(TouchAbsent):
        world.happened(Touched("pad"), "s", 1)
    assert world.happened(Pressed("lever"), "s", 1) is False
    with pytest.raises(TypeError):
        World(Absent(), OnPanel(VP, WINDOWS), run.Quiet())
    with pytest.raises(touch.NotAllocated, match="pending-wl-xtasks-amendments.md"):
        touch.response_touch(dio.Simulated(), Allocation())


def _growth(before, after) -> list:
    return [stat for stat in after.compare_to(before, "filename")
            if stat.size_diff > 0 and stat.traceback[0].filename == touch.__file__]


def test_happened_allocates_nothing():
    """**On the trial loop's path**: 10,000 frames of a finger resting inside the window, each
    asking `Touched` inside and outside it, the loop's `Touching` and a guard the inner world
    answers, through the display, keep nothing `touch.py` allocates: the panel's latest touch is a
    reference, the window's test floats and `math` only. The finger comes down after the state
    began, so `Touched` holds throughout."""
    pad = _px(*PAD[:2])
    clock = _Clock(0.5)
    world = _world([Touch(*pad, True, 1.0)], clock)
    world.began("s", 1)
    clock.t = 2.0
    asks = (Touched("pad"), Touched("far"), Touching("pad"), Pressed("lever"))

    def frames(n: int) -> None:
        for frame in range(1, n + 1):
            world.display({}, frame)
            for guard in asks:
                world.happened(guard, "s", frame)

    frames(50)
    tracemalloc.start()
    try:
        frames(1)
        before = tracemalloc.take_snapshot()
        frames(10_000)
        after = tracemalloc.take_snapshot()
    finally:
        tracemalloc.stop()
    assert _growth(before, after) == []
    assert world.happened(Touched("pad"), "s", 1) and not world.happened(Touched("far"), "s", 1)


def test_join_waits_for_a_reader_still_reading_to_stop():
    """**`Evdev.join`**: the reader is held inside its first read until a timer lets it go; `join`
    returns only once it has stopped, so the panel is then no longer alive. A join that waits for
    nothing returns at once, the reader still holding the panel alive. A panel never started has
    nothing to wait for."""
    import threading
    import time

    assert Evdev(Path("/dev/input/event5")).join(0.01) is None

    device = _Device([RECORDED])
    let_go = threading.Event()
    read = device.read

    def held(fd, size):
        assert let_go.wait(5.0)
        return read(fd, size)

    panel = Evdev(Path("/dev/input/event5"), ioctl=device.ioctl, opener=device.open,
                  read=held, close=device.close)
    panel.start()
    assert panel.alive()
    timer = threading.Timer(0.2, let_go.set)
    timer.start()
    began = time.monotonic()
    try:
        panel.join(5.0)
        waited = time.monotonic() - began
    finally:
        let_go.set()
        timer.join()

    assert not panel.alive(), "join returned with the reader still reading"
    assert waited >= 0.1
