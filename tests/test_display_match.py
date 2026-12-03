"""The display's drawer, off-screen, held to the exact definition (build E's Tasks 3 and 4; its design
§5.4, §6.1-§6.2).

`wlx-display offscreen` draws one frame into an image of the format direct mode presents and reads it
back (the plan's Call 11); every test here compares those codes with `exact.codes(exact.output_levels(
exact.draw(...)))`, **within one 10-bit code on every channel of every pixel**, over regions chosen by
the items' bounds (`_display_match.regions`, `demoscreen`'s boxes, widened). Scenes are drawn on the
rig's panel at a preview's pixels (`viewport.viewports(..., pixels=PIXELS)`: the same centimeters and
degrees, a coarser grid), through the sRGB default and a measured-style calibration whose three
transfers are no sRGB curve. **The GPU is held to `exact`, never the reverse.**

Task 4 adds gratings at several frames after their onset at three refresh rates (120, 240 and
500 Hz), a plaid and a multiplying grating, **the dithered path** an output with no 10-bit format
takes (`--format b8g8r8a8-dithered`, held to `exact.dither` by `_display_match.assert_dither_matches`),
the pop-out's heaviest screen at the rig's own 3840 × 2160 pixels, and the tiles that keep an item's
work inside its bounds (`pack::tiles`).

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


# ---------------------------------------------------------------------------
# Gratings over time (Task 4): `display_gpu`
# ---------------------------------------------------------------------------

#: The frame each grating appeared on: far from 0, so a phase timed from frame 0 instead is wrong.
ONSET = 10_000
#: Frames after onset the gratings are compared at, and the refresh rates' frame periods.
AFTER = (0, 1, 7, 239)
PERIODS = {"120 Hz": 1 / 120, "240 Hz": 1 / 240, "500 Hz": 1 / 500}


def _grating(name, at, shape, *, sf, phase, tf, mean=None, edge=None, orientation=0.0,
             backwards=False, contrast=0.6, **fields) -> Stimulus:
    """A grating drifting at `tf` toward its bars' +y, or the other way (`backwards`: its direction
    named 180° from the default), about `mean` or, with none, about what is below it."""
    direction = orientation + 270.0 if backwards else None
    fill = look.SineGrating(sf=sf, phase=phase, tf=tf, direction=direction,
                            contrast=Michelson(contrast), mean=mean)
    return Stimulus(name, at=at, looks=look.Look(shape=shape, fill=fill, edge=edge or look.Hard(),
                                                 orientation=orientation), **fields)


def _gratings_screen(frame, period, *, calibration=MEASURED):
    """Four gratings: each sign of drift, a declared and an undeclared mean (the second over a lit
    flat below it), a Gaussian and a hard aperture, off the axes and 15° out; one appeared ten frames
    before the others."""
    stimuli = [
        _grating("gauss declared", (4.0, 3.0), look.Circle(size=4.0), sf=1.5, phase=30.0, tf=4.0,
                 mean=Gray(40.0), edge=look.GaussianEdge(sigma=0.8, applies="contrast")),
        _flat("below", (-6.0, -3.0), look.Rect(width=5.0, height=4.0), color=Gray(45.0)),
        _grating("hard undeclared", (-6.0, -3.0), look.Rect(width=3.0, height=2.0), sf=2.5,
                 phase=-60.0, tf=3.0, backwards=True, orientation=37.0, layer=1),
        _grating("gauss far", (15.0, 2.0), look.Circle(size=4.0), sf=0.8, phase=145.0, tf=7.5,
                 backwards=True, mean=Gray(25.0), orientation=-20.0,
                 edge=look.GaussianEdge(sigma=1.0, applies="contrast")),
        _grating("hard still", (-15.0, 4.0), look.Circle(size=3.0), sf=3.0, phase=90.0, tf=0.0,
                 edge=look.Hard(applies="contrast")),
    ]
    onsets = {s.name: ONSET for s in stimuli}
    onsets["gauss far"] = ONSET - 10
    return screen.resolve({s.name: s for s in stimuli}, {}, Trial(start="s", states=[],
                          background=Gray(20.0)), DIRECT, frame_period=period, frame=frame,
                          onsets=onsets, calibration=calibration)


@gpu_mark
@pytest.mark.parametrize("after", AFTER)
@pytest.mark.parametrize("rate", PERIODS)
def test_gratings_match_exact_at_several_frames(rate, after):
    """Gratings at frames 0, 1, 7 and 239 after their onset, at 120, 240 and 500 Hz: sf, phase,
    each sign of drift, a declared and an undeclared mean, in a Gaussian and a hard aperture; the
    phase is the host's, in f64 from the frame and the onset (`pack::phase0`)."""
    period = PERIODS[rate]
    shown = _gratings_screen(ONSET + after, period)
    drifts = {item.name: item.fill.tf for item in shown.items if item.name != "below"}
    assert drifts["gauss declared"] > 0 > drifts["hard undeclared"] and drifts["gauss far"] < 0
    means = {item.name: item.fill.mean_xyz for item in shown.items if item.name != "below"}
    assert means["hard undeclared"] is None and means["gauss declared"] is not None
    assert {item.onset_frame for item in shown.items} == {ONSET, ONSET - 10}
    setup = _setup(calibration=MEASURED)
    assert _matches(setup, shown) >= 4
    if after:
        # The drift moved the light: a frame later is another image, so the frame is read.
        before = match.gpu_panel(setup, _gratings_screen(ONSET, period), ONSET, period)
        assert not np.array_equal(match.gpu_panel(setup, shown, shown.frame, period), before)


