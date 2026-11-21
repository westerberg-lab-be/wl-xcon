"""The GPU's codes against `exact`'s (build E's Task 3): the helpers `tests/test_display_match.py` holds
the display's drawer to the exact definition with.

- `gpu_codes` runs `wlx-display offscreen` on `display.offscreen_input(...)` and reads back the codes it
  wrote; the whole panel is drawn once per input and refresh, and kept for every region asked of it.
- `exact_codes` is the definition: `exact.codes(exact.output_levels(exact.draw(screen, vp,
  region=...), calibration))`, for one viewport's region.
- `assert_within_one_level` raises unless every channel of every pixel is within one code, naming the
  worst pixel, its channel and both codes.
- **The dithered path** (`--format b8g8r8a8-dithered`, an output with no 10-bit format): `exact_dithered`
  is the definition's values before they are cut to 8-bit codes (`exact.dither_values`), and
  `assert_dither_matches` holds the GPU's codes to them as tightly as the 10-bit path is held: within
  one code everywhere, and **the reference's code exactly** wherever its value is more than one 10-bit
  level (`NEAR`) from a code's boundary. A drawer within one 10-bit level of the definition's light can
  land on the other side of a boundary only nearer than that; a pattern drawn wrong cannot hide inside
  "within one code", which any threshold in [0, 1) meets.
- `regions` chooses the regions to compare by the items' bounds, as `demoscreen`'s boxes (`_box`,
  merged where they overlap), widened past them so that a drawer that cut an item short of its
  reach is caught.

**Which device drew** each image is recorded in `DEVICES`, and the suite's summary names it
(`tests/conftest.py`): a software device's results are development evidence; the match on the rig's
GPU is checked on wh-dws0. Never collected: its name does not start with `test_`.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest

from wl_xcon import demoscreen, display, exact

ROOT = Path(__file__).resolve().parents[1]
#: Where `cargo build --release` in `display/` puts the program (`tests/conftest.py`'s
#: `DISPLAY_TARGET`).
BINARY = ROOT / "display" / "target" / "release" / "wlx-display"
#: How far past an item's box (`demoscreen._box`, already 3 px past its reach) a compared region
#: goes, in pixels: where both drawers must show what is below the item, so a GPU that skips an item
#: short of its reach differs there.
PAST_BOX_PX = 4
#: How long one off-screen draw may take: generous, for a software device.
DRAW_TIMEOUT_S = 600
CHANNELS = ("red", "green", "blue")
#: The formats `wlx-display offscreen --format` draws, and each one's bits.
TEN_BIT, DITHERED = "a2b10g10r10", "b8g8r8a8-dithered"
BITS = {TEN_BIT: 10, DITHERED: 8}
#: The side of the drawer's tiles, panel pixels (`display/gpu/src/layout.rs`'s `TILE_PX`): each tile
#: lists the items whose bounds touch it, and the program's `visits` counts those pairs.
TILE_PX = 32
#: **How near a code's boundary a dithered value may be for the GPU to land on its other side**, in
#: 8-bit codes: one 10-bit level, the tolerance the 10-bit path holds the GPU's light to.
NEAR = 255 / 1023

#: Every device an image was drawn on in this run, as `wlx-display` named it: `(name, type)`.
DEVICES: set[tuple[str, str]] = set()
#: **What the rate test saw at the 500 Hz stretch** in this run, one sentence each
#: (`tests/test_display_loop.py`; design §9.1: reported, never failed on), printed in the summary.
STRETCH: list[str] = []
_PANELS: dict[tuple[bytes, int, str], tuple[np.ndarray, dict]] = {}


def offscreen(data: bytes, *, region=None, refresh: int = 0, extra=()) -> tuple[np.ndarray, dict]:
    """`wlx-display offscreen` on `data`: the codes it wrote, `(rows, cols, 3)` uint16, and the JSON
    line it printed. A refusal fails the test with the program's sentence."""
    if not BINARY.is_file():
        pytest.fail(f"{BINARY} is not built: run cargo build --release in display/")
    with tempfile.TemporaryDirectory(prefix="wlx-offscreen-") as folder:
        source, out = Path(folder) / "input.msgpack", Path(folder) / "codes.u16"
        source.write_bytes(data)
        command = [str(BINARY), "offscreen", "--input", str(source), "--out", str(out),
                   "--refresh", str(refresh), *extra]
        if region is not None:
            command += ["--region", ",".join(str(int(v)) for v in region)]
        done = subprocess.run(command, capture_output=True, text=True, timeout=DRAW_TIMEOUT_S)
        if done.returncode != 0:
            pytest.fail(f"wlx-display offscreen refused (exit {done.returncode}): {done.stderr.strip()}")
        info = json.loads(done.stdout.strip().splitlines()[-1])
        DEVICES.add((info["device"], info["device_type"]))
        x0, y0, x1, y1 = info["region"]
        codes = np.frombuffer(out.read_bytes(), dtype="<u2").reshape(y1 - y0, x1 - x0, 3)
    return codes, info


