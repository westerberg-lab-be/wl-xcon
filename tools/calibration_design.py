#!/usr/bin/env python3
"""Which calibration constellation should the calibration block present?

Run: `python3 tools/calibration_design.py [--setup NAME]` from the repository root,
with a `wl-preproc` checkout beside this one. Each setup is the source of one record
under `docs/measurements/dev-machine/` (`SETUPS` names it); regenerate a record from
this script rather than editing its numbers by hand. The default, `2026-09-05`, is the
31.5-inch stereoscope that record was measured on, and still regenerates it byte for
byte.

**Two things are measured, and they are not the same question.**

*Conditioning* is `wl-preproc`'s own `_conditioning` -- imported from their source
rather than reimplemented, so what runs here is what will actually gate a session.
It answers "does this constellation constrain the model at all", and it is
deliberately scale-invariant, which means **it cannot see how far the targets
reach.** A grid shrunk to 60% of the field scores identically to one spanning it.

*Accuracy* is out-of-sample gaze error in degrees: fit the map, then evaluate it
across the region tasks actually test. A `Window` is scored wherever a task puts a
stimulus, not where a calibration target was, so error at the targets is not the
quantity of interest -- the gap between the two is.

**The forward model is an assumption, not a measurement of our rig.** It is stated
below and swept across four settings; every conclusion is reported with that sweep
so it is visible whether it survives the assumption changing. V3 replaces it with
bench data. **No number printed here is a claim about our hardware.**

**`--setup direct-p4-loss` asks a second question**, with the same forward model: which
dots to add to direct view's thirteen when the fourth Purkinje image is lost past some
eccentricity, so that a dot beyond it gives no usable reading. It prints its own sections.

**`--setup direct-map-choice` asks a third**: whether choosing the map by the dots left out, as
`wl_xcon.calibration.fit_holds` does, is better than always taking the straight line or the curved
one, and how its score compares with the error it stands for. It runs the rig's own fit.
"""

from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

#: The same two locations `tests/conftest.py` searches, for the same reason: the
#: metric that gates a session is theirs, and a second copy of it here would be a
#: second definition free to drift. Beside the repo locally; inside it under CI,
#: which cannot place a checkout outside its workspace.
for _candidate in (_ROOT.parent / "wl-preproc", _ROOT / "wl-preproc"):
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))
        break

try:
    from wl_xsavefile.eye.calibration import (
        MIN_CONDITIONING,
        CalibrationModel,
        _conditioning,
        basis,
        n_terms,
    )
except ImportError as exc:  # pragma: no cover - operator-facing
    raise SystemExit(
        f"wl-preproc is not importable ({exc}). This script measures against THEIR "
        f"conditioning metric and basis; reimplementing either here would measure a "
        f"second definition free to drift from the one that gates a session."
    ) from exc

from tasks.rig import RIG  # noqa: E402
from wl_xcon.calibration import (  # noqa: E402
    DIRECT_REGION_DEG,
    REACH,
    DotHold,
    EyeMap,
    Model,
    constellation,
    fit_holds,
)
from wl_xcon.geometry import Geometry  # noqa: E402

#: The geometry the 2026-09-05 record was measured on: S0's 31.5-inch 16:9 panel (an
#: 80.01 cm diagonal) at 57 cm, as S0 described the rig then. Each eye sees half the
#: panel's width and its full height, so the per-eye field is TALLER than it is wide --
#: a grid square in degrees is the wrong shape for it.
#:
#: **It is not the rig's geometry.** The PI chose the 26.5-inch ASUS PG27UCDM on
#: 2026-09-27, and on 2026-12-01 the 31.5-inch ASUS PG32UCDM3 with the screen 57 cm from
#: the eyes (S0 §5.1, §5.2): that panel's published area is 69.948 × 39.473 cm, not this
#: exact 16:9, and through the stereoscope its path is 72.89 cm, not 57. This stays as it
#: was so the script still regenerates the record it is the source of. A run for the rig's
#: panel is a new record with its own date, not a regeneration of this one.
_DIAGONAL_CM = 80.01
GEOMETRY = Geometry(
    panel_width_cm=_DIAGONAL_CM * 16 / math.hypot(16, 9),
    panel_height_cm=_DIAGONAL_CM * 9 / math.hypot(16, 9),
    viewing_distance_cm=57.0,
)
HALF_H = GEOMETRY.half_field_h_deg
HALF_V = GEOMETRY.half_field_v_deg

#: Targets sit inside the panel edge. A target at the very edge is one the animal
#: saccades to and half-misses.
MARGIN = 0.85

#: The largest eccentricity the reference tasks declared on 2026-09-05 --
#: `fixation_detection`'s `target_position` (`target_x` since 2026-10-11) ran
#: -16..16 deg, inside the 31.5-inch panel's field. Accuracy is scored over this
#: region because it is where windows can actually land, not over the whole panel.
MAX_TESTED_DEG = 16.0

#: Where a window can land, which the tested disc is clipped to; `None` when the disc
#: lies inside the field whole. On 2026-09-05 the field was the extent itself.
FIELD: tuple[float, float] | None = (HALF_H, HALF_V)

#: What section 7 calls the extent the constellation is scaled to.
EXTENT = "Per-eye field"

#: The reach sections 1, 2 and 4-7 lay their designs out at: section 3's choice.
SHOWN_REACH = 0.75

#: Per-fixation scatter: where the animal's gaze actually sits relative to the
#: target centre, not sample noise within a fixation. An assumption, swept in
#: `fixations_per_target` rather than asserted.
FIXATION_NOISE_DEG = 0.35


@dataclass(frozen=True)
class Setup:
    """What one record measures: the extent the constellation is scaled to (the
    per-eye field on 2026-09-05; a calibration region since the direct-view spec's
    §6), where a window can land, and the reach the record chose."""

    record: str
    extent: str
    half: tuple[float, float]
    field: tuple[float, float] | None
    max_tested_deg: float
    reach: float
    #: Whether the run is the P4-loss one (`p4_loss`), not sections 1 to 7.
    p4_loss: bool = False
    #: Whether the run is the one that chooses a map by the dots left out (`map_choice`).
    map_choice: bool = False


#: The stereoscope's record is measured at the drawing's `E` = 1.6 cm. Its ±12° mask
#: is inside the viewport at every IPD the drawing tabulates, so `E` moves nothing here.
_STEREOSCOPE = RIG.stereoscope(half_ipd_cm=1.6)

