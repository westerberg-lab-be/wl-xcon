"""`tools/display_proof.py`, the desktop proof's script (build E's Task 10; its design §6 item 4 and
§9.1): **what it reads from its own files decides the proof, and nothing else does.**

The pass mark, verbatim from §9.1: over the pop-out at 120 Hz on `direct`, "**no late frame at all**,
and **each frame's work** -- the rig service's decision, the write to the frame block, and the GPU's
draw -- **measured to fit inside 4.17 ms (the rig's 240 Hz frame) at least 99.9% of the time**". The
2.0 ms share (a 500 Hz frame) is "a stretch target, not a pass mark". Amended by the PI on 2026-11-24:
the run lasts "**At least 60 seconds**" (7200 refreshes at 120 Hz; it was 1200), and with the GPU's
clocks locked ("**Lock the clocks**"), a run whose clocks were not held at the lock being no valid proof,
whatever its numbers.

Everywhere, on synthetic report CSVs written here by their documented columns (never by the tool's own
writer, so a writer and a reader wrong the same way cannot agree): the summary passes only with no late
frame and the share met; the 2.0 ms share is reported and never decides; fewer than 60 s of frames is
no proof, and so is a run that is not `direct` (a headless rehearsal), one without present timing, and
one whose clocks were not held at the lock.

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
#: The proof's least frames since the PI's 2026-11-24 ("At least 60 seconds"): 60 s at 120 Hz.
NEEDED = 7200
#: The clock lock the synthetic runs name, the GPU they sampled, and the sampler's columns.
LOCK = (2715, 2715)
GPU = "NVIDIA GeForce RTX 4080 SUPER"
CLOCK_COLUMNS = ("monotonic_ns", "timestamp", "gpu", "pstate", "graphics_mhz", "memory_mhz")
SAMPLE_NS = 100_000_000


def _held(first_ns: int, last_ns: int) -> list[tuple]:
    """Clock samples every 100 ms from before `first_ns` to after `last_ns`, all at the lock in P0."""
    return [(t, "2026/11/24 12:00:00.000", GPU, "P0", LOCK[0], 11501)
            for t in range(first_ns - SAMPLE_NS // 2, last_ns + SAMPLE_NS, SAMPLE_NS)]


def _write(folder: Path, works: list[int], *, late_at: tuple[int, ...] = (), display: str = "direct",
           present_timing: bool = True, per_trial: int = 300, refresh_mhz: int = 120_000,
           clock_lock=LOCK, clocks=_held) -> Path:
    """**A run's files, as the script documents them**: one frame per entry of `works` (its work in
    ns, a fifth of it the GPU's), `per_trial` frames a trial, each shown at the refresh after the tick
    it was written after, its first pixel known; one idle refresh between trials; a streaming refresh
    flagged late after each frame index in `late_at` (the frame before repeated); and `clocks.csv`,
    `clocks(first frame's start, last frame's write)`'s samples (by default every 100 ms at the lock
    `clock_lock`), or none for `clocks=None`."""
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
    if clocks is not None:
        with open(folder / "clocks.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(CLOCK_COLUMNS)
            w.writerows(clocks(frames[0][3], frames[-1][4]))
    run = {"display": display, "direct": display == "direct", "present_timing_asked": present_timing,
           "refresh_mhz": refresh_mhz, "refreshes_asked": NEEDED, "reports_lost": 0,
           "frames_dropped": 0, "clock_lock": list(clock_lock) if clock_lock else None,
           "mode": {"present_timing": present_timing, "format": "A2B10G10R10_UNORM_PACK32",
                    "bits": 10, "gpu": GPU},
           "formats_offered": ["A2B10G10R10_UNORM_PACK32 SRGB_NONLINEAR"],
           "format_used": "A2B10G10R10_UNORM_PACK32", "warnings": []}
    (folder / "run.json").write_text(json.dumps(run), encoding="utf-8")
    return folder


def _summary(folder: Path) -> tuple[dict, str]:
    found = tool.summarize(folder)
    return found, tool.summary_text(found)


def test_the_summary_passes_only_with_no_late_frame_and_the_share_met(tmp_path):
    """**"passes only with no late frame and each frame's work inside 4.17 ms at least 99.9% of the
    time"** (§9.1): 7200 frames, every one inside 4.17 ms, passes; the same with one late refresh of
    7200 misses, saying so; 99.8% inside (20 of 10 000 over) misses and 99.9% (10 of 10 000) passes;
    at 7200, 7193 inside (99.903%) passes and 7192 (99.889%) misses. The 4.17 ms is the 240 Hz frame,
    1/240 s: a frame of 4 166 666 ns fits and one of 4 166 667 does not (240 × 4 166 667 > 10⁹)."""
    passed, text = _summary(_write(tmp_path / "clean", [QUICK_NS] * NEEDED))
    assert passed["verdict"] == "PASS" and passed["passed"] is True, passed["reasons"]
    assert passed["frames"] == NEEDED and passed["late"] == 0
    assert "PASS" in text.splitlines()[0]

    late, text = _summary(_write(tmp_path / "late", [QUICK_NS] * NEEDED, late_at=(700,)))
    assert late["verdict"] == "MISS" and late["passed"] is False and late["late"] == 1
    assert any("late" in reason for reason in late["reasons"]), late["reasons"]
    assert "MISS" in text.splitlines()[0] and "1 late" in text

    for over, verdict in ((20, "MISS"), (10, "PASS")):
        works = [QUICK_NS] * (10_000 - over) + [SLOW_NS] * over
        found, _ = _summary(_write(tmp_path / f"of10000-{over}", works))
        assert found["verdict"] == verdict, (over, found["share_4_17"], found["reasons"])
        assert found["fits_4_17"] == 10_000 - over
    for over, verdict in ((7, "PASS"), (8, "MISS")):
        works = [QUICK_NS] * (NEEDED - over) + [SLOW_NS] * over
        found, _ = _summary(_write(tmp_path / f"of7200-{over}", works))
        assert found["verdict"] == verdict, (over, found["share_4_17"], found["reasons"])

    edge, _ = _summary(_write(tmp_path / "edge", [QUICK_NS] * (NEEDED - 1) + [4_166_666]))
    assert edge["fits_4_17"] == NEEDED
    past, _ = _summary(_write(tmp_path / "past", [QUICK_NS] * (NEEDED - 8) + [4_166_667] * 8))
    assert past["fits_4_17"] == NEEDED - 8 and past["verdict"] == "MISS"


def test_the_2ms_share_is_reported_and_never_decides(tmp_path):
    """**The 500 Hz stretch** (§9.1: "a stretch target, not a pass mark: missing it does not stop the
    build, but the report says where the time goes"): every frame at 3.0 ms -- inside 4.17 ms, none
    inside 2.0 -- passes, its 2.0 ms share 0 of 7200 reported as the stretch, with where the time
    goes (the rig's part and the GPU's); every frame at 1.2 ms passes too, its share all of them; and
    a run that misses the pass mark misses it whatever its 2.0 ms share."""
    slow, text = _summary(_write(tmp_path / "slow", [MID_NS] * NEEDED))
    assert slow["verdict"] == "PASS" and slow["fits_2_0"] == 0, slow["reasons"]
    stretch = [line for line in text.splitlines() if "2.0 ms" in line]
    assert stretch and any("not a pass mark" in line for line in stretch), text
    assert any(f"0 of {NEEDED}" in line for line in stretch), stretch
    assert "where the time goes" in text and "rig" in text and "GPU" in text
    # What the work leaves out, said beside it (build E's whole-build review, M7).
    assert "the GPU's draw is the GPU's own time for the drawer's compute dispatch alone" in text
    assert "present are not in the work" in text and "work_ns_p50" in text

    quick, _ = _summary(_write(tmp_path / "quick", [QUICK_NS] * NEEDED))
    assert quick["verdict"] == "PASS" and quick["fits_2_0"] == NEEDED

    missed, _ = _summary(_write(tmp_path / "missed", [QUICK_NS] * NEEDED, late_at=(3,)))
    assert missed["fits_2_0"] == NEEDED and missed["verdict"] == "MISS"
    assert not any("2.0" in reason for reason in slow["reasons"] + missed["reasons"])


def test_fewer_than_60_seconds_of_frames_is_no_proof(tmp_path):
    """**"At least 60 seconds"** (the PI, 2026-11-24, amending §6 item 4's "at least 1200
    refreshes"): 7199 clean frames at 120 Hz are no proof, saying how many and that 60 s are needed;
    7200 pass; the old 1200 are no proof now; and at 240 Hz the same 7200 are 30 s, no proof, 14 400
    needed, while at 60 Hz 3600 are 60 s and pass, and a run naming no refresh is held to 120 Hz's.
    **And only `direct` with present timing is the proof**: the same clean 7200 frames from a
    headless rehearsal (`offscreen --paced 120`) say "NOT THE PROOF" in their verdict and in the
    summary's first line, and with `--no-present-timing` they are reported with no pass mark (the
    plan's Step 3: "reported: its late count and the warning, no pass mark")."""
    short, text = _summary(_write(tmp_path / "short", [QUICK_NS] * (NEEDED - 1)))
    assert short["verdict"] == "NO PROOF" and short["passed"] is False
    assert any("7199" in reason and "7200" in reason and "60 s" in reason
               for reason in short["reasons"]), short["reasons"]
    assert "PASS" not in text.splitlines()[0]

    enough, _ = _summary(_write(tmp_path / "enough", [QUICK_NS] * NEEDED))
    assert enough["verdict"] == "PASS" and enough["frames_needed"] == NEEDED

    old, _ = _summary(_write(tmp_path / "old", [QUICK_NS] * 1200))
    assert old["verdict"] == "NO PROOF", old["reasons"]

    fast, _ = _summary(_write(tmp_path / "fast", [QUICK_NS] * NEEDED, refresh_mhz=240_000))
    assert fast["verdict"] == "NO PROOF" and fast["frames_needed"] == 14_400, fast["reasons"]
    slow, _ = _summary(_write(tmp_path / "slow", [QUICK_NS] * 3600, refresh_mhz=60_000))
    assert slow["verdict"] == "PASS" and slow["frames_needed"] == 3600, slow["reasons"]
    unnamed, _ = _summary(_write(tmp_path / "unnamed", [QUICK_NS] * 1200, refresh_mhz=None))
    assert unnamed["verdict"] == "NO PROOF" and unnamed["frames_needed"] == NEEDED
    assert tool.MIN_FRAMES == NEEDED

    headless, text = _summary(_write(tmp_path / "headless", [QUICK_NS] * NEEDED,
                                     display="offscreen --paced 120"))
    assert headless["verdict"] == "NOT THE PROOF" and headless["passed"] is False
    assert "NOT THE PROOF" in text.splitlines()[0] and "rehearsal" in text.splitlines()[0]

    untimed, text = _summary(_write(tmp_path / "untimed", [QUICK_NS] * NEEDED, present_timing=False))
    assert untimed["verdict"] == "NO PASS MARK" and untimed["passed"] is False
    assert "no pass mark" in text.splitlines()[0].lower()


def test_a_run_whose_clocks_were_not_held_at_the_lock_is_no_valid_proof(tmp_path):
    """**"Lock the clocks"** (the PI, 2026-11-24): a proof run whose GPU graphics clock was not held at
    the lock is "not a valid proof, whatever its numbers". A clean run with every sample at the lock
    passes, its second line saying plainly the clocks were HELD, with the P-states seen; one sample
    at 2700 MHz inside the session makes it NO PROOF, its first line saying "not a valid proof" and
    its second NOT HELD, and so it does for a run that would otherwise MISS; samples off the lock
    before the session's first frame and after its last change nothing; no samples at all, no lock
    named, or a 2 s stretch of the session no sample watched are no proof; another GPU's samples are
    not this one's; and a rehearsal says its clocks were not held and stays NOT THE PROOF."""
    held, text = _summary(_write(tmp_path / "held", [QUICK_NS] * NEEDED))
    assert held["verdict"] == "PASS" and held["clocks"]["held"] is True, held["reasons"]
    second = text.splitlines()[1]
    assert second.startswith("clocks: HELD at the lock 2715-2715 MHz") and "P0" in second, second
    assert held["clocks"]["samples"] >= 600

    def one_off(rows_of):
        def clocks(first, last):
            rows = rows_of(first, last)
            t, stamp, gpu, pstate, _, memory = rows[len(rows) // 2]
            rows[len(rows) // 2] = (t, stamp, gpu, pstate, 2700, memory)
            return rows
        return clocks

    off, text = _summary(_write(tmp_path / "off", [QUICK_NS] * NEEDED, clocks=one_off(_held)))
    assert off["verdict"] == "NO PROOF" and off["passed"] is False, off["reasons"]
    assert "not a valid proof" in text.splitlines()[0], text.splitlines()[0]
    assert text.splitlines()[1].startswith("clocks: NOT HELD"), text.splitlines()[1]
    assert any("not a valid proof" in r and "1 of" in r and "2700" in r for r in off["reasons"])

    worse, _ = _summary(_write(tmp_path / "worse", [QUICK_NS] * NEEDED, late_at=(9,),
                               clocks=one_off(_held)))
    assert worse["verdict"] == "NO PROOF", worse["reasons"]

    def idle_around(first, last):
        before = [(first - 3 * SAMPLE_NS, "s", GPU, "P8", 210, 405)]
        after = [(last + 3 * SAMPLE_NS, "s", GPU, "P8", 210, 405)]
        return before + _held(first, last) + after

    around, _ = _summary(_write(tmp_path / "around", [QUICK_NS] * NEEDED, clocks=idle_around))
    assert around["verdict"] == "PASS" and around["clocks"]["pstates"] == {"P0": around["clocks"]["samples"]}

    unsampled, text = _summary(_write(tmp_path / "unsampled", [QUICK_NS] * NEEDED, clocks=None))
    assert unsampled["verdict"] == "NO PROOF" and "not sampled" in text.splitlines()[1]

    unlocked, text = _summary(_write(tmp_path / "unlocked", [QUICK_NS] * NEEDED, clock_lock=None))
    assert unlocked["verdict"] == "NO PROOF" and "no clock lock" in text.splitlines()[1]

    def gap(first, last):
        rows = _held(first, last)
        middle = len(rows) // 2
        return rows[:middle] + rows[middle + 20:]

    gapped, text = _summary(_write(tmp_path / "gapped", [QUICK_NS] * NEEDED, clocks=gap))
    assert gapped["verdict"] == "NO PROOF" and "unwatched" in text.splitlines()[1], text

    def two_gpus(first, last):
        return _held(first, last) + [(t, s, "another GPU", "P8", 210, 405)
                                     for t, s, *_ in _held(first, last)]

    other, _ = _summary(_write(tmp_path / "other", [QUICK_NS] * NEEDED, clocks=two_gpus))
    assert other["verdict"] == "PASS", other["reasons"]

    rehearsal, text = _summary(_write(tmp_path / "rehearsal", [QUICK_NS] * NEEDED,
                                      display="offscreen --paced 120", clock_lock=None))
    assert rehearsal["verdict"] == "NOT THE PROOF" and text.splitlines()[1].startswith("clocks: NOT HELD")

    assert tool._lock("2715,2715") == [2715, 2715] and tool._lock("2715") == [2715, 2715]
    for wrong in ("2730,2715", "0,2715", "fast", "1,2,3"):
        with pytest.raises(Exception, match="clock lock"):
            tool._lock(wrong)


def test_the_clock_samples_are_placed_on_the_monotonic_clock(tmp_path, monkeypatch):
    """`nvidia-smi.csv`'s samples, stamped with the host's local time, are placed on CLOCK_MONOTONIC
    through the anchor taken as the sampler starts (a wrong sign would put them outside the
    session, or a 2 s error two seconds off), and a line that is no sample is left out; with no
    nvidia-smi on the path, nothing is sampled and the run says why."""
    import datetime
    import time

    clocks = object.__new__(tool.Clocks)
    clocks.raw = tmp_path / "nvidia-smi.csv"
    clocks.proc = object()
    wall = int(time.mktime(datetime.datetime(2026, 11, 24, 12, 0, 0).timetuple())) * 1_000_000_000
    clocks.anchor = {"wall_ns": wall, "monotonic_ns": 5_000_000_000}
    clocks.raw.write_text(f"2026/11/24 12:00:02.250, {GPU}, P0, 2715, 11501\n"
                          f"2026/11/24 12:00:02.350, {GPU}, P0, [N/A], 11501\n"
                          f"2026/11/24 12:00:03.000, {GPU}, P8, 210, 405\n", encoding="utf-8")
    clocks.write(tmp_path)
    with open(tmp_path / "clocks.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    assert tuple(rows[0]) == CLOCK_COLUMNS
    assert [(int(r["monotonic_ns"]), r["pstate"], int(r["graphics_mhz"])) for r in rows] == [
        (7_250_000_000, "P0", 2715), (8_000_000_000, "P8", 210)]

    empty, run = tmp_path / "no-tools", tmp_path / "run"
    empty.mkdir()
    run.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    missing = tool.Clocks(run)
    assert missing.proc is None and "nvidia-smi did not start" in missing.note
    missing.stop()
    missing.write(run)
    assert sorted(path.name for path in run.iterdir()) == []


# ---------------------------------------------------------------------------
# The script, end to end, on the headless display (display_gpu: wh-dws0)
# ---------------------------------------------------------------------------


@pytest.mark.display_gpu
def test_the_script_runs_end_to_end_on_the_headless_display_and_says_it_is_no_proof(tmp_path):
    """**The path, not the piece**: `tools/display_proof.py` starts `wlx-display offscreen --paced
    120` itself (64 × 36 px, 4 px patches), runs the pop-out through `taskd.Session` on `display.Display` until 240
    frames, stops the display, and writes `frames.csv`, `refreshes.csv`, `run.json` and
    `summary.txt`, every frame reported, its verdict "NOT THE PROOF" (a rehearsal, and fewer than
    7200), whatever the frames' times; **and the GPU's clocks sampled beside it** (`nvidia-smi`,
    read-only) into `clocks.csv`, samples inside the session, each a P-state and a clock: named a
    lock of 1-99999 MHz, which any reading is inside, its second line says the clocks were HELD."""
    from _demo import XTASKS

    if XTASKS is None:
        pytest.fail("no wl-xtasks checkout holding the pop-out beside this repository")
    out = tmp_path / "proof-rehearsal"
    path = f"/dev/shm/wlx-display-proof-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    done = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "display_proof.py"), "--rig",
         str(ROOT / "tools" / "display_proof_rig.py"), "--refreshes", "240", "--out", str(out),
         "--display", "offscreen --paced 120 --pixels 64,36", "--path", path,
         "--xtasks", str(XTASKS), "--patch-px", "4", "--clock-lock", "1,99999"],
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
        assert run["clock_lock"] == [1, 99999] and run["clocks_note"] is None
        assert found["clocks"]["held"] is True and found["clocks"]["samples"] >= 5, found["clocks"]
        assert all(state.startswith("P") for state in found["clocks"]["pstates"]), found["clocks"]
        assert (out / "summary.txt").read_text().splitlines()[1].startswith("clocks: HELD")
    finally:
        Path(path).unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# A display that dies, and the sampler (XC-574: the sitting of 2026-11-24)
# ---------------------------------------------------------------------------

#: The sentence the display wrote at the sitting when its vblank wait timed out.
DIED = "wlx-display: Vulkan refused waiting for a vblank: TIMEOUT"
#: The start line `direct` printed at the sitting (its fields the tool reads), on the stub's stdout.
START = json.dumps({"region": "/dev/shm/x", "pacing": "vblank counter", "format": "A2B10G10R10_UNORM_PACK32"})


def _script(path: Path, body: str) -> Path:
    """An executable Python script at `path` (this interpreter), so a signal ends it at once."""
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


def _sampler(bin_dir: Path, pid_file: Path) -> None:
    """**A stand-in `nvidia-smi`** on the tool's PATH: as the sampler (`-lms`), it writes its PID,
    then a sample at the lock every 100 ms until it is stopped, as the real one's `-lms 100` does;
    asked once (`display_proof.sh`'s first reading), one sample."""
    _script(bin_dir / "nvidia-smi", f"""import os, sys, time
if "-lms" not in sys.argv:
    print("P0, 2715")
    sys.exit(0)
open({str(pid_file)!r}, "w").write(str(os.getpid()))
while True:
    print(time.strftime("%Y/%m/%d %H:%M:%S.000") + ", GPU, P0, 2715, 11501", flush=True)
    time.sleep(0.1)
""")


def _gone(pid: int, within_s: float = 10.0) -> bool:
    """Whether process `pid` has ended (reaped, by its parent or, orphaned, by init) within `within_s`."""
    import time

    until = time.monotonic() + within_s
    while time.monotonic() < until:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        if sys.platform.startswith("linux"):
            try:
                if Path(f"/proc/{pid}/stat").read_text().split(") ")[1].startswith("Z"):
                    return True
            except (OSError, IndexError):
                return True
        time.sleep(0.05)
    return False


def _pid(path: Path, within_s: float = 30.0) -> int:
    import time

    until = time.monotonic() + within_s
    while time.monotonic() < until:
        if path.is_file() and path.read_text().strip():
            return int(path.read_text())
        time.sleep(0.05)
    raise AssertionError(f"{path} was never written")


def _kill(*pids: int) -> None:
    import signal

    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _proof_command(binary: Path, out: Path, display: str = "direct", **more) -> list[str]:
    from _demo import XTASKS

    if XTASKS is None:
        pytest.fail("no wl-xtasks checkout holding the pop-out beside this repository")
    command = [sys.executable, str(ROOT / "tools" / "display_proof.py"), "--rig",
               str(ROOT / "tools" / "display_proof_rig.py"), "--out", str(out), "--display", display,
               "--binary", str(binary), "--xtasks", str(XTASKS), "--clock-lock", "2715,2715",
               "--path", more.get("path", f"/tmp/wlx-display-proof-{os.getpid()}-{uuid.uuid4().hex[:12]}")]
    return command + list(more.get("extra", ()))


def _env(bin_dir: Path) -> dict:
    return {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}


def test_a_display_that_dies_ends_the_run_as_no_proof_and_stops_the_sampler(tmp_path):
    """**The sitting's display, dying**: a stand-in `wlx-display` that prints its start line, then the
    sitting's own sentence on its stderr, and exits 1. The tool ends by itself (it hung at the sitting
    until it was killed by hand), exits 2, says "the display process exited (exit 1): <its stderr>; no
    proof" on its stderr and as `summary.txt`'s first line, and its stand-in `nvidia-smi` is gone
    afterwards (it went on running at the sitting)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sampler_pid = tmp_path / "sampler.pid"
    _sampler(bin_dir, sampler_pid)
    binary = _script(tmp_path / "wlx-display", f"""import os, sys, time
if sys.argv[1:2] == ["list"]:
    print('{{"gpus": []}}')
    sys.exit(0)
# Dies only once the sampler runs, as at the sitting.
until = time.monotonic() + 30
pid_file = {str(sampler_pid)!r}
while not (os.path.exists(pid_file) and os.path.getsize(pid_file)) and time.monotonic() < until:
    time.sleep(0.02)
print({START!r}, flush=True)
print({DIED!r}, file=sys.stderr, flush=True)
sys.exit(1)
""")
    out = tmp_path / "proof-120hz-no-present-timing"
    done = subprocess.run(_proof_command(binary, out, extra=["--no-present-timing"]),
                          capture_output=True, text=True, timeout=120, cwd=ROOT, env=_env(bin_dir))
    pid = _pid(sampler_pid)
    try:
        said = f"the display process exited (exit 1): {DIED}; no proof"
        assert done.returncode == 2, done.stdout[-2000:] + done.stderr[-4000:]
        assert said in done.stderr, done.stderr[-4000:]
        assert (out / "summary.txt").read_text().splitlines()[0] == f"NO PROOF: {said}"
        assert (out / "display.err").read_text().strip() == DIED
        assert _gone(pid), "the sampler is still running after the tool ended"
    finally:
        _kill(pid)


def test_a_tool_ended_by_sigterm_stops_its_display_and_its_sampler(tmp_path):
    """**However the tool ends**: ended by SIGTERM while it waits for its display's start line (a
    stand-in that prints nothing and sleeps), the tool stops both children, each by its own process,
    exits 2 saying it was ended, and neither child is left running."""
    import signal

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sampler_pid, display_pid = tmp_path / "sampler.pid", tmp_path / "display.pid"
    _sampler(bin_dir, sampler_pid)
    binary = _script(tmp_path / "wlx-display", f"""import os, sys, time
if sys.argv[1:2] == ["list"]:
    print('{{"gpus": []}}')
    sys.exit(0)
open({str(display_pid)!r}, "w").write(str(os.getpid()))
time.sleep(600)
""")
    out = tmp_path / "proof-120hz-present-timing"
    tool_proc = subprocess.Popen(_proof_command(binary, out), stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, cwd=ROOT, env=_env(bin_dir))
    pids = []
    try:
        pids = [_pid(sampler_pid), _pid(display_pid)]
        tool_proc.send_signal(signal.SIGTERM)
        _, err = tool_proc.communicate(timeout=60)
        assert tool_proc.returncode == 2, err[-4000:]
        assert "ended by SIGTERM; no proof" in err, err[-4000:]
        assert _gone(pids[0]), "the sampler is still running after the tool ended"
        assert _gone(pids[1]), "the display is still running after the tool ended"
    finally:
        tool_proc.kill()
        tool_proc.wait()
        _kill(*pids)


@pytest.mark.display
def test_a_tool_killed_outright_takes_its_display_and_its_sampler_with_it(tmp_path):
    """**SIGKILL** (Linux, `PR_SET_PDEATHSIG`): a tool that cannot run its `finally` still leaves no
    child running: the kernel ends each when the tool's process ends."""
    import signal

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sampler_pid, display_pid = tmp_path / "sampler.pid", tmp_path / "display.pid"
    _sampler(bin_dir, sampler_pid)
    binary = _script(tmp_path / "wlx-display", f"""import os, sys, time
if sys.argv[1:2] == ["list"]:
    print('{{"gpus": []}}')
    sys.exit(0)
open({str(display_pid)!r}, "w").write(str(os.getpid()))
time.sleep(600)
""")
    tool_proc = subprocess.Popen(_proof_command(binary, tmp_path / "proof"), stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, cwd=ROOT, env=_env(bin_dir))
    pids = []
    try:
        pids = [_pid(sampler_pid), _pid(display_pid)]
        tool_proc.send_signal(signal.SIGKILL)
        tool_proc.wait(30)
        assert _gone(pids[0]), "the sampler outlived a tool killed outright"
        assert _gone(pids[1]), "the display outlived a tool killed outright"
    finally:
        tool_proc.kill()
        tool_proc.wait()
        _kill(*pids)


@pytest.mark.display_gpu
def test_a_display_that_dies_mid_session_ends_the_run_as_no_proof(tmp_path):
    """**The path the sitting took**: the real `wlx-display offscreen --paced 120` (64 × 36 px),
    killed outright 3 s into the session by a wrapper (the display process the tool started) that
    exits 1 with a sentence 2 s later. The session pauses for its dead display, as it should (build
    E's Task 9); the tool, which waited on that pause for ever at the sitting, sees the display
    process gone at the paused loop's next drain, stops the session, and ends: exit 2, "the display
    process exited (exit 1): ...; no proof"."""
    real = ROOT / "display" / "target" / "release" / "wlx-display"
    binary = _script(tmp_path / "wlx-display", f"""import os, signal, subprocess, sys, time
if sys.argv[1:2] == ["list"]:
    os.execv({str(real)!r}, [{str(real)!r}, *sys.argv[1:]])
child = subprocess.Popen([{str(real)!r}, *sys.argv[1:]])
time.sleep(3)
child.send_signal(signal.SIGKILL)
child.wait()
# Ends 2 s after its display, so the session has paused for it first, as at the sitting.
time.sleep(2)
print("stub: the display was killed 3 s in", file=sys.stderr, flush=True)
sys.exit(1)
""")
    out = tmp_path / "proof-rehearsal"
    path = f"/dev/shm/wlx-display-proof-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    try:
        done = subprocess.run(
            _proof_command(binary, out, display="offscreen --paced 120 --pixels 64,36", path=path,
                           extra=["--patch-px", "4", "--refreshes", "100000", "--clock-lock", "1,99999"]),
            capture_output=True, text=True, timeout=120, cwd=ROOT)
        assert done.returncode == 2, done.stdout[-2000:] + done.stderr[-4000:]
        said = "the display process exited (exit 1): stub: the display was killed 3 s in; no proof"
        assert said in done.stderr, done.stderr[-4000:]
        assert (out / "summary.txt").read_text().startswith("NO PROOF: the display process exited")
        runs = (out / "session").rglob("controls.jsonl")
        assert any('"pause"' in p.read_text() for p in runs), "the session never paused for its display"
    finally:
        Path(path).unlink(missing_ok=True)


@pytest.mark.display_gpu
def test_the_proof_script_ended_by_sigterm_stops_its_tool_and_the_sampler(tmp_path):
    """**`tools/display_proof.sh`, ended mid-run** (SIGTERM, as an SSH session's end or a `kill` by
    its PID): its trap ends the tool by the tool's PID, which stops its display and its sampler; the
    script exits 143 within seconds, not after its run (bash waits for a foreground child before it
    acts on a signal, which is why the tool runs in the background and is waited for)."""
    import signal

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sampler_pid = tmp_path / "sampler.pid"
    _sampler(bin_dir, sampler_pid)
    env = {**_env(bin_dir), "WLX_PROOF_BUILD": str(ROOT), "WLX_PROOF_PY": sys.executable,
           "WLX_PROOF_DISPLAY": "offscreen --paced 120 --pixels 64,36", "WLX_PROOF_NO_TIMING": "",
           "WLX_PROOF_PATCH_PX": "4", "WLX_PROOF_OUT": str(tmp_path / "out")}
    script = subprocess.Popen(["bash", str(ROOT / "tools" / "display_proof.sh")], env=env, cwd=ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    pid = None
    try:
        pid = _pid(sampler_pid, within_s=120)
        script.send_signal(signal.SIGTERM)
        said, _ = script.communicate(timeout=60)
        assert script.returncode == 143, said[-3000:]
        assert _gone(pid), "the sampler is still running after the script ended"
        assert not Path("/dev/shm/wlx-display-proof").exists(), "the display's region was left"
    finally:
        script.kill()
        script.wait()
        if pid is not None:
            _kill(pid)

