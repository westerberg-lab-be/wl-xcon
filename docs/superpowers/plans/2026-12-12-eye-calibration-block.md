# The eye-calibration block: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
> The PI's process rule of 2026-11-07 governs: "a plan is a design and a list of tests, built once"; **a fresh builder
> per task**, no per-task review, **one whole-build review at the end**. A builder sees its own task, this header,
> Global Constraints, Review Focus, Calls, the design, and the Interfaces blocks of earlier tasks. No complete code is
> given here; the tests are the specification.

**Status: Tasks 1 to 6 built (2026-12-12); Task 7 built (2026-12-13).** Tasks 6 on needed the kiosk branch (`kiosk-design`), and
start on it **merged into this branch** (2026-12-12), not on its merge to main; this branch still reaches main only after
the kiosk.
Task 13 also waits for the `paradigms` branches of both repositories.

**Goal:** a session starts with a calibration block that ends with a map per eye in use, an honest figure for how far
off it is, and a record that resolves every moment of the session to the eyes and the map in force.

**Architecture:** pure parts first: validity per eye (`eye.py`), a simulated eye with real faults (`simeye.py`), a fit
that chooses its map by dots left out (`calibration.py`), one position per frame from one eye or both (`eyes.py`), a
chooser of dots (`calblock.py`) and the keeper of the session's maps (`eyemaps.py`). Then the session's trial loop
gives up its play-one-trial code (no change in behavior), and the block, drift and the mid-session rerun are built on it.

