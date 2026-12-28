"""Route the placed board and write the committed one, with route.json saying how it was made.

    python3 hardware/pump-link/gen/route.py --krt DIR

DIR is a checkout of KiCadRoutingTools (MIT, https://github.com/drandyhaas/KiCadRoutingTools), with its own Python in
DIR/.venv. Only this script needs it. The judge is KiCad's own check (check.py), not the router's report.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit import DX  # noqa: E402
from generate import GAP, H, KICAD_CLI, NAME, ROOT, SIDE, W, build, seeded  # noqa: E402

ARGS = ["--nets", "*", "--grid-step", "0.05", "--escalation", "off", "--no-fix-drc-settings", "--same-net-pad-clearance", "0.1"]
PITCH, KEEP = 6.0, 0.55            # ground vias on a grid, their centers this far or more from other nets' copper


def drc(board: Path, *extra: str) -> dict:
    rpt = board.with_suffix(".json")
    subprocess.run([KICAD_CLI, "pcb", "drc", *extra, "--severity-all", "--format", "json", "-o", str(rpt), str(board)], check=False, capture_output=True)
    return json.loads(rpt.read_text())


def items(text: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), re.search(r'\(uuid "([^"]+)"', m.group(0)).group(1))
            for m in re.finditer(r"^\t\((?:segment|via)\b.*?^\t\)\n", text, re.M | re.S)]


def prune(board: Path) -> int:
    """Take out the router's loose ends, one at a time, each only if KiCad then finds no connection more open."""
    n, kept = 0, set()
    while True:
        found = drc(board, "--refill-zones", "--save-board")
        loose = [i["uuid"] for v in found["violations"] if v["type"] in ("track_dangling", "via_dangling") for i in v["items"] if i["uuid"] not in kept]
        if not loose:
            return n
        text = board.read_text()
        a, b, _ = next(i for i in items(text) if i[2] == loose[0])
        board.write_text(text[:a] + text[b:])
        if len(drc(board, "--refill-zones", "--save-board")["unconnected_items"]) > len(found["unconnected_items"]):
            board.write_text(text)
            kept.add(loose[0])
        else:
            n += 1


def ground_vias(text: str) -> str:
    """Join each half's two ground areas on a grid, wherever no pad, track or via stands near."""
    uid = seeded("ground-via")
    copper = []
    for m in re.finditer(r"\(segment\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\)\s+\(width ([\d.]+)\)", text):
        copper.append(tuple(map(float, m.groups())))
    for m in re.finditer(r"^\t\(via\s+(?:\(\w+ \w+\)\s+)*\(at ([-\d.]+) ([-\d.]+)\)\s+\(size ([\d.]+)\)", text, re.M):
        x, y, d = map(float, m.groups())
        copper.append((x, y, x, y, d))
    for f in re.finditer(r"^\t\(footprint .*?^\t\)", text, re.M | re.S):
        x, y, r = (float(v or 0) for v in re.search(r"^\t\t\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", f.group(0), re.M).groups())
        c, s = math.cos(math.radians(r)), math.sin(math.radians(r))
        for px, py, w, h in re.findall(r"\(pad [^\n]*\s+\(at ([-\d.]+) ([-\d.]+)[^)]*\)\s+\(size ([\d.]+) ([\d.]+)\)", f.group(0)):
            px, py = float(px), float(py)
            bx, by = x + px * c + py * s, y - px * s + py * c
            copper.append((bx, by, bx, by, math.hypot(float(w), float(h))))

    def near(x, y):
        for ax, ay, bx, by, w in copper:
            L = (bx - ax) ** 2 + (by - ay) ** 2
            t = max(0, min(1, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / L)) if L else 0
            if math.hypot(x - ax - t * (bx - ax), y - ay - t * (by - ay)) < w / 2 + KEEP:
                return True
        return False
    out = []
    named = re.search(r'^\t\t\(net "', text, re.M) is not None
    for h, x0, x1 in (("STOP", SIDE, GAP[0]), ("STAT", GAP[1], W - SIDE)):
        net = f'"{h}_GND"' if named else re.search(rf'\(net (\d+) "{h}_GND"\)', text).group(1)
        for i in range(int((x1 - x0) / PITCH) + 1):
            for j in range(int(H / PITCH) + 1):
                x, y = x0 + 1.5 + i * PITCH, 1.8 + j * PITCH
                if x < x1 - 1 and y < H - 1 and not near(x, y):
                    out.append(f'\t(via\n\t\t(at {x:g} {y:g})\n\t\t(size 0.6)\n\t\t(drill 0.3)\n\t\t(layers "F.Cu" "B.Cu")\n\t\t(net {net})\n\t\t(uuid "{uid()}")\n\t)\n')
    assert len(copper) > 200, "pads or tracks not read"
    end = text.rstrip().rindex(")")
    return text[:end] + "".join(out) + text[end:]


