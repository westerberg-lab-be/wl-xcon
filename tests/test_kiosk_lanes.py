"""**Lanes open from their animal's bounds and its approved assignment** (the kiosk plan's Task 8; the
design §5.1 and §5.2, and §5.9's item 2, approved by the PI in the UI on 2026-12-06; its item 12,
his decision of the same day):

- **A lane opens the first time its animal is confirmed** in the session (`Kiosk.open_lane`), from
  `subjects/<animal>/bounds.py`, held to `bounds.subject == animal` as `Service._build` holds a
  rig's; a `Welfare` cage-side, whose refusal of an `out_of_cage` ceiling stands; and the animal's
  approved standing assignment, whose acknowledged pre-flight items are what `preflight.gate` asks
  of the pre-flight taken as the lane opens, with nobody present. Its run starts there, where the
  animal's last kiosk session under the same assignment left it (`assignment.carried`), or from
  the assignment as it stands.
- **An animal refused a lane gets no trials and is warned by name once**, not once per arrival;
  its arrivals are still `seen` rows (Review Focus 5). Nothing of it is written in its folder.
- **A torn last kiosk record** is warned by name and the lane starts from the assignment as it
  stands (the controller's ruling for Task 3's call 3): never a refusal.
- **A kiosk reward is a whole number of doses** (item 12): a lane's bounds holding a reward in mL,
  or a fraction of a dose, is refused.
- **No console starts a run in a kiosk**: a lane starts only from its approved assignment.

Through the link as the page sends (`Service.step` over `link.Simulated`), on the simulated cage
(`tests/_cage.py`), whose clock moves only on a refresh, an idle or `clock.advance`.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

import _cage
from test_kiosk_open import ENROLLED, FIRST, _kiosk_open, _log, _service
from test_service import BY, _refused, _step
from wl_xcon import actor as actors
from wl_xcon import assignment, codelog, dio, kiosk, link, preflight
from wl_xcon.bounds import Ceiling
from wl_xcon.cli import _load_bounds
from wl_xcon.taskd import RunSpec, Session, SessionSpec
from wl_xcon.welfare import Deployment

#: A day before the cage's first session, by name: an earlier kiosk session's folder.
EARLIER = "2020-01-01_01"


def _at(service, cage, seconds: float):
    """The cage's clock moved on to `seconds` (never back), then one service pass: its frame."""
    cage.clock.advance(max(0.0, seconds - cage.clock()))
    return _step(service)


def _opened(cage, script, animals=None):
    """A kiosk opened on a cage of `animals` (each of `ENROLLED`, all with bounds and an approved
    assignment, by default, each touching the distractor: since the kiosk plan's Task 10 each
    boundary runs the trial of the animal at the screen, unrewarded)
    playing `script`, and its service."""
    cage = _cage.Cage(cage, animals or [_cage.Animal(animal, accuracy=0.0) for animal in ENROLLED],
                      script)
    service = _service(cage)
    _step(service, _kiosk_open())
    assert service.kiosk is not None
    return cage, service


def _rows(cage, kind: str, animal: str | None = None) -> list[dict]:
    return [row for row in _log(cage.sessions) if row["kind"] == kind
            and (animal is None or row.get("animal") == animal)]


def _warnings(service, animal: str) -> list[str]:
    return [control.said for control in service.controls
            if control.kind == "warning" and animal in control.said]


def _runs(directory: Path) -> list[dict]:
    path = directory / "runs.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _refused_lane(cage, service, animal: str, said: str) -> None:
    """`animal` has no lane: one `lane_refused` row and one warning, each naming it and saying
    `said`; nothing of it in the session's folder, and the card silent."""
    assert animal not in service.kiosk.lanes
    (row,) = _rows(cage, "lane_refused", animal)
    assert said in row["why"], row["why"]
    (warning,) = _warnings(service, animal)
    assert said in warning, warning
    assert not (cage.sessions / FIRST / animal).exists()
    assert cage.card.codes == []


def _bounds(cage, animal: str, ceilings: str, subject: str | None = None) -> None:
    (cage.subjects / animal / "bounds.py").write_text(
        "from wl_xcon.bounds import Bounds, Ceiling, Floor\n"
        f"BOUNDS = Bounds(subject={subject or animal!r}, ceilings={{{ceilings}}}, "
        "minima={'daily_fluid': Floor(value=250.0, unit='mL')})\n", encoding="utf-8")


