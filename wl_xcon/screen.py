"""The screen description: everything on the animal's screen, resolved to numbers
(engine spec §3.3; build A1).

`resolve` is the one place a task's declarations become something to draw: parameters
bound, named kinds expanded into `look` blocks, an `Array` into an `Item` per object, each eye's
direction computed (disparity, then the vergence offset), colors turned into CIE XYZ, a cone
color against the background through the session's calibration (engine build A2) and a color
set's light as its set is realized on that calibration (the pop-out search plan, Task 2).
Its consumers -- the exact drawer and demo mode now; the display process (build E), the screen log
(build F) and the simulated animal (build C) later -- read the `Screen` and nothing else. It is
versioned like telemetry: `SCHEMA`. **Demo mode's is the first `Screen` to cross a process
boundary** (its design §3.9): a demo's world publishes it whole in a `link.Drawn`, in the wire form
`to_wire` gives and `from_wire` reads back, each block by its class name from a closed list
(`WIRE_KINDS`) and a `Screen` of another schema refused; the display process's reader (build E) will
check the same number.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields, replace

from wl_xcon import look
from wl_xcon.geometry import shown_direction
from wl_xcon.photometry import (
    CONE_COLORS, D65, ColorSetLight, Gray, Michelson, Weber, colorset_xyz, cone_xyz, to_xyz, xyY,
)
from wl_xcon.task import (
    BETWEEN_GRAY, BETWEEN_OWN, BETWEEN_TRIALS, BETWEEN_TRIALS_GRAY, Annulus, Array, Bar, Blank,
    Cross, Disc, Gabor, Grating, P, Polygon, Scaled, Square, _value, position_of, size_at,
)
from wl_xcon.tokens import TokenRow

SCHEMA = 1
_BLACK = (0.0, 0.0, 0.0)

#: The combinations that draw none of a stimulus's own light (engine spec §4.4): a window
#: shows what is below it only inside it, a scotoma hides it there. Its fill's light is
#: never read, so it may have none (the A1 follow-ups' call 3, XC-257); `check` holds it to
#: no light rule either.
LIGHTLESS = ("window", "scotoma")


class NotYetDrawable(ValueError):
    """Something a later build of the engine draws, named with that build."""


@dataclass(frozen=True, slots=True)
class ResolvedFlat:
    """A flat fill's light: absolute, or a contrast against the eye's background. Neither
    on a window or a scotoma (`LIGHTLESS`), which draws no light of its own."""

    #: An absolute light.
    xyz: tuple[float, float, float] | None
    #: Or a contrast against the eye's background.
    weber: float | None


@dataclass(frozen=True, slots=True)
class ResolvedGrating:
    """A sine grating with every parameter bound to a number, but for the light a window or a
    scotoma (`LIGHTLESS`) never draws: there `michelson` is `None`, and `mean_xyz` unread."""

    sf: float
    phase: float
    tf: float
    #: `None` on a window or a scotoma (`LIGHTLESS`), which draws no light of its own.
    michelson: float | None
    #: `None`: what is behind it; and on a window or a scotoma, unread.
    mean_xyz: tuple[float, float, float] | None


@dataclass(frozen=True, slots=True)
class ResolvedOutline:
    """An outline's width and light."""

    width: float
    xyz: tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class Item:
    """One thing on the screen, every field a number."""

    #: `"<stimulus>"`, or `"<array>.<i>"` for an array's objects.
    name: str
    #: (order shown, index within its array).
    order: tuple[int, int]
    layer: int
    combine: str
    opacity: float
    eye: str
    #: Each eye's own direction, degrees, after the vergence offset.
    at_left: tuple[float, float]
    at_right: tuple[float, float]
    orientation: float
    #: A `look.Shape`, every field a number.
    shape: object
    fill: ResolvedFlat | ResolvedGrating
    #: A `look.Edge`, every field a number, `applies` resolved.
    edge: object
    outline: ResolvedOutline | None
    onset_frame: int


@dataclass(frozen=True, slots=True)
class Screen:
    """Everything on the animal's screen at one frame."""

    setup: str
    periphery: str
    background_left: tuple[float, float, float]
    background_right: tuple[float, float, float]
    #: Sorted by (layer, order).
    items: tuple[Item, ...]
    frame: int
    frame_period: float
    schema: int = SCHEMA


