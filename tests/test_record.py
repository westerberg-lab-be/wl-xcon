"""The session record.

Written into `<root>/<YYYY-MM-DD_NN>/xcon/`, the directory `wl-preproc`'s
frozen path contract already reserves for us -- deliberately outside `SYSTEMS`. Its `DONE` is
`handoff.py`'s, written after the session has closed (`tests/test_handoff.py`).
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
from pathlib import Path

import pytest

import _angles
from wl_xcon.actor import Box
from wl_xcon.levels import Position
from wl_xcon.record import (
    ACCEPTED_WARNINGS, CONTROLS, GAP, RUNS, REFUSAL_LOG_LIMIT, TRIAL_STARTS, Gap, SessionRecord,
    _local, welfare_note,
)


def test_the_record_lands_where_wl_preproc_expects_it(tmp_path):
    with SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A"):
        pass

    directory = tmp_path / "2027-01-14_01" / "xcon"
    assert directory.is_dir()
    assert not (directory / "DONE").exists(), (
        "the record alone says nothing is whole: `DONE` comes once the session has closed"
    )


#: A missing checkout skips locally and fails under `WLX_REQUIRE_PREPROC=1`, which CI
#: sets -- the same guard as `test_gaze.py` and `test_calibration.py`.
_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"


def _their_folder_name() -> str | None:
    """`wl_preproc.contracts.paths.XCON_DIRNAME`, read by the parser.

    **Not imported**: that module imports `wl_sync` for `SessionId`, and CI checks out
    wl-preproc but not wl-sync. The constant is a string literal, so the assignment in
    their source is the same fact without running their module. Anything other than a
    plain literal assignment raises: the constant moving is exactly what this test is
    here to notice, and it must not pass because it could not find it.
    """
    # The newest name first (wl-xpreproc since 2026-12-06, its `6f39f2e`; wl-xsavefile next): what
    # is left under an old name is an alias with no source files, so its folder holds no `contracts/`.
    # An old name is for a checkout from before its rename, and goes with the alias.
    for name in ("wl_xsavefile", "wl_xpreproc", "wl_preproc"):
        spec = importlib.util.find_spec(name)
        if spec is not None and spec.submodule_search_locations:
            break
    else:
        return None
    source = Path(next(iter(spec.submodule_search_locations))) / "contracts" / "paths.py"
    for node in ast.parse(source.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name) and target.id == "XCON_DIRNAME":
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                return value.value
            raise AssertionError(f"{source}: XCON_DIRNAME is no longer a string literal")
    raise AssertionError(f"{source} no longer defines XCON_DIRNAME")


def test_the_record_lands_in_the_folder_wl_preproc_reads(tmp_path):
    """Their reader finds our files by this folder name alone (`schema/eye.py::
    _find_xcon_log` globs `<session>/xcon/*.yaml`), so a drift here is not an error
    anywhere: the pipeline would simply find no calibration file. It was
    renamed once already, on 2026-09-28."""
    theirs = _their_folder_name()
    if theirs is None:
        if _REQUIRED:
            raise AssertionError(
                "WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable; the folder "
                "our record lands in is only right if it is the one they read"
            )
        pytest.skip("wl-preproc checkout not beside this repo; the contract cannot run")

    with SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A") as record:
        assert record.directory == tmp_path / "2027-01-14_01" / theirs


def test_a_trial_is_on_disk_before_the_session_ends(tmp_path):
    """Streamed, not accumulated (S8 §5.2). A crash loses the tail, not the day --
    the lesson wl-sync learned when its own recorder held a whole session in memory
    and a crash took all of it."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(
        index=1, outcome="correct", params={"fix_hold": 0.3}, run=0, position=Position.lone(1),
        fluid_ml=0.0,
        last_reward_at=None, placed=(),
    )

    written = (
        tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl"
    ).read_text()

    assert json.loads(written.strip())["outcome"] == "correct"


def test_every_trial_carries_its_whole_resolved_parameter_set(tmp_path):
    """P16. A pointer to "the config" is not enough: a change mid-session is
    invisible at analysis time unless each trial says what it actually ran with."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(
        index=1, outcome="correct", params={"fix_hold": 0.3}, run=0, position=Position.lone(1),
        fluid_ml=0.0,
        last_reward_at=None, placed=(),
    )
    record.trial(
        index=2, outcome="correct", params={"fix_hold": 0.9}, run=0, position=Position.lone(2),
        fluid_ml=0.0,
        last_reward_at=None, placed=(),
    )

    rows = [
        json.loads(line)
        for line in (
            tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl"
        ).read_text().splitlines()
    ]

    assert [row["params"]["fix_hold"] for row in rows] == [0.3, 0.9]


def test_a_polar_value_is_written_as_its_eccentricity_and_direction_with_its_x_y_beside(tmp_path):
    """The PI, 2026-10-20, "Both, polar first": a setting's value that is a polar position
    (`task.Polar`) is recorded as its eccentricity and direction, with the per-axis (x, y) the
    screen is drawn in beside them, converted exactly (`geometry.polar_deg`) -- a `Polar` is not
    JSON, and a run of one faulted writing its start row. A pair is written as it always was, a
    list; a `Polar` holding a setting where a number belongs is no value, and is refused by name."""
    from wl_xcon.geometry import polar_deg
    from wl_xcon.task import P, Polar

    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(
        index=1, outcome="correct", params={"pos": Polar(8.0, 45.0), "pair": (5.0, 0.0)}, run=0,
        position=Position.lone(1), fluid_ml=0.0, last_reward_at=None, placed=(),
    )
    (row,) = [json.loads(line) for line in (
        tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl").read_text().splitlines()]
    x, y = polar_deg(8.0, 45.0)

    assert row["params"] == {"pos": {"eccentricity": 8.0, "direction": 45.0, "x": x, "y": y},
                             "pair": [5.0, 0.0]}
    # The record's own refusal, never json's "Object of type Polar is not JSON serializable" (the
    # final review of engine build C2b, T2).
    with pytest.raises(TypeError, match="^the record writes no Polar value"):
        record.trial(
            index=2, outcome="correct", params={"pos": Polar(P("ecc"), 45.0)}, run=0,
            position=Position.lone(2), fluid_ml=0.0, last_reward_at=None, placed=(),
        )


def _is_at(entry: dict, x: float, y: float) -> None:
    """`entry` says it was at `(x, y)`, with that position's true eccentricity and direction by
    the PI's formulas (`_angles.true`), each to a billionth of a degree, the direction as the
    record writes it (`_angles.shown`: from 0° to 360°, none at the center; the PI, 2026-10-30)."""
    eccentricity, direction = _angles.true(x, y)
    assert (entry["x"], entry["y"]) == (pytest.approx(x, abs=1e-9), pytest.approx(y, abs=1e-9))
    assert entry["eccentricity"] == pytest.approx(eccentricity, abs=1e-9)
    shown = _angles.shown(eccentricity, direction)
    if shown is None:
        assert entry["direction"] is None
    else:  # read round the circle, so 359.99999999999994 and 0 are one direction
        assert 0.0 <= entry["direction"] < 360.0
        assert (entry["direction"] - shown + 180.0) % 360.0 - 180.0 == pytest.approx(0.0, abs=1e-9)


def _shown(stimulus, frame: int, presentation: int = 0, off=None):
    """A `Show` of `stimulus` that took effect on `frame`, as the trial loop keeps it."""
    from wl_xcon.run import Placed

    return Placed(stimulus, frame, "show", (), presentation, off)


def _line(tmp_path, placed, params=None) -> list[dict]:
    """The `stimuli` of the one line a record writes for `placed`."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(index=1, outcome="correct", params=params or {}, run=0,
                 position=Position.lone(1), fluid_ml=0.0, last_reward_at=None, placed=placed)
    return json.loads((record.directory / "trials.jsonl").read_text())["stimuli"]


def test_a_trial_line_says_where_each_stimulus_was_and_each_eyes_own_where_it_has_them(tmp_path):
    """XC-399 (the PI, 2026-10-19, "Record both, tell wl-preproc"): each stimulus the trial put up
    or changed is on its line with the frame it was first there, its (x, y) and its true
    eccentricity and direction, computed from what was drawn: a position a setting holds as its
    value binds (here a `Polar`, converted exactly), and an array's objects are listed on their
    true circle (STE-28), with the object its array declares the target. **A `Blank`** is where it
    was placed, and its entry says it was not drawn (the review's I2). **A stimulus drawn by
    per-eye positions** (engine spec §5.4) is drawn at no cyclopean position, so it has none: each
    eye's own is beside it, in that eye's frame, each with its array's objects about it."""
    from wl_xcon.task import Array, Blank, P, Polar, Stimulus

    pair = Stimulus("pair", at=(0.0, 0.0), at_left=(2.5, 1.0), at_right=Polar(3.0, 30.0),
                    looks=Array(n=3, radius=1.0, phase=0.0, target=P("target_index")))
    target, both = _line(tmp_path, (
        _shown(Stimulus("catch", at=P("target_pos"), looks=Blank()), 2, 0, 9), _shown(pair, 5, 1)),
        {"target_pos": Polar(15.0, -150.0), "target_index": 2})

    assert {k: target[k] for k in ("name", "kind", "frame", "off", "changed", "drawn",
                                    "unresolved")} == {
        "name": "catch", "kind": "show", "frame": 2, "off": 9, "changed": None, "drawn": False,
        "unresolved": None}
    _is_at(target, *_angles.from_polar(15.0, -150.0))
    assert (target["eccentricity"], target["direction"]) == (
        pytest.approx(15.0, abs=1e-9), pytest.approx(210.0, abs=1e-9))
    assert not {"objects", "target", "left", "right"} & set(target)
    assert {k: both[k] for k in ("name", "kind", "frame", "off", "drawn", "unresolved", "target")} == {
        "name": "pair", "kind": "show", "frame": 5, "off": None, "drawn": True, "unresolved": None,
        "target": 2}
    assert [both[k] for k in ("eccentricity", "direction", "x", "y")] == [None] * 4
    assert "objects" not in both
    for eye, (x, y) in (("left", (2.5, 1.0)), ("right", _angles.from_polar(3.0, 30.0))):
        _is_at(both[eye], x, y)
        assert len(both[eye]["objects"]) == 3
        for drawn, (ox, oy) in zip(both[eye]["objects"], _angles.ring(x, y, 1.0, 0.0, 3)):
            _is_at(drawn, ox, oy)


