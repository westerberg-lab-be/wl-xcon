# The reward structure and the token economy: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
> The PI's process rule of 2026-11-07 governs: "a plan is a design and a list of tests, built once"; **a fresh builder
> per task**, no per-task review, **one whole-build review at the end**. A builder sees its own task, this header,
> Global Constraints, Review Focus, Calls, both designs, and the Interfaces blocks of earlier tasks. No complete code is
> given here; the tests are the specification.

**Status: written 2026-12-19, not started.** Both designs and all 22 of their welfare items were approved by the PI on
2026-12-19 (recorded in `b036f05c`). That approves the design, not the code: **every welfare-listed change below
comes back to him as code before the merge (Task 20)**, and no manifest hash moves before then.

**Goal:** a task pays named sizes (the animal's or its own, independent or linked), picks each trial's size by a rule,
records what it paid and why, and runs a token bank whose exchanges pay through the same sizes, every amount held under
a maximum a person set for that animal.

**Architecture:** at each trial boundary Python builds the trial's **size table** (`wl_xcon/sizes.py`, new, to be
welfare-listed): every size the trial can pay, capped through `Bounds.cap`, rounded down to whole doses, with the rule's
pick in place of the default size. `welfare.Rig.reward` pays only a name in that table and `Welfare.deliver` re-checks
the amount against the maximum before it charges. The rules (`wl_xcon/rewardrules.py`) only pick a name, the bank
(`wl_xcon/tokens.py`) only counts, and both are off the list; the exchange (`wl_xcon/exchange.py`) and the wait for the
pour (`wl_xcon/pour.py`) are small modules that join the list. The Rust engine's form later carries the same table.

**Tech Stack:** Python 3.11-3.13, standard library only; the existing console (`web.py`, `serve.py`, `link.py`);
pytest with `-n auto`; Playwright for browser tests; Rust only in Stage E, inside `display/engine/`.

**Specs:** `docs/superpowers/specs/2026-12-19-reward-structure-design.md` ("reward §N", "item N") and
`docs/superpowers/specs/2026-12-19-token-economy-design.md` ("token §N", "T N"). Stage E also reads the Rust engine's
design and plan on `rust-engine-design` (`docs/superpowers/specs/2026-12-19-rust-engine-design.md` §5.2, §5.7; ADR-0015).

**Where:** worktree `.claude/worktrees/reward-structure-design`, branch `reward-structure-design`, with `main` merged in
at `42689fcf`. **BASE** for every welfare diff is the commit that adds this plan; the controller writes it in the
ledger, `.superpowers/sdd/2026-12-19-reward-structure/` (git-ignored), as `base`.

## Stages

| Stage | Tasks | Waits on | Welfare-listed code it changes |
|---|---|---|---|
| **A. Declarations and rules** | 1-3 | nothing; starts now | none |
| **B. Sizes on the Python loop** | 4-13 | Stage A | `bounds.py`, `welfare.py`, `kiosk.Kiosk.charge`, `cli._load_bounds`, `taskd.Session.set`, `taskd.Session._manual_reward`, `Session._command`'s held pass-through; new: `sizes.py`, `preflight.missing_sizes`, `pour.py` |
| **C. Tokens on the Python loop** | 14-18 | Stage B | `welfare.py` (`Rig`); new: `exchange.py` |
| **D. The PI's code review and the merge** | 19-20 | Stages A-C | the manifest and architecture.md's list |
| **E. Rewards and tokens on the Rust engine** | 21-22 | **the merge of `rust-engine-build` into `main`** (its Task 12 creates `reward.rs`) | `display/engine/src/reward.rs` (listed by that build) |

Stage E is **"Stage E: rewards and tokens on the Rust engine"**. It does not start until `rust-engine-build` has merged,
because `reward.rs`, the trial form and the pacer it amends do not exist before then. It is reviewed and merged on its
own, after this branch, with its own numbered summary for the PI (items 12 and T8).

## Global Constraints

- **US English**; UTF-8 declared first in every HTML page (the PI uses Safari).
- **No timing claim without a measurement.** The pour wait's bound, its margin and a dose's pace are engineering
  defaults labeled "(engineering default, unmeasured)"; a dose's pace is wl-juicer's design figure, cited with its
  source (reward §22). Nothing states a latency.
- **Sim first.** Every piece ships with a simulated-session test; nothing touches hardware.
- **Hot path.** Nothing is computed in a frame: the size table, the rule's pick and the exchange entries are built at
  the boundary; a reward in a frame is a dict lookup and the charge. No allocation beyond what `Welfare.deliver` does
  today; no logging I/O in a frame.
- **Welfare-listed code** (`tests/welfare_manifest.json`; architecture.md, "Welfare-critical modules"). Each task below
  names the PI's item numbers it builds. **No manifest hash is updated and no item is added before Task 20**, which
  does both in one commit naming his approval of the code, after his review. **Never add an item beyond those he
  approved**: items 6, 10 and 11 (reward), T1 and T3 (tokens), and nothing else; `_apply_staged`, `Session.resume`
  (item 13: "Leave them off"), hand tokens (T4) and the token-balance restore (T6: the PI, 2026-12-19,
  "Leave it off") stay off.
- **Until Task 20 the suite is run with the changed items' hash tests deselected, and only those.** The ledger's
  `awaiting-review.txt` lists each listed item a task has changed, one manifest `name` per line; a task that changes one
  appends it in the same commit's chain. The summary line must say `N deselected` with N the file's line count, and
  `welfare-T<N>.log` must say `DIFFERS` for exactly those items and `SAME` for every other. Every other test in
  `tests/test_welfare_manifest.py` runs, so a `pending` approval, a name bound twice or a missing item still fails.
  The controller creates `base` and an empty `awaiting-review.txt` before Task 1; each line ends in a newline.
- **Commit only behind the full suite in one chain**, from the worktree, never `-I`:
  ```bash
  cd /Users/jakewesterberg/GitHub/wl-xcon/.claude/worktrees/reward-structure-design && set -o pipefail && \
  L=.superpowers/sdd/2026-12-19-reward-structure && \
  PY=/Users/jakewesterberg/GitHub/wl-xcon/.claude/worktrees/engine-a2/.superpowers/venv/bin/python && \
  DESELECT=() && while IFS= read -r item; do if [ -n "$item" ]; then \
    DESELECT+=(--deselect "tests/test_welfare_manifest.py::test_welfare_listed_code_is_as_approved[$item]"); \
    fi; done < $L/awaiting-review.txt && \
  PYTHONPATH=$PWD WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 \
    $PY -m pytest -q -p no:cacheprovider -n auto "${DESELECT[@]}" 2>&1 | tee $L/suite-T<N>.log && \
  git add <files> && git commit -F <msg> && \
  { python3 tools/welfare_diff.py "$(cat $L/base)" HEAD > $L/welfare-T<N>.log 2>&1; true; }
  ```
  Read the suite's last line (`N passed`, `M deselected`, none failed or skipped) and the welfare log, not the exit
  codes. `wl-preproc` and `wl-xtasks` are ignored links at the worktree's root. Check once per builder that
  `PYTHONPATH=$PWD $PY -c "import wl_xcon; print(wl_xcon.__file__)"` names this worktree.
- **Never run `tools/mutate.py` or `tools/mutation_gate.py`** while a suite runs or a commit is made; the hand sweep is
  run once, in Task 19. **Never `git stash`; never push.**
- **Docs in sync:** a task that changes what architecture.md, pitfalls.md, a design or the backlog says updates them in
  its own commit; a deferred item gets its backlog line when deferred; a closed one loses its line ("closes XC-NNN").
