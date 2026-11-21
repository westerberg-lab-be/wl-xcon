"""The display's drawer, off-screen, held to the exact definition (build E's Task 3; its design §5.4,
§6.1-§6.2).

`wlx-display offscreen` draws one frame into an image of the format direct mode presents and reads it
back (the plan's Call 11); every test here compares those codes with `exact.codes(exact.output_levels(
exact.draw(...)))`, **within one 10-bit code on every channel of every pixel**, over regions chosen by
the items' bounds (`_display_match.regions`, `demoscreen`'s boxes, widened). Scenes are drawn on the
rig's panel at a preview's pixels (`viewport.viewports(..., pixels=PIXELS)`: the same centimeters and
degrees, a coarser grid), through the sRGB default and a measured-style calibration whose three
transfers are no sRGB curve. **The GPU is held to `exact`, never the reverse.**

The `display_gpu` tests need a Vulkan device (`tests/conftest.py`), and the summary names the device
that drew: a software device's results are development evidence, the match on the rig's GPU is
checked on wh-dws0. The sensitivity tests show each comparison can fail: references drawn slightly
wrong are refused.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
from dataclasses import replace

import msgpack
import numpy as np
import pytest

import _display_match as match
from _calibrations import measured
from _rig import DIRECT, RIG, STEREOSCOPE
from wl_xcon import demoscreen, display, exact, look, screen, viewport
from wl_xcon.geometry import Patch
from wl_xcon.photometry import SRGB, Gray, Michelson, Transfer, Weber, to_xyz, xyY
from wl_xcon.task import Disc, Stimulus, Trial

gpu_mark = pytest.mark.display_gpu
display_mark = pytest.mark.display

#: The panel's pixels the scenes are drawn at: the rig's panel at a preview's grid (`test_exact`'s).
PIXELS = (384, 216)
FRAME_PERIOD = 1 / 240
#: Small light-sensor patches: the rig's 100 px ones do not fit a preview (`display.Setup` refuses).
PATCH_PX = 6


def _curve(points: int, fraction) -> Transfer:
    levels = tuple(k / (points - 1) for k in range(points))
    return Transfer(levels=levels, fractions=tuple(float(fraction(level)) for level in levels))


#: **A measured-style calibration**: the measured test panel's primaries (`_calibrations.measured`)
#: with a transfer per channel that is no sRGB curve: a 2.2 power on 33 points, a 2.6 power that is
#: flat at black for its first 10% on 21 points, and a raised cosine on 17. Illustrative: nobody
#: measured it.
MEASURED = measured(transfer=(
    _curve(33, lambda level: level ** 2.2),
    _curve(21, lambda level: max(0.0, (level - 0.1) / 0.9) ** 2.6),
    _curve(17, lambda level: (1.0 - math.cos(math.pi * level)) / 2.0),
))
CALIBRATIONS = {"srgb": SRGB, "measured": MEASURED}


def _setup(geometry=DIRECT, calibration=SRGB, task="bottom-left", flip="bottom-right") -> display.Setup:
    return display.Setup(viewports=viewport.viewports(RIG, geometry, pixels=PIXELS),
                         calibration=calibration, task_patch=Patch(task, PATCH_PX, PATCH_PX),
                         flip_patch=Patch(flip, PATCH_PX, PATCH_PX), pixels=PIXELS)


def _screen(stimuli, geometry=DIRECT, calibration=SRGB, trial=None, frame=0) -> screen.Screen:
    trial = trial or Trial(start="s", states=[], background=Gray(20.0))
    return screen.resolve({s.name: s for s in stimuli}, {}, trial, geometry,
                          frame_period=FRAME_PERIOD, frame=frame, calibration=calibration)


def _matches(setup, shown, *, regions=None, refresh=0) -> int:
    """Every region's GPU codes within one code of `exact`'s, but on the light-sensor patches, which
    are no part of the screen (`test_the_patches_are_full_white_and_black_where_the_rig_puts_them`);
    the number of regions compared."""
    regions = regions or match.regions(setup, shown)
    assert regions, "nothing to compare"
    for region in regions:
        gpu = match.gpu_codes(setup, shown, shown.frame, shown.frame_period, region, refresh)
        ref = match.exact_codes(setup, shown, region)
        patches = match.patch_mask(setup, region)
        ref[patches] = gpu[patches]
        try:
            match.assert_within_one_level(gpu, ref)
        except AssertionError as differs:
            raise AssertionError(f"region {region}: {differs}") from None
    return len(regions)


def _flat(name, at, shape, *, color=Gray(60.0), orientation=0.0, **fields) -> Stimulus:
    return Stimulus(name, at=at, looks=look.Look(shape=shape, fill=look.Flat(color=color),
                                                 orientation=orientation), **fields)


# ---------------------------------------------------------------------------
# The helper: everywhere
# ---------------------------------------------------------------------------


def test_within_one_level_passes_one_code_and_names_the_worst_pixel_beyond_it():
    ref = np.full((3, 4, 3), 500, dtype=np.uint16)
    gpu = ref.copy()
    gpu[0, 0, 0], gpu[2, 1, 2] = 501, 499
    match.assert_within_one_level(gpu, ref)
    gpu[2, 2, 0] = 498
    with pytest.raises(AssertionError, match="^1 of 12 pixels differ by more than one code; the worst, by 2,"):
        match.assert_within_one_level(gpu, ref)
    gpu[1, 3, 1] = 503
    with pytest.raises(AssertionError) as raised:
        match.assert_within_one_level(gpu, ref)
    assert str(raised.value) == (
        "2 of 12 pixels differ by more than one code; the worst, by 3, at row 1, column 3, green: "
        "the GPU's 503, the reference's 500")
    with pytest.raises(AssertionError, match=r"the GPU drew \(3, 4, 3\) codes, the reference \(3, 3, 3\)"):
        match.assert_within_one_level(gpu, ref[:, :3])


def test_exact_codes_are_the_definitions_levels_rounded():
    setup = _setup(calibration=MEASURED)
    shown = _screen([_flat("a", (2.0, 1.0), look.Circle(size=3.0))], calibration=MEASURED)
    region = match.regions(setup, shown)[0]
    image = exact.draw(shown, setup.viewports[0], region=region)
    assert np.array_equal(match.exact_codes(setup, shown, region),
                          np.rint(exact.output_levels(image, MEASURED) * 1023).astype(np.uint16))


def test_regions_are_the_items_boxes_widened_and_kept_to_their_viewport():
    setup = _setup(STEREOSCOPE)
    shown = _screen([_flat("a", (12.5, 0.0), look.Circle(size=3.0)),
                     _flat("b", (-4.0, 2.0), look.Rect(width=2.0, height=1.0), eye="right")],
                    geometry=STEREOSCOPE)
    got = match.regions(setup, shown)
    left, right = setup.viewports
    boxes = [_widened(shown.items[0], left, 0), _widened(shown.items[0], right, left.width_px),
             _widened(shown.items[1], right, left.width_px)]
    assert sorted(got) == sorted(boxes)
    # The first item is cut by the left eye's half: its region stops at the seam.
    assert any(region[2] == left.width_px for region in got)
    for region in got:
        match.viewport_of(setup, region)


def _widened(item, vp, x0):
    a, b, c, d = demoscreen._box(item, vp)
    past = match.PAST_BOX_PX
    return (max(0, a - past) + x0, max(0, b - past), min(vp.width_px, c + past) + x0,
            min(vp.height_px, d + past))


# ---------------------------------------------------------------------------
# Refusals: `display` (no device needed)
# ---------------------------------------------------------------------------


def _run(display_binary, data: bytes, tmp_path, *extra, env=None):
    source = tmp_path / "input.msgpack"
    source.write_bytes(data)
    return subprocess.run([display_binary("wlx-display"), "offscreen", "--input", str(source),
                           "--out", str(tmp_path / "codes.u16"), *extra],
                          capture_output=True, text=True, timeout=120, env=env)


@display_mark
def test_offscreen_refuses_what_it_cannot_draw_with_a_sentence(display_binary, tmp_path):
    """A refusal exits non-zero with one sentence and writes nothing: an input that is no off-screen
    input, a format the program does not draw, a region off the panel, and no Vulkan device."""
    setup = _setup()
    shown = _screen([_flat("a", (2.0, 1.0), look.Circle(size=3.0))])
    good = display.offscreen_input(setup, shown, 0, FRAME_PERIOD)
    cases = [
        (b"\x93\x01\x02", (), "the input .* was refused: "),
        (good, ("--format", "b8g8r8a8"), "--format is a2b10g10r10"),
        (good, ("--region", "0,0,385,10"), r"--region 0,0,385,10 is not a region of the 384 × 216 px panel"),
        (good, ("--refresh", "-1"), "--refresh is a refresh count"),
        (good, ("--frames", "3"), "--frames is not an option of offscreen"),
    ]
    data = msgpack.unpackb(good, raw=False)
    layout = msgpack.unpackb(data["layout"], raw=False)
    layout["screen"]["periphery"] = "center_scale"
    cases.append((msgpack.packb({**data, "layout": msgpack.packb(layout, use_bin_type=True)},
                                use_bin_type=True), (), 'periphery "center_scale" is retired'))
    for data_in, extra, sentence in cases:
        done = _run(display_binary, data_in, tmp_path, *extra)
        assert done.returncode == 2, (extra, done.stdout, done.stderr)
        assert done.stdout == ""
        assert done.stderr.startswith("wlx-display: ") and done.stderr.count("\n") == 1, done.stderr
        assert re.search(sentence, done.stderr), (sentence, done.stderr)
        assert not (tmp_path / "codes.u16").exists()
    # No Vulkan driver the loader can find (or no loader at all, as on a CI runner without one).
    env = {**os.environ, "VK_ICD_FILENAMES": str(tmp_path / "none.json"),
           "VK_DRIVER_FILES": str(tmp_path / "none.json")}
    done = _run(display_binary, good, tmp_path, env=env)
    assert done.returncode == 2 and "Vulkan" in done.stderr, done.stderr
    assert done.stderr.startswith("wlx-display: ") and not (tmp_path / "codes.u16").exists()


# ---------------------------------------------------------------------------
# The match: `display_gpu`
# ---------------------------------------------------------------------------

SHAPES = {
    "Circle": look.Circle(size=3.0),
    "Ellipse": look.Ellipse(width=4.0, height=2.0),
    "Rect": look.Rect(width=3.0, height=1.5),
    "Cross": look.Cross(size=3.0, thickness=0.6),
    "RegularPolygon": look.RegularPolygon(sides=5, size=3.0),
    "Vertices": look.Vertices(points=((-1.5, -1.0), (1.5, -1.0), (0.2, 1.5))),
    "Ring": look.Ring(inner=1.5, outer=3.0),
    "Path": look.Path(points=((-1.5, 0.0), (0.0, 1.0), (1.5, -0.5)), width=0.4),
    "WholeScreen": look.WholeScreen(),
}
#: Off center at two places, and at 20° eccentricity either side; orientations 0 and 37°.
PLACES = (((4.0, 3.0), 0.0), ((-6.0, -3.0), 37.0), ((20.0, 0.0), 0.0), ((-20.0, 0.0), 37.0))


@gpu_mark
@pytest.mark.parametrize("calibration", CALIBRATIONS)
@pytest.mark.parametrize("kind", SHAPES)
def test_each_shape_matches_exact(kind, calibration):
    cal = CALIBRATIONS[calibration]
    setup = _setup(calibration=cal)
    if kind == "WholeScreen":
        stimuli = [_flat("all", (0.0, 0.0), SHAPES[kind], opacity=0.6)]
    else:
        stimuli = [_flat(f"s{i}", at, SHAPES[kind], orientation=o, color=Gray(60.0 - 5 * i))
                   for i, (at, o) in enumerate(PLACES)]
    shown = _screen(stimuli, calibration=cal)
    assert _matches(setup, shown) == len(stimuli)


EDGES = {
    "hard-opacity": (look.Hard(applies="opacity"), "flat"),
    "raised-cosine-opacity": (look.RaisedCosine(width=0.8, applies="opacity"), "flat"),
    "gaussian-opacity": (look.GaussianEdge(sigma=0.8, applies="opacity"), "flat"),
    "hard-contrast": (look.Hard(applies="contrast"), "grating"),
    "raised-cosine-contrast": (look.RaisedCosine(width=0.8, applies="contrast"), "grating"),
    "gaussian-contrast": (look.GaussianEdge(sigma=0.8, applies="contrast"), "grating"),
}


@gpu_mark
@pytest.mark.parametrize("calibration", CALIBRATIONS)
@pytest.mark.parametrize("edge", EDGES)
def test_each_edge_matches_exact(edge, calibration):
    """Each edge on an opacity (a flat light fading into what is behind it) and on a contrast (a
    grating's envelope; frame 0, its drift timed from it), at two opacities and two orientations."""
    cal = CALIBRATIONS[calibration]
    block, fill = EDGES[edge]
    light = (look.Flat(color=Gray(70.0)) if fill == "flat"
             else look.SineGrating(sf=1.0, phase=30.0, contrast=Michelson(0.6)))
    stimuli = [Stimulus(f"e{i}", at=at, opacity=opacity,
                        looks=look.Look(shape=look.Circle(size=4.0), fill=light, edge=block,
                                        orientation=o))
               for i, (at, o, opacity) in enumerate((((4.0, 3.0), 0.0, 1.0), ((-8.0, -2.0), 37.0, 0.7)))]
    shown = _screen(stimuli, calibration=cal)
    assert _matches(_setup(calibration=cal), shown) == 2


def _combining(combine: str) -> Stimulus:
    fills = {"cover": look.Flat(color=Gray(75.0)), "add": look.Flat(contrast=Weber(0.5)),
             "window": look.Flat(color=Gray(1.0)), "scotoma": look.Flat(color=Gray(1.0)),
             "multiply": look.Flat(contrast=Weber(-0.5))}
    return Stimulus("top", at=(3.0, 1.5), layer=1, combine=combine, opacity=0.8,
                    looks=look.Look(shape=look.Circle(size=3.0), fill=fills[combine],
                                    edge=look.RaisedCosine(width=0.4)))


@gpu_mark
@pytest.mark.parametrize("calibration", CALIBRATIONS)
@pytest.mark.parametrize("combine", ("cover", "add", "window", "scotoma", "multiply"))
def test_each_combine_matches_exact(combine, calibration):
    """Each combination over a lit item below, which the top item half covers: a window and a
    multiply change their whole viewport, so their regions are the whole viewport."""
    cal = CALIBRATIONS[calibration]
    below = _flat("below", (2.0, 1.0), look.Rect(width=6.0, height=4.0), color=Gray(45.0))
    shown = _screen([below, _combining(combine)], calibration=cal)
    assert [item.combine for item in shown.items] == ["cover", combine]
    _matches(_setup(calibration=cal), shown)


@gpu_mark
@pytest.mark.parametrize("calibration", CALIBRATIONS)
def test_outlines_match_exact(calibration):
    cal = CALIBRATIONS[calibration]
    outline = look.Outline(width=0.3, color=Gray(80.0))
    stimuli = [
        Stimulus("c", at=(-6.0, 2.0), opacity=0.8,
                 looks=look.Look(shape=look.Circle(size=3.0), fill=look.Flat(color=Gray(40.0)),
                                 outline=outline)),
        Stimulus("r", at=(5.0, -2.0), looks=look.Look(shape=look.Rect(width=3.0, height=2.0),
                                                      fill=look.Flat(color=Gray(60.0)),
                                                      outline=look.Outline(width=0.15, color=Gray(5.0)),
                                                      orientation=37.0)),
        Stimulus("p", at=(15.0, 3.0), looks=look.Look(shape=look.RegularPolygon(sides=3, size=3.0),
                                                      fill=look.Flat(contrast=Weber(0.5)),
                                                      outline=outline, edge=look.RaisedCosine(width=0.3))),
    ]
    shown = _screen(stimuli, calibration=cal)
    assert all(item.outline is not None for item in shown.items)
    assert _matches(_setup(calibration=cal), shown) == 3


@gpu_mark
@pytest.mark.parametrize("calibration", CALIBRATIONS)
def test_a_weber_fill_matches_exact(calibration):
    """A Weber contrast is against each eye's own background: through the stereoscope with the two
    eyes' backgrounds apart, a brighter and a darker disc in each eye."""
    cal = CALIBRATIONS[calibration]
    trial = Trial(start="s", states=[], background_left=Gray(15.0), background_right=Gray(30.0))
    stimuli = [Stimulus("up", at=(-4.0, 2.0), looks=Disc(size=3.0, contrast=Weber(0.75))),
               Stimulus("down", at=(4.0, -2.0), looks=Disc(size=3.0, contrast=Weber(-0.5)))]
    shown = _screen(stimuli, geometry=STEREOSCOPE, calibration=cal, trial=trial)
    assert shown.background_left != shown.background_right
    assert _matches(_setup(STEREOSCOPE, cal), shown) == 4


def _whole_eyes(setup) -> list[tuple[int, int, int, int]]:
    """Each viewport whole but for the patches' strip along the panel's bottom."""
    out, x0 = [], 0
    for vp in setup.viewports:
        out.append((x0, 0, x0 + vp.width_px, vp.height_px - PATCH_PX))
        x0 += vp.width_px
    return out


@gpu_mark
def test_both_setups_and_both_eyes_match_exact():
    """Direct (one viewport) and the stereoscope (two halves side by side, one image): each eye's own
    position of a stimulus with a disparity, a stimulus for one eye only in each, a stimulus cut by
    each half's inner edge at the seam, and each eye's own background; every pixel of each eye but
    the patches' strip."""
    trial = Trial(start="s", states=[], background_left=Gray(18.0), background_right=Gray(24.0))
    stimuli = [
        _flat("near", (-3.0, 2.0), look.Rect(width=2.5, height=1.5), orientation=20.0, disparity=0.5),
        _flat("left only", (4.0, -3.0), look.Circle(size=2.0), color=Gray(70.0), eye="left"),
        _flat("right only", (-6.0, -4.0), look.Circle(size=2.0), color=Gray(5.0), eye="right"),
        _flat("at the seam", (12.5, 4.0), look.Circle(size=3.0), color=Gray(50.0)),
        _flat("at the other seam", (-12.5, -1.0), look.Rect(width=3.0, height=2.0), color=Gray(35.0)),
    ]
    stereo = _screen(stimuli, geometry=STEREOSCOPE, trial=trial)
    near = stereo.items[[item.name for item in stereo.items].index("near")]
    assert near.at_left != near.at_right
    setup = _setup(STEREOSCOPE)
    assert [vp.eye for vp in setup.viewports] == ["left", "right"]
    left, right = _whole_eyes(setup)
    assert left[2] == right[0] == PIXELS[0] // 2
    # Each half's inner edge cuts a stimulus: the left eye's at its last column, the right's at its
    # first, so the seam's two columns are each their own eye's.
    named = {item.name: item for item in stereo.items}
    assert demoscreen._box(named["at the seam"], setup.viewports[0])[2] == PIXELS[0] // 2
    assert demoscreen._box(named["at the other seam"], setup.viewports[1])[0] == 0
    assert _matches(setup, stereo, regions=[left, right]) == 2
    # Direct view: one viewport for both eyes, which shows no stimulus to one eye alone.
    direct = _screen([replace(s, disparity=0.0, eye="both") for s in stimuli],
                     geometry=DIRECT, trial=Trial(start="s", states=[], background=Gray(18.0)))
    assert _matches(_setup(DIRECT), direct, regions=_whole_eyes(_setup(DIRECT))) == 1


@gpu_mark
def test_a_clipped_light_is_clipped_as_exact_clips_it():
    """A light out of the panel's reach (XC-306's drawing half): brighter than full drive, a
    chromaticity outside its primaries, and one whose red alone is past full drive; the GPU's codes
    are `exact`'s, **each weight clipped on its own** (full drive where it is past 1, none where it is
    below 0, the others kept), never the light scaled into reach."""
    lights = {"bright": Gray(150.0), "red": xyY(0.70, 0.29, 15.0), "orange": xyY(0.45, 0.41, 60.0)}
    stimuli = [_flat(name, (-8.0 + 7.0 * i, 0.0), look.Circle(size=3.0), color=light)
               for i, (name, light) in enumerate(lights.items())]
    setup = _setup(calibration=SRGB)
    shown = _screen(stimuli)
    _, weights = exact._weights(np.array([to_xyz(light) for light in lights.values()]), SRGB)
    assert (weights[0] > 1).all() and weights[1][0] > 1 and (weights[1][1:] < 0).any()
    assert weights[2][0] > 1 and (0 < weights[2][1:]).all() and (weights[2][1:] < 1).all()
    assert _matches(setup, shown) == 3
    panel = match.gpu_panel(setup, shown, 0, FRAME_PERIOD)
    named = {item.name: _pixel_at(setup.viewports[0], item.at_left) for item in shown.items}
    assert list(panel[named["bright"]]) == [1023, 1023, 1023]
    assert list(panel[named["red"]]) == [1023, 0, 0]
    kept = exact.codes(exact.inverse_transfer(SRGB.transfer[1], weights[2][1]))
    assert panel[named["orange"]][0] == 1023 and abs(int(panel[named["orange"]][1]) - int(kept)) <= 1


def _pixel_at(vp, at):
    col = vp.width_px / 2 + (vp.distance_cm * math.tan(math.radians(at[0])) + vp.ahead_cm[0]) / vp.pitch_cm[0]
    row = vp.height_px / 2 - (vp.distance_cm * math.tan(math.radians(at[1])) + vp.ahead_cm[1]) / vp.pitch_cm[1]
    return int(row), int(col)


@gpu_mark
@pytest.mark.parametrize("corners", (("bottom-left", "bottom-right"), ("top-right", "top-left")))
def test_the_patches_are_full_white_and_black_where_the_rig_puts_them(corners):
    """At refresh 0 the flip patch is full drive, at refresh 1 none, on every channel, past the
    transfer; the task patch is none (no change shown yet); every other pixel is the same at both
    refreshes, and the pixels around each patch are the scene's."""
    task, flip = corners
    setup = _setup(calibration=MEASURED, task=task, flip=flip)
    shown = _screen([_flat("a", (0.0, 0.0), look.Circle(size=3.0))], calibration=MEASURED)
    at = {refresh: match.gpu_panel(setup, shown, 0, FRAME_PERIOD, refresh) for refresh in (0, 1, 2)}
    task_rect, flip_rect = setup.task_patch.rect(PIXELS), setup.flip_patch.rect(PIXELS)
    assert task_rect != flip_rect
    background = match.exact_codes(setup, shown, (40, 40, 41, 41))[0, 0]
    assert 0 < background.min() and background.max() < 1023

    def part(image, rect):
        x0, y0, x1, y1 = rect
        return image[y0:y1, x0:x1]

    assert (part(at[0], flip_rect) == 1023).all() and (part(at[1], flip_rect) == 0).all()
    assert np.array_equal(at[2], at[0])
    for refresh in (0, 1):
        assert (part(at[refresh], task_rect) == 0).all()
    outside = np.ones(at[0].shape[:2], dtype=bool)
    x0, y0, x1, y1 = flip_rect
    outside[y0:y1, x0:x1] = False
    assert np.array_equal(at[0][outside], at[1][outside])
    for rect in (task_rect, flip_rect):
        x0, y0, x1, y1 = rect
        ring = (max(0, x0 - 1), max(0, y0 - 1), min(PIXELS[0], x1 + 1), min(PIXELS[1], y1 + 1))
        around = part(at[1], ring).copy()
        inside = np.zeros(around.shape[:2], dtype=bool)
        inside[y0 - ring[1]:y1 - ring[1], x0 - ring[0]:x1 - ring[0]] = True
        assert (np.abs(around[~inside].astype(int) - background.astype(int)) <= 1).all()


def _ring_input() -> bytes:
    setup = _setup(STEREOSCOPE, MEASURED)
    shown = _screen([_flat("a", (3.0, 1.0), look.Ring(inner=1.0, outer=3.0), orientation=37.0,
                           disparity=0.3)], geometry=STEREOSCOPE, calibration=MEASURED)
    return display.offscreen_input(setup, shown, 0, FRAME_PERIOD)


@gpu_mark
def test_offscreen_is_deterministic():
    """Two draws of one input, each by a program started afresh, are bit-identical."""
    data = _ring_input()
    first, info = match.offscreen(data)
    second, _ = match.offscreen(data)
    assert first.tobytes() == second.tobytes()
    assert info["pixels"] == list(PIXELS) and info["format"] == "a2b10g10r10"
    assert len(np.unique(first.reshape(-1, 3), axis=0)) > 10, "a scene, not a flat image"


@gpu_mark
def test_offscreen_writes_a_regions_codes_as_the_panels():
    """`--region` writes the panel's own codes there, rows from the top, the end excluded."""
    data = _ring_input()
    panel, _ = match.offscreen(data)
    region = (150, 60, 260, 170)
    cut, info = match.offscreen(data, region=region)
    assert info["region"] == list(region) and cut.shape == (110, 110, 3)
    assert np.array_equal(cut, panel[60:170, 150:260])


# ---------------------------------------------------------------------------
# Sensitivity: references drawn slightly wrong fail
# ---------------------------------------------------------------------------


def _half_px_deg(vp, at) -> float:
    """Half a pixel's width in degrees of true angle at `at`, along x."""
    row, col = _pixel_at(vp, at)
    x_cm, y_cm = viewport.sample_cm(vp, 2, (col, row, col + 1, row + 1))
    v = viewport.directions(x_cm[0], y_cm[0], vp.distance_cm)
    return math.degrees(math.acos(float(np.clip(v[0] @ v[1], -1.0, 1.0))))


def _forwards(image, calibration):
    """The transfer read forwards: each clipped weight taken as a level, its light as the level."""
    _, weights = exact._weights(image, calibration)
    out = np.empty_like(weights)
    for channel, transfer in enumerate(calibration.transfer):
        out[:, channel] = np.interp(np.clip(weights[:, channel], 0.0, 1.0), transfer.levels,
                                    transfer.fractions)
    return exact.codes(out.reshape(np.shape(image)))


WRONG = ("a shape 0.5 px larger", "an orientation 0.2 degrees off", "an edge 5% wider",
         "the transfer read forwards", "the eyes swapped")


@gpu_mark
@pytest.mark.parametrize("wrong", WRONG)
def test_a_reference_drawn_slightly_wrong_fails(wrong):
    """Each comparison can fail: against the same GPU codes, which match the reference drawn right,
    a reference drawn slightly wrong differs by more than one code."""
    cal = MEASURED
    trial = Trial(start="s", states=[], background_left=Gray(15.0), background_right=Gray(25.0))
    geometry = STEREOSCOPE if wrong == "the eyes swapped" else DIRECT
    setup = _setup(geometry, cal)
    shape = look.Rect(width=6.0, height=1.0)
    edge = look.RaisedCosine(width=0.8) if wrong == "an edge 5% wider" else look.Hard()
    item = Stimulus("s", at=(3.0, 2.0), disparity=0.4 if geometry is STEREOSCOPE else 0.0,
                    looks=look.Look(shape=shape, fill=look.Flat(color=Gray(60.0)), edge=edge,
                                    orientation=37.0))
    shown = _screen([item], geometry=geometry, calibration=cal, trial=trial)
    region = match.regions(setup, shown)[0]
    gpu = match.gpu_codes(setup, shown, 0, FRAME_PERIOD, region)
    match.assert_within_one_level(gpu, match.exact_codes(setup, shown, region))
    drawn = shown.items[0]
    if wrong == "a shape 0.5 px larger":
        grow = _half_px_deg(setup.viewports[0], drawn.at_left)
        reference = match.exact_codes(setup, replace(shown, items=(replace(drawn, shape=look.Rect(
            width=6.0 + grow, height=1.0 + grow)),)), region)
    elif wrong == "an orientation 0.2 degrees off":
        reference = match.exact_codes(setup, replace(shown, items=(replace(
            drawn, orientation=drawn.orientation + 0.2),)), region)
    elif wrong == "an edge 5% wider":
        reference = match.exact_codes(setup, replace(shown, items=(replace(
            drawn, edge=replace(drawn.edge, width=drawn.edge.width * 1.05)),)), region)
    elif wrong == "the transfer read forwards":
        vp, x0 = match.viewport_of(setup, region)
        reference = _forwards(exact.draw(shown, vp, region=(region[0] - x0, region[1], region[2] - x0,
                                                            region[3])), cal)
    else:
        left, right = setup.viewports
        assert region[2] <= left.width_px
        reference = match.exact_codes(setup, shown, region, vp=right)
    with pytest.raises(AssertionError, match="differ by more than one code"):
        match.assert_within_one_level(gpu, reference)
