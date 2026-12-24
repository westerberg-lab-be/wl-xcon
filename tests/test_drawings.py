"""**The once-per-task description the setting drawings are drawn from** (`wl_xcon/drawings.py`; the
setting drawings design's §5.1-§5.3; its plan's Task 4).

What is held here: every one of the pop-out's 52 settings and its four groups has a drawing, the
ceilings none, each kind as the design's table gives it, and a task with no list is placed by its
structure alone; the timeline walks the correct path, its errors branches to their timeout, and the
catch trial's ends as a correct reject; the marks are the allocation's names in words, no outcome
among them; the description holds names, never values; the screen carries each viewport's numbers;
each hue's linear sRGB is its set's; the key moves with the viewports and nothing else given; the
relations cover each estimated code the pop-out can give, and **carry what the checks read**: a
reference evaluator reading only the relations and the values says the codes `check.laid_out`
says, on both rigs (`_estimate`, the arithmetic the page's estimate ports); and `describe` raises
on nothing it cannot place.
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path

import pytest

from _demo import xtasks_or_skip
from _rig import DIRECT, RIG, STEREOSCOPE
from wl_xcon import drawings
from wl_xcon.check import laid_out, special_share
from wl_xcon.cli import _load_allocation, _load_task
from wl_xcon.codes import Allocation
from wl_xcon.geometry import Geometry, circle_extent_deg, ring_spacing_deg
from wl_xcon.photometry import SRGB, realized
from wl_xcon.task import (
    EVERY_TASKS,
    After,
    Disc,
    Entered,
    Exited,
    Hold,
    Mark,
    On,
    Outcome,
    P,
    Param,
    Polar,
    Show,
    State,
    Stimulus,
    Task,
    Tolerances,
    Trial,
    Window,
)
from wl_xcon.viewport import viewports

ALLOCATION = Path("tasks/allocation.py")
#: The two ceilings' rows on the page, which are no setting of the task and have no drawing.
CEILINGS = ("reward_correct", "out_of_cage")
#: The pop-out's four groups (popout:957-970).
GROUPS = ("Special trials", "Target position", "Move up", "Move back", "Staircase")
#: The codes the page estimates (the plan's Call 10), written here so no test reads them from the
#: module it holds.
ESTIMATED = ("stimulus-off-screen", "crowded-array", "answer-window-reaches-objects",
             "overlapping-windows", "objects-touch", "specials-over-100")
#: The estimated codes the pop-out can give: it scores no two hand-written windows in one state.
POPOUT_CODES = set(ESTIMATED) - {"overlapping-windows"}
#: The keys whose text names a setting wherever it appears (the brief's names test).
NAMED = ("setting", "limit", "share", "n", "radius", "size")


@pytest.fixture(scope="module")
def popout() -> Task:
    return _load_task(xtasks_or_skip() / "popout_search.py")


@pytest.fixture(scope="module")
def allocation() -> Allocation:
    return _load_allocation(ALLOCATION)


def _describe(task: Task, allocation: Allocation, geometry: Geometry = DIRECT) -> dict:
    return drawings.describe(task, viewports(RIG, geometry), allocation=allocation,
                             geometry=geometry)


@pytest.fixture(scope="module")
def direct(popout, allocation) -> dict:
    return _describe(popout, allocation, DIRECT)


@pytest.fixture(scope="module")
def stereoscope(popout, allocation) -> dict:
    return _describe(popout, allocation, STEREOSCOPE)


def _path(description: dict, structure: str = "search") -> list:
    return description["timelines"][structure]["path"]


def _branches(description: dict, state: str, structure: str = "search") -> list:
    return [b for b in description["timelines"][structure]["branches"] if b["from"] == state]


# --- Kinds -----------------------------------------------------------------------------------


def test_every_popout_setting_has_a_drawing_but_the_ceilings(popout, direct):
    names = [param.name for param in popout.params]
    # 55 since the drawings' try-out revision: "Target position"'s two and "Target brightness";
    # 57 since main's every task's own two, the screen between trials and its gray (DISP-35); 58
    # since the settle before FIXATION_ACQUIRED, every fixating task's own (EYE-31); 56 since Crowd
    # lost its staircase and its step and floor with it (the PI, 2026-12-06, BAS-06).
    assert len(names) == 56
    # Every task's own, read by the screen between trials and by the eye-calibration codes, which
    # no structure places, draw nothing ("a setting placed nowhere is absent"; XC-606).
    assert set(direct["drawings"]) == {*names, *GROUPS} - set(EVERY_TASKS)
    for name in CEILINGS:
        assert name not in direct["drawings"]
    for kinds in direct["drawings"].values():
        assert kinds and set(kinds) <= set(drawings.KINDS)
        assert len(set(kinds)) == len(kinds)
    assert list(direct)[:3] == ["version", "key", "drawings"]
    assert set(direct) == {"version", "key", "drawings", "labels", "timelines", "screen", "looks",
                           "colors", "specials", "plan", "estimate"}
    assert direct["version"] == drawings.DRAWINGS_VERSION == 2
    assert direct["labels"] == {param.name: param.label for param in popout.params}


def test_the_kinds_follow_the_design_table(direct):
    expected = {
        "inter_trial": ("timeline", "distribution"),
        "fix_hold": ("timeline", "distribution"),
        "timeout": ("timeline", "distribution"),
        "fix_hold_limit": ("timeline", "distribution"),
        "landing_limit": ("timeline", "distribution"),
        "blink_grace": ("allowance",),
        "tracker_lost_grace": ("allowance",),
        "catch_hold_limit": ("timeline-catch", "distribution"),
        "catch_hold": ("timeline-catch", "distribution"),
        "Special trials": ("shares", "timeline-catch"),
        "target_absent_percent": ("shares",),
        "fix_window": ("screen",),
        "object_window": ("screen",),
        "set_size": ("screen",),
        "array_rotation": ("screen",),
        # "Target position"'s two (the drawings' try-out revision; `Array.place` opens the screen).
        "target_place": ("screen",),
        "target_position": ("screen",),
        "Target position": ("screen",),
        "disc_size": ("screen",),
        "ring_radius": ("screen",),
        "fix_look": ("fixation", "screen"),
        "fix_size": ("fixation", "screen"),
        "fix_act_hole": ("fixation", "screen"),
        "fix_saturation": ("fixation",),
        "fix_act_color": ("fixation",),
        "fix_luminance": ("fixation",),
        "pairings": ("pairings",),
        "odd_color": ("pairings",),
        "color_luminance": ("brightness", "pairings"),
        "distractor_fraction": ("brightness", "pairings"),
        # The distractors' twin (the drawings' try-out revision).
        "target_fraction": ("brightness", "pairings"),
        "Move up": ("answers",),
        "Move back": ("answers",),
        "move_up_bar": ("answers",),
        "suggestion_margin": ("answers",),
        "Staircase": ("staircase-rule",),
        "staircase_down": ("staircase-rule",),
        "fade_in_floor": ("staircase-levels",),
        "fade_in_step": ("staircase-levels",),
    }
    for name, kinds in expected.items():
        assert tuple(direct["drawings"][name]) == kinds, name


def _small(*, extra: tuple = (), windows: list | None = None, states: list | None = None,
           tolerances: Tolerances | None = None) -> Task:
    """A task no list names: a wait, a find, a hold on a dot, its size and window settings."""
    params = [Param("iti", unit="s", low=0.0, start=1.0), Param("acq", unit="s", start=2.0),
              Param("keep", unit="s", start=0.5), Param("dot", unit="deg", start=0.3),
              Param("win", unit="deg", start=2.0), Param("grace", unit="s", start=0.0),
              Param("unused", unit="s", start=1.0), *extra]
    trial = Trial(
        start="between",
        params=params,
        windows=windows or [Window("fix", at=(0.0, 0.0), radius=P("win"), on="fix")],
        tolerances=tolerances or Tolerances(blink=P("grace"), tracker_lost=None),
        states=states or [
            State("between", go=[On(After(P("iti")), "find")]),
            State("find", enter=[Show(Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=P("dot")))),
                                 Mark(4096)],
                  go=[On(Entered("fix"), "keep"),
                      On(After(P("acq")), Outcome.NO_FIXATION)]),
            State("keep", go=[On(Hold("fix", P("keep")), Outcome.CORRECT, do=[Mark(4110)]),
                              On(Exited("fix"), Outcome.FIXATION_BREAK)]),
        ],
    )
    return Task(structures={"main": trial}, default="main")


def test_a_task_with_no_list_is_placed_by_structure(allocation):
    found = _describe(_small(), allocation)["drawings"]
    assert found == {"iti": ["timeline", "distribution"], "acq": ["timeline", "distribution"],
                     "keep": ["timeline", "distribution"], "dot": ["fixation", "screen"],
                     "win": ["screen"], "grace": ["allowance"]}
    assert "unused" not in found


def test_a_setting_that_places_a_window_or_a_stimulus_draws_the_screen(allocation):
    """`_roles`' `position` (sweep 47076395914, shard 15: it survived the full suite returning
    `None`: the pop-out's centers are numbers, and no other test's task gives one by a setting): a
    setting that is a window's or a shown stimulus's center -- a whole position, a `Polar`'s eccentricity or direction, or
    either of an (x, y) pair -- draws on the screen, and nothing else; a center in numbers names
    none."""
    extra = (Param("spot", unit="position", choices=(Polar(5.0, 0.0), Polar(5.0, 90.0)),
                   start=Polar(5.0, 0.0)),
             Param("ecc", unit="deg", low=0.0, start=5.0), Param("dir", unit="deg", start=45.0),
             Param("sx", unit="deg", start=1.0), Param("sy", unit="deg", start=-1.0))
    states = [
        State("between", go=[On(After(P("iti")), "find")]),
        State("find", enter=[Show(Stimulus("fix", at=P("spot"), looks=Disc(size=P("dot")))),
                             Show(Stimulus("probe", at=Polar(P("ecc"), P("dir")),
                                           looks=Disc(size=0.2))),
                             Show(Stimulus("cue", at=(P("sx"), P("sy")), looks=Disc(size=0.2))),
                             Mark(4096)],
              go=[On(Entered("fix"), "keep"), On(After(P("acq")), Outcome.NO_FIXATION)]),
        State("keep", go=[On(Hold("fix", P("keep")), Outcome.CORRECT, do=[Mark(4110)]),
                          On(Exited("fix"), Outcome.FIXATION_BREAK)]),
    ]
    windows = [Window("fix", at=P("spot"), radius=P("win"), on="fix")]
    found = _describe(_small(extra=extra, windows=windows, states=states), allocation)["drawings"]
    for name in ("spot", "ecc", "dir", "sx", "sy"):
        assert found.get(name) == ["screen"], (name, found.get(name))
    # A window's center alone places its setting too.
    alone = [Window("fix", at=Polar(P("ecc"), P("dir")), radius=P("win"), on="fix")]
    found = _describe(_small(extra=extra[1:3], windows=alone), allocation)["drawings"]
    assert found["ecc"] == found["dir"] == ["screen"]


# --- The timeline -----------------------------------------------------------------------------


def test_the_timeline_walks_the_correct_path(direct):
    path = _path(direct)
    assert [s["state"] for s in path] == ["between", "await_fix", "hold_fix", "delay", "go",
                                          "flight", "on_target"]
    assert [s["time"]["kind"] for s in path] == ["wait", "up_to", "hold", "wait", "up_to",
                                                 "up_to", "hold"]
    assert [s["time"]["setting"] for s in path] == [
        "inter_trial", "fix_acquisition", "fix_hold", "go_delay", "response_deadline",
        "landing_limit", "target_hold"]
    assert [s["time"]["limit"] for s in path] == [None, None, "fix_hold_limit", None, None, None,
                                                  "target_hold_limit"]
    marks = [mark for s in path for mark in s["marks"]]
    assert {"fix on", "array on", "go cue"} <= set(marks)
    # Each mark as its segment ends: the fixation point comes on as the blank ends, the discs as
    # the hold does, the go as the delay does.
    assert path[0]["marks"] == ["fix on"]
    assert path[2]["marks"] == ["array on"]
    assert path[3]["marks"] == ["go cue"]
    assert [s["outcome"] for s in path] == [None] * 6 + ["correct"]
    timeline = direct["timelines"]["search"]
    assert timeline["outcome"] == "correct"
    assert timeline["title"] == "One trial, a correct one"
    assert timeline["tolerances"] == {"blink": "blink_grace", "tracker_lost": "tracker_lost_grace"}


def test_errors_are_branches_to_their_timeout(direct):
    hold = _branches(direct, "hold_fix")
    exit_ = next(b for b in hold if b["when"] == "Exited(fix)")
    assert (exit_["to"], exit_["outcome"], exit_["then"]) == ("early", "fixation break", "timeout")
    limit = next(b for b in hold if b["when"] == "After(fix_hold_limit)")
    assert (limit["to"], limit["outcome"], limit["then"]) == (None, "no fixation", None)
    flight = {b["when"]: b for b in _branches(direct, "flight")}
    assert (flight["SaccadeTo(search.distractor)"]["to"],
            flight["SaccadeTo(search.distractor)"]["then"]) == ("wrong", "timeout")
    assert flight["SaccadeTo(search.distractor)"]["outcome"] == "wrong target"
    for when in ("SaccadeOnset()", "After(landing_limit)"):
        assert (flight[when]["to"], flight[when]["outcome"], flight[when]["then"]) == (
            "astray", "abort", "timeout")
    find = _branches(direct, "await_fix")
    assert find == [{"from": "await_fix", "when": "After(fix_acquisition)", "to": None,
                     "outcome": "no fixation", "then": None}]
    broke = _branches(direct, "on_target")
    assert ("broke", "target break", "timeout") in [(b["to"], b["outcome"], b["then"])
                                                    for b in broke]
    # The path's own edges are never branches.
    assert not any(b["when"] == "Hold(fix, fix_hold)" for b in hold)


def test_the_catch_timeline_ends_correct_reject(direct):
    timeline = direct["timelines"]["target_absent"]
    assert timeline["outcome"] == "correct reject"
    assert timeline["title"] == "One catch trial, a correct reject"
    last = timeline["path"][-1]
    assert last["state"] == "go"
    assert last["time"] == {"kind": "hold", "setting": "catch_hold", "limit": "catch_hold_limit"}
    assert last["outcome"] == "correct reject"
    alarm = next(b for b in _branches(direct, "go", "target_absent") if b["when"] == "Exited(fix)")
    assert (alarm["to"], alarm["outcome"], alarm["then"]) == ("false_alarm", "false alarm",
                                                              "timeout")
    for catch in ("odd_place_empty", "distractor_alone"):
        assert direct["timelines"][catch]["outcome"] == "correct reject"
    assert direct["timelines"]["odd_one_alone"]["outcome"] == "correct"


def test_mark_words_come_from_the_allocation(popout, allocation, direct):
    assert drawings.mark_words("ARRAY_ON") == "array on"
    assert drawings.mark_words("GO_CUE") == "go cue"
    for timeline in direct["timelines"].values():
        for segment in timeline["path"]:
            assert not any(mark.startswith("outcome") for mark in segment["marks"])
            assert not any(mark.startswith("code ") for mark in segment["marks"])
    renamed = Allocation(task_events={**allocation.task_events, 4103: "DISCS_UP"},
                         outcomes=allocation.outcomes)
    path = _path(_describe(popout, renamed))
    assert path[2]["marks"] == ["discs up"]


# --- Names, never values ----------------------------------------------------------------------


def _named(value: object, key: str = "") -> list:
    """Every text under a key of `NAMED`, wherever it sits."""
    if isinstance(value, dict):
        return [found for k, v in value.items() for found in _named(v, k)]
    if isinstance(value, list):
        return [found for item in value for found in _named(item, key)]
    return [value] if key in NAMED and isinstance(value, str) else []


def _restarted(task: Task) -> Task:
    return replace(task, structures={
        name: replace(trial, params=[replace(param, start=None) for param in trial.params])
        for name, trial in task.structures.items()})


def test_the_description_holds_names_never_values(popout, allocation, direct, stereoscope):
    params = {param.name for param in popout.params}
    for description in (direct, stereoscope):
        named = _named(description)
        assert named and set(named) <= params
        json.dumps(description, allow_nan=False, ensure_ascii=True)
    assert _describe(_restarted(popout), allocation) == direct


# --- The screen and the colors ----------------------------------------------------------------


def test_the_screen_carries_each_viewport(direct, stereoscope):
    for description, geometry, eyes in ((direct, DIRECT, ["both"]),
                                        (stereoscope, STEREOSCOPE, ["left", "right"])):
        shown = description["screen"]["viewports"]
        assert [vp["eye"] for vp in shown] == eyes
        for entry, vp in zip(shown, viewports(RIG, geometry)):
            assert entry["distance_cm"] == vp.distance_cm
            assert entry["width_cm"] == vp.width_px * vp.pitch_cm[0]
            assert entry["height_cm"] == vp.height_px * vp.pitch_cm[1]
            assert entry["ahead_cm"] == list(vp.ahead_cm)
            field = entry["field"]
            assert field["half_deg"] == [geometry.half_field_h_deg, geometry.half_field_v_deg]
            across = geometry.viewing_distance_cm * math.tan(math.radians(
                geometry.half_field_h_deg))
            assert field["box_cm"][2] == pytest.approx(across, abs=1e-12)
            assert len(field["housings_cm"]) == len(geometry.housings)
    # The field's rectangles say what `Geometry.can_show` says, point for point.
    field = direct["screen"]["viewports"][0]["field"]
    d = DIRECT.viewing_distance_cm
    for x in range(-40, 41, 2):
        for y in range(-30, 31, 2):
            assert _in_field(field, d, x, y) == DIRECT.can_show(x, y), (x, y)
    screen = direct["screen"]
    assert screen["background"] == "#000000"
    assert screen["stimuli"][0] == {"name": "fix", "at": [0.0, 0.0], "eye": "both",
                                    "disparity": 0.0, "looks": "fix_look",
                                    "act_looks": "fix_act_look", "array": None}
    assert screen["stimuli"][1]["array"] == {
        "n": "set_size", "radius": "ring_radius", "size": "disc_size", "phase": "array_rotation",
        "target": "target_position", "place": "target_place", "looks": "odd_color",
        "among": "distractor_color", "found_by": "look"}
    assert screen["windows"] == [
        {"name": "fix", "at": [0.0, 0.0], "radius": "fix_window", "on": "fix", "eye": "both"},
        {"of": "search", "radius": None, "scale": "object_window", "eye": "both"}]
    assert direct["looks"]["fix_look"][1] == {"shape": "ring", "outer": "fix_size",
                                              "inner": "fix_hole", "color": "fix_color"}
    assert direct["looks"]["fix_color"][0] == {"light": "blue", "set": "isohue", "fraction": 1.0,
                                               "luminance": "fix_luminance",
                                               "saturation": "fix_saturation"}


def test_the_colors_linear_are_each_hues_at_its_sets_luminance(popout, direct):
    colors = direct["colors"]
    colorset = popout.pool.choices[0][0].color.colorset
    assert colors["set_cd_m2"] == colorset.luminance_cd_m2
    assert set(colors["linear"]) == set(colorset.colors)
    shown = realized(colorset, SRGB)
    for hue, linear in colors["linear"].items():
        for got, want in zip(linear, SRGB.weights_of(shown.xyz[hue])):
            assert abs(got - want) <= 1e-12
    assert (colors["pool"], colors["luminance"], colors["fraction"]) == (
        "pairings", "color_luminance", "distractor_fraction")
    assert colors["members"][0] == [1, "blue", "purple"]
    assert [m[0] for m in colors["members"]] == [1 << at for at in range(12)]
    assert direct["specials"][0] == {"kind": "target_absent", "share": "target_absent_percent",
                                     "structure": "target_absent", "label": "Target absent trials"}
    plan = direct["plan"]
    assert (plan["up"], plan["back"], plan["margin"]) == (
        ["move_up_bar", "move_up_window"], ["move_back_bar", "move_back_window"],
        "suggestion_margin")
    # Fade-in's alone since Crowd lost its staircase (the PI, 2026-12-06, BAS-06).
    assert plan["staircases"] == [{"stage": "Fade-in", "setting": "distractor_fraction",
                                   "floor": "fade_in_floor", "end": 1.0, "step": "fade_in_step",
                                   "levels": None, "down": "staircase_down",
                                   "up": "staircase_up"}]


def test_the_description_names_the_targets_fraction(popout, direct):
    """The drawings' try-out revision (its plan's Task 4): **the description's version 2** names
    the target's light's fraction (`colors.odd_fraction`, "Target brightness", a percent of "Color
    brightness") beside the distractors' (`fraction`), and the pop-out's array its place setting
    (`place`, "Target position"'s switch) beside its position (`target`); "Array layouts" and
    "Target position" are each drawn on the screen. A literal place is no setting's name, and an
    array with no place says none."""
    from wl_xcon.task import Array, Disc

    assert direct["version"] == drawings.DRAWINGS_VERSION == 2
    colors = direct["colors"]
    assert colors["odd_fraction"] == "target_fraction"
    assert colors["fraction"] == "distractor_fraction"
    assert colors["luminance"] == "color_luminance"
    array = direct["screen"]["stimuli"][1]["array"]
    assert (array["place"], array["target"], array["phase"]) == (
        "target_place", "target_position", "array_rotation")
    for name in ("target_position", "target_place", "array_rotation", "Target position"):
        assert direct["drawings"][name][0] == "screen", name
    declared = {param.name: param for param in popout.params}
    ring = Array(n=4, radius=8.0, looks=Disc(size=1.0), among=Disc(size=1.0), target=0)
    assert drawings._array(ring, declared)["place"] is None
    assert drawings._array(replace(ring, place="any"), declared)["place"] == {"literal": "any"}


def test_the_key_changes_with_the_viewports_and_not_otherwise(popout, allocation, direct,
                                                              stereoscope):
    assert _describe(popout, allocation) == direct
    assert direct["key"] != stereoscope["key"]
    content, views = direct["key"].split(":")
    assert len(content) == 16 and len(views) == 8
    assert int(content, 16) >= 0 and int(views, 16) >= 0
    assert stereoscope["key"].split(":")[1] != views
    assert _describe(_restarted(popout), allocation)["key"] == direct["key"]
    narrower = viewports(replace(RIG, panel_width_cm=RIG.panel_width_cm - 1.0), DIRECT)
    assert drawings.key_of({"a": 1}, narrower) != drawings.key_of({"a": 1},
                                                                    viewports(RIG, DIRECT))
    assert drawings.key_of({"a": 1}, narrower).split(":")[0] == drawings.key_of(
        {"a": 1}, viewports(RIG, DIRECT)).split(":")[0]
    assert drawings.key_of({"a": 2}, narrower) != drawings.key_of({"a": 1}, narrower)
    assert _describe(_small(), allocation)["key"] != direct["key"]


# --- The estimate's relations -----------------------------------------------------------------


def test_relations_cover_each_estimated_code_the_popout_can_give(allocation, direct,
                                                                 stereoscope):
    assert drawings.ESTIMATED == ESTIMATED
    for description in (direct, stereoscope):
        estimate = description["estimate"]
        assert estimate["codes"] == list(ESTIMATED)
        codes = {relation["code"] for relation in estimate["relations"]}
        # The pop-out scores no two hand-written windows in one state, so it gives no
        # `overlapping-windows`; every other estimated code it can.
        assert codes == POPOUT_CODES
        for relation in estimate["relations"]:
            assert {"code", "subject", "kind", "structures"} <= set(relation)
    fields = [r for r in stereoscope["estimate"]["relations"] if r["kind"] == "field"]
    assert {(r["subject"], r["eye"]) for r in fields} == {
        ("fix", "left"), ("fix", "right"), ("search", "left"), ("search", "right")}
    assert {r["shift_deg"] for r in fields} == {STEREOSCOPE.vergence_half_deg}
    two = _small(windows=[Window("fix", at=(0.0, 0.0), radius=P("win"), on="fix"),
                          Window("near", at=(3.0, 0.0), radius=1.0, on="fix")],
                 states=[State("between", go=[On(After(P("iti")), "find")]),
                         State("find", enter=[Show(Stimulus("fix", at=(0.0, 0.0)))],
                               go=[On(Entered("fix"), Outcome.CORRECT),
                                   On(Entered("near"), Outcome.WRONG_TARGET),
                                   On(After(P("acq")), Outcome.NO_FIXATION)])])
    meeting = [r for r in _describe(two, allocation)["estimate"]["relations"]
               if r["code"] == "overlapping-windows"]
    assert meeting == [{"code": "overlapping-windows", "subject": "find: fix and near",
                        "kind": "windows_meet", "state": "find",
                        "first": {"name": "fix", "at": [0.0, 0.0], "radius": "win"},
                        "second": {"name": "near", "at": [3.0, 0.0], "radius": 1.0},
                        "structures": ["main"]}]
    assert _estimate(_describe(two, allocation), {"win": 2.5}) == {"overlapping-windows"}
    assert _estimate(_describe(two, allocation), {"win": 1.5}) == set()


def _value(ref: object, values: dict) -> object:
    return values.get(ref) if isinstance(ref, str) else ref


def _point(at: object, values: dict) -> tuple:
    from wl_xcon.geometry import polar_deg

    if isinstance(at, dict):
        return polar_deg(_value(at["eccentricity"], values), _value(at["direction"], values))
    return (_value(at[0], values), _value(at[1], values))


def _in_field(field: dict, d: float, x: float, y: float) -> bool:
    h, v = field["half_deg"]
    if abs(x) > h or abs(y) > v:
        return False
    cx, cy = d * math.tan(math.radians(x)), d * math.tan(math.radians(y))
    return not any(left <= cx <= right and bottom <= cy <= top
                   for left, bottom, right, top in field["housings_cm"])


def _object_radius(windows: dict, values: dict) -> float:
    if "radius" in windows:
        return _value(windows["radius"], values)
    return _value(windows["scale"], values) * max(_value(s, values) for s in windows["sizes"]) / 2


def _estimate(description: dict, values: dict) -> set:
    """**The estimated codes at `values`, from the description alone**: what the page's estimate
    computes, in Python, each relation read as its check reads it at one value per setting."""
    fields = {vp["eye"]: vp for vp in description["screen"]["viewports"]}
    codes = set()
    for r in description["estimate"]["relations"]:
        kind = r["kind"]
        if kind == "field":
            vp = fields[r["eye"]]
            for sign in r["signs"]:
                at = r["at"] if r["at"] is not None else (r["at_left"] if sign < 0
                                                          else r["at_right"])
                x, y = _point(at, values)
                centres = [(x, y)]
                if r["radius"] is not None:
                    across, up = circle_extent_deg(x, y, _value(r["radius"], values))
                    centres = [(x + sx * across, y + sy * up) for sx in (1, -1, 0)
                               for sy in (1, -1, 0)]
                d = _value(r["disparity"], values)
                if any(not _in_field(vp["field"], vp["distance_cm"],
                                     cx + sign * (d / 2 - r["shift_deg"]), cy)
                       for cx, cy in centres):
                    codes.add(r["code"])
        elif kind == "ring_spacing":
            n = int(_value(r["n"], values))
            ring = abs(_value(r["radius"], values))
            neighbors = r["among_drawn"] and (r["target_drawn"] or n >= 3)
            if n < 2 or not neighbors:
                continue
            spacing = ring_spacing_deg(ring, n)
            if r["code"] == "crowded-array":
                if spacing < 2.0 * _object_radius(r["windows"], values):
                    codes.add(r["code"])
            else:
                among = max(_value(s, values) for s in r["among_sizes"])
                if r["target_drawn"]:
                    mean = (max(_value(s, values) for s in r["target_sizes"]) + among) / 2
                    mean = max(mean, among) if n >= 3 else mean
                else:
                    mean = among
                if spacing < mean:
                    codes.add(r["code"])
        elif kind == "window_reach":
            ring, apart = _value(r["ring"], values), r["apart_deg"]
            nearest = 0.0 if ring == apart else abs(ring - apart)
            if nearest < _value(r["window_radius"], values) + _object_radius(r["windows"],
                                                                              values):
                codes.add(r["code"])
        elif kind == "windows_meet":
            first, second = r["first"], r["second"]
            from wl_xcon.geometry import separation_deg

            gap = separation_deg(*_point(first["at"], values), *_point(second["at"], values))
            if gap < _value(first["radius"], values) + _value(second["radius"], values):
                codes.add(r["code"])
        elif kind == "sum_over":
            if sum(special_share(values.get(s)) for s in r["shares"]) > r["over"]:
                codes.add(r["code"])
    return codes


#: Values the checks judge differently: crowding, touching, reaching, off screen, over 100.
CASES = (
    {},
    {"ring_radius": 2.0, "set_size": 12},
    {"ring_radius": 1.0, "set_size": 12},
    {"ring_radius": 1.0, "set_size": 12, "disc_size": 0.2, "object_window": 1.0},
    {"fix_window": 7.0},
    {"ring_radius": 11.0},
    {"ring_radius": 30.0},
    {"target_absent_percent": 60, "odd_one_alone_percent": 50},
    {"set_size": 2, "ring_radius": 0.4, "disc_size": 1.0},
    {"set_size": 36, "disc_size": 1.5, "object_window": 0.5},
)


@pytest.mark.parametrize("geometry", [DIRECT, STEREOSCOPE], ids=["direct", "stereoscope"])
def test_the_relations_carry_what_the_checks_read(popout, allocation, geometry):
    description = _describe(popout, allocation, geometry)
    starts = {param.name: param.start for param in popout.params}
    seen = set()
    for case in CASES:
        values = {**starts, **case}
        # Every setting at a value, as the page's rows hold them: a setting `laid_out` is not
        # given is read over its whole declared range.
        said = {finding.code for finding in laid_out(popout, values, allocation=allocation,
                                                     geometry=geometry)}
        estimated = _estimate(description, values)
        assert estimated == said & set(ESTIMATED), case
        seen |= estimated
    assert seen == POPOUT_CODES


def test_describe_never_raises_on_what_it_cannot_place(allocation):
    odd = [
        # No correct outcome anywhere, a cycle, a mark nobody allocated, a Polar set by settings.
        _small(extra=(Param("ecc", unit="deg", start=5.0),), states=[
            State("between", go=[On(After(P("iti")), "find")]),
            State("find", enter=[Show(Stimulus("fix", at=Polar(P("ecc"), 0.0))), Mark(9999)],
                  go=[On(Entered("fix"), "between"), On(After(P("acq")), Outcome.NO_FIXATION)]),
        ]),
        # A wait on an undeclared setting, a literal hold, a state that reaches nothing.
        _small(states=[
            State("between", go=[On(After(P("nobody")), "keep")]),
            State("keep", go=[On(Hold("fix", 0.4), Outcome.CORRECT),
                              On(Exited("fix"), "nowhere")]),
            State("nowhere", unbounded=True),
        ]),
        _small(tolerances=Tolerances(blink=None, tracker_lost=None)),
    ]
    stereo_without_eyes = Geometry(panel_width_cm=60.0, panel_height_cm=34.0,
                                   viewing_distance_cm=57.0, view="stereoscope")
    for task in odd:
        for alloc in (allocation, Allocation()):
            for geometry, shown in ((DIRECT, viewports(RIG, DIRECT)),
                                    (stereo_without_eyes, viewports(RIG, STEREOSCOPE))):
                description = drawings.describe(task, shown, allocation=alloc,
                                                geometry=geometry)
                json.dumps(description, allow_nan=False, ensure_ascii=True)
    first = _describe(odd[0], Allocation())
    assert first["timelines"]["main"]["path"] == []
    assert first["timelines"]["main"]["outcome"] is None
    assert "iti" not in first["drawings"]
    second = _describe(odd[1], allocation)
    assert second["timelines"]["main"]["path"][-1]["time"] == {"kind": "hold", "setting": 0.4,
                                                               "limit": None}
    assert [b["outcome"] for b in second["timelines"]["main"]["branches"]] == [None]
    assert "nobody" not in second["drawings"]
