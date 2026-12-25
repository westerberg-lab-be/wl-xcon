"""**The eye-calibration block in a real session** (the eye-calibration block's plan, Task 8; its
design §2, §3, §6, §7, §12 and §13): the block played by the rig's own trial loop on a simulated eye
with optics, its maps put in force and written (`eye_maps.jsonl`, `eye_calibration.yaml`), the eyes
each trial used (`eyes_used.jsonl`), each trial's `mapping_version`, a person's say in the block
(`link.EyeCommand`) and the warnings a task starting without a calibration gives.

Every session here runs in the simulator."""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import replace
from pathlib import Path

import pytest

from test_by_hand import CALIBRATION, DETECTION, JAKE, _bounds
from test_play_one_trial import SID, WALL, _session, _spec, clocks  # noqa: F401 -- a fixture
from wl_xcon import calblock, simeye, simulate
from wl_xcon.calibration import Mapping, Model, constellation
from wl_xcon.codes import TRIAL_END, TRIAL_START
from wl_xcon.eye import SourceFacts
from wl_xcon.eyemaps import EyeMaps
from wl_xcon.geometry import separation_deg
from wl_xcon.link import BY_HAND, EyeCommand, SetParameter, Simulated, Stop
from wl_xcon.record import EYE_CALIBRATION, EYE_MAPS, EYES_USED, SessionRecord
from wl_xcon.taskd import RunSpec

try:
    from wl_xsavefile.eye.xcon import read_xcon_map as _read_their_map
except ImportError:  # pragma: no cover -- `WLX_REQUIRE_PREPROC` fails the suite without it
    _read_their_map = None

PERIOD = 1 / 240
YESTERDAY = "2027-01-13_01"
MODERATE = simeye.Optics(25.0, 10.0, 0.04)
NEAR_AXIAL = simeye.Optics(5.0, 2.0, 0.01)
DOTS = constellation(_spec(Path("."), CALIBRATION).geometry)
#: The dots nearer than P4's limit (10°): the 11 every eye can be calibrated at.
INNER = [dot for dot in DOTS if separation_deg(0.0, 0.0, *dot) < 10.0]


def _eye(seed: int = 3, optics=(MODERATE, NEAR_AXIAL), **realism) -> simeye.Eye:
    """The simulated eye of the plan's Task 8: moderate optics in the left eye, nearly on axis in
    the right, each fixation 0.2° about its aim, and P4 lost past 10°."""
    fields = dict(scatter_deg=0.2, p4_limit_deg=10.0)
    fields.update(realism)
    return simeye.Eye(accuracy=0.95, rt_median_s=0.2, early_rate=0.0, seed=seed,
                      realism=simeye.Realism(*optics, **fields))


class _Desk(Simulated):
    """**The person at the rig**: the calibration key pressed every `every` frames while only the
    key can accept the dot up (`awaiting` `"key"`), and what `hook(session, where)` gives queued at
    each boundary's drain (`where` `"drain"`) and each wait (`"idle"`), each wait `wait_s` of the
    wall."""

    def __init__(self, hook=None, *, every: int = 150, wait_s: float = 0.5, press=None) -> None:
        super().__init__()
        self.hook = hook
        self.every = every
        self.wait_s = wait_s
        self.press = press
        self.waited = 0.0
        self.session = None
        self._frames = 0

    def _pressing(self) -> bool:
        session = self.session
        if self.press is not None:
            return self.press(session)
        block = session._block
        return block is not None and block.ask is not None and block.ask.by_key

    def mark_signal(self) -> int:
        session = self.session
        if session is not None and session._by_hand_open and self._pressing():
            self._frames += 1
            if self._frames % self.every == 0:
                return BY_HAND
        return super().mark_signal()

    def drain(self) -> list:
        if self.hook is not None:
            for command in self.hook(self.session, "drain"):
                self.queue(command)
        return super().drain()

    def idle(self, timeout: float) -> int:
        self.waited += self.wait_s
        if self.hook is not None:
            for command in self.hook(self.session, "idle"):
                self.queue(command)
        return super().idle(timeout)


def _session_of(root: Path, monkeypatch, eye, link, *, task: str = CALIBRATION,
                session_id: str = SID, facts=None, trials: int = 1000, **over):
    """A session of `task` on `eye`'s worlds (`simulate.agent`), on `link`."""
    spec = _spec(root, task, trials=trials, bounds=_bounds(), session_id=session_id, **over)
    session = _session(root, monkeypatch, spec, link)
    link.session = session
    session.world = simulate.agent(simulate.Subject(seed=1), eye, spec.frame_period, facts=facts)
    return session


def _xcon(root: Path, session_id: str = SID) -> Path:
    return root / "sessions" / session_id / "xcon"


def _rows(root: Path, name: str, session_id: str = SID) -> list[dict]:
    """The rows of file `name`; a line a killed process left half written is passed over."""
    path = _xcon(root, session_id) / name
    rows = []
    for line in path.read_text().splitlines() if path.exists() else ():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _then(session, task: str, trials: int = 6) -> None:
    """A further run of the session, of `task`."""
    session.run(RunSpec(task=task, trials=trials, seed=2, values={}))


def _yesterday(root: Path, monkeypatch, *, off=None, facts=None) -> SourceFacts:
    """**Yesterday's session of the same animal**, a whole block run to its end on another eye of
    the same optics; its map then shifted by `off`, degrees, where given, so it reads gaze that
    far from where it is."""
    session = _session_of(root, monkeypatch, _eye(seed=5), _Desk(), session_id=YESTERDAY,
                          facts=facts)
    session.run()
    assert session.stop_kind == "completed", session.stopped_because
    maps = session.eyemaps
    if off is not None:
        directory = _xcon(root, YESTERDAY)
        record = SessionRecord.__new__(SessionRecord)
        record.directory, record.keeper = directory, None
        moved = EyeMaps.resumed(directory, maps.facts, maps.view, record.eye_map, DOTS)
        moved.shift(off, off, "a test's", None, WALL, None, ((), ()))
    return maps.facts


# --- A session's block --------------------------------------------------------------------------


def test_a_session_starts_and_ends_with_a_map_in_use(tmp_path, monkeypatch):
    """The plan's Task 8: the simulated eye, moderate optics, fixations 0.2° about their aim and P4
    lost past 10°. A first session's block ends by itself; both eyes' maps are good; the map in
    force misses gaze by under 0.5° at each of the 11 dots nearer than 10° in each eye; and the
    next task's trials are scored through it, each line citing its version."""
    link = _Desk()
    session = _session_of(tmp_path, monkeypatch, _eye(), link)

    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    assert session.stopped_because.startswith("the eye calibration block is over")
    maps = session.eyemaps
    assert (maps.quality("left"), maps.quality("right")) == ("good", "good")
    mapping = maps.current
    for which, optics in (("left", MODERATE), ("right", NEAR_AXIAL)):
        for dot in INNER:
            seen = mapping.degrees(which, optics.raw(*dot))
            assert separation_deg(*seen, *dot) < 0.5, (which, dot, seen)
    assert session.eye_frame.used == "both"

    _then(session, DETECTION)

    lines = _rows(tmp_path, "trials.jsonl")
    task_lines = [line for line in lines if line["run"] == 1]
    assert task_lines and {line["mapping_version"] for line in task_lines} == {mapping.version}
    block_lines = [line for line in lines if line["run"] == 0]
    assert block_lines[0]["mapping_version"] == 0, "a first session's first dot has no map"
    assert all(line["mapping_version"] is not None for line in lines)


@pytest.mark.skipif(_read_their_map is None, reason="wl-xpreproc's reader is not on the path")
def test_the_yaml_is_one_their_reader_accepts(tmp_path, monkeypatch):
    """§12: `eye_calibration.yaml` is read by wl-xpreproc's own reader (`read_xcon_map`, read in
    its source: `extra="forbid"`, a file-wide `mapping_version`, `raw_definition` `"CR1 - CR4"`),
    names the version in force, and is the one `.yaml` in the folder. **A poor eye is left out**
    unless a person started anyway; and **with no map there is no file**."""
    link = _Desk()
    session = _session_of(tmp_path, monkeypatch, _eye(), link)
    session.run()
    path = _xcon(tmp_path) / EYE_CALIBRATION

    read = _read_their_map(path)

    assert read is not None and read.left is not None and read.right is not None
    assert f"mapping_version: {session.eyemaps.current.version}\n" in path.read_text()
    assert [p.name for p in _xcon(tmp_path).glob("*.yaml")] == [EYE_CALIBRATION]

    # The right eye called poor as its map is put in force: left out of the file.
    maps = session.eyemaps
    fits = (_fit_of(maps.current, "left", "good"), _fit_of(maps.current, "right", "poor"))
    maps.install(fits, "a test's", None, WALL, None, ((), ()))
    session._eye_file()
    read = _read_their_map(path)
    assert read is not None and read.left is not None and read.right is None

    # Started anyway: the better eye, the only one judged, is in the file.
    maps.choose("anyway", JAKE, WALL, None, {})
    session._eye_file()
    assert _read_their_map(path) is not None

    # No map: no file.
    other = tmp_path / "other"
    stopped = _session_of(other, monkeypatch, _eye(), _Desk(lambda s, where: [Stop(by=JAKE)]))
    stopped.run()
    assert not (_xcon(other) / EYE_CALIBRATION).exists()
    assert stopped.eyemaps.current.left is None


def _fit_of(mapping: Mapping, which: str, quality: str):
    """Eye `which` of `mapping` as a fit called `quality`, scored as the default limits call it."""
    from wl_xcon.calibration import EyeFit, Score

    eye_map = getattr(mapping, which)
    miss = {"good": 0.3, "fair": 0.8, "poor": 2.0}[quality]
    score = Score(eye_map.model, miss, tuple((dot, miss) for dot in DOTS))
    affine, second = (score, None) if eye_map.model is Model.AFFINE else (None, score)
    return EyeFit(eye_map, quality, affine, second, "score", (), ())


