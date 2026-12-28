"""The pump link's committed files: two halves with nothing in common, a dark light at rest, the stop circuit as reviewed.

Reads the generated files as text, so no KiCad or ngspice is needed. KiCad's own checks are hardware/pump-link/gen/check.py.
Each check on the netlist is run on a broken copy too, to show that it notices.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "hardware" / "pump-link"
sys.path.insert(0, str(ROOT / "gen"))
import circuit  # noqa: E402

Net = dict[str, dict[str, str]]


def netlist() -> Net:
    out: Net = {}
    for line in (ROOT / "netlist.txt").read_text().splitlines():
        ref, pad, net = line.split(" ", 2)
        out.setdefault(ref, {})[pad] = net
    return out


def half(ref: str) -> str:
    return {"1": "STOP", "2": "STAT"}[re.search(r"\d", ref).group(0)]


def open_pin(net: str) -> bool:
    return net.startswith("unconnected-")


def faults(n: Net) -> list[str]:
    """What is wrong with this netlist, in words; empty when nothing is."""
    bad = [f"{ref}.{pad} is on {net}" for ref, pads in n.items() for pad, net in pads.items()
           if not open_pin(net) and not net.startswith(half(ref) + "_")]
    # the light: only from the stop half, and only through the gate that sleep closes
    if any(half(r) == "STAT" for r in n if circuit_value(r) == "HFBR-1414TZ"):
        bad.append("the status half has a light source")
    for pin in ("10", "11", "13", "14", "16", "17", "18", "19", "21", "22", "23", "24"):
        if not open_pin(n["U201"][pin]):
            bad.append(f"the status chip drives {n['U201'][pin]}")
    want = {("U101", "13"): "STOP_TXD", ("U101", "17"): "STOP_AWAKE", ("U103", "6"): "STOP_TXD", ("U103", "1"): "STOP_AWAKE",
            ("U103", "3"): "STOP_GND", ("U103", "4"): "STOP_GATE", ("U103", "5"): "STOP_3V45", ("Q101", "1"): "STOP_GATE",
            ("Q101", "2"): "STOP_GND", ("Q101", "3"): "STOP_LED_K", ("U104", "2"): "STOP_LED_A", ("U104", "3"): "STOP_LED_K",
            ("U201", "20"): "STAT_RXD", ("U204", "6"): "STAT_DATA", ("U204", "2"): "STAT_RX5", ("U203", "1"): "STAT_RX5"}
    bad += [f"{ref}.{pad} is not on {net}" for (ref, pad), net in want.items() if n[ref][pad] != net]
    for ref, ends in {"R106": {"STOP_3V45", "STOP_TXD"}, "R107": {"STOP_AWAKE", "STOP_GND"}, "R108": {"STOP_GATE", "STOP_GND"}}.items():
        if set(n[ref].values()) != ends:
            bad.append(f"{ref} does not hold the light dark")
    return bad


def circuit_value(ref: str) -> str:
    return next((p.value for p in circuit.PARTS if p.ref == ref), "")


def test_the_netlist_is_sound():
    assert faults(netlist()) == []


@pytest.mark.parametrize(("ref", "pad", "net", "words"), [
    ("C201", "2", "STOP_GND", "C201.2 is on STOP_GND"), ("J201", "SH", "STOP_GND", "J201.SH"), ("U201", "13", "STAT_RXD", "status chip drives"),
    ("U103", "1", "STOP_3V45", "U103.1 is not on STOP_AWAKE"), ("R107", "2", "STOP_3V45", "R107 does not hold"),
    ("R108", "2", "STOP_5V", "R108 does not hold"), ("U204", "6", "STAT_RX5", "U204.6")])
def test_a_broken_netlist_is_noticed(ref, pad, net, words):
    n = netlist()
    n[ref][pad] = net
    assert any(words in f for f in faults(n)), faults(n)


def test_the_files_are_this_circuits():
    n = netlist()
    for p in circuit.PARTS:
        for pad, net in p.nets.items():
            assert open_pin(n[p.ref][pad]) if net is None else n[p.ref][pad] == net, (p.ref, pad)
    rows = list(csv.DictReader((ROOT / "bom.csv").open()))
    assert sorted(r for row in rows for r in row["References"].split()) == sorted(p.ref for p in circuit.PARTS)
    assert all(row["MPN"] for row in rows)


def not_soft(parts: list[circuit.Part]) -> list[str]:
    """Capacitors that are not soft-ended: a cracked ordinary one can heat for good below the fuse's trip."""
    return [p.ref for p in parts if p.ref[0] == "C" and not p.value.endswith(" soft")]