# --- opening ---------------------------------------------------------------------------------------


def test_a_lane_opens_the_first_time_its_animal_is_confirmed(tmp_path):
    """No lane before its animal is confirmed; at its first confirmation a lane opens, running,
    cage-side, under the animal's own folder, its `config.json` holding the assignment, its run
    started and parked at its first boundary, the pre-flight's unknowns acknowledged by whoever
    approved the assignment. Another animal gets its own lane; a return opens none again."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.swap(10.0, "cd02"),
                                       _cage.swap(15.0, "ab01")])
    _step(service)
    assert service.kiosk.lanes == {}

    _at(service, cage, 5.0)

    lane = service.kiosk.lanes["ab01"]
    assert isinstance(lane, kiosk.Lane)
    # The boundary that opened it ran its first trial (the kiosk plan's Task 10): the session's
    # first, by the kiosk's one counter; and its break began as that trial ended (Task 14).
    assert (lane.animal, lane.state, lane.count, lane.last_index) == ("ab01", "running", 1, 1)
    assert lane.break_began is not None
    session = lane.session
    assert (session.spec.lane, session.spec.subject, session.spec.session_id) == (
        "ab01", "ab01", FIRST)
    assert session.welfare.deployment is Deployment.CAGE_SIDE
    assert session.directory == cage.sessions / FIRST / "ab01" / "xcon"
    notes = [json.loads(line) for line in (session.directory / "welfare_notes.jsonl")
             .read_text().splitlines()]
    assert [(note["kind"], note["how"]) for note in notes] == [("session opened", "kiosk")]
    held = assignment.load(cage.subjects, "ab01")
    config = json.loads((session.directory / "config.json").read_text())
    assert config["assignment"] == assignment.recorded(held)
    (start,) = _runs(session.directory)
    assert start["event"] == "start" and Path(start["task_file"]).name == _cage.TASK
    assert start["task"] == Path(_cage.TASK).stem, "a task declaring no name goes by its file's"
    assert start["by"] == actors.to_map(_cage.STAFF)
    signed = {row["name"]: row["acknowledged_by"] for row in start["preflight"]
              if row["result"] == preflight.UNKNOWN}
    assert signed and set(signed) <= set(_cage.ACKNOWLEDGED)
    assert all(by == actors.to_map(_cage.STAFF) for by in signed.values())
    assert lane.trials.gi_frame is not None, "the run is parked at a boundary"
    (opened,) = _rows(cage, "lane_opened")
    assert (opened["animal"], opened["version"], opened["goes_on"]) == ("ab01", held.version, None)
    assert opened["approved_by"] == actors.to_map(_cage.STAFF)
    assert opened["rewards"] == {"reward_correct": {"doses": 1, "maximum": 3}}

    _at(service, cage, 10.0)
    _at(service, cage, 15.0)

    assert sorted(service.kiosk.lanes) == ["ab01", "cd02"]
    assert service.kiosk.lanes["ab01"] is lane
    assert [row["animal"] for row in _rows(cage, "lane_opened")] == ["ab01", "cd02"]
    assert _rows(cage, "lane_refused") == []
    assert service.kiosk.lanes["cd02"].session.directory == cage.sessions / FIRST / "cd02" / "xcon"


#: `touch_task` with a plan, `train`: Warm moves itself on to Hard after 2 of 2 right.
PLANNED = "touch_plan.py"
PLAN_SOURCE = (
    "\n\nimport dataclasses as _dataclasses\n"
    "from wl_xcon.scheduler import EVERY_TRIAL\n"
    "from wl_xcon.task import Block, ByCriterion, Condition, Plan\n"
    "TASK = _dataclasses.replace(TASK, plans={'train': Plan([\n"
    "    Block('Warm', [Condition('c', {}, target=1)], counting=EVERY_TRIAL, criterion=(1.0, 2)),\n"
    "    Block('Hard', [Condition('c', {}, target=1)], counting=EVERY_TRIAL),\n"
    "], order=ByCriterion())})\n"
)


class _Anchored:
    def __init__(self, wall) -> None:
        self.now = wall


def _planned(tmp_path, cage) -> assignment.Assignment:
    """`ab01`'s assignment moved to plan `train` of `PLANNED`, starting at Warm, in a tasks folder
    of the test's own, and approved as the cage approves one."""
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / PLANNED).write_text((_cage.FIXTURES / _cage.TASK).read_text() + PLAN_SOURCE)
    cage.tasks = tasks
    assignment.propose(cage.subjects, "ab01", {"task": PLANNED, "plan": "train",
                                               "start_block": "Warm"},
                       _cage.STAFF, clock=cage.clock.wall)
    return assignment.approve(cage.subjects, "ab01", _cage.ACKNOWLEDGED, _cage.STAFF,
                              clock=cage.clock.wall)