def test_a_usual_day_shifts_last_sessions_map_on_the_first_center_hold(tmp_path, monkeypatch):
    """§3: yesterday's map, off by (3°, −2°), is the map today starts from, put in force as version
    1 with no holds. The center comes first with an 8° window; its first good hold shifts each eye
    by where the dot was less where the map put gaze, a `shift` row near (−3°, 2°); and the next
    dot's window is 4°."""
    _yesterday(tmp_path, monkeypatch, off=(3.0, -2.0))
    stops = []

    def hook(session, where):
        lines = _rows(tmp_path, "trials.jsonl")
        if len(lines) >= 3 and not stops:
            stops.append(True)
            return [Stop(by=JAKE)]
        return []

    session = _session_of(tmp_path, monkeypatch, _eye(seed=9), _Desk(hook))
    session.run()

    rows = _rows(tmp_path, EYE_MAPS)
    assert [(row["row"], row["version"], row["was"]) for row in rows[:2]] == [
        ("map", 1, 0), ("shift", 2, 1)]
    assert rows[0]["why"].startswith(f"the last map of session {YESTERDAY}")
    assert all(not row[eye]["holds"] for row in rows[:1] for eye in ("left", "right"))
    for eye in ("left", "right"):
        assert rows[1][eye]["offset"] == pytest.approx([-3.0, 2.0], abs=0.5)
    lines = _rows(tmp_path, "trials.jsonl")
    first, second = lines[0], lines[1]
    assert (first["params"]["target_x"], first["params"]["target_y"]) == (0.0, 0.0)
    assert first["params"]["cal_window"] == 8.0 and first["mapping_version"] == 1
    assert second["params"]["cal_window"] == 4.0 and second["mapping_version"] == 2


def test_a_first_session_is_started_by_key(tmp_path, monkeypatch):
    """§3: with no earlier map, the center and the four dots at 7° are each accepted by key until
    three make a rough map; the console says the key is awaited; and the map they make is put in
    force, never called good."""
    seen = []

    def hook(session, where):
        if where == "drain" and session._block is not None and session._block.ask is not None:
            seen.append((session._block.ask.dot, session.eye_frame.awaiting))
        return []

    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook))
    session.run()

    keyed = [dot for dot, awaiting in seen if awaiting == "key"]
    assert keyed[:3] == [(0.0, 0.0), (7.0, 0.0), (0.0, 7.0)]
    assert set(keyed) <= set(calblock.ROUGH)
    rows = _rows(tmp_path, EYE_MAPS)
    assert rows[0]["why"] == "a rough map from the first dots, each taken by key"
    assert {rows[0][eye]["quality"] for eye in ("left", "right")} == {"not judged"}
    pressed = [row for row in _rows(tmp_path, "controls.jsonl") if row["kind"] == "by_hand"]
    assert pressed and all(row["accepted"] for row in pressed)


def test_a_key_press_pays_though_its_samples_are_refused(tmp_path, monkeypatch):
    """§3: "A press always pays, even if the samples are then refused, and the screen says which
    eye was refused and why." Both eyes lost from the start: the key takes the first dot's hold,
    one delivery of `reward_calibration`, and the feed names each eye and why."""
    lost = (simeye.EyeLoss("both", 0.0, why="no P1"),)

    def hook(session, where):
        lines = _rows(tmp_path, "trials.jsonl")
        return [Stop(by=JAKE)] if lines else []

    link = _Desk(hook, every=60)
    session = _session_of(tmp_path, monkeypatch, _eye(losses=lost), link)
    session.run()

    lines = _rows(tmp_path, "trials.jsonl")
    assert [line["outcome"] for line in lines] == ["correct"]
    assert lines[0]["fluid_ml"] == pytest.approx(0.075) and session.pump.delivered == [0.075]
    said = [said for kind, _, _, said in session._controls if kind == "eye"]
    assert said == ["the key took the hold on the dot at (0°, 0°), paid: left eye refused: half its "
                    "samples lost; right eye refused: half its samples lost"]


def test_a_block_with_one_eye_dead_ends_and_the_other_eye_is_used(tmp_path, monkeypatch):
    """Review Focus 2 (§2, "An eye out of service"): the right eye never tracks. The block ends by
    itself, the left eye's map good, the right eye's none; the tasks use the left eye alone, and
    the file holds it alone."""
    dead = (simeye.EyeLoss("right", 0.0, why="no P1"),)
    session = _session_of(tmp_path, monkeypatch, _eye(losses=dead), _Desk())

    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    assert (session.eyemaps.quality("left"), session.eyemaps.quality("right")) == (
        "good", "no map")
    assert session.eye_frame.used == "left"
    if _read_their_map is not None:
        read = _read_their_map(_xcon(tmp_path) / EYE_CALIBRATION)
        assert read is not None and read.left is not None and read.right is None


# --- A poor result --------------------------------------------------------------------------------


def _poor_hook(choice=None, *, then=None, stop=False, widen=False):
    """Calls every map poor (`good_deg` and `fair_deg` set below any miss, at the first boundary),
    then, while the poor result waits, makes `choice`, or stops the run, after three waits; with
    `widen`, `fair_deg` is set to 10° on the second, so the tasks would use the map's eyes."""
    state = {"set": False, "waits": 0, "chosen": []}

    def hook(session, where):
        if not state["set"]:
            state["set"] = True
            return [EyeCommand(by=JAKE, act="set", name="good_deg", value=0.001),
                    EyeCommand(by=JAKE, act="set", name="fair_deg", value=0.002)]
        block = session._block
        if where == "idle" and block is not None and block.awaiting:
            state["waits"] += 1
            if state["waits"] == 2 and widen:
                return [EyeCommand(by=JAKE, act="set", name="fair_deg", value=10.0)]
            if state["waits"] == 3:
                if stop:
                    return [Stop(by=JAKE)]
                if choice is not None:
                    state["chosen"].append(choice)
                    return [EyeCommand(by=JAKE, act="choose", choice=choice)]
            if state["waits"] > 3 and then is not None and state["chosen"][-1] != then:
                state["chosen"].append(then)
                return [EyeCommand(by=JAKE, act="choose", choice=then)]
        return []

    return hook, state


@pytest.mark.parametrize("choice", ["simpler", "last", "anyway", "repeat"])
def test_a_poor_result_waits_for_a_choice(choice, tmp_path, monkeypatch):
    """§7: a block whose maps are poor waits at its boundary for a person's choice, asking the
    welfare limits every pass, and the choice is recorded with who made it and the scores it was
    made on. *Use the simpler map*: both eyes' maps straight lines. *Use last session's map*:
    yesterday's, shifted to today's center. *Start anyway*: the better eye alone. *Repeat*: the
    block goes on from the map in force, and here ends in another choice."""
    if choice == "last":
        _yesterday(tmp_path, monkeypatch)
    hook, state = _poor_hook(choice, then="anyway" if choice == "repeat" else None)
    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook))

    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    rows = _rows(tmp_path, EYE_MAPS)
    chosen = [row for row in rows if row["row"] == "choice"]
    assert chosen[0]["choice"] == choice and chosen[0]["by"]["name"] == "jake"
    assert set(chosen[0]["scores"]) == {"left", "right"}
    assert {chosen[0]["scores"][eye]["quality"] for eye in ("left", "right")} == {"poor"}
    settings = [row for row in rows if row["row"] == "setting"]
    assert [(row["name"], row["now"]) for row in settings] == [("good_deg", 0.001),
                                                               ("fair_deg", 0.002)]
    maps = session.eyemaps
    after = rows[rows.index(chosen[0]) + 1:]
    if choice == "simpler":
        assert after[0]["row"] == "map"
        assert maps.current.left.model is maps.current.right.model is Model.AFFINE
    elif choice == "last":
        assert after[0]["row"] == "map" and after[0]["why"].startswith(
            f"the last map of session {YESTERDAY}")
        assert after[1]["row"] == "shift" and after[1]["why"].startswith("last session's map")
    elif choice == "anyway":
        assert after == []
        assert session.eye_frame.used in ("left", "right")
    else:
        assert [row["choice"] for row in chosen] == ["repeat", "anyway"]
        assert any(row["row"] == "map" for row in after)


def test_the_out_of_cage_limit_ends_a_run_waiting_for_a_choice(tmp_path, monkeypatch):
    """§7: "asks the welfare limits' question (`_ends`) on every pass": nobody chooses, the wall
    runs on while the run waits, and the out-of-cage limit ends it."""
    hook, _ = _poor_hook()
    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook, wait_s=600.0))

    session.run()

    assert session.stop_kind == "limit", session.stopped_because
    assert session.stopped_because.startswith("out_of_cage: subject 'A' has been out of its cage")
    assert not any(row["row"] == "choice" for row in _rows(tmp_path, EYE_MAPS))


def test_a_stop_while_waiting_leaves_the_new_map_out_of_use_and_says_so(tmp_path, monkeypatch):
    """§7: "Stopping the run instead leaves the map out of use and says so": the tasks use no eye
    of it, its file is gone, a row and the stop's reason say why. Its limits widened while it waited,
    so its eyes are fair by them now, it is still out of use: the stop, not the scores, left it out."""
    hook, _ = _poor_hook(stop=True, widen=True)
    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook))

    session.run()

    assert session.stop_kind == "operator"
    assert "the tasks use no eye of it" in session.stopped_because
    assert _rows(tmp_path, EYE_MAPS)[-1]["row"] == "unused"
    assert session.eye_frame.used == "none"
    assert not (_xcon(tmp_path) / EYE_CALIBRATION).exists()


# --- A resumed session ----------------------------------------------------------------------------


def test_a_resumed_session_uses_the_last_map_in_force(tmp_path, monkeypatch):
    """Review Focus 3: a session killed in the middle of its block's third pass, half a row of
    `eye_maps.jsonl` written as it died. Resumed, it goes on with the map of the last whole row,
    its version and its net shift; half a last row is passed over; and the next map put in force
    is one version above every earlier one."""
    from wl_xcon.resume import read
    from wl_xcon.taskd import Session

    def hook(session, where):
        block = session._block
        if block is not None and block.chooser.passes >= 2 and where == "drain":
            raise KeyboardInterrupt
        return []

    first = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook))
    with pytest.raises(KeyboardInterrupt):
        first.run()
    # A shift of the map in force just before the process died, so its net shift is not nothing.
    first.eyemaps.shift((1.0, -0.5), (1.0, -0.5), "a test's", None, WALL, None, ((), ()))
    path = _xcon(tmp_path) / EYE_MAPS
    rows = _rows(tmp_path, EYE_MAPS)
    last = rows[-1]
    assert last["row"] == "shift" and last["left"]["net"] == [1.0, -0.5]
    with path.open("a") as torn:
        torn.write('{"row": "map", "version": 99, "was"')
    runs = _xcon(tmp_path) / "runs.jsonl"
    runs.write_text("".join(line for line in runs.read_text().splitlines(keepends=True)
                            if json.loads(line)["event"] != "end"))

    spec = first.spec
    second = Session(spec, card=first.card, pump=first.pump, link=_Desk(), service=True)
    second.link.session = second
    second.wall_clock = lambda: WALL + 3600.0 + second.now()
    second.resume(read(_xcon(tmp_path), WALL), by=JAKE, how="test")
    second.world = simulate.agent(simulate.Subject(seed=1), _eye(seed=11), spec.frame_period)
    second.run(RunSpec(task=DETECTION, trials=2, seed=3, values={}))

    maps = second.eyemaps
    assert maps.current.version == last["version"]
    assert [list(offset) for offset in maps.current.offsets] == [
        last[eye]["net"] for eye in ("left", "right")]
    assert {line["mapping_version"] for line in _rows(tmp_path, "trials.jsonl")
            if line["run"] == 1} == {last["version"]}

    second.run(RunSpec(task=CALIBRATION, trials=1000, seed=4, values={}))
    later = [row for row in _rows(tmp_path, EYE_MAPS)[len(rows):] if "version" in row]
    assert later and later[0]["version"] == last["version"] + 1, "99, half written, was read"


