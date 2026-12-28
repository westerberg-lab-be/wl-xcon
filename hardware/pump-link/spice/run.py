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
import re
import subprocess
import tempfile
from pathlib import Path

OUT = Path(__file__).with_name("results.json")
RS = {"stop": 47.0, "status": 30.0}                      # each of the two in front of the chip: R103 and R104; R203 and R204
PAIR = {h: r / 2 for h, r in RS.items()}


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
RB P5 RES 100
CB RES 0 2.1u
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


def light_on(vbus: float, vf60: float, r_led: float, uh: float, ohm: float, c106: float, one_open: bool = False) -> dict:
    """The stop light coming on for good, 5 ms, and going off again, behind a cable of `uh` and `ohm` (fuse included), with `c106` uF
    behind R110 (0 = none). The chip draws its most, 18.7 mA, behind R103 and R104 (`one_open`: one of them) with 0.77 uF. The 5 V has 0.1 nF of stray."""
    beta = 1 / (0.048 * (2.5 - 1.45))
    cards = f"""VB PORT 0 {vbus}
LC PORT A1 {uh}u
RC A1 P5 {ohm}
CS P5 0 0.1n
RB P5 RES {100 if c106 else 1e9}
CB RES 0 {c106 or 1e-6}u
RCH P5 CHIP {1.01 * (RS if one_open else PAIR)["stop"]:.5g}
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
    rows = ngspice(cards, "tran 20n 5.2m 0 20n", "v(P5) v(CHIP) v(A)")
    ma = [(t, (p5 - a) / r_led * 1e3) for t, p5, _, a in rows]
    final = next(i for t, i in ma if t > 5.0e-3)
    lit = [(t, p5, chip, i) for (t, p5, chip, _), (_, i) in zip(rows, ma, strict=True) if 101e-6 < t < 5.0e-3]
    dark = [(p5, chip) for t, p5, chip, _ in rows if t < 95e-6 and t > 50e-6]
    return {"ma_final": round(final, 2), "ma_least_after_1us": round(min(v[3] for v in lit), 2), "ma_most": round(max(v[3] for v in lit), 2),
            "v_5v_dark": round(min(v[0] for v in dark), 3), "v_5v_least": round(min(r[1] for r in rows if r[0] > 50e-6), 3), "v_chip_dark": round(min(v[1] for v in dark), 3),
            "v_chip_least": round(min(r[2] for r in rows if r[0] > 50e-6), 3), "v_light_least": round(min(r[3] for r in rows if 101e-6 < r[0] < 5.0e-3), 3),
            "v_5v_most_going_off": round(max(r[1] for r in rows if r[0] > 5.1e-3), 3)}


def film(vbus: float) -> float:
    """The largest resistance of a wet film from 5 V to Q101's gate that lifts it to its least threshold, 0.65 V, in kohm.
    Leakage: U103 without supply 10 uA, the gate 0.1 uA."""
    rows = ngspice(f"V5 V5 0 {vbus}\nRX V5 G 1e6\nRG G 0 4.7k\nIL 0 G 10.1u", "dc RX 1e3 2e5 1e2", "v(G)")
    return round(max(r for r, v in rows if v >= 0.65) / 1e3, 1)


def plug_stop(vport: float, r110: float) -> dict:
    """The stop half plugged into a live port: the highest voltage on its raw 5 V, at the CP2105 and at C106, over 0.8 to 3 uH of cable,
    0.3 to 1.1 uF left of C101, 1.8 to 5.2 uF of C106, and 0.1 to 2 nF of stray on the raw 5 V."""
    top = [0.0, 0.0, 0.0]
    for uh, ohm in ((0.8, 0.3), (0.8, 0.15), (1.6, 0.15), (3.0, 0.1)):
        for left, big in ((0.3, 1.8), (0.77, 2.1), (1.1, 5.2)):
            for stray in (0.1, 2.0):
                rows = ngspice(f"VP PORT 0 PWL(0 0 10n {vport})\nLC PORT A {uh}u\nRL A P5 {ohm}\nCS P5 0 {stray}n\nRCH P5 CHIP {PAIR['stop']}\nCCH CHIP 0 {left}u\n"
                               f"RB P5 RES {r110}\nCB RES 0 {big}u", "tran 2n 60u 0 5n uic", "v(P5) v(CHIP) v(RES)")
                top = [max(a, *(row[i + 1] for row in rows)) for i, a in enumerate(top)]
    return dict(zip(("v_5v", "v_chip", "v_c106"), (round(v, 2) for v in top), strict=True))


def plug_with_one_open(half: str, vport: float, gone: str) -> dict:
    """Plugged into a live port with supply capacitors missing: "one" of the chip's two, "both" (as with a single one that cracked open), or
    the "converter" 's. The clamp is in: 8.5 V at 1 mA, 13.4 V at 1 A (Bourns CDSOD323-T08C). Highest at the raw 5 V, chip, converter."""
    top = [0.0, 0.0, 0.0]
    for uh, ohm in ((0.8, 0.15), (0.8, 0.3), (1.6, 0.15), (3.0, 0.1)):
        for left in (0.3, 0.54, 1.1):
            for stray in (0.1, 2.0):
                chip = {"one": f"{left}u", "both": "20p"}.get(gone, f"{2 * left}u")
                far = "RB P5 X 100\nCB X 0 2u" if half == "stop" else f"RB P5 X 30\nCB X 0 {'20p' if gone == 'converter' else f'{left}u'}"
                rows = ngspice(f"VP PORT 0 PWL(0 0 10n {vport})\nLC PORT A {uh}u\nRL A P5 {ohm}\nCS P5 0 {stray}n\nRCH P5 CHIP {PAIR[half]}\nCCH CHIP 0 {chip}\n{far}\n"
                               "DZ 0 P5 DZ\n.model DZ D(BV=8.5 IBV=1m RS=4)", "tran 1n 40u 0 2n uic", "v(P5) v(CHIP) v(X)")
                top = [max(a, *(row[i + 1] for row in rows)) for i, a in enumerate(top)]
    out = dict(zip(("v_5v", "v_chip", "v_converter"), (round(v, 2) for v in top), strict=True))
    return out if half == "status" else {k: out[k] for k in ("v_5v", "v_chip")}