def _plaid(calibration):
    gauss = look.GaussianEdge(sigma=1.2, applies="contrast")
    return [_grating("a", (3.0, 1.0), look.Circle(size=5.0), sf=1.2, phase=20.0, tf=2.0,
                     edge=gauss, orientation=30.0, combine="add", contrast=0.4),
            _grating("b", (3.0, 1.0), look.Circle(size=5.0), sf=2.0, phase=-45.0, tf=3.5,
                     backwards=True, edge=gauss, orientation=120.0, combine="add", contrast=0.4,
                     layer=1)]


@gpu_mark
@pytest.mark.parametrize("calibration", CALIBRATIONS)
def test_a_plaid_of_two_added_gratings_matches_exact(calibration):
    """Two gratings added at one place, at right angles and drifting apart: each adds its light beyond
    the background, so they make a plaid about it (`exact._compose`'s "add")."""
    cal = CALIBRATIONS[calibration]
    stimuli = _plaid(cal)
    shown = screen.resolve({s.name: s for s in stimuli}, {}, Trial(start="s", states=[],
                           background=Gray(20.0)), DIRECT, frame_period=FRAME_PERIOD,
                           frame=ONSET + 17, onsets={"a": ONSET, "b": ONSET}, calibration=cal)
    assert [item.combine for item in shown.items] == ["add", "add"]
    setup = _setup(calibration=cal)
    assert _matches(setup, shown) == 1
    # Each grating's light is in the plaid: it is neither one alone.
    for alone in shown.items:
        single = replace(shown, items=(alone,))
        region = match.regions(setup, shown)[0]
        assert not np.array_equal(match.gpu_codes(setup, single, shown.frame, FRAME_PERIOD, region),
                                  match.gpu_codes(setup, shown, shown.frame, FRAME_PERIOD, region))


@gpu_mark
@pytest.mark.parametrize("calibration", CALIBRATIONS)
def test_a_multiplying_grating_matches_exact(calibration):
    """A drifting grating in a Gaussian window multiplying the contrast below it: a lit rectangle and
    a static grating it half covers; its weight 0 still leaves the whole viewport as it was, so the
    region is the whole viewport (`pack::bounds`)."""
    cal = CALIBRATIONS[calibration]
    stimuli = [
        _flat("below", (1.0, 0.0), look.Rect(width=8.0, height=5.0), color=Gray(50.0)),
        _grating("under", (-3.0, 1.0), look.Circle(size=5.0), sf=1.0, phase=0.0, tf=0.0,
                 contrast=0.5, layer=1),
        _grating("gain", (0.0, 0.5), look.Circle(size=7.0), sf=1.8, phase=75.0, tf=5.0,
                 edge=look.GaussianEdge(sigma=1.5, applies="contrast"), orientation=60.0,
                 combine="multiply", contrast=0.7, layer=2),
    ]
    shown = screen.resolve({s.name: s for s in stimuli}, {}, Trial(start="s", states=[],
                           background=Gray(20.0)), DIRECT, frame_period=FRAME_PERIOD,
                           frame=ONSET + 7, onsets={s.name: ONSET for s in stimuli}, calibration=cal)
    assert shown.items[-1].combine == "multiply"
    setup = _setup(calibration=cal)
    assert match.regions(setup, shown) == [(0, 0, PIXELS[0], PIXELS[1])]
    assert _matches(setup, shown) == 1