def _resumed(tmp_path: Path, first, seed: int = 11):
    """`first`, a session whose process died after its last run, resumed by another process an
    hour on, its worlds the simulated eye's."""
    from wl_xcon.resume import read
    from wl_xcon.taskd import Session

    runs = _xcon(tmp_path) / "runs.jsonl"
    runs.write_text("".join(line for line in runs.read_text().splitlines(keepends=True)
                            if json.loads(line)["event"] != "end"))
    spec = first.spec
    second = Session(spec, card=first.card, pump=first.pump, link=_Desk(), service=True)
    second.link.session = second
    second.wall_clock = lambda: WALL + 3600.0 + second.now()
    second.resume(read(_xcon(tmp_path), WALL), by=JAKE, how="test")
    second.world = simulate.agent(simulate.Subject(seed=1), _eye(seed=seed), spec.frame_period)
    return second


def test_a_resumed_session_keeps_a_map_left_out_when_its_run_stopped(tmp_path, monkeypatch):
    """The fix round of Task 8 (§7, "Stopping the run instead leaves the map out of use and says
    so"): on a usual day, a block whose poor result awaited a choice is stopped, its limits widened
    while it waited so its map would be used; the map it made is left out and the one before it,
    yesterday's shifted to today's center, is put back as a new version, an `unused` row saying
    which. The process dies, and the resumed session still leaves it out: the map put back is in
    force, its trials cite that version, the warning stands, and the next map is numbered above
    every earlier one."""
    _yesterday(tmp_path, monkeypatch)
    hook, _ = _poor_hook(stop=True, widen=True)
    first = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook))
    first.run()
    rows = _rows(tmp_path, EYE_MAPS)
    shifted = [row for row in rows if row["row"] == "shift"][0]
    unused = rows[-1]
    assert unused["row"] == "unused" and unused["left_out"] == unused["was"]
    assert unused["version"] == unused["left_out"] + 1 and unused["carried"] is True
    for eye in ("left", "right"):
        assert unused[eye]["offset"] == shifted[eye]["net"], "yesterday's, as shifted, put back"
    assert first.stopped_because.endswith(
        f"so it is left out and map {shifted['version']}, in force before it, is put back; the "
        f"tasks use no eye of it")

    second = _resumed(tmp_path, first)
    second.run(RunSpec(task=DETECTION, trials=2, seed=3, values={}))

    maps = second.eyemaps
    assert (maps.current.version, maps.left_out) == (unused["version"], unused["left_out"])
    assert maps.current.offsets == tuple(tuple(shifted[eye]["net"]) for eye in ("left", "right"))
    assert second.eye_frame.used == "both", "yesterday's map, put back, is used as it was"
    lines = [line for line in _rows(tmp_path, "trials.jsonl") if line["run"] == 1]
    assert lines and {line["mapping_version"] for line in lines} == {unused["version"]}
    warned = [row for row in _rows(tmp_path, "warnings.jsonl")]
    assert [row["code"] for row in warned] == ["eyes not calibrated", "eye map left out"]
    assert warned[1]["detail"].startswith(
        f"{DETECTION} starts with eye map {unused['left_out']} left out: its run stopped before "
        f"it had a result settled for the tasks, so map {unused['version']}, the one before it, is in "
        f"force")
    assert f"mapping_version: {unused['version']}\n" in (
        _xcon(tmp_path) / EYE_CALIBRATION).read_text(), "the file holds the map put back"

    second.run(RunSpec(task=CALIBRATION, trials=1000, seed=4, values={}))
    later = [row for row in _rows(tmp_path, EYE_MAPS)[len(rows):] if "version" in row]
    assert later and later[0]["version"] == unused["version"] + 1
    assert second.eyemaps.left_out is None and later[-1]["row"] == "map"


def test_a_task_before_the_block_on_a_usual_day_reads_yesterdays_map_and_warns(
        tmp_path, monkeypatch):
    """The PI, 2026-12-13, "Use yesterday's map, warn": a task started before the block on a usual
    day scores gaze through yesterday's map, unshifted, from its first trial, each line citing its
    version, and is warned of until the block runs. A first-ever session's task still uses no eye
    and cites no map."""
    _yesterday(tmp_path, monkeypatch)
    # P4 seen everywhere: a new eye's first look lands wherever it is, before the fixation point.
    session = _session_of(tmp_path, monkeypatch, _eye(p4_limit_deg=90.0), _Desk(), task=DETECTION,
                          trials=3)

    session.run()

    (carried,) = _rows(tmp_path, EYE_MAPS)
    assert (carried["row"], carried["version"], carried["was"], carried["carried"]) == (
        "map", 1, 0, True)
    assert carried["carried_from"] == {"session": YESTERDAY, "left": "good", "right": "good"}
    assert {line["mapping_version"] for line in _rows(tmp_path, "trials.jsonl")} == {1}
    assert session.eye_frame.used == "both"
    assert "both" in {row["eyes"] for row in _rows(tmp_path, EYES_USED)}
    (warned,) = _rows(tmp_path, "warnings.jsonl")
    assert (warned["code"], warned["detail"]) == ("eyes not calibrated", (
        f"{DETECTION} starts with no eye calibration this session, so its gaze is read through "
        f"map 1, judged in session {YESTERDAY}, not yet shifted to today's center; run the "
        f"calibration block first to put today's in force"))

    first = tmp_path / "first"
    alone = _session_of(first, monkeypatch, _eye(p4_limit_deg=90.0), _Desk(), task=DETECTION,
                        trials=3)
    alone.run()
    assert {line["mapping_version"] for line in _rows(first, "trials.jsonl")} == {0}
    assert {row["eyes"] for row in _rows(first, EYES_USED)} == {"none"}
    assert alone.eye_frame.used == "none"


# --- The eyes used --------------------------------------------------------------------------------


def test_eyes_used_resolves_every_frame(tmp_path, monkeypatch):
    """§6: a task's trials after a block, the right eye flickering and then the left lost for good.
    `eyes_used.jsonl`, each row holding until the next and `none` as each trial ends, gives on every
    frame the eyes the eye truly showed, an eye that was lost used again only after 0.05 s (12
    frames at 240 Hz) of valid samples; and **no row is written inside a trial**."""
    eye = _eye()
    session = _session_of(tmp_path, monkeypatch, eye, _Desk())
    session.run()
    assert session.eye_frame.used == "both"
    now = eye._samples * PERIOD
    eye.realism = replace(eye.realism, losses=(
        simeye.EyeLoss("right", now + 0.4, now + 2.5, 0.03),
        simeye.EyeLoss("left", now + 3.0, why="no P1")))
    starts = []
    made = session.world

    def world(trial, values, index, **given):
        starts.append(len(eye.truth))
        return made(trial, values, index, **given)

    world.facts = made.facts
    session.world = world
    order = []
    emit = session.card.emit
    monkeypatch.setattr(session.card, "emit", lambda code: (order.append(code), emit(code)))
    written = SessionRecord.eyes_used
    monkeypatch.setattr(SessionRecord, "eyes_used",
                        lambda record, row: (order.append("row"), written(record, row)))

    _then(session, DETECTION, trials=8)

    lines = [line for line in _rows(tmp_path, "trials.jsonl") if line["run"] == 1]
    rows = _rows(tmp_path, EYES_USED)
    seen = set()
    for line, before in zip(lines, starts):
        mine = [row for row in rows if row["trial_number"] == line["trial_number"]]
        end = mine[-1]
        assert (end["eyes"], end["why"]) == ("none", "the trial ended")
        frames = end["frame"] - 1
        truth = [row[0] for row in eye.truth[before:before + frames]]

        def in_use(which: str, index: int) -> bool:
            valid = [name in (which, "both") for name in truth[: index + 1]]
            return all(valid) or (len(valid) >= 12 and all(valid[-12:]))

        expected = [{(True, True): "both", (True, False): "left", (False, True): "right",
                     (False, False): "none"}[in_use("left", index), in_use("right", index)]
                    for index in range(frames)]
        state, recorded, changes = None, [], list(mine[:-1])
        for frame in range(1, frames + 1):
            while changes and changes[0]["frame"] == frame:
                state = changes.pop(0)["eyes"]
            recorded.append(state)
        assert recorded == expected, line["trial_number"]
        assert all(row["at_from"] == "frame" for row in mine)
        assert mine[0]["at"] < end["at"]
        seen |= set(recorded)
    assert seen == {"both", "left", "right", "none"}
    inside = False
    for code in order:
        if code == TRIAL_START:
            inside = True
        elif code == TRIAL_END:
            inside = False
        elif code == "row":
            assert not inside, "a row of eyes_used.jsonl was written inside a trial"


# --- A person's settings --------------------------------------------------------------------------


