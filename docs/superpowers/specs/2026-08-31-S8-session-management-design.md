# S8 — Session and experiment management

- **Status:** proposed, for PI review
- **Corrected 2026-09-06 by the PI, and the correction is welfare-critical:** §4 and §5
  are written as though fluid had a ceiling. **It does not. Fluid has a floor** — the
  daily figure is a *minimum* the animal must reach, topped up by hand after the
  session if the work did not earn it [@nc3rs2012refining; @gray2016physiological]. There
  is no upper limit on earned reward and a delivery is never refused on volume
  [@nrc2003guidelines, p. 56]. Every "budget", "ceiling" and "refuses
  delivery" below that concerns *fluid* reads the wrong way round; the code
  (`bounds.Floor`, `Welfare.shortfall`) is correct and this text is not yet rewritten.
  Chair time is recorded and bounds nothing, and there is no trial maximum (PI, 2026-09-19;
  `max_trials` removed, §8 item 7): the one duration limit is out of the cage to back in it,
  the institution's eight hours, per excursion (§4, §5.2 item 4). *(Corrected 2026-10-08: this
  said "Chair time and trial count are genuine ceilings and are unaffected.")*
- **Date:** 2026-08-31
- **Parent:** `2026-08-31-controller-architecture-design.md` §5.5, §7
- **Welfare-critical.** Most of this file requires human review before merge (CLAUDE.md).

---

## 1. Structure

A **session** is one subject's run (S3 §2 — not the sync box's day). It contains:

- **Blocks** — one run of one task, mirroring `wl-preproc`'s `core.Block`. Each declares its
  condition set, parameter overrides, a length rule, and a transition.
- **Interludes** — sub-tasks the session enters and leaves without ending. Calibration is the
  motivating case; an interlude creates no block.

**Blocks are planned in wl.works before the session** (S3 §7). `wl-preproc` authors block rows
from the planner and quarantines on absence, so an unplanned block degrades the session's timing
tier. Changing condition weights or geometry within a task creates no block and is free;
**changing task type mid-session does**, and is therefore a planning operation, not a live edit.

> **Amended 2026-10-22 (engine build C2b):** superseded. The PI retired the day's plan on 2026-10-01
> (through wl-works), and a block is one stretch of trials under one block type inside one run
> (session-levels spec §2). A task declares its plans in its task object and the operator chooses
> one at run start (engine spec §13.1, as built by engine build C2b); wl-preproc measures blocks
> from `BLOCK_START` and `BLOCK_END` and quarantines nothing. The length rules below gained a
> number of trials and a time limit (§13.5). The text above is left as approved.

Length rules: fixed N, or criterion-based [@asaad2008flexible]
(*"80% correct over the last 20 completed trials"*). Criterion transitions consume the same running statistics the console plots
use, computed once.

---

## 2. The trial scheduler

Owns condition selection, block progression and the counters.

- **Counters distinguish attempted / completed / correct**, per condition. Collapsing them makes
  a balanced design unverifiable.
- The console shows **achieved against target**, because the question at a rig is never "how many
  have I run" but "how many more do I need."
- **Aborted trials are re-queued under a declared policy.** Default (PI, 2026-08-31): a
  **fixation break is re-queued at the end of the block**; a **wrong choice is not**. The
  reasoning is that a broken fixation is a failure to engage and the condition still owes you a
  datum, whereas a wrong choice *is* the datum. End of block rather than immediately, so the
  animal cannot make an easy condition repeat by breaking on the hard one. Overridable per block.
  > **Amended 2026-10-18 (engine build C2a):** superseded by the engine spec §16 as built: each
  > trial structure declares what every outcome does to its condition's count, and a repeat goes to
  > a random slot within the next k trials, k at least 3, never the very next, not to the end of the
  > block (the PI, 2026-10-07, 2026-10-11 and 2026-10-12; decisions.md TSK-29 and TSK-30). A wrong
  > choice is still not re-queued (drumming, a training aid, brings it back until right). The text above is left as approved.
- Randomisation is seeded and the seed is recorded, so a session's condition order is
  reconstructable.

---

## 3. Parameters

> **Amended 2026-11-18 (the console settings build,
> [design](2026-11-16-console-settings-design.md)).** A setting's declared bounds are hard only where a value is
> impossible, each with its reason (`Param.why`); everything else is a warning from the layout judged at the
> values. A setting may be set as a form (`SetForm`: a ramp, a scaling by eccentricity), a sizes' lowest may be
> open, a color is picked by set, hue and two levels with each light's own saturation, a card lays out in the
> sections the task file names, and training has one switch (on, frozen or the full task). Section 3.1 below
> is read with that design.

### 3.1 Declaration

Each task declares its parameter space: name, type, unit, valid range, live-editable or not.
From that one declaration comes validation, the console's widgets, the saved record and the ELN
summary — which is what makes live control work for model-authored tasks with no per-task UI
code (ADR-0006).

