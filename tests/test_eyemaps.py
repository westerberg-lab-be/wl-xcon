"""The keeper of a session's eye maps, and the maps earlier sessions left (`wl_xcon.eyemaps`).

The eye-calibration block's design, sections 3, 4, 7, 8 and 12: every map, shift and decision is a
row; the offset in force is always the net of the shifts since the last map; the eyes the tasks use
follow the maps' quality and the person's choice; and an earlier session's map is used only where
its record reads whole and the tracker, its speed, its optical setup and the setup are this one's.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from wl_xcon.actor import Box
from wl_xcon.calblock import Hold, Settings
from wl_xcon.calibration import EyeFit, EyeMap, Mapping, Model, Score
from wl_xcon.eye import SourceFacts
from wl_xcon.eyemaps import EYE_MAPS, REFUSED_EYES, EyeMaps, Origin, last, past, scored

SETTINGS = Settings()
FACTS = SourceFacts("wl-xeyes", speed_hz=500.0, optical_setup="a")
DOTS = tuple((float(x), float(y)) for x in (-8, 0, 8) for y in (-8, 0, 8))
WHO = Box("Ann")


def _map(x0: float = 0.0, y0: float = 0.0) -> EyeMap:
    return EyeMap(Model.AFFINE, (x0, 1.0, 0.0), (y0, 0.0, 1.0), 0.9, 0.1, 9)


CURVED = EyeMap(Model.SECOND_ORDER, (0.0, 1.0, 0.0, 0.01, 0.0, 0.0),
                (0.0, 0.0, 1.0, 0.0, 0.01, 0.002), 0.3, 0.05, 9)


def _fit(miss: float | None = 0.3, eye_map: EyeMap | None = None, dots: int = 9) -> EyeFit:
    """A fit off by `miss` on `dots` dots; its other kind's score is always 0.9."""
    eye_map = eye_map or _map()
    word = ("not judged" if miss is None or dots < 5 else
            "good" if miss <= 0.5 else "fair" if miss <= 1.0 else "poor")
    score = None if miss is None else Score(eye_map.model, miss,
                                            tuple((dot, miss) for dot in DOTS[:dots]))
    straight = eye_map.model is Model.AFFINE
    other = Score(Model.SECOND_ORDER if straight else Model.AFFINE, 0.9, ())
    return EyeFit(eye_map, word, score if straight else other, other if straight else score,
                  "score", (), ())


NO_FIT = EyeFit(None, "no map", None, None, "only one possible", (), ())


class _File:
    """A session's `xcon` folder under `root`, its maps written as a session will write them."""

    def __init__(self, root: Path, session: str, subject: str = "m1") -> None:
        self.directory = root / session / "xcon"
        self.directory.mkdir(parents=True)
        (self.directory / "config.json").write_text(json.dumps({"subject": subject}))
        self.path = self.directory / EYE_MAPS

    def write(self, row: dict) -> None:
        with self.path.open("a") as handle:
            # `allow_nan=False`: a row is JSON as it stands.
            handle.write(json.dumps(row, sort_keys=True, allow_nan=False) + "\n")

    def maps(self, facts: SourceFacts = FACTS, view: str = "direct") -> EyeMaps:
        return EyeMaps(facts, view, self.write, DOTS)

    def rows(self) -> list:
        return [json.loads(line) for line in self.path.read_text().splitlines()]


def _install(maps: EyeMaps, left=None, right=None, at: float = 100.0, holds=((), ())) -> None:
    maps.install((left or _fit(), right or _fit()), "a pass ended", WHO, at, 7, holds)


def _shift(maps: EyeMaps, left, right=(0.0, 0.0)) -> None:
    maps.shift(left, right, "drift", WHO, 200.0, 12, ([], []))


def _session(root: Path, session: str, x0: float = 0.0, *, subject: str = "m1",
             facts: SourceFacts = FACTS, view: str = "direct") -> _File:
    file = _File(root, session, subject)
    _install(file.maps(facts, view), _fit(eye_map=_map(x0)), _fit(eye_map=CURVED))
    return file


# ---------------------------------------------------------------------------
# The session's maps
# ---------------------------------------------------------------------------


