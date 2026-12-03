# Build E: the display process — design

**Status:** approved by the PI, 2026-11-20 ("1", with a 500 Hz stretch condition, §9.1). Branch `build-e`, from `console-build-2026-11-17` at `08beec89`.
**Supersedes nothing; implements** the engine design's build E (`docs/superpowers/specs/2026-10-07-engine-design.md`,
"the spec" below), §3, §6–§8, §10, §11, §24's line E. Recon with file:line sources:
`.superpowers/brainstorm/build-e-recon.md` (main checkout, git-ignored).

## 1. Intent

A real animal's session on a rig in January 2027 needs four legs (CHECKPOINT): codes out, gaze in, reward out, and **a
frame on the animal's screen**. The first three run end to end against simulators; the fourth is not built. Build E is
the program that owns the animal's screen and draws, every refresh, exactly the screen the rig service decides — so
that the first real task, the pop-out search, can run on a rig, and V1 can measure the result with a photodiode.

The PI moved it ahead of everything else after the console build merges (2026-11-20: "Right after the merge").

## 2. Decisions already made (not reopened here)

From the PI, 2026-10-07 (engine brainstorm notes, cited in the recon §2):
1. Build our own thin GPU drawer now; V1 still chooses between it and PsychoPy (spec §10, §22).
2. A **separate process**, so a driver crash cannot take the session down, the screen stays up across rig-service
   restarts, and it gets its own real-time priority (spec §3.1). Rust and Vulkan (`VK_KHR_display`,
   `VK_EXT_present_timing`).
3. **It matches the exact definition within one output level per pixel**, smooth sub-pixel edges; tests carry the
   core's review — a person reviews the Python exact definitions, the core is held to them by match tests and V1.
4. **No task logic in Rust**: the rig service computes every position, live ones included, and hands over the finished
   description.
5. Lifecycle (spec §11): a system service from boot; black with no session; restarts itself; if it dies in a trial the
   trial returns `Outcome.FAULT`, the display restarts and the session pauses, recorded as a pause by a system actor;
   a windowed display only for development, labeled "development: not timing-valid"; a mode that does not match the
   rig file is a warning; after a graphics change, a warning until V1 re-measures.
6. **A late frame repeats the previous content once and the sequence continues** (never skips a frame number), marked.
   **A decision on frame N shows on frame N+1.** Codes go out at the decision, never waiting on the display.
7. Patches (spec §8.1, S4 §7): the flip patch alternates every refresh; the task patch toggles on every change
   (onsets, offsets, declared updates, each sequence item; never live-driven values or frame-dependent content). The
   display draws both itself; they are not in the `Screen`.

