"""**Which eye map is in force after a calibration block, however it ends, and what a person is told**
(the fix wave of the eye-calibration block's whole-build review, 2026-12-23; its design §3, §7 and
§9): the block ended by hand, a pass ended by a skipped dot, a poor result's four choices, a stop
before the result is settled, an earlier map with an eye refused, and a task with no eye to use. And
the block and a rerun beside the rest of the rig: the pour wait, a pause, a token pay-out, and a
process that dies in the middle of either.

Every session here runs in the simulator."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_by_hand import CALIBRATION, DETECTION, JAKE, _bounds
from test_calibration_session import (
    DOTS, MODERATE, NEAR_AXIAL, YESTERDAY, _Desk, _eye, _poor_hook, _rows, _session_of, _then,
    _xcon, _yesterday,
)
from test_play_one_trial import SID, WALL, clocks  # noqa: F401 -- a fixture
from test_rerun import (
    _aside, _asked, _calibrated, _count_played, _lines, _ran, _task, _theirs, _wide, _Worlds,
)
from wl_xcon import calblock, simeye, taskd, welfare
from wl_xcon.bounds import Ceiling
from wl_xcon.calibration import Model
from wl_xcon.eyemaps import EYE_MAPS
from wl_xcon.link import BY_HAND, EyeCommand, Pause, PayOut, Resume, Stop
from wl_xcon.taskd import RunSpec, Session

EYES = ("left", "right")


def _set(name: str, value: float) -> EyeCommand:
    return EyeCommand(by=JAKE, act="set", name=name, value=value)


def _choose(choice: str) -> EyeCommand:
    return EyeCommand(by=JAKE, act="choose", choice=choice)


def _maps(root: Path) -> list[dict]:
    return [row for row in _rows(root, EYE_MAPS) if row["row"] == "map"]


def _codes(root: Path) -> list[str]:
    return [row["code"] for row in _rows(root, "warnings.jsonl")]


def _warned(root: Path, code: str) -> str:
    (detail,) = [row["detail"] for row in _rows(root, "warnings.jsonl") if row["code"] == code]
    return detail


def _outcomes(root: Path, run: int) -> set:
    return {line["outcome"] for line in _lines(root, run)}


def _place(line: dict) -> tuple:
    return line["params"]["target_x"], line["params"]["target_y"]


def _once(when, *commands):
    """A hook that sends `commands` at the first drain where `when(session, block)` holds."""
    sent = []

    def hook(session, where):
        block = session._block
        if where != "drain" or block is None or sent or not when(session, block):
            return []
        sent.append(True)
        return list(commands)

    return hook


def _held(block) -> int:
    return sum(dot.left for dot in block.chooser.dots())


# --- The block ended by hand, or by a skipped dot ------------------------------------------------


@pytest.mark.parametrize("usual", [True, False], ids=["usual", "first"])
@pytest.mark.parametrize("held", [8, 18])
def test_end_now_puts_the_map_of_its_holds_in_force(tmp_path, monkeypatch, usual, held):
    """§3, *End now and use this map*, after 8 or 18 good holds of the left eye, on a usual day and
    a first one: the map of those holds is in force as the run ends, each of them in its row, and
    no result is called poor that the map does not deserve."""
    if usual:
        _yesterday(tmp_path, monkeypatch)
    seen = {}
    hook = _once(lambda session, block: _held(block) >= held, EyeCommand(by=JAKE, act="end"))

    def ending(session, where):
        sent = hook(session, where)
        if sent:
            seen["fits"] = session._block.chooser.fits()
            seen["holds"] = [sum(hold.good for hold in eye)
                             for eye in session._block.chooser.holds()]
        block = session._block
        assert where != "idle" or block is None or not block.awaiting, "a poor result that is not"
        return sent

    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(ending))
    session.run()

    assert {fit.quality for fit in seen["fits"]} <= {"good", "fair"}
    assert session.stop_kind == "completed" and "ended by hand" in session.stopped_because
    last = _maps(tmp_path)[-1]
    assert last["version"] == session.eyemaps.current.version and "ended by hand" in last["why"]
    for which, count, fit in zip(EYES, seen["holds"], seen["fits"]):
        assert sum(hold["good"] for hold in last[which]["holds"]) == count >= held - 1
        assert last[which]["quality"] == session.eyemaps.quality(which) == fit.quality
        assert getattr(session.eyemaps.current, which) == fit.map
    assert session.eye_frame.used == "both"
    made = [[row[which]["holds"] for which in EYES] for row in _maps(tmp_path)]
    assert all(one != after for one, after in zip(made, made[1:])), "one map put in force twice"


def test_end_now_with_a_stop_beside_it_still_uses_the_map(tmp_path, monkeypatch):
    """Ended and stopped at one boundary: the holds are not lost with the stop."""
    hook = _once(lambda session, block: _held(block) >= 8, EyeCommand(by=JAKE, act="end"),
                 Stop(by=JAKE))
    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook))
    session.run()

    assert session.stop_kind == "operator"
    assert "ended by hand" in _maps(tmp_path)[-1]["why"]
    assert sum(hold["good"] for hold in _maps(tmp_path)[-1]["left"]["holds"]) >= 8
    assert session.eye_frame.used == "both"


def test_a_passs_last_dot_skipped_still_puts_its_map_in_force(tmp_path, monkeypatch):
    """The last dot of the first ordinary pass skipped: the pass's map is in force from the next
    trial, not a pass later."""
    skipped = []

    def hook(session, where):
        block = session._block
        if where != "drain" or block is None or skipped:
            return []
        chooser = block.chooser
        if chooser.passes or chooser._rough or len(chooser._queue) != 1:
            return []
        skipped.append(chooser._queue[0])
        skipped.append(len(_rows(tmp_path, "trials.jsonl")))
        return [EyeCommand(by=JAKE, act="skip", dot=chooser._queue[0])]

    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(hook))
    session.run()

    trials = _rows(tmp_path, "trials.jsonl")
    maps = _maps(tmp_path)
    at = [row["why"] for row in maps].index("the end of the calibration block's pass 1")
    rough, first = maps[at - 1], maps[at]
    assert [line["mapping_version"] for line in trials[skipped[1] - 1:skipped[1] + 1]] == [
        rough["version"], first["version"]]
    assert first["trial_number"] == trials[skipped[1] - 1]["trial_number"]


# --- A poor result's choices ---------------------------------------------------------------------


def test_a_repeat_shows_the_missing_and_worst_dots_and_keeps_the_holds(tmp_path, monkeypatch):
    """§7, choice 1: a block that ends on limits its maps cannot meet, then *Repeat*: the dots
    shown are the 6 the maps miss by most, no other, since every dot has its holds (those short of
    them are `tests/test_calblock.py`'s); no hold made is dropped; no dot takes more than the block's own number of good holds more, 2 here; and it is judged again."""
    state = {}

    def hook(session, where):
        block = session._block
        if "set" not in state:
            state["set"] = True
            return [_set("good_deg", 0.001), _set("fair_deg", 0.002), _set("holds_per_dot", 2)]
        if where != "idle" or block is None or not block.awaiting:
            return []
        if "dots" not in state:
            chooser = block.chooser
            state["dots"] = {dot.dot: dot for dot in chooser.dots()}
            state["holds"] = chooser.holds()
            state["miss"] = chooser._misses()
            state["trials"] = len(_rows(tmp_path, "trials.jsonl"))
            return [_choose("repeat")]
        state["after"] = block.chooser.holds()
        return [_choose("anyway")]

    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(hook))
    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    miss = state["miss"]
    worst = set(sorted(miss, key=lambda dot: -miss[dot])[:6])
    shown = [_place(line) for line in _rows(tmp_path, "trials.jsonl")[state["trials"]:]]
    assert set(shown) == worst and len(state["dots"]) == 19
    for before, after in zip(state["holds"], state["after"]):
        assert after[:len(before)] == before, "a hold made before the repeat was dropped"
        more = [hold.dot for hold in after[len(before):] if hold.good]
        assert more and max(more.count(dot) for dot in worst) <= 2
    last = _maps(tmp_path)[-1]
    assert [len(last[which]["holds"]) for which in EYES] == [len(eye) for eye in state["after"]]
    assert [row["choice"] for row in _rows(tmp_path, EYE_MAPS) if row["row"] == "choice"] == [
        "repeat", "anyway"]


def _good_limits(state: dict, session, where):
    """Every map called poor until the result waits, then the limits put back as they start."""
    block = session._block
    if "set" not in state:
        state["set"] = True
        return [_set("good_deg", 0.001), _set("fair_deg", 0.002)]
    if where == "idle" and block is not None and block.awaiting:
        state["waits"] = state.get("waits", 0) + 1
        if state["waits"] == 1:
            return [_set("fair_deg", 1.0), _set("good_deg", 0.5)]
    return []


def test_last_sessions_map_is_shifted_and_then_scored(tmp_path, monkeypatch):
    """§7, choice 3: yesterday's map, off by 1.5°, is poor as it lies and good on today's dots once
    shifted to today's center. The screen offers it with the eyes it would really give, and chosen
    it goes in force good, both eyes used by the next task."""
    _yesterday(tmp_path, monkeypatch, off=(1.5, 0.0))
    state = {}

    def hook(session, where):
        sent = _good_limits(state, session, where)
        if state.get("waits") == 3 and "offered" not in state:
            state["offered"] = {choice: (eyes, said)
                                for choice, eyes, said in session.eye_frame.choices}
            return [_choose("last")]
        return sent

    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(hook))
    session.run()

    eyes, said = state["offered"]["last"]
    assert eyes == "both" and "good" in said and "poor" not in said
    rows = _rows(tmp_path, EYE_MAPS)
    at = [row["row"] for row in rows].index("choice")
    chosen, shift = rows[at + 1], rows[at + 2]
    assert chosen["row"] == "map" and shift["row"] == "shift"
    for which in EYES:
        assert chosen[which]["quality"] == session.eyemaps.quality(which) == "good"
        assert max(chosen[which]["miss_deg"].values(), key=lambda one: one or 0.0) < 0.5
        assert shift[which]["net"][0] == pytest.approx(-1.5, abs=0.5)
    _then(session, DETECTION)
    assert session.eye_frame.used == "both" and "no eye in use" not in _codes(tmp_path)
    assert "tracker_lost" not in _outcomes(tmp_path, 1)


@pytest.mark.parametrize("then", ["anyway", None], ids=["then-anyway", "good-by-itself"])
def test_a_kind_of_map_picked_while_a_poor_result_waits_is_used(tmp_path, monkeypatch, then):
    """The review's M1: the left eye's other kind of map, picked while the result waits, is put in
    force and judged. Still poor, it waits on for the choice, *Start anyway* here; and with the
    limits put back meanwhile the result is poor no more, so the block ends."""
    state = {}

    def hook(session, where):
        block = session._block
        if then is None:
            sent = _good_limits(state, session, where)
        else:
            sent = [] if "set" in state else [_set("good_deg", 0.001), _set("fair_deg", 0.002)]
            state["set"] = True
            state["waits"] = state.get("waits", 0) + (
                where == "idle" and block is not None and bool(block.awaiting))
        if state.get("waits") == 2 and "asked" not in state:
            was = session.eyemaps.current.left.model
            state["asked"] = (Model.AFFINE if was is Model.SECOND_ORDER else Model.SECOND_ORDER)
            return [EyeCommand(by=JAKE, act="kind", eye="left", kind=state["asked"].value)]
        if state.get("waits") == 4 and then:
            return [_choose(then)]
        assert state.get("waits", 0) < 8, "it still waits"
        return sent

    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(hook))
    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    assert session.eyemaps.current.left.model is state["asked"]
    picked = _maps(tmp_path)[-1]
    assert picked["why"] == "a kind of map picked of a poor result"
    assert picked["by"]["name"] == "jake"
    chosen = [row["choice"] for row in _rows(tmp_path, EYE_MAPS) if row["row"] == "choice"]
    assert chosen == ([then] if then else [])
    if then is None:
        assert session.eye_frame.used == "both"


# --- No eye in use -------------------------------------------------------------------------------


def test_a_task_after_a_choice_that_leaves_no_eye_is_warned_of(tmp_path, monkeypatch):
    """§7: the simpler map chosen and still poor, so the tasks use no eye. The next task runs, and
    its warning says why, what will happen and what to do."""
    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(_poor_hook("simpler")[0]))
    session.run()
    assert session.stop_kind == "completed" and session.eyemaps.left_out is None
    _then(session, DETECTION)

    assert session.eye_frame.used == "none"
    assert _outcomes(tmp_path, 1) == {"tracker_lost"}
    said = _warned(tmp_path, "no eye in use")
    assert said.startswith(f"{DETECTION} starts with no eye in use: the left eye's map is poor and "
                           f"the right eye's map is poor. ")
    assert "every trial will end as a lost tracker" in said and "Run the calibration block" in said


def test_a_run_left_with_no_eye_in_its_middle_is_warned_of_once(tmp_path, monkeypatch):
    """A limit tightened in the middle of a task takes both eyes away: said at that boundary, once,
    the run going on; and again only after an eye was back."""
    values = {2: 0.002, 5: 1.0, 8: 0.002}

    def hook(session, where):
        if where != "drain" or session.run_index != 1:
            return []
        fair = values.pop(len(_lines(tmp_path, 1)), None)
        if fair is None:
            return []
        good = _set("good_deg", min(fair, 0.5) / 2)
        return [good, _set("fair_deg", fair)] if fair < 0.5 else [_set("fair_deg", fair), good]

    link = _Desk()
    session = _session_of(tmp_path, monkeypatch, _wide(), link)
    session.run()
    link.hook = hook
    _then(session, DETECTION, trials=12)

    lost = [line["outcome"] == "tracker_lost" for line in _lines(tmp_path, 1)]
    assert lost == [False] * 2 + [True] * 3 + [False] * 3 + [True] * 4
    said = [text for kind, _, _, text in session._controls
            if kind == "warning" and text.startswith("no eye in use")]
    assert len(said) == 2 and said[0].startswith(f"no eye in use: {DETECTION} goes on with")


def test_a_task_reads_gaze_by_its_guards_or_what_one_is_timed_from():
    """Only such a task is warned that no eye is in use: a task on a lever alone needs none."""
    from wl_xcon.task import After, Exited
    from wl_xcon.taskd import _load_task, _reads_gaze

    def of(*guards):
        state = SimpleNamespace(go=[SimpleNamespace(guard=guard) for guard in guards])
        return SimpleNamespace(structures={"a": SimpleNamespace(states=[state])})

    assert _reads_gaze(_load_task(Path(DETECTION)))
    assert not _reads_gaze(of(After(1.0))) and not _reads_gaze(of())
    assert _reads_gaze(of(After(1.0), Exited("fix")))
    assert _reads_gaze(of(After(1.0, since=Exited("fix"))))


# --- A stop before the result is settled ---------------------------------------------------------


def _fails(session) -> None:
    raise RuntimeError("the pump will not answer")


@pytest.mark.parametrize("usual", [True, False], ids=["usual", "first"])
@pytest.mark.parametrize("how", ["button", "limit", "error"])
def test_a_stop_that_leaves_no_usable_eye_puts_the_map_before_the_block_back(
        tmp_path, monkeypatch, how, usual):
    """§7: a pass came out poor and the run stops before the block ends, by the button, a limit or
    an error. The map from before the block is back in force, recorded and said: yesterday's, as
    shifted to today's center, which the next task uses; or on a first day none, which it says."""
    if usual:
        _yesterday(tmp_path, monkeypatch)
    poor, _ = _poor_hook()
    stopped = []

    def hook(session, where):
        sent = poor(session, where)
        block = session._block
        if block is not None and block.chooser.passes >= 1 and not stopped:
            stopped.append(session.eyemaps.current.version)
            if how == "button":
                sent = [*sent, Stop(by=JAKE)]
            elif how == "limit":
                session.wall_clock = lambda: WALL + 40_000.0 + session.now()
            else:
                _fails(session)
        return sent

    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(hook))
    if how == "error":
        with pytest.raises(RuntimeError, match="pump"):
            session.run()
    else:
        session.run()
        assert "it is left out" in session.stopped_because
    assert session.stop_kind == {"button": "operator", "limit": "limit", "error": "fault"}[how]
    row = _rows(tmp_path, EYE_MAPS)[-1]
    assert row["row"] == "unused" and row["left_out"] == stopped[0]
    assert session.eye_frame.used == ("both" if usual else "none")
    if how != "button":
        return
    _then(session, DETECTION)
    assert _codes(tmp_path) == ["eyes not calibrated", "eye map left out",
                                *([] if usual else ["no eye in use"])]
    assert (_outcomes(tmp_path, 1) == {"tracker_lost"}) is not usual


