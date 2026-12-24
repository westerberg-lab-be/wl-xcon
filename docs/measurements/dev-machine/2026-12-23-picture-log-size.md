# The kiosk camera's picture log: bytes a picture, on a development machine

> **Written with wl-xarcade's simulated camera, not a kiosk's.** The sizes don't depend on the machine or the
> camera, except that a line is as long as its numbers. **No time or disk speed was measured.**

**What it answers:** how large a log `picturelog` may have to copy at a kiosk session's close (XC-933), so that its
bound, `picturelog.WORK_S`, can be chosen.

**How:** `kiosk-camera`, built from wl-xarcade `e8e21db`, ran twice at 30 pictures a second on 2026-12-23, once for 67 s
and once for 7 s. `python3 tools/measure_picture_log.py <the two logs>` then read the two files. The shorter one is in
`tests/fixtures/picture-logs/stopped/`.

**Results** (`2026-12-23-picture-log-size.txt`): the longest line was 62 bytes. A run left on is then 0.16 GB a day,
1.12 GB a week and 4.82 GB in 30 days. A line grows by a few bytes as its frame number and its camera's clock grow, so
5 GB is a fairer figure for 30 days.

**The bound chosen from it:** 300 s of work, in which a disk that copies 17 MB/s finishes 5 GB. That such a disk is
slower than any a kiosk will have is an assumption.