# D101, D201 at their highest: 13.4 V at 1 A at most, 18.5 V at 17 A typical (Bourns CDSOD323-T08C), the same in both directions
CLAMP = "BC P5 0 I=pwl(V(P5),-32,-50,-18.5,-17,-13.4,-1,-8.5,-1m,-8,0,8,0,8.5,1m,13.4,1,18.5,17,32,50)"


def short_lets_go(half: str, amps: float, caps: int) -> dict:
    """A dead short on the raw 5 V opens while `amps` still flow in 3 uH of cable (negative: ringing back), the port alive or already cut off
    with 0.1 uF left on it, the board's capacitors full or empty, the light on or off. `caps`: how many of the chip's two are whole, 0.54 uF
    each. Least and greatest voltage at each part, and the greatest reverse voltage at the LED."""
    low, high = {}, {}
    for v0 in (0, 5.2):
        for port in ("VP PORT 0 5.25", "CP PORT 0 0.1u IC=0\nDP 0 PORT DS\n.model DS D(IS=1e-9 N=1.2 RS=0.02)"):
            for q101 in (0.05, 1e8) if half == "stop" else (1e8,):
                fuse = 0.15 if half == "stop" else 0.4                        # the least of each
                cards = f"LC PORT A 3u IC={amps}\nRL A P5 {0.1 + fuse}\nCS P5 0 0.1n IC=0\nRCH P5 CHIP {PAIR[half]}\nCCH CHIP 0 {caps * 0.54}u IC={v0}\n{port}\n{CLAMP}\n"
                if half == "stop":
                    cards += (f"RB P5 X 100\nCB X 0 2u IC={v0}\nR109 P5 AN 43\n{led('1', 'AN', 'K', 1.7)}\nCJ AN K 55p IC=0\nDB 0 K DB\n.model DB D(IS=1e-12 RS=0.05)\n"
                              f"CQ K 0 75p IC=0\nRQ K 0 {q101}")
                else:
                    cards += f"RB P5 X 30\nCB X 0 0.54u IC={v0}\nRK K 0 1\nRA AN 0 1"
                rows = ngspice(cards, "tran 2n 40u 0 2n uic", "v(P5) v(CHIP) v(X) v(K) v(AN)")
                seen = {"5v": [r[1] for r in rows], "chip": [r[2] for r in rows]}
                seen |= {"q101": [r[4] for r in rows], "led_reverse": [r[4] - r[5] for r in rows]} if half == "stop" else {"converter": [r[3] for r in rows]}
                for k, v in seen.items():
                    low[k], high[k] = min(low.get(k, 0), *v), max(high.get(k, 0), *v)
    return {k: [round(low[k], 2), round(high[k], 2)] for k in high}


