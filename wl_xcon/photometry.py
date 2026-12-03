"""Colour as a physical claim, checked against a measured display.

**RGB is not a colour.** It is a triple of instructions to one particular panel,
so the same task file is a different stimulus on every monitor, and a methods
section quoting it describes nothing reproducible. Everything here is specified in
a device-independent space and converted, at load, against a calibration somebody
measured with a photometer.

The word that forces this is *isoluminant*. It is the control condition of most
chromatic experiments, it is a claim about photometry, and an unmeasured claim of
isoluminance is usually false -- so a cone color (`DKL`, `ConeContrast`) is stated in
the lab's one observer, the CIE 2006 10° (`cones.CIE2006_10`), and converts to light
through the calibration: a measured one's primaries' spectra, or the standard's CIE
matrix. A measured record without spectra converts none, and isoluminance needs a
measured calibration (`check`; engine spec §7.3).

**A color set** (`ColorSet`, `ColorSetLight`; the pop-out search plan, Task 2) is the other way
to hold colors equal: absolute lights at given chromaticities, each at the **macaque luminance**
(L + M at L:M 1 on the CIE 2006 2° fundamentals, `cones.macaque_luminance`) of a D65 light
at the set's cd/m² on the rig's own panel (`realize`), so it runs on black. A panel that cannot
show them all moves every one toward the set's apex by one shared share, never dimming or
clipping one, and `check` warns by how much.

**No measured calibration for our panels exists yet** (build J measures one). Until a
rig names one, sessions run on `SRGB`, the sRGB standard, and the warnings list says so
(engine spec §7.1, build B). A measured one is a JSON record (`read_calibration`),
committed under `docs/measurements/<rig>/`.
"""

from __future__ import annotations

import json
import math
import os
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class Color:
    """Base for the colour vocabulary. Two spaces, for two different questions."""


@dataclass(frozen=True, slots=True)
class xyY(Color):
    """CIE 1931 chromaticity plus luminance in cd/m^2.

    An **absolute** specification: this names a light. Use it to reproduce a
    published stimulus, or when the quantity that matters is the light itself
    rather than its distance from the background.
    """

    x: float
    y: float
    Y: float


@dataclass(frozen=True, slots=True)
class DKL(Color):
    """Derrington-Krauskopf-Lennie cone-opponent contrast, relative to the background.

    A **modulation**: each component is a contrast away from the background along one
    cardinal axis, so the background itself is `DKL()`. This is the space nearly every
    chromatic experiment wants, because the three axes are the ones early visual
    cortex is organised around and because **`lum=0` is isoluminant by construction**
    rather than by arithmetic somebody did once in a spreadsheet.

    `l_m` is the L-minus-M axis (red/green), `s_lm` the S-cone axis (violet/lime).

    **Read as the PI's hybrid** (A2's Q1; `cone_contrast`): `lum` a luminance contrast, `l_m` and
    `s_lm` pooled cone contrast along their isolating directions, in the lab's observer
    (`cones.CIE2006_10`).
    """

    lum: float = 0.0
    l_m: float = 0.0
    s_lm: float = 0.0


@dataclass(frozen=True, slots=True)
class ConeContrast(Color):
    """Cone contrast about the background: each cone's change in excitation over the
    background's, ΔL/L, ΔM/M and ΔS/S [@brainard1996cone, p. 564, Eq. A.4.1], in the lab's
    observer (`cones.CIE2006_10`). For cone-isolating stimuli (engine spec §7.4): `S=0.5` alone
    raises the S cones' excitation by half and leaves L and M where the background has them.

    A **modulation**, as `DKL` is: relative to the background, so it names no light on black
    (spec §7.5), and the background itself is `ConeContrast()`. Each component may be a parameter.
    Whether one claims isoluminance is `check`'s to say (`isoluminance-on-default`; the engine A2
    plan's call 15)."""

    L: object = 0.0
    M: object = 0.0
    S: object = 0.0


#: The colors defined against the background in cone terms: a light only once a calibration and
#: a background convert them (`cone_xyz`).
CONE_COLORS = (DKL, ConeContrast)


#: CIE 1931 chromaticity of D65, the white point of the sRGB standard (IEC 61966-2-1).
D65 = (0.3127, 0.3290)


@dataclass(frozen=True, slots=True)
class Gray(Color):
    """Achromatic light at an absolute luminance: D65 white at `cd_m2` cd/m^2.

    The PI's rule for an achromatic stimulus that is not a contrast against a declared
    background (2026-10-07, "Absolute cd/m²"): the same light on every calibrated rig.
    `cd_m2` may be a parameter; `screen.resolve` binds it.
    """

    cd_m2: object


def to_xyz(color: "xyY | Gray") -> tuple[float, float, float]:
    """CIE XYZ of an absolute color, Y in cd/m^2.

    Only an absolute color names a light by itself. `DKL` is a modulation relative to
    the background, converted against one through a calibration by `cone_xyz`. A `Gray`
    whose luminance is still a parameter names none until it is bound.
    """
    if isinstance(color, Gray):
        cd_m2 = color.cd_m2
        if not isinstance(cd_m2, (int, float)):
            from wl_xcon.task import P  # `task` imports this module

            if isinstance(cd_m2, P):
                raise TypeError(
                    f"Gray's luminance is parameter {cd_m2.name!r}: bind it to a number "
                    f"first, as `screen.resolve` binds a task's parameters"
                )
        return _XYZ(xyY(D65[0], D65[1], float(cd_m2)))
    if isinstance(color, xyY):
        return _XYZ(color)
    raise TypeError(
        f"{type(color).__name__} is relative to the background, not a light by itself; "
        f"`cone_xyz` converts it against one, through a calibration"
    )


@dataclass(frozen=True, slots=True)
class Contrast:
    """A contrast written with its convention (the PI, 2026-10-07: "Always written
    explicitly"). `value` may be a parameter."""

    value: object


@dataclass(frozen=True, slots=True)
class Weber(Contrast):
    """(L − L_background) / L_background: a patch against its background."""


@dataclass(frozen=True, slots=True)
class Michelson(Contrast):
    """(L_max − L_min) / (L_max + L_min): a periodic pattern about its mean."""


@dataclass(frozen=True, slots=True)
class RMS(Contrast):
    """The standard deviation of luminance over its mean: noise and images."""


def _finite_number(value: object) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # an integer too large for a float, which a JSON record can hold
        return False


@dataclass(frozen=True, slots=True)
class Transfer:
    """One channel's transfer, as measured (engine spec §7.6: "The transfer is a measured table
    per channel"; N§4 batch 1, since a QD-OLED's transfer is not a power law): at each drive
    `level`, the output code over its maximum, the channel's light as a `fraction` of its light
    at full drive. Read backwards by `exact.output_levels` (engine build A2).

    **Black-subtracted** (engine build A2; ADR-0011): its fraction at level 0 is 0, the panel's
    black carried, when build J measures one, as a single ambient term (XC-309)."""

    levels: tuple
    fractions: tuple

    def __post_init__(self) -> None:
        levels, fractions = self.levels, self.fractions
        if not (isinstance(levels, tuple) and isinstance(fractions, tuple)):
            raise ValueError("a transfer's levels and fractions are tuples of numbers")
        if len(levels) != len(fractions) or len(levels) < 2:
            raise ValueError(
                f"a transfer pairs each level with one fraction, at least two of each; this one "
                f"has {len(levels)} levels and {len(fractions)} fractions"
            )
        if not all(_finite_number(v) for v in (*levels, *fractions)):
            raise ValueError("a transfer's levels and fractions are finite numbers")
        if levels[0] != 0.0 or levels[-1] != 1.0:
            raise ValueError(
                f"a transfer runs from level 0 to level 1; this one runs from {levels[0]} to "
                f"{levels[-1]}"
            )
        if any(later <= earlier for earlier, later in zip(levels, levels[1:])):
            raise ValueError("a transfer's levels rise strictly")
        if any(later < earlier for earlier, later in zip(fractions, fractions[1:])):
            raise ValueError("a transfer's fractions never fall as its level rises")
        if fractions[0] != 0.0 or fractions[-1] != 1.0:
            raise ValueError(
                f"a transfer's fractions start at 0 at level 0, the channel's light with the "
                f"panel's black subtracted (ADR-0011), and end at 1, full drive; this one runs "
                f"from {fractions[0]} to {fractions[-1]}"
            )


#: What a calibration's spectra must cover, nm: the CIE table runs 390-830, and beyond 780 nm the
#: L cones take 2.4e-6 of an equal-energy light's excitation and the M cones 2.3e-7 (the bundled
#: table integrated by the trapezoid rule, 2026-10-10), so a spectrum may stop there.
SPECTRA_COVER = (390.0, 780.0)
#: The widest step between a spectrum's wavelengths, nm: the CIE table's own.
SPECTRA_STEP = 5.0


