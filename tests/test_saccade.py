"""Saccade detection: ours against theirs, and online against batch.

Three layers, and the ordering is the argument. `velocity` and `median_scale` are
`wl-preproc`'s, so they are checked against its pinned, versioned fixtures. `detect` must agree with
their detector interval for interval, because S5 §5 chose this algorithm *specifically*
so that online-versus-offline disagreement measures staleness and latency rather than
two different methods -- a claim that is worth nothing unless the two really are the
same method. `Detector` is then checked against `detect`, never against a fresh
expectation, so the online path is only ever compared with the shared algorithm.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import random
from pathlib import Path

import pytest

from wl_xcon.calibration import EyeMap, Mapping, Model
from wl_xcon.eye import Replay, Tracker, parse
from wl_xcon.eyes import EyeRule, Eyes
from wl_xcon.gaze import Tracked
from wl_xcon.run import Recorded, run_trial
from wl_xcon.saccade import (
    DEFAULT_LAMBDA,
    DEFAULT_MIN_DURATION_SAMPLES,
    HALF_WINDOW,
    VERSION,
    Detector,
    Params,
    _amplitude,
    _carried,
    _outside,
    detect,
    median_scale,
    thresholds,
    velocity,
)
from wl_xcon.task import (REMEMBERED, After, Exited, Hold, On, Outcome, SaccadeOnset, SaccadeTo,
                          State, Trial, Window)

FS = 500.0
DT = 1.0 / FS


def _trace(saccades, n=600, noise=0.02, seed=3):
    """A fixation trace with saccades stepped into it.

    `saccades` is `(onset_sample, duration_samples, dx_deg, dy_deg)`. Position moves
    linearly across the saccade, which is what makes velocity supra-threshold there
    and nowhere else.
    """
    rng = random.Random(seed)
    x, y = 0.0, 0.0
    gaze, at = [], []
    steps = {}
    for onset, duration, dx, dy in saccades:
        for k in range(duration):
            steps[onset + k] = (dx / duration, dy / duration)
    for i in range(n):
        step = steps.get(i, (0.0, 0.0))
        x += step[0]
        y += step[1]
        gaze.append((x + rng.gauss(0, noise), y + rng.gauss(0, noise)))
        at.append(i * DT)
    return gaze, at


# ---------------------------------------------------------------------------
# Ours, on its own terms
# ---------------------------------------------------------------------------


def test_a_clean_saccade_is_found_at_about_the_right_place():
    gaze, at = _trace([(200, 10, 8.0, 0.0)])
    found = detect(gaze, at)
    assert len(found) == 1
    assert abs(found[0].start - 200) <= 4
    assert found[0].amplitude_deg == pytest.approx(8.0, abs=0.5)
    assert not found[0].flagged


def test_pure_fixation_produces_nothing():
    """The threshold is estimated from the trace's own noise, so a trace that is all
    noise must not find events in it -- otherwise every fixation trial reports
    saccades and the guard is worthless."""
    gaze, at = _trace([])
    assert detect(gaze, at) == []


def test_two_saccades_are_two_events():
    gaze, at = _trace([(150, 10, 6.0, 0.0), (400, 10, -6.0, 2.0)], n=700)
    found = detect(gaze, at)
    assert len(found) == 2
    assert found[0].start < found[1].start


def test_a_run_shorter_than_the_minimum_duration_is_not_a_saccade():
    """Engbert-Kliegl's minimum duration is what separates a saccade from a noise
    excursion above threshold, and dropping it would make the detector fire on the
    tail of its own distribution."""
    brief = Params(min_duration_samples=40)
    gaze, at = _trace([(200, 10, 8.0, 0.0)])
    assert detect(gaze, at, brief) == []


def test_median_scale_is_not_a_standard_deviation():
    """The property the whole threshold rests on: adding large excursions must not
    inflate the scale much, or the detector desensitises exactly as a session
    accumulates the events it is looking for."""
    quiet = [0.1, -0.1, 0.2, -0.2] * 25
    with_saccades = quiet + [400.0, -380.0, 420.0] * 5

    quiet_scale = median_scale(quiet)
    loud_scale = median_scale(with_saccades)
    assert loud_scale < quiet_scale * 2.0

    ordinary_sd = _sd(with_saccades)
    assert ordinary_sd > quiet_scale * 20


def _sd(values):
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))


def test_a_near_tie_cannot_produce_nan():
    """`median(v²) - median(v)²` is non-negative in exact arithmetic and can round
    negative in float64; `sqrt` of that is `nan`, silently. wl-preproc measured
    -1.78e-15 on a four-sample array."""
    assert median_scale([1.0, 1.0, 1.0, 1.0]) == 0.0
    assert not math.isnan(median_scale([0.1, 0.1, 0.1000000000000001, 0.1]))


# ---------------------------------------------------------------------------
# The stall rule (S5 §5)
# ---------------------------------------------------------------------------


def test_velocity_is_not_computed_across_a_gap():
    """Two samples 80 ms apart differenced as though 2 ms apart is an enormous fake
    velocity -- it fires the detector AND inflates the threshold meant to catch it."""
    gaze, at = _trace([])
    at = [t + (0.2 if i >= 300 else 0.0) for i, t in enumerate(at)]  # an 80 ms hole
    velocities = velocity(gaze, at, Params())
    assert all(v is None for v in velocities[298:301]), "the window spanning the hole"
    assert velocities[290] is not None and velocities[310] is not None


def test_a_missing_sample_produces_no_velocity():
    gaze, at = _trace([])
    gaze[300] = None
    velocities = velocity(gaze, at, Params())
    assert all(v is None for v in velocities[298:303])


def test_a_saccade_whose_window_touched_a_gap_is_flagged_not_dropped():
    """S5 §5, exactly: flagged, not silently reported, and not dropped either.
    Dropping hides a real saccade; reporting it unmarked launders an artifact."""
    gaze, at = _trace([(200, 10, 8.0, 0.0)])
    gaze[203] = None
    found = detect(gaze, at)
    assert found, "a dropped sample must not delete the saccade"
    assert any(s.flagged for s in found)


def test_the_gap_ceiling_matches_the_trackers_staleness_by_default():
    """Two answers to 'is this still about the same stretch of time' would drift."""
    from wl_xcon.eye import Tracker

    assert Params().max_gap_s == Tracker.staleness


# ---------------------------------------------------------------------------
# Online against batch
# ---------------------------------------------------------------------------


def _online(gaze, at, params=Params()):
    detector = Detector(params=params)
    return [s for t, g in zip(at, gaze) if (s := detector.accept(t, g)) is not None]


def test_the_online_detector_finds_what_the_batch_form_finds():
    """Not compared against a fresh expectation: the online path is checked against
    the shared algorithm, so a change to the algorithm cannot be silently satisfied
    by adjusting a number here."""
    gaze, at = _trace([(200, 10, 8.0, 0.0), (450, 12, -7.0, 3.0)], n=700)
    batch = detect(gaze, at)
    online = _online(gaze, at)

    assert len(online) == len(batch)
    for got, want in zip(online, batch):
        assert abs(got.start - want.start) <= 2


def test_the_online_detector_reports_on_the_sample_that_confirms():
    """Confirmation is not onset. A run becomes a saccade once
    `min_duration_samples` of it exist, and `start` is where it actually began -- so
    the record keeps the onset while the trial loop learns of it later."""
    gaze, at = _trace([(200, 12, 8.0, 0.0)])
    detector = Detector()
    confirmed_at = None
    for i, (t, g) in enumerate(zip(at, gaze)):
        if detector.accept(t, g) is not None:
            confirmed_at = i
            break
    assert confirmed_at is not None
    saccade = detector.onset
    assert confirmed_at > saccade.start, "confirmation must trail onset"
    assert confirmed_at - saccade.start >= DEFAULT_MIN_DURATION_SAMPLES


def test_the_online_amplitude_is_measured_as_the_batch_form_measures_it():
    """Start point to end point over the samples a confirmation has, `start` to `stop - 1`: the
    online detector measures them from the run's first sample, kept as the run starts, to the last
    in its own buffer (XC-414; version 2), and the batch form's `_amplitude` over the same samples
    of the trace gives the same number, bit for bit."""
    gaze, at = _trace([(200, 10, 8.0, 0.0), (450, 12, -7.0, 3.0)], n=700)
    found = _online(gaze, at)

    assert len(found) == 2
    for saccade in found:
        assert saccade.amplitude_deg > 1.0
        assert saccade.amplitude_deg == _amplitude(gaze, saccade.start, saccade.stop)


def test_nothing_fires_before_the_threshold_has_enough_samples():
    """A scale estimated from a handful of samples is a scale estimated from noise.
    The same refusal `Tracker.state` makes before its first sample."""
    gaze, at = _trace([(10, 10, 8.0, 0.0)])
    detector = Detector(params=Params(warmup_samples=200))
    assert _online_with(detector, gaze[:150], at[:150]) == []
    assert not detector.ready


def _online_with(detector, gaze, at):
    return [s for t, g in zip(at, gaze) if (s := detector.accept(t, g)) is not None]


def test_reset_forgets_the_previous_trials_threshold():
    """The threshold is per trial (S5 §5). Carried across, a quiet first trial would
    decide a noisy second trial's sensitivity."""
    gaze, at = _trace([(200, 10, 8.0, 0.0)])
    detector = Detector()
    _online_with(detector, gaze, at)
    assert detector.ready

    detector.reset()
    assert not detector.ready
    assert detector.onset is None


def test_the_onset_edge_survives_exactly_one_question():
    """The trial loop asks once per frame. An edge that persisted would fire the
    guard on every subsequent frame; one that vanished before being asked would be
    missed entirely."""
    gaze, at = _trace([(200, 12, 8.0, 0.0)])
    detector = Detector()
    for t, g in zip(at, gaze):
        if detector.accept(t, g) is not None:
            break
    assert detector.onset is not None
    detector.accept(at[-1] + DT, gaze[-1])
    assert detector.onset is None


#: Every buffer `Detector` keeps (XC-414).
_BUFFERS = ("_x", "_y", "_t", "_present", "_ux", "_uy", "_uz", "_local", "_vx", "_vy", "_sorting")


def test_the_buffer_stays_bounded_over_a_long_trial():
    """Hot-path discipline: no unbounded work or memory per frame. A trial loop that
    grew a list for its whole duration would allocate through the trial it must not
    allocate in. **Each buffer is built with the detector** (XC-414), its size fixed by its
    parameters, and a long trial, saccades and all, neither rebuilds nor resizes one."""
    detector = Detector(history=100)
    built = {name: (getattr(detector, name), len(getattr(detector, name))) for name in _BUFFERS}
    gaze, at = _trace([(500, 10, 8.0, 0.0), (1500, 12, -7.0, 3.0)], n=3000)
    _online_with(detector, gaze, at)

    assert {name: (getattr(detector, name), len(getattr(detector, name))) for name in _BUFFERS} \
        == built
    assert all(getattr(detector, name) is buffer for name, (buffer, _) in built.items())
    assert max(size for _, size in built.values()) == 100


def _demanding(n: int = 1000):
    """A trace that makes the online detector do everything it does: hold perfectly still for its
    first 120 samples (so its thresholds are zero and re-estimated every sample), warm up, refresh,
    lose two samples far from any saccade, cross an 0.2 s hole in time, confirm saccades on both
    sides of it, and follow two that each lost a sample near their start: one confirmed once six of
    its velocities are measured, and one, a short saccade whose lost sample leaves it five, followed
    to the velocity that ends it and never confirmed (version 3; version 2 confirmed it there)."""
    gaze, at = _trace([(200, 10, 8.0, 0.0), (450, 12, -7.0, 3.0), (800, 15, 5.0, 5.0),
                       (900, 4, 4.0, 0.0)], n=n)
    gaze[:120] = [(0.0, 0.0)] * 120
    gaze[300] = gaze[700] = None
    gaze[203] = gaze[905] = None
    at = [t + (0.2 if i >= 600 else 0.0) for i, t in enumerate(at)]
    return gaze, at


def test_a_sample_builds_nothing_whatever_it_does():
    """**On the trial loop's path**, a sample a frame (`gaze.Tracked.display`), so accepting one
    builds nothing (XC-414), on every sample of `_demanding`'s trace, with a history short enough
    that its buffers wrap and its thresholds refreshed every seventh velocity: no list, slice,
    generator or tuple, where until 2026-10-29 every sample appended to three growing lists, sliced
    two, walked them with generators, and every refresh copied its velocities into a list. Both
    ways a run that lost a sample goes (version 3) are among them: confirmed in flight once six of
    its velocities are measured, and followed to its end with five, never confirmed."""
    from _builds import built_on

    gaze, at = _demanding()
    detector = Detector(history=60, refresh_every=7)
    built, confirmed = set(), []
    for t, g in zip(at, gaze):
        built.update(built_on(detector.accept, t, g))
        if detector.onset is not None:
            confirmed.append((detector.onset, detector.in_flight))

    assert [s.start for s, _ in confirmed if s.start > 600] and len(confirmed) >= 3
    assert {flying for s, flying in confirmed if s.flagged} == {True}
    assert not [s for s, _ in confirmed if 890 <= s.start <= 910], \
        "the short saccade that lost a sample is followed, and never confirmed"
    assert sorted(built) == []


def test_a_gaze_sample_that_is_no_number_is_a_lost_sample_to_both_forms():
    """**A position that is no finite number is a lost sample, online as in the batch form**
    (version 7; the review of versions 5 and 6, its M2). One NaN at sample 100 of a two-saccade
    trace, given to the detector directly: version 6 carried it into the velocities that read it
    and from them into the medians, its thresholds came out (5.81, 0.00), and neither form found a
    saccade; version 5 found both. Both forms now detect the trace as with sample 100 missing."""
    gaze, at = _trace([(200, 10, 8.0, 0.0), (450, 12, -7.0, 3.0)], n=700)
    trace = list(gaze)
    trace[100] = (math.nan, trace[100][1])
    missing = _lost(gaze, 100)

    assert _runs(trace, at) == _runs(missing, at) and len(_runs(missing, at)) == 2
    assert [(s.start, s.stop, s.flagged) for s in _online(trace, at)] \
        == [(s.start, s.stop, s.flagged) for s in _online(missing, at)]
    assert len(_online(missing, at)) == 2


