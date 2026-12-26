"""The within-trial task representation.

Declarative data, not code (ADR-0006). A trial is states and guarded transitions;
`taskd` executes it and the task never owns the frame loop. Plain Python
declarations rather than a text DSL, so an ordinary editor gives autocomplete and
type checking -- and so a model authoring one is writing the language it writes best.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import math
import re
import string
from enum import Enum
from typing import NamedTuple

from wl_xcon.geometry import on_circle_deg, polar_deg, polar_of_deg
from wl_xcon.photometry import Color, ColorSetLight, Contrast


class Family(Enum):
    """Which kind of ending an `Outcome` is: the groups `Outcome`'s own comments have
    always drawn, held as data so a console can group by them (P4d-2b spec §3).

    **Grouping, never a rollup.** A console shows each outcome that occurred with its
    count, under its family, and never sums a family into one number. Nothing here
    defines correct, error or aborted: that is the PI's to define -- fixed on this
    enum or per task. Where `early_response` and `late_response` fall, open since
    2026-09-26 (spec §3), the PI settled on 2026-10-18: each is a wrong answer, judged
    and never right ("Both wrong answers (as built)"); `no_response` is a miss where a
    structure makes withholding an answer (`Counting.withholding`), and otherwise a
    break after the stimulus.

    The values are the words a console prints.
    """

    TARGET = "target"
    DISTRACTOR = "distractor"
    WITHHOLD = "withhold"
    NO_ENGAGEMENT = "no engagement"
    BREAKS = "breaks"
    RIG = "rig"


class Outcome(Enum):
    """How a trial ended.

    **Six families, held as data** (`Family`, `Outcome.family`, P4d-2b spec §3):
    responses to the target, responses to a distractor, withholding, no engagement,
    breaks -- the trial ending because a hold was not maintained -- and the rig. The
    comments below mark the same groups.

    `ABORT` is the residual and is deliberately not a break: the animal went
    somewhere that was neither target nor distractor, which is a different statement
    from failing to hold something.
    """

    # Responses to the target
    CORRECT = "correct"
    EARLY_RESPONSE = "early_response"
    LATE_RESPONSE = "late_response"

    # Responses to a distractor
    WRONG_TARGET = "wrong_target"
    EARLY_ERROR = "early_error"
    LATE_ERROR = "late_error"

    # Correctly withholding, and failing to. **Without both, d' and criterion are
    # not computable** -- and not recoverable offline either, because a correct
    # rejection was previously indistinguishable from an animal that did nothing.
    CORRECT_REJECT = "correct_reject"
    FALSE_ALARM = "false_alarm"

    # Nothing at all
    NO_FIXATION = "no_fixation"
    NO_RESPONSE = "no_response"
    ABORT = "abort"
    #: **The animal walked away from a kiosk mid-trial** (the kiosk plan's Call 4): ended by the
    #: framework (`run.Interrupted`), never by a task's edge. It takes the animal's own count and
    #: counts as left, not as an error.
    LEFT = "left"

    # Breaks: a hold that was not maintained
    FIXATION_BREAK = "fixation_break"
    TARGET_BREAK = "target_break"
    CATCH_BREAK = "catch_break"
    MOTION_BREAK = "motion_break"
    #: A blink longer than the task tolerates. Behaviour, and separable from a
    #: fixation break because some tasks must not tolerate blinks at all.
    BLINK_BREAK = "blink_break"

    # The rig, not the animal. Kept apart from `ABORT` -- which means the animal
    # went somewhere that was neither target nor distractor -- because mixing them
    # makes a session's abort rate a number about two unrelated things, with no way
    # to tell whether to fix the animal or the camera.
    TRACKER_LOST = "tracker_lost"
    FAULT = "fault"
    #: **Another animal was confirmed at a kiosk's screen mid-trial** (the kiosk plan's Call 4):
    #: ended by the framework (`run.Interrupted`), never by a task's edge, unpaid, and no answer of
    #: the animal the trial was bound to.
    ANIMAL_CHANGED = "animal_changed"

    @property
    def family(self) -> "Family":
        """This outcome's `Family`, from `_FAMILY` below the class. A property rather
        than part of the value, so `Outcome.value` stays the wire string every record
        and every telemetry frame already carries."""
        return _FAMILY[self]


#: Every `Outcome`'s family: the comment groups above, as data. **Total** --
#: `tests/test_task.py` fails if an outcome is added without one.
_FAMILY: dict[Outcome, Family] = {
    Outcome.CORRECT: Family.TARGET,
    Outcome.EARLY_RESPONSE: Family.TARGET,
    Outcome.LATE_RESPONSE: Family.TARGET,
    Outcome.WRONG_TARGET: Family.DISTRACTOR,
    Outcome.EARLY_ERROR: Family.DISTRACTOR,
    Outcome.LATE_ERROR: Family.DISTRACTOR,
    Outcome.CORRECT_REJECT: Family.WITHHOLD,
    Outcome.FALSE_ALARM: Family.WITHHOLD,
    Outcome.NO_FIXATION: Family.NO_ENGAGEMENT,
    Outcome.NO_RESPONSE: Family.NO_ENGAGEMENT,
    Outcome.ABORT: Family.NO_ENGAGEMENT,
    Outcome.LEFT: Family.NO_ENGAGEMENT,
    Outcome.FIXATION_BREAK: Family.BREAKS,
    Outcome.TARGET_BREAK: Family.BREAKS,
    Outcome.CATCH_BREAK: Family.BREAKS,
    Outcome.MOTION_BREAK: Family.BREAKS,
    Outcome.BLINK_BREAK: Family.BREAKS,
    Outcome.TRACKER_LOST: Family.RIG,
    Outcome.FAULT: Family.RIG,
    Outcome.ANIMAL_CHANGED: Family.RIG,
}


@dataclass(frozen=True, slots=True)
class Param:
    """One live-editable parameter: name, unit, and the range it may hold.

    The single declaration S8 §3.1 turns into validation, the console's widget,
    the per-trial snapshot and the ELN summary -- which is what makes live control
    work for a task nobody hand-wrote, with no per-task UI code.
    """

    name: str
    unit: str
    #: Numeric parameters carry a range; categorical ones carry `choices` instead.
    #: Categorical exists because **appearance is a parameter** -- swapping circles
    #: among squares for penguins among elephants is a value change, and a range
    #: cannot express it (S1a §4).
    low: float | None = None
    high: float | None = None
    choices: tuple = ()
    live: bool = True
    #: **The value a run starts with when nobody gives one** (P4d-2b spec §6.2:
    #: "Starting values are the task's own"; S8 §3.4's *task* layer, under what a console
    #: or `wlx run --set` gives): a number inside the parameter's own declared range, or, **for a
    #: setting of choices, one of them** -- a look, the fixation point's hold look say (the
    #: pop-out revision's plan, Task 5; TSK-79; XC-517, the other half of XC-420): a run, the
    #: record (REC-27's form), the pre-flight and the card take it as they take a choice set live.
    #: `__post_init__` refuses any other as the task is built: a setting of choices starts at one
    #: of them and nothing else, a number included, since a run would start at a value
    #: `Session.set` refuses; a setting of numbers at a finite number; and a start outside
    #: `[low, high]` would run under `wlx run`, which takes no
    #: pre-flight (XC-159; the b3a-2 final review, m2). A bound past a float's range is refused
    #: as the setting is built, with a start or without (XC-423); any other bound that is not a
    #: real number is left to
    #: `preflight.values`, which holds the merged values to `[low, high]` again -- one outside
    #: it a warning since XC-352's D2 (2026-10-11), unless the checks widened to it refuse it
    #: (`preflight.beyond`) -- and fails closed on a bound it cannot compare. `None`, the
    #: default, leaves it to whoever
    #: starts the run -- and a `wlx taskd` run whose trials use a number nobody gave is
    #: refused by its pre-flight (`preflight.values`), not faulted at its first trial.
    start: object = None
    #: **Why its limits stand, in one line** (the console settings design's §4; the PI,
    #: 2026-11-16, "Hard limits only where impossible"): every bound a setting declares is a hard
    #: limit, a value past it refused, and the console's card says why (`limit_reason`). Needed
    #: only where no standard reason covers a bound (below 0, a count below 1, a fraction above
    #: 1); a bound with neither is warned at load (`check.UNEXPLAINED_LIMIT`). Printable text of
    #: `REASON_LIMIT` characters at most, refused otherwise as the setting is built.
    why: str = ""
    #: **The section of the console's Task parameters tab it sits in** (the console settings design's
    #: §7; the PI, 2026-11-16, "The task file names it"): a printable line of `SECTION_LIMIT`
    #: characters at most, `/` making a subsection (`"Stimuli/fixation point"`), two levels at most,
    #: refused otherwise as the setting is built. Empty, the default, names none: `section_of` then
    #: gives `TIMING` for a setting in seconds, else `OTHER`. A section under `TRAINING_SECTION`
    #: goes to the Training tab.
    section: str = ""
    #: **Its plain name on the console's box** (the console interface design's goal 5; the PI,
    #: 2026-11-19, "Plain name, code name small"): the box shows it, its code name small beneath.
    #: A printable line of `LABEL_LIMIT` characters at most, refused otherwise as the setting is
    #: built. Empty, the default, names none: the box shows the code name alone.
    label: str = ""
    #: **What it is, in one sentence** (the design's goal 5): opened inside its box. A printable
    #: line of `REASON_LIMIT` characters at most, as `why` is, refused otherwise as it is built.
    help: str = ""
    #: **Whether it holds whole numbers only** (the design's goal 6; the PI, 2026-11-19, of a set
    #: size: "there should not be a decimal option for entry"): its box shows no decimals and steps
    #: by 1. The task declares it; the console never guesses it from the unit. True or False,
    #: refused otherwise as it is built; its start, bounds and step are whole where given, judged at
    #: load (`check`'s `bad-whole`).
    whole: bool = False
    #: **How far one press of the box's -/+ moves it** (the design's call on steps): a number above
    #: 0, refused otherwise as it is built. `None`, the default, takes its unit's (`step_of`).
    step: "float | None" = None
    #: **Whether the console shows this fraction as a percent** (the design's call: "a fraction may
    #: be shown as a percent"): x100 with `%` on the page, so a training bar reads "at least [80]%";
    #: the setting, its commands and the record keep the fraction. Only on a setting in
    #: `"fraction"`, refused otherwise as it is built.
    percent: bool = False

    def __post_init__(self) -> None:
        parts = self.section.split("/") if isinstance(self.section, str) else []
        if not (
            isinstance(self.section, str)
            and self.section.isprintable()
            and len(self.section) <= SECTION_LIMIT
            and (self.section == "" or (len(parts) <= 2 and all(part.strip() for part in parts)))
        ):
            raise ValueError(
                f"parameter {self.name!r}: its section is one printable line of {SECTION_LIMIT} "
                f"characters at most, with no more than one '/' (two levels) and a name on each "
                f"side of it, not {self.section!r}"
            )
        if not (isinstance(self.why, str) and self.why.isprintable()
                and len(self.why) <= REASON_LIMIT):
            raise ValueError(
                f"parameter {self.name!r}: why its limits stand is one printable line of "
                f"{REASON_LIMIT} characters at most, not {self.why!r}"
            )
        if not _one_line(self.label, LABEL_LIMIT):
            raise ValueError(
                f"parameter {self.name!r}: its plain name (label) is one printable line of "
                f"{LABEL_LIMIT} characters at most, not {self.label!r}"
            )
        if not _one_line(self.help, REASON_LIMIT):
            raise ValueError(
                f"parameter {self.name!r}: what it is (help) is one printable line of "
                f"{REASON_LIMIT} characters at most, not {self.help!r}"
            )
        for which in ("whole", "percent"):
            if not isinstance(getattr(self, which), bool):
                raise ValueError(
                    f"parameter {self.name!r}: {which} is True or False, not "
                    f"{getattr(self, which)!r}"
                )
        if self.percent and self.unit != "fraction":
            raise ValueError(
                f"parameter {self.name!r}: percent shows a fraction as a percent, and its unit "
                f"is {self.unit!r}, not 'fraction'"
            )
        step = self.step
        if step is not None and (
            isinstance(step, bool)
            or not isinstance(step, (int, float))
            or (isinstance(step, int) and _past_float(step))
            or not math.isfinite(step)
            or step <= 0
        ):
            raise ValueError(
                f"parameter {self.name!r}: its step is a number above 0 that a float holds, or "
                f"None for its unit's, not {step!r}"
            )
        # **A bound past a float's range is refused as the setting is built** (XC-423): no float
        # holds it, so every check that reads a bound as one raised on it (`_real` below did, as
        # the task file loaded), and only code can write one.
        for which, bound in (("lowest", self.low), ("highest", self.high)):
            if isinstance(bound, int) and not isinstance(bound, bool) and _past_float(bound):
                raise ValueError(
                    f"parameter {self.name!r}: its {which}, {Decimal(bound):.6g}, is past a "
                    f"float's range, so no check can read it; a bound is a finite number, or None "
                    f"for none"
                )
        start = self.start
        if start is None:
            return
        if self.choices:
            # **A setting of choices starts at one of them** (XC-517): equal to one, as
            # `Session.set` and the pre-flight judge a value (`in`), and nothing else, a number
            # included. Choices that cannot be compared refuse the start, never raise past it.
            try:
                among = start in self.choices
            except Exception:  # noqa: BLE001 -- a task's declarations are code's output
                among = False
            if not among:
                raise ValueError(
                    f"parameter {self.name!r}: a task's starting value is a number, or one of its "
                    f"choices; {start!r} is not one of the {_count(self.choices)} choices it "
                    f"offers"
                )
            if isinstance(start, bool) or not isinstance(start, (int, float)):
                return
        if (
            isinstance(start, bool)
            or not isinstance(start, (int, float))
            or not math.isfinite(start)
        ):
            raise ValueError(
                f"parameter {self.name!r}: a task's starting value is a number, or one of its "
                f"choices, and {start!r} is no finite number, the setting declaring no choices"
            )
        low, high = _real(self.low), _real(self.high)
        side = (
            "below" if low is not None and start < low
            else "above" if high is not None and start > high
            else None
        )
        if side is not None:
            declared = (
                f"[{low!r}, {high!r}]" if low is not None and high is not None
                else f"at least {low!r}" if low is not None
                else f"at most {high!r}"
            )
            raise ValueError(
                f"parameter {self.name!r}: its starting value {start!r} is {side} the "
                f"range it declares, {declared}; a run would start outside it"
            )


#: **The longest a section's name is** (`Param.section`), its `/` included: 60 characters.
SECTION_LIMIT = 60

#: **The longest a setting's plain name is** (`Param.label`), and a group's title (`Group.name`):
#: 40 characters, the box's head (the console interface plan's Global Constraints).
LABEL_LIMIT = 40

#: **How far one press of -/+ moves a setting, by its unit** (the console interface design's call
#: on steps; the plan's Global Constraints), where the setting declares no step of its own
#: (`step_of`): a whole setting steps by `WHOLE_STEP`, a unit not listed by `OTHER_STEP`.
UNIT_STEPS: "dict[str, float]" = {
    "s": 0.05,
    "deg": 0.1,
    "mL": 0.01,
    "cd/m2": 1.0,
    "fraction": 0.05,
    "× disc radius": 0.1,
    "%": 1.0,
}
WHOLE_STEP = 1
OTHER_STEP = 0.01


def step_of(param: Param) -> float:
    """**How far one press of `param`'s -/+ moves it** (the design's call on steps): the step it
    declares (`Param.step`), else 1 for a whole setting, else its unit's (`UNIT_STEPS`), else
    0.01. The console's Shift+click steps ten of these."""
    if param.step is not None:
        return param.step
    if param.whole:
        return WHOLE_STEP
    return UNIT_STEPS.get(param.unit, OTHER_STEP)


def _one_line(text: object, limit: int) -> bool:
    """Whether `text` is printable text on one line of `limit` characters at most."""
    return isinstance(text, str) and text.isprintable() and len(text) <= limit

#: **The sections a setting naming none falls into** (`section_of`; the console settings design's
#: §7): `TIMING` where its unit is seconds, `OTHER` for the rest.
TIMING = "Timing"
OTHER = "Other"

#: **The section the Training tab gathers** (the console settings design's §8): a setting whose
#: section is this, or under it (`"Training/stages"`), is shown there, not among the sections of
#: the Task parameters tab (`web._training_params`).
TRAINING_SECTION = "Training"

#: **The training switch's three positions** (the console settings design's §8; the PI,
#: 2026-11-16: "both, a freeze training option and a full task option"), as a `link.Shaping`
#: names them and each change row and trial line writes them: `"on"`, training as declared;
#: `"frozen"`, the stage, every staircase's level and the pool's pairings held as they are, no
#: move, no suggestion and no step, and its trials counted toward no bar ("They don't count");
#: `"full"`, the task's finished version (`Plan.full`). A run starts `"on"`.
SHAPING = ("on", "frozen", "full")

#: **The section a welfare ceiling's card sits in** (the console settings design's §7): a ceiling
#: is no task `Param`, so no file names a section for it, and its unit (seconds, say) is no sign
#: it is a timing setting of the task; the builder's call, so it is not counted among them.
CEILINGS = "Ceilings"


def section_of(param: Param) -> str:
    """**The section `param` sits in** (the console settings design's §7): the one the task file
    names (`Param.section`), else `TIMING` for a setting in seconds, else `OTHER`."""
    if param.section:
        return param.section
    return TIMING if param.unit == "s" else OTHER


#: **The longest reason a limit is given in** (`Param.why`): one line on a card, as a staircase's
#: hardest step in words is (`Staircase.hardest`), 120 characters.
REASON_LIMIT = 120

#: **The units a count is in** (the console settings design's §4: "a count below one where one is
#: needed" is a limit that stands): a lowest of 1 on a setting in one of these needs no reason of
#: its own (`limit_reason`).
COUNT_UNITS = ("objects", "answers", "pairings", "trials")

#: The standard reasons, each for a bound that marks where a value cannot be (§4), so needs no
#: `Param.why`: a lowest of 0, a count's lowest of 1, and a fraction's highest of 1.
BELOW_ZERO = "below 0 cannot be"
BELOW_ONE = "fewer than 1 cannot be: one is needed"
FRACTION_TOP = "a fraction is at most 1"


def limit_reason(param: Param, side: str) -> str | None:
    """**Why `param`'s limit on `side`** (`"low"` or `"high"`) **stands** (the console settings
    design's §4; the PI, 2026-11-16, "Hard limits only where impossible"): the standard reason
    where the bound marks where a value cannot be -- a lowest of 0 (`BELOW_ZERO`), a lowest of 1 on
    a count (`COUNT_UNITS`, `BELOW_ONE`), a highest of 1 on a fraction (`FRACTION_TOP`) -- else
    the task's own one line (`Param.why`), else `None`: a limit with no reason, which the load
    warns of (`check.UNEXPLAINED_LIMIT`). `None` too where the side declares no bound. **The
    standard reason first** (the builder's call): a lowest of 0 cannot be past, whatever the
    task's line says of its other side."""
    if side not in ("low", "high"):
        raise ValueError(f"a limit's side is 'low' or 'high', not {side!r}")
    bound = _real(param.low if side == "low" else param.high)
    if bound is None:
        return None
    if side == "low" and bound == 0:
        return BELOW_ZERO
    if side == "low" and bound == 1 and param.unit in COUNT_UNITS:
        return BELOW_ONE
    if side == "high" and bound == 1 and param.unit == "fraction":
        return FRACTION_TOP
    return param.why or None


def _real(bound: object) -> float | None:
    """A declared bound a start is held to: a finite real number that is not a `bool`,
    or `None` -- for no bound, and for one `Param` cannot compare, which the pre-flight
    fails closed on instead (`preflight.values`). One past a float's range is refused before
    this reads it (`Param.__post_init__`; XC-423)."""
    if isinstance(bound, bool) or not isinstance(bound, (int, float)):
        return None
    return bound if math.isfinite(bound) else None


def _count(choices: object) -> object:
    """How many `choices` a setting offers, as a refusal says it, or `"declared"` where they are
    no collection that counts."""
    try:
        return len(choices)
    except TypeError:
        return "declared"


def _past_float(number: int) -> bool:
    """Whether an integer is past a float's range: `float(10**400)` raises `OverflowError`."""
    try:
        float(number)
    except OverflowError:
        return True
    return False


@dataclass(frozen=True, slots=True)
class P:
    """A reference to a declared parameter, usable anywhere a value is."""

    name: str


@dataclass(frozen=True, slots=True)
class Remembered:
    """The marker for a window with deliberately nothing in it.

    A memory-guided saccade scores gaze against a location the animal must hold in
    memory; the defining feature of the paradigm is that the display is blank there.
    That is indistinguishable, from the outside, from an author who forgot to show
    the stimulus -- so the two are made distinguishable by making one of them
    something you have to write down.
    """


REMEMBERED = Remembered()


@dataclass(frozen=True, slots=True)
class Polar:
    """**A position as its eccentricity and direction: how a task writes one by default** (the
    PI, 2026-10-19: "Polar first, x-y allowed"). `Polar(8, 45)` is 8° of visual angle from
    straight ahead, 45° counter-clockwise from rightward (engine spec §5.1's convention: 0°
    right, counter-clockwise positive, +y up), converted exactly to the per-axis degrees the
    screen is drawn in (`geometry.polar_deg`). Accepted wherever a position is: a stimulus's,
    each eye's own, an `Update`'s, a window's center and an array's center; either field may be
    a setting. A pair `(x, y)` stays for axis-aligned designs -- a grid, a meridian, the
    calibration constellation -- and is per axis: `(8·cos 45°, 8·sin 45°)` is 7.975° out, not
    8°, which is why a task file that computes a position from `cos` and `sin` is warned at
    load (`check`'s `computed-position`).

    Named for the coordinates it holds, as `Disc` and `Array` are for what they draw; its fields
    are the PI's words, "at eccentricity e, direction θ", the direction an angle as a grating's
    drift direction is."""

    eccentricity: "float | P"
    direction: "float | P"


def is_point(value: object) -> bool:
    """**A position written out in numbers**: a `Polar` whose eccentricity and direction are
    numbers, or an (x, y) pair of two numbers, a tuple or a list. What check 8 reads among the
    choices of a setting that is a whole position (`check._points`), and what makes a setting one
    on the console (`review.declares_position`; XC-401's second fix round, N1): one function, so
    the two cannot read a setting differently. A `bool` is no number, here as elsewhere."""

    def number(item: object) -> bool:
        return isinstance(item, (int, float)) and not isinstance(item, bool)

    if isinstance(value, Polar):
        return number(value.eccentricity) and number(value.direction)
    return isinstance(value, (tuple, list)) and len(value) == 2 and all(number(v) for v in value)


def position_of(at: object, values: dict) -> tuple[float, float]:
    """A position as the per-axis degrees everything downstream reads -- the screen, the gaze
    windows, the checks: a `Polar` converted exactly (`geometry.polar_deg`), a pair coordinate by
    coordinate, a whole-point setting as its value is. Floats and `math` only: `screen.resolve`
    reads each stimulus's position through it at a frame. A gaze window's center is read through it
    once, between trials (`gaze._judged`), where until XC-413 it was read every frame."""
    if isinstance(at, P):
        at = _value(at, values)
    if isinstance(at, Polar):
        return polar_deg(float(_value(at.eccentricity, values)),
                         float(_value(at.direction, values)))
    return (float(_value(at[0], values)), float(_value(at[1], values)))


