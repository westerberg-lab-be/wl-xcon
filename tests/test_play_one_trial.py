"""**The boundary between trials and the playing of one, lifted out of the trial loop** (the
eye-calibration block's plan, Task 6; its design, section 17 item 6): `Session._boundary`, one pass
from the drain to a held pause, and `Session._play`, one trial from its world's making to its
`TRIAL_END`, which the calibration block uses too. **No change in what any session records**, held
by six seeded sessions on injected clocks, recorded from the loop as it was.

Every session here runs in the simulator."""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest

import _cage
import _sessions
import _sync
from _rig import DIRECT, PATH as RIG_FILE, RIG
from _sessions import OPEN_ACCEPTED
from test_kiosk_open import _allocation, _kiosk_open, _Kiosked
from wl_xcon import codelog, display, hostclock
from wl_xcon.actor import Box
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.cli import _load_allocation, _load_task
from wl_xcon.codes import TRIAL_END, TRIAL_START
from wl_xcon.dio import Simulated as Card
from wl_xcon.encode import BLOCK_START
from wl_xcon.link import (
    EndSession, ManualReward, Mark, OpenSession, Pause, Resume, ResumeSession, ScheduleStop,
    SetParameter, Simulated, StartRun, Stop,
)
from wl_xcon.photometry import SRGB
from wl_xcon.record import SessionRecord
from wl_xcon.run import Scripted
from wl_xcon.service import Service
from wl_xcon.task import SaccadeTo
from wl_xcon.taskd import Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump

JAKE = Box("jake")
FRAMES = 240
SID = "2027-01-14_01"
DETECTION = "tasks/fixation_detection.py"
SEARCH = "tasks/visual_search.py"
ALLOCATION = "tasks/allocation.py"
#: Noon of the test box's day in the zone `_clocks` sets: every session's first wall instant.
ZONE = "America/New_York"
WALL = datetime.fromisoformat("2027-01-14T12:00:00-05:00").timestamp()

#: **What a digest leaves out, by file: the keys of its rows, or `None` for the whole file.** What the
#: start decided before the loop began -- the pre-flight's items and the warnings a start accepted --
#: which a new check or warning changes and the trial loop does not. **A key a later build adds to
#: every row is named here too, and the digests stand**: they are the loop's record before the lift,
#: which had none of it.
LEFT_OUT: dict[str, frozenset | None] = {
    # Which wl-xcon it was (XC-340): on each run's start row, in `config.json`, and on a kiosk's
    # `opened` and `restarted` rows.
    "runs.jsonl": frozenset({"preflight", "software"}),
    "config.json": frozenset({"software"}),
    "session.jsonl": frozenset({"software"}),
    "warnings.jsonl": None,
    # Every line's eye map since the eye-calibration block's Task 8, null in these sessions, which
    # have no gaze to map.
    # And the rig's own reaction time, on the lines that have one (XC-953; `tests/test_rig_rt.py`).
    "trials.jsonl": frozenset({"mapping_version", "rig_rt_s"}),
}


# --- what a session leaves ------------------------------------------------------------------------


class _Watched(Card):
    """**A card that notes, at each word, what was written before it**, so a row written a step
    early or late reads differently though its file ends the same: the files under `root` that grew
    since the last word and their lines, and the record's rows since then, by file, in the order
    they were written (`SessionRecord.write`)."""

    def __init__(self, root: Path, monkeypatch) -> None:
        super().__init__()
        self.root = root
        self.sent_after: list = []
        self.rows: list[str] = []
        write = SessionRecord.write

        def noted(record, name, line):
            self.rows.append(f"{record.directory.relative_to(root).as_posix()}/{name}")
            write(record, name, line)

        monkeypatch.setattr(SessionRecord, "write", noted)
        self._sizes: dict[Path, int] = {}
        self._lines: dict[str, int] = {}

    def emit(self, code: int) -> None:
        super().emit(code)
        grown = {}
        for path in sorted(self.root.rglob("*.jsonl")):
            size = path.stat().st_size
            was = self._sizes.get(path, 0)
            if size == was:
                continue
            self._sizes[path] = size
            name = path.relative_to(self.root).as_posix()
            if size < was:
                self._lines[name], was = 0, 0
            with path.open("rb") as raw:
                raw.seek(was)
                self._lines[name] = self._lines.get(name, 0) + raw.read().count(b"\n")
            grown[name] = self._lines[name]
        self.sent_after.append([code, grown, self.rows])
        self.rows = []


