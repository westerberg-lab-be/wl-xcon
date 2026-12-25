"""One gaze position from both eyes, or from the one that still tracks (`wl_xcon.eyes`).

The eye-calibration block's design, section 6: both eyes good and valid are averaged, one lost
leaves the other alone and corrected so that the position does not move, a lost eye returns only
after 0.05 s of valid samples, and the record says which eyes were used at every frame. The rule
here, fed by hand, and its record against the simulated eye's truth; through the gaze world's
windows and signal in `tests/test_gaze.py`, and its saccade detector in `tests/test_saccade.py`.
"""

from __future__ import annotations

import math

import pytest

from wl_xcon import simeye
from wl_xcon.calibration import Mapping
from wl_xcon.eye import Tracker
from wl_xcon.eyes import EyeChange, EyeRule, Eyes
from wl_xcon.gaze import Tracked
from wl_xcon.task import REMEMBERED, After, On, Outcome, State, Trial, Window

#: The session's frame: 0.05 s is 12 of them, and 0.1 s 24.
FRAME = 1 / 240


def _eyes(**rule) -> Eyes:
    """Eyes at 240 Hz, readied for a trial."""
    eyes = Eyes(EyeRule(**rule), FRAME)
    eyes.new_trial()
    return eyes


def _feed(eyes: Eyes, frames: int, left, right, *, start: int = 1, why: str = "P4 lost") -> int:
    """`frames` frames of the same two positions from frame `start`, an eye that is `None` lost for
    `why`: the frame after."""
    for frame in range(start, start + frames):
        eyes.settle(frame, left, right, "" if left else why, "" if right else why)
    return start + frames


def _rows(eyes: Eyes) -> list:
    return [(change.frame, change.eyes, change.why) for change in eyes.changes()]


# ---------------------------------------------------------------------------
# The position
# ---------------------------------------------------------------------------


def test_both_eyes_are_averaged():
    eyes = _eyes()
    _feed(eyes, 1, (1.0, 0.0), (2.0, 1.0))
    assert (eyes.x, eyes.y, eyes.using) == (1.5, 0.5, "both")
    assert eyes.changes() == (EyeChange(1, "both", "start"),)


@pytest.mark.parametrize("seen, left, right", [("left", (1.0, 0.0), None),
                                               ("right", None, (2.0, 0.5))])
def test_losing_an_eye_does_not_move_the_position(seen, left, right):
    """On either axis, on the frame it is lost and long after; and the corrected position still
    moves with the eye that is left."""
    eyes = _eyes()
    at = _feed(eyes, 24, (1.0, 0.0), (2.0, 0.5))
    for frame in range(at, at + 240):
        eyes.settle(frame, left, right, "" if left else "P4 lost", "" if right else "P4 lost")
        assert (eyes.x, eyes.y) == pytest.approx((1.5, 0.25), abs=1e-12)
        assert eyes.using == seen

    moved = [None if eye is None else (eye[0] + 3.0, eye[1] - 1.0) for eye in (left, right)]
    _feed(eyes, 1, *moved, start=at + 240)
    assert (eyes.x, eyes.y) == pytest.approx((4.5, -0.75), abs=1e-12)


@pytest.mark.parametrize("seen, expected", [("left", 0.75), ("right", 1.25)])
def test_the_correction_is_the_mean_over_the_last_tenth_second(seen, expected):
    """The right less the left is 1.0, then 2.0 for the 0.05 s before the loss: the mean of the
    last 24 differences is 1.5, and an eye alone is moved by half of it. The difference of 1.0
    stood for half a second, so a mean over all of it, or the last one alone, reads otherwise."""
    eyes = _eyes()
    at = _feed(eyes, 120, (0.0, 0.0), (1.0, 0.0))
    at = _feed(eyes, 12, (0.0, 0.0), (2.0, 0.0), start=at)
    _feed(eyes, 1, (0.0, 0.0) if seen == "left" else None, (2.0, 0.0) if seen == "right" else None,
          start=at)
    assert eyes.x == pytest.approx(expected, abs=1e-12)


