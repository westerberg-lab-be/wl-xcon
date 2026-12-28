"""Write the pump link's KiCad project: schematic, placed board, rules, netlist and parts list.

    python3 hardware/pump-link/gen/generate.py            # schematic, project, rules, netlist, parts list
    python3 hardware/pump-link/gen/generate.py --check    # change nothing; exit 1 if a committed file is not this one's
    python3 hardware/pump-link/gen/route.py --krt DIR     # the board: placed here, routed there

Every file is generated: change circuit.py or this, never the file. Needs KiCad 10 (its libraries, kicad-cli).
"""
from __future__ import annotations

import argparse
import csv
import io
import itertools
import json
import re
import subprocess
import sys
import tempfile
import uuid
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kicad_pcb as kp  # noqa: E402
import kicad_sch as ks  # noqa: E402
from circuit import DX, PADS, PARTS  # noqa: E402

ROOT = HERE.parent
NAME = "pump-link"
KICAD_CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
ks.LOCAL_SYMDIR = ROOT / "lib"
kp.LOCAL_FPROOT = ROOT / "lib"
W, H = 75.0, 79.0                  # Hammond 1455J801: the extrusion takes a 75 mm board, 80 mm long
SIDE = 3.0                         # no copper this near the long edges: they stand in the case's metal slots, 2.5 mm deep
GAP = (35.5, 39.5)                 # nothing crosses from one half to the other
POWER = ("STOP_VBUS", "STOP_5V", "STOP_LED_A", "STOP_LED_K", "STAT_VBUS", "STAT_5V")
FLAGS = ("STOP_GND", "STAT_GND", "STOP_VBUS", "STAT_VBUS", "STOP_CHIP5", "STAT_CHIP5", "STAT_PUMP5")
_NS = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/westerberg-lab-be/wl-xcon/hardware/pump-link")


def seeded(prefix: str):
    n = [0]

    def uid() -> str:
        n[0] += 1
        return str(uuid.uuid5(_NS, f"{prefix}/{n[0]}"))
    return uid