@dataclass(frozen=True, slots=True)
class Window:
    """A named region gaze, a joystick or a touch is tested against.

    Declared rather than referred to in passing: position and radius are exactly
    what an experimenter tunes, so both may be parameters, and a task naming a
    window nothing declares has no criterion at all.
    """

    name: str
    #: Its center: a `Polar` by default, or a per-axis pair (`Polar`'s docstring says when).
    at: "Polar | tuple[float, float] | P"
    radius: "float | P"
    #: The stimulus this window scores, by name -- or `REMEMBERED` when nothing is
    #: displayed there on purpose. **Unset is refused at load**, because the whole
    #: value of the coupling is that "nothing is there" has to be a claim someone
    #: made rather than a state the task fell into. With it, a hold on a window
    #: whose stimulus is not on the display is a load-time error instead of a
    #: silently different experiment (S1a §11).
    on: "str | Remembered | None" = None
    #: `"both"`, `"left"` or `"right"`. The tracker is binocular (architecture
    #: §1: 500 Hz binocular dDPI), so a per-eye criterion is available and is the
    #: correct primitive on a stereoscope: under dichoptic presentation the
    #: non-viewing eye deviates to its phoria rather than following the stimulus, and
    #: scoring it against a conjugate estimate scores an average of one eye doing the
    #: task and one eye not looking at the stimulus (S1a §12).
    eye: str = "both"


@dataclass(frozen=True, slots=True)
class Guard:
    """Base for the guard vocabulary (S1 §2.2). A guard is data: the framework
    evaluates it, the task never does."""


@dataclass(frozen=True, slots=True)
class After(Guard):
    """Elapsed time in seconds, from state entry by default.

    **`since` moves the zero.** Timed from state entry, an interval starts before the
    stimulus it follows exists: the transition happens during a frame and the flip
    that carries the stimulus is 8-33 ms later, depending on refresh rate and where
    in the frame the transition landed. Every SOA written that way is wrong by a
    variable amount -- and variable error is worse than constant error, because it
    cannot be corrected offline. `After(0.05, since=Onscreen("task"))` runs from the
    photodiode saying the stimulus reached the display.

    A plain `After` is the only guard that bounds a wait by construction, which is
    why the checker asks about it by type. **One with a `since` is not**: if the flip
    is dropped or the patch occluded, the guard never arms, so a state relying on it
    alone could wait forever -- and check 4 refuses that.
    """

    seconds: "float | P"
    #: What starts the clock. `None` is state entry.
    since: "Guard | None" = None


@dataclass(frozen=True, slots=True)
class Entered(Guard):
    """Gaze entered a window and settled, or is inside it as its state begins (EYE-30: on the
    state's first judged frame). Pairs with `Exited`."""

    window: str


@dataclass(frozen=True, slots=True)
class Exited(Guard):
    """Gaze left a window after acquiring it."""

    window: str


@dataclass(frozen=True, slots=True)
class Hold(Guard):
    """Gaze continuously inside a window for a duration. ML's `holdfix`.

    Imperative rather than past tense, because a task file describes what should
    happen rather than what did. Distinct from `Entered` followed by `After`, because the hold restarts if gaze
    leaves -- and because the staleness policy differs: a hold spanning a tracker
    stall is not a hold that was observed (S5 §4.1).
    """

    window: str
    seconds: "float | P"


@dataclass(frozen=True, slots=True)
class SaccadeTo(Guard):
    """A detected saccade landing in a window. Detection is the versioned
    Engbert-Kliegl component (S5 §5), never re-derived per task.

    **Any saccade the detector puts at rest (its stop field, `Saccade.stop`, as `saccade.detect`
    reports it) on this state's first frame or after, wherever its onset fell, judged where it
    landed** (EYE-19, revised 2026-10-30 to 2026-11-07, the PI), the window being the one drawn on
    the frame the saccade lands, never later. One begun in the state comes to rest on its first
    frame or after, a stop following its onset, and one begun before it was in flight as it began,
    which counts here, whatever edge began the state (the PI, 2026-11-06, "Count it both ways": "a
    saccade already under way at the go cue counts where it lands"). So for this guard XC-410's "it
    must start in the state" decides nothing, and governs only a `SaccadeOnset` (review 9 of the
    saccade rules, its I1, 2026-11-07); a saccade whose eye stopped before the state's first frame
    landed in the state before and counts for nothing here, wherever its onset fell. So an intrasaccadic jump is
    scored where the eye lands, so is the saccade that leaves fixation, so is one begun just before
    the go cue, whether the cue's own state asks for it or a state the eye leaving fixation enters,
    and so, past the go cue, is one begun just before any state that asks for it, one a plain timer
    began included: XC-410's own case. **The PI answered (2026-11-07, asked in the UI)**, whether a
    state that waits for a saccade to the target counts any saccade whose eye stops there,
    wherever its onset fell: "Yes, count where it lands (Recommended)"."""

    window: str


@dataclass(frozen=True, slots=True)
class SaccadeOnset(Guard):
    """A saccade began, wherever it lands. What a gaze-contingent update rides.

    **Only a saccade begun in this state** (EYE-19, revised 2026-10-30), seen on the frame the
    detector confirms it, by every `SaccadeOnset` of the state asking then, a clock's
    (`After(since=SaccadeOnset())`) and an edge's alike: XC-410's "it must start in the state",
    which since 2026-11-07 governs this guard alone (a `SaccadeTo` counts by where the eye stopped).
    **A saccade in flight as the state began never satisfies it** (EYE-19, revised 2026-11-04 to
    2026-11-07): it counts here for its landing alone, a `SaccadeTo`'s, its onset having been
    before this state, even when the detector confirms it only here. So a state left on a
    `SaccadeOnset` for one that asks where the eye lands waits, through a saccade begun before it,
    for the next. Whether a saccade in flight as a go cue's state began should satisfy that state's
    `SaccadeOnset` the PI answered on 2026-11-07 with a principle: "if a saccade starts during a
    cue, before the go period, that would be an early saccade error"; of a saccade that starts a
    little before the fixation point goes off, still in the window then: "if it is still in the
    fix window when the fix dims (go cue), then it is fine". So it does not, as built: a timer
    that opens a response window after the cue would otherwise count a response already moving as
    that window's start, an early error where the window calls one. The one way of writing a task
    where such a saccade does not count, a state a timer or a completed hold begins whose
    `SaccadeOnset` edge goes on to another state, gets a warning at load (XC-455, not built yet;
    waits on that item)."""


@dataclass(frozen=True, slots=True)
class Onscreen(Guard):
    """The photodiode says the stimulus reached the display (S6 §3).

    Named for the world rather than for our intention, which is the whole
    distinction: a state waiting on `Onscreen` advances on evidence, not on the
    belief that a flip happened.
    """

    patch: str = "task"


@dataclass(frozen=True, slots=True)
class Pressed(Guard):
    device: str


@dataclass(frozen=True, slots=True)
class Released(Guard):
    device: str


@dataclass(frozen=True, slots=True)
class Touched(Guard):
    """**A new touch inside a window**: a finger came down inside it **after this state began**
    (the PI, 2026-12-07: "touch starts the trial", and a finger already resting on the dot "must
    lift and touch again"). A finger down from before -- resting on the screen as a trial starts,
    or still on the fixation dot as the go state begins -- must lift and touch again before it
    counts, so a held finger never decides trial after trial. The touch analogue of `Entered`.

    **An edge the touch world follows** (`touch.World`, the demo's `pointer.Pointing`): it sees
    the panel each frame, and a contact counts once the world has seen the panel up since the
    state began (or the state began with no finger down). Never by comparing a touch's stamp with
    the trial's clock, which are not one clock (a demo's panel stamps `time.monotonic`, a trial is
    paced on `time.perf_counter`). A lift and a new touch inside one frame are one contact."""

    window: str


@dataclass(frozen=True, slots=True)
class HoldTouch(Guard):
    """**A finger kept down inside a window for a duration**: gaze's `Hold`, by touch (the PI,
    2026-12-07: the animal "must continue to touch the fixation dot until they make their response
    to the target"). The trial loop derives it as it derives `Hold`, from whether a finger is down
    inside the window on each frame (`Touching`): continuously since the state began, its first
    frame counting, and **restarted by a lift or a slide out of the window** -- which `Untouched`
    sees, as `Exited` sees gaze leave. Imperative, as `Hold` is."""

    window: str
    seconds: "float | P"


@dataclass(frozen=True, slots=True)
class Untouched(Guard):
    """**The finger left a window it was down inside**: lifted, or slid out of it, on this frame
    -- the touch analogue of `Exited`, and how a task says a touch hold broke (the PI, 2026-12-07:
    lifting before the dot dims is a break, as leaving fixation before go is on the eye rig). A
    finger not inside as the state begins has left nothing. The loop derives it from `Touching`,
    as it derives `Exited` from gaze's membership."""

    window: str


@dataclass(frozen=True, slots=True)
class Touching(Guard):
    """**The loop's question, never a task's**: is a finger down inside `window` now, whenever it
    came down? What `HoldTouch` and `Untouched` are derived from (`run._Loop`), asked of the touch
    world every frame as gaze's membership is (`World.in_window`), and never strobed. The checks
    refuse it in a task (`touch-membership`)."""

    window: str


@dataclass(frozen=True, slots=True)
class ChairStill(Guard):
    """`wl-xtilt`'s motion gate, its signal "Tilt": the chair is quiet enough to proceed."""


@dataclass(frozen=True, slots=True)
class FeatureAbove(Guard):
    """A neural feature over threshold. Tier-3 gating (S7); the decision stays in
    `taskd`, never in the feature client.

    Named for the *feature* rather than for a rate, because `FeatureSource` publishes
    whichever of the two feature types an experiment chose (S7 §5) and may one day
    publish something that is not a rate at all -- a phase, a decoder output.
    """

    source: str
    threshold: float


@dataclass(frozen=True, slots=True)
class Response(Guard):
    device: str


@dataclass(frozen=True, slots=True)
class ByHand(Guard):
    """**A person accepted the hold by key** (the eye-calibration block's design §3, "The manual key
    (A)"): the calibration key, pressed on the console, reached the rig on this frame. It travels the
    mark's fast path (`link.BY_HAND`, on the mark socket) and the trial loop reads it **before the
    gaze signal's test** (`run.run_trial`'s `by_hand`), so it fires while no eye is tracked: on a
    lost signal, in a blink, before a first map. Read only in a state that waits on it; one press
    is taken once, and one waiting as a trial ends, or between trials, counts for nothing
    (`taskd.Session._play`). `check` refuses it in a state that shows no stimulus as it is entered
    (`by-hand-without-a-dot`): a person accepts a hold on something the animal was shown."""


@dataclass(frozen=True, slots=True)
class On:
    """One guarded transition: when `guard` fires, do `do`, then go to `to`.

    Actions belong on the transition rather than on the destination because the
    scoring action -- reward -- happens on the *edge* that scores. A terminal
    outcome has no state to enter, so an entry action could never express it.
    """

    guard: Guard
    to: "str | Outcome"
    do: list["Action"] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class State:
    name: str
    enter: list[Action] = field(default_factory=list)
    go: list[On] = field(default_factory=list)
    #: Declared when a state deliberately has no time bound -- free viewing of
    #: natural images is the motivating case (S1 §5.4). The checker refuses an
    #: undeclared one, so an unbounded wait is always a choice on the record
    #: rather than an omission nobody noticed.
    unbounded: bool = False


@dataclass(frozen=True, slots=True)
class Tolerances:
    """How long the gaze signal may be interrupted before the trial ends.

    **Two graces, because they are two phenomena.** A blink is the animal; tracker
    loss is the rig. They look identical in the data -- gaze leaves the window -- so
    scoring both as fixation breaks inflates a session's break rate with equipment
    failure, invisibly, and an animal looks worse than it is.

    `blink` defaults to zero: a task that tolerates blinks says so, because the other
    way round a task inherits a tolerance nobody chose and reports holds that were
    never observed. `tracker_lost` defaults to 50 ms, which is the OpenIrisDPI paper's
    reported stall maximum (~2% of frames >= 10 ms, max ~50 ms), a placeholder until
    V3(a) -- that is the tracker's behaviour, not the animal's, and blaming the animal
    for it would cost roughly one trial in every few.

    `None` switches enforcement off, explicitly: a joystick-only task has no gaze
    criterion to protect and should not abort because a camera nobody is using
    dropped out.
    """

    blink: "float | P | None" = 0.0
    tracker_lost: "float | P | None" = 0.05


@dataclass(frozen=True, slots=True)
class Trial:
    start: str
    states: list[State]
    params: list[Param] = field(default_factory=list)
    #: Hand-written windows and `ObjectWindows` families, in one list: a window is a
    #: window whether an author typed it or an array generated it, and keeping them
    #: apart would mean every check that walks windows had to walk two lists.
    windows: "list[Window | ObjectWindows]" = field(default_factory=list)
    tolerances: "Tolerances" = field(default_factory=lambda: Tolerances())
    #: Which setup the task is written for: `"direct"`, `"stereoscope"` or `"either"`
    #: (direct-view spec §3). **`"either"` is safe as the default** because the field
    #: check runs against the setup the session chose -- `taskd` and `wlx check` pass
    #: the session's geometry (`wlx run --rig --view`) -- so an undeclared task in the
    #: stereoscope is held to its mask. Disparity, a random-dot stereogram
    #: or a stimulus shown to one eye needs `"stereoscope"`, and the checker says so.
    view: str = "either"
    #: The bottom layer (engine spec §4.4, §7.5): an absolute color, or `None` for the
    #: black default. A task using Weber contrast declares its own.
    background: "Color | P | None" = None
    #: Each eye's own background, stereoscope only; `None` is `background`.
    background_left: "Color | P | None" = None
    background_right: "Color | P | None" = None
    #: **The task's own screen between trials** (DISP-35; the PI, 2026-11-21: "Make the
    #: between-trials screen a console setting: background only by default, or the task's own
    #: choice, such as a dimmer gray or a black screen"), nothing on it but this light. **What the
    #: screen shows is a console setting on every task** (`BETWEEN_TRIALS`, `between_settings`), and
    #: this is the task's way to choose its default: `None`, the default, leaves it the trial's own
    #: background (each eye's through the stereoscope), as it always was; an absolute light, `Gray`
    #: or `xyY`, as a background is written, shown to both eyes -- a dimmer gray, or black at
    #: `Gray(0.0)` -- is offered as `BETWEEN_OWN` and starts. Written with a parameter, that
    #: parameter is a console setting too, and the load check holds it to what it holds a
    #: background to (declared, absolute, within the panel).
    between: "Color | P | None" = None
    #: One of `PERIPHERY`.
    periphery: str = "true_angle"

    #: Its counting table (engine spec §16.1; engine build C2a): what each outcome does to its
    #: condition's count. `None` is undeclared, which `check.check_task` refuses in a task's
    #: structure (the PI, 2026-10-11: "no default; each task declares"); a bare `Trial`, a test's
    #: or `check`'s, needs none.
    counting: "Counting | None" = None


@dataclass(frozen=True, slots=True)
class Bounded:
    """A reference to an entry in the rig/subject bounded config (S8 §4).

    The task names it; it never holds the value. Resolution happens against the
    subject's ceiling at run time, in the process that also owns the accounting.
    """

    name: str


@dataclass(frozen=True, slots=True)
class Action:
    """Base for the action vocabulary (S1 §2.3)."""


@dataclass(frozen=True, slots=True)
class Appearance:
    """What a stimulus looks like. Never what it is *for* -- that is its window.

    Separating the two is what lets a visual search task switch from circles among
    squares to penguins among elephants **without touching the task**: the structure
    is identical and only an appearance changes. Since appearance can be a parameter
    (§`Param.choices`), that switch is a value applied in an inter-trial interval
    rather than a new task or a new block.
    """


@dataclass(frozen=True, slots=True)
class Disc(Appearance):
    size: "float | P" = 1.0
    contrast: "Contrast | P | None" = None
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Square(Appearance):
    size: "float | P" = 1.0
    contrast: "Contrast | P | None" = None
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Bar(Appearance):
    """For receptive-field mapping."""

    length: "float | P" = 4.0
    width: "float | P" = 0.5
    orientation: "float | P" = 0.0
    contrast: "Contrast | P | None" = None
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Gabor(Appearance):
    """Field names throughout: `sf` is spatial frequency in cycles per degree,
    `sigma` the Gaussian envelope. A model writing
    `spatial_frequency_cycles_per_degree` has not read a methods section."""

    sf: "float | P" = 2.0
    orientation: "float | P" = 0.0
    phase: "float | P" = 0.0
    contrast: "Contrast | P | None" = None
    sigma: "float | P" = 1.0
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Dots(Appearance):
    """A random-dot kinematogram. `seed` is the stimulus: motion is a pure function
    of parameters, seed and frame index, so a trial reconstructs exactly (S4 §5)."""

    coherence: "float | P" = 0.5
    direction: "float | P" = 0.0
    speed: "float | P" = 5.0
    density: "float | P" = 1.0
    aperture: "float | P" = 5.0
    seed: int = 0
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


#: **A look's kind in people's words, where its class's name is not** (the PI, 2026-11-20, from his
#: try-out of the page: "ring" everywhere, not "Annulus"): what a console's segment, a summary line,
#: the changes feed, the moments of a run, a warning and the review say a look of the class by
#: (`kind_words`; `review.appearance_words`). **The class keeps its name** in a task file and in the
#: record, which writes an appearance as `{"class": "Annulus", ...}` (`record`), so what wl-preproc
#: reads is unchanged.
KIND_WORDS = {"Annulus": "Ring"}


def kind_words(looks: object) -> str:
    """**What people call a look of `looks`'s class** (`KIND_WORDS`), else its class's name.
    Formatting, not derivation."""
    name = type(looks).__name__
    return KIND_WORDS.get(name, name)


@dataclass(frozen=True, slots=True)
class Annulus(Appearance):
    inner: "float | P" = 1.0
    outer: "float | P" = 2.0
    contrast: "Contrast | P | None" = None
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Cross(Appearance):
    """A plus sign. The other thing people fixate, besides a disc."""

    size: "float | P" = 0.5
    thickness: "float | P" = 0.1
    contrast: "Contrast | P | None" = None
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Polygon(Appearance):
    """`sides=3` a triangle, `sides=4` a diamond, and so on. One appearance rather
    than a class per shape -- the same reasoning that produced `Stimulus`."""

    sides: int = 3
    size: "float | P" = 1.0
    orientation: "float | P" = 0.0
    contrast: "Contrast | P | None" = None
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Grating(Appearance):
    """A grating in a hard aperture. Distinct from `Gabor`, whose envelope is
    Gaussian -- the difference matters for edge artifacts and for spatial-frequency
    bandwidth, which is why the field names them separately."""

    sf: "float | P" = 2.0
    orientation: "float | P" = 0.0
    phase: "float | P" = 0.0
    contrast: "Contrast | P | None" = None
    aperture: "float | P" = 5.0
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Plaid(Appearance):
    """Two superimposed gratings. `angle` is the separation between components."""

    sf: "float | P" = 2.0
    orientation: "float | P" = 0.0
    angle: "float | P" = 90.0
    contrast: "Contrast | P | None" = None
    aperture: "float | P" = 5.0
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Checkerboard(Appearance):
    """RF mapping and evoked potentials."""

    check_size: "float | P" = 1.0
    contrast: "Contrast | P | None" = None
    aperture: "float | P" = 10.0
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Noise(Appearance):
    """`exponent` 0 is white, 1 is pink, 2 is brown. `seed` is the stimulus, so a
    trial reconstructs exactly; `refresh_hz` above zero makes it dynamic."""

    exponent: "float | P" = 1.0
    contrast: "Contrast | P | None" = None
    aperture: "float | P" = 5.0
    refresh_hz: "float | P" = 0.0
    seed: int = 0
    #: Device-independent colour, or `None` when the light is a `contrast` against the
    #: trial's background. On the appearance rather than the stimulus because colour is
    #: a feature: "red among green" and "circles among squares" are then the same kind of
    #: switch, and both are values a parameter can carry (S1a §4).
    color: "Color | P | None" = None


@dataclass(frozen=True, slots=True)
class Picture(Appearance):
    asset: str = ""
    size: "float | P" = 10.0


@dataclass(frozen=True, slots=True)
class Movie(Appearance):
    asset: str = ""
    size: "float | P" = 10.0
    loop: bool = False


@dataclass(frozen=True, slots=True)
class Blank(Appearance):
    """Nothing. A catch trial's stimulus is not the absence of a `Show` -- it is a
    `Show` of nothing, which is what makes catch and non-catch trials structurally
    identical and therefore comparable."""


@dataclass(frozen=True, slots=True)
class Form:
    """A disparity field across a patch: depth at every point, not one number.

    `Stimulus.disparity` displaces a whole stimulus, which is position disparity and
    nothing else. Everything the 3D-shape and surface literature is built on -- a
    slant, a curvature, a corrugation -- is a *field*, and a patch carrying one has
    no single disparity to displace by.
    """

    def range(self, values: dict) -> "tuple[float, float]":
        """The least and greatest disparity this form reaches, in degrees."""
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class Corrugation(Form):
    """A sinusoidal depth grating: the standard probe for disparity-defined shape.

    `sf` is in cycles per degree of visual angle, `amplitude` the peak disparity in
    degrees, `orientation` the corrugation's axis in degrees.
    """

    sf: "float | P" = 0.5
    amplitude: "float | P" = 0.1
    orientation: "float | P" = 0.0
    phase: "float | P" = 0.0

    def range(self, values: dict) -> "tuple[float, float]":
        peak = abs(float(_value(self.amplitude, values)))
        return (-peak, peak)


@dataclass(frozen=True, slots=True)
class Slant(Form):
    """A planar disparity gradient, in degrees of disparity per degree of position.

    The extreme disparity depends on how wide the patch is, so `range` is answered
    against the aperture rather than reported on its own -- an amplitude quoted
    without the aperture it spans is not a quantity.
    """

    gradient: "float | P" = 0.05
    orientation: "float | P" = 0.0

    def range(self, values: dict, aperture: float = 0.0) -> "tuple[float, float]":
        reach = abs(float(_value(self.gradient, values))) * aperture / 2.0
        return (-reach, reach)


@dataclass(frozen=True, slots=True)
class RDS(Appearance):
    """A random-dot stereogram: form carried by binocular disparity alone.

    **`correlation` is why this is its own appearance.** +1 is an ordinary
    stereogram, 0 is uncorrelated noise, and **-1 is anticorrelated** -- dots of
    opposite contrast in the two eyes. That is the control condition every disparity
    paper is asked for, because V1 responds to it while perceived depth inverts or
    vanishes, so it separates a correlation-based response from a depth-based one.
    There is no way to express it by displacing a stimulus, which is all
    `Stimulus.disparity` can do.

    A parameter, so correlated and anticorrelated conditions interleave within a
    session. Comparing them across sessions compares two states of the animal.

    `seed` is the stimulus: the dot field is a pure function of parameters, seed and
    frame index, so a trial reconstructs exactly (S4 §5).
    """

    correlation: "float | P" = 1.0
    #: Internal depth structure, or `None` for a frontoparallel patch at whatever
    #: disparity the stimulus carries.
    form: "Form | None" = None
    density: "float | P" = 1.0
    dot_size: "float | P" = 0.1
    aperture: "float | P" = 5.0
    contrast: "Contrast | P | None" = None
    seed: int = 0
    color: "Color | P | None" = None

    def disparity_range(self, values: dict) -> "tuple[float, float]":
        """The least and greatest disparity anywhere in this patch.

        What check 8 needs: a patch centred safely can still push one eye's image
        off the panel at the extreme of its corrugation, and only that eye's.
        """
        if self.form is None:
            return (0.0, 0.0)
        if isinstance(self.form, Slant):
            return self.form.range(values, float(_value(self.aperture, values)))
        return self.form.range(values)


#: What tells the animal which object of an `Array` is its target (`Array.found_by`; the PI,
#: 2026-10-31, on the engine C3 plan's Appendix B, item 17, "Refuse only odd-one-out tasks
#: (Recommended)"): `"look"`, its look alone, the odd one out; or `"cue"`, something else the trial
#: shows -- a cue, a remembered sample, a place; or `"none"`, no target at all: a catch, whose right
#: answer is no look at any object (the pop-out revision design's §8; its plan's Task 4).
FOUND_BY = ("look", "cue", "none")