def _num(value, values) -> float:
    return float(_value(value, values))


def _bind(block, values, at=None):
    """`block` with every parameter in it bound to a number. **A size scaled by eccentricity**
    (`task.Scaled`, a person's form for a size setting; the console settings design's §5) is bound
    at `at`, the item's own cyclopean place, as `task.size_at` gives it there: where a fixed size
    is bound, from the values made between trials, never at an average."""
    changes = {}
    for f in fields(block):
        v = getattr(block, f.name)
        if isinstance(v, P):
            bound = _value(v, values)
            changes[f.name] = (size_at(bound, at) if isinstance(bound, Scaled) and at is not None
                               else float(bound))
        elif isinstance(v, tuple):
            changes[f.name] = tuple(tuple(_num(c, values) for c in point) for point in v)
    return replace(block, **changes) if changes else block


#: What `_Lights` holds for its background when the two eyes' differ: a cone color has no one
#: background to be converted against there, and `check` refuses it at load.
_TWO_BACKGROUNDS = "the two eyes' backgrounds differ"
#: What `_Lights.cache` holds for no color yet.
_UNKEPT = object()


def _absolute(color, values) -> xyY | None:
    """An absolute light, its parameters bound, as `xyY`; `None` stays `None` (black). A cone
    color is not one: a background is what it is relative to, and `check` refuses one there."""
    if isinstance(color, P):
        color = _value(color, values)
    if color is None:
        return None
    if isinstance(color, Gray):
        return xyY(D65[0], D65[1], _num(color.cd_m2, values))
    if isinstance(color, xyY):
        return xyY(_num(color.x, values), _num(color.y, values), _num(color.Y, values))
    raise ValueError(f"a background is an absolute light, Gray or xyY, and {color} is not")


@dataclass(frozen=True, slots=True)
class _Lights:
    """How this trial's colors become CIE XYZ: an absolute one as itself, a cone color against
    the background both eyes share, through `calibration` (engine build A2), and a color set's
    light as its set is realized on `calibration` (`photometry.colorset_xyz`; the pop-out search
    plan, Task 2), once per set and calibration, not per frame."""

    values: dict
    calibration: object
    #: The background both eyes see, as `xyY`; `None` for black; `_TWO_BACKGROUNDS` when the
    #: eyes' differ.
    background: object
    #: **Each color's light, by the color as the task gives it** (XC-315, XC-498), for these values,
    #: this background and this calibration, which a `_Lights` holds fixed: a color met again
    #: converts nothing, so a cone color's `cone_xyz` and a color-set light's binding
    #: (`dataclasses.replace`) run once for each distinct color. One for each `resolve`, and one
    #: for a whole trial in a `Resolver`. `None`: nothing kept.
    cache: dict | None = None

    def xyz(self, color):
        """CIE XYZ of `color`, its parameters bound; `None` stays `None`. Kept in `cache`, by
        `color` itself, where it can be a key (every color block is; a value that cannot is simply
        converted each time)."""
        cache = self.cache
        if cache is not None:
            try:
                made = cache.get(color, _UNKEPT)
            except TypeError:
                return self._xyz(color)
            if made is _UNKEPT:
                made = cache[color] = self._xyz(color)
            return made
        return self._xyz(color)

    def _xyz(self, color):
        values = self.values
        if isinstance(color, P):
            color = _value(color, values)
        if color is None:
            return None
        if isinstance(color, (Gray, xyY)):
            return to_xyz(_absolute(color, values))
        if isinstance(color, CONE_COLORS):
            if self.calibration is None:
                raise ValueError(f"{color} converts through a calibration, and none was given")
            if self.background == _TWO_BACKGROUNDS:
                raise ValueError(f"{color} is relative to the background, and {_TWO_BACKGROUNDS}")
            bound = type(color)(*(_num(getattr(color, f.name), values) for f in fields(color)))
            return cone_xyz(bound, self.calibration, self.background or xyY(*D65, 0.0))
        if isinstance(color, ColorSetLight):
            if self.calibration is None:
                raise ValueError(f"{color} is realized on a calibration, and none was given")
            luminance = None if color.luminance is None else _num(color.luminance, values)
            # Its saturation bound with its fraction and luminance (the console settings design's
            # §6): toward the set's apex, its macaque luminance held.
            return colorset_xyz(replace(color, fraction=_num(color.fraction, values),
                                        luminance=luminance,
                                        saturation=_num(color.saturation, values)),
                                self.calibration)
        raise ValueError(f"{color!r} is not a color; `check` refuses it at load (bad-block)")


