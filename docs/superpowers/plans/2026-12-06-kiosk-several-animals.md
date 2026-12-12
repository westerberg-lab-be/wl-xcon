# One kiosk session, several animals: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
> The PI's process rule of 2026-11-07 governs: "a plan is a design and a list of tests, built once"; **a fresh builder
> per task**, no per-task review, **one whole-build review at the end**. A builder sees its own task, this header,
> Global Constraints, Review Focus, Calls, the design, and the Interfaces blocks of earlier tasks. No complete code is
> given here; the tests are the specification.

**Status: written 2026-12-06, not started.** Phase A touches no welfare-listed code and may start at once. **Task 6 is
a STOP**: nothing after it is built until the PI approves its numbered items by name. Task 17 is a second STOP (the
console's look). Task 21 cannot start before `wl-touchtrain`'s interface note exists.

**Goal:** one kiosk session in which any number of face-identified animals each run their own task, under their own
welfare account (`CAGE_SIDE`), into their own record, every §2 decision enforced in code and tested on a simulated
cage before any hardware.

**Architecture:** a new `wl_xcon/kiosk.py` drives the session: at each trial boundary it reads `Identity`, binds the
trial to one confirmed animal's lane, and resumes that lane. **A lane is a `taskd.Session` in lane form** (Call 1): its
own bounds, `Welfare`, values, scheduler, levels, climb, staged edits and record, sharing the kiosk's card, clock,
pump and display. New inputs `wl_xcon/identity.py` and `wl_xcon/touch.py` follow the apparatus pattern (`Protocol`,
`Simulated`, `Absent` that refuses); standing assignments live in `wl_xcon/assignment.py`.

**Tech Stack:** Python 3.11-3.13, standard library only for the new modules (`fcntl`, `struct`, `os`, `zoneinfo`);
the existing console (`web.py`, `serve.py`, `link.py`); pytest with `-n auto`; Playwright for browser tests.

**Spec:** `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md` (approved 2026-12-06; §N below are its
sections). S13 (`2026-08-31-S13-kiosk-design.md`) §2-§4 stand.

**Where:** worktree `.claude/worktrees/kiosk-design`, branch `kiosk-design`, from `main` `7b70ab8e`. Ledger,
git-ignored: `.superpowers/sdd/2026-12-06-kiosk-several-animals/`.

## Global Constraints

- **US English** in code, docs and comments; UTF-8 declared first in every HTML page.
- **No timing claim without a measurement** from a `tools/` script committed under `docs/measurements/`: not for face
  ID, touch, the grace, the USB bridge or a lane switch. Every bound is a setting labeled "(engineering default,
  unmeasured)" (§5.3, §5.4a, §6).
- **Sim first.** Every piece ships with a simulated-cage test (`tests/_cage.py`, Task 5): scripted arrivals,
  departures, swaps, unsure spells, unknown faces and shared drinking, before any hardware (§6). No animals at the
  kiosk until this is built (D18).
- **Hot path.** No allocation, logging I/O or unbounded work per frame. **Lane switches happen only at trial
  boundaries**; identity is read per frame only as a preallocated latest reading; the mid-trial ending raises a
  prebuilt exception (Call 3). GC is managed around trials as today.
- **Welfare-listed code** (`tests/welfare_manifest.json`; architecture.md's list) changes only after the PI's named
  approval (Task 6), and its manifest hash is updated only in a commit whose message names that approval and its date.
  No item is added to the list unless he says so (Task 6 asks). Phase A's welfare log reads "nothing to read".
- **Commit only behind the full suite in one `&&` chain**, run from the worktree (never `-I`):
  ```bash
  cd /Users/jakewesterberg/GitHub/wl-xcon/.claude/worktrees/kiosk-design && set -o pipefail && \
  PY=/Users/jakewesterberg/GitHub/wl-xcon/.claude/worktrees/engine-a2/.superpowers/venv/bin/python && \
  WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 \
    $PY -m pytest -q -p no:cacheprovider -n auto 2>&1 | tee .superpowers/sdd/2026-12-06-kiosk-several-animals/suite-T<N>.log && \
  python3 tools/welfare_diff.py 7b70ab8e HEAD | tee .superpowers/sdd/2026-12-06-kiosk-several-animals/welfare-T<N>.log && \
  git add <files> && git commit -F <msg>
  ```
  Read the suite's last line (`N passed`, none skipped or failed) and the welfare log, not the exit code.
- **Never run `tools/mutate.py` or `tools/mutation_gate.py` locally** (CI sweeps on push; the hand sweep of the new
  modules is asked for before the merge). **Never `git stash`**, never push.
- **Docs in sync:** a task that changes what architecture.md, pitfalls.md or the backlog says updates them in its own
  commit; a deferred item gets its backlog line when deferred; closing one removes its line ("closes XC-NNN").
- **Every task number is a console setting** (the PI, 2026-11-07): the threshold, the grace, the frame bounds, the
  roster and each lane's values are set on the console, never fixed in a task file.
- **Warnings over refusals, except welfare** (the PI, 2026-10-11): an animal with no lane, an unknown face, a staff
  assertion the camera disagrees with, a missing frame: warned with a reason. A reward without exactly one bound
  animal, a dose past the animal's ceiling, an unknown bridge protocol: refused.
- **The polish rule** (the PI, 2026-11-20): no overlapping or cut text in anything shown, mock-ups included; browser
  tests at 1024, 1280 and 1440 px.
- **Nothing imports `wl-touchtrain`**; its interface note is read, cited with its commit and date.
- **The kiosk never calls out** (S13 §4.1): wl.works polls `/health`; nothing here sends an alert.
- Repo dates: `TZ=America/New_York date +%F`. Commit trailer, every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`
  `Claude-Session: https://claude.ai/code/session_01HzkMmvhnrGCZn6jXSGvmtR`

## Review Focus

1. **A face flickering between two animals at the trial boundary.** A trial binds once, to the animal confirmed at the
   boundary; a different confirmation on its first frames ends it `animal_changed`, unpaid, counted for neither; the
   flicker never charges the other lane or opens two trials. Task 10's
   `test_a_face_flickering_between_two_animals_charges_neither_and_counts_each_change_once`.
2. **A lab-day boundary crossed mid-trial.** The trial is filed to the day it started, its dose to the day it was
   charged; each day's totals hold their own and their sum equals the session's. Task 15's
   `test_a_trial_across_midnight_files_its_trial_and_its_dose_each_to_its_own_day`.
3. **A restart during a dose.** A `charged` row with no `attributed` row is credited to its earner once at restart,
   `basis` `credited_to_earner`, never twice and never dropped. Task 12's
   `test_a_restart_between_a_dose_and_its_drinker_credits_the_earner_once`.
4. **A staff assertion left on.** While it holds and the camera confirms another animal, a warning names both on the
   feed and on the console, once per spell; the assertion never survives the session's end or a restart. Task 10's
   `test_a_staff_assertion_left_on_is_warned_when_the_camera_confirms_another_animal`; Task 12's
   `test_a_restart_ends_a_staff_assertion`.
5. **An animal enrolled in the group but never given bounds.** It gets no lane and no trials, staff are warned by name
   **once per session, not once per arrival**, and a dose it drinks is still received into its own folder. Task 8's
   `test_an_enrolled_animal_without_bounds_is_warned_once_and_logged_each_arrival`; Task 11's
   `test_an_animal_with_no_lane_still_receives_what_it_drinks`.

## Calls taken in this plan

1. **A lane is a `taskd.Session` with `SessionSpec.lane` set to its animal** (spec §8 leaves the mechanics open): its
   own bounds, `Welfare(CAGE_SIDE)`, values, scheduler, `Levels`, climb, staged edits and record, so `Session.set`,
   `_ends` and `_manual_reward` act per lane by construction and their bodies change only where a test forces it. It
   shares the kiosk's `codelog.Timed`, `SessionClock`, pump and display, and writes neither `words.jsonl` nor
   `clock.jsonl` itself.
2. **Switching is a generator.** `Session.trials(...)` yields at the top of each pass, before the drain; `Session.run`
   drives it with `Turn.RUN` and behaves byte for byte as today (the existing suite holds it). The kiosk resumes only
   the chosen lane's generator, so the others keep their state untouched (§5.2).
3. **Mid-trial identity** ends a trial through `run.Interrupted(outcome)`, raised by the trial's `each_frame` hook and
   caught in `_Loop.frame` as `run.Fault` is. Both instances are built at the kiosk's open, so ending allocates nothing.
4. **Two outcomes.** `Outcome.ANIMAL_CHANGED = "animal_changed"` (`Family.RIG`) and `Outcome.LEFT = "left"`
   (`Family.NO_ENGAGEMENT`), each strobing `TRIAL_ABORT` and each in `task.REPEATED` (the condition stays owed in that
   lane, as after `FAULT`; my call). `animal_changed` is a row in the bound animal's `trials.jsonl` with
   `trial_in_animal` null, counted nowhere; `left` takes a `trial_in_animal` and counts as left, not as an error.
5. **One envelope for lane commands**: `link.ToLane(animal, command)`, wire kind `"lane"`. A kiosk refuses an
   un-enveloped session command ("name the animal"). `Pause`, `Resume` and `Stop` inside one are the kiosk's (lane
   state), never the lane `Session`'s `_hold`, which would hold every animal.
