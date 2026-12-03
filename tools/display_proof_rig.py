"""**wh-dws0's rig file, for build E's desktop proof** (Task 10; `tools/display_proof.py --rig`): the
PI's desktop monitor, a Samsung Odyssey G8 on the RTX 4080 SUPER's DP-0, standing in for the rig's
panel (the ASUS PG32UCDM3, `tasks/rig.py`), which is not on hand. **This file is for timing the display
on that desktop and nothing else**: no session that shows an animal anything reads it.

Each number says where it is from:

- **The pixels**, 3840 × 2160: the G8's native resolution as `wlx-display list` read it there
  (`docs/measurements/wh-dws0/2026-11-22-display-list/list.json`, "physical_px").
- **The panel's size, 70.0 × 40.0 cm: UNVERIFIED.** It is what the monitor reports of itself (its EDID's
  physical size, in whole centimeters, as Vulkan's `VkDisplayPropertiesKHR.physicalDimensions` gives it:
  700 × 400 mm, `docs/measurements/wh-dws0/2026-10-07-vulkan-spike/vkinfo.txt`), not a published
  figure: the monitor names itself only "Odyssey G8", which is more than one Samsung model, so no
  model's published active area was read for it. Centimeters and degrees matter to nothing the proof
  measures (the frame's work, the late count, the first pixels); the pop-out is drawn at the degrees
  this size gives.
- **The light-sensor housings are stand-ins** (`geometry.stand_in_housings`: 4 × 3 cm in each bottom
  corner with a 0.5 cm margin). **Nobody measured them**; there are no sensors on that desk. They let
  direct view exist, as the tests' and a demo's do.
- **The viewing distance, the stereoscope's mask and the half-IPD range are `tasks/rig.py`'s**, the
  rig's, not this desk's (no animal and no stereoscope here).
- **The mode**: `refresh_hz=120.0`, the G8's fastest at 3840 × 2160 (`list.json`), 10 bits a channel
  (the A2B10G10R10 format `direct` chooses there), variable refresh off; the panel's identity as the
  display reports it there, "Samsung Odyssey G8 (DP-0)" (`list.json`), so a run on anything else -- the
  headless rehearsal on `offscreen --paced` -- carries `display-mode-mismatch` saying so.
- **The patches**: `tasks/rig.py`'s, 100 × 100 px in the bottom corners.
- **No color calibration**: the default, the sRGB standard (engine spec §7.1).
"""

import importlib.util
from dataclasses import replace
from pathlib import Path

from wl_xcon.geometry import stand_in_housings


def _the_rig():
    path = Path(__file__).resolve().parents[1] / "tasks" / "rig.py"
    spec = importlib.util.spec_from_file_location("_tasks_rig_for_the_proof", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.RIG


#: UNVERIFIED: the G8's own report of its size (EDID, whole centimeters), not a published figure.
PANEL_CM = (70.0, 40.0)

RIG = replace(
    _the_rig(),
    panel_width_cm=PANEL_CM[0],
    panel_height_cm=PANEL_CM[1],
    pixels=(3840, 2160),
    # STAND-IN: nobody measured these; there are no light sensors on the desk.
    housings=stand_in_housings(PANEL_CM[0]),
    calibration=None,
    refresh_hz=120.0,
    bit_depth=10,
    variable_refresh=False,
    panel_identity="Samsung Odyssey G8 (DP-0)",
)