def _plain(value):
    """`value` with each number to nine decimals: a tangent or a matrix product can differ in its
    last bit from one machine to another, and no number a record holds means anything past that."""
    if isinstance(value, float):
        return round(value, 9) + 0.0
    if isinstance(value, dict):
        return {key: _plain(held) for key, held in value.items()}
    if isinstance(value, list):
        return [_plain(held) for held in value]
    return value


@dataclass
class Kept:
    """**What one session left**: every file under its folder as written, every word its card sent
    with what was written before it (`_Watched`) and the rows after the last, every volume its pump
    was asked for, and its consoles' links, whose frames no file holds and no digest covers."""

    files: dict[str, str]
    words: list
    paid: list
    links: tuple = ()

    def digest(self) -> str:
        """The record's SHA-256: each file's rows in order, its numbers by `_plain`; the words and
        what was written before each; the pump; but what is `LEFT_OUT`."""
        def held(name: str) -> bool:
            return LEFT_OUT.get(name.rpartition("/")[2], ()) is not None

        said = []
        for name, text in sorted(self.files.items()):
            if not held(name):
                continue
            said.append(f"== {name}")
            left_out = LEFT_OUT.get(name.rpartition("/")[2], ())
            try:
                rows = [json.loads(text)]
            except ValueError:
                try:
                    rows = [json.loads(line) for line in text.splitlines()]
                except ValueError:  # the session manifest, YAML: its text as written
                    said.append(text)
                    continue
            for row in rows:
                row = {key: value for key, value in row.items() if key not in left_out}
                said.append(json.dumps(_plain(row)))
        *words, last = self.words
        said += ["== words", *(
            json.dumps([code, {name: lines for name, lines in grown.items() if held(name)},
                        [name for name in rows if held(name)]]) for code, grown, rows in words)]
        said += [json.dumps([name for name in last if held(name)]),
                 "== pump", json.dumps(_plain(self.paid))]
        return hashlib.sha256("\n".join(said).encode("utf-8")).hexdigest()


def _kept(root: Path, card: _Watched, pump, *links) -> Kept:
    """What the session under `root` left: its folder's own path written `ROOT`, the checkout's
    `REPO`, its task's content hash `TASK` (it is the task's, not the loop's), each sync box
    request's drawn id `REQUEST`, and the instant a resume read off the disk `WHEN`."""
    files = {}
    for path in sorted((root / "sessions").rglob("*")):
        if path.is_dir():
            continue
        text = path.read_text(encoding="utf-8").replace(str(root), "ROOT")
        text = text.replace(str(Path(_cage.__file__).parents[1]), "REPO")
        text = re.sub(r"sha256:[0-9a-f]{64}|\b[0-9a-f]{64}\b", "TASK", text)
        text = re.sub(r'(?<="request_id": ")[0-9a-f]{32}', "REQUEST", text)
        text = re.sub(r"its record was last written at [^;]*;", "WHEN;", text)
        files[path.relative_to(root / "sessions").as_posix()] = text
    return Kept(files, [*card.sent_after, card.rows], list(pump.delivered), links)


# --- the six sessions -----------------------------------------------------------------------------