def test_a_loss_before_a_tenth_of_a_second_is_corrected_by_what_there_is():
    eyes = _eyes()
    at = _feed(eyes, 3, (0.0, 0.0), (1.0, -1.0))
    _feed(eyes, 1, (0.0, 0.0), None, start=at)
    assert (eyes.x, eyes.y) == pytest.approx((0.5, -0.5), abs=1e-12)


def test_the_running_difference_starts_afresh_each_trial():
    eyes = _eyes()
    at = _feed(eyes, 50, (1.0, 0.0), (2.0, 3.0))
    _feed(eyes, 5, (1.0, 0.0), None, start=at)
    assert (eyes.x, eyes.y) == pytest.approx((1.5, 1.5), abs=1e-12)
    eyes.new_trial()
    _feed(eyes, 1, (1.0, 0.0), None)
    assert (eyes.x, eyes.y, eyes.using) == (1.0, 0.0, "left")

    # Nor is any of it left in the mean a loss later in the trial takes.
    at = _feed(eyes, 14, (1.0, 0.0), (5.0, 0.0), start=2)
    assert eyes.using == "both"
    _feed(eyes, 1, (1.0, 0.0), None, start=at)
    assert eyes.x == pytest.approx(3.0, abs=1e-12)


@pytest.mark.parametrize("rule, left_out", [({"right": False}, "right"), ({"left": False}, "left")])
def test_an_eye_left_out_for_quality_gives_no_correction(rule, left_out):
    """Whatever the eye left out reads, seen or lost: the position is the other's own."""
    eyes = _eyes(**rule)
    used = (1.0, 0.0)
    for frame, other in enumerate([(2.0, 0.0)] * 30 + [None] * 5 + [(-40.0, 9.0)] * 30, start=1):
        pair = (used, other) if left_out == "right" else (other, used)
        eyes.settle(frame, *pair, *("" if eye else "P4 lost" for eye in pair))
        assert (eyes.x, eyes.y) == used
    in_use = "left" if left_out == "right" else "right"
    assert _rows(eyes) == [(1, in_use, "start")]


def test_losing_the_one_eye_in_service_names_it():
    """With the other left out, "both lost" would say of it what nobody asked."""
    for rule, name in (({"right": False}, "left"), ({"left": False}, "right")):
        eyes = _eyes(**rule)
        at = _feed(eyes, 2, (1.0, 0.0), (1.0, 0.0))
        _feed(eyes, 2, None, None, start=at, why="no P1")
        assert _rows(eyes) == [(1, name, "start"), (3, "none", f"{name} lost: no P1")]


def test_both_eyes_left_out_are_no_position():
    eyes = _eyes(left=False, right=False)
    _feed(eyes, 60, (1.0, 0.0), (2.0, 0.0))
    assert eyes.using == "none" and math.isnan(eyes.x) and math.isnan(eyes.y)
    assert _rows(eyes) == [(1, "none", "start")]


def test_a_position_is_never_the_center_before_an_eye_is_seen():
    """Nor is the last trial's kept."""
    eyes = _eyes()
    _feed(eyes, 1, None, None)
    assert eyes.using == "none" and math.isnan(eyes.x) and math.isnan(eyes.y)
    _feed(eyes, 12, (1.0, 1.0), (1.0, 1.0), start=2)
    assert (eyes.x, eyes.y) == (1.0, 1.0)
    eyes.new_trial()
    assert eyes.using == "none" and math.isnan(eyes.x) and math.isnan(eyes.y)