def _contrast(contrast, kind, values):
    """A contrast's value, in the convention `kind` its fill takes. A flat light takes a
    color or a Weber contrast in every build; a pattern's other conventions arrive with
    the pattern fills (engine build A3). The checker refuses both at load
    (`contrast-convention`)."""
    if isinstance(contrast, P):
        contrast = _value(contrast, values)
    if contrast is None:
        return None
    if type(contrast) is not kind:
        if kind is Weber:
            raise ValueError(
                f"a flat light takes a color or a Weber contrast, never "
                f"{type(contrast).__name__}, which describes a pattern about its mean"
            )
        raise NotYetDrawable(
            f"{type(contrast).__name__} contrast on a sine grating is drawn with the pattern "
            f"fills, in engine build A3; this build draws {kind.__name__}"
        )
    return _num(contrast.value, values)


def as_look(looks, values) -> look.Look:
    """A named kind expanded into blocks; a `Look` as it is.

    `Disc` is a circle, `Square` and `Bar` rectangles (a bar long along its orientation),
    `Cross` a cross, `Polygon` a regular polygon, `Annulus` a ring, each one flat light.
    `Gabor` is a sine grating in a Gaussian envelope cut at `look.GABOR_CUTOFF_SIGMAS`;
    `Grating` one in a hard circular aperture. Every other kind is a later build's.
    """
    if isinstance(looks, P):
        looks = _value(looks, values)
    if isinstance(looks, look.Look):
        return looks

    def flat(shape, orientation=0.0):
        return look.Look(shape=shape, fill=look.Flat(color=looks.color, contrast=looks.contrast),
                         orientation=orientation)

    if isinstance(looks, Disc):
        return flat(look.Circle(size=looks.size))
    if isinstance(looks, Square):
        return flat(look.Rect(width=looks.size, height=looks.size))
    if isinstance(looks, Bar):
        return flat(look.Rect(width=looks.length, height=looks.width), looks.orientation)
    if isinstance(looks, Cross):
        return flat(look.Cross(size=looks.size, thickness=looks.thickness))
    if isinstance(looks, Polygon):
        return flat(look.RegularPolygon(sides=looks.sides, size=looks.size), looks.orientation)
    if isinstance(looks, Annulus):
        return flat(look.Ring(inner=looks.inner, outer=looks.outer))
    if isinstance(looks, (Gabor, Grating)) and looks.color is not None:
        raise NotYetDrawable(
            "a named grating's color is drawn with the pattern fills, in engine build A3; a "
            "luminance grating about a colored mean is a Look with a SineGrating mean")
    if isinstance(looks, Gabor):
        sigma = _num(looks.sigma, values)
        return look.Look(
            shape=look.Circle(size=2 * look.GABOR_CUTOFF_SIGMAS * sigma),
            fill=look.SineGrating(sf=looks.sf, phase=looks.phase, contrast=looks.contrast),
            edge=look.GaussianEdge(sigma=sigma),
            orientation=looks.orientation,
        )
    if isinstance(looks, Grating):
        return look.Look(
            shape=look.Circle(size=looks.aperture),
            fill=look.SineGrating(sf=looks.sf, phase=looks.phase, contrast=looks.contrast),
            orientation=looks.orientation,
        )
    later = "A4" if type(looks).__name__ in ("Picture", "Movie") else "A3"
    raise NotYetDrawable(f"{type(looks).__name__} is drawn in engine build {later}")