def schematic() -> tuple[str, dict[str, str]]:
    """Every part in a grid, joined by net labels; the stop half above, the status half below."""
    ks.uid = seeded("sch")
    s = ks.Sch(project=NAME)
    grid = lambda v: round(round(v / 2.54) * 2.54, 4)  # noqa: E731
    ids: dict[str, str] = {}
    left, right = 22.86, 575.0
    x, y, row = left, 0.0, 0.0
    # A label points away from its symbol: (label's angle, its justification) by the pin's own angle.
    away = {0: (180, "right"), 180: (0, "left"), 90: (270, "right"), 270: (90, "left")}

    def note(text, at_y, size):
        s.text(text, left, at_y, size)
        s.body[-1] = s.body[-1].replace(f"(size {size} {size}))", f"(size {size} {size})) (justify left)")

    def label(net, at, angle):
        s.label(net, *at)
        a, j = away[int(angle) % 360]
        s.body[-1] = s.body[-1].replace(f"(at {at[0]} {at[1]} 0)\n\t\t(effects (font (size 1.27 1.27)) (justify left))",
                                        f"(at {at[0]} {at[1]} {a})\n\t\t(effects (font (size 1.27 1.27)) (justify {j}))", 1)

    def cell(pins):
        nonlocal x, y, row
        xs, ys = [p.x for p in pins] or [0.0], [p.y for p in pins] or [0.0]
        side = 21.59 if any(p.rot == 0 for p in pins) else 7.62
        up = 20.32 if any(p.rot == 270 for p in pins) else 10.16
        down = 20.32 if any(p.rot == 90 for p in pins) else 7.62
        w, h = max(xs) - min(xs) + side + 24.13, max(ys) - min(ys) + up + down
        if x + w > right:
            x, y, row = left, y + row, 0.0
        at = grid(x - min(xs) + side), grid(y + max(ys) + up)
        x, row = x + w, max(row, h)
        return at

    def part(ref, lib_sym, value, fp, nets, props, in_bom=True):
        lib, sym = lib_sym.split(":")
        pins = ks.unit_pins(s.lib_symbol_blocks[s.ensure_lib_symbol(lib, sym)], sym, 1)
        assert set(pins) == set(nets), f"{ref}: {sorted(set(pins) ^ set(nets))}"
        px, py = cell(list(pins.values()))
        s.place(lib, sym, ref, value, px, py, footprint=fp, extra_props=props)
        top = py - max(p.y for p in pins.values())
        if len(pins) == 2 and all(p.y == 0 for p in pins.values()):
            tx, ty = px - 5.08, py - 6.35
        elif len(pins) <= 2:
            tx, ty = px + 3.81, py - 1.27
        elif any(p.rot == 270 for p in pins.values()):
            tx, ty = px + 2.54, top - 1.27
        else:
            tx, ty = px + min(p.x for p in pins.values()) + 2.54, top - 7.62
        body = s.body[-1]
        for key, dy in (("Reference", 0), ("Value", 2.286)):
            body = re.sub(rf'(\(property "{key}" "[^"]*"\n\t\t\t)\(at [^)]*\)(\n\t\t\t\(effects \(font \(size 1.27 1.27\)\))\)',
                          rf"\g<1>(at {tx:g} {ty + dy:g} 0)\2 (justify left))", body, count=1)
        s.body[-1] = body if in_bom else body.replace("(in_bom yes)", "(in_bom no)")
        ids[ref] = re.search(r'\n\t\t\(uuid "([^"]+)"\)', s.body[-1]).group(1)
        done = set()
        for num, pin in pins.items():
            at = ks.pin_pos(px, py, pin)
            if at not in done:                       # the USB socket's paired pins stand on one spot
                done.add(at)
                s.no_connect(*at) if nets[num] is None else label(nets[num], at, pin.rot)

    y = 12.0
    for half, title in (("1", "STOP HALF: sends the stop light. The circuit of wl-xarcade's board, rulings R124, R125, R132, R133, R148; \"Kiosk\" names each part's reference there."),
                        ("2", "STATUS HALF: reads the pump's second status port. It has no light source, and no net in common with the stop half, ground included.")):
        note(title, y + 8, 2.0)
        x, y, row = left, y + 14.0, 0.0
        for p in PARTS:
            if p.ref[1] == half:
                part(p.ref, p.sym, p.value, p.fp, p.nets, {"MPN": p.mpn, "Manufacturer": p.maker, **({"Kiosk": p.kiosk} if p.kiosk else {})})
        for ref, net, *_ in PADS:
            if ref[2] == half:
                part(ref, "Connector:TestPoint", "test pad", "TestPoint:TestPoint_Pad_D1.5mm", {"1": net}, {}, in_bom=False)
        for net in FLAGS:
            if net.startswith("STOP" if half == "1" else "STAT"):
                s.power_flag(net, *cell([]))
        y += row
    note("Generated by hardware/pump-link/gen/generate.py. What each part is for: docs/superpowers/specs/2026-12-27-pump-link-design.md", y + 6, 1.8)
    return s.render("A2"), ids


# -- the board ---------------------------------------------------------------------------------------
def zone(net: str, code: int, layer: str, box, name: str) -> str:
    x0, y0, x1, y1 = box
    return (f'\t(zone\n\t\t(net {code})\n\t\t(net_name "{net}")\n\t\t(layer "{layer}")\n\t\t(uuid "{kp.uid()}")\n\t\t(name "{name}")\n'
            f'\t\t(hatch edge 0.5)\n\t\t(connect_pads\n\t\t\t(clearance 0.25)\n\t\t)\n\t\t(min_thickness 0.25)\n\t\t(filled_areas_thickness no)\n'
            f'\t\t(fill yes\n\t\t\t(thermal_gap 0.3)\n\t\t\t(thermal_bridge_width 0.4)\n\t\t\t(island_removal_mode 0)\n\t\t)\n'
            f'\t\t(polygon\n\t\t\t(pts\n\t\t\t\t(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})\n\t\t\t)\n\t\t)\n\t)')


# (text, x, y, size): read with the fiber ports toward the reader
SILK = [("STOP: USB", 29.2, 4.0, 1.2), ("STATUS: USB", DX + 28.8, 4.0, 1.0), ("pump-link rev A", 27.3, 54.0, 1.0),
        ("STOP", 29.6, 71.0, 2.0), ("magenta plug", 30.0, 75.6, 0.9), ("STATUS", DX + 29.0, 71.0, 1.4),
        ("no light from", DX + 28.0, 57.6, 0.9), ("this half", DX + 28.0, 59.4, 0.9), ("R109 43 ohm", 8.6, 50.9, 0.8),
        # the three pads measured on every board: right of R106, left of R107, left of R108
        ("TXD", 18.5, 46.4, 0.8), ("AWAKE", 21.6, 45.0, 0.8), ("GATE", 21.4, 59.1, 0.8),
        *((text, x, y + 2.0, 0.8) for (_, _, x, y), text in zip(PADS, ("GND", "5V", "3.45V", "GND", "5V", "RX 5V", "3.45V"), strict=True))]