def test_each_shift_passes_the_new_net_total():
    """`MappingLog.recenter` replaces the offset, so a shift passed alone would undo the last."""
    rows = []
    maps = EyeMaps(FACTS, "direct", rows.append, DOTS)
    assert maps.current.version == 0 and maps.quality("left") == "no map"
    _install(maps)
    assert maps.net_shift("left") == (0.0, 0.0)
    _shift(maps, (0.2, 0.0), (0.0, -0.1))
    _shift(maps, (0.1, 0.0), None)
    assert maps.net_shift("left") == pytest.approx((0.3, 0.0))
    assert maps.net_shift("right") == pytest.approx((0.0, -0.1))
    assert maps.current.offsets == (maps.net_shift("left"), maps.net_shift("right"))
    assert maps.current.degrees("left", (1.0, 1.0)) == pytest.approx((1.3, 1.0))
    assert [(row["version"], row["was"]) for row in rows] == [(1, 0), (2, 1), (3, 2)]
    assert rows[2]["left"] == {"offset": [0.1, 0.0], "net": [pytest.approx(0.3), 0.0],
                               "fixations": []}
    assert rows[2]["right"]["offset"] == [0.0, 0.0]
    _install(maps)
    assert maps.net_shift("left") == maps.net_shift("right") == (0.0, 0.0)
    assert maps.current.version == maps.log.version == 4
    assert [change.version for change in maps.log.changes] == [1, 2, 3, 4]


def test_a_shift_that_cannot_be_makes_no_version_and_no_row():
    rows = []
    maps = EyeMaps(FACTS, "direct", rows.append, DOTS)
    with pytest.raises(ValueError, match="no map"):
        _shift(maps, (0.1, 0.0))
    _install(maps)
    for bad in ((math.nan, 0.0), (0.0, math.inf)):
        with pytest.raises(ValueError, match="shift"):
            _shift(maps, bad)
    with pytest.raises(ValueError, match="no map"):
        maps.install((NO_FIT, NO_FIT), "a pass ended", None, 1.0, 1, ((), ()))
    assert maps.current.version == 1 and len(rows) == 1
    with pytest.raises(ValueError, match="not an eye"):
        maps.net_shift("middle")
    with pytest.raises(ValueError, match="not an eye"):
        maps.quality("middle")


def test_a_shift_leaves_an_eye_with_no_map_alone():
    rows = []
    maps = EyeMaps(FACTS, "direct", rows.append, DOTS)
    _install(maps, right=NO_FIT)
    _shift(maps, (0.2, 0.0), (0.2, 0.0))
    assert maps.net_shift("right") == (0.0, 0.0) and rows[1]["right"] is None
    assert rows[0]["right"]["kind"] is None and rows[0]["right"]["quality"] == "no map"


def test_the_rule_uses_good_and_fair_eyes():
    def rule(left, right, choice=None, settings=SETTINGS):
        maps = EyeMaps(FACTS, "direct", lambda row: None, DOTS)
        _install(maps, left, right)
        if choice is not None:
            maps.choose(choice, WHO, 300.0, 20, {})
        got = maps.rule(settings)
        return got.left, got.right

    good, fair, poor, worse = _fit(0.3), _fit(0.8), _fit(1.2), _fit(1.5)
    assert rule(good, fair) == (True, True)
    assert rule(good, poor) == (True, False) and rule(poor, fair) == (False, True)
    assert rule(poor, worse) == (False, False)
    assert rule(poor, worse, "anyway") == (True, False)
    assert rule(worse, poor, "anyway") == (False, True)
    # The other three choices are no leave to use a poor eye, and one good eye needs none.
    for choice in ("repeat", "simpler", "last"):
        assert rule(poor, worse, choice) == (False, False)
    assert rule(poor, good, "anyway") == (False, True)
    # On four dots or fewer a map is not judged: as poor, and worse than one that is judged.
    unjudged = _fit(0.1, dots=4)
    assert rule(unjudged, poor) == (False, False)
    assert rule(unjudged, worse, "anyway") == (False, True)
    assert rule(unjudged, NO_FIT, "anyway") == (True, False)
    assert rule(_fit(None), unjudged, "anyway") == (False, True)
    # The limits are the settings' as they stand now.
    assert rule(good, poor, settings=Settings(fair_deg=1.3)) == (True, True)
    maps = EyeMaps(FACTS, "direct", lambda row: None)
    assert (maps.rule(SETTINGS).left, maps.rule(SETTINGS).right) == (False, False)


