"""Which size a trial pays: the reward rules (XC-451; the reward structure design's §6; its plan's
Task 3).

**A rule picks a name, never an amount** (the design's item 6), so this module is off the welfare
list: the amount a name pays, and its maximum, are `sizes.py`'s and `bounds.py`'s. At each trial
boundary, before the trial starts, `pick` reads the task's rules in order (`task.Rewards.rules`) and
the first that applies picks the trial's size; none applying leaves the task's default size
(`Pick(default, "default")`). The pick replaces every `Reward` in the trial that names the default
size (the plan's Call 2); a pick the trial's outcome never uses pays nothing.

**`pick` is pure**: what it reads is the declaration, the settings and a `Moment`, the trial's
place and the counts so far. A chance is drawn from a generator seeded per trial (the plan's Call
4), so a resume and a replay draw the same trials without restoring a generator's state.

**The counts are a `Tally`'s**, kept as each trial ends (`Tally.after`) and rebuilt from the trial
lines for a resume (`Tally.rebuild`): the paid trials in a row a streak reads, and the paid trials
an every-Nth schedule reads. A streak breaks on exactly what the task's counting table counts wrong
(`task.Counting.of`; the PI, 2026-12-07: aborts and no-responses are wrong), so it matches the rig's
bar; a trial the table owes, shown again, neither adds to it nor breaks it.

**The run time of the last paid timed pick is the caller's** (`Moment.last_timed_pick_s`): a timed
schedule picks the next paid trial at or after each multiple of T seconds of the run, so the caller
records the `run_seconds` of a trial whose pick's `why` was `schedule every <T> s` once that trial
is paid.

**A run that goes on from one its process stopped in carries its rules** (`Carried`, `carry`; the
plan's Task 13): its chances drawn by the stopped run's seed and number, its counts rebuilt from that
run's lines, its run clock where that run's last line left it (each line's `run_s`) and the last paid
timed pick, so the sizes paid after a restart are the ones an unbroken run pays.

**A person's settings override the declaration's numbers** by the plan's Call 1 names,
`reward:rule:<rule>:<field>` (`one_in`, `after`, `every`, `every_s`), and a block's list by
`reward:rule:<rule>:trials:<block>`, a word of places such as `"3 7 12"` (the controller's ruling
F17). `sizes.check_setting` refuses a malformed one before it reaches here; one this module cannot
read raises `ValueError`.
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from wl_xcon.task import (
    OWED, RIGHT, ByChance, ByCondition, BySchedule, ByStreak, Counting, Outcome, Rewards, Rule,
)

#: What a trial pays when no rule applies (the design's §6).
DEFAULT = "default"
#: The start of every rule setting's name (the plan's Call 1).
RULE_PREFIX = "reward:rule:"


@dataclass(frozen=True, slots=True)
class Pick:
    """The size a trial pays, by name, and why: `condition <name>`, `chance 1 in <N>`,
    `streak of <K>`, `schedule every <N>`, `schedule every <T> s`, `schedule list` or `default`
    (the design's §6), recorded with every reward the trial pays (`rewards[].why`)."""

    size: str
    why: str


@dataclass(frozen=True, slots=True)
class Moment:
    """What a rule reads of the trial about to start: the run's `seed` and number (`run`), the
    trial's number (`trial`, the one its line carries), its `condition` and `block`, its place in
    the block (`place_in_block`, from 1), the paid trials in a row before it (`paid_in_row`) and
    in the run (`paid_trials`), the seconds of the run at its boundary (`run_seconds`), and the run
    time of the last paid trial a timed schedule picked (`last_timed_pick_s`, `None` before one)."""

    seed: int
    run: int
    trial: int
    condition: str
    block: str
    place_in_block: int
    paid_in_row: int
    paid_trials: int
    run_seconds: float
    last_timed_pick_s: "float | None"


def _number(settings: Mapping[str, object], rule: Rule, name: str, declared):
    """The setting `reward:rule:<rule>:<name>` where a person set it, else `declared`."""
    return settings.get(f"{RULE_PREFIX}{rule.name}:{name}", declared)


def _whole(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or value != int(value) or value < 1:
        raise ValueError(f"{what} is a whole number from 1, not {value!r}")
    return int(value)


def _seconds(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or value < 0:
        raise ValueError(f"{what} is a finite number of seconds, 0 or more, not {value!r}")
    return float(value)


def _places(value: object, what: str) -> tuple[int, ...]:
    """A block's list: the declaration's tuple, or a setting's word of places (`"3 7 12"`)."""
    items = value.split() if isinstance(value, str) else value
    if not isinstance(items, (tuple, list)):
        raise ValueError(f"{what} is a list of places in the block, not {value!r}")
    out = []
    for item in items:
        if isinstance(item, str):
            if not item.isdigit():
                raise ValueError(f"{what} names places by whole numbers from 1, not {value!r}")
            item = int(item)
        out.append(_whole(item, what))
    return tuple(out)


def _say(seconds: float) -> str:
    """A timed schedule's T as a person wrote it: `10`, `2.5`."""
    return format(seconds, ".15g")


def _applies(rule: Rule, settings: Mapping[str, object], at: Moment) -> "Pick | None":
    """`rule`'s pick for the trial at `at`, or `None` where it does not apply."""
    if isinstance(rule, ByCondition):
        size = rule.pays.get(at.condition)
        return None if size is None else Pick(size, f"condition {at.condition}")
    if isinstance(rule, ByChance):
        n = _whole(_number(settings, rule, "one_in", rule.one_in), f"{rule.name}'s one_in")
        draw = random.Random(f"reward:{at.seed}:{at.run}:{at.trial}:{rule.name}")
        return Pick(rule.size, f"chance 1 in {n}") if draw.randrange(n) == 0 else None
    if isinstance(rule, ByStreak):
        k = _whole(_number(settings, rule, "after", rule.after), f"{rule.name}'s after")
        return Pick(rule.size, f"streak of {k}") if at.paid_in_row >= k else None
    if isinstance(rule, BySchedule):
        if rule.every is not None:
            n = _whole(_number(settings, rule, "every", rule.every), f"{rule.name}'s every")
            # This trial is the Nth paid one if it is paid; a pick it does not pay stays due.
            due = (at.paid_trials + 1) % n == 0
            return Pick(rule.size, f"schedule every {n}") if due else None
        if rule.every_s is not None:
            t = _seconds(_number(settings, rule, "every_s", rule.every_s),
                         f"{rule.name}'s every_s")
            if t == 0:
                due = True
            else:
                # The latest multiple of T the run has reached, due unless a paid timed pick
                # already came at or after it.
                k = math.floor(at.run_seconds / t)
                due = k >= 1 and (at.last_timed_pick_s is None or at.last_timed_pick_s < k * t)
            return Pick(rule.size, f"schedule every {_say(t)} s") if due else None
        declared = (rule.trials or {}).get(at.block)
        given = _number(settings, rule, f"trials:{at.block}", declared)
        if given is None:
            return None
        places = _places(given, f"{rule.name}'s list for block {at.block}")
        return Pick(rule.size, "schedule list") if at.place_in_block in places else None
    raise ValueError(f"{rule!r} is not a reward rule")


def pick(rewards: Rewards, settings: Mapping[str, object], at: Moment) -> Pick:
    """The size the trial at `at` pays (the design's §6): the first of `rewards.rules` that
    applies, in order, with a person's `settings` over the declaration's numbers; none applying,
    the default size. Pure: the same arguments pick the same size."""
    for rule in rewards.rules:
        chosen = _applies(rule, settings, at)
        if chosen is not None:
            return chosen
    return Pick(rewards.default, DEFAULT)


@dataclass(slots=True)
class Tally:
    """A run's streak and schedule counts, as its counting table counts its trials: the paid
    trials in a row (`paid_in_row`, a streak's) and in the run (`paid_trials`, an every-Nth
    schedule's)."""

    counting: Counting
    paid_in_row: int = 0
    paid_trials: int = 0

    def wrong(self, outcome: "Outcome | None", shown: bool = True) -> bool:
        """Whether the counting table counts `outcome` wrong: anything but a right answer
        (`task.RIGHT`) that the table does not owe. A trial owed is shown again and counted as
        nothing; `outcome` `None` is a hang, and `shown` whether the stimulus had appeared, as
        `task.Counting.of` reads them."""
        return outcome not in RIGHT and self.counting.of(outcome, shown) != OWED

    def after(self, outcome: "Outcome | None", paid: bool, *, shown: bool = True) -> None:
        """Count one trial as it ends: `paid`, whether it paid a reward. A paid trial adds to the
        run's paid trials; what the table counts wrong breaks the streak, and otherwise a paid
        trial adds to it, so a trial the table owes leaves it where it was."""
        if paid:
            self.paid_trials += 1
        if self.wrong(outcome, shown):
            self.paid_in_row = 0
        elif paid:
            self.paid_in_row += 1

    def rebuild(self, lines: Iterable[dict],
                table_of: "Callable[[dict], Counting | None] | None" = None) -> "Tally":
        """The tally a run had, from its trial lines, for a resume: a new `Tally` of this one's
        table that has counted each trial line in order, **after this one's counts** (none for a
        fresh one; a run's carried counts for a run that went on from it, `carry`). A line's
        `outcome` is its wire string or `"hang"`; it paid where its `rewards` holds an entry that is no
        token exchange's (the plan's Task 16); `shown`
        absent or null reads as shown. A row of another `kind` is no trial and counts for nothing.
        **`table_of`**, where given, is the counting table a line's trial counted by, as the run
        loop takes it from its block (`scheduler.Scheduler._table`): `None` keeps the one before,
        as the loop keeps it."""
        tally = Tally(self.counting, self.paid_in_row, self.paid_trials)
        for line in lines:
            if line.get("kind", "trial") != "trial":
                continue
            if table_of is not None:
                table = table_of(line)
                if table is not None:
                    tally.counting = table
            outcome = None if line["outcome"] == "hang" else Outcome(line["outcome"])
            shown = line.get("shown")
            # **Paid by its own rewards, never by the exchange its boundary paid** (`why`
            # `"exchange"`; the plan's Task 16), as the loop counts it before the exchange.
            paid = any(entry.get("why") != "exchange" for entry in line.get("rewards") or ())
            tally.after(outcome, paid, shown=True if shown is None else bool(shown))
        return tally


#: **The start row's key for what a run's rules carried** (`Carried.as_record`), written only on
#: the start row of a run that goes on from one its process stopped in (`taskd.Session._going_on`).
CARRIED_KEY = "reward_rules_from"
#: A timed schedule's `why` (`_applies`): a reward that paid it was the pick of a timed schedule.
_TIMED_WHY = re.compile(r"schedule every \S+ s")


@dataclass(frozen=True, slots=True)
class Carried:
    """**What a run's rules carry into the run that goes on from it** (the reward structure plan's
    Task 13; its Review Focus 3), so the sizes paid after a restart are the ones an unbroken run
    pays: the `seed` and number (`run`) of the run whose chances are drawn -- the first of the
    chain of runs gone on from one another, so a chance draws as it would have (the plan's Call 4)
    -- the streak and paid counts (`paid_in_row`, `paid_trials`), the run clock where the stopped
    run's last line left it (`run_s`, seconds of trials run: frames at the frame period and each
    interval between trials, the time the loop counts), and the run time of the last paid timed
    pick (`last_timed_pick_s`, `None` before one). **Read back, never judged**: a value that is not
    what `as_record` writes raises `ValueError`, and the run then goes on with its rules afresh."""

    seed: int
    run: int
    paid_in_row: int = 0
    paid_trials: int = 0
    run_s: float = 0.0
    last_timed_pick_s: "float | None" = None

    def as_record(self) -> dict:
        return {"seed": self.seed, "run": self.run, "paid_in_row": self.paid_in_row,
                "paid_trials": self.paid_trials, "run_s": self.run_s,
                "last_timed_pick_s": self.last_timed_pick_s}

    @classmethod
    def of(cls, start: dict) -> "Carried":
        """What the run whose start row is `start` began with: what it carried, where it went on
        from a stopped run (`CARRIED_KEY`), else its own seed and number with nothing counted."""
        held = start.get(CARRIED_KEY)
        if held is None:
            return cls(seed=_count(start.get("seed"), "seed"), run=_count(start.get("run"), "run"))
        if not isinstance(held, dict):
            raise ValueError(f"{CARRIED_KEY} is {held!r}, not a mapping")
        last = held.get("last_timed_pick_s")
        return cls(seed=_count(held.get("seed"), "seed"), run=_count(held.get("run"), "run"),
                   paid_in_row=_count(held.get("paid_in_row"), "paid_in_row"),
                   paid_trials=_count(held.get("paid_trials"), "paid_trials"),
                   run_s=_clock(held.get("run_s"), "run_s"),
                   last_timed_pick_s=None if last is None else _clock(last, "last_timed_pick_s"))


def _count(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"a carried {what} is a whole number of 0 or more, not {value!r}")
    return value


def _clock(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or value < 0:
        raise ValueError(f"a carried {what} is a finite number of seconds of 0 or more, not "
                         f"{value!r}")
    return float(value)


def carry(start: dict, lines: Iterable[dict], counting: Counting,
          table_of: "Callable[[dict], Counting | None] | None" = None) -> Carried:
    """**What the run whose start row is `start` and whose trial lines are `lines` carries into
    the run that goes on from it** (`Carried`): what it began with (`Carried.of`), its counts
    rebuilt over its lines (`Tally.rebuild`, by `counting`, or each line's `table_of`), its clock
    where its last line left it (`run_s`), and the last paid timed pick: the boundary of the last
    line holding a reward a timed schedule picked, which is where the line before it ended. A line
    with no `run_s` (written before the field) leaves the clock where it was. **A trial of an
    interlude** (`record.INTERLUDE`: a rerun of the calibration dots, stepped aside into in the
    middle of the run) is no trial of the run's, so it counts toward no streak, no schedule and no
    clock, as it did live. Pure; between runs, never in a frame."""
    began = Carried.of(start)
    lines = [line for line in lines if line.get("kind", "trial") == "trial"
             and line.get("interlude") is None]
    tally = Tally(counting, began.paid_in_row, began.paid_trials).rebuild(lines, table_of)
    clock, last = began.run_s, began.last_timed_pick_s
    for line in lines:
        if any(_TIMED_WHY.fullmatch(str(entry.get("why", "")))
               for entry in line.get("rewards") or ()):
            last = clock
        if line.get("run_s") is not None:
            clock = _clock(line["run_s"], "run_s")
    return Carried(seed=began.seed, run=began.run, paid_in_row=tally.paid_in_row,
                   paid_trials=tally.paid_trials, run_s=clock, last_timed_pick_s=last)