- **Every number a task gives is a console setting** (the PI, 2026-11-07), changed between trials.
- **Warnings over refusals, except welfare** (the PI, 2026-10-11): warn a linked size's cap, a task amount's cap, a
  delay past 10 s, a maximum above 10 mL, a debt spell. Refuse: an amount past its maximum at delivery, a name not in
  the table, a person's task amount past the maximum, a size with no maximum at run start, a size whose maximum is more
  than 15 doses at the session's calibration.
- **The polish rule** (the PI, 2026-11-20): no overlapping or cut text; browser tests at 1024, 1280 and 1440 px.
- **Paired branches:** the wl-xtasks branch `reward-structure` (the four token codes; any task using the new
  declaration) merges together with this one (check for it before every merge ask).
- Repo dates: `TZ=America/New_York date +%F`. Commit trailer, every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`
  `Claude-Session: https://claude.ai/code/session_01HzkMmvhnrGCZn6jXSGvmtR`

## Review Focus

1. **A base moved under a capped linked size.** Raised: the linked size caps at the next boundary, never inside a
   trial (trial N pays the old amount), and the warning names the contrast paid. Lowered below the cap: the cap lifts
   at the next boundary and its warning clears. Task 5's `test_lowering_the_base_lifts_the_cap_at_the_next_boundary`,
   Task 8's `test_a_base_change_applies_at_the_next_boundary_never_inside_a_trial`.
2. **A computed amount below one dose.** A linked or task-defined amount, or a per-token exchange, that rounds down to
   0 doses pays nothing, is recorded `doses: 0` with its `exact_ml`, and is warned on the start page and the warnings
   list, never refused (zero is an allowed size, REW-09). Task 5's
   `test_an_amount_below_one_dose_pays_nothing_and_is_warned`.
3. **A restart after a crash mid-run with every rule in play.** The chance picks replay (each trial's draw is seeded by
   the run's seed and the trial's number, Call 4), the streak and schedule counts are rebuilt from the trial lines, the
   token balance is the last line's `end` plus hand tokens after it, and the day's fluid equals the sum of `fluid_ml`.
   Task 13's `test_a_resume_rebuilds_the_picks_the_counts_and_the_days_fluid`; Task 16's
   `test_a_resume_restores_the_balance_from_the_last_line_and_the_hand_rows_after_it`.
4. **A kill between a boundary exchange's bank row and its pour.** After the restart its tokens stay spent, its fluid
   is charged once and never received twice, and it is not paid again. Task 16's
   `test_a_kill_between_the_bank_row_and_the_dose_leaves_it_spent_charged_once_never_repaid`.
5. **`sizes_added.jsonl` damaged or duplicated.** A torn last line (P38), a row that is not JSON, or a name also in
   `bounds.py` refuses the load with the file and the line; a later ask appends on a fresh line, never onto the torn
   one. Task 5's `test_a_row_after_a_torn_line_starts_its_own_line`, Task 7's
   `test_load_bounds_refuses_a_torn_row_and_a_name_in_both_files`.

## Calls taken in this plan

1. **Reward setting names** are `reward:<size>:<field>` (`multiple`, `ml`, `form`, `groups`, `gap_s`, `delay_s`) and
   `reward:rule:<rule>:<field>` (`one_in`, `after`, `every`, `every_s`), and the token ones `reward:tokens:<field>`
   (`gain:<rule>`, `loss:<rule>`, `every`). The colon keeps them from any task `Param`'s name.
   `declarations.is_reward_setting(name) -> bool` (Task 2; `sizes` re-exports it) is the one test of the namespace.
   `tokens:max_balance` and
   `tokens:debt_warn_trials` are ordinary task settings (T9; token §7).
2. **The default size's table key carries the pick.** `Table.named[default]` is the picked size's entry, whose `size`
   is the picked name and `why` the rule's; every other declared size is under its own name with `why` `"named"`. So
   `Reward("reward_correct")` pays the jackpot on a jackpot trial with no change to the loop.
3. **A chair rig's rewards on the Python loop are in mL: "mL only until the engine"** (the PI, 2026-12-19). The
   kiosk has a dose calibration (`kiosk.DoseCalibration`); a chair rig has none today, and its pump on the Python loop
   is `welfare.Simulated` or `Absent`. Where `ml_per_dose` is `None`, an entry is in mL with `doses: null`, not
   rounded, and the 15-dose limit is not applied; every maximum is enforced as today (`Bounds.cap`,
   `Bounds.check_amount`). The start page says so in one line. Whole doses and the 15-dose limit reach the chair rig
   in Stage E, with its dose calibration and the engine's pacer.
4. **A chance draw is seeded per trial**: `random.Random(f"reward:{seed}:{run}:{trial_number}:{rule}")`, so a resume
   and a replay draw the same picks without restoring generator state.
5. **In-trial exchanges (full row, cash-out) wait for Stage E.** Token §17 orders them with the engine; on the Python
   loop a task declaring either trigger is refused at load in a sentence naming the Rust engine, as pulses and delays
   are (reward §10). Every N trials and end of block are paid at the boundary on the Python loop (Stage C).
6. **The wait for the pour and the exchange are whole modules** (`pour.py`, `exchange.py`), each holding exactly the
   approved function(s) and their constants, so no helper they call is off the list. Their call sites in `taskd` and
   `kiosk` are thin and off the list, by the same reasoning as item 13. Task 20's summary says so for the PI.
7. **A missing size on a kiosk lane** fails its pre-flight item with the sentence naming `subjects/<animal>/bounds.py`;
   the ask's form is the rig console's. A `wlx run` session (no console) refuses at start with the same sentence. The
   kiosk page's form is a backlog line filed in Task 11.
8. **The screen's token row draws `max(balance, 0)` tokens** (token §8 says nothing of a balance below zero); the
   console shows the signed balance.
