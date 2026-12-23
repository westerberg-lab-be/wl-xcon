# The token economy, paid through the reward structure (XC-289)

- **Date:** 2026-12-19, the lab's day (local Eastern). The brainstorm notes are headed 2026-12-20, the session's UTC date; every decision here is dated by the lab's day.
- **Asked for by:** the PI, 2026-10-08: animals accumulate tokens toward a fluid reward, errors take tokens away, and
  later tasks may let a monkey wager tokens or trade them for juice (backlog XC-289).
- **Decided:** in conversation with the PI on 2026-12-19. The notes are `.superpowers/tokens/brainstorm-notes.md`
  (git-ignored). Each decision is marked **PI** (his) or **[call]** (the session's, open to his review).
- **Builds on:** [the reward-structure design](2026-12-19-reward-structure-design.md) (XC-451, the same day). Its
  section numbers are written "reward §N" and its welfare items "reward item N".
- **Branch:** `reward-structure-design`. This document changes no code.
- **Status:** a design for review. **Its welfare items (§12), with the reward design's (reward §16), are one welfare
  review for the PI, before anything is built.**

## 1. Intent, and why

A token is a reward the animal sees on the screen and can later turn into fluid. Nothing in `wl_xcon` represents one
today. S1 §2.3 lists a `Token(+1 / -1)` action and `SetPersistent(...)`; neither is implemented, and no state crosses
trials (S8 §5.3, read again 2026-12-19: `task.py`'s actions are still `Show`, `Hide`, `Update`, `Score`, `Custom`,
`Mark` and `Reward`). The only trace is the reason a zero-volume reward is allowed: the PI's 2026-09-20 description of
a trial whose reward period pays "an on-screen token reward that eventually becomes a real reward" (REW-09).

**Purpose: all three** (PI, 2026-12-19):

1. **Studying value**: the token count recorded with the neural data; gains, losses, risk, saving and cash-out as
   things an analysis reads.
2. **Motivation in long sessions**: fewer, larger juice deliveries.
3. **A training tool.**

So the design needs two things at once: **exact, trusted bookkeeping**, because the count is data, and **flexible
rules set by the task**, because each of the three uses wants different ones.

A published macaque precedent for the shape: rhesus monkeys earned red disks shown on the screen, exchanged for six
drops of juice once six had built up [@seo2009behavioral] (Materials and Methods, "Behavioral task"; as REW-09 and
REW-10 cite it).

## 2. Goals, non-goals and anti-goals

**Goals**

- A task declares how tokens are won and lost, what they look like, and when they are exchanged.
- The engine keeps the bank: an exact count, every change recorded with its trial and reason.
- An exchange pays fluid through the reward structure: a named size or a task-defined amount, under the same
  limits, the same records, the same pump rules.
- A person can give or take tokens from the console, recorded with who.

**Non-goals**

- Wagering and trading tokens (the PI's "later tasks"). The bank's rows are shaped so that a wager is a loss and a
  gain with their reasons, but no wager rule is designed here.
- Tokens that are not fluid (food, a preferred image). An exchange pays fluid only.
- Carrying tokens from one day to the next.

**Anti-goals**

- A screen showing a count the record does not hold, or the reverse.
- An exchange paying more than one delivery's maximum by saving up (S8 §4; REW-10).
- A second route to the pump. An exchange is a reward and goes the one way a reward goes.
- An exchange paid twice after a crash, or a crash erasing tokens without a row saying so.

## 3. Constraints

Every constraint of reward §3 holds: welfare-listed code needs the PI's named approval; the list grows only on his
yes; fluid has a floor and no ceiling (REW-01); warnings over refusals; no timing claim without a measurement; the
Rust engine (ADR-0015, approved 2026-12-19, being built) runs trials from a form Python builds at the boundary; every
reward is whole doses; wl-juicer queues 15 doses. Two more:

- **Token-to-fluid conversion is already named as welfare-critical** (architecture.md, "Welfare-critical modules":
  "token-to-fluid conversion" is in the first sentence, and "Not yet welfare-critical, because they do not exist:
  token-to-fluid conversion ... belong on this list the day they are written").
- **The event codec is frozen in wl-xpreproc.** New codes go in the task-specific range 4096-32767, which wl-xtasks
  allocates (`tasks/allocation.py`'s docstring, ADR-0007). A count cannot ride a code without a payload escape, which is
  wl-xpreproc's to add.

## 4. Approaches considered, and the PI's choice

| Question | Options | Chosen |
|---|---|---|
| What tokens are for | Value studies; motivation; training | **All three** (PI) |
| Who decides the rules | A fixed economy in the engine; the task | **The task decides the rules; the engine keeps the bank** [call] |
| Who draws the count | The task, as a stimulus with a value; the engine, from the bank | **The engine, from the bank** [call], so screen and record cannot disagree |
| Unspent tokens at session end | Paid out; carried to tomorrow; lost | **Lost** (PI): "earned-but-unpaid fluid is covered by the daily floor top-up" |
| How long a bank lives | The session; one run of a task | **One run of a task**; switching task ends it as a session end does [call] |
| A balance below zero | Never; always allowed; the task decides | **The task decides** whether debt is allowed (PI) |
| Hand tokens | No; yes, recorded | **Yes, recorded**: give or take from the console, recorded with who, shown on screen (PI) |
| What an exchange pays | A conversion of its own; the reward structure | **The reward structure**: a named size or a task-defined amount [call, as the reward design's §15 proposed] |

## 5. The bank

The bank is the engine's, not the task's [call].

- **An exact whole number**, starting at zero when the run starts. It can go below zero only if the task allows
  debt (§7).
- **Every change is a row**, with the trial it happened in (or none, between trials), the reason, and who, for a
  person: `gain`, `loss`, `exchange`, `hand_give`, `hand_take`, `lost_at_end`, and `refused` for a change the task's
  rules or the maximum did not allow.
- **Every trial line carries the balance** at its start and at its end, and the trial's changes in order (§10).
- **The bank lives for one run of a task** [call]. It starts at zero when the run starts and ends with the run.
  Switching task mid-session ends that bank as a session end does: its unspent tokens are lost (`lost_at_end`), and
  the daily floor covers the fluid (the PI's rule for a session's end, applied to a run's). A run that goes on after
  a crash is the same run and keeps its bank (§10). *Revised 2026-12-20 (the PI: "paying early should be explicitly
  clicked by the experimenter, not done auto"): a run or block ended early pays no exchange by itself; in a `wlx
  taskd` session a run's end holds its tokens, and a person's *pay out held tokens* exchanges them as one exchange
  under every rule of §6, charged and limit-checked; tokens not paid out are lost when the next run starts or the
  session ends (built in the reward structure plan's Task 17; REW-34).* *Revised 2026-12-21 (the PI's ruling R-B): during
  a run a pay-out is given only while the session is paused and its pause holds, and not once a stop is decided -- the
  phase rules the hand reward had before R-A; the pay-out of the tokens a run's end holds is unchanged.*
- **The maximum balance** is a task setting (the length of a row of tokens, for example), a console setting like
  every number in a task. A gain past it is not added and is recorded as `refused` [call]. Fluid is bounded by the
  exchange's own maximum (§6), not by this.

## 6. Exchange: tokens into fluid

**An exchange pays a reward**, through the reward structure, never a route of its own [call]:

- **Its size is one of the task's sizes**, of the task's kind (reward §5): a named size from the animal's limits, or a
  task-defined amount. A token-exchange size is either **fixed** (a full row pays `reward_jackpot`, whatever the row's
  length) or **per token**: a per-token amount times the tokens exchanged, a linked size whose multiple is the count
  (reward §7).
- **Capped at the size's maximum**, through the same capping rule (reward §16 item 2, `Bounds.cap`), and at 15 doses
  for one reward (reward §10). Saving up can never pay more than one delivery's maximum (S8 §4, REW-10).
- **An exchange spends only the tokens it paid for** [call]. Six tokens at 0.1 mL each against a 0.4 mL maximum pay
  0.4 mL and spend four; two stay in the bank. The record keeps the uncapped amount and the cap flag (reward §13), and
  the bank's row says how many were spent and how many stayed.
- **Whole doses.** A per-token amount that is a whole number of doses makes every exchange whole doses. The rounding of
  any other computed amount follows the PI's rule of 2026-12-19, "Round down, record exact" (reward §7): the whole
  doses below it, never above, with the exact amount recorded.
- **Its form and delay are the size's** (reward §10): a per-token exchange paid as pulses, one group per token, is the
  natural form, as Seo and colleagues paid one drop per token.

**When an exchange happens** (the notes: "full row, animal's cash-out, every N trials, end of block"). The task
declares one or more triggers:

| Trigger | When | Where it is paid |
|---|---|---|
| **Full row** | the balance reaches the maximum balance | in the trial, on the edge that filled the row |
| **The animal's cash-out** | the animal chooses to exchange: an edge of the task's structure (a look at or a touch of a cash-out target) carrying an `Exchange` action; whether the trial then ends is the task's rule [call] | in the trial, on that edge |
| **Every N trials** | after every Nth completed trial of the run, counted by the task's counting table [call] | at the boundary after that trial |
| **End of block** | after the block's last trial | at the boundary after that trial |

N is a reward setting (reward §6): changed between trials by a person, recorded, never drawn, factored, staircased,
carried by a preset, reverted or handed back.

**An exchange size the animal's limits lack** is asked of a person before the run starts, like any other missing size
(reward §8) [call].

**Paid in a trial.** The trial's size table (reward §10) already fixes every size before the trial starts. A per-token
exchange's amount depends on the balance at the moment it happens, so the table holds one entry for each balance the
trial could reach, from its start balance to the maximum, each capped [call]. The engine pays the entry for the
balance it has. Nothing is computed in a frame.

**Paid at a boundary.** An exchange after a trial is a reward paid outside any trial. [call] It is paid before that
trial's line is written, and its amount is part of that trial's `fluid_ml` and `rewards`, with `why` "exchange", so a
resume, which sums `fluid_ml` (REW-07), counts it once. The next trial waits for the pour (reward §12).

## 7. Gains, losses and debt

- **The task's rules** say what gains and loses tokens: an outcome (correct gains one, wrong loses one), a condition, a
  `Token(+n)` or `Token(-n)` action on an edge. Each amount is a reward setting with the task's default. `Token` names
  a count, never fluid. *Revised 2026-12-21 (the PI's ruling R-C): a condition's gain (`condition:<name>`) pays only on
  a trial the counting table counts right, and its loss only on a trial it counts wrong, so a trial it owes moves
  neither; a task names another outcome in a condition explicitly, `"<outcome>@condition:<name>"`; and no condition's
  tokens move on the kiosk's `animal_changed` or `left`, which `check.py` refuses to name.*
- **Below zero: the task decides** (PI). A task that allows debt keeps the balance below zero; one that does not stops
  at zero, and a loss past zero is recorded as `refused` for the part not taken.
- **Debt and welfare.** An animal in debt works without being paid in fluid until it earns back. The daily floor covers
  its fluid (REW-01), but the session's fluid falls behind. The console already shows the time since the last reward
  (P4d-2b spec §4.1), which is what keeps a working, unpaid animal visible; with tokens it also shows the balance and
  the trials since the last exchange, and **warns when the balance has stayed at or below zero for a number of trials**:
  a console setting, with the task's default [call]. A warning, never a refusal. See §12, item T7.

## 8. How the count is shown

**The engine draws the count from the bank** [call]. The task declares the tokens' look: a shape, a color, where the
row sits, each token's size and spacing, as stimulus settings in the console. Each position and size is computed at
its own place on the screen, never from an average pixels-per-degree (the PI's rule of 2026-10-19). The count is not a
task setting and not a stimulus value: the drawing reads it from the bank on the frame it changes. So a screen and a
record can never disagree about the count, and no task can draw a count it did not earn. *As built (the reward
structure plan's Task 18, 2026-12-20): a row of discs or squares, the first at the declared place and the rest
rightward, each spacing apart in true visual angle; shape, size, spacing, eccentricity and direction are console
settings (`tokens:look:*`), the color the declaration's. One stimulus for each count is built at each trial's
boundary and a frame shows the one at `max(balance, 0)`; the console shows the balance signed.*

A hand token shows on the screen like any other (PI: "shown on screen").

## 9. Hand tokens

**A person can give or take tokens from the console, recorded with who, shown on screen** (PI).

- **Applied at the next trial boundary** [call], as a setting is, so no trial's count changes under it from outside.
  Given between runs, it waits for the next run.
- **Recorded** in `controls.jsonl` with who, when, the count, and the balance after, and on the changes feed.
- **A hand token can trigger an exchange** (a full row), paid at that boundary under every rule of §6. A hand take
  below zero follows the task's debt rule. *As built (the reward structure plan's Task 17, 2026-12-20): the debt rule
  and the maximum apply; a full row reached by a hand token is the plan's Stage E (its Call 5), and until then a person
  pays out by the pay-out above (§5).*
- **The hand reward is unchanged** (reward §11): giving fluid is the reward button; giving a token is this one.

## 10. The record

- **Every trial line** gains `tokens`: `start` and `end` balances, and the trial's changes in order, each with its kind,
  count, reason, the frame it happened on, and for an exchange the tokens spent and kept. An exchange's fluid is in
  `rewards` and `fluid_ml` as any reward's (reward §13).
- **The run's start row** records the token declaration: the rules, the triggers, the look, the maximum balance,
  whether debt is allowed, and the exchange sizes.
- **Hand tokens** are `controls.jsonl` rows (§9).
- **The run's end row** records the balance lost when the run ends (`lost_at_end`), whether the session ended or a
  person switched task (PI: "lost"; §5).
- **Event codes** [call]: `TOKEN_GAINED`, `TOKEN_LOST` and `TOKEN_EXCHANGED`, strobed on the frame each happens, and
  `HAND_TOKEN` at the boundary a hand token applies, in the 4096-32767 range, allocated by wl-xtasks. The count is not
  strobed; the trial line holds it. A payload carrying the count is an ask to wl-xpreproc, not needed for the design.
  *As built (the reward structure plan's Task 18, 2026-12-20): an outcome's gain or loss is strobed after the outcome
  marker and before `TRIAL_END`; an exchange's and a hand token's code with its `controls.jsonl` row, which carries
  it. A task declaring tokens is refused at load while the allocation lacks any of the four, naming wl-xtasks.*
- **Resume** [call]: a restart that goes on with the same run restores its balance from the last trial line's `end` and the hand-token rows after it.
  Tokens a trial in flight gained are not restored, and the `session resumed` row says how many trials' changes may be
  missing (at most the one in flight). An exchange in flight is charged by the reward record's rule (charged, never
  received, if it may not have been given), and never paid again: its tokens are spent in the record before its first
  dose. *Revised 2026-12-21 (the final review's I-1 and I-9): a run killed with tokens in its bank has them held again
  on resume, and the `session resumed` row says "held"; a run that goes on from it -- a plain run and a kiosk lane as a
  plan's, the same task by content and the same plan -- carries them, and any other run's start loses them, a
  `tokens_lost` row. Their pay-out waits on XC-870: the record holds no exchange entries for them.*

## 11. How wl-xpreproc and wl-xtasks see it

- **wl-xpreproc** reads trial lines (`wl_xpreproc/events/rigtrials.py`, read at `94265e61`). It would read `tokens` as
  a new optional field, name the four codes once allocated, and put the balance and its changes in the NWB trial
  table, so the count lines up with the neural data by trial and, through the codes, by frame.
- **wl-xtasks** writes the token rules into tasks, and allocates the four codes. A task that uses tokens is written with
  the PI (tasks are curated with him).

## 12. Welfare: what this changes, numbered for the PI's review

**These items and the reward design's (reward §16) are one welfare review, before anything is built.** The PI
reviews from the one-sentence list at the top of the reward design, ["For the PI's welfare
review"](2026-12-19-reward-structure-design.md#for-the-pis-welfare-review). Items the
reward design already lists are cross-referenced here, not listed again.

**Shared with the reward design, unchanged by tokens beyond what is said:** `Bounds.cap` (reward item 2) caps every
exchange; `Welfare.deliver` (reward item 3) charges it before the pump; `Rig.reward` (reward item 4) resolves it
through the trial's table; `sizes.py` (reward item 6) builds the exchange entries (item T2 below); `Session.set`
(reward item 7) takes token settings as reward settings; the wait for the pour (reward item 11) follows a boundary
exchange; the Rust engine's reward module (reward item 12) pays an in-trial exchange by index (item T8).

- **T1. The exchange: token-to-fluid conversion**, a new function, *proposed for the list* (architecture.md already says
  it belongs there the day it is written). It turns a count into a size from the table, spends only the tokens paid
  for, and writes the bank's row before the reward is commanded. A mistake here pays more than the size's maximum, or
  pays twice, or spends tokens without paying.
- **T2. The exchange entries in the trial's size table** (in `sizes.py`, reward item 6): one entry per balance the trial
  can reach, each capped and in whole doses. A mistake here pays a balance's amount the cap never saw.
- **T3. The boundary exchange** (every N trials, end of block, a full row from a hand token), a new function, *proposed
  for the list*: a reward paid between trials, through `Rig.reward`, counted in the triggering trial's `fluid_ml`
  before its line is written. A mistake here pays fluid that no record or resume counts, or counts it twice.
- **T4. Hand tokens**: a new console command and its handler. It moves no fluid itself; an exchange it triggers is T1
  and T3. **Recommended: off the list.** Should it be on it?
- **T5. Tokens lost at a run's end** (PI, for a session's end; the controller's call extends it to a switch of task):
  a row, no fluid; the daily floor covers what was not paid. Written where the run's end row is written.
  **Recommended: outside `Service._end`** (listed), so its hash does not change; if the builder cannot, it is a listed
  change for review.
- **T6. Resume**: the run's balance restored from the record, and an exchange in flight never paid again (§10). `resume.read`
  and `Session.resume` are not listed; `Welfare.restore_fluid` (listed) is unchanged. A mistake pays an exchange twice
  after a crash. **Should the restoring function be listed?**
- **T7. Debt.** A task allowing debt can keep an animal working unpaid in fluid. The daily floor covers the day's fluid;
  the console shows the balance and the trials since the last exchange, and warns when the balance has stayed at or
  below zero for a number of trials, a console setting with the task's default [call]. Never a refusal.
- **T8. The Rust engine's reward module** (reward item 12): it keeps the in-trial balance, pays an exchange by the
  balance's index, and gives the bank's changes back with the trial's record. Its token drawing is in the display code,
  off the list, and reads the balance it is given.
- **T9. The maximum balance leaves the bounded config.** S8 §4's "Tokens" row lists "maximum accumulation" as bounded;
  this design makes it a task setting, because fluid is bounded per exchange by the size's maximum (T1, T2) and a
  balance is not fluid. Conversion stays bounded: it is a size with a person-set maximum. **This revises S8 §4 and
  REW-10** and needs the PI's yes.

## 13. Tests that would prove each part

**Bank and record**
- A long simulated session with every rule in play: every trial line's `end` equals the next line's `start` plus the
  hand tokens between them; the sum of every row equals the final balance; the screen's drawn count equals the bank on
  every frame (from the frame log).
- A loss past zero with debt off stops at zero and records the refused part; with debt on, the balance goes below zero.
- A gain past the maximum balance is refused and recorded.

**Exchange (the safety paths; each shown to fail with its guard removed)**
- Six tokens at 0.1 mL against a 0.4 mL maximum pay 0.4 mL, spend four, keep two, and record the uncapped 0.6 mL.
- An exchange never pays more than its size's maximum or 15 doses, at every balance the table holds.
- A boundary exchange appears in the triggering trial's `fluid_ml` once; a resume rebuilds the same day's total.
- A kill between an exchange's bank row and its last dose: after a restart, its tokens stay spent, its fluid is
  charged once, and it is not paid again.
- Every N trials and end of block pay at the boundary, and the next trial waits for the pour.
- A full row from a hand token pays at that boundary.

**Hand tokens**
- Give and take apply at the next boundary, are recorded with who, and show on screen.

**End of a run**
- Tokens left when a run ends, by the session's end or a switch of task, are recorded as lost, and no fluid is paid
  for them; the next run starts at zero.
- A crash and resume of the same run keeps its balance.
- The debt warning appears after the set number of trials at or below zero, and never stops a trial.

## 14. Settled on 2026-12-19

The brainstorm left five points open; the controller settled them, each a [call] for the PI's review:

1. **The bank lives for one run of a task**; switching task ends it as a session end does, and its tokens are lost
   (§5).
2. **"Every N trials" counts completed trials** by the task's counting table (§6).
3. **Whether a cash-out ends the trial is the task's rule** (§6).
4. **The debt warning's threshold is a console setting**, with the task's default (§7).
5. **An exchange size the animal's limits lack is asked of a person**, like any other missing size (§6; reward §8).

## 15. Proposed rows for `docs/references/decisions.md`

Not added here; numbered when added (REW-17 and REW-18 are taken on the `rust-engine-design` branch).

- **Tokens serve value studies, motivation and training; the task sets the rules, the engine keeps an exact bank.**
  Decided 2026-12-19, the PI (purpose); the split is the session's call. Basis: PI decision, with precedent for an
  on-screen token exchanged for juice [@seo2009behavioral].
- **Unspent tokens are lost at the session's end; the daily floor covers the fluid.** Decided 2026-12-19, the PI.
  A bank lives for one run of a task, and switching task loses it the same way (the session's call). Basis: PI
  decision; no published basis.
- **Whether a balance may go below zero is the task's.** Decided 2026-12-19, the PI. Basis: PI decision.
- **A person may give or take tokens from the console, recorded with who and shown on screen.** Decided 2026-12-19,
  the PI. Basis: PI decision.
- **An exchange pays through the reward structure, capped at the size's maximum, spending only the tokens paid for;
  the maximum balance is a task setting.** The session's call, for the PI's review. Basis: engineering default.
  Revises REW-10.

## 16. What it asks of other repositories

- **wl-xtasks**: allocate `TOKEN_GAINED`, `TOKEN_LOST`, `TOKEN_EXCHANGED` and `HAND_TOKEN` in 4096-32767; write token
  tasks with the PI.
- **wl-xpreproc**: read `tokens` on trial lines, the start row's token declaration, the hand-token rows and the four
  codes; optionally a payload escape for the count.
- **wl-xonline**: told of the `tokens` field, for live views of the balance.
- **wl-juicer, wl-touchtrain, wl-works**: nothing new. A kiosk lane keeps its own animal's bank, and its exchanges go
  through `Welfare.deliver_doses` (reward item 5). *As built 2026-12-21 (the final review's I-7 and M-10): a lane's
  boundary exchange never spends what the pump cannot pour -- after a trial ended `animal_changed` or `left`, or with
  the queue short of room for it, it waits, an `exchange_owed` row, the tokens its animal's, and is paid at the lane's
  next boundary that can pour it, else lost with the rest at the run's end. And an exchange that pays nothing (0 mL, or
  no whole dose) is refused, nothing spent (M-8).*

## 17. What is left to the builder

- The task-file syntax for token rules, triggers, look and debt, written for review.
- The `Token` and `Exchange` actions in `task.py`, with equality on their fields from the start (XC-342's lesson).
- The bank's place in the code and its rows' layout.
- The console's token controls and balance display (no overlapping or cut text).
- The token row's drawing in the Rust engine.
- The order: after the reward structure's named sizes and record; in-trial exchanges with the Rust engine.

## 18. UNVERIFIED

- That the Rust engine's form can carry one exchange entry per reachable balance without changing its approved shape.
- That wl-xtasks will allocate the four codes in 4096-32767 as asked.
- Every UNVERIFIED item of reward §22.
