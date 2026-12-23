"""Which size a trial pays: the reward rules (XC-451; the reward structure plan's Task 3; its
design's §6).

At each trial boundary `rewardrules.pick` reads the task's rules in order and the first that
applies picks the trial's size; none applying leaves the default. It picks a name, never an amount
(item 6), so it is off the welfare list. The streak and schedule counts are kept by
`rewardrules.Tally`, which counts a trial as the task's counting table counts it: a streak breaks on
exactly what the table counts wrong (the PI, 2026-12-07), and `rebuild` gives a resume the tally the
run had from its trial lines.

The new names are imported inside each test, so that before they exist a test fails rather than
erroring at collection.
"""

from __future__ import annotations

import math
import random

from wl_xcon.task import (
    COUNTED, OWED, SPENT, ByChance, ByCondition, BySchedule, ByStreak, Counting, Outcome, Rewards,
    Size,
)

SEED = 20261219
SIZES = (
    Size("reward_correct"),
    Size("reward_big", base="reward_correct", multiple=3.0),
    Size("reward_small", base="reward_correct", multiple=0.5),
)
#: A table that uses up a break after the stimulus, as a detection task's does.
TABLE = Counting(after_stimulus=SPENT, appears="stimulus")


def _rewards(*rules, default: str = "reward_correct") -> Rewards:
    return Rewards("animal", SIZES, default, tuple(rules))


def _at(trial: int = 1, *, condition: str = "a", block: str = "main", place: int = 1,
        in_row: int = 0, paid: int = 0, seconds: float = 0.0, last_timed: float | None = None,
        seed: int = SEED, run: int = 1):
    from wl_xcon.rewardrules import Moment

    return Moment(seed=seed, run=run, trial=trial, condition=condition, block=block,
                  place_in_block=place, paid_in_row=in_row, paid_trials=paid,
                  run_seconds=seconds, last_timed_pick_s=last_timed)


def test_by_condition_pays_each_conditions_size():
    from wl_xcon.rewardrules import Pick, pick

    rewards = _rewards(ByCondition("by_condition", {"easy": "reward_small", "hard": "reward_big"}))
    assert pick(rewards, {}, _at(condition="easy")) == Pick("reward_small", "condition easy")
    assert pick(rewards, {}, _at(condition="hard")) == Pick("reward_big", "condition hard")
    # A condition the rule does not name is left to the default.
    assert pick(rewards, {}, _at(condition="middle")) == Pick("reward_correct", "default")


def test_chance_1_in_20_picks_the_trials_the_seed_predicts():
    from wl_xcon.rewardrules import pick

    rewards = _rewards(ByChance("jackpot", "reward_big", 20))

    def picked(seed: int, run: int) -> list[int]:
        out = []
        for trial in range(1, 2001):
            chosen = pick(rewards, {}, _at(trial, seed=seed, run=run))
            if chosen.size == "reward_big":
                assert chosen.why == "chance 1 in 20"
                out.append(trial)
            else:
                assert chosen.why == "default"
        return out

    # The plan's Call 4: each trial's draw is seeded by the run's seed, the run, the trial's number
    # and the rule's name, so a resume and a replay draw the same trials.
    predicted = [trial for trial in range(1, 2001)
                 if random.Random(f"reward:{SEED}:1:{trial}:jackpot").randrange(20) == 0]
    first = picked(SEED, 1)
    assert first == predicted
    assert picked(SEED, 1) == first
    # A mirror of the formula cannot see a wrong rate (the controller's ruling F30): the count of
    # jackpots over 2,000 trials lies within five standard deviations of 1 in 20's mean.
    n, p = 2000, 1 / 20
    mean, sd = n * p, math.sqrt(n * p * (1 - p))
    assert mean - 5 * sd <= len(first) <= mean + 5 * sd
    # Another run of the session, or another seed, draws other trials.
    assert picked(SEED, 2) != first
    assert picked(SEED + 1, 1) != first


