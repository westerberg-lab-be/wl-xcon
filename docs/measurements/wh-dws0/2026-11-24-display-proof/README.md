# The desktop proof and first light on wh-dws0 (2026-11-24)

Build E's display process, `wlx-display direct`, on the screen for the first time: first light
(Task 8, Step 5) and the desktop proof at 120 Hz (Task 10, Step 3; the design's §6 item 4 and §9.1),
at the PI's sitting of 2026-11-24, from 15:42 UTC (the folders are named by their start, UTC). **The proof passed.** The fallback without
present timing (`--no-present-timing`) failed in both runs that tried it; see below.

**Driver timestamps, not light.** Every first-pixel time here is the NVIDIA driver's report of when
the frame's first pixel left the GPU, not when the panel lit; no photodiode was connected. **No
number in this README is anything beyond the files in this folder**; each is quoted from the file
named.

## On what

- **wh-dws0**, the PI's desktop: NVIDIA GeForce RTX 4080 SUPER, driver 615.71.09 (Vulkan's packed
  `driver_version` 2580660800, as the files print it, XC-571), Vulkan 1.4.351, Fedora 44.
- **The Samsung Odyssey G8 on DP-0**, the PI's desktop monitor, at 3840 × 2160 and 120.000 Hz,
  format `A2B10G10R10_UNORM_PACK32` (10 bits, no dither), copied from the drawer's image (no blit).
  **Not the rig's panel**: the ASUS PG27UCDM at 240 Hz waits for the January rig (XC-564).
- `direct`: a display-plane surface through `VK_KHR_display`, no compositor, FIFO, 2 images,
  paced by `VK_EXT_present_timing` (absolute target times, the SWAPCHAIN_LOCAL time domain calibrated
  to CLOCK_MONOTONIC) — each run's `display.jsonl` first line.
- The build at commit `a32a927c` (`run.json`'s `commit`, `script_sha256`, `rig_sha256` and
  `binary_sha256`; first light used the same copy of the build, rsynced to `~/wl-build-e/wl-xcon`
  before the sitting, and records no commit itself).

## The GPU's clocks: locked (the PI's decision)

The PI, 2026-11-24 in the UI, "**Lock the clocks**": before the runs he typed
`sudo nvidia-smi -lgc 2715,2715` (graphics clock 2715 MHz, min = max), and `sudo nvidia-smi -rgc`
after them. Without a lock the driver steps a lightly loaded GPU down from P0 within seconds, and the
draw slows with it (pitfall P30). The proof sampled the clocks read-only beside the run
(`nvidia-smi --query-gpu=timestamp,name,pstate,clocks.gr,clocks.mem --format=csv,noheader,nounits
-lms 100`, `nvidia-smi.csv`, placed on CLOCK_MONOTONIC in `clocks.csv`). `summary.txt`: "clocks:
HELD at the lock 2715-2715 MHz; 610 samples over the session ... graphics 2715-2715 MHz, memory
810-11501 MHz, P-states P0 76, P3 514, P5 20": the lock held the graphics clock only; the P-state and
the memory clock still moved. First light sampled no clocks.

## How the sitting ran: remotely

The PI was not at the console. He typed each command in his own terminal as one `ssh -t wh-dws0
'...'` (sudo asking for his password); the controller ran the scripts over `ssh -o BatchMode=yes`
(display/RUN-ME.txt now holds the steps, in order):

1. He stopped the login screen and locked the clocks (`sudo systemctl stop plasmalogin && sudo
   nvidia-smi -lgc 2715,2715`).
2. First light was refused, "cannot take the display: vkCreateSwapchainKHR:
   ERROR_INITIALIZATION_FAILED" (`first-light/20261124T154200Z/`, not committed: refusals only),
   because the cards' device nodes (`/dev/dri/card0`, `card1`: root:video 0660) give the seat's own
   login an ACL and an SSH login none (pitfall P33, XC-575). He gave the SSH user an ACL on both
   cards (`sudo setfacl -m u:...:rw /dev/dri/card0 /dev/dri/card1`).
3. One run then took the output (`first-light/20261124T154414Z/`, present timing); taking it removed
   card1's ACL entry, so the next was refused again (that folder's no-present-timing run and
   `20261124T154522Z/`, not committed). He added the user to the `video` group for the sitting
   (`sudo usermod -aG video ...`); the next SSH login had it.
4. First light again (`first-light/20261124T154805Z/`), then the proof (`proof/20261124T154829Z/`).
5. Afterwards he undid all of it: left the `video` group, removed the ACL entries, reset the clocks
   (`nvidia-smi -rgc`) and started the login screen again; the controller checked each.

## The commands

