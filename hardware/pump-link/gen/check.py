"""KiCad's own checks on the committed files: electrical rules, design rules, the board against the schematic.

    python3 hardware/pump-link/gen/check.py

Exit 1 on anything but the one warning that shows pump-link.kicad_dru was read. Needs KiCad 10.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate import KICAD_CLI, NAME, ROOT, build  # noqa: E402


def main() -> int:
    files, board = build()
    bad = [f"{p.name} is not what generate.py writes" for p, t in files.items() if not p.exists() or p.read_text() != t]
    if json.loads((ROOT / "route.json").read_text())["placed_sha256"] != hashlib.sha256(board.encode()).hexdigest():
        bad.append("the board was routed from another placement: run route.py")
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / NAME
        shutil.copytree(ROOT, d)
        for kind, ext, extra in (("sch", "kicad_sch", []), ("pcb", "kicad_pcb", ["--schematic-parity", "--refill-zones"])):
            out = d / f"{kind}.json"
            subprocess.run([KICAD_CLI, kind, {"sch": "erc", "pcb": "drc"}[kind], "--severity-all", "--format", "json", *extra, "-o", str(out),
                            str(d / f"{NAME}.{ext}")], check=True, capture_output=True)
            r = json.loads(out.read_text())
            found = [v for s in r.get("sheets", []) for v in s["violations"]]
            found += r.get("violations", []) + r.get("unconnected_items", []) + r.get("schematic_parity", [])
            marker = [v for v in found if "in force" in v["description"]]
            if kind == "pcb" and len(marker) != 1:
                bad.append("KiCad did not read the rules file")
            bad += [f"{kind}: {v['type']}: {v['description']} {[i['description'] for i in v['items']]}" for v in found if v not in marker]
    print("\n".join(bad) or "clean: files current, ERC, DRC, board against schematic")
    return int(bool(bad))


if __name__ == "__main__":
    sys.exit(main())
