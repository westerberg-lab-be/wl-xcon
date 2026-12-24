"""Judging a calibration hold, and choosing the next dot (`wl_xcon.calblock`).

The eye-calibration block's design, sections 2, 3, 4 and 9: a hold is judged for each eye by itself;
a dot is worked until each eye has its holds there or is done with it; the block always ends; a
first-ever session is started by key; and a rerun takes one hold a dot and then the worst. Fed by
hand, but for the last tests, where a simulated eye with real optics plays the calibration task.
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import pytest

from _rig import DIRECT
from wl_xcon import calblock, simeye
from wl_xcon.calblock import Ask, Chooser, Judged, Settings, judge
from wl_xcon.calibration import DotHold, EyeMap, Mapping, Model, constellation, fit_holds
from wl_xcon.cli import _load_task
from wl_xcon.eye import EyeReading, Sample, SourceFacts, lost
from wl_xcon.geometry import separation_deg
from wl_xcon.run import Recorded, run_trial
from wl_xcon.task import Outcome

FRAME = 1 / 240
#: The samples of 0.3 s.
COUNT = 72


DOTS = constellation(DIRECT)
CENTER = (0.0, 0.0)
FAR = (10.8375, 0.0)
NEAR = (7.0, 0.0)
OUTER = {dot for dot in DOTS if separation_deg(0.0, 0.0, *dot) > 10.0}
CIRCLE = [(7.0, 0.0), (0.0, 7.0), (-7.0, 0.0), (0.0, -7.0)]

FACTS = SourceFacts("a tracker")
STRAIGHT = EyeMap(Model.AFFINE, (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), 1.0, 0.0, 19)
MAPPED = Mapping(1, DOTS, STRAIGHT, STRAIGHT)
UNMAPPED = Mapping(0, DOTS)
SETTINGS = Settings()


# ---------------------------------------------------------------------------
# The end of a circle and of a pass, asked by themselves and first: with either doing nothing,
# `Chooser.next` never returns, so any test that plays a block would hang and say nothing.
# ---------------------------------------------------------------------------


def test_a_circle_with_no_map_goes_around_again_and_with_one_the_passes_begin():
    chooser = Chooser(DOTS, SETTINGS, 1, "first", UNMAPPED)
    chooser._queue = []
    chooser._end_of_circle()
    assert chooser._rough and chooser._queue == [CENTER, *CIRCLE]
    chooser._mapped, chooser._queue = True, []
    chooser._end_of_circle()
    assert not chooser._rough and chooser._queue[0] == CENTER
    assert sorted(chooser._queue) == sorted(DOTS)


def test_a_pass_ends_in_the_next_ones_dots_or_in_the_end_of_the_block():
    chooser = Chooser(DOTS, SETTINGS, 1, "usual", MAPPED)
    chooser._queue = []
    chooser._end_of_pass()
    assert chooser.passes == 1 and not chooser.ended and sorted(chooser._queue) == sorted(DOTS)
    chooser._skipped, chooser._queue = set(DOTS), []
    chooser._end_of_pass()
    assert chooser.passes == 2 and chooser.ended == calblock.ALL_DONE


# ---------------------------------------------------------------------------
# Judging a hold
# ---------------------------------------------------------------------------


def _reading(raw) -> EyeReading:
    return EyeReading(1, (0.0, 0.0), 1.0, raw, (0.0, 0.0))


def _samples(raws, also_lost: int = 0) -> list:
    """Samples whose left eye reads `raws` and then is lost; the right always reads (9, 9)."""
    other = _reading((9.0, 9.0))
    return ([Sample(0.0, _reading(raw), other) for raw in raws]
            + [Sample(0.0, lost("P4 lost"), other)] * also_lost)


def _judged(raws, also_lost: int = 0, mapping=MAPPED, facts=FACTS, **settings) -> Judged:
    return judge(_samples(raws, also_lost), "left", mapping, facts, Settings(**settings))


def test_a_good_hold_gives_the_median_of_its_last_samples():
    """The median, each axis alone, so one sample far off moves nothing; and the eye asked for."""
    raws = [(0.001 * i, 1.0 - 0.001 * i) for i in range(COUNT - 1)] + [(20.0, -20.0)]
    judged = _judged(raws)
    assert judged.good and judged.why == "" and not judged.no_signal
    assert judged.raw == (pytest.approx(0.0355), pytest.approx(0.9645))
    assert judged.valid_share == 1.0
    assert judge(_samples(raws), "right", MAPPED, FACTS, SETTINGS).raw == (9.0, 9.0)


def test_half_valid_passes_and_less_does_not():
    half = _judged([(1.0, 2.0)] * 36, also_lost=36)
    assert (half.good, half.raw, half.why, half.valid_share) == (True, (1.0, 2.0), "", 0.5)
    less = _judged([(1.0, 2.0)] * 35, also_lost=37)
    assert (less.good, less.raw, less.why) == (False, (1.0, 2.0), "half its samples lost")
    assert less.valid_share == 35 / 72 and not less.no_signal
    assert _judged([(1.0, 2.0)] * 35, also_lost=37, least_valid=0.4).good


def _about(x: float, y: float, away: float) -> list:
    """Samples half at `away` to the left of (x, y) and half to its right: each that far from their
    median."""
    return [(x - away, y), (x + away, y)] * (COUNT // 2)


def test_steady_is_half_a_degree_and_asked_only_with_a_map():
    assert _judged(_about(0.0, 0.0, 0.5)).good
    unsteady = _judged(_about(0.0, 0.0, 0.51))
    assert (unsteady.good, unsteady.why, unsteady.raw) == (False, "not steady", (0.0, 0.0))
    assert _judged(_about(0.0, 0.0, 0.51), steady_deg=0.6).good
    # With no map a raw unit is no degree, so there is nothing to ask: no map at all, or none for
    # this eye.
    assert _judged(_about(0.0, 0.0, 5.0), mapping=UNMAPPED).good
    assert _judged(_about(0.0, 0.0, 5.0), mapping=Mapping(1, DOTS, None, STRAIGHT)).good


def test_steady_is_in_true_degrees_through_the_map():
    doubled = EyeMap(Model.AFFINE, (0.0, 2.0, 0.0), (0.0, 0.0, 2.0), 1.0, 0.0, 19)
    assert _judged(_about(0.0, 0.0, 0.26), mapping=Mapping(1, DOTS, doubled)).why == "not steady"
    # 0.51 across, 15 up, is under half a degree at the eye.
    assert separation_deg(0.0, 15.0, 0.51, 15.0) < 0.5
    assert _judged(_about(0.0, 15.0, 0.51)).good
    # It is the median distance: a third of the samples far off does not make it unsteady.
    assert _judged([(0.0, 0.0)] * 48 + [(5.0, 0.0)] * 24).good


@pytest.mark.parametrize("raw", [
    (1e100, 0.0), (0.0, -1e100),
    # Through a curved map its square is past a float.
    (1e200, 0.0), (math.inf, 0.0),
    # A whole turn away, where the angle comes round to straight ahead again.
    (360.0, 0.0), (180.0, 180.0),
])
def test_a_huge_reading_is_not_plausible(raw):
    """XC-457: one such hold among 45 made a ruined map with no finding."""
    curved = EyeMap(Model.SECOND_ORDER, (0.0, 1.0, 0.0, 1e-9, 0.0, 0.0),
                    (0.0, 0.0, 1.0, 0.0, 0.0, 0.0), 1.0, 0.0, 19)
    for eye_map in (STRAIGHT, curved):
        judged = _judged([raw] * COUNT, mapping=Mapping(1, DOTS, eye_map))
        assert (judged.good, judged.why) == (False, "not plausible")


def test_a_reading_that_is_no_number_is_refused_with_no_map_too():
    """Two readings near a float's largest have no median."""
    judged = _judged([(1.7e308, 0.0)] * COUNT, mapping=UNMAPPED)
    assert (judged.good, judged.why) == (False, "not plausible")
    assert not _judged([(math.nan, 0.0)] * COUNT, mapping=UNMAPPED).good


