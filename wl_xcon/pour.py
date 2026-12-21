"""**The next trial waits for the pour** (the reward structure's §12; the PI's item 11, approved
2026-12-19). Welfare-critical (`docs/design/architecture.md`): proposed for the welfare list whole,
added to it at the build's merge (its plan's Task 20, the controller's ruling F11), with the hold,
its bound, its margin and the pause past the bound all here, so no helper they call is off the list.
Its callers are thin and off the list (the plan's Call 6): `taskd.Session._await_pour` on a rig,
`kiosk.Kiosk._room` on the kiosk.

**No trial starts until the pump has finished pouring every reward commanded so far**: the delay,
then every dose. A reward still pouring when the next trial's fixation point appears is part of that
trial's stimulus, and with an empty queue at every start the 15-dose count (§10) is one trial's alone.

**A pump says what it still owes** (`pouring_s()`, seconds, 0.0 once done): `welfare.Simulated` at
once unless given a pace, `welfare.Absent` refuses, `bridge.Pump` by the bridge's own design count of
what wl-juicer was sent (protocol 1; the pump's witness line, XC-746, will say it from the pump).
**A pump that does not finish is a fault, never a wait forever**: the wait has a bound, the doses'
design time plus the delay plus `MARGIN_S` (`bound_s`). Past it nothing more is commanded, and the
caller is told item 11's sentence (`NotPoured`), which pauses its session (`hold`) or its kiosk.

**No figure here is a measurement** (CLAUDE.md: "No timing claim without a measurement"). The
chair rig's pace of a dose is wl-juicer's design figure. **Two dose-time figures are in use, neither
measured** (the final review's M-3; XC-806 measures both): the chair rig's, `0.052 + 0.300 N` s here
(`DOSE_BASE_S`, `DOSE_REVOLUTION_S`, from wl-juicer's fiber-interface draft), which the simulated
chair pump's pace and `MARGIN_S` use; and the kiosk's, `0.05 + 0.2 N` s in `bridge.Pump.calibrated`
(from wl-juicer's kiosk note §4), which the kiosk's pump reports as its pace and its wait
(`still_owed_bound_s`) uses. The margin is an
engineering default, unmeasured, proposed by the build and **awaiting the PI's approval** (the
plan's Task 19, item 11). The wait's real length is a measurement still to make (XC-806).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from wl_xcon.sizes import MOST_DOSES

#: **The chair rig's dose, by wl-juicer's design** (its `docs/fiber-interface-draft.md`, "For the chair
#: rig: who paces", read at wl-juicer `d0b9144`, 2026-12-19): wl-xcon paces a dose at
#: `0.052 + 0.300 N` s, N the box's revolutions per dose -- 352 ms at one revolution, against the
#: draft's bound of 349.2 ms. A design figure, unmeasured here.
DOSE_BASE_S = 0.052
DOSE_REVOLUTION_S = 0.300
#: The slowest preset that table gives: four revolutions a dose, 1.252 s.
SLOWEST_REVOLUTIONS = 4
#: One dose at one revolution, 0.352 s: the pace a simulated chair rig's pump is given
#: (`welfare.Simulated`'s `pace_s_per_dose`).
CHAIR_DOSE_S = DOSE_BASE_S + DOSE_REVOLUTION_S

#: **The wait's margin, past the doses' design time and the delay**, in seconds: 15 doses (a full
#: queue, `sizes.MOST_DOSES`) at the slowest preset, 18.78 s. **An engineering default, unmeasured**,
#: proposed by the build and awaiting the PI's approval (the plan's Task 19, item 11). Why this
#: figure: with no dose count -- a chair rig in mL on the Python loop -- the bound is the margin alone
#: (the controller's ruling F14), and this one never takes for a fault a pump still pouring the most
#: one reward may be. A long margin costs only how soon a stalled pump is told: nothing is commanded
#: while the wait lasts.
MARGIN_S = MOST_DOSES * (DOSE_BASE_S + DOSE_REVOLUTION_S * SLOWEST_REVOLUTIONS)


@dataclass(frozen=True)
class Poured:
    """The pump has finished: `waited_s`, how long the wait took (0.0 for a pump already done)."""

    waited_s: float


@dataclass(frozen=True)
class NotPoured:
    """The pump has not finished within the bound: item 11's `sentence`. Nothing was commanded."""

    sentence: str


def unfinished(bound: float) -> str:
    """**Item 11's sentence** for a wait past `bound` seconds."""
    return (f"the pump has not finished the last reward after {round(bound, 2):g} s; nothing more "
            f"is commanded until it has")


