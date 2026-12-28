"""Check run.py's voltage peaks: halve the largest time step until they stand still, then again with the routed board's tracks in.

    python3 hardware/pump-link/spice/peaks.py          # needs ngspice; writes peaks.json

Inductance of a track over the ground on the back: 0.2 nH/mm x ln(8h/w + w/4h) (Hammerstad's microstrip, w < h), h = 1.51 mm, w its width.
Of a via: 0.2 nH/mm x h x (ln(4h/d) + 1), h = 1.6 mm, d = 0.3 mm (Johnson and Graham). The ground on the front beside a track is left out, which
makes the figures too high. A ceramic's own 1 nH and 5 mOhm and the chip's 20 pF are assumptions. Lengths: the routed board, as read by KiCad.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from pathlib import Path

import run

OUT = Path(__file__).with_name("peaks.json")


def track(mm: float, w: float) -> float:
    return 0.2 * mm * math.log(8 * 1.51 / w + w / (4 * 1.51))


VIA = 0.2 * 1.6 * (math.log(4 * 1.6 / 0.3) + 1)


def ground(mm: float) -> float:
    """From a pad to the nearest ground via, taken as a 0.4 mm track (a thermal spoke), and through it."""
    return track(mm, 0.4) + VIA


ESL = 1.0
NH = {                                                                    # the longer of the two halves each time
    "raw 5 V, clamp to R103": track(12.0, 0.5),
    "R103 to C101": track(6.0, 0.2),
    "C101 and C111, each to ground": ground(1.0) + ESL,
    "C101 to C111": track(1.6, 0.2),
    "C111 to the chip's pin": track(2.3, 0.2),
    "R110 to C106 and to ground": track(5.9, 0.2) + ground(1.1) + ESL,
    "R206 to C205": track(5.5, 0.2),
    "C205 to ground": ground(1.1) + ESL,
    "C205 to the converter's pin": track(1.9, 0.3),
    "fuse to clamp, and to ground": track(2.1, 1.0) + ground(1.0),
    "raw 5 V to R109 and the LED": track(26.0, 0.5),
}


def with_tracks(cards: str, whole: str) -> str:
    """run.py's circuit with the tracks in. `whole`: which of the chip's two capacitors are there: both, far (C101, C201) or near (C111, C211)."""
    raw, r_far, gnd, far_near, pin, c106, r_conv, conv_gnd, conv_pin, clamp, led = (f"{v:.3g}n" for v in NH.values())
    initial = r"( IC=\S+)?$"

    def chip(m: re.Match) -> str:
        c, ic = float(m[1]), m[2] or ""
        each = c / 2 if whole == "both" else c
        out = [f"LJ1 NR F {r_far}", f"LJ2 F J {far_near}", f"LPIN J CHIP {pin}", f"CPIN CHIP 0 20p{ic}"]
        out += [f"L{n} {at} {n}1 {gnd}\nR{n} {n}1 {n}2 5m\nC{n} {n}2 0 {each}u{ic}" for n, at in (("FAR", "F"), ("NEAR", "J")) if whole in ("both", n.lower())]
        return "\n".join(out)

    def behind(m: re.Match) -> str:                                       # C106, or the converter's C205
        name, node, c, ic = m[1], m[2], m[3], m[4] or ""
        if c in BIG:
            return f"LB {node} B1 {c106}\nRBS B1 B2 5m\n{name} B2 0 {c}{ic}\nCBP {node} 0 20p{ic}"
        return f"LB XC B1 {conv_gnd}\nRBS B1 B2 5m\n{name} B2 0 {c}{ic}\nLXP XC {node} {conv_pin}\nCBP {node} 0 20p{ic}"
    cards, did = re.subn(r"^CCH CHIP 0 ([\d.]+)u" + initial, chip, cards, flags=re.M)
    assert did == 1
    for old, new in ((r"^RCH P5 CHIP (\S+)$", rf"LRAW P5 P5C {raw}\nRCH P5C NR \1"), (r"^(CB|CPU) (RES|X|PUMP) 0 (\S+)" + initial, behind),
                     (r"^(RB|RPU) P5 (X|PUMP) 30$", rf"\1 P5 R2 30\nLR2 R2 XC {r_conv}")):
        cards, did = re.subn(old, new, cards, flags=re.M)
        assert did <= 1
    cards = re.sub(r"^BC P5 0 I=pwl\(V\(P5\)", f"LCL P5 CL {clamp}\nBC CL 0 I=pwl(V(CL)", cards, flags=re.M)
    cards = re.sub(r"^DZ 0 P5 ", f"LCL P5 CL {clamp}\nDZ 0 CL ", cards, flags=re.M)
    return re.sub(r"^R109 P5 AN 43$", f"L109 P5 P109 {led}\nR109 P109 AN 43", cards, flags=re.M)


BIG = {"1.8u", "2.1u", "5.2u", "2u"}                                       # C106; the converter's C205 is 0.3 to 1.1 uF


def once(case, args: tuple, cut: int, whole: str) -> tuple[dict, float]:
    """`case` with its largest step divided by `cut`, and with the tracks in unless `whole` is empty. The figures, and the step in ns."""
    plain, steps = run.ngspice, []

    def finer(cards, control, vectors):
        m = re.fullmatch(r"tran (\S+)n (\S+) 0 (\S+)n( uic)?", control)
        steps.append(float(m[3]) / cut)
        return plain(with_tracks(cards, whole) if whole else cards, f"tran {float(m[1]) / cut}n {m[2]} 0 {steps[-1]}n{m[4] or ''}", vectors)
    run.ngspice = finer
    try:
        return case(*args), max(steps)
    finally:
        run.ngspice = plain


def flat(r: dict) -> dict[str, float]:
    return {f"{k} {'least' if i == 0 else 'most'}" if isinstance(v, list) else k: x for k, v in r.items() for i, x in enumerate(v if isinstance(v, list) else [v])}


def settle(case, args: tuple, whole: str = "") -> dict:
    """Halve the largest step until no figure moves by more than 0.05 V."""
    before, step = once(case, args, 1, whole)
    first, cut = flat(before), 1
    while True:
        cut *= 2
        after, step = once(case, args, cut, whole)
        moved = max(abs(b - a) for a, b in zip(flat(before).values(), flat(after).values(), strict=True))
        if moved <= 0.05 or cut >= 64:
            return {"at_run_pys_step": first, "settled": flat(after), "step_ns": step, "last_move_v": round(moved, 3)}
        before = after


def cases() -> dict:
    out = {}
    for v in (5.25, 5.5):
        out[f"plug-in, stop, {v} V"] = (run.plug_stop, (v, 100), ("both",))
        out[f"plug-in, status, {v} V"] = (run.converter_at_plug_in, (v, 30), ("both",))
        for h in ("stop", "status"):
            out[f"plug-in, {h}, one open, {v} V"] = (run.plug_with_one_open, (h, v, "one"), ("near", "far"))
        out[f"plug-in, status, C205 open, {v} V"] = (run.plug_with_one_open, ("status", v, "converter"), ("both",))
        out[f"cable out, {v} V"] = (run.cable_out, (v,), ("near", "far"))
    for h in ("stop", "status"):
        for a in (0.35, 2, 5, 15, -1.5):
            out[f"short lets go, {h}, {a} A, both whole"] = (run.short_lets_go, (h, a, 2), ("both",))
            out[f"short lets go, {h}, {a} A, one open"] = (run.short_lets_go, (h, a, 1), ("near", "far"))
    return out


def lets_go(half: str, amps: float, ns: float, cut: int, whole: str) -> dict:
    """A dead short on the raw 5 V that opens within `ns` while `amps` flow in 3 uH of cable, the tracks in, everything steady before. The short's
    resistance climbs from 10 mOhm to 1 MOhm evenly on a logarithmic scale; how a real one opens is not known. Greatest and least at each part."""
    caps, start = 2 if whole == "both" else 1, 100
    cards = (f"LC PORT A 3u IC={amps}\nRL A P5 {0.25 if half == 'stop' else 0.5}\nCS P5 0 0.1n IC=0\nVP PORT 0 5.25\nRCH P5 CHIP {run.PAIR[half]}\nCCH CHIP 0 {caps * 0.54}u IC=5.2\n{run.CLAMP}\n"
             f"BS P5 0 I=V(P5)*(time<{start}n ? 100 : (time<{start + ns}n ? 100*exp(-18.42*(time-{start}n)/{ns}n) : 1e-6))\n")
    cards += (f"RB P5 X 100\nCB X 0 2u IC=5.2\nR109 P5 AN 43\n{run.led('1', 'AN', 'K', 1.7)}\nCJ AN K 55p IC=0\nDB 0 K DB\n.model DB D(IS=1e-12 RS=0.05)\n"
              "CQ K 0 75p IC=0\nRQ K 0 1e8" if half == "stop" else "RB P5 X 30\nCB X 0 0.54u IC=5.2\nRK K 0 1\nRA AN 0 1")
    step = 0.5 / cut
    rows = [r for r in run.ngspice(with_tracks(cards, whole), f"tran {step}n 8u 0 {step}n uic", "v(P5) v(CHIP) v(X) v(K) v(AN)") if r[0] > (start - 1) * 1e-9]
    out = {"5v": [r[1] for r in rows], "chip": [r[2] for r in rows]}
    out |= {"q101": [r[4] for r in rows], "led_reverse": [r[4] - r[5] for r in rows]} if half == "stop" else {"converter": [r[3] for r in rows]}
    return {k: [round(min(v), 2), round(max(v), 2)] for k, v in out.items()}


def settle_short(half: str, amps: float, ns: float, whole: str) -> dict:
    cut, before = 1, lets_go(half, amps, ns, 1, whole)
    while True:
        cut *= 2
        after = lets_go(half, amps, ns, cut, whole)
        moved = max(abs(b - a) for a, b in zip(flat(before).values(), flat(after).values(), strict=True))
        if moved <= 0.05 or cut >= 32:
            return {"settled": after, "step_ns": 0.5 / cut, "last_move_v": round(moved, 3)}
        before = after


def results() -> dict:
    made, shorts = {}, {}
    for name, (case, args, whole) in cases().items():
        made[name] = {"without tracks": settle(case, args)}
        if not name.startswith("short"):
            made[name] |= {f"tracks in, {w}": settle(case, args, w) for w in whole}
        print(name, json.dumps(made[name]), flush=True)
    for h in ("stop", "status"):
        for a in (2, 5, 15):
            for ns in (1, 20, 100, 500):
                for w in ("both", "near", "far"):
                    shorts[f"{h}, {a} A, {ns} ns, {w}"] = settle_short(h, a, ns, w)
                    print(h, a, ns, w, json.dumps(shorts[f"{h}, {a} A, {ns} ns, {w}"]), flush=True)
    return {"peaks_py_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "run_py_sha256": hashlib.sha256(Path(run.__file__).read_bytes()).hexdigest(),
            "nh": {k: round(v, 1) for k, v in NH.items()}, "peaks": made, "short_opens": shorts}


if __name__ == "__main__":
    if sys.argv[1:] == ["--quick"]:
        for name in ("plug-in, stop, 5.5 V", "short lets go, status, 2 A, both whole"):
            case, args, whole = cases()[name]
            print(name, once(case, args, 1, ""), once(case, args, 1, whole[0]), once(case, args, 4, whole[0]))
    else:
        OUT.write_text(json.dumps(results(), indent=2) + "\n")