#: **The target's place drawn among the trial's own objects** (`Array.place`; the drawings'
#: try-out revision, its spec's Goal 2: "either 'any', meaning each trial the target is placed among
#: the ring's positions with equal chance, or one chosen position"). Between trials the rig draws
#: the index among that trial's own `n` objects, each as likely, after the staircase, a condition,
#: the full task and a person have given `n` (`taskd.Session._place`), and writes it into the
#: array's `target` setting, its line naming it `drawn: "place"` (`taskd.PLACE`).
ANY_PLACE = "any"
#: **The target at the position its `target` setting holds** (`Array.place`). **A chosen position
#: past the ring falls back to `ANY_PLACE`** for that trial (the PI, 2026-11-28, in the UI: never
#: wrapped, never refused): drawn among its own objects as "any" is, its line keeping the setting
#: at the position chosen, and the layout warns once as the values come to put it there
#: (`check.PLACE_PAST_RING`).
CHOSEN_PLACE = "chosen"
#: **What a place says** (`Array.place`): a place setting's choices, each one of these.
PLACES = (ANY_PLACE, CHOSEN_PLACE)


def place_index(value: object, n: int) -> int:
    """**Where a placed array's target is, read between trials** (`Array.target_index`): a whole
    number `0 <= p < n` as itself; `ANY_PLACE` and a position past the ring (or below 0) as 0, the
    reading of a place a run has not resolved -- a layout check, a drawing -- since a run resolves
    every such place first (`taskd.Session._place`), "any" to the index it drew and a position past
    the ring to the one it falls back to. `n >= 1`. Pure; it allocates nothing, so `object_looks`
    may ask it in a frame."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0
    index = int(value)
    return index if 0 <= index < n else 0


def is_place(param: object) -> bool:
    """**Whether `param` is a place setting**: one whose choices are `PLACES`, "any" and "chosen",
    which an array's `place` names (`Array.place`), so a run draws the target's place on the
    trials it says "any". **The one definition** (the drawings' try-out revision's review, M8):
    the load's check of an array's place (`check._block_faults`), the console's place group
    (`web._place_of`, `web._placed_said`) and what a run counts (`chosen_places`) each ask it, a
    task's `Param` or a frame's `ParamRow` alike."""
    choices = getattr(param, "choices", None)
    try:
        return bool(choices) and set(choices) == set(PLACES)
    except Exception:  # noqa: BLE001 -- choices that cannot be compared name no place
        return False


def chosen_places(params, values: dict) -> "tuple[str, ...]":
    """**The place settings at a chosen position in `values`** (`is_place`, `CHOSEN_PLACE`), in
    `params`' order: **a trial run at one counts toward neither moving up nor moving back, and
    steps no staircase** (the PI, 2026-11-28, on the drawings' try-out revision's review: "Don't
    count them", and 2026-11-29, "Don't step it"; TRN-15), since
    with its target held at one place the animal could answer by place rather than by color. It
    still runs and is recorded, its line keeping the place chosen. Read between trials, by the run
    as it hands a trial to its scheduler (`taskd.Session.run`, `scheduler.Scheduler.record`'s
    `aside`), by a run going on from its record (`taskd.went_on`, from each line's `params`) and by
    the console, which says so where the stage's progress shows (`web._trainer`). Pure."""
    return tuple(param.name for param in params
                 if is_place(param) and values.get(param.name) == CHOSEN_PLACE)


@dataclass(frozen=True, slots=True)
class Array(Appearance):
    """`n` objects evenly spaced on a ring, one of them the target.

    **This exists so that set size is a value.** Written the obvious way -- an
    N-object array as N separate `Show` actions -- set size becomes a change to the
    *shape* of the task: a different task file for four objects and eight, unavailable
    to live editing, and untouchable by a parameter. That is the commonest
    manipulation in visual search, and visual search is the lab's programme.

    An appearance rather than an action, so the whole array is **one named stimulus**
    on the display. The rest of the system -- `Hide`, `Update`, the visibility
    analysis, the review artifact -- then needs to know nothing about arrays.
    """

    n: "int | P" = 4
    radius: "float | P" = 8.0
    #: Index of the target within the ring. A parameter, so target position is
    #: manipulable between trials like anything else.
    target: "int | P" = 0
    looks: "Appearance | P" = field(default_factory=Disc)
    #: What the other objects look like. Target and distractors differing in exactly
    #: one property is what makes this a feature-search array rather than a
    #: collection of unrelated shapes -- and `looks`/`among` being parameters is what
    #: makes "red among green" and "circle among squares" the same task.
    among: "Appearance | P" = field(default_factory=Disc)
    #: Where object 0 sits, in degrees counter-clockwise from the positive x axis.
    #: Randomising it between trials is what stops an animal learning positions.
    phase: "float | P" = 0.0
    #: **What tells the animal which object is the target**, one of `FOUND_BY` (the PI,
    #: 2026-10-31, "Refuse only odd-one-out tasks (Recommended)"). `"look"`, the default: the
    #: target is the object whose look differs from its distractors', the odd one out, as in a
    #: pop-out search, so a target that can look like its distractors, or two objects whose looks
    #: swap within a block, leaves no answer and is refused at load (`check.impossible`).
    #: `"cue"`: something else the trial shows names it -- a cue, a remembered sample, a place --
    #: as in a cued two-choice task, whose target and distractor can look alike by design; the
    #: load then warns that a cue must name the target, and refuses neither (`cued-target`).
    #: `"none"`: **no target**, a catch (the pop-out revision design's §8): its objects may all
    #: look alike, since that is the catch, so neither look check judges it, and a structure
    #: scoring a `SaccadeTo` or a `Hold` on its family's target is refused at load (`bad-array`).
    #: Its `target` is still the place an odd one would hold, which the record writes as
    #: `odd_place`.
    #:
    #: **A place left empty** is a `Blank` among its looks (`looks` or `among`): the screen draws
    #: no object there, the record writes that object `drawn: false`, and the layout checks read no
    #: object there.
    found_by: str = "look"
    #: **Where the target is placed** (the drawings' try-out revision, its spec's Goal 2): `None`,
    #: the default, at `target` as written, every reader as before; else a place, `ANY_PLACE` or
    #: `CHOSEN_PLACE`, or a place setting whose choices are those (`is_place`). At `"any"` the rig
    #: draws the target's index among the trial's own objects between trials and writes it into the
    #: `target` setting, which is then a setting (`check`'s `bad-block`); at `"chosen"` the target
    #: is at that setting's position, numbered from 0 at the first object, counterclockwise, as the
    #: record numbers `stimuli[].objects` and the windows `<of>.<i>`, **a position past the ring
    #: falling back to "any"** for that trial (`CHOSEN_PLACE`). Every reader of the target reads it
    #: through `target_index`.
    place: "str | P | None" = None

    def positions(
        self, values: dict, at: "tuple[float, float]" = (0.0, 0.0)
    ) -> "list[tuple[float, float]]":
        """Object centers, in the degrees `at` is given in, for an array whose center is `at`.

        **A true circle of visual angle about the array's own direction** (the PI, 2026-10-19,
        "True circle": "every object exactly R from the array's center in visual angle,
        wherever the array is"), so neighbors are `2·asin(sin R·sin(π/n))` apart at any phase
        (`geometry.ring_spacing_deg`). Object `i` is at `phase + 360 i / n` degrees
        counter-clockwise from the array's local rightward axis, the frame a shape's orientation
        is drawn in (`geometry.on_circle_deg`; `viewport.local_true_angle`)."""
        n = int(_value(self.n, values))
        radius = float(_value(self.radius, values))
        phase = float(_value(self.phase, values))
        return [on_circle_deg(at[0], at[1], radius, phase + 360.0 * i / n) for i in range(n)]

    def target_index(self, values: dict) -> int:
        """**Which object is the target**, at `values`: `target` as a whole number; for a placed
        array (`place`) read by `place_index` against its own `n`, so a place a run has not
        resolved, and a position past the ring, read as 0, never past the objects. For an ordinary
        target nothing changes. Every reader of the target asks it: the looks (`object_looks`),
        the windows (`ObjectWindows`), the record (`record._stimuli`)."""
        target = int(_value(self.target, values))
        if self.place is None:
            return target
        return place_index(target, int(_value(self.n, values)))

    def object_looks(self, index: int, values: dict) -> "Appearance | P":
        target = self.target_index(values)
        return self.looks if index == target else self.among


def _value(value, values: dict):
    """A parameter reference against bound values, for expansion.

    Missing is an error rather than a default, for the reason `run._resolve` gives:
    a set size that silently became zero would draw an empty screen, and an empty
    screen reads as an animal who will not work.
    """
    if isinstance(value, P):
        if value.name not in values:
            raise KeyError(f"no value bound for parameter {value.name!r}")
        return values[value.name]
    return value


@dataclass(frozen=True, slots=True)
class ObjectWindows:
    """The per-object windows an `Array` needs, declared once.

    One declaration rather than n, because n is not known until a trial runs. It
    generates `<of>.<i>` per object plus two aliases: **`<of>.target`**, and
    **`<of>.distractor`**, which is satisfied by any non-target object.

    The distractor alias is the point. Without it, every error saccade would have to
    be enumerated as one transition per object -- which is the same structure-versus-
    value problem one level down, and it would make the measurement search tasks
    exist to produce, target-versus-distractor, unavailable.
    """

    of: str
    #: **The windows' radius in degrees**, every object's alike; or `None` where `scale` gives it.
    radius: "float | P | None" = None
    eye: str = "both"
    #: **Each window's radius as a multiple of its own object's radius** (the console settings
    #: design's §5; the PI, 2026-11-16, "Grows in proportion"): `scale` times half the object's
    #: size at its own place (STE-05: a size is the full width), so a disc twice as big gets a
    #: window twice as big, and the ratio means the same whether the size is fixed or scaled by
    #: eccentricity (`size_at`). 3.0 is a 1.5° window about a 1° disc. Exactly one of `radius`
    #: and `scale` is declared, refused as built; a `scale` window on an array whose looks have
    #: no single `size` is refused at load (`check`'s `unsized-window`).
    scale: "float | P | None" = None

    def __post_init__(self) -> None:
        if (self.radius is None) == (self.scale is None):
            given = "both" if self.radius is not None else "neither"
            raise ValueError(
                f"the object windows of {self.of!r} declare exactly one of radius, in degrees, "
                f"and scale, a multiple of each object's radius; these declare {given}")

    def radius_at(self, array: Array, index: int, at: "tuple[float, float]",
                  values: dict) -> "float | P":
        """**Object `index`'s window radius**, the object drawn at `at`: `radius` as declared (a
        setting resolved where a window's is, `gaze`), or `scale` times half that object's own
        size at its place (`size_at`; STE-05). Between trials, where the windows are built
        (`expand`), never in a frame. `ValueError` for an object whose look has no single size,
        which the load refuses (`unsized-window`)."""
        if self.scale is None:
            return self.radius
        looks = _value(array.object_looks(index, values), values)
        if not isinstance(looks, SIZED_LOOKS):
            raise ValueError(
                f"the object windows of {self.of!r} are a multiple of each object's radius, and "
                f"object {index} is drawn as {type(looks).__name__}, which has no single size")
        return float(_value(self.scale, values)) * size_at(_value(looks.size, values), at) / 2.0

    def expand(self, array: Array, values: dict, at: object = (0.0, 0.0)) -> "list[Window]":
        """Each object's window, centered where the object is drawn: on the array's true circle
        about `at`, the array stimulus's own position in any form (`position_of`; XC-397: each
        window was on the ring about (0°, 0°) wherever the array was), **each of its own radius**
        (`radius_at`: by `scale`, each object's own size at its own place)."""
        at = array.positions(values, position_of(at, values))
        target = array.target_index(values)
        radii = [self.radius_at(array, i, xy, values) for i, xy in enumerate(at)]
        windows = [
            Window(f"{self.of}.{i}", at=xy, radius=radii[i], on=self.of, eye=self.eye)
            for i, xy in enumerate(at)
        ]
        windows.append(
            Window(
                f"{self.of}.target",
                at=at[target],
                radius=radii[target],
                on=self.of,
                eye=self.eye,
            )
        )
        windows.append(
            Window(
                f"{self.of}.distractor",
                # A stand-in no gaze is scored against: it names the array and the eye, and the
                # alias is judged by the objects it names, every one but the target (the loop's
                # membership; `gaze.Tracked`'s for a saccade).
                at=at[target],
                radius=radii[target],
                on=self.of,
                eye=self.eye,
            )
        )
        return windows

    def members(self, array: Array, values: dict) -> "dict[str, tuple[str, ...]]":
        """Alias name to the concrete object windows that satisfy it."""
        n = int(_value(array.n, values))
        target = array.target_index(values)
        return {
            f"{self.of}.target": (f"{self.of}.{target}",),
            f"{self.of}.distractor": tuple(
                f"{self.of}.{i}" for i in range(n) if i != target
            ),
        }


#: How a stimulus overlaps what is below it (engine spec §4.4): it covers it; its
#: light beyond the background adds to it; what is below shows only inside it (a
#: window) or is hidden inside it (a scotoma); it multiplies the contrast below (one
#: shapes another).
COMBINE = ("cover", "add", "window", "scotoma", "multiply")

#: How sizes behave away from the center (engine spec §5.3): each stimulus subtends its
#: declared degrees wherever it is. **The screen center's scale, `"center_scale"`, is retired**
#: (the PI, 2026-10-19, "Retire it": "Every stimulus is drawn in true visual angle; a task
#: declaring center scale is refused at load"; `check`'s `center-scale-retired`). The field keeps
#: its one value so a task that writes the default loads, and every task hashes, as before.
PERIPHERY = ("true_angle",)


@dataclass(frozen=True, slots=True)
class Stimulus:
    """Something on the display: a position, an appearance, and how it is shown.

    **Its position is written as eccentricity and direction by default**, `Polar(8, 45)`, or as
    a per-axis pair for an axis-aligned design (the PI, 2026-10-19; `Polar`).

    **One class, because the structure of a task does not change when the things in
    it change.** Position is cyclopean degrees; the display module maps it to
    per-eye viewport pixels using measured optics, so a task never names a pixel and
    the same task runs at a different distance, on a different panel, in either
    display mode, and on the kiosk.
    """

    #: The handle. `Hide` and `Update` address a stimulus by it, a `Window` names
    #: the one it scores, and the review artifact labels the timeline with it.
    #: Positional and required: an anonymous stimulus can be put up and never
    #: referred to again, which is the whole of what went wrong.
    name: str
    at: "Polar | tuple[float, float] | P"
    looks: "Appearance | P" = field(default_factory=Disc)
    disparity: "float | P" = 0.0
    #: `"both"`, `"left"` or `"right"`. Monocular and dichoptic presentation are
    #: first-class on a stereoscope: rivalry, monocular RF mapping and
    #: interocular-suppression designs all need one viewport to carry what the other
    #: does not. Distinct from disparity, which shifts one stimulus in both eyes.
    eye: str = "both"
    #: Drawing order: higher layers on top, ties in the order shown (engine spec §4.4).
    layer: int = 0
    #: One of `COMBINE`.
    combine: str = "cover"
    opacity: "float | P" = 1.0
    #: Each eye's own direction in degrees, after the vergence offset (engine spec §5.4),
    #: for dichoptic designs that place each eye's image themselves. Both or neither,
    #: never with a disparity, and only on the stereoscope; the checker refuses the rest.
    at_left: "Polar | tuple[float, float] | P | None" = None
    at_right: "Polar | tuple[float, float] | P | None" = None

    # Mapping a cyclopean position to each eye's direction (disparity, then the vergence
    # offset) is `screen.resolve`'s (engine build A1), from the session's `Geometry`; a
    # task names degrees, never pixels.


class Unchanged:
    """`Update`'s "leave this alone", which `None` cannot mean.

    `None` is a legal value for several stimulus properties, so a default of `None`
    would make "set it to nothing" and "do not touch it" the same instruction.
    """

    def __repr__(self) -> str:
        # No longer `# pragma: no cover`: the sentinel's legibility in a traceback
        # is a small contract and `tests/test_display.py` now holds it.
        return "UNCHANGED"


UNCHANGED = Unchanged()


@dataclass(frozen=True, slots=True)
class Show(Action):
    """Put a stimulus on the display. **It stays until `Hide` or the end of the
    trial** -- not until its state ends.

    State-scoped presentation was the original wording and it was wrong in a way no
    check could see: the reference task shows a fixation point in one state and asks
    for a hold on it in the next, so the point was removed at the exact frame the
    animal was asked to hold it. The task was written correctly and passed all ten
    checks. Persistence also makes `Hide` and `Update` mean something, which
    state-scoping did not.
    """

    stimulus: Stimulus


@dataclass(frozen=True, slots=True)
class Hide(Action):
    """Take a stimulus off the display, by name."""

    stimulus: str


@dataclass(frozen=True, slots=True)
class Update(Action):
    """Change properties of a stimulus already on the display, without an offset.

    Change detection, apparent motion and gaze-contingent updating all need one
    uninterrupted presentation with one property different. `Hide` followed by
    `Show` inserts an offset transient and at least one blank frame -- which is the
    exact confound those paradigms are built to avoid, so expressing them that way
    would be expressing a different experiment.
    """

    stimulus: str
    at: "Polar | tuple[float, float] | P | Unchanged" = UNCHANGED
    looks: "Appearance | P | Unchanged" = UNCHANGED
    disparity: "float | P | Unchanged" = UNCHANGED
    eye: "str | Unchanged" = UNCHANGED
    layer: "int | Unchanged" = UNCHANGED
    opacity: "float | P | Unchanged" = UNCHANGED
    at_left: "Polar | tuple[float, float] | P | Unchanged" = UNCHANGED
    at_right: "Polar | tuple[float, float] | P | Unchanged" = UNCHANGED

    def changes(self) -> dict:
        """The properties this actually sets. Empty means the action does nothing,
        which the checker refuses."""
        return {
            field_name: value
            for field_name, value in (
                ("at", self.at),
                ("looks", self.looks),
                ("disparity", self.disparity),
                ("eye", self.eye),
                ("layer", self.layer),
                ("opacity", self.opacity),
                ("at_left", self.at_left),
                ("at_right", self.at_right),
            )
            if not isinstance(value, Unchanged)
        }


@dataclass(frozen=True, slots=True)
class Score(Action):
    """Record a scored response *within* a trial (S1a §8).

    A trial emits scored events as it goes and the terminal outcome summarises. That
    is what lets a task express several correct targets -- *which* one was chosen is
    the thing the experiment is about, and it was previously not expressible anywhere
    -- and free viewing, where an animal moves between windows producing a sequence
    of responses rather than one.

    **The classification reuses `Outcome`**, because the same taxonomy applies at
    both grains: a single choice can be early, late, to a distractor or correct
    exactly as a whole trial can. A second vocabulary would have to be kept in step
    with this one for no gain.
    """

    window: str
    scored_as: Outcome


@dataclass(frozen=True, slots=True)
class Custom(Action):
    """Behaviour the vocabulary lacks, named rather than contained (S1 §8).

    Resolves to a reviewed component in the framework's own source. A task using
    one is flagged onto the human-review list beside the welfare-critical modules
    -- accepted is not the same as unremarkable.
    """

    name: str


@dataclass(frozen=True, slots=True)
class Mark(Action):
    """Strobe an event code -- what ML and the field both call an *event marker*.

    The code is allocated elsewhere (S2, ADR-0007) and validated at load; a task
    naming an unallocated one is refused.
    """

    code: int


class Reward(Action):
    """Deliver reward, by bounded-config reference.

    **Refuses a magnitude, deliberately and at runtime.** A type checker catches
    `Reward(0.15)` too, but nothing guarantees one is running on the machine that
    loads a generated task -- and welfare bounds that depend on someone having run
    a linter are not bounds. See S8 §7's welfare-critical module list.
    """

    __slots__ = ("ref",)

    def __init__(self, ref: "str | Bounded") -> None:
        if isinstance(ref, Bounded):
            ref = ref.name
        if not isinstance(ref, str):
            raise TypeError(
                f"Reward takes the name of a bounded-config entry, not "
                f"{type(ref).__name__}: a task may name how reward is configured "
                f"but never how much it is"
            )
        object.__setattr__(self, "ref", Bounded(ref))

    # **Compared, hashed and written by the size it names** (XC-342). Without these a `Reward`
    # inherits `Action`'s dataclass methods, which see no field of it: every two rewards then
    # compared equal and hashed alike whatever entry each named, and a test holding two tasks'
    # states equal could not see one paying another size.

    def __eq__(self, other: object) -> bool:
        if other.__class__ is not self.__class__:
            return NotImplemented
        return self.ref.name == other.ref.name  # type: ignore[attr-defined]

    def __hash__(self) -> int:
        return hash((Reward, self.ref.name))

    def __repr__(self) -> str:
        return f"Reward({self.ref.name!r})"


#: **What a `Token`'s count is the default of** (the token design's §7; the controller's ruling F16):
#: the reward setting `reward:tokens:action:<name>`, which a person changes between trials (the
#: plan's call 1), so no number a task gives is fixed in its file.
TOKEN_ACTION_SETTING = "reward:tokens:action:"


@dataclass(frozen=True, slots=True)
class Token(Action):
    """**Gain or lose tokens, on the frame its edge is taken** (the token design's §7): `count`
    tokens, `+n` gaining and `-n` losing, never fluid. `name` names the reward setting its count is
    the default of, `reward:tokens:action:<name>` (`token_setting`; the controller's ruling F16),
    so a person can change it between trials. A task using one declares its tokens
    (`Task.tokens`); what the bank does with the count -- the maximum balance, debt -- is the
    bank's, by the task's declaration. **Compared and hashed by its fields**, as every action but
    `Reward` always was (XC-342's lesson)."""

    count: int
    name: str


@dataclass(frozen=True, slots=True)
class Exchange(Action):
    """**The animal's cash-out** (the token design's §6): an edge carrying it exchanges the
    balance for fluid through the reward structure, by the task's `TokenExchange`, in the trial.
    Declared with the `CashOut()` trigger, and paid only by the Rust trial engine (the plan's call
    5): on the Python loop a task declaring `CashOut()` is refused at load."""


def token_setting(name: str) -> str:
    """The reward setting a `Token` named `name` takes its count from."""
    return f"{TOKEN_ACTION_SETTING}{name}"


def actions_of(trial: Trial) -> list[tuple[str, Action]]:
    """Every action in a trial, with the state it belongs to.

    **Both places.** Actions sit on state entry and on transitions, and anything
    walking them must walk both -- reward can only ever be a transition action,
    because a terminal outcome has no state to enter. The first real task passed a
    checker with this gap while emitting an unallocated code, which is how it was
    found.

    One definition rather than two, because `check.py` and `review.py` both need
    it: a review artifact showing a different set of actions from the one the
    checker inspected would be the worst possible artifact -- a picture the
    reviewer trusts, of a task nobody validated.
    """
    found: list[tuple[str, Action]] = []
    for state in trial.states:
        found.extend((state.name, action) for action in state.enter)
        for edge in state.go:
            found.extend((state.name, action) for action in edge.do)
    return found



# --- Shortcuts -------------------------------------------------------------
#
# Named constructors over `Stimulus`, not classes beside it. A fixation point is a
# small disc at the origin often enough that every task would otherwise spell it
# out, and "fix point" is the most-used phrase in the field -- so it earns a name
# without earning a type. Expect more of these; the rule is that a shortcut adds
# **defaults and a name**, never a concept, and anything it produces is an ordinary
# `Stimulus` the rest of the system cannot distinguish.


def FixPoint(
    name: str = "fix",
    at: "tuple[float, float] | P" = (0.0, 0.0),
    size: "float | P" = 0.3,
    **kwargs,
) -> Stimulus:
    """A small disc at the origin: the fixation point."""
    return Stimulus(name=name, at=at, looks=Disc(size=size), **kwargs)


def array_actions(trial: Trial) -> "list[tuple[str, str, bool, Array]]":
    """**Every array a `Show` or an `Update` gives**, by the action that gives it: the state, the
    stimulus's name, whether an `Update` gives it, and the array, as written or among a setting's
    choices (a setting in its own choices is read once). Since XC-402 an array's object windows
    follow an `Update` that changes it, so the load checks and the review report read every one of
    these, never a `Show`'s alone (`check._array_faults`, `check._declared_window_names`,
    `check._shown_arrays`; `review.render`'s windows table; XC-411)."""
    params = {param.name: param for param in trial.params}
    found: list[tuple[str, str, bool, Array]] = []

    def walk(state: str, name: str, updated: bool, looks: object, inside: frozenset[str]) -> None:
        if isinstance(looks, P):
            param = params.get(looks.name)
            if param is not None and looks.name not in inside:
                for choice in param.choices:
                    walk(state, name, updated, choice, inside | {looks.name})
        elif isinstance(looks, Array) and (state, name, updated, looks) not in found:
            found.append((state, name, updated, looks))

    for state, action in actions_of(trial):
        if isinstance(action, Show):
            walk(state, action.stimulus.name, False, action.stimulus.looks, frozenset())
        elif isinstance(action, Update) and "looks" in action.changes():
            walk(state, action.stimulus, True, action.looks, frozenset())
    return found


def place_targets(trial: Trial, values: dict, draw) -> "dict[str, tuple[int, bool]]":
    """**Each place a trial resolves before it runs** (`Array.place`; the drawings' try-out
    revision), at `values`, the trial's own: for each array it shows or updates to (`array_actions`)
    whose place is `ANY_PLACE`, or `CHOSEN_PLACE` at a position past its ring or below 0, **the
    first shown deciding where two read one `target` setting**, that setting's name to `(index,
    fell)`: `index` from `draw(name, n)`, an index in `[0, n)` among the array's own `n` objects,
    and `fell` true where a chosen position fell back to "any". A chosen position inside the ring
    is left out, being its own value; so is a place, a set size or a position not bound in `values`,
    for the trial to meet as it would (`_value`). Between trials, never in a frame:
    `taskd.Session._place` (its draw keyed by the run's seed, the trial's number and the setting, a
    repeat keeping its place) and the simulator's census (`simulate.simulate`) ask it."""
    found: dict[str, tuple[int, bool]] = {}
    seen: set[str] = set()
    for _, _, _, array in array_actions(trial):
        if array.place is None or not isinstance(array.target, P):
            continue
        name = array.target.name
        if name in seen or name not in values:
            continue
        seen.add(name)
        try:
            n = int(_value(array.n, values))
            place = _value(array.place, values)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if n < 1:
            continue
        chosen = values[name]
        inside = (isinstance(chosen, (int, float)) and not isinstance(chosen, bool)
                  and math.isfinite(chosen) and 0 <= int(chosen) < n)
        if place == ANY_PLACE or not inside:
            found[name] = (draw(name, n), place != ANY_PLACE)
    return found


def expand_windows(
    trial: Trial, values: dict
) -> "tuple[list[Window], dict[str, tuple[str, ...]]]":
    """A trial's windows with every array family expanded, plus alias membership.

    One definition, used by the trial loop, the gaze world and the simulator alike
    (`run.run_trial`, `gaze.Tracked`, `simulate.prepare`), for the reason `actions_of`
    gives: a world scoring a different set of windows from the one the loop asks about
    would be scoring a task nobody runs. The load checks do not read it: they reason over
    every value a setting allows, where this builds the windows for one trial's values.

    **An array's object windows here are where its last `Show` puts it**, which is where they
    are until it is first drawn: from then they follow it, wherever a `Show` or an `Update` draws
    it (`placements`; XC-402).
    """
    # Each array with the position its last `Show` gives it, so its objects' windows are there.
    shown = {action.stimulus.name: action.stimulus for _, action in actions_of(trial)
             if isinstance(action, Show) and isinstance(action.stimulus.looks, Array)}
    windows: list[Window] = []
    aliases: dict[str, tuple[str, ...]] = {}
    for declared in trial.windows:
        if isinstance(declared, ObjectWindows):
            stimulus = shown.get(declared.of)
            if stimulus is None:
                continue
            windows.extend(declared.expand(stimulus.looks, values, stimulus.at))
            aliases.update(declared.members(stimulus.looks, values))
        else:
            windows.append(declared)
    return windows, aliases


class Placement(NamedTuple):
    """One way a trial can draw an array that has object windows -- a position and an appearance
    its `Show`s and `Update`s give it -- with the object windows and aliases built there, by
    `ObjectWindows.expand` and `ObjectWindows.members` (`placements`). A record the run builds,
    as `run.Shown` is, and never part of a task: not a dataclass of this vocabulary."""

    #: As declared: the very objects a `Show` or an `Update` wrote, which the loop carries onto
    #: the display (`run._apply`), so a stimulus on the display is matched by identity.
    at: object
    looks: object
    #: Every object window name the family has in any of the trial's placements, to its window
    #: here, or `None` where this placement has no such object: a smaller set size. Every name, so
    #: switching to it overwrites the last placement's windows whole and adds no key.
    windows: "dict[str, Window | None]"
    #: `<of>.target` and `<of>.distractor` to the objects each names here.
    members: "dict[str, tuple[str, ...]]"

    def draws(self, stimulus: Stimulus) -> bool:
        """Whether `stimulus`, as on the display, is drawn this way. **On the trial loop's path**,
        on the frame a stimulus changes: identity first, and equality only for a stimulus made
        some other way."""
        return ((stimulus.at is self.at or stimulus.at == self.at)
                and (stimulus.looks is self.looks or stimulus.looks == self.looks))


def placements(trial: Trial, values: dict) -> "dict[str, tuple[Placement, ...]]":
    """**Every placement each array with object windows can be drawn in, its windows built there**
    (XC-402): each position a `Show` or an `Update` of the array gives it, with each appearance one
    gives it, so an `Update` that moves the array -- its position, in any form; its ring's radius;
    its rotation; its set size; which object is its target -- moves its windows with it.

    **Built between trials**, for the trial's values: which `Update`s will have run is a question
    about paths through the task, so every pairing is built, as `check._as_updated` reasons, and a
    trial's frames only switch from one to another (`Placement.draws`; `gaze.Tracked.display`,
    `run.run_trial`). Each object's window is built by `ObjectWindows.expand`, the route that
    places it where `screen` draws it (`Array.positions` about `position_of`): one geometry, never
    a second copy. An appearance that is not an array, or a setting whose value is not one, draws
    no objects, so it has no placement: the windows stay where the objects were last drawn, as
    they do while the array is hidden. A family whose array no `Show` gives has none."""
    shows: dict[str, list[Stimulus]] = {}
    updates: dict[str, list[Update]] = {}
    for _, action in actions_of(trial):
        if isinstance(action, Show):
            shows.setdefault(action.stimulus.name, []).append(action.stimulus)
        elif isinstance(action, Update):
            updates.setdefault(action.stimulus, []).append(action)

    def unique(found: list) -> list:
        kept: list = []
        for value in found:  # by equality: values need not be hashable
            if not any(value is seen or value == seen for seen in kept):
                kept.append(value)
        return kept

    found: dict[str, tuple[Placement, ...]] = {}
    for declared in trial.windows:
        if not isinstance(declared, ObjectWindows) or declared.of not in shows:
            continue
        shown, changed = shows[declared.of], updates.get(declared.of, [])
        built = []
        for at in unique([s.at for s in shown] + [u.at for u in changed if "at" in u.changes()]):
            for looks in unique([s.looks for s in shown]
                                + [u.looks for u in changed if "looks" in u.changes()]):
                array = _value(looks, values)
                if not isinstance(array, Array):
                    continue
                windows = {w.name: w for w in declared.expand(array, values, at)}
                built.append((at, looks, windows, declared.members(array, values)))
        names = {name: None for _, _, windows, _ in built for name in windows}
        found[declared.of] = tuple(
            Placement(at, looks, {**names, **windows}, members)
            for at, looks, windows, members in built
        )
    return found


# --- The task object (engine spec §3.5; engine build C1) --------------------------------
#
# A task file defines one `Task`: its trial structures by name, the default one -- which the plain
# run plays, and a condition that names no structure -- its plans (engine build C2b), and what
# XC-288 §4 has a task declare about itself: what each of its settings means, which of its objects
# count as choices, and how its reaction time is defined. Its format is defined here, in wl-xcon
# (the PI, 2026-10-11; the engine C1 plan). Procedures (D) and stages (C7) join it as fields with
# defaults.

#: What a setting's meaning may be (XC-288 §4.1; TRN-03): clear-cut with a direction, expected
#: with a direction and a context note, or not a difficulty setting.
CLEAR_CUT = "clear-cut"
EXPECTED = "expected"
NOT_DIFFICULTY = "not a difficulty setting"
MEANING_KINDS = (CLEAR_CUT, EXPECTED, NOT_DIFFICULTY)

#: Which way a clear-cut or expected setting moves the task.
EASIER = "easier"
HARDER = "harder"
DIRECTIONS = (EASIER, HARDER)

#: What a setting is (the PI, 2026-10-11): a **criterion**, what counts as success -- a window, a
#: hold, the time allowed to acquire fixation, a response deadline -- or a **stimulus**, what the
#: animal sees -- brightness, size, position, appearance -- or **neither**: the bounded settings, a
#: consequence and a session limit.
CRITERION = "criterion"
STIMULUS = "stimulus"
NEITHER = "neither"
ROLES = (CRITERION, STIMULUS, NEITHER)


@dataclass(frozen=True, slots=True)
class Background:
    """`Meaning.relative_to`'s "the trial's background": a direction read on moving a luminance
    away from that of the background the trial is shown on (`Trial.background`; black when that
    is `None`)."""


BACKGROUND = Background()


def _text(value: object, what: str) -> None:
    """`value` is text, or a `ValueError` naming `what`."""
    if not isinstance(value, str):
        raise ValueError(f"{what} is text, not {type(value).__name__}")


def _reference(value: object) -> bool:
    """Whether a direction can read from `value` (`Meaning.relative_to`): `None`, a finite number
    that is not a `bool`, a setting's name, or `BACKGROUND`."""
    if value is None or isinstance(value, Background):
        return True
    if isinstance(value, str):
        return bool(value)
    return (
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    )


@dataclass(frozen=True, slots=True)
class Meaning:
    """What changing one setting does to the task (XC-288 §4.1; TRN-03), so a change to it can be
    recorded as easier or harder, or as neither, and an expected direction is never recorded as a
    fact; and **whether the setting is a criterion or a stimulus** (`role`; the PI, 2026-10-11),
    so a lenient criterion is never read as an easier stimulus.

    **`raising` reads relative to `relative_to`** (the engine C1 plan's call 4): with `None`, what
    raising the value does; with a number, what moving the value away from it does (0 for a
    position, whose side is not its difficulty); with another setting's name, what moving the
    value away from that setting's current value does; with `BACKGROUND`, what moving a luminance
    away from the trial's background does. For a setting whose values are choices
    (`Param.choices`), which have no order, it is what changing it does. `overrides` is set only
    where a task overrides the shared meaning of a common setting (`declarations.COMMON`), and
    says why (the PI, 2026-10-11)."""

    kind: str
    role: str
    raising: "str | None" = None
    note: str = ""
    relative_to: "float | str | Background | None" = None
    overrides: str = ""

    def __post_init__(self) -> None:
        if self.kind not in MEANING_KINDS:
            raise ValueError(
                f"a setting's meaning is {', '.join(repr(k) for k in MEANING_KINDS)}, "
                f"not {self.kind!r}"
            )
        if self.role not in ROLES:
            raise ValueError(
                f"a setting's role is {', '.join(repr(r) for r in ROLES)}, not {self.role!r}: "
                f"what counts as success, what the animal sees, or neither (the PI, 2026-10-11)"
            )
        _text(self.note, "a meaning's note")
        _text(self.overrides, "why a meaning overrides the shared one")
        if not _reference(self.relative_to):
            raise ValueError(
                f"a meaning's relative_to is None (raising the value), a number, another "
                f"setting's name or BACKGROUND, not {self.relative_to!r}"
            )
        if self.kind == NOT_DIFFICULTY:
            if self.raising is not None or self.relative_to is not None:
                raise ValueError(
                    "a setting that is not a difficulty setting moves the task neither way, "
                    "so it takes no direction"
                )
            return
        if self.raising not in DIRECTIONS:
            raise ValueError(
                f"a setting that is {self.kind} says which way raising it moves the task, "
                f"{EASIER!r} or {HARDER!r}, not {self.raising!r}"
            )
        if self.kind == EXPECTED and not self.note.strip():
            raise ValueError(
                "an expected direction comes with a note on why it might not hold for an "
                "animal (XC-288 §4.1)"
            )


@dataclass(frozen=True, slots=True)
class ReactionTime:
    """How a task's reaction time is defined (XC-288 §4.3), so one column means one thing per task:
    from the instant a trial entered `state` to the instant it left that state for one of `to` (a
    state's name or an `Outcome`). A trial that left it any other way -- a timeout, a break -- has
    none. `note` says in words what it measures (the engine C1 plan's call 8)."""

    state: str
    to: tuple
    note: str

    def __post_init__(self) -> None:
        _text(self.state, "a reaction time's state")
        _text(self.note, "a reaction time's note")
        if not self.state or not self.note.strip():
            raise ValueError("a reaction time names its state and says what it measures")
        if not isinstance(self.to, tuple) or not self.to:
            raise ValueError(
                "a reaction time ends where its state is left for: a tuple of states or "
                "outcomes, at least one"
            )
        for end in self.to:
            if not isinstance(end, (str, Outcome)):
                raise ValueError(
                    f"a reaction time ends on leaving for a state or an outcome, not {end!r}"
                )


#: What choosing an object is (XC-288 §4.3, as amended 2026-10-11: "object", not "item"), as the
#: guards that make it: a saccade landing, gaze entering or held, a touch, a lever.
CHOSEN_BY: "dict[str, tuple[type, ...]]" = {
    "saccade": (SaccadeTo,),
    "gaze": (Entered, Hold),
    "touch": (Touched,),
    "lever": (Pressed, Released),
}


@dataclass(frozen=True, slots=True)
class Choice:
    """What a task offers to choose between (XC-288 §4.3): the windows -- or an array's object
    families, `"search.target"` -- whose objects count as choices, and what choosing one is, one
    of `CHOSEN_BY`, so each trial can record the object chosen (engine build C7)."""

    objects: tuple
    by: str

    def __post_init__(self) -> None:
        if not isinstance(self.objects, tuple) or not self.objects:
            raise ValueError("a choice names its objects: a tuple of windows, at least one")
        for chosen in self.objects:
            if not isinstance(chosen, str) or not chosen:
                raise ValueError(f"a choice's object is a window's name, not {chosen!r}")
        if self.by not in CHOSEN_BY:
            raise ValueError(f"a choice is made by {', '.join(CHOSEN_BY)}, not {self.by!r}")


@dataclass(frozen=True, slots=True)
class NoChoice:
    """`Task.choice`'s "this task offers nothing to choose between" (XC-288 §4.3), which leaving
    `choice` unset cannot mean: unset is refused at load (`check.check_task`'s
    `undeclared-choice`), so a task offering none says so, as a window with nothing in it says
    `REMEMBERED`, and a forgotten choice cannot pass for no choice."""


NO_CHOICE = NoChoice()


# --- Counting and repeats (engine spec §16; engine build C2a) ---------------------------------
#
# What each trial does to its condition's count, declared by each trial structure (§16.1: "One
# table classifies every outcome, per trial structure"), so the scheduler never decides an
# experimental design: "run until ten correct" and "show the array a hundred times" are both
# ordinary (TSK-26).

#: What a trial does to its condition's count (engine spec §16.1-16.2): **counted**, an answer,
#: paying the condition's debt; **spent**, used up -- it pays the debt as a presentation and is
#: marked an abort; **owed**, shown again later, paying nothing; **unpaid**, paying nothing and
#: not shown again -- the block's order draws the condition as it would have -- which is what
#: "run until ten correct" does with a wrong answer (the PI, 2026-08-31: "wrong choice not"
#: re-queued; §16.2: "Not repeated: wrong targets").
COUNTED = "counted"
SPENT = "spent"
OWED = "owed"
UNPAID = "unpaid"
COUNTING_CLASSES = (COUNTED, SPENT, OWED, UNPAID)

#: The right answers: a correct trial, and a correct rejection, which `codes.py` marks correct
#: too ("A correct rejection *is* a correct trial"). What ends a drum, and what a criterion and a
#: condition's correct count count as right (`scheduler.Scheduler.record`).
RIGHT = frozenset({Outcome.CORRECT, Outcome.CORRECT_REJECT})

#: The answers, counted in every structure (§16.1; TSK-27): the responses to the target and to a
#: distractor, early and late ones too, and a correct rejection and a false alarm, which a task
#: produces only where withholding is an answer.
ANSWERS = frozenset(
    {
        Outcome.CORRECT,
        Outcome.EARLY_RESPONSE,
        Outcome.LATE_RESPONSE,
        Outcome.WRONG_TARGET,
        Outcome.EARLY_ERROR,
        Outcome.LATE_ERROR,
        Outcome.CORRECT_REJECT,
        Outcome.FALSE_ALARM,
    }
)

#: Ending before the decision, the animal not engaging or the rig failing: owed by default (§16.2;
#: TSK-29), so the condition still gets its datum. **And a kiosk's two** (the kiosk plan's Call 4):
#: a trial ended because another animal came to the screen, or its animal walked away, leaves its
#: condition owed in that animal's lane, as a fault does.
REPEATED = frozenset(
    {Outcome.FIXATION_BREAK, Outcome.NO_FIXATION, Outcome.TRACKER_LOST, Outcome.FAULT,
     Outcome.ANIMAL_CHANGED, Outcome.LEFT}
)

#: The breaks after the stimulus appears (§16.2's "other breaks"): leaving the target, a catch
#: trial's or a motion's break, a long blink, and looking elsewhere (`ABORT`, which is no break but
#: ends a trial after the stimulus as one does). **No default** (the PI, 2026-10-11): each
#: structure says whether they are spent or owed (`Counting.after_stimulus`). One that ends a trial
#: before its stimulus appeared is owed, as a fixation break is, unless the table gives the outcome
#: a class of its own (`Counting.of`).
AFTER_STIMULUS = frozenset(
    {
        Outcome.TARGET_BREAK,
        Outcome.CATCH_BREAK,
        Outcome.MOTION_BREAK,
        Outcome.BLINK_BREAK,
        Outcome.ABORT,
    }
)

#: What a trial that reached the longest trial counts as (engine spec §6.8; `run.LONGEST_TRIAL_S`):
#: **a missed acquisition** (the PI, 2026-10-11: "it isn't a fixation break, it is a missed
#: acquisition"), `NO_FIXATION`'s class -- owed unless the structure says otherwise, so it is
#: repeated like a fault. Its record still says `hang` (§6.8), which `resume`, `health` and the
#: page read.
HANG_COUNTS_AS = Outcome.NO_FIXATION

#: **A block's "no limit"** (XC-380; engine build C2b): a block's own counting table whose `cap` is
#: this removes its task's repeat limit in that block, where `None` leaves the task's in force (the
#: PI, 2026-10-18: "No: the task's limit applies unless the block sets its own"). Text, so a task's
#: content hash writes it as it writes any declaration.
NO_LIMIT = "no limit"


@dataclass(frozen=True, slots=True)
class Counting:
    """One trial structure's counting table (engine spec §16.1-16.2): what each outcome does to its
    condition's count, as five declarations.

    - `after_stimulus`: whether a break after the stimulus appears (`AFTER_STIMULUS`, and no
      response where withholding is not an answer) is `SPENT` -- used up, counted as presented
      and marked an abort -- or `OWED`, shown again. **Required, with no default** (the PI,
      2026-10-11: "no default; each task declares"); `check.check_task` refuses a task's structure
      without a table.
    - `appears`: the state the stimulus appears in -- the target's or the array's, a cued task's
      cue (the PI, 2026-10-13: "Task names it, required") -- so a break before the trial reached
      it ended the trial before anything was presented. `check.check_task` refuses a task's
      structure whose table names none, or a state it does not have; a table a block counts by
      (`scheduler.Block.counting`) names none, the structure's own saying where its stimulus
      appears.
    - `withholding`: whether not answering is an answer here (detection, catch trials, go/no-go), so
      no response is a miss, counted (§16.1; the PI, 2026-10-11, for both detection tasks).
    - `outcomes`: an outcome's class where it differs from those rules, by its wire string
      (`Outcome.value`): a training block counting a fixation break as an error, or "run until ten
      correct" leaving every answer but a right one unpaid.
    - `cap`: how many failed repeats in a row of one trial of a condition are allowed before its
      remaining debt is forgiven, its shortfall recorded and shown (§16.6, as the PI read it on
      2026-10-12: "The condition is moved past after 3 failed repeats in a row, and the count
      resets once it is done"): any trial not shown again ends the count (the PI, 2026-10-18).
      `None`, no limit, repeated until done (the PI, 2026-10-11), with the console's *clear* --
      a training aid a trainer switches on (the PI, 2026-10-18) -- to move past one by hand. In a
      block's own table `None` is "not set", so the structure's limit holds there (the PI,
      2026-10-18: "the task's limit applies unless the block sets its own"), and **`NO_LIMIT`
      removes it** (XC-380); in a structure's table the two say the same.

    Every answer (`ANSWERS`) is counted and every outcome of `REPEATED` owed, unless `outcomes` says
    otherwise; `of` reads the table."""

    after_stimulus: str
    appears: "str | None" = None
    withholding: bool = False
    outcomes: "dict[str, str]" = field(default_factory=dict)
    cap: "int | str | None" = None

    def __post_init__(self) -> None:
        if self.after_stimulus not in (SPENT, OWED):
            raise ValueError(
                f"a break after the stimulus is {SPENT} (used up) or {OWED} (shown again), not "
                f"{self.after_stimulus!r}"
            )
        if self.appears is not None and (not isinstance(self.appears, str) or not self.appears):
            raise ValueError(
                f"a counting table's appears names the state its stimulus appears in, not "
                f"{self.appears!r}"
            )
        if not isinstance(self.withholding, bool):
            raise ValueError("a counting table's withholding is True or False")
        if not isinstance(self.outcomes, dict):
            raise ValueError("a counting table's outcomes are a dict of outcome names to classes")
        names = {outcome.value for outcome in Outcome}
        for name, kind in self.outcomes.items():
            if name not in names:
                raise ValueError(
                    f"{name!r} is not an outcome; the outcomes are {', '.join(sorted(names))}"
                )
            if kind not in COUNTING_CLASSES:
                raise ValueError(
                    f"an outcome is {', '.join(COUNTING_CLASSES)}, and {name!r} is given {kind!r}"
                )
        if self.cap is not None and self.cap != NO_LIMIT and (
            isinstance(self.cap, bool) or not isinstance(self.cap, int) or self.cap < 0
        ):
            raise ValueError(
                f"a repeat cap is a whole number of repeats, 0 or more, None for no limit, or "
                f"NO_LIMIT where a block removes its task's; not {self.cap!r}"
            )

    def of(self, outcome: "Outcome | None", shown: bool = True) -> str:
        """What `outcome` does to its condition's count. `None`, a trial that reached the longest
        trial, counts as `HANG_COUNTS_AS`. `shown` is whether the trial's stimulus had appeared
        (`taskd`: the trial entered the state the structure's table names, `appears`): a break
        before it ended the trial before anything was presented, so it is owed, as a fixation
        break is, whatever `after_stimulus` says -- though a class `outcomes` gives the outcome
        still decides it."""
        if outcome is None:
            outcome = HANG_COUNTS_AS
        declared = self.outcomes.get(outcome.value)
        if declared is not None:
            return declared
        if outcome in ANSWERS or (outcome is Outcome.NO_RESPONSE and self.withholding):
            return COUNTED
        if outcome in REPEATED or not shown:
            return OWED
        return self.after_stimulus


# --- Drawn values (engine spec §14.1, §14.6; engine build C3, its spec §2-§3) ------------------
#
# **A task may draw a setting at random each trial** (TSK-21, the PI, 2026-10-07: "values drawn
# per trial from declared distributions for nuisance variables ... recorded per trial but not
# conditions"), from the distributions he chose (TSK-24): a uniform range, a weighted set, a
# normal cut to a range, a prepared list and the non-aging wait. **Where** (the PI, 2026-10-30,
# Q1a, "Task default, block may replace"): one default for the task (`Task.draws`), the plain run
# included, which a block type may replace, narrower or wider (`Block.draws`); and a condition
# may draw its own setting from its own range (Q1b). Each draw is taken between trials, never in
# a frame, from a generator keyed by the run's seed, the trial and the setting
# [@salmon2011parallel], apart from the scheduler's (`variation.draw`). **A distribution is not
# refused as it is built**: what it declares is checked at load (`check.check_task`, `bad-draw`),
# so a draw that cannot be drawn is a finding with a sentence, never a task file that will not
# import.

#: **What a repeat of a trial takes of each drawn setting** (the PI, 2026-10-30, Q3, "Per drawn
#: setting, required": "each drawn setting declares same or fresh on a repeat; a task that draws
#: and does not say is refused at load"): `SAME`, the value the trial it repeats drew; `FRESH`, a
#: new draw. **A drummed repeat follows it too** ("Follow same/fresh": the target stays where it
#: was and the wait is new, so the drum teaches the problem, not the timing).
SAME = "same"
FRESH = "fresh"
REPEATS = (SAME, FRESH)

#: **A block whose conditions give a setting the task draws says so**, with this in its own draws
#: (`Block.draws`) in place of a distribution. "Never both" is judged block by block (the PI,
#: 2026-10-30, Q1b): a setting is drawn by the block, by its own draw or the task's it does not
#: replace, or given by its conditions, each a value or its own range, not both; a block whose
#: conditions overrule the task's draw without saying so is refused at load (`check.check_task`).
BY_CONDITIONS = "by conditions"


@dataclass(frozen=True, slots=True)
class Distribution:
    """What a drawn setting's value is drawn from (TSK-24): `Uniform`, `Weighted`,
    `TruncatedNormal`, `Listed` or `NonAging`, each closing with **`repeat`**, `SAME` or `FRESH`,
    what a repeat of its trial takes (`None` until the author says, refused at load). Its numbers
    are in its setting's unit. **A direction is drawn in the task's own terms**, lowest at most
    highest and spanning at most 360 degrees (`Uniform(-45, 45)`, say), and each value drawn for
    it is written from 0 to 360 (the PI, 2026-10-30, "0 to 360 in both repos")."""


@dataclass(frozen=True, slots=True)
class Uniform(Distribution):
    """Any number from `low` to `high`, each as likely. **It draws real numbers, so a setting
    read as a whole number is drawn from a set** (`Weighted` or `Listed`): an `Array` reads its
    `n` and its `target` through `int()`, so a uniform there would record 4.7 while 4 objects
    showed. `check.check_task` refuses a `Uniform`, a `TruncatedNormal` or a `NonAging` on such a
    setting (`bad-draw`)."""

    low: float
    high: float
    repeat: "str | None" = None


@dataclass(frozen=True, slots=True)
class Weighted(Distribution):
    """One of `values`, each drawn in proportion to its weight in `weights`, one weight a value:
    numbers, a setting's choices, or positions. A position is drawn whole from such a set, or
    continuously through an eccentricity setting and a direction setting, each drawn as a number
    (engine build C3's spec §2: "a position may be drawn by eccentricity and direction")."""

    values: tuple
    weights: tuple
    repeat: "str | None" = None


@dataclass(frozen=True, slots=True)
class TruncatedNormal(Distribution):
    """A normal of `mean` and `sd`, **cut to its setting's declared range unless it declares its
    own** (`low`, `high`; TSK-24): a value is drawn inside the cut, never clamped to its edge. A
    cut holding almost none of the normal cannot be drawn and is refused at load
    (`check.check_task`)."""

    mean: float
    sd: float
    low: "float | None" = None
    high: "float | None" = None
    repeat: "str | None" = None


@dataclass(frozen=True, slots=True)
class Listed(Distribution):
    """A prepared list (TSK-24): its `values` **played in shuffled passes**, each once before any
    is played again, in a new order each pass; with `in_order`, as listed, over and over
    (engineering, engine build C3)."""

    values: tuple
    in_order: bool = False
    repeat: "str | None" = None


@dataclass(frozen=True, slots=True)
class NonAging(Distribution):
    """**The non-aging wait** (TSK-15, TSK-24): `minimum` plus a wait whose chance of ending is the
    same at every moment, the PI's tasks' foreperiod, 750 to 1250 ms "to reduce expectancy"
    [@westerberg2020priming], which keeps the target's chance constant [@han2022revisiting].
    `mean` is that constant-hazard wait's own mean, its time constant past `minimum`, before the
    tail is drawn again. **A wait drawn past `maximum` is drawn again** (the PI, 2026-10-30, Q2,
    "Draw again": "every wait falls between the shortest and the longest"), so its realized mean
    is below `mean`, and the target's chance rises near the longest, as the review report
    shows."""

    minimum: float
    mean: float
    maximum: float
    repeat: "str | None" = None

    @classmethod
    def between(cls, shortest: float, longest: float, *,
                repeat: "str | None" = None) -> "NonAging":
        """**A non-aging wait from its shortest and longest alone, its decay derived** (TSK-15's
        revision; the PI, 2026-11-16, "Derived from min and max"): its mean `shortest + (longest
        - shortest) / NONAGING_DECAY`, so its time constant is a third of its range. What a
        person's draw on a timing card is (`taskd.Session._form`), and what a live change of
        either end derives again (`variation.with_numbers`). Whether it can be drawn is
        `check.undrawable`'s to judge, as for any wait."""
        return cls(shortest, shortest + (longest - shortest) / NONAGING_DECAY, longest, repeat)


#: **The non-aging wait's decay, from its range** (TSK-15's revision; the PI, 2026-11-16: "Derived
#: from min and max", and "Keep drawing again"): its time constant is (longest - shortest) / 3.
#: **An engineering default, recorded as one**: the literature gives no criterion for choosing it
#: from a range (`.superpowers/side-2026-11-17/nonaging-decay-report.md`, §0 and §3). Its grounds:
#: the longest wait then sits at the uncut wait's 95th percentile, one draw in twenty drawn again;
#: the hazard has one profile at every range; and a range thrice the scale is inside published
#: practice, the ratio of the one study stating both, 0.33 s over 0.4-1.4 s
#: [@grabenhorst2019anticipation].
NONAGING_DECAY = 3

#: **The shapes a person may draw a timing setting from on its card** (the console settings
#: design's §3; the PI, 2026-11-16): a non-aging wait by its shortest and longest, a uniform by its
#: ends, a normal cut to a range by its mean, spread and cut, a list played in shuffled passes, and
#: a list with a weight each. Each is drawn as the task's own distributions are (`variation.draw`).
SHAPES = ("non_aging", "uniform", "normal", "list", "weights")


@dataclass(frozen=True, slots=True)
class Scaled:
    """**A size scaled by eccentricity**: `factor` times each object's own eccentricity, its true
    angle from straight ahead (the console settings design's §5; the PI, 2026-11-16, "Size =
    factor x eccentricity", 0.3 dva per dva as in his arrays [@westerberg2020priming]; STE-31). A
    person's form for a size setting (`taskd.Session._form`, `size_settings`), as a draw is a
    timing setting's: a trial's values carry it for its setting, and each object is drawn at
    `size_at` its own place (`screen`, `ObjectWindows.radius_at`, `record`), never at a mean."""

    factor: float


#: **The appearances drawn at one size**, a `size` field that is their full width (STE-05): what a
#: size setting is (`size_settings`), what a `Scaled` size is bound on, and what an object window
#: by `scale` reads its object's radius from.
SIZED_LOOKS = (Disc, Square, Cross, Polygon)

#: **The named appearances drawn as one flat light**, their `color` or `contrast` (`screen.as_look`
#: expands each to a `look.Flat` fill): the sized looks, a `Bar` and a ring (`Annulus`). What the
#: record reads a look's light from (`record._light`), which read `SIZED_LOOKS` until XC-565 and so
#: wrote a ring's and a bar's light null though `screen` draws it; `test_record` holds this tuple to
#: `as_look`.
FLAT_LOOKS = (*SIZED_LOOKS, Bar, Annulus)


def size_at(value: object, at: "tuple[float, float]") -> float:
    """**A size, in degrees, at the place `at` it is drawn** (the console settings design's §5): a
    number as itself; a `Scaled` its factor times `at`'s true eccentricity from straight ahead,
    `geometry.polar_of_deg` -- `atan(√(tan²x + tan²y))`, never `√(x² + y²)` (the PI, 2026-10-19,
    no average ppd) -- measured from (0°, 0°), where every lab task fixates (the console settings
    plan's call), so 0.3 at (8°, 0°) is 2.4° and at the center 0, which is not drawn
    (`check`'s `scaled-small`)."""
    if isinstance(value, Scaled):
        return value.factor * polar_of_deg(float(at[0]), float(at[1]))[0]
    return float(value)


def _looks_of(trial: "Trial") -> "list[tuple[str, object]]":
    """Every appearance a `Show` or an `Update` gives each stimulus, by the stimulus's name, as
    written: a setting, an array, or a look."""
    found: list[tuple[str, object]] = []
    for _, action in actions_of(trial):
        if isinstance(action, Show):
            found.append((action.stimulus.name, action.stimulus.looks))
        elif isinstance(action, Update) and "looks" in action.changes():
            found.append((action.stimulus, action.looks))
    return found


def _sizes_in(looks: object, params: dict, inside: frozenset = frozenset()) -> "set[str]":
    """The size settings `looks` draws by (`size_settings`): a sized look's `size` setting, each of
    an array's two looks', and each choice's of a look setting, each setting read once."""
    if isinstance(looks, P):
        param = params.get(looks.name)
        if param is None or looks.name in inside:
            return set()
        return {name for choice in param.choices
                for name in _sizes_in(choice, params, inside | {looks.name})}
    if isinstance(looks, Array):
        return _sizes_in(looks.looks, params, inside) | _sizes_in(looks.among, params, inside)
    if isinstance(looks, SIZED_LOOKS) and isinstance(looks.size, P):
        return {looks.size.name}
    return set()


def size_settings(task: "Task") -> "frozenset[str]":
    """**The settings a look's `size` names** (the console settings design's §5): each `Disc`'s,
    `Square`'s, `Cross`'s and `Polygon`'s `size` that is a setting, in any appearance a `Show` or
    an `Update` of any structure gives -- an array's looks and a look setting's choices among
    them. What a person may scale by eccentricity on its card (`taskd.Session._form`'s
    `scaled`), and nothing else."""
    found: set[str] = set()
    for structure in task.structures.values():
        params = {param.name: param for param in structure.params}
        for _, looks in _looks_of(structure):
            found |= _sizes_in(looks, params)
    return frozenset(found)


def _turns_in(looks: object, params: dict, inside: frozenset = frozenset()) -> "set[str]":
    """The ring-turn settings `looks` draws by (`turn_settings`): an array's `phase` setting, and
    each choice's of a look setting, each setting read once."""
    if isinstance(looks, P):
        param = params.get(looks.name)
        if param is None or looks.name in inside:
            return set()
        return {name for choice in param.choices
                for name in _turns_in(choice, params, inside | {looks.name})}
    if isinstance(looks, Array) and isinstance(looks.phase, P):
        return {looks.phase.name}
    return set()


def turn_settings(task: "Task") -> "frozenset[str]":
    """**The settings an array's turn names** (`Array.phase`, where object 0 sits; the drawings'
    try-out revision, Goal 2: "Array layouts", a list of ring turns, one taken each trial), in any
    appearance a `Show` or an `Update` of any structure gives, a look setting's choices among them.
    Each offers its card's drawn side whatever the task gives it, a fixed turn or a draw
    (`taskd.Session._drawable`)."""
    found: set[str] = set()
    for structure in task.structures.values():
        params = {param.name: param for param in structure.params}
        for _, looks in _looks_of(structure):
            found |= _turns_in(looks, params)
    return frozenset(found)


def sized_places(trial: "Trial", values: dict, name: str) -> "list[tuple[str, tuple[float, float]]]":
    """**Every place `trial` draws a look whose size is the setting `name`, at `values`**: each
    stimulus a `Show` gives (an `Update` changing a stimulus's look, at the place its `Show`
    gives), as `"stimulus 'fix'"`, and each object of an array as `"array 'search'"`, by the
    look it draws there (`Array.object_looks`), each with its per-axis place in degrees
    (`position_of`, `Array.positions`). A look setting `values` gives is read at its value, one
    it does not at each of its choices; a stimulus a setting places that `values` does not give
    is left out. What a scaled size is judged at (`check.laid_out`'s `scaled-small`) and a card
    says it gives (`taskd.Session.parameters`). Between trials, never in a frame."""
    params = {param.name: param for param in trial.params}
    shown = {action.stimulus.name: action.stimulus for _, action in actions_of(trial)
             if isinstance(action, Show)}

    def options(looks: object, inside: frozenset = frozenset()) -> list:
        if isinstance(looks, P):
            if looks.name in values:
                return [values[looks.name]]
            param = params.get(looks.name)
            if param is None or looks.name in inside:
                return []
            return [one for choice in param.choices
                    for one in options(choice, inside | {looks.name})]
        return [looks]

    def sized(looks: object) -> bool:
        return (isinstance(looks, SIZED_LOOKS) and isinstance(looks.size, P)
                and looks.size.name == name)

    found: list[tuple[str, tuple[float, float]]] = []
    for stimulus_name, written in _looks_of(trial):
        stimulus = shown.get(stimulus_name)
        if stimulus is None:
            continue
        for looks in options(written):
            try:
                center = position_of(stimulus.at, values)
                if isinstance(looks, Array):
                    places = looks.positions(values, center)
                    for index, place in enumerate(places):
                        if any(sized(one) for one in options(looks.object_looks(index, values))):
                            found.append((f"array {stimulus_name!r}", place))
                elif sized(looks):
                    found.append((f"stimulus {stimulus_name!r}", center))
            except (KeyError, TypeError, ValueError, IndexError, ArithmeticError):
                continue
    unique: list[tuple[str, tuple[float, float]]] = []
    for one in found:
        if one not in unique:
            unique.append(one)
    return unique


# --- Plans and blocks (engine spec §13.1, §13.3, §13.5, §13.8; engine build C2b) --------------
#
# **A task's plans live in its task object** (the PI, 2026-10-07: "In the task file": "beside its
# trial(s), one reviewable file; the operator chooses at run start among the plans it declares").
# A plan is its block types, how they follow one another, and a run time limit. A block type is a
# named set of conditions; **a block is one stretch of consecutive trials under one block type
# inside one run** (the PI, 2026-10-01: "it is important that blocks are temporal instances"):
# types recur, and each occurrence is a new block. The vocabulary lives here, the task's, so the
# content hash and its format pins read it as they read every declaration; `scheduler` plays it
# and imports it from here.


@dataclass(frozen=True, slots=True)
class Order:
    """How the next condition is chosen. **Declared per block** (PI, 2026-08-31)."""


@dataclass(frozen=True, slots=True)
class Shuffled(Order):
    """Every still-owed condition once per pass, in random order.

    Balance as the block progresses, and a bound on how long an animal waits for any
    condition. Partly predictable near the end of a pass, when few remain.
    """


@dataclass(frozen=True, slots=True)
class WithReplacement(Order):
    """Each trial drawn independently, optionally weighted.

    No sequential predictability, and it supports conditions wanted rarely -- catch
    trials, probes. Balance only in expectation, so the counters matter more.
    """

    weights: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Constrained(Order):
    """Drawn with replacement, refusing runs longer than `max_run`.

    What most search and attention designs actually use, because an animal exploits
    runs: three of the same target position in a row and it stops searching and
    starts predicting.
    """

    max_run: int = 2
    weights: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SequenceBalanced(Order):
    """**Sequence-balanced** (TSK-23, the PI, 2026-10-07: "each condition follows each other
    equally often, e.g. de Bruijn"): the block plays a de Bruijn cycle of its conditions
    [@aguirre2011de], a random Euler circuit through them drawn from the run's seed
    [@brooks2012counterbalancing], `cycles` times over. **`depth`** is how far back the balance
    reaches (the PI, 2026-10-30, Q5a, "Block picks; pairs default"): at 2, each condition follows
    each, itself included, once a cycle; at 3, each triple. Each cycle is the linear de Bruijn
    sequence, `n**depth + depth - 1` trials of `n` conditions (4 give 17 at 2, 66 at 3), its first
    `depth - 1` a lead-in that only precedes what follows (the PI, 2026-10-31, "Add one closing
    trial"). Each condition's target is then `cycles * n**(depth - 1)`. The block ends once
    its plan is played out or its `trials` are run, owing nothing then. **A broken trial is not
    repeated** (TSK-31): the sequence goes on, the lost place recorded as a shortfall,
    `"designed"`, unless **`again_at_once`** brings it straight back (Q5b, "'Again at once' as an
    option"), under the repeat limit. Named apart from `Balanced`, a plan's order of blocks."""

    depth: int = 2
    cycles: int = 1
    again_at_once: bool = False


@dataclass(frozen=True, slots=True)
class Priming(Order):
    """**Priming** (the PI, 2026-10-30, Q6, "Both of the last two"), on `feature`, a setting every
    condition of the block sets to a value (the target's color, say), in exactly one of two ways:
    `chance`, from 0 to 1, "a set chance that the next trial repeats the last one's feature,
    interleaved"; or `runs`, "runs of one feature whose lengths are drawn, then a switch": `(low,
    high)`, whole numbers drawn evenly, or any of the five distributions, each length its draw
    rounded down -- `NonAging`, say, whose switch is as likely after every trial of a run (the C3
    plan's science review, I-8). A switch picks another value at random; within a value its
    conditions play in
    shuffled passes; the last trial is the last whose stimulus appeared, and a run counts only
    those. The block ends on its `trials` or its time limit. A broken trial is not repeated and
    is no shortfall, unless `again_at_once` brings it straight back. Block swaps, his 2020 design
    [@westerberg2020priming; @bichot2002priming], stay a plan's block types (engine build C2b)."""

    feature: str
    chance: "float | None" = None
    runs: "tuple[int, int] | Distribution | None" = None
    again_at_once: bool = False


@dataclass(frozen=True, slots=True)
class Condition:
    """One condition of a block (engine spec §14.1): its `name`, the `values` it sets, the trials
    it is owed (`target`; a minimum where its block has another end rule), and **the trial
    structure it plays** (`structure`, one of the task's by name; `None`, the task's default) --
    the PI, 2026-10-07: "a task declares several trial structures; each condition names its own;
    interleaving them in a block is ordinary". Its trials count by that structure's table
    (`Trial.counting`) unless its block counts by one of its own. **A value it sets may be a
    `Distribution`, its own range** (the PI, 2026-10-30, Q1b: "a condition may draw its own
    setting from its own range; the trial counts toward the condition and records the value it
    got"), held at load to the rules a task's draw is. **A value it sets gives way to a live
    edit** of the same setting for the rest of the run (engine spec §14.7), and the trial still
    counts toward it."""

    name: str
    values: dict
    target: int
    structure: "str | None" = None


@dataclass(frozen=True, slots=True)
class Factorial:
    """**A block's conditions made from factors** (TSK-22, the PI, 2026-10-07: "factors and
    levels declared; the framework makes the combinations minus declared exclusions, each named
    from its levels; hand-listed conditions remain possible"). `factors` names settings the task
    declares, each with its levels in order, each level a value its setting can hold or its own
    range, a `Distribution` (Q1b). Every combination but those an exclusion matches becomes a
    condition at load, after the block's hand-listed ones: `exclude` holds `{factor: level}`
    dicts, each excluding every combination with all the levels it names. Each is named from its
    levels in the factors' order (`"target_contrast=0.1, side=left"`), plays `structure` (`None`,
    the task's default) and **is owed the same number of trials**, `target`, unless `targets`
    gives its own by that name (the PI, 2026-10-30, Q4, "Yes, each cell equal": "a hand-written
    number per combination allowed"). The review report lists them all, and each run's start row
    records them."""

    factors: "dict[str, tuple]"
    exclude: tuple = ()
    target: int = 1
    targets: "dict[str, int]" = field(default_factory=dict)
    structure: "str | None" = None


# --- A staircase on a block's setting (engine spec §15; the pop-out search build, 2026-11-07) ---

#: **What steps a staircase easier** (TSK-33, the PI, 2026-10-07: "correct is success; wrong target
#: and no response are failures; trials ending before the decision are ignored"): every answer that
#: is not right (`ANSWERS - RIGHT`: a wrong target, an early or a late response or error, a false
#: alarm), no response, the two endings after the stimulus that the pop-out search scores as
#: errors though the engine counts neither as an answer (its design, §3.1: "anything other than
#: looking at the target with the next saccade from fix to the target is an error") -- a look that
#: lands on neither the target nor a distractor, empty space (`ABORT`), and leaving the target
#: before its hold (`TARGET_BREAK`) -- **and a break on a catch trial** (`CATCH_BREAK`; the PI,
#: 2026-12-07: a failure on the rig as it is offline, where wl-xgameover already counts it wrong;
#: XC-952), as in every count of right and wrong (`scheduler.Scheduler._scored`).
#: `adaptive_detection`'s own staircase differs (TSK-34: a target
#: break moves it not at all); it is no `Staircase`.
STAIRCASE_FAILURES = frozenset(
    (ANSWERS - RIGHT)
    | {Outcome.NO_RESPONSE, Outcome.TARGET_BREAK, Outcome.CATCH_BREAK, Outcome.ABORT}
)


def staircase_verdict(outcome: "Outcome | None", shown: bool) -> "bool | None":
    """**How one trial moves a staircase** (TSK-33): `True`, a success, a right answer
    (`RIGHT`); `False`, a failure (`STAIRCASE_FAILURES`); `None`, neither, and it moves nothing --
    a fixation break (in the pop-out search, an early saccade), no fixation, a break other than the
    target's and a catch trial's, a lost tracker, a fault, a hang (`None`), and **any trial whose stimulus never
    appeared** (`shown` false: it entered no state its structure's counting table names,
    `Counting.appears`), which ended before the decision. In the pop-out search the array appears
    with the go, so a trial ending before the go moves nothing. Between trials, never in a
    frame."""
    if outcome is None or not shown:
        return None
    if outcome in RIGHT:
        return True
    if outcome in STAIRCASE_FAILURES:
        return False
    return None


def _count_now(count: object, values: "dict | None", what: str) -> int:
    """**A staircase's count as it reads now** (`Staircase.at`): a whole number as written, or a
    setting's value (`P`) in `values` read as the nearest whole number, **at least 1** -- a live
    value outside its declared range is the trainer's, with its warnings, and a count below 1
    would step on every trial or none. Raises `ValueError` where a setting has no number."""
    if isinstance(count, P):
        value = None if values is None else values.get(count.name)
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)):
            raise ValueError(f"a staircase's {what} is setting {count.name!r}, which has no "
                             f"number here ({value!r})")
        return max(1, math.floor(value + 0.5))
    return count


