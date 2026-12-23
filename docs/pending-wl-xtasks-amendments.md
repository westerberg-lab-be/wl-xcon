# Amendments to wl-xtasks

Delivered 2026-10-11 as a dated section of wl-xtasks' `HANDOVER-wl-xcon.md` (`0486476`, a new file there); answers are read there.

**Two are open, both delivered 2026-10-11**, the PI having decided that day to send every open ask to its
sibling repositories ("Send all now"). They come from the engine spec
([`superpowers/specs/2026-10-07-engine-design.md`](superpowers/specs/2026-10-07-engine-design.md) §3.5, §8.3, §8.4 and
§21). Written here rather than applied there, following the convention of the other three
`pending-wl-*-amendments.md` files: in the requesting repository, for the other side to accept, amend or refuse.
This file did not exist before 2026-10-11; wl-xtasks had been asked nothing in writing except the earlier
citation convention (XC-293, done by wl-xtasks in `ffeb62f`, 2026-10-08, and not re-asked).

**A third, opened 2026-12-06 and not yet delivered: a code for `RESPONSE_TOUCH`** (the kiosk plan's Call 10), the
section after the build F codes. It goes with the kiosk's other cross-repo asks (the kiosk plan's Task 20).

**A fourth, opened 2026-12-20, is answered: four token codes** (`TOKEN_GAINED`, `TOKEN_LOST`,
`TOKEN_EXCHANGED`, `HAND_TOKEN`; the token economy design's §10 and §16), the section after `RESPONSE_TOUCH`.
wl-xtasks numbered them 4146 to 4149 on 2026-12-21 (XC-873), on its paired branch `reward-structure-design`, which
merges with wl-xcon's branch of that name.

**A fifth, opened and answered 2026-12-23: the gaze calibration's task code** (the eye-calibration block's design, §12):
101, the next free, declared by `tasks/gaze_calibration.py` on wl-xtasks' branch `calibration-block`, which merges with
wl-xcon's branch of that name. Its home paradigm, `calibration`, is new; the PI approved its title and
one line as written (2026-12-23).