9. **A fixed exchange spends the whole positive balance; a per-token one spends**
   `min(balance, floor(maximum / per_token), floor(15 × ml_per_dose / per_token))` (token §6's worked example). At a
   balance of 0 or below nothing is exchanged and no row is written.

## Steps, the same in every task

- [ ] **Step 1:** write the task's tests; run them; read `N failed`, not `N errors` (an import error proves nothing).
- [ ] **Step 2:** implement to the Interfaces block.
- [ ] **Step 3:** run the task's tests; all pass.
- [ ] **Step 4:** the docs the task names; for a welfare task, append its changed items to `awaiting-review.txt` and
  write its numbered items for the PI into the ledger's `welfare-summary.md` (one line each, plain words); then the
  Global Constraints chain, ending in the task's commit message.

---

## Stage A: declarations and rules (no welfare-listed code)

### Task 1: `task.Reward` compares by the size it names (XC-342)

**Files:** modify `wl_xcon/task.py` (`Reward`), `docs/backlog.md` (closes XC-342); test `tests/test_reward_equality.py`.

**Interfaces:** Produces `Reward.__eq__`, `Reward.__hash__` and `Reward.__repr__` keyed on `ref.name`; `Reward` still
refuses a number (`TypeError`).

**Tests:** `test_two_rewards_naming_different_sizes_differ` (`Reward("reward_correct") != Reward("reward_big")`, their
hashes differ, a set of the two has two members); `test_two_rewards_naming_one_size_are_equal`;
`test_tasks_differing_only_in_a_rewards_name_have_different_content_hashes` (`declarations.content_hash`);
`test_reward_still_refuses_a_number`; `test_the_training_variant_still_compares_its_reward` (the existing
`test_the_training_variant_is_the_search_task_with_ordinary_colors` sees a changed name).

**Commit:** `Compare task.Reward by the size it names (closes XC-342)`.

### Task 2: The reward declaration and its load checks

**Files:** modify `wl_xcon/task.py` (the declaration types; `Task.rewards`), `wl_xcon/check.py`,
`wl_xcon/declarations.py` (meanings for sizes and reward settings: a consequence, as `reward_correct`'s; the content
hash covers the declaration); test `tests/test_reward_declaration.py`.

**Interfaces:**
- Produces, in `task.py`, frozen dataclasses with field equality:
  - `Pour()`; `Pulses(groups: int, gap_s: float)`.
  - `Size(name: str, base: str | None = None, multiple: float | None = None, ml: float | None = None,
    form: Pour | Pulses = Pour(), delay_s: float = 0.0)`: independent (`base` and `multiple` `None`), linked (both
    set), or task-defined (`ml` set; only in a `"task"` declaration).
  - Rules, each with a `name: str` and the `size: str` it picks: `ByCondition(name, pays: dict[str, str])` (condition
    name to size), `ByChance(name, size, one_in: int)`, `ByStreak(name, size, after: int)`,
    `BySchedule(name, size, every: int | None = None, every_s: float | None = None,
    trials: dict[str, tuple[int, ...]] | None = None)` (exactly one of the three; `trials` by block name, places from 1).
  - `Rewards(kind: str, sizes: tuple[Size, ...], default: str, rules: tuple[Rule, ...] = ())`, `kind` the word
    `"animal"` or `"task"`, required, never inferred.
  - `Task.rewards: Rewards | None = None`; `None` is `Rewards("animal", (Size("reward_correct"),),
    "reward_correct")` (`task.ANIMAL_DEFAULT`).
- Produces `check.check_task` refusals (each a finding with a sentence): `kind` not one of the two words; a size
  declared twice; `default` or a rule's size not declared; a `Reward` naming an undeclared size (a task with
  `rewards=None` may name only `reward_correct`, as today); a linked size whose base is linked or undeclared, or whose
  multiple is not finite and above zero; an `ml` in an `"animal"` declaration, or a size without `ml` in a `"task"`
  one; `ml`, `gap_s`, `delay_s` not finite or negative; `groups` not a whole number from 1; `one_in`, `after`,
  `every` not whole from 1; `every_s` not finite or negative; a `ByCondition` naming a condition the task lacks.
  **On the Python loop** (every load until Stage E), a size whose form is `Pulses` or whose `delay_s` is above 0:
  `"<size> sets <pulses|a delay>, which needs the Rust trial engine's pacer (ADR-0015); on today's loop it would pay
  one pour at once while the record said otherwise, so the task is refused"`. A `delay_s` above 10 is a warning
  `"<size>'s delay is <D> s, past 10 s"` (the PI's "No top, warn past 10 s").
- The C3 refusals stand: a condition, factor, draw or staircase giving a number to a size or a reward setting is
  refused by name (`declarations.BOUNDED` widened by `declarations.is_reward_setting`, Call 1, defined here).

**Tests:** `test_a_task_with_no_declaration_is_the_animals_sizes_paying_reward_correct`;
`test_the_five_reference_tasks_and_the_popout_search_load_unchanged` (by path, `WLX_REQUIRE_XTASKS`);
`test_a_task_declaring_both_kinds_is_refused` (an `ml` in an animal declaration; a size without `ml` in a task one);
`test_each_malformed_declaration_is_refused_with_its_sentence` (parametrized over every refusal above);
`test_a_linked_size_cannot_be_the_base_of_another`; `test_a_condition_naming_an_undeclared_size_is_refused`;
`test_a_condition_factor_draw_or_staircase_giving_a_size_a_number_is_still_refused` (the C3 refusals, each kind);
`test_pulses_or_a_delay_are_refused_on_the_python_loop_naming_the_rust_engine`;
`test_a_delay_past_10_s_is_warned_never_refused` (at 10.0 no warning; at 10.5 one; at 3600 one, no refusal);
`test_the_declaration_changes_the_content_hash`.

**Commit:** `Declare a task's reward sizes and the rules that pick them`.

### Task 3: The rules: which size a trial pays

**Files:** create `wl_xcon/rewardrules.py` (off the welfare list: it picks a name, never an amount, item 6); test
`tests/test_reward_rules.py`.

**Interfaces:**
- Consumes Task 2's rules; the counting table (`task.Counting`) through `Tally`.
- Produces `Pick(size: str, why: str)` and `pick(rewards: Rewards, settings: Mapping[str, object], at: Moment) ->
  Pick`, pure: rules in order, the first that applies wins, none applying gives `Pick(default, "default")`.
  `Moment(seed: int, run: int, trial: int, condition: str, block: str, place_in_block: int, paid_in_row: int,
  paid_trials: int, run_seconds: float, last_timed_pick_s: float | None)`. The streak and schedule counts are kept by
  `Tally(counting: Counting)` with `after(outcome: Outcome, paid: bool) -> None` (a streak breaks on exactly what the
  counting table counts wrong, aborts and no-responses among them; the PI, 2026-12-07) and
  `rebuild(lines: Iterable[dict]) -> Tally` from trial lines for a resume.
- `why` strings, exactly: `condition <name>`, `chance 1 in <N>`, `streak of <K>`, `schedule every <N>`,
  `schedule every <T> s`, `schedule list`, `default`. Settings override the declaration's numbers by Call 1's names.
- Chance per Call 4. A timed schedule picks the next paid trial at or after each multiple of T seconds of the run.

**Tests:** `test_by_condition_pays_each_conditions_size`; `test_chance_1_in_20_picks_the_trials_the_seed_predicts`
(fixed seed, 2,000 trials: the picked trials equal those `random.Random(...)` named by Call 4 predicts, and a second
run gives the same); `test_a_streak_of_k_counts_what_the_counting_table_counts_wrong` (abort and no-response break it;
a fixation break before the stimulus, where the table says owed, follows the table);
`test_schedule_every_n_every_t_and_a_block_list_pick_their_trials`; `test_the_first_rule_that_applies_wins`;
`test_none_applying_picks_the_default`; `test_a_setting_overrides_the_declared_number`;
`test_rebuild_from_lines_gives_the_tally_the_run_had`.

**Commit:** `Pick each trial's reward size by condition, chance, streak or schedule`.

## Stage B: sizes on the Python loop

### Task 4: One capping rule, one delivery check, one way to add a size (items 1, 2)

**Files:** modify `wl_xcon/bounds.py` (welfare-listed whole); test `tests/test_bounds_cap.py`.

**Interfaces:** Produces, in `Bounds`:
- `cap(name: str, amount: float) -> tuple[float, bool]`: `(min(amount, maximum), amount > maximum)`; refuses
  (`Exceeded`) an unknown name and a non-magnitude (`_magnitude`).
- `check_amount(name: str, amount: float) -> None`: refuses (`Exceeded`, nothing moved) an unknown name, a
  non-magnitude, and an amount past the maximum, its sentence naming the size, the amount and the maximum.
- `add(name: str, value: float, maximum: float, unit: str, by: Actor, at: float) -> None`: a person-added size
  (reward §8); refuses a name that exists, a non-magnitude, a value past its maximum; `validate` still refuses to
  create one.
- The module docstring's "A task cannot name a magnitude at all" bullet rewritten to item 1's rule: `Reward` takes a
  name only; amounts live in one declared table; every amount is capped at load and checked at delivery under a
  maximum a person set.

**Tests:** `test_cap_returns_the_maximum_and_a_flag_past_it_and_the_amount_below_it`;
`test_cap_and_check_amount_refuse_an_unknown_name_and_nan_inf_and_negative`;
`test_check_amount_refuses_past_the_maximum_and_moves_nothing`; `test_check_amount_accepts_exactly_the_maximum`;
`test_add_refuses_an_existing_name_a_bad_number_and_a_value_past_its_maximum`;
`test_validate_still_refuses_to_create_a_name`.

**Welfare:** items 1, 2. Appends `bounds.py` to `awaiting-review.txt`.

**Commit:** `Cap, check and add reward sizes in bounds (the PI's items 1 and 2, design approved 2026-12-19)`.

### Task 5: The trial's size table (items 6, 10's writer)

**Files:** create `wl_xcon/sizes.py` (to be welfare-listed whole in Task 20); modify `docs/design/architecture.md`
(the module's contract, outside the welfare section's summary, which Task 20 changes),
the reversal's documents (S1 §2.3, S8 §4 and REW-02 in `docs/references/decisions.md`, each pointing at item 1's
rule); test `tests/test_sizes.py`.

