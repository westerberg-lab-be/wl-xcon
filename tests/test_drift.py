"""Drift, measured on the tasks' own fixations, and the shift of the map (`wl_xcon.drift`).

The eye-calibration block's design, section 8: a central fixation is a trial's first completed hold
on a point within 1° of center, held 0.3 s or more, whatever the trial's outcome; the measure is the
median offset per eye over the last ten; the warning is at 0.3° on the position in use; a shift
moves each eye by minus its median, as a new map version, and the list starts over. The session's
part is in `tests/test_calibration_session.py`.
"""

from __future__ import annotations

import dataclasses

import pytest

from _builds import built_on
from wl_xcon import drift as drifts
from wl_xcon.actor import Box
from wl_xcon.calibration import EyeFit, EyeMap, Model, Score
from wl_xcon.drift import NONE_SINCE, Drift, Frames, Settings, central, held, point_of, reading
from wl_xcon.eye import EyeReading, Sample, SourceFacts, lost
from wl_xcon.eyemaps import EyeMaps
from wl_xcon.run import Placed, Scripted, run_trial
from wl_xcon.task import (
    After, Disc, Entered, Exited, Hold, On, Outcome, Show, State, Stimulus, Trial, Window,
)

FACTS = SourceFacts("wl-xeyes", speed_hz=500.0, optical_setup="a")
DOTS = tuple((float(x), float(y)) for x in (-8, 0, 8) for y in (-8, 0, 8))
JAKE = Box("jake")
CENTER = (0.0, 0.0)


def _fixed(drift: Drift, used, *, left=None, right=None, point=CENTER, hold_s=0.3,
           number: int = 1) -> bool:
    """One fixation, each position given as its offset from `point`."""
    def at(offset):
        return None if offset is None else (point[0] + offset[0], point[1] + offset[1])
    return drift.seen(number, 100.0 + number, point, hold_s, at(left), at(right), at(used))


# --- The measure ----------------------------------------------------------------------------------


def test_the_offset_is_the_median_of_the_last_ten():
    """§8: eleven fixations, the first at 5.0° and ten at 0.3° in x: the first has gone out, and the
    median is 0.3. Each eye and the position in use are measured apart, x and y apart."""
    drift = Drift()
    _fixed(drift, (5.0, 0.0), left=(5.0, 2.0), right=(5.0, -2.0), number=1)
    for number in range(2, 12):
        _fixed(drift, (0.3, 0.0), left=(0.3, 0.1), right=(0.25, -0.1), number=number)

    assert drift.count == 10
    assert drift.offset("used") == pytest.approx((0.3, 0.0))
    assert drift.offset("left") == pytest.approx((0.3, 0.1))
    assert drift.offset("right") == pytest.approx((0.25, -0.1))

    ten = Drift()
    _fixed(ten, (5.0, 0.0), number=1)
    for number in range(2, 11):
        _fixed(ten, (0.3, 0.0), number=number)
    assert ten.count == 10 and ten.offset("used") == pytest.approx((0.3, 0.0)), (
        "with ten, the median of nine at 0.3 and one at 5.0 is 0.3 too")
    old = Drift()
    for number in range(11):
        _fixed(old, (5.0, 0.0), number=number)
    for number in range(11, 21):
        _fixed(old, (0.3, 0.0), number=number)
    assert old.offset("used") == pytest.approx((0.3, 0.0)), "the last ten alone, not all 21"
    odd = Drift()
    for x in (0.1, 0.2, 0.9):
        _fixed(odd, (x, -x))
    assert odd.offset("used") == pytest.approx((0.2, -0.2)), "a median, not a mean"
    assert Drift().offset("left") is None and Drift().count == 0


def test_the_number_taken_over_is_a_setting_from_the_next_fixation():
    """`over` lowered takes the measure over the last that many at once; raised, it brings back no
    fixation already let go, and fills from the next ones."""
    drift = Drift()
    for number in range(6):
        _fixed(drift, (1.0, 0.0), number=number)
    for number in range(6, 10):
        _fixed(drift, (0.2, 0.0), number=number)
    drift.settings = Settings(over=4)
    assert drift.count == 4 and drift.offset("used") == pytest.approx((0.2, 0.0))
    _fixed(drift, (0.2, 0.0), number=10)
    drift.settings = Settings(over=10)
    assert drift.count == 4, "the six let go stay gone"
    for number in range(11, 17):
        _fixed(drift, (0.2, 0.0), number=number)
    assert drift.count == 10 and drift.offset("used") == pytest.approx((0.2, 0.0))


