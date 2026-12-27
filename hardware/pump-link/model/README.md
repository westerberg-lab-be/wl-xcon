# 3D model

| File | Use |
|---|---|
| [`pump-link.stl`](pump-link.stl) | Click it: GitHub shows it in 3D. One color, in millimeters |
| [`pump-link.glb`](pump-link.glb) | The same board in color, for any glTF viewer, Blender or slides |

For looking at, **not for printing or measuring**. Both are exported from the committed board by [`gen/pictures.py`](../gen/pictures.py).

| Part | Source |
|---|---|
| Board, and all parts but three | KiCad 10's export with KiCad's own library bodies (CC BY-SA 4.0, waived for files generated from a design: [KiCad's license page](https://www.kicad.org/libraries/license/), read 2026-12-27) |
| The two fiber ports | Drawn here ([`gen/bodies.py`](../gen/bodies.py)): the footprint's outline and the port's height above the board; the thread is a plain tube, the inside is left out |
| The fuses | Drawn here: a block of the 1812 size |

Left out: the tracks and the ground areas, the box, its panels, nuts, cap and cables. No maker's own 3D file is in this repository.
