"""Touch: the kiosk's input of where a finger is on the screen, as a `World` (the kiosk design
§5.4; its plan's Task 2).

**An apparatus beside the card, the pump and the camera**, with the same face in every form
(`Panel`), so a kiosk cannot tell a simulated cage from a real one (S6 §6, the rule `dio` keeps):

- `latest()`, the newest `Touch`: where the finger is in the panel's pixels, whether it is down,
  and `at`, **the kernel's own stamp of the event, on the host's `CLOCK_MONOTONIC`, in seconds**;
  `None` before any. **A reference to a touch already built**, never a new one per call: a kiosk
  reads it every frame of a trial (the plan's Global Constraints);
- `alive()`, whether the panel is answering at all (a panel that stopped is a fault, §5.6).

**The forms.**

- `Simulated` plays a script of touches by an injected clock: the simulated cage's panel.
- `Absent`, used when no panel is named: **every call refuses** (`TouchAbsent`). It never answers
  "no finger", which would read as an animal that never touched.
- `Evdev`, the panel through the kernel's event interface (`/dev/input/event*`). It opens the
  device and **sets the device's event clock to `CLOCK_MONOTONIC` before its first read**
  (`EVIOCSCLOCKID`): evdev stamps events on the realtime clock by default, which steps under NTP.
  That is the clock each word's `mono` is read on (`codelog.Timed`), so an offline fit of the
  recorder's strobe stamps against `mono` places each touch on the recording's clock **from its
  own kernel stamp**, not from when its `RESPONSE_TOUCH` arrived (agreed with `wl-touchtrain`
  2026-12-06; its interface note `docs/wl-xcon-interface-note.md` §6, branch `kiosk-design` at
  `f80f1b9`, read 2026-12-06; nothing here imports it). A device that refuses the clock is
  refused (`ClockRefused`). A reader thread decodes the device's records (`parse`) and keeps the
  newest touch in one slot, which `latest()` hands out.

**What `Evdev` reads, and what it does not.** One contact: the single-touch axes and `BTN_TOUCH`
(`ABS_X`, `ABS_Y`), which a multitouch panel's driver also reports for its first contact; a
slot's own axes are passed over. **The axes are taken as the panel's pixels**: a panel whose
axis range is not its display's needs its range mapped (`EVIOCGABS`), which waits on
`wl-touchtrain`'s note for the touch input device, the one item its bridge note leaves out
(that note's own scope; XC-631).

**The world.** `World(panel, contains, inner, *, strobe)` is a `run.World` whose
`happened(Touched(window), ...)` is "the panel is down inside `window`, in a contact begun since
the state began", where `contains(window,
x_px, y_px)` is the drawer's own map of the window at its place (`OnPanel`: the touch's own pixel
taken through `D · tan` per axis to a direction, and the window's true visual angle at its own
location, as `gaze.Tracked.in_window` judges gaze, never a mean pixels-per-degree); every other
guard, and where gaze is, are `inner`'s. **A touch a guard decided on strobes once** (§5.4: "each
touch a guard decides on strobes `RESPONSE_TOUCH`"): `strobe()` is called the first time a
`Touched` guard answers true for a contact, and not again while that finger stays down, wherever
it slides; a contact is over once the world sees the panel up (it looks every frame, in
`display`), and each trial's first frame (`began(..., 1)`) starts afresh, so a touch that
decides a trial is on that trial's record even if the finger rested since the last one. A lift
and a new touch inside one frame are seen as one contact. **A finger down as a state begins
counts for nothing there until it lifts and touches again** (the PI, 2026-12-07, of a finger
resting on the center as the dot appears: it "must lift and touch again"; the kiosk plan's Task
13b): `began` notes whether the panel is down, `display` that it went up, and `Touched` asks for
the lift -- an edge kept from the panel frame by frame, never `Touch.at` compared with the trial's
clock, whose time is not the panel's. So a finger held on the center dot through the go and slid
onto the target answers nothing; lifted and put down there, it answers. **`Touching(window)`** is
the panel down inside the window, whenever that contact began, never strobed: the trial loop's own
question, from which it derives a touch hold (`task.HoldTouch`) and its break (`task.Untouched`)
as it derives `Hold` and `Exited` from gaze. **`width_mm`** is a stimulus's narrower span on the
panel at its own place, for the warning of a dot no wider than a finger (`FINGER_MM`, a
placeholder; `preflight.finger`). **`strobe` has no default**: a world
that dropped the code would leave touches with no route to the recording clock (S2 §5.1, "Touch
has no hardware line"), so a world is never built without one.

**`RESPONSE_TOUCH` has no number** (the kiosk plan's Call 10): it is a `TaskEvent`, whose
numbering ADR-0007 gives to wl-xtasks, so it is asked there (`codes.UNNUMBERED`) and written
nowhere here. `response_touch(card, allocation)` builds a kiosk's strobe from the allocation by
name, and **refuses, naming the ask, while the allocation does not give it** (`NotAllocated`).

**Sources, read 2026-12-06** at Linux `master` `d14d00a5fea1ee2540be6a2238314b7ba1e41f86`:
`include/uapi/linux/input.h` (`struct input_event` from line 28; `EVIOCSCLOCKID` at line 243,
`_IOW('E', 0xa0, int)`), `include/uapi/asm-generic/ioctl.h` (`_IOW`'s encoding, `_IOC_WRITE` 1,
the size at bit 16, the type at bit 8), `include/uapi/linux/input-event-codes.h` (the event
types and codes below) and `drivers/input/evdev.c` (`EVIOCSCLOCKID` copies an `unsigned int` in
from the pointer it is given, so the argument is a buffer holding the clock's id, never the bare
integer). The generic encoding is x86-64's and arm64's, the kiosk host's; another architecture
encodes `_IOW` differently.

**No timing claim** (CLAUDE.md): nothing here measures a panel, its stamps or the path to the
recorder. Standard library only, but for `geometry.separation_deg`, the rig's own angle.
"""