def at_hardest(levels: tuple, value: object) -> bool:
    """**Whether `value` is at a staircase's hardest step** (`levels` easiest first): equal to its
    last level, to within 1e-9, or beyond it in the harder direction -- above it where the levels
    rise, below where they fall (the controller's ruling of 2026-11-08 on the PI's "Any trial
    played at the hardest step counts, whoever set it there": a value merely nearest the last
    level is not at it). `False` for a value that is no finite number."""
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            or not levels):
        return False
    last = levels[-1]
    if abs(value - last) <= 1e-9:
        return True
    if len(levels) < 2 or levels[-1] == levels[0]:
        return False
    return value > last if levels[-1] > levels[0] else value < last


@dataclass(frozen=True, slots=True)
class Steps:
    """**A staircase's levels by a step** (the PI, 2026-11-07: "i mean, everything should be
    adjustable in the console, no?"; the pop-out search build's fix round): from `start`, the
    easiest, toward `end`, the hardest, `by` apart -- **`end` the last level whether or not a step
    lands on it**, since the stage's bar is judged there -- rising where `end` is above `start`
    and falling where it is below. `by` is a positive number or a setting (`P`), so a trainer
    changes the step live; a change re-derives the levels between trials and puts the staircase
    at the level nearest its value (`taskd._Climb.restep`). Each level is rounded to 10 decimal
    places, so steps of a tenth give 0.1, 0.2 ... 1.0 as written; a whole start, end and step give
    whole levels; and **on a setting an array reads as a whole number** (`whole`) each level is
    the nearest whole number, repeats dropped. **`start`, the easiest level, may be a setting
    too** (`P`; the controller's ruling of 2026-11-08 on the re-review: the stages' floors are the
    trainer's), read as the step is; `end`, the hardest, is a finite number, the stage's own
    definition of its hardest step. Refused as it is built otherwise, and a step or a start that
    is no number as its levels are read."""

    start: object
    end: float
    by: object

    def __post_init__(self) -> None:
        for name in ("start", "end"):
            value = getattr(self, name)
            if name == "start" and isinstance(value, P):
                continue
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value)):
                raise ValueError(f"a staircase's steps have a finite number as their {name}, not "
                                 f"{value!r}")
        by = self.by
        if not isinstance(by, P) and (isinstance(by, bool) or not isinstance(by, (int, float))
                                      or not math.isfinite(by) or by <= 0):
            raise ValueError(f"a staircase's step is a positive number or a setting, not {by!r}")

    def levels(self, by: object, *, whole: bool = False, start: object = None) -> tuple:
        """The levels at step `by`, easiest first (`Steps`), from `start` where given (a setting's
        value), else the steps' own. Raises `ValueError` for a step that is no positive finite
        number, a start that is no finite number, and a step so small it would make more than
        `STEPS_LIMIT` levels."""
        if (isinstance(by, bool) or not isinstance(by, (int, float)) or not math.isfinite(by)
                or by <= 0):
            raise ValueError(f"a staircase's step is a positive number, not {by!r}")
        first = self.start if start is None else start
        if (isinstance(first, bool) or not isinstance(first, (int, float))
                or not math.isfinite(first)):
            raise ValueError(f"a staircase's start is a finite number, not {first!r}")
        span = abs(self.end - first)
        count = math.floor(span / by + 1e-9)
        if count + 1 > STEPS_LIMIT:
            raise ValueError(f"a step of {by!r} from {self.start!r} to {self.end!r} makes "
                             f"{count + 1} levels, more than the {STEPS_LIMIT} a staircase takes")
        sign = 1.0 if self.end >= first else -1.0
        exact = (all(isinstance(v, int) or float(v).is_integer() for v in (first, self.end))
                 and isinstance(self.end, int) and float(by).is_integer())
        levels: list = []
        for k in range(count + 1):
            level = round(first + sign * k * by, 10)
            levels.append(level)
        if not levels or abs(levels[-1] - self.end) > 1e-9:
            levels.append(self.end)
        else:
            levels[-1] = self.end
        if whole or exact:
            levels = [math.floor(level + 0.5) if whole else int(round(level)) for level in levels]
        found: list = []
        for level in levels:
            if level not in found:
                found.append(level)
        return tuple(found)


