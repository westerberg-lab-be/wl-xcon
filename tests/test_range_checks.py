"""Checks that reason over the values a console can dial in, not the ones set today.

Every parameter here is live-editable between trials, which means a task is not one
configuration but a *space* of them. A check against current values proves the task
happens not to be broken right now; a check against declared ranges proves an
experimenter cannot break it from the console.
"""

import inspect
import math
import random
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

import wl_xcon.check as checking
from _rig import DIRECT
from tasks.allocation import ALLOCATION
from wl_xcon import display
from wl_xcon.check import BREAKS_A_RUN, PAST_LIMIT, check, check_task, widened
from wl_xcon.check import beyond_range as _beyond_range
from wl_xcon.cli import _load_rig, _load_task
from wl_xcon.findings import SESSION_KINDS, Finding
from wl_xcon.photometry import SRGB, Gray, Michelson, Weber
from wl_xcon.run import run_trial
from wl_xcon.task import (
    RDS,
    expand_windows,
    Task,
    After,
    Array,
    Disc,
    Grating,
    Hold,
    ObjectWindows,
    On,
    Onscreen,
    Outcome,
    P,
    Param,
    Polygon,
    SaccadeTo,
    Show,
    Square,
    State,
    Stimulus,
    Trial,
    Update,
    Window,
)

FIX = Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3))


def codes(trial) -> set[str]:
    return {f.code for f in check(trial)}


def found(trial, code):
    """The one finding of `code` that `check` gives `trial`."""
    (one,) = [f for f in check(trial) if f.code == code]
    return one


def two_windows(a_at, a_r, b_at, b_r, params=()) -> Trial:
    return Trial(
        start="wait",
        params=list(params),
        windows=[
            Window("a", at=a_at, radius=a_r, on="fix"),
            Window("b", at=b_at, radius=b_r, on="fix"),
        ],
        states=[
            State(
                "wait",
                enter=[Show(FIX)],
                go=[
                    On(Hold("a", 0.1), Outcome.CORRECT),
                    On(Hold("b", 0.1), Outcome.WRONG_TARGET),
                    On(After(1.0), Outcome.NO_RESPONSE),
                ],
            ),
        ],
    )


def beyond_range(task, values, *args, **kwargs):
    """`check.beyond_range` with its leading `past-limit` refusals checked and set aside: since the
    console settings plan's Task 4 every declared bound is a hard limit (the PI, 2026-11-16, "Hard
    limits only where impossible"), so a value past one is refused first, one blocking finding a
    value, saying the limit's reason. What follows them -- the load-time checks run again widened
    to the values (XC-352's D2) -- is what these tests read, and it is unchanged."""
    found = _beyond_range(task, values, *args, **kwargs)
    declared = {param.name: param for param in task.params}
    past = sum(1 for name, value in values.items()
               if name in declared and checking._outside(declared[name], value))
    assert [(f.code, f.blocking) for f in found[:past]] == [(PAST_LIMIT, True)] * past, found
    return found[past:]


def test_windows_that_overlap_are_a_warning_saying_a_look_at_one_can_count_as_the_other():
    """A gaze position inside both scores whichever transition is listed first.

    Which is decided by editing order (M0 §4), and it can relabel errors as correct trials
    or the reverse -- in a task where nothing looks wrong. **A warning, not a refusal**
    (XC-352's A8; the PI, 2026-10-11: "the experimenter needs free control most of the
    time"), accepted in every session kind, saying so.
    """
    warning = found(two_windows((0.0, 0.0), 3.0, (4.0, 0.0), 3.0), "overlapping-windows")

    assert (warning.blocking, warning.accepted_in) == (False, SESSION_KINDS)
    assert "a look at one can count as the other" in warning.detail


def test_windows_that_cannot_overlap_are_accepted():
    assert "overlapping-windows" not in codes(
        two_windows((0.0, 0.0), 2.0, (8.0, 0.0), 2.0)
    )


def test_windows_that_overlap_only_at_an_extreme_of_a_range_are_found():
    """Separated today, overlapping at a setting the console allows."""
    trial = two_windows(
        (0.0, 0.0),
        P("fix_window"),
        (6.0, 0.0),
        2.0,
        params=[Param("fix_window", unit="deg", low=0.5, high=5.0)],
    )
    assert "overlapping-windows" in codes(trial)


# --- Windows are measured in true visual angle, where they are (the PI, 2026-10-19) ---------
#
# A window holds gaze within its radius of true visual angle at its own location
# (`gaze.Tracked.in_window`), so two windows overlap when the true angle between their centers
# falls below their summed radius: per-axis degrees overstate that angle off the axes in most
# directions, and understate it across a diagonal.


def test_windows_apart_per_axis_that_overlap_in_true_visual_angle_are_found():
    """Two 2° windows at (25°, 0°) and (25°, 4.2°) are 4.2° apart per axis, beyond the 4° their
    radii sum to, and 3.81° apart in true visual angle: a gaze position between them is in
    both."""
    warning = found(two_windows((25.0, 0.0), 2.0, (25.0, 4.2), 2.0), "overlapping-windows")

    assert "which can come within 3.81° while their radii sum to 4.00°" in warning.detail


def test_windows_that_overlap_per_axis_but_not_in_true_visual_angle_are_accepted():
    """Across the diagonal at (20°, 20°) a per-axis degree is more than a degree of visual angle:
    windows at (18°, 22°) and (22°, 18°) are 5.66° apart per axis and 5.69° in true visual
    angle, so two of 2.84° do not overlap."""
    assert "overlapping-windows" not in codes(
        two_windows((18.0, 22.0), 2.84, (22.0, 18.0), 2.84))


def test_a_window_whose_center_is_a_range_is_found_at_its_true_nearest():
    """A target window anywhere over x 10-30° at y 5°, and a window at (20°, 0°): per axis the
    nearest center is (20°, 5°), 5° away, beyond the 4.85° their radii sum to; in true visual
    angle the nearest is at x 20.14°, 4.70° away (`geometry.least_separation_deg`), the least a
    fine sweep along the range finds."""
    trial = two_windows((20.0, 0.0), 3.45, (P("tx"), 5.0), 1.4,
                        params=[Param("tx", unit="deg", low=10.0, high=30.0)])
    swept = min(_true_angle((20.0, 0.0), (10.0 + 20.0 * k / 20000, 5.0)) for k in range(20001))

    warning = found(trial, "overlapping-windows")
    gap, _, *_rest = checking._approach(trial.windows[0], trial.windows[1],
                                        {p.name: p for p in trial.params})

    assert "which can come within 4.70°" in warning.detail
    assert gap == pytest.approx(swept, abs=1e-6) and gap <= swept


def _direction_of(x: float, y: float) -> list[float]:
    """A position's direction from the eye, `D · tan` per axis (`viewport.center`), unit."""
    t = (math.tan(math.radians(x)), math.tan(math.radians(y)), 1.0)
    n = math.sqrt(sum(c * c for c in t))
    return [c / n for c in t]


def _true_angle(p: tuple[float, float], q: tuple[float, float]) -> float:
    """The angle at the eye between two positions, by the dot product of their directions:
    independent of `geometry`, and fine away from 0°, where `acos` loses digits."""
    dot = sum(a * b for a, b in zip(_direction_of(*p), _direction_of(*q)))
    return math.degrees(math.acos(max(-1.0, min(1.0, dot))))


def test_a_later_after_that_can_never_fire_first_is_a_review_note():
    """Two time bounds where one always wins.

    The second is dead code that reads as a safety net, so the state it was meant
    to protect against is unprotected and nobody notices, because the line is there.
    """
    trial = Trial(
        start="wait",
        params=[],
        windows=[],
        states=[
            State(
                "wait",
                go=[
                    On(After(0.5), Outcome.NO_RESPONSE),
                    On(After(2.0), Outcome.ABORT),
                ],
            ),
        ],
    )
    findings = [f for f in check(trial) if f.code == "unreachable-timeout"]
    assert findings
    # The message must name *which* timeout is dead. A finding that says a state has
    # an unreachable timeout, without saying which, sends the reader back to the
    # source -- which is the thing these findings exist to replace.
    assert "ABORT" in findings[0].detail
    # A review note, never a refusal (XC-352's A7).
    assert (findings[0].blocking, findings[0].accepted_in) == (False, ())
    assert findings[0].detail.endswith("which is probably a mistake")