def test_a_gaze_sample_that_is_no_number_makes_every_velocity_reading_it_no_number():
    """**A non-finite position propagates** (version 6), as wl-preproc's `local_velocity` says
    of its own ("a non-finite position makes every window that reads it NaN") and as the per-axis
    difference did until version 4: a NaN in sample 650's gaze makes the five velocities whose
    windows hold it NaN on both axes, batch and online alike, and no others. Version 4's local
    frame read a direction it could not normalize as the origin, so those velocities were
    numbers, near zero, and the thresholds were taken over them as if measured."""
    gaze, at = _trace([(200, 10, 8.0, 0.0), (450, 12, -7.0, 3.0)], n=700)
    gaze[650] = (math.nan, gaze[650][1])

    velocities = velocity(gaze, at, Params())

    assert [n for n, v in enumerate(velocities)
            if v is not None and (v[0] != v[0] or v[1] != v[1])] == list(range(648, 653))
    assert all(v[0] != v[0] and v[1] != v[1] for v in velocities[648:653])


@pytest.mark.parametrize("history,lost", [(60, None), (1000, None), (1000, "a NaN"), (60, 650),
                                          (1000, 697), (1000, "still upward")],
                         ids=["wrapped", "filling", "filling, a NaN among them",
                              "wrapped, a sample lost", "a sample lost at the end",
                              "a sample lost, the eye still upward"])
def test_the_online_thresholds_are_the_batch_form_s_over_the_last_history_velocities(history,
                                                                                       lost):
    """Re-estimated in buffers built with the detector (XC-414), the thresholds are still
    `thresholds` over the last `history` velocities it takes, oldest first, bit for bit: once the
    velocity buffer has wrapped, while it is still filling, and with a gaze sample that is no
    number in the trace, which is a lost sample to the detector (version 7), so the thresholds are
    those of the trace with it missing. Until version 7 its NaN velocities were among them, in the
    order `sorted` met them. **The velocities it takes have complete windows of known velocities**
    (version 8, as `thresholds` takes them): a velocity is taken as it comes and withdrawn when an
    unknown one follows within two samples, and the two after an unknown one are not taken, so a
    sample lost at 650 leaves out 646 and 647 and 653 and 654, beside the five it makes unknown,
    with the buffer wrapped or not; and lost at 697, its last velocities, the thresholds a refresh
    took over 693 and 694 are taken again without them. **A withdrawal keeps the thresholds only
    for a detector that is ready** (version 9, `_kept`): with the eye still upward, exactly, the
    upward threshold is zero and the detector never ready, so a sample lost at 650 re-takes them
    as version 8 did, where keeping them would leave the rightward one where it stood."""
    gaze, at = _trace([(200, 10, 8.0, 0.0), (450, 12, -7.0, 3.0)], n=700)
    if lost == "still upward":
        gaze, lost = [(x, 0.0) for x, _ in gaze], 650
    seen = list(gaze)
    if lost == "a NaN":
        gaze[650] = (math.nan, gaze[650][1])
        seen[650] = None
    elif lost is not None:
        gaze[lost] = seen[lost] = None
    detector = Detector(history=history, refresh_every=1)
    for t, g in zip(at, gaze):
        detector.accept(t, g)
    velocities = velocity(seen, at, Params())
    last = [velocities[n] for n in _complete(velocities)][-history:]

    assert repr((detector._eta_x, detector._eta_y)) == repr(thresholds(last, Params()))


def test_a_detector_once_ready_stays_ready_while_its_thresholds_are_not_zero():
    """**Ready stays ready** (version 8): a velocity withdrawn from the scale (the thresholds' own
    test) can take the count of velocities back under `warmup_samples` just after it was met, and
    an open run would then be dropped as the detector stops being ready, and its saccade found late,
    mid-flight, or not at all. With a warmup met at the velocity at 197, a sample lost at 201, in
    `_TWELVE`'s run from 198, withdraws 197 and 198: the run is carried, and reported at the batch
    form's start, flagged, as with no warmup to speak of."""
    gaze, at = _trace(_TWELVE)
    lost = _lost(gaze, 201)
    params = Params(warmup_samples=196)
    [(_, whole, _)] = _confirmations(lost, at, Params(warmup_samples=50))

    found = _confirmations(lost, at, params)

    assert [(s.start, s.flagged) for _, s, _ in found] == [(whole.start, True)]


@pytest.mark.parametrize("warmup, onset, lost", [(2, 4, 6), (2, 4, 7), (3, 4, 7)],
                         ids=["warmup 2, both velocities withdrawn", "warmup 2, one left",
                              "warmup 3, one left"])
def test_a_withdrawal_that_would_leave_fewer_than_two_velocities_keeps_the_thresholds(
        warmup, onset, lost):
    """**Ready stays ready for every warmup** (version 9; the review of version 8, its N1): with a
    warmup of 2 or 3 a withdrawal just after it is met can leave none or one velocity taken, whose
    scale is zero, so version 8 re-took the thresholds at zero, the detector stopped being ready and
    dropped the run open then, and found the saccade later, unflagged, or never (the review's check
    3(d): an 8° minimum-jerk saccade over 20 samples from sample 4, sample 6 or 7 lost). Now a
    withdrawal that would leave a threshold at zero keeps the ones it found until a refresh, when
    one is due, can replace them: the detector, once ready, stays ready, and the run open as the
    sample is lost is carried across the stretch of unknown velocities it makes and is the first
    saccade reported, at the start it opened with, flagged. (What a warmup of two velocities then
    detects with a scale taken over them is that warmup's own matter.)"""
    gaze, at = _minimum_jerk(onset=onset, duration=20, n=200, seed=onset * 100 + lost)
    trace = _lost(gaze, lost)
    detector = Detector(params=Params(warmup_samples=warmup))
    ready, flying, found = [], [], []
    for t, g in zip(at, trace):
        saccade = detector.accept(t, g)
        ready.append(detector.ready)
        flying.append(detector.in_flight)
        if saccade is not None:
            found.append((saccade.start, saccade.flagged))
    opened = flying.index(True)
    assert opened < lost, "a run must be open as the sample is lost"

    assert all(ready[ready.index(True):]), "once ready, the detector stays ready"
    assert all(flying[opened:lost + 2 * HALF_WINDOW + 1]), \
        "the run stays open across the withdrawal and the unknown velocities"
    assert found[0] == (opened - HALF_WINDOW, True)


def test_a_withdrawal_that_would_leave_either_threshold_at_zero_keeps_the_thresholds():
    """**Either threshold at zero is enough** (version 9, `_kept`; the review of version 9, its M1):
    a median scale is zero whenever the median square is no more than the median's square -- for an
    odd number of velocities, whenever the middle one by value is also the middle one by size -- not
    only for fewer than two. The review's case: a warmup of 2, a refresh every velocity, an 8°
    minimum-jerk saccade along x over 20 samples from sample 4, noise 0.05°, sample 9 lost. The
    detector is ready, with a run open from velocity 6, when the sample is lost; the withdrawal
    leaves velocities 2 to 4, rightward 1.93, -7.56 and -10.95°/s, whose middle by value is their
    middle by size, so the re-take would zero the rightward threshold alone. Kept only when both
    would be zero, the detector stopped being ready there and dropped the run. It keeps the ones it
    found, ready and in flight, through the unknown velocities the loss makes (7 to 11) and the two
    after them, not taken, until velocity 14's refresh gives two above zero. After that a due
    refresh can itself zero a threshold, with so few velocities refreshed so often, which no
    withdrawal causes (`test_a_detector_once_ready_stays_ready_while_its_thresholds_are_not_zero`
    names it), so the test holds the detector only that far."""
    gaze, at = _minimum_jerk(onset=4, duration=20, n=200, noise=0.05, seed=257)
    trace = _lost(gaze, 9)
    left = velocity(trace, at, Params())[2:5]
    assert median_scale([v[0] for v in left]) == 0 < median_scale([v[1] for v in left]), \
        "the re-take must zero one threshold alone"
    detector = Detector(params=Params(warmup_samples=2), refresh_every=1)
    states = []
    for t, g in zip(at, trace):
        detector.accept(t, g)
        states.append((detector.ready, detector.in_flight, detector._eta_x, detector._eta_y))
    assert states[8][:2] == (True, True), "ready, a run open, as the sample is lost"

    assert states[9:16] == [states[8]] * 7, "ready, in flight, on the thresholds it found"


@pytest.mark.parametrize("before", ["a loss withheld, then velocities taken",
                                    "a loss withheld, to the trial's end",
                                    "a withdrawal that kept the thresholds"])
def test_reset_leaves_a_detector_as_a_new_one_is(before):
    """`reset` starts every count and mark over, so a trial is detected as by a new detector: every
    field but the buffers, which are kept and written over (XC-414), and the open run's first sample
    (`_run_x`, `_run_y`), written as a run starts and read only in it. Each trial before sets marks
    to forget: one ends with a loss of 61 samples, withheld, a lost sample before it, and velocities
    taken after it -- the last measured sample's time, the last carried unknown velocity, the
    velocities not taken after an unknown one, the newest taken ones, a warmup met; one ends inside
    a loss longer than `max_gap_s`, a stretch of unknown velocities under way, withheld (version 9);
    and one, warmup 2, ends with thresholds a withdrawal kept (version 9)."""
    gaze, at = _trace(_TWELVE)
    params = Params()
    if before == "a loss withheld, then velocities taken":
        trace = _lost(gaze, 300, *range(500, 561))
        marks = ("_present_at", "_last_unknown", "_skip_to", "_provisional", "_warm")
    elif before == "a loss withheld, to the trial's end":
        trace = _lost(gaze, *range(540, len(gaze)))
        marks = ("_present_at", "_stretch", "_withheld", "_warm")
    else:
        gaze, at = _minimum_jerk(onset=4, duration=20, n=200, seed=406)
        trace, params = _lost(gaze, 6)[:12], Params(warmup_samples=2)
        marks = ("_kept", "_eta_x", "_eta_y", "_warm")
    detector = Detector(params=params)
    _online_with(detector, trace, at)
    new = Detector(params=params)
    kept = set(_BUFFERS) | {"_run_x", "_run_y"}
    fields = [f.name for f in dataclasses.fields(Detector) if f.name not in kept]
    assert [name for name in marks if getattr(detector, name) == getattr(new, name)] == [], \
        "each must be set to forget"

    detector.reset()

    assert {name: getattr(detector, name) for name in fields} \
        == {name: getattr(new, name) for name in fields}


def test_indices_stay_absolute_once_the_buffer_has_been_trimmed():
    """The buffers are rings, written over from their first slot once full (XC-414; until then
    trimmed), so a stored buffer index goes stale the moment it is. A saccade late in a long
    trial must still report where it actually began."""
    detector = Detector(history=60)
    gaze, at = _trace([(900, 12, 9.0, 0.0)], n=1100)
    found = _online_with(detector, gaze, at)
    assert found, "a saccade after many trims is still a saccade"
    assert abs(found[0].start - 900) <= 6, f"start drifted to {found[0].start}"


# ---------------------------------------------------------------------------
# A sample lost near a saccade's start: counted, marked (version 2), by its measured velocities
# (version 3)
# ---------------------------------------------------------------------------
#
# One missing gaze sample leaves unknown the five velocities whose windows hold it. Until version 2
# the online detector confirmed a run only on the sample at which it was exactly
# `min_duration_samples` long, so a run whose confirming velocity was one of those five was never
# reported at all, while `detect` reported it flagged (found by the XC-414 work, 2026-10-29). The
# PI, asked 2026-10-30, "Count it, marked (Recommended)": "Its landing is measured, so live and
# offline agree. Some trials now scored 'no response' would become correct or wrong-target."
#
# Version 2 counted the unknown velocities toward a run's length, as `detect` did, so one noise
# velocity outside the threshold beside a lost sample made a saccade of six (the saccade-gap-onset
# review's I1). The PI, asked 2026-11-04, "Require measured samples (Recommended)": "A saccade
# counts only if its minimum duration is met by measured, not filled-in, moving samples; the
# offline detection applies the same rule."


def _lost(gaze, *samples):
    """The trace with each of `samples` missing, as a sample the tracker never delivered is."""
    gaze = list(gaze)
    for k in samples:
        gaze[k] = None
    return gaze


def _confirmations(gaze, at, params=Params()):
    """Each saccade the online detector reports, with the sample that confirmed it and whether its
    run was still open then."""
    detector = Detector(params=params)
    found = []
    for k, (t, g) in enumerate(zip(at, gaze)):
        saccade = detector.accept(t, g)
        if saccade is not None:
            found.append((k, saccade, detector.in_flight))
    return found


#: A 12-sample saccade at sample 200, whose run starts at 198 and is confirmed on the velocity at
#: 203, the sixth, which sample 205 completes.
_TWELVE = [(200, 12, 8.0, 0.0)]