@dataclass(frozen=True, slots=True)
class Spectra:
    """Each primary's spectral radiance at full drive, W·sr⁻¹·m⁻²·nm⁻¹, at the wavelengths `nm`
    the spectroradiometer sampled (engine spec §7.9: "The spectroradiometer's spectra are stored in
    each calibration, so any named set converts from them"). **The record holds what was
    measured**: the cone tables are interpolated onto these wavelengths, never these onto the
    tables' (`cones.excitations`)."""

    nm: tuple
    red: tuple
    green: tuple
    blue: tuple

    def __post_init__(self) -> None:
        nm = self.nm
        if not (isinstance(nm, tuple) and len(nm) >= 2 and all(_finite_number(v) for v in nm)):
            raise ValueError("a calibration's spectra are sampled at a tuple of finite wavelengths")
        if any(later <= earlier for earlier, later in zip(nm, nm[1:])):
            raise ValueError("a calibration's spectra's wavelengths rise strictly")
        if nm[0] > SPECTRA_COVER[0] or nm[-1] < SPECTRA_COVER[1]:
            raise ValueError(
                f"a calibration's spectra cover {SPECTRA_COVER[0]:g} to {SPECTRA_COVER[1]:g} nm; "
                f"these run from {nm[0]:g} to {nm[-1]:g}"
            )
        widest = max(later - earlier for earlier, later in zip(nm, nm[1:]))
        if widest > SPECTRA_STEP:
            raise ValueError(
                f"a calibration's spectra are sampled at least every {SPECTRA_STEP:g} nm, the CIE "
                f"table's step; these leave a gap of {widest:g} nm"
            )
        for channel in _CHANNELS:
            values = getattr(self, channel)
            if not (isinstance(values, tuple) and len(values) == len(nm)):
                raise ValueError(
                    f"the {channel} spectrum gives one radiance at each of the {len(nm)} "
                    f"wavelengths, as a tuple"
                )
            if not all(_finite_number(v) and v >= 0.0 for v in values) or not any(values):
                raise ValueError(
                    f"the {channel} spectrum is finite radiances, none negative and not all zero"
                )


_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True, slots=True)
class Calibration:
    """A display, as measured. Every field is an observation, not a setting.

    `observer` names whose luminous efficiency **this record's own luminances** were measured
    against (its cd/m², CIE V(λ) as photometry has it). **Isoluminance is not the record's**: it
    is the lab observer's V_F,10 (A2's Q5; `cones.CIE2006_10`), the same on every calibration and
    recorded with each session.

    **Or the standard** (`standard=True`, `SRGB`): the default a session runs on when its
    rig names no measured calibration (engine spec §7.1), measured by nobody, and listed as
    a warning (`warnlist`). One calibration for the whole panel (spec §7.6)."""

    red: xyY
    green: xyY
    blue: xyY
    background: xyY
    #: Each channel's measured transfer: red, green, blue (spec §7.6). Replaces the gamma
    #: exponent nothing read (build B).
    transfer: tuple
    observer: str
    #: The day it was measured, `YYYY-MM-DD`; empty for the standard, which nobody measured.
    measured_on: str
    #: The record's name, as the rig file, the session record and the page give it.
    id: str = ""
    #: Whether this is the sRGB standard rather than a measurement (spec §7.1).
    standard: bool = False
    #: Each primary's measured spectrum (engine spec §7.9), from which cone colors convert; `None`
    #: for the standard, which has none, and for a measured calibration taken without them, against
    #: which no cone color converts (`cones`).
    spectra: Spectra | None = None
    #: The 3×3 from CIE XYZ to the lab observer's cone excitations (`cones`), computed once, as
    #: the calibration is built; and, where there is none, why no cone color converts.
    _cones: tuple | None = field(init=False, default=None, compare=False, repr=False)
    #: **Its inverse, computed with it** (XC-315): what `cone_xyz` takes a light's excitations back
    #: through, so no conversion inverts the matrix again, and a matrix with no inverse is refused
    #: as the calibration is built, into `cones_refused`, never at a conversion naming nothing.
    _cones_inverse: tuple | None = field(init=False, default=None, compare=False, repr=False)
    cones_refused: str = field(init=False, default="", compare=False, repr=False)

    def __post_init__(self) -> None:
        if not (
            isinstance(self.transfer, tuple)
            and len(self.transfer) == 3
            and all(isinstance(t, Transfer) for t in self.transfer)
        ):
            raise ValueError("a calibration holds three transfers: red, green and blue")
        # Lights a display can make: a primary at full drive gives light, the background may be
        # black (spec §7.5), and x + y may pass 1 by `TOLERANCE`, for rounding alone.
        for what, light in (
            ("red primary", self.red),
            ("green primary", self.green),
            ("blue primary", self.blue),
            ("background", self.background),
        ):
            least = "0 or above" if what == "background" else "above 0"
            if not (
                isinstance(light, xyY)
                and all(_finite_number(v) for v in (light.x, light.y, light.Y))
                and light.x >= 0.0
                and light.y > 0.0
                and light.x + light.y <= 1.0 + TOLERANCE
                and (light.Y >= 0.0 if what == "background" else light.Y > 0.0)
            ):
                raise ValueError(
                    f"the {what} is {light}, a light no display makes: its x is 0 or above, its "
                    f"y above 0, x + y at most 1 and its luminance {least}, each a finite number"
                )
        if abs(_det3([[p.x, p.y, 1.0] for p in (self.red, self.green, self.blue)])) < 1e-12:
            raise ValueError(
                "the three primaries lie on one line in xy, so they do not span a gamut"
            )
        if self.spectra is not None and not isinstance(self.spectra, Spectra):
            raise ValueError("a calibration's spectra are a `Spectra`, or None")
        if self.standard:
            if self.spectra is not None:
                raise ValueError("the standard is measured by nobody, so it has no spectra")
            self._convert()
            return
        if not (isinstance(self.observer, str) and self.observer.strip()):
            raise ValueError(
                "a measured calibration names the observer its luminances were measured against"
            )
        if not (isinstance(self.measured_on, str) and _ISO_DAY.fullmatch(self.measured_on)):
            raise ValueError(
                f"measured_on is the day it was measured, YYYY-MM-DD; got {self.measured_on!r}"
            )
        try:
            date.fromisoformat(self.measured_on)
        except ValueError as refused:
            raise ValueError(
                f"measured_on is the day it was measured, YYYY-MM-DD; {self.measured_on!r} is "
                f"no such day"
            ) from refused
        self._convert()

    def _convert(self) -> None:
        """Compute the cone matrix once (`cones`). **The standard**: the inverse of the CIE's
        LMS-to-XYZ_F,10 transformation, applied to the standard's CIE 1931 XYZ (A2's Q2, "CIE's
        published matrix"; COL-18) -- **a use outside the CIE's definition**, which defines it for
        XYZ_F,10, and recorded as such (`cone_record`). **Measured**: each primary's excitations
        from its spectrum (`cones.excitations`), times the inverse of the primaries' measured XYZ
        -- exact for every mixture of the three, which is every light the panel makes. **Measured
        without spectra, as the standard does**: the inverse of the CIE's matrix applied to its
        measured CIE 1931 XYZ (the PI, 2026-10-11, XC-352's E3; `check`'s
        `cone-colors-without-spectra` warns of it; until then it converted none). When the bundled
        table is refused (`cones.cie_file`), there is no matrix and `cones_refused` says why: plain
        colors still check, and each cone color is refused with that sentence.

        **The matrix's inverse is computed here too, inside the same `try`** (XC-315): `cone_xyz`
        takes each light back through it, so no conversion inverts it again, and a matrix with no
        inverse, or one not every number of which is finite -- three identical spectra, or radiances
        near 1e308 -- is refused as the calibration is built, into `cones_refused` with a sentence
        naming the calibration, never at each conversion later with one naming none."""
        from wl_xcon import cones

        matrix, inverse, refused = None, None, ""
        name = self.id or self.measured_on or ("the standard" if self.standard else "unnamed")
        try:
            if self.standard or self.spectra is None:
                matrix = _inverse3(cones.LMS_TO_XYZ_F10)
            else:
                s = self.spectra
                excited = [cones.excitations(s.nm, getattr(s, c)) for c in _CHANNELS]
                lms = tuple(tuple(excited[j][i] for j in range(3)) for i in range(3))
                xyz = tuple(
                    tuple(_XYZ(p)[i] for p in (self.red, self.green, self.blue)) for i in range(3))
                matrix = _product3(lms, _inverse3(xyz))
            if not all(math.isfinite(v) for row in matrix for v in row):
                raise ValueError("its 3×3 from CIE XYZ to the cones has a number that is not finite")
            inverse = _inverse3(matrix)
            if not all(math.isfinite(v) for row in inverse for v in row):
                raise ValueError("the inverse of its 3×3 from CIE XYZ to the cones has a number that "
                                 "is not finite")
        except (ValueError, OverflowError, ZeroDivisionError) as error:
            matrix, inverse = None, None
            refused = f"calibration {name}'s cones could not be computed: {error}"
        object.__setattr__(self, "_cones", matrix)
        object.__setattr__(self, "_cones_inverse", inverse)
        object.__setattr__(self, "cones_refused", refused)

    def age_days(self, today: date) -> int | None:
        """Whole days since it was measured, by the calendar (spec §7.10: a calibration "never
        expires" but carries its age); `None` for the standard, which nobody measured."""
        if self.standard:
            return None
        return (today - date.fromisoformat(self.measured_on)).days

    def weights(self, color: xyY) -> tuple[float, float, float]:
        """Linear primary weights for a colour, by solving the 3x3 mixture.

        Inside the gamut exactly when all three weights lie in [0, 1]: that is what
        "this panel can make this light" means, and it covers chromaticity and
        luminance in one test rather than two approximations.
        """
        return self.weights_of(_XYZ(color))

    def weights_of(self, xyz) -> tuple[float, float, float]:
        """`weights`, for a light given as CIE XYZ."""
        columns = [_XYZ(p) for p in (self.red, self.green, self.blue)]
        return _solve3(columns, xyz)

    @property
    def cones(self) -> tuple | None:
        """The 3×3 that turns CIE XYZ (Y in cd/m²) into the lab observer's cone excitations
        (`cones.CIE2006_10`) for every light this panel makes, row by row, computed once as the
        calibration is built (`_convert`); `None` where no cone color converts, `cones_refused`
        saying why."""
        return self._cones


