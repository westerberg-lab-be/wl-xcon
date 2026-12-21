# The reward structure: named sizes, jackpots and task-defined amounts (XC-451)

- **Date:** 2026-12-19, the lab's day (local Eastern). The brainstorm notes are headed 2026-12-20, the session's UTC date; every decision here is dated by the lab's day.
- **Asked for by:** the PI, 2026-11-06, when engine build C3 found a condition's value was a way around its refusal of a
  reward size: "Allow within the bounds ... Plan a reward-by-condition feature now. It changes reward code, so it
  comes back to you for welfare review before it's built" (backlog XC-451).
- **Decided:** in conversation with the PI on 2026-12-19. The notes are
  `.superpowers/reward-by-condition/brainstorm-notes.md` (git-ignored); the background, written 2026-11-07, is
  `context.md` beside them. Each decision below is marked **PI** (his, with his words where the notes keep them) or
  **[call]** (taken by the session and open to his review).
- **Branch:** `reward-structure-design`, off `kiosk-design` (`8fac633c`). This document changes no code.
- **Status:** a design for review. **Its welfare items (§16) go to the PI for review before anything is built.**

## For the PI's welfare review

**Approved by the PI, 2026-12-19, in the session's question dialog:** items 1–5, 7–9 and 12 "Approve all"; items 6,
10 and 11 join the welfare list ("Add all three"); item 13 "Leave them off"; tokens T1–T9 "Approve all", hand tokens
(T4) off the list. This approves the design; each piece of welfare-listed code still comes back to the PI before merge.

One list for this design and [the token design](2026-12-19-token-economy-design.md), which pays through it. Nothing on
it is built until you approve it. "Listed" means the code is already held to the welfare check; "proposed" means it
would join the list on your yes. The details are in §16 here and §12 of the token design.

**Reward sizes**

1. **Tasks may now write exact amounts in mL**, reversing "a task cannot name a magnitude"; it is safe enough because
   every amount is still held under the maximum a person set for that animal, capped with a loud warning, labeled
   "set by the task" everywhere, and recorded with the amount asked.
2. **`bounds.py` (listed) gains one capping rule, one delivery check and one way to add a size**; one copy of the cap
   means the screen, the hand reward and the pump cannot disagree.
3. **The pump's charge (`Welfare.deliver`, listed) takes the amount from the trial's table and checks it again**
   against the maximum; a wrong table is refused with nothing given, so the check holds even if the table is wrong.
4. **`Rig.reward` (listed) pays only a size in the trial's table**; a name not in it is refused with nothing charged.
5. **The kiosk's dose path (`deliver_doses`, `Kiosk.charge`, listed) takes whole doses from the same table** and keeps
   its own check against the maximum, as today.
6. **A new `sizes.py` (proposed) computes every size a trial can pay**, capped, rounded down to whole doses and at most
   15 doses; the rules only pick a name from it, so a wrong rule pays the wrong size but never too much.
7. **`Session.set` (listed) accepts multiples, rule settings, form, delay and task amounts between trials**, each
   checked as it is offered, and a task amount above the maximum refused while the person is looking.
8. **The hand reward (listed) may give any size the session uses**, `reward_correct` by default, each at its capped
   amount and recorded by name.
9. **The limits loader (`cli._load_bounds`, listed) also reads the sizes people added**, refusing a duplicate or a
   damaged row rather than guessing.
10. **The ask for a missing size (proposed)**: any signed-in person enters its value and maximum, recorded by name,
    with a warning above 10 mL; a run cannot start until it is answered.
11. **The wait for the pour (proposed)**: no trial starts until the last reward has finished, so the pump's 15-dose
    queue starts every trial empty; a pump that never finishes pauses the session.
12. **The Rust engine's reward module (listed when built) gains form, pulses, gap and delay**, and its runaway guard
    is unchanged.
13. **Two functions apply these settings but are not listed** (`_apply_staged`, `Session.resume`); recommended to
    leave them off, since the checks they rely on are in listed code. Do you agree?

**Tokens**

- T1. **The exchange, tokens into fluid (proposed)**: it pays a size from the table, capped, and spends only the
  tokens it paid for, so saving up can never pay more than one delivery's maximum.
- T2. **The exchange amounts in the trial's table** (in `sizes.py`, item 6): one capped entry per balance the trial can
  reach, so nothing is computed in a frame.
- T3. **The exchange between trials (proposed)**: paid through the same charge, counted in that trial's fluid before
  its line is written, so a restart counts it once.
- T4. **Hand tokens**: a person gives or takes tokens at the next boundary, recorded by name; it moves no fluid itself,
  so it is recommended off the list.
- T5. **Tokens lost at a run's end** (a new task, or the session's end): a row, no fluid; the daily floor covers what
  was not paid.
- T6. **A restart restores the run's balance from the record** and never pays an exchange twice, because its tokens are
  spent in the record before its first dose.
- T7. **Debt, where a task allows it**: the console shows the balance and warns when it has stayed at or below zero
  for a number of trials you set; the daily floor covers the fluid.
- T8. **The Rust engine keeps the balance in a trial** and pays an exchange by its index in the table, under item 12.
- T9. **The maximum balance becomes a task setting, not an animal limit**, because the fluid is bounded per exchange
  (T1); this revises S8 §4 and REW-10.

## 1. Intent, and why

Today a task names *which* reward a trial pays, never *how much*. `task.Reward` takes the name of an entry in the
animal's limits (the bounded config) and refuses a number (`wl_xcon/task.py`, `class Reward`). The amount is that
entry's current value, read in one place: `welfare.Welfare.deliver` calls `self.bounds.value(ref)`
(`wl_xcon/welfare.py`, `Welfare.deliver`). A console may move the value up to the entry's maximum, and the change
applies at the next trial boundary (`taskd.Session.set`, then `Session._apply_staged`). Every reference task pays
`reward_correct` and nothing else. Engine build C3 refuses, at load, any condition, factor, draw or staircase that
would give a reward size (`wl_xcon/check.py`, the `BOUNDED` refusals), because delivery reads the bounds and the trial
line would otherwise record a dose no trial was given.

