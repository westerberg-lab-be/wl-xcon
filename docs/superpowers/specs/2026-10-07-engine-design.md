# The engine: what runs a task, from its plan to the animal's screen

**Status: approved by the PI on 2026-10-07 ("approved"), §17.6's reward-size rule included,
after reading it as a doc.** Designed with the PI on 2026-10-07, element by element (fifteen elements, well over a
hundred questions asked in the UI); then reviewed twice (science and feasibility, §26), the PI deciding
every finding that was his (seven more batches) and the rest fixed here. This revision was for the PI's
review. Every decision is the PI's answer as recorded, verbatim, in
[the brainstorm notes](2026-10-07-engine-brainstorm-notes.md), cited as **N§k** (the notes' element
k) or **N§Rk** (the review batches). Where this spec says "recommended", the PI chose the option offered
as recommended; where he chose otherwise, it says what was offered against.

It replaces nothing yet: each build (§24) gets its own plan and review. It amends other documents as
§22 lists, when the build that changes them lands.

## 1. Why

The PI asked to brainstorm "the engine for running tasks" before demo mode, the display engine and
the task runtime as one design, and then to go "far more in-depth ... These are central to a large
component of the experimental setup. So, we need to be careful in making this flexible and effective."

What exists (the surveys `docs/research/2026-10-07-engine-display-state.md` and
`...-engine-runtime-state.md`):

- **No display code.** A throwaway glfw and moderngl spike (`tools/spike_display.py`), `geometry.py`
  (degrees to the field, not to pixels), `photometry.py` (gamut checks, no conversion), and
  `run.World.display`, which draws nothing. ADR-0002 deferred the engine to V1.
- **A trial loop that works and a planner that is starved.** `run.run_trial` runs one declarative
  trial frame by frame; `scheduler.py` has conditions, targets, orders and repeats; but `taskd._plan`
  gives every run one block of one condition, so every trial of a run is the same trial, and no task
  can declare a plan (XC-207). Nothing calls a task's between-trial procedure (XC-242).

What the engine must serve: the PI's thirty-four named paradigms (N§1), from RSVP [@potter1976shortterm]
and adaptation to most-exciting-image generation [@ponce2019evolving], gaze-contingent and closed-loop
presentation, M/P/K mapping and manual RF mapping by mouse, "and probably many more over time!". **That
last clause is the first requirement**: the engine grows by reviewed additions, never by rewrites.

## 2. Principles carried through every section

1. **Tasks are declarations, reviewed without reading drawing code** (ADR-0006).
2. **One definition of every stimulus**: the slow exact drawer (§4.9). The GPU draws to it, the review
   report shows it, analysis rebuilds any frame from it.
3. **Nothing estimated is written as fact.** The record holds what happened and what it was measured
   against; corrections that need a measurement (scan-out, latencies) are applied in analysis from
   that measurement (CLAUDE.md: no timing claim without a measurement).
4. **Imperfect but acceptable is listed, never silently passed** (the PI, 2026-10-07). Whether it is
   acceptable depends on what the session is for (§19).
5. **What was shown is reconstructable**: deterministic generators with recorded seeds, a log of every
   change, every live-driven value per frame, generated media kept.
6. **The hot path stays clean** (CLAUDE.md): screen descriptions and live values are written into
   preallocated buffers in a frame and to disk at the boundary; no logging I/O inside a frame.

## 3. Architecture

### 3.1 Three programs on the rig PC (N "How it fits"; N§7, N§8)

| Program | Language | Role |
|---|---|---|
| **The display process** | Rust, Vulkan | A system service from boot. Owns the animal's screen; refreshes every frame; draws the flip patch and the task patch; shows black when idle; draws exactly the screen description it is handed; reports which content each refresh showed and every late frame. Holds no task logic. |
| **The rig service** (`wlx taskd`) | Python | Sessions, runs, plans, the trial loop in step with the display, welfare, the record, between-trial procedures, the warnings list. Computes every screen description, live positions included (N "where the pieces meet"). |
| **The console** (`wlx serve`) | Python | Pages and controls, the warnings tab, the live schematic for hand mapping, frame-timing health. |

Off the rig: **lab storage** (media sets by checksum, §9.4; per-animal state and condition registries,
§13.7, §14.5) and **a GPU server** that makes generated images between trials (§4.8).

**Why a separate display process** (N§7 batch 3, the PI after asking "why did you recommend same
thread?"): a graphics-driver crash cannot take the session with it; the background stays up while the
rig service restarts; the process gets its own real-time priority. The rig service hands it each
screen description through shared memory and gets back what each refresh showed. Shared memory, the
generator protocol, the per-frame console input (§17.2) and lab-storage sync are new transports: they go
through an ADR (§22) before their builds.

### 3.2 One trial, end to end

1. The plan (§13) picks a condition; drawn values (§14) are sampled; adaptive procedures (§15) adjust;
   the layers resolve in the order of §17.1; the condition names its trial structure.
2. Frame by frame, in step with the display: the rig service reads gaze, runs the trial's states,
   applies actions, updates the **screen description** (§3.3) in place, and hands it to the display.
   Codes go out at the decision (§8.2). The display reports what each refresh showed.
3. At the end: the outcome, the trial's record line and screen log (§8.5) written, the procedures'
   update, the repeat rules (§16).

### 3.3 The screen description

One value describes everything on the animal's screen: the setup, each eye's background, and every
visible item fully resolved to numbers (shape, fill, edge, outline, placement per eye, layer, how it
combines, contrast with its convention, opacity, its seed and the frame it appeared on). No parameter
references remain. Frame-dependent content (drift, motion, refreshing noise, movie frames, sequence
items) is computed from it and the frame number by the display and the exact drawer alike.

**A change** is a discrete onset, an offset, or an update the task declares (§8.1). Live-driven values
(gaze-anchored, mouse-driven, neural-driven) and frame-dependent content are not changes: they update
the description's numbers in place and go to the screen log by frame.

**Its consumers, and only these, define "what is on screen"**: the display process, the slow exact
drawer, the simulated animal, demo mode's screen, the hand-mapping schematic and, later, the live
replica. It is versioned like telemetry (a schema number checked on read).

### 3.4 Simulation and demo

The same rig service, with the display process replaced by a no-op that acknowledges frames, or by
the development window (§11.4). The simulated animal (§18.3) reads the same screen description. Demo
mode, when it returns, shows frames from the exact drawer (§23).

### 3.5 The task object

A task module defines **one task object** (replacing today's rule of exactly one `Trial` per module,
`cli._load_trial`): its trial structures (§13.3), its plans (§13.1), its procedures (§15), and the
union of their declared parameters, which `Session.set` validates against. The loader, the checks, the
pre-flight, the review report and the simulator take the task object. Its exact shape is agreed with
wl-xtasks, where tasks live (§21).

*Engine build C1, 2026-10-11* (plan `docs/superpowers/plans/2026-10-11-engine-c1.md`): the format is
defined in wl-xcon, and the PI's approval of that plan is wl-xtasks' agreement on it (the PI,
2026-10-11). A task file defines one `Task`: its trial structures by name, the default one its runs
play until plans exist, what its settings mean beyond the shared list (`wl_xcon/declarations.py`;
XC-288 §4.1), what it offers to choose and how its reaction time is defined (XC-288 §4.3), and
whether it needs a fixed head (§20.1). `Session.set` validates against the union of its structures' settings;
the loader, the checks (`check.check_task`), the pre-flight, the review report and the simulator
take it. Plans (C2), procedures (D) and stages (C7) join it as fields of their own.
*Engine build C2b, 2026-10-20* (plan `docs/superpowers/plans/2026-10-19-engine-c2b.md`): plans
joined it (`Task.plans`), and the default structure is the plain run's and a condition's that names
none.

## 4. What can be shown (N§1)

### 4.1 The stimulus model: building blocks and reviewed extensions

A stimulus is **a shape, filled with something, seen through an edge profile, placed and layered**.
Named kinds remain as shorthands (a Gabor is a circle with a grating fill and a Gaussian edge
[@daugman1985uncertainty]; a plaid is two gratings combined by adding; an array is items on a ring). A
genuinely new block is added once, as reviewed framework code, and is then usable in any combination
(§4.10).

### 4.2 The first set of blocks

**Shapes**: circle and ellipse; rectangle and polygon; ring; a line or curve (a path with a width);
text; the whole screen; an image's own outline. **Every shape may have an outline** (width and color).

**Fills**: flat color; grating; checkerboard; noise; sparse noise; moving dots; random-dot stereogram;
texture field; Mondrian; image; movie.

**Edges**: hard; Gaussian; raised cosine. **Each edge block states whether it is a contrast envelope
(the default for patterned fills: the pattern's contrast falls to zero about its mean, the classic
Gabor) or an opacity ramp, and what the stimulus's size means for it** (e.g. the Gaussian's cut-off and
its σ declared separately) (N§R3, the science review's finding 4).

**On every stimulus**: position, orientation, size, eye, disparity, layer, contrast, opacity.

### 4.3 What each fill must do (N§1 batches 2, 5, 6)

| Fill | Must support |
|---|---|
| Grating | sine, square, triangle and sawtooth waveforms [@campbell1968application]; drift and counterphase (§6.4) |
| Noise | white, binary, pink (1/f) [@field1987relations], band-pass (frequency and orientation), color noise |
| RF mapping | sparse noise; dense noise or m-sequence [@reid1997use; @chichilnisky2001simple]; flashed and swept bars [@gur1997visual]; subspace (Ringach/Hartley) gratings [@ringach1997subspace] |
| Moving dots | coherence [@britten1992analysis], direction, speed, lifetime, size, density, aperture; the noise dots' rule declared per task [@pilly2009what; @scase1996what] |
| Texture field | a figure defined against its ground by orientation, motion [@lamme1995neurophysiology], color or disparity |
| Mondrian | colored rectangles, grayscale rectangles, mixed shapes, image fragments |
| Masks (composed) | noise masks, pattern masks, metacontrast [@breitmeyer2000recent], object substitution [@dilollo2000competition], a full-screen mask |

**A patterned fill has a mean luminance, defaulting to what is behind it** [@brainard1996cone;
@pelli2013measuring]. One whose mean differs (a luminance step under the pattern, e.g. a grating on the
black default) carries a warning naming the step, in every session kind (N§R3: "Always a warning").

**Random content is deterministic**: each random block's generator is part of its definition (a
counter-based function of the seed, the frame and the element [@salmon2011parallel], implemented
identically in the exact drawer and the core, with frozen reference outputs committed), so a
reconstruction never depends on a library's version. Seeds are recorded; a task may ask for its frames to
be saved too, and those frames come from the exact drawer.

### 4.4 Combining, grouping and layouts

- **Four ways to overlap**: front covers back (opacity); contrasts add (plaids [@adelson1982phenomenal],
  signal in noise, transparent motion [@snowden1991response]); a window or scotoma; one shapes another
  (multiplication).
- **The background is the bottom layer**, changeable during a trial; on the stereoscope each eye may
  have its own background.
- **Groups**: a named group shows, hides, moves and changes a shared property as one; its members stay
  addressable. **Arrays and layouts are a group by default** (one code, §8.3).
- **Layouts**: a ring; a grid; listed positions; positions drawn between trials from a seed with spacing
  rules; several rings or clusters. **Each item is its own stimulus**: target and distractor are roles
  [@westerberg2023feedforward].
  *Note, 2026-10-19 (the PI, "True circle"):* **a ring is a true circle of visual angle about the
  array's own direction**: "every object exactly R from the array's center in visual angle, wherever
  the array is; spacing 2·asin(sin R·sin(π/n))". Object i sits at the phase plus 360 i / n degrees
  counter-clockwise from the array's local rightward axis, the frame a shape's orientation is drawn in,
  and its window where it is drawn (XC-397). Per axis, an 8° ring's object at 45° had been 7.975° out
  (STE-28).
- **The busiest display is thousands of elements**; the GPU drawer batches them (§10).

### 4.5 Text and curves

- **Text**: letters, digits and symbols, from one or a few bundled fonts, glyph height in degrees,
  rendered to exact pixels. Bundled fonts enter ADR-0004's inventory.
- **Curves** (curve tracing [@roelfsema1998objectbased]): written in the task as fixed paths, or
  generated between trials from a seed by a reviewed procedure, saved in the record.

### 4.6 Images and movies

- **A photograph's colors**: the file is read as standard sRGB and converted through the rig's
  calibration; **the luminance of the photo's white is declared** (under the brightness cap, §7.7);
  the record names the calibration [@stokes1996standard; @iec1999multimedia].
- **Size**: declared per stimulus, degrees (resampled with a stated filter) or pixel for pixel.
- **Matching a set** (mean luminance, RMS contrast, optionally the amplitude spectrum): a declared
  preparation step when a task asks, **computed in linear luminance after the calibration**, recorded
  [@willenbockel2010controlling; @brainard2002display].
- **Formats**: any common format; a lossy one carries a warning [@ccitt1992information].
- **Movies**: each movie frame held a whole number of refreshes [@elze2010misspecifications]; a rate
  that does not divide the display rate is refused until re-timed beforehand, and any re-timing is
  recorded in the set's manifest (a 25 fps source re-timed to 24 changes speeds and pitch by 4%).
  Decoded beforehand or streamed by a decoder thread, declared per movie; a streamed frame that misses
  is recorded late.

