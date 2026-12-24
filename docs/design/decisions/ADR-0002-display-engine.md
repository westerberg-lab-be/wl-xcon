# ADR-0002: Display engine

- Status: **Amended 2026-11-20: our drawer is built now, as a Rust display process; V1 still chooses** between it and PsychoPy (the PI, 2026-10-07; see "Amended 2026-11-20" below). Was: Proposed, PsychoPy; deferred to V1 (PI, 2026-08-31)
- Date: 2026-08-30; amended 2026-11-20 and 2026-12-20

## Context
Need frame-locked, photodiode-verifiable stimulus presentation on Linux from Python,
with flip-locked TTL hooks. Verified options in docs/research/landscape.md.

## Decision
PsychoPy used strictly as a library (no Builder), behind a thin `DisplayAdapter`
interface owned by us. Rationale: photodiode-measured 0.34 ms onset variability on
Ubuntu (Bridges et al. 2020), active maintenance (2026.2.3), flip callbacks, huge
community. The adapter keeps the engine swappable and is the seam our simulators use.

## Alternatives considered
- Raw pyglet/OpenGL: fewer deps, but re-derives solved problems (gamma, text, movies,
  calibration); no timing pedigree of its own.
- MWorks: macOS-only. Bonsai/BonVision: Windows-only, C#. Unity (M-USE/NERV-style):
  C#, frame-level only, wrong toolchain for the lab.

## Consequences
GPL-3 gravity on distribution (see ADR-0004). We own gaze-space calibration and all
rig timing validation (validation V1). Per-rig graphics stack gets pinned (X11 vs
Wayland decision recorded per rig; re-validation after driver/OS changes — P4).

## Accepted 2026-08-31

Accepted unchanged. Nothing found since 2026-08-30 argued against it, and two things
argued for it: S4 needs a display module with flip-locked callbacks to draw the
photodiode patches unconditionally, and S11 could not declare a display dependency
while this stayed Proposed — so `wlo stack` was building a task PC missing the
software the rig's whole visual path depends on.

The alternative was spiking raw pyglet/OpenGL first. Declined: it re-derives gamma,
text, movies and timing that PsychoPy has already solved *and measured* (0.34 ms
onset variability on Ubuntu, photodiode-verified), and our own V1 has to measure this
rig regardless of engine. The seam that makes the spike cheap later — `DisplayAdapter`
— is the same seam that makes deferring it cost nothing now.

**Consequence taken deliberately:** GPL-3 gravity on distribution. ADR-0004 already
leaned that way; S13's kiosk is the one thing that might reopen it, and does not yet.

## Reopened 2026-08-31, the same day it was accepted

Accepting this was too quick, and installing PsychoPy is what showed it. Four things
that should have been weighed and were not:

1. **`pip install psychopy` pulls 81 dependencies** — `py2app`, `dmgbuild`, `flake8`, a
   Sphinx docs theme, `MeshPy`, `Phidget22`, `gevent`, `pygame`, `opencv-python`,
   `pandas`, `matplotlib`, `moviepy`, `h5py`, `pyarrow`. That is an application being
   installed on a rig, not a library, and every one is an upgrade that can break a
   recording week.
2. **A Python ceiling of 3.12**, which is a symptom of that weight rather than a quirk.
3. **We already cannot use its coordinate system.** `geometry.py` exists because a
   folded optical path with two viewports and a software vergence offset is not
   expressible in PsychoPy's monitor model. One of its principal offerings is unusable
   here.
4. **Its stimuli are stateful objects that advance themselves**, and S4 §5 makes motion a
   pure function of parameters, seed and frame index — so every moving stimulus would be
   working against the grain, and deterministic reconstruction would be fighting it.

What survives is real: Bridges et al.'s photodiode pedigree, and a large tested stimulus
library.

**So: spike the thin stack first** (PI, 2026-08-31). A `DisplayAdapter` over a window,
a vsync-locked flip and fragment shaders — our fifteen appearances are mostly 10–40 lines
of GLSL. Measure it under V1 on the same rig. If it hits the timing, take it; if not,
PsychoPy is still there and we have lost days rather than months.

**The seam exists precisely to make this cheap, and accepting the ADR without exercising
it was the mistake.** The spike is `tools/spike_display.py`, labelled throwaway.

## Ruling 2026-08-31: decide after V1

**Neither stack is built properly yet.** The spike stays a spike, PsychoPy stays
installed, and the choice is made when a rig exists and V1 can measure both under the
same photodiode protocol [@bridges2020timing].