**Read against** wl-xtasks `main` at `ffeb62f` (its `wl.yaml`: `lifecycle: scaffolded`, "The repository holds no
code yet"; `task-event-vocabulary` published with stability `planned`). That is wl-xtasks' own state as its
2026-10-11 handover read it, not rechecked here.

**And a third, written 2026-12-03** by wl-xcon's paradigms build: the library's layout (paradigms, parts, a
config folder per task, `designing.py`, `tasks/index.json`), the pop-out's migration in three commits, the CI
workflow that runs `wlx describe --check`, and the `wl.yaml` and `CLAUDE.md` edits, each made with the PI on a
wl-xtasks branch once `drawings-revision` has merged there (XC-620); under "the paradigms build", at the end.

---

# OPEN — the task object's format

*Engine build C1, 2026-10-11*: the format is the one build C1's plan defines
([`superpowers/plans/2026-10-11-engine-c1.md`](superpowers/plans/2026-10-11-engine-c1.md)), approved by
the PI on 2026-10-11, and built in `wl_xcon/task.py` (`Task`) and `wl_xcon/declarations.py`. Item 2
had no reply when the plan was written (wl-xtasks `origin/main` at `0486476`, 2026-10-11, the
delivery itself), so what wl-xtasks says under it now is a change request. Item 1 stays open until
tasks move (XC-108); XC-329 waits on build C1 merging. Where the list below says "the item chosen",
read the object chosen (`Choice.objects`): the PI chose "object" over "item" on 2026-10-11 ("i prefer
object to item"), and renamed the reference tasks' settings the same day (decisions.md TRN-13).

## The ask

**Information, adopt, and say now.** The PI decided on 2026-10-11 that wl-xcon's engine build C defines the
task object's format, in wl-xcon, and that **his approval of build C's plan is the agreement**: nothing is
negotiated in advance. When C's plan is approved, wl-xcon publishes the format by reference. Asked of wl-xtasks:

1. **Adopt that format when tasks move** here (XC-108).
2. **Say now**, in `HANDOVER-wl-xcon.md`, if wl-xtasks needs anything of the format that wl-xcon might not
   think of: a library layout, a manifest per task, a version rule, how a task cites
   `docs/references/library.bib` (the `ffeb62f` convention). Said before C's plan is approved it can go into
   the plan; after, it is a change request.

## What the format will carry, so wl-xtasks is not surprised

- Engine spec §3.5: one task object per task module, replacing "exactly one `Trial` per module". It holds the
  trial structures (§13.3), the plans (§13.1), the procedures (§15) and the union of their declared parameters,
  which `Session.set` validates against.
- XC-288 §4's declarations, which a task author writes and the load-time check enforces
  ([spec](superpowers/specs/2026-10-10-xc288-training-records-design.md), §4 and §7, approved by the PI 2026-10-10):
  each changeable setting's meaning (clear-cut with a difficulty direction, expected with a direction and a
  context note, or not a difficulty setting); stages in order, each with an id that lasts across the task's
  versions and a pass rule written in what the rig already counts; what "the item chosen" means and how
  reaction time is defined; the task's content hash, of content and never of a file path.

## Not asked

No task is to be written or moved yet. No design of the format is asked of wl-xtasks, and no library layout
is imposed. Whether the format's version is checked by a manifest there is for wl-xtasks to say under item 2.
**Blocks** wl-xcon build C (with I), only if item 2 turns up a need; the approval of C's plan is the agreement.
Backlog XC-329.

*Engine build C2a, 2026-10-18*: the format gains one required declaration, **each trial structure's
counting table** (`Trial.counting`, a `task.Counting`; [the plan](superpowers/plans/2026-10-11-engine-c2a.md),
Task 1): whether a break after the stimulus appears is used up or shown again -- with no default, the
load-time check refusing a structure without one (the PI, 2026-10-11) -- the state its stimulus
appears in, required too, a cued task's cue (the PI, 2026-10-13), whether withholding is an answer,
any outcome's own class, and a repeat limit. Every task wl-xtasks writes declares one per
structure. Information, under item 1; nothing new is asked.

*Engine build C2b, 2026-10-20*: the format gains **plans** (`Task.plans`, a dict of names to
`task.Plan`s; [the plan](superpowers/plans/2026-10-19-engine-c2b.md), Task 3): each plan its block
types (`task.Block`: conditions, a criterion, a number of trials, a time limit, its own counting
table, drumming), how they follow (`Fixed`, `Cyclic`, `Balanced`, `Random`, or `ByCriterion`, a
training progression with a fall-back rule) and a run time limit; and **each condition names the
trial structure it plays** (`Condition.structure`, the task's default when it names none). The
operator chooses a plan at run start. **A plan is not a stage** (XC-288 §4.2): a stage is where an
animal stands in its training across sessions, with an id that lasts across task versions; a plan
is what one run plays. A task with no plans keeps its plain run. Information, under item 1;
nothing new is asked, and the `TaskTypeCode` in `BLOCK_START` stays 0 until wl-xtasks allocates.

*Engine build C3, 2026-10-30*: the format gains **values drawn at random each trial**
([the spec](superpowers/specs/2026-10-30-engine-c3-design.md), §2 to §5;
[the plan](superpowers/plans/2026-10-30-engine-c3.md), Task 1): five distributions (`task.Uniform`,
`Weighted`, `TruncatedNormal`, `Listed` and `NonAging`, the non-aging wait), each declaring what a
repeat of its trial takes, `same` or `fresh` (`task.SAME`, `task.FRESH`; required, the load-time
check refusing a draw without one); the task's own draws (`Task.draws`), which a block type may
replace (`Block.draws`, where `task.BY_CONDITIONS` leaves a setting to the block's conditions); and
a condition's own range (a value of `Condition.values` that is a distribution). **Conditions made
from factors** (`Block.factorial`, a `task.Factorial`: factors, exclusions, the trials each
combination is owed), expanded at load into conditions named from their levels; and **two designed
orders** for a block's conditions, `task.SequenceBalanced` (each cycle a linear de Bruijn sequence,
its first trials a lead-in) and `task.Priming` (by a set chance, or by runs). **And an array may say what
names its target** (`task.Array.found_by`, one of `task.FOUND_BY`; the PI, 2026-10-31): its look
(`"look"`, the default, the odd one out) or a cue (`"cue"`: a cue, a remembered sample or a place names
it), for which the load warns, `cued-target`, where it would refuse a target that can look like its
distractors. A task using none of them keeps its content hash. Information,
under item 1; nothing new is asked: the PI's approval of this plan is the agreement (TSK-50).
*Added 2026-11-06:* and one new refusal at load. **A plan's condition may not give a reward size**
(a bounded setting, one of `declarations.BOUNDED`, such as `reward_correct`): the subject's bounded
config sets it and delivery reads the session's bounds alone, so the trial line would record a dose
no trial was given. It is refused at load since the C3 plan's Task 19, as a draw or a factor of one
already was; C2b loaded it. A wl-xtasks task leaves reward sizes to the session's bounds and the
console.

---

# OPEN — event codes for build F: `STIMULUS_ON`, `STIMULUS_OFF`, `STIMULUS_CHANGED`, and the anchor code

## The ask

Allocate, once and in one commit, four codes (engine spec §21, from §8.3 and §8.4):

1. **`STIMULUS_ON`, `STIMULUS_OFF`, `STIMULUS_CHANGED`**: lab-wide task codes for every task. Which stimulus each
   referred to is in wl-xcon's screen log by frame; a group is one code. A task's own onset codes (`FIX_ON`,
   `TARGET_ON`) stay as they are. S2 §5.1 puts the first two in the lab-wide `TaskEvent` range 256-4095;
   **`STIMULUS_CHANGED` is not in S2 §5.1** (it is new in the engine spec), and wl-xcon assumes it joins them.
   wl-xtasks is asked to say otherwise if it would place them elsewhere.
2. **The anchor code**: a code the continuous mode (engine spec §13.6) strobes about once a second, so the screen
   log can place a frame against the recording and confine a miscount to one interval. **The spec fixes its use
   but not its range, nor whether it is one code or a small family** (§8.4, §13.6 are silent); wl-xcon asks
   wl-xtasks to decide, with wl-preproc's framing in mind. XC-324 asks wl-preproc separately to tolerate the
   continuous mode's record shape and anchor codes.

## Who allocates what, as the sources state it

ADR-0007 (accepted 2026-08-31) splits ownership on decodability versus meaning: wl-preproc owns framing,
escapes, checksum, DVA encoding and `Marker` 1-255; wl-xtasks owns `TaskEvent` 256-4095, `TaskTypeCode` 100+, and
task-specific and condition codes 4096-32767; "wl-xcon allocates nothing itself", and a task naming an
unregistered code is refused at load. wl-preproc agreed on 2026-09-01 that 256-4095 is wl-xtasks'. The four
values already there (`FIXATION_ACQUIRED` 256, `FIXATION_END` 257, `CALIBRATION_START` 258, `CALIBRATION_END` 259)
are allocated and never renumbered. wl-xcon's `tasks/allocation.py` holds a provisional allocation in
4096-32767 only, with no `STIMULUS_*` and no anchor code; it moves with XC-108.

## Not asked

No renumbering of anything allocated. No change to wl-preproc's frozen codec: the codes ride the existing
framing. No codes for the XC-288 training records, which are not strobed. No review of the provisional
4096-32767 allocation. The token codes S2 §5.1 lists as proposed (`TOKEN_AWARDED`, `TOKEN_LOST`, `TOKEN_CASHED`;
XC-289) are **not** to be allocated here; since 2026-12-20 they are asked, under the token economy's names, in
"ANSWERED — four token codes" below, and numbered 4146 to 4149 since 2026-12-21.
**Blocks** wl-xcon build F (the stimulus codes) and build K (the anchor). Neither is the next build; C comes first.
Backlog XC-330.

---

# OPEN — a code for RESPONSE_TOUCH

*The kiosk plan's Task 2, 2026-12-06* ([`superpowers/plans/2026-12-06-kiosk-several-animals.md`](superpowers/plans/2026-12-06-kiosk-several-animals.md),
its Call 10; the kiosk design [`superpowers/specs/2026-12-06-kiosk-several-animals-design.md`](superpowers/specs/2026-12-06-kiosk-several-animals-design.md)
§5.4). Not yet delivered.

## The ask

Allocate one code, **`RESPONSE_TOUCH`**: the kiosk strobes it each time a task's `Touched(window)` guard decides on a
touch, once per contact (a finger that rests on the panel strobes once; `wl_xcon/touch.py`, `World`). A touch has no
hardware line, so this code is its only route to the recording clock (S2 §5.1's Response row:
[`superpowers/specs/2026-08-31-S2-event-vocabulary-design.md`](superpowers/specs/2026-08-31-S2-event-vocabulary-design.md)).
S2 §5.1 lists it with `RESPONSE_JOYSTICK` and `RESPONSE_LEVER` among the lab-wide `TaskEvent`s, 256-4095, whose
numbering ADR-0007 gives to wl-xtasks. wl-xcon asks only for `RESPONSE_TOUCH`; whether its two neighbours are
allocated in the same commit is wl-xtasks' to say.

## What wl-xcon does meanwhile

- **It writes no number.** The name is in `codes.FRAMEWORK_EVENTS` (the events the framework strobes itself), and
  `codes.UNNUMBERED` points to this section. Neither `tasks/allocation.py` nor the provisional allocation gives it a
  code, and a test holds it there (`tests/test_allocation_codes.py`).
- **The strobe refuses until an allocation gives it.** `touch.response_touch(card, allocation)` looks the code up by
  name and refuses (`touch.NotAllocated`), naming this ask. `service.KIOSK_CODES` names it as what a kiosk's
  allocation must give. A kiosk's open is to check that list and refuse without it (the kiosk plan's Task 7, not
  built on 2026-12-06).
