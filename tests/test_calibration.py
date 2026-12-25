"""Gaze calibration: our procedure, and our agreement with wl-preproc's model.

Split deliberately. The first half tests what is ours -- which targets to present,
what to refuse and why. The second half is a contract: `basis_row`, `conditioning`,
the model names, the thresholds and the file are all *theirs*, reimplemented here so
a task PC need not import a pipeline that pulls DataJoint behind it, and these tests
are the only thing standing between that reimplementation and a silent drift.
"""

from __future__ import annotations

import math
import os
import random

import pytest

from _rig import DIRECT, RIG
from wl_xcon import calibration as cal
from wl_xcon.calibration import (
    DIRECT_REGION_DEG,
    MIN_CONDITIONING,
    RAW_DEFINITION,
    REACH,
    EyeMap,
    Fixation,
    GazeCalibration,
    Model,
    _yaml_float,
    basis_row,
    conditioning,
    constellation,
    fit_eye,
    n_terms,
    region,
)
from wl_xcon.geometry import Geometry, separation_deg
from wl_xcon.simeye import Optics

GEOMETRY = Geometry.stereoscope(
    panel_width_cm=58.997, panel_height_cm=33.293, screen_distance_cm=50.0, half_ipd_cm=1.6
)

#: A forward map the second-order basis can represent exactly, so a fit against it
#: should recover the coefficients rather than approximate them. Deliberately not
#: the simulator's optics: this tests the solver, not the physics.
_TRUE_X = (0.5, 2.0, 0.1, 0.02, -0.01, 0.005)
_TRUE_Y = (-0.25, 0.05, 1.8, -0.005, 0.03, 0.01)


def _fixations(targets, x=_TRUE_X, y=_TRUE_Y):
    """Fixations whose degrees are an exact second-order function of the raw."""
    out = []
    for t in targets:
        row = basis_row(t[0], t[1], Model.SECOND_ORDER)
        dx = sum(c * r for c, r in zip(x, row))
        dy = sum(c * r for c, r in zip(y, row))
        out.append(Fixation(raw=t, target=(dx, dy)))
    return tuple(out)


# ---------------------------------------------------------------------------
# The basis and the metric, against values written down independently
# ---------------------------------------------------------------------------
#
# These two do not compute their expectations with the code under test, and do not
# need the sibling checkout. That matters: the contract tests below are the stronger
# check, but they skip on a machine without `wl-preproc`, and a fit test that builds
# its own input with `basis_row` would agree with a mutated `basis_row` perfectly.


def test_basis_row_is_the_column_order_written_down():
    """Literal, hand-computed, and in the order coefficients are written to the
    file. Their reader does no re-ordering, so a permuted basis produces
    coefficients that are individually right and collectively wrong."""
    assert basis_row(2.0, 3.0, Model.SECOND_ORDER) == (1.0, 2.0, 3.0, 4.0, 9.0, 6.0)
    assert basis_row(2.0, 3.0, Model.AFFINE) == (1.0, 2.0, 3.0)
    assert basis_row(-1.5, 4.0, Model.SECOND_ORDER) == (1.0, -1.5, 4.0, 2.25, 16.0, -6.0)


def test_conditioning_reproduces_their_published_table_value():
    """`wl-preproc` published measured scores for real constellations: a 3x3 grid
    scores 0.2277 on the quadratic basis and 1.0000 on the affine one. Reproducing
    those exactly is what says our reimplementation is theirs, independently of
    whether their source is importable on this machine."""
    grid = tuple((float(x), float(y)) for x in (-1, 0, 1) for y in (-1, 0, 1))
    assert conditioning(grid, Model.SECOND_ORDER) == pytest.approx(0.2277, abs=5e-5)
    assert conditioning(grid, Model.AFFINE) == pytest.approx(1.0000, abs=5e-5)


def test_conditioning_is_invariant_to_where_the_origin_sits_and_to_scale():
    """Both properties are load-bearing on their side and easy to lose in a
    reimplementation. Without centring, `t²` approximates `c² + 2ct` far from the
    origin and an ordinary grid reads as degenerate for no reason but screen
    position; without column normalisation the raw columns run 1, ~100, ~10,000 and
    units dominate the measure entirely."""
    grid = tuple((float(x), float(y)) for x in (-1, 0, 1) for y in (-1, 0, 1))
    moved = tuple((7.0 * x + 40.0, 3.0 * y - 12.0) for x, y in grid)
    assert conditioning(moved, Model.SECOND_ORDER) == pytest.approx(
        conditioning(grid, Model.SECOND_ORDER), abs=1e-12
    )


# ---------------------------------------------------------------------------
# The constellation
# ---------------------------------------------------------------------------


def test_the_block_presents_thirteen_targets():
    assert len(constellation(GEOMETRY)) == 13


def test_the_grid_is_scaled_per_axis_because_the_field_is_not_square():
    """Each eye sees half the panel's width and its full height, so the viewport is
    taller than it is wide. A constellation square in degrees would waste the
    vertical extent, and asserting it here is what stops someone 'simplifying' the
    two scale factors into one."""
    targets = constellation(GEOMETRY)
    widest = max(abs(x) for x, _ in targets)
    tallest = max(abs(y) for _, y in targets)
    assert tallest > widest
    assert GEOMETRY.half_field_v_deg > GEOMETRY.half_field_h_deg


def test_every_target_is_inside_the_field_both_eyes_see():
    for x, y in constellation(GEOMETRY):
        assert GEOMETRY.can_show(x, y), f"({x:.2f}, {y:.2f}) is off the panel"


def test_the_constellation_conditions_the_second_order_basis():
    """The whole point of a grid over a ring. If this drops below the threshold the
    calibration block cannot reach second-order and every session falls to affine."""
    score = conditioning(constellation(GEOMETRY), Model.SECOND_ORDER)
    assert score >= MIN_CONDITIONING[Model.SECOND_ORDER]


def test_a_ring_cannot_carry_a_second_order_map():
    """Points on a circle satisfy dx²+dy²=r², so the constant and both square
    columns collapse. Eight points -- more than the six the model needs -- and the
    constellation still constrains it not at all."""
    ring = tuple(
        (10.0 * math.cos(a), 10.0 * math.sin(a))
        for a in [i * math.pi / 4 for i in range(8)]
    )
    assert conditioning(ring, Model.SECOND_ORDER) == pytest.approx(0.0, abs=1e-9)
    assert conditioning(ring, Model.AFFINE) > MIN_CONDITIONING[Model.AFFINE]