def test_a_setting_changed_in_a_block_holds_from_the_next_dot_and_is_recorded(tmp_path, monkeypatch):
    """§13: *holds per dot* from 5 to 3 in the block's second pass: one `setting` row with who,
    what it was and is now, and the block ends with every dot done at 3. A value that is no
    number, or below the setting's least, is refused with a sentence and changes nothing. **The
    task's own settings are changed as any task's** (the Task 7 review): the dot's size and the
    loss tolerance, from the next dot."""
    sent = []

    def hook(session, where):
        block = session._block
        if where == "drain" and block is not None and block.chooser.passes == 1 and not sent:
            sent.append(block.chooser)
            return [EyeCommand(by=JAKE, act="set", name="holds_per_dot", value="three"),
                    EyeCommand(by=JAKE, act="set", name="holds_per_dot", value=0.0),
                    EyeCommand(by=JAKE, act="set", name="holds_per_dot", value=3.0),
                    SetParameter(name="target_size", value=0.5, by=JAKE),
                    SetParameter(name="lost_for", value=1.0, by=JAKE)]
        return []

    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook))
    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    settings = [row for row in _rows(tmp_path, EYE_MAPS) if row["row"] == "setting"]
    assert [(row["name"], row["was"], row["now"], row["by"]["name"]) for row in settings] == [
        ("holds_per_dot", 5, 3, "jake")]
    refused = [why for name, _, why in session.refusals if name == "holds_per_dot"]
    assert refused == [
        "holds_per_dot is a number, not 'three', so it is refused and the block runs on",
        "holds_per_dot is a whole number from 1, not 0, so it is refused and the block runs on"]
    chooser = sent[0]
    assert chooser.settings.holds_per_dot == 3
    done = [state for state in chooser.dots() if state.closed == calblock.DONE]
    assert done and all(state.need == 3 + chooser._more[state.dot] for state in done)
    assert all(max(state.left, state.right) == state.need for state in done)
    assert len(done) + sum(state.closed != calblock.DONE for state in chooser.dots()) == len(DOTS)
    lines = _rows(tmp_path, "trials.jsonl")
    later = [line for line in lines if line["params"]["target_size"] == 0.5]
    assert later and all(line["params"]["lost_for"] == 1.0 for line in later)
    assert lines[0]["params"]["target_size"] == 0.3


def test_the_frame_carries_each_dots_miss_and_where_the_map_puts_the_gaze(tmp_path, monkeypatch):
    """The console draws each dot's miss as an arrow toward where the map puts the gaze (the
    block's Task 12; the PI, 2026-12-13): a block's frame carries, dot by dot for each eye, the dot,
    its miss and that place, the miss the true angle between the two."""
    seen = []

    def hook(session, where):
        if where == "drain" and session._block is not None:
            eye = session.eye_frame
            if eye.per_dot_left and eye.per_dot_right:
                seen.append(eye)
        return []

    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook))
    session.run()

    assert seen
    for row in seen[-1].per_dot_left + seen[-1].per_dot_right:
        x, y, miss, gx, gy = row
        assert miss == pytest.approx(separation_deg(gx, gy, x, y), abs=1e-9)
    assert any((gx, gy) != (x, y) for x, y, _, gx, gy in seen[-1].per_dot_left)


def test_a_switch_setting_is_turned_by_the_consoles_on_and_off(tmp_path, monkeypatch):
    """The console sends a switch of the block's, *Early stop*, as `on` or `off` (the block's Task
    12): `off` turns it off from the next dot, recorded with what it was and is now, and a word that
    is neither is refused with a sentence and changes nothing."""
    sent = []

    def hook(session, where):
        block = session._block
        if where == "drain" and block is not None and not sent:
            sent.append(block.chooser)
            return [EyeCommand(by=JAKE, act="set", name="early", value="maybe"),
                    EyeCommand(by=JAKE, act="set", name="early", value="off")]
        return []

    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook))
    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    settings = [row for row in _rows(tmp_path, EYE_MAPS) if row["row"] == "setting"]
    assert [(row["name"], row["was"], row["now"]) for row in settings] == [("early", True, False)]
    assert [why for name, _, why in session.refusals if name == "early"] == [
        "early is true or false, not 'maybe', so it is refused and the block runs on"]
    assert sent[0].settings.early is False and session._eye_settings.early is False


def test_the_eye_return_delay_and_difference_average_reach_the_eye_rule(tmp_path, monkeypatch):
    """The eye's return delay and its difference average became the block's settings (the block's
    Task 12; §13 "Eye return delay / difference average"): changed from the console, the eyes of
    the block's next dot are made by a rule that carries them, and so is the rule the tasks use."""
    sent, rules = [], []

    def hook(session, where):
        block = session._block
        if where != "drain" or block is None:
            return []
        if not sent:
            sent.append(True)
            return [EyeCommand(by=JAKE, act="set", name="return_after_s", value=0.12),
                    EyeCommand(by=JAKE, act="set", name="difference_over_s", value=0.25)]
        if session._eyes is not None:
            rules.append(session._eyes.rule)
        return []

    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(hook))
    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    assert rules and (rules[-1].return_after_s, rules[-1].difference_over_s) == (0.12, 0.25)
    used = session._eye_rule()
    assert (used.return_after_s, used.difference_over_s) == (0.12, 0.25)


# --- Warnings ----------------------------------------------------------------------------------


def test_a_task_without_a_calibration_warns_by_name_and_runs(tmp_path, monkeypatch):
    """§3: a task started in a session with gaze before any block has run is warned of, the warning
    accepted by name and recorded, and the run goes on; its lines cite version 0, no map."""
    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(), task=DETECTION, trials=4)

    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    warned = _rows(tmp_path, "warnings.jsonl")
    assert [row["code"] for row in warned] == ["eyes not calibrated", "no eye in use"]
    assert warned[0]["detail"].startswith(f"{DETECTION} starts with no eye calibration")
    assert warned[1]["detail"] == (
        f"{DETECTION} starts with no eye in use: no eye has a map. The rig cannot tell where the "
        f"animal looks, so every trial will end as a lost tracker, unpaid. Run the calibration "
        f"block; if its result is poor, repeat its dots, or choose 'Start anyway' to use the "
        f"better eye")
    assert {line["outcome"] for line in _rows(tmp_path, "trials.jsonl")} == {"tracker_lost"}
    assert {line["mapping_version"] for line in _rows(tmp_path, "trials.jsonl")} == {0}


def test_a_map_from_another_speed_is_warned_of(tmp_path, monkeypatch):
    """§3: yesterday's map was made at 500 images a second and today's tracker runs at 240: it is
    not the starting map, the block starts as a first session's, and a task says why."""
    _yesterday(tmp_path, monkeypatch, facts=SourceFacts(simulate.SIMULATED_EYE, speed_hz=500.0))
    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(), task=DETECTION, trials=2)

    session.run()

    codes = [row["code"] for row in _rows(tmp_path, "warnings.jsonl")]
    assert codes == ["eyes not calibrated", "eye map setup", "no eye in use"]
    detail = _rows(tmp_path, "warnings.jsonl")[1]["detail"]
    assert "the tracker speed (images a second) 500.0, where this one has 240.0" in detail
    assert session.eyemaps.current.version == 0


def test_a_session_without_gaze_writes_none_of_the_three_files(tmp_path, monkeypatch):
    """§12: a session whose worlds say nothing of a gaze source -- the hazard animal here -- writes
    no eye map, no eyes used and no map file, and each line's `mapping_version` is null."""
    spec = _spec(tmp_path, DETECTION, trials=4)
    session = _session(tmp_path, monkeypatch, spec, Simulated())

    session.run()

    for name in (EYE_MAPS, EYES_USED, EYE_CALIBRATION):
        assert not (_xcon(tmp_path) / name).exists(), name
    assert session.eyemaps is None and session.eye_frame is None
    lines = _rows(tmp_path, "trials.jsonl")
    assert lines and all("mapping_version" in line and line["mapping_version"] is None
                         for line in lines)
    assert math.isfinite(WALL)


def test_windows_past_the_outermost_dot_are_warned_of_at_the_run_s_values(tmp_path, monkeypatch):
    """§11: a task whose windows reach past the outermost dot the map was made on is read there
    through a map carried past its dots, so it is warned of, at the values its run starts with,
    and runs; at its own starting values (a target 10° out) it is not."""
    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk())
    session.run()
    _then(session, DETECTION, trials=1)

    session.run(RunSpec(task=DETECTION, trials=1, seed=3,
                        values={"target_x": 20.0, "target_y": 15.0}))

    warned = [row for row in _rows(tmp_path, "warnings.jsonl")]
    assert [row["code"] for row in warned] == ["windows past the dots"]
    outermost = max(separation_deg(0.0, 0.0, *dot) for dot in DOTS)
    reach = separation_deg(0.0, 0.0, 20.0, 15.0) + 3.0  # the target's window, true angle
    assert warned[0]["detail"] == (
        f"{DETECTION}'s windows reach {reach:.1f}° from straight ahead, past the outermost dot the eye "
        f"map was made on, {outermost:.1f}°, so gaze there is read from a map carried past its "
        f"dots")


_PAGE_BOUNDS = """
from wl_xcon.bounds import Bounds, Ceiling, Floor

BOUNDS = Bounds(
    subject="testmonk",
    ceilings={"reward_correct": Ceiling(value=0.15, maximum=10.0, unit="mL"),
              "reward_calibration": Ceiling(value=0.075, maximum=10.0, unit="mL"),
              "out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s")},
    minima={"daily_fluid": Floor(value=20.0, unit="mL")})
"""


def test_the_calibration_starts_from_the_page_with_no_value_typed(tmp_path, monkeypatch, clocks):
    """The plan's Task 8 (the Task 7 review's I2): the page starts the block with no value typed.
    The dot's place and window are the block's to give every dot (`calblock.places`), so `wlx
    taskd`'s pre-flight finds them all, and the run plays its first dot at the center."""
    import _sessions
    from _sessions import OPEN_ACCEPTED
    from test_play_one_trial import _service, _step, _Watched
    from wl_xcon.link import OpenSession, StartRun
    from wl_xcon.welfare import Simulated as Pump

    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / "calibration.py").write_text(Path(CALIBRATION).read_text())
    animal = tmp_path / "subjects" / "testmonk"
    animal.mkdir(parents=True)
    (animal / "bounds.py").write_text(_PAGE_BOUNDS)
    (animal / "settings.py").write_text(Path("tasks/reference_subject.py").read_text())
    (tmp_path / "sessions").mkdir()
    service = _service(tmp_path, _Watched(tmp_path, monkeypatch), Pump())
    _step(service, OpenSession(
        by=JAKE, session_id="", animal="testmonk", deployment="rig_fixed", view="direct",
        session_kind="training", departure=_sessions.typed(60), delivered_today=0.0, answer=None,
        amend_to=None, amend_reason="", accepted=OPEN_ACCEPTED))
    session = service.session
    assert session is not None, [getattr(frame, "refusals", ()) for frame in service.link.published]
    made = simulate.agent(simulate.Subject(seed=1), _eye(), session.spec.frame_period)

    def world(trial, values, index, **given):
        service.link.queue(Stop(by=JAKE))
        return made(trial, values, index, **given)

    world.facts = made.facts
    session.world = world

    _step(service, StartRun(by=JAKE, task="calibration.py", values={}, trials=1000,
                            acknowledged=("warnings", "pump calibration", "eye tracker")))

    refused = [row for row in service.link.published if getattr(row, "refusals", ())]
    lines = _rows(tmp_path, "trials.jsonl", session.spec.session_id)
    assert lines, refused[-1].refusals if refused else "the run did not start"
    first = lines[0]["params"]
    assert (first["target_x"], first["target_y"]) == (0.0, 0.0)
    assert first["cal_window"] == calblock.Settings().first_window_deg