def _streak_after(table: Counting, outcome: Outcome | None, *, shown: bool = True) -> int:
    """The streak after three paid correct trials and then `outcome`, unpaid."""
    from wl_xcon.rewardrules import Tally

    tally = Tally(table)
    for _ in range(3):
        tally.after(Outcome.CORRECT, True)
    assert (tally.paid_in_row, tally.paid_trials) == (3, 3)
    tally.after(outcome, False, shown=shown)
    assert tally.paid_trials == 3
    return tally.paid_in_row


def test_a_streak_of_k_counts_what_the_counting_table_counts_wrong():
    from wl_xcon.rewardrules import Pick, pick

    # What the table counts wrong breaks it: an abort, no response, a wrong answer, a break after
    # the stimulus the table uses up (the PI, 2026-12-07: aborts and no-responses are wrong).
    for outcome in (Outcome.ABORT, Outcome.NO_RESPONSE, Outcome.WRONG_TARGET, Outcome.TARGET_BREAK,
                    Outcome.EARLY_ERROR, Outcome.CATCH_BREAK):
        assert _streak_after(TABLE, outcome) == 0, outcome
    # Where withholding is an answer, no response is a miss, counted, and breaks it too.
    assert _streak_after(Counting(after_stimulus=SPENT, withholding=True), Outcome.NO_RESPONSE) == 0
    # A fixation break before the stimulus is owed by the table, shown again: it follows the
    # table, neither adding to the streak nor breaking it; so do a lost tracker, a fault and a hang.
    for outcome in (Outcome.FIXATION_BREAK, Outcome.NO_FIXATION, Outcome.TRACKER_LOST,
                    Outcome.FAULT, None):
        assert _streak_after(TABLE, outcome) == 3, outcome
    # A break that ended the trial before its stimulus appeared is owed by the table, so it too
    # leaves the streak where it was.
    assert _streak_after(TABLE, Outcome.TARGET_BREAK, shown=False) == 3
    # And where the table owes a break after the stimulus, an abort follows the table.
    assert _streak_after(Counting(after_stimulus=OWED), Outcome.ABORT) == 3
    # A training table that counts a fixation break breaks the streak on one.
    training = Counting(after_stimulus=SPENT, outcomes={Outcome.FIXATION_BREAK.value: COUNTED})
    assert _streak_after(training, Outcome.FIXATION_BREAK) == 0

    rewards = _rewards(ByStreak("streak", "reward_big", 3))
    assert pick(rewards, {}, _at(in_row=2)) == Pick("reward_correct", "default")
    assert pick(rewards, {}, _at(in_row=3)) == Pick("reward_big", "streak of 3")
    assert pick(rewards, {}, _at(in_row=7)) == Pick("reward_big", "streak of 3")


def test_schedule_every_n_every_t_and_a_block_list_pick_their_trials():
    from wl_xcon.rewardrules import Pick, Tally, pick

    # Every Nth paid trial: a pick on a trial that ends unpaid stays for the next one, so the
    # jackpot is paid on the 3rd, 6th and 9th paid trials whatever falls between.
    rewards = _rewards(BySchedule("every3", "reward_big", every=3))
    tally = Tally(TABLE)
    outcomes = [Outcome.CORRECT, Outcome.CORRECT, Outcome.WRONG_TARGET, Outcome.CORRECT,
                Outcome.CORRECT, Outcome.FIXATION_BREAK, Outcome.CORRECT, Outcome.CORRECT,
                Outcome.CORRECT, Outcome.CORRECT, Outcome.ABORT, Outcome.CORRECT]
    picked, paid_with_jackpot = [], []
    for trial, outcome in enumerate(outcomes, start=1):
        chosen = pick(rewards, {}, _at(trial, in_row=tally.paid_in_row, paid=tally.paid_trials))
        paid = outcome is Outcome.CORRECT
        if chosen.size == "reward_big":
            assert chosen.why == "schedule every 3"
            picked.append(trial)
            if paid:
                paid_with_jackpot.append(tally.paid_trials + 1)
        tally.after(outcome, paid)
    assert picked == [3, 4, 8, 11, 12]
    assert paid_with_jackpot == [3, 6, 9]

    # Every T seconds of the run: the next paid trial at or after each multiple of T. The caller
    # keeps the run time of the last paid timed pick (`Moment.last_timed_pick_s`).
    timed = _rewards(BySchedule("timed", "reward_big", every_s=10.0))
    last, picks = None, []
    for seconds, paid in ((0.0, True), (4.0, True), (9.9, True), (10.0, False), (13.0, True),
                          (17.0, True), (19.99, True), (20.0, True), (24.0, True), (45.0, True),
                          (46.0, True), (50.0, True)):
        chosen = pick(timed, {}, _at(seconds=seconds, last_timed=last))
        if chosen.size == "reward_big":
            assert chosen.why == "schedule every 10 s"
            picks.append(seconds)
            if paid:
                last = seconds
        else:
            assert chosen == Pick("reward_correct", "default")
    assert picks == [10.0, 13.0, 20.0, 45.0, 50.0]
    # T of 0 makes every trial due; a fractional T reads as it was given.
    assert pick(_rewards(BySchedule("t", "reward_big", every_s=0.0)), {}, _at(seconds=0.0,
                last_timed=0.0)) == Pick("reward_big", "schedule every 0 s")
    assert pick(_rewards(BySchedule("t", "reward_big", every_s=2.5)), {},
                _at(seconds=2.5)).why == "schedule every 2.5 s"

    # A list per block: the trials at those places in that block, and none in another block.
    listed = _rewards(BySchedule("list", "reward_big", trials={"main": (2, 5)}))
    chosen = [place for place in range(1, 8)
              if pick(listed, {}, _at(place=place)) == Pick("reward_big", "schedule list")]
    assert chosen == [2, 5]
    assert all(pick(listed, {}, _at(block="warmup", place=place)).why == "default"
               for place in range(1, 8))