def _drift(fill, values, orientation) -> float:
    """The drawer's signed speed: `fill.tf`, positive toward the bars' local +y (the
    orientation + 90 degrees), negative the other way. `direction` must be across the bars
    (spec §5.1; PI, 2026-10-07), and `check` refuses one that is not at load."""
    tf = _num(fill.tf, values)
    if tf < 0.0:
        raise ValueError(f"a grating's tf is a speed, never negative (got {tf:g}); "
                         f"`direction` says which way it drifts")
    if fill.direction is None:
        return tf
    direction = _num(fill.direction, values)
    turn = math.radians(direction - (orientation + 90.0))
    if abs(math.sin(turn)) > 1e-9:
        # Every direction named from 0° to 360° as printed (`geometry.shown_direction`; the PI,
        # 2026-10-30), so what prints as 360 is 0.
        printed = [float(f"{shown_direction(d):g}")
                   for d in (direction, orientation + 90.0, orientation + 270.0)]
        shown = [f"{shown_direction(d):g}" for d in printed]
        raise ValueError(f"a grating's drift direction {shown[0]} degrees is not across the "
                         f"bars: with orientation {orientation:g} it is {shown[1]} or {shown[2]}")
    return tf if math.cos(turn) > 0.0 else -tf


def _fill(fill, lights, orientation=0.0, lit=True):
    """A fill with every parameter bound. `lit` is false on a window or a scotoma
    (`LIGHTLESS`), which draws none of its own light: there its light is not read, so it may
    have none, and a flat fill resolves to no light and a grating to its bars alone."""
    values = lights.values
    if isinstance(fill, look.Flat):
        if not lit:
            return ResolvedFlat(xyz=None, weber=None)
        resolved = ResolvedFlat(xyz=lights.xyz(fill.color),
                                weber=_contrast(fill.contrast, Weber, values))
        if resolved.xyz is None and resolved.weber is None:
            raise ValueError("a flat fill with neither a color nor a contrast has no light")
        return resolved
    if isinstance(fill, look.SineGrating):
        michelson = _contrast(fill.contrast, Michelson, values) if lit else None
        if lit and michelson is None:
            raise ValueError("a grating with no contrast is its mean alone")
        return ResolvedGrating(sf=_num(fill.sf, values), phase=_num(fill.phase, values),
                               tf=_drift(fill, values, orientation), michelson=michelson,
                               mean_xyz=lights.xyz(fill.mean) if lit else None)
    raise NotYetDrawable(f"{type(fill).__name__} is drawn in engine build A3")


def _position(value, values) -> tuple[float, float]:
    """A position in any form a task writes it, as per-axis degrees (`task.position_of`)."""
    return position_of(value, values)


def _eyes(stimulus, values, geometry, place, center):
    """Each eye's own direction, in degrees (engine spec §5.4): per-eye positions as
    given; otherwise the left eye at `x − d/2 + v` and the right at `x + d/2 − v`, `v`
    the vergence offset (zero in direct view), `(x, y)` the item's cyclopean `center`. `place`
    takes the stimulus's position to the item's: itself, or an array's object on its true circle
    about it (`Array.positions`)."""
    if stimulus.eye != "both" and geometry.view != "stereoscope":
        raise ValueError(f"{stimulus.name!r} is shown to the {stimulus.eye} eye only outside "
                         f"the stereoscope")
    if stimulus.at_left is not None:
        if geometry.view != "stereoscope":
            raise ValueError(f"{stimulus.name!r} has per-eye positions outside the stereoscope")
        return (place(_position(stimulus.at_left, values)),
                place(_position(stimulus.at_right, values)))
    x, y = center
    d = _num(stimulus.disparity, values)
    if d and geometry.view != "stereoscope":
        raise ValueError(f"{stimulus.name!r} has a disparity outside the stereoscope")
    v = geometry.vergence_half_deg
    return (x - d / 2 + v, y), (x + d / 2 - v, y)


def _edge(edge, fill, lit, name):
    """An edge with `applies` resolved. Only a pattern that draws its own light has a
    contrast for the edge to shape; a flat light's edge fades its light, and a window's or
    a scotoma's, whatever its fill, shapes what shows through it (call 5: a Gabor-shaped
    window is a Gaussian aperture). `check` refuses `"contrast"` on either at load
    (`bad-block`); this is the backstop for input it never saw, as `_drift` is."""
    patterned = lit and isinstance(fill, ResolvedGrating)
    if edge.applies is None:
        return replace(edge, applies="contrast" if patterned else "opacity")
    if edge.applies == "contrast" and not patterned:
        what = "a flat light" if lit else "a window or a scotoma"
        raise ValueError(f"{name!r}'s edge applies to 'contrast', and {what} has no contrast of "
                         f"its own for it to shape; it applies to 'opacity'")
    return edge