def gpu_run(setup: display.Setup, screen, frame: int, frame_period: float, refresh: int = 0,
            format: str = TEN_BIT) -> tuple[np.ndarray, dict]:
    """The whole panel as the GPU draws `screen` at `frame` into `format`, its patches at `refresh`,
    and the JSON line the program printed: drawn once per input, refresh and format in a run, then
    kept."""
    data = display.offscreen_input(setup, screen, frame, frame_period)
    key = (data, refresh, format)
    if key not in _PANELS:
        codes, info = offscreen(data, refresh=refresh, extra=("--format", format))
        assert info["format"] == format and info["bits"] == BITS[format], info
        _PANELS[key] = (codes, info)
    return _PANELS[key]


def gpu_panel(setup: display.Setup, screen, frame: int, frame_period: float, refresh: int = 0,
              format: str = TEN_BIT):
    """The whole panel as the GPU draws `screen` at `frame` (`gpu_run`'s codes)."""
    return gpu_run(setup, screen, frame, frame_period, refresh, format)[0]


def gpu_codes(setup: display.Setup, screen, frame: int, frame_period: float, region,
              refresh: int = 0, format: str = TEN_BIT) -> np.ndarray:
    """**The GPU's codes for `region`** (`x0, y0, x1, y1` in panel pixels, rows from the top, the end
    excluded) of `screen` at `frame`, `(rows, cols, 3)` uint16."""
    x0, y0, x1, y1 = region
    return gpu_panel(setup, screen, frame, frame_period, refresh, format)[y0:y1, x0:x1]


def viewport_of(setup: display.Setup, region):
    """The viewport `region` (panel pixels) lies in, with its first column on the panel."""
    x0 = 0
    for vp in setup.viewports:
        if x0 <= region[0] and region[2] <= x0 + vp.width_px and region[3] <= vp.height_px:
            return vp, x0
        x0 += vp.width_px
    raise ValueError(f"the region {region} lies in no one viewport of the setup")


def exact_codes(setup: display.Setup, screen, region, *, vp=None, calibration=None) -> np.ndarray:
    """**The definition's codes for `region`** (panel pixels): `exact.codes(exact.output_levels(
    exact.draw(screen, vp, region=...), calibration))` for the viewport the region lies in, at
    `exact.SUPERSAMPLE`. `vp` and `calibration` replace the setup's own (a reference drawn wrong
    on purpose)."""
    return exact.codes(exact_levels(setup, screen, region, vp=vp, calibration=calibration))


def exact_levels(setup: display.Setup, screen, region, *, vp=None, calibration=None) -> np.ndarray:
    """The definition's output levels for `region` (panel pixels), `exact.output_levels(exact.draw(
    ...))`, before they become codes."""
    own, x0 = viewport_of(setup, region)
    vp = vp or own
    local = (region[0] - x0, region[1], region[2] - x0, region[3])
    image = exact.draw(screen, vp, region=local, supersample=exact.SUPERSAMPLE)
    return exact.output_levels(image, calibration or setup.calibration)


def exact_dithered(setup: display.Setup, screen, region) -> np.ndarray:
    """**The dithered definition's values for `region`** (panel pixels), before they are cut to
    codes: `exact.dither_values(levels, 8, origin)`, the origin the region's top-left on the panel;
    `exact.dither`'s codes are their whole parts."""
    return exact.dither_values(exact_levels(setup, screen, region), 8, (region[0], region[1]))


