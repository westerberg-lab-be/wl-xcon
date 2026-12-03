"""The desktop proof's measurement, `docs/measurements/wh-dws0/2026-11-24-display-proof/` (build E's
Task 10, Step 4): **the files committed are the sittings' own, and their verdict is theirs.** Every
file there is on one of the two sittings' sha256 lists, each made on wh-dws0 the hour it ran, with the
same hash; `tools/display_proof.py`'s summary of the committed proof's own files gives PASS, as the
summary it wrote on wh-dws0 says; and its summary of the second sitting's fallback run (no present
timing) gives what that run's own summary says: no pass mark, reported only. Driver timestamps, not
light.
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
#: The second sitting's (2026-11-24, 16:43 UTC): the fallback, paced by the vblank counter.
FALLBACK = MEASURED / "proof" / "20261124T164402Z" / "proof-120hz-no-present-timing"
LISTS = ("sitting-2026-11-24.sha256", "sitting2-2026-11-24.sha256")


def test_the_committed_sitting_is_the_sittings_own_files():
    """**The measurement folder is what the sittings wrote**: every file in it (but the README and the
    lists themselves) is on one sitting's own sha256 list, made on wh-dws0, with the same hash; the
    proof's run and both of first light's present-timing runs are there whole, and so are the second
    sitting's first light and fallback run, every file on its list."""
    listed = {}
    second = set()
    for name in LISTS:
        for line in (MEASURED / name).read_text().splitlines():
            digest, path = line.split("  ", 1)
            assert path not in listed, f"{path} is on both lists"
            listed[path] = digest
            if name == LISTS[1]:
                second.add(path)
    files = sorted(p.relative_to(MEASURED).as_posix() for p in MEASURED.rglob("*") if p.is_file())
    files = [f for f in files if f not in ("README.md", *LISTS)]
    assert files, "the measurement folder holds no file of the sitting"
    for name in files:
        assert name in listed, f"{name} is not on the sitting's list"
        assert hashlib.sha256((MEASURED / name).read_bytes()).hexdigest() == listed[name], name
    for name in ("frames.csv", "refreshes.csv", "clocks.csv", "run.json", "summary.txt"):
        assert f"proof/20261124T154829Z/proof-120hz-present-timing/{name}" in files, name
    for run in ("20261124T154414Z", "20261124T154805Z"):
        for name in ("display-timing.jsonl", "peer-timing/summary.json", "peer-timing/reports.csv"):
            assert f"first-light/{run}/{name}" in files, (run, name)
    assert len(second) == 30 and second <= set(files), sorted(second - set(files))


def test_the_second_sittings_fallback_files_say_reported_only():
    """**The fallback's verdict is its files'** (the second sitting, 2026-11-24): `summarize` over the
    committed run paced by the vblank counter gives "NO PASS MARK", as its own `summary.txt` says
    (the plan: "reported ... no pass mark"), with what it reports: at least 7200 frames, none late,
    every frame shown at the refresh after its tick, the clocks held, no first pixel known; and both
    runs of that sitting's first light ran, the fallback's with every refresh at the next one."""
    import json

    found = tool.summarize(FALLBACK)
    assert found["verdict"] == "NO PASS MARK" and not found["passed"], found["reasons"]
    assert found["frames"] >= NEEDED and found["late"] == 0 and found["clocks"]["held"] is True
    assert found["shown_next"] == found["frames"] and not found["not_shown_next"]
    written = (FALLBACK / "summary.txt").read_text().splitlines()[0]
    assert written.startswith("NO PASS MARK") and tool.summary_text(found).splitlines()[0] == written
    light = MEASURED / "first-light" / "20261124T164323Z"
    for kind in ("timing", "no-timing"):
        peer = json.loads((light / f"peer-{kind}" / "summary.json").read_text())
        assert peer["late_while_streaming"] == 0 and peer["on_time_not_shown_next_count"] == 0, kind
        assert list(peer["refresh_after_tick"]) == ["1"], kind


def test_the_committed_proofs_files_say_pass():
    """**Its verdict is its files'**: `summarize` over the committed proof's own files gives PASS,
    as its `summary.txt`'s first line, written on wh-dws0, says: at least 7200 frames, none late,
    the share met, every frame reported and shown at the next refresh, the clocks held."""
    found = tool.summarize(PROOF)
    assert found["verdict"] == "PASS", found["reasons"]
    assert found["frames"] >= NEEDED and found["late"] == 0 and found["clocks"]["held"] is True
    written = (PROOF / "summary.txt").read_text().splitlines()[0]
    assert written.startswith("PASS") and tool.summary_text(found).splitlines()[0] == written