def test_a_reading_no_camera_could_give_is_refused_with_no_map_and_no_declared_range():
    """XC-457's open corner, closed in Task 8: with no map in force (a first session's first dots)
    and no range declared, a reading of a million units or more on an axis is no camera's; at the
    limit and below it, the hold stands. A declared range is the tracker's own word instead."""
    limit = calblock.RAW_POSSIBLE
    for raw in ((limit * 1.01, 0.0), (0.0, -limit * 2)):
        judged = _judged([raw] * COUNT, mapping=UNMAPPED)
        assert (judged.good, judged.why) == (False, "not plausible"), raw
    assert _judged([(limit, -limit)] * COUNT, mapping=UNMAPPED).good
    ranged = replace(FACTS, raw_range=(-1e7, 1e7))
    assert _judged([(limit * 2, 0.0)] * COUNT, mapping=UNMAPPED, facts=ranged).good


def test_twenty_five_degrees_is_the_edge():
    assert _judged([(25.0, 0.0)] * COUNT).good and _judged([(0.0, -25.0)] * COUNT).good
    assert _judged([(25.1, 0.0)] * COUNT).why == "not plausible"
    # The true angle, not each axis by itself; through the shift in force; and the limit given.
    assert _judged([(20.0, 20.0)] * COUNT).why == "not plausible"
    shifted = Mapping(2, DOTS, STRAIGHT, offsets=((1.0, 0.0), (0.0, 0.0)))
    assert _judged([(24.5, 0.0)] * COUNT, mapping=shifted).why == "not plausible"
    assert _judged([(25.1, 0.0)] * COUNT, plausible_deg=30.0).good
    # Whatever the angle's last digit does.
    for tenths in range(1, 500):
        edge = tenths / 10
        assert _judged([(0.0, edge)] * COUNT, plausible_deg=edge).good, edge


def test_a_declared_range_is_kept():
    facts = SourceFacts("a tracker", raw_range=(-2.0, 2.0))
    for mapping in (MAPPED, UNMAPPED):
        for raw in ((2.1, 0.0), (0.0, 2.1), (-2.1, 0.0)):
            judged = _judged([raw] * COUNT, mapping=mapping, facts=facts)
            assert (judged.good, judged.why) == (False, "outside the tracker's range")
        assert _judged([(2.0, -2.0)] * COUNT, mapping=mapping, facts=facts).good


def test_no_signal_is_no_usable_sample_at_all():
    none = _judged([], also_lost=COUNT)
    assert (none.good, none.raw, none.no_signal, none.valid_share) == (False, None, True, 0.0)
    one = _judged([(1.0, 1.0)], also_lost=COUNT - 1)
    assert (one.good, one.no_signal) == (False, False)
    assert none.why == one.why == "half its samples lost"
    # A trial that ended before a sample came.
    assert judge([], "left", MAPPED, FACTS, SETTINGS).no_signal


@pytest.mark.parametrize("field, value", [
    ("holds_per_dot", 0), ("holds_per_dot", 2.5), ("holds_per_dot", True), ("window_deg", 0.0),
    ("window_deg", math.nan), ("first_window_deg", "8"), ("read_last_s", 0.0),
    ("least_valid", 1.1), ("least_valid", -0.1), ("steady_deg", 0.0), ("plausible_deg", math.inf),
    ("out_of_reach_tries", 0), ("out_of_reach_past_deg", -1.0), ("never_held_tries", 0),
    ("early", 1), ("early_holds", 0), ("early_moved_deg", -0.1), ("good_deg", 0.0),
    ("fair_deg", 0.4), ("rerun_holds", 0), ("rerun_worst", 0),
])
def test_a_setting_that_cannot_be_is_refused_by_name(field, value):
    with pytest.raises(ValueError, match=field):
        replace(SETTINGS, **{field: value})


def test_the_settings_start_as_the_design_says():
    assert SETTINGS == Settings(
        holds_per_dot=5, window_deg=4.0, first_window_deg=8.0, read_last_s=0.3, least_valid=0.5,
        steady_deg=0.5, plausible_deg=25.0, out_of_reach_tries=3, out_of_reach_past_deg=8.0,
        never_held_tries=10, early=True, early_holds=2, early_moved_deg=0.1, good_deg=0.5,
        fair_deg=1.0, rerun_holds=1, rerun_worst=6)


# ---------------------------------------------------------------------------
# Choosing the next dot
# ---------------------------------------------------------------------------

NO_SIGNAL = Judged(False, None, "half its samples lost", 0.0, True)
REFUSED = Judged(False, (0.0, 0.0), "not steady", 1.0, False)


def _good(dot, dx: float = 0.0, dy: float = 0.0) -> Judged:
    return Judged(True, (dot[0] + dx, dot[1] + dy), "", 1.0, False)


def _chooser(mode: str = "usual", seed: int = 3, start=None, aside=(), **settings) -> Chooser:
    if start is None:
        start = UNMAPPED if mode == "first" else MAPPED
    return Chooser(DOTS, Settings(**settings), seed, mode, start, aside)


def _play(chooser: Chooser, answer=None, most: int = 400) -> list:
    """Plays until the chooser asks no more, or `most` tries: what it asked. `answer` gives an
    ask's left and right eye; `None` is a good hold of each."""
    asked = []
    while len(asked) < most:
        ask = chooser.next()
        if ask is None:
            break
        asked.append(ask)
        left, right = (_good(ask.dot),) * 2 if answer is None else answer(ask.dot)
        chooser.tried(left, right, True, False)
    return asked