**Interfaces:**
- Consumes `Bounds.cap`, `Bounds.check_amount` (Task 4); `Rewards`, `Size` (Task 2); `Pick` (Task 3);
  `welfare.dose_ml`, `welfare.DOSES`.
- Produces:
  - `MOST_DOSES = 15` (wl-juicer's queue; `bridge.QUEUE`, a test holds them equal).
  - `Entry` (frozen): `size: str, kind: str, why: str, ml: float, uncapped_ml: float, exact_ml: float, capped: bool,
    doses: int | None, form: str ("pour" | "pulses"), groups: tuple[int, ...], gap_s: float, delay_s: float,
    spent: int = 0` (tokens an exchange entry spends, Task 16), and `as_record(at: float) -> dict` giving reward §13's
    `rewards[]` keys exactly.
  - `Table` (frozen): `named: Mapping[str, Entry]` (Call 2), `exchange: Mapping[int, Entry]` (balance to entry,
    empty until Task 16), `most_doses: int | float`; `entry(ref) -> Entry` raising `KeyError` for a name not in it.
  - `build(rewards: Rewards, settings: Mapping[str, object], bounds: Bounds, pick: Pick, *,
    ml_per_dose: float | None) -> Table`.
  - `now(name: str, rewards: Rewards, settings, bounds, *, ml_per_dose, why: str = "hand") -> Entry`: one size at
    its current amount, for the hand reward.
  - `warnings(table: Table, rewards: Rewards, bounds: Bounds) -> tuple[str, ...]`: each cap and each zero-dose size.
  - `check_setting(rewards: Rewards, bounds: Bounds, name: str, value: object) -> str | None`: refuses (`Exceeded`)
    what item 7 refuses; returns a warning sentence or `None`.
  - `defaults(rewards: Rewards) -> dict[str, object]` by Call 1's names (Task 16 adds the token ones).
  - `ADDED = "sizes_added.jsonl"`; `read_added(path: Path) -> tuple[Added, ...]` and
    `write_added(path: Path, added: Added) -> None` (item 10's writer): `Added(name, value, maximum, unit, by: Actor,
    at: float, run: int | None, warned_high: bool)`; the write starts a fresh line after a torn one (P38) and syncs.
- The amount rules (reward §7, §9, §10; token §6): an independent animal size pays its entry's value; a linked one
  base value times multiple; a task one its `ml` (or the person's changed amount). Each through `Bounds.cap` against
  the same name's maximum, then, with a calibration, rounded **down** to whole doses (`exact_ml` before, `ml` after,
  never up), then capped at `MOST_DOSES` (`capped` true when either cap bit). Units: a kiosk's sizes are in doses,
  so a value, a multiple's product and an `ml` converted at `ml_per_dose` are compared in doses. **Refused at build**
  (`Exceeded`, the run does not start): a size with no maximum, and with a calibration a size whose **maximum** is more
  than `MOST_DOSES` doses. Pulses: doses split into `groups`, the remainder to the earlier groups. Without a
  calibration, Call 3.

**Tests:** `test_base_035_times_2_against_06_pays_06_uncapped_07_capped_and_warns_1_7_times` (a calibration whose
dose divides 0.6 mL; the warning is exactly "reward_big is capped at its maximum, 0.60 mL: 1.7 times reward_correct,
not the 2 times set."); `test_lowering_the_base_lifts_the_cap_at_the_next_boundary` (two builds);
`test_a_computed_amount_pays_the_whole_doses_below_never_above` (a sweep of 1,000 amounts and three calibrations:
`ml <= exact_ml`, `exact_ml - ml < ml_per_dose`, `ml` a whole number of doses);
`test_an_amount_below_one_dose_pays_nothing_and_is_warned`; `test_a_task_amount_past_the_maximum_pays_the_maximum_and_is_warned` (the sentence "set by the
task at 0.50 mL; this animal's maximum is 0.30 mL; it will pay 0.30 mL");
`test_a_size_whose_maximum_is_past_15_doses_is_refused_at_build`; `test_a_computed_amount_past_15_doses_is_capped_and_marked`;
`test_pulses_split_with_the_remainder_early`; `test_the_default_key_carries_the_pick_and_other_sizes_are_named`; `test_a_size_with_no_maximum_is_refused`;
`test_without_a_calibration_entries_are_ml_with_no_doses`;
`test_most_doses_is_bridge_queue`; `test_a_row_after_a_torn_line_starts_its_own_line`;
`test_read_added_refuses_a_row_that_is_not_json_naming_the_line`.

**Welfare:** items 6, 10 (the writer). New code; nothing to append.

**Commit:** `Build each trial's size table: capped, whole doses, at most 15 (the PI's item 6, approved 2026-12-19)`.

### Task 6: The pump's charge and the reward's route take the table (items 3, 4, 5)

**Files:** modify `wl_xcon/welfare.py` (welfare-listed whole: `Welfare.deliver`, `Welfare.deliver_doses`, `Rig`),
`wl_xcon/kiosk.py` (`Kiosk.charge`, listed; `_Charged.reward` passes the name unchanged; `_most_paid` and `_pays` read
the lane's table), `wl_xcon/taskd.py` (the boundary builds `Session.table` and gives it to the rig), `wl_xcon/run.py`
(`Effects.reward`'s docstring), every test calling `deliver(ref, ...)`; test `tests/test_reward_delivery.py`.

**Interfaces:**
- Consumes `sizes.Entry`, `sizes.Table`, `sizes.build`, `rewardrules.pick`, `Bounds.check_amount`.
- Produces:
  - `Welfare.deliver(entry: Entry, wall_now: float) -> float`: `bounds.check_amount(entry.size, entry.ml)` (doses
    unit still refused here), then charge, pump, `last_delivery_wall_at`, as today. A refused entry charges and gives
    nothing; the run ends as a fault, as an exception in `deliver` ends it today.
  - `Welfare.deliver_doses(entry: Entry, ml_per_dose, wall_now, *, dose, ledger) -> float`: the entry's whole
    `doses`, re-checked with `check_amount(entry.size, entry.doses)` in doses; otherwise as today.
  - `Rig.table: Table | None` (set by `Session` at the boundary); `Rig.paid: list[tuple[Entry, float]]` (cleared at
    the boundary; one reference appended per reward). `Rig.reward(ref: str, table: Table | None = None) -> Entry`:
    resolves `ref` in `table or self.table`, refusing (`Exceeded`, nothing charged) a name not in it or no table.
  - `Kiosk.charge(binding, ref) -> float`: resolves `ref` in the bound lane's `session.table` and calls
    `deliver_doses(entry, ...)`; refusals as today plus a name not in the table.
  - `Session.table: Table` and `Session.pick: Pick`, built after `_apply_staged` and before the trial starts, with
    `Session.ml_per_dose() -> float | None`: a lane's kiosk calibration's, `None` on a rig (Call 3).
  - The run's start pre-flight builds the first trial's table once; a refusal (a maximum past 15 doses; a missing
    maximum is Task 11's item) fails the task-checks item with its sentence, so the run does not start.

**Tests:** `test_deliver_refuses_an_amount_past_its_maximum_even_from_a_wrong_table` (a hand-built entry past the
maximum: nothing charged, nothing pumped, the run ends a fault); `test_rig_refuses_a_name_not_in_the_trials_table`;
`test_a_trials_reward_pays_the_tables_entry_not_the_bounds_value`;
`test_a_jackpot_trial_pays_the_jackpot_through_reward_correct`; `test_a_reward_naming_another_size_is_never_replaced_by_a_rule`;
`test_a_pick_the_outcome_never_uses_pays_nothing`; `test_kiosk_charge_takes_whole_doses_from_the_lanes_table_and_rechecks_the_maximum`;
`test_most_paid_counts_the_tables_doses`; `test_an_eased_trial_pays_what_its_rule_picks` (reward §6);
`test_a_maximum_past_15_doses_fails_the_run_start_with_its_sentence`;
`test_the_session_delivers_reward_through_the_table_every_time` (the path,
not the piece: a simulated session, a spy on `check_amount` called once per reward).

**Welfare:** items 3, 4, 5. Appends `welfare.py` and `kiosk.Kiosk.charge`.

**Commit:** `Charge and route each reward from the trial's size table (the PI's items 3-5, design approved 2026-12-19)`.

### Task 7: The limits loader reads the sizes people added (item 9)

**Files:** modify `wl_xcon/cli.py` (`_load_bounds`, listed); test `tests/test_load_bounds_added.py`.

**Interfaces:** `_load_bounds(path: Path) -> Bounds` also reads `path.parent / sizes.ADDED` when present
(`sizes.read_added`), adding each row through `Bounds.add`; refuses (`SystemExit`, naming the file and line) a name in
both files, a torn or unreadable row, and a row `Bounds.add` refuses.

**Tests:** `test_load_bounds_adds_each_added_row`; `test_load_bounds_refuses_a_torn_row_and_a_name_in_both_files`;
`test_load_bounds_without_the_file_is_unchanged`; `test_a_session_started_after_an_ask_has_the_added_size`.

**Welfare:** item 9. Appends `cli._load_bounds`.

**Commit:** `Read the sizes people added beside an animal's limits (the PI's item 9, design approved 2026-12-19)`.

### Task 8: Reward settings and task amounts change between trials (item 7)

**Files:** modify `wl_xcon/taskd.py` (`Session.set`, listed; `_apply_staged` and `Session.resume`, off the list, apply
and restore them; `_revert`, `_hand_back`, presets and carry refuse them), `wl_xcon/link.py` (the `parameters` card
carries reward settings), `docs/references/decisions.md` (REW-11 extended to reward settings); test
`tests/test_reward_settings.py`.

**Interfaces:**
- `Session.set(name, value, by)`: a name with `sizes.is_reward_setting` goes through its type guard and
  `sizes.check_setting` (a multiple finite above zero; `one_in`, `after`, `every` and `groups` whole from 1;
  `gap_s`, `delay_s`, `every_s` finite, not negative; a delay past 10 s warned; a task amount past its maximum refused,
  `"<size> may not exceed <max> mL for <animal> (asked for <v>); the previous value stands"`), then staged as a
  bounded change is. The ceiling branch is unchanged.
- `Session.task_amounts_changed_from: int | None`: the first trial a person's change to a task amount applied to;
  never cleared in the session.
- Change rows: `parameter_changes.jsonl` gains one per reward setting with `was`, `now`, `by`, the first trial, and
  `departs_from_task: true` for a task amount.

**Tests:** `test_each_reward_setting_is_checked_when_offered_and_applied_at_the_next_boundary`;
`test_a_base_change_applies_at_the_next_boundary_never_inside_a_trial` (trial N pays the old amount);
`test_a_persons_task_amount_past_the_maximum_is_refused_and_nothing_moves`;
`test_a_task_amount_change_marks_the_session_from_its_trial_and_stays_after_setting_it_back`;
`test_lowering_any_size_or_setting_is_never_refused_for_being_a_reward_change`;
`test_a_reward_setting_is_refused_as_a_draw_factor_staircase_preset_revert_and_hand_back`;
`test_a_delay_past_10_s_set_from_the_console_is_warned_and_applied`; `test_a_resume_restores_the_reward_settings`.

**Welfare:** item 7 (item 13: `_apply_staged` and `resume` stay off the list). Appends `taskd.Session.set`.

**Commit:** `Change reward settings and task amounts between trials (the PI's item 7, design approved 2026-12-19)`.

### Task 9: The trial line, the run's start row and the label in the record

**Files:** modify `wl_xcon/record.py` (`SessionRecord.trial`, the run's start row), `wl_xcon/taskd.py` (the line's new
fields from `Rig.paid`), `wl_xcon/resume.py` (reads them, optional), `tools/fuzz_sessions.py` (writes them),
`docs/pending-wl-preproc-amendments.md` (the ask below), a wl-xonline note in its pending section of the same style
(`docs/pending-wl-xonline-amendments.md`, new; since 2026-12-25 `docs/pending-wl-xlivefeed-amendments.md`); test `tests/test_reward_record.py`.

**Interfaces:** Every trial line gains `reward_sizes` (`"animal"` | `"task"`), `rewards` (`Entry.as_record(at)` per
paid reward, in order), `task_amounts_changed` (true from Task 8's trial on, absent before), `pour_wait_s` (Task 12
fills it; `null` until then). `params` never carries a size. The run's start row gains `rewards`: the kind, each size
with amount, maximum, base and multiple, form and delay, and the rules with their settings.

**The ask to wl-xpreproc** (dated section, 2026-12-19, reward §14, §20): read the optional trial-line fields
`reward_sizes`, `rewards` (each `size`, `kind`, `why`, `ml`, `uncapped_ml`, `exact_ml`, `capped`, `doses`, `form`,
`groups`, `gap_s`, `delay_s`, `at`), `task_amounts_changed`, `pour_wait_s` and, after Stage C, `tokens`
(`rigtrials.py`'s `OPTIONAL`); put each reward's size, why, paid and uncapped amounts and cap in the NWB trial table
(`nwb/trial_record.py`, beside `fluid_ml`); read the start row's `rewards` and `tokens` declarations, the change rows
for reward settings (`departs_from_task`), the `controls.jsonl` hand-reward fields `kind`, `uncapped_ml`, `capped`
and the hand-token rows; name the four token codes once wl-xtasks allocates them. `fluid_ml` is unchanged in meaning.

**Tests:** `test_every_line_carries_the_label_and_each_paid_reward_in_order`;
`test_fluid_ml_equals_the_sum_of_rewards_ml_on_every_line` (a 500-trial simulated session with every rule in play);
`test_params_never_carries_a_size`; `test_the_start_row_records_the_whole_declaration`;
`test_the_fuzzer_writes_lines_wl_xpreproc_reads` (`WLX_REQUIRE_PREPROC`).

**Commit:** `Record each reward's size, why and cap on the trial line`.

### Task 10: The hand reward gives any size the session uses (item 8)

**Files:** modify `wl_xcon/link.py` (`ManualReward.size: str | None = None`; `SCHEMA` the next number free at merge),
`wl_xcon/serve.py` (`parse_command` reads `size`), `wl_xcon/taskd.py` (`_manual_reward`, listed; `_command`'s held
pass-through, listed, passes `command.size`), `wl_xcon/web.py` (the list beside the button),
`docs/references/decisions.md` (REW-13 revised); tests `tests/test_hand_reward_sizes.py`, `tests/test_hand_reward_page.py` (browser).

**Interfaces:** `Session._manual_reward(by, index, held, size: str | None = None)`: `None` gives
`MANUAL_REWARD_ENTRY`; a name must be in `Session.sizes_used` (the sizes in the tables of the session's runs so far;
between runs, the last run's) or is refused, nothing given; its amount is `sizes.now(name, ..., why="hand")`, paid
through `Rig.reward(name, table)`; the `controls.jsonl` row adds `kind`, `uncapped_ml`, `capped`. Every other refusal
unchanged. A kiosk's manual reward is unchanged.

**Tests:** `test_the_button_gives_reward_correct_by_default`;
`test_a_named_size_the_session_uses_is_given_at_its_capped_amount_and_named`; `test_a_size_the_session_has_not_used_is_refused_and_nothing_given`;
`test_a_linked_size_by_hand_pays_its_capped_amount`; `test_the_held_pass_through_carries_the_size`;
`test_the_list_beside_the_button_shows_each_size_and_amount_uncut_at_1024_1280_1440`.

**Welfare:** item 8. Appends `taskd.Session._manual_reward` and
`taskd.Session._command: the held pass-through`.

**Commit:** `Give any size the session uses by hand (the PI's item 8, design approved 2026-12-19)`.

### Task 11: The ask for a missing size (item 10)

**Files:** modify `wl_xcon/preflight.py` (`missing_sizes`, new, to be listed in Task 20), `wl_xcon/service.py`
(`_preflight` takes the item; a new handler of `link.AddSize` writes through `sizes.write_added` and `Bounds.add`; not
`_start`), `wl_xcon/link.py` (`AddSize(by, name, value, maximum, accept_high: bool)`), `wl_xcon/web.py` (the form in
the run's start pre-flight), `wl_xcon/cli.py` (`wlx run` refuses, Call 7), `wl_xcon/kiosk.py` (a lane's item fails,
Call 7), `docs/backlog.md` (the kiosk page's form); tests `tests/test_missing_size.py`,
`tests/test_missing_size_page.py` (browser).

**Interfaces:** `preflight.missing_sizes(task: Task, bounds: Bounds) -> PreflightItem`: `FAIL` naming each size the
task pays (including exchange sizes) with no maximum, else `PASS`; `preflight.gate` unchanged (fail blocks). The
handler refuses a non-magnitude, a value past the maximum, a unit not the animal's other reward entries' (mL on a rig,
doses on a kiosk), a name that exists, and a maximum above 10 mL unless `accept_high`, whose refusal says
`"a maximum of <M> mL per reward is above 10 mL, the runaway bound (REW-03); accept the warning to save it"`.

**Tests:** `test_a_run_paying_a_missing_size_cannot_start_until_a_person_answers`;
`test_the_row_records_who_and_when_and_the_run`; `test_the_next_run_does_not_ask_again`;
`test_a_maximum_above_10_ml_is_saved_only_with_its_warning_accepted_and_names_who`;
`test_a_negative_nan_inf_or_below_its_value_maximum_is_refused`;
`test_wlx_run_refuses_a_missing_size_with_its_sentence`; `test_a_kiosk_lane_with_a_missing_size_fails_its_item`; `test_the_form_fits_uncut_at_1024_1280_1440`.

**Welfare:** item 10. New code; nothing to append.

**Commit:** `Ask a person for a size the animal's limits lack (the PI's item 10, approved 2026-12-19)`.

### Task 12: The next trial waits for the pour (item 11)

**Files:** create `wl_xcon/pour.py` (to be listed whole in Task 20); modify `wl_xcon/welfare.py` (`Simulated` takes
an optional pace and says when it finishes; `Absent` refuses), `wl_xcon/bridge.py` (`Pump.pouring_s()`, unlisted,
from `_drained_at`), `wl_xcon/taskd.py` (`Session._await_pour` at the boundary, off the list), `wl_xcon/kiosk.py`
(`_room` asks `pour.finished`), `docs/backlog.md` (a measurement of the real wait, `tools/` and `docs/measurements/`);
test `tests/test_pour_wait.py`.

**Interfaces:**
- `pour.MARGIN_S` (the builder proposes a figure, "(engineering default, unmeasured)", and Task 19's summary asks
  the PI to approve it: item 11). `pour.bound_s(doses: int | None, dose_s: float, delay_s: float) -> float`: the
  doses' design time plus the delay plus `MARGIN_S`. `pour.finished(pump) -> bool`;
  `pour.wait(pump, clock: Callable[[], float], bound_s: float, idle: Callable[[float], None]) -> Poured | NotPoured`:
  `Poured(waited_s: float)` or `NotPoured(sentence: str)` past the bound, commanding nothing.
- A pump's `pouring_s() -> float` (seconds of pour still owed; 0.0 when done). `Simulated(pace_s_per_dose=None)`
  finishes at once unless given a pace; the chair rig's pace is wl-juicer's design figure, cited.
- `Session._await_pour(index)`: after a trial's rewards and any boundary exchange, before the next trial; `NotPoured`
  pauses the session (`System("pump")`) with the sentence `"the pump has not finished the last reward after <S> s;
  nothing more is commanded until it has"` on the warnings list; `Poured.waited_s` is the next line's `pour_wait_s`.

**Tests:** `test_no_trial_starts_while_a_simulated_pump_is_pouring`;
`test_a_pump_that_never_finishes_pauses_the_session_at_the_bound_and_commands_nothing_more`; `test_the_wait_is_recorded_on_the_line_of_the_trial_that_waited`;
`test_every_trial_starts_with_an_empty_queue_on_the_kiosk`; `test_a_kiosk_trial_waits_for_the_pour_not_for_room`.

**Welfare:** item 11. Appends nothing new (`welfare.py` is already listed as changed); `pour.py` is new.

**Commit:** `Hold the next trial until the pump has poured (the PI's item 11, approved 2026-12-19)`.

### Task 13: The label and the warnings on the console, and the long session

**Files:** modify `wl_xcon/web.py`, `wl_xcon/link.py` (the session header's label; the start page's sizes table),
`wl_xcon/warnlist.py` (the cap, zero-dose and delay warnings), `docs/design/architecture.md` (the console section);
tests `tests/test_reward_console.py` (browser), `tests/test_reward_soak.py`.

**Interfaces:** The start page, before a run: `"Reward sizes: the animal's (from <animal>'s limits)"` or
`"Reward sizes: set by the task"`, each size with its amount, its maximum and any cap, a capped one in the warnings'
color; a linked size's own value marked unused; on a chair rig, one line saying its rewards are in mL until the
Rust engine (Call 3). The header, all session: the label beside the fluid figures, and once
a task amount has changed `"set by the task, changed from trial <N>"`. Each warning from `sizes.warnings` and Task 2's
delay warning on the warnings list, accepted like any other before the run starts.

**Tests:** `test_the_label_shows_on_the_start_page_the_header_the_start_row_and_every_line_for_each_kind`;
`test_the_header_says_changed_from_trial_n_after_a_task_amount_change`;
`test_the_cap_warning_is_on_the_list_and_accepted_before_the_run`; `test_the_sizes_table_and_header_fit_uncut_at_1024_1280_1440`;
`test_a_resume_rebuilds_the_picks_the_counts_and_the_days_fluid` (a killed `wlx taskd` mid-run, every rule in play).

**Docs:** `docs/references/decisions.md` gains reward §19's ten rows, numbered from REW-19 (REW-17 and REW-18 are
taken on `rust-engine-design`), each with its basis as §19 words it; `test_references` holds their dates.

**Commit:** `Show whose reward sizes a session pays, and every cap, on the console`.

## Stage C: tokens on the Python loop

### Task 14: The token declaration and the `Token` action

**Files:** modify `wl_xcon/task.py` (`Token(count: int)`, `Exchange()`, `Tokens`), `wl_xcon/check.py`, `wl_xcon/run.py`
(`_emit` handles `Token` with the frame; `Effects.token(count: int, frame: int)`; `Unwired`, `Recorded`, `_PaidOnly`),
`docs/pending-wl-xtasks-amendments.md` (allocate `TOKEN_GAINED`, `TOKEN_LOST`, `TOKEN_EXCHANGED`, `HAND_TOKEN` in
4096-32767; token §16), S8 §4's "Tokens" row and REW-10 (T9: the maximum balance is a task setting); test
`tests/test_token_declaration.py`.

**Interfaces:** `Token(count: int)` and `Exchange()`, frozen with field equality (XC-342's lesson). `Tokens(gain:
dict[str, int], loss: dict[str, int], max_balance: int, debt: bool, triggers: tuple[Trigger, ...],
exchange: TokenExchange, look: TokenLook, debt_warn_trials: int)`; `gain` and `loss` keyed by an outcome's value;
`Trigger` one of `FullRow()`, `CashOut()`, `EveryN(n: int)`, `EndOfBlock()`; `TokenExchange(size: str, per_token:
bool)`; `TokenLook(shape: str ("disc" | "square"), color, at: Polar | tuple, size_deg: float, spacing_deg: float)`.
`Task.tokens: Tokens | None = None`. Refused at load: counts not whole, `max_balance` not whole from 1, an exchange
size not among the task's sizes, `Token` or `Exchange` in a task with no `Tokens`, and on the Python loop `FullRow` or
`CashOut` (Call 5, naming the Rust engine). `_most_paid` counts each `Exchange` and each positive `Token` as the
dearest exchange entry.

**Tests:** `test_token_and_exchange_compare_by_their_fields`; `test_each_malformed_token_declaration_is_refused`;
`test_in_trial_triggers_are_refused_on_the_python_loop_naming_the_rust_engine`;
`test_a_token_action_reaches_effects_with_its_frame`; `test_most_paid_counts_an_exchange_as_its_dearest_entry`.

**Commit:** `Declare a task's tokens: rules, triggers, look and exchange`.

### Task 15: The bank (off the list)

**Files:** create `wl_xcon/tokens.py`; modify `wl_xcon/welfare.py` (`Rig.token(count, frame)` passes to the bank; no
fluid), `wl_xcon/taskd.py` (one bank per run; `tokens:debt_warn_trials` warning); test `tests/test_token_bank.py`.

**Interfaces:** `Bank(tokens: Tokens, settings)`: `balance: int`; `change(count: int, frame: int | None, reason: str,
by: Actor | None = None) -> int` (the count taken); rows `Row(kind, count, reason, frame, by, spent=0, kept=0)` with
kinds `gain`, `loss`, `exchange`, `hand_give`, `hand_take`, `lost_at_end`, `refused` (token §5); a gain past
`max_balance` refused and recorded; a loss past zero without debt stops at zero, the rest `refused`; `trial_changes()
-> tuple[Row, ...]` since the boundary; `end_run(why) -> Row | None` (`lost_at_end`, no fluid; T5, written beside the
run's end row, never in `Service._end`). Outcome gains and losses apply at the trial's end, `Token` actions in the
frame. The debt warning: `"<animal>'s token balance has been at or below zero for <N> trials"` on the warnings list,
never a refusal (T7).

**Tests:** `test_every_lines_end_is_the_next_lines_start_plus_hand_tokens_between`;
`test_the_rows_sum_to_the_final_balance`; `test_a_loss_past_zero_without_debt_stops_at_zero_and_records_the_refused_part`;
`test_with_debt_the_balance_goes_below_zero`; `test_a_gain_past_the_maximum_balance_is_refused_and_recorded`;
`test_tokens_left_at_a_runs_end_or_a_switch_of_task_are_lost_and_no_fluid_is_paid`; `test_the_next_run_starts_at_zero`;
`test_the_debt_warning_appears_after_the_set_trials_and_never_stops_a_trial`; `test_service_end_is_unchanged` (its hash, read directly).

**Welfare:** T5, T7 (no listed code beyond `welfare.py`, already appended).

**Commit:** `Keep each run's token bank, every change a row`.

### Task 16: The exchange, and the boundary exchange (T1, T3, T6)

**Files:** create `wl_xcon/exchange.py` (to be listed whole in Task 20); modify `wl_xcon/sizes.py` (the exchange
entries, T2), `wl_xcon/preflight.py` (`missing_sizes` also names a missing exchange size; token §6),
`docs/references/decisions.md` (token §15's five rows, numbered after Task 13's), `wl_xcon/taskd.py` (the boundary
calls `exchange.at_boundary` before the line is written; `Session.resume` restores the balance, off the list),
`wl_xcon/resume.py`; test `tests/test_token_exchange.py`.

**Interfaces:** `sizes.build(..., exchange: TokenExchange | None = None, balances: range = range(0))` fills
`Table.exchange`: for each balance in `balances` from 1 (the trial's start balance to `max_balance`), one entry, capped
and in whole doses, `spent` by Call 9, `why` `"exchange"`; `sizes.defaults` adds Call 1's token settings.
`exchange.exchange(bank: Bank, rig: Rig, table: Table, frame: int | None) -> Entry | None` (T1): the
entry for `bank.balance` from `table.exchange`; the bank's `exchange` row (spent, kept) written **before** the reward is
commanded; paid through `Rig.reward`'s table lookup by balance (`Rig.exchange(balance) -> Entry`, refusing a balance
not in the table); `None` at a balance of 0 or below. `exchange.at_boundary(session, trigger: str) -> Entry | None`
(T3): every N completed trials (the counting table) and end of block; paid before the triggering trial's line is
written, so its `ml` is in that line's `fluid_ml` and `rewards` with `why` `"exchange"`; then `Session._await_pour`.

**Tests:** `test_six_tokens_at_0_1_against_0_4_pay_0_4_spend_four_keep_two_and_record_0_6_uncapped`;
`test_a_fixed_exchange_spends_the_whole_positive_balance`; `test_a_missing_exchange_size_fails_the_run_start`;
`test_an_exchange_never_pays_past_its_maximum_or_15_doses_at_any_balance`;
`test_the_bank_row_is_written_before_the_reward_is_commanded`; `test_a_boundary_exchange_is_in_the_triggering_lines_fluid_once`;
`test_every_n_and_end_of_block_pay_at_the_boundary_and_the_next_trial_waits_for_the_pour`;
`test_a_kill_between_the_bank_row_and_the_dose_leaves_it_spent_charged_once_never_repaid` (the real process killed at each step);
`test_a_resume_restores_the_balance_from_the_last_line_and_the_hand_rows_after_it`; `test_the_resumed_row_says_how_many_trials_changes_may_be_missing`.

**Welfare:** T1, T2 (`sizes.py`, new), T3, T6 (`Session.resume` and `resume.read` stay off the list: on T6 the PI
said "Leave it off", 2026-12-19). `exchange.py` is new.

**Commit:** `Exchange tokens for fluid through the size table (the PI's items T1 and T3, approved 2026-12-19)`.

### Task 17: Hand tokens (T4, off the list)

**Files:** modify `wl_xcon/link.py` (`HandTokens(by, count: int)`, negative to take), `wl_xcon/serve.py`,
`wl_xcon/taskd.py` (applied at the next boundary; between runs it waits for the next run), `wl_xcon/web.py` (give and
take beside the balance); tests `tests/test_hand_tokens.py`, `tests/test_hand_tokens_page.py` (browser).

**Interfaces:** a `controls.jsonl` row `kind: "tokens"`, with `by`, `at`, `count`, `balance` after, and a feed row; the
debt rule applies to a take; a full row reached by a hand token is Stage E's (Call 5).

**Tests:** `test_give_and_take_apply_at_the_next_boundary_and_are_recorded_with_who`;
`test_a_hand_token_between_runs_waits_for_the_next_run`; `test_a_take_below_zero_follows_the_debt_rule`; `test_a_hand_token_shows_on_screen`;
`test_the_controls_fit_uncut_at_1024_1280_1440`.

**Commit:** `Give or take tokens from the console, recorded with who`.

### Task 18: Tokens on the screen, the line and the codes

**Files:** modify `wl_xcon/run.py` (`_Loop` swaps among the token row's prebuilt stimuli), `wl_xcon/taskd.py` (the line's
`tokens`; the start and end rows; the codes), `wl_xcon/web.py` (balance, trials since the last exchange, debt
warning), `wl_xcon/record.py`; test `tests/test_token_record.py`.

**Interfaces:** At the boundary, one stimulus per count `0..max_balance` built from `TokenLook` (a row of discs or
squares, each position and size computed at its own place, never from a mean ppd; the PI, 2026-10-19); the frame picks
`max(balance, 0)` by index (Call 8). The line's `tokens`: `start`, `end`, `changes` (each `kind`, `count`, `reason`,
`frame`, and for an exchange `spent` and `kept`). The start row's `tokens` declaration; the run's end row's
`lost_at_end`. Codes `TOKEN_GAINED`, `TOKEN_LOST`, `TOKEN_EXCHANGED` on their frame, `HAND_TOKEN` at the boundary, from
the allocation by name; a task using tokens with any of them unallocated is refused at load naming wl-xtasks.

**Tests:** `test_the_drawn_count_equals_the_bank_on_every_frame` (from the frame log, a 500-trial session);
`test_a_negative_balance_draws_no_tokens_and_the_console_shows_it_signed`;
`test_each_line_carries_start_end_and_its_changes`; `test_each_code_is_strobed_on_its_frame`; `test_a_task_whose_token_codes_are_unallocated_is_refused`;
`test_no_frame_allocates_for_the_token_row`.

**Commit:** `Draw the token count from the bank and record it on every line`.

## Stage D: the PI's code review and the merge

### Task 19: The whole-build review, the hand sweep and the PI's numbered summary

**Steps:** one whole-build review (a fresh reviewer, the code and both designs, not this plan's conclusions); fix what
it finds, each fix through the chain; **then** the branch's one hand mutation sweep, in CI
(`gh workflow run ci.yml --ref reward-structure-design`, after the one push the PI approves right before his merge
ask), reading every shard's log to its closing line and its `SELECTION NOT INDEPENDENT` and `QUICK AND FULL
DISAGREE` lists; then the ledger's `welfare-summary.md` as **one numbered list for the PI**, in plain words, item by
item against the
approved designs: each listed item that `DIFFERS` (from `awaiting-review.txt`), each new one (`sizes.py`,
`preflight.missing_sizes`, `pour.py`, `exchange.py`), Call 6's thin call sites left off, `pour.MARGIN_S` for his
approval (the builder's proposed figure). The controller asks
him in the UI; nothing merges without his approval by name.

### Task 20: The manifest commit, at the merge

**Files:** `tests/welfare_manifest.json` (each changed item's hash and `approved`, naming his approval and its date;
four new items: `sizes.py` and `pour.py` and `exchange.py` as modules, `preflight.missing_sizes` as a function),
`docs/design/architecture.md` (the welfare section's list and its bold "In code, that is ..." summary, to agree with
the manifest), `docs/CHECKPOINT.md`, `docs/backlog.md` (closes XC-451 and XC-289; files what is deferred).

**Steps:** empty `awaiting-review.txt`; the chain with no deselection; `python3 tools/welfare_diff.py <main> HEAD` reads
`DIFFERS` with `manifest changed` naming the PI's approval for every changed item, `NEW` for the four, nothing else; the
commit message names his approval and its date. Then the paired wl-xtasks branch, CI on the final commit, and the merge
on his yes by name.

## Stage E: rewards and tokens on the Rust engine (waits on `rust-engine-build`'s merge)

Starts only after `rust-engine-build` is merged into `main` and `main` is merged here. It amends what that build made
(its Task 6, the form; its Task 12, `reward.rs`); its welfare items are reward item 12 and T8, reviewed at this stage's
own merge with a numbered summary, the same way as Tasks 19-20.

### Task 21: Form, pulses, gap and delay through the engine's pacer (item 12)

**Files:** modify `display/engine/src/reward.rs` (listed by the Rust build), the form's reward table (the size's name,
form, groups, gap, delay), the record entry (names the size), the Python side that builds the form from `sizes.Table`,
`wl_xcon/check.py` (lifts Task 2's refusal of pulses and delay when the engine runs the trial), the chair rig's dose
calibration (whole doses and the 15-dose limit on the chair rig, Call 3), the Rust design's §5.7 item 1 (computed amounts rounded down, a size read from the limits
still refused if not whole; reward §20).

**Tests:** `pacer_sends_p_groups_with_gap_g_after_delay_d_in_order`; `pacer_never_sends_more_than_the_queues_room`;
`a_pulsed_reward_is_one_reward_for_the_guard`; `pacer_carries_a_reward_past_the_trials_end`;
`the_record_entry_names_the_size`; `test_a_pulsed_reward_charges_its_total_once_before_its_first_dose`;
`test_a_kill_between_doses_leaves_it_charged_not_received`; `test_a_computed_amount_is_rounded_down_and_a_limits_value_not_whole_is_refused`.

### Task 22: Tokens in the engine, full row and cash-out (T8)

**Files:** `display/engine/src/reward.rs` (the in-trial balance; an exchange by the balance's index into the form's
exchange entries), the engine's token drawing (display code, off the list), the form and record (the bank's changes
returned with the trial), `wl_xcon/check.py` (lifts Call 5's refusal on the engine).

**Tests:** `exchange_pays_the_entry_for_the_balance_it_has`; `the_bank_changes_return_with_the_trials_record`;
`test_a_full_row_pays_in_the_trial_on_the_edge_that_filled_it`;
`test_a_cash_out_edge_pays_and_the_task_says_whether_the_trial_ends`; `test_a_full_row_from_a_hand_token_pays_at_that_boundary`;
`test_the_drawn_count_equals_the_bank_on_every_frame_on_the_engine`.