def test_an_after_that_can_beat_a_hold_on_its_state_is_a_warning():
    """The engine C2a plan's science review, O2: `verify` raced `Hold(target_hold)` against
    `After(response_deadline)`, both from the state's entry, and their ranges crossed, so a hold set
    past the deadline was cut off and scored a miss. A warning, accepted in every session kind (the
    PI, 2026-10-11: warnings over refusals); a bound longer than the longest hold, or the hold's own
    setting, is not one."""
    def verify(bound) -> Trial:
        return Trial(
            start="verify",
            params=[Param("target_hold", unit="s", low=0.05, high=1.0),
                    Param("response_deadline", unit="s", low=0.1, high=3.0)],
            windows=[Window("target", at=(0.0, 0.0), radius=2.0, on="fix")],
            states=[State("verify", enter=[Show(FIX)], go=[
                On(Hold("target", P("target_hold")), Outcome.CORRECT),
                On(After(bound), Outcome.NO_RESPONSE),
            ])],
        )

    (cut,) = [f for f in check(verify(P("response_deadline"))) if f.code == "hold-cut-short"]
    assert cut.is_warning and not cut.refuses("recording")
    assert "'verify'" in cut.detail and "NO_RESPONSE" in cut.detail
    assert "as soon as 0.1 s" in cut.detail and "up to 1 s" in cut.detail
    # Each setting is named as the task wrote it, so the trainer knows which one to change.
    assert "after `response_deadline`" in cut.detail and "takes `target_hold`" in cut.detail
    for bound in (3.0, P("target_hold")):
        assert "hold-cut-short" not in codes(verify(bound))
    # A timeout counted from a later event starts later, and is not compared.
    since = After(P("response_deadline"), since=Onscreen("target"))
    late = Trial(
        start="verify",
        params=[Param("target_hold", unit="s", low=0.05, high=1.0),
                Param("response_deadline", unit="s", low=0.1, high=3.0)],
        windows=[Window("target", at=(0.0, 0.0), radius=2.0, on="fix")],
        states=[State("verify", enter=[Show(FIX)], go=[
            On(Hold("target", P("target_hold")), Outcome.CORRECT),
            On(since, Outcome.NO_RESPONSE),
        ])],
    )
    assert "hold-cut-short" not in codes(late)


def _ordered(hold_first: bool, bound, held=P("target_hold")) -> Trial:
    edges = [On(Hold("target", held), Outcome.CORRECT), On(After(bound), Outcome.NO_RESPONSE)]
    return Trial(
        start="verify",
        params=[Param("target_hold", unit="s", low=0.05, high=1.0)],
        windows=[Window("target", at=(0.0, 0.0), radius=2.0, on="fix")],
        states=[State("verify", enter=[Show(FIX)], go=edges if hold_first else edges[::-1])],
    )


def test_a_timeout_listed_before_its_hold_ties_it_and_wins():
    """A hold and an `After` of equal length fire on the same frame, and a state's edges are
    evaluated in order: the one listed first wins. A timeout on the hold's own setting, or an equal
    literal, is no threat when the hold is listed first, and cuts every hold off when it is not."""
    for bound, held in ((P("target_hold"), P("target_hold")), (0.3, 0.3)):
        assert "hold-cut-short" not in codes(_ordered(True, bound, held))
        (cut,) = [f for f in check(_ordered(False, bound, held)) if f.code == "hold-cut-short"]
        assert cut.is_warning and "NO_RESPONSE" in cut.detail
    # A literal is said in seconds.
    assert "after 0.3 s" in cut.detail and "takes 0.3 s" in cut.detail
    # Lowest at most the hold's highest, with the timeout first, is warned too (1.0 == 1.0).
    assert "hold-cut-short" in codes(_ordered(False, 1.0))
    assert "hold-cut-short" not in codes(_ordered(True, 1.0))


def test_a_hold_with_no_highest_is_cut_short_by_any_timeout():
    """A hold whose setting declares no highest can take any length, so a plain timeout can end it:
    warned, and the warning says no longest is declared rather than naming a number."""
    trial = Trial(
        start="verify",
        params=[Param("target_hold", unit="s", low=0.05),
                Param("response_deadline", unit="s", low=0.1, high=3.0)],
        windows=[Window("target", at=(0.0, 0.0), radius=2.0, on="fix")],
        states=[State("verify", enter=[Show(FIX)], go=[
            On(Hold("target", P("target_hold")), Outcome.CORRECT),
            On(After(P("response_deadline")), Outcome.NO_RESPONSE),
        ])],
    )

    (cut,) = [f for f in check(trial) if f.code == "hold-cut-short"]

    assert cut.is_warning and "with no longest declared" in cut.detail


def test_a_timeout_declaring_only_a_lowest_below_the_holds_highest_is_a_warning():
    """A timeout whose setting declares only a lowest can end anywhere above it, so one starting
    below the hold's highest can beat the hold: warned."""
    trial = Trial(
        start="verify",
        params=[Param("target_hold", unit="s", low=0.05, high=1.0),
                Param("response_deadline", unit="s", low=0.5)],
        windows=[Window("target", at=(0.0, 0.0), radius=2.0, on="fix")],
        states=[State("verify", enter=[Show(FIX)], go=[
            On(Hold("target", P("target_hold")), Outcome.CORRECT),
            On(After(P("response_deadline")), Outcome.NO_RESPONSE),
        ])],
    )

    (cut,) = [f for f in check(trial) if f.code == "hold-cut-short"]

    assert cut.is_warning and "as soon as 0.5 s" in cut.detail and "up to 1 s" in cut.detail


def test_two_after_bounds_whose_ranges_cross_are_allowed():
    """Either can win depending on the setting, so neither is dead."""
    trial = Trial(
        start="wait",
        params=[
            Param("short", unit="s", low=0.1, high=3.0),
            Param("long", unit="s", low=0.2, high=1.0),
        ],
        windows=[],
        states=[
            State(
                "wait",
                go=[
                    On(After(P("short")), Outcome.NO_RESPONSE),
                    On(After(P("long")), Outcome.ABORT),
                ],
            ),
        ],
    )
    assert "unreachable-timeout" not in codes(trial)


def test_a_bound_whose_setting_has_one_bound_is_never_called_dead_by_reading_it_as_0():
    """Task 10's review, fix round 2: `_widest` read a setting with one bound as 0 to 0, so an
    `After` of 2 s racing one up to 3 s was "never reached" -- the 3 s one read as always firing
    at 0. Read over what it can reach (`_span`), from 0 up to 3 s, either can win."""
    trial = Trial(
        start="wait",
        params=[Param("short", unit="s", high=3.0)],
        windows=[],
        states=[State("wait", go=[On(After(P("short")), Outcome.NO_RESPONSE),
                                  On(After(2.0), Outcome.ABORT)])],
    )
    assert "unreachable-timeout" not in codes(trial)


def test_array_objects_that_can_crowd_into_each_other_are_a_warning():
    """Set size and eccentricity are both live, so crowding is a console setting.

    Twelve objects on a small ring with generous windows overlap, and then a saccade
    to one distractor is scored against another -- or against the target. The
    windows are generated, so no author ever looks at them.
    """
    from wl_xcon.task import Array, ObjectWindows, SaccadeTo

    trial = Trial(
        start="search",
        params=[
            Param("set_size", unit="objects", low=2, high=12),
            Param("array_eccentricity", unit="deg", low=3.0, high=12.0),
            Param("object_window", unit="deg", low=0.5, high=4.0),
        ],
        windows=[ObjectWindows(of="search", radius=P("object_window"))],
        states=[
            State(
                "search",
                enter=[
                    Show(
                        Stimulus(
                            "search",
                            at=(0.0, 0.0),
                            looks=Array(
                                n=P("set_size"),
                                radius=P("array_eccentricity"),
                                target=0,
                            ),
                        )
                    )
                ],
                go=[
                    On(SaccadeTo("search.target"), Outcome.CORRECT),
                    On(After(1.0), Outcome.NO_RESPONSE),
                ],
            ),
        ],
    )
    warning = found(trial, "crowded-array")
    # A warning, not a refusal (XC-352's A9; the PI, 2026-10-11).
    assert (warning.blocking, warning.accepted_in) == (False, SESSION_KINDS)
    assert "a saccade to one would be scored against another" in warning.detail


def test_an_array_that_cannot_crowd_is_accepted():
    from wl_xcon.task import Array, ObjectWindows, SaccadeTo

    trial = Trial(
        start="search",
        params=[
            Param("set_size", unit="objects", low=2, high=6),
            Param("array_eccentricity", unit="deg", low=8.0, high=12.0),
            Param("object_window", unit="deg", low=0.5, high=2.0),
        ],
        windows=[ObjectWindows(of="search", radius=P("object_window"))],
        states=[
            State(
                "search",
                enter=[
                    Show(
                        Stimulus(
                            "search",
                            at=(0.0, 0.0),
                            looks=Array(
                                n=P("set_size"),
                                radius=P("array_eccentricity"),
                                target=0,
                            ),
                        )
                    )
                ],
                go=[
                    On(SaccadeTo("search.target"), Outcome.CORRECT),
                    On(After(1.0), Outcome.NO_RESPONSE),
                ],
            ),
        ],
    )
    assert "crowded-array" not in codes(trial)


def test_an_array_whose_size_has_no_highest_or_is_chosen_is_checked_at_its_largest():
    """Task 10's review, I2, for arrays: a set size declared with no highest, or by choices, was
    left out of the ranges and read as 0 objects, which never crowd. With no highest it can be
    any number, and crowds; by choices it is its largest choice; a ring with no lowest can be
    0° (`_span`)."""
    def sized(declared: Param) -> Trial:
        trial = _array_task(6).structures["search"]
        return replace(trial, params=[declared if p.name == declared.name else p
                                      for p in trial.params])

    unbounded = found(sized(Param("set_size", unit="objects", low=2)), "crowded-array")
    ringless = found(sized(Param("array_eccentricity", unit="deg", high=12.0)), "crowded-array")
    any_size = found(sized(Param("object_window", unit="deg", low=0.5)), "crowded-array")

    # Each setting is named beside its value since the console settings plan's Task 4 (Review
    # Focus 3: "a warning naming the pair and both values").
    assert "can put any number of objects ('set_size') on a 8° ring" in unbounded.detail
    assert "can put 6 objects ('set_size') on a 0° ring ('array_eccentricity'), 0.00° apart" in (
        ringless.detail)
    assert "with windows of any radius" in any_size.detail
    assert "crowded-array" in codes(sized(Param("set_size", unit="objects", choices=(2, 16))))
    assert "crowded-array" not in codes(sized(Param("set_size", unit="objects", choices=(2, 6))))