- **How a touch is timed does not rest on this code alone.** Each touch keeps its kernel stamp on `CLOCK_MONOTONIC`, and
  each word's monotonic send instant is logged beside its anchored stamp (`words.jsonl`'s `mono`; agreed with
  wl-touchtrain on 2026-12-06). So a fit over every strobe in a session places touches on the recorder's clock, and the
  code also checks that fit (wl-touchtrain's interface note §6, branch `kiosk-design` at `f80f1b9`).

## Not asked

No renumbering. No range outside 256-4095 unless wl-xtasks places it elsewhere and says why. No codes for the
kiosk's other new outcomes (`animal_changed`, `left`): the kiosk plan makes them `Outcome`s marked by wl-preproc's
`TRIAL_ABORT` (its Call 4), not new `TaskEvent`s. Backlog XC-654.

---

# ANSWERED — four token codes: `TOKEN_GAINED`, `TOKEN_LOST`, `TOKEN_EXCHANGED`, `HAND_TOKEN`

*The reward structure plan's Task 14, 2026-12-20* ([`superpowers/plans/2026-12-19-reward-structure.md`](superpowers/plans/2026-12-19-reward-structure.md);
the token economy design [`superpowers/specs/2026-12-19-token-economy-design.md`](superpowers/specs/2026-12-19-token-economy-design.md)
§10 and §16, approved by the PI 2026-12-19). **Answered 2026-12-21** (XC-873), below.