def _item(stimulus, name, order, looks, place, lights, geometry, onset) -> Item:
    values = lights.values
    expanded = as_look(looks, values)
    orientation = _num(expanded.orientation, values)
    lit = stimulus.combine not in LIGHTLESS
    fill = _fill(expanded.fill, lights, orientation, lit=lit)
    edge = _edge(_bind(expanded.edge, values), fill, lit, name)
    outline = None
    if expanded.outline is not None:
        outline = ResolvedOutline(width=_num(expanded.outline.width, values),
                                  xyz=lights.xyz(expanded.outline.color))
        if outline.xyz is None:
            raise ValueError(f"{name!r}'s outline has no light; an outline is drawn in a color")
    # The item's own cyclopean place (its `at`, an array's object on its ring about it), where a
    # size scaled by eccentricity is bound (`_bind`) and each eye's direction is taken from.
    center = place(_position(stimulus.at, values))
    at_left, at_right = _eyes(stimulus, values, geometry, place, center)
    return Item(
        name=name, order=order, layer=stimulus.layer, combine=stimulus.combine,
        opacity=_num(stimulus.opacity, values), eye=stimulus.eye,
        at_left=at_left, at_right=at_right,
        orientation=orientation,
        shape=_bind(expanded.shape, values, center), fill=fill, edge=edge, outline=outline,
        onset_frame=onset,
    )


def _items(stimulus, order, lights, geometry, onset) -> list[Item]:
    values = lights.values
    looks = _value(stimulus.looks, values) if isinstance(stimulus.looks, P) else stimulus.looks
    if isinstance(looks, Blank):
        return []
    if isinstance(looks, Array):
        # Each object on the array's true circle about the position it is drawn from, each eye's
        # own where it has one; the ring is computed once a position.
        rings: dict = {}

        def object_at(i):
            def place(center):
                if center not in rings:
                    rings[center] = looks.positions(values, center)
                return rings[center][i]
            return place

        # **A place left empty** (a `Blank` among its looks; the pop-out revision's Task 4) draws
        # no item, as a `Blank` stimulus draws none; its neighbors stay where they are.
        drawn = []
        for i in range(int(_value(looks.n, values))):
            own = looks.object_looks(i, values)
            if isinstance(_value(own, values) if isinstance(own, P) else own, Blank):
                continue
            drawn.append(_item(stimulus, f"{stimulus.name}.{i}", (order, i), own, object_at(i),
                               lights, geometry, onset))
        return drawn
    if isinstance(looks, TokenRow):
        # **The row of tokens** (`tokens.TokenRow`; the reward structure plan's Task 18): each token
        # an item at its own place along the row from the position it is drawn from, its size bound
        # there, as an array's objects are; a row of none draws nothing.
        rows: dict = {}

        def token_at(i):
            def place(center):
                if center not in rows:
                    rows[center] = looks.positions(center)
                return rows[center][i]
            return place

        return [_item(stimulus, f"{stimulus.name}.{i}", (order, i), looks.looks, token_at(i),
                      lights, geometry, onset) for i in range(looks.n)]
    return [_item(stimulus, stimulus.name, (order, 0), looks, lambda center: center, lights,
                  geometry, onset)]


def resolve(visible, values, trial, geometry, *, frame_period, frame=0, onsets=None,
            calibration=None) -> Screen:
    """The screen as `visible` and `values` make it at `frame`. `visible` keeps the order
    stimuli were shown (the trial loop's `dict`), which breaks ties within a layer;
    `onsets` gives each stimulus's first frame, from which drift is timed. **A cone color
    (`DKL`, `ConeContrast`) converts against the background through `calibration`** (engine
    build A2), so a trial with one needs it; the screen description itself stays CIE XYZ."""
    left, right, lights = _backgrounds(trial, values, calibration)
    items: list[Item] = []
    for order, stimulus in enumerate(visible.values()):
        items.extend(_items(stimulus, order, lights, geometry, (onsets or {}).get(stimulus.name, 0)))
    return _screen(trial, geometry, left, right, items, frame, frame_period)


