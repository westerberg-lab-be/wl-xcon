"""Gaze calibration: the raw Purkinje vector to degrees, per eye.

**The model is not ours.** `wl-preproc/wl_preproc/eye/calibration.py` fixed it before
this file existed -- `AFFINE` is `[1, dx, dy]`, `SECOND_ORDER` is
`[1, dx, dy, dx², dy², dx·dy]`, taken from OpenIrisDPI's own tutorial notebook -- and
`wl_preproc/eye/xcon.py` fixed the file we write it into. We supply the
*procedure*: which targets to present, how to refuse a constellation that cannot
carry the model, and how to serialise the result. Read their source before changing
anything here; their README does not describe it (CLAUDE.md, trap 1).

**We do not import theirs.** `wl-preproc` pulls DataJoint, Kilosort and SpikeInterface
behind it, none of which belongs on a task PC -- the same reasoning `tests/conftest.py`
records for the event codec. So `basis` and `conditioning` are reimplemented here and
`tests/test_calibration.py` proves them equal to theirs, function by function, over
random constellations. What we never write is a *reader*: reading the file back is
their side of the contract and a second reader would be a second definition.

**Fitting allocates; applying does not.** `fit_eye` runs at a block boundary and uses
numpy freely. A map is applied to every gaze sample inside the trial loop
(`Mapping.degrees_of`, once a frame for each eye), so each axis is its polynomial on plain
floats (`_polynomial`), with no array, nothing built but the `(x, y)` pair returned, and no
branch on model beyond a stored length (CLAUDE.md, hot-path discipline; XC-414).

**Three refusals, and the order matters.** Point count is checked *before*
conditioning, because conditioning is structurally blind to under-determination:
their `fit_map` docstring records four spread targets against a six-term basis
scoring a healthy 0.2787 while the design is 4x6 and two dimensions are simply
missing. Conditioning is checked before the fit, so a degenerate constellation is a
named finding rather than a singular matrix. And extent is reported after both,
because it is the one thing conditioning *cannot* see -- being scale-invariant by
design -- and it is the difference between a calibration that is honest about its own
error and one that understates it. See
`docs/measurements/dev-machine/2026-09-05-calibration-constellation.md`.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, NoReturn

import numpy as np

from wl_xcon.findings import Finding
from wl_xcon.geometry import Geometry, separation_deg

if TYPE_CHECKING:  # pragma: no cover - import cycle avoided at runtime
    from wl_xcon.scheduler import Condition as SchedulerCondition

#: What `raw_definition` must say in the file. Their reader refuses any other value
#: rather than silently misapplying coefficients fit against a different feature --
#: `CR1`/`CR4` are ohDPI's names for the Purkinje images `eye.EyeReading.dpi`
#: subtracts as P1 and P4. Same signal, their spelling, because it is their field.
RAW_DEFINITION = "CR1 - CR4"


class Model(StrEnum):
    """Mirrors `wl_preproc.eye.calibration.CalibrationModel`. The *values* are the
    contract -- they are written into the file and validated against their enum --
    so a test asserts these strings equal theirs rather than trusting the spelling.
    """

    AFFINE = "affine"
    SECOND_ORDER = "second_order"


def n_terms(model: Model) -> int:
    """How many coefficients `model` has per axis."""
    return 6 if model is Model.SECOND_ORDER else 3


#: Theirs, mirrored, and asserted equal in the contract tests. Per model because a
#: threshold measured against a three-point affine means something different on a
#: six-term basis.
MIN_CONDITIONING: dict[Model, float] = {
    Model.AFFINE: 0.05,
    Model.SECOND_ORDER: 0.10,
}


def basis_row(dx: float, dy: float, model: Model) -> tuple[float, ...]:
    """One row of the design matrix, in the column order the file is written in.

    Their `basis()` builds this for a whole array; this is the single-row form the
    hot path needs and the fit reuses, so there is one statement of the column order
    rather than two that can disagree.
    """
    if model is Model.SECOND_ORDER:
        return (1.0, dx, dy, dx * dx, dy * dy, dx * dy)
    return (1.0, dx, dy)


def conditioning(targets: tuple[tuple[float, float], ...], model: Model) -> float:
    """How well a constellation constrains `model`: smallest over largest singular
    value of its mean-centred, column-normalised basis expansion.

    A faithful reimplementation of their `_conditioning`, including the three
    properties their docstring calls load-bearing. **Centring is not optional**: far
    from the origin `t²` is approximately `c² + 2ct`, so the square columns become
    near-linear combinations of the constant and linear ones and an ordinary
    constellation reads as degenerate for no reason but where the screen origin sits.
    **Normalisation is not optional either**: the raw columns run 1, ~100, ~10,000
    and units would otherwise dominate the measure entirely.

    Called on the TARGET positions, never the raw signal. A well-spread raw cloud
    from a single target location is noise, not information, and scores well while
    least squares returns coefficients mapping every sample in the session onto one
    point.
    """
    points = np.asarray(targets, dtype=float)
    centred = points - points.mean(axis=0)
    design = np.array([basis_row(dx, dy, model) for dx, dy in centred], dtype=float)
    norms = np.linalg.norm(design, axis=0)
    norms[norms == 0] = 1.0
    singular = np.linalg.svd(design / norms, compute_uv=False)
    return 0.0 if singular[0] <= 0 else float(singular[-1] / singular[0])


@dataclass(frozen=True, slots=True)
class Fixation:
    """One target's worth of gaze: the raw vector the animal held while that target
    was on screen, already averaged over the fixations it gave to it.

    Averaging happens before this type, in the calibration block, because how many
    fixations a target got and which were accepted is the block's business. What
    reaches the fit is one pairing per target.
    """

    #: `eye.EyeReading.dpi()` -- P1 minus P4, in camera pixels.
    raw: tuple[float, float]
    #: Where the target was, in degrees, cyclopean.
    target: tuple[float, float]


@dataclass(frozen=True, slots=True)
class EyeMap:
    """One eye's map, and how it was fit.

    `conditioning` and `rms_residual_deg` describe *this* fit and are written into
    the file. Their reader validates and then discards both, deliberately -- their
    `CalibrationMap` reserves those columns for maps THEY fit and will not
    misreport ours into them. They are still worth writing: they are what an
    operator judges a calibration by.
    """

    model: Model
    #: In `basis_row` column order. Written to the file in this order, because their
    #: reader does no re-ordering -- it defines the wire format and we write to it.
    x: tuple[float, ...]
    y: tuple[float, ...]
    conditioning: float
    rms_residual_deg: float
    n_points: int

    def __post_init__(self) -> None:
        expected = n_terms(self.model)
        if len(self.x) != expected or len(self.y) != expected:
            raise ValueError(
                f"{self.model.value} takes {expected} coefficients per axis, "
                f"got {len(self.x)} for x and {len(self.y)} for y"
            )

    def degrees(self, raw: tuple[float, float]) -> tuple[float, float]:
        """Raw Purkinje vector to degrees: each axis's polynomial (`_polynomial`), no allocation
        beyond the returned tuple, no numpy, no per-sample branch on the model. The trial loop
        reaches the map through `Mapping.degrees_of`, which adds the offset."""
        dx, dy = raw
        return (_polynomial(self.x, dx, dy), _polynomial(self.y, dx, dy))


def _polynomial(c: "tuple[float, ...]", dx: float, dy: float) -> float:
    """One axis of a map at the raw vector `(dx, dy)`: its coefficients `c` against `basis_row`'s
    terms, in that column order, on plain floats -- `[1, dx, dy]`, or `[1, dx, dy, dx², dy², dx·dy]`
    when there are six. **On the trial loop's path**, so it builds nothing, the terms included
    (XC-414: the six were a tuple)."""
    if len(c) == 6:
        return (c[0] + c[1] * dx + c[2] * dy
                + c[3] * (dx * dx) + c[4] * (dy * dy) + c[5] * (dx * dy))
    return c[0] + c[1] * dx + c[2] * dy


def fit_eye(
    fixations: tuple[Fixation, ...],
    tested_eccentricity_deg: float | None = None,
) -> tuple[EyeMap | None, list[Finding]]:
    """One eye's map, or `None` and the reason.

    Reaches for `SECOND_ORDER` and falls back to `AFFINE`, because which rung a
    session reaches is decided by the constellation the animal actually worked, not
    by what was presented. A fallback is reported (non-blocking) rather than
    silently taken: it roughly doubles the error, and an operator who does not know
    it happened cannot decide to recalibrate.
    """
    findings: list[Finding] = []
    targets = tuple(f.target for f in fixations)

    # Count first. Conditioning cannot see under-determination -- four spread
    # targets on a six-term basis score a healthy 0.2787 against a 4x6 design.
    if len(fixations) < n_terms(Model.AFFINE):
        findings.append(
            Finding(
                "too-few-targets",
                f"{len(fixations)} target(s) worked; even an affine map needs "
                f"{n_terms(Model.AFFINE)}. No map is produced for this eye",
            )
        )
        return None, findings

    model = None
    for candidate in (Model.SECOND_ORDER, Model.AFFINE):
        if len(fixations) < n_terms(candidate):
            continue
        score = conditioning(targets, candidate)
        if score >= MIN_CONDITIONING[candidate]:
            model = candidate
            break

    if model is None:
        second = conditioning(targets, Model.SECOND_ORDER)
        affine = conditioning(targets, Model.AFFINE)
        findings.append(
            Finding(
                "degenerate-constellation",
                f"{len(fixations)} targets condition the second-order basis at "
                f"{second:.4f} and the affine basis at {affine:.4f}, against minima "
                f"of {MIN_CONDITIONING[Model.SECOND_ORDER]:.2f} and "
                f"{MIN_CONDITIONING[Model.AFFINE]:.2f}. Targets on a line carry "
                f"neither basis; targets on a circle carry the affine one and never "
                f"the quadratic, since dx²+dy²=r² collapses the constant and both "
                f"square columns together",
            )
        )
        return None, findings

    if model is Model.AFFINE:
        findings.append(
            Finding(
                "affine-fallback",
                f"{len(fixations)} targets reached only the affine rung; the "
                f"second-order basis conditioned at "
                f"{conditioning(targets, Model.SECOND_ORDER):.4f} against a "
                f"{MIN_CONDITIONING[Model.SECOND_ORDER]:.2f} minimum",
                blocking=False,
            )
        )

    raw = np.array([f.raw for f in fixations], dtype=float)
    degrees = np.array([f.target for f in fixations], dtype=float)
    with np.errstate(over="ignore", invalid="ignore"):
        design = np.array([basis_row(dx, dy, model) for dx, dy in raw], dtype=float)
    # **A held reading too large for the basis is no map, and says so** (the review of 498460d and
    # d932cb3, its M3): the second-order basis squares the raw vector, which passes a float's
    # range from about 1.3e154, and the least-squares fit then raised `LinAlgError`, LAPACK
    # complaining on stderr. Judged before the fit: a blocking finding, this eye unmapped, the
    # other fitted as ever.
    if not np.isfinite(design).all():
        worst = raw[~np.isfinite(design).all(axis=1)][0]
        findings.append(Finding(
            "unusable-reading",
            f"a held reading of ({worst[0]:.3g}, {worst[1]:.3g}) in the eye's raw units is too "
            f"large for the {model.name.lower().replace('_', '-')} basis, whose terms pass a "
            f"float's range; no map is produced for this eye",
        ))
        return None, findings
    coefficients, *_ = np.linalg.lstsq(design, degrees, rcond=None)

    residual = design @ coefficients - degrees
    rms = float(np.sqrt((residual**2).sum(axis=1).mean()))

    # How far out the targets reach: each one's true visual angle from straight ahead (the PI,
    # 2026-10-19), as far as a window there holds gaze (`gaze.Tracked.in_window`).
    outer = max(separation_deg(0.0, 0.0, x, y) for x, y in targets)
    if tested_eccentricity_deg is not None and outer < tested_eccentricity_deg:
        findings.append(
            Finding(
                "constellation-inside-tested-region",
                f"targets reach {outer:.2f} deg but windows can land out to "
                f"{tested_eccentricity_deg:.2f} deg, so gaze beyond {outer:.2f} deg "
                f"is extrapolated and the {rms:.3f} deg residual understates the "
                f"error there. Conditioning cannot see this -- it is scale-invariant "
                f"by construction, and scores a shrunken grid exactly as it scores "
                f"one that spans the field",
                blocking=False,
            )
        )

    return (
        EyeMap(
            model=model,
            x=tuple(float(v) for v in coefficients[:, 0]),
            y=tuple(float(v) for v in coefficients[:, 1]),
            conditioning=conditioning(targets, model),
            rms_residual_deg=rms,
            n_points=len(fixations),
        ),
        findings,
    )


def _yaml_float(value: float) -> str:
    """A float in a form YAML 1.1 reads back as a float.

    **Verified against PyYAML, which is what their reader uses:**
    `yaml.safe_load("a: 1e-17")` returns the *string* `'1e-17'`, because YAML 1.1's
    float pattern requires a decimal point before the exponent. A quadratic
    coefficient small enough to render that way is entirely ordinary, so emitting
    `repr()` directly would put a string where their `list[float]` expects a number
    and lean on pydantic's coercion to rescue it. This inserts the point instead.
    """
    if not math.isfinite(value):
        raise ValueError(
            f"{value!r} cannot be written to a calibration file; their reader takes "
            f"float and a non-finite coefficient is a failed fit, not a map"
        )
    text = repr(float(value))
    if "e" in text and "." not in text:
        mantissa, exponent = text.split("e")
        text = f"{mantissa}.0e{exponent}"
    elif "e" not in text and "." not in text:
        text = f"{text}.0"
    return text


@dataclass(frozen=True, slots=True)
class GazeCalibration:
    """A session's map, in the shape `wl_preproc.eye.xcon` reads.

    `targets` is file-wide and `left`/`right` are independent, matching their reader
    exactly: one constellation was presented, and whether it produced a usable fit
    for one eye or both is a separate fact per eye. A session with a good left and a
    tracking failure on the right is an ordinary outcome, not a broken file.
    """

    mapping_version: int
    #: The constellation presented, in degrees -- not the subset either eye worked.
    targets: tuple[tuple[float, float], ...]
    left: EyeMap | None = None
    right: EyeMap | None = None

    def to_yaml(self) -> str:
        """The file. Written by hand rather than through a YAML library, for the
        reason `encode.py` gives about the codec: the schema is theirs, fixed, and
        tiny, and the round-trip test runs against their real reader. What that buys
        is one fewer dependency on a task PC. What it costs is that every field name
        below must match `_ExpcontrollerCalibration`, which forbids extras at both
        levels -- so an invented field is a declined file, and the contract test is
        what stops that reaching a session."""
        lines = [
            f"mapping_version: {self.mapping_version}",
            f'raw_definition: "{RAW_DEFINITION}"',
            "targets:",
        ]
        lines += [
            f"- [{_yaml_float(x)}, {_yaml_float(y)}]" for x, y in self.targets
        ]
        for name, eye in (("left", self.left), ("right", self.right)):
            if eye is None:
                continue
            lines += [
                f"{name}:",
                f"  model: {eye.model.value}",
                "  coefficients:",
                "    x: [" + ", ".join(_yaml_float(v) for v in eye.x) + "]",
                "    y: [" + ", ".join(_yaml_float(v) for v in eye.y) + "]",
                f"  conditioning: {_yaml_float(eye.conditioning)}",
                f"  rms_residual_deg: {_yaml_float(eye.rms_residual_deg)}",
            ]
        return "\n".join(lines) + "\n"


#: Direct view's calibration region, ±15° × ±15° (direct-view spec §6): the PI's
#: stimulus range, "out to about 15°" (2026-09-27), inside the ±19.1° vertical field.
#: The whole field would put targets far beyond both the stimuli and P4's reach.
DIRECT_REGION_DEG = 15.0

#: Fractions of each setup's calibration region (`region`), inside `MARGIN`. Measured
#: per setup, not chosen (direct-view spec §6): see the two 2026-09-28 records under
#: `docs/measurements/dev-machine/`. **Both are close calls**: each reach won under
#: three of four optics assumptions and lost the fourth by 0.001°. A single `REACH` of
#: 0.75 was measured on the 31.5-inch stereoscope (the 2026-09-05 record, which stands
#: as written). `INTERMEDIATE` at 0.5 beat 0.35, 0.7 and 1.0 on dropout survival and
#: conditioning there, and still does in both setups, at accuracy within 0.01° of the
#: best.
MARGIN = 0.85
REACH: dict[str, float] = {"direct": 0.85, "stereoscope": 1.0}
INTERMEDIATE = 0.50


def region(geometry: Geometry) -> tuple[float, float]:
    """The half-extents, in degrees, that `geometry`'s constellation is placed over.

    **Per setup** (direct-view spec §6): ±15° × ±15° in direct view, where the stimuli
    go, and the mask in the stereoscope -- which is the field `geometry` already reports.
    """
    if geometry.view == "direct":
        return (DIRECT_REGION_DEG, DIRECT_REGION_DEG)
    return (geometry.half_field_h_deg, geometry.half_field_v_deg)


def constellation(
    geometry: Geometry,
    reach: float | None = None,
    intermediate: float = INTERMEDIATE,
    margin: float = MARGIN,
) -> tuple[tuple[float, float], ...]:
    """The thirteen targets the calibration block presents, in degrees.

    A 3x3 grid plus four intermediates on the diagonals, scaled to each axis of the
    setup's calibration region separately (`region`), at that setup's `REACH` unless
    `reach` is given. The rig's two regions are square; the bare optics' field is
    **taller than it is wide**, because splitting the panel halves each eye's width
    and keeps its full height, which is why the axes stay separate.

    **Thirteen rather than nine buys survival, not accuracy.** At equal animal cost
    the two are indistinguishable. Nine points fitting six parameters has three to
    spare: lose four targets and the second-order fit is not ill-conditioned, it is
    impossible, and the session drops to affine. Thirteen survive losing five 95% of
    the time.

    **Never a ring.** Points on a circle satisfy dx²+dy²=r² exactly, so a ring of
    eight scores 0.0000 on the quadratic basis however many points it has. A ring
    plus a centre is worse than it looks rather than degenerate -- it passes the gate
    at 0.1697 while leaving the radial term resting on a single contrast.
    """
    extent_h, extent_v = region(geometry)
    half_h = extent_h * margin
    half_v = extent_v * margin
    reach = REACH[geometry.view] if reach is None else reach
    outer_x, outer_y = reach * half_h, reach * half_v
    inner_x, inner_y = intermediate * outer_x, intermediate * outer_y

    targets = [
        (sx * outer_x, sy * outer_y)
        for sx in (-1.0, 0.0, 1.0)
        for sy in (-1.0, 0.0, 1.0)
    ]
    targets += [
        (sx * inner_x, sy * inner_y) for sx in (-1.0, 1.0) for sy in (-1.0, 1.0)
    ]
    return tuple(targets)


# ---------------------------------------------------------------------------
# The map as it exists during a session
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Mapping:
    """The map in force, at one version.

    S5 §6: recentering, drift correction, the calibration button and mid-session
    recalibration are **four faces of one thing** -- the map changes during a
    session -- so they are one versioned object rather than four mechanisms. Every
    trial cites `version`, which is what makes an offline reconstruction able to say
    which map was in force when a window was scored.

    **The offset is stored beside the coefficients, never folded into them.** An
    additive offset could be absorbed into each constant term exactly, and
    `as_calibration` does precisely that when writing the file, because their schema
    has nowhere else to put it. Keeping the two apart *here* is what makes a
    correction reversible offline, which S5 §6 requires: a folded constant is
    indistinguishable from a fit that happened to land there, and a silent
    correction is indistinguishable from an artifact.
    """

    version: int
    #: The constellation the fit was made against. File-wide in their schema.
    targets: tuple[tuple[float, float], ...]
    left: EyeMap | None = None
    right: EyeMap | None = None
    #: Recentering, in degrees, added after the polynomial. Per eye, because the
    #: animal settles in the chair once and each eye's optics differ.
    offsets: tuple[tuple[float, float], tuple[float, float]] = ((0.0, 0.0), (0.0, 0.0))
    #: Why this version exists. Read by a human reconstructing a session.
    why: str = "fitted"

    def _for(self, which: str) -> tuple[EyeMap | None, tuple[float, float]]:
        if which == "left":
            return self.left, self.offsets[0]
        if which == "right":
            return self.right, self.offsets[1]
        _not_an_eye(which)

    def degrees(self, which: str, raw: tuple[float, float]) -> tuple[float, float] | None:
        """Raw Purkinje vector to degrees for one eye, or `None` if that eye has no
        map -- before the vector is read, as it always was: `degrees_of`, with the vector as a
        pair."""
        eye_map, (_, _) = self._for(which)
        if eye_map is None:
            return None
        dx, dy = raw
        return self.degrees_of(which, dx, dy)

    def degrees_of(self, which: str, dx: float, dy: float) -> tuple[float, float] | None:
        """The raw Purkinje vector `(dx, dy)` to degrees for one eye, or `None` if that eye has no
        map: its map's polynomial on each axis (`_polynomial`), then its offset. **On the trial
        loop's path**, once a frame for each eye (`gaze.Tracked.gaze`), so the vector arrives as
        its two numbers and the one thing built is the `(x, y)` returned (XC-414): until then the
        vector, the map with its offset, and the map's own pair were three tuples more."""
        if which == "left":
            eye_map = self.left
            ox, oy = self.offsets[0]
        elif which == "right":
            eye_map = self.right
            ox, oy = self.offsets[1]
        else:
            _not_an_eye(which)
        if eye_map is None:
            return None
        return (_polynomial(eye_map.x, dx, dy) + ox, _polynomial(eye_map.y, dx, dy) + oy)

    def as_calibration(self) -> GazeCalibration:
        """The file, with offsets folded into the constant terms.

        Exact for an additive offset -- `(c0 + o) + c1·dx + ...` is the corrected
        map term for term -- and necessary because their schema forbids fields it
        does not declare, so there is nowhere to write an offset separately. What
        is lost in the file is *that a recentering happened*; that survives in this
        session's `MappingLog`, which is where a reconstruction looks anyway.
        """
        folded = []
        for which in ("left", "right"):
            eye_map, (ox, oy) = self._for(which)
            if eye_map is None:
                folded.append(None)
                continue
            folded.append(
                EyeMap(
                    model=eye_map.model,
                    x=(eye_map.x[0] + ox,) + tuple(eye_map.x[1:]),
                    y=(eye_map.y[0] + oy,) + tuple(eye_map.y[1:]),
                    conditioning=eye_map.conditioning,
                    rms_residual_deg=eye_map.rms_residual_deg,
                    n_points=eye_map.n_points,
                )
            )
        return GazeCalibration(
            mapping_version=self.version,
            targets=self.targets,
            left=folded[0],
            right=folded[1],
        )