@pytest.mark.parametrize("into", range(3, 8))
def test_a_saccade_that_lost_a_sample_where_it_is_confirmed_is_reported_marked(into):
    """A sample `into` samples after its run's start, 3 to 7: each leaves the sixth velocity unknown
    and one before it known, so version 1 never reported the run. It is confirmed on the velocity
    that gives it six measured ones (version 3), five samples after a whole trace confirms it, the
    five the lost sample left unknown all in the run before then, at the batch form's start and
    flagged as the batch form flags it, its size start point to end point as the batch form
    measures it. Version 2 confirmed it on its first later velocity outside the threshold, the
    unknown ones counted, one to five samples after."""
    gaze, at = _trace(_TWELVE)
    [(whole_at, whole, _)] = _confirmations(gaze, at)
    lost = _lost(gaze, whole.start + into)

    found = _confirmations(lost, at)
    batch = detect(lost, at)

    assert [s.start for _, s, _ in found] == [s.start for s in batch] == [whole.start]
    assert [s.flagged for _, s, _ in found] == [s.flagged for s in batch] == [True]
    [(confirmed_at, saccade, flying)] = found
    assert confirmed_at - whole_at == 5 and flying
    assert saccade.amplitude_deg == _amplitude(lost, saccade.start, saccade.stop)


def test_a_short_saccade_a_lost_sample_leaves_five_measured_velocities_is_not_a_saccade():
    """**What "Require measured samples" costs** (version 3; the PI, 2026-11-04). A 4-sample
    saccade whose run is 7 velocities long, whole, and a sample lost 7 into it: five velocities
    outside the threshold, five unknown, then one inside it. Five are measured, short of six, so it
    is no saccade, online or in the batch form. Version 2 counted the run 10 long and confirmed it
    on the velocity that ends it, flagged; version 1 reported nothing."""
    gaze, at = _trace([(200, 4, 4.0, 0.0)])
    [(_, whole, _)] = _confirmations(gaze, at)
    assert [(s.start, s.stop - s.start) for s in detect(gaze, at)] == [(whole.start, 7)], \
        "whole, it is a saccade of seven measured velocities"
    lost = _lost(gaze, whole.start + 7)

    assert _confirmations(lost, at) == []
    assert detect(lost, at) == []


@pytest.mark.parametrize("before", range(-2, 4))
def test_a_saccade_whose_first_velocity_follows_a_lost_sample_is_marked(before):
    """A sample lost from three samples before the run's start to two into it: the run starts
    late or not at all, but its first velocity's window, or one of the two before it, held the
    lost sample, so the batch form flags it (`_saccade`'s window). It was reported online unflagged:
    an artifact the gap may have made, reported as though nothing were missing."""
    gaze, at = _trace(_TWELVE)
    [(_, whole, _)] = _confirmations(gaze, at)
    lost = _lost(gaze, whole.start - 1 + before)

    found = _confirmations(lost, at)
    batch = detect(lost, at)

    assert [(s.start, s.flagged) for _, s, _ in found] == [(s.start, s.flagged) for s in batch]
    assert [s.flagged for _, s, _ in found] == [True]


@pytest.mark.parametrize("shortest,reported", [(5, True), (6, False), (10, False)],
                         ids=["met by its measured velocities", "one measured short",
                              "met only with the unknown ones"])
def test_a_run_is_long_enough_only_by_its_measured_velocities(shortest, reported):
    """**The boundary** (version 3): the 4-sample saccade with a sample lost 7 into its run has
    five measured velocities outside the threshold, then five unknown, then one inside it. With
    `min_duration_samples` 5 it is a saccade, confirmed in flight on its fifth, at the batch form's
    start, unflagged, since nothing before it was lost; the batch form's run is carried through the
    loss and ends on that velocity inside the threshold, which it holds, flagged (version 8; version
    7 stopped it one past its fifth measured velocity, unflagged) -- and with 6 it is not, online or
    in the batch form, nor with 10, which version 2 met by counting the unknown ones, confirming it
    on the velocity that ends it, flagged."""
    gaze, at = _trace([(200, 4, 4.0, 0.0)])
    [(_, whole, _)] = _confirmations(gaze, at)
    lost = _lost(gaze, whole.start + 7)
    params = Params(min_duration_samples=shortest)

    found = _confirmations(lost, at, params)
    batch = detect(lost, at, params)

    assert [(s.start, s.flagged, flying) for _, s, flying in found] \
        == ([(whole.start, False, True)] if reported else [])
    assert [(s.start, s.stop, s.flagged) for s in batch] \
        == ([(whole.start, whole.start + 11, True)] if reported else [])


def _flagged_as_the_batch_form_would(velocities, start, centre):
    """`_saccade`'s flag over what a confirmation on the velocity at `centre` can know: whether
    the batch form leaves a velocity unknown from two samples before the run to the one before,
    a trace's first two, which have no window, not counted (version 7)."""
    return any(velocities[k] is None for k in range(max(HALF_WINDOW, start - HALF_WINDOW), centre))


def test_each_flag_is_the_batch_form_s_window_where_a_lost_sample_neighbours_a_saccade():
    """**The flag's window, both edges, swept** (seeded): 100 saccades of random size, length and
    direction, each with one sample lost from eight before its onset to four into it. Every
    confirmation is flagged exactly when the batch form leaves a velocity unknown from two samples
    before its run to the velocity that confirms it. The sweep holds runs whose nearest unknown
    velocity before them is two samples back, which the window takes, and three, which it does
    not, so a window one narrower or one wider fails here."""
    rng = random.Random(20261030)
    nearest = set()
    for _ in range(100):
        onset = rng.randint(150, 300)
        gaze, at = _trace([(onset, rng.randint(6, 16), rng.uniform(1.0, 9.0), rng.uniform(-3.0, 3.0))],
                          n=480, seed=rng.randint(0, 10**6))
        lost = _lost(gaze, onset + rng.randint(-8, 4))
        velocities = velocity(lost, at, Params())
        for k, saccade, _ in _confirmations(lost, at):
            centre = k - HALF_WINDOW
            assert saccade.flagged == _flagged_as_the_batch_form_would(
                velocities, saccade.start, centre), (onset, saccade)
            back = [d for d in (1, 2, 3) if velocities[saccade.start - d] is None]
            if back:
                nearest.add(back[0])

    assert {2, 3} <= nearest


def test_reset_forgets_where_the_last_trial_lost_a_sample():
    """`reset` starts the last unknown velocity over. Carried from a trial that lost a sample near
    its end, its index, past every sample of the next trial, would flag every run in it, so the
    next trial's clean saccade would be reported as touching a gap it never had."""
    gaze, at = _trace(_TWELVE)
    [(_, whole, _)] = _confirmations(gaze, at)
    detector = Detector()
    _online_with(detector, _lost(gaze, len(gaze) - 3), at)

    detector.reset()

    assert [(s.start, s.flagged) for s in _online_with(detector, gaze, at)] == [(whole.start, False)]


@pytest.mark.parametrize("moving_from,start", [(0, 3), (4, 4)],
                         ids=["from the first sample", "from the fifth"])
def test_a_run_at_a_trial_s_first_velocities_is_unflagged(moving_from, start):
    """`velocity` gives the first two samples no velocity, for want of a window, which is no loss
    of data (version 7; wl-preproc's spec at `c88fdc7`): neither form counts them for the flag, so
    a run from the trial's start is unflagged. With a two-velocity warmup the detector is ready on
    its second velocity, the trace's fourth: an eye moving from the first sample is outside the
    threshold there, so its run starts at 3, sample 1's velocity two back, and was flagged until
    version 7; with the eye moving later the first run starts at 4, unflagged then too."""
    rng = random.Random(11)
    gaze = [(0.5 * max(0, i - moving_from) + rng.gauss(0, 0.02), rng.gauss(0, 0.02))
            for i in range(40)]
    at = [i * DT for i in range(40)]
    params = Params(warmup_samples=2)

    k, saccade, _ = _confirmations(gaze, at, params)[0]

    assert (saccade.start, saccade.flagged) == (start, False)
    assert saccade.flagged == _flagged_as_the_batch_form_would(
        velocity(gaze, at, params), saccade.start, k - HALF_WINDOW)


def _fixating(n: int = 600, noise: float = 0.02, seed: int = 1):
    """Fixation, Gaussian noise `noise` degrees on each axis and nothing else, sampled at `FS`."""
    rng = random.Random(seed)
    return [(rng.gauss(0, noise), rng.gauss(0, noise)) for _ in range(n)], [i * DT for i in range(n)]


def _stepped(gaze, at: int = 300, step: float = 0.12):
    """`gaze` with the eye stepped `step` degrees to the right from sample `at`: one velocity
    outside the threshold, and no saccade."""
    return [(x + (step if i >= at else 0.0), y) for i, (x, y) in enumerate(gaze)]


@pytest.mark.parametrize("lost", [302, 303])
def test_a_lost_sample_beside_one_noise_velocity_is_no_saccade(lost):
    """**The question the PI answered on 2026-11-04** (the saccade-gap-onset review's I1, its
    probe 3(a)): fixation, a 0.12° step of the eye at sample 300 and no saccade, and sample `lost`
    lost. A velocity or two outside the threshold, then the five the lost sample leaves unknown,
    then one inside it: version 2 counted that a run of six or more, a saccade, flagged, online and
    in the batch form, where version 1 and wl-preproc report nothing. "Require measured samples
    (Recommended)": it is no saccade, live or batch."""
    gaze, at = _fixating()
    stepped = _stepped(gaze)
    assert _confirmations(stepped, at) == [] and detect(stepped, at) == [], \
        "whole, the step is no saccade"
    trace = _lost(stepped, lost)
    velocities = velocity(trace, at, Params())
    eta = thresholds(velocities, Params())
    outside = [k for k in range(290, 312)
               if velocities[k] is not None and _outside(velocities[k], *eta)]
    unknown = [k for k in range(290, 312) if velocities[k] is None]
    assert 1 <= len(outside) < DEFAULT_MIN_DURATION_SAMPLES \
        and len(outside) + len(unknown) >= DEFAULT_MIN_DURATION_SAMPLES \
        and outside[-1] + 1 == unknown[0], "the unknown velocities must be what made it six"

    assert _confirmations(trace, at) == []
    assert detect(trace, at) == []


# ---------------------------------------------------------------------------
# wl-preproc's lost-data rules, checked rule by rule (version 7)
# ---------------------------------------------------------------------------
#
# A rule-by-rule check of wl-preproc's spec for the shared rule (the PI's "Agree: bridge lost data";
# their spec `d0023af`, not yet approved by him) against this detector found five rules where ours
# was the less true detector whatever that spec's approval says (the controller's rulings of
# 2026-11-06): R3, a value that is no number; R11, the lost-stretch bound on an `i / fs` clock;
# R16 and R19, where a run ends after a loss; R18, the flag's window. Each test is the check's own
# case, on its trace.


def _minimum_jerk(onset: int = 200, duration: int = 30, amplitude: float = 8.0, n: int = 600,
                  noise: float = 0.01, seed: int = 3):
    """**The check's trace**: an `amplitude`-degree minimum-jerk saccade along x, `duration`
    samples from `onset`, Gaussian noise of `noise` degrees on each axis, at 500 Hz with
    `at[i] = i / 500`. Clean, `[201, 230)`, unflagged, 7.981°."""
    rng = random.Random(seed)
    gaze = []
    for i in range(n):
        tau = min(max((i - onset) / duration, 0.0), 1.0)
        reach = 10 * tau ** 3 - 15 * tau ** 4 + 6 * tau ** 5
        gaze.append((amplitude * reach + rng.gauss(0, noise), rng.gauss(0, noise)))
    return gaze, [i / FS for i in range(n)]


def _runs(trace, at):
    """`detect`'s runs as `(start, stop, flagged)`."""
    return [(s.start, s.stop, s.flagged) for s in detect(trace, at)]


def _online_closing(trace, at, params: Params = Params()):
    """The online detector over `trace`: each confirmation's `(start, flagged)`, and for each
    confirmed run that closed, the sample it closed on and the stop it closed with
    (`Detector.last_stop`). A run too short to confirm closes unreported, and is not listed."""
    detector, confirmed, closed, reported = Detector(params=params), [], [], False
    for k, (t, g) in enumerate(zip(at, trace)):
        flying = detector.in_flight
        saccade = detector.accept(t, g)
        if saccade is not None:
            confirmed.append((saccade.start, saccade.flagged))
            reported = True
        if flying and not detector.in_flight:
            if reported:
                closed.append((k, detector.last_stop))
            reported = False
    return confirmed, closed


@pytest.mark.parametrize("at_sample", [50, 212], ids=["in fixation", "inside the saccade"])
def test_a_position_that_is_no_number_is_a_lost_sample_in_the_batch_form(at_sample):
    """**R3.** One NaN in the trace, at 50 in fixation or at 212 inside the saccade: the batch form
    took the NaN velocities into its thresholds, whose median-based scale came out zero, and found
    no saccade at all. It is a lost sample now, before any velocity, as the gaze world's parse
    makes it on the rig (d932cb3): the trace detects as with that sample missing, and online, fed
    by a gaze world whose datagram there is no number, confirms and closes the same run."""
    gaze, at = _minimum_jerk()
    trace = list(gaze)
    trace[at_sample] = (math.nan, trace[at_sample][1])
    missing = _lost(gaze, at_sample)

    assert _runs(trace, at) == _runs(missing, at) and _runs(missing, at)
    payloads = [(0.0, _datagram(math.nan, y, k) if k == at_sample else _datagram(x, y, k))
                for k, (x, y) in enumerate(gaze)]
    detector = Detector()
    world = Tracked(Tracker(staleness=_FRAME / 2),
                    Mapping(version=1, targets=(), left=_IDENTITY, right=_IDENTITY), _RESPOND,
                    _FRAME, {}, source=Replay(payloads=payloads), detector=detector)
    world.began("respond", 1)
    starts = []
    for frame in range(1, len(gaze) + 1):
        world.display({}, frame)
        if detector.onset is not None:
            starts.append(detector.onset.start)
    assert starts == [start for start, _ in _online_closing(missing, at)[0]] == [run[0] for run in _runs(missing, at)]


@pytest.mark.parametrize("onset", [190, 198], ids=["a stretch the clock rounds over 50 ms",
                                                   "one it rounds under"])
