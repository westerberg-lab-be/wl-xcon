# A kiosk's dose on the disk before its pump is told: what it costs, on a development machine

> **This is a development Mac, not a kiosk's computer.** It says nothing about what a kiosk will take: that
> depends on its disk, its Linux, and a trial running at the same time. On macOS a sync also stops at the
> drive's own cache, so a disk that really writes through may take longer. XC-705 asks for the kiosk's own.

**What it answers:** the kiosk design §5.5a (the PI, 2026-12-13, asked in the UI). A trial's frame hands a
dose over, and a thread writes its line, syncs the file and only then calls the pump. This measures what
the frame spends on the hand-over, and how much later than the hand-over the pump is called.

**Date:** 2026-12-13, 00:59:44 to 01:00:41 local time (UTC+1), from `summary.txt`.

**Script:** `tools/measure_dose_record.py`, run as
`python3 tools/measure_dose_record.py --on <a folder in this worktree> --out docs/measurements/dev-machine/2026-12-13-dose-record`
on the working tree of the commit that adds it, before that commit was made (base `7f320ae8`; the files it
changed are listed in `summary.txt`). The script as it ran is in that folder, and each dose's two times are
in `rows.csv`.

**What was measured:** 1000 doses, one every 0.05 s, through a real `dosing.Recorded` with its thread and the
kiosk's own line (`kiosk._intent`), to a pump that only notes when it was called.

**Results** (`summary.txt`):

| figure | median | 95th percentile | 99th percentile | max |
|---|---|---|---|---|
| hand-over in the frame | 12.4 µs | 17.7 µs | 59.7 µs | 2628.5 µs |
| hand-over to the pump's call | 0.459 ms | 1.901 ms | 5.749 ms | 15.525 ms |

The percentiles are the nearest rank, rounded up. One hand-over in the thousand took 2.6 ms, and why was not
looked into: the computer was busy with other work, its load average about 160 on 14 CPUs as the run ended.

**What this is not:** no trial ran in the program meanwhile, so the figures don't include what the thread and
a trial's drawing cost each other. It's no measurement of when water leaves the spout.

**Host:** macOS-27.3-arm64, 14 CPUs, Python 3.13.9.