from __future__ import annotations

import fcntl
import math
import os
import struct
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from wl_xcon.geometry import separation_deg
from wl_xcon.task import Guard, Touched, Touching

#: Event types and codes, from `include/uapi/linux/input-event-codes.h` (the module docstring).
EV_SYN = 0x00
EV_KEY = 0x01
EV_ABS = 0x03
SYN_REPORT = 0
BTN_TOUCH = 0x14A
ABS_X = 0x00
ABS_Y = 0x01
#: A multitouch slot's own axis, passed over (one contact is read, through `ABS_X` and `ABS_Y`).
ABS_MT_POSITION_X = 0x35

#: Linux's `CLOCK_MONOTONIC` clock id, the value `EVIOCSCLOCKID` is given. Linux's own number,
#: written out: `time.CLOCK_MONOTONIC` is the running platform's, another number on macOS.
CLOCK_MONOTONIC = 1


def _IOW(kind: str, number: int, size: int) -> int:
    """`asm-generic/ioctl.h`'s `_IOW`: write, the argument's size, the type, the number."""
    return (1 << 30) | (size << 16) | (ord(kind) << 8) | number


#: `_IOW('E', 0xa0, int)`: set the clock this file's events are stamped on. `int` is 4 bytes.
EVIOCSCLOCKID = _IOW("E", 0xA0, 4)

#: `EVIOCSCLOCKID`'s argument: the clock's id as a C `int`, in a buffer, whose address the
#: kernel reads it from (`drivers/input/evdev.c`).
_CLOCK_ARGUMENT = struct.pack("@i", CLOCK_MONOTONIC)

#: `struct input_event` on a 64-bit host: a `timeval` of two longs, seconds and microseconds,
#: then `type` and `code` (u16) and `value` (s32). Little-endian, the kiosk host's order.
_EVENT = struct.Struct("<qqHHi")
#: Its size, 24 bytes: every read of the device is whole records of it.
EVENT_SIZE = _EVENT.size

#: How many records one read of the device asks for: a bound on one read's work, not a claim
#: about how often a panel reports.
READ_EVENTS = 64


class TouchAbsent(RuntimeError):
    """No touch panel is named, so there is nothing to read."""


class ClockRefused(RuntimeError):
    """The device would not stamp its events on `CLOCK_MONOTONIC`."""


class NotAllocated(RuntimeError):
    """The allocation gives no code for `RESPONSE_TOUCH`, which is asked of wl-xtasks."""


@dataclass(frozen=True, slots=True)
class Touch:
    """One reading of the panel: where the finger is, in the panel's pixels from its top-left
    corner, whether it is down, and `at`, the kernel's stamp, `CLOCK_MONOTONIC` seconds."""

    x_px: int
    y_px: int
    down: bool
    at: float