SETUPS: dict[str, Setup] = {
    "2026-09-05": Setup(
        record="2026-09-05-calibration-constellation.md",
        extent="Per-eye field",
        half=(HALF_H, HALF_V),
        field=(HALF_H, HALF_V),
        max_tested_deg=16.0,
        reach=0.75,
    ),
    # Direct view's region, ±15°, where the stimuli go (direct-view spec §6). Windows
    # land out to ±16°, the detection tasks' range in direct view; that disc lies inside
    # the ±31.5° × ±19.1° field, clear of the housings near (±30°, −18°), so nothing is
    # clipped -- and the field itself is not built here, because direct view refuses to
    # exist without the housings, which are unmeasured (`tasks/rig.py`).
    "direct": Setup(
        record="2026-09-28-calibration-constellation-direct.md",
        extent="Calibration region, direct view",
        half=(DIRECT_REGION_DEG, DIRECT_REGION_DEG),
        field=None,
        max_tested_deg=16.0,
        reach=REACH["direct"],
    ),
    # Direct view again, with P4 lost past an eccentricity, to place the dots added inside
    # 10 deg (the PI, 2026-12-12). The constellation it starts from is `direct`'s.
    "direct-p4-loss": Setup(
        record="2026-12-12-calibration-constellation-p4-loss.md",
        extent="Calibration region, direct view",
        half=(DIRECT_REGION_DEG, DIRECT_REGION_DEG),
        field=None,
        max_tested_deg=16.0,
        reach=REACH["direct"],
        p4_loss=True,
    ),
    # Direct view's nineteen dots, as the session presents them, through the rig's own fit.
    "direct-map-choice": Setup(
        record="2026-12-12-calibration-map-choice.md",
        extent="Calibration region, direct view",
        half=(DIRECT_REGION_DEG, DIRECT_REGION_DEG),
        field=None,
        max_tested_deg=16.0,
        reach=REACH["direct"],
        map_choice=True,
    ),
    # The mask, which is the stereoscope's field and its calibration region at once.
    # Windows land anywhere inside it, so the tested disc runs to its half-angle.
    "stereoscope": Setup(
        record="2026-09-28-calibration-constellation-stereoscope.md",
        extent="Calibration region, stereoscope (the mask)",
        half=(_STEREOSCOPE.half_field_h_deg, _STEREOSCOPE.half_field_v_deg),
        field=(_STEREOSCOPE.half_field_h_deg, _STEREOSCOPE.half_field_v_deg),
        max_tested_deg=RIG.mask_deg,
        reach=REACH["stereoscope"],
    ),
}


def use(name: str) -> Setup:
    """Point every section at one setup. The sections read module globals, as they
    did when there was one setup, so the 2026-09-05 run is unchanged line for line."""
    global HALF_H, HALF_V, FIELD, MAX_TESTED_DEG, EXTENT, SHOWN_REACH
    setup = SETUPS[name]
    HALF_H, HALF_V = setup.half
    FIELD = setup.field
    MAX_TESTED_DEG = setup.max_tested_deg
    EXTENT = setup.extent
    SHOWN_REACH = setup.reach
    return setup


def _pct(reach: float) -> str:
    return "%d%%" % round(100 * reach)


# ---------------------------------------------------------------------------
# Forward model: gaze angle -> raw P1-P4 vector.
# ---------------------------------------------------------------------------
# Three effects with physical names, so a sweep can say which one a design is
# sensitive to:
#
#   ODD / RADIAL   The Purkinje difference scales with sin(theta). Inverting gives
#                  theta = arcsin(r/k) ~ r/k + r^3/6k^3: an odd, radially symmetric
#                  expansion. **Not representable in [1, dx, dy, dx^2, dy^2, dx*dy]
#                  at all** -- no even polynomial contains an odd radial term. This
#                  is the error floor no constellation removes.
#
#   OBLIQUITY      The camera views the eye off-axis, so the projection of eye
#                  rotation onto the image plane is foreshortened and perspective-
#                  divided. Genuinely quadratic; this is what the second-order
#                  basis exists to absorb.
#
#   ASPHERICITY    Corneal curvature varies across the surface; modelled as a small
#                  radial distortion on the raw vector.

OPTICS = {
    "near-axial": dict(yaw_deg=5.0, pitch_deg=2.0, kappa=0.01),
    "moderate": dict(yaw_deg=25.0, pitch_deg=10.0, kappa=0.04),
    "strong obliquity": dict(yaw_deg=40.0, pitch_deg=20.0, kappa=0.08),
    "radial-dominated": dict(yaw_deg=5.0, pitch_deg=2.0, kappa=0.15),
}


def forward(theta_deg: np.ndarray, yaw_deg: float, pitch_deg: float, kappa: float) -> np.ndarray:
    """Raw Purkinje-difference vector for gaze angles, in arbitrary sensor units."""
    tx, ty = np.radians(theta_deg[:, 0]), np.radians(theta_deg[:, 1])
    gaze = np.column_stack(
        [np.sin(tx) * np.cos(ty), np.sin(ty), np.cos(tx) * np.cos(ty)]
    )

    a, b = np.radians(yaw_deg), np.radians(pitch_deg)
    right = np.array([np.cos(a), 0.0, -np.sin(a)])
    up = np.array([np.sin(a) * np.sin(b), np.cos(b), np.cos(a) * np.sin(b)])
    forward_axis = np.cross(right, up)

    # Weak perspective -- the camera is far compared with the eye, so the divide is
    # gentle, but it is what makes the map genuinely quadratic rather than linear.
    depth = 6.0
    raw = np.column_stack([gaze @ right, gaze @ up]) / (depth + gaze @ forward_axis)[:, None]

    r2 = (raw**2).sum(axis=1, keepdims=True)
    return raw * (1.0 + kappa * r2 * 100.0)


# ---------------------------------------------------------------------------
# Constellations, in degrees.
# ---------------------------------------------------------------------------


def scaled(xs, ys) -> np.ndarray:
    """Fractions of the per-eye half-field, per axis, to degrees."""
    return np.array([(x * HALF_H * MARGIN, y * HALF_V * MARGIN) for x, y in zip(xs, ys)])


def grid(n: int, reach: float = 1.0) -> np.ndarray:
    ticks = np.linspace(-reach, reach, n)
    xs, ys = np.meshgrid(ticks, ticks)
    return scaled(xs.ravel(), ys.ravel())


def ring(n: int, radius: float = 1.0, centre: bool = False) -> np.ndarray:
    angles = np.linspace(0, 2 * np.pi, n, endpoint=False)
    xs, ys = list(radius * np.cos(angles)), list(radius * np.sin(angles))
    if centre:
        xs.append(0.0)
        ys.append(0.0)
    return scaled(xs, ys)


def diagonals(reach: float, fraction: float) -> np.ndarray:
    f = fraction * reach
    return scaled([f, -f, f, -f], [f, f, -f, -f])


def augmented(reach: float | None = None, fraction: float = 0.50) -> np.ndarray:
    """The recommended constellation: a 3x3 plus four intermediates, at the setup's
    reach unless told otherwise."""
    reach = SHOWN_REACH if reach is None else reach
    return np.vstack([grid(3, reach=reach), diagonals(reach, fraction)])


# ---------------------------------------------------------------------------
# Fit and evaluate.
# ---------------------------------------------------------------------------


def fit(raw: np.ndarray, degrees: np.ndarray, model: CalibrationModel) -> np.ndarray:
    coefficients, *_ = np.linalg.lstsq(basis(raw, model), degrees, rcond=None)
    return coefficients


def predict(raw: np.ndarray, coefficients: np.ndarray, model: CalibrationModel) -> np.ndarray:
    return basis(raw, model) @ coefficients


def tested_region(step: int = 24) -> np.ndarray:
    """Where a window can actually land: a disc out to `MAX_TESTED_DEG`, clipped
    to the field. Not the panel's corners, which no task reaches."""
    angles = np.linspace(0, 2 * np.pi, 72, endpoint=False)
    rings = []
    for eccentricity in np.linspace(0.5, MAX_TESTED_DEG, step):
        points = np.column_stack(
            [eccentricity * np.cos(angles), eccentricity * np.sin(angles)]
        )
        if FIELD is not None:
            inside = (np.abs(points[:, 0]) <= FIELD[0]) & (np.abs(points[:, 1]) <= FIELD[1])
            points = points[inside]
        rings.append(points)
    return np.vstack(rings)


