# The trial stream's offer: what it costs the trial process at the boundary

> **Not a rig measurement, and not a latency.** The elapsed time `taskd.Session.run` spends in `trialstream.ZmqTrialStream.offer`, once a trial, on the machine below, under whatever else it was doing: a call the operating system set aside counts the time it waited. Nothing here says when a line reaches the live-analysis PC.

**Date:** 2026-12-06.
**Command:** `python tools/measure_trial_stream.py --trials 500 --host-label dev-machine`.
**Code:** `tools/measure_trial_stream.py` and `wl_xcon/trialstream.py` as committed with this document.
**Machine:** macOS-27.3-arm64-arm-64bit-Mach-O, arm64, 14 CPUs (arm).
**Python:** 3.13.9 (CPython).
**pyzmq:** 27.1.0; **libzmq:** 4.3.5; CURVE: True; from `/opt/anaconda3/lib/python3.13/site-packages/zmq`.
**Load:** one-minute load average 12.9 before and 12.6 after (`os.getloadavg`), not controlled: whatever else this host ran ran beside it.

## What was measured

A simulated session of the pop-out search (wl-xtasks `tasks/popout_search.py`, its `training` plan, seed 5) on the simulated eye and the tests' stand-in rig, stopped after 500 trials, unpaced. Each offer timed with `time.perf_counter_ns` around the call, the stream on `tcp://127.0.0.1:0` with `hwm` 1000, served with the rig's key and listing one reader (CURVE). `offer` sends on the stream's in-process PUSH; its PUB runs on a relay thread (`zmq.proxy`), with `MAXMSGSIZE` 1024, `HANDSHAKE_IVL` 2000 ms and heartbeats every 2000 ms (timeout 10000 ms). Two sessions, one per condition: no reader; one listed reader on this host, in a process of its own, joined before the session and reading throughout. What reaches the reader, and when, is not measured.

| condition | offers | sent / dropped / failed | read by the reader | min (us) | median (us) | p90 (us) | p99 (us) | max (us) |
|---|---|---|---|---|---|---|---|---|
| no reader | 500 | 500 / 0 / 0 |  | 33.5 | 60.0 | 78.8 | 155.4 | 249.2 |
| a reading reader | 500 | 500 / 0 / 0 | 500 | 37.2 | 60.3 | 77.1 | 126.2 | 16091.1 |
