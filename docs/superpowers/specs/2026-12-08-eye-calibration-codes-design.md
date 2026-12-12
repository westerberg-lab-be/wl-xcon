# The eye-calibration codes: `TARGET_POSITION`, `FIXATION_ACQUIRED`, `FIXATION_END`

- **Date:** 2026-12-08
- **Asked for by:** the PI, in the UI, 2026-12-08: "Yes, build it next".
- **Branch:** `eye-codes` (off `main` `ab623dd3`). No wl-xtasks branch: nothing is allocated (§6).

## 1. Why

wl-xpreproc calibrates each session's eye from the strobed stream alone. Its consumer is
`wl_xpreproc/schema/eye.py`, `EyeCalibration.make` (read at wl-xpreproc's `main`, `f2cec1a`,
2026-12-08), and the codec is `wl_xpreproc/contracts/events.py` at the same commit. One pass over
the decoded stream:

- a `TARGET_POSITION` payload (`0x8004`, words `(role, x, y)`) updates "the current target" of its
  role;
- `FIXATION_ACQUIRED` (256) opens a window, taking the current role-0 (`FIXATION_POINT`) target
  **as it stands when 256 arrives**;
- `FIXATION_END` (257) closes it, if one is open and it named a target;
- `CALIBRATION_START`/`END` (258/259), or a block whose `BLOCK_START` carries the gaze-calibration
  task's code (`GAZE_CALIBRATION_TASK_CODE`, `None` today), mark a window as gathered for
  calibration rather than an incidental task fixation; a new block closes an open epoch.