def test_a_huge_position_is_averaged_and_corrected_without_an_infinity():
    """An infinity raises in a window's angle, mid-trial. Each eye's map may give any finite
    number, and one huge reading must not stay in the mean it has left."""
    eyes = _eyes()
    _feed(eyes, 1, (1.7e308, 1.7e308), (1.7e308, 1.7e308))
    assert (eyes.x, eyes.y) == (1.7e308, 1.7e308)
    for seen in ("left", "right"):
        eyes.new_trial()
        _feed(eyes, 1, (1.7e308, 1.7e308), (-1.7e308, -1.7e308))
        assert (eyes.x, eyes.y) == (0.0, 0.0)
        own = (-1.7e308, -1.7e308) if seen == "left" else (1.7e308, 1.7e308)
        _feed(eyes, 1, own if seen == "left" else None, own if seen == "right" else None, start=2)
        assert (eyes.x, eyes.y) == own

    eyes.new_trial()
    at = _feed(eyes, 1, (1e300, 0.0), (0.0, 0.0))
    at = _feed(eyes, 24, (1.0, 0.0), (2.0, 0.0), start=at)
    _feed(eyes, 1, (1.0, 0.0), None, start=at)
    assert eyes.x == pytest.approx(1.5, abs=1e-12)


# ---------------------------------------------------------------------------
# The return
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("gone", ["left", "right"])
def test_a_lost_eye_returns_only_after_a_twentieth_of_a_second(gone):
    """Valid for 11 frames then lost again, it is never used, nor do its readings, far off, move
    the position. Valid for 12, it is back on the 12th, once."""
    def pair(eye):
        return (eye, (1.0, 0.0)) if gone == "left" else ((1.0, 0.0), eye)

    other = "right" if gone == "left" else "left"
    eyes = _eyes()
    at = _feed(eyes, 24, (1.0, 0.0), (1.0, 0.0))
    at = _feed(eyes, 1, *pair(None), start=at)
    for _ in range(3):
        for _ in range(11):
            at = _feed(eyes, 1, *pair((30.0, 0.0)), start=at)
            assert (eyes.using, eyes.x) == (other, 1.0)
        at = _feed(eyes, 1, *pair(None), start=at)
        assert (eyes.using, eyes.x) == (other, 1.0)
    assert _rows(eyes) == [(1, "both", "start"), (25, other, f"{gone} lost: P4 lost")]

    at = _feed(eyes, 11, *pair((1.0, 0.0)), start=at)
    assert eyes.using == other
    _feed(eyes, 1, *pair((1.0, 0.0)), start=at)
    assert eyes.using == "both"
    assert _rows(eyes)[2:] == [(at, "both", f"{gone} back")]


def test_an_eye_seen_first_in_mid_trial_waits_as_any_lost_one_does():
    eyes = _eyes()
    at = _feed(eyes, 5, (1.0, 0.0), None)
    _feed(eyes, 12, (1.0, 0.0), (1.0, 0.0), start=at)
    assert _rows(eyes) == [(1, "left", "start"), (17, "both", "right back")]


def test_the_return_delay_is_the_rules():
    """Rounded up to whole frames, and no delay takes an eye on its first valid frame."""
    for delay, first in ((0.0, 1), (0.02, 5), (0.0209, 6)):
        eyes = _eyes(return_after_s=delay)
        at = _feed(eyes, 1, (0.0, 0.0), (0.0, 0.0))
        at = _feed(eyes, 1, (0.0, 0.0), None, start=at)
        _feed(eyes, 30, (0.0, 0.0), (0.0, 0.0), start=at)
        assert _rows(eyes)[-1] == (at + first - 1, "both", "right back"), delay


# ---------------------------------------------------------------------------
# The changes
# ---------------------------------------------------------------------------


def test_one_eye_then_the_other_then_both_back():
    """A row a change of one eye: two on the frame that both come back, in order, the last the
    state. Once neither is left, "both lost"."""
    eyes = _eyes()
    at = _feed(eyes, 2, (0.0, 0.0), (0.0, 0.0))
    at = _feed(eyes, 2, None, (0.0, 0.0), start=at, why="blink")
    at = _feed(eyes, 2, None, None, start=at)
    _feed(eyes, 12, (0.0, 0.0), (0.0, 0.0), start=at)
    assert _rows(eyes) == [(1, "both", "start"), (3, "right", "left lost: blink"),
                           (5, "none", "both lost"), (18, "left", "left back"),
                           (18, "both", "right back")]
    assert eyes.using == "both"