def test_the_first_rule_that_applies_wins():
    from wl_xcon.rewardrules import Pick, pick

    condition = ByCondition("by_condition", {"hard": "reward_big"})
    always = ByChance("always", "reward_small", 1)
    rewards = _rewards(condition, always)
    assert pick(rewards, {}, _at(condition="hard")) == Pick("reward_big", "condition hard")
    assert pick(rewards, {}, _at(condition="easy")) == Pick("reward_small", "chance 1 in 1")
    # In the other order the chance, which always applies, wins every trial.
    reversed_ = _rewards(always, condition)
    assert pick(reversed_, {}, _at(condition="hard")) == Pick("reward_small", "chance 1 in 1")
    # A streak listed before a schedule wins where both apply, and the schedule where only it does.
    both = _rewards(ByStreak("streak", "reward_big", 2),
                    BySchedule("list", "reward_small", trials={"main": (1, 2)}))
    assert pick(both, {}, _at(place=1, in_row=2)) == Pick("reward_big", "streak of 2")
    assert pick(both, {}, _at(place=1, in_row=1)) == Pick("reward_small", "schedule list")


def test_none_applying_picks_the_default():
    from wl_xcon.rewardrules import Pick, pick

    assert pick(_rewards(), {}, _at()) == Pick("reward_correct", "default")
    rewards = _rewards(
        ByCondition("by_condition", {"hard": "reward_big"}),
        ByStreak("streak", "reward_big", 5),
        BySchedule("every", "reward_big", every=4),
        BySchedule("timed", "reward_big", every_s=30.0),
        BySchedule("list", "reward_big", trials={"main": (9,)}),
        default="reward_small",
    )
    assert pick(rewards, {}, _at(condition="easy", place=3, in_row=4, paid=1, seconds=29.0)) == \
        Pick("reward_small", "default")
    # A task's own declaration picks its own default.
    own = Rewards("task", (Size("drop", ml=0.1), Size("gulp", ml=0.5)), "drop",
                  (ByStreak("streak", "gulp", 3),))
    assert pick(own, {}, _at(in_row=1)) == Pick("drop", "default")