def test_the_warning_is_at_three_tenths():
    """§8: on the position in use, 0.3° warns and 0.299° does not; an eye alone off by 0.3° while
    the position in use is not gives none."""
    for x, warns in ((0.3, True), (0.299, False)):
        drift = Drift()
        for number in range(10):
            _fixed(drift, (x, 0.0), number=number)
        assert drift.warning is warns, x
    diagonal = Drift()
    for number in range(10):
        _fixed(diagonal, (0.3 * 0.6, 0.3 * 0.8), number=number)
    assert diagonal.warning, "the distance, not one axis"

    one_eye = Drift()
    for number in range(10):
        _fixed(one_eye, (0.0, 0.0), left=(0.3, 0.0), right=(0.0, 0.0), number=number)
    assert one_eye.offset("left") == pytest.approx((0.3, 0.0))
    assert not one_eye.warning

    early = Drift()
    for number in range(2):
        _fixed(early, (0.5, 0.0), number=number)
    assert not early.warning, "two fixations are too few to warn on, as to shift on"
    _fixed(early, (0.5, 0.0), number=3)
    assert early.warning
    assert not Drift(Settings(warn_deg=0.6)).warning


def test_only_central_completed_holds_count():
    """§8: a point at (1.01°, 0) and a hold of 0.29 s are not counted; at (1.0°, 0) and 0.3 s they
    are. In the trial loop, a hold that broke gives no fixation, and a wrong answer after a
    completed hold does."""
    drift = Drift()
    assert not _fixed(drift, (0.1, 0.0), point=(1.01, 0.0))
    assert not _fixed(drift, (0.1, 0.0), point=(0.0, -1.01))
    assert not _fixed(drift, (0.1, 0.0), hold_s=0.29)
    assert not drift.seen(1, 0.0, CENTER, 0.3, None, None, None), "no eye read"
    assert drift.count == 0
    assert _fixed(drift, (0.1, 0.0), point=(1.0, 0.0))
    assert _fixed(drift, (0.1, 0.0), point=(0.6, 0.8), hold_s=0.3)
    assert drift.count == 2

    trial = _wrong_after_hold()
    broke = run_trial(trial, Scripted({}, inside={f: "fix" for f in range(3, 20)}), PERIOD,
                      fixation_codes=True, effects=_Quiet())
    assert broke.outcome is Outcome.FIXATION_BREAK and broke.fixation is None
    wrong = run_trial(trial, Scripted({}, inside={f: "fix" for f in range(3, 40)}), PERIOD,
                      fixation_codes=True, effects=_Quiet())
    assert wrong.outcome is Outcome.WRONG_TARGET
    assert wrong.fixation == (8, 33), "held from frame 4: acquired after 0.05 s, completed at 0.3 s"
    point, hold_s = held(trial, {}, wrong.fixation, wrong.placed, PERIOD)
    assert point == CENTER and hold_s == pytest.approx(0.3) and hold_s >= 0.3
    counted = Drift()
    assert counted.seen(1, 0.0, point, hold_s, (0.2, 0.0), (0.2, 0.0), (0.2, 0.0))

    short = _wrong_after_hold(hold=0.29)
    ran = run_trial(short, Scripted({}, inside={f: "fix" for f in range(3, 40)}), PERIOD,
                    fixation_codes=True, effects=_Quiet())
    point, hold_s = held(short, {}, ran.fixation, ran.placed, PERIOD)
    assert hold_s < 0.3 and not counted.seen(2, 0.0, point, hold_s, (0.2, 0.0), None, None)


PERIOD = 0.01
FIX = Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3))


class _Quiet:
    """Effects that keep nothing."""

    def mark(self, code: int) -> None:
        pass

    def reward(self, ref: str) -> None:
        pass


def _wrong_after_hold(hold: float = 0.3, at=(0.0, 0.0)) -> Trial:
    """Fixate, hold `hold` s, then a target: gaze held on the point is a wrong answer."""
    point = Stimulus("fix", at=at, looks=Disc(size=0.3))
    return Trial(
        start="await_fix",
        windows=[Window("fix", at=at, radius=2.0, on="fix")],
        states=[
            State("await_fix", enter=[Show(point)],
                  go=[On(Entered("fix"), "hold_fix"), On(After(1.0), Outcome.NO_FIXATION)]),
            State("hold_fix", go=[On(Hold("fix", hold), "answer"),
                                  On(Exited("fix"), Outcome.FIXATION_BREAK)]),
            State("answer", go=[On(After(0.05), Outcome.WRONG_TARGET)]),
        ],
    )