def test_every_capacitor_is_soft_ended():
    assert not_soft(circuit.PARTS) == []
    assert sum(p.ref[0] == "C" for p in circuit.PARTS) == 18
    assert not_soft([circuit.Part("C1", "Device:C", "1uF", "", {}, (0, 0, 0), "", "")]) == ["C1"]


def microfarads(parts: list[circuit.Part], h: str) -> float:
    """All capacitors behind one plug, 10 % over their value, the converter's flying ones too."""
    size = {"100nF": 0.1, "1uF": 1.0, "4.7uF": 4.7, "10uF": 10.0}
    return 1.1 * sum(size[p.value.split()[0]] for p in parts if p.ref[0] == "C" and half(p.ref) == h)


def test_each_plug_stays_under_usbs_ten_microfarads():
    assert microfarads(circuit.PARTS, "STOP") == pytest.approx(9.79)
    assert microfarads(circuit.PARTS, "STAT") == pytest.approx(9.13)
    more = [circuit.two("C106", "4.7uF soft", "a", "b", (0, 0, 0))]
    assert microfarads([*circuit.PARTS, *more], "STOP") > 10


def straight_on_the_five_volts(n: Net) -> list[str]:
    """Parts where a crack or a leak could heat for good: anything but the socket before a fuse, and a capacitor straight on the 5 V."""
    return [f"{ref} is before the fuse" for ref, pads in n.items() for net in set(pads.values()) if net.endswith("_VBUS") and ref[0] not in "JF"] \
        + [f"{ref} is straight on the 5 V" for ref, pads in n.items() if ref[0] == "C" and set(pads.values()) & {"STOP_5V", "STAT_5V"}]


def test_nothing_can_heat_past_the_fuse():
    n = netlist()
    assert straight_on_the_five_volts(n) == []
    assert {n["D101"]["1"], n["D201"]["1"]} == {"STOP_5V", "STAT_5V"}
    assert [circuit_value(f) for f in ("F101", "F201")] == ["MF-MSMF050/24X", "MF-MSMF014"]
    assert (set(n["R110"].values()), circuit_value("R110")) == ({"STOP_5V", "STOP_RES"}, "100 1W")
    n["D201"]["1"], n["C106"]["1"] = "STAT_VBUS", "STOP_5V"               # as the kiosk has them
    assert straight_on_the_five_volts(n) == ["D201 is before the fuse", "C106 is straight on the 5 V"]


def test_the_heat_of_a_fault_is_as_the_document_says():
    w = sim()["heat_w"]
    assert w["D201 just under its trip"] < 2 and w["D101 just under its trip"] == 5.25        # the second is open, for the reviewer
    # every series resistor bears a dead short behind it for good: RC2512FK 1 W, -7W 2 W at 70 C, 0 at 155 C, so 82 % of it at 85 C
    dead = {name: watt for name, watt in w.items() if name.startswith("R")}
    assert len(dead) == 10
    for name, watt in dead.items():
        assert watt < 0.82 * float(circuit_value(name[:4]).split()[1][:-1]), name


def near_an_edge(parts: list[circuit.Part]) -> list[str]:
    """Ceramics with their middle less than 11 mm from an edge of the 75 x 79 mm board: 10 mm to the part itself."""
    return [p.ref for p in parts if p.ref[0] == "C" and min(p.at[0], p.at[1], 75 - p.at[0], 79 - p.at[1]) < 11]


def test_the_ceramics_stand_away_from_the_edges():
    assert near_an_edge(circuit.PARTS) == []
    assert near_an_edge([circuit.two("C1", "1uF soft", "a", "b", (7.4, 48.6, 0))]) == ["C1"]


def copper(board: str) -> list[tuple[str, float, float]]:
    """(net, least x, greatest x) of every track, via and filled area."""
    out = []
    for m in re.finditer(r"^\t\((segment|via)\b.*?^\t\)", board, re.M | re.S):
        t = m.group(0)
        xs = [float(x) for x in re.findall(r"\((?:start|end|at) ([-\d.]+) ", t)]
        w = float(re.search(r"\((?:width|size) ([\d.]+)\)", t).group(1)) / 2
        name = re.search(r'\(net (?:\d+ )?"([^"]+)"\)', t)
        net = name.group(1) if name else re.search(rf'^\t\(net {re.search(r"[(]net ([0-9]+)[)]", t).group(1)} "([^"]*)"\)', board, re.M).group(1)
        out.append((net, min(xs) - w, max(xs) + w))
    for zone in re.findall(r"^\t\(zone\n.*?^\t\)", board, re.M | re.S):
        for fill in re.findall(r"^\t\t\(filled_polygon.*?^\t\t\)", zone, re.M | re.S):
            xs = [float(x) for x in re.findall(r"\(xy ([-\d.]+) ", fill)]
            out.append((re.search(r'\(net "([^"]+)"\)', zone).group(1), min(xs), max(xs)))
    return out