#: The most levels a staircase's steps make (`Steps.levels`): a step a person sets far below its
#: range would otherwise make a table of any length between two trials.
STEPS_LIMIT = 1000


@dataclass(frozen=True, slots=True)
class Staircase:
    """**A staircase on one setting of a block** (engine spec §15 items 1, 3 and 6; TSK-32, TSK-33;
    the PI, 2026-11-07, "Automatic within a stage"): between trials, never in a frame, it gives
    `setting` one of `levels` on each trial of its block, **`levels` easiest first**. **`down`
    successes in a row step it one level harder and `up` failures in a row one level easier**
    (`staircase_verdict`), a trial that moves nothing neither adding to a run nor breaking it; the
    PI's three down, one up converges where three successes in a row are as likely as not, near
    79.4% right, since a transformed up-down rule converges where its "down" sequence has
    probability 0.5 [@levitt1971transformed]. **It never steps past either end**: a step due
    there leaves it where it is, and its count starts again. The step sizes, its floor and its
    ceiling are its levels, the task author's (the design's §7).

    **Every number in it may be a setting** (the PI, 2026-11-07: "everything should be adjustable
    in the console"; the pop-out search build's fix round): `down` and `up` a whole number or a
    setting (`P`), and `levels` a tuple or `Steps`, levels by a step that may be one. **`at`**
    gives the staircase as the run's live values make it, between trials; a declared one with
    neither is its own. A change to a count takes effect at the next trial's step; a change to a
    step re-derives the levels and puts the staircase at the level nearest its value
    (`taskd._Climb.restep`), recorded as the setting's own change row.

    **`start`**: the index of the level each block of it starts at; `None`, the level nearest the
    run's own value of the setting (the task's start under the run's; `nearest`), or the easiest
    where the run gives it none. **Each block starts its staircase afresh as it opens** -- **but in
    a training progression a stage the run returns to, by a move back or a move up, resumes at the
    level its staircase was at when the run left it**, its count started fresh (the PI,
    2026-11-08, asked in the UI: "Pick up where it left", "Pick up there too"; TSK-57 as amended;
    `taskd.Session._climbing`).

    **A person's value on the setting holds it** (TSK-32: "a live value on its parameter holds it";
    engine build C3's held setting): its trials take the person's value and leave the staircase
    where it was, however they end; **a hand-back resumes it at the level nearest the value held**
    (`nearest`), its count started again, never where it was before the lock. Each trial's line
    marks the value it gave `drawn` `"staircase"` (wl-preproc's answer of 2026-11-07).

    **Refused as it is built**, as a setting's declaration is (`Param`): no levels, levels that are
    not a tuple of finite numbers nor `Steps`, a `down` or an `up` that is no whole number from 1
    nor a setting, and a `start` that is no index of its levels (of a tuple's; one of `Steps` is
    held to the levels a run derives, and read as the last where it is past them). What it steps
    is checked at load with its block (`check.check_task`, `bad-staircase`): a setting the task
    declares, of numbers, never a reward size, each level inside its declared range, and neither
    drawn nor given by the block's conditions; and each setting it reads a number from, declared
    and of numbers, its range giving a count from 1 and a step above 0."""

    setting: str
    levels: "tuple | Steps"
    down: "int | P" = 3
    up: "int | P" = 1
    start: "int | None" = None
    #: **Its hardest step in the trainer's words** (the build's review, M7; the PI's sketch, §3.5:
    #: "the distractors are at full brightness and 41 of the last 50 were correct"): what the
    #: prompt to move up says of it, a short clause; empty, the prompt names the setting and its
    #: last level.
    hardest: str = ""

    def __post_init__(self) -> None:
        def refuse(said: str) -> None:
            raise ValueError(f"setting {self.setting!r}: {said}")

        if isinstance(self.levels, Steps):
            pass
        elif not isinstance(self.levels, tuple):
            refuse(f"a staircase's levels are a tuple, easiest first, not a "
                   f"{type(self.levels).__name__}")
        elif not self.levels:
            refuse("a staircase has at least one level, and this one has none")
        else:
            for level in self.levels:
                if (isinstance(level, bool) or not isinstance(level, (int, float))
                        or not math.isfinite(level)):
                    refuse(f"a staircase's levels are finite numbers, and {level!r} is not one")
        for name in ("down", "up"):
            count = getattr(self, name)
            if isinstance(count, P):
                continue
            if isinstance(count, bool) or not isinstance(count, int) or count < 1:
                refuse(f"a staircase's {name} is a whole number from 1, not {count!r}")
        if not (isinstance(self.hardest, str) and self.hardest.isprintable()
                and len(self.hardest) <= 120):
            refuse(f"a staircase's hardest step in words is printable text of 120 characters at "
                   f"most, not {self.hardest!r}")
        start = self.start
        stepped = isinstance(self.levels, Steps)
        bound = STEPS_LIMIT if stepped else len(self.levels)
        if start is not None and (isinstance(start, bool) or not isinstance(start, int)
                                  or not 0 <= start < bound):
            levels = "its levels" if stepped else f"its {bound} levels"
            refuse(f"a staircase's start is the index of one of {levels}, from 0, or None, "
                   f"not {start!r}")

    @property
    def settings(self) -> "tuple[str, ...]":
        """The settings it reads a number from (`P` in `down`, `up` or its steps' `by`), each
        once, in that order."""
        found = [part.name for part in (self.down, self.up, getattr(self.levels, "by", None),
                                        getattr(self.levels, "start", None))
                 if isinstance(part, P)]
        return tuple(dict.fromkeys(found))

    def at(self, values: "dict | None", *, whole: bool = False) -> "Staircase":
        """**The staircase as `values` make it** (the run's live values), between trials: its
        levels a tuple and its counts whole numbers -- itself where it reads no setting. A step
        of `Steps` that is a setting reads its value there; a count, the nearest whole number
        from 1 (`_count_now`). `whole`: its setting is one an array reads as a whole number, so
        each level of `Steps` is the nearest one. A start past the levels derived is read as the
        last. Raises `ValueError` where a setting it reads has no number in `values`, or its
        step makes no levels (`Steps.levels`)."""
        if isinstance(self.levels, tuple) and not self.settings:
            return self
        levels = self.levels
        if isinstance(levels, Steps):
            def number(part: object, what: str) -> object:
                if not isinstance(part, P):
                    return part
                value = None if values is None else values.get(part.name)
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not math.isfinite(value)):
                    raise ValueError(f"a staircase's {what} is setting {part.name!r}, which has "
                                     f"no number here ({value!r})")
                return value

            levels = levels.levels(number(levels.by, "step"), whole=whole,
                                   start=number(levels.start, "start"))
        start = self.start if self.start is None else min(self.start, len(levels) - 1)
        return Staircase(self.setting, levels, _count_now(self.down, values, "down"),
                         _count_now(self.up, values, "up"), start, self.hardest)

    def nearest(self, value: object) -> "int | None":
        """**The index of the level nearest `value`**, the easier of two as near; `None` for a
        value that is no finite real number, which no level is near. Where a block of it starts
        with no `start` (the run's own value), and where a hand-back resumes it (the value
        held). Of a staircase whose levels are a tuple (`at`)."""
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)):
            return None
        return min(range(len(self.levels)), key=lambda index: abs(self.levels[index] - value))