# --- Drift, on the tasks' own fixations (the plan's Task 10; the design's §8) ---------------------


def _drifted(**realism) -> simeye.Eye:
    """An eye whose signal has drifted 0.4° across since before the session (`Realism.jumps`), each
    fixation exactly on its aim and P4 seen everywhere, so drift is all that moves gaze."""
    fields = dict(p4_limit_deg=90.0, scatter_deg=0.0, jumps=((0.0, 0.4, 0.0),))
    fields.update(realism)
    return _eye(**fields)


def _drifting(tmp_path: Path, monkeypatch, hook=None, *, task: str = DETECTION, trials: int = 14,
              eye=None):
    """A usual day's session of `task` on yesterday's map, carried, on a drifted eye."""
    _yesterday(tmp_path, monkeypatch)
    return _session_of(tmp_path, monkeypatch, eye or _drifted(), _Desk(hook), task=task,
                       trials=trials)


def _once(when, *commands):
    """A hook that queues `commands` at the first drain `when(session)` is true at, and never
    again."""
    sent = []

    def hook(session, where):
        if where == "drain" and not sent and when(session):
            sent.append(session.drift.count)
            return list(commands)
        return []
    return hook, sent


def _shifts(root: Path) -> list[dict]:
    return [row for row in _rows(root, EYE_MAPS) if row["row"] == "shift"]


def test_the_log_says_when_what_who_and_from_what(tmp_path, monkeypatch):
    """§8: a shift by hand is one row of `eye_maps.jsonl` with the clock time, the trial, the offset
    per eye, the old and new version, who, and the fixations it came from, each with its trial,
    point, hold and reading; the new net total is the old less each eye's median; the map's file
    names the new version; the feed says it; and the trials after it are scored through it."""
    hook, sent = _once(lambda session: session.drift.count >= 5, EyeCommand(by=JAKE, act="shift"))
    session = _drifting(tmp_path, monkeypatch, hook)
    measured = {}

    def watch(session, where):
        if where == "drain" and not sent and session.drift.count >= 5:
            measured.update(left=session.drift.offset("left"),
                            right=session.drift.offset("right"))
        return hook(session, where)
    session.link.hook = watch

    session.run()

    (row,) = _shifts(tmp_path)
    carried = _rows(tmp_path, EYE_MAPS)[0]
    assert (row["was"], row["version"]) == (carried["version"], carried["version"] + 1)
    assert row["by"] == {"kind": "box", "name": "jake"} and "by hand" in row["why"]
    from wl_xcon.record import _local

    assert row["at"] > WALL and row["at_local"] == _local(row["at"])
    lines = _rows(tmp_path, "trials.jsonl")
    for which in ("left", "right"):
        eye = row[which]
        assert eye["offset"] == pytest.approx([-v for v in measured[which]])
        assert eye["net"] == pytest.approx(
            [a + b for a, b in zip(carried[which]["offset"], eye["offset"])])
        assert len(eye["fixations"]) == 5
        for fixed in eye["fixations"]:
            assert fixed["point"] == [0.0, 0.0] and fixed["hold_s"] >= 0.3
            assert fixed["offset"] == pytest.approx(fixed["gaze"])
            assert fixed["trial_number"] in {line["trial_number"] for line in lines}
    assert row["trial_number"] == max(one["trial_number"] for one in row["left"]["fixations"])
    assert measured["left"][0] == pytest.approx(0.4, abs=0.1), "the drift, through yesterday's map"
    assert f"mapping_version: {row['version']}\n" in (_xcon(tmp_path) / EYE_CALIBRATION).read_text()
    assert {line["mapping_version"] for line in lines if line["trial_number"] > row["trial_number"]
            } == {row["version"]}
    assert any(kind == "eye" and str(by).startswith("jake") and "a shift by hand" in said
               for kind, by, _, said in session._controls)


def test_a_second_shift_at_once_is_refused_and_corrects_nothing(tmp_path, monkeypatch):
    """Review Focus 5: a shift pressed twice in a row. The second, at the same boundary, finds no
    fixations since the first and is refused saying so; the net shift and the version stand as the
    first left them."""
    shift = EyeCommand(by=JAKE, act="shift")
    hook, sent = _once(lambda session: session.drift.count >= 3, shift, shift)
    session = _drifting(tmp_path, monkeypatch, hook, trials=6)

    session.run()

    (row,) = _shifts(tmp_path)
    assert sent == [3]
    assert [why for name, by, why in session.refusals if name == "eye"] == [
        "no central fixations since the last change, so the shift is refused"]
    maps = session.eyemaps
    assert maps.current.version == row["version"]
    assert [list(offset) for offset in maps.current.offsets] == [row["left"]["net"],
                                                                 row["right"]["net"]]


def test_the_switch_shifts_only_with_ten_in_and_past_the_limit(tmp_path, monkeypatch):
    """§8: automatic correction, switched on, does what the button does once all ten fixations are
    in and the warning is passed: at the boundary after the tenth, its row by `automatic` and from
    those ten. Turning it on is a `switch` row. Gaze then reads true, so it shifts no more."""
    hook, _ = _once(lambda session: True, EyeCommand(by=JAKE, act="automatic", choice="on"))
    session = _drifting(tmp_path, monkeypatch, hook, trials=24)
    counts = []

    def watch(session, where):
        if where == "drain":
            counts.append((session.drift.count, session.eyemaps.current.version))
        return hook(session, where)
    session.link.hook = watch

    session.run()

    rows = _rows(tmp_path, EYE_MAPS)
    (switch,) = [row for row in rows if row["row"] == "switch"]
    assert (switch["name"], switch["was"], switch["now"]) == ("automatic", "off", "on")
    assert switch["by"] == {"kind": "box", "name": "jake"}
    (row,) = _shifts(tmp_path)
    assert row["by"] == {"kind": "system", "name": "automatic"}
    assert "automatic drift correction" in row["why"]
    assert [len(row[eye]["fixations"]) for eye in ("left", "right")] == [10, 10]
    assert row["left"]["offset"][0] == pytest.approx(-0.4, abs=0.1)
    before = [count for count, version in counts if version == row["was"]]
    assert max(before) == 9, "never shifted before the tenth"
    assert session.eye_frame.automatic is True and not session.eye_frame.drift_warning
    lines = _rows(tmp_path, "trials.jsonl")
    assert {line["mapping_version"] for line in lines if line["trial_number"] > row["trial_number"]
            } == {row["version"]}
    assert {line["mapping_version"] for line in lines if line["trial_number"] <= row["trial_number"]
            } == {row["was"]}


def test_the_switch_left_off_never_shifts(tmp_path, monkeypatch):
    """§8: off at the start, and off it never shifts, however far drift goes."""
    session = _drifting(tmp_path, monkeypatch, trials=24)

    session.run()

    assert _shifts(tmp_path) == [] and session.drift.count == 10
    frame = session.eye_frame
    assert frame.automatic is False and frame.drift_warning and frame.drift_count == 10
    assert frame.drift_used[0] == pytest.approx(0.4, abs=0.05)


def test_a_shift_outside_a_run_is_refused_saying_why(tmp_path, monkeypatch):
    """§8, "between runs they are gray and say why, since a command sent then is refused": the
    frame's reason, and the refusal of a shift sent all the same."""
    _yesterday(tmp_path, monkeypatch)
    spec = _spec(tmp_path, DETECTION, trials=6, bounds=_bounds())
    link = _Desk()
    session = _session(tmp_path, monkeypatch, spec, link, service=True)
    link.session = session
    session.world = simulate.agent(simulate.Subject(seed=1), _drifted(), spec.frame_period)
    session.run(RunSpec(task=DETECTION, trials=6, seed=2, values={}))
    assert session.phase == "between_runs" and session.drift.count >= 3

    session._command(EyeCommand(by=JAKE, act="shift"), 6)

    assert session.eye_frame.shift_why == "no run is in progress, and a shift is made only in one"
    assert session.refusals[-1] == ("eye", JAKE, "no run is in progress, so a command for a run is "
                                                 "not applied; start a run first")
    assert _shifts(tmp_path) == []


def test_a_shift_in_a_pause_holds_from_the_next_trial(tmp_path, monkeypatch):
    """§8, "while a run is open, paused or not": pressed while the run is held paused, the shift is
    made then, and the trials after the pause are scored through the new version."""
    from wl_xcon.link import Pause, Resume

    paused = []

    def hook(session, where):
        if where == "drain" and not paused and session.drift.count >= 3:
            paused.append("asked")
            return [Pause(by=JAKE)]
        if where == "idle" and paused == ["asked"] and session.paused_at is not None:
            paused.append(session.eyemaps.current.version)
            return [EyeCommand(by=JAKE, act="shift"), Resume(by=JAKE)]
        return []
    session = _drifting(tmp_path, monkeypatch, hook, trials=8)

    session.run()

    (row,) = _shifts(tmp_path)
    assert paused == ["asked", row["was"]], "made while paused"
    lines = _rows(tmp_path, "trials.jsonl")
    first_after = min(line["trial_number"] for line in lines
                      if line["mapping_version"] == row["version"])
    assert first_after == row["trial_number"] + 1
    assert {line["mapping_version"] for line in lines if line["trial_number"] < first_after} == {
        row["was"]}


def test_a_task_with_no_central_fixation_says_not_measured(tmp_path, monkeypatch):
    """§8: a task whose fixation point is not within 1° of center gives no central fixation, and the
    strip says drift is not measured; the shift's button says there is nothing to shift by. A task
    with one is measured."""
    source = Path(DETECTION).read_text()
    off = tmp_path / "off_center_detection.py"
    off.write_text(source.replace('Stimulus("fix", at=(0.0, 0.0)', 'Stimulus("fix", at=(5.0, 0.0)')
                   .replace('Window("fix", at=(0.0, 0.0)', 'Window("fix", at=(5.0, 0.0)'))
    session = _drifting(tmp_path, monkeypatch, task=str(off), trials=4)

    session.run()

    frame = session.eye_frame
    assert frame.drift_measured is False and frame.drift_count == 0
    assert frame.drift_used is None and not frame.drift_warning
    assert frame.shift_why == "no central fixations since the last change"
    assert {line["outcome"] for line in _rows(tmp_path, "trials.jsonl")} & {"correct", "no_response"}

    _then(session, DETECTION, trials=4)
    assert session.eye_frame.drift_measured is True and session.eye_frame.drift_count >= 3

    # Each trial says so as it is made, for a task whose trials differ.
    from wl_xcon.cli import _load_task

    trial = _load_task(off).trial
    session._drift_watch(trial, {}, object(), session.eyemaps.current, session._eye_rule())
    assert session.eye_frame.drift_measured is False