def _earlier(cage, held: assignment.Assignment) -> Path:
    """An earlier kiosk session's folder in which `ab01`'s lane ran `held` for three right
    touches -- Warm twice, which moves it on, then Hard -- and was stopped: its `kiosk/` and the
    animal's record. Returns the record."""
    (cage.sessions / EARLIER / assignment.KIOSK_DIRNAME).mkdir(parents=True)
    counter = itertools.count(1)
    card = dio.Simulated()
    words = codelog.Timed(card, clock=cage.clock.wall, capacity=4096)
    path = cage.tasks / PLANNED
    # Run as a plain `Session`, not a kiosk lane, so its reward is given through `Welfare.deliver`,
    # which takes mL and refuses a dose count (the kiosk plan's Task 11): this folder is the record
    # a lane reads, and the volume its trials were paid is no part of it.
    bounds = _load_bounds(cage.subjects / "ab01" / "bounds.py")
    bounds.ceilings["reward_correct"] = Ceiling(0.05, 0.1, "mL")
    spec = SessionSpec(
        task=str(path), allocation="tasks/allocation.py", root=cage.sessions,
        session_id=EARLIER, subject="ab01", trials=3, frame_period=cage.frame_period / 1000.0,
        seed=3, values={}, bounds=bounds,
        already_delivered_today=None, deployment=Deployment.CAGE_SIDE, geometry=_cage._rig.DIRECT,
        session_kind="training", calibration=_cage._rig.RIG and __import__(
            "wl_xcon.photometry", fromlist=["SRGB"]).SRGB,
        lane="ab01", assignment=assignment.recorded(held))
    session = Session(spec, pump=cage.pump, link=link.Simulated(), words=words,
                      anchored=_Anchored(cage.clock.wall), next_index=lambda: next(counter))

    def world(trial, values, index):
        if index == 2:
            session.link.queue(link.Stop(by=_cage.STAFF))
        return _cage.Played("target", at=5)

    session.world = world
    session.run(RunSpec(task=str(path), trials=3, seed=3, values={}, plan="train"))
    assert [line["block"] for line in map(json.loads, (
        session.directory / "trials.jsonl").read_text().splitlines())] == ["Warm", "Warm", "Hard"]
    return session.directory