That is safe and too narrow. A reward-magnitude experiment needs a big-reward condition. Training wants a jackpot now
and then. A task that relates neural activity to the physical amount of fluid needs exact amounts that do not move
with each animal's usual size. The PI's words: **"there should also be a jackpot, i think we want a degree of
flexibility in reward structure that depends mainly on the task"**, and **"a task can dictate how much precisely.
some tasks may look at physical reward amount and how that relates to neural activity. it should be clear if a task
using animal-specific standards or task-defined standards."**

This design gives tasks that flexibility while keeping three things true:

1. Every amount that reaches the pump is under a maximum that a person set for that animal.
2. The record says what was paid, what the task asked for if it was capped, which size it was, and why that size.
3. Anyone looking at a session can tell whether its sizes are the animal's or the task's.

## 2. Goals, non-goals and anti-goals

**Goals**

- A task can pay more than one named size: independent sizes, each with its own amount and maximum, and linked sizes,
  a base times a multiple (decision 1).
- A task chooses which size a trial pays by any rule: by condition, by chance (a jackpot), by streak, or by schedule
  (decisions 5 and 6).
- A task can state exact amounts of its own (task-defined sizes), labeled as such everywhere (decision 7).
- A task can state the delivery form (one pour, or pulses with a gap) and a delay before the reward (decision 8).
- A person can give a hand reward of any size the session uses (decision 9).
- Every number a task gives is a console setting a person can change between trials (the PI's rule of 2026-11-07,
  "everything adjustable in the console").

**Non-goals**

- Tokens (XC-289). This design is built so that tokens can reuse its size table (§15), but it does not design them.
- A per-day fluid ceiling. Fluid has a floor and no ceiling (REW-01); nothing here refuses a reward on the day's total.
- The manual reward *during* a trial (XC-157). It stays its own item.
- The reservoir reading (XC-389).

**Anti-goals** (things this design must not let happen)

- A task file setting an amount that reaches the pump above the animal's person-set maximum.
- An amount in `params` or anywhere in the record that differs from what was commanded (the misreport C3 closed).
- A reward size that moves under a running trial.
- A hand reward or a live change that is blocked when a person lowers a size for welfare reasons.
- A session whose label says "the animal's sizes" while it paid task amounts, or the reverse.
- A pulsed reward that can overflow the pump's queue and lose doses without a word.

## 3. Constraints

- **Welfare-critical code requires human review** (CLAUDE.md). The listed code is held to
  `tests/welfare_manifest.json`; every change to a listed item needs the PI's named approval before merge.
- **The welfare list grows only on the PI's yes.** This design proposes new items; it does not list them.
- **Fluid has a floor, not a ceiling** (REW-01). A delivery is never refused on the day's volume.
- **A bounded change is validated when offered and applied at the next trial boundary; presets, revert and carried
  values never carry it** (REW-11).
- **Warnings over refusals** (the PI, 2026-10-11): refuse only what cannot work; warn, with the reason, for the rest.
- **No timing claim without a measurement.** No figure in this document is a measured time. Where the pump's pace
  matters, it is named as wl-juicer's design figure and left unmeasured.
- **The Rust trial engine is approved and being built** (ADR-0015 and its design, on the `rust-engine-design` branch,
  approved 2026-12-19). It says "Python pre-computes every screen, window, code and reward size at the boundary": the
  engine gets a table of approved sizes, each as mL and whole doses, and sends only those by index (its §5.7 item 1).
  This design keeps that shape, so it works on the Python loop now and on the engine later.
- **Every reward is whole doses of the pump.** The kiosk holds this today (`kiosk._doses`, `Welfare.deliver_doses`;
  the PI, 2026-12-06, item 12), and the Rust design extends it to the chair rig (its §5.7 item 1). The pump,
  wl-juicer, queues at most 15 doses: its dose queue is a 4-bit counter, "depth 15" (wl-juicer
  `hardware/gen/gen_juicer_sequencer.py` and `fiber_links.py` `MAX_OUTSTANDING = 15`, read at `d0b9144`,
  2026-12-19); `bridge.QUEUE = 15` holds the same figure.
- **XC-342 must be fixed first.** Two `Reward`s compare equal whatever they name, because `Reward` inherits `Action`'s
  field-less dataclass equality. Today nothing compares two; with several sizes, a factorial crossing, a "looks the
  same" check or a content hash could not tell `reward_correct` from `reward_big`.

## 4. Approaches considered, and the PI's choice