# ---------------------------------------------------------------------------
# The constellation per setup (direct-view spec §6)
# ---------------------------------------------------------------------------


#: The rig's stereoscope at `E` = 1.6 cm, stopped by its ±12° mask.
MASKED = RIG.stereoscope(half_ipd_cm=1.6)


def test_each_setup_places_its_constellation_over_its_own_region():
    """±15° × ±15° in direct view, where the stimuli go, and the mask's ±12° in the
    stereoscope -- never direct view's whole field, which would put targets far
    beyond both the stimuli and P4's reach. The bare optics keep their own field."""
    assert DIRECT_REGION_DEG == 15.0
    assert region(DIRECT) == (15.0, 15.0)
    assert region(MASKED) == (12.0, 12.0)
    assert region(GEOMETRY) == (GEOMETRY.half_field_h_deg, GEOMETRY.half_field_v_deg)


def test_each_setup_gets_the_reach_its_record_chose():
    """85% in direct view and 100% in the stereoscope, each a close call its 2026-09-28
    record says so about. The outer targets sit at reach × margin × region."""
    assert REACH == {"direct": 0.85, "stereoscope": 1.0}

    direct, masked = constellation(DIRECT), constellation(MASKED)

    assert max(abs(x) for x, _ in direct) == pytest.approx(0.85 * 0.85 * 15.0)
    assert max(abs(y) for _, y in direct) == pytest.approx(0.85 * 0.85 * 15.0)
    assert max(abs(x) for x, _ in masked) == pytest.approx(0.85 * 12.0)
    assert max(abs(y) for _, y in masked) == pytest.approx(0.85 * 12.0)


def test_a_reach_given_still_overrides_the_setups():
    widest = max(abs(x) for x, _ in constellation(MASKED, reach=0.5))
    assert widest == pytest.approx(0.5 * 0.85 * 12.0)


def test_every_target_of_both_setups_can_be_shown():
    for geometry in (DIRECT, MASKED):
        for x, y in constellation(geometry):
            assert geometry.can_show(x, y), f"({x:.2f}, {y:.2f}) in {geometry.view}"


def test_direct_view_has_nineteen_dots_and_the_stereoscope_thirteen():
    """The thirteen stay, and come first; direct view adds six inside the 10° where the fourth
    Purkinje image is probably seen (the PI, 2026-12-12)."""
    direct, masked = constellation(DIRECT), constellation(MASKED)

    assert len(direct) == len(set(direct)) == 19
    assert direct[13:] == cal.DIRECT_EXTRA == (
        (7.0, 0.0), (-7.0, 0.0), (0.0, 7.0), (0.0, -7.0), (2.71, 2.71), (-2.71, -2.71))
    assert direct[:13] == constellation(DIRECT, reach=REACH["direct"])
    assert sum(separation_deg(0.0, 0.0, *dot) > 10.0 for dot in direct) == 8
    assert conditioning(direct, Model.SECOND_ORDER) == pytest.approx(0.3351, abs=1e-4)
    assert len(masked) == len(set(masked)) == 13
    assert masked == constellation(MASKED, reach=REACH["stereoscope"])


def test_both_setups_carry_the_second_order_map_and_survive_losing_four():
    """Scaling moves where the targets are, never whether they constrain the model:
    each setup's constellation conditions the quadratic basis, and so do its first nine."""
    for geometry in (DIRECT, MASKED):
        targets = constellation(geometry)
        assert conditioning(targets, Model.SECOND_ORDER) >= MIN_CONDITIONING[Model.SECOND_ORDER]
        assert conditioning(targets[:9], Model.SECOND_ORDER) >= MIN_CONDITIONING[
            Model.SECOND_ORDER
        ]


def test_the_constellation_survives_losing_four_targets():
    """Nine points fitting six parameters has three to spare; thirteen has seven.
    This is the entire reason the intermediates exist, so it is asserted rather
    than left to the measurement document."""
    targets = constellation(GEOMETRY)
    # Drop the four intermediates -- the worst realistic loss, since they are
    # presented last and an animal that quits, quits at the end.
    kept = targets[:9]
    assert len(kept) >= n_terms(Model.SECOND_ORDER)
    assert conditioning(kept, Model.SECOND_ORDER) >= MIN_CONDITIONING[Model.SECOND_ORDER]


# ---------------------------------------------------------------------------
# Fitting, and refusing
# ---------------------------------------------------------------------------


def test_a_clean_fit_recovers_the_coefficients():
    fixations = _fixations(constellation(GEOMETRY))
    eye, findings = fit_eye(fixations)
    assert eye is not None
    assert eye.model is Model.SECOND_ORDER
    assert [f.code for f in findings] == []
    assert eye.x == pytest.approx(_TRUE_X, abs=1e-9)
    assert eye.y == pytest.approx(_TRUE_Y, abs=1e-9)
    assert eye.rms_residual_deg == pytest.approx(0.0, abs=1e-9)
    assert eye.n_points == 13


def test_a_ring_forecloses_second_order_without_failing_outright():
    """The precise damage a ring does, and the reason it is dangerous rather than
    merely broken. Eight points on a circle condition the affine basis at 0.93 --
    perfectly usable -- while conditioning the quadratic at zero. So the fit does not
    fail; it silently drops a rung, which is why the fallback is reported."""
    ring = tuple(
        (10.0 * math.cos(a), 10.0 * math.sin(a))
        for a in [i * math.pi / 4 for i in range(8)]
    )
    eye, findings = fit_eye(_fixations(ring))
    assert eye is not None
    assert eye.model is Model.AFFINE
    assert [f.code for f in findings] == ["affine-fallback"]
    assert not findings[0].blocking


def test_a_constellation_that_carries_nothing_is_a_named_finding():
    """Collinear targets constrain neither basis. numpy's lstsq would return a
    minimum-norm solution for the rank-deficient design without complaining -- a map
    that looks like a map and maps nothing -- so the refusal has to come before the
    solve, and has to be named."""
    collinear = tuple((float(x), 2.0 * x) for x in range(-4, 4))
    eye, findings = fit_eye(_fixations(collinear))
    assert eye is None
    assert [f.code for f in findings] == ["degenerate-constellation"]
    assert findings[0].blocking
    assert "on a line" in findings[0].detail