def _state(chooser: Chooser, dot):
    return next(state for state in chooser.dots() if state.dot == dot)


def _until(chooser: Chooser, dot, left: Judged, right: Judged) -> None:
    """Plays good holds until `dot` is asked, and there gives `left` and `right`."""
    while True:
        ask = chooser.next()
        assert ask is not None, f"{dot} was not asked"
        if ask.dot == dot:
            chooser.tried(left, right, True, False)
            return
        chooser.tried(_good(ask.dot), _good(ask.dot), True, False)


def test_the_center_comes_first_then_every_dot_once_a_pass():
    asked = _play(_chooser(early=False), most=19)
    assert asked[0] == Ask(CENTER, 8.0, False)
    assert {ask.window_deg for ask in asked[1:]} == {4.0} and not any(a.by_key for a in asked)
    assert sorted(ask.dot for ask in asked) == sorted(DOTS)
    assert _play(_chooser(early=False), most=19) == asked
    assert _play(_chooser(early=False, seed=4), most=19) != asked
    # Every pass is shuffled again, and shows each dot once.
    chooser = _chooser(early=False)
    _play(chooser, most=19)
    second = _play(chooser, most=19)
    assert sorted(ask.dot for ask in second) == sorted(DOTS)
    assert [ask.dot for ask in second] != [ask.dot for ask in asked]


def test_the_center_keeps_its_wide_window_until_the_map_is_set_by_today():
    """A moved chair is found at the center; a dot elsewhere is never asked through a window that
    would hold its neighbor."""
    chooser = _chooser()
    chooser.next()
    chooser.tried(REFUSED, REFUSED, True, False)
    asked = _play(chooser, lambda dot: (REFUSED, REFUSED), most=40)
    assert {ask.window_deg for ask in asked if ask.dot == CENTER} == {8.0}
    assert {ask.window_deg for ask in asked if ask.dot != CENTER} == {4.0}
    # A map from today's other dots does as well as the center's own hold.
    chooser = _chooser()
    chooser.next()
    chooser.tried(REFUSED, REFUSED, True, False)
    _play(chooser, most=18)
    assert {ask.window_deg for ask in _play(chooser, most=19)} == {4.0}
    # And its own hold does, though no map came of the pass.
    chooser = _chooser()
    _play(chooser, lambda dot: (_good(dot),) * 2 if dot == CENTER else (REFUSED, REFUSED), most=19)
    assert not chooser.new_map
    assert Ask(CENTER, 4.0, False) in _play(chooser, lambda dot: (REFUSED, REFUSED), most=19)


def test_asking_again_before_the_try_gives_the_same_dot():
    chooser = _chooser()
    assert chooser.next() == chooser.next()
    chooser.tried(_good(CENTER), _good(CENTER), True, False)
    with pytest.raises(RuntimeError, match="no dot was asked"):
        chooser.tried(_good(CENTER), _good(CENTER), True, False)


def test_a_dot_is_done_at_five_good_holds_of_each_eye():
    chooser = _chooser(early=False)
    for _ in range(4):
        _until(chooser, NEAR, _good(NEAR), _good(NEAR))
    _until(chooser, NEAR, _good(NEAR), REFUSED)
    state = _state(chooser, NEAR)
    assert (state.left, state.right, state.need, state.closed) == (5, 4, 5, "")
    _until(chooser, NEAR, _good(NEAR), _good(NEAR))
    state = _state(chooser, NEAR)
    assert (state.left, state.right, state.closed) == (6, 5, "done")
    assert chooser.next() is None and chooser.ended == "every dot is done"


def test_a_hold_counts_when_it_was_completed_or_taken_by_key():
    """Good samples from a hold the animal broke off are no hold; a person's key makes them one."""
    chooser = _chooser()
    for completed, by_hand, count in ((False, False, 0), (False, True, 1), (True, False, 2)):
        while chooser.next().dot != CENTER:
            chooser.tried(_good(CENTER), _good(CENTER), False, False)
        chooser.tried(_good(CENTER), _good(CENTER), completed, by_hand)
        assert _state(chooser, CENTER).left == count


def _tries(chooser: Chooser, dot, judged: list) -> str:
    """Gives `dot`'s left eye each of `judged` in turn, its right a refusal: how it stands after."""
    for left in judged:
        _until(chooser, dot, left, REFUSED)
    return chooser._shut[dot][0]


def test_three_tries_with_no_signal_set_a_far_dot_aside():
    good = _good(FAR)
    assert _tries(_chooser(early=False), FAR, [NO_SIGNAL] * 2) == ""
    assert _tries(_chooser(early=False), FAR, [NO_SIGNAL] * 3) == "out of the tracker's reach"
    assert _tries(_chooser(early=False), FAR, [NO_SIGNAL] * 2 + [good] + [NO_SIGNAL] * 2) == ""
    # A try with some signal breaks the row too; and nearer than 8 degrees there is no such rule.
    assert _tries(_chooser(early=False), FAR, [NO_SIGNAL] * 2 + [REFUSED] + [NO_SIGNAL] * 2) == ""
    assert _tries(_chooser(early=False), NEAR, [NO_SIGNAL] * 3) == ""
    # Both limits are settings.
    assert _tries(_chooser(early=False, out_of_reach_past_deg=6.0, out_of_reach_tries=2), NEAR,
                  [NO_SIGNAL] * 2) == "out of the tracker's reach"


def test_a_dot_set_aside_for_one_eye_is_worked_for_the_other():
    chooser = _chooser(early=False)
    for _ in range(3):
        _until(chooser, FAR, NO_SIGNAL, _good(FAR))
    assert _state(chooser, FAR).closed == ""
    for _ in range(2):
        _until(chooser, FAR, NO_SIGNAL, _good(FAR))
    state = _state(chooser, FAR)
    assert (state.left, state.right, state.closed) == (0, 5, "done")
    both = _chooser(early=False)
    for _ in range(3):
        _until(both, FAR, NO_SIGNAL, NO_SIGNAL)
    assert _state(both, FAR).closed == "out of the tracker's reach"
    assert FAR not in {ask.dot for ask in _play(both)}


def test_ten_failed_tries_close_a_near_dot_as_never_held():
    """A sum over the block, not in a row."""
    chooser = _chooser(early=False)
    for index in range(10):
        if index == 5:
            _until(chooser, NEAR, _good(NEAR), _good(NEAR))
        assert _state(chooser, NEAR).closed == ""
        _until(chooser, NEAR, REFUSED, NO_SIGNAL)
    state = _state(chooser, NEAR)
    assert (state.left, state.right, state.closed) == (1, 1, "never held")
    assert chooser.next() is None and chooser.ended == "every dot is done"