**Tech Stack:** Python 3.11-3.13, numpy for the fit (between trials only), the existing link, record and console;
pytest; Playwright for the browser tests. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-12-eye-calibration-block-design.md`, approved 2026-12-12 (§N below are its
sections).

**Where:** worktree `.claude/worktrees/calibration-block`, branch `calibration-block`. Ledger, git-ignored:
`.superpowers/sdd/2026-12-12-eye-calibration-block/`. `<base>` below is the branch's merge-base with main.

## Global Constraints

- **US English.** UTF-8 declared first in every HTML page. Dates: `TZ=America/New_York date +%F`.
- **No timing claim without a measurement** from a script in `tools/`, committed under `docs/measurements/`. A
  simulation is labeled one and never cited as a measurement of the rig.
- **Hot path.** Per frame: no allocation beyond what `gaze.Tracked` builds today, no I/O, no unbounded work. numpy and
  the fit run only between trials. Each task that touches a frame extends the allocation test beside it.
- **The raw signal is never altered** (EYE-12). Maps and shifts are applied beside it.
- **The stereoscope is unchanged** (§6): each eye on its own, thirteen dots, both eyes required where a window asks.
- **Welfare-listed code is not touched**: no item of `tests/welfare_manifest.json` changes, in any task, so
  `tools/welfare_diff.py <base> HEAD` says nothing was changed by this branch. On main today that is `bounds.py`,
  `welfare.py`, `marks.py`, `stranded.py`, `preflight.out_of_cage`, `preflight.gate`, `Service._open`, `_end`,
  `_unended`, `_close_stranded`, `_start`, `service._unasked`, `_folder_name`, the listed parts of `cli.py`,
  `Session._ends`, `_hold`, `_manual_reward`, `set`, `_schedule`, `taskd.OUTSIDE_A_RUN`, the two listed lines of
  `Session._command`, `link._setting`; the kiosk adds `taskd._stop_left`, `kiosk.bind` and `kiosk.Kiosk.charge`. **A
  task that finds it must change one stops and asks.**
- **Three things still need the PI's welfare approval before the merge**, though no listed code changes (§11): W1, the
  bounds entry `reward_calibration` (Task 7); W2, the key that pays (Task 7); W3, rewarded trials inside another task's
  run (Task 11). Put to him as three numbered items in plain words, after the build and before the merge ask.
- **Every number in §13 is a console setting** with its start from that table, applied from the next dot or trial.
- **Nothing from the tracker may raise in a trial**; a bad calibration never stops a session. The one refusal is a
  calibration whose bounds file lacks its entry.
- **Never run `tools/mutate.py` or `tools/mutation_gate.py` locally**, never `git stash`, never push. Mutation runs in
  CI: one sweep dispatched by hand before the merge. A builder proves a test can fail by breaking the code by hand and
  putting it back.
- **Commit only behind the full suite, in one chain**, run from the worktree:
  ```bash
  set -o pipefail; PYTHONPATH=$PWD WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 \
    /Users/jakewesterberg/GitHub/wl-xcon/.claude/worktrees/engine-a2/.superpowers/venv/bin/python -m pytest -q -n 4 \
    -p no:cacheprovider 2>&1 | tee .superpowers/sdd/2026-12-12-eye-calibration-block/suite-T<N>.log | tail -5 \
    && git add <files> && git commit -F <message file>
  ```
  Read the suite's last line, not the exit code. Then `python3 tools/welfare_diff.py <base> HEAD`.
- **Docs in the same commit** where a task changes what one says. Closing a backlog item removes its line.

## Review Focus

1. **The key pressed several times quickly.** One press pays, the rest are not kept for the next dot. Task 7's
   `test_three_presses_in_one_trial_pay_once_and_none_counts_for_the_next_dot`.
2. **One eye never tracks all day.** The block ends without ten tries at every dot, and tasks run on the other eye.
   Task 5's `test_an_eye_that_never_tracks_goes_out_of_service_after_the_first_pass`; Task 8's
   `test_a_block_with_one_eye_dead_ends_and_the_other_eye_is_used`.
3. **`wlx taskd` stops in the middle of a block, or after a rerun.** The resumed session has the last map in force,
   and the task's block keeps its count. Task 8's `test_a_resumed_session_uses_the_last_map_in_force`; Task 11's
   `test_a_restart_after_a_rerun_carries_the_blocks_count`.
4. **The last session's record is damaged, or from the other tracker speed.** It is passed over, said so, and the
   block starts as a first-ever one. Task 5's `test_a_past_map_from_another_speed_or_optical_setup_is_not_used` and
   `test_a_damaged_past_record_is_passed_over`.
5. **A shift pressed twice in a row.** The second finds no fixations yet and does nothing. Task 10's
   `test_a_second_shift_at_once_is_refused_and_corrects_nothing`.

## Calls taken in this plan

1. **`EyeReading` gains fields with defaults** instead of a new type, so the simulated eye, the demo's mouse and every
   test that builds one stand. `P1 − P4` stays the raw pair.
2. **The inference rule lives in `eye.parse` only.** The simulated eye and the demo send P4 and the pupil as exact
   zeros (`simeye.py:128-130`, `pointer.py:356`); a zero rule further in would lose them always.
3. **Our own tracker's message does not exist yet.** The mark's form is this plan's: an object `"Validity"` in an eye's
   part, `{"Valid": bool, "Reason": str, "Method": str}`. `wl-xeyes` may settle another; one function reads it.
4. **`eyes=None` on `Tracked` keeps today's rules**, the stereoscope's: if either mapped eye is lost, the sample is
   lost whole for the saccade detector and `eye="both"`.
5. **A window naming one eye** keeps that eye's last valid position for the tracker's staleness (0.05 s), as the whole
   sample is held today.
6. **A calibration trial is known by its guard**: a run whose task's default structure waits on `ByHand` is a
   calibration run. No new field on `Task`, so no task's content hash moves.
7. **One command, `link.EyeCommand(by, act, ...)`**, for everything a person does to a calibration or a map. It is
   taken in `Session._command` after its phase test, in none of its listed lines.
8. **The key is a mark signal with its top bit set**: `link.BY_HAND = 1 << 63`. Mark numbers stop at 2^53 − 1
   (`serve.MARK_ID_LIMIT`), so none can be mistaken for it.
9. **A rerun's trial lines** carry `interlude: "eye_calibration"` and `index` −1. No `kind` key: the kiosk's readers
   pass over any other `kind`, and would lose the fluid.
10. **A live source is named at the rig's start**: `wlx taskd --eye-source openiris:HOST[:PORT]`, default none.
11. **Not for a kiosk lane.** A kiosk has no gaze: an `EyeCommand` there is refused, and no strip is shown.

## File structure

| File | Task | Responsibility |
|---|---|---|
| `wl_xcon/eye.py` | 1, 9 | samples, validity per eye, source facts, the live reader |
| `wl_xcon/simeye.py` | 2, 8 | the simulated eye's optics, drift, losses, scatter |
| `wl_xcon/calibration.py` | 3, 8 | the 19 dots, the fit and its score; `Collector` and `conditions` are removed |
| `wl_xcon/eyes.py` (new) | 4 | which eye, each frame; its changes |
| `wl_xcon/gaze.py` | 1, 4, 8 | `Tracked` reads validity, then `Eyes`; `Calibrating` is removed |
| `wl_xcon/calblock.py` (new) | 5 | good holds, the chooser, early stop, the rerun's passes |
| `wl_xcon/eyemaps.py` (new) | 5 | the session's maps, past maps, rows of `eye_maps.jsonl` |
| `wl_xcon/drift.py` (new) | 10 | central fixations, the measure, the shift |
| `wl_xcon/taskd.py` | 6-8, 10-12 | the trial loop: lifted parts, the key, the block, drift, the step aside |
| `wl_xcon/run.py`, `task.py` | 7, 10 | the guard `ByHand`; `Result.fixation` |
| `wl_xcon/link.py`, `service.py`, `serve.py`, `record.py`, `resume.py`, `warnlist.py`, `preflight.py`, `levels.py` | 7-12 | commands, telemetry, files, checks |
| `tasks/calibration.py` | 7 | starts, the reward entry, the key |
| `wl_xcon/web.py` | 12 | the tab and the drift strip |

## Steps, the same in every task

- [ ] **Step 1:** write the task's tests; run them; read `N failed`, not `N errors` (an import error proves nothing).
- [ ] **Step 2:** implement to the Interfaces block.
- [ ] **Step 3:** run the task's tests and the files it names; all pass. Break each new check by hand once and see it fail.
- [ ] **Step 4:** the docs the task names; then the Global Constraints chain, ending in the task's commit.

---

# Phase A: needs nothing from the kiosk branch

### Task 1: Samples per eye, with validity (§5)

**Files:** modify `wl_xcon/eye.py`, `wl_xcon/gaze.py` (`_usable`, `_look`, `gaze`); tests `tests/test_eye.py`,
`tests/test_gaze.py`.

**Must not touch:** `simeye.py`, `pointer.py`, `saccade.py`, `taskd.py`. **Welfare:** none.

**Interfaces, produces:**
- `EyeReading(frame, pupil, pupil_area, p1, p4, valid=True, why="", method="dpi", said_by="inferred")`, frozen, slots.
- `eye.lost(why: str, said_by: str = "inferred", frame: int = -1) -> EyeReading`: `valid=False`, `p1` and `p4` NaN.
- `why` is one of `eye.WHY = ("", "missing", "not finite", "no pupil", "no P1", "no P4", "blink", "P4 lost", "other loss", "map")`;
  a tracker's reason outside it reads `"other loss"`. `said_by` is `"tracker"` or `"inferred"`.
- `parse(payload, at) -> Sample | None`: a readable datagram is always a `Sample`, each eye valid or `lost`; `None`
  only for a malformed one. It never raises.
- `Tracker.accept(sample)`: a sample with neither eye valid counts `dropped` and leaves `latest`.
  `Tracker.held(which: str, at: float) -> EyeReading | None`: that eye's last valid reading while younger than `staleness`.
  `Tracker.state(at)`: `"ok"` while either eye's is.
- `SourceFacts(name: str, speed_hz: float | None = None, optical_setup: str | None = None, raw_definition: str = "CR1 - CR4", raw_range: tuple[float, float] | None = None)`,
  frozen; `UdpSource.facts = SourceFacts("OpenIris")`.

**Tests**
- `test_one_eyes_bad_part_loses_that_eye_alone`, parametrized over the left eye's fault: part missing → `"missing"`;
  P1 X `NaN` → `"not finite"`; pupil width 0 → `"no pupil"`; P4 X exactly 0 → `"no P4"`; P1 Y exactly 0 → `"no P1"`. Each:
  `sample.left.valid is False`, that `why`, `said_by == "inferred"`, and `sample.right.valid is True` with its `dpi()` unchanged.
- `test_no_inferred_reason_is_ever_blink`: over every fault above, `why != "blink"`.
- `test_a_trackers_mark_is_used_as_sent`: `"Validity": {"Valid": false, "Reason": "blink", "Method": "dpi"}` on an eye whose
  numbers are good gives `valid False`, `why "blink"`, `said_by "tracker"`; `"Valid": true` beside P4 at exactly 0 stays valid.
- `test_a_reason_the_rig_does_not_know_reads_other_loss`: `"Reason": "lens fell off"` → `"other loss"`.
- `test_a_datagram_with_both_eyes_lost_is_a_sample_and_counts_dropped`: both `valid False`; `Tracker.latest` unchanged,
  `dropped == 1`.
- `test_each_eyes_last_valid_reading_is_held_for_the_staleness`: right valid at 0.000, lost from 0.004; `held("right", 0.049)`
  is the first reading, `held("right", 0.050) is None`.
- `test_zeros_outside_parse_are_a_valid_reading`: `EyeReading(1, (0.0, 0.0), 1.0, (3.0, 2.0), (0.0, 0.0)).valid is True`.
- `tests/test_eye.py`: `parse` never raises still holds over its list; the 2026-11-06 tests that a one-eyed NaN or overflow is
  no sample (`test_a_datagram_whose_gaze_is_no_finite_number_is_no_sample`,
  `test_a_datagram_whose_gaze_difference_overflows_is_no_sample`) now assert that eye alone is lost.
- `tests/test_gaze.py::test_one_eyes_map_failing_loses_that_eye_alone`: a left map that overflows gives `gaze("left") is None`, the right's
  position kept, `signal == "ok"`.
- The allocation tests of `tests/test_gaze.py` pass unchanged.

**Docs:** `eye.py`'s module docstring. EYE-15's revision already says it.
**Commit:** `Judge each eye's sample on its own, with the reason it was lost`

### Task 2: The simulated eye gains optics and faults (§16)

**Files:** modify `wl_xcon/simeye.py`; tests `tests/test_simeye.py`.

**Must not touch:** `eye.py` beyond calling it; any existing draw's order. **Welfare:** none.

**Interfaces, consumes:** Task 1's `EyeReading`, `lost`, `parse`. **Produces:**
- `Optics(yaw_deg: float, pitch_deg: float, kappa: float)` with `raw(x: float, y: float) -> tuple[float, float]`: the
  forward model of `tools/calibration_design.py` (`forward`, line 233) on plain floats.
- `EyeLoss(which: str, from_s: float, to_s: float | None = None, flicker_s: float | None = None, why: str = "other loss")`:
  `which` is `left`, `right` or `both`; `to_s=None` is for good; `flicker_s` alternates lost and seen at that period.
