"""The exact drawer: the definition of what each eye must see (engine spec §4.9;
build A1).

Slow on purpose, and never inside a frame: plain numpy over every sample of every pixel.
The GPU drawer is held to it within one output level (spec §10.1), the review report's
frames come from it, and analysis rebuilds any recorded frame from it.

**The definition, for each pixel of an eye's viewport:**

1. Sample it on a regular `SUPERSAMPLE × SUPERSAMPLE` grid (`viewport.sample_cm`).
2. For each item that eye sees, bottom layer first: put each sample in the item's local
   frame (true visual angle about its own direction), turned by `−orientation`, and find its
   signed distance `d` to the shape (negative inside). Coverage needs only the zero set
   and the sign, since step 3 divides by the gradient, but edges and outlines read `d`
   as degrees, so every shape's `d` is a distance in degrees at least to first order.
3. Weigh the sample by its share inside the shape -- the box filter of one sample's
   width, `clip(0.5 − d / |∇d|, 0, 1)` with `∇d` across the sample grid (`coverage`) --
   times the edge's profile where the edge applies to opacity, times the item's opacity.
   Combine the item with what is below (`_compose`), then cover it with its outline.
4. Average each pixel's samples. The result is CIE XYZ, Y in cd/m² (`draw`).
5. Turn each pixel into the panel's output levels through a calibration (`output_levels`; engine
   build A2): the primary weights that make it, then each channel's measured transfer read
   backwards. A pixel the panel cannot make is clipped, each weight to [0, 1], and `shown` gives
   the light the clipped levels make (the PI, 2026-10-11, XC-352's A20: "a warning, and the
   drawer records the light actually shown beside the one asked for").
6. Round the levels to the output's codes (`codes`, 10 bits): what the display process (engine
   build E) is held to within one code. **Where the output offers no 10-bit format**, the display
   dithers each channel to 8 bits by a fixed pattern instead (`dither`, `DITHER`; build E's design
   §5.4), and is held to that.
"""

from __future__ import annotations

import math

import numpy as np

from wl_xcon import look, viewport
from wl_xcon.photometry import to_xyz
from wl_xcon.screen import NotYetDrawable, ResolvedFlat, ResolvedGrating

SUPERSAMPLE = 4
#: The whole screen's distance to its boundary: further than any viewport reaches.
_EVERYWHERE = -1e9
#: **The dither pattern** (`dither`): the 4 × 4 ordered (Bayer) matrix, each of 0 to 15 once, so
#: each 2 × 2 block of it, and the whole of it, spreads its thresholds evenly. A pixel at panel
#: column `x` and row `y` takes `(DITHER[y % 4, x % 4] + 0.5) / 16` of one code as its threshold:
#: spatial only, the same every frame. **An engineering default, not a task's setting** (DISP-33;
#: the display's own copy is `display/gpu/src/layout.rs`'s `DITHER`, held to this one by
#: `tests/test_display_match.py`).
DITHER = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], dtype=np.int64)
DITHER.setflags(write=False)


def _slope(d, axis):
    """How fast `d` changes across one sample along `axis`: the larger of the forward and
    backward one-sided differences. For a straight edge that is the central difference;
    at a ridge (a line's center, where |d| has a kink) it still reads the true slope."""
    if d.ndim <= axis or d.shape[axis] < 2:
        return np.zeros_like(d)
    diff = np.abs(np.diff(d, axis=axis))
    first = np.take(diff, [0], axis=axis)
    last = np.take(diff, [-1], axis=axis)
    forward = np.concatenate([diff, last], axis=axis)
    backward = np.concatenate([first, diff], axis=axis)
    return np.maximum(forward, backward)


def coverage(d):
    """Each sample's share of its footprint inside the shape, from the signed distance
    and its gradient across the sample grid (a sample's own width is one step).

    Exact for features at least one sample wide. Narrower ones draw brighter than their
    area, by an amount that depends on where they fall."""
    g = np.hypot(_slope(d, 1), _slope(d, 0))
    soft = np.clip(0.5 - d / np.where(g > 0, g, 1.0), 0.0, 1.0)
    return np.where(g > 0, soft, (d <= 0).astype(float))


def _rect(u, w, half_w, half_h):
    qx, qy = np.abs(u) - half_w, np.abs(w) - half_h
    return np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0)) + np.minimum(np.maximum(qx, qy), 0.0)