def lay_supply(b: kp.Board) -> None:
    """The way of a static strike, laid by hand: socket, fuse, clamp, ground, short and off the data lines. The link between the socket's
    two pairs of 5 V contacts runs on the back under the socket, where no data line leaves it."""
    def track(net, layer, w, *pts):
        for (x0, y0), (x1, y1) in itertools.pairwise(pts):
            b.zones_text.append(f'\t(segment\n\t\t(start {x0:g} {y0:g})\n\t\t(end {x1:g} {y1:g})\n\t\t(width {w})\n\t\t(layer "{layer}")\n\t\t(net {b.net_code(net)})\n\t\t(uuid "{kp.uid()}")\n\t)')

    def via(net, x, y):
        b.zones_text.append(f'\t(via\n\t\t(at {x:g} {y:g})\n\t\t(size 0.6)\n\t\t(drill 0.3)\n\t\t(layers "F.Cu" "B.Cu")\n\t\t(net {b.net_code(net)})\n\t\t(uuid "{kp.uid()}")\n\t)')

    for h, dx in (("STOP", 0.0), ("STAT", DX)):
        bus, five, gnd = f"{h}_VBUS", f"{h}_5V", f"{h}_GND"
        for sx in (-1, 1):
            c = dx + 18
            track(bus, "F.Cu", 0.35, (c + sx * 2.4, 6.5), (c + sx * 2.13, 6.0), (c + sx * 2.13, 5.2), (c + sx * 2.05, 4.9))
            via(bus, c + sx * 2.05, 4.9)
        track(bus, "B.Cu", 0.5, (dx + 15.95, 4.9), (dx + 20.05, 4.9))
        track(bus, "F.Cu", 0.6, (dx + 15.6, 6.9), (dx + 15.6, 8.2), (dx + 11.4, 8.2), (dx + 10.6, 7.4))
        track(five, "F.Cu", 1.0, (dx + 8.45, 11.5), (dx + 8.45, 13.6))
        for y in (13.2, 14.2):
            track(gnd, "F.Cu", 0.5, (dx + 10.55, 13.7), (dx + 11.5, y))
            via(gnd, dx + 11.5, y)
        # ground vias at the parts that switch: the chip's pad, C111, C101
        for x, y in ((20.3, 21.2), (20.3, 22.0), (20.3, 22.8), (14.5, 19.5), (15.6, 24.5)):
            via(gnd, dx + x, y)
    via("STOP_GND", 17.0, 31.95)                                              # C106
    # the converter: its input capacitor straight across pins 2 and 4, its flying one across 7 and 5
    for net, y0, y1, cx in (("STAT_PUMP5", 39.67, 39.55, 14.0), ("STAT_GND", 40.98, 41.1, 14.0)):
        track(net, "F.Cu", 0.3, (DX + 15.89, y0), (DX + cx, y1))
    for net, y0, y1 in (("STAT_C1P", 39.67, 39.55), ("STAT_C1N", 40.98, 41.1)):
        track(net, "F.Cu", 0.3, (DX + 20.11, y0), (DX + 22.0, y1))
    for x, y in ((14.0, 42.15), (15.6, 41.95), (13.5, 36.6)):                 # C205, U203, C208
        via("STAT_GND", DX + x, y)


