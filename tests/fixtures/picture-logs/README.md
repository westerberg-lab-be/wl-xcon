# Logs written by wl-xarcade's camera program

Written on 2026-12-23 by `kiosk-camera`, built from wl-xarcade `e8e21db`, on its simulated camera (30 pictures a
second, 32 by 24 pixels, scripted to see nobody). One folder a run of the program, as it left it:

| Folder | What was done |
|---|---|
| `stopped/` | stopped after 7 s: one run, its stop line last |
| `lost/` | the camera lost after every 20 pictures: five runs, the last one stopped |
| `killed/` | killed after 7 s: one run, no stop line |
| `renewed/` | built from `840d79f`, and set to end a run 4 s old once nobody was seen for 0.5 s (24 h and 60 s as it ships): two runs, the first ended by that, the second stopped |
| `broken/` | written on 2026-12-25 in the note's format 2: 31 pictures, one of them broken (its line has no number, `complete` 0) |

`tests/test_picture_logs.py` moves their times into its own sessions; nothing else in them is changed.