def _clocks(monkeypatch) -> None:
    """**Every clock a record is stamped from, fixed**: the zone its local times are said in; the
    host's monotonic clock, a second on at each word's stamp; the host's own clock and what keeps it
    synchronized. Each session's wall is its own frames on from `WALL`. Undo with `monkeypatch`,
    then `time.tzset()`."""
    monkeypatch.setenv("TZ", ZONE)
    time.tzset()
    ticks = itertools.count(1)
    monkeypatch.setattr(codelog, "_gettime", lambda clock: float(next(ticks)))
    monkeypatch.setattr(_sessions, "WALL", WALL)

    def read(kind_or_at, read_at=None):
        return hostclock.Reading("test", True, None, None,
                                 kind_or_at if read_at is None else read_at)

    monkeypatch.setattr(hostclock, "for_row", read)
    monkeypatch.setattr(hostclock, "for_warning", read)
    # An open's reading comes on a thread of its own and its row is then replaced: the same reading at
    # once and later, so that when it came changes nothing.
    monkeypatch.setattr(hostclock, "_monotonic", lambda: 0.0)
    monkeypatch.setattr(hostclock, "_unwaited", read)
    opening = hostclock.Opening
    monkeypatch.setattr(hostclock, "Opening", lambda *args, **given: opening(
        *args, **{**given, "host_time": lambda: WALL}))
    write = hostclock.write_row
    monkeypatch.setattr(hostclock, "write_row", lambda *args, **given: write(
        *args, **{**given, "host_time": lambda: WALL}))


def _spec(root: Path, task: str, **over) -> SessionSpec:
    fields = dict(
        task=task, allocation=ALLOCATION, root=root / "sessions", session_id=SID, subject="A",
        trials=8, frame_period=1 / FRAMES, seed=11, values={},
        bounds=Bounds(
            subject="A",
            ceilings={"reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
                      "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s")},
            minima={"daily_fluid": Floor(value=250.0, unit="mL")}),
        already_delivered_today=0.0, deployment=Deployment.RIG_FIXED, geometry=DIRECT,
        session_kind="training", calibration=SRGB)
    fields.update(over)
    return SessionSpec(**fields)


def _session(root: Path, monkeypatch, spec: SessionSpec, link, **parts) -> Session:
    """`spec`'s session on the simulators, the animal out of its cage and its head fixed, its wall
    its own frames on from `WALL`."""
    (root / "sessions").mkdir(parents=True, exist_ok=True)
    session = Session(spec, card=_Watched(root, monkeypatch), pump=Pump(), link=link, **parts)
    session.wall_clock = lambda: WALL + session.now() + getattr(link, "waited", 0.0)
    session.left_cage(at=WALL)
    session.head_fixed(at=session.wall_now())
    return session


def _ran(root: Path, session: Session) -> Kept:
    session.run()
    session.returned_to_cage(at=session.wall_now())
    session.end()
    return _kept(root, session.card.inner, session.pump, session.link)


def _plain_run(root: Path, monkeypatch) -> Kept:
    """The reference detection task's plain run, its behavior agent playing."""
    return _ran(root, _session(root, monkeypatch, _spec(root, DETECTION, trials=10), Simulated()))


def _searched(kind: str, values: dict) -> Scripted:
    """One `visual_search` trial: `right` (`CORRECT`), `wrong`, a look at a distractor
    (`WRONG_TARGET`), or `broke`, the fixation left before the array (`FIXATION_BREAK`)."""
    held = round(values["fix_hold"] * FRAMES) + 20
    if kind == "broke":
        return Scripted({}, inside={frame: "fix" for frame in range(1, 20)})
    looks = {frame: "fix" for frame in range(1, held + 1)}
    if kind == "right":
        target = f"search.{values['target_index']}"
        return Scripted({SaccadeTo("search.target"): held + 10},
                        inside={**looks, **{f: target for f in range(held + 1, held + 400)}})
    assert kind == "wrong", kind
    return Scripted({SaccadeTo("search.distractor"): held + 10}, inside=looks)


def _search_values() -> dict:
    ((red, green, _),) = [param.choices for param in _load_task(Path(SEARCH)).params
                          if param.name == "target_appearance"]
    return {**_sessions.SEARCH_VALUES, "target_appearance": red, "distractor_appearance": green}