def test_the_same_lost_stretch_carries_a_run_wherever_it_falls(onset):
    """**R11.** The same loss, 24 samples from 16 into a 60-sample saccade, its measured samples
    either side 25 apart, 50 ms: on an `i / 500` clock their difference is 0.050000000000000044 s
    from 205 and 0.04999999999999999 s from 213, so it ended the run in one place and carried it
    in the other. Compared with `max_gap_s` plus 1e-9 s it carries in both, one flagged run, batch
    and online alike."""
    gaze, at = _minimum_jerk(onset=onset, duration=60)
    trace = _lost(gaze, *range(onset + 16, onset + 40))

    runs = _runs(trace, at)
    confirmed, closed = _online_closing(trace, at)

    assert len(runs) == 1 and runs[0][2] and runs[0][1] > onset + 40
    assert [start for start, _ in confirmed] == [runs[0][0]]
    assert [stop for _, stop in closed] == [runs[0][1]]


def _stopped_in_the_gaze_world(gaze, lost) -> int:
    """Where the gaze world puts the eye at rest (`Tracked._stopped`) after `gaze` is sent through
    it, the datagrams `lost` never arriving and the tracker's staleness half a frame, so each is a
    lost sample to the detector."""
    payloads = [(0.0, "" if k in lost else _datagram(x, y, k)) for k, (x, y) in enumerate(gaze)]
    world = Tracked(Tracker(staleness=_FRAME / 2),
                    Mapping(version=1, targets=(), left=_IDENTITY, right=_IDENTITY), _RESPOND,
                    _FRAME, {}, source=Replay(payloads=payloads))
    world.began("respond", 1)
    for frame in range(1, len(gaze) + 1):
        world.display({}, frame)
    return world._stopped


@pytest.mark.parametrize("ends", ["a long loss", "the trace's end"])
def test_a_run_a_long_loss_or_the_trace_ends_stops_at_its_last_measured_velocity(ends):
    """**R16, and the trace's end** (version 7, kept by version 8). A run ended by a loss longer
    than the bound (`None` at 214 to 239), and one whose last samples are lost to the trace's end
    (`None` at 209 to 214 of 215): the loss is withheld, no measured sample after it within the
    bound, so the run stops one past its last measured velocity, never past the loss and never
    taking in its lost samples, its size measured to that sample, unflagged. The long loss had
    stopped it at the first sample past the bound, `[201, 239)` and 3.008°. Online the run the long
    loss ends closes with the same stop (`last_stop`), and the gaze world puts the eye at rest on
    that sample's frame; the one at the trace's end is still in flight there."""
    gaze, at = _minimum_jerk()
    if ends == "a long loss":
        lost, run, size = range(214, 240), (201, 212), 2.095
    else:
        gaze, at = gaze[:215], at[:215]
        lost, run, size = range(209, 215), (201, 207), 0.452
    trace = _lost(gaze, *lost)

    found = detect(trace, at)

    assert [(s.start, s.stop, s.flagged) for s in found] == [(*run, False)]
    assert found[0].amplitude_deg == pytest.approx(size, abs=1e-3)
    if ends == "a long loss":
        assert [stop for _, stop in _online_closing(trace, at)[1]] == [run[1]]
        assert _stopped_in_the_gaze_world(gaze, lost) == run[1] + 1, "sample k is frame k + 1's"
    else:
        assert _online_closing(trace, at) == ([(run[0], False)], [])


@pytest.mark.parametrize("duration, lost, stop", [
    (12, range(209, 213), 216),
    (30, range(209, 229), 232),
], ids=["R19's case, a 12-sample saccade's last four samples lost",
        "the review's worst, an 8° saccade 20 samples lost from 209"])
def test_a_run_that_reaches_a_short_loss_ends_on_the_first_measured_sample_after_it(
        duration, lost, stop):
    """**Version 8** (ruling 1 on the review of version 7, its I2; wl-preproc's shared wording of
    2026-11-06): a saccade whose landing falls in a loss within `max_gap_s`. Its run is carried
    through the loss as one inside a run is (R11), and the first measured velocity after it, inside
    the threshold, ends it on that sample, which it holds: its stop one past it, its size measured
    to it, the landing, and flagged, the loss's unknown velocities inside it. Version 7 cut it back
    to its last measured velocity before the loss and reported it unflagged: `[200, 207)` and
    4.008°, and `[201, 207)` and 0.452° of an 8° saccade, under the 1° microsaccade cut. Online the
    run closes with the same stop (`last_stop`), and the gaze world puts the eye at rest on that
    sample's frame."""
    gaze, at = _minimum_jerk(duration=duration)
    trace = _lost(gaze, *lost)
    velocities = velocity(trace, at, Params())
    assert velocities[stop - 1] is not None and all(
        v is None for v in velocities[lost[0] - HALF_WINDOW:stop - 1]), \
        "the landing must be the first measured velocity after the loss"
    [whole] = detect(gaze, at)

    found = detect(trace, at)

    assert [(s.start, s.stop, s.flagged) for s in found] == [(whole.start, stop, True)]
    assert found[0].amplitude_deg == _amplitude(trace, whole.start, stop) \
        == pytest.approx(whole.amplitude_deg, abs=0.05)
    assert [stop for _, stop in _online_closing(trace, at)[1]] == [stop]
    assert _stopped_in_the_gaze_world(gaze, lost) == stop + 1, "sample k is frame k + 1's"


def test_every_saccade_whose_landing_falls_in_a_short_loss_is_measured_to_its_landing():
    """**The review's sweep, reduced** (`trailing_loss.py` among the research probes): minimum-jerk
    saccades of 12 and 30 samples, of 2° and 8°, each losing 1 to 24 samples from seven into it to
    two past its end, so the run has its start before the loss reaches it. Each is one run at the
    whole trace's start, its size within 0.05° of the whole trace's; one the loss reaches, its
    velocities unknown from the whole run's closing one or before, is flagged and measured to the
    first sample after the loss whose velocity is measured, and one it does not is the whole
    trace's; or none, where too few of its velocities before the loss are measured. Online each
    closes with the batch form's stop (`last_stop`). Version 7 cut 1316 of the review's 2970 back
    to before the loss, unflagged, down to 6% of the movement."""
    measured = 0
    for duration in (12, 30):
        for amplitude in (2.0, 8.0):
            gaze, at = _minimum_jerk(duration=duration, amplitude=amplitude)
            [whole] = detect(gaze, at)
            for first in range(207, 200 + duration + 3, 2):
                for m in (1, 3, 6, 10, 20, 24):
                    trace = _lost(gaze, *range(first, first + m))
                    velocities = velocity(trace, at, Params())

                    found = detect(trace, at)

                    case = (duration, amplitude, first, m)
                    closed = [stop for _, stop in _online_closing(trace, at)[1]]
                    if not found:
                        assert first - HALF_WINDOW - whole.start < DEFAULT_MIN_DURATION_SAMPLES \
                            and closed == [], case
                        continue
                    [run] = found
                    reached = whole.stop >= first - HALF_WINDOW
                    assert (run.start, run.flagged) == (whole.start, reached), case
                    assert velocities[run.stop - 1] is not None, case
                    assert run.stop > first + m if reached else run.stop == whole.stop, case
                    assert abs(run.amplitude_deg - whole.amplitude_deg) < 0.05, case
                    assert closed == [run.stop], case
                    measured += reached

    assert measured > 100


def test_the_batch_flag_reads_the_run_and_the_two_samples_before_it():
    """**R18.** The batch form flagged a run whose window touched an unknown velocity in
    `[start - 2, stop + 2)`, so a sample lost three after the run's stop (233) flagged it, which
    the online form, flagging `[start - 2, confirmation]`, did not. It reads `[start - 2, stop)`
    now, as online does: unflagged."""
    gaze, at = _minimum_jerk()
    trace = _lost(gaze, 233)

    assert _runs(trace, at) == [(201, 230, False)]
    assert _online_closing(trace, at)[0] == [(201, False)]


@pytest.mark.parametrize("edge, lose", [("start", ()), ("start", (6,)), ("end", ()), ("end", (590,))],
                         ids=["from the trace's start", "from its start, a sample lost",
                              "to the trace's end", "to its end, a sample lost"])
def test_a_trace_s_edges_are_no_loss_of_data_for_the_flag(edge, lose):
    """**R18 at a trace's edges** (wl-preproc's answer, their spec at `c88fdc7`): the flag's window
    is clipped to the trace, and only a velocity unknown because data was lost flags a run. The
    first and last two velocities are unknown only because their windows run off the trace, which
    is no loss of data, so a run from the trace's start, or one reaching its end, is unflagged
    with nothing lost, batch and online, and flagged when a sample in its window is. Until then the
    start's two flagged a run from sample 0, both forms, and the end's a run reaching it in the
    batch form. Online is ready only after its warmup's velocities, so at the start it runs with a
    warmup of two, as `test_a_run_at_a_trial_s_first_velocities_is_unflagged` does, and its run
    starts later. The sample lost there is 6, whose unknown velocities from 4 withdraw from the
    scale both of the two the detector was ready on (`thresholds`' complete windows): version 8,
    re-taking the thresholds over none, stopped being ready and dropped the run, so this test lost
    sample 8 in its place; version 9 keeps them (the review of version 8, its N1). A sample lost
    nearer the start than 5 is withheld (version 10; nearer than 3 in version 9), no loss of data a
    run is carried across (`test_a_loss_within_four_samples_of_a_trace_s_edge_is_withheld`)."""
    gaze, at = _minimum_jerk(onset=0) if edge == "start" else _minimum_jerk(onset=580)
    trace = _lost(gaze, *lose)

    runs = _runs(trace, at)

    assert len(runs) == 1 and runs[0][2] is bool(lose)
    if edge == "start":
        online = _online_closing(trace, at, Params(warmup_samples=2))[0]
        assert runs[0][0] <= 3 and [flagged for _, flagged in online] == [bool(lose)]
    else:
        assert runs[0][1] == len(trace) - HALF_WINDOW, "it stops at its last measured velocity"


#: A 60-sample saccade at sample 200, whose run starts at 198 and has six measured velocities (198
#: to 203) before sample 206, and is still moving 30 samples on.
_SIXTY = [(200, 60, 24.0, 0.0)]


@pytest.mark.parametrize("lost, runs", [
    (24, [(198, 261, True)]),
    (25, [(198, 204, False), (233, 261, False)]),
    (200, [(198, 204, False)]),
], ids=["50 ms from the last measured sample to the next", "52 ms", "400 ms"])
def test_a_run_is_carried_across_a_short_loss_and_ended_by_a_long_one(lost, runs):
    """**A lost stretch is bounded** (version 5; the PI, in wl-preproc's session of 2026-11-06,
    "Agree: bridge lost data": a saccade is carried across a short loss of data, counted and
    flagged). `lost` samples go missing from 206, inside `_SIXTY`'s run, after its sixth measured
    velocity. A stretch from the last measured sample, 205, to the next of `max_gap_s` or less, 25
    samples, carries the run, flagged, to where the eye is seen at rest. A longer one ends it, the
    run so far kept, one past its last measured velocity (version 7): `[198, 204)`, unflagged, its
    lost samples outside it; the eye still moving after 52 ms of nothing is a run of its own, its
    first velocities' windows reading the loss, which is withheld, so unflagged (version 8; flagged
    until then, `test_a_run_just_after_a_long_loss_is_unflagged`). After 400 ms it has stopped.
    Until version 5 a stretch of any length carried the run while the missing samples kept
    arriving. **Online, each confirmed run closes with the batch form's stop**
    (`Detector.last_stop`)."""
    gaze, at = _trace(_SIXTY)
    trace = _lost(gaze, *range(206, 206 + lost))

    assert _runs(trace, at) == runs
    confirmed, closed = _online_closing(trace, at)
    assert [start for start, _ in confirmed] == [run[0] for run in runs]
    assert [stop for _, stop in closed] == [run[1] for run in runs]


@pytest.mark.parametrize("case", ["after 52 ms of nothing", "the review's case 17",
                                  "after a loss from the trace's start"])
def test_a_run_just_after_a_long_loss_is_unflagged(case):
    """**Version 8** (M1 of the review of version 7; wl-preproc's shared wording of 2026-11-06): a
    loss no run is carried across -- from the last measured sample to the next longer than
    `max_gap_s`, or with no measured sample before it -- is withheld, a break in the data rather
    than a loss inside a run, and the unknown velocities it leaves where a run could next begin flag
    nothing, as their withheld samples flag nothing. So a run starting within two samples of it is
    unflagged, batch and online. Version 7 flagged it, its first velocities' windows reading the
    loss: `_SIXTY` with 25 samples lost from 206, its second run `(233, 261)`; the review's case 17,
    a 75-sample saccade of 13.4° from sample 139 with 140 to 165 lost, `(168, 210)`; and a saccade
    at sample 12 of a trace whose first ten samples are lost. A short loss there still flags it
    (`test_a_saccade_whose_first_velocity_follows_a_lost_sample_is_marked`)."""
    if case == "after 52 ms of nothing":
        gaze, at = _trace(_SIXTY)
        trace, run = _lost(gaze, *range(206, 231)), (233, 261)
    elif case == "the review's case 17":
        gaze, at = _minimum_jerk(onset=139, duration=75, amplitude=13.44, n=560, seed=17)
        trace, run = _lost(gaze, *range(140, 166)), (168, 210)
    else:
        gaze, at = _minimum_jerk(onset=12)
        trace, run = _lost(gaze, *range(10)), (13, 41)
    velocities = velocity(trace, at, Params())
    assert velocities[run[0] - HALF_WINDOW] is None, \
        "the run's flag window must hold one of the loss's unknown velocities"

    found = [(s.start, s.stop, s.flagged) for s in detect(trace, at)]

    assert (*run, False) in found
    if case != "after a loss from the trace's start":
        assert (run[0], False) in _online_closing(trace, at)[0]