def _cross(u, w, a, b):
    """The exact signed distance to a plus sign: bars of half-length `a` and
    half-thickness `b` along x and y. Folded so that `p.x ≥ p.y ≥ 0` and `a ≥ b` (a bar
    thicker than it is long makes the same plus), the nearest boundary outside is the
    x bar's; inside, it is that bar's end or the top edge it keeps beyond the y bar,
    which ends at the re-entrant corner `(b, b)`. The smaller of the two bars' distances
    is too small inside near that corner."""
    a, b = max(a, b), min(a, b)
    px, py = np.abs(u), np.abs(w)
    px, py = np.maximum(px, py), np.minimum(px, py)
    qx, qy = px - a, py - b
    outside = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0))
    inside = np.minimum(-qx, np.hypot(np.maximum(b - px, 0.0), -qy))
    return np.where(np.maximum(qx, qy) > 0, outside, -inside)


def _polygon(u, w, points):
    """Distance to a closed polygon, signed by an even-odd crossing count."""
    pts = np.asarray(points, dtype=float)
    d = np.full(np.shape(u), np.inf)
    sign = np.ones(np.shape(u))
    for i in range(len(pts)):
        a, b = pts[i], pts[i - 1]
        ex, ey = b - a
        if ex * ex + ey * ey == 0.0:
            continue  # adds no distance and no crossing
        wx, wy = u - a[0], w - a[1]
        t = np.clip((wx * ex + wy * ey) / (ex * ex + ey * ey), 0.0, 1.0)
        d = np.minimum(d, (wx - ex * t) ** 2 + (wy - ey * t) ** 2)
        c1, c2, c3 = w >= a[1], w < b[1], ex * wy > ey * wx
        sign = np.where((c1 & c2 & c3) | (~c1 & ~c2 & ~c3), -sign, sign)
    return sign * np.sqrt(d)


def _segments(u, w, points):
    pts = np.asarray(points, dtype=float)
    d = np.full(np.shape(u), np.inf)
    for a, b in zip(pts[:-1], pts[1:]):
        ex, ey = b - a
        if ex * ex + ey * ey == 0.0:
            continue
        wx, wy = u - a[0], w - a[1]
        t = np.clip((wx * ex + wy * ey) / (ex * ex + ey * ey), 0.0, 1.0)
        d = np.minimum(d, np.hypot(wx - ex * t, wy - ey * t))
    return d


def signed_distance(shape, u, w):
    """Degrees from the shape's boundary in its local frame, negative inside. Each
    formula here is the shape's definition."""
    if isinstance(shape, look.Circle):
        return np.hypot(u, w) - shape.size / 2
    if isinstance(shape, look.Ellipse):
        a, b = shape.width / 2, shape.height / 2
        # First-order distance: (k - 1) over the gradient of k, k = hypot(u/a, w/b).
        k = np.hypot(u / a, w / b)
        grad = np.hypot(u / a ** 2, w / b ** 2)
        safe = np.where(grad > 0, grad, 1.0)
        return np.where(grad > 0, (k - 1.0) * k / safe, -min(a, b))
    if isinstance(shape, look.Rect):
        return _rect(u, w, shape.width / 2, shape.height / 2)
    if isinstance(shape, look.Cross):
        return _cross(u, w, shape.size / 2, shape.thickness / 2)
    if isinstance(shape, look.Ring):
        r = np.hypot(u, w)
        return np.maximum(r - shape.outer / 2, shape.inner / 2 - r)
    if isinstance(shape, look.RegularPolygon):
        n, r = int(shape.sides), shape.size / 2
        angles = np.radians(90.0 + 360.0 * np.arange(n) / n)
        return _polygon(u, w, np.stack([r * np.cos(angles), r * np.sin(angles)], axis=1))
    if isinstance(shape, look.Vertices):
        return _polygon(u, w, shape.points)
    if isinstance(shape, look.Path):
        return _segments(u, w, shape.points) - shape.width / 2
    if isinstance(shape, look.WholeScreen):
        return np.full(np.shape(u), _EVERYWHERE)
    raise NotYetDrawable(
        f"{type(shape).__name__} is drawn in engine build A3, or in A4 if it is text or a curve")


