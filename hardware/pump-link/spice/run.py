"""Simulate the pump link's light driver, status receiver and plug-in at their corners, and write results.json.

    python3 hardware/pump-link/spice/run.py          # needs ngspice; tests/test_pump_link.py reads results.json

Calculated, not measured. Part figures are the makers' limits as wl-xarcade's hardware/datasheet-params.toml (board-rev-2,
2af4c84) and wl-xmultitap's docs/hardware/parts.md quote them, and TI SLVS372C for the TPS60241; each is named where used. The
LED is a diode with 3.5 ohm in series, from Broadcom's typical 1.70 V at 60 mA and 1.84 V at 100 mA (AV02-0176EN p.20).
The transistor is a level-1 model set to its limits, not its maker's model.
"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import tempfile
from pathlib import Path

OUT = Path(__file__).with_name("results.json")


def ngspice(cards: str, control: str, vectors: str) -> list[list[float]]:
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "b.cir").write_text(f"* pump link\n{cards}\n.control\nset wr_singlescale\n{control}\nwrdata out.txt {vectors}\n.endc\n.end\n")
        run = subprocess.run(["ngspice", "-b", "b.cir"], check=False, cwd=d, capture_output=True, text=True)
        assert (d / "out.txt").exists(), run.stdout + run.stderr
        return [[float(v) for v in line.split()] for line in (d / "out.txt").read_text().splitlines()]


def led(name: str, a: str, k: str, vf60: float) -> str:
    n, rs = 1.8, 3.5
    i0 = 0.06 / math.exp((vf60 - 0.06 * rs) / (n * 0.025865))
    return f"D{name} {a} {k} DL\n.model DL D(IS={i0:.4g} N={n} RS={rs})"


def light(vbus: float, vf60: float, r_led: float, fuse: float, vio: float, vth: float) -> dict:
    """One 9600-baud bit of light, 104 us, through U103, Q101 and R109. U103 drives with 37 ohm (its 2.4 V at 16 mA from 3.0 V)."""
    beta = 1 / (0.048 * (2.5 - vth))                 # 48 mOhm at VGS 2.5 V (AO3400A)
    cards = f"""VB PORT 0 {vbus}
RF PORT P5 {fuse}
CB P5 0 4.8u
RL P5 A {r_led}
{led('1', 'A', 'K', vf60)}
M1 K G 0 0 SW L=1u W=1u
.model SW NMOS(LEVEL=1 VTO={vth} KP={beta:.5g} CGSO=0 CGDO=0)
CG G 0 630p
RG G 0 4.7k
VT T 0 PULSE(0 {vio} 100u 5n 5n 104.17u 1)
RT T G 37
RQ K 0 1e8"""
    rows = ngspice(cards, "tran 20n 320u 0 20n", "i(VB) v(G) v(A) v(K) v(P5)")
    amp = [(t, (p5 - a) / r_led) for t, _, _, a, _, p5 in rows]
    on = [i for t, i in amp if 150e-6 < t < 200e-6]
    top = sum(on) / len(on)
    first = next(t for t, i in amp if i > 0.9 * top)
    last = next(t for t, i in amp if t > 205e-6 and i < 0.1 * top)
    return {"ma_lit": round(top * 1e3, 2), "ua_dark": round(max(i for t, i in amp if t < 95e-6 and t > 50e-6) * 1e6, 3),
            "us_on_delay": round((first - 100e-6) * 1e6, 3), "us_off_delay": round((last - 204.17e-6) * 1e6, 3)}


def light_on(vbus: float, vf60: float, r_led: float, uh: float, ohm: float, reserve: float) -> dict:
    """The stop light coming on for good, 5 ms, behind a cable of `uh` and `ohm` (fuse included), `reserve` uF at C106 and C107.
    The chip draws its most, 18.7 mA, behind 15 ohm with 0.77 uF. Is the light at its level at once, and does the chip's supply dip?"""
    beta = 1 / (0.048 * (2.5 - 1.45))
    cards = f"""VB PORT 0 {vbus}
LC PORT A1 {uh}u
RC A1 P5 {ohm}
CB P5 0 {reserve}u
RCH P5 CHIP 15.15
CCH CHIP 0 0.77u
ICH CHIP 0 18.7m
RL P5 A {r_led}
{led('1', 'A', 'K', vf60)}
M1 K G 0 0 SW L=1u W=1u
.model SW NMOS(LEVEL=1 VTO=1.45 KP={beta:.5g} CGSO=0 CGDO=0)
CG G 0 630p
RG G 0 4.7k
VT T 0 PULSE(0 3.3 100u 5n 5n 5m 1)
RT T G 37
RQ K 0 1e8"""
    rows = ngspice(cards, "tran 50n 5.2m 0 50n", "v(P5) v(CHIP) v(A)")
    ma = [(t, (p5 - a) / r_led * 1e3) for t, p5, _, a in rows]
    final = next(i for t, i in ma if t > 5.0e-3)
    lit = [(t, p5, chip, i) for (t, p5, chip, _), (_, i) in zip(rows, ma, strict=True) if 101e-6 < t < 5.0e-3]
    return {"ma_final": round(final, 2), "ma_least_after_1us": round(min(v[3] for v in lit), 2), "ma_most": round(max(v[3] for v in lit), 2),
            "v_5v_least": round(min(v[1] for v in lit), 3), "v_chip_before": round(next(r[2] for r in rows if r[0] > 90e-6), 3),
            "v_chip_least": round(min(v[2] for v in lit), 3)}