def _not_an_eye(which: str) -> NoReturn:
    """`Mapping`'s refusal of a name that is no eye, its message built as it is raised."""
    raise ValueError(f"{which!r} is not an eye; expected 'left' or 'right'")


@dataclass(frozen=True, slots=True)
class Change:
    """One entry in the change log: which version, why, and when."""

    version: int
    why: str
    at: float


class MappingLog:
    """A session's mapping history. Session-scoped, versioned, appended to.

    Nothing here mutates a `Mapping`; a change produces a new version and keeps the
    old one, so "which map was in force at trial 412" is answerable after the fact
    rather than only during. Version 0 exists from the start and maps nothing --
    **a session before its calibration block has no map, and a trial loop asking it
    for degrees gets `None` rather than zeros.** A tracker reporting (0, 0) puts
    gaze exactly on the fixation point and scores a hold against an empty chair,
    which is the same defect `eye.Tracker.state` refuses at the other end.
    """

    def __init__(self, targets: tuple[tuple[float, float], ...] = ()) -> None:
        self._versions: list[Mapping] = [Mapping(version=0, targets=targets, why="no map yet")]
        self._log: list[Change] = []

    @property
    def current(self) -> Mapping:
        return self._versions[-1]

    @property
    def version(self) -> int:
        """What a trial cites."""
        return self.current.version

    @property
    def changes(self) -> tuple[Change, ...]:
        return tuple(self._log)

    def at_version(self, version: int) -> Mapping | None:
        """The map that was in force at `version`, for offline reconstruction."""
        for mapping in self._versions:
            if mapping.version == version:
                return mapping
        return None

    def install(
        self,
        at: float,
        targets: tuple[tuple[float, float], ...],
        left: EyeMap | None = None,
        right: EyeMap | None = None,
        why: str = "fitted",
    ) -> Mapping:
        """A newly fit map. Offsets reset: a recentering describes a chair position
        under the *previous* fit, and carrying it across a refit would apply a
        correction twice."""
        mapping = Mapping(
            version=self.current.version + 1,
            targets=targets,
            left=left,
            right=right,
            why=why,
        )
        self._versions.append(mapping)
        self._log.append(Change(mapping.version, why, at))
        return mapping

    def recenter(
        self,
        at: float,
        left: tuple[float, float] = (0.0, 0.0),
        right: tuple[float, float] = (0.0, 0.0),
        why: str = "recentered",
    ) -> Mapping:
        """A single-point offset on the existing map -- the cheap operation an
        experimenter runs when the animal has settled differently in the chair.

        Offsets **replace** rather than accumulate. Two recenterings in a session
        are two statements about where the animal is now, not a running total; the
        second measured the residual error of the map as originally fit, having been
        made against the corrected gaze the first one produced.
        """
        previous = self.current
        if previous.left is None and previous.right is None:
            raise ValueError(
                "there is no map to recenter; recentering is an offset on an "
                "existing fit, not a substitute for one"
            )
        mapping = Mapping(
            version=previous.version + 1,
            targets=previous.targets,
            left=previous.left,
            right=previous.right,
            offsets=(left, right),
            why=why,
        )
        self._versions.append(mapping)
        self._log.append(Change(mapping.version, why, at))
        return mapping