#: What luminance a DKL color's `lum` and isoluminance hold on the standard (the engine A2 plan's
#: review S-I2): the CIE's matrix makes V_F,10 the standard's own CIE 1931 Y, so on a panel
#: whose real primaries differ, the true V_F,10 contrast of such a light is unknown.
HELD_STANDARD = "the standard's CIE 1931 Y, which the CIE's matrix equates with V_F,10"
#: And on a measured calibration with spectra.
HELD_SPECTRA = "V_F,10, computed from the primaries' measured spectra"
#: How the standard converts cone colors, as its record says it (A2's Q2; COL-18).
VIA_STANDARD = (
    "the inverse of the CIE's LMS-to-XYZ_F,10 matrix applied to the sRGB standard's CIE 1931 XYZ, "
    "a use outside the CIE's definition"
)
#: How a measured calibration with spectra converts them.
VIA_SPECTRA = "its primaries' measured spectra"
#: How one measured without spectra converts them, as the standard does (XC-352's E3).
VIA_WITHOUT_SPECTRA = (
    "the inverse of the CIE's LMS-to-XYZ_F,10 matrix applied to the measured primaries' CIE 1931 "
    "XYZ, a use outside the CIE's definition, since it was measured without spectra"
)
#: And which luminance its isoluminance holds.
HELD_WITHOUT_SPECTRA = "the measured CIE 1931 Y, which the CIE's matrix equates with V_F,10"
#: What a `DKL` number means, as a record states it: the normalization must be stated whenever
#: DKL is used [@brainard1996cone, p. 575] (A2's Q1, "Hybrid"; COL-07).
DKL_NORMALIZATION = (
    "lum is luminance contrast under V_F,10; l_m and s_lm are pooled cone contrast along their "
    "isolating directions, +l_m raising L, +s_lm raising S"
)


def cone_record(panel: "Calibration") -> dict:
    """How a session's cone colors became light, as `config.json` writes it beside the
    calibration's id (A2's Q4: the observer's "parameters recorded"; Q2: the default's matrix
    "recorded as outside the CIE's definition"): the observer and its parameters
    (`cones.CIE2006_10`), what converted, which luminance isoluminance held on it, and what a
    `DKL` number means. `via` and `luminance` are `None` where no cone color converts."""
    from wl_xcon import cones

    if panel.standard:
        via, held = VIA_STANDARD, HELD_STANDARD
    elif panel.cones is not None and panel.spectra is None:
        via, held = VIA_WITHOUT_SPECTRA, HELD_WITHOUT_SPECTRA
    elif panel.cones is not None:
        via, held = VIA_SPECTRA, HELD_SPECTRA
    else:
        via, held = None, None
    return {"observer": cones.CIE2006_10.record(), "via": via, "luminance": held,
            "dkl": DKL_NORMALIZATION}


def _inverse3(m) -> tuple:
    """The inverse of a 3×3 given row by row, by its adjugate."""
    det = _det3(m)
    if abs(det) < 1e-12:
        raise ValueError("a 3×3 with no inverse: its rows are not independent")
    cofactor = [[(m[(i + 1) % 3][(j + 1) % 3] * m[(i + 2) % 3][(j + 2) % 3]
                  - m[(i + 1) % 3][(j + 2) % 3] * m[(i + 2) % 3][(j + 1) % 3])
                 for j in range(3)] for i in range(3)]
    return tuple(tuple(cofactor[j][i] / det for j in range(3)) for i in range(3))


def _product3(a, b) -> tuple:
    """`a` times `b`, two 3×3 given row by row."""
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3))
                 for i in range(3))


def _apply3(m, v) -> tuple[float, float, float]:
    """A 3×3, row by row, times a vector."""
    return tuple(sum(m[i][k] * v[k] for k in range(3)) for i in range(3))


def cone_contrast(color, panel: "Calibration", background: xyY) -> tuple[float, float, float]:
    """ΔL/L, ΔM/M and ΔS/S of a cone color about `background` on `panel`, in the lab's observer.

    **A `DKL` color is read as the PI's hybrid** (A2's Q1, "Hybrid"; COL-07)
    [@brainard1996cone, pp. 571-572]: `lum` is a luminance contrast, the background scaled, so
    each cone changes by `lum`; `l_m` and `s_lm` are pooled cone contrast, the root of the sum of
    the three contrasts squared [@brainard1996cone, p. 568, Eq. A.4.2], along their isolating
    directions. The `l_m` direction changes L and M and not S, at the ratio that keeps V_F,10
    (`cones.V_F10`) where the background has it, so `lum=0` is isoluminant by construction in the
    lab's observer (A2's Q5); the `s_lm` direction changes S alone, which V_F,10 does not see.
    **Signs** (the engine A2 plan's call 14): `+l_m` raises L and lowers M (toward red), `+s_lm`
    raises S (toward violet), `+lum` brightens. A `ConeContrast` is its own three numbers.
    Every component a number: `screen.resolve`
    binds a task's parameters first, and `check` reads each value one can take."""
    return _contrast(color, background_cones(panel, background))


def background_cones(panel: "Calibration", background: xyY) -> tuple[float, float, float]:
    """The lab observer's cone excitations of `background` on `panel`. **Refused on black**: a
    cone color is a contrast about its background, and black has none to be relative to (engine
    spec §7.5; COL-09). Refused too on a measured calibration with no spectra."""
    return _excited(_cone_matrix(panel), background)


def cone_xyz(color, panel: "Calibration", background: xyY) -> tuple[float, float, float]:
    """CIE XYZ, Y in cd/m², of a cone color against `background` on `panel`
    [@brainard2002display, pp. 177-178, Eq. 14]: the background's excitations, each scaled by one
    plus its contrast (`cone_contrast`), back through `Calibration.cones`."""
    matrix = _cone_matrix(panel)
    excited = _excited(matrix, background)
    contrast = _contrast(color, excited)
    # The inverse computed as the calibration was built (XC-315), never again here.
    return _apply3(panel._cones_inverse, tuple(e * (1.0 + c) for e, c in zip(excited, contrast)))


def _cone_matrix(panel: "Calibration") -> tuple:
    if panel.cones is None:
        raise ValueError(panel.cones_refused)
    return panel.cones


def _excited(matrix, background: xyY) -> tuple[float, float, float]:
    if background.Y <= 0.0:
        raise ValueError(
            "a cone color is relative to its background, and this background is black (engine "
            "spec §7.5)"
        )
    return _apply3(matrix, _XYZ(background))


def _contrast(color, excited) -> tuple[float, float, float]:
    if isinstance(color, ConeContrast):
        return _numbers(color, (color.L, color.M, color.S))
    if not isinstance(color, DKL):
        raise TypeError(f"{type(color).__name__} is not a cone color")
    weight_l, weight_m = v_f10_weights(excited)
    ratio = weight_l / weight_m
    norm = math.sqrt(1.0 + ratio * ratio)
    lum, l_m, s_lm = _numbers(color, (color.lum, color.l_m, color.s_lm))
    return (lum + l_m / norm, lum - l_m * ratio / norm, lum + s_lm)


def v_f10_weights(excited) -> tuple[float, float]:
    """V_F,10's weights on the L and M contrasts about a background whose excitations are
    `excited`: each cone's V_F,10 coefficient times its excitation."""
    from wl_xcon import cones

    return cones.V_F10[0] * excited[0], cones.V_F10[1] * excited[1]


def luminance_contrast(L: float, M: float, excited) -> float:
    """The V_F,10 luminance contrast of cone contrasts `L` and `M` about a background (a `DKL`
    color's `lum`, which `_contrast` inverts): their weighted mean under `v_f10_weights`."""
    weight_l, weight_m = v_f10_weights(excited)
    return (weight_l * L + weight_m * M) / (weight_l + weight_m)


def _numbers(color, values) -> tuple[float, ...]:
    """A cone color's components as numbers. **A `ValueError`, never a `TypeError`**, for one that
    is still a parameter or not a number: `check` reads each value a parameter can take first, and
    `screen.resolve` binds them; a caller that did neither is refused by the same sentence an
    unrealizable color is (XC-269; the engine A2 plan's call 28)."""
    if not all(_finite_number(v) for v in values):
        raise ValueError(
            f"{color} has a component that is not a number: a parameter is bound, or read at each "
            f"value it can take, before a cone color converts"
        )
    return tuple(float(v) for v in values)


def _XYZ(c: xyY) -> tuple[float, float, float]:
    """xyY to CIE XYZ. `y == 0` is not a colour; it is a typo."""
    if c.y <= 0.0:
        raise ValueError(f"chromaticity y must be positive, got {c.y}")
    return (c.Y * c.x / c.y, c.Y, c.Y * (1.0 - c.x - c.y) / c.y)


