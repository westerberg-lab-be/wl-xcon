"""Draw the three 3D bodies KiCad doesn't bring: the two fiber ports and the fuse. For looking at, not for measuring.

    python3 hardware/pump-link/gen/bodies.py      # needs build123d

Drawn here, not taken from the makers, whose files are not ours to publish. The ports follow the outline of the footprint in
lib/pump-link.pretty and the port axis 5.1 mm above the board; heights, thread and ferrule are simplified. The fuse is a
block of the 1812 size. Origin and axes are the footprint's (X toward the port's face, Y up in the picture, Z off the board).
"""
from pathlib import Path

from build123d import Align, Axis, Box, Color, Compound, Cylinder, Pos, Rot, export_step, fillet

OUT = Path(__file__).resolve().parents[1] / "lib" / "pump-link.3dshapes"
LOW = (Align.CENTER, Align.CENTER, Align.MIN)
AXIS_Z = 5.1


def tube(x0: float, x1: float, r: float, hole: float = 0):
    c = Cylinder(r, x1 - x0)
    if hole:
        c -= Cylinder(hole, x1 - x0)
    return Pos((x0 + x1) / 2, 0, AXIS_Z) * Rot(0, 90, 0) * c


def port(name: str, shade: Color) -> None:
    body = Pos(2.54, 0, 0) * Box(12.7, 12.7, 10.2, align=LOW)
    body = fillet(body.edges().filter_by(Axis.Z), 0.5)
    body.color = shade
    thread = tube(8.89, 13.99, 3.55, 1.6)
    ferrule = tube(13.99, 23.39, 2.485, 1.6)
    pins = [Pos(x, y, -3.0) * Box(0.5, 0.5, 3.0, align=LOW) for x in (0, 2.54) for y in (-3.81, -1.27, 1.27, 3.81)]
    for p in (thread, ferrule, *pins):
        p.color = Color(0.75, 0.75, 0.77)
    export_step(Compound(label=name, children=[body, thread, ferrule, *pins]), OUT / f"{name}.step")


def fuse() -> None:
    body = Box(3.55, 3.2, 1.0, align=LOW)
    body.color = Color(0.09, 0.30, 0.20)
    ends = [Pos(s * 2.0, 0, 0) * Box(0.5, 3.24, 1.05, align=LOW) for s in (-1, 1)]
    for e in ends:
        e.color = Color(0.8, 0.8, 0.82)
    export_step(Compound(label="Fuse_1812", children=[body, *ends]), OUT / "Fuse_1812.step")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    port("HFBR_ST_Tx", Color(0.10, 0.10, 0.12))
    port("HFBR_ST_Rx", Color(0.10, 0.10, 0.12))
    fuse()