- `Realism(left: Optics, right: Optics, drift_deg_per_hour=(0.0, 0.0), jumps=(), p4_limit_deg=None, p4_scatter_deg=1.0, losses=(), scatter_deg=0.0, habit_deg=(0.0, 0.0), refuses=(), message="marks")`,
  frozen. `jumps` holds `(at_s, dx, dy)`; `refuses` holds dots, in degrees, it never looks at; `message` is `"marks"`
  or `"openiris"`. **Times are the eye's own seconds**: samples given × the frame period.
- `Eye(..., realism: Realism | None = None)`. `None` is today's eye, bit for bit. `Eye.truth: list[tuple[str, float, float]]`
  with realism on: per sample, the eyes truly valid (`"both"`, `"left"`, `"right"`, `"none"`) and where it truly looked.

With `message="openiris"` the poll writes a datagram with the lost part at exact zeros and reads it through `eye.parse`.
Scatter is drawn once a fixation, per axis; the P4 limit once a fixation, about `p4_limit_deg`. Drift and jumps move
the raw signal's meaning (the dot seems to move), never where it looks. Every new draw comes from a third generator
seeded `f"{seed}: the simulated eye's faults"`, so the two present ones do not move.

**Tests**
- `test_no_realism_is_the_eye_it_was`: the first 2,000 samples of seed 7 in the search task equal those of an eye built as before.
- `test_the_optics_are_the_design_tools`: for each of the tool's four `OPTICS` and the 19 dots, `raw` agrees with `forward` to 1e-12.
- `test_p4_is_lost_past_its_limit_in_both_message_forms`: limit 10, scatter 0: fixating (10.8375, 0) loses both eyes, (7, 0)
  neither; `why` is `"P4 lost"` said by `"tracker"` with marks, `"no P4"` said by `"inferred"` with openiris.
- `test_an_eye_lost_for_a_stretch_flickering_and_for_good`: `truth` and each sample's `valid` agree on every sample, for the
  three shapes of `EyeLoss`.
- `test_drift_and_a_jump_move_the_reading_not_the_gaze`: 3°/h for 600 s moves the reading by 0.5°; a jump of (0.4, 0)
  moves it by 0.4° from its instant; `truth`'s gaze is the same without either.
- `test_it_never_looks_at_a_dot_it_refuses` and `test_a_habit_moves_every_fixation_alike`: habit (0.5, 0), scatter 0: mean
  landing is the dot plus (0.5, 0) to 1e-9 at the center and at (7, 0).
- `test_scatter_is_per_fixation`: scatter 0.35 over 4,000 fixations gives a standard deviation within 0.02 of 0.35 on each axis.

**Commit:** `Give the simulated eye real optics, drift and lost reflections`

### Task 3: The fit chooses its map by the dots left out (§2, §4)

**Files:** modify `wl_xcon/calibration.py` (`constellation`, `fit_eye`), `tools/calibration_design.py` (a setup
`direct-map-choice`); create `docs/measurements/dev-machine/<date>-calibration-map-choice.md`; tests
`tests/test_calibration.py`, `tests/test_calibration_design.py`.