def test_a_stop_with_an_eye_the_tasks_can_use_keeps_the_blocks_map(tmp_path, monkeypatch):
    """A stop after a good pass leaves today's map in force: nothing is put back."""
    hook = _once(lambda session, block: block.chooser.passes >= 1, Stop(by=JAKE))
    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(hook))
    session.run()
    assert _rows(tmp_path, EYE_MAPS)[-1]["row"] == "map" and session.eyemaps.left_out is None
    assert session.eye_frame.used == "both"


# --- An earlier map with an eye refused ----------------------------------------------------------


def _day(root: Path, monkeypatch, session_id: str, hook=None, *, eye=None, task=CALIBRATION,
         **over) -> Session:
    """One day's session of the animal, run to its end."""
    session = _session_of(root, monkeypatch, eye or _eye(seed=5), _Desk(hook), task=task,
                          session_id=session_id, **over)
    session.run()
    return session


def test_a_map_neither_eye_of_which_was_usable_is_passed_over_for_an_older_one(
        tmp_path, monkeypatch):
    """[call] of 2026-12-23: two days ago the map was good; yesterday both eyes were poor and a
    person started anyway. Today starts on the map of two days ago, its warning naming that day."""
    older = "2027-01-12_01"
    _day(tmp_path, monkeypatch, older)
    yesterday = _day(tmp_path, monkeypatch, YESTERDAY, _poor_hook("anyway")[0])
    assert yesterday.eye_frame.used in EYES
    # Yesterday itself began on the older map; its own is the poor one.
    today = _day(tmp_path, monkeypatch, SID, eye=_wide(), task=DETECTION, trials=4)

    (carried,) = _rows(tmp_path, EYE_MAPS)
    assert carried["carried_from"] == {"session": older, "left": "good", "right": "good"}
    assert today.eye_frame.used == "both"
    assert f"judged in session {older}, not yet shifted" in _warned(tmp_path,
                                                                    "eyes not calibrated")
    assert "tracker_lost" not in _outcomes(tmp_path, 0)