# Copper at the 2 W resistors' pads, which may carry up to 1 W each for good: (net, box on the front of the stop half's side of the board)
HEAT = [("5V", 0.0, (3.2, 17.0, 7.2, 30.0)), ("CHIP5", 0.0, (10.0, 18.8, 13.3, 30.0)), ("5V", DX, (3.2, 31.0, 7.4, 39.5)), ("PUMP5", DX, (10.3, 32.0, 12.9, 40.3))]

# Vias the router set closer than 0.28 mm to a foreign pad, moved with their tracks. After another routing KiCad's check names the new ones.
MOVES = {("STOP_3V45", 17.7, 20.15): (17.7, 20.0), ("STOP_3V45", 17.65, 23.8): (17.5, 23.85), ("STOP_3V45", 18.55, 50.05): (18.95, 50.14),
         ("STOP_3V45", 22.35, 23.45): (22.5, 23.5), ("STOP_RST", 16.65, 22.15): (16.66, 21.75), ("STOP_DM", 19.2, 19.2): (19.2, 19.1),
         ("STAT_3V45", 56.7, 20.15): (56.7, 20.0), ("STAT_RST", 55.65, 22.15): (55.66, 21.75), ("STAT_DM", 58.2, 19.2): (58.2, 19.1),
         ("STAT_PUMP5", 57.85, 40.05): (57.65, 40.1), ("STAT_PUMP5", 52.7, 38.65): (52.7, 38.8),
         # ends of tracks that only touched these vias
         ("STOP_3V45", 18.45, 50.15): (18.95, 50.14), ("STOP_3V45", 17.7, 20.35): (17.7, 20.0), ("STAT_3V45", 56.7, 20.35): (56.7, 20.0)}


def move_vias(text: str) -> str:
    def item(m: re.Match) -> str:
        net = re.search(r'\(net "([^"]+)"\)', m[0])[1]

        def point(p: re.Match) -> str:
            for (n, x, y), (nx, ny) in MOVES.items():
                if n == net and math.hypot(float(p[2]) - x, float(p[3]) - y) < 0.02:
                    return f"({p[1]} {nx:g} {ny:g})"
            return p[0]
        return re.sub(r"\((at|start|end) ([-\d.]+) ([-\d.]+)\)", point, m[0])
    return re.sub(r"^\t\((?:segment|via)\b.*?^\t\)\n", item, text, flags=re.M | re.S)


def heat_areas(text: str) -> str:
    """Lay copper areas around the resistors' pads, over the ground area and filled around everything else; joined whole to the pads."""
    uid = seeded("heat-area")
    made = []
    for h, dx in (("STOP", 0.0), ("STAT", DX)):
        like = next(z for z in re.findall(r"^\t\(zone\n.*?^\t\)\n", text, re.M | re.S) if f'(name "{h}_GND_F")' in z)
        like = re.sub(r"^\t\t\(filled_polygon.*?^\t\t\)\n", "", like, flags=re.M | re.S)
        for net, side, (x0, y0, x1, y1) in HEAT:
            if side not in (0.0, dx) or (net == "PUMP5" and h == "STOP") or (side == DX and h == "STOP"):
                continue
            z = like.replace(f'(net "{h}_GND")', f'(net "{h}_{net}")').replace(f'(name "{h}_GND_F")', f'(name "{h}_{net}_HEAT_{y0:g}")')
            z = re.sub(r'\(uuid "[^"]+"\)', f'(uuid "{uid()}")', z, count=1).replace("(hatch edge 0.5)\n", "(hatch edge 0.5)\n\t\t(priority 1)\n", 1)
            z = z.replace("(connect_pads\n", "(connect_pads yes\n", 1)
            z = re.sub(r"\(pts.*?\n\t\t\t\)", f"(pts\n\t\t\t\t(xy {dx + x0:g} {y0:g}) (xy {dx + x1:g} {y0:g}) (xy {dx + x1:g} {y1:g}) (xy {dx + x0:g} {y1:g})\n\t\t\t)", z, count=1, flags=re.S)
            made.append(z)
    assert len(made) == 6
    end = text.rstrip().rindex(")")
    return text[:end] + "".join(made) + text[end:]


def areas_only() -> int:
    board = ROOT / f"{NAME}.kicad_pcb"
    text = re.sub(r'^\t\(zone\n(?:(?!^\t\)).*\n)*?\t\t\(name "[^"]*_HEAT_[^"]*"\)\n(?:(?!^\t\)).*\n)*^\t\)\n', "", board.read_text(), flags=re.M)
    assert "_HEAT_" not in text
    board.write_text(heat_areas(move_vias(text)))
    found = drc(board, "--refill-zones", "--save-board", "--schematic-parity")
    board.with_suffix(".json").unlink()
    for v in found["violations"] + found["unconnected_items"] + found.get("schematic_parity", []):
        print(v["severity"], v["type"], v["description"][:90], [i["description"][:60] for i in v["items"]][:2])
    return 0