def test_a_trial_s_point_and_whether_it_is_central():
    """The point as the trial first shows it, and as it was drawn when the hold was acquired; a
    trial with no fixation point has none, and is not central."""
    assert point_of(_wrong_after_hold(at=(5.0, 1.0)), {}) == (5.0, 1.0)
    assert not central(_wrong_after_hold(at=(1.01, 0.0)), {}, Settings())
    assert central(_wrong_after_hold(at=(1.0, 0.0)), {}, Settings())
    assert central(_wrong_after_hold(at=(1.01, 0.0)), {}, Settings(center_deg=1.1))
    moved = _wrong_after_hold()
    here, there = Stimulus("fix", at=(0.0, 0.0)), Stimulus("fix", at=(0.4, 0.0))
    placed = (Placed(here, 1, "show", (), 0), Placed(there, 10, "update", ("at",), 0))
    assert point_of(moved, {}, placed, 9) == (0.0, 0.0)
    assert point_of(moved, {}, placed, 10) == (0.4, 0.0), "where it was as the hold was acquired"
    assert held(moved, {}, (12, 30), placed, PERIOD)[0] == (0.4, 0.0)
    looks = Trial(start="wait", states=[State("wait", go=[On(After(0.1), Outcome.CORRECT)])])
    assert point_of(looks, {}) is None and not central(looks, {}, Settings())
    assert held(looks, {}, None, (), PERIOD) is None


# --- The shift ------------------------------------------------------------------------------------


STRAIGHT = EyeMap(Model.AFFINE, (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), 0.9, 0.1, 9)


def _maps() -> EyeMaps:
    """A session's maps, each eye's straight through: the raw vector is degrees."""
    fit = EyeFit(STRAIGHT, "good", Score(Model.AFFINE, 0.2, ()), None, "score", (), ())
    maps = EyeMaps(FACTS, "direct", lambda row: None, DOTS)
    maps.install((fit, fit), "a test's", None, 0.0, None, ((), ()))
    return maps


def _samples(raw: tuple[float, float], count: int = 20) -> list:
    reading_ = EyeReading(1, (0.0, 0.0), 1.0, raw, (0.0, 0.0))
    return [Sample(0.0, reading_, reading_)] * count


def _ten(drift: Drift, maps: EyeMaps, raw, first: int = 1) -> None:
    for number in range(first, first + 10):
        left, right, used = reading(_samples(raw), maps.current, True, True)
        assert drift.seen(number, 0.0, CENTER, 0.3, left, right, used)


def test_each_shift_leaves_the_right_net_total():
    """§8, for the builder: true drift of (0.4°, 0) at the center. A shift leaves the net
    (-0.4°, 0), one version higher, the list empty; and the next ten fixations read under 0.05°.
    A second true drift after it adds to the net, never replaces it (`MappingLog.recenter`
    replaces its offset, so each shift passes the new total)."""
    maps, drift = _maps(), Drift()
    _ten(drift, maps, (0.4, 0.0))
    assert drift.offset("used") == pytest.approx((0.4, 0.0))
    version = maps.current.version

    left, right = drift.shift()
    maps.shift(left, right, "drift", JAKE, 1.0, 10, drift.fixations())
    drift.restart()

    assert maps.net_shift("left") == pytest.approx((-0.4, 0.0))
    assert maps.net_shift("right") == pytest.approx((-0.4, 0.0))
    assert maps.current.version == version + 1
    assert drift.count == 0 and drift.offset("used") is None
    _ten(drift, maps, (0.4, 0.0), first=11)
    for which in ("left", "right", "used"):
        x, y = drift.offset(which)
        assert abs(x) < 0.05 and abs(y) < 0.05, which

    drift.restart()
    _ten(drift, maps, (0.6, -0.1), first=21)
    maps.shift(*drift.shift(), "drift", JAKE, 2.0, 30, drift.fixations())
    assert maps.net_shift("left") == pytest.approx((-0.6, 0.1)), "the true drift, all of it"


def test_a_shift_moves_each_eye_by_its_own_median_and_an_eye_unread_not_at_all():
    drift = Drift()
    for number in range(5):
        _fixed(drift, (0.25, 0.0), left=(0.2, 0.1), number=number)
    assert drift.shift() == (pytest.approx((-0.2, -0.1)), (0.0, 0.0))
    left, right = drift.fixations()
    assert len(left) == 5 and right == []
    assert left[0] == {"trial_number": 0, "at": 100.0, "point": CENTER, "hold_s": 0.3,
                       "gaze": (0.2, 0.1), "offset": pytest.approx((0.2, 0.1))}


def test_after_a_shift_there_is_nothing_to_shift_by():
    """Review Focus 5, the logic (the session's is in `tests/test_calibration_session.py`): once the
    list has started over, a second shift is refused and corrects nothing."""
    maps, drift = _maps(), Drift()
    _ten(drift, maps, (0.4, 0.0))
    maps.shift(*drift.shift(), "drift", JAKE, 1.0, 10, drift.fixations())
    drift.restart()
    net, version = maps.net_shift("left"), maps.current.version

    with pytest.raises(ValueError, match=NONE_SINCE):
        drift.shift()

    assert drift.why_not() == NONE_SINCE == "no central fixations since the last change"
    assert (maps.net_shift("left"), maps.current.version) == (net, version)