def test_too_few_targets_is_caught_by_count_not_by_conditioning():
    """Their `fit_map` records why the order matters: four spread targets on a
    six-term basis score a healthy 0.2787 while the design is 4x6 and two dimensions
    are missing entirely. Count has to be checked first."""
    eye, findings = fit_eye(_fixations(((-5.0, -5.0), (5.0, 5.0))))
    assert eye is None
    assert [f.code for f in findings] == ["too-few-targets"]


def test_a_constellation_that_only_carries_affine_falls_back_and_says_so():
    """Five targets cannot reach the six-term basis. The fallback is legitimate and
    must not be silent: it roughly doubles the error, and an operator who does not
    know it happened cannot decide to recalibrate."""
    plus = ((0.0, 0.0), (-8.0, 0.0), (8.0, 0.0), (0.0, -8.0), (0.0, 8.0))
    eye, findings = fit_eye(_fixations(plus))
    assert eye is not None
    assert eye.model is Model.AFFINE
    assert [f.code for f in findings] == ["affine-fallback"]
    assert not findings[0].blocking


def test_extrapolation_beyond_the_targets_is_reported():
    """The one thing conditioning cannot see. A grid shrunk to 60% of the field
    scores identically to one spanning it, then understates its own error."""
    small = tuple((x * 0.4, y * 0.4) for x, y in constellation(GEOMETRY))
    eye, findings = fit_eye(_fixations(small), tested_eccentricity_deg=16.0)
    assert eye is not None
    assert "constellation-inside-tested-region" in [f.code for f in findings]
    assert not [f for f in findings if f.blocking]


def test_how_far_the_targets_reach_is_their_true_eccentricity():
    """How far out the constellation reaches is the true visual angle from straight ahead to
    its farthest target (the PI, 2026-10-19: every angle at the eye forward-calculated where it
    is). A 3x3 grid and its four intermediates with corners at (±11.455°, ±11.455°) reach 16.20°
    per axis but 15.99° in true visual angle, so windows out to 16.1° lie beyond it."""
    c = 11.455
    grid = [(sx * c, sy * c) for sx in (-1.0, 0.0, 1.0) for sy in (-1.0, 0.0, 1.0)]
    grid += [(sx * c / 2, sy * c / 2) for sx in (-1.0, 1.0) for sy in (-1.0, 1.0)]
    fixations = tuple(Fixation(raw=(3.0 * x + 100.0, -2.0 * y + 50.0), target=(x, y))
                      for x, y in grid)

    _, findings = fit_eye(fixations, tested_eccentricity_deg=16.1)

    assert [f.detail[:60] for f in findings if f.code == "constellation-inside-tested-region"] == [
        "targets reach 15.99 deg but windows can land out to 16.10 de"]


def test_a_constellation_that_spans_the_tested_region_reports_nothing():
    fixations = _fixations(constellation(GEOMETRY))
    _, findings = fit_eye(fixations, tested_eccentricity_deg=16.0)
    assert [f.code for f in findings] == []


# ---------------------------------------------------------------------------
# Choosing the map by the dots left out (the eye-calibration block's design, §4)
# ---------------------------------------------------------------------------

#: Three arrangements of the optics, as `tools/calibration_design.py` names them. An assumption
#: that gives the fit something curved to find, not the rig's.
MODERATE = Optics(25.0, 10.0, 0.04)
NEAR_AXIAL = Optics(5.0, 2.0, 0.01)
STRONG = Optics(40.0, 20.0, 0.08)

#: How far the intermediates sit on each axis in direct view.
MID = 0.5 * 0.85 * 0.85 * 15.0
#: Too few dots for a curved map to be judged; and eight that condition it well whole, but not
#: without (0, 7) or (−7, 0).
SIX = ((0.0, 0.0), (-MID, -MID), (-MID, MID), (MID, -MID), (MID, MID), (7.0, 0.0))
EIGHT = SIX + ((-7.0, 0.0), (0.0, 7.0))
#: Seven that still carry it whichever one is lost.
SEVEN = ((0.0, 0.0), (-MID, MID), (-MID, -MID), (7.0, 0.0), (-7.0, 0.0), (0.0, -7.0), (2.71, 2.71))


def _holds(dots, optics=MODERATE):
    """One hold a dot, gaze exactly on it."""
    return [cal.DotHold(dot, optics.raw(*dot)) for dot in dots]


def _codes(fit) -> list:
    return [f.code for f in fit.findings]


def _crossed(x, y, step, last=None):
    """Five holds at a dot whose raw center is (x, y): on it, and `step` to each side. `last`
    stands in for the fifth."""
    around = [(0.0, 0.0), (step, 0.0), (-step, 0.0), (0.0, step), (0.0, -step)]
    if last is not None:
        around[4] = last
    return [cal.DotHold((x, y), (x + dx, y + dy)) for dx, dy in around]


#: Raw is degrees, and nine dots at whole numbers.
IDENTITY = EyeMap(Model.AFFINE, (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), 1.0, 0.0, 9)
WHOLE = tuple((float(x), float(y)) for x in (-8, 0, 8) for y in (-8, 0, 8))


def test_a_dots_reading_is_the_median_of_its_holds():
    """Holds at raw x 1.0 four times and 1.5 once read 1.0, where their mean is 1.1. The other dots'
    holds are spread wider, so the one at 1.5 is no outlier and only the median passes it over."""
    holds = [hold for x, y in WHOLE for hold in _crossed(x, y, 1.0)]
    holds += [cal.DotHold((1.0, 0.0), (x, 0.0)) for x in (1.0, 1.5, 1.0, 1.0, 1.0)]

    fit = cal.fit_holds(holds)
    scored = cal.score_map(IDENTITY, (0.0, 0.0), holds)

    assert fit.dropped == ()
    assert fit.map.n_points == 10, "one reading a dot, however many holds it had"
    assert fit.map.rms_residual_deg == pytest.approx(0.0, abs=1e-9)
    assert fit.map.degrees((3.0, -2.0)) == pytest.approx((3.0, -2.0), abs=1e-9)
    assert scored.per_dot[-1] == ((1.0, 0.0), pytest.approx(0.0, abs=1e-12))
    assert scored.miss_deg == pytest.approx(0.0, abs=1e-12)