def bound_s(doses: int | None, dose_s: float, delay_s: float, rewards: int = 1) -> float:
    """**How long the wait may last** (item 11): `doses` at `dose_s` each, their design time, plus
    `delay_s`, plus `MARGIN_S`. **With no dose count** (`None`: a chair rig in mL on the Python loop,
    the plan's Call 3) the design time is 0, so the bound is the delay plus the margin (the
    controller's ruling F14) **for each of the `rewards` owed** (the final review's M-2): the margin
    covers one reward of the most doses at the slowest preset, so several owed at once would
    otherwise be taken for a stalled pump. A count that is not a whole number from 0, or from 1 for
    `rewards`, or a time that is not real and 0 or more, is refused (`ValueError`)."""
    if doses is not None and (isinstance(doses, bool) or not isinstance(doses, int) or doses < 0):
        raise ValueError(f"a pour's doses are a whole number from 0, or none, not {doses!r}")
    if isinstance(rewards, bool) or not isinstance(rewards, int) or rewards < 1:
        raise ValueError(f"the rewards owed are a whole number from 1, not {rewards!r}")
    for what, value in (("a dose's time", dose_s), ("a pour's delay", delay_s)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not (
                math.isfinite(value) and value >= 0.0):
            raise ValueError(f"{what} is real seconds, 0 or more, not {value!r}")
    if doses is None:
        return float(delay_s) + MARGIN_S * rewards
    return doses * float(dose_s) + float(delay_s) + MARGIN_S


def pace(pump: object) -> float:
    """**The pump's own time for one dose**, in seconds (`pace_s_per_dose`), or 0.0 for a pump that
    gives none."""
    given = getattr(pump, "pace_s_per_dose", None)
    return 0.0 if given is None else float(given)


def owed_bound_s(entries: Iterable, pump: object) -> float:
    """**The bound for the rewards `entries` commanded** (`sizes.Entry`, each paid since the last
    trial started, a hand reward among them): their doses at the pump's pace, and their delays one
    after another, plus `MARGIN_S`; with any entry in mL, no dose count (ruling F14), and the margin
    once for each reward owed (the final review's M-2)."""
    doses: int | None = 0
    delay = 0.0
    count = 0
    for entry in entries:
        if doses is not None:
            doses = None if entry.doses is None else doses + entry.doses
        delay += entry.delay_s
        count += 1
    return bound_s(doses, pace(pump), delay, max(count, 1))


def still_owed_bound_s(pump: object) -> float:
    """**The bound for what `pump` still owes now** (the kiosk; the controller's ruling F13): the doses
    left, by the pump's own pace, at that pace, plus `MARGIN_S`; with no pace, no dose count."""
    each = pace(pump)
    doses = math.ceil(pouring(pump) / each) if each > 0.0 else None
    return bound_s(doses, each, 0.0)


def pouring(pump: object) -> float:
    """**Seconds of pour `pump` still owes** (its `pouring_s()`), 0.0 once done. A pump that cannot
    say is refused (`TypeError`), never taken as done."""
    said = getattr(pump, "pouring_s", None)
    if said is None:
        raise TypeError(f"the pump ({type(pump).__name__}) cannot say whether it has finished "
                        f"pouring, so no trial may start after its reward")
    return said()


def finished(pump: object) -> bool:
    """**Whether `pump` has finished pouring** everything it was commanded."""
    return pouring(pump) <= 0.0


def check(pump: object, waited_s: float, bound: float) -> Poured | NotPoured | None:
    """**The wait at `waited_s` seconds**: `Poured` once the pump has finished; `NotPoured` with item
    11's sentence once `waited_s` has reached `bound`; else `None`, still waiting. Commands nothing."""
    if finished(pump):
        return Poured(waited_s)
    if waited_s >= bound:
        return NotPoured(unfinished(bound))
    return None


def wait(pump: object, clock: Callable[[], float], bound: float,
         idle: Callable[[float], None]) -> Poured | NotPoured:
    """**Wait for `pump` to finish, at most `bound` seconds** on `clock`, idling between asks
    (`idle(seconds)`) no longer than the pump says it still owes or the bound leaves. Between trials,
    never in a frame. Commands nothing. **Read against its deadline**, `began + bound`, not by
    adding up what it waited: an idle to the deadline lands on it exactly, where a remainder
    computed as `bound - waited` can be too small to move the clock at all."""
    began = now = clock()
    deadline = began + bound
    while True:
        if finished(pump):
            return Poured(now - began)
        if now >= deadline:
            return NotPoured(unfinished(bound))
        idle(min(pouring(pump), deadline - now))
        now = clock()


def hold(pump: object, clock: Callable[[], float], bound: float, idle: Callable[[float], None],
         pause: Callable[[str], None]) -> float | None:
    """**Hold the next trial until `pump` has poured** (item 11): the seconds waited, or, past
    `bound`, `pause(sentence)` called with item 11's sentence and `None` -- the trial does not
    start, and nothing more is commanded."""
    said = wait(pump, clock, bound, idle)
    if isinstance(said, NotPoured):
        pause(said.sentence)
        return None
    return said.waited_s