@dataclass(frozen=True, slots=True)
class Block:
    """One block type (engine spec §13.5): its `name`, its `conditions`, and how a block of it
    ends -- every condition's target used up, and where it declares them a criterion, a number of
    trials, or a time limit -- with how it orders its conditions, what it counts by, whether it
    drums, what it draws and the conditions it makes from factors (engine build C3). A name is
    what each trial's row records as its `block`, the block's type (wl-preproc reads it so), so no
    two block types of one plan share one."""

    name: str
    conditions: "list[Condition]"
    #: `(proportion, window)` -- "80% correct over the last 20 answers", a percentage; a proportion
    #: of 1.0 is a streak, "N correct in a row" (the engine C2a plan, revised 2026-10-18). **Either
    #: may be a setting** (`P`; the PI, 2026-11-07: "everything should be adjustable in the
    #: console"), read at each judgment from the run's live values (`rule_at`), so a change takes
    #: effect at the next judgment and restarts nothing: the window rolls. Judged on
    #: every answer, on a break on a catch trial, wrong (the PI, 2026-12-24), and on a broken hold
    #: or a failure to acquire fixation where this block's own table scores it (`scheduler.Scheduler._scored`); a percentage judges only each trial's first
    #: answer under `first_answers`, a streak never. The block ends once every condition is owed
    #: nothing and, with a criterion, the criterion is met too: **its targets are a minimum**
    #: (`scheduler.Scheduler.finished`).
    criterion: "tuple[float, int] | None" = None
    #: **A staircase on one of its settings** (`Staircase`; engine spec §15; the pop-out search
    #: build, 2026-11-07): a level harder after `down` right in a row, three by default, and a
    #: level easier after `up` failures, one, between trials, started afresh as each block of this
    #: type opens -- but in a training progression a stage the run returns to resumes where its
    #: staircase was when the run left it (the PI, 2026-11-08, "Pick up where it left"); a
    #: person's value on the setting holds it, and a hand-back resumes it at the level nearest
    #: that value. `None`, no staircase.
    staircase: "Staircase | None" = None
    #: The table this block counts by, **replacing its conditions' structures'** (TSK-26: what
    #: counts is declared per block): `scheduler.CORRECT_ONLY`, `PRESENTED`, `EVERY_TRIAL` or any
    #: `Counting` -- a block training an animal to hold fixation may count a fixation break as an
    #: error that pays its debt -- and its rule then judges that break a miss (the PI, 2026-10-18,
    #: "Yes, where the block says so"; `scheduler.Scheduler._scored`) -- while a block measuring a
    #: psychometric function must not. What is an answer stays the structure's: a block's own
    #: `withholding` is not read, nor its `appears` (`scheduler.Scheduler._class`;
    #: `taskd._appeared`). `None`, each condition's structure's own.
    counting: "Counting | None" = None
    order: Order = field(default_factory=Shuffled)
    #: **Drumming** (the PI, 2026-10-11: "a training tool ... where a trial is repeated until
    #: correct"): every trial of this block that is not right comes back at once, paying nothing,
    #: until it is. A trainer switches it on or off for a block or a run from the console as well
    #: (`scheduler.Scheduler.drum`).
    drum: bool = False
    #: **A number of trials** (engine spec §13.5; the PI, 2026-10-07, "a number of trials"): the
    #: block ends once it has run this many trials -- a trial and its drummed repeats one (the PI,
    #: 2026-10-18: "200 trials; drummed repeats inside them"), an ordinary repeat a trial of its own
    #: -- **and every target is used up**: its targets are a minimum, as under a criterion, and past
    #: them every condition is drawn by its order (`scheduler.Scheduler.past_targets`). `None`, no
    #: such rule.
    trials: "int | None" = None
    #: **A time limit**, in seconds of trials run (engine spec §13.5; the PI, 2026-10-19): read
    #: between trials, so a trial in flight finishes and pays if earned ("Finish trial, then end");
    #: a drummed trial waiting comes back until it is right first ("Finish the drum first"); time
    #: paused does not count ("Pauses don't count"). What the block still owes then is recorded as
    #: not run, "time ran out" (`scheduler.TIME`). `None`, no limit. Not a welfare limit: the
    #: out-of-cage limit ends the session whatever a block says.
    time_limit_s: "float | None" = None
    #: **Its own draws**, by setting (the PI, 2026-10-30, Q1a: "a block type may replace it
    #: (narrow or widen)"): a `Distribution` here replaces the task's (`Task.draws`) in this block,
    #: or draws a setting the task does not. **"Never both", block by block**: a setting is drawn
    #: by the block or given by its conditions, not both, so a block whose conditions give a
    #: setting the task draws says `BY_CONDITIONS` for it here, or is refused at load
    #: (`check.check_task`). Empty, the task's draws.
    draws: "dict[str, Distribution | str]" = field(default_factory=dict)
    #: **Conditions made from factors** (`Factorial`), expanded at load into ordinary conditions
    #: after `conditions`, each counted, repeated, overridden and checked as a hand-listed one is
    #: (engine build C3). `None`, its hand-listed conditions only.
    factorial: "Factorial | None" = None


@dataclass(frozen=True, slots=True)
class BlockOrder:
    """How a plan's blocks follow one another (engine spec §13.5; the PI, 2026-10-07: "a fixed
    sequence; repeating (Bt1, Bt2, Bt1, Bt2...); randomized from a recorded seed, balanced;
    progression by criterion (training stages, shaping)"). Declared per plan;
    `scheduler.Scheduler` plays it, drawing a random order from the run's recorded seed."""


@dataclass(frozen=True, slots=True)
class Fixed(BlockOrder):
    """Each block type once, in the order the plan lists them; the plan is done after the last."""


@dataclass(frozen=True, slots=True)
class Cyclic(BlockOrder):
    """The plan's block types in order, over and over (Bt1, Bt2, Bt1, Bt2...): `cycles` passes, or
    with `None` until a time limit, a stop or the out-of-cage limit ends the run."""

    cycles: "int | None" = None


@dataclass(frozen=True, slots=True)
class Balanced(BlockOrder):
    """**Shuffled rounds, within each run** (the PI, 2026-10-11: "A 'balanced' block order balances
    within each run"; 2026-10-19, "Shuffled rounds"): each round shows every block type once, in an
    order drawn from the run's seed, **and never the type just played first** ("Never
    back-to-back": "Each new round starts with a different type than the last one played, so every
    block boundary is a real switch"); `blocks` in all, or with `None` round after round until a
    time limit, a stop or the out-of-cage limit. A count that is not whole rounds leaves the last
    round partial, the seed choosing which types it shows (a warning at load); a run cut short
    leaves its last round incomplete, as recorded."""

    blocks: "int | None" = None


@dataclass(frozen=True, slots=True)
class Random(BlockOrder):
    """**Each block a type drawn at random** from the run's seed (the PI, 2026-10-19, "Both, as two
    choices": "random can repeat a type and leave another out by chance, recorded with its seed"):
    `blocks` in all, or with `None` until a time limit, a stop or the out-of-cage limit."""

    blocks: "int | None" = None


@dataclass(frozen=True, slots=True)
class ByCriterion(BlockOrder):
    """**A training progression** (the PI, 2026-10-07: "advance on one criterion, fall back on
    another, as declared"; 2026-10-19, "Same, but top keeps going" and "Move on anyway"): the
    plan's block types are its stages, easiest first, and the run starts at the first. **A stage
    whose own rule is met moves up one**; a stage whose time runs out moves up one whether it
    passed or not. **`fall_back`, `(proportion, window)`**: back one stage, its counts started
    fresh and its staircase where the run left it (the PI, 2026-11-08, "Pick up where it left"), when
    fewer than `proportion` of the last `window` answers are right, judged once that many answers
    are in and on answers only, as every rule -- **each trial's first answer only**, however the
    stage's own rule counts drummed tries ("First answer only": "so one stubborn trial can't demote
    a stage the animal is otherwise doing well in"), and a broken hold where the stage's own table
    scores one, as toward moving up ("Yes, the same"), and a break on a catch trial always. **At the
    top stage the animal keeps working** once its rule is met, until a time limit, a stop or the session's end; the top
    stage's own time limit, with nowhere to move on to, ends the run. `None`, no fall-back.

    **Either number of the fall-back may be a setting** (`P`), read at each judgment from the
    run's live values (`rule_at`), as a stage's criterion's may.

    **`confirm`, the rig suggests and a person confirms** (the PI, 2026-11-07, "Rig suggests,
    trainer confirms"; the pop-out search build): no stage moves up or back on its rules; the rig
    suggests each move, and a person makes it, or holds (`scheduler.Scheduler.suggestion`). Up
    where a stage's own criterion is met **on its last answers given at the stage's hardest step**
    -- its staircase at its last level, or any for a stage with none ("Hardest step reached, 80%
    there") -- and back where the fall-back's is on its last answers ("Below 50% of the last 50"),
    each judged on answers as a staircase classes them (TSK-33): a trial ending before the
    decision is in neither. Every stage works on, as the top stage does, until a person moves
    the run; a stage's time running out still moves it up. `False`, the progression moves
    itself, as above."""

    fall_back: "tuple[float, int] | None" = None
    confirm: bool = False
    #: **How far a suggestion's bar may be missed before it is withdrawn**, in answers, under a
    #: confirmed progression (the PI, 2026-11-08, asked in the UI: "Stay up until 3 below"): a
    #: suggestion, once made, stands until its bar is missed by more than this many answers -- with
    #: the bar to move up at 40 of 50 and a margin of 3, it goes only when fewer than 37 are right;
    #: the bar to move back, fewer than 25 of 50, it goes only once 28 or more are -- the same for a
    #: widening (`scheduler.Scheduler.holds`). A whole number from 0 or a setting (`P`), read live
    #: as the bars are; 0, a suggestion withdrawn as soon as its bar is no longer met.
    margin: "int | P" = 0


def rule_at(rule: "tuple | None", values: "dict | None") -> "tuple[float, int] | None":
    """**A criterion or a fall-back rule as the run's live `values` make it** (`Block.criterion`,
    `ByCriterion.fall_back`; the pop-out search build's fix round), at a judgment, between trials:
    `(proportion, window)`, each as written or a setting's value (`P`), **a window read as the
    nearest whole number, at least 1** -- a live value outside its declared range is the
    trainer's, with its warnings, and a window of none would judge nothing. `None` for no rule.
    Raises `ValueError` where a setting it names has no number in `values`."""
    if rule is None:
        return None
    proportion, window = rule

    def number(part: object, what: str) -> float:
        if not isinstance(part, P):
            return part
        value = None if values is None else values.get(part.name)
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)):
            raise ValueError(f"a rule's {what} is setting {part.name!r}, which has no number here "
                             f"({value!r})")
        return value

    proportion = number(proportion, "proportion")
    window = number(window, "window")
    if isinstance(rule[1], P):
        window = max(1, math.floor(window + 0.5))
    return proportion, window


@dataclass(frozen=True, slots=True)
class FullTask:
    """**A plan's finished version** (`Plan.full`; the console settings design's §8, "full task:
    the task's finished version, which the task declares"; the PI, 2026-11-16): what the training
    switch's `"full"` plays -- **its `block`**, one of the plan's own by name, as a block of its
    own, with no move, no suggestion and no step; **every staircase held at its hardest level**,
    its last; and **`values` over its conditions**, by setting, each trial's line marking each
    value it gives `drawn: "full"`. A full task's value sits where a condition's own value would
    (it replaces the block's conditions), under a person's value and a person's draw, since "the
    experimenter needs free control" (the controller's ruling on the plan's pre-flight); a pool's
    setting among them gives its pairings (`Pool`). Its shape is refused as it is built; what it
    names is checked at load (`check.check_task`, `bad-full-task`): a block the plan has, settings
    the task declares, each value inside its limits, a pool's value naming a pool."""

    block: str
    values: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.block, str) or not self.block:
            raise ValueError(f"a full task names its block by text, not {self.block!r}")
        if not isinstance(self.values, dict) or not all(
                isinstance(name, str) and name for name in self.values):
            raise ValueError("a full task's values are a dict of setting names to values")


@dataclass(frozen=True, slots=True)
class Plan:
    """One plan (engine spec §13.1): its block types (`blocks`), how they follow one another
    (`order`, `Fixed()` by default), and **a run time limit** (`time_limit_s`, in seconds of trials
    run; the PI, 2026-10-19, "Yes, in the plan": "the run ends at the first pause between trials
    after its time", pauses not counting, a drummed trial waiting answered right first, "Finish
    the drum first") -- which is no welfare limit: the out-of-cage limit ends the session whatever
    a plan says, and the console's scheduled stop stays as it is, whichever comes first ending the
    run. **Its shape is refused as it is built**, as a `Task`'s is; what it declares is checked at
    load (`check.check_task`)."""

    blocks: "list[Block]"
    order: BlockOrder = field(default_factory=Fixed)
    time_limit_s: "float | None" = None
    #: **Its finished version** (`FullTask`; the console settings design's §8), which the training
    #: switch's *full task* plays; `None`, none, and the switch offers no full task.
    full: "FullTask | None" = None

    def __post_init__(self) -> None:
        if not isinstance(self.blocks, list) or not all(
                isinstance(block, Block) for block in self.blocks):
            raise ValueError("a plan's blocks are a list of Blocks")
        if self.full is not None and not isinstance(self.full, FullTask):
            raise ValueError(f"a plan's full task is a FullTask, or None, not "
                             f"{type(self.full).__name__}")
        if not isinstance(self.order, BlockOrder):
            raise ValueError(
                "a plan's order is a BlockOrder: Fixed(), Cyclic(), Balanced(), Random() or "
                "ByCriterion()"
            )
        if self.time_limit_s is not None and (
                isinstance(self.time_limit_s, bool)
                or not isinstance(self.time_limit_s, (int, float))):
            raise ValueError(
                f"a plan's time limit is a number of seconds, or None; not {self.time_limit_s!r}"
            )