def test_a_setting_overrides_the_declared_number():
    from wl_xcon.rewardrules import Pick, pick

    chance = _rewards(ByChance("jackpot", "reward_big", 1_000_000))
    assert pick(chance, {"reward:rule:jackpot:one_in": 1}, _at()) == \
        Pick("reward_big", "chance 1 in 1")
    # A setting of another rule's name changes nothing.
    assert pick(chance, {"reward:rule:other:one_in": 1}, _at()).why == "default"

    streak = _rewards(ByStreak("streak", "reward_big", 10))
    assert pick(streak, {}, _at(in_row=2)).why == "default"
    assert pick(streak, {"reward:rule:streak:after": 2}, _at(in_row=2)) == \
        Pick("reward_big", "streak of 2")

    every = _rewards(BySchedule("every", "reward_big", every=10))
    assert pick(every, {}, _at(paid=1)).why == "default"
    assert pick(every, {"reward:rule:every:every": 2}, _at(paid=1)) == \
        Pick("reward_big", "schedule every 2")

    timed = _rewards(BySchedule("timed", "reward_big", every_s=60.0))
    assert pick(timed, {}, _at(seconds=5.0)).why == "default"
    assert pick(timed, {"reward:rule:timed:every_s": 5.0}, _at(seconds=5.0)) == \
        Pick("reward_big", "schedule every 5 s")

    # A block's list is a word of places (the controller's ruling F17), and a block the task gave
    # no list may be given one.
    listed = _rewards(BySchedule("list", "reward_big", trials={"main": (2,)}))
    words = {"reward:rule:list:trials:main": "3 7", "reward:rule:list:trials:warmup": "1"}
    assert [place for place in range(1, 9)
            if pick(listed, words, _at(place=place)).why == "schedule list"] == [3, 7]
    assert pick(listed, words, _at(block="warmup", place=1)).why == "schedule list"


def _line(outcome: str, paid: bool, *, shown: bool | None = True, kind: str | None = None):
    line = {"outcome": outcome, "shown": shown,
            "rewards": [{"size": "reward_correct", "why": "default"}] if paid else []}
    if kind is not None:
        line["kind"] = kind
    return line


def test_rebuild_from_lines_gives_the_tally_the_run_had():
    from wl_xcon.rewardrules import Tally

    run = [
        (Outcome.CORRECT, True, True), (Outcome.CORRECT, True, True),
        (Outcome.FIXATION_BREAK, False, False), (Outcome.CORRECT, True, True),
        (Outcome.ABORT, False, True), (Outcome.CORRECT, True, True),
        (None, False, False), (Outcome.TARGET_BREAK, False, False), (Outcome.CORRECT, True, True),
        (Outcome.CORRECT, True, True),
    ]
    live = Tally(TABLE)
    lines = []
    for outcome, paid, shown in run:
        live.after(outcome, paid, shown=shown)
        lines.append(_line("hang" if outcome is None else outcome.value, paid, shown=shown))
    assert (live.paid_in_row, live.paid_trials) == (3, 6)
    # A row of another kind is not a trial and counts for nothing.
    lines.insert(4, _line("correct", True, kind="census"))
    rebuilt = Tally(TABLE).rebuild(lines)
    assert rebuilt == live
    assert (rebuilt.paid_in_row, rebuilt.paid_trials) == (3, 6)
    # A line with no rewards key paid nothing.
    assert Tally(TABLE).rebuild([{"outcome": "correct", "shown": True}]).paid_trials == 0


def test_a_rerun_of_the_calibration_dots_moves_no_count_a_resume_carries():
    """A calibration dot stepped aside into in the middle of a run (`interlude`) is no trial of the
    run's: a run that goes on from the stopped one carries the same streak, paid trials, clock and
    last timed pick with the dots' lines as without them, though the dots were paid."""
    from wl_xcon.rewardrules import carry

    def line(outcome, run_s, **over):
        return {"outcome": outcome, "shown": True, "run_s": run_s,
                "rewards": [{"size": "reward_correct", "why": "default", "ml": 0.1}]
                if outcome == "correct" else [], **over}

    theirs = [line("correct", 4.0), line("correct", 8.0)]
    dots = [line("correct", None, interlude="eye_calibration", trial_in_task=n) for n in range(3)]
    dots += [line("fixation_break", None, interlude="eye_calibration", trial_in_task=3)]

    start = {"seed": 7, "run": 0}
    alone = carry(start, theirs, TABLE)

    assert (alone.paid_in_row, alone.paid_trials, alone.run_s) == (2, 2, 8.0)
    assert carry(start, theirs + dots, TABLE) == alone
    assert carry(start, theirs[:1] + dots + theirs[1:], TABLE) == alone