### 4.7 Image procedures between trials

Scrambling, filtering, cropping and recoloring run between trials: a reviewed procedure, with its seed,
makes the image before the trial that shows it; the result is uploaded and kept in the record
[@rainer2001nonmonotonic; @portilla2000parametric].

### 4.8 Generated images

Made on another machine (a GPU server on the lab network) between trials; the rig checks, records and
shows each one [@ponce2019evolving]. **If the next image is not ready in time, the next trial waits as
long as it takes**; the welfare clocks keep running, the console says what it is waiting for, the
operator can pause or stop, and **each trial records how long it waited** (a closed-loop procedure may
read it, §15.5).

### 4.9 The slow exact drawer

Plain Python (numpy) that turns a screen description, an eye, the setup's pixel geometry and a
calibration into the output levels that eye must see. It is **the definition of every block**: the GPU
drawer matches it (§10.1); the review report's frames come from it (§18); analysis rebuilds any
recorded frame from it and the record (§8.5); demo mode shows its frames (§23). It never runs inside a
frame.

### 4.10 Adding a block (reviewed extensions)

A new shape, fill or edge arrives as: its exact definition, its GPU version, the match tests, its
load-time checks, and **a simple, person-readable report with example frames** (the PI's words). **A
lab member reviews it** before tasks may use it: the definition and the report, not the GPU code.
Claude may write a block; Claude does not approve one.

### 4.11 Live-driven stimuli

A stimulus's position may be measured from the screen's center, another stimulus, where the eye is now,
or a live input (the operator's mouse, a joystick, a neural signal). **Any numeric property** may be
driven live; every live value is recorded frame by frame. Such stimuli break S4 §5's "position is a pure
function of parameters, seed and frame", and the record is what makes them reconstructable.

### 4.12 Contrast

**Always written with its convention** (`Weber(0.3)`, Michelson, RMS) [@pelli2013measuring]. Today's
appearances default `contrast=1.0` and the reference tasks rely on it; **build A migrates them and their
tests**, after which a bare contrast is refused at load. A convention defined against the background
(Weber) needs a declared non-black background (§7.5) [@pelli2013measuring].

## 5. Where (N§2, N§R5)

1. **Coordinates**: cyclopean degrees; (0°, 0°) is straight ahead (the rig file records where on the
   screen; default its center). **Math convention** for every angle: 0° right, counter-clockwise
   positive, +y up; a bar's orientation 0° is horizontal; a grating's orientation names its bars, its
   drift direction is a separate angle. A test pins +y as up in the drawing.
   *Note, 2026-10-19 (the PI):* **positions are written as eccentricity and direction by default**
   ("Polar first, x-y allowed": "Tasks write positions as eccentricity and direction by default; (x,
   y) stays for axis-aligned designs (grids, meridians, the calibration constellation)"), as
   `Polar(eccentricity, direction)`, the direction in this convention, either a number or a
   setting, wherever a position is accepted. The rig converts it exactly ("A task can say 'at
   eccentricity e, direction θ' and the rig converts it exactly"): x = atan(tan e·cos θ), y =
   atan(tan e·sin θ), so nothing downstream sees anything but (x, y), and the data contracts keep
   (x, y). A task file that computes a position as (e·cos θ, e·sin θ) itself, less than e out off
   the axes (7.975° for 8° at 45°), is a load-time warning in every session kind
   (`computed-position`). The review report shows every position as eccentricity and direction
   first with (x, y) beside it; the console shows a setting's value that is a whole position the
   same way, in the report's words, which the rig makes and sends (telemetry schema 18,
   2026-10-28; STE-30), and each stimulus's and window's position after the record has it
   (XC-401, read from XC-399's per-trial fields); and the record, each stimulus's true
   eccentricity and direction beside its (x, y) (XC-399) (STE-29).
   *Note, 2026-10-28 (XC-399, the PI's "Record both, tell wl-preproc"):* the record's half is built.
   Each trial's line says where each stimulus it showed was, and when (`stimuli`): for every `Show`
   and `Update` on the screen for a frame or more, in order, its name, whether a `Show` or an `Update`
   made it and the fields an `Update` set, the frame it was first so and the frame its presentation
   went off (null when on to the end), whether it was drawn (false for a `Blank`), its (x, y), and
   beside them its true eccentricity `atan(√(tan²x + tan²y))` and direction `atan2(tan y, tan x)`,
   in (−180°, 180°] pending the PI (from 0° to 360° since 2026-10-30, below), computed from what was
   drawn as the line is written, between trials; an array's objects and target, and a per-eye
   stimulus's two eyes, beside them; a position that cannot be resolved written null with why, never
   raised, and each such stimulus said once a run for each reason on the changes feed; wl-preproc
   told the fields first (REC-26).
   *Note, 2026-10-30 (the PI, "0 to 360 everywhere" and "Empty at center"):* every direction the rig
   shows or writes for a position -- the record's, the review report's, the console's and the
   checker's sentences' -- is from 0° to 360° (the angle mod 360, then 0 where that gives 360.0, as
   wl-preproc normalizes it), a task's own `Polar(8, -90)` reading and recorded 270, and none at
   eccentricity 0: the record writes null there and the console shows only "0°"
   (`geometry.shown_direction`, `shown_polar`). A setting whose value is a number is shown and
   recorded as the number it holds, even where a task uses it as a direction, while a stimulus's
   entry carries that direction from 0° to 360°; such a setting -- a position's direction or a
   grating's drift -- that can be outside [0, 360), by a choice, its start, its range or a side it
   leaves open, or by a plan condition's value, is a warning at load in every kind
   (`direction-outside-0-360`), and so is a negative eccentricity, the position at the opposite
   direction (`negative-eccentricity`), each saying what to write, a range spelled from 0 to 360
   where it can be, and why, from where the value is used (the PI, the same day, "Warn at load"
   twice; STE-29's revision). The math keeps its own form, `polar_of_deg`'s (−180°, 180°]
   and every interval as written, so no window, overlap or interval result moves; a task may write
   any direction (REC-26's and STE-29's revisions).
   *Engine build C3, 2026-10-30* (the C3 plan's call 39): a direction setting the rig alone
   writes is not warned `direction-outside-0-360` for the range it is declared in -- one drawn in
   every block every run of the task can play (the task's draw, a block's own, or each
   condition's own range), given a value by no condition, with no choices and a start of none or
   from 0 to 360 (`check._drawn_directions`). Each value the rig draws for it is written from 0 to
   360 (`geometry.shown_direction`), so nothing writes it two ways. A person's live value of it
   is written as given, as anywhere. A draw's own numbers, declared in the task's terms (-45 to
   45, say), are never judged by that warning: a direction's draw spans at most 360°, and one of
   a single value is refused as no draw, since written from 0 to 360 equal ends mean the whole
   turn (`check.undrawable`).
   *Note, 2026-10-30 (XC-415, the PI's "Refuse to start": "A stimulus that cannot be drawn is a case
   where the run cannot proceed"):* a position placed by a setting that can hold no value (`None`
   among its choices) is refused at load wherever it is written, a window's, a stimulus's or an
   `Update`'s, whole or a part, with the rig's field or without (`bad-placement`), and so is an
   array's set size, ring radius, phase or target index, or a window's radius, held by one; a run
   that would start with such a setting given no value -- by the task, the run or the plan's
   condition playing it -- in a structure it plays is refused before it starts, by `wlx taskd`'s
   pre-flight, by `wlx run` before its session opens and by `Session.run` (TSK-51's revision).
2. **Sizes**: one size number is the full width; each block's definition states it.
3. **Away from the center**: true visual angle (default) or the screen center's
   scale, declared per task. *Note, 2026-10-19 (the PI, "Retire it"):* "Every stimulus is drawn in
   true visual angle; a task declaring center scale is refused at load." The screen center's scale is
   gone: `periphery="center_scale"` is refused, saying so and what to write instead, and
   `periphery` keeps its one value, `"true_angle"` (STE-06's revision).
4. **Disparity**: in degrees, near negative [@tanabe2004rejection]. **The per-eye formula is pinned**:
   left eye at x − d/2, right eye at x + d/2, so d < 0 shifts the left eye's image right (crossed,
   near). **A per-eye position** is that eye's own direction in degrees (its viewport, after the
   vergence offset); a stimulus carrying both per-eye positions and a disparity is refused. Both the
   formula and the sign are pinned in the exact drawer's tests, and the sign is verified in an animal by
   its vergence response to a disparity step [@busettini1996shortlatency] (S4 §10 item 6, kept).
   *Note, 2026-10-19 (the PI, "Keep longitude, say so"):* the per-eye shift is in per-axis horizontal
   degrees, so d is the difference in **azimuth longitude** between the eyes' images: "exact in its own
   convention and a standard definition of horizontal disparity", and not the true angle between them off
   the horizontal meridian. The review report states the convention once, above its stimuli table,
   and each session's `config.json` records it (`setup.disparity_convention`), so an analysis knows what
   d means (STE-07's note).
5. **Linked positions**: declared per link, moving with the other stimulus or placed once at onset.
6. **Gaze-anchored stimuli**: the gaze rule selectable (newest, default; smoothed; predicted)
   [@santini2007eyeris; @crane1985generationv; @saunders2014direct], each frame's sample age recorded;
   behavior when gaze is lost, and during a saccade, declared per task. **A displacement meant to go
   unseen must land during the saccade** [@deubel1996postsaccadic; @cavanaugh2016saccadic]; one that
   lands after it may be seen (corrected from the notes' gloss, the science review's finding 12; and on
   2026-10-08 from the reference library: suppression of luminance contrast outlasts the saccade by
   about 50 ms [@diamond2000extraretinal], so a change landing just after is neither safely hidden nor
   reliably seen; flashed low-frequency chromatic gratings showed no saccadic suppression of contrast
   threshold [@diamond2000extraretinal], so an isoluminant change may not be hidden by landing inside a
   saccade (change detection itself was not tested); and trained monkeys did not show humans' benefit
   from a post-saccadic blank [@joiner2013corollary], so human results on post-saccadic visibility do
   not transfer directly. A clause that suppression "lessens within 5-25 ms" of the saccade's end,
   cited to Saunders & Woods, was left out: it is their summary of other studies).
7. **Gaze windows may be any shape**, including a stimulus's own outline grown by a margin.
   *Note, 2026-10-19 (the PI):* **a window is measured in true visual angle at its own location**
   ("Measure each window as the true angle between where the eye points and the window's center,
   at its own location"; and of the whole display, "forward calculated for that specific location
   rather than using ppd averages"). Gaze is inside when the angle at the eye between its direction
   and the center's is at most the radius (`geometry.separation_deg`), never per-axis degrees or a
   mean pixels per degree, and the load checks that measure how far apart two windows, or an
   array's object windows, can come measure it the same way. Per axis, a 2° window at (20°, 0°)
   had been 1.879° tall (STE-27).
   *Note, 2026-10-27:* **an array's object windows follow it**: an `Update` that moves an array --
   its position, as a pair, as eccentricity and direction or as a setting; its ring's radius; its
   rotation; its set size; which object is its target -- moves each object's window, and what
   `<of>.target` and `<of>.distractor` name, on the frame the display first carries the change, and
   so does a `Show` of it after a `Hide`. Every placement a `Show` or an `Update` gives the array is
   built between trials, each object's window by the route that draws the object
   (`task.placements`), and the frames only switch between them. Until then the windows stayed
   where the array's `Show` had put it for the whole trial, and the animal was scored where the
   objects had been (XC-402). Gaze is judged against the windows as drawn on each frame, with no
   grace across a move, and an `Update` or a `Show` that draws the array as no array leaves them
   where the objects were last drawn, which a task scoring them then is warned of at load
   (`windows-left-behind`); a position per eye or a disparity moves no window, which stays about
   the array's cyclopean position, and a task scoring one where the array can be drawn so is
   warned of that at load (`cyclopean-windows`); an `Update`'s array is held to the array checks
   a `Show`'s is (`target-outside-array`, `crowded-array`, and `undeclared-window` for an object
   only it has) and counted in the review report's windows table; and a saccade to
   `<of>.distractor` is judged at every distractor, each for its own eye, where it had been judged
   at a stand-in window at the target (EYE-29, engineering defaults).
   *Note, 2026-10-30 (the PI, XC-410):* **a saccade counts for a state only if it began in that
   state, and it is judged where it landed** ("Only during the state"; "No; it must start in the
   state": "one that began before the state is anticipatory, as an early response would be"; "No;
   judged where it landed": "A saccade to X lands in X's window at the moment it lands."). A
   `SaccadeTo` or `SaccadeOnset` takes a saccade only if its onset, the detector's first sample of
   it, is on the state's first frame or after (for a `SaccadeTo`, superseded on 2026-11-07 by the
   PI's answer of 2026-11-06, "Count it both ways": the note of 2026-11-07 below; EYE-19, its
   revision of 2026-11-07) -- the frame the state's guards are first asked on and its entry actions
   first drawn, which the loop tells the world (`run.World.began`) -- and a `SaccadeTo` judges it on
   the frame it lands, against the windows drawn then, and never after. So
   an object shown or moved onto where an earlier saccade landed does not take it, where it had on
   the frame it was drawn there, and a saccade landing beside a window is not taken when gaze drifts
   in. **One saccade carries** (widened 2026-11-07 to any saccade in flight when a state begins: the
   note of 2026-11-07 below; the PI, the same day: "Yes, that one saccade carries": "Only the
   saccade whose start ended the previous state carries over. Intrasaccadic-displacement designs can
   then score where it lands. Every other earlier saccade still never counts."; and "Yes, carry it
   too": "A state ended by a timer counted from a saccade's start passes that same saccade to the
   next state, as a state ended at the start does. Delayed intrasaccadic jumps can then score where
   it lands."): when a transition is taken on a `SaccadeOnset`, or on a timer counted from one
   (`After(t, since=SaccadeOnset())`), the saccade whose onset satisfied it carries into the very
   next state, where a `SaccadeTo` may take it on the frame it lands, against the windows drawn then
   -- an `Update` on that transition has moved them -- but no `SaccadeOnset`, its onset having ended
   the state before; the carry ends when that state is left, landed or not (superseded on
   2026-11-07 by the PI's answer of 2026-11-06, "Count it both ways": the note of 2026-11-07 below;
   EYE-19, its revision of 2026-11-07). **It counts there only
   if the detector puts its eye at rest on that state's first frame or after** (its stop field,
   `Saccade.stop`, as `saccade.detect` reports it; the controller's ruling on the review's I1,
   engineering): one whose eye stopped before the transition landed in the earlier state,
   whichever edge took it, where until then it carried while the detector's run was still open,
   two samples more. A transition on any other
   guard carries nothing (the loop tells the world which guard took it), but an `Exited` since
   2026-11-04, the note below (superseded on 2026-11-07 by the PI's answer of 2026-11-06, "Count it
   both ways": the note of 2026-11-07 below; EYE-19, its revision of 2026-11-07). And a clock
   started by a
   saccade's onset takes nothing: its own state's `SaccadeTo` can still take the saccade if it lands
   before the timer ends, and its `SaccadeOnset` edge still fires on it, a `SaccadeOnset` being
   satisfied on the frame the saccade is confirmed by every one of the state's asking then (the
   controller's rulings, engineering; the review's M1). An object moving onto the eye still counts
   as arriving for `Entered` and `Exited` (EYE-19 and EYE-29, revised).
   *Note, 2026-11-04 (the PI; the XC-410 review's M3):* **a saccade under way as the eye leaves a
   window carries too** ("Carry it over (Recommended)": "A saccade already under way when the eye
   leaves a window counts in the next state, as an onset already does: the movement that ended the
   state is the response."). A state entered when gaze leaves the fixation window (`Exited("fix")`)
   and asking for a saccade to the target had never scored one on a rig, the saccade having begun
   in the state before. So a transition taken on `Exited` carries the saccade the detector puts in
   flight on that frame, its onset before the next state's first frame, into that state, for its
   landing alone, on the onset carry's terms: a `SaccadeTo` takes it on the frame it lands, against
   the windows drawn then, if the detector puts its eye at rest on the state's first frame or
   after, and no `SaccadeOnset` does, even when the detector confirms it only after the exit. An
   `Exited` with no saccade in flight carries nothing (gaze drifting out of a window after its
   saccade has stopped); the carry ends when the state is left, landed or not, unless by another
   `Exited` with the saccade still in flight, which carries it on (EYE-19, revised that day;
   `wl_xcon/gaze.py`, `Tracked.began`; how the carry ends superseded on 2026-11-07 by the PI's
   answer of 2026-11-06, "Count it both ways": the note of 2026-11-07 below; EYE-19, its revision
   of 2026-11-07). *Narrowed 2026-11-06 (the controller's ruling on the
   review's I1), superseded the same day by the PI:* an exit carried only a saccade whose onset,
   the detector's, fell in the state the `Exited` edge ended, or one carried into that state.
   *Widened 2026-11-06 (the PI, asked in the UI whether a saccade that started before the go cue
   should count: "Yes, count it", "Widen the carry so a saccade already under way before the cue
   counts where it lands"):* an `Exited` edge carries the saccade in flight on its frame -- by the
   detector's onset and stop, its run holding that frame -- whatever state its onset fell in, so
   an anticipation relayed by an exit counts where it lands, however many states back it began;
   the rest of the carry stands (its eye at rest in the next state; through a second `Exited`
   that same saccade alone, still in flight; never a `SaccadeOnset`'s; ended at the next
   transition, this last superseded on 2026-11-07 by the PI's answer of 2026-11-06, "Count it both
   ways": the note of 2026-11-07 below; EYE-19, its revision of 2026-11-07). A state that asks for a
   saccade itself still counts only one begun in it (superseded 2026-11-07: the note below). A
   transition taken on `Entered` carries nothing (EYE-19, its revision quoting the PI; superseded
   2026-11-07: the note below).
   *Note, 2026-11-07 (the PI's answer of 2026-11-06, asked in the UI whether a go state that
   itself waits for the go saccade should count one begun just before the go cue: "Count it both
   ways": "The same eye movement scores the same whichever way the task is written: a saccade
   already under way at the go cue counts where it lands. The rule that a saccade counts only in
   the state it began in gets one exception: a saccade in flight when the go cue's state
   begins."):* **a saccade in flight when a state begins counts in that state**, for its landing
   alone. The engine cannot know which state is the go cue's, so it is any state, whatever edge
   entered it, a timer from the state's entry and `Entered` included: the onset, timer and exit
   carries above are one rule, the two sentences before this note no longer hold, and each sentence
   above that the rule supersedes is marked so in place (review 9 of the saccade rules, its M2,
   2026-11-07). "In flight"
   is the exit carry's (the detector's onset on or before the transition's frame, its eye not at
   rest until the new state's first frame or after, judged when it lands); the rest stands (its eye
   at rest in that state; never a `SaccadeOnset`'s there; carried on by a further transition while
   still in flight, ended by one after its eye stopped). So a state left on a `SaccadeOnset` for
   one that asks where the eye lands still waits, through a saccade begun before it, for the next
   (EYE-19, its revision of 2026-11-07; `wl_xcon/gaze.py`, `Tracked.began`). **For a `SaccadeTo`
   the in-flight rule is the whole rule** (review 9 of the saccade rules, its I1, 2026-11-07): a
   stop always follows its onset, so a `SaccadeTo` counts any saccade the detector puts at rest on
   or after the state's first frame, wherever its onset fell, and XC-410's "it must start in the
   state" now governs only a `SaccadeOnset`, which a carried saccade never satisfies; XC-410's own
   case, a saccade begun the frame before a plain timer's state and landing in it, scored no
   response and now scores where it lands. **The PI answered both on 2026-11-07, asked in the UI**
   (EYE-19's revision of that day). Whether a state that waits for a saccade to the target counts
   any saccade whose eye stops there, wherever its onset fell: "Yes, count where it lands
   (Recommended)". Whether a saccade in flight as a go cue's state begins should satisfy that
   state's `SaccadeOnset` (the onset relay): he gave a principle, "if a saccade starts during a
   cue, before the go period, that would be an early saccade error", and of a saccade that starts
   a little before the fixation point goes off, still in the window then: "if it is still in the
   fix window when the fix dims (go cue), then it is fine". It is built so, a `SaccadeOnset`
   keeping to a saccade that begins in its state; a state a timer or a completed hold begins whose
   `SaccadeOnset` edge goes on to another state gets a warning at load (XC-455, not built yet).
   The world is told each state's first frame and no longer the edge that entered it.
   *Note, 2026-11-16 (the PI, trying demo mode: "If I am already at the center, i shouldn't have to
   leave and reenter"):* **an eye already inside a window as its state begins has entered it.**
   `Entered` fires on a state's first judged frame -- the first on which the loop derives gaze
   edges, not one frozen inside a blink or tracker-loss grace -- if gaze is inside the window then,
   and on any later frame on gaze coming in from outside, as before. Membership is judged on every
   frame whatever the state, so an edge against the frame before had made an eye that rested at the
   center through the pop-out's blank before the fixation point invisible to `Entered("fix")`, and
   the trial waited for it to leave and come back. Every `Entered`, every state, every window (the
   controller's ruling, engineering; it is EYE-29's object moved onto where gaze is, entered with no
   eye movement). `Exited` is unchanged: an eye outside a window as its state begins has left
   nothing, and one leaving on the state's first judged frame, inside on the frame before, has left
   it. Holds are unchanged: entering a state clears every hold, so a hold after an `Entered` taken
   on a state's first frame counts from its own state's first frame. Such an `Entered` carries a
   saccade in flight as any edge does (the note of 2026-11-07 above). (EYE-30; `wl_xcon/run.py`.)
8. **Off the field**: only when declared; check 8 grows to test extents (XC-143, XC-144).
9. **Head-free chaired sessions**: nominal head position, recorded and listed; a task may require a
   fixed head.
10. **Manual RF mapping's view**: a live schematic in the console. Its markers lag the bar by the
    neuron's latency [@schmolesky1998signal; @thompson1996perceptual] plus the operator's reaction, so
    receptive fields are reconstructed from the per-frame record, not from the markers
    [@ringach1997subspace; @chichilnisky2001simple].

## 6. When (N§3, N§R3)

1. **The session's rate** comes from the display's reported mode, checked against the rig file, and is
   carried in the session and in the load-time checks; a task file is checked at each rate it may run at
   (240 and 120 Hz) or at its declared required rate [@bridges2020timing; @elze2010misspecifications].
2. **Durations are converted to frames once, at load**, and the loop compares frame counts (today it
   compares elapsed seconds, which rounds up and drifts with a measured period)
   [@elze2010misspecifications]. An ordinary duration rounds to the nearest frame, recorded as shown.
   **A duration that is a design level** (a factor level, a sequence's item period, a procedure-stepped
   duration) **is exact by default**: whole frames at the session's rate, or refused at load with the
   nearest valid values listed; two levels landing on one frame count are refused; procedures on time
   step in frames. A sequence declares whether it rounds per item or on cumulative onsets.
3. **A late frame never stops a trial**; the record marks it [@bridges2020timing].
4. **Temporal modulation**: sine at any frequency, sampled per frame; square-wave flicker needs whole
   frames per half-cycle [@elze2010misspecifications].
5. **Onset**: the record holds each frame's start and each stimulus's **vertical extent**. The screen
   scans top to bottom (Blur Busters, read 2026-10-07; UNVERIFIED for this panel), and both setups put
   the light sensors at the bottom, so V1 measures the scan delay with patches top and bottom and
   analysis applies it across the stimulus's extent [@dimigen2026advantages; @saunders2014direct;
   @wang2011lcd; @elze2010misspecifications].
6. **Sequences** (RSVP [@potter1976shortterm], predictive, masking streams): a sequence stimulus or one
   state per item.
7. **Motion paths**: straight sweeps, pursuit targets [@fuchs1967saccadic], waypoint paths, seeded random
   walks.
8. **The longest trial is 5 minutes** (the loop's frame cap derived from 300 s at the session's rate); a
   trial reaching it is recorded as today's `"hang"` category, which `resume`, `health` and the page
   already read. Longer presentations use the continuous mode (§13.6). **Inside a long trial, stop,
   pause and the welfare limits are checked about once a second**, off the frame path (N§R6).
   *Engine build C2a, 2026-10-18* (plan `docs/superpowers/plans/2026-10-11-engine-c2a.md`): the cap
   is `run.LONGEST_TRIAL_S` at the session's rate (`run.longest_trial_frames`, `run_trial`'s default),
   where it was 100,000 frames, about 417 s at 240 Hz. A trial reaching it is recorded `hang` and
   counts as **a missed acquisition** (the PI, 2026-10-11: "it isn't a fixation break, it is a missed
   acquisition"): counted as no fixation is (`task.HANG_COUNTS_AS`), so owed by a structure's table and
   repeated like a fault, while the flat run's table (`scheduler.EVERY_TRIAL`, every live run until
   C2b) spends it and it is one of the N (XC-287, closed); the console's changes feed says which trial and what became of it, a warning. The
   once-a-second checks inside a long trial are not built (XC-373).
9. **Between trials**: what the task declares (the background by default).
10. **Contingent changes record their delay**: decision time minus the sample's capture time (on the eye
    PC's clock once aligned), plus the frame's start, plus V1's scan delay at the stimulus's height,
    plus the panel latency V1 measures [@saunders2014direct; @dimigen2026advantages]. Until V1 and V3
    exist, the figure is labeled a lower bound. A task may declare a maximum; trials past it are marked.
11. **A non-aging foreperiod** declares its minimum, mean, maximum and tail rule; the review report's
    timing diagram plots the hazard it actually produces (a truncated exponential's hazard rises near
    its maximum)
    [@westerberg2020priming; @han2022revisiting; @janssen2005representation; @ghose2002attentional].
12. **Every trial records the time since the last interruption** (pause, interlude, display restart,
    generator wait) and its realized interval before the stimulus; a block may declare what it does on
    resuming after one (e.g. rerun an initial adaptation)
    [@patterson2013distinct; @janssen2005representation].

*Engine build C3, 2026-10-30* (the C3 spec §3; the PI, Q2, "Draw again (Recommended)"): **item 11 revised** -- there is one tail rule, not one each task declares: a non-aging wait drawn past the maximum is drawn again, so every wait falls between the shortest and the longest. The review report's plan tables give the hazard the declared numbers produce across the range against the flat rate, and the declared and realized averages ("mean" being the constant-hazard wait's own, before redrawing); its timing diagram stays build C8's (§18.1). These describe the declared distribution, not the rig, and carry no timing claim.

*The pop-out revision, 2026-11-19* (its design §3 item 5; plan `docs/superpowers/plans/2026-11-16-popout-revision.md`, Task 2; decisions.md TSK-78): **a state whose wait is zero lasts no frame.** The loop took one edge a frame, so a state whose plain `After` resolved to 0 lasted one frame, and with `go_delay` 0 the array and the go fell a frame apart where the PI asked for one frame. Now the edge that enters such a state takes that `After`'s edge on the same frame, its actions drawn on the same next frame as the entering edge's and the state's entry actions, after them; no other edge of the state is judged; the state is still visited and the world is told the next state's first frame. At most one such pass a frame, so a cycle of zero waits ends on the longest trial (item 8). A wait above zero counts from the frame after its state is entered, as before, and the start state is judged from frame 1 (`run._Loop.passes`, built between trials; `_Loop._take`).

## 7. Color and luminance (N§4, N§R4, N§R5)

1. **The default calibration is standard sRGB** (the panel in its sRGB mode; how closely it follows the
   standard is UNVERIFIED until measured, and the warnings list says so) [@stokes1996standard;
   @iec1999multimedia; @abuhaila2025recent].
2. **In a recording session the default calibration is refused for any task that specifies a color (DKL,
   cone contrast, xyY) or makes contrast a design factor or a procedure-controlled value**, read from
   the task file (N§R4) [@brainard2002display; @abuhaila2025recent]. Training and piloting run on it
   with the warning.
3. **Isoluminance needs a measured calibration**; against the calibration's named observer that is
   enough (N§R4; offered against: a per-animal measured null) [@cie2015fundamental; @sharpe2005luminous;
   @gegenfurtner1994chromatic]. `visual_search` keeps its isoluminant colors and waits; a plain-color
   training variant loads on the default.
4. **Color spaces**: xyY (absolute); **cone contrast** (ΔL/L, ΔM/M, ΔS/S about the background, for
   cone-isolating stimuli); **DKL, defined in cone-contrast terms with one stated normalization**
   [@cie2018colorimetry; @brainard1996cone; @derrington1984chromatic; @macleod1979chromaticity].
   **Realizability is tested by full conversion to primary weights in [0, 1]** for every space,
   replacing `photometry.unrealizable`'s `magnitude() <= max_cone_contrast` test for DKL, which passes
   chromatic contrasts the panel cannot make [@brainard2002display; @brainard1996cone].
5. **The default background is black**; a task using DKL, cone contrast or Weber contrast declares its
   own non-black background [@brainard1996cone; @pelli2013measuring]. The calibration is measured at a
   reference background; limits for a task's own background come from the full conversion, not from a
   stored maximum [@brainard1996cone; @brainard2002display].
6. **The transfer is a measured table** per channel [@brainard2002display]. **One calibration for the
   whole panel**; the stereoscope's two eyes are assumed equal (N§R4, offered against: measuring each
   eye's mirror path). *Stated limitation*: an imbalance between the eyes (panel halves, mirror losses,
   uneven OLED aging, e.g. under one-eyed Mondrian masking) appears as an eye-dominance effect belonging
   to the rig; dichoptic tasks should counterbalance the masked eye across sessions [@zhou2013effect].
7. **The brightness limiter**: overall brightness capped so ABL never engages, at a level V9 measures,
   including V9's cross-half test (one half's fill dimming the other); a display exceeding it is refused
   [@dimigen2026advantages; @abuhaila2025recent; @brainard2002display].
8. **Output is 10-bit**, verified at V1; **dithering, if it is the fallback, is on the warnings list**
   and is deterministic so the exact drawer models it [@brainard2002display; @pelli1991accurate;
   @tyler1997colour; @allard2008noisybit].
9. **Cone fundamentals**: one lab-wide default, **Stockman & Sharpe's 10° (CIE 2006)**; a task may name
   the 2° set for foveal work (N§R5) [@stockman2000spectral; @cie2006fundamental;
   @stockman2023formulae]. No standard macaque set was found to prefer: macaque and human L and M cone
   spectra are "virtually identical" (Schnapf, Kraft, Nunn & Baylor 1988, Vis Neurosci 1:255-261;
   checked 2026-10-07, attribution corrected 2026-10-08 — Baylor, Nunn & Schnapf 1987 is the macaque
   single-cone paper; `docs/research/2026-10-08-engine-a2-color-research.md` §0, §5)
   [@schnapf1988spectral; @baylor1987spectral]. The spectroradiometer's spectra are stored in each
   calibration, so any named set converts from them [@brainard2002display].
10. **A calibration never expires** but carries its age [@brainard2002display; @dimigen2026advantages;
    @spitschan2018method]; past 30 days it is a warning.

*Engine build B, 2026-10-08* (plan `docs/superpowers/plans/2026-10-08-engine-b.md`): the default's
white is the sRGB standard's 80 cd/m² (the PI's answer to the plan's Q1), so the reference tasks'
luminance settings run 0-80 cd/m² until a panel is measured. **On the default, every DKL color is
refused in every kind of session until build A2** (call 9): an isoluminant one as
`isoluminance-on-default` (item 3), any other as `dkl-on-default`, since a DKL color becomes light
only through the cone fundamentals A2 adds; this is stricter than item 2's training and piloting.
Until build C, item 2's "makes contrast a design factor or a procedure-controlled value" is read as
any light, contrast or opacity a parameter sets (Q2; call 24), so no reference task records on the
default. A measured calibration is one JSON record, never executed (Q4; ADR-0011); "past 30 days"
is an age of 31 calendar days or more (call 3).

*Engine build A2, 2026-10-10* (plan `docs/superpowers/plans/2026-10-09-engine-a2.md`): cone
colors convert through the CIE 2006 10° fundamentals, the CIE's table bundled (A2's Q3; ADR-0012)
and the observer unadjusted, its parameters recorded (Q4); a DKL number is the hybrid (Q1), `lum`
luminance contrast and `l_m`, `s_lm` pooled cone contrast, isoluminance under V_F,10 (Q5); a cone
contrast (`ConeContrast`) is added. On the default they convert through the inverse of the CIE's
LMS-to-XYZ_F,10 matrix, recorded as outside its definition (Q2), the luminance held there being the
standard's CIE 1931 Y; on a measured calibration through its primaries' spectra, and a record
without them converts none. Item 4's realizability is full conversion against each lit value of
the background, a measured transfer being black-subtracted (ADR-0011, amended), and a contrast's
extremes are held to the panel too; `max_cone_contrast` is gone. Item 5: a cone color on a
background that is or can be black is refused, and one between two eyes' backgrounds that differ.
Build B's `dkl-on-default` is retired, as its call 9 foresaw: a cone color that claims no
isoluminance loads on the default in training and piloting under `color-on-default`;
`isoluminance-on-default` stays, read at every value a parameter can take, and a DKL color or a cone
contrast whose luminance contrast can be within half a percent of 0 while a cone changes claims it
(the PI's answer to the plan's Q2). The search task's scene is the PI's answer to its Q1: his 2023
red and green on a D65 gray at their own luminance, one level for all rigs, 16 cd/m² until the
panels are measured (XC-310).
This supersedes item 3's "`visual_search` keeps its isoluminant colors and waits" and build B's note's
"until build A2" (that note stays as written; it was true of its date).

*The PI's rulings on XC-352, 2026-10-11* (`docs/research/2026-10-11-xc352-refusal-audit.md`; built
by `docs/superpowers/plans/2026-10-11-warnings-over-refusals.md`): item 2, on the default a task that names a color or whose
settings set a light is a warning in recording too, the session's config.json naming the default
("a warning in recording too", A21); item 3, isoluminance on the default is "a warning everywhere",
saying the colors are only nominally isoluminant on an unmeasured panel (A19); item 4, a light the
panel cannot make is a warning naming the light it shows, the exact drawer clipping it and giving
the light shown ("a warning, and the drawer records the light actually shown beside the one asked
for", A20; recording it per frame waits on builds E and F, XC-370); A2's "a record without them
converts none": a measured calibration without spectra converts cone colors as the default does,
with a warning (E3); build B's record that will not load: the default stands in for it, with a
warning (E1); item 10, a calibration dated after today is a warning in every kind (E2). The search
task's isoluminant red and green, just outside the sRGB standard's gamut, run on the default with
both warnings.
Item 9's 2° set for foveal work is not built (XC-302); the record's second
luminance waits on build F (XC-305).

## 8. Sync and evidence (N§5, N§R3, N§R5)

1. **The flip patch** alternates every refresh. **The task patch toggles on every change** (§3.3):
   every onset, offset and declared update, and **each item of a sequence** (N§R3); never for
   live-driven values or frame-dependent content. The record's frame numbers say which change each edge
   was, and a per-trial check matches task-patch edges against logged changes, as §8.4 does for the flip
   patch.
2. **Event codes go out at the decision**; the light sensor gives the exact time [@hwang2019nimh;
   @bridges2020timing; @elze2010achieving; @ibl2021standardized].
3. **Stimulus codes are task codes, as S2 §5.1 planned** (N§R5): `STIMULUS_ON`, `STIMULUS_OFF` and
   `STIMULUS_CHANGED`, allocated once in wl-xtasks' range for every task; which stimulus each was is in
   the record by frame; a group is one code; no amendment to wl-preproc's frozen codec. Tasks' own
   onset codes (`FIX_ON`, `TARGET_ON`) stay.
4. **Frames are matched to the recording** [@siegle2021survey] by counting flip-patch edges from each
   trial's start code, checked against the trial's length. **The continuous mode strobes an
   anchor code about once a
   second** and the screen log records the frame each was strobed on, so a miscount is confined to one
   interval and located.
5. **The screen log**: every change with its frame and full resolved description; every live-driven
   value per frame; seeds; and **the display's per-refresh report of which content it showed**
   [@asaad2008flexible]. **A late
   frame repeats the previous content for one refresh, and the sequence then continues from where it
   was** (the loop never skips a frame number); m-sequence and other reverse-correlation trials with any
   repeat are marked [@reid1997use].
6. **The console shows frame timing per trial**, at boundaries.
7. **A frame-clock fault**: a warning and a warnings-list entry, affected trials marked [@nwb2026nwb], the session
   goes on (acceptable in every session kind).

## 9. Media and sound (N§6, N§R5, N§R6)

1. **Sounds play through two of the task PC's PCIe-6343 analog outputs** (4 on the card, NI, read
   2026-10-07; the card runs on its own clock, not the recording's) [@hwang2019nimh]. **The wl-sync
   board is asked to
   bring them to a line-out** beside the existing speaker tap (§21). The output is armed at the decision
   and **started by the task patch's next edge**, which marks the frame the visual change lands on (at
   the bottom of the screen); a task may declare an offset, including the scan delay to the stimulus's
   height. **The actual onset is measured into the recording by the speaker tap** (V7)
   [@babjack2015reducing; @bridges2020timing]. Speaker-to-ear
   delay is acoustic and not in V7.

> **Amended 2026-10-11 (the ask was sent to wl-sync that day, `5ca9891`):** this said the line-out sits "beside
> the existing speaker tap". **wl-sync has no speaker tap**: backlog XC-089 (a misc BNC assigned to the audio
> verification tap) is unassigned, and its misc BNCs are input-only by construction (an output port "would be a
> respin", its breakout spec line 990, as wl-sync's reply reads it); it also found no task-PC analog-output net
> in its hardware README. So the line-out is XC-327 and the tap that measures the onset is XC-089, two separate
> asks, and the line-out may be new copper or may be nothing if the card's connector can feed the amplifier.
> The decision itself (sound from two analog outputs of the PCIe-6343, started by the task-patch edge) is
> unchanged. The text above is left as approved.

> **Amended 2026-10-18 (wl-sync's reply, `9e60ed6`;
> [its answers](../../pending-wl-sync-amendments.md#answered-2026-10-18--wl-syncs-reply-at-9e60ed6)):** the line-out is
> new copper on wl-sync's board, committed before layout, and the tap is `A_MISC3`, which the task PC's card also
> records (AI8). **`PD1_COMP` reaches the task PC on P0.27, which cannot start the analog output** (NI's AO Start
> Trigger sources are PFI lines, RTSI, internal triggers and the Change Detection Event); wl-sync is adding a
> buffered copy on a PFI line and will name it when the copper is drawn (XC-327). The decision is unchanged.

> **Amended 2026-10-18, later (wl-sync's `0683ad6`, its `HANDOVER-wl-expcontroller.md` section 7 and
> `hardware/breakout/line-out-and-pfi-copy.md`; [our reading](../../pending-wl-sync-amendments.md#answered-2026-10-18-later--xc-327-is-drawn-wl-sync-0683ad6)):
> XC-327 is drawn and closed.** The line-out is **J57, a dual BNC on the back face**: first port AO 0 (left),
> second AO 1 (right), Connector 0 pins 22 and 21, each through 100 Ω (under 1% of amplitude into a line input of
> 10 kΩ or more, wl-sync's calculation), shells on AO GND only. The buffered copy of `PD1_COMP` is **on PFI 7**
> (Connector 0 pin 38; 3.3 V high against the card's V_IH of 2.2 V, about 0.2 V low against V_IL of 0.8 V, wl-sync's
> design figures); P0.27 still carries `PD1_COMP`. **The engine's hardware configuration of the card therefore
> carries two obligations**, which no code of ours meets yet because none configures an NI line (checked
> 2026-10-18); they bind build G's audio output and the card's configuration at rig bring-up:
> 1. **Start the analog output from `/Dev/PFI7`, never configure PFI 7 as an output, and never route it to a
>    counter.** The sync board drives that pin; a counter task with default routing would drive its own
>    default output pins (PFI 12 to 15, why PFI 7 was chosen) or take PFI 7 as counter 3's AUX input.
> 2. **Keep the analog-output amplitude inside the amplifier's input range.** The card swings ±10 V
>    (0.2 Ω, ±5 mA); nothing between it and the amplifier limits the amplitude except the 100 Ω series resistor.
>
> The unverified item "which connector carries the 6343's analog outputs" (the list of unverified hardware facts after §24) is answered on paper by wl-sync's
> citation of NI's Figure A-5 (Connector 0), not by a card on a bench. No latency is claimed for the start
> trigger: V7 measures it. The decision is unchanged.
2. **Simple sounds are made from parameters**, rebuilt from the record; files remain for recorded sounds.
3. **Movie soundtracks** play when a task asks, in step with the frames.
4. **Media live on lab storage** by checksum; the rig keeps a verified local copy; the set's identity is
   recorded (XC-027).
5. **Media load per run**; a run whose sets do not fit is refused at its start, with the numbers.

## 10. The drawer (N§7)

1. **The GPU drawer matches the exact definition within one output level** per pixel.
2. **Edges are smooth and sub-pixel** [@bach1997antialiasing; @bach2001freiburg].
3. **A pattern near the pixel limit** is allowed with a warning [@shannon1949communication;
   @merigan1990spatial].
4. **The core is Rust**, a separate process (§3.1), held to the exact definitions by the match tests and
   V1; **tests carry its review**.
5. **Graphics interface**: Vulkan offers direct-to-display (`VK_KHR_display`) and presentation timing
   (`VK_EXT_present_timing`; Phoronix reported NVIDIA's Linux driver supporting it, read 2026-10-07;
   UNVERIFIED for the RTX 5070 Ti). **The spike** (build S) draws a Gabor, both patches and two eye
   viewports through a Rust core, compares offscreen output with the exact drawer, measures the code it
   took, and checks NVIDIA's documented support; **timing waits for Linux and an NVIDIA card** (the PI's
   machine, over SSH, once it is on). On a Mac, Vulkan runs through MoltenVK and says nothing about
   timing (P4a).
   *Spike S, 2026-10-07* (`docs/measurements/wh-dws0/2026-10-07-vulkan-spike/`): on the PI's desktop
   (an RTX 4080 SUPER, driver 615.71.09 — not the RTX 5070 Ti, for which support stays UNVERIFIED) the
   off-screen Rust core matched the exact drawer within 2.6e-5 cd/m² (about 0.0003 of a 10-bit step on
   a stand-in 0-100 cd/m² scale), and the driver exposes VK_EXT_present_timing (presentAtAbsoluteTime
   included) with IMAGE_FIRST_PIXEL_OUT on its display surface; the on-screen timing run waits for the
   PI at a text console.
6. **Prior art**: vstimd is AGPL-3.0-only; **no code is reused**, only ideas (direct display, a post-flip
   vblank wait, landing reports, a renderer-owned patch, a no-op renderer for CI).
7. **ADR-0002**: our drawer is built now so V1 compares it with PsychoPy on day one; V1 chooses
   [@bridges2020timing; @peirce2019psychopy].

## 11. Lifecycle (N§8, N§R3)

1. **The display process starts at boot** as a system service and restarts itself if it dies.
2. **Black when no session runs.**
3. **If the display process dies during a trial**: the trial returns `Outcome.FAULT` (a non-exception
   path, so the run is not ended), the display restarts, and the session **pauses** at that boundary,
   recorded as a pause by **a system actor** (a new actor kind beside `Box` and `Member`). If it dies
   between trials or while paused, the session pauses (or stays paused) until it is back. A run that may
   pause by itself (a display in use, auto-pause on) needs `PAUSE` and `RESUME` in its allocation; the
   pre-flight refuses it otherwise.
4. **A windowed display** is labeled "development: not timing-valid" and serves simulations, demo mode
   and tests only.
5. **The pause screen**: declared per task; by default **the task's background when it has a non-black
   one**, black otherwise (N§R3). The flip patch still alternates.
6. **The screen and its mode are checked** against the rig file: panel identity, resolution, refresh,
   bit depth, **and the panel's care features** (pixel shift, its brightness mode, the proximity sensor,
   variable refresh, which must be off) [@asus2026rogb; @asus2026rog;
   @dimigen2026advantages; @poth2018ultrahigh; @saunders2014direct], recorded at bring-up; a mismatch is
   a warning.
7. **After a graphics change**, the warnings list says so until a matching V1 exists [@bridges2020timing;
   @plant2016reminder].
8. **The OLED's own maintenance** is scheduled outside sessions, or a session refuses to open while it
   is due [@dimigen2026advantages; @asus2026rogb; @asus2026rogd] (UNVERIFIED whether the rig's
   panel allows either: the PG32UCDM3 since 2026-12-01, the PG27UCDM before).

## 12. Calibration procedures and test screens (N§9, N§R5)

1. **The color instrument is a spectroradiometer** [@brainard2002display]; calibration is automated from
   the console (build J).
2. **The eye tracker's calibration is required at every session start** (S5 §7) [@kimmel2012tracking]:
   the thirteen-target constellation before any task; no first task without a validated map; calibration
   epochs inside tasks track drift [@hornof2002cleaning]. **It is its own early build (T)**, needing
   only the display and the tracker, before the first animal session; it does not wait on the
   spectroradiometer.
   *Amended 2026-12-12, the PI (the eye-calibration block's design,
   `2026-12-12-eye-calibration-block-design.md`, §2, §7 and §8; EYE-06, EYE-09)*: nineteen dots in direct view,
   thirteen in the stereoscope. **"No first task without a validated map" is replaced by a warning a person
   accepts by name**, and a poor result by four choices, each recorded. Drift is followed by each task's own
   central fixations, not by calibration epochs inside tasks; the dots can be run again in the middle of a
   task. Built on the rig's trial loop (`calblock.py`).
3. **On the stereoscope, the calibration is two monocular grids** (the PI's method) [@cox2019temporal;
   @mitchell2022stimulating; @dougherty2021binocular]: the grid shown to each eye in turn; each eye's
   map fitted from its own grid; and, from the covered eye recorded during the other eye's grid, **the
   offset between the eyes at each point is reported** (mirror misalignment plus the animal's phoria)
   [@svede2015monocular]. **No threshold: the experimenter accepts or not, and the acceptance is
   recorded** (N§R5).
4. **wl-preproc must be able to read these calibrations** (an ask, §21): a monocular grid's eye, the
   session-start block marked with the calibration task's code (101, `gaze_calibration` in wl-xtasks,
   2026-12-23), interlude recalibrations as
   `CALIBRATION_START`/`END` epochs, and the target positions they use.
5. **Before every session**: a quick frame-timing check and the light-sensor test
   [@plant2004selfvalidating; @bridges2020timing].
6. **Records committed per rig** under `docs/measurements/<rig>/`, each with an id.

## 13. Structure (N§10, N§R1, N§R6)

1. **A task's plans live in its task object**; the operator chooses among them at run start.
2. **The operator may edit freely** (conditions and block types added or removed), each change recorded
   and **checked exactly as the task file is**, refused if it fails.
3. **Several trial structures per task**, each condition naming its own.
   *Engine build C1, 2026-10-11*: a task object holds several structures, its settings one set and
   its structures written for one setup; a condition naming its own is build C2's, and until then a
   run plays one block of the default structure.
   *Engine build C2b, 2026-10-20*: each condition names its structure (`Condition.structure`), the
   default where it names none, and is counted by that structure's table unless its block has its
   own; a trial's row names the structure it played.
4. **Interludes** (a recalibration, a quick RF map, a rest): the run steps aside and returns to the same
   block. An interlude's trials keep the session's trial numbering but belong to no block, and record the
   task they ran.
5. **Blocks follow a block-sequence policy** (replacing a fixed list): fixed, cyclic, seeded and
   balanced, or by criterion with advance and fall-back
   [@asaad2008flexible; @nimhmonkeylogic2026task; @berger2018standardized]. A block ends on a number of
   trials, every condition's target met, a performance criterion, or a time limit. `taskd`'s guard
   against a spinning plan becomes a per-advance progress check.
6. **The continuous mode**: its own trial-less mode for long presentations. It can reward
   [@russ2015functional], insert probes on a schedule, change contingent on gaze or neural data,
   and take marks and pauses; it ends on a
   declared duration, its media ending, an operator stop or a criterion; it is analyzed as one epoch with
   timed events [@russ2015functional]. **Stop, pause and the welfare limits are checked about once a
   second inside it**, with a console update; it strobes anchor codes (§8.4); it declares calibration
   probes, or the record states the gaze map's age. Its record shape is designed in build K and asked of
   wl-preproc.
7. **A session program** lists the runs; the console offers the next; the operator may deviate.
   **Per-animal state** (programs, presets, last values, procedure state) **lives on lab storage**,
   synced to whichever rig runs the animal (animals sometimes work on both, N§R6), one writer at a time,
   **outside the folder whose `bounds.py` the rig executes**.
8. **A run ends** when its plan is done, on an operator stop, or at a time limit.
9. **When the animal stops working**: an alert; a console checkbox with a trial count turns on
   auto-pause (a system-actor pause, §11.3).

*Engine build C2b, 2026-10-22* (plan `docs/superpowers/plans/2026-10-19-engine-c2b.md`; the PI's
answers of 2026-10-19): **items 1, 5 and 8 built** -- a task's plans in its task object, chosen at
run start (the page preselecting the first plan for a session's first run and the plan last run for
its later ones, a plain last run repeated as the plain run, the plain run kept as a choice:
"Preselect first, keep plain", "The plan last run"; `wlx run --plan`); block orders fixed, cyclic,
balanced in shuffled rounds within each run ("Shuffled rounds") and plain random ("Both, as two
choices"), each random order drawn from the run's recorded seed, a balanced round never starting
with the type just played ("Never back-to-back"), and by criterion: up on a stage's own rule,
back one stage, started fresh, on the
plan's fall-back rule, judged once its window of answers is in and on each trial's first answer
only ("First answer only"; a broken hold where the stage scores one, "Yes, the same"; a break on a
catch trial always, §16), the top
stage working on ("Same, but top keeps going"), and a stage whose time runs out moving on whether
or not it passed ("Move on anyway"), the top stage's own time limit ending the run. A block ends on
every target
used up and, as declared, a criterion, a number of trials (a trial and its drummed repeats one) or
a time limit. **Time limits** -- a block's and the run's, the run's written in the plan ("Yes, in
the plan") -- are read between trials on the time trials ran, pauses not counting ("Pauses don't
count"): the trial in flight finishes and pays ("Finish trial, then end"), a drummed trial waiting
is answered right first ("Finish the drum first", for both), and what a block still owed is
recorded as not run, "time ran out", the run's time apart from a block's own; neither is a welfare
limit, and a run they end is `completed`, never the out-of-cage stop's `limit`, its end row saying
why (`end_reason`). **The per-advance progress check**: a plan whose every block ended before it
drew a trial since the last one, or a block that cannot draw and does not end, ends the run with a
sentence ("End run with a sentence"), recorded as the run's end, not a crash. Item 5's citation of
[@berger2018standardized] beside "fall-back", and §15's beside progressions that "may step back",
rest on automated progression through levels from each animal's progress, which its abstract
states; that it steps back is UNVERIFIED (TSK-57). A person moves a run on a block or back one
("'Next' and 'back one'"), recorded with who. Interludes (item 4) are build C6's; the
operator's edits (item 2), C3's.

*Engine build C3, 2026-10-30* (the C3 spec §1; the PI, Q0, "A build right after C3
(Recommended)"): **the operator's edits (item 2) are not C3's.** Adding and removing conditions
and block types at the rig, and plans made there, are a build of their own right after C3, whose
brainstorm takes the questions C3 deferred (Q9a, Q9b). Two committed sources disagreed -- the C2b
plan's decision 38 ("Operator edits at the rig ... C3's") and the PI's split of 2026-10-11
(CHECKPOINT: "C6 programs, rig edits and interludes") -- and his answer is followed; C6 keeps
interludes and session programs.

*The pop-out search build, 2026-11-07* (its design, `docs/superpowers/specs/2026-11-07-popout-search-design.md`
§3.4; the PI's answers of that day, "Rig suggests, trainer confirms", "Hardest step reached, 80% there" and "Below
50% of the last 50"): **item 5's progression by criterion may be confirmed** (`ByCriterion(confirm=True)`; TSK-72):
no stage moves on its rules; between trials the rig suggests moving up where a stage's criterion is met on its
last answers given at its hardest step (its staircase, §15, at its last level, or any for a stage with none; an
answer at an easier level neither counting nor breaking the window), and back where the fall-back's is, each judged
on answers as a staircase classes them (TSK-33), a trial ending before the decision in neither window and one a
person's change eased never toward moving up. Each suggestion is a
change-log row (`suggested`) and the console frame's (telemetry schema 20), withdrawn as its bar stops being met; a
person confirms it with *next block* or *back one* naming it, or holds (`decline`, a `declined` row, the declined
move's window started afresh), and an answer to one no longer standing is refused with a sentence. Every stage works
on until a person moves the run; a stage's time running out still moves it up. The design's second dimension, the
pairing pool, is that build's next task.

*The pop-out search build, 2026-11-07, its Task 5* (its design §3.2 and §3.4; the PI's answers of that day, "A pool of
four", "Start with fewer, add more" and "Trainer picks at the prompt"): **a task may draw each trial's two looks from a
pool of pairings** (`task.Pool`, `Task.pool`; TSK-73), a second dimension of item 5's progression beside its stages.
The pool's setting is a whole number, the sum of the numbers 1, 2, 4 ... of the pairings it holds in the order the
pool declares them, so a person's `set`, a run's start and the wire carry it unchanged; one naming no pairing is
refused with a sentence at load, at a run's start and live. Each trial draws one of the pairings it holds, each as
likely, into the odd one's look and the distractors', each line marking both `drawn` `"pool"`; a repeat keeps its
pairing, and a person's value on either look holds it. Under a confirmed progression the stage's bar to move up,
judged over every pairing pooled, also suggests widening the pool (a `suggested` row of move `"widen"`, naming no
pairings), the stage's move first in one prompt that one hold answers whole; the trainer widens with a `set`, and any
change to the pool starts both bars afresh and leaves the staircase (§15) where it is. The pool carries into the next
stage.

*The pop-out search build, 2026-11-07, its Task 6* (its design §3.5 and §3.6, "the trainer picks"; the build plan's
Review Focus 4): **a run may start at a named block of its plan** (`start_block`, recorded in its start row, null for
the first, as wl-preproc accepted), the blocks before it there to move or fall back to; a block it cannot start at --
none of that name, no plan, an order that draws its blocks at random -- is refused before the run opens. The console's
start carries it through `Service._start`, welfare-listed, whose change the PI approved the same day. The pre-flight offers the plan's stages, each staircase's levels and the
pool's pairings to pick, the start sending only what a person changed, and shows the animal's previous session's end of
the plan, read from its record and never carried. **A resumed session's first run goes on from the run its process
stopped in** (no end row, or Ctrl-C): same task and plan, no start block named, it starts at that run's stage, the
staircase (§15) where its last step left it with its count, the pool, and a suggestion or widening still standing under
its own id, read back from the record by the engine's own rules; a person's held value and a repeat waiting are not
carried.

## 14. Variation (N§11, N§R1, N§R2)

> **Amended 2026-11-18 (the console settings build,
> [design](2026-11-16-console-settings-design.md)).** A person may also give a setting a form (`SetForm`) and, with
> the training switch at `full`, the full task's values sit where a condition's own value would (below a
> person's value and a person's draw); a draw of a setting with no declared range gives its own low and high.
> A setting's range is judged at its values, not at its declared bounds alone.

1. **Named conditions plus drawn values.** [@asaad2008flexible] A parameter is set by a condition or
   drawn, never both (refused at load).
2. **Factorial designs**: factors and levels, combinations minus exclusions, named from their levels.
3. **Orderings**: shuffled passes [@nimhmonkeylogic2026task]; weighted draws; limits on repeats;
   sequence-balanced [@aguirre2011de; @brooks2012counterbalancing].
4. **Distributions**: uniform; a weighted set; normal, truncated; a prepared list; a non-aging
   foreperiod (§6.11) [@han2022revisiting].
5. **Condition numbers are fixed per task** (XC-197): a condition keeps its number across runs, sessions,
   animals and both rigs; **numbers are assigned by the task's registry on lab storage** (one writer), a
   rig-added condition taking the next unused one; numbers never reused.
6. **Seeds**: fresh per run, recorded, replayable.
7. **A live edit to a value a condition sets wins**, and **the trial still counts toward its condition**
   (N§R2, offered against: not counting it). The parameter-change code goes out, and **the trial table
   carries an "overridden" flag** that wl-preproc reads (an ask, §21), so grouping by condition number
   cannot silently include overridden trials. The console shows which conditions an edit overrides.
   *Engine build C2b, 2026-10-20*: built but for the console's showing which conditions an edit
   overrides (build C3's live-edit layer): a value edited live in a run wins over the condition's
   for the rest of the run, setting it back not undoing that, and each trial's row lists the
   values overridden (`overridden`); until C3, the edit's line on the changes feed names the
   conditions it overrides. Condition numbers (item 5) wait for the registry, build C5 (the PI, 2026-10-19: "Wait for the
   registry").

*Engine build C3, 2026-10-30* (the C3 spec, `docs/superpowers/specs/2026-10-30-engine-c3-design.md` §2; the PI's answers of that day): **item 1 revised** -- "a parameter is set by a condition or drawn, never both (refused at load)" now reads block by block, because a condition may draw a setting from its own range ("Yes"; TSK-21): a setting is drawn by the block (its own draw, or the task's one it does not replace) or given by its conditions (each a value or its own range), not both; a block whose conditions give a setting the task draws must say so in its draws, or it is refused at load, naming the setting. The draw is written once for the task and a block may replace it ("Task default, block may replace"). **Item 7 revised** (the PI, 2026-10-30, Q7a, "Yes, a 'hand back' button (Recommended)"): a *hand back* button on each setting a person holds returns it, from the next trial, to the conditions' values (or the draw), trials no longer marked, recorded as a change; the C2b note's "setting it back not undoing that" still holds for typing the old value back. A person's value also replaces a draw, and a drawn range may be changed live ("Yes, range changes live (Recommended)": trials stay drawn, not overridden, each recording the range it was drawn from), but not a condition's own range ("Not in C3"). The console shows each setting's source and the conditions a staged change will override before it applies (narrows XC-418, whose spinner on a setting holding no value of its own (no start, none given for the run) and field over a position remain; TSK-19).

## 15. Adaptivity (N§12)

1. **Methods**: up-down staircases [@levitt1971transformed; @kaernbach1991simple], interleaved staircases
   [@levitt1971transformed], Bayesian methods (QUEST [@watson1983quest], QUEST+ [@watson2017quest], Psi
   [@kontsevich1999bayesian]), training progressions that may step back [@berger2018standardized].
2. **A reviewed library plus task code** (between-trial Python, flagged for review).
3. **What moves a staircase is declared per procedure**; the default reads the counting table (§16.1):
   correct as success, wrong and miss as failure, trials ending before the decision ignored
   [@levitt1971transformed; @stanislaw1999calculation; @luo2015neuronal].
4. **State carries per animal when declared** (§13.7) [@berger2018standardized].
5. **What a procedure may read**: outcomes and reaction times; anything the trial recorded (the
   generator wait included); gaze traces; neural features.
6. **A live value on a procedure-controlled parameter** holds and pauses the procedure until released.
7. **Reward** (welfare, §20): a procedure may choose among the bounded config's named reward entries;
   never an amount.

*The pop-out search build, 2026-11-07* (its design, `docs/superpowers/specs/2026-11-07-popout-search-design.md`
§3.4; the PI's answers of that day, "Automatic within a stage"): **one method of item 1 is built, a transformed
up-down staircase declared on a block's setting** (`task.Staircase`, `Block.staircase`): its levels easiest first,
`down` right answers in a row a level harder and `up` failures a level easier (three and one by default, which
converges near 79% right [@levitt1971transformed]), never past either end, between trials, started afresh as each
block opens; each trial's line marks the value it gave `drawn` `"staircase"`. **Item 3's default is TSK-33's, the
same for every staircase** (`task.staircase_verdict`; not yet declared per procedure): a right answer a success;
every other answer, no response, and the two endings the pop-out search scores as errors after the go though they
are no answer here, a look to empty space (`ABORT`) and leaving the target before its hold (`TARGET_BREAK`), each a
failure, and so is a break on a catch trial (`CATCH_BREAK`; the PI, 2026-12-07; wrong in every other count too, §16); anything else, and any trial whose stimulus never appeared, moving nothing. **Item 6 is engine build C3's
held setting**: a person's value on the setting holds it, and a hand-back resumes it at the level nearest the value
held. The other methods, item 2's library beside task code (XC-242 calls none yet), item 4's state per animal and
item 5's other readings remain.

## 16. Counting and repeats (N§13, N§R1, N§R2)

1. **One table classifies every outcome**, per trial structure: whether it **counts** toward its
   condition's target, and whether it is **repeated**. **Counted by default: every trial with an
   answer** (N§R1): correct, wrong, early and late variants, and, where withholding is an answer (catch
   trials, detection, go/no-go), misses, correct rejections and false alarms
   [@stanislaw1999calculation; @luo2015neuronal]. **Not counted: trials that end before the decision**
   (breaks, no fixation, faults).
2. **Repeated by default**: `FIXATION_BREAK`, `NO_FIXATION`, `TRACKER_LOST`, `FAULT`. **For other breaks
   the task chooses, when repeats are active, whether such a trial is spent** (counted as presented and
   marked an abort) **or owed** (shown again later) (N§R1)
   [@nimhmonkeylogic2026task; @asaad2008flexible]. Not repeated: wrong targets (2026-08-31).
3. **Where a repeat goes**: at a random later point in its block [@nimhmonkeylogic2026task], never the
   very next trial (superseding 2026-08-31's "end of the block") **unless it is the only condition still
   owed, when it repeats at once, recorded** (N§R2). Build C defines "later" for each order type and for
   criterion- and time-ended blocks.
4. **Blocks whose order is the design** (priming [@bichot2002priming; @westerberg2020priming],
   sequence-balanced [@brooks2012counterbalancing]) **declare their repeat rule**, defaulting to no
   repeats; **the realized sequence is recorded either way**: each trial's actual predecessor, aborted
   ones included, and whether their display was shown.
5. **A repeat's drawn values** are fresh or the same, declared per task (N§R1).
6. **A cap per condition**: past N repeats in a block, the condition's remaining debt is forgiven, its
   shortfall recorded, shown and flagged as possible avoidance (N§R2).
7. *Stated limitation*: conditions the animal breaks on more often drift toward the end of a block, so
   condition can covary with time in the block; position in the block is in the record.

*Engine build C2a, 2026-10-18* (plan `docs/superpowers/plans/2026-10-11-engine-c2a.md`; the PI's
decisions of 2026-10-11, his answers of 2026-10-12 and his confirmation of the plan's Appendix B):
**items 1 and 2** -- each trial structure declares its table (`task.Counting`): answers counted
(correct rejections and false alarms among them); a fixation break, no fixation, a lost tracker and
a fault owed; a break after the stimulus appears spent or owed as the task says, **with no
default**, `check.check_task` refusing a structure without a table; no response a miss, counted,
where the task says withholding is an answer (both detection tasks, the PI); and per outcome
otherwise where it says so, a wrong answer under "until N correct" unpaid and never placed as a
repeat, as the 2026-08-31 rule above has it. The stimulus has appeared once the trial entered the
state its table names (`Counting.appears`; the PI, 2026-10-13: "Task names it, required", a cued
task naming its cue), which the load-time check requires; a break before that is owed. A block may
count by a table of its
own (`Block.counting`: `CORRECT_ONLY`, `PRESENTED`, `EVERY_TRIAL`, the flat run's). **Item 3** --
"later" is the same for every order type and end rule (the PI, 2026-10-12: "Same rule, within the
next k" -- "One rule for every block. Repeats don't pile up at the block's end."): a random slot
within the next k trials, k the block's number of conditions and at least 3 (the PI, 2026-10-12:
"At least 3" -- "A repeat lands 2 or 3 trials later even in a two-condition block, so its position
is not fixed"), never the very next, a slot no other waiting repeat holds; the repeat's condition is
not drawn otherwise while it waits; when nothing else can be drawn a waiting repeat comes now, the
earliest unless that is the trial just broken and another waits, so a repeat comes at once only when
it is the last condition owed, which the row records. **Drumming** (the PI): a
block, or a trainer from the console for a block or a run, brings every trial that is not right
straight back until it is (that a correct rejection is right, ending a drum, is the controller's
ruling I1 on the plan's engineering review, engineering), and after 10 failed tries in
a row of one trial the console warns, drumming going on (the PI, 2026-10-12: "After 10 in a row").
**Judging, as the PI defined it on 2026-10-18**: a block's rule judges answers only -- right or
wrong, a miss among them where the task makes no response an answer -- and every answer, whatever
the table says about paying ("2: only answers make or break a streak"; "Yes, every answer counts in
the 20"); under drumming a streak (a rule of proportion 1.0) judges every answer in order ("Every
answer counts in order"), and a percentage does too unless the training setting "first answers
only" (recorded `first_answers`) is on ("Every answer"), within which his answers of 2026-10-12 ("Leave drummed repeats out")
and 2026-10-18 ("Judge its first answer") hold; a criterion block ends only once its criterion is
met and every target is used up, drawing every condition past them ("Both: criterion and every
target"), and no drum waits ("Finish the drum first"); a block whose own table counts a broken hold
as counted -- a hold-training block -- has it judged a miss ("Yes, where the block says so"), and
so a failure to acquire the fixation point it counts, a trial that reached the longest trial among
them (decision 19: "Same rule as broken holds ... Lost tracking and rig faults never count against
the animal"); **a break on a catch trial is judged wrong in every block, its table silent or not**
(`CATCH_BREAK`; the PI, 2026-12-24: "Yes, wrong everywhere"), what it pays staying the table's; a
trial and its drummed repeats are one trial ("200 trials; drummed repeats inside them"), and the
console counts trials with the presentations beside them. **Drumming and *clear* are training aids** ("Drumming and 'clear'"): off unless a block
declares drumming or a trainer switches either on, a standing banner on the console (a warning outside a training session) while one is
on, in any kind of session ("Allow it, with a warning"), and every trial's row marking them; per-
animal training profiles to load them are XC-379. **Item 4**
-- each trial's row records the condition before it in its block, whether its stimulus appeared,
the trial it repeats and whether it came at once; the repeat rule of blocks whose order is the
design waits for those orders (C3, XC-361). **Item 5** waits for drawn values (C3, XC-362).
**Item 6, amended** (the PI, 2026-10-12): a task's repeat limit counts "Tries in a row of one trial"
-- "The condition is moved past after 3 failed repeats in a row, and the count resets once it is
done" -- and on 2026-10-18 "1: an answer ends the trial": any answer, right or wrong, starts the
count over; **none unless a task sets one** (the PI, 2026-10-11), and the task's limit holds in a
block that counts by its own table unless that table sets one ("No: the task's limit applies unless
the block sets its own"); past it the remaining debt is forgiven, flagged as possible avoidance when
the animal's own outcomes reached it and named for the rig when a lost tracker or a fault was among
the tries; a person clears one trial of a condition's count, or the rest, from the console, once
*clear* is switched on, and *clear one* starts the count over ("End that waiting trial; count
starts over"); all are each run's end row's `shortfalls` and the page's Still-needed pane, beside
each condition's counts (the PI, 2026-10-18); the end row's `trials` counts trials, a trial and its
drummed repeats one, and its `presentations` the lines written.

*Engine build C3, 2026-10-30* (the C3 spec §2 and §5; the PI's answers of that day): **item 5 revised** -- a repeat's drawn values are declared per drawn setting, `same` or `fresh`, and required: a task that draws a setting and does not say is refused at load ("Per drawn setting, required (Recommended)"; this replaces "declared per task"); a drummed repeat follows each setting's `same` or `fresh` too ("Follow same/fresh (Recommended)"), which closes XC-362 and revises its "a drum's repeat keeping its values". **Item 4's repeat rule** is built (XC-361): none by default; a block may choose "again at once" (TSK-31).

## 17. Parameters and live control (N§14, N§R7)

1. **The order of values**: task start < run value < condition or drawn value < procedure < live edit,
   all under the bounded config's ceilings; **live edits are their own layer** (the names edited and
   their values), not merged into the run's values; an operator's hold pauses a procedure.
2. **A live edit takes effect at the next trial boundary**, except a parameter the task declares
   **instant**, which changes on the next frame, superseding the PI's 2026-09-19 "every name alike" for
   those (N§R7). **A bounded setting is never instant.** Instant edits and live inputs from the console
   reach the rig through a per-frame channel (the ADR, §22); their record rows are written at the next
   boundary, never inside a frame.
3. **At session open, the operator chooses** where an animal's values start: last values, the task's
   defaults, or a preset.
4. **Presets** per animal and task, applied as one recorded change.
5. **An edit history with revert.**
6. **Presets, revert and carried-over values never carry a bounded setting** (a reward size), keeping
   the PI's b3a rule that a reward size changed in a run lasts only for that session. On the welfare
   summary for his confirmation.

*Engine build C3, 2026-10-30* (the C3 spec §8, call 8): **item 1's "not merged into the run's values" is met in the record, not in the run.** The live layer stays merged in the run's values, because `Session.set` (welfare-listed) stays byte-identical; the names a person set, the settings handed back and the drawn ranges changed are kept apart and recorded beside the values (each trial's `live`, `overridden` and `drawn`, and the change log), so a reader can always tell a person's value from the run's. Change ids are assigned where changes apply (`_apply_staged`, off the welfare list).

*Engine build C3, 2026-10-30* (the C3 spec §8 and §14 item 3; TSK-70): **item 5's revert is built for the run in progress, and item 6 holds of it.** A person may take the run back to any earlier moment of it -- a change the change log names, or its start -- in one act recorded as one change: each task setting a person held then held again at its value then, through `Session.set` unchanged; each held since handed back; each drawn range put back as it was. The revert is refused whole if any value is. It never carries a bounded setting: a reward size is no task setting a person holds and is never drawn, so no moment of a run holds one (the PI, "Approve all four", 2026-10-30, welfare item 3). An edit history across sessions, presets and carried values stay build C5's.

## 18. Recording and review (N§15)

1. **A task's review report**: the state diagrams and codes; example frames per state (exact drawer,
   per eye); the plan in tables; a simulation census per condition and block; a timing diagram (with the
   foreperiod's realized hazard, §6.11). Made for each task version and kept; a session records its
   task's report version.
   *Engine build C1, 2026-10-11*: the report opens with what a reviewer confirms -- the task's
   content hash, each setting's role, meaning and where it comes from (the shared list, the task's
   own, or an override with why), the bounded settings it rewards through, its reaction time, its
   choice and whether it needs a fixed head (`review.render_task`) -- then each structure. Its plan
   tables, census and timing diagram, and keeping each version's report, are builds C2 and C8's.
   *Engine build C2b, 2026-10-22*: the plan in tables built -- each plan's order and time limit,
   each block's end rules, draw, table and drumming, each condition's structure, target and
   values.
   *Engine build C3, 2026-10-30* (the C3 spec §3-§5): the plan tables show what varies -- the
   task's draws and each block's, its own or the task's, with what a repeat takes, a direction
   from 0 to 360; a condition's own range; the conditions a block makes from factors, with the
   exclusions applied and each level's share of the trials they owe; a designed order in words;
   and each non-aging wait's chance of ending against the flat rate, with its declared and
   realized averages (§6.11). The census per condition and per factorial cell, and the timing
   diagram, stay build C8's.
2. **Simulation is advised, not enforced.**
3. **The simulated animal** follows declared functions [@wichmann2001psychometric; @carpenter1995neural]
   with named profiles: perfect, chance, an incorrect strategy, normal (85% correct), trying to break the
   task, trying to exploit the reward schedule.
   *The pop-out search build, 2026-11-07* (XC-456): a simulated session plays a trial with gaze guards
   with a simulated eye through `gaze.Tracked`, the rig's gaze world (`simeye.Eye`, chosen per trial by
   `simulate.agent`), so its outcomes are what the rig's eye rules make of the eye's samples, never a
   rate's. The eye reads the display each frame and the task's rules between trials, and is set in an
   animal's terms, `taskd.SessionSpec`'s: accuracy (85% by default, the normal profile's), median
   latency, early rate and engagement. The other profiles, the declared functions, and setting the
   animal at a session's start are not built (XC-146); a trial with no gaze guard still plays against
   the hazard animal.

## 19. Warnings, and what a session is for (N§4, N§R6)

1. **Sessions declare what they are for**: training, piloting or recording, chosen at session open and
   carried in `OpenSession`, the session spec, `config.json`, the restoration a resume reads, and
   telemetry (a schema bump).
   *Engine build B, 2026-10-08*: chosen at session open and fixed for the session, as this item reads
   (the PI's answer to the plan's Q5); the text is unchanged. On the wire and in the record the field
   is `session_kind` (the plan's call 1); telemetry is schema 15.
2. **The warnings list** gathers every imperfection a session runs with: the default calibration, a
   calibration past 30 days, dithering, a lossy image, a luminance step under a pattern, a pattern near
   the pixel limit, a screen, mode or care-feature mismatch, a timing record older than a graphics change,
   a head-free session, frame-clock faults, and today's pre-flight unknowns. **Each states the session
   kinds it is acceptable in**; outside them it refuses. Load-time check findings gain this severity
   ("a warning, accepted in kinds K") beside blocking.
   *Engine build B, 2026-10-08*: a calibration that will not load, or one dated after today, is a
   warning no kind accepts: in `wlx taskd` it never refuses an open nor stops the service, and fails
   every run's pre-flight (the plan's calls 19-21); `wlx run` refuses both before anything is recorded,
   and `wlx check` one that will not load, and, given `--kind`, one dated after today (call 20). This
   build lists the default calibration, a calibration past 30 days, a chaired session's free head, a
   task's warnings (`luminance-step`, `color-on-default`, `contrast-on-default`) and today's pre-flight
   unknowns; the others wait on the builds that make them (`wl_xcon/warnlist.py`).
   *The PI's rulings on XC-352, 2026-10-11*: a calibration that will not load, in whose place the
   default runs, and one dated after today are warnings every kind accepts (E1, E2); a stereoscope's
   setup -- the nominal half-IPD with no settings file, another animal's settings, a half-IPD
   outside the drawn optics -- and settings direct view ignores are listed (C6-C8, H4); a task's
   warnings gain `overlapping-windows`, `crowded-array`, `wrong-eye-criterion`,
   `monocular-stereogram`, `wrong-setup` (without stereo content), `isoluminance-on-default`,
   `unrealizable-color`, `cone-colors-without-spectra`, `outside-range` and, by his answer of
   2026-10-12, `longer-than-declared`, and, in engine build C2a, `hold-cut-short` (a timeout that
   can end a state before its hold completes, one listed before the hold that ties it included), and,
   on 2026-10-27, `windows-left-behind` (an array's object window scored after a `Show` or an
   `Update` that can draw it as no array; EYE-29), and, on 2026-10-28, `cyclopean-windows` (an
   array's object window scored where the array can be drawn with a position per eye or a
   disparity, its windows staying about its cyclopean position; EYE-29), and, on 2026-10-30,
   `direction-outside-0-360` (a setting used as a direction, a position's or a grating's drift, that
   can be outside 0 to 360, shown and recorded as its number while a stimulus's entry, a window's
   placing or a drift's sentences say it from 0° to 360°) and
   `negative-eccentricity` (a position at an eccentricity below 0, the position at the opposite
   direction; both STE-29), and, in engine build C3, `cut-sequence` (a sequence-balanced block
   whose number of trials or time limit, or its plan's, can end it before its sequence is played
   out, unbalanced) and `long-condition-name` (a condition's name, a generated one most likely,
   longer than the 200 characters a person can clear from the console, which wl-preproc's
   main-sequence table drops past 255), and, from the C3 plan's science review, `same-in-drum` (a
   block that drums drawing a clear-cut setting `same`, so a hard value drawn once is held try
   after try), `same-wait-at-once` (a block that brings a broken trial straight back drawing a
   non-aging wait `same`, a cue in the very time the wait keeps unforeseeable) and
   `little-time-to-answer` (a hold whose state's timeout leaves less than a saccade's latency
   after it, about 200 ms [@fischer1983saccadic], so only an anticipation answers in time), and,
   from the PI's answers of 2026-10-31 on the C3 plan, `sequence-stage-moves-up` (a
   sequence-balanced stage below a training progression's top, which moves up when its sequence is
   played out, eased trials or not) and `cued-target` (an array a cue names the target of whose
   target can look like its distractors, or whose two looks swap, warned where an array found by
   its look is refused), and `color-on-default` and `contrast-on-default` are accepted in
   recording. No warning the rig lists refuses any kind. *Engine build C3, 2026-10-30* (the C3
   plan's call 39): `direction-outside-0-360` is not given for a direction setting drawn in every
   block every run of the task can play, given a value by no condition, with no choices and a
   start of none or from 0 to 360: every number the record writes for it is drawn, and written
   from 0 to 360 (§5 item 1's note of engine build C3). *XC-382, 2026-11-07*: a task's warnings
   gain `framework-code`, a `Mark` of a code the allocation gives an event the framework strobes
   itself (`codes.FRAMEWORK_EVENTS`: a pause, a manual reward, a run's start and the rest), which
   no controls or change row explains and which leaves wl-preproc's timing of the rows carrying
   that code, by their `event_code`, a strobe too many. *XC-505, 2026-11-20* (the PI, 2026-11-14,
   "Warn when settings allow it"): `answer-inside-saccade-warmup`, accepted in every kind, at load
   and at the values set (a run's pre-flight, a live change): a state waiting on a saccade that a
   trial can enter, each wait on the way at its value (a draw at its lowest), before the saccade
   detector's per-trial warm-up is over, so an answer that early goes unseen and is scored as the
   task's error; at load over the plain run and every plan's blocks and conditions.
3. **Accepted once per session**, at open, recorded. **A warning appearing during a run that its kinds do
   not accept pauses the run at the next trial**, for the operator to accept (recorded) or stop (N§R6).
   Today's unknowns keep the 2026-09-19 rule: proceed on a recorded acknowledgment.
   *Engine build B, 2026-10-08*: the rig's warnings are accepted at the open; the pre-flight's unknowns
   are accepted at the first run that asks, not at the open, which takes no pre-flight, and are carried
   to the session's later runs while their sentences hold (call 6); a run's own new warnings are asked
   in its pre-flight. A warning is its code and its sentence, so a reworded one is asked again (call 7).
   The pause for a warning appearing during a run is not built: nothing in this build can appear
   mid-run outside its kinds (XC-276, call 8).
   *The PI's rulings on XC-352, 2026-10-11*: two warnings can appear during a run, each accepted in
   every kind as it happens by whoever caused it: a live value outside its declared range (D2) and a
   pause the allocation cannot mark (D5); XC-276's pause stays for one outside its kinds. A run's
   pre-flight shows every warning it asks to accept whole (XC-353). *Noted 2026-10-14 (the build's
   final review, M3)*: the live value's are `outside-range`, `longer-than-declared` for a wait
   longer than any the task declares, and each warning the task's checks give widened to it and not
   as declared (`overlapping-windows`, `crowded-array`, `unrealizable-color`, `wrong-setup` and the
   rest, each saying the value); one outside the session's kind refuses the value instead.

## 20. Welfare

Welfare-critical code is on architecture.md's list (the PI keeps it unchanged unless he widens it). This
design changes listed functions or welfare-adjacent behavior in these places, each for the PI's numbered
summary before its build merges:

1. **`preflight.gate` and `Service._start`**: warnings acknowledged once per session instead of per run;
   new run-start refusals (a warning outside its session kinds; a fixed-head task in a chaired session;
   no validated eye map; the stereoscope's alignment not accepted; a self-pausing run without
   `PAUSE`/`RESUME`).
   *Engine build B, 2026-10-08*: the once-a-session acknowledgement and the refusal of a warning outside
   its session kinds are built in `Service._start` and its pre-flight's `warnings` item;
   `preflight.gate` is unchanged, byte for byte.
   *The eye-calibration block, 2026-12-12 (the PI)*: a run with no validated eye map is **not refused**: it is a
   warning, accepted by name (`warnlist.of_eye_calibration`; EYE-09). A fixed-head task in a chaired session is not refused
   yet: no task can say it needs a fixed head until build C (XC-277, the plan's call 5).
   *Engine build C1, 2026-10-11*: a task that needs a fixed head (`Task.needs_fixed_head`) is refused
   in every session but a head-fixed one -- a chaired session, and a cage-side one too, failing
   closed -- by a load-time finding, `head-not-fixed`, which fails the pre-flight's task checks,
   `Session.run`'s backstop and `wlx run`; `preflight.gate` and `Service._start` are unchanged, byte
   for byte (XC-277, closed). All five reference tasks declare it (the PI, 2026-10-11, confirming the
   plan's Appendix B, item 31: "kiosk will be head free, in the rig will be head fixed. we do not have
   head tracking in the rig"), so each is refused in a chaired or a cage-side session; the chaired
   deployment stays. The finding reads the session's deployment, not whether the head is still fixed
   (XC-347).
   *Revised 2026-10-11, the PI, on reviewing build C1*: "in general, I think you have been too gung ho
   on refusals. I think warnings are more appropriate most of the time with an explanation of why it
   may not be a good idea to use a value or follow a path you may think to refuse. the experimenter
   needs free control most of the time." So a fixed-head task in a session not declared head-fixed is
   **a warning, not a refusal**: `head-not-fixed` is accepted in every session kind and says why it
   may be a bad idea (the task tracks gaze, the rig has no head tracking, so with the head free its
   gaze decisions may be wrong). It reaches the pre-flight's `warnings` item, accepted once a
   session, and `wlx run`'s `--accept-warnings`, and the run goes ahead; `preflight.gate` and
   `Service._start` are still unchanged, byte for byte. A task file that leaves a declaration out is
   still refused (an authoring rule, which the PI kept). Every other refusal is to be audited against
   his rule (XC-352).
   *The PI's rulings on XC-352, 2026-10-11* (decisions.md TSK-51): fourteen refusals became warnings
   or review notes, seven questions he answered, 48 refusals kept. `preflight.gate` and
   `Service._start` are unchanged, byte for byte, and `Service._open`'s code too; what an open asks
   to accept now includes a calibration that will not load or is dated after today (E1, E2).
2. **`Service._open`**: the session kind; a refusal while the OLED's maintenance is due.
   *Engine build B, 2026-10-08*: the session kind is built (carried through `Service._session_for`),
   with the open's one new refusal, the warnings its kind accepts left unaccepted. The refusal while
   the OLED's maintenance is due is not built: whether the panel (the PG32UCDM3 since 2026-12-01) allows a schedule is UNVERIFIED
   and needs the panel (XC-278, call 16).
3. **`Session.set`**: instant parameters, never a bounded setting; presets, revert and carried values
   never carry a bounded setting (§17.6).
   *The PI's rulings on XC-352, 2026-10-11* (D2): a task's own setting outside its declared range is
   checked again with the range widened to it, refused only for what breaks the run and otherwise
   staged with its warnings; the bounded setting's branch is unchanged, byte for byte. *And his
   answer of 2026-10-12*: such a value that makes a wait longer than any the task declares is
   allowed, "with a warning" that a stop, a pause and the out-of-cage limit go unheard until that
   trial ends, since item 4's once-a-second check inside a trial is not built (XC-373).
4. **`Session._ends` and `_hold`**: checked about once a second inside long trials and the continuous
   mode; continuous-mode rewards.
5. **Adaptive procedures choosing among named reward entries** (§15.7).
6. **Automatic pauses**: on a display crash (§11.3) and on disengagement (§13.9), by a system actor.
7. **A generated image waited for as long as it takes** (§4.8), with the welfare clocks running.
8. **The parked demo mode's items**, when it returns.

## 21. Asks of other repositories (sent once this spec is approved)

- **wl-preproc**: condition numbering for `CONDITION` (XC-197); the trial table's "overridden" flag
  (§14.7); reading monocular and session-start calibrations (§12.4); the continuous mode's record shape
  and anchor codes (§13.6, §8.4); the session kind and the warnings in the record (§19; engine build B):
  `config.json`'s `session_kind`, and its `calibration` (`id`, `standard`, `measured_on`, and since engine build A2 `cones`: the observer
  and its parameters, how cone colors converted, which luminance isoluminance held and what a DKL number
  means; or `null` when the rig's record would not load); each run's start row's `calibration` (the id); and `warnings.jsonl`,
  one row per warning a session accepted (`code`, `detail`, `accepted_in`, `session_kind`, `by`, `at`,
  `at_local`, `how`, `run`); onset alignment through the screen log and the flip count.
  **No change to its frozen codec.**
- **wl-xtasks**: the task object's format (§3.5; defined in wl-xcon by engine build C1, the PI's approval of its plan being wl-xtasks' agreement, 2026-10-11) and plans (build C2); allocation of `STIMULUS_ON`, `STIMULUS_OFF`,
  `STIMULUS_CHANGED` and the anchor code (§8.3, §8.4).
- **wl-sync**: a two-channel line-out from the task PC card's analog outputs, started by the task-patch
  edge (§9.1; drawn 2026-10-18 as J57, with the start trigger on PFI 7, XC-327 closed); top-and-bottom test patches for V1's scan-out measurement (§6.5).

> **Sent 2026-10-11** (the PI: "Send all now"), as dated sections of the siblings' handover files: wl-preproc
> `7183347`, wl-sync `5ca9891`, wl-xtasks `0486476` (a new file there). Backlog XC-197 and XC-323 to XC-326
> (wl-preproc), XC-327 and XC-328 (wl-sync), XC-329 and XC-330 (wl-xtasks).

## 22. Amendments to other documents (each with the build that changes it)

- **A new ADR, or ADR-0003 amended**: the display's shared memory, the generator protocol, the per-frame
  console input, lab-storage sync (CLAUDE.md: transports go through an ADR).
- **ADR-0002**: our drawer built now as a Rust display process; V1 still chooses.
- **ADR-0004**: Rust crates and bundled fonts in the inventory, licenses verified at their sources.
- **S2 §4-5**: the stimulus codes now used, as task codes.
- **S4**: §2 and §7 to these conventions; §5's "pure function" with the live-driven and generated
  exceptions; §8 audio through the task PC's analog outputs; §9 one calibration per panel; §10's
  alignment target to the monocular grids, the disparity check kept.
- **S5 §7**: the session-start calibration is the rig's rule; the stereoscope's is the monocular grids.
- **S6 §1**: two analog outputs of the 6343 allocated to audio.
- **S8**: §2 and §8 item 3 (repeats, counting; amended by engine build C2a); §3.2 (instant
  parameters); §3.4 (the value order).
- **validation.md**: V1 (top and bottom patches, the 10-bit path, panel latency), V7, V12 item 3 (the
  pause screen).
- **architecture.md**: the display process, the screen description, the task object, the warnings list,
  the per-frame console input beside the mark socket.
- **The demo-mode spec**: real images from the exact drawer (§23).

## 23. Demo mode

Parked (XC-013). When it returns, its screen shows frames from the exact drawer, labeled, instead of a
schematic. Its spec's §14 list still applies.

*Amended 2026-11-14: built* ([its design](2026-10-06-demo-mode-design.md), XC-013 closed). A demo's world
resolves its screen (`pointer.Drawing`) when what is visible changes, at a trial's start and at least once a
second, and `wlx serve` draws each with the exact drawer (`demoscreen`, tested pixel for pixel against `exact.draw`)
at a preview of the rig's panel through the sRGB standard, labeled as its §4.4 says, on a thread of its own and
never in the rig service's process; a preview for a person, not timing-valid. Its §14 items are each marked
there done, changed or open.

## 24. Builds, in order

The PI's order: **definition first, display by January**.

| Build | Scope | Needs |
|---|---|---|
| **S** | The Vulkan spike (§10.5). | A's Gabor definition; the PI's Linux machine for timing |
| **A** | The screen description and the slow exact drawer: blocks, edges' semantics, combinations, groups, placement and per-eye positions, the color spaces and conversion, contrast conventions (migrating the reference tasks), deterministic generators; the review report's frames. | — |
| **B** | Session kinds and the warnings list with its severity model; the default calibration and calibration records; the `visual_search` training variant. | A |
| **C + I** | The task object; trials that vary (plans, block-sequence policy, conditions, drawn values, orders, counting table, repeats, caps, interludes, condition registry); live edits as a layer; presets, history; the disengagement alert; the review report and the simulated animal's profiles. | A; wl-xtasks' agreement on the task object (given as the PI's approval of build C1's plan, 2026-10-11) |
| **E** | The display process: shared memory (after the ADR), lockstep, patches, 10-bit, the lookup table, per-refresh reports, the no-op and development drawers, the rate from the display's mode. Ready for January's V1. | S, A |
| **T** | The eye tracker's session-start calibration, the stereoscope's monocular grids, the pre-session checks (§12.2-12.5). Before the first animal session. | E; the tracker |
| **D** | The adaptive library. | C |
| **F** | Recording: stimulus codes, the screen log, per-refresh reports, onset extents, overridden flags. | E; wl-xtasks' codes |
| **G** | Media and sound (audio through the task PC card). | E; wl-sync's line-out |
| **H** | Live control: gaze-anchored and mouse-driven stimuli, instant parameters and the per-frame console channel, the hand-mapping schematic, neural inputs, generated images. | E, C; the ADR |
| **J** | Color calibration by spectroradiometer (§12.1). | E; the instrument |
| **K** | The continuous mode, with its once-a-second checks and anchor codes. | E, F |
| — | Then the reference tasks made right (with the PI's decisions), then demo mode. | |

## 25. Not decided here, and why

- **What the PI decides when the reference tasks are made right**: `adaptive_detection`'s staircase and
  catch trials, `visual_search`'s `item_window`, `calibration`'s `cal_hold`.

  > **Amended 2026-10-11 (the PI, confirming engine build C1's plan's Appendix B):** the reference tasks'
  > settings were renamed: `item_window` is `object_window` ("i prefer object to item"), and
  > `fix_timeout`, `response_window`, `target_looks`, `distractors`, `target_position` and `array_phase`
  > are `fix_acquisition`, `response_deadline`, `target_appearance`, `distractor_appearance`, `target_x`
  > and `array_rotation`; the search array's `eccentricity` is `array_eccentricity` and
  > `adaptive_detection`'s `eccentricity` and `contrast` are `target_eccentricity` and
  > `target_contrast`. An array's members are **objects**, not items, wherever this spec says "item"
  > of an array or a layout (§4.1, §4.4). The text above is left as approved.
- **Formats designed in their builds**: the shared-memory layout (E), the generator protocol (H), the
  continuous mode's record (K), the task object's exact shape (C1, defined in wl-xcon, 2026-10-11), "later" per order
  type (C2a: one rule for every block, the PI's, §16's note).
- **Every UNVERIFIED hardware fact**: the panel's scan-out, sRGB mode, care features and maintenance
  control; the 10-bit path; the ABL level; NVIDIA's present timing on this card; which connector carries
  the 6343's analog outputs. Measured at V1, V9, bring-up or the spike, never assumed.

## 26. The reviews

Two design reviews of the first draft (`8f9cb03`), kept as written: the science review
(`docs/superpowers/reviews/2026-10-07-engine-science-review.md`, 15 findings) and the feasibility review
(`...-engine-feasibility-review.md`, 20). The PI decided the findings that were his (N§R1-R7); this
revision fixes the rest, including two errors of the first draft: a citation its source did not support
(vstimd's notes do not describe NVIDIA device-lost failures) and an audio option that called the task
PC's card "the same card that records".