Each window's point is the **mean** raw Purkinje vector over its rows (`trace[lo:hi + 1].mean`),
paired with its target; the fit (`eye/calibration.py`, `resolve_calibration`) needs at least three
distinct non-collinear targets for the affine map, six spread for the second-order one.
wl-xpreproc's owner ruled that targets are not read from `trials.jsonl`, whose times are the host's.
Until this change wl-xcon strobed none of the three, so no wl-xcon session had gaze or saccades in
its NWB file (wl-xpreproc's `tests/fixtures/xcon/PROVENANCE.md` says so).

## 2. The calls

**2.1 Which window is the fixation.** `eyecodes.fixation(trial)`: following the trial's states from
its start, breadth first, each state's edges in their declared order, the window of the **first
`Entered` or `Hold`**, if it is a hand-written `Window` whose `on` names a stimulus. That stimulus is
the fixation point. Every reference task and the pop-out search start `await_fix` →
`Entered("fix")`, so it is `fix` on the point `fix`; `tasks/calibration.py`'s is `cal` on
`cal_target`. A trial with no gaze criterion, or whose first is on an array's objects
(`ObjectWindows`) or a remembered place (`on=REMEMBERED`), strobes none of the three. **The fixation
holds** (`eyecodes.fixation_holds`) are each state's first `Hold` on **any** hand-written `Window`
whose `on` is the fixation point: the window acquisition used, or a second, tighter one around the
same point -- a large acquisition window and a tight hold window, a common pattern no task here uses
yet (the eye-codes review's Minor 2). **Holds on a window scoring another stimulus are not
fixations**: their calibration pairs a window with the role-0 target only, so framing a target hold
(`fixation_detection`'s `verify`) as 256/257 would pair the target's gaze with the fixation point's
place. The windows are taken to be gaze's: a future joystick world reusing `Entered` and `Hold`
would be framed too, and needs `fixation` to say no for it (the review's Minor 4; `eyecodes`).

**2.2 `FIXATION_ACQUIRED`: when the eye has settled.** "Settled", in the engine's terms: **a hold on
the fixation window, in a state that holds it (`Hold(fix, ...)` among its edges), has run
the settle, the console setting `fixation_settle` (start `eyecodes.SETTLE_S`, 0.05 s), counted exactly
as the loop counts a `Hold`** -- the frame gaze is first inside in that state counts,
`(frame - since + 1) * frame_period >= settle` -- **and that frame is
before the hold completes** (`held < hold seconds`). It is strobed on that frame, before the frame's
edges are judged. So:

- the window leaves out the landing: in every task here the hold is in the state an `Entered` on the
  fixation window leads to, so it counts from that state's first frame (entering a state clears every
  hold), and a further settle (50 ms at its start) is dropped for the signal to settle; the dual-Purkinje signal rings at a
  saccade's end [@ressmeyer2026openirisdpi, §4.1; @deubel1995fourth], and the mean is what
  wl-xpreproc takes;
- the window always spans at least one frame, so no window has no rows;
- a hold that lapses (gaze leaves and the hold restarts, where the state has no `Exited` edge) is
  acquired again after it settles again: wl-xpreproc's open window moves to the later 256, which is
  right;
- a hold during a blink or tracker-loss grace is frozen, as the loop freezes it, and is not
  re-acquired;
- **a hold no longer than the settle gives no window** (no 256, so no 257).

**The settle is a console setting** (`task.FIXATION_SETTLE`, "Settle before fixation code"), by the
PI's rule of 2026-11-07 that every number is a console setting. No task declares it: like the screen
between trials (DISP-35) it is one of every task's own settings (`task.EVERY_TASKS`), added by the
framework to `Task.params` of every task whose structures have a fixation window
(`fixation_settle_setting`), and a task declaring it is refused at load (`reserved-setting`); a
kiosk's lane, which strobes no fixation, is not offered it (2026-12-12). So a
person changes it live as any timing (seconds, 0 or more, steps of 10 ms), each trial row records it
in `params`, a change is in `parameter_changes.jsonl`, and the loop reads it once a trial, at the
trial's values, into a float a frame compares (`_Loop.fix_settle`); a bare trial with no value for it
runs at its start. **Its 50 ms start is an engineering default and unmeasured** (decisions.md EYE-31),
and its help text says so. No source in the library gives how long the DPI signal rings; the bench's
eye loop (V3, XC-072) is where the start is to be measured (XC-633). **A settle not shorter than a
fixation hold is a warning** (`check.settle_swallows_hold`, `settle-swallows-hold`; the eye-codes
review's Minor 1), in plain words, on the session's warnings list at a run's start and as a live
change makes it so, never a refusal (the PI's warnings over refusals): such a hold is never marked,
so the run gives the eye's calibration nothing. A drawn settle is judged at its most, a drawn hold
at its least. Using the online saccade detector's stop instead was considered and not taken: it
would add a method to every `World` (the gaze world, the pointer, the scripted and quiet worlds, the
display's pacing wrapper), and the detector's stop is itself judged on the ringing signal.

**2.3 `FIXATION_END`.** On the frame the fixation `Hold` guard fires and its edge is taken, if that
hold was acquired; strobed before the edge's own actions (its marks and reward). Never on a break:
no other edge strobes it. A break is already marked by the framework: `taskd` strobes each outcome's
`Marker` after the trial, and `FIXATION_BREAK` and `BLINK_BREAK` map to `TRIAL_FIXATION_BREAK` (37)
(`codes._standing_outcomes`). A later break -- the pop-out's `delay`, after its `hold_fix` completed --
leaves a window that did complete, which is right: the hold the task asked for was held.

**2.4 `TARGET_POSITION`: what it names.** Role `FIXATION_POINT` (0) and **the fixation point's own
position as drawn**, never its window's center: `task.position_of` of the stimulus's `at` (a `Polar`
converted exactly by `geometry.polar_deg`, a pair taken as its per-axis degrees), at the trial's
values. Per-axis degrees are the frame wl-xcon places every stimulus and window in, and fits its own
gaze map in (EYE-10): +x rightward, +y upward, straight ahead (0, 0), which is wl-xpreproc's frame
(their design `2026-08-30-eye-ohdpi-calibration-and-gaze-design.md` §4.1). No pixels per degree,
mean or otherwise, is involved: the rig converts each position at its own location, and the stream
carries degrees. Through the stereoscope it is the cyclopean position: calibration targets are
presented at zero disparity (S4 §3). Encoded as their `encode_dva`: hundredths of a degree,
offset-binary, refused rather than clamped outside ±327.67° (`encode.words_for_target`).

**When:** with every `Show` of the fixation point and every `Update` of it that sets `at`, as a
`Mark` on the same list is strobed: the frame the point is put up or moved, so always before any hold
on it begins (a `Hold` on a window whose stimulus is not on the display is refused at load). Its five
words go out unbroken, on the loop's one thread. An `Update` of its look alone (the pop-out's go cue)
strobes none. **Its instant is the action's frame, not the point's onset** (the eye-codes review's
Minor 6): as every `Mark`, it goes out on the frame the edge is taken, about one frame before the
flip that shows the point. Calibration reads only the order, so nothing depends on it; an analysis
that took a `TARGET_POSITION`'s time as the point's onset would be a frame early, and should take the
onset from the display's own record instead.

**2.5 How it reaches every task.** The engine, not the task files: `run_trial(...,
fixation_codes=True)`, which `taskd.Session.run` passes for every trial of every run (wlx run, wlx
taskd, wlx demo). The plan is built between trials in `run._Loop.__init__`: the fixation window, the
fixation `Hold` of each state, and the `TARGET_POSITION` words of each action that shows or moves the
point (`eyecodes.target_words`). A task author writes nothing and cannot forget anything; a task's own
`Mark(256)` is an unallocated code, refused at load (`check._unallocated_codes`). `run_trial`'s
default is off, so a census (`simulate.run`, which strobes nothing) and the unit tests of the loop
are unchanged. **Since 2026-12-12 a kiosk lane's trials pass it off** (the kiosk branch's merge of
main): no eye tracker reads a kiosk's animal, so a hold judged there is no fixation.

**2.6 No strobe card.** The codes travel exactly as a task's marks do: `effects.mark` →
`welfare.Rig.mark` (unchanged) → `codelog.Timed.emit` → the card. With the simulated card
(`dio.Simulated`, every test session, `wlx demo`) they are recorded in `card.codes` and logged in
`xcon/words.jsonl` with their instants, which is what wl-xpreproc grafts from. With no card
(`dio.Absent`) a session refuses at its first strobe, as before. A census strobes none.

**2.7 A calibration epoch.** The protocol defines `CALIBRATION_START`/`END` (258/259) and
wl-xpreproc uses them to count a window as gathered for calibration. **Not emitted by this change**:
whether to step the fixation point through places inside a task (an epoch) or run a calibration block
is a change to what the animal sees, and the PI's call, being taken to him with the facts in the
report. Ordinary fixations need no epoch. `tasks/calibration.py`, an engine fixture, now strobes its
held targets at their constellation places as ordinary task fixations (no epoch, its block not a
calibration block: no task code is allocated). Its provisional `CALIBRATION_START`/`END` in
`tasks/allocation.py` (4107/4108) are not wl-preproc's 258/259 and are strobed by nothing.

## 3. Hot path

Per frame, only where the current state holds the fixation window: one dict read of the hold's
start, a multiply and two compares (the settle a float read once a trial), and a bool store; the hold's seconds resolved as the `Hold`
guard already resolves them (`_resolve`, no allocation). Strobing a code is `effects.mark(int)`: in a
session `Timed.emit`, already measured (lab-time Task 7) and unchanged. The `TARGET_POSITION` words
are built between trials and found by identity in `_emit`'s walk, so an edge builds nothing for them.
No logging. The word log's capacity (`longest_trial_frames + 256` a flush interval) holds a trial's
seven words plus at most one 256 a settle of frames.

## 4. Welfare

No welfare-listed item changes (`tools/welfare_diff.py`): `welfare.Rig.mark` is called as it always
was; reward delivery, its amounts, the out-of-cage clock and stimulation are untouched.

## 5. Tests (simulator-backed; the path, not the piece)

`tests/test_eye_codes.py`:
- a `wlx run` session of `fixation_detection` on the simulated card and the simulated eye, its
  stream decoded by wl-preproc's own `decode_stream` and walked by a transcription of
  `EyeCalibration.make`'s stream pass: one window per completed fixation hold, none per break, each
  paired with a role-0 target at (0, 0) strobed before its 256, the window inside its trial and
  lasting at least the settle;
- the same through `tasks/calibration.py` with targets off center: each window pairs with its own
  trial's target, in degrees;
- the loop's frames: 256 on the frame the hold has run the settle, its start or the trial's value
  of it; 257 on its completion and before the edge's marks; no 257 on a break; re-acquired after a
  lapse; none for a hold no longer than the settle; none for a trial with no fixation window; a `Polar` point's words are `polar_deg`'s; a moving
  `Update` strobes again and a look-only one does not;
- the settle a console setting: on every task that fixates and no other, starting at `SETTLE_S`,
  its help saying it is an engineering default, refused where a task declares it; and in a session,
  set live from the console, recorded in every trial row and in the changes file, and run (at
  `fixation_detection`'s whole `fix_hold`, no hold acquired);
- the framing against their `encode_payload`, and the mirrors (256, 257, `0x8004`, role 0, the DVA
  scale and offset) against their values.

`tests/test_gaze.py`'s frame test (XC-414) runs the reference search with the codes on too: the
frame that strobes `FIXATION_ACQUIRED` builds only what the simulator's port logs it with.
`tests/test_taskd.py`'s unbroken-escape test now reads the point's `TARGET_POSITION`, whole, between
the trial's number and its `FIX_ON`. Each check was shown to fail by a hand-break (18, each caught
by a failing test, not an error).

**wl-xpreproc's own check** (run locally, not committed there): a `wlx taskd` session of
`tasks/calibration.py` at nine places, grafted by its `tools/graft_xcon_session.py` and landed on its
MySQL test container, gave `EyeCalibration` rows `fitted`, `second_order`, `n_points` 23 for each
eye: the 23 completed holds (23 `4106`). Its residual (7.8°) means nothing: the graft's synthetic eye
does not look at our targets. A centre-only `fixation_detection` session gave `refused`, `n_points`
21 (its 21 completed holds), "target spread 0.0000 is below 0.05": one place cannot fit a map.

## 6. Other repositories

- **wl-xtasks**: nothing to declare. 256 and 257 were allocated before ADR-0007's split and transfer
  as already allocated; `TARGET_POSITION` is wl-preproc's escape. No branch.
- **wl-xpreproc**: nothing asked. It already reads exactly this (§1).