def _solve3(columns, target) -> tuple[float, float, float]:
    """Solve `columns @ w = target` by Cramer's rule.

    Three unknowns, done by hand rather than by pulling in a linear-algebra
    dependency for nine multiplications (CLAUDE.md's dependency policy).
    """
    a = [[columns[j][i] for j in range(3)] for i in range(3)]
    det = _det3(a)
    if abs(det) < 1e-12:
        raise ValueError("display primaries are degenerate: they do not span a gamut")
    out = []
    for j in range(3):
        m = [row[:] for row in a]
        for i in range(3):
            m[i][j] = target[i]
        out.append(_det3(m) / det)
    return (out[0], out[1], out[2])


def _det3(m) -> float:
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


#: A hair of slack on the gamut test. Measured primaries carry measurement error,
#: and refusing a colour that sits 10^-9 outside a boundary would reject stimuli
#: that are physically fine for a reason no experimenter could act on.
TOLERANCE = 1e-6


def unrealizable(color: Color, panel: Calibration, background: xyY | None = None) -> str | None:
    """Why `panel` cannot produce `color`, or `None` if it can: **by full conversion to primary
    weights, for every space** (engine spec §7.4; COL-08) [@brainard2002display, pp. 177-178,
    Eq. 14]. Each weight must lie in [0, 1] within `TOLERANCE`: a transfer's fractions are
    black-subtracted (ADR-0011), so 0 is what each channel adds undriven. A cone color is
    converted against `background` first (`cone_xyz`), so it is realizable only against one: the
    same `DKL` fits on a mid gray and not on a bright one (COL-10). This replaces the
    `max_cone_contrast` gate, which passed red-green contrasts no panel could make (the science
    review's 7(b); the A2 research note §3)."""
    try:
        if isinstance(color, CONE_COLORS):
            if background is None:
                return "it is relative to the background, and no background was given"
            xyz = cone_xyz(color, panel, background)
        elif isinstance(color, xyY):
            xyz = _XYZ(color)
        elif isinstance(color, ColorSetLight):
            xyz = colorset_xyz(color, panel)
        else:
            return None
        weights = panel.weights_of(xyz)
    except ValueError as exc:
        return str(exc)
    if not all(-TOLERANCE <= w <= 1.0 + TOLERANCE for w in weights):  # NaN fails closed
        return (
            f"needs primary weights {tuple(round(w, 3) for w in weights)}, which are outside "
            f"[0, 1]; the panel would clip, and a clipped color is neither the requested "
            f"chromaticity nor the requested luminance"
        )
    return None


#: **The one luminance a color set holds** (the pop-out search plan, Task 2; the PI, 2026-11-07:
#: "wl-style's 2-degree set"): macaque luminance, L + M at L:M 1 on the CIE 2006 2° cone
#: fundamentals, Stockman and Sharpe's (`cones.macaque_luminance`), beside the lab observer's
#: V_F,10, which cone colors keep.
MACAQUE_2DEG_LM1 = "macaque_2deg_LM1"

#: **Macaque luminance where a calibration has no spectra** (the sRGB standard; one measured
#: without them): wl-style's model of the sRGB primaries, each primary's spectrum Mallett and
#: Yuksel's (2019) sRGB basis times D65 (not in this repository's library), integrated against the
#: 2° fundamentals at L:M 1, as a functional on CIE 1931 XYZ in cd/m², scaled so a D65 light gives
#: its own cd/m². Computed 2026-11-07 by wl-style's own `conelum.lum_functional('macaque_equal')`
#: under colour-science 0.4.7; wl-style's REPRODUCIBILITY.md §2.2 prints it to four places,
#: −0.0527 X + 1.0111 Y + 0.0358 Z. **The CIE's 2° matrix inverted, as COL-18 converts cone colors
#: on the default, does not reproduce wl-style's set**: its four sRGB previews then differ from their
#: gray by up to 4.2% (the purple), where wl-style's model holds them within 0.4% (computed
#: 2026-11-07).
SRGB_MACAQUE = (-0.052719724350645765, 1.0111012781760944, 0.035816738164978705)
#: How that model is said in a warning.
MACAQUE_WITHOUT_SPECTRA = (
    "wl-style's model of the sRGB primaries (smooth spectra that reproduce their chromaticities), "
    "applied to the light's CIE 1931 XYZ, a model and not a measurement"
)


def macaque_row(panel: Calibration) -> tuple[float, float, float]:
    """The functional on CIE 1931 XYZ (cd/m²) that gives a light's macaque luminance on `panel`,
    **in the cd/m² of the D65 light it equals**: a D65 light at c cd/m² gives c. **Measured with
    spectra**: each primary's macaque luminance from its spectrum (`cones.macaque_luminance`) times
    the inverse of the primaries' measured XYZ -- exact for every mixture of the three, which is
    every light the panel makes, as `Calibration.cones` is for the lab observer. **Without spectra**:
    `SRGB_MACAQUE`, wl-style's model of the sRGB primaries."""
    from wl_xcon import cones

    if panel.standard or panel.spectra is None:
        return SRGB_MACAQUE
    s = panel.spectra
    each = [cones.macaque_luminance((s.nm, getattr(s, c))) for c in _CHANNELS]
    xyz = tuple(tuple(_XYZ(p)[i] for p in (panel.red, panel.green, panel.blue)) for i in range(3))
    inverse = _inverse3(xyz)
    raw = tuple(sum(each[k] * inverse[k][i] for k in range(3)) for i in range(3))
    scale = sum(r * v for r, v in zip(raw, _XYZ(xyY(D65[0], D65[1], 1.0))))
    if not scale > 0.0:
        raise ValueError(
            f"calibration {panel.id or panel.measured_on}'s spectra give a D65 light no positive "
            f"macaque luminance, so no light on it can be matched to one"
        )
    return (raw[0] / scale, raw[1] / scale, raw[2] / scale)


def macaque_cd_m2(xyz, panel: Calibration) -> float:
    """A light's macaque luminance on `panel` (`macaque_row`), CIE XYZ in cd/m² given, **in the
    cd/m² of the D65 light whose macaque luminance it equals**."""
    row = macaque_row(panel)
    return sum(r * float(v) for r, v in zip(row, xyz))


def _chromaticity(value: object, what: str) -> tuple[float, float]:
    """A pair of finite numbers that is a chromaticity some light has: x 0 or above, y above 0,
    x + y at most 1 (within `TOLERANCE`)."""
    if not (isinstance(value, (tuple, list)) and len(value) == 2
            and all(_finite_number(v) for v in value)):
        raise ValueError(f"{what} is {value!r}, not a CIE 1931 chromaticity, two numbers x and y")
    x, y = float(value[0]), float(value[1])
    if not (x >= 0.0 and y > 0.0 and x + y <= 1.0 + TOLERANCE):
        raise ValueError(
            f"{what} is ({x:g}, {y:g}), a chromaticity no light has: x is 0 or above, y above 0 "
            f"and x + y at most 1"
        )
    return (x, y)


#: The largest color-set file read, in bytes: 64 KiB. wl-style's four colors take under 1 KiB.
COLORSET_LIMIT = 64 * 1024
#: A color-set file's fields: these always, and `COLORSET_OPTIONAL` when given; no other.
COLORSET_FIELDS = ("name", "colors", "apex")
COLORSET_OPTIONAL = ("luminance_cd_m2", "held", "source", "design")
#: **The one design frame a color set may declare** (`ColorSet.design`; the console settings
#: design's §6): the uniform space its hues were made in, CAM16-UCS [@li2017comprehensive], as the
#: PI's generator made `isohue` (wl-style's `isohue.py`).
DESIGN_SPACE = "CAM16-UCS"
#: A design frame's fields, each required and no other.
DESIGN_FIELDS = ("space", "gray_lightness", "chroma")