def same_copper(placed: str) -> str:
    """The committed board's tracks, vias and areas under the parts, values and prints of `placed`, which KiCad has saved. Only if no pad moved or changed its net."""
    old = (ROOT / f"{NAME}.kicad_pcb").read_text()
    laid = re.compile(r"^\t\((?:segment|via|zone)\b.*?^\t\)\n", re.M | re.S)

    def pads(text: str) -> list:
        return sorted((re.search(r'"Reference" "([^"]+)"', f)[1], re.search(r"^\t\t\(at [^)]*\)", f, re.M)[0], *re.findall(r"^\t\t\(pad .*?^\t\t\)", f, re.M | re.S))
                      for f in re.findall(r"^\t\(footprint .*?^\t\)", text, re.M | re.S))
    assert len(pads(old)) > 50 and pads(old) == pads(placed), "a pad moved or changed its net: route again"
    bare = laid.sub("", placed)
    end = bare.rstrip().rindex(")")
    return bare[:end].rstrip().removesuffix("(embedded_fonts no)").rstrip() + "\n" + "".join(laid.findall(old)) + ("\t(embedded_fonts no)\n" if "(embedded_fonts no)" in bare else "") + bare[end:]


def prints_only() -> int:
    """Carry new values and prints into the committed board; its copper stays as it is."""
    files, board = build()
    path = ROOT / f"{NAME}.kicad_pcb"
    with tempfile.TemporaryDirectory() as tmp:
        for p, t in files.items():
            (Path(tmp) / p.name).write_text(t)
        shutil.copytree(ROOT / "lib", Path(tmp) / "lib")
        new = Path(tmp) / path.name
        new.write_text(board)
        drc(new, "--refill-zones", "--save-board")          # KiCad saves only with a refill
        new.write_text(same_copper(new.read_text()))
        path.write_text(new.read_text())
    route = json.loads((ROOT / "route.json").read_text())
    (ROOT / "route.json").write_text(json.dumps({**route, "placed_sha256": hashlib.sha256(board.encode()).hexdigest()}, indent=2) + "\n")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--krt", type=Path)
    ap.add_argument("--areas", action="store_true", help="only move the listed vias and lay the resistors' copper areas anew, on the committed board")
    ap.add_argument("--prints", action="store_true", help="only carry new values and printed texts into the committed board")
    args = ap.parse_args()
    if args.prints:
        return prints_only()
    if args.areas:
        return areas_only()
    krt = args.krt.resolve()
    files, board = build()
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "in", Path(tmp) / "out"
        for d in (src, out):
            d.mkdir()
            for p, t in files.items():
                (d / p.name).write_text(t)
            shutil.copytree(ROOT / "lib", d / "lib")
        (src / f"{NAME}.kicad_pcb").write_text(board)
        # Without the rules on distance: the router takes the 3 mm between the halves as the clearance of every net to every other, and boxes
        # all pads in (seen 2026-12-27). The strip without copper keeps the halves apart here, and KiCad judges the result with all rules in.
        rules = src / f"{NAME}.kicad_dru"
        cut = rules.read_text()
        for name in ("between the halves", "5 V away from the light's LED", "vias away from pads"):
            cut, did = re.subn(rf'^\(rule "{name}".*?\n\n', "", cut, flags=re.M | re.S)
            assert did == 1, name
        rules.write_text(cut)
        done = out / f"{NAME}.kicad_pcb"
        env = {**os.environ, "OMP_NUM_THREADS": "1", "RAYON_NUM_THREADS": "1", "PYTHONHASHSEED": "0"}
        run = subprocess.run([str(krt / ".venv/bin/python"), str(krt / "py_router/route.py"), str(src / done.name), str(done), *ARGS],
                             check=False, cwd=krt, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if log := os.environ.get("ROUTE_LOG"):
            Path(log).write_text(run.stdout)
        print("\n".join(line for line in run.stdout.splitlines() if "Single-ended" in line or "Multi-point" in line))
        if run.returncode or not done.exists():
            print(run.stdout[-3000:])
            return 1
        for p, t in files.items():      # the router may rewrite the project files
            (out / p.name).write_text(t)
        drc(done, "--refill-zones", "--save-board")          # KiCad writes the file anew: ground_vias reads its format only
        done.write_text(heat_areas(ground_vias(move_vias(done.read_text()))))
        print(f"took out {prune(done)} loose ends")
        found = drc(done, "--refill-zones", "--save-board", "--schematic-parity")
        for v in found["violations"] + found["unconnected_items"] + found.get("schematic_parity", []):
            print(v["severity"], v["type"], v["description"][:90], [i["description"][:60] + str(i["pos"]) for i in v["items"]][:2])
        shutil.copy(done, ROOT / done.name)
    head = subprocess.run(["git", "-C", str(krt), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    (ROOT / "route.json").write_text(json.dumps({"router": "KiCadRoutingTools py_router/route.py", "router_commit": head, "router_args": ARGS,
                                                 "placed_sha256": hashlib.sha256(board.encode()).hexdigest()}, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