@pytest.mark.parametrize("seen", ["left", "right"])
def test_one_eye_back_from_neither_is_used_alone_and_corrected(seen):
    eyes = _eyes()
    at = _feed(eyes, 24, (1.0, 0.0), (2.0, 0.0))
    at = _feed(eyes, 1, None, None, start=at)
    _feed(eyes, 12, (1.0, 0.0) if seen == "left" else None, (2.0, 0.0) if seen == "right" else None,
          start=at)
    assert (eyes.using, eyes.x) == (seen, pytest.approx(1.5, abs=1e-12))
    assert _rows(eyes)[1:] == [(25, "none", "both lost"), (37, seen, f"{seen} back")]


@pytest.mark.parametrize("out", ["left", "right"])
def test_one_eye_back_on_the_frame_the_other_is_lost_never_passes_through_none(out):
    def pair(first, second):
        return (first, second) if out == "left" else (second, first)

    stays = "right" if out == "left" else "left"
    eyes = _eyes()
    at = _feed(eyes, 24, *pair((0.0, 0.0), (1.0, 0.0)))
    at = _feed(eyes, 1, *pair(None, (1.0, 0.0)), start=at)
    at = _feed(eyes, 11, *pair((0.0, 0.0), (1.0, 0.0)), start=at)
    assert eyes.x == pytest.approx(0.5, abs=1e-12)
    _feed(eyes, 1, *pair((0.0, 0.0), None), start=at, why="no P4")

    assert _rows(eyes)[2:] == [(at, "both", f"{out} back"), (at, out, f"{stays} lost: no P4")]
    assert (eyes.using, eyes.x) == (out, pytest.approx(0.5, abs=1e-12))


def test_changes_past_their_room_say_from_when():
    """Ten changes in room for four: the first four, and the frame of the fifth. The eyes are used
    by the same rule all the while, and the next trial has its room back."""
    eyes = _eyes(room=4, return_after_s=0.0)
    for frame in range(1, 11):
        eyes.settle(frame, (0.0, 0.0), (0.0, 0.0) if frame % 2 else None, "", "P4 lost")
        assert eyes.using == ("both" if frame % 2 else "left")
        assert eyes.incomplete_from == (None if frame < 5 else 5)
    assert [change.frame for change in eyes.changes()] == [1, 2, 3, 4]

    eyes.new_trial()
    assert eyes.incomplete_from is None and eyes.changes() == ()
    _feed(eyes, 1, (0.0, 0.0), (0.0, 0.0))
    assert _rows(eyes) == [(1, "both", "start")]


def test_a_frame_with_no_word_of_either_eye_changes_nothing():
    """A sample that never came (`None` and no reason): neither eye is lost by it, nothing is
    recorded, and it counts neither toward a return nor against it."""
    eyes = _eyes()
    at = _feed(eyes, 24, (0.0, 0.0), (1.0, 0.0))
    at = _feed(eyes, 3, None, None, start=at, why="")
    assert (eyes.using, eyes.x) == ("both", 0.5)
    at = _feed(eyes, 1, (0.0, 0.0), None, start=at)
    at = _feed(eyes, 6, (0.0, 0.0), (1.0, 0.0), start=at)
    at = _feed(eyes, 2, None, None, start=at, why="")
    at = _feed(eyes, 5, (0.0, 0.0), (1.0, 0.0), start=at)
    assert eyes.using == "left"
    _feed(eyes, 1, (0.0, 0.0), (1.0, 0.0), start=at)
    assert _rows(eyes) == [(1, "both", "start"), (28, "left", "right lost: P4 lost"),
                           (42, "both", "right back")]


def test_a_silence_that_ends_in_a_loss_is_recorded_from_where_it_began():
    eyes = _eyes()
    at = _feed(eyes, 4, (0.0, 0.0), (0.0, 0.0))
    at = _feed(eyes, 3, None, None, start=at, why="")
    _feed(eyes, 3, None, None, start=at, why="missing")
    assert _rows(eyes) == [(1, "both", "start"), (5, "none", "both lost")]

    # A silence that ended in a sample leaves no mark on a later loss.
    eyes.new_trial()
    _feed(eyes, 1, None, None, why="")
    at = _feed(eyes, 3, (0.0, 0.0), (0.0, 0.0), start=2)
    _feed(eyes, 1, None, None, start=at)
    assert _rows(eyes)[-1] == (5, "none", "both lost")


