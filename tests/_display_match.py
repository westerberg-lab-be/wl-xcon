"""The GPU's codes against `exact`'s (build E's Task 3): the helpers `tests/test_display_match.py` holds
the display's drawer to the exact definition with.

- `gpu_codes` runs `wlx-display offscreen` on `display.offscreen_input(...)` and reads back the codes it
  wrote; the whole panel is drawn once per input and refresh, and kept for every region asked of it.
- `exact_codes` is the definition: `exact.codes(exact.output_levels(exact.draw(screen, vp,
  region=...), calibration))`, for one viewport's region.
- `assert_within_one_level` raises unless every channel of every pixel is within one code, naming the
  worst pixel, its channel and both codes.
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

#: Every device an image was drawn on in this run, as `wlx-display` named it: `(name, type)`.
DEVICES: set[tuple[str, str]] = set()
_PANELS: dict[tuple[bytes, int], np.ndarray] = {}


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


def gpu_panel(setup: display.Setup, screen, frame: int, frame_period: float, refresh: int = 0):
    """The whole panel as the GPU draws `screen` at `frame`, its patches at `refresh`: drawn once per
    input and refresh in a run, then kept."""
    data = display.offscreen_input(setup, screen, frame, frame_period)
    key = (data, refresh)
    if key not in _PANELS:
        _PANELS[key] = offscreen(data, refresh=refresh)[0]
    return _PANELS[key]


def gpu_codes(setup: display.Setup, screen, frame: int, frame_period: float, region,
              refresh: int = 0) -> np.ndarray:
    """**The GPU's codes for `region`** (`x0, y0, x1, y1` in panel pixels, rows from the top, the end
    excluded) of `screen` at `frame`, `(rows, cols, 3)` uint16."""
    x0, y0, x1, y1 = region
    return gpu_panel(setup, screen, frame, frame_period, refresh)[y0:y1, x0:x1]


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
    own, x0 = viewport_of(setup, region)
    vp = vp or own
    local = (region[0] - x0, region[1], region[2] - x0, region[3])
    image = exact.draw(screen, vp, region=local, supersample=exact.SUPERSAMPLE)
    return exact.codes(exact.output_levels(image, calibration or setup.calibration))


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


def patch_mask(setup: display.Setup, region) -> np.ndarray:
    """Which pixels of `region` (panel pixels) are a light-sensor patch's, `(rows, cols)`: no part of
    the screen `exact` draws."""
    x0, y0, x1, y1 = region
    mask = np.zeros((y1 - y0, x1 - x0), dtype=bool)
    for patch in (setup.task_patch, setup.flip_patch):
        a, b, c, d = patch.rect(setup.pixels)
        mask[max(b, y0) - y0:max(min(d, y1) - y0, 0), max(a, x0) - x0:max(min(c, x1) - x0, 0)] = True
    return mask
