"""Make the 3D model, the labeled pictures and the diagram from the committed board.

    python3 hardware/pump-link/gen/pictures.py [--diagram]      # --diagram: only the diagram, no KiCad

Writes model/pump-link.stl and .glb, docs/board-top.webp and board-bottom.webp, docs/diagram.svg. Needs KiCad 10, Pillow
and rsvg-convert. The three bodies KiCad doesn't bring (bodies.py) are put into a copy of the board here, so the board file
itself names no file of ours. Rendering takes a minute or more: run it through the lab's `labrun`.
"""
from __future__ import annotations

import argparse
import base64
import io
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KICAD_CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
NAVY, MAGENTA, TEAL, PAPER, INK, GRAY, HAIR = "#030711", "#C9187B", "#0A6E6B", "#FAF8F3", "#16202E", "#55606F", "#8894A6"
FONT = "font-family=\"Helvetica, Arial, sans-serif\""
BODIES = {"HFBR_ST_Tx": "HFBR_ST_Tx", "HFBR_ST_Rx": "HFBR_ST_Rx", "Fuse_1812_4532Metric": "Fuse_1812"}
W, H = 75.0, 79.0


def with_bodies(board: str) -> str:
    def one(m: re.Match) -> str:
        f = m.group(0)
        name = re.search(r'"[^":]*:([^"]+)"', f).group(1)
        if name not in BODIES:
            return f
        f = re.sub(r"^\t\t\(model .*?^\t\t\)\n", "", f, flags=re.M | re.S)
        path = ROOT / "lib" / "pump-link.3dshapes" / f"{BODIES[name]}.step"
        return f[: f.rindex("\t)")] + (f'\t\t(model "{path}"\n\t\t\t(offset (xyz 0 0 0))\n\t\t\t(scale (xyz 1 1 1))\n\t\t\t(rotate (xyz 0 0 0))\n\t\t)\n\t)')
    return re.sub(r"^\t\(footprint .*?^\t\)", one, board, flags=re.M | re.S)


def kicad(*args: str) -> None:
    subprocess.run([KICAD_CLI, "pcb", *args], check=True, capture_output=True)


# label, where it points on the board in mm (as seen from the top), side of the picture, and the height of its text if not the same
TOP = [("USB for the stop half", 18, 2.5, "L"), ("Fuse F101", 9.5, 9.4, "L"), ("Clamp D101", 9.5, 13.7, "L"), ("USB chip U101", 19.5, 22, "L"),
       ("Gate: dark unless awake, U103", 19, 50, "L", 47.5), ("LED's resistor R109", 8.6, 53.4, "L"), ("Transistor Q101", 17.6, 58.6, "L"),
       ("STOP light, magenta plug", 18, 76, "L"),
       ("USB for the status half", 57, 2.5, "R"), ("USB chip U201", 58.5, 22, "R"), ("Receiver's own 5 V, U203", 57, 40, "R"),
       ("Schmitt trigger U205", 51, 56, "R", 50.5), ("STATUS receiver", 57, 76, "R")]
BOTTOM = [("STATUS half's ground", 57, 30, "L"), ("STATUS port's pins", 57, 68.8, "L"),
          ("STOP half's ground", 11.5, 33, "R"), ("4 mm with no copper", 37.5, 40.5, "R"), ("STOP port's pins", 18, 68.8, "R")]


