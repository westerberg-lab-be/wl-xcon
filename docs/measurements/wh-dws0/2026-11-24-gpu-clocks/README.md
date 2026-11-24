# The GPU's clocks under the drawer's load on wh-dws0 (2026-11-24)

Why build E's headless 120 Hz rehearsals of the desktop proof scattered: an investigation on
wh-dws0, 2026-11-24, about 10:56 to 11:19 CET (the `nvidia-smi` timestamps, wh-dws0's local time),
before the PI's sitting. It is the evidence for pitfall P30, which states the mechanism and quotes
its figures from the files named below. **No number in this README is anything beyond the files in
this folder.**

**Not the proof, and not the screen.** Every run is `offscreen --paced`: no output was scanned out,
nothing was on the panel, and the clocks were **not locked** (no sudo, no GPU setting changed; only
`nvidia-smi --query-gpu` was run). Each draw time is the GPU's own (`gpu_ns`, two
`vkCmdWriteTimestamp` around the dispatch), not light. The `nvidia-smi` samples are 100 ms apart
(50 ms for r4 to r8) and are mostly taken while the GPU is idle, so they lag the clock a draw ran at:
treat the clock bands in `*.bystate.txt` as a coarse proxy.

## On what

- **wh-dws0**: NVIDIA GeForce RTX 4080 SUPER, driver 615.71.09, persistence mode Disabled, maximum
  clocks 3105 MHz graphics and 11501 MHz memory, kernel 7.2.8-200.fc44
  (`driver-docs/gpu-and-host.txt`).
- **The proof tool** `tools/display_proof.py` as at commit `1571c61f` (each `run.json`'s
  `script_sha256`, `923676b9...`), with `tools/display_proof_rig.py`, at 3840 × 2160, a2b10g10r10,
  the pop-out at seed 5 (Task 10's rehearsal command).
- **The display binary**: r1 to r4 and `v500-base` ran the deployed `wlx-display` (`binary_sha256`
  `7fb3e0ba...`); every other run is a scratch variant of the drawer, built from that source by
  `scripts/variant.py` and `scripts/build_variant.sh`, never committed (its own `binary_sha256`).
- `driver-docs/` holds the excerpts of wh-dws0's own `nvidia-smi` manual and driver README that the
  investigation read (for example, `-lgc`: "Requires root").

## What was run

`scripts/run.sh NAME HZ REFRESHES`: `nvidia-smi --query-gpu=timestamp,pstate,clocks.gr,clocks.mem,
power.draw,utilization.gpu,temperature.gpu,clocks.sm,pcie.link.gen.current,clocks_event_reasons.active
--format=csv,nounits -lms 100` in the background (`runs/NAME.smi.csv`), a wall/monotonic anchor
before and after (`runs/NAME.anchor.json`), then `tools/display_proof.py --rig
tools/display_proof_rig.py --refreshes REFRESHES --out runs/NAME-rehearsal --display "offscreen
--paced HZ"` (its stdout in `runs/NAME.out`). `scripts/align.py` placed each refresh's draw on the
samples' clock (`runs/NAME.joined.csv`, `runs/NAME.timeline.txt` in 0.5 s bins);
`scripts/bystate.py` grouped the draws by power state (`runs/NAME.bystate.txt`). `INDEX.txt` gives
every run's headline line.

| runs | display | refreshes asked |
|---|---|---|
| r1 (cold), r2a, r2b (straight after r2a) | `offscreen --paced 120` | 1200 |
| r3 | `offscreen --paced 500` | 5500 |
| r4, r5, r7, r8 | `offscreen --paced 120` | 7200 |
| r6 | `offscreen --paced 120` | 3600 |
| v500-* | `offscreen --paced 500` | 2500 |

## What the files show (quoted)

- **At 120 Hz the GPU steps down.** r1's timeline: P0 at 2610 MHz from 0.0 to 4.0 s, P3 (memory
  5001 MHz) from 5.0 s, P5 (memory 810 MHz) from 8.5 s, the 0.5 s bins' draw p50 rising from 1.769 ms
  to 5.252 ms by 11.5 s, and "pearson r(gpu_ms, 1/clock): 0.931".
- **A 1200-refresh run ends partway down.** r1, r2a and r2b, with nothing changed between them:
  97.776%, 91.501% and 87.609% of frames' work inside 4.17 ms (`INDEX.txt`; each `summary.txt`).
- **A warm GPU does not carry over.** r2b, started straight after r2a, read P8 at 210 MHz in every
  sample before its start (`runs/r2b-warm-120.timeline.txt`, "smi before t0").
- **A long run settles in P8.** r4 (60 s): 6012 refreshes drawn in P8 in the 300-599 MHz band, draw
  p50 8.592 ms (`runs/r4-long-120.bystate.txt`); 16.616% inside 4.17 ms (`INDEX.txt`).
- **At 500 Hz it held P0.** r3 (25 s): P0 at 2715 MHz in every 0.5 s bin from 0.5 s to the run's
  end (the 0.0 s bin read the P8 sample taken just before the switch), and P0 in the samples to 26.8 s,
  then P3 (`runs/r3-500.timeline.txt`). Its draw: p50 1.723 ms, max 1.845 ms (`INDEX.txt`).

## What is not here

Each run folder's `frames.csv`, `refreshes.csv` and `session/` (about 11.4 MB, the per-frame and
per-refresh dumps and the proof's session record) stay in build E's git-ignored ledger,
`.superpowers/sdd/2026-11-20-build-e/gpu-draw-investigation/`, whose own `SHA256SUMS` lists all 415
files. `SHA256SUMS` here holds that file's lines for the 239 committed, unchanged
(`shasum -a 256 -c SHA256SUMS` from this folder). Every refresh's draw time is in `runs/*.joined.csv`.