def test_an_eye_with_its_holds_fails_no_more_tries():
    """Asked for a sixth hold later, it is not given up for what it did after its fifth."""
    chooser = _chooser(early=False, never_held_tries=4)
    for count in range(5):
        _until(chooser, NEAR, _good(NEAR), REFUSED if count < 3 else _good(NEAR))
    for _ in range(3):
        _until(chooser, NEAR, REFUSED, _good(NEAR))
    assert _state(chooser, NEAR).closed == "done" and chooser._failed[NEAR] == [0, 3]
    chooser.settings = replace(chooser.settings, holds_per_dot=6)
    assert _state(chooser, NEAR).closed == ""


def test_a_block_the_animal_never_works_ends():
    chooser = _chooser()
    asked = _play(chooser, lambda dot: (REFUSED, REFUSED))
    assert len(asked) == 190 and chooser.ended == "every dot is done" and not chooser.new_map
    assert {state.closed for state in chooser.dots()} == {"never held"}


def test_an_eye_that_never_tracks_goes_out_of_service_after_the_first_pass():
    """Review Focus 2: without it, a dead eye costs ten tries at every dot."""
    def left_only(dot):
        return _good(dot), NO_SIGNAL

    chooser = _chooser(early=False)
    assert len(_play(chooser, left_only)) == 95
    assert chooser.ended == "every dot is done"
    left, right = chooser.fits()
    assert left.quality == "good" and right.quality == "no map" and right.map is None
    assert _state(chooser, CENTER).closed == "done"

    chooser.repeat(CENTER)
    assert chooser.ended == "" and chooser.next().dot == CENTER
    state = _state(chooser, CENTER)
    assert (state.left, state.right, state.need, state.closed) == (5, 0, 5, "")
    # Every dot is the eye's to work again, and an eye still dead is out again a pass later.
    asked = _play(chooser, left_only)
    assert sorted(ask.dot for ask in asked) == sorted(DOTS)
    assert chooser.ended == "every dot is done"

    # The eye that tracks stops the block early alone.
    assert len(_play(_chooser(), left_only)) == 38


def test_an_eye_brought_back_starts_afresh():
    chooser = _chooser(early=False, never_held_tries=2)
    _play(chooser, lambda dot: (_good(dot), NO_SIGNAL), most=19)
    assert chooser._out == [False, True]
    chooser.repeat(CENTER)
    _play(chooser, lambda dot: (_good(dot), REFUSED), most=19)
    assert {shut for _, shut in chooser._shut.values()} == {""}
    _play(chooser, lambda dot: (_good(dot), REFUSED), most=19)
    assert {shut for _, shut in chooser._shut.values()} == {"never held"}


def test_an_eye_tried_at_no_near_dot_is_not_judged():
    """Far dots alone say nothing of the eye: P4 may be out of reach there."""
    def left_only(dot):
        return _good(dot), NO_SIGNAL
    near = [dot for dot in DOTS if dot not in OUTER]
    chooser = _chooser(early=False)
    for dot in near:
        chooser.skip(dot)
    _play(chooser, left_only, most=8)
    assert chooser.next() is not None and chooser.passes == 1 and chooser._out == [False, False]
    # Nor again after it was brought back.
    chooser = _chooser(early=False)
    _play(chooser, left_only, most=19)
    assert chooser._out == [False, True]
    for dot in near:
        chooser.skip(dot)
    chooser.repeat(FAR)
    _play(chooser, left_only, most=8)
    assert chooser.next() is not None and chooser.passes == 2 and chooser._out == [False, False]


def test_an_eye_lost_after_the_rough_map_is_out_after_the_first_pass():
    chooser = _chooser("first")
    _play(chooser, most=5)
    _play(chooser, lambda dot: (_good(dot), NO_SIGNAL), most=19)
    assert chooser._out == [False, True]


def test_one_usable_sample_nearer_than_eight_degrees_keeps_an_eye_in_service():
    def right_seen_at(seen):
        return lambda dot: (_good(dot), REFUSED if dot == seen else NO_SIGNAL)

    near = _chooser(early=False)
    _play(near, right_seen_at(NEAR), most=19)
    assert near.next() is not None and not near._out[1]
    far = _chooser(early=False)
    _play(far, right_seen_at(FAR), most=19)
    assert far._out == [False, True]


def test_with_neither_eye_tracking_the_block_ends_after_one_pass():
    chooser = _chooser()
    assert len(_play(chooser, lambda dot: (NO_SIGNAL, NO_SIGNAL))) == 19
    assert chooser.ended == "every dot is done" and not chooser.new_map
    assert {state.closed for state in chooser.dots()} == {"never held"}


def _step_for(mean_deg: float) -> float:
    """How far across pass two's holds must land from pass one's for the two passes' maps to differ
    by `mean_deg` of true angle, on average. Two holds of a dot give their middle."""
    step = mean_deg
    for _ in range(20):
        moved = [separation_deg(x + at, y, x + at - step, y)
                 for x, y in DOTS for at in (0.0, 2.0 * step)]
        step *= mean_deg / (sum(moved) / len(moved))
    return step


def _moving(left_deg: float, right_deg: float):
    """Pass one on the dots, and pass two off them, so each eye's map moves by that much."""
    steps = [2.0 * _step_for(deg) if deg else 0.0 for deg in (left_deg, right_deg)]
    met: set = set()

    def answer(dot):
        again = dot in met
        met.add(dot)
        return tuple(_good(dot, step if again else 0.0) for step in steps)
    return answer


def test_it_stops_early_only_when_good_and_settled():
    still = _chooser()
    assert len(_play(still, _moving(0.09, 0.09))) == 38 and still.ended == "stopped early"
    for left, right in ((0.1, 0.1), (0.1, 0.0), (0.0, 0.15)):
        assert len(_play(_chooser(), _moving(left, right), most=39)) == 39, (left, right)
    assert len(_play(_chooser(early_moved_deg=0.2), _moving(0.1, 0.1))) == 38

    # One dot either eye has held once.
    for eye in (0, 1):
        met = []

        def once(dot, eye=eye, met=met):
            met.append(dot)
            answers = [_good(dot), _good(dot)]
            if dot == NEAR and met.count(NEAR) == 2:
                answers[eye] = REFUSED
            return answers
        assert len(_play(_chooser(), once, most=39)) == 39

    unending = _chooser(early=False)
    assert len(_play(unending)) == 95 and unending.ended == "every dot is done"
    assert len(_play(_chooser(early_holds=3))) == 57