def _search_task(folder: Path, blocks: str) -> Path:
    """`visual_search` with one plan, `day`, of `blocks`, written into `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "search.py"
    path.write_text(Path(SEARCH).read_text() + (
        "\n\nimport dataclasses as _dataclasses\n"
        "from wl_xcon.scheduler import EVERY_TRIAL\n"
        "from wl_xcon.task import SAME, Block, Condition, Plan, Staircase, Uniform\n"
        f"TASK = _dataclasses.replace(TASK, plans={{'day': Plan([{blocks}])}})\n"))
    return path


#: A drummed block of two conditions; a staircase on the set size; and a block that draws its hold
#: and ends by its time.
DAY = (
    "Block('Drill', [Condition('near', {'target_index': 0}, target=1), "
    "Condition('far', {'target_index': 3}, target=1)], drum=True), "
    "Block('Crowd', [Condition('c', {}, target=7)], counting=EVERY_TRIAL, "
    "staircase=Staircase('set_size', (4, 6, 8, 10), down=2)), "
    "Block('Timed', [Condition('c', {}, target=50)], time_limit_s=3.0, "
    "draws={'fix_hold': Uniform(0.2, 0.4, repeat=SAME)})")
#: How each of its trials goes, and every one after them `right`.
DAYS_TRIALS = ("wrong", "broke", "right", "right", "right", "right", "right", "wrong", "right",
               "right", "right", "right", "broke")


def _planned_run(root: Path, monkeypatch) -> Kept:
    """A plan of three blocks: a drum, a staircase, and one that draws a setting and is ended by
    its time."""
    task = _search_task(root / "tasks", DAY)
    session = _session(root, monkeypatch,
                       _spec(root, str(task), plan="day", values=_search_values()), Simulated())
    session.world = lambda trial, values, index: _searched(
        DAYS_TRIALS[index] if index < len(DAYS_TRIALS) else "right", values)
    return _ran(root, session)


class _Told(Simulated):
    """**A link that sends what a person would**: `at[n]` before the `n`th drain, `held[n]` at the
    `n`th wait of a pause -- a call is made, anything else sent -- and a mark at each of `marks_at`,
    counted in the loop's asks. A wait moves the session's wall on by 10 s."""

    def __init__(self, at=None, held=None, marks_at=None) -> None:
        super().__init__()
        self.at, self.held, self.marks_at = at or {}, held or {}, marks_at or {}
        self.drains = self.waits = self.asks = 0
        self.waited = 0.0

    def _send(self, sent) -> None:
        for command in sent:
            if callable(command):
                command()
            else:
                self.queue(command)

    def drain(self) -> list:
        self.drains += 1
        self._send(self.at.get(self.drains, ()))
        return super().drain()

    def idle(self, timeout: float) -> int:
        self.waits += 1
        assert self.waits < 50, "nothing ends this pause"
        self.waited += 10.0
        self._send(self.held.get(self.waits, ()))
        return super().idle(timeout)

    def mark_signal(self) -> int:
        self.asks += 1
        return self.marks_at.get(self.asks, 0)


def _told_run(root: Path, monkeypatch) -> Kept:
    """A pause with a manual reward in it; two settings changed, one of them in the pause; three
    marks, one between trials, its note read with it, and two in trials' frames; and a stop after
    three more trials."""
    link = _Told(
        at={1: [Mark(mark=7, note="yawned", pressed_at=WALL, received_at=WALL, by=JAKE)],
            2: [SetParameter("target_window", 4.0, JAKE)],
            3: [Pause(by=JAKE)],
            6: [ScheduleStop(kind="trials", value=3, by=JAKE)]},
        held={2: [ManualReward(by=JAKE), SetParameter("reward_correct", 0.2, JAKE)],
              4: [Resume(by=JAKE)]},
        marks_at={1: 7, 60: 8, 900: 9})
    return _ran(root, _session(root, monkeypatch, _spec(root, DETECTION, trials=30), link))


class _Dies(display.NoOp):
    """A display that draws nothing and dies at its `at`th refresh, in the middle of a trial."""

    def __init__(self, at: int) -> None:
        super().__init__(display.NoOp.at_period(1 / FRAMES).mode())
        self.at, self.refreshes = at, 0

    def wait(self) -> int:
        self.refreshes += 1
        if self.refreshes == self.at:
            self.fail()
        return super().wait()


def _faulted_run(root: Path, monkeypatch) -> Kept:
    """A display that dies in the second trial and comes back on the third wait of the pause the
    rig makes."""
    client = _Dies(at=400)
    link = _Told(held={3: [client.recover]})
    return _ran(root, _session(root, monkeypatch, _spec(root, DETECTION, trials=5), link,
                               display=client))


class _Wall:
    at = WALL

    def __call__(self) -> float:
        return self.at


def _service(root: Path, card, pump) -> Service:
    return Service(
        rig=RIG, rig_path=RIG_FILE, subjects=root / "subjects", tasks=root / "tasks",
        allocation=_load_allocation(Path(ALLOCATION)), allocation_path=ALLOCATION,
        root=root / "sessions", link=Simulated(), card=lambda: card, pump=lambda: pump,
        seed=lambda: 7, wall_clock=_Wall(), sync_box=_sync.box(root / "sessions"))


def _step(service: Service, *commands):
    for command in commands:
        service.link.queue(command)
    service.step()
    return service.link.published[-1]


#: The resumed session's animal's bounds, placeholders and no protocol's: its own, since a reward entry
#: added to a reference bounds file is written to `config.json`.
ANIMALS_BOUNDS = """
from wl_xcon.bounds import Bounds, Ceiling, Floor