def test_with_no_usable_earlier_map_there_is_none_and_the_warnings_say_so(tmp_path, monkeypatch):
    """Yesterday, the first session, ended poor and started anyway: that choice was yesterday's
    alone. Today has no map, and its warnings say why and what follows."""
    _day(tmp_path, monkeypatch, YESTERDAY, _poor_hook("anyway")[0])
    today = _day(tmp_path, monkeypatch, SID, eye=_wide(), task=DETECTION, trials=4)

    assert today.eyemaps.current.version == 0 and today.eye_frame.used == "none"
    assert _codes(tmp_path) == ["eyes not calibrated", "eye map setup", "no eye in use"]
    assert (f"session {YESTERDAY}'s map has no eye good or fair when it was last judged: the left "
            f"poor, the right poor") in _warned(tmp_path, "eye map setup")
    assert "no eye has a map" in _warned(tmp_path, "no eye in use")


def test_a_rough_map_is_not_carried(tmp_path, monkeypatch):
    """Yesterday stopped after three key presses, on a rough map no task may use."""
    hook = _once(lambda session, block: session.eyemaps.current.version >= 1, Stop(by=JAKE))
    _day(tmp_path, monkeypatch, YESTERDAY, hook)
    today = _day(tmp_path, monkeypatch, SID, eye=_wide(), task=DETECTION, trials=2)
    assert today.eyemaps.current.version == 0 and today.eye_frame.used == "none"


