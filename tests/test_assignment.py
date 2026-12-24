"""Standing assignments (the kiosk design §5.1; its plan's Task 3).

An animal's assignment is its kiosk task, plan, stage and settings, and the pre-flight items a
person acknowledged for it, kept beside its `bounds.py` as `kiosk.json`. Only a person changes it,
each change one row of its history; a proposal is not approved until a person approves it; a file
that cannot be read is refused, naming it, never read as no assignment. `carried` finds where the
animal's last kiosk session left it under the same assignment, read with `taskd.went_on`.
"""

import json
import shutil
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

import _sessions
from _rig import DIRECT
from wl_xcon import assignment
from wl_xcon.actor import Box, Member, System
from wl_xcon.assignment import Assignment, Change, Refused, Torn
from wl_xcon.cli import _load_task
from wl_xcon.dio import Simulated as Card
from wl_xcon.link import SetParameter, Simulated, Stop
from wl_xcon.photometry import SRGB
from wl_xcon.run import Scripted
from wl_xcon.task import SaccadeTo
from wl_xcon.taskd import Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump

ANIMAL = "ab12"
JAKE = Box("jake")
TECH = Member(name="Tech Person", account="acct-7", issuer="https://wl.works", token_id="t-1")
#: The wall the module's clock reads, and the stamp a change made then carries.
WALL = 1_800_000_000.0
STAMP = datetime.fromtimestamp(WALL).astimezone().isoformat(timespec="seconds")
FIRST = {"task": "search.py", "plan": "train", "start_block": "Warm",
         "values": {"set_size": 6, "reward_correct": 0.15}}


def _clock(at: float = WALL):
    return lambda: at


@pytest.fixture
def subjects(tmp_path) -> Path:
    folder = tmp_path / "subjects"
    (folder / ANIMAL).mkdir(parents=True)
    return folder


def test_an_assignment_round_trips_and_its_history_grows_one_row_per_change(subjects):
    """Written, read back equal; each proposal and approval one history row, with who, when, its
    version and each changed field's `was` and `now`. The file is the schema-1 shape, written to a
    temporary file and renamed, so nothing else is left beside it."""
    assert assignment.load(subjects, ANIMAL) is None
    assert assignment.history(subjects, ANIMAL) == []
    assert assignment.path(subjects, ANIMAL) == subjects / ANIMAL / "kiosk.json"

    proposed = assignment.propose(subjects, ANIMAL, FIRST, JAKE, clock=_clock())
    assert proposed == Assignment(
        animal=ANIMAL, task="search.py", plan="train", start_block="Warm",
        values={"set_size": 6, "reward_correct": 0.15}, acknowledged=(), approved_by=None,
        approved_at=None, version=1)
    assert assignment.load(subjects, ANIMAL) == proposed
    assert assignment.history(subjects, ANIMAL) == [Change(
        at=STAMP, by=JAKE, version=1,
        what={"task": {"was": None, "now": "search.py"}, "plan": {"was": None, "now": "train"},
              "start_block": {"was": None, "now": "Warm"},
              "values": {"was": None, "now": {"set_size": 6, "reward_correct": 0.15}},
              # A plain run's length, at its default until a person sets one (XC-689).
              "trials": {"was": None, "now": assignment.PLAIN_TRIALS}})]

    approved = assignment.approve(subjects, ANIMAL, ["pump calibration"], TECH,
                                  clock=_clock(WALL + 60))
    assert assignment.load(subjects, ANIMAL) == approved
    assert approved.version == 1
    assert len(assignment.history(subjects, ANIMAL)) == 2

    changed = assignment.propose(subjects, ANIMAL, {"values": {"set_size": 8,
                                                               "reward_correct": 0.15}},
                                 JAKE, clock=_clock(WALL + 120))
    assert assignment.load(subjects, ANIMAL) == changed
    assert (changed.version, changed.task, changed.plan, changed.start_block) == (
        2, "search.py", "train", "Warm")
    rows = assignment.history(subjects, ANIMAL)
    assert [row.version for row in rows] == [1, 1, 2]
    assert rows[2].what["values"] == {"was": {"set_size": 6, "reward_correct": 0.15},
                                      "now": {"set_size": 8, "reward_correct": 0.15}}
    assert set(rows[2].what) == {"values", "acknowledged", "approved_by", "approved_at"}
    assert rows[2].what["approved_by"] == {"was": {"kind": "member", "name": "Tech Person",
                                                   "account": "acct-7",
                                                   "issuer": "https://wl.works",
                                                   "token_id": "t-1"},
                                           "now": None}

    written = json.loads(assignment.path(subjects, ANIMAL).read_text(encoding="utf-8"))
    assert set(written) == {"schema", "animal", "current", "history"}
    assert (written["schema"], written["animal"], len(written["history"])) == (1, ANIMAL, 3)
    assert written["current"]["version"] == 2
    assert sorted(path.name for path in (subjects / ANIMAL).iterdir()) == ["kiosk.json"]