# ---------------------------------------------------------------------------
# The dithered path (Task 4): `display_gpu`
# ---------------------------------------------------------------------------


def _dither_matches(setup, shown, regions=None, frame_period=FRAME_PERIOD) -> int:
    """Every region's dithered GPU codes against `exact.dither`'s values, but on the patches."""
    regions = regions or match.regions(setup, shown)
    for region in regions:
        gpu = match.gpu_codes(setup, shown, shown.frame, frame_period, region,
                              format=match.DITHERED)
        values = match.exact_dithered(setup, shown, region)
        patches = match.patch_mask(setup, region)
        values[patches] = gpu[patches] + 0.5
        try:
            match.assert_dither_matches(gpu, values)
        except AssertionError as differs:
            raise AssertionError(f"region {region}: {differs}") from None
    return len(regions)


def _dither_scene(geometry):
    """A low-contrast grating (many levels between two 8-bit codes), a raised-cosine disc and a flat
    light, through the measured-style calibration."""
    trial = Trial(start="s", states=[], background_left=Gray(18.0), background_right=Gray(22.0))
    stimuli = [
        _grating("faint", (-4.0, 1.0), look.Circle(size=6.0), sf=0.7, phase=10.0, tf=2.0,
                 contrast=0.05, edge=look.GaussianEdge(sigma=1.5, applies="contrast")),
        Stimulus("soft", at=(5.0, -2.0), looks=look.Look(shape=look.Circle(size=4.0),
                                                       fill=look.Flat(color=Gray(30.0)),
                                                       edge=look.RaisedCosine(width=1.5))),
        _flat("flat", (9.0, 4.0), look.Rect(width=2.0, height=2.0), color=Gray(21.0),
              orientation=20.0),
    ]
    return screen.resolve({s.name: s for s in stimuli}, {}, trial, geometry,
                          frame_period=FRAME_PERIOD, frame=ONSET + 3,
                          onsets={s.name: ONSET for s in stimuli}, calibration=MEASURED)


@gpu_mark
@pytest.mark.parametrize("geometry", ("direct", "stereoscope"))
def test_the_dithered_path_matches_exacts_model(geometry):
    """`--format b8g8r8a8-dithered`, an output with no 10-bit format: each eye's every pixel but the
    patches' strip within one 8-bit code of `exact.dither`'s, and its code exactly wherever the
    definition's value is clear of a boundary (`_display_match.assert_dither_matches`); the patches
    full drive or none, undithered; two draws bit-identical; and the pattern is really there: the
    codes are not the levels rounded."""
    geo = DIRECT if geometry == "direct" else STEREOSCOPE
    setup = _setup(geo, MEASURED)
    shown = _dither_scene(geo)
    whole = _whole_eyes(setup)
    assert _dither_matches(setup, shown, regions=whole) == len(setup.viewports)
    panel, info = match.gpu_run(setup, shown, shown.frame, FRAME_PERIOD, format=match.DITHERED)
    assert info["format"] == "b8g8r8a8-dithered" and info["bits"] == 8 and panel.max() <= 255
    data = display.offscreen_input(setup, shown, shown.frame, FRAME_PERIOD)
    again, _ = match.offscreen(data, extra=("--format", match.DITHERED))
    assert again.tobytes() == panel.tobytes()
    flip = setup.flip_patch.rect(PIXELS)
    assert (panel[flip[1]:flip[3], flip[0]:flip[2]] == 255).all()
    task = setup.task_patch.rect(PIXELS)
    assert (panel[task[1]:task[3], task[0]:task[2]] == 0).all()
    region = whole[0]
    rounded = exact.codes(match.exact_levels(setup, shown, region), bits=8)
    cut = panel[region[1]:region[3], region[0]:region[2]]
    assert (cut != rounded).mean() > 0.05, "dithered, not rounded"
    # Over the flat light's middle the codes take more than one value, and their mean is its level.
    named = {item.name: item for item in shown.items}
    row, col = _pixel_at(setup.viewports[0], named["flat"].at_left)
    middle = panel[row - 4:row + 4, col - 4:col + 4]
    level = match.exact_levels(setup, shown, (col, row, col + 1, row + 1))[0, 0]
    assert len(np.unique(middle.reshape(-1, 3), axis=0)) > 1
    assert np.abs(middle.reshape(-1, 3).mean(axis=0) / 255 - level).max() <= 1 / 1023


