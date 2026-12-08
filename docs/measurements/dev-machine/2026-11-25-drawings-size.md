# The drawings description, again, and `drawings.describe` itself -- on a development machine

> **This is this machine's CPU on one simulator frame and one task; not a rig measurement.** It says
> nothing about the wire, the page, or a rig.

**Verdict: `every-frame`**, as on 2026-11-24
(`2026-11-24-drawings-size.md`): in both setups the description alone is far under 64 KiB and adds
far under 1 ms to the 99th percentile of `link.encode` plus `link.decode` of the pop-out's frame.
Both limits are engineering defaults. **New: `drawings.describe` is timed** (the setting drawings
whole-build review's M7): a session makes the description at a run's first boundary, before trial 0,
and that cost was in no measurement.

**Date:** 2026-11-25, 19:48:51 to 19:48:53 local time (UTC+1), from `summary.txt`.

**Script:** `tools/measure_drawings_size.py` (its `describe` timing committed at `9e2f3d92`), run as
`python3 tools/measure_drawings_size.py --out docs/measurements/dev-machine/2026-11-25-drawings-size`
at `9e2f3d92`. The script as it ran is `2026-11-25-drawings-size/measure_drawings_size.py`; sizes
`sizes.csv`, encode and decode `timings.csv`, describe `describe.csv`.

**What was measured:** as on 2026-11-24 (the wl-xtasks pop-out search, `3de82c2a`, the training plan,
on the simulators, direct view and the stereoscope with half-IPD 1.6 cm and the tests' stand-in
housings; 200 interleaved repeats), and `drawings.describe` of the pop-out, the task, its allocation
and the viewports made once as a session holds them, 200 times a setup, by `time.perf_counter_ns`.
The description now carries the screen's vergence offset (`vergence_half_deg`, M3), 27 bytes more.

**Results** (`summary.txt`):

| setup | description | frame without | frame with | added p99 | describe median | describe p99 |
|---|---|---|---|---|---|---|
| direct | 14968 B | 31945 B | 46912 B | 0.000122 s | 0.0016 s | 0.0019 s |
| stereoscope | 15563 B | 31958 B | 47520 B | 0.000095 s | 0.0016 s | 0.0021 s |

**Host:** macOS-27.2.1-arm64, 14 CPUs, Python 3.13.9; one-minute load average 3.82 before and 3.76
after, right after `2026-11-25-draft-check` in the same quiet minute. Other agents' work was on the
machine.

**Commit and tree:** `9e2f3d92`; `git status --porcelain` is in `summary.txt`.