class Panel(Protocol):
    """Every form's face (the module docstring)."""

    def latest(self) -> Touch | None:
        """The newest touch, a reference to one already built; `None` before any."""

    def alive(self) -> bool:
        """Whether the panel is answering at all."""


class Simulated:
    """**A panel that plays a script** (the module docstring): `latest()` is the last touch whose
    `at` the clock has reached, and `None` before the first. The script must be in order of `at`.
    A read only moves an index forward. The clock is the host's in a kiosk and a test's own in a
    test."""

    def __init__(self, script: Sequence[Touch], clock: Callable[[], float]) -> None:
        touches = tuple(script)
        for earlier, later in zip(touches, touches[1:]):
            if later.at < earlier.at:
                raise ValueError(f"a script's touches are in order of their times; the touch at "
                                 f"{later.at:g} s comes after the one at {earlier.at:g} s")
        self._clock = clock
        self._touches = touches
        self._count = len(touches)
        self._next = 0
        self._touch: Touch | None = None

    def latest(self) -> Touch | None:
        now = self._clock()
        while self._next < self._count and self._touches[self._next].at <= now:
            self._touch = self._touches[self._next]
            self._next += 1
        return self._touch

    def alive(self) -> bool:
        return True


class Absent:
    """**No panel named**: every call refuses, never "no finger" (the module docstring)."""

    def _refuse(self):
        raise TouchAbsent("no touch panel is named, so nothing can say where a finger is; name "
                          "the kiosk's panel, or the simulated one for a simulated cage")

    def latest(self) -> Touch | None:
        self._refuse()

    def alive(self) -> bool:
        self._refuse()


class Decoder:
    """**What one contact is, between records**: the position and whether it is down, carried
    from frame to frame (a frame reports only what changed), and whether this frame changed
    anything. A reader keeps one across its reads, which may cut a frame."""

    __slots__ = ("x", "y", "down", "changed")

    def __init__(self) -> None:
        self.x = 0
        self.y = 0
        self.down = False
        self.changed = False


def parse(buffer: bytes, out: list, state: Decoder | None = None) -> int:
    """Decode `buffer`, whole `input_event` records, appending one `Touch` to `out` for each
    frame (closed by `SYN_REPORT`) that changed the contact, stamped with that report's kernel
    time; return how many were appended. `state` carries the contact across calls; a fresh one by
    default. A buffer that is not whole records is refused: the kernel reads whole ones."""
    size = len(buffer)
    if size % EVENT_SIZE:
        raise ValueError(f"an event device is read in whole {EVENT_SIZE}-byte records; "
                         f"{size} bytes is not")
    if state is None:
        state = Decoder()
    added = 0
    for seconds, microseconds, kind, code, value in _EVENT.iter_unpack(buffer):
        if kind == EV_ABS:
            if code == ABS_X:
                state.x, state.changed = value, True
            elif code == ABS_Y:
                state.y, state.changed = value, True
        elif kind == EV_KEY and code == BTN_TOUCH:
            state.down, state.changed = value != 0, True
        elif kind == EV_SYN and code == SYN_REPORT and state.changed:
            out.append(Touch(state.x, state.y, state.down, seconds + microseconds / 1e6))
            state.changed = False
            added += 1
    return added