def test_settled_is_against_the_last_pass_s_map_and_there_must_be_one():
    """One hold a dot is enough here, so only the map before decides."""
    assert len(_play(_chooser(early_holds=1))) == 38
    tries = []

    def nothing_at_first(dot):
        tries.append(dot)
        return (REFUSED, REFUSED) if len(tries) <= 19 else (_good(dot), _good(dot))
    assert len(_play(_chooser(early_holds=1), nothing_at_first)) == 57

    # Off by 0.15 from pass one's in both passes after it, and still between them.
    met: list = []

    def moved_once(dot):
        met.append(dot)
        return (_good(dot, (0.0, 0.3, 0.15)[met.count(dot) - 1]),) * 2
    assert len(_play(_chooser(), moved_once)) == 57


def _wrong_by(deg: float):
    """Where each dot is read wrong by `deg` one way or the other, so no map predicts it."""
    return {dot: deg * (-1) ** index for index, dot in enumerate(sorted(DOTS))}


def test_it_does_not_stop_early_on_an_eye_that_is_not_good():
    wrong = _wrong_by(0.7)
    chooser = _chooser()
    asked = _play(chooser, lambda dot: (_good(dot), _good(dot, wrong[dot])), most=39)
    assert len(asked) == 39 and chooser.fits()[1].quality == "fair"


def test_a_dot_no_longer_worked_does_not_hold_the_early_stop():
    """The eight outer dots out of reach, one skipped: the rest decide."""
    chooser = _chooser()
    chooser.skip(NEAR)
    asked = _play(chooser, lambda dot: (NO_SIGNAL, NO_SIGNAL) if dot in OUTER
                  else (_good(dot), _good(dot)))
    assert chooser.ended == "stopped early"
    assert len(asked) == 3 * 18


def test_the_first_session_asks_by_key_until_there_is_a_rough_map():
    chooser = _chooser("first")
    asked = []
    for _ in range(3):
        ask = chooser.next()
        assert not chooser.new_map
        asked.append((ask.dot, ask.by_key))
        chooser.tried(_good(ask.dot), _good(ask.dot), False, True)
    assert asked == [(CENTER, True), (CIRCLE[0], True), (CIRCLE[1], True)]
    assert chooser.new_map
    assert [fit.quality for fit in chooser.fits()] == ["not judged"] * 2
    for dot in CIRCLE[2:]:
        assert chooser.next() == Ask(dot, 4.0, False)
        chooser.tried(_good(dot), _good(dot), True, False)
    # The last of the circle: a map on all five.
    assert chooser.new_map and [fit.map.n_points for fit in chooser.fits()] == [5, 5]
    # The ordinary passes: all 19, the center first, the holds by key kept.
    assert _state(chooser, CENTER).left == 1
    first = _play(chooser, most=19)
    assert first[0] == Ask(CENTER, 4.0, False)
    assert sorted(ask.dot for ask in first) == sorted(DOTS) and not any(a.by_key for a in first)
    assert _state(chooser, CENTER).left == 2 and _state(chooser, FAR).left == 1
    # The rough map was no pass: two ordinary ones before the block may stop by itself.
    assert chooser.ended == "" and len(_play(chooser)) == 19 and chooser.ended == "stopped early"


def test_a_refused_hold_by_key_asks_the_next_dot_by_key_too():
    chooser = _chooser("first")
    asked = []
    while not chooser.new_map:
        ask = chooser.next()
        asked.append((ask.dot, ask.by_key))
        held = REFUSED if ask.dot == NEAR else _good(ask.dot)
        chooser.tried(held, held, False, True)
    assert asked == [(CENTER, True), (NEAR, True), (CIRCLE[1], True), (CIRCLE[2], True)]
    assert chooser.next() == Ask(CIRCLE[3], 4.0, False)


def test_the_circle_goes_round_again_for_the_dots_not_held():
    """Three held dots on one line make no map."""
    chooser = _chooser("first")
    answers = {CIRCLE[1]: REFUSED, CIRCLE[3]: REFUSED}
    asked = []
    for _ in range(6):
        ask = chooser.next()
        asked.append(ask.dot)
        held = answers.get(ask.dot) or _good(ask.dot)
        if len(asked) == 6:
            held = _good(ask.dot)
        assert ask.by_key
        chooser.tried(held, held, False, True)
    assert asked == [CENTER, *CIRCLE, CIRCLE[1]]
    assert chooser.new_map and chooser.next() == Ask(CIRCLE[3], 4.0, False)


def test_a_first_session_goes_by_key_whatever_map_it_is_given():
    """Its caller found none it can use."""
    assert _chooser("first", start=MAPPED).next() == Ask(CENTER, 8.0, True)
    # And a usual one with none, which no window could start.
    assert _chooser("usual", start=UNMAPPED).next() == Ask(CENTER, 8.0, True)


def test_one_eye_is_enough_for_the_rough_map():
    chooser = _chooser("first")
    for _ in range(3):
        dot = chooser.next().dot
        chooser.tried(NO_SIGNAL, _good(dot), False, True)
    assert chooser.new_map and [fit.map is None for fit in chooser.fits()] == [True, False]
    assert not chooser.next().by_key


def test_a_first_session_with_no_rough_map_goes_on_by_key_and_ends():
    chooser = _chooser("first")
    asked = _play(chooser, lambda dot: (REFUSED, REFUSED))
    assert len(asked) == 190 and all(ask.by_key for ask in asked)
    assert [ask.dot for ask in asked[:5]] == [CENTER, *CIRCLE]
    assert {ask.dot for ask in asked[:50]} == {CENTER, *CIRCLE}
    assert chooser.ended == "every dot is done"
    # The first map then comes from the others, and is put out as soon as there is one.
    chooser = _chooser("first")
    count = 0
    while not chooser.new_map:
        dot = chooser.next().dot
        held = REFUSED if dot in (CENTER, *CIRCLE) else _good(dot)
        chooser.tried(held, held, False, True)
        count += 1
    assert 52 < count < 60 and not chooser.next().by_key


def test_a_map_is_put_out_at_the_end_of_each_pass():
    chooser = _chooser(early=False)
    for index in range(1, 96):
        assert chooser.next() is not None
        assert chooser.new_map == (index > 1 and index % 19 == 1), index
        dot = chooser.next().dot
        chooser.tried(_good(dot), _good(dot), True, False)
    assert chooser.next() is None and chooser.new_map