def test_a_line_always_says_its_trial_kind_and_whether_it_stepped(tmp_path):
    """The pop-out revision's Task 3, as wl-preproc accepted it on 2026-11-19 (XC-543, renaming
    `kind` to `trial_kind`): every line carries both keys, so its shape does not move -- the kind
    and the step as given, and null for each where a writer gives none, as a census does, which
    runs no task's special trials and no staircase."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    for index, given in enumerate(({}, {"trial_kind": "normal", "stepped": True},
                                   {"trial_kind": "target_absent", "stepped": False})):
        record.trial(index=index, outcome="correct", params={}, run=0,
                     position=Position.lone(index), fluid_ml=0.0, last_reward_at=None, placed=(),
                     **given)
    lines = [json.loads(line)
             for line in (record.directory / "trials.jsonl").read_text().splitlines()]
    assert [(line["trial_kind"], line["stepped"]) for line in lines] == [
        (None, None), ("normal", True), ("target_absent", False)]


def test_a_stimulus_with_a_disparity_is_recorded_at_its_cyclopean_position(tmp_path):
    """XC-399 (the review's M2): a disparity shifts each eye's image by -d/2 and +d/2 about the
    stimulus's position (engine spec §5.4); the record writes that position, the eyes' midpoint,
    never one eye's, so its eccentricity is the stimulus's, the disparity being in `params`."""
    from wl_xcon.task import Disc, P, Stimulus

    (near, far) = _line(tmp_path, (
        _shown(Stimulus("near", at=(4.0, 2.0), disparity=-0.5, looks=Disc()), 1),
        _shown(Stimulus("far", at=(-6.0, 1.0), disparity=P("depth"), looks=Disc()), 1, 1)),
        {"depth": 0.8})

    _is_at(near, 4.0, 2.0)
    _is_at(far, -6.0, 1.0)


def test_a_trial_line_reads_as_a_timeline_so_a_gap_and_an_overlap_differ(tmp_path):
    """XC-399 (the review's I3): each entry says whether a `Show` or an `Update` made it, the fields
    an `Update` set, and the first frame its presentation was off the display (null when it was on
    through the trial's last frame). A gap trial -- the fixation point off before the target is
    on -- and an overlap trial -- the fixation point still on -- read differently, as they were."""
    from wl_xcon.run import Quiet, run_trial
    from wl_xcon.task import (
        After, Disc, Hide, On, Outcome, Polar, Show, State, Stimulus, Trial, Update,
    )

    fix = Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3))
    target = Stimulus("target", at=Polar(8.0, 45.0), looks=Disc(size=1.0))
    dim = Update("target", opacity=0.5)
    states = {
        "gap": [
            State("fix", enter=[Show(fix)], go=[On(After(0.05), "gap")]),
            State("gap", enter=[Hide("fix")], go=[On(After(0.05), "target")]),
            State("target", enter=[Show(target)], go=[On(After(0.05), "dim")]),
            State("dim", enter=[dim], go=[On(After(0.05), Outcome.CORRECT)])],
        "overlap": [
            State("fix", enter=[Show(fix)], go=[On(After(0.05), "target")]),
            State("target", enter=[Show(target)], go=[On(After(0.05), "dim")]),
            State("dim", enter=[dim], go=[On(After(0.05), Outcome.CORRECT)])],
    }
    read = {}
    for name, its_states in states.items():
        result = run_trial(Trial(start="fix", windows=[], states=its_states), Quiet(),
                           frame_period=0.01)
        read[name] = [(e["name"], e["kind"], e["frame"], e["off"], e["changed"])
                      for e in _line(tmp_path / name, result.placed)]

    assert read == {
        "gap": [("fix", "show", 1, 6, None), ("target", "show", 11, None, None),
                ("target", "update", 16, None, ["opacity"])],
        "overlap": [("fix", "show", 1, None, None), ("target", "show", 6, None, None),
                    ("target", "update", 11, None, ["opacity"])],
    }


def test_a_stimulus_whose_position_has_no_value_is_recorded_unresolved_never_raised(tmp_path):
    """XC-399 (the review's I1): the record never loses a trial's line. A stimulus whose position
    names a setting the run left without a value -- or whose array's objects do -- is written with
    null position fields and why, never raised after a trial that ran and paid."""
    from wl_xcon.task import Array, Disc, P, Polar, Stimulus

    cue, ring, both = _line(tmp_path, (
        _shown(Stimulus("cue", at=P("cue_pos"), looks=Disc()), 1),
        _shown(Stimulus("ring", at=(2.0, 0.0), looks=Array(n=P("set_size"), radius=3.0)), 1, 1),
        _shown(Stimulus("both", at=(0.0, 0.0), at_left=Polar(P("ecc"), 0.0), at_right=(1.0, 0.0),
                        looks=Disc()), 1, 2)))

    assert [cue[k] for k in ("eccentricity", "direction", "x", "y")] == [None] * 4
    assert cue["unresolved"] == "setting 'cue_pos' has no value"
    _is_at(ring, 2.0, 0.0)
    assert (ring["objects"], ring["unresolved"]) == (None, "setting 'set_size' has no value")
    assert [both["left"][k] for k in ("eccentricity", "direction", "x", "y")] == [None] * 4
    _is_at(both["right"], 1.0, 0.0)
    assert both["unresolved"] == "setting 'ecc' has no value"


def test_a_position_its_objects_or_its_target_that_cannot_be_read_is_recorded_with_why(tmp_path):
    """XC-399, the re-review's minor 1: a setting that holds something that is no position where a
    position goes -- a plain number, say -- or something that is no number where an array's count
    or target goes, is read as the screen would read it and fails; the record writes the fields it
    could not give as null and says why, never raises, so the trial keeps its line."""
    from wl_xcon.task import Array, Disc, P, Stimulus

    where, ring, picked = _line(tmp_path, (
        _shown(Stimulus("where", at=P("cue_pos"), looks=Disc()), 1),
        _shown(Stimulus("ring", at=(2.0, 0.0), looks=Array(n=P("set_size"), radius=3.0)), 1, 1),
        _shown(Stimulus("picked", at=(-2.0, 0.0),
                        looks=Array(n=2, radius=1.0, target=P("target_index"))), 1, 2)),
        {"cue_pos": 3.0, "set_size": "four", "target_index": "first"})

    assert [where[k] for k in ("eccentricity", "direction", "x", "y")] == [None] * 4
    assert where["unresolved"].startswith(f"its position {P('cue_pos')!r} could not be read (")
    _is_at(ring, 2.0, 0.0)
    assert ring["objects"] is None
    assert ring["unresolved"].startswith("its objects could not be placed (")
    _is_at(picked, -2.0, 0.0)
    assert len(picked["objects"]) == 2 and picked["target"] is None
    assert picked["unresolved"].startswith("its target could not be read (")


def test_a_stimulus_whose_appearance_is_a_setting_has_its_arrays_objects_only_when_one_is_set():
    """XC-399: an appearance setting holding an array places its objects as the screen would;
    one a run left unset -- the reference detection task leaves `target_appearance` to the run,
    and nothing draws a trial's screen before the display process (engine build E) -- is no
    array, and the stimulus is recorded where it was, never a fault after a trial that ran, with
    whether it was drawn unknown (null)."""
    from wl_xcon.record import _stimuli
    from wl_xcon.task import Array, P, Stimulus

    target = _shown(Stimulus("target", at=(5.0, 0.0), looks=P("target_appearance")), 3)

    (unset,) = _stimuli((target,), {})
    assert "objects" not in unset and unset["drawn"] is None
    _is_at(unset, 5.0, 0.0)
    (ring,) = _stimuli((target,), {"target_appearance": Array(n=2, radius=2.0, phase=90.0)})
    assert (ring["drawn"], ring["target"]) == (True, 0)
    for drawn, (x, y) in zip(ring["objects"], _angles.ring(5.0, 0.0, 2.0, 90.0, 2), strict=True):
        _is_at(drawn, x, y)


def test_an_array_with_no_target_writes_target_null_and_its_odd_place(tmp_path):
    """XC-543, as wl-preproc answered it on 2026-11-19: an array found by `"none"` (a catch) writes
    `target: null` and the index it declares, where an odd one would be, under its own key
    `odd_place`; every other array writes its target and `odd_place: null`, the key always
    written, as `size_deg` and `window_deg` are. Each array entry says what names its target
    (`found_by`), and each object whether it was drawn (`drawn`), false at a place left empty."""
    from wl_xcon.task import Array, Blank, Disc, P, Stimulus

    catch = Stimulus("catch", at=(0.0, 0.0), looks=Array(
        n=3, radius=4.0, target=P("odd"), looks=Blank(), among=Disc(size=1.0), found_by="none"))
    search = Stimulus("search", at=(0.0, 0.0), looks=Array(n=3, radius=4.0, target=P("odd")))
    cued = Stimulus("cued", at=(0.0, 0.0), looks=Array(n=3, radius=4.0, found_by="cue"))
    none, look, cue = _line(tmp_path, (_shown(catch, 2), _shown(search, 2), _shown(cued, 2)),
                            {"odd": 1})
    assert (none["found_by"], none["target"], none["odd_place"]) == ("none", None, 1)
    assert [each["drawn"] for each in none["objects"]] == [True, False, True]
    assert (look["found_by"], look["target"], look["odd_place"]) == ("look", 1, None)
    assert [each["drawn"] for each in look["objects"]] == [True, True, True]
    assert (cue["found_by"], cue["target"], cue["odd_place"]) == ("cue", 0, None)
    assert "odd_place" not in _line(tmp_path / "plain", (_shown(Stimulus(
        "dot", at=(0.0, 0.0), looks=Disc()), 2),))[0]


def test_each_look_drawn_in_a_color_sets_light_writes_its_light_xy(tmp_path):
    """**`light_xy`** (accepted by wl-preproc 2026-11-18 as named): each `stimuli[]` entry and each
    of an array's `objects[]` has the key, always: the CIE 1931 `[x, y]` of the light a color set's
    light draws it in, at its saturation (a setting's value read from the line), as the rig draws
    it on the run's panel (`photometry.colorset_xy`); null for the array's own entry, for a look in
    no color set's light, and with no calibration to read it on."""
    from wl_xcon import photometry
    from wl_xcon.task import Array, Disc, P, Stimulus

    isohue = photometry.ColorSet.load(Path(__file__).parent / "fixtures" / "isohue.json")
    red = photometry.ColorSetLight(isohue, "red", saturation=P("pale"))
    blue = photometry.ColorSetLight(isohue, "blue", fraction=0.5)
    placed = (
        _shown(Stimulus("odd", at=(5.0, 0.0), looks=Disc(size=1.0, color=red)), 3),
        _shown(Stimulus("gray", at=(0.0, 0.0), looks=Disc(size=0.5, color=photometry.Gray(20.0))),
               3),
        _shown(Stimulus("ring", at=(0.0, 0.0), looks=Array(
            n=3, radius=4.0, looks=Disc(size=1.0, color=red), among=Disc(size=1.0, color=blue))),
            3),
    )
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(index=1, outcome="correct", params={"pale": 0.5}, run=0,
                 position=Position.lone(1), fluid_ml=0.0, last_reward_at=None, placed=placed,
                 calibration=photometry.SRGB)
    odd, gray, ring = json.loads((record.directory / "trials.jsonl").read_text())["stimuli"]

    drawn, _ = photometry.colorset_xy(photometry.ColorSetLight(isohue, "red", saturation=0.5),
                                      photometry.SRGB)
    assert odd["light_xy"] == list(drawn)
    assert drawn != photometry.realized(isohue, photometry.SRGB).xy["red"]
    assert gray["light_xy"] is None
    assert ring["light_xy"] is None
    assert [each["light_xy"] for each in ring["objects"]] == [list(drawn)] + [
        list(photometry.realized(isohue, photometry.SRGB).xy["blue"])] * 2
    (plain,) = _stimuli_of(tmp_path / "plain", placed[:1], {"pale": 0.5})
    assert "light_xy" in plain and plain["light_xy"] is None


def _light_entries(entries: list[dict]):
    """Every entry of a line's `stimuli` that carries `light_xy` where the record writes it: each
    entry, each of its `objects`, and each object of each eye's own (`left`, `right`), by a path
    naming it."""
    for at, entry in enumerate(entries):
        yield f"stimuli[{at}]", entry
        for eye in ("left", "right"):
            for index, each in enumerate((entry.get(eye) or {}).get("objects") or ()):
                yield f"stimuli[{at}].{eye}.objects[{index}]", each
        for index, each in enumerate(entry.get("objects") or ()):
            yield f"stimuli[{at}].objects[{index}]", each


def _assert_light_beside_its_xy(entries: list[dict]) -> int:
    """**XC-562's shape on every entry**: `light_xyz_cd_m2` wherever `light_xy` is written, null
    exactly where it is null, otherwise three floats whose chromaticity, `(X/(X+Y+Z),
    Y/(X+Y+Z))`, is `light_xy` within 1e-12. The count of lights written."""
    lit = 0
    for path, entry in _light_entries(entries):
        assert "light_xy" in entry, path
        assert "light_xyz_cd_m2" in entry, path
        xy, xyz = entry["light_xy"], entry["light_xyz_cd_m2"]
        assert (xy is None) == (xyz is None), (path, xy, xyz)
        if xyz is None:
            continue
        assert len(xyz) == 3 and all(isinstance(v, float) for v in xyz), (path, xyz)
        total = sum(xyz)
        assert xyz[0] / total == pytest.approx(xy[0], abs=1e-12), path
        assert xyz[1] / total == pytest.approx(xy[1], abs=1e-12), path
        lit += 1
    return lit


def test_each_look_drawn_in_a_color_sets_light_writes_its_light_in_cd_m2(tmp_path):
    """**`light_xyz_cd_m2`** (XC-562; the shape wl-preproc's requester accepted 2026-11-28): beside
    each `light_xy`, on every `stimuli[]` entry and every `objects[]` entry, an eye's own among
    them, the CIE 1931 XYZ in cd/m² of the light the look is drawn in, **the value the rig draws
    it with** (`photometry.colorset_xyz`, what `screen` asks), null exactly where `light_xy` is
    null. **Its Y is CIE luminance, not the look's macaque luminance** (`photometry.macaque_row`):
    the light's macaque luminance, `macaque_row · XYZ`, is its fraction of the set's held
    luminance at every saturation, and Y equals it only for a light of D65's chromaticity, the
    one the model scales to give its own cd/m²."""
    from wl_xcon import photometry
    from wl_xcon.task import Array, Disc, P, Stimulus

    isohue = photometry.ColorSet.load(Path(__file__).parent / "fixtures" / "isohue.json")
    white = photometry.ColorSet("white", colors={"white": photometry.D65,
                                                 "red": isohue.colors["red"]},
                                apex=photometry.D65, luminance_cd_m2=20.0)
    red = photometry.ColorSetLight(isohue, "red", saturation=P("pale"))
    blue = photometry.ColorSetLight(isohue, "blue", fraction=0.5)
    d65 = photometry.ColorSetLight(white, "white", fraction=0.25)
    placed = (
        _shown(Stimulus("odd", at=(5.0, 0.0), looks=Disc(size=1.0, color=red)), 3),
        _shown(Stimulus("gray", at=(0.0, 0.0), looks=Disc(size=0.5, color=photometry.Gray(20.0))),
               3),
        _shown(Stimulus("ring", at=(0.0, 0.0), looks=Array(
            n=3, radius=4.0, looks=Disc(size=1.0, color=red), among=Disc(size=1.0, color=blue))),
            3),
        _shown(Stimulus("white", at=(-5.0, 0.0), looks=Disc(size=1.0, color=d65)), 3),
    )
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(index=1, outcome="correct", params={"pale": 0.5}, run=0,
                 position=Position.lone(1), fluid_ml=0.0, last_reward_at=None, placed=placed,
                 calibration=photometry.SRGB)
    entries = json.loads((record.directory / "trials.jsonl").read_text())["stimuli"]
    assert _assert_light_beside_its_xy(entries) == 5
    odd, gray, ring, flat = entries

    def drawn(light) -> list[float]:
        return list(photometry.colorset_xyz(light, photometry.SRGB))

    pale = photometry.ColorSetLight(isohue, "red", saturation=0.5)
    assert odd["light_xyz_cd_m2"] == drawn(pale)
    assert gray["light_xyz_cd_m2"] is None and ring["light_xyz_cd_m2"] is None
    assert [each["light_xyz_cd_m2"] for each in ring["objects"]] == [drawn(pale)] + [drawn(blue)] * 2
    assert flat["light_xyz_cd_m2"] == drawn(d65)

    # What Y is: the macaque luminance is held at the light's fraction of the set's; Y is CIE
    # luminance, equal to it at D65 alone (`macaque_row`'s scale), not at the isohue colors.
    for entry, light in ((odd, pale), (ring["objects"][1], blue), (flat, d65)):
        held = light.fraction * light.at()
        assert photometry.macaque_cd_m2(entry["light_xyz_cd_m2"], photometry.SRGB) == (
            pytest.approx(held, rel=1e-12))
    assert flat["light_xyz_cd_m2"][1] == pytest.approx(0.25 * 20.0, rel=1e-12)
    for entry, light in ((odd, pale), (ring["objects"][1], blue)):
        assert abs(entry["light_xyz_cd_m2"][1] - light.fraction * light.at()) > 0.01, (
            "Y is CIE luminance, which an isohue color's macaque luminance is not")

    (plain,) = _stimuli_of(tmp_path / "plain", placed[:1], {"pale": 0.5})
    assert "light_xyz_cd_m2" in plain and plain["light_xyz_cd_m2"] is None


def test_each_eyes_objects_carry_their_own_light_in_cd_m2(tmp_path):
    """XC-562 wherever `light_xy` is per eye: **a per-eye array's objects** (engine spec §5.4),
    under each eye's `left` and `right`, each carry the light of their own look -- the odd one's
    and each distractor's, in that eye -- and a per-eye stimulus that is no array carries its one
    light on its entry, as its `light_xy` is, none under an eye."""
    from wl_xcon import photometry
    from wl_xcon.task import Array, Disc, P, Polar, Stimulus

    isohue = photometry.ColorSet.load(Path(__file__).parent / "fixtures" / "isohue.json")
    red = photometry.ColorSetLight(isohue, "red", saturation=0.4)
    green = photometry.ColorSetLight(isohue, "green", fraction=0.6)
    pair = Stimulus("pair", at=(0.0, 0.0), at_left=(2.5, 1.0), at_right=Polar(3.0, 30.0),
                    looks=Array(n=3, radius=1.0, phase=0.0, target=P("target_index"),
                                looks=Disc(size=0.5, color=red),
                                among=Disc(size=0.5, color=green)))
    dot = Stimulus("dot", at=(0.0, 0.0), at_left=(1.0, 0.0), at_right=(-1.0, 0.0),
                   looks=Disc(size=0.5, color=green))
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(index=1, outcome="correct", params={"target_index": 2}, run=0,
                 position=Position.lone(1), fluid_ml=0.0, last_reward_at=None,
                 placed=(_shown(pair, 5), _shown(dot, 5, 1)), calibration=photometry.SRGB)
    entries = json.loads((record.directory / "trials.jsonl").read_text())["stimuli"]
    assert _assert_light_beside_its_xy(entries) == 7
    both, lone = entries

    odd = list(photometry.colorset_xyz(red, photometry.SRGB))
    among = list(photometry.colorset_xyz(green, photometry.SRGB))
    assert both["light_xyz_cd_m2"] is None and "objects" not in both
    for eye in ("left", "right"):
        assert [each["light_xyz_cd_m2"] for each in both[eye]["objects"]] == [among, among, odd]
        assert [each["light_xy"] for each in both[eye]["objects"]] == [
            list(photometry.colorset_xy(green, photometry.SRGB)[0])] * 2 + [
            list(photometry.colorset_xy(red, photometry.SRGB)[0])]
    assert lone["light_xyz_cd_m2"] == among
    assert not {"light_xy", "light_xyz_cd_m2"} & (set(lone["left"]) | set(lone["right"]))


def test_a_ring_or_bar_drawn_in_a_color_sets_light_writes_its_light(tmp_path):
    """**XC-565**: a ring (`Annulus`) and a `Bar`, each drawn as one flat light as a disc is
    (`screen.as_look`), write `light_xy` and `light_xyz_cd_m2` when a color set's light draws them,
    on a stimulus's entry and on an array's object, the one light `screen` draws them with
    (`photometry.colorset_light`), where both were null before; the chromaticity of the XYZ is
    `light_xy` within 1e-12. **A ring in a fixed color**, no set's light, still writes both null."""
    from wl_xcon import photometry
    from wl_xcon.task import Annulus, Array, Bar, Disc, P, Stimulus

    isohue = photometry.ColorSet.load(Path(__file__).parent / "fixtures" / "isohue.json")
    red = photometry.ColorSetLight(isohue, "red", saturation=P("pale"))
    blue = photometry.ColorSetLight(isohue, "blue", fraction=0.5)
    placed = (
        _shown(Stimulus("ring", at=(0.0, 0.0), looks=Annulus(inner=0.15, outer=0.3, color=red)),
               3),
        _shown(Stimulus("bar", at=(5.0, 0.0), looks=Bar(length=4.0, width=0.5, color=blue)), 3),
        _shown(Stimulus("gray", at=(0.0, 5.0), looks=Annulus(color=photometry.Gray(20.0))), 3),
        _shown(Stimulus("set", at=(0.0, 0.0), looks=Array(
            n=3, radius=4.0, looks=Annulus(color=red), among=Disc(size=1.0, color=blue))), 3),
    )
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(index=1, outcome="correct", params={"pale": 0.5}, run=0,
                 position=Position.lone(1), fluid_ml=0.0, last_reward_at=None, placed=placed,
                 calibration=photometry.SRGB)
    entries = json.loads((record.directory / "trials.jsonl").read_text())["stimuli"]
    assert _assert_light_beside_its_xy(entries) == 5
    ring, bar, gray, array = entries

    pale = photometry.ColorSetLight(isohue, "red", saturation=0.5)
    for entry, light in ((ring, pale), (bar, blue), (array["objects"][0], pale),
                         (array["objects"][1], blue)):
        (x, y), xyz = photometry.colorset_light(light, photometry.SRGB)
        assert entry["light_xy"] == [x, y], entry
        assert entry["light_xyz_cd_m2"] == list(xyz), entry
        assert entry["light_xyz_cd_m2"] == list(photometry.colorset_xyz(light, photometry.SRGB))
    assert gray["light_xy"] is None and gray["light_xyz_cd_m2"] is None


def test_every_look_drawn_as_one_flat_light_has_its_light_recorded():
    """XC-565, against the next kind left out: **every named look `screen` draws as one flat light**
    (`screen.as_look` gives it a `look.Flat` fill), given a color set's light, has that light read
    by the record (`record._light`), so a kind added to `as_look` cannot again write null where
    the rig draws a set's light, as `Annulus` and `Bar` did; and a kind `screen` does not draw flat
    writes null."""
    import dataclasses

    from wl_xcon import look, photometry, screen, task
    from wl_xcon.record import _light

    isohue = photometry.ColorSet.load(Path(__file__).parent / "fixtures" / "isohue.json")
    red = photometry.ColorSetLight(isohue, "red")
    kinds = [kind for kind in vars(task).values()
             if isinstance(kind, type) and issubclass(kind, task.Appearance)
             and "color" in {f.name for f in dataclasses.fields(kind)}]
    flat = []
    for kind in kinds:
        shown = kind(color=red)
        try:
            drawn = screen.as_look(shown, {})
        except screen.NotYetDrawable:
            drawn = None
        xy, xyz = _light(shown, {}, photometry.SRGB)
        if drawn is not None and isinstance(drawn.fill, look.Flat):
            flat.append(kind.__name__)
            assert xy is not None and xyz is not None, kind.__name__
        else:
            assert (xy, xyz) == (None, None), kind.__name__
    assert {"Disc", "Square", "Bar", "Cross", "Polygon", "Annulus"} <= set(flat), flat


def _stimuli_of(folder, placed, params) -> list[dict]:
    """The `stimuli` of one line written with no calibration (a census's)."""
    record = SessionRecord.open(folder, session_id="2027-01-14_01", subject="A")
    record.trial(index=1, outcome="correct", params=params, run=0, position=Position.lone(1),
                 fluid_ml=0.0, last_reward_at=None, placed=placed)
    return json.loads((record.directory / "trials.jsonl").read_text())["stimuli"]


def test_a_trial_row_is_never_written_without_what_it_showed(tmp_path):
    """XC-399: a line written without its stimuli would say the trial showed nothing, and nothing
    would say that was wrong -- the way `Mark` and `Reward` were once dropped while sessions read
    clean. Required, as `position` is, and never defaulted; a trial that showed nothing says so
    with an empty list."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")

    with pytest.raises(TypeError, match="placed"):
        record.trial(index=0, outcome="correct", params={}, run=0, position=Position.lone(0),
                     fluid_ml=0.0, last_reward_at=None)
    assert not (record.directory / "trials.jsonl").exists()

    record.trial(index=0, outcome="correct", params={}, run=0, position=Position.lone(0),
                 fluid_ml=0.0, last_reward_at=None, placed=())
    assert json.loads((record.directory / "trials.jsonl").read_text())["stimuli"] == []


def _declared_values() -> dict:
    """Every value a setting can hold that is a declaration (REC-27), by a name for each: each
    appearance `task.py` defines, at its defaults, and the general `Look`; the reference tasks' own
    choices; appearances whose fields hold other declarations, settings among them; and the pieces
    of one an appearance can name by `P` -- a color, a contrast, a look's shape, fill, edge and
    outline."""
    import dataclasses

    from wl_xcon import look, task
    from wl_xcon.cli import _load_task
    from wl_xcon.photometry import DKL, Gray, Michelson, Weber
    from wl_xcon.task import Array, Corrugation, Disc, Gabor, P, RDS, Square

    values = {
        f"default {name}": cls()
        for name, cls in vars(task).items()
        if isinstance(cls, type) and issubclass(cls, task.Appearance) and cls is not task.Appearance
        and cls.__module__ == "wl_xcon.task" and dataclasses.is_dataclass(cls)
    }
    values["default Look"] = look.Look()
    for path in ("tasks/fixation_detection.py", "tasks/visual_search.py"):
        for param in _load_task(Path(path)).params:
            for at, choice in enumerate(param.choices):
                if isinstance(choice, task.Appearance):
                    values[f"{path} {param.name} {at}"] = choice
    values.update({
        "disc on a setting": Disc(size=P("size"), color=Gray(P("target_luminance"))),
        "gabor": Gabor(sf=4.0, contrast=Michelson(0.5)),
        "rds": RDS(correlation=-1.0, form=Corrugation(sf=P("sf"), amplitude=0.2), seed=7),
        "array": Array(n=P("n"), looks=Square(color=DKL(l_m=0.08)), among=Disc(contrast=Weber(-0.4))),
        "look": look.Look(
            shape=look.Vertices(points=((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))),
            fill=look.SineGrating(sf=3.0, contrast=Michelson(0.3), mean=Gray(20.0)),
            edge=look.RaisedCosine(width=0.2),
            outline=look.Outline(width=0.1, color=Gray(5.0)),
            orientation=P("tilt"),
        ),
        "gray": Gray(40.0),
        "dkl": DKL(lum=0.1),
        "weber": Weber(0.2),
        "shape": look.Ring(inner=1.0),
        "fill": look.Flat(color=Gray(10.0)),
        "edge": look.GaussianEdge(sigma=0.5),
        "outline": look.Outline(color=Gray(5.0)),
    })
    return values


def _names_every_field(value: object, written: object) -> bool:
    """Whether `written` names `value`'s class and every one of its fields, at every level."""
    import dataclasses

    if dataclasses.is_dataclass(value):
        names = [spec.name for spec in dataclasses.fields(value)]
        return (
            isinstance(written, dict) and set(written) == {"class", "fields"}
            and written["class"] == type(value).__name__
            and sorted(written["fields"]) == sorted(names)
            and all(_names_every_field(getattr(value, name), written["fields"][name])
                    for name in names)
        )
    if isinstance(value, tuple):
        return isinstance(written, list) and len(written) == len(value) and all(
            _names_every_field(item, entry) for item, entry in zip(value, written))
    return True


def _rebuilt(written: object, classes: dict) -> object:
    """A declaration rebuilt from the record's form, each class found by its name in `classes`."""
    if isinstance(written, dict) and set(written) == {"class", "fields"}:
        return classes[written["class"]](
            **{name: _rebuilt(field, classes) for name, field in written["fields"].items()})
    if isinstance(written, list):
        return tuple(_rebuilt(item, classes) for item in written)
    return written


def test_a_declared_value_is_written_as_its_class_and_every_field_and_reads_back(tmp_path):
    """REC-27 (found 2026-10-28 by the XC-399 review): a setting's value that is an appearance --
    the reference task's disc or square -- or a piece of one is not JSON, and the record faulted
    on it. It is written as the task hash's form of a declaration, its class by name and its
    fields, but **every field**, those at their defaults included -- which the hash leaves out --
    so a reader never needs the defaults of the code that wrote it; a setting it refers to stays
    a reference by name. Each value here is read back off the line and rebuilt from it alone,
    equal to the value written. A polar position beside one is written as REC-25 has it, and a
    value that is no declaration a setting can hold is still refused by name."""
    import dataclasses

    from wl_xcon import look, photometry, task
    from wl_xcon.geometry import polar_deg
    from wl_xcon.task import P, Polar

    def classes(*modules) -> dict:
        found = {}
        for module in modules:
            for name, cls in vars(module).items():
                if isinstance(cls, type) and dataclasses.is_dataclass(cls) and (
                        cls.__module__ == module.__name__):
                    found[name] = cls
        return found

    # `look`'s `Cross` shape and the appearance `Cross` share a name, as they do in the task hash;
    # a value is rebuilt from the vocabulary it is written in.
    plain = classes(task, photometry)
    looks = {**classes(look, photometry), "P": P}
    values = _declared_values()
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(
        index=1, outcome="correct",
        params={**values, "pos": Polar(8.0, 45.0), "pair": (5.0, 0.0), "luminance": 40.0}, run=0,
        position=Position.lone(1), fluid_ml=0.0, last_reward_at=None, placed=(),
    )
    (row,) = [json.loads(line) for line in (
        tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl").read_text().splitlines()]
    written = row["params"]

    assert written["tasks/fixation_detection.py target_appearance 0"] == {"class": "Disc", "fields": {
        "size": 1.0, "contrast": None, "color": {"class": "Gray", "fields": {
            "cd_m2": {"class": "P", "fields": {"name": "target_luminance"}}}}}}
    assert written["default Disc"] == {"class": "Disc", "fields": {
        "size": 1.0, "contrast": None, "color": None}}
    for name, value in values.items():
        assert _names_every_field(value, written[name]), name
        vocabulary = looks if isinstance(value, (look.Look, look.Shape, look.Fill, look.Edge,
                                                 look.Outline)) else plain
        assert _rebuilt(written[name], vocabulary) == value, name
    x, y = polar_deg(8.0, 45.0)
    assert written["pos"] == {"eccentricity": 8.0, "direction": 45.0, "x": x, "y": y}
    assert (written["pair"], written["luminance"]) == ([5.0, 0.0], 40.0)
    for refused, name in ((P("size"), "P"), (Box("jake"), "Box"), (Polar(P("ecc"), 45.0), "Polar")):
        with pytest.raises(TypeError, match=f"^the record writes no {name} value"):
            record.trial(
                index=2, outcome="correct", params={"value": refused}, run=0,
                position=Position.lone(2), fluid_ml=0.0, last_reward_at=None, placed=(),
            )


def test_the_subject_is_on_every_trial_not_only_in_a_header(tmp_path):
    """Two animals routinely work in one day (S3 §2), and the session directory is
    keyed on the sync box's day-scoped id. Naming the subject per trial is what
    makes a day partition correctly whatever wl-sync decides about `_02`."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(index=1, outcome="correct", params={}, run=0, position=Position.lone(1), fluid_ml=0.0, last_reward_at=None, placed=())

    row = json.loads(
        (tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl").read_text()
    )

    assert row["subject"] == "A"


def test_the_config_is_written_as_given(tmp_path):
    """P4d-2b spec §6.3: `config.json` holds what is fixed for the whole session; what
    varies by run is in `runs.jsonl`. The record writes what it is given."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.configure({"subject": "A", "setup": {"view": "direct"}})

    written = json.loads((tmp_path / "2027-01-14_01" / "xcon" / "config.json").read_text())

    assert written == {"subject": "A", "setup": {"view": "direct"}}


def test_a_session_record_opens_no_file_until_something_is_written(tmp_path):
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")

    assert record.directory.is_dir()
    assert list(record.directory.iterdir()) == []


def test_the_trial_file_is_reopened_for_each_run_and_every_row_names_its_run(tmp_path):
    """Spec §6.3: "Every trial row names its run." The record lives for the session and
    its trial file for a run: closed with one, reopened by the next one's first trial.
    **And every row carries its trial number beside its run and its index** (XC-155),
    written as given: `taskd` counts it across the session, and wl-preproc joins on it."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(index=0, outcome="correct", params={}, run=0, position=Position.lone(0), fluid_ml=0.0, last_reward_at=None, placed=())
    record.close()
    record.trial(
        index=0,
        outcome="no_response",
        params={},
        run=1,
        position=Position(2, 2, 1, 1, 2, 2, 1, 2, 2, 1),
        fluid_ml=0.0,
        last_reward_at=None, placed=(),
    )
    record.close()
    record.close()  # a second close does nothing

    rows = [
        json.loads(line)
        for line in (record.directory / "trials.jsonl").read_text().splitlines()
    ]
    assert [(row["run"], row["index"], row["trial_number"], row["outcome"]) for row in rows] == [
        (0, 0, 1, "correct"),
        (1, 0, 2, "no_response"),
    ]


def test_a_trial_row_is_never_written_without_its_position(tmp_path):
    """XC-155: wl-preproc joins a `trials.jsonl` line to the recording's trial by its
    `trial_number` alone, so a line written without one would join nothing, and nothing
    would say so. Since the session levels (spec §3) that number comes in the trial's
    `position`, with the nine beside it. Required, as `run` is, and never defaulted."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")

    with pytest.raises(TypeError, match="position"):
        record.trial(index=0, outcome="correct", params={}, run=0, fluid_ml=0.0, last_reward_at=None, placed=())

    assert not (record.directory / "trials.jsonl").exists()


def test_a_trial_row_carries_its_ten_position_numbers(tmp_path):
    """Session-levels spec §3: every line carries all ten, each counting from 1, written
    as given -- `taskd` counts them. The spec's worked example: a trial late in the
    second fixation run of a session of calibration, fixation, detection and fixation.
    `index` and `run` stay beside them, 0-based, as they were."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    position = Position(512, 400, 58, 18, 27, 21, 3, 4, 2, 2)
    record.trial(index=57, outcome="correct", params={}, run=3, position=position, fluid_ml=0.0, last_reward_at=None, placed=())

    row = json.loads((record.directory / "trials.jsonl").read_text().splitlines()[-1])
    assert {k: row[k] for k in position.as_record()} == position.as_record()
    assert (row["index"], row["run"]) == (57, 3), "the 0-based fields stay as they were"


def test_a_run_row_carries_its_event_its_run_and_its_local_time(tmp_path):
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.run_row("start", 0, 1_700_000_000.0, task="t.py", by=Box("jake"))
    record.run_row("end", 0, 1_700_000_060.0, stop_kind="completed")

    rows = [json.loads(line) for line in (record.directory / RUNS).read_text().splitlines()]

    assert [(row["event"], row["run"], row["at"]) for row in rows] == [
        ("start", 0, 1_700_000_000.0),
        ("end", 0, 1_700_000_060.0),
    ]
    assert rows[0]["task"] == "t.py" and rows[0]["by"] == {"kind": "box", "name": "jake"}
    assert "local" in rows[0]["at_local"]


def test_the_refusal_cap_is_the_sessions_and_each_run_says_what_it_dropped(tmp_path):
    """`REFUSAL_LOG_LIMIT` is how many rows a session writes, across its runs; a run
    that dropped rows says so at its close, and a run that dropped none adds nothing."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    for i in range(REFUSAL_LOG_LIMIT):
        record.refusal("reward_correct", 1.0 + i, Box("jake"), "over", i, float(i))
    record.close()
    for i in range(3):
        record.refusal("reward_correct", 2.0, Box("jake"), "over", i, float(i))
    record.close()
    record.close()

    rows = [
        json.loads(line)
        for line in (record.directory / "refusals.jsonl").read_text().splitlines()
    ]
    notices = [row for row in rows if row.get("truncated")]
    assert len(rows) == REFUSAL_LOG_LIMIT + 1
    assert [(n["kept"], n["dropped"]) for n in notices] == [(REFUSAL_LOG_LIMIT, 3)]


def test_a_change_row_is_recorded_against_the_sequence_number_it_strobed(tmp_path):
    """The PARAM_CHANGE escape carries a sequence number and nothing else -- the
    values live here (S2 §5.2). If the two disagree the change cannot be placed on
    the recording clock at all, so the join is the whole point. A change row since engine
    build C3 (`SessionRecord.change`; `tests/test_change_log.py` holds the rest of it)."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.change(change=1, kind="set", name="fix_hold", was=0.3, now=0.5, by=Box("console"),
                  at=1_700_000_000.0, trial_number=1, run=0, meaning=None, event_code=4130,
                  sequence=7)

    row = json.loads(
        (tmp_path / "2027-01-14_01" / "xcon" / "parameter_changes.jsonl")
        .read_text()
    )

    assert (row["sequence"], row["name"], row["was"], row["now"]) == (7, "fix_hold", 0.3, 0.5)
    assert row["by"] == {"kind": "box", "name": "console"}


def test_a_control_row_holds_its_actors_map_and_null_for_nobody(tmp_path):
    """b2b spec §6: the record writes `actor.to_map`'s form, and a mark's stamp, whose
    sender arrives with its note, is null -- never a placeholder name."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.control("mark", None, 1_700_000_000.0, 3, event_code=4133, mark=7)
    record.control("pause", Box("jake"), 1_700_000_001.0, 3, event_code=4131)

    stamp, pause = [
        json.loads(line) for line in (record.directory / CONTROLS).read_text().splitlines()
    ]
    assert stamp["by"] is None
    assert pause["by"] == {"kind": "box", "name": "jake"}


def test_a_control_row_refuses_a_by_that_is_a_string(tmp_path):
    """Ruling 3: a writer converts with `actor.to_map`, which refuses a string, so a call
    site the actor types never reached fails here rather than writing a bare name."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")

    with pytest.raises(TypeError):
        record.control("pause", "jake", 1_700_000_001.0, 3, event_code=4131)


def test_a_crash_leaves_every_trial_written_so_far(tmp_path):
    """The property the streaming exists for, tested by not closing anything: the
    file is on disk mid-session, not at the end of one."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    for index in range(5):
        record.trial(
            index=index, outcome="correct", params={}, run=0, position=Position.lone(index),
            fluid_ml=0.0,
            last_reward_at=None, placed=(),
        )
    del record  # no close(), no __exit__ -- the process died

    lines = (
        tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl"
    ).read_text().splitlines()

    assert len(lines) == 5


def test_a_simulated_session_writes_a_real_session_directory(tmp_path):
    """P2's exit condition. The simulator and the rig write the same record through
    the same code, which is what makes a simulated session evidence about a real one
    rather than a rehearsal of it."""
    from wl_xcon.simulate import Subject, run_session
    from wl_xcon.task import (
        After,
        Entered,
        On,
        Outcome,
        Param,
        State,
        Trial,
        Window,
    )

    trial = Trial(
        start="await_fix",
        windows=[Window("fix", at=(0.0, 0.0), radius=2.0)],
        params=[Param("timeout", unit="s", low=0.1, high=5.0)],
        states=[
            State(
                "await_fix",
                go=[
                    On(Entered("fix"), Outcome.CORRECT),
                    On(After(P_TIMEOUT := __import__(
                        "wl_xcon.task", fromlist=["P"]
                    ).P("timeout")), Outcome.NO_FIXATION),
                ],
            ),
        ],
    )

    census = run_session(
        trial,
        Subject(seed=5, hazards={Entered: 0.1}),
        trials=50,
        frame_period=0.01,
        values={"timeout": 1.0},
        record=SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A"),
    )

    rows = (
        tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl"
    ).read_text().splitlines()

    assert len(rows) == 50
    assert sum(census.outcomes.values()) == 50
    assert json.loads(rows[0])["params"] == {"timeout": 1.0}
    # The numbers a rig's session of this one run would strobe (XC-155).
    assert [json.loads(row)["trial_number"] for row in rows] == list(range(1, 51))


def test_a_simulated_session_writes_where_its_stimuli_were_as_a_rig_does(tmp_path):
    """XC-399, through the simulator's own writer: the same record through the same code, so each
    line says where each stimulus its trial showed was."""
    from wl_xcon.simulate import Subject, run_session
    from wl_xcon.task import After, Disc, On, Outcome, Polar, Show, State, Stimulus, Trial

    shown = Stimulus("probe", at=Polar(6.0, 120.0), looks=Disc(size=0.5))
    trial = Trial(start="up", windows=[], states=[
        State("up", enter=[Show(shown)], go=[On(After(0.05), Outcome.CORRECT)])])

    run_session(trial, Subject(seed=5), trials=3, frame_period=0.01,
                record=SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A"))

    for line in (tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl").read_text().splitlines():
        (entry,) = json.loads(line)["stimuli"]
        assert (entry["name"], entry["frame"]) == ("probe", 1)
        _is_at(entry, *_angles.from_polar(6.0, 120.0))


def test_closing_releases_the_file_and_the_context_manager_does_it_for_you(tmp_path):
    """`close()` is nearly redundant, because every write is flushed -- that is the
    crash-safety property. Nearly is not the same as actually: the handle still has
    to be released, and a session that leaks one per run leaks one per run forever.

    Found by the mutation harness, which reported `close`, `__enter__` and
    `__exit__` surviving -- three methods nothing exercised.
    """
    with SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A") as r:
        r.trial(index=1, outcome="correct", params={}, run=0, position=Position.lone(1), fluid_ml=0.0, last_reward_at=None, placed=())
        handle = r._trials
        assert not handle.closed

    assert handle.closed and r._trials is None


def _lane_rows(record) -> list[dict]:
    return [json.loads(line) for line in (record.directory / "trials.jsonl").read_text().splitlines()]


def test_a_gap_row_is_one_row_of_the_trial_file_and_no_trial(tmp_path):
    """The kiosk plan's Task 14 (the design §5.7): a lane's break is a row of its `trials.jsonl`,
    in order between its trials, `kind` `gap` -- the one row there with a `kind` -- naming the
    animal and every field of its `Gap`, each instant as the number and as local time, and its
    length; it carries no `index`, `run`, `trial_number` or `outcome`, so nothing joins it to a
    trial in the recording. On disk before `gap` returns, as a trial's line is."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="ab01")
    record.trial(index=0, outcome="correct", params={}, run=0, position=Position.lone(1),
                 fluid_ml=0.0, last_reward_at=None, placed=())
    gap = Gap(began=1_800_000_000.0, ended=1_800_000_090.5, others={"cd02": 5, "aa00": 1},
              idle_s=12.25, faults=[{"at": 1_800_000_010.0, "why": "the camera stopped"}],
              pauses=[{"began": 1_800_000_020.0, "ended": 1_800_000_030.0, "by": None}],
              restarts=1, lab_days=["2027-01-15"], after_trial=1, before_trial=8)

    record.gap(gap)

    first, row = _lane_rows(record)
    assert "kind" not in first
    assert row == {
        "kind": "gap", "subject": "ab01",
        "began": 1_800_000_000.0, "began_local": _local(1_800_000_000.0), "began_from": "trial",
        "ended": 1_800_000_090.5, "ended_local": _local(1_800_000_090.5), "seconds": 90.5,
        "after_trial": 1, "before_trial": 8, "others": {"aa00": 1, "cd02": 5}, "idle_s": 12.25,
        "faults": [{"at": 1_800_000_010.0, "why": "the camera stopped"}],
        "pauses": [{"began": 1_800_000_020.0, "ended": 1_800_000_030.0, "by": None}],
        "restarts": 1, "lab_days": ["2027-01-15"],
    }
    assert GAP == "gap"


def test_a_lanes_line_carries_its_four_keys_and_a_rig_line_none(tmp_path):
    """A kiosk lane's line says who its trial was bound to, the animal's own count of it
    (`trial_in_animal`, null for a trial ended `animal_changed`) and the lab day it started on
    (`lab_day`, the kiosk plan's Task 15); a session that is no lane gives none of the four and its
    line carries none; and some without the others is refused before anything is written, so no
    line carries part of them."""
    lane = SessionRecord.open(tmp_path / "lane", session_id="2027-01-14_01", subject="ab01")
    lane.trial(index=0, outcome="animal_changed", params={}, run=0, position=Position.lone(4),
               fluid_ml=0.0, last_reward_at=None, placed=(), trial_in_animal=None,
               identity_source="staff_asserted", asserted_by={"kind": "box", "id": "staff"},
               lab_day="2027-01-14")
    lane.trial(index=1, outcome="correct", params={}, run=0, position=Position.lone(6),
               fluid_ml=0.0, last_reward_at=None, placed=(), trial_in_animal=1,
               identity_source="camera", asserted_by=None, lab_day="2027-01-15")
    rig = SessionRecord.open(tmp_path / "rig", session_id="2027-01-14_01", subject="A")
    rig.trial(index=0, outcome="correct", params={}, run=0, position=Position.lone(1),
              fluid_ml=0.0, last_reward_at=None, placed=())

    changed, counted = _lane_rows(lane)
    assert (changed["trial_in_animal"], changed["identity_source"], changed["asserted_by"],
            changed["lab_day"]) == (None, "staff_asserted", {"kind": "box", "id": "staff"},
                                    "2027-01-14")
    assert (counted["trial_in_animal"], counted["identity_source"], counted["asserted_by"],
            counted["lab_day"]) == (1, "camera", None, "2027-01-15")
    (line,) = _lane_rows(rig)
    assert not {"trial_in_animal", "identity_source", "asserted_by", "lab_day"} & set(line)
    with pytest.raises(ValueError, match="together"):
        rig.trial(index=1, outcome="correct", params={}, run=0, position=Position.lone(2),
                  fluid_ml=0.0, last_reward_at=None, placed=(), trial_in_animal=2)
    with pytest.raises(ValueError, match="together"):
        rig.trial(index=1, outcome="correct", params={}, run=0, position=Position.lone(2),
                  fluid_ml=0.0, last_reward_at=None, placed=(), trial_in_animal=2,
                  identity_source="camera", asserted_by=None)
    assert len(_lane_rows(rig)) == 1


def test_a_trial_file_a_killed_process_left_torn_is_appended_on_a_line_of_its_own(tmp_path):
    """`docs/pitfalls.md` P38, for the trial files (the kiosk plan's Task 14): a process killed while
    writing a line of `trials.jsonl` or `trial_starts.jsonl` leaves half a line, and the next
    process's first row -- a trial's start, its line, a gap -- is written on a line of its own, so
    the torn one stays one line a reader passes over and the new rows are whole."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="ab01")
    for name in ("trials.jsonl", TRIAL_STARTS):
        (record.directory / name).write_text('{"index": 0}\n{"index": 1, "outc')

    record.trial_start(Position.lone(3), run=1, task="t.py")
    record.gap(Gap(began=1.0, ended=2.0, others={}, idle_s=1.0, faults=[], pauses=[], restarts=0,
                   lab_days=[]))
    record.trial(index=0, outcome="correct", params={}, run=1, position=Position.lone(3),
                 fluid_ml=0.0, last_reward_at=None, placed=())

    for name, kinds in (("trials.jsonl", ["gap", None]), (TRIAL_STARTS, [None])):
        lines = (record.directory / name).read_text().splitlines()
        assert lines[:2] == ['{"index": 0}', '{"index": 1, "outc'], name
        rows = [json.loads(line) for line in lines[2:]]
        assert [row.get("kind") for row in rows] == kinds, name
        assert rows[-1]["trial_number"] == Position.lone(3).trial_number


def test_the_refusal_log_limit_matches_the_in_memory_refusal_caps():
    """Three in-memory lists and one file are bounded by the same policy, for the
    same reason: the party driving their growth is an untrusted peer, not the
    operator. Two constants rather than one import keeps `record.py` free of a
    dependency on the console link -- the durable record must not learn about
    telemetry -- so this test is what stops them drifting apart in silence.

    They are not the same *rule*: the file keeps the oldest rows and the feed keeps
    the newest (`taskd`'s tests say why). It is the size that has to agree.
    """
    from wl_xcon.link import REFUSAL_HISTORY
    from wl_xcon.record import REFUSAL_LOG_LIMIT

    assert REFUSAL_LOG_LIMIT == REFUSAL_HISTORY


def test_a_welfare_note_is_written_before_the_record_is_open(tmp_path):
    """**The amendment happens before `Session.run` opens anything** (PI, 2026-09-20).

    The departure time has to be settled before `welfare.preflight`, which is what
    lets a session refuse rather than start and stop -- so the row that records an
    operator changing it cannot be a `SessionRecord` method. Writing it at the moment
    it happened is also what makes it survive every later refusal, which is exactly
    when somebody will want to know what the operator was told and what they did.
    """
    directory = tmp_path / "2027-01-14_01" / "xcon"
    assert not directory.exists()

    welfare_note(
        directory,
        kind="departure amended",
        subject="A",
        was=1_700_000_000.0,
        now=1_700_032_400.0,
        reason="typed 08:45 for 18:45",
        by=Box("jake"),
        how="amended at the terminal",
        recorded_at=1_700_032_500.0,
    )

    row = json.loads((directory / "welfare_notes.jsonl").read_text().splitlines()[0])
    assert row["reason"] == "typed 08:45 for 18:45"
    assert row["by"] == {"kind": "box", "name": "jake"}
    assert row["was"] == 1_700_000_000.0 and row["now"] == 1_700_032_400.0


def test_a_welfare_note_says_the_time_in_words_a_person_can_read(tmp_path):
    """`1700000000.0` does not answer "why was this session's departure changed".

    Each instant is written twice -- the float for anything re-reading it, and local
    clock time with its zone for the person who is actually asking. The zone is the
    one in force **at that instant**, for the reason `wlx run`'s session-start line
    resolves it that way.
    """
    directory = tmp_path / "s" / "xcon"
    welfare_note(
        directory,
        kind="departure confirmed",
        subject="A",
        was=1_700_000_000.0,
        now=1_700_000_000.0,
        reason="",
        by=Box(""),
        how="confirmed at the terminal",
        recorded_at=1_700_000_100.0,
    )

    row = json.loads((directory / "welfare_notes.jsonl").read_text().splitlines()[0])
    for field in ("was_local", "now_local", "recorded_at_local"):
        assert row[field].endswith(" local")
        assert row[field][:4].isdigit(), f"{field} starts with a year: {row[field]!r}"


def test_welfare_notes_are_not_capped_like_refusals(tmp_path):
    """**Deliberately unbounded, unlike `refusal`.** The cap next door exists because
    a console peer can generate refusals as fast as it can send packets. These are
    generated by a person typing at a prompt, at most once per session, and a
    departure amendment that fell off the end of a file would be the one row somebody
    goes looking for."""
    directory = tmp_path / "s" / "xcon"
    for index in range(REFUSAL_LOG_LIMIT + 5):
        welfare_note(
            directory,
            kind="departure amended",
            subject="A",
            was=float(index),
            now=float(index) + 1.0,
            reason="a reason",
            by=Box("jake"),
            how="--amend-out-of-cage-to",
            recorded_at=0.0,
        )

    lines = (directory / "welfare_notes.jsonl").read_text().splitlines()
    assert len(lines) == REFUSAL_LOG_LIMIT + 5


def test_a_welfare_note_is_not_written_into_either_file_beside_it(tmp_path):
    """**Its own file, and the two reasons are in `record.WELFARE_NOTES`.** A row in
    `parameter_changes.jsonl` carries a `sequence` that joins it to a strobe on the
    recording clock, and the out-of-cage marks are deliberately not event-coded (PI,
    2026-09-20) -- so such a row would look alignable and be nothing of the kind.
    `refusals.jsonl` is for writes that did not happen, and is capped."""
    directory = tmp_path / "s" / "xcon"
    welfare_note(
        directory,
        kind="departure confirmed",
        subject="A",
        was=1.0,
        now=1.0,
        reason="",
        by=Box(""),
        how="--confirm-out-of-cage, with no terminal attached",
        recorded_at=0.0,
    )

    assert not (directory / "parameter_changes.jsonl").exists()
    assert not (directory / "refusals.jsonl").exists()


def test_a_trial_start_is_one_line_of_the_position_a_run_and_a_task(tmp_path):
    """XC-026 spec §8a item 1: the ten position fields plus `run` and `task`, nothing else."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    position = Position.lone(4)
    record.trial_start(position, run=2, task="tasks/x.py")

    text = (tmp_path / "2027-01-14_01" / "xcon" / TRIAL_STARTS).read_text()
    assert text.count("\n") == 1, "flushed, one line"
    assert json.loads(text) == {"run": 2, "task": "tasks/x.py", **position.as_record()}
    assert len(position.as_record()) == 10
    record.close()


def test_a_trial_line_carries_its_fluid_and_its_last_reward(tmp_path):
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(
        index=1, outcome="correct", params={}, run=0, position=Position.lone(1),
        fluid_ml=0.3, last_reward_at=1_700_000_001.5, placed=(),
    )

    row = json.loads((tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl").read_text())
    assert (row["fluid_ml"], row["last_reward_at"]) == (0.3, 1_700_000_001.5)


def test_a_warning_row_says_what_was_accepted_by_whom_when_and_in_which_kind(tmp_path):
    record = SessionRecord.open(tmp_path, "2027-01-14_01", "A")
    record.warning(code="head free", detail="the head is free",
                   accepted_in=("training", "piloting", "recording"), session_kind="training",
                   by=Box("jake"), at=1_800_000_000.0, how="open", run=None)

    (row,) = [json.loads(line) for line in (record.directory / ACCEPTED_WARNINGS).read_text().splitlines()]
    assert row == {"code": "head free", "detail": "the head is free",
                   "accepted_in": ["training", "piloting", "recording"], "session_kind": "training",
                   "by": {"kind": "box", "name": "jake"}, "at": 1_800_000_000.0,
                   "at_local": _local(1_800_000_000.0), "how": "open", "run": None}


def test_the_record_writes_each_objects_size_and_window(tmp_path):
    """The console settings design's §5 and the wl-preproc ask of 2026-11-17 (XC-513, group 2):
    each `stimuli[]` entry's `size_deg`, its look's size as drawn at its place, null for an array
    and for a look with no single `size`; each object's own `size_deg` and `window_deg`, both keys
    always written, `window_deg` null where the array has no object window; and a scaling the
    line's `params` value for its setting, `{"class": "Scaled", "fields": {"factor": 0.3}}`. A ring
    about (4°, 0°) scaled by 0.3 gives each object its own size at its own true eccentricity, and a
    window ratio of 3 gives each 1.5 times its size."""
    from wl_xcon.geometry import polar_of_deg
    from wl_xcon.task import Array, Disc, Gabor, ObjectWindows, P, Scaled, Stimulus

    disc = Disc(size=P("disc_size"))
    ring = _shown(Stimulus("search", at=(4.0, 0.0),
                           looks=Array(n=4, radius=4.0, looks=disc, among=disc)), 5)
    fix = _shown(Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=P("fix_size"))), 1)
    gabor = _shown(Stimulus("g", at=(5.0, 0.0), looks=Gabor()), 2)
    windows = (ObjectWindows(of="search", scale=3.0),)
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    record.trial(index=1, outcome="correct", run=0, position=Position.lone(1), fluid_ml=0.0,
                 last_reward_at=None, placed=(fix, gabor, ring), object_windows=windows,
                 params={"disc_size": Scaled(0.3), "fix_size": 0.3})
    line = json.loads((record.directory / "trials.jsonl").read_text())
    assert line["params"]["disc_size"] == {"class": "Scaled", "fields": {"factor": 0.3}}
    shown_fix, shown_gabor, shown_ring = line["stimuli"]
    assert (shown_fix["size_deg"], shown_gabor["size_deg"], shown_ring["size_deg"]) == (
        0.3, None, None)
    assert len(shown_ring["objects"]) == 4
    for drawn in shown_ring["objects"]:
        own = 0.3 * polar_of_deg(drawn["x"], drawn["y"])[0]
        assert drawn["size_deg"] == pytest.approx(own, abs=1e-12)
        assert drawn["window_deg"] == pytest.approx(1.5 * own, abs=1e-12)
    assert shown_ring["objects"][0]["size_deg"] == pytest.approx(2.4, abs=1e-12)
    # No object window: both keys still written, the window null; a size in degrees as itself.
    (alone,) = _line(tmp_path / "plain", (ring,), params={"disc_size": 1.0})
    assert [(o["size_deg"], o["window_deg"]) for o in alone["objects"]] == [(1.0, None)] * 4


def test_a_system_pause_and_resume_are_recorded_as_wl_preproc_will_read_them(tmp_path):
    """**The path, not the piece** (build E's Task 9; wl-preproc's answer of 2026-11-24): a session
    the rig paused when its display died and resumed when it was back, then paused again by the rig,
    taken over by a person and resumed by them, on an allocation with `PAUSE` and `RESUME`; and one
    without either. wl-preproc's reader of `controls.jsonl` (`wl_preproc/events/rigrecords.py`,
    `WLX_REQUIRE_PREPROC` as the other contract tests) takes every row with no problem, the rig's as
    `by_kind` `system`, `by_name` `display`, nothing else of an actor; the rig's pause with its
    `PAUSE` code and its resume with `RESUME`; a person's pause over the rig's coded as having
    strobed nothing (`event_code` null, "right as ruled", their point 4); and on the allocation
    without the codes the rig's rows coded the same way, so it times them through the clock fit."""
    try:
        from wl_preproc.events.rigrecords import read_rig_records
    except ImportError as exc:  # pragma: no cover - exercised by the CI job
        if _REQUIRED:
            raise AssertionError(
                f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc})") from exc
        pytest.skip("wl-preproc checkout not beside this repo")
    from test_display_fault import PAUSE_CODE, RESUME_CODE, _noop, _Paused, _session, _without
    from wl_xcon.link import Pause, Resume

    def read(root, session):
        records = read_rig_records(session.directory.parent)
        assert records.problems == ()
        return [(c.kind, c.by_kind, c.by_name, c.by_account, c.event_code, c.coded, c.trial_index)
                for c in records.controls]

    # 1. Coded: the rig pauses at the fault and resumes on wait 2; the second trial's display dies
    # between trials, the rig pauses, a person takes the pause over and resumes it.
    client = _noop(at=40)
    seen = [0]

    def die_after_second(condition, values, result):
        seen[0] += 1
        if seen[0] == 2:
            client.fail()

    link = _Paused(script={3: [Pause(by=Box("jake"))], 5: [Resume(by=Box("jake"))]},
                   acts={2: client.recover, 4: client.recover})
    coded = _session(tmp_path / "coded", link, client)
    coded.observe = die_after_second
    coded.run()

    assert read(tmp_path / "coded", coded) == [
        ("pause", "system", "display", None, PAUSE_CODE, True, 1),
        ("resume", "system", "display", None, RESUME_CODE, True, 1),
        ("pause", "system", "display", None, PAUSE_CODE, True, 2),
        ("pause", "box", "jake", None, None, True, 2),
        ("resume", "box", "jake", None, RESUME_CODE, True, 2),
    ]

    # 2. Unmarked: an allocation with neither code; the rig's rows strobed nothing, and say so.
    client = _noop(at=40)
    link = _Paused(acts={2: client.recover})
    unmarked = _session(tmp_path / "unmarked", link, client)
    _without(unmarked, "PAUSE", "RESUME")
    unmarked.run()

    assert read(tmp_path / "unmarked", unmarked) == [
        ("pause", "system", "display", None, None, True, 1),
        ("resume", "system", "display", None, None, True, 1),
    ]


def test_the_eye_files_are_rows_on_lines_of_their_own_and_one_map_file(tmp_path):
    """The eye-calibration block's Task 8: `eye_maps.jsonl` and `eyes_used.jsonl` take rows on
    lines of their own, a torn last line a killed process left ended first (P38); a score that is
    no number is refused rather than written as `NaN`, which no JSON reader takes; and
    `eye_calibration.yaml` is rewritten whole, or taken away where no eye is usable."""
    from wl_xcon.record import EYE_CALIBRATION, EYE_MAPS, EYES_USED

    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="ab01")
    for name in (EYE_MAPS, EYES_USED):
        (record.directory / name).write_text('{"row": "map", "version": 1}\n{"row": "ma')

    record.eye_map({"row": "map", "version": 2, "was": 1})
    record.eyes_used({"trial_number": 4, "frame": 1, "eyes": "both", "why": "start"})
    with pytest.raises(ValueError):
        record.eye_map({"row": "map", "version": 3, "miss_deg": float("nan")})

    for name, kept in ((EYE_MAPS, {"row": "map", "version": 2, "was": 1}),
                       (EYES_USED, {"trial_number": 4, "frame": 1, "eyes": "both",
                                    "why": "start"})):
        lines = (record.directory / name).read_text().splitlines()
        assert lines[1] == '{"row": "ma' and [json.loads(line) for line in lines[2:]] == [kept]
    record.eye_calibration("one: 1\n")
    record.eye_calibration("two: 2\n")
    assert (record.directory / EYE_CALIBRATION).read_text() == "two: 2\n"
    assert sorted(path.name for path in record.directory.iterdir()
                  if path.suffix == ".yaml") == [EYE_CALIBRATION]
    record.eye_calibration(None)
    assert not (record.directory / EYE_CALIBRATION).exists()


@pytest.mark.parametrize("version", [None, 0, 7])
def test_a_trial_line_names_the_eye_map_it_was_scored_through(tmp_path, version):
    """Each trial's line carries `mapping_version`: the map in force as it started, 0 with none in
    force, and null in a session with no gaze to map."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="ab01")

    record.trial(index=0, outcome="correct", params={}, run=0, position=Position.lone(1),
                 fluid_ml=0.0, last_reward_at=None, placed=(), mapping_version=version)

    line = json.loads((record.directory / "trials.jsonl").read_text())
    assert "mapping_version" in line and line["mapping_version"] == version
