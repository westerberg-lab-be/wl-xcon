"""**A kiosk session after a restart** (the kiosk plan's Task 12; the design §5.6, "Restarts", and §5.9,
item 3, the PI's welfare review in the UI on 2026-12-06: "crash resume, same number, staff alert"),
and **XC-688**: a stopped service says so in the session log, and a kiosk's faults are contained.

- **Found.** A kiosk session with an `opened` row and no `closed` row is found as `wlx taskd` starts
  (`kiosk.open_kiosks`); `stranded.find`, which looks for a departure with no return, still does not
  find it, and a rig's stranded session is found as it always was.
- **Resumed, with its number.** The service resumes it at its first pass, before any command:
  the box asked which session it holds, as a rig resume asks; a `restarted` row; the trial counter
  above every number any lane's `trial_starts.jsonl` holds; each lane rebuilt from its own record
  as its animal next arrives, where its record left it, owed a gap; and a warning on the feed.
- **Doses.** Each dose is a `charged` row in the session log once it is charged -- a trial's at the
  trial's end, never in its frames (the PI, 2026-12-07) -- and an
  `attributed` row once identity answers who drank it; a dose charged and never attributed before
  the restart is credited to its earner once, `credited_to_earner` (Review Focus 3).
- **A staff assertion never survives a restart** (the plan's Call 9; Review Focus 4).
- **Held, not resumed**: a kiosk whose box holds another session, or on a service with no camera
  or panel, or whose log cannot be read, takes no trial and nothing else opens; its End closes it.
- **Its End** closes it without a return, as any kiosk's does. An End refused after its lanes' runs
  ended leaves them stopped across a restart, never reopened at their plan's first stage.
- **XC-688.** `shutdown` writes a `service_stopped` row and leaves the kiosk open, so the next start
  resumes it; a fault out of a kiosk's boundary is said on the console and in the log, never the
  service's end; and an End whose `closed` row cannot be written is refused, the kiosk still open.
  A lane stopped by its trial's fault is said naming the animal, its trials and kiosk water stopped
  (the Task 15 re-review, R1); and a manual press whose pump jams is contained and refused, never
  the service's end (XC-661).

On the simulated cage (`tests/_cage.py`); a crash is the service dropped without its `shutdown`, and
a restart a new service on the same root, box and apparatus.
"""

from __future__ import annotations

import dataclasses
import gc
import json

import pytest

import _cage
from test_kiosk_controls import _scripted, _to
from test_kiosk_doses import ANIMALS, ML, _earn, _lanes, _opened
from test_kiosk_lanes import _planned, _rows, _runs, _warnings
from test_kiosk_open import FIRST, SECOND, _block, _box_rows, _kinds, _kiosk_open, _log, _service
from test_service import BY, _end, _refused, _step, _strand
from wl_xcon import actor as actors
from wl_xcon import assignment, identity, kiosk, link, record, resume, stranded, taskd, welfare
from wl_xcon.link import Idle

#: Who a restart's own rows name: the rig itself (`wlx taskd` starting again), nobody pressing
#: anything (`kiosk.RESTART`); and who a fault at a kiosk's boundary names (`kiosk.KIOSK`).
RESTART = actors.to_map(actors.System("taskd"))
KIOSK = actors.to_map(actors.System("kiosk"))


def _restarted(cage, *, asserted=None, touches=None, apparatus=True):
    """`wlx taskd` started again on `cage`'s root, the last service dropped as a crash drops it: its
    first pass, and every lane rebuilt from now on scripted to touch `touches` (the target by
    default) as `_opened`'s are. `asserted` is its identity, the cage's staff source by default."""
    service = _service(cage, apparatus=apparatus)
    if apparatus:
        service.identity = cage.asserted if asserted is None else asserted
    frame = _step(service)
    if service.kiosk is not None and service.kiosk.parts is not None:
        _scripted(service, touches or {animal: "target" for animal in ANIMALS})
    return service, frame


def _starts(lane) -> list[dict]:
    path = lane.session.directory / "trial_starts.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _numbers(lane) -> list[int]:
    return [row["trial_number"] for row in _starts(lane)]


# --- found, and resumed with its number --------------------------------------------------------------