#: **The most pairings a pool declares**: its value is the sum of its pairings' numbers, 1, 2, 4
#: ..., which a setting's value carries as a float, exact to 2 ** 53 (`Pool`).
POOL_LIMIT = 52


def _set_color(look: object) -> "str | None":
    """**The name of a look's color in its color set** (`photometry.ColorSetLight.color`): the
    look's own where it is a color-set light, or its `color`'s where that is one (a `Disc`'s, a
    `Square`'s); else `None`. For a pool's names (`Pool.named`)."""
    color = set_light(look)
    return None if color is None else color.color


def set_light(look: object) -> "ColorSetLight | None":
    """**The color-set light a look shows** (`photometry.ColorSetLight`): the look itself where it
    is one, or its `color` where that is one (a `Disc`'s, a `Square`'s); else `None`."""
    color = look if isinstance(look, ColorSetLight) else getattr(look, "color", None)
    return color if isinstance(color, ColorSetLight) else None


def color_choices(param: object) -> "dict[tuple[str, str], object] | None":
    """**A setting's choices by the set and the hue of their light** (the console settings design's
    §6: "you select a set, and then you have hue options from the set"): each choice by `(set
    name, color name)` of the color-set light it shows (`set_light`: a look's `color`, or the
    choice itself), in the order declared -- what a console's pick names (`link.SetColor`), mapped
    back to the one declared choice it is (`taskd.Session._color`). **`None` unless every choice
    shows one**, and for a setting with no choices. **A key two choices share is left out**, since
    a pick naming it could be either (the load warns, `ambiguous-color-choice`); `None` where that
    leaves none. At load or between trials, never in a frame."""
    choices = getattr(param, "choices", ())
    if not choices:
        return None
    found: dict[tuple[str, str], object] = {}
    shared: set[tuple[str, str]] = set()
    for choice in choices:
        light = set_light(choice)
        if light is None:
            return None
        key = (light.colorset.name, light.color)
        if key in found:
            shared.add(key)
        else:
            found[key] = choice
    for key in shared:
        del found[key]
    return found or None


def shared_color_choices(param: object) -> "list[tuple[str, str]]":
    """**The `(set, hue)` keys two or more of a setting's choices share** (`color_choices` leaves
    them out), in the order first met; empty unless every choice shows a color-set light. What
    the load warns of, `ambiguous-color-choice`."""
    choices = getattr(param, "choices", ())
    lights = [set_light(choice) for choice in choices]
    if not choices or any(light is None for light in lights):
        return []
    keys = [(light.colorset.name, light.color) for light in lights]
    return list(dict.fromkeys(key for key in keys if keys.count(key) > 1))


@dataclass(frozen=True, slots=True)
class Pool:
    """**A pool of pairings** (the pop-out search build, 2026-11-07; its design §3.2 and §3.4; the
    PI, "A pool of four": on each trial one color is the odd one and another fills the
    distractors, so the animal learns the odd one, not the blue one). `choices` are its pairings,
    each two looks, the odd one's first and then the distractors', in a fixed order; each trial
    draws one pairing, each as likely, from those **the setting `setting` holds now**, into the
    two settings `odd` and `distractor`, each marked `drawn` `"pool"` on its line (wl-preproc's
    answer of 2026-11-07). A person's value on either of the two holds it, as over any draw; a
    repeat shows the pairing of the trial it repeats.

    **The setting's value is a whole number, the sum of its pairings' numbers** -- 1, 2, 4, 8 ...
    in the order `choices` declares them (`number`, `pairings`): the console's `set`, a run's
    start and the wire carry a setting's value as a number or as one of its declared choices, and
    twelve pairings make 4,095 pools, too many to declare as choices a frame would carry. The
    trainer picks the first pairings at the run's start ("The trainer picks") and adds more with a
    `set` of it ("Start with fewer, add more"; "Trainer picks at the prompt"); a value naming no
    pool -- none, no whole number, a pairing beyond `choices` -- is refused with a sentence
    (`unpooled`) at load, at a run's start and live, before the next trial (the plan's Review
    Focus 5). Under a confirmed progression (`ByCriterion.confirm`) the rig suggests widening it
    by the stage's own bar, judged over every pairing pooled ("Same rule: rig suggests"); a change
    to it starts the bars afresh and leaves the staircase where it is; it carries into the next
    stage, as every value of the run does.

    **Refused as it is built**: settings that are not three different names; pairings that are not
    a tuple of at least one and at most `POOL_LIMIT`, each a tuple of two different looks, none
    listed twice. What it draws is checked at load (`check.check_task`, `bad-pool`)."""

    setting: str
    choices: tuple
    odd: str = "odd_color"
    distractor: str = "distractor_color"

    def __post_init__(self) -> None:
        for role in ("setting", "odd", "distractor"):
            name = getattr(self, role)
            if not isinstance(name, str) or not name:
                raise ValueError(f"a pool names its {role} by text, not {name!r}")
        if len({self.setting, self.odd, self.distractor}) < 3:
            raise ValueError(
                f"a pool's setting, its odd look's and its distractors' are three different "
                f"settings, not {self.setting!r}, {self.odd!r} and {self.distractor!r}")
        if not isinstance(self.choices, tuple):
            raise ValueError(f"pool {self.setting!r}: a pool's pairings are a tuple, not a "
                             f"{type(self.choices).__name__}")
        if not self.choices:
            raise ValueError(f"pool {self.setting!r}: a pool has at least one pairing")
        if len(self.choices) > POOL_LIMIT:
            raise ValueError(
                f"pool {self.setting!r}: a pool has at most {POOL_LIMIT} pairings, so its number "
                f"stays exact as a setting's value; this one has {len(self.choices)}")
        for at, pairing in enumerate(self.choices, 1):
            if not isinstance(pairing, tuple) or len(pairing) != 2:
                raise ValueError(f"pool {self.setting!r}: pairing {at} is two looks, the odd one's "
                                 f"first, as a tuple, not {pairing!r}")
            if pairing[0] == pairing[1]:
                raise ValueError(f"pool {self.setting!r}: pairing {at} names the same look twice, "
                                 f"so no odd one would stand out")
            if pairing in self.choices[:at - 1]:
                raise ValueError(f"pool {self.setting!r}: pairing {at} is listed twice")

    def named(self, at: int) -> str:
        """**Pairing `at`'s name, from 0**, as the trainer's panel, the run's start, the review
        report and a refusal's sentence say it: its two looks as `odd>distractors` where both are
        words; **by their colors' names, `blue among red`, where each look's color is a color-set
        light** (`_set_color`; the pop-out search build's final fixes, on its Task 9's report, whose
        trainer saw "pairing 1" to "pairing 12") and no other pairing shares those two colors in
        another shape, which would read alike; else its place, `pairing 1` for the first."""
        odd, among = self.choices[at]
        if isinstance(odd, str) and isinstance(among, str):
            return f"{odd}>{among}"
        colors = (_set_color(odd), _set_color(among))
        if None not in colors and [
                (_set_color(a), _set_color(b)) for a, b in self.choices].count(colors) == 1:
            return f"{colors[0]} among {colors[1]}"
        return f"pairing {at + 1}"

    def number(self, pairings) -> int:
        """**The value of the pool holding `pairings`**: the sum of their numbers, 2 ** their place
        in `choices`. Raises `ValueError` for a pairing it does not declare."""
        return sum(1 << self.choices.index(pairing) for pairing in set(pairings))

    def pairings(self, value: object) -> tuple:
        """**The pairings the pool at `value` holds**, in its order; the value is one `unpooled`
        passes."""
        whole = int(value)
        return tuple(pairing for at, pairing in enumerate(self.choices) if whole >> at & 1)

    def unpooled(self, value: object) -> "str | None":
        """**Why `value` names no pool**, or `None` where it names one: a whole number from 1 to
        the sum of every pairing's number. Said with what a pool's number is."""
        guide = ("a pool is the sum of the numbers of the pairings it holds: "
                 + "; ".join(f"{1 << at}, {self.named(at)}" for at in range(len(self.choices))))
        if value is None:
            return f"it has no value; {guide}"
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)):
            return f"it is no number; {guide}"
        if not float(value).is_integer():
            return f"it is no whole number; {guide}"
        if value < 1:
            return f"it holds no pairing, so no trial could be drawn; {guide}"
        if value >= 1 << len(self.choices):
            return (f"it holds a pairing beyond the {len(self.choices)} the pool declares; "
                    f"{guide}")
        return None


@dataclass(frozen=True, slots=True)
class Group:
    """**Settings that share one box and one Apply** (the console interface design's goal 8; the
    PI, 2026-11-19, "One box after Timing"): `name` the box's title, `settings` the names of the
    settings it holds, in the box's order, and, where it reads as one, `sentence`, the box read as
    words with each setting's field in its place, `{move_up_bar}` (the format parser's places,
    `{{` a brace): "Move up when at least {move_up_bar} of the last {move_up_window} answers are
    right". **Its shape is refused as it is built**: a title of one printable line of
    `LABEL_LIMIT` at most; one setting at least, each named once; a sentence placing each of its
    settings exactly once, with no format or conversion, its words, the places left out, one
    printable line of `REASON_LIMIT` at most. What needs the task, at load (`check`'s
    `bad-group`): each a setting the task declares, in one group only, and never a ceiling."""

    name: str
    settings: "tuple[str, ...]"
    sentence: str = ""

    def __post_init__(self) -> None:
        if not (_one_line(self.name, LABEL_LIMIT) and self.name.strip()):
            raise ValueError(
                f"a group's title is one printable line of {LABEL_LIMIT} characters at most, "
                f"and not empty, not {self.name!r}"
            )
        if not (
            isinstance(self.settings, tuple)
            and self.settings
            and all(isinstance(name, str) and name for name in self.settings)
        ):
            raise ValueError(
                f"group {self.name!r} names its settings as a tuple of their names, one at least, "
                f"not {self.settings!r}"
            )
        for name in self.settings:
            if self.settings.count(name) > 1:
                raise ValueError(f"group {self.name!r} names {name!r} twice; a box holds it once")
        if self.sentence == "":
            return
        if not isinstance(self.sentence, str):
            raise ValueError(
                f"group {self.name!r}: its sentence's words are one printable line of "
                f"{REASON_LIMIT} characters at most, not {self.sentence!r}"
            )
        try:
            parts = list(string.Formatter().parse(self.sentence))
        except ValueError as unread:
            raise ValueError(
                f"group {self.name!r}: its sentence is not read as words and places ({unread}); "
                f"a place is a setting's name in braces, and a brace itself is written twice"
            ) from None
        words = "".join(literal for literal, _, _, _ in parts)
        if not _one_line(words, REASON_LIMIT):
            raise ValueError(
                f"group {self.name!r}: its sentence's words are one printable line of "
                f"{REASON_LIMIT} characters at most, its places left out, not {words!r}"
            )
        placed: list[str] = []
        for _, place, spec, conversion in parts:
            if place is None:
                continue
            if place not in self.settings:
                raise ValueError(
                    f"group {self.name!r}: its sentence has a place for {place!r}, which is not "
                    f"one of its settings ({', '.join(self.settings)})"
                )
            if place in placed:
                raise ValueError(
                    f"group {self.name!r}: its sentence has a place for {place!r} twice; each "
                    f"setting's field sits in it once"
                )
            if spec or conversion:
                raise ValueError(
                    f"group {self.name!r}: its sentence's place for {place!r} carries a format or "
                    f"a conversion; a place is the setting's name alone, its box showing the "
                    f"field"
                )
            placed.append(place)
        for name in self.settings:
            if name not in placed:
                raise ValueError(
                    f"group {self.name!r}: its sentence has no place for {name!r}; a sentence "
                    f"places each of its settings once"
                )


#: **A trial that is no special kind** (`Special`; the pop-out revision design's §4): what each
#: trial line's `trial_kind` says of it in a task that declares special trials (wl-preproc's
#: answer of 2026-11-19, XC-543), and so a name no special kind may take.
NORMAL = "normal"

#: **The unit a special kind's percentage is in** (`Special.share`): the setting it names is in
#: percent of trials, from 0 to 100 (`check`'s `bad-special`).
SPECIAL_UNIT = "percent"


@dataclass(frozen=True, slots=True)
class Special:
    """**A kind of special trial** (the pop-out revision design's §4; the PI, 2026-11-16, "A
    percentage per kind"): `kind` its name, as each trial line's `trial_kind` writes it; `share`
    the setting giving its percentage of trials (`SPECIAL_UNIT`, 0 to 100); `structure` the trial
    structure it plays in place of the task's default. Each trial of the default structure is drawn
    special or normal between trials, from the run's seed (`taskd.Session._special`); a special
    trial otherwise follows its stage -- its values, its staircase's value and its pairing -- and is
    counted in its bars, but steps no staircase ("Only normal trials move it"). **Its shape is
    refused as it is built**: a kind of printable text of 1 to `LABEL_LIMIT` characters, never
    `NORMAL`; a share that names a setting (`P`); a structure named by text. What needs the task,
    at load (`check`'s `bad-special`): a structure the task has and not its default, and a share
    in percent from 0 to 100."""

    kind: str
    share: P
    structure: str

    def __post_init__(self) -> None:
        if not (_one_line(self.kind, LABEL_LIMIT) and self.kind):
            raise ValueError(
                f"a special kind is named by printable text of 1 to {LABEL_LIMIT} characters, "
                f"not {self.kind!r}"
            )
        if self.kind == NORMAL:
            raise ValueError(
                f"a special kind is not named {NORMAL!r}: that is what a trial line calls a trial "
                f"of no special kind"
            )
        if not isinstance(self.share, P):
            raise ValueError(
                f"special kind {self.kind!r} names the setting its share of trials is read from, "
                f"P('name'), not {self.share!r}"
            )
        if not isinstance(self.structure, str) or not self.structure:
            raise ValueError(
                f"special kind {self.kind!r} names the trial structure it plays by text, not "
                f"{self.structure!r}"
            )


#: **The screen between trials, a console setting on every task** (DISP-35; the PI, 2026-11-21,
#: asked in the UI: "Make the between-trials screen a console setting: background only by default,
#: or the task's own choice, such as a dimmer gray or a black screen"). Every task's settings
#: (`Task.params`) end with these two, whatever it declares, each its own box: what the screen
#: shows between trials, `BETWEEN_TRIALS`, one of its words, and the gray's luminance,
#: `BETWEEN_TRIALS_GRAY`, in cd/m², 0 black. A task declares neither name (`check`'s
#: `reserved-setting`); it chooses their starts with `Trial.between` (`between_settings`).
BETWEEN_TRIALS = "between_trials"
BETWEEN_TRIALS_GRAY = "between_trials_gray"
#: `BETWEEN_TRIALS`' words: the trial's background with nothing on it (each eye's through the
#: stereoscope), exactly the screen between trials before it was a setting; the light the trial's
#: own `Trial.between` gives, offered only by a task whose structures declare one; and a gray at
#: `BETWEEN_TRIALS_GRAY`, D65 white at that luminance as `Gray` is, black at 0.
BETWEEN_BACKGROUND = "background"
BETWEEN_OWN = "task's own"
BETWEEN_GRAY = "gray"
#: Their section (`Param.section`), the builder's: **Stimuli**, beside what else the animal is shown,
#: not a section of its own, whose header put the pop-out's last setting below a 1280 × 800 screen's
#: fold (the summary and editor design's goal 1). Each has a box of its own, not one group's: a
#: group's summary line says every value it holds, which cut its name short at 1024 and 1280 wide.
BETWEEN_SECTION = "Stimuli"
#: **The settle before `FIXATION_ACQUIRED`, a console setting on every task that fixates** (the
#: eye-calibration codes design, 2026-12-08, §2.2; the PI's rule of 2026-11-07 that every number is
#: a console setting): how long a hold on the fixation window runs before the framework strobes
#: `FIXATION_ACQUIRED`, in seconds (`run._Loop`, `eyecodes`). It starts at `eyecodes.SETTLE_S`,
#: **an engineering default, not a measurement** (decisions.md EYE-31; XC-633). A task declares
#: no setting of this name (`check`'s `reserved-setting`), and one whose structures have no
#: fixation window (`eyecodes.fixation`) does not carry it (`fixation_settle_setting`). A kiosk's
#: lane, which strobes no fixation, is not offered it (`taskd.Session._take`).
FIXATION_SETTLE = "fixation_settle"
#: **The two token settings of a task declaring tokens** (the reward structure plan's Call 1 and
#: the token design's §7 and item T9; the PI's rule of 2026-11-07 that every number is a
#: console setting): the most tokens the run's bank holds, and after how many trials in a row at or
#: below zero the console warns. Each starts at the task's declaration (`Tokens.max_balance`,
#: `Tokens.debt_warn_trials`) and is changed from its box between trials, which the bank reads at
#: each boundary (`tokens.Bank.settle`, under the same names). A task declares no setting of these
#: names (`check`'s `reserved-setting`); one declaring no tokens does not carry them
#: (`token_settings`).
TOKENS_MAX_BALANCE = "tokens:max_balance"
TOKENS_DEBT_WARN_TRIALS = "tokens:debt_warn_trials"
#: **The look of the row of tokens, as console settings** (the token design's §8: "as stimulus
#: settings in the console"; the controller's ruling F18; the reward structure plan's Task 18): the
#: tokens' shape, one of `TOKEN_SHAPES`; each token's size and the spacing between their centers, in
#: degrees of visual angle; and where the row's first token sits, its eccentricity and its
#: direction (polar first: the PI, 2026-10-19). Each starts at the task's `TokenLook` and is read
#: at each trial's boundary (`tokens.look_in_force`), so a change shows from the next trial. The
#: color stays the declaration's: a color whose numbers are the task's own settings (`P`) changes
#: with them.
TOKENS_LOOK_SHAPE = "tokens:look:shape"
TOKENS_LOOK_SIZE = "tokens:look:size_deg"
TOKENS_LOOK_SPACING = "tokens:look:spacing_deg"
TOKENS_LOOK_ECCENTRICITY = "tokens:look:eccentricity"
TOKENS_LOOK_DIRECTION = "tokens:look:direction"
#: The five, in the order the console shows them.
TOKENS_LOOK = (TOKENS_LOOK_SHAPE, TOKENS_LOOK_SIZE, TOKENS_LOOK_SPACING, TOKENS_LOOK_ECCENTRICITY,
               TOKENS_LOOK_DIRECTION)
#: Their section on the console's Task parameters tab: their own, beside nothing else.
TOKENS_SECTION = "Tokens"
#: Every task's own settings, by name: what a task may not declare (`check`'s `reserved-setting`).
EVERY_TASKS = (BETWEEN_TRIALS, BETWEEN_TRIALS_GRAY, FIXATION_SETTLE, TOKENS_MAX_BALANCE,
               TOKENS_DEBT_WARN_TRIALS, *TOKENS_LOOK)

#: **The one name rule** (the paradigms design §3.1; the PI, 2026-11-20, answer 11, "Yes, same rule"):
#: lowercase words joined by single `_`, `NAME_MIN`-`NAME_MAX` characters, for paradigms, tasks,
#: configs and part file stems; wl.works enforces the same for a task key (`TASK_KEY_RE`,
#: `TASK_KEY_MAX` in its `src/features/tasks/words.ts`). Read with `fullmatch`, never `match`:
#: Python's `$` lets a trailing newline by, where JavaScript's does not. Here, not in `library`,
#: so `Task` can refuse a broken name as it is built; `library` re-exports it.
NAME_RULE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")
NAME_MIN = 2
NAME_MAX = 48


def _breaks_name_rule(text: object) -> bool:
    """Whether `text` is not a name under `NAME_RULE`, `NAME_MIN` to `NAME_MAX` characters."""
    return not (isinstance(text, str) and NAME_MIN <= len(text) <= NAME_MAX
                and NAME_RULE.fullmatch(text) is not None)


def _text_tuple(value: object) -> bool:
    """Whether `value` is a tuple of text, as a task's declared lists of names are."""
    return isinstance(value, tuple) and all(isinstance(item, str) for item in value)


def between_settings(structures: "dict[str, Trial]", default: str | None = None
                     ) -> "tuple[Param, Param]":
    """**The two settings of the screen between trials that every task carries** (`EVERY_TASKS`;
    DISP-35, the PI, 2026-11-21), for a task of `structures`, `default` first. **Their starts are
    the task's choice**: where a structure declares `Trial.between`, `BETWEEN_OWN` is offered and
    starts, and the gray starts at the first such light's luminance where that is a `Gray` of a
    number; otherwise `BETWEEN_BACKGROUND` starts and `BETWEEN_OWN` is not offered, so a task
    that declares nothing runs exactly as before. The gray otherwise starts at 0, black (the
    builder's call): a value nobody need set before choosing it. Neither has an upper limit: the
    panel's reach is the warning `check` gives for a light it cannot show (`unrealizable-color`)."""
    from wl_xcon.photometry import Gray

    order = [default] if default in structures else []
    order += [name for name in structures if name not in order]
    own = [structures[name].between for name in order if structures[name].between is not None]
    first = own[0] if own else None
    luminance = getattr(first, "cd_m2", None) if isinstance(first, Gray) else None
    gray = (float(luminance) if isinstance(luminance, (int, float))
            and not isinstance(luminance, bool) and math.isfinite(luminance) and luminance >= 0.0
            else 0.0)
    choices = (BETWEEN_BACKGROUND, *((BETWEEN_OWN,) if own else ()), BETWEEN_GRAY)
    return (
        Param(BETWEEN_TRIALS, unit="", choices=choices,
              start=BETWEEN_OWN if own else BETWEEN_BACKGROUND, section=BETWEEN_SECTION,
              label="Between trials",
              help="The screen between trials, with nothing on it: the trial's background, "
                   "the task's own light, or a gray."),
        Param(BETWEEN_TRIALS_GRAY, unit="cd/m2", low=0.0, start=gray, section=BETWEEN_SECTION,
              label="Gray between trials",
              help="The gray's luminance when the screen shows a gray between trials; zero is "
                   "black."),
    )


def fixation_settle_setting(structures: "dict[str, Trial]") -> "Param | None":
    """**The settle before `FIXATION_ACQUIRED`** (`FIXATION_SETTLE`), for a task of `structures`
    where any of them has a fixation window (`eyecodes.fixation`), else `None`: a setting that would
    change nothing is not offered. It starts at `eyecodes.SETTLE_S`, an engineering default, which
    its help says without the number (a help holds no number, which a setting's value may leave
    behind). Its section is the one a setting in seconds falls into, `TIMING`, beside the other
    timings."""
    from wl_xcon.eyecodes import SETTLE_S, fixation

    if not any(fixation(trial) is not None for trial in structures.values()):
        return None
    return Param(FIXATION_SETTLE, unit="s", low=0.0, start=SETTLE_S, step=0.01,
                 label="Settle before fixation code",
                 help="Time in the fixation window before FIXATION_ACQUIRED is sent; its start is "
                      "an engineering default, not measured.")


def token_settings(tokens: "Tokens | None") -> "tuple[Param, ...]":
    """**The token settings of a task declaring `tokens`** (`TOKENS_MAX_BALANCE`,
    `TOKENS_DEBT_WARN_TRIALS`), each a whole number from 1 starting at the declaration's;
    none for a task declaring no tokens, where they would change nothing, and none for a declaration
    whose number is not a whole number from 1, which the load refuses (`check`'s `bad-tokens`)."""
    if tokens is None:
        return ()
    numbers = (tokens.max_balance, tokens.debt_warn_trials)
    if any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in numbers):
        return ()
    return (*_counts(tokens), *token_look_settings(tokens.look))