def crossings(items: list[tuple[str, float, float]]) -> list[str]:
    return [net for net, a, b in items if (b > 35.5 if net.startswith("STOP_") else a < 39.5)]


def test_the_two_halves_keep_their_distance():
    board = (ROOT / "pump-link.kicad_pcb").read_text()
    items = copper(board)
    assert board.count("(filled_polygon") >= 10                 # four ground areas and six at the resistors
    assert crossings(copper(board.replace("(xy 39.5 ", "(xy 38 ")))          # KiCad's check refills areas, so it would not see this
    assert {n.split("_")[0] for n, _, _ in items} == {"STOP", "STAT"}
    assert crossings(items) == []
    assert crossings([("STOP_5V", 30.0, 36.0)]) and crossings([("STAT_5V", 39.0, 45.0)])


def near_the_led(board: str) -> list[tuple[str, str, float]]:
    """Every track or pad of the stop half's 5 V within 2 mm of one of the LED's, edge to edge (a pad as a line along its middle, as wide as the pad)."""
    things = []
    for m in re.finditer(r"^\t\((segment|via)\b.*?^\t\)", board, re.M | re.S):
        pts = [(float(x), float(y)) for x, y in re.findall(r"\((?:start|end|at) ([-\d.]+) ([-\d.]+)", m[0])]
        things.append((re.search(r'\(net "([^"]+)"\)', m[0])[1], pts, float(re.search(r"\((?:width|size) ([\d.]+)\)", m[0])[1]) / 2))
    for f in re.findall(r"^\t\(footprint .*?^\t\)", board, re.M | re.S):
        x, y, r = (float(v or 0) for v in re.search(r"^\t\t\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", f, re.M).groups())
        c, s = math.cos(math.radians(r)), math.sin(math.radians(r))
        for pad in re.findall(r"^\t\t\(pad .*?^\t\t\)", f, re.M | re.S):
            net, at, size = re.search(r'\(net "([^"]+)"\)', pad), re.search(r"\(at ([-\d.]+) ([-\d.]+)", pad), re.search(r"\(size ([\d.]+) ([\d.]+)\)", pad)
            if net:
                px, py = float(at[1]), float(at[2])
                w, h = float(size[1]), float(size[2])
                dx, dy = max(0, w - h) / 2, max(0, h - w) / 2
                ends = [(px - dx, py - dy), (px + dx, py + dy)]
                things.append((net[1], [(x + u * c + v * s, y - u * s + v * c) for u, v in ends], min(w, h) / 2))

    def points(pts):                                                      # a track as points 0.1 mm apart
        if len(pts) == 1:
            return pts
        (x0, y0), (x1, y1) = pts[:2]
        n = max(1, round(math.hypot(x1 - x0, y1 - y0) / 0.1))
        return [(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(n + 1)]
    led = [(n, points(p), w) for n, p, w in things if n in ("STOP_LED_A", "STOP_LED_K")]
    five = [(n, points(p), w) for n, p, w in things if n in ("STOP_5V", "STOP_VBUS")]
    assert led and five
    return [(a, b, round(d, 2)) for a, pa, wa in five for b, pb, wb in led
            if (d := min(math.dist(p, q) for p in pa for q in pb) - wa - wb) < 2]


def test_no_solder_bridge_can_put_the_5_volts_on_the_led():
    """5 V past R109 would let HELLO count while a real stop burns the LED."""
    rules, board = (ROOT / "pump-link.kicad_dru").read_text(), (ROOT / "pump-link.kicad_pcb").read_text()
    rule = re.search(r"^\(rule \"5 V away from the light's LED\".*?\n\n", rules, re.M | re.S)
    assert rule and "(constraint clearance (min 2mm))" in rule[0]
    assert all(net in rule[0] for net in ("STOP_5V", "STOP_VBUS", "STOP_LED_A", "STOP_LED_K"))
    assert near_the_led(board) == []
    wrong = '\t(segment\n\t\t(start 5.65 50)\n\t\t(end 11.2 50)\n\t\t(width 0.5)\n\t\t(layer "F.Cu")\n\t\t(net "STOP_5V")\n\t)\n'
    assert near_the_led(board + wrong)


def sim() -> dict:
    return json.loads((ROOT / "spice" / "results.json").read_text())


def test_the_simulation_is_this_scripts():
    assert sim()["run_py_sha256"] == hashlib.sha256((ROOT / "spice" / "run.py").read_bytes()).hexdigest()


def test_the_light_is_within_its_limits():
    for name, r in sim()["light"].items():
        assert 51 <= r["ma_lit"] <= 100, name             # the budget starts from 51 mA; the LED's limit is 100 mA
        assert r["ua_dark"] < 1, name
        assert max(r["us_on_delay"], r["us_off_delay"]) < 5, name      # of a 104 us bit


def test_the_supplies_and_the_receiver_are_within_theirs():
    r = sim()
    for port, v in r["supplies"].items():
        assert v["v_stat_pump"] >= 3.0, port              # the converter's least for 25 mA
        assert min(v["v_stop_chip"], v["v_stat_chip"]) >= (3.3 if "open" in port else 3.6), port      # the regulator takes 3.0
        assert v["ma_stat"] < 60, port                    # MF-MSMF014 holds 0.06 A at 85 C
    for name, v in r["receiver"].items():
        assert v["v_lit"] < 0.8, name
        assert v["v_dark"] > 2.74, name                   # U205's highest rising threshold
        assert v["ns_to_dark"] < 868, name                # a tenth of an 8.68 us bit


def weak_light(r: dict) -> list[str]:
    """What is wrong with a stop light that comes on for good: not at its level within 1 us, too bright, or a dip at the chip."""
    bad = []
    if r["ma_least_after_1us"] < max(51, 0.98 * r["ma_final"]):
        bad.append("dim")
    if r["ma_most"] > 100:
        bad.append("too bright")
    if r["v_chip_least"] < 3.6:                    # its regulator takes 3.0; it needs a little over 3.45 to hold 3.45 V
        bad.append("dip")
    return bad


def test_the_light_is_full_at_once_with_or_without_c106():
    cases = sim()["light_on"]
    assert any(", 0 uF, 3.0 uH" in c for c in cases) and any(", 2.1 uF, 3.0 uH" in c for c in cases)
    assert {c: weak_light(r) for c, r in cases.items() if weak_light(r)} == {}
    assert max(r["v_5v_most_going_off"] for r in cases.values()) < 8.0      # below the clamp's standoff when the light goes off
    assert weak_light({"ma_final": 52, "ma_least_after_1us": 30, "ma_most": 101, "v_chip_least": 2.9}) == ["dim", "too bright", "dip"]


def test_one_open_resistor_leaves_the_light_whole():
    for case, r in sim()["light_on_one_open"].items():
        assert r["ma_least_after_1us"] >= 51 and r["v_chip_least"] > 3.3, case


def test_a_leaking_clamp_takes_the_light_as_the_document_says():
    r = sim()["d101_leak_limits"]
    doc = (ROOT.parents[1] / "docs" / "superpowers" / "specs" / "2026-12-27-pump-link-design.md").read_text()
    for what, row in (("reserve used up", "**the reserve is used up:**"), ("chip under 3.0 V", "the chip gets less than"), ("receiver unsure", "**the pump's receiver is no longer sure:**")):
        line = next(x for x in doc.splitlines() if x.startswith(f"| {row}"))
        for port in ("4.4", "5.0"):
            assert f"{r[f'{what}, port {port} V']['leak_a']:.2f} A" in line, (what, port)
    assert min(v["a_in_f101"] for v in r.values()) < 0.5                    # below the fuse's hold: nothing ends it
    # the service check's 4.2 V: a sound board at the worst corner has more, a used-up reserve far less
    assert sim()["d101_leaks"]["0 A, port 4.4 V"]["v_5v"] > 4.2 > r["reserve used up, port 4.4 V"]["v_5v"] + 0.4


def wrong_about_the_pump(text: str) -> list[str]:
    """Sentences that lean on a limit in the pump, which has none, or call a flicker a stop."""
    text = " ".join(text.split())
    return re.findall(r"pump (?:itself )?(?:steps|stepping) in|pump(?:'s own| itself has a) limit|only a flash|a pause, perhaps no lock|or not steadily", text)


def out_of_order(text: str) -> bool:
    """The stop tried on a pump: a counted HELLO, 3 s of light, `why=stop` with a lock number, the unlock."""
    text = " ".join(text.split())
    at = [text.find(w, max(text.find("new pump software:**"), text.find("new pump software:"))) for w in ("`HELLO`", "3 s of light", "Passed only if", "`lock` number", "unlock")]
    return -1 in at or at != sorted(at)


def test_the_texts_lean_on_no_limit_in_the_pump():
    docs = ROOT.parents[1] / "docs" / "superpowers" / "specs" / "2026-12-27-pump-link-design.md", ROOT / "README.md", ROOT / "docs" / "guide.md"
    for f in docs:
        assert not wrong_about_the_pump(f.read_text()), f.name
        assert "no limit over time" in f.read_text() and "nothing automatic ends" in f.read_text(), f.name
    # the sentences as they stood at 6d874275
    for old in ("the pump itself steps in only at 50 mL a minute", "where the\npump itself steps in", "without the pump stepping in", "the stop could be only a flash"):
        assert wrong_about_the_pump(old), old


def test_a_stop_is_tried_on_a_pump_only_after_a_counted_hello():
    design = (ROOT.parents[1] / "docs" / "superpowers" / "specs" / "2026-12-27-pump-link-design.md").read_text()
    guide = (ROOT / "docs" / "guide.md").read_text()
    for text in (design, guide):
        assert not out_of_order(text)
        assert out_of_order(text.replace("3 s of light", "a light").replace("new pump software:", "new pump software: 3 s of light,"))
        assert out_of_order(text.replace("a `lock` number that isn't 0", "nothing more"))


def named_pads(board: str) -> dict[str, tuple[str, str]]:
    """For each of the three printed names, the nearest pad of R106, R107 or R108: (part, net)."""
    pads = []
    for f in re.findall(r"^\t\(footprint .*?^\t\)", board, re.M | re.S):
        ref = re.search(r'"Reference" "([^"]+)"', f)[1]
        if ref in ("R106", "R107", "R108"):
            x, y = map(float, re.search(r"^\t\t\(at ([-\d.]+) ([-\d.]+)\)", f, re.M).groups())
            pads += [(x + float(px), y, ref, net) for px, net in re.findall(r'\(pad "\d".*?\(at ([-\d.]+) 0\).*?\(net "([^"]+)"\)', f, re.S)]
    assert len(pads) == 6
    out = {}
    for name in ("TXD", "AWAKE", "GATE"):
        x, y = map(float, re.search(rf'\(gr_text "{name}"\s+\(at ([-\d.]+) ([-\d.]+)', board).groups())
        out[name] = min(pads, key=lambda p: math.dist(p[:2], (x, y)))[2:]
    return out


def test_the_pads_measured_on_every_board_are_named_on_it():
    board = (ROOT / "pump-link.kicad_pcb").read_text()
    right = {"TXD": ("R106", "STOP_TXD"), "AWAKE": ("R107", "STOP_AWAKE"), "GATE": ("R108", "STOP_GATE")}
    assert named_pads(board) == right
    assert named_pads(board.replace('(gr_text "GATE"\n\t\t(at 21.4 ', '(gr_text "GATE"\n\t\t(at 23.4 ')) != right


def test_the_plug_in_spares_the_chip():
    """CP2105: 5.8 V absolute maximum. R110 is what keeps the cable from ringing with C106."""
    cases = sim()["plug_stop"]
    assert max(cases["port 5.25 V"]["v_chip"], cases["port 5.5 V"]["v_chip"]) <= 5.5
    assert max(cases["port 5.25 V"]["v_5v"], cases["port 5.5 V"]["v_5v"]) < 8.0                # D101's standoff
    assert cases["port 5.25 V, without R110"]["v_chip"] > 5.8


def test_a_current_that_stops_at_once_is_as_the_document_says():
    short, out = sim()["short_lets_go"], sim()["cable_out"]
    for h in ("stop", "status"):
        assert short[f"{h}, 0.35 A, 1 whole"]["chip"][1] < 5.8              # a short behind the resistors
        fine, over = {"stop": (5, 15), "status": (2, 5)}[h]                 # the accepted case; 47 ohm in place of 30 make the difference
        assert short[f"{h}, {fine} A, 2 whole"]["chip"][1] < 5.8 < short[f"{h}, {over} A, 2 whole"]["chip"][1]
    assert max(v["q101"][1] for c, v in short.items() if c.startswith("stop")) < 30
    assert max(v["converter"][1] for c, v in short.items() if c.startswith("status") and "15 A" not in c) < 6.0
    for v in out.values():
        assert min(v["chip"][0], v["5v"][0]) >= 0 and v["chip"][1] < 5.8


def test_the_peaks_at_twice_the_inductance_are_as_the_document_says():
    twice = sim()["doubled"]
    ordinary = {c: v for c, v in twice.items() if not c.startswith("short lets go")}
    assert len(ordinary) == 12
    for case, v in ordinary.items():
        chip = v["chip"] if "chip" in v else [0, v["v_chip"]]
        assert chip[0] >= 0 and chip[1] <= 5.5 and v.get("v_converter", 0) < 6.0, case
    for h in ("stop", "status"):
        assert twice[f"short lets go, {h}, 1 whole, 0.7 A"]["chip"][1] < 5.8         # behind the resistors
        assert twice[f"short lets go, {h}, 2 whole, 4 A"]["chip"][1] > 5.8           # the accepted case
    assert twice["short lets go, stop, 2 whole, 30 A"]["q101"][1] < 0.85 * 30


def test_the_peaks_stand_still_and_hold_with_the_tracks_in():
    r = json.loads((ROOT / "spice" / "peaks.json").read_text())
    for script in ("peaks", "run"):
        assert r[f"{script}_py_sha256"] == hashlib.sha256((ROOT / "spice" / f"{script}.py").read_bytes()).hexdigest()
    settled = [(case, v) for case, ways in r["peaks"].items() for v in ways.values()] + list(r["short_opens"].items())
    assert len(settled) > 60 and all(v["last_move_v"] <= 0.05 for _, v in settled)
    for case, v in settled:
        if case.startswith(("plug-in", "cable out")):
            s = v["settled"]
            assert s.get("v_chip", s.get("chip most")) <= 5.5 and s.get("v_converter", 0) < 6.0, case
    for case, v in r["short_opens"].items():
        assert v["settled"].get("q101", [0, 0])[1] < 30, case
        if " 2 A" in case and " 1 ns" not in case and "both" in case:
            assert v["settled"]["chip"][1] < 5.8 and v["settled"].get("converter", [0, 0])[1] < 6.0, case
        if case.startswith("stop") and " 1 ns" not in case and (" 2 A" in case or " 5 A" in case and "both" in case):
            assert v["settled"]["chip"][1] < 5.85, case                    # what 47 ohm are for: at the limit or under it


def test_the_board_is_the_one_the_tracks_were_read_from():
    """peaks.py's lengths belong to this placement: after moving a part, measure again."""
    place = {p.ref: p.at for p in circuit.PARTS}
    for h, dx in ((1, 0.0), (2, circuit.DX)):
        assert place[f"C{h}01"] == (dx + 15.6, 22.75, 270) and place[f"C{h}11"] == (dx + 15.3, 20.4, 180)
    assert place["C205"] == (circuit.DX + 14.0, 40.33, 270) and place["U203"] == (circuit.DX + 18.0, 40.0, 0)


def test_one_open_capacitor_spares_the_chip():
    """C111 and C211 are there for this: with the chip's only capacitor cracked open, the next plug-in would kill it."""
    cases = sim()["plug_one_open"]
    for case, v in cases.items():
        assert (v["v_chip"] > 5.8) if "both gone" in case else (v["v_chip"] <= 5.55), case
        assert v.get("v_converter", 0) < 6.0, case                 # the TPS60241's absolute maximum
    n = netlist()
    for a, b in (("C101", "C111"), ("C201", "C211")):
        assert set(n[a].values()) == set(n[b].values())
        turn = [next(p.at[2] for p in circuit.PARTS if p.ref == ref) for ref in (a, b)]
        assert (turn[0] - turn[1]) % 180 == 90                     # one bend doesn't crack both


def test_the_converter_never_sees_the_ring():
    """TPS60241: 6.0 V absolute maximum, 5.5 V recommended (SLVS372C, 6.1 and 6.3). R206 is what keeps it there."""
    cases = sim()["converter"]
    assert max(cases["port 5.25 V"]["v_converter"], cases["port 5.5 V"]["v_converter"]) <= 5.5
    assert cases["port 5.25 V, without R206"]["v_converter"] > 6.0
    n = netlist()
    assert set(n["R206"].values()) == {"STAT_5V", "STAT_PUMP5"}
    assert {r for r, pads in n.items() if "STAT_5V" in pads.values()} == {"F201", "D201", "R203", "R204", "R206", "TP202"}