def test_skip_and_repeat():
    chooser = _chooser(early=False)
    chooser.next()
    chooser.skip(CENTER)
    assert _state(chooser, CENTER).closed == "skipped" and chooser.next().dot != CENTER
    asked = [ask.dot for ask in _play(chooser, most=18)]
    assert CENTER not in asked
    chooser.repeat(CENTER)
    assert _state(chooser, CENTER).closed == "" and chooser.next().dot == CENTER

    # One set aside is worked afresh, its count of tries begun again.
    for _ in range(3):
        _until(chooser, FAR, NO_SIGNAL, NO_SIGNAL)
    assert _state(chooser, FAR).closed == "out of the tracker's reach"
    chooser.repeat(FAR)
    assert chooser.next().dot == FAR
    for closed in ("", "", "out of the tracker's reach"):
        _until(chooser, FAR, NO_SIGNAL, NO_SIGNAL)
        assert _state(chooser, FAR).closed == closed

    chooser = _chooser(early=False)
    for _ in range(10):
        _until(chooser, NEAR, REFUSED, REFUSED)
    assert _state(chooser, NEAR).closed == "never held"
    chooser.repeat(NEAR)
    _until(chooser, NEAR, REFUSED, REFUSED)
    assert _state(chooser, NEAR).closed == ""

    # One that is done is asked once more, and in this pass once only.
    _play(chooser)
    assert chooser.ended == "every dot is done"
    chooser.repeat(NEAR)
    assert (chooser.ended, _state(chooser, NEAR).need) == ("", 6)
    assert [ask.dot for ask in _play(chooser)] == [NEAR]
    assert chooser.ended == "every dot is done" and chooser.new_map

    for act in (chooser.skip, chooser.repeat):
        with pytest.raises(ValueError, match="no dot of this block"):
            act((1.0, 1.0))


def test_skipping_the_last_dot_of_a_pass_ends_it():
    chooser = _chooser(early=False)
    _play(chooser, most=18)
    last = chooser.next().dot
    chooser.skip(last)
    assert chooser.next().dot != last and chooser.new_map
    assert last not in {ask.dot for ask in _play(chooser, most=18)} and chooser.passes == 2


def test_a_dot_skipped_while_it_is_shown_still_counts_its_hold():
    chooser = _chooser()
    chooser.next()
    chooser.skip(CENTER)
    chooser.tried(_good(CENTER), _good(CENTER), True, False)
    state = _state(chooser, CENTER)
    assert (state.left, state.closed) == (1, "skipped")


def test_end_by_hand_keeps_the_fit_so_far():
    chooser = _chooser(early=False)
    _play(chooser, most=25)
    before = chooser.fits()
    chooser.end()
    assert chooser.ended == "ended by hand" and chooser.next() is None
    assert chooser.fits() == before and before[0].map.n_points == 19
    assert chooser.new_map
    # Ended while a dot is up, that dot's hold still counts.
    chooser.repeat(CENTER)
    chooser.next()
    chooser.end()
    count = _state(chooser, CENTER).left
    chooser.tried(_good(CENTER), _good(CENTER), True, False)
    assert _state(chooser, CENTER).left == count + 1
    assert chooser.next() is None and chooser.new_map
    with pytest.raises(RuntimeError, match="no dot was asked"):
        chooser.tried(_good(CENTER), _good(CENTER), True, False)
    nothing = _chooser()
    nothing.next()
    nothing.end()
    assert nothing.next() is None
    with pytest.raises(RuntimeError, match="no dot was asked"):
        nothing.tried(_good(CENTER), _good(CENTER), True, False)
    assert nothing.ended == "ended by hand" and not nothing.new_map
    # A block that ended by itself stays so.
    chooser = _chooser()
    _play(chooser)
    chooser.end()
    assert chooser.ended == "stopped early"


def _wrongly(wrong: dict):
    return lambda dot: (_good(dot, wrong[dot]), _good(dot, wrong[dot]))


def test_a_repeat_works_the_dots_short_of_their_holds_and_the_six_worst():
    """The design's section 7, choice 1: every hold kept; no other dot shown; each worst dot at
    most five holds more; over when those are done, the maps never good here."""
    wrong = _wrong_by(1.2)
    wrong[NEAR] *= 2.0
    chooser = _chooser(early=False)
    out, short = sorted(OUTER)[0], CENTER
    _play(chooser, lambda dot: (NO_SIGNAL,) * 2 if dot == out else _wrongly(wrong)(dot))
    assert chooser.ended == "every dot is done"
    assert chooser.fits()[0].quality in ("fair", "poor")
    # One hold short, as where a person ended the block, or raised the number meanwhile.
    for eye in (0, 1):
        chooser._good[short][eye] = 2
    before, misses = chooser.holds(), chooser._misses()
    chooser.again()
    rest = sorted((dot for dot in misses if dot != short), key=lambda dot: -misses[dot])
    asked = [ask.dot for ask in _play(chooser, _wrongly(wrong))]
    assert set(asked) == {short, *rest[:6]} and NEAR in asked
    assert asked.count(short) == 3 and {asked.count(dot) for dot in rest[:6]} == {5}
    assert _state(chooser, out).closed == "out of the tracker's reach"
    assert chooser.ended == "every dot is done" and chooser.new_map
    for had, has in zip(before, chooser.holds()):
        assert has[:len(had)] == had


def test_a_repeat_ends_at_the_first_pass_whose_maps_are_good():
    wrong = _wrong_by(1.2)
    chooser = _chooser(early=False, holds_per_dot=2)
    _play(chooser, _wrongly(wrong))
    chooser.settings = replace(chooser.settings, good_deg=5.0, fair_deg=6.0)
    chooser.again()
    assert len(_play(chooser, _wrongly(wrong))) == 6
    assert chooser.ended == "stopped early" and chooser.new_map


def test_a_repeat_goes_on_where_a_block_was_ended_by_hand():
    chooser = _chooser()
    _play(chooser, most=8)
    chooser.end()
    assert chooser.next() is None
    done = {hold.dot for hold in chooser.holds()[0]}
    chooser.again()
    first = [ask.dot for ask in _play(chooser, most=19)]
    assert sorted(first) == sorted(DOTS), "every dot is short of its five holds"
    assert {_state(chooser, dot).left for dot in done} == {2}
    # And with no map at all, by key.
    chooser = _chooser("first")
    chooser.next()
    chooser.end()
    chooser.again()
    assert chooser.next().by_key and chooser.ended == ""
    assert len(_play(chooser)) == 19 and chooser.passes == 1 and chooser.ended == "stopped early"


def test_a_repeat_tries_a_dot_never_held_afresh_and_no_dot_skipped():
    chooser = _chooser(early=False, holds_per_dot=1)
    chooser.skip(FAR)
    _play(chooser, lambda dot: (REFUSED, REFUSED) if dot == NEAR else (_good(dot),) * 2)
    assert _state(chooser, NEAR).closed == "never held"
    chooser.settings = replace(chooser.settings, good_deg=1e-12, fair_deg=1e-12)
    chooser.again()
    asked = {ask.dot for ask in _play(chooser)}
    assert NEAR in asked and FAR not in asked and len(asked) == 7
    assert _state(chooser, NEAR).closed == "done"