def film(vbus: float) -> float:
    """The largest resistance of a wet film from 5 V to Q101's gate that lifts it to its least threshold, 0.65 V, in kohm.
    Leakage: U103 without supply 10 uA, the gate 0.1 uA."""
    rows = ngspice(f"V5 V5 0 {vbus}\nRX V5 G 1e6\nRG G 0 4.7k\nIL 0 G 10.1u", "dc RX 1e3 2e5 1e2", "v(G)")
    return round(max(r for r, v in rows if v >= 0.65) / 1e3, 1)


def plug(half: str, cable_uh: float, loop: float, small: float, reserve: float = 4.8, vport: float = 5.25) -> dict:
    """The cable plugged into a live port of `vport`: the highest voltage at each supply pin. `small`: what is left of each 1 uF;
    `reserve`: of C106 and C107."""
    c = f"{small}u"
    cards = f"VP PORT 0 PWL(0 0 10n {vport})\nLC PORT A {cable_uh}u\nRL A P5 {loop}\nRCH P5 CHIP 15\nCCH CHIP 0 {c}\n"
    if half == "stop":
        cards += f"CB P5 0 {reserve}u\n"
        rows = ngspice(cards, "tran 10n 150u 0 10n uic", "v(P5) v(CHIP)")
        return {"v_5v": round(max(r[1] for r in rows), 2), "v_chip": round(max(r[2] for r in rows), 2)}
    cards += f"CB P5 0 100p\nRPU P5 PUMP 30\nCPU PUMP 0 {c}\n"
    rows = ngspice(cards, "tran 10n 150u 0 10n uic", "v(P5) v(CHIP) v(PUMP)")
    return {"v_5v": round(max(r[1] for r in rows), 2), "v_chip": round(max(r[2] for r in rows), 2), "v_pump": round(max(r[3] for r in rows), 2)}


def converter_at_plug_in(vport: float, r206: float) -> dict:
    """The status half plugged into a live port: the highest voltage on its raw 5 V, at the CP2105 and at the TPS60241's input, over
    0.8 to 3 uH of cable, 0.3 to 1.1 uF left of each 1 uF, and 0.1 to 2 nF of stray on the raw 5 V."""
    top = [0.0, 0.0, 0.0]
    for uh, ohm in ((0.8, 0.3), (1.6, 0.15), (3.0, 0.1)):
        for left in (0.3, 0.77, 1.1):
            for stray in (0.1, 2.0):
                rows = ngspice(f"VP PORT 0 PWL(0 0 10n {vport})\nLC PORT A {uh}u\nRL A P5 {ohm}\nCB P5 0 {stray}n\nRCH P5 CHIP 15\nCCH CHIP 0 {left}u\n"
                               f"RPU P5 PUMP {r206}\nCPU PUMP 0 {left}u", "tran 2n 60u 0 5n uic", "v(P5) v(CHIP) v(PUMP)")
                top = [max(a, *(row[i + 1] for row in rows)) for i, a in enumerate(top)]
    return dict(zip(("v_5v", "v_chip", "v_converter"), (round(v, 2) for v in top), strict=True))


