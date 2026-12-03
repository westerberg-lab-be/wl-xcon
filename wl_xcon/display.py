"""The rig service's side of the display process (build E; `docs/superpowers/specs/2026-11-20-build-e-display-design.md`).

**What crosses to `wlx-display`, and in what form** (this part: build E's Task 2). The display reads a
`Screen` in two parts (the design's §5.2, ADR-0013): its **layout**, which changes only at onsets,
offsets and declared updates, as one msgpack message in a layout slot (`layout_message`), and **each
frame's live numbers**, written into the region's frame block (`live_numbers`). The layout message
carries the session's **setup** too (`Setup`, `encode_setup`: the viewports, the calibration's
primaries and transfer tables, the patches), encoded once a run and copied into each layout (the
plan's Call 2), and a `change` flag that toggles the task patch (Call 3).

`display/scene/` (`wlx_scene::decode`) is the reader, and `tests/test_display_wire.py` holds the two
to one form through the test peer (`wlx-peer decode`). The layout's screen is `screen.to_wire`'s,
without the frame number and the frame period, which are the frame's; its blocks are the closed list
`screen.WIRE_KINDS`, read as `screen.from_wire` reads them.

**The client** (build E's Task 6): `Client`, what the trial loop paces each frame on, in three
kinds -- `Display`, the shared-memory client of the display process; `NoOp`, which shows every frame
on time and draws nothing, for every simulated session and test (the design's §5.1); and `Absent`,
which refuses (CLAUDE.md: a missing consumer raises). `Paced` is the `run.World` that paces a trial's
world on one: on a frame whose screen changed it resolves the screen once (`screen.Resolver`) and
publishes its layout, it writes each frame's number (and, on a change, its live numbers) into the
frame block, waits for the display's tick, then lets the world's own `display` run. **A frame whose
screen did not change builds nothing** (CLAUDE.md's hot-path rule; `tests/test_display_client.py`).
A display that fails raises `run.Fault`, which ends the trial as `Outcome.FAULT` (the plan's Call 5).

**Imports no transport**: msgpack is imported inside the functions that pack (`test_no_transport_leak`),
so the rig service, its simulators and every computer import this module without the console extra.
"""

from __future__ import annotations

import math
import sys
import time
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from wl_xcon import screen as _screen
from wl_xcon import shm
from wl_xcon import viewport as _viewport
from wl_xcon.geometry import Patch, check_patches
from wl_xcon.photometry import Calibration, to_xyz
from wl_xcon.run import Fault
from wl_xcon.shm import LIVE_FIELDS
from wl_xcon.viewport import Viewport

#: The layout message's own schema, beside `screen.SCHEMA` (the screen's) and `shm.SCHEMA` (the
#: region's). `wlx_scene::WIRE_SCHEMA` reads this one and refuses another.
WIRE_SCHEMA = 1

#: The `Screen` fields that are the frame's, not the layout's: the frame block carries the frame
#: number, and the frame period is the session's (`offscreen_input` carries both for one frame).
FRAME_FIELDS = ("frame", "frame_period")

#: Each of `shm.LIVE_FIELDS`, as the `Item` (or `ResolvedGrating`) field and index it is read from:
#: `(field, index)`, `index` `None` for a number, and `phase` from the item's fill.
LIVE_SOURCES = (
    ("at_left", 0), ("at_left", 1), ("at_right", 0), ("at_right", 1), ("orientation", None),
    ("opacity", None), ("phase", None),
)
assert len(LIVE_SOURCES) == len(LIVE_FIELDS)

_PER_ITEM = len(LIVE_FIELDS)
_NAN = math.nan


@dataclass(frozen=True, slots=True)
class Setup:
    """**What the display draws a session's screens for**, fixed for a run: the setup's viewports
    (`viewport.viewports`, side by side on the panel in their order, as `demoscreen.render` lays them),
    the panel's calibration (its primaries and each channel's transfer, as `exact.output_levels` reads
    them), the two light-sensor patches and the panel's pixels they are placed on. Patches that leave
    the panel or overlap are refused (`geometry.check_patches`)."""

    viewports: tuple[Viewport, ...]
    calibration: Calibration
    task_patch: Patch
    flip_patch: Patch
    pixels: tuple[int, int]

    def __post_init__(self) -> None:
        if not (isinstance(self.viewports, tuple) and self.viewports
                and all(isinstance(vp, Viewport) for vp in self.viewports)):
            raise ValueError(f"a setup's viewports are a tuple of one or more viewport.Viewport, not "
                             f"{self.viewports!r}")
        if not isinstance(self.calibration, Calibration):
            raise ValueError(f"a setup's calibration is a photometry.Calibration, not "
                             f"{self.calibration!r}")
        check_patches(self.task_patch, self.flip_patch, self.pixels)
        width = sum(vp.width_px for vp in self.viewports)
        if width > self.pixels[0] or any(vp.height_px > self.pixels[1] for vp in self.viewports):
            raise ValueError(f"the viewports, {width} px wide side by side, do not fit a panel of "
                             f"{self.pixels[0]} × {self.pixels[1]} px")


def drawn_pixels(rig, mode: Mode) -> tuple[int, int]:
    """**The pixels a session draws at**: the display's, as it reports them (the PI's decision of
    2026-11-24, "Draw at the display's"), or the rig file's (`geometry.Rig.pixels`) where it reports
    none (0: a test peer's region, `shm.PEER_MODE`)."""
    if mode.width_px > 0 and mode.height_px > 0:
        return (mode.width_px, mode.height_px)
    return tuple(rig.pixels)