def test_an_outlying_hold_is_dropped_and_one_at_the_limit_kept():
    """The limit is the eye's median distance and three interquartile ranges: here 0.125 and
    none, so the holds 0.125 out are at it and stay. `dropped` names the hold by its place in what
    was given, the dots being interleaved. Two holds at a dot say nothing about which is wrong."""
    by_dot = [_crossed(x, y, 0.125, last=(5.0, 0.0) if (x, y) == (8.0, 0.0) else None)
              for x, y in WHOLE]
    holds = [five[k] for k in range(5) for five in by_dot]
    outlier = next(i for i, h in enumerate(holds) if h.raw == (13.0, 0.0))

    fit = cal.fit_holds(holds)

    assert fit.dropped == (outlier,)
    assert fit.map.rms_residual_deg == pytest.approx(0.0, abs=1e-9)

    twice = [cal.DotHold((3.0, 3.0), (0.5, 3.0)), cal.DotHold((3.0, 3.0), (5.5, 3.0))]
    assert cal.fit_holds(holds + twice).dropped == (outlier,)
    assert cal.fit_holds(twice + _holds(WHOLE)).dropped == ()


@pytest.mark.parametrize(("far", "dropped"), [(4.0, ()), (4.25, (44,))])
def test_the_limit_is_the_median_and_three_interquartile_ranges(far, dropped):
    """Of 45 holds' distances from their dots' medians, the quartiles are 1, 1 and 2: the limit is
    1 + 3 × 1."""
    across = {dot: (-2.0, -1.0, 0.0, 1.0, 2.0) for dot in WHOLE}
    across[WHOLE[-1]] = (0.0, 0.0, 1.0, -1.0, far)
    holds = [cal.DotHold((x, y), (x + dx, y)) for (x, y), five in across.items() for dx in five]

    assert cal.fit_holds(holds).dropped == dropped


def test_a_dot_whose_holds_lie_all_apart_has_no_reading():
    """Three holds about a dot, each 5 from where their median falls and the other dots' 0.125: all
    three are outliers, and the dot is one the eye was not seen to look at."""
    holds = [hold for x, y in WHOLE for hold in _crossed(x, y, 0.125)]
    apart = [cal.DotHold((4.0, 4.0), raw) for raw in ((9.0, 4.0), (-1.0, 9.0), (4.0, -1.0))]

    fit = cal.fit_holds(holds + apart)

    assert fit.dropped == (45, 46, 47)
    assert fit.map.n_points == 9


def test_dots_held_once_do_not_tighten_the_limit():
    """A dot held once or twice is its own median, 0 away. Counted among the distances, sixteen
    such would put the limit at 0 and drop two good holds in three of the dots held more."""
    holds = [hold for x, y in WHOLE[:3] for hold in _crossed(x, y, 0.125)]
    holds += [cal.DotHold(dot, dot) for dot in WHOLE[3:] + ((4.0, 4.0), (-4.0, 4.0), (4.0, -4.0),
                                                            (-4.0, -4.0), (2.0, 0.0), (0.0, 2.0))]
    holds += [cal.DotHold((-2.0, 0.0), (-2.0, 0.0))] * 2
    holds += [cal.DotHold((0.0, -2.0), (0.0, -2.0))] * 2

    assert cal.fit_holds(holds).dropped == ()


@pytest.mark.parametrize(
    ("optics", "dots", "affine", "second", "used"),
    [
        (MODERATE, "all", 0.221, 0.090, Model.SECOND_ORDER),
        (NEAR_AXIAL, "all", 0.069, 0.093, Model.AFFINE),
        (STRONG, "inside", 0.153, 0.017, Model.SECOND_ORDER),
    ],
)
def test_the_map_that_predicts_the_left_out_dot_better_is_used(optics, dots, affine, second, used):
    """Neither map can be exact for these optics, and which is nearer turns on them. The score of
    the map in use is what the screen calls "off by about"; it is refitted on every dot."""
    shown = [dot for dot in constellation(DIRECT)
             if dots == "all" or separation_deg(0.0, 0.0, *dot) < 10.0]
    assert len(shown) == {"all": 19, "inside": 11}[dots]

    fit = cal.fit_holds(_holds(shown, optics))

    assert (fit.affine.kind, fit.second.kind) == (Model.AFFINE, Model.SECOND_ORDER)
    assert fit.affine.miss_deg == pytest.approx(affine, abs=1e-3)
    assert fit.second.miss_deg == pytest.approx(second, abs=1e-3)
    assert (fit.map.model, fit.picked_by, fit.quality) == (used, "score", "good")
    assert fit.miss_deg == min(fit.affine.miss_deg, fit.second.miss_deg)
    assert fit.map.n_points == len(shown)
    assert fit.findings == () and fit.dropped == ()
    for score in (fit.affine, fit.second):
        assert [dot for dot, _ in score.per_dot] == shown
        assert score.miss_deg == pytest.approx(
            sum(miss for _, miss in score.per_dot) / len(shown), abs=1e-12)


def test_a_dot_left_out_is_predicted_by_the_others_alone():
    """One dot read 5° off, in a map otherwise exact: its own miss is the whole 5°, which no other
    dot's is near. Fitted with it, the map would have bent toward it and said less."""
    holds = [cal.DotHold(dot, dot) for dot in WHOLE[:8]] + [cal.DotHold((8.0, 8.0), (3.0, 8.0))]

    fit = cal.fit_holds(holds)

    off = dict(fit.affine.per_dot)
    assert off[(8.0, 8.0)] == pytest.approx(separation_deg(3.0, 8.0, 8.0, 8.0), abs=1e-9)
    assert max(miss for dot, miss in off.items() if dot != (8.0, 8.0)) < 2.5


