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

**A person's settings override the declaration's numbers** by the plan's Call 1 names,
`reward:rule:<rule>:<field>` (`one_in`, `after`, `every`, `every_s`), and a block's list by
`reward:rule:<rule>:trials:<block>`, a word of places such as `"3 7 12"` (the controller's ruling
F17). `sizes.check_setting` refuses a malformed one before it reaches here; one this module cannot
read raises `ValueError`.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping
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

    def rebuild(self, lines: Iterable[dict]) -> "Tally":
        """The tally a run had, from its trial lines, for a resume: a new `Tally` of this one's
        table that has counted each trial line in order. A line's `outcome` is its wire string or
        `"hang"`; it paid where its `rewards` is not empty; `shown` absent or null reads as shown.
        A row of another `kind` is no trial and counts for nothing."""
        tally = Tally(self.counting)
        for line in lines:
            if line.get("kind", "trial") != "trial":
                continue
            outcome = None if line["outcome"] == "hang" else Outcome(line["outcome"])
            shown = line.get("shown")
            tally.after(outcome, bool(line.get("rewards")), shown=True if shown is None else
                        bool(shown))
        return tally