def scaled_patch(patch: Patch, rig_pixels: tuple[int, int], pixels: tuple[int, int]) -> Patch:
    """**A light-sensor patch at `pixels`, keeping its size on the panel**: each side the rig file's
    (`patch`, on a panel of `rig_pixels`) scaled by the drawn pixels over the rig file's, rounded, at
    least one pixel, in the same corner, so a patch under a sensor's housing still covers what it
    covered there (the PI's "Draw at the display's", 2026-11-24). At the rig file's own pixels, the
    patch itself."""
    if tuple(pixels) == tuple(rig_pixels):
        return patch
    width = max(1, round(patch.width_px * pixels[0] / rig_pixels[0]))
    height = max(1, round(patch.height_px * pixels[1] / rig_pixels[1]))
    return Patch(patch.corner, width, height)


def setup_for(rig, geometry, calibration: Calibration, mode: Mode) -> Setup:
    """**The setup a session draws on a display in `mode`** (`taskd.Session.display_setup`, made by
    `service.Service._build`): **at the pixels the display reports** (`drawn_pixels`; the PI's
    decision of 2026-11-24, "Draw at the display's", on build E's whole-build review's I1), with the
    rig file's physical panel. Each viewport's pitch is the rig file's panel, in centimeters, over
    those pixels (`viewport.viewports(..., pixels=)`), and every size and position is forward-
    calculated in degrees at its location, so **a stimulus keeps its size in degrees** and takes as
    many pixels as the reported pitch gives it; **the light-sensor patches keep their size on the
    panel** (`scaled_patch`). The calibration is the panel's and is read per level, never per pixel,
    so it is the same at any resolution. At the rig file's pixels it is the setup the rig file
    alone gives."""
    pixels = drawn_pixels(rig, mode)
    return Setup(viewports=_viewport.viewports(rig, geometry, pixels=pixels), calibration=calibration,
                 task_patch=scaled_patch(rig.task_patch, rig.pixels, pixels),
                 flip_patch=scaled_patch(rig.flip_patch, rig.pixels, pixels), pixels=pixels)


def _floats(values) -> list[float]:
    return [float(v) for v in values]


def encode_setup(setup: Setup, setup_id: int) -> bytes:
    """`setup` as the display reads it, msgpack: its id (the display decodes a setup once per id),
    the panel's pixels, each viewport with its first column on the panel (`x0_px`), **the primaries as
    CIE XYZ** (red, green, blue: `photometry.to_xyz` of each, the columns `exact.output_levels` solves
    against), **each channel's `Transfer`, its levels and fractions as floats, unrounded**, and each
    patch's rectangle (`Patch.rect`)."""
    import msgpack

    if isinstance(setup_id, bool) or not isinstance(setup_id, int) or setup_id <= 0:
        raise ValueError(f"a setup's id is a positive whole number, not {setup_id!r}")
    viewports, x0 = [], 0
    for vp in setup.viewports:
        viewports.append({
            "eye": vp.eye, "width_px": int(vp.width_px), "height_px": int(vp.height_px), "x0_px": x0,
            "pitch_cm": _floats(vp.pitch_cm), "distance_cm": float(vp.distance_cm),
            "ahead_cm": _floats(vp.ahead_cm),
        })
        x0 += int(vp.width_px)
    cal = setup.calibration
    data = {
        "setup_id": setup_id,
        "pixels": [int(setup.pixels[0]), int(setup.pixels[1])],
        "viewports": viewports,
        "primaries": [_floats(to_xyz(p)) for p in (cal.red, cal.green, cal.blue)],
        "transfer": [{"levels": _floats(t.levels), "fractions": _floats(t.fractions)}
                     for t in cal.transfer],
        "task_patch": list(setup.task_patch.rect(setup.pixels)),
        "flip_patch": list(setup.flip_patch.rect(setup.pixels)),
    }
    return msgpack.packb(data, use_bin_type=True)


def layout_wire(screen: _screen.Screen) -> dict:
    """`screen.to_wire(screen)` without `FRAME_FIELDS`: the layout, as the message carries it."""
    wire = _screen.to_wire(screen)
    for name in FRAME_FIELDS:
        del wire[name]
    return wire


def layout_message(setup_bytes: bytes, screen: _screen.Screen, *, change: bool) -> bytes:
    """**One layout, as a layout slot holds it**: msgpack `{"schema": WIRE_SCHEMA, "setup": <the
    setup's bytes>, "screen": <the layout>, "change": <bool>}`, the layout `screen.to_wire`'s without
    the frame and the frame period (`layout_wire`). `change` says whether showing it is a change the
    task patch marks (an onset, an offset, a declared update), never a frame's live numbers."""
    return _message(setup_bytes, layout_wire(screen), change)


def _message(setup_bytes: bytes, wire: dict, change: bool) -> bytes:
    """`layout_message`, from the layout's wire form already made."""
    import msgpack

    if not isinstance(setup_bytes, bytes):
        raise ValueError(f"a layout carries its setup as encode_setup's bytes, not {setup_bytes!r}")
    if not isinstance(change, bool):
        raise ValueError(f"a layout's change is True or False, not {change!r}")
    return msgpack.packb({"schema": WIRE_SCHEMA, "setup": setup_bytes, "screen": wire,
                          "change": change}, use_bin_type=True)