BOUNDS = Bounds(
    subject="testmonk",
    ceilings={"reward_correct": Ceiling(value=0.05, maximum=10.0, unit="mL"),
              "out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s")},
    minima={"daily_fluid": Floor(value=20.0, unit="mL")})
"""


def _resumed_run(root: Path, monkeypatch) -> Kept:
    """A `wlx taskd` session killed as its fifth trial's world is made, in a staircase's block with
    a stop after eight trials held; and the session resumed by a second service, its run going on in
    that block, at that level, to that stop."""
    _search_task(root / "tasks", (
        "Block('Crowd', [Condition('c', {}, target=40)], counting=EVERY_TRIAL, "
        "staircase=Staircase('set_size', (4, 6, 8, 10), down=2))"))
    animal = root / "subjects" / "testmonk"
    animal.mkdir(parents=True)
    (animal / "bounds.py").write_text(ANIMALS_BOUNDS)
    (animal / "settings.py").write_text(Path("tasks/reference_subject.py").read_text())
    (root / "sessions").mkdir()
    card, pump = _Watched(root, monkeypatch), Pump()
    start = StartRun(by=JAKE, task="search.py", values=_search_values(), trials=1, plan="day",
                     acknowledged=("warnings", "pump calibration", "eye tracker"))

    def plays(service, dies_at=None):
        def built(trial, values, index):
            if index == 0 and dies_at is not None:
                service.link.queue(ScheduleStop(kind="trials", value=7, by=JAKE))
            if index == dies_at:
                raise KeyboardInterrupt
            return _searched("wrong" if index == 3 else "right", values)
        service.session.world = built

    first = _service(root, card, pump)
    _step(first, OpenSession(
        by=JAKE, session_id="", animal="testmonk", deployment="rig_fixed", view="direct",
        session_kind="training", departure=_sessions.typed(60), delivered_today=0.0, answer=None,
        amend_to=None, amend_reason="", accepted=OPEN_ACCEPTED))
    plays(first, dies_at=4)
    with pytest.raises(KeyboardInterrupt):
        _step(first, start)
    runs = root / "sessions" / SID / "xcon" / "runs.jsonl"
    rows = runs.read_text().splitlines(keepends=True)
    assert json.loads(rows[-1])["event"] == "end"
    # As a kill leaves it, with no end row.
    runs.write_text("".join(rows[:-1]))

    second = _service(root, card, pump)
    _step(second)
    _step(second, ResumeSession(by=JAKE, session_id=SID))
    plays(second)
    _step(second, start)
    return _kept(root, card, pump, first.link, second.link)


def _kiosk_run(root: Path, monkeypatch) -> Kept:
    """A kiosk of two animals: ab01 works, cd02 takes its place in the middle of a trial, ab01
    comes back and walks away in the middle of one, and the kiosk is ended."""
    cage = _cage.Cage(
        root, [_cage.Animal("ab01"), _cage.Animal("cd02", accuracy=0.5)],
        [_cage.arrive(5.0, "ab01"), _cage.swap(20.2, "cd02"), _cage.swap(33.3, "ab01"),
         _cage.leave(45.4)],
        {1: "ab01", 2: "cd02"}, seed=3, until=60.0, wall_start=WALL)
    cage.card = _Watched(root, monkeypatch)
    service = _Kiosked(
        cage, rig=RIG, rig_path=RIG_FILE, subjects=cage.subjects, tasks=cage.tasks,
        allocation=_allocation(), allocation_path=ALLOCATION, root=cage.sessions, link=Simulated(),
        card=lambda: cage.card, pump=lambda: cage.pump, wall_clock=cage.clock.wall,
        display=cage.display, sync_box=cage.box, identity=cage.identity, panel=cage.panel,
        reservoir=cage.reservoir)
    service.dose_calibration = cage.dose_calibration
    _step(service, _kiosk_open())
    service.kiosk.parts = dataclasses.replace(service.kiosk.parts, seed=lambda: 11)
    while cage.clock() < 60.0:
        was = cage.clock()
        _step(service)
        if cage.clock() - was < 0.1:
            cage.clock.advance(0.5)
    _step(service, EndSession(by=JAKE, session_id=SID, returned="", confirm=False))
    return _kept(root, cage.card, cage.pump, service.link)


SESSIONS = {
    "plain": _plain_run,
    "planned": _planned_run,
    "told": _told_run,
    "faulted": _faulted_run,
    "resumed": _resumed_run,
    "kiosk": _kiosk_run,
}

#: **The trial loop's record of each of the six before the lift**: taken on 2026-12-23 from the loop
#: as the rewards and the paradigms branches left it (`paradigms` at `8064d7a9`; `Kept.digest`), with
#: the boundary and a trial's playing still inside it, by running these six there; first taken on
#: 2026-12-12 from the kiosk's and the eye-tracking branches' loop. Both builds changed what every
#: run records (declared task names, reward sizes, the session manifest), and the lift nothing.
BEFORE_THE_LIFT = {
    "plain": "7c8deb094b3f1cdfda4f6454e72ffa30280b53d20e16e42db765892022147010",
    "planned": "792c7d3f60877579852b52e6b53317a561d1baa25ddd0dda9917646f4d791833",
    "told": "a36ce77920ca976ae41cdef794158f14ae7c07e0d630c86fab68c87b3a2331c5",
    "faulted": "c9acdff3afdb97e8fd8d7eff909b632d92f1ad92ca17a30becf2f078f916aa7c",
    "resumed": "4e22855c8dc1d6d1f853dd6df3f3c6ed6c9b67fbf1c7e0e9f127632fd83be1f9",
    "kiosk": "abaa91286ae994fd123d78052dbdc859ce27891448766d040e6f4b3437338230",
}


@pytest.fixture
def clocks():
    """`_clocks` for one test, and the machine's own zone back after it."""
    patch = pytest.MonkeyPatch()
    try:
        _clocks(patch)
        yield patch
    finally:
        patch.undo()
        time.tzset()