def placed(netlist: dict[str, dict[str, str]], ids: dict[str, str]) -> str:
    kp.seed_uuids("wl-xcon/pump-link")
    b = kp.Board(project=NAME, width=W, height=H, sch_filename=f"{NAME}.kicad_sch", copper_layers=2, silk_stroke_min=0.15)
    b.edge_rect(0, 0, W, H)
    todo = [(p.ref, p.fp, p.value, *p.at, {"MPN": p.mpn, "Manufacturer": p.maker, **({"Kiosk": p.kiosk} if p.kiosk else {})}) for p in PARTS]
    todo += [(r, "TestPoint:TestPoint_Pad_D1.5mm", "test pad", x, y, 0, {}) for r, net, x, y in PADS]
    for ref, fp, value, x, y, rot, fields in todo:
        lib, mod = fp.split(":")
        b.place(lib, mod, ref, value, x, y, rot, pad_nets=netlist[ref], sch_uuid=ids[ref])
        t = b.footprints_text[-1]
        if not ref.startswith("TP"):
            t = t.replace(" exclude_from_bom", "", 1)
        add = "".join(f'\t\t(property "{k}" "{v}" (at 0 0 0) (layer "F.Fab") (hide yes) (uuid "{kp.uid()}") (effects (font (size 1 1) (thickness 0.15))))\n'
                      for k, v in fields.items())
        k = t.index("\n\t\t(property ") + 1
        b.footprints_text[-1] = (t[:k] + add + t[k:]).replace('(layer "F.SilkS")\n\t\t\t(uuid', '(layer "F.Fab")\n\t\t\t(uuid', 1)
    for h, x0, x1 in (("STOP", SIDE, GAP[0]), ("STAT", GAP[1], W - SIDE)):
        for layer in ("F.Cu", "B.Cu"):
            b.zones_text.append(zone(f"{h}_GND", b.net_code(f"{h}_GND"), layer, (x0, 0.6, x1, H - 0.6), f"{h}_GND_{layer[0]}"))
    lay_supply(b)
    for name, x0, x1 in (("BETWEEN_HALVES", *GAP), ("SLOT_LEFT", 0, SIDE), ("SLOT_RIGHT", W - SIDE, W)):
        b.keepout_rect(x0, 0, x1, H, name)
    b.drawing_line(sum(GAP) / 2, 10, sum(GAP) / 2, H - 1.0, "F.SilkS", 0.2)
    for line in SILK:
        b.silk_text(*line)
    return b.render()


def project() -> str:
    base = {"name": "Default", "clearance": 0.15, "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3, "microvia_diameter": 0.3,
            "microvia_drill": 0.1, "diff_pair_width": 0.25, "diff_pair_gap": 0.2, "diff_pair_via_gap": 0.25, "bus_width": 12, "wire_width": 6,
            "line_style": 0, "priority": 2147483647, "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"}
    return json.dumps({
        "board": {"design_settings": {"rules": {
            "min_clearance": 0.15, "min_track_width": 0.2, "min_copper_edge_clearance": 0.5, "min_via_diameter": 0.5, "min_through_hole_diameter": 0.3,
            "min_via_annular_width": 0.15, "min_hole_clearance": 0.25, "min_hole_to_hole": 0.25, "min_text_height": 0.8, "min_text_thickness": 0.08}}},
        "meta": {"filename": f"{NAME}.kicad_pro", "version": 3},
        "net_settings": {"classes": [base, {**base, "name": "POWER", "track_width": 0.5, "priority": 0}], "meta": {"version": 4},
                         "netclass_patterns": [{"netclass": "POWER", "pattern": n} for n in POWER]},
        "schematic": {}}, indent=2, sort_keys=True) + "\n"


RULES = """(version 1)
# Generated by hardware/pump-link/gen/generate.py; edit that, never this.

# Names this file in every DRC report made with it: one warning, on U101.
(rule "pump-link.kicad_dru in force"
  (severity warning)
  (condition "A.Type == 'Footprint' && A.Reference == 'U101'")
  (constraint assertion "A.Reference != 'U101'"))

# The two halves share no copper and keep 3 mm apart.
(rule "between the halves"
  (condition "A.NetName == 'STOP_*' && B.NetName == 'STAT_*'")
  (constraint clearance (min 3mm)))

# The one dangerous bridge: 5 V past R109 would let HELLO count while a real stop burns the LED.
(rule "5 V away from the light's LED"
  (condition "(A.NetName == 'STOP_5V' || A.NetName == 'STOP_VBUS') && (B.NetName == 'STOP_LED_A' || B.NetName == 'STOP_LED_K')")
  (constraint clearance (min 2mm)))

# Room against a solder bridge from a pad to a via. The USB sockets' own pads stand closer than this to each other.
(rule "vias away from pads"
  (condition "A.Type == 'Via' && B.Type == 'Pad' && A.NetName != B.NetName && B.Reference != 'J101' && B.Reference != 'J201'")
  (constraint clearance (min 0.28mm)))

# The USB socket's pads stand 0.19 mm from its own locating holes (GCT's land pattern).
(rule "the USB sockets' own holes"
  (condition "(A.Reference == 'J101' && B.Reference == 'J101') || (A.Reference == 'J201' && B.Reference == 'J201')")
  (constraint hole_clearance (min 0.15mm)))

# The USB sockets' small ground pads sit whole in the ground area: between their neighbors only one spoke would fit.
(rule "the USB sockets' ground pads"
  (condition "A.Type == 'Pad' && A.Pad_Type == 'SMD' && (A.Reference == 'J101' || A.Reference == 'J201')")
  (constraint zone_connection solid))

# The light's current: no track narrower than 0.5 mm.
(rule "POWER width"
  (condition "A.Type == 'Track' && A.NetClass == 'POWER'")
  (constraint track_width (min 0.5mm)))
(rule "POWER width between the USB sockets' pads"
  (condition "A.Type == 'Track' && A.NetClass == 'POWER' && (A.intersectsCourtyard('J101') || A.intersectsCourtyard('J201'))")
  (constraint track_width (min 0.3mm)))

# The clamps sit whole in the ground area, beside their own two vias.
(rule "the clamps' ground"
  (condition "A.Type == 'Pad' && (A.Reference == 'D101' || A.Reference == 'D201')")
  (constraint zone_connection solid))

# C208's ground pad has one spoke, straight to a via of its own.
(rule "C208's ground"
  (condition "A.Type == 'Pad' && A.Reference == 'C208'")
  (constraint min_resolved_spokes 1))
"""