# ---------------------------------------------------------------------------
# Each stretch of unknown velocities judged whole (version 9)
# ---------------------------------------------------------------------------
#
# wl-preproc's input rule for its detector (`contract_fixtures.detector_input`, by
# `validity._uncarried`, on its branch `replay2/eye-lost` at `bb6180e`, the rule of its contract
# fixtures v3): a lost sample makes unknown every velocity whose window holds it, and each maximal
# stretch of unknown velocities is carried only when the samples either side of it have known
# velocities (version 10, wl-preproc's change of 2026-11-06; in the trace, in version 9) and every
# measured sample from the one before it to the one after it is within `max_gap_s` of the measured
# sample before; otherwise the whole stretch is withheld. Version 8 judged each loss alone.


@pytest.mark.parametrize("between, flagged", [(4, False), (5, True)],
                         ids=["four measured samples between: one stretch, withheld whole",
                              "five: two stretches, the short loss's carried"])
def test_a_short_loss_within_four_samples_of_a_long_one_is_withheld_with_it(between, flagged):
    """**Version 9.** A loss makes unknown the velocities two samples either side of it, so two
    losses with four measured samples or fewer between them leave no velocity known between them:
    one stretch, judged whole. Fixation, 30 samples lost from 262 (62 ms from the last measured
    sample to the next, past `max_gap_s`: withheld), then `between` measured samples, two more
    lost, and a saccade at 300 whose run starts at 301, its flag window reading the second loss's
    last unknown velocities. With four between, the short loss is part of the long loss's stretch,
    withheld with it, and flags nothing, as wl-preproc labels it (INVALID); version 8 judged each
    loss alone and flagged the run, batch and online. With five a velocity is known between them,
    the short loss is a stretch of its own, carried, and flags the run in both versions."""
    gaze, at = _minimum_jerk(onset=300)
    short = 292 + between
    trace = _lost(gaze, *range(262, 292), short, short + 1)
    velocities = velocity(trace, at, Params())
    assert all(v is None for v in velocities[260:short + 4]) is (between <= 4), \
        "one stretch exactly when no velocity between the two losses is known"
    assert velocities[299] is None and velocities[301] is not None

    assert _runs(trace, at) == [(301, 330, flagged)]
    assert _online_closing(trace, at)[0] == [(301, flagged)]


def test_two_short_losses_within_four_samples_are_one_stretch_carried_by_each_loss_s_length():
    """**Version 9, judged as wl-preproc's code judges it**: a stretch is carried when each measured
    sample, from the one before it to the one after it, is within `max_gap_s` of the measured
    sample before it -- so by each loss's own length, not by the stretch's span. A 30° movement
    over 200 samples from 200 loses 20 samples from 230 and 20 from 251, one measured sample
    between them: one stretch of unknown velocities, 228 to 272, 84 ms from the last measured
    sample before it to the first after it, each loss 42 ms. Carried, so one run across it,
    flagged, batch and online closing with the same stop, as wl-preproc's code gives it (its
    labels LOST throughout, `n_lost` 45). Version 8, judging each loss alone, carried it too; a
    rule reading the stretch's span would end the run at 228."""
    gaze, at = _minimum_jerk(onset=200, duration=200, amplitude=30.0)
    trace = _lost(gaze, *range(230, 250), *range(251, 271))
    velocities = velocity(trace, at, Params())
    assert [k for k in range(200, 300) if velocities[k] is None] == list(range(228, 273))
    assert at[271] - at[229] > Params().max_gap_s >= at[250] - at[229]

    [run] = detect(trace, at)

    assert (run.start, run.stop, run.flagged) == (214, 385, True)
    confirmed, closed = _online_closing(trace, at)
    assert len(confirmed) == 1 and [stop for _, stop in closed] == [run.stop]


def _carried_at(trace, at) -> list:
    """The velocities `detect` carries a run across (`_carried`), by index."""
    carried = _carried(trace, at, velocity(trace, at, Params()), Params())
    return [k for k, inside in enumerate(carried) if inside]


@pytest.mark.parametrize("onset, lose, run, carried", [
    (0, 1, (4, 29, False), []), (0, 2, (5, 29, False), []), (0, 3, (6, 29, False), []),
    (0, 4, (7, 29, False), []), (0, 5, (2, 29, True), [3, 4, 5, 6, 7]),
    (580, 594, (581, 598, True), [592, 593, 594, 595, 596]), (580, 595, (581, 593, False), []),
    (580, 596, (581, 594, False), []), (580, 597, (581, 595, False), []),
    (580, 598, (581, 596, False), []), (580, 599, (581, 597, False), []),
], ids=["sample 1 lost", "sample 2 lost", "sample 3 lost", "sample 4 lost",
        "sample 5 lost: carried", "the sixth-last lost: carried", "the fifth-last lost",
        "the fourth-last lost", "the third-last lost", "the second-last lost", "the last lost"])
def test_a_loss_within_four_samples_of_a_trace_s_edge_is_withheld(onset, lose, run, carried):
    """**Version 10** (wl-preproc's rule of 2026-11-06, agreed with the controller): a stretch of
    unknown velocities is carried only when the samples either side of it have known velocities, so
    not when one of them is among a trace's first or last two, which have no window. A lost sample
    makes unknown the velocities two either side of it, so a loss within four samples of either end
    is withheld. A saccade from sample 0 with sample 3 or 4 lost, the stretch beginning beside one
    of the trace's first two samples, is no longer flagged (version 9 carried it, the sample before
    it being in the trace, and flagged the run); with sample 5 lost the stretch begins beside sample
    2, carried, and the run, open from velocity 2, is carried across it, flagged. At the end a loss
    fourth- or fifth-last is withheld too, where version 9 carried it, and a run reaching it stops
    at its last measured velocity outside the threshold, unflagged, as version 9's did (its next
    velocity, one of the last two, has no window): only `_carried` tells the two apart there.
    wl-preproc's run ended on the zero velocity its `local_velocity` fills in at the last two
    samples, flagged, until its change. Sixth-last, the stretch ends beside sample 597, carried, and
    the run lands there. Within two of either end the loss was withheld in version 9 too, its
    stretch reaching the edge's own velocities as version 9 marked them. **The batch form only**:
    online a run cannot start within two velocities of a stretch from the trial's first velocity,
    the third sample's, the detector not being ready (the two velocities after an unknown one are
    never taken, and its scale needs two), and a trial has no end the detector sees."""
    gaze, at = _minimum_jerk(onset=onset)
    trace = _lost(gaze, lose)

    assert _runs(trace, at) == [run]
    assert _carried_at(trace, at) == carried


@pytest.mark.parametrize("edge, after, run",
                         [("start", 0, (3, 20, False)), ("end", 598, (581, 597, False))],
                         ids=["between samples 0 and 1", "between the last two samples"])
def test_a_break_in_time_beside_a_trace_s_first_or_last_two_samples_is_withheld(edge, after, run):
    """**The break form of the rule** (the review of version 9, its M2): a break in time of 60 ms
    makes unknown the velocities whose windows hold the two samples either side of it, as a lost
    sample does. Between samples 0 and 1 the only velocity with a window it makes unknown is 2's,
    beside velocity 1, which has none: withheld (version 10's rule; in version 9 the stretch reached
    velocity 0, marked unknown for the break in its clipped window), so a saccade from sample 0 over
    20 samples is `(3, 20)`, unflagged; carried, it would be flagged, as version 9 flagged it with
    that mark removed. Between the last two only velocity 597 is unknown, beside 598: withheld, and
    nothing carried. Neither stretch holds a break between two measured samples of its own, so the
    time from one to the next does not withhold it; only the edge does."""
    gaze, at = (_minimum_jerk(onset=0, duration=20, seed=1) if edge == "start"
                else _minimum_jerk(onset=580))
    at = [t + (0.06 if k > after else 0.0) for k, t in enumerate(at)]

    assert _runs(gaze, at) == [run]
    assert _carried_at(gaze, at) == []


def _complete(velocities) -> list:
    """The indices of `velocities` whose windows hold known velocities only: each velocity from two
    before to two after known, a trace's first and last two, which have no window, apart."""
    last = len(velocities) - HALF_WINDOW
    return [n for n, v in enumerate(velocities)
            if v is not None and all(velocities[m] is not None
                                     for m in range(max(n - HALF_WINDOW, HALF_WINDOW),
                                                    min(n + HALF_WINDOW + 1, last)))]


def test_the_scale_leaves_out_the_measured_velocities_beside_a_loss():
    """**Version 8** (M2 of the review of version 7; wl-preproc's shared wording of 2026-11-06):
    the thresholds are taken over complete windows of known velocities, as wl-preproc's scale is,
    so a loss leaves out, beside the velocities it makes unknown, the two measured ones either side
    of them, whose own windows hold an unknown one. On R16's trace (`None` at 214 to 239, velocities
    212 to 241 unknown) that is 210, 211, 242 and 243: 562 velocities, thresholds (6.845, 6.634)
    as theirs, where version 7 took 566 and (6.900, 6.634)."""
    gaze, at = _minimum_jerk()
    velocities = velocity(_lost(gaze, *range(214, 240)), at, Params())
    known = [n for n, v in enumerate(velocities) if v is not None]
    taken = _complete(velocities)
    assert sorted(set(known) - set(taken)) == [210, 211, 242, 243] and len(taken) == 562

    eta = thresholds(velocities, Params())

    assert eta == (DEFAULT_LAMBDA * median_scale([velocities[n][0] for n in taken]),
                   DEFAULT_LAMBDA * median_scale([velocities[n][1] for n in taken]))
    assert eta == pytest.approx((6.845, 6.634), abs=1e-3)


def test_a_lost_stretch_exactly_max_gap_s_long_carries_the_run():
    """**The bound is inclusive**, as the gap between two samples is: with `max_gap_s` the
    24-sample loss's own stretch as the clock writes it, from the last measured sample, 205, to the
    next, 230, the run is carried, batch and online, as with the default bound."""
    gaze, at = _trace(_SIXTY)
    trace = _lost(gaze, *range(206, 230))
    params = Params(max_gap_s=at[230] - at[205])

    assert [(s.start, s.stop, s.flagged) for s in detect(trace, at, params)] == [(198, 261, True)]
    assert [stop for _, stop in _online_closing(trace, at, params)[1]] == [261]


@pytest.mark.parametrize("ends", ["a break in time", "the trace's end"])
def test_a_run_a_gap_or_the_trace_ends_is_long_enough_only_by_its_measured_velocities(ends):
    """**The batch form's two other ways a run ends apply the rule too** (the review of
    2026-11-06, its I2): the noise velocity beside a lost sample (`_stepped`, sample 302 lost) whose
    run is ended by a 0.1 s hole in time at sample 306, or by the trace ending there, rather than
    by a velocity inside the threshold. One measured velocity, the rest unknown: no saccade, where
    version 2's rule, the run's length with its unknown velocities, made it (299, 306)."""
    gaze, at = _fixating()
    trace = _lost(_stepped(gaze), 302)
    if ends == "a break in time":
        at = [t + (0.1 if i >= 306 else 0.0) for i, t in enumerate(at)]
    else:
        trace, at = trace[:306], at[:306]
    velocities = velocity(trace, at, Params())
    eta = thresholds(velocities, Params())
    assert [k for k in range(290, 306) if velocities[k] is not None and _outside(velocities[k], *eta)] \
        == [299] and all(velocities[k] is None for k in range(300, 306)), \
        "one velocity outside the threshold, then unknown ones to where the run ends"

    assert detect(trace, at) == []


class _Pinned(Detector):
    """**The online detector with its thresholds held**, at `eta`: the batch form's, so the two
    forms' rule is compared apart from the online threshold, which is the trial's so far and
    differs from the whole trace's by design (S5 §5: per trial and adaptive)."""

    def __init__(self, eta: "tuple[float, float]") -> None:
        super().__init__()
        self.eta = eta

    def _refresh(self) -> None:
        self._eta_x, self._eta_y = self.eta


@pytest.mark.parametrize("seed", [20261104, 5, 9, 23, 28])
def test_every_run_is_confirmed_while_it_is_open(seed):
    """**Version 3 confirms a run only while it is open** (seeded): 200 saccades of 2 to 16
    samples, of random size and direction, each losing one to three samples from six before its
    onset to twelve into it. A run's measured velocities are counted as they come, so the one that
    makes six is outside the threshold and the run still open: every confirmation is made in
    flight. Version 2 confirmed some on the velocity that ends the run.

    **And online and batch apply one rule**: with the online thresholds held at the batch form's
    (`_Pinned`), the online detector reports exactly the saccades the batch form does, at the same
    starts. Left adaptive, the online threshold is the trial's so far, and a run near it can have
    six measured velocities outside one threshold and five outside the other: compared so, with
    starts within two samples, this held on the first seed and failed on four of these (the review
    of 2026-11-06, its M4; 53 of 12,200 traces over 61 seeds, against none held)."""
    rng = random.Random(seed)
    confirmed = 0
    for _ in range(200):
        onset = rng.randint(150, 300)
        gaze, at = _trace([(onset, rng.randint(2, 16), rng.uniform(1.0, 9.0), rng.uniform(-3.0, 3.0))],
                          n=480, seed=rng.randint(0, 10**6))
        lost = _lost(gaze, *{onset + rng.randint(-6, 12) for _ in range(rng.randint(1, 3))})
        found = _confirmations(lost, at)
        confirmed += len(found)
        assert all(flying for _, _, flying in found), (onset, found)
        held = _Pinned(thresholds(velocity(lost, at, Params()), Params()))
        assert [s.start for t, g in zip(at, lost) if (s := held.accept(t, g)) is not None] \
            == [s.start for s in detect(lost, at)], onset

    assert confirmed > 100