# ---------------------------------------------------------------------------
# Gathering what the fit consumes
# ---------------------------------------------------------------------------


class Collector:
    """Held fixations into the pairs `fit_eye` consumes, per eye.

    **Only trials the task paid for.** `accept` is called for a target the
    calibration trial scored `CORRECT`; a fixation the task would not reward is not
    one to calibrate against, and letting a `FIXATION_BREAK` contribute its samples
    would put the moment the animal looked away into the map.

    **No validity rule is invented here.** `eye.parse` judges each eye of each
    sample; this averages an eye's valid readings, and declines the target for an eye
    that has too few of them. A lost eye's images are no numbers, and one averaged in
    would take that eye's whole fit with it.
    """

    def __init__(self, minimum_samples: int = 1) -> None:
        self._minimum = minimum_samples
        self._raw: dict[str, dict[tuple[float, float], list[tuple[float, float]]]] = {
            "left": {},
            "right": {},
        }

    def accept(self, target: tuple[float, float], samples) -> bool:
        """One target's worth of held gaze, each eye on its own. `False` if neither took it."""
        samples = tuple(samples)
        taken = False
        for which in ("left", "right"):
            eyes = [getattr(sample, which) for sample in samples]
            readings = [eye.dpi() for eye in eyes if eye.valid]
            if len(readings) < max(1, self._minimum):
                continue
            taken = True
            mean = (
                sum(r[0] for r in readings) / len(readings),
                sum(r[1] for r in readings) / len(readings),
            )
            self._raw[which].setdefault(target, []).append(mean)
        return taken

    def fixations(self, which: str) -> tuple[Fixation, ...]:
        """One pairing per target, averaged over however many times it was worked.

        A target the scheduler presented twice contributes once, because `fit_eye`
        weights by target and a repeated target would otherwise pull the fit toward
        wherever the animal happened to be asked twice.
        """
        if which not in self._raw:
            raise ValueError(f"{which!r} is not an eye; expected 'left' or 'right'")
        out = []
        for target, means in self._raw[which].items():
            out.append(
                Fixation(
                    raw=(
                        sum(m[0] for m in means) / len(means),
                        sum(m[1] for m in means) / len(means),
                    ),
                    target=target,
                )
            )
        return tuple(out)

    def fit(
        self, tested_eccentricity_deg: float | None = None
    ) -> tuple[EyeMap | None, EyeMap | None, list[Finding]]:
        """Both eyes, independently, with each eye's findings tagged by eye.

        Independent because a session whose right eye tracked badly and whose left
        tracked well is an ordinary outcome, and gating both on the worse one throws
        away a usable map. Their reader takes the file that way for the same reason.
        """
        maps: list[EyeMap | None] = []
        findings: list[Finding] = []
        for which in ("left", "right"):
            eye_map, eye_findings = fit_eye(
                self.fixations(which), tested_eccentricity_deg=tested_eccentricity_deg
            )
            maps.append(eye_map)
            # Tagged by eye, every other field kept (the engine B final review): rebuilt from
            # three of them, a warning lost the kinds it is accepted in.
            findings.extend(
                dataclasses.replace(f, code=f"{f.code}:{which}") for f in eye_findings
            )
        return maps[0], maps[1], findings