def labeled(png: Path, labels: list, mirrored: bool, out: Path) -> None:
    from PIL import Image
    im = Image.open(png).convert("RGBA")
    a = im.getchannel("A").point(lambda v: 255 if v > 128 else 0)
    row = a.crop((0, im.height // 2, im.width, im.height // 2 + 1)).getbbox()       # nothing sticks out sideways: 75 mm
    scale = (row[2] - row[0]) / W
    probe = row[0] + int(2 * scale)                                                 # 2 mm in from the side, no part sticks out
    col = a.crop((probe, 0, probe + 1, im.height)).getbbox()
    x0, y0 = row[0], col[1]
    assert abs((col[3] - col[1]) / scale - H) < 1.0, ((col[3] - col[1]) / scale, "the board's height in the picture")
    box = a.getbbox()
    pad, side = 30, 520
    im = im.crop((box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad))
    x0, y0 = x0 - box[0] + pad + side, y0 - box[1] + pad
    w, h = im.width + 2 * side, im.height
    buf = io.BytesIO()
    im.save(buf, "PNG")
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{w}" height="{h}">',
           f'<rect width="{w}" height="{h}" fill="{PAPER}"/>',
           f'<image x="{side}" y="0" width="{im.width}" height="{im.height}" xlink:href="data:image/png;base64,{base64.b64encode(buf.getvalue()).decode()}"/>']
    for s in "LR":
        todo = sorted(((t, x0 + (W - x if mirrored else x) * scale, y0 + y * scale, y0 + (text_y[0] if text_y else y) * scale)
                       for t, x, y, d, *text_y in labels if d == s), key=lambda v: v[3])
        last = -1e9
        for text, px, py, want in todo:
            ly = max(want, last + 54)
            last = ly
            lx, anchor = (side - 24, "end") if s == "L" else (w - side + 24, "start")
            edge = lx + (10 if s == "L" else -10)
            color = MAGENTA if "magenta" in text else INK
            svg.append(f'<path d="M{edge} {ly:.0f} L{px:.0f} {py:.0f}" stroke="{PAPER}" stroke-width="7" fill="none"/>'
                       f'<path d="M{edge} {ly:.0f} L{px:.0f} {py:.0f}" stroke="{color}" stroke-width="3" fill="none"/>'
                       f'<circle cx="{px:.0f}" cy="{py:.0f}" r="8" fill="{color}" stroke="{PAPER}" stroke-width="3"/>'
                       f'<text x="{lx}" y="{ly + 10:.0f}" text-anchor="{anchor}" {FONT} font-size="30" fill="{color}">{text}</text>')
    svg.append("</svg>")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "a.svg").write_text("\n".join(svg))
        subprocess.run(["rsvg-convert", "--unlimited", "-o", f"{tmp}/a.png", f"{tmp}/a.svg"], check=True)
        Image.open(f"{tmp}/a.png").convert("RGB").save(out, "WEBP", quality=86)