def live_numbers(screen: _screen.Screen, into: memoryview) -> None:
    """**Each item's live numbers into `into`**, item after item in the screen's order, each in
    `shm.LIVE_FIELDS`' order (`LIVE_SOURCES`): each eye's direction, the orientation, the opacity and a
    grating's phase, **`phase` NaN where the fill is no grating**. `into` is a memoryview of f64
    (`Region.live()`), at least `len(LIVE_FIELDS)` per item; what follows the last item is left as it
    is. Nothing is made: the numbers are the items' own."""
    items = screen.items
    if into.format != "d":
        raise ValueError(f"live numbers go into a memoryview of f64 ('d'), not of {into.format!r}")
    if len(into) < _PER_ITEM * len(items):
        raise ValueError(f"{len(items)} items need {_PER_ITEM * len(items)} live numbers, and the "
                         f"block holds {len(into)}")
    grating = _screen.ResolvedGrating
    k = 0
    for item in items:
        left, right, fill = item.at_left, item.at_right, item.fill
        into[k] = left[0]
        into[k + 1] = left[1]
        into[k + 2] = right[0]
        into[k + 3] = right[1]
        into[k + 4] = item.orientation
        into[k + 5] = item.opacity
        into[k + 6] = fill.phase if type(fill) is grating else _NAN
        k += _PER_ITEM


def offscreen_input(setup: Setup, screen: _screen.Screen, frame: int, frame_period: float) -> bytes:
    """**What `wlx-display offscreen --input` reads** (build E's Task 3): one layout message and one
    frame block, msgpack `{"schema": WIRE_SCHEMA, "layout": <layout_message(...)>, "frame": <int>,
    "frame_period": <float>, "live": <f64 little-endian, the items' live numbers>}`. The setup is
    encoded with id 1 and the layout is not a change: one frame drawn alone has nothing before it."""
    import msgpack
    from array import array

    if isinstance(frame, bool) or not isinstance(frame, int) or frame < 0:
        raise ValueError(f"a frame number is a whole number, 0 or above, not {frame!r}")
    if not (isinstance(frame_period, float) and math.isfinite(frame_period) and frame_period > 0):
        raise ValueError(f"a frame period is a positive number of seconds, not {frame_period!r}")
    layout = layout_message(encode_setup(setup, 1), screen, change=False)
    live = array("d", bytes(8 * _PER_ITEM * len(screen.items)))
    live_numbers(screen, memoryview(live))
    if sys.byteorder != "little":
        live.byteswap()
    return msgpack.packb({"schema": WIRE_SCHEMA, "layout": layout, "frame": frame,
                          "frame_period": frame_period, "live": live.tobytes()}, use_bin_type=True)


# --- The client (build E's Task 6) --------------------------------------------------------------

#: **How long the display may post no tick before the trial faults**, in seconds (`Display.wait`):
#: a quarter second, 30 refreshes at 120 Hz, 60 at 240 Hz, 125 at 500 Hz. The span the display
#: itself waits on a streaming rig service before it shows the background alone (`QUIET_S` in
#: `display/wlx-display/src/refresh.rs`; DISP-34), so the two give up on each other alike; and a
#: stall that long has already left tens of refreshes unshown, so the trial's timing is broken
#: whether or not the display recovers. The builder's engineering default (build E's Task 6;
#: DISP-35), chosen, not measured; a candidate rig setting, as `QUIET_S` is, that nothing yet asks to
#: change.
STALL_S = 0.25

#: **What a region says of a part of its mode no display reported**: a test peer's region
#: (`shm.PEER_MODE`, `wlx_shm::Mode::unreported`), never a guess. Every region carries its mode
#: since `shm.SCHEMA` 2 (build E's Task 7): the headless loop writes what it knows of itself, and
#: `direct` and `window` write the output's (Task 8). `Display.mode()` reads it.
UNREPORTED = "unreported"

#: What `NoOp` says of the parts of a mode no display has: it draws nothing.
NO_DISPLAY = "no display"

#: **How many ticks past the first a frame waits for the display to take it** (`Display.wait`): a
#: frame written after its refresh's deadline is taken at the next one, so the wait goes on to that
#: tick, never letting the next frame overwrite one the display has not read (the design's §2 item
#: 6: "never skips a frame number"). Bounded, so a display that never takes it costs a frame at most
#: this many refreshes before the trial goes on (and stalls past `STALL_S`, which faults); **a frame
#: still not taken then is counted** (`Display.missed`; telemetry's `missed_last_trial` and
#: `missed_session`, build E's whole-build review, I1), never let go unsaid.
CATCH_UP = 3

#: `TooLarge`, from `show`: a layout larger than its slot, or with more items than the frame block
#: holds (the plan's Review Focus 5). `shm.publish_layout`'s refusal, under the client's name.
TooLarge = shm.TooLarge


class Unwired(RuntimeError):
    """A display the session has none of (`Absent`): every use refuses, with its sentence."""


class Refused(Fault):
    """**The display, alive, refused to draw the trial's layout** and showed black in its place (the
    report's `shm.REFUSED`; build E's whole-build review, I1): a layout for another panel than the one
    it draws, a kind or field its build does not read, more viewports than it draws. A `run.Fault`,
    so the trial ends `FAULT` with the sentence on the changes feed, as `TooLarge` ends one; and, as
    for `TooLarge`, **not the display failing** (`Paced.failed` stays false): the session is not
    paused, since the display is there and refreshing."""