def test_start_anyway_lasts_through_a_shift_and_not_a_new_map():
    maps = EyeMaps(FACTS, "direct", lambda row: None, DOTS)
    _install(maps, _fit(1.2), _fit(1.5))
    maps.choose("anyway", WHO, 300.0, 20, {})
    _shift(maps, (0.1, 0.0))
    assert maps.rule(SETTINGS).left
    _install(maps, _fit(1.2), _fit(1.5))
    assert not maps.rule(SETTINGS).left
    with pytest.raises(ValueError, match="'start'"):
        maps.choose("start", WHO, 300.0, 20, {})


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


def test_every_row_carries_the_speed_and_the_optical_setup(tmp_path):
    for number, (facts, speed, setup) in enumerate((
            (FACTS, 500.0, "a"), (SourceFacts("OpenIrisDPI"), "not stated", "not stated"))):
        file = _File(tmp_path, f"s{number}")
        maps = file.maps(facts)
        _install(maps)
        _shift(maps, (0.1, 0.0))
        maps.choose("anyway", None, 300.0, 20, {"left": 0.3, "right": math.nan})
        maps.note({"row": "switch", "why": "turned on", "now": True, "by": WHO, "at": 400.0,
                   "trial_number": 30})
        maps.note({"row": "setting", "name": "good_deg", "was": 0.5, "now": 0.6, "by": WHO,
                   "at": 500.0, "trial_number": 31})
        rows = file.rows()
        assert [row["row"] for row in rows] == ["map", "shift", "choice", "switch", "setting"]
        assert [row["version"] for row in rows] == [1, 2, 2, 2, 2]
        assert [row["was"] for row in rows] == [0, 1, 2, 2, 0.5]
        for row in rows:
            assert (row["source"], row["speed_hz"], row["optical_setup"], row["view"]) == (
                facts.name, speed, setup, "direct")
            assert {"at", "at_local", "trial_number", "by", "why"} <= set(row)
        assert rows[0]["by"] == {"kind": "box", "name": "Ann"} and rows[2]["by"] is None
        assert rows[0]["at_local"].endswith("local") and rows[0]["trial_number"] == 7
        # A figure that is no number is null.
        assert (rows[2]["choice"], rows[2]["scores"]) == ("anyway", {"left": 0.3, "right": None})
        assert rows[4]["name"] == "good_deg" and rows[4]["now"] == 0.6


def test_a_maps_row_has_both_scores_and_every_hold(tmp_path):
    file = _File(tmp_path, "s")
    fit = EyeFit(CURVED, "good", Score(Model.AFFINE, 0.9, ()),
                 Score(Model.SECOND_ORDER, 0.2, ()), "score", (1,), ())
    left = (Hold((0.0, 0.0), (0.1, 0.2), True, "", False, 3),
            Hold((8.0, 0.0), None, False, "half its samples lost", False, 4),
            Hold((8.0, 0.0), (math.inf, 0.0), False, "not plausible", True, 5),
            Hold((0.0, 0.0), (3.0, 3.0), True, "", False, 6))
    _install(file.maps(), fit, _fit(None), holds=(left, ()))
    row = file.rows()[0]
    assert row["why"] == "a pass ended" and row["targets"] == [list(dot) for dot in DOTS]
    eye = row["left"]
    assert (eye["kind"], eye["x"], eye["y"], eye["offset"]) == (
        "second_order", list(CURVED.x), list(CURVED.y), [0.0, 0.0])
    assert eye["quality"] == "good"
    assert eye["miss_deg"] == {"affine": 0.9, "second_order": 0.2}
    assert row["right"]["miss_deg"] == {"affine": None, "second_order": 0.9}
    assert eye["holds"] == [
        {"dot": [0.0, 0.0], "raw": [0.1, 0.2], "good": True, "why": "", "by_hand": False,
         "trial_number": 3},
        {"dot": [8.0, 0.0], "raw": None, "good": False, "why": "half its samples lost",
         "by_hand": False, "trial_number": 4},
        {"dot": [8.0, 0.0], "raw": [None, 0.0], "good": False, "why": "not plausible",
         "by_hand": True, "trial_number": 5},
        # The second good hold, which the fit left out.
        {"dot": [0.0, 0.0], "raw": [3.0, 3.0], "good": True, "why": "left out of the fit",
         "by_hand": False, "trial_number": 6}]