def edge_profile(edge, d, u, w):
    """The edge's profile at each sample; coverage, not this, cuts at the boundary."""
    if isinstance(edge, look.Hard):
        return np.ones(np.shape(d))
    if isinstance(edge, look.RaisedCosine):
        return 0.5 * (1.0 - np.cos(np.pi * np.clip(-d / edge.width, 0.0, 1.0)))
    if isinstance(edge, look.GaussianEdge):
        return np.exp(-(u * u + w * w) / (2.0 * edge.sigma ** 2))
    raise NotYetDrawable(f"{type(edge).__name__} is drawn in engine build A3")


def _local(item, x_cm, y_cm, vp, periphery):
    """Each sample in the item's own frame, turned by −orientation."""
    xd, yd = item.at_right if vp.eye == "right" else item.at_left
    if periphery != "true_angle":
        # The backstop for a screen `check` never saw: the screen center's scale is retired.
        raise ValueError(f"periphery {periphery!r} is retired: every stimulus is drawn in true "
                         f"visual angle (the PI, 2026-10-19); `check` refuses it at load")
    u, w = viewport.local_true_angle(viewport.directions(x_cm, y_cm, vp.distance_cm),
                                     viewport.center(xd, yd))
    th = math.radians(item.orientation)
    return u * math.cos(th) + w * math.sin(th), -u * math.sin(th) + w * math.cos(th)


def _sees(item, vp) -> bool:
    return vp.eye == "both" or item.eye in ("both", vp.eye)


def _phase(fill, w, item, screen):
    """A grating's phase at each sample: bars along local x, luminance along local y,
    drifting toward +y at `tf` from the frame the item appeared (spec §4.3, §5.1)."""
    t = (screen.frame - item.onset_frame) * screen.frame_period
    return 2.0 * math.pi * (fill.sf * w - fill.tf * t) + math.radians(fill.phase)


def _modulation(fill, envelope, w, item, screen):
    """A grating's `1 + m·sin(phase)·envelope` at each sample, one factor for every
    channel: the light about its mean (`_light`), or the gain on the contrast below
    (`_gain`)."""
    return (1.0 + fill.michelson * np.sin(_phase(fill, w, item, screen)) * envelope)[..., None]


def _light(fill, mean, background, envelope, w, item, screen):
    """An item's own light at each sample, before it meets what is below it: a flat fill's
    light, or a grating about its declared mean or, declaring none, about `mean`, which the
    combination supplies (what is below it when it covers, the background when it adds)."""
    if isinstance(fill, ResolvedFlat):
        if fill.xyz is not None:
            return np.asarray(fill.xyz, dtype=float)
        return background * (1.0 + fill.weber)
    if isinstance(fill, ResolvedGrating):
        base = mean if fill.mean_xyz is None else np.asarray(fill.mean_xyz, dtype=float)
        return base * _modulation(fill, envelope, w, item, screen)
    raise NotYetDrawable(f"{type(fill).__name__} is drawn in engine build A3")


def _gain(fill, envelope, w, item, screen):
    """The factor a multiplying item applies to the contrast below it: `1 + c` for a flat
    Weber contrast, `1 + m·sin·envelope` for a grating. An absolute light has none."""
    if isinstance(fill, ResolvedFlat):
        if fill.xyz is not None:
            raise ValueError(
                f"{item.name!r} multiplies by an absolute light, which names no gain; "
                f"the checker refuses this at load (multiply-needs-modulation)"
            )
        return 1.0 + fill.weber
    if isinstance(fill, ResolvedGrating):
        return _modulation(fill, envelope, w, item, screen)
    raise NotYetDrawable(f"{type(fill).__name__} is drawn in engine build A3")


def _compose(item, below, background, a, envelope, w, screen):
    """How an item meets what is below it (engine spec §4.4); `a` is its weight at each
    sample, `background` the eye's background, the reference for contrast."""
    a3 = a[..., None]
    if item.combine == "cover":
        # Front covers back; a pattern's mean is what is below it.
        light = _light(item.fill, below, background, envelope, w, item, screen)
        return below + a3 * (light - below)
    if item.combine == "add":
        # Its light beyond the background adds; a pattern's mean is the background, so
        # two gratings make a plaid about it.
        light = _light(item.fill, background, background, envelope, w, item, screen)
        return below + a3 * (light - background)
    if item.combine == "window":
        # What is below shows only inside it.
        return background + (below - background) * a3
    if item.combine == "scotoma":
        # What is below is hidden inside it.
        return below + a3 * (background - below)
    if item.combine == "multiply":
        # One shapes another: a gain on the contrast below.
        g = _gain(item.fill, envelope, w, item, screen)
        return background + (below - background) * (1.0 + a3 * (g - 1.0))
    raise ValueError(f"{item.name!r} combines as {item.combine!r}, which is no combination")