def test_two_fixations_are_too_few_to_shift():
    """§8: the button is gray until there are 3 fixations, with the reason."""
    drift = Drift()
    _fixed(drift, (0.5, 0.0))
    assert drift.why_not() == ("only 1 central fixation since the last change, and a shift needs "
                               "3")
    _fixed(drift, (0.5, 0.0))
    assert drift.why_not() == ("only 2 central fixations since the last change, and a shift needs "
                               "3")
    with pytest.raises(ValueError, match="only 2 central fixations"):
        drift.shift()
    _fixed(drift, (0.5, 0.0))
    assert drift.why_not() == ""
    assert drift.shift()[0] == (0.0, 0.0), "no eye was read, so no eye moves"
    assert Drift(Settings(least=4)).why_not() == NONE_SINCE


def test_automatic_correction_is_due_only_switched_on_with_all_ten_in_past_the_limit():
    drift = Drift(Settings(automatic=True))
    for number in range(9):
        _fixed(drift, (0.5, 0.0), number=number)
    assert drift.warning and not drift.due, "nine of ten"
    _fixed(drift, (0.5, 0.0), number=9)
    assert drift.due
    drift.settings = dataclasses.replace(drift.settings, automatic=False)
    assert not drift.due
    calm = Drift(Settings(automatic=True))
    for number in range(10):
        _fixed(calm, (0.2, 0.0), number=number)
    assert not calm.due


@pytest.mark.parametrize(("fields", "said"), [
    ({"over": 0}, "over is a whole number from 1"),
    ({"least": 1.5}, "least is a whole number from 1"),
    ({"least": 11}, "least is no more than over"),
    ({"warn_deg": 0.0}, "warn_deg is a number above 0"),
    ({"suggest_rerun_deg": float("nan")}, "suggest_rerun_deg is a number above 0"),
    ({"center_deg": -0.1}, "center_deg is a number from 0"),
    ({"hold_s": float("inf")}, "hold_s is a number from 0"),
    ({"automatic": 1}, "automatic is true or false"),
])
def test_a_setting_that_cannot_be_is_refused_by_name(fields, said):
    with pytest.raises(ValueError, match=said):
        Settings(**fields)


def test_the_settings_start_where_the_design_says():
    assert dataclasses.asdict(Settings()) == {
        "warn_deg": 0.3, "over": 10, "least": 3, "center_deg": 1.0, "hold_s": 0.3,
        "suggest_rerun_deg": 1.0, "automatic": False}


# --- A hold's reading -----------------------------------------------------------------------------


def test_a_hold_is_read_per_eye_through_the_map_and_the_position_in_use_follows_the_eyes_used():
    maps = _maps()
    other = EyeReading(1, (0.0, 0.0), 1.0, (1.0, 1.0), (0.0, 0.0))
    samples = ([Sample(0.0, EyeReading(1, (0.0, 0.0), 1.0, (x, 0.0), (0.0, 0.0)), other)
                for x in (0.1, 0.2, 0.9)]
               + [Sample(0.0, lost("blink"), other)] * 5)

    left, right, used = reading(samples, maps.current, True, True)

    assert left == pytest.approx((0.2, 0.0)) and right == pytest.approx((1.0, 1.0))
    assert used == pytest.approx((0.6, 0.5)), "both eyes used: their mean"
    assert reading(samples, maps.current, False, True)[2] == pytest.approx((1.0, 1.0))
    assert reading(samples, maps.current, True, False)[2] == pytest.approx((0.2, 0.0))
    assert reading(samples, maps.current, False, False)[2] is None
    blind = [Sample(0.0, lost("blink"), other)] * 3
    assert reading(blind, maps.current, True, True) == (None, pytest.approx((1.0, 1.0)),
                                                        pytest.approx((1.0, 1.0)))


def test_the_frames_keep_one_sample_each_and_build_nothing_in_a_frame():
    class Source:
        def __init__(self) -> None:
            self.polled = 0
            self.name = "the source's own"

        def poll(self, at: float):
            self.polled += 1
            return None if self.polled == 2 else Sample(at, lost("x"), lost("x"))

    frames = Frames(3)
    source = Source()
    wrapped = frames.wrap(source)
    for frame in range(1, 6):
        wrapped.poll(frame * 0.01)

    assert wrapped.name == "the source's own"
    assert [one.at for one in frames.between(1, 3)] == [0.01, 0.03], "frame 2 gave none"
    assert [one.at for one in frames.between(3, 9)] == [0.03], "past the slots, none kept"
    frames.wrap(source)
    assert frames.between(1, 3) == []
    assert built_on(frames.poll, 0.06) == []
    with pytest.raises(ValueError):
        Frames(0)


def test_the_module_s_one_list_of_positions():
    assert drifts.WHICH == ("left", "right", "used")
    with pytest.raises(ValueError):
        Drift().offset("both")