@pytest.mark.parametrize("name", list(SESSIONS))
def test_the_lift_changes_no_byte_of_the_record(name, tmp_path, clocks):
    """Every file of the session's folder, every word its card was sent, the lines on disk as each
    went out, and every volume its pump was asked for: what the loop left before the lift.

    The six between them run every way out of the boundary and every part of a trial's playing: a
    block opening and ending, a staircase, a drum, a drawn setting, a stop a person scheduled, a
    pause, a hand reward, marks, a display that dies, a resume, a lane's numbers, gap row, doses and
    interrupted trials."""
    kept = SESSIONS[name](tmp_path, clocks)
    assert kept.digest() == BEFORE_THE_LIFT[name]


def _rows(root: Path, name: str) -> list[dict]:
    path = root / "sessions" / SID / "xcon" / name
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _no_world(trial, values, index):
    raise AssertionError("a world was made")


def test_the_boundary_stops_on_the_out_of_cage_limit_before_any_trial(tmp_path, clocks):
    """Out of the cage past the limit's 8 h as the run's first boundary is reached: `_boundary`
    answers `stop`, saying why, the last frame it sent too, and no world is made, no trial started
    and none strobed."""
    session = _session(tmp_path, clocks, _spec(tmp_path, DETECTION), Simulated())
    session.world = _no_world
    session.wall_clock = lambda: WALL + 28_801.0
    said = []
    boundary = session._boundary
    session._boundary = lambda *asked: said.append(boundary(*asked)) or said[-1]

    session.run()

    assert said == ["stop"]
    assert "cage" in session.stopped_because
    assert session.link.published[-1].stopped_because == session.stopped_because
    assert TRIAL_START not in session.card.inner.codes
    assert _rows(tmp_path, "trial_starts.jsonl") == []