def draw(screen, vp, *, region=None, supersample=SUPERSAMPLE):
    """The eye `vp` describes, as `screen` makes it at `screen.frame`: `(rows, cols, 3)`
    CIE XYZ in cd/m², each pixel the mean of its samples."""
    x_cm, y_cm = viewport.sample_cm(vp, supersample, region)
    background = np.asarray(
        screen.background_right if vp.eye == "right" else screen.background_left, dtype=float)
    canvas = np.empty(x_cm.shape + (3,))
    canvas[...] = background
    for item in screen.items:
        if not _sees(item, vp):
            continue
        u, w = _local(item, x_cm, y_cm, vp, screen.periphery)
        d = signed_distance(item.shape, u, w)
        profile = edge_profile(item.edge, d, u, w)
        on_opacity = item.edge.applies == "opacity"
        a = coverage(d) * item.opacity * (profile if on_opacity else 1.0)
        envelope = 1.0 if on_opacity else profile
        canvas = _compose(item, canvas, background, a, envelope, w, screen)
        if item.outline is not None:
            band = coverage(np.abs(d) - item.outline.width / 2) * item.opacity
            canvas = canvas + band[..., None] * (np.asarray(item.outline.xyz) - canvas)
    rows, cols = canvas.shape[0] // supersample, canvas.shape[1] // supersample
    return canvas.reshape(rows, supersample, cols, supersample, 3).mean(axis=(1, 3))


def _weights(image, calibration):
    """The panel's primaries, as the columns of a 3×3 of CIE XYZ, and each pixel's primary weights
    (as `Calibration.weights` solves them), one row per pixel. **A weight that is no number
    raises**: there is nothing to clip it to."""
    primaries = np.array([to_xyz(p) for p in (calibration.red, calibration.green,
                                              calibration.blue)]).T
    weights = np.linalg.solve(primaries, np.asarray(image, dtype=float).reshape(-1, 3).T).T
    if not np.isfinite(weights).all():
        pixels = int((~np.isfinite(weights)).any(axis=1).sum())
        raise ValueError(
            f"{pixels} pixel(s) need a primary weight that is not a number; there is nothing to "
            f"clip it to"
        )
    return primaries, weights


def output_levels(image, calibration):
    """Each pixel of a drawn eye, `(rows, cols, 3)` CIE XYZ in cd/m² (`draw`), as the output
    levels that make it on `calibration`'s panel: red, green and blue, each a fraction of the
    output's full scale, 0 to 1 (engine spec §4.9: "into the output levels that eye must see").

    The primary weights that make each pixel (as `Calibration.weights` solves them), then **each
    channel's measured transfer read backwards** (spec §7.6, `inverse_transfer`). **A pixel the
    panel cannot make is clipped**, each weight to [0, 1] (the PI, 2026-10-11, XC-352's A20: "a
    warning, and the drawer records the light actually shown beside the one asked for"): its
    light is then neither the chromaticity nor the luminance asked for, which `check` warns of at
    load for every such light it can see (`unrealizable-color`), naming the light `shown` gives.
    A weight that is no number raises (`_weights`). **Continuous, never quantized** (the engine
    A2 plan's call 19): rounding to the output's codes, and dithering if it is the fallback (spec
    §7.8), are the display process's (engine build E), held to this within one output level
    (spec §10.1)."""
    _, weights = _weights(image, calibration)
    out = np.empty_like(weights)
    for channel, transfer in enumerate(calibration.transfer):
        out[:, channel] = inverse_transfer(transfer, np.clip(weights[:, channel], 0.0, 1.0))
    return out.reshape(np.shape(image))


def shown(image, calibration):
    """The light each pixel of a drawn eye is shown as on `calibration`'s panel, `(rows, cols, 3)`
    CIE XYZ in cd/m²: the light `output_levels`' clipped weights make -- the pixel itself wherever
    the panel can make it, within `photometry.TOLERANCE` -- for a record to carry beside the light
    asked for (XC-352's A20). Recording it per frame is the display process's and the screen
    log's (engine builds E and F); `check`'s warning names it for each light it can see."""
    primaries, weights = _weights(image, calibration)
    return (np.clip(weights, 0.0, 1.0) @ primaries.T).reshape(np.shape(image))