def test_an_arrays_set_size_is_read_as_the_run_reads_it_a_whole_number():
    """Task 10's re-review, minor: `_crowded_arrays` read a set size's highest as declared, so one
    declared up to 12.5 was checked as 12.5 objects where the run draws twelve (`Array.positions`
    reads `int`), as `_array_faults` and `_declared_window_names` read it (`_whole`): twelve
    objects on an 8° ring are 4.10° apart in true visual angle where the ring crosses an axis,
    clear of two 2° windows, where 12.5 would be 3.94°."""
    trial = _array_task(6).structures["search"]
    sized = replace(trial, params=[
        Param("set_size", unit="objects", low=2, high=12.5) if p.name == "set_size" else p
        for p in trial.params])

    assert "crowded-array" not in codes(sized)


def _search_at(at, radius: float, n: int, window: float) -> Trial:
    """`n` objects on a ring of `radius`° about `at`, turned by `phase`, each with a window of
    `window`° in radius."""
    return Trial(
        start="search",
        params=[Param("phase", unit="deg", low=0.0, high=360.0)],
        windows=[ObjectWindows(of="search", radius=window)],
        states=[State("search", enter=[Show(Stimulus("search", at=at, looks=Array(
            n=n, radius=radius, target=0, phase=P("phase"))))], go=[
            On(SaccadeTo("search.target"), Outcome.CORRECT),
            On(After(1.0), Outcome.NO_RESPONSE),
        ])],
    )


@pytest.mark.parametrize("radius, n, window, crowded", [
    (20.0, 12, 5.0, False), (20.0, 12, 5.1, True), (8.0, 12, 2.0, False), (8.0, 13, 2.0, True)])
def test_crowding_is_read_where_the_objects_are_and_agrees_with_every_pair_of_windows(
        radius, n, window, crowded):
    """An array's objects sit on a true circle about its own direction (the PI, 2026-10-19,
    "True circle"), and their windows where they are drawn (XC-397), so neighbors are
    `2·asin(sin R·sin(π/n))` apart at any phase and position: twelve on a 20° ring 10.16°, clear
    of two 5° windows and not of two 5.1° ones. `crowded-array` says so exactly when the least
    angle between any two of the windows `expand_windows` makes, over phases and wherever the
    array is, is below their summed radius."""
    least = math.inf
    for at in ((0.0, 0.0), (12.0, 6.0)):
        trial = _search_at(at, radius, n, window)
        for phase in (0.0, 7.0, 22.5, 45.0):
            centers = [w.at for w in expand_windows(trial, {"phase": phase})[0]
                       if w.name.split(".")[1].isdigit()]
            least = min(least, min(_true_angle(p, q) for i, p in enumerate(centers)
                                   for q in centers[i + 1:]))
        assert ("crowded-array" in codes(trial)) is crowded

    assert (least < 2 * window) is crowded



@pytest.mark.parametrize("window, crowded", [(2.05, False), (2.07, True)])
def test_an_off_center_array_is_read_where_its_objects_and_windows_are(window, crowded):
    """The review of the first commit, I2: an array at (20°, 10°) with twelve objects on an 8°
    ring was drawn per axis about its position, its neighbors there 3.65° apart, while the checks
    read 4.10° (about the origin, where the windows were) or 4.14° (per axis). On a true circle
    about its own direction (XC-397; the PI's "True circle") they are 4.13° apart there as
    everywhere, which is what `crowded-array` reads, and what every pair of the windows
    `expand_windows` makes there says, at any phase."""
    trial = _search_at((20.0, 10.0), 8.0, 12, window)
    least = min(_true_angle(p, q)
                for phase in (0.0, 10.0, 37.0)
                for centers in ([w.at for w in expand_windows(trial, {"phase": phase})[0]
                                 if w.name.split(".")[1].isdigit()],)
                for i, p in enumerate(centers) for q in centers[i + 1:])

    found = [f for f in check(trial) if f.code == "crowded-array"]

    assert least == pytest.approx(4.1286, abs=1e-4)
    assert bool(found) is crowded is (least < 2 * window)
    if found:
        assert "12 objects on a 8° ring, 4.13° apart" in found[0].detail


@pytest.mark.parametrize("size, refused", [(4.1, False), (4.15, True)])
def test_objects_of_an_off_center_array_are_drawn_on_one_another_as_their_positions_say(
        size, refused):
    """`overlapping-objects` and `_most_apart`, for twelve discs on an 8° ring about (20°, 10°),
    sent past a highest of six: 4.13° apart, so 4.1° discs are drawn apart and 4.15° ones on one
    another, the refusal naming eleven as the most that ring keeps apart, as the positions
    `Array.positions` gives there say."""
    ring = Array(n=P("set_size"), radius=8.0, target=0, looks=Disc(size=size),
                 among=Disc(size=size))
    task = Task({"s": Trial(start="s", params=[Param("set_size", unit="objects", low=2, high=6)],
                            states=[State("s", enter=[Show(Stimulus("x", at=(20.0, 10.0),
                                                                    looks=ring))],
                                          go=[On(After(1.0), Outcome.NO_RESPONSE)])])},
                default="s")
    positions = ring.positions({"set_size": 12}, at=(20.0, 10.0))
    least = min(_true_angle(p, q) for p, q in zip(positions, positions[1:] + positions[:1]))

    blocking = [f for f in beyond_range(task, {"set_size": 12}) if f.blocking]

    assert bool(blocking) is refused is (least < size)
    if blocking:
        assert "at most 11 stay apart" in blocking[0].detail

@pytest.mark.parametrize("sent", [231, 232, 240, 251, 252])
def test_objects_drawn_on_one_another_are_refused_as_every_pair_of_them_says(sent):
    """`overlapping-objects` refuses a set size sent past its range exactly when two of the
    objects it would draw, 1° discs on a 40° ring, are closer than a disc is wide, by every pair
    of the positions `Array.positions` gives them; and names the most the ring keeps apart,
    231, by the same arithmetic. Per axis it allowed 251."""
    ring = Array(n=P("set_size"), radius=40.0, target=0)

    def neighbors(n: int) -> float:
        positions = ring.positions({"set_size": n})
        return min(_true_angle(p, q) for p, q in zip(positions, positions[1:] + positions[:1]))

    least = neighbors(sent)
    kept = max(k for k in range(200, 300) if neighbors(k) >= 1.0)

    refused = [f for f in beyond_range(_ring(40.0), {"set_size": sent}) if f.blocking]

    assert bool(refused) is (least < 1.0)
    assert kept == 231
    if refused:
        assert f"at most {kept} stay apart" in refused[0].detail


# --- A value outside its declared range (the PI, 2026-10-11, XC-352's D2) -------------------


def _windows_task(high: float) -> Task:
    """`two_windows` as a task: `fix_window`'s radius over [0.5, `high`], 6° from a 2° window."""
    trial = two_windows((0.0, 0.0), P("fix_window"), (6.0, 0.0), 2.0,
                        params=[Param("fix_window", unit="deg", low=0.5, high=high, start=1.0)])
    return Task({"windows": trial}, default="windows")


def test_a_value_inside_its_range_is_checked_as_declared_and_adds_nothing():
    assert beyond_range(_windows_task(3.0), {"fix_window": 3.0}) == []
    assert widened(_windows_task(3.0), {"fix_window": 2.0}).params == _windows_task(3.0).params


def test_a_range_is_widened_to_a_value_outside_it_and_nowhere_else():
    task = widened(_windows_task(3.0), {"fix_window": 0.2, "other": 9.0, "fix_hold": "words"})

    # The task's one setting, then every task's own: the screen between trials (DISP-35) and, as
    # it fixates, the settle before FIXATION_ACQUIRED (EYE-31).
    param, *every = task.params
    assert (param.low, param.high) == (0.2, 3.0)
    assert [p.name for p in every] == ["between_trials", "between_trials_gray", "fixation_settle"]


def test_a_value_outside_its_range_that_breaks_nothing_is_a_warning_the_task_was_not_designed_for_it():
    """D2: "accept with a warning that the task was not designed for it if nothing breaks"."""
    (warning,) = beyond_range(_windows_task(3.0), {"fix_window": 0.2})

    assert (warning.code, warning.blocking, warning.accepted_in) == (
        "outside-range", False, SESSION_KINDS)
    assert warning.detail.startswith(
        "'fix_window' is 0.2 deg, outside the [0.5, 3.0] the task declares, so the task was not "
        "designed for it")


def test_a_value_outside_its_range_that_makes_windows_collide_is_refused_saying_what():
    """D2: "refuse only what would break the run (off screen, windows colliding, colors
    unmakeable), saying what". Windows that can overlap within the declared ranges are a warning
    at load (A8); widened past them to a value that makes them collide, refused."""
    found = beyond_range(_windows_task(3.0), {"fix_window": 5.0})

    (refusal,) = [f for f in found if f.blocking]
    assert refusal.code == "overlapping-windows" and refusal.code in BREAKS_A_RUN
    assert refusal.detail.startswith(
        "with 'fix_window' at 5, outside its declared range: state 'wait' scores")
    assert [f.code for f in found if not f.blocking] == ["outside-range"]
    assert set(BREAKS_A_RUN) == {"overlapping-windows", "crowded-array", "unrealizable-color"}