def test_only_a_person_changes_it(subjects):
    """The rig itself (an `Actor` of kind `system`) is refused, for a proposal and an approval,
    and so is a box name with nothing typed; nothing is written. A wl.works member and a typed name
    are people."""
    for nobody in (System("kiosk"), Box(""), Box("  "), "jake"):
        with pytest.raises(Refused):
            assignment.propose(subjects, ANIMAL, FIRST, nobody)
    assert not assignment.path(subjects, ANIMAL).exists()

    assignment.propose(subjects, ANIMAL, FIRST, TECH)
    before = assignment.path(subjects, ANIMAL).read_bytes()
    for nobody in (System("kiosk"), Box("")):
        with pytest.raises(Refused):
            assignment.approve(subjects, ANIMAL, [], nobody)
        with pytest.raises(Refused):
            assignment.propose(subjects, ANIMAL, {"plan": None, "start_block": None}, nobody)
    assert assignment.path(subjects, ANIMAL).read_bytes() == before
    assert assignment.approve(subjects, ANIMAL, [], JAKE).approved_by == JAKE


def test_a_proposal_is_not_approved_until_a_person_approves_it(subjects):
    """A proposal is a new version, unapproved, holding no acknowledgement; approving it keeps its
    version; a later proposal is unapproved again, its acknowledgements cleared, since what was
    acknowledged was another assignment's pre-flight. A proposal that changes nothing is refused."""
    first = assignment.propose(subjects, ANIMAL, FIRST, JAKE)
    assert not first.approved
    assert (first.approved_by, first.approved_at, first.acknowledged) == (None, None, ())

    approved = assignment.approve(subjects, ANIMAL, ["eye tracker"], JAKE)
    assert approved.approved and approved.version == first.version
    assert not replace(approved, approved_at=None).approved
    assert not replace(approved, approved_by=None).approved

    again = assignment.propose(subjects, ANIMAL, {"start_block": "Crowd"}, JAKE)
    assert not again.approved and again.version == 2
    assert (again.approved_by, again.approved_at, again.acknowledged) == (None, None, ())
    assert not assignment.load(subjects, ANIMAL).approved

    with pytest.raises(Refused, match="changes nothing"):
        assignment.propose(subjects, ANIMAL, {"start_block": "Crowd"}, JAKE)
    assert len(assignment.history(subjects, ANIMAL)) == 3


def test_approval_records_the_acknowledged_items_who_and_when(subjects):
    """The pre-flight items a person acknowledged, by name, in the order given, with who and the
    time, on the assignment and its history row. A bare string, whose `in` is a substring test, is
    refused, as `preflight.gate` refuses one; so is an approval of no assignment."""
    with pytest.raises(Refused):
        assignment.approve(subjects, ANIMAL, ["pump calibration"], JAKE)
    assignment.propose(subjects, ANIMAL, FIRST, JAKE, clock=_clock(WALL - 600))

    for bare in ("warnings", b"warnings"):
        with pytest.raises(Refused):
            assignment.approve(subjects, ANIMAL, bare, TECH)
    with pytest.raises(Refused):
        assignment.approve(subjects, ANIMAL, ["pump calibration", ""], TECH)

    approved = assignment.approve(subjects, ANIMAL, ("pump calibration", "eye tracker"), TECH,
                                  clock=_clock())
    assert approved.acknowledged == ("pump calibration", "eye tracker")
    assert (approved.approved_by, approved.approved_at) == (TECH, STAMP)
    row = assignment.history(subjects, ANIMAL)[-1]
    assert (row.at, row.by, row.version) == (STAMP, TECH, 1)
    assert row.what["acknowledged"] == {"was": [], "now": ["pump calibration", "eye tracker"]}
    assert row.what["approved_at"] == {"was": None, "now": STAMP}
    assert assignment.load(subjects, ANIMAL) == approved