def codes(levels, bits=10):
    """**Output levels as the output's codes**: each of `levels` (`output_levels`' fractions of full
    scale, 0 to 1) times the largest code, `2**bits − 1`, rounded to the nearest code (a half to the
    even one, as `np.rint` rounds), as uint16. **The definition the display's codes are held to**
    (engine build E; its design §6.1: "round(exact.output_levels(exact.draw(...)) × 1023)", within one
    code of every channel of every pixel). A level that is not a number, or lies outside [0, 1],
    names no code and is refused: `output_levels` never gives one."""
    levels = _checked_levels(levels, bits)
    return np.rint(levels * (2 ** bits - 1)).astype(np.uint16)


def _checked_levels(levels, bits):
    if isinstance(bits, bool) or not isinstance(bits, int) or not 1 <= bits <= 16:
        raise ValueError(f"an output's codes are 1 to 16 bits wide, not {bits!r}")
    levels = np.asarray(levels, dtype=float)
    if not np.isfinite(levels).all() or (levels < 0.0).any() or (levels > 1.0).any():
        raise ValueError("an output level outside [0, 1], or one that is not a number, names no "
                         "code; output_levels gives each within [0, 1]")
    return levels


def dither_values(levels, bits, origin):
    """**Each channel's dithered value before it is cut to a code**: `levels × (2**bits − 1) + t`,
    `t` the pixel's threshold, `(DITHER[y % 4, x % 4] + 0.5) / 16`, at its panel column `x` and row
    `y`; the code is its whole part (`dither`). `levels` is `(rows, cols)` or `(rows, cols, 3)`, the
    same threshold on every channel of a pixel; `origin` is `(x, y)`, the panel position of its
    top-left pixel."""
    levels = _checked_levels(levels, bits)
    if levels.ndim not in (2, 3):
        raise ValueError(f"levels are (rows, cols) or (rows, cols, 3), not {levels.shape}")
    x0, y0 = (int(v) for v in origin)
    if x0 < 0 or y0 < 0:
        raise ValueError(f"a region's top-left pixel is on the panel, at 0 or above, not {origin!r}")
    n = DITHER.shape[0]
    rows, cols = levels.shape[:2]
    pattern = DITHER[np.ix_((np.arange(rows) + y0) % n, (np.arange(cols) + x0) % n)]
    t = (pattern + 0.5) / (n * n)
    return levels * (2 ** bits - 1) + (t[..., None] if levels.ndim == 3 else t)


def dither(levels, bits, origin):
    """**Output levels as the codes the display writes when its output has no 10-bit format**
    (build E's design §5.4, "a fixed, deterministic dither pattern"): each of `levels` (`output_levels`'
    fractions of full scale, 0 to 1) times the largest code, `2**bits − 1`, plus the pixel's threshold
    from `DITHER` at its panel position, cut to its whole part, as uint16. `origin` is `(x, y)`, the
    panel column and row of the region's top-left pixel, so a region's codes are the panel's there.
    **Ordered, spatial only, the same every frame**: deterministic, so the light the panel shows is
    known pixel by pixel, and over each 4 × 4 tile of one level the mean code is that level's within
    1/32 of a code (the thresholds' sixteen steps). What dithering does to the light, and why its
    fine steps matter: DISP-33. A level outside [0, 1], or not a number, is refused (`codes`)."""
    return np.floor(dither_values(levels, bits, origin)).astype(np.uint16)


def inverse_transfer(transfer, weights):
    """The level at which `transfer` gives each of `weights` (a fraction of full drive's light):
    between its measured points by straight lines, as it is read forwards, and **where the table
    is flat, the lowest level that gives that light**. Every weight lies in [0, 1], the table's
    own span (its fractions are black-subtracted, ADR-0011); `output_levels` clips any other
    first."""
    fractions = np.asarray(transfer.fractions, dtype=float)
    steps = np.asarray(transfer.levels, dtype=float)
    w = np.asarray(weights, dtype=float)
    # The first point whose light is not less than w, so a flat run is entered at its start, and
    # the last point whose light is less: w lies between them, or is the first exactly.
    at = np.minimum(np.searchsorted(fractions, w, side="left"), len(fractions) - 1)
    below = np.maximum(at - 1, 0)
    span = fractions[at] - fractions[below]
    share = np.where(span > 0, (w - fractions[below]) / np.where(span > 0, span, 1.0), 0.0)
    return steps[below] + share * (steps[at] - steps[below])