def test_an_eye_refused_yesterday_is_left_out_today_and_named(tmp_path, monkeypatch):
    """Yesterday's right eye was poor beside a good left one: today's tasks use the left alone, the
    warning naming the eye left out; and a second day on the same map says the same."""
    yesterday = _day(tmp_path, monkeypatch, YESTERDAY)
    maps = yesterday.eyemaps
    from test_calibration_session import _fit_of
    from wl_xcon.eyemaps import EyeMaps
    from wl_xcon.record import SessionRecord

    record = SessionRecord.__new__(SessionRecord)
    record.directory, record.keeper = _xcon(tmp_path, YESTERDAY), None
    again = EyeMaps.resumed(record.directory, maps.facts, maps.view, record.eye_map, DOTS)
    again.install((_fit_of(maps.current, "left", "good"), _fit_of(maps.current, "right", "poor")),
                  "a test's", None, WALL, None, ((), ()))
    for day in (SID, "2027-01-15_01"):
        session = _day(tmp_path, monkeypatch, day, eye=_wide(), task=DETECTION, trials=3)
        assert session.eye_frame.used == "left" and session.eyemaps.current.right is None
        rows = [json.loads(line) for line in
                (_xcon(tmp_path, day) / "warnings.jsonl").read_text().splitlines()]
        assert [row["code"] for row in rows] == ["eyes not calibrated"]
        assert (f"map 1, judged in session {YESTERDAY}, not yet shifted to today's center; the "
                f"right eye is left out, its map poor when last judged; run") in rows[0]["detail"]


# --- The shift to today's center -----------------------------------------------------------------


