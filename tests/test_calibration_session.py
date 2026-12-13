"""**The eye-calibration block in a real session** (the eye-calibration block's plan, Task 8; its
design §2, §3, §6, §7, §12 and §13): the block played by the rig's own trial loop on a simulated eye
with optics, its maps put in force and written (`eye_maps.jsonl`, `eye_calibration.yaml`), the eyes
each trial used (`eyes_used.jsonl`), each trial's `mapping_version`, a person's say in the block
(`link.EyeCommand`) and the warnings a task starting without a calibration gives.

Every session here runs in the simulator."""

from __future__ import annotations

import json
import math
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
    from wl_preproc.eye.xcon import read_xcon_map as _read_their_map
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
        f"{DETECTION} starts with eye map {unused['left_out']} left out: its run stopped while "
        f"its poor result awaited a choice, so map {unused['version']}, the one before it, is in "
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
    assert {line["mapping_version"] for line in _rows(tmp_path, "trials.jsonl")} == {1}
    assert session.eye_frame.used == "both"
    assert "both" in {row["eyes"] for row in _rows(tmp_path, EYES_USED)}
    (warned,) = _rows(tmp_path, "warnings.jsonl")
    assert (warned["code"], warned["detail"]) == ("eyes not calibrated", (
        f"{DETECTION} starts with no eye calibration this session, so its gaze is read through "
        f"map 1, last session's, not yet shifted to today's center; run the calibration block "
        f"first to put today's in force"))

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


# --- Warnings ----------------------------------------------------------------------------------


def test_a_task_without_a_calibration_warns_by_name_and_runs(tmp_path, monkeypatch):
    """§3: a task started in a session with gaze before any block has run is warned of, the warning
    accepted by name and recorded, and the run goes on; its lines cite version 0, no map."""
    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(), task=DETECTION, trials=4)

    session.run()

    assert session.stop_kind == "completed", session.stopped_because
    warned = _rows(tmp_path, "warnings.jsonl")
    assert [row["code"] for row in warned] == ["eyes not calibrated"]
    assert warned[0]["detail"].startswith(f"{DETECTION} starts with no eye calibration")
    assert {line["mapping_version"] for line in _rows(tmp_path, "trials.jsonl")} == {0}


def test_a_map_from_another_speed_is_warned_of(tmp_path, monkeypatch):
    """§3: yesterday's map was made at 500 images a second and today's tracker runs at 240: it is
    not the starting map, the block starts as a first session's, and a task says why."""
    _yesterday(tmp_path, monkeypatch, facts=SourceFacts(simulate.SIMULATED_EYE, speed_hz=500.0))
    session = _session_of(tmp_path, monkeypatch, _eye(), _Desk(), task=DETECTION, trials=2)

    session.run()

    codes = [row["code"] for row in _rows(tmp_path, "warnings.jsonl")]
    assert codes == ["eyes not calibrated", "eye map setup"]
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
    monkeypatch.setattr(sys, "getswitchinterval", sys.getswitchinterval)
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