def test_a_repeat_with_no_eye_in_service_tries_both_again():
    chooser = _chooser()
    _play(chooser, lambda dot: (NO_SIGNAL, NO_SIGNAL))
    assert chooser._out == [True, True]
    chooser.again()
    assert chooser.next() is not None and chooser._out == [False, False]


def test_a_setting_changed_holds_from_the_next_dot():
    chooser = _chooser(early=False)
    _play(chooser, most=25)
    chooser.settings = replace(chooser.settings, holds_per_dot=3)
    _play(chooser)
    assert {(state.left, state.need) for state in chooser.dots()} == {(3, 3)}
    chooser = _chooser(early=False)
    _play(chooser, most=19)
    chooser.settings = replace(chooser.settings, holds_per_dot=1, window_deg=5.0)
    assert chooser.next() is None and chooser.ended == "every dot is done"
    chooser = _chooser("first")
    chooser.settings = replace(chooser.settings, good_deg=0.01, fair_deg=0.02)
    wrong = _wrong_by(0.1)
    _play(chooser, lambda dot: (_good(dot, wrong[dot]),) * 2, most=24)
    assert chooser.fits()[0].quality == "poor"
    chooser.settings = Settings()
    assert chooser.fits()[0].quality == "good"


def test_a_person_s_kind_of_map_is_the_one_fitted():
    chooser = _chooser()
    bent = simeye.Optics(25.0, 10.0, 0.04)
    _play(chooser, lambda dot: (Judged(True, bent.raw(*dot), "", 1.0, False),) * 2, most=19)
    assert [fit.map.model for fit in chooser.fits()] == [Model.SECOND_ORDER] * 2
    chooser.take("right", Model.AFFINE)
    left, right = chooser.fits()
    assert left.map.model is Model.SECOND_ORDER
    assert (right.map.model, right.picked_by) == (Model.AFFINE, "person")
    chooser.take("right", None)
    assert chooser.fits()[1].picked_by == "score"
    with pytest.raises(ValueError, match="not an eye"):
        chooser.take("middle", None)


def test_every_hold_is_kept_with_its_trial_and_why_it_was_refused():
    chooser = _chooser()
    dots = []
    for number, (left, right, completed, by_hand) in enumerate([
            (_good(CENTER), REFUSED, True, False), (NO_SIGNAL, NO_SIGNAL, False, False),
            (REFUSED, NO_SIGNAL, False, True)], start=41):
        dots.append(chooser.next().dot)
        chooser.tried(left, right, completed, by_hand, trial_number=number)
    left, right = chooser.holds()
    assert [(h.dot, h.raw, h.good, h.why, h.by_hand, h.trial_number) for h in left] == [
        (CENTER, (0.0, 0.0), True, "", False, 41),
        (dots[2], (0.0, 0.0), False, "not steady", True, 43)]
    assert [(h.raw, h.good, h.why, h.trial_number) for h in right] == [
        ((0.0, 0.0), False, "not steady", 41), (None, False, "half its samples lost", 43)]


def test_a_mode_it_does_not_know_is_refused():
    with pytest.raises(ValueError, match="mode"):
        _chooser("again", start=MAPPED)


# ---------------------------------------------------------------------------
# A rerun
# ---------------------------------------------------------------------------


def test_a_rerun_takes_one_hold_a_dot_then_the_six_worst():
    wrong = _wrong_by(0.7)
    for dot in (CENTER, NEAR, FAR):
        wrong[dot] *= 1.5
    chooser = _chooser("rerun")
    asked = _play(chooser, lambda dot: (_good(dot, wrong[dot]), _good(dot, 0.5 * wrong[dot])),
                  most=19)
    assert asked[0] == Ask(CENTER, 4.0, False) and {ask.window_deg for ask in asked} == {4.0}
    assert sorted(ask.dot for ask in asked) == sorted(DOTS)
    assert chooser.fits()[0].quality == "fair" and chooser.ended == ""
    misses = dict(chooser.fits()[0].affine.per_dot)
    worst = sorted(DOTS, key=lambda dot: -misses[dot])[:6]
    assert {CENTER, NEAR, FAR} & set(worst)
    chooser.next()
    assert {s.dot for s in chooser.dots() if s.closed == ""} == set(worst)
    assert {s.need for s in chooser.dots() if s.closed == ""} == {2}
    more = _play(chooser, lambda dot: (_good(dot, wrong[dot]), _good(dot)), most=6)
    assert sorted(ask.dot for ask in more) == sorted(worst)

    # Never good, it stops at five holds a dot.
    rest = _play(chooser, lambda dot: (_good(dot, wrong[dot]), _good(dot)))
    assert len(asked) + len(more) + len(rest) == 95
    assert {(s.left, s.closed) for s in chooser.dots()} == {(5, "done")}
    assert chooser.ended == "every dot is done"


def test_a_rerun_ends_when_the_eyes_in_use_are_good():
    chooser = _chooser("rerun", early=False)
    assert len(_play(chooser)) == 19 and chooser.ended == "every dot is done" and chooser.new_map
    # An eye left out today, with no map in the one it starts from, is not waited for.
    wrong = _wrong_by(0.7)

    def right_wrong(dot):
        return _good(dot), _good(dot, wrong[dot])
    alone = _chooser("rerun", start=Mapping(4, DOTS, STRAIGHT))
    assert len(_play(alone, right_wrong)) == 19 and alone.fits()[1].quality == "fair"
    assert len(_play(_chooser("rerun"), right_wrong, most=25)) == 25
    # A good map ends it though a dot was not held.
    short = _chooser("rerun")
    assert len(_play(short, lambda dot: (REFUSED, REFUSED) if dot == NEAR else
                     (_good(dot), _good(dot)))) == 19
    assert short.ended == "stopped early" and _state(short, NEAR).closed == ""


def test_a_rerun_of_two_holds_a_dot_asks_for_both_before_it_judges():
    chooser = _chooser("rerun", rerun_holds=2)
    asked = _play(chooser)
    assert len(asked) == 38 and {state.left for state in chooser.dots()} == {2}
    assert chooser.ended == "every dot is done"
    # And no more than the block's own number, however many are asked.
    assert len(_play(_chooser("rerun", rerun_holds=4, holds_per_dot=2))) == 38


def test_a_rerun_never_asks_a_dot_set_aside_earlier():
    chooser = _chooser("rerun", aside=tuple(OUTER))
    wrong = _wrong_by(0.9)
    asked = _play(chooser, lambda dot: (_good(dot, wrong[dot]),) * 2)
    assert {ask.dot for ask in asked} == set(DOTS) - OUTER and len(asked) == 55
    assert {_state(chooser, dot).closed for dot in OUTER} == {"out of the tracker's reach"}
    named = _chooser("rerun", aside={FAR: "never held"})
    assert _state(named, FAR).closed == "never held"
    # A person may still ask for one.
    named.repeat(FAR)
    assert named.next().dot == FAR