@dataclass(frozen=True, slots=True)
class ColorSet:
    """**Colors held equal in macaque luminance** (the pop-out search plan, Task 2; its spec, §3.2):
    each named color's CIE 1931 chromaticity, the `apex` they lose chroma toward together where a
    panel cannot show them all (`realize`), and how bright each is, `luminance_cd_m2` -- the set's own,
    which a light may replace with its own (`ColorSetLight.luminance`) -- **read as the
    macaque luminance of a D65 light at that many cd/m²** -- the controller's reading of the PI's
    "15 cd/m² on every rig" (2026-11-07): a color's own CIE luminance differs from it, wl-style's
    blue's by 7% on the sRGB standard. Only `MACAQUE_2DEG_LM1` is held. Plain data, read from its
    file (`load`); `source` says where its numbers came from."""

    name: str
    #: Each color's (x, y), by its name, in the order given.
    colors: Mapping[str, tuple[float, float]] = field(hash=False)
    apex: tuple[float, float]
    luminance_cd_m2: float = 15.0
    held: str = MACAQUE_2DEG_LM1
    source: str = ""
    #: **How its hues were made, where the file says** (the console settings design's §6; its
    #: plan's Task 8): `{"space": "CAM16-UCS", "gray_lightness": J', "chroma": C}` -- the
    #: CAM16-UCS lightness of the achromatic point whose macaque luminance the set's gray has, and
    #: the chroma of each hue about that gray, as wl-style's `isohue.py` makes a sector
    #: (`colordef`'s hue-angle method defines a new color in it). `None` for a set that does not
    #: say; anything else refused (`_design`). A plain dict, as `colors` is, so the task's content
    #: hash reads it (`declarations.canonical`).
    design: Mapping | None = field(default=None, hash=False)

    def __post_init__(self) -> None:
        if not (isinstance(self.name, str) and self.name.strip() and self.name.isprintable()):
            raise ValueError(f"a color set's name is printable text, not {self.name!r}")
        if not (isinstance(self.colors, Mapping) and self.colors):
            raise ValueError(f"color set {self.name!r} names its colors, at least one, by name")
        colors = {}
        for color, xy in self.colors.items():
            if not (isinstance(color, str) and color.strip() and color.isprintable()):
                raise ValueError(f"color set {self.name!r} names a color {color!r}, not text")
            colors[color] = _chromaticity(xy, f"color set {self.name!r}'s color {color!r}")
        object.__setattr__(self, "colors", colors)
        object.__setattr__(self, "apex", _chromaticity(self.apex, f"color set {self.name!r}'s apex"))
        luminance = self.luminance_cd_m2
        if not (_finite_number(luminance) and luminance > 0.0):
            raise ValueError(
                f"color set {self.name!r}'s luminance_cd_m2 is {luminance!r}; it is a number of "
                f"cd/m² above 0"
            )
        object.__setattr__(self, "luminance_cd_m2", float(luminance))
        if self.held != MACAQUE_2DEG_LM1:
            raise ValueError(
                f"color set {self.name!r} holds {self.held!r}; the luminance a color set holds is "
                f"{MACAQUE_2DEG_LM1!r}, L + M at L:M 1 on the CIE 2006 2° fundamentals"
            )
        if not isinstance(self.source, str):
            raise ValueError(f"color set {self.name!r}'s source is text")
        if self.design is not None:
            object.__setattr__(self, "design", _design(self.design, self.name))

    def __repr__(self) -> str:
        return f"ColorSet({self.name!r}, {', '.join(self.colors)})"

    @classmethod
    def load(cls, path) -> "ColorSet":
        """A color set from its plain-data file, JSON (Task 9's `stimuli/isohue.json` in wl-xtasks):
        `name`, `colors` (each name's `[x, y]`) and `apex` (`[x, y]`), and `luminance_cd_m2`,
        `held`, `source` and `design` where given. **Fills in nothing else**: a missing field, one a color
        set does not have or one given twice raises `ValueError` naming it, as does a value that is
        not what its field holds. Only a regular file is read, opened without waiting, as
        `read_calibration` reads a record; one that cannot be read raises `OSError`. Read at load,
        never in a frame."""
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            mode = os.fstat(descriptor).st_mode
            if not stat.S_ISREG(mode):
                raise ValueError(f"{path} is {_kind(mode)}, not a regular file, so it was not read")
            file = os.fdopen(descriptor, "rb")
        except BaseException:
            os.close(descriptor)
            raise
        with file:
            raw = file.read(COLORSET_LIMIT + 1)
        if len(raw) > COLORSET_LIMIT:
            raise ValueError(f"{path} is larger than {COLORSET_LIMIT} bytes, which no color set needs")
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_once_each)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as error:
            raise ValueError(f"{path} is not JSON ({error})") from error
        if not isinstance(data, dict):
            raise ValueError(f"{path} is not one JSON object, which a color set's file is")
        missing = [name for name in COLORSET_FIELDS if name not in data]
        if missing:
            raise ValueError(f"{path} has no {', '.join(missing)}")
        extra = sorted(set(data) - set(COLORSET_FIELDS) - set(COLORSET_OPTIONAL))
        if extra:
            raise ValueError(f"{path} has {', '.join(extra)}, which a color set's file does not")
        if not isinstance(data["colors"], dict):
            raise ValueError(f"{path}'s colors are a JSON object, each name's [x, y]")
        return cls(**data)


def _design(value: object, name: str) -> dict:
    """A color set's `design` (`ColorSet.design`): exactly `DESIGN_FIELDS`, its space
    `DESIGN_SPACE`, its gray's lightness a number above 0 and at most 100 (J' is 100 at the
    white) and its chroma a number above 0. Refused otherwise, naming what is wrong."""
    said = f"color set {name!r}'s design"
    if not isinstance(value, Mapping) or set(value) != set(DESIGN_FIELDS):
        raise ValueError(
            f"{said} is {value!r}; a design is "
            f'{{"space": "{DESIGN_SPACE}", "gray_lightness": J′, "chroma": C}}, those three '
            f"fields and no other"
        )
    if value["space"] != DESIGN_SPACE:
        raise ValueError(f"{said}'s space is {value['space']!r}; the one space a set's design "
                         f"names is {DESIGN_SPACE!r}")
    lightness, chroma = value["gray_lightness"], value["chroma"]
    if not (_finite_number(lightness) and 0.0 < lightness <= 100.0):
        raise ValueError(f"{said}'s gray_lightness is {lightness!r}; it is a CAM16-UCS J' above 0 "
                         f"and at most 100, the white's")
    if not (_finite_number(chroma) and chroma > 0.0):
        raise ValueError(f"{said}'s chroma is {chroma!r}; it is a CAM16-UCS chroma above 0")
    return {"space": DESIGN_SPACE, "gray_lightness": float(lightness), "chroma": float(chroma)}


@dataclass(frozen=True, slots=True)
class ColorSetLight(Color):
    """**One color of a `ColorSet`, as a light** (the pop-out search plan, Task 2): absolute, so it
    runs on the default black background, where no cone color does. Its chromaticity is the set's
    color -- moved toward the set's apex with all the others where the panel needs it -- and its
    macaque luminance `fraction` times the set's, that of a D65 light at `fraction` times
    `luminance` cd/m² (`realize`). `fraction` may be a parameter (Fade-in's distractors):
    `screen.resolve` binds it, and `check` reads each value it can take.

    **`luminance`, the set's brightness at full** (the PI, 2026-11-07: "15 cd/m² on every rig",
    and "everything should be adjustable in the console"; the pop-out search build's fix round):
    cd/m² of macaque luminance, a number or a setting (`P`) a trainer changes live; `None`, the
    set's own `luminance_cd_m2`. The set is realized once for each value a run draws it at, on
    each panel (`realized`), between trials; `check` reads the whole range it can take.

    **`saturation`, how far it stands from the set's apex** (the console settings design's §6; the
    PI, 2026-11-16: salience "Both, as two choices", a saturation level, gray to full, its
    luminance held): a fraction from 0 to 1, a number or a setting (`P`), hard at both ends (a
    fraction is at most 1, and below 0 it cannot be). **It scales the color's CAM16-UCS chroma at
    a fixed hue** (the PI, 2026-11-18: "Use CAM16-UCS chroma: saturation scales the color's CAM16
    chroma at a fixed hue, matching your generator"; COL-39): its chromaticity is the realized
    color's -- as the set is realized at its luminance (`realize`) -- with its CAM16-UCS (a', b')
    taken toward the set's apex, the apex read at the same J', by `s` (`saturated_xy`), and **its
    macaque luminance, `fraction` times `at()`, is held** (`colorset_xyz`): at 0 it is the set's
    gray whatever its hue, at 1 the color as the set is shown, both exactly. **A saturation between
    may ask for a light the panel cannot show**: the lights of one macaque luminance form a plane in
    CIE XYZ and the panel's gamut meets it in a convex set, which holds the straight segment in xy
    between the apex and the realized color (a chromaticity is a ray from black, and a plane of
    rays through a line meets the plane in a line) -- but a CAM16-UCS hue line is no straight line
    in xy, so a point on it between two lights the panel shows need not be one. **Such a light is
    moved toward the apex in xy by the least share that brings it inside** (`colorset_xy`), as
    `realize` moves a set's colors, its luminance held and none clipped, and `check` warns of it
    (`color-set-desaturated`), at load and live. On the sRGB standard at 5, 15, 26 and 30 cd/m²,
    and on the tests' narrow-green panel, no isohue light needs it at any saturation, read every
    0.01 (computed 2026-11-18)."""

    colorset: ColorSet
    color: str
    fraction: object = 1.0
    luminance: object = None
    saturation: object = 1.0

    def __post_init__(self) -> None:
        if not isinstance(self.colorset, ColorSet):
            raise ValueError(f"a color-set light's colorset is a ColorSet, not {self.colorset!r}")
        if not (isinstance(self.color, str) and self.color in self.colorset.colors):
            raise ValueError(
                f"color set {self.colorset.name!r} has no color {self.color!r}; it has "
                f"{', '.join(self.colorset.colors)}"
            )

    def __repr__(self) -> str:
        at = "" if self.luminance is None else f", luminance={self.luminance!r}"
        pale = "" if self.saturation == 1.0 else f", saturation={self.saturation!r}"
        return (f"ColorSetLight({self.colorset.name!r}, {self.color!r}, "
                f"fraction={self.fraction!r}{at}{pale})")

    def at(self) -> float:
        """The cd/m² of macaque luminance its set is realized at, bound to a number
        (`screen.resolve`; `check` reads each value it can take): its own `luminance`, or its
        set's. Raises `ValueError` for one that is no number above 0."""
        luminance = self.colorset.luminance_cd_m2 if self.luminance is None else self.luminance
        if not (_finite_number(luminance) and luminance > 0.0):
            raise ValueError(
                f"{self}'s luminance is {luminance!r}: a parameter is bound, or read at each value "
                f"it can take, and a color set's luminance is a number of cd/m² above 0"
            )
        return float(luminance)