def test_a_rerun_is_suggested_past_one_degree(tmp_path, monkeypatch):
    """§8: the strip suggests rerunning the dots once an eye's net shift since the last calibration
    passes 1°: at 1.0° it does not, at 1.01° it does."""
    session = _drifting(tmp_path, monkeypatch, trials=1)
    session.run()
    maps = session.eyemaps
    assert maps.current.offsets == ((0.0, 0.0), (0.0, 0.0))
    assert session.eye_frame.rerun_suggested is False

    maps.shift((0.6, 0.8), (0.0, 0.0), "a test's", JAKE, WALL, None, ((), ()))
    assert session.eye_frame.rerun_suggested is False, "1.0° exactly"
    maps.shift((0.0, 0.0), (0.0, -1.01), "a test's", JAKE, WALL, None, ((), ()))
    assert session.eye_frame.rerun_suggested is True
    assert session.eye_frame.shift_left == pytest.approx((0.6, 0.8))
    assert session.eye_frame.drift_count == 0, "a new version starts the list over"


def test_a_shift_with_no_map_or_in_a_block_is_refused_saying_why(tmp_path, monkeypatch):
    """§8: a first-ever session's task has no map to shift, and the block's own map is shifted on
    its own center, never by drift: each is gray on the strip and refused, saying so."""
    hook, _ = _once(lambda session: session.drift.count >= 0, EyeCommand(by=JAKE, act="shift"))
    alone = _session_of(tmp_path, monkeypatch, _drifted(), _Desk(hook), task=DETECTION, trials=3)
    alone.run()
    assert [why for name, by, why in alone.refusals if name == "eye"] == [
        "no eye has a map to shift, so the shift is refused"]

    seen = []

    def during(session, where):
        if where == "drain" and session._block is not None and not seen:
            seen.append(session.eye_frame.shift_why)
            return [EyeCommand(by=JAKE, act="shift")]
        return []
    block = tmp_path / "block"
    session = _session_of(block, monkeypatch, _eye(), _Desk(during))
    session.run()
    reason = "the calibration block is running, and its map is shifted on its own center"
    assert seen == [reason]
    assert [why for name, by, why in session.refusals if name == "eye"] == [
        f"{reason}, so the shift is refused"]
    assert session.eye_frame.drift_measured is False, "a block's dots measure no drift"


def test_drift_s_settings_are_console_settings_recorded_as_they_change(tmp_path, monkeypatch):
    """The PI's rule (every number a console setting), for §13's drift rows: a setting changed from
    the console holds from the next trial and is a `setting` row; `automatic` by `set` is the
    switch; a value that cannot be is refused with the reason, and drift goes on as before."""
    hook, _ = _once(lambda session: True,
                    EyeCommand(by=JAKE, act="set", name="warn_deg", value=0.5),
                    EyeCommand(by=JAKE, act="set", name="over", value=4.0),
                    EyeCommand(by=JAKE, act="set", name="least", value=5.0),
                    EyeCommand(by=JAKE, act="set", name="automatic", value="on"),
                    EyeCommand(by=JAKE, act="set", name="automatic", value="maybe"))
    session = _drifting(tmp_path, monkeypatch, hook, trials=6)

    session.run()

    settings = session.drift.settings
    assert (settings.warn_deg, settings.over, settings.least, settings.automatic) == (
        0.5, 4, 3, True)
    rows = _rows(tmp_path, EYE_MAPS)
    assert [(row["name"], row["was"], row["now"]) for row in rows if row["row"] == "setting"] == [
        ("warn_deg", 0.3, 0.5), ("over", 10, 4)]
    assert [(row["was"], row["now"]) for row in rows if row["row"] == "switch"] == [("off", "on")]
    refused = [why for name, by, why in session.refusals if name in ("least", "automatic")]
    assert refused == [
        "least is no more than over, 4, not 5, so it is refused and drift is measured as before",
        "automatic drift correction is turned 'on' or 'off', not 'maybe', so it is refused"]
    assert session.eye_frame.drift_over == 4 and session.drift.count == 4
    assert not _shifts(tmp_path), "0.4° is under the warning of 0.5°"


# --- The task's code, from the library (the plan's Task 13) --------------------------------------

#: **The gaze-calibration task's code**, allocated in wl-xtasks (`tasks/gaze_calibration.py`), the
#: next free after the pop-out's 100, and never moved: wl-xpreproc knows a calibration block by it.
GAZE_CALIBRATION = 101


def _library() -> str:
    """wl-xtasks' gaze calibration. Never skipped where a checkout is required."""
    root = Path(__file__).resolve().parents[1]
    for held in (root / "wl-xtasks", root.parent / "wl-xtasks"):
        path = held / "tasks" / "gaze_calibration.py"
        if path.is_file():
            return str(path)
    if os.environ.get("WLX_REQUIRE_XTASKS") == "1":  # pragma: no cover -- CI's
        pytest.fail("WLX_REQUIRE_XTASKS=1 but no wl-xtasks checkout holds tasks/gaze_calibration.py")
    pytest.skip("no wl-xtasks checkout holding tasks/gaze_calibration.py")


def test_the_librarys_calibration_plays_as_this_checkouts():
    """wl-xtasks' `gaze_calibration.py` and this checkout's `tasks/calibration.py`, the engine's
    fixture, are one block: the same trial, settings, meanings, reaction time and reward, so what
    this suite proves of one holds for the other; only the library's declares a code and a home."""
    from wl_xcon.cli import _load_task

    theirs, ours = _load_task(Path(_library())), _load_task(Path(CALIBRATION))

    assert (theirs.name, theirs.code, theirs.home) == ("gaze_calibration", GAZE_CALIBRATION,
                                                       "calibration")
    assert calblock.is_block(theirs)
    declared = ("name", "title", "designed_by", "design_documents", "code", "home")
    assert replace(theirs, **{field: getattr(ours, field) for field in declared}) == ours


@pytest.fixture
def _coded(tmp_path, monkeypatch):
    """A first session whose block is the library's, then a detection run, then the dots run again
    in the middle of a second: its card's words."""
    asked = []

    def rerun(session, where):
        played = [row for row in _rows(tmp_path, "trials.jsonl") if row["run"] == 1]
        if where == "drain" and len(played) == 2 and not asked:
            asked.append(True)
            return [EyeCommand(JAKE, "rerun")]
        return []

    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(rerun), task=_library())
    session.run()
    assert session.stop_kind == "completed", session.stopped_because
    _then(session, DETECTION)
    assert asked and any(line.get("interlude") for line in _rows(tmp_path, "trials.jsonl"))
    return session


def test_the_session_start_block_strobes_the_calibration_tasks_code(_coded, tmp_path):
    """The design's §12: the session-start run's `RUN_START` and `BLOCK_START` words carry the
    calibration task's code, 101 and not 0, and so does its start row; the task after it, which
    declares none, strobes 0; and a rerun's dots open no block, so its code is on no second one."""
    from wl_xcon.encode import BLOCK_START, RUN_ESCAPE

    words = list(_coded.card.inner.codes)

    def codes(marker: int) -> list[int]:
        # The escape, its number, its task's code, and the checksum (`encode.words_for_block`), which
        # tells an escape from a payload or checksum word of the same value.
        return [words[at + 2] for at, word in enumerate(words[:-3]) if word == marker
                and words[at + 3] == marker ^ words[at + 1] ^ words[at + 2]]

    assert codes(RUN_ESCAPE) == codes(BLOCK_START) == [GAZE_CALIBRATION, 0]
    starts = [row for row in _rows(tmp_path, "runs.jsonl") if row["event"] == "start"]
    assert [(row["task"], row["task_code"]) for row in starts] == [
        ("gaze_calibration", GAZE_CALIBRATION), ("fixation_detection", 0)]


@pytest.mark.skipif(_read_their_map is None, reason="wl-xpreproc's decoder is not on the path")
def test_wl_preproc_reads_the_session_start_block_as_a_calibration(_coded, monkeypatch):
    """wl-xpreproc's own decoder and assembler read the session's words with no error: the first
    block is a calibration by its own rule (`schema.eye.is_calibration_block`, its text run here
    since its module needs a database) with `GAZE_CALIBRATION_TASK_CODE` at the allocated number,
    as it is asked to mirror it; the task's block is not; and the rerun's dots are inside that
    block, bounded by 258 and 259."""
    import ast
    import inspect
    from wl_xsavefile.contracts import events
    from wl_xsavefile.events.assemble import assemble

    stream = [(at * 0.001, word) for at, word in enumerate(_coded.card.inner.codes)]
    decoded = events.decode_stream(stream)
    read = assemble(decoded)
    source = (Path(inspect.getfile(events)).parents[1] / "schema" / "eye.py").read_text()
    (rule,) = [node for node in ast.parse(source).body
               if isinstance(node, ast.FunctionDef) and node.name == "is_calibration_block"]
    held: dict = {}
    exec(compile(ast.Module([rule], []), "is_calibration_block", "exec"), held)
    is_calibration = held["is_calibration_block"]

    monkeypatch.setattr(events, "GAZE_CALIBRATION_TASK_CODE", GAZE_CALIBRATION)

    assert read.errors == []
    assert [is_calibration(block.task_type) for block in read.blocks] == [True, False]
    monkeypatch.setattr(events, "GAZE_CALIBRATION_TASK_CODE", GAZE_CALIBRATION + 1)
    assert not any(is_calibration(block.task_type) for block in read.blocks)
    task_block = read.blocks[1]
    (opens,), (closes,) = ([at for at, word in stream if word == code] for code in (258, 259))
    assert task_block.start_s < opens < closes < task_block.end_s


# --- A demo session for wl-xpreproc (`tools/calibration_session.py`) -----------------------------