# The project names KiCad's own libraries too: kicad-cli without a user's global tables then checks every part against them.
STOCK = {"sym": sorted({p.sym.split(":")[0] for p in PARTS} | {"Connector", "power"}), "fp": sorted({p.fp.split(":")[0] for p in PARTS} | {"TestPoint"})}


def table(kind: str) -> str:
    ext, var = {"sym": ("kicad_sym", "KICAD10_SYMBOL_DIR"), "fp": ("pretty", "KICAD10_FOOTPRINT_DIR")}[kind]
    rows = "".join(f'\t(lib (name "{n}") (type "KiCad") (uri "{f"${{KIPRJMOD}}/lib" if n == NAME else f"${{{var}}}"}/{n}.{ext}") (options "") (descr ""))\n'
                   for n in STOCK[kind])
    return f"({kind}_lib_table\n\t(version 7)\n{rows})\n"


TABLES = {"sym-lib-table": table("sym"), "fp-lib-table": table("fp")}


def read_netlist(sch_text: str) -> dict[str, dict[str, str]]:
    """ref -> pad -> net, as KiCad itself reads the schematic (its own names for unconnected pins included)."""
    import xml.etree.ElementTree as ET
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / f"{NAME}.kicad_sch").write_text(sch_text)
        subprocess.run([KICAD_CLI, "sch", "export", "netlist", "--format", "kicadxml", "-o", str(t / "n.xml"), str(t / f"{NAME}.kicad_sch")],
                       check=True, capture_output=True)
        root = ET.parse(t / "n.xml").getroot()
    out: dict[str, dict[str, str]] = defaultdict(dict)
    for net in root.iter("net"):
        for node in net.iter("node"):
            out[node.get("ref")][node.get("pin")] = net.get("name")
    return dict(out)


def bom() -> str:
    rows = defaultdict(list)
    for p in PARTS:
        rows[(p.mpn, p.maker, p.value, p.fp)].append(p.ref)
    f = io.StringIO()
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["Quantity", "References", "MPN", "Manufacturer", "Value", "Footprint"])
    for (mpn, maker, value, fp), refs in rows.items():
        w.writerow([len(refs), " ".join(refs), mpn, maker, value, fp])
    return f.getvalue()


def build() -> tuple[dict[Path, str], str]:
    sch, ids = schematic()
    nets = read_netlist(sch)
    as_text = "".join(f"{ref} {pad} {net}\n" for ref in sorted(nets) for pad, net in sorted(nets[ref].items()))
    files = {f"{NAME}.kicad_sch": sch, f"{NAME}.kicad_pro": project(), f"{NAME}.kicad_dru": RULES, "netlist.txt": as_text, "bom.csv": bom(), **TABLES}
    return {ROOT / k: v for k, v in files.items()}, placed(nets, ids)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--placed", type=Path, help="write the placed, unrouted board here too")
    args = ap.parse_args()
    files, board = build()
    if args.placed:
        args.placed.write_text(board)
    stale = [p for p, t in files.items() if not p.exists() or p.read_text() != t]
    for p in stale:
        print("not current:" if args.check else "wrote", p.relative_to(ROOT))
        if not args.check:
            p.write_text(files[p])
    if not stale:
        print(f"{len(files)} files current")
    return int(bool(args.check and stale))


if __name__ == "__main__":
    sys.exit(main())
