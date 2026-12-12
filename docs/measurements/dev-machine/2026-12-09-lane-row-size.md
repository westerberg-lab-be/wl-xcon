# A kiosk lane's refused record on the session log: bytes per trial, on a development machine

> **This is the reference touch task on the simulated cage, not a real task's day and not a rig.** A
> trial's row size depends on its task and settings. Sizes do not depend on the machine.

**What it answers:** the kiosk plan's Task 15b (the PI, 2026-12-09, asked in the UI: "Keep going,
rebuild later"). When an animal's own file refuses a row, the animal goes on. The row, and every
later row of that file, is carried on the kiosk's `session.jsonl` as a `lane_row` row until the file
takes them again. This measures how much each trial adds to the session log while that lasts.

**Date:** 2026-12-09, 20:49:38 to 20:49:39 local time (UTC+1), from `summary.txt`.

**Script:** `tools/measure_lane_row_size.py`, run as
`python3 tools/measure_lane_row_size.py --out docs/measurements/dev-machine/2026-12-09-lane-row-size`
on the working tree of the Task 15b commit, before that commit was made (base `10312a60`; the files
it changed are listed in `summary.txt`). The script as it ran is
`2026-12-09-lane-row-size/measure_lane_row_size.py`, and each trial's row is in `rows.csv`.

**What was measured:** a simulated kiosk day through the real `Kiosk` and `Service`
(`tests/_cage.py`), with ab01 and cd02 in lanes. ab01 ran 100 trials and cd02 one after every fifth
of them. The disk refused ab01's files at the record's one open (`record._opened`), as a full disk
would. For each of ab01's trials the script adds up the bytes, newline included, of the `lane_row`
rows that the trial and the boundary after it wrote to `session.jsonl`. It sets these beside the
bytes the same rows take in ab01's own files. A trial's rows are its trial line plus the gap row it
owes when time has passed since its last trial (`record.Gap`), so every trial here has one.

- **trials:** only ab01's `trials.jsonl` refused.
- **all:** every one of ab01's lane files refused (`record.LANE_FILES`).

**Results** (`summary.txt`):

| scenario | lane_row rows per trial (median) | bytes per trial, median | p99 | max | the same rows in the files (median) | total for 100 trials |
|---|---|---|---|---|---|---|
| trials | 2 | 2805 B | 2815 B | 2815 B | 2524 B | 279946 B |
| all | 3 | 3274.5 B | 3289 B | 3289 B | 2849 B | 327076 B |

The p99 is the nearest rank, rounded up. A trial's carried rows take 11% (trials) to 15% (all) more bytes on the
log than in the files: that is the wrapper (`kind`, `at`, `at_local`, `animal`, `file`). With every file refused,
each trial also carries its `trial_starts.jsonl` row. The first trial's numbers are lower, since no
gap row comes before it.

**What this is not:** it measures sizes only. It does not time the hot path. Rows are carried at
boundaries, never in a trial's frames, and the time to write them is not measured here.

**Host:** macOS-27.3-arm64, 14 CPUs, Python 3.13.9.