def _backgrounds(trial, values, calibration):
    """Each eye's background, as `xyY` (`None`: black), and the `_Lights` this trial's colors
    convert through at `values`, its cache new."""
    base = _absolute(trial.background, values)
    left = _absolute(trial.background_left, values) or base
    right = _absolute(trial.background_right, values) or base
    shared = left if left == right else _TWO_BACKGROUNDS
    return left, right, _Lights(values=values, calibration=calibration, background=shared, cache={})


def _screen(trial, geometry, left, right, items: list, frame, frame_period) -> Screen:
    """The `Screen` of `items`, sorted by (layer, order) as `resolve` sorts them."""
    items.sort(key=lambda i: (i.layer, i.order))
    return Screen(setup=geometry.view, periphery=trial.periphery,
                  background_left=to_xyz(left) if left else _BLACK,
                  background_right=to_xyz(right) if right else _BLACK,
                  items=tuple(items), frame=frame, frame_period=frame_period)


class Resolver:
    """**`resolve` for one trial, kept** (build E's Task 6; XC-315, XC-498): built between
    trials for its trial, the session's field (`geometry`), its calibration and its frame period,
    and asked on each frame the display changes (`display.Paced`), never on one it does not.
    `resolve(visible, values, frame, onsets)` gives the `Screen` `screen.resolve` gives for the same
    arguments, and keeps two things for the rest of the trial: **each color's light** (`_Lights.cache`,
    by the color, for these values, this background and this calibration), so a cone color converts
    once and a color-set light is bound once whatever the frames ask; and **each stimulus's items**,
    by the stimulus object shown, its place in the order shown and its first frame, so a stimulus
    still up when another comes on or goes off is not resolved again. An `Update` shows a new
    object (`run._apply`), which resolves afresh. Values other than the last asked about start both
    afresh: a trial's values are one dict for the whole trial, so within one nothing is dropped."""

    def __init__(self, trial, geometry, calibration, frame_period: float) -> None:
        self.trial = trial
        self.geometry = geometry
        self.calibration = calibration
        self.frame_period = frame_period
        self._values: object = None
        self._backgrounds: tuple = (None, None, None)
        #: Each stimulus's items, by its object's id: `(stimulus, order, onset, items)`, the object
        #: held so its id is never another's.
        self._items: dict = {}

    def resolve(self, visible, values, frame: int = 0, onsets=None) -> Screen:
        """`screen.resolve(visible, values, trial, geometry, frame_period=..., frame=frame,
        onsets=onsets, calibration=...)`, from what this trial has resolved already."""
        if values is not self._values:
            self._values = values
            self._backgrounds = _backgrounds(self.trial, values, self.calibration)
            self._items = {}
        left, right, lights = self._backgrounds
        kept = self._items
        geometry = self.geometry
        items: list[Item] = []
        for order, stimulus in enumerate(visible.values()):
            onset = (onsets or {}).get(stimulus.name, 0)
            was = kept.get(id(stimulus))
            if was is not None and was[0] is stimulus and was[1] == order and was[2] == onset:
                items.extend(was[3])
                continue
            made = _items(stimulus, order, lights, geometry, onset)
            kept[id(stimulus)] = (stimulus, order, onset, made)
            items.extend(made)
        return _screen(self.trial, geometry, left, right, items, frame, self.frame_period)

    def between(self, values, frame: int = 0) -> Screen:
        """**The screen between trials** (`display.Paced.ended`; DISP-35): nothing on it, and
        `between_lights(trial, values)` its backgrounds -- what every task's console setting
        `task.BETWEEN_TRIALS` says at `values` (the PI, 2026-11-21)."""
        left, right = between_lights(self.trial, values)
        return _screen(self.trial, self.geometry, left, right, [], frame, self.frame_period)


def between_lights(trial, values) -> tuple:
    """**Each eye's light between trials**, as `xyY` (`None`: black), by every task's console
    setting (`task.BETWEEN_TRIALS`; DISP-35, the PI, 2026-11-21): `BETWEEN_GRAY`, a `Gray` at
    `task.BETWEEN_TRIALS_GRAY` for both eyes; `BETWEEN_OWN`, the trial's own `Trial.between`,
    bound at `values`, for both eyes; else, and for a trial that declares none, the trial's
    backgrounds, each eye's (`BETWEEN_BACKGROUND`: exactly the screen between trials before it
    was a setting). **Where `values` holds no word for it**, as a bare trial's do, the trial's own
    where it declares one, else its backgrounds: the setting's start (`task.between_settings`)."""
    chosen = values.get(BETWEEN_TRIALS, BETWEEN_OWN)
    if chosen == BETWEEN_GRAY:
        light = _absolute(Gray(values.get(BETWEEN_TRIALS_GRAY, 0.0)), values)
        return light, light
    if chosen == BETWEEN_OWN and trial.between is not None:
        light = _absolute(trial.between, values)
        return light, light
    left, right, _ = _backgrounds(trial, values, None)
    return left, right


