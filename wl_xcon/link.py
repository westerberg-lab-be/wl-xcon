"""The telemetry message a running session publishes to its consoles, and its schema.

S9a §6-§10 designs the console; **§9, "The telemetry contract," is what this file
implements.** This file holds the message (`Telemetry`, `Staged`, `Refused`), the
idle frame `wlx taskd` publishes while no session is open (`Idle`, since schema 10;
carrying the last closed session's summary since schema 11), the screen a demo session's world
publishes inside a trial (`Drawn`, since schema 21; demo mode's design §3.9),
the commands a console sends back (`SetParameter`, `Stop`, and since b3a the service's
`OpenSession`, `CheckRun`, `StartRun` and `EndSession`, since XC-026 its
`ResumeSession`, since engine build C2a `ClearOwed`, `Drum` and `Training`, since C2b
`NextBlock` and `BackBlock`, since C3 `HandBack`, `SetRange` and `Revert`, and since the pop-out
search build `Decline`, the trainer's hold of the rig's `Suggestion`; `Command`), the
port a session publishes and drains through (`Link`, `Absent`, `Simulated`), its wire
encoding (`encode`/`decode`, plus the command-side `_encode_command`/`_decode_command`),
and the one live transport that carries all of it over a real socket (`ZmqLink`,
`ZmqConsole`; and since demo mode the pointer's reports, a fourth socket, `ZmqGaze` its sender). Nothing here is deferred to a later module -- an earlier version of
this docstring said `encode`/`decode` would land "in a transport module", but Task 5's
own brief puts them in this file instead, so that plan changed and this file is now
current with the code rather than pointing at a module that does not exist.

**Not welfare-critical, and it must not become one.** CLAUDE.md requires human review
before merge for welfare-critical code; `docs/design/architecture.md` names
`wl_xcon/bounds.py` and `wl_xcon/welfare.py` as the two such
modules, "and nothing else." This file carries no ceiling, no clock and no pump, and
is deliberately not a third. It reads
`welfare`; it never decides anything on its own about what `welfare` reports -- a
limit enforced twice, once in `welfare` and once in a console message, is a limit that
can disagree with itself.

**S9a §9's one rule: every number on the console comes from the object the record is
written from, never computed beside it.** `Telemetry.of` reads `session.welfare`,
`tally` and `scheduler` and assembles the message; it recomputes nothing. A console
showing a sum of reward commands instead of `welfare.session_total()` would silently
disagree with the record the moment `welfare` had a bug in it -- a second,
usually-agreeing implementation is exactly how that bug would hide instead of showing
up on screen.

**Unknown is `None`, never `0`.** `fluid_today_ml` and `shortfall_ml` follow
`welfare.shortfall()`'s own refusal to claim an unmeasured day went well. A console
that rendered `0.0` for a day nobody measured would be a confident answer to a
question nobody could actually answer.
"""

from __future__ import annotations

import ipaddress
import math
import time
import weakref
import re
import struct
from dataclasses import dataclass, field, fields, replace
from typing import ClassVar, Protocol

from wl_xcon import actor as actors
from wl_xcon import handoff
from wl_xcon import screen as screens
from wl_xcon.actor import Actor, Box
from wl_xcon.animals import is_id
from wl_xcon.eyelamp import PageShown
from wl_xcon.findings import SESSION_KINDS
from wl_xcon.geometry import Housing
from wl_xcon.scheduler import DRUM_SCOPES, TRAINING
from wl_xcon.task import NAME_MAX, NAME_MIN, SHAPES, SHAPING, _breaks_name_rule
from wl_xcon.viewport import Viewport
from wl_xcon.welfare import DAILY_FLUID, OUT_OF_CAGE

#: Bumped whenever a field changes meaning or disappears. ADR-0003: "schema-versioned
#: messages ... version field from day one". A console reading an older schema than it
#: knows must say so rather than render a field it has guessed the meaning of.
#:
#: 2 (2026-09-19): `refusals` stopped meaning "every refusal since the session
#: started" and became "the most recent `REFUSAL_HISTORY`", and `refusals_dropped`
#: was added to say how many are missing. That is a field changing meaning, which is
#: exactly what this number exists for.
#:
#: 3 (2026-09-19, PI): `Staged.bounded` stopped meaning "this value is already live"
#: and became "this name is checked against a welfare ceiling rather than the task's
#: `Param`". No field was added or removed, which is why this one matters: a console
#: built against schema 2 renders a `bounded=True` row as ALREADY IN EFFECT, and
#: would now tell an operator who has just *lowered* a reward volume that it has
#: taken effect while one more trial is still to go out at the old one. A field that
#: still decodes and no longer means what it did is the case this number exists for.
#:
#: 4 (2026-09-19, PI): `chair_seconds` stopped being the number that ends the
#: session and became a recorded quantity beside it; `out_of_cage_seconds` is the
#: one the ceiling is now read against, and is `None` for a cage-side session that
#: declared it has no duration bound at all. A console built against schema 3 shows
#: chair time as *the* clock and would watch a session stop on a limit it never
#: displayed -- the same "a field still decodes and no longer means what it did"
#: case as 3, with a welfare limit on the other end of it.
#:
#: 5 (2026-09-20, PI): head-fixation stopped being a blanket rig requirement, so
#: there are three deployment kinds rather than two. `chair_seconds` became
#: `float | None` -- **absent, never `0.00`, for the two kinds that take no
#: head-fixation marks** -- `deployment` was added so a console can say *which*
#: absence it is looking at rather than deriving it, and `duration_warning` was added
#: for the warning that now precedes the out-of-cage limit. A console built against 4
#: renders `chair_seconds` with a `None` in it, and one that coerced would tell an
#: operator a restrained animal had been restrained for no time at all.
#:
#: 6 (2026-09-26, P4d-2a): `phase`, `stop_kind`, and -- added later in the same
#: slice, while schema 6 was still unreleased (Task 9) -- `in_session_seconds`, the
#: PI's second clock, apart from out-of-cage and bounding nothing. A console built
#: against 5 renders an awaiting-return frame's advancing clock as a running
#: session, and has no field at all for the in-session one.
#:
#: 7 (2026-09-26, P4d-2b b1): the configuration a session runs under (`task`,
#: `allocation`, `bounds_config`, `params`), the two limits its numbers are read
#: against (`floor_ml`, `out_of_cage_limit_s`), the frame's own instant (`wall_at`,
#: ledger Ruling 1, 2026-09-27), `last_reward_at` and `recent_outcomes`. Nothing
#: changed meaning. A reader built against 6 decodes a
#: schema-7 frame and ignores the additions; a schema-7 reader cannot decode a
#: schema-6 frame, which lacks them, and `wlx serve` says so on its page rather than
#: showing a guess (`serve.Server._listen`).
#:
#: 8 (2026-09-27, P4d-2b b2a): the controls from the box -- `paused_at` (whether the
#: session is paused, and since when), `scheduled_stop` (kind, target, who, and its
#: words), and `controls` with `controls_dropped` (the recent control events a
#: changes feed lists). Nothing changed meaning. A schema-7 reader refuses a schema-8
#: frame, and a schema-8 reader a schema-7 one, by name (`SchemaMismatch`), as §3's
#: schema rule says.
#:
#: 9 (2026-09-29, direct view part 2): `view`, the setup the session runs in, and
#: `half_ipd_cm`, the animal's half-IPD its stereoscope field was built for (`None` in
#: direct view). Nothing changed meaning. A schema-8 reader refuses a schema-9 frame,
#: and a schema-9 reader a schema-8 one, by name (`SchemaMismatch`).
#:
#: 10 (2026-09-29, P4d-2b b3a): sessions of several runs, and a service between them.
#: `phase` gains `between_runs`; `run_index` names the run (`None` before any);
#: `block` and `task` are `None` before a session's first run; `preflight` is the run
#: about to start's; `question` a far mark a console owes an answer on; `service` says a
#: frame came from `wlx taskd`, whose stream a run's stop does not end; `offered_tasks`
#: what it offers. **And a second shape, `Idle`**, published while no session is open
#: (phase `idle`). Nothing else changed meaning. A reader of 9 refuses 10 and 10 refuses
#: 9, by name, before any other field -- for both shapes (`SchemaMismatch`).
#:
#: 11 (2026-09-30, the b3a-2 final review, I2): `Idle.closed`, the last closed session's
#: final `Telemetry` -- its supplement owed among it -- carried until the next session
#: opens, since `wlx taskd` closes a session and publishes idle frames in one pass and
#: spec §6.2 has the page show the closed session's summary. `None` before any session
#: has closed and once the next opens. Nothing else changed meaning. A reader of 10
#: refuses 11 and 11 refuses 10, by name (`SchemaMismatch`).
#:
#: 12 (2026-10-01, session-levels spec §5): `performance`, the strip's session, task,
#: run and block counts from `taskd.Session.performance`, and `returned_at`, the
#: recorded return (`welfare.returned_wall_at`). `outcomes` and `trial_index` stay the
#: run's, unchanged in meaning. A reader of 11 refuses 12 and 12 refuses 11, by name.
#:
#: 13 (2026-10-01, XC-026): `Stranded.resumable` and `why`, whether a stranded session
#: can be resumed and why not; `Telemetry.resumed_at`, the instant a session was resumed
#: (`None` for one opened in this process). Nothing else changed meaning. A reader of 12
#: refuses 13 and 13 refuses 12, by name.
#:
#: 14 (2026-10-02, P4d-2b b2b spec §6): every `by` is an actor's map, a box name or a
#: wl.works member (`actor.to_map`), where it was a string; a refusal's and a control's
#: is null for nobody, where it was `"<unknown>"` or empty. A reader of 13 refuses 14 and
#: 14 refuses 13, by name.
#:
#: 15 (2026-10-08, engine build B): `Telemetry.session_kind`, what the session is for;
#: `Telemetry.calibration`, the color calibration's id, or `None` while the rig's record will
#: not load; `Telemetry.warnings`, the warnings the session accepted, each a `WarningRow`
#: with who accepted it and when; and `Idle.warnings`, those an open will ask to accept,
#: unaccepted. A row's code longer than `TEXT_LIMIT` characters is cut to that many plus "…",
#: and its sentence longer than `NOTE_LIMIT` the same way (`WarningRow.of`). A reader of 14
#: refuses 15 and 15 refuses 14, by name, for both shapes.
#:
#: 16 (engine build C2a): `Telemetry.shortfalls`, each condition's debt forgiven this run as a
#: `ShortfallRow` -- by its repeat limit, flagged as possible avoidance or named for the rig, or
#: cleared by a person (engine spec §16.6) -- `Telemetry.drumming`, `"block"`, `"run"` or `None`
#: (the PI, 2026-10-11), and `Telemetry.clearable`, whether a trial of the open block can be owed.
#: `owed` now names every condition of the open block, each with what it still owes, where it
#: named only those queued. And the PI's decisions of 2026-10-18: `Telemetry.clearing` and
#: `first_answers`, the training aid *clear* and the percentage setting; `Telemetry.conditions`,
#: each condition's counts as `ConditionRow`s; each level's `Counts.drummed` and `right_drummed`;
#: and `Telemetry.trials`, the run's trials, a trial and its drummed repeats one; `aids`, the
#: training aids on; `rule`, the kind of the open block's rule (`"streak"`, `"percentage"` or
#: none); and `past_targets`, whether a criterion block draws past its targets. A reader of 15
#: refuses 16 and 16 refuses 15, by name.
#:
#: 17 (engine build C2b): `Telemetry.plan`, the plan the run plays by its name in the task, or
#: `None` for the plain run; `next_block`, the block its plan goes on to as the open one ends on
#: its rule or its time; `block_left_s` and `run_left_s`, the seconds of trials left before the
#: open block's and the run's time limits, `None` with no limit, a pause not counting;
#: `trials_to_run`, the open block's number of trials, `None` without one; `passed_at`, the trial
#: after which a training progression's top stage first met its rule, `None` until it has; and
#: `fell_back`, the times the run's plan fell back a stage -- none of these six between runs, when
#: no block is open; and `Preflight.plan` and `plans`, the plan a pre-flight was taken for and the
#: plans its task declares, in order, which the page's picker offers. A reader of 16 refuses 17
#: and 17 refuses 16, by name.
#:
#: 18 (XC-401; the PI, 2026-10-19, "Polar first, x-y allowed"): `ParamRow.position`, a setting's
#: value that is a whole position -- a `task.Polar`, or an (x, y) pair held by a setting whose
#: choices declare it a position (`review.declares_position`) -- in the rig's words, eccentricity
#: and direction first with its (x, y) beside them (`review.position_words`), one that is not
#: finite said to be no position, its `value` then `None`; and a `Staged` row's `was` and `now`
#: carry such a value as those words, as a word value already travels there. Until 18 a frame
#: holding a `Polar` could not be encoded at all. Every other value, a pair another setting holds
#: included, is carried as before, and no value a console can send is a position (`_setting`). A
#: reader of 17 refuses 18 and 18 refuses 17, by name.
#:
#: 19 (engine build C3; its spec §6, the PI, 2026-10-30; engine spec §14.7: "the console shows
#: which conditions an edit overrides"): where each setting's value comes from -- `ParamRow.source`,
#: `"task"`, `"run"`, `"conditions"`, `"draw"` or `"person"` in the open block, `None` between runs
#: and for a ceiling; `ParamRow.conditions`, the run's plan's conditions that set or draw it;
#: `ParamRow.draw`, the open block's draw of it in the rig's words; `ParamRow.numbers`, that draw's
#: numbers a person may change live, `None` where none may be -- and each staged change's `kind`
#: and `overrides`, the conditions it will override, named before it applies: a hand-back, a live
#: range and a revert's changes are staged rows too, a range's `was` and `now` the rig's words and
#: a hand-back's `now` the run's own value or `None`; and `Telemetry.moments`, the moments of the
#: run in progress a revert can go back to (`MomentRow`), each with what a revert to it changes
#: (`MomentRow.changes`); a card whose draw's range a person changed live says `"range"`, and names
#: at most `CONDITIONS_SHOWN` conditions, the rest counted (`ParamRow.more`); a staged range's
#: `overrides` names the blocks it reaches; and `Telemetry.eased`, the settings a person's change
#: kept the latest trial out of moving up by (the engine C3 plan's reviews); and
#: `Staged.hands_back`, whether a staged row hands a setting back, a revert's included (its
#: `kind` is `revert` and its `now` may be a value), and `Staged.to`, where it goes (`conditions`,
#: `draw` or `run`, empty when nothing is handed back). A reader of 18 refuses 19 and 19 refuses 18,
#: by name.
#:
#: 20 (the pop-out search build, 2026-11-07; the PI, "Rig suggests, trainer confirms"):
#: `Telemetry.suggestion`, what the rig suggests under a confirmed progression
#: (`task.ByCriterion.confirm`), a `Suggestion` -- the `suggested` change row's id, which a
#: console's answer names, the move, the stage it was judged in and the stage it suggests, and the
#: bar's numbers now -- or `None`: no suggestion, one withdrawn as its bar stopped holding, one
#: answered, and between runs. And `Telemetry.widen` (the same build's Task 5), the rig's
#: suggestion to widen the task's pool of pairings, a `Suggestion` of move `"widen"` and no stage
#: to go to, or `None` (added within the build, before 20 was released, so 20 carries both). And
#: the same build's Task 6, also before 20 was released: `Preflight.start_block`, `stages` (each a
#: `StageRow`), `pool` (a `PoolRow`), `previous` and `continues`, where the run would start, the
#: stages and pairings a page's start offers, the previous session's end and what a resumed run
#: goes on from. And the same build's Task 7, also before 20 was released, for the trainer's
#: panel: `Telemetry.staircase` (a `StaircaseRow`: the open block's staircase, its level and
#: whether a person holds its setting), `Telemetry.bars` (a `Bars`: the stage's last answers, the
#: wrong ones and the trials left out by outcome, and the bar to move up) and `Telemetry.pool` (a
#: `Pooled`: the pool's pairings in its declared order, and its value now). And the same build's
#: fix round, also before 20 was released: `StaircaseRow.hardest`, the staircase's hardest step in
#: the trainer's words (`task.Staircase.hardest`), which the prompt to move up says, empty where the
#: task gives none. A reader of 19 refuses 20 and 20 refuses 19, by name.
#:
#: 21 (demo mode, 2026-11-14; its design §3.7-§3.9): `Telemetry.demo`, whether a frame is a demo
#: session's, on every frame; and `Idle.demo`, whether the service is a demo's (`wlx taskd --demo`),
#: and `Idle.gaze`, whether a demo can be opened here, on every idle one, so every page and `wlx
#: console` can say DEMO (§14 item 12). **And a third shape, `Drawn`** (phase `drawn`): the screen a
#: demo's world shows, published whole inside a trial -- the `screen.Screen` in its wire form
#: (`screen.to_wire`), the windows as the trial placed them, an array's target's flagged, what could
#: not be drawn outlined, the setup's viewports, housings and field edge, each eye's share of the
#: vergence offset, and the keys -- or blank at a trial's end. **And `Stranded.demo_folder`** (XC-504):
#: a stranded session found in a rig service's demo folder (`--demo-root`), which holds up only another
#: demo's open, never a real animal's, so a page keeps *new session* live beside it. And an `open`
#: command's `demo` on the wire (a command, not a frame: no schema of its own). Nothing else changed
#: meaning. A reader of 20 refuses 21 and 21 refuses 20, by name, for all three shapes.
#:
#: 22 (the console settings build, 2026-11-17; its design §3, the PI, 2026-11-16: every timing
#: setting "fixed or drawn"): `ParamRow.switch`, `"drawn"` on a card whose setting a person may
#: draw -- a live setting in seconds -- else `None`; and `ParamRow.shape`, the shape in force, a
#: person's draw or the open block's, as `{"shape", "numbers", "values", "weights", "by"}`, `by`
#: one of `"person"`, `"block"` or `"task"`, `None` where the setting is fixed; and
#: `ParamRow.source` `"form"`, a person's draw; and `ParamRow.profile`, where `shape` is set, that draw's
#: `{"edges", "density", "hazard"}` (`variation.profile`: a range's 20 bins or a list's values, each bin's
#: share of the draws and its hazard against the first's), the declared distribution, not a measurement;
#: and `ParamRow.why`, `{"low", "high"}`, each limit's one-line reason, or `None` (`task.limit_reason`;
#: the design's §4: every declared bound is a hard limit). A staged row may be of kind `form`, its `was` and
#: `now` in the rig's words. And a `form` command on the wire (`SetForm`). **A size scaled by
#: eccentricity** (the design's §5; the build's Task 6): `ParamRow.switch` `"scaled"` on a live
#: size setting (`task.size_settings`), `ParamRow.shape` `{"shape": "scaled", "numbers": {"factor"},
#: ...}` for a person's scaling, and `ParamRow.gives`, the rig's words for what a scaled size or an
#: object window's ratio gives each object in degrees, else `None`; a `form` command's shape may
#: be `scaled`. **Colors by set, hue and two levels** (the design's §6; the build's Task 7):
#: `ParamRow.color`, a color setting's card -- each set its choices show, with its apex,
#: luminance, `design` and each hue's xy and sRGB swatch, the set and hue of the run's value, and
#: its saturation level `{"setting", "value", "cd_m2"}` and its luminance level `{"setting",
#: "value", "cd_m2", "set_wide"}`, `set_wide` true where the setting moves every light of the set --
#: else `None`; and
#: `ParamRow.words`, **a value that is an appearance or a color in the rig's words**
#: (`review.appearance_words`; XC-420 closed), `value` `None` beside it, as a staged row's `was`
#: and `now` carry one; and a `color` command on the wire (`SetColor`). **New colors, three ways** (the design's §6; the
#: build's Task 8): a `define_color` command on the wire (`DefineColor`), taken by the service in
#: any phase, and `Idle.controls`, the service's own changes-feed rows while no session is open.
#: **Sections** (the design's §7; the build's Task 9): `ParamRow.section` and `ParamRow.changed`.
#: **The training switch** (the design's §8; the build's Task 10): `Telemetry.shaping`, `"on"`,
#: `"frozen"` or `"full"` in a run with training to switch, `""` otherwise; `Telemetry.full_task`,
#: whether the run's plan declares a full task; `ParamRow.source` `"frozen"` and `"full"`, the
#: value then what the switch holds; a staged row of kind `shaping`; and a `shaping` command on the
#: wire (`Shaping`).
#: The build's later tasks add their fields to 22 before it is released. A reader of 21 refuses 22 and 22 refuses 21,
#: by name, for all three shapes.
#:
#: 23 (the console interface rework, 2026-11-19; its design's "What the rig must send that it does
#: not", the PI's "Small boxes" and "Apply per box"): **each row says what its box needs**
#: (`ParamRow.whole`, `step`, `choices` -- at most `CHOICES_LIMIT`, else none -- `start`, `label`,
#: `help`, `group`, `percent`), **the pool's row its pairings as data** (`ParamRow.members`, each a
#: `PoolMember`), **and the change in force** (`ParamRow.applied`, an `Applied`: the trial it took
#: effect at and who made it; `ParamRow.warned`, the warnings it carried); **each verdict names the
#: page-made command id it answers** (`Staged.cid`, `Refused.cid`), a staged change its warnings
#: (`Staged.warnings`) and a refusal the value refused (`Refused.value`). And on the wire a box's
#: command's `cid` (a command, not a frame: no schema of its own), beside its fields, never inside a
#: value (`_cid`, never `_setting`). **And the task's groups** (`Telemetry.groups`, each a
#: `GroupRow`; the rework's Task 7): each group's title, its settings in order, its sentence and its
#: section, which the page draws one box from. **And a choice by its words** (the pop-out revision's
#: Task 5b): a row's `choices` hold a look's words too (`choice_words`), and a `choice` command on the
#: wire (`SetChoice`) picks one -- a command, not a frame field. The build's later tasks add their
#: fields to 23 before it is released. A reader of 22 refuses 23 and 23 refuses 22, by name, for all three shapes.
#:
#: 24 (the rig readings build, 2026-11-21; its design §6, the PI's "Approve" and his answers to Q1
#: and Q2, for wl.works' attach and its *Out of cage* offer on `GET /health`):
#: `Telemetry.left_cage_at`, **the recorded departure as the instant it is**
#: (`welfare.Welfare.left_cage_wall_at`, an amended one's amended instant), read, never computed
#: from `out_of_cage_seconds`, `None` before a departure and for a cage-side session, and kept after
#: the return (`returned_at` says the animal is back), so `/health` publishes `out_since` from it;
#: and `Telemetry.nickname`, the animal's Nickname (`taskd.SessionSpec.nickname`, read at the open),
#: or `None`, which the console shows beside the animal ID and never sends on. **And on the idle
#: frame** `Idle.nicknames`, `(folder, Nickname)` for each offered animal that has one
#: (`service.Service._nicknames`), and `Stranded.demo`, whether a stranded session is a demo's,
#: wherever it was found, so `/health` never names a demo's animal or its departure. Nothing else
#: changed meaning. A reader of 23 refuses 24 and 24 refuses 23, by name, for all three shapes.
#: 25 (build E's Task 6, 2026-11-21, which took 24 on its branch and became 25 at its merge after the
#: rig readings build's 24; its design's §5.2 item 4, "the per-refresh reports feed
#: telemetry"): **what the display showed** (`Telemetry.display`, a `DisplayRow`): the refresh, the
#: surface format and whether it is the development window, as the run began on it; the refreshes it
#: showed late in the last trial and in the session; the reports its ring lost before a boundary read
#: them; and whether it is alive. `None` before any run. The build's later tasks add their fields to
#: 25 before it is released. A reader of 24 refuses 25 and 25 refuses 24, by name, for all three
#: shapes.
#: 26 (the sync box client, XC-460, 2026-12-03; its design §6, "The idle frame carries which box"):
#: `Idle.sync_box`, **which sync box this rig's sessions take their number from**: `"none"` (no
#: `--sync-box`: every real open refused), `"simulated"`, or the box's `HOST:PORT`
#: (`syncbox.Http.address`), so a page's New session dialog can say where the number comes from.
#: Nothing else changed meaning. The plan's call 5: the next number free at merge (`drawings` takes
#: 26 at its own merge, so whichever merges second renumbers). A reader of 25 refuses 26 and 26
#: refuses 25, by name, for all three shapes.
#: 27 (the setting drawings build, 2026-11-24; its design's §5.5, its plan's Call 1), which took 24
#: on its branch, became 26 after the rig readings build's 24 and build E's 25, and became 27 at its
#: merge after the sync box client's 26 (XC-460):
#: **the rig's answers to unsent drafts** (`Telemetry.judged`, each a `Judged`: whose draft and
#: which, the trial it was judged before, its state, the warnings it would give and clear, and the
#: sentence it would be refused with), each asker's latest on every frame, at most
#: `taskd.JUDGE_ASKERS`. And a `judge` on the command socket (`Judge`), **not a command**: no `by`,
#: no `cid`, never recorded, staged or fed. **And the run's description for the setting drawings**
#: (`Telemetry.drawings`; the plan's Task 6): names and structure, never values, made once as a run
#: starts (`taskd.Session.drawings`), on every frame -- Task 5's measured verdict, *every frame*
#: (docs/measurements/dev-machine/2026-11-24-drawings-size/) -- so a page that joins late has it.
#: A reader of 26 refuses 27 and 27 refuses 26, by name, for all three shapes.
#: 28 (the kiosk plan's Task 7, 2026-12-06; the kiosk design §5.2), which took 27 on its branch and
#: became 28 at its merge after the setting drawings' 27: `Idle.kiosk`, **the number of the kiosk
#: session open in this service**, or `None`: while one is open no session of one animal is, so the
#: service publishes idle frames, and this says the rig is not free. Nothing else changed meaning. A
#: reader of 27 refuses 28 and 28 refuses 27, by name, for all three shapes.
#: 29 (the kiosk plan's Task 18, 2026-12-10; the kiosk design §5.8): `Idle.kiosk_frame`, **what the
#: kiosk page shows** while a kiosk is open (`KioskFrame`: its lanes, who is at the kiosk, its faces
#: and swaps, its pause, its files behind, its assignments), and `Idle.kiosk_host`, whether this
#: service can open a kiosk at all. Nothing else changed meaning. A reader of 28 refuses 29 and 29
#: refuses 28, by name, for all three shapes. **The plan's Task 19 adds to 29 before it is released**
#: (unmerged, as build E added to 25): `KioskFrame.restarted_at`, `pauses`, `log_refused`,
#: `last_pause` and `last_resumed_at`, what `/health` reads, and `LaneRow.faulted` and
#: `pump_raised_ml`; and the fixes after the final review, 2026-12-12, `KioskFrame.earlier_unread` and
#: `uncalibrated`; and, 2026-12-13, `LaneRow.uncertain_ml`.
#: 30 (the session manifest's design, 2026-12-13; XC-356): `Idle.systems`, **which of the data
#: pipeline's systems the rig has**, and `Idle.systems_ticked`, which of them start ticked on the New
#: session dialog; and an open's `systems`, the ones ticked. Nothing else changed meaning. A reader of
#: 29 refuses 30 and 30 refuses 29, by name, for all three shapes.
#: 31 (the reward structure plan's Task 10, 2026-12-20; its design's §11, item 8, the PI's approval
#: of 2026-12-19), which took 30 on its branch and became 31 at its merge after the session
#: manifest's 30 (XC-356): `Telemetry.hand_sizes`, **the sizes a hand reward may name** (each a
#: `HandSize`: name, mL now, capped), which the page lists beside *give reward*; and on the wire a
#: `ManualReward`'s `size` (a command, not a frame: no schema of its own). Nothing else changed
#: meaning. **And since the plan's Task 11** (2026-12-20; its design's §8, item 10):
#: `Preflight.missing` and `missing_unit`, the sizes the run's task pays that the animal's limits
#: lack, which the page asks a person for; and on the wire an `AddSize`, the answer (a command).
#: **And since its Task 19** (2026-12-21; the PI's ruling R-E): `Preflight.added` (each an
#: `AddedRow`), the sizes people added, which the page offers to change by the same `AddSize`.
#: **And since its Task 13** (2026-12-20; its design's §5, §7 and §9): `Preflight.reward_sizes` and
#: `sizes` (each a `SizeRow`), whose sizes the run pays and each one's amount, maximum and cap, on
#: the start page; and `Telemetry.reward_sizes` and `task_amounts_changed_from`, the header's label.
#: **And since its Task 17** (2026-12-20; the token design's §9, item T4, and the PI's ruling of
#: 2026-12-20 on paying out): `Telemetry.tokens` (a `TokenState`: the run's balance, the tokens
#: held after it and the hand tokens waiting for the next), and on the wire a `HandTokens` and a
#: `PayOut` (commands). **And since its Task 18** (2026-12-20; the token design's §8 and item
#: T7): a `TokenState`'s `since_exchange` and `debt_trials`, the trials since the run's last
#: exchange and the debt warning while it stands, beside the balance.
#: `calibration-block` and `paradigms`, which took 30 and 27 on their branches, renumbered at
#: their merges (33 and 32, below); the plan's later tasks add their commands and fields under 31.
#: A reader of 30 refuses 31 and 31 refuses 30, by name, for all three shapes.
#: 32 (the paradigms build's Task 7, 2026-12-03; its design §5.8, its plan's Rulings 3 and 9),
#: which took 27 on its branch, then 30 after the kiosk's 28 and 29 (2026-12-13), and became 32 at
#: its merge after the reward structure's 31 (2026-12-23):
#: **a config picked at a run's start**. On the wire, `StartRun.config`, the config's name within
#: its task under the key `config`, absent for none -- a command, not a frame: no schema of its own.
#: In the frame, the pre-flight's offer, `Preflight.configs` (each a `ConfigRow`: name, title,
#: purpose, version and settings, and since Task 9 under the same number, **what the page shows each
#: setting by**, `ConfigRow.params`, a `ConfigSetting` each: the loaded task's label, unit, limits,
#: step, whole and percent for it, so the run's starting values show as the editor's rows before a
#: session's first run) and `Preflight.configs_unread` (a line for each config left out
#: and why); and **the offered tasks' declared names and titles**, `Telemetry.offered_titles` and
#: `Idle.offered_titles` (each `(file, name, title)`, `""` where undeclared), beside
#: `offered_tasks`, which a start still sends; and **the config a run that would go on from a
#: stopped one would preselect**, `Preflight.continues_config` (Task 8), the config that run
#: recorded. Nothing else changed meaning. A reader of 31 refuses 32 and 32 refuses 31, by name, for
#: all three shapes.
#: 33 (the eye-calibration block's Task 8, 2026-12-13; its design §10), which took 30 on its branch
#: and became 33 at its merge after the paradigms build's 32 (2026-12-23): `Telemetry.eye`, **the eye
#: maps and the calibration block** (`EyeFrame`: the map's version, net shift and how good each
#: eye's is, the eyes the tasks use, what is awaited, and the block's dots, fits, dots set aside,
#: time, rewards, mL and holds by key), or `None` in a session without gaze; and an `eye` command
#: (`EyeCommand`), a person's say in the block. Nothing else changed meaning. A reader of 32
#: refuses 33 and 33 refuses 32, by name, for all three shapes. Before it is released, the block's
#: Task 10 adds drift to both (the design's §8): `EyeFrame`'s `drift_*`, `shift_why`, `automatic`
#: and `rerun_suggested`, and the `eye` command's acts `shift` and `automatic`; and its Task 11 a
#: rerun of the dots in the middle of a task (the design's §9): `EyeFrame`'s `rerun` and the old and
#: new maps' `old_miss_*`, `new_miss_*`, `old_quality_*` and `new_quality_*`, and the `eye`
#: command's acts `rerun`, `use_new` and `keep_old`; and its Task 12 what the console's screens show
#: (the design's §10): `EyeFrame`'s `current`, `kind_*`, `affine_*`, `second_*`, `start_*`,
#: `per_dot_*`, `choices`, `settings`, `calibrated_at` and `log` (`EyeLogRow`), and a fourth shape,
#: `GazeNow` (`phase` `gaze`), where the eyes are now, sent beside the frames and never recorded.
#: 34 (the eye tracker's session, 2026-12-25; XC-958): `Telemetry.tracker` and `Idle.tracker`, **the
#: eye tracker as its `state` last said it, and what it asks of a person** (`TrackerFrame`), or `None`
#: where the service names none or the session is not told to it; and a `tracker` command
#: (`TrackerCommand`), a person's act on it; and `lamp_left`, the warning of an eye lamp left on by an
#: eye tracker that this service does not use. Nothing else changed meaning. A reader of 33 refuses 34
#: and 34 refuses 33, by name, for all shapes.
SCHEMA = 34

#: **The most choices a row carries as words** (`ParamRow.choices`; schema 23): a box shows a
#: categorical setting's choices as segments, and a frame is re-encoded at every trial boundary, so
#: a setting declaring more carries none, its box then a field. A display bound, as
#: `CONDITIONS_SHOWN` is, not a measurement.
CHOICES_LIMIT = 30


#: **The longest a choice's segment says it** before it says only what kind of look it is
#: (`choice_label`): a display bound, so three looks fit one box, not a measurement.
CHOICE_LABEL_LIMIT = 24


def choice_label(words: str, choices) -> str:
    """**What a choice is said by in short** (the console's segments, `web._choice_segments`; the
    changes feed and the moments, `taskd`): its words (`choice_words`), or -- where they run past
    `CHOICE_LABEL_LIMIT` -- what comes before their first ": ", the look's kind ("Ring" of
    "Ring: inner fix_act_hole, outer ..."), where that tells it from every other choice of the
    setting (`choices`, each by its words); else its words whole. Formatting, not derivation."""
    if len(words) <= CHOICE_LABEL_LIMIT or ": " not in words:
        return words
    kinds = [choice.partition(": ")[0] for choice in choices]
    kind = words.partition(": ")[0]
    return kind if kinds.count(kind) == 1 else words


def choice_words(choices) -> "dict[str, object] | None":
    """**A setting's declared choices by the words its box shows them by** (`ParamRow.choices`; the
    pop-out revision's Task 5b): each choice by its words, in the order declared -- a word as
    written, an appearance in the rig's words (`review.appearance_words`) -- which a box shows as
    segments and a `SetChoice` names, mapped back to the one declared choice it is
    (`taskd.Session._choice`). **`None` for a setting a box cannot pick from by words**: one with
    no choices or more than `CHOICES_LIMIT`; one with a choice that has no words (a number, a
    position); one whose every choice shows a color-set light, picked on its color card
    (`task.set_light`, `SetColor`); and one where two choices share their words, or a choice's
    words run past `TEXT_LIMIT`, since a pick could not name it. At load, between trials, or as a
    frame is made; never in a frame."""
    from wl_xcon.review import appearance_words
    from wl_xcon.task import set_light

    choices = tuple(choices or ())
    if not 0 < len(choices) <= CHOICES_LIMIT:
        return None
    if all(set_light(choice) is not None for choice in choices):
        return None
    found: dict[str, object] = {}
    for choice in choices:
        words = choice if isinstance(choice, str) else appearance_words(choice)
        if not words or len(words) > TEXT_LIMIT or words in found:
            return None
        found[words] = choice
    return found

#: **The longest command id a page may make** (`SetParameter.cid` and the other box commands';
#: schema 23): printable text of 1 to 64 characters, which a verdict echoes on every frame until it
#: applies, so it is bounded as a word is. An engineering default, not a measurement.
CID_LIMIT = 64

#: How many refusals a session keeps, per source, and therefore how many one
#: `Telemetry` frame can carry.
#:
#: **This is a bound on work an untrusted peer can cause, not a display preference.**
#: `Telemetry.refusals` was cumulative and uncapped, and `Telemetry.of` re-encodes the
#: whole of it at every trial boundary. The party that drives its growth is not the
#: operator: `ZmqLink.drain` appends one `Refused` per wire packet it cannot decode,
#: and any peer that can reach the REP socket can send those as fast as it likes. A
#: console built against a bumped `SCHEMA` does it by accident, every packet, forever
#: -- which is the realistic case, not an attack. Both the per-boundary encode and the
#: published PUB frame then grow linearly and without limit.
#:
#: 50, because the number has to clear what a person can plausibly do and stay far
#: under what a loop can. A refusal is a human act at heart -- a mistyped parameter
#: name, a volume above its ceiling -- and fifty of them in one session is already far
#: past the point where somebody would stop and look at the screen; the console shows
#: a handful of lines, so nothing an operator needs is among the ones dropped. At the
#: same time it keeps the frame small: measured on this branch (scratchpad probe, not
#: committed under `docs/measurements/` and not a claim about this system's latency,
#: jitter or throughput -- it is a byte count), one frame carrying the longest refusal
#: this code can produce is 231 bytes empty, 5,433 bytes at 50, 104,233 bytes at 1,000
#: and 1,040,233 bytes at 10,000, re-encoded every boundary.
#:
#: Nothing is lost silently: what falls off is counted in `Telemetry.refusals_dropped`
#: and `ZmqLink.refused_dropped`, and `cli.render` prints the count.
REFUSAL_HISTORY = 50

#: How many recent outcomes a `Telemetry` frame carries, oldest first: the browser
#: console's Runtime ticks (P4d-2b spec §4.1, "the last 60"). Capped for
#: `REFUSAL_HISTORY`'s reason -- a frame is re-encoded at every trial boundary -- and a
#: display bound, not a measurement.
RECENT_OUTCOMES = 60

#: How many recent control events -- a pause, a resume, a mark and its note, a
#: schedule, a cancellation, an applied setting -- a session keeps for its consoles'
#: changes feed, newest kept (P4d-2b spec §5.1). A display bound, capped for
#: `REFUSAL_HISTORY`'s reason; what falls off is counted in `Session.controls_dropped`
#: and the session record keeps every one (`record.CONTROLS`).
CONTROL_HISTORY = 50

#: How many conditions a card names that set or draw its setting (`ParamRow.conditions`; schema
#: 19), the rest counted (`ParamRow.more`): a factorial can make thousands, and a frame is
#: re-encoded at every trial boundary (the engine C3 plan's engineering review, M-5). An
#: engineering default, a display bound as `CONTROL_HISTORY` is, not a measurement.
CONDITIONS_SHOWN = 20


@dataclass(frozen=True, slots=True)
class Staged:
    """A parameter change that has been accepted and is not yet applied.

    **Published to every console, not only to whoever staged it** (S9a §8). With no
    write lock, the only thing between a queued change and an invisible parameter move
    at the next trial boundary is that everybody can see it queued.

    **Every row is genuinely pending, whatever `bounded` says** (PI, 2026-09-19).
    `Session._apply_staged` applies all of them at the top of the next pass, and the
    trial running now still uses the old value -- a welfare ceiling and an ordinary
    task parameter alike.

    `bounded` says which **vocabulary** the name belongs to, and nothing about when
    it lands:

    - `bounded=False` -- an ordinary task parameter, checked against the task's own
      `Param` declaration and written to `spec.values`.
    - `bounded=True` -- a welfare-bounded value such as `reward_correct`, checked
      against `bounds.Ceiling.maximum` and written onto the ceiling.

    It briefly meant something else, and a console must not go back to it:
    `Session.set` used to move a bounded value on the ceiling as the command was
    drained, so a `bounded=True` row was already live while this class called it
    staged. `cli.render` names the vocabulary on screen and says of both rows that
    they apply at the next trial. The behaviour, and the attribution bug that ended
    it, live at `taskd.Session.set` and `bounds.Bounds.validate`.

    `was` and `now` are a number, a categorical choice's word, or -- for a setting whose value is
    a whole position, which only code stages, a console sending numbers and words alone
    (`_setting`) -- the rig's words for that position, eccentricity and direction first with its
    (x, y) beside them (`review.position_words`; schema 18, XC-401). A console only shows them.

    **What kind of change it is, and what it will override** (schema 19; engine build C3's spec
    §6), from `taskd.Session.staged`, in the order offered. `kind` is `set`, a value a person
    staged; `hand_back`, a setting a person holds handed back, `was` the person's value and `now`
    the run's own where the run takes it back, else `None` (the conditions or the draw give it
    again); `range`, the numbers of the draw the open block uses changed live, `was` and `now` that
    draw before and after in the rig's words (`variation.words`); or `revert`, any of those a
    revert offers, all of one revert's rows staged together. `overrides` names the conditions of the
    run's plan that set or draw the setting, whose value the change will replace from the next
    trial (TSK-19), **before it applies**: empty for a ceiling and a hand-back, which override no
    condition, and before a run, when no plan is played. **For a person's range** (`kind`
    `range`) it names instead the blocks of the run's plan that draw from the draw it changes,
    which it reaches for the rest of the run (the engine C3 plan's science review, M-2); a
    revert's range names none.
    """

    name: str
    was: float | str | None
    now: float | str | None
    by: Actor
    bounded: bool
    kind: str = "set"
    overrides: tuple = ()
    #: **Whether it hands the setting back** (schema 19; fix round 1 of the C3 plan's Task 17): a
    #: hand-back a person sent and a revert's hand-back both end the person's hold, and a revert's
    #: carries `kind` `revert` and, where the run takes the setting back, a `now` that is a value,
    #: so neither field tells it from a revert's value that keeps the hold.
    hands_back: bool = False
    #: **Where a hand-back goes** (schema 19; fix round 1 of the C3 plan's Task 18, review minor
    #: 1): what takes the setting back in the open block as it is offered, `"conditions"`,
    #: `"draw"` or `"run"` -- the run's own value, which may be none, as the applied line says
    #: ("handed back to the run, which gives it no value") -- for every row whose `hands_back`
    #: is true; empty for any other.
    to: str = ""
    #: **The command id the page made for the change** (schema 23; the console interface design's
    #: goal 4: every outcome on its box), echoed from its command (`SetParameter.cid` and the other
    #: box commands'), so a page keys the verdict to the press that asked; `None` for a change sent
    #: with none, a revert's among them.
    cid: str | None = None
    #: **The warnings the change carries** (schema 23), each `code: detail` as the changes feed says
    #: it: what judging it newly warned of (`taskd.Session._laid_out`), accepted by whoever sent it.
    #: Empty where it warned of nothing.
    warnings: tuple = ()


@dataclass(frozen=True, slots=True)
class Refused:
    """A console's command that `Session.set` rejected: an undeclared name, one not
    live-editable, a value not among its choices or of the wrong type, one past its
    ceiling, or one outside its declared range that the load-time checks, widened to it,
    refuse (since XC-352's D2, 2026-10-11; until then any value outside it).

    **Part of S9a §8's live change feed, the same as `Staged`.** Before this field
    existed, `Session.refusals` was in-memory only -- a person who mistyped a
    parameter name got no feedback at all, and nothing on any console showed that a
    write to a welfare-bounded name had even been attempted. `why` is `str(Exceeded)`,
    already a complete sentence (see `Session.set`'s own messages), not a code a
    console would need the source to interpret.

    **And which press it answers** (schema 23; the console interface design's goal 4): `cid`, the
    command id the page made, echoed from the command refused (`taskd.Session._answering_for`),
    `None` for a refusal of a command sent with none, a transport's or a service's; and `value`,
    the value a `set` asked for, a number or a word, `None` for any other command and for a value
    that is neither.
    """

    name: str
    by: Actor | None
    why: str
    cid: str | None = None
    value: object = None


@dataclass(frozen=True, slots=True)
class PoolMember:
    """**One pairing of a pool, as the pairings grid ticks it** (schema 23; `ParamRow.members`; the
    console interface design's goal 7, the PI, "4 × 4 grid, add or remove"): `bit`, its number in
    the pool's value (`task.Pool.number`: 2 ** its place, 1 for the first); `odd` and `among`, the
    odd one's and the distractors' names -- a look's color-set hue, or a word as written, else its
    look in the rig's words; `odd_hex` and `among_hex`, each color's swatch on the sRGB standard,
    `#rrggbb`, approximate as every swatch is, empty where the standard cannot show it or the look
    shows no color-set light; and `on`, whether the pool's value holds it."""

    bit: int
    odd: str
    among: str
    odd_hex: str
    among_hex: str
    on: bool


@dataclass(frozen=True, slots=True)
class Applied:
    """**The change in force on a setting** (schema 23; `ParamRow.applied`; the console interface
    design's goal 4, "in force from trial N"): `trial`, the index of the first trial it applied to,
    as a frame's `trial_index` counts; `by`, who made it, as a person reads an actor (`Box`'s
    `NAME (box, unverified)`)."""

    trial: int
    by: str


#: **The section a reward setting's row sits in** (`ParamRow.section`; the reward structure plan's
#: Task 8, its design's §6, §7 and §9): each setting of the run's task's reward declaration
#: (`declarations.is_reward_setting`) -- a size's multiple, amount, form, groups, gap and delay, a
#: rule's N, K, T or list -- at the value in force, which a person sets between trials through
#: `Session.set` (`SetParameter`, a number or a word as `_setting` carries one) and which applies at
#: the next boundary. Not bounded: its checks are `sizes.check_setting`'s, never a ceiling's.
REWARD_SETTINGS = "Reward settings"


@dataclass(frozen=True, slots=True)
class ParamRow:
    """One settable value, as the browser console's parameter pane shows it (P4d-2b
    spec §3: "the parameter row is generated from it").

    From `taskd.Session.parameters`: a task `Param` with its current value, a reward setting of
    the run's task's reward declaration in force (section `REWARD_SETTINGS`), or a
    welfare ceiling (`bounded=True`) over `[0, maximum]`. `value` is `None` when the
    task declares a parameter nobody set -- a console prints *unset*, never `0` --
    and may be a string for a categorical one.

    **A whole position** (schema 18, XC-401): a setting whose value is a `task.Polar`, or an
    (x, y) pair where its choices declare it a position -- which only code puts there, a console
    sending numbers and words alone (`_setting`) -- carries it in `position`, the rig's words for
    it, and `value` is `None`.

    **Where its value comes from** (schema 19; engine build C3's spec §6: "each setting's card
    says where its value comes from ... and which conditions set or draw it"), read as the run in
    progress plays its open block: `source`, `conditions`, `draw` and `numbers`, below. Between
    runs, and for a ceiling, there is none.
    """

    name: str
    unit: str
    low: float | None
    high: float | None
    value: float | str | None
    bounded: bool
    #: The value, when it is a whole position, **eccentricity and direction first with its (x, y)
    #: beside them** (the PI, 2026-10-19, "Polar first, x-y allowed"): `27.236° at 45° · (x, y)
    #: (20, 20)`, the review report's words (`review.position_words`), made by the rig so that no
    #: console converts a position or formats one its own way; what is converted to a thousandth,
    #: what the value holds to six significant figures. `None` for every other value.
    position: str | None = None
    #: **Where the value comes from in the open block** (schema 19), in the order a trial's values
    #: are built (engine spec §17.1): `"person"` where a person holds it, over all the rest;
    #: `"staircase"` where the open block's staircase steps it (`task.Staircase`; the pop-out
    #: search build, 2026-11-07), over the rest but a person's value; `"pool"` where the task's
    #: pool of pairings gives it, one of its two looks (`task.Pool`; the same build), likewise;
    #: `"conditions"` first where
    #: every condition of the open block draws it from its own range,
    #: which wins over the block's and the task's draw; `"draw"` where the open block draws it, by
    #: its own draw or the task's, as written, or `"range"` where a person changed that draw's
    #: range live (the engine C3 plan's science review, I-4); `"conditions"` where the open
    #: block's conditions set it, each a value or its own range; else `"run"`, a value the
    #: run was given, or `"task"`, the task's start -- the run start row's two `layers`. `None`
    #: where nothing gives it, for a ceiling, and between runs.
    source: str | None = None
    #: **Every condition of the run's plan that sets or draws it** (schema 19; TSK-19), by name, in
    #: the plan's order: what a person's value replaces from the next trial until it is handed
    #: back. Empty where none does, for a ceiling, and between runs. At most `CONDITIONS_SHOWN`,
    #: the first in the plan's order (the engine C3 plan's engineering review, M-5).
    conditions: tuple = ()
    #: **The open block's draw of it, in the rig's words** (schema 19; `variation.words`), a range
    #: changed live included, a direction's from 0 to 360, and none where every condition of the
    #: block draws it from its own range, which wins over any draw of it: what a hand-back gives it
    #: back to, so said while a person holds it too. `None` where the open block draws it by neither
    #: its own draw nor the task's.
    draw: str | None = None
    #: **That draw's numbers a person may change live** (schema 19; `variation.LIVE_NUMBERS`), by
    #: name, the range a console may send back (`SetRange`). `None` where none may be: no draw in
    #: force, a weighted set or a prepared list (XC-443), a setting declared not live, or one
    #: placing a direction, whose range is not changed live in engine build C3 (XC-445).
    numbers: dict | None = None
    #: **How many more conditions set or draw it** than `conditions` names (schema 19; the engine
    #: C3 plan's engineering review, M-5): 0 where it names them all.
    more: int = 0
    #: **Whether the card offers the drawn side** (schema 22; the console settings design's §3, the
    #: PI, 2026-11-16: "every timing setting gets the switch on its card"): `"drawn"` on a live
    #: setting in seconds while a run goes, or one of numbers the task or a block of its plans
    #: draws (the drawings' try-out revision, Ruling 4; `taskd.Session._drawable`), whose card is
    #: *fixed* or *drawn* (`SetForm`);
    #: **`"scaled"` on a live size setting** (`task.size_settings`; the design's §5), whose card is
    #: *fixed* or *scaled* by a factor; `None` on every other card, a ceiling's, and between runs.
    switch: str | None = None
    #: **The shape in force, for the card's drawn side** (schema 22): a person's draw (`by`
    #: `"person"`, `source` `"form"`) or the open block's own or the task's (`"block"`, `"task"`),
    #: a range changed live included, as `{"shape", "numbers", "values", "weights", "by"}` -- one
    #: of `task.SHAPES`, its numbers by the names a card sends back, a list's values and weights
    #: as lists (`variation.shaped`). `None` where the setting is fixed, where every condition of
    #: the block draws it from its own range, and for a direction.
    shape: dict | None = None
    #: **The histogram and hazard of that draw** (schema 22; the console settings design's §3):
    #: `{"edges", "density", "hazard"}` (`variation.profile`) wherever `shape` is not `None` -- a
    #: range's bins' ends (one more than `density`) or a list's values (as many), each bin's share
    #: of the draws, and its hazard as a multiple of the first's. Arithmetic of the declared
    #: distribution, not a measurement; built between trials, cached by distribution.
    profile: dict | None = None
    #: **Why each limit it declares stands** (schema 22; the console settings design's §4: "each
    #: card says why for any limit that stays, in one line"): `{"low": reason, "high": reason}`,
    #: each `task.limit_reason`'s -- a standard reason or the task's own line -- or `None` for a
    #: side with no bound or a bound the task gives no reason for. `None` where it declares no
    #: bound, has choices, or is a ceiling.
    why: dict | None = None
    #: **What it gives each object, in degrees, at its own place** (schema 22; the console settings
    #: design's §5: "the card shows the radius in degrees it gives at each object's eccentricity"):
    #: the rig's words for each distinct eccentricity the open placement draws it at, three at
    #: most, then "and N more" -- an object window's ratio as `radius 1.5° at 8° out, every
    #: object`, a size scaled by eccentricity as `2.4° at 8° out` -- made by the rig
    #: (`taskd.Session.parameters`), so no console computes a size. `None` for every other card,
    #: a fixed size's among them, and between runs.
    gives: str | None = None
    #: **A color setting's card** (schema 22; the console settings design's §6: "you select a set,
    #: and then you have hue options from the set, then you have salience options for each hue"),
    #: for a setting whose every choice shows a color-set light (`task.color_choices`), made by the
    #: rig (`taskd.Session.parameters`): `{"sets", "set", "hue", "approximate", "saturation",
    #: "luminance"}` -- `sets` each set its choices show by name, `{"apex", "luminance_cd_m2",
    #: "design", "hues"}`, each hue the choices offer `{"xy", "srgb"}`, its chromaticity as the set
    #: writes it and its swatch on the sRGB standard (`photometry.srgb_hex`), `approximate` always
    #: true since no swatch is the rig's measured panel; `set` and `hue` the run's value's, `None`
    #: where the pool draws it; and the two levels of its light, `saturation` `{"setting",
    #: "value", "cd_m2"}` and `luminance` `{"setting", "value", "cd_m2", "set_wide"}` -- the
    #: setting a person types it by (`None` where the task file writes a number), its value in that
    #: setting's own unit, the light's macaque luminance in cd/m², and, the luminance's alone,
    #: `set_wide`: true where its setting is the set's luminance, which moves every light of the set
    #: that reads it, not this light's fraction (the card says so). `None` for every other card.
    color: dict | None = None
    #: **The value in the rig's words, where it is an appearance or a color** (schema 22; XC-420,
    #: closed by the console settings build): `review.appearance_words`, `value` then `None`, as
    #: `position` is for a whole position; `None` for every other value.
    words: str | None = None
    #: **The section of the Task parameters tab it sits in** (schema 22; the console settings design's
    #: §7: "The task file names it"): `task.section_of` -- the task file's (`Param.section`, `/`
    #: making a subsection), else Timing for a setting in seconds, else Other; a ceiling's is
    #: `task.CEILINGS`. Empty for a row made by hand, which a console shows under Other.
    section: str = ""
    #: **Whether it differs from the task's start** (schema 22; the design's §7: each header counts
    #: "how many differ"): true where a person holds it or gave its form, where a range a person
    #: gave is in force, or where the run was given a value other than the task's (`source`
    #: `"person"`, `"form"`, `"range"` or `"run"`). False for a ceiling and between runs.
    changed: bool = False
    #: **Whether its box takes whole numbers only** (schema 23; the console interface design's goal
    #: 6, the PI: "for necessary whole numbers ... there should not be a decimal option"): the
    #: task's `Param.whole`. False for a ceiling.
    whole: bool = False
    #: **How far one press of its -/+ moves it** (schema 23; `task.step_of`): the step it declares,
    #: else 1 for a whole setting, else its unit's (`task.UNIT_STEPS`), else 0.01; a ceiling's its
    #: unit's.
    step: float = 0.01
    #: **Its choices as words** (schema 23; `choice_words`): a categorical setting's choices, each a
    #: word as written or, since the pop-out revision's Task 5b, a look in the rig's words, which a
    #: box shows as segments and sends back as they are (`SetChoice`), at most `CHOICES_LIMIT`;
    #: empty for a setting of numbers, one whose choices are positions, one whose every choice is a
    #: color-set light (a color's are its card's, `color`), and one declaring more.
    choices: tuple = ()
    #: **The task's start for it** (schema 23; `Param.start`): a number or a word, `None` where it
    #: declares none, or one that is neither (a look, a position).
    start: object = None
    #: **Its plain name and its one sentence** (schema 23; the design's goal 5, the PI: "Plain name,
    #: code name small"): `Param.label` and `Param.help`, empty where the task gives none, the box
    #: then showing its name alone.
    label: str = ""
    help: str = ""
    #: **The group whose box holds it** (schema 23; `task.Group`, the design's goal 8), by its
    #: title, `None` for a setting in a box of its own; the group's box sits in the section its
    #: settings share (`section`; the load refuses a group across two, `bad-group`).
    group: str | None = None
    #: **Whether its box shows it ×100 with `%`** (schema 23; `Param.percent`): a fraction alone.
    percent: bool = False
    #: **The pool's pairings as data, on the pool's own setting** (schema 23; `task.Pool`; the
    #: design's goal 7): one `PoolMember` for each pairing, in the pool's declared order, `on`
    #: where the setting's value holds it; `None` on every other row.
    members: tuple | None = None
    #: **The change in force on it** (schema 23): an `Applied` -- the trial it took effect at, and
    #: who made it -- for a setting a person's change of the run in progress gave, the last to
    #: apply; `None` where none has, and between runs.
    applied: Applied | None = None
    #: **The warnings the change in force carried** (schema 23), as its staged row's (`Staged
    #: .warnings`), so its box can say *in force, with a warning*; empty where it carried none.
    warned: tuple = ()

    @classmethod
    def of(cls, name: str, unit: str, low: float | None, high: float | None, value: object,
           bounded: bool, choices=(), source: str | None = None, conditions=(),
           draw: str | None = None, numbers: dict | None = None, switch: str | None = None,
           shape: dict | None = None, profile: dict | None = None,
           why: dict | None = None, gives: str | None = None,
           color: dict | None = None, section: str = "", changed: bool = False,
           whole: bool = False, step: float = 0.01, start: object = None, label: str = "",
           help: str = "", group: str | None = None, percent: bool = False,
           members: tuple | None = None, applied: Applied | None = None,
           warned: tuple = ()) -> "ParamRow":
        """One row from `Session.parameters`' shape, `choices` the setting's own: a value that
        is a whole position (`review.position_words`: a `Polar`, or a pair where `choices`
        declare one) as its words in `position` -- a pair's eccentricity the true visual angle
        `atan(√(tan²x + tan²y))` and its direction `atan2(tan y, tan x)` from 0° to 360°, none at
        eccentricity 0 (`geometry.shown_polar`; the PI, 2026-10-30), a `Polar`'s (x, y) by
        `geometry.polar_deg`; what is converted shown to a thousandth, and what the value holds
        to six significant figures (`:g`), so
        `Polar(8.123456789, 45)` reads `8.12346°`; a position holding an infinity or a NaN is
        said to be no position, as written. Any other value as it is. Where it comes from
        (`source`, `conditions`, `draw`, `numbers`; schema 19) as given, the conditions cut to the
        first `CONDITIONS_SHOWN` and the rest counted (`more`). **A value that is an appearance
        or a color** in the rig's words (`words`, `review.appearance_words`; XC-420), `value`
        `None`: msgpack carries no declaration, and no console reads one.

        **What its box needs** (schema 23) as given, but `choices`, which become the row's words
        where a box can pick from them by words (`choice_words`), else none, and `start`, kept
        where it is a finite number or a word, else `None`."""
        from wl_xcon.review import appearance_words, position_words

        named = tuple(conditions)
        shown = named[:CONDITIONS_SHOWN]
        more = len(named) - len(shown)
        words = position_words(value, choices)
        looks = appearance_words(value)
        box = dict(
            whole=whole, step=step, start=_scalar(start), label=label, help=help, group=group,
            percent=percent, members=None if members is None else tuple(members), applied=applied,
            warned=tuple(warned), choices=tuple(choice_words(choices) or ()))
        if looks is not None:
            return cls(name, unit, low, high, None, bounded, None, source, shown, draw,
                       numbers, more, switch, shape, profile, why, gives, color, looks,
                       section, changed, **box)
        if words is None:
            return cls(name, unit, low, high, value, bounded, None, source, shown, draw,
                       numbers, more, switch, shape, profile, why, gives, color, None, section,
                       changed, **box)
        return cls(name, unit, low, high, None, bounded, words, source, shown, draw, numbers,
                   more, switch, shape, profile, why, gives, color, None, section, changed,
                   **box)


def _scalar(value: object) -> object:
    """`value` where a frame carries it as it is -- a finite number that is not a `bool`, or a word
    -- else `None` (`ParamRow.start`, `Refused.value`; schema 23)."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:
        return None


@dataclass(frozen=True, slots=True)
class ScheduledStop:
    """The scheduled stop a session holds (P4d-2b spec §5.1), as a console shows it:
    from `taskd.Session.scheduled_stop`.

    `kind` is `clock`, `trials` or `fluid`. `target` is when it falls due: an instant
    on the session's anchored clock, the trial count it stops at, or mL this session.
    `said` is its words -- *at 14:30*, *after trial 48*, *after 5 mL this session*
    -- the same the feed and the stop reason use, so a console shows the rig's
    sentence rather than composing its own."""

    kind: str
    target: float
    by: Actor
    said: str


@dataclass(frozen=True, slots=True)
class HandSize:
    """**One size the hand reward may name, with its amount now** (`Telemetry.hand_sizes`; schema
    30; the reward structure's §11, item 8): its name, the mL a press of it pays (`sizes.now`, held
    to its maximum) and whether its maximum cut it. The page lists each beside *give reward*, one
    tap away. What a press pays is the rig's at the press, never this row's."""

    name: str
    ml: float
    capped: bool


@dataclass(frozen=True, slots=True)
class TokenState:
    """**A run's tokens as the console's controls show them** (`Telemetry.tokens`; schema 31; the
    token economy design's §9, the reward structure plan's Task 17): `balance`, the open run's bank
    (signed, as debt may take it below zero), `None` outside a run; `held`, the tokens a run that
    ended holds for a person's *pay out held tokens* (the PI, 2026-12-20), 0 for none; and `waiting`,
    the hand tokens a person gave between runs, net, which the next run takes as it starts. The page
    offers *give* and *take* beside it while a run of a task declaring tokens is open or between runs
    after one, and the pay-out while the balance or the held tokens are above zero. Shown, never
    acted on: what a press does is the rig's at the press.

    **And, during a run** (the plan's Task 18): `since_exchange`, the trials since its last exchange
    (`tokens.Bank.since_exchange`), and `debt_trials`, the trials in a row its balance has ended at
    or below zero once the debt warning stands (`tokens.Bank.debt_trials`, item T7), else `None`;
    both `None` outside a run."""

    balance: int | None
    held: int
    waiting: int
    since_exchange: int | None = None
    debt_trials: int | None = None


@dataclass(frozen=True, slots=True)
class AddedRow:
    """**A size a person added to the animal's limits, as the start page offers it to change**
    (`Preflight.added`; schema 31; the PI's ruling R-E, 2026-12-21: "done on the console, where the
    size was added"): its name, and its starting value and maximum in its unit as the limits hold
    them now. The change is an `AddSize` naming it, which `sizes.ask` checks and saves."""

    name: str
    value: float
    maximum: float
    unit: str


@dataclass(frozen=True, slots=True)
class SizeRow:
    """**One size the run about to start pays, as its start page lists it** (`Preflight.sizes`;
    schema 31; the reward structure's §5, §7 and §9, its plan's Task 13): its name; the mL it pays
    (`ml`, what its first trial's table holds at the run's starting values, capped and, at a
    kiosk's calibration, rounded down to `doses`, else `None`); its maximum in the animal's limits
    in its `unit`; whether that maximum caps it, and the amount asked before the cap
    (`uncapped_ml`); a linked size's `base` and `multiple`; and, for a linked size, its own value in
    the animal's limits, which this task does not use (`unused`, `None` where it has none). Shown,
    never acted on: what a trial pays is its own table's."""

    name: str
    ml: float
    maximum: float
    unit: str
    capped: bool
    uncapped_ml: float
    doses: "int | None"
    base: "str | None" = None
    multiple: "float | None" = None
    unused: "float | None" = None


@dataclass(frozen=True, slots=True)
class Control:
    """One recent control event for a console's changes feed (P4d-2b spec §5.1):
    from `taskd.Session.controls`. `kind` is `stop`, `pause`, `resume`, `mark`,
    `note`, `schedule`, `cancel`, `scheduled_stop`, `set` (a staged setting applied),
    `reward` (a manual reward, given while paused), `end` (a `wlx taskd` session ended by a
    person, its animal's return awaited), `clear` (a condition's debt cleared by a
    person), `drum` (drumming switched by a trainer), `training` (a training setting
    switched by a trainer), `next_block` and `back_block` (the run moved on a block, or back
    one, by a person) and `block` (the plan moving to another block on its rule or its time;
    engine build C2b), `hand_back` (a setting a person held handed back), `range` (a drawn
    range changed live) and `revert` (each change of a revert; engine build C3) -- each of
    `set`, `hand_back`, `range` and `revert` applied, or said dropped as a run ends before it
    applies -- `suggestion` (the rig's suggestion of a move under a confirmed progression, or its
    withdrawal as its bar stops holding) and `decline` (a person's hold of one; the pop-out
    search build, 2026-11-07), `withdrawn` (a waiting change taken back by a person, each setting
    of the act; the console interface rework, which the change log records as a `withdrawn` row),
    `display` (a display that failed: the trial it ended `FAULT`, a layout too large for its slot
    among them, or the screen between trials it could not show; build E's Task 6), `size` (a reward
    size a person added between runs, saved beside the animal's limits; the reward structure's item
    10), or `warning` (a
    warning said as it happens, since the PI's rulings on XC-352, 2026-10-11);
    `by` is who sent it, `None` for a mark's stamp, whose sender arrives with its note;
    `at` is on the session's anchored clock; `said` is the sentence after the kind.
    The session record (`record.CONTROLS`) keeps every one but a `warning`, a `suggestion` and a
    `decline`, which reach this feed through `taskd.Session._feed`: a suggestion and a hold are
    the change log's (`record.KINDS`), a withdrawal is said here alone, and a warning is kept
    elsewhere by its kind: a pause the allocation
    cannot mark is accepted into `warnings.jsonl`; a resume's, for a damaged `warnings.jsonl`
    row, is kept in the `session resumed` row of `welfare_notes.jsonl`. This feed keeps the last
    `CONTROL_HISTORY`."""

    kind: str
    by: Actor | None
    at: float
    said: str


@dataclass(frozen=True, slots=True)
class MomentRow:
    """**One moment of the run in progress a revert can go back to** (schema 19; engine build C3's
    spec §8; the PI, 2026-10-07, TSK-43, "Yes, with revert"): from `taskd.Session.moments`.
    `change` is the change id a console sends back (`Revert`), 0 for the run's start; `at`, when
    it was kept, on the session's anchored clock; `said`, the act in the changes feed's words, or
    "the run's start"; `changes`, what a revert to it would change, from what the run will hold
    once all offered applies, in the changes feed's words, empty where it would change nothing
    (`taskd.Session._preview`; the engine C3 plan's science review, M-1: a preview before one tap
    restores many settings)."""

    change: int
    at: float
    said: str
    changes: tuple = ()


@dataclass(frozen=True, slots=True)
class Suggestion:
    """**What the rig suggests** under a confirmed progression (schema 20; `Telemetry.suggestion`;
    the PI, 2026-11-07, "Rig suggests, trainer confirms"), from `taskd.Session.suggestion`:
    `change`, the id of its `suggested` change row, which a person's answer names (`NextBlock`,
    `BackBlock` or `Decline`'s `suggestion`); its `move`, `"up"` or `"back"`; the stage it was
    judged in (`block`) and the stage it suggests (`to`); and its bar as it reads at this
    boundary, `correct` of the last `of` answers right, and whether every one was at the stage's
    hardest step (`at_hardest`). The row records the numbers it was made on; these move with each
    answer while it stands. **Or to widen the task's pool of pairings** (`Telemetry.widen`; the
    pop-out search build's Task 5): `move` `"widen"`, in the stage `block`, `to` `None`, by the
    bar to move up, which it shares; the trainer answers it with a `SetParameter` of the pool's
    setting holding more pairings, which names no suggestion, or holds with `Decline`."""

    change: int
    move: str
    block: str
    to: str | None
    correct: int
    of: int
    at_hardest: bool


@dataclass(frozen=True, slots=True)
class PreflightItem:
    """One pre-flight item (P4d-2b spec §6.2): its name as a person acknowledges it,
    `pass`, `unknown` or `fail`, and the sentence saying why."""

    name: str
    result: str
    said: str


@dataclass(frozen=True, slots=True)
class Preflight:
    """The pre-flight of a run about to start (spec §6.3: "the run about to start
    carries its pre-flight results"): its task file, and its items in order. **And its plan**
    (schema 17; engine build C2b): the plan it was taken for, `None` for the plain run, and the
    plans its task declares, in order, which the page's picker offers -- known only once the
    task is loaded, which the pre-flight does."""

    task: str
    items: tuple
    plan: str | None = None
    plans: tuple = ()
    #: **Where the run would start** (the pop-out search build's Task 6; its design §3.5 and §3.6:
    #: "the trainer picks" the stage, the staircase's level and the pairings at the run's start,
    #: "with yesterday's end shown"): the block of `plan` it was taken for, `None` for the first;
    #: the plan's blocks, each a `StageRow`, in order, for the page's stage picker; the task's pool
    #: of pairings (`PoolRow`), or `None`; the previous session's end, in words, or `None`; and,
    #: for a resumed session's first run, what the run would go on from, in words, or `None`.
    start_block: str | None = None
    stages: tuple = ()
    pool: "PoolRow | None" = None
    previous: str | None = None
    continues: str | None = None
    #: **The sizes the run's task pays that the animal's limits lack** (schema 31; the reward
    #: structure's §8, item 10), by name, in the declaration's order, which the page asks a person
    #: for (`AddSize`), in `missing_unit`, the unit the session pays in: mL on a chair rig until
    #: the Rust engine (the plan's Call 3), doses on a kiosk. None where every size has a maximum.
    missing: tuple = ()
    missing_unit: str = "mL"
    #: **The sizes people added to the animal's limits** (schema 31; the PI's ruling R-E,
    #: 2026-12-21), each an `AddedRow` at the value and maximum in force, which the page offers to
    #: change where they were added; none where none was added, and on a kiosk lane (XC-805).
    added: tuple = ()
    #: **Whose sizes the run pays, and each one** (schema 31; the reward structure's §5, its plan's
    #: Task 13): its task's reward declaration's kind, `"animal"` or `"task"` (`None` where the task
    #: did not load), which the start page says as "Reward sizes: the animal's (from <animal>'s
    #: limits)" or "Reward sizes: set by the task"; and each size its first trial's table holds, a
    #: `SizeRow`, in the declaration's order -- none where that table could not be built, which
    #: the task checks or `reward sizes` item says why.
    reward_sizes: "str | None" = None
    sizes: tuple = ()
    #: **The task's configs, for the run's start** (schema 32; the paradigms build's Task 7; its
    #: design §5.8): each config in `<library>/tasks/<the loaded task's declared name>/` that the
    #: rig would start a run from, a `ConfigRow`, sorted by file (`library.offered_configs`), and a
    #: line for each it left out, saying why, which the page shows under its select. **Never an
    #: item**, so nothing here fails a run. `()` for a task that declares no name or did not load.
    configs: tuple = ()
    configs_unread: tuple = ()
    #: **The config the run it would go on from recorded** (schema 32; the paradigms build's Task 8;
    #: its design §5.8's call), by its name, for the page to preselect beside `continues`; `None`
    #: where it would go on from nothing, or from a run that recorded no config (`Session.
    #: continues_config`). Shown, never applied: a start names its own config.
    continues_config: str | None = None


@dataclass(frozen=True, slots=True)
class ConfigRow:
    """**One config the run's start offers** (schema 32; the paradigms build's Task 7): its name
    within its task, which a start sends (`StartRun.config`), its title and purpose as its file
    declares them, its version (`library.config_version`), and its settings, each name to the
    starting value the page puts into the run's values when it is picked."""

    name: str
    title: str
    purpose: str
    version: str
    settings: dict
    #: **What the page shows each of its settings by** (schema 32; the paradigms build's Task 9):
    #: one `ConfigSetting` per setting it sets that the task declares, in its settings' order, from
    #: the task the offer was loaded from (`Service._start_offers`), so the run's starting values
    #: show by label and unit in the editor's own field before the session's first run, when the
    #: frame carries none of the task's settings. `()` where none is known.
    params: tuple = ()


@dataclass(frozen=True, slots=True)
class ConfigSetting:
    """**A config's setting as the page shows it** (schema 32; the paradigms build's Task 9): its
    name, and the task's label, unit, limits (`None` for an open side), step, and whether it is
    whole or a percent -- what the editor's field (`web._field`) and its limits (`web._limits`) are
    drawn from, read from the task's `Param` (`task.step_of` for the step)."""

    name: str
    label: str = ""
    unit: str = ""
    low: float | None = None
    high: float | None = None
    step: float = 0.01
    whole: bool = False
    percent: bool = False


@dataclass(frozen=True, slots=True)
class StageRow:
    """**One block a run may start at** (the pop-out search build's Task 6): its name, and its
    staircase (`task.Staircase`), where it has one -- the setting it steps, its levels easiest
    first, the level it would start at as an index into them, and whether its task declares that
    level (`Staircase.start`), which a run's value then does not move; otherwise the run's value
    of the setting picks it, nearest."""

    name: str
    setting: str | None = None
    levels: tuple = ()
    start: int | None = None
    declared: bool = False


@dataclass(frozen=True, slots=True)
class PoolRow:
    """**The task's pool of pairings, for the run's start** (`task.Pool`; the pop-out search
    build's Task 6): the setting that holds it, each pairing in words in the pool's declared order
    -- the n-th, counted from 0, worth 2 ** n in the setting's value -- and the value the run would
    start with."""

    setting: str
    pairings: tuple
    start: object = None


@dataclass(frozen=True, slots=True)
class StaircaseRow:
    """**The open stage's staircase, for the trainer's panel** (schema 20; the pop-out search
    build's Task 7; its design §3.5: "the staircase's level and its lock"), from
    `taskd.Session.staircase`: the setting it steps (`task.Staircase`), its levels easiest first,
    the level it is at as an index into them -- before the block's first trial, the one it will
    start at -- whether a person holds the setting (`held`), whose value then gives each trial
    while the staircase waits where it stopped, and its rule: `down` right answers in a row step it
    a level harder, `up` wrong ones in a row a level easier; and its hardest step in the
    trainer's words (`task.Staircase.hardest`; the build's review, M7), empty where the task gives
    none (schema 20 carries it: it was added before 20 was released)."""

    setting: str
    levels: tuple
    level: int
    held: bool
    down: int
    up: int
    hardest: str = ""


@dataclass(frozen=True, slots=True)
class EyeDot:
    """**One dot of the calibration block** (schema 33; `EyeFrame.dots`): its place in degrees,
    each eye's good holds there, the holds it needs, and why it is closed, `""` while worked
    (`calblock.DotState`)."""

    x: float
    y: float
    left: int
    right: int
    need: int
    closed: str


@dataclass(frozen=True, slots=True)
class TrackerFrame:
    """**The eye tracker, for the console** (schema 34; `xgaze.Tracker.frame`): what its `state` last
    said, **each lamp `on`, `off` or `not known`** -- not known whenever it does not answer -- and what
    a person is asked."""

    #: Which tracker: `simulated`, or its address.
    name: str
    #: Whether its last `state` was answered, and why not.
    answers: bool
    silent_why: str
    #: The session it holds, "" for none or not known; and how far ours is (`xgaze.Visit.phase`).
    session: str
    phase: str
    #: `fixed`, `free`, `unknown`, `no animal`, or `not known`.
    head: str
    eye_lamp: str
    level_w_m2: float | None
    behavior_lamps: str
    behavior_video: str
    #: A lamp's state is not known, or it is lit with no permission to be (`eyelamp`); and a release
    #: has gone unproved for so long that the box's plug is to be pulled.
    may_be_on: bool
    pull_plug: bool
    #: The port on the rig where a release and an End go without waiting for a trial
    #: (`xgazelink.Listener`), 0 for none; and the count a "fixed" gives back
    #: (`TrackerCommand.confirmed`).
    release_port: int
    changes: int
    #: **Each session that nobody has closed**, with its animal and since when, a sentence each: a sign that
    #: stands for as long as it is so (`xgaze.Tracker.standing`; the PI, 2026-12-25).
    standing: tuple[str, ...]
    #: A `close` that the tracker refused, in its own words, "" for none; and whether a person may close
    #: that session without marking it finished (`xgaze.Tracker.close_unfinished`).
    close_refused: str
    may_close_unfinished: bool
    #: The refusal or the question, in words; and which: "" for none, `choose` the head's state again
    #: after a refused opening, `head`, how it is in the open session, or `still`, whether it is still
    #: fixed, after a restart of `wlx taskd`; and in how many seconds the eye lamp is told to go dark
    #: because nobody has said (`eyelamp.Permission.unasked_s`), `None` where that is not so.
    said: str
    question: str
    dark_in_s: float | None
    #: What is wrong on the console's own side of it, a sentence each: the page shows them as alerts.
    faults: tuple[str, ...]
    may_fix: bool
    may_free: bool
    may_go_without: bool
    may_release: bool
    eyes_back: bool
    #: The count check must pass before the head can be chosen again.
    must_check: bool
    #: The count check: "", `running`, `passed`, `failed` or `stopped`, why, and for how long.
    check: str
    check_why: str
    check_s: float | None
    #: How long a trial has waited for an eye, and the eyes a person may start again or go on with.
    waited_s: float | None
    doubted: tuple[str, ...]
    not_looked_for: str
    warnings: tuple[str, ...]
    warning_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EyeFrame:
    """**The eye maps and the calibration block, for the console** (schema 33; the eye-calibration
    block's design §10; `taskd.Session.eye_frame`), read at each trial boundary: the map in force's
    `version`, each eye's net shift since it was put in force (degrees) and what it was called
    (`quality_*`: `good`, `fair`, `poor`, `not judged` or `no map`); `used`, the eyes the tasks use
    (`both`, `left`, `right` or `none`); `awaiting`, what the block waits for, `""` for nothing,
    `"key"` while only the calibration key can accept a dot (there is no map yet) and `"choice"`
    while a poor result waits for a person's choice; and the block's own, empty outside one: its
    dots, each eye's fit's miss in degrees (`None` without one), the dots set aside, its seconds,
    rewards and mL, and the holds a person's key accepted. **Drift** (the design's §8; `drift`),
    in any run: each eye's and the position in use's median offset over the last central fixations
    (`drift_left`, `drift_right`, `drift_used`; `None` without one), how many are in and of how many
    (`drift_count`, `drift_over`), whether the position in use is past the warning
    (`drift_warning`), whether the running task's trials give a central fixation at all
    (`drift_measured`: false is "drift not measured"); why the shift's button is gray, `""` where it
    can be pressed (`shift_why`); whether automatic correction is on (`automatic`); and whether a
    net shift has passed the limit at which a rerun of the dots is suggested (`rerun_suggested`).
    **A rerun of the dots in the middle of a task** (the design's §9; `taskd.Session._step_aside`):
    `rerun`, `""` with none, `"running"` while its dots are shown (the block's own fields then its),
    and `"awaiting"` once it is over and its new map waits for `use_new` or `keep_old`; and **the
    old map and the new side by side**, each scored on the rerun's holds, the old with its shift:
    each eye's miss in degrees (`old_miss_*`, `new_miss_*`, `None` without a map or a score) and
    what it is called (`old_quality_*`, `new_quality_*`, `""` with no rerun). **For the console's
    screens** (the design's §10; the block's Task 12): the dot up now (`current`, `None` with none);
    each eye's kind of map in use (`kind_*`, `"affine"`, `"second_order"` or `""`) and both kinds'
    scores (`affine_*`, `second_*`, `None` where that kind cannot be judged); its first score in
    this block (`start_*`); each dot's miss under the map in use and where that map puts the gaze
    there, `(x, y, miss, gaze x, gaze y)` in degrees (`per_dot_*`); while a poor result waits, its four choices, each `(choice, eyes the tasks would
    use, what it would do)`, the eyes `""` where they are decided after it (`choices`); the block's
    and drift's settings as they stand, `(name, value)` pairs (`settings`); when the map in force
    was made by the block or a rerun, on the session's anchored clock (`calibrated_at`, `None`
    before); and the last `EYE_LOG_ROWS` corrections, newest first (`log`, `EyeLogRow`s). Between
    trials only."""

    version: int
    shift_left: tuple[float, float]
    shift_right: tuple[float, float]
    quality_left: str
    quality_right: str
    used: str
    awaiting: str
    dots: tuple[EyeDot, ...] = ()
    miss_left: float | None = None
    miss_right: float | None = None
    set_aside: int = 0
    seconds: float = 0.0
    rewards: int = 0
    ml: float = 0.0
    by_key: int = 0
    drift_left: "tuple[float, float] | None" = None
    drift_right: "tuple[float, float] | None" = None
    drift_used: "tuple[float, float] | None" = None
    drift_count: int = 0
    drift_over: int = 10
    drift_warning: bool = False
    drift_measured: bool = False
    shift_why: str = ""
    automatic: bool = False
    rerun_suggested: bool = False
    rerun: str = ""
    old_miss_left: float | None = None
    old_miss_right: float | None = None
    new_miss_left: float | None = None
    new_miss_right: float | None = None
    old_quality_left: str = ""
    old_quality_right: str = ""
    new_quality_left: str = ""
    new_quality_right: str = ""
    current: "tuple[float, float] | None" = None
    kind_left: str = ""
    kind_right: str = ""
    affine_left: float | None = None
    affine_right: float | None = None
    second_left: float | None = None
    second_right: float | None = None
    start_left: float | None = None
    start_right: float | None = None
    per_dot_left: tuple = ()
    per_dot_right: tuple = ()
    choices: tuple = ()
    settings: tuple = ()
    calibrated_at: float | None = None
    log: tuple = ()


#: **The rows of the drift strip's correction log a frame carries**, newest first (`EyeFrame.log`):
#: a display bound, as `RECENT_OUTCOMES` is, not a measurement. Every row is in `eye_maps.jsonl`.
EYE_LOG_ROWS = 12


@dataclass(frozen=True, slots=True)
class EyeLogRow:
    """**One row of the drift strip's correction log** (schema 33; the eye-calibration block's
    design §8 and §10, "the log"; `EyeFrame.log`): when (the session's anchored clock), the trial it
    followed (`None` before any), what was done (`"shift"`, `"calibrated"`, `"automatic on"`,
    `"automatic off"`), each eye's offset in degrees (`None` for an eye not moved, or a row that
    moves none), who in the page's words (`"rig, automatic"` for automatic correction), and the map's
    version before and after, the same where nothing changed. The record keeps all of them
    (`eye_maps.jsonl`); a frame carries the last `EYE_LOG_ROWS`."""

    at: float
    trial: int | None
    what: str
    left: "tuple[float, float] | None"
    right: "tuple[float, float] | None"
    by: str
    was: int
    now: int


@dataclass(frozen=True, slots=True)
class DisplayRow:
    """**What the display showed, for the console** (schema 25; build E's Task 6;
    `taskd.Session.display_state`), read at each trial boundary, never in a frame: the display's
    refresh (millihertz), the surface format in use and whether it is the development window
    ("development: not timing-valid"), from its mode as the run began on it; the refreshes it showed
    late (`shm.LATE`: the frame before repeated, never an idle one) in the last trial and in the
    session; the reports its ring wrote over before the boundary read them, in the last trial and in
    the session, so a count lost never reads as none late; the frames it never took (`missed`: not
    taken `display.CATCH_UP` refreshes past the first, so the trial went on without them; build E's
    whole-build review, I1), in the last trial and in the session; and whether it is alive now. The
    screen log that keeps every report is build F's."""

    refresh_mhz: int
    format: str
    development: bool
    late_last_trial: int
    late_session: int
    unread_last_trial: int
    unread_session: int
    missed_last_trial: int
    missed_session: int
    alive: bool


@dataclass(frozen=True, slots=True)
class Bars:
    """**The open stage's last answers, and its bar to move up, for the trainer's panel** (schema
    20; the pop-out search build's Task 7; its design §3.4, "the last 50", and §3.5, "the last 50
    trials' percent correct and errors by kind"), from `taskd.Session.bars`, under a confirmed
    progression (`task.ByCriterion.confirm`). **The last answers shown**, the stage's, each trial's
    first (the PI, "First answer only"), eased ones included: `correct` of the last `of` right, in
    a window `window` long (as long as the bar to move back's, 0 where there is none); the wrong
    ones among them by outcome (`wrong`); and the trials **left out** of them, which moved no
    staircase -- no fixation, an early saccade, any whose stimulus never appeared -- by outcome, a
    hang as `"hang"`, since the answer before the first of them (`left_out`; the design's §3.4:
    "left out of the 50 and shown beside it"). **They start afresh only as the stage opens** (the
    build's final fixes, on Task 7's report): a hold and a change of the pool start the bars' own
    windows afresh, whose numbers a suggestion carries, never these. **Toward moving up** (and
    widening the pool), the bar's own window of the answers given at the stage's hardest step,
    none a person's change eased: `up_correct` of `up_of`, in a window `up_window` long (the
    stage's criterion's, 0 where it has none), afresh as its stage opens, as the pool changes and as
    a person holds a move up or a widening. And the proportion each bar is met at, the criterion's
    (`up_at`) and the fall-back's, under which the rig suggests moving back (`back_at`), each `None`
    where there is none."""

    correct: int
    of: int
    window: int
    wrong: dict
    left_out: dict
    up_correct: int
    up_of: int
    up_window: int
    up_at: float | None
    back_at: float | None


@dataclass(frozen=True, slots=True)
class Pooled:
    """**The task's pool of pairings now, for the trainer's panel** (`task.Pool`; schema 20; the
    pop-out search build's Task 7), from `taskd.Session.pooled`: the setting that holds it, each
    pairing in words in the pool's declared order -- the n-th, counted from 0, worth 2 ** n in the
    setting's value, so a console widening it sends the value now plus the numbers of the pairings
    added -- and the setting's value now."""

    setting: str
    pairings: tuple
    value: object = None


@dataclass(frozen=True, slots=True)
class GroupRow:
    """**A group of settings that share one box and one Apply** (schema 23; `Telemetry.groups`;
    `task.Group`; the console interface design's goal 8, the PI: "One box after Timing"), from
    `taskd.Session.groups`: `name`, the box's title; `settings`, the names it holds, in the order
    the group declares them; `sentence`, the one its box reads as, a `{name}` place for each of its
    settings (`string.Formatter`'s), or `None` where it declares none; and `section`, the one its
    settings share (`check`'s `bad-group`), where its box sits. Its Apply sends one `ApplyMany`."""

    name: str
    settings: tuple
    sentence: str | None
    section: str


@dataclass(frozen=True, slots=True)
class Question:
    """A far mark a console owes an answer on (P4d-2b spec §6.2): which mark, for which
    session, the instant it was typed as, `welfare`'s sentence, and the answers --
    `confirm` or `amend` for a departure, `confirm` or `re-type` for a return."""

    mark: str
    session_id: str
    at: float
    said: str
    answers: tuple


@dataclass(frozen=True, slots=True)
class WarningRow:
    """One warning on a frame (engine spec §19.2): its code and sentence (`detail`, as a
    `Finding`'s is), the session kinds it is acceptable in, and who accepted it and when --
    `None` for both on an idle frame, where it is one an open will ask to accept."""

    code: str
    detail: str
    accepted_in: tuple
    by: Actor | None
    at: float | None

    @classmethod
    def of(
        cls, code: str, detail: str, accepted_in, by: Actor | None, at: float | None
    ) -> "WarningRow":
        """One row for a frame, **a code longer than `TEXT_LIMIT` characters cut to that many
        plus "…", and a sentence longer than `NOTE_LIMIT` the same way**, as `_quoted` cuts a
        value. Nothing bounds a warning's sentence where it is made -- a task's
        `color-on-default` names every colored choice, and a record that will not load is
        quoted with what its loader said -- and a frame is re-encoded at every trial boundary.
        The record keeps every word (`warnings.jsonl`). Every sentence an open can accept today
        is within `NOTE_LIMIT` (the engine B plan, call 25), so an idle frame offers each whole,
        as the open's form must send it back: the longest, a calibration that will not load,
        quotes why cut in its middle to fit (`warnlist.of_unloaded`, since XC-352's E1), where
        the default calibration's, 270 characters, was the longest when counted on 2026-10-08."""
        return cls(cut(code, TEXT_LIMIT), cut(detail, NOTE_LIMIT), tuple(accepted_in), by, at)


@dataclass(frozen=True, slots=True)
class ShortfallRow:
    """One shortfall on a frame (engine spec §16.6; `scheduler.Shortfall`): trials of a condition's
    debt forgiven in a block, `because` its repeat limit was reached -- by the animal's failures
    (`possible_avoidance`) or with the rig's among them -- or a person cleared them (`by`), after
    trial `after_trial` of the run, or before its first (`None`)."""

    block: str
    condition: str
    trials: int
    because: str
    possible_avoidance: bool
    by: Actor | None
    after_trial: int | None


@dataclass(frozen=True, slots=True)
class ConditionRow:
    """One condition of the open block on a frame (`scheduler.ConditionReport`, its block the
    frame's; the PI, 2026-10-18): its trials, a trial and its drummed repeats one, and
    presentations; its right and wrong answers and the trials right first time; what it owes, its
    repeats, the trials moved past and whether its limit flagged it as possible avoidance; its
    drummed tries and the failed tries in a row of its trial being drummed now."""

    condition: str
    trials: int
    presentations: int
    right: int
    wrong: int
    right_first: int
    owed: int
    repeats: int
    moved_past: int
    possible_avoidance: bool
    drummed: int
    failing: int


@dataclass(frozen=True, slots=True)
class Stranded:
    """A session found under `--root` with a departure and no return (P4d-2b spec §6.1):
    its id, its animal, and the departure's instant -- `None`, with an empty subject,
    when its record has a line that is not a row and cannot be read. And whether a resume
    can be offered and, when not, why (XC-026 §8a item 4): `why` is empty for one that
    can, and otherwise the sentence the page shows."""

    session_id: str
    subject: str
    left_at: float | None
    resumable: bool = False
    why: str = ""
    #: **Found in a rig service's demo folder** (`--demo-root`; schema 21, XC-504): a stranded
    #: demo there holds up only another demo's open, never a real animal's
    #: (`service.Service.stranded_demos`), so a page says so and keeps *new session* live beside
    #: it. `False` for every session under `--root`, a demo service's own included, which holds up
    #: every open there, as any stranded session does.
    demo_folder: bool = False
    #: **A demo's, wherever it was found** (schema 24; the rig readings design §3, §6): its
    #: `config.json` carries `demo`, marked where `wlx taskd` marks each stranded demo it finds
    #: (`service._demos_marked`, `service._demo_folder_split`, `Service._resume`), under a demo
    #: service's `--root` as in a rig's demo folder; so `/health` never publishes a demo's animal or
    #: its departure. `False` for a real session's, a real one astray in the demo folder included.
    demo: bool = False


# --- the kiosk's page (the kiosk plan's Task 18; the kiosk design §5.8) ---------------------------

#: **A kiosk lane's states on the page** (`LaneRow.state`): the kiosk's lane states, and `no_lane`
#: for an enrolled animal with none, refused one or not yet confirmed.
LANE_STATES = ("running", "paused", "stopped", "no_lane")
#: **The device rows' states** (`DeviceRow.state`), as the pre-flight's dots are drawn.
DEVICE_STATES = ("pass", "fail", "untested")
#: **The tones of a kiosk event** (`KioskEvent.tone`): none, or the console's ok, warn and crit.
EVENT_TONES = ("", "ok", "warn", "crit")
#: **The most of each list a kiosk frame carries** (`KioskFrame`): a bound on one frame's size, not a
#: rule about a session; the session log keeps every row. Housekeeping, not a measurement.
KIOSK_LIST_LIMIT = 40
#: **The largest camera image a kiosk frame carries**, in bytes (`AtKiosk.image`): one larger is
#: left off and the page says so. Housekeeping, not a measurement: the simulated camera's frame is
#: 269 bytes (`identity.SYNTHETIC_FRAME`), and the hardware camera's size is not known
#: (`identity.HARDWARE_WAITS_FOR`).
KIOSK_IMAGE_LIMIT = 256 * 1024
#: **What a kiosk row says to staff of its own water figures** while the page cannot be built and they
#: could not be read (`kiosk.Kiosk.kept_frame`), after the lane's reason in `LaneRow.said`, joined by
#: ` · `: notes about the page, which `/health` leaves out (`health._lane_reason`; the Task 20
#: re-review 2, p2).
WATER_AS_LAST_SHOWN = "water as the last page showed it"
WATER_NOT_READ = "water not read, 0 is no figure"
CONSOLE_NOTES = (WATER_AS_LAST_SHOWN, WATER_NOT_READ)


@dataclass(frozen=True, slots=True)
class LaneRow:
    """**One animal's row on the kiosk page** (the kiosk design §5.8, "one row per animal"; its plan's
    Task 18): its ID and Nickname; today's water -- received while seen drinking, received as credited
    to it as the earner, earned, and its floor (`kiosk.Kiosk.day_figures`, `None` for a floor never
    read) -- its trials today and their percent correct, counted from its own trial lines' `lab_day`
    on disk (`None` before any trial today), its task and stage, its state (`LANE_STATES`), and when it
    was last confirmed (a wall instant, `None` before). **And** `said`, who paused or stopped its lane
    and when, or why it has none; `here`, whether it is confirmed at the kiosk now; and `behind`, the
    files of its own record that are behind (WEL-26, the plan's Task 15b; XC-662)."""

    animal: str
    nickname: str | None
    received_seen_ml: float
    received_credited_ml: float
    earned_ml: float
    floor_ml: float | None
    trials: int
    percent_correct: float | None
    task: str | None
    stage: str | None
    state: str
    last_seen: float | None
    said: str = ""
    here: bool = False
    behind: tuple = ()
    #: **Its lane was stopped by a fault**, not by a person or its own stop (the plan's Task 19):
    #: the animal can no longer earn water this session, and `/health` says so, `down`. **Or its lane
    #: ran before a restart and could not be rebuilt after it** (the final review, I3), with `state`
    #: `no_lane` and why in `said`.
    faulted: bool = False
    #: **What it drank today of doses the pump raised on** (the PI, 2026-12-11, asked in the UI:
    #: "Don't count it"): in neither received figure, shown apart.
    pump_raised_ml: float = 0.0
    #: **What it may have drunk today of doses a stop of `wlx taskd` left uncertain** (the kiosk
    #: design §5.5a; the PI, 2026-12-13): in neither received figure nor `pump_raised_ml`, shown
    #: apart.
    uncertain_ml: float = 0.0


@dataclass(frozen=True, slots=True)
class AtKiosk:
    """**Who is at the kiosk now** (the kiosk design §5.8): the confirmed animal, or `None`; its
    confidence (`None` for a staff assertion, which has none); its source, `camera` or
    `staff_asserted`; who asserted it, in words; and when the camera image was taken, a wall instant,
    or `None` for none. **And** what the reading saw (`identity.SEEN`, or `absent` while identity
    refuses), since when, the image itself (`image`, the camera's bytes as `Identity.frame()` gave
    them, taken outside the trial loop at a low rate, `None` for none or one past
    `KIOSK_IMAGE_LIMIT`), and whether staff may assert who is there (`enrolling`; `None` for an
    identity that takes no staff assertion)."""

    animal: str | None
    confidence: float | None
    source: str | None
    asserted_by: str | None
    image_at: float | None
    seen: str = "nobody"
    since: float | None = None
    image: bytes | None = None
    enrolling: bool | None = None


@dataclass(frozen=True, slots=True)
class FaceRow:
    """**One unknown face or swap** (the kiosk design §5.8): `unknown_face` or `swap`, when, the
    animal whose trial a swap ended and the animal confirmed during it, that trial's number, and the
    frame kept for it under `<sid>/kiosk/` (`None` with `said` saying why none was)."""

    kind: str
    at: float
    animal: str | None
    to: str | None
    trial: int | None
    frame: str | None
    said: str = ""


@dataclass(frozen=True, slots=True)
class Faces:
    """**The session's unknown faces and swaps** (the kiosk design §5.8, "counts and a list, each with
    its frame"): how many unknown faces, swaps, spells of several faces and staff assertions the
    session log holds, the frames kept and their bytes, and the newest rows first (`FaceRow`, at most
    `KIOSK_LIST_LIMIT`)."""

    unknown: int
    swaps: int
    several: int
    asserted: int
    frames_kept: int
    frame_bytes_kept: int
    rows: tuple = ()


@dataclass(frozen=True, slots=True)
class KioskEvent:
    """**One line of a kiosk list** -- recent at the kiosk, an unattributed dose, a dose drunk by
    another animal: when, its kind in a word, its tone (`EVENT_TONES`) and its words."""

    at: float
    kind: str
    tone: str
    said: str


@dataclass(frozen=True, slots=True)
class DeviceRow:
    """**One of the kiosk's devices** (camera, identity, touch panel, pump, reservoir, and the USB
    bridge of a kiosk that runs on one): its state (`DEVICE_STATES`), what it reads in a word or two,
    and why it faulted."""

    name: str
    state: str
    value: str
    why: str = ""


@dataclass(frozen=True, slots=True)
class BehindRow:
    """**A file of an animal's own record that is behind** (WEL-26 and the plan's Task 15b; XC-662):
    the animal, the file, how many rows it owes (`None` where not counted), and the sentence staff
    were warned with, which ends with the cause and the path."""

    animal: str
    file: str
    rows: int | None
    said: str


@dataclass(frozen=True, slots=True)
class HistoryRow:
    """**One row of an assignment's history** (`assignment.Change`): the version it left, when (ISO
    8601), who, in words, and what changed, in words."""

    version: int
    at: str
    by: str
    what: str


@dataclass(frozen=True, slots=True)
class AssignmentRow:
    """**One animal's standing assignment** (the kiosk design §5.1, §5.8): its version, whether a
    person approved it as it stands, who and when, its task, plan, stage and settings (`values`, each
    `(name, value)`, the value in words as the file holds it), a plain run's trials,
    the pre-flight items acknowledged, and its history, newest first; `said`, why there is none to
    show (no assignment yet, or a file that cannot be read)."""

    animal: str
    version: int | None
    approved: bool
    approved_by: str | None
    approved_at: str | None
    task: str | None
    plan: str | None
    start_block: str | None
    values: tuple
    trials: int | None
    acknowledged: tuple
    history: tuple = ()
    said: str = ""
    #: **Its version's pre-flight, as a lane's start would take it** (the Task 18 review, I3; the
    #: design §5.1: acknowledged at the approval, by name, as at a rig's start): each item
    #: (`KioskCheck`), the run's warnings by code and sentence, and what the pre-flight could not
    #: take, if anything (`checks_said`); the plans its task declares and the stages of its plan,
    #: for the page's editor.
    checks: tuple = ()
    run_warnings: tuple = ()
    checks_said: str = ""
    plans: tuple = ()
    stages: tuple = ()
    #: Its settings as JSON, each `(name, its value's JSON)`, for the page's editor, which sends
    #: them whole with the one it changes (the wire's edit replaces them whole); empty, and the
    #: page's settings not editable, where one is past `TEXT_LIMIT` (`values_whole` false).
    values_json: tuple = ()
    values_whole: bool = True
    #: **Its approved version's lane was refused at its start by its pre-flight** (the Task 18
    #: re-review, R3): an unknown item it does not acknowledge. The page offers its pre-flight and
    #: its approval again, so staff acknowledge it without an edit.
    reapprove: bool = False


@dataclass(frozen=True, slots=True)
class KioskCheck:
    """**One pre-flight item of an assignment's version** (the Task 18 review, I3): its name, as an
    approval acknowledges it, `pass`, `unknown` or `fail`, and its sentence."""

    name: str
    result: str
    said: str


#: Whose a warning on the kiosk page is when it is the kiosk's own, not a lane's: the name of its
#: shared folder, which no animal with a lane has (XC-683).
KIOSK_ITSELF = "kiosk"


@dataclass(frozen=True, slots=True)
class KioskWarning:
    """**A warning a lane's run accepted at its start** (its `warnings.jsonl`; the Task 13b review,
    I2), named by its animal: the warning's code and its sentence. **Or one of the kiosk's own, in
    force now and asked of nobody** (`KIOSK_ITSELF`; `warnlist.of_pump_calibration`)."""

    animal: str
    code: str
    detail: str


@dataclass(frozen=True, slots=True)
class KioskFrame:
    """**What the kiosk page shows** (the kiosk design §5.8; its plan's Task 18), carried on the idle
    frame while a kiosk session is open (`Idle.kiosk_frame`), built at a housekeeping pass, never in a
    trial (`kiosk.Kiosk.frame`). **Every figure is read from what the record is written from** (S9a
    §9): the session log's rows as written, the ledger's day figures, each lane's own trial lines on
    disk, its run's last frame; nothing is computed beside them.

    The session, its cage and group, the group's enrolled animals and the roster (empty: any enrolled
    face), when and by whom it opened, the lab day; the settings set at the open (`threshold`,
    `grace_s`, `manual_doses`, `pump_retry_s`, `finger_mm` as sent or `None`, `finger_width_mm` the
    width judged by, `frames` and `frame_bytes` the bounds) and a dose's mL from the calibration record
    (`ml_per_dose`, `None` with none); **the pause** -- `paused_for`, the sentence of the first fault
    still open, its source, since when, and `resume_at`, the instant a pump retry wait ends (`None`
    where nothing says when) -- and `held`, why a restarted kiosk is held; the devices; the lanes, one
    row an animal; who is at the kiosk; unknown faces and swaps; recent rows of the session log;
    doses nobody was seen drinking (`unattributed`) and doses drunk by another animal than earned them
    (`shared`); the files behind; each lane's accepted run warnings; each animal's standing
    assignment; and today's trials and water at this kiosk."""

    session_id: str
    cage: str
    group: str
    enrolled: tuple
    roster: tuple
    opened_at: float | None
    opened_by: str | None
    lab_day: str
    threshold: float
    grace_s: float
    manual_doses: int
    ml_per_dose: float | None
    pump_retry_s: float
    finger_mm: float | None
    finger_width_mm: float
    frames: int
    frame_bytes: int
    paused_for: str | None
    paused_source: str | None
    paused_since: float | None
    resume_at: float | None
    held: str | None
    devices: tuple
    lanes: tuple
    at_kiosk: AtKiosk
    faces: Faces
    recent: tuple
    unattributed: tuple
    shared: tuple
    behind: tuple
    warnings: tuple
    assignments: tuple
    trials_today: int
    water_today_ml: float
    #: **What `/health` reads** (the plan's Task 19; the field draft wl.works accepted on
    #: 2026-12-11): the latest restart no person has acknowledged, its instant, or `None`
    #: (`restart_acknowledged` rows; read from the log, so a process restarted again holds it);
    #: how many pauses the session log holds (`fault` rows with `pauses` true), so a pause that
    #: opened and cleared between two polls is still `down` once; and why the session log refused
    #: its last write, with its path, or `None` -- trials stop while it does. And the newest
    #: pause's sentence and the instant the kiosk resumed from it (`None` while it is open), which
    #: `/health` names for a pause that opened and cleared between two answers (the Task 19
    #: review, m6).
    restarted_at: float | None = None
    pauses: int = 0
    log_refused: str | None = None
    last_pause: str | None = None
    last_resumed_at: float | None = None
    #: **Why today's water and trials may be too low**, or `""` (the final review, I2): the day's
    #: earlier kiosk sessions on this host that could not be read, or not in full, in words.
    earlier_unread: str = ""
    #: **Why no dose has a volume at this kiosk**, or `None` where its pump calibration was read (the
    #: final review, I3): no lane opens and no reward is given, and `/health` is `down`.
    uncalibrated: str | None = None


#: **Each kiosk page class's fields by kind** (`_kiosk_out`, `_kiosk_in`): a word, a number, a
#: count, a flag, words, bytes, `?` for one that may be `None`, `*Class` for a tuple of them, or a
#: class for one.
_KIOSK_KINDS: dict = {}


def _kiosk_kinds() -> dict:
    """The kinds above, built once on first use (each class must exist first)."""
    if not _KIOSK_KINDS:
        _KIOSK_KINDS.update({
            LaneRow: {"animal": "str", "nickname": "str?", "received_seen_ml": "num",
                      "received_credited_ml": "num", "earned_ml": "num", "floor_ml": "num?",
                      "trials": "int", "percent_correct": "num?", "task": "str?", "stage": "str?",
                      "state": "str", "last_seen": "num?", "said": "str", "here": "bool",
                      "behind": "words", "faulted": "bool", "pump_raised_ml": "num",
                      "uncertain_ml": "num"},
            AtKiosk: {"animal": "str?", "confidence": "num?", "source": "str?",
                      "asserted_by": "str?", "image_at": "num?", "seen": "str", "since": "num?",
                      "image": "bytes?", "enrolling": "bool?"},
            FaceRow: {"kind": "str", "at": "num", "animal": "str?", "to": "str?", "trial": "int?",
                      "frame": "str?", "said": "str"},
            Faces: {"unknown": "int", "swaps": "int", "several": "int", "asserted": "int",
                    "frames_kept": "int", "frame_bytes_kept": "int", "rows": (FaceRow,)},
            KioskEvent: {"at": "num", "kind": "str", "tone": "str", "said": "str"},
            DeviceRow: {"name": "str", "state": "str", "value": "str", "why": "str"},
            BehindRow: {"animal": "str", "file": "str", "rows": "int?", "said": "str"},
            HistoryRow: {"version": "int", "at": "str", "by": "str", "what": "str"},
            AssignmentRow: {"animal": "str", "version": "int?", "approved": "bool",
                            "approved_by": "str?", "approved_at": "str?", "task": "str?",
                            "plan": "str?", "start_block": "str?", "values": "pairs",
                            "trials": "int?", "acknowledged": "words",
                            "history": (HistoryRow,), "said": "str", "checks": (KioskCheck,),
                            "run_warnings": "pairs", "checks_said": "str", "plans": "words",
                            "stages": "words", "values_json": "pairs", "values_whole": "bool",
                            "reapprove": "bool"},
            KioskCheck: {"name": "str", "result": "str", "said": "str"},
            KioskWarning: {"animal": "str", "code": "str", "detail": "str"},
            KioskFrame: {"session_id": "str", "cage": "str", "group": "str", "enrolled": "words",
                         "roster": "words", "opened_at": "num?", "opened_by": "str?",
                         "lab_day": "str", "threshold": "num", "grace_s": "num",
                         "manual_doses": "int", "ml_per_dose": "num?", "pump_retry_s": "num",
                         "finger_mm": "num?", "finger_width_mm": "num", "frames": "int",
                         "frame_bytes": "int", "paused_for": "str?", "paused_source": "str?",
                         "paused_since": "num?", "resume_at": "num?", "held": "str?",
                         "devices": (DeviceRow,), "lanes": (LaneRow,), "at_kiosk": AtKiosk,
                         "faces": Faces, "recent": (KioskEvent,), "unattributed": (KioskEvent,),
                         "shared": (KioskEvent,), "behind": (BehindRow,),
                         "warnings": (KioskWarning,), "assignments": (AssignmentRow,),
                         "trials_today": "int", "water_today_ml": "num",
                         "restarted_at": "num?", "pauses": "int", "log_refused": "str?",
                         "last_pause": "str?", "last_resumed_at": "num?",
                         "earlier_unread": "str", "uncalibrated": "str?"},
        })
    return _KIOSK_KINDS


def _kiosk_out(value: object) -> object:
    """A kiosk page class as plain fields, each nested one too (`encode`)."""
    kinds = _kiosk_kinds().get(type(value))
    if kinds is None:
        return value
    out = {}
    for name, kind in kinds.items():
        field_value = getattr(value, name)
        if isinstance(kind, tuple):
            out[name] = [_kiosk_out(item) for item in field_value]
        elif kind in ("words",):
            out[name] = list(field_value)
        elif kind == "pairs":
            out[name] = [[key, item] for key, item in field_value]
        else:
            out[name] = _kiosk_out(field_value)
    return out


def _kiosk_value(kind: str, value: object) -> object:
    """One field read back by its kind, or a malformed frame (`TypeError`)."""
    if kind.endswith("?"):
        if value is None:
            return None
        kind = kind[:-1]
    if kind == "str":
        return _word_of(value)
    if kind == "num":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise TypeError(f"a kiosk figure is a finite number, not {value!r}")
        return float(value)
    if kind == "int":
        return _whole(value)
    if kind == "bool":
        return _flag(value)
    if kind == "bytes":
        if not isinstance(value, bytes) or len(value) > KIOSK_IMAGE_LIMIT:
            raise TypeError("a kiosk image is bytes, at most KIOSK_IMAGE_LIMIT of them")
        return value
    if kind == "words":
        if not isinstance(value, list):
            raise TypeError(f"a kiosk list of words is a list, not {value!r}")
        return tuple(_word_of(item) for item in value)
    if kind == "pairs":
        if not isinstance(value, list):
            raise TypeError(f"a kiosk list of settings is a list, not {value!r}")
        pairs = []
        for item in value:
            if not isinstance(item, list) or len(item) != 2:
                raise TypeError(f"a kiosk setting is a name and its value, not {item!r}")
            pairs.append((_word_of(item[0]), _word_of(item[1])))
        return tuple(pairs)
    raise TypeError(f"no kiosk field kind {kind!r}")


def _kiosk_in(cls: type, data: object) -> object:
    """A kiosk page class rebuilt from its fields, every one checked (`decode`)."""
    if not isinstance(data, dict):
        raise TypeError(f"a {cls.__name__} is a map of its fields, not {data!r}")
    kinds = _kiosk_kinds()[cls]
    given = {}
    for name, kind in kinds.items():
        value = data[name]
        if isinstance(kind, tuple):
            if not isinstance(value, list) or len(value) > max(KIOSK_LIST_LIMIT, KIOSK_ANIMALS_LIMIT):
                raise TypeError(f"a kiosk frame's {name} is a list of at most "
                                f"{max(KIOSK_LIST_LIMIT, KIOSK_ANIMALS_LIMIT)}")
            given[name] = tuple(_kiosk_in(kind[0], item) for item in value)
        elif isinstance(kind, type):
            given[name] = _kiosk_in(kind, value)
        else:
            given[name] = _kiosk_value(kind, value)
    return cls(**given)


@dataclass(frozen=True, slots=True)
class Idle:
    """What `wlx taskd` publishes while no session is open (P4d-2b spec §6.1): **not a
    `Telemetry` with its fields empty**, since every one of those describes a session,
    and a console that promises never to guess at a fluid figure or a clock has none to
    show here (the b3a-1 plan, decision 8). The stranded sessions that keep a new one
    from opening, a question owed on a departure, the service's refusals with the
    link's, and what a console may open a session with."""

    schema: int
    #: Always `"idle"`: the field `decode` tells the two shapes apart by.
    phase: str
    #: The service's own anchored clock, as `Telemetry.wall_at` is a session's.
    wall_at: float
    stranded: tuple
    question: Question | None
    refusals: tuple
    refusals_dropped: int
    #: The animals under `--subjects` with a bounded config, by folder name.
    animals: tuple
    #: The task files under `--tasks`.
    offered_tasks: tuple
    #: **The last closed session's final frame** (schema 11; the b3a-2 final review, I2):
    #: the `closed` `Telemetry` it published as its return was recorded, read, never
    #: recomputed, so its supplement owed is that frame's -- and an unknown day stays
    #: `None` in it. Kept until the next session opens; `None` before any has closed,
    #: and after a session that ended without one (stopped at the terminal, or found
    #: stranded). The page's End tab renders it as it renders any closed frame.
    closed: Telemetry | None = None
    #: The warnings an open will ask to accept (schema 15), unaccepted: `WarningRow`s with no
    #: `by` or `at`.
    warnings: tuple = ()
    #: **Whether this service is a demo's**, `wlx taskd --demo` (schema 21; demo mode §3.7), so
    #: every page and `wlx console` says DEMO while no session is open too. `False` by default.
    demo: bool = False
    #: **Whether a demo can be opened here** (schema 21): the service has a gaze endpoint, the
    #: link's fourth (§3.8), and, on a rig service, a demo root of its own (the PI, 2026-11-14), so a
    #: page offers its demo choice only where one can open. `False` by default; demo mode's Task 4
    #: sets it (`Service.publish`).
    gaze: bool = False
    #: **What the service did itself while no session was open** (schema 22; the console settings
    #: build's Task 8): `Control` rows for the changes feed, newest last, at most
    #: `CONTROL_HISTORY` -- a new color saved as a set's proposed file (`define_color`), and a
    #: `warning` of how a panel shows the set with it (`service.Service._define_color`). Cleared as a
    #: session opens, as the idle refusals are. Empty by default.
    controls: tuple = ()
    #: **The offered animals' Nicknames** (schema 24; the rig readings design §4.2, §6): `(folder,
    #: Nickname)` for each of `animals` whose folder holds a Nickname that is used
    #: (`service.Service._nicknames`), in `animals`' order, so a page names each `ziggy (Ziggy
    #: Stardust)`. Read once per housekeeping pass, never in a trial; empty by default, and for an
    #: animal with none or with a file not used.
    nicknames: tuple = ()
    #: **Which sync box the rig's sessions take their number from** (schema 26; the sync box
    #: client's design §6): `"none"`, `"simulated"` or `"HOST:PORT"`, the service's
    #: `sync_box.address`. `"none"` by default, as a service named no box.
    sync_box: str = "none"
    #: **The kiosk session open in this service** (schema 28; the kiosk plan's Task 7): its number,
    #: or `None` while none is. A kiosk is not a session of one animal, so while it is open the
    #: service publishes idle frames, and this says no other session opens (`Service._open`).
    kiosk: str | None = None
    #: **What the kiosk page shows while a kiosk is open** (schema 29; the kiosk plan's Task 18):
    #: `KioskFrame`, built at the pass that publishes this frame, never in a trial; `None` while no
    #: kiosk is open, and for a demo kiosk's frames too, whose page is the console's demo screen.
    kiosk_frame: "KioskFrame | None" = None
    #: **Whether this service can open a kiosk** (schema 29): it was given a camera and a touch
    #: panel (`service.Service.identity`, `panel`), so its console is the kiosk page, with the
    #: kiosk's open form while none is open. `False` for a rig's service.
    kiosk_host: bool = False
    #: **The data pipeline's systems this rig has, and which start ticked** (schema 30; XC-356): the
    #: rig file's (`geometry.Rig.systems`), for the New session dialog. None on a demo service, whose
    #: sessions no system records.
    systems: tuple[str, ...] = ()
    systems_ticked: tuple[str, ...] = ()
    #: **The offered task files' declared names and titles** (schema 32; the paradigms build's
    #: Task 7): as `Telemetry.offered_titles`, beside `offered_tasks`. `()` by default.
    offered_titles: tuple = ()
    #: The eye tracker with no session open (schema 34; `TrackerFrame`), `None` where none is named.
    tracker: "TrackerFrame | None" = None
    #: **An eye lamp that this computer may have left on, with an eye tracker this service does not use**
    #: (schema 34; `xgaze.LEFT_LIT`): the warning, "" for none.
    lamp_left: str = ""

    @classmethod
    def of(
        cls,
        *,
        wall_at: float,
        stranded,
        question: Question | None,
        refusals,
        refusals_dropped: int,
        link,
        animals,
        offered_tasks,
        closed: Telemetry | None = None,
        warnings=(),
        demo: bool = False,
        gaze: bool = False,
        controls=(),
        nicknames=(),
        sync_box: str = "none",
        kiosk: str | None = None,
        kiosk_frame: "KioskFrame | None" = None,
        kiosk_host: bool = False,
        systems=(),
        systems_ticked=(),
        offered_titles=(),
        tracker: "TrackerFrame | None" = None,
        lamp_left: str = "",
    ) -> "Idle":
        """One idle frame: the service's refusals and the link's, capped at
        `REFUSAL_HISTORY` and counted, as `Telemetry.of` caps a session's; and the last
        closed session's summary, the warnings an open asks to accept, whether the service is a
        demo's and whether a demo can open here, the offered animals' Nicknames and which sync box
        the rig names, as given."""
        combined = tuple(refusals) + tuple(link.refused)
        kept = combined[-REFUSAL_HISTORY:]
        return cls(
            schema=SCHEMA,
            phase="idle",
            wall_at=wall_at,
            stranded=tuple(stranded),
            question=question,
            refusals=kept,
            refusals_dropped=link.refused_dropped + refusals_dropped + len(combined) - len(kept),
            animals=tuple(animals),
            offered_tasks=tuple(offered_tasks),
            closed=closed,
            warnings=tuple(warnings),
            demo=demo,
            gaze=gaze,
            controls=tuple(controls)[-CONTROL_HISTORY:],
            nicknames=tuple((folder, nickname) for folder, nickname in nicknames),
            sync_box=sync_box,
            kiosk=kiosk,
            kiosk_frame=kiosk_frame,
            kiosk_host=kiosk_host,
            systems=tuple(systems),
            systems_ticked=tuple(systems_ticked),
            offered_titles=tuple(tuple(row) for row in offered_titles),
            tracker=tracker,
            lamp_left=lamp_left,
        )


@dataclass(frozen=True, slots=True)
class Counts:
    """One level's outcome counts for the strip (session-levels spec §5): by outcome's
    wire string, as `Telemetry.outcomes`, and the trials that reached no outcome."""

    outcomes: dict
    hangs: int
    #: Of those, a drum's repeats and the right ones among them (schema 16; the PI, 2026-10-18):
    #: a trial and its drummed repeats are one trial, so the strip shows right first time beside
    #: right per presentation. 0 where nothing was drummed.
    drummed: int = 0
    right_drummed: int = 0


@dataclass(frozen=True, slots=True)
class Performance:
    """The strip's four levels (session-levels spec §5 and §6), from
    `taskd.Session.performance`: read from the session's `levels.Levels` and its run's
    tally, never recomputed here.

    `task`, `run` and `block` and their names are `None` while no run goes: between
    runs, awaiting the return, closed. `block`, `block_in_session` and `block_type`
    are also `None` in a run before its first trial and between its blocks: a block
    opens with its first trial (the session-levels plan, ruling 1)."""

    session: Counts
    task: Counts | None
    run: Counts | None
    block: Counts | None
    #: The run's task by name (`levels.task_name`), and how many runs of it so far.
    task_name: str | None
    runs_of_task: int | None
    #: The run in progress's `run_in_session`.
    run_in_session: int | None
    #: The open block's `block_in_session` and its block type.
    block_in_session: int | None
    block_type: str | None


@dataclass(frozen=True, slots=True)
class Telemetry:
    """What a session tells its consoles, once per trial boundary.

    **Every field is read from the object the record is written from.** None is
    recomputed here, because a console-only number cannot be in the record, cannot be
    checked, and will eventually be read off a screen into a paper (S9a §9).
    """

    schema: int
    session_id: str
    subject: str
    trial_index: int
    #: `None` before a session's first run (schema 10).
    block: str | None
    #: Empty until the session has stopped (mirrors `taskd.Session.stopped_because`).
    stopped_because: str
    #: Why the session stopped, as a kind rather than a sentence: `completed`,
    #: `operator`, `limit` or `fault`, and `None` while it runs. `stopped_because`
    #: keeps the sentence; this exists because telling a pump fault from a clean
    #: finish by parsing that sentence would be fragile, and P4d-2b's `/health`
    #: verdict needs the difference (P4d-2a spec §6).
    stop_kind: str | None
    #: `running` while the loop runs -- including the frame that announces its stop
    #: -- then `awaiting_return` while a rig session's out-of-cage clock is still
    #: open, then `closed` once the return is recorded. A cage-side session never
    #: leaves `running` on the wire: its last word is its stop frame.
    phase: str
    #: `welfare.session_total()` -- this session's reconciled contribution to today.
    #:
    #: **Welfare-load-bearing, and not only informational** (PI, 2026-09-20). A
    #: reward volume of zero is *allowed* -- pausing reward without ending a session
    #: -- and the PI allowed it **because it is visible**: this field going `0.00`
    #: is how an operator sees that a correctly-working animal is being paid
    #: nothing. Reporting it is the condition of that ruling, so a change that
    #: stopped publishing it, or a pane that stopped showing it, would turn a
    #: permitted operation into a silent one. S8 §5.2c.
    #:
    #: **And zero may be the design working** (PI, 2026-09-20): a trial may have a
    #: reward period that pays an on-screen *token* rather than fluid, converting to
    #: fluid later. So this reading `0.00` is not a fault signal and must not be
    #: treated as one; `shortfall_ml` is the field that still says what is owed.
    fluid_session_ml: float
    #: `welfare.total_today()`. `None` when the day's prior total is unknown, never a
    #: confident `0.0`.
    fluid_today_ml: float | None
    #: `welfare.shortfall()`. `None` for the same reason as `fluid_today_ml` -- a
    #: shortfall against an unmeasured day is not a number, it is a guess.
    #:
    #: The other half of the zero-reward ruling above: with the volume at zero this
    #: keeps reporting the whole floor as owed, so the supplement figure stays
    #: correct and the animal is topped up afterwards.
    shortfall_ml: float | None
    #: `welfare.out_of_cage_seconds(wall_now)` -- **the clock the session's one
    #: duration ceiling is read against** (PI, 2026-09-19), read on the wall like the
    #: ceiling (P4d-2a spec §10) so that the console's number and the ceiling's are the
    #: same number. It was frame-derived for the same reason until then.
    #: `None` for a cage-side session, which declared it has no duration bound
    #: (`welfare.Deployment`); never `0.0`, which would read as a clock not started.
    out_of_cage_seconds: float | None
    #: `welfare.chair_seconds(wall_now)` -- restraint, **recorded and bounding nothing**
    #: since 2026-09-19. Still shown because an operator wants to know how long an
    #: animal has been in the chair; it is simply not what ends the session.
    #:
    #: **`None`, never `0.0`, for `RIG_CHAIRED` and `CAGE_SIDE`** (PI, 2026-09-20).
    #: A chaired-but-unfixed animal *is* restrained and simply has no head-fixation
    #: marks, so a zero here would report a measurement nothing took -- the
    #: `shortfall()`-answering-zero-for-an-unmeasured-day failure, on the restraint
    #: clock. `deployment` below is how a console says which of the two reasons it
    #: is.
    chair_seconds: float | None
    #: `(session.ended_wall_at or wall_now) - session.opened_wall_at` -- the PI's
    #: second clock (P4d-2a spec §10 item 3), asked for beside out-of-cage and kept
    #: apart from it: "there should also be a in-session clock that is tracked
    #: seperately." **`None` before `open()`**, never `0.0`, for the reason every
    #: other absent clock on this frame is `None` -- a session that has not yet
    #: opened has no in-session interval to report, and `0.0` would say it has one
    #: that just started. **It bounds nothing** -- ruled "only shown and
    #: recorded" -- so `welfare` never sees `opened_wall_at`/`ended_wall_at` and no
    #: `must_stop`/`approaching_limit` reads it.
    in_session_seconds: float | None
    #: `session.spec.deployment.value` -- which of `welfare.Deployment`'s three kinds
    #: this session declared. On the wire rather than inferred from which fields are
    #: `None`, because `cli.render` promises to name a field per line and derive
    #: nothing, and because two kinds share one `None`.
    deployment: str
    #: `welfare.approaching_limit(wall_now)` -- the sentence the session would use as
    #: the out-of-cage ceiling comes into view (PI, 2026-09-20), or `None` while there
    #: is nothing to say. Read rather than recomputed, so the console's warning and
    #: the session's are the same statement and cannot drift.
    duration_warning: str | None
    #: Keyed by the outcome's wire string (`Outcome.value`), not the enum member --
    #: this dict is what a msgpack-encoded message will carry.
    outcomes: dict
    hangs: int
    #: `{condition: scheduler.owed(condition)}` for every condition of the open block, in the
    #: block's order, zero included (schema 16; engine spec §16.6).
    owed: dict
    #: Every change accepted but not yet applied, from `session.staged` -- see
    #: `Staged`, whose `bounded` flag says which vocabulary the name belongs to, not
    #: when it lands. Every row lands at the next trial boundary. Since schema 19 a hand-back, a
    #: live range and a revert's changes too, in the order offered, each with its kind and the
    #: conditions it will override.
    staged: tuple
    #: The most recent `REFUSAL_HISTORY` refusals, oldest first, from
    #: `session.refusals` (itself capped) and `session.link.refused` -- see
    #: `Refused`. Cumulative
    #: like `outcomes` rather than cleared each boundary, because a refusal is a
    #: resolved event and not a pending one, so there is no "applied" for it to
    #: disappear at -- but **capped**, because the peer that drives its growth is
    #: not necessarily the operator. See `REFUSAL_HISTORY`.
    refusals: tuple
    #: How many refusals happened that are **not** in `refusals`, because they fell
    #: off the far end of `REFUSAL_HISTORY`. Zero for any session nobody flooded.
    #: Present so that a cap cannot be mistaken for a quiet session: a console that
    #: showed fifty refusals and said nothing about the four hundred before them
    #: would be the silent-drop failure this field exists to prevent.
    refusals_dropped: int
    #: `session.task`: the run in progress or the last one; `None` before a session's
    #: first run (schema 10). S9a §3's configuration information (P4d-2b spec §3).
    task: str | None
    #: `session.spec.allocation`. Empty is the provisional allocation (`cli`).
    allocation: str
    #: `session.spec.bounds_config`: the bounded config's file. Empty when nobody
    #: named one, which a console says rather than filling in.
    bounds_config: str
    #: `session.parameters`, as `ParamRow`s: the task's declarations, its reward settings
    #: (`REWARD_SETTINGS`; the reward structure plan's Task 8), then the welfare
    #: ceilings a console may stage (P4d-2b spec §3); since schema 19 each with where its value
    #: comes from in the open block and the conditions that set or draw it.
    params: tuple
    #: The day's fluid floor, `welfare.bounds.minima[DAILY_FLUID].value` -- what
    #: `fluid_today_ml` is read against. `Welfare` refuses a config without one, so it
    #: is never `None`.
    floor_ml: float
    #: The ceiling the out-of-cage clock runs against, `ceilings[OUT_OF_CAGE].value`
    #: -- the number `welfare.must_stop` compares with, not the maximum. `None`
    #: cage-side, where `Welfare` refuses a config that declares one.
    out_of_cage_limit_s: float | None
    #: **The frame's own instant**: the one `session.wall_now()` reading this frame
    #: was built at, POSIX seconds on the session's anchored clock -- the instant
    #: `out_of_cage_seconds`, `chair_seconds`, `in_session_seconds` and
    #: `duration_warning` describe (ledger Ruling 1, 2026-09-27). On the wire so a
    #: console ages a frame by its own steady clock from the frame's arrival, and
    #: never subtracts its host clock from a session instant, which parts from the
    #: session's anchor by any step of the host clock since the session began.
    wall_at: float
    #: `welfare.last_delivery_wall_at`: the instant the last reward was commanded,
    #: kept once the pump returns -- POSIX seconds on the session's anchored clock,
    #: or `None` before the first, never `0.0` (P4d-2b spec §4.1). A console reads it
    #: against `wall_at`, the same clock, never against its own.
    last_reward_at: float | None
    #: `session.recent_outcomes`: the last `RECENT_OUTCOMES` outcome strings, oldest
    #: first, exactly as `trials.jsonl` records them, `hang` included.
    recent_outcomes: tuple
    #: `session.paused_at`: when a console paused the session, on the session's
    #: anchored clock, or `None` while trials run (P4d-2b spec §5.1). A session that
    #: ended while paused keeps it; `stop_kind` says it ended.
    paused_at: float | None
    #: `session.scheduled_stop` as a `ScheduledStop`, or `None` when nothing is
    #: scheduled.
    scheduled_stop: ScheduledStop | None
    #: `session.controls` as `Control` rows, oldest first: the last
    #: `CONTROL_HISTORY` control events, for the changes feed.
    controls: tuple
    #: How many control events are **not** in `controls`, having fallen off the far
    #: end -- zero for a session nobody controlled much, and never a quiet cap.
    controls_dropped: int
    #: `session.spec.geometry.view`: "direct" or "stereoscope" (direct-view spec §3).
    #: Shown all session, because nothing senses which is in place and the operator's
    #: pick is the residual risk.
    view: str
    #: `session.spec.geometry.half_ipd_cm`: the animal's half-IPD, in cm, that the
    #: stereoscope's field was built for, from its settings file (PI, 2026-09-29).
    #: `None` in direct view, which has none.
    half_ipd_cm: float | None
    #: `session.run_index`: the run in progress or the last one; `None` before any
    #: (P4d-2b spec §6.3), never 0.
    run_index: int | None
    #: `session.service`: a frame from `wlx taskd`, whose stream a run's stop does not
    #: end (the b3a-1 plan, decision 9).
    service: bool
    #: `session.preflight`: the run about to start's, or `None`.
    preflight: Preflight | None
    #: `session.question`: the answer a console owes on a far mark, or `None`.
    question: Question | None
    #: `session.offered_tasks`: the task files `wlx taskd` offers; empty for `wlx run`.
    offered_tasks: tuple
    #: `session.performance`: the strip's session, task, run and block counts
    #: (session-levels spec §5).
    performance: Performance
    #: **`welfare.left_cage_wall_at`: the recorded departure, the instant it is** (schema 24; the
    #: rig readings design §2, §6), an amended one's amended instant, which bounds the session
    #: (`welfare.amend_mark` records before `left_cage`). Read, never computed from
    #: `out_of_cage_seconds`, which floating point could move across a second. `None` before a
    #: departure and for a cage-side session, which has none; **kept after the return**, which
    #: `returned_at` says, so `/health` publishes `out_since` from the two.
    left_cage_at: float | None
    #: `welfare.returned_wall_at`: the recorded return, on the session's anchored clock,
    #: or `None` before it (spec §5). Read, as every welfare figure here is.
    returned_at: float | None
    #: `session.resumed_at`: the instant a stranded session was resumed in this process
    #: (schema 13, XC-026 §8a item 4), or `None` for one opened here -- for the console's
    #: banner and the end-of-session line.
    resumed_at: float | None
    #: `session.spec.session_kind`: what the session is for (schema 15; engine spec §19.1).
    session_kind: str
    #: **`session.spec.nickname`: the animal's Nickname** (schema 24; the rig readings design
    #: §4.2), read from `nickname.txt` in its folder at the open, or `None` for none or a file not
    #: used. The console shows it beside the animal ID (`animals.shown`); **it never leaves the rig**
    #: as a key, and `/health` has no reading of it.
    nickname: str | None
    #: `session.spec.calibration.id`: the color calibration colors are checked against, or
    #: `None` for a session given none, which neither `wlx taskd` nor `wlx run` does since
    #: XC-352's E1 (2026-10-11): the default stands in for a record that will not load.
    calibration: str | None
    #: `session.warnings`, as `WarningRow`s: every warning the session accepted, in order,
    #: each cut for the frame (`WarningRow.of`).
    warnings: tuple
    #: `scheduler.shortfalls`, as `ShortfallRow`s, oldest first (schema 16; engine spec §16.6):
    #: the run's forgiven debts, a repeat cap's flagged as possible avoidance.
    shortfalls: tuple
    #: `scheduler.drumming` (schema 16; the PI, 2026-10-11): `"block"`, `"run"`, or `None` while
    #: trials are not drummed.
    drumming: str | None
    #: `scheduler.clearable` (schema 16): whether a trial of the open block can be owed, so the
    #: page offers *clear one* (the engine C2a plan's engineering review, Minor 3).
    clearable: bool
    #: `scheduler.clearing` (schema 16; the PI, 2026-10-18): whether the training aid *clear* is on,
    #: so the page offers *clear one* and its standing warning names it.
    clearing: bool
    #: `scheduler.first_answers` (schema 16): whether a percentage rule judges only each drummed
    #: trial's first answer, the training setting; every answer while it is off.
    first_answers: bool
    #: `scheduler.block_report`, as `ConditionRow`s (schema 16; the PI, 2026-10-18): each condition
    #: of the open block's counts, in the block's order.
    conditions: tuple
    #: `scheduler.trials` (schema 16; the PI, 2026-10-18): the run's trials so far, a trial and its
    #: drummed repeats one, where `trial_index` counts every presentation (the controller's ruling
    #: I1 on the plan's revision review).
    trials: int
    #: `scheduler.aids` (schema 16): the training aids on, which the page's standing warning names.
    aids: tuple
    #: The kind of the open block's rule (schema 16): `"streak"`, `"percentage"` or `None` for a
    #: block with no rule (a flat run of N). The first-answers switch acts only under a
    #: percentage, so the page says it changes nothing under the other two (the controller's
    #: ruling M4; Task 9's fix round, Important 3).
    rule: str | None
    #: `scheduler.past_targets`, while the block is not finished (schema 16): a criterion block
    #: drawing every condition until its criterion is met.
    past_targets: bool
    #: The plan the run plays, by its name in the task, or `None` for the plain run (schema 17;
    #: engine build C2b).
    plan: str | None
    #: `scheduler.next_block`'s name (schema 17): the block the plan goes on to as the open one
    #: ends on its rule or its time -- a training progression's next stage up -- or `None` where
    #: the plan ends there, and between runs, when no block is open.
    next_block: str | None
    #: The seconds of trials left before the open block's time limit and the run's (schema 17),
    #: on the time trials ran, a pause not counting (the PI, 2026-10-19); `None` with no limit,
    #: and between runs, when no block is open.
    block_left_s: float | None
    run_left_s: float | None
    #: The open block's number of trials (`task.Block.trials`), `None` without one (schema 17): what
    #: a block past its targets draws on to, with its criterion (`rule`); `None` between runs, when
    #: no block is open.
    trials_to_run: int | None
    #: `scheduler.passed_at` (schema 17): the trial after which a training progression's top stage
    #: first met its rule, its animal working on past it, or `None` (the engine C2b plan's science
    #: review, I1), and `None` between runs.
    passed_at: int | None
    #: `scheduler.fell_back` (schema 17): how many times the run's plan fell back a stage (the
    #: science review, I2); 0 between runs.
    fell_back: int
    #: `session.moments`, as `MomentRow`s (schema 19; engine build C3's spec §8): the moments of
    #: the run in progress a revert can go back to, newest first, at most `CONTROL_HISTORY`, the
    #: run's start always kept, last; none between runs, when no revert reaches back.
    moments: tuple
    #: `session.eased` (schema 19; the engine C3 plan's engineering review, I-2, and its science
    #: review, I-4): the settings a person's live change kept the latest trial out of moving up
    #: by, sorted, where its block's rule moves the animal on; empty otherwise and between runs.
    eased: tuple
    #: `session.suggestion` (schema 20; the pop-out search build, 2026-11-07): what the rig
    #: suggests under a confirmed progression, a `Suggestion`, or `None` -- none made, one withdrawn
    #: or answered, and between runs. `None` by default, a frame with no suggestion.
    suggestion: "Suggestion | None" = None
    #: `session.widening` (schema 20; the pop-out search build's Task 5): the rig's suggestion to
    #: widen the task's pool of pairings (`task.Pool`), a `Suggestion` of `move` `"widen"` and no
    #: `to`, beside the stage's -- one window meeting both bars, one prompt offers both, the
    #: stage's first -- or `None`. `None` by default, a frame with none.
    widen: "Suggestion | None" = None
    #: `session.staircase` (schema 20; the pop-out search build's Task 7): the open block's
    #: staircase, its level and whether a person holds its setting, a `StaircaseRow`, or `None` --
    #: a block with none, and between runs. `None` by default.
    staircase: "StaircaseRow | None" = None
    #: `session.bars` (schema 20; the same build's Task 7): the open stage's last answers and its
    #: bar to move up, a `Bars`, under a confirmed progression, or `None` -- any other run, and
    #: between runs. `None` by default.
    bars: "Bars | None" = None
    #: `session.pooled` (schema 20; the same build's Task 7): the task's pool of pairings, each in
    #: words in its declared order, and its setting's value now, a `Pooled`, or `None` -- a task with
    #: no pool, and between runs. `None` by default.
    pool: "Pooled | None" = None
    #: **Whether this is a demo session's frame** (schema 21; demo mode §3.7): the mouse is its
    #: eye, `testmonk` its animal, its folder apart from the real sessions, so every page and `wlx
    #: console` says DEMO on it. `False` by default, a real session's; `Telemetry.of` reads it from
    #: the session's spec (`taskd.SessionSpec.demo`).
    demo: bool = False
    #: **The training switch** (schema 22; the console settings design's §8; `taskd.Session.shaping`):
    #: `"on"`, `"frozen"` or `"full"` while a run with a training progression, a staircase or a
    #: pool goes, else `""`, which no switch is offered for; and **whether the run's plan declares
    #: a full task** (`task.Plan.full`), the switch's *full task* grayed where it does not.
    shaping: str = ""
    full_task: bool = False
    #: **The task's groups** (schema 23; the console interface rework's Task 7; `taskd.Session
    #: .groups`), each a `GroupRow`, in the order the task declares them: the page draws each
    #: group's settings as one box with one Apply. `()` by default, a task with none, and before a
    #: task is loaded.
    groups: tuple = ()
    #: **The acts a withdrawal took back** (schema 23; the console interface rework's whole-build
    #: review, I1; `taskd.Session.withdrawals`): the command id of each, oldest first, at most
    #: `REFUSAL_HISTORY`, as a refused withdrawal's `Refused` is kept, for the run in progress. The
    #: rig's word that a withdrawal was done: the page says "withdrawn" on this alone, never on a
    #: change waiting no more, which a change applied does too. `()` by default, and between runs.
    withdrawals: tuple = ()
    #: **What the display showed** (schema 25; build E's Task 6; `taskd.Session.display_state`): a
    #: `DisplayRow`, or `None` before any run.
    display: "DisplayRow | None" = None
    #: **The rig's answers to unsent drafts** (schema 27; the setting drawings design's §5.5, its
    #: plan's Call 4; `taskd.Session._publish`): each asker's latest `Judged`, oldest answered
    #: first, at most `taskd.JUDGE_ASKERS`, on every frame until that asker's next replaces it, so
    #: latest-wins telemetry never loses one. `()` by default: no draft asked.
    judged: tuple = ()
    #: **The run's description for the setting drawings** (schema 27; the setting drawings design's
    #: §5.1, its plan's Task 6; `drawings.describe`, made by `taskd.Session.drawings` once as a run
    #: starts): the run's task's settings' drawings by name and structure, never values, which come
    #: from `params` and `staged`. On every frame, Task 5's measured verdict (*every frame*;
    #: docs/measurements/dev-machine/2026-11-24-drawings-size/), the page's fragment diff sending it
    #: once per change. A mapping with a whole-number `version`, else `None`: before a run, and for
    #: a task whose description could not be made (the changes feed says why).
    drawings: dict | None = None
    #: **The sizes a hand reward may name** (schema 31; the reward structure's §11, item 8;
    #: `taskd.Session.hand_sizes`), each a `HandSize`: every size the session uses that *give
    #: reward* does not already give, with its amount now, in the order the run declared them,
    #: while a press is taken (paused, or a `wlx taskd` session outside a run); `()` otherwise.
    hand_sizes: tuple = ()
    #: **Whose sizes the session pays, for the header** (schema 31; the reward structure's §5 and
    #: §9, its plan's Task 13; `taskd.Session._publish`): the run's task's reward declaration's
    #: kind, the last run's between runs, `"animal"` before any; and the trial a person's change to
    #: a task's own amount first applied to (`Session.task_amounts_changed_from`), `None` while none
    #: has, never cleared in the session.
    reward_sizes: str = "animal"
    task_amounts_changed_from: "int | None" = None
    #: **The run's tokens, for the console's give, take and pay-out** (schema 31; the reward
    #: structure plan's Task 17; `taskd.Session.token_state`): a `TokenState`, or `None` where no
    #: token control is offered -- a run of a task declaring none, or outside a run after none.
    tokens: "TokenState | None" = None
    #: **The offered task files' declared names and titles** (schema 32; the paradigms build's
    #: Task 7, its plan's Ruling 3; `session.offered_titles`): `(file, name, title)` for each of
    #: `offered_tasks`, in its order, `""` where the file declares none (`library.offered_title`),
    #: read with the parser once per housekeeping pass, so the picker shows each title with its
    #: name while a start still sends the file. `()` by default, and for `wlx run`.
    offered_titles: tuple = ()
    #: `session.eye_frame` (schema 33; the eye-calibration block's Task 8): the eye maps and the
    #: calibration block, an `EyeFrame`, or `None` in a session without gaze.
    eye: "EyeFrame | None" = None
    #: `session.tracker_frame` (schema 34): the eye tracker of this session, or `None`.
    tracker: "TrackerFrame | None" = None
    #: As `Idle.lamp_left`.
    lamp_left: str = ""

    @classmethod
    def of(cls, session, tally, scheduler, index: int, judged: tuple = (),
           drawings: dict | None = None, hand_sizes: tuple = (), reward_sizes: str = "animal",
           task_amounts_changed_from: "int | None" = None,
           tokens: "TokenState | None" = None) -> "Telemetry":
        """Assemble one trial boundary's telemetry, read and never recomputed.

        `session`, `tally` and `scheduler` are deliberately untyped. Later in this
        slice, `taskd.Session` holds a `Link` and `taskd.py` imports this module -- so
        a `Session` type hint on the first parameter would import `taskd`, which would
        import `link`, immediately. `tally` (`simulate.Tally`) and `scheduler`
        (`scheduler.Scheduler`) are left the same way for symmetry rather than
        annotating two parameters and not the third. Do not add these hints to
        satisfy a linter; the cycle is real.

        **`session.link.refused` is read as a plain attribute, on purpose.** Both
        steps used to be `getattr(..., default)`: the outer one so that
        `test_link.py`'s `SimpleNamespace` stand-in needed no `link`, the inner one
        because `Absent`/`Simulated` had no `refused`. Two silent defaults on the path
        that carries transport refusals to the console means a rename of
        `ZmqLink.refused`, or a `Session` built without a link, makes those refusals
        vanish from telemetry with nothing raising and every test still green -- the
        failure shape `dio.Absent`, `welfare.Absent` and `run.Unwired` all exist to
        refuse. `refused` and `refused_dropped` are part of the `Link` protocol now,
        `Absent` and `Simulated` answer them with empties of their own, and the
        stand-in carries a real `Absent()`. An absent link is an `AttributeError`
        here, which is the point.

        **The refusal feed is capped at `REFUSAL_HISTORY`, newest kept.** What falls
        off is counted rather than dropped -- see that constant, and
        `refusals_dropped`.
        """
        link = session.link
        wall_now = session.wall_now()
        # Each refusal with the command id and the value it answers (schema 23), one for each in
        # order (`taskd.Session.answers`, which `_refuse` keeps beside `refusals`).
        refusals = (
            tuple(Refused(name=n, by=b, why=w, cid=c, value=v)
                  for (n, b, w), (c, v) in zip(session.refusals, session.answers, strict=True))
            + tuple(link.refused)
        )
        kept = refusals[-REFUSAL_HISTORY:]
        # Three sources of loss, and none of them overlap: entries `ZmqLink` already
        # trimmed off its own list and entries `Session` already trimmed off its own
        # (neither is in `refusals` above), plus entries this slice drops here.
        # `session.refusals_dropped` joined the sum on 2026-09-19, when
        # `Session.refusals` stopped being the one uncapped list of the three; read
        # as a plain attribute for the reason `link.refused` is.
        dropped = (
            link.refused_dropped
            + session.refusals_dropped
            + len(refusals)
            - len(kept)
        )
        # Read, never decided: `Welfare` guarantees a rig session has this ceiling
        # and a cage-side one does not, so its absence is the cage-side case.
        limit = session.welfare.bounds.ceilings.get(OUT_OF_CAGE)
        parameters = session.parameters
        # Each setting's choices, which say whether a pair it holds is a position (XC-401's fix
        # round, M2): `Session.parameters`' seventh item.
        choices = {row[0]: row[6] for row in parameters}
        return cls(
            schema=SCHEMA,
            session_id=session.spec.session_id,
            subject=session.spec.subject,
            trial_index=index,
            block=None if scheduler is None else scheduler.block.name,
            # No `condition`: telemetry is published at the boundary, *before* the
            # next condition is drawn, so the field could only ever be empty. A field
            # that is always empty is worse than an absent one -- a console renders it
            # and a reader believes it means "no condition" rather than "not yet".
            stopped_because=session.stopped_because,
            stop_kind=session.stop_kind,
            phase=session.phase,
            fluid_session_ml=session.welfare.session_total(),
            fluid_today_ml=session.welfare.total_today(),
            shortfall_ml=session.welfare.shortfall(),
            # On the wall, read once above so these two and `duration_warning` below
            # are one instant (P4d-2a spec §10; Task 7 fix round 1). Never
            # `session.now()`: that is the frame clock, which times trials and which
            # `welfare` is given nowhere.
            out_of_cage_seconds=session.welfare.out_of_cage_seconds(wall_now),
            chair_seconds=session.welfare.chair_seconds(wall_now),
            # `session.opened_wall_at`/`session.ended_wall_at`, read as plain
            # attributes like `wall_now` above: the session's own clock, apart from
            # `welfare` entirely (P4d-2a spec §10 item 3) -- there is no method on
            # `welfare` to ask, because it bounds nothing and no `welfare` method
            # takes either instant. `None` before `open()`; `ended_wall_at` beats
            # `wall_now` once `end()` has run, so the frame that closes the clock
            # is also the last one it advances in.
            in_session_seconds=(
                None
                if session.opened_wall_at is None
                else (
                    session.ended_wall_at
                    if session.ended_wall_at is not None
                    else wall_now
                )
                - session.opened_wall_at
            ),
            deployment=session.spec.deployment.value,
            duration_warning=session.duration_warning(wall_now),
            # No run yet, no tally and no scheduler: zero trials and no outcome are
            # true of a session that has not run, so they are empty, not `None`.
            outcomes={} if tally is None else {k.value: v for k, v in tally.outcomes.items()},
            hangs=0 if tally is None else tally.hangs,
            owed=(
                {}
                if scheduler is None
                else {c.name: scheduler.owed(c.name) for c in scheduler.block.conditions}
            ),
            # `session.staged`, the public property -- never `session._staged`. This
            # module reaches into `Session` only through its declared surface; a
            # private attribute read across the module boundary is exactly the kind
            # of coupling that breaks silently the day the private shape changes.
            # A value that is a whole position as the rig's words for it (schema 18, XC-401):
            # a `Polar` is no value the wire carries, and no console converts one. A pair is
            # one only where its setting's choices say so (`parameters`' seventh item). Each
            # row's kind and the conditions it will override (schema 19).
            staged=tuple(
                Staged(name=n, was=_carried(w, choices.get(n, ())),
                       now=_carried(v, choices.get(n, ())), by=b, bounded=bd, kind=k,
                       overrides=o, hands_back=h, to=t, cid=c, warnings=tuple(warned))
                for n, w, v, b, bd, k, o, h, t, c, warned in session.staged
            ),
            # `session.refusals`, already public -- unlike `_staged`, nothing private
            # to reach around -- plus `session.link.refused`, fix round 1's CRITICAL
            # 2: a wire packet `ZmqLink.drain()` could not decode is a refusal too,
            # and the console should see it the same way it sees a `SetParameter`
            # `Session.set` rejected, not lose it with no record anywhere. Both are
            # assembled and capped above; see this method's docstring for why neither
            # read goes through a `getattr` default any more.
            refusals=kept,
            refusals_dropped=dropped,
            # P4d-2b b1 (spec §3, §4.1). The configuration is the spec's -- what the
            # config snapshot records -- and the rest is `welfare`'s and the
            # session's own, read through their public surface.
            task=session.task,
            allocation=session.spec.allocation,
            bounds_config=session.spec.bounds_config,
            params=tuple(ParamRow.of(*row) for row in parameters),
            floor_ml=session.welfare.bounds.minima[DAILY_FLUID].value,
            out_of_cage_limit_s=None if limit is None else limit.value,
            # The reading above, the one this whole frame describes (ledger Ruling 1).
            wall_at=wall_now,
            last_reward_at=session.welfare.last_delivery_wall_at,
            recent_outcomes=session.recent_outcomes,
            # P4d-2b b2a (spec §5.1): the session's own, through its public surface.
            paused_at=session.paused_at,
            # `None` once the session has ended, whatever ended it (fix round 1):
            # a frame describes what a console may still act on, and an ended
            # session has no schedule left to cancel. `_ends` only clears
            # `Session.scheduled_stop` itself on the one path where the schedule
            # fires; the out-of-cage limit, the stop button and natural completion
            # all leave it set on the session -- Task 7's
            # `test_the_limit_wins_when_it_and_a_schedule_fall_due_together` depends
            # on that for the limit path -- so this hides it from the wire without
            # touching the session's own record.
            scheduled_stop=(
                None
                if session.scheduled_stop is None or session.stopped_because
                else ScheduledStop(*session.scheduled_stop)
            ),
            controls=tuple(Control(*row) for row in session.controls),
            controls_dropped=session.controls_dropped,
            view=session.spec.geometry.view,
            half_ipd_cm=session.spec.geometry.half_ipd_cm,
            # P4d-2b b3a (spec §6.3): the session's own, through its public surface.
            run_index=session.run_index,
            service=session.service,
            preflight=session.preflight,
            question=session.question,
            offered_tasks=tuple(session.offered_tasks),
            # The paradigms build's Task 7 (schema 32): each offered file's name and title.
            offered_titles=tuple(session.offered_titles),
            # Session-levels spec §5: the session's own reading, and welfare's.
            performance=session.performance,
            returned_at=session.welfare.returned_wall_at,
            # The rig readings build (schema 24): the departure as `welfare` holds it, read like
            # the return beside it, and the Nickname the open read, a plain attribute of the spec.
            left_cage_at=session.welfare.left_cage_wall_at,
            nickname=session.spec.nickname,
            # XC-026 (schema 13): the session's own.
            resumed_at=session.resumed_at,
            # Engine build B (schema 15): the session's own.
            session_kind=session.spec.session_kind,
            calibration=None if session.spec.calibration is None else session.spec.calibration.id,
            warnings=tuple(WarningRow.of(*row) for row in session.warnings),
            # Engine build C2a (schema 16): the run's scheduler's own.
            shortfalls=(
                ()
                if scheduler is None
                else tuple(
                    ShortfallRow(s.block, s.condition, s.trials, s.because,
                                 s.possible_avoidance, s.by, s.after_trial)
                    for s in scheduler.shortfalls
                )
            ),
            drumming=None if scheduler is None else scheduler.drumming,
            clearable=scheduler is not None and scheduler.clearable,
            clearing=scheduler is not None and scheduler.clearing,
            first_answers=scheduler is not None and scheduler.first_answers,
            conditions=(
                ()
                if scheduler is None
                else tuple(
                    ConditionRow(r.condition, r.trials, r.presentations, r.right, r.wrong,
                                 r.right_first, r.owed, r.repeats, r.moved_past,
                                 r.possible_avoidance, r.drummed, r.failing)
                    for r in scheduler.block_report
                )
            ),
            trials=0 if scheduler is None else scheduler.trials,
            aids=() if scheduler is None else scheduler.aids,
            rule=(None if scheduler is None or scheduler.block.criterion is None
                  else "streak" if scheduler.streak else "percentage"),
            past_targets=(scheduler is not None and scheduler.past_targets
                          and not scheduler.finished),
            # Engine build C2b (schema 17): the run's plan and its time, read from the session.
            plan=session.plan,
            # The open block's, so none between runs: the scheduler a finished run leaves stays.
            next_block=(None if scheduler is None or session.phase != "running"
                        or scheduler.next_block is None else scheduler.next_block.name),
            block_left_s=(None if scheduler is None or session.phase != "running"
                          else session.left("block")),
            run_left_s=(None if scheduler is None or session.phase != "running"
                        else session.left("run")),
            # The open run's too (the final review of engine build C2b, M1): the page, `/health`
            # and `wlx console` read none of them between runs.
            trials_to_run=(None if scheduler is None or session.phase != "running"
                           else scheduler.block.trials),
            passed_at=(None if scheduler is None or session.phase != "running"
                       else scheduler.passed_at),
            fell_back=0 if scheduler is None or session.phase != "running" else scheduler.fell_back,
            # Engine build C3 (schema 19): the run's moments a revert can go back to, read from the
            # session, which keeps none between runs.
            moments=tuple(MomentRow(*row) for row in session.moments),
            eased=session.eased,
            # The pop-out search build (schema 20): the rig's suggestion, read from the session,
            # which offers none between runs.
            suggestion=None if session.suggestion is None else Suggestion(*session.suggestion),
            widen=None if session.widening is None else Suggestion(*session.widening),
            # The same build's Task 7 (schema 20): what the trainer's panel shows beside them, read
            # from the session, which has none of the three between runs.
            staircase=None if session.staircase is None else StaircaseRow(*session.staircase),
            bars=None if session.bars is None else Bars(*session.bars),
            pool=None if session.pooled is None else Pooled(*session.pooled),
            # Schema 21 (demo mode §3.7): a demo session's spec carries what it is (`taskd.Demo`),
            # and no other's does. Read as a plain attribute, as the spec's other fields are.
            demo=session.spec.demo is not None,
            # The console settings build's Task 10 (schema 22): the training switch.
            shaping=session.shaping,
            full_task=session.full_task,
            # The console interface rework's Task 7 (schema 23): the task's groups, read as a plain
            # attribute, as the session's other fields are.
            groups=tuple(GroupRow(*row) for row in session.groups),
            # The whole-build review's I1 (schema 23): the acts withdrawn, by command id.
            withdrawals=tuple(session.withdrawals),
            # Build E's Task 6 (schema 25): what the display showed, read at this boundary.
            display=session.display_state,
            # The setting drawings build's Task 3 (schema 27): the answers `Session._publish`
            # handed in, never read from the session here, since answering one is its to do.
            judged=tuple(judged),
            # The setting drawings build's Task 6 (schema 27): the run's description, handed in by
            # `Session._publish`, as its answers are.
            drawings=drawings,
            # The reward structure's Task 10 (schema 31): the sizes a press may name, handed in by
            # `Session._publish`, which builds them at the boundary.
            hand_sizes=tuple(HandSize(*row) for row in hand_sizes),
            # The reward structure's Task 13 (schema 31): the header's label, handed in by
            # `Session._publish`.
            reward_sizes=reward_sizes,
            task_amounts_changed_from=task_amounts_changed_from,
            # The reward structure's Task 17 (schema 31): the run's tokens, handed in by
            # `Session._publish`.
            tokens=tokens,
            # The eye-calibration block's Task 8 (schema 33): the session's own, read here.
            eye=session.eye_frame,
            tracker=session.tracker_frame,
            lamp_left=session.lamp_left,
        )


@dataclass(frozen=True, slots=True)
class DrawnWindow:
    """**A window as the trial placed it** (schema 21; demo mode §3.9, §4.4): its center and radius
    in degrees, as `gaze.Tracked` judges it on the frame drawn, the eye it is judged for, and whether
    it is one of an array's target's objects, the scoring key the page labels *target* (§14 item
    4)."""

    name: str
    x_deg: float
    y_deg: float
    radius_deg: float
    eye: str
    target: bool


@dataclass(frozen=True, slots=True)
class DrawnOutline:
    """**A stimulus the drawing could not draw** (schema 21; demo mode §4.4, §14 item 3): a kind the
    drawer does not draw yet, or a look with no value, outlined at its size where it is, with why."""

    name: str
    x_deg: float
    y_deg: float
    size_deg: float
    why: str


@dataclass(frozen=True, slots=True)
class Drawn:
    """**The screen a demo session's world shows** (schema 21; demo mode §3.9): published whole on
    the PUB socket beside `Telemetry` and `Idle`, never a change, since telemetry is lossy and
    latest-wins (S9a §9) -- on a trial's first frame, on the first frame after its screen changed, at
    least every `pointer.REDRAWN_EVERY_S`, and blank, `screen` `None`, at the trial's end, as the
    animal's screen is until the next trial's first frame (`pointer.Pointing`). Built by
    `pointer.Drawing`; drawn by `wlx serve` with the exact drawer, never in the rig service's
    process (§4.4); skipped by `wlx console`, which counts it alive."""

    schema: int
    #: Always `"drawn"`: the field `decode` tells the three shapes apart by.
    phase: str
    session_id: str
    #: The trial's index in its run, and the frame drawn, counted from the trial's first.
    trial: int
    frame: int
    #: The screen description resolved with the session's calibration (`screen.resolve`), or
    #: `None`: blank, a trial's end.
    screen: "screens.Screen | None"
    #: The trial's windows as `gaze.Tracked` judges them on this frame, an array's object windows
    #: where the trial placed them and its aliases' own stand-ins left out: `DrawnWindow`s.
    windows: tuple
    #: What could not be drawn, each saying why: `DrawnOutline`s.
    outlines: tuple
    #: The setup's viewports at the rig's pixels (`viewport.viewports`), and its light sensors'
    #: housings, the stand-ins' where `stand_in`; the stereoscope's field edge, `None` in direct view.
    viewports: tuple
    housings: tuple
    stand_in: bool
    mask_deg: float | None
    #: Key `k`'s input at index `k - 1`, for the page's key list (§3.4).
    keys: tuple
    #: Each eye's share of the vergence offset, degrees (`geometry.Geometry.vergence_half_deg`): 0 in
    #: direct view. Through the stereoscope the drawing reads a stimulus's disparity from its two
    #: eyes' directions with it, L or R with its disparity (§4.4; `demoscreen`). Required on the
    #: wire; the default only spares a construction that has no stereoscope.
    vergence_half_deg: float = 0.0


#: **How often a session sends where the eyes are, at most** (`GazeNow`; the eye-calibration block's
#: design §10, "live eye marks"), in seconds: the plan's Task 12 value, a display rate, not a
#: measurement. A frame sends one only once this long has passed since the last, counted in frames.
GAZE_EVERY_S = 0.05

#: **The eyes a `GazeNow` says are in use, by their number on the wire**: its one byte.
GAZE_EYES = ("none", "left", "right", "both")
#: Each word's number, for a frame to look up without building anything.
GAZE_CODES = {word: code for code, word in enumerate(GAZE_EYES)}


@dataclass(frozen=True, slots=True)
class GazeNow:
    """**Where the eyes are now, for the console's live view** (schema 33; the eye-calibration
    block's design §10: "live eye marks", "held 0.4 of 0.6 s"; its plan's Task 12): each eye's
    position in degrees through the map in force, and the position in use, each `None` where there
    is none; which eyes are in use (`GAZE_EYES`); how long the trial has been in a state that waits
    on a hold, in seconds (0 in any other state); and when, on the session's anchored clock.

    **Lossy and never recorded**: published on the PUB socket beside `Telemetry`, as `Drawn` is, at
    most every `GAZE_EVERY_S`, from a trial's frames alone, **as a copy into a packet made once**
    (`GazePacket`), so a frame allocates nothing for it. The publisher never waits on it, and `wlx
    serve` keeps only the newest, as every stream sends only the newest: an older one is dropped,
    never queued. Nothing in the record or the trial reads it back."""

    left: "tuple[float, float] | None"
    right: "tuple[float, float] | None"
    used: "tuple[float, float] | None"
    eyes: str
    hold_s: float
    at: float


#: A float's eight bytes, big-endian, as msgpack writes a float 64 (its `0xcb`).
_F64 = struct.Struct(">d")
#: A `GazeNow`'s numbers on the wire, in this order, each a msgpack float 64: the left eye, the
#: right, the position in use (x then y, NaN for none), then the hold and when.
_GAZE_NUMBERS = ("lx", "ly", "rx", "ry", "ux", "uy", "hold_s", "at")


class GazePacket:
    """**A `GazeNow`'s bytes, made once and filled in place** (the plan's Task 12: "from a frame
    only as a copy into a buffer allocated once"): a msgpack map of fixed shape -- `schema`, `phase`
    `"gaze"`, each number of `_GAZE_NUMBERS` as a float 64 and `eyes` as one byte -- whose numbers
    `fill` writes where they lie, so a frame builds no object to send one. `decode` reads it as any
    frame, by its schema first. **Not thread-safe**: one per session, filled and sent on the trial
    loop's thread."""

    def __init__(self) -> None:
        packet = bytearray((0x80 | (2 + len(_GAZE_NUMBERS) + 1),))
        places = {}

        def key(name: str) -> None:
            word = name.encode("ascii")
            packet.append(0xA0 | len(word))
            packet.extend(word)

        key("schema")
        packet.append(SCHEMA)
        key("phase")
        packet.append(0xA4)
        packet.extend(b"gaze")
        for name in _GAZE_NUMBERS:
            key(name)
            packet.append(0xCB)
            places[name] = len(packet)
            packet.extend(_F64.pack(math.nan))
        key("eyes")
        places["eyes"] = len(packet)
        packet.append(0)
        #: The packet itself, which `fill` writes into and returns.
        self.buffer = packet
        (self._lx, self._ly, self._rx, self._ry, self._ux, self._uy, self._hold,
         self._at) = (places[name] for name in _GAZE_NUMBERS)
        self._eyes = places["eyes"]

    def fill(self, lx: float, ly: float, rx: float, ry: float, ux: float, uy: float, eyes: int,
             hold_s: float, at: float) -> bytearray:
        """The packet, its numbers written in place: each position's x and y, NaN for none, the
        eyes in use by their number (`GAZE_CODES`), the hold and when. **On a frame**: it builds
        nothing."""
        buffer = self.buffer
        pack = _F64.pack_into
        pack(buffer, self._lx, lx)
        pack(buffer, self._ly, ly)
        pack(buffer, self._rx, rx)
        pack(buffer, self._ry, ry)
        pack(buffer, self._ux, ux)
        pack(buffer, self._uy, uy)
        pack(buffer, self._hold, hold_s)
        pack(buffer, self._at, at)
        buffer[self._eyes] = eyes
        return buffer


def _gaze_out(gaze: GazeNow) -> bytes:
    """A `GazeNow` as the packet a session sends it in (`GazePacket`), for a caller that has one."""
    nan = math.nan
    left = gaze.left if gaze.left is not None else (nan, nan)
    right = gaze.right if gaze.right is not None else (nan, nan)
    used = gaze.used if gaze.used is not None else (nan, nan)
    return bytes(GazePacket().fill(*left, *right, *used, GAZE_CODES[gaze.eyes], gaze.hold_s,
                                   gaze.at))


def _gaze_from(data: dict) -> GazeNow:
    """A `GazeNow` off the wire: exactly its fields, each number a float (NaN for a position that
    is none), the eyes one of `GAZE_EYES` by number; anything else a malformed frame."""
    if set(data) != {"schema", "phase", "eyes", *_GAZE_NUMBERS}:
        raise TypeError(f"a gaze report carries {', '.join(_GAZE_NUMBERS)} and eyes, not "
                        f"{sorted(data)!r}")
    numbers = []
    for name in _GAZE_NUMBERS:
        value = data[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"a gaze report's {name} is a number, not {value!r}")
        numbers.append(float(value))
    eyes = data["eyes"]
    if isinstance(eyes, bool) or not isinstance(eyes, int) or not 0 <= eyes < len(GAZE_EYES):
        raise TypeError(f"a gaze report's eyes are one of {len(GAZE_EYES)} by number, not {eyes!r}")
    lx, ly, rx, ry, ux, uy, hold_s, at = numbers
    if not (math.isfinite(hold_s) and math.isfinite(at)):
        raise TypeError(f"a gaze report's hold and instant are finite, not {hold_s!r}, {at!r}")

    def where(x: float, y: float) -> "tuple[float, float] | None":
        return (x, y) if math.isfinite(x) and math.isfinite(y) else None

    return GazeNow(where(lx, ly), where(rx, ry), where(ux, uy), GAZE_EYES[eyes], hold_s, at)


def _carried(value: object, choices=()) -> object:
    """A staged value as a frame carries it: a whole position -- a `Polar`, or a pair where its
    setting's `choices` declare one -- as the rig's words for it, eccentricity and direction first
    with its (x, y) beside them (`review.position_words`; schema 18, XC-401); **an appearance or a
    color, or a piece of one, as its words** (`review.appearance_words`; XC-420, closed by the
    console settings build: a color pick stages a look); anything else as it is."""
    from wl_xcon.review import appearance_words, position_words

    words = position_words(value, choices)
    if words is None:
        words = appearance_words(value)
    return value if words is None else words


def _refusals_out(refusals) -> list:
    return [{"name": r.name, "by": actors.to_map_or_none(r.by), "why": r.why, "cid": r.cid,
             "value": r.value} for r in refusals]


def _preflight_out(preflight: Preflight | None) -> dict | None:
    if preflight is None:
        return None
    return {
        "task": preflight.task,
        "items": [{"name": i.name, "result": i.result, "said": i.said} for i in preflight.items],
        "plan": preflight.plan,
        "plans": list(preflight.plans),
        # Where the run would start (the pop-out search build's Task 6; schema 20).
        "start_block": preflight.start_block,
        "stages": [{"name": s.name, "setting": s.setting, "levels": list(s.levels),
                    "start": s.start, "declared": s.declared} for s in preflight.stages],
        "pool": None if preflight.pool is None else {
            "setting": preflight.pool.setting, "pairings": list(preflight.pool.pairings),
            "start": preflight.pool.start},
        "previous": preflight.previous,
        "continues": preflight.continues,
        # The sizes to ask a person for (schema 31; the reward structure's §8, item 10).
        "missing": list(preflight.missing),
        "missing_unit": preflight.missing_unit,
        # The sizes added, to change (schema 31; the PI's ruling R-E).
        "added": [{"name": row.name, "value": row.value, "maximum": row.maximum,
                   "unit": row.unit} for row in preflight.added],
        # Whose sizes the run pays, and each (schema 31; the reward structure's Task 13).
        "reward_sizes": preflight.reward_sizes,
        "sizes": [{"name": row.name, "ml": row.ml, "maximum": row.maximum, "unit": row.unit,
                   "capped": row.capped, "uncapped_ml": row.uncapped_ml, "doses": row.doses,
                   "base": row.base, "multiple": row.multiple, "unused": row.unused}
                  for row in preflight.sizes],
        # The task's configs, offered and left out (schema 32; the paradigms build's Task 7).
        "configs": [{"name": c.name, "title": c.title, "purpose": c.purpose,
                     "version": c.version, "settings": dict(c.settings),
                     # What the page shows each setting by (the paradigms build's Task 9).
                     "params": [{"name": p.name, "label": p.label, "unit": p.unit, "low": p.low,
                                 "high": p.high, "step": p.step, "whole": p.whole,
                                 "percent": p.percent} for p in c.params]}
                    for c in preflight.configs],
        "configs_unread": list(preflight.configs_unread),
        # The config the run it would go on from recorded (schema 32; the paradigms build's Task 8).
        "continues_config": preflight.continues_config,
    }


def _question_out(question: Question | None) -> dict | None:
    if question is None:
        return None
    return {
        "mark": question.mark,
        "session_id": question.session_id,
        "at": question.at,
        "said": question.said,
        "answers": list(question.answers),
    }


def _question_in(data: dict | None) -> Question | None:
    if data is None:
        return None
    return Question(
        mark=data["mark"],
        session_id=data["session_id"],
        at=data["at"],
        said=data["said"],
        answers=tuple(data["answers"]),
    )


def _counts_out(counts: Counts | None) -> dict | None:
    if counts is None:
        return None
    return {"outcomes": dict(counts.outcomes), "hangs": counts.hangs, "drummed": counts.drummed,
            "right_drummed": counts.right_drummed}


def _counts_in(data: dict | None) -> Counts | None:
    if data is None:
        return None
    return Counts(outcomes=dict(data["outcomes"]), hangs=data["hangs"], drummed=data["drummed"],
                  right_drummed=data["right_drummed"])


#: A `ConditionRow`'s fields, in order: its wire keys (schema 16).
_CONDITION_FIELDS = tuple(f.name for f in fields(ConditionRow))


def _performance_out(performance: Performance) -> dict:
    return {
        "session": _counts_out(performance.session),
        "task": _counts_out(performance.task),
        "run": _counts_out(performance.run),
        "block": _counts_out(performance.block),
        "task_name": performance.task_name,
        "runs_of_task": performance.runs_of_task,
        "run_in_session": performance.run_in_session,
        "block_in_session": performance.block_in_session,
        "block_type": performance.block_type,
    }


def _performance_in(data: dict) -> Performance:
    return Performance(
        session=_counts_in(data["session"]),
        task=_counts_in(data["task"]),
        run=_counts_in(data["run"]),
        block=_counts_in(data["block"]),
        task_name=data["task_name"],
        runs_of_task=data["runs_of_task"],
        run_in_session=data["run_in_session"],
        block_in_session=data["block_in_session"],
        block_type=data["block_type"],
    )


def _warnings_out(rows) -> list:
    return [{"code": w.code, "detail": w.detail, "accepted_in": list(w.accepted_in),
             "by": actors.to_map_or_none(w.by), "at": w.at} for w in rows]


def _warnings_in(data) -> tuple:
    return tuple(
        WarningRow(code=w["code"], detail=w["detail"], accepted_in=tuple(w["accepted_in"]),
                   by=None if w["by"] is None else actors.from_map(w["by"]), at=w["at"])
        for w in data
    )


def encode(telemetry: "Telemetry | Idle | Drawn | GazeNow") -> bytes:
    """`Telemetry` (or, while no session is open, `Idle`; or a demo's screen, `Drawn`) to msgpack,
    the wire format ADR-0003 named alongside ZeroMQ.

    Imports `msgpack` **lazily, inside this function** -- the same discipline as
    `ZmqLink`/`ZmqConsole` below and required by this task: `link.py` is imported by
    `taskd.py`, which a rig operator running `wlx run` from a terminal loads with
    neither `zmq` nor `msgpack` installed, and the Python 3.13 CI leg exists
    specifically to catch a transport dependency leaking into that path (S9a §5's
    argument for the display layer, holding identically here).

    Every field is written out by name rather than handed to
    `dataclasses.asdict(telemetry)`. `asdict` would flatten `staged`/`refusals` into
    plain dicts happily enough for encoding, but `decode` still has to rebuild
    `Staged`/`Refused` instances to make `restored == original` true, so the two
    directions are written out explicitly here rather than trusting a generic
    recursive helper to invert itself correctly.
    """
    if isinstance(telemetry, GazeNow):
        return _gaze_out(telemetry)
    import msgpack

    if isinstance(telemetry, Drawn):
        return msgpack.packb(_drawn_out(telemetry), use_bin_type=True)
    if isinstance(telemetry, Idle):
        return msgpack.packb(
            {
                "schema": telemetry.schema,
                "phase": telemetry.phase,
                "wall_at": telemetry.wall_at,
                "stranded": [
                    {
                        "session_id": s.session_id, "subject": s.subject, "left_at": s.left_at,
                        "resumable": s.resumable, "why": s.why, "demo_folder": s.demo_folder,
                        # A demo's, wherever it was found (schema 24).
                        "demo": s.demo,
                    }
                    for s in telemetry.stranded
                ],
                "question": _question_out(telemetry.question),
                "refusals": _refusals_out(telemetry.refusals),
                "refusals_dropped": telemetry.refusals_dropped,
                "animals": list(telemetry.animals),
                "offered_tasks": list(telemetry.offered_tasks),
                "closed": None if telemetry.closed is None else _telemetry_out(telemetry.closed),
                "warnings": _warnings_out(telemetry.warnings),
                # Demo mode (schema 21).
                "demo": telemetry.demo,
                "gaze": telemetry.gaze,
                # The service's own acts with no session open (schema 22; the console settings
                # build's Task 8).
                "controls": [
                    {"kind": c.kind, "by": actors.to_map_or_none(c.by), "at": c.at,
                     "said": c.said}
                    for c in telemetry.controls
                ],
                # The offered animals' Nicknames, each `[folder, Nickname]` (schema 24).
                "nicknames": [[folder, nickname] for folder, nickname in telemetry.nicknames],
                # Which sync box the rig names (schema 26).
                "sync_box": telemetry.sync_box,
                # The kiosk session open, by its number (schema 28).
                "kiosk": telemetry.kiosk,
                # What the kiosk page shows, and whether this service can open a kiosk (schema 29).
                "kiosk_frame": None if telemetry.kiosk_frame is None
                else _kiosk_out(telemetry.kiosk_frame),
                "kiosk_host": telemetry.kiosk_host,
                # The rig's systems, and those ticked (schema 30).
                "systems": list(telemetry.systems),
                "systems_ticked": list(telemetry.systems_ticked),
                # The offered task files' names and titles (schema 32).
                "offered_titles": [list(row) for row in telemetry.offered_titles],
                "tracker": _tracker_out(telemetry.tracker),
                "lamp_left": telemetry.lamp_left,
            },
            use_bin_type=True,
        )
    return msgpack.packb(_telemetry_out(telemetry), use_bin_type=True)


def _drawn_out(drawn: Drawn) -> dict:
    """A `Drawn` as the plain mapping `encode` packs (schema 21), its screen in `screen.to_wire`'s
    form, written out by name for `_drawn_from`."""
    return {
        "schema": drawn.schema,
        "phase": drawn.phase,
        "session_id": drawn.session_id,
        "trial": drawn.trial,
        "frame": drawn.frame,
        "screen": None if drawn.screen is None else screens.to_wire(drawn.screen),
        "windows": [{"name": w.name, "x_deg": w.x_deg, "y_deg": w.y_deg,
                     "radius_deg": w.radius_deg, "eye": w.eye, "target": w.target}
                    for w in drawn.windows],
        "outlines": [{"name": o.name, "x_deg": o.x_deg, "y_deg": o.y_deg,
                      "size_deg": o.size_deg, "why": o.why} for o in drawn.outlines],
        "viewports": [{"eye": v.eye, "width_px": v.width_px, "height_px": v.height_px,
                       "pitch_cm": list(v.pitch_cm), "distance_cm": v.distance_cm,
                       "ahead_cm": list(v.ahead_cm)} for v in drawn.viewports],
        "housings": [{"left_cm": h.left_cm, "right_cm": h.right_cm, "bottom_cm": h.bottom_cm,
                      "top_cm": h.top_cm, "margin_cm": h.margin_cm} for h in drawn.housings],
        "stand_in": drawn.stand_in,
        "mask_deg": drawn.mask_deg,
        "keys": list(drawn.keys),
        "vergence_half_deg": drawn.vergence_half_deg,
    }


#: A `Suggestion`'s fields, in order, as a frame carries them (schema 20).
_SUGGESTION_FIELDS = ("change", "move", "block", "to", "correct", "of", "at_hardest")
_MEMBER_FIELDS = tuple(f.name for f in fields(PoolMember))
_STAIRCASE_FIELDS = tuple(f.name for f in fields(StaircaseRow))
_BARS_FIELDS = tuple(f.name for f in fields(Bars))
#: The fields of the display's row on the wire (`DisplayRow`; schema 25), every one, nothing more.
_DISPLAY_FIELDS = tuple(f.name for f in fields(DisplayRow))


def _telemetry_out(telemetry: Telemetry) -> dict:
    """A `Telemetry` as the plain mapping `encode` packs: the frame itself, or an idle
    frame's closed summary (schema 11), written out by name for `_telemetry_from`."""
    return {
        "schema": telemetry.schema,
        "session_id": telemetry.session_id,
        "subject": telemetry.subject,
        "trial_index": telemetry.trial_index,
        "block": telemetry.block,
        "stopped_because": telemetry.stopped_because,
        "stop_kind": telemetry.stop_kind,
        "phase": telemetry.phase,
        "fluid_session_ml": telemetry.fluid_session_ml,
        "fluid_today_ml": telemetry.fluid_today_ml,
        "shortfall_ml": telemetry.shortfall_ml,
        "out_of_cage_seconds": telemetry.out_of_cage_seconds,
        "chair_seconds": telemetry.chair_seconds,
        "in_session_seconds": telemetry.in_session_seconds,
        "deployment": telemetry.deployment,
        "duration_warning": telemetry.duration_warning,
        "outcomes": telemetry.outcomes,
        "hangs": telemetry.hangs,
        "owed": telemetry.owed,
        "staged": [
            {
                "name": s.name,
                "was": s.was,
                "now": s.now,
                "by": actors.to_map(s.by),
                "bounded": s.bounded,
                "kind": s.kind,
                "overrides": list(s.overrides),
                "hands_back": s.hands_back,
                "to": s.to,
                "cid": s.cid,
                "warnings": list(s.warnings),
            }
            for s in telemetry.staged
        ],
        "refusals": _refusals_out(telemetry.refusals),
        "refusals_dropped": telemetry.refusals_dropped,
        "task": telemetry.task,
        "allocation": telemetry.allocation,
        "bounds_config": telemetry.bounds_config,
        "params": [
            {
                "name": p.name,
                "unit": p.unit,
                "low": p.low,
                "high": p.high,
                "value": p.value,
                "bounded": p.bounded,
                "position": p.position,
                "source": p.source,
                "conditions": list(p.conditions),
                "draw": p.draw,
                "numbers": p.numbers,
                "more": p.more,
                "switch": p.switch,
                "shape": p.shape,
                "profile": p.profile,
                "why": p.why,
                "gives": p.gives,
                "color": p.color,
                "words": p.words,
                "section": p.section,
                "changed": p.changed,
                "whole": p.whole,
                "step": p.step,
                "choices": list(p.choices),
                "start": p.start,
                "label": p.label,
                "help": p.help,
                "group": p.group,
                "percent": p.percent,
                "members": (None if p.members is None
                            else [{name: getattr(m, name) for name in _MEMBER_FIELDS}
                                  for m in p.members]),
                "applied": (None if p.applied is None
                            else {"trial": p.applied.trial, "by": p.applied.by}),
                "warned": list(p.warned),
            }
            for p in telemetry.params
        ],
        "floor_ml": telemetry.floor_ml,
        "out_of_cage_limit_s": telemetry.out_of_cage_limit_s,
        "wall_at": telemetry.wall_at,
        "last_reward_at": telemetry.last_reward_at,
        "recent_outcomes": list(telemetry.recent_outcomes),
        "paused_at": telemetry.paused_at,
        "scheduled_stop": (
            None
            if telemetry.scheduled_stop is None
            else {
                "kind": telemetry.scheduled_stop.kind,
                "target": telemetry.scheduled_stop.target,
                "by": actors.to_map(telemetry.scheduled_stop.by),
                "said": telemetry.scheduled_stop.said,
            }
        ),
        "controls": [
            {"kind": c.kind, "by": actors.to_map_or_none(c.by), "at": c.at, "said": c.said}
            for c in telemetry.controls
        ],
        "controls_dropped": telemetry.controls_dropped,
        "view": telemetry.view,
        "half_ipd_cm": telemetry.half_ipd_cm,
        "run_index": telemetry.run_index,
        "service": telemetry.service,
        "preflight": _preflight_out(telemetry.preflight),
        "question": _question_out(telemetry.question),
        "offered_tasks": list(telemetry.offered_tasks),
        # The offered task files' names and titles (schema 32).
        "offered_titles": [list(row) for row in telemetry.offered_titles],
        "performance": _performance_out(telemetry.performance),
        "returned_at": telemetry.returned_at,
        "resumed_at": telemetry.resumed_at,
        "session_kind": telemetry.session_kind,
        "calibration": telemetry.calibration,
        "warnings": _warnings_out(telemetry.warnings),
        "shortfalls": [
            {"block": s.block, "condition": s.condition, "trials": s.trials, "because": s.because,
             "possible_avoidance": s.possible_avoidance, "by": actors.to_map_or_none(s.by),
             "after_trial": s.after_trial}
            for s in telemetry.shortfalls
        ],
        "drumming": telemetry.drumming,
        "clearable": telemetry.clearable,
        "clearing": telemetry.clearing,
        "first_answers": telemetry.first_answers,
        "conditions": [
            {name: getattr(row, name) for name in _CONDITION_FIELDS}
            for row in telemetry.conditions
        ],
        "trials": telemetry.trials,
        "aids": list(telemetry.aids),
        "rule": telemetry.rule,
        "past_targets": telemetry.past_targets,
        "plan": telemetry.plan,
        "next_block": telemetry.next_block,
        "block_left_s": telemetry.block_left_s,
        "run_left_s": telemetry.run_left_s,
        "trials_to_run": telemetry.trials_to_run,
        "passed_at": telemetry.passed_at,
        "fell_back": telemetry.fell_back,
        "moments": [{"change": m.change, "at": m.at, "said": m.said, "changes": list(m.changes)}
                    for m in telemetry.moments],
        "eased": list(telemetry.eased),
        "suggestion": (
            None
            if telemetry.suggestion is None
            else {name: getattr(telemetry.suggestion, name) for name in _SUGGESTION_FIELDS}
        ),
        "widen": (
            None
            if telemetry.widen is None
            else {name: getattr(telemetry.widen, name) for name in _SUGGESTION_FIELDS}
        ),
        # The trainer's panel (the pop-out search build's Task 7; schema 20).
        "staircase": (
            None
            if telemetry.staircase is None
            else {**{name: getattr(telemetry.staircase, name) for name in _STAIRCASE_FIELDS},
                  "levels": list(telemetry.staircase.levels)}
        ),
        "bars": (
            None
            if telemetry.bars is None
            else {name: getattr(telemetry.bars, name) for name in _BARS_FIELDS}
        ),
        "pool": (
            None
            if telemetry.pool is None
            else {"setting": telemetry.pool.setting, "pairings": list(telemetry.pool.pairings),
                  "value": telemetry.pool.value}
        ),
        # Demo mode (schema 21): on every frame.
        "demo": telemetry.demo,
        # The training switch (schema 22; the console settings build's Task 10).
        "shaping": telemetry.shaping,
        "full_task": telemetry.full_task,
        # The task's groups (schema 23; the console interface rework's Task 7).
        "groups": [{"name": group.name, "settings": list(group.settings),
                    "sentence": group.sentence, "section": group.section}
                   for group in telemetry.groups],
        # The acts withdrawn, by command id (schema 23; the whole-build review's I1).
        "withdrawals": list(telemetry.withdrawals),
        # The departure's instant and the Nickname (schema 24; the rig readings build).
        "left_cage_at": telemetry.left_cage_at,
        "nickname": telemetry.nickname,
        # What the display showed (schema 25; build E's Task 6).
        "display": (None if telemetry.display is None
                    else {name: getattr(telemetry.display, name) for name in _DISPLAY_FIELDS}),
        # The rig's answers to drafts (schema 27; the setting drawings build's Task 3).
        "judged": [{"asker": answer.asker, "seq": answer.seq, "at_trial": answer.at_trial,
                    "state": answer.state, "new": list(answer.new),
                    "cleared": list(answer.cleared), "refused": answer.refused}
                   for answer in telemetry.judged],
        # The run's description for the setting drawings (schema 27; the build's Task 6).
        "drawings": telemetry.drawings,
        # The sizes a hand reward may name (schema 31; the reward structure's Task 10).
        "hand_sizes": [{"name": size.name, "ml": size.ml, "capped": size.capped}
                       for size in telemetry.hand_sizes],
        # The header's label (schema 31; the reward structure's Task 13).
        "reward_sizes": telemetry.reward_sizes,
        "task_amounts_changed_from": telemetry.task_amounts_changed_from,
        # The run's tokens (schema 31; the reward structure's Task 17).
        "tokens": (None if telemetry.tokens is None
                   else {"balance": telemetry.tokens.balance, "held": telemetry.tokens.held,
                         "waiting": telemetry.tokens.waiting,
                         "since_exchange": telemetry.tokens.since_exchange,
                         "debt_trials": telemetry.tokens.debt_trials}),
        # The eye maps and the calibration block (schema 33; the eye-calibration block's Task 8).
        "eye": _eye_out(telemetry.eye),
        "tracker": _tracker_out(telemetry.tracker),
        "lamp_left": telemetry.lamp_left,
    }


def _tracker_out(frame: "TrackerFrame | None") -> dict | None:
    """The eye tracker's frame on the wire (schema 34): its fields by name, a tuple as a list."""
    if frame is None:
        return None
    return {name: list(value) if isinstance(value, tuple) else value
            for name in TrackerFrame.__dataclass_fields__
            for value in (getattr(frame, name),)}


def _tracker_in(data: object) -> "TrackerFrame | None":
    """The eye tracker's frame off the wire, each field by its declared kind; one of another kind is
    a malformed frame (`TypeError`), never shown as a lamp that is off."""
    if data is None:
        return None
    if not isinstance(data, dict):
        raise TypeError(f"the eye tracker's frame is a map, not {data!r}")
    read = {"str": _word_of, "bool": _flag, "float | None": _instant_or_none,
            "tuple[str, ...]": _words_of, "int": _whole}
    frame = TrackerFrame(**{name: read[made.type](data[name])
                            for name, made in TrackerFrame.__dataclass_fields__.items()})
    for lamp in (frame.eye_lamp, frame.behavior_lamps, frame.behavior_video):
        if lamp not in ("on", "off", "not known"):
            raise TypeError(f"a lamp is on, off or not known, not {lamp!r}")
    return frame


def _eye_out(eye: "EyeFrame | None") -> dict | None:
    """The eye's frame on the wire (schema 33): its fields by name, pairs and dots as lists."""
    if eye is None:
        return None
    return {
        "version": eye.version, "shift_left": list(eye.shift_left),
        "shift_right": list(eye.shift_right), "quality_left": eye.quality_left,
        "quality_right": eye.quality_right, "used": eye.used, "awaiting": eye.awaiting,
        "dots": [[dot.x, dot.y, dot.left, dot.right, dot.need, dot.closed] for dot in eye.dots],
        "miss_left": eye.miss_left, "miss_right": eye.miss_right, "set_aside": eye.set_aside,
        "seconds": eye.seconds, "rewards": eye.rewards, "ml": eye.ml, "by_key": eye.by_key,
        **{name: None if getattr(eye, name) is None else list(getattr(eye, name))
           for name in _DRIFTS},
        "drift_count": eye.drift_count, "drift_over": eye.drift_over,
        "drift_warning": eye.drift_warning, "drift_measured": eye.drift_measured,
        "shift_why": eye.shift_why, "automatic": eye.automatic,
        "rerun_suggested": eye.rerun_suggested,
        "rerun": eye.rerun,
        **{name: getattr(eye, name) for name in _RERUN_SCORES},
        "current": None if eye.current is None else list(eye.current),
        **{name: getattr(eye, name) for name in _EYE_WORDS + _EYE_MISSES},
        **{name: [list(row) for row in getattr(eye, name)] for name in _PER_DOT},
        "choices": [list(row) for row in eye.choices],
        "settings": [list(row) for row in eye.settings],
        "calibrated_at": eye.calibrated_at,
        "log": [[row.at, row.trial, row.what, None if row.left is None else list(row.left),
                 None if row.right is None else list(row.right), row.by, row.was, row.now]
                for row in eye.log],
    }


class FrameError(Exception):
    """A telemetry frame that arrived but could not be shown: bytes `decode` could
    not parse at all, or a field this schema's `Telemetry` needs that the payload
    did not carry. Raised by `decode`, and caught non-fatally wherever a frame is
    read (`serve.Server._listen`'s `Hub.reject`) -- **never a transport failure**,
    which is what ends the telemetry thread instead (fix round 1, I1's distinction:
    a `zmq.ZMQError` from a broken connection is not a `FrameError` and is left to
    propagate out of `_listen`'s per-frame `try` on purpose)."""


class SchemaMismatch(FrameError):
    """`decode` read a schema this build does not know how to read the rest of the
    frame for. Raised **before any other field is touched** (fix round 1, I3): a
    security review found a real schema-6 `wlx run` beside a schema-7 `wlx serve`
    raised `KeyError: 'task'` instead of naming the mismatch, because the old
    `decode` read fields in encoding order and only checked `schema` against every
    other field's `Telemetry(...)` call already having succeeded. This class is
    raised the moment `data["schema"] != SCHEMA` is known, so a frame from an older
    or newer build is refused by name every time, not only when its particular
    field layout happens to decode cleanly up to the point schema was checked."""

    def __init__(self, schema: object) -> None:
        self.schema = schema
        super().__init__(
            f"a telemetry frame carried schema {schema!r} and this console reads "
            f"schema {SCHEMA}, so it is not shown rather than guessed at"
        )


def decode(payload: bytes) -> "Telemetry | Idle | Drawn | GazeNow":
    """The inverse of `encode`, rebuilding `Staged`/`Refused` rather than leaving
    them as the plain dicts msgpack hands back.

    **`None` survives.** msgpack has a native nil, distinct from `0`/`0.0`, and
    `unpackb`'s default `raw=False` returns Python `str` rather than `bytes` for text
    -- so `fluid_today_ml`/`shortfall_ml`/`out_of_cage_seconds`/`chair_seconds`/
    `in_session_seconds` round-trip as `None` when that is what they were, never
    silently becoming a number. For the first two that is an unknown day; for the
    third it is a cage-side session that has no such interval, and a `0.0` on the
    wire would read as a clock that had not started; for the fourth it is a
    deployment that takes no head-fixation marks, where a `0.00` would report an
    animal as unrestrained that is sitting in a chair; for the fifth it is a
    session that has not called `open()` yet, where a `0.0` would read as a clock
    already running.
    See this module's docstring: an unknown
    day rendered as a confident `0.0` is exactly the failure `welfare.shortfall()`
    exists to prevent, and a console showing it would be the same failure one hop
    further downstream.

    **Four shapes, one schema** (b3a; demo mode, schema 21; the eye-calibration block's Task 12,
    schema 33): a frame whose `phase` is `idle` is an `Idle`, one whose `phase` is `drawn` a
    `Drawn`, one whose `phase` is `gaze` a `GazeNow`, each checked for its schema first like every
    other; a `Drawn` whose screen `screen.from_wire` refuses, or whose numbers, words or flags are
    not what its fields hold, is a `FrameError` as any malformed frame is.

    **The schema is read and checked first, before any other field** (fix round 1,
    I3): see `SchemaMismatch`. Every other way this can fail -- bytes that are not
    msgpack at all, or a schema-matching payload still missing a field this schema's
    `Telemetry` needs -- raises `FrameError` too, so a caller can catch one type for
    "this frame is bad" without knowing `msgpack`'s or a dict's own exception
    classes. Raised, never returned: `wlx console` (`cli.py`) and `wlx serve`
    (`serve.Server._listen`) both call this directly and are the ones that decide
    whether "bad frame" is fatal for them.
    """
    import msgpack

    try:
        data = msgpack.unpackb(payload, raw=False)
    except Exception as exc:  # noqa: BLE001 -- any of msgpack's own exception types
        raise FrameError(
            f"a telemetry frame could not be decoded, so it is not shown: "
            f"{_describe(exc)}"
        ) from exc
    schema = data.get("schema") if isinstance(data, dict) else None
    if schema != SCHEMA:
        raise SchemaMismatch(schema)
    try:
        phase = data.get("phase")
        if phase == "idle":
            return _idle_from(data)
        if phase == "drawn":
            return _drawn_from(data)
        if phase == "gaze":
            return _gaze_from(data)
        return _telemetry_from(data)
    except (KeyError, TypeError, ValueError) as exc:  # `actors.NotAnActor` is a `ValueError`
        raise FrameError(
            f"a telemetry frame could not be decoded, so it is not shown: "
            f"{_describe(exc)}"
        ) from exc


def _describe(exc: Exception) -> str:
    """`Type: message`, or `Type` alone when the exception carries no message (fix
    round 2, M-e): some of `msgpack`'s own exception classes (`FormatError` among
    them) raise with an empty `str(exc)`, and `f"{type(exc).__name__}: {exc}"`
    for one of those left a dangling `"FormatError: "` -- a trailing colon and
    space naming nothing, which reads as truncated rather than as "no message"."""
    message = str(exc)
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def _refused_in(r: dict) -> Refused:
    """A refusal row off the wire: its `by` an actor's map, or null for nobody; the command id it
    answers and the value refused (schema 23), each checked (`_cid_of`, `_scalar_of`)."""
    return Refused(
        name=r["name"],
        by=None if r["by"] is None else actors.from_map(r["by"]),
        why=r["why"],
        cid=_cid_of(r["cid"]),
        value=_scalar_of(r["value"]),
    )


def _cid_of(value: object) -> str | None:
    """A verdict's command id on the wire (schema 23): `None`, or printable text of 1 to
    `CID_LIMIT` characters, as a command's is (`_cid`); anything else is a malformed frame
    (`TypeError`, which `decode` makes a `FrameError`)."""
    if value is None or _is_cid(value):
        return value
    raise TypeError(f"a command id is printable text of 1 to {CID_LIMIT} characters, not "
                    f"{_quoted(value)}")


def _cids_of(value: object) -> tuple:
    """A list of command ids on the wire (`Telemetry.withdrawals`; schema 23) as a tuple, each
    checked as a verdict's is (`_cid_of`), none `None`; anything else is a malformed frame
    (`TypeError`)."""
    if not isinstance(value, list) or not all(_is_cid(cid) for cid in value):
        raise TypeError(f"a list of command ids, not {_quoted(value)}")
    return tuple(value)


def _scalar_of(value: object) -> object:
    """A start or a refused value on the wire (schema 23): `None`, a finite number that is not a
    `bool`, or a word; anything else is a malformed frame (`TypeError`)."""
    if value is None or _scalar(value) is not None:
        return value
    raise TypeError(f"a value is a finite number or a word, not {_quoted(value)}")


def _words_of(value: object) -> tuple:
    """A list of words on the wire -- a row's choices, a change's warnings (schema 23) -- as a
    tuple, or a malformed frame (`TypeError`)."""
    if not isinstance(value, list) or not all(isinstance(word, str) for word in value):
        raise TypeError(f"a list of words, not {_quoted(value)}")
    return tuple(value)


def _member_in(data: dict) -> PoolMember:
    """One pairing of a pool's row off the wire (schema 23), each field checked by its kind."""
    if isinstance(data["bit"], bool) or not isinstance(data["bit"], int) or data["bit"] < 1:
        raise TypeError(f"a pairing's bit is a whole number from 1, not {data['bit']!r}")
    return PoolMember(bit=data["bit"], odd=_word_of(data["odd"]), among=_word_of(data["among"]),
                      odd_hex=_swatch_of(data["odd_hex"]), among_hex=_swatch_of(data["among_hex"]),
                      on=_flag(data["on"]))


_SWATCH = re.compile(r"#[0-9a-f]{6}")


def _swatch_of(value: object) -> str:
    """A pairing's swatch on the wire (schema 23): `#rrggbb` in lower case, or empty for none."""
    if value == "" or (isinstance(value, str) and _SWATCH.fullmatch(value)):
        return value
    raise TypeError(f"a swatch is #rrggbb or empty, not {_quoted(value)}")


def _row_in(p: dict) -> ParamRow:
    """One row off the wire: what schema 22 carried as it is, and what its box needs (schema 23),
    each checked by its kind."""
    step = _real(p["step"])
    if step <= 0:
        raise TypeError(f"a step is a number above 0, not {step!r}")
    applied = p["applied"]
    return ParamRow(**{
        **p, "conditions": tuple(p["conditions"]), "whole": _flag(p["whole"]), "step": step,
        "choices": _words_of(p["choices"]), "start": _scalar_of(p["start"]),
        "label": _word_of(p["label"]), "help": _word_of(p["help"]),
        "group": None if p["group"] is None else _word_of(p["group"]),
        "percent": _flag(p["percent"]),
        "members": (None if p["members"] is None
                    else tuple(_member_in(member) for member in p["members"])),
        "applied": (None if applied is None
                    else Applied(trial=_whole(applied["trial"]), by=_word_of(applied["by"]))),
        "warned": _words_of(p["warned"]),
    })


def _idle_from(data: dict) -> Idle:
    """`_telemetry_from`'s twin for the idle shape."""
    return Idle(
        schema=data["schema"],
        phase=data["phase"],
        wall_at=data["wall_at"],
        stranded=tuple(
            Stranded(
                session_id=s["session_id"], subject=s["subject"], left_at=s["left_at"],
                resumable=s["resumable"], why=s["why"], demo_folder=_flag(s["demo_folder"]),
                demo=_flag(s["demo"]),
            )
            for s in data["stranded"]
        ),
        question=_question_in(data["question"]),
        refusals=tuple(_refused_in(r) for r in data["refusals"]),
        refusals_dropped=data["refusals_dropped"],
        animals=tuple(data["animals"]),
        offered_tasks=tuple(data["offered_tasks"]),
        closed=None if data["closed"] is None else _telemetry_from(data["closed"]),
        warnings=_warnings_in(data["warnings"]),
        demo=_flag(data["demo"]),
        gaze=_flag(data["gaze"]),
        controls=tuple(
            Control(**{**c, "by": None if c["by"] is None else actors.from_map(c["by"])})
            for c in data["controls"]
        ),
        nicknames=_nicknames_in(data["nicknames"]),
        sync_box=_word_of(data["sync_box"]),
        kiosk=None if data["kiosk"] is None else _word_of(data["kiosk"]),
        kiosk_frame=None if data["kiosk_frame"] is None
        else _kiosk_in(KioskFrame, data["kiosk_frame"]),
        kiosk_host=_flag(data["kiosk_host"]),
        systems=_words_of(data["systems"]),
        systems_ticked=_words_of(data["systems_ticked"]),
        offered_titles=_titles_in(data["offered_titles"]),
        tracker=_tracker_in(data["tracker"]),
        lamp_left=_word_of(data["lamp_left"]),
    )


def _drawn_from(data: dict) -> Drawn:
    """`_telemetry_from`'s twin for a demo's screen (schema 21): every number a finite one, every
    count a whole one, every word a string and every flag a bool, the screen `screen.from_wire`'s,
    and the housings `geometry.Housing`'s own rules; anything else a malformed frame (`TypeError` or
    `ValueError`, which `decode` makes a `FrameError`)."""
    return Drawn(
        schema=data["schema"],
        phase=data["phase"],
        session_id=_word_of(data["session_id"]),
        trial=_whole(data["trial"]),
        frame=_whole(data["frame"]),
        screen=None if data["screen"] is None else screens.from_wire(data["screen"]),
        windows=tuple(
            DrawnWindow(name=_word_of(w["name"]), x_deg=_real(w["x_deg"]), y_deg=_real(w["y_deg"]),
                        radius_deg=_real(w["radius_deg"]), eye=_word_of(w["eye"]),
                        target=_flag(w["target"]))
            for w in data["windows"]
        ),
        outlines=tuple(
            DrawnOutline(name=_word_of(o["name"]), x_deg=_real(o["x_deg"]), y_deg=_real(o["y_deg"]),
                         size_deg=_real(o["size_deg"]), why=_word_of(o["why"]))
            for o in data["outlines"]
        ),
        viewports=tuple(
            Viewport(eye=_word_of(v["eye"]), width_px=_whole(v["width_px"]),
                     height_px=_whole(v["height_px"]), pitch_cm=_pair(v["pitch_cm"]),
                     distance_cm=_real(v["distance_cm"]), ahead_cm=_pair(v["ahead_cm"]))
            for v in data["viewports"]
        ),
        housings=tuple(
            Housing(left_cm=_real(h["left_cm"]), right_cm=_real(h["right_cm"]),
                    bottom_cm=_real(h["bottom_cm"]), top_cm=_real(h["top_cm"]),
                    margin_cm=_real(h["margin_cm"]))
            for h in data["housings"]
        ),
        stand_in=_flag(data["stand_in"]),
        mask_deg=None if data["mask_deg"] is None else _real(data["mask_deg"]),
        keys=tuple(_word_of(key) for key in data["keys"]),
        vergence_half_deg=_real(data["vergence_half_deg"]),
    )


def _real(value: object) -> float:
    """A wire number a drawing is placed by: finite, and never a bool, or a malformed frame
    (`TypeError`, which `decode` makes a `FrameError`)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise TypeError(f"a drawing's number is a finite one, not {value!r}")
    return float(value)


def _whole(value: object) -> int:
    """A wire count -- a trial's index, a frame, a viewport's pixels: a whole number from 0, never
    a bool, or a malformed frame (`TypeError`)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TypeError(f"a count is a whole number from 0, not {value!r}")
    return value


def _word_of(value: object) -> str:
    """A wire word -- a name, an eye, a reason: a string, or a malformed frame (`TypeError`)."""
    if not isinstance(value, str):
        raise TypeError(f"a name or a reason is a string, not {value!r}")
    return value


def _pair(value: object) -> tuple[float, float]:
    """A wire pair of finite numbers, or a malformed frame (`TypeError`)."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise TypeError(f"a pair is two numbers, not {value!r}")
    return (_real(value[0]), _real(value[1]))


def _flag(value: object) -> bool:
    """A wire flag, which must be a bool: anything else is a malformed frame (`TypeError`, which
    `decode` makes a `FrameError`)."""
    if not isinstance(value, bool):
        raise TypeError(f"a flag is true or false, not {value!r}")
    return value


def _instant_or_none(value: object) -> float | None:
    """A wire instant that may be absent (`Telemetry.left_cage_at`; schema 24): `None`, or a
    number that is not a bool, or a malformed frame (`TypeError`, which `decode` makes a
    `FrameError`). **Not held finite here**: `/health` leaves `out_since` absent for an instant
    that is not finite or cannot be placed, and still answers (the rig readings design §2), so the
    frame beside it is shown rather than refused whole."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"an instant is a number or null, not {value!r}")
    return float(value)


def _nicknames_in(value: object) -> tuple:
    """**The offered animals' Nicknames off the wire** (`Idle.nicknames`; schema 24): a list of
    two-item lists, each a folder and its Nickname, both strings, as a tuple of pairs; anything else
    a malformed frame (`TypeError`, which `decode` makes a `FrameError`)."""
    if not isinstance(value, list):
        raise TypeError(f"the Nicknames are a list of [folder, Nickname] pairs, not {value!r}")
    pairs = []
    for pair in value:
        if not isinstance(pair, list) or len(pair) != 2:
            raise TypeError(f"a Nickname is a [folder, Nickname] pair, not {pair!r}")
        pairs.append((_word_of(pair[0]), _word_of(pair[1])))
    return tuple(pairs)


def _titles_in(value: object) -> tuple:
    """**The offered task files' names and titles off the wire** (`offered_titles`; schema 32): a
    list of three-item lists, each a file, its declared name and its title, all strings, as a tuple
    of triples; anything else a malformed frame (`TypeError`, which `decode` makes a
    `FrameError`)."""
    if not isinstance(value, list):
        raise TypeError(f"the offered titles are a list of [file, name, title], not {value!r}")
    rows = []
    for row in value:
        if not isinstance(row, list) or len(row) != 3:
            raise TypeError(f"an offered title is a [file, name, title] triple, not {row!r}")
        rows.append(tuple(_word_of(word) for word in row))
    return tuple(rows)


def _configs_in(value: object) -> tuple:
    """**The pre-flight's offered configs off the wire** (`Preflight.configs`; schema 32): each a
    mapping of a config's name, title, purpose and version, all strings, and its settings, each a
    name to a finite number that is not a bool or a word; anything else a malformed frame
    (`TypeError` or `ValueError`, which `decode` makes a `FrameError`)."""
    if not isinstance(value, list):
        raise TypeError(f"the offered configs are a list, not {value!r}")
    rows = []
    for row in value:
        settings = row["settings"]
        if not isinstance(settings, dict) or not all(
                isinstance(key, str) and (isinstance(start, str) or _starting_number(start))
                for key, start in settings.items()):
            raise TypeError(f"a config's settings map names to numbers or words, not "
                            f"{settings!r}")
        rows.append(ConfigRow(name=_word_of(row["name"]), title=_word_of(row["title"]),
                              purpose=_word_of(row["purpose"]), version=_word_of(row["version"]),
                              settings=dict(settings),
                              params=_config_params_in(row["params"], settings)))
    return tuple(rows)


#: The keys of one `ConfigSetting` on the wire (schema 32; the paradigms build's Task 9).
_CONFIG_SETTING_KEYS = frozenset({"name", "label", "unit", "low", "high", "step", "whole",
                                  "percent"})


def _config_params_in(value: object, settings: dict) -> tuple:
    """**What the page shows a config's settings by, off the wire** (`ConfigRow.params`; schema 32):
    a list of mappings of exactly `_CONFIG_SETTING_KEYS`, each naming one of the config's settings
    once; its label and unit words, each limit a finite number that is not a bool or `None`, its
    step a finite number above 0, whole and percent flags; anything else a malformed frame
    (`TypeError`, which `decode` makes a `FrameError`)."""
    if not isinstance(value, list):
        raise TypeError(f"a config's settings' rows are a list, not {value!r}")
    rows, seen = [], set()
    for row in value:
        if not isinstance(row, dict) or set(row) != _CONFIG_SETTING_KEYS:
            raise TypeError(f"a config's setting row names {sorted(_CONFIG_SETTING_KEYS)}, not "
                            f"{row!r}")
        name = _word_of(row["name"])
        if name not in settings or name in seen:
            raise TypeError(f"a config's setting row names one of its settings once, not {name!r}")
        seen.add(name)
        for end in ("low", "high"):
            if row[end] is not None and not _starting_number(row[end]):
                raise TypeError(f"a setting's {end} limit is a finite number or none, not "
                                f"{row[end]!r}")
        step = _real(row["step"])
        if step <= 0:
            raise TypeError(f"a step is a number above 0, not {step!r}")
        rows.append(ConfigSetting(
            name=name, label=_word_of(row["label"]), unit=_word_of(row["unit"]),
            low=None if row["low"] is None else float(row["low"]),
            high=None if row["high"] is None else float(row["high"]), step=step,
            whole=_flag(row["whole"]), percent=_flag(row["percent"])))
    return tuple(rows)


def _starting_number(value: object) -> bool:
    """Whether `value` is a finite number that is not a bool, as a config's starting value is."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _destination(value: object) -> str:
    """A staged hand-back's destination on the wire (`Staged.to`): one of the words the rig says,
    or empty; anything else is a malformed frame (`TypeError`, which `decode` makes a
    `FrameError`)."""
    if value not in ("", "conditions", "draw", "run") or not isinstance(value, str):
        raise TypeError(f"a hand-back goes to its conditions, its draw or the run, not {value!r}")
    return value


def _counted(value: object) -> dict:
    """A count by outcome on the wire (`Bars.wrong`, `Bars.left_out`): a mapping, or a malformed
    frame (`TypeError`, which `decode` makes a `FrameError`)."""
    if not isinstance(value, dict):
        raise TypeError(f"a count by outcome is a mapping, not {value!r}")
    return dict(value)


def _staircase_in(data: dict | None) -> StaircaseRow | None:
    """The trainer's panel's staircase off the wire (schema 20), each field read by name."""
    if data is None:
        return None
    return StaircaseRow(setting=data["setting"], levels=tuple(data["levels"]),
                        level=data["level"], held=_flag(data["held"]), down=data["down"],
                        up=data["up"], hardest=data["hardest"])


#: An `EyeFrame`'s fields on the wire (schema 33), exactly these.
_EYE_FIELDS = frozenset({"version", "shift_left", "shift_right", "quality_left", "quality_right",
                         "used", "awaiting", "dots", "miss_left", "miss_right", "set_aside",
                         "seconds", "rewards", "ml", "by_key", "drift_left", "drift_right",
                         "drift_used", "drift_count", "drift_over", "drift_warning",
                         "drift_measured", "shift_why", "automatic", "rerun_suggested", "rerun",
                         "old_miss_left", "old_miss_right", "new_miss_left", "new_miss_right",
                         "old_quality_left", "old_quality_right", "new_quality_left",
                         "new_quality_right", "current", "kind_left", "kind_right",
                         "affine_left", "affine_right", "second_left", "second_right",
                         "start_left", "start_right", "per_dot_left", "per_dot_right", "choices",
                         "settings", "calibrated_at", "log"})
#: An `EyeFrame`'s words for the console's screens (the block's Task 12): each eye's kind of map.
_EYE_WORDS = ("kind_left", "kind_right")
#: Its scores for the console's screens, each degrees or none: both kinds', and the block's first.
_EYE_MISSES = ("affine_left", "affine_right", "second_left", "second_right", "start_left",
               "start_right")
#: Each dot's miss under the map in use, per eye: `(x, y, miss)` triples.
_PER_DOT = ("per_dot_left", "per_dot_right")
#: An `EyeFrame`'s drift offsets, each a pair of degrees or none.
_DRIFTS = ("drift_left", "drift_right", "drift_used")
#: An `EyeFrame`'s old and new maps of a rerun, side by side: misses, then what each is called.
_RERUN_MISSES = ("old_miss_left", "old_miss_right", "new_miss_left", "new_miss_right")
_RERUN_SCORES = _RERUN_MISSES + ("old_quality_left", "old_quality_right", "new_quality_left",
                                 "new_quality_right")


def _eye_in(data: object) -> "EyeFrame | None":
    """The eye's frame off the wire (schema 33), each field checked by its kind: exactly its fields,
    counts whole numbers from 0, places and misses finite numbers, words strings; anything else a
    malformed frame (`TypeError`)."""
    if data is None:
        return None
    if not isinstance(data, dict) or set(data) != _EYE_FIELDS:
        raise TypeError(f"an eye frame is an object of {sorted(_EYE_FIELDS)}, not {data!r}")
    dots = data["dots"]
    if not isinstance(dots, list):
        raise TypeError(f"an eye frame's dots are a list, not {dots!r}")
    shaped = []
    for dot in dots:
        if not isinstance(dot, list) or len(dot) != 6:
            raise TypeError(f"an eye frame's dot is six fields, not {dot!r}")
        shaped.append(EyeDot(_real(dot[0]), _real(dot[1]), _whole(dot[2]), _whole(dot[3]),
                             _whole(dot[4]), _word_of(dot[5])))
    return EyeFrame(
        version=_whole(data["version"]), shift_left=_pair(data["shift_left"]),
        shift_right=_pair(data["shift_right"]), quality_left=_word_of(data["quality_left"]),
        quality_right=_word_of(data["quality_right"]), used=_word_of(data["used"]),
        awaiting=_word_of(data["awaiting"]), dots=tuple(shaped),
        miss_left=None if data["miss_left"] is None else _real(data["miss_left"]),
        miss_right=None if data["miss_right"] is None else _real(data["miss_right"]),
        set_aside=_whole(data["set_aside"]), seconds=_real(data["seconds"]),
        rewards=_whole(data["rewards"]), ml=_real(data["ml"]), by_key=_whole(data["by_key"]),
        **{name: None if data[name] is None else _pair(data[name]) for name in _DRIFTS},
        drift_count=_whole(data["drift_count"]), drift_over=_whole(data["drift_over"]),
        drift_warning=_flag(data["drift_warning"]), drift_measured=_flag(data["drift_measured"]),
        shift_why=_word_of(data["shift_why"]), automatic=_flag(data["automatic"]),
        rerun_suggested=_flag(data["rerun_suggested"]), rerun=_word_of(data["rerun"]),
        **{name: None if data[name] is None else _real(data[name]) for name in _RERUN_MISSES},
        **{name: _word_of(data[name]) for name in _RERUN_SCORES if name not in _RERUN_MISSES},
        current=None if data["current"] is None else _pair(data["current"]),
        **{name: _word_of(data[name]) for name in _EYE_WORDS},
        **{name: None if data[name] is None else _real(data[name]) for name in _EYE_MISSES},
        **{name: tuple(_dot_miss(row) for row in _listed_of(data[name])) for name in _PER_DOT},
        choices=tuple(_choice_row(row) for row in _listed_of(data["choices"])),
        settings=tuple(_setting_row(row) for row in _listed_of(data["settings"])),
        calibrated_at=None if data["calibrated_at"] is None else _real(data["calibrated_at"]),
        log=tuple(_log_row(row) for row in _listed_of(data["log"])))


def _listed_of(value: object) -> list:
    """A wire list, or a malformed frame (`TypeError`)."""
    if not isinstance(value, list):
        raise TypeError(f"an eye frame's rows are a list, not {value!r}")
    return value


def _dot_miss(value: object) -> tuple[float, float, float, float, float]:
    """A dot's miss off the wire (`EyeFrame.per_dot_*`): its place, the miss, and where the map
    puts the gaze there, five finite numbers."""
    if not isinstance(value, list) or len(value) != 5:
        raise TypeError(f"a dot's miss is its place, the miss and where the map puts the gaze, "
                        f"not {value!r}")
    return tuple(_real(one) for one in value)


def _choice_row(value: object) -> tuple[str, str, str]:
    """A poor result's choice off the wire (`EyeFrame.choices`): one of `EYE_CHOICES`, the eyes
    the tasks would use (`""` where decided after it), and what it would do."""
    if (not isinstance(value, list) or len(value) != 3 or value[0] not in EYE_CHOICES
            or value[1] not in ("", "both", "left", "right", "none")):
        raise TypeError(f"a poor result's choice is its word, the eyes and what it does, not "
                        f"{value!r}")
    return (value[0], value[1], _word_of(value[2]))


def _setting_row(value: object) -> tuple[str, object]:
    """One of the block's or drift's settings off the wire (`EyeFrame.settings`): its name, and a
    flag, a whole number, or a finite number."""
    if not isinstance(value, list) or len(value) != 2:
        raise TypeError(f"a setting is its name and its value, not {value!r}")
    name, held = _word_of(value[0]), value[1]
    return (name, held if isinstance(held, (bool, int)) else _real(held))


def _log_row(value: object) -> EyeLogRow:
    """One correction off the wire (`EyeFrame.log`), each field checked by its kind."""
    if not isinstance(value, list) or len(value) != 8:
        raise TypeError(f"a correction is eight fields, not {value!r}")
    at, trial, what, left, right, by, was, now = value
    return EyeLogRow(_real(at), None if trial is None else _whole(trial), _word_of(what),
                     None if left is None else _pair(left), None if right is None else _pair(right),
                     _word_of(by), _whole(was), _whole(now))


def _display_in(data: object) -> DisplayRow | None:
    """The display's row off the wire (schema 25), each field checked by its kind: exactly its
    fields, the counts whole numbers 0 or above, the refresh above 0, the format a word and the two
    flags bools; anything else a malformed frame (`TypeError`)."""
    if data is None:
        return None
    if not isinstance(data, dict) or sorted(data) != sorted(_DISPLAY_FIELDS):
        raise TypeError(f"the display's row carries {', '.join(_DISPLAY_FIELDS)}, not "
                        f"{_quoted(data)}")
    for name in ("refresh_mhz", "late_last_trial", "late_session", "unread_last_trial",
                 "unread_session", "missed_last_trial", "missed_session"):
        value = data[name]
        if isinstance(value, bool) or not isinstance(value, int) or value < (
                1 if name == "refresh_mhz" else 0):
            raise TypeError(f"the display's {name} is a whole number, not {_quoted(value)}")
    if not isinstance(data["format"], str):
        raise TypeError(f"the display's format is a word, not {_quoted(data['format'])}")
    return DisplayRow(**{**{name: data[name] for name in _DISPLAY_FIELDS},
                         "development": _flag(data["development"]), "alive": _flag(data["alive"])})


def _bars_in(data: dict | None) -> Bars | None:
    """The trainer's panel's last answers off the wire (schema 20), each field read by name."""
    if data is None:
        return None
    return Bars(**{**{name: data[name] for name in _BARS_FIELDS},
                   "wrong": _counted(data["wrong"]), "left_out": _counted(data["left_out"])})


#: The fields of a group on the wire (`GroupRow`; schema 23), every one, nothing more.
_GROUP_FIELDS = frozenset({"name", "settings", "sentence", "section"})


def _groups_in(data: object) -> tuple:
    """**The task's groups off the wire** (`Telemetry.groups`; schema 23): a list of groups, each
    a mapping of exactly `_GROUP_FIELDS` -- its title and section words, its settings a list of one
    or more names, its sentence a word or `None` -- else a malformed frame (`TypeError`, which
    `decode` makes a `FrameError`): the page builds a box's fields from them."""
    if not isinstance(data, list):
        raise TypeError(f"a frame's groups are a list, not {data!r}")
    groups = []
    for group in data:
        if not isinstance(group, dict) or set(group) != _GROUP_FIELDS:
            raise TypeError(f"a group is its name, settings, sentence and section, not {group!r}")
        settings = group["settings"]
        if (not isinstance(settings, list) or not settings
                or not all(isinstance(name, str) and name for name in settings)):
            raise TypeError(f"a group's settings are one or more names, not {settings!r}")
        sentence = group["sentence"]
        if sentence is not None:
            _word_of(sentence)
        if not _word_of(group["name"]):
            raise TypeError("a group's name is a word, not empty")
        groups.append(GroupRow(name=group["name"], settings=tuple(settings), sentence=sentence,
                               section=_word_of(group["section"])))
    return tuple(groups)


#: The fields of an answer to a draft on the wire (`Judged`; schema 27), every one, nothing more.
_JUDGED_FIELDS = frozenset({"asker", "seq", "at_trial", "state", "new", "cleared", "refused"})


def _judged_in(data: object) -> tuple:
    """**The rig's answers to drafts off the wire** (`Telemetry.judged`; schema 27): a list of
    answers, each a mapping of exactly `_JUDGED_FIELDS` -- its asker (`ASKER`), its draft's count
    and the trial it was judged before, whole numbers that are not `bool`s, its state one of
    `JUDGED_STATES`, its findings lists of words, its refusal a word or `None` -- else a malformed
    frame (`TypeError`, which `decode` makes a `FrameError`): the page shows their words."""
    if not isinstance(data, list):
        raise TypeError(f"a frame's answers to drafts are a list, not {_quoted(data)}")
    answers = []
    for answer in data:
        if not isinstance(answer, dict) or set(answer) != _JUDGED_FIELDS:
            raise TypeError(f"an answer to a draft is its {', '.join(sorted(_JUDGED_FIELDS))}, "
                            f"not {_quoted(answer)}")
        asker, state, refused = answer["asker"], answer["state"], answer["refused"]
        if not isinstance(asker, str) or ASKER.fullmatch(asker) is None:
            raise TypeError(f"an answer's asker is sixteen lowercase hex digits, not "
                            f"{_quoted(asker)}")
        for key in ("seq", "at_trial"):
            if isinstance(answer[key], bool) or not isinstance(answer[key], int):
                raise TypeError(f"an answer's {key} is a whole number, not {_quoted(answer[key])}")
        if state not in JUDGED_STATES:
            raise TypeError(f"an answer's state is one of {', '.join(JUDGED_STATES)}, not "
                            f"{_quoted(state)}")
        if refused is not None and not isinstance(refused, str):
            raise TypeError(f"an answer's refusal is a sentence or nothing, not {_quoted(refused)}")
        answers.append(Judged(asker=asker, seq=answer["seq"], at_trial=answer["at_trial"],
                              state=state, new=_words_of(answer["new"]),
                              cleared=_words_of(answer["cleared"]), refused=refused))
    return tuple(answers)


def _drawings_in(data: object) -> dict | None:
    """**The run's description off the wire** (`Telemetry.drawings`; schema 27): a mapping with a
    whole-number `version` (not a `bool`), as made; anything else reads as none, never a malformed
    frame -- the drawings are a display's, read by the page alone, and a frame's welfare numbers
    are shown whatever its description holds."""
    if not isinstance(data, dict):
        return None
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int):
        return None
    return data


def _pooled_in(data: dict | None) -> Pooled | None:
    """The trainer's panel's pool off the wire (schema 20), each field read by name."""
    if data is None:
        return None
    return Pooled(setting=data["setting"], pairings=tuple(data["pairings"]), value=data["value"])


def _telemetry_from(data: dict) -> Telemetry:
    """The field-by-field rebuild `decode` used to do inline. Split out so `decode`
    can wrap only this part's `KeyError`/`TypeError` in `FrameError` -- the schema
    check above it must not be, since `SchemaMismatch` already is one."""
    return Telemetry(
        schema=data["schema"],
        session_id=data["session_id"],
        subject=data["subject"],
        trial_index=data["trial_index"],
        block=data["block"],
        stopped_because=data["stopped_because"],
        stop_kind=data["stop_kind"],
        phase=data["phase"],
        fluid_session_ml=data["fluid_session_ml"],
        fluid_today_ml=data["fluid_today_ml"],
        shortfall_ml=data["shortfall_ml"],
        out_of_cage_seconds=data["out_of_cage_seconds"],
        chair_seconds=data["chair_seconds"],
        in_session_seconds=data["in_session_seconds"],
        deployment=data["deployment"],
        duration_warning=data["duration_warning"],
        outcomes=data["outcomes"],
        hangs=data["hangs"],
        owed=data["owed"],
        staged=tuple(Staged(**{**s, "by": actors.from_map(s["by"]),
                                 "overrides": tuple(s["overrides"]),
                                 "hands_back": _flag(s["hands_back"]),
                                 "to": _destination(s["to"]),
                                 "cid": _cid_of(s["cid"]),
                                 "warnings": _words_of(s["warnings"])})
                     for s in data["staged"]),
        refusals=tuple(_refused_in(r) for r in data["refusals"]),
        refusals_dropped=data["refusals_dropped"],
        task=data["task"],
        allocation=data["allocation"],
        bounds_config=data["bounds_config"],
        params=tuple(_row_in(p) for p in data["params"]),
        floor_ml=data["floor_ml"],
        out_of_cage_limit_s=data["out_of_cage_limit_s"],
        wall_at=data["wall_at"],
        last_reward_at=data["last_reward_at"],
        recent_outcomes=tuple(data["recent_outcomes"]),
        paused_at=data["paused_at"],
        scheduled_stop=(
            None
            if data["scheduled_stop"] is None
            else ScheduledStop(
                **{**data["scheduled_stop"], "by": actors.from_map(data["scheduled_stop"]["by"])}
            )
        ),
        controls=tuple(
            Control(**{**c, "by": None if c["by"] is None else actors.from_map(c["by"])})
            for c in data["controls"]
        ),
        controls_dropped=data["controls_dropped"],
        view=data["view"],
        half_ipd_cm=data["half_ipd_cm"],
        run_index=data["run_index"],
        service=data["service"],
        preflight=(
            None
            if data["preflight"] is None
            else Preflight(
                task=data["preflight"]["task"],
                items=tuple(PreflightItem(**i) for i in data["preflight"]["items"]),
                plan=data["preflight"]["plan"],
                plans=tuple(data["preflight"]["plans"]),
                start_block=data["preflight"]["start_block"],
                stages=tuple(StageRow(**{**s, "levels": tuple(s["levels"])})
                             for s in data["preflight"]["stages"]),
                pool=(None if data["preflight"]["pool"] is None else PoolRow(
                    **{**data["preflight"]["pool"],
                       "pairings": tuple(data["preflight"]["pool"]["pairings"])})),
                previous=data["preflight"]["previous"],
                continues=data["preflight"]["continues"],
                missing=tuple(_word_of(name) for name in data["preflight"]["missing"]),
                missing_unit=_word_of(data["preflight"]["missing_unit"]),
                added=_added_rows_in(data["preflight"]["added"]),
                reward_sizes=(None if data["preflight"]["reward_sizes"] is None
                              else _word_of(data["preflight"]["reward_sizes"])),
                sizes=_size_rows_in(data["preflight"]["sizes"]),
                configs=_configs_in(data["preflight"]["configs"]),
                configs_unread=_words_of(data["preflight"]["configs_unread"]),
                continues_config=(None if data["preflight"]["continues_config"] is None
                                  else _word_of(data["preflight"]["continues_config"])),
            )
        ),
        question=_question_in(data["question"]),
        offered_tasks=tuple(data["offered_tasks"]),
        offered_titles=_titles_in(data["offered_titles"]),
        performance=_performance_in(data["performance"]),
        returned_at=data["returned_at"],
        resumed_at=data["resumed_at"],
        session_kind=data["session_kind"],
        calibration=data["calibration"],
        warnings=_warnings_in(data["warnings"]),
        shortfalls=tuple(
            ShortfallRow(**{**s, "by": None if s["by"] is None else actors.from_map(s["by"])})
            for s in data["shortfalls"]
        ),
        drumming=data["drumming"],
        clearable=data["clearable"],
        clearing=data["clearing"],
        first_answers=data["first_answers"],
        conditions=tuple(ConditionRow(**row) for row in data["conditions"]),
        trials=data["trials"],
        aids=tuple(data["aids"]),
        rule=data["rule"],
        past_targets=data["past_targets"],
        plan=data["plan"],
        next_block=data["next_block"],
        block_left_s=data["block_left_s"],
        run_left_s=data["run_left_s"],
        trials_to_run=data["trials_to_run"],
        passed_at=data["passed_at"],
        fell_back=data["fell_back"],
        moments=tuple(MomentRow(**{**m, "changes": tuple(m["changes"])})
                      for m in data["moments"]),
        eased=tuple(data["eased"]),
        suggestion=(None if data["suggestion"] is None
                    else Suggestion(**data["suggestion"])),
        widen=None if data["widen"] is None else Suggestion(**data["widen"]),
        staircase=_staircase_in(data["staircase"]),
        bars=_bars_in(data["bars"]),
        pool=_pooled_in(data["pool"]),
        demo=_flag(data["demo"]),
        shaping=_word_of(data["shaping"]),
        full_task=_flag(data["full_task"]),
        groups=_groups_in(data["groups"]),
        withdrawals=_cids_of(data["withdrawals"]),
        left_cage_at=_instant_or_none(data["left_cage_at"]),
        nickname=None if data["nickname"] is None else _word_of(data["nickname"]),
        display=_display_in(data["display"]),
        judged=_judged_in(data["judged"]),
        drawings=_drawings_in(data["drawings"]),
        hand_sizes=_hand_sizes_in(data["hand_sizes"]),
        reward_sizes=_word_of(data["reward_sizes"]),
        task_amounts_changed_from=(None if data["task_amounts_changed_from"] is None
                                   else _whole(data["task_amounts_changed_from"])),
        tokens=_tokens_in(data["tokens"]),
        eye=_eye_in(data["eye"]),
        tracker=_tracker_in(data["tracker"]),
        lamp_left=_word_of(data["lamp_left"]),
    )


def _signed(value: object) -> int:
    """A wire whole number of either sign -- a token balance: an `int`, never a bool, or a
    malformed frame (`TypeError`)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"a token count is a whole number, not {value!r}")
    return value


def _tokens_in(value: object) -> "TokenState | None":
    """**The run's tokens, off the wire** (`Telemetry.tokens`; schema 31): `None`, or a map of
    `balance` (a whole number of either sign, or `None`), `held` (from 0), `waiting` (either
    sign), `since_exchange` and `debt_trials` (each from 0, or `None`), else a malformed frame
    (`TypeError`)."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"balance", "held", "waiting",
                                                     "since_exchange", "debt_trials"}:
        raise TypeError(f"a run's tokens are its balance, held, waiting, trials since an exchange "
                        f"and debt, not {value!r}")
    return TokenState(balance=None if value["balance"] is None else _signed(value["balance"]),
                      held=_whole(value["held"]), waiting=_signed(value["waiting"]),
                      since_exchange=(None if value["since_exchange"] is None
                                      else _whole(value["since_exchange"])),
                      debt_trials=(None if value["debt_trials"] is None
                                   else _whole(value["debt_trials"])))


_SIZE_ROW = ("name", "ml", "maximum", "unit", "capped", "uncapped_ml", "doses", "base",
             "multiple", "unused")


def _size_rows_in(value: object) -> tuple:
    """**The sizes a run's start page lists, off the wire** (`Preflight.sizes`; schema 31): a list
    of `SizeRow` maps, each checked, or a malformed frame (`TypeError`)."""
    if not isinstance(value, list):
        raise TypeError(f"a pre-flight's sizes are a list, not {value!r}")
    rows = []
    for row in value:
        if not isinstance(row, dict) or set(row) != set(_SIZE_ROW):
            raise TypeError(f"a pre-flight's size is {', '.join(_SIZE_ROW)}, not {row!r}")
        rows.append(SizeRow(
            name=_word_of(row["name"]), ml=_real(row["ml"]), maximum=_real(row["maximum"]),
            unit=_word_of(row["unit"]), capped=_flag(row["capped"]),
            uncapped_ml=_real(row["uncapped_ml"]),
            doses=None if row["doses"] is None else _whole(row["doses"]),
            base=None if row["base"] is None else _word_of(row["base"]),
            multiple=None if row["multiple"] is None else _real(row["multiple"]),
            unused=None if row["unused"] is None else _real(row["unused"])))
    return tuple(rows)


def _added_rows_in(value: object) -> tuple:
    """**The sizes added, off the wire** (`Preflight.added`; schema 31; the PI's ruling R-E): a list
    of `{name, value, maximum, unit}`, each checked, or a malformed frame (`TypeError`)."""
    if not isinstance(value, list):
        raise TypeError(f"a pre-flight's added sizes are a list, not {value!r}")
    rows = []
    for row in value:
        if not isinstance(row, dict) or set(row) != {"name", "value", "maximum", "unit"}:
            raise TypeError(f"an added size is its name, value, maximum and unit, not {row!r}")
        rows.append(AddedRow(name=_word_of(row["name"]), value=_real(row["value"]),
                             maximum=_real(row["maximum"]), unit=_word_of(row["unit"])))
    return tuple(rows)


def _hand_sizes_in(value: object) -> tuple:
    """**The sizes a hand reward may name, off the wire** (`Telemetry.hand_sizes`; schema 31): a
    list of `{name, ml, capped}`, each checked, or a malformed frame (`TypeError`)."""
    if not isinstance(value, list):
        raise TypeError(f"the hand reward's sizes are a list, not {value!r}")
    sizes = []
    for row in value:
        if not isinstance(row, dict) or set(row) != {"name", "ml", "capped"}:
            raise TypeError(f"a hand reward's size is its name, ml and capped, not {row!r}")
        sizes.append(HandSize(name=_word_of(row["name"]), ml=_real(row["ml"]),
                              capped=_flag(row["capped"])))
    return tuple(sizes)


@dataclass(frozen=True, slots=True)
class SetParameter:
    """A parameter change offered by a console. Validated by `Session.set`, which is
    the one write path -- this carries the request, never a second validator.

    **`value` is a `float` or, for a categorical parameter, a `str`** -- and since
    M8 (P4d-2b b2a) the wire enforces the type before this object exists
    (`_setting`). Whether the value is in range, or one of the choices, stays
    `Session.set`'s question."""

    #: The command's kind on the wire, and what a refusal of it is filed under
    #: when it names no parameter (P4d-2b b2a). A class attribute, not a field.
    KIND: ClassVar[str] = "set"

    name: str
    value: float | str
    by: Actor
    #: **The command id the page made for this press** (schema 23; the console interface design's
    #: goal 4): printable text of 1 to `CID_LIMIT` characters, carried beside the command's fields
    #: and never inside a value (`_cid`, not `_setting`), which the verdict echoes (`Staged.cid`,
    #: `Refused.cid`); `None` where the sender made none.
    cid: str | None = None


@dataclass(frozen=True, slots=True)
class Stop:
    """End the session at the next trial boundary. **Never mid-trial**: a trial the
    animal completed must not be aborted, which is the rule `welfare.Rig` follows for
    pump faults."""

    KIND: ClassVar[str] = "stop"

    by: Actor


@dataclass(frozen=True, slots=True)
class Pause:
    """Hold the session at the next trial boundary (P4d-2b spec §5.1): no trial runs
    and the task rewards nothing until `Resume` -- a person may give a `ManualReward`
    meanwhile (PI, 2026-09-28) -- while the out-of-cage clock keeps running and still
    ends the session. `taskd.Session._hold` is what it does."""

    KIND: ClassVar[str] = "pause"

    by: Actor


@dataclass(frozen=True, slots=True)
class Resume:
    """End a pause: trials run again from the next pass of the loop, with any setting
    staged while paused applied first (P4d-2b spec §5.1)."""

    KIND: ClassVar[str] = "resume"

    by: Actor


@dataclass(frozen=True, slots=True)
class Mark:
    """The **note** half of an operator's mark (P4d-2b spec §5.1).

    The mark itself is a signal on its own socket -- `mark`, eight bytes, sent the
    moment M is pressed and stamped by `taskd` in the frame it arrives, with the
    `OPERATOR_MARK` event code strobed in that frame. This command follows it on the
    ordinary command path, is drained at the next boundary like every command, and is
    joined to its stamp by `mark`.

    - `mark`: the signal's number, `1` to `2**64 - 1`; `0` is never a mark (it is
      what `Link.mark_signal` answers when none is waiting).
    - `note`: what the person typed after pressing M; empty when they pressed Esc.
    - `pressed_at`: when M was pressed, **on the browser's clock**, POSIX seconds;
      `None` when the console that sent this never knew.
    - `received_at`: when `wlx serve` received the signal, **on its host's clock**;
      `None` when this `wlx serve` was restarted between the signal and the note.

    The two instants are on two clocks and the stamp is on a third (the session's
    anchored one); the record keeps all three and their gaps, and hides neither.
    """

    KIND: ClassVar[str] = "mark"

    mark: int
    note: str
    by: Actor
    pressed_at: float | None
    received_at: float | None


@dataclass(frozen=True, slots=True)
class ScheduleStop:
    """Stop the session later, held by `taskd` so a closed page cannot lose it (P4d-2b
    spec §5.1). One of three `kind`s, each with its `value`:

    - `"clock"`: `"HH:MM"`, 24-hour; `taskd` stops at the next occurrence of that
      time on the session's anchored clock, within 24 hours.
    - `"trials"`: a whole number of further trials, counted from when `taskd`
      accepts the schedule.
    - `"fluid"`: mL this session, as `welfare.session_total()` reports it.

    `check_schedule` is the rule for what `value` may be. A new schedule replaces the
    one before it."""

    KIND: ClassVar[str] = "schedule"

    kind: str
    value: str | int | float
    by: Actor


@dataclass(frozen=True, slots=True)
class CancelScheduledStop:
    """Remove the scheduled stop, if there is one."""

    KIND: ClassVar[str] = "cancel"

    by: Actor


@dataclass(frozen=True, slots=True)
class ManualReward:
    """One press of the page's *give reward* (P4d-2b b2a, amended 2026-09-28; the PI: "I
    want to be able to give manual rewards during pause").

    **One press, one reward, the size a correct trial pays** -- the PI's answer to how
    much, "Same as a correct trial" -- so it carries who pressed it and nothing else:
    the size is the bounded config's `reward_correct`, read by `taskd` when it gives
    the reward, and nothing a console sends can set it. `taskd.Session._manual_reward`
    gives it while the session is held paused and, in a `wlx taskd` session, between
    runs and while the return is awaited (P4d-2b spec §6.0), and refuses it with a
    sentence at any other time: during a trial it waits on XC-157, with no session open
    on XC-158, and after a `wlx run` session's run on XC-184. **Never sent twice**:
    `wlx serve` answers one it cannot confirm *unknown*, and nothing on the command path
    re-sends a command.

    **And since the reward structure (schema 31; its design's §11, item 8, the PI, 2026-12-19) it
    may name a size**: `size` `None`, the button, gives `reward_correct` as above; a name, one of
    the list beside it, gives that size at its amount now, which must be one the session uses
    (`taskd.Session.sizes_used`), or it is refused with nothing given. The amount is still the
    rig's, never the console's: a press names a size, never mL."""

    KIND: ClassVar[str] = "reward"

    by: Actor
    size: str | None = None


@dataclass(frozen=True, slots=True)
class AddSize:
    """**A person's answer to the ask for a missing size** (the reward structure's §8, item 10;
    the PI, 2026-12-19, "Any signed-in person, warn high"): a size the run's task pays and the
    animal's limits lack (`Preflight.missing`), its starting `value` and its `maximum`, in the unit
    the session pays in (`Preflight.missing_unit`), and whether the person accepted the warning on
    a maximum above 10 mL per reward (`accept_high`). Between runs of a `wlx taskd` session it goes
    to the session (`taskd.Session`), whose `sizes.ask` checks and saves it with who and when, or
    refuses it with nothing saved. **The wire checks only its shape** (`_command_from`): a name, two
    numbers and a flag; what the numbers may be is `sizes.ask`'s to say, the one copy of item
    10's checks (the controller's ruling F9)."""

    KIND: ClassVar[str] = "add_size"

    by: Actor
    name: str
    value: float
    maximum: float
    accept_high: bool


#: **The most tokens one hand-token press gives or takes** (`HandTokens.count`): a press is a
#: person's correction of a count, and a number past this is a typo, refused on the wire. A
#: housekeeping bound, not a welfare one: a token moves no fluid, and the bank's maximum holds a give.
HAND_TOKENS_LIMIT = 100


@dataclass(frozen=True, slots=True)
class HandTokens:
    """**A person gives or takes tokens from the console** (the token economy design's §9, item T4;
    the reward structure plan's Task 17; the PI, 2026-12-19: "give or take from the console,
    recorded with who, shown on screen"): `count` tokens, above 0 to give, below to take, from 1 to
    `HAND_TOKENS_LIMIT` either way. **Applied at the next trial boundary** (`taskd.Session
    ._hand_tokens`), as a setting is, so no trial's count changes under it; given between runs, it
    waits for the next run. A take below zero follows the task's debt rule. Moves no fluid."""

    KIND: ClassVar[str] = "tokens"

    by: Actor
    count: int


@dataclass(frozen=True, slots=True)
class PayOut:
    """**A person pays out the tokens held** (the PI, 2026-12-20: a block ended early, by a person's
    stop or a welfare limit, never pays its end-of-block exchange automatically; "paying early should
    be explicitly clicked by the experimenter, not done auto"): the run's balance, or the tokens a
    run that ended holds, exchanged as one exchange through the trial's table (`exchange.pay_out`),
    charged and held to the animal's limits as any exchange is, and recorded with who
    (`taskd.Session._pay_out`). Carries who clicked it and nothing else: the amount is the rig's."""

    KIND: ClassVar[str] = "pay_out"

    by: Actor


#: **The pump retry wait an open that sends none takes** (`KioskOpen.pump_retry_s`), in seconds:
#: `kiosk.Settings.pump_retry_s`'s default, the PI's ten minutes (2026-12-10).
PUMP_RETRY_S = 600.0


@dataclass(frozen=True, slots=True)
class KioskOpen:
    """**A kiosk session's open** (the kiosk design §5.2, §5.8; its plan's Task 7), the block an
    `OpenSession` carries for one: the cage and group the kiosk serves (D19), the group's enrolled
    animals and the console's roster (none: any enrolled animal), and the kiosk's settings at the
    start, each an engineering default, unmeasured (`kiosk.Settings`, whose rule the wire holds them
    to): the confirmation threshold, the walk-away grace in seconds, and the unknown-face frames
    kept, a count and bytes; and **the doses a manual press gives**, `manual_doses`, a whole
    number from 1, still capped by each animal's ceiling (`welfare.manual_cap`): three to start,
    the PI's number, and a console setting since XC-643 (the PI, 2026-12-07, asked in the UI:
    "Approve"). **On the wire only with `deployment` `cage_side`**, and `cage_side` only with it
    (`_command_from`; the PI's welfare approval of 2026-12-06, item 7). And **how wide a finger is
    on the panel**, `finger_mm` (`kiosk.Settings.finger_mm`; the kiosk plan's Task 13b), `None`
    where an open sends none, so the kiosk judges by its placeholder (`touch.FINGER_MM`) and
    records that none was sent (the Task 13b review's concern 3); a real
    kiosk's open passes it on (`service.Service._open`; the PI, 2026-12-07, asked in the UI:
    "Approve (Recommended)"), as a demo kiosk's does. It feeds only the `dot-under-finger`
    warning. And **how long a pump that failed a dose keeps the kiosk paused before the next dose
    tries it**, `pump_retry_s` (`kiosk.Settings.pump_retry_s`, its form `kiosk.SETTING_FORMS`; the PI, 2026-12-10, "Retry after a set time", and his approval of
    `service.Service._open` passing it the same day, "Approve"): ten minutes where an open sends
    none (`PUMP_RETRY_S`)."""

    cage: str
    group: str
    enrolled: tuple[str, ...]
    roster: tuple[str, ...]
    threshold: float
    grace_s: float
    frames: int
    frame_bytes: int
    manual_doses: int
    finger_mm: float | None = None
    pump_retry_s: float = PUMP_RETRY_S


@dataclass(frozen=True, slots=True)
class OpenSession:
    """Open a session in `wlx taskd` (P4d-2b spec §6.2): who sends it, the session id,
    the animal (a folder under `--subjects`), the deployment (`rig_fixed` or
    `rig_chaired`), the setup (`direct` or `stereoscope`), what the session is for,
    training, piloting or recording (engine spec §19.1), the departure **as typed**,
    the fluid already given today or `None`, and the answer to a far departure --
    `None`, `"confirm"`, or `"amend"` with the corrected time as typed and a reason --
    and the warnings the person accepted for the session, each its code and its sentence
    (engine spec §19.3; the engine B plan, call 25). **The session id is `""` for a real
    session** (XC-460): its number comes from the sync box, and a typed one is refused
    (`service.Service._session_for`); a demo's is its own."""

    KIND: ClassVar[str] = "open"

    by: Actor
    session_id: str
    animal: str
    deployment: str
    view: str
    session_kind: str
    departure: str
    delivered_today: float | None
    answer: str | None
    amend_to: str | None
    amend_reason: str
    accepted: tuple
    #: **Whether the session opened is a demo** (demo mode §3.1, §8): the mouse its eye, the
    #: simulated card and pump its apparatus, `testmonk` its animal, its folder apart from the real
    #: sessions. `wlx taskd --demo` makes every open one (`service.Service._route`). On the wire since
    #: demo mode's Task 9 (`_encode_command`, `_command_from`, `serve.parse_command`): `open`'s
    #: `demo`, true or false, false where it is absent; the page's demo box sends it.
    demo: bool = False
    #: **A kiosk session's block** (`KioskOpen`; the kiosk plan's Task 7), or `None` for a rig's. A
    #: kiosk open names no animal, departure, fluid or answer (`animal` and `departure` `""`, the
    #: rest `None`): its animals are its group's, and none leaves its cage.
    kiosk: KioskOpen | None = None
    #: **The systems recording this session** (XC-356): the New session dialog's ticks, each from
    #: `handoff.SYSTEMS`, which the data pipeline waits for before it takes the session in. `None`,
    #: from a sender that names none, is the rig's own ticks (`service.Service._systems_ticked`). A
    #: demo's and a kiosk's are not read.
    systems: tuple[str, ...] | None = None
    #: Where it came from (schema 34; `came_from`), which goes into the record with the head it says.
    where: str = ""
    #: `TrackerFrame.changes` as the page had it at the person's click (schema 34): the form's
    #: head-fixed goes to the eye tracker only if nothing has changed since (`xgaze.Tracker.open`).
    confirmed: PageShown | None = None


@dataclass(frozen=True, slots=True)
class CheckRun:
    """Take a run's pre-flight without starting it (spec §6.2: "Pre-flight is shown
    before the run starts"): a task file under `--tasks`, its starting values, and since
    engine build C2b the plan it would play, by its name in the task (`None`, the plain run)."""

    KIND: ClassVar[str] = "check"

    by: Actor
    task: str
    values: dict
    plan: str | None = None
    #: The block of `plan` the run would start at, by its name, or `None` for the first (the
    #: pop-out search build's Task 6).
    start_block: str | None = None


@dataclass(frozen=True, slots=True)
class StartRun:
    """Start a run: its task, starting values and trial count, and **the unknown
    pre-flight items this person acknowledges, by name** (S9a §10). The service takes
    the pre-flight again when this arrives, and starts nothing unless it passes. **And
    the plan it plays** (engine spec §13.1; engine build C2b), by its name in the task, or
    `None` for the plain run of `trials` trials; a planned run's lengths are its plan's."""

    KIND: ClassVar[str] = "start"

    by: Actor
    task: str
    values: dict
    trials: int
    acknowledged: tuple
    plan: str | None = None
    #: The block of `plan` the run starts at, by its name, or `None` for the first (the pop-out
    #: search build's Task 6; its design §3.6, "the trainer picks").
    start_block: str | None = None
    #: **The config the run is started from** (schema 32; the paradigms build's Task 7; its design
    #: §5.8), by its name within the task, or `None` for the task's own starting values. Held to
    #: the one name rule (`task.NAME_RULE`) as it arrives; the config's values travel in `values`
    #: as any starting value does, and the service judges the name before `Service._start`, which
    #: never sees it (`Service._route`).
    config: str | None = None


@dataclass(frozen=True, slots=True)
class EndSession:
    """End a session (spec §6.2): stop a run in progress, release the head, and record
    the return -- `returned` as typed, or `None` to end the runs and give it later;
    `confirm` for a far one. While no session is open, `session_id` names a stranded
    session to record the return of; otherwise it may name the open one or be `None`."""

    KIND: ClassVar[str] = "end"

    by: Actor
    session_id: str | None
    returned: str | None
    confirm: bool


@dataclass(frozen=True, slots=True)
class ResumeSession:
    """Resume a stranded session (XC-026 spec §5), named by its id, from the page."""

    KIND: ClassVar[str] = "resume_session"

    by: Actor
    session_id: str


@dataclass(frozen=True, slots=True)
class ClearOwed:
    """**Clear one trial of a condition's debt** in the open block, or with `rest` all it still owes
    (the PI, 2026-10-11: "there should be some way in the console to manually advance beyond or
    clear a specific trial in the count"; *the rest*, the engine C2a plan's science review, D5): the
    condition owes one trial fewer, or none, a repeat of it waiting or a drum's trial waiting is
    dropped, its failed tries in a row start over (the PI, 2026-10-18), and the run's end row
    records it as a shortfall with who cleared it (engine spec §16.6;
    `scheduler.Scheduler.clear`). `taskd` refuses it, with the sentence, while *clear* is off
    (`Training`), where the block has no such condition and where the condition owes nothing."""

    KIND: ClassVar[str] = "clear"

    condition: str
    by: Actor
    rest: bool = False


@dataclass(frozen=True, slots=True)
class Drum:
    """**Switch drumming** (the PI, 2026-10-11: drumming, "a training tool ... where a trial is
    repeated until correct", switched on per block or run by the trainer, and recorded): `scope`
    `"block"` or `"run"`, every trial that is not correct coming back at once until it is, or
    `"off"` until the block ends (`scheduler.DRUM_SCOPES`; `Scheduler.drum`)."""

    KIND: ClassVar[str] = "drum"

    scope: str
    by: Actor


@dataclass(frozen=True, slots=True)
class Training:
    """**Switch a training setting on or off** for the rest of the run (the PI, 2026-10-18):
    `setting` `"clear"`, the training aid that lets a person clear a trial from the count, off by
    default, or `"first_answers"`, whether a percentage rule judges only each drummed trial's first
    answer (`scheduler.TRAINING`; `Scheduler.train`). Recorded with who switched it."""

    KIND: ClassVar[str] = "training"

    setting: str
    on: bool
    by: Actor


@dataclass(frozen=True, slots=True)
class Shaping:
    """**Move the training switch** (the console settings design's §8; the PI, 2026-11-16: "both, a
    freeze training option and a full task option"): `position` one of `task.SHAPING` -- `"on"`,
    training as declared; `"frozen"`, the stage, the staircases' levels and the pool's pairings
    held, no move, no suggestion and no step, its trials counted toward no bar; `"full"`, the
    plan's full task (`task.Plan.full`) -- staged to the next trial, recorded as a `shaping` change
    row and revertible (`taskd.Session._shaping`). Recorded with who moved it."""

    KIND: ClassVar[str] = "shaping"

    position: str
    by: Actor


@dataclass(frozen=True, slots=True)
class NextBlock:
    """**Move the run on to its next block** (engine build C2b; the PI, 2026-10-19, "'Next' and
    'back one'": "Both directions by hand, each recorded with who"): the block its plan's order
    gives next, a training progression's next stage up, at the boundary the command reaches, or
    at once while paused (`scheduler.Scheduler.move`). **`suggestion`, the rig's suggestion it
    confirms** (the pop-out search build, 2026-11-07; the PI, "Rig suggests, trainer confirms"):
    the id of the `suggested` change row it answers (`Telemetry.suggestion`'s `change`), a whole
    number from 1, refused by the session with a sentence where that suggestion is no longer
    offered -- withdrawn, answered, or another move's -- or `None`, a move by hand."""

    KIND: ClassVar[str] = "next_block"

    by: Actor
    suggestion: int | None = None


@dataclass(frozen=True, slots=True)
class BackBlock:
    """**Move the run back one block** (engine build C2b; the PI, 2026-10-19): the block before the
    open one in the run's sequence, a training progression's stage below, started fresh.
    `suggestion`, the rig's suggestion it confirms, or `None`, as `NextBlock`'s."""

    KIND: ClassVar[str] = "back_block"

    by: Actor
    suggestion: int | None = None


@dataclass(frozen=True, slots=True)
class Decline:
    """**A person holds instead of making the move the rig suggests** (the console's *Hold*; the
    pop-out search build, 2026-11-07; the PI, "Rig suggests, trainer confirms"): `suggestion` is
    the id of the `suggested` change row it answers, a whole number from 1. The session records a
    `declined` change row with who held, and the run stays where it is; it is refused with a
    sentence where that suggestion is no longer offered."""

    KIND: ClassVar[str] = "decline"

    suggestion: int
    by: Actor


#: **What a person may do in a calibration block** (`EyeCommand.act`; the eye-calibration block's
#: design §2, §4, §7, §8 and §13): skip a dot, ask a dot again, end the block and use the map, choose
#: the kind of an eye's map, choose what follows a poor result, change one of the block's or drift's
#: settings, shift the map by its drift now, and turn automatic drift correction on or off; and in
#: the middle of a task (the design's §9), run the dots again (`rerun`), then use the rerun's new
#: map (`use_new`) or keep the old one (`keep_old`).
EYE_ACTS = ("skip", "repeat", "end", "kind", "choose", "set", "shift", "automatic", "rerun",
            "use_new", "keep_old")
#: **Automatic drift correction's two states** (`EyeCommand.choice` with act `automatic`).
EYE_SWITCH = ("on", "off")
#: **What a person may choose of a poor result** (the design's §7; `eyemaps.CHOICES`, which this
#: is): run the block again, a simpler block, go back to the last good map, or start anyway.
EYE_CHOICES = ("repeat", "simpler", "last", "anyway")


@dataclass(frozen=True, slots=True)
class EyeCommand:
    """**A person's say in the eye-calibration block and in the map's drift** (schema 33; the
    block's plan, Call 7; its design §2, §4, §7, §8 and §13), one of `EYE_ACTS`: `skip` or `repeat`
    the `dot` (degrees); `end` the block now and use the map; `kind`, the kind of `eye`'s map,
    `"affine"`, `"second_order"`, or `None` for the better one; `choose` one of `EYE_CHOICES` of a
    poor result; `set` the block's setting or drift's, `name` (a field of `calblock.Settings` or of
    `drift.Settings`), to `value`, from the next dot or trial, recorded as a `setting` row; `shift`
    each eye's map by its drift now, between trials; or `automatic`, `choice` `"on"` or `"off"`,
    automatic drift correction, recorded as a `switch` row; `rerun` the dots in the middle of a
    task's run, stepped aside into at its next boundary inside its block and back to the same place
    after (the design's §9), then `use_new`, the rerun's new map put in force, or `keep_old`, the
    old one kept, each recorded as a `choice` row. The dot's own settings -- hold, window, look
    time, dot size and light, the loss tolerance -- are the task's, changed as any task's are
    (`SetParameter`), and its reward the bounds entry's. Refused in a kiosk lane (the plan's Call
    11)."""

    KIND: ClassVar[str] = "eye"

    by: Actor
    act: str
    dot: "tuple[float, float] | None" = None
    eye: str | None = None
    kind: str | None = None
    choice: str | None = None
    name: str | None = None
    value: object = None


#: **What a person may do of the eye tracker** (`TrackerCommand.act`; schema 34): the count check
#: begun, or no longer waited for; the head said fixed or free, where the console asks; *the head is
#: released*; go on without eye tracking; an eye started again, or gone on with though its pictures
#: cannot be matched; the tracker started again; a session closed there without marking it finished,
#: where the tracker refused to close it as finished.
TRACKER_ACTS = ("check", "stop_check", "fixed", "free", "released", "without_eyes", "start_eye",
                "go_on_unmatched", "restart", "said_off", "close_unfinished")
#: Those that name an eye.
TRACKER_EYES = ("start_eye", "go_on_unmatched")


@dataclass(frozen=True, slots=True)
class TrackerCommand:
    """**A person's act on the eye tracker** (schema 34; `xgaze.Tracker`), one of `TRACKER_ACTS`,
    taken by `wlx taskd` alone, between trials. **"fixed" may light the lamp at the animal's eye**, so
    it is a person's press and carries who made it, **what they were shown as they confirmed it**
    (`confirmed`, `TrackerFrame.changes` as their page had it; without it no "fixed" is taken) **and
    where it came from** (`where`; `came_from`). The tracker's client decides whether it may go. "taken
    between trials": but *released* and an End go another way first (`xgazelink`)."""

    KIND: ClassVar[str] = "tracker"

    by: Actor
    act: str
    eye: str | None = None
    confirmed: PageShown | None = None
    where: str = ""


@dataclass(frozen=True, slots=True)
class HandBack:
    """**A person asks that a setting they hold be handed back** (engine build C3; the PI,
    2026-10-30, Q7a: "Yes, a 'hand back' button"): from the next trial the conditions' values, or
    the draw, apply to it again, its trials no longer marked, recorded as a change; where only the
    run gives the setting, the run's own value. Typing the old value back does not hand it back;
    this does. It carries the setting's name and who sent it, nothing else: what takes the setting
    back is the session's to say, since only the task knows (the C3 spec §6)."""

    KIND: ClassVar[str] = "hand_back"

    name: str
    by: Actor
    #: The page's command id, as `SetParameter.cid` (schema 23).
    cid: str | None = None


@dataclass(frozen=True, slots=True)
class SetRange:
    """**A person asks that a drawn range change live** (engine build C3; the PI, 2026-10-30, Q7b:
    "Yes, range changes live"): new numbers for the draw of setting `name` that the open block uses
    -- a uniform's `low` and `high`, a truncated normal's `mean`, `sd`, `low` and `high`, a
    non-aging wait's `minimum`, `mean` and `maximum` -- from the next trial, recorded as a change;
    its trials stay drawn, not overridden. **Its own command, never a `SetParameter`** (the C3 spec
    §6): `numbers` is 1 to `NUMBERS_LIMIT` numbers by name, each decoded by `_setting`, M8's rule,
    welfare-listed and called unchanged, so each is a finite `float`; a word among them is refused
    (`_numbers`). Which names the draw takes live, and whether the numbers can be drawn, is the
    session's to judge, since only the task knows its draws."""

    KIND: ClassVar[str] = "range"

    name: str
    numbers: dict[str, float]
    by: Actor
    #: The page's command id, as `SetParameter.cid` (schema 23).
    cid: str | None = None


@dataclass(frozen=True, slots=True)
class SetForm:
    """**A person asks that a timing setting be drawn each trial, from a shape they give** (the
    console settings design's §3; the PI, 2026-11-16: every timing setting "fixed or drawn",
    staged until the next trial like any change), or a setting the task draws (the drawings'
    try-out revision, Ruling 4: "Array layouts", a list of ring turns): setting `name` drawn from `shape`, one of
    `task.SHAPES` -- or `"scaled"`, a size's scaling by eccentricity (the design's §5) -- from the next
    trial, recorded as a change, over what the block gives it until a typed value, a hand-back or
    a revert ends it. **Its own command, never a `SetParameter` or a `SetRange`**: `numbers` are
    the shape's by name (a non-aging wait's `shortest` and `longest`, a uniform's `low` and `high`,
    a normal's `mean`, `sd`, `low` and `high`, a scaling's `factor`; none for a list), and
    `values` and `weights` a list's, at most `LISTED_LIMIT` each; every one decoded by `_setting`,
    M8's rule, welfare-listed and called unchanged, so each is a finite `float`, a word refused
    (`_numbers`, `_listed`). Which shapes the setting takes and whether the draw can be drawn are
    the session's to judge (`taskd.Session._form`), since only the task knows its settings."""

    KIND: ClassVar[str] = "form"

    name: str
    shape: str
    numbers: dict[str, float]
    by: Actor
    values: tuple = ()
    weights: tuple = ()
    #: The page's command id, as `SetParameter.cid` (schema 23).
    cid: str | None = None


@dataclass(frozen=True, slots=True)
class SetColor:
    """**A person picks a color setting's hue on its card** (the console settings design's §6; the
    PI, 2026-11-16: "you select a set, and then you have hue options from the set"): setting
    `name` to the one choice it declares whose color-set light is `color` of set `colorset`
    (`task.color_choices`), from the next trial, through `Session.set` unchanged as the choice it
    names (`taskd.Session._color`), so it is recorded as any value set is. **Its own command,
    never a `SetParameter`**: a console sends words alone (`_setting`), and a pick names the set
    and the hue, never a choice's place in a list. Each of the three is text of 1 to
    `TEXT_LIMIT` characters; which choice they name is the session's to say."""

    KIND: ClassVar[str] = "color"

    name: str
    colorset: str
    color: str
    by: Actor
    #: The page's command id, as `SetParameter.cid` (schema 23).
    cid: str | None = None


@dataclass(frozen=True, slots=True)
class SetChoice:
    """**A person picks one of a setting's declared choices on its box, by its words** (the pop-out
    revision's design §2: each look's shape "a setting on the console"; its plan's Task 5b): setting
    `name` to the one choice it declares whose words are `choice` (`choice_words`, the words
    `ParamRow.choices` gives), from the next trial, through `Session.set` unchanged as the choice it
    names (`taskd.Session._choice`), so it is recorded as any value set is. **Its own command,
    never a `SetParameter`**: a look is no number and no word `_setting` takes, and a pick names
    the choice by the words the box showed it by, never its place in a list. Both fields are text
    of 1 to `TEXT_LIMIT` characters, decoded as `SetColor`'s are (`_word`), never by `_setting`;
    which choice the words name is the session's to say."""

    KIND: ClassVar[str] = "choice"

    name: str
    choice: str
    by: Actor
    #: The page's command id, as `SetParameter.cid` (schema 23).
    cid: str | None = None


#: **The most changes one `ApplyMany` may carry** (the console interface plan's Task 4): a bound on
#: one packet's reach into the refusals, the record and every frame, as `VALUES_LIMIT` is, not a rule
#: about boxes -- no task here declares half as many settings.
APPLY_LIMIT = 64

#: **The kinds of change an `ApplyMany` carries** (the console interface design's goal 2): a value,
#: a drawn range, a person's draw, a color's pick and, since the pop-out revision's Task 5b, a
#: choice's pick by its words, each as its own command's fields. A hand-back, a revert and every
#: other command are sent on their own.
APPLY_KINDS = ("set", "range", "form", "color", "choice")


@dataclass(frozen=True, slots=True)
class ApplyMany:
    """**Several changes applied together** (the console interface design's goal 2; the PI, 2026-11-19,
    "Apply per box, plus Apply all"): a group box's Apply or an Apply all, one act, **judged together
    and staged together, or refused whole** (`taskd.Session._apply_many`), as a revert is judged: a
    change that only works with another goes with it, and one refused refuses them all, none staged.
    `changes` are 1 to `APPLY_LIMIT` of `SetParameter`, `SetRange`, `SetForm`, `SetColor` and
    `SetChoice`, each
    with this command's `by` and no command id of its own, each decoded by its own kind's rule, so
    every value and number passes `_setting`, M8's rule, welfare-listed and called unchanged. **A
    reward size is never among them** (XC-527): a welfare ceiling's name in one refuses the whole,
    with a sentence. `cid` is the page's command id for the press, required, which every staged row
    and every refusal of it echoes, and which a `Withdraw` names."""

    KIND: ClassVar[str] = "apply_many"

    changes: tuple
    cid: str
    by: Actor


#: **Who a draft's changes are by** (the setting drawings design's §5.5): a draft is no one's act, and
#: a `Judge` is never staged, recorded, fed or written to `warnings.jsonl`, so this actor is never
#: recorded either; it stands where a change's `by` must, for the session's checks to read.
DRAFT: Box = Box("draft, not sent")

#: **A page's asker id** (the setting drawings plan's Call 4): sixteen lowercase hex digits, which a
#: `Judge` carries and its `Judged` answers by, so two pages drafting at once each get their own words.
ASKER = re.compile(r"[0-9a-f]{16}")


@dataclass(frozen=True, slots=True)
class Judge:
    """**An unsent draft, to be checked as a real change would be, writing nothing** (the setting
    drawings design's §5.5; its plan's Calls 3 to 5). **Not a command**: it carries no `by`, and the
    session answers it (`taskd.Session._judge`) through the pure halves of the checks a real
    `ApplyMany` meets, never through `Session.set`, so nothing it carries is staged, recorded, put on
    the changes feed or accepted into `warnings.jsonl`. `asker` is the page's id (`ASKER`), `seq` the
    page's count of its drafts, which the answer echoes so a stale one is dropped; `changes` are as
    `ApplyMany.changes`, 1 to `APPLY_LIMIT`, each by `DRAFT`. The wire for it is the plan's Task 3."""

    KIND: ClassVar[str] = "judge"

    asker: str
    seq: int
    changes: tuple


#: **The states of a `Judged`** (the setting drawings plan's Task 1): `judged`, the draft checked,
#: `refused` saying whether the rig would refuse it; `no-run`, no run in progress to judge it against;
#: `paused-only`, a run in progress that judges drafts only while paused
#: (`taskd.Session.JUDGE_WHILE_RUNNING`); `estimate-only`, a rig that judges no draft at all, paused
#: or running (`taskd.Session.JUDGE_WHILE_PAUSED` and `JUDGE_WHILE_RUNNING` both false; the PI,
#: 2026-11-25, "Make it fast or turn it off"), the page's estimate all it shows.
JUDGED_STATES = ("judged", "no-run", "paused-only", "estimate-only")


@dataclass(frozen=True, slots=True)
class Judged:
    """**The rig's answer to a `Judge`** (the setting drawings design's §5.5, "Answer"): for asker
    `asker`'s draft `seq`, at the boundary before trial `at_trial`, in state `state`
    (`JUDGED_STATES`): the warnings applying it would newly give (`new`), those in force it would
    clear (`cleared`), and the sentence the rig would refuse it with, or `None` (`refused`); each
    finding as the changes feed says it, `"code: detail"`."""

    asker: str
    seq: int
    at_trial: int
    state: str
    new: tuple[str, ...]
    cleared: tuple[str, ...]
    refused: str | None


@dataclass(frozen=True, slots=True)
class Withdraw:
    """**A change waiting for the next trial, taken back** (the console interface design's goal 3; the
    PI, 2026-11-19, "Yes, a withdraw button"): every change the act of command id `cid` staged --
    a box's Apply, a group box's or an Apply all, which is one act -- removed before it applies, and
    recorded as a `withdrawn` change row for each setting it covered (`taskd.Session._withdraw`;
    XC-529). Refused, writing no row, once it has applied ("already in force from trial N"), where
    nothing of that id waits, and for a reward size, which is never withdrawn (XC-527)."""

    KIND: ClassVar[str] = "withdraw"

    cid: str
    by: Actor


@dataclass(frozen=True, slots=True)
class DefineColor:
    """**A person defines a new color from a color card's panel** (the console settings design's
    §6; the PI, 2026-11-16: "1,2,or 3. you select an option and then enter the info", "Saved into a
    color set file"; its plan's Task 8, "Proposed file first"): color `name` of set `colorset` --
    a new set of that name where `new_set` -- by `method`, one of `colordef.METHODS`, its `numbers`
    named (`colordef.NUMBERS`). **Taken by the service, never a run** (`service.Service
    ._define_color`, in any phase): it writes the set's file with the color added under
    `stimuli/proposed/` beside `--tasks`, for the PI to review and commit, and never the set's own
    file. Its words are text of 1 to `TEXT_LIMIT` characters, its numbers decoded by `_setting` as a
    range's are (`_numbers`, kind `define_color`); which numbers a method takes, and whether the
    name is free in the set, are the service's to say."""

    KIND: ClassVar[str] = "define_color"

    colorset: str
    new_set: bool
    name: str
    method: str
    numbers: dict[str, float]
    by: Actor


#: **The shapes a `form` command may name on the wire**: the five a timing card draws
#: (`task.SHAPES`) and a size's scaling (`task.Scaled`; the design's §5), which the session takes
#: on a size setting alone (`taskd.Session._scale`).
FORM_SHAPES = (*SHAPES, "scaled")

#: **The most values, and the most weights, one `SetForm` may carry**: a bound on one packet's reach
#: into a refusal row, the record and every frame, as `VALUES_LIMIT` is, not a rule about draws --
#: a list on a card is typed by hand (the console settings plan's Global Constraints, TSK-75).
LISTED_LIMIT = 64


@dataclass(frozen=True, slots=True)
class Revert:
    """**A person asks that the run go back to an earlier moment** (engine build C3; TSK-43, the
    PI, 2026-10-07, "Yes, with revert": "any earlier state restored in one action, itself
    recorded"): `change` names the moment by the change log's id, the change after which it held,
    or 0 for the run's start -- a whole number from 0 to `TRIALS_LIMIT`, the wire's own
    signed-integer range. Each task setting goes back to its value then, held or handed back as it
    was, and each drawn range as it was, never a bounded setting (engine spec §17.6); whether
    `change` is one of the run in progress is the session's to judge (the C3 spec §8)."""

    KIND: ClassVar[str] = "revert"

    change: int
    by: Actor


@dataclass(frozen=True, slots=True)
class ToLane:
    """**A command for one animal's lane of a kiosk session** (the kiosk plan's Call 5): `command`,
    for `animal`'s lane alone. A kiosk takes a session command only inside one, naming its animal
    (`kiosk.Kiosk.route`, the plan's Task 9; the PI's welfare approval of 2026-12-06, items 4 and 5).
    Wire kind `"lane"`: the animal and the command as its own kind's fields, decoded by its own
    kind's rule (`_command_from`); one of `LANE_KINDS`, never another lane command or a command for
    the service."""

    KIND: ClassVar[str] = "lane"

    animal: str
    command: "Command"

    @property
    def by(self) -> Actor:
        """Who sent it: its command's sender, as every refusal of it names."""
        return self.command.by


@dataclass(frozen=True, slots=True)
class Enroll:
    """**Turn a kiosk's enrollment on or off** (the kiosk design §5.3): while it is on a staff member
    may assert who is at the screen (`AssertAnimal`). Routed by the kiosk plan's Task 10."""

    KIND: ClassVar[str] = "enroll"

    on: bool
    by: Actor


@dataclass(frozen=True, slots=True)
class AssertAnimal:
    """**A staff member asserts who is at the kiosk's screen** (D17; `identity.Asserted.assert_`),
    taken only while enrolling. Routed by the kiosk plan's Task 10."""

    KIND: ClassVar[str] = "assert_animal"

    animal: str
    by: Actor


@dataclass(frozen=True, slots=True)
class EndAssertion:
    """**End a staff assertion** (`identity.Asserted.end`). Routed by the kiosk plan's Task 10."""

    KIND: ClassVar[str] = "end_assertion"

    by: Actor


@dataclass(frozen=True, slots=True)
class AcknowledgeRestart:
    """**A person acknowledges a kiosk's restart** (the kiosk plan's Task 19; the field draft §1.4,
    which wl.works accepted on 2026-12-11): `/health` publishes `restarted_at` until one does, and a
    `restart_acknowledged` row says who (`kiosk.Kiosk.acknowledge_restart`)."""

    KIND: ClassVar[str] = "acknowledge_restart"

    by: Actor


@dataclass(frozen=True, slots=True)
class EditAssignment:
    """**Propose a new version of one animal's standing assignment** (`assignment.propose`): its
    changed `fields`, unapproved until `ApproveAssignment`. Routed by the kiosk plan's Task 9."""

    KIND: ClassVar[str] = "edit_assignment"

    animal: str
    fields: dict
    by: Actor


@dataclass(frozen=True, slots=True)
class ApproveAssignment:
    """**Approve one animal's standing assignment** (`assignment.approve`), acknowledging its
    pre-flight items by name. Routed by the kiosk plan's Tasks 8 and 9."""

    KIND: ClassVar[str] = "approve_assignment"

    animal: str
    acknowledged: tuple
    by: Actor


Command = (
    SetParameter
    | Stop
    | Pause
    | Resume
    | Mark
    | ScheduleStop
    | CancelScheduledStop
    | ManualReward
    | TrackerCommand
    | AddSize
    | HandTokens
    | PayOut
    | OpenSession
    | CheckRun
    | StartRun
    | EndSession
    | ResumeSession
    | ClearOwed
    | Drum
    | Training
    | Shaping
    | NextBlock
    | BackBlock
    | HandBack
    | SetRange
    | SetForm
    | SetColor
    | SetChoice
    | ApplyMany
    | Withdraw
    | ToLane
    | DefineColor
    | Revert
    | Decline
    # The eye-calibration block's (schema 33).
    | EyeCommand
    # The kiosk's own (XC-686; the kiosk plan's Task 18, the page that sends them).
    | Enroll
    | AssertAnimal
    | EndAssertion
    | EditAssignment
    | ApproveAssignment
    | AcknowledgeRestart
    # **Not a command** (the setting drawings design's §5.5): a draft to judge, with no `by`,
    # never recorded, staged or fed, which travels on the command socket as one does (its plan's
    # Call 3) and is drained with them.
    | Judge
)

#: **The kiosk's commands** (the kiosk plan's Task 7 interfaces), **on the wire since its Task 18**
#: (XC-686), the page that sends them: `Enroll`, `AssertAnimal` and `EndAssertion`, a staff member's
#: word on who is at the kiosk (D17), and `EditAssignment` and `ApproveAssignment`, an animal's
#: standing assignment proposed and approved (the design §5.1); and since the plan's Task 19
#: `AcknowledgeRestart`, a person's acknowledgement of a restart. Each is `wlx taskd`'s alone
#: (`service._SERVICE_COMMANDS`), routed by `service.Service._route`.
KioskCommand = (Enroll | AssertAnimal | EndAssertion | EditAssignment | ApproveAssignment
                | AcknowledgeRestart)

#: **What a lane command may carry** (`ToLane`; the kiosk plan's Task 9): the kinds of one session's
#: run, by their wire names. Never another lane command, nor a command for the service -- an open, a
#: check, a start, an end, a resume of a session, a color's definition -- which names no lane.
LANE_KINDS = frozenset({
    "set", "stop", "pause", "resume", "mark", "schedule", "cancel", "reward", "clear", "drum",
    "training", "shaping", "next_block", "back_block", "decline", "hand_back", "range", "form",
    "color", "choice", "apply_many", "withdraw", "revert",
})

#: The kinds of scheduled stop, in the order a person is offered them.
SCHEDULE_KINDS = ("clock", "trials", "fluid")
#: The mark signal's size: one unsigned number, big-endian (spec §5.1: "a
#: fixed-size sequence number").
MARK_BYTES = 8
#: The largest mark number: the signal is eight bytes, unsigned.
MARK_LIMIT = 2**64 - 1
#: **The calibration key** (`task.ByHand`; the eye-calibration block's design §3 and its plan's call
#: 8): a signal on the mark socket with its top bit set, so it travels the mark's fast path, ahead
#: of every command, and is read in the frame it arrives. A mark's number is at most 2^53 − 1
#: (`serve.MARK_ID_LIMIT`, what a page's JSON carries exactly), so no mark is ever this.
#: `taskd.Session._stamp` tells it from a mark.
BY_HAND = 1 << 63
#: The longest note a mark may carry. A bound on one packet's reach into the record
#: and every frame, not a rule about what a person may say.
NOTE_LIMIT = 500
#: The largest whole number of trials a scheduled stop may take: the wire's own
#: signed-integer range (msgpack's largest `int64`). Without a ceiling, a `trials`
#: count of `2**64` or more used to pass this check, be queued, and only then fail
#: inside msgpack on the command thread -- a validation failure reported as a
#: delivery one (fix round 1, security review Important 2).
TRIALS_LIMIT = 2**63 - 1
_HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def check_schedule(kind: object, value: object) -> str | None:
    """Why a scheduled stop of `kind` at `value` is refused, or `None` when it is
    one: `"clock"` takes `"HH:MM"`, `"trials"` a whole number from one to
    `TRIALS_LIMIT`, and `"fluid"` a finite number of mL above zero. **The one
    rule**, asked where the wire decodes a `ScheduleStop` and again by
    `taskd.Session` of one that reached it without the wire."""
    if kind == "clock":
        if isinstance(value, str) and _HHMM.fullmatch(value):
            return None
        return (
            f"a scheduled stop at a clock time takes HH:MM on a 24-hour clock, such "
            f"as 14:30, and {value!r} is not one"
        )
    if kind == "trials":
        if (
            isinstance(value, int)
            and not isinstance(value, bool)
            and 1 <= value <= TRIALS_LIMIT
        ):
            return None
        return (
            f"a scheduled stop after trials takes a whole number of trials, from 1 "
            f"to {TRIALS_LIMIT}, and {value!r} is not one"
        )
    if kind == "fluid":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                # A Python `int` too large to become a `float` at all (`10**400`,
                # say) raises `OverflowError` from `math.isfinite` itself rather
                # than answering; treated as "not finite" (fix round 1, security
                # review Important 2, the same shape `_setting` already guards).
                finite = math.isfinite(value)
            except OverflowError:
                finite = False
            if finite and value > 0:
                return None
        return (
            f"a scheduled stop after fluid takes a number of mL above zero, and "
            f"{value!r} is not one"
        )
    return f"a scheduled stop is by clock, trials or fluid, and {kind!r} is none of them"


def _encode_command(command: Command) -> bytes:
    """A command to msgpack -- `SetParameter`, `Stop`, and since P4d-2b b2a `Pause`,
    `Resume`, `Mark`, `ScheduleStop`, `CancelScheduledStop` and `ManualReward`, and
    since P4d-2b b3a `OpenSession`, `CheckRun`, `StartRun` and `EndSession`, since
    XC-026 `ResumeSession`, since engine build C2a `ClearOwed`, `Drum` and `Training`, since C2b
    `NextBlock` and `BackBlock`, since C3 `HandBack`, `SetRange` and `Revert`, and since the
    pop-out search build `Decline` and the `suggestion` a `NextBlock` or a `BackBlock` confirms,
    and since the console interface rework `ApplyMany`, its changes each by its own kind's fields
    (`_change_fields`), and `Withdraw` -- tagged by kind so `_decode_command` knows which dataclass
    to rebuild.

    Private, unlike `encode`/`decode`: its callers are `ZmqConsole.send` and
    `ZmqCommands.deliver`, both in this same file, so this is an implementation detail
    of the REQ/REP leg rather than a wire contract another module is meant to import.

    **No `"returned"` kind (P4d-2a spec §10, Task 8).** `ReturnedToCage` lived here
    briefly (Task 4) and is gone: the PI ruled the wl-works ELN owns the return, not
    a console, so the browser will never send one and this file has nothing left to
    encode for it. A packet still tagged `"returned"` -- an old console build, or one
    that never got the memo -- reaches `_decode_command` below and is refused
    through the same unknown-kind path as any other kind this file does not
    recognize, never built into a command.
    """
    import msgpack

    if isinstance(command, SetParameter):
        payload = {
            "kind": "set",
            "name": command.name,
            "value": command.value,
            "by": actors.to_map(command.by),
            "cid": command.cid,
        }
    elif isinstance(command, ManualReward):
        # The size a press names, `None` for the button (schema 31; the reward structure's §11).
        payload = {"kind": command.KIND, "by": actors.to_map(command.by), "size": command.size}
    elif isinstance(command, HandTokens):
        # A person's hand tokens (the reward structure's Task 17).
        payload = {"kind": command.KIND, "by": actors.to_map(command.by), "count": command.count}
    elif isinstance(command, PayOut):
        # A person's pay-out of the tokens held (the PI, 2026-12-20).
        payload = {"kind": command.KIND, "by": actors.to_map(command.by)}
    elif isinstance(command, AddSize):
        # A person's answer to the ask for a missing size (the reward structure's §8, item 10).
        payload = {"kind": command.KIND, "by": actors.to_map(command.by), "name": command.name,
                   "value": command.value, "maximum": command.maximum,
                   "accept_high": command.accept_high}
    elif isinstance(command, (Stop, Pause, Resume, CancelScheduledStop)):
        payload = {"kind": command.KIND, "by": actors.to_map(command.by)}
    elif isinstance(command, (NextBlock, BackBlock)):
        payload = {"kind": command.KIND, "by": actors.to_map(command.by),
                   "suggestion": command.suggestion}
    elif isinstance(command, Decline):
        payload = {"kind": command.KIND, "by": actors.to_map(command.by),
                   "suggestion": command.suggestion}
    elif isinstance(command, EyeCommand):
        payload = {"kind": command.KIND, "by": actors.to_map(command.by), "act": command.act,
                   "dot": None if command.dot is None else list(command.dot),
                   "eye": command.eye, "model": command.kind, "choice": command.choice,
                   "name": command.name, "value": command.value}
    elif isinstance(command, TrackerCommand):
        payload = {"kind": command.KIND, "by": actors.to_map(command.by), "act": command.act,
                   "eye": command.eye, "confirmed": command.confirmed, "where": command.where}
    elif isinstance(command, Mark):
        payload = {
            "kind": "mark",
            "mark": command.mark,
            "note": command.note,
            "by": actors.to_map(command.by),
            "pressed_at": command.pressed_at,
            "received_at": command.received_at,
        }
    elif isinstance(command, ScheduleStop):
        payload = {
            "kind": "schedule",
            "stop": command.kind,
            "value": command.value,
            "by": actors.to_map(command.by),
        }
    elif isinstance(command, OpenSession):
        payload = {
            "kind": "open", "by": actors.to_map(command.by), "session_id": command.session_id,
            "animal": command.animal, "deployment": command.deployment,
            "view": command.view, "session_kind": command.session_kind,
            "departure": command.departure,
            "delivered_today": command.delivered_today, "answer": command.answer,
            "amend_to": command.amend_to, "amend_reason": command.amend_reason,
            "accepted": [list(pair) for pair in command.accepted],
            # Demo mode's Task 9: whether the session opened is a demo (`OpenSession.demo`).
            "demo": command.demo,
            # The kiosk plan's Task 7: a kiosk session's block, or none for a rig's.
            "kiosk": None if command.kiosk is None else {
                "cage": command.kiosk.cage, "group": command.kiosk.group,
                "enrolled": list(command.kiosk.enrolled), "roster": list(command.kiosk.roster),
                "threshold": command.kiosk.threshold, "grace_s": command.kiosk.grace_s,
                "frames": command.kiosk.frames, "frame_bytes": command.kiosk.frame_bytes,
                "manual_doses": command.kiosk.manual_doses,
                "finger_mm": command.kiosk.finger_mm,
                "pump_retry_s": command.kiosk.pump_retry_s,
            },
            # XC-356: the systems ticked, or none said.
            "systems": None if command.systems is None else list(command.systems),
            # Schema 34: where the open, and the head it says, came from.
            "confirmed": command.confirmed, "where": command.where,
        }
    elif isinstance(command, (CheckRun, StartRun)):
        payload = {
            "kind": command.KIND, "by": actors.to_map(command.by), "task": command.task,
            "values": dict(command.values), "plan": command.plan,
            "start_block": command.start_block,
        }
        if isinstance(command, StartRun):
            payload["trials"] = command.trials
            payload["acknowledged"] = list(command.acknowledged)
            # The config picked (schema 32; the paradigms build's Task 7), absent for none, so a
            # start with none is the payload it was.
            if command.config is not None:
                payload["config"] = command.config
    elif isinstance(command, EndSession):
        payload = {
            "kind": "end", "by": actors.to_map(command.by), "session_id": command.session_id,
            "returned": command.returned, "confirm": command.confirm,
        }
    elif isinstance(command, ResumeSession):
        payload = {
            "kind": command.KIND,
            "by": actors.to_map(command.by),
            "session_id": command.session_id,
        }
    elif isinstance(command, ClearOwed):
        payload = {"kind": "clear", "by": actors.to_map(command.by), "condition": command.condition,
                   "rest": command.rest}
    elif isinstance(command, Drum):
        payload = {"kind": "drum", "by": actors.to_map(command.by), "scope": command.scope}
    elif isinstance(command, Training):
        payload = {"kind": "training", "by": actors.to_map(command.by), "setting": command.setting,
                   "on": command.on}
    elif isinstance(command, Shaping):
        payload = {"kind": "shaping", "by": actors.to_map(command.by), "position": command.position}
    elif isinstance(command, HandBack):
        payload = {"kind": "hand_back", "by": actors.to_map(command.by), "name": command.name,
                   "cid": command.cid}
    elif isinstance(command, SetRange):
        payload = {"kind": "range", "by": actors.to_map(command.by), "name": command.name,
                   "numbers": dict(command.numbers), "cid": command.cid}
    elif isinstance(command, SetForm):
        payload = {"kind": "form", "by": actors.to_map(command.by), "name": command.name,
                   "shape": command.shape, "numbers": dict(command.numbers),
                   "values": list(command.values), "weights": list(command.weights),
                   "cid": command.cid}
    elif isinstance(command, SetColor):
        payload = {"kind": "color", "by": actors.to_map(command.by), "name": command.name,
                   "colorset": command.colorset, "color": command.color, "cid": command.cid}
    elif isinstance(command, SetChoice):
        payload = {"kind": "choice", "by": actors.to_map(command.by), "name": command.name,
                   "choice": command.choice, "cid": command.cid}
    elif isinstance(command, DefineColor):
        payload = {"kind": "define_color", "by": actors.to_map(command.by),
                   "colorset": command.colorset, "new_set": command.new_set, "name": command.name,
                   "method": command.method, "numbers": dict(command.numbers)}
    elif isinstance(command, Revert):
        payload = {"kind": "revert", "by": actors.to_map(command.by), "change": command.change}
    elif isinstance(command, ApplyMany):
        payload = {"kind": "apply_many", "by": actors.to_map(command.by), "cid": command.cid,
                   "changes": [_change_fields(change) for change in command.changes]}
    elif isinstance(command, Withdraw):
        payload = {"kind": "withdraw", "by": actors.to_map(command.by), "cid": command.cid}
    elif isinstance(command, ToLane):
        # The kiosk plan's Task 9: the animal, and the command as its own kind's fields.
        payload = {"kind": ToLane.KIND, "animal": command.animal,
                   "command": msgpack.unpackb(_encode_command(command.command), raw=False)}
    elif isinstance(command, Enroll):
        payload = {"kind": Enroll.KIND, "by": actors.to_map(command.by), "on": command.on}
    elif isinstance(command, AssertAnimal):
        payload = {"kind": AssertAnimal.KIND, "by": actors.to_map(command.by),
                   "animal": command.animal}
    elif isinstance(command, EndAssertion):
        payload = {"kind": EndAssertion.KIND, "by": actors.to_map(command.by)}
    elif isinstance(command, AcknowledgeRestart):
        payload = {"kind": AcknowledgeRestart.KIND, "by": actors.to_map(command.by)}
    elif isinstance(command, EditAssignment):
        payload = {"kind": EditAssignment.KIND, "by": actors.to_map(command.by),
                   "animal": command.animal, "fields": dict(command.fields)}
    elif isinstance(command, ApproveAssignment):
        payload = {"kind": ApproveAssignment.KIND, "by": actors.to_map(command.by),
                   "animal": command.animal, "acknowledged": list(command.acknowledged)}
    elif isinstance(command, Judge):
        # **Not a command** (the setting drawings plan's Call 3): no `by` and no `cid`, on it or on
        # any change; the changes each by its own kind's fields, as an apply's are.
        payload = {"kind": "judge", "asker": command.asker, "seq": command.seq,
                   "changes": [_change_fields(change) for change in command.changes]}
    else:
        raise TypeError(f"no wire encoding for {command!r}")
    return msgpack.packb(payload, use_bin_type=True)


def _change_fields(change) -> dict:
    """**One change of an `ApplyMany`, as its own kind's fields** (`_encode_command`), with no `by`
    and no `cid`: the act's are the command's own."""
    if isinstance(change, SetParameter):
        return {"kind": "set", "name": change.name, "value": change.value}
    if isinstance(change, SetRange):
        return {"kind": "range", "name": change.name, "numbers": dict(change.numbers)}
    if isinstance(change, SetForm):
        return {"kind": "form", "name": change.name, "shape": change.shape,
                "numbers": dict(change.numbers), "values": list(change.values),
                "weights": list(change.weights)}
    if isinstance(change, SetColor):
        return {"kind": "color", "name": change.name, "colorset": change.colorset,
                "color": change.color}
    if isinstance(change, SetChoice):
        return {"kind": "choice", "name": change.name, "choice": change.choice}
    raise TypeError(f"an apply of several carries values, ranges, draws, colors and choices, not "
                    f"{change!r}")


class CommandRefused(ValueError):
    """A command that decoded and cannot be built as sent (M8, closed in P4d-2b b2a).

    Carries what the packet said of the parameter and of the sender, where it said
    them, so the `Refused` row `ZmqLink.drain` makes from it names both: a console's
    feed then says whose write was refused and which setting it was for, not
    `<transport>` by nobody. `why` is a complete sentence."""

    def __init__(self, name: str, by: Actor | None, why: str) -> None:
        super().__init__(why)
        self.name = name
        self.by = by
        self.why = why


#: The longest parameter name, actor, or categorical value a command may carry. A
#: bound on what one packet can put into a refusal row, the record and every frame,
#: not a rule about names: nothing a person types is this long.
TEXT_LIMIT = 200
#: The most starting values one `CheckRun` or `StartRun` may carry, and the most items
#: one may acknowledge: bounds on one packet's reach into a refusal row, the record and
#: every frame, not rules about tasks -- no task here declares a dozen parameters.
VALUES_LIMIT = 64
ACKNOWLEDGED_LIMIT = 16
#: The most numbers one `SetRange` may carry: a bound on one packet's reach into a refusal row and
#: the record, not a rule about draws -- the most any draw takes live is four, a truncated
#: normal's (engine build C3, the C3 spec §6).
NUMBERS_LIMIT = 8


def _quoted(value: object) -> str:
    """`repr(value)`, cut to `TEXT_LIMIT` characters plus `"…"` when longer -- keeps
    a refusal sentence inside `TEXT_LIMIT`'s promise."""
    text = repr(value)
    if len(text) > TEXT_LIMIT:
        return text[:TEXT_LIMIT] + "…"
    return text


def cut(text: str, limit: int) -> str:
    """`text`, cut to `limit` characters plus `"…"` when longer: `_quoted`'s bound, for text
    a frame shows as it is rather than quotes (`WarningRow.of`), and for a sentence a run's
    pre-flight or its refusal says (`preflight.warnings`, `service.Service._preflight` and
    `_run`)."""
    return text[:limit] + "…" if len(text) > limit else text


def _actor(by: object, name: str) -> Actor:
    """`by`, when it is an actor's map with a name (b2b spec §6): a box name of 1 to
    `TEXT_LIMIT` characters, or a wl.works member.

    S9a §6: every welfare-affecting write records its actor, and a write from nobody
    is refused rather than recorded as written by nobody. **A bare string is refused
    too**: since b2b a name with nothing to say what kind it is is not an actor. `name`
    is what the refusal is filed under -- the parameter for a setting, the command's
    kind otherwise.

    **A command sent as the rig itself is refused** (`actor.System`; build E's Task 9): only the
    rig acts as the system -- its automatic pause and resume around a display that died -- and it
    never does so over the wire, so a console that sends as it is refused, and its refusal names
    nobody (`_sender`'s rule)."""
    try:
        who = actors.from_map(by)
    except actors.NotAnActor:
        who = None
    if isinstance(who, actors.System):
        raise CommandRefused(
            name,
            None,
            f"a {name!r} command says it was sent by {who}, and only the rig itself acts as the "
            f"system, never over the link: a console sends as a box or a wl.works member, so it "
            f"is refused",
        )
    if who is None or not who.name.strip():
        raise CommandRefused(
            name,
            None,
            f"a {name!r} command must say who sent it as an actor (`by`: a box or "
            f"wl.works member map; S9a §6; a bare name is not one since b2b), and "
            f"this one did not, so it is refused",
        )
    return who


def _sender(by: object) -> Actor | None:
    """Who a malformed command said it was from, when it said so readably, for its
    refusal's row; `None` otherwise. **Under `_actor`'s rule**: a blank box name, which
    `actor.from_map` reads because a record can hold one, names nobody here, and so does the rig
    itself (`actor.System`), which never sends a command."""
    try:
        who = actors.from_map(by)
    except actors.NotAnActor:
        return None
    if isinstance(who, actors.System):
        return None
    return who if who.name.strip() else None


def _setting(value: object, name: str, by: Actor) -> float | str:
    """**M8.** A setting's value: a finite real number that is not a `bool`, returned
    as a `float`, or a word for a categorical parameter, returned as itself.

    `SetParameter.value` was a type hint nothing enforced. A string reached
    `bounds._finite`, raised `TypeError`, and `Session._command` did not catch it, so
    `run()`'s fault handler ended the session over a malformed setting. Checked here,
    where the bytes become a command, the bad value is a refusal with a sentence and
    the session runs on. `bool` is refused although Python counts it as an `int`:
    `True` was accepted as `1.0`. Whether a word is one of the parameter's choices is
    `Session.set`'s to decide, since only the task knows them.

    **Welfare-critical** (`docs/design/architecture.md`, the b2a final review): it is
    M8 where bytes become a command, on the wire here and for a `POST /commands` body
    in `serve.parse_command`, which PI item 4 rests on."""
    if isinstance(value, str):
        if len(value) > TEXT_LIMIT:
            raise CommandRefused(
                name,
                by,
                f"{name!r} was sent a word of {len(value)} characters; a categorical "
                f"choice is at most {TEXT_LIMIT}, so it is refused and the session "
                f"runs on",
            )
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CommandRefused(
            name,
            by,
            f"{name!r} was sent {_quoted(value)}: a setting is a finite number, or a word "
            f"for a categorical parameter, and this is neither, so it is refused and "
            f"the session runs on",
        )
    try:
        finite = math.isfinite(value)
    except OverflowError:
        # A Python `int` too large to become a `float` at all (`10**400`, say):
        # `math.isfinite` itself raises rather than answering. msgpack cannot carry
        # one, but `serve.parse_command` decodes a JSON body, whose integers Python
        # reads without bound, so a `POST /commands` setting can still reach here.
        # Treated as "not a real number" -- the refusal below already covers it, and
        # both paths (the wire and the box) share it (P4d-2b b2a, Task 1's review,
        # ledgered).
        finite = False
    if not finite:
        raise CommandRefused(
            name,
            by,
            f"{name!r} was sent {_quoted(value)}, which is not a real number: it would "
            f"defeat every range check, so it is refused and the session runs on",
        )
    return float(value)


def _word(data: dict, key: str, kind: str, by: Actor, *, optional: bool = False) -> str | None:
    """A field that is one non-empty string of at most `TEXT_LIMIT` characters, or
    `None` where `optional` allows it; refused otherwise, naming the field."""
    value = data.get(key)
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value or len(value) > TEXT_LIMIT:
        raise CommandRefused(
            kind,
            by,
            f"a {kind!r} command's {key} is text of 1 to {TEXT_LIMIT} characters, and "
            f"{_quoted(value)} is not, so it is refused",
        )
    return value


#: **The kinds a page's box sends that carry its command id** (`_cid`; schema 23; the console
#: interface design's goal 4): a value, a hand-back, a range, a person's draw and a color's pick, and
#: since its plan's Task 4 an apply of several and a withdrawal, which require one (`_named_cid`),
#: and since the pop-out revision's Task 5b a choice's pick.
CID_KINDS = frozenset({"set", "hand_back", "range", "form", "color", "choice", "apply_many",
                       "withdraw"})


def _is_cid(value: object) -> bool:
    """Whether `value` is a command id a page may make: printable text of 1 to `CID_LIMIT`
    characters."""
    return (isinstance(value, str) and 0 < len(value) <= CID_LIMIT and value.isprintable())


def _cid(data: dict, kind: str, by: Actor) -> str | None:
    """**A box command's command id** (schema 23; `CID_KINDS`): absent or `None` for none, else
    printable text of 1 to `CID_LIMIT` characters, refused otherwise, naming the field. **Beside
    the command's fields, never inside a value**: `_setting`, M8's rule and welfare-listed, is not
    asked, and no value passes through here."""
    value = data.get("cid")
    if value is None:
        return None
    if not _is_cid(value):
        raise CommandRefused(
            kind,
            by,
            f"a {kind!r} command's cid is printable text of 1 to {CID_LIMIT} characters, and "
            f"{_quoted(value)} is not, so it is refused",
        )
    return value


def _named_cid(data: dict, kind: str, by: Actor) -> str:
    """**The command id an `ApplyMany` or a `Withdraw` names**, required: `_cid`'s rule, and refused
    where absent, since the act it stages, or takes back, is known by it alone."""
    cid = _cid(data, kind, by)
    if cid is None:
        raise CommandRefused(
            kind, by,
            f"a {kind!r} command names its act by a cid, printable text of 1 to {CID_LIMIT} "
            f"characters, and it names none, so it is refused",
        )
    return cid


#: **What `_changes` calls what holds them, and why a change in it has no `by` or `cid`**, by the
#: kind on the wire: an apply's, and since the setting drawings build's Task 3 a draft's to judge.
_CHANGES_OF = {
    "apply_many": ("an 'apply_many' command", "the act's are the command's"),
    "judge": ("a 'judge' draft", "a draft is no one's act"),
}


def _changes(data: dict, by: Actor | None, *, kind: str = "apply_many") -> tuple:
    """**An `ApplyMany`'s changes**, or a `Judge`'s (`kind`): 1 to `APPLY_LIMIT` of them, each an
    object of one of `APPLY_KINDS` holding no `by` and no `cid` of its own (the act's are the
    command's; a draft is no one's), each decoded by its own kind's rule in `_command_from` -- a
    value by `_setting`, a range's and a draw's numbers by `_numbers` and `_listed`, each through
    `_setting`, M8's rule, called unchanged -- with `data`'s `by`. Anything else is refused, naming
    it, filed under `kind` and by `by`."""
    holder, why = _CHANGES_OF[kind]
    changes = data.get("changes")
    if not isinstance(changes, (list, tuple)) or not 1 <= len(changes) <= APPLY_LIMIT:
        raise CommandRefused(
            kind, by,
            f"{holder}'s changes are 1 to {APPLY_LIMIT} in a list, and "
            f"{_quoted(changes)} is not that, so it is refused",
        )
    decoded = []
    for change in changes:
        if not isinstance(change, dict) or change.get("kind") not in APPLY_KINDS:
            named = change.get("kind") if isinstance(change, dict) else change
            raise CommandRefused(
                kind, by,
                f"{holder}'s changes are each a {', '.join(APPLY_KINDS[:-1])} or "
                f"{APPLY_KINDS[-1]}, and {_quoted(named)} is none of them, so it is refused",
            )
        own = sorted(key for key in ("by", "cid") if key in change)
        if own:
            raise CommandRefused(
                kind, by,
                f"a change in {holder} takes no {' or '.join(own)} of its own: {why}, so it is "
                f"refused",
            )
        decoded.append(_command_from({**change, "by": data.get("by")}))
    return tuple(decoded)


def _values(data: dict, kind: str, by: Actor) -> dict:
    """A run's starting values: at most `VALUES_LIMIT` names, each a parameter name, each
    value what a setting may be (`_setting`, M8's rule, called unchanged)."""
    values = data.get("values")
    if not isinstance(values, dict) or len(values) > VALUES_LIMIT:
        raise CommandRefused(
            kind,
            by,
            f"a {kind!r} command's values are at most {VALUES_LIMIT} named settings, "
            f"and these are not, so it is refused",
        )
    checked = {}
    for name, value in values.items():
        if not isinstance(name, str) or not name or len(name) > TEXT_LIMIT:
            raise CommandRefused(
                kind, by, f"a starting value's name {_quoted(name)} is not one, so it is refused"
            )
        checked[name] = _setting(value, name, by)
    return checked


def _numbers(data: dict, name: str, by: Actor, *, kind: str = "range") -> dict[str, float]:
    """A live range's numbers (engine build C3, the C3 spec §6), or a person's draw's (`kind`
    `"form"`; the console settings build): 1 to `NUMBERS_LIMIT` of them, each named by text of 1
    to `TEXT_LIMIT` characters, each value decoded by `_setting`, M8's rule, called unchanged and
    filed under the setting `name` as a value is. `_setting` lets a word through for a categorical
    setting; a range's numbers are numbers, so a word is refused here. Each sentence names `kind`'s
    command."""
    numbers = data.get("numbers")
    if not isinstance(numbers, dict) or not 1 <= len(numbers) <= NUMBERS_LIMIT:
        raise CommandRefused(
            kind,
            by,
            f"a {kind!r} command's numbers are 1 to {NUMBERS_LIMIT} named numbers, and "
            f"{_quoted(numbers)} is not that, so it is refused",
        )
    drawn = {"range": "drawn range", "define_color": "new color"}.get(kind, f"drawn {kind}")
    checked = {}
    for key, value in numbers.items():
        if not isinstance(key, str) or not key or len(key) > TEXT_LIMIT:
            raise CommandRefused(
                kind,
                by,
                f"a {kind}'s number is named by text of 1 to {TEXT_LIMIT} characters, and "
                f"{_quoted(key)} is not, so it is refused",
            )
        number = _setting(value, name, by)
        if isinstance(number, str):
            raise CommandRefused(
                name,
                by,
                f"{name!r} was sent the word {_quoted(number)} as its {key!r}: a {drawn}'s "
                f"numbers are finite numbers, never a word, so it is refused and the session "
                f"runs on",
            )
        checked[key] = number
    return checked


def _listed(data: dict, key: str, name: str, by: Actor) -> tuple[float, ...]:
    """**A person's draw's `values` or `weights`** (`SetForm`; the console settings build): absent
    or a list of at most `LISTED_LIMIT`, each decoded by `_setting`, M8's rule, called unchanged
    and filed under the setting `name` as a value is; a word among them refused, as a range's
    numbers refuse one (`_numbers`)."""
    items = data.get(key)
    if items is None:
        return ()
    if not isinstance(items, (list, tuple)) or len(items) > LISTED_LIMIT:
        raise CommandRefused(
            "form",
            by,
            f"a 'form' command's {key} are at most {LISTED_LIMIT} numbers in a list, and "
            f"{_quoted(items)} is not that, so it is refused",
        )
    checked = []
    for item in items:
        number = _setting(item, name, by)
        if isinstance(number, str):
            raise CommandRefused(
                name,
                by,
                f"{name!r} was sent the word {_quoted(number)} among its {key}: a drawn form's "
                f"{key} are finite numbers, never a word, so it is refused and the session runs "
                f"on",
            )
        checked.append(number)
    return tuple(checked)


def _tracker_command(data: dict) -> TrackerCommand:
    """**A `tracker` command from its fields** (schema 34): an act of `TRACKER_ACTS`, and an eye,
    `left` or `right`, for those that name one and for no other."""
    kind = TrackerCommand.KIND
    by = _actor(data.get("by"), kind)
    act, eye = data.get("act"), data.get("eye")
    if act not in TRACKER_ACTS:
        raise CommandRefused(kind, by, f"a 'tracker' command's act is one of "
                                       f"{', '.join(TRACKER_ACTS)}, and {_quoted(act)} is not, so "
                                       f"it is refused")
    if eye not in (("left", "right") if act in TRACKER_EYES else (None,)):
        raise CommandRefused(kind, by, f"a 'tracker' command to {act} names "
                                       f"{'the left or the right eye' if act in TRACKER_EYES else 'no eye'}"
                                       f", and {_quoted(eye)} is not that, so it is refused")
    confirmed = _confirmed(data, kind, by)
    if confirmed is not None and act != "fixed":
        raise CommandRefused(kind, by, f"only a 'tracker' command to say that the head is fixed is "
                                       f"confirmed, and {act} is not that, so it is refused")
    return TrackerCommand(by=by, act=act, eye=eye, confirmed=confirmed, where=_where(data, kind, by))


def _confirmed(data: dict, kind: str, by: Actor) -> PageShown | None:
    """What the page showed as a person said that the head is fixed (`TrackerFrame.changes`): **the one
    place where a `PageShown` is made**."""
    confirmed = data.get("confirmed")
    if confirmed is not None and (isinstance(confirmed, bool) or not isinstance(confirmed, int)):
        raise CommandRefused(kind, by, f"a head said to be fixed is confirmed by a count, and "
                                       f"{_quoted(confirmed)} is not that, so it is refused")
    return None if confirmed is None else PageShown(confirmed)


def _where(data: dict, kind: str, by: Actor) -> str:
    """Where a command says that it came from, "" where it says nothing."""
    where = data.get("where", "")
    if not isinstance(where, str) or len(where) > TEXT_LIMIT:
        raise CommandRefused(kind, by, f"where a command came from is a text of at most {TEXT_LIMIT} "
                                       f"characters, so it is refused")
    return where


def came_from(said: str, frame) -> str:
    """**Where a command came from**, for the record: what its sender says, and, where it came over the
    network, the address the socket itself saw, which no sender can choose. `frame`: the message as
    `zmq` gave it."""
    try:
        peer = frame.get("Peer-Address")
        here = ipaddress.ip_address(peer).is_loopback
    except Exception:  # noqa: BLE001 -- a transport with no address is this machine's own
        return said
    return said if here else f"another computer, {peer}" + (f", which says: {said}" if said else "")


def _eye_command(data: dict) -> EyeCommand:
    """**An `eye` command from its fields** (schema 33), each checked before the command exists:
    an act of `EYE_ACTS` and the fields it takes, a dot two finite numbers, an eye `left` or
    `right`, a kind `affine`, `second_order` or none, a choice of `EYE_CHOICES`, a switch `on` or
    `off` (`EYE_SWITCH`), and a setting's
    name a word and its value decoded by `_setting`, M8's rule, called unchanged. Whether the name
    is one of the block's settings, and the value one it takes, is the session's to say."""
    kind = EyeCommand.KIND
    by = _actor(data.get("by"), kind)
    act = data.get("act")
    if act not in EYE_ACTS:
        raise CommandRefused(kind, by, f"an 'eye' command's act is one of {', '.join(EYE_ACTS)}, "
                                       f"and {_quoted(act)} is not, so it is refused")
    if act in ("skip", "repeat"):
        dot = data.get("dot")
        if (not isinstance(dot, (list, tuple)) or len(dot) != 2
                or not all(not isinstance(one, bool) and isinstance(one, (int, float))
                           and math.isfinite(one) for one in dot)):
            raise CommandRefused(kind, by, f"an 'eye' command to {act} a dot names it by two "
                                           f"finite numbers of degrees, and {_quoted(dot)} is "
                                           f"not that, so it is refused")
        return EyeCommand(by=by, act=act, dot=(float(dot[0]), float(dot[1])))
    if act == "kind":
        eye, model = data.get("eye"), data.get("model")
        if eye not in ("left", "right"):
            raise CommandRefused(kind, by, f"an 'eye' command's eye is 'left' or 'right', and "
                                           f"{_quoted(eye)} is not, so it is refused")
        if model not in (None, "affine", "second_order"):
            raise CommandRefused(kind, by, f"a map's kind is 'affine', 'second_order' or none, "
                                           f"and {_quoted(model)} is not, so it is refused")
        return EyeCommand(by=by, act=act, eye=eye, kind=model)
    if act == "choose":
        choice = data.get("choice")
        if choice not in EYE_CHOICES:
            raise CommandRefused(kind, by, f"a choice of a poor result is one of "
                                           f"{', '.join(EYE_CHOICES)}, and {_quoted(choice)} is "
                                           f"not, so it is refused")
        return EyeCommand(by=by, act=act, choice=choice)
    if act == "automatic":
        choice = data.get("choice")
        if choice not in EYE_SWITCH:
            raise CommandRefused(kind, by, f"automatic drift correction is turned 'on' or 'off', "
                                           f"and {_quoted(choice)} is neither, so it is refused")
        return EyeCommand(by=by, act=act, choice=choice)
    if act == "set":
        name = _word(data, "name", kind, by)
        return EyeCommand(by=by, act=act, name=name, value=_setting(data.get("value"), name, by))
    return EyeCommand(by=by, act=act)


def _decode_command(payload: bytes) -> Command:
    """The inverse of `_encode_command`. `ZmqLink.drain` is the only caller.

    **`"returned"` is deliberately not a recognized kind** (P4d-2a spec §10, Task
    8): it falls through to the `unknown command kind` refusal below like any other
    kind this file does not implement, exactly as it would have before `Task 4`
    ever added it -- there is no special case for it here to keep it from being a
    special case.

    **Every field is checked before a command exists** (`_command_from`) (M8, P4d-2b b2a): a
    command that decoded and is malformed raises `CommandRefused`, naming what it
    could of the parameter and the sender; bytes that are not a command at all raise
    whatever `msgpack` or the dict raised, and `drain` refuses those as before.
    """
    import msgpack

    return _command_from(msgpack.unpackb(payload, raw=False))


def _hand_size(value: object, by: Actor) -> str | None:
    """**The size a hand reward names** (`ManualReward.size`; schema 31): `None` for the button,
    else a name of 1 to `TEXT_LIMIT` printable characters, never blank; anything else refuses the
    press, nothing given. Whether the session uses it is `taskd`'s to say."""
    if value is None:
        return None
    if (not isinstance(value, str) or not value.strip() or len(value) > TEXT_LIMIT
            or not value.isprintable()):
        raise CommandRefused(
            "reward", by,
            f"a hand reward names a size by a name of 1 to {TEXT_LIMIT} printable characters, or "
            f"none for the usual size, and {_quoted(value)} is not one, so it is refused; no "
            f"reward was given")
    return value


def _hand_count(value: object, by: Actor) -> int:
    """**How many tokens a hand-token press gives (above 0) or takes (below)** (`HandTokens.count`):
    a whole number from 1 to `HAND_TOKENS_LIMIT` either way, never a bool; anything else refuses the
    press, nothing given or taken."""
    if (isinstance(value, bool) or not isinstance(value, int) or value == 0
            or abs(value) > HAND_TOKENS_LIMIT):
        raise CommandRefused(
            HandTokens.KIND, by,
            f"a hand token gives (above 0) or takes (below 0) a whole number of tokens, from 1 to "
            f"{HAND_TOKENS_LIMIT} either way, and {_quoted(value)} is not one, so it is refused; no "
            f"token was given or taken")
    return value


def _add_size(data: dict, by: Actor) -> AddSize:
    """**A person's answer to the ask for a missing size, by its shape** (`AddSize`; the reward
    structure's §8, item 10): a name of 1 to `TEXT_LIMIT` printable characters, never blank; a
    starting value and a maximum, each a number and never a bool; and whether the warning on a
    maximum above 10 mL was accepted, true or false. Anything else is refused, nothing saved.
    What the numbers may be -- real, 0 or more, the value not past the maximum -- is `sizes.ask`'s
    to say, the one copy of item 10's checks."""
    name = data.get("name")
    if (not isinstance(name, str) or not name.strip() or len(name) > TEXT_LIMIT
            or not name.isprintable()):
        raise CommandRefused(
            AddSize.KIND, by,
            f"a size is named by 1 to {TEXT_LIMIT} printable characters, and {_quoted(name)} is "
            f"not one, so it is refused; nothing was saved")
    numbers = {}
    for key in ("value", "maximum"):
        number = data.get(key)
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            raise CommandRefused(
                AddSize.KIND, by,
                f"a size's {'starting value' if key == 'value' else key} is a number of its unit, "
                f"and {_quoted(number)} is not one, so it is refused; nothing was saved")
        numbers[key] = number
    accept_high = data.get("accept_high")
    if not isinstance(accept_high, bool):
        raise CommandRefused(
            AddSize.KIND, by,
            f"whether the warning on a maximum above 10 mL was accepted is true or false, and "
            f"{_quoted(accept_high)} is neither, so it is refused; nothing was saved")
    return AddSize(by=by, name=name, value=numbers["value"], maximum=numbers["maximum"],
                   accept_high=accept_high)


def _command_from(data: dict) -> Command:
    """A command from its fields, every one checked before a command exists (M8, P4d-2b
    b2a): what `_decode_command` reads off the wire, and since P4d-2b b3a-2 what
    `serve.parse_command` builds `wlx taskd`'s four commands from, so a page's body is
    checked by exactly the rules the rig checks the packet by (the b3a-2 plan, decision
    3). Raises `CommandRefused` for a command that is malformed, naming what it could of
    the parameter and the sender, `ValueError` for a kind this file does not know, and
    whatever a mapping raises for data that is not one."""
    kind = data["kind"]
    if kind == "set":
        name = data.get("name")
        if not isinstance(name, str) or not name or len(name) > TEXT_LIMIT:
            raise CommandRefused(
                "<transport>",
                _sender(data.get("by")),
                f"a setting arrived with no parameter name it could be for "
                f"({_quoted(name)}), so it is refused",
            )
        by = _actor(data.get("by"), name)
        return SetParameter(name=name, value=_setting(data.get("value"), name, by), by=by,
                            cid=_cid(data, kind, by))
    if kind == ManualReward.KIND:
        by = _actor(data.get("by"), kind)
        return ManualReward(by=by, size=_hand_size(data.get("size"), by))
    if kind == AddSize.KIND:
        by = _actor(data.get("by"), kind)
        return _add_size(data, by)
    if kind == HandTokens.KIND:
        by = _actor(data.get("by"), kind)
        return HandTokens(by=by, count=_hand_count(data.get("count"), by))
    if kind == PayOut.KIND:
        return PayOut(by=_actor(data.get("by"), kind))
    simple = {
        command.KIND: command
        for command in (Stop, Pause, Resume, CancelScheduledStop)
    }
    if kind in simple:
        return simple[kind](by=_actor(data.get("by"), kind))
    if kind in (NextBlock.KIND, BackBlock.KIND):
        by = _actor(data.get("by"), kind)
        moved = NextBlock if kind == NextBlock.KIND else BackBlock
        return moved(by=by, suggestion=_suggestion(data, kind, by, optional=True))
    if kind == Decline.KIND:
        by = _actor(data.get("by"), kind)
        return Decline(suggestion=_suggestion(data, kind, by), by=by)
    if kind == EyeCommand.KIND:
        return _eye_command(data)
    if kind == TrackerCommand.KIND:
        return _tracker_command(data)
    if kind == "mark":
        return _mark(data)
    if kind == "schedule":
        by = _actor(data.get("by"), "schedule")
        why = check_schedule(data.get("stop"), data.get("value"))
        if why is not None:
            raise CommandRefused("schedule", by, f"{why}, so it is refused")
        return ScheduleStop(kind=data["stop"], value=data["value"], by=by)
    if kind == "open":
        by = _actor(data.get("by"), "open")
        if data.get("deployment") in (None, ""):
            raise CommandRefused(
                "open", by,
                "a deployment must be chosen -- head-fixed or chaired, with no default "
                "(WEL-06) -- so this open is refused",
            )
        # **`cage_side` only with a kiosk block, and a kiosk block only with `cage_side`** (the
        # kiosk plan's Task 7; the PI's welfare approval of 2026-12-06, item 7): a one-animal
        # session is on a rig, and the one session cage-side is a kiosk's, with its group.
        block = data.get("kiosk")
        if block is None and data.get("deployment") == "cage_side":
            raise CommandRefused(
                "open", by,
                "cage_side opens only as a kiosk session, with its kiosk block -- a one-animal "
                "session is rig_fixed or rig_chaired -- and this open has none, so it is refused",
            )
        if block is not None and data.get("deployment") != "cage_side":
            raise CommandRefused(
                "open", by,
                f"a kiosk block opens a cage_side session, and this open's deployment is "
                f"{_quoted(data.get('deployment'))}, so it is refused",
            )
        if block is None and data.get("deployment") not in ("rig_fixed", "rig_chaired"):
            raise CommandRefused(
                "open", by,
                f"a session's deployment is rig_fixed or rig_chaired, and "
                f"{_quoted(data.get('deployment'))} is neither, so it is refused",
            )
        if data.get("view") not in ("direct", "stereoscope"):
            raise CommandRefused(
                "open", by,
                f"a session's setup is direct or stereoscope, and "
                f"{_quoted(data.get('view'))} is neither, so it is refused",
            )
        if data.get("session_kind") not in SESSION_KINDS:
            raise CommandRefused(
                "open", by,
                f"a session is for training, piloting or recording, and "
                f"{_quoted(data.get('session_kind'))} is none of them, so it is refused",
            )
        if data.get("answer") not in (None, "confirm", "amend"):
            raise CommandRefused(
                "open", by,
                f"a departure is answered confirm, amend or none, and "
                f"{_quoted(data.get('answer'))} is none of them, so it is refused",
            )
        delivered = data.get("delivered_today")
        if delivered is not None:
            try:
                finite = (
                    not isinstance(delivered, bool)
                    and isinstance(delivered, (int, float))
                    and math.isfinite(delivered)
                )
            except OverflowError:
                finite = False
            if not finite:
                raise CommandRefused(
                    "open", by,
                    f"delivered_today is mL or nothing, and {_quoted(delivered)} is "
                    f"neither, so it is refused",
                )
            delivered = float(delivered)
        # **A real open names no number** (XC-460; the sync box client's design §2): the sync box
        # gives it, so its `session_id` is `""`, which `Service._session_for` requires; a demo's is
        # its own. Either is text of at most `TEXT_LIMIT` characters.
        number = data.get("session_id")
        if not isinstance(number, str) or len(number) > TEXT_LIMIT:
            raise CommandRefused(
                "open", by,
                f"an 'open' command's session_id is text of 0 to {TEXT_LIMIT} characters, empty "
                f"for a session whose number the sync box gives, and {_quoted(number)} is not, so "
                f"it is refused",
            )
        reason = data.get("amend_reason", "")
        if not isinstance(reason, str) or len(reason) > NOTE_LIMIT:
            raise CommandRefused(
                "open", by,
                f"an amend_reason is text of at most {NOTE_LIMIT} characters, so this "
                f"one is refused",
            )
        # Demo mode's Task 9: a demo is true or false, and false where it is absent (a sender that
        # never names one opens a live session, as every open before demo mode did).
        demo = data.get("demo", False)
        if not isinstance(demo, bool):
            raise CommandRefused(
                "open", by,
                f"an open's demo is true or false, and {_quoted(demo)} is neither, so it is "
                f"refused",
            )
        systems = data.get("systems")
        if systems is not None and (
                not isinstance(systems, (list, tuple))
                or any(not isinstance(name, str) for name in systems)
                or handoff.unknown_systems(systems)):
            raise CommandRefused(
                "open", by,
                f"the systems recording a session are from {', '.join(handoff.SYSTEMS)}, the ones "
                f"the data pipeline knows, and {_quoted(systems)} is not that, so it is refused",
            )
        accepted = data.get("accepted")
        if (
            not isinstance(accepted, (list, tuple))
            or len(accepted) > ACKNOWLEDGED_LIMIT
            or not all(
                isinstance(pair, (list, tuple))
                and len(pair) == 2
                and isinstance(pair[0], str) and 0 < len(pair[0]) <= TEXT_LIMIT
                and isinstance(pair[1], str) and 0 < len(pair[1]) <= NOTE_LIMIT
                for pair in accepted
            )
        ):
            raise CommandRefused(
                "open", by,
                f"a session's accepted warnings are at most {ACKNOWLEDGED_LIMIT}, each a code of "
                f"at most {TEXT_LIMIT} characters and its sentence of at most {NOTE_LIMIT}, and "
                f"{_quoted(accepted)} is not that, so it is refused",
            )
        if block is not None:
            named = [key for key in ("animal", "departure", "amend_to", "amend_reason")
                     if data.get(key) not in (None, "")]
            named += [key for key in ("answer", "delivered_today") if data.get(key) is not None]
            if named:
                raise CommandRefused(
                    "open", by,
                    f"a kiosk session names no animal, departure, fluid or answer -- its animals "
                    f"are its group's, and none leaves its cage -- and this open names its "
                    f"{', '.join(named)}, so it is refused",
                )
            return OpenSession(
                by=by, session_id=number, animal="", deployment="cage_side", view=data["view"],
                session_kind=data["session_kind"], departure="", delivered_today=None,
                answer=None, amend_to=None, amend_reason="",
                accepted=tuple((code, detail) for code, detail in accepted), demo=demo,
                kiosk=_kiosk(block, by),
            )
        return OpenSession(
            by=by,
            session_id=number,
            animal=_word(data, "animal", "open", by),
            deployment=data["deployment"],
            view=data["view"],
            session_kind=data["session_kind"],
            departure=_word(data, "departure", "open", by),
            delivered_today=delivered,
            answer=data.get("answer"),
            amend_to=_word(data, "amend_to", "open", by, optional=True),
            amend_reason=reason,
            accepted=tuple((code, detail) for code, detail in accepted),
            demo=demo,
            systems=None if systems is None else handoff.ordered(systems),
            where=_where(data, "open", by),
            confirmed=_confirmed(data, "open", by),
        )
    if kind in ("check", "start"):
        by = _actor(data.get("by"), kind)
        task = _word(data, "task", kind, by)
        values = _values(data, kind, by)
        # The plan, by its name in the task, or none for the plain run (engine build C2b).
        plan = _word(data, "plan", kind, by, optional=True)
        # And the block of it the run starts at, or none for its first (the pop-out search
        # build's Task 6).
        start_block = _word(data, "start_block", kind, by, optional=True)
        if kind == "check":
            return CheckRun(by=by, task=task, values=values, plan=plan, start_block=start_block)
        trials = data.get("trials")
        if isinstance(trials, bool) or not isinstance(trials, int) or not 1 <= trials <= TRIALS_LIMIT:
            raise CommandRefused(
                "start", by,
                f"a run's trials are a whole number from 1 to {TRIALS_LIMIT}, and "
                f"{_quoted(trials)} is not one, so it is refused",
            )
        acknowledged = data.get("acknowledged")
        if (
            not isinstance(acknowledged, (list, tuple))
            or len(acknowledged) > ACKNOWLEDGED_LIMIT
            or not all(isinstance(a, str) and 0 < len(a) <= TEXT_LIMIT for a in acknowledged)
        ):
            raise CommandRefused(
                "start", by,
                f"a run's acknowledged items are at most {ACKNOWLEDGED_LIMIT} names, and "
                f"{_quoted(acknowledged)} is not that, so it is refused",
            )
        # The config picked (the paradigms build's Task 7): none where absent, else a name under
        # the one rule, refused here before any path is built from it.
        config = _word(data, "config", kind, by, optional=True)
        if config is not None and _breaks_name_rule(config):
            raise CommandRefused(
                "start", by,
                f"a run's config is named by one name -- lowercase words joined by single "
                f"underscores, {NAME_MIN}-{NAME_MAX} characters, starting with a letter -- and "
                f"{_quoted(config)} is not one, so it is refused",
            )
        return StartRun(by=by, task=task, values=values, trials=trials,
                        acknowledged=tuple(acknowledged), plan=plan, start_block=start_block,
                        config=config)
    if kind == "end":
        by = _actor(data.get("by"), "end")
        confirm = data.get("confirm", False)
        if not isinstance(confirm, bool):
            raise CommandRefused(
                "end", by, f"confirm is true or false, and {_quoted(confirm)} is neither, so it is refused"
            )
        return EndSession(
            by=by,
            session_id=_word(data, "session_id", "end", by, optional=True),
            returned=_word(data, "returned", "end", by, optional=True),
            confirm=confirm,
        )
    if kind == "resume_session":
        by = _actor(data.get("by"), kind)
        return ResumeSession(by=by, session_id=_word(data, "session_id", kind, by))
    if kind == "clear":
        by = _actor(data.get("by"), kind)
        rest = data.get("rest", False)
        if not isinstance(rest, bool):
            raise CommandRefused(
                "clear", by,
                f"a 'clear' command's rest is true or false, and {_quoted(rest)} is neither, so it "
                f"is refused",
            )
        return ClearOwed(condition=_word(data, "condition", kind, by), by=by, rest=rest)
    if kind == "drum":
        by = _actor(data.get("by"), kind)
        if data.get("scope") not in DRUM_SCOPES:
            raise CommandRefused(
                "drum", by,
                f"drumming is switched {', '.join(DRUM_SCOPES[:-1])} or {DRUM_SCOPES[-1]}, and "
                f"{_quoted(data.get('scope'))} is none of them, so it is refused",
            )
        return Drum(scope=data["scope"], by=by)
    if kind == "training":
        by = _actor(data.get("by"), kind)
        if data.get("setting") not in TRAINING:
            raise CommandRefused(
                "training", by,
                f"a training setting is {' or '.join(TRAINING)}, and "
                f"{_quoted(data.get('setting'))} is neither, so it is refused",
            )
        if not isinstance(data.get("on"), bool):
            raise CommandRefused(
                "training", by,
                f"a 'training' command's on is true or false, and {_quoted(data.get('on'))} is "
                f"neither, so it is refused",
            )
        return Training(setting=data["setting"], on=data["on"], by=by)
    if kind == "shaping":
        by = _actor(data.get("by"), kind)
        if data.get("position") not in SHAPING:
            raise CommandRefused(
                "shaping", by,
                f"the training switch is {', '.join(SHAPING[:-1])} or {SHAPING[-1]}, and "
                f"{_quoted(data.get('position'))} is none of them, so it is refused",
            )
        return Shaping(position=data["position"], by=by)
    if kind == "hand_back":
        by = _actor(data.get("by"), kind)
        return HandBack(name=_word(data, "name", kind, by), by=by, cid=_cid(data, kind, by))
    if kind == "range":
        by = _actor(data.get("by"), kind)
        name = _word(data, "name", kind, by)
        return SetRange(name=name, numbers=_numbers(data, name, by), by=by,
                        cid=_cid(data, kind, by))
    if kind == "form":
        by = _actor(data.get("by"), kind)
        name = _word(data, "name", kind, by)
        shape = data.get("shape")
        if not isinstance(shape, str) or shape not in FORM_SHAPES:
            raise CommandRefused(
                kind, by,
                f"a 'form' command's shape is one of {', '.join(FORM_SHAPES)}, and "
                f"{_quoted(shape)} is not one, so it is refused",
            )
        # A list's draw carries no numbers; any it does carry are decoded as a range's are, and
        # the session says which its shape takes (`taskd.Session._form`).
        numbers = ({} if data.get("numbers") in (None, {})
                   else _numbers(data, name, by, kind=kind))
        return SetForm(name=name, shape=shape, numbers=numbers, by=by,
                       values=_listed(data, "values", name, by),
                       weights=_listed(data, "weights", name, by), cid=_cid(data, kind, by))
    if kind == "color":
        by = _actor(data.get("by"), kind)
        return SetColor(name=_word(data, "name", kind, by),
                        colorset=_word(data, "colorset", kind, by),
                        color=_word(data, "color", kind, by), by=by,
                        cid=_cid(data, kind, by))
    if kind == "choice":
        by = _actor(data.get("by"), kind)
        return SetChoice(name=_word(data, "name", kind, by),
                         choice=_word(data, "choice", kind, by), by=by,
                         cid=_cid(data, kind, by))
    if kind == "define_color":
        by = _actor(data.get("by"), kind)
        new_set = data.get("new_set")
        if not isinstance(new_set, bool):
            raise CommandRefused(
                kind, by,
                f"a 'define_color' command's new_set is true or false, and {_quoted(new_set)} is "
                f"neither, so it is refused",
            )
        from wl_xcon.colordef import METHODS

        method = data.get("method")
        if not isinstance(method, str) or method not in METHODS:
            raise CommandRefused(
                kind, by,
                f"a new color is defined by {', '.join(METHODS)}, and {_quoted(method)} is none of "
                f"them, so it is refused",
            )
        name = _word(data, "name", kind, by)
        return DefineColor(colorset=_word(data, "colorset", kind, by), new_set=new_set, name=name,
                           method=method, numbers=_numbers(data, name, by, kind=kind), by=by)
    if kind == "revert":
        by = _actor(data.get("by"), kind)
        change = data.get("change")
        if (
            isinstance(change, bool)
            or not isinstance(change, int)
            or not 0 <= change <= TRIALS_LIMIT
        ):
            raise CommandRefused(
                "revert",
                by,
                f"a 'revert' command's change is a whole number from 0 to {TRIALS_LIMIT}, the "
                f"run's start or a change id, and {_quoted(change)} is not one, so it is refused",
            )
        return Revert(change=change, by=by)
    if kind == ApplyMany.KIND:
        by = _actor(data.get("by"), kind)
        cid = _named_cid(data, kind, by)
        return ApplyMany(changes=_changes(data, by), cid=cid, by=by)
    if kind == Withdraw.KIND:
        by = _actor(data.get("by"), kind)
        return Withdraw(cid=_named_cid(data, kind, by), by=by)
    if kind == ToLane.KIND:
        return _lane(data)
    if kind in _KIOSK_KINDS_ON_WIRE:
        return _kiosk_command(kind, data)
    if kind == Judge.KIND:
        return _judge_from(data)
    raise ValueError(f"unknown command kind on the wire: {_quoted(kind)}")


def _lane(data: dict) -> ToLane:
    """**A lane command, every field checked** (`ToLane`; the kiosk plan's Task 9): its animal, an
    animal ID, and its command, a map of one of `LANE_KINDS`, decoded by its own kind's rule. Refused
    otherwise (`CommandRefused`), naming the lane command and whoever its command says sent it."""
    inner = data.get("command")
    by = _sender(inner.get("by")) if isinstance(inner, dict) else None
    animal = data.get("animal")
    if not isinstance(animal, str) or not is_id(animal):
        raise CommandRefused(ToLane.KIND, by, (
            f"a lane command names its animal by its ID (1 to 8 lowercase letters or digits), and "
            f"{_quoted(animal)} is not one, so it is refused"))
    if not isinstance(inner, dict) or inner.get("kind") not in LANE_KINDS:
        what = _quoted(inner.get("kind") if isinstance(inner, dict) else inner)
        raise CommandRefused(ToLane.KIND, by, (
            f"a lane command carries a command for one animal's run, and {what} is not one -- "
            f"never another lane command, nor one for the service -- so it is refused"))
    return ToLane(animal=animal, command=_command_from(inner))


#: **The kiosk's own commands' wire kinds** (XC-686; the kiosk plan's Task 18).
_KIOSK_KINDS_ON_WIRE = frozenset({"enroll", "assert_animal", "end_assertion", "edit_assignment",
                                  "approve_assignment", "acknowledge_restart"})
#: **The fields an assignment edit may carry** (`EditAssignment.fields`): `assignment.FIELDS`, which
#: this module cannot import (`assignment` imports it), held equal to it by a test.
ASSIGNMENT_FIELDS = ("task", "plan", "start_block", "values", "trials")


def _animal_of(data: dict, kind: str, by: Actor) -> str:
    animal = data.get("animal")
    if not isinstance(animal, str) or not is_id(animal):
        raise CommandRefused(kind, by, (
            f"a '{kind}' command names its animal by its ID (1 to 8 lowercase letters or digits), "
            f"and {_quoted(animal)} is not one, so it is refused"))
    return animal


def _assignment_value(value: object) -> bool:
    """Whether `value` is what an assignment's field may hold on the wire: nothing, a word, a
    finite number (not a bool), or -- for its settings -- a map of names to those."""
    if value is None or (isinstance(value, str) and len(value) <= TEXT_LIMIT):
        return True
    return _scalar(value) is not None


def _kiosk_command(kind: str, data: dict):
    """**One of the kiosk's own commands, every field checked** (XC-686): who sent it, by
    `_actor`; an animal by its ID; an enrollment's `on`, a flag; an edit's `fields`, a map of
    `ASSIGNMENT_FIELDS`, each a word, a number or nothing, and `values` a map of at most
    `VALUES_LIMIT` settings, each a name and a word or a number (what each may be is the
    assignment's to judge, `assignment.propose`); an approval's acknowledged items, at most
    `ACKNOWLEDGED_LIMIT` names. Refused otherwise (`CommandRefused`)."""
    by = _actor(data.get("by"), kind)
    if kind == Enroll.KIND:
        on = data.get("on")
        if not isinstance(on, bool):
            raise CommandRefused(kind, by, f"an 'enroll' command's on is true or false, and "
                                           f"{_quoted(on)} is not, so it is refused")
        return Enroll(on=on, by=by)
    if kind == EndAssertion.KIND:
        return EndAssertion(by=by)
    if kind == AcknowledgeRestart.KIND:
        return AcknowledgeRestart(by=by)
    animal = _animal_of(data, kind, by)
    if kind == AssertAnimal.KIND:
        return AssertAnimal(animal=animal, by=by)
    if kind == ApproveAssignment.KIND:
        items = data.get("acknowledged")
        if (not isinstance(items, list) or len(items) > ACKNOWLEDGED_LIMIT
                or not all(isinstance(item, str) and item and len(item) <= TEXT_LIMIT
                           for item in items)):
            raise CommandRefused(kind, by, (
                f"an approval's acknowledged items are at most {ACKNOWLEDGED_LIMIT} pre-flight "
                f"item names, and {_quoted(items)} is not that, so it is refused"))
        return ApproveAssignment(animal=animal, acknowledged=tuple(items), by=by)
    fields = data.get("fields")
    if (not isinstance(fields, dict) or not fields
            or not all(name in ASSIGNMENT_FIELDS for name in fields)):
        raise CommandRefused(kind, by, (
            f"an assignment edit is a map of some of {', '.join(ASSIGNMENT_FIELDS)}, and "
            f"{_quoted(fields)} is not, so it is refused"))
    for name, value in fields.items():
        if name == "values":
            good = (isinstance(value, dict) and len(value) <= VALUES_LIMIT
                    and all(isinstance(key, str) and key and len(key) <= TEXT_LIMIT
                            and _assignment_value(item) and item is not None
                            for key, item in value.items()))
        else:
            good = _assignment_value(value)
        if not good:
            raise CommandRefused(kind, by, (
                f"an assignment edit's {name} is not one its field can hold ({_quoted(value)}), "
                f"so it is refused"))
    return EditAssignment(animal=animal, fields=dict(fields), by=by)


#: **The most animals a kiosk block names**, enrolled or on its roster: a bound on one packet's
#: reach, not a rule about a group's size.
KIOSK_ANIMALS_LIMIT = 32


def _kiosk(data: object, by: Actor) -> KioskOpen:
    """**A kiosk open's block, every field checked** (`KioskOpen`): the cage and the group as text;
    the enrolled animals, at least one, and the roster, each animal ID once and the roster's all
    enrolled; and the settings by `kiosk.Settings`' own rule. Refused otherwise, naming the field.
    `finger_mm` absent or `None` is none sent, the kiosk's placeholder (`KioskOpen`'s docstring);
    `pump_retry_s` absent or `None`, the default wait (`PUMP_RETRY_S`)."""
    if not isinstance(data, dict):
        raise CommandRefused("open", by, f"a kiosk block is a map of its cage, group, animals and "
                                         f"settings, and {_quoted(data)} is not one, so it is "
                                         f"refused")
    for key in ("cage", "group"):
        value = data.get(key)
        if not isinstance(value, str) or not value or len(value) > TEXT_LIMIT:
            raise CommandRefused("open", by, f"a kiosk's {key} is text of 1 to {TEXT_LIMIT} "
                                             f"characters, and {_quoted(value)} is not, so it is "
                                             f"refused")
    lists = {}
    for key in ("enrolled", "roster"):
        value = data.get(key)
        if (not isinstance(value, (list, tuple)) or len(value) > KIOSK_ANIMALS_LIMIT
                or not all(isinstance(animal, str) and is_id(animal) for animal in value)
                or len(set(value)) != len(value) or (key == "enrolled" and not value)):
            least = "at least one and " if key == "enrolled" else ""
            raise CommandRefused("open", by, (
                f"a kiosk's {key} animals are {least}at most {KIOSK_ANIMALS_LIMIT} animal IDs (1 "
                f"to 8 lowercase letters or digits), each once, and {_quoted(value)} is not that, "
                f"so it is refused"))
        lists[key] = tuple(value)
    stray = sorted(set(lists["roster"]) - set(lists["enrolled"]))
    if stray:
        raise CommandRefused("open", by, (
            f"a kiosk's roster names animals its group enrolls, and {', '.join(stray)} is not "
            f"enrolled, so it is refused"))
    from wl_xcon.kiosk import Settings

    finger = data.get("finger_mm")
    retry = data.get("pump_retry_s")
    retry = PUMP_RETRY_S if retry is None else retry
    try:
        Settings(threshold=data.get("threshold"), grace_s=data.get("grace_s"),
                 frames=data.get("frames"), frame_bytes=data.get("frame_bytes"),
                 manual_doses=data.get("manual_doses"), finger_mm=finger, pump_retry_s=retry)
    except ValueError as refused:
        raise CommandRefused("open", by, f"{refused}, so it is refused") from None
    return KioskOpen(cage=data["cage"], group=data["group"], enrolled=lists["enrolled"],
                     roster=lists["roster"], threshold=float(data["threshold"]),
                     grace_s=float(data["grace_s"]), frames=data["frames"],
                     frame_bytes=data["frame_bytes"], manual_doses=data["manual_doses"],
                     finger_mm=None if finger is None else float(finger),
                     pump_retry_s=float(retry))


#: **The highest count a draft may carry** (`Judge.seq`): 2**53, the largest whole number a page's
#: script counts exactly, and within the wire's signed integers.
SEQ_LIMIT = 2 ** 53


def _judge_from(data: dict) -> Judge:
    """**A `Judge` off the wire** (the setting drawings plan's Call 3), every field checked before
    it exists. **Not a command**, so no one's: a `by` or a `cid` on it is refused, and each refusal
    here is filed under `judge` and by nobody. Its asker is `ASKER`'s sixteen lowercase hex digits,
    its `seq` a whole number from 0 to `SEQ_LIMIT`; its changes are decoded by `_changes`, an
    apply's rule, so each change takes no `by` or `cid` of its own and every value and number passes
    `_setting`, M8's rule, welfare-listed and called unchanged -- each by `DRAFT`, which is never
    recorded, since a `Judge` is never staged."""
    own = sorted(key for key in ("by", "cid") if key in data)
    if own:
        raise CommandRefused(
            "judge", None,
            f"a 'judge' asks what a draft would do and takes no {' or '.join(own)}: a draft is no "
            f"one's act and is never recorded, so it is refused",
        )
    asker = data.get("asker")
    if not isinstance(asker, str) or ASKER.fullmatch(asker) is None:
        raise CommandRefused(
            "judge", None,
            f"a 'judge' names its asker by sixteen lowercase hex digits, and {_quoted(asker)} is "
            f"not that, so it is refused",
        )
    seq = data.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq <= SEQ_LIMIT:
        raise CommandRefused(
            "judge", None,
            f"a 'judge' counts its draft by a whole number from 0 to {SEQ_LIMIT}, and "
            f"{_quoted(seq)} is not one, so it is refused",
        )
    return Judge(asker=asker, seq=seq,
                 changes=_changes({**data, "by": actors.to_map(DRAFT)}, None, kind="judge"))


def _suggestion(data: dict, kind: str, by: Actor, *, optional: bool = False) -> int | None:
    """**The rig's suggestion a command answers** (the pop-out search build, 2026-11-07): the id of
    its `suggested` change row, a whole number from 1 to `TRIALS_LIMIT`, the wire's own
    signed-integer range -- or, where `optional`, absent or `None`, a move by hand. Anything else
    is refused here, before any session sees it (`CommandRefused`)."""
    value = data.get("suggestion")
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= TRIALS_LIMIT:
        named = "it names none" if value is None else f"{_quoted(value)} is not one"
        raise CommandRefused(
            kind, by,
            f"a {kind!r} command names the rig's suggestion by its id, a whole number from 1, and "
            f"{named}, so it is refused",
        )
    return value


def _instant(data: dict, key: str, by: Actor) -> float | None:
    """`pressed_at` or `received_at`: absent or `None` is `None`; otherwise a finite
    number of POSIX seconds, or the mark is refused."""
    value = data.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise CommandRefused(
            "mark",
            by,
            f"a mark's {key} is POSIX seconds or nothing, and {value!r} is neither, "
            f"so it is refused",
        )
    return float(value)


def _mark(data: dict) -> Mark:
    """A `Mark` from the wire, every field checked (the M8 rule, for the note)."""
    by = _actor(data.get("by"), "mark")
    number = data.get("mark")
    if (
        isinstance(number, bool)
        or not isinstance(number, int)
        or not 1 <= number <= MARK_LIMIT
    ):
        raise CommandRefused(
            "mark",
            by,
            f"a mark's note must name its mark number, 1 to {MARK_LIMIT}, and "
            f"{number!r} is not one, so it is refused",
        )
    note = data.get("note")
    if not isinstance(note, str) or len(note) > NOTE_LIMIT:
        raise CommandRefused(
            "mark",
            by,
            f"a mark's note is text of at most {NOTE_LIMIT} characters, and this one "
            f"is not, so it is refused",
        )
    return Mark(
        mark=number,
        note=note,
        by=by,
        pressed_at=_instant(data, "pressed_at", by),
        received_at=_instant(data, "received_at", by),
    )


class Link(Protocol):
    #: Refusals this link produced itself, rather than `Session.set` -- a wire packet
    #: that could not be turned into a `Command`. **Part of the protocol, not an
    #: extension `ZmqLink` happens to carry**, and that is the whole point: it used to
    #: be reached through `getattr(link, "refused", ())`, so renaming it on `ZmqLink`
    #: would have made transport refusals disappear from telemetry with nothing
    #: raising. An implementation that cannot produce one answers with an empty
    #: sequence and says so, the way `dio.Absent` is explicit about having no card.
    refused: "list[Refused] | tuple[Refused, ...]"
    #: How many `refused` entries this link has already discarded to stay inside
    #: `REFUSAL_HISTORY`. Rolled into `Telemetry.refusals_dropped`.
    refused_dropped: int
    #: **Where the page's pointer reports arrive** (demo mode §3.8), the link's fourth endpoint, or
    #: `None` for a link with none, on which no demo can be steered.
    gaze_endpoint: "str | None"

    def publish(self, telemetry: Telemetry | Idle | Drawn) -> None:
        """Offer telemetry to whoever is listening. **Must never block**: latest-wins
        telemetry that could stall a trial boundary would make a view able to delay an
        experiment. A demo's world also publishes its screen, a `Drawn`, inside a trial (demo
        mode §3.9)."""

    def publish_gaze(self, packet: bytearray) -> None:
        """**Where the eyes are now, already packed** (`GazePacket`, a `GazeNow`; the
        eye-calibration block's Task 12), offered to whoever is listening, **from a frame**: it
        never blocks, builds nothing, and drops what cannot be sent at once, as `publish` does."""

    def drain(self) -> list[Command]:
        """Every command that has arrived since the last call. Non-blocking, and each
        command is returned once."""

    def mark_signal(self) -> int:
        """The number of one mark signal waiting, or `0` when none is (P4d-2b spec
        §5.1). **Called once per frame** by the trial loop, and at every trial
        boundary: it never blocks, does bounded work, and on a live link allocates
        nothing when no signal is waiting (`ZmqLink.mark_signal`). Each signal is
        returned once."""

    def idle(self, timeout: float) -> int:
        """**While paused**: wait up to `timeout` seconds for a console to say
        anything -- a mark signal or a command -- and return the mark's number if one
        arrived, else `0`. A command is left for `drain`. The paused loop's one wait,
        so a mark is stamped and a resume is read as soon as either arrives."""

    def gaze_into(self, buffer: bytearray) -> int:
        """**One pointer report read into `buffer`** (demo mode §3.8): its size, which may be
        larger than the buffer, a part then read; or `-1` with none waiting. **Called up to
        `pointer.DRAIN` times a frame** by a demo's `pointer.Source`: it never blocks, does bounded
        work, and on a live link allocates no bytes object (`ZmqLink.gaze_into`)."""


@dataclass(frozen=True, slots=True)
class Absent:
    """No console, and that is a legitimate configuration. **Unlike `dio.Absent` and
    `run.Unwired`, this one is silent, not refusing**, because what is lost differs.
    A dropped event code is missing from a recording forever, and a dropped reward is
    fluid an animal worked for -- either is catastrophic. But telemetry nobody
    subscribed to loses nothing; the record is the record. A session with no console
    attached is exactly how the cage-side kiosk runs."""

    #: Always empty, and it is a statement rather than an oversight: `Absent` never
    #: sees wire bytes, so it can never fail to decode one. Declared here so that
    #: `Telemetry.of` can read `session.link.refused` outright -- see its docstring.
    refused: tuple = ()
    #: Always zero, for the same reason: nothing to keep, so nothing to discard.
    refused_dropped: int = 0
    #: No gaze channel: no demo is steered without a console (demo mode §3.8).
    gaze_endpoint: "str | None" = None

    def publish(self, telemetry: Telemetry | Idle | Drawn) -> None:
        return None

    def publish_gaze(self, packet: bytearray) -> None:
        return None

    def drain(self) -> list[Command]:
        return []

    def mark_signal(self) -> int:
        return 0

    def idle(self, timeout: float) -> int:
        """Nothing can arrive, so the wait is the whole of it. **A session with no
        console is paused only by the rig itself** (`taskd.SYSTEM_DISPLAY`, since build
        E's Task 9: its display process died): no console can send `Pause`, and none can
        send `Resume` or `Stop` either, so the paused loop waits here, pass after pass,
        until the display is back in the session's mode and the rig resumes it, or the
        out-of-cage limit (or a scheduled stop) ends it. It waits rather than returning
        at once, so that loop does not spin."""
        time.sleep(timeout)
        return 0

    def gaze_into(self, buffer: bytearray) -> int:
        """Nothing ever arrives: `-1`, none waiting."""
        return -1


#: **How many idles in a row `Simulated` hands nothing over before it raises** (build E's whole-build
#: review, M1): far past any test's script of a pause (`tests/test_display_fault.py`'s budget is 60)
#: and a few seconds of a spinning paused loop, so a session nothing can end fails its test.
IDLE_LIMIT = 5000


@dataclass
class Simulated:
    """The in-process link a test drives. A complete `Link` implementation that does
    not abstract away the state -- every telemetry message is kept in `published`, and
    every command queued by the test is delivered exactly once to the next `drain()`
    call, never appearing again. This allows test code to verify both directions: that
    the session published telemetry when expected, and that commands work their way in
    only when the test staged them."""

    published: list = field(default_factory=list)
    _queued: list = field(default_factory=list)
    #: See `Absent.refused` -- same reasoning. A queued command is handed over as an
    #: object, never as bytes, so nothing here can fail to decode. A test that needs
    #: transport refusals in telemetry can still put `Refused` rows in this list
    #: directly, which is what makes it a field rather than a constant.
    refused: list = field(default_factory=list)
    refused_dropped: int = 0
    #: Mark signals a test has sent, oldest first: `mark_signal` and `idle` hand
    #: each over once (P4d-2b b2a).
    marks: list = field(default_factory=list)
    #: **Pointer reports a test has sent, oldest first** (demo mode §3.8): `gaze_into` hands each
    #: over once, as the gaze socket would.
    gazes: list = field(default_factory=list)
    #: A name for the gaze channel `gazes` is, so a simulated link is one a demo can be steered
    #: on; `None` for a test of a link with none.
    gaze_endpoint: "str | None" = "simulated"
    #: **Where the eyes were, as a session sent it** (`publish_gaze`; the eye-calibration block's
    #: Task 12), oldest first, each a `GazeNow`.
    gazed: list = field(default_factory=list)
    #: Consecutive `idle` calls with nothing handed over since (no command queued or drained, no
    #: mark): `idle`'s guard against a session held paused that nothing can end.
    _idle_run: int = field(default=0, repr=False)

    def queue(self, command) -> None:
        self._idle_run = 0
        self._queued.append(command)

    def publish(self, telemetry: Telemetry | Idle | Drawn) -> None:
        self.published.append(telemetry)

    def publish_gaze(self, packet: bytearray) -> None:
        """Kept, decoded, in `gazed`, never in `published`: a test reading a session's frames reads
        no gaze among them."""
        self.gazed.append(decode(bytes(packet)))

    def drain(self) -> list[Command]:
        taken, self._queued = self._queued, []
        if taken:
            self._idle_run = 0
        return taken

    def mark_signal(self) -> int:
        return self.marks.pop(0) if self.marks else 0

    def idle(self, timeout: float) -> int:
        """Never waits: a simulated session's clocks are the test's, not this
        host's. A test that scripts what arrives while paused overrides this.

        **Bounded** (build E's whole-build review, M1): since the rig pauses a session
        itself when its display dies (`taskd.SYSTEM_DISPLAY`), a simulated session can be
        held paused with nothing to end it -- a no-op display failed and never recovered,
        no command queued, a wall clock that never reaches the out-of-cage limit -- and a
        paused loop on a link that never waits spins a core. After `IDLE_LIMIT`
        consecutive idles with nothing handed over it raises, so such a test fails rather
        than hangs."""
        mark = self.mark_signal()
        if mark:
            self._idle_run = 0
            return mark
        self._idle_run += 1
        if self._idle_run > IDLE_LIMIT:
            raise RuntimeError(
                f"a simulated session was held paused with nothing to end it: {IDLE_LIMIT} "
                f"idles in a row with no command and no mark (link.IDLE_LIMIT)")
        return 0

    def gaze_into(self, buffer: bytearray) -> int:
        """The oldest report a test sent, read into `buffer` as `recv_into` reads one, cut to the
        buffer, and its whole size; `-1` with none waiting. Each is handed over once."""
        if not self.gazes:
            return -1
        message = self.gazes.pop(0)
        part = min(len(message), len(buffer))
        buffer[:part] = message[:part]
        return len(message)


class RemoteBindRefused(Exception):
    """A `ZmqLink` was asked to bind somewhere other hosts can reach, without being
    told to. See `ZmqLink.__init__`'s `allow_remote`."""


#: What every command kind the REP socket accepts lets a sender do, for the sentence that
#: refuses a remote bind (XC-172), keyed by the kind on the wire and grouped by
#: service, `Command`'s order within each: `(service, words)`, `service` being `"both"` for a kind `wlx run` and
#: `wlx taskd` act on (in a run, or between runs where the words say so) and `"taskd"`
#: for a kind only `wlx taskd` acts on and a `wlx run` session refuses
#: (`taskd.Session._command`, `service._SERVICE_COMMANDS`). **A kind missing here is
#: left out of the refusal**, and `test_link.py` fails on one: it derives the kinds from
#: `Command`'s own members.
_COMMAND_EXPOSURE = {
    "set": ("both", "change a setting, a reward volume among them"),
    "stop": ("both", "stop the session, or in `wlx taskd` its run"),
    "pause": ("both", "pause the session, or in `wlx taskd` its run"),
    "resume": ("both", "resume it"),
    "mark": ("both", "put a mark's note on the record"),
    "schedule": ("both", "schedule a stop"),
    "cancel": ("both", "cancel a scheduled stop"),
    "reward": ("both", "give a manual reward, while paused or, in `wlx taskd`, between runs or while its return is awaited"),
    "tokens": ("both", "give or take a run's tokens, at the next trial boundary or, in `wlx taskd`, at the next run's start"),
    "pay_out": ("both", "pay out a run's tokens as fluid through its exchange size, or in `wlx taskd` the tokens a run that ended holds"),
    "clear": ("both", "clear trials from a condition's count"),
    "drum": ("both", "switch drumming"),
    "training": ("both", "switch a training setting"),
    "shaping": ("both", "switch training on, frozen or to the plan's full task"),
    "next_block": ("both", "move the run on a block"),
    "back_block": ("both", "move the run back a block"),
    "decline": ("both", "hold a stage move or a widening the rig suggests"),
    "eye": ("both", "skip or repeat a calibration dot, end the block, choose an eye map's kind or "
            "what follows a poor result, or change a calibration block's setting"),
    "hand_back": ("both", "hand a held setting back"),
    "range": ("both", "change a drawn range"),
    "form": ("both", "draw a timing setting each trial from a shape a person gives"),
    "color": ("both", "pick a color setting's hue by its set"),
    "choice": ("both", "pick one of a setting's declared choices by its words"),
    "apply_many": ("both", "apply several setting changes together, to the same trial"),
    "withdraw": ("both", "withdraw a setting change still waiting for the next trial"),
    "judge": ("both", "ask whether a draft of setting changes would warn or be refused, changing nothing"),
    "revert": ("both", "take the run's settings and ranges back to an earlier change"),
    "open": ("taskd", "open a session, recording the animal's departure time and the fluid it has already had today, and accepting warnings"),
    "check": ("taskd", "take a run's pre-flight"),
    "add_size": ("taskd", "add a reward size the animal's limits lack, its starting value and maximum, between runs"),
    "start": ("taskd", "start a run, acknowledging its unknown pre-flight items"),
    "end": ("taskd", "end a session, recording the animal's return time"),
    "resume_session": ("taskd", "resume a stranded session"),
    "lane": ("taskd", "send one animal's lane of a kiosk session a command for its run"),
    "enroll": ("taskd", "turn a kiosk's enrollment on or off, while which staff may say who is at it"),
    "assert_animal": ("taskd", "say, as staff, which animal is at a kiosk, crediting its trials and doses"),
    "end_assertion": ("taskd", "end a staff assertion of who is at a kiosk"),
    "edit_assignment": ("taskd", "propose a new version of an animal's standing kiosk assignment, a reward among its settings"),
    "approve_assignment": ("taskd", "approve an animal's standing kiosk assignment, acknowledging its pre-flight items"),
    "acknowledge_restart": ("taskd", "acknowledge a kiosk's restart, so the lab host is no longer told of it"),
    "tracker": ("taskd", "say that the animal's head is fixed, which lights the lamp at its eye, or that it is released, go on without eye tracking, and check or restart the eye tracker"),
    "define_color": ("taskd", "write a new color as a color set's proposed file, in the stimuli folder beside its tasks folder"),
}


def _what_a_command_port_exposes() -> str:
    """The commands the REP socket accepts, each kind by its wire name with what it does
    and which service acts on it, as one sentence's worth of words (XC-172): what
    `ZmqLink.__init__`'s refusal of a remote bind says an unauthenticated host could send.
    A cold path, built only when a bind is refused."""
    def listed(who: str) -> str:
        items = [f"`{kind}` ({words})" for kind, (service, words) in _COMMAND_EXPOSURE.items() if service == who]
        return ", ".join(items[:-1]) + f", and {items[-1]}"

    return (
        f"send any command the link accepts: to a `wlx run` session or a `wlx taskd` run, "
        f"{listed('both')}; and to `wlx taskd` alone, which a `wlx run` session refuses, "
        f"{listed('taskd')}"
    )


#: Transports that cannot leave this machine whatever follows them, so binding on one
#: is never a remote bind. `inproc` is in-process; `ipc` is a Unix socket on the local
#: filesystem.
_LOCAL_TRANSPORTS = ("inproc://", "ipc://")


def _binds_beyond_this_machine(endpoint: str) -> bool:
    """Whether binding `endpoint` would accept connections from other hosts.

    **Refuses by defaulting to `True` on anything it does not understand**, which is
    the direction that fails loudly. A wildcard (`tcp://*:5571`), an interface name
    (`tcp://eth0:5571`) and a transport not in `_LOCAL_TRANSPORTS` all come back
    `True` rather than being parsed harder and guessed at: the cost of a wrong `True`
    is an operator passing one more flag, and the cost of a wrong `False` is an open
    port on the lab network that nobody chose.

    `ipaddress` rather than a string prefix, so the whole of 127.0.0.0/8 and `::1`
    count and `tcp://127.0.0.1.evil.example:5571` does not.
    """
    if endpoint.startswith(_LOCAL_TRANSPORTS):
        return False
    scheme, _, rest = endpoint.partition("://")
    if scheme != "tcp":
        return True
    if rest.startswith("["):  # tcp://[::1]:5571
        host, _, _ = rest[1:].partition("]")
    else:
        host, _, _ = rest.partition(":")
    if host == "localhost":
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


def _release(ctx, sockets) -> None:
    """Close each of `sockets` with `linger=0`, then terminate `ctx`.

    This is how a `ZmqLink` or a `ZmqConsole` lets go of ZeroMQ, and it is the only
    way. Each object registers it with `weakref.finalize` before opening its first
    socket, and passes the context and its own list of sockets, which the constructor
    appends to as each one opens. It is reached four ways:

    - `close()` calls it directly, and detaches the finalizer only once it returns,
      so a release interrupted partway leaves the net armed (`ZmqLink.close`).
    - `ZmqLink.__init__` calls `close()` when its binds raise partway. Only
      `ZmqLink`'s constructor does: `ZmqConsole.__init__` has no `except`, and a
      half-built console is released by its finalizer when it is freed.
    - The finalizer runs it, at most once, when an object is freed without `close()`
      having run: by reference counting, the usual case, or by the cyclic collector,
      when the object is in a reference cycle.
    - `weakref.finalize`'s exit hook runs a finalizer still alive at interpreter exit.

    It is idempotent. A closed socket is skipped, and `destroy` returns at once on a
    closed context, so running it again after a completed or interrupted release does
    no harm. Nothing here runs per frame.

    **Why it holds the sockets itself (Ruling 18, 2026-09-27).** The net used to be
    `weakref.finalize(self, self._ctx.destroy, 0)`, and when the cyclic collector freed
    an unclosed object, that net deadlocked the collecting thread:

    - pyzmq's `Context.destroy` closes the sockets it finds in `Context._sockets`, a
      `WeakSet`, then calls `term()`. `term()` blocks until every socket in the context
      is closed.
    - The collector clears every weak reference to the objects it is about to free
      before it invokes any weakref callback. So by the time the finalizer ran, the
      sockets were already gone from that set. `destroy` closed nothing, and `term()`
      waited for two sockets that were still open.
    - Each socket's `Socket.__del__` would have closed it, but the collector runs
      `__del__` only after the callbacks return, on the same thread. So `term()` never
      returned.

    Measured: freed by reference counting, the old finalizer's `destroy` found 2 live
    sockets, and the process went on. Freed through a cycle, it found 0, and the
    process hung in `term` <- `destroy` <- `weakref.__call__`. That happened in a bare
    script with no pytest, and in this suite. The `*_released_by_the_collector*` tests
    in `tests/test_link.py` are that reproduction. The cycle is real: `taskd.Session`
    holds its `Rig`, the `Rig`'s `wall_clock` is a method bound to that session, and a
    `wlx run --link` session holds its `ZmqLink`. Every production construction uses
    `with`, so `close()` runs. But the net exists for the case where it did not, and
    in that case it hung the trial process.

    Sources: pyzmq 27.2.0, as installed in this repo's venv, read 2026-09-27.
    `zmq/sugar/context.py` has `Context.destroy`, which iterates `_sockets`, then
    `term()`, and its docstring's thread warning. `zmq/sugar/socket.py` has
    `Socket.__del__`, which calls `close()` if the socket is not closed.
    `zmq/backend/cython/_zmq.py` has `Context._term`, which calls `zmq_ctx_destroy`
    with the GIL released and does nothing on a closed context, and `Socket.close`,
    which does nothing on a closed socket. The collector's order is CPython 3.12.13's
    `Modules/gcmodule.c`: `handle_weakrefs` clears, then calls back, and
    `gc_collect_main` runs `finalize_garbage` after it. Read 2026-09-27.

    **What changed.** The finalizer's arguments are the context and the list of
    sockets. Never the object, and never a bound method of it: either would keep the
    object alive forever. **The strong reference is the mechanism.** The finalizer
    registry references the list, so the sockets stay reachable, the collector leaves
    them out of what it frees, and they stay in the context's `WeakSet` as well. The
    loop below, which closes them from the list, is belt and braces: with it removed,
    `destroy` alone would find and close them, for as long as the list is held
    (checked 2026-09-27, Ruling 19: all of `tests/test_link.py` passed without it).
    `destroy` then terminates the context, and returns at once on a context that is
    already closed, as one is after a test fixture destroyed it first.

    **So every socket must be appended to the list the moment it exists. That is
    required, not tidiness.** A socket missing from the list is held by nothing but
    its object. When the collector frees that object, the socket is freed with it:
    its `WeakSet` entry is cleared first, `destroy` cannot see it, and `term()` waits
    for it forever -- the original deadlock, back for that one socket. `destroy`'s
    own sweep of the `WeakSet` is a backstop for `close()` only, where the object is
    alive and the set is whole. This test pins it:
    `test_an_unclosed_link_in_a_reference_cycle_is_released_by_the_collector`. With
    the REP socket's `append` removed, it fails at its 10 s bound (checked
    2026-09-27, Ruling 19).

    **Threads.** pyzmq's `destroy` docstring says it must not be called while sockets
    are active in other threads, because `Socket.close` is not threadsafe. Each
    caller runs on a thread where that holds:

    - `close()` runs it on the thread that called `close()`, where `destroy` ran
      before.
    - `ZmqLink`'s failed constructor runs it, through `close()`, on the constructing
      thread, before any caller has a handle.
    - Reference counting runs it on the thread that dropped the last reference, and
      the collector on whichever thread collected. Either way the object is
      unreachable by then, so nothing can be using its sockets. Closing them on that
      thread is what each socket's own `__del__` would have done, on that same thread.
    - `weakref.finalize` also runs a still-live finalizer at interpreter exit, on
      the main thread, as it did for the old net.
    """
    for sock in sockets:
        if not sock.closed:
            sock.close(linger=0)
    ctx.destroy(linger=0)


#: How long `ZmqLink.close` keeps its sockets open after the last reply it sent, so a
#: console can still read that reply (XC-429). `wlx run` closes its link right after
#: the boundary that drained a stop, and the console's REQ socket, which sets
#: `IMMEDIATE` (`ZmqCommands`), loses a reply it has not yet read when the connection
#: goes: the page was told *not delivered* for a stop that had stopped the session.
#: That effect is measured; why `IMMEDIATE` does it has not been read in libzmq's
#: source.
#:
#: **Chosen from a measurement of the test environment, not of a rig**:
#: `docs/measurements/dev-machine/2026-10-31-reply-grace.md`, by
#: `tools/measure_reply_grace.py`. The two `wlx serve` end-to-end tests that failed so
#: on CI, each run 50 times over in each of six two-CPU Linux containers at once, on
#: one development host at one-minute load averages from 4.7 to 104: without a grace,
#: 32 of 1,800 runs lost the stop's reply, each after the session had drained the stop
#: and begun to close its link; with this grace, 0 of 1,800.
#: **It narrows the race and does not close it**: a console kept from reading for
#: longer than this still loses the reply. Closing that is the console's side, XC-429.
REPLY_GRACE_S = 0.1

#: How long `ZmqLink.close` lets the frames its PUB socket has not yet sent go on to a
#: console, at most (main's nightly CI, 2026-11-17 to 2026-11-20). **The last frame a
#: session publishes is the one that says how it ended**, its `stop_kind` and
#: `stopped_because`, and `wlx run` closes its link right after it. Closed with
#: `linger=0`, the PUB threw away whatever libzmq's I/O thread had not yet written to the
#: connection: "Pending messages shall be discarded immediately after a call to ...
#: zmq_close()" (zmq_setsockopt(3), `ZMQ_LINGER`, libzmq.readthedocs.io, read
#: 2026-11-20). So a console could be left showing a session still running that had
#: ended on its out-of-cage limit, as two `wlx serve` end-to-end tests did on CI. Only a
#: close with no reply in the last `REPLY_GRACE_S` lost it, since that grace held the PUB
#: open too: a session that ends on a limit, a scheduled clock time or fluid total, never
#: on a stop pressed just before.
#:
#: **A bound, not a wait**: "Positive values specify an upper bound for the linger period
#: in milliseconds ... `zmq_ctx_term()` shall block until either all pending messages have
#: been sent to a peer, or the linger period expires" (the same page), so a close with
#: nothing queued, or with no console subscribed, returns as soon as it would have. It
#: waits the whole bound only for a console connected and not reading, which then misses
#: the frame, as it would have; and a console so far behind that the connection's
#: buffers are full can still lose the tail, since libzmq holds the connection until its
#: queue is taken, not written (`docs/pitfalls.md` P31). A whole second is chosen as a
#: bound, not from a measurement of a rig: in six two-CPU Linux containers on one loaded development host
#: (2026-11-20), the end-to-end tests that lost the frame lost it in 7 of 960 runs at
#: `linger=0` and in none of 1,920 with this bound (counts, not a measurement of this system's
#: timing). Only `close` lingers: the finalizer keeps `linger=0`, since it may run inside
#: the cyclic collector (`_release`).
PUBLISH_LINGER_S = 1.0


class ZmqLink:
    """The `taskd` side of the console link, live on a real socket (S9a §7:
    `taskd ── ZMQ REQ/REP (commands) / ZMQ PUB (telemetry) ──> console`, ADR-0003's
    transport, untouched by the console design).

    Two sockets, not one, because the two directions have opposite delivery
    semantics. `publish` (PUB) is lossy and must never block, so a console that is
    slow, unattached, or stuck reading its last message cannot stall a trial
    boundary. `drain` (REP) is reliable within one poll -- a command that is seen is
    never silently dropped -- but is still non-blocking on this end, because a
    session's trial loop calls it once per boundary and cannot wait on a console
    that has nothing to say.

    Imports `zmq` **lazily, inside `__init__`**, never at module level -- see
    `encode`'s docstring for why this file cannot afford an unconditional
    `import zmq`.

    Binds to `pub_endpoint`/`rep_endpoint`, **loopback only unless told otherwise**
    (see `__init__`) -- `tcp://127.0.0.1:0` asks the OS for an ephemeral port -- and
    `self.pub_endpoint`/`self.rep_endpoint` read back what ZeroMQ actually bound
    (`zmq.LAST_ENDPOINT`), which is what a `ZmqConsole` needs in order to connect.
    """

    def __init__(
        self,
        pub_endpoint: str,
        rep_endpoint: str,
        mark_endpoint: str | None = None,
        gaze_endpoint: str | None = None,
        *,
        allow_remote: bool = False
    ):
        """Bind the sockets. **Loopback unless `allow_remote` says otherwise.**

        **A third, the mark socket, when `mark_endpoint` is given** (P4d-2b b2a): a
        PULL socket `mark_signal` checks once per frame, so an operator's mark is
        stamped in the frame it reaches the rig rather than at the next trial
        boundary (spec §5.0). Without it, this link has no marks, as in b1.

        **A fourth, the gaze socket, when `gaze_endpoint` is given** (demo mode §3.8): a PULL
        socket a demo's `pointer.Source` reads the page's pointer reports from, up to
        `pointer.DRAIN` a frame, through `gaze_into`. **Loopback only, whatever `allow_remote`
        says**: whoever reaches it moves a demo's eye, and nothing but `wlx serve` on this box is
        meant to (`ZmqGaze`). **It keeps only the newest report waiting** (`CONFLATE`; the
        whole-build review's M1, 2026-11-16): each report carries the pointer's place, B, the
        button, the keys held and their running press counts, so the newest stands for every older
        one, and after a pause or between runs a trial's first frame takes where the pointer is
        now, never a replay of where it was. Without it, this link steers no demo, as every link
        before demo mode.

        S9a §7 states the assumption this link runs on, in as many words: `taskd`
        trusts the actor named in a command *"because they are the same machine and
        the console **is** the authenticator."* Nothing enforced it. These two lines
        used to bind whatever string they were handed, so
        `wlx run --link tcp://0.0.0.0:5571,...` was accepted in silence, and after it
        any host on the lab network could move `reward_correct` or issue `Stop` under
        any `--as` name it cared to invent. The spec's premise was a sentence in a
        document and the code was a wildcard bind.

        A non-loopback endpoint is therefore refused here rather than bound, and
        `allow_remote=True` -- `wlx run --link-allow-remote` on the command line -- is
        how somebody says they meant it. It does not make a remote bind safe; it makes
        it deliberate, and it is the whole of what stands between this port and the
        network until real authentication exists.

        **That authentication is P4d-3's, and this is what it is waiting for**
        (CLAUDE.md: a "not yet" must name what it is waiting for). S9a §6 designs it:
        the box as an OAuth2 client of `wl-works`, `Actor` as `Verified(person,
        issuer, token id)` or `Local(box credential)`. The actor types exist since b2b
        (`actor.py`), and `wlx serve` makes a `Member` from a wl.works token it has
        checked (b2b slice 2, built 2026-10-05); on this socket, a `by` is still whatever the local
        sender wrote, so the loopback-only bind remains what makes that acceptable. Grep
        `P4d-3` when that authentication lands.

        `ZmqConsole` is deliberately not restricted the same way: it *connects*, and
        a console reaching a session on another host is a decision the console's own
        operator makes about where to look, not a port this process opens.
        """
        import zmq

        # Demo mode §3.8: the gaze socket is loopback's alone, `allow_remote` or not. Before the
        # context, so a refusal leaves nothing to clean up.
        if gaze_endpoint is not None and _binds_beyond_this_machine(gaze_endpoint):
            raise RemoteBindRefused(
                f"refusing to bind the PULL (gaze) endpoint on {gaze_endpoint!r}: it is reachable "
                f"from other hosts, and whoever reaches it moves a demo's eye, which only `wlx "
                f"serve` on this computer is meant to (demo mode §3.8). The gaze endpoint binds on "
                f"loopback (tcp://127.0.0.1:PORT) whatever --link-allow-remote says"
            )
        if not allow_remote:
            # Before the context, so a refusal leaves nothing to clean up.
            for role, endpoint in (
                ("PUB", pub_endpoint),
                ("REP", rep_endpoint),
                ("PULL (mark)", mark_endpoint),
            ):
                if endpoint is not None and _binds_beyond_this_machine(endpoint):
                    raise RemoteBindRefused(
                        f"refusing to bind the {role} endpoint on {endpoint!r}: it is "
                        f"reachable from other hosts, and a console link has no "
                        f"authentication yet -- `by` is whatever the sender typed, so "
                        f"any host that can reach the REP port can, under an invented "
                        f"name, {_what_a_command_port_exposes()}, and any host "
                        f"that can reach the mark port can put marks on the record "
                        f"(S9a §6 designs the real thing; it is "
                        f"P4d-3's). Bind on loopback (tcp://127.0.0.1:PORT), or pass "
                        f"--link-allow-remote to `wlx run` or to `wlx taskd` "
                        f"(allow_remote=True in code) to say you meant it."
                    )

        self._ctx = zmq.Context()
        #: Every socket this link opens, appended the moment it exists. The finalizer
        #: below holds this list, not `self`, so what it releases stays reachable
        #: however this object is freed. **The append is required**: a socket left
        #: out of it brings back the collector deadlock. See `_release`.
        self._sockets: list = []
        #: When `drain` last replied to a command, on `time.monotonic()`, or `None`
        #: before it has: what `close` holds its grace from (`REPLY_GRACE_S`). Set
        #: before the binds, since a constructor that fails partway calls `close`.
        self._replied_at: float | None = None
        # Registered before the first socket, so a constructor that raises partway
        # is covered too. It runs `_release` at most once, if this link is freed
        # without `close()` having run. `close()` runs `_release` itself and then
        # detaches it, and the `except` below goes through `close()`.
        self._finalizer = weakref.finalize(self, _release, self._ctx, self._sockets)

        # **Everything from here to the end of the binds is inside the `try`, and
        # that is not tidiness.** `bind` fails for ordinary reasons -- a port already
        # in use, an address this host has not configured -- and until this was here,
        # such a failure raised out of the constructor *after* the context and the
        # PUB socket existed and *before* any caller had a handle to close. The
        # context was then abandoned mid-construction, left to whatever freed the
        # object, which before `_release` could deadlock (see its docstring). Found
        # by doing it: `tcp://127.0.0.2:0` is inside the loopback block, so the
        # `allow_remote` guard above lets it through, and a stock macOS loopback has
        # no such address -- the suite hung past 600 s.
        try:
            self._pub = self._ctx.socket(zmq.PUB)
            self._sockets.append(self._pub)
            # LINGER=0 from creation, not only passed at close time: whenever this
            # socket is closed by the finalizer above, it cannot block flushing a
            # queued message. `close()` alone gives it a bounded linger, so the frames
            # published before it still go out (`PUBLISH_LINGER_S`).
            self._pub.setsockopt(zmq.LINGER, 0)
            self._pub.bind(pub_endpoint)
            self.pub_endpoint = self._pub.getsockopt_string(zmq.LAST_ENDPOINT)

            self._rep = self._ctx.socket(zmq.REP)
            self._sockets.append(self._rep)
            self._rep.setsockopt(zmq.LINGER, 0)
            self._rep.bind(rep_endpoint)
            self.rep_endpoint = self._rep.getsockopt_string(zmq.LAST_ENDPOINT)

            #: The mark socket, or `None` for a link given no mark endpoint.
            self._mark = None
            #: What ZeroMQ bound it to, for `wlx serve`; `None` without one.
            self.mark_endpoint: str | None = None
            if mark_endpoint is not None:
                self._mark = self._ctx.socket(zmq.PULL)
                self._sockets.append(self._mark)
                self._mark.setsockopt(zmq.LINGER, 0)
                self._mark.bind(mark_endpoint)
                self.mark_endpoint = self._mark.getsockopt_string(zmq.LAST_ENDPOINT)

            #: The gaze socket, or `None` for a link given no gaze endpoint (demo mode §3.8).
            self._gaze = None
            #: What ZeroMQ bound it to, for `wlx serve` and the idle frame; `None` without one.
            self.gaze_endpoint: str | None = None
            if gaze_endpoint is not None:
                self._gaze = self._ctx.socket(zmq.PULL)
                self._sockets.append(self._gaze)
                self._gaze.setsockopt(zmq.LINGER, 0)
                # Before the bind, so it holds for every connection: **only the newest report
                # waits**. libzmq's `ZMQ_CONFLATE`: "a socket shall keep only one message in its
                # inbound/outbound queue, this message being the last message received/the last
                # message to be sent" (zmq_setsockopt(3), libzmq.readthedocs.io, read 2026-11-16).
                # On this venv's pyzmq 27.1.0 with libzmq 4.3.5 a probe sent 2,000 unread reports
                # and read the 2,000th alone -- though not every time: the newest can wait for the
                # next report's write (`ZmqGaze`'s docstring, since 2026-11-17). The page's note
                # that an unread socket's memory grows: the same probe, 2,000,000 unread, more
                # than eight hours of a page's reports, grew the process 3.1 MB (counts, not a
                # measurement of this system's timing). A frame still reads at most `DRAIN`
                # (`pointer.Source`).
                self._gaze.setsockopt(zmq.CONFLATE, 1)
                self._gaze.bind(gaze_endpoint)
                self.gaze_endpoint = self._gaze.getsockopt_string(zmq.LAST_ENDPOINT)
        except BaseException:
            # `close()`, now, rather than when this half-built object is freed: it
            # closes whichever sockets got that far, and an interrupted release leaves
            # the finalizer armed here too.
            self.close()
            raise

        #: Wire packets `drain()` could not turn into a `Command`, as `Refused`
        #: entries -- see `drain()`'s docstring (fix round 1, CRITICAL 2). The
        #: transport-layer twin of `Session.refusals`, and **part of the `Link`
        #: protocol** rather than an extension only this class carries: `Absent` and
        #: `Simulated` answer with empties of their own, so `Telemetry.of` can read
        #: `link.refused` outright instead of through a `getattr` default that would
        #: hide a rename here.
        #:
        #: **Bounded at `REFUSAL_HISTORY`, newest kept.** This list is the one thing
        #: in this file whose length an untrusted peer decides; it used to grow
        #: forever, one entry per undecodable packet, with `Telemetry.of` re-encoding
        #: all of it at every trial boundary.
        self.refused: list[Refused] = []
        #: How many entries the trim in `drain()` has discarded. Published as part of
        #: `Telemetry.refusals_dropped` so a cap never reads as a quiet session.
        self.refused_dropped: int = 0

        # **Plain `int`s, read once** (P4d-2b b2a), for `mark_signal`, which runs
        # every frame: `zmq.EVENTS` and `zmq.POLLIN` are enum members, and `&`
        # between an `int` and a `zmq.PollEvent` builds a new flag object through
        # the enum machinery on every call (a scratchpad `tracemalloc` probe,
        # 2026-09-27: 656 bytes left held over 100,000 checks in that form, none in
        # this one). Not a measurement of this system's timing.
        self._events = int(zmq.EVENTS)
        self._pollin = int(zmq.POLLIN)
        self._dontwait = int(zmq.DONTWAIT)
        #: Where a mark signal is read into: allocated once, here, so reading one
        #: allocates no bytes object (`Socket.recv_into`).
        self._mark_buffer = bytearray(MARK_BYTES)
        #: Signals `mark_signal` read and could not use -- the wrong size, or zero.
        #: Counted in the frame, where nothing may grow a list, and refused once at
        #: the next `drain()`.
        self.mark_malformed: int = 0
        #: `zmq.Again`, read once, so `gaze_into` catches it without an import in a frame.
        self._again = zmq.Again

    def publish(self, telemetry: Telemetry | Idle | Drawn) -> None:
        """Offer telemetry to whoever is subscribed. **Never blocks** (S9a §9: "ZMQ
        PUB drops rather than blocks, because latest-wins telemetry must never stall
        a frame"): sent with `zmq.DONTWAIT`, and a full send queue -- `zmq.Again` --
        is swallowed rather than raised. The next boundary's frame supersedes this
        one regardless, so losing it costs nothing a working console would notice.
        **Except the last, which nothing supersedes**: it says how the session ended,
        and `close` lets it go on to a console rather than discard it
        (`PUBLISH_LINGER_S`)."""
        import zmq

        try:
            self._pub.send(encode(telemetry), flags=zmq.DONTWAIT)
        except zmq.Again:
            pass

    def publish_gaze(self, packet: bytearray) -> None:
        """**Where the eyes are now** (`GazePacket`; the `Link` protocol), sent from a frame: the
        packet's own bytes, never re-encoded, with `DONTWAIT`, a full send queue dropping it as
        `publish` drops a frame. The flag and `zmq.Again` were read once (`__init__`), so the call
        builds nothing of its own; what pyzmq copies the packet into it gives back inside the call
        (`tests/test_link.py` holds both)."""
        try:
            self._pub.send(packet, self._dontwait)
        except self._again:
            pass

    def drain(self) -> list[Command]:
        """Every well-formed command waiting on the REP socket right now, replied to
        as it is read.

        Polls with a zero timeout -- never blocks the trial loop waiting for a
        console that has nothing to say -- looping only while `poll` reports more
        already waiting, so this returns as soon as the queue is empty rather than
        after a fixed number of checks. REP's state machine requires exactly one
        reply per request; skipping it would wedge the socket for whichever console
        sent it, so every `recv` here is paired with a `send` before the next
        `recv`. The reply means "your command reached the session," not "your
        command was applied" -- `drain` only turns bytes into `Command` objects;
        `Session.set` is where acceptance or refusal is decided, and that outcome
        reaches every console as `Staged`/`Refused` in the next `Telemetry` frame,
        not in this reply.

        **Reply before decode, always -- fix round 1, CRITICAL 2, measured.** The
        reply used to be sent only after a successful `_decode_command`, so an
        undecodable packet's exception propagated out of `drain` and out of
        `taskd.py`'s trial loop, ending the session -- measured with `{"kind":
        "pause"}`. Worse, because the reply was never sent, the REP socket was left
        owing one, so the *next* call's poll/recv against a perfectly valid command
        also failed: one garbage packet took the whole channel down, not just
        itself. Replying unconditionally, before the `try`, means a malformed packet
        can never leave the REP socket in that state.

        **Never raised, never dropped silently either.** Every way a wire packet can
        fail to become a `Command` -- bad msgpack, the wrong shape, an unknown kind
        -- is caught broadly and deliberately (`Exception`, not a narrow list) and
        turned into a `Refused` appended to `self.refused`, because refusing quietly
        is how a console (a newer build against a bumped `SCHEMA`, S9a §9, is a
        realistic source of this, not just corruption) loses a command with no
        record anywhere that anything was even attempted -- the same failure
        `Session.refusals` exists to prevent for a rejected `SetParameter`. `name`
        is a placeholder (`"<transport>"`) and `by` is `None`: a packet that
        failed to decode carries no reliable actor or parameter name to report,
        unlike a `SetParameter` that decoded fine and was rejected by `Session.set`.

        **Bounded, and the bound is the point.** The paragraph above is the argument
        for recording every one of these, and it is also the reason the list cannot
        be allowed to grow: the peer producing them is the one this end does not
        control, and the newer-console-against-a-bumped-`SCHEMA` case named there
        produces one per packet for as long as it keeps trying. `self.refused` is
        trimmed to the most recent `REFUSAL_HISTORY` and the discards are counted in
        `self.refused_dropped`, so the cap is visible on the console rather than
        being a quieter version of the silent drop this whole passage argues against.
        The trim is O(`REFUSAL_HISTORY`) and this runs once per trial boundary, never
        inside a frame.
        """
        import zmq

        commands: list[Command] = []
        if self.mark_malformed:
            # P4d-2b b2a: what `mark_signal` counted in the frame, said here once.
            self._refuse(
                Refused(
                    name="mark",
                    by=None,
                    why=(
                        f"{self.mark_malformed} mark signal(s) were not eight bytes "
                        f"naming a mark, and were ignored"
                    ),
                )
            )
            self.mark_malformed = 0
        while self._rep.poll(timeout=0, flags=zmq.POLLIN):
            came = self._rep.recv(copy=False)
            self._rep.send(b"received")
            # Only when a command came: what `close`'s grace counts from (XC-429).
            self._replied_at = time.monotonic()
            try:
                command = _decode_command(came.bytes)
                if isinstance(command, (TrackerCommand, OpenSession)):
                    # Both may say that a head is fixed, so where they came from is recorded.
                    command = replace(command, where=came_from(command.where, came))
                commands.append(command)
            except CommandRefused as refused:
                # M8: a command that decoded and is malformed, named by what it
                # said of itself -- which setting, and who sent it.
                self._refuse(Refused(name=refused.name, by=refused.by, why=refused.why))
            except Exception as exc:  # noqa: BLE001 -- deliberately broad, see above
                self._refuse(
                    Refused(name="<transport>", by=None, why=f"could not decode command: {exc}")
                )
        return commands

    def _refuse(self, refused: Refused) -> None:
        """One refusal onto `refused`, trimmed to `REFUSAL_HISTORY` -- see `drain`."""
        self.refused.append(refused)
        if len(self.refused) > REFUSAL_HISTORY:
            self.refused_dropped += len(self.refused) - REFUSAL_HISTORY
            del self.refused[:-REFUSAL_HISTORY]

    def mark_signal(self) -> int:
        """The number of one mark signal waiting, or `0` (the `Link` protocol).

        **The per-frame check, and the only one** (P4d-2b spec §5.1): with nothing
        waiting it is one `getsockopt(EVENTS)` -- a C call answering a small integer
        -- and one `&`. `EVENTS` reads the socket's state without blocking;
        `POLLIN` in it means a whole message is waiting. Only then is anything
        received, and into `_mark_buffer`, which this link allocated once.

        Source, read 2026-09-27, pyzmq 27.2.0 as installed in this repository's
        venv: `zmq/sugar/socket.py:376` makes `getsockopt` `SocketBase.get`;
        `zmq/backend/cython/_zmq.py:853` is `Socket.get`, which for an `int` option
        calls `zmq_getsockopt` into a C `int` and returns it; `_zmq.py:1264` is
        `Socket.recv_into`, "storing the data into a buffer rather than allocating
        a new Frame", `.. versionadded:: 26.4`, returning "the size of the received
        frame" even when that is larger than the buffer, which is how an oversize
        signal is told from a mark. The console extra's floor is `pyzmq>=26.4` for
        it (`pyproject.toml`).

        **One signal per frame**: a second waiting is read on the next frame, and
        its stamp names that frame. Bounded work, whatever arrives."""
        mark = self._mark
        if mark is None or not mark.getsockopt(self._events) & self._pollin:
            return 0
        return self._take_mark()

    def _take_mark(self) -> int:
        """Read one waiting signal into `_mark_buffer`: its number, or `0` -- counted
        in `mark_malformed` -- when it is not eight bytes naming a mark. Called only
        with a signal waiting, from a frame or from `idle`."""
        size = self._mark.recv_into(self._mark_buffer, flags=self._dontwait)
        if size != MARK_BYTES:
            self.mark_malformed += 1
            return 0
        number = int.from_bytes(self._mark_buffer, "big")
        if number == 0:
            self.mark_malformed += 1
        return number

    def gaze_into(self, buffer: bytearray) -> int:
        """**One pointer report read into `buffer`**, its size (which `recv_into` gives whole
        even when the buffer is shorter, so an oversize report is told from a good one), or `-1`
        with none waiting (the `Link` protocol; demo mode §3.8).

        **On a demo's frame, up to `pointer.DRAIN` times**: with nothing waiting it is
        `mark_signal`'s check, one `getsockopt(EVENTS)` and one `&`; with a report waiting, one
        `recv_into`, which writes into the caller's buffer, allocated once by `pointer.Source`,
        and builds no bytes object (pyzmq 27.1.0, as installed in this repository's venv:
        `Socket.recv_into`, "storing the data into a buffer rather than allocating a new Frame").
        A scratchpad `tracemalloc` probe, 2026-11-14, saw that call hold nothing once it returned,
        and 312 bytes taken and given back inside it, whatever the count of reads: pyzmq's own,
        not a measurement of this system's timing. `-1` too for a link with no gaze socket."""
        gaze = self._gaze
        if gaze is None or not gaze.getsockopt(self._events) & self._pollin:
            return -1
        try:
            return gaze.recv_into(buffer, flags=self._dontwait)
        except self._again:
            # Gone between the check and the read: none waiting after all.
            return -1

    def idle(self, timeout: float) -> int:
        """Wait up to `timeout` seconds for a mark signal or a command, whichever
        comes first (the `Link` protocol). A `zmq.Poller` over the REP socket and,
        when there is one, the mark socket: built per call, which is allowed here --
        this runs while paused, never inside a frame.

        `timeout` is refused, with a sentence, unless ZeroMQ can take it (`_wait_ms`,
        XC-432): a negative would poll forever, and NaN or infinity would raise from
        `int()`. 0 is legal and returns at once, and a timeout over 0 and under 1 ms waits
        1 ms (it used to return at once, truncated to 0). The check is a comparison or two,
        once per housekeeping wait."""
        import zmq

        wait_ms = _wait_ms(timeout, "timeout")
        poller = zmq.Poller()
        poller.register(self._rep, zmq.POLLIN)
        if self._mark is not None:
            poller.register(self._mark, zmq.POLLIN)
        ready = dict(poller.poll(wait_ms))
        if self._mark is not None and ready.get(self._mark):
            return self._take_mark()
        return 0

    def close(self) -> None:
        """Release both sockets and this link's own `Context`: promptly, unless
        `drain` replied to a command less than `REPLY_GRACE_S` ago.

        **Then it first holds them open for the rest of that grace** (XC-429), so a
        console can still read the reply: `wlx run` closes its link right after the
        boundary that drained a stop, and a console's REQ socket loses a reply it has
        not yet read when the connection goes (`REPLY_GRACE_S` has the measurement).
        At most `REPLY_GRACE_S`, whatever the clock does, and once: a second `close`
        does not wait again. Only on this path: the finalizer never waits, since it may
        run inside the cyclic collector, and a constructor that fails has replied to
        nothing. An interruption during the wait still releases, in the `finally`, and
        leaves the finalizer armed, as below.

        **Then it closes the PUB socket with a linger of `PUBLISH_LINGER_S`**, so the
        frames it has published and not yet sent, the last of which says how the session
        ended, still reach a console (main's nightly CI, 2026-11-20); the context's
        termination waits for them, at most that long. Only on this path, as the grace.

        Runs `_release`: each socket still open is closed with `linger=0`, then
        `Context.destroy(linger=0)` terminates the context. Then it detaches this
        link's finalizer, so the finalizer never runs `_release` again. A second call
        runs `_release` again, and that does nothing: it skips closed sockets, and
        `destroy` returns at once on a closed context.

        **`destroy`, not a bare `.term()`** -- fix round 1, measured: `ctx.term()`
        blocks on ANY socket under that context that is not yet closed (a bare probe
        script, this session's scratchpad: an unclosed socket makes `term()` hang
        indefinitely), while `destroy(linger=0)`, called the same way from ordinary
        application code, force-closes every socket the context still lists and
        returns immediately (measured: 0.0001 s against the identical unclosed
        socket). So on this path, where the link is alive and the context's
        `WeakSet` is whole, `destroy` also closes a socket a future edit opened and
        forgot to append to `self._sockets`. **That is a backstop for `close()` only,
        and the append is still required.** When the collector frees a link whose
        `close()` never ran, a socket missing from the list brings the original
        deadlock back (`_release` has why), and
        `test_an_unclosed_link_in_a_reference_cycle_is_released_by_the_collector`
        fails at its 10 s bound.

        **`_release` first, `detach()` after (Ruling 19, 2026-09-27).**
        This used to be `self._finalizer()`, and `weakref.finalize.__call__` removes
        its registry entry *before* it calls `_release`. A release interrupted
        partway -- a Ctrl-C between the two `sock.close` calls, during `wlx run`'s
        `with` exit -- therefore disarmed the net: a second `close()` did nothing, and
        the context was never terminated. A later cyclic collection of that link then
        hung (reproduced 2026-09-27, in a bare script): pyzmq's own
        `Context.__del__` calls `destroy`, which finds the `WeakSet` already cleared,
        and `term()` waits for the socket the release never reached. Now the
        finalizer stays armed until `_release` has returned, so a second `close()`,
        or the finalizer when the link is freed, finishes the release. This test
        pins it:
        `test_a_close_interrupted_partway_leaves_the_net_armed_and_a_second_close_finishes`.

        **The open item this docstring carried until 2026-09-27 is closed (Ruling
        18).** It recorded that neutering `close()` hung the suite past 300 s inside
        the `weakref.finalize(self, self._ctx.destroy, 0)` callback `__init__` used
        to register, and it concluded that only *pytest's* cyclic collector did
        that, because an explicit `gc.collect()` in a bare script returned. Both
        halves were wrong. Any cyclic collection of an unclosed link hung that way,
        in a bare script too, and the bare scripts that returned had freed their
        objects by reference counting instead. The cause was the old finalizer:
        `destroy` looked for the sockets in a `WeakSet` the collector had already
        emptied, closed nothing, and `term()` waited on them forever. `_release`'s
        docstring has the mechanism, the pyzmq and CPython source it was read from,
        and the fix. The finalizer now holds the sockets itself.

        Not part of the `Link` protocol. **Resolved 2026-09-19 (Task 6):** this
        paragraph used to name `wlx run --link` as the "not yet" nothing called
        `close()` in production was waiting for (CLAUDE.md: a "not yet" must name
        what it is waiting for, so the next reader can grep it rather than believe
        it). `wlx run --link` (`cli.py`'s `run` command) now constructs the
        `ZmqLink` this method belongs to, wrapped in `with` rather than a bare
        `try`/`finally` so `close()` cannot be forgotten -- it runs via `__exit__`
        on every exit from that command, a normal return or an exception out of
        `session.run()` alike.

        **Task 6's own fix round 1 met the same hang one file over.**
        `tests/test_cli.py`'s first end-to-end `--link` test built its own
        `ZmqLink`/`ZmqConsole` instances without `test_link.py`'s `zmq_cleanup`
        fixture, module-local at the time, and `tools/mutate.py --returns None
        wl_xcon/link.py close` hung past 300 s again. That was fixed by
        moving `zmq_cleanup` to `conftest.py`, and, for the one `ZmqLink` the test
        has no handle to register -- the one `main()` builds and closes on a
        background thread -- by an explicit `gc.collect()` after that thread
        joined. The explicit collection was safe only while reference counting
        freed that link. Once `Rig.wall_clock` put it in a `Session` cycle (P4d-2b
        b1), the explicit collection became where the deadlock happened.
        `b85d0d7` replaced it with `tests/_zmq_release.py`, and `_release` removed
        the deadlock itself.
        """
        try:
            if self._replied_at is not None:
                left = self._replied_at + REPLY_GRACE_S - time.monotonic()
                # Cleared first, so a second `close` after an interrupted one waits
                # for nothing.
                self._replied_at = None
                if left > 0:
                    # Clamped: on a clock stepped back, `left` could be anything.
                    time.sleep(min(left, REPLY_GRACE_S))
        finally:
            try:
                # **The frames already published go on first** (`PUBLISH_LINGER_S`): the
                # last says how the session ended. Closed here with a linger, so the
                # `destroy` in `_release` skips it and its `term` waits, at most that
                # long, for the connection to take them (pitfall P31 has what that does
                # not cover). `getattr`: a constructor that failed before its PUB
                # existed closes through here too.
                pub = getattr(self, "_pub", None)
                if pub is not None and not pub.closed:
                    pub.close(linger=round(PUBLISH_LINGER_S * 1000))
            finally:
                _release(self._ctx, self._sockets)
        self._finalizer.detach()

    def __enter__(self) -> "ZmqLink":
        return self

    def __exit__(self, *exc_info: object) -> None:
        """So a `try`/`finally` around `close()` cannot be forgotten -- every test in
        this file that opens a `ZmqLink` can use `with` instead."""
        self.close()


#: The longest wait, in milliseconds, a socket's `RCVTIMEO` or a poll in this file is
#: given, about 24.8 days. `RCVTIMEO` is a C `int` (pyzmq 27.1.0 with libzmq 4.3.5
#: takes 2**31 - 1 and raises `OverflowError` one past it, checked 2026-10-31), and
#: `zmq_poll`'s timeout a C `long` (libzmq 4.3.5's `zmq.h`), which is 32 bits on
#: 64-bit Windows, so one bound serves both.
WAIT_MS_MAX = 2**31 - 1


def _wait_ms(seconds: object, name: str, least_ms: int = 0) -> int:
    """`seconds`, a wait one of this file's `Zmq*` constructors takes, or `ZmqLink.idle`
    (XC-432, before its poller is built), as the whole
    milliseconds ZeroMQ is given, or a `ValueError` naming `name` (XC-046).

    A number that is not a `bool`, from `least_ms` to `WAIT_MS_MAX` once in
    milliseconds, compared before `int()`: a NaN, an infinity, and a float that
    overflows on the way to milliseconds (`sys.float_info.max`) are refused like any
    other value out of range.

    **Under 1 ms, the two kinds differ.** A reply or a connect wait (`least_ms=1`) under
    1 ms is refused, 0 included: a reply wait of 0 reported every command *not
    delivered* while the rig applied it, and a connect wait of 0 says no rig is
    listening on a sender's first try when one is. The 1 ms floor refuses only the
    value that can never wait: a reply wait shorter than the rig's answer still reads
    *not delivered*, which is why `REPLY_TIMEOUT_S` outlasts a trial. A console's
    receive wait (`least_ms=0`) of exactly 0 is ZeroMQ's do-not-wait, an `RCVTIMEO` of
    0 (`wlx serve`'s tests build their recorders so), and one over 0 and under 1 ms
    waits 1 ms, never truncated to that 0.

    **A negative is refused because ZeroMQ would not refuse it**: an `RCVTIMEO` of -1
    is wait forever, `-0.001` s truncates to it, and pyzmq's `poll` reads every
    negative as forever. Checked at the top of each constructor, before a context is
    made, and in `ZmqLink.idle`, before its poller is."""
    ms = None
    if not isinstance(seconds, bool) and isinstance(seconds, (int, float)):
        ms = seconds * 1000
    if ms is None or not least_ms <= ms < WAIT_MS_MAX + 1:
        lowest = "0 (do not wait)" if least_ms == 0 else f"{least_ms / 1000:g}"
        raise ValueError(
            f"{name} must be a number of seconds from {lowest} to {WAIT_MS_MAX / 1000}, "
            f"the longest ZeroMQ's millisecond waits hold; got {seconds!r}"
        )
    if 0 < ms < 1:
        return 1
    return int(ms)


class ZmqConsole:
    """The console side of the same link (S9a §7). Connects to a running
    `ZmqLink`'s two endpoints: SUB for telemetry, REQ for commands.

    Subscribes to everything (`b""`) -- S9a §9 leaves splitting telemetry across
    topics to a later slice ("a separate droppable topic" for a display-rate stream,
    "if V11 permits one"); today there is exactly one topic, so no filtering is
    needed here.

    **The settle delay after connecting reduces one real but non-critical gap; it is
    never a correctness requirement.** ZeroMQ's PUB socket does not queue a message
    for a subscriber whose subscription has not yet propagated to it -- the
    well-documented "slow joiner" behaviour -- so a console that connects and is
    published to immediately can miss that first frame. Telemetry is lossy by design
    (S9a §9) and the next published frame always arrives regardless, so a console
    that keeps reading is never actually stuck -- this delay only spares a human
    opening a console the sight of a gap before the very first frame. `settle_s`
    (default 0.05, i.e. 50 ms) is a parameter rather than a hard-coded sleep so a
    test can set it to `0` and prove the system is still correct without it --
    `test_the_system_still_works_with_no_settle_delay` in `test_link.py` does exactly
    that, using retries rather than a second sleep to observe the (still real, just
    unmitigated) gap resolve itself. 50 ms was measured on this machine to be well
    clear of the problem at the default (0 misses in 1000 back-to-back trials, this
    session's scratchpad probe, not committed as a repo measurement because it is a
    ZeroMQ implementation detail rather than a claim about this system's own latency,
    jitter or throughput).
    """

    def __init__(
        self,
        pub_endpoint: str,
        req_endpoint: str | None,
        settle_s: float = 0.05,
        receive_timeout_s: float = 5.0,
    ):
        """Connect SUB to `pub_endpoint` and REQ to `req_endpoint`.

        **`req_endpoint` may be `None`** (P4d-2b b2a): a console that only reads --
        `wlx serve`'s telemetry thread, whose commands go through `ZmqCommands` on a
        thread of their own, so that each socket has one owning thread (spec §2) --
        opens no REQ socket, and `send` refuses.

        `receive_timeout_s` is refused, before anything opens, unless ZeroMQ can take
        it (`_wait_ms`, XC-046)."""
        import zmq

        receive_ms = _wait_ms(receive_timeout_s, "receive_timeout_s")
        self._ctx = zmq.Context()
        # Registered before the first socket, as in `ZmqLink.__init__`, and for a
        # reason that matters more here: nothing below is in a `try`, so a `connect`
        # that raises (`tcp://a b:5571`) leaves a half-built console no caller ever
        # holds. This finalizer is then what releases the socket that got made.
        self._sockets: list = []
        self._finalizer = weakref.finalize(self, _release, self._ctx, self._sockets)

        self._sub = self._ctx.socket(zmq.SUB)
        self._sockets.append(self._sub)
        self._sub.setsockopt(zmq.LINGER, 0)  # see ZmqLink.__init__ -- same reasoning
        self._sub.setsockopt(zmq.SUBSCRIBE, b"")
        # `receive_timeout_s` is 5 s by default, the ceiling `wlx console` has always
        # had. `wlx serve`'s telemetry thread passes a short one so it can look between
        # receives at whether to stop, and `Server.close` returns promptly (P4d-2b b1).
        # A responsiveness choice either way, not a measurement.
        self._sub.setsockopt(zmq.RCVTIMEO, receive_ms)
        self._sub.connect(pub_endpoint)

        self._req = None
        if req_endpoint is not None:
            self._req = self._ctx.socket(zmq.REQ)
            self._sockets.append(self._req)
            self._req.setsockopt(zmq.LINGER, 0)
            # Same ceiling as the SUB socket above, same reasoning -- see send()'s
            # docstring for why a bounded read happens there at all.
            self._req.setsockopt(zmq.RCVTIMEO, 5000)
            self._req.connect(req_endpoint)
        #: Whether the last send() has a reply on this socket still unread. REQ's
        #: state machine forbids a second send() before the first send's reply is
        #: read -- see send()'s docstring.
        self._awaiting_reply = False

        time.sleep(settle_s)  # see the class docstring -- the PUB/SUB settle delay

    def send(self, command: Command) -> None:
        """Offer a command to the session.

        **Fix round 1, CRITICAL 1, measured:** a REQ socket's state machine forbids
        a second `send()` before the first send's reply is read -- `SetParameter`
        then `Stop`, the ordinary sequence S9a §8 is built on, raised
        `zmq.error.ZMQError: Operation cannot be accomplished in current state` on
        the second call, because the reply `drain()` always sends was left
        permanently unread. Fixed by reading it here, **lazily, one send behind**:
        this call first consumes the *previous* send's reply, if one is still
        outstanding, and only then sends the new command. The first-ever `send()`
        (nothing outstanding) is unaffected and still returns as soon as the message
        is queued -- REQ's send half returns before a peer has necessarily processed
        anything, so this cannot block on a session that has not called `drain` yet.
        Reading eagerly, inside the *same* call that sends -- awaiting this command's
        own reply before returning -- was rejected: nothing calls `drain()`
        concurrently with `send()` in this codebase (no threads), so that would
        deadlock any single caller that sends and then itself drives `drain()`,
        which is exactly how every test here and how `wlx console` (Task 6) is
        expected to work.

        Bounded by the REQ socket's `RCVTIMEO` (set in `__init__`, same ceiling as
        `receive`'s SUB socket): if the previous reply never arrives, this raises
        `TimeoutError` rather than wedging silently -- consistent with `receive()`,
        and for the same reason nothing outside this file should see a `zmq.Again`.
        """
        import zmq

        if self._req is None:
            raise RuntimeError(
                "this console was built to read only, with no command endpoint, so it "
                "cannot send"
            )
        if self._awaiting_reply:
            try:
                self._req.recv()
            except zmq.Again as exc:
                raise TimeoutError(
                    "no reply to the previous command within the console's receive "
                    "timeout; refusing to send another command until this socket "
                    "is healthy again"
                ) from exc
            self._awaiting_reply = False
        self._req.send(_encode_command(command))
        self._awaiting_reply = True

    def receive(self) -> Telemetry | Idle | Drawn:
        """Block for the next telemetry frame, up to the receive timeout set in
        `__init__`. Raises `TimeoutError` rather than leaking `zmq.Again` -- nothing
        outside this file has a reason to know this link happens to be ZeroMQ. A demo's
        screen, a `Drawn`, is returned as any frame is: the caller decides what it shows
        (`wlx console` skips it, demo mode §3.9)."""
        import zmq

        try:
            raw = self._sub.recv()
        except zmq.Again as exc:
            raise TimeoutError("no telemetry received within the console's receive timeout") from exc
        return decode(raw)

    def close(self) -> None:
        """See `ZmqLink.close`: the same release, with no grace, since this end sends no
        replies."""
        _release(self._ctx, self._sockets)
        self._finalizer.detach()

    def __enter__(self) -> "ZmqConsole":
        return self

    def __exit__(self, *exc_info: object) -> None:
        """See `ZmqLink.__exit__` -- same reasoning, same shape."""
        self.close()


class NotDelivered(Exception):
    """A command or a mark signal that did not reach the rig (P4d-2b spec §5.3: the
    page is told the truth about delivery). The message is a sentence a console
    shows as it is."""


#: How long a console's sender waits for its connection to the rig before it says a
#: command or a mark was not delivered. ZeroMQ connects in the background, so a
#: sender built a moment ago, or rebuilt after a timeout, may not be connected yet.
#: Housekeeping, not a measurement of this system.
CONNECT_TIMEOUT_S = 1.0


class ZmqMarks:
    """The console side of the mark signal (P4d-2b b2a): a PUSH socket connected to
    the session's mark endpoint, which `wlx serve`'s mark thread owns.

    **Ahead of every command** (spec §5.3): the signal goes on its own socket, so a
    mark never waits behind a command whose acknowledgment has not come back.

    **`IMMEDIATE`**, so a signal is queued only to a completed connection: with no
    rig listening, `signal` says so instead of queuing a mark for a session that is
    not there (checked in a scratchpad probe 2026-09-27, and pinned by
    `test_a_mark_with_no_rig_to_reach_is_not_delivered_and_says_so`). A PUSH socket
    has no reply, so *delivered* here means handed to a connected rig's socket, and
    the stamp -- in the session record and on the feed -- is what says it landed.

    Released the way `ZmqLink` and `ZmqConsole` are: `_release`, from `close()` or
    from its finalizer, with its one socket in the list the finalizer holds.
    """

    def __init__(self, mark_endpoint: str, connect_timeout_s: float = CONNECT_TIMEOUT_S):
        """Connect to `mark_endpoint`. `connect_timeout_s` is refused, before anything
        opens, unless it is 1 ms or more and ZeroMQ can take it (`_wait_ms`, XC-046)."""
        import zmq

        connect_ms = _wait_ms(connect_timeout_s, "connect_timeout_s", least_ms=1)
        self._ctx = zmq.Context()
        self._sockets: list = []
        self._finalizer = weakref.finalize(self, _release, self._ctx, self._sockets)
        self._push = self._ctx.socket(zmq.PUSH)
        self._sockets.append(self._push)
        self._push.setsockopt(zmq.LINGER, 0)
        self._push.setsockopt(zmq.IMMEDIATE, 1)
        self._push.connect(mark_endpoint)
        #: Where this sends, named in the sentence a failed signal raises.
        self.endpoint = mark_endpoint
        self._connect_ms = connect_ms

    def signal(self, mark: int) -> None:
        """Send `mark`, eight bytes big-endian. Raises `NotDelivered` when no rig is
        connected within the connect timeout, and `ValueError` for a number that is
        not a mark, before anything is sent."""
        import zmq

        if isinstance(mark, bool) or not isinstance(mark, int) or not 1 <= mark <= MARK_LIMIT:
            raise ValueError(f"a mark number is 1 to {MARK_LIMIT}, and {mark!r} is not one")
        if not self._push.poll(self._connect_ms, zmq.POLLOUT):
            raise NotDelivered(f"no rig is listening for marks on {self.endpoint}")
        try:
            self._push.send(mark.to_bytes(MARK_BYTES, "big"), flags=zmq.DONTWAIT)
        except zmq.Again as exc:
            raise NotDelivered(
                f"no rig is listening for marks on {self.endpoint}"
            ) from exc

    def close(self) -> None:
        """See `ZmqLink.close`: the same release, with no grace, since this end sends no
        replies."""
        _release(self._ctx, self._sockets)
        self._finalizer.detach()

    def __enter__(self) -> "ZmqMarks":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


class ZmqGaze:
    """**The console side of the gaze channel** (demo mode §3.8, §4.5): a PUSH socket connected
    to a demo's gaze endpoint, which `wlx serve`'s gaze thread owns, sending each pointer report
    the page posts, packed as `pointer.MESSAGE`.

    **Never blocking**: `send` hands a report over with ZeroMQ's non-blocking send and answers
    whether it went, so a rig that is not reading -- gone, or between runs -- costs a page one
    `False`, never a wait. **`IMMEDIATE`**, as `ZmqMarks`, so a report is queued only to a
    completed connection. **It keeps only the newest report waiting** (`CONFLATE`), as the rig's
    socket does (`ZmqLink`; the whole-build review's M1, 2026-11-16): a rig not reading -- between
    runs, paused -- holds the pointer as it is now, never the oldest of a queue, and a send to a
    connected rig is never refused for a full one. Before it a probe, 2026-11-14, saw 192 reports
    queued and then every send refused, the page told *not delivered* until the next run, which
    replayed the oldest; with both ends conflating, 2,000 unread reports sent, none refused, and the
    2,000th the one read (pyzmq 27.1.0, libzmq 4.3.5, loopback; counts, not a measurement of this
    system's timing).

    **The newest can wait for the next** (the demo build's CI fix, 2026-11-17): libzmq keeps a
    conflating socket's one message in a double buffer whose writer gives up the swap that meets a
    read ("it just gives up, which is ok since writes are many and redundant": `src/dbuffer.hpp`,
    libzmq v4.3.5, read 2026-11-17), so a report written as the other end looks for one waits, at
    either end, until the next report is written; on CI, under load, the last of 2,001 never
    arrived. A page reports at least every `demoscreen.GAZE_EVERY_MS` while it steers, so the rig
    is then one report behind until the next, well inside `pointer.LIVE_S`; and the last report
    before a page stops (Escape, a tab closed or hidden) can be the one that waits, with any press
    counted only in it, the rig keeping the report before it and going stale from there. A test
    that waits for the last report of a burst sends the next, as a page would
    (`tests/test_link.py`'s `_caught_up`).

    Released the way `ZmqLink` and `ZmqMarks` are: `_release`, from `close()` or from its
    finalizer, with its one socket in the list the finalizer holds.
    """

    def __init__(self, gaze_endpoint: str) -> None:
        """Connect to `gaze_endpoint`. Nothing waits: ZeroMQ connects in the background."""
        import zmq

        self._ctx = zmq.Context()
        self._sockets: list = []
        self._finalizer = weakref.finalize(self, _release, self._ctx, self._sockets)
        self._push = self._ctx.socket(zmq.PUSH)
        self._sockets.append(self._push)
        self._push.setsockopt(zmq.LINGER, 0)
        self._push.setsockopt(zmq.IMMEDIATE, 1)
        self._push.setsockopt(zmq.CONFLATE, 1)
        self._push.connect(gaze_endpoint)
        #: Where this sends.
        self.endpoint = gaze_endpoint

    def send(self, message: bytes) -> bool:
        """Hand `message`, one packed report, to the rig's socket without waiting: `True` if it
        went, `False` if no rig is connected. A connected rig's socket never refuses one: both ends
        keep only the newest waiting (`CONFLATE`)."""
        import zmq

        try:
            self._push.send(message, flags=zmq.DONTWAIT)
        except zmq.Again:
            return False
        return True

    def close(self) -> None:
        """See `ZmqLink.close`: the same release, with no grace, since this end sends no
        replies."""
        _release(self._ctx, self._sockets)
        self._finalizer.detach()

    def __enter__(self) -> "ZmqGaze":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


#: How long `wlx serve` waits for the rig to acknowledge a command before it tells
#: the page the command was not delivered. `taskd` reads commands only at a trial
#: boundary (P4d-2b spec §5.1) -- and once per housekeeping interval while paused --
#: so this has to outlast a trial, and a reply can take that long on a working rig.
#: A responsiveness choice, not a measurement of this system.
REPLY_TIMEOUT_S = 15.0


class Unacknowledged(NotDelivered):
    """A command handed to a connected rig that did not acknowledge it within the reply
    timeout (P4d-2b b2a, amended 2026-09-28). Unlike a `NotDelivered` raised before the
    send, it **may still be applied** at the rig's next boundary. A `NotDelivered`, so
    every caller that catches that still does; `wlx serve` tells the two apart for a
    manual reward (`serve._rewarded`), which it answers *unknown*, because a reward
    that may have been given must not invite a second press."""


class ZmqCommands:
    """The console side of the command path, for a sender that must know whether each
    command arrived (P4d-2b b2a): `wlx serve`'s command thread owns one.

    `ZmqConsole.send` reads the previous reply lazily, one send behind, because `wlx
    console` sends and then watches on one thread. This reads each reply before
    `deliver` returns: the page is told *sent* only when `taskd` has acknowledged
    receipt, and *not delivered* when it has not (spec §5.3).

    **Two ways not to be delivered, told apart.** With `IMMEDIATE` set, the REQ socket
    queues only to a completed connection, so with no rig connected `deliver` says so
    once the connect timeout passes rather than waiting for a reply that cannot come
    (a scratchpad probe, 2026-09-27; pinned by
    `test_with_no_rig_connected_a_command_is_not_delivered`). With a rig connected and
    no reply within the reply timeout, the command **was handed over and was not
    acknowledged**: it may still be drained and applied at the rig's next boundary,
    which is why that sentence says so rather than calling it lost, and why it is
    raised as `Unacknowledged`, which a caller can tell from a command never sent.

    **`IMMEDIATE` has a cost** (XC-429): a reply this socket has not yet read when the
    rig's connection goes is lost, so a command the rig drained at a session's last
    boundary can be answered `Unacknowledged` though it was applied. `ZmqLink.close`'s
    grace (`REPLY_GRACE_S`) narrows that; closing it here, without losing the connect
    check above, is XC-429.

    **Nothing here sends a command twice**, and nothing may (PI, 2026-09-28): a manual
    reward is a command, and a re-send after a timeout would double a reward the rig
    had already given. A test in `tests/test_serve.py` puts a socket that answers
    nothing where the rig is, and counts what reaches the wire.

    **After a timeout the socket is reset** (spec §5.3): a REQ socket may not send
    again before it reads a reply, so the old one is closed and a new one opened and
    connected in its place, and removed from and added to the list the finalizer
    holds, so that list never grows.
    """

    def __init__(
        self,
        req_endpoint: str,
        reply_timeout_s: float = REPLY_TIMEOUT_S,
        connect_timeout_s: float = CONNECT_TIMEOUT_S,
    ):
        """Connect to `req_endpoint`. Each timeout is refused, before anything opens,
        unless it is 1 ms or more and ZeroMQ can take it (`_wait_ms`, XC-046)."""
        import zmq

        reply_ms = _wait_ms(reply_timeout_s, "reply_timeout_s", least_ms=1)
        connect_ms = _wait_ms(connect_timeout_s, "connect_timeout_s", least_ms=1)
        self._ctx = zmq.Context()
        self._sockets: list = []
        self._finalizer = weakref.finalize(self, _release, self._ctx, self._sockets)
        #: Where this sends, named in every sentence `deliver` raises.
        self.endpoint = req_endpoint
        self._reply_s = reply_timeout_s
        self._reply_ms = reply_ms
        self._connect_ms = connect_ms
        self._req = self._open()

    def _open(self):
        """A REQ socket, appended to the release list the moment it exists."""
        import zmq

        req = self._ctx.socket(zmq.REQ)
        self._sockets.append(req)
        req.setsockopt(zmq.LINGER, 0)
        req.setsockopt(zmq.IMMEDIATE, 1)
        req.setsockopt(zmq.RCVTIMEO, self._reply_ms)
        req.connect(self.endpoint)
        return req

    def deliver(self, command: Command) -> None:
        """Send `command` and wait for the rig's acknowledgment. Returns once it
        arrives; raises `NotDelivered` otherwise, with the sentence the page shows."""
        import zmq

        payload = _encode_command(command)
        if not self._req.poll(self._connect_ms, zmq.POLLOUT):
            raise NotDelivered(f"not delivered: no rig is connected on {self.endpoint}")
        try:
            self._req.send(payload, flags=zmq.DONTWAIT)
        except zmq.Again as exc:
            raise NotDelivered(
                f"not delivered: no rig is connected on {self.endpoint}"
            ) from exc
        try:
            self._req.recv()
        except zmq.Again as exc:
            self._reset()
            raise Unacknowledged(
                f"not delivered: the rig did not acknowledge it within "
                f"{self._reply_s:g} s. It may still be applied at the rig's next trial "
                f"boundary; the changes feed will show it if it is"
            ) from exc

    def _reset(self) -> None:
        """Close the REQ socket that is owed a reply and open a fresh one."""
        old = self._req
        old.close(linger=0)
        self._sockets.remove(old)
        self._req = self._open()

    def close(self) -> None:
        """See `ZmqLink.close`: the same release, with no grace, since this end sends no
        replies."""
        _release(self._ctx, self._sockets)
        self._finalizer.detach()

    def __enter__(self) -> "ZmqCommands":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