# ---------------------------------------------------------------------------
# A saccade measured from before a short loss at its take-off (version 11)
# ---------------------------------------------------------------------------
#
# The mirror of version 8's landing rule (wl-preproc's final review of 2026-11-07, its I2, agreed by
# both sessions that day; engineering under the PI's "Agree: bridge lost data"): an unknown velocity
# never opens a run, so a run whose take-off a short loss hides opens on its first measured velocity
# outside the threshold, mid-flight. Detection is unchanged; its size is measured from the last
# sample with a known velocity before the carried stretch, where the eye took off, to its last.


@pytest.mark.parametrize("lose, start, took_off", [((199,), 202, 196), ((199, 200), 203, 196),
                                                   (tuple(range(180, 202)), 204, 177)],
                         ids=["one sample lost", "two samples lost",
                              "twenty-two lost, 46 ms, longer than the online ring"])
def test_a_saccade_whose_take_off_a_short_loss_hides_is_measured_from_before_the_loss(
        lose, start, took_off):
    """**Version 11.** v1's centre-horizontal step (v2's trace, `(199, 213)`, 7.997°) with samples
    lost where it takes off: the run still opens on its first measured velocity outside the
    threshold, `start` as version 10 gives it, and is flagged, the carried stretch's last unknown
    velocity just before it; its size is the true angle from the last sample with a known velocity
    before that stretch (196 for one or two lost, 177 for twenty-two) to its last, the whole step's
    to 0.05°, as a run carried to its landing is measured (version 8). Version 10 measured it from
    its first sample, mid-flight: 6.551° for one sample lost, 5.802° for two, 5.082° for twenty-two.
    Online the confirmation is measured from the same sample, kept as the stretch began, which no
    five-sample ring still holds when the run opens after twenty-two. **The take-off samples are
    written out** (review 9 of the saccade rules, its M1, 2026-11-07): until then a helper walked
    back to them as `saccade._took_off` does, so it agreed with whatever walk the code took."""
    gaze, at = _ours_on(_TRACES["centre-horizontal"])
    [whole] = detect(gaze, at)
    assert (whole.start, whole.stop, whole.flagged) == (199, 213, False)
    trace = _lost(gaze, *lose)
    assert _carried_at(trace, at) == list(range(took_off + 1, start))

    [run] = detect(trace, at)

    assert (run.start, run.stop, run.flagged) == (start, 213, True)
    assert run.amplitude_deg == _amplitude(trace, took_off, run.stop) \
        == pytest.approx(whole.amplitude_deg, abs=0.05)
    [(_, confirmed, _)] = _confirmations(trace, at)
    assert (confirmed.start, confirmed.flagged) == (start, True)
    assert confirmed.amplitude_deg == _amplitude(trace, took_off, confirmed.stop)


def test_a_1_5_degree_saccade_whose_take_off_a_lost_sample_hides_stays_a_saccade():
    """**What version 11 changes on the cut**: a 1.5° minimum-jerk saccade over 12 samples, `(201,
    212)` whole, its sample 202 lost. Its run opens at 205, after the stretch of unknown velocities
    the loss leaves (200 to 204), and version 10 measured it from there, 0.982°, under wl-preproc's
    1° microsaccade cut (`microsaccade_max_deg`): a microsaccade by its label. Measured from 199, the
    last sample with a known velocity before the stretch, it is 1.500°, a saccade, as the whole
    trace's 1.489° is."""
    gaze, at = _minimum_jerk(duration=12, amplitude=1.5)
    cut = _V2["defaults"]["microsaccade_max_deg"]
    [whole] = detect(gaze, at)
    assert (whole.start, whole.stop) == (201, 212) and whole.amplitude_deg >= cut
    trace = _lost(gaze, 202)

    [run] = detect(trace, at)

    assert (run.start, run.stop, run.flagged) == (205, 212, True)
    assert ("saccade" if run.amplitude_deg >= cut else "microsaccade") == "saccade"
    assert run.amplitude_deg == _amplitude(trace, 199, 212) \
        == pytest.approx(whole.amplitude_deg, abs=0.05)


def test_a_run_after_a_withheld_loss_is_measured_from_its_own_first_sample():
    """**Only a carried stretch moves the take-off**: v1's centre-horizontal step with 176 to 201
    lost, 54 ms from the last measured sample to the next, longer than `max_gap_s`, so the stretch
    of unknown velocities before the run is withheld whole. Nothing before it is measured: the run
    opens at 204, unflagged, and is measured from its own first sample, 5.082°, batch and online,
    as in version 10; measured from 175, before the loss, it would be the whole step, a size for
    which the record holds no evidence."""
    gaze, at = _ours_on(_TRACES["centre-horizontal"])
    trace = _lost(gaze, *range(176, 202))
    assert at[202] - at[175] > Params().max_gap_s and _carried_at(trace, at) == []

    [run] = detect(trace, at)

    assert (run.start, run.stop, run.flagged) == (204, 213, False)
    assert run.amplitude_deg == _amplitude(trace, 204, 213) == pytest.approx(5.082, abs=1e-3)
    [(_, confirmed, _)] = _confirmations(trace, at)
    assert (confirmed.start, confirmed.flagged) == (204, False)
    assert confirmed.amplitude_deg == _amplitude(trace, 204, confirmed.stop)


def test_a_carried_loss_that_ends_short_of_a_run_s_start_moves_no_take_off():
    """**Only a carried stretch that adjoins the run's start moves its take-off**, not one anywhere
    in the flag's window (review 9 of the saccade rules, its M1, 2026-11-07): v1's centre-horizontal
    step with sample 195 lost. The stretch of unknown velocities it leaves, 193 to 197, is carried,
    and velocity 198 is measured, so the stretch ends a sample short of the run, which opens at 199
    as on the whole trace and is flagged, 197 being in its flag's window `[start - 2, stop)`; but no
    loss hides where the eye took off. So the run is measured from its own first sample, 7.997°,
    batch and online, as wl-preproc measures it at `5772c2e`; a take-off moved by any carried
    stretch in the flag's window would measure it from 192, before the stretch, 7.988°."""
    gaze, at = _ours_on(_TRACES["centre-horizontal"])
    trace = _lost(gaze, 195)
    assert _carried_at(trace, at) == [193, 194, 195, 196, 197]
    assert _amplitude(trace, 192, 213) == pytest.approx(7.988, abs=1e-3)

    [run] = detect(trace, at)

    assert (run.start, run.stop, run.flagged) == (199, 213, True)
    assert run.amplitude_deg == _amplitude(trace, 199, 213) == pytest.approx(7.997, abs=1e-3)
    [(_, confirmed, _)] = _confirmations(trace, at)
    assert (confirmed.start, confirmed.flagged) == (199, True)
    assert confirmed.amplitude_deg == _amplitude(trace, 199, confirmed.stop)


def test_the_detector_that_measures_a_run_from_before_a_loss_at_its_take_off_is_version_11():
    """`VERSION` is bumped whenever a session would detect something else: version 2 reports what
    version 1 never did, version 3 no longer reports a run whose minimum duration only unknown
    velocities met, version 4 detects and sizes in true visual angle (XC-398), version 5 ends a
    run at a lost stretch longer than `max_gap_s`, version 6 makes a gaze sample that is no number
    NaN in every velocity reading it, version 7 takes five of wl-preproc's lost-data rules (R3,
    R11, R16, R18, R19), version 8 ends a run that reaches a short loss on the first measured
    sample after it, flags no run for a withheld loss before it, and takes the thresholds over
    complete windows of known velocities, version 9 judges each stretch of unknown velocities
    whole, withholding one within two samples of a trace's edge, and keeps the thresholds a
    withdrawal would leave at zero, and version 10 carries a stretch only when the samples either
    side of it have known velocities, withholding a loss within four samples of a trace's edge, so
    a run from a trace's start with sample 3 or 4 lost is no longer flagged, and version 11 measures
    a run whose take-off a carried loss hides from the last sample with a known velocity before
    that loss. **Not wl-preproc's fixture set "v2"**, which version 4 is pinned to: that is their
    file's version, and this constant is ours."""
    assert VERSION == 11


# ---------------------------------------------------------------------------
# Contract: wl-preproc's pinned fixtures
# ---------------------------------------------------------------------------
#
# **Vendored and versioned, not imported.** This section used to import wl-preproc's
# live `engbert_kliegl` and `velocity`, which meant the moment wl-preproc moved its
# detector to true visual angle (XC-398) this repository's main would have gone red
# for a change that is theirs to make, and ours to follow in our own commit. So
# wl-preproc publishes fixtures -- inputs and their detector's outputs -- by version,
# and a published version is never edited. Each copy is byte-identical and its SHA-256
# is asserted, so a copy that drifts fails rather than quietly redefining "theirs".
# Nothing here needs wl-preproc importable.
#
# **v2, the true-angle one, is the contract since version 4** (wl-preproc `82380d2`,
# `docs/fixtures/saccade/v2.json`, sent with its merge on 2026-11-06): v1's eight traces
# and its companion's two near-threshold ones, read from those files so the inputs are
# identical, and a 60-sample trace that tells the complete-window scale from v1's.
# **v1 is kept for its median-scale cases alone** (`docs/fixtures/saccade/v1.json`,
# `10ea913`), which v2 does not carry and which do not depend on geometry: its traces
# are per axis, which nothing here detects in any more. **Its thresholds companion
# (`v1-thresholds.json`, `065da53`) is retired** with version 4: it pinned per-axis
# thresholds and runs only, and v2 names its digest among the files it was derived from.

_FIXTURE = Path(__file__).parent / "fixtures" / "wl-preproc" / "saccade-v1.json"
_FIXTURE_SHA256 = "f94ea3a32521e7c5bdfb80040f10fe82303f76550296145b21fbeb94d9667666"
#: The thresholds companion's digest, vendored beside v1 until version 4.
_COMPANION_SHA256 = "f6da9801eb3f196b50ba546710b27816879acc46011ac117ff7ddbdeaad56e8e"

_V1 = json.loads(_FIXTURE.read_bytes())

_V2_FIXTURE = Path(__file__).parent / "fixtures" / "wl-preproc" / "saccade-v2.json"
_V2_SHA256 = "501e630945402b8064ea4a32708b8a20adba6d7ae90a3afd7209d96359c281c4"

_V2 = json.loads(_V2_FIXTURE.read_bytes())
_TRACES = {t["name"]: t for t in _V2["traces"]}
#: The traces whose inputs are v1's, each a single movement or two far from any other: the online
#: detector, its threshold the trial's so far, is held to their runs too. The near-threshold
#: movements and the short trace are the batch form's to hold, on the whole trace's threshold.
_FROM_V1 = [name for name, trace in _TRACES.items() if trace["inputs_from"] == "v1.json"]


def _ours_on(trace):
    """Our detector's input from a fixture trace. Ours takes no mask: a sample the
    tracker did not deliver is `None` in the gaze, which `velocity` and `detect`
    treat as unknown. Their `available` is `None` where a detector may label and the
    mask's name where it may not, so the mapping is exact: masked -> `None`."""
    gaze = [
        None if mask is not None else (float(x), float(y))
        for (x, y), mask in zip(trace["gaze_deg"], trace["available"] or [None] * len(trace["gaze_deg"]))
    ]
    at = [i / _V2["fs_hz"] for i in range(len(gaze))]
    return gaze, at


def _held(got: float, want: float) -> bool:
    """**v2's tolerance**, as its `about` states it: `|got - want| <= 1e-9 + 1e-12 * |want|`, in
    the number's own unit. Under true angle every number but an interval passes through `sin`,
    `cos` and `atan2`, which round differently in the last places across C libraries and forms of
    the direction, and a velocity component near zero is a cancelling difference."""
    return abs(got - want) <= 1e-9 + 1e-12 * abs(want)


def test_the_vendored_fixture_is_the_one_wl_preproc_published():
    assert hashlib.sha256(_FIXTURE.read_bytes()).hexdigest() == _FIXTURE_SHA256
    assert (_V1["version"], _V1["geometry"], _V1["fs_hz"]) == (1, "per-axis", 500.0)
    assert len(_V1["traces"]) == 8 and len(_V1["median_scale"]) == 6


def test_the_vendored_v2_is_the_one_wl_preproc_published():
    """Its digest, as wl-preproc sent it with the merge (2026-11-06), and the two files it was
    derived from, the v1 vendored here and the companion vendored here until version 4."""
    assert hashlib.sha256(_V2_FIXTURE.read_bytes()).hexdigest() == _V2_SHA256
    assert (_V2["version"], _V2["geometry"], _V2["fs_hz"]) == (2, "true-angle", 500.0)
    assert _V2["derived_from"] == {"v1.json": _FIXTURE_SHA256, "v1-thresholds.json": _COMPANION_SHA256}
    assert len(_TRACES) == 11 and len(_FROM_V1) == 8


def test_our_defaults_are_their_defaults():
    assert DEFAULT_LAMBDA == _V2["defaults"]["lambda"]
    assert DEFAULT_MIN_DURATION_SAMPLES == _V2["defaults"]["min_duration_samples"]
    assert Params().lambda_ == _V2["defaults"]["lambda"]
    assert Params().min_duration_samples == _V2["defaults"]["min_duration_samples"]


@pytest.mark.parametrize("case", _V1["median_scale"], ids=lambda c: c["name"])
def test_our_median_scale_is_theirs(case):
    assert median_scale(list(case["values"])) == pytest.approx(case["scale"], abs=1e-12)