class Evdev:
    """**The panel through the kernel's event interface** (the module docstring). `start()` opens
    `path`, sets its event clock to `CLOCK_MONOTONIC` before any read, and starts the reader
    thread; `latest()` is the newest touch it decoded, and `alive()` whether it is still reading.
    The system calls are injected (`opener`, `ioctl`, `read`, `close`), so a test is the kernel.

    When its reads end (end of file, an error), the reader stops: the panel is no longer alive and
    holds no finger, so a stale touch never answers a guard. `seen` counts the touches decoded."""

    def __init__(self, path: Path, *, ioctl=fcntl.ioctl, opener=os.open, read=os.read,
                 close=os.close) -> None:
        self.path = Path(path)
        self._ioctl = ioctl
        self._open = opener
        self._read = read
        self._close = close
        self._touch: Touch | None = None
        self._thread: threading.Thread | None = None
        self._reading = False
        #: Touches decoded since `start`.
        self.seen = 0
        #: Why the reader stopped, if it stopped on an error.
        self.error: BaseException | None = None

    def start(self) -> None:
        fd = self._open(str(self.path), os.O_RDONLY)
        try:
            self._ioctl(fd, EVIOCSCLOCKID, _CLOCK_ARGUMENT)
        except OSError as error:
            self._close(fd)
            raise ClockRefused(
                f"{self.path} would not stamp its events on CLOCK_MONOTONIC "
                f"(EVIOCSCLOCKID: {error}); its touches could not be placed against the codes the "
                f"kiosk strobes, so it is not read") from error
        self._reading = True
        self._thread = threading.Thread(target=self._run, args=(fd,), name="touch-evdev",
                                        daemon=True)
        self._thread.start()

    def _run(self, fd: int) -> None:
        state = Decoder()
        decoded: list = []
        try:
            while True:
                data = self._read(fd, EVENT_SIZE * READ_EVENTS)
                if not data:
                    return
                if parse(data, decoded, state):
                    self.seen += len(decoded)
                    self._touch = decoded[-1]
                    decoded.clear()
        except Exception as error:            # the reader's end, said by `alive` and `error`
            self.error = error
        finally:
            self._touch = None
            self._reading = False
            self._close(fd)

    def join(self, timeout: float | None = None) -> None:
        """Wait for the reader to stop, at most `timeout` seconds (a test's)."""
        if self._thread is not None:
            self._thread.join(timeout)

    def latest(self) -> Touch | None:
        return self._touch

    def alive(self) -> bool:
        return self._reading


class OnPanel:
    """**Whether a pixel of the panel is inside a window**, by the drawer's own geometry: `windows`
    maps each window's name to its center `(x, y)` and radius, degrees, as the drawer places it;
    the pixel's center is taken through `D · tan` per axis to a direction (`viewport`'s map, read
    backward from the pixel itself), and is inside when its true visual angle from the window's
    center is at most the radius, as `gaze.Tracked.in_window` judges gaze. Never a mean
    pixels-per-degree (the PI, 2026-10-19). An unknown window holds nothing. **On the trial loop's
    path**: floats and `math` only. Direct view only: a kiosk's screen is seen whole."""

    def __init__(self, viewport, windows: Mapping[str, tuple[float, float, float]]) -> None:
        if viewport.eye != "both":
            raise ValueError(f"a touch panel is seen whole, in direct view; the {viewport.eye} "
                             f"eye's viewport is one half of a stereoscope's")
        self._windows = dict(windows)
        self._half_w = viewport.width_px / 2
        self._half_h = viewport.height_px / 2
        self._pitch_x, self._pitch_y = viewport.pitch_cm
        self._ahead_x, self._ahead_y = viewport.ahead_cm
        self._distance = viewport.distance_cm

    def __call__(self, window: str, x_px: int, y_px: int) -> bool:
        placed = self._windows.get(window)
        if placed is None:
            return False
        x_cm = (x_px + 0.5 - self._half_w) * self._pitch_x - self._ahead_x
        y_cm = (self._half_h - (y_px + 0.5)) * self._pitch_y - self._ahead_y
        x_deg = math.degrees(math.atan2(x_cm, self._distance))
        y_deg = math.degrees(math.atan2(y_cm, self._distance))
        return separation_deg(x_deg, y_deg, placed[0], placed[1]) <= placed[2]


#: **How wide a finger is on the panel, in mm: an engineering placeholder, not a measurement**
#: (the kiosk plan's Task 13b; the PI, 2026-12-07: "the size of the fixation dot should be larger
#: than the finger, so the animal can see it disappear"). A kiosk's console setting
#: (`kiosk.Settings.finger_mm`) starts here. Chosen wide, so a dot it passes is likely wider than
#: an adult macaque's fingertip; **the lab should measure its animals'** and set it.
FINGER_MM = 15.0