def conditions(
    geometry: Geometry,
    *,
    window_deg: float,
    hold_s: float,
    acquisition_s: float,
    luminance_cd_m2: float,
    repeats: int = 1,
    targets: tuple[tuple[float, float], ...] | None = None,
) -> list["SchedulerCondition"]:
    """The constellation as a scheduler block's conditions -- one per target.

    Presenting the thirteen targets is then the ordinary business of a block: the
    scheduler shuffles them, counts what each is owed, and an animal that refuses one
    simply leaves that condition short. Nothing about calibration needs a bespoke
    sequencer, which is the same finding as `tasks/calibration.py` being expressible
    in the ordinary task vocabulary.

    `luminance_cd_m2` is the target's luminance, cd/m² (`tasks/calibration.py`'s
    `target_luminance`), and `acquisition_s` the time allowed to acquire it, s (its
    `fix_acquisition`).

    `repeats` is the target count per condition, not a number of fixations: more
    presentations of the same target is how a block buys down fixation noise, and the
    measurement puts the knee at about ten (`docs/measurements/dev-machine/`).
    **`Collector` averages repeats of a target into one pairing**, because `fit_eye`
    weights by target and a target worked twice would otherwise pull the fit.
    """
    from wl_xcon.scheduler import Condition as SchedulerCondition

    chosen = constellation(geometry) if targets is None else targets
    return [
        SchedulerCondition(
            name=f"target_{index:02d}",
            values={
                "target_x": x,
                "target_y": y,
                "cal_window": window_deg,
                "cal_hold": hold_s,
                "fix_acquisition": acquisition_s,
                "target_luminance": luminance_cd_m2,
            },
            target=repeats,
        )
        for index, (x, y) in enumerate(chosen)
    ]