def test_a_score_keeps_where_the_map_puts_the_gaze_at_each_dot():
    """The console draws each dot's miss toward where the map puts the gaze there (the block's
    Task 12; the PI, 2026-12-13), so a score keeps it, in `per_dot`'s order, and each miss is the
    true angle from its dot to it. The dot read 5° to the left is put 5° to its left, by the map
    the others make; an old map with its shift puts each reading where the shift moves it."""
    holds = [cal.DotHold(dot, dot) for dot in WHOLE[:8]] + [cal.DotHold((8.0, 8.0), (3.0, 8.0))]

    fit = cal.fit_holds(holds)

    for score in (fit.affine,):
        assert len(score.placed) == len(score.per_dot)
        for (dot, miss), at in zip(score.per_dot, score.placed):
            assert miss == pytest.approx(separation_deg(*at, *dot), abs=1e-9)
    placed = dict(zip((dot for dot, _ in fit.affine.per_dot), fit.affine.placed))
    assert placed[(8.0, 8.0)] == pytest.approx((3.0, 8.0), abs=1e-6)

    scored = cal.score_map(IDENTITY, (0.5, -0.25), holds)
    assert scored.placed == tuple(pytest.approx((hold.raw[0] + 0.5, hold.raw[1] - 0.25), abs=1e-9)
                                  for hold in holds)
    for (dot, miss), at in zip(scored.per_dot, scored.placed):
        assert miss == pytest.approx(separation_deg(*at, *dot), abs=1e-9)


@pytest.mark.parametrize(
    ("dots", "whole", "worst", "candidate"),
    [(SIX, 0.1947, None, False), (EIGHT, 0.1826, 0.0379, False), (SEVEN, 0.2059, 0.1028, True)],
)
def test_the_curved_map_must_survive_losing_any_dot(dots, whole, worst, candidate):
    """Each passes conditioning whole, the old rule. Six cannot lose one; the eight rest on one dot."""
    assert conditioning(dots, Model.SECOND_ORDER) == pytest.approx(whole, abs=1e-4)
    assert whole > MIN_CONDITIONING[Model.SECOND_ORDER]
    if worst is not None:
        assert min(conditioning(dots[:i] + dots[i + 1:], Model.SECOND_ORDER)
                   for i in range(len(dots))) == pytest.approx(worst, abs=1e-4)

    fit = cal.fit_holds(_holds(dots))

    assert (fit.second is not None) is candidate
    assert fit.affine is not None
    if candidate:
        assert fit.picked_by == "score"
    else:
        assert (fit.map.model, fit.picked_by) == (Model.AFFINE, "only one possible")
        assert _codes(fit) == ["affine-fallback"] and not fit.findings[0].blocking


def test_a_tie_goes_to_the_straight_line():
    """Raw is degrees over ten, which both maps carry exactly: whatever the last digit says, the
    one with fewer terms."""
    fit = cal.fit_holds([cal.DotHold((x, y), (x / 10.0, y / 10.0))
                         for x, y in constellation(DIRECT)])

    assert fit.affine.miss_deg == pytest.approx(0.0, abs=1e-9)
    assert fit.second.miss_deg == pytest.approx(0.0, abs=1e-9)
    assert fit.map.model is Model.AFFINE
    assert fit.picked_by == "score"


@pytest.mark.parametrize(("bend", "used"), [(1e-13, Model.AFFINE), (1e-11, Model.SECOND_ORDER)])
def test_scores_a_billionth_of_a_degree_apart_are_a_tie(bend, used):
    """A signal bent so little that the curved map wins by less than 1e-9°, and by more."""
    fit = cal.fit_holds([cal.DotHold((x, y), (x / 10.0 + bend * x * x, y / 10.0))
                         for x, y in constellation(DIRECT)])

    ahead = fit.affine.miss_deg - fit.second.miss_deg
    assert ahead > 1e-11 and (ahead > 1e-9) is (used is Model.SECOND_ORDER)
    assert fit.map.model is used


def test_quality_at_its_edges():
    """Good to 0.5° and fair to 1°, each limit included (the PI, 2026-12-12); fewer than five dots
    are not judged, whatever the score."""
    assert [cal.quality(miss, 19, 0.5, 1.0) for miss in (0.0, 0.5, 0.5001, 1.0, 1.0001)] == [
        "good", "good", "fair", "fair", "poor"]
    assert [cal.quality(0.3, 19, *limits) for limits in ((0.2, 1.0), (0.1, 0.2))] == ["fair", "poor"]
    assert [cal.quality(miss, 4, 0.5, 1.0) for miss in (0.0, 0.7, 9.0)] == ["not judged"] * 3
    assert cal.quality(0.1, 5, 0.5, 1.0) == "good"
    assert cal.quality(None, 19, 0.5, 1.0) == "not judged"

    four = cal.fit_holds(_holds(((-7.0, 0.0), (7.0, 0.0), (0.0, 7.0), (0.0, -7.0))))
    assert four.affine is not None and four.miss_deg == four.affine.miss_deg
    assert four.quality == "not judged"

    two = cal.fit_holds(_holds(((0.0, 0.0), (7.0, 0.0))))
    line = cal.fit_holds(_holds(tuple((2.0 * k, k) for k in (-2.0, -1.0, 0.0, 1.0, 2.0))))
    nothing = cal.fit_holds([])
    for fit, code in ((two, "too-few-targets"), (nothing, "too-few-targets"),
                      (line, "degenerate-constellation")):
        assert (fit.map, fit.quality, fit.miss_deg) == (None, "no map", None)
        assert (fit.affine, fit.second) == (None, None)
        assert _codes(fit) == [code]


def test_the_limits_of_good_and_fair_are_the_callers():
    """They are console settings. The moderate optics' 19 dots score 0.090. What is judged is the map
    in use: near the axis the straight line's 0.069, not the curved one's 0.093."""
    holds = _holds(constellation(DIRECT))

    assert cal.fit_holds(holds, good_deg=0.05).quality == "fair"
    assert cal.fit_holds(holds, good_deg=0.05, fair_deg=0.08).quality == "poor"
    axial = _holds(constellation(DIRECT), NEAR_AXIAL)
    assert cal.fit_holds(axial, good_deg=0.08).quality == "good"
    assert cal.fit_holds(axial, good_deg=0.08, kind=Model.SECOND_ORDER).quality == "fair"


def test_three_dots_make_a_map_that_is_not_judged():
    fit = cal.fit_holds(_holds(((0.0, 0.0), (7.0, 0.0), (0.0, 7.0))))

    assert fit.map.model is Model.AFFINE
    assert (fit.affine, fit.second, fit.miss_deg) == (None, None, None)
    assert (fit.quality, fit.picked_by) == ("not judged", "only one possible")