def _target_task() -> Task:
    """A fixation window at the centre, 1° in radius, and a target window 2° in radius anywhere
    over x 4-16° and y ±8°, both scored in one state: within their ranges never nearer than 4°,
    beyond the 3° their radii sum to."""
    trial = Trial(
        start="wait",
        params=[Param("target_x", unit="deg", low=4.0, high=16.0, start=8.0),
                Param("target_y", unit="deg", low=-8.0, high=8.0, start=0.0)],
        windows=[Window("fix", at=(0.0, 0.0), radius=1.0, on="fix"),
                 Window("target", at=(P("target_x"), P("target_y")), radius=2.0, on="fix")],
        states=[State("wait", enter=[Show(FIX)], go=[
            On(Hold("target", 0.1), Outcome.CORRECT),
            On(Hold("fix", 0.1), Outcome.WRONG_TARGET),
            On(After(1.0), Outcome.NO_RESPONSE),
        ])],
    )
    return Task({"w": trial}, default="w")


def test_a_value_that_brings_a_window_onto_another_between_the_corners_of_its_ranges_is_refused():
    """Task 10's review, I2: the least distance between two windows was taken over the corners of
    their position ranges, so a target widened to x 0-16° and y ±8° was never nearer the fixation
    window than its corners, 8°, though at (0, 0) it sits on it. Per axis, the distance between
    the two ranges, 0 where they overlap (`_approach`): refused, naming the value and the
    windows; a value that keeps them apart is only outside its range."""
    found = beyond_range(_target_task(), {"target_x": 0.0})

    assert "overlapping-windows" not in {f.code for f in check_task(_target_task())}
    (refusal,) = [f for f in found if f.blocking]
    assert refusal.code == "overlapping-windows"
    assert refusal.detail.startswith(
        "with 'target_x' at 0, outside its declared range: state 'wait' scores 'target' and "
        "'fix', which can come within 0.00°")
    assert [(f.code, f.blocking) for f in beyond_range(_target_task(), {"target_x": 3.5})] == [
        ("outside-range", False)]


def _chosen_target(xs: tuple) -> Task:
    """A fixation window at the centre and a target window at x one of `xs` (choices), y 0, both
    scored in one state, each radius declared over [0.5, 2]."""
    trial = Trial(
        start="wait",
        params=[Param("target_x", unit="deg", choices=xs),
                Param("fix_window", unit="deg", low=0.5, high=2.0, start=1.0),
                Param("target_window", unit="deg", low=0.5, high=2.0, start=1.0)],
        windows=[Window("fix", at=(0.0, 0.0), radius=P("fix_window"), on="fix"),
                 Window("target", at=(P("target_x"), 0.0), radius=P("target_window"), on="fix")],
        states=[State("wait", enter=[Show(FIX)], go=[
            On(Hold("target", 0.1), Outcome.CORRECT),
            On(Hold("fix", 0.1), Outcome.WRONG_TARGET),
            On(After(1.0), Outcome.NO_RESPONSE),
        ])],
    )
    return Task({"w": trial}, default="w")


def test_a_window_placed_by_choices_is_at_each_choice_never_between_them():
    """The final review's I2: a coordinate given by choices was read as the interval between its
    least and greatest choice, so a target window at x -10° or 10° was said at load to come
    within 0.00° of a fixation window at the centre (`overlapping-windows`), though it is always
    10° from it and their radii sum to at most 4°; and `fix_window` sent at 9°, where the two
    truly collide, was then the same pair only larger, a warning. **Each choice is a point**
    (`_approach`): nothing at load, and 9° refused, as it is with the target at -10° or
    -8°."""
    assert "overlapping-windows" not in {f.code for f in check_task(_chosen_target((-10.0, 10.0)))}
    for xs, gap in (((-10.0, 10.0), "10.00"), ((-10.0, -8.0), "8.00")):
        found = beyond_range(_chosen_target(xs), {"fix_window": 9.0})

        (refusal,) = [f for f in found if f.blocking]
        assert refusal.code == "overlapping-windows"
        assert refusal.detail.startswith(
            f"with 'fix_window' at 9, outside its declared range: state 'wait' scores 'target' "
            f"and 'fix', which can come within {gap}° while their radii sum to 11.00°")


def test_a_radius_declared_only_up_to_a_bound_is_refused_past_it_when_the_windows_then_collide():
    """Task 10's review, I2: a setting with one bound was left out of the ranges and read as
    (0, 0), so a radius declared up to 3° alone, sent at 9° with a window 6° away, was only a
    warning. A radius' missing lowest is 0, and the value widens the bound it lies beyond, so the
    radius is checked over [0, 9]: refused. Its `outside-range` warning names the one bound
    declared, never `None` (the review's M2)."""
    trial = two_windows((0.0, 0.0), P("fix_window"), (6.0, 0.0), 2.0,
                        params=[Param("fix_window", unit="deg", high=3.0, start=1.0)])
    task = Task({"windows": trial}, default="windows")

    found = beyond_range(task, {"fix_window": 9.0})

    assert "overlapping-windows" not in {f.code for f in check_task(task)}
    (refusal,) = [f for f in found if f.blocking]
    assert refusal.code == "overlapping-windows"
    assert refusal.detail.startswith(
        "with 'fix_window' at 9, outside its declared range: state 'wait' scores 'a' and 'b'")
    assert found[0].detail.startswith(
        "'fix_window' is 9 deg, above its declared 3.0, so the task was not designed for it")
    assert "None" not in found[0].detail


def _waiting_task() -> Task:
    """One state waiting on `fix_acquisition` (0.5-10 s) for a fixation, or `fix_hold` (0.05-2 s)
    inside its window; the task's longest declared wait is 10 s."""
    trial = Trial(
        start="wait",
        params=[Param("fix_acquisition", unit="s", low=0.5, high=10.0, start=4.0),
                Param("fix_hold", unit="s", low=0.05, high=2.0, start=0.3)],
        windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on="fix")],
        states=[State("wait", enter=[Show(FIX)], go=[
            On(Hold("fix", P("fix_hold")), Outcome.CORRECT),
            On(After(P("fix_acquisition")), Outcome.NO_FIXATION),
        ])],
    )
    return Task({"waiting": trial}, default="waiting")


def test_a_wait_outside_its_range_but_within_the_tasks_longest_is_a_warning():
    """`fix_hold` at 8 s is outside its 0.05-2 s and within the 10 s the task already waits. Since
    engine build C2a it is a second warning too, `hold-cut-short`: the state's `fix_acquisition`
    timeout, from 0.5 s, can end a hold that now takes up to 8 s."""
    found = beyond_range(_waiting_task(), {"fix_hold": 8.0})

    assert [(f.code, f.blocking) for f in found] == [
        ("outside-range", False), ("hold-cut-short", False)]
    assert "up to 8 s" in found[1].detail


def test_a_wait_longer_than_any_the_task_declares_is_a_warning_that_stop_and_the_limit_go_unheard():
    """The plan's call 4, answered by the PI on 2026-10-12: "Allow, with a warning". Stop, pause
    and the out-of-cage limit are heard between trials, never inside one, until they are checked
    about once a second inside a trial (XC-373), so the warning, one per wait, says they go
    unheard until that trial ends, and names the trial cap that ends it at the latest."""
    found = beyond_range(_waiting_task(), {"fix_acquisition": 60.0})

    assert [(f.code, f.blocking, f.accepted_in) for f in found] == [
        ("outside-range", False, SESSION_KINDS), ("longer-than-declared", False, SESSION_KINDS)]
    assert found[1].detail.startswith(
        "'fix_acquisition' at 60 s is a wait longer than any the task declares (its longest, 10 s)")
    assert "they go unheard until that trial ends" in found[1].detail
    # The cap it names is the loop's, the longest trial: five minutes at the session's rate since
    # engine build C2a (engine spec §6.8), where it was 100,000 frames, about 417 s at 240 Hz.
    assert inspect.signature(run_trial).parameters["max_frames"].default is None
    minutes = inspect.getmodule(run_trial).LONGEST_TRIAL_S / 60
    assert f"and the longest trial ({minutes:g} minutes) ends any trial" in found[1].detail
    # Its 240 Hz was the rate `wlx taskd` ran at (Task 10's review, M4); since build E's Task 7 a
    # session runs at its display's reported rate, the rig file's 240 Hz on the no-op display.
    rate = display.NoOp.at(_load_rig(Path("tasks/rig.py"))).mode()
    assert rate.frame_period == 1 / 240 and round(100_000 * rate.frame_period) == 417


def test_a_literal_wait_counts_toward_the_tasks_longest():
    """A literal `After` of 30 s makes the task's longest wait 30 s, so `fix_acquisition` may go
    to 20 s with a warning."""
    trial = _waiting_task().structures["waiting"]
    state = trial.states[0]
    longer = replace(trial, states=[replace(state, go=[*state.go, On(After(30.0), Outcome.ABORT)])])

    found = beyond_range(Task({"waiting": longer}, default="waiting"), {"fix_acquisition": 20.0})

    assert [(f.code, f.blocking) for f in found] == [("outside-range", False)]


def _timing_out(timeout: Param) -> Task:
    """`_waiting_task` with a third wait, `After(P("timeout"))`, its setting declared as
    `timeout`."""
    trial = _waiting_task().structures["waiting"]
    state = trial.states[0]
    return Task({"waiting": replace(
        trial, params=[*trial.params, timeout],
        states=[replace(state, go=[*state.go, On(After(P("timeout")), Outcome.ABORT)])],
    )}, default="waiting")