def test_a_lane_starts_where_its_last_kiosk_session_left_it(tmp_path):
    """The animal's last kiosk session under the same assignment left it in Hard, though the
    assignment starts at Warm: its lane's run starts in Hard, and its `lane_opened` row says so."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal("ab01", accuracy=0.0)],
                      [_cage.arrive(5.0, "ab01")])
    held = _planned(tmp_path, cage)
    _earlier(cage, held)
    service = _service(cage)
    _step(service, _kiosk_open(kiosk=_block("ab01")))

    _at(service, cage, 5.0)

    lane = service.kiosk.lanes["ab01"]
    (start,) = _runs(lane.session.directory)
    assert (start["plan"], start["start_block"]) == ("train", "Hard")
    (opened,) = _rows(cage, "lane_opened")
    assert (opened["goes_on"], opened["torn"]) == ("Hard", None)
    assert _warnings(service, "ab01") == []


def test_a_torn_last_kiosk_record_is_warned_by_name_and_the_lane_goes_on_past_its_line(tmp_path):
    """The controller's ruling (Task 3's call 3), as revised after the Task 14 re-review 2
    (2026-12-08): a last kiosk record cut short by a crash is no refusal, and no reason to start
    afresh either. Its torn last line is read past, as a lane's resume reads it; staff are warned
    by name, saying which record, and the lane goes on where the record left it -- Hard -- its
    `lane_opened` row naming the line."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal("ab01", accuracy=0.0)],
                      [_cage.arrive(5.0, "ab01")])
    held = _planned(tmp_path, cage)
    record = _earlier(cage, held)
    with (record / "trials.jsonl").open("a", encoding="utf-8") as handle:
        handle.write('{"run": 0, "ind')
    service = _service(cage)
    _step(service, _kiosk_open(kiosk=_block("ab01")))

    _at(service, cage, 5.0)

    lane = service.kiosk.lanes["ab01"]
    (start,) = _runs(lane.session.directory)
    assert (start["plan"], start["start_block"]) == ("train", "Hard")
    (opened,) = _rows(cage, "lane_opened")
    assert opened["goes_on"] == "Hard" and str(record) in opened["torn"]
    (warning,) = _warnings(service, "ab01")
    assert str(record) in warning and "half written" in warning, warning
    assert _rows(cage, "lane_refused") == []


def _block(*enrolled: str) -> link.KioskOpen:
    return link.KioskOpen(cage=_cage.CAGE, group=_cage.GROUP, enrolled=enrolled, roster=(),
                          threshold=0.90, grace_s=2.0, frames=200, frame_bytes=64 * 2**20,
                          manual_doses=3)


# --- refusals --------------------------------------------------------------------------------------


def test_a_bounds_file_for_another_animal_is_refused(tmp_path):
    """`subjects/ab01/bounds.py` holding cd02's bounded config: ceilings belong to an animal, so
    ab01 gets no lane, as `Service._build` refuses a rig open."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])
    _bounds(cage, "ab01", "'reward_correct': Ceiling(value=1, maximum=3, unit='doses')",
            subject="cd02")

    _at(service, cage, 5.0)

    _refused_lane(cage, service, "ab01", "holds 'cd02''s bounded config")


def test_an_out_of_cage_ceiling_is_refused_cage_side(tmp_path):
    """A lane's `Welfare` is cage-side, and its refusal of a bounded config stating an
    out-of-cage ceiling stands: the animal is at home, so no lane."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])
    _bounds(cage, "ab01", "'reward_correct': Ceiling(value=1, maximum=3, unit='doses'), "
                          "'out_of_cage': Ceiling(value=3600.0, maximum=3600.0, unit='s')")

    _at(service, cage, 5.0)

    _refused_lane(cage, service, "ab01", "states an 'out_of_cage' ceiling")


@pytest.mark.parametrize("case, said", [
    ("none", "has no assignment"),
    ("unapproved", "is not approved"),
    ("torn", "cannot be read"),
])
def test_no_assignment_or_an_unapproved_one_gets_no_lane_and_a_warning(tmp_path, case, said):
    """With no `kiosk.json`, an assignment changed since its approval, or one that cannot be read,
    the animal gets no lane and staff are warned by name; another animal's lane is untouched."""
    animals = [_cage.Animal("ab01", accuracy=0.0, assignment=case != "none"),
               _cage.Animal("cd02", accuracy=0.0)]
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.swap(6.0, "cd02")],
                            animals)
    if case == "unapproved":
        assignment.propose(cage.subjects, "ab01", {"values": {"response_deadline": 2.0}},
                           _cage.STAFF, clock=cage.clock.wall)
    elif case == "torn":
        assignment.path(cage.subjects, "ab01").write_text('{"schema": 1, "anim', encoding="utf-8")

    _at(service, cage, 5.0)

    _refused_lane(cage, service, "ab01", said)
    _at(service, cage, 6.0)
    assert list(service.kiosk.lanes) == ["cd02"]