@dataclass(frozen=True, slots=True)
class Realized:
    """A color set on one panel (`realize`), at one full luminance (`luminance`)."""

    #: Each color's output levels, red, green and blue, each 0 to 1: the primary weights that make
    #: its light, read back through the panel's measured transfer (`exact.inverse_transfer`).
    drive: Mapping[str, tuple[float, float, float]]
    #: The share of its distance from the apex in CIE 1931 xy that every color gave up so all fit:
    #: 0 when the panel shows the set as written.
    desaturation: float
    #: Each color's chromaticity as shown.
    xy: Mapping[str, tuple[float, float]]
    #: Each color's light, CIE XYZ in cd/m².
    xyz: Mapping[str, tuple[float, float, float]]
    #: The cd/m² of macaque luminance it is realized at: the set's own, or a light's
    #: (`ColorSetLight.at`).
    luminance: float = 15.0


#: How finely `realize` finds the shared share: the last width of each color's bisection.
DESATURATION_STEP = 1e-9


def realize(colorset: ColorSet, calibration: Calibration,
            luminance: float | None = None) -> Realized:
    """**A color set on a panel** (the pop-out search spec, §3.2): each color at its chromaticity
    and at the set's macaque luminance on this panel (`macaque_row`). **A panel that cannot show
    them all there** has every color give up the same share of its distance from the apex in xy
    (`Realized.desaturation`), the smallest that brings all of them inside the gamut, so their
    luminance holds and no color is clipped (the spec's "all four lose chroma together, never
    luminance"). At one luminance the lights a panel makes form a convex set, so each color fits from
    its own share to the apex; each share is found by bisection and the largest taken (the plan's
    call). **Raises `ValueError` when the panel cannot show even the apex at that luminance**: no
    loss of chroma helps, and a dimmer set is a person's choice. At load or between trials, never in
    a frame: `colorset_xyz` keeps what it returns. **`luminance`**, the cd/m² of macaque luminance
    to realize it at; `None`, the set's own `luminance_cd_m2`."""
    from wl_xcon import exact

    row = macaque_row(calibration)
    target = colorset.luminance_cd_m2 if luminance is None else float(luminance)
    panel = calibration.id or calibration.measured_on

    def light(xy) -> tuple[float, float, float]:
        x, y = xy
        unit = (x / y, 1.0, (1.0 - x - y) / y)
        per = sum(r * u for r, u in zip(row, unit))
        if not per > 0.0:
            raise ValueError(
                f"on calibration {panel}, chromaticity ({x:g}, {y:g}) of color set "
                f"{colorset.name!r} has no positive macaque luminance"
            )
        return (unit[0] * target / per, target / per, unit[2] * target / per)

    def fits(xy) -> bool:
        return all(-TOLERANCE <= w <= 1.0 + TOLERANCE
                   for w in calibration.weights_of(light(xy)))  # NaN fails closed

    def toward(xy, share: float) -> tuple[float, float]:
        (x, y), (ax, ay) = xy, colorset.apex
        return (x + share * (ax - x), y + share * (ay - y))

    if not fits(colorset.apex):
        raise ValueError(
            f"calibration {panel} cannot show color set {colorset.name!r}'s apex "
            f"({colorset.apex[0]:g}, {colorset.apex[1]:g}) at {target:g} cd/m² of macaque "
            f"luminance, so no loss of chroma brings the set inside its gamut; a lower "
            f"luminance would"
        )
    shares = {}
    for color, xy in colorset.colors.items():
        low, high = 0.0, 1.0
        if fits(xy):
            high = 0.0
        while high - low > DESATURATION_STEP:
            middle = (low + high) / 2.0
            low, high = (low, middle) if fits(toward(xy, middle)) else (middle, high)
        shares[color] = high
    share = max(shares.values())
    xys = {color: toward(xy, share) for color, xy in colorset.colors.items()}
    xyzs = {color: light(xy) for color, xy in xys.items()}
    drive = {}
    for color, xyz in xyzs.items():
        weights = calibration.weights_of(xyz)
        drive[color] = tuple(
            float(exact.inverse_transfer(transfer, min(max(w, 0.0), 1.0)))
            for transfer, w in zip(calibration.transfer, weights))
    return Realized(drive=MappingProxyType(drive), desaturation=share,
                    xy=MappingProxyType(xys), xyz=MappingProxyType(xyzs), luminance=target)


#: Each color set realized on each calibration at each luminance, by the two objects' identities
#: and the luminance, holding both objects, so a frame's `screen.resolve` reads a set's lights
#: rather than realizing it again (the pop-out search build's fix round: "realize the set once per
#: distinct value, cached per panel"): at most `_REALIZED_KEPT`, the oldest forgotten first. A run
#: realizes each value it draws a set at between trials, before the trial's first frame
#: (`taskd.Session._realize`).
_REALIZED: dict = {}
_REALIZED_KEPT = 64


def realized(colorset: ColorSet, calibration: Calibration,
             luminance: float | None = None) -> Realized:
    """`realize`, once per color set, calibration and luminance (`_REALIZED`)."""
    at = colorset.luminance_cd_m2 if luminance is None else float(luminance)
    key = (id(colorset), id(calibration), at)
    kept = _REALIZED.get(key)
    if kept is not None and kept[0] is colorset and kept[1] is calibration:
        return kept[2]
    made = realize(colorset, calibration, at)
    if len(_REALIZED) >= _REALIZED_KEPT:
        _REALIZED.pop(next(iter(_REALIZED)))
    _REALIZED[key] = (colorset, calibration, made)
    return made


#: **The CAM16-UCS lightness a light's saturation is read at in a set that declares no design**
#: (`ColorSet.design`'s `gray_lightness` where it does): the PI's generator's reference gray, J' 65
#: (wl-style's `02-color/isohue_spectrum/isohue.py`, its `J_REF = 65.0`, as isohue's `source` and
#: COL-38 read it), so a set copied without its design reads its saturations as the set it copies
#: does. The builder's call (COL-39).
GRAY_LIGHTNESS = 65.0

#: The bisection's count for the apex's light at a CAM16-UCS lightness (`_apex_ucs`), each halving
#: its scale's bracket, which starts at most twice the white's: 60 halvings leave it far under
#: 1e-12 of the white, colordef's own count for a hue angle's lightness.
_LIGHTNESS_HALVINGS = 60

#: Each chromaticity `saturated_xy` made, by the set's identity, the realized chromaticity and the
#: saturation, holding the set: at most `_SATURATED_KEPT`, the oldest forgotten first, so a frame
#: that binds a light (`screen.resolve`, a demo's page) reads one it was made at between trials.
_SATURATED: dict = {}
_SATURATED_KEPT = 256


def _frame_light(xy, luminance: float) -> tuple[float, float, float]:
    """The light of chromaticity `xy` at `luminance` of macaque luminance on the sRGB standard's
    model (`SRGB_MACAQUE`), CIE XYZ relative to a white of Y 1, CAM16's frame (`cam16`)."""
    x, y = xy
    unit = (x / y, 1.0, (1.0 - x - y) / y)
    per = sum(r * u for r, u in zip(SRGB_MACAQUE, unit))
    if not per > 0.0:
        raise ValueError(f"chromaticity ({x:g}, {y:g}) has no positive macaque luminance")
    return tuple(u * luminance / per for u in unit)


def _apex_ucs(apex, lightness: float) -> tuple[float, float, float]:
    """**The apex's CAM16-UCS J', a' and b' at the lightness `lightness`**: the light of the apex's
    chromaticity whose J' is `lightness`, found by bisection on its scale (J' rises with it)."""
    from wl_xcon import cam16

    x, y = apex
    unit = (x / y, 1.0, (1.0 - x - y) / y)
    low, high = 0.0, 2.0
    while cam16.to_ucs(tuple(high * u for u in unit))[0] < lightness:
        high *= 2.0
        if high > 1e6:
            raise ValueError(f"the apex ({x:g}, {y:g}) reaches no CAM16-UCS J' of {lightness:g}")
    for _ in range(_LIGHTNESS_HALVINGS):
        middle = (low + high) / 2.0
        low, high = ((middle, high) if cam16.to_ucs(tuple(middle * u for u in unit))[0] < lightness
                     else (low, middle))
    return cam16.to_ucs(tuple((low + high) / 2.0 * u for u in unit))