def test_a_kiosk_open_without_close_is_found_at_restart_and_resumed_with_its_number(tmp_path):
    """A kiosk left open by a crash is found -- by its session log, never by `stranded.find` -- and
    resumed at the next start's first pass with the same number: the box asked which session it
    holds (a read, never an open), the exchange in its `sync_box.jsonl`, a `restarted` row, and no
    new folder. Once ended it is found no more."""
    cage, service = _opened(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")

    assert kiosk.open_kiosks(cage.sessions) == [FIRST]
    assert stranded.find(cage.sessions) == []
    asked = len(cage.box.asked)

    again, frame = _restarted(cage)

    assert again.kiosk is not None and again.kiosk.session_id == FIRST
    assert isinstance(frame, Idle) and frame.kiosk == FIRST
    assert again.kiosk.held is None
    assert cage.box.asked[asked:] == [("current", None)]
    assert _box_rows(cage.sessions)[-1]["asked"] == "current"
    assert sorted(path.name for path in cage.sessions.iterdir()) == [FIRST]
    (restarted,) = _rows(cage, "restarted")
    assert restarted["by"] == RESTART and restarted["held"] is None, restarted

    _step(again, _end(returned=None))

    assert kiosk.open_kiosks(cage.sessions) == []
    assert _kinds(cage.sessions)[-1] == "closed"


def test_a_kiosk_resumes_with_the_manual_press_it_opened_with(tmp_path):
    """XC-643: the manual press a console set at the kiosk's open is the restarted kiosk's too, read
    back from its `opened` row, never the default."""
    cage, service = _opened(tmp_path, manual_doses=4)

    again, _ = _restarted(cage)

    assert again.kiosk is not None and again.kiosk.held is None
    assert again.kiosk.settings.manual_doses == 4


def test_open_kiosks_finds_only_a_kiosk_left_open(tmp_path):
    """Only a kiosk folder whose log has no `closed` row is found: a rig's session folder, stranded or
    not, never; a closed kiosk never; and a log torn by a crash mid-write is still found, since its
    number was taken, and so is one whose `opened` row cannot be read."""
    root = tmp_path / "sessions"
    _strand(root, "2027-01-13_01")
    for name, rows in (("2027-01-13_02", ['{"kind": "opened"}', '{"kind": "closed"}']),
                       ("2027-01-13_03", ['{"kind": "opened"}', '{"kind": "seen", "an']),
                       ("2027-01-13_04", ['{"kind": "ope']),
                       ("2027-01-13_05", ['{"kind": "opened"}', '{"kind": "closed"}',
                                          '{"kind": "seen"}'])):
        folder = root / name / "kiosk"
        folder.mkdir(parents=True)
        (folder / kiosk.SESSION_LOG).write_text("\n".join(rows) + "\n")

    assert kiosk.open_kiosks(root) == ["2027-01-13_03", "2027-01-13_04"]
    assert kiosk.open_kiosks(tmp_path / "none") == []
    assert [found.session_id for found in stranded.find(root)] == ["2027-01-13_01"]


def test_each_lane_resumes_where_its_record_left_it(tmp_path):
    """ab01's lane ran three right trials -- Warm twice, which moves it on, then Hard -- and the
    process died. Rebuilt as ab01 next arrives, its lane is where its record left it: its run goes on
    in Hard, as the next run of its session (run 2), its count, its last number and the fluid
    charged to it before the crash all as they were, so its own stops and figures go on from
    there."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _planned(tmp_path, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    (lane,) = _lanes(service, cage, "ab01")
    for _ in range(6):
        if len(_lines(lane)) == 3:
            break
        _earn(service, "ab01")
    assert [line["block"] for line in _lines(lane)] == ["Warm", "Warm", "Hard"]

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")

    starts = [row for row in _runs(rebuilt.session.directory) if row["event"] == "start"]
    assert [(row["run_in_session"], row["start_block"]) for row in starts] == [(1, "Warm"),
                                                                                (2, "Hard")]
    assert (rebuilt.count, rebuilt.last_index, rebuilt.state) == (3, 3, kiosk.RUNNING)
    assert rebuilt.session.welfare.commanded == pytest.approx(3 * ML)
    (reopened,) = [row for row in _rows(cage, "lane_opened", "ab01") if row["resumed"]]
    assert reopened["goes_on"] == "Hard"

    for _ in range(3):
        if len(_lines(rebuilt)) == 4:
            break
        _earn(again, "ab01")

    assert [line["block"] for line in _lines(rebuilt)] == ["Warm", "Warm", "Hard", "Hard"]
    assert rebuilt.count == 4 and rebuilt.session.welfare.commanded == pytest.approx(4 * ML)


def _lines(lane) -> list[dict]:
    path = lane.session.directory / "trials.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()
            if json.loads(line).get("kind", "trial") == "trial"] if path.exists() else []


def _length(cage, animal: str, trials: int) -> None:
    """`animal`'s assignment approved again as a plain run of `trials` trials."""
    assignment.propose(cage.subjects, animal, {"trials": trials}, _cage.STAFF, clock=cage.clock.wall)
    assignment.approve(cage.subjects, animal, _cage.ACKNOWLEDGED, _cage.STAFF, clock=cage.clock.wall)


def _play_out(service, animal: str, most: int = 8) -> None:
    """`animal`'s lane turned, bound, until it stops (at most `most` passes)."""
    lane = service.kiosk.lanes[animal]
    for _ in range(most):
        if lane.state != kiosk.RUNNING:
            return
        service.kiosk.turn(animal, kiosk.Binding(animal, "camera", None))


def test_a_lanes_trial_count_goes_on_across_a_restart(tmp_path):
    """The Task 12 review, I1 (its probe): ab01's assignment is three trials and two ran before the
    crash. Its rebuilt lane runs exactly one more and stops -- three in the session, as its stop by
    count says -- never the assignment's three again."""
    cage, service = _opened(tmp_path)
    _length(cage, "ab01", 3)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _earn(service, "ab01")
    assert (lane.count, lane.state) == (2, kiosk.RUNNING)

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    assert (rebuilt.count, rebuilt.state) == (2, kiosk.RUNNING)
    _play_out(again, "ab01")

    assert (rebuilt.count, rebuilt.state) == (3, kiosk.STOPPED)
    assert len(_lines(rebuilt)) == 3


def test_a_lane_that_ran_its_count_before_a_restart_comes_back_stopped(tmp_path):
    """ab01's two trials of two all ran, and the crash came before the pass that would have ended its
    run: its rebuilt lane is stopped, no run started again, and it runs no trial."""
    cage, service = _opened(tmp_path)
    _length(cage, "ab01", 2)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _earn(service, "ab01")
    assert (lane.count, lane.state) == (2, kiosk.RUNNING)
    runs = len(_runs(lane.session.directory))

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")

    assert (rebuilt.count, rebuilt.state) == (2, kiosk.STOPPED)
    assert len(_runs(rebuilt.session.directory)) == runs
    assert not again.kiosk.turn("ab01", kiosk.Binding("ab01", "camera", None))
    (reopened,) = [row for row in _rows(cage, "lane_opened", "ab01") if row["resumed"]]
    assert reopened["state"] == kiosk.STOPPED


def test_a_swap_before_a_restart_is_not_one_of_the_lanes_trials(tmp_path):
    """Item 5's count across a restart: a trial of ab01's ended `animal_changed` before the crash is
    none of its three, so after the restart it still has two to run."""
    cage, service = _opened(tmp_path)
    _length(cage, "ab01", 3)
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    cage.asserted.enroll(True, BY)
    cage.asserted.assert_("cd02", BY)
    _earn(service, "ab01")
    cage.asserted.enroll(False, BY)
    assert service.kiosk.lanes["ab01"].count == 1

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    _play_out(again, "ab01")

    assert (rebuilt.count, rebuilt.state) == (3, kiosk.STOPPED)


def test_a_paused_lane_stays_paused_and_a_stopped_lane_stays_stopped_after_a_restart(tmp_path):
    """Each animal is where it was: cd02's lane paused before the crash comes back paused, its run
    parked; ab01's, stopped for the session, comes back stopped, with no run started again."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    _step(service, _to("cd02", link.Pause(by=BY)), _to("ab01", link.Stop(by=BY)))
    assert (service.kiosk.lanes["ab01"].state, service.kiosk.lanes["cd02"].state) == (
        kiosk.STOPPED, kiosk.PAUSED)
    runs = len(_runs(service.kiosk.lanes["ab01"].session.directory))

    again, _ = _restarted(cage)
    ab01, cd02 = _lanes(again, cage, *ANIMALS)

    assert (ab01.state, cd02.state) == (kiosk.STOPPED, kiosk.PAUSED)
    assert len(_runs(ab01.session.directory)) == runs
    assert cd02.trials.gi_frame is not None, "cd02's run is parked at a boundary"
    assert not again.kiosk.turn("ab01", kiosk.Binding("ab01", "camera", None))
    assert not again.kiosk.turn("cd02", kiosk.Binding("cd02", "camera", None))


def test_a_rebuilt_lane_keeps_the_assignment_it_was_running(tmp_path):
    """The PI, 2026-12-07, asked in the UI: "a rebuilt lane keeps the assignment it was running".
    ab01's lane runs three trials of its assignment and ran two; an edit made for its next session
    -- six trials -- is approved before the crash. Its rebuilt lane runs the version it was running,
    its `config.json` unchanged: one trial more, never four; the edit is its next session's."""
    cage, service = _opened(tmp_path)
    _length(cage, "ab01", 3)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _earn(service, "ab01")
    running = lane.assigned
    _length(cage, "ab01", 6)
    assert assignment.load(cage.subjects, "ab01").version != running["version"]

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    _play_out(again, "ab01")

    assert rebuilt.assigned == running
    config = json.loads((rebuilt.session.directory / "config.json").read_text())
    assert config[assignment.CONFIG_KEY] == running
    assert (rebuilt.count, rebuilt.state, len(_lines(rebuilt))) == (3, kiosk.STOPPED, 3)


def test_a_lane_whose_assignment_awaits_approval_is_rebuilt_on_the_one_it_was_running(tmp_path):
    """An edit proposed for ab01's next session leaves its assignment unapproved; a crash then does
    not keep its lane closed for the rest of the session: it is rebuilt on the version it was
    running, which was approved."""
    cage, service = _opened(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    running = lane.assigned
    assignment.propose(cage.subjects, "ab01", {"trials": 9}, _cage.STAFF, clock=cage.clock.wall)
    assert not assignment.load(cage.subjects, "ab01").approved

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")

    assert rebuilt.assigned == running and rebuilt.state == kiosk.RUNNING


#: A plan of two stages in order: Long, of five trials, then Next, of one.
COUNTED_PLAN = "counted_plan.py"
COUNTED_SOURCE = (
    "\n\nimport dataclasses as _dataclasses\n"
    "from wl_xcon.scheduler import EVERY_TRIAL\n"
    "from wl_xcon.task import Block, Condition, Plan\n"
    "TASK = _dataclasses.replace(TASK, plans={'p': Plan([\n"
    "    Block('Long', [Condition('c', {}, target=1)], counting=EVERY_TRIAL, trials=5),\n"
    "    Block('Next', [Condition('c', {}, target=1)], counting=EVERY_TRIAL),\n"
    "])})\n"
)


def _counted_plan(tmp_path, cage) -> None:
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / COUNTED_PLAN).write_text((_cage.FIXTURES / _cage.TASK).read_text() + COUNTED_SOURCE)
    cage.tasks = tasks
    assignment.propose(cage.subjects, "ab01", {"task": COUNTED_PLAN, "plan": "p"}, _cage.STAFF,
                       clock=cage.clock.wall)
    assignment.approve(cage.subjects, "ab01", _cage.ACKNOWLEDGED, _cage.STAFF, clock=cage.clock.wall)


def test_a_plans_block_count_carries_across_a_restart(tmp_path):
    """The PI, 2026-12-07, asked in the UI: "40 trials done before the crash leaves 60 after"
    (closes XC-647). ab01's stage Long is five trials; three ran before the crash. Its rebuilt lane goes on
    in Long for two more, then Next -- five in Long in all, never three and five."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _counted_plan(tmp_path, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    (lane,) = _lanes(service, cage, "ab01")
    for _ in range(3):
        _earn(service, "ab01")
    assert [line["block"] for line in _lines(lane)] == ["Long"] * 3

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    _play_out(again, "ab01", most=12)

    assert [line["block"] for line in _lines(rebuilt)] == ["Long"] * 5 + ["Next"]
    assert rebuilt.state == kiosk.STOPPED
    assert not [line for line in _warnings(again, "ab01") if "afresh" in line]


@pytest.mark.parametrize("first, between", [(3, [0]), (3, [1]), (2, [1, 1]), (1, [0, 2])],
                         ids=["probe-none-between", "probe-one-between", "three-in-a-row",
                              "three-one-empty"])
def test_a_plans_block_count_carries_through_restarts_in_a_row(tmp_path, first, between):
    """The Task 12 re-review, I3 (its probe): the count goes on through any number of restarts, not
    one. ab01's stage Long is five trials; `first` ran before the first crash, and each rebuilt lane
    ran `between` more -- none, too -- before the next. Its last rebuilt lane goes on in Long for
    what is left of five, then Next: five in Long in all, never the last run's count alone."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _counted_plan(tmp_path, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    _lanes(service, cage, "ab01")
    for _ in range(first):
        _earn(service, "ab01")
    # Each crashed service kept, as a crash leaves its record: a service dropped here would have
    # its lanes' runs closed, and ended, by the collector.
    crashed = [service]
    for played in between:
        again, _ = _restarted(cage)
        crashed.append(again)
        _lanes(again, cage, "ab01")
        for _ in range(played):
            _earn(again, "ab01")

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    _play_out(again, "ab01", most=12)

    assert [line["block"] for line in _lines(rebuilt)] == ["Long"] * 5 + ["Next"]
    assert rebuilt.state == kiosk.STOPPED


def test_a_task_file_edited_while_down_starts_the_lane_afresh_and_says_why(tmp_path):
    """The PI, 2026-12-07, asked in the UI: "start fresh". ab01's stage Long is five trials and three
    ran; its task file is edited while `wlx taskd` is down, so its last run's plan cannot be gone on
    from. Its rebuilt lane starts at its recorded start stage, its block counted afresh -- five in
    Long, after the three -- its staff stop still held, and the console says so, naming the task
    and why."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _counted_plan(tmp_path, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    (lane,) = _lanes(service, cage, "ab01")
    for _ in range(3):
        _earn(service, "ab01")
    _scheduled(service, cage, "trials", 7)
    path = cage.tasks / COUNTED_PLAN
    # Edited while the kiosk was down: Next is now two trials.
    path.write_text(path.read_text().replace("Block('Next', [Condition('c', {}, target=1)]",
                                             "Block('Next', [Condition('c', {}, target=2)]"))

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    _play_out(again, "ab01", most=12)

    (said,) = [line for line in _warnings(again, "ab01") if "afresh" in line]
    assert COUNTED_PLAN in said and "changed while the kiosk was down" in said
    assert not [row for row in rebuilt.session._controls if "afresh" in row[3]], "said once"
    assert "scheduled stop" in said and "fluid" in said
    assert [line["block"] for line in _lines(rebuilt)] == ["Long"] * 3 + ["Long"] * 5 + ["Next"] * 2
    (carried,) = _carried_schedule(rebuilt)
    assert carried["stop"] == "trials"


def _scheduled(service, cage, kind: str, value) -> None:
    """A staff member's scheduled stop for ab01's lane, sent from the console."""
    frame = _step(service, _to("ab01", link.ScheduleStop(kind=kind, value=value, by=BY)))
    assert not _refused(frame), _refused(frame)


def _carried_schedule(lane) -> list[dict]:
    path = lane.session.directory / "controls.jsonl"
    return [row for row in map(json.loads, path.read_text().splitlines())
            if row["kind"] == "schedule" and row.get("carried")]


def test_a_staff_stop_after_trials_survives_a_restart_and_counts_on(tmp_path):
    """The PI, 2026-12-07, asked in the UI: staff-set scheduled stops survive a restart. A stop
    after four more trials is set after ab01's first; one more runs, and the process dies. Its
    rebuilt lane holds the stop again and runs the three left, then stops for it."""
    cage, service = _opened(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _scheduled(service, cage, "trials", 4)
    _earn(service, "ab01")

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    _play_out(again, "ab01", most=12)

    assert (len(_lines(rebuilt)), rebuilt.state) == (5, kiosk.STOPPED)
    (stopped,) = _rows(cage, "lane_stopped", "ab01")
    assert "scheduled stop" in stopped["why"]
    (carried,) = _carried_schedule(rebuilt)
    assert (carried["stop"], carried["target"], carried["by"]) == ("trials", 3.0, actors.to_map(BY))


def test_a_staff_stop_after_ml_survives_a_restart(tmp_path):
    """A stop after three doses' mL this session, set after ab01's first trial; one more, and the
    crash. Rebuilt, its fluid is what its record says, and the stop ends its run after one more."""
    cage, service = _opened(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _scheduled(service, cage, "fluid", round(3 * ML, 6))
    _earn(service, "ab01")

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    _play_out(again, "ab01", most=12)

    assert (len(_lines(rebuilt)), rebuilt.state) == (3, kiosk.STOPPED)
    assert "scheduled stop" in _rows(cage, "lane_stopped", "ab01")[-1]["why"]


def test_a_staff_stop_at_a_clock_time_passed_while_down_ends_the_lanes_run_at_once(tmp_path):
    """A stop at a clock time an hour ahead, set after ab01's first trial; the process dies and
    starts again two hours later. Rebuilt, its lane holds the stop again, already due: its run ends
    at its first boundary, no trial run."""
    import time as _time

    cage, service = _opened(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _scheduled(service, cage, "clock", _time.strftime("%H:%M", _time.localtime(
        cage.clock.wall() + 3600)))

    cage.clock.advance(7200.0)
    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    _play_out(again, "ab01")

    assert (len(_lines(rebuilt)), rebuilt.state) == (1, kiosk.STOPPED)
    assert "scheduled stop" in _rows(cage, "lane_stopped", "ab01")[-1]["why"]


def test_session_resumed_is_strobed_once_by_the_kiosk_and_by_no_lane(tmp_path):
    """The kiosk strobes `SESSION_RESUMED` once as it resumes, on the shared card, through its word
    log; a lane rebuilt later strobes none of its own, since a word naming no animal, once per
    arrival, would say nothing (the ledger's carry from Task 4)."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    resumed = service.allocation.code_for("SESSION_RESUMED")
    assert cage.card.codes.count(resumed) == 0

    again, _ = _restarted(cage)
    assert cage.card.codes.count(resumed) == 1
    _lanes(again, cage, *ANIMALS)

    assert cage.card.codes.count(resumed) == 1


def test_a_lanes_session_is_resumed_with_no_departure(tmp_path):
    """A lane's animal never left its cage: its session is resumed from a record read with no
    departure, and one given a departure is refused before anything is written."""
    cage, service = _opened(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    again, _ = _restarted(cage)
    read = resume.read(lane.session.directory, None, lane=True)
    bounds = lane.session.welfare.bounds
    built = again.kiosk.parts.session(again.kiosk, "ab01", bounds, cage.subjects / "ab01" / "bounds.py",
                                      lane.assigned)
    notes = (lane.session.directory / "welfare_notes.jsonl").read_text()

    with pytest.raises(RuntimeError, match="with none"):
        built.resume(dataclasses.replace(read, departure=cage.clock.wall()), by=BY, how="t")

    assert (lane.session.directory / "welfare_notes.jsonl").read_text() == notes


# --- numbers ------------------------------------------------------------------------------------------


def test_no_trial_number_is_issued_twice_across_a_restart(tmp_path):
    """Trials 1 and 2 were ab01's and 3 cd02's, and cd02's trial 7 died after it started -- its start
    row and its number strobed, no line. After the restart ab01 arrives first, before cd02's lane is
    rebuilt: its next trial is 8, above every number any lane took, and cd02's after it 9."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    _earn(service, "ab01")
    _earn(service, "cd02")
    cd02 = service.kiosk.lanes["cd02"]
    died = {**_starts(cd02)[-1], "trial_number": 7}
    with (cd02.session.directory / "trial_starts.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(died) + "\n")

    again, _ = _restarted(cage)
    (ab01,) = _lanes(again, cage, "ab01")
    _earn(again, "ab01")
    (cd02,) = _lanes(again, cage, "cd02")
    _earn(again, "cd02")

    assert _numbers(ab01) == [1, 2, 8] and _numbers(cd02) == [3, 7, 9]


def test_a_swap_before_the_restart_counts_for_neither_after_it(tmp_path):
    """A trial of ab01's ended `animal_changed` before the crash -- cd02 asserted at the screen on its
    first frame -- took a number and counts for neither animal: ab01's rebuilt lane counts only its
    own trial, and its last number is the swapped trial's."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    cage.asserted.enroll(True, BY)
    cage.asserted.assert_("cd02", BY)
    _earn(service, "ab01")
    cage.asserted.enroll(False, BY)
    assert [line["outcome"] for line in _lines(service.kiosk.lanes["ab01"])][-1] == "animal_changed"
    assert service.kiosk.lanes["ab01"].count == 1

    again, _ = _restarted(cage)
    (ab01,) = _lanes(again, cage, "ab01")

    assert (ab01.count, ab01.last_index) == (1, 2)


def test_a_lanes_fluid_is_never_below_what_the_log_charged_it(tmp_path):
    """A trial that died after its reward was charged has no line, so its record alone would give
    ab01's fluid one dose short; the session log's `charged` row holds it, and the rebuilt lane's
    fluid so far -- what its own stop by fluid reads -- is never below that."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    service.kiosk.log.row("charged", cage.clock.wall(), dose=2, earned_by="ab01", source="camera",
                          asserted_by=None, doses=1, ml=ML, lab_day=welfare.lab_day(
                              cage.clock.wall()), drinker=None)

    again, _ = _restarted(cage)
    (ab01,) = _lanes(again, cage, "ab01")

    assert ab01.session.welfare.commanded == pytest.approx(2 * ML)


# --- the restart's rows, its gap and its warning -------------------------------------------------------


def test_a_restart_writes_restarted_and_owes_every_lane_a_gap(tmp_path):
    """Each restart is one `restarted` row, naming the rig itself. Every lane rebuilt after it owes a
    gap row (written before its next trial: the plan's Task 14) counting the restarts in its break,
    two after two restarts; an animal whose lane first opens after the restart owes none."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")

    _restarted(cage)
    again, _ = _restarted(cage)
    ab01, cd02 = _lanes(again, cage, *ANIMALS)

    assert [row["by"] for row in _rows(cage, "restarted")] == [RESTART, RESTART]
    assert ab01.restarts == 2 and ab01.break_began is not None
    assert cd02.restarts == 0 and cd02.break_began is None


def test_a_restart_warns_on_the_feed(tmp_path):
    """Staff are told on the console that the kiosk restarted, by its number, and that it resumed
    with that number."""
    cage, service = _opened(tmp_path)

    again, frame = _restarted(cage)

    (said,) = [control.said for control in frame.controls
               if control.kind == "warning" and "restarted" in control.said]
    assert FIRST in said and "same number" in said, said


def test_a_restart_the_box_cannot_confirm_resumes_with_a_warning(tmp_path):
    """A box that holds no session, as after its own restart, cannot confirm the kiosk's number: the
    kiosk resumes, and the warning says the box cannot confirm it (the PI, 2026-12-03: "Carry on,
    with a warning")."""
    cage, service = _opened(tmp_path)
    cage.box.close(FIRST)

    again, frame = _restarted(cage)

    assert again.kiosk.session_id == FIRST and again.kiosk.held is None
    said = " ".join(control.said for control in frame.controls if control.kind == "warning")
    assert "cannot confirm session" in said and FIRST in said, said


# --- doses ---------------------------------------------------------------------------------------------


def test_a_charged_row_is_written_at_the_trials_end_never_in_its_frames(tmp_path):
    """The Task 12 review, I2, and the PI's answer of 2026-12-07 (asked in the UI): the session log
    is written at no frame of a trial. A dose's `charged` row is kept in storage made before the
    trial and written at the trial's end, at its boundary, once the trial's line is written. What a
    crash inside a trial would lose is in `dose_intents.jsonl` (`test_kiosk_write_first.py`)."""
    cage, service = _opened(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    log = service.kiosk.log
    written = log.row
    during: list[str] = []
    at_charge: list[int] = []

    def row(kind, at, **fields):
        if service.kiosk.bound is not None:
            during.append(kind)
        if kind == "charged":
            at_charge.append(len(_lines(lane)))
        return written(kind, at, **fields)

    log.row = row
    _earn(service, "ab01")
    _earn(service, "ab01")

    assert during == []
    assert [row["dose"] for row in _rows(cage, "charged")] == [1, 2]
    assert at_charge == [1, 2]


def test_a_charged_row_not_written_at_a_boundary_is_written_at_the_next(tmp_path):
    """A `charged` row whose write failed at its trial's end is kept, not dropped: the next boundary
    writes it, once."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    log = service.kiosk.log
    written = log.row
    failing = [True]

    def row(kind, at, **fields):
        if kind == "charged" and failing[0]:
            failing[0] = False
            raise OSError("disk full")
        return written(kind, at, **fields)

    log.row = row
    with pytest.raises(OSError):
        _earn(service, "ab01")
    assert _rows(cage, "charged") == []

    service.kiosk.step()

    assert [row["dose"] for row in _rows(cage, "charged")] == [1]


def test_a_charged_row_kept_by_a_failed_write_is_written_before_the_close(tmp_path):
    """A `charged` row kept by a failed write at its trial's end is written by the End, before its
    `closed` row, so a closed kiosk's log holds every dose it gave."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    log = service.kiosk.log
    written = log.row
    failing = [True]

    def row(kind, at, **fields):
        if kind == "charged" and failing[0]:
            failing[0] = False
            raise OSError("disk full")
        return written(kind, at, **fields)

    log.row = row
    with pytest.raises(OSError):
        _earn(service, "ab01")

    _step(service, _end(returned=None))

    assert service.kiosk is None
    kinds = [row["kind"] for row in _log(cage.sessions)]
    assert kinds.index("charged") < kinds.index("closed")


def test_more_charges_in_a_trial_than_its_slots_are_all_written():
    """The trial's charges are kept in slots made before it (`kiosk._Charges`); more than it holds
    are kept too, never dropped, and written in order."""
    rows = []

    class Kiosk:
        _found: list = []

        def _charged(self, *row):
            rows.append(row)

    charges = kiosk._Charges(2)
    for dose in range(1, 6):
        charges.keep(dose, None, 1, 0.05, float(dose), None)
    charges.flush(Kiosk())
    charges.flush(Kiosk())

    assert [row[0] for row in rows] == [1, 2, 3, 4, 5]


def test_each_dose_is_a_charged_row_then_an_attributed_row(tmp_path):
    """A trial's dose is `charged` in the session log as it is charged -- earned by its animal, its
    doses and mL -- and `attributed` once identity answers who drank it; a manual reward is charged
    earned by nobody."""
    cage, service = _opened(tmp_path, {1: "cd02", 2: "ab01"})
    _lanes(service, cage, *ANIMALS)

    _earn(service, "ab01")

    (charged,) = _rows(cage, "charged")
    assert (charged["dose"], charged["earned_by"], charged["doses"], charged["ml"]) == (
        1, "ab01", 1, ML)
    assert charged["source"] == "camera" and charged["asserted_by"] is None
    assert _rows(cage, "attributed") == []

    service.kiosk.step()
    service.kiosk.manual_reward(BY)
    service.kiosk.step()

    one, two = _rows(cage, "attributed")
    assert (one["dose"], one["earned_by"], one["received_by"], one["basis"]) == (
        1, "ab01", "cd02", welfare.SEEN_DRINKING)
    assert (two["dose"], two["earned_by"], two["received_by"]) == (2, None, "ab01")
    assert [row["earned_by"] for row in _rows(cage, "charged")] == ["ab01", None]


def test_a_restart_between_a_dose_and_its_drinker_credits_the_earner_once(tmp_path):
    """Review Focus 3: ab01 earned dose 1 and the process died before identity said who drank it --
    a `charged` row with no `attributed` row. At the restart the dose is credited to ab01 once,
    `credited_to_earner`, an `attributed` row written; a second restart credits it again never, and
    it is never dropped: ab01's day holds it earned and received once, and the next dose is 2."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    assert service.kiosk.ledger.pending() == (1,)

    once, _ = _restarted(cage)
    twice, _ = _restarted(cage)

    (attributed,) = _rows(cage, "attributed")
    assert (attributed["dose"], attributed["earned_by"], attributed["received_by"],
            attributed["basis"]) == (1, "ab01", "ab01", welfare.CREDITED_TO_EARNER)
    assert attributed["by"] == RESTART
    for after in (once, twice):
        assert after.kiosk.ledger.pending() == ()
    day = twice.kiosk.ledger.day("ab01", welfare.lab_day(cage.clock.wall()))
    assert (day.earned_ml, day.received_credited_ml, day.received_seen_ml) == (ML, ML, 0.0)

    _lanes(twice, cage, "ab01")
    _earn(twice, "ab01")

    assert [row["dose"] for row in _rows(cage, "charged")] == [1, 2]


def test_a_dose_a_staff_assertion_bound_at_its_charge_goes_to_that_drinker_across_a_restart(
        tmp_path):
    """Item 10: a staff assertion holding when a dose is charged binds its animal as the drinker
    then. The process dies before the boundary that would attribute it: at the restart it goes to
    that drinker, `seen_drinking` and `staff_asserted`, never credited to its earner instead."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    cage.asserted.enroll(True, BY)
    cage.asserted.assert_("ab01", BY)
    _earn(service, "ab01", "staff_asserted", BY)
    (charged,) = _rows(cage, "charged")
    assert charged["drinker"] == {"animal": "ab01", "source": "staff_asserted",
                                  "by": actors.to_map(BY)}

    _restarted(cage)

    (attributed,) = _rows(cage, "attributed")
    assert (attributed["earned_by"], attributed["received_by"], attributed["basis"],
            attributed["identity_source"], attributed["asserted_by"]) == (
        "ab01", "ab01", welfare.SEEN_DRINKING, "staff_asserted", actors.to_map(BY))


def test_a_manual_dose_left_unattributed_by_a_restart_is_listed_for_staff(tmp_path):
    """A manual reward nobody earned, given before the crash and never answered for, is recorded
    unattributed at the restart -- received by no one -- and listed and warned for staff to assign."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    service.kiosk.manual_reward(BY)

    again, frame = _restarted(cage)

    (attributed,) = _rows(cage, "attributed")
    assert (attributed["earned_by"], attributed["received_by"], attributed["basis"]) == (
        None, None, welfare.UNATTRIBUTED)
    assert [a.dose for a in again.kiosk.ledger.unattributed()] == [1]
    assert any("unattributed" in control.said for control in frame.controls)


# --- staff assertions --------------------------------------------------------------------------------


def test_a_restart_ends_a_staff_assertion(tmp_path):
    """Review Focus 4: a staff assertion holding when the process died never comes back. On the same
    identity source it is ended at the restart, enrollment with it; on a new one it is not there to
    end. Either way the log says it ended, by the restart, naming the animal."""
    for fresh in (False, True):
        cage, service = _opened(tmp_path / str(fresh))
        cage.asserted.enroll(True, BY)
        cage.asserted.assert_("ab01", BY)
        service.kiosk.step()
        assert [row["what"] for row in _rows(cage, "assertion")] == ["enrolling", "asserted"]

        asserted = identity.Asserted(cage.identity, clock=cage.clock) if fresh else cage.asserted
        again, _ = _restarted(cage, asserted=asserted)

        assert asserted.latest().source != "staff_asserted"
        assert not asserted.enrolling
        ended = [row for row in _rows(cage, "assertion") if row["what"] == "assertion_ended"]
        assert [(row["animal"], row["by"]) for row in ended] == [("ab01", RESTART)], fresh


# --- held, not resumed ---------------------------------------------------------------------------------


def test_a_kiosk_whose_box_holds_another_session_is_held_and_its_end_closes_it(tmp_path):
    """The box holds another session: resumed, this visit's recording would land in another visit's
    folder, so the kiosk is held, not resumed -- no lane, no trial, no reward, nothing else opens --
    saying why on the console; its End closes it, and the next open is a new kiosk."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(1.0, "ab01")])
    cage.box.close(FIRST)
    cage.box.open("another")

    again, frame = _restarted(cage)

    held = again.kiosk
    assert held is not None and held.session_id == FIRST and "holds session" in held.held
    assert any("holds session" in control.said for control in frame.controls)
    (restarted,) = _rows(cage, "restarted")
    assert "holds session" in restarted["held"]
    cage.clock.advance(2.0)
    _step(again)
    assert held.lanes == {} and not held.ready()
    assert held.open_lane("ab01", cage.clock.wall()) is None and held.lanes == {}
    refused = _step(again, _kiosk_open())
    assert f"a kiosk session is open ({FIRST})" in " ".join(_refused(refused))
    with pytest.raises(kiosk.ManualRefused, match="held"):
        held.manual_reward(BY)

    _step(again, _end(returned=None))

    assert again.kiosk is None and _kinds(cage.sessions)[-1] == "closed"
    assert kiosk.open_kiosks(cage.sessions) == []


def test_a_kiosk_found_by_a_service_with_no_camera_is_held(tmp_path):
    """A service with no camera and no panel serves no kiosk, so the kiosk it finds is held, not
    resumed, and its End closes it."""
    cage, service = _opened(tmp_path)

    again, frame = _restarted(cage, apparatus=False)

    assert again.kiosk is not None and "no camera" in again.kiosk.held
    seen = len(_rows(cage, "seen"))
    _step(again)
    _step(again)
    assert _rows(cage, "fault") == [] and len(_rows(cage, "seen")) == seen
    _step(again, _end(returned=None))
    assert again.kiosk is None and _kinds(cage.sessions)[-1] == "closed"


def test_a_kiosk_whose_log_cannot_be_read_is_held(tmp_path):
    """A log whose `opened` row cannot be read gives no group or settings to resume with: held,
    saying so, and its End closes it."""
    cage, service = _opened(tmp_path)
    log = cage.sessions / FIRST / "kiosk" / kiosk.SESSION_LOG
    log.write_text('{"kind": "ope\n')

    again, _ = _restarted(cage)

    assert again.kiosk is not None and "opened" in again.kiosk.held
    _step(again, _end(returned=None))
    assert again.kiosk is None


# --- its end, and a rig's stranded session ------------------------------------------------------------


def test_an_end_of_an_open_kiosk_closes_it_without_a_return(tmp_path):
    """The resumed kiosk's End writes `closed` and tells the box its number closed, a return time
    sent with it not recorded, since none of its animals left its cage; the next open is the box's
    next number."""
    cage, service = _opened(tmp_path)
    again, _ = _restarted(cage)

    frame = _step(again, _end(returned="now"))

    assert again.kiosk is None and _kinds(cage.sessions)[-1] == "closed"
    assert cage.box.asked[-1] == ("close", FIRST)
    assert any("records no return" in control.said for control in frame.controls)
    _step(again, _kiosk_open())
    assert again.kiosk.session_id == SECOND


def test_a_rig_stranded_session_is_unchanged(tmp_path):
    """A rig session stranded under the same root is found as it always was, beside the kiosk: still
    stranded after the kiosk resumes, offered resume and its return, and the kiosk's folder is no
    stranded session."""
    cage, service = _opened(tmp_path)
    _strand(cage.sessions, "2027-01-13_01")

    again, frame = _restarted(cage)

    assert [found.session_id for found in again.stranded] == ["2027-01-13_01"]
    assert [found.session_id for found in frame.stranded] == ["2027-01-13_01"]
    assert again.kiosk.session_id == FIRST
    assert kiosk.open_kiosks(cage.sessions) == [FIRST]


# --- XC-688 --------------------------------------------------------------------------------------------


def test_shutdown_with_a_kiosk_open_says_so_and_leaves_it_to_resume(tmp_path):
    """XC-688: `wlx taskd` stopped with a kiosk open writes a `service_stopped` row saying why -- not
    `closed`, since the next start resumes the kiosk with its number -- tells the box nothing, and
    the next start resumes it."""
    cage, service = _opened(tmp_path)
    asked = list(cage.box.asked)

    service.shutdown("wlx taskd stopped with the session open")

    assert service.kiosk is None
    (stopped,) = _rows(cage, "service_stopped")
    assert stopped["why"] == "wlx taskd stopped with the session open"
    assert "closed" not in _kinds(cage.sessions) and cage.box.asked == asked
    assert kiosk.open_kiosks(cage.sessions) == [FIRST]

    again, _ = _restarted(cage)

    assert again.kiosk.session_id == FIRST


def test_a_fault_out_of_a_kiosk_boundary_is_contained_and_said_once(tmp_path):
    """XC-688: a boundary that raises -- the display failing -- ends neither the service's loop nor
    the kiosk: the fault is a warning on the console and a `fault` row, once while it repeats, and
    again once it changes; the kiosk takes its next boundary when the fault is gone."""
    cage, service = _opened(tmp_path)
    display = service.kiosk.display
    real = display.idle

    def broken():
        raise OSError("the display is gone")

    display.idle = broken
    _step(service)
    _step(service)

    assert service.kiosk is not None
    said = [control.said for control in service.controls if "the display is gone" in control.said]
    assert len(said) == 1 and FIRST in said[0], said
    (fault,) = _rows(cage, "fault")
    assert "the display is gone" in fault["why"] and fault["by"] == KIOSK

    display.idle = real
    _step(service)
    display.idle = broken
    _step(service)

    assert len(_rows(cage, "fault")) == 2


def test_a_lanes_fault_at_a_boundary_stops_that_lane_and_is_contained(tmp_path):
    """XC-688: a trial whose reward is refused at a boundary -- the kiosk's calibration gone, so
    `Uncalibrated` -- stops that lane, saying why, and is said on the console; the service and the
    kiosk go on."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(1.0, "ab01")])
    cage.clock.advance(1.5)
    _step(service)
    assert "ab01" in service.kiosk.lanes
    service.kiosk.calibration = None

    _step(service)

    assert service.kiosk is not None
    assert service.kiosk.lanes["ab01"].state == kiosk.STOPPED
    assert any("for ab01 is refused: no dose calibration record was given to this kiosk" in
               control.said for control in service.controls)


def test_a_lane_stopped_by_its_trials_fault_names_the_animal_and_its_water_on_the_console(
        tmp_path, monkeypatch):
    """The Task 15 re-review, R1: ab01's trial faults, then cd02's, the same fault each time -- a fault
    of the trial loop, not a refused write, which stops no lane (Task 15b,
    `test_kiosk_lane_record`). Each lane stops, and staff are told by name, each animal its own
    warning and its own `fault` row -- never one taken for a repeat of the other's: the animal first,
    that it gets no more trials and so no water from the kiosk this session, and what restores it,
    then the cause; never that the kiosk "is still open". The service and the kiosk go on."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(1.0, "ab01"), _cage.swap(30.0, "cd02")])

    def faulted(self, *args, **kwargs):
        raise RuntimeError(f"the trial loop failed in {self.directory}")

    monkeypatch.setattr(record.SessionRecord, "trial", faulted)
    for _ in range(40):
        cage.clock.advance(1.0)
        _step(service)
        if all(service.kiosk.lanes.get(animal) is not None
               and service.kiosk.lanes[animal].state == kiosk.STOPPED for animal in ANIMALS):
            break

    assert service.kiosk is not None
    for animal in ANIMALS:
        assert service.kiosk.lanes[animal].state == kiosk.STOPPED
        (said,) = [control.said for control in service.controls
                   if control.said.startswith(f"{animal}'s lane stopped")]
        assert said.startswith(f"{animal}'s lane stopped: {animal} gets no more trials, and so no "
                               "water from the kiosk"), said
        assert "End this session and open a new one" in said and "still open" not in said
        assert said.index("End this session") < said.index("Its trial failed: ")
        assert "RuntimeError" not in said
        assert str(service.kiosk.lanes[animal].session.directory) in said
        (fault,) = [row for row in _rows(cage, "fault") if row["why"] == said]
    assert not [control.said for control in service.controls
                if "trial loop failed" in control.said and "still open" in control.said]


def test_a_manual_press_whose_pump_jams_is_contained_and_refused(tmp_path):
    """XC-661 (the Task 15 re-review, R2): a manual press whose pump raises once the dose is charged
    ends neither `wlx taskd`'s pass nor the kiosk: the fault is said on the console and as a `fault`
    row, the press is refused saying why, its dose keeps its `charged` row and its `manual_reward`
    row, and the next boundaries still run ab01's trials, each pumped."""
    from test_kiosk_water import _jam

    cage, service = _opened(tmp_path, {1: "cd02"}, script=[_cage.arrive(1.0, "ab01")])
    _lanes(service, cage, *ANIMALS)
    _jam(cage)

    frame = _step(service, link.ManualReward(by=BY))

    assert service.kiosk is not None and cage.pump.delivered == []
    (why,) = [why for why in _refused(frame) if "manual reward failed" in why]
    assert "failed (the pump stalled)" in why and "Check the pump" in why and "Jammed" not in why
    assert any("manual reward failed (the pump stalled)" in control.said
               for control in service.controls)
    (fault,) = [row for row in _rows(cage, "fault")
                if "the pump stalled" in row["why"] and "source" not in row]
    assert "manual reward" in fault["why"]
    # And it is a pump fault, as a trial's is (the Task 16 review; the PI, 2026-12-10): the kiosk
    # pauses for the console's wait, though this pump's reading says it is clear (the PI, 2026-12-12:
    # "Always wait the set time"), and then goes on.
    assert [row["source"] for row in _rows(cage, "fault") if "source" in row] == ["pump"]
    assert [row.get("pump_raised") for row in _rows(cage, "charged")] == [True]
    (charged,) = _rows(cage, "charged")
    assert (charged["dose"], charged["earned_by"], charged["doses"]) == (1, None, 3)
    (press,) = _rows(cage, "manual_reward")
    assert press["dose"] == 1 and press["by"] == actors.to_map(BY)

    cage.clock.advance(1.5)
    _step(service)
    assert service.kiosk.paused_for is not None and service.kiosk.lanes["ab01"].count == 0
    cage.clock.advance(service.kiosk.settings.pump_retry_s)
    for _ in range(3):
        _step(service)

    assert service.kiosk.lanes["ab01"].count >= 1
    assert len(cage.pump.delivered) == service.kiosk.lanes["ab01"].count


def test_a_kiosk_end_whose_closed_row_cannot_be_written_is_refused_and_it_stays_open(tmp_path):
    """XC-688: an End whose `closed` row cannot be written ends nothing: refused, saying why, the
    kiosk still open and the box told nothing; once the log can be written, the End closes it."""
    cage, service = _opened(tmp_path)
    log = service.kiosk.log
    real = log.row

    def unwritable(kind, at, **fields):
        if kind == "closed":
            raise OSError("no space left on the device")
        real(kind, at, **fields)

    log.row = unwritable
    asked = list(cage.box.asked)

    frame = _step(service, _end(returned=None))

    assert service.kiosk is not None and cage.box.asked == asked
    said = " ".join(_refused(frame))
    assert "no space left" in said and "still open" in said, said

    log.row = real
    _step(service, _end(returned=None))

    assert service.kiosk is None and _kinds(cage.sessions)[-1] == "closed"



def _unwritable_end(lane) -> None:
    """`lane`'s end row cannot be made: its run's record raises on the end row, every other row
    written. **Not a disk's refusal** (the Task 15b review's M3): a file the disk refuses is now its
    keeper's to carry, and the End goes on (`test_kiosk_lane_record`); this is a fault in building
    the row itself, which still refuses the End; it raises the `OSError` it raised when written."""
    record = lane.session._record
    real = record.run_row

    def run_row(event, run, at, **fields):
        if event == "end":
            raise OSError("no space left on the device")
        real(event, run, at, **fields)

    record.run_row = run_row


def test_a_refused_kiosk_end_says_its_lanes_runs_have_ended(tmp_path):
    """The Task 12 re-review 3, N1: an End refused because a lane's end row cannot be written has
    still ended every lane's parked run -- the others' saying so, the first's without its row -- so
    the refusal says that: the kiosk still open, which lanes' runs have ended and that those animals
    get no more trials in it, and never that nothing was ended nor that the `closed` row failed.
    Sent again, the End closes it."""
    cage, service = _opened(tmp_path)
    ab01, cd02 = _lanes(service, cage, "ab01", "cd02")
    _earn(service, "ab01")
    _earn(service, "cd02")
    _unwritable_end(ab01)

    frame = _step(service, _end(returned=None))

    assert service.kiosk is not None
    said = " ".join(_refused(frame))
    assert "no space left" in said and "still open" in said, said
    assert "nothing was ended" not in said and "closed row" not in said, said
    assert "ab01, cd02 have ended" in said and "no more trials" in said, said
    assert _ends(ab01.session.directory) == []
    (end,) = _ends(cd02.session.directory)
    assert end["stopped_because"] == f"the kiosk session was ended by {BY}"

    _step(service, _end(returned=None))

    assert service.kiosk is None and _kinds(cage.sessions)[-1] == "closed"


def test_a_kiosk_end_refused_before_its_lanes_ended_says_they_run_on(tmp_path):
    """An End refused before it reached the lanes -- a kept `charged` row that cannot be written --
    leaves their runs parked, and says so: the lanes run on."""
    cage, service = _counted_open(tmp_path)
    (ab01,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    real = service.kiosk._charges

    class Unwritable(kiosk._Charges):
        def flush(self, kiosk):
            raise OSError("no space left on the device")

    service.kiosk._charges = Unwritable()

    frame = _step(service, _end(returned=None))

    said = " ".join(_refused(frame))
    assert "still open" in said and "ab01 runs on" in said, said
    assert "have ended" not in said, said
    assert _ends(ab01.session.directory) == []

    service.kiosk._charges = real
    _step(service, _end(returned=None))

    assert service.kiosk is None


def _unwritable(service, kind: str, times: int | None = None) -> list:
    """The kiosk's session log refuses `kind` rows, as a full disk does: `times` of them, or every
    one while the returned switch holds `True` (set it `False` to let them through)."""
    log = service.kiosk.log
    written = log.row
    left = [times]
    failing = [True]

    def row(kind_, at, **fields):
        if kind_ == kind and failing[0] and left[0] != 0:
            if left[0] is not None:
                left[0] -= 1
            raise OSError("no space left on the device")
        return written(kind_, at, **fields)

    log.row = row
    return failing


def test_no_lane_opens_while_a_refused_end_is_pending(tmp_path):
    """Staff are ending the session: once an End is refused, an animal arriving for the first time
    gets no lane and no trials -- a `lane_refused` row and a warning saying the session is being
    ended and to send End again -- and the End sent again closes the kiosk."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(5.0, "cd02")])
    _lanes(service, cage, "ab01")
    failing = _unwritable(service, "closed")
    refused = _refused(_step(service, _end(returned=None)))
    assert refused and service.kiosk is not None, refused

    cage.clock.advance(max(0.0, 6.0 - cage.clock()))
    _step(service)

    assert "cd02" not in service.kiosk.lanes
    (row,) = [row for row in _rows(cage, "lane_refused") if row["animal"] == "cd02"]
    assert "being ended" in row["why"] and "End again" in row["why"], row
    warned = _warnings(service, "cd02")
    assert any("cd02 gets no lane" in w and "being ended" in w for w in warned), warned

    failing[0] = False
    _step(service, _end(returned=None))

    assert service.kiosk is None and _kinds(cage.sessions)[-1] == "closed"


def test_a_lane_opens_as_before_when_no_end_was_asked(tmp_path):
    """The same arrival with no End asked opens cd02's lane: the refusal above is the End's."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(5.0, "cd02")])
    _lanes(service, cage, "ab01")

    cage.clock.advance(max(0.0, 6.0 - cage.clock()))
    _step(service)

    assert "cd02" in service.kiosk.lanes


def test_a_charged_row_kept_by_a_failed_write_is_written_when_the_kiosk_stops(tmp_path):
    """N2: `wlx taskd` stopping with a `charged` row kept by a failed write writes it before its
    `service_stopped` row: the doses given are the water record, and a stop never drops them."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    _unwritable(service, "charged", times=1)
    with pytest.raises(OSError):
        _earn(service, "ab01")
    assert _rows(cage, "charged") == []

    service.shutdown("wlx taskd stopped with the session open")

    kinds = [row["kind"] for row in _log(cage.sessions)]
    assert kinds.count("charged") == 1, kinds
    assert kinds.index("charged") < kinds.index("service_stopped"), kinds


def test_a_charged_row_that_fails_again_at_the_stop_stays_kept_and_is_said(tmp_path, capsys):
    """Its write failing again as the kiosk stops: the row stays kept, `service_stopped` is still
    written, and the error is raised as the stop's other write errors are -- said on stderr by
    `shutdown`, naming what failed."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    held = service.kiosk
    _unwritable(service, "charged")
    with pytest.raises(OSError):
        _earn(service, "ab01")

    service.shutdown("wlx taskd stopped with the session open")

    assert _rows(cage, "charged") == []
    assert held._charges.count > held._charges.written
    assert len(_rows(cage, "service_stopped")) == 1
    said = capsys.readouterr().err
    assert "no space left" in said and held.session_id in said, said
    with pytest.raises(OSError, match="no space left"):
        held.stopped("again", how="test")

# --- Ctrl-C at wlx taskd: the process stopping, never a person ending a lane ----------------------


def _interrupted(service) -> None:
    """Ctrl-C at `wlx taskd`'s terminal, as its loop takes it (`service.run`): `shutdown`, and then
    the process lets go of everything -- the service dropped and collected here, never kept alive."""
    service.shutdown()
    del service
    gc.collect()


def _ends(directory) -> list[dict]:
    path = directory / "runs.jsonl"
    return [row for row in map(json.loads, path.read_text().splitlines()) if row["event"] == "end"]


def _counted_open(tmp_path):
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _counted_plan(tmp_path, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    return cage, service


def test_ctrl_c_between_trials_ends_each_lanes_run_as_the_process_stopping(tmp_path):
    """The Task 12 re-review 2, I4 (a), its probe: Ctrl-C at `wlx taskd` between trials is the
    process stopping, as on a rig (the coordinator's ruling, 2026-12-07). ab01 ran three of Long's
    five; its run's end row says so (`INTERRUPTED`), written by the shutdown, never by the
    collector. Started again, its lane goes on in Long for two, then Next: five in Long in all."""
    cage, service = _counted_open(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    for _ in range(3):
        _earn(service, "ab01")
    directory = lane.session.directory
    del lane
    _interrupted(service)

    (end,) = _ends(directory)
    assert (end["stopped_because"], end["stop_kind"]) == (taskd.INTERRUPTED, "operator")
    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    _play_out(again, "ab01", most=12)

    assert [line["block"] for line in _lines(rebuilt)] == ["Long"] * 5 + ["Next"]
    assert rebuilt.state == kiosk.STOPPED


@pytest.mark.parametrize("kind", ["trials", "fluid"])
def test_ctrl_c_between_trials_keeps_a_staff_stop(tmp_path, kind):
    """I4 (a)'s probe for stops: a stop after four more trials, or after three doses' mL this
    session, set after ab01's first trial; one more runs, and Ctrl-C. Started again, its lane holds
    the stop and ends on it."""
    cage, service = _opened(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _scheduled(service, cage, kind, 4 if kind == "trials" else round(3 * ML, 6))
    _earn(service, "ab01")
    del lane
    _interrupted(service)

    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    _play_out(again, "ab01", most=12)

    assert (len(_lines(rebuilt)), rebuilt.state) == ((5 if kind == "trials" else 3), kiosk.STOPPED)
    assert "scheduled stop" in _rows(cage, "lane_stopped", "ab01")[-1]["why"]
    (carried,) = _carried_schedule(rebuilt)
    assert carried["stop"] == kind


def test_ctrl_c_during_a_trial_ends_the_trial_and_never_stops_the_lane(tmp_path):
    """I4 (b), its probe: Ctrl-C during ab01's fourth trial ends that trial and its run as the
    rig's does (`INTERRUPTED`), and writes no `lane_stopped`: started again, its lane runs, in Long
    for two more of five, then Next, with its staff stop held."""
    cage, service = _counted_open(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    for _ in range(3):
        _earn(service, "ab01")
    _scheduled(service, cage, "trials", 20)

    def pressed(frame):
        raise KeyboardInterrupt

    lane.watch.also = pressed
    with pytest.raises(KeyboardInterrupt):
        _earn(service, "ab01")
    directory = lane.session.directory
    del lane
    _interrupted(service)

    assert not _rows(cage, "lane_stopped", "ab01")
    (end,) = _ends(directory)
    assert end["stopped_because"] == taskd.INTERRUPTED
    again, _ = _restarted(cage)
    (rebuilt,) = _lanes(again, cage, "ab01")
    assert rebuilt.state == kiosk.RUNNING
    _play_out(again, "ab01", most=12)

    assert [line["block"] for line in _lines(rebuilt)] == ["Long"] * 5 + ["Next"]
    (carried,) = _carried_schedule(rebuilt)
    assert carried["stop"] == "trials"


def test_a_run_ends_with_why_it_stopped_or_writes_no_end(tmp_path):
    """An empty `stopped_because` is refused (the coordinator's ruling on I4): a lane's run closed
    with nobody saying why -- here by the collector, the kiosk dropped without its shutdown --
    writes no end row, which reads back as a run stopped with its process."""
    cage, service = _counted_open(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    directory = lane.session.directory
    del lane
    service.kiosk = None
    del service
    gc.collect()

    ends = [row for row in map(json.loads, (directory / "runs.jsonl").read_text().splitlines())
            if row["event"] == "end"]
    assert ends == []


def test_a_run_closed_from_outside_with_no_reason_writes_no_end_and_raises_nothing(tmp_path):
    """Its generator closed from outside with no reason set (`GeneratorExit`, as the collector's or
    a process's close is): no end row -- the record reads as stopped with its process -- and
    nothing raised, since a closer has nothing it could do about it (round 7)."""
    cage, service = _counted_open(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")

    lane.trials.close()

    assert _ends(lane.session.directory) == []


def test_a_kiosk_ended_ends_each_lanes_run_saying_so(tmp_path):
    """Its End ends each lane's run still parked, saying who ended the session
    (`Session.close_run`), so no run of a closed kiosk is left to the collector, which writes none."""
    cage, service = _counted_open(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")

    service.kiosk.end(BY)

    (end,) = _ends(lane.session.directory)
    assert (end["stopped_because"], end["stop_kind"]) == (
        f"the kiosk session was ended by {BY}", "operator")


def test_a_kiosk_ended_leaves_a_stopped_lanes_run_as_it_ended(tmp_path):
    """A lane a staff member stopped keeps why: its run ended then, and the End leaves it."""
    cage, service = _counted_open(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    frame = _step(service, _to("ab01", link.Stop(by=BY)))
    assert not _refused(frame), _refused(frame)

    service.kiosk.end(BY)

    assert lane.session.stopped_because == f"stopped by {BY}"
    (end,) = _ends(lane.session.directory)
    assert end["stopped_because"] == f"stopped by {BY}"


def test_a_lane_whose_kiosk_end_was_refused_stays_stopped_across_a_restart(tmp_path):
    """The reviewer's finding on the pending-End mark (`Kiosk.ending`, memory only): an End refused
    after every lane's end row is written -- its `closed` row cannot be -- has ended ab01's run,
    three of Long's five played, its end row saying the kiosk session was ended. `wlx taskd` then
    stops and starts again, the mark gone with the process. ab01 is seen at the screen again: its
    lane is rebuilt stopped, as the End left it, never reopened at its plan's start stage -- no run
    starts, no trial runs, and its record's stage stays where the End left it."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS],
                      [_cage.arrive(1_000.0, "ab01")])
    _counted_plan(tmp_path, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    (lane,) = _lanes(service, cage, "ab01")
    for _ in range(3):
        _earn(service, "ab01")
    directory = lane.session.directory
    del lane
    _unwritable(service, "closed")
    refused = _refused(_step(service, _end(returned=None)))
    assert refused and service.kiosk is not None, refused
    (end,) = _ends(directory)
    assert end["stopped_because"] == f"the kiosk session was ended by {BY}"
    runs = (directory / "runs.jsonl").read_text()
    lines = (directory / "trials.jsonl").read_text()
    _interrupted(service)

    again, _ = _restarted(cage)
    cage.clock.advance(max(0.0, 1_001.0 - cage.clock()))
    for _ in range(3):
        _step(again)

    rebuilt = again.kiosk.lanes["ab01"]
    assert rebuilt.state == kiosk.STOPPED
    assert (directory / "runs.jsonl").read_text() == runs
    assert (directory / "trials.jsonl").read_text() == lines
    assert [line["block"] for line in _lines(rebuilt)] == ["Long"] * 3
    (opened,) = [row for row in _rows(cage, "lane_opened") if row["animal"] == "ab01"
                 and row["resumed"]]
    assert opened["state"] == kiosk.STOPPED


# --- what a restart reads back whole (the final review: I4, M1, M4) ---------------------------------


def _faces(cage) -> list[str]:
    folder = cage.sessions / FIRST / "kiosk" / "faces"
    return sorted(path.name for path in folder.iterdir())


def _passes_at(service, cage, *seconds: float):
    for second in seconds:
        cage.clock.advance(max(0.0, second - cage.clock()))
        frame = _step(service)
    return frame


def test_unknown_face_pictures_go_on_after_a_restart_and_none_is_written_over(tmp_path):
    """Two unknown faces, a restart, two more, then ab01: each picture is its own file, the ones there
    before untouched, and the counts the page and the bounds use are of all four; nothing is a
    fault, and ab01 gets its lane."""
    script = [step for at in (1.0, 3.0, 5.0, 7.0)
              for step in (_cage.unknown(at), _cage.leave(at + 1.0))]
    cage, service = _opened(tmp_path, script=[*script, _cage.arrive(9.0, "ab01")])
    _passes_at(service, cage, 1.2, 2.2, 3.2, 4.2)
    before = {name: (cage.sessions / FIRST / "kiosk" / "faces" / name).read_bytes()
              for name in _faces(cage)}
    assert len(before) == 2

    again, _ = _restarted(cage)
    assert again.kiosk._frames == 2
    assert again.kiosk._frame_bytes == sum(map(len, before.values()))
    frame = _passes_at(again, cage, 5.2, 6.2, 7.2, 8.2, 9.2)

    rows = _rows(cage, "unknown_face")
    assert [row["frame"] for row in rows] == [f"faces/{name}" for name in _faces(cage)]
    assert len(rows) == 4 and len(set(row["frame"] for row in rows)) == 4
    for name, held in before.items():
        assert (cage.sessions / FIRST / "kiosk" / "faces" / name).read_bytes() == held
    assert frame.kiosk_frame.faces.frames_kept == again.kiosk._frames == 4
    assert _rows(cage, "fault") == [] and "ab01" in again.kiosk.lanes


def test_the_unknown_face_bound_counts_the_pictures_before_a_restart(tmp_path):
    """A bound of two pictures, two kept before the restart: the next unknown face is logged with no
    picture, its row saying why."""
    script = [step for at in (1.0, 3.0, 5.0)
              for step in (_cage.unknown(at), _cage.leave(at + 1.0))]
    cage = _cage.Cage(tmp_path, [_cage.Animal(animal) for animal in ANIMALS], script)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open(kiosk=_block(frames=2)))
    _passes_at(service, cage, 1.2, 2.2, 3.2, 4.2)
    assert len(_faces(cage)) == 2
    again, _ = _restarted(cage)
    _passes_at(again, cage, 5.2, 6.2)
    last = _rows(cage, "unknown_face")[-1]
    assert len(_faces(cage)) == 2 and last["frame"] is None and last["why"]


def test_a_picture_the_log_does_not_hold_is_never_written_over(tmp_path):
    """A picture on disk whose row was never written -- a stop between the two -- keeps its name and
    its bytes; the next takes the number after it."""
    cage, service = _opened(tmp_path, script=[_cage.unknown(1.0), _cage.leave(2.0),
                                              _cage.unknown(3.0), _cage.leave(4.0)])
    _passes_at(service, cage, 1.2, 2.2)
    folder = cage.sessions / FIRST / "kiosk" / "faces"
    (only,) = _faces(cage)
    stray = folder / only.replace("0001", "0002")
    stray.write_bytes(b"kept")
    _passes_at(service, cage, 3.2, 4.2)
    assert stray.read_bytes() == b"kept"
    assert _rows(cage, "unknown_face")[-1]["frame"] == f"faces/{only.replace('0001', '0003')}"


def _damaged(cage, kind: str, dose: int) -> int:
    """The log's `kind` row of `dose` cut to its first 40 characters; the number of its line."""
    path = cage.sessions / FIRST / "kiosk" / "session.jsonl"
    lines = path.read_text().splitlines()
    (at,) = [i for i, line in enumerate(lines)
             if (row := json.loads(line))["kind"] == kind and row["dose"] == dose]
    lines[at] = lines[at][:40]
    path.write_text("\n".join(lines) + "\n")
    return at + 1


def _unrecorded(cage, dose: int) -> None:
    """`dose`'s line taken out of `dose_intents.jsonl`, as for a dose given before the file was."""
    path = cage.sessions / FIRST / "kiosk" / "dose_intents.jsonl"
    lines = [line for line in path.read_text().splitlines() if json.loads(line)["dose"] != dose]
    path.write_text("".join(line + "\n" for line in lines))


@pytest.mark.parametrize("unreadable", ["cut", "no figure"])
def test_a_damaged_dose_is_skipped_warned_about_by_its_line_and_never_counted(tmp_path, unreadable):
    """ab01 drank two doses; the first one's `charged` row is damaged -- cut short, or its volume not
    a number -- and no line of `dose_intents.jsonl` holds it. The kiosk restarts and runs, not held;
    the dose is named with its line on the console and counted nowhere -- not its ledger, its page,
    nor `GET /sessions`; the next dose has a number of its own; and the kiosk ends."""
    from wl_xcon import listing

    cage, service = _opened(tmp_path, {1: "ab01", 2: "ab01"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _earn(service, "ab01")
    _step(service)
    _unrecorded(cage, 1)
    if unreadable == "cut":
        line = _damaged(cage, "charged", 1)
    else:
        path = cage.sessions / FIRST / "kiosk" / "session.jsonl"
        rows = [json.loads(text) for text in path.read_text().splitlines()]
        (line,) = [i + 1 for i, row in enumerate(rows)
                   if row["kind"] == "charged" and row["dose"] == 1]
        rows[line - 1]["ml"] = "a lot"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    again, frame = _restarted(cage)

    assert again.kiosk.held is None
    said = " ".join(control.said for control in frame.controls)
    assert "dose 1" in said and f"line {line}" in said
    assert "counted in no animal's water" in said
    assert again.kiosk.ledger.day("ab01", "2027-01-14").received_seen_ml == pytest.approx(ML)
    (row,) = [row for row in _step(again).kiosk_frame.lanes if row.animal == "ab01"]
    assert row.received_seen_ml == pytest.approx(ML)
    _lanes(again, cage, "ab01")
    _earn(again, "ab01")
    held = [json.loads(text) for text in (cage.sessions / FIRST / "kiosk" / "session.jsonl"
                                          ).read_text().splitlines()[line:]]
    assert [row["dose"] for row in held if row["kind"] == "charged"] == [2, 3]
    _step(again, _end(returned=None))
    assert again.kiosk is None
    (subject,) = [subject for subject in listing.Listing(cage.sessions).entry(FIRST)["subjects"]
                  if subject["subject"] == "ab01"]
    assert sum(mark["ml"] for mark in subject["received"].values()) == pytest.approx(2 * ML)


@pytest.mark.parametrize("damage", ["cut", "no figure", "no charged row"])
def test_a_dose_the_log_names_only_where_it_is_damaged_is_counted_from_its_record_as_uncertain(
        tmp_path, damage):
    """**A dose is accounted for only by a `charged` row that can be read** (the write-first review,
    M1). ab01 drank two doses; the second one's `charged` row is cut short, has no figure, or is
    gone with its `attributed` row left. `dose_intents.jsonl` holds it, so the restart counts it
    from there as uncertain: toward every limit the kiosk keeps -- the ledger's charge, what ab01
    earned, the pump's commanded water -- and never as received, on the page, in the listing or in
    the restart's own rows. Who drank it is the log's `attributed` row, written once. Restarted
    again, nothing changes."""
    from wl_xcon import listing

    cage, service = _opened(tmp_path, {1: "ab01", 2: "ab01"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _earn(service, "ab01")
    _step(service)
    path = cage.sessions / FIRST / "kiosk" / "session.jsonl"
    if damage == "cut":
        _damaged(cage, "charged", 2)
        # A line cut short is no row; the dose is named by its `attributed` row's line.
        (line,) = [i + 1 for i, text in enumerate(path.read_text().splitlines())
                   if '"kind": "attributed"' in text and '"dose": 2,' in text]
    else:
        rows = [json.loads(text) for text in path.read_text().splitlines()]
        (line,) = [i + 1 for i, row in enumerate(rows)
                   if row["kind"] == "charged" and row["dose"] == 2]
        if damage == "no figure":
            rows[line - 1]["ml"] = "a lot"
        else:
            del rows[line - 1]
            (line,) = [i + 1 for i, row in enumerate(rows)
                       if row["kind"] == "attributed" and row["dose"] == 2]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    for restart in range(2):
        again, frame = _restarted(cage)
        kept = again.kiosk
        assert kept.held is None
        said = " ".join(control.said for control in frame.controls)
        assert "counted in no animal's water" not in said
        # Said where its record charged it; after that, the restart's own `charged` row does.
        assert (f"dose 2: line {line}" in said) is (restart == 0 or damage == "no figure")
        assert ("as uncertain: toward every limit, and never as received" in said) is (restart == 0)
        # Every limit counts it.
        assert kept.ledger.charged_ml() == pytest.approx(2 * ML)
        assert kept._earned_before["ab01"] == pytest.approx(2 * ML)
        assert sum(kept._commanded.values()) == pytest.approx(2 * ML)
        assert 2 in kept._uncertain and 2 in kept._undelivered
        # No reader counts it received.
        day = kept.ledger.day("ab01", "2027-01-14")
        assert day.earned_ml == pytest.approx(2 * ML)
        assert day.received_seen_ml + day.received_credited_ml == pytest.approx(ML)
        assert day.pump_raised_ml == pytest.approx(ML)
        (row,) = [row for row in _step(again).kiosk_frame.lanes if row.animal == "ab01"]
        assert row.received_seen_ml + row.received_credited_ml == pytest.approx(ML)
        assert row.uncertain_ml == pytest.approx(ML)
        (subject,) = [subject for subject in listing.Listing(cage.sessions).entry(FIRST)["subjects"]
                      if subject["subject"] == "ab01"]
        assert sum(mark["ml"] for mark in subject["received"].values()) == pytest.approx(ML)
        assert subject["uncertain"] == {"ml": ML, "doses": 1}
        log = [json.loads(text) for text in path.read_text().splitlines()
               if text.startswith("{") and text.endswith("}")]
        charged = [row for row in log if row["kind"] == "charged" and row["dose"] == 2
                   and isinstance(row.get("ml"), float)]
        assert [(row["uncertain"], row["pump_raised"]) for row in charged] == [(True, True)]
        assert len([row for row in log if row["kind"] == "attributed" and row["dose"] == 2]) == 1
        restarted = [row for row in log if row["kind"] == "restarted"]
        assert restarted[0]["uncertain"] == [{"dose": 2, "earned_by": "ab01", "ml": ML}]
        assert all("uncertain" not in row for row in restarted[1:])
        again.shutdown()


def test_a_damaged_doses_number_is_never_given_again(tmp_path):
    """The session's only dose, its `charged` row damaged: the next dose is the second, after the
    restart's own `charged` row of the first, counted from `dose_intents.jsonl` as uncertain."""
    cage, service = _opened(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _step(service)
    line = _damaged(cage, "charged", 1)
    again, _ = _restarted(cage)
    _lanes(again, cage, "ab01")
    _earn(again, "ab01")
    held = (cage.sessions / FIRST / "kiosk" / "session.jsonl").read_text().splitlines()[line:]
    charged = [row for row in map(json.loads, held) if row["kind"] == "charged"]
    assert [(row["dose"], row.get("uncertain")) for row in charged] == [(1, True), (2, None)]


def test_a_dose_with_only_who_drank_it_damaged_is_credited_to_its_earner(tmp_path):
    """The `attributed` row of ab01's dose is damaged: the dose was given, so it is kept, credited to
    the animal that earned it as one nobody was seen to drink, and the console says so."""
    cage, service = _opened(tmp_path, {1: "cd02"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _step(service)
    line = _damaged(cage, "attributed", 1)
    again, frame = _restarted(cage)
    said = " ".join(control.said for control in frame.controls)
    assert f"line {line}" in said and "counted in no animal's water" not in said
    day = again.kiosk.ledger.day("ab01", "2027-01-14")
    assert again.kiosk.held is None and again.kiosk.ledger.pending() == ()
    assert day.received_credited_ml == pytest.approx(ML)
    assert again.kiosk.ledger.day("cd02", "2027-01-14").received_seen_ml == 0.0


def test_a_pause_open_at_a_restart_keeps_when_it_began(tmp_path):
    """The pump stalls and the kiosk pauses; `wlx taskd` starts again with it stalled still: the page's
    and `/health`'s *paused since* is the pause's first instant, not missing, not the restart's."""
    cage, service = _opened(tmp_path, {})
    cage.pump.fault = lambda: "stalled"
    before = _passes_at(service, cage, 1.0, 2.0).kiosk_frame
    assert before.paused_for is not None and before.paused_since is not None
    again, _ = _restarted(cage)
    after = _passes_at(again, cage, 30.0, 31.0).kiosk_frame
    assert after.paused_for is not None
    assert after.paused_since == before.paused_since == _rows(cage, "fault")[0]["at"]


def test_a_lane_rebuilt_stopped_ends_with_its_kiosk_and_nothing_is_said_of_its_run(tmp_path):
    """**`kiosk._no_run`**, a stopped lane's run, ended before it starts: ab01's lane, stopped before
    the restart and rebuilt stopped as ab01 returns, has no run parked, and the End ends the kiosk
    with no word of a run the card refused to end."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _step(service, _to("ab01", link.Stop(by=BY)))

    again, _ = _restarted(cage)
    (ab01,) = _lanes(again, cage, "ab01")
    assert ab01.state == kiosk.STOPPED and again.kiosk.parked() == []
    _step(again, _end(returned=None))

    assert again.kiosk is None
    assert [row["kind"] for row in _rows(cage, "closed")] == ["closed"]
    assert _warnings(again, "end words") == []


def _card_refuses_end_words(lane, cause: str) -> None:
    """`lane`'s session cannot close its run: the card refuses its end words with a fault that is not
    an `OSError` (a disk's refusal is the keeper's to carry; this is the other kind)."""
    def refused(*args, **kwargs):
        raise RuntimeError(cause)

    lane.session.close_run = refused


def test_a_kiosk_ended_says_which_animals_run_the_card_refused_to_end(tmp_path):
    """**`kiosk._ends_unsent`**, on the End: ab01's run is ended and the card refuses its end words.
    The warning names the animal, the session and the cause, and the End goes on to close."""
    cage, service = _opened(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _card_refuses_end_words(lane, "the card is full of itself")
    session_id = service.kiosk.session_id

    _step(service, _end(returned=None))

    (said,) = [line for line in _warnings(service, "ab01") if "end words" in line]
    assert said.startswith(f"ab01's run in kiosk session {session_id} ended, but the card refused")
    assert "the card is full of itself" in said
    assert service.kiosk is None and _kinds(cage.sessions)[-1] == "closed"


def test_a_stop_says_which_animals_run_the_card_refused_to_end(tmp_path):
    """**`kiosk._ends_unsent`**, on a stop (Ctrl-C): the same warning, the stop going on."""
    cage, service = _opened(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _card_refuses_end_words(lane, "the card is full of itself")
    session_id = service.kiosk.session_id

    service.shutdown()

    (said,) = [line for line in _warnings(service, "ab01") if "end words" in line]
    assert said.startswith(f"ab01's run in kiosk session {session_id} ended, but the card refused")
    assert "the card is full of itself" in said


def test_a_stopped_lanes_run_is_a_generator_already_ended():
    """**`kiosk._no_run`**: a generator, closed before it starts, so a lane rebuilt stopped has no
    run to park and nothing to end (`_never`, the generator it closes, is one too)."""
    import inspect

    assert inspect.isgeneratorfunction(kiosk._never)
    run = kiosk._no_run()
    assert inspect.isgenerator(run) and inspect.getgeneratorstate(run) == inspect.GEN_CLOSED
