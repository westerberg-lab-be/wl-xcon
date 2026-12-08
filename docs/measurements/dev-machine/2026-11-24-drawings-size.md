# The drawings description -- its size, and what it adds to a telemetry frame, on a development machine

> **This is this machine's CPU on one simulator frame; not a rig measurement.** It says nothing
> about the wire, the page, or a rig.

**Verdict: `every-frame`.** In both setups the description alone is far under 64 KiB (65536 bytes)
and adds far under 1 ms to the 99th percentile of `link.encode` plus `link.decode` of the pop-out's
frame, so by the plan's Call 2 rule the description rides every frame (`Telemetry.drawings`), not
a key and a fetch. Both limits are engineering defaults, not literature numbers.

**Date:** 2026-11-24, 22:50:45 to 22:50:46 local time (UTC+1), from `summary.txt`.

**Script:** `tools/measure_drawings_size.py`, run as
`python3 tools/measure_drawings_size.py --out docs/measurements/dev-machine/2026-11-24-drawings-size`
from this checkout at `beaa3eeb` (the script and its test uncommitted when it ran; the script's
sha256, `91dcff32...`, is in `summary.txt` and is the committed script's). The script as it ran is
`2026-11-24-drawings-size/measure_drawings_size.py`; the sizes are `sizes.csv`, every repeat is
`timings.csv`.

**What was measured:** the wl-xtasks pop-out search (`3de82c2a`, the training plan) on the
simulators, once with the rig's direct view and once with its stereoscope (half-IPD 1.6 cm, the
tests' stand-in housings). Sizes are msgpack bytes of `drawings.describe`'s result alone, of the
frame published at the run's third boundary as `link.encode` writes it, and of the same frame with
the description packed as one more field, `drawings`. Timings are 200 interleaved repeats each of
`decode(encode(frame))` without and with the field (`decode` ignores the extra key by name, so
the "with" decode does unpack the description; the frame decodes to the same frame, which the tool
checks). Timed by `time.perf_counter_ns`; the cyclic collector on. "Added" is the "with" 99th
percentile (nearest rank, rounded up) minus the "without" one.

**Results** (`summary.txt`'s table):

| setup | description | frame without | frame with | p99 without | p99 with | added | size | time |
|---|---|---|---|---|---|---|---|---|
| direct | 14941 B | 31935 B | 46885 B | 0.000682 s | 0.000845 s | 0.000163 s | within | within |
| stereoscope | 15536 B | 31948 B | 47493 B | 0.000522 s | 0.000661 s | 0.000140 s | within | within |

The description is about a quarter of the limit, and it adds roughly half again to the frame's
size (a frame of 31.9 KB becomes 46.9 to 47.5 KB). The time added is about a sixth of the 1 ms
limit.

**Host:** macOS-27.2.1-arm64, 14 CPUs, Python 3.13.9. **Load:** `ps` showed no pytest process when
it ran; the one-minute load average was 3.36 before and (as the tool read it a second later, the
run being about a second long) 3.36 after, down from 19 to 6 over the previous half hour while
waiting for a quieter moment, as the plan's wait rule says. Other agents' work was on the machine.

**Commit and tree:** `beaa3eeb`; `git status --porcelain` is in `summary.txt`.