def saturated_xy(colorset: ColorSet, xy, saturation: float) -> tuple[float, float]:
    """**The chromaticity of a light of `colorset` at `saturation`, its color realized at `xy`**
    (the PI, 2026-11-18, "saturation scales the color's CAM16 chroma at a fixed hue"; COL-39):
    the realized color in CAM16-UCS (`cam16`, colour-science 0.4.7's default viewing condition,
    `cam16.VIEWING`), read in the set's design frame -- held at the macaque luminance of CAM16's
    achromatic point at the frame's gray lightness (`design["gray_lightness"]`, or
    `GRAY_LIGHTNESS`), on the sRGB standard's model, as `colordef.gray_ucs` finds the gray -- at
    its J'; the apex at that same J' (`_apex_ucs`); and the color's (a', b') moved toward the
    apex's by `saturation`, `(a', b') = apex + s × (color − apex)`, so its hue angle about the apex
    is unchanged and its chroma is `s` times its own. Only the chromaticity is taken from it.
    **`s = 1` is `xy` and `s = 0` the apex, exactly**, as the formula's own ends. Before any move
    into a panel's gamut (`colorset_xy`). Kept (`_SATURATED`); between trials or at load."""
    from wl_xcon import cam16

    if saturation == 1.0:
        return (float(xy[0]), float(xy[1]))
    if saturation == 0.0:
        return (float(colorset.apex[0]), float(colorset.apex[1]))
    key = (id(colorset), float(xy[0]), float(xy[1]), float(saturation))
    kept = _SATURATED.get(key)
    if kept is not None and kept[0] is colorset:
        return kept[1]
    lightness = (GRAY_LIGHTNESS if colorset.design is None
                 else colorset.design["gray_lightness"])
    gray = sum(r * v for r, v in zip(SRGB_MACAQUE, cam16.from_ucs((lightness, 0.0, 0.0))))
    J, a, b = cam16.to_ucs(_frame_light(xy, gray))
    _, a0, b0 = _apex_ucs(colorset.apex, J)
    X, Y, Z = cam16.from_ucs((J, a0 + saturation * (a - a0), b0 + saturation * (b - b0)))
    total = X + Y + Z
    if not (total > 0.0 and Y > 0.0):
        raise ValueError(
            f"color set {colorset.name!r}'s color at ({xy[0]:g}, {xy[1]:g}) at saturation "
            f"{saturation:g} is no light in CAM16-UCS"
        )
    made = (X / total, Y / total)
    if len(_SATURATED) >= _SATURATED_KEPT:
        _SATURATED.pop(next(iter(_SATURATED)))
    _SATURATED[key] = (colorset, made)
    return made


def colorset_xy(light: ColorSetLight, calibration: Calibration) -> tuple[tuple[float, float], float]:
    """**The chromaticity a color-set light is drawn at on `calibration`, and the share of its
    distance from the apex it gave up there** (`ColorSetLight.saturation`; COL-39): its color as the
    set is realized at its luminance (`realized`, `ColorSetLight.at`) at its saturation
    (`saturated_xy`), and, **where that light is outside the panel's gamut at the set's luminance**,
    moved toward the set's apex in CIE 1931 xy by the least share that brings it inside, found by
    bisection to `DESATURATION_STEP`, as `realize` moves a set's colors -- its luminance held, none
    clipped; the share is 0 where it fits, always at saturation 1 and 0. What the record writes as
    each look's `light_xy` (`record._stimuli`). Each bound to a number first; between trials or at
    load, never in a frame but a demo page's, which reads what was kept (`_SATURATED`)."""
    saturation = light.saturation
    if not _finite_number(saturation) or not 0.0 <= saturation <= 1.0:
        raise ValueError(
            f"{light}'s saturation is {saturation!r}: a parameter is bound, or read at each value "
            f"it can take, and a saturation is a fraction of the way from the set's apex, 0 to 1"
        )
    shown = realized(light.colorset, calibration, light.at())
    realized_xy = shown.xy[light.color]
    if saturation == 1.0:
        return realized_xy, 0.0
    xy = saturated_xy(light.colorset, realized_xy, saturation)
    row = macaque_row(calibration)

    def fits(at) -> bool:
        x, y = at
        unit = (x / y, 1.0, (1.0 - x - y) / y)
        per = sum(r * u for r, u in zip(row, unit))
        if not per > 0.0:
            return False
        light_xyz = tuple(u * shown.luminance / per for u in unit)
        return all(-TOLERANCE <= w <= 1.0 + TOLERANCE
                   for w in calibration.weights_of(light_xyz))  # NaN fails closed

    if fits(xy):
        return xy, 0.0
    (x, y), (ax, ay) = xy, light.colorset.apex

    def toward(share: float) -> tuple[float, float]:
        return (x + share * (ax - x), y + share * (ay - y))

    low, high = 0.0, 1.0
    while high - low > DESATURATION_STEP:
        middle = (low + high) / 2.0
        low, high = (low, middle) if fits(toward(middle)) else (middle, high)
    return toward(high), high


def colorset_xyz(light: ColorSetLight, calibration: Calibration) -> tuple[float, float, float]:
    """CIE XYZ, Y in cd/m², of a color-set light on `calibration`: its color as the set is realized
    there at its luminance (`realized`, `ColorSetLight.at`), times its `fraction`, **at its
    `saturation`, its CAM16-UCS chroma scaled at a fixed hue** (the console settings design's §6;
    the PI, 2026-11-18; COL-39), each bound to a number first (`screen.resolve`; `check` reads each
    value they can take). At saturation 1 the realized light times the fraction, as it always was.
    Otherwise its chromaticity is `colorset_xy`'s -- what each trial line writes as the look's
    `light_xy`, accepted by wl-preproc 2026-11-18 -- and, as a reader computes it from that line
    and the start row's realization alone, the macaque luminance `L = fraction × at()`, and with
    `u = (x/y, 1, (1 − x − y)/y)`, `XYZ = u × L / (macaque_row · u)`, so its macaque luminance is
    held whatever its saturation. **Y is CIE luminance, not macaque luminance** (`macaque_row`): the
    two are equal only for a light of D65's chromaticity. Between trials or at load, never in a
    frame: the realization and each chromaticity are kept (`realized`, `saturated_xy`)."""
    return colorset_light(light, calibration)[1]


def colorset_light(light: ColorSetLight, calibration: Calibration
                   ) -> tuple[tuple[float, float], tuple[float, float, float]]:
    """**A color-set light's chromaticity and its light, from one computation**: `colorset_xy`'s
    chromaticity and `colorset_xyz`'s CIE XYZ in cd/m², which is this function's. `screen` draws
    the XYZ (through `colorset_xyz`), and the record writes both as each look's `light_xy` and
    `light_xyz_cd_m2` (`record._light`; XC-562), so the light a line names is the light the rig
    drew. Raises `ValueError` as either does; between trials or at load, never in a frame."""
    fraction = light.fraction
    if not _finite_number(fraction) or fraction < 0.0:
        raise ValueError(
            f"{light}'s fraction is {fraction!r}: a parameter is bound, or read at each value it "
            f"can take, and a fraction of the set's luminance is a number, 0 or above"
        )
    xy, _ = colorset_xy(light, calibration)
    if light.saturation == 1.0:
        X, Y, Z = realized(light.colorset, calibration, light.at()).xyz[light.color]
        return xy, (fraction * X, fraction * Y, fraction * Z)
    return xy, _held_light(xy, fraction * light.at(), calibration)


def _held_light(xy, luminance: float, calibration: Calibration) -> tuple[float, float, float]:
    """The light of chromaticity `xy` at `luminance` cd/m² of macaque luminance on `calibration`
    (`macaque_row`), CIE XYZ in cd/m²: `u × L / (macaque_row · u)`, `u = (x/y, 1, (1 − x − y)/y)`,
    as `realize` makes each color's, and as a reader of the record makes a look's from its
    `light_xy`. Raises `ValueError` for a chromaticity of no positive macaque luminance there."""
    x, y = xy
    unit = (x / y, 1.0, (1.0 - x - y) / y)
    per = sum(r * u for r, u in zip(macaque_row(calibration), unit))
    if not per > 0.0:
        raise ValueError(
            f"chromaticity ({x:g}, {y:g}) has no positive macaque luminance on calibration "
            f"{calibration.id or calibration.measured_on}"
        )
    return (unit[0] * luminance / per, luminance / per, unit[2] * luminance / per)


def srgb_hex(xyz) -> str:
    """**A light as a swatch on the sRGB standard** (`SRGB`; the console settings design's §6): CIE
    XYZ in cd/m² as the `#rrggbb` an sRGB screen shows it at, its white the standard's 80 cd/m²
    (`SRGB_WHITE_CD_M2`), each primary's weight clipped to [0, 1] and encoded by the sRGB curve
    (the inverse of `_srgb_fraction`) to 8 bits. **Approximate on any panel not measured**, and the
    console says so: what the rig draws is decided by its measured panel, never by this."""
    levels = []
    for weight in SRGB.weights_of(xyz):
        weight = min(max(float(weight), 0.0), 1.0) if weight == weight else 0.0
        level = (12.92 * weight if weight <= 0.0031308
                 else 1.055 * weight ** (1.0 / 2.4) - 0.055)
        levels.append(min(max(round(level * 255.0), 0), 255))
    return "#" + "".join(f"{level:02x}" for level in levels)


#: A calibration record's fields, each required and no other but `RECORD_OPTIONAL` (Question 4:
#: one JSON file per measured calibration).
RECORD_FIELDS = ("id", "measured_on", "observer", "primaries", "background", "transfer")
#: The one field a record may leave out (engine build A2): its primaries' spectra, without which it
#: converts no cone color (`Calibration.cones`). Given, it is never `null`.
RECORD_OPTIONAL = ("spectra",)
_CHANNELS = ("red", "green", "blue")

#: The longest id a record may carry: the rig file, `config.json`, every run's start row and
#: every frame name it, and the calibration-age warning quotes it in a sentence the page's
#: open sends back (`link.NOTE_LIMIT`, Call 25), so it is bounded where it is read.
ID_LIMIT = 64

