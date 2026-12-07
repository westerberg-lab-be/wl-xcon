"""**What a restart carries into the run that goes on** (the PI's answers of 2026-12-07, asked in
the UI, on the kiosk plan's Task 12), on a rig: a plan's block count, and a staff member's scheduled
stop -- after a number of trials, at a clock time, or after mL this session. A rig's run stopped
with its process (Ctrl-C at `wlx taskd`, or killed, its record holding no end) is resumed by a
second service over the same root, and its next run goes on (`taskd.Session.trials`). The kiosk's
lanes carry the same, in `tests/test_kiosk_restart.py`."""

from __future__ import annotations

import json
import time

import pytest

import _sessions
from test_start_block import (
    JAKE, _folders, _jsonl, _open, _plays, _run_lines, _service, _stage, _start, _step,
    _stranded_in, _xcon,
)
from wl_xcon import taskd
from wl_xcon.link import CancelScheduledStop, ResumeSession, ScheduleStop
from wl_xcon.resume import LastRun

#: One stage, Alone, of fifty trials: long enough that only a stop ends it.
LONG_STAGE = [_stage("Alone", set_size=1, target=50)]


def _end_row(folders, run: int) -> dict:
    (end,) = [row for row in _jsonl(_xcon(folders) / "runs.jsonl")
              if row["event"] == "end" and row["run"] == run]
    return end


@pytest.mark.parametrize("killed", [False, True], ids=["interrupted", "killed"])
@pytest.mark.parametrize("long", [_stage("Long", set_size=1, extra=", trials=5"),
                                  _stage("Long", set_size=1, target=5)],
                         ids=["number-of-trials", "target"])
def test_a_plans_block_count_carries_into_the_resumed_run(tmp_path, killed, long):
    """The PI: "40 trials done before the crash leaves 60 after". Stage Long is five trials -- its
    number of trials, or its condition's target; three ran when the process stopped. The resumed
    session's next run goes on in Long for two, then Next: five in Long in all."""
    stages = [long, _stage("Next", set_size=1)]
    folders, second = _stranded_in(tmp_path, stages, ["right"] * 3, {}, killed=killed,
                                   order="ByCriterion()")
    _plays(second, ["right"] * 4)

    _step(second, _start())

    assert [line["block"] for line in _run_lines(folders, 0)] == ["Long"] * 3
    assert [line["block"] for line in _run_lines(folders, 1)] == ["Long"] * 2 + ["Next"] * 2
    assert not [control for control in second.link.published[-1].controls
                if "afresh" in control.said], "the same task: nothing dropped, nothing said"


@pytest.mark.parametrize("killed", [False, True], ids=["interrupted", "killed"])
def test_a_staff_stop_after_trials_carries_into_the_resumed_run(tmp_path, killed):
    """A stop after five more trials, set at the boundary after trial 0; trials 1 and 2 ran, and the
    process stopped. The resumed run holds it again, three trials left, and ends on it."""
    folders, second = _stranded_in(
        tmp_path, LONG_STAGE, ["right"] * 3,
        {0: [ScheduleStop(kind="trials", value=5, by=JAKE)]}, killed=killed)
    _plays(second, ["right"] * 10)

    _step(second, _start())

    assert len(_run_lines(folders, 1)) == 3
    end = _end_row(folders, 1)
    assert (end["stop_kind"], end["stopped_because"].startswith("scheduled stop (after trial 3")) \
        == ("operator", True)
    (carried,) = [row for row in _jsonl(_xcon(folders) / "controls.jsonl")
                  if row["kind"] == "schedule" and row["run"] == 1]
    assert (carried["stop"], carried["target"], carried["carried"]) == ("trials", 3.0, True)


def test_a_staff_stop_cancelled_before_the_restart_is_not_carried(tmp_path):
    """A stop a person cancelled before the process stopped holds nothing after it."""
    folders, second = _stranded_in(
        tmp_path, LONG_STAGE, ["right"] * 3,
        {0: [ScheduleStop(kind="trials", value=5, by=JAKE)],
         1: [CancelScheduledStop(by=JAKE)]}, killed=True)
    _plays(second, ["right"] * 6)

    _step(second, _start())

    assert len(_run_lines(folders, 1)) == 6
    assert _end_row(folders, 1)["stop_kind"] == "operator"
    assert "scheduled" not in _end_row(folders, 1)["stopped_because"]