def test_the_center_shift_is_never_taken_from_a_refused_eye(tmp_path, monkeypatch):
    """§3: the first center hold of a usual day, the right eye's samples refused: the left eye's
    map is shifted by it and the right eye's is not, though the right eye gave a reading."""
    _yesterday(tmp_path, monkeypatch, off=(3.0, -2.0))
    original = calblock.judge

    def judged(samples, which, *given):
        one = original(samples, which, *given)
        return one if which == "left" else calblock.Judged(False, one.raw, "not steady",
                                                           one.valid_share, one.no_signal)

    monkeypatch.setattr(calblock, "judge", judged)
    hook = _once(lambda session, block: block.shifted, Stop(by=JAKE))
    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(hook))
    session.run()

    (shift,) = [row for row in _rows(tmp_path, EYE_MAPS) if row["row"] == "shift"]
    assert shift["left"]["offset"] == pytest.approx([-3.0, 2.0], abs=0.5)
    assert shift["right"]["offset"] == [0.0, 0.0] and shift["right"]["fixations"] == []


def test_todays_own_map_is_not_shifted_by_a_late_first_center_hold(tmp_path, monkeypatch):
    """The center skipped until today's first pass is in force, then shown again: the shift is for
    the map an earlier session left, and today's was made on today's dots."""
    _yesterday(tmp_path, monkeypatch, off=(1.0, 0.0))
    center = (0.0, 0.0)
    skip = _once(lambda session, block: True, EyeCommand(by=JAKE, act="skip", dot=center))
    show = _once(lambda session, block: block.chooser.passes == 1,
                 EyeCommand(by=JAKE, act="repeat", dot=center))
    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(
        lambda session, where: [*skip(session, where), *show(session, where)]))
    session.run()
    assert session.stop_kind == "completed", session.stopped_because
    assert center in [_place(line) for line in _rows(tmp_path, "trials.jsonl")]
    assert "shift" not in [row["row"] for row in _rows(tmp_path, EYE_MAPS)]


# --- Beside the rest of the rig ------------------------------------------------------------------


class _Clock:
    """The pour wait's clock: moved only by the wait's own `idle`."""

    def __init__(self) -> None:
        self.t = 1_000.0

    def __call__(self) -> float:
        return self.t

    def idle(self, seconds: float) -> None:
        self.t += seconds


def _paced(session) -> list:
    """`session`'s pump pouring at a pace: what it still owes as each trial's world is made, with
    whether the trial is a dot's."""
    clock = _Clock()
    pump = welfare.Simulated(pace_s_per_dose=0.4, ml_per_dose=0.05, clock=clock)
    session.pump = session.welfare.pump = pump
    session.pour_clock, session.pour_idle = clock, clock.idle
    owed = []
    world = session.world

    class Paced:
        facts = world.facts

        def __call__(self, trial, values, index, **given):
            owed.append(("cal_window" in values, pump.pouring_s()))
            return world(trial, values, index, **given)

    session.world = Paced()
    return owed


def test_a_blocks_dots_wait_for_the_pour(tmp_path, monkeypatch):
    """The reward structure's item 11 in a calibration block: no dot is shown until the last one's
    reward has poured, and each line says how long it waited."""
    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk())
    owed = _paced(session)
    session.run()
    assert len(owed) > 19 and {left for _, left in owed} == {0.0}
    lines = _rows(tmp_path, "trials.jsonl")
    for before, line in zip(lines, lines[1:]):
        assert (line["pour_wait_s"] > 0.0) == (before["fluid_ml"] > 0.0)


def test_a_reruns_dots_wait_for_the_pour(tmp_path, monkeypatch):
    """And in a rerun: its first dot for the task's last reward, the task's next trial for its
    last dot's."""
    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch, _asked(4))
    owed = _paced(session)
    _ran(session, _task(tmp_path))
    assert sum(dot for dot, _ in owed) == 19 and {left for _, left in owed} == {0.0}
    lines = _lines(tmp_path)
    for before, line in zip(lines, lines[1:]):
        assert (line["pour_wait_s"] > 0.0) == (before["fluid_ml"] > 0.0)


def test_a_pause_in_a_block_holds_and_resumes_at_the_next_dot(tmp_path, monkeypatch):
    """A pause between two dots: no trial and no pay while it holds, a press of the key then pays
    nothing, and the block goes on to its end."""
    state = {"waits": 0}

    class Pressed(_Desk):
        def idle(self, timeout: float) -> int:
            return super().idle(timeout) or BY_HAND

    def hook(session, where):
        lines = len(_rows(tmp_path, "trials.jsonl"))
        if where == "drain" and lines == 7 and "at" not in state:
            state["at"] = (lines, session.welfare.commanded)
            return [Pause(JAKE)]
        if where == "idle":
            state["waits"] += 1
            assert (lines, session.welfare.commanded) == state["at"]
            if state["waits"] == 3:
                return [Resume(JAKE)]
        return []

    session = _session_of(tmp_path, monkeypatch, _wide(), Pressed(hook))
    session.run()
    assert state["waits"] >= 3
    assert session.stop_kind == "completed" and session.eye_frame.used == "both"
    lines = _rows(tmp_path, "trials.jsonl")
    assert sum(line["fluid_ml"] for line in lines) == pytest.approx(session.welfare.commanded)