# --- The wire (demo mode design §3.9) ---------------------------------------------------------

#: **Every block a `Screen` is made of, which alone cross a process boundary** (`to_wire`,
#: `from_wire`): `look`'s shapes, fills, edges and outline, this module's resolved fills and
#: outline, `Item` and `Screen`. **A closed list**, so the reader builds only these by their class
#: names, never a class a peer names; a block added to `look` or here joins it, and
#: `tests/test_screen.py` fails on one left out. (Planner's call: the first `Screen` to cross a
#: process boundary is demo mode's.)
WIRE_KINDS = (
    look.Circle, look.Ellipse, look.Rect, look.Cross, look.RegularPolygon, look.Vertices,
    look.Ring, look.Path, look.WholeScreen,
    look.Flat, look.SineGrating,
    look.Hard, look.RaisedCosine, look.GaussianEdge,
    look.Outline,
    ResolvedFlat, ResolvedGrating, ResolvedOutline, Item, Screen,
)
_BY_NAME = {kind.__name__: kind for kind in WIRE_KINDS}
#: The key that names a block's kind on the wire. No field of any `WIRE_KINDS` block is named so.
KIND = "kind"


def to_wire(screen: Screen) -> dict:
    """**`screen` as plain data** (demo mode §3.9): each block a mapping of its fields with its
    class name under `KIND`, each tuple a list, each number and word as it is, for msgpack.
    Anything not made of `WIRE_KINDS` blocks, tuples, numbers, words and `None` is refused, so a
    screen `from_wire` could not read back is never sent."""
    if type(screen) is not Screen:
        raise ValueError(f"a screen description on the wire is a Screen, not {screen!r}")
    return _out(screen)


def _out(value):
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if type(value) is tuple:
        return [_out(part) for part in value]
    name = type(value).__name__
    if _BY_NAME.get(name) is type(value):
        return {KIND: name, **{f.name: _out(getattr(value, f.name)) for f in fields(value)}}
    raise ValueError(f"{value!r} is no part of a screen description, so it cannot cross the wire: "
                     f"a screen is made of {', '.join(_BY_NAME)}")


def from_wire(data) -> Screen:
    """**The `Screen` `to_wire` gave**: each mapping rebuilt as the block its `KIND` names, from
    `WIRE_KINDS` alone, with exactly that block's fields, and each list a tuple. A kind not on the
    list, a block missing a field or carrying one it has not, and a `Screen` of another `SCHEMA` are
    refused (`ValueError`), never guessed at."""
    built = _in(data)
    if type(built) is not Screen:
        raise ValueError(f"a screen description on the wire is a Screen, not {built!r}")
    if built.schema != SCHEMA:
        raise ValueError(f"a screen description of schema {built.schema!r} arrived, and this build "
                         f"reads schema {SCHEMA}, so it is not drawn rather than guessed at")
    return built


def _in(value):
    if isinstance(value, list):
        return tuple(_in(part) for part in value)
    if isinstance(value, dict):
        name = value.get(KIND)
        kind = _BY_NAME.get(name) if isinstance(name, str) else None
        if kind is None:
            raise ValueError(f"{name!r} is no kind a screen description is made of: it is made of "
                             f"{', '.join(_BY_NAME)}")
        given = {key: part for key, part in value.items() if key != KIND}
        wanted = [f.name for f in fields(kind)]
        if sorted(given) != sorted(wanted):
            raise ValueError(f"a {name} carries {', '.join(wanted)}, and this one carries "
                             f"{', '.join(str(key) for key in given) or 'nothing'}")
        return kind(**{key: _in(part) for key, part in given.items()})
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise ValueError(f"{value!r} is no part of a screen description")