def _light_making(cal, levels):
    """The light that makes `levels` on `cal`, a calibration whose transfers are straight lines
    (each level its primary's weight): the primaries' sum at those weights, as xyY."""
    primaries = np.array([to_xyz(p) for p in (cal.red, cal.green, cal.blue)]).T
    x, y, z = primaries @ np.asarray(levels, dtype=float)
    return xyY(x / (x + y + z), y / (x + y + z), y)


@gpu_mark
def test_a_light_a_sixty_fourth_of_a_code_from_a_boundary_is_dithered_exactly():
    """A flat light whose dithered value lands 1/64 of a code from a boundary at one threshold on
    each channel (red just above it at the pattern's lowest threshold, green just above it at a
    middle one, blue just below it at the highest): every pixel's code is `exact.dither`'s exactly, since no value is nearer a
    boundary than 1/64 of a code, far beyond the GPU's error on one flat light. A pattern's threshold
    shifted by as little as 1/32 of a code, which `assert_dither_matches` allows near a boundary, is
    caught here."""
    cal = measured()
    assert all(t.levels == (0.0, 1.0) == t.fractions for t in cal.transfer)
    steps = 1 / 16
    values = (100 + 1 / 64 - 0.5 * steps, 151 + 1 / 64 - 7.5 * steps, 60 - 1 / 64 - 15.5 * steps)
    light = _light_making(cal, [v / 255 for v in values])
    setup = _setup(DIRECT, cal)
    shown = screen.resolve({}, {}, Trial(start="s", states=[], background=light), DIRECT,
                           frame_period=FRAME_PERIOD, frame=0, calibration=cal)
    region = _whole_eyes(setup)[0]
    exact_values = match.exact_dithered(setup, shown, region)
    frac = exact_values - np.floor(exact_values)
    assert np.minimum(frac, 1 - frac).min() > 0.99 / 64
    gpu = match.gpu_codes(setup, shown, 0, FRAME_PERIOD, region, format=match.DITHERED)
    want = np.floor(exact_values).astype(np.uint16)
    # Red and blue sit one threshold from a step every pixel's code stays clear of; green steps
    # between two codes across the pattern.
    assert [sorted(np.unique(want[..., c]).tolist()) for c in range(3)] == [[100], [150, 151], [59]]
    assert np.array_equal(gpu, want), int((gpu != want).sum())


@gpu_mark
def test_the_dither_pattern_transposed_fails(monkeypatch):
    """The dithered comparison can fail: against the same GPU codes, which match `exact.dither`'s
    pattern, the pattern transposed is refused, though every code it gives is within one code."""
    setup = _setup(DIRECT, MEASURED)
    shown = _dither_scene(DIRECT)
    region = _whole_eyes(setup)[0]
    gpu = match.gpu_codes(setup, shown, shown.frame, FRAME_PERIOD, region, format=match.DITHERED)
    match.assert_dither_matches(gpu, match.exact_dithered(setup, shown, region))
    monkeypatch.setattr(exact, "DITHER", exact.DITHER.T.copy())
    wrong = match.exact_dithered(setup, shown, region)
    assert (np.abs(gpu.astype(int) - np.floor(wrong)) <= 1).all()
    with pytest.raises(AssertionError, match="differ where the reference is clear of a boundary"):
        match.assert_dither_matches(gpu, wrong)