#: A correct trial gains a token, exchanged for fluid only by a person's pay-out here.
TOKENS = '''
from wl_xcon.photometry import Gray
from wl_xcon.task import EveryN, Polar, Rewards, Size, TokenExchange, TokenLook, Tokens
TASK = _dataclasses.replace(
    TASK, rewards=Rewards("animal", (Size("reward_correct"), Size("reward_token")),
                          "reward_correct"),
    tokens=Tokens(gain={"correct": 1}, loss={}, max_balance=30, debt=False,
                  triggers=(EveryN(1000),), exchange=TokenExchange("reward_token", True),
                  look=TokenLook("disc", Gray(40.0), Polar(10.0, 270.0), 0.8, 1.2),
                  debt_warn_trials=20))
'''


def _token_bounds():
    bounds = _bounds()
    bounds.ceilings["reward_token"] = Ceiling(value=0.01, maximum=0.40, unit="mL")
    return bounds


def test_a_token_pay_out_in_a_rerun_pays_from_the_runs_own_table(tmp_path, monkeypatch):
    """Paused between a rerun's dots, a person pays out the run's tokens: every one is spent once,
    from the run's own size table -- the dots' has no exchange -- the task goes on from a balance
    of zero, and the fluid is on the session's total."""
    monkeypatch.setattr("test_calibration_session._bounds", _token_bounds)
    _count_played(monkeypatch)
    asked = _asked(12)
    state = {"waits": 0}

    def hook(session, where):
        out = list(asked(session, where))
        block = session._block
        if (where == "drain" and block is not None and block.aside and "balance" not in state
                and len(_aside(_lines(tmp_path))) == 4):
            state["balance"] = session.bank.balance
            state["table"] = session.table
            out.append(Pause(JAKE))
        if where == "idle":
            state["waits"] += 1
            if state["waits"] == 2:
                out.append(PayOut(by=JAKE))
            if state["waits"] == 4:
                out.append(Resume(JAKE))
        return out

    session = _calibrated(tmp_path, monkeypatch, hook)
    task = Path(_task(tmp_path))
    task.write_text(task.read_text() + TOKENS)
    _ran(session, str(task))

    (paid,) = [row for row in _rows(tmp_path, "controls.jsonl") if row["kind"] == "payout"]
    assert not [row for row in _rows(tmp_path, "controls.jsonl") if row["kind"] == "payout_refused"]
    assert state["balance"] > 0 and (paid["spent"], paid["kept"]) == (state["balance"], 0)
    assert paid["size"] == "reward_token" and paid["ml"] == pytest.approx(0.01 * state["balance"])
    assert "reward_correct" in state["table"].sizes, "the dot's own table is still in force"
    lines = _lines(tmp_path)
    assert len(_aside(lines)) == 19
    assert _theirs(lines)[12]["tokens"]["start"] == 0
    every = sum(line["fluid_ml"] for line in _rows(tmp_path, "trials.jsonl"))
    assert session.welfare.commanded == pytest.approx(every + paid["ml"])


def test_a_token_pay_out_in_a_block_is_refused_and_pays_nothing(tmp_path, monkeypatch):
    """The block declares no tokens: a pay-out sent in its pause is refused, saying so."""
    state = {"waits": 0}

    def hook(session, where):
        if where == "drain" and len(_rows(tmp_path, "trials.jsonl")) == 6 and "was" not in state:
            state["was"] = session.welfare.commanded
            return [Pause(JAKE)]
        if where == "idle":
            state["waits"] += 1
            if state["waits"] == 2:
                return [PayOut(by=JAKE)]
            if state["waits"] == 4:
                assert session.welfare.commanded == state["was"]
                return [Resume(JAKE)]
        return []

    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(hook))
    session.run()
    (refused,) = [row for row in _rows(tmp_path, "controls.jsonl")
                  if row["kind"] == "payout_refused"]
    assert "declares no tokens" in refused["reason"] and session.stop_kind == "completed"


# --- A process that dies in the middle -----------------------------------------------------------


def _dies(root: Path, when):
    """A hook that kills the process at the first drain where `when(session)` holds: its record is
    kept as it stood then, whatever this process writes as it unwinds."""
    kept = root / "as-it-died"

    def hook(session, where):
        if where == "drain" and not kept.exists() and when(session):
            shutil.copytree(_xcon(root), kept)
            raise KeyboardInterrupt
        return []

    return hook


def _resumes(root: Path, first, world=None) -> Session:
    """The session resumed by another process an hour on, from the record as it stood."""
    from wl_xcon import simulate
    from wl_xcon.resume import read

    shutil.rmtree(_xcon(root))
    shutil.copytree(root / "as-it-died", _xcon(root))
    paid = sum(line["fluid_ml"] for line in _rows(root, "trials.jsonl"))
    second = Session(first.spec, card=first.card, pump=first.pump, link=_Desk(), service=True)
    second.link.session = second
    second.wall_clock = lambda: WALL + 3600.0 + second.now()
    restored = read(_xcon(root), WALL)
    assert restored.commanded == pytest.approx(paid) and paid > 0.0
    second.resume(restored, by=JAKE, how="test")
    second.world = world or simulate.agent(simulate.Subject(seed=1), _wide(11),
                                           first.spec.frame_period)
    return second


def _started(root: Path, monkeypatch, when) -> Session:
    first = _session_of(root, monkeypatch, _wide(), _Desk(_dies(root, when)))
    with pytest.raises(KeyboardInterrupt):
        first.run()
    return first


