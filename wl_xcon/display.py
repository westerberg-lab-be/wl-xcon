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

**Imports no transport**: msgpack is imported inside the functions that pack (`test_no_transport_leak`),
so the rig service, its simulators and every computer import this module without the console extra.
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass

from wl_xcon import screen as _screen
from wl_xcon.geometry import Patch, check_patches
from wl_xcon.photometry import Calibration, to_xyz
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
    import msgpack

    if not isinstance(setup_bytes, bytes):
        raise ValueError(f"a layout carries its setup as encode_setup's bytes, not {setup_bytes!r}")
    if not isinstance(change, bool):
        raise ValueError(f"a layout's change is True or False, not {change!r}")
    return msgpack.packb({"schema": WIRE_SCHEMA, "setup": setup_bytes, "screen": layout_wire(screen),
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


__all__ = [
    "FRAME_FIELDS", "LIVE_SOURCES", "Setup", "WIRE_SCHEMA", "encode_setup", "layout_message",
    "layout_wire", "live_numbers", "offscreen_input",
]