6. **Files** (§5.7): `<sid>/kiosk/{session.jsonl, words.jsonl, clock.jsonl, faces/}`;
   `<sid>/<animal>/xcon/{config.json, trials.jsonl, trial_starts.jsonl, welfare_notes.jsonl, doses.jsonl, …}`. A dose
   is two rows of `doses.jsonl`: `charged`, written before the pump runs, and `attributed`, once identity answers.
7. **The lab day** is local midnight in `Europe/Brussels` (`kiosk.LAB_ZONE`), wl.works' own rule: the next local
   midnight, not +24 h (its plan 16 spec §4.3, read at wl-works `5d974d84`, 2026-12-06). A trial belongs to the day it
   started, a dose to the day it was charged. Trial numbers do not restart at a boundary (§8).
8. **Settings** (`kiosk.Settings`), each a console setting at the start, each "(engineering default, unmeasured)":
   confirmation threshold 0.90; walk-away grace 2.0 s; unknown-face frames at most 200 and 64 MiB per session;
   heartbeat 0.25 s and its timeout 1.0 s (wl-touchtrain's proposal, §5.4a); and the doses a manual press gives,
   three to start (the PI, 2026-12-06; a console setting at the open since XC-643, the PI's of 2026-12-07).
9. **A staff assertion ends** when its staff member ends it, when enrollment ends (§5.3), when the session ends, and at
   a restart: it is never restored.
10. **Cross-repo asks are dated sections of the existing `docs/pending-*-amendments.md` files.** `RESPONSE_TOUCH` is a
    `TaskEvent` (S2 §5.1), whose numbering ADR-0007 gives to wl-xtasks (`codes.py`, `FRAMEWORK_EVENTS`' docstring),
    so its ask goes to `pending-wl-xtasks-amendments.md`; wl-xpreproc is told. No number is written here.
11. **Faults use the system actor** build E introduced: `System("camera")`, `System("identity")`, `System("pump")`,
    `System("reservoir")`, `System("touch")`, `System("bridge")`; wl-xpreproc is told of the new names.

## Steps, the same in every task

- [ ] **Step 1:** write the task's tests; run them; read `N failed`, not `N errors` (an import error proves nothing).
- [ ] **Step 2:** implement to the Interfaces block.
- [ ] **Step 3:** run the task's tests; all pass.
- [ ] **Step 4:** docs the task names; then the Global Constraints chain, ending in the task's commit message.

---

## Phase A: touching no welfare-listed code

### Task 1: Identity, a new input (`wl_xcon/identity.py`)

**Files:** create `wl_xcon/identity.py`, `tests/test_identity.py`; modify `docs/design/architecture.md` (an interface
row: identity, its forms, the staff source, the group).

**Interfaces (produces):**
- `Reading(seen: str, animal: str | None, confidence: float | None, at: float, source: str, by: Actor | None)`,
  frozen, slots; `seen` one of `"confirmed"`, `"nobody"`, `"unknown"`, `"several"`; `source` `"camera"` or
  `"staff_asserted"`; `at` host `CLOCK_MONOTONIC` seconds.
- `Drank(dose: int, animal: str | None, source: str, by: Actor | None)`: who was seen drinking dose `dose`, or nobody.
- `class Identity(Protocol)`: `latest() -> Reading` (a reference, no allocation), `drank(dose: int) -> Drank | None`
  (`None` until it answers), `frame() -> bytes | None` (the camera frame of the latest reading), `alive() -> bool`.
- `Simulated(script: Sequence[Step], clock: Callable[[], float], drinks: Mapping[int, str | None] = {})`;
  `Step(at: float, seen: str, animal: str | None = None, confidence: float = 1.0)`; an `"unknown"` step carries a
  fixed synthetic frame.
- `Keys(source: pointer.Source, animals: tuple[str, ...])`: the demo form; keys `1`-`9` confirm that animal, `0` nobody,
  `u` unknown, `s` several.
- `Absent()`: every call raises `IdentityAbsent`, saying no identity source is named; never answers "nobody".
- `Hardware(*_, **__)`: raises `NotBuilt` naming its wait: "wl-touchtrain's interface note, identity-sample format
  (its spec §14)".
- `Asserted(inner: Identity)`: `enroll(on: bool, by)`, `assert_(animal: str, by)`, `end(by)`; while an assertion
  holds, `latest()` is the staff reading and `camera() -> Reading` the inner one; `assert_` refused unless enrolling.
- `Group(cage: str, group: str, enrolled: frozenset[str], roster: frozenset[str] = frozenset())`;
  `Group.may_work(animal) -> bool` (enrolled, and in `roster` when it is not empty).
- `confirmed(reading: Reading, threshold: float) -> str | None`: the animal when `seen == "confirmed"` and either
  `confidence >= threshold` or the source is `staff_asserted`; otherwise `None`.

**Tests (`tests/test_identity.py`):** `test_simulated_plays_its_script_by_the_clock` (arrive, leave, swap, unsure,
unknown, several, each at its `at`); `test_absent_refuses_and_never_answers_nobody` (`latest`, `drank`, `frame` each
raise `IdentityAbsent`); `test_hardware_names_what_it_waits_for`; `test_confirmed_needs_the_threshold` (0.89 → `None`,
0.90 → animal at threshold 0.90; `unknown`/`several` → `None`); `test_a_staff_assertion_overrides_the_camera_and_logs_it`
(`latest().source == "staff_asserted"`, `camera()` still the camera's); `test_an_assertion_needs_enrollment`;
`test_ending_enrollment_ends_the_assertion`; `test_the_roster_narrows_the_group` (empty roster: every enrolled animal;
`{"ab01"}`: only it); `test_keys_choose_the_confirmed_animal`; `test_latest_allocates_nothing` (`tracemalloc`, 10,000
reads, no growth).

**Commit:** `Add identity, the kiosk's input of who is at the screen`.

### Task 2: Touch as a World, and each word's monotonic instant

**Files:** create `wl_xcon/touch.py`, `tests/test_touch.py`; modify `wl_xcon/codelog.py` (a `mono` field per word),
`wl_xcon/codes.py` (`"RESPONSE_TOUCH"` joins `FRAMEWORK_EVENTS`, named, never numbered), `tests/test_codelog.py`,
`tests/test_allocation_codes.py`,
`docs/pending-wl-xtasks-amendments.md` (the ask), `docs/pending-wl-preproc-amendments.md` (told: `RESPONSE_TOUCH`
and `words.jsonl`'s `mono`), `docs/design/architecture.md`, `docs/backlog.md` (a line for the allocation, waiting on
wl-xtasks).

**Interfaces (produces):**
- `Touch(x_px: int, y_px: int, down: bool, at: float)`; `at` is the kernel's stamp, `CLOCK_MONOTONIC` seconds.
- `class Panel(Protocol)`: `latest() -> Touch | None`, `alive() -> bool`. Forms: `Simulated(script, clock)`,
  `Absent()` (refuses), `Evdev(path: Path, *, ioctl=fcntl.ioctl, opener=os.open)`.
- `EVIOCSCLOCKID`, `CLOCK_MONOTONIC = 1`: `Evdev` opens the device and calls `ioctl(fd, EVIOCSCLOCKID, 1)` before
  its first read; the constant is computed as `_IOW('E', 0xa0, int)` and cited to `include/uapi/linux/input.h` with
  an as-of date (UNVERIFIED until the builder reads it). `parse(buffer: bytes, out: list) -> int` decodes
  `input_event` records (the struct size read from the header, cited) into touches; a reader thread fills a
  preallocated slot.
- `World(panel: Panel, contains: Callable[[str, int, int], bool], inner: run.World)`: a `run.World` whose
  `happened(Touched(window), …)` is "the panel is down inside `window`"; every other guard is `inner`'s. `contains`
  is the drawer's own forward calculation of the window at its place, never a mean ppd. `strobe: Callable[[], None]`
  is called once each time a `Touched` guard answers true (the touch a guard decided on, §5.4); a kiosk passes the
  card's emit of `RESPONSE_TOUCH`.
- `codelog.Timed(inner, *, clock, capacity, mono=hostclock-or-time.clock_gettime(CLOCK_MONOTONIC))`: each row of
  `words.jsonl` gains `"mono"`, read beside the anchored stamp in the same emit, allocation-free.
- `service.KIOSK_CODES = ("RESPONSE_TOUCH",)`: what a kiosk's allocation must give; checked at a kiosk's open
  (Task 7), refused naming the ask while absent.

**Tests:** `test_touch.py`: `test_simulated_touch_answers_touched_inside_its_window_only`;
`test_a_decided_touch_strobes_once` (a recorded card sees one word per decided touch, none while the finger rests);
`test_the_pointer_and_the_panel_agree_on_a_shared_table_of_points` (the demo pointer and `touch.World` give the same
answer for 20 points around a window's edge); `test_evdev_sets_the_monotonic_clock_before_reading` (a fake `ioctl`
sees `EVIOCSCLOCKID`, 1 first); `test_parse_reads_a_recorded_byte_stream` (a fixture of `input_event` bytes: down,
move, up, with their kernel stamps kept as `at`); `test_absent_refuses`; `test_happened_allocates_nothing`.
`test_codelog.py`: `test_each_word_has_its_monotonic_instant_beside_its_stamp` (`mono` non-decreasing, written once per
word); `test_emit_still_allocates_nothing`. `test_allocation_codes.py`: `test_response_touch_is_named_and_not_numbered_here`.

**Commit:** `Add touch as a world, and log each word's monotonic instant`.

### Task 3: Standing assignments (`wl_xcon/assignment.py`)

**Files:** create `wl_xcon/assignment.py`, `tests/test_assignment.py`; modify `docs/design/architecture.md`.

**Interfaces (produces):**
- `Assignment(animal: str, task: str, plan: str | None, start_block: str | None, values: dict,
  acknowledged: tuple[str, ...], approved_by: Actor | None, approved_at: str | None, version: int)`;
  `Assignment.approved -> bool`.
- `Change(at: str, by: Actor, version: int, what: dict)`: one row of the history; `what` holds each changed field's
  `was` and `now`.
- `path(subjects: Path, animal: str) -> Path` = `subjects/<animal>/kiosk.json`, beside `bounds.py`;
  file shape `{"schema": 1, "animal", "current": {...}, "history": [...]}`, written to a temporary file and renamed.
- `load(subjects, animal) -> Assignment | None`; `history(subjects, animal) -> list[Change]`.
- `propose(subjects, animal, fields: dict, by: Actor) -> Assignment`: a new, unapproved version, one history row.
- `approve(subjects, animal, acknowledged: Collection[str], by: Actor) -> Assignment`: records the pre-flight keys a
  person acknowledged, by name, with the time; one history row.
- `carried(root: Path, animal: str, assignment: Assignment, task: Task) -> taskd._WentOn | None`: the animal's last
  kiosk record (`<sid>/<animal>/xcon/` beside a `<sid>/kiosk/`) whose `config.json` holds this `version`, read with
  `taskd.went_on`; `None` when the version changed since (§5.1).

**Tests:** `test_an_assignment_round_trips_and_its_history_grows_one_row_per_change`; `test_only_a_person_changes_it`
(an `Actor` of kind `system` refused); `test_a_proposal_is_not_approved_until_a_person_approves_it`;
`test_approval_records_the_acknowledged_items_who_and_when`; `test_a_torn_file_is_refused_with_its_path` (never read
as no assignment); `test_carried_goes_on_where_the_last_kiosk_session_left_it` (stage, staircase level, pool position
from a fixture record); `test_carried_starts_afresh_after_the_assignment_changed`; `test_carried_ignores_rig_records`.

**Commit:** `Add standing kiosk assignments with their history`.

### Task 4: A `Session` that can be a lane

**Files:** modify `wl_xcon/taskd.py` (`SessionSpec.lane`, `SessionSpec.assignment`, `Session.__post_init__`'s shared
apparatus, `Session.directory`, `Session.trials`, `Session.run` driving it, the trial index hook),
`wl_xcon/run.py` (`Interrupted`), `wl_xcon/task.py` and `wl_xcon/codes.py` (Call 4's outcomes), `tests/test_taskd_lane.py`,
`tests/test_run.py`, `tests/test_task_checks.py`.

**No welfare-listed function changes here**: the welfare log reads "nothing to read". If `_ends`, `_hold`, `set`,
`_manual_reward`, `_schedule` or `_command` would have to change, stop and record it for Task 6.

**Interfaces (produces):**
- `SessionSpec.lane: str | None = None` (the animal), `SessionSpec.assignment: dict | None = None` (written into
  `config.json` as it stood). With `lane` set: `directory` is `root/<session_id>/<lane>/xcon`; `Session(…, words=Timed,
  anchored=SessionClock, next_index=Callable[[], int])` uses the kiosk's, writes no `words.jsonl` or `clock.jsonl`, and
  takes each trial's number from `next_index`.
- `class Turn(Enum)`: `RUN`. `Session.trials(run, *, preflight_rows=None, by=None, accepted=()) ->
  Generator[int, Turn, Census]`: yields the next pass's trial index at the top of each pass, before the drain; returns
  the run's `Census` when `_ends` or a stop ends it. `Session.run` is `trials` driven with `Turn.RUN`.
- `Session.each_frame_also: Callable[[int], None] | None`: called inside the trial's existing `each_frame` hook.
- `run.Interrupted(Exception)` with `.outcome: Outcome`; `_Loop.frame` ends the trial as `exc.outcome` on the frame
  it is raised, no guard judged, as for `Fault`.
- `Outcome.ANIMAL_CHANGED`, `Outcome.LEFT` (Call 4).

**Tests (`tests/test_taskd_lane.py`, `tests/test_run.py`):** `test_run_behaves_as_before` (the existing suite, unchanged,
and a seeded simulated session's `trials.jsonl`, wall-clock fields aside, equal to a fixture written at `7b70ab8e`); `test_a_lane_writes_under_its_animal`
(`<sid>/ab01/xcon/config.json` has `subject` `ab01` and the assignment); `test_a_lane_writes_no_words_or_clock_file`;
`test_two_lanes_share_one_card_and_one_clock`; `test_a_parked_generator_keeps_its_values_scheduler_and_staged_edits`
(two lanes alternated 50 times: each lane's staircase equals that of the same lane run alone);
`test_edits_staged_while_parked_apply_before_the_lanes_next_trial`; `test_trial_numbers_come_from_the_hook`;
`test_interrupted_ends_the_trial_unpaid_on_its_frame`; `test_animal_changed_and_left_strobe_trial_abort_and_stay_owed`;
`test_the_new_outcomes_have_their_families`.

**Commit:** `Let a session run as one animal's lane, a trial at a time`.

### Task 5: The simulated cage, and the kiosk's unbuilt wiring refusing

**Files:** create `tests/_cage.py`, `tests/fixtures/touch_task.py` (an engine fixture: a target, `Touched`, a reward),
`tests/test_cage.py`; modify `wl_xcon/cli.py` and `wl_xcon/service.py` (`wlx taskd --kiosk` and `wlx demo --kiosk`
exist and refuse, naming "the kiosk session, plan Task 7, after the PI's welfare approval (Task 6)").

**Interfaces (produces):**
- `Animal(id: str, accuracy: float = 0.85, rt_s: float = 0.6, bounds: bool = True, assignment: bool = True)`.
- `Cage(root: Path, animals: Sequence[Animal], script: Sequence[identity.Step], drinks: Mapping[int, str | None] = {},
  seed: int = 0)`: writes each animal's `subjects/<id>/bounds.py` and `kiosk.json` (approved) as asked; gives
  `identity: identity.Simulated`, `panel: touch.Simulated` (touching for whichever animal is confirmed, at its
  accuracy), `pump: welfare.Simulated`, `card: dio.Simulated`, `box: syncbox.Simulated`, `clock`.
- Script helpers returning steps: `arrive(at, animal)`, `leave(at)`, `swap(at, animal)`, `unsure(at, seconds)`,
  `unknown(at)`, `several(at)`.

**Tests:** `test_the_cage_writes_bounds_and_assignments_as_asked`; `test_the_panel_touches_for_the_confirmed_animal_at_its_accuracy`;
`test_a_script_is_deterministic_by_seed`; `test_wlx_taskd_kiosk_refuses_naming_what_it_waits_for`;
`test_wlx_demo_kiosk_refuses_naming_what_it_waits_for`.

**Commit:** `Add the simulated cage; the kiosk's entry points refuse until it is built`.

### Task 6: STOP: the PI's welfare review

**No builder.** The controller asks the PI in the UI, in plain terms, one numbered item each (his wish for numbered
items, not files), and records his answer by name and date in the design's status line and here:

1. **A kiosk session, one number** (`Service._open`, `_end`): the box gives one number at the open and is told at the
   end; "one open session" and "none while stranded" hold for the kiosk as a whole.
2. **The pre-flight on the standing assignment** (`Service._start`, `preflight.gate`): acknowledged by name when the
   assignment is approved; a lane starts from it with nobody present, for the kiosk only.
3. **Open without close** (`_unended`, `_close_stranded`, `stranded.py`): a kiosk session with no close row is found
   at restart and resumed, same number, never closed for want of a return.
4. **Edits to one animal** (`link._setting`, `Session.set`): addressed to a lane, checked against that animal's bounds
   only; a lane `Session` checks its own bounds, so these bodies are expected not to change (Call 1).
5. **Each animal's own stops** (`Session._ends`): by clock, trial count or fluid, per lane, with per-lane pause and
   stop; no duration bound (`CAGE_SIDE`).
6. **A manual reward names its animal** (`Session._manual_reward`).
7. **The wire's refusal of `cage_side`, lifted for a kiosk open only** (`link._command_from`; note: this function is
   not on the manifest today, so it is reviewed here and the list stays unchanged unless he says otherwise).
8. **Dose attribution and daily figures in `welfare.py`**: `earned_by` / `received_by` / `basis`, figures reset at the
   lab day (Call 7), counted once.
9. **The bridge's dose path**: the kiosk's `Pump` form, `dose(k)` only after `Welfare.deliver` (built in Task 21,
   after wl-touchtrain's note; the design names it welfare-listed: **ask whether it joins the manifest**).
10. **Staff-asserted identity gates trials and credits doses** (D17), recorded `staff_asserted` with who asserted it.
11. **Whether the kiosk's own binding joins the list**: `kiosk.bind` (no reward without exactly one bound animal) and
    `kiosk.Kiosk.charge` (a dose only to the bound lane's `Welfare`). Asked, not assumed (the list stays as planned
    unless he adds to it).

**Done when** his approval is recorded by name. No task after this one starts before.

**Answered by the PI in the UI, 2026-12-06** (the design's §5.9 has each change): items 1-5, 7, 8 and 10 approved as written; **6 changed** (a manual reward is charged to the animal seen at the spout, or recorded unattributed if none); **9 and 11 join the welfare list**; **12: a kiosk reward is a whole number of doses**, mL shown from the calibration record. Tasks 8, 11, 12 and 21 carry these.

---

## Phase B: welfare-listed (after Task 6)

### Task 7: The kiosk session in `Service` (items 1, 7)

**Files:** create `wl_xcon/kiosk.py`, `tests/test_kiosk_open.py`; modify `wl_xcon/service.py` (`_open`, `_end`, the
`--kiosk` refusal of Task 5 replaced), `wl_xcon/link.py` (`OpenSession.kiosk`, the `"open"` decode, `ToLane`, the
kiosk commands, `SCHEMA` the next number free at merge), `wl_xcon/cli.py`, `tests/welfare_manifest.json` (hashes of
the approved items this task changes, `approved` naming the PI's approval), `docs/design/architecture.md`.

**Interfaces (produces):**
- `link.KioskOpen(cage: str, group: str, enrolled: tuple[str, ...], roster: tuple[str, ...], threshold: float,
  grace_s: float, frames: int, frame_bytes: int)`; `OpenSession.kiosk: KioskOpen | None`. The `"open"` decode accepts
  `deployment: "cage_side"` **only** with a `kiosk` block, and refuses a `kiosk` block with a rig deployment.
- `link.ToLane(animal: str, command: Command)`, kind `"lane"`; `link.Enroll(on: bool, by)`, `link.AssertAnimal(animal,
  by)`, `link.EndAssertion(by)`, `link.EditAssignment(animal, fields, by)`, `link.ApproveAssignment(animal,
  acknowledged, by)`.
- `kiosk.Settings(threshold=0.90, grace_s=2.0, frames=200, frame_bytes=64 * 2**20, heartbeat_s=0.25,
  heartbeat_timeout_s=1.0)`; `kiosk.LAB_ZONE = ZoneInfo("Europe/Brussels")`; `kiosk.lab_day(wall: float) -> str`.
- `kiosk.SessionLog(directory: Path)`: `row(kind: str, at: float, **fields) -> None`, appending to
  `<sid>/kiosk/session.jsonl`; kinds used across tasks: `opened`, `closed`, `seen`, `unknown_face`, `swap`,
  `lane_opened`, `lane_refused`, `lane_paused`, `lane_resumed`, `lane_stopped`, `assignment_edit`, `fault`,
  `fault_cleared`, `restarted`, `lab_day`, `assertion`, `scale`.
- `kiosk.Kiosk(session_id, root, subjects, group: identity.Group, settings, identity: identity.Identity,
  panel: touch.Panel, card, pump, display, box)`: `.log: SessionLog`, `.lanes: dict[str, Lane]`, `.next_index() ->
  int` (one counter for the session), `.step() -> None` (one boundary and at most one trial), `.end(by) -> None`.
- `Service.kiosk: kiosk.Kiosk | None`; a kiosk open takes its number from the box exactly as `_open` does today, makes
  `<sid>/kiosk/`, writes `opened`, and refuses without `KIOSK_CODES` in the allocation, naming the ask.

**Tests:** `test_a_kiosk_open_takes_one_number_and_makes_its_kiosk_folder`; `test_cage_side_is_refused_without_a_kiosk_block`;
`test_a_kiosk_block_with_a_rig_deployment_is_refused`; `test_a_kiosk_open_is_refused_while_a_session_is_open_or_stranded`;
`test_a_kiosk_open_without_response_touch_is_refused_naming_the_ask`; `test_ending_the_kiosk_writes_closed_and_tells_the_box`;
`test_a_rig_open_is_unchanged` (the existing `_open` tests pass as they stand).

**Commit:** `Open and end one kiosk session with one number (the PI's welfare approval of <date>)`.

### Task 8: Lanes open from bounds and an approved assignment (item 2)

**Files:** modify `wl_xcon/kiosk.py`, `wl_xcon/service.py` (`_start` refuses a console start in a kiosk session: a
lane starts only from its approved assignment), `wl_xcon/preflight.py` (`gate`, only if its tests force it),
`tests/test_kiosk_lanes.py`, manifest.

**Interfaces (produces):**
- `kiosk.Lane(animal: str, session: taskd.Session, trials: Generator, state: str, count: int, last_index: int | None,
  last_seen: float | None, break_began: float | None)`; `state` one of `"running"`, `"paused"`, `"stopped"`.
- `Kiosk.open_lane(animal: str, at: float) -> Lane | None`: loads `subjects/<animal>/bounds.py` with
  `bounds.subject == animal` as `_build` checks; `Welfare(deployment=CAGE_SIDE)` (its refusal of an `out_of_cage`
  ceiling stands); the approved assignment; `preflight.gate(preflight, assignment.acknowledged)`; `carried(...)` for
  where it goes on. `None` with a `lane_refused` row and one warning by name otherwise.

**Tests:** `test_a_lane_opens_the_first_time_its_animal_is_confirmed`; `test_a_lane_starts_where_its_last_kiosk_session_left_it`;
`test_a_bounds_file_for_another_animal_is_refused`; `test_an_out_of_cage_ceiling_is_refused_cage_side`;
`test_no_assignment_or_an_unapproved_one_gets_no_lane_and_a_warning`;
`test_a_preflight_item_the_assignment_did_not_acknowledge_refuses_the_lane`;
`test_a_console_start_is_refused_in_a_kiosk_naming_the_assignment`;
`test_an_enrolled_animal_without_bounds_is_warned_once_and_logged_each_arrival` (Review Focus 5: one warning, a `seen`
row per arrival).

**Commit:** `Open a lane per animal from its bounds and its approved assignment (the PI's welfare approval of <date>)`.

### Task 9: Each animal's controls (items 4, 5, 6)

**Files:** modify `wl_xcon/kiosk.py` (routing `ToLane`), `wl_xcon/link.py` (`_command_from`'s `"lane"` kind),
`wl_xcon/taskd.py` (`_ends`, `_manual_reward`, `set` only where a test forces it), `tests/test_kiosk_controls.py`,
manifest.

**Interfaces (produces):** `Kiosk.route(command: link.ToLane) -> None`: `Pause`/`Resume`/`Stop` set the lane's
`state` (rows `lane_paused`, `lane_resumed`, `lane_stopped`); `EditAssignment` proposes a new version and stages it for
that lane's next trial; every other command goes to that lane's inbox for its `Session._command`.

**Tests:** `test_an_edit_to_one_animal_is_checked_against_its_bounds_only` (a volume within B's ceiling and over A's,
sent to A: refused; to B: applied; neither touches the other's values); `test_an_edit_applies_from_that_animals_next_trial`;
`test_an_unaddressed_value_command_is_refused_in_a_kiosk`; `test_a_paused_lane_gets_no_trials_and_its_arrivals_are_logged`;
`test_a_stopped_lane_stays_stopped_for_the_session`; `test_one_lanes_trial_count_stop_leaves_the_others_running`;
`test_no_duration_bound_cage_side`; `test_a_manual_reward_names_its_animal_and_charges_its_welfare`;
`test_a_manual_reward_without_an_animal_is_refused`.

**Commit:** `Give each animal its own edits, pause, stop and manual reward (the PI's welfare approval of <date>)`.

### Task 10: Binding a trial, and who is at the kiosk during it (item 10)

**Files:** modify `wl_xcon/kiosk.py`, `tests/test_kiosk_binding.py`, manifest.

**Interfaces (produces):**
- `Binding(animal: str, source: str, by: Actor | None)`. `bind(reading, kiosk) -> Binding | None`: exactly one
  confirmed animal (`identity.confirmed`), `group.may_work`, a lane in `state == "running"`; otherwise `None` and no
  trial.
- `Watch(binding, identity, panel, settings, ended: dict[Outcome, run.Interrupted])`: the lane's `each_frame_also`;
  raises `ANIMAL_CHANGED` when another animal is confirmed, `LEFT` after `grace_s` with `nobody`; ignores unsure; a
  touch during the grace keeps the trial (§5.3, the design's call).
- `Kiosk.charge(binding, ref) -> float`: the only path to a dose, through the bound lane's `Welfare.deliver`.
- Every trial row carries `identity_source` and, for `staff_asserted`, `asserted_by`.

**Tests:** `test_no_trial_without_exactly_one_confirmed_animal` (nobody, unknown, several, below threshold: no trial,
no reward, the card silent); `test_a_different_animal_mid_trial_ends_it_animal_changed_unpaid_counted_for_neither`;
`test_unsure_mid_trial_is_ignored`; `test_walking_away_ends_the_trial_left_after_the_grace`;
`test_a_touch_during_the_grace_counts_toward_the_trial`; `test_an_unknown_face_between_trials_logs_a_frame_and_starts_nothing`;
`test_unknown_face_frames_stop_at_their_bounds` (200 frames or 64 MiB, then rows without frames, one warning);
`test_the_roster_refuses_an_animal_outside_it`; `test_a_reward_is_charged_only_to_the_bound_lane`;
`test_a_staff_assertion_gates_a_trial_and_is_recorded_as_staff_asserted` (the camera's readings meanwhile are `seen`
rows, overriding nothing);
`test_a_face_flickering_between_two_animals_charges_neither_and_counts_each_change_once` (Review Focus 1);
`test_a_staff_assertion_left_on_is_warned_when_the_camera_confirms_another_animal` (Review Focus 4);
`test_a_lane_switch_happens_only_at_a_boundary`; `test_the_watch_allocates_nothing_per_frame`.

**Commit:** `Bind each trial to one confirmed animal; end it on a swap or a walk-away (the PI's welfare approval of <date>)`.

### Task 11: Dose attribution (items 8, 10)

**Files:** modify `wl_xcon/welfare.py`, `wl_xcon/kiosk.py`, `tests/test_kiosk_doses.py`, `tests/test_welfare.py`,
manifest.

**Interfaces (produces):**
- `welfare.Attribution(dose: int, earned_by: str, received_by: str, basis: str, identity_source: str,
  asserted_by: Actor | None)`; `basis` `"seen_drinking"` or `"credited_to_earner"`.
- `welfare.attribute(dose: int, earner: tuple[str, str, Actor | None], drinker: tuple[str, str, Actor | None] | None)
  -> Attribution`, each tuple `(animal, source, asserted_by)` (no `identity` import into `welfare`): the animal seen
  drinking (camera or staff-asserted) receives it; nobody seen: the earner, `credited_to_earner`, with the binding's
  source.
- `welfare.Ledger()`: `charged(dose, animal, ml, wall)`, `attributed(a: Attribution)`, `day(animal, lab_day) ->
  DayFigures`; `DayFigures(received_seen_ml, received_credited_ml, earned_ml, floor_ml)`. Received counts from the
  received side only, earned from the earned side only.
- `Welfare.shortfall()` answers `None` for every kiosk lane (XC-438), unchanged in body if the test passes as is.

**Tests:** `test_a_dose_drunk_by_its_earner_is_seen_drinking`; `test_a_dose_nobody_was_seen_drinking_is_credited_to_the_earner`;
`test_a_dose_drunk_by_another_animal_is_in_both_records_and_counted_once` (A earns, B drinks: A's figures earned +ml,
received 0; B's received +ml, earned 0; the session's received total equals the pump's commanded total);
`test_a_staff_asserted_drinker_receives_the_dose_marked_staff_asserted`;
`test_an_animal_with_no_lane_still_receives_what_it_drinks` (Review Focus 5); `test_a_dose_past_the_animals_ceiling_is_refused`;
`test_each_dose_is_held_to_the_bound_animals_own_ceiling`; `test_shortfall_is_none_cage_side`.

**Commit:** `Attribute each dose to who earned it and who drank it (the PI's welfare approval of <date>)`.

### Task 12: Restart and resume (item 3)

**Files:** modify `wl_xcon/stranded.py`, `wl_xcon/service.py` (`_unended`, `_close_stranded`, startup), `wl_xcon/kiosk.py`,
`wl_xcon/resume.py`, `tests/test_kiosk_restart.py`, `tests/test_stranded.py`, manifest.

**Interfaces (produces):** `stranded.open_kiosks(root: Path) -> list[str]`: kiosk sessions with an `opened` row and no
`closed` row (`stranded.find` still ignores them, having no departure row). `Kiosk.resume(session_id, …) -> Kiosk`:
asks the box through the existing resume rule, rebuilds each lane from its own record as `_WentOn` rebuilds a run,
the counter above every number in any lane's `trial_starts.jsonl`, writes `restarted` and owes each lane a gap.

**Tests:** `test_a_kiosk_open_without_close_is_found_at_restart_and_resumed_with_its_number`;
`test_each_lane_resumes_where_its_record_left_it`; `test_no_trial_number_is_issued_twice_across_a_restart`;
`test_a_restart_writes_restarted_and_owes_every_lane_a_gap`; `test_a_restart_warns_on_the_feed`; `test_an_end_of_an_open_kiosk_closes_it_without_a_return`;
`test_a_rig_stranded_session_is_unchanged`; `test_a_restart_between_a_dose_and_its_drinker_credits_the_earner_once`
(Review Focus 3); `test_a_restart_ends_a_staff_assertion` (Review Focus 4).

**Commit:** `Resume a kiosk session after a restart (the PI's welfare approval of <date>)`.

### Task 13: The demo-mode kiosk

**Files:** modify `wl_xcon/demo.py`, `wl_xcon/cli.py` (`wlx demo --kiosk <animals…>`), `wl_xcon/pointer.py` (the mouse
as the panel), `tests/test_kiosk_demo.py`, `docs/design/architecture.md`.

**Interfaces:** consumes Tasks 1, 2, 7-11. `wlx demo --kiosk ab01 cd02 --task tests/fixtures/touch_task.py` opens a demo
kiosk: `identity.Keys`, the mouse as `touch.Panel`, `welfare.Simulated`, no box; each animal a demo subject.

**Tests:** `test_a_demo_kiosk_runs_two_animals_by_key`; `test_the_mouse_touches_as_the_panel_does`;
`test_a_key_swap_mid_trial_ends_it_animal_changed`; `test_a_demo_kiosk_never_asks_a_box_or_writes_a_real_folder`.

**Commit:** `Run a demo kiosk: the mouse as touch, keys choose the animal`.

---

## Phase C: the record and water

### Task 14: Per-animal folders, the session log, gap rows

**Files:** modify `wl_xcon/kiosk.py`, `wl_xcon/record.py` (`trial(…, trial_in_animal: int | None,
identity_source: str, asserted_by: dict | None)`, `gap(…)`), `tests/test_kiosk_record.py`, `tests/test_record.py`.

**Interfaces (produces):** `Gap(began: float, ended: float, others: dict[str, int], idle_s: float, faults: list,
pauses: list, restarts: int, lab_days: list[str])`; `SessionRecord.gap(gap: Gap) -> None` writes a `{"kind": "gap", …}`
row into `trials.jsonl` before the lane's next trial after any break.

**Tests:** `test_the_kiosk_folder_holds_the_shared_files_and_each_animal_its_own`;
`test_a_gap_row_reads_b_5_trials_in_as_record` (the PI's case: A, then B five trials, then A: A's gap `others ==
{"b": 5}`); `test_a_gap_counts_idle_time_with_nobody_confirmed`; `test_a_gap_names_faults_pauses_restarts_and_lab_days`;
`test_trial_numbers_are_unique_across_the_session_and_trial_in_animal_counts_each`;
`test_animal_changed_takes_a_number_and_no_trial_in_animal`; `test_every_lanes_files_are_complete_to_the_last_row_after_a_kill`
(a process killed mid-session, the files read back whole, P38's torn line handled).

**Commit:** `Write each animal's kiosk record with gap rows between its trials`.

### Task 15: Dose rows, lab-day totals and boundaries

**Files:** modify `wl_xcon/kiosk.py`, `wl_xcon/record.py` (`doses.jsonl`), `tests/test_kiosk_water.py`.

**Interfaces (produces):** `SessionRecord.dose(kind: str, row: dict)` (`charged`, `attributed`); `Kiosk.day_figures(animal,
lab_day) -> welfare.DayFigures`; a `lab_day` row in `session.jsonl` at the first boundary past local midnight;
reservoir reconciliation (`Welfare.report`'s rule) for the session as a whole per lab day.

**Tests:** `test_a_dose_is_charged_before_the_pump_and_attributed_after`; `test_an_earners_record_shows_a_dose_drunk_by_another_and_the_drinkers_shows_it_received`;
`test_totals_never_count_a_dose_twice` (a scripted day of 300 doses, 40 shared: received sum == commanded sum, earned
sum == commanded sum); `test_each_animals_figures_reset_at_the_lab_day`; `test_the_lab_day_follows_brussels_midnight_across_dst`
(2027-03-28 is 23 h, 2027-10-31 25 h); `test_a_trial_across_midnight_files_its_trial_and_its_dose_each_to_its_own_day`
(Review Focus 2); `test_the_reservoir_is_reconciled_per_session_per_lab_day`.

**Commit:** `File each animal's water per lab day, each dose counted once`.

### Task 16: Faults pause the kiosk and it resumes by itself

**Files:** modify `wl_xcon/kiosk.py`, `tests/test_kiosk_faults.py`, `docs/pitfalls.md` (if one is found).

**Interfaces (produces):** `Kiosk.paused_for: str | None`; faults: the camera stopping or `Identity` absent, a pump
fault, the reservoir reading empty, the panel stopping (and, from Task 21, the bridge); each a `fault` row with its
`System` actor (Call 11) and a `fault_cleared` row.

**Tests:** `test_each_fault_pauses_new_trials_and_says_why` (five faults, each); `test_a_running_trial_ends_fault_unpaid`;
`test_the_kiosk_resumes_by_itself_when_the_fault_clears`; `test_a_fault_shows_the_between_trials_look`;
`test_a_fault_during_a_lanes_pause_leaves_the_lane_paused_after`.

**Commit:** `Pause the kiosk on a fault and resume when it clears`.

---

## Phase D: the console and wl.works

### Task 17: STOP: the kiosk page's look

**No builder for the page yet.** Static mock-ups of §5.8's four areas (at the kiosk now; animals; unknown faces and
swaps; assignments with approval, pre-flight and history), lab colors from `~/GitHub/wl-style`, rendered at 1024,
1280 and 1440 px with no overlapping or cut text, shown to the PI in the browser; his answers taken in chat. Files:
`.superpowers/sdd/2026-12-06-kiosk-several-animals/mockups/`. **Done when** he approves a look by name.

### Task 18: The kiosk console page

**Files:** modify `wl_xcon/web.py`, `wl_xcon/serve.py`, `wl_xcon/link.py` (a `KioskFrame` with `LaneRow`s, `AtKiosk`,
`Faces`), `tests/test_web.py`, `tests/test_kiosk_page.py` (browser).

**Interfaces:** consumes Tasks 7-16. `LaneRow(animal, nickname, received_seen_ml, received_credited_ml, earned_ml,
floor_ml, trials, percent_correct, task, stage, state, last_seen)`; `AtKiosk(animal, confidence, source, asserted_by,
image_at)`; the camera image at a low rate from `Identity.frame()` outside the trial loop. The kiosk's open sets
each setting its block carries (`link.KioskOpen`: threshold, grace, frames, frame bytes, and since XC-643 the manual
press's doses, `manual_doses`, a whole number from 1, three to start; and since Task 13b the finger's width on the
panel, `finger_mm`, in mm above 0), each a box in the console's settings-box pattern. **`finger_mm`'s box** has help
text saying its 15 mm start (`touch.FINGER_MM`) is a placeholder no one measured, that the lab should measure its
animals' fingertip contact width on the panel and set it, and that it feeds only the `dot-under-finger` warning (the
PI, 2026-12-07; decisions.md TSK-84). **Each lane's run warnings are in the page's warnings list** (the Task 13b
review, I2): every warning a lane's run accepted at its start (its `warnings.jsonl`, `preflight.WARNINGS`' row),
named by animal, `dot-under-finger` among them, in plain words as the one-animal console's warnings list says its own.

**Tests:** `test_the_page_shows_who_is_at_the_kiosk_with_confidence_and_image`; `test_one_row_per_animal_with_its_water_trials_task_and_state`;
`test_unknown_faces_and_swaps_are_counted_and_listed_with_frames`; `test_an_assignment_is_edited_approved_and_its_history_shown`;
`test_pause_and_stop_act_on_one_animal`; `test_the_roster_is_set_at_the_start_empty_by_default`;
`test_each_lanes_run_warnings_are_in_the_warnings_list_dot_under_finger_among_them`;
`test_the_finger_width_box_says_its_start_is_an_unmeasured_placeholder`;
`test_no_text_overlaps_or_is_cut_at_1024_1280_1440`.

**Commit:** `Add the kiosk's console page`.

### Task 19: `/health`, the restart and the listing

**Files:** modify `wl_xcon/health.py`, `wl_xcon/serve.py`, `tests/test_health.py`.

**Interfaces (produces):** `/health` for a kiosk: `session`, `kind: "kiosk"`, `cage`, `group`, and `subjects`, one entry
per (animal, lab day) with its figures and `basis` totals; `down` with the reason while paused (XC-436 for the
kiosk); `restarted_at` held until a person acknowledges it on the console; the listing: one entry per (kiosk session,
animal, lab day), each water entry carrying `basis`.

**Tests:** `test_health_lists_each_animal_per_lab_day`; `test_health_is_down_with_the_reason_while_paused`;
`test_a_restart_is_reported_until_acknowledged`; `test_the_listing_has_one_entry_per_session_animal_and_day`;
`test_received_water_carries_its_basis`; `test_a_rig_health_reading_is_unchanged`.

**Commit:** `Publish the kiosk's animals, faults and restarts on /health`.

### Task 20: The protocol appendix and the cross-repo asks

**Files:** create `docs/ops/lab-host-protocol-kiosk.md` (XC-434: the kiosk's `state` and verdict, `subjects`, the
listing, how a restart is held to be polled, the residual that an unreachable kiosk looks idle); modify
`docs/pending-wl-works-amendments.md` (`basis` on water; the `subjects` listing per lab day; the PI's
`credited_to_earner` decision, told; one ELN session per (kiosk session, animal, lab day); later the assignments and
the roster), `docs/pending-wl-preproc-amendments.md` (the kiosk folder: `kiosk/`, per-animal `xcon/`, no acquisition
systems, S13 §5 candidate 3; `gap` rows; `doses.jsonl`; `trial_in_animal` and `lab_day` on each lane line; `session.jsonl`'s `lab_day` rows; `animal_changed`, `left`; the new `System`
names), `docs/pending-wl-sync-amendments.md` (told: a kiosk session uses the session routes unchanged; the reduced
module serves the same routes), a new `docs/pending-wl-touchtrain-amendments.md` (what wl-xcon consumes: the
identity stream with per-dose drinking, the panel, the frame-time line, the dose and witness lines, the note's
version), `docs/backlog.md` (XC-434 closed; XC-436 narrowed or closed; XC-395 answered by the listing; one line per ask
sent), `docs/design/architecture.md`, `docs/CHECKPOINT.md`.

**Tests:** `tests/test_backlog.py` and `tests/test_references.py` pass; the full suite.

**Commit:** `Write the kiosk's protocol appendix and its asks of wl.works and wl-xpreproc (closes XC-434)`.

---

## Waiting on wl-touchtrain

### Task 21: The bridge, `dio`'s first hardware form (item 9; §5.4a)

**Built 2026-12-12** against the note's revision 4 at wl-touchtrain's `7c3e530` (sha256 `51b70a00…735f`); **the PI's
welfare approval of its code is pending, and the branch is not to merge before it**. What it became, where it differs
from the text below, is in the design's §5.4a.

- [x] **Step 0: the interface note exists** in `/Users/jakewesterberg/GitHub/wl-touchtrain/docs/` (its spec §14: the
  bridge protocol, kiosk GPIO map, identity-sample format, scale stream, clock-map method), versioned, and the PI has
  approved wl-touchtrain's spec. Record its path, commit and date in the ledger. **If not, stop here.**

**Files:** create `wl_xcon/bridge.py`, `tests/test_bridge.py`; modify `wl_xcon/service.py` (the heartbeat and
session state from outside the trial loop), `wl_xcon/kiosk.py` (a failed write is a fault), `tests/welfare_manifest.json`
(as the PI ruled on item 9), `docs/design/architecture.md`.

**Interfaces (produces):** `bridge.Port(path, *, versions: frozenset[int])`, refusing a protocol version it does not
know; `bridge.Card(port)` (`dio.Card`: the 16 bits and the strobe, each word's monotonic send instant logged by
`codelog.Timed`); `bridge.Pump(port)` (`welfare.Pump`: `dose(k)` sent only from `Welfare.deliver`'s call); `Port.heartbeat()`
every `heartbeat_s`, `Port.session(open: bool)`; `Port.scale() -> Iterator[Sample]` logged as `scale` rows.

**Tests:** against a fake serial device built from the note: `test_an_unknown_protocol_version_is_refused`;
`test_a_dose_is_sent_only_after_welfare_deliver_charges_it`; `test_a_failed_or_unacknowledged_write_pauses_the_kiosk`;
`test_heartbeats_are_sent_outside_the_trial_loop_and_stop_at_close`; `test_each_word_is_logged_with_its_monotonic_instant`;
`test_the_scale_stream_is_logged_per_lab_day`. No latency is claimed; a `tools/` measurement is a backlog line.

**Commit:** `Add the kiosk's USB bridge as a card and a pump (the PI's welfare approval of <date>)`.

---

Then the whole-build review, the welfare diff item by item against `7b70ab8e` presented to the PI as numbered items,
the hand mutation sweep of `identity.py`, `touch.py`, `assignment.py` and `kiosk.py` (asked of CI), and the merge ask.
