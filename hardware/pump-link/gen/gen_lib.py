"""Make lib/pump-link.kicad_sym: four symbols taken unchanged from wl-xarcade's library, and the TPS60241.

    python3 gen_lib.py <wl-xarcade's hardware/lib/wl-xarcade.kicad_sym>

Run once, 2026-12-27, on wl-xarcade's branch board-rev-2 at 2af4c84. The two footprints in lib/pump-link.pretty are
that commit's files, byte for byte. The TPS60241's pins are TI SLVS372C's, section 5 (p.3).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kicad_sch import _find_balanced  # noqa: E402

TAKEN = ("AO3400A", "HFBR-1414TZ", "HFBR-2412TZ", "CP2105")
FONT = "(effects (font (size 1.27 1.27)))"
TPS_PINS = [("6", "VIN", "power_in", -12.7, 5.08, 0), ("2", "EN", "input", -12.7, 2.54, 0), ("4", "GND", "power_in", -12.7, -5.08, 0),
            ("7", "C1+", "passive", -12.7, 0, 0), ("5", "C1-", "passive", -12.7, -2.54, 0),
            ("1", "VOUT", "power_out", 12.7, 5.08, 180), ("8", "C2+", "passive", 12.7, 0, 180), ("3", "C2-", "passive", 12.7, -2.54, 180)]


def tps60241() -> str:
    pins = "\n".join(f'\t\t\t(pin {t} line (at {x} {y} {a}) (length 2.54) (name "{n}" {FONT}) (number "{num}" {FONT}))'
                     for num, n, t, x, y, a in TPS_PINS)
    prop = lambda k, v, y, hide="": f'\t\t(property "{k}" "{v}" (at 0 {y} 0) {FONT[:-1]}{hide}))'  # noqa: E731
    return "\n".join(['\t(symbol "TPS60241DGK"', "\t\t(exclude_from_sim no) (in_bom yes) (on_board yes)", prop("Reference", "U", 10.16),
                      prop("Value", "TPS60241DGK", 7.62), prop("Footprint", "Package_SO:VSSOP-8_3x3mm_P0.65mm", -10.16, " (hide yes)"),
                      prop("Datasheet", "https://www.ti.com/lit/ds/symlink/tps60241.pdf", -12.7, " (hide yes)"),
                      prop("Description", "Buck-boost charge pump, 5 V +-2.5 %, 25 mA", -15.24, " (hide yes)"),
                      '\t\t(symbol "TPS60241DGK_0_1" (rectangle (start -10.16 7.62) (end 10.16 -7.62) (stroke (width 0.254) (type default)) (fill (type background))))',
                      '\t\t(symbol "TPS60241DGK_1_1"', pins, "\t\t)", "\t)"])


def main() -> None:
    src = Path(sys.argv[1]).read_text()
    blocks = ["\t" + _find_balanced(src, src.index(f'(symbol "{name}"')) for name in TAKEN]
    out = Path(__file__).resolve().parents[1] / "lib" / "pump-link.kicad_sym"
    text = '(kicad_symbol_lib\n\t(version 20241209)\n\t(generator "pump_link_gen_lib")\n\t(generator_version "10.0")\n' + "\n".join([*blocks, tps60241()]) + "\n)\n"
    out.write_text(text.replace("wl-xarcade:", "pump-link:"))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