def cable_out(vport: float) -> dict:
    """The plug pulled at the computer's end while the light is on, 3 uH of cable still on the board: the break takes 0.1 us."""
    cards = f"""VB SRC 0 {vport}
SW SRC PORT C 0 BR
.model BR SW(VT=0.5 VH=0.4 RON=0.01 ROFF=1e7)
VC C 0 PULSE(1 0 100u 0.1u 0.1u 1 2)
CP PORT 0 50p
LC PORT A 3u
RL A P5 0.25
CS P5 0 0.1n
RCH P5 CHIP {PAIR['stop']}
CCH CHIP 0 0.54u
ICH CHIP 0 PULSE(18.7m 0 110u 1u 1u 1 2)
RB P5 X 100
CB X 0 2u
R109 P5 AN 43
{led('1', 'AN', 'K', 1.7)}
CJ AN K 55p
RQ K 0 0.05
{CLAMP}"""
    rows = [r for r in ngspice(cards, "tran 5n 200u 0 5n", "v(P5) v(CHIP) v(AN)") if r[0] > 90e-6]
    return {k: [round(min(r[i] for r in rows), 2), round(max(r[i] for r in rows), 2)] for i, k in ((1, "5v"), (2, "chip"), (3, "led_anode"))}


def converter_at_plug_in(vport: float, r206: float) -> dict:
    """The status half plugged into a live port: the highest voltage on its raw 5 V, at the CP2105 and at the TPS60241's input, over
    0.8 to 3 uH of cable, 0.3 to 1.1 uF left of each 1 uF, and 0.1 to 2 nF of stray on the raw 5 V."""
    top = [0.0, 0.0, 0.0]
    for uh, ohm in ((0.8, 0.3), (1.6, 0.15), (3.0, 0.1)):
        for left in (0.3, 0.77, 1.1):
            for stray in (0.1, 2.0):
                rows = ngspice(f"VP PORT 0 PWL(0 0 10n {vport})\nLC PORT A {uh}u\nRL A P5 {ohm}\nCB P5 0 {stray}n\nRCH P5 CHIP {PAIR['status']}\nCCH CHIP 0 {left}u\n"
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


FUSE = {"STOP": (0.50, 1.00, 1.3), "STAT": (0.14, 0.34, 6.5)}       # hold A, trip A, greatest ohm; Bourns MF-MSMF Rev. BE, 23 C


def doubled(case, *args):
    """`case` once more with twice the inductance of every cable, for the lab's common measure of voltage peaks."""
    global ngspice
    plain = ngspice

    def twice(cards, control, vectors):
        return plain(re.sub(r"^(LC \S+ \S+ )([\d.]+)u", lambda m: f"{m[1]}{2 * float(m[2])}u", cards, flags=re.M), control, vectors)
    ngspice = twice
    try:
        return case(*args)
    finally:
        ngspice = plain


def supplies(vport: float, one_open: bool = False) -> dict:
    """The least voltages behind each half's fuse and resistors, everything lit. Chip 18.7 mA; the converter draws twice what it
    gives (doubling) and 0.4 mA; the receiver 10 mA (AV02-0176EN p.26)."""
    chip, conv = 18.7e-3, 2 * 10e-3 + 0.4e-3
    r = {h: 1.01 * v for h, v in (RS if one_open else PAIR).items()}
    v3 = 3.6 / 1485 + 3.6 / 4653                     # R207 lit, RST's pull-up
    stop5 = vport - FUSE["STOP"][2] * (0.051 + chip + 2e-3)
    stat5 = vport - FUSE["STAT"][2] * (chip + v3 + conv)
    return {"v_stop_chip": round(stop5 - r["stop"] * (chip + 2e-3), 2), "v_stat_5v": round(stat5, 2), "v_stat_chip": round(stat5 - r["status"] * (chip + v3), 2),
            "v_stat_pump": round(stat5 - 30.3 * conv, 2), "ma_stat": round((chip + v3 + conv) * 1e3, 1)}


def fault_heat(vport: float = 5.25) -> dict:
    """The most heat, in W, that one faulty part can make for good at 23 C. On the 5 V itself the fuse is all that limits it: its hold and
    trip current, its own resistance left out. Behind a resistor R a soft short makes at most V^2/4R, at half the voltage; a dead
    one makes none, and the resistor V^2/R. A regulator or the converter in between can only take from that."""
    behind = lambda r: round(vport**2 / (4 * 0.99 * r), 2)  # noqa: E731
    return {"D101 at the fuse's hold": round(vport * FUSE["STOP"][0], 2), "D101 just under its trip": round(vport * FUSE["STOP"][1], 2),
            "D201 at the fuse's hold": round(vport * FUSE["STAT"][0], 2), "D201 just under its trip": round(vport * FUSE["STAT"][1], 2),
            "C101 to C105, C111": behind(PAIR["stop"]), "C201 to C204, C210, C211": behind(PAIR["status"]), "C205 to C209": behind(30), "C106": behind(100),
            **{f"{name}, port {v} V": round(v**2 / (0.99 * r), 2) for v in (5.25, 5.5)
               for name, r in (("R103, R104 each, a dead short behind", RS["stop"]), ("R203, R204 each, a dead short behind", RS["status"]), ("R206, a dead short behind", 30), ("R109, LED and transistor shorted", 43))},
            "R110, C106 a dead short": round(vport**2 / 99, 2), "R110, the same at a port of 5.5 V": round(5.5**2 / 99, 2)}


CABLE = 0.5                                              # ohm of cable and contacts, there and back, as wl-xarcade takes it
RESERVE_DB, RECEIVER_DB = 1.2, 2.7                       # what the light may lose from 51 mA: to -22.5 dBm at the pump, with the cord and one coupling at its worst, and to the receiver's own -24


def leaking_clamp(vport: float, amps: float) -> dict:
    """The stop light and the chip's supply, both chip resistors whole, while D101 leaks `amps` for good. The worst corner: the fuse at its 1.3 ohm (one hour
    after a trip; its warming below the trip is not in the sheet and left out), CABLE, the LED at its 2.09 V at 60 mA, R109 1 % high."""
    low, high = 1e-6, 0.12
    for _ in range(60):
        i = (low + high) / 2
        five = vport - (FUSE["STOP"][2] + CABLE) * (amps + i + 20.7e-3)
        vf = 2.09 + 1.8 * 0.025865 * math.log(i / 0.06) + 3.5 * (i - 0.06)
        low, high = (i, high) if five - vf > i * (43 * 1.01 + 0.048) else (low, i)
    return {"ma_lit": round(i * 1e3, 1), "v_5v": round(five, 2), "v_chip": round(five - 1.01 * PAIR["stop"] * 20.7e-3, 2), "a_in_f101": round(amps + i + 20.7e-3, 2)}


def leak_that_takes(vport: float, db: float) -> dict:
    """The leak at which the light has lost `db` from 51 mA (light goes with the current), and what stands then."""
    low, high = 0.0, 2.0
    for _ in range(40):
        a = (low + high) / 2
        low, high = (a, high) if leaking_clamp(vport, a)["ma_lit"] > 51 * 10 ** (-db / 10) else (low, a)
    return {"leak_a": round(a, 2), **leaking_clamp(vport, a)}


def leak_that_starves_the_chip(vport: float) -> dict:
    """The leak at which the chip's 5 V pin gets less than the 3.0 V its regulator is stated for (CP2105 Rev. 1.2, Table 5)."""
    a = next(n / 1000 for n in range(2000) if leaking_clamp(vport, n / 1000)["v_chip"] < 3.0)
    return {"leak_a": round(a, 2), **leaking_clamp(vport, a)}


def results() -> dict:
    lo, hi = 43 * 0.99, 43 * 1.01
    lights = {"least": light(4.4, 2.09, hi, 1.3, 3.3, 1.45), "typical": light(5.0, 1.70, 43, 0.5, 3.45, 1.0),
              "most": light(5.5, 1.48, lo, 0.05, 3.6, 0.65), "weak transistor": light(4.4, 2.09, hi, 1.3, 3.0, 1.45)}
    return {"run_py_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "heat_w": fault_heat(), "light": lights, "film_kohm": film(5.5),
            "plug_stop": {"port 5.25 V": plug_stop(5.25, 100), "port 5.5 V": plug_stop(5.5, 100), "port 5.25 V, without R110": plug_stop(5.25, 0.001)},
            "plug_one_open": {f"{h}, {g} gone, port {v} V": plug_with_one_open(h, v, g) for h, g in
                              (("stop", "one"), ("stop", "both"), ("status", "one"), ("status", "both"), ("status", "converter")) for v in (5.25, 5.5)},
            "short_lets_go": {f"{h}, {a} A, {n} whole": short_lets_go(h, a, n) for h in ("stop", "status") for n in (2, 1) for a in (0.35, 1.5, 2, 5, 15, -1.5)},
            "doubled": {**{f"plug-in, {h}, port {v} V": doubled(f, v, r) for v in (5.25, 5.5) for h, f, r in (("stop", plug_stop, 100), ("status", converter_at_plug_in, 30))},
                        **{f"plug-in, {h}, {g} open, port {v} V": doubled(plug_with_one_open, h, v, g) for v in (5.25, 5.5)
                           for h, g in (("stop", "one"), ("status", "one"), ("status", "converter"))},
                        **{f"cable out, port {v} V": doubled(cable_out, v) for v in (5.25, 5.5)},
                        **{f"short lets go, {h}, {n} whole, {2 * a} A": doubled(short_lets_go, h, 2 * a, n) for h in ("stop", "status") for n in (2, 1) for a in (0.35, 2, 5, 15, -1.5)}},
            "cable_out": {"port 5.25 V": cable_out(5.25), "port 5.5 V": cable_out(5.5)},
            "converter": {"port 5.25 V": converter_at_plug_in(5.25, 30), "port 5.5 V": converter_at_plug_in(5.5, 30),
                          "port 5.25 V, without R206": converter_at_plug_in(5.25, 0.001)},
            "light_on": {f"{v} V, {c} uF, {l} uH, {o} ohm": light_on(v, vf, r, l, o + f, c)
                         for v, vf, r, f in ((4.4, 2.09, hi, 1.3), (5.25, 1.48, lo, 0.05)) for c in (0, 2.1, 5.2) for l, o in ((0.8, 0.15), (3.0, 0.5))},
            "light_on_one_open": {f"4.4 V, 2.1 uF, {l} uH, {o} ohm": light_on(4.4, 2.09, hi, l, o + 1.3, 2.1, True) for l, o in ((0.8, 0.15), (3.0, 0.5))},
            "d101_leaks": {f"{a} A, port {v} V": leaking_clamp(v, a) for v in (5.0, 4.4) for a in (0, 0.5, 0.9)},
            "d101_leak_limits": {f"{what}, port {v} V": leak_that_takes(v, db) for what, db in (("reserve used up", RESERVE_DB), ("receiver unsure", RECEIVER_DB)) for v in (4.4, 5.0)}
            | {f"chip under 3.0 V, port {v} V": leak_that_starves_the_chip(v) for v in (4.4, 5.0)},
            "receiver": {"least supply": receiver(3.3, 1515, 260, 0.5), "most supply": receiver(3.6, 1485, 0, 0.5), "typical": receiver(3.45, 1500, 5, 0.3)},
            "supplies": {"port 4.4 V": supplies(4.4), "port 4.4 V, one open": supplies(4.4, True)}}


if __name__ == "__main__":
    OUT.write_text(json.dumps(results(), indent=2) + "\n")
    print(OUT.read_text())