def token_look_settings(look: "TokenLook") -> "tuple[Param, ...]":
    """**The row of tokens' look as console settings** (`TOKENS_LOOK`; the controller's ruling F18):
    its shape, each token's size and their spacing, and the first token's eccentricity and direction
    (its declared place, as polar: `geometry.polar_of_deg`, the direction from 0 to 360), each
    starting at `look`'s. None for a look the load refuses (`check`'s `bad-tokens`)."""
    def degrees(value: object) -> bool:
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value) and value > 0)

    if (not isinstance(look, TokenLook) or look.shape not in TOKEN_SHAPES or not is_point(look.at)
            or not degrees(look.size_deg) or not degrees(look.spacing_deg)):
        return ()
    if isinstance(look.at, Polar):
        eccentricity, direction = float(look.at.eccentricity), float(look.at.direction)
    else:
        eccentricity, direction = polar_of_deg(float(look.at[0]), float(look.at[1]))
    direction %= 360.0
    return (
        Param(TOKENS_LOOK_SHAPE, unit="", choices=TOKEN_SHAPES, start=look.shape,
              section=TOKENS_SECTION, label="Token shape",
              help="Each token on the screen is a disc or a square."),
        Param(TOKENS_LOOK_SIZE, unit="deg", low=0.0, start=float(look.size_deg),
              section=TOKENS_SECTION, label="Token size",
              help="Each token's width on the screen, drawn at its own place."),
        Param(TOKENS_LOOK_SPACING, unit="deg", low=0.0, start=float(look.spacing_deg),
              section=TOKENS_SECTION, label="Token spacing",
              help="From one token's center to the next, in true visual angle."),
        Param(TOKENS_LOOK_ECCENTRICITY, unit="deg", low=0.0, high=60.0,
              start=float(eccentricity), section=TOKENS_SECTION, label="Token row eccentricity",
              why="no rig screen reaches 60 degrees from straight ahead",
              help="How far the first token is from straight ahead; the row runs rightward."),
        Param(TOKENS_LOOK_DIRECTION, unit="deg", low=0.0, high=360.0, start=float(direction),
              section=TOKENS_SECTION, label="Token row direction",
              why="a direction is from 0 to 360 degrees",
              help="Which way the first token is from straight ahead, counterclockwise from right."),
    )


def _counts(tokens: "Tokens") -> "tuple[Param, Param]":
    """The maximum balance and the debt warning's trials as console settings (`token_settings`)."""
    return (
        Param(TOKENS_MAX_BALANCE, unit="tokens", low=1, start=tokens.max_balance, whole=True,
              step=1, section=TOKENS_SECTION, label="Most tokens held",
              why="a balance holds at least one token",
              help="The most tokens the run's balance holds; a gain past it is refused and "
                   "recorded."),
        Param(TOKENS_DEBT_WARN_TRIALS, unit="trials", low=1, start=tokens.debt_warn_trials,
              whole=True, step=1, section=TOKENS_SECTION, label="Debt warning after",
              why="a warning after no trials would warn on every trial",
              help="Trials in a row with the balance at or below zero before the console warns."),
    )


# --- The reward declaration (XC-451; the reward structure design, 2026-12-19, §5-§10) ---------
#
# **What a task declares of its rewards**: one kind for all its sizes, the sizes, the default size
# a trial pays when no rule picks another, and the rules, in order, that pick which size a trial
# pays. A task still never names an amount in a `Reward`, which names a size; the only amounts a
# task file may hold are a task's own sizes' (`Size.ml`, kind `"task"`), all in this one table so
# a reviewer finds every number in one place (§9). **Nothing here is refused as it is built**: what
# a declaration says is checked at load (`check.check_task`, `bad-rewards`), each fault in a
# sentence, so a model-written task hears what to write.

#: **The two kinds** (§5): the animal's sizes, whose amounts and maximums come from its limits
#: (`subjects/<animal>/bounds.py`), and the task's own, whose amounts the task states in mL, each
#: still held under the animal's maximum for a size of its name. Written out, never inferred.
ANIMAL = "animal"
TASK_SIZES = "task"
REWARD_KINDS = (ANIMAL, TASK_SIZES)


@dataclass(frozen=True, slots=True)
class Pour:
    """**One pour** (§10): all a reward's doses back to back, at the pump's own pace."""


@dataclass(frozen=True, slots=True)
class Pulses:
    """**Pulses** (§10): a reward's doses in `groups` groups, `gap_s` seconds between groups, the
    doses `groups` does not divide evenly going to the earlier groups. **Paid only by the Rust
    trial engine's pacer** (ADR-0015): on the Python loop a size in pulses is refused at load."""

    groups: int
    gap_s: float


@dataclass(frozen=True, slots=True)
class Size:
    """**A named size** (§6): `name`, what a `Reward` names; how it is paid, `form` (`Pour()` or
    `Pulses`); and `delay_s`, the seconds from the moment a trial earns it to its first dose
    (§10; paid only by the Rust engine's pacer, refused above 0 on the Python loop, warned past
    10 s). It is one of three:

    - **independent** (`base` and `multiple` `None`, `ml` `None`): it pays the animal's entry of
      its name;
    - **linked** (`base` and `multiple` both set; §7): it pays `base`'s value times `multiple`,
      capped at its own maximum, so the contrast holds when a person moves the base; its base is
      an independent size, never another linked one;
    - **the task's own** (`ml` set, in a `"task"` declaration only; §9): it pays `ml`, held under
      the animal's maximum for a size of its name.

    Every number here is a reward setting's default (the plan's call 1, `reward:<size>:<field>`),
    which a person changes between trials."""

    name: str
    base: "str | None" = None
    multiple: "float | None" = None
    ml: "float | None" = None
    form: "Pour | Pulses" = Pour()
    delay_s: float = 0.0


@dataclass(frozen=True, slots=True)
class Rule:
    """**What picks a trial's size** (§6): at the trial boundary, before the trial starts, the
    first rule of a task's list that applies picks the size that replaces every `Reward` naming
    the task's default size; none applying leaves the default. Each has a `name`, which its
    settings are named by (`reward:rule:<name>:<field>`; the plan's call 1). `ByCondition`,
    `ByChance`, `ByStreak` or `BySchedule`."""


@dataclass(frozen=True, slots=True)
class ByCondition(Rule):
    """**By condition** (§6): a trial of a condition `pays` names pays that condition's size,
    `pays` a dict of condition names to size names. A condition names a size, never a number."""

    name: str
    pays: "dict[str, str]"


@dataclass(frozen=True, slots=True)
class ByChance(Rule):
    """**By chance, a jackpot** (§6): a trial pays `size` with probability 1 in `one_in`, drawn
    from the run's seed so a replay draws the same trials."""

    name: str
    size: str
    one_in: int


@dataclass(frozen=True, slots=True)
class ByStreak(Rule):
    """**By streak** (§6): a trial pays `size` after `after` paid trials in a row, counted as the
    task's counting table counts, so what breaks a streak is what the rig's bar counts wrong."""

    name: str
    size: str
    after: int


@dataclass(frozen=True, slots=True)
class BySchedule(Rule):
    """**By schedule** (§6), exactly one of three: `every` Nth paid trial; `every_s`, the next
    paid trial after each `every_s` seconds of the run; or `trials`, by block name, the places in
    the block (from 1) of the trials that pay `size`."""

    name: str
    size: str
    every: "int | None" = None
    every_s: "float | None" = None
    trials: "dict[str, tuple[int, ...]] | None" = None


@dataclass(frozen=True, slots=True)
class Rewards:
    """**A task's reward declaration** (§5, §6): its `kind`, `"animal"` or `"task"` (required,
    never inferred); its `sizes`, a tuple of `Size`s; its `default` size, the one a trial pays
    when no rule picks another; and its `rules`, in order, the first that applies picking."""

    kind: str
    sizes: "tuple[Size, ...]"
    default: str
    rules: "tuple[Rule, ...]" = ()


#: **What a task declaring nothing is** (§5): the animal's sizes, paying `reward_correct`, which is
#: today's behavior, so every task written before the declaration loads and hashes unchanged.
ANIMAL_DEFAULT = Rewards(ANIMAL, (Size("reward_correct"),), "reward_correct")


def rewards_of(task: "Task") -> Rewards:
    """`task`'s reward declaration: its own, or `ANIMAL_DEFAULT` where it declares none."""
    return ANIMAL_DEFAULT if task.rewards is None else task.rewards


# --- Tokens (XC-289; the token economy design, approved by the PI 2026-12-19) ------------------
#
# **What a task declares of its tokens**: how they are won and lost, the most the balance holds,
# whether it may go below zero, when they are exchanged, what an exchange pays, how the row looks,
# and when the console warns of a balance at or below zero. **The task decides the rules; the
# engine keeps the bank** (§4): the count is the bank's, drawn from it, never a task's setting or a
# stimulus's value. As with `Rewards`, **nothing here is refused as it is built**: what a
# declaration says is checked at load (`check.check_task`, `bad-tokens`), each fault in a sentence.


@dataclass(frozen=True, slots=True)
class Trigger:
    """**When tokens are exchanged** (§6): `FullRow`, `CashOut`, `EveryN` or `EndOfBlock`."""


@dataclass(frozen=True, slots=True)
class FullRow(Trigger):
    """**A full row**: the balance reaches the maximum balance, paid in the trial, on the edge that
    filled the row. Paid only by the Rust trial engine (the plan's call 5)."""


@dataclass(frozen=True, slots=True)
class CashOut(Trigger):
    """**The animal's cash-out**: an edge carrying an `Exchange`, paid in the trial on that edge.
    Paid only by the Rust trial engine (the plan's call 5)."""


@dataclass(frozen=True, slots=True)
class EveryN(Trigger):
    """**Every `n` trials**: after every `n`th completed trial of the run, counted by the task's
    counting table, paid at the boundary after it. `n` is the default of a reward setting."""

    n: int


@dataclass(frozen=True, slots=True)
class EndOfBlock(Trigger):
    """**The end of a block**: after its last trial, paid at the boundary after it."""


@dataclass(frozen=True, slots=True)
class TokenExchange:
    """**What an exchange pays** (§6): `size`, one of the task's declared sizes, under that size's
    maximum like any reward; `per_token` false, the size for the whole balance (a full row pays
    `reward_jackpot` whatever its length), or true, the size's amount per token exchanged, spending
    only the tokens it paid for."""

    size: str
    per_token: bool


#: The shapes a token is drawn as (§8).
TOKEN_SHAPES = ("disc", "square")


@dataclass(frozen=True, slots=True)
class TokenLook:
    """**How the row of tokens looks** (§8): each token a `shape` ("disc" or "square") of `color`,
    `size_deg` across, the row at `at` (a `Polar` or an (x, y) pair, in degrees), its tokens
    `spacing_deg` apart, center to center, each position and size computed at its own place on the
    screen (the PI, 2026-10-19). The count drawn is the bank's."""

    shape: str
    color: "Color"
    at: "Polar | tuple[float, float]"
    size_deg: float
    spacing_deg: float


@dataclass(frozen=True, slots=True)
class Tokens:
    """**A task's token declaration** (§5 to §8): `gain` and `loss`, by an outcome's value (such as
    `"correct"`) or a condition's (`"condition:<name>"`; the controller's ruling F16), the tokens
    a trial ending so gains or loses; `max_balance`, the most the balance holds, a gain past it
    refused and recorded (a task setting, not a bounded one: item T9); `debt`, whether the balance
    may go below zero; `triggers`, when the balance is exchanged; `exchange`, what it pays; `look`,
    how the row looks; and `debt_warn_trials`, after how many trials at or below zero the console
    warns (a warning, never a refusal; item T7). Every number is a setting's default."""

    gain: "dict[str, int]"
    loss: "dict[str, int]"
    max_balance: int
    debt: bool
    triggers: "tuple[Trigger, ...]"
    exchange: TokenExchange
    look: TokenLook
    debt_warn_trials: int


@dataclass(frozen=True, slots=True)
class Task:
    """One task (engine spec §3.5): its trial structures by name (§13.3), `default` the one the
    plain run plays and a condition naming no structure plays, its plans by name (§13.1; engine
    build C2b), what it draws each trial (`draws`; engine build C3), and what XC-288 §4 has it
    declare: what its settings mean beyond the shared list
    (`meanings`; `declarations.COMMON`), what it offers to choose -- a `Choice`, or `NO_CHOICE` --
    how its reaction time is defined, and whether it needs a fixed head. **Its shape is refused as
    it is built**, as a `Param`'s start is; what it declares is checked at load
    (`check.check_task`), which refuses an unset reaction time or choice."""

    structures: "dict[str, Trial]"
    default: str
    reaction_time: "ReactionTime | None" = None
    choice: "Choice | NoChoice | None" = None
    meanings: "dict[str, Meaning]" = field(default_factory=dict)
    #: Whether the task needs the animal's head fixed (engine spec §20.1; STE-25): a warning, never
    #: a refusal (the PI, 2026-10-11), in any session not declared head-fixed (`RIG_FIXED`), where
    #: a free head would position every stimulus against a nominal head.
    needs_fixed_head: bool = False
    #: **Its pool of pairings** (`Pool`; the pop-out search build, 2026-11-07; the PI, "A pool of
    #: four"): each trial draws one pairing of those its setting holds now into its two looks'
    #: settings; the rig suggests widening it under a confirmed progression. `None`, no pool.
    pool: "Pool | None" = None
    #: **Its plans, by name** (engine spec §13.1; engine build C2b): what the operator chooses among
    #: at run start, the first preselected on the page (the PI, 2026-10-19, "Preselect first, keep
    #: plain"). Empty, the plain run only: one block of the default structure, every trial paying.
    plans: "dict[str, Plan]" = field(default_factory=dict)
    #: **Its draws, by setting** (engine build C3; the PI, 2026-10-30, Q1a: "one default for the
    #: task, the plain run included; a block type may replace it"): each drawn setting's
    #: `Distribution`, drawn on every trial of a block that neither replaces it (`Block.draws`)
    #: nor gives the setting by its conditions. Empty, nothing drawn. Its shape is refused as it is
    #: built; what each draw declares, at load (`check.check_task`).
    draws: "dict[str, Distribution]" = field(default_factory=dict)
    #: **Its groups of settings that share one box and one Apply** (`Group`; the console interface
    #: design's goal 8). Empty, none: each setting has a box of its own. A tuple of `Group`s,
    #: refused otherwise as it is built; what each names, at load (`check`'s `bad-group`).
    groups: "tuple[Group, ...]" = ()
    #: **Its kinds of special trial** (`Special`; the pop-out revision design's §4), in the order
    #: their shares are cumulated as each trial is drawn. Empty, none: every trial is normal and
    #: its line's `trial_kind` null. A tuple of `Special`s, no two of one kind or one structure,
    #: refused otherwise as it is built; what each names, at load (`check`'s `bad-special`).
    specials: "tuple[Special, ...]" = ()
    #: **Its reward declaration** (`Rewards`; XC-451, the reward structure design's §5): the kind of
    #: its sizes, the sizes, the default size and the rules picking among them. `None`, the
    #: animal's sizes paying `reward_correct` (`ANIMAL_DEFAULT`), today's behavior. A `Rewards`,
    #: refused otherwise as it is built; what it declares, at load (`check`'s `bad-rewards`).
    rewards: "Rewards | None" = None
    #: **Its token declaration** (`Tokens`; XC-289, the token economy design's §5 to §8): what
    #: gains and loses tokens, the maximum balance, debt, the triggers, the exchange and the look.
    #: `None`, no tokens: a `Token` or `Exchange` in its structures is refused at load. A `Tokens`,
    #: refused otherwise as it is built; what it declares, at load (`check`'s `bad-tokens`).
    tokens: "Tokens | None" = None
    # **Its declared identity** (the paradigms design §5.2; the PI, 2026-11-20 and 2026-12-02), each
    # a literal in the declaring call, so the rig and CI read it with the parser without running
    # the file. All but `home` are left out of the content hash (`declarations.IDENTITY`): what a
    # task is called, who designed it and its code are no part of what it declares.
    #: **Its permanent name** (`NAME_RULE`; §3.1): never changed, never reused; a file rename keeps
    #: it. `""`, undeclared: the task runs, recorded by its file stem.
    name: str = ""
    #: Its plain title, shown beside the name; it may change (answer 12).
    title: str = ""
    #: Who designed it, free-text names.
    designed_by: "tuple[str, ...]" = ()
    #: Its design documents, each `"<repository>:<path>"`.
    design_documents: "tuple[str, ...]" = ()
    #: **Its own code**, 100-255 (§3.2): the `TaskTypeCode` payload word of its run's `RUN_START`
    #: and each `BLOCK_START`. 0 is "not allocated" (`encode.UNALLOCATED_TASK_CODE`).
    code: int = 0
    #: **Its one home paradigm**, by name. **Part of the content hash**: the PI ruled a change of
    #: home a new version of the task (answer 13).
    home: str = ""
    #: The other paradigms it belongs to, by name, its home not among them.
    also_in: "tuple[str, ...]" = ()

    def __post_init__(self) -> None:
        if not isinstance(self.structures, dict) or not self.structures:
            raise ValueError("a task has its trial structures, by name: a dict, at least one")
        for name, structure in self.structures.items():
            if not isinstance(name, str) or not name:
                raise ValueError(f"a trial structure is named by text, not {name!r}")
            if not isinstance(structure, Trial):
                raise ValueError(f"structure {name!r} is a Trial, not {type(structure).__name__}")
        if self.default not in self.structures:
            raise ValueError(
                f"the task's default structure {self.default!r} is not one of its structures "
                f"({', '.join(self.structures)})"
            )
        if self.reaction_time is not None and not isinstance(self.reaction_time, ReactionTime):
            raise ValueError("a task's reaction_time is a ReactionTime")
        if self.choice is not None and not isinstance(self.choice, (Choice, NoChoice)):
            raise ValueError("a task's choice is a Choice, or NO_CHOICE when it offers none")
        if not isinstance(self.meanings, dict):
            raise ValueError("a task's meanings are a dict of setting names to Meanings")
        for name, meaning in self.meanings.items():
            if not isinstance(name, str) or not isinstance(meaning, Meaning):
                raise ValueError(
                    f"a task's meanings name a setting by text and give it a Meaning; {name!r} "
                    f"does not"
                )
        if not isinstance(self.needs_fixed_head, bool):
            raise ValueError("a task's needs_fixed_head is True or False")
        if self.pool is not None and not isinstance(self.pool, Pool):
            raise ValueError(f"a task's pool is a Pool, or None, not {type(self.pool).__name__}")
        if self.rewards is not None and not isinstance(self.rewards, Rewards):
            raise ValueError(
                f"a task's rewards are a Rewards(kind, sizes, default, rules), or None for the "
                f"animal's sizes paying reward_correct, not {type(self.rewards).__name__}"
            )
        if self.tokens is not None and not isinstance(self.tokens, Tokens):
            raise ValueError(
                f"a task's tokens are a Tokens(gain, loss, max_balance, debt, triggers, exchange, "
                f"look, debt_warn_trials), or None for no tokens, not "
                f"{type(self.tokens).__name__}"
            )
        if not isinstance(self.plans, dict):
            raise ValueError("a task's plans are a dict of plan names to Plans")
        for name, plan in self.plans.items():
            if not isinstance(name, str) or not name:
                raise ValueError(f"a plan is named by text, not {name!r}")
            if not isinstance(plan, Plan):
                raise ValueError(f"plan {name!r} is a Plan, not {type(plan).__name__}")
        if not isinstance(self.draws, dict):
            raise ValueError("a task's draws are a dict of setting names to Distributions")
        for name, drawn in self.draws.items():
            if not isinstance(name, str) or not name:
                raise ValueError(f"a draw names its setting by text, not {name!r}")
            if not isinstance(drawn, Distribution):
                raise ValueError(
                    f"draw {name!r} is a Distribution (Uniform, Weighted, TruncatedNormal, "
                    f"Listed or NonAging), not {type(drawn).__name__}"
                )
        if not (isinstance(self.groups, tuple)
                and all(isinstance(group, Group) for group in self.groups)):
            raise ValueError(
                f"a task's groups are a tuple of Groups, each a box's settings, not "
                f"{self.groups!r}"
            )
        if not (isinstance(self.specials, tuple)
                and all(isinstance(special, Special) for special in self.specials)):
            raise ValueError(
                f"a task's specials are a tuple of Specials, each a kind of special trial, not "
                f"{self.specials!r}"
            )
        for what in ("kind", "structure"):
            named = [getattr(special, what) for special in self.specials]
            for name in dict.fromkeys(named):
                if named.count(name) > 1:
                    raise ValueError(
                        f"two special kinds share the {what} {name!r}; each kind has its own"
                    )
        self._refuse_a_broken_identity()

    def _refuse_a_broken_identity(self) -> None:
        """**Refuse a declared identity that cannot be** (the paradigms design §5.2), as the rest
        of the task's shape is refused as it is built: values that cannot be, never limits on the
        experimenter. Each refusal one sentence naming the field."""
        rule = (f"lowercase words joined by single underscores, {NAME_MIN}-{NAME_MAX} characters, "
                f"starting with a letter")
        for what in ("name", "title", "home"):
            if not isinstance(getattr(self, what), str):
                raise ValueError(f"a task's {what} is text, not {getattr(self, what)!r}")
        for what in ("name", "home"):
            value = getattr(self, what)
            if value and _breaks_name_rule(value):
                raise ValueError(f"the task's {what} {value!r} breaks the name rule: {rule}")
        if not _text_tuple(self.also_in):
            raise ValueError(
                f"a task's also_in is a tuple of paradigm names, not {self.also_in!r}"
            )
        for entry in self.also_in:
            if _breaks_name_rule(entry):
                raise ValueError(
                    f"the task's also_in entry {entry!r} breaks the name rule: {rule}"
                )
            if self.also_in.count(entry) > 1:
                raise ValueError(f"the task's also_in names the paradigm {entry!r} twice")
        if self.home and self.home in self.also_in:
            raise ValueError(
                f"the task's home {self.home!r} is also in its also_in, which lists only the "
                f"other paradigms it belongs to"
            )
        if not (_text_tuple(self.designed_by)
                and all(entry.strip() for entry in self.designed_by)):
            raise ValueError(
                f"a task's designed_by is a tuple of names, each non-empty text, not "
                f"{self.designed_by!r}"
            )
        if not _text_tuple(self.design_documents):
            raise ValueError(
                f"a task's design_documents are a tuple of \"<repository>:<path>\" texts, not "
                f"{self.design_documents!r}"
            )
        for document in self.design_documents:
            repository, colon, path = document.partition(":")
            if not (repository and colon and path):
                raise ValueError(
                    f"the task's design document {document!r} is not "
                    f"\"<repository>:<path>\" with both parts non-empty"
                )
        if (isinstance(self.code, bool) or not isinstance(self.code, int)
                or not (self.code == 0 or 100 <= self.code <= 255)):
            raise ValueError(
                f"a task's code is a whole number from 100 to 255, or 0 when not allocated, not "
                f"{self.code!r}"
            )

    @property
    def trial(self) -> Trial:
        """The default structure: what the plain run plays, and a condition naming none."""
        return self.structures[self.default]

    @property
    def view(self) -> str:
        """The setup the task is written for: its structures' one view (`check_task` refuses
        structures that differ)."""
        return self.trial.view

    @property
    def params(self) -> "list[Param]":
        """The union of its structures' declared parameters (engine spec §3.5), the default
        structure's first, each name once: what `Session.set` validates against and a run's
        values are held to. A name two structures declare differently is refused at load
        (`check_task`); here the first declaration stands. **Then every task's own**, the
        screen between trials (`between_settings`; DISP-35, the PI, 2026-11-21) and, on a task that
        fixates, the settle before `FIXATION_ACQUIRED` (`fixation_settle_setting`), and on a task
        declaring tokens its two token settings (`token_settings`), so a console
        shows them, a run starts them and a change of them is recorded as any setting's; they are
        no part of the task's content hash (`declarations.content`), which a property is not. A
        task declaring one of their names is refused at load (`check`'s `reserved-setting`), and
        here its own declaration stands."""
        union: dict[str, Param] = {}
        for name in (self.default, *(other for other in self.structures if other != self.default)):
            for param in self.structures[name].params:
                union.setdefault(param.name, param)
        for param in between_settings(self.structures, self.default):
            union.setdefault(param.name, param)
        settle = fixation_settle_setting(self.structures)
        if settle is not None:
            union.setdefault(settle.name, settle)
        # **And a task declaring tokens, its two token settings** (`token_settings`).
        for param in token_settings(self.tokens):
            union.setdefault(param.name, param)
        return list(union.values())
