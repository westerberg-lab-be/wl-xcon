"""The desktop proof's measurement, `docs/measurements/wh-dws0/2026-11-24-display-proof/` (build E's
Task 10, Step 4): **the files committed are the sitting's own, and their verdict is theirs.** Every
file there is on the sitting's sha256 list, made on wh-dws0 the hour it ran, with the same hash; and
`tools/display_proof.py`'s summary of the committed proof's own files gives PASS, as the summary it
wrote on wh-dws0 says. Driver timestamps, not light.
"""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("wlx_display_proof_m", ROOT / "tools" / "display_proof.py")
tool = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(tool)

#: The proof's least frames since the PI's 2026-11-24 ("At least 60 seconds"): 60 s at 120 Hz.
NEEDED = 7200

MEASURED = ROOT / "docs" / "measurements" / "wh-dws0" / "2026-11-24-display-proof"
PROOF = MEASURED / "proof" / "20261124T154829Z" / "proof-120hz-present-timing"


def test_the_committed_sitting_is_the_sittings_own_files():
    """**The measurement folder is what the sitting wrote**: every file in it (but the README and the
    list itself) is on the sitting's own sha256 list, made on wh-dws0, with the same hash; and the
    proof's run and both of first light's present-timing runs are there whole."""
    listed = {}
    for line in (MEASURED / "sitting-2026-11-24.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        listed[name] = digest
    files = sorted(p.relative_to(MEASURED).as_posix() for p in MEASURED.rglob("*") if p.is_file())
    files = [f for f in files if f not in ("README.md", "sitting-2026-11-24.sha256")]
    assert files, "the measurement folder holds no file of the sitting"
    for name in files:
        assert name in listed, f"{name} is not on the sitting's list"
        assert hashlib.sha256((MEASURED / name).read_bytes()).hexdigest() == listed[name], name
    for name in ("frames.csv", "refreshes.csv", "clocks.csv", "run.json", "summary.txt"):
        assert f"proof/20261124T154829Z/proof-120hz-present-timing/{name}" in files, name
    for run in ("20261124T154414Z", "20261124T154805Z"):
        for name in ("display-timing.jsonl", "peer-timing/summary.json", "peer-timing/reports.csv"):
            assert f"first-light/{run}/{name}" in files, (run, name)


def test_the_committed_proofs_files_say_pass():
    """**Its verdict is its files'**: `summarize` over the committed proof's own files gives PASS,
    as its `summary.txt`'s first line, written on wh-dws0, says: at least 7200 frames, none late,
    the share met, every frame reported and shown at the next refresh, the clocks held."""
    found = tool.summarize(PROOF)
    assert found["verdict"] == "PASS", found["reasons"]
    assert found["frames"] >= NEEDED and found["late"] == 0 and found["clocks"]["held"] is True
    written = (PROOF / "summary.txt").read_text().splitlines()[0]
    assert written.startswith("PASS") and tool.summary_text(found).splitlines()[0] == written