def test_dots_on_a_line_but_one_are_not_judged():
    """Four in a row and one beside them make a map, but without the one beside them nothing says
    where it lies: no figure is given, not a wild one."""
    dots = ((-8.0, 0.0), (-4.0, 0.0), (4.0, 0.0), (8.0, 0.0), (0.0, 7.0))

    fit = cal.fit_holds(_holds(dots))

    assert fit.map.model is Model.AFFINE
    assert (fit.affine, fit.quality) == (None, "not judged")


def test_a_person_can_take_the_other_map():
    """Either way, and both scores stay on the screen. A map the dots cannot carry is not on
    offer: the straight line, and why."""
    moderate, axial = _holds(constellation(DIRECT)), _holds(constellation(DIRECT), NEAR_AXIAL)

    straight = cal.fit_holds(moderate, kind=Model.AFFINE)
    assert (straight.map.model, straight.picked_by) == (Model.AFFINE, "person")
    assert (straight.affine.miss_deg, straight.second.miss_deg) == pytest.approx(
        (0.221, 0.090), abs=1e-3)
    assert straight.miss_deg == straight.affine.miss_deg
    assert straight.findings == ()

    curved = cal.fit_holds(axial, kind=Model.SECOND_ORDER)
    assert (curved.map.model, curved.picked_by) == (Model.SECOND_ORDER, "person")
    assert curved.miss_deg == curved.second.miss_deg > curved.affine.miss_deg

    few = cal.fit_holds(_holds(SIX), kind=Model.SECOND_ORDER)
    assert (few.map.model, few.second, few.picked_by) == (Model.AFFINE, None, "only one possible")
    assert _codes(few) == ["affine-fallback"]
    assert "6 targets" in few.findings[0].detail and "7" in few.findings[0].detail
    eight = cal.fit_holds(_holds(EIGHT), kind=Model.SECOND_ORDER)
    assert "0.0379" in eight.findings[0].detail


def test_a_map_is_scored_on_holds_it_was_not_fitted_on():
    """The map against new holds, with its shift: the moderate fit, shifted 0.3° in x, misses its
    own dots by about that, and a shift that undoes where gaze moved to brings it back."""
    dots = constellation(DIRECT)
    fit = cal.fit_holds(_holds(dots))

    still = cal.score_map(fit.map, (0.0, 0.0), _holds(dots))
    shifted = cal.score_map(fit.map, (0.3, 0.0), _holds(dots))
    assert shifted.kind is Model.SECOND_ORDER
    assert still.miss_deg < 0.1
    assert shifted.miss_deg == pytest.approx(0.3, abs=0.05)
    assert [dot for dot, _ in shifted.per_dot] == list(dots)

    moved = [cal.DotHold((x, y), MODERATE.raw(x + 0.3, y)) for x, y in dots]
    assert cal.score_map(fit.map, (0.0, 0.0), moved).miss_deg == pytest.approx(0.3, abs=0.05)
    assert cal.score_map(fit.map, (-0.3, 0.0), moved).miss_deg < 0.1
    up = [cal.DotHold((x, y), MODERATE.raw(x, y + 0.3)) for x, y in dots]
    assert cal.score_map(fit.map, (0.0, -0.3), up).miss_deg < 0.1


def test_a_place_that_is_no_number_misses_by_all_there_is():
    """A map ruined by a huge reading can send another past a float's range. That is the worst miss
    there can be, 180°, and never an error or a figure the record cannot hold."""
    ruined = EyeMap(Model.AFFINE, (0.0, 1e200, 0.0), (0.0, 0.0, 1.0), 1.0, 0.0, 9)

    score = cal.score_map(ruined, (0.0, 0.0), [cal.DotHold((0.0, 0.0), (1e120, 0.0)),
                                               cal.DotHold((0.0, 7.0), (0.0, 7.0))])

    assert score.per_dot == (((0.0, 0.0), 180.0), ((0.0, 7.0), 0.0))
    assert score.miss_deg == 90.0


def test_a_map_is_scored_on_the_readings_a_fit_would_take():
    """Old map and new are compared on the same holds, so an outlier leaves both."""
    holds = [hold for x, y in WHOLE
             for hold in _crossed(x, y, 0.125, last=(5.0, 0.0) if (x, y) == (8.0, 0.0) else None)]
    # Dropping (13, 0) leaves four at (8, 0): (8, 0), (8.125, 0), (7.875, 0), (8, 0.125).
    score = cal.score_map(IDENTITY, (0.0, 0.0), holds)

    assert score.miss_deg == pytest.approx(0.0, abs=1e-12)

    nothing = cal.score_map(IDENTITY, (0.0, 0.0), [])
    assert nothing.per_dot == () and math.isnan(nothing.miss_deg)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, 1e200, -1.7e308])
def test_a_reading_that_is_no_number_or_too_large_is_left_out_and_said(bad):
    """Left out of the fit and of a score, with the other dots as they would have been without it."""
    dots = constellation(DIRECT)
    clean = cal.fit_holds(_holds(dots[:4] + dots[5:]))
    holds = _holds(dots)
    holds[4] = cal.DotHold(dots[4], (0.1, bad))

    fit = cal.fit_holds(holds)

    assert fit.dropped == (4,)
    assert _codes(fit) == ["unusable-reading"] and not fit.findings[0].blocking
    assert fit.map == clean.map and fit.second == clean.second
    assert len(cal.score_map(fit.map, (0.0, 0.0), holds).per_dot) == 18


def test_a_huge_reading_never_makes_a_good_map():
    """1e100 is a number the fit can square, so it is fitted, one hold among nineteen dots, and the
    map it ruins is called poor (XC-457's plausible range comes before the fit, in the block)."""
    holds = _holds(constellation(DIRECT))
    holds[4] = cal.DotHold(holds[4].dot, (1e100, 0.0))

    assert cal.fit_holds(holds).quality == "poor"