def test_a_wait_with_no_highest_counts_toward_the_tasks_longest_by_its_start():
    """Task 10's review, M1: a wait setting with no highest was left out of the task's longest
    wait, so one sent below its lowest was "a wait longer than any the task declares (its
    longest, 0 s)". **Since the console settings plan's Task 4 it counts by its start** (the
    planner's call: every bound that stays is hard, so the PI's 2026-10-12 warning compares a
    wait with the longest the task's own starting values give): the timeout's 2 s, under the
    task's 10 s, so `fix_acquisition` at 600 s is longer than any it declares. Its `outside-range`
    warning names the one bound declared (M2). Since engine build C2a it also draws
    `hold-cut-short`: a timeout declared with a lowest of 1.0 only, sent at 0.5, can now end
    before the hold, a true warning."""
    task = _timing_out(Param("timeout", unit="s", low=1.0, start=2.0))

    below = beyond_range(task, {"timeout": 0.5})
    longer = beyond_range(task, {"fix_acquisition": 600.0})

    assert [f.code for f in longer] == ["outside-range", "longer-than-declared"]
    assert "a wait longer than any the task declares (its longest, 10 s)" in longer[1].detail
    assert [(f.code, f.blocking) for f in below] == [
        ("outside-range", False), ("hold-cut-short", False)]
    assert below[0].detail.startswith(
        "'timeout' is 0.5 s, below its declared 1.0, so the task was not designed for it")
    assert "None" not in below[0].detail


def test_a_wait_declared_by_choices_counts_its_longest_choice():
    """Task 10's review, M1: a wait setting declared by choices was left out of the task's
    longest wait; it counts by its largest choice that is a number."""
    task = _timing_out(Param("timeout", unit="s", choices=(1.0, 30.0)))

    within = beyond_range(task, {"fix_acquisition": 20.0})
    longer = beyond_range(task, {"fix_acquisition": 60.0})

    assert [f.code for f in within] == ["outside-range"]
    assert [f.code for f in longer] == ["outside-range", "longer-than-declared"]
    assert "a wait longer than any the task declares (its longest, 30 s)" in longer[1].detail


def _window_set(timeout: Param, written=None) -> Task:
    """`_timing_out(timeout)` with the fixation window's radius a setting, `fix_window`, from 0.5°
    to 5°, and, given `written`, one more wait written in as `After(written)`."""
    trial = _timing_out(timeout).structures["waiting"]
    state = trial.states[0]
    go = state.go if written is None else [*state.go, On(After(written), Outcome.ABORT)]
    return Task({"waiting": replace(
        trial,
        params=[*trial.params, Param("fix_window", unit="deg", low=0.5, high=5.0, start=2.0)],
        windows=[replace(trial.windows[0], radius=P("fix_window"))],
        states=[replace(state, go=go)])}, default="waiting")


#: A wait that can be no finite number, each way a task can write one (the review's I1).
_ENDLESS = {
    "choice inf": lambda: _window_set(Param("timeout", unit="s", choices=(1.0, math.inf))),
    "choice nan": lambda: _window_set(Param("timeout", unit="s", choices=(1.0, math.nan))),
    "choice past-float": lambda: _window_set(Param("timeout", unit="s", choices=(1.0, 10**400))),
    "highest inf": lambda: _window_set(Param("timeout", unit="s", low=1.0, high=math.inf)),
    "written inf": lambda: _window_set(Param("timeout", unit="s", choices=(1.0, 30.0)), math.inf),
    "written past-float": lambda: _window_set(Param("timeout", unit="s", choices=(1.0, 30.0)),
                                              10**400),
}


@pytest.mark.parametrize("endless", list(_ENDLESS), ids=list(_ENDLESS))
def test_a_wait_that_can_be_no_finite_number_is_any_length_and_refuses_nothing(endless):
    """XC-423's fix round 1 (the review's I1; the controller's ruling): `_waits` raised on a wait
    setting's choice of `10**400`, and the first fix refused, at a run's pre-flight and on every
    live edit, every value outside its range, of any setting, wait or not, because the task's
    longest wait "cannot be judged". A wait no float holds finitely is read as one with no highest:
    any length (`math.inf`), so no value is a wait longer than one the task declares, and a value
    outside its range is warned exactly as beside a wait declared with no highest (the PI's
    warnings over refusals, XC-352's D2; "Allow, with a warning", 2026-10-12): through
    `beyond_range`, which a live edit runs (`Session._beyond_range`), and the pre-flight."""
    from wl_xcon import preflight

    task, highest_none = _ENDLESS[endless](), _window_set(Param("timeout", unit="s", low=1.0))
    for values in ({"fix_window": 6.0}, {"fix_acquisition": 600.0}):
        found, expected = beyond_range(task, values), beyond_range(highest_none, values)
        assert [(f.code, f.blocking) for f in found] == [
            (f.code, f.blocking) for f in expected], (values, found)
        assert not any(f.blocking for f in found), (values, found)
        assert "longer-than-declared" not in {f.code for f in found}
        # Past its bound a value is refused first since the console settings plan's Task 4
        # (`past-limit`); what follows is the widened checks', read here.
        given = [f for f in preflight.beyond(task, values, ALLOCATION, DIRECT, SRGB, None)
                 if f.code != PAST_LIMIT]
        assert not any(f.blocking for f in given), (values, given)
        assert [f.code for f in given] == [
            f.code for f in preflight.beyond(highest_none, values, ALLOCATION, DIRECT, SRGB, None)
            if f.code != PAST_LIMIT]


def test_a_value_no_float_holds_is_not_judged_outside_its_range_and_never_raises():
    """XC-423: `_outside` read a value with `math.isfinite`, which raises on `10**400`. A value
    that is no finite number is not judged here, as an infinity is not: the pre-flight's values
    item refuses it as no real number (`preflight.values`)."""
    assert beyond_range(_waiting_task(), {"fix_acquisition": 10**400}) == []
    assert beyond_range(_waiting_task(), {"fix_acquisition": math.inf}) == []


def test_a_finding_the_declared_ranges_already_give_is_not_refused_again():
    """What the declared task's checks already find was accepted with it; only what the
    widening adds is judged."""
    found = beyond_range(_windows_task(5.0), {"fix_window": 0.2})

    assert [f.code for f in found] == ["outside-range"]


def test_a_value_that_only_enlarges_an_overlap_the_task_was_accepted_with_is_a_warning():
    """The warnings-over-refusals review's I5: windows that already overlap at the declared
    extreme were accepted with the task at load (A8); a value past it that only brings them
    closer is about nothing new (`Finding.subjects`: the same state and pair of windows), and is
    a warning saying the value, never a refusal."""
    found = beyond_range(_windows_task(5.0), {"fix_window": 5.2})

    assert [(f.code, f.blocking) for f in found] == [
        ("outside-range", False), ("overlapping-windows", False)]
    assert found[1].detail.startswith(
        "with 'fix_window' at 5.2, outside its declared range: state 'wait' scores")


def _array_task(most: int) -> Task:
    """Two to `most` objects on a ring 8-12° out, each window up to 2° in radius: they crowd past
    twelve objects."""
    from wl_xcon.task import Array, ObjectWindows, SaccadeTo

    trial = Trial(
        start="search",
        params=[Param("set_size", unit="objects", low=2, high=most),
                Param("array_eccentricity", unit="deg", low=8.0, high=12.0),
                Param("object_window", unit="deg", low=0.5, high=2.0)],
        windows=[ObjectWindows(of="search", radius=P("object_window"))],
        states=[State("search", enter=[Show(Stimulus("search", at=(0.0, 0.0), looks=Array(
            n=P("set_size"), radius=P("array_eccentricity"), target=0)))], go=[
            On(SaccadeTo("search.target"), Outcome.CORRECT),
            On(After(1.0), Outcome.NO_RESPONSE),
        ])],
    )
    return Task({"search": trial}, default="search")


def test_an_array_crowded_further_is_a_warning_and_one_newly_crowded_is_refused():
    """The review's I5, for an array: one that crowds at sixteen objects was accepted with the
    task (A9), so twenty is a warning; one that never crowded, at most six, is refused at
    twenty."""
    worse = beyond_range(_array_task(16), {"set_size": 20})
    newly = beyond_range(_array_task(6), {"set_size": 20})

    assert [(f.code, f.blocking) for f in worse] == [
        ("outside-range", False), ("crowded-array", False)]
    assert [(f.code, f.blocking) for f in newly] == [
        ("outside-range", False), ("crowded-array", True)]


def _search(object_window: float = 1.0, targets: tuple = (), distractors: tuple = ()) -> Task:
    """`tasks/visual_search.py`, its 1° objects on a ring declared 5-14° out, a set size 2-12 and
    its object windows 0.5° up to `object_window`° (the ranges the builder gave it until the
    console settings plan's Task 5 took them away, declared here so the widened checks have a
    range to be widened from; at 3° it loads with `crowded-array` among its warnings) and
    `targets` and `distractors` added to the choices of each."""
    task = _load_task(Path(__file__).resolve().parents[1] / "tasks" / "visual_search.py")
    trial = task.structures["search"]

    def declared(param: Param) -> Param:
        if param.name == "object_window":
            return replace(param, low=0.5, high=object_window)
        if param.name == "array_eccentricity":
            return replace(param, low=5.0, high=14.0)
        if param.name == "set_size":
            return replace(param, low=2)
        if param.name == "target_appearance":
            return replace(param, choices=(*param.choices, *targets))
        if param.name == "distractor_appearance":
            return replace(param, choices=(*param.choices, *distractors))
        return param

    return replace(task, structures={
        "search": replace(trial, params=[declared(p) for p in trial.params])})


