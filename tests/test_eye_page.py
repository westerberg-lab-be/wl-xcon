"""**What the console's eye screens say** (the eye-calibration block's design §7 to §10; `web`), read
from the page's text with no browser, so the suite tests it on a computer that has none."""

from __future__ import annotations

import html as _html
import re
from types import SimpleNamespace

import pytest

from wl_xcon import web
from wl_xcon.link import EyeDot, EyeFrame

#: A viewer who may act, as the page at the box is given.
VIEW = SimpleNamespace(can_write=True, signin=False, https_page=False)
CENTER = EyeDot(0.0, 0.0, 2, 2, 2, "done")
FAR = EyeDot(10.0, 5.0, 0, 0, 2, "out of the tracker's reach")
NEVER = EyeDot(-10.0, 0.0, 1, 0, 2, "never held")


def _said(drawn: str) -> str:
    """The page's words, without its tags."""
    return " ".join(_html.unescape(re.sub(r"<[^>]*>", " ", drawn)).split())


def _eye(**given) -> EyeFrame:
    return EyeFrame(**{**dict(
        version=3, shift_left=(0.0, 0.0), shift_right=(0.0, 0.0), quality_left="poor",
        quality_right="fair", used="right", awaiting="choice", dots=(CENTER, FAR, NEVER),
        miss_left=1.62, miss_right=0.71, kind_left="affine", kind_right="second_order",
        per_dot_left=((0.0, 0.0, 0.5, 0.3, 0.4), (-10.0, 0.0, 2.0, -8.0, 0.0)),
        per_dot_right=((0.0, 0.0, 0.25, 0.25, 0.0),),
        choices=(("repeat", "", "shows 2 dots again"), ("simpler", "right", "straight lines"),
                 ("last", "none", "no map of it is left"), ("anyway", "right", "goes on")),
    ), **given})


@pytest.mark.parametrize("value, said", [
    (0.804, "0.80°"), (-0.5, "-0.50°"), (0.0, "0.00°"), (1.0, "1.0°"), (12.34, "12.3°")])
def test_degrees_have_two_places_under_one_and_one_above(value, said):
    assert web._deg(value) == said


@pytest.mark.parametrize("pair, said", [
    (None, "—"), ((0.5, 0.25), "0.50° right, 0.25° up"), ((-0.5, -1.25), "0.50° left, 1.25° down")])
def test_an_offset_is_said_by_its_directions(pair, said):
    assert web._offset(pair) == said


def test_a_miss_is_drawn_four_times_longer_toward_where_the_map_puts_the_gaze():
    """0.3° right and 0.4° up at 10 px a degree: 12 px right and 16 px up, the page's y down."""
    drawn = web._miss_arrow("left", 100.0, 100.0, CENTER, (0.5, 0.3, 0.4), 10.0)
    assert 'class="miss l"' in drawn and "casing" not in drawn
    assert 'd="M100.0 100.0L112.0 84.0"' in drawn and 'cx="112.0" cy="84.0"' in drawn
    assert "<title>left eye off by 0.50° at the center</title>" in drawn
    assert 'class="casing"' in web._miss_arrow("right", 100.0, 100.0, CENTER, (0.5, 0.3, 0.4), 10.0)


@pytest.mark.parametrize("which", ["left", "right"])
def test_a_long_miss_is_cut_at_three_degrees_and_says_so(which):
    """2° right would be drawn as 8°: it ends at 3°, 30 px, in a bar across it."""
    drawn = web._miss_arrow(which, 100.0, 100.0, CENTER, (2.0, 2.0, 0.0), 10.0)
    assert f'class="miss {which[0]} cut"' in drawn and "<circle" not in drawn
    assert 'd="M100.0 100.0L130.0 100.0"' in drawn and 'd="M130.0 106.0L130.0 94.0"' in drawn
    assert f"<title>{which} eye off by 2.0° at the center, longer than drawn</title>" in drawn


def test_the_dots_set_aside_are_named_by_place_and_reason():
    assert _said(web._set_aside_said(_eye())) == (
        "Out of the tracker's reach: 10° right, 5° up Never held: 10° left")
    assert web._set_aside_said(_eye(dots=(CENTER,))) == ""


def test_a_poor_result_says_why():
    assert web._poor_reasons(_eye()) == (
        "The left eye's map is off by about 1.6° on average. 1 dot was never held: 10° left. "
        "1 dot was out of the tracker's reach: 10° right, 5° up. The right eye's map is fair.")
    assert web._poor_reasons(_eye(quality_right="no map", miss_right=None, dots=(NEVER, NEVER))) == (
        "The left eye's map is off by about 1.6° on average. The right eye's map is not made: too "
        "few dots were held. 2 dots were never held: 10° left; 10° left.")


def test_a_poor_results_screen_gives_each_eye_and_its_four_choices():
    """Each eye's miss, worst dot and kind; the eyes the tasks will use; every choice sent as the
    controller knows it, last session's grayed where it would leave no eye."""
    drawn = web._poor(None, _eye(), VIEW)
    said = _said(drawn)
    assert "calibration is poor The left eye's map is off by about 1.6° on average." in said
    left, right = (re.search(rf'<section [^>]*data-eye="{which}">.*?</section>', drawn).group()
                   for which in ("left", "right"))
    assert "1.6° off on average" in _said(left) and "Worst: 2.0°, 10° left" in _said(left)
    assert "Straight-line map, 1 of 3 dots" in _said(left)
    assert "0.71° off on average" in _said(right) and "Worst: 0.25°, the center" in _said(right)
    assert "Curved map, 1 of 3 dots" in _said(right)
    buttons = dict(re.findall(r'data-act="choose" data-choice="(\w+)"([^>]*)>', drawn))
    assert list(buttons) == ["repeat", "simpler", "last", "anyway"]
    assert [choice for choice, state in buttons.items() if "disabled" in state] == ["last"]
    assert "shows 2 dots again tasks use decided after the repeat" in said


def test_a_reruns_two_maps_stand_side_by_side_with_both_choices():
    drawn = web._rerun_choice(_eye(
        rerun="awaiting", old_quality_left="fair", old_miss_left=0.9, new_quality_left="good",
        new_miss_left=0.4, old_quality_right="poor", old_miss_right=1.5,
        new_quality_right="no map", new_miss_right=None), VIEW)
    rows = [_said(row) for row in re.findall(r"<tr>.*?</tr>", drawn)]
    assert [row[-len(end):] for row, end in zip(rows[1:], (
        "Left eye fair 0.90° good 0.40°", "Right eye poor 1.5° no map —"))] == [
        "Left eye fair 0.90° good 0.40°", "Right eye poor 1.5° no map —"]
    assert re.findall(r'data-act="(\w+)"', drawn) == ["use_new", "keep_old"]
    assert "disabled" not in drawn