def test_the_fit_never_raises_whatever_the_readings(recwarn):
    """No hold the tracker could give may stop a session: any number of dots and holds, readings of
    every size, numbers or not. What comes back is whole: a figure is finite, or there is none."""
    rng = random.Random(720)
    wild = (0.0, -0.0, 1e-320, 1e-300, 1.0, 1e8, 1e77, 1e100, 1.3e154, 1.4e154, 1.7e308,
            math.inf, -math.inf, math.nan)
    dots = constellation(DIRECT)
    for _ in range(400):
        chance = rng.choice((0.0, 0.1, 0.5, 1.0))
        holds = []
        for dot in rng.sample(dots, rng.randrange(len(dots) + 1)):
            for _ in range(rng.choice((1, 2, 3, 5))):
                raw = MODERATE.raw(dot[0] + rng.gauss(0, 0.3), dot[1] + rng.gauss(0, 0.3))
                raw = tuple(rng.choice(wild) * rng.choice((1, -1)) if rng.random() < chance else v
                            for v in raw)
                holds.append(cal.DotHold(dot, raw))
        fit = cal.fit_holds(holds, kind=rng.choice((None, *Model)), tested_eccentricity_deg=16.0)

        assert fit.quality in ("good", "fair", "poor", "not judged", "no map")
        assert (fit.map is None) == (fit.quality == "no map")
        assert fit.picked_by in ("score", "only one possible", "person")
        for score in (fit.affine, fit.second):
            if score is not None:
                assert all(0.0 <= miss <= 180.0 for _, miss in score.per_dot)
                assert 0.0 <= score.miss_deg <= 180.0
        if fit.map is not None:
            assert all(math.isfinite(c) for c in fit.map.x + fit.map.y)
            cal.score_map(fit.map, (0.1, 0.0), holds)
            GazeCalibration(1, dots, left=fit.map).to_yaml()
    assert [str(w.message) for w in recwarn] == []


def test_a_fits_leftover_error_is_the_rms_of_its_residuals_and_flatters_the_map():
    """What wl-xpreproc's file carries, on the dots the map was fitted on; the score is the larger."""
    holds = _holds(constellation(DIRECT), NEAR_AXIAL)
    fit = cal.fit_holds(holds)

    squares = [math.dist(fit.map.degrees(h.raw), h.dot) ** 2 for h in holds]
    assert fit.map.rms_residual_deg == pytest.approx(math.sqrt(sum(squares) / 19), abs=1e-12)
    assert 0.0 < fit.map.rms_residual_deg
    assert sum(math.sqrt(q) for q in squares) / 19 < fit.miss_deg


@pytest.mark.parametrize("bad", [math.nan, 1e200])
def test_fit_eye_refuses_the_eye_for_one_unusable_reading(bad):
    """It is given one average a target, which cannot say which of its fixations was bad."""
    fixations = [Fixation(MODERATE.raw(*dot), dot) for dot in constellation(DIRECT)]
    fixations[4] = Fixation((bad, 0.0), fixations[4].target)

    eye, findings = fit_eye(tuple(fixations))

    assert eye is None
    assert [(f.code, f.blocking) for f in findings] == [("unusable-reading", True)]


def test_fit_eye_chooses_as_fit_holds_does():
    """The older door, kept until the block uses the new one: the same map, the same findings."""
    for optics, model in ((MODERATE, Model.SECOND_ORDER), (NEAR_AXIAL, Model.AFFINE)):
        dots = constellation(DIRECT)[9:]
        fit = cal.fit_holds(_holds(dots, optics), tested_eccentricity_deg=16.0)
        eye, findings = fit_eye(tuple(Fixation(optics.raw(*dot), dot) for dot in dots),
                                tested_eccentricity_deg=16.0)

        assert eye == fit.map
        assert findings == list(fit.findings)
        assert [f.code for f in findings] == ["constellation-inside-tested-region"]


# ---------------------------------------------------------------------------
# Applying the map -- the trial-loop path
# ---------------------------------------------------------------------------


def test_the_map_applied_matches_the_map_fitted():
    fixations = _fixations(constellation(GEOMETRY))
    eye, _ = fit_eye(fixations)
    for fixation in fixations:
        assert eye.degrees(fixation.raw) == pytest.approx(fixation.target, abs=1e-9)


def test_an_affine_map_applies_with_three_coefficients():
    eye = EyeMap(Model.AFFINE, (1.0, 2.0, 3.0), (4.0, 5.0, 6.0), 1.0, 0.0, 3)
    assert eye.degrees((10.0, 100.0)) == (1.0 + 20.0 + 300.0, 4.0 + 50.0 + 600.0)


def test_a_map_whose_coefficients_do_not_match_its_model_is_refused():
    with pytest.raises(ValueError, match="takes 6 coefficients"):
        EyeMap(Model.SECOND_ORDER, (1.0, 2.0, 3.0), (1.0, 2.0, 3.0), 1.0, 0.0, 9)


# ---------------------------------------------------------------------------
# Serialising
# ---------------------------------------------------------------------------


def test_small_floats_are_written_so_yaml_reads_them_back_as_numbers():
    """PyYAML, which their reader uses, resolves `1e-17` to the *string* '1e-17' --
    YAML 1.1's float pattern requires a decimal point before the exponent. A
    quadratic coefficient that small is entirely ordinary."""
    assert _yaml_float(1e-17) == "1.0e-17"
    assert _yaml_float(-3e-05) == "-3.0e-05"
    assert _yaml_float(0.1) == "0.1"
    assert _yaml_float(2.0) == "2.0"


def test_a_non_finite_coefficient_is_refused_rather_than_written():
    with pytest.raises(ValueError, match="non-finite"):
        _yaml_float(float("nan"))


def test_the_file_names_the_raw_feature_their_reader_demands():
    text = GazeCalibration(1, constellation(GEOMETRY)).to_yaml()
    assert f'raw_definition: "{RAW_DEFINITION}"' in text


# ---------------------------------------------------------------------------
# Contract: wl-preproc's model, thresholds and reader
# ---------------------------------------------------------------------------

_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"

try:
    import numpy as np

    from wl_xsavefile.eye import calibration as their_calibration
    from wl_xsavefile.eye.xcon import read_xcon_map
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(
            f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc}). "
            f"These tests are the only thing proving our reimplementation of their "
            f"basis, their conditioning metric and their file format still agrees "
            f"with the originals; skipping them would report a compatibility nobody "
            f"verified"
        ) from exc
    their_calibration = None
    read_xcon_map = None

_contract = pytest.mark.skipif(
    their_calibration is None,
    reason="wl-preproc checkout not beside this repo; the contract cannot run",
)