From the PI, 2026-11-20 (this design's questions, in the UI):
8. **Proven first on the PI's desktop** (wh-dws0: RTX 4080 SUPER, Samsung G8, 120 Hz, Fedora), over SSH; the proof is
   repeated on the rig's 240 Hz panel when it arrives in January.
9. **Everything at once**: every kind the exact drawer draws is in the GPU drawer before the first on-screen proof.
10. **On the desktop, by hand**: the PI logs the desktop out, the program is started over SSH, owns the G8 for the
    test, and hands it back — as the October spikes. The boot service is proven on the rig.
11. **The hand-off: the layout on change, the numbers per frame** (§5).

## 3. Goals, non-goals, anti-goals

**Goals.** (a) `wlx-display`, a Rust program that owns one output through `VK_KHR_display` and draws every item kind,
combination and setup the exact drawer draws, within one 10-bit level per pixel. (b) The shared-memory hand-off and
its ADR. (c) The Python client in the rig service, allocation-free per frame. (d) Per-refresh reports back to the rig
service. (e) The no-op display for every simulator test, and the development window. (f) Mode reported and checked
against the rig file; the session's frame period taken from it. (g) The fault path. (h) An on-screen proof on the
desktop with the driver's own timestamps.

**Non-goals (later builds).** The screen log and stimulus codes in the record (build F); media and sound (G); live
control channels, generated images (H); spectroradiometer calibration (J); the continuous mode (K). Photodiode
measurement (V1, needs the NI card: XC-069). Running as a boot service on the desktop.

**Anti-goals.** Any timing number stated without a committed measurement (CLAUDE.md; pitfalls P1, P4a): the
desktop proof gives driver timestamps, never light, and says so. A second definition of what is drawn: the GPU is held
to `exact`, never the reverse. Task logic or randomness in Rust. A display failure that silently continues a trial.

## 4. Approaches considered for the hand-off

| | How | Trade-off |
|---|---|---|
| **A. Layout on change, numbers per frame** (chosen) | The layout (items, shapes, fills, colors) crosses as a message only when it changes; each frame the rig writes the frame number and the live numbers into a fixed block in shared memory | Fast every frame; no per-frame building on the Python side; two parts to keep consistent (a generation number ties them) |
| B. Whole screen every frame | `screen.to_wire` (msgpack, demo mode's form) each frame | Simplest, reuses code; encodes and decodes the whole screen 240 times a second, against the hot-path rule |
| C. Fixed binary for everything | Every item in fixed slots, rewritten in place | Fastest; a second rigid format to keep in step with `screen.py` |

## 5. Design

### 5.1 Processes and modes
- **`wlx-display`** (Rust, a new top-level `display/` cargo workspace). Modes: `direct` (owns an output via
  `VK_KHR_display`, the only timing-valid mode), `window` (development window, labeled on screen "development: not
  timing-valid"), `offscreen` (renders a given scene to a buffer and writes 10-bit codes; used by the match tests).
- **The no-op display** is Python (`wl_xcon/display.py`, `NoOp`): acknowledges every frame as shown on time, so every
  existing simulator test runs unchanged (spec §3.4). `Absent` refuses (CLAUDE.md: a missing consumer raises).
- On the rig a systemd unit starts it at boot (written and tested in January); on the desktop it is started by hand.

### 5.2 Shared memory (ADR-0013, written in this build)
One region, created by `wlx-display` at start (`/dev/shm/wlx-display`, mode 0600, the rig user), mapped by the rig
service. All integers little-endian; a header carries magic, `SCHEMA`, region size and the offsets below.

1. **Layout slots (two).** Each holds one `Screen` layout as msgpack — `screen.to_wire` without the per-frame numbers
   — with a 64-bit **generation** number. The writer fills the inactive slot, then publishes its generation with a
   release store; the reader acquires it. A layout changes only at onsets, offsets and declared updates.
2. **The frame block (seqlock).** Written by the rig service once per frame: frame number, the generation it refers to,
   and per item the live numbers — each eye's direction, orientation, opacity, a grating's phase and the like (the
   fields `screen.Item` already carries that change frame to frame; the builder lists them from `screen.py`). Fixed
   size from the layout: preallocated, no allocation per frame. Sequence counter odd while writing, even when done.
3. **The tick.** The display increments a refresh counter and wakes waiters (a futex word in the region) at each
   refresh it starts preparing. The rig service's loop waits on it, decides frame N, and writes the frame block before
   the display's deadline for refresh N+1.
4. **The report ring.** Per refresh, written by the display: refresh count, frame number shown, generation shown,
   first-pixel-out time (CLOCK_MONOTONIC, from `VK_EXT_present_timing`), late flag (the frame block was not new in
   time, so the previous content repeated), patch states. Fixed length; the rig service reads it between frames and
   the per-refresh reports feed telemetry and, in F, the screen log.
5. **Liveness.** A heartbeat word the display updates each refresh; the rig service treats a stalled heartbeat as the
   display's death (§5.7).

The demo mode's ZMQ path (`screen.py`'s wire form) stays for the console's pictures; it is not the animal's screen.

### 5.3 Pacing and the frame N → N+1 rule
The display owns timing: it presents with `VK_EXT_present_timing` at a target refresh and keeps **at most two images
in flight** (spike part 2's three-image FIFO put a median 39.4 ms between present and first pixel, README.md:28-29).
The rule is met when the content decided for frame N is shown at refresh N+1; the report ring proves it per refresh
(frame number shown vs refresh count). The latency from decision to first pixel is **measured on the desktop and
reported, not claimed**. If N+1 cannot be held at a depth of two, the build stops and reports before changing the
rule.

### 5.4 Drawing
- One GPU pass per eye viewport evaluates `exact`'s model per pixel: the 4×4 supersample grid (`exact.SUPERSAMPLE`),
  each shape's signed distance in its true-angle frame, coverage, edges (hard, raised cosine, Gaussian; applying to
  opacity or contrast), the five combine modes, outlines, gratings with phase from frame and onset, periphery
  `true_angle`, both setups (direct: one viewport; stereoscope: two halves, one flip). Per-item bounds limit the work
  (as `demoscreen.py`'s boxes); the GPU budget at 4K is measured, not assumed.
- **Output:** primaries' weights, clipped as `exact.output_levels` clips (the light shown is what XC-306/XC-370 record
  later), then **each channel's measured transfer read backwards** — the calibration's table uploaded to the GPU (this
  is "the lookup table"); the card's own hardware output table is set to identity and checked at start.
- **10-bit:** a 10-bit surface format (e.g. `A2B10G10R10_UNORM_PACK32`) when the output offers one; otherwise a fixed,
  deterministic dither pattern, warning `display-dithered` on the warnings list, and `exact` models the same pattern so
  the match holds (spec §7.8). Which formats the G8 path offers is read at start and reported.

### 5.5 Patches
Flip patch alternates every refresh; task patch toggles on every generation change and each declared update (never
for live numbers or frame-dependent content). **Size and place are rig settings** (new `Rig` fields), defaulting to
100 × 100 px (about 18 mm on the PG32UCDM3's 0.182 mm pitch; 15 mm on the PG27UCDM's 0.153 mm until 2026-12-01), in the bottom strip in the stereoscope and under each
sensor housing in direct view; V1's top patch is the same setting at another place.

### 5.6 Mode and rate
At start the display reports the output's mode: resolution, refresh rate, the surface format in use, variable refresh.
The rig service checks it against new `Rig` fields (panel identity, resolution, refresh, bit depth, care features); a
mismatch is a warning (the PI, 2026-10-07). **The session's frame period comes from the reported mode**, replacing
the constant `service.FRAME_PERIOD = 1/240` (`wl_xcon/service.py:136`); tasks are checked at that rate.
**Amended 2026-11-24** (the whole-build review's I1; the PI, "Draw at the display's"): **the session draws at the
resolution the display reports**, the rig file's panel in centimeters kept, so every size and position, worked out
in degrees at its location, keeps its size in degrees and its pixels scale with the display's; the light-sensor
patches keep their size on the panel (`display.setup_for`); the resolution's mismatch warning says so. And a run
does not start on a display at another rate than the session's frame period (I2), as a resume is refused in a run.

### 5.7 Faults
A stalled heartbeat or a dead process ends the trial as `Outcome.FAULT` (mapped today, produced nowhere:
`task.py:124`, `codes.py:169`), the session pauses, recorded as a pause by a new **system actor** (`actor.py`'s `Actor`
has only `Box | Member`), and when the display is back (systemd restarts it on the rig; on the desktop it is restarted
by hand) **the session resumes by itself, the resume recorded by the same system actor** (§9.3). **Automatic pauses are on the PI's numbered welfare summary (spec §20)**: this part goes to his
welfare review before merge, as numbered items.

### 5.8 The Python side
`wl_xcon/display.py`: `Display` (the shared-memory client), `NoOp`, `Absent`. The trial loop splits each `Screen` into
its layout (sent on change) and its live numbers (written per frame into the preallocated block). Per-frame cost must be
allocation-free: XC-315 (resolve once per layout, cache per color/background/calibration), XC-498 and XC-414 are fixed
in this build where they sit on the frame path. `Screen` stays frozen; the per-frame block is the mutable part (the
spec's "updated in place").

## 6. Tests and the proof

1. **Match tests (off-screen):** golden scenes for every item kind, every edge, every combine mode, outlines, gratings
   at several frames, both setups and both eyes, and the pop-out's heaviest screen: `wlx-display --offscreen` codes
   against `round(exact.output_levels(exact.draw(...)) × 1023)`, |Δ| ≤ 1 on every channel of every pixel (dithered:
   the modeled pattern on both sides). Regions, not full 4K, where `exact` is slow (demoscreen's region method).
2. **Sensitivity:** references drawn slightly wrong must fail (spike S's method): a match test that cannot fail is
   worse than none.
3. **Protocol tests:** the shared-memory layout from both sides (a Python writer against a Rust reader and the reverse),
   torn-write and stale-generation cases, the late-frame repeat, the heartbeat death → FAULT path.
4. **The desktop proof** (by hand, desktop logged out): a scripted session of the pop-out on `direct` at 120 Hz for at
   least 1200 refreshes (at least 60 s since 2026-11-24, with the GPU's clocks locked: §9.1's amendment); the report
   ring shows every frame N at refresh N+1, compared with the driver's timestamps;
   **passes only with no late frame and each frame's work inside 4.17 ms at least 99.9% of the time (§9.1)**;
   decision → first-pixel latency reported with its distribution; formats offered and used reported. Committed under
   `docs/measurements/wh-dws0/` with the script that made it. Driver timestamps, not light.
5. **CI:** builds `display/`; runs the protocol tests; runs the match tests on a software Vulkan if one renders
   correctly in CI (UNVERIFIED; if not, the match tests run on the desktop and their results are committed).

"Prove a test can fail" for Rust: each match and protocol test is shown failing against a deliberately wrong reference
or a neutered function, recorded in the build's report; whether a Rust mutation tool joins CI is left to the builder,
with an ADR-0004 line if it does.

## 7. Documents this build changes
- **ADR-0013 (new):** the shared-memory transport (§5.2), per spec §22.
- **ADR-0002:** amended — "our drawer built now as a Rust display process; V1 still chooses" (spec:1286); its status
  updated from "Proposed, PsychoPy".
- **ADR-0004:** a line per crate.
- **architecture.md:** the display process as its own program (it still lists "display" under `taskd`, line 71), the
  open "display panel and refresh" item (line 1239).
- **backlog:** close XC-068 if superseded; XC-315, XC-498, XC-414 closed where fixed; new lines for anything deferred.

## 8. Left to the builder
Crate choices (ash lacks present-timing bindings; the spike's hand-written, `vk.xml`-checked FFI is the precedent);
shader structure and culling; the futex/seqlock details; the exact live-number field list; the dither pattern if
needed; the report ring's length.

## 9. Settled after the builder check (2026-11-20)

A fresh builder read this design and asked five questions. The PI answered three in the UI; two are the
controller's calls from his stated principles, marked as such.

1. **The pass mark for the desktop proof** (the PI: "Zero late + fits 240 Hz"): over at least 1200 refreshes of the
   pop-out at 120 Hz, **no late frame at all**, and **each frame's work** — the rig service's decision, the write to the
   frame block, and the GPU's draw — **measured to fit inside 4.17 ms (the rig's 240 Hz frame) at least 99.9% of the
   time**. A miss of either stops the build and reports before anything is changed. Both are measurements committed
   under `docs/measurements/wh-dws0/` with their script; neither is claimed beyond what was measured.
   **Stretch: 500 Hz** (the PI, approving this design, 2026-11-20: "can we have a stretch condition for the refresh?
   i would love if it can do 500 hz in prep for faster monitors down the road"). The same proof also reports the share
   of frames whose work fits inside **2.0 ms** (a 500 Hz frame). This is a stretch target, not a pass mark: missing it
   does not stop the build, but the report says where the time goes. And nothing in the design may cap the rate: the
   frame period comes from the reported mode (§5.6), the report ring and every per-frame buffer are sized from it, no
   240 Hz constant survives in the display or the rig service, and the match tests and the protocol tests run at a
   500 Hz frame period as well as 240 and 120. No 500 Hz panel is driven in this build; none is on hand.
   **Amended 2026-11-24** (the PI, in the UI, after the GPU-draw investigation found the NVIDIA driver lowering the
   GPU's clocks during a 120 Hz run): **"At least 60 seconds"**: the proof runs at least 60 s (at least 7200
   refreshes at 120 Hz) in place of 1200 refreshes, its pass mark unchanged; and **"Lock the clocks"**: the GPU's
   graphics clocks are locked with `nvidia-smi -lgc` for the proof and for sessions (on wh-dws0 the PI types it at the
   sitting), the proof samples the P-state and the graphics clock beside the run, and a run whose clocks were not held
   at the lock is not a valid proof, whatever its numbers. §6 item 4's "at least 1200 refreshes" reads accordingly.
2. **The desktop's use** (the PI: "Install + test while you work"): the build may install the rig software (this
   repository, wl-preproc, wl-xtasks and a Python environment) in its own folder on wh-dws0, and run the GPU's
   off-screen tests over SSH while the PI is logged in (they never touch his screen). Only the on-screen proof needs the
   desktop logged out. Nothing is installed as a service there.
3. **After a display fault, the session resumes by itself** (the PI: "Resume by itself"): the trial that faulted ends as
   `Outcome.FAULT`, the session pauses, and when the display's heartbeat is back it resumes; **both the pause and the
   resume are recorded as done by a new `system` actor**, with the allocation's PAUSE and RESUME codes (spec §11.3).
   This goes to the PI's numbered welfare review before merge (spec §20). **wl-preproc reads only `box` and `member`
   actors today**, so an amendment request goes to it before this is built (the new actor kind in `actor.py`, its
   record rows and NWB's `ended_by`).
4. **Linux only** (controller's call): the display program and its shared-memory hand-off are Linux-only, as the rig
   is. Their tests run required on CI's Linux runners and on wh-dws0 under a new `WLX_REQUIRE_DISPLAY` flag; on macOS
   they are marked as needing Linux and are not counted as skipped (the suite's "none skipped" means none skipped
   where they can run). The no-op display keeps every other test running everywhere.
5. **Without present timing** (controller's call, from "warnings over refusals"): if the output lacks
   `VK_EXT_present_timing` (unverified on the RTX 5070 Ti and Ubuntu 24.04), the display falls back to pacing by the
   vblank counter (`VK_EXT_display_control`) with no first-pixel times, and the warning `display-no-present-timing`
   stands on the warnings list. The fallback is tested on the desktop by turning present timing off.

Left to the builder, from the spec and the PI's principles: the screen between trials (spec §6.9), what shows if the
rig service goes quiet (the background, spec §3.1), exact vs nominal refresh for the frame period, patch placement on
the desktop, the dither design after reading the G8's formats, the heartbeat's stall threshold, and how onset frames
meet the hot-path rule.
</content>
</invoke>