def test_the_boundary_says_go_again_or_stop(tmp_path, clocks):
    """`go` before each trial run; `again` after a pause that a resume ended, its pass taken from
    the top; `stop` after a pause that a stop ended, and no trial between the two."""
    link = _Told(at={2: [Pause(by=JAKE)], 5: [Pause(by=JAKE)]},
                 held={1: [Resume(by=JAKE)], 2: [Stop(by=JAKE)]})
    session = _session(tmp_path, clocks, _spec(tmp_path, DETECTION), link)
    said = []
    boundary = session._boundary
    session._boundary = lambda index, publish: (
        said.append((index, boundary(index, publish))) or said[-1][1])

    session.run()

    assert said == [(0, "go"), (1, "again"), (1, "go"), (2, "stop")]
    assert [row["trial_number"] for row in _rows(tmp_path, "trial_starts.jsonl")] == [1, 2]


def test_a_stop_read_at_the_boundary_ends_the_run_there(tmp_path, clocks):
    """A person's stop read in the drain before the second trial: `stop`, and the second trial is
    never started."""
    session = _session(tmp_path, clocks, _spec(tmp_path, DETECTION),
                       _Told(at={2: [Stop(by=JAKE)]}))
    session.run()
    assert [row["trial_number"] for row in _rows(tmp_path, "trial_starts.jsonl")] == [1]
    assert session.card.inner.codes.count(TRIAL_START) == 1


def test_a_fault_inside_play_leaves_the_trial_started_and_not_ended(tmp_path, clocks):
    """A pump that fails as the first trial's reward is given: the trial's start row and its
    `TRIAL_START` stand, with no line and no `TRIAL_END`, and the run's end says a fault ended
    it."""
    session = _session(tmp_path, clocks, _spec(tmp_path, DETECTION), Simulated())
    session.pump.deliver = lambda ml: (_ for _ in ()).throw(RuntimeError("the pump failed"))

    with pytest.raises(RuntimeError, match="the pump failed"):
        session.run()

    assert len(_rows(tmp_path, "trial_starts.jsonl")) == 1
    assert _rows(tmp_path, "trials.jsonl") == []
    codes = session.card.inner.codes
    assert (codes.count(TRIAL_START), codes.count(TRIAL_END)) == (1, 0)
    assert _rows(tmp_path, "runs.jsonl")[-1]["stop_kind"] == "fault"


def test_a_world_that_raises_takes_no_number(tmp_path, clocks):
    """The second trial's world fails as it is made: no number is taken for it, from the session's
    count or from the kiosk's counter, no start row is written and nothing of it is strobed."""
    session = _session(tmp_path, clocks, _spec(tmp_path, DETECTION), Simulated())
    taken = []
    session.next_index = lambda: taken.append(len(taken) + 1) or taken[-1]

    def world(trial, values, index):
        if index == 1:
            raise RuntimeError("no world")
        return Scripted({})

    session.world = world
    with pytest.raises(RuntimeError, match="no world"):
        session.run()

    assert taken == [1]
    assert len(_rows(tmp_path, "trial_starts.jsonl")) == 1
    assert session.card.inner.codes.count(TRIAL_START) == 1


def test_a_number_that_cannot_be_framed_opens_nothing(tmp_path, clocks):
    """A first trial whose number is past the escape's 32 bits: it raises before its block's words,
    its start row and its `TRIAL_START` (XC-155)."""
    session = _session(tmp_path, clocks, _spec(tmp_path, DETECTION), Simulated())
    session.next_index = lambda: 2**32
    with pytest.raises(ValueError, match="uint32"):
        session.run()
    assert _rows(tmp_path, "trial_starts.jsonl") == []
    assert not {BLOCK_START, TRIAL_START} & set(session.card.inner.codes)