**Must not touch:** `GazeCalibration.to_yaml`, `basis_row`, `conditioning`, `MIN_CONDITIONING` (wl-xpreproc's contract);
the 2026-09 and 2026-12-12 records' numbers. **Welfare:** none. **Closes XC-720.**

**Interfaces, produces:**
- `DIRECT_EXTRA = ((7.0, 0.0), (-7.0, 0.0), (0.0, 7.0), (0.0, -7.0), (2.71, 2.71), (-2.71, -2.71))`;
  `constellation(geometry)` gives the present 13 then these in direct view at the default reach, 13 in the stereoscope
  or where `reach` is given.
- `DotHold(dot: tuple[float, float], raw: tuple[float, float])`, one good hold of one eye.
- `Score(kind: Model, miss_deg: float, per_dot: tuple[tuple[tuple[float, float], float], ...])`.
- `EyeFit(map: EyeMap | None, quality: str, affine: Score | None, second: Score | None, picked_by: str, dropped: tuple[int, ...], findings: tuple[Finding, ...])`;
  `quality` is `"good"`, `"fair"`, `"poor"`, `"not judged"` or `"no map"`; `picked_by` is `"score"`, `"only one possible"` or `"person"`;
  `dropped` indexes the holds given. `EyeFit.miss_deg -> float | None`, the score of the map in use.
- `fit_holds(holds: Sequence[DotHold], *, kind: Model | None = None, good_deg=0.5, fair_deg=1.0, tested_eccentricity_deg=None) -> EyeFit`.
  It never raises on finite or non-finite readings.
- `fit_eye(fixations, tested_eccentricity_deg=None)` keeps its signature and its findings, and chooses as `fit_holds` does.
- `score_map(eye_map: EyeMap, offset: tuple[float, float], holds: Sequence[DotHold]) -> Score`: an existing map on new holds (§7, §9).

A miss is `geometry.separation_deg(predicted, dot)`. A tie is scores within 1e-9°, and goes to the straight line.

**Tests**
- `test_direct_view_has_nineteen_dots_and_the_stereoscope_thirteen`: 19 distinct, eight of them past 10°, conditioning on the curved
  basis 0.3351 to 1e-4; the stereoscope's 13 as before.
- `test_a_dots_reading_is_the_median_of_its_holds`: holds at raw x 1.0, 1.0, 1.0, 1.0 and 1.5 read 1.0.
- `test_an_outlying_hold_is_dropped_and_one_at_the_limit_kept`: every dot's raw center on whole numbers, five holds at (0, 0),
  (±0.125, 0), (0, ±0.125) from it, one dot's fifth at (5, 0) instead: that one index alone in `dropped`. A dot with two holds
  5 apart drops neither.
- `test_the_map_that_predicts_the_left_out_dot_better_is_used`, the forward model, no scatter, the score to 1e-3:

  | Optics | Dots | Straight line | Curved | Used |
  |---|---|---|---|---|
  | moderate | all 19 | 0.221 | 0.090 | curved |
  | near-axial | all 19 | 0.069 | 0.093 | straight line |
  | strong obliquity | the 11 inside 10° | 0.153 | 0.017 | curved |

- `test_the_curved_map_must_survive_losing_any_dot`: each passes conditioning whole, and only the last is a candidate (`second is not None`):
  (0, 0), the four at ±5.41875 and (7, 0), 0.1947 and only six dots; the same with (−7, 0) and (0, 7), 0.1826 whole and 0.0379 with its worst dot out; and
  (0, 0), (−5.41875, ±5.41875), (±7, 0), (0, −7) and (2.71, 2.71), 0.2059 whole and 0.1028 at worst.
- `test_a_tie_goes_to_the_straight_line`: raw = degrees / 10 exactly, 19 dots: `map.model is Model.AFFINE`.
- `test_quality_at_its_edges`: scores 0.5 → good, 0.5001 → fair, 1.0 → fair, 1.0001 → poor (through `calibration.quality(miss, n_dots, good, fair)`);
  4 dots → `"not judged"` whatever the score; 2 dots, and 5 on a line → `"no map"`, `map is None`, with the finding
  `too-few-targets` or `degenerate-constellation`.
- `test_three_dots_make_a_map_that_is_not_judged`: `map` is straight-line, `affine is None`, `"not judged"`.
- `test_a_person_can_take_the_other_map`: `kind=Model.AFFINE` on the moderate case gives the straight line, `picked_by "person"`,
  both scores still given; `kind=Model.SECOND_ORDER` with six dots gives the straight line and says why in a finding.
- `test_a_map_is_scored_on_holds_it_was_not_fitted_on`: the moderate fit scored on its own dots moved by a 0.3° offset in x misses by
  0.3° within 0.05.
- `test_the_map_choice_record_is_what_the_tool_prints_now`, in the manner of `tests/test_calibration_design.py:121`.
- Existing `fit_eye` tests pass, but those that asserted the curved map for its own sake, changed with their reason.

**The record:** the choice against each map alone, at scatter 0.10, 0.20, 0.35 and 0.50°, holds 1, 2 and 5, the tool's four
optics, P4 lost past 8, 10 and 12° and not at all; error inside 10°; and the score beside the true error, so the claim
that it errs high is a number. It opens with the simulation warning the other records carry.
**Docs:** remove XC-720's line; EYE-06, EYE-33 and S5 §2 say "built".
**Commit:** `Fit both maps and use the one that predicts the dots left out (closes XC-720)`

### Task 4: One position from one eye or both (§6)

**Files:** create `wl_xcon/eyes.py`, `tests/test_eyes.py`; modify `wl_xcon/gaze.py` (`Tracked`); tests
`tests/test_gaze.py`, `tests/test_saccade.py`.

**Must not touch:** `saccade.py`; `Tracked` with `eyes=None`. **Welfare:** none.

**Interfaces, consumes:** Task 1's `Tracker.held`, `EyeReading.valid`. **Produces:**
- `EyeRule(left: bool = True, right: bool = True, return_after_s: float = 0.05, difference_over_s: float = 0.1, room: int = 256)`,
  frozen: an eye `False` is left out for its quality.
- `Eyes(rule: EyeRule, frame_period: float)`; `new_trial()`;
  `settle(frame: int, left: tuple | None, right: tuple | None, why_left: str, why_right: str) -> None`, once a frame, which sets
  `x`, `y` and `using` (`"both"`, `"left"`, `"right"`, `"none"`); `changes() -> tuple[EyeChange, ...]`, between trials;
  `incomplete_from: int | None`.
- `EyeChange(frame: int, eyes: str, why: str)`: `why` is `"start"`, `"left lost: <reason>"`, `"right lost: <reason>"`,
  `"both lost"`, `"left back"`, `"right back"`.
- `Tracked(..., eyes: Eyes | None = None)`. With it, `in_window(eye="both")`, `gaze_cyclopean` and the detector all read
  `eyes.x, eyes.y`.

**Tests**
- `test_both_eyes_are_averaged`: left (1, 0), right (2, 1) → (1.5, 0.5), `using "both"`.
- `test_losing_an_eye_does_not_move_the_position`: left (1, 0), right (2, 0) for 0.1 s, then right lost: x stays 1.5 to 1e-12;
  the same losing the left.
- `test_the_correction_is_the_mean_over_the_last_tenth_second`: 240 Hz; right − left goes from 1.0 to 2.0 0.05 s before the loss:
  x is the left's plus 0.75.
- `test_the_running_difference_starts_afresh_each_trial`: after `new_trial()` with only the left valid, x is the left's own.
- `test_an_eye_left_out_for_quality_gives_no_correction`: `EyeRule(right=False)`: x is the left's, whatever the right reads.
- `test_a_lost_eye_returns_only_after_a_twentieth_of_a_second`: at 240 Hz, valid for 11 frames then lost again: never used; valid for 12: back
  on the 12th, one `"right back"` row.
- `test_neither_eye_holds_the_last_position_then_is_lost`: the position stands for 0.05 s with `signal "ok"`, then `signal "lost"`,
  `gaze_cyclopean is None`; one row, `("none", "both lost")`, at the frame it began.
- `test_losing_an_eye_is_no_saccade_and_no_window_crossing`: a still eye, the eyes' maps 0.8° apart, the right flickering every
  0.1 s for 10 s, a 0.5° window about the mean: the detector confirms no saccade and `in_window` is `True` on every frame.
- `test_the_changes_agree_with_the_truth_on_every_frame`: the simulated eye with a stretch, a flicker and a loss for good: expanding
  `changes()` gives, at every frame, `truth` delayed only by the return rule.
- `test_changes_past_their_room_say_from_when`: `room=4`, ten changes: four rows, `incomplete_from` the fifth's frame.
- `test_a_window_naming_one_eye_gets_that_eye_or_nothing`: right lost: `eye="right"` is judged on its held position for 0.05 s,
  then `False`, though the left is in the window.
- `test_without_eyes_the_stereoscope_is_as_it_was`: `tests/test_gaze.py` and `tests/test_per_eye.py` pass with `eyes=None`; with one eye
  lost, `eye="both"` is `False` after the staleness and the detector is fed nothing new.
- The frame allocation test, parametrized with `eyes`: no more objects than without.

**Commit:** `Take one gaze position from both eyes or the one that tracks`

### Task 5: The chooser of dots and the keeper of maps, as pure logic (§2, §3, §7, §9, §12)

**Files:** create `wl_xcon/calblock.py`, `wl_xcon/eyemaps.py`, `tests/test_calblock.py`, `tests/test_eyemaps.py`.

**Must not touch:** `taskd.py`, `record.py`, `resume.py`, `calibration.MappingLog` (it is used as it is). No clock, no
socket and no session in either module; files only through a path given. **Welfare:** none. XC-283 and XC-457 are answered here and close in Task 8, when a session uses it.

**Interfaces, consumes:** Tasks 1 and 3. **Produces:**
- `calblock.Settings`: frozen, one field a row of §13 that the block reads, with that row's start:
  `holds_per_dot=5, window_deg=4.0, first_window_deg=8.0, read_last_s=0.3, least_valid=0.5,
  steady_deg=0.5, plausible_deg=25.0, out_of_reach_tries=3, out_of_reach_past_deg=8.0, never_held_tries=10, early=True,
  early_holds=2, early_moved_deg=0.1, good_deg=0.5, fair_deg=1.0, rerun_holds=1, rerun_worst=6`. The task's own settings (hold, look time, dot, loss tolerance) are Task 7's; `window_deg`
  is the task's `cal_window`, handed in.
- `judge(samples: Sequence[Sample], which: str, mapping: Mapping, facts: SourceFacts, settings: Settings) -> Judged`;
  `Judged(good: bool, raw: tuple[float, float] | None, why: str, valid_share: float, no_signal: bool)`. `samples` are the hold's
  last `read_last_s`. `why` is `""`, `"half its samples lost"`, `"not steady"`, `"outside the tracker's range"` or `"not plausible"`.
- `Chooser(dots, settings, seed: int, mode: str, start: Mapping, set_aside=())`, `mode` `"usual"`, `"first"` or `"rerun"`:
  `next() -> Ask | None`; `Ask(dot, window_deg: float, by_key: bool)`;
  `tried(left: Judged, right: Judged, completed: bool, by_hand: bool) -> None`;
  `skip(dot)`, `repeat(dot)`, `end()`, `take(which, kind: Model | None)`;
  `dots() -> tuple[DotState, ...]`; `DotState(dot, left: int, right: int, need: int, closed: str)`, `closed` one of `""`, `"done"`,
  `"skipped"`, `"out of the tracker's reach"`, `"never held"`;
  `fits() -> tuple[EyeFit, EyeFit]`; `new_map: bool`, true at the end of a pass that has a map to put in force;
  `ended: str`, `""` or why (`"every dot is done"`, `"stopped early"`, `"ended by hand"`).
- `eyemaps.EyeMaps(facts: SourceFacts, view: str, write: Callable[[dict], None])`: `log: MappingLog`, `current`, `net_shift(which)`,
  `quality(which)`; `install(fits, why, by, at, trial, holds)`, `shift(left, right, why, by, at, trial, fixations)`,
  `choose(choice, by, at, trial, scores)`, `note(row)`; each makes a version where the map changes, and one row.
  `rule(settings) -> EyeRule`: which eyes the tasks use (§4's table, §7's choice 4).
- `eyemaps.past(root: Path, subject: str, other_than: str, view: str, facts: SourceFacts) -> tuple[Mapping | None, str]`: the newest
  earlier session's last map in force, net shift folded in, and its session's number; or `None` and a sentence.
- `eyemaps.last(directory: Path) -> tuple[Mapping | None, int]`: the map in force at a record's end, and the highest version.
- A row of `eye_maps.jsonl`: `row` (`"map"`, `"shift"`, `"choice"`, `"switch"`, `"setting"`), `version`, `was`, `at`, `at_local`, `trial_number`, `by`,
  `why`, `source`, `speed_hz`, `optical_setup` (each `"not stated"` where `None`), `view`; for a map, per eye `kind`, `x`, `y`, `offset`, `quality`,
  `miss_deg` (both kinds), `holds` (dot, raw, good, why, by_hand, trial_number); for a shift, per eye `offset`, `net` and `fixations`.

**Tests, `judge`**
- `test_a_good_hold_gives_the_median_of_its_last_samples`; `test_half_valid_passes_and_less_does_not`: 36 of 72 good, 35 refused.
- `test_steady_is_half_a_degree_and_asked_only_with_a_map`: median distance 0.5° good, 0.51° refused; with version 0, good.
- `test_a_huge_reading_is_not_plausible` (1e100 on one axis; XC-457) and `test_twenty_five_degrees_is_the_edge`: 25.0 good, 25.1 not.
- `test_a_declared_range_is_kept`: `raw_range=(-2, 2)`, raw 2.1: `"outside the tracker's range"`.
- `test_no_signal_is_no_usable_sample_at_all`: 0 of 72 valid is `no_signal`, 1 of 72 is not, and both are refused.

**Tests, `Chooser`**
- `test_the_center_comes_first_then_every_dot_once_a_pass`: 19 asks in pass one, the first (0, 0) at 8° and the rest at 4°, no dot twice;
  the order is the same for the same seed and not for another.
- `test_a_dot_is_done_at_five_good_holds_of_each_eye`: 5 left and 4 right is not done; its count reads 4.
- `test_three_tries_with_no_signal_set_a_far_dot_aside`: at (10.8375, 0) three in a row close it for that eye; two, a good one, then two do not.
  At (7, 0) three do not.
- `test_ten_failed_tries_close_a_near_dot_as_never_held`, a sum, not in a row.
- `test_an_eye_that_never_tracks_goes_out_of_service_after_the_first_pass` (Review Focus 2): the right never seen, early stop off: the block
  ends in exactly 95 tries when every other try is good, the right's fit is `"no map"`, and `repeat((0, 0))` brings it back.
- `test_it_stops_early_only_when_good_and_settled`: both eyes good and the map moved 0.09°: stops after pass two; 0.1°: goes on; one
  reachable dot at one hold: goes on; `early=False`: goes on to the end.
- `test_the_outer_eight_lost_still_ends`: P4 lost past 10°: the eight are out of reach, `ended` is not `""`, the map is fitted on 11 dots.
- `test_the_first_session_asks_by_key_until_there_is_a_rough_map`: center, (7, 0), (0, 7), each `by_key`; those three held, `new_map` is true and (−7, 0), then
  (0, −7), are asked with `by_key` false. With the hold at (7, 0) refused, (−7, 0) is asked by key too: center, (0, 7) and (−7, 0) make the map. Then the ordinary
  passes ask for all 19, the key holds kept.
- `test_skip_and_repeat`; `test_end_by_hand_keeps_the_fit_so_far`.
- `test_a_rerun_takes_one_hold_a_dot_then_the_six_worst`: 19 asks; if not good, 6 more, the highest misses; a dot stops at 5 holds; it ends when the
  eyes in use are good; dots set aside earlier are never asked.

**Tests, `eyemaps`**
- `test_each_shift_passes_the_new_net_total`: shift by (0.2, 0), then by (0.1, 0): `net_shift` is (0.3, 0), and `current.offsets` the same; an
  install sets it to (0, 0).
- `test_the_rule_uses_good_and_fair_eyes`: good and fair → both; good and poor → the good one; both poor → neither, and with the
  choice `"start anyway"` the better alone.
- `test_a_past_map_is_the_newest_from_the_same_tracker_and_setup`: the 3rd of four folders wins where the 4th is another animal's; its shift folded in.
- `test_a_past_map_from_another_speed_or_optical_setup_is_not_used`: a map at 500 with a session at 1000, and setup `a` against `b`:
  `None`, and the sentence names both; `None` against `None` matches.
- `test_a_damaged_past_record_is_passed_over`: half a line, a missing key, a non-finite coefficient: the next older session's, never an exception.
- `test_every_row_carries_the_speed_and_the_optical_setup`, `"not stated"` where the source gives none.

**Docs:** none; `Collector` and `Calibrating` stand until Task 8 removes them.
**Commit:** `Choose the dots, judge each hold per eye and keep every map`

---

# Phase B: on the kiosk branch, merged in

**Before Task 6:** `kiosk-design` is merged into this branch, and the suite is green (the coordinator, 2026-12-12: not its
merge to main, since its code is final and reviewed and only the PI's approval is to come; if that changes code, a
second merge brings it). If the merged code differs from what Task 6 describes, the plan is corrected first. Written
from `ac151174`; merged at `7f320ae8`.

### Task 6: Lift the boundary and play-one-trial out of the trial loop (§17)

**The first task that needs the kiosk branch, merged in before it. Built 2026-12-12**: the merged code was as described here.
What the task settled, for those after it:
- **The digests hold each file's rows, not its raw bytes**: numbers to nine decimals, the checkout's and the session's paths,
  the task's hash and drawn request ids by name, since those differ between machines. The byte comparison was the ledger's, of
  the same six on one machine (`record_six.py`). A key a later task adds to every line (Task 8's `mapping_version`) is
  named in the test's `LEFT_OUT`; a digest is not taken again for it.
- **`_play` moves the session's time on, and the open block's start with it while training is frozen** (`_elapsed`, `_block_from`),
  before the outcome marker, as the loop did. So the time an aside takes is taken off the interrupted task by setting
  `_block_from` and `_run_from` from where `_elapsed` stood before and after it, not by adding each trial's again.

**What it should find in the merged `taskd.py`:**
- `Session.run(...)` is a thin driver over `Session.trials(...) -> Generator[int, Turn, Census]`, which yields the trial index at the
  top of each pass, before its drain, and is resumed with `Turn.RUN`. Rigs and kiosk lanes both run it. The code to lift is in `trials`.
- Beside this branch's parts of a trial: `next_index`, `wire_number`, `trial_gap` and `record.gap`, `trial_identity`, `each_frame_also`,
  `run.Interrupted`, touch holds in `run._Loop`, and `_stage_carry`, `_stage_lines`, `went_on` and `_stop_left`, which count back through `trials.jsonl`.
- `link.SCHEMA` at 29 or more, and three more welfare-listed items.

**Files:** modify `wl_xcon/taskd.py`; create `tests/test_play_one_trial.py`.

**Must not touch:** any listed item; the order of any strobed word, row or frame; `run.py`, `levels.py`, `record.py`.
**Welfare:** listed functions are called from new places (`_ends`, `_hold`) and none is changed; say so in the commit.

**Interfaces, produces:**
- `Session._boundary(index: int, publish: Callable[[], None]) -> str`: one pass from the drain to a held pause, returning
  `"go"`, `"again"` or `"stop"`. `yield index` stays in the caller.
- `Session._play(trial: Trial, shown_values: dict, index: int, *, make_world, each_frame, begin: Callable[[], tuple[Position, tuple]], task: str) -> Played`:
  from the world's making to `TRIAL_END`, the start row and stamps included. `begin` takes the trial's number and its block's words, and is called once the
  world is made, as today, so a world that raises takes no number.
- `Played(result: Result, world: object, fluid_ml: float, last_reward_at: float | None)`, frozen.

**Tests**
- `test_the_lift_changes_no_byte_of_the_record`: before the lift, a script of the ledger folder runs six seeded sessions on an injected
  clock (a plain run; a plan with a staircase and a drum; a pause, a scheduled stop and a manual reward; a display fault; a resumed session; a kiosk
  with two lanes) and keeps every file of each folder and every word sent to the card; after it, all are byte-identical. The six
  digests are committed in the test, with the sentence that they are the trial loop's record before the lift.
- `test_the_boundary_stops_on_the_out_of_cage_limit_before_any_trial`: `_boundary` returns `"stop"`, no world is made.
- `test_a_fault_inside_play_leaves_the_trial_started_and_not_ended`: as today, the start row written, no line.
- The whole suite, unedited.

**Commit:** `Lift the boundary and play-one-trial out of the trial loop, with no change in the record`

### Task 7: The calibration task, its key and its reward entry (§3, §11, §13)

**Files:** modify `tasks/calibration.py`, `tasks/allocation.py`, `tasks/reference_bounds.py`, `tasks/eight_hour_bounds.py`, `wl_xcon/task.py`,
`run.py`, `check.py`, `declarations.py`, `preflight.py`, `service.py` (`_preflight` only), `link.py`, `serve.py`, `taskd.py` (`each_frame`, `_stamp`,
`_play`); tests `tests/test_run.py`, `test_reference_tasks.py`, `test_link.py`, `test_serve.py`, `test_service.py`, and create `tests/test_by_hand.py`.

**Must not touch:** listed code. `_hold` hands a press to `Session._stamp`, which is not listed and tells it from a mark; `preflight.gate` and
`Service._start` judge the new check as they judge any item. **Welfare: W1 and W2, the PI's approval before the merge.**

**Interfaces, consumes:** Task 6's `_play`. **Produces:**
- `task.ByHand()`, a guard, fired by the loop on the frame the key arrives, **read before the signal test**, so it fires while no eye is tracked;
  `run_trial(..., by_hand: Callable[[], bool] | None = None)`. `check` refuses one in a trial that shows no stimulus before it (`by-hand-without-a-dot`).
- `tasks/calibration.py`: a start from §13 for every `Param` but the dot's place, with two new ones, `target_size` (0.3) and `lost_for` (2.0 s, its
  `Tolerances.tracker_lost`); `Reward("reward_calibration")`; a `ByHand` edge in both states, ending `CORRECT` and paying. Codes 4107 and 4108 leave `tasks/allocation.py`.
- `declarations.BOUNDED["reward_calibration"]`; in the two reference bounds files the entry, half their `reward_correct`, the same maximum.
- `link.BY_HAND = 1 << 63`; `POST /commands` takes `{"kind": "by_hand"}` and sends it on the mark socket, ahead of every command.
- `preflight.REWARDS = "reward entries"`, an item of every run: each entry the task rewards through (`declarations.rewarded_through`) is in the session's bounds, else it fails
  with the file and the line to add.
- `Session._play` reads off, at most 64 of them, the presses waiting before `TRIAL_START`, so none counts for the next dot.

**Tests**
- `test_the_key_ends_the_trial_correct_and_pays_while_the_signal_is_lost`: lost from frame 1, the key on frame 30: `CORRECT` on frame 30, one `reward_calibration`; the same in `hold`, and with the signal ok.
- `test_without_the_key_a_lost_signal_ends_at_two_seconds`: `TRACKER_LOST` on the first frame past 2.0 s.
- `test_three_presses_in_one_trial_pay_once_and_none_counts_for_the_next_dot` (Review Focus 1): frames 30, 31 and 32, and two more between trials: one delivery, and the next trial runs to its own end.
- `test_a_press_between_dots_or_in_a_pause_pays_nothing_and_says_so`; `test_a_press_in_a_task_without_the_guard_pays_nothing`.
- `test_a_press_is_no_mark`: no `mark` row, no stamp; a mark sent beside it is stamped as ever, and 2^53 − 1 is still a mark.
- `test_the_reward_is_its_own_entry_and_counts_as_fluid`: `reward_correct` 0.15, `reward_calibration` 0.075: each completed hold delivers 0.075 and `commanded` is their sum; setting
  `reward_correct` to 0.30 leaves 0.075.
- `test_a_bounds_file_without_the_entry_refuses_a_calibration_and_not_a_task`: no word strobed, nothing delivered, the sentence names the file and the line; the visual search starts.
- A frame with `by_hand` allocates nothing more. The manifest test and `tools/welfare_diff.py` show no listed item changed.

**Docs:** XC-183's line keeps the other three tasks; EYE-11 says "built".
**Commit:** `Let a person accept a calibration hold by key, and pay it from its own entry`

### Task 8: The block, in a session (§2, §3, §7, §12)

**Files:** modify `wl_xcon/taskd.py`, `service.py`, `link.py`, `record.py`, `resume.py`, `warnlist.py`, `gaze.py` (`Calibrating`, `_Watched` removed),
`calibration.py` (`Collector`, `conditions` removed), `simulate.py`, `simeye.py` and `pointer.py` (their worlds take `eyes`); create `tests/test_calibration_session.py`;
tests also in `test_gaze.py`, `test_link.py`, `test_record.py`, `test_resume.py`.

**Must not touch:** listed code; `tasks/calibration.py`. **Welfare:** none beyond Task 7's, whose items it puts to use. **Closes XC-001, XC-283 and XC-457.**

**Interfaces, consumes:** Tasks 3 to 7. **Produces:**
- `link.EyeCommand(by: Actor, act: str, dot=None, eye=None, kind=None, choice=None, name=None, value=None)`, `act` one of `skip`, `repeat`, `end`, `kind`, `choose`, `set`;
  `choice` one of `repeat`, `simpler`, `last`, `anyway`. `set` changes one field of `calblock.Settings` (Task 10 adds `drift.Settings`'), from the next dot, and writes a `setting` row with
  `name`, `was` and `now`. Hold, window, look time, dot size and light, and the loss tolerance are the task's own settings, changed as any task's; the reward is its bounds entry's.
- `Telemetry.eye: EyeFrame | None`: dots, fits, set aside, time, rewards and mL of this block, holds by key, the map's version and net shift, the eyes the tasks use, and what is awaited.
  `link.SCHEMA` goes one above what main then holds.
- `Session.eyemaps: EyeMaps | None`, for the session's life. `calblock.is_block(task) -> bool` (Call 6). `Session._calibrate(index, publish, make_world) -> Generator[int, Turn, None]`, the pass
  that takes the ordinary one's place for a calibration run; it stays at its boundary while a choice is awaited, asking `_ends` every pass.
- Files: `eye_maps.jsonl`; `eyes_used.jsonl` (`trial_number`, `frame`, `at`, `at_from`, `eyes`, `why`, and `incomplete_from` where set), `at` worked out from the trial's start and the frame
  period, so `at_from` is `"frame"`, and a row `none` as each trial ends; `eye_calibration.yaml`, rewritten whole through a temporary name; each trial's line `mapping_version`, `null` with no gaze.
- `warnlist.of_eye_calibration(...)`: not calibrated this session; started on a poor map; the tracker's speed or optical setup is not the map's; a task's windows reach past the outermost dot used.

**Tests**
- `test_a_session_starts_and_ends_with_a_map_in_use`: the simulated eye, moderate optics, scatter 0.2, P4 lost past 10°: the run ends itself; both eyes good; the map's
  true error at the 11 inner dots under 0.5°; the next task's trials are scored through it and cite its version.
- `test_the_yaml_is_one_their_reader_accepts`, with wl-xpreproc's own reader; a poor eye is absent; no map, no file; one `.yaml` in the folder.
- `test_a_usual_day_shifts_last_sessions_map_on_the_first_center_hold`: yesterday's map off by (3, −2): after the center a `shift` row carries it and the next window is 4°.
- `test_the_calibration_starts_from_the_page_with_no_value_typed`: the block gives each dot's place, so the pre-flight asks for none.
- `test_a_first_session_is_started_by_key`; `test_a_key_press_pays_though_its_samples_are_refused`: both eyes refused, each saying why, one delivery.
- `test_a_block_with_one_eye_dead_ends_and_the_other_eye_is_used` (Review Focus 2).
- `test_a_poor_result_waits_for_a_choice`, each of the four: what is in force after, and its row with who and the scores; the out-of-cage limit reached while waiting ends the run; a `Stop`
  while waiting leaves the new map out of use and says so.
- `test_a_resumed_session_uses_the_last_map_in_force` (Review Focus 3): killed in the middle of pass three: the map, version and net shift of the last row; the next version is one higher; half a
  last row is passed over.
- `test_eyes_used_resolves_every_frame`: for a session with a flicker and a loss for good, the file expanded equals the eye's `truth` under the return rule; no row is written inside a trial.
- `test_a_setting_changed_in_a_block_holds_from_the_next_dot_and_is_recorded`: holds per dot 5 to 3 in pass two: one `setting` row, and the block ends at 3; a value that is no number, or
  below its least, is refused with a sentence.
- `test_a_task_without_a_calibration_warns_by_name_and_runs`; `test_a_map_from_another_speed_is_warned_of`.
- `test_a_session_without_gaze_writes_none_of_the_three_files`, and its lines say `mapping_version: null`.
- The manifest test and `tools/welfare_diff.py` show no listed item changed.

**Docs:** architecture.md (the new modules, files and telemetry); `docs/pending-wl-preproc-amendments.md` (§12's asks 3 to 5; wl-xonline is told by message); remove the three lines closed;
EYE-05 to EYE-12, EYE-15 and EYE-32 say "built".
**Commit:** `Calibrate the eyes at session start, on the rig's own trial loop (closes XC-001, XC-283, XC-457)`

### Task 9: A live source in a session (§5)

**Files:** modify `wl_xcon/eye.py`, `cli.py` (the `--eye-source` option only), `service.py`, `preflight.py` (`unmeasured`'s eye item); create
`tools/measure_eye_poll.py`, `docs/measurements/dev-machine/<date>-eye-poll.md`; tests `tests/test_eye.py`, `tests/test_service.py`.

**Must not touch:** the listed parts of `cli.py`; `UdpSource`'s protocol. **Welfare:** none.

**Interfaces, consumes:** Tasks 1 and 8. **Produces:** `eye.Newest(source, facts)`: a thread that polls the source and keeps the newest sample; `poll(at) -> Sample | None`
gives each sample once and never waits; `close()`. `eye.named(text: str) -> Newest`, for `openiris:HOST[:PORT]`, port 9003 by default. A real session with a source has `Tracked` worlds with
`Eyes`; without one it is as today.

**Tests**
- `test_a_frame_never_waits_for_the_tracker`: a source whose poll blocks 1 s: `poll` returns `None` at once, and the trial ends `TRACKER_LOST`.
- `test_only_the_newest_sample_is_kept`: five sent between two polls: the fifth, then `None`.
- `test_a_source_that_dies_is_lost_signal_never_an_exception`; `test_close_ends_the_thread_and_frees_the_port`.
- `test_a_bad_source_name_stops_the_start_with_a_sentence`: `"openirs:1.2.3.4"` and a port of 70000.
- `test_a_calibration_over_a_real_socket`: a fake OpenIris on loopback answering from the simulated eye: a whole block, a map per eye, `source: "OpenIris"`, `speed_hz: "not stated"`.

**The record** states what the poll costs a frame on the dev machine, and that it says nothing of the rig.
**Commit:** `Read a live eye tracker in a session, without a frame waiting on it`

### Task 10: Drift (§8)

**Files:** create `wl_xcon/drift.py`, `tests/test_drift.py`; modify `wl_xcon/run.py` (`Result.fixation`), `taskd.py`, `link.py`, `eyemaps.py`; tests
`tests/test_run.py`, `tests/test_calibration_session.py`.

**Must not touch:** listed code; `Result`'s present fields. **Welfare:** none.

**Interfaces, consumes:** Tasks 4, 5 and 8. **Produces:**
- `Result.fixation: tuple[int, int] | None = None`: the frames of `FIXATION_ACQUIRED` and of the completion of the trial's first completed fixation hold.
- `drift.Settings(warn_deg=0.3, over=10, least=3, center_deg=1.0, hold_s=0.3, suggest_rerun_deg=1.0, automatic=False)`.
- `drift.Drift(settings)`: `seen(trial_number, at, point, hold_s, left, right, used)`, each a median position or `None`; `offset(which) -> tuple | None`, `which` also `"used"`;
  `count`; `warning: bool`; `due: bool` (automatic); `shift() -> tuple[tuple, tuple]`, per eye minus its median, (0, 0) for an eye with none; `fixations()`; `restart()`.
- `EyeCommand.act` gains `shift` and `automatic` (`choice` `"on"` or `"off"`), and `set` takes `drift.Settings`' fields; `EyeFrame` gains the drift fields.

**Tests**
- `test_the_offset_is_the_median_of_the_last_ten`: eleven fixations, the first at 5.0 and ten at 0.3 in x: 0.3.
- `test_the_warning_is_at_three_tenths`, on the position in use: 0.3 warns, 0.299 does not; on one eye alone it does not.
- `test_only_central_completed_holds_count`: a point at (1.01, 0), a hold of 0.29 s, a broken hold: none is counted; a wrong answer after a completed hold is.
- `test_each_shift_leaves_the_right_net_total`: true drift (0.4, 0): after a shift the net is (−0.4, 0), the version one higher, the list empty, and the next ten read under 0.05.
- `test_a_second_shift_at_once_is_refused_and_corrects_nothing` (Review Focus 5): refused with "no central fixations since the last change"; net and version unchanged.
- `test_two_fixations_are_too_few_to_shift`: the button gray at 2, not at 3.
- `test_the_switch_shifts_only_with_ten_in_and_past_the_limit`, at a trial boundary, its row `by` `{"kind": "system", "name": "automatic"}` and its ten fixations; off, never. Turning it is a `switch` row.
- `test_a_shift_outside_a_run_is_refused_saying_why`; `test_a_shift_in_a_pause_holds_from_the_next_trial`.
- `test_a_task_with_no_central_fixation_says_not_measured`; `test_a_rerun_is_suggested_past_one_degree` of net shift: 1.0 no, 1.01 yes.
- `test_the_log_says_when_what_who_and_from_what`: every field §8 names, for a shift by hand.

**Commit:** `Measure drift on the tasks' own fixations, and shift the map when asked`

### Task 11: Step aside, and the rerun (§9)

**Files:** modify `wl_xcon/taskd.py`, `levels.py`, `record.py`, `resume.py`, `link.py`; create `tests/test_rerun.py`; tests `tests/test_levels.py`, `tests/test_restart_carry.py`.

**Must not touch:** listed code, **`_stop_left` among it** (Call 9's `index` −1 is what keeps it right unchanged). **Welfare: W3, the PI's approval before the merge.**

**Interfaces, consumes:** Tasks 5, 6, 8 and 10. **Produces:**
- `Levels.start_aside(task: str) -> Position`: `trial_number` and `trial_in_task` move; the eight others read 0; no block or run count moves. `Levels.end_aside(result)`: the session's
  and that task's tallies only.
- `Session._step_aside(index, publish, make_world) -> Generator[int, Turn, None]`, entered at a boundary of the task's run; it uses `_boundary(index, ...)`, so `_ends`, a pause and a
  stop act as in any run. `CALIBRATION_START` (258) before its first trial and `CALIBRATION_END` (259) after its last, on every way out but a dead process.
- `record.trial(..., interlude: str | None = None)`; `_stage_lines` and `went_on` pass over a line with one; `resume.read`'s sums do not.
- `EyeCommand.act` gains `rerun`, `use_new`, `keep_old`; `EyeFrame` the old and new scores side by side.

**Tests**
- `test_a_rerun_returns_to_the_same_block_with_its_counts_unchanged`: a planned run with a staircase, stepped aside after trial 12 of 40: the scheduler, the staircase, `trial_in_block`, the
  trials owed and the run's `index` are equal before and after; the conditions drawn afterward are those of a run with no rerun.
- `test_a_stop_after_forty_trials_is_not_brought_nearer`: scheduled before a rerun of 19: the task plays its 40.
- `test_a_restart_after_a_rerun_carries_the_blocks_count` (Review Focus 3): killed 5 trials after a rerun at 12: 17 carried of 40, and the day's fluid holds the rerun's 19 rewards.
- `test_the_out_of_cage_limit_ends_a_rerun`: at the next boundary; 259 strobed; the run ends with the limit's reason.
- `test_a_stop_for_fluid_counts_the_reruns_rewards`; `test_a_pause_in_a_rerun_holds_and_resumes_there`.
- `test_old_and_new_are_scored_on_the_same_holds_and_nothing_switches_unasked`: the old map stays in force until `use_new`, which zeroes the net shift; `keep_old` writes a `choice` row and changes nothing.
- `test_a_rerun_adds_the_six_worst_until_the_eyes_in_use_are_good`.
- `test_a_rerun_is_refused_between_runs_in_a_calibration_and_at_a_kiosk`, each with its sentence.
- `test_their_codes_bound_the_reruns_trials`: 258, the trials' words, 259, no `BLOCK_START` between.

**Docs:** architecture.md's trial loop; XC-025 stays open, its line saying the step aside is built; the ask of wl-xpreproc (§12 asks 2 and 5).
**Commit:** `Run the dots again in the middle of a task without losing its place`

### Task 12: The console (§10)

**Files:** modify `wl_xcon/web.py`, `serve.py`, `link.py`, `taskd.py` (the gaze telemetry's send); tests `tests/test_page_browser.py`, `tests/test_web.py`, `tests/test_link.py`.
Read first the approved mock-ups in `.superpowers/mockups-calibration/` (git-ignored; `calibrating.html`, `calibration-poor.html`, `drift.html`) and §10's two corrections.

**Must not touch:** listed code; the kiosk's page. **Welfare:** none. The lab's colors exactly as the console's own tokens hold them.

**Interfaces, consumes:** `EyeFrame`, `EyeCommand`, `BY_HAND`. **Produces:** `link.GazeNow(left, right, used, eyes, hold_s, at)`, sent with the publisher's own drop-the-oldest rule, at most
every 0.05 s, from a frame only as a copy into a buffer allocated once.

**Tests**
- `test_the_eye_calibration_tab_shows_the_choosers_counts`: `0 of 95 holds`, then the frame's; a dot out of reach is hollow and named apart.
- `test_a_poor_result_opens_with_its_reasons_and_four_choices`, each saying which eyes the tasks would use; a click sends that `EyeCommand`.
- `test_a_fair_eye_reads_as_used`; `test_the_drift_strip_stands_above_every_tab` with off by, corrected (x, y, size, per eye), eyes in use, when calibrated and the map's version.
- `test_the_shift_button_is_gray_with_its_reason_under_three_fixations`.
- `test_key_a_sends_by_hand_only_outside_a_text_box`: A in the mark's note types an a; held down, it sends once.
- `test_every_setting_of_the_block_is_on_the_page`: each row of §13, by its name and start.
- `test_nothing_is_cut_or_overlapping` at 1024, 1280 and 1440 px, dark and light, for the three screens with the longest animal name, reason and warning.
- `test_a_frame_that_sends_gaze_allocates_nothing_more`; `test_gaze_telemetry_lost_changes_no_record`.

**Docs:** S9a's page section; screenshots for the PI in the ledger folder.
**Commit:** `Show the calibration, its result and the drift on the console`

### Task 13: Codes and neighbors (§12, §17)

**Waits also for `paradigms` in both repositories.**

**Files:** modify `docs/superpowers/specs/2026-10-07-engine-design.md` (§12 item 2, §20 item 1), S5 §7, `docs/design/architecture.md`, `docs/references/decisions.md`,
`docs/pending-*-amendments.md`; `tests/test_calibration_session.py`. In wl-xtasks, on a branch of the same name: the task code.

**Must not touch:** `wl-preproc` (asks only, through its amendments page). **Welfare:** none.

**Interfaces, consumes:** the paradigms build's declared task names and codes 100 to 255. **Produces:** the calibration task's code, the next free in wl-xtasks.

**Tests**
- `test_the_session_start_block_strobes_the_calibration_tasks_code`: the block's words carry the allocated code, not 0.
- `test_wl_preproc_reads_the_session_start_block_as_a_calibration`, with its own decoder, `GAZE_CALIBRATION_TASK_CODE` patched to the number until it mirrors it.

**Commit:** `Give the calibration task its code, and amend the specs it changed`

---

## After Task 13 (or after Task 12, should `paradigms` be late)

1. The whole-build review, then its fixes.
2. One hand-dispatched mutation sweep in CI (`gh workflow run ci.yml --ref calibration-block`, after the branch is pushed on the coordinator's word), every shard read to its closing line.
3. W1, W2 and W3 put to the PI for his welfare approval, in plain words.
4. The merge ask, by name; check for a wl-xtasks branch of the same name first.

## What the plan leaves to the rig

§18's list: where P4 is lost in our animals, how gaze scatters, how fast drift comes, what OpenIris sends when one eye is lost, and whether 0.5° and 1° are the right limits.
