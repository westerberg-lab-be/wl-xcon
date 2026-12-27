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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--krt", type=Path, required=True)
    krt = ap.parse_args().krt.resolve()
    files, board = build()
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "in", Path(tmp) / "out"
        for d in (src, out):
            d.mkdir()
            for p, t in files.items():
                (d / p.name).write_text(t)
            shutil.copytree(ROOT / "lib", d / "lib")
        (src / f"{NAME}.kicad_pcb").write_text(board)
        # Without the 3 mm between the halves: the router takes it as the clearance of every net to every other, and boxes all pads in
        # (seen 2026-12-27). The strip without copper keeps the halves apart here, and KiCad judges the result with the rule in.
        rules = src / f"{NAME}.kicad_dru"
        full = rules.read_text()
        cut = re.sub(r'^\(rule "between the halves".*?\n\n', "", full, flags=re.M | re.S)
        assert 'between the halves' in full and 'between the halves' not in cut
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
        done.write_text(ground_vias(done.read_text()))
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