def observe(
    targets: np.ndarray, optics: dict, per_target: int, rng: np.random.Generator
) -> np.ndarray:
    """The raw vector a block would actually record: `per_target` fixations at each
    target, each offset by the animal's own scatter, averaged."""
    noisy = np.repeat(targets, per_target, axis=0)
    noisy = noisy + rng.normal(0.0, FIXATION_NOISE_DEG, noisy.shape)
    raw = forward(noisy, **optics)
    return raw.reshape(len(targets), per_target, 2).mean(axis=1)


def field_error(
    targets: np.ndarray,
    optics: dict,
    per_target: int,
    rng: np.random.Generator,
    model: CalibrationModel = CalibrationModel.SECOND_ORDER,
    repeats: int = 60,
) -> tuple[float, float]:
    """(P95, RMS) error over the tested region and RMS residual at the targets.

    Both a P95 and an RMS, because they answer different questions and mixing
    them is the available mistake here: a residual is an RMS, so comparing it
    against a P95 manufactures a discrepancy out of the statistic alone."""
    region = tested_region()
    truth_raw = forward(region, **optics)
    p95s, rmss, residuals = [], [], []
    for _ in range(repeats):
        raw = observe(targets, optics, per_target, rng)
        coefficients = fit(raw, targets, model)
        residual = predict(raw, coefficients, model) - targets
        residuals.append(float(np.sqrt((residual**2).sum(axis=1).mean())))
        error = predict(truth_raw, coefficients, model) - region
        distance = np.sqrt((error**2).sum(axis=1))
        p95s.append(float(np.percentile(distance, 95)))
        rmss.append(float(np.sqrt((distance**2).mean())))
    return float(np.mean(p95s)), float(np.mean(rmss)), float(np.mean(residuals))


# ---------------------------------------------------------------------------
# The measurements.
# ---------------------------------------------------------------------------


def section_conditioning() -> None:
    print("## 1. Conditioning, and what it cannot see\n")
    print("Gate: %.2f affine, %.2f second-order.\n"
          % (MIN_CONDITIONING[CalibrationModel.AFFINE],
             MIN_CONDITIONING[CalibrationModel.SECOND_ORDER]))
    candidates = {
        "ring of 8": ring(8),
        "ring of 8 + centre": ring(8, centre=True),
        "3x3, spanning the field": grid(3),
        "3x3, 60% of the field": grid(3, reach=0.6),
        "3x3 @%s + 4 intermediates" % _pct(SHOWN_REACH): augmented(),
    }
    print("| constellation | affine | second-order | verdict |")
    print("|---|---|---|---|")
    for name, targets in candidates.items():
        affine = _conditioning(targets, CalibrationModel.AFFINE)
        second = _conditioning(targets, CalibrationModel.SECOND_ORDER)
        passes = second >= MIN_CONDITIONING[CalibrationModel.SECOND_ORDER]
        print("| %s | %.4f | %.4f | %s |"
              % (name, affine, second, "pass" if passes else "**REFUSED**"))


def section_honesty(rng: np.random.Generator) -> None:
    print("\n## 2. What the reported residual hides\n")
    print("`rms_residual_deg` is the number an operator judges a calibration by, and")
    print("the number that goes in the file `wl-preproc` reads. It is trustworthy")
    print("only when the targets span the region the task will test.\n")
    print("| constellation | residual at targets | true P95 over tested region | understated by |")
    print("|---|---|---|---|")
    for name, targets in {
        "ring of 8 + centre": ring(8, centre=True),
        "3x3, 60% of the field": grid(3, reach=0.6),
        "3x3, spanning the field": grid(3),
        "3x3 @%s + 4 intermediates" % _pct(SHOWN_REACH): augmented(),
    }.items():
        p95, _, residual = field_error(targets, OPTICS["moderate"], 10, rng)
        print("| %s | %.3f | %.3f | %.1fx |" % (name, residual, p95, p95 / residual))


def section_reach(rng: np.random.Generator) -> None:
    print("\n## 3. How far out the targets should reach\n")
    print("P95 error (deg) over the tested region, 3x3 grid, 11 fixations/target.\n")
    reaches = [0.6, 0.7, 0.75, 0.85, 1.0]
    print("| optics | " + " | ".join("%d%%" % (100 * r) for r in reaches) + " | best |")
    print("|---" * (len(reaches) + 2) + "|")
    for label, optics in OPTICS.items():
        values = [field_error(grid(3, reach=r), optics, 11, rng)[0] for r in reaches]
        best = reaches[int(np.argmin(values))]
        print("| %s | " % label + " | ".join("%.3f" % v for v in values)
              + " | **%d%%** |" % (100 * best))