@_contract
def test_our_model_names_are_their_model_names():
    """The values are written into the file and validated against their enum, so a
    spelling difference is a declined calibration, not a type error here."""
    assert {m.value for m in Model} == {m.value for m in their_calibration.CalibrationModel}


@_contract
def test_our_thresholds_are_their_thresholds():
    theirs = {m.value: v for m, v in their_calibration.MIN_CONDITIONING.items()}
    assert {m.value: v for m, v in MIN_CONDITIONING.items()} == theirs


@_contract
def test_our_term_counts_are_theirs():
    for model in Model:
        assert n_terms(model) == their_calibration.n_terms(
            their_calibration.CalibrationModel(model.value)
        )


@_contract
def test_our_basis_row_is_their_basis_column_for_column():
    """Column ORDER is the contract, not just column content: their reader does no
    re-ordering, so a permuted basis writes coefficients that are individually
    correct and collectively wrong."""
    rng = np.random.default_rng(20260905)
    points = rng.normal(0.0, 8.0, (40, 2))
    for model in Model:
        theirs = their_calibration.basis(
            points, their_calibration.CalibrationModel(model.value)
        )
        ours = np.array([basis_row(x, y, model) for x, y in points])
        assert ours == pytest.approx(theirs)


@_contract
def test_our_conditioning_is_their_conditioning():
    """Over ordinary constellations and the pathological ones, because the metric's
    value is in what it refuses."""
    rng = np.random.default_rng(7)
    cases = [
        constellation(GEOMETRY),
        constellation(GEOMETRY)[:9],
        tuple((10.0 * math.cos(a), 10.0 * math.sin(a))
              for a in [i * math.pi / 4 for i in range(8)]),
        tuple((x, 2.0 * x) for x in range(-4, 4)),  # collinear
        ((3.0, 3.0),) * 7,  # identical
        tuple((x + 40.0, y + 40.0) for x, y in constellation(GEOMETRY)),  # off-origin
    ]
    cases += [tuple(map(tuple, rng.normal(0.0, 9.0, (n, 2)))) for n in (6, 9, 13, 25)]
    for targets in cases:
        for model in Model:
            theirs = their_calibration._conditioning(
                np.asarray(targets, dtype=float),
                their_calibration.CalibrationModel(model.value),
            )
            assert conditioning(targets, model) == pytest.approx(theirs, abs=1e-12)


@_contract
def test_the_file_we_write_is_the_file_they_read(tmp_path):
    """The round trip that matters: our YAML, their parser, their `CalibrationMap`.
    Their model forbids extra fields at both levels, so an invented key is a
    declined file rather than an ignored one."""
    left, _ = fit_eye(_fixations(constellation(GEOMETRY)))
    right, _ = fit_eye(_fixations(constellation(GEOMETRY), x=_TRUE_Y, y=_TRUE_X))
    path = tmp_path / "calibration.yaml"
    path.write_text(GazeCalibration(3, constellation(GEOMETRY), left, right).to_yaml())

    online = read_xcon_map(path)
    assert online is not None, "their reader declined the file we wrote"
    assert online.left is not None and online.right is not None
    assert online.left.model.value == Model.SECOND_ORDER.value
    assert online.left.x == pytest.approx(_TRUE_X, abs=1e-9)
    assert online.left.y == pytest.approx(_TRUE_Y, abs=1e-9)
    assert online.right.x == pytest.approx(_TRUE_Y, abs=1e-9)


@_contract
def test_one_eye_alone_is_a_valid_file(tmp_path):
    """'A file offering a map for only one eye is fine' -- their review round 1.
    Tracking is often better on one side, and a session that loses the right eye
    must still deliver the left."""
    left, _ = fit_eye(_fixations(constellation(GEOMETRY)))
    path = tmp_path / "calibration.yaml"
    path.write_text(GazeCalibration(1, constellation(GEOMETRY), left=left).to_yaml())

    online = read_xcon_map(path)
    assert online is not None
    assert online.left is not None
    assert online.right is None


@_contract
def test_a_coefficient_small_enough_to_need_an_exponent_survives_the_round_trip(tmp_path):
    """The PyYAML float trap, proven end to end rather than only against the
    helper: a map whose quadratic terms are tiny is what a well-behaved camera
    produces, and it must not arrive as a list of strings."""
    tiny = (1e-17, 2.0, 3.0, -4.5e-18, 5e-20, 6.0)
    eye = EyeMap(Model.SECOND_ORDER, tiny, tiny, 0.3, 0.05, 13)
    path = tmp_path / "calibration.yaml"
    path.write_text(GazeCalibration(1, constellation(GEOMETRY), left=eye).to_yaml())

    online = read_xcon_map(path)
    assert online is not None, "their reader declined a file with exponent floats"
    assert online.left is not None
    assert all(isinstance(v, float) for v in online.left.x)
    assert online.left.x == pytest.approx(tiny)


@_contract
def test_they_decline_a_file_claiming_a_different_raw_feature(tmp_path):
    """Proves the refusal we depend on is real: if we ever fit against something
    other than P1-P4, honestly labelled coefficients must not be silently applied to
    their CR1-CR4 difference."""
    left, _ = fit_eye(_fixations(constellation(GEOMETRY)))
    text = GazeCalibration(1, constellation(GEOMETRY), left=left).to_yaml()
    text = text.replace(f'"{RAW_DEFINITION}"', '"P1 - P3"')
    path = tmp_path / "calibration.yaml"
    path.write_text(text)

    assert read_xcon_map(path) is None


def test_a_block_gives_every_setting_its_task_declares_a_value():
    """A missing value is a task the runner cannot resolve. `conditions`, which made the
    constellation a scheduler block's conditions, went with the calibration block's Task 8: the
    block's own chooser asks each dot (`calblock.Chooser`), and the run starts from the task's
    starts and the places the block gives (`calblock.places`), the dot straight ahead. Asserted
    against the task's own declarations, so a setting added to the task with no start fails here."""
    from tasks.calibration import TASK as calibration_task
    from wl_xcon import calblock

    starts = {param.name: param.start for param in calibration_task.params
              if param.start is not None}
    places = calblock.places(calibration_task)

    assert places == {"target_x": 0.0, "target_y": 0.0, "cal_window": 4.0}
    assert {param.name for param in calibration_task.params} == set({**starts, **places})
    assert calblock.is_block(calibration_task)