The recommendation was to build the thin stack now, on the grounds that we already
cannot use PsychoPy's units model or its stateful stimuli, so we would be taking 81
dependencies for stimulus generation we would partly rewrite. **That reasoning is
unchanged and stands as the case to re-read in January** — what the ruling rejects is
committing display code before anything can measure it, which is the same discipline
P1 applies to every other number in this project.

**What it costs:** P5 becomes hardware-blocked, so the run of packages needing nothing
from anyone ends at P4. **What it buys:** no chance of building the display layer twice,
and a decision made on a photodiode rather than on a laptop that already produced one
misleading verdict (P4a).

## Amended 2026-11-20: our drawer built now as a Rust display process; V1 still chooses

The engine spec (2026-10-07, §10 and §22: "ADR-0002: our drawer built now as a Rust display process; V1
still chooses") and build E's design (`docs/superpowers/specs/2026-11-20-build-e-display-design.md`,
approved by the PI on 2026-11-20) carry this amendment. **What changes is what is built before V1, not who
decides**: V1's photodiode comparison still chooses between our drawer and PsychoPy, as the ruling above
says. What the ruling rejected, display code committed before anything could measure it, is answered by
building ours now so that V1 has two stacks to measure rather than one, and by the desktop proof's driver
timestamps, which are reported as driver timestamps and never as light.

The PI's decisions of 2026-10-07 (the engine brainstorm notes; build E's design §2):
1. **Build our own thin GPU drawer now**; V1 still chooses between it and PsychoPy.
2. **A separate process**, so a driver crash cannot take the session down, the screen stays up across
   rig-service restarts, and it gets its own real-time priority: Rust and Vulkan (`VK_KHR_display`,
   `VK_EXT_present_timing`). The hand-off between it and the rig service is ADR-0013's.
3. **It matches the exact definition within one output level per pixel**, with smooth sub-pixel edges; a
   person reviews the Python exact definitions, and the GPU is held to them by match tests and by V1.
4. **No task logic in Rust**: the rig service computes every position, live ones included, and hands over
   the finished description.
5. **Its lifecycle** (spec §11): a system service from boot, black with no session, restarting itself; a
   death in a trial ends the trial as `Outcome.FAULT` and pauses the session; a windowed display for
   development only, labeled "development: not timing-valid"; a mode that does not match the rig file is a
   warning, and after a graphics change a warning stands until V1 re-measures.
6. **A late frame repeats the previous content once and the sequence continues**, marked; a decision on
   frame N shows on frame N+1, and codes go out at the decision, never waiting on the display.
7. **The display draws the flip patch and the task patch itself**; neither is in the `Screen`.

**What this does to the Decision above:** PsychoPy is no longer the plan of record. It stays the
alternative V1 measures against. The seam this ADR called `DisplayAdapter` (never built under that name)
is the display process's Python client, `wl_xcon/display.py`'s `Display`, with the no-op display every
simulator test runs against (build E). The GPL-3 consequence above applies only if V1 chooses PsychoPy; the
display process's own crates are permissive, each listed in ADR-0004's inventory.

## Amended 2026-12-20: PsychoPy is a V1-only tool, outside wl-xcon's install; Python 3.13 only

The PI's decision, "Keep as a V1-only tool" (2026-12-20). **It does not supersede the 2026-08-31
ruling or the 2026-11-20 amendment above, both of which stand:** V1's photodiode comparison still
chooses between our drawer (wlx-display) and PsychoPy. What changes is where PsychoPy lives. It leaves
wl-xcon's install, and with it the `<3.13` cap that its declared range (`>=3.10,<3.13` for 2026.2.3, read
2026-08-31) put on the whole project. For the V1 rig test, PsychoPy is installed separately in its own
Python 3.12 environment, for that comparison only, and dropped afterward.

The same day the lab owner's ruling (relayed by the orchestrator session; wl-orchestrator
`learnings/python-version.md`) moved wl-xcon to Python 3.13 only: CI matrix `["3.13"]`,
`requires-python = ">=3.13"`, `wl.yaml` python `">=3.13"`. The task PC runs the lab's code on 3.13 in
its own environment beside Ubuntu 24.04's 3.12. nidaqmx's support for 3.13 is **UNVERIFIED** (no pin
names a version) and is checked when the task PC is installed. Point 2 of "the weight of it" above (a
Python ceiling of 3.12) is history: it is no longer a cost of this repository.