def section_count(rng: np.random.Generator) -> None:
    print("\n## 4. Target count, at equal animal cost\n")
    budget = 130
    print("P95 error (deg) over the tested region; total fixations held at %d.\n" % budget)
    designs = {
        "3x3 @%s (9)" % _pct(SHOWN_REACH): grid(3, reach=SHOWN_REACH),
        "3x3 + intermediates @0.35 (13)": augmented(fraction=0.35),
        "3x3 + intermediates @0.50 (13)": augmented(fraction=0.50),
        "3x3 + intermediates @0.70 (13)": augmented(fraction=0.70),
        "3x3 + intermediates at corners (13)": augmented(fraction=1.00),
        "5x5 @%s (25)" % _pct(SHOWN_REACH): grid(5, reach=SHOWN_REACH),
    }
    print("| design | n | fix/target | " + " | ".join(OPTICS) + " |")
    print("|---" * (len(OPTICS) + 3) + "|")
    for name, targets in designs.items():
        per = max(1, budget // len(targets))
        values = [field_error(targets, o, per, rng)[0] for o in OPTICS.values()]
        print("| %s | %d | %d | " % (name, len(targets), per)
              + " | ".join("%.3f" % v for v in values) + " |")


def section_dropout(rng: np.random.Generator) -> None:
    print("\n## 5. Surviving targets the animal will not work\n")
    print("Percentage of random dropouts that still fit (>= %d points) and still pass"
          % n_terms(CalibrationModel.SECOND_ORDER))
    print("the %.2f gate. **This is the whole case for thirteen points.**\n"
          % MIN_CONDITIONING[CalibrationModel.SECOND_ORDER])
    designs = {
        "3x3 @%s (9)" % _pct(SHOWN_REACH): grid(3, reach=SHOWN_REACH),
        "3x3 + intermediates @0.50 (13)": augmented(fraction=0.50),
        "3x3 + intermediates @0.70 (13)": augmented(fraction=0.70),
    }
    losses = range(0, 6)
    print("| design | " + " | ".join("lose %d" % k for k in losses) + " |")
    print("|---" * (len(list(losses)) + 1) + "|")
    gate = MIN_CONDITIONING[CalibrationModel.SECOND_ORDER]
    for name, targets in designs.items():
        row = []
        for k in losses:
            trials, survived = 2000, 0
            for _ in range(trials):
                kept = targets
                if k:
                    keep = rng.choice(len(targets), len(targets) - k, replace=False)
                    kept = targets[keep]
                if len(kept) < n_terms(CalibrationModel.SECOND_ORDER):
                    continue
                if _conditioning(kept, CalibrationModel.SECOND_ORDER) >= gate:
                    survived += 1
            row.append("%.0f%%" % (100 * survived / trials))
        print("| %s | " % name + " | ".join(row) + " |")


def section_held_out(rng: np.random.Generator) -> None:
    print("\n## 6. Why the intermediates are fit points, not held-out points\n")
    print("Holding four of the thirteen out to estimate error was proposed and then")
    print("measured down. Four points at ten fixations each carry a noise floor of")
    print("about %.2f deg, which is the same size as the error being estimated, so the"
          % (FIXATION_NOISE_DEG / np.sqrt(10)))
    print("estimate cannot resolve it. `spread` is the standard deviation of the")
    print("held-out estimate across repeats of the SAME calibration: a gate whose")
    print("reading moves that much between identical sessions cannot be acted on.\n")
    fit_targets = grid(3, reach=SHOWN_REACH)
    test_targets = diagonals(SHOWN_REACH, 0.50)
    region = tested_region()
    print("| optics | held-out estimate | spread | true RMS | error |")
    print("|---|---|---|---|---|")
    for label, optics in OPTICS.items():
        held, true = [], []
        truth_raw = forward(region, **optics)
        for _ in range(60):
            raw = observe(fit_targets, optics, 10, rng)
            coefficients = fit(raw, fit_targets, CalibrationModel.SECOND_ORDER)
            test_raw = observe(test_targets, optics, 10, rng)
            error = predict(test_raw, coefficients, CalibrationModel.SECOND_ORDER) - test_targets
            held.append(np.sqrt((error**2).sum(axis=1).mean()))
            field = predict(truth_raw, coefficients, CalibrationModel.SECOND_ORDER) - region
            true.append(np.sqrt((field**2).sum(axis=1).mean()))
        h, sd, t = np.mean(held), np.std(held), np.mean(true)
        print("| %s | %.3f | +/-%.3f | %.3f | %+.0f%% |" % (label, h, sd, t, 100 * (h - t) / t))

    print("\nThe estimate is wrong by a similar margin whether the model fits the")
    print("optics or not, so the gap between residual and held-out does not")
    print("discriminate misfit either -- which was the reason to hold them out.")
    print("They do more good inside the fit, where section 5 shows what they buy.\n")


def section_recommended() -> None:
    print("\n## 7. The constellation this recommends\n")
    targets = augmented()
    print("%s: +/-%.2f deg horizontal, +/-%.2f deg vertical.\n" % (EXTENT, HALF_H, HALF_V))
    print("| role | x (deg) | y (deg) | eccentricity |")
    print("|---|---|---|---|")
    rows = [
        ("centre", 0.0, 0.0),
        ("edge, horizontal (x2)", abs(targets[:, 0]).max(), 0.0),
        ("edge, vertical (x2)", 0.0, abs(targets[:, 1]).max()),
        ("corner (x4)", abs(targets[:, 0]).max(), abs(targets[:, 1]).max()),
        ("intermediate (x4)", abs(targets[9:, 0]).max(), abs(targets[9:, 1]).max()),
    ]
    for label, x, y in rows:
        print("| %s | %.2f | %.2f | %.2f |" % (label, x, y, np.hypot(x, y)))


# ---------------------------------------------------------------------------
# P4 loss: a dot past the limit gives no usable reading.
# ---------------------------------------------------------------------------
# The fourth Purkinje image goes behind the iris at some eccentricity. The paper puts
# that at about 10 deg in macaques (Ressmeyer et al. 2026, section 2.2); ours is
# unmeasured (XC-081). So the limit is swept, never asserted, and it varies from hold
# to hold about its mean, because the pupil does.

#: The limits swept, in degrees of eccentricity; `None` is no loss.
P4_LIMITS: tuple[float | None, ...] = (8.0, 9.0, 10.0, 11.0, 12.0, None)

#: The limit the designs are compared at before the sweep: the paper's.
P4_LIMIT_DEG = 10.0

#: How far the limit moves from one hold to the next (a standard deviation). An
#: assumption with no source, swept in section 8.
P4_SCATTER_DEG = 1.0

#: Good holds at each dot (the PI, 2026-12-12).
HOLDS = 5

#: A dot is usable when P4 was tracked on at least this many of its holds. An
#: assumption; section 8 reports the answer at one and at all five.
MIN_TRACKED = 3

#: Simulated calibrations behind each cell of the P4-loss tables.
P4_REPEATS = 1000

#: Where P4 is expected to be seen: errors are scored inside it, and from it to the
#: edge of the tested region, separately.
INSIDE_DEG = 10.0


def axis_dots(radius: float) -> np.ndarray:
    return np.array([(radius, 0.0), (-radius, 0.0), (0.0, radius), (0.0, -radius)])


def diagonal_dots(offset: float) -> np.ndarray:
    return np.array([(sx * offset, sy * offset) for sx in (1, -1) for sy in (1, -1)], dtype=float)


def ring_dots(n: int, radius: float, start_deg: float = 0.0) -> np.ndarray:
    angles = np.radians(start_deg + 360.0 * np.arange(n) / n)
    return np.column_stack([radius * np.cos(angles), radius * np.sin(angles)])


#: The maps tried, best first, as `wl_xcon.calibration.fit_eye` tries them.
LADDER = (CalibrationModel.SECOND_ORDER, CalibrationModel.AFFINE)


@dataclass(frozen=True)
class Runs:
    """Many simulated calibrations of one design: one entry per calibration."""

    usable: np.ndarray
    second: np.ndarray
    affine: np.ndarray
    #: P95 and RMS error, degrees: inside `INSIDE_DEG`, and from there out. NaN where the
    #: calibration produced no map.
    p95_in: np.ndarray
    rms_in: np.ndarray
    p95_out: np.ndarray
    rms_out: np.ndarray


def fit_many(
    raw: np.ndarray, usable: np.ndarray, degrees: np.ndarray, model: CalibrationModel
) -> np.ndarray:
    """`fit`, for a stack of calibrations at once, each on its own usable dots. A row of
    zeros adds nothing to a least-squares fit, so a lost dot is a zeroed row."""
    runs, n, _ = raw.shape
    design = basis(raw.reshape(-1, 2), model).reshape(runs, n, -1) * usable[:, :, None]
    return np.linalg.pinv(design) @ degrees


def p4_runs(
    targets: np.ndarray,
    optics: dict,
    limit: float | None,
    rng: np.random.Generator,
    *,
    holds: int = HOLDS,
    skip: int = 0,
    scatter: float = P4_SCATTER_DEG,
    min_tracked: int = MIN_TRACKED,
    noise: float = FIXATION_NOISE_DEG,
    ladder: tuple[CalibrationModel, ...] = LADDER,
    repeats: int | None = None,
) -> Runs:
    """`repeats` sessions of `targets`, each `holds` times, with P4 lost past `limit`.

    A hold is read when gaze, not the dot, is inside that hold's own limit, so a dot
    near the limit is read on the holds that fell short of it. `skip` dots, chosen at
    random among all those presented, are never worked. The map is the first of `ladder`
    whose count and conditioning (wl-preproc's) the usable dots pass, else none."""
    repeats = P4_REPEATS if repeats is None else repeats
    n = len(targets)
    gaze = targets[None, :, None, :] + rng.normal(0.0, noise, (repeats, n, holds, 2))
    reach = np.inf if limit is None else limit + rng.normal(0.0, scatter, (repeats, n, holds))
    seen = np.hypot(gaze[..., 0], gaze[..., 1]) <= reach
    worked = rng.random((repeats, n)).argsort(axis=1) >= skip
    tracked = seen.sum(axis=2)
    usable = (tracked >= min(min_tracked, holds)) & worked
    readings = forward(gaze.reshape(-1, 2), **optics).reshape(gaze.shape)
    raw = (readings * seen[..., None]).sum(axis=2) / np.maximum(tracked, 1)[..., None]

    passes = {model: np.zeros(repeats, dtype=bool) for model in CalibrationModel}
    verdicts: dict[bytes, dict[CalibrationModel, bool]] = {}
    for i, mask in enumerate(usable):
        verdict = verdicts.get(mask.tobytes())
        if verdict is None:
            verdict = verdicts[mask.tobytes()] = {
                model: bool(
                    mask.sum() >= n_terms(model)
                    and _conditioning(targets[mask], model) >= MIN_CONDITIONING[model]
                )
                for model in CalibrationModel
            }
        for model, passed in verdict.items():
            passes[model][i] = passed

    region = tested_region()
    inside = np.hypot(region[:, 0], region[:, 1]) <= INSIDE_DEG
    truth_raw = forward(region, **optics)
    scores = np.full((4, repeats), np.nan)
    unmapped = np.ones(repeats, dtype=bool)
    for model in ladder:
        chosen = passes[model] & unmapped
        unmapped &= ~chosen
        if not chosen.any():
            continue
        coefficients = fit_many(raw[chosen], usable[chosen], targets, model)
        error = basis(truth_raw, model) @ coefficients - region
        distance = np.hypot(error[..., 0], error[..., 1])
        for row, band in ((0, inside), (2, ~inside)):
            scores[row, chosen] = np.percentile(distance[:, band], 95, axis=1)
            scores[row + 1, chosen] = np.sqrt((distance[:, band] ** 2).mean(axis=1))
    return Runs(
        usable.sum(axis=1),
        passes[CalibrationModel.SECOND_ORDER],
        passes[CalibrationModel.AFFINE],
        *scores,
    )


#: The added dots this record recommends: four on the axes, and two nearer the center, on
#: one diagonal at half the intermediates' offset. Coordinates in degrees.
P4_AXIS_DEG = 7.0


def center_pair() -> np.ndarray:
    """Two dots at half the intermediates' offset, on one diagonal."""
    offset = float(np.abs(augmented()[9:]).max()) / 2
    return np.array([(offset, offset), (-offset, -offset)])


def p4_added(radius: float = P4_AXIS_DEG) -> np.ndarray:
    return np.vstack([axis_dots(radius), center_pair()])


#: The recommended design's name in the tables.
P4_CHOICE = "13 + 6: axes at 7, pair at 2.71"


def p4_designs() -> dict[str, np.ndarray]:
    """The designs compared: direct view's thirteen, the thirteen with dots added inside
    10 deg, and two layouts wholly inside it (corners at 9 deg) for reference."""
    today = augmented()
    half = float(np.abs(today[9:]).max())
    added = {
        "13 + 4: axes at 5.42": axis_dots(half),
        "13 + 4: axes at 8": axis_dots(8.0),
        P4_CHOICE: p4_added(),
        "13 + 6: axes at 8, (±4, 0)": np.vstack([axis_dots(8.0), axis_dots(4.0)[:2]]),
        "13 + 6: hexagon at 8": ring_dots(6, 8.0),
        "13 + 8: axes at 7, 2.71 diagonals": np.vstack([axis_dots(7.0), diagonal_dots(half / 2)]),
        "13 + 8: axes at 8 and 4": np.vstack([axis_dots(8.0), axis_dots(4.0)]),
        "13 + 8: ring of 8 at 8": ring_dots(8, 8.0, start_deg=22.5),
        "13 + 8: 3x3 at ±4": np.vstack([axis_dots(4.0), diagonal_dots(4.0)]),
    }
    corner = 9.0 / math.sqrt(2)
    nine = np.vstack([np.zeros((1, 2)), axis_dots(corner), diagonal_dots(corner)])
    return {
        "today's 13": today,
        **{name: np.vstack([today, dots]) for name, dots in added.items()},
        "9 inside 10 (3x3 at ±6.36)": nine,
        "13 inside 10 (±6.36, ±3.18)": np.vstack([nine, diagonal_dots(corner / 2)]),
    }


@dataclass(frozen=True)
class Summary:
    """One design at one limit: each score averaged over the four optics assumptions, and
    the standard error that the number of repeats leaves in it."""

    mean: dict[str, float]
    error: dict[str, float]
    #: P95 inside `INSIDE_DEG` under each optics assumption, in `OPTICS` order.
    by_optics: tuple[float, ...]


def summarize(targets: np.ndarray, limit: float | None, rng: np.random.Generator, **kw) -> Summary:
    runs = [p4_runs(targets, optics, limit, rng, **kw) for optics in OPTICS.values()]
    mean, error = {}, {}
    for name in ("usable", "second", "affine", "p95_in", "rms_in", "p95_out", "rms_out"):
        means, variances = [], []
        for run in runs:
            values = np.asarray(getattr(run, name), dtype=float)
            values = values[np.isfinite(values)]
            means.append(values.mean() if len(values) else np.nan)
            variances.append(values.var() / len(values) if len(values) else np.nan)
        mean[name] = float(np.mean(means))
        error[name] = float(np.sqrt(np.sum(variances)) / len(runs))
        if name == "p95_in":
            by_optics = tuple(float(value) for value in means)
    return Summary(mean, error, by_optics)


def _share(value: float) -> str:
    return "%.0f%%" % (100 * value)


def _limit(limit: float | None) -> str:
    return "no loss" if limit is None else "%g°" % limit


def _row(*cells: object) -> None:
    print("| " + " | ".join(str(cell) for cell in cells) + " |")


def _head(*cells: object) -> None:
    _row(*cells)
    print("|---" * len(cells) + "|")


def _noise(summaries, name: str = "p95_in") -> None:
    print("\nRepeat noise: the largest standard error of a %s above is %.3f deg."
          % ({"p95_in": "P95", "p95_out": "P95 beyond 10°"}[name],
             max(s.error[name] for s in summaries)))


def loss_designs(designs: dict[str, np.ndarray]) -> None:
    print("## 1. The designs\n")
    print("Conditioning is wl-preproc's own, second-order, gate %.2f: over every dot, and over"
          % MIN_CONDITIONING[CalibrationModel.SECOND_ORDER])
    print("the dots inside 10°. `closest` is the smallest distance between two dots.\n")
    _head("design", "dots", "inside 10°", "holds at %d" % HOLDS, "distinct x, y",
          "closest (deg)", "all dots", "inside 10° only")
    for name, dots in designs.items():
        inner = dots[np.hypot(dots[:, 0], dots[:, 1]) <= INSIDE_DEG]
        apart = np.hypot(*(dots[:, None] - dots[None]).transpose(2, 0, 1))
        score = ("too few dots" if len(inner) < n_terms(CalibrationModel.SECOND_ORDER)
                 else "%.4f" % _conditioning(inner, CalibrationModel.SECOND_ORDER))
        _row(name, len(dots), len(inner), HOLDS * len(dots),
             "%d, %d" % tuple(len(set(np.round(dots[:, k], 6) + 0.0)) for k in (0, 1)),
             "%.2f" % apart[np.triu_indices(len(dots), 1)].min(),
             "%.4f" % _conditioning(dots, CalibrationModel.SECOND_ORDER), score)


def loss_compared(swept: dict) -> None:
    print("\n## 2. With P4 lost past %g°\n" % P4_LIMIT_DEG)
    print("Means over the four optics assumptions. Errors in degrees, for gaze inside 10° and")
    print("for gaze from 10° to %g°. `second-order` and `affine` are how often the usable"
          % MAX_TESTED_DEG)
    print("dots pass that gate; the map scored is the second-order one where it passes, else")
    print("the affine one.\n")
    _head("design", "usable dots", "second-order", "affine", "P95 inside", "RMS inside",
          "P95 10-16°", "RMS 10-16°")
    rows = {name: limits[P4_LIMIT_DEG] for name, limits in swept.items()}
    for name, s in rows.items():
        _row(name, "%.1f" % s.mean["usable"], _share(s.mean["second"]), _share(s.mean["affine"]),
             *("%.3f" % s.mean[k] for k in ("p95_in", "rms_in", "p95_out", "rms_out")))
    _noise(rows.values())
    _noise(rows.values(), "p95_out")

    print("\n## 3. The same, under each optics assumption\n")
    print("P95 error (deg) inside 10°, P4 lost past %g°.\n" % P4_LIMIT_DEG)
    _head("design", *OPTICS)
    for name, s in rows.items():
        _row(name, *("%.3f" % v for v in s.by_optics))


def loss_limits(swept: dict) -> None:
    print("\n## 4. Where P4 is lost\n")
    print("Means over the four optics assumptions, as the limit moves.\n")
    print("How often the usable dots pass the second-order gate:\n")
    _head("design", *(_limit(x) for x in P4_LIMITS))
    for name, limits in swept.items():
        _row(name, *(_share(limits[x].mean["second"]) for x in P4_LIMITS))
    for key, where in (("p95_in", "inside 10°"), ("p95_out", "from 10° to 16°")):
        print("\nP95 error (deg) %s:\n" % where)
        _head("design", *(_limit(x) for x in P4_LIMITS))
        for name, limits in swept.items():
            _row(name, *("%.3f" % limits[x].mean[key] for x in P4_LIMITS))
        _noise([s for limits in swept.values() for s in limits.values()], key)


def loss_skips(designs: dict[str, np.ndarray], rng: np.random.Generator) -> None:
    print("\n## 5. Dots the animal skips, on top of P4 loss\n")
    skips = range(0, 6)
    for limit in (P4_LIMIT_DEG, 9.0):
        print("How often the second-order gate still passes, the skipped dots drawn at random")
        print("from all those presented, P4 lost past %g°:\n" % limit)
        _head("design", *("skip %d" % k for k in skips), "P95 inside, skip 5", "no map, skip 5")
        rows = []
        for name, dots in designs.items():
            row = [summarize(dots, limit, rng, skip=k) for k in skips]
            rows.append(row[-1])
            _row(name, *(_share(s.mean["second"]) for s in row),
                 "%.3f" % row[-1].mean["p95_in"],
                 "%.1f%%" % (100 * (1 - row[-1].mean["affine"])))
        _noise(rows)
        print("A share above carries a standard error of at most %.1f points."
              % (50 / math.sqrt(len(OPTICS) * P4_REPEATS)))
        print()


def loss_radius(rng: np.random.Generator) -> None:
    print("## 6. How far out the added axis dots go\n")
    print("P95 error (deg) inside 10° by limit, then how often the second order passes with P4")
    print("lost past 8°, and past %g° with five dots skipped. Means over the optics.\n"
          % P4_LIMIT_DEG)
    limits = (8.0, 9.0, 10.0, 11.0)
    for title, pair in (("Four added, on the axes", False),
                        ("Six added: the four, and the pair at 2.71", True)):
        print("%s:\n" % title)
        _head("axis dots at", *(_limit(x) for x in limits), "second-order at 8°",
              "at %g°, skip 5" % P4_LIMIT_DEG)
        everything = []
        for radius in (5.42, 6.0, 6.5, 7.0, 7.5, 8.0, 8.5, 9.0):
            dots = np.vstack([augmented(), p4_added(radius) if pair else axis_dots(radius)])
            row = [summarize(dots, x, rng) for x in limits]
            everything += row
            skipped = summarize(dots, P4_LIMIT_DEG, rng, skip=5)
            _row("%g°" % radius, *("%.3f" % s.mean["p95_in"] for s in row),
                 _share(row[0].mean["second"]), _share(skipped.mean["second"]))
        _noise(everything)
        print()


def loss_holds(designs: dict[str, np.ndarray], rng: np.random.Generator) -> None:
    print("## 7. More dots, or more holds\n")
    print("P95 error (deg) inside 10°, P4 lost past %g°, at about the same total of holds. A"
          % P4_LIMIT_DEG)
    print("design with more dots spends more holds at five a dot, so part of what it gains in")
    print("section 2 is only that.\n")
    _head("design", "dots", "holds per dot", "total holds", "P95 inside", "RMS inside")
    rows = []
    for name, holds in (("today's 13", 8), ("13 + 4: axes at 8", 6), (P4_CHOICE, 5),
                        (P4_CHOICE, 6), ("13 + 8: axes at 7, 2.71 diagonals", 5)):
        s = summarize(designs[name], P4_LIMIT_DEG, rng, holds=holds,
                      min_tracked=math.ceil(holds * MIN_TRACKED / HOLDS))
        rows.append(s)
        _row(name, len(designs[name]), holds, holds * len(designs[name]),
             "%.3f" % s.mean["p95_in"], "%.3f" % s.mean["rms_in"])
    _noise(rows)


def loss_assumptions(designs: dict[str, np.ndarray], rng: np.random.Generator) -> None:
    print("\n## 8. The loss model's own assumptions\n")
    print("P4 lost past %g°. `scatter` is how far the limit moves from hold to hold (SD);"
          % P4_LIMIT_DEG)
    print("`tracked` is how many of a dot's %d holds must have kept P4 for it to count. Each"
          % HOLDS)
    print("cell: usable dots, second-order passes, P95 inside 10°.\n")
    cases = [(0.5, 3), (1.0, 3), (2.0, 3), (1.0, 1), (1.0, 5)]
    _head("design", *("scatter %g°, tracked %d" % case for case in cases))
    rows = []
    for name in ("today's 13", "13 + 4: axes at 8", P4_CHOICE,
                 "13 + 8: axes at 7, 2.71 diagonals"):
        row = [summarize(designs[name], P4_LIMIT_DEG, rng, scatter=scatter, min_tracked=tracked)
               for scatter, tracked in cases]
        rows += row
        _row(name, *("%.1f, %s, %.3f" % (s.mean["usable"], _share(s.mean["second"]),
                                        s.mean["p95_in"]) for s in row))
    _noise(rows)


def loss_rungs(designs: dict[str, np.ndarray], rng: np.random.Generator) -> None:
    print("\n## 9. Whether the second order is worth reaching\n")
    print("P95 error (deg) inside 10°, P4 lost past %g°, with the map the session gets today"
          % P4_LIMIT_DEG)
    print("(the second order wherever it passes) and with an affine map from the same dots.")
    print("`scatter` is gaze about the dot from hold to hold (SD, per axis): %.2f° is this"
          % FIXATION_NOISE_DEG)
    print("script's assumption everywhere else.\n")
    _head("design", "scatter", "map", *OPTICS, "mean")
    rows = []
    for name in ("today's 13", P4_CHOICE):
        for noise in (FIXATION_NOISE_DEG, 0.20, 0.10):
            for label, ladder in (("as today", LADDER), ("affine", LADDER[1:])):
                s = summarize(designs[name], P4_LIMIT_DEG, rng, noise=noise, ladder=ladder)
                rows.append(s)
                _row(name, "%.2f°" % noise, label, *("%.3f" % v for v in s.by_optics),
                     "%.3f" % s.mean["p95_in"])
    _noise(rows)


def loss_recommended() -> None:
    print("\n## 10. The layout this recommends\n")
    added = p4_added()
    dots = np.vstack([augmented(), added])
    print("%d dots: today's 13, and %d added inside 10°. %d rewarded holds at %d a dot.\n"
          % (len(dots), len(added), HOLDS * len(dots), HOLDS))
    _head("dot", "x (deg)", "y (deg)", "eccentricity", "")
    for i, (x, y) in enumerate(dots + 0.0, start=1):
        _row(i, "%.2f" % x, "%.2f" % y, "%.2f" % np.hypot(x, y),
             "**added**" if i > len(dots) - len(added) else "today's")


def p4_loss(rng: np.random.Generator) -> None:
    designs = p4_designs()
    print("%d simulated calibrations per design, limit and optics assumption.\n" % P4_REPEATS)
    loss_designs(designs)
    swept = {name: {limit: summarize(dots, limit, rng) for limit in P4_LIMITS}
             for name, dots in designs.items()}
    loss_compared(swept)
    loss_limits(swept)
    loss_skips(designs, rng)
    loss_radius(rng)
    loss_holds(designs, rng)
    loss_assumptions(designs, rng)
    loss_rungs(designs, rng)
    loss_recommended()


# ---------------------------------------------------------------------------
# Choosing the map by the dots left out.
# ---------------------------------------------------------------------------
# The rig's own fit (`calibration.fit_holds`) on simulated blocks: what it chooses, what that
# costs against always taking one kind, and how its score compares with the error it stands for.
# Every angle here is a true one, at the eye.

#: Gaze about the dot from hold to hold (SD, per axis, degrees): unmeasured in our animals.
CHOICE_SCATTERS = (0.10, 0.20, 0.35, 0.50)

#: Good holds per dot: a rerun's one, the least the block stops early at, and the usual five.
CHOICE_HOLDS = (1, 2, 5)

#: Where P4 is lost, in degrees of eccentricity; `None` is no loss.
CHOICE_LIMITS: tuple[float | None, ...] = (8.0, 10.0, 12.0, None)

#: Simulated calibrations behind each case, under each optics assumption.
CHOICE_REPEATS = 500

#: The block's rules for a dot that gives no signal (its design's section 2): set aside after this
#: many lost tries in a row past `LOST_PAST_DEG`, and after `MOST_FAILED` failed tries anywhere.
LOST_IN_A_ROW = 3
LOST_PAST_DEG = 8.0
MOST_FAILED = 10


def presented() -> tuple[tuple[float, float], ...]:
    """Direct view's dots, as the session presents them. The geometry is only asked for its view:
    direct view's own does not exist without the housings, which are unmeasured (`tasks/rig.py`)."""
    class _Direct:
        view = "direct"

    return constellation(_Direct())


def true_angle(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """`geometry.separation_deg`, over arrays of positions in degrees."""
    def direction(p):
        x, y = np.radians(p[..., 0]), np.radians(p[..., 1])
        return np.stack([np.sin(x) * np.cos(y), np.cos(x) * np.sin(y), np.cos(x) * np.cos(y)], -1)

    u, v = direction(np.asarray(a, dtype=float)), direction(np.asarray(b, dtype=float))
    return np.degrees(np.arctan2(np.linalg.norm(np.cross(u, v), axis=-1), (u * v).sum(axis=-1)))


def taken(
    optics: dict,
    limit: float | None,
    scatter: float,
    holds: int,
    rng: np.random.Generator,
    *,
    limit_scatter: float = P4_SCATTER_DEG,
) -> list[DotHold]:
    """One block's good holds. Each dot is tried until it has `holds` of them or is set aside, and
    a try is good when gaze, not the dot, is inside that try's P4 limit."""
    dots = np.array(presented())
    tries = holds + MOST_FAILED
    gaze = dots[:, None, :] + rng.normal(0.0, scatter, (len(dots), tries, 2))
    reach = (np.inf if limit is None else limit) + rng.normal(0.0, limit_scatter, gaze.shape[:2])
    seen = true_angle(gaze, np.zeros(2)) <= reach
    far = true_angle(dots, np.zeros(2)) > LOST_PAST_DEG
    raw = forward(gaze.reshape(-1, 2), **optics).reshape(gaze.shape)
    good = []
    for i, dot in enumerate(presented()):
        got = failed = in_a_row = 0
        for k in range(tries):
            if seen[i, k]:
                good.append(DotHold(dot, (float(raw[i, k, 0]), float(raw[i, k, 1]))))
                got, in_a_row = got + 1, 0
            else:
                failed, in_a_row = failed + 1, in_a_row + 1
            if got == holds or failed == MOST_FAILED or (far[i] and in_a_row == LOST_IN_A_ROW):
                break
    return good


def off(eye_map: EyeMap, positions: np.ndarray, raw: np.ndarray) -> np.ndarray:
    """How far `eye_map` misses true gaze at `positions`, whose raw vectors are `raw`."""
    coefficients = np.column_stack([eye_map.x, eye_map.y])
    return true_angle(predict(raw, coefficients, CalibrationModel(eye_map.model.value)), positions)


def choice_cell(
    name: str, limit: float | None, scatter: float, holds: int
) -> dict[str, np.ndarray]:
    """`CHOICE_REPEATS` blocks of one case, from a seed of its own, so one case can be run again.

    P95 error inside `INSIDE_DEG` for the straight line, the curved map and the one chosen (the
    curved one only where `fit_holds` offers it, else the straight line); whether the curved one was
    chosen; the score; and the chosen map's true mean error, at the dots it was fitted on and over
    gaze inside `INSIDE_DEG`."""
    rng = np.random.default_rng([
        20261212, list(OPTICS).index(name), CHOICE_LIMITS.index(limit),
        CHOICE_SCATTERS.index(scatter), CHOICE_HOLDS.index(holds)])
    optics = OPTICS[name]
    region = tested_region()
    region = region[true_angle(region, np.zeros(2)) <= INSIDE_DEG]
    region_raw = forward(region, **optics)
    rows = []
    for _ in range(CHOICE_REPEATS):
        good = taken(optics, limit, scatter, holds, rng)
        fit = fit_holds(good)
        curved = fit.map.model is Model.SECOND_ORDER
        other = fit if fit.second is None else fit_holds(
            good, kind=Model.AFFINE if curved else Model.SECOND_ORDER)
        inside = off(fit.map, region, region_raw)
        p95 = float(np.percentile(inside, 95))
        p95_other = float(np.percentile(off(other.map, region, region_raw), 95))
        dots = np.array([dot for dot, _ in fit.affine.per_dot])
        rows.append((p95_other if curved else p95, p95 if curved else p95_other, p95, curved,
                     fit.miss_deg, off(fit.map, dots, forward(dots, **optics)).mean(),
                     inside.mean()))
    names = ("affine", "second", "chosen", "curved", "score", "at_dots", "inside")
    return {key: np.array(column, dtype=float) for key, column in zip(names, zip(*rows))}


def choice_exact() -> None:
    print("## 1. With no scatter\n")
    print("One hold a dot, gaze exactly on it. Each score is the mean miss, in degrees, at the dot")
    print("left out; the last column is the map `calibration.fit_holds` uses.\n")
    _head("optics", "dots", "straight line", "curved", "used")
    every = presented()
    inner = [dot for dot in every if true_angle(np.array(dot), np.zeros(2)) <= INSIDE_DEG]
    for name, optics in OPTICS.items():
        for label, dots in (("all 19", every), ("the 11 inside 10°", inner)):
            raw = forward(np.array(dots), **optics)
            fit = fit_holds([DotHold(dot, (float(x), float(y))) for dot, (x, y) in zip(dots, raw)])
            _row(name, label, "%.3f" % fit.affine.miss_deg, "%.3f" % fit.second.miss_deg,
                 "curved" if fit.map.model is Model.SECOND_ORDER else "straight line")


def map_choice() -> None:
    print("%d simulated calibrations per case and optics assumption. `scatter` is gaze about the"
          % CHOICE_REPEATS)
    print("dot from hold to hold (SD, per axis); `holds` is how many good ones each dot was worked")
    print("for. P4's limit varies by %g° (SD) from hold to hold.\n" % P4_SCATTER_DEG)
    choice_exact()

    cases = [(limit, scatter, holds) for limit in CHOICE_LIMITS for scatter in CHOICE_SCATTERS
             for holds in CHOICE_HOLDS]
    cells = {(name, *case): choice_cell(name, *case) for case in cases for name in OPTICS}

    def mean(case, key):
        return float(np.mean([cells[name, *case][key].mean() for name in OPTICS]))

    def error(key):
        return max(float(np.sqrt(sum(cells[name, *case][key].var() for name in OPTICS)
                                 / CHOICE_REPEATS) / len(OPTICS)) for case in cases)

    def label(case):
        return (_limit(case[0]), "%.2f°" % case[1], case[2])

    print("\n## 2. The choice against each map alone\n")
    print("P95 error (deg) for gaze inside 10°, means over the four optics assumptions. `curved` is")
    print("the curved map wherever the dots still carry it with any one gone, else the straight")
    print("line. `lost` is what the choice gives up to the better of the two.\n")
    _head("P4 lost past", "scatter", "holds", "straight line", "curved", "the choice", "lost",
          "curved used")
    for case in cases:
        affine, second, chosen = (mean(case, key) for key in ("affine", "second", "chosen"))
        _row(*label(case), *("%.3f" % v for v in (affine, second, chosen)),
             "%.3f" % (chosen - min(affine, second)), _share(mean(case, "curved")))
    lost = [mean(case, "chosen") - min(mean(case, "affine"), mean(case, "second"))
            for case in cases]
    print("\nOver these %d cases the mean P95 is %.3f deg for the straight line, %.3f for the curved"
          % (len(cases), *(np.mean([mean(case, key) for case in cases])
                           for key in ("affine", "second"))))
    print("map and %.3f for the choice; the choice is at most %.3f deg behind the better of the two."
          % (np.mean([mean(case, "chosen") for case in cases]), max(lost)))
    print("Repeat noise: the largest standard error of a P95 above is %.3f deg."
          % max(error(key) for key in ("affine", "second", "chosen")))

    print("\n## 3. The same, under each optics assumption\n")
    print("P95 error (deg) inside 10°, P4 lost past %g°: straight line / curved / the choice.\n"
          % P4_LIMIT_DEG)
    _head("scatter", "holds", *OPTICS)
    for scatter in CHOICE_SCATTERS:
        for holds in CHOICE_HOLDS:
            _row("%.2f°" % scatter, holds, *(
                " / ".join("%.3f" % cells[name, P4_LIMIT_DEG, scatter, holds][key].mean()
                           for key in ("affine", "second", "chosen")) for name in OPTICS))

    print("\n## 4. The score beside the true error\n")
    print("Degrees, means over the optics, for the map chosen. `the score` is what the screen calls")
    print("\"off by about\". `truly, at its dots` is the map's mean error there with gaze exactly on")
    print("each dot; `truly, inside 10°` is its mean error for gaze anywhere inside 10°. The last")
    print("column is how often the score is the larger of the first two.\n")
    _head("P4 lost past", "scatter", "holds", "the score", "truly, at its dots",
          "truly, inside 10°", "score is higher")
    for case in cases:
        higher = np.mean([(cells[name, *case]["score"] > cells[name, *case]["at_dots"]).mean()
                          for name in OPTICS])
        _row(*label(case), *("%.3f" % mean(case, key) for key in ("score", "at_dots", "inside")),
             _share(higher))
    print("\nRepeat noise: the largest standard error of a figure above is %.3f deg."
          % max(error(key) for key in ("score", "at_dots", "inside")))

    print("\n## 5. What the map is called, and what it is\n")
    print("P4 lost past %g°, over all four optics. Good is a score of 0.5° or less, fair 1° or less."
          % P4_LIMIT_DEG)
    print("The last two columns are shares of all calibrations: called good with a true mean error")
    print("inside 10° over 0.5°, and called fair or poor with one of 0.5° or less.\n")
    _head("scatter", "holds", "good", "fair", "poor", "good, truly over 0.5°",
          "not good, truly within 0.5°")
    for scatter in CHOICE_SCATTERS:
        for holds in CHOICE_HOLDS:
            runs = [cells[name, P4_LIMIT_DEG, scatter, holds] for name in OPTICS]
            score, inside = (np.concatenate([run[key] for run in runs])
                             for key in ("score", "inside"))
            good = score <= 0.5
            _row("%.2f°" % scatter, holds, *("%.1f%%" % (100 * share.mean()) for share in (
                good, (score > 0.5) & (score <= 1.0), score > 1.0,
                good & (inside > 0.5), ~good & (inside <= 0.5))))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--setup", choices=sorted(SETUPS), default="2026-09-05")
    setup = use(parser.parse_args(argv).setup)
    rng = np.random.default_rng(20260905)
    print("# Calibration constellation: measurements\n")
    print("Generated by `tools/calibration_design.py`. Do not edit the numbers by hand.\n")
    if setup.p4_loss:
        p4_loss(rng)
        return
    if setup.map_choice:
        map_choice()
        return
    section_conditioning()
    section_honesty(rng)
    section_reach(rng)
    section_count(rng)
    section_dropout(rng)
    section_held_out(rng)
    section_recommended()


if __name__ == "__main__":
    main()