def test_a_preflight_item_the_assignment_did_not_acknowledge_refuses_the_lane(tmp_path):
    """The pre-flight is taken as the lane opens and `preflight.gate` asks it with the items the
    assignment's approval acknowledged by name: one it did not name -- the simulated pump's
    calibration -- refuses the lane, naming the item, with nothing written for the animal."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])
    assignment.approve(cage.subjects, "ab01", (preflight.EYE_TRACKER, preflight.WARNINGS),
                       _cage.STAFF, clock=cage.clock.wall)

    _at(service, cage, 5.0)

    _refused_lane(cage, service, "ab01", "pre-flight has 1 unknown item(s) nobody has "
                                         "acknowledged: pump calibration")


@pytest.mark.parametrize("ceiling, said", [
    ("Ceiling(value=0.15, maximum=0.40, unit='mL')", "is in mL"),
    ("Ceiling(value=1.5, maximum=3, unit='doses')", "1.5"),
    ("Ceiling(value=1, maximum=2.5, unit='doses')", "2.5"),
    ("Ceiling(value=2, maximum=4.0, unit='doses')", None),
])
def test_a_kiosk_reward_is_a_whole_number_of_doses(tmp_path, ceiling, said):
    """The PI's item 12: a kiosk reward is a whole number of doses. A lane's bounds stating a
    reward in mL, or a value or a maximum that is not a whole number of doses, refuse the lane,
    saying so; whole doses open it, its `lane_opened` row giving them."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])
    _bounds(cage, "ab01", f"'reward_correct': {ceiling}")

    _at(service, cage, 5.0)

    if said is None:
        (opened,) = _rows(cage, "lane_opened")
        assert opened["rewards"] == {"reward_correct": {"doses": 2, "maximum": 4}}
        return
    _refused_lane(cage, service, "ab01", said)
    assert "whole number of doses" in _rows(cage, "lane_refused")[0]["why"]


def test_an_enrolled_animal_without_bounds_is_warned_once_and_logged_each_arrival(tmp_path):
    """Review Focus 5: an animal enrolled in the group but never given bounds gets no lane and no
    trials; staff are warned by name once in the session, not once per arrival, and each of its
    arrivals is still a `seen` row. The animal with bounds works beside it."""
    script = [_cage.arrive(5.0, "ab01"), _cage.swap(6.0, "cd02"), _cage.swap(7.0, "ab01"),
              _cage.swap(8.0, "cd02"), _cage.swap(9.0, "ab01"), _cage.swap(10.0, "cd02")]
    cage, service = _opened(tmp_path, script,
                            [_cage.Animal("ab01", accuracy=0.0),
                             _cage.Animal("cd02", accuracy=0.0, bounds=False)])

    for at in (5.0, 6.0, 7.0, 8.0, 9.0, 10.0):
        _at(service, cage, at)

    assert list(service.kiosk.lanes) == ["ab01"]
    assert len(_rows(cage, "seen", "cd02")) == 3
    (row,) = _rows(cage, "lane_refused", "cd02")
    assert "bounds.py" in row["why"]
    assert len(_warnings(service, "cd02")) == 1
    assert not (cage.sessions / FIRST / "cd02").exists()


def test_a_console_start_is_refused_in_a_kiosk_naming_the_assignment(tmp_path):
    """A lane starts only from its animal's approved assignment: a console's start in a kiosk
    session is refused, saying so, and starts nothing."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])

    frame = _step(service, link.StartRun(by=BY, task=_cage.TASK, values={}, trials=5,
                                         acknowledged=_cage.ACKNOWLEDGED))

    (said,) = _refused(frame)
    assert "a lane starts only from its animal's approved assignment" in said, said
    assert service.kiosk.lanes == {} and cage.card.codes == []
    assert [row["kind"] for row in _log(cage.sessions)] == ["opened", "calibration", "seen"]


def test_a_kiosk_opens_no_lane_without_its_services_parts(tmp_path):
    """A kiosk is given what it opens lanes with by its service; one built without them refuses
    to open a lane, saying so, rather than opening one from nothing."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01")], [])
    made = kiosk.Kiosk(FIRST, cage.sessions, cage.subjects, cage.group, kiosk.Settings(),
                       cage.identity, cage.panel, cage.card, cage.pump, cage.display, cage.box,
                       wall=cage.clock.wall)
    made.open(BY, session_kind="training")
    with pytest.raises(RuntimeError, match="lane parts"):
        made.open_lane("ab01", cage.clock.wall())