def test_a_session_that_died_in_mid_block_goes_on_with_the_blocks_map(tmp_path, monkeypatch):
    """Killed in the second pass, a good map in force: the resumed session's task uses it, the
    fluid paid is counted, and another block runs to its end above every earlier version."""
    first = _started(tmp_path, monkeypatch, lambda session: session._block is not None
                     and session._block.chooser.passes >= 1
                     and len(_rows(tmp_path, "trials.jsonl")) > 26)
    second = _resumes(tmp_path, first)
    before = _maps(tmp_path)[-1]["version"]
    second.run(RunSpec(task=DETECTION, trials=3, seed=3, values={}))
    assert second.eye_frame.used == "both" and second.eyemaps.current.version == before
    assert {line["mapping_version"] for line in _lines(tmp_path, 1)} == {before}
    assert "no eye in use" not in _codes(tmp_path)
    second.run(RunSpec(task=CALIBRATION, trials=1000, seed=4, values={}))
    assert second.stop_kind == "completed" and _maps(tmp_path)[-1]["version"] > before
    assert second.eye_frame.used == "both"


def test_a_session_that_died_on_a_rough_map_warns_and_calibrates_again(tmp_path, monkeypatch):
    """Killed just after the first rough map, which no task may use: the resumed session's task is
    warned that no eye is in use, and its next block ends good."""
    first = _started(tmp_path, monkeypatch,
                     lambda session: session.eyemaps.current.version >= 1)
    second = _resumes(tmp_path, first)
    second.run(RunSpec(task=DETECTION, trials=3, seed=3, values={}))
    assert second.eye_frame.used == "none" and _outcomes(tmp_path, 1) == {"tracker_lost"}
    assert "the left eye's map is not judged" in _warned(tmp_path, "no eye in use")
    second.run(RunSpec(task=CALIBRATION, trials=1000, seed=4, values={}))
    assert second.stop_kind == "completed" and second.eye_frame.used == "both"


def test_a_session_that_died_before_its_block_still_uses_the_carried_map(tmp_path, monkeypatch):
    """Killed in the first task of a usual day, before any block: the resumed session still uses
    the map it was carried, both eyes, still says it is not today's, and a map put in force and
    then resumed from keeps where it came from."""
    _yesterday(tmp_path, monkeypatch)
    first = _session_of(tmp_path, monkeypatch, _wide(), _Desk(_dies(
        tmp_path, lambda session: len(_lines(tmp_path, 0)) == 3
        and session.welfare.commanded > 0.0)), task=DETECTION, trials=9)
    with pytest.raises(KeyboardInterrupt):
        first.run()
    second = _resumes(tmp_path, first)
    second.run(RunSpec(task=DETECTION, trials=3, seed=3, values={}))
    assert second.eyemaps.carried and second.eyemaps.origin.session == YESTERDAY
    assert second.eye_frame.used == "both"
    assert _codes(tmp_path) == ["eyes not calibrated"]
    assert "tracker_lost" not in _outcomes(tmp_path, 1)


def test_a_session_that_died_in_mid_rerun_goes_back_to_its_block(tmp_path, monkeypatch):
    """Killed after five of a rerun's dots, at the task's trial 12 of the 40 its block owes: the
    resumed run plays the 28 left on the map from before the rerun, the dots' fluid counted once
    and no new map waiting."""
    _count_played(monkeypatch)
    asked = _asked(12)
    dies = _dies(tmp_path, lambda session: session._block is not None and session._block.aside
                 and len(_aside(_lines(tmp_path))) == 5)
    first = _calibrated(tmp_path, monkeypatch,
                        lambda session, where: [*dies(session, where), *asked(session, where)])
    task = _task(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        _ran(first, task)
    version = _maps(tmp_path)[-1]["version"]
    second = _resumes(tmp_path, first, _Worlds(_wide(), first.spec.frame_period))
    _ran(second, task)
    lines = _lines(tmp_path, 2)
    assert len([line for line in lines if line["block"] == "Crowd"]) == 40 - 12
    assert not _aside(lines) and {line["mapping_version"] for line in lines} == {version}
    assert second._rerun is None and second.eye_frame.rerun == ""
    assert len(_aside(_lines(tmp_path, 1))) == 5


# --- What held up in the review, held here --------------------------------------------------------


def test_presses_waiting_before_a_dot_never_pay_it(tmp_path, monkeypatch):
    """Seventy presses queued before the second dot: none pays it, no trial pays twice, and the
    lines' fluid is the session's."""
    queued = {"left": 0, "sent": False}

    class Flood(_Desk):
        def mark_signal(self) -> int:
            if queued["left"]:
                queued["left"] -= 1
                return BY_HAND
            return super().mark_signal()

    def hook(session, where):
        if where == "drain" and len(session._recent) == 1 and not queued["sent"]:
            queued.update(left=70, sent=True)
        if len(session._recent) >= 6:
            return [Stop(by=JAKE)]
        return []

    session = _session_of(tmp_path, monkeypatch, _eye(), Flood(hook))
    session.run()
    lines = _rows(tmp_path, "trials.jsonl")
    pressed = [row for row in _rows(tmp_path, "controls.jsonl") if row["kind"] == "by_hand"]
    assert len([row for row in pressed if not row["accepted"]]) >= 70 - calblock.Settings(
        ).holds_per_dot
    assert all(len(line["rewards"]) <= 1 for line in lines)
    assert sum(line["fluid_ml"] for line in lines) == pytest.approx(session.welfare.commanded)
    assert len([row for row in pressed if row["accepted"]]) <= sum(
        bool(line["rewards"]) for line in lines)


def test_a_signal_that_never_moves_makes_no_map_a_task_uses(tmp_path, monkeypatch):
    """One constant reading for every dot, each accepted by key: no eye is good or fair, so the
    result waits, and stopped there the tasks use none of it."""
    from wl_xcon.eye import EyeReading, Sample

    class Stuck(simeye.Eye):
        def poll(self, at):
            super().poll(at)
            one = EyeReading(1, (1.0, 1.0), 1.0, (0.01, 0.02), (0.0, 0.0))
            return Sample(at, one, one)

    eye = Stuck(accuracy=0.95, rt_median_s=0.2, early_rate=0.0, seed=3,
                realism=simeye.Realism(MODERATE, NEAR_AXIAL))

    def hook(session, where):
        block = session._block
        return [Stop(by=JAKE)] if where == "idle" and block is not None and block.awaiting else []

    session = _session_of(tmp_path, monkeypatch, eye, _Desk(hook))
    session.run()
    assert session.stop_kind == "operator" and session.eye_frame.used == "none"


@pytest.mark.parametrize("stopped", [True, False], ids=["after-a-stop", "after-a-whole-one"])
def test_a_second_block_ends_good(tmp_path, monkeypatch, stopped):
    hook = _once(lambda session, block: session.eyemaps.current.version >= 1, Stop(by=JAKE))
    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(hook if stopped else None))
    session.run()
    session.run(RunSpec(task=CALIBRATION, trials=1000, seed=2, values={}))
    assert session.stop_kind == "completed" and session.eye_frame.used == "both"
    assert {session.eyemaps.quality(which) for which in EYES} == {"good"}