## The ask

Allocate four codes, once and in one commit, **in the task-specific range 4096-32767**, on the paired wl-xtasks
branch `reward-structure-design` (which merges together with wl-xcon's branch of that name):

1. **`TOKEN_GAINED`**: strobed on the frame a trial's tokens are gained (a `Token(+n)` on an edge, or an outcome's
   gain at the trial's end).
2. **`TOKEN_LOST`**: strobed on the frame tokens are lost (a `Token(-n)`, or an outcome's loss).
3. **`TOKEN_EXCHANGED`**: strobed on the frame tokens are exchanged for fluid (a full row, the animal's cash-out,
   or at the boundary for every N trials and the end of a block).
4. **`HAND_TOKEN`**: strobed at the trial boundary where tokens a person gave or took from the console apply.

**The count is not strobed**: each trial line holds the balance at its start and end and each change with its
frame (the design's §10). A payload carrying the count would be an ask of wl-xpreproc (a payload escape), not of
wl-xtasks, and the design does not need it.

**Names.** S2 §5.1 listed `TOKEN_AWARDED`, `TOKEN_LOST` and `TOKEN_CASHED` as proposed (2026-08-31). The token
economy design (2026-12-19) names them `TOKEN_GAINED` and `TOKEN_EXCHANGED`, because a token is gained by a rule or
an action rather than awarded by a person, and an exchange is the word the design uses throughout; `HAND_TOKEN` is
new. wl-xcon asks for the design's four names; wl-xtasks is asked to say otherwise if it would keep S2's.

## The answer (2026-12-21, XC-873)

wl-xtasks keeps the design's four names and numbers them at the next free codes after the pop-out's 4145, recorded
on its branch `reward-structure-design` in its `HANDOVER-wl-xcon.md` (under XC-289):

| Code | Name |
|---|---|
| 4146 | `TOKEN_GAINED` |
| 4147 | `TOKEN_LOST` |
| 4148 | `TOKEN_EXCHANGED` |
| 4149 | `HAND_TOKEN` |

As wl-xtasks' `CLAUDE.md` has it ("Event codes"), they are written by name in wl-xcon's `tasks/allocation.py` until
wl-xtasks publishes its own allocation (XC-108). `tests/test_allocation_codes.py` holds them there, fixed and
unique; they left `codes.UNNUMBERED` in the same commit, and the tests' stand-ins (4210-4213, `tests/_token_codes.py`)
went with it. A task declaring tokens is still refused at load against an allocation lacking any of the four
(`check`'s `unallocated-token-code`). wl-xpreproc is told the four in its reward-structure section of
`pending-wl-preproc-amendments.md`.

## Not asked

No renumbering. No range outside 4096-32767. No token tasks: a task that uses tokens is written with the PI
(tasks are curated with him). Backlog XC-289.

---

# Not an ask — what waits on wl-xtasks, recorded so it is visible

The 2026-10-11 handover lists these against wl-xtasks without asking anything new: XC-108 (move `tasks/` and
`tasks/allocation.py` there; follows the first ask), XC-150 (the library pull before a session's first run;
wl-xcon's to build, waits on tasks existing there), XC-207 (block plans and conditions; waits on tasks there and
on the format), XC-289 (the token economy; its four codes numbered 2026-12-21, above), XC-142 (wl-xcon's own documents still
say `wl-exptasks` or `wl-mllib` in places; wl-xcon's to fix), and XC-294 and XC-295 (the reference library's
round trip and citation scan; wl-xcon's, though the library is shared).

---

# OPEN — the paradigms build: the library's layout, the pop-out's migration, its CI, `wl.yaml` and `CLAUDE.md` (2026-12-03)

Written 2026-12-03 by wl-xcon's paradigms build (Task 10), from its design
([`superpowers/specs/2026-12-02-paradigms-design.md`](superpowers/specs/2026-12-02-paradigms-design.md) §5.1, §5.6,
§5.12 and §5.13.3, approved by the PI 2026-12-02) and its plan
([`superpowers/plans/2026-12-02-paradigms.md`](superpowers/plans/2026-12-02-paradigms.md), Tasks 11-14). **Every
change here is made with the PI**, as every change to the library is, on a wl-xtasks branch `paradigms` cut from its
`main` once `drawings-revision` has merged there, after wl-xcon's tools are built (wl-xcon's `paradigms` branch:
`wl_xcon/library.py`, `wlx describe`, the rig's reading of names and configs; ADR-0014). Nothing is asked of wl-xtasks
before then; this section says what its own commits will hold, so they surprise no one.

## The layout (the design §5.1)

```
paradigms/<paradigm name>.py           one Paradigm each (wl_xcon.library.Paradigm): its text in declared fields
parts/<part name>.py                   shared code any task imports as parts.<name>, each versioned by its bytes
tasks/<file>.py                        one Task each, flat, as the rig's --tasks reads them today
tasks/<task name>/<config name>.py     one Config each (wl_xcon.library.Config), in a folder named by the task's declared name
tasks/index.json                       written by `wlx describe`; never edited by hand
designing.py                           DESIGNING: a tuple of wl_xcon.library.Designing, what has a design document and no file
stimuli/                               as now
```
A paradigm file runs nothing a task uses; anything a task imports is a part. A task, part, config or paradigm name
follows one rule, `^[a-z][a-z0-9]*(_[a-z0-9]+)*$`, 2-48 characters, never changes and is never reused; a task's `name`
and `code` are literals in its `Task(...)` call. A part may import only `wl_xcon`, `parts` and the standard library.

## The pop-out's migration (the design §5.12), three commits

Each behind wl-xcon's full suite and its pins (`tests/test_popout_paradigm.py`, which reads which step the checkout
holds, the plan's Ruling 6):
1. **The parts move; the version does not.** `parts/fixation.py` (the two looks and their hues, `_looks`, `_hues`, and
   `FIX`), `parts/ring.py` (`_ring`, its layouts and target place) and `parts/next_saccade.py` (the answer rule
   `SEARCHED`); `CAUGHT` and the four `Special`s stay in the task. Each part exports its settings for the task to
   splice into `params` where they stand, so the content hash and the review are the same bytes.
2. **The identity; the version does not move.** `name="popout_search"`, `title="Pop-out search"`, `designed_by` the
   PI as the design documents name him, `design_documents` wl-xcon's
   `docs/superpowers/specs/2026-11-07-popout-search-design.md` and `docs/superpowers/specs/2026-11-16-popout-revision-design.md`
   (each `"wl-xcon:<path>"`), `code=100`.
3. **The home; the version moves once.** `home="search_and_attention"` and `paradigms/search_and_attention.py` (title
   "Search and attention"; its summary and description the PI's own words, approved by him before the merge; its
   knowledge and design considerations may start empty); `also_in` empty until a Basics paradigm file exists;
   `tasks/popout_search/standard.py`, `Config(name="standard", task="popout_search", title="Standard", ...,
   settings={})`; `designing.py` with whatever has a design document then; and the first `tasks/index.json`.

## Its CI (the design §5.6)

A workflow beside `manifest.yml`, `.github/workflows/index.yml`, on every push and pull request: check out wl-xcon's
`main` unpinned (as `wl.yaml` says a task is read by the wl-xcon that runs it), install it, and run
`wlx describe . --check --against <main's tasks/index.json, or on main the parent commit's; none for the first>
--references <wl-xcon>/docs/references/library.bib`. It fails, one line per failure led by the check's number, on:
1. the index not current (not the bytes `wlx describe` writes now);
2. names: a citation key `library.bib` does not hold; a name breaking the rule; a task or paradigm with no name, title
   or designer; a task with no design document; a paradigm with no summary or description; a name that is not a
   literal; a duplicate at its level (a config's level is its task), live, designing or retired, compared as wl.works
   compares names;
3. a task with no `home`, or a `home` or `also_in` entry naming no paradigm file, or a retired one;
4. configs: a file in a folder named for no task; a setting the task does not declare; a bounded setting; a value
   `link._setting` refuses; a value outside the task's declared range; a value the pre-flight's starting-values item
   refuses, for the plain run and each plan;
5. codes: none, outside 100-255, shared with another task live or retired, or different from the earlier index's;
6. history: a name in the earlier index, live or retired, that this one holds neither way;
7. designing: an entry with no design document or title, a designing task's `alsoIn` naming no paradigm file or a
   retired one, or an entry whose name is now built;
8. imports: a task or part importing anything but `wl_xcon`, `parts` and the standard library (read by the parser).

A file that does not load is one line, never a traceback, led by the check the parser's read of it points to, and
it is the index's `leftOut`, which wl.works refuses while it is not empty.

**Whether the check is required before a merge to `main`** (branch protection) is the PI's, asked when the workflow
lands. A difference in the index that only a wl-xcon change caused (its review's text, for one) is reported and
regenerated, not held against an author (the build's ruling of 2026-12-03).

## `wl.yaml` and `CLAUDE.md`

`wl.yaml` gains `tasks/index.json` under `publishes` (wl.works reads it, without a token: the repository is public).
`CLAUDE.md`'s "Where things go" gains `parts/`, `paradigms/`, the config folders, `designing.py` and the generated
index.

Our XC-620.