| Question | Options | Chosen |
|---|---|---|
| Independent or linked sizes? | Independent named sizes only; linked only (a base and multiples); both | **Both, chosen by the task** (PI: "Depends on the task") |
| Who sets a multiple? | Fixed in the task file; a console setting | **A console setting**, the task giving its default [call, under the PI's "everything adjustable in the console"] |
| A linked size over its maximum when the base moves | Refuse the base change; scale everything down; allow it and cap that size | **Allow the base change, cap that size at its maximum, warn** (PI: "Allow, cap big at its max") |
| A size the animal's limits lack | Refuse the run; use a default; ask a person | **The console asks a person** for its starting size and maximum before the session starts; saved with who and when; asked once (PI) |
| Jackpots and other rules | Condition only; a fixed menu; any rule | **Any rule**: condition, chance, streak, schedule, and "plus more" (PI). A jackpot is one more named size |
| Can a task state exact amounts? | Never (S1 §2.3); yes, labeled | **Yes, labeled** as task-defined (PI) |
| A task-defined amount over the maximum | Refuse; cap quietly; cap and warn loudly | **Cap it, warn loudly**, on screen and in every affected trial's record (PI) |
| Changing a task-defined amount mid-session | Not allowed; allowed and marked | **Adjustable, marked as changed** from that trial on (PI) |
| Delivery form and delay | Fixed by the rig; set by the task | **The task may set one pour or pulses, the gap, and a delay** (PI) |
| A pulsed reward and the maximum | Each pulse against the maximum; the total | **The total** [call] |
| Hand reward size | `reward_correct` only (REW-13); any size | **The usual size by default, any other named size the session uses one tap away**, each within its maximum, recorded with its name (PI) |
| When the next trial starts | When the queue has room; when the pump has finished | **When the pump has finished pouring** [call] |

The smallest design (the 2026-11-07 background's §2: a second named entry, `reward_big`, chosen through a condition's
structure, with no welfare-listed code changed) was the starting point. The PI's decisions go beyond it in three ways
that do need welfare-listed changes: linked sizes computed from a base, amounts written in the task file, and delivery
form and delay.

## 5. The two labeled kinds

A task declares one kind for all its sizes [call: one kind per task, so the label is never mixed]:

- **The animal's sizes.** Each named size's amount and maximum come from the animal's limits
  (`subjects/<animal>/bounds.py`, plus sizes people added, §8). An independent size pays its entry's value; a linked
  size pays its base's value times its multiple (§7). This is today's behavior widened, and the default: a task that
  declares nothing is the animal's sizes, paying `reward_correct`, so every existing task loads unchanged.
- **Task-defined sizes.** The task states each size's amount in mL in one declared table in its file. Each amount is
  still held under the animal's person-set maximum for a size of the same name (§9).

**Where the label shows** (PI: "label in task file, console start page, session header, every trial record"):

1. **The task file:** the kind is a required field of the task's reward declaration, written as a word
   (`"animal"` or `"task"`), never inferred.
2. **The console's start page**, before a run starts: "Reward sizes: the animal's (from `<animal>`'s limits)" or
   "Reward sizes: set by the task", with each size, its amount, its maximum, and any cap.
3. **The session header**, all session long, beside the fluid figures. Once a task-defined amount has been changed it
   reads "set by the task, changed from trial N" (§9).
4. **Every trial line** (`reward_sizes: "animal" | "task"`), and the run's start row in the record.

## 6. Named sizes and the rules that choose them

**A named size** is a name, a kind, an amount, a maximum, a delivery form and a delay. The task declares its sizes
and which one is its **default size**, the one a trial pays when no rule picks another. The structure's `Reward`
actions still name a size by name; `Reward` still refuses a number.

**The trial's size.** A rule picks the trial's size; the pick replaces every `Reward` in that trial that names the
task's default size. A `Reward` naming another size pays that size always (for example a small reward on fixation
that no jackpot should touch) [call].

**The rules** (PI: "the task picks WHICH named size a trial pays by any rule (condition, chance e.g. 1-in-20 jackpot,
streak, schedule)"). The task lists them in order; the first that applies picks the size; none applying leaves the
default [call]:

| Rule | What it does | Its console settings (task gives each default) |
|---|---|---|
| **By condition** | A condition names the size its trials pay | none beyond the condition's own |
| **By chance** (a jackpot) | A trial pays the size with probability 1 in N | N, a whole number, 1 or more |
| **By streak** | A trial pays the size after K paid trials in a row | K, a whole number, 1 or more |
| **By schedule** | The task's schedule picks the trial: every Nth paid trial, a timed schedule (every T seconds of the run, the next paid trial after it), or a list per block naming which trials pay it | N, T, or the list |

- **A schedule is the task's rule** [call]: the engine supports all three kinds above, and a task names which it uses.
  A timed schedule's T is a duration (finite, not negative); a list names trials by their place in the block.
- **A streak counts what the task's counting table counts** [call], so it matches the rig's bar: what breaks it is
  what the counting table counts wrong (aborts and no-responses among them, the PI's rule of 2026-12-07).

- **The pick is made at the trial boundary**, before the trial starts, so the trial's size table (§10) is fixed for
  the whole trial, as the Rust engine's form needs. A chance is drawn from the run's seeded generator, so a run can
  be replayed. A pick that the trial's outcome never uses (a jackpot drawn for a trial that ends wrong) pays nothing.
- **"Why" is recorded with every reward**: `condition <name>`, `chance 1 in N`, `streak of K`, `schedule every N`,
  `schedule every T s`, `schedule list`, `default`, `named` (a `Reward` naming its size directly) or `hand`.
- **A condition names a size, never a number.** The C3 refusal of a condition, factor, draw or staircase giving a
  reward size stays: a condition's choice is a size's name, which `check.py` resolves against the task's declared
  sizes. A rule's settings (N, K, T) are numbers, but they choose *which* size, so each payment stays under its own
  maximum (REW-12's principle, widened).
- **The rule's settings are reward settings** [call]: changed by a person between trials like a bounded setting,
  recorded in `parameter_changes.jsonl`, and never drawn, factored, staircased, carried by a preset, reverted or handed
  back (REW-11 extended to them, because each changes how much fluid a session pays). *Revised 2026-12-21 (the PI's
  ruling R-D): a reward setting changed on the console carries to later runs of the same task only, kept by the task's
  content hash as a run's start row names it (`versions.task`); a different task starts from its own values, and a
  resume restores each task's.*
- **"Plus more."** New rules join the table by the same shape: a pick at the boundary, a "why", settings that are
  reward settings. A rule that would pick by a number the task computes in a trial is outside this shape and comes
  back to the PI.
- **An eased trial pays what its rule picks**, never more or less for the ease [call, from the 2026-11-07
  background's question 6, not asked]: help given for difficulty does not change the dose.

## 7. Linked sizes, and capping

A **linked size** is a base size times a multiple: `reward_big = reward_correct × 2`. It exists so that the contrast
holds when a person moves the base (PI: "a base plus fixed multiples, so the contrast holds when the base moves").

- **The multiple is a reward setting** [call]: the task gives its default; a person changes it between trials; each
  change is recorded. It is a finite number above zero (a multiple below 1 makes a small size).
- **The base is an independent size** in the animal's limits. A linked size cannot be the base of another [call], so
  there is no chain to follow.
- **A linked size has its own maximum** in the animal's limits. Its own value there is not used by this task; the
  start page says so.
- **Over its maximum, it is capped** (PI: "Allow, cap big at its max"). The base change is allowed; the linked size
  pays its maximum; a warning on the console's warnings list states the contrast actually paid: "reward_big is capped
  at its maximum, 0.60 mL: 1.7 times reward_correct, not the 2 times set." The worked example in the notes: base
  0.35, big 2× capped at 0.6 = 1.7×.
- **The trial record** holds the size's name, the amount paid, the amount uncapped and a capped flag [call], so
  analysis sees the real contrast (§13).
- **Lowering is never blocked.** A person lowering the base or the multiple is accepted at once (applied at the next
  boundary, as today).
- **Whole doses: round down, record exact** (PI, 2026-12-19: "Round down, record exact"). A linked amount is rarely a
  whole number of doses. It pays the whole doses below it, never above, so rounding can never pass the maximum. The
  record keeps the amount asked (`uncapped_ml`), the exact amount after any cap (`exact_ml`), and what was paid (`ml`,
  `doses`). The same rule applies to every
  computed amount: a capped amount, a task-defined amount, and a token exchange.

## 8. A size the animal's limits lack: asked of a person

A task may pay a size the animal's limits do not have (a new task's `reward_jackpot`, or a task-defined size whose
name has no maximum yet).

- **Asked before the run starts** (PI: "the console asks a person for its starting size and maximum before the session
  starts"). In a `wlx taskd` session the task is chosen per run, so the ask is an item in the run's start pre-flight;
  the run cannot start while a size it pays has no maximum. `preflight.gate`'s rule (fail blocks) is unchanged.
- **Saved to the animal's limits with who and when, and asked once** (PI). The animal's limits are a Python file
  (`subjects/<animal>/bounds.py`, ADR-0006), which software should not rewrite. [call] A size a person adds goes in a
  second file beside it, `subjects/<animal>/sizes_added.jsonl`, one row per size: name, starting value, maximum, unit,
  who, when, and the run it was asked for. `cli._load_bounds` reads both and refuses a name defined in both, and a
  row it cannot read, with a sentence naming the file and line. *Revised 2026-12-21 (the PI's ruling R-E): an added
  size is changed on the console, where it was added -- the start page offers each at the values in force, and a
  change writes a new row with who and when and the new values; the latest row for a name wins, and the history
  stays. The refusal of a name in both files stays. On a kiosk the page's form waits on XC-805.*
- **The answer is checked** like any limit: both numbers finite and not negative (`bounds._magnitude`), the starting
  value not past the maximum, the unit the animal's other reward entries use (mL on a rig, doses on a kiosk).
- **Who may answer, and how high: "Any signed-in person, warn high"** (PI, 2026-12-19). Anyone signed in may enter a
  new size's starting value and maximum, recorded as the `Actor` who entered it. A maximum above 10 mL per reward (the
  runaway bound of REW-03) is allowed with a warning saying so, which the person accepts before it is saved.

## 9. Task-defined amounts

- **One table in the task file** holds every task-defined size: a name, an amount in mL, a form and a delay. `Reward`
  still names a size and refuses a number; the amounts live only in that table, so a reviewer finds every number in
  one place.
- **Each amount is held under the animal's maximum** for the size of the same name [call]; a missing one is asked
  (§8). Checked at load and at every delivery (PI).
- **Over the maximum: cap it, warn loudly** (PI). At load, the start page shows the size in the warnings' color with
  "set by the task at 0.50 mL; this animal's maximum is 0.30 mL; it will pay 0.30 mL". The warning is accepted like
  any other before the run starts. Every trial that pays it records `capped: true` with the task's amount as
  `uncapped_ml`.
- **Adjustable mid-session, and marked** (PI). A person may change a task-defined amount between trials, through
  `Session.set` like a bounded value. From the first trial it applies to, the session is flagged as no longer running
  the task's exact amounts: the header says so, every later trial line carries `task_amounts_changed: true`, and the
  change has its row. The flag does not clear for the rest of the session, even if the amount is set back [call]. A
  person's value above the maximum is refused while they are still looking, as a bounded value is today [call]: the
  cap-and-warn rule is for the task file, which nobody is watching as it loads.
- **This reverses S1 §2.3** ("a task cannot express `Reward(ml=5.0)` at all"), S8 §4 ("A task cannot express a
  magnitude") and REW-02 ("a task never expresses a magnitude"). §16 item 1 states what replaces that guard.

## 10. Delivery form, delay, the total against the maximum, and the 15-dose queue

**The task may set, per size, a delivery form and a delay** (PI). Both are reward settings with the task's defaults,
changed between trials by a person.

- **One pour:** all the reward's doses, back to back, at the pump's own pace.
- **Pulses:** the reward's doses in P groups with a gap of G seconds between groups. Doses that P does not divide
  evenly go to the earlier groups [call], and the record lists each group.
- **Delay:** D seconds from the moment the trial earns the reward to its first dose. **"No top, warn past 10 s"**
  (PI, 2026-12-19): any finite delay that is not negative is allowed; one past 10 s is warned on the start page and
  on the console's warnings list when set.

**The total is checked against the maximum** [call]: a size's whole amount, not each pulse, is what is capped and
what `Welfare.deliver` charges, once, before the first dose.

**The queue can never overflow** [call]. Every dose, on the kiosk's bridge or on the chair rig's reward line, is one
place in wl-juicer's 15-dose queue. So:

- **One reward is at most 15 doses**, whatever its form. A size whose maximum is more than 15 doses at the session's
  calibration is refused at load with a sentence, as the kiosk already refuses one (`kiosk._doses`'s `most`); a
  computed amount (linked, or task-defined) above 15 doses is capped there and recorded as capped.
- **No trial starts until the pump has finished the last trial's rewards** (§12), so a trial begins with an empty
  queue.
- **Within one trial, the doses the trial can pay are counted before it starts**, the dearest way through its states,
  from the trial's own size table (the kiosk's `_most_paid`, widened to named sizes). On the kiosk, a trial that could
  pay more than the queue has room for is held as it is today. On the chair rig, the Rust engine's pacer holds the
  doses and hands them to the pump one at a time (its §5.7 item 4), so the queue holds what the pacer has sent and
  not yet poured.
- **The Rust engine's runaway guard is unchanged**: it counts rewards, not doses or pulses, up to the console's
  "most rewards in one trial" (1 to 50; REW-17 on the `rust-engine-design` branch). A pulsed reward is one reward.

**The trial's size table.** At each boundary, Python builds the table the trial pays from: for each size the trial can
pay, its name, kind, amount paid in mL and whole doses, amount uncapped, capped flag, form, groups, gap and delay, and
the rule's pick with its "why". This is the Rust engine's "table of approved sizes" (its §3, "Rewards"), with form and
delay added. On the Python loop it is what `Rig.reward` resolves a name through. Nothing outside the table can be
paid: a name not in it is refused, nothing charged.

**Form and delay need a pacer.** The Python loop commands a reward on the frame its edge is taken
(`run._emit`), with nothing that waits. [call] Until the Rust engine's pacer exists, a task whose sizes set pulses
or a delay is refused at load in a sentence naming the Rust engine, rather than paid as one pour while the record
says pulses. One pour with no delay runs on both loops.

## 11. Hand rewards

- **The button gives the usual size by default** (PI). "Usual" means `reward_correct`, from the animal's limits, as
  REW-13 has it, in every session; in a task-defined session the task's default size is one tap away [call].
- **Any other named size this session uses is one tap away** (PI): a short list beside the button, each with its name
  and current amount. "Uses" means the sizes in the tables of the session's runs so far [call]; between runs it is the
  sizes of the last run.
- **Each within its maximum** (PI), at the amount the size has now: an independent size's value, a linked size at its
  base times its multiple, capped, and a task-defined size at its current amount, capped.
- **Recorded with its name** (PI): the `controls.jsonl` row already has `entry` and `ml`; it gains `kind` (built as
  `size_kind`, §13), `uncapped_ml` and `capped`.
- **When a hand reward is given is unchanged** (`taskd.OUTSIDE_A_RUN`, paused and held during a run). *Revised
  2026-12-21 (the PI's ruling R-A, "Any time, except pump still pouring"; closes XC-808): during a run a press is
  given at the boundary it is drained at, paused or not and after a stop is decided -- a press during a trial at that
  trial's end, never in a frame (XC-157) -- and refused only while the session is paused because the pump has not
  finished pouring and the pump still owes a pour; the daily limits cap it as always.*
- **A kiosk's hand reward is unchanged** [call]: it names no animal, so it has no one animal's sizes to offer.

## 12. The next trial waits for the pour

[call] No trial starts until the pump has finished pouring every reward commanded so far: the delay, then every dose.
This is stricter than the kiosk's rule today, where a trial starts once the queue has room for the most it could pay.

- **Why:** a reward still pouring when the next trial's fixation point appears is part of the next trial's stimulus;
  and with an empty queue at every start, the queue count in §10 is a count of one trial's doses only.
- **How it is known:** on the chair rig, from the Rust engine's pacer (its last dose sent) and the pump's own pace for
  that dose; on the kiosk, from the bridge's count (protocol 1) and later the pump's witness line (wl-touchtrain's
  protocol 2, XC-746). Neither the pump's pace nor the bridge's count has been measured; the builder takes them from
  wl-juicer's design and leaves the wait's real length to a measurement (`tools/`, `docs/measurements/`).
- **A pump that does not finish** is a fault, not a wait forever. The wait has a bound, computed from the doses' design
  time and a margin the builder states. Past it, the session pauses with a warning saying the pump has not finished,
  and nothing more is commanded [call]. The bound's margin is a number the builder proposes and the PI approves (§16
  item 11).
- **The wait is recorded**: the trial line of the trial that waited carries how long it waited for the pour.

## 13. The trial record

**Every trial line gains** (and `params` never carries a size):

- `reward_sizes`: `"animal"` or `"task"`, the label (§5).
- `rewards`: one entry per reward paid in the trial, in order: `size` (its name), `kind`, `why` (§6), `ml` (paid),
  `uncapped_ml` (the amount asked, before any cap), `exact_ml` (after any cap, before rounding down to whole doses),
  `capped` (true or false), `doses`, `form`
  (`"pour"` or `"pulses"`), `groups` (doses per group), `gap_s`, `delay_s`, and `at` (when it was earned, on the
  session's wall clock).
- `task_amounts_changed`: true on every line from the first trial a person's change to a task-defined amount applied
  to; absent otherwise.
- `pour_wait_s`: how long the trial's start waited for the previous pour (§12).
- `fluid_ml` stays what it is: the trial's whole commanded difference (`Welfare.commanded` after minus before). It
  equals the sum of `rewards[].ml`; a test holds them equal.

**The run's start row** records the reward declaration: the kind, every size with its amount, maximum, base and
multiple where linked, form and delay, and the rules with their settings.

**Change rows** (`parameter_changes.jsonl`): one per change to a reward setting (a multiple, N, K, a form, a gap, a
delay) and to a task-defined amount, with `was`, `now`, the person and the first trial it applies to, as a bounded
change is written today. A task-defined amount's row carries `departs_from_task: true`.

**Hand rewards** (`controls.jsonl`): `entry` and `ml` as today, plus `kind`, `uncapped_ml` and `capped`. (Built as
`size_kind`, since the row's own `kind` is the control's, `reward`: the plan's Task 10, 2026-12-20.)

**What does not change:** the event codes. The codec is frozen in wl-xpreproc, so a size cannot ride a strobe.
Every dose is a pulse on the reward line, which the sync box counts, so the delivered count stays a count of doses,
and a count of doses times the calibration's volume of one dose is commanded mL, whatever the sizes. Anything that
turns the delivered count into mL multiplies doses by the dose volume, never rewards by a size.

## 14. How wl-xpreproc and wl-xtasks see it

**wl-xpreproc** reads every trial line (`wl_xpreproc/events/rigtrials.py`, `OPTIONAL`, where `fluid_ml` is read
since XC-026) and writes `fluid_ml` into the NWB trial table (`wl_xpreproc/nwb/trial_record.py`), read at `94265e61`,
2026-12-19. (The 2026-11-07 background said no consumer read a per-trial size; that is no longer true.) It would read
`reward_sizes`, `rewards`, `task_amounts_changed` and `pour_wait_s` as new optional fields, and the start row's reward
declaration. Analysis can then group trials by size name, see each capped trial and its uncapped amount, and drop
trials after a change to a task-defined amount. The reward line's pulses on the sync box remain the timing of each
dose. This is an ask to that repository (§20).

**wl-xtasks** writes the tasks. A task declares its reward kind, its sizes (by name; amounts only if task-defined),
its default size, its rules in order with their settings' defaults, and each size's form and delay. Its first real
task, the pop-out search, pays `reward_correct` and declares nothing; it loads unchanged. A wl-xtasks branch that
uses the new declaration merges together with the wl-xcon branch that adds it.

## 15. What it leaves for later, and tokens

- **Tokens (XC-289)** should be one more kind of size in this table: a token conversion is a named size paid when the
  count is reached, its maximum in the animal's limits. Designing tokens on this table avoids two mechanisms.
- **The manual reward during a trial (XC-157)** would use the same size list as §11.

## 16. Welfare: what this changes, numbered for the PI's review

**These items go to the PI for welfare review before anything is built.** Listed code is held to
`tests/welfare_manifest.json`; an item marked *proposed for the list* is not on it until he says yes.

1. **The reversal.** This design reverses the rule "a task cannot name a magnitude" (S1 §2.3; S8 §4, "A task cannot
   express a magnitude"; REW-02; `bounds.py`'s docstring, "A task cannot name a magnitude at all"; `task.Reward`'s
   docstring). A task-defined task may now write amounts in mL. What replaces the guard:
   - `Reward` still takes only a name and still refuses a number, so an amount can appear only in the one declared
     table, where a reviewer finds them all.
   - Every amount, task-defined or computed, is held under a maximum a person set for that animal: capped at load
     with a loud warning, and checked again at every delivery (item 3).
   - A size with no maximum is asked of a person before the run starts and saved with who and when (items 9 and 10).
   - The label says, everywhere, whose amounts these are; the record keeps the uncapped amount and the cap.
   - Every number is finite and not negative (`bounds._magnitude`), as now.
   - The per-trial runaway guard (Rust engine, 50 rewards) and the 15-dose ceiling on one reward still bound a trial.
2. **`bounds.py`** (listed whole). Three new functions and a docstring:
   - `Bounds.cap(name, amount)`: the one capping rule, returning the amount paid and whether it was capped. One
     copy, so the size table, the hand reward and the start page cannot disagree.
   - `Bounds.check_amount(name, amount)`: the delivery-time check, refusing (`Exceeded`) an amount past the size's
     maximum, an unknown name, or a non-magnitude.
   - `Bounds.add(name, ceiling, by, at)`: a person-added size (§8). Refuses a name that exists; `validate` still
     refuses to create one.
   - The module docstring's "A task cannot name a magnitude at all" bullet rewritten to item 1's rule.
3. **`welfare.Welfare.deliver`** (in `welfare.py`, listed whole). It stops reading `bounds.value(ref)` and takes the
   amount from the trial's size table, re-checked by `Bounds.check_amount` before it charges. [call] An amount past
   its maximum here means the table is wrong: the reward is refused, nothing charged or given, and the run ends as a
   fault, as an exception in `deliver` ends it today. Charged before the pump, as now.
4. **`welfare.Rig.reward`** (in `welfare.py`). It resolves the name through the trial's table; a name not in the
   table is refused, nothing charged.
5. **`welfare.Welfare.deliver_doses` and `kiosk.Kiosk.charge`** (listed). The kiosk's doses come from the lane's
   trial table in whole doses, re-checked against the maximum as `deliver_doses` already does. `_Charged.reward` (not
   listed) passes the name through unchanged.
6. **A new module, `wl_xcon/sizes.py`**, *proposed for the list whole*. It builds each trial's size table (§10):
   independent, linked and task-defined amounts; the cap through `Bounds.cap`; rounding down to whole doses, never
   up (the PI's "Round down, record exact"); the 15-dose ceiling per reward; the doses a trial can pay; form, groups, gap and delay. It does not choose the size (the rules, in a module
   off the list, only pick a name from the table), so a wrong rule can pay the wrong size but never an amount past
   its maximum.
7. **`taskd.Session.set`** (listed whole). Two new branches: a reward setting (a multiple, a rule's N or K, a form, a
   gap, a delay), checked by its type guard and its own rule (a multiple above zero, N and K whole and 1 or more, a gap
   and a delay finite and not negative; a delay has no top and is warned past 10 s, the PI's "No top, warn past
   10 s"), and a task-defined amount,
   validated against its maximum and refused past it. Both are staged and applied at the next boundary. The ceiling
   branch is unchanged.
8. **`taskd.Session._manual_reward`** (listed) **and `Session._command`'s `held` pass-through** (listed). The press may
   name a size; with none it gives `MANUAL_REWARD_ENTRY` (`reward_correct`), as today. A named size must be one the
   session uses (§11); its amount comes from `sizes.py` at that moment; its row names it. The pass-through carries the
   name. No other refusal changes.
9. **`cli._load_bounds`** (listed). It also reads `subjects/<animal>/sizes_added.jsonl`, and refuses a name defined
   in both files and a row it cannot read.
10. **The ask for a missing size**: its pre-flight item and the function that writes the row, *both proposed for the
    list*. Any signed-in person may answer, recorded by name; a maximum above 10 mL per reward is warned and allowed
    (the PI's "Any signed-in person, warn high"). A mistake here saves a maximum nobody typed, or lets a run start with
    a size that has none.
11. **The wait for the pour** (§12), *proposed for the list*: the boundary function that holds the next trial until
    the pump has finished, its bound and its margin, and the pause past the bound. A mistake here lets a reward
    overflow the queue, or starts a trial while the last reward is still pouring.
12. **The Rust engine's reward module** (`display/engine/src/reward.rs`, listed whole when built under ADR-0015). Its
    table entries gain form, groups, gap and delay; its pacer honors them and carries a reward past the trial's end;
    its record entry names the size. The guard is unchanged. Reviewed at that build's merge, with its other items.
13. **Two functions that apply reward settings and are not listed.** `Session._apply_staged` applies a staged
    bounded value through `bounds.set` (listed), and will apply reward settings and task-defined amounts the same way;
    `Session.resume` restores them after a restart (its bounded loop calls `bounds.set`). Neither is on the list.
    **Should either be?** Recommended: list `_apply_staged`'s new branches' target (`sizes.py` re-validates at the
    boundary), and leave both functions off, as the ceiling's guard sits in listed code today.

## 17. Tests that would prove each part

Each new check is run under `tools/mutate.py` before it is trusted (CLAUDE.md), by the builder, not in this design.

**Prerequisite**
- XC-342: `Reward("reward_correct") != Reward("reward_big")`, their hashes differ, a set of the two has two members, and
  two tasks differing only in a reward's name have different content hashes.

**Kinds and label**
- A task with no reward declaration loads as the animal's sizes, paying `reward_correct`; the five reference tasks
  and the pop-out search load unchanged.
- The label appears in the start row, every trial line, the session header and the start page, for each kind.
- A task declaring both kinds is refused at load.

**Named sizes and rules**
- By condition: a two-condition block pays each condition's size; every line's `rewards[].size` and `why` match.
- By chance: with a fixed seed, a run of many trials at 1 in 20 pays the jackpot on the trials the seed predicts, and
  replaying the seed gives the same trials.
- By streak and by schedule: the paid sizes follow K, N, T and a block's list across misses, aborts and resumes (*as
  built 2026-12-21, the final review's I-9, closing XC-809: any resume of the same run, a plain run's and a kiosk lane's
  as a plan's -- the same task by content, the same plan, no start block named*); a
  streak breaks on exactly what the task's counting table counts wrong.
- The first rule that applies wins; none applying pays the default.
- A `Reward` naming a non-default size is never replaced by a rule.
- A condition, factor, draw or staircase giving a number for a size is still refused (the C3 refusals).
- A reward setting is refused as a draw, a factor, a staircase, a preset value, a revert target and a hand-back.

**Linked sizes and capping**
- Base 0.35, multiple 2, maximum 0.6, at a calibration whose dose divides 0.6 mL: the size pays 0.6, `uncapped_ml` 0.7, `capped` true, and the warning names
  1.7 times.
- A person lowering the base below the cap removes the cap at the next boundary.
- A base or multiple change applies at the next boundary, never inside a trial (trial N pays the old amount).

**Missing sizes**
- A run paying a size the animal lacks cannot start until a person answers; the row records who and when; the next
  run does not ask again.
- A typed maximum above 10 mL is saved only after its warning is accepted, and the row names who accepted it.
- A typed maximum that is negative, `nan`, `inf`, or below its starting value is refused.
- `_load_bounds` refuses a name in both files and a torn row.

**Task-defined amounts**
- An amount over the maximum pays the maximum, warns at load, and marks every affected trial.
- A person's change marks the session from the first trial it applies to, and the mark stays after setting it back.
- A person's value past the maximum is refused with a sentence; nothing moves.

**The safety paths (each must be shown to fail when the guard is removed)**
- `Welfare.deliver` refuses an amount past its maximum and charges nothing, even when the table is built wrong by a
  test (the belt holds without the cap).
- `Rig.reward` refuses a name not in the trial's table.
- A size whose maximum is more than 15 doses is refused at load; a computed amount above 15 doses is capped.
- A computed amount between two whole doses pays the lower, never the higher, at every amount a sweep tries, and the
  line records `exact_ml` beside `ml`.
- No trial starts while a simulated pump is still pouring; a pump that never finishes pauses the session at the
  bound, with a warning, and commands nothing more.
- A hand reward of a non-session size is refused; a hand reward of a linked size pays its capped amount.
- A pulsed reward charges its total once, before its first dose; a kill between doses leaves it charged, not received.
- Lowering any size or setting is never refused for being a reward change.
- `fluid_ml` equals the sum of `rewards[].ml` on every line of a long simulated session with every rule in play, and
  a resume rebuilds the same day's total.

**Form and delay**
- On the Python loop, a task with pulses or a delay is refused at load, naming the Rust engine.
- A delay past 10 s is warned at load and when set, and never refused for its length.
- On the engine (its own tests): P groups with gap G and delay D send the right doses, in order, never more than the
  queue's room.

## 18. Answered on 2026-12-19

Each was left open by the brainstorm and is now settled: the PI's answers in his words, the rest the controller's
calls.

1. **Rounding to whole doses: "Round down, record exact"** (PI). A computed amount pays the whole doses below it,
   never above; the record keeps the exact amount and what was paid (§7, §13). This changes the Rust engine design's
   "never rounded" for computed amounts only (§20).
2. **"Schedule" is the task's rule** [call]: every Nth paid trial, a timed schedule, or a list per block; the engine
   supports all three (§6).
3. **A streak counts what the task's counting table counts** [call], so it matches the rig's bar (§6).
4. and 5. **Who sets a new maximum, and how high: "Any signed-in person, warn high"** (PI). Anyone signed in may enter
   a new size's maximum, recorded with who entered it; above 10 mL per reward warns but is allowed (§8).
6. **The kiosk's hand reward is unchanged** [call] (§11).
7. **"Usual" means `reward_correct`**, with the task's default size one tap away [call] (§11).
8. **The delay's top: "No top, warn past 10 s"** (PI) (§10).

## 19. Proposed rows for `docs/references/decisions.md`

Not added here. REW-17 and REW-18 are taken on the `rust-engine-design` branch, so numbers are assigned when these
are added. No paper in `docs/references/library.bib` tests reward size as a design variable or sets a reward-size
policy (searched for jackpot, magnitude, reward size and amount, incentive and value coding, 2026-12-19; the
2026-11-07 background found the same), so each rests on the PI's decision.

- **A task's sizes are the animal's or the task's, labeled in the task file, the start page, the session header and
  every trial record.** Decided 2026-12-19, the PI. Basis: PI decision; no published basis.
- **A task pays named sizes, independent or linked (a base times a multiple), and picks a trial's size by any rule:
  condition, chance (a jackpot), streak or schedule; rule settings and multiples are console settings.** Decided
  2026-12-19, the PI; multiples as settings is the session's call under his 2026-11-07 rule. Basis: PI decision.
  Revises REW-12 (an adaptive procedure chooses a named entry) to any rule.
- **A linked size past its maximum is capped and warned; the trial records the paid and uncapped amounts and a cap
  flag.** Decided 2026-12-19, the PI (the record is the session's call). Basis: PI decision.
- **A size the animal's limits lack is asked of a person before the run, saved with who and when, asked once.**
  Decided 2026-12-19, the PI. Basis: PI decision.
- **A task may state exact amounts; over the animal's maximum they are capped and warned loudly; a person may change
  them, and the session is marked.** Decided 2026-12-19, the PI. Basis: PI decision. Revises REW-02.
- **A task may set a reward's delivery form and a delay; a pulsed reward's total is held to the maximum and its doses
  to the pump's 15-dose queue; the next trial waits for the pour.** Decided 2026-12-19, the PI (form and delay); the
  rest the session's call. Basis: PI decision and engineering default.
- **A hand reward is the usual size by default, any named size the session uses one tap away.** Decided 2026-12-19,
  the PI. Basis: PI decision. Revises REW-13.
- **A computed amount is rounded down to whole doses, never up; the record keeps the exact amount and what was paid.**
  Decided 2026-12-19, the PI ("Round down, record exact"). Basis: PI decision.
- **Any signed-in person may enter a new size's maximum, recorded by name; above 10 mL per reward warns and is
  allowed.** Decided 2026-12-19, the PI ("Any signed-in person, warn high"). Basis: PI decision; 10 mL is REW-03's
  runaway bound.
- **A reward's delay has no top and is warned past 10 s.** Decided 2026-12-19, the PI ("No top, warn past 10 s").
  Basis: PI decision.

## 20. What it asks of other repositories, and of the Rust engine design

- **The Rust engine design** (`docs/superpowers/specs/2026-12-19-rust-engine-design.md`, on `rust-engine-design`, and
  its build branch): three amendments. (1) Its §5.7 item 1 says a size that is not whole doses "is refused with a
  sentence, never rounded"; for a **computed** amount (linked, capped, task-defined, or a token exchange) it is now
  rounded down to whole doses, never up, with the exact amount recorded (the PI, 2026-12-19, "Round down, record
  exact"). A size read directly from the animal's limits that is not whole doses is still refused as that item says.
  (2) Its reward table entries gain the size's name, form, groups, gap and delay, and its pacer honors them (§10).
  (3) The engine holds a token balance and pays an exchange by index ([the token design](2026-12-19-token-economy-design.md)).

- **wl-xpreproc**: read the new trial-line fields (§13) and the start row's reward declaration; put each reward's
  size, why, paid and uncapped amounts and cap in the NWB trial table; and read change rows for reward settings and
  task-defined amounts. Goes on `docs/pending-wl-preproc-amendments.md` when built.
- **wl-xtasks**: the task declaration (§14); any task using it merges with its wl-xcon branch.
- **wl-xonline**: told of the new trial-line fields; it reads trial lines (its `tests/test_lines.py` names
  `fluid_ml`).
- **wl-juicer**: nothing new. The queue depth (15) is read from its source (§3); the pace of a dose is its design's.
- **wl-touchtrain**: nothing new; protocol 2's witness line (XC-746) is what tells a kiosk the pour has finished.
- **wl-works**: nothing new. A size added to an animal's limits stays on the rig (§8). Whether the subjects folder is
  shared with wl-works is UNVERIFIED.

## 21. What is left to the builder

- The task-file syntax for the reward declaration, rules and table, written for review (tasks are model-authored).
- Where the rules' module lives, and how a chance draw joins the run's seeded draws.
- The `sizes_added.jsonl` row layout and its torn-line handling.
- The console's list of sizes beside the hand-reward button, and the start page's layout (no overlapping or cut text).
- The pour wait's bound and margin, from wl-juicer's design times, measured on hardware later.
- The order of the build: XC-342, then named sizes and rules and the record on the Python loop, then task-defined
  amounts, then form and delay with the Rust engine's pacer.
- `declarations.py` meanings for sizes and reward settings (each a consequence: not difficulty, neither criterion nor
  stimulus, as `reward_correct`'s is).

## 22. UNVERIFIED

- That the Rust engine's reward table, pacer and record (its design's §5.7, unbuilt) can carry form, groups, gap and
  delay without changing their approved shape. Read only in the design, not in code.
- The pump's pace for one dose (the Rust design quotes wl-juicer's draft: 352 ms at one revolution). A design figure,
  not measured here.
- Whether `subjects/` is kept in a repository or shared with wl-works (§8, §20).
- That `bridge.QUEUE`'s 15 is the right figure for every wl-juicer revision in use: read in wl-juicer's generator
  source at `d0b9144` only.