@pytest.mark.parametrize("name", list(_TRACES))
def test_our_velocity_is_their_velocity_in_true_angle(name):
    """**In the local frame at each sample** (v2; version 4): the five samples' directions read
    about the centre sample's own, azimuthal-equidistant, then the five-point difference, so off
    centre it is the eye's angular velocity and per axis it was not. Ours derives `fs` from the
    window's own timestamps because the protocol is poll-based; on an evenly sampled trace that
    reduces to their fixed rate.

    Ours is `None` where the five-sample window is not fully present -- the two edge samples at
    each end, and any window touching a masked sample -- where theirs is 0.0 at the edges and,
    beside a mask, a number read across the gaze the mask threw. So: held to v2's tolerance
    wherever ours has an answer, `None` only where it should be, and their edges 0."""
    trace = _TRACES[name]
    gaze, at = _ours_on(trace)
    theirs_v = trace["velocity_deg_s"]
    mine = velocity(gaze, at, Params())
    n = len(gaze)
    assert len(theirs_v) == n
    answered = 0
    for i in range(n):
        window_present = 2 <= i < n - 2 and all(gaze[j] is not None for j in range(i - 2, i + 3))
        assert (mine[i] is not None) == window_present, f"sample {i}"
        if mine[i] is None:
            if i < 2 or i >= n - 2:
                assert theirs_v[i] == [0.0, 0.0], f"edge sample {i}"
            continue
        answered += 1
        assert _held(mine[i][0], theirs_v[i][0]) and _held(mine[i][1], theirs_v[i][1]), \
            (i, mine[i], theirs_v[i])
    assert answered > n // 2


@pytest.mark.parametrize("name", list(_TRACES))
def test_our_thresholds_are_theirs_in_true_angle(name):
    """**Over complete windows only**, on both sides since v2 (its spec §6.1): `thresholds` over
    our velocities, which are `None` wherever a window is incomplete, against their `eta_deg_s`,
    held to v2's tolerance. Per axis theirs took every unmasked sample, zero-filled edges
    included, and ours stood 0.04-2.4% from it; the short trace's two differ from v1's rule by 9%
    and 21%.

    **A masked sample is a lost one to us** (version 8): our input has no mask, a sample the tracker
    did not deliver being `None` (`_ours_on`), and since version 8 the scale also leaves out the
    measured velocities beside a lost sample's unknown ones, as wl-preproc's scale leaves them out
    beside a sample with no position
    (`test_the_scale_leaves_out_the_measured_velocities_beside_a_loss`). v2 masks a sample in place
    and keeps those, so on its two masked traces the two scales are over different velocities, and
    ours stand up to 1% and 6% from v2's: there ours is held to v2's tolerance against the same
    arithmetic over their published velocities at the ones ours takes, which are v2's less the two
    either side of each masked stretch's unknown ones."""
    trace = _TRACES[name]
    gaze, at = _ours_on(trace)
    velocities = velocity(gaze, at, Params())
    mine = thresholds(velocities, Params())
    eta = trace["eta_deg_s"]
    masked = [k for k, label in enumerate(trace["available"] or []) if label is not None]
    if masked:
        theirs_v = trace["velocity_deg_s"]
        taken = _complete(velocities)
        available = trace["available"]
        whole = [k for k in range(HALF_WINDOW, len(gaze) - HALF_WINDOW)
                 if all(available[j] is None for j in range(k - HALF_WINDOW, k + HALF_WINDOW + 1))]
        firsts = [k for k in masked if k - 1 not in masked]
        lasts = [k for k in masked if k + 1 not in masked]
        beside = {k for a, b in zip(firsts, lasts) for k in (a - 4, a - 3, b + 3, b + 4)}
        assert set(taken) <= set(whole) and set(whole) - set(taken) == beside
        eta = [DEFAULT_LAMBDA * median_scale([theirs_v[k][axis] for k in taken]) for axis in (0, 1)]

    assert _held(mine[0], eta[0]) and _held(mine[1], eta[1]), (mine, eta)


@pytest.mark.parametrize("name", list(_TRACES))
def test_our_detector_finds_the_intervals_theirs_finds_in_true_angle(name):
    """The claim S5 §5 rests on, exactly: intervals are held exactly in v2. The blink trace is run
    with its masked samples as `None` gaze (see `_ours_on`); the detector must still find both
    saccades on either side of the blink and none inside it. The near-threshold traces' runs are
    the ones lambda +/-5% or the ellipse's limit at 1.1 moves, and not every movement in them is
    detected; the short trace has none."""
    trace = _TRACES[name]
    gaze, at = _ours_on(trace)

    assert [(s.start, s.stop) for s in detect(gaze, at)] \
        == [(r["start"], r["stop"]) for r in trace["runs"]]


@pytest.mark.parametrize("name", [n for n in _TRACES if _TRACES[n]["runs"]])
def test_our_size_is_theirs_in_true_angle(name):
    """**Size is the true angle between the run's first and last samples' directions** (v2),
    `geometry.separation_deg`, held to v2's tolerance: 2° up from (20°, 0°) is 1.86° here, where
    per axis it was the 2° step's `hypot`."""
    trace = _TRACES[name]
    gaze, at = _ours_on(trace)
    found = detect(gaze, at)

    assert len(found) == len(trace["runs"])
    for saccade, run in zip(found, trace["runs"]):
        assert _held(saccade.amplitude_deg, run["amplitude_deg"]), (saccade, run)


@pytest.mark.parametrize("name", [n for n in _TRACES if _TRACES[n]["runs"]])
def test_our_size_splits_their_runs_at_their_microsaccade_cut(name):
    """**The 1° microsaccade cut, read in true angle.** Labelling is offline analysis, which ours
    does not do -- no task guard needs it, and `Saccade` has no label -- but the cut reads the
    size, so ours must put each of their runs on the side of `microsaccade_max_deg` their label
    does, at or above it a saccade. 1.12° up from (30°, 0°) is 0.98° of true angle, a
    microsaccade, which per axis read 1.12°, a saccade."""
    trace = _TRACES[name]
    gaze, at = _ours_on(trace)
    cut = _V2["defaults"]["microsaccade_max_deg"]

    assert ["saccade" if s.amplitude_deg >= cut else "microsaccade" for s in detect(gaze, at)] \
        == [r["label"] for r in trace["runs"]]


@pytest.mark.parametrize("name", _FROM_V1)
def test_online_each_of_their_runs_is_confirmed_on_its_sixth_velocity_and_nothing_else(name):
    """**What version 2 leaves alone, sample for sample.** On each trace of v1's inputs, nothing
    missing near a run, the online detector reports exactly their runs, each at their start,
    unflagged, on the sample that completes its sixth velocity, `start + min_duration_samples +
    HALF_WINDOW - 1`, as version 1 did: confirming a run once it is long enough rather than
    exactly so moves nothing where no velocity in it is unknown. In true angle since version 4."""
    gaze, at = _ours_on(_TRACES[name])
    runs = _TRACES[name]["runs"]

    assert [(k, s.start, s.stop, s.flagged) for k, s, _ in _confirmations(gaze, at)] == [
        (r["start"] + DEFAULT_MIN_DURATION_SAMPLES + HALF_WINDOW - 1, r["start"],
         r["start"] + DEFAULT_MIN_DURATION_SAMPLES, False) for r in runs]


_LOST_IN_A_RUN = [(name, index, into) for name in _FROM_V1
                  for index in range(len(_TRACES[name]["runs"])) for into in range(3, 8)]


@pytest.mark.parametrize("name,index,into", _LOST_IN_A_RUN,
                         ids=[f"{n}-run{i}-lost+{k}" for n, i, k in _LOST_IN_A_RUN])
def test_online_a_run_that_lost_a_sample_near_its_start_is_found_where_theirs_is_marked(
        name, index, into):
    """**Live and offline agree** (the PI, 2026-10-30 and 2026-11-04). Their run, on the trace the
    eye PC recorded, against ours on the same trace with one sample the rig's stream lost, 3 to 7
    samples into the run: each hides the velocity a whole trace confirms it on, and version 1
    reported nothing there. Every one of their runs that keeps six measured velocities with the
    sample lost is found at their start, the one that lost a sample flagged and the rest not, and
    the batch form finds the same. **One that keeps fewer is found by neither** (version 3,
    "Require measured samples"): the off-centre traces' runs, 10 velocities, and the
    microsaccade's, 9, keep five or four, the lost sample leaving five unknown inside them, where
    version 2 found each, flagged.

    The offline side is their run on the whole trace because the eye PC's file keeps the frame the
    rig's stream lost (S5 §3, the XC-288 spec §3.3). A frame missing from that file too is masked
    there with its neighbours, and their detector ends a run at a masked sample where ours carries
    it across: with their default validity mask, `_TWELVE`'s saccade with a sample lost 3 to 12
    into its run is not found offline at all (measured 2026-10-30). Their rule against ours, older
    than this change."""
    trace = _TRACES[name]
    gaze, at = _ours_on(trace)
    runs = trace["runs"]
    lost = _lost(gaze, runs[index]["start"] + into)
    velocities = velocity(lost, at, Params())
    kept = [i for i, r in enumerate(runs) if i != index or sum(
        v is not None for v in velocities[r["start"]:r["stop"]]) >= DEFAULT_MIN_DURATION_SAMPLES]

    found = _confirmations(lost, at)

    assert [s.start for _, s, _ in found] == [runs[i]["start"] for i in kept] \
        == [s.start for s in detect(lost, at)]
    assert [s.flagged for _, s, _ in found] == [i == index for i in kept]


def test_in_flight_tracks_the_open_run_not_the_confirmation():
    """`gaze.Tracked` uses this to decide when the eye has landed, so it has to mean
    'a supra-threshold run is open', not 'a saccade was recently confirmed'. A
    saccade is confirmed part-way through its own flight, and asking the wrong
    question would let `SaccadeTo` report a landing while the eye was still moving."""
    gaze, at = _trace([(200, 20, 9.0, 0.0)], n=500)
    detector = Detector()

    during, after = [], []
    for i, (t, g) in enumerate(zip(at, gaze)):
        detector.accept(t, g)
        if 210 <= i <= 218:
            during.append(detector.in_flight)
        if 260 <= i <= 280:
            after.append(detector.in_flight)

    assert any(during), "in_flight must be true while the eye is moving"
    assert not any(after), "in_flight must be false once the eye has landed"


def test_in_flight_is_false_on_a_still_eye():
    gaze, at = _trace([], n=400)
    detector = Detector()
    for t, g in zip(at, gaze):
        detector.accept(t, g)
    assert not detector.in_flight


# ---------------------------------------------------------------------------
# In a trial: a guard waiting for a saccade takes one that lost a sample
# ---------------------------------------------------------------------------
#
# Through the trial loop, a replayed tracker, the map and `gaze.Tracked`, which feeds the detector
# one sample a frame. **The tracker's staleness ceiling is half a frame here**, so a datagram that
# never arrived is a frame with no gaze, which the detector is given as a lost sample; under the
# default 50 ms ceiling the tracker keeps the last sample over one lost datagram, and the detector
# is given that sample again instead. One frame without gaze is inside the trial's 50 ms
# tracker-loss grace, which only freezes the frame.

_FRAME = 0.002

#: An eye whose map is the identity: P1 - P4 is the gaze in degrees, so a payload states where the
#: animal looks.
_IDENTITY = EyeMap(model=Model.AFFINE, x=(0.0, 1.0, 0.0), y=(0.0, 0.0, 1.0), conditioning=1.0,
                   rms_residual_deg=0.0, n_points=3)

_RESPOND = Trial(
    start="respond",
    windows=[Window("target", at=(8.0, 0.0), radius=2.0, on=REMEMBERED),
             Window("other", at=(-8.0, 0.0), radius=2.0, on=REMEMBERED)],
    states=[State("respond", go=[On(SaccadeTo("target"), Outcome.CORRECT),
                                 On(SaccadeTo("other"), Outcome.WRONG_TARGET),
                                 On(After(1.0), Outcome.NO_RESPONSE)])],
)


#: Where P4 sits in a payload, on each axis. Not the origin: OpenIris's lost image is at exactly 0
#: (`eye.parse`).
_P4_AT = 64.0


def _datagram(x: float, y: float, frame: int) -> str:
    """What OpenIrisDPI sends for both eyes looking at `(x, y)` under `_IDENTITY`."""
    eye = {"FrameNumber": frame,
           "Pupil": {"Center": {"X": x, "Y": y}, "Size": {"Width": 30.0, "Height": 28.0}},
           "CRs": [{"X": _P4_AT + x, "Y": _P4_AT + y}, {"X": 0.0, "Y": 0.0}, {"X": 0.0, "Y": 0.0},
                   {"X": _P4_AT, "Y": _P4_AT}]}
    return json.dumps({"Left": eye, "Right": eye})


def _responded(to_x: float, lose=()):
    """`_RESPOND` through the loop, the eye fixating the origin for 200 frames and then making
    `_TWELVE`'s saccade to `(to_x, 0)`, each sample in `lose` a datagram that never arrived: the
    result, and every saccade the detector confirmed."""
    result, confirmed, _ = _responded_with(to_x, {k: "" for k in lose})
    return result, confirmed


def _responded_with(to_x: float, sent: dict):
    """`_responded`, each datagram `k` in `sent` replaced by `sent[k]`: the result, every saccade
    the detector confirmed, and the tracker, which counts what it received and dropped."""
    gaze, _ = _trace([(200, 12, to_x, 0.0)], n=800)
    payloads = [(0.0, sent[k] if k in sent else _datagram(x, y, k)) for k, (x, y) in enumerate(gaze)]
    detector, confirmed = Detector(), []
    accept = detector.accept

    def keeping(at, gaze_deg):
        saccade = accept(at, gaze_deg)
        if saccade is not None:
            confirmed.append(saccade)
        return saccade

    detector.accept = keeping
    tracker = Tracker(staleness=_FRAME / 2)
    world = Tracked(tracker, Mapping(version=1, targets=(), left=_IDENTITY, right=_IDENTITY),
                    _RESPOND, _FRAME, {}, source=Replay(payloads=payloads), detector=detector)
    return run_trial(_RESPOND, world, _FRAME, values={}, effects=Recorded()), confirmed, tracker