def _schema_2(text: str) -> str:
    data = json.loads(text)
    data["schema"] = 2
    return json.dumps(data)


@pytest.mark.parametrize("tear", [lambda text: text[: len(text) // 2], _schema_2,
                                  lambda text: "[]"], ids=["cut", "schema", "not-a-map"])
def test_a_torn_file_is_refused_with_its_path(subjects, tear):
    """A file cut short, of another schema or not a map is refused naming its path -- by `load`,
    `history`, a proposal and an approval -- and never read as no assignment, so a lane cannot
    open from nothing and a proposal never writes over what is there."""
    assignment.propose(subjects, ANIMAL, FIRST, JAKE)
    file = assignment.path(subjects, ANIMAL)
    text = tear(file.read_text(encoding="utf-8"))
    file.write_text(text, encoding="utf-8")
    for call in (lambda: assignment.load(subjects, ANIMAL),
                 lambda: assignment.history(subjects, ANIMAL),
                 lambda: assignment.propose(subjects, ANIMAL, FIRST, JAKE),
                 lambda: assignment.approve(subjects, ANIMAL, [], JAKE)):
        with pytest.raises(Torn, match=str(file)):
            call()
    assert file.read_text(encoding="utf-8") == text


def test_a_proposal_is_refused_where_it_is_not_what_an_assignment_holds(subjects):
    """An animal named by anything but its ID, or with no folder; a first proposal naming no
    task; a field an assignment does not hold; a task that is not one file name ending .py; a stage
    without a plan; a setting JSON cannot hold exactly. Each refused, nothing written."""
    for animal in ("../ab12", "AB12", "ab12/x"):
        with pytest.raises(Refused):
            assignment.path(subjects, animal)
    with pytest.raises(Refused, match="no animal"):
        assignment.propose(subjects, "zz99", FIRST, JAKE)
    for fields in ({"plan": "train"}, {**FIRST, "colour": 1}, {**FIRST, "task": "x/search.py"},
                   {**FIRST, "task": "search"}, {**FIRST, "plan": None},
                   {**FIRST, "values": {"reward_correct": float("nan")}},
                   {**FIRST, "values": {"reward_correct": object()}},
                   # A plain run's length (XC-689): a whole number of trials from 1.
                   {**FIRST, "trials": 0}, {**FIRST, "trials": 2.0}, {**FIRST, "trials": True},
                   {**FIRST, "trials": None}, {**FIRST, "trials": 2**63}):
        with pytest.raises(Refused):
            assignment.propose(subjects, ANIMAL, fields, JAKE)
        with pytest.raises(Refused):
            assignment.proposed(subjects, ANIMAL, fields, JAKE)
    assert not assignment.path(subjects, ANIMAL).exists()
    assert not (subjects / "zz99").exists()
    dry = assignment.proposed(subjects, ANIMAL, {**FIRST, "values": {"steps": (1, 2)}}, JAKE)
    assert not assignment.path(subjects, ANIMAL).exists()
    held = assignment.propose(subjects, ANIMAL, {**FIRST, "values": {"steps": (1, 2)}}, JAKE)
    assert held.values == {"steps": [1, 2]} == assignment.load(subjects, ANIMAL).values
    assert dry == held and held.trials == assignment.PLAIN_TRIALS


def test_another_animals_file_is_refused(subjects):
    """A `kiosk.json` naming another animal is refused naming its path, as `bounds.subject` is
    held to its folder."""
    assignment.propose(subjects, ANIMAL, FIRST, JAKE)
    other = subjects / "cd34"
    other.mkdir()
    shutil.copyfile(assignment.path(subjects, ANIMAL), assignment.path(subjects, "cd34"))
    with pytest.raises(Torn, match=str(assignment.path(subjects, "cd34"))):
        assignment.load(subjects, "cd34")


# --- Carried over from the last kiosk session ------------------------------------------------------

FRAMES = 240
#: `visual_search` with a pool over its two looks and one plan, `train`: Warm moves itself up on 2
#: of 2 right; Crowd steps the set size (4, 6, 8, 10) three right a level harder.
POOL = ("Pool('pairings', ((RED_DISC, GREEN_DISC), (GREEN_DISC, RED_DISC), "
        "(GREEN_SQUARE, RED_DISC)), odd='target_appearance', distractor='distractor_appearance')")
SOURCE = (
    "\n\nimport dataclasses as _dataclasses\n"
    "from wl_xcon.scheduler import EVERY_TRIAL\n"
    "from wl_xcon.task import (Block, ByCriterion, Condition, Plan, Pool, Staircase, NEITHER, "
    "NOT_DIFFICULTY)\n"
    "RED_DISC, GREEN_DISC = Disc(size=1.0, color=RED), Disc(size=1.0, color=GREEN)\n"
    "GREEN_SQUARE = Square(size=1.0, color=GREEN)\n"
    "search = _dataclasses.replace(search, params=[*search.params, "
    "Param('pairings', unit='pairings', low=1, high=7, start=1)])\n"
    "TASK = _dataclasses.replace(\n"
    "    TASK, structures={'search': search},\n"
    "    meanings={**TASK.meanings, 'pairings': Meaning(NOT_DIFFICULTY, NEITHER, "
    "note='which pairings are drawn')},\n"
    f"    pool={POOL},\n"
    "    plans={'train': Plan([\n"
    "        Block('Warm', [Condition('c', {}, target=1)], counting=EVERY_TRIAL, "
    "criterion=(1.0, 2)),\n"
    "        Block('Crowd', [Condition('c', {}, target=1)], counting=EVERY_TRIAL, "
    "staircase=Staircase('set_size', (4, 6, 8, 10))),\n"
    "    ], order=ByCriterion())})\n"
)
VALUES = {**_sessions.SEARCH_VALUES, "pairings": 1}


class _Drained(Simulated):
    """A link that queues `script[n]` as the `n`th drain begins."""

    def __init__(self, script):
        super().__init__()
        self.script, self.drains = dict(script), 0

    def drain(self) -> list:
        self.drains += 1
        assert self.drains <= 50, "the session is not ending"
        for command in self.script.get(self.drains, ()):
            self.queue(command)
        return super().drain()


def _right(values: dict) -> Scripted:
    held = round(values["fix_hold"] * FRAMES) + 20
    target = f"search.{values['target_index']}"
    return Scripted({SaccadeTo("search.target"): held + 10},
                    inside={**{frame: "fix" for frame in range(1, held + 1)},
                            **{frame: target for frame in range(held + 1, held + 400)}})


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    """One real run of plan `train` from Warm on the simulators, as a lane's record would hold it:
    two right answers move it up to Crowd, three more step Crowd's set size from 6 to 8, and a
    person set the pool to three pairings before the first trial. Returns its task and its record
    folder."""
    folder = tmp_path_factory.mktemp("ran")
    path = folder / "search.py"
    path.write_text(Path("tasks/visual_search.py").read_text() + SOURCE)
    trials = 5
    spec = SessionSpec(
        task=str(path), allocation="tasks/allocation.py", root=folder,
        session_id="2027-01-14_01", subject=ANIMAL, trials=trials, frame_period=1 / FRAMES,
        seed=7, values=dict(VALUES), bounds=_sessions.bounds(subject=ANIMAL),
        already_delivered_today=0.0, deployment=Deployment.RIG_FIXED, geometry=DIRECT,
        session_kind="training", calibration=SRGB, plan="train", start_block="Warm",
    )
    session = Session(spec, card=Card(), pump=Pump(),
                      link=_Drained({1: [SetParameter("pairings", 3, JAKE)]}))
    session.wall_clock = lambda: 1_700_000_000.0 + session.now()
    session.left_cage(at=1_700_000_000.0)
    session.head_fixed(at=session.wall_now())

    def built(trial, values, index):
        if index == trials - 1:
            session.link.queue(Stop(by=JAKE))
        return _right(values)

    session.world = built
    session.run()
    assert session.refusals == []
    return _load_task(path), session.directory


def _approved(subjects: Path) -> Assignment:
    assignment.propose(subjects, ANIMAL, {**FIRST, "values": dict(VALUES)}, JAKE)
    return assignment.approve(subjects, ANIMAL, ["pump calibration"], JAKE)


def _record(source: Path, target: Path, held: Assignment | None, *, cut: bool = False) -> None:
    """`source`'s record copied to `target`, its `config.json` holding `held` as a kiosk record's
    does (`assignment.recorded`), or nothing; `cut`, only its first trial, its run never ended."""
    shutil.copytree(source, target)
    config_path = target / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if held is not None:
        config[assignment.CONFIG_KEY] = assignment.recorded(held)
    config_path.write_text(json.dumps(config), encoding="utf-8")
    if cut:
        trials = (target / "trials.jsonl").read_text(encoding="utf-8").splitlines()
        (target / "trials.jsonl").write_text(trials[0] + "\n", encoding="utf-8")
        runs = (target / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        (target / "runs.jsonl").write_text(
            "".join(line + "\n" for line in runs if json.loads(line)["event"] != "end"),
            encoding="utf-8")


def _kiosk(root: Path, session_id: str, animal: str, source: Path, held, **cut) -> None:
    """A kiosk session's folder: its shared `kiosk/` and `animal`'s record."""
    (root / session_id / assignment.KIOSK_DIRNAME).mkdir(parents=True)
    _record(source, root / session_id / animal / "xcon", held, **cut)


def test_carried_goes_on_where_the_last_kiosk_session_left_it(subjects, tmp_path, ran):
    """The animal's last kiosk record under this assignment, read by the run's own rules: the
    stage it reached (Crowd, not the assignment's Warm), Crowd's staircase level (8 objects) and
    the pool (three pairings). An older kiosk record (cut at its first trial, in Warm) is not the
    last; newer kiosk sessions the animal was not in, or only drank in (its record holds no run),
    are passed over."""
    task, record = ran
    held = _approved(subjects)
    root = tmp_path / "sessions"
    _kiosk(root, "2027-01-13_01", ANIMAL, record, held, cut=True)
    _kiosk(root, "2027-01-14_01", ANIMAL, record, held)
    _kiosk(root, "2027-01-15_01", "cd34", record, None)
    drank = root / "2027-01-16_01" / ANIMAL / "xcon"
    drank.mkdir(parents=True)
    (root / "2027-01-16_01" / assignment.KIOSK_DIRNAME).mkdir()
    (drank / "config.json").write_text(json.dumps(
        {"subject": ANIMAL, assignment.CONFIG_KEY: assignment.recorded(held)}), encoding="utf-8")

    went = assignment.carried(root, ANIMAL, held, task)

    assert went is not None
    assert (went.stage, went.climb.value, went.pool) == ("Crowd", 8, 3)
    assert went.stage != held.start_block


def test_carried_starts_afresh_after_the_assignment_changed(subjects, tmp_path, ran):
    """A new version since the last kiosk record: `None`, the lane starts from the assignment as
    it now stands, though an older record held the version before. An approval again, which
    changes no task, stage or setting, keeps the version and the record still carries; and with
    no record at all, nothing is carried."""
    task, record = ran
    held = _approved(subjects)
    root = tmp_path / "sessions"
    assert assignment.carried(root, ANIMAL, held, task) is None
    _kiosk(root, "2027-01-14_01", ANIMAL, record, held)

    again = assignment.approve(subjects, ANIMAL, ["pump calibration", "eye tracker"], TECH)
    assert assignment.carried(root, ANIMAL, again, task).stage == "Crowd"

    changed = assignment.propose(subjects, ANIMAL, {"start_block": "Crowd"}, JAKE)
    approved = assignment.approve(subjects, ANIMAL, ["pump calibration"], JAKE)
    assert assignment.carried(root, ANIMAL, changed, task) is None
    assert assignment.carried(root, ANIMAL, approved, task) is None


def test_carried_ignores_rig_records(subjects, tmp_path, ran):
    """A rig session's record (`<sid>/xcon/`, no `kiosk/` beside it) is never a kiosk session's,
    even the animal's newest, naming the same assignment: with only one, nothing is carried; with
    an older kiosk record, the kiosk record is."""
    task, record = ran
    held = _approved(subjects)
    root = tmp_path / "sessions"
    _record(record, root / "2027-01-16_01" / "xcon", held, cut=True)
    assert assignment.carried(root, ANIMAL, held, task) is None

    _kiosk(root, "2027-01-14_01", ANIMAL, record, held)
    assert assignment.carried(root, ANIMAL, held, task).stage == "Crowd"


def _cut_line(record: Path) -> None:
    with (record / "trials.jsonl").open("a", encoding="utf-8") as handle:
        handle.write('{"run": 0, "ind')


def _another_subject(record: Path) -> None:
    config = json.loads((record / "config.json").read_text(encoding="utf-8"))
    (record / "config.json").write_text(json.dumps({**config, "subject": "cd34"}),
                                        encoding="utf-8")


def test_a_torn_kiosk_record_is_refused_with_its_path(subjects, tmp_path, ran):
    """The animal's last kiosk record that cannot be read -- a `config.json` naming another animal
    in its folder -- is refused naming its folder, never passed over for an older one or read as
    nothing to carry."""
    task, record = ran
    held = _approved(subjects)
    root = tmp_path / "sessions"
    _kiosk(root, "2027-01-13_01", ANIMAL, record, held)
    _kiosk(root, "2027-01-14_01", ANIMAL, record, held)
    torn = root / "2027-01-14_01" / ANIMAL / "xcon"
    _another_subject(torn)
    with pytest.raises(Torn, match=str(torn)):
        assignment.carried(root, ANIMAL, held, task)


def test_a_last_kiosk_record_cut_short_is_carried_past_its_torn_line_and_says_so(subjects, tmp_path,
                                                                               ran):
    """The controller's Task 8 ruling as revised (2026-12-08): the animal's last kiosk record whose
    last line a crash cut short is read past that line, as a lane's resume reads it
    (`resume.lane_rows`), and carried: from that record, never an older one, and the same as the
    record whole; `seen` says the record and that its last line was read past, for the lane's open
    to warn by name."""
    task, record = ran
    held = _approved(subjects)
    root = tmp_path / "sessions"
    _kiosk(root, "2027-01-13_01", ANIMAL, record, held)
    _kiosk(root, "2027-01-14_01", ANIMAL, record, held)
    whole = assignment.carried(root, ANIMAL, held, task)
    torn = root / "2027-01-14_01" / ANIMAL / "xcon"
    _cut_line(torn)
    seen: dict = {}

    went = assignment.carried(root, ANIMAL, held, task, seen=seen)

    assert went is not None and went.stage == whole.stage
    assert seen == {"record": torn, "passed": 1, "torn_last": True}


@pytest.mark.parametrize("values", [
    {"reward_correct": float("nan")}, {"reward_correct": float("inf")},
    {"steps": [1.0, float("nan")]}, {"steps": [{"each": float("-inf")}]},
    {"nested": {"deeper": {"x": float("nan")}}}, {"nested": {"list": [[float("inf")]]}},
], ids=["nan", "inf", "in-a-list", "in-a-list-of-maps", "in-maps", "in-lists-in-maps"])
def test_a_file_holding_a_number_that_is_not_finite_is_refused_where_it_is_read(subjects, values):
    """`json.loads` reads `NaN` and `Infinity`, which the file never holds: a file edited by hand to
    hold one, however deep in its settings, is refused naming its path, never read as an
    assignment (the writer already refuses one; this is the reader's own check)."""
    assignment.propose(subjects, ANIMAL, FIRST, JAKE)
    file = assignment.path(subjects, ANIMAL)
    data = json.loads(file.read_text(encoding="utf-8"))
    data["current"]["values"] = values
    file.write_text(json.dumps(data, allow_nan=True), encoding="utf-8")

    with pytest.raises(Torn, match="not finite"):
        assignment.load(subjects, ANIMAL)