def test_a_staff_stop_at_a_clock_time_passed_while_down_ends_the_resumed_run_at_once(tmp_path):
    """A stop at a clock time an hour ahead; the process stops, and the session is resumed two hours
    later. Its next run holds the stop again, already due: it ends before its first trial."""
    at = time.strftime("%H:%M", time.localtime(_sessions.WALL + 3600))
    folders, second = _stranded_in(
        tmp_path, LONG_STAGE, ["right"] * 2,
        {0: [ScheduleStop(kind="clock", value=at, by=JAKE)]}, killed=True)
    second.wall_clock.at += 7200.0
    _plays(second, ["right"] * 4)

    _step(second, _start())

    assert _run_lines(folders, 1) == []
    assert _end_row(folders, 1)["stopped_because"].startswith(f"scheduled stop (at {at}")


def test_a_stop_left_reads_only_the_last_standing_schedule():
    """`taskd._stop_left` by its rows: the last `schedule` stands unless a `cancel` or its falling
    due came after; a count of trials is what is left of it, counted from the trial it was set
    before, `animal_changed` taken off (trials 2 and 4 of 2 to 4 count; 7 - 2 - 2 = 3)."""
    def last(controls, lines=()):
        return LastRun("s", 0, {}, None, tuple(lines), (), tuple(controls))

    by = {"kind": "box", "name": "jake"}
    schedule = {"kind": "schedule", "stop": "trials", "target": 7.0, "said": "after trial 7",
                "by": by, "trial_index": 2}
    lines = [{"index": index, "outcome": outcome} for index, outcome in
             enumerate(["correct", "animal_changed", "correct", "animal_changed", "correct"])]
    assert taskd._stop_left(last([schedule, {"kind": "cancel"}])) is None
    assert taskd._stop_left(last([schedule, {"kind": "scheduled_stop"}])) is None
    kind, target, _, _ = taskd._stop_left(last([schedule], lines))
    assert (kind, target) == ("trials", 3.0)
    fluid = {**schedule, "stop": "fluid", "target": 0.4, "said": "after 0.4 mL this session"}
    assert taskd._stop_left(last([fluid], lines))[:2] == ("fluid", 0.4)


def test_a_staff_stop_standing_when_a_person_stopped_the_run_is_not_carried(tmp_path):
    """Only a run that stopped with its process carries its stop: one a person stopped had ended,
    and a stop it held ended with it, as a run's always has."""
    folders = _folders(tmp_path, LONG_STAGE)
    first = _service(folders)
    _step(first, _open())
    _plays(first, ["right"] * 2, {0: [ScheduleStop(kind="trials", value=5, by=JAKE)]})
    _step(first, _start())
    assert _end_row(folders, 0)["stop_kind"] == "operator"
    second = _service(folders)
    _step(second, ResumeSession(by=JAKE, session_id="2027-01-14_01"))
    _plays(second, ["right"] * 6)

    _step(second, _start())

    assert len(_run_lines(folders, 1)) == 6
    assert [row for row in _jsonl(_xcon(folders) / "controls.jsonl")
            if row["kind"] == "schedule" and row["run"] == 1] == []


def test_a_task_file_edited_while_down_starts_the_rigs_run_afresh_and_says_why(tmp_path):
    """The PI, 2026-12-07 (the lab's warnings with an explanation): as for a kiosk lane, a rig's
    resumed run whose task file changed while `wlx taskd` was down starts its plan afresh -- Long's
    five trials from none, after the three before -- its scheduled stop still held, and the console
    says so, naming the task and why, and what still holds."""
    stages = [_stage("Long", set_size=1, extra=", trials=5"), _stage("Next", set_size=1)]
    folders, second = _stranded_in(
        tmp_path, stages, ["right"] * 3, {0: [ScheduleStop(kind="trials", value=40, by=JAKE)]},
        killed=True, order="ByCriterion()")
    task = folders[1] / "search.py"
    # Edited while the process was down: a third stage, so the plan is another.
    task.write_text(task.read_text().replace(
        "], order=ByCriterion()", ", " + _stage("Last", set_size=1) + "], order=ByCriterion()", 1))
    _plays(second, ["right"] * 7)

    _step(second, _start())

    assert [line["block"] for line in _run_lines(folders, 1)] == ["Long"] * 5 + ["Next", "Last"]
    said = [control.said for control in second.link.published[-1].controls
            if control.kind == "warning" and "afresh" in control.said]
    assert len(said) == 1, said
    assert ("'search.py' changed while wlx taskd was down" in said[0]
            and "scheduled stop" in said[0] and "fluid" in said[0])
    (carried,) = [row for row in _jsonl(_xcon(folders) / "controls.jsonl")
                  if row["kind"] == "schedule" and row["run"] == 1]
    assert carried["carried"] is True