def _windowless(most: int, looks=Disc(), among=None) -> Task:
    """Two to `most` objects, a target that looks like `looks` among distractors like `among` (1°
    discs, and `looks`, unless said), on a ring 8-12° out, with no object windows."""
    trial = Trial(
        start="search",
        params=[Param("set_size", unit="objects", low=2, high=most),
                Param("array_eccentricity", unit="deg", low=8.0, high=12.0)],
        states=[State("search", enter=[Show(Stimulus("search", at=(0.0, 0.0), looks=Array(
            n=P("set_size"), radius=P("array_eccentricity"), target=0, looks=looks,
            among=looks if among is None else among)))], go=[
            On(After(1.0), Outcome.NO_RESPONSE),
        ])],
    )
    return Task({"search": trial}, default="search")


def _on_the_rig(task: Task, values: dict) -> list[Finding]:
    """`beyond_range` as a session in direct view on the default calibration checks it, with the
    reference allocation."""
    return beyond_range(task, values, ALLOCATION, geometry=DIRECT, calibration=SRGB)


def test_a_set_size_past_its_range_that_draws_its_objects_on_one_another_is_refused():
    """The final review's I1: a set size sent past its range was judged only by what the
    widened checks find, so an array already crowded at load (`crowded-array`, a warning since
    A9), or one with no object windows, took 1000 or 1e9 objects with warnings alone -- and the
    run then stalls building every object and its window before a trial's first frame, a stop,
    a pause and the out-of-cage limit unheard: what D2 refuses. **Refused**, whatever the task
    was accepted with, once adjacent objects on the tightest ring would sit closer than the
    smallest object is across, saying so: `visual_search` with its object windows declared up to
    3° (the review's probe), the crowded array of the I5 test, and an array with no windows."""
    for task, ring in ((_search(object_window=3.0), 5), (_array_task(16), 8), (_windowless(6), 8)):
        for n in (1000, 1e9):
            found = _on_the_rig(task, {"set_size": n})

            (refusal,) = [f for f in found if f.blocking]
            assert refusal.code == "overlapping-objects"
            assert refusal.detail.startswith(
                f"with 'set_size' at {n:g}, outside its declared range: array 'search' at {n:g} "
                f"objects would put adjacent objects ")
            # The ring is a range, read at its least; the fix is the most it keeps apart there
            # (the final re-review's m7): 1° objects, 31 on a 5° ring, 50 on an 8° one.
            most = {5: 31, 8: 50}[ring]
            assert (f"apart on its ring at its least, {ring}°, closer than its smallest object is "
                    f"across (1°), so they would be drawn on one another, where at most {most} "
                    f"stay apart; that breaks the run") in refusal.detail
            assert "a stop, a pause and the out-of-cage limit unheard" in refusal.detail


def test_a_set_size_past_its_range_whose_objects_stay_apart_on_the_tightest_ring_is_a_warning():
    """I1's refusal reads the ring at its least and the objects at their smallest, never their
    windows: on `visual_search`'s 5° ring, with its windows declared up to 3° (crowded at load,
    so a larger array is a warning), 13 of its 1° objects and 31, 1.01° apart, are warnings,
    and 32, 0.98° apart, refused; with a 3° target and a 3° distractor among its choices,
    twenty objects 1.56° apart, the smallest still clear of each other, are a warning, as twenty
    3° targets among 1° distractors are on an 8° ring, 2.50° apart; an array with no windows
    takes thirteen with `outside-range` alone; and a 1° triangle, whose size is the circle
    through its corners, is read by the 0.5° circle inside its sides: sixty on an 8° ring, 0.84°
    apart, a warning, and a thousand refused."""
    crowded = _search(object_window=3.0)
    for n in (13, 31):
        assert [(f.code, f.blocking) for f in _on_the_rig(crowded, {"set_size": n})] == [
            ("outside-range", False), ("crowded-array", False)]
    # Their 0.98° apart is closer than their 1° size: `objects-touch` too, a warning since the
    # console settings plan's Task 4 (the design's §4: "discs touching").
    assert [(f.code, f.blocking) for f in _on_the_rig(crowded, {"set_size": 32})] == [
        ("outside-range", False), ("crowded-array", False), ("objects-touch", False),
        ("overlapping-objects", True)]
    (refusal,) = [f for f in _on_the_rig(crowded, {"set_size": 32}) if f.blocking]
    assert "0.98° apart on its ring at its least, 5°" in refusal.detail
    three = (Disc(size=3.0, color=Gray(16.0)),)
    larger = _search(object_window=3.0, targets=three, distractors=three)
    # Twenty 3° discs 1.56° apart touch: `objects-touch` since the console settings plan's Task 4.
    assert [(f.code, f.blocking) for f in _on_the_rig(larger, {"set_size": 20})] == [
        ("outside-range", False), ("crowded-array", False), ("objects-touch", False)]
    assert [(f.code, f.blocking) for f in beyond_range(
        _windowless(6, looks=Disc(size=3.0), among=Disc(size=1.0)), {"set_size": 20})] == [
        ("outside-range", False)]
    assert [(f.code, f.blocking) for f in beyond_range(_windowless(6), {"set_size": 13})] == [
        ("outside-range", False)]
    triangles = _windowless(6, looks=Polygon(sides=3, size=1.0))
    # Sixty 0.84° apart are closer than the triangle's 1° and the 1° discs beside it: they touch,
    # a warning since the console settings plan's Task 4 (`objects-touch`, read by full sizes).
    assert [(f.code, f.blocking) for f in beyond_range(triangles, {"set_size": 60})] == [
        ("outside-range", False), ("objects-touch", False)]
    (refusal,) = [f for f in beyond_range(triangles, {"set_size": 1000}) if f.blocking]
    assert "closer than its smallest object is across (0.5°)" in refusal.detail


def _ring(ring: object, params=()) -> Task:
    """Two to twelve 1° discs on a ring of radius `ring`, shown in one state, no windows."""
    trial = Trial(
        start="s",
        params=[Param("set_size", unit="objects", low=2, high=12), *params],
        states=[State("s", enter=[Show(Stimulus("x", at=(0.0, 0.0), looks=Array(
            n=P("set_size"), radius=ring, target=0, looks=Disc(size=1.0),
            among=Disc(size=1.0))))], go=[On(After(1.0), Outcome.NO_RESPONSE)])],
    )
    return Task({"s": trial}, default="s")


def test_a_ring_given_by_choices_is_read_at_its_points_never_between_them():
    """The final re-review's m1: `_overlapping_objects` read a ring given by choices as the
    interval between them, so a ring of -8° or 8° reached 0 and thirteen objects were refused,
    though every choice puts them 3.83° apart. Each choice is a point, as `_centres` reads a
    window's coordinate, and the ring at its least is the least distance from 0 among them: 8°
    for {8, 12} and for {-8, 8}, so thirteen are only outside the range. A literal ring is
    itself, saying "its 8° ring"."""
    for choices in ((8.0, 12.0), (-8.0, 8.0)):
        task = _ring(P("ecc"), [Param("ecc", unit="deg", choices=choices)])
        assert [(f.code, f.blocking) for f in beyond_range(task, {"set_size": 13})] == [
            ("outside-range", False)], choices
    (refusal,) = [f for f in beyond_range(_ring(8.0), {"set_size": 1000}) if f.blocking]
    assert "0.05° apart on its 8° ring, closer than" in refusal.detail


def test_the_most_a_ring_keeps_apart_is_named_and_none_when_not_even_two():
    """The final re-review's m7: the refusal names the fix, the largest set size the ring at its
    least keeps apart. A 0.4° ring keeps no two 1° discs apart (0.80° across a diameter)."""
    (refusal,) = [f for f in beyond_range(_ring(0.4), {"set_size": 13}) if f.blocking]

    assert ", where not even two stay apart; that breaks the run" in refusal.detail


def test_an_array_shown_by_an_update_or_among_a_settings_choices_is_checked_too():
    """The final re-review's m3: `_shown_arrays` reads an array an `Update` shows, and one among
    a setting's choices, beside one a `Show` writes; each is held to its set size's highest at
    load (`unbounded-set-size`) and past it (`overlapping-objects`)."""
    unbounded = Param("set_size", unit="objects", low=2)
    array = Array(n=P("set_size"), radius=8.0, target=0)
    updated = Trial(start="s", params=[unbounded], states=[State("s", enter=[
        Show(Stimulus("x", at=(0.0, 0.0), looks=Disc(size=1.0))), Update("x", looks=array)],
        go=[On(After(1.0), Outcome.NO_RESPONSE)])])
    chosen = Trial(start="s", params=[unbounded, Param(
        "display", unit="appearance", choices=(Disc(size=1.0), array))], states=[State("s", enter=[
            Show(Stimulus("x", at=(0.0, 0.0), looks=P("display")))],
        go=[On(After(1.0), Outcome.NO_RESPONSE)])])

    for trial in (updated, chosen):
        assert "unbounded-set-size" in codes(trial)
        bounded = Task({"s": replace(trial, params=[
            Param("set_size", unit="objects", low=2, high=12), *trial.params[1:]])}, default="s")
        assert [f.code for f in beyond_range(bounded, {"set_size": 1e9}) if f.blocking] == [
            "overlapping-objects"]