#: The largest record file read, in bytes: 1 MiB. A record holding the sRGB table at all 1024
#: levels on each channel is 132,160 bytes (224,472 indented; computed 2026-10-08), and the
#: bound keeps a mistaken path to a large regular file from being read whole. A pipe, a device
#: or a directory is never read at all (`_kind`): opening a named pipe to read waits for a
#: writer, which no size bound reaches.
RECORD_LIMIT = 1024 * 1024


def _kind(mode: int) -> str:
    """What a file that is not a regular file is, in words, for the refusal."""
    for test, said in (
        (stat.S_ISFIFO, "a named pipe"),
        (stat.S_ISDIR, "a directory"),
        (stat.S_ISCHR, "a character device"),
        (stat.S_ISBLK, "a block device"),
        (stat.S_ISSOCK, "a socket"),
    ):
        if test(mode):
            return said
    return "a special file"


def read_calibration(path) -> Calibration:
    """A measured calibration from its record (engine spec §12.6: "records committed per rig
    under docs/measurements/<rig>/, each with an id"). **Fills in nothing**: a missing field,
    a field a record does not have or gives twice, or a value that is not what its field holds
    raises `ValueError` naming it, as does a file over `RECORD_LIMIT` or nested too deep to
    parse; a file that cannot be read raises `OSError`. Reading it runs no code, unlike the
    rig's and the animal's Python files. Its one optional field, `spectra` (engine build A2), is
    read when given and never filled in when not.

    **Only a regular file is read** (the engine B final review): anything else -- a named
    pipe, a directory, a device -- raises `ValueError` saying what it is, before a byte is
    read. Opened without waiting (`O_NONBLOCK`) and asked through that descriptor, so a named
    pipe with no writer never holds `wlx taskd` at its start, and the file checked is the file
    read. Like every refusal here it leaves the path to its caller, which names it
    (`cli._load_calibration`)."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        mode = os.fstat(descriptor).st_mode
        if not stat.S_ISREG(mode):
            raise ValueError(
                f"it is {_kind(mode)}, not a regular file, so it was not read; a calibration "
                f"record is a JSON file"
            )
        file = os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise
    with file:
        raw = file.read(RECORD_LIMIT + 1)
    if len(raw) > RECORD_LIMIT:
        raise ValueError(
            f"it is larger than {RECORD_LIMIT} bytes (1 MiB), which no calibration record needs"
        )
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_once_each)
    except (json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f"it is not JSON ({error})") from error
    if not isinstance(data, dict):
        raise ValueError("a calibration record is one JSON object")
    missing = [name for name in RECORD_FIELDS if name not in data]
    if missing:
        raise ValueError(f"it has no {', '.join(missing)}")
    extra = sorted(set(data) - set(RECORD_FIELDS) - set(RECORD_OPTIONAL))
    if extra:
        raise ValueError(f"it has {', '.join(extra)}, which a calibration record does not")
    for name in ("id", "measured_on", "observer"):
        if not isinstance(data[name], str):
            raise ValueError(f"its {name} is text")
    if not data["id"].strip():
        raise ValueError("its id is empty")
    if len(data["id"]) > ID_LIMIT:
        raise ValueError(f"its id is at most {ID_LIMIT} characters, and this one is {len(data['id'])}")
    # The terminal, the page and every frame quote the id: a control character or a stray
    # space there garbles or misleads.
    if data["id"] != data["id"].strip():
        raise ValueError(f"its id {data['id']!r} begins or ends with whitespace")
    if not data["id"].isprintable():
        raise ValueError(f"its id {data['id']!r} holds a character that does not print")
    primaries = _channels(data["primaries"], "primaries")
    transfer = _channels(data["transfer"], "transfer")
    return Calibration(
        red=_light(primaries["red"], "red primary"),
        green=_light(primaries["green"], "green primary"),
        blue=_light(primaries["blue"], "blue primary"),
        background=_light(data["background"], "background"),
        transfer=tuple(_table(transfer[c], f"{c} transfer") for c in _CHANNELS),
        observer=data["observer"],
        measured_on=data["measured_on"],
        id=data["id"],
        spectra=_spectra(data["spectra"]) if "spectra" in data else None,
    )


def _spectra(value: object) -> Spectra:
    """A record's `spectra`: `nm`, `red`, `green` and `blue`, each once, each a list of numbers,
    held to what `Spectra` holds them to."""
    names = ("nm", *_CHANNELS)
    if not isinstance(value, dict) or sorted(value) != sorted(names):
        raise ValueError("its spectra name nm, red, green and blue, each once")
    for name in names:
        if not (isinstance(value[name], list) and all(_finite_number(v) for v in value[name])):
            raise ValueError(f"its spectra's {name} is a list of numbers")
    try:
        return Spectra(**{name: tuple(float(v) for v in value[name]) for name in names})
    except ValueError as refused:
        raise ValueError(f"its spectra: {refused}") from refused


def _once_each(pairs: list) -> dict:
    """A JSON object whose every name is given once, at every level: otherwise the last of two
    `"id"`s or two `"red"`s would silently win."""
    named: dict = {}
    for name, value in pairs:
        if name in named:
            raise ValueError(f"it gives {name!r} twice, and a record gives each name once")
        named[name] = value
    return named


def _channels(value: object, what: str) -> dict:
    if not isinstance(value, dict) or sorted(value) != sorted(_CHANNELS):
        raise ValueError(f"its {what} name red, green and blue, each once")
    return value


def _light(value: object, what: str) -> xyY:
    if not (isinstance(value, list) and len(value) == 3 and all(_finite_number(v) for v in value)):
        raise ValueError(f"its {what} is three numbers, x, y and Y")
    return xyY(*(float(v) for v in value))


def _table(value: object, what: str) -> Transfer:
    if not (isinstance(value, list) and all(isinstance(p, list) and len(p) == 2 for p in value)):
        raise ValueError(f"its {what} is a list of [level, fraction] pairs")
    try:
        return Transfer(levels=tuple(p[0] for p in value), fractions=tuple(p[1] for p in value))
    except ValueError as refused:
        raise ValueError(f"its {what}: {refused}") from refused


#: The highest output code of a 10-bit output (spec §7.8: "Output is 10-bit").
TEN_BIT = 1023


def _srgb_fraction(level: float) -> float:
    """The sRGB standard's transfer, from output level to linear light. **The 0.04045
    threshold is IEC 61966-2-1's as commonly quoted; the IEC standard itself was not opened,
    so it is UNVERIFIED.** W3C's "A Standard Default Color Space for the Internet - sRGB",
    version 1.10 (https://www.w3.org/Graphics/Color/sRGB.html, read 2026-10-08), uses 0.03928
    (its equations 1.7a-b, printed as images), and its own note says the IEC standard
    corrected "a small numerical error caused by rounding error"; between the two thresholds
    the two branches differ by under 1e-6 of full scale (computed 2026-10-08)."""
    return level / 12.92 if level <= 0.04045 else ((level + 0.055) / 1.055) ** 2.4


#: The sRGB curve at each 10-bit level: the default calibration's transfer, every channel.
SRGB_TRANSFER = Transfer(
    levels=tuple(code / TEN_BIT for code in range(TEN_BIT + 1)),
    fractions=tuple(_srgb_fraction(code / TEN_BIT) for code in range(TEN_BIT + 1)),
)

#: The default calibration's white, cd/m²: the sRGB standard's reference luminance level
#: (W3C sRGB version 1.10, Table 0.1, "80 cd/m2", read 2026-10-08). The PI's answer to
#: Question 1 of the engine B plan.
SRGB_WHITE_CD_M2 = 80.0


def _srgb_primaries(white: float) -> tuple[xyY, xyY, xyY]:
    """The sRGB primaries' chromaticities, each at the luminance that makes full drive on all
    three the standard's D65 white at `white` cd/m² -- **solved, not the rounded 0.2126,
    0.7152 and 0.0722**, whose white misses D65 by 2e-4 and would be refused as out of gamut
    by `TOLERANCE` (computed 2026-10-08)."""
    chromaticities = ((0.64, 0.33), (0.30, 0.60), (0.15, 0.06))
    unit = [_XYZ(xyY(x, y, 1.0)) for x, y in chromaticities]
    luminances = _solve3(unit, _XYZ(xyY(D65[0], D65[1], white)))
    return tuple(xyY(x, y, Y) for (x, y), Y in zip(chromaticities, luminances))


_RED, _GREEN, _BLUE = _srgb_primaries(SRGB_WHITE_CD_M2)

#: **The default calibration** (engine spec §7.1; the PI, N§4 batch 1: "Standard sRGB"): the
#: panel in its sRGB mode, and the published standard's primaries and D65 white (W3C sRGB
#: version 1.10, Table 0.2, read 2026-10-08) and its transfer curve (`_srgb_fraction`).
#: How closely the panel follows it is UNVERIFIED until measured, and the warnings list says
#: so. Its background is black, the default background (spec §7.5).
SRGB = Calibration(
    red=_RED,
    green=_GREEN,
    blue=_BLUE,
    background=xyY(D65[0], D65[1], 0.0),
    transfer=(SRGB_TRANSFER,) * 3,
    observer="CIE 1931 2° (the sRGB standard's)",
    measured_on="",
    id="srgb-standard",
    standard=True,
)
