"""Fluid and session-duration accounting, and the only path from a task to the pump.

**Welfare-critical. Human review required before merge** (CLAUDE.md, S8 §7).
**S8 §5.2 and §5.2c carry the arguments** -- which PI ruling set each limit and
when, and the failures each guard was written against. They are there so that this
file is what a reviewer can hold in their head: one sentence per rule, and the
refusal messages an operator actually reads.

- `bounds.py` holds the limits and the arithmetic; this holds the state -- the day's
  running total, two clocks, a pump -- and joining them is the whole of its job.
- **Fluid has a floor, not a ceiling** (PI, 2026-09-06): no delivery is refused on
  volume, and the day's shortfall is reported at close so a person can supplement.
- **One duration limit: out of the cage to back in it**, eight hours (PI,
  2026-09-19; the figure as he corrected it on 2026-10-01). Chair time is recorded
  and bounds nothing; there is no trial cap.
  **Both ends of that interval are wall-clock times** (PI, 2026-09-20): the frame clock
  stops when the frames do, so a return read from it left the unchairing and the walk
  back outside the limit. **And every duration here is read on the wall** (P4d-2a
  spec §10, 2026-09-26): the marks are kept as the wall instants they are, restraint
  included, and the frame clock -- which a simulator counts without waiting for, so
  it outran the wall -- never enters this file. **The wall they are read on is here
  too** (`SessionClock`, P4d-2a final review): the host clock read once and carried
  forward on a steady clock that counts the time the host is asleep, since that
  arithmetic decides the interval as much as any method below does. **The session
  warns as the limit approaches** (PI,
  2026-09-20) so a block can be finished deliberately rather than cut mid-sequence --
  `approaching_limit`, at `WARN_WITHIN_DEFAULT`, which he accepted the same day as a
  starting value.
- **Either mark more than thirty minutes from now is confirmed by a person** (PI,
  2026-09-20), or amended with a reason and a name. They are clock times, so a typo
  of a few hours -- `15:45` for `18:45` -- passes every refusal there is;
  `departure_needs_confirmation`, `return_needs_confirmation` and `amend_mark` are
  the mitigation, the marks themselves refuse an unconfirmed one, and
  `CONFIRM_MARK_WITHIN` is his figure.
- **Three deployment kinds, not two** (PI, 2026-09-20): head-fixation is a property
  of the deployment rather than of being on a rig. **S8 §5.2 item 4 has the table**
  of which marks each kind requires, refuses and event-codes; the one thing to carry
  away here is that `chair_seconds` is **absent, never zero**, for a kind that takes
  no head-fixation marks.
- **`Rig` is the only route from a task's `Reward` to fluid**, so "can anything
  deliver reward without the day's accounting seeing it" is a one-file question.
  **A kiosk's two routes are here too** (the kiosk plan's Task 11; the PI's welfare
  review of 2026-12-06, items 6, 8, 10 and 12): a lane's reward through
  `Welfare.deliver_doses`, a whole number of doses times the pump's calibrated volume
  of a dose (`dose_ml`), and a manual reward, which nobody earned, through
  `Ledger.give`. Each is charged in the kiosk's `Ledger` before the pump runs, and
  attributed once identity answers who drank it (`attribute`): earned and received are
  summed from their own sides, so no dose is counted twice, per lab day (`lab_day`,
  Brussels midnight). The end of this file has it.
- A missing floor, a missing mark, an unconfigured pump, a value that is not a real
  number, or a negative magnitude all **refuse**: in each case the bad thing is
  indistinguishable from a benign one to anything that answers zero. *An instant is
  finite; a magnitude is finite and not negative* (`bounds._finite`/`_magnitude`,
  S8 §5.2c; `tests/test_welfare.py` enumerates every door).
- An **unknown** prior total does not refuse -- it leaves the shortfall `None` and
  keeps paying. A refusal to claim the day went well, not a refusal to pay.

**No millilitres-to-open-time conversion lives here**: the pump calibration has never
been measured, so `Pump` takes millilitres and P7 owns the driver. **A kiosk's doses
are turned into millilitres here** (`dose_ml`), from a calibrated volume the caller
reads from the pump's calibration record and passes in, so no file path enters this
file and nothing here guesses a dose's volume. **The out-of-cage
marks get no event code** -- PI, 2026-09-20, closing S8 open item 8: they are
operator-entered rather than measured, so a hardware timestamp would add precision to
a number that never had it, and our own log and the session directory already carry
them. A restart therefore re-asks a person for the departure time, by design.
"""

from __future__ import annotations

import math
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Protocol
from zoneinfo import ZoneInfo

from wl_xcon.actor import Actor
from wl_xcon.bounds import (
    Bounds,
    Exceeded,
    Reconciliation,
    reconcile,
    reconcile_report,
    _finite,
    _magnitude,
)

if TYPE_CHECKING:  # `sizes` imports this module; the table's types are named, never imported
    from wl_xcon.sizes import Entry, Table
    from wl_xcon.tokens import Bank

#: The daily fluid minimum a session reports its shortfall against (S8 §5.2b, as
#: corrected by the PI on 2026-09-06). Named rather than inferred, so adding a second
#: reward size cannot silently escape the day's accounting.
DAILY_FLUID = "daily_fluid"

#: The duration ceiling, in seconds. **From leaving the home cage to returning to
#: it** (PI, 2026-09-19) -- not from head-fixation, which under-counts by transport
#: and chairing, and not from the first trial. Eight hours is the institutional
#: figure; the number itself lives in a subject's bounded config and nowhere in this
#: module, so that nothing can default to it.
OUT_OF_CAGE = "out_of_cage"

#: How long before the `out_of_cage` ceiling a session starts saying so, in seconds.
#: **Thirty minutes. Accepted by the PI on 2026-09-20 as a starting value** -- his
#: ruling, not an implementer's choice, which is the difference between a number an
#: operator sees and a number somebody guessed.
#:
#: **It is still derived from no measurement of this system, and that is why it is a
#: *starting* value rather than a settled one.** No block duration has been measured
#: and nothing under `docs/measurements/` states one, so nothing here claims it clears
#: a block. S8 §5.2 item 4 carries the reasoning, what it is not claiming, and why this
#: may have a named default where the eight-hour ceiling may not.
#: `Welfare.warn_within` is where a lab sets its own.
WARN_WITHIN_DEFAULT = 1_800.0

#: How far from the current time either welfare mark may be before a **person** has to
#: say so, in seconds.
#:
#: **Thirty minutes, and it is the PI's number rather than a derived one** (PI,
#: 2026-09-20): *"if a number is input that is more than 30 min from the current time,
#: a warning should appear that the experimenter must click through to confirm."* It
#: is not a twenty-fourth of anything and nothing here computes it, so it may not be
#: re-derived from the ceiling -- a session under a shorter ceiling keeps this
#: threshold and simply has no band (see `departure_needs_confirmation`).
#:
#: **It is 1,800 and so is `WARN_WITHIN_DEFAULT`, and the two are unrelated.** Both
#: are the PI's since 2026-09-20 and they still are not the same number twice: that one
#: is a *starting* value for a line that bounds nothing and may be tuned by any lab;
#: this one is a threshold on a mark that bounds a session. Deriving either from the
#: other would make tuning a console warning quietly move a welfare guard, so they are
#: separate constants that happen to agree. S8 §5.2 item 4 carries both rulings.
#:
#: **It applies to both marks** (PI, 2026-09-20, ruling 4): the return is a clock time
#: too, and one typed hours ago moves the same interval, in the direction that makes a
#: session look shorter than it was. It was `CONFIRM_DEPARTURE_WITHIN` for the few hours
#: the departure was the only clock-time mark.
CONFIRM_MARK_WITHIN = 1_800.0


class Deployment(Enum):
    """Where the animal is for this session, and what that means it can be marked
    with. **Required, with no default.**

    A declaration rather than an inference: a rig session nobody marked and a
    cage-side one with nothing to mark are indistinguishable to anything that
    answers zero. Defaulting either way is wrong, so the session says which it is
    and `welfare` refuses what does not match (S13 §4.0).

    **Three kinds since 2026-09-20 (PI)**, because head-fixation is a property of
    the deployment and not of being on a rig. **S8 §5.2 item 4 has the table** --
    which marks each kind requires, refuses, and event-codes -- and it is there
    rather than here because a copy of it in both places is a copy that can disagree,
    which is how three of this round's four documentation defects happened.

    The one sentence that must not be re-derived from the table: **a
    chaired-but-unfixed animal *is* restrained**; what it has no marks for is
    head-fixation. So `chair_seconds` answers `None` rather than `0.00` wherever
    nothing marks restraint -- a restrained session reporting zero restraint is
    `shortfall()` answering `0` for a day nobody measured, in another costume.
    """

    #: A rig session: the animal left its home cage, was transported, chaired and
    #: head-fixed. The eight-hour clock binds it, and it must carry both marks.
    RIG_FIXED = "rig_fixed"

    #: A rig session with no head-fixation -- a chaired animal working at a screen.
    #: The eight-hour clock binds it exactly as above, and it carries the
    #: out-of-cage mark; it has no restraint marks, so it reports no restraint time.
    RIG_CHAIRED = "rig_chaired"

    #: A cage-side kiosk session (S13): the animal never left home, so there is no
    #: out-of-cage event, no head-fixation, and **no duration bound** -- which the PI
    #: chose, and which this member is how a session states rather than acquires.
    CAGE_SIDE = "cage_side"


#: The kinds where the animal left its home cage, and which the eight-hour ceiling
#: therefore binds. A tuple rather than a method on `Deployment`, so that the whole
#: three-way behaviour of this file is readable as `is` and `in` against S8 §5.2
#: item 4's table and nothing dispatches.
_OUT_OF_THE_CAGE = (Deployment.RIG_FIXED, Deployment.RIG_CHAIRED)


class Pump(Protocol):
    """Whatever turns a volume into fluid in front of the animal.

    Millilitres, because that is what the bounded config is denominated in: a unit
    conversion between the limit and the delivery hides a factor of sixty.
    """

    def deliver(self, ml: float) -> None: ...


class Card(Protocol):
    """Whatever puts an event code on a wire -- `dio.Simulated`, or a real card.

    A structural type rather than an import, for the reason `Pump` is one: this
    module has no hardware in it and `dio` is not a dependency of the welfare path.
    `Rig.card` was annotated `object` until 2026-09-20, which the entry-point
    enumeration could not classify -- an annotation naming no type is a door its
    tripwire cannot see, whatever it happens to hold today.
    """

    def emit(self, code: int) -> None: ...