def test_the_dots_come_from_the_holds_where_none_were_given():
    maps = EyeMaps(FACTS, "direct", lambda row: None)
    hold = Hold((8.0, 0.0), (8.0, 0.0), True, "", False, 3)
    _install(maps, holds=((hold, hold), (Hold((0.0, 8.0), None, False, "x", False, 4),)))
    assert maps.current.targets == ((8.0, 0.0), (0.0, 8.0))


def test_an_old_map_is_scored_on_todays_holds():
    """The design's section 7, choice 3: last session's map, its shift to today's center, judged on
    today's dots; and with no hold yet it is not judged."""
    old = Mapping(5, DOTS, _map(), None, offsets=((0.6, 0.0), (0.0, 0.0)))
    assert [(fit.quality, fit.miss_deg) for fit in scored(old, ((), ()), SETTINGS)] == [
        ("not judged", None), ("no map", None)]
    holds = tuple(Hold(dot, dot, True, "", False, 1) for dot in DOTS)
    refused = Hold((0.0, 0.0), (90.0, 0.0), False, "not steady", False, 1)
    left, right = scored(old, ((*holds, refused), holds), SETTINGS)
    assert (left.quality, right.quality) == ("fair", "no map")
    assert left.miss_deg == pytest.approx(0.6, abs=0.01) and left.map == _map()
    assert scored(old, (holds[:4], ()), SETTINGS)[0].quality == "not judged"
    curved = scored(Mapping(5, DOTS, CURVED), (holds, ()), SETTINGS)[0]
    assert curved.affine is None and curved.second is not None
    # So it can be put in force like any other.
    maps = EyeMaps(FACTS, "direct", lambda row: None, DOTS)
    _install(maps, left, right)
    assert maps.rule(SETTINGS).left and not maps.rule(SETTINGS).right


# ---------------------------------------------------------------------------
# An earlier session's map
# ---------------------------------------------------------------------------


def _past(root: Path, facts: SourceFacts = FACTS, view: str = "direct", now: str = "2026-12-12_01"):
    return past(root, "m1", now, view, facts)[:2]


def test_a_past_map_is_the_newest_from_the_same_tracker_and_setup(tmp_path):
    _session(tmp_path, "2026-12-01_01", 1.0)
    _session(tmp_path, "2026-12-02_01", 2.0)
    third = _session(tmp_path, "2026-12-03_01", 3.0)
    _session(tmp_path, "2026-12-04_01", 4.0, subject="m2")
    _session(tmp_path, "2026-12-12_01", 9.0)
    (tmp_path / "notes.txt").write_text("not a session")
    (tmp_path / "2026-12-05_01").mkdir()

    mapping, session = _past(tmp_path)
    assert session == "2026-12-03_01"
    assert mapping.left == _map(3.0) and mapping.right == CURVED
    assert mapping.targets == DOTS and "2026-12-03_01" in mapping.why

    # Its shift folded in, the map a session can put in force as it is.
    maps = EyeMaps.resumed(third.directory, FACTS, "direct", third.write, DOTS)
    _shift(maps, (0.25, 0.0), (0.0, 0.5))
    _shift(maps, (0.25, 0.0))
    mapping, _ = _past(tmp_path)
    assert mapping.offsets == ((0.0, 0.0), (0.0, 0.0))
    assert mapping.left.x == (3.5, 1.0, 0.0) and mapping.right.y[0] == 0.5

    # Another tracker's, or another setup's, is in other units, or another field.
    assert _past(tmp_path, SourceFacts("OpenIrisDPI", 500.0, "a"))[0] is None
    none, why = _past(tmp_path, view="stereoscope")
    assert none is None and "direct" in why and "stereoscope" in why


def test_a_past_map_from_another_speed_or_optical_setup_is_not_used(tmp_path):
    """Review Focus 4. The lab's tracker runs at 1000 or 500 images a second."""
    _session(tmp_path, "2026-12-03_01", 3.0)
    none, why = _past(tmp_path, SourceFacts("wl-xeyes", 1000.0, "a"))
    assert none is None and "500" in why and "1000" in why and "2026-12-03_01" in why
    none, why = _past(tmp_path, SourceFacts("wl-xeyes", 500.0, "b"))
    assert none is None and "'a'" in why and "'b'" in why
    none, why = _past(tmp_path, SourceFacts("wl-xeyes", None, "a"))
    assert none is None and "not stated" in why
    assert _past(tmp_path, SourceFacts("wl-xeyes", 500, "a"))[1] == "2026-12-03_01"
    # An older one that does fit is used, past a newer that does not.
    _session(tmp_path, "2026-12-04_01", 4.0, facts=SourceFacts("wl-xeyes", 1000.0, "a"))
    assert _past(tmp_path)[1] == "2026-12-03_01"
    # Not stated matches not stated alone.
    unstated = SourceFacts("OpenIrisDPI")
    _session(tmp_path, "2026-12-05_01", 5.0, facts=unstated)
    assert _past(tmp_path, unstated)[1] == "2026-12-05_01"
    assert _past(tmp_path, SourceFacts("OpenIrisDPI", 500.0))[0] is None