*The PI, 2026-10-11 (XC-352's D2; engine build "warnings over refusals")*: the declared range is
what the task was designed for, not a limit. A value outside it, at a run's start or live, is
checked again with the range widened to it, accepted with a warning that the task was not designed
for it, and refused only for what would break the run (off screen, windows colliding, colors
unmakeable), saying what (`check.beyond_range`; decisions.md TSK-51).

### 3.2 Application

- **Staged, then applied atomically in the ITI.** Never mid-trial [@asaad2008flexible].
- If regenerating derived stimuli overruns the ITI, **the ITI extends. Frames are never
  dropped.**
- Values and structure are both live; **logic is not** — a task reload happens at a trial
  boundary and is logged as a discontinuity (parent §7.2).

### 3.3 Provenance

- **Every trial records a complete resolved parameter snapshot** [@asaad2008flexible], not a
  pointer to "the config."
- Every change emits `PARAM_CHANGE` carrying a sequence number that joins to the change record
  (S2 §5.2). The pointer is on the recording clock; the content is in the session directory.
- **One validated write path**, whatever the origin — console, external control API, or the task
  itself. Origin and actor are recorded. In-task writes are off by default.
- Concurrent writers need an **arbitration rule**: last-write-wins is wrong when a human and an
  adaptive process disagree. Proposed: the console holds a soft lock a process cannot take, and
  a process write during a held lock is refused and surfaced rather than queued.

  > **Superseded 2026-09-19 (PI), by S9a §8.** *"anybody connecting to the session should be
  > able to access features full access."* **There is no write lock**: the console and the
  > control API are ordinary writers, `bounds` is the welfare boundary, and last-write-wins
  > within an ITI with both writes recorded with their actors and the resolution shown. The
  > soft lock proposed above is not built; §8 item 1 records the answer.

### 3.4 Precedence

**deployment → rig → subject → task → session → live edits**, all under the bounded config's
ceiling (S13). The resolved set is snapshotted per trial; the layers are recorded too, so a
value's origin is recoverable.

---

## 4. The bounded config

Welfare-critical parameters are **live-editable by a human through the console, bounded by
ceilings the console cannot exceed and the task cannot touch.**

| Bounded | Covers |
|---|---|
| Reward | Volume per delivery, rate. **Not a daily total** — see the correction at the head of this file: the daily fluid figure is a floor, and only the per-delivery volume is a ceiling |
| Session | **Time out of the cage** — the one duration limit (§5.2), eight hours (the PI corrected the twelve recorded here on 2026-10-01). **Not maximum trials**: there is no session-length maximum (PI, 2026-09-19), and per-condition targets are a task's config, carried by `scheduler`. *(Removed 2026-10-08: the PI confirmed no break rule exists; it was a leftover. The row ended "Mandatory breaks".)* |
| Tokens | Token-to-fluid conversion [@seo2009behavioral]. *Revised 2026-12-19 (the PI's item T9 of [the token economy design](2026-12-19-token-economy-design.md), §12): the maximum accumulation left this row. It is a task setting (`task.Tokens.max_balance`, a console setting with the task's default), because a balance is not fluid; fluid stays bounded per exchange, which pays one of the task's sizes under the maximum a person set for it (`Bounds.cap`), so saving up can never pay more than one delivery's maximum.* |
| Stimulation | Amplitude, pulse width, frequency, train duration, duty cycle, charge per phase and charge density, refractory, deliveries per session [@mccreery1990charge; @shannon1992model; @rajan2015effects] |

Two structural properties, not conventions:

- **A task cannot express a magnitude.** `Reward(P.reward_small)` resolves through the subject's
  ceiling; `Reward(ml=5.0)` does not type-check (S1 §2.3). The guardrail is the type, not review.
  *Revised 2026-12-19 (the PI's item 1 of [the reward structure design](2026-12-19-reward-structure-design.md), §16):
  a task names a size; a person sets its maximum.* `Reward` still takes only a name; a task of the
  `"task"` kind may state its sizes' amounts in mL in its one declared table; and every amount,
  the task's or computed, is capped at the animal's maximum when the trial's size table is built
  (`sizes.build`, through `Bounds.cap`) and checked again at delivery (`Bounds.check_amount`). A
  size the limits lack is entered by a person, saved with who and when, before the run starts.
- **One mechanism across rig and kiosk** (S13), so the less-supervised deployment gets no weaker
  path of its own.

---

## 5. Accounting, and what happens when we lose count

### 5.1 Fluid is reconciled, not tallied

Our commanded total is a **lower bound** (P17): the panel button bypasses us entirely and reaches
the pump through the board's OR gate. ~~The truth is the sync box's record of the *delivered* line.~~
**Corrected 2026-10-18 (the PI): that record is a count of reward commands, hand rewards included,
which through the pump's calibration (V10) gives fluid commanded, not fluid received** (below).

So fluid accounting **reconciles against the sync box's delivered-line record**, continuously
where available and at minimum at session end. A divergence between commanded and delivered is
information — usually manual rewards, occasionally a fault — and is reported rather than
reconciled away.

> **Corrected 2026-10-18 by the PI: the delivered line counts reward commands; it does not
> measure fluid.** `wl-sync` stated that day ([its reply on XC-091](../../pending-wl-sync-amendments.md#answered-2026-10-18--wl-syncs-reply-at-9e60ed6),
> item 3; its handover at `9e60ed6`, §5 item 3) that `RWD_DLVR` is the reward-OR gate's output, the
> signal sent to the reward driver from our commanded line or the panel's one-shot: "It is not a
> measurement of fluid. An unpowered or unplugged driver, an empty reservoir and a blocked line all
> still record as delivered." Asked what our records should call it, the PI chose **"A count of
> reward commands"**: "Exact count of times the pump was told to run, hand rewards included.
> Multiplied by the pump's calibration it gives fluid commanded, not fluid received, and the docs
> say so." So the struck sentence above said more than the line can show. The reconciliation
> stands as a reconciliation of commands: what it gives is fluid **commanded**, hand rewards
> included, and never fluid received. Reading the record is XC-384, whose count is exact only for a
> day whose journal shows no dropped edge. The "occasional fault" is a reward counted whose pump call
> failed before it ran (`Welfare.deliver` charges before it calls the pump, by design), or a wiring
> or recording fault: the line sits before the pump, so a commanded total above it can show neither
> a pump nor a tubing fault, and `bounds.reconcile_report`'s message says so since this date (the
> pump-call cause added the same day: asked whether to add it, the PI chose **"Add it"**).
>
> **What the animal received is checked by a reservoir reading at session start and end.** The PI,
> the same day, chose **"Reservoir reading, start and end"**: "The trainer enters the reservoir's
> level or weight at the start and end. The session summary compares it with the commanded total
> and shows a warning if they disagree. Nothing is refused." The reading is a **"Volume in mL"**
> ("Always read from the reservoir's own marks"), and the warning's threshold is **"Decide when
> it's designed"** ("Set the threshold once there is a measured spread from real sessions (drips,
> evaporation, reading error), rather than guessing now"). Not yet built: XC-389. Asked the same
> day whether it is built and in use before the first animal session on the rig (roadmap M6), the
> PI answered **"Yes, before the first animal"**: "An animal on fluid control is never run with only
> the command count as its record of fluid." So it is an M6 gate. And asked "Once the reservoir
> reading exists, should that check use the reservoir drop instead?" -- the floor check, which today
> reads `Welfare.total_today`, the day's earlier figure plus this session's commanded total -- he
> chose **"Yes, use the drop once read"**: "Written into the reservoir-reading feature (XC-389) as a
> requirement, designed and approved with you when it is built".
>
> **An ELN water entry is water received** (the PI, 2026-10-18; XC-390). Asked about it the same day,
> `wl-works` answered that an ELN water entry is water the animal received to every reader:
> one figure, summed against the animal's minimum and raising or withholding its care staff's
> `water_short`, `water_unrecorded` and `water_none_yet` warnings, so a commanded figure filed there
> "would make a dry reservoir read as a watered animal" (its brainstorm queue at `ee9a58f0`, read at
> its `153844d0`). It recommended four rules, and the PI answered **"Agree"** to each:
>
> 1. a water entry always means water received, whoever writes it; commanded is the rig's own
>    record, shown beside it and never summed in;
> 2. until the reservoir reading exists, nothing files water automatically: the experimenter types
>    what was received, with commanded shown beside it, labeled commanded;
> 3. once the reading exists, the reservoir drop is filed automatically as the water entry, with
>    commanded beside it; how wide differences are handled is designed in `wl-works`' brainstorm;
> 4. kiosks the same: no automatic kiosk water entry from a commanded total.

### 5.2 A restart must not reset the day

`taskd` crashing mid-session is the case that turns an accounting bug into a welfare event: a
naive restart begins the daily fluid total at zero, and the day's shortfall — the amount to
supplement afterwards — is then computed against a figure that describes half a day.

1. **The session record is streamed, not accumulated.** A crash loses the tail, not the session.
   This is the lesson `wl-sync` learned when its own recorder held a whole day in memory.
2. **On restart, the daily total is reconstructed from the sync box's delivered-line record**,
   which survives our crash independently. That is the whole reason the reconciliation in §5.1
   exists rather than being a nicety. *(Corrected 2026-10-18, the PI, §5.1: that record is a
   count of reward commands, so what it reconstructs is the day's fluid **commanded**, hand
   rewards included, not fluid received; a reservoir reading at session start and end checks what
   was received, XC-389.)*
3. ~~**If it cannot be reconstructed, reward is refused until a human confirms a figure.**~~
   **Reversed 2026-09-06.** That rule follows from a ceiling, and there is no ceiling. Under a
   floor the argument runs the other way: an unknown day leaves the *shortfall* unreportable, and
   the one thing it must not do is stop paying an animal that is working [@nrc2003guidelines,
   p. 59]. So the session
   delivers, reports the day as uncountable, and a human supplies the figure —
   `Welfare.shortfall()` answers `None` rather than zero, because a day nobody measured is not a
   day that went well.
4. ~~**Session duration is chair time, from head-fixation**~~ **Superseded 2026-09-19 (PI):
   the one duration limit is out-of-cage to back-in-cage, and it is eight hours** (the PI
   corrected the twelve recorded here, and quoted below, on 2026-10-01).

   > *"The only limit we have welfare wise is that a session from out of cage to back into
   > cage cannot be longer than 12 hours."*

   **Corrected 2026-10-01 (PI): the institution's out-of-cage limit is eight hours.** The
   twelve in the ruling above was wrong. No real animal's bounded config existed while this
   file said twelve, and `welfare.py` carries no constant for the figure, so the correction
   reached the documents, the reference config (`tasks/eight_hour_bounds.py`, until then
   `tasks/twelve_hour_bounds.py`) and the tests built on it.

   Chair time was the wrong clock for that limit, not a wrong idea: it starts at
   head-fixation, so it misses the transport and chairing that sit before it and
   under-counts exactly the interval the institution bounds. `welfare.out_of_cage_seconds`
   measures from the mark, and it is the only quantity `welfare.must_stop` reads.

   **Eight hours is documented, not configured.** No constant in `welfare.py` carries it —
   a number with a name is a number something will default to — and the figure arrives with
   a real subject's bounded config. `tasks/reference_bounds.py`'s `out_of_cage` value stays
   implausible until there are animals, per that file's own two guards.

   ~~**The mark is "how long ago", and the time base is checked.**~~ **The mark is a clock
   time** ~~**, and the mapping lives in `welfare`**~~ **— PI, 2026-09-20.** *"A clock time
   is what an operator reads."* (Nothing is mapped since P4d-2a spec §10, 2026-09-26: every
   welfare duration is on the wall — see the note below.)

   ~~The time-base problem is unchanged and so is its solution: the session clock is
   frame-derived and reads zero when the session starts, so the animal leaving its cage sits
   at a *negative* instant in that base — counting transport and chairing requires it.~~ A
   plain timestamp parameter invited a caller to pass zero, and `wlx run` did, which made
   out-of-cage time identical to chair time: the under-count this clock exists to remove,
   reintroduced by the interface. What changed is **where the arithmetic happens**.
   ~~`welfare.left_cage(at, wall_now, now)`~~ `welfare.left_cage(at, wall_now)` takes the
   departure as a wall-clock instant, takes the wall clock the session is reading beside it,
   and does the subtraction itself — ~~so there is exactly one place the two bases meet, and
   it is inside the welfare-critical file~~. A caller that computed the interval would be a
   second place for that arithmetic, which is how the first one came to pass zero. `wlx run
   --out-of-cage-at` is **required with no default**, for the reason `--as WHO` is.

   **Superseded 2026-09-26 (P4d-2a spec §10): there is no second base.** The mapping struck
   above assumed the frame clock and the wall advance together. A simulator counts frames
   without waiting for them, so its frame clock outran the wall, and a `rig-fixed` simulated
   session's first post-loop frame and its return typed "now" were both refused — the
   restraint cross-check compared minutes of frame-clock chair time with seconds of wall
   out-of-cage. The PI's answer was that both ends of the interval are the wl-works ELN's,
   and wall instants. `welfare` now keeps every mark — the departure, the return and both
   head-fixation marks — as the wall instant it is, and reads every duration on the wall, so
   transport and chairing count by subtraction and the cross-check compares two wall
   intervals. The frame-derived session clock times trials and is passed to `welfare`
   nowhere; the trial loop's limit check reads the wall once per trial boundary where it read
   the frame clock. The wall is read through one anchor per session — `time.time()` as it read
   when the session was created, carried forward on a steady clock that counts the time the
   host is asleep — so neither a host-clock step nor a suspend mid-session can move the
   interval (`welfare.SessionClock`, read through `taskd.Session.wall_now`; P4d-2a final
   review, 2026-09-26, which found `time.monotonic()` stopping during a suspend and moved the
   clock into `welfare.py`).

   **What the change cost, shown to the PI and accepted.** The old ceiling refusal doubled as
   a wall-clock catch: an *interval* of 1.79e9 seconds is fifty-seven years and self-evidently
   absurd. An *instant* of 1.79e9 is simply now, so that catch is gone. Worse, a plausible
   typo now survives: `08:45` for `18:45` is nine hours of slack, comfortably inside a
   twelve-hour ceiling. (That was the figure when this was shown to him. At the eight hours he
   corrected it to on 2026-10-01, the ceiling refuses that typo; a slip in the hour's last
   digit — `15:45` for `18:45`, three hours — is the kind that still survives.) Two refusals
   replace it and a third thing does the rest:

   - **A departure in the future is refused** — against the wall clock the session is
     reading, which is the mark nothing could have taken.
   - **A departure longer ago than the subject's `out_of_cage` ceiling is refused** — the
     same refusal that already existed, and still what catches the gross error: a date typed
     a day early, or a zone an operator's phone was in.
   - **The computed interval is printed where the operator sees it as the session starts** —
     `wlx run` prints *"the animal has been out N hours M minutes"* with the departure it
     resolved. A nine-hour error is then legible rather than silent, which is the condition
     on which the guard was given up. The finiteness and magnitude contract of §5.2c is
     unchanged, and now covers three readings rather than two plus the interval they imply.

   **And a fourth thing, asked for the same day once he had seen the trade: a person
   confirms a departure more than thirty minutes from now.**

   > *"if a number is input that is more than 30 min from the current time, a warning should
   > appear that the experimenter must click through to confirm. There should also be an
   > option to update the time if necessary, but a reason should be given and the
   > experimenter name logged."*

   **Thirty minutes is his number, not a derived one**, and it lives in
   `welfare.CONFIRM_MARK_WITHIN` rather than in `cli.py` so nothing re-derives it from the
   ceiling. It is 1,800 and so is `WARN_WITHIN_DEFAULT`; the two are separate constants that
   happen to agree, because tuning a console warning must not quietly move a welfare guard.

   **The band sits between "obviously wrong" and "obviously fine", and both edges still
   refuse.** A departure in the future and one at or past the ceiling are refused outright and
   are never offered for confirmation — a prompt that sometimes means "check this" and
   sometimes stands between an operator and a run is a prompt clicked past. A consequence
   worth knowing before reading the tests: `tasks/reference_bounds.py`'s `out_of_cage` ceiling
   is a deliberately implausible ten minutes, **shorter than the threshold**, so that config
   has an *empty* band and `wlx run` against it never prompts. Review made the point that this
   left **nothing that ships able to dry-run the one welfare interaction an operator is asked
   to perform**, so `tasks/eight_hour_bounds.py` (`tasks/twelve_hour_bounds.py` until the PI's
   correction of 2026-10-01) is a second reference config carrying the
   real institutional ceiling — same subject `REFERENCE`, same implausible fluid placeholders,
   one entry different. `--confirm-out-of-cage`'s help names it, and two tests check the pair
   rather than asserting it.

   **What each case does, and the non-interactive one is the decision.**

   - **Interactive** (`stdin` is a terminal): `wlx run` prints the warning and asks. Anything
     that is not a confirmation stops the session, **end-of-input included** — a prompt whose
     default is "proceed" is the silent path wearing a question mark.
   - **Non-interactive: it refuses.** `wlx run` may have no terminal behind it — a wrapper, a
     scheduler, the `labhost` process P4d-2 adds — and proceeding there would write a
     confirmation nobody made, which is worse than no confirmation at all.
     `--confirm-out-of-cage` is the honest way to say it out loud, and the recorded row says
     the confirmation came from a flag rather than from a person, because **a wrapper with
     that flag baked in is how this ruling would otherwise be defeated in silence.**
   - **Amended**: `--amend-out-of-cage-to TIME` with `--amend-reason WHY` and `--as WHO`, or
     the same three typed at the prompt. **Both are required with no default and no blank** —
     `welfare.amend_mark` refuses either missing, for the reason `--as WHO` is required for a
     console write. **An amendment is its own confirmation** (a named person giving a reason
     has done strictly more than click through) but **not an override**: the amended value
     goes through the mark and meets every refusal the original would have.

   **The guard is on the marks, not only in `wlx run`.** `welfare.left_cage` and
   `returned_to_cage` take a `confirmed` flag and refuse a far mark without it. That is
   CLAUDE.md's "a safety component ships with its consumer, or its absence fails" rather than
   belt and braces: both are console actions, and P4d-2's console calling `Session.left_cage`
   directly would otherwise reach around the prompt entirely. A caller can lie to `confirmed`;
   it cannot forget it.

   **The amendment is recorded durably, in `welfare_notes.jsonl` in the session directory.**
   Not `parameter_changes.jsonl`, whose rows carry a `sequence` joining them to a strobe on
   the recording clock — and these marks are deliberately *not* event-coded (open item 8), so
   such a row would look alignable and be nothing of the kind. Not `refusals.jsonl`, which is
   for writes that did **not** happen and is capped against a flooding console peer. It is
   written by `record.welfare_note` at the moment it happens, **before `Session.run` opens the
   record**, because the mark has to be settled before `preflight` and because a row written
   then survives every refusal that can follow. Confirmations are written too, with `how`
   naming which path they came from. Each instant is written twice — the POSIX float and local
   clock time with its zone — because the question this file answers is asked by a person.

   **Date and timezone are resolved, not implicit** (`cli._wall_clock_time`). A value with no
   offset is read in **this host's local timezone** — the clock on the wall the operator is
   reading — and one carrying an offset is honoured as given; an ambiguous local time, the
   repeated hour when clocks go back, takes the first occurrence.

   **The daylight-saving gap is closed, not fixed — PI, 2026-09-20.** *"the dst switches
   happen in the night, when no experiments occur."* The unsafe half of the two DST hours is
   the **spring-forward** one: a nonexistent local time is moved *forward*, so
   `2026-03-29T02:30` resolves to `03:30+02:00` and the animal is reported as out up to an
   hour **less** than it has been. That hour cannot be typed as a departure if no session runs
   through it, so the arithmetic is left alone rather than special-cased for a value nothing
   can produce. **The description of what would happen is kept, in `cli._wall_clock_time` and
   here, because the dismissal rests on a fact about when experiments run and not on anything
   about the arithmetic** — if night sessions ever start, an overnight protocol or an
   unattended cage-side kiosk (S13), the hour comes back with them, and whoever reads this
   then needs to find what it does rather than a note saying it was considered and closed.

   **The daylight-saving gap is closed, not fixed — PI, 2026-09-20.** *"the dst switches
   happen in the night, when no experiments occur."* The unsafe half of the two DST hours is
   the **spring-forward** one: a nonexistent local time is moved *forward*, so
   `2026-03-29T02:30` resolves to `03:30+02:00` and the animal is reported as out up to an
   hour **less** than it has been. That hour cannot be typed as a departure if no session
   runs through it, so the arithmetic is left alone rather than special-cased for a value
   nothing can produce. **The description of what would happen is kept, in
   `cli._wall_clock_time` and here, because the dismissal rests on a fact about when
   experiments run and not on anything about the arithmetic** — if night sessions ever start,
   an overnight protocol or an unattended cage-side kiosk (S13), the hour comes back with them
   and whoever reads this then needs to find what it does rather than a note saying it was
   considered and closed. A bare `HH:MM` is **today's
   date on this host and is never rolled back to yesterday**: rolling back would turn `23:59`
   mistyped in the morning into an animal recorded as out for most of a day, which is the
   exact class of error the refusals above exist for. An overnight departure is typed with
   its date.

   **The absence of a mark must never disable the limit.** A rig session nobody marked and a
   cage-side session with nothing to mark are indistinguishable to anything that answers zero,
   so a session **declares** which it is. The declaration is required on `SessionSpec`, with
   no default, and a cage-side config that also states an `out_of_cage` ceiling is refused —
   the two must not disagree.

   **Three kinds, not two — PI, 2026-09-20**, who was shown this shape and chose it:

   | `welfare.Deployment` | out-of-cage mark | head-fixation | duration bound | `chair_seconds` | 4128/4129 | `Telemetry.chair_seconds` |
   |---|---|---|---|---|---|---|
   | `RIG_FIXED` | required | required | yes | a number (`0.0` before fixation) | emitted at both ends | the number |
   | `RIG_CHAIRED` | required | **refused** | yes | **`None`** | **never emitted** | **`None`** |
   | `CAGE_SIDE` | **refused** | **refused** | no | **`None`** | **never emitted** | **`None`** |

   Head-fixation was a blanket rig requirement until then, which made the commonest
   intermediate — a chaired animal working at a screen, unfixed — impossible to declare and
   therefore impossible to run honestly. It is a property of the deployment, so `preflight`
   asks for it only where the deployment says the marks exist.

   **`chair_seconds` is absent, never `0.00`, for the two kinds that take no marks**, and
   this is the trap the shape was chosen against. A chaired-but-unfixed animal *is*
   restrained; what it lacks is head-fixation marks. `0.00` there would be a welfare quantity
   reported as a measured zero by something that measured nothing — `shortfall()` answering
   `0` for a day nobody measured, in another costume. `CAGE_SIDE` answers `None` for the other
   reason: the animal was never restrained at all. The two absences are **different facts**,
   so `Telemetry` carries the declaration and `cli.render` prints one of

   - `chair: n/a -- cage-side, the animal is home and unrestrained`
   - `chair: n/a -- this deployment takes no head-fixation marks, so restraint is UNMEASURED
     here, not zero; the animal is in a chair`

   rather than deriving which it is from the pattern of nulls. `welfare.head_fixed` **refuses**
   the two kinds that declare no such marks, in both directions like every other declaration
   here — without that refusal, `chair_seconds` answering `None` would be discarding a
   measurement somebody took rather than reporting one nobody could take. `taskd.Session.run`
   releases the head only for `RIG_FIXED`. **What actually makes "no stream carries a
   `HEAD_RELEASED` with no `HEAD_FIXED` before it" true is `welfare.head_released`'s own
   three refusals**, not `run()`: the sentence was credited to `run()` when it was written,
   and a console action calling `Session.head_released` directly — which is precisely what
   the console gains — bypassed `run()` entirely. It is refused now on the deployment, on
   there being a fixation to release at all, and on the release preceding it.

   **And the *presence* of both marks must not disable it either.** The mirror case, found by
   review: two marks in the wrong order are a session that reports itself fully marked and is
   bounded by nothing. A return before the departure gave a **negative** duration, which is
   under every ceiling there is; a return marked mid-session **froze** the clock, so
   `must_stop` answered `None` for the rest of it; and the opening guard allowed a *re-arm*
   after a return, so one `Welfare` could report a fresh clock for an animal out twenty-two
   hours. The interval is therefore **opened once, closed once, and never runs backwards**: a
   return is refused unless it closes an open interval, is refused while the animal is
   recorded as head-fixed (it cannot be in the chair and in its cage at once, which is what
   puts the whole trial loop inside the refusal), and is refused before the departure. A
   closed interval refuses a `preflight` and **stops** a running session rather than freezing
   its clock.

   **Out and back is one session** — PI, asked and answered 2026-09-20, after the code was
   written the way the rest of this item describes. It is recorded as a ruling rather than as
   an inference from the wording above because this repository has learned the difference:
   three of the first four decisions revisited as inferences were changed once somebody
   actually asked (CLAUDE.md, "ask, do not file"). The question was whether an animal returned
   to its cage briefly and brought out again resumes its session or starts a new one. It
   starts a new one, so `left_cage` refuses to re-arm a closed interval.

   **The return is a clock time too — PI, 2026-09-20 (ruling 4), and the symmetry is the
   point.** ~~The session clock stops when the frames do, so a return marked long after the
   loop ended carries the loop's last reading unless the caller supplies a later one.~~
   **Closed by this ruling.** That caveat was the gap, not a footnote about it: an operator who
   ends a session, unchairs the animal, walks it back and *then* marks the return was recording
   the animal as home at the instant the frames stopped, so the release, the unchairing and the
   walk back — minutes of an animal out of its cage — fell outside the limit (eight hours;
   the PI corrected the twelve recorded here on 2026-10-01), every time. With both ends read
   from the wall, the frame clock stopping no longer matters.

   ~~**`welfare.returned_to_cage(at, wall_now, confirmed=False)` maps against `left_cage`'s
   anchor, not against a fresh `now`/`wall_now` pair.** Those two are the same instant only
   while the loop is running; afterwards the session clock is frozen and the wall clock is not,
   and a mapping built on them would drop exactly the interval this ruling exists to count.~~
   **Nothing is mapped since P4d-2a (spec §10, 2026-09-26)**: the mapping through the
   departure assumed the frame clock kept pace with the wall while the loop ran, and in a
   simulator it does not (see the note on the departure above). `welfare.returned_to_cage(at,
   wall_now, confirmed=False)` keeps the return as the wall instant it is,
   `Welfare.returned_wall_at`, beside the departure's `Welfare.left_cage_wall_at` — set by
   `left_cage` and by nothing else — and the return refuses when that is absent.

   **Every refusal the return already had is preserved**, now read against wall instants:
   nothing to close, a second return, an animal still head-fixed, a return before the
   departure. **Two are new and both are the departure's**: a return **in the future**, which
   is a mark nothing could have taken and which would *stretch* the interval rather than
   shorten it, and one more than `CONFIRM_MARK_WITHIN` ago that no person confirmed. The
   confirmation applies identically because a return typed hours ago moves the same interval —
   in the direction that makes a session look shorter than it was — and the amendment path is
   the same `welfare.amend_mark`, with the same required reason and actor.

   **Where the return is taken, and what records both ends — P4d-2a (spec §10,
   2026-09-26).** Both ends of the interval are wall instants, as above. The return is taken
   by `wlx run`'s own terminal prompt, with the refusals and the thirty-minute confirmation
   above, **as the stand-in until the wl-works ELN records it** (PI: *"the ELN handles
   return to cage"*, and the terminal is its *"stand-in"*). No console or link command
   carries it, and a run with no terminal, linked or not, records `return not recorded (no
   terminal)` and exits rather than waiting. Both ends are rows in the session's
   `welfare_notes.jsonl`: `departure` and `returned`, written by the mark methods themselves
   for every rig session whether or not anyone confirmed them. After the loop,
   `taskd.Session.await_return` keeps publishing the out-of-cage clock and the warning until
   the return, and past the limit the warning is `must_stop`'s sentence. The **in-session
   clock** (the session opened to the session ended, on the wall, published as
   `Telemetry.in_session_seconds` and recorded as `session opened`/`session ended` rows) is
   kept apart from it and **bounds nothing** (PI: *"only shown and recorded"*).

   **The consequence the PI weighed and accepted:** an animal returned mid-day produces **two
   session directories and two records**, not one record with a gap in it. He judged that the
   more honest account — a single record spanning a period the animal was not in the rig would
   have to leave that period unexplained, and nothing downstream could tell it from a session
   that simply ran long.

   **The session warns as the limit approaches — PI, 2026-09-20.** The console showed the
   clock and nothing drew attention as it ran out, so the limit arrived as an interruption
   rather than as a deadline an operator had been working towards; he asked for a warning so a
   block can be finished deliberately. `welfare.approaching_limit(wall_now)` returns the sentence
   or `None`, `Telemetry.duration_warning` carries it, and `cli.render` prints it beside the
   stop reason. It is `None` once the limit is past, where `must_stop` speaks instead.

   ~~**The threshold is `welfare.WARN_WITHIN_DEFAULT` = 1,800 s … and it is a proposal
   awaiting the PI.**~~ **Accepted by the PI on 2026-09-20 as a starting value**, so it is his
   figure rather than an implementer's — which is the difference between a number an operator
   sees and a number somebody guessed. It remains `welfare.WARN_WITHIN_DEFAULT` = 1,800 s,
   configurable by `SessionSpec.warn_within` / `wlx run --warn-within`. It is **not derived
   from any measurement of this system** — no block duration has
   been measured and nothing under `docs/measurements/` states one, so nothing here claims it
   clears a block. What it is: a sixteenth of the eight-hour limit (a twenty-fourth of the
   twelve recorded here until the PI's correction of 2026-10-01), **intended to be**
   long enough to finish what is running and walk an animal back and short enough not to sit
   on screen for most of a session — an intention, not a measured property, stated as one
   because the sentence before it disclaims measuring anything. **That is why it is a
   *starting* value and not a settled one**, and every word of the disclaimer above is kept
   for exactly that reason: accepting a number is not the same as measuring one. Zero switches the warning off. **A threshold wider than the ceiling is not
   refused**: such a session is genuinely inside the threshold throughout, and refusing it
   would make `tasks/reference_bounds.py`'s deliberately implausible ten-minute placeholder
   fail to construct a `Welfare` at all. This may carry a named default where eight hours may
   not, because it **bounds nothing** — the session ends at the same instant whatever it is.

   **Chair time is still recorded and bounds nothing.** `HEAD_FIXED` / `HEAD_RELEASED`
   (4128/4129, allocated in S2) remain, and the reasoning below stands unchanged: restraint is
   the one welfare quantity with no hardware line, so the codes *are* its durable record and an
   offline reader recovers chair time from the sync box's `W` capture of them. Head-fixation
   also stays a **preflight requirement** for a `RIG_FIXED` session — **not for every rig
   session**, since `RIG_CHAIRED` is a rig session and takes no such marks (see the table
   above, which this sentence contradicted until 2026-09-20). It stays for the kind that has
   them, because such a session with neither code in the stream has no record of a restraint
   that happened.

   **This needs an input the software did not have, and it needs one for a second reason.**
   Nothing tells `taskd` when the animal was fixed: `wl-shook`'s resting pedestal proves the
   chair device is present, not that an animal is in it. So the console gains an explicit
   **"animal fixed" / "animal released"** action — and, since 2026-09-19, an **"out of cage" /
   "back in cage"** action beside it, which is what preflight now requires. (**Not a console
   action since P4d-2a spec §10, 2026-09-26:** the wl-works ELN records both ends, and `wlx
   run`'s terminal takes them until it exists — see "Where the return is taken" above.)

   ~~**Open, and asked of the PI: the out-of-cage marks have no event code.**~~
   **Answered 2026-09-20 (PI): they do not get one, and this is closed** (open item 8).

   His reasoning: the out-of-cage marks are **operator-entered rather than measured**, so a
   hardware timestamp would add precision to a number that never had it — an operator typing
   `08:45` is not producing a figure a microsecond-accurate strobe makes truer. Our own log
   and the session directory already carry both marks, which is the record this quantity
   warrants. The argument that made head-fixation event-coded does not carry over, because
   that clock is about an event with a defined instant and this one is about a recollection.

   **The consequence, which follows rather than being conceded:** a restart cannot reconstruct
   this clock, so a person re-supplies the departure time — by typing the same clock time they
   typed the first time, which is exactly as good as the original. §6's restart table says so.
   It is no longer an ask on `wl-preproc` or S2 and has been removed from the outstanding-ask
   lists.

### 5.2c Every number entering the welfare path

**Three review rounds found one class of defect on three surfaces**, because each was fixed
where it was found. The class: a guard on a *limit*, with the *measurement* compared against
it left unchecked. Written out here rather than in `welfare.py`, so that the code carries one
sentence per guard and this carries the argument.

**Two kinds of bad number, and they break guards in opposite ways.**

- **`nan` is `False` against every ordered comparison**, so nothing refuses it: not `< 0`, not
  `> ceiling`, not `max(0.0, floor - nan)`. It reached the limit (`--out-of-cage-ago nan`:
  400 rewarded trials, clean summary, no duration limit — that flag became
  `--out-of-cage-at TIME` on 2026-09-20 and can no longer produce a NaN, but the guard stays
  for every other caller), the *ceiling* (a NaN `out_of_cage`
  in a bounded config, honest mark), and the *measurement* (`--delivered-today nan`: an animal
  on 10.90 mL against a 20 mL floor reported as `supplement: 0.00 mL` — "nobody measured"
  turned into "nothing is owed", in the one figure the 2026-09-06 floor ruling exists to
  produce).
- **`inf` is ordered but unreachable**: `seconds > inf` is `False` for every real duration, so
  an `inf` ceiling is never exceeded. An earlier version of this account said `inf` "was
  already refused correctly"; **that was measured false** — only the *mark* route refused it.
  Recorded rather than deleted, because it was repeated twice before anyone checked it.
- **A negative magnitude passes every `>`.** Through the real console path,
  `--set reward_correct=-0.5` commanded twenty rewards of −0.5 mL to the pump and then asked
  for 30 mL of supplement against a 20 mL floor; `--delivered-today=-1000` asked for 1019.75.

**The rule, in two words.** *An instant is finite. A magnitude is finite and not negative.*
Instants are the clock readings and the marks; magnitudes are volumes, durations, and every
limit on them. `bounds._finite` and `bounds._magnitude` are the two guards, spelled with
`math.isfinite` because `calibration._yaml_float` already spells it that way.

**Two readings for one mark since 2026-09-26** (three from 2026-09-20 until P4d-2a spec §10
took the session clock out of it). `left_cage` takes the departure and the wall clock, both
*instants*, and checks the interval it computes from them — the fifth blind spot below,
closed where it lives rather than by enumerating it. `Welfare.warn_within` is the one new
*magnitude*: a NaN there makes
`remaining > warn_within` `False` forever, which would leave a welfare-facing line silently
off.

**The enumeration is checked, not asserted.** `tests/test_welfare.py` lists every numeric
entry point on the two welfare-critical modules with a driver for each, recomputes that set
from the live modules, and **fails if anything is in neither the guarded list nor an exempt
list with a reason** — the shape `tools/mutation_gate.py` uses for modules. A new float-taking
method on either file fails the suite until it is guarded and listed. Its own blind spots — an unannotated
parameter, one annotated `object`, and a `@property`/`@staticmethod`/`@classmethod`
descriptor — have their own test and their own walk.

**What would still have to be true for a door to be missing.** An earlier version of this
said "exactly two routes", and a review disproved it by planting six doors the tripwire
could not see. There are **at least six**: a parameter the introspection cannot classify
(closed); a numeric type the classifier does not name, such as `Decimal` (narrowed — it is a
list of spellings); a number inside a container, which is safe here only because
`Bounds.ceilings` holds `Ceiling`s rather than bare floats; `*args`/`**kwargs`; arithmetic
producing an unchecked third value; and assignment after construction. The last two are not
closable by enumerating doors, which is why `out_of_cage_seconds` checks the *computed*
duration, `reconcile_report` checks both inputs, and every field feeding a comparison is
guarded where it is read as well as where it is set.

**A reward volume of exactly zero is allowed, because it is visible** — PI, asked and answered
2026-09-20.

Zero is a quantity, not a non-quantity, so neither guard refuses it; the question put to him
was whether a *policy* refusal belonged on top. A console setting the volume to zero
mid-session leaves every subsequent correct trial unpaid, which is `welfare.Absent`'s failure
reached another way. **He allowed it, on the reasoning that it is not silent** — and because
it is a legitimate operational move: pausing reward without ending a session.

**The consequence he weighed and accepted:** while it holds, an animal working correctly is
paid nothing.

**Confirmed 2026-09-20, with a reason nobody here had — and the reason changes what the
number means.** Asked again, he answered:

> *"zero reward is fine. some trials will have a reward period, but they may not receive a
> juice reward. they may get an on-screen token reward that eventually becomes a real
> reward."*

So a zero-volume reward is **not an edge case being tolerated; it is a designed trial
outcome** — a reward period that pays a **token** rather than fluid [@seo2009behavioral].
Two things follow.

- **The case for the existing behaviour is stronger than the one above.** A policy refusal on
  zero would not merely remove an operational convenience; it would make a class of trial the
  protocol intends impossible to express at all.
- **`fluid session: 0.00 mL` no longer implies something is wrong.** A session that has paid
  no fluid may be running exactly as designed, so nothing may treat that figure as a fault
  signal — and `supplement:` remains the number that matters, because a token is not fluid and
  the day's floor is still owed in millilitres until the token converts.

**Nothing in the task vocabulary models that token**, which is a gap in S1/S8 rather than a
defect on the welfare path — see open item 9.

**So the visibility is the condition of the ruling, not an incidental property.** Two numbers
carry it, and both must keep reporting: `welfare.session_total()` — which
`link.Telemetry.fluid_session_ml` reads and `cli.render` prints as `fluid session: 0.00 mL` —
and `welfare.shortfall()`, which keeps the supplement figure correct by reporting the whole
floor as still owed. **A change that stopped reporting either would turn a permitted operation
into a silent one**, and would be a welfare regression even though it touched only a console
pane. `cli.render`, `link.Telemetry` and S9a §9 each carry that sentence, because a session
simplifying the renderer or the reconciliation is where it would otherwise be lost.

**This is the one place a magnitude of zero is deliberately allowed on the welfare path.** The
rule above — *an instant is finite; a magnitude is finite and not negative* — is unchanged and
has no exception. What sits on top of it is a policy choice about zero, for this one quantity,
made by the PI and conditional on the reporting above.

### 5.2d Every refusal in the two welfare-critical files

**"Is this refusal earned?" should be a lookup, not a reading.** §5.2c earns the
`_finite`/`_magnitude` refusals as a class — two messages every numeric entry point reaches
— but `welfare.py` has **fifty-four** `raise` sites and `bounds.py` **nine**, and a
reviewer sitting at `returned_to_cage`'s five would not find them there. Every one is below,
with the failure it was written against and where the argument lives.

> **The counts in this paragraph and in the closing one are measured, and they were not.**
> This said "the **nine** `_finite`/`_magnitude` refusals ... eighteen `raise` sites and
> `bounds.py` five" — nine reproduced neither the row count nor the `raise`-site count, and
> the eighteen went stale as soon as a refusal was added. The closing sentence was corrected
> on 2026-09-20 and this one was missed in the same pass, which is the whole argument for
> `tests/test_welfare.py::test_every_refusal_has_a_row_in_the_table_and_every_row_still_greps`
> — it counts the rows against the `raise` sites and **cannot see prose**. Prose figures here
> are checked by hand, so they are kept to the two that the table's own length states.

The first column is **the literal head of the message, greppable** — `grep -rn "<phrase>"
wl_xcon/` lands on the `raise`. Interpolated values are elided.

| Refusal (greppable) | Written against | Argument |
|---|---|---|
| **`bounds.py`** | | |
| `is not a real number` | `nan` and `inf` defeat every ordered comparison, in opposite ways: one is `False` against all of them, the other unreachable. `--out-of-cage-ago nan` ran 400 rewarded trials with no duration limit; a NaN ceiling in a config did the same | §5.2c |
| `cannot be negative` | `--set reward_correct=-0.5` through the console path commanded twenty rewards of −0.5 mL to the pump, then asked for 30 mL of supplement | §5.2c |
| `has no ceiling in the bounded config` | A typo becoming an unbounded parameter: `rewrd_correct` set to 5.0 would otherwise be accepted, bounded by nothing | §4 |
| `may not exceed` | The console ceiling. Reward volume is the parameter most often adjusted mid-session and the one where a slip is a dose | §4 |
| `declares no … minimum, so nothing can say what the day still owes` | A missing floor reads exactly like a floor of zero, so nobody would ever be told to supplement | §5.2b |
| `has no maximum in the bounded config` | **An amount for a size with no maximum**, which would be paid unbounded: `Bounds.cap`, the one copy of the cap, refuses it, and `Bounds.check_amount` through it | the reward structure design §16 item 2 (the PI, 2026-12-19) |
| `every amount is capped before delivery, so the table it came from is wrong` | **An amount past its maximum at delivery**: every amount is capped when the trial's sizes are built, so one past its maximum at the charge means the table is wrong, and nothing is given | the reward structure design §16 items 2 and 3 (the PI, 2026-12-19) |
| `a size is added once, and the one there stands` | **A size a person enters over one the animal's limits already hold**: `Bounds.add` adds a size once and never replaces a maximum | the reward structure design §8, §16 item 2 (the PI, 2026-12-19) |
| `entered with it; it is not added` | **A size entered with a starting value past its own maximum** | the reward structure design §8, §16 item 2 (the PI, 2026-12-19) |
| `a size is added before it is changed` | **A change of a size the animal's limits do not hold** (`Bounds.amend`): only a size a person added is changed on the console, and one not there is added first | the reward structure design §8 as revised by the PI's ruling R-E (2026-12-21) |
| `its unit stays the one it was added in` | **A change of an added size in another unit** (`Bounds.amend`): a size in mL changed in doses, or the reverse, would pay a different amount under the same numbers | the reward structure design §8 as revised by the PI's ruling R-E (2026-12-21) |
| `entered with it; it is not changed` | **A change of an added size to a starting value past its own maximum** (`Bounds.amend`) | the reward structure design §8 as revised by the PI's ruling R-E (2026-12-21) |
| **`welfare.py`** | | |
| `no pump is configured` | A no-op pump lets a session score every trial correct and dispense nothing; the first sign is a weight check days later | module docstring; `dio.Absent` |
| `so nothing can be said to have finished pouring` | **No pump asked whether it has poured** (`Absent.pouring_s`): a pump that says nothing could be taken as done, and the next trial started on a reward nobody knows was given; refused as its `deliver` is | the reward structure design §12, §16 item 11 (the PI, 2026-12-19) |
| `a simulated pump's pace is seconds above 0 a dose, with a volume of a dose above` | **A simulated pump's pace it cannot keep** (`Simulated`): a pace with no volume of a dose cannot turn a volume into time, and one not above 0 would say a reward is still pouring forever or never was, so the pour wait it stands in for would hold every trial or none | the reward structure design §12, §16 item 11 (the PI, 2026-12-19) |
| `declares no … minimum, so a session could never say what the day still owes` | The same missing floor, refused at session start rather than at close | §5.2b |
| `has no … ceiling, so a session out of the cage would be unbounded` | A missing limit is not an absent one | §5.2 item 4 |
| `states an … ceiling while this session declares the animal is at home` | The declaration and the config disagreeing is a limit switched off by a flag | S13 §4.0 |
| `is at home, so it cannot also be recorded as leaving its cage` | The same disagreement, reached from the mark instead of the config | S13 §4.0 |
| `is already recorded as out of its cage at` | Two clocks, shorter wins — **and the re-arm**: out at 0, home at 43,000, out again at 43,100 reported a fresh clock for an animal out twenty-two hours | §5.2 item 4 |
| `is at home, so no departure can be restored for it` | A stranded session's departure read back into a cage-side session: the declaration and the mark disagreeing, reached from a restart (P4d-2b b3a) | S13 §4.0; P4d-2b spec §6.1 |
| `already holds a departure, at …, so a recorded one cannot be restored beside it` | Two departures on one interval, the shorter winning — `left_cage`'s re-arm refusal, for the departure a restart reads back | §5.2 item 4; P4d-2b spec §6.1 |
| `session fluid is restored once, before any delivery, and this session already holds … mL` | A resumed session's fluid added to a total this process already counted, or restored twice: `restore_fluid`'s once-only refusal | XC-026 spec §4 |
| `cannot have left its cage … seconds in the future` | A mark nothing could have taken. It caught a negative "how long ago" until 2026-09-20 and catches a clock time later than the wall clock since — **and it is the guard that makes "a bare time is today, never yesterday" safe**: `23:59` mistyped in the morning is refused rather than rolled back into a departure twenty-three hours old | §5.2 item 4 |
| `is recorded as out of its cage … ago, against a ceiling of` | A session starting at or past its own limit, and the gross data-entry error — a date typed a day early, a departure in the wrong half of the day. It *also* caught a wall clock handed to a session-relative parameter until the mark became a clock time (PI, 2026-09-20); that catch is gone and its loss is accounted for in §5.2 item 4 | §5.2 item 4 |
| `It was not confirmed by anyone, so it is refused rather than taken` | **A clock time cannot be refused for being implausible, so a person has to look at it** (PI, 2026-09-20). `15:45` typed for `18:45` is three hours and sits inside an eight-hour ceiling; no other refusal here will ever catch it (the example was `08:45` for `18:45` until the PI corrected the limit from twelve to eight on 2026-10-01, and the ceiling refuses that one now). It is on the *marks* rather than only in `wlx run`'s prompt because `Session.left_cage`/`returned_to_cage` are console actions, and a guardrail written now and wired later is how `bounds`' fluid check went a week called by nothing (CLAUDE.md). A caller can lie to `confirmed`; it cannot forget it | §5.2 item 4 |
| `is at home, so there is no interval for a return to close` | Declaration and mark disagreeing, on the closing side | S13 §4.0 |
| `is not recorded as having left its cage, so a return closes nothing` | A session marked only at the end has no interval at all | §5.2 item 4 |
| `is already recorded as back in its cage at` *(in `returned_to_cage`)* | A second return moves a closed interval, and the shorter one silently wins | §5.2 item 4 |
| `is recorded as head-fixed at … and not released, so it cannot also be in its cage` | **The freeze.** A return marked mid-session froze the clock at whatever it read, so `must_stop` answered `None` for the rest of a session that reported itself fully marked | §5.2 item 4 |
| `cannot be back in its cage … seconds in the future` | **The departure's future refusal, on the closing mark** (PI, 2026-09-20, ruling 4). Once the return is a clock time it can be typed later than the clock the session is reading, which is a mark nothing could have taken — and it would stretch the interval rather than shorten it, so nothing downstream would complain | §5.2 item 4 |
| `cannot be back in its cage at … having left it at` | A return before the departure gave a **negative** duration, which is under every ceiling there is | §5.2 item 4 |
| `cannot be back in its cage before it was released from head-fixation at` | **The restraint record as a cross-check, not only a record** (review, 2026-09-20). Both marks present, both orderings individually legal, and the whole thing inside the thirty-minute band so nothing prompts: a return typed one second after a departure 25 minutes old, on a session head-fixed at 60 s and released at 1,400 s, gave `out_of_cage_seconds` of **1.0** beside `chair_seconds` of **1,340** — an impossible pair accepted in silence, under-reporting the exact interval ruling 4 exists to count | §5.2 item 4 |
| `is not recorded as out of its cage, so the session's one duration limit has no start` | **The absence of a mark must never disable a limit.** An unmarked rig session is indistinguishable from a cage-side one to anything that answers zero | §5.2 item 4 |
| `A duration that runs backwards` | Arithmetic producing an unchecked value from checked marks — a `now` in a base the mark was not taken in | §5.2c |
| `out of the cage while the restraint record reads` | **The same impossibility by the route no mark refuses.** `head_fixed` has deliberately no ordering check against the departure — a console may take the two marks in either order — so a fixation marked *before* the animal left its cage is wrong only in the pair it forms. This is that pair, checked where the number is read rather than where a mark is taken, which is this file's standing rule for a computed value | §5.2c; §5.2 item 4 |
| `is already recorded as back in its cage at …, so this session's interval is closed` | The closed-clock hole reached *before* the loop rather than during it | §5.2 item 4 |
| `is not recorded as head-fixed, so the session would carry no record of restraint` | A rig session with no `HEAD_FIXED` in the stream has no durable record of restraint | §5.2 |
| `is already recorded as head-fixed at` | Two restraint clocks, and the shorter one would silently win | §5.2 |
| `is not recorded as head-fixed, so there is nothing to release` | **The guard added on 2026-09-20 stopped one check short.** It asked which deployment this was and not whether there was anything to release, so a `RIG_FIXED` session never fixed accepted the release: `released_at` set, a 4129 strobed into a stream with no 4128, `chair_seconds` then answering `0.00` for it, and `returned_to_cage`'s "fixed and not released" check blind to it because `fixed_at` was still `None` | §5.2 item 4 |
| `cannot have been released at … having been head-fixed at` | A release before the fixation. `returned_to_cage` refused a backwards interval from the day it was written and the restraint clock had no equivalent, so `head_fixed(500)` and `head_released(100)` were both accepted | §5.2 item 4 |
| `the restraint clock for subject … reads` | **The computed duration, not only the marks** — `out_of_cage_seconds`' rule, which `chair_seconds` did not have. It guarded `now`, which is not the quantity, so a backwards restraint interval reached the wire and rendered `chair: -1:53:20`. It is also the only thing that makes the entry-point enumeration's exemption for `fixed_wall_at`/`released_wall_at` true | §5.2c |
| `which takes no head-fixation marks, so the animal cannot be recorded as fixed` | **A deployment recording restraint it declared it does not mark.** Accepted silently until 2026-09-20: a cage-side session could be recorded as head-fixed and nothing disagreed. Without it, `chair_seconds` answering `None` for the two kinds that take no marks would be *discarding* a measurement somebody took rather than reporting one nobody could | §5.2 item 4 |
| `which takes no head-fixation marks, so the animal cannot be recorded as released` | **The closing half of the same record.** `taskd.Session.head_released` strobes `HEAD_RELEASED`, so guarding only the opening mark left a console action able to put a 4129 in a stream that never carried a 4128 — a restraint record for restraint nothing marked. Found by asking what the documented claim *"no stream carries a HEAD_RELEASED with no HEAD_FIXED before it"* actually depended on: `run()`, and nothing else | §5.2 item 4 |
| `was amended with no reason given, so it is refused rather than recorded blank` | **A blank reason looks like an answer.** The PI asked for a reason on 2026-09-20 precisely so that a departure time somebody changed can be explained months later; a row recording the change and not the cause answers nothing it would be read for, and is worse than the absence of a row because it appears to | §5.2 item 4 |
| `was amended by nobody, so it is refused` | **An anonymous change to the clock that bounds a session.** `--as WHO` is required for a console write because a forgeable or invented actor is worse than none, and this moves the one quantity `must_stop` reads. It is in `welfare` rather than in `cli` so that the console action P4d-2 adds cannot reach the record around it | §5.2 item 4 |
| **`welfare.py`: a reward's route through the trial's size table** (the reward structure's plan, Task 6; the PI's items 3 and 4, 2026-12-19) | | |
| `no trial's size table is in force` | **A reward with no table to pay it from**: `Rig.reward` before any trial's table was built, which would otherwise have read a size's value from the limits, unpicked and uncapped | the reward structure design §16 item 4 (the PI, 2026-12-19) |
| `is no size in this trial's table, so it pays nothing` | **A name the trial's table does not hold**: a size the task does not declare, refused with nothing charged rather than paid at whatever the limits hold | the reward structure design §16 item 4 (the PI, 2026-12-19) |
| **`welfare.py`: a token's count passed to the run's bank** (the reward structure's plan, Task 15; the token economy design's §5, no fluid) | | |
| `and no run's token bank is open to keep them; nothing was kept` | **A token with no bank to count it**: `Rig.token` outside a run of a task declaring tokens, which the load check already refuses (`bad-tokens`); refused rather than dropped, so a count the record should hold is never lost quietly. It moves no fluid either way | the token economy design §5 (the PI, 2026-12-19) |
| `an exchange of … tokens is refused: no trial's size table is in force` | **A token exchange with no table to pay it from**: `Rig.exchange` before any trial's table was built; refused with nothing charged, as `Rig.reward` is (the bank's row is never written: `exchange.exchange` finds the entry first) | the token economy design §12 item T1 (the PI, 2026-12-19) |
| `tokens has no exchange entry in this trial's table, so it pays nothing` | **A balance the trial's table holds no exchange entry for**, or one that is not a whole number: refused with nothing charged rather than paid at an amount no table capped | the token economy design §12 items T1 and T2 (the PI, 2026-12-19) |
| **`welfare.py`: the kiosk's doses** (the kiosk plan's Task 11; the PI's welfare review of 2026-12-06, items 6, 8, 10 and 12) | | |
| `a kiosk reward, and a dose count is never charged as mL` | **A dose count read as a volume.** A kiosk reward is a whole number of doses; through `deliver`, one dose would be charged and pumped as 1 mL, twenty times a nominal 50 µL dose. Until Task 11 every kiosk reward path raised before `deliver` for this reason | kiosk design §5.4a, §5.9 item 12 |
| `so no reward of it is given` | `deliver_doses`' own unknown name: a reward the bounds never named, refused before anything is charged rather than raising a bare `KeyError` mid-trial | §4 |
| `is in …, and a kiosk reward is a whole number of doses` | A reward in mL reaching the dose path, which would multiply a volume by a dose's volume | kiosk design §5.9 item 12 |
| `came from a table built with no dose calibration` | **A kiosk reward with no count of doses**: an entry of a table built with no calibration, in mL, reaching the dose path. A dose past the animal's ceiling, which this file refused as `past its maximum of` until the reward structure's Task 6, is now refused by `Bounds.check_amount` in doses (`every amount is capped before delivery`, above), on the entry the lane's table pays | the reward structure design §16 item 5 (the PI, 2026-12-19) |
| `so its table was built at another calibration` | **A table built at another calibration than the pump's**: its `ml` is not its doses at this pump's volume of a dose, so the charge and the pump would disagree | the reward structure design §16 item 5 (the PI, 2026-12-19) |
| `and a count of doses is a whole number` | A part of a dose, which the pump cannot give: a fractional count would be charged as a volume nobody delivered | kiosk design §5.9 item 12 |
| `doses are numbered from 1` | A dose number that is not one, so "counted once" could be dodged by a number no other dose could collide with | kiosk design §5.5 |
| `a dose of no volume is a calibration nobody measured` | A calibrated volume of zero would turn every dose into nothing and every daily figure into "nothing given" while the pump ran | kiosk design §5.4a |
| `is an animal ID or nobody, not` | An attribution naming something that is not an animal, which no animal's figures would ever count | kiosk design §5.5 |
| `'s attribution is refused:` | **An attribution that contradicts itself** — credited to an earner it was not received by, seen drunk with no drinker, unattributed though earned, staff-asserted naming nobody — so each side of a dose can be summed without a second reading of what it means | kiosk design §5.5, §5.9 items 6, 8 and 10 |
| `is charged already, and a dose is charged once` | **A dose counted twice**, charged a second time under its number | kiosk design §5.5 ("no dose is counted twice") |
| `is attributed only once it is charged` | Water received that was never charged: a drinker's figure the pump's commanded total cannot account for | kiosk design §5.5 |
| `is marked as the pump's only once it is charged` | A pump fault marked on a dose that was never charged, which no figure holds: received water could not be kept from it | the PI, 2026-12-11 ("Don't count it"); kiosk design §5.5 |
| `is attributed already, and a dose is counted once` | **A dose received twice**, by two drinkers or by one twice | kiosk design §5.5 |
| `cannot move who earned it` | Who earned a dose is fixed when it is charged, before the pump runs; an attribution moving it would let one dose be earned by two animals | kiosk design §5.5 |
| `a manual press of … doses is past its cap of` | **A manual press given past its cap**, or trimmed to it: `Ledger.give` holds the press to the cap it is required to be given, before anything is charged or pumped, so no caller gives one uncapped | the PI, 2026-12-06, asked in the UI: "Animal's reward limit" |
| `per-trial reward limit caps a manual press` | **A manual press with nothing to cap it**: no lane of the kiosk holds a `reward_correct` in doses, so no animal's limit is known, and a press bounded only by its own setting is refused | the PI, 2026-12-06, asked in the UI: "Animal's reward limit" |
| `'s per-trial reward limit of` | **A manual press past the limit of the animal at the spout**, or, with nobody seen or the camera unsure, of the smallest lane's: its `reward_correct` maximum in doses, which a rig's press stays within as one delivery of it | the PI, 2026-12-06, asked in the UI: "Animal's reward limit"; `taskd.Session._manual_reward` |

**Sixty-three refusals. Two rows are the §5.2c guards** — `is not a real number` and
`cannot be negative`, which every numeric entry point reaches — **and sixty-one are
structural** (seventeen of them the kiosk's doses: thirteen added with the kiosk plan's Task 11 on
2026-12-06, and three with its manual press's cap the same day; then, with the reward
structure's plan's Task 6 on 2026-12-20, one of the thirteen, `past its maximum of`, replaced by
`check_amount`'s row and two added for the table's doses; four the reward structure's sizes,
added with its plan's Task 4 on 2026-12-20; two the reward's route through the trial's
table, added with its Task 6; and two the pumps' word on whether they have poured, added with its
Task 12 on 2026-12-20). (This said fifty-three when the table
already had fifty-four rows.) (This said "nine of them are the two guards"; that figure counted neither rows
nor `raise` sites and could not be reproduced from either, so it is replaced with two that
`tests/test_welfare.py` checks.) Every message is kept verbatim in the code — they are what an
operator reads — and this table is the index into why each exists.

### 5.2b One fluid budget across rig and kiosk

**Kiosk fluid counts toward the same daily figure as rig work** (PI, 2026-08-31)
[@calapai2017cagebased]. Neither
deployment can see the other's record, so a shared total has to live somewhere neither owns.

> **Corrected 2026-09-19.** The reason given here was "the kiosk has no sync box at all",
> and the kiosk now gets a reduced one (S13 §2). **The conclusion is unaffected** — a sync
> module gives the kiosk a local timebase, not sight of the rig's records — but the reason
> was load-bearing for a reader, so it is replaced rather than left to be believed.

**wl-works holds the ledger and pushes the day's already-delivered total in `prepare-session`.**
It is the ELN, it already keys on subject and session, and the network topology permits a push in
but no pull out. Each deployment then reports `floor − already_delivered_today − earned_here` as
the amount still to supplement, and its own finished total reaches wl-works by the normal path.
(Written as `ceiling − already_delivered_today` before the 2026-09-06 correction.)

> **Superseded 2026-10-11 by wl.works** (noted 2026-10-31). wl.works withdrew `prepare-session` and sends a rig
> no action and no data, so the figure is read, not pushed: the rig's own page, signed in through wl.works, reads
> it at the session's open from wl.works' rig read (its stage 10c-1, designed, not built), as the envelope
> `value_ml`, `as_of`, `sources_included`, `complete` (in the field `water_received_today_ml` since 2026-10-19),
> `value_ml` counting every water entry of the animal's lab day, rig, kiosk and home cage. Nobody signed in, or
> wl.works or the network down: nothing arrives (wl.works' lab-host spec,
> `docs/superpowers/specs/2026-10-11-what-wl-works-gives-a-lab-host-and-a-workstation-design.md` in wl-works, §2.2
> to §2.4). That design names this read for a rig's signed-in page only; how a cage-side kiosk would learn the
> figure is not designed there (backlog XC-438). Until the read is built and the page calls it, the figure is what a
> person enters at the open, or unknown. Backlog XC-100.

- **A start-time figure is sufficient**, because an animal cannot be in the chair and at the cage
  kiosk simultaneously — the deployments are sequential, so the one that starts second gets a
  current number.
- ~~**The fail-closed rule of §5.2 now bites more often.**~~ **Reversed 2026-09-06 with §5.2
  item 3.** A deployment that cannot learn the day's prior total cannot report what to
  supplement; it still pays the animal. Cage-side, where the ELN link is the only source, that
  is the difference between an unreportable day and an unrewarded one.
- Added to the wl-works handover as a field on `prepare-session`. *(Withdrawn by wl.works 2026-10-11 with
  `prepare-session`; the rig read carries it, the note above.)*

### 5.3 Tokens

Token state is session-scoped cross-trial state (S1 §5.6), recorded in every per-trial snapshot
and in the event stream. Conversion to fluid is bounded config, so a token economy cannot exceed
a *per-delivery* reward ceiling by accumulating past it. (There is no daily fluid ceiling to
exceed — see the correction at the head of this file.)

**Finding, 2026-09-20: none of that exists, and the PI's zero-reward reason is what surfaced
it.** Recorded here as a finding rather than as work, and **not designed** — it is a task-layer
gap, for a task-layer session. Read from source the same day:

- `task.py`'s action vocabulary is `Show`, `Hide`, `Update`, `Score`, `Custom`, `Mark`,
  `Reward`. **`Reward` means fluid**: it names an entry in the bounded config and reaches
  `welfare.Rig.reward` → `Welfare.deliver` → the pump.
- S1 §2.3 lists `Token(+1 / -1)` and `SetPersistent(...)` in the vocabulary. **Neither is
  implemented**, and no cross-trial persistent state exists anywhere in `wl_xcon` —
  `grep -rn "Token\|SetPersistent\|persistent" wl_xcon/` returns nothing.
- So a trial that has a reward period and pays a **token** rather than fluid (§5.2c, the PI's
  own description) cannot be expressed. The paragraph above describes a conversion bound for a
  mechanism that has no representation to bound.

**What is missing, stated so a task-layer session can scope it without re-deriving it:**

1. **A persistent count** that survives across trials within a session, is declared the way a
   parameter is, and appears in every per-trial snapshot — otherwise a token balance is exactly
   the "pointer to the config" failure §3.3 exists to prevent, one level up.
2. **A conversion rule**: when a balance becomes fluid, who triggers it, and how it passes
   through `welfare.deliver` so the day's accounting sees it. It must be *one* route to the
   pump; a second would make `Rig` stop being the one-file answer to "can anything deliver
   reward without the accounting seeing it".
3. **What the recording sees when a token is paid rather than fluid.** A `Reward` action today
   produces a commanded volume and, on a rig, a delivered-line pulse the sync box captures. A
   token produces neither, so a trial that paid one is indistinguishable in the record from a
   trial that paid nothing — which is the question S2 and `wl-preproc` would have to answer,
   and it is an event-code question before it is a schema one.

**This is not a welfare-path defect and nothing here is blocked on it.** Zero-volume reward is
already correct, already allowed and already visible (§5.2c); what is missing is a vocabulary
for the thing the zero *means*.

*Since 2026-12-20 (the reward structure plan's Task 14): the vocabulary exists.* A task declares its
tokens (`task.Tokens`: gains and losses by outcome or condition, the maximum balance, debt, the
triggers, the exchange size and the row's look), and `Token(count, name)` and `Exchange()` are
actions, each checked at load. The bank, the exchange through the size table, the record and the
codes are the plan's Tasks 15 to 18; the design is
[the token economy design](2026-12-19-token-economy-design.md), approved by the PI on 2026-12-19.

*Since 2026-12-20 (the plan's Task 15): the persistent count exists, for one run of a task.* Each run
of a task declaring tokens keeps a bank (`tokens.Bank`), zero as the run starts: `welfare.Rig.token`
passes a `Token`'s count to it on its frame, **moving no fluid**, and the task's outcome and condition
rules change it at the trial's end. Every change is a row, a gain past the maximum balance or a loss
past zero without debt recorded `refused`, and every trial line carries the balance at its start and
end and its changes with their frames (item 1 above, answered for a run rather than a session: the
bank lives for one run, the design's §5). Tokens left as a run ends are lost (`lost_at_end`, on the
end row), no fluid paid for them (item T5); a balance at or below zero for the set trials is a warning
(item T7). The conversion rule (item 2) is the exchange, Task 16; the codes (item 3), Task 18.

*Since 2026-12-20 (the plan's Task 16): the conversion rule exists (item 2 above), on the one route to
the pump.* An exchange pays the trial size table's entry for the balance (`sizes.Table.exchange`,
capped at the exchange size's maximum and in whole doses, spending only the tokens it paid for)
through `welfare.Rig.exchange` and `Welfare.deliver` -- or a kiosk lane's `Kiosk.charge` -- so the
day's accounting sees it as any reward, and `Rig` stays the one-file answer. It is triggered every N
completed trials and at a block's end, at the boundary before the triggering trial's line, which
holds it; the bank's row is written and synced before the reward is commanded, so a stop between
them leaves the tokens spent and the fluid charged once, and a run that goes on after its process
stopped restores its balance from the record rather than starting at zero (items T1, T3 and T6).

*Since 2026-12-20 (the plan's Task 17): a person gives, takes and pays out tokens.* A hand token
(item T4) changes the bank at the next trial boundary, recorded with who, and moves no fluid; between
runs it waits for the next run. A run's end in a `wlx taskd` session holds what is left rather than
losing it at once (item T5 deferred, the PI's ruling of 2026-12-20): **a block or run ended early, by a
person's stop or a welfare limit, pays no exchange by itself**, and a person may click *pay out held
tokens*, one exchange of the whole balance through the last trial's size table, checked against the
animal's limits and charged by `Welfare.deliver` as every exchange, its refusal shown and recorded.
`exchange.pay_out` refuses it, nothing spent, charged or given, at a balance of zero or below ("a
pay-out exchanges the tokens held, and the balance is …, so there is nothing to pay"), with no table
entry for the balance ("… has no exchange entry in the last trial's table, so nothing is paid out")
and past the size's maximum (`bounds.check_amount`'s own sentence); `exchange.py` joins §5.2d's
files when it is listed whole (the plan's Task 20). The
tokens not paid out are lost when the next run starts or the session ends.

*Since 2026-12-20 (the plan's Task 18): tokens held survive a restart between runs* (XC-823). A run's
end row records, beside the tokens held, the exchange entry the last trial's size table gave each
balance up to that count, so a session resumed after its process stopped between runs holds them again,
less any pay-out after the run: a person's *pay out held tokens* pays through the recorded entry, checked
again against the animal's limits and charged by `Welfare.deliver` as every exchange, and tokens not paid
out are lost, recorded, when the next run starts or the session closes. Before this a restart dropped
them without a record. A token task is refused at load until wl-xtasks allocates the four token codes.

---

## 6. Restart and resume

| Question | Answer |
|---|---|
| Is the log lost? | No — streamed |
| Is fluid lost? | No — reconstructed from the delivered line; the session pays on regardless (§5.2 item 3). *(Corrected 2026-10-18, the PI, §5.1: the delivered line is a count of reward commands, so what it reconstructs is fluid commanded, hand rewards included, not fluid received; what was received is checked by a reservoir reading at session start and end, XC-389.)* |
| Is the duration clock lost? | **Yes, and by ruling rather than by omission** (PI, 2026-09-20, closing open item 8). The out-of-cage marks are operator-entered and get no event code, so a restart cannot reconstruct them and a person re-supplies the departure — by typing the same clock time they typed the first time, which is exactly as good as the original |
| Does the session resume? | The session **continues**; block and trial indices carry forward from the record |
| Does calibration survive? | The gaze mapping is reloaded by version; if the optics moved, it does not (S5 §6) |
| Is it recorded? | A restart is a discontinuity, event-coded like any other |

**A restart is never silent.** The console shows it, the record carries it, and the session
summary reports it.

**Built by XC-026 (2026-10-01; [its spec](2026-10-01-xc026-resume-design.md)), for a `wlx taskd`
session.** A session whose process stopped before its animal's return is resumed from the page,
*resume session* beside *end session…* (the PI, 2026-10-01: "Resume or end"): the same session
and folder, between runs (or waiting for its return, when End session was pressed before its
process stopped: the PI, 2026-10-01, "Bring it back waiting"), its next run numbered on and every block and trial number carried
forward from the record (`trial_starts.jsonl`), so one recording never repeats a number. **The
departure is read from the record, not retyped** (the PI, 2026-10-01: "Take it silently"): the
`departure` row in `welfare_notes.jsonl`, which did not exist when the duration clock's answer
above was ruled on 2026-09-20, so that answer no longer holds for a `wlx taskd` session. The
fluid so far is the sum of each trial line's `fluid_ml` and each hand reward's `ml` — commanded
figures, since the delivered line is reconciled nowhere yet (XC-026 spec §8a) — and a record
that cannot give it is not resumed, never taken as zero. The restart is recorded as a `session
resumed` row and strobed as the provisional 4137 `SESSION_RESUMED`; the console shows a banner
and the summary says when. `wlx run` does not resume (XC-026 spec §9).

---

## 7. Welfare-critical modules

Listed here so review has a target (CLAUDE.md). Kept small deliberately:

1. The bounded-config loader and its ceiling enforcement.
2. Reward scheduling and delivery.
3. Fluid, session-duration and token accounting, including §5.2's reconstruction and refusal —
   and §5.2 item 4's `Deployment` declaration, which decides whether a duration limit applies
   at all.
4. Stimulation gating, bounds and delivery counting.

Everything else may change without a welfare review. These four may not.

---

## 8. Open items

| # | Item | Blocks |
|---|---|---|
| 1 | ~~Arbitration rule between console and control-API writers (§3.3)~~ **Answered 2026-09-19 (PI):** *"anybody connecting to the session should be able to access features full access."* There is no write lock, so there is nothing to arbitrate: both are ordinary writers and `bounds` is the welfare boundary; presence, a live change feed and staged changes visible to everyone replace the lock, and last-write-wins within an ITI, both writes recorded with their actors and the resolution shown (S9a §8; S9 §10 item 1). This overturns the soft lock §3.3 proposes and M0-REVIEW §4's "until it takes the write lock" | — |
| 2 | ~~Whether the sync box's delivered-line record is readable by us live, or only at session end~~ **Answered 2026-10-18 by `wl-sync`** ([its answers](../../pending-wl-sync-amendments.md#answered-2026-10-18--wl-syncs-reply-at-9e60ed6), XC-091): on the box itself any process can read the open segment while it is written, new records appearing once per write loop; **from another host nothing makes it readable, live or at session end**, and a task-PC read needs the same reader as XC-087. The box has no session end (it records all day), a restart splits the record into segments on separate clocks, and an edge lost to a buffer overflow is not marked in the file. Today the box does not record the real line at all: it runs only with `--fake` until its RP1 backend is wired into its run loop. **wl-sync also states that the line records what the reward driver was told, not fluid delivered**: an unpowered driver, an empty reservoir or a blocked line still records as delivered. This row records the answer only; §5.1 is unchanged *(until 2026-10-18, when the PI corrected it: the line is a count of reward commands, and what the animal received is checked by a reservoir reading, XC-389)*. Remaining: reading the record, XC-384 | §5.1's "continuously" — **less urgent since 2026-09-06**: with a floor rather than a ceiling nothing in-session depends on it, and session-end is enough to compute a supplement |
| 6 | ~~**Is a runaway-fluid fault limit wanted?**~~ **Answered 2026-09-19 (PI): yes, and it is `reward_correct`'s maximum.** Set to **10 mL** — far above any dose, so what it refuses is software delivering litres, not an animal earning a ration. `Ceiling` therefore no longer means "a protocol figure" at every entry: `bounds.Ceiling` names the two kinds, and a bounded config states at each entry which it is — `tasks/reference_bounds.py` labels `reward_correct` a fault bound and `out_of_cage` a protocol figure. The *value* beside it stays a placeholder until there are animals | ✔ |
| 7 | ~~**There is no session-length maximum**~~ **Done 2026-09-19.** `max_trials` is gone — from `welfare`, from `must_stop`, from `tasks/reference_bounds.py` and from every document that said two ceilings end a session. Per-condition targets were always `scheduler`'s (`Counts`, `owed()`, `upcoming()`), which the console renders as *still needed by condition*. The clock question that blocked it is answered in the same change: `welfare.must_stop` reads **out-of-cage time** against an eight-hour ceiling (the PI corrected the twelve recorded here on 2026-10-01), and chair time is recorded and bounds nothing. See §5.2 item 4 | ✔ |
| 8 | ~~**The out-of-cage marks have no event code** (§5.2 item 4). The clock that now bounds a session has no hardware record, so a restart cannot reconstruct it — the gap `HEAD_FIXED` closed for chair time. Two codes in 4096–32767 would close it; allocation is S2's and `wl-preproc`'s under ADR-0007~~ **Answered 2026-09-20 (PI): no codes.** The marks are **operator-entered rather than measured**, so a hardware timestamp would add precision to a number that never had it; our own log and the session directory already carry them. The consequence he accepted: a restart re-asks a person for the departure time (§6). No longer an ask on S2 or `wl-preproc` | ✔ |
| 3 | ~~Default re-queue policy~~ **Answered: fixation break re-queued at end of block, wrong choice not, overridable per block** -- **re-answered by the engine spec §16 (the PI, 2026-10-07, 2026-10-11 and 2026-10-12), built by engine build C2a: a repeat goes to a random slot within the next k trials, never the very next; a wrong choice is still not re-queued (drumming, a training aid, brings it back until right)** | — |
| 4 | ~~Session duration from first reward or first trial~~ ~~**Answered: chair time, from head-fixation.**~~ **Re-answered 2026-09-19: out of cage to back in cage**, eight hours since the PI's correction of 2026-10-01, twelve before it (§5.2 item 4). Remaining: whether a hardware head-fix signal is ever worth adding beside the console action — still open, and now about a *recorded* quantity rather than a bounding one | welfare review |
| 5 | Who plans blocks when wl.works is unreachable | S3 §7's quarantine risk |
| 9 | **A token that accumulates across trials and later converts to fluid has no representation** (new, 2026-09-20). The PI's reason for allowing zero reward — *"they may get an on-screen token reward that eventually becomes a real reward"* — describes a designed trial outcome the task vocabulary cannot express: `task.Reward` means fluid, and S1 §2.3's `Token`/`SetPersistent` are specified and unimplemented. Three things are missing — a persistent count, a conversion rule, and what the recording sees when a token rather than fluid is paid. §5.3 has the detail. **Deliberately not designed here**; it is S1's vocabulary and S2's codes before it is S8's accounting | S1 §10 item 3; a task-layer session |