def _left_eye_at(x: float, y: float, frame: int, p1_x: float) -> str:
    """`_datagram`, the left eye's first Purkinje image read at `p1_x` across: what the tracker
    would send with one eye's position no number, as `json.dumps` writes a float that is none,
    a bare `Infinity`, `-Infinity` or `NaN`, which Python's `json.loads` accepts."""
    datagram = json.loads(_datagram(x, y, frame))
    datagram["Left"]["CRs"][0]["X"] = p1_x
    return json.dumps(datagram)


@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan],
                         ids=["Infinity", "-Infinity", "NaN"])
def test_a_datagram_whose_gaze_is_no_finite_number_is_a_lost_sample(value):
    """**A gaze value that is not finite is a lost sample** (the controller's ruling of 2026-11-06,
    on the definitions the PI agreed that day in wl-preproc's session: "Lost: no measurement, or
    none to trust ... a value that is not a number"). The left eye's first Purkinje image reads
    `value` in the datagram five samples into `_TWELVE`'s saccade to the target: the trial runs on,
    the detector is given no position that frame though the right eye is kept (2026-12-12), and the
    trial ends, and its saccade is confirmed and flagged, exactly as with that datagram missing. Until then `Infinity` raised in the true-angle
    arithmetic mid-session, and `NaN` was taken as a sample."""
    _, kept = _responded(8.0)
    bad = kept[0].start + 5
    gaze, _ = _trace([(200, 12, 8.0, 0.0)], n=800)
    missing, missed, lost = _responded_with(8.0, {bad: ""})
    assert missing.outcome is Outcome.CORRECT and lost.dropped == 1

    result, confirmed, tracker = _responded_with(
        8.0, {bad: _left_eye_at(gaze[bad][0], gaze[bad][1], bad, value)})

    assert (result.outcome, result.frames) == (missing.outcome, missing.frames)
    assert [(s.start, s.stop, s.flagged) for s in confirmed] \
        == [(s.start, s.stop, s.flagged) for s in missed]
    assert (tracker.received, tracker.dropped) == (lost.received + 1, 0), "the right eye was read"


@pytest.mark.parametrize("to_x,outcome", [(8.0, Outcome.CORRECT), (-8.0, Outcome.WRONG_TARGET)],
                         ids=["to the target", "to the other window"])
def test_a_trial_waiting_for_a_saccade_takes_one_that_lost_a_sample_near_its_start(to_x, outcome):
    """The PI, 2026-10-30: "It counts for a task's saccade guard like any saccade." A saccade whose
    fifth sample never arrived ended its trial `NO_RESPONSE` under version 1, the detector never
    reporting it; now the trial ends as the whole saccade ends it, by where it landed, and the
    saccade the guard took is the one the detector confirmed, flagged. The trial record holds no
    saccade yet (build T, XC-400), so that flag is the mark it carries."""
    whole, kept = _responded(to_x)
    assert whole.outcome is outcome and [s.flagged for s in kept] == [False]

    result, confirmed = _responded(to_x, lose={kept[0].start + 5})

    assert result.outcome is outcome
    assert [(s.start, s.flagged) for s in confirmed] == [(kept[0].start, True)]


#: **A map ten times `_IDENTITY`'s scale, each eye `offset` degrees across**: a reading of 1e308
#: is a finite gaze signal that this map takes past a float's range.
def _tenfold(offset: float = 0.0) -> EyeMap:
    return EyeMap(model=Model.AFFINE, x=(offset, 10.0, 0.0), y=(0.0, 0.0, 10.0), conditioning=1.0,
                  rms_residual_deg=0.0, n_points=3)


def _scored(trial: Trial, sent: dict, left: EyeMap, right: EyeMap, gaze=None):
    """`trial` through the loop, fixation (`_fixating`) as datagrams through `left` and `right`,
    each datagram `k` in `sent` replaced by `sent[k]`, the tracker's staleness half a frame: the
    result and the tracker."""
    gaze = gaze or _fixating()[0]
    payloads = [(0.0, sent[k] if k in sent else _datagram(x / 10, y / 10, k))
                for k, (x, y) in enumerate(gaze)]
    tracker = Tracker(staleness=_FRAME / 2)
    world = Tracked(tracker, Mapping(version=1, targets=(), left=left, right=right), trial, _FRAME,
                    {}, source=Replay(payloads=payloads))
    return run_trial(trial, world, _FRAME, values={}, effects=Recorded()), tracker


def _overflowing(k: int) -> str:
    """Datagram `k` with the left eye's first Purkinje image at 1e308 across: a finite gaze signal that `_tenfold`'s map takes past a float's range."""
    datagram = json.loads(_datagram(0.0, 0.0, k))
    datagram["Left"]["CRs"][0]["X"] = 1e308
    return json.dumps(datagram)


#: **A fixation trial**: gaze held 0.6 s in a 2° window is correct, and leaving it a break.
_FIXATE = Trial(start="fix", windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on=REMEMBERED)],
                states=[State("fix", go=[On(Exited("fix"), Outcome.FIXATION_BREAK),
                                         On(Hold("fix", 0.6), Outcome.CORRECT)])])


def test_a_reading_the_map_takes_past_a_float_s_range_is_a_lost_sample_in_a_hold():
    """**An unusable reading behaves exactly as a lost sample** (the controller's ruling of
    2026-11-06, on the review's I3): a datagram the left eye's map takes past a float's range, in
    the middle of a 0.6 s hold, is judged where it enters the gaze world, before the tracker
    accepts it, and that eye lost, so a window on both eyes sees no new sample, as through a missing
    datagram: the hold completes as it does with that datagram missing. Until then that eye alone
    had no position for the frame while the signal said "ok", gaze left the window, and the trial
    was a `FIXATION_BREAK` at frame 151."""
    missing, lost = _scored(_FIXATE, {150: ""}, _tenfold(), _tenfold())
    assert missing.outcome is Outcome.CORRECT

    result, tracker = _scored(_FIXATE, {150: _overflowing(150)}, _tenfold(), _tenfold())

    assert (result.outcome, result.frames) == (missing.outcome, missing.frames)
    assert (tracker.received, tracker.dropped) == (lost.received + 1, 0), "the right eye was read"


def test_two_readings_past_a_float_s_range_make_no_saccade_on_a_catch_trial():
    """**Nor a saccade** (the review's I3 (b)): the eyes' maps 1° apart, and two consecutive
    datagrams the left eye's map takes past a float's range on a catch trial. The detector's mean
    had stepped to the right eye alone and back, six velocities past the threshold, an unflagged
    saccade (298, 304), and the trial ended `EARLY_RESPONSE` at frame 306. Lost samples now, held
    through: a correct reject, as with those datagrams missing."""
    sent = {150: _overflowing(150), 151: _overflowing(151)}
    missing, _ = _scored(_CATCH, {150: "", 151: ""}, _tenfold(), _tenfold(1.0))
    assert missing.outcome is Outcome.CORRECT_REJECT

    result, _ = _scored(_CATCH, sent, _tenfold(), _tenfold(1.0))

    assert (result.outcome, result.frames) == (missing.outcome, missing.frames)


def test_two_eyes_at_a_float_s_largest_average_without_raising():
    """**The two eyes' mean cannot overflow** (the review's I2): each eye a finite 1e308°, under
    `_IDENTITY`, whose sum is past a float's range, so `(a + b) / 2` was an infinity that raised in
    a window's angle mid-trial. Taken as `a * 0.5 + b * 0.5`, bit for bit `(a + b) / 2` wherever
    that is finite, it is the 1e308 both eyes read: a reading of numbers, far outside the window,
    so the hold breaks there, and nothing raises."""
    datagram = json.loads(_datagram(0.0, 0.0, 150))
    for eye in ("Left", "Right"):
        datagram[eye]["CRs"][0]["X"] = 1e308

    payloads = [(0.0, json.dumps(datagram) if k == 150 else _datagram(x, y, k))
                for k, (x, y) in enumerate(_fixating()[0])]
    world = Tracked(Tracker(staleness=_FRAME / 2),
                    Mapping(version=1, targets=(), left=_IDENTITY, right=_IDENTITY), _FIXATE,
                    _FRAME, {}, source=Replay(payloads=payloads))
    result = run_trial(_FIXATE, world, _FRAME, values={}, effects=Recorded())

    assert (result.outcome, result.frames) == (Outcome.FIXATION_BREAK, 151)
    world.tracker.accept(parse(json.dumps(datagram), at=world.when(result.frames + 1)))
    assert world.gaze_cyclopean(result.frames + 1) == (1e308, 0.0)


#: **A catch trial**: any saccade in its second is an early response, and none a correct reject.
_CATCH = Trial(start="hold", windows=[], states=[
    State("hold", go=[On(SaccadeOnset(), Outcome.EARLY_RESPONSE),
                      On(After(1.0), Outcome.CORRECT_REJECT)]),
])


@pytest.mark.parametrize("lose", [(), (302,)], ids=["whole", "sample 302 lost"])
def test_a_catch_trial_is_not_ended_early_by_a_lost_sample_beside_a_noise_velocity(lose):
    """**The review's probe 10, through the trial loop**: the eye never makes a saccade --
    fixation noise and a 0.12° step at sample 300 -- and datagram 302 never arrives. Version 2
    counted the unknown velocities the lost sample left, so the catch trial ended `EARLY_RESPONSE`
    at frame 308 though no saccade was made; version 3 counts only measured ones (the PI,
    2026-11-04), and it is a correct reject, as it is whole."""
    gaze, _ = _fixating()
    payloads = [(0.0, "" if k in lose else _datagram(x, y, k))
                for k, (x, y) in enumerate(_stepped(gaze))]
    world = Tracked(Tracker(staleness=_FRAME / 2),
                    Mapping(version=1, targets=(), left=_IDENTITY, right=_IDENTITY), _CATCH,
                    _FRAME, {}, source=Replay(payloads=payloads))

    result = run_trial(_CATCH, world, _FRAME, values={}, effects=Recorded())

    assert (result.outcome, result.frames) == (Outcome.CORRECT_REJECT, 500)


# ---------------------------------------------------------------------------
# One position from one eye or both (the eye-calibration block's design, section 6)
# ---------------------------------------------------------------------------

#: The two eyes' maps 0.8° apart about where the animal looks.
_EYES_APART = Mapping(version=1, targets=(), left=_IDENTITY, right=_IDENTITY,
                      offsets=((0.4, 0.0), (-0.4, 0.0)))


def _with_eyes_lost(gaze, lost) -> Replay:
    """`gaze` as datagrams, `lost(k)` naming the eyes whose P4 is lost in datagram `k`."""
    payloads = []
    for k, (x, y) in enumerate(gaze):
        datagram = json.loads(_datagram(x, y, k))
        for eye in lost(k):
            datagram[eye]["CRs"][3] = {"X": 0.0, "Y": 0.0}
        payloads.append((0.0, json.dumps(datagram)))
    return Replay(payloads=payloads)


@pytest.mark.parametrize("gone", ["Left", "Right"])
def test_losing_an_eye_is_no_saccade_and_no_window_crossing(gone):
    """A still eye, its two maps 0.8° apart, one of them lost and seen by turns of 0.1 s for 10 s
    at 240 Hz: no saccade is confirmed, gaze is in a 0.5° window about the mean, and in one of
    0.3°, on every frame, and the position is the mean itself. An eye taken alone as it reads would
    stand 0.4° off it."""
    frame_period = 1 / 240
    gaze, _ = _fixating(n=2400)
    trial = Trial(start="s", windows=[Window("w", at=(0.0, 0.0), radius=0.5, on=REMEMBERED),
                                      Window("near", at=(0.0, 0.0), radius=0.3, on=REMEMBERED)],
                  states=[State("s", go=[On(After(20.0), Outcome.NO_RESPONSE)])])
    eyes = Eyes(EyeRule(), frame_period)
    detector = Detector()
    world = Tracked(Tracker(), _EYES_APART, trial, frame_period, {}, detector=detector, eyes=eyes,
                    source=_with_eyes_lost(gaze, lambda k: [gone] if k // 24 % 2 else []))
    confirmed = []
    for frame in range(1, 2401):
        world.display({}, frame)
        if detector.onset is not None:
            confirmed.append(detector.onset)
        assert world.in_window("w", frame) and world.in_window("near", frame), frame
        assert world.gaze_cyclopean(frame) == pytest.approx(gaze[frame - 1], abs=1e-9)
        assert world.signal(frame) == "ok"
    assert confirmed == [] and detector.ready
    assert len(eyes.changes()) == 100, "a loss and a return each 0.2 s, but for the last return"


@pytest.mark.parametrize("lost_at", [180, 206, 230], ids=["before", "in flight", "after landing"])
@pytest.mark.parametrize("gone", ["Left", "Right"])
def test_a_saccade_is_scored_the_same_with_an_eye_lost_around_it(gone, lost_at):
    """An eye lost for good just before the saccade to the target, in its flight, or once it has
    landed: the trial ends as it does with both, on the same frame, by the same saccade."""
    gaze, _ = _trace([(200, 12, 8.0, 0.0)], n=800)

    def played(lost):
        detector, confirmed = Detector(), []
        accept = detector.accept

        def keeping(at, gaze_deg):
            saccade = accept(at, gaze_deg)
            if saccade is not None:
                confirmed.append((saccade.start, saccade.stop, saccade.flagged))
            return saccade

        detector.accept = keeping
        world = Tracked(Tracker(), _EYES_APART, _RESPOND, _FRAME, {}, detector=detector,
                        source=_with_eyes_lost(gaze, lost), eyes=Eyes(EyeRule(), _FRAME))
        result = run_trial(_RESPOND, world, _FRAME, values={}, effects=Recorded())
        return result.outcome, result.frames, confirmed

    whole = played(lambda k: [])
    assert whole[0] is Outcome.CORRECT and len(whole[2]) == 1

    assert played(lambda k: [gone] if k >= lost_at else []) == whole