@dataclass
class Simulated:
    """Records volumes; touches nothing. What a simulated session delivers into.

    Complete rather than a stub: a simulated session has no fluid, so the list of
    volumes it commanded *is* the whole truth about it.
    """

    delivered: list = field(default_factory=list)
    #: **How long it takes over a dose, if it is to take any** (the PI's item 11, 2026-12-19: the
    #: next trial waits for the pour), in seconds, and the volume of one dose it counts them by:
    #: `None`, the default, pours each volume at once. Given a pace, a volume takes its doses at it,
    #: one pour after another, on `clock`; refused without a volume of a dose, which no pace can
    #: turn a volume into time without. A simulated chair rig's pace is wl-juicer's design figure
    #: (`pour.CHAIR_DOSE_S`), never a measurement.
    pace_s_per_dose: float | None = None
    ml_per_dose: float | None = None
    clock: Callable[[], float] = time.monotonic
    _poured_at: float = field(default=-math.inf, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.pace_s_per_dose is not None and not (
                math.isfinite(self.pace_s_per_dose) and self.pace_s_per_dose > 0.0
                and self.ml_per_dose is not None and math.isfinite(self.ml_per_dose)
                and self.ml_per_dose > 0.0):
            raise ValueError(
                f"a simulated pump's pace is seconds above 0 a dose, with a volume of a dose above "
                f"0 mL, not {self.pace_s_per_dose!r} s at {self.ml_per_dose!r} mL")

    def deliver(self, ml: float) -> None:
        self.delivered.append(ml)
        if self.pace_s_per_dose is not None:
            self._poured_at = (max(self._poured_at, self.clock())
                               + ml / self.ml_per_dose * self.pace_s_per_dose)

    def pouring_s(self) -> float:
        """**Seconds of pour still owed** (item 11; `pour`): 0.0 once done, and always without a
        pace."""
        if self.pace_s_per_dose is None:
            return 0.0
        return max(0.0, self._poured_at - self.clock())


@dataclass
class Absent:
    """No pump. **Refuses, rather than quietly doing nothing.**

    `dio.Absent`'s argument with an animal on the other end: a no-op pump lets a
    session score every trial correct and dispense nothing, and the first sign is a
    weight check days later.
    """

    def deliver(self, ml: float) -> None:
        raise RuntimeError(
            "no pump is configured, so a reward cannot be delivered; a session that "
            "scores trials correct and dispenses nothing is worse than one that "
            "refuses to start. Use welfare.Simulated for a dry run"
        )

    def pouring_s(self) -> float:
        """**Refused** (item 11), as `deliver` is: nothing can be said to have poured."""
        raise RuntimeError(
            "no pump is configured, so nothing can be said to have finished pouring; use "
            "welfare.Simulated for a dry run"
        )


# --- the session's wall clock ---------------------------------------------


def steady_seconds() -> float:
    """Seconds on a steady clock that **keeps counting while the host is asleep**,
    from an arbitrary start: only the difference between two readings means anything.

    **Why not `time.monotonic()`** (P4d-2a final review I1, 2026-09-26, ledger Ruling
    11): it stops while the host sleeps. `SessionClock` carries the session's wall
    forward on this, so a clock that stopped for a suspend put the session's wall
    behind real time by the length of the suspend -- a return typed `now` recorded
    early, the interval short, and `must_stop` late, all in the unsafe direction.
    Chosen per platform, from the primary sources:

    - **Linux** (the rig): `CLOCK_BOOTTIME`, "identical to CLOCK_MONOTONIC, except
      that it also includes any time that the system is suspended" -- Linux
      man-pages 6.19, clock_getres(2), dated 2026-03-07, read at man7.org on
      2026-09-26; Linux 2.6.39 and later, and `time.CLOCK_BOOTTIME` from Python 3.7
      (Python docs, `time`, read the same day). `time.monotonic()` there is
      `CLOCK_MONOTONIC`, which does not count a suspend.
    - **macOS**: `CLOCK_MONOTONIC`, which "will continue to increment while the
      system is asleep" -- clock_gettime(3), the macOS 27.0 SDK's page, dated January
      26, 2016, read on this host on 2026-09-26. `time.monotonic()` there is
      `mach_absolute_time()` (`time.get_clock_info`), which the same page gives as
      `CLOCK_UPTIME_RAW`, which "does not increment while the system is asleep".
      Measured on this host the same day (Python 3.12): `CLOCK_MONOTONIC`'s reading
      was 111,336 s ahead of `time.monotonic()`'s, and `CLOCK_UPTIME_RAW`'s agreed
      with it to under a microsecond.
    - **Anywhere else**: `time.monotonic()`, which **is not assumed to count time
      asleep** -- whether it does there is UNVERIFIED -- so a suspend on such a host
      puts the session's wall behind by its length, the unsafe direction. No such
      host runs a session today.

    **Chosen on every reading rather than once at import**, so a test can stub the
    platform (`tests/test_welfare.py`); the cost is one attribute lookup, and this
    is read at trial boundaries, for each published frame, at each mark, since
    P4d-2b spec §4.1 once per reward and, since the lab-time build, once per code
    the card sends (`codelog.Timed`), in a trial's frames too -- the last two
    inside a trial rather than at one of its boundaries.
    """
    boottime = getattr(time, "CLOCK_BOOTTIME", None)
    if boottime is not None:
        return time.clock_gettime(boottime)
    if sys.platform == "darwin":
        return time.clock_gettime(time.CLOCK_MONOTONIC)
    return time.monotonic()


class SessionClock:
    """The wall clock one session's welfare durations are read on, in POSIX seconds.

    **Here, in the reviewed file, since the P4d-2a final review** (I5, 2026-09-26,
    ledger Ruling 12). It was `taskd.Session`'s, and it decides the out-of-cage
    interval as surely as any method of `Welfare` does: every `wall_now` those
    methods are given comes from it. `Welfare` itself still reads no clock -- the
    reading is passed in, so a test can hand it any instant -- and `taskd.Session`
    holds one of these and passes its readings on, unless a test injects a wall of
    its own.

    **Anchored, not read afresh** (Ruling 8, Task 7 fix round 1): `time.time()` as it
    read when the clock was created, carried forward on `steady_seconds()`.
    `time.time()` can be stepped mid-session, by NTP or by a person setting the host
    clock, and a backward step would shrink the out-of-cage interval by its size.
    So out-of-cage is departure to return in steady seconds, **the time the host
    spent asleep included** (I1), however the host clock moves in between.

    **The cost, stated:** a session inherits whatever offset the host clock had when
    it was created, exactly as `time.time()` would have, and an adjustment made to
    the host clock mid-session is not seen until the next session. A clock time an
    operator types is read on the host calendar (`cli._wall_clock_time`), so the two
    agree at the session's start and differ afterwards only by whatever adjustment
    the host clock has taken since -- which is why `wlx run` reads the return's `now`
    from here rather than from `time.time()`.

    A reading that is not a real number is refused where it is used: every method
    of `Welfare` that takes a `wall_now` checks it (`bounds._finite`) -- **except
    `deliver`** (P4d-2b spec §4.1). Its `wall_now` becomes `last_delivery_wall_at`, a
    display instant compared against no limit, so it is stored rather than refused
    when it is not a number: a refusal there would abort a trial the animal already
    completed over a display field.
    """

    def __init__(self) -> None:
        # Read together, once, and never again.
        self._wall = time.time()
        self._steady = steady_seconds()

    def now(self) -> float:
        """The anchor, plus the steady seconds since it was taken."""
        return self._wall + (steady_seconds() - self._steady)


@dataclass
class Welfare:
    """One subject's day, as far as this session can see it.

    Constructed per session and never shared: a stale `already_today` is a figure
    computed against yesterday (S8 §5.2b).
    """

    bounds: Bounds
    pump: Pump
    #: What another deployment already delivered today, from `prepare-session`.
    #: **`None` is a refusal, not a zero** -- an assumed zero is how a daily figure
    #: silently doubles.
    already_today: float | None
    #: Rig or cage-side. **Required, with no default**, so that every construction
    #: site states which welfare limits apply to it -- see `Deployment`.
    deployment: Deployment
    #: What this session has commanded: what was asked for, not what the animal
    #: got. A **lower bound** on the reward commands the sync box's delivered line
    #: counts, since a hand reward bypasses this software (P17) -- unless a reward
    #: was counted here but its pump call failed before it ran, since `deliver`
    #: charges before it calls the pump -- which is why it is never used alone.
    #: With a pump that does not run the animal gets less than this, which the
    #: reservoir reading checks (XC-389; the PI, 2026-10-18).
    commanded: float = 0.0
    #: The sync box's delivered-line figure, when readable: a count of reward
    #: commands, hand rewards included, which through the pump's calibration is
    #: fluid commanded, not received (the PI, 2026-10-18). `None` until one
    #: arrives. S8 open item 2 is answered (wl-sync, 2026-10-18, its §5): today
    #: nothing records the real line, since the box ships `--fake` (its §5 item
    #: 1); once it does, the record is readable live on the sync box itself and
    #: from no other host. Nothing here reads it (XC-384).
    delivered: float | None = None
    deliveries: int = 0
    #: The instant the last reward was commanded, kept once the pump returns: POSIX
    #: seconds on the session's wall, read by `Rig.reward` before `deliver` runs --
    #: so before the charge and the valve -- and stored here only after
    #: `pump.deliver` returns. Spec §4.1's word is *delivered*; this is when the
    #: reward was asked for. `None` before the first, never `0.0`, which would read
    #: as a reward paid at the epoch. **Recorded for the console's time since the
    #: last reward, and compared against nothing** (P4d-2b spec §4.1, 2026-09-26):
    #: fluid today standing still while this ages is what keeps a working, unpaid
    #: animal visible now that the console's strip no longer carries fluid session
    #: (spec §4.0). **Set once the pump returns** (Ruling 3, fix round 1) -- after
    #: `commanded` and `deliveries`, which are charged before the valve opens for
    #: their own, older reason -- so a pump that raises leaves this at its previous
    #: value while those two still count the attempt.
    last_delivery_wall_at: float | None = None
    #: The clock that bounds the session opens here: **the departure, as the wall
    #: instant it is**, in POSIX seconds. **Set through `left_cage`, never by
    #: constructing a `Welfare` around it** -- the guards live on that method.
    #: `out_of_cage_seconds` still catches a non-finite or backwards result, so a
    #: direct construction can hide only a wrong-but-ordered instant.
    #:
    #: **One field since P4d-2a (spec §10, 2026-09-26), where there were two**: the
    #: departure mapped onto the frame clock (`left_cage_at`), and its wall instant
    #: kept as the anchor a clock-time return was mapped through (this name, ruling
    #: 4). With every duration on the wall there is nothing to map. Every field below
    #: says its base in its name, so no reader of an old name silently gets the new
    #: base.
    left_cage_wall_at: float | None = None
    #: The return, as a wall instant (PI, 2026-09-20, ruling 4). `returned_at` until
    #: P4d-2a, when it held the return mapped onto the frame clock.
    returned_wall_at: float | None = None
    #: The restraint clock, as wall instants since P4d-2a -- `fixed_at` and
    #: `released_at`, in the frame base, before. Recorded, and it bounds nothing (PI,
    #: 2026-09-19). Only `Deployment.RIG_FIXED` can carry these at all.
    fixed_wall_at: float | None = None
    released_wall_at: float | None = None
    #: How close to the `out_of_cage` ceiling `approaching_limit` starts saying so,
    #: in seconds. See `WARN_WITHIN_DEFAULT` -- including why a warning threshold may
    #: have a default where the limit itself may not. Zero means never warn.
    warn_within: float = WARN_WITHIN_DEFAULT
    #: Anything a person should see in the session summary, in order.
    notes: list = field(default_factory=list)
    #: Whether `restore_fluid` has run: a resumed session's fluid comes back once.
    _fluid_restored: bool = field(default=False, repr=False)

    def __post_init__(self) -> None:
        # The three volumes this object is built around; `already_today` arrives
        # from `wl-works`. A `nan` in it turned an unmeasured day into "nothing is
        # owed" (S8 §5.2c).
        for what, value in (
            ("the day's prior fluid total", self.already_today),
            ("this session's commanded fluid", self.commanded),
            ("the delivered-line fluid figure", self.delivered),
        ):
            if value is not None:
                _magnitude(what, value)
        if DAILY_FLUID not in self.bounds.minima:
            raise Exceeded(
                f"the bounded config for subject {self.bounds.subject!r} declares no "
                f"{DAILY_FLUID!r} minimum, so a session could never say what the day "
                f"still owes; a missing floor is not a floor of zero"
            )
        _magnitude("the out-of-cage warning threshold", self.warn_within)
        declared = OUT_OF_CAGE in self.bounds.ceilings
        if self.deployment in _OUT_OF_THE_CAGE and not declared:
            raise Exceeded(
                f"the bounded config for subject {self.bounds.subject!r} has no "
                f"{OUT_OF_CAGE!r} ceiling, so a session out of the cage would be "
                f"unbounded; a missing limit is not an absent one"
            )
        if self.deployment is Deployment.CAGE_SIDE and declared:
            # A limit switched off by a flag -- what the declaration exists to
            # prevent, reached from the other side.
            raise Exceeded(
                f"the bounded config for subject {self.bounds.subject!r} states an "
                f"{OUT_OF_CAGE!r} ceiling while this session declares the animal is "
                f"at home; a session cannot both have that interval and not have it"
            )
        # **And no refusal for a threshold wider than the ceiling**, which was
        # written and removed on 2026-09-20. It would have made every short-ceiling
        # config -- `tasks/reference_bounds.py`'s deliberately implausible ten
        # minutes among them -- refuse to construct a `Welfare` at all, and a
        # placeholder limit turning `wlx run` into a hard failure is a worse outcome
        # than a warning that is on for the whole of a ten-minute session. It is also
        # not nonsense there: a session whose entire allowance is under the threshold
        # genuinely is inside it throughout. This is a warning, not a limit, so the
        # only guard it earns is the one above.

    # --- fluid ------------------------------------------------------------

    def session_total(self) -> float:
        """This session's contribution to the day, reconciled where possible.

        **Through `bounds.reconcile`, never by taking a maximum here**: which of
        the two figures a total comes from is a welfare rule, and a second copy of
        it is a second place for it to drift.
        """
        if self.delivered is None:
            return self.commanded
        return reconcile(self.commanded, self.delivered)

    def total_today(self) -> float | None:
        """The day's earlier figure from wl-works, `already_today` -- water received,
        by wl-works' rule (the PI, 2026-10-18) -- plus this session's commanded total,
        `session_total`; or `None` if nobody knows."""
        if self.already_today is None:
            return None
        return self.already_today + self.session_total()

    def shortfall(self) -> float | None:
        """How much of the day's minimum is still owed, or `None` if unknown.

        **The number a session exists to hand a person at close.** `None` means the
        day cannot be counted -- an unreachable ELN at `prepare-session` is the usual
        reason -- and is reported rather than resolved to zero, because a day nobody
        measured is not a day that went well.
        """
        return self.bounds.shortfall(DAILY_FLUID, self.total_today())

    def report(self) -> Reconciliation:
        """What the two fluid records say, for the session summary and the console."""
        return reconcile_report(self.commanded, self.delivered or 0.0)

    def reconcile(self, delivered: float) -> None:
        """Take the sync box's delivered-line figure for this session.

        A volume arriving from outside the process (S8 §5.1), so it is checked like
        one: every fluid figure a person reads is computed from it.
        """
        _magnitude("the delivered-line fluid figure", delivered)
        self.delivered = delivered

    def confirm_already_today(self, total: float, by: Actor) -> None:
        """A human supplying the day's prior total, making the day countable again.

        Recorded with its actor: a figure someone typed and one the ELN pushed are
        different kinds of evidence about the same animal.
        """
        _magnitude("the day's prior fluid total", total)
        self.already_today = total
        self.notes.append(("already_today confirmed", total, by))

    def deliver(self, entry: Entry, wall_now: float) -> float:
        """The only path from a `Reward` action to fluid.

        **No day's volume check, deliberately** (PI, 2026-09-06): there is no fluid
        ceiling. **What it pays is the trial's size table's `entry`** (`sizes.Entry`; the
        PI's item 3, 2026-12-19): its `ml`, checked again here against the maximum of the
        size it names (`Bounds.check_amount`) before anything is charged. Every amount was
        capped when the table was built, so one past its maximum here means the table is
        wrong: refused (`Exceeded`), nothing charged or given, and the run ends as a fault,
        as any exception here ends it. **Charged before the valve opens**, so a pump that
        raises after opening leaves no fluid unaccounted.

        **`wall_now` says when, and it bounds nothing** (P4d-2b spec §4.1). Spec §4.1
        names it "the wall instant of the last reward *delivered*", so it is kept as
        `last_delivery_wall_at` only once the pump returns -- **after the charge**,
        which is the older, separate rule above, so a pump that raises leaves
        `last_delivery_wall_at` at its previous value (`None` if this was the first
        delivery) while `commanded` and `deliveries` still count it. It is compared
        with no limit, so it is not refused when it is not a number: a refusal here
        would end a trial the animal completed over a display field. `Rig.reward` is
        the only caller, and passes `taskd.Session.wall_now()` -- the session's
        `SessionClock` (above), the one clock every welfare instant is read on
        (P4d-2a Ruling 8).
        """
        ref = entry.size
        ceiling = self.bounds.ceilings.get(ref)
        if ceiling is not None and ceiling.unit == DOSES:
            # **A dose count is never charged as mL** (the kiosk plan's Task 11; the PI's
            # item 12): one dose taken as a millilitre is twenty times a nominal dose.
            raise Exceeded(
                f"{ref!r} for subject {self.bounds.subject!r} is {ceiling.value} doses, a "
                f"kiosk reward, and a dose count is never charged as mL; it is charged "
                f"through deliver_doses, at the pump's calibrated volume of a dose. "
                f"Nothing was charged or given"
            )
        self.bounds.check_amount(ref, entry.ml)
        ml = entry.ml
        self.commanded += ml
        self.deliveries += 1
        self.pump.deliver(ml)
        self.last_delivery_wall_at = wall_now
        return ml

    def deliver_doses(
        self, entry: Entry, ml_per_dose: float, wall_now: float, *, dose: int, ledger: Ledger
    ) -> float:
        """**A kiosk reward: the only path from a lane's `Reward` to fluid** (the kiosk
        plan's Task 11; the PI's welfare review of 2026-12-06, items 8 and 12), as
        `deliver` is a rig's. **What it pays is the lane's trial table's `entry`**
        (`sizes.Entry`; the PI's item 5, 2026-12-19): its whole `doses`, in the unit
        `DOSES` of the size it names, and its `ml`, which is that count times
        `ml_per_dose`, the pump's calibrated volume of one dose (`dose_ml`), which the
        caller takes from the calibration record and never guesses. **Charged as the
        entry's `ml`**, worked out exactly when the table was built, never multiplied
        again here (`dose_ml(12, 0.05)` is past 0.6).

        **Refused, nothing charged or given**: a size with no ceiling, one not in doses, an
        entry with no doses (a table built with no calibration), a count that is not a whole
        number, an entry whose `ml` is not its doses at this calibration (a table built at
        another), and **a count past its own maximum** (`Bounds.check_amount`, in doses):
        every count was capped when the table was built, so one past its maximum here means
        the table is wrong.

        **Charged before the pump runs, as `deliver` charges**: first in `ledger`, as dose
        number `dose`, earned by this lane's animal (`Ledger.charged`, which refuses a
        number charged before), then here -- `commanded`, `deliveries` -- so a pump that
        raises leaves the dose charged in both. `wall_now` is the instant its lab day is
        read from, and kept as `last_delivery_wall_at` once the pump returns."""
        ref = entry.size
        ceiling = self.bounds.ceilings.get(ref)
        if ceiling is None:
            raise Exceeded(
                f"{ref!r} has no ceiling in the bounded config for subject "
                f"{self.bounds.subject!r}, so no reward of it is given; nothing was charged"
            )
        if ceiling.unit != DOSES:
            raise Exceeded(
                f"{ref!r} for subject {self.bounds.subject!r} is in {ceiling.unit!r}, and a "
                f"kiosk reward is a whole number of doses (the PI, 2026-12-06); nothing was "
                f"charged or given"
            )
        doses = entry.doses
        if doses is None:
            raise Exceeded(
                f"{ref!r} for subject {self.bounds.subject!r} came from a table built with no "
                f"dose calibration, so it holds no count of doses; nothing was charged or given"
            )
        self.bounds.check_amount(ref, doses)
        if not math.isclose(entry.ml, dose_ml(doses, ml_per_dose), rel_tol=1e-9):
            raise Exceeded(
                f"{ref!r} for subject {self.bounds.subject!r} is {doses} doses at {entry.ml!r} "
                f"mL, which is not {doses} doses at this pump's {ml_per_dose!r} mL a dose, so "
                f"its table was built at another calibration; nothing was charged or given"
            )
        ml = entry.ml
        ledger.charged(dose, self.bounds.subject, ml, wall_now, doses=doses)
        self.commanded += ml
        self.deliveries += 1
        self.pump.deliver(ml)
        self.last_delivery_wall_at = wall_now
        return ml

    # --- out of cage, and back in -----------------------------------------

    def left_cage(self, at: float, wall_now: float, confirmed: bool = False) -> None:
        """Start the clock the session is bounded by (PI, 2026-09-19).

        **At what time** (PI, 2026-09-20). `at` and `wall_now` are wall-clock instants
        in POSIX seconds -- a clock time is what an operator reads, and 9,143 seconds
        ago is not. `wall_now` is the clock the session is reading, taken beside the
        mark so the refusals below have a present to measure against.

        **Kept as the wall instant it is** (P4d-2a spec §10, 2026-09-26). Until then
        this also took the frame-derived session clock and mapped the departure onto
        it, at a *negative* instant, so that transport and chairing fell inside the
        interval. They still do -- by subtraction on the wall -- and there is no second
        base for anything to be mapped into: a simulator counts frames without waiting
        for them, and the mapping between the two bases is what broke. When the
        wl-works ELN records the departure, it will be a wall instant too.

        **This parameter was `seconds_ago` until 2026-09-20, and the change cost a
        guard the PI was shown and accepted.** S8 §5.2 item 4 has that account: what
        the ceiling refusal used to double as, why a clock time cannot be refused the
        same way, and why the computed interval is therefore printed in front of the
        operator at session start (`cli.main`) rather than only bounded.

        Refused: a cage-side deployment (it never left); either reading not being a
        real number, and the interval computed from them likewise (S8 §5.2c); a
        departure in the future; one **at or past** the ceiling, which
        is *at* because an animal out for exactly the limit has no room for a trial;
        and one more than `CONFIRM_MARK_WITHIN` ago that `confirmed` does not
        say a person acted on.

        **`confirmed` is on the mark rather than only on the caller** (PI,
        2026-09-20), and that is the CLAUDE.md rule rather than belt and braces:
        `wlx run` asks a person, but `taskd.Session.left_cage` is public, and any
        other caller -- a script, or the wl-works ELN's departure once it reaches
        this box (P4d-2a spec §10) -- would otherwise reach around the prompt
        entirely. A caller can lie to this flag; it cannot forget it.
        """
        if self.deployment is Deployment.CAGE_SIDE:
            raise Exceeded(
                f"this session declares subject {self.bounds.subject!r} is at home, "
                f"so it cannot also be recorded as leaving its cage; the declaration "
                f"and the mark disagree and neither is safe to prefer"
            )
        if self.left_cage_wall_at is not None:
            raise Exceeded(
                f"subject {self.bounds.subject!r} is already recorded as out of its "
                f"cage at {self.left_cage_wall_at}; a second mark would run two clocks "
                f"and the shorter one would silently win. A closed interval is not "
                f"re-armed either (PI, 2026-09-20): out and back is one session, so "
                f"an animal brought out again starts a new one"
            )
        _finite("the time this subject left its cage", at)
        _finite("the wall clock this session is reading", wall_now)
        # The interval is a third value computed from two checked ones, which S8
        # §5.2c names as a door no enumeration of parameters can close.
        seconds_ago = wall_now - at
        _finite("the time since this subject left its cage", seconds_ago)
        if seconds_ago < 0.0:
            raise Exceeded(
                f"subject {self.bounds.subject!r} cannot have left its cage "
                f"{-seconds_ago:.0f} seconds in the future; the departure is a "
                f"clock time, and this one is later than the clock this session is "
                f"reading. A bare time is today's date on this host -- give the "
                f"date too if the animal came out yesterday"
            )
        ceiling = self.bounds.ceilings[OUT_OF_CAGE]
        if seconds_ago >= ceiling.value:
            raise Exceeded(
                f"subject {self.bounds.subject!r} is recorded as out of its cage "
                f"{seconds_ago} {ceiling.unit} ago, against a ceiling of "
                f"{ceiling.value:.0f}; a session cannot start at or outside the "
                f"limit it is bounded by, because its first trial is already past "
                f"it. Check the date and the hour -- a departure typed a day early, "
                f"or in the wrong half of the day, lands here"
            )
        # Last, so every refusal above still speaks first: a confirmation offered
        # for something about to be refused teaches an operator that the prompt is
        # what stands between them and a run.
        self._refuse_unconfirmed(
            self.departure_needs_confirmation(at, wall_now), confirmed
        )
        self.left_cage_wall_at = at

    def restore_departure(self, at: float) -> None:
        """The departure of a session whose process stopped before its return was
        recorded, read back from that session's own `departure` row, so that its return
        can be taken under `returned_to_cage`'s rules (P4d-2b spec §6.1: an animal out of
        its cage is never forgotten because a process died).

        **Not `left_cage`, deliberately.** That refuses a departure at or past the
        ceiling, and a far one nobody confirmed: rules about *taking* a mark, which was
        taken -- and refused or confirmed -- when the row was written. A stranded animal
        is the one likeliest to be past its ceiling by now, and refusing its departure
        would leave its return impossible to record. Nothing about the mark is decided
        here; the instant is read back (`stranded.restore`).

        Refused: a cage-side session, which never left; a departure already held, since
        an interval is opened once; and an instant that is not a real number.
        """
        if self.deployment is Deployment.CAGE_SIDE:
            raise Exceeded(
                f"this session declares subject {self.bounds.subject!r} is at home, so "
                f"no departure can be restored for it"
            )
        if self.left_cage_wall_at is not None:
            raise Exceeded(
                f"subject {self.bounds.subject!r} already holds a departure, at "
                f"{self.left_cage_wall_at}, so a recorded one cannot be restored beside it; "
                f"an interval is opened once"
            )
        _finite("the recorded departure of a stranded session", at)
        self.left_cage_wall_at = at

    def restore_fluid(self, commanded: float, last_delivery_wall_at: float | None) -> None:
        """The fluid a resumed session commanded before its process stopped, read back
        from its record (XC-026 spec §4: each trial's line and each hand reward), and its
        last reward's instant (§8a item 3).

        **Restored once, and only before this process has delivered anything**, so a
        restored total is never added to one this process counted: `Session.resume`
        applies it before its first run. A trial the crash cut short has no line, so its
        reward is not in `commanded`; the shortfall, and so the supplement, errs larger,
        never smaller. Refused: an amount that is not a real, non-negative number.
        `last_delivery_wall_at` is compared against nothing (see its field), so it is
        taken as read."""
        if self._fluid_restored or self.commanded or self.deliveries:
            raise Exceeded(
                f"subject {self.bounds.subject!r}'s session fluid is restored once, before "
                f"any delivery, and this session already holds {self.commanded} mL"
            )
        _magnitude("a resumed session's commanded fluid", commanded)
        self.commanded = commanded
        self.last_delivery_wall_at = last_delivery_wall_at
        self._fluid_restored = True

    def _far_from_now(self, what: str, at: float, wall_now: float) -> str | None:
        """The one copy of "is this mark far enough from now to need a person".

        **PI, 2026-09-20**: more than thirty minutes from the current time and the
        experimenter confirms it, or amends it. It is the mitigation for the guard he
        accepted losing when the marks became clock times -- `15:45` typed for `18:45`
        is three hours early, inside the eight-hour ceiling, and no refusal will ever
        catch it (S8 §5.2 item 4).

        A string and never an exception, like `must_stop` and `approaching_limit`: a
        far mark is not wrong, it is unverified, and a caller's job is to get a
        person's act on it rather than to fail. **It moves nothing**, so the two
        public forms can be asked *before* the mark -- which is where they must be
        asked, since neither mark can be re-armed and an amendment would then have
        nowhere to go.

        A mark in the future needs no confirmation because both marks refuse one
        outright; the same is true of a departure past the ceiling, which
        `departure_needs_confirmation` takes out of the band for that reason.
        """
        _finite(f"the {what} time given for this subject", at)
        _finite("the wall clock this session is reading", wall_now)
        seconds_ago = wall_now - at
        _finite(f"the time since the {what} this subject is marked with", seconds_ago)
        if seconds_ago <= CONFIRM_MARK_WITHIN:
            return None
        # **What a person may answer, in the words the terminal and the page take**
        # (the b3a-2 plan, decision 16): a departure is confirmed or amended with a
        # reason; a return has no amendment (P4d-2a spec §3; P4d-2b spec §6.2), so a
        # corrected time is typed again. Words only: the rule above is the same for both.
        other = "amend it with a reason" if what == "departure" else "type it again"
        return (
            f"the {what} given for subject {self.bounds.subject!r} is "
            f"{seconds_ago:.0f} s before the clock this session is reading, which is "
            f"further back than the {CONFIRM_MARK_WITHIN:.0f} s a session takes "
            f"on trust (PI, 2026-09-20). Confirm it, or {other} -- an "
            f"hour typed in the wrong half of the day sits inside every limit there "
            f"is and nothing else will catch it"
        )

    def departure_needs_confirmation(self, at: float, wall_now: float) -> str | None:
        """What a person must be shown before this departure is marked, or `None`.

        **Outside the band on both sides it answers `None`**, so the two existing
        refusals stand untouched: a departure in the future and one at or past the
        ceiling are refused outright by `left_cage`, and offering to confirm either
        would teach an operator that the prompt is the only thing between them and a
        run. A cage-side session has no departure at all.

        The threshold is `CONFIRM_MARK_WITHIN` and is not derived from the
        ceiling, so a config whose ceiling is shorter than thirty minutes -- which
        `tasks/reference_bounds.py`'s ten-minute placeholder is -- simply has an empty
        band, and every departure it would ask about is refused instead.
        """
        if self.deployment is Deployment.CAGE_SIDE:
            return None
        sentence = self._far_from_now("departure", at, wall_now)
        if sentence is None:
            return None
        if wall_now - at >= self.bounds.ceilings[OUT_OF_CAGE].value:
            return None
        return sentence

    def return_needs_confirmation(self, at: float, wall_now: float) -> str | None:
        """The same question on the closing mark (PI, 2026-09-20, ruling 4).

        **The same thirty minutes**, because a return typed hours ago moves the same
        interval and in the direction that makes a session look shorter than it was;
        a far one is confirmed or typed again, since a return has no amendment. There
        is no ceiling clause here: a return is not refused for being long ago --
        `must_stop` reports the interval it produces -- so the band has one edge
        rather than two.
        """
        if self.deployment is Deployment.CAGE_SIDE:
            return None
        return self._far_from_now("return", at, wall_now)

    def _refuse_unconfirmed(self, sentence: str | None, confirmed: bool) -> None:
        """Turn "a person should see this" into "a person did", or refuse.

        **The confirmation is enforced on the marks rather than only in `wlx run`**,
        which is CLAUDE.md's rule and not caution: both marks are taken today at `wlx
        run`'s terminal and on `wlx taskd`'s page, each through `marks.py`, as the
        stand-ins until the wl-works ELN takes them (P4d-2b spec §6.0, amending P4d-2a
        spec §10), and a rule that lived only in its first caller would not have
        followed the mark to the second -- a guardrail its caller had to remember is how
        `bounds`' fluid check went a week called by nothing. A caller can lie to
        `confirmed`; it cannot forget it.
        """
        if sentence is None or confirmed:
            return
        raise Exceeded(
            f"{sentence}. It was not confirmed by anyone, so it is refused rather "
            f"than taken: a mark this far from the clock is a person's to confirm or "
            f"amend (PI, 2026-09-20), and a confirmation nobody made is worse than "
            f"no confirmation at all"
        )

    def amend_mark(
        self, what: str, original: float, amended: float, reason: str, by: Actor
    ) -> None:
        """A person changing one of the two marks before it is taken (PI, 2026-09-20).

        *"There should also be an option to update the time if necessary, but a
        reason should be given and the experimenter name logged."* Both are required
        with no default and no blank: a row saying somebody moved a clock that bounds
        a session, for no stated cause and under no name, answers none of the
        questions it would be read for months later.

        **One method for both marks** rather than one per mark, so the reason and the
        actor are required identically and there is no second copy to drift. `what`
        is the mark's name as an operator would say it -- `"departure"` or
        `"return"` -- and reaches nothing but the message and the note.

        **This records; the mark is taken afterwards.** Called first, so a refusal
        here lands before the mark rather than after it: neither mark can be re-armed,
        so an amendment refused afterwards would leave a session bounded by the value
        it was meant to replace with no way back. `original` and `amended` are
        wall-clock instants and both are checked, because this runs before `left_cage`
        or `returned_to_cage` sees either and on no other authority.

        **The durable half is the caller's**, and deliberately so: at this moment
        `taskd` has not opened the session record, and writing it here would put a
        file path in the welfare-critical file. `record.welfare_note` writes the row;
        `notes` is this object's own account of it, for the session summary.
        """
        _finite(f"the {what} time being amended", original)
        _finite(f"the amended {what} time", amended)
        if not reason.strip():
            raise Exceeded(
                f"the {what} time for subject {self.bounds.subject!r} was amended "
                f"with no reason given, so it is refused rather than recorded blank; "
                f"a row that says a welfare clock was moved and not why answers "
                f"nothing anyone will ask it"
            )
        if not by.name.strip():
            raise Exceeded(
                f"the {what} time for subject {self.bounds.subject!r} was amended "
                f"by nobody, so it is refused; the clock this session is bounded by "
                f"is not something a person changes anonymously, for the reason a "
                f"console write is refused without --as WHO"
            )
        self.notes.append(("mark amended", what, original, amended, reason, by))

    def returned_to_cage(
        self, at: float, wall_now: float, confirmed: bool = False
    ) -> None:
        """Close the interval: the animal is home, and this session is over.

        **`at` is a wall-clock instant in POSIX seconds, like the departure** (PI,
        2026-09-20, ruling 4), and **the symmetry is the point**. It was an instant on
        the session clock until then, and that clock is frame-derived: it stops when
        the frames do. So an operator who ended a session, unchaired the animal,
        walked it back and *then* marked the return recorded the animal as home at
        the instant the loop ended -- the unchairing and the walk back, minutes of an
        animal out of its cage, fell outside the eight hours. With both ends of the
        interval read from the wall, the frame clock stopping no longer matters.

        **Kept as the wall instant it is** (P4d-2a spec §10, 2026-09-26). From ruling
        4 until then it was mapped onto the frame clock through the departure's wall
        instant. A simulator counts frames without waiting for them, so the two bases
        drifted apart, and a return typed "now" landed before a head release taken on
        the frame clock and was refused. The departure, the return and both restraint
        marks are all wall instants now, so every comparison below is between two of
        them and nothing is mapped. The ELN's return, when it exists, will be a wall
        instant too.

        **Every refusal it already had is preserved**, now read against wall instants:
        nothing to close, a second return, an animal still head-fixed, a return before
        the departure. Two are new and both are the departure's: a return **in the
        future**, which is a mark nothing could have taken, and one more than
        `CONFIRM_MARK_WITHIN` ago that no person confirmed.

        **It also closes the session** (PI, 2026-09-20): out and back is one session,
        so `left_cage` refuses to re-arm. S8 §5.2 item 4 has the ruling and the
        consequence he accepted.
        """
        _finite("the time the animal went back into its cage", at)
        _finite("the wall clock this session is reading", wall_now)
        if self.deployment is Deployment.CAGE_SIDE:
            raise Exceeded(
                f"this session declares subject {self.bounds.subject!r} is at home, "
                f"so there is no interval for a return to close"
            )
        if self.left_cage_wall_at is None:
            raise Exceeded(
                f"subject {self.bounds.subject!r} is not recorded as having left its "
                f"cage, so a return closes nothing; a session marked only at the end "
                f"has no interval at all"
            )
        if self.returned_wall_at is not None:
            raise Exceeded(
                f"subject {self.bounds.subject!r} is already recorded as back in its "
                f"cage at {self.returned_wall_at}; a second return would move a closed "
                f"interval, and the shorter one would silently win"
            )
        if self.fixed_wall_at is not None and self.released_wall_at is None:
            raise Exceeded(
                f"subject {self.bounds.subject!r} is recorded as head-fixed at "
                f"{self.fixed_wall_at} and not released, so it cannot also be in its "
                f"cage; release the head first. A session is stopped with a stop, not "
                f"by recording the animal somewhere it is not"
            )
        if at > wall_now:
            raise Exceeded(
                f"subject {self.bounds.subject!r} cannot be back in its cage "
                f"{at - wall_now:.0f} seconds in the future; the return is a clock "
                f"time, and this one is later than the clock this session is reading"
            )
        if at < self.left_cage_wall_at:
            raise Exceeded(
                f"subject {self.bounds.subject!r} cannot be back in its cage at {at} "
                f"having left it at {self.left_cage_wall_at}; a negative duration is "
                f"not a duration, and an interval that runs backwards bounds nothing"
            )
        if self.released_wall_at is not None and at < self.released_wall_at:
            # **The restraint record is a cross-check, not only a record.** Both
            # marks present, both individually legal, the whole thing inside the
            # thirty-minute band so nothing prompts -- and the animal is recorded
            # home before it was let out of the chair. Found by review: a return
            # typed one second after a departure 25 minutes old, on a session fixed
            # at 60 s and released at 1,400 s, gave 1.0 s out of the cage beside
            # 1,340 s in the chair. Two wall instants since P4d-2a, so the comparison
            # is direct.
            raise Exceeded(
                f"subject {self.bounds.subject!r} cannot be back in its cage before "
                f"it was released from head-fixation at {self.released_wall_at}; the "
                f"animal was in the chair until then, so a return at {at} "
                f"records it in two places at once"
            )
        self._refuse_unconfirmed(
            self.return_needs_confirmation(at, wall_now), confirmed
        )
        self.returned_wall_at = at

    def out_of_cage_seconds(self, wall_now: float) -> float | None:
        """How long the animal has been out of its home cage.

        **Read on the wall** (P4d-2a spec §10, 2026-09-26): `wall_now` is a POSIX
        instant, and so is every mark it is compared with. Until the return, the
        interval is `wall_now` minus the departure; after it, the return minus the
        departure, whatever `wall_now` says.

        `None` -- never zero -- for a cage-side session: there is no such interval,
        and a zero reads on a console as a clock that has not started.

        **A missing mark raises rather than answering zero**, and raises on every
        call rather than only at `preflight`, because an unmarked rig session is
        indistinguishable from a cage-side one to anything that answers a number.
        `dio.Absent`'s rule, on the clock that bounds a session.

        **And it can never be shorter than the restraint it contains**: an animal
        must be out of its cage to be in the chair. `returned_to_cage` refuses the
        route review found -- a return before the release -- at the mark, where the
        operator is typing; this is the same impossibility checked where the number
        is *read*, which catches the route no mark refuses. `head_fixed` has no
        ordering check against the departure, deliberately: a console may take the
        two marks in either order, and constraining that would refuse a legal
        sequence, so a fixation marked before the departure is wrong only in the pair
        it forms.

        **Computed inline rather than through `chair_seconds`**, which is one more
        copy of two lines of subtraction than this file likes and is still the right
        call: `chair_seconds` has refusals of its own, and importing them here would
        make `preflight` on a session whose restraint clock is momentarily backwards
        raise about restraint instead of about the animal being home already
        (`test_a_session_may_not_start_with_the_animal_already_home` is exactly that
        shape). A negative restraint interval is `chair_seconds`' to refuse, and it
        never trips the comparison below.
        """
        if self.deployment is Deployment.CAGE_SIDE:
            return None
        if self.left_cage_wall_at is None:
            raise Exceeded(
                f"subject {self.bounds.subject!r} is not recorded as out of its "
                f"cage, so the session's one duration limit has no start; call "
                f"left_cage(), or declare Deployment.CAGE_SIDE if the animal "
                f"never left it. A missing mark is not an absent limit"
            )
        end = self.returned_wall_at if self.returned_wall_at is not None else wall_now
        seconds = end - self.left_cage_wall_at
        # **On the computed duration, not only on the marks**: this is the number
        # every ceiling is read against, and arithmetic on two checked values can
        # still produce an unchecked third (S8 §5.2c).
        _finite("the time out of the cage", seconds)
        if seconds < 0.0:
            # The marks are guarded, so the only way here is a wall reading before
            # the opening mark -- a `Session(wall_clock=...)` that runs backwards, or
            # a host clock set back past the departure. **A negative duration is not
            # a duration**, and it is under every ceiling there is, so answering it
            # would be a limit switched off by arithmetic.
            raise Exceeded(
                f"the clock for subject {self.bounds.subject!r} reads {seconds:.0f} "
                f"{self.bounds.ceilings[OUT_OF_CAGE].unit}: {end} is before the "
                f"animal left its cage at {self.left_cage_wall_at}. A duration that "
                f"runs backwards is under every ceiling and bounds nothing"
            )
        if self.fixed_wall_at is not None:
            end_of_restraint = (
                self.released_wall_at if self.released_wall_at is not None else wall_now
            )
            restraint = end_of_restraint - self.fixed_wall_at
            if restraint > seconds:
                raise Exceeded(
                    f"the clock for subject {self.bounds.subject!r} reads "
                    f"{seconds:.0f} "
                    f"{self.bounds.ceilings[OUT_OF_CAGE].unit} out of the cage while "
                    f"the restraint record reads {restraint:.0f} s in the chair: an "
                    f"animal must be out of its cage to be in the chair, so the "
                    f"interval cannot be shorter than the restraint it contains"
                )
        return seconds

    def preflight(self, wall_now: float) -> None:
        """What must be true before a session runs (S8 §5.2). Raises `Exceeded`.

        Called by `taskd.Session.run` before its first frame, so a missing mark is
        a refusal a person sees at the console rather than a fault mid-session.

        Three things must hold for a rig: the **out-of-cage mark** (asked of
        `out_of_cage_seconds`, so that refusal has one home), an interval still
        **open** (a session whose animal is recorded home is bounded by a number no
        trial can move), and **head-fixation for the kind that has it**.

        **Head-fixation is asked of `RIG_FIXED` only** (PI, 2026-09-20). It was a
        blanket rig requirement until then, which made a chaired-but-unfixed session
        impossible to declare and therefore impossible to run honestly. It is still
        required where the deployment says the marks exist, for the reason it always
        was: a session with neither code in the stream would carry no record of a
        restraint that happened.

        **It does not check the ceiling**, and claimed to until a review read it:
        `left_cage` refuses a mark at or past the limit and `must_stop` refuses
        during the loop. `wall_now` is passed rather than read here, so `Welfare`
        reads no clock of its own -- the session's `SessionClock`, above, is what a
        caller reads it from. It was `now`, on the frame clock, until P4d-2a (spec
        §10), and was passed rather than assumed zero then too.
        """
        self.out_of_cage_seconds(wall_now)  # for the refusal; the number is not wanted
        if self.returned_wall_at is not None:
            raise Exceeded(
                f"subject {self.bounds.subject!r} is already recorded as back in its "
                f"cage at {self.returned_wall_at}, so this session's interval is "
                f"closed and no trial can be inside it; a session cannot start with "
                f"the animal at home"
            )
        if self.deployment is Deployment.RIG_FIXED and self.fixed_wall_at is None:
            raise Exceeded(
                f"subject {self.bounds.subject!r} is not recorded as head-fixed, so "
                f"the session would carry no record of restraint; call head_fixed() "
                f"first (S8 §5.2)"
            )

    # --- restraint, which is recorded and bounds nothing ------------------

    def head_fixed(self, at: float) -> None:
        """Start the restraint clock.

        Recorded rather than bounding since 2026-09-19; `HEAD_FIXED`/`HEAD_RELEASED`
        (4128/4129) remain the durable record of restraint (S8 §5.2).

        **`at` is a wall instant in POSIX seconds** (P4d-2a spec §10, 2026-09-26),
        like the out-of-cage marks, so the restraint cross-check in
        `out_of_cage_seconds` and `returned_to_cage` compares two wall intervals. It
        was a frame-clock instant until then, and in a simulator, whose frames outrun
        the wall, that made chair time longer than out-of-cage time.

        **Refused unless the deployment says these marks exist** (PI, 2026-09-20).
        The declaration binds in both directions, as it already does for the
        out-of-cage mark: without this, `chair_seconds` answering `None` for the
        other two kinds would be *discarding* a measurement somebody took rather than
        reporting one nobody could take. A cage-side session could be recorded as
        head-fixed until this existed, and nothing anywhere disagreed.
        """
        _finite("the time the animal was head-fixed", at)
        if self.deployment is not Deployment.RIG_FIXED:
            raise Exceeded(
                f"this session declares subject {self.bounds.subject!r} is "
                f"{self.deployment.value}, which takes no head-fixation marks, so "
                f"the animal cannot be recorded as fixed; the declaration and the "
                f"mark disagree and neither is safe to prefer"
            )
        if self.fixed_wall_at is not None and self.released_wall_at is None:
            raise Exceeded(
                f"subject {self.bounds.subject!r} is already recorded as head-fixed "
                f"at {self.fixed_wall_at}; a second start would run two restraint "
                f"clocks and the shorter one would silently win"
            )
        self.fixed_wall_at = at
        self.released_wall_at = None

    def head_released(self, at: float) -> None:
        """Stop the restraint clock. **Refused where `head_fixed` is** (PI,
        2026-09-20), because the two are one record and guarding only the opening
        mark leaves the closing one reachable: `taskd.Session.head_released` strobes
        `HEAD_RELEASED`, so a console action wired straight to it would put a 4129 in
        a stream that never carried a 4128.

        **Three refusals, and the first version had only the deployment one** -- a
        `RIG_FIXED` session never fixed still accepted a release, which is the same
        4129-with-no-4128 by a second route and additionally made `chair_seconds`
        answer `0.00` for it. *Which* deployment this is, *whether* there is anything
        to release, and *when* relative to the fixation: the closing mark gets what
        `returned_to_cage` already had. `at` is a wall instant, as `head_fixed`'s is.
        """
        _finite("the time the animal was released", at)
        if self.deployment is not Deployment.RIG_FIXED:
            raise Exceeded(
                f"this session declares subject {self.bounds.subject!r} is "
                f"{self.deployment.value}, which takes no head-fixation marks, so "
                f"the animal cannot be recorded as released; a HEAD_RELEASED with no "
                f"HEAD_FIXED before it is a restraint record for restraint nothing "
                f"marked"
            )
        if self.fixed_wall_at is None:
            raise Exceeded(
                f"subject {self.bounds.subject!r} is not recorded as head-fixed, so "
                f"there is nothing to release; a release on its own strobes a "
                f"HEAD_RELEASED into a stream with no HEAD_FIXED in it, and leaves "
                f"the restraint clock reading zero rather than absent"
            )
        if at < self.fixed_wall_at:
            raise Exceeded(
                f"subject {self.bounds.subject!r} cannot have been released at {at} "
                f"having been head-fixed at {self.fixed_wall_at}; a negative duration "
                f"is not a duration, and a restraint record that runs backwards "
                f"records no restraint"
            )
        self.released_wall_at = at

    def chair_seconds(self, wall_now: float) -> float | None:
        """Head-fixation time so far, or `None` where nothing measures it.

        **`None` for `RIG_CHAIRED` and `CAGE_SIDE`, never `0.00`** (PI, 2026-09-20).
        The two have different reasons and the same answer: a cage-side animal is
        never restrained, and a chaired one *is* restrained and simply has no
        head-fixation marks. A restrained session reporting zero restraint is
        `shortfall()` answering `0` for a day nobody measured, wearing another
        costume -- a welfare quantity reported as a measured zero by something that
        measured nothing. Callers say which reason on screen (`cli.render`); this
        says only that there is no number.

        Zero *is* the answer for a `RIG_FIXED` session before head-fixation: that
        kind takes the marks, and none has been taken, so no restraint has happened
        yet. `preflight` refuses to start such a session anyway.

        **Read on the wall** (P4d-2a spec §10, 2026-09-26): `wall_now` and both
        restraint marks are POSIX instants, the base `out_of_cage_seconds` reads, so
        the two numbers a console shows side by side are two intervals on one clock.

        **Guarded on the computed interval, not only on the reading** --
        `out_of_cage_seconds`' rule, which this did not have until 2026-09-20. It
        checked `now` (the frame clock, then), which is not the quantity:
        `head_fixed(500)` then `head_released(100)` were both finite, both accepted,
        and this returned `-400.0`, which reached the wire and rendered
        `chair: -1:53:20`. It is also the whole basis on which `tests/test_welfare.py`
        exempts `fixed_wall_at` and `released_wall_at` from its entry-point
        enumeration, and that exemption named `now` while the guard was looking at it.
        """
        _finite("the wall clock this session is reading", wall_now)
        if self.deployment is not Deployment.RIG_FIXED:
            return None
        if self.fixed_wall_at is None:
            return 0.0
        end = self.released_wall_at if self.released_wall_at is not None else wall_now
        seconds = end - self.fixed_wall_at
        _finite("the time in the chair", seconds)
        if seconds < 0.0:
            # The marks are guarded, so the only way here is a field assigned
            # directly or a wall reading before the fixation -- the same two routes
            # `out_of_cage_seconds` names, and the reason both check their own
            # result as well as their inputs (S8 §5.2c).
            raise Exceeded(
                f"the restraint clock for subject {self.bounds.subject!r} reads "
                f"{seconds:.0f} s: {end} is before the animal was head-fixed at "
                f"{self.fixed_wall_at}. A duration that runs backwards is not a "
                f"shorter restraint, and it is reported as one"
            )
        return seconds

    # --- the session's own limit ------------------------------------------

    def must_stop(self, wall_now: float) -> str | None:
        """Why this session must end, or `None`. **Never about fluid.**

        Returned rather than raised: a session ending on its ceiling is the design
        working, and it has a record to close, a map to write and a summary to
        report. An exception would make the correct ending look like a fault.

        **One limit, and no trial count** (PI, 2026-09-19) -- the parameter that
        carried one is gone rather than ignored, so nothing can pass a number here
        and believe it was weighed. `None` from `out_of_cage_seconds` is a
        cage-side session; a rig session with no mark raises there instead.

        **A closed interval is a stop, not a frozen clock** -- and a stop rather
        than a refusal, because a session that must end has a record to close.

        `wall_now` is a POSIX instant (P4d-2a spec §10): the trial loop reads the
        wall once per trial boundary for this, where it read the frame clock.
        """
        if self.returned_wall_at is not None:
            return (
                f"{OUT_OF_CAGE}: subject {self.bounds.subject!r} is recorded as back "
                f"in its cage at {self.returned_wall_at}, so no further trial can be "
                f"inside the interval this session is bounded by"
            )
        seconds = self.out_of_cage_seconds(wall_now)
        if seconds is None:
            return None
        ceiling = self.bounds.ceilings[OUT_OF_CAGE]
        if seconds > ceiling.value:
            return (
                f"{OUT_OF_CAGE}: subject {self.bounds.subject!r} has been out of "
                f"its cage {seconds:.0f} {ceiling.unit} against a ceiling of "
                f"{ceiling.value:.0f}"
            )
        return None

    def approaching_limit(self, wall_now: float) -> str | None:
        """How little of the out-of-cage interval is left, once it is worth saying.

        **PI, 2026-09-20: warn as the eight-hour limit approaches**, so an operator
        can finish a block deliberately rather than have a session cut mid-sequence.
        The console showed the clock and nothing drew attention as it ran out, which
        made the limit arrive as an interruption instead of as a deadline.

        A string like `must_stop`, and never an exception, for the same reason: this
        is the design working. It is `None` for a cage-side session (no bound to
        approach), `None` while more than `warn_within` is left, and `None` again
        once the limit is past -- there `must_stop` speaks, and a warning beside a
        stop would read as though a choice were still open. `warn_within` of zero
        therefore never warns, which is how the warning is switched off.

        **And `None` once the return is recorded** (P4d-2a final review I2,
        2026-09-26). The interval is closed and the animal is home, so there is
        nothing left to bring back. This read the closed interval against the
        threshold until then, and a return made inside the band left "start bringing
        the animal back" on the closed frame -- the last one a console keeps. Past
        the ceiling, the stop reason and the closed interval itself carry the fact.

        **This bounds nothing**, which is why `warn_within` may have a default at all
        (`WARN_WITHIN_DEFAULT`): whatever it is set to, the session ends at the same
        instant. `wall_now` is a POSIX instant, as `must_stop`'s is.
        """
        if self.returned_wall_at is not None:
            return None
        seconds = self.out_of_cage_seconds(wall_now)
        if seconds is None:
            return None
        ceiling = self.bounds.ceilings[OUT_OF_CAGE]
        # Two guarded, non-negative, finite values, so the difference is finite too;
        # checked anyway because §5.2c's standing lesson is that a computed third
        # value is a door, and this one is read against a threshold.
        remaining = ceiling.value - seconds
        _finite("the time left out of the cage", remaining)
        if remaining <= 0.0 or remaining > self.warn_within:
            return None
        return (
            f"{OUT_OF_CAGE}: subject {self.bounds.subject!r} has {remaining:.0f} "
            f"{ceiling.unit} left of its {ceiling.value:.0f} {ceiling.unit} out of "
            f"the cage; finish the block and start bringing the animal back"
        )


@dataclass
class Rig:
    """A trial's outbound I/O: the card, and the only path to the pump.

    What a task's `Mark` and `Reward` actions actually reach (`run.Effects`). It
    lives here rather than beside the loop so the whole route from a task's
    declaration to fluid is readable in one file.

    **Nothing is swallowed.** There is no fluid ceiling (PI, 2026-09-06), so the
    only ways `deliver` fails are a pump that will not answer and a wrong size table
    (an amount past its maximum, or a name not in it, refused above) -- a broken rig,
    not the design working, and absorbing it would produce a session of correct trials
    nobody was paid for. An earlier version caught a ceiling here and stopped at the
    next trial boundary; the shape was right and the premise was not, and a
    *stopping* condition arriving mid-trial still belongs here rather than raising
    out of the frame loop.

    **`wall_clock` is `taskd.Session.wall_now`, and nothing else** -- the session's
    `SessionClock` above, or the wall a test injected -- read once per reward so
    `Welfare.deliver` can record the instant the reward was commanded, kept once the
    pump returns (P4d-2b spec §4.1): one clock read and one float store on the
    trial's path, per reward and never per frame. **The one
    anchored clock, not a second one** (P4d-2a Ruling 8): the reward's instant is on
    the base the departure, the return and every published frame are. Required, with
    no default: a default of `time.time` would be that second clock -- off the anchor
    by any step of the host clock since the session began, and off an injected wall
    entirely.

    **This closes a reference cycle** (Ruling 4, fix round 1): `taskd.Session` holds
    this `Rig` (`self.rig`), and this `Rig` holds `wall_clock`, a bound method whose
    `__self__` is that same `Session`. `Session` -> `rig` -> `wall_clock` -> `Session`
    is a cycle no refcount alone collects; only Python's cyclic collector frees a
    finished session's chain. **`wlx taskd` holds many sessions a day** (P4d-2b b3a), so
    it collects once as each session closes -- between sessions, never during a run
    (`service.Service._end`). `wlx run` holds one per process, freed at exit. Managing
    the collector during a run, CLAUDE.md's hot-path rule, is open for both
    (docs/backlog.md, XC-047).
    """

    card: Card
    welfare: Welfare
    wall_clock: Callable[[], float]
    #: **The trial's size table** (`sizes.Table`; the PI's item 4, 2026-12-19), set by the
    #: session at each trial's boundary, before the trial starts; `None` until one is.
    table: Table | None = None
    #: **What this trial paid**, `(entry, at)` once per reward its charge returned from, `at`
    #: the wall instant it was asked at: one tuple per reward, never per frame. Cleared by the
    #: session as each trial starts.
    paid: list[tuple[Entry, float]] = field(default_factory=list)
    #: **The run's token bank** (`tokens.Bank`; the token design's §5), set by the session as a run
    #: of a task declaring tokens starts; `None` otherwise, and once the run has ended.
    bank: Bank | None = None

    def mark(self, code: int) -> None:
        self.card.emit(code)

    def token(self, count: int, frame: int, name: str | None = None) -> None:
        """**A `Token`'s count, passed to the run's bank** (the token design's §5 and §7; the reward
        structure plan's Task 15), on `frame`, the frame its edge is taken, its row's reason
        `action:<name>`, the `Token`'s name (the plan's Task 16): bookkeeping, **no fluid** --
        nothing is charged or given here, and what tokens pay is the exchange's (`exchange`). With
        no bank open it is refused, never dropped."""
        if self.bank is None:
            raise RuntimeError(f"a task commanded {count} tokens on frame {frame}, and no run's token "
                               f"bank is open to keep them; nothing was kept")
        self.bank.change(count, frame, "action" if name is None else f"action:{name}")

    def exchange(self, balance: int) -> Entry:
        """**Pay a token exchange at `balance` from the trial's size table** (the token design's §6,
        item T1; the reward structure plan's Task 16): the table's exchange entry for that balance
        (`sizes.Table.exchange`, built at the trial's boundary, capped at its size's maximum and in
        whole doses), checked and charged by `Welfare.deliver` exactly as a reward is, and kept in
        `paid`, so the trial's line counts it. **A balance the table holds no entry for, or no table,
        is refused** (`Exceeded`), nothing charged or given. The bank's row is the caller's, written
        first (`exchange.exchange`)."""
        held = self.table
        if held is None:
            raise Exceeded(f"an exchange of {balance!r} tokens is refused: no trial's size table is "
                           f"in force, so it pays nothing; nothing was charged or given")
        entry = (None if isinstance(balance, bool) or not isinstance(balance, int)
                 else held.exchange.get(balance))
        if entry is None:
            raise Exceeded(f"a balance of {balance!r} tokens has no exchange entry in this trial's "
                           f"table, so it pays nothing; nothing was charged or given")
        at = self.wall_clock()
        self.welfare.deliver(entry, wall_now=at)
        self.paid.append((entry, at))
        return entry

    def reward(self, ref: str, table: Table | None = None) -> Entry:
        """**Pay `ref` from the trial's size table** (the PI's item 4): `table`, else the
        trial's (`self.table`). The entry the name resolves to -- the rule's pick where `ref`
        is the task's default size -- is what `Welfare.deliver` checks and charges. **A name
        not in the table, or no table at all, is refused** (`Exceeded`), nothing charged."""
        held = self.table if table is None else table
        if held is None:
            raise Exceeded(f"{ref!r} is refused: no trial's size table is in force, so it pays "
                           f"nothing; nothing was charged or given")
        try:
            entry = held.entry(ref)
        except KeyError:
            raise Exceeded(f"{ref!r} is no size in this trial's table, so it pays nothing; "
                           f"nothing was charged or given") from None
        at = self.wall_clock()
        self.welfare.deliver(entry, wall_now=at)
        self.paid.append((entry, at))
        return entry


# --- the kiosk: a dose's volume, who earned it and who drank it -------------
#
# The kiosk plan's Task 11 (docs/superpowers/plans/2026-12-06-kiosk-several-animals.md),
# after the PI's welfare review of 2026-12-06, asked in the UI: item 8 (each dose's
# `earned_by`, `received_by` and `basis`, daily figures reset at the lab day, no dose
# counted twice), item 10 (staff-asserted identity credits doses, recorded with who
# asserted it), item 6 as he changed it (a manual reward is charged to the animal seen
# drinking it, or given and recorded unattributed) and item 12 (a kiosk reward is a
# whole number of doses). The design's §5.4a and §5.5 carry the arguments.

#: **A kiosk reward's unit** (the PI, 2026-12-06, item 12): a whole number of doses,
#: each the pump's calibrated volume, which `dose_ml` turns into mL and nothing guesses.
DOSES = "doses"

#: **The lab day's zone** (the kiosk plan's Call 7): local midnight in Brussels, wl.works'
#: own rule (its plan 16 spec §4.3, read at wl-works `5d974d84`, 2026-12-06), so a day is
#: 23 or 25 hours at a clock change, never every 24 h. Here because the daily figures
#: reset on it; `kiosk.LAB_ZONE` is this one.
LAB_ZONE = ZoneInfo("Europe/Brussels")

#: **Who saw a drinker**: identity's sources (`identity.SOURCES`), named here so this
#: module imports no apparatus; a test holds the two equal.
SOURCES = ("camera", "staff_asserted")

#: **A dose's basis** (the design §5.5; the PI's items 6 and 8): received by the animal
#: seen drinking it; received by its earner because nobody was seen; or, for a dose
#: nobody earned -- a manual reward -- that nobody was seen drinking, received by no one.
SEEN_DRINKING = "seen_drinking"
CREDITED_TO_EARNER = "credited_to_earner"
UNATTRIBUTED = "unattributed"
BASES = (SEEN_DRINKING, CREDITED_TO_EARNER, UNATTRIBUTED)


def lab_day(wall: float) -> str:
    """The lab day `wall` (POSIX seconds) falls on: its date in `LAB_ZONE`,
    `YYYY-MM-DD`. A dose belongs to the day it was charged (the kiosk plan's Call 7)."""
    _finite("the wall instant a lab day is read from", wall)
    return datetime.fromtimestamp(wall, LAB_ZONE).date().isoformat()


def _whole(what: str, value: float) -> None:
    """A count entering the welfare path: a magnitude, and a whole number."""
    _magnitude(what, value)
    if isinstance(value, bool) or not float(value).is_integer():
        raise Exceeded(
            f"{what} is {value!r}, and a count of doses is a whole number; a part of a "
            f"dose is not a volume the pump can give"
        )


def _number(what: str, value: float) -> int:
    """A dose's number: a real, whole number from 1."""
    _whole(what, value)
    if value < 1:
        raise Exceeded(f"{what} is {value!r}; doses are numbered from 1")
    return int(value)


def dose_ml(doses: float, ml_per_dose: float) -> float:
    """**The volume of `doses` doses, in mL** (the PI's item 12): the whole number
    `doses` times `ml_per_dose`, the pump's calibrated volume of one dose (revolutions
    per dose times the calibrated volume of a revolution, the design §5.4a), from its
    calibration record. Refused: a count that is not a whole number from 0, and a
    calibrated volume that is not a real number above 0 -- a dose of no volume would
    make every figure of the day read as nothing given."""
    _whole("a reward's count of doses", doses)
    _magnitude("the calibrated volume of a dose", ml_per_dose)
    if ml_per_dose <= 0.0:
        raise Exceeded(
            f"the calibrated volume of a dose is {ml_per_dose!r} mL, and a dose of no "
            f"volume is a calibration nobody measured; nothing is converted"
        )
    return int(doses) * ml_per_dose


@dataclass(frozen=True, slots=True)
class Attribution:
    """**Who earned dose number `dose`, and who drank it** (the design §5.5; the PI's
    item 8): `earned_by`, the animal whose trial earned it, or `None` for a manual
    reward, which nobody earned; `received_by`, the animal that drank it, or `None`;
    `basis`, `SEEN_DRINKING`, `CREDITED_TO_EARNER` or `UNATTRIBUTED`; and how the
    animal it names was known: `identity_source`, one of `SOURCES` (`None` for an
    unattributed dose), and `asserted_by`, who asserted it, for `staff_asserted` and
    only then (item 10). **Refuses a record that contradicts itself**, so a dose's two
    sides can be summed without a second reading of what each means."""

    dose: int
    earned_by: str | None
    received_by: str | None
    basis: str
    identity_source: str | None
    asserted_by: Actor | None

    def __post_init__(self) -> None:
        _number("a dose's number", self.dose)
        for what, animal in (("earned_by", self.earned_by), ("received_by", self.received_by)):
            if animal is not None and not (isinstance(animal, str) and animal):
                raise Exceeded(f"a dose's {what} is an animal ID or nobody, not {animal!r}")
        why = None
        if self.basis == SEEN_DRINKING:
            if self.received_by is None:
                why = "a dose seen drunk names the animal seen drinking it"
        elif self.basis == CREDITED_TO_EARNER:
            if self.earned_by is None or self.received_by != self.earned_by:
                why = "a dose credited to its earner is received by the animal that earned it"
        elif self.basis == UNATTRIBUTED:
            if self.earned_by is not None or self.received_by is not None:
                why = ("only a dose nobody earned is unattributed, and it is received by no "
                       "one: an earned dose nobody was seen drinking is credited to its earner")
            elif self.identity_source is not None or self.asserted_by is not None:
                why = "an unattributed dose names no source, since nobody was named"
        else:
            why = f"a dose's basis is one of {BASES}, not {self.basis!r}"
        if why is None and self.basis != UNATTRIBUTED:
            if self.identity_source not in SOURCES:
                why = f"a dose's identity_source is one of {SOURCES}, not {self.identity_source!r}"
            elif (self.identity_source == "staff_asserted") != (self.asserted_by is not None):
                why = "a staff assertion names who asserted it, and only a staff assertion does"
        if why is not None:
            raise Exceeded(f"dose {self.dose}'s attribution is refused: {why}")


def attribute(
    dose: int,
    earner: tuple[str, str, Actor | None] | None,
    drinker: tuple[str, str, Actor | None] | None,
) -> Attribution:
    """**Dose `dose`'s attribution** (the design §5.5; the PI's items 6, 8 and 10).
    `earner` is the trial's binding -- `(animal, source, asserted_by)` -- or `None` for
    a manual reward; `drinker` is the animal seen drinking it, by the camera or by a
    staff assertion, in the same form, or `None` for nobody. **The animal seen drinking
    receives it**; nobody seen, **the earner is credited it**, with the binding's own
    source; nobody earned it and nobody was seen, **it is unattributed**. Tuples rather
    than `identity` types, so this module imports no apparatus."""
    earned_by = None if earner is None else earner[0]
    if drinker is not None:
        animal, source, by = drinker
        return Attribution(dose, earned_by, animal, SEEN_DRINKING, source, by)
    if earner is None:
        return Attribution(dose, None, None, UNATTRIBUTED, None, None)
    animal, source, by = earner
    return Attribution(dose, animal, animal, CREDITED_TO_EARNER, source, by)


def manual_cap(
    ref: str, doses: float, seen: str | None, lanes: Mapping[str, Welfare]
) -> tuple[float, str]:
    """**A kiosk manual press's cap, in doses, and whose limit it is** (the PI,
    2026-12-06, asked in the UI: "Animal's reward limit"). A press of `doses` can never
    exceed the per-trial reward limit of the animal `seen` at the spout -- its lane's
    `ref` ceiling's maximum, in doses, the limit no console may set a trial's reward
    past (`Ceiling`), as a rig's manual reward is one delivery of `ref` within its
    ceiling (`taskd.MANUAL_REWARD_ENTRY`). **Nobody seen, the camera unable to tell
    which animal (`seen` `None`), or an animal seen with no such limit**: the smallest
    such limit among the kiosk's `lanes` (each lane's `Welfare`, by animal). A lane
    whose `ref` is absent or not in doses has none.

    **Refused** (`Exceeded`), nothing given: no lane holding a limit, and a press past
    its cap -- never trimmed to it."""
    _whole("a manual press's count of doses", doses)
    limits: dict[str, float] = {}
    for animal, held in lanes.items():
        ceiling = held.bounds.ceilings.get(ref)
        if ceiling is not None and ceiling.unit == DOSES:
            limits[animal] = ceiling.maximum
    if seen in limits:
        whose = seen
    elif limits:
        whose = min(limits, key=lambda animal: (limits[animal], animal))
    else:
        raise Exceeded(
            f"no lane of this kiosk has a {ref!r} ceiling in doses, so no animal's "
            f"per-trial reward limit caps a manual press; nothing was given"
        )
    cap = limits[whose]
    if doses > cap:
        raise Exceeded(
            f"a manual press of {doses:g} doses is past {whose}'s per-trial reward limit of "
            f"{cap:g} doses ({ref!r}'s maximum), and a press is never trimmed; nothing was "
            f"given"
        )
    return cap, whose


@dataclass(frozen=True, slots=True)
class DayFigures:
    """**One animal's water on one lab day** (the design §5.5): received while seen
    drinking, received as credited to it as the earner, earned, and its floor beside
    them (`None` for an animal with no lane, whose bounds were never read). **Tracked,
    not enforced**: the PI chose track only, so no limit reads these."""

    received_seen_ml: float
    received_credited_ml: float
    earned_ml: float
    floor_ml: float | None
    #: **What it drank of doses the pump raised on** (the PI, 2026-12-11, asked in the UI:
    #: "Don't count it"): charged and recorded, never received water, so in neither received
    #: figure; listed apart here.
    pump_raised_ml: float = 0.0


@dataclass(frozen=True, slots=True)
class _Charge:
    earned_by: str | None
    ml: float
    doses: int
    day: str


class Ledger:
    """**A kiosk session's doses, each counted once** (the design §5.5; the PI's item 8).

    A dose is **charged** -- its number, who earned it (`None` for a manual reward),
    its volume and the wall instant whose lab day it belongs to -- before the pump runs
    (`charged`; `Welfare.deliver_doses`, `give`), and **attributed** once identity
    answers who drank it (`attributed`). **Earned water is summed from the charges
    alone, received water from the attributions alone**, so a dose drunk by another
    animal is earned by one and received by the other and counted once in every total;
    a number charged twice, or attributed twice, before its charge, or to another
    earner than it was charged to, is refused. **A day is the lab day the dose was
    charged on** (`lab_day`), whenever it is attributed. In memory: the kiosk's dose
    rows on disk are the kiosk plan's Task 15's."""

    def __init__(self) -> None:
        self._charges: dict[int, _Charge] = {}
        self._attributions: dict[int, Attribution] = {}
        self._floors: dict[str, float] = {}
        #: The doses the pump raised on (`pump_raised`).
        self._raised: set[int] = set()

    def charged(self, dose: int, animal: str | None, ml: float, wall: float, *,
                doses: float) -> None:
        """Dose number `dose`, `doses` doses of `ml` mL in all, earned by `animal` (or by
        nobody), charged at `wall`. Refused: a number charged already, and any figure
        that is not a real one."""
        number = _number("a dose's number", dose)
        _magnitude("a dose's volume", ml)
        _whole("a dose's count of doses", doses)
        day = lab_day(wall)
        if number in self._charges:
            raise Exceeded(
                f"dose {number} is charged already, and a dose is charged once; nothing was "
                f"charged again"
            )
        self._charges[number] = _Charge(animal, ml, int(doses), day)

    def give(self, dose: int, doses: float, ml_per_dose: float, wall: float,
             pump: Pump, *, cap: float) -> float:
        """**A dose nobody earned -- a kiosk's manual reward -- to the pump** (the PI's
        item 6 as he changed it): `doses` doses at `ml_per_dose`, charged here as dose
        number `dose`, earned by nobody, before `pump` runs, as `Welfare.deliver_doses`
        charges a lane's. Whoever is seen drinking it receives it (`attributed`); nobody
        seen, it is unattributed, in no animal's figures.

        **Held to `cap`** (the PI, 2026-12-06, asked in the UI: "Animal's reward
        limit"), the press's cap in doses (`manual_cap`), required so no caller gives a
        press uncapped: a press past it is refused before anything is charged or
        pumped, never trimmed to it."""
        _magnitude("a manual press's cap", cap)
        ml = dose_ml(doses, ml_per_dose)
        if doses > cap:
            raise Exceeded(
                f"a manual press of {doses:g} doses is past its cap of {cap:g} doses, and "
                f"a press is never trimmed; nothing was charged or given"
            )
        self.charged(dose, None, ml, wall, doses=doses)
        pump.deliver(ml)
        return ml

    def attributed(self, attribution: Attribution) -> None:
        """Who drank a charged dose. Refused: a dose not charged, one attributed
        already, and an attribution naming another earner than the charge."""
        dose = attribution.dose
        charge = self._charges.get(dose)
        if charge is None:
            raise Exceeded(f"dose {dose} is attributed only once it is charged, and it is not")
        if dose in self._attributions:
            raise Exceeded(
                f"dose {dose} is attributed already, and a dose is counted once; its "
                f"attribution stands"
            )
        if attribution.earned_by != charge.earned_by:
            raise Exceeded(
                f"dose {dose} was charged as earned by {charge.earned_by}, before the pump "
                f"ran, and an attribution saying {attribution.earned_by} cannot move who "
                f"earned it"
            )
        self._attributions[dose] = attribution

    def pump_raised(self, dose: int) -> None:
        """**The pump raised giving charged dose `dose`** (the PI, 2026-12-11, asked in the
        UI: "Don't count it"): it stays charged, earned and commanded, and is never received
        water -- `day` lists it apart. Refused: a dose not charged."""
        if dose not in self._charges:
            raise Exceeded(f"dose {dose} is marked as the pump's only once it is charged, and "
                           f"it is not")
        self._raised.add(dose)

    def floor(self, animal: str, ml: float) -> None:
        """`animal`'s daily floor, in mL, set as its lane opens, shown beside its figures."""
        _magnitude(f"{animal}'s daily floor", ml)
        self._floors[animal] = ml

    def pending(self) -> tuple[int, ...]:
        """The doses charged and not yet attributed, by number."""
        return tuple(dose for dose in self._charges if dose not in self._attributions)

    def attributions(self) -> tuple[Attribution, ...]:
        return tuple(self._attributions.values())

    def unattributed(self) -> tuple[Attribution, ...]:
        """**The doses received by no one** (the PI's item 6), for the staff view to list
        and someone to assign."""
        return tuple(a for a in self._attributions.values() if a.basis == UNATTRIBUTED)

    def charged_ml(self) -> float:
        """Every dose charged, in mL: the pump's commanded total."""
        return sum(charge.ml for charge in self._charges.values())

    def day(self, animal: str, lab_day: str) -> DayFigures:
        """**`animal`'s figures for `lab_day`**: received, from the attributions alone,
        while seen and as credited; earned, from the charges alone; and its floor. **A dose
        the pump raised on is in neither received figure**, but apart, as `pump_raised_ml`
        (the PI, 2026-12-11, asked in the UI: "Don't count it")."""
        seen = credited = earned = raised = 0.0
        for dose, charge in self._charges.items():
            if charge.day != lab_day:
                continue
            if charge.earned_by == animal:
                earned += charge.ml
            attribution = self._attributions.get(dose)
            if attribution is None or attribution.received_by != animal:
                continue
            if dose in self._raised:
                raised += charge.ml
            elif attribution.basis == SEEN_DRINKING:
                seen += charge.ml
            else:
                credited += charge.ml
        return DayFigures(seen, credited, earned, self._floors.get(animal), raised)