def test_a_first_sample_that_comes_late_is_used_at_once():
    """No eye was lost before it, so neither waits to return, and the last trial's are not in use
    until it comes."""
    eyes = _eyes()
    _feed(eyes, 3, (0.0, 0.0), (1.0, 0.0))
    eyes.new_trial()
    at = _feed(eyes, 2, None, None, why="")
    assert eyes.using == "none"
    _feed(eyes, 1, (0.0, 0.0), (1.0, 0.0), start=at)
    assert (eyes.using, eyes.x) == ("both", 0.5)
    assert _rows(eyes) == [(1, "none", "start"), (3, "left", "left back"),
                           (3, "both", "right back")]


@pytest.mark.parametrize("bad", [{"return_after_s": -0.01}, {"return_after_s": math.nan},
                                 {"return_after_s": math.inf}, {"difference_over_s": 0.0},
                                 {"difference_over_s": math.inf}, {"room": 0}])
def test_a_rule_that_cannot_be_is_refused(bad):
    with pytest.raises(ValueError, match=next(iter(bad))):
        EyeRule(**bad)


@pytest.mark.parametrize("frame_period", [0.0, -1.0, math.nan, math.inf])
def test_a_frame_that_lasts_no_time_is_refused(frame_period):
    with pytest.raises(ValueError, match="frame"):
        Eyes(EyeRule(), frame_period)


# ---------------------------------------------------------------------------
# The record against the truth
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("message", ["marks", "openiris"])
def test_the_changes_agree_with_the_truth_on_every_frame(message):
    """The simulated eye, through the gaze world, in two trials: an eye lost for a stretch, both
    for a blink's length, one flickering, one so briefly seen that it never returns, and both for
    good. On every frame the changes, each holding until the next, say the eyes truly seen, an eye
    that was lost counted only from its 12th valid frame."""
    optics = simeye.Optics(0.0, 0.0, 0.0)
    eye = simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=0.0, seed=7, realism=simeye.Realism(
        optics, optics, message=message, losses=(
            simeye.EyeLoss("left", 0.5, 1.0), simeye.EyeLoss("both", 1.2, 1.35, why="blink"),
            simeye.EyeLoss("right", 1.5, 2.5, 0.1), simeye.EyeLoss("left", 2.7, 2.9, 0.03),
            simeye.EyeLoss("both", 4.0, why="no P1"))))
    trial = Trial(start="s", windows=[Window("w", at=(0.0, 0.0), radius=2.0, on=REMEMBERED)],
                  states=[State("s", go=[On(After(9.0), Outcome.NO_RESPONSE)])])
    mapping = Mapping(version=1, targets=(), left=simeye.MAPPING.left, right=simeye.MAPPING.right)
    eyes = Eyes(EyeRule(), FRAME)
    used = []
    for frames in (480, 720):
        eye.new_trial(None, {}, FRAME)
        eyes.new_trial()
        before = len(eye.truth)
        world = Tracked(Tracker(), mapping, trial, FRAME, source=eye, eyes=eyes)
        live = []
        for frame in range(1, frames + 1):
            world.display({}, frame)
            live.append(eyes.using)
        seen = [row[0] for row in eye.truth[before:]]

        def in_use(which: str, index: int) -> bool:
            valid = [name in (which, "both") for name in seen[: index + 1]]
            return all(valid) or (len(valid) >= 12 and all(valid[-12:]))

        expected = [{(True, True): "both", (True, False): "left", (False, True): "right",
                     (False, False): "none"}[in_use("left", index), in_use("right", index)]
                    for index in range(frames)]
        recorded = []
        rows = list(eyes.changes())
        state = None
        for frame in range(1, frames + 1):
            while rows and rows[0].frame == frame:
                state = rows.pop(0).eyes
            recorded.append(state)
        assert not rows and eyes.incomplete_from is None
        assert recorded == expected == live
        used += recorded
    assert {state for state in used} == {"both", "left", "right", "none"}