def test_a_set_size_with_a_choice_that_is_no_finite_number_is_refused_saying_how_to_fix_it():
    """The final re-review's m7: a set size whose choices include one that is no finite number
    has no highest (`_span`, failing closed), and its refusal names the fix."""
    trial = _ring(8.0).structures["s"]
    trial = replace(trial, params=[Param("set_size", unit="objects", choices=(2, math.inf))])

    (refusal,) = [f for f in check(trial) if f.code == "unbounded-set-size"]

    assert refusal.detail.endswith(
        "; 'set_size' offers a choice that is no finite number; give every choice as a finite "
        "number")


def test_the_least_separation_over_crossed_choices_is_the_least_over_every_pair_of_points():
    """The final re-review's m4: two windows each placed by choices on both axes were compared
    region by region, every pair of the crossed choices (40 choices an axis took over a second).
    In true visual angle (the PI, 2026-10-19) the least is the least over every pair of points,
    and the search for it never crosses forty choices an axis into 2.5 million pairs
    (`geometry.least_separation_deg`): the same answer as every pair, below with three and with
    forty."""
    xs, ys, xs2, ys2 = (-10.0, 3.0, 9.0), (-4.0, 6.0), (1.0, 12.0), (-9.0, 2.5, 7.0)
    declared = [Param("x", unit="deg", choices=xs), Param("y", unit="deg", choices=ys),
                Param("x2", unit="deg", choices=xs2), Param("y2", unit="deg", choices=ys2),
                Param("r", unit="deg", low=0.5, high=1.5)]
    a = Window("a", at=(P("x"), P("y")), radius=P("r"), on="fix")
    b = Window("b", at=(P("x2"), P("y2")), radius=1.0, on="fix")

    brute = min(_true_angle((ax, ay), (bx, by))
                for ax in xs for ay in ys for bx in xs2 for by in ys2)

    approach = checking._approach(a, b, {p.name: p for p in declared})
    assert (approach.gap, approach.reach) == (pytest.approx(brute, abs=1e-9), 2.5)
    # Per axis the least was hypot(2, 1), between (3°, 6°) and (1°, 7°).
    assert brute < math.hypot(2.0, 1.0)

    rng = random.Random(40)
    forty = [sorted(rng.uniform(-30.0, 30.0) for _ in range(40)) for _ in range(4)]
    declared = [Param(name, unit="deg", choices=tuple(chosen))
                for name, chosen in zip(("x", "y", "x2", "y2"), forty)]
    every = [np.array([_direction_of(x, y) for x in xs for y in ys])
             for xs, ys in ((forty[0], forty[1]), (forty[2], forty[3]))]
    dots = np.clip(every[0] @ every[1].T, -1.0, 1.0)

    gap, _, *_rest = checking._approach(a, b, {p.name: p for p in declared})

    assert gap == pytest.approx(math.degrees(math.acos(dots.max())), abs=1e-9)



def _two_lights(brightest: float) -> Task:
    """A disc lit by `disc`, over 10 to `brightest` cd/m², and a square by `square`, over 10 to
    50: the sRGB default's white is 80 cd/m²."""
    trial = Trial(
        start="on",
        params=[Param("disc", unit="cd/m2", low=10.0, high=brightest, start=20.0),
                Param("square", unit="cd/m2", low=10.0, high=50.0, start=20.0)],
        states=[State("on", enter=[
            Show(Stimulus("d", at=(-2.0, 0.0), looks=Disc(size=1.0, color=Gray(P("disc"))))),
            Show(Stimulus("s", at=(2.0, 0.0), looks=Square(size=1.0, color=Gray(P("square"))))),
        ], go=[On(After(1.0), Outcome.CORRECT)])],
    )
    return Task({"lights": trial}, default="lights")


def test_a_light_clipped_further_is_a_warning_and_one_newly_clipped_is_refused_naming_it():
    """The review's I5, for colors: the disc, which the panel clips at the top of its declared
    range, was accepted with the task (A20), so a value that only clips it further is a warning;
    one that makes the square too bright for the panel, which made it, is refused, naming it."""
    further = beyond_range(_two_lights(100.0), {"disc": 150.0}, calibration=SRGB)
    newly = beyond_range(_two_lights(100.0), {"square": 150.0}, calibration=SRGB)

    assert [f.blocking for f in further if f.code == "unrealizable-color"] == [False]
    (refusal,) = [f for f in newly if f.blocking]
    assert refusal.code == "unrealizable-color"
    # What a clip is about names the color as the task wrote it (Task 10's review, I1).
    assert refusal.detail.endswith(
        "(new with this value: Square asking for Gray(cd_m2=P(name='square')))")


def _two_discs() -> Task:
    """Two plain discs: one lit by `disc_a`, over 10-100 cd/m², which the sRGB default's
    80 cd/m² white clips at load, and one by `disc_b`, over 10-50, which it never clips."""
    trial = Trial(
        start="on",
        params=[Param("disc_a", unit="cd/m2", low=10.0, high=100.0, start=20.0),
                Param("disc_b", unit="cd/m2", low=10.0, high=50.0, start=20.0)],
        states=[State("on", enter=[
            Show(Stimulus("a", at=(-2.0, 0.0), looks=Disc(size=1.0, color=Gray(P("disc_a"))))),
            Show(Stimulus("b", at=(2.0, 0.0), looks=Disc(size=1.0, color=Gray(P("disc_b"))))),
        ], go=[On(After(1.0), Outcome.CORRECT)])],
    )
    return Task({"lights": trial}, default="lights")


def test_a_value_that_newly_clips_a_second_appearance_of_one_type_is_refused_naming_it():
    """Task 10's review, I1: a clip was about its appearance's type, so a disc a value newly
    clipped was "about" the other disc's clip, which the task was accepted with, and only a
    warning. A clip is about what asks for its light and the color as the task wrote it
    (`Finding.subjects`): `disc_b` newly clipped is refused, naming it -- at 150, and at 100,
    where its light is the very light `disc_a` already asks for -- while `disc_a` clipped
    further is a warning."""
    newly = beyond_range(_two_discs(), {"disc_b": 150.0}, calibration=SRGB)
    same_light = beyond_range(_two_discs(), {"disc_b": 100.0}, calibration=SRGB)
    further = beyond_range(_two_discs(), {"disc_a": 150.0}, calibration=SRGB)

    for found, value in ((newly, "150"), (same_light, "100")):
        (refusal,) = [f for f in found if f.blocking]
        assert refusal.code == "unrealizable-color"
        assert refusal.detail.startswith(f"with 'disc_b' at {value}, outside its declared range: ")
        assert refusal.detail.endswith(
            "(new with this value: Disc asking for Gray(cd_m2=P(name='disc_b')))")
    # The light both ask for at 100 is said once, naming the disc once (`_clips`).
    (refusal,) = [f for f in same_light if f.blocking]
    assert refusal.detail.count("Disc asks for xyY(x=0.3127, y=0.329, Y=100.0)") == 1
    assert "Disc and Disc" not in refusal.detail
    assert [(f.code, f.blocking) for f in further] == [
        ("outside-range", False), ("unrealizable-color", False)]


def _two_contrasts(make) -> Task:
    """Two stimuli `make` makes on a 60 cd/m² background: one at contrast `strong`, over 0-0.5,
    whose brightest light, 90 cd/m², the sRGB default's 80 cd/m² white clips at load, and one at
    `weak`, over 0-0.2, whose 72 cd/m² it never clips."""
    trial = Trial(
        start="on",
        background=Gray(60.0),
        params=[Param("strong", unit="contrast", low=0.0, high=0.5, start=0.1),
                Param("weak", unit="contrast", low=0.0, high=0.2, start=0.1)],
        states=[State("on", enter=[
            Show(Stimulus("s", at=(-3.0, 0.0), looks=make(P("strong")))),
            Show(Stimulus("w", at=(3.0, 0.0), looks=make(P("weak")))),
        ], go=[On(After(1.0), Outcome.CORRECT)])],
    )
    return Task({"contrasts": trial}, default="contrasts")


def test_a_value_that_newly_clips_a_second_contrast_of_one_type_is_refused_naming_it():
    """Task 10's review, I1, for the lights a contrast makes (`_modulation_faults`): such a clip is
    about what asks for it with its contrast and mean as the task wrote them, so `weak` at 0.5,
    whose light is the very light `strong` already makes, is refused, naming it -- a disc's Weber
    contrast and a grating's Michelson alike."""
    for make, written in (
        (lambda c: Disc(size=1.0, contrast=Weber(c)), "Disc asking for Weber(value=P(name='weak'))"),
        (lambda c: Grating(contrast=Michelson(c)),
         "Grating asking for Michelson(value=P(name='weak')) about its background"),
    ):
        found = beyond_range(_two_contrasts(make), {"weak": 0.5}, calibration=SRGB)

        (refusal,) = [f for f in found if f.blocking]
        assert refusal.code == "unrealizable-color"
        assert refusal.detail.endswith(f"(new with this value: {written})"), written


def test_an_overlap_new_in_one_structure_is_refused_though_another_has_one_of_the_same_names():
    """What a finding is about is named by its structure in a task of several (`check_task`): two
    structures whose windows share their names, one overlapping at the declared extreme and one
    not, widened until the second overlaps too -- that overlap is new, and refused."""
    def windows(far: float) -> Trial:
        return two_windows((0.0, 0.0), P("fix_window"), (far, 0.0), 2.0,
                           params=[Param("fix_window", unit="deg", low=0.5, high=5.0, start=1.0)])
    task = Task({"near": windows(6.0), "far": windows(10.0)}, default="near")

    found = beyond_range(task, {"fix_window": 9.0})

    (refusal,) = [f for f in found if f.blocking]
    assert refusal.code == "overlapping-windows" and "in structure 'far'" in refusal.detail