def width_mm(x_deg: float, y_deg: float, size_deg: float, distance_cm: float) -> float:
    """**How wide a disc of `size_deg` degrees of true visual angle drawn at `(x_deg, y_deg)` is on
    the panel, in mm, at its narrowest**: its reach either side of its center on each axis
    (`geometry.circle_extent_deg`), each end taken forward through `D · tan` to the panel
    (`viewport`'s map), the narrower of the two spans. Forward-calculated at the disc's own place,
    never through a mean pixels-per-degree (the PI, 2026-10-19). Between trials only."""
    from wl_xcon.geometry import circle_extent_deg

    half_x, half_y = circle_extent_deg(x_deg, y_deg, size_deg / 2.0)

    def span(center: float, half: float) -> float:
        low, high = math.radians(center - half), math.radians(center + half)
        return distance_cm * (math.tan(high) - math.tan(low)) * 10.0

    return min(span(x_deg, half_x), span(y_deg, half_y))


def response_touch(card, allocation) -> Callable[[], None]:
    """**A kiosk's strobe**: `card.emit` of the code `allocation` gives `RESPONSE_TOUCH`, looked up
    once, here, so a strobe on a trial's frame builds nothing. **Refuses while the allocation gives
    none** (`NotAllocated`), naming the ask (`codes.UNNUMBERED`): no number is invented for it."""
    from wl_xcon.codes import UNNUMBERED

    try:
        code = allocation.code_for("RESPONSE_TOUCH")
    except KeyError:
        raise NotAllocated(
            f"the allocation gives no code for RESPONSE_TOUCH, so a touch could not reach the "
            f"recording; its number is asked of wl-xtasks: {UNNUMBERED['RESPONSE_TOUCH']}"
        ) from None
    emit = card.emit

    def strobe() -> None:
        emit(code)

    return strobe


class World:
    """**Touch as a world** (the module docstring): `Touched(window)` from `panel` through
    `contains`, for a contact begun since its state began; `Touching(window)`, the trial loop's
    question for a touch hold; one `strobe()` per contact a guard decided on; everything else
    `inner`'s."""

    def __init__(self, panel: Panel, contains: Callable[[str, int, int], bool], inner, *,
                 strobe: Callable[[], None]) -> None:
        self.panel = panel
        self.contains = contains
        self.inner = inner
        self.strobe = strobe
        # Whether the next true `Touched` is a contact not yet decided on: set by the panel seen
        # up on a frame (`display`, which the loop calls every frame before its guards) and by a
        # trial's first frame, cleared by the strobe.
        self._undecided = True
        # **Whether a contact down now began since the state began** (the PI, 2026-12-07: a
        # resting finger "must lift and touch again"): cleared by a state beginning with the
        # panel down (`began`), set by the panel seen up on a frame (`display`). A world never
        # told of a state takes any contact as new.
        self._lifted = True
        #: **The touch the last strobe was for**, a reference to the panel's own, with its kernel
        #: stamp (`at`): what a record writes to place that touch on the recording's clock. `None`
        #: before any. Nothing writes it yet (XC-632).
        self.decided: Touch | None = None

    def in_window(self, window: str, frame: int, eye: str = "both") -> bool:
        return self.inner.in_window(window, frame, eye)

    def happened(self, guard: Guard, state: str, frame: int) -> bool:
        """**On the trial loop's path**: a reference read from the panel, the window's test, and
        at most one strobe. Builds nothing. `Touched` only for a contact begun since the state
        began (`_lifted`); `Touching` for any finger down inside, never strobed."""
        touching = isinstance(guard, Touching)
        if not touching and not isinstance(guard, Touched):
            return self.inner.happened(guard, state, frame)
        touch = self.panel.latest()
        if touch is None or not touch.down:
            return False
        if not self.contains(guard.window, touch.x_px, touch.y_px):
            return False
        if touching:
            return True
        if not self._lifted:
            return False
        if self._undecided:
            self._undecided = False
            self.decided = touch
            self.strobe()
        return True

    def began(self, state: str, frame: int) -> None:
        """A state began: a finger down now was down before it, so a `Touched` of it waits for a
        lift and a new touch; with the panel up, the next touch is new."""
        if frame == 1:
            self._undecided = True
        touch = self.panel.latest()
        self._lifted = touch is None or not touch.down
        self.inner.began(state, frame)

    def signal(self, frame: int) -> str:
        return self.inner.signal(frame)

    def display(self, visible, frame: int) -> None:
        """The inner world's display, then the panel looked at, so a lift on a frame no `Touched`
        guard is asked still ends the contact."""
        self.inner.display(visible, frame)
        touch = self.panel.latest()
        if touch is None or not touch.down:
            self._undecided = True
            self._lifted = True