def _whole(value, low: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= low


@dataclass(frozen=True, slots=True)
class Mode:
    """**The output's mode, as the display reports it** (the design's §5.6): its pixels, its refresh
    in millihertz, the surface format in use and its bits, whether it is dithered (DISP-33), whether
    variable refresh is on (`None`: not known), the panel's identity where it says one, whether
    present timing is available (`VK_EXT_present_timing`), whether it is the development window
    (§11.4: not timing-valid), the card's output table (`"identity"`, `"unchecked"`), and the GPU and
    driver it runs on. **`frame_period` is the reported refresh's**, never a constant (§9.1)."""

    width_px: int
    height_px: int
    refresh_mhz: int
    format: str
    bits: int
    dithered: bool
    variable_refresh: bool | None
    panel: str | None
    present_timing: bool
    development: bool
    output_table: str
    gpu: str
    driver: str

    def __post_init__(self) -> None:
        for name in ("width_px", "height_px", "bits"):
            if not _whole(getattr(self, name), 0):
                raise ValueError(f"a mode's {name} is a whole number, 0 or above (0: not reported), "
                                 f"not {getattr(self, name)!r}")
        if not _whole(self.refresh_mhz, 1):
            raise ValueError(f"a mode's refresh is a whole number of millihertz above 0, not "
                             f"{self.refresh_mhz!r}")
        for name in ("format", "output_table", "gpu", "driver"):
            if not (isinstance(getattr(self, name), str) and getattr(self, name)):
                raise ValueError(f"a mode's {name} is a word, not {getattr(self, name)!r}")
        for name in ("dithered", "present_timing", "development"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"a mode's {name} is True or False, not {getattr(self, name)!r}")
        if self.variable_refresh is not None and not isinstance(self.variable_refresh, bool):
            raise ValueError(f"a mode's variable_refresh is True, False or None, not "
                             f"{self.variable_refresh!r}")
        if self.panel is not None and not isinstance(self.panel, str):
            raise ValueError(f"a mode's panel is a word or None, not {self.panel!r}")

    @property
    def frame_period(self) -> float:
        """Seconds a refresh: `1000 / refresh_mhz`."""
        return 1000 / self.refresh_mhz


class Client(Protocol):
    """**What the trial loop paces each frame on** (`Paced`): the display process (`Display`), the
    no-op display (`NoOp`), or none (`Absent`).

    `mode()` is the output's (`Mode`). `wants_screens` says whether it draws, so whether a changed
    screen is resolved for it at all. `begin(setup)` once a run. `show(screen, change=...)` publishes
    a screen's layout and returns its generation; `frame(frame, generation, screen)` writes a frame,
    its live numbers only when `screen` is given (a change, or a live value); `wait()` returns the
    next tick, and **raises `run.Fault`** when the display stalls past `STALL_S` or its region is
    gone, and **raises `Refused`** (a `run.Fault`) when the display reports it drew the frame's layout
    black, refused. `idle()` says the rig service is between trials. `reports(into)` reads the
    refreshes' reports since the last call into a `shm.ReportBuffer` (between trials, never in a
    frame), returning how many. `alive()`, whether the display is there and refreshing. `close()`.

    Two counts, read at a boundary, never in a frame, each since the client was made: `missed`, the
    frames the display had not taken `CATCH_UP` ticks past the first (`wait` gave up on them and the
    trial went on), and `restarts`, how often a boundary found the display restarted and attached its
    new region (build E's whole-build review, I1 and M3)."""

    wants_screens: bool
    missed: int
    restarts: int

    def mode(self) -> Mode: ...

    def begin(self, setup: Setup) -> None: ...

    def show(self, screen: _screen.Screen, *, change: bool) -> int: ...

    def frame(self, frame: int, generation: int, screen: _screen.Screen | None) -> None: ...

    def wait(self) -> int: ...

    def idle(self) -> None: ...

    def reports(self, into: shm.ReportBuffer) -> int: ...

    def alive(self) -> bool: ...

    def close(self) -> None: ...


class Absent:
    """**No display**: every use refuses with `Unwired(why)` (CLAUDE.md: a safety component's absence
    fails, never quietly does nothing). What `wlx taskd --display process` gets off Linux (build E's
    Task 7): "the display process runs on Linux only"."""

    def __init__(self, why: str) -> None:
        if not (isinstance(why, str) and why.strip()):
            raise ValueError("an absent display says why it is absent")
        self.why = why

    def _refuse(self, what: str):
        raise Unwired(f"{what}: {self.why}")

    @property
    def wants_screens(self) -> bool:
        self._refuse("no display to draw for")

    @property
    def missed(self) -> int:
        self._refuse("no display to have missed a frame")

    @property
    def restarts(self) -> int:
        self._refuse("no display to have restarted")

    def mode(self) -> Mode:
        self._refuse("no display mode")

    def begin(self, setup: Setup) -> None:
        self._refuse("no display to begin a run on")

    def show(self, screen, *, change: bool) -> int:
        self._refuse("no display to show a screen on")

    def frame(self, frame: int, generation: int, screen) -> None:
        self._refuse("no display to write a frame to")

    def wait(self) -> int:
        self._refuse("no display to wait on")

    def idle(self) -> None:
        self._refuse("no display to idle")

    def reports(self, into: shm.ReportBuffer) -> int:
        self._refuse("no display to read reports from")

    def alive(self) -> bool:
        self._refuse("no display to be alive")

    def close(self) -> None:
        self._refuse("no display to close")


#: `NoOp.wait`'s fault, made once.
_NOOP_FAILED = "the no-op display was told to fail (NoOp.fail), as a display that stalls does"
#: `NoOp.wait`'s refusal, made once.
_NOOP_REFUSED = ("the trial's screen was not shown: the no-op display was told to refuse it "
                 "(NoOp.refuse), as a display that draws a layout it cannot read black does")


class NoOp:
    """**The no-op display** (the design's §5.1; spec §3.4): every frame shown on time at the next
    refresh, nothing drawn and nothing resolved (`wants_screens` false: the plan's Call 9), so every
    simulated session and test runs unchanged. `wait` returns the next refresh at once. It keeps the
    reports a display would, refresh by refresh (frame shown, generation, the flip patch, one refresh
    `IDLE` as each trial ends, `NO_TIMING`), in a ring of `shm.ring_len_for` refreshes made at its start, written
    in place each frame, so `reports` and the telemetry it feeds read as a display's.

    For the tests: `late_at(*refreshes)` makes each of those refreshes late (the previous frame
    shown again, `LATE`, and the frame shown the refresh after); `fail()` makes `wait` raise
    `run.Fault` and `alive` false, as a display that stalls; `recover()` undoes it (build E's Task 9's
    fault tests); `refuse()` makes `wait` raise `Refused`, `alive` still true, as a display that
    refuses a layout (the whole-build review's I1). It misses no frame and never restarts
    (`missed`, `restarts` 0). `NoOp.at_period(frame_period)`: one at a session's frame period; `NoOp.at(rig)`:
    one in the mode the rig file says its panel runs in (build E's Task 7), what `wlx taskd --display
    noop` and `wlx run` pace their sessions on."""

    wants_screens = False
    missed = 0
    restarts = 0

    def __init__(self, mode: Mode) -> None:
        if not isinstance(mode, Mode):
            raise ValueError(f"a no-op display runs at a display.Mode, not {mode!r}")
        self._mode = mode
        ring = shm.ring_len_for(mode.refresh_mhz)
        self._ring = ring
        self._refresh = np.zeros(ring, dtype=np.int64)
        self._tick_of = np.zeros(ring, dtype=np.int64)
        self._frame_of = np.zeros(ring, dtype=np.int64)
        self._generation_of = np.zeros(ring, dtype=np.int64)
        self._flags = np.zeros(ring, dtype=np.int64)
        self._written = 0
        self._since = 0
        self._tick = 0
        self._frame = 0
        self._generation = 0
        self._shown_frame = 0
        self._shown_generation = 0
        self._streaming = False
        self._failed = False
        self._refusing = False
        self._late: frozenset = frozenset()

    @classmethod
    def at_period(cls, frame_period: float) -> NoOp:
        """A no-op display refreshing every `frame_period` seconds (its mode's refresh, to the
        millihertz); nothing else of its mode is any display's."""
        if not (isinstance(frame_period, (int, float)) and not isinstance(frame_period, bool)
                and math.isfinite(frame_period) and frame_period > 0):
            raise ValueError(f"a frame period is a positive number of seconds, not {frame_period!r}")
        return cls(Mode(width_px=0, height_px=0, refresh_mhz=round(1000 / frame_period),
                        format=NO_DISPLAY, bits=0, dithered=False, variable_refresh=None,
                        panel=None, present_timing=False, development=False,
                        output_table=NO_DISPLAY, gpu=NO_DISPLAY, driver=NO_DISPLAY))

    @classmethod
    def at(cls, rig) -> NoOp:
        """**A no-op display in the mode the rig file says** (`geometry.Rig`; build E's Task 7): its
        panel's pixels, its refresh (`Rig.refresh_hz`, to the millihertz), bit depth, variable
        refresh and identity, so a session on it runs at the rig's rate and `warnlist.of_display`
        finds nothing it disagrees with. The rest is no display's (`NO_DISPLAY`): it draws nothing,
        presents nothing and has no output table."""
        hz = rig.refresh_hz
        return cls(Mode(width_px=rig.pixels[0], height_px=rig.pixels[1],
                        refresh_mhz=round(hz * 1000), format=NO_DISPLAY, bits=rig.bit_depth,
                        dithered=False, variable_refresh=rig.variable_refresh,
                        panel=rig.panel_identity, present_timing=False, development=False,
                        output_table=NO_DISPLAY, gpu=NO_DISPLAY, driver=NO_DISPLAY))

    def late_at(self, *refreshes: int) -> NoOp:
        """Each of `refreshes` late from now on (the tests' script); this display."""
        if not all(_whole(r, 1) for r in refreshes):
            raise ValueError(f"a late refresh is a refresh count, 1 or above, not {refreshes!r}")
        self._late = frozenset(refreshes)
        return self

    def fail(self) -> None:
        """From now on `wait` raises `run.Fault` and `alive` is false, as a stalled display's."""
        self._failed = True

    def refuse(self) -> None:
        """From now on `wait` raises `Refused` and `alive` stays true, as a display that draws a
        layout it cannot read black, refreshing as it does."""
        self._refusing = True

    def recover(self, mode: Mode | None = None) -> None:
        """Undoes `fail`; with `mode`, back in that mode instead (a display restarted on an output
        in another mode, as a real one comes back as a new region with its own mode section). The
        reports' ring stays the one made at the start: a session never paces trials on a display
        back in another mode (build E's Task 9)."""
        if mode is not None:
            if not isinstance(mode, Mode):
                raise ValueError(f"a no-op display comes back in a display.Mode, not {mode!r}")
            self._mode = mode
        self._failed = False

    def mode(self) -> Mode:
        return self._mode

    def begin(self, setup: Setup) -> None:
        if not isinstance(setup, Setup):
            raise ValueError(f"a display begins a run with a display.Setup, not {setup!r}")

    def show(self, screen, *, change: bool) -> int:
        self._generation += 1
        return self._generation

    def frame(self, frame: int, generation: int, screen) -> None:
        self._frame = frame
        self._generation = generation
        self._streaming = True

    def _push(self, refresh: int, frame: int, generation: int, flags: int) -> None:
        k = self._written % self._ring
        self._refresh[k] = refresh
        self._tick_of[k] = refresh - 1
        self._frame_of[k] = frame
        self._generation_of[k] = generation
        if refresh % 2 == 0:
            flags |= shm.FLIP
        if not self._streaming:
            flags |= shm.IDLE
        self._flags[k] = flags | shm.NO_TIMING
        self._written += 1

    def wait(self) -> int:
        if self._failed:
            raise Fault(_NOOP_FAILED)
        if self._refusing:
            raise Refused(_NOOP_REFUSED)
        tick = self._tick + 1
        if tick in self._late:
            self._push(tick, self._shown_frame, self._shown_generation, shm.LATE)
            tick += 1
        self._push(tick, self._frame, self._generation, 0)
        self._shown_frame = self._frame
        self._shown_generation = self._generation
        self._tick = tick
        return tick

    def idle(self) -> None:
        """Between trials: the rig service is not streaming, and the display refreshes once more,
        showing the layout as it stands, `IDLE` (a display goes on refreshing between trials; this
        one reports one refresh of it)."""
        self._streaming = False
        tick = self._tick + 1
        self._push(tick, self._frame, self._generation, 0)
        self._shown_frame = self._frame
        self._shown_generation = self._generation
        self._tick = tick

    def reports(self, into: shm.ReportBuffer) -> int:
        """The reports since the last call, oldest first, as many as `into` holds; one the ring
        wrote over before this read is counted in `into.lost`, never read as an old one."""
        written, since, ring = self._written, self._since, self._ring
        lost = 0
        if written - since > ring:
            lost = written - ring - since
            since = written - ring
        stop = min(written, since + into.capacity)
        rows = stop - since
        at = np.arange(since, stop) % ring
        for column, mine in ((into.refresh, self._refresh), (into.tick, self._tick_of),
                             (into.frame, self._frame_of), (into.generation, self._generation_of),
                             (into.flags, self._flags)):
            column[:rows] = mine[at]
        into.first_pixel_ns[:rows] = 0
        into.gpu_ns[:rows] = 0
        into.count, into.lost = rows, lost
        self._since = stop
        return rows

    def alive(self) -> bool:
        return not self._failed

    def close(self) -> None:
        pass


class Display:
    """**The display process's client** (the design's §5.8; ADR-0013): the rig service's side of
    `wlx-display`'s region at `path`, through `shm.Region`.

    **It attaches lazily**, at the first `mode()` or `begin()`, and **at every boundary asks whether
    the display restarted** (`idle`, `reports`, `alive`, and `show` after a stall): the region at the
    path with another instance than the one it maps (`shm.instance_at`) is a restarted display, so it
    maps the new one, publishes the run's setup and the current layout there again (each layout
    message carries the setup) and writes the frame block once, idle, before any frame of a trial,
    and never writes into the old mapping again (the plan's Review Focus 1); its tick, its report
    cursor and its generations start afresh, so no old report is read as a new one. A trial's frames
    (`frame`, `wait`) ask the path nothing: a display that restarts mid-trial stalls the old region,
    and the trial faults (`STALL_S`).

    `show` publishes a layout only when it differs from the one up (a frame that resolves the same
    layout costs the display nothing), and refuses one too large for its slot, or with more items
    than the frame block holds, with `TooLarge` and both sizes (Review Focus 5). **A run's first
    layout, the background alone, is not a change** (the plan's Call 3). `wait` waits for the next
    tick, and **for the display to take the frame written**: the newest report naming another frame
    than the one written says the write missed its refresh's deadline (that refresh repeated the one
    before, `LATE`), so it waits to the next tick, up to `CATCH_UP`, rather than let the next frame
    overwrite one not yet read (the design's §2 item 6, "never skips a frame number"), and counts one
    still not taken then (`missed`). **A newest report saying the display drew the layout written
    black, refused** (`shm.REFUSED`, that generation), raises `Refused` (build E's whole-build
    review, I1). A display that posts no tick for `STALL_S` raises `run.Fault`. Nothing a frame does
    builds anything.

    **A display that restarted between trials is counted** (`restarts`, the whole-build review's
    M3): a boundary that finds another region at the path counts it, and the reports the old region
    held that were never read are counted lost by the next `reports` (`into.lost`), never dropped
    unsaid."""

    wants_screens = True

    def __init__(self, path: str = shm.PATH) -> None:
        self.path = path
        self._region: shm.Region | None = None
        self._setup_id = 0
        self._setup_bytes: bytes | None = None
        #: The layout up, as its message and its wire form, and its generation in this region.
        self._message: bytes | None = None
        self._wire: dict | None = None
        self._generation = 0
        #: The last frame written and the last tick seen, in this region.
        self._frame = 0
        self._tick = 0
        self._since = 0
        #: A trial stalled on this region: the next boundary asks whether it is still the display's.
        self._suspect = False
        #: Frames `wait` gave up on, not taken `CATCH_UP` ticks past the first; restarts found at a
        #: boundary; an attached region let go whose successor is not yet attached; and the reports
        #: the regions let go held unread, for the next `reports` to count lost.
        self.missed = 0
        self.restarts = 0
        self._replaced = False
        self._lost_unread = 0
        self._stalled = (f"the display process posted no refresh for {STALL_S} s "
                         f"(display.STALL_S): it stalled, or died, or restarted (its region {path})")
        self._unattached = (f"the display process is not attached (its region {path}): it was not "
                            f"running when the run began, or its region went")

    # ---- attaching -----------------------------------------------------------------------------

    def _attached(self) -> shm.Region:
        """The region, attached if it is not yet; `shm.RegionRefused` (or `Unsupported`) where
        there is none to attach."""
        region = self._recheck()
        if region is None:
            # Attached once more, to raise the refusal's own sentence.
            region = self._attach()
        return region

    def _attach(self) -> shm.Region:
        region = shm.Region.attach(self.path)
        self._region = region
        if self._replaced:
            # A restarted display (M3): said at the boundary, by the session that reads `restarts`.
            self._replaced = False
            self.restarts += 1
        self._tick = 0
        self._since = region.reports_written()
        self._suspect = False
        self._generation = region.generation
        if self._message is not None:
            # A restarted display, or one attached again: the run's setup and the layout up,
            # published before any frame, and the frame block written once, idle, so it shows.
            self._generation = region.publish_layout(self._message)
            region.write_frame(self._frame, self._generation, False)
        return region

    def _recheck(self) -> shm.Region | None:
        """**At a boundary**: the region this client maps, if the display at the path is still it;
        else the new one, attached and given the layout again; `None` where none can be attached."""
        region = self._region
        if region is not None:
            if shm.instance_at(self.path) == region.instance:
                if self._suspect and self._beating(region):
                    self._suspect = False
                return region
            # Gone or replaced: never written into again. What it reported and was never read is
            # counted lost (M3), and the region attached next is a restarted display's.
            self._lost_unread += max(0, region.reports_written() - self._since)
            self._replaced = True
            region.close()
            self._region = None
        try:
            return self._attach()
        except (shm.RegionRefused, shm.Unsupported):
            return None

    @staticmethod
    def _beating(region: shm.Region) -> bool:
        beat = region.heartbeat_ns()
        return beat > 0 and time.monotonic_ns() - beat < STALL_S * 1e9

    # ---- the client ----------------------------------------------------------------------------

    def mode(self) -> Mode:
        """**The mode as the region says it** (build E's Task 7): its mode section, which the
        display wrote before the region could be mapped, and its refresh, the header's
        (`shm.Region.mode`). Asked between runs, never in a frame; attaching when it must, so a
        display not running refuses with `shm.RegionRefused`'s sentence."""
        return Mode(**self._attached().mode())

    def begin(self, setup: Setup) -> None:
        """A run begins on `setup`: attached, its setup encoded under a new id; nothing shown yet."""
        if not isinstance(setup, Setup):
            raise ValueError(f"a display begins a run with a display.Setup, not {setup!r}")
        self._attached()
        self._setup_id += 1
        self._setup_bytes = encode_setup(setup, self._setup_id)
        self._message = None
        self._wire = None

    def show(self, screen: _screen.Screen, *, change: bool) -> int:
        if self._setup_bytes is None:
            raise RuntimeError("a screen is shown on a display only after begin(setup): the layout "
                               "message carries the run's setup")
        region = self._region
        if region is None or self._suspect:
            region = self._recheck()
            if region is None:
                raise Fault(self._unattached)
        wire = layout_wire(screen)
        if wire == self._wire:
            return self._generation
        held = region.layout.max_items
        if len(screen.items) > held:
            raise TooLarge(f"the screen has {len(screen.items)} items and the display's frame block "
                           f"holds {held}: it is refused whole, never cut")
        if self._message is None and not screen.items:
            # The plan's Call 3: a run's first layout, the background alone, is not a change.
            change = False
        message = _message(self._setup_bytes, wire, change)
        generation = region.publish_layout(message)
        self._message, self._wire, self._generation = message, wire, generation
        return generation

    def frame(self, frame: int, generation: int, screen: _screen.Screen | None) -> None:
        region = self._region
        if region is None:
            raise Fault(self._unattached)
        if screen is not None:
            live_numbers(screen, region.live())
        region.write_frame(frame, generation, True)
        self._frame = frame

    def wait(self) -> int:
        region = self._region
        if region is None:
            raise Fault(self._unattached)
        tick = region.wait_tick(self._tick, STALL_S)
        if tick < 0:
            self._suspect = True
            raise Fault(self._stalled)
        frame = self._frame
        more = 0
        while True:
            seen = region.newest_report_frame()
            # No report yet (a peer that pushes none), or the frame taken.
            if seen < 0 or seen == frame:
                break
            if region.newest_refused(self._generation):
                raise Refused(self._refused_sentence())
            if more == CATCH_UP:
                # Not taken: the trial goes on without it, and the boundary counts it.
                self.missed += 1
                break
            later = region.wait_tick(tick, STALL_S)
            if later < 0:
                self._suspect = True
                raise Fault(self._stalled)
            tick = later
            more += 1
        self._tick = tick
        return tick

    def _refused_sentence(self) -> str:
        """`Refused`'s sentence, built only as it is raised (the trial is over)."""
        return (f"the trial's screen was not shown: the display process refused to draw its layout "
                f"(generation {self._generation}) and showed black in its place -- a layout for "
                f"another panel than the one it draws, or a kind or field its build does not read; "
                f"its own sentence is on the display process's stderr (its region {self.path})")

    def idle(self) -> None:
        region = self._recheck()
        if region is not None:
            region.write_frame(self._frame, self._generation, False)

    def reports(self, into: shm.ReportBuffer) -> int:
        region = self._recheck()
        if region is None:
            into.count = into.lost = 0
            return 0
        self._since = region.read_reports(self._since, into)
        if self._lost_unread:
            # What a region let go at a restart held unread (M3): lost, said with this read's own.
            into.lost += self._lost_unread
            self._lost_unread = 0
        return into.count

    def alive(self) -> bool:
        region = self._recheck()
        return region is not None and self._beating(region)

    def close(self) -> None:
        if self._region is not None:
            self._region.close()
            self._region = None


class Paced:
    """**A trial's world, paced on a display** (build E's Task 6): a `run.World` that wraps `world`.

    Each frame (`display`): whether what the loop shows changed -- another count of stimuli, or
    another stimulus under a name (an `Update` makes a new one), walked by index as demo mode's
    `pointer.Pointing` walks it -- and **only on a frame it changed**, each stimulus's first frame
    kept (`onsets`, as demo mode keeps them), the screen resolved once (`resolver.resolve`, only for a
    client that `wants_screens`: the plan's Call 9) and its layout published (`client.show`, a
    change). The trial's first frame is always one. Then the frame written (its live numbers only on
    a change), the tick waited for, and `world.display`. **A frame with no change builds nothing.**

    A display that fails -- a stall, a region gone, a layout too large for its slot -- raises
    `run.Fault`, which ends the trial as `Outcome.FAULT` (`run._Loop.frame`); `fault` keeps its
    sentence for the session's changes feed (the plan's Review Focus 5). `ended()`, at the trial's
    boundary: the between-trials layout published (`screen.Resolver.between`: nothing on it, and the
    trial's background unless its task sets `Trial.between`, a console setting: DISP-35, the PI's
    "A setting per task" of 2026-11-21) and the client told the rig service is idle, then the
    world's own `ended`, if it has one. Every other `World` method is the world's.

    **`failed` says whether the display itself failed in the trial** -- a stall, a region gone, never
    a screen refused as too large (`TooLarge`, Review Focus 5) or a layout the display refused to draw
    (`Refused`, the whole-build review's I1): in both the display is alive. It is what pauses the
    session at the trial's boundary (`taskd.Session`, build E's Task 9), as a display found dead there
    does."""

    def __init__(self, world, client: Client, resolver: _screen.Resolver, *,
                 values: dict | None = None) -> None:
        self.world = world
        self.client = client
        self.resolver = resolver
        self.values = {} if values is None else values
        self.wants = client.wants_screens
        #: The sentence of the fault that ended the trial, or `None`.
        self.fault: str | None = None
        #: Whether the display itself failed in the trial (a stall, a region gone); never for a
        #: screen refused as too large, which the display, alive, refused.
        self.failed = False
        self._refused = False
        #: Each stimulus shown's first frame, by name (`screen.resolve`'s `onsets`).
        self.onsets: dict = {}
        self._names: list = []
        self._stimuli: list = []
        self._first = True
        self._generation = 0
        self._frame = 0

    def display(self, visible, frame: int) -> None:
        client = self.client
        try:
            screen = self._change(visible, frame) if self._first or self._changed(visible) else None
            client.frame(frame, self._generation, screen)
            self._frame = frame
            client.wait()
        except Fault as fault:
            if isinstance(fault, Refused):
                self._refused = True
            self.fault = str(fault)
            self.failed = not self._refused
            raise
        self.world.display(visible, frame)

    def _change(self, visible, frame: int):
        """**A frame whose screen changed** (the one kind of frame that builds): what is shown
        kept, the screen resolved and its layout published; the screen, or `None` for a client that
        draws nothing."""
        self._first = False
        self._shown_now(visible, frame)
        if not self.wants:
            self._generation += 1
            return None
        screen = self.resolver.resolve(visible, self.values, frame, self.onsets)
        try:
            self._generation = self.client.show(screen, change=True)
        except TooLarge as refused:
            self._refused = True
            raise Fault(f"the trial's screen was not shown: {refused}") from None
        return screen

    def _changed(self, visible) -> bool:
        names = self._names
        count = len(names)
        if len(visible) != count:
            return True
        stimuli = self._stimuli
        index = 0
        while index < count:
            if visible.get(names[index]) is not stimuli[index]:
                return True
            index += 1
        return False

    def _shown_now(self, visible, frame: int) -> None:
        was = self.onsets
        self.onsets = {name: was.get(name, frame) for name in visible}
        self._names = list(visible)
        self._stimuli = list(visible.values())

    def ended(self) -> None:
        """The trial's boundary: the between-trials layout, the client idle, the world's `ended`.
        A display that fails here is said in `fault` (if nothing failed before), never raised: the
        session's boundary goes on, and its next run or trial meets the display as it is."""
        client = self.client
        try:
            if self.wants:
                between = self.resolver.between(self.values, self._frame)
                client.show(between, change=True)
            client.idle()
        except (Fault, TooLarge) as failed:
            if self.fault is None:
                self.fault = f"the between-trials screen was not shown: {failed}"
        ended = getattr(self.world, "ended", None)
        if ended is not None:
            ended()

    def in_window(self, window: str, frame: int, eye: str = "both") -> bool:
        return self.world.in_window(window, frame, eye)

    def happened(self, guard, state: str, frame: int) -> bool:
        return self.world.happened(guard, state, frame)

    def began(self, state: str, frame: int) -> None:
        self.world.began(state, frame)

    def signal(self, frame: int) -> str:
        return self.world.signal(frame)

    def __getattr__(self, name: str):
        # Anything else a session or a test asks of the world (`Tracked`'s detector, a demo's
        # source) is the world's. Never on a frame's path: every `World` method is above.
        try:
            world = self.__dict__["world"]
        except KeyError:
            raise AttributeError(name) from None
        return getattr(world, name)


__all__ = [
    "CATCH_UP", "FRAME_FIELDS", "LIVE_SOURCES", "NO_DISPLAY", "STALL_S", "UNREPORTED", "WIRE_SCHEMA",
    "Absent", "Client", "Display", "Mode", "NoOp", "Paced", "Refused", "Setup", "TooLarge", "Unwired",
    "drawn_pixels", "encode_setup", "layout_message", "layout_wire", "live_numbers", "offscreen_input",
    "scaled_patch", "setup_for",
]