First light (the controller, over SSH): `bash ~/wl-build-e/wl-xcon/tools/display_first_light.sh`,
two runs of `wlx-display direct --seconds 10 --path /dev/shm/wlx-display-first-light`, the first paced
by present timing, the second with `--no-present-timing`, each with the test peer
`tools/display_first_light.py` streaming a gray screen and a drifting grating.

The proof: `WLX_PROOF_COMMIT=a32a927c bash ~/wl-build-e/wl-xcon/tools/display_proof.sh`, whose first
run is

```
tools/display_proof.py --rig tools/display_proof_rig.py --refreshes 7200 --clock-lock 2715,2715 \
  --out .../proof-120hz-present-timing --display direct --seconds 150 --path /dev/shm/wlx-display-proof
```

starting `wlx-display direct --seconds 150 --path /dev/shm/wlx-display-proof` itself and playing the
pop-out (wl-xtasks `tasks/popout_search.py`, plan `training`, the simulated eye's seed 5) through
`taskd.Session` on `display.Display` until at least 7200 frames; the second adds
`--no-present-timing`.

## What the files say

**The proof** (`proof/20261124T154829Z/proof-120hz-present-timing/summary.txt`, first line):
"PASS: the desktop proof on `wlx-display direct` at 120 Hz: 7294 frames, 0 late, 7294 of 7294 frames'
work inside 4.17 ms (100.000%)". The pass mark (§9.1, amended by the PI 2026-11-24, "At least 60
seconds"): at least 7200 frames, none late, at least 99.9% of frames' work (the rig's decision and
write plus the GPU's draw) inside 4.17 ms, the clocks held at the lock, every frame reported and
shown at the refresh after its tick: "7294 of 7294; exceptions: none". The same file gives the work's
spread (p50 0.857 ms, max 1.391 ms; the rig's part p50 0.056 ms, the GPU's draw p50 0.802 ms) and the
decision to first pixel out (from the frame block written, p50 8.259 ms).

**The 2.0 ms share is a stretch report, not a pass mark** (a 500 Hz frame; §9.1, "reported, not a
pass mark"): `summary.txt`, "inside 2.0 ms (1/500 s; the stretch, reported, not a pass mark): 7294 of
7294 (100.000%)"; no frame was over it, so its "where the time goes" lists none. It decides nothing,
and it is not a claim about 500 Hz: nothing here ran at 500 Hz.

**First light, present timing, twice** (`first-light/20261124T154414Z/` and `20261124T154805Z/`,
`peer-timing/summary.json`): each 1199 ticks answered, all written in time, 1200 reports read, none
lost, none late while streaming, every on-time frame shown at the next refresh
(`on_time_not_shown_next_count` 0, `refresh_after_tick` {"1": 1200}), and 1200 of 1200 first pixels
known; their gaps median 8333344 ns, max 8334442 and 8334407 ns, none over 1.5 periods. Each
`display-timing.jsonl`'s last line is the display's own count (`late` 0, `shown_at_another_refresh`
0, `steady_allocations` 0).

**The fallback failed, twice.** Both runs paced by the vblank counter (`VK_EXT_display_control`,
`--no-present-timing`) took the output, printed their start line (`"pacing": "vblank counter"`), and
ended with "wlx-display: Vulkan refused waiting for a vblank: TIMEOUT"
(`first-light/20261124T154805Z/display-no-timing.err`,
`proof/20261124T154829Z/proof-120hz-no-present-timing/display.err`). Kept here: those two
`display.err` and their start lines, and the proof run's `.out`/`.err`. **Left out**, as they hold
nothing of the display: first light's peer files for that run (it answered no tick), and the proof
run's `nvidia-smi.csv` (samples from its start until the tool was killed by hand, below), its `list.json`
(identical to the passing run's) and its session record (a session opened and paused for its
display, no trial). The tool itself then hung: its session paused for a display that never came
back, and it was killed by hand, its `nvidia-smi` sampler too (XC-574, fixed by build E's Task 10c).
The cause of the timeout and its fix are in `display/wlx-display/src/direct.rs` (`VblankWarmUp`): the
vblank path waited for a vblank before presenting any image; whether that was the cause waits for
the next sitting's rerun (display/RUN-ME.txt).

## The files and their hashes

`sitting-2026-11-24.sha256` is the sitting's own list (72 files, made on wh-dws0 and checked on the
Mac the same hour); every file committed here is on it with the same hash (39 files; `shasum -a 256
-c` over those lines), and `tests/test_display_proof_tool.py` holds this folder to it and to its
verdict. The first-light folders keep their own `SHA256SUMS`, which also list the files left out.
The proof folder has none: `display_proof.sh` writes it at its end, which the hung run never
reached.