def _edited(**changes):
    """Damage to a map's row: its left eye's keys changed, `...` taken out."""
    def damage(text: str) -> str:
        row = json.loads(text)
        for key, value in changes.items():
            if value is ...:
                del row["left"][key]
            else:
                row["left"][key] = value
        return json.dumps(row) + "\n"
    return damage


def _topped(**changes):
    def damage(text: str) -> str:
        row = json.loads(text)
        for key, value in changes.items():
            if value is ...:
                del row[key]
            else:
                row[key] = value
        return json.dumps(row) + "\n"
    return damage


@pytest.mark.parametrize("damage", [
    lambda text: text[: len(text) // 2],
    lambda text: text + text[: len(text) // 2],
    lambda text: text + "[1, 2]\n",
    lambda text: "[" * 100_000 + "\n",
    lambda text: text.replace('"affine"', '"affi\udcff"', 1),
    _edited(x=...), _edited(offset=...), _edited(kind=...), _edited(n_points=...),
    _edited(conditioning=...), _edited(kind="cubic"), _edited(kind=["affine"]),
    _edited(x=[math.nan, 1.0, 0.0]), _edited(x=[math.inf, 1.0, 0.0]), _edited(x=[None, 1.0, 0.0]),
    _edited(x=[1.0, 0.0]), _edited(x="abc"), _edited(y=[True, 0.0, 1.0]),
    _edited(y=[10 ** 400, 0.0, 1.0]), _edited(y=["0.0", 0.0, 1.0]),
    _edited(offset=[0.0]), _edited(offset=[math.nan, 0.0]), _edited(offset=None),
    # Its shift takes its first coefficient past a float.
    _edited(x=[1.7e308, 1.0, 0.0], offset=[1.7e308, 0.0]),
    _topped(left=...), _topped(version=...), _topped(version="1"), _topped(version=True),
    _topped(targets=...), _topped(targets=[[0.0]]), _topped(speed_hz=...), _topped(source=...),
    _topped(optical_setup=...), _topped(view=...), _topped(row=...), _topped(left=3),
    _topped(left=None, right=None), _topped(left={"kind": None}, right={"kind": None}),
    # A shift of no map, and one that takes the map past a float.
    lambda text: text.replace('"row": "map"', '"row": "shift"'),
    lambda text: _edited(x=[1.7e308, 1.0, 0.0])(text) + json.dumps({
        "row": "shift", "version": 2, "was": 1, "left": {"net": [1.7e308, 0.0]},
        "right": {"net": [0.0, 0.0]}}) + "\n",
])
def test_a_damaged_past_record_is_passed_over(tmp_path, damage):
    """Review Focus 4: the next older session's map then, or none, and it says so; never an
    exception, and never half a map."""
    file = _session(tmp_path, "2026-12-03_01", 3.0)
    file.path.write_bytes(damage(file.path.read_text()).encode("utf-8", "surrogateescape"))
    none, why = _past(tmp_path)
    assert none is None and "2026-12-03_01" in why and "damaged" in why
    _session(tmp_path, "2026-12-02_01", 2.0)
    mapping, session = _past(tmp_path)
    assert session == "2026-12-02_01" and mapping.left == _map(2.0)
    # A person reading the map in force is told of the newer one left.
    assert "2026-12-03_01" in mapping.why


def test_a_shift_whose_map_is_lost_gives_no_map(tmp_path):
    """The shift of a map no longer readable must not be put on the map before it."""
    file = _session(tmp_path, "2026-12-03_01", 3.0)
    maps = EyeMaps.resumed(file.directory, FACTS, "direct", file.write, DOTS)
    _install(maps, _fit(eye_map=_map(8.0)), _fit())
    _shift(maps, (0.5, 0.0))
    first, second, third = file.path.read_text().splitlines(keepends=True)
    for rows in (first + third, first + second[:40] + "\n" + third,
                 first + json.dumps({**json.loads(second), "left": 3}) + "\n" + third,
                 # A row of another kind says a map came between.
                 first + json.dumps({**json.loads(third), "row": "switch"}) + "\n",
                 first + second + json.dumps({**json.loads(third), "left": {"net": [None, 0]}})
                 + "\n"):
        file.path.write_text(rows)
        assert _past(tmp_path)[0] is None
        assert last(file.directory)[0] is None and last(file.directory)[1] == 3
    # Damage before a whole map does it no harm: the map's row stands alone.
    file.path.write_text(first[:40] + "\n" + second + third)
    assert _past(tmp_path)[0].left.x[0] == 8.5


def test_an_earlier_session_with_no_map_is_passed_by(tmp_path):
    _session(tmp_path, "2026-12-01_01", 1.0)
    (_File(tmp_path, "2026-12-02_01").directory / EYE_MAPS).write_text("")
    _File(tmp_path, "2026-12-03_01")
    file = _File(tmp_path, "2026-12-04_01")
    file.maps().note({"row": "setting", "name": "good_deg", "was": 0.5, "now": 0.6, "at": 1.0})
    folder = _File(tmp_path, "2026-12-05_01")
    folder.path.mkdir()
    (_File(tmp_path, "2026-12-06_01").directory / "config.json").write_text("{")
    (_File(tmp_path, "2026-12-07_01").directory / "config.json").write_text("[]")
    assert _past(tmp_path)[1] == "2026-12-01_01"


POOR = _fit(1.5)


def test_an_eye_refused_when_last_judged_is_left_out_of_the_map_carried(tmp_path):
    """The coordinator's [call] of 2026-12-23 (the design's section 3): each eye's quality is
    carried with its map, an eye refused is left out and named, and *start anyway* covers its own
    session alone."""
    file = _File(tmp_path, "2026-12-03_01")
    maps = file.maps()
    _install(maps, _fit(0.8, _map(3.0)), POOR)
    maps.choose("anyway", WHO, 300.0, 20, {})
    mapping, session, origin = past(tmp_path, "m1", "2026-12-12_01", "direct", FACTS)
    assert (mapping.left, mapping.right, session) == (_map(3.0), None, "2026-12-03_01")
    assert origin == Origin("2026-12-03_01", ("fair", "poor"))
    assert mapping.why == ("the last map of session 2026-12-03_01; the right eye is left out, its "
                           "map poor when last judged")

    # Carried, its row says where from; and a day on it is still that session's judgment.
    today = _File(tmp_path, "2026-12-04_01")
    held = today.maps()
    held.install(scored(mapping, ((), ()), SETTINGS), mapping.why, None, 1.0, None, ((), ()),
                 carried=origin)
    row = today.rows()[0]
    assert row["carried"] is True and row["carried_from"] == {
        "session": "2026-12-03_01", "left": "fair", "right": "poor"}
    assert (held.rule(SETTINGS).left, held.rule(SETTINGS).right) == (True, False)
    _shift(held, (0.5, 0.0))
    again = EyeMaps.resumed(today.directory, FACTS, "direct", today.write, DOTS)
    assert again.carried and again.origin == origin and again.rule(SETTINGS).left
    mapping, session, later = past(tmp_path, "m1", "2026-12-12_01", "direct", FACTS)
    assert (session, later) == ("2026-12-04_01", origin)
    assert mapping.left.x[0] == 3.5 and mapping.right is None
    assert "carried there from session 2026-12-03_01; the right eye is left out" in mapping.why
    # One of today's own says it comes from nowhere.
    _install(held)
    assert today.rows()[-1]["carried_from"] is None and held.origin is None


def test_the_newest_map_with_a_usable_eye_is_taken_past_a_refused_one(tmp_path):
    """In the same session first, then in an older one, and what was passed over is said."""
    _session(tmp_path, "2026-12-01_01", 1.0)
    file = _File(tmp_path, "2026-12-03_01")
    maps = file.maps()
    _install(maps, _fit(eye_map=_map(3.0)), NO_FIT)
    _shift(maps, (0.5, 0.0))
    _install(maps, POOR, _fit(None))
    mapping, session = _past(tmp_path)
    assert session == "2026-12-03_01" and mapping.left.x[0] == 3.5 and mapping.right is None
    assert ("with an eye good or fair, version 2, its last, version 3, having neither"
            in mapping.why)

    # Not one from before a row that does not read, nor one a stop left out.
    whole = file.path.read_text().splitlines(keepends=True)
    file.path.write_text("".join([*whole[:2], "{\n", whole[2]]))
    assert _past(tmp_path)[1] == "2026-12-01_01"
    file.path.write_text("".join(whole[:1]))
    maps = EyeMaps.resumed(file.directory, FACTS, "direct", file.write, DOTS)
    maps.put_back(file.maps().standing(), "stopped", None, 5.0, None)
    mapping, session = _past(tmp_path)
    assert session == "2026-12-01_01" and "ended with no map in force" in mapping.why

    # A session whose eyes were all refused, and one never judged: named, with each eye's word.
    file.path.unlink()
    _install(file.maps(), POOR, _fit(None))
    mapping, session = _past(tmp_path)
    assert session == "2026-12-01_01"
    assert (f"session 2026-12-03_01's map has {REFUSED_EYES}: the left poor, the right not judged"
            in mapping.why)


def test_a_map_from_another_tracker_is_no_map_with_a_usable_eye(tmp_path):
    """The usable one is asked for its own tracker, not the last map's."""
    _session(tmp_path, "2026-12-01_01", 1.0)
    file = _File(tmp_path, "2026-12-03_01")
    _install(file.maps(SourceFacts("another")), _fit(eye_map=_map(3.0)))
    last_map = EyeMaps.resumed(file.directory, FACTS, "direct", file.write, DOTS)
    _install(last_map, POOR, POOR)
    mapping, session = _past(tmp_path)
    assert session == "2026-12-01_01" and "the tracker 'another'" in mapping.why


def test_a_carried_row_that_does_not_say_where_from_is_carried_no_further(tmp_path):
    file = _session(tmp_path, "2026-12-03_01", 3.0)
    row = file.rows()[0]
    for said in (None, 3, {"session": 4, "left": "superb"}):
        file.path.write_text(json.dumps({**row, "carried": True, "carried_from": said}) + "\n")
        again = EyeMaps.resumed(file.directory, FACTS, "direct", file.write, DOTS)
        assert again.origin == Origin("not stated", ("not judged", "not judged"))
        assert _past(tmp_path)[0] is None


def test_a_map_put_back_keeps_where_it_was_carried_from(tmp_path):
    file = _File(tmp_path, "s")
    maps = file.maps()
    origin = Origin("2026-12-03_01", ("good", "poor"))
    maps.install((_fit(None), NO_FIT), "carried", None, 1.0, None, ((), ()), carried=origin)
    standing = maps.standing()
    _install(maps, POOR, POOR)
    maps.put_back(standing, "stopped", None, 5.0, None)
    assert file.rows()[-1]["carried_from"]["session"] == "2026-12-03_01"
    for one in (maps, EyeMaps.resumed(file.directory, FACTS, "direct", file.write, DOTS)):
        assert one.origin == origin and one.rule(SETTINGS).left


def test_with_no_earlier_map_it_says_so(tmp_path):
    for root in (tmp_path, tmp_path / "not there"):
        assert _past(root) == (None, "No earlier session of m1 left an eye map.")
    # Nor does a session that never calibrated count as a damaged one.
    _File(tmp_path, "2026-12-01_01")
    assert _past(tmp_path) == (None, "No earlier session of m1 left an eye map.")
    for day in range(2, 7):
        _session(tmp_path, f"2026-12-0{day}_01", facts=SourceFacts("another"))
    _, why = _past(tmp_path)
    assert "2026-12-06_01" in why and "2026-12-04_01" in why and "2026-12-03_01" not in why
    assert why.endswith("; and 2 older.")


def test_a_name_with_a_line_break_of_its_own_does_not_cut_a_row(tmp_path):
    file = _session(tmp_path, "2026-12-01_01", 1.0)
    row = {**file.rows()[0], "by": {"kind": "box", "name": "A\u2028B"}}
    file.path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    assert _past(tmp_path)[1] == "2026-12-01_01"


# ---------------------------------------------------------------------------
# A session resumed
# ---------------------------------------------------------------------------


def test_the_last_map_of_a_record_keeps_its_shift_apart(tmp_path):
    file = _session(tmp_path, "s", 3.0)
    assert last(tmp_path / "s" / "nothing") == (None, 0)
    maps = EyeMaps.resumed(file.directory, FACTS, "direct", file.write, DOTS)
    _shift(maps, (0.5, 0.0), (0.0, 0.25))
    mapping, highest = last(file.directory)
    assert highest == mapping.version == 2
    assert mapping.left == _map(3.0) and mapping.right == CURVED
    assert mapping.offsets == ((0.5, 0.0), (0.0, 0.25)) and mapping.targets == DOTS
    # Half a last row is the row a process died writing, which no trial cites.
    whole = file.path.read_text()
    file.path.write_text(whole + whole.splitlines()[1][:50])
    assert last(file.directory) == (mapping, 2)
    # And one damaged that the row after it shows was no new version.
    note = json.dumps({**json.loads(whole.splitlines()[1]), "row": "switch"})
    file.path.write_text(whole + "{\n" + note + "\n{")
    assert last(file.directory) == (mapping, 2)
    # Two rows that do not read may hide a version.
    file.path.write_text(whole + "{\n{")
    assert last(file.directory) == (None, 2)


def test_a_resumed_session_goes_on_from_its_record(tmp_path):
    """Review Focus 3: the map, its version, net shift and quality, and the choice made of it."""
    file = _File(tmp_path, "s")
    maps = file.maps()
    _install(maps, _fit(1.5), _fit(1.2))
    maps.choose("anyway", WHO, 300.0, 20, {})
    _shift(maps, (0.2, 0.0))
    wrote = len(file.rows())
    again = EyeMaps.resumed(file.directory, FACTS, "direct", file.write, DOTS)
    assert len(file.rows()) == wrote
    assert again.current == Mapping(2, DOTS, _map(), _map(), ((0.2, 0.0), (0.0, 0.0)), "drift")
    assert (again.quality("left"), again.net_shift("left")) == ("poor", (0.2, 0.0))
    rule = again.rule(SETTINGS)
    assert (rule.left, rule.right) == (False, True)
    _shift(again, (0.1, 0.0))
    assert again.current.version == 3
    assert again.net_shift("left") == pytest.approx((0.3, 0.0))
    assert last(file.directory)[0] == again.current

    # A word for a map that this version does not know is no judgment of it.
    row = file.rows()[0]
    other = _File(tmp_path, "t")
    other.write({**row, "left": {**row["left"], "quality": "superb", "miss_deg": {"affine": 0.1}}})
    strange = EyeMaps.resumed(other.directory, FACTS, "direct", other.write, DOTS)
    assert strange.quality("left") == "not judged" and not strange.rule(SETTINGS).left

    # With its last map unreadable it has none, and no version is given twice.
    row = file.rows()[-1]
    file.write({**row, "row": "map", "version": 9, "was": 8, "left": None})
    lost = EyeMaps.resumed(file.directory, FACTS, "direct", file.write, DOTS)
    assert lost.current.left is None and lost.quality("left") == "no map"
    _install(lost)
    assert lost.current.version == 10
    # And one with no record yet starts as a new session.
    new = EyeMaps.resumed(tmp_path / "none", FACTS, "direct", lambda row: None, DOTS)
    assert new.current.version == 0 and new.current.targets == DOTS


def test_a_reruns_choice_leaves_start_anyway_as_it_was_now_and_after_a_resume(tmp_path):
    """The eye-calibration block's plan, Task 11 (wl-xpreproc's condition, 2026-12-13): `keep_old`
    and `use_new` are written as `choice` rows, no version, and neither undoes an earlier "start
    anyway", in the session or read back after a resume; a word of neither list is still refused."""
    file = _File(tmp_path, "s")
    maps = file.maps()
    _install(maps, _fit(1.2), _fit(1.5))
    maps.choose("anyway", WHO, 300.0, 20, {})
    version = maps.current.version
    for choice in ("keep_old", "use_new"):
        maps.choose(choice, WHO, 310.0, 21, {"old": {}, "new": {}})
        assert maps.rule(SETTINGS).left, choice
        row = file.rows()[-1]
        assert (row["row"], row["choice"], row["version"]) == ("choice", choice, version)
        assert row["why"] == "a rerun's new map beside the old"
    assert maps.current.version == version
    again = EyeMaps.resumed(file.directory, FACTS, "direct", file.write, DOTS)
    assert again.rule(SETTINGS).left and again.current.version == version
    with pytest.raises(ValueError, match="'keep'"):
        maps.choose("keep", WHO, 300.0, 20, {})
