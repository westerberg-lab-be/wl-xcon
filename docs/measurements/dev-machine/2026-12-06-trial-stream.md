# The trial stream's offer: what it costs the trial process at the boundary

> **Not a rig measurement, and not a latency.** The elapsed time `taskd.Session.run` spends in `trialstream.ZmqTrialStream.offer`, once a trial, on the machine below, under whatever else it was doing: a call the operating system set aside counts the time it waited. Nothing here says when a line reaches the live-analysis PC.

**Date:** 2026-12-06.
**Command:** `python tools/measure_trial_stream.py --trials 500 --host-label dev-machine`.
**Code:** `tools/measure_trial_stream.py` and `wl_xcon/trialstream.py` as committed with this document.
**Machine:** macOS-27.3-arm64-arm-64bit-Mach-O, arm64, 14 CPUs (arm).
**Python:** 3.13.9 (CPython).
**pyzmq:** 27.1.0; **libzmq:** 4.3.5; CURVE: True; from `/opt/anaconda3/lib/python3.13/site-packages/zmq`.
**Load:** one-minute load average 17.3 before and 25.6 after (`os.getloadavg`), not controlled: whatever else this host ran ran beside it.

## What was measured

A simulated session of the pop-out search (wl-xtasks `tasks/popout_search.py`, its `training` plan, seed 5) on the simulated eye and the tests' stand-in rig, stopped after 500 trials, unpaced. Each offer timed with `time.perf_counter_ns` around the call, the stream on `tcp://127.0.0.1:0` with `hwm` 1000 and its key (CURVE). Two sessions, one per condition: no reader; one keyed reader on this host, in a process of its own, joined before the session and reading throughout.

| condition | offers | sent / dropped / failed | read by the reader | min (us) | median (us) | p90 (us) | p99 (us) | max (us) |
|---|---|---|---|---|---|---|---|---|
| no reader | 500 | 500 / 0 / 0 |  | 37.3 | 80.1 | 166.3 | 2264.5 | 11868.9 |
| a reading reader | 500 | 500 / 0 / 0 | 500 | 44.0 | 98.9 | 794.4 | 6965.2 | 14172.0 |