def receiver(v3: float, r_up: float, leak_ua: float, vol: float) -> dict:
    """One dark-to-light-to-dark bit at 115200 baud, 8.68 us: the receiver's open collector, R207, U205's 4.5 pF and 15 pF of board."""
    ron = vol / 8e-3                                 # VOL at 8 mA
    cards = (f"V3 V3 0 {v3}\nRU V3 D {r_up}\nIL D 0 {leak_ua}u\nCD D 0 20p\nS1 D 0 C 0 SW\n.model SW SW(VT=0.5 RON={ron} ROFF=1e9)\n"
             "VC C 0 PULSE(0 1 5u 10n 10n 8.68u 1)")
    rows = ngspice(cards, "tran 5n 25u 0 5n", "v(D)")
    lit = [v for t, v in rows if 10e-6 < t < 13e-6]
    dark = [v for t, v in rows if t > 20e-6]
    up = next(t for t, v in rows if t > 13.7e-6 and v > 2.74) - 13.69e-6        # U205's VT+ is at most 2.74 V
    return {"v_lit": round(max(lit), 3), "v_dark": round(min(dark), 3), "ns_to_dark": round(up * 1e9, 1)}


def supplies(vport: float, one_open: bool = False) -> dict:
    """The least voltages behind each half's resistors, everything lit. Chip 18.7 mA; the converter draws twice what it gives
    (doubling) and 0.4 mA; the receiver 10 mA (AV02-0176EN p.26)."""
    chip, conv, r = 18.7e-3, 2 * 10e-3 + 0.4e-3, 1.01 * (30 if one_open else 15)
    v3 = 3.6 / 1485 + 3.6 / 4653                     # R207 lit, RST's pull-up
    stop5 = vport - 1.3 * (0.051 + chip + 2e-3)
    stat5 = vport - 1.3 * (chip + v3 + conv)
    return {"v_stop_chip": round(stop5 - r * (chip + 2e-3), 2), "v_stat_chip": round(stat5 - r * (chip + v3), 2), "v_stat_pump": round(stat5 - 30.3 * conv, 2)}


def soft_shorts(vport: float = 5.25) -> dict:
    """The most heat, in W, that a cracked capacitor can make for good. On the 5 V itself the fuse is all that limits it: it holds
    0.50 A and need not trip below 1.00 A (Bourns MF-MSMF050/24X, 23 C); its own resistance is left out. Behind a resistor R the
    most is V^2/4R, with the capacitor at half the voltage. A regulator or the converter in between can only take from that."""
    behind = lambda r: round(vport**2 / (4 * 0.99 * r), 2)  # noqa: E731
    return {"C106, C107 at the fuse's hold": round(vport * 0.5, 2), "C106, C107 just under its trip": round(vport * 1.0, 2),
            "C101 to C105, C201 to C204, C210": behind(15), "C205 to C209": behind(30)}


def results() -> dict:
    lo, hi = 43 * 0.99, 43 * 1.01
    lights = {"least": light(4.4, 2.09, hi, 1.3, 3.3, 1.45), "typical": light(5.0, 1.70, 43, 0.5, 3.45, 1.0),
              "most": light(5.5, 1.48, lo, 0.05, 3.6, 0.65), "weak transistor": light(4.4, 2.09, hi, 1.3, 3.0, 1.45)}
    return {"run_py_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "soft_short_w": soft_shorts(), "light": lights, "film_kohm": film(5.5),
            "plug": {h: {f"{l} uH, {r} ohm, {c} uF": plug(h, l, r, c) for l, r, c in ((0.8, 0.3, 1.0), (1.6, 0.15, 0.7), (0.8, 0.15, 0.7))} for h in ("stop", "status")},
            "plug_stop_2uF": {f"{l} uH, {r} ohm": plug("stop", l, r, 0.7, 2.0) for l, r in ((0.8, 0.3), (0.8, 0.15), (1.6, 0.15))},
            "converter": {"port 5.25 V": converter_at_plug_in(5.25, 30), "port 5.5 V": converter_at_plug_in(5.5, 30),
                          "port 5.25 V, without R206": converter_at_plug_in(5.25, 0.001)},
            "plug_stop_5.5V": plug("stop", 1.6, 0.15, 0.7, 2.0, 5.5),
            "light_on": {f"{v} V, {c} uF, {l} uH": light_on(v, vf, r, l, o, c)
                         for v, vf, r, o in ((4.4, 2.09, hi, 1.45), (5.25, 1.48, lo, 0.2)) for c in (4.8, 2.0) for l in (0.8, 1.6)},
            "receiver": {"least supply": receiver(3.3, 1515, 260, 0.5), "most supply": receiver(3.6, 1485, 0, 0.5), "typical": receiver(3.45, 1500, 5, 0.3)},
            "supplies": {"port 4.4 V": supplies(4.4), "port 4.4 V, one 30 ohm open": supplies(4.4, True)}}


if __name__ == "__main__":
    OUT.write_text(json.dumps(results(), indent=2) + "\n")
    print(OUT.read_text())