def test_a_finding_that_breaks_a_run_and_names_nothing_it_is_about_is_refused(monkeypatch):
    """`beyond_range` fails closed (Task 10's review, M4): a finding of `BREAKS_A_RUN` the widening
    adds that names nothing it is about cannot be shown to be about something the task was
    accepted with, so it is refused. No check gives one today; one that forgot its subjects must
    not pass as a warning."""
    declared = _windows_task(3.0)
    collide = Finding("overlapping-windows", "two windows collide", blocking=False,
                      accepted_in=SESSION_KINDS)
    monkeypatch.setattr(checking, "check_task",
                        lambda task, *a, **k: [] if task is declared else [collide])

    found = beyond_range(declared, {"fix_window": 5.0})

    assert [(f.code, f.blocking) for f in found] == [
        ("outside-range", False), ("overlapping-windows", True)]
    assert found[1].detail == "with 'fix_window' at 5, outside its declared range: two windows collide"


# --- A setting with one bound, in the checks that refuse (Task 10's review, fix round 2) ------


def _stereogram(correlation: Param) -> Task:
    """A random-dot stereogram whose correlation is `correlation`, on the stereoscope."""
    trial = Trial(
        start="on",
        view="stereoscope",
        params=[correlation],
        states=[State("on", enter=[
            Show(Stimulus("rds", at=(0.0, 0.0), looks=RDS(correlation=P(correlation.name)))),
        ], go=[On(After(1.0), Outcome.CORRECT)])],
    )
    return Task({"stereogram": trial}, default="stereogram")


def test_a_correlation_with_one_bound_is_judged_at_its_start_and_refused_past_one_where_set():
    """The fix round's concern 1: `_widest` read a setting with one bound as 0 to 0, so a
    correlation declared up to 1 alone passed at load, though a console could send it any value
    below, unchecked; the PI kept its refusal at load on 2026-10-14 (I4). **Since the console
    settings plan's Task 4 an open side is judged at the setting's start** (the design's §4: every
    limit that stays is hard, so a side is left open where nothing cannot be), so it loads at its
    0.5, and a value no stereogram can hold is refused where it is set (`check.laid_out`: a
    refusal the structure's checks newly give at the values): at -2, naming the value. Past its
    one bound it is refused first (`past-limit`), and the widened checks still say what they
    said. A correlation declared over [-0.5, 0.5] passes at load, and sent at 0.9 is refused only
    as past its limit."""
    one_bound = _stereogram(Param("c", unit="r", high=1.0, start=0.5))
    control = _stereogram(Param("c", unit="r", low=-0.5, high=0.5, start=0.2))

    assert "impossible-correlation" not in {f.code for f in check_task(one_bound)}
    (refusal,) = [f for f in checking.laid_out(one_bound, {"c": -2.0}) if f.blocking]
    (widened_refusal,) = [f for f in beyond_range(one_bound, {"c": 2.0}) if f.blocking]

    assert refusal.code == "impossible-correlation"
    assert refusal.detail.startswith("state 'on' shows a stereogram whose correlation reaches -2")
    assert widened_refusal.code == "impossible-correlation"
    assert widened_refusal.detail.startswith(
        "with 'c' at 2, outside its declared range: state 'on' shows a stereogram whose "
        "correlation reaches 2")
    assert not [f for f in checking.laid_out(one_bound, {"c": 0.9}) if f.blocking]
    assert "impossible-correlation" not in {f.code for f in check_task(control)}
    assert [(f.code, f.blocking) for f in beyond_range(control, {"c": 0.9})] == [
        ("outside-range", False)]


def _targeted(target: Param) -> Task:
    """Four objects on a ring 8° out, the target the one `target` indexes."""
    trial = Trial(
        start="search",
        params=[target],
        windows=[ObjectWindows(of="search", radius=1.0)],
        states=[State("search", enter=[Show(Stimulus("search", at=(0.0, 0.0), looks=Array(
            n=4, radius=8.0, target=P(target.name))))], go=[
            On(SaccadeTo("search.target"), Outcome.CORRECT),
            On(After(1.0), Outcome.NO_RESPONSE),
        ])],
    )
    return Task({"search": trial}, default="search")


def test_a_target_index_with_one_bound_is_judged_at_its_start_and_refused_past_the_array_where_set():
    """The fix round's concern 1, for an array: a target index declared up to 1 alone was read as
    0 to 0, so it passed at load, though a console could send it below 0, unchecked, where the
    target window is none of the objects; the PI kept its refusal at load on 2026-10-14 (I4).
    **Since the console settings plan's Task 4 its open side is judged at its start** (the
    design's §4), so it loads at its 0, and an index no object holds is refused where it is set
    (`check.laid_out`): -1, or 6 past four objects, naming the value. One declared over [0, 1]
    passes at load, and sent at 3 is refused only as past its limit, the widened checks finding
    nothing more. A set size with no lowest and no start is read as declared, from 0."""
    one_bound = _targeted(Param("ti", unit="index", high=1, start=0))
    control = _targeted(Param("ti", unit="index", low=0, high=1, start=0))

    assert "target-outside-array" not in {f.code for f in check_task(one_bound)}
    (below,) = [f for f in checking.laid_out(one_bound, {"ti": -1}) if f.blocking]
    (past,) = [f for f in checking.laid_out(_targeted(Param("ti", unit="index", low=0, start=0)),
                                            {"ti": 6}) if f.blocking]

    assert below.code == past.code == "target-outside-array"
    assert below.detail.startswith(
        "state 'search' shows an array of as few as 4 objects with a target index reaching -1")
    assert past.detail.startswith(
        "state 'search' shows an array of as few as 4 objects with a target index reaching 6")
    assert "target-outside-array" not in {f.code for f in check_task(control)}
    assert [(f.code, f.blocking) for f in beyond_range(control, {"ti": 3})] == [
        ("outside-range", False)]
    sized = replace(control.structures["search"], params=[
        *control.params, Param("n", unit="objects", high=6)])
    sized = replace(sized, states=[replace(sized.states[0], enter=[Show(Stimulus(
        "search", at=(0.0, 0.0), looks=Array(n=P("n"), radius=8.0, target=P("ti"))))])])
    (fewest,) = [f for f in check(sized) if f.code == "target-outside-array"]
    assert fewest.detail.startswith("state 'search' shows an array of as few as 0 objects")
    assert fewest.detail.endswith("; 'n' declares no lowest; declare both limits")


def test_a_target_index_or_a_correlation_with_no_highest_is_judged_at_its_start():
    """The PI's answer of 2026-10-14 (the final review's I4: "Refuse at load") covered either
    missing limit. **Since the console settings plan's Task 4 an open side is judged at the
    setting's start** (the design's §4): a target index from 0 alone and a correlation from -1
    alone load at their starts, and what no array or stereogram can hold is refused where it is
    set (`check.laid_out`): an index of 4 on four objects, a correlation of 1.5."""
    targeted = _targeted(Param("ti", unit="index", low=0, start=0))
    stereogram = _stereogram(Param("c", unit="r", low=-1.0, start=0.5))

    assert "target-outside-array" not in {f.code for f in check_task(targeted)}
    assert "impossible-correlation" not in {f.code for f in check_task(stereogram)}
    assert [f.code for f in checking.laid_out(targeted, {"ti": 4}) if f.blocking] == [
        "target-outside-array"]
    assert [f.code for f in checking.laid_out(stereogram, {"c": 1.5}) if f.blocking] == [
        "impossible-correlation"]

def _set_size(declared: Param) -> Trial:
    """`_windowless`'s array of 1° discs on a ring 8-12° out, its set size declared as
    `declared`."""
    trial = _windowless(6).structures["search"]
    return replace(trial, params=[declared if p.name == "set_size" else p for p in trial.params])


def test_a_set_size_declared_with_no_highest_is_refused_at_load_naming_it():
    """The PI's answer of 2026-10-14 (the final review's I4), asked of "how many items the array
    has" with a limit missing: "Refuse at load". A set size declared from 2 alone, or with neither
    limit, can be any number a console sends, inside its range, so the check widened to a value
    past its highest never runs -- and a run builds every object and its window before a trial's
    first frame, so a large enough set size stalls it (the final fix wave's concern 1). Refused,
    naming the setting, its open side and the fix; with neither limit, its open lowest is
    `target-outside-array`'s to name. A set size declared with both limits, or by choices, loads."""
    (open_high,) = [f for f in check(_set_size(Param("set_size", unit="objects", low=2)))
                    if f.code == "unbounded-set-size"]
    (neither,) = [f for f in check(_set_size(Param("set_size", unit="objects")))
                  if f.code == "unbounded-set-size"]

    assert open_high.blocking and open_high.detail.startswith(
        "array 'search' can be shown with any number of objects: its set size has no declared "
        "highest")
    for refusal in (open_high, neither):
        assert refusal.detail.endswith("; 'set_size' declares no highest; declare both limits")
    for loads in (Param("set_size", unit="objects", low=2, high=6),
                  Param("set_size", unit="objects", choices=(2, 6))):
        assert "unbounded-set-size" not in codes(_set_size(loads))