def test_a_rerun_works_a_dot_for_the_one_eye_that_still_sees_there():
    wrong = _wrong_by(0.7)
    chooser = _chooser("rerun")
    _play(chooser, lambda dot: (_good(dot, wrong[dot]),
                                NO_SIGNAL if dot in OUTER else _good(dot, wrong[dot])))
    assert {_state(chooser, dot).left for dot in OUTER} == {5}


def test_the_number_of_worst_dots_is_a_setting():
    wrong = _wrong_by(0.7)
    chooser = _chooser("rerun", rerun_worst=3)
    _play(chooser, lambda dot: (_good(dot, wrong[dot]),) * 2, most=19)
    chooser.next()
    assert sum(state.closed == "" for state in chooser.dots()) == 3


def test_a_rerun_takes_the_dots_with_no_hold_only_to_fill_a_pass():
    """With enough held, those the map misses most; with too few, any dot still open; and it
    always ends."""
    wrong = _wrong_by(0.9)
    inner = set(DOTS) - OUTER
    chooser = _chooser("rerun")
    asked = _play(chooser, lambda dot: (_good(dot, wrong[dot]),) * 2 if dot in inner
                  else (REFUSED, REFUSED), most=25)
    assert {ask.dot for ask in asked[19:]} <= inner
    chooser = _chooser("rerun")
    asked = _play(chooser, lambda dot: (_good(dot),) * 2 if dot in (CENTER, NEAR)
                  else (REFUSED, REFUSED), most=25)
    assert {CENTER, NEAR} < set(ask.dot for ask in asked[:19]) and len(asked) == 25
    assert len({ask.dot for ask in asked[19:]}) == 6
    chooser = _chooser("rerun")
    _play(chooser, lambda dot: (REFUSED, REFUSED))
    assert chooser.ended == "every dot is done"


# ---------------------------------------------------------------------------
# With the simulated eye
# ---------------------------------------------------------------------------

_MODERATE = simeye.Optics(25.0, 10.0, 0.04)
_NEAR_AXIAL = simeye.Optics(5.0, 2.0, 0.01)


class _Kept:
    """The eye, its samples kept."""

    def __init__(self, eye) -> None:
        self.eye, self.samples = eye, []

    def poll(self, at: float):
        self.samples.append(self.eye.poll(at))
        return self.samples[-1]


def _block(chooser: Chooser, eye, monkeypatch, mapping: Mapping) -> list:
    """Plays a block: the calibration task on `eye`, each hold judged through the map in force, a
    new map put in force as the chooser says. Its asks and their outcomes."""
    trial = _load_task(Path("tasks/calibration.py")).trial
    trial = replace(trial, tolerances=replace(trial.tolerances, tracker_lost=2.0))
    asked = []
    while True:
        ask = chooser.next()
        if chooser.new_map:
            left, right = chooser.fits()
            mapping = Mapping(mapping.version + 1, DOTS, left.map, right.map)
        if ask is None:
            return asked
        monkeypatch.setattr(simeye, "MAPPING", mapping)
        values = {"target_x": ask.dot[0], "target_y": ask.dot[1], "cal_window": ask.window_deg,
                  "fix_acquisition": 1.0, "cal_hold": 0.6, "target_luminance": 40.0}
        world = eye.world(trial, values, FRAME)
        kept = _Kept(eye)
        world.source = kept
        outcome = run_trial(trial, world, FRAME, values=values, effects=Recorded()).outcome
        last = kept.samples[-COUNT:]
        judged = [judge(last, which, mapping, FACTS, chooser.settings)
                  for which in ("left", "right")]
        chooser.tried(*judged, outcome is Outcome.CORRECT, False)
        asked.append((ask, outcome))


def _of(optics: simeye.Optics) -> EyeMap:
    return fit_holds([DotHold(dot, optics.raw(*dot)) for dot in DOTS]).map


def test_the_outer_eight_lost_still_ends(monkeypatch):
    """**The design's section 2**: P4 lost past 10 degrees, the eight dots out there are out of the
    tracker's reach after three tries each, and the map is made on the other eleven."""
    eye = simeye.Eye(1.0, 0.2, 0.0, 7, realism=simeye.Realism(
        _MODERATE, _NEAR_AXIAL, p4_limit_deg=10.0, p4_scatter_deg=0.3, scatter_deg=0.1))
    start = Mapping(1, DOTS, _of(_MODERATE), _of(_NEAR_AXIAL))
    chooser = _chooser(start=start)
    asked = _block(chooser, eye, monkeypatch, start)
    assert chooser.ended == "stopped early"
    assert len(OUTER) == 8
    for state in chooser.dots():
        if state.dot in OUTER:
            assert (state.left, state.right) == (0, 0)
            assert state.closed == "out of the tracker's reach"
            assert sum(ask.dot == state.dot for ask, _ in asked) == 3
    for fit, optics in zip(chooser.fits(), (_MODERATE, _NEAR_AXIAL)):
        assert fit.quality == "good" and fit.map.n_points == 11
        for dot in set(DOTS) - OUTER:
            assert separation_deg(*fit.map.degrees(optics.raw(*dot)), *dot) < 0.5


def test_a_hold_s_ring_keeps_the_last_samples_and_counts_back_from_the_last_frame():
    """The eye-calibration block's Task 8: `HoldSamples` keeps what its source gave, with the
    moment each was asked for, in a ring made between trials; `last` counts back from the trial's
    last frame, asked for whether a sample came or not, and a ring wrapped again starts empty."""
    class Source:
        name = "a source"

        def poll(self, at):
            return None if round(at * 10) % 3 == 0 else ("sample", round(at, 1))

    ring = calblock.HoldSamples(4).wrap(Source())
    given = [ring.poll(step / 10) for step in range(1, 11)]

    assert ring.name == "a source", "anything else is the source's"
    assert [g for g in given if g] == [("sample", t / 10) for t in (1, 2, 4, 5, 7, 8, 10)]
    assert ring.last(0.35) == [("sample", 0.7), ("sample", 0.8), ("sample", 1.0)]
    assert ring.last(10.0) == [("sample", t / 10) for t in (5, 7, 8, 10)], "four make the ring"
    ring.poll(1.1)
    ring.poll(1.2)
    assert ring.last(0.2) == [("sample", 1.1)], "frame 1.2 gave nothing and still ends the hold"
    assert ring.wrap(Source()).last(10.0) == []
    with pytest.raises(ValueError):
        calblock.HoldSamples(0)