def _lines_of(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def _drift_at(optics: dict, n: int) -> tuple[float, float]:
    """The true drift at sample `n`, by `optics.json`'s `drift`."""
    total = (0.0, 0.0)
    for step in optics["drift"]:
        if n >= step["from_n"]:
            total = tuple(step["total_deg"])
    return total


@pytest.fixture(scope="module")
def _demo(tmp_path_factory):
    """The demo session as the tool makes it, once: the folder given it, and the session's own."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "calibration_session",
        Path(__file__).resolve().parents[1] / "tools" / "calibration_session.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    out = tmp_path_factory.mktemp("demo") / "demo"
    _library()
    return out, tool.session(out, start=WALL, task=tool.calibration_task())


@pytest.mark.skipif(_read_their_map is None, reason="wl-xpreproc's decoder is not on the path")
def test_the_demo_calibration_session_is_whole_and_its_samples_lie_on_its_words(_demo):
    """`tools/calibration_session.py`'s session, what wl-xpreproc tests its fit with: closed, with
    its manifest and its `DONE`, saying it is a demo and naming no folder of this computer; the
    library's calibration, code 101, then a task; every one of the 19 dots held. **Its words and its
    raw samples are on one clock**: over the end of each hold, by its own words (`FIXATION_ACQUIRED`
    and `FIXATION_END`, by wl-xpreproc's decoder), the samples, one a frame, look at the dot the hold's
    `TARGET_POSITION` names and give the raw vector the true optics give there, moved by the true
    drift that `optics.json` says was in force at that sample."""
    from wl_xcon import codes
    from wl_xsavefile.contracts import events

    root = Path(__file__).resolve().parents[1]
    out, folder = _demo
    xcon = folder / "xcon"
    assert (folder / "session_manifest.yaml").is_file() and (xcon / "DONE").is_file()
    assert json.loads((xcon / "config.json").read_text())["demo"]["gaze"] == "simulated optics"
    for path in xcon.iterdir():
        assert str(root) not in path.read_text() and str(out) not in path.read_text(), path

    rows = _lines_of
    starts = [row for row in rows(xcon / "runs.jsonl") if row["event"] == "start"]
    assert [row["task_code"] for row in starts] == [GAZE_CALIBRATION, 0]
    block = [row for row in rows(xcon / "trials.jsonl") if row["run"] == 0]
    assert {(row["params"]["target_x"], row["params"]["target_y"]) for row in block
            if row["outcome"] == "correct"} == set(DOTS) and len(DOTS) == 19

    samples = rows(out / "samples.jsonl")
    seen = [sample[side] for sample in samples for side in ("left", "right")]
    lost = [one for one in seen if not one["valid"]]
    assert 20 < len(lost) < 0.01 * len(seen) and {one["why"] for one in lost} == {"no P1",
                                                                                 "P4 lost"}
    assert all(one["p1"] is None and one["p4"] is None for one in lost), "lost is null, never zero"
    held_at = [one["p4"] for one in seen if one["valid"]]
    assert min(min(p4) for p4 in held_at) > 200.0 and held_at[0] != held_at[-2]
    at = [sample["at"] for sample in samples]
    assert at == sorted(at) and min(b - a for a, b in zip(at, at[1:])) > 0.004
    optics = json.loads((out / "optics.json").read_text())
    eyes = {side: simeye.Optics(**optics[side]) for side in ("left", "right")}
    assert [sample["n"] for sample in samples] == list(range(len(samples)))
    assert len(optics["drift"]) == 2
    assert all(step["at"] == at[step["from_n"]] for step in optics["drift"])
    decoded = events.decode_stream([(row["at"], row["word"]) for row in rows(xcon / "words.jsonl")])
    holds, place, since = 0, None, None
    for event in decoded:
        code = getattr(event, "code", None)
        if getattr(event, "escape", None) == events.Escape.TARGET_POSITION and event.words[0] == 0:
            place = [events.decode_dva(word) for word in event.words[1:]]
        elif code == codes.FIXATION_ACQUIRED:
            since = event.time_s
        elif code == codes.FIXATION_END and since is not None:
            # Its last 0.2 s: a hold can open while the eye is still on the dot before, where that
            # dot lies inside this one's window, as the block's own reading allows for.
            assert event.time_s - since > 0.19
            held = [sample for sample in samples
                    if event.time_s - 0.2 <= sample["at"] < event.time_s]
            assert len(held) in (47, 48, 49), "one sample a frame through the hold"
            for sample in held:
                assert separation_deg(*sample["looked"], *place) < 1.5
                x, y = _drift_at(optics, sample["n"])
                meant = sample["looked"][0] + x, sample["looked"][1] + y
                for side, eye in eyes.items():
                    seen = sample[side]
                    if not seen["valid"]:
                        continue
                    raw = [a - b for a, b in zip(seen["p1"], seen["p4"])]
                    # A degree is about 0.0025 of the raw signal, and the noise 0.02 of one.
                    assert raw == pytest.approx(eye.raw(*meant), abs=0.0004)
            holds, since = holds + 1, None
    keyed = [row for row in rows(xcon / "controls.jsonl")
             if row["kind"] == "by_hand" and row["accepted"]]
    played = rows(xcon / "trials.jsonl")
    assert keyed and holds == len(played) - len(keyed), "a dot accepted by key has no hold"


@pytest.mark.skipif(_read_their_map is None, reason="wl-xpreproc's decoder is not on the path")
def test_the_demo_session_holds_a_shift_then_a_reruns_new_map_chosen(_demo):
    """After the block's `map` rows the session's `eye_maps.jsonl` holds, in order, a `shift`, the
    `choice` `use_new` and the rerun's `map`, each by the person at the console: the shift after the
    first drift, on ten of the task's own fixations, each eye moved by minus the true drift; the
    choice after the second, the new map missing by less in both eyes on the rerun's dots; and every
    trial cites the map in force, the rerun's dots the old one, as do the task's until the choice."""
    out, folder = _demo
    kept = _lines_of(folder / "xcon" / EYE_MAPS)
    lines = _lines_of(folder / "xcon" / "trials.jsonl")
    drift = json.loads((out / "optics.json").read_text())["drift"]

    assert [row["row"] for row in kept[-4:]] == ["map", "shift", "choice", "map"]
    assert {row["row"] for row in kept[:-3]} == {"map"}
    last, shift, choice, new = kept[-4:]
    block = last["version"]
    assert [(row["was"], row["version"]) for row in kept[-3:]] == [
        (block, block + 1), (block + 1, block + 1), (block + 1, block + 2)]
    assert last["by"] is None
    assert [row["by"] for row in kept[-3:]] == [{"kind": "box", "name": "demo"}] * 3

    task = [line for line in lines if line["run"] == 1 and "interlude" not in line]
    dots = [line for line in lines if "interlude" in line]
    numbers = [line["trial_number"] for line in dots]
    assert {(line["params"]["target_x"], line["params"]["target_y"]) for line in dots} == set(DOTS)
    assert numbers == list(range(numbers[0], numbers[-1] + 1)), "the dots together"
    assert drift[0]["at"] < shift["at"] < drift[1]["at"] < choice["at"] <= new["at"]
    assert shift["trial_number"] < numbers[0]
    assert choice["trial_number"] == new["trial_number"] == numbers[-1]
    for which in ("left", "right"):
        fixed = [one["trial_number"] for one in shift[which]["fixations"]]
        assert fixed == list(range(shift["trial_number"] - 9, shift["trial_number"] + 1))
        assert shift[which]["offset"] == pytest.approx([-v for v in drift[0]["moved_deg"]], abs=0.2)
        assert {hold["trial_number"] for hold in new[which]["holds"]} == set(numbers)
        assert new[which]["offset"] == [0.0, 0.0]
        old_miss, new_miss = (choice["scores"][one][which]["miss_deg"] for one in ("old", "new"))
        assert new_miss < 0.5 < old_miss
    assert choice["choice"] == "use_new"

    assert {line["mapping_version"] for line in dots} == {block + 1}
    cited = {version: [line["trial_number"] for line in task if line["mapping_version"] == version]
             for version in (block, block + 1, block + 2)}
    assert sum(map(len, cited.values())) == len(task)
    assert cited[block][-1] == shift["trial_number"] and cited[block + 1][0] == cited[block][-1] + 1
    assert cited[block + 1][-1] > numbers[-1], "the task on the old map until the choice"
    assert cited[block + 2][0] == cited[block + 1][-1] + 1 and len(cited[block + 2]) >= 10


@pytest.mark.skipif(_read_their_map is None, reason="wl-xpreproc's decoder is not on the path")
def test_the_demo_sessions_maps_read_true_after_each_change(_demo):
    """**Each map's row, applied to the raw samples, against where the eyes truly looked**: over the
    ends of the task's fixations, by wl-xpreproc's decoder, the median of (gaze - looked) is within
    0.2 deg in each eye from the shift to the second drift, and on the rerun's map; and is past the
    0.3 deg warning from each drift until its correction, so each corrects something. Within 0.2, as
    a map fitted to one hold a dot, each 0.2 deg about it, is itself off by some of that."""
    from statistics import median

    from wl_xcon import codes
    from wl_xcon.calibration import EyeMap
    from wl_xsavefile.contracts import events

    out, folder = _demo
    xcon = folder / "xcon"
    maps: dict = {}
    for row in _lines_of(xcon / EYE_MAPS):
        for which in ("left", "right"):
            eye = row.get(which)
            if row["row"] == "map":
                maps[row["version"], which] = (EyeMap(
                    Model(eye["kind"]), tuple(eye["x"]), tuple(eye["y"]), eye["conditioning"],
                    eye["rms_residual_deg"], eye["n_points"]), eye["offset"])
            elif row["row"] == "shift":
                maps[row["version"], which] = (maps[row["was"], which][0], eye["net"])
    lines = _lines_of(xcon / "trials.jsonl")
    samples = _lines_of(out / "samples.jsonl")
    steps = [step["from_n"]
             for step in json.loads((out / "optics.json").read_text())["drift"]]
    off: dict = {}
    trial = -1
    for event in events.decode_stream(
            [(row["at"], row["word"]) for row in _lines_of(xcon / "words.jsonl")]):
        code = getattr(event, "code", None)
        if code == TRIAL_START:
            trial += 1
        line = lines[trial]
        if code != codes.FIXATION_END or line["run"] != 1 or "interlude" in line:
            continue
        held = [one for one in samples if event.time_s - 0.2 <= one["at"] < event.time_s]
        drifts = {sum(one["n"] >= step for step in steps) for one in held}
        if len(drifts) != 1:
            continue  # the step fell in this hold
        for which in ("left", "right"):
            eye_map, (dx, dy) = maps[line["mapping_version"], which]
            misses = []
            for one in held:
                if one[which]["valid"]:
                    x, y = eye_map.degrees(tuple(
                        a - b for a, b in zip(one[which]["p1"], one[which]["p4"])))
                    misses.append((x + dx - one["looked"][0], y + dy - one["looked"][1]))
            off.setdefault((line["mapping_version"], *drifts, which), []).append(
                [median(axis) for axis in zip(*misses)])
    assert trial == len(lines) - 1

    block = max(version for version, _ in maps) - 2
    miss = {key: math.hypot(*(median(axis) for axis in zip(*each))) for key, each in off.items()}
    assert set(miss) == {(version, drifts, which) for which in ("left", "right")
                         for version, drifts in ((block, 0), (block, 1), (block + 1, 1),
                                                 (block + 1, 2), (block + 2, 2))}
    for (version, drifts, which), far in miss.items():
        if version == block + drifts:
            assert far < 0.2, (version, drifts, which, far)
        else:
            assert far > 0.3, (version, drifts, which, far)


@pytest.mark.skipif(_read_their_map is None, reason="wl-xpreproc's decoder is not on the path")
def test_wl_preproc_reads_the_demo_session_with_its_rerun(_demo):
    """wl-xpreproc's own readers take the session whole: its decoder and assembler find no error, two
    blocks, the rerun's dots inside the task's, bounded by one 258 and one 259; and its map reader
    takes `eye_calibration.yaml`, the rerun's map, for both eyes."""
    from wl_xcon.codes import CALIBRATION_END, CALIBRATION_START
    from wl_xsavefile.contracts import events
    from wl_xsavefile.events.assemble import assemble

    _, folder = _demo
    xcon = folder / "xcon"
    stream = [(row["at"], row["word"]) for row in _lines_of(xcon / "words.jsonl")]
    read = assemble(events.decode_stream(stream))
    assert read.errors == [] and len(read.blocks) == 2
    (opens,), (closes,) = ([at for at, word in stream if word == code]
                           for code in (CALIBRATION_START, CALIBRATION_END))
    assert read.blocks[1].start_s < opens < closes < read.blocks[1].end_s
    theirs = _read_their_map(xcon / EYE_CALIBRATION)
    assert theirs is not None and theirs.left is not None and theirs.right is not None
    version = _lines_of(xcon / EYE_MAPS)[-1]["version"]
    assert f"mapping_version: {version}\n" in (xcon / EYE_CALIBRATION).read_text()


# --- A live source over a real socket (the plan's Task 9) -------------------------------------


class _Bench:
    """**A fake OpenIris on loopback**: answers each `WAITFORDATA` from a thread of its own with the
    datagram a test has put up, once, and says nothing when there is none."""

    def __init__(self) -> None:
        import socket
        import threading

        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.settimeout(0.01)
        self.port = self.socket.getsockname()[1]
        self.datagram: bytes | None = None
        self.asked = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                request, who = self.socket.recvfrom(64)
            except OSError:
                continue
            self.asked += 1
            datagram, self.datagram = self.datagram, None
            if datagram is not None and request == b"WAITFORDATA":
                self.socket.sendto(datagram, who)

    def close(self) -> None:
        self._stop.set()
        self._thread.join(2.0)
        self.socket.close()


def test_a_calibration_over_a_real_socket(tmp_path, monkeypatch):
    """The plan's Task 9: a whole block on a simulated eye whose every sample is sent as an
    OpenIris datagram over loopback to a `UdpSource`, polled by `eye.Newest`'s thread. The frame
    waits, in this test only, for the datagram it has sent to come through, so the run is the same
    as one on the eye itself and the frame loop is not paced. A map for each eye, saved with the
    source `OpenIris` and its speed `not stated`."""
    from wl_xcon import eye as _live
    from wl_xcon.gaze import Tracked
    from wl_xcon.simeye import MAPPING

    import sys

    # Four threads pass each frame's datagram on; the default 5 ms before one is let in would be
    # most of every frame.
    was = sys.getswitchinterval()
    sys.setswitchinterval(0.0001)
    sent: list[str] = []
    real_parse = simeye.parse
    monkeypatch.setattr(simeye, "parse", lambda text, at: (sent.append(text), real_parse(text, at))[1])
    eye = _eye(message="openiris")
    bench = _Bench()
    source = _live.UdpSource(host="127.0.0.1", port=bench.port, timeout=0.0003)
    source.open()
    newest = _live.Newest(source, source.facts, idle_s=0.0)

    class Fed(Tracked):
        """`gaze.Tracked` reading `newest`, the simulated eye showing what the display draws and
        putting its sample on the bench, which the thread polls."""

        def __init__(self, trial, frame_period, values, mapping, eyes) -> None:
            Tracked.__init__(self, _live.Tracker(), MAPPING if mapping is None else mapping,
                             trial, frame_period, values, source=newest, eyes=eyes)

        def began(self, state, frame):
            eye.began(state, frame)
            Tracked.began(self, state, frame)

        def display(self, visible, frame):
            eye.see(visible, frame)
            before = newest.published
            eye.poll(0.0)
            bench.datagram = sent[-1].encode()
            deadline = time.monotonic() + 5.0
            while newest.published == before:
                assert time.monotonic() < deadline, "the datagram never came through the socket"
                time.sleep(0)
            Tracked.display(self, visible, frame)

    def make(trial, values, index, *, mapping=None, eyes=None):
        period = session.spec.frame_period
        eye.new_trial(trial, values, period)
        return Fed(trial, period, values, mapping, eyes)

    make.facts = newest.facts
    try:
        session = _session_of(tmp_path, monkeypatch, eye, _Desk())
        session.world = make

        session.run()

        assert session.stop_kind == "completed", session.stopped_because
        maps = session.eyemaps
        assert (maps.quality("left"), maps.quality("right")) == ("good", "good")
        rows = [row for row in _rows(tmp_path, EYE_MAPS) if row["row"] == "map"]
        assert rows, "a map was made"
        final = rows[-1]
        assert final["left"]["kind"] and final["right"]["kind"], "a map for each eye"
        assert final["source"] == "OpenIris" and final["speed_hz"] == "not stated"
        assert bench.asked > 0 and newest.taken > 0 and newest.error is None
    finally:
        sys.setswitchinterval(was)
        newest.close()
        bench.close()


# --- Where the eyes are now, for the console (the block's Task 12; its design §10) ---------------


class _Dropping(_Desk):
    """**The person at the rig, every gaze report lost** on its way: as a full send queue drops
    one, or a console that is not listening."""

    def publish_gaze(self, packet) -> None:
        return None


#: The fields of a row that read this host's own clocks (`clock.jsonl`'s `host`, `words.jsonl`'s
#: `mono`), which no two runs share: the only things a comparison of two runs leaves out.
_HOST_CLOCKS = ("host", "mono")


def _records(root: Path, session_id: str = SID) -> dict:
    """Every file the session wrote under `xcon/`, by its name: as bytes, or for a `.jsonl` its rows,
    each without the fields that read this host's clocks (`_HOST_CLOCKS`)."""
    folder = _xcon(root, session_id)
    written = {}
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix == ".jsonl":
            written[path.name] = [{key: value for key, value in json.loads(line).items()
                                   if key not in _HOST_CLOCKS}
                                  for line in path.read_text().splitlines()]
        else:
            written[path.name] = path.read_bytes()
    return written


def test_the_block_sends_where_the_eyes_are_at_most_every_0_05_s(tmp_path, monkeypatch):
    """The plan's Task 12: a block's trials send where the eyes are, `link.GazeNow`, from their
    frames, no more often than every `link.GAZE_EVERY_S` (12 frames apart at 240 Hz), each eye's
    position and the one in use through the map in force, and a hold counted up in the hold's own
    state, never beyond the trial."""
    from wl_xcon.link import GAZE_EVERY_S

    link = _Desk()
    session = _session_of(tmp_path, monkeypatch, _eye(), link)
    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    gazed = link.gazed
    assert gazed and not any(type(one).__name__ == "GazeNow" for one in link.published)
    assert session._gaze_every == math.ceil(GAZE_EVERY_S / PERIOD - 1e-9) == 12
    held = [one.hold_s for one in gazed if one.hold_s > 0]
    assert held and max(held) < 10.0
    # A hold counted up in its own state alone: the looks before it say 0.
    assert sum(1 for one in gazed if one.hold_s == 0.0) > len(gazed) / 4
    # Sent no more often than every 0.05 s: within a hold, each report 12 frames on.
    steps = [after.hold_s - before.hold_s for before, after in zip(gazed, gazed[1:])
             if after.hold_s > before.hold_s > 0]
    assert steps and min(steps) == pytest.approx(GAZE_EVERY_S)
    seen = [one for one in gazed if one.used is not None]
    assert seen and {one.eyes for one in seen} <= {"both", "left", "right"}
    assert all(one.eyes == "none" for one in gazed if one.used is None)
    assert session._gaze_world is None, "between trials no gaze is sent"


def test_gaze_telemetry_lost_changes_no_record(tmp_path, monkeypatch):
    """The plan's Task 12: where the eyes are now is lossy and never recorded. The same block on
    the same eye, its every gaze report kept or every one lost, writes the same record -- every
    file, every row, all but the host's own clocks (`_HOST_CLOCKS`) -- and ends the same way."""
    import shutil

    from wl_xcon import hostclock

    # An open's reading is dated by this clock, on a thread of its own.
    monkeypatch.setattr(hostclock, "_monotonic", lambda: 0.0)
    kept = _Desk()
    first = _session_of(tmp_path, monkeypatch, _eye(), kept)
    first.run()
    written = _records(tmp_path)
    # The same session again, in the same place, the first's folder gone so it is no earlier day.
    shutil.rmtree(tmp_path / "sessions")
    lost = _Dropping()
    second = _session_of(tmp_path, monkeypatch, _eye(), lost)
    second.run()

    assert kept.gazed and not lost.gazed
    assert (first.stop_kind, first.stopped_because) == (second.stop_kind, second.stopped_because)
    assert written and written == _records(tmp_path)
    assert first.eye_frame == second.eye_frame


def test_the_frames_gaze_send_builds_nothing(tmp_path, monkeypatch):
    """The plan's Task 12 and the hot path: the per-frame send reads the frame's gaze into numbers
    made once and fills a packet made once. What it runs on a block's live world, followed as it
    runs (`_builds.built_on`) and each function read whole, builds nothing."""
    from _builds import built_on

    from wl_xcon.link import Absent

    captured = {}

    class _Catching(_Desk):
        def publish_gaze(self, packet) -> None:
            session = self.session
            if "world" not in captured and session._gaze_world is not None:
                captured["world"] = session._gaze_world
                captured["holds"] = session._gaze_holds
                captured["frame"] = session._gaze_due - session._gaze_every
            return None

    link = _Catching()
    session = _session_of(tmp_path, monkeypatch, _eye(), link, trials=3)
    session.run()
    assert captured, "a block's trial sent a gaze report"

    session.link = Absent()
    session._gaze_world, session._gaze_holds = captured["world"], captured["holds"]
    session._gaze_due = 0
    assert built_on(session._gaze_now, captured["frame"]) == []