def diagram() -> str:
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 640" width="1200" height="640" role="img" '
         'aria-label="The pump link: two halves between the task computer and the pump">', f'<rect width="1200" height="640" fill="{PAPER}"/>']

    def box(x, y, w, h, lines, stroke=INK, fill="#FFFFFF"):
        s.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
        top = y + h / 2 - (len(lines) - 1) * 10 + 5
        for i, t in enumerate(lines):
            s.append(f'<text x="{x + w / 2}" y="{top + i * 20}" text-anchor="middle" {FONT} font-size="{15 if i == 0 else 13}" '
                     f'font-weight="{"bold" if i == 0 else "normal"}" fill="{INK if i == 0 else GRAY}">{t}</text>')

    def arrow(x0, y0, x1, y1, color, text="", dash="", dy=-9):
        d = 1 if x1 > x0 else -1
        if y0 == y1:
            head = f"M{x1} {y1} l{-11 * d} -6 v12 z"
            end = f"L{x1 - 9 * d} {y1}"
        else:
            v = 1 if y1 > y0 else -1
            head, end = f"M{x1} {y1} l-6 {-11 * v} h12 z", f"L{x1} {y1 - 9 * v}"
        s.append(f'<path d="M{x0} {y0} {end}" stroke="{color}" stroke-width="2.5" fill="none" {dash}/><path d="{head}" fill="{color}"/>')
        if text:
            s.append(f'<text x="{(x0 + x1) / 2}" y="{y0 + dy}" text-anchor="middle" {FONT} font-size="13" fill="{color}">{text}</text>')

    box(20, 60, 130, 500, ["Task computer", "juice watcher"])
    box(1050, 60, 130, 500, ["Juice pump"])
    for y, title in ((60, "STOP half"), (330, "STATUS half")):
        s.append(f'<rect x="250" y="{y}" width="640" height="230" rx="10" fill="none" stroke="{HAIR}" stroke-width="2"/>'
                 f'<text x="266" y="{y + 26}" {FONT} font-size="17" font-weight="bold" fill="{INK}">{title}</text>')
    s.append(f'<text x="570" y="315" text-anchor="middle" {FONT} font-size="13" fill="{GRAY}">Nothing in common: no part, no supply, no ground</text>')
    # stop
    box(270, 110, 150, 60, ["USB chip", "own 3.45 V"])
    box(500, 110, 150, 60, ["Gate", "dark unless awake"])
    box(730, 110, 140, 60, ["Transistor, LED", "820 nm"], MAGENTA)
    box(270, 215, 150, 50, ["Fuse 0.5 A", "5 V from USB"])
    arrow(150, 140, 270, 140, INK, "USB data")
    arrow(420, 128, 500, 128, INK, "stop")
    arrow(420, 154, 500, 154, INK, "awake", dy=17)
    arrow(650, 140, 730, 140, INK)
    arrow(870, 140, 1050, 140, MAGENTA, "stop light")
    arrow(150, 240, 270, 240, TEAL, "USB 5 V")
    arrow(345, 215, 345, 170, TEAL)
    s.append(f'<text x="355" y="198" {FONT} font-size="13" fill="{TEAL}">23.5 Ω</text>')
    s.append(f'<path d="M420 240 H800 V181" stroke="{TEAL}" stroke-width="2.5" fill="none"/><path d="M800 170 l-6 11 h12 z" fill="{TEAL}"/>')
    s.append(f'<text x="610" y="231" text-anchor="middle" {FONT} font-size="13" fill="{TEAL}">43 Ω, 51 to 94 mA</text>')
    # status
    box(270, 380, 150, 60, ["USB chip", "own 3.45 V"])
    box(500, 380, 150, 60, ["Schmitt trigger"])
    box(730, 380, 140, 60, ["Light receiver", "820 nm"])
    box(270, 485, 150, 50, ["Fuse 0.14 A", "5 V from USB"])
    box(500, 485, 150, 50, ["5 V converter", "4.875 to 5.125 V"])
    arrow(270, 410, 150, 410, INK, "USB data")
    arrow(500, 410, 420, 410, INK, "status")
    arrow(730, 410, 650, 410, INK)
    arrow(1050, 410, 870, 410, INK, "status light")
    arrow(150, 510, 270, 510, TEAL, "USB 5 V")
    arrow(345, 485, 345, 440, TEAL)
    s.append(f'<text x="355" y="468" {FONT} font-size="13" fill="{TEAL}">15 Ω</text>')
    arrow(420, 510, 500, 510, TEAL, "30 Ω")
    s.append(f'<path d="M650 510 H800 V451" stroke="{TEAL}" stroke-width="2.5" fill="none"/><path d="M800 440 l-6 11 h12 z" fill="{TEAL}"/>')
    s.append(f'<text x="20" y="610" {FONT} font-size="13" fill="{GRAY}">Teal: supply. Magenta: the stop light and its marked plug. Black: signals. Currents are calculated, not measured.</text></svg>')
    return "\n".join(s) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--diagram", action="store_true")
    only = ap.parse_args().diagram
    (ROOT / "docs" / "diagram.svg").write_text(diagram())
    if only:
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        shutil.copy(ROOT / "pump-link.kicad_pro", t)
        b = t / "pump-link.kicad_pcb"
        b.write_text(with_bodies((ROOT / b.name).read_text()))
        kicad("export", "glb", "-f", "--include-pads", "--include-silkscreen", "--include-soldermask", "-o", str(ROOT / "model" / "pump-link.glb"), str(b))
        kicad("export", "stl", "-f", "-o", str(ROOT / "model" / "pump-link.stl"), str(b))
        for side, labels in (("top", TOP), ("bottom", BOTTOM)):
            kicad("render", "--side", side, "--quality", "basic", "--background", "transparent", "-w", "1800", "-h", "2000", "--zoom", "0.8", "-o", str(t / "r.png"), str(b))
            labeled(t / "r.png", labels, side == "bottom", ROOT / "docs" / f"board-{side}.webp")
    return 0


if __name__ == "__main__":
    sys.exit(main())