def test_the_dithered_comparison_allows_a_boundary_and_nothing_else():
    """`assert_dither_matches`: one code off is allowed only within `NEAR` of a code's boundary."""
    values = np.full((2, 3, 3), 100.5)
    gpu = np.full((2, 3, 3), 100, dtype=np.uint16)
    match.assert_dither_matches(gpu, values)
    values[0, 0, 0] = 101.0 + match.NEAR / 2
    match.assert_dither_matches(gpu, values)
    values[0, 1, 1] = 100.0 + match.NEAR * 1.5
    gpu[0, 1, 1] = 99
    with pytest.raises(AssertionError, match="^0 of 6 pixels differ by more than one code and 1 differ"):
        match.assert_dither_matches(gpu, values)
    gpu[0, 1, 1] = 100
    gpu[1, 2, 2] = 102
    with pytest.raises(AssertionError, match="^1 of 6 pixels differ by more than one code"):
        match.assert_dither_matches(gpu, values)
    with pytest.raises(AssertionError, match="the GPU drew"):
        match.assert_dither_matches(gpu[:1], values)


# ---------------------------------------------------------------------------
# The pop-out's heaviest screen, and the tiles (Task 4): `display_gpu`, wl-xtasks required
# ---------------------------------------------------------------------------

#: The pop-out's two stimuli its heaviest screen shows: the fixation point and the ring.
POPOUT_SHOWN = ("fix", "search")


def _heaviest():
    """**The pop-out's heaviest screen**, on the rig's own panel: its ring at its largest array (the
    `set_size` setting's top, 36 since the PI's 2026-11-19) and its fixation point, every other
    setting at its start, the pool's first pairing, through the sRGB standard, as a demo's world
    resolves a frame (`tools/measure_demo_drawing.py`'s `heaviest`, at the top instead of 12)."""
    from _demo import POPOUT, xtasks_or_skip
    from wl_xcon.cli import _load_task
    from wl_xcon.task import Show, actions_of

    task = _load_task(xtasks_or_skip() / POPOUT)
    (size,) = [param for param in task.params if param.name == "set_size"]
    values = {param.name: param.start for param in task.params if param.start is not None}
    odd, among = task.pool.choices[0]
    values.update(odd_color=odd, distractor_color=among, set_size=size.high)
    shown = {action.stimulus.name: action.stimulus for _, action in actions_of(task.trial)
             if isinstance(action, Show)}
    drawn = screen.resolve({name: shown[name] for name in POPOUT_SHOWN}, values, task.trial, DIRECT,
                           frame_period=FRAME_PERIOD, frame=1, calibration=SRGB)
    return drawn, size.high


def _rig_setup() -> display.Setup:
    """The rig's panel at its own pixels, direct view, its patches where the rig puts them."""
    return display.Setup(viewports=viewport.viewports(RIG, DIRECT), calibration=SRGB,
                         task_patch=RIG.task_patch, flip_patch=RIG.flip_patch, pixels=RIG.pixels)


@gpu_mark
def test_the_popout_heaviest_screen_matches_exact():
    """The pop-out at its largest array and its fixation point, at 3840 × 2160: every item's region
    and the fixation point's within one code of `exact`'s."""
    shown, top = _heaviest()
    assert top == 36 and len(shown.items) == top + 1
    assert [item.name for item in shown.items] == ["fix"] + [f"search.{i}" for i in range(top)]
    setup = _rig_setup()
    regions = match.regions(setup, shown)
    vp = setup.viewports[0]
    for item in shown.items:
        a, b, c, d = demoscreen._box(item, vp)
        assert any(r[0] <= a and r[1] <= b and c <= r[2] and d <= r[3] for r in regions), item.name
    assert _matches(setup, shown, regions=regions) == len(regions)
    _, info = match.gpu_run(setup, shown, shown.frame, shown.frame_period)
    assert info["pixels"] == [3840, 2160]