def assert_dither_matches(gpu: np.ndarray, values: np.ndarray) -> None:
    """**The GPU's 8-bit codes against the dithered definition's values** (`exact_dithered`): every
    channel of every pixel within one code of `floor(value)`, and equal to it wherever the value is
    more than `NEAR` from a code's boundary. Raises naming the worst pixel and how many differ."""
    gpu, values = np.asarray(gpu), np.asarray(values, dtype=float)
    if gpu.shape != values.shape:
        raise AssertionError(f"the GPU drew {gpu.shape} codes, the reference {values.shape}")
    ref = np.floor(values).astype(np.int64)
    diff = np.abs(gpu.astype(np.int64) - ref)
    frac = values - ref
    clear = np.minimum(frac, 1.0 - frac) > NEAR
    far = diff > 1
    wrong = far | (clear & (diff > 0))
    if not wrong.any():
        return
    score = np.where(wrong, diff + clear, 0)
    row, col, channel = np.unravel_index(int(np.argmax(score)), diff.shape)
    beyond = int(far.any(axis=-1).sum())
    off = int((clear & (diff > 0)).any(axis=-1).sum())
    raise AssertionError(
        f"{beyond} of {diff.shape[0] * diff.shape[1]} pixels differ by more than one code and {off} "
        f"differ where the reference is clear of a boundary; the worst at row {row}, column {col}, "
        f"{CHANNELS[channel]}: the GPU's {int(gpu[row, col, channel])}, the reference's "
        f"{int(ref[row, col, channel])} (its value {values[row, col, channel]:.4f})")


def assert_within_one_level(gpu: np.ndarray, ref: np.ndarray) -> None:
    """**Every channel of every pixel within one code**, or an `AssertionError` naming the worst
    pixel (row and column in the region), its channel, both codes and how many pixels differ by
    more."""
    gpu, ref = np.asarray(gpu), np.asarray(ref)
    if gpu.shape != ref.shape:
        raise AssertionError(f"the GPU drew {gpu.shape} codes, the reference {ref.shape}")
    diff = np.abs(gpu.astype(np.int64) - ref.astype(np.int64))
    worst = int(diff.max(initial=0))
    if worst <= 1:
        return
    row, col, channel = np.unravel_index(int(np.argmax(diff)), diff.shape)
    beyond = int((diff > 1).any(axis=-1).sum())
    raise AssertionError(
        f"{beyond} of {diff.shape[0] * diff.shape[1]} pixels differ by more than one code; the "
        f"worst, by {worst}, at row {row}, column {col}, {CHANNELS[channel]}: the GPU's "
        f"{int(gpu[row, col, channel])}, the reference's {int(ref[row, col, channel])}")


def regions(setup: display.Setup, screen, *, past=PAST_BOX_PX) -> list[tuple[int, int, int, int]]:
    """**The regions to compare**, panel pixels: in each viewport, the boxes of the items its eye
    sees (`demoscreen._box`), merged where they overlap (`demoscreen._merged`), each widened by
    `past` pixels and kept within its viewport."""
    out, x0 = [], 0
    for vp in setup.viewports:
        groups = []
        for index, item in enumerate(screen.items):
            box = demoscreen._box(item, vp) if demoscreen._sees(item.eye, vp) else None
            if box is not None:
                groups.append(((max(0, box[0] - past), max(0, box[1] - past),
                                min(vp.width_px, box[2] + past), min(vp.height_px, box[3] + past)),
                               {index}))
        for (a, b, c, d), _ in demoscreen._merged(groups):
            out.append((a + x0, b, c + x0, d))
        x0 += vp.width_px
    return out


def tiles_touched(box, x0: int = 0) -> int:
    """How many of the drawer's tiles a box (`demoscreen._box`, its viewport's pixels; `x0` the
    viewport's first column on the panel) touches: the work an item adds to `visits`."""
    a, b, c, d = box
    a, c = a + x0, c + x0
    return ((c - 1) // TILE_PX - a // TILE_PX + 1) * ((d - 1) // TILE_PX - b // TILE_PX + 1)


def patch_mask(setup: display.Setup, region) -> np.ndarray:
    """Which pixels of `region` (panel pixels) are a light-sensor patch's, `(rows, cols)`: no part of
    the screen `exact` draws."""
    x0, y0, x1, y1 = region
    mask = np.zeros((y1 - y0, x1 - x0), dtype=bool)
    for patch in (setup.task_patch, setup.flip_patch):
        a, b, c, d = patch.rect(setup.pixels)
        mask[max(b, y0) - y0:max(min(d, y1) - y0, 0), max(a, x0) - x0:max(min(c, x1) - x0, 0)] = True
    return mask
