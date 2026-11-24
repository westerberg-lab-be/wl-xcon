"""`tools/display_proof.py`, the desktop proof's script (build E's Task 10; its design §6 item 4 and
§9.1): **what it reads from its own files decides the proof, and nothing else does.**

The pass mark, verbatim from §9.1: over at least 1200 refreshes of the pop-out at 120 Hz on `direct`,
"**no late frame at all**, and **each frame's work** -- the rig service's decision, the write to the
frame block, and the GPU's draw -- **measured to fit inside 4.17 ms (the rig's 240 Hz frame) at least
99.9% of the time**". The 2.0 ms share (a 500 Hz frame) is "a stretch target, not a pass mark".

Everywhere, on synthetic report CSVs written here by their documented columns (never by the tool's own
writer, so a writer and a reader wrong the same way cannot agree): the summary passes only with no late
frame and the share met; the 2.0 ms share is reported and never decides; fewer than 1200 frames is no
proof, and so is a run that is not `direct` (a headless rehearsal) or one without present timing.

On wh-dws0 (`display_gpu`): the script itself, end to end, on `wlx-display offscreen --paced`, writes
its files and labels them a rehearsal, never the proof. No number here is a measurement: the timings
are what the script exists to find out, committed under `docs/measurements/wh-dws0/` with it.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("wlx_display_proof", ROOT / "tools" / "display_proof.py")
tool = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(tool)

#: The report ring's flags (ADR-0013), as the display writes them: written here as numbers, so a
#: tool that read another bit would disagree with these files.
LATE, IDLE = 1 << 0, 1 << 4
#: The columns the script documents for its two CSVs.
FRAME_COLUMNS = ("trial", "frame", "kind", "start_ns", "written_ns", "rig_ns", "tick_before",
                 "reported", "refresh", "report_tick", "gpu_ns", "work_ns", "first_pixel_ns",
                 "shown_next")
REFRESH_COLUMNS = ("refresh", "tick", "frame", "generation", "first_pixel_ns", "gpu_ns", "flags")
PERIOD_NS = 8_333_333
#: A frame's work well inside 2.0 ms, and one inside 4.17 ms but not 2.0, and one past 4.17 ms.
QUICK_NS, MID_NS, SLOW_NS = 1_200_000, 3_000_000, 4_500_000


def _write(folder: Path, works: list[int], *, late_at: tuple[int, ...] = (), display: str = "direct",
           present_timing: bool = True, per_trial: int = 300) -> Path:
    """**A run's files, as the script documents them**: one frame per entry of `works` (its work in
    ns, a fifth of it the GPU's), `per_trial` frames a trial, each shown at the refresh after the tick
    it was written after, its first pixel known; one idle refresh between trials; and a streaming
    refresh flagged late after each frame index in `late_at` (the frame before repeated)."""
    folder.mkdir(parents=True, exist_ok=True)
    frames, refreshes = [], []
    tick = 100
    t = 10_000_000_000
    for i, work in enumerate(works):
        trial, frame = divmod(i, per_trial)
        trial, frame = trial + 1, frame + 1
        if frame == 1 and i:
            refreshes.append((tick + 1, tick, 0, 0, t + PERIOD_NS, 400_000, IDLE))
            tick += 1
        gpu = work // 5
        rig = work - gpu
        start = t
        written = start + rig
        first_pixel = start + PERIOD_NS + PERIOD_NS // 2
        kind = "first" if frame == 1 else ("onset" if frame % 100 == 50 else "steady")
        frames.append((trial, frame, kind, start, written, rig, -1 if frame == 1 else tick, 1,
                       tick + 1, tick, gpu, work, first_pixel, 1))
        refreshes.append((tick + 1, tick, frame, trial, first_pixel, gpu, 0))
        tick += 1
        t += PERIOD_NS
        if i in late_at:
            refreshes.append((tick + 1, tick, frame, trial, t + PERIOD_NS, gpu, LATE))
            tick += 1
            t += PERIOD_NS
    with open(folder / "frames.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(FRAME_COLUMNS)
        w.writerows(frames)
    with open(folder / "refreshes.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(REFRESH_COLUMNS)
        w.writerows(refreshes)
    run = {"display": display, "direct": display == "direct", "present_timing_asked": present_timing,
           "refresh_mhz": 120_000, "refreshes_asked": 1200, "reports_lost": 0, "frames_dropped": 0,
           "mode": {"present_timing": present_timing, "format": "A2B10G10R10_UNORM_PACK32",
                    "bits": 10},
           "formats_offered": ["A2B10G10R10_UNORM_PACK32 SRGB_NONLINEAR"],
           "format_used": "A2B10G10R10_UNORM_PACK32", "warnings": []}
    (folder / "run.json").write_text(json.dumps(run), encoding="utf-8")
    return folder


def _summary(folder: Path) -> tuple[dict, str]:
    found = tool.summarize(folder)
    return found, tool.summary_text(found)


def test_the_summary_passes_only_with_no_late_frame_and_the_share_met(tmp_path):
    """**"passes only with no late frame and each frame's work inside 4.17 ms at least 99.9% of the
    time"** (§9.1): 1200 frames, every one inside 4.17 ms, passes; the same with one late refresh of
    1200 misses, saying so; 99.8% inside (4 of 2000 over) misses and 99.9% (2 of 2000) passes; at 1200,
    1199 inside (99.92%) passes and 1198 (99.83%) misses. The 4.17 ms is the 240 Hz frame, 1/240 s:
    a frame of 4 166 666 ns fits and one of 4 166 667 does not (240 × 4 166 667 > 10⁹)."""
    passed, text = _summary(_write(tmp_path / "clean", [QUICK_NS] * 1200))
    assert passed["verdict"] == "PASS" and passed["passed"] is True, passed["reasons"]
    assert passed["frames"] == 1200 and passed["late"] == 0
    assert "PASS" in text.splitlines()[0]

    late, text = _summary(_write(tmp_path / "late", [QUICK_NS] * 1200, late_at=(700,)))
    assert late["verdict"] == "MISS" and late["passed"] is False and late["late"] == 1
    assert any("late" in reason for reason in late["reasons"]), late["reasons"]
    assert "MISS" in text.splitlines()[0] and "1 late" in text

    for over, verdict in ((4, "MISS"), (2, "PASS")):
        works = [QUICK_NS] * (2000 - over) + [SLOW_NS] * over
        found, _ = _summary(_write(tmp_path / f"of2000-{over}", works))
        assert found["verdict"] == verdict, (over, found["share_4_17"], found["reasons"])
        assert found["fits_4_17"] == 2000 - over
    for over, verdict in ((1, "PASS"), (2, "MISS")):
        works = [QUICK_NS] * (1200 - over) + [SLOW_NS] * over
        found, _ = _summary(_write(tmp_path / f"of1200-{over}", works))
        assert found["verdict"] == verdict, (over, found["share_4_17"], found["reasons"])

    edge, _ = _summary(_write(tmp_path / "edge", [QUICK_NS] * 1199 + [4_166_666]))
    assert edge["fits_4_17"] == 1200
    past, _ = _summary(_write(tmp_path / "past", [QUICK_NS] * 1198 + [4_166_667] * 2))
    assert past["fits_4_17"] == 1198 and past["verdict"] == "MISS"


def test_the_2ms_share_is_reported_and_never_decides(tmp_path):
    """**The 500 Hz stretch** (§9.1: "a stretch target, not a pass mark: missing it does not stop the
    build, but the report says where the time goes"): every frame at 3.0 ms -- inside 4.17 ms, none
    inside 2.0 -- passes, its 2.0 ms share 0 of 1200 reported as the stretch, with where the time
    goes (the rig's part and the GPU's); every frame at 1.2 ms passes too, its share all of them; and
    a run that misses the pass mark misses it whatever its 2.0 ms share."""
    slow, text = _summary(_write(tmp_path / "slow", [MID_NS] * 1200))
    assert slow["verdict"] == "PASS" and slow["fits_2_0"] == 0, slow["reasons"]
    stretch = [line for line in text.splitlines() if "2.0 ms" in line]
    assert stretch and any("not a pass mark" in line for line in stretch), text
    assert any("0 of 1200" in line for line in stretch), stretch
    assert "where the time goes" in text and "rig" in text and "GPU" in text

    quick, _ = _summary(_write(tmp_path / "quick", [QUICK_NS] * 1200))
    assert quick["verdict"] == "PASS" and quick["fits_2_0"] == 1200

    missed, _ = _summary(_write(tmp_path / "missed", [QUICK_NS] * 1200, late_at=(3,)))
    assert missed["fits_2_0"] == 1200 and missed["verdict"] == "MISS"
    assert not any("2.0" in reason for reason in slow["reasons"] + missed["reasons"])


def test_fewer_than_1200_refreshes_is_no_proof(tmp_path):
    """**"at least 1200 refreshes"** (§6 item 4): 1199 clean frames are no proof, saying how many;
    1200 pass. **And only `direct` with present timing is the proof**: the same clean 1200 frames from
    a headless rehearsal (`offscreen --paced 120`) say "NOT THE PROOF" in their verdict and in the
    summary's first line, and with `--no-present-timing` they are reported with no pass mark (the
    plan's Step 3: "reported: its late count and the warning, no pass mark")."""
    short, text = _summary(_write(tmp_path / "short", [QUICK_NS] * 1199))
    assert short["verdict"] == "NO PROOF" and short["passed"] is False
    assert any("1199" in reason and "1200" in reason for reason in short["reasons"]), short["reasons"]
    assert "PASS" not in text.splitlines()[0]

    enough, _ = _summary(_write(tmp_path / "enough", [QUICK_NS] * 1200))
    assert enough["verdict"] == "PASS"

    headless, text = _summary(_write(tmp_path / "headless", [QUICK_NS] * 1200,
                                     display="offscreen --paced 120"))
    assert headless["verdict"] == "NOT THE PROOF" and headless["passed"] is False
    assert "NOT THE PROOF" in text.splitlines()[0] and "rehearsal" in text.splitlines()[0]

    untimed, text = _summary(_write(tmp_path / "untimed", [QUICK_NS] * 1200, present_timing=False))
    assert untimed["verdict"] == "NO PASS MARK" and untimed["passed"] is False
    assert "no pass mark" in text.splitlines()[0].lower()


# ---------------------------------------------------------------------------
# The script, end to end, on the headless display (display_gpu: wh-dws0)
# ---------------------------------------------------------------------------


@pytest.mark.display_gpu
def test_the_script_runs_end_to_end_on_the_headless_display_and_says_it_is_no_proof(tmp_path):
    """**The path, not the piece**: `tools/display_proof.py` starts `wlx-display offscreen --paced
    120` itself (64 × 36 px, 4 px patches), runs the pop-out through `taskd.Session` on `display.Display` until 240
    frames, stops the display, and writes `frames.csv`, `refreshes.csv`, `run.json` and
    `summary.txt`, every frame reported, its verdict "NOT THE PROOF" (a rehearsal, and fewer than
    1200), whatever the frames' times."""
    from _demo import XTASKS

    if XTASKS is None:
        pytest.fail("no wl-xtasks checkout holding the pop-out beside this repository")
    out = tmp_path / "proof-rehearsal"
    path = f"/dev/shm/wlx-display-proof-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    done = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "display_proof.py"), "--rig",
         str(ROOT / "tools" / "display_proof_rig.py"), "--refreshes", "240", "--out", str(out),
         "--display", "offscreen --paced 120 --pixels 64,36", "--path", path,
         "--xtasks", str(XTASKS), "--patch-px", "4"],
        capture_output=True, text=True, timeout=300, cwd=ROOT)
    try:
        assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-4000:]
        for name in ("frames.csv", "refreshes.csv", "run.json", "summary.txt", "display.err",
                     "display.jsonl"):
            assert (out / name).is_file(), name
        found = tool.summarize(out)
        assert found["verdict"] == "NOT THE PROOF", found["reasons"]
        assert found["frames"] >= 240 and found["unreported"] == 0 and found["lost"] == 0, found
        first = (out / "summary.txt").read_text().splitlines()[0]
        assert "NOT THE PROOF" in first and "rehearsal" in first
        run = json.loads((out / "run.json").read_text())
        assert run["direct"] is False and run["refresh_mhz"] == 120_000 and run["seed"] is not None
        with open(out / "frames.csv") as f:
            rows = list(csv.DictReader(f))
        assert tuple(rows[0]) == FRAME_COLUMNS
        assert {row["kind"] for row in rows} >= {"first", "onset", "steady"}
    finally:
        Path(path).unlink(missing_ok=True)