#: Where this eye loses its fourth reflection: short of the outer dots, at 10.8 and 15.3 deg.
_REACH_DEG = 9.0


@pytest.mark.parametrize("again", ["block", "rerun"])
def test_dots_out_of_the_trackers_reach_are_not_asked_again_that_session(
        tmp_path, monkeypatch, again):
    """§2: a dot a block found out of the tracker's reach is set aside for the rest of the
    session's calibrations, in a second block and in a rerun in the middle of a task."""
    _count_played(monkeypatch)
    eye = _eye(seed=3, p4_limit_deg=_REACH_DEG)
    session = _calibrated(tmp_path, monkeypatch, _asked(12), eye=eye)
    first = {_place(line) for line in _lines(tmp_path, 0)}
    unreached = {dot for dot, why in session._set_aside.items() if why == calblock.OUT_OF_REACH}
    assert unreached and unreached < first, "the first block found none out of reach"

    if again == "block":
        session.run(RunSpec(task=CALIBRATION, trials=1000, seed=2, values={}))
        asked = {_place(line) for line in _lines(tmp_path, 1)}
    else:
        _ran(session, _task(tmp_path))
        asked = {_place(line) for line in _aside(_lines(tmp_path, 1))}

    assert asked, "no dot was asked again at all"
    assert not asked & unreached


def test_a_poor_result_that_waits_is_on_the_console_before_the_first_wait(tmp_path, monkeypatch):
    """A person can only choose what the console shows: the frame saying the result waits goes out
    before the block's first wait, and the last one of a block that ended says it is over."""
    poor, _state = _poor_hook("anyway")
    waited = []

    def hook(session, where):
        block = session._block
        if where == "idle" and block is not None and block.awaiting:
            waited.append(session.link.published[-1].eye.awaiting)
        return poor(session, where)

    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(hook))
    session.run()
    assert waited and waited[0] == "choice"
    assert session.stop_kind == "completed", session.stopped_because


def test_the_consoles_log_says_who_calibrated_and_who_turned_the_correction(tmp_path, monkeypatch):
    """`EyeFrame.log`, newest first: the block's own map, then a person's switch in a task."""
    session = _calibrated(tmp_path, monkeypatch, None)
    (row,) = session.eye_frame.log
    assert (row.what, row.by, row.was) == ("calibrated", "the block", 0)
    assert row.now == session.eyemaps.current.version and row.trial is not None

    session._drift_switch(False, JAKE)
    newest = session.eye_frame.log[0]
    assert (newest.what, newest.by) == ("automatic off", str(JAKE))
    assert newest.was == newest.now == session.eyemaps.current.version


def test_the_console_hears_of_every_boundary_of_a_block(tmp_path, monkeypatch):
    """One frame at the least before each dot, naming the trial that comes next."""
    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk())
    session.run()
    dots = len(_lines(tmp_path, 0))
    assert dots >= 19
    assert {frame.trial_index for frame in session.link.published} >= set(range(dots + 1))


@pytest.mark.parametrize("command, said", [
    (dict(act="skip", dot=(5.0, -5.0)), "calibration dot (5°, -5°): skip"),
    (dict(act="repeat", dot=(0.0, 2.5)), "calibration dot (0°, 2.5°): repeat"),
    (dict(act="kind", eye="left", kind="affine"), "the left eye's map: affine"),
    (dict(act="kind", eye="right", kind=""), "the right eye's map: the better kind"),
    (dict(act="choose", choice="anyway"), "a poor calibration result: anyway"),
    (dict(act="end"), "the calibration block: end now and use this map"),
], ids=["skip", "repeat", "kind", "better-kind", "choose", "end"])
def test_a_persons_say_in_a_block_is_said_in_words(command, said):
    assert taskd._eye_said(SimpleNamespace(**command)) == said


def test_a_maps_score_is_said_with_its_miss_where_it_has_one():
    assert taskd._scored(SimpleNamespace(quality="fair", miss_deg=0.804)) == "fair, off by 0.80°"
    assert taskd._scored(SimpleNamespace(quality="none", miss_deg=float("nan"))) == "none"