@gpu_mark
def test_items_outside_their_bounds_cost_nothing_and_change_nothing():
    """The heaviest screen with one disc moved off its region: to an empty place on the panel, every
    other item's region keeps its codes bit for bit and its old place is what `exact` draws without
    it; off the panel, it changes no code of the panel the screen without it draws, and **costs
    nothing**: the drawer's work (`visits`, the tiles' items) is the screen without it's."""
    shown, _ = _heaviest()
    setup = _rig_setup()
    moved_index = 5
    disc = shown.items[1 + moved_index]
    assert disc.name == f"search.{moved_index}"
    others = [item for item in shown.items if item is not disc]
    without = replace(shown, items=tuple(others))
    original, seen = match.gpu_run(setup, shown, shown.frame, shown.frame_period)
    alone, seen_without = match.gpu_run(setup, without, shown.frame, shown.frame_period)
    # Each item costs the tiles its box touches and no others: the whole screen's work is theirs.
    vp = setup.viewports[0]
    cost = {item.name: match.tiles_touched(demoscreen._box(item, vp)) for item in shown.items}
    assert seen["visits"] == sum(cost.values()) and seen_without["visits"] == seen["visits"] - cost[disc.name]
    panel_tiles = -(-RIG.pixels[0] // match.TILE_PX) * -(-RIG.pixels[1] // match.TILE_PX)
    assert seen["visits"] < len(shown.items) * panel_tiles / 100

    def place(at):
        return replace(shown, items=tuple(replace(item, at_left=at, at_right=at) if item is disc
                                          else item for item in shown.items))

    own = match.regions(setup, replace(shown, items=(disc,)))[0]
    elsewhere = place((-20.0, 10.0))
    moved, seen_moved = match.gpu_run(setup, elsewhere, shown.frame, shown.frame_period)
    new_box = demoscreen._box(elsewhere.items[1 + moved_index], vp)
    assert seen_moved["visits"] == seen_without["visits"] + match.tiles_touched(new_box)
    # Its neighbors' regions reach into its old box; there alone it may change a code.
    a, b, c, d = demoscreen._box(disc, vp)
    kept = np.ones(original.shape[:2], dtype=bool)
    kept[b:d, a:c] = False
    for region in match.regions(setup, without):
        x0, y0, x1, y1 = region
        same = moved[y0:y1, x0:x1] == original[y0:y1, x0:x1]
        assert same[kept[y0:y1, x0:x1]].all(), region
    x0, y0, x1, y1 = own
    match.assert_within_one_level(moved[y0:y1, x0:x1], match.exact_codes(setup, without, own))
    assert not np.array_equal(moved[y0:y1, x0:x1], original[y0:y1, x0:x1])
    away = place((60.0, 0.0))
    assert demoscreen._box(away.items[1 + moved_index], vp) is None
    gone, seen_away = match.gpu_run(setup, away, shown.frame, shown.frame_period)
    assert seen_away["visits"] == seen_without["visits"]
    assert np.array_equal(gone, alone)


@gpu_mark
def test_a_grating_a_quarter_sample_off_fails():
    """The gratings' comparison can fail: against the same GPU codes, a reference whose grating's
    phase is a quarter of one sample's width off (a sixteenth of a pixel, at 4 × 4 samples) is
    refused."""
    setup = _setup(calibration=MEASURED)
    period = PERIODS["500 Hz"]
    shown = _gratings_screen(ONSET + 239, period)
    named = {item.name: item for item in shown.items}
    grating = named["gauss declared"]
    region = match.regions(setup, replace(shown, items=(grating,)))[0]
    gpu = match.gpu_codes(setup, shown, shown.frame, period, region)
    match.assert_within_one_level(gpu, match.exact_codes(setup, shown, region))
    sample_deg = 2 * _half_px_deg(setup.viewports[0], grating.at_left) / exact.SUPERSAMPLE
    shift = 360.0 * grating.fill.sf * sample_deg / 4
    off = replace(grating, fill=replace(grating.fill, phase=grating.fill.phase + shift))
    wrong = replace(shown, items=tuple(off if item is grating else item for item in shown.items))
    with pytest.raises(AssertionError, match="differ by more than one code"):
        match.assert_within_one_level(gpu, match.exact_codes(setup, wrong, region))


# ---------------------------------------------------------------------------
# Empty tiles (Task 10b): a tile no item's bounds touch is written without the canvas
# ---------------------------------------------------------------------------


def _listed(setup, shown) -> np.ndarray:
    """**How many items each of the drawer's tiles lists** (`pack::tiles`), `(rows, cols)` of tiles:
    each item's box in each viewport whose eye sees it (`demoscreen._box`, which `pack::bounds` is
    held to bit for bit), placed at that viewport's first column, counted once in each tile it
    touches."""
    across, down = -(-setup.pixels[0] // match.TILE_PX), -(-setup.pixels[1] // match.TILE_PX)
    counts = np.zeros((down, across), dtype=np.int64)
    for item in shown.items:
        touched = np.zeros_like(counts, dtype=bool)
        x0 = 0
        for vp in setup.viewports:
            box = demoscreen._box(item, vp) if demoscreen._sees(item.eye, vp) else None
            if box is not None:
                a, b, c, d = box
                touched[b // match.TILE_PX:(d - 1) // match.TILE_PX + 1,
                        (a + x0) // match.TILE_PX:(c + x0 - 1) // match.TILE_PX + 1] = True
            x0 += vp.width_px
        counts += touched
    return counts


def _paths(setup, shown) -> tuple[np.ndarray, np.ndarray]:
    """Two pixel masks of the panel, `(rows, cols)`, neither on a patch: **the empty tiles' pixels**
    (written without the canvas) and **the canvas's background**: pixels of a tile that lists an
    item but outside every item's box, which the canvas draws with no item reaching them."""
    rows, cols = setup.pixels[1], setup.pixels[0]
    listed = _listed(setup, shown) > 0
    in_listed = np.repeat(np.repeat(listed, match.TILE_PX, axis=0), match.TILE_PX, axis=1)
    in_listed = in_listed[:rows, :cols]
    boxed = np.zeros((rows, cols), dtype=bool)
    x0 = 0
    for vp in setup.viewports:
        for item in shown.items:
            box = demoscreen._box(item, vp) if demoscreen._sees(item.eye, vp) else None
            if box is not None:
                a, b, c, d = box
                boxed[b:d, a + x0:c + x0] = True
        x0 += vp.width_px
    patches = match.patch_mask(setup, (0, 0, cols, rows))
    return ~in_listed & ~patches, in_listed & ~boxed & ~patches


def _on_a_tile_edge(item, vp, side: str):
    """The item moved, along the axis `side` names, until its box's `side` edge lies on a tile's
    edge: the next pixel past it is a tile no item's bounds touch (where no other item is near)."""
    for step in range(600):
        shift = step * 0.02
        x, y = item.at_left
        at = (x + shift, y) if side in ("left", "right") else (x, y + shift)
        moved = replace(item, at_left=at, at_right=at)
        a, b, c, d = demoscreen._box(moved, vp)
        if {"left": a, "right": c, "top": b, "bottom": d}[side] % match.TILE_PX == 0:
            return moved
    raise AssertionError(f"no place within 12° puts {item.name}'s {side} edge on a tile's edge")


def _edge_scene(calibration):
    """Four discs on the preview's panel, each moved until one side of its box (left, right, top,
    bottom) lies on a tile's edge, and a grating, through `calibration`."""
    stimuli = [_flat(side, at, look.Circle(size=2.0), color=Gray(45.0 + 5 * i))
               for i, (side, at) in enumerate((("left", (-14.0, 6.0)), ("right", (-4.0, -6.0)),
                                               ("top", (6.0, 6.0)), ("bottom", (14.0, -6.0))))]
    stimuli.append(_grating("grating", (-20.0, -10.0), look.Circle(size=3.0), sf=1.0, phase=0.0,
                            tf=0.0, contrast=0.5))
    shown = _screen(stimuli, calibration=calibration)
    vp = _setup(calibration=calibration).viewports[0]
    items = tuple(_on_a_tile_edge(item, vp, item.name) if item.name != "grating" else item
                  for item in shown.items)
    return replace(shown, items=items)


def _edge_strips(setup, shown) -> dict[str, tuple[int, int, int, int]]:
    """For each disc, the panel pixels just past its box's edge on a tile's edge, `(x0, y0, x1, y1)`:
    one column or row of the empty tile next to it, as long as the box's side."""
    vp = setup.viewports[0]
    out = {}
    for item in shown.items:
        if item.name == "grating":
            continue
        a, b, c, d = demoscreen._box(item, vp)
        out[item.name] = {"left": (a - 1, b, a, d), "right": (c, b, c + 1, d),
                          "top": (a, b - 1, c, b), "bottom": (a, d, c, d + 1)}[item.name]
    return out


@gpu_mark
@pytest.mark.parametrize("format", (match.TEN_BIT, match.DITHERED))
@pytest.mark.parametrize("calibration", CALIBRATIONS)
def test_an_empty_tile_is_drawn_as_exact_draws_it_up_to_an_items_edge(calibration, format):
    """**A tile no item's bounds touch is written without the canvas, and it must not show it**
    (Task 10b): four discs, each with one side of its box on a tile's edge, so the next pixel is an
    empty tile's; every pixel of the panel but the patches within one code of `exact`'s (the
    dithered path: `exact.dither`'s, as `assert_dither_matches` holds it), the strips just past each
    disc's edge included; and every empty tile's pixel **bit for bit the canvas's own background**
    (the pixels of a listed tile no item reaches; dithered: at the same place in the pattern), so
    the two paths write one background. The tiles the test counts are the drawer's: their items
    sum to its `visits`."""
    cal = CALIBRATIONS[calibration]
    setup = _setup(calibration=cal)
    shown = _edge_scene(cal)
    listed = _listed(setup, shown)
    panel, info = match.gpu_run(setup, shown, shown.frame, FRAME_PERIOD, format=format)
    assert info["visits"] == int(listed.sum()), (info["visits"], int(listed.sum()))
    strips = _edge_strips(setup, shown)
    assert set(strips) == {"left", "right", "top", "bottom"}
    for side, (x0, y0, x1, y1) in strips.items():
        # The strip is an empty tile's, next to the disc's box: what the test is for.
        assert (listed[y0 // match.TILE_PX:(y1 - 1) // match.TILE_PX + 1,
                       x0 // match.TILE_PX:(x1 - 1) // match.TILE_PX + 1] == 0).all(), side
    empty, canvas = _paths(setup, shown)
    assert empty.sum() > 0.5 * empty.size and canvas.sum() > 0, (empty.sum(), canvas.sum())
    whole = _whole_eyes(setup)
    if format == match.TEN_BIT:
        assert _matches(setup, shown, regions=whole + list(strips.values())) == len(whole) + 4
        codes = np.unique(panel[canvas], axis=0)
        assert len(codes) == 1, codes
        assert (panel[empty] == codes[0]).all(), np.unique(panel[empty], axis=0)
    else:
        assert _dither_matches(setup, shown, regions=whole + list(strips.values())) == len(whole) + 4
        rows, cols = np.indices(empty.shape)
        phase = (rows % 4) * 4 + cols % 4
        for p in range(16):
            codes = np.unique(panel[canvas & (phase == p)], axis=0)
            assert len(codes) == 1, (p, codes)
            assert (panel[empty & (phase == p)] == codes[0]).all(), p


@gpu_mark
def test_the_popout_heaviest_screens_empty_tiles_are_its_background():
    """At the rig's 3840 × 2160, the pop-out's heaviest screen: about 96% of its tiles list no item.
    Every pixel of those tiles but the patches is bit for bit the canvas's own background (the
    pixels of a listed tile no item reaches), which is within one code of `exact`'s; and the ring of
    tiles around the fixation point's, empty, up to its edge, within one code of `exact`'s."""
    shown, _ = _heaviest()
    setup = _rig_setup()
    listed = _listed(setup, shown)
    panel, info = match.gpu_run(setup, shown, shown.frame, shown.frame_period)
    assert info["visits"] == int(listed.sum())
    assert (listed == 0).mean() > 0.9
    empty, canvas = _paths(setup, shown)
    codes = np.unique(panel[canvas], axis=0)
    assert len(codes) == 1, codes
    assert (panel[empty] == codes[0]).all(), np.unique(panel[empty], axis=0)
    row, col = np.argwhere(empty)[0]
    match.assert_within_one_level(panel[row:row + 1, col:col + 1],
                                  match.exact_codes(setup, shown, (col, row, col + 1, row + 1)))
    vp = setup.viewports[0]
    a, b, c, d = demoscreen._box(shown.items[0], vp)
    assert shown.items[0].name == "fix"
    t = match.TILE_PX
    ring = ((a // t - 1) * t, (b // t - 1) * t, ((c - 1) // t + 2) * t, ((d - 1) // t + 2) * t)
    tiles = listed[ring[1] // t:ring[3] // t, ring[0] // t:ring[2] // t]
    assert (tiles[0] == 0).all() and (tiles[-1] == 0).all()
    assert (tiles[:, 0] == 0).all() and (tiles[:, -1] == 0).all()
    assert _matches(setup, shown, regions=[ring]) == 1
