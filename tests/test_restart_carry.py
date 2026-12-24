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
from wl_xcon.link import BackBlock, CancelScheduledStop, NextBlock, ResumeSession, ScheduleStop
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


def _again(folders, service, played: int, *, killed: bool = True, commands=None):
    """`service`'s next run plays `played` trials and its process stops before the next, by Ctrl-C
    or, `killed`, with no end row; then a further service over the same root resumes the session."""
    _plays(service, ["right"] * played, commands or {}, dies_at=played)
    with pytest.raises(KeyboardInterrupt):
        _step(service, _start())
    path = _xcon(folders) / "runs.jsonl"
    rows = _jsonl(path)
    assert (rows[-1]["event"], rows[-1]["stopped_because"]) == (
        "end", "interrupted at the terminal")
    if killed:
        path.write_text("".join(json.dumps(row) + "\n" for row in rows[:-1]))
    resumed = _service(folders)
    _step(resumed)
    frame = _step(resumed, ResumeSession(by=JAKE, session_id="2027-01-14_01"))
    assert frame.phase == "between_runs"
    return resumed


@pytest.mark.parametrize("killed", [False, True], ids=["interrupted", "killed"])
@pytest.mark.parametrize("first, between", [(3, [0]), (3, [1]), (2, [1, 1]), (1, [0, 2])],
                         ids=["probe-none-between", "probe-one-between", "three-in-a-row",
                              "three-one-empty"])
def test_a_plans_block_count_carries_through_restarts_in_a_row(tmp_path, first, between, killed):
    """The Task 12 re-review, I3 (its probe, on a rig): the count goes on through any number of
    restarts, not one. Stage Long is five trials; `first` ran before the first stop, and each
    resumed run `between` more -- none, too -- before the next. The last resumed run goes on in Long
    for what is left of five, then Next: five in Long in all."""
    stages = [_stage("Long", set_size=1, extra=", trials=5"), _stage("Next", set_size=1)]
    folders, service = _stranded_in(tmp_path, stages, ["right"] * first, {}, killed=killed,
                                    order="ByCriterion()")
    for played in between:
        service = _again(folders, service, played, killed=killed)
    left = 5 - first - sum(between)
    _plays(service, ["right"] * (left + 2))

    _step(service, _start())

    runs = range(len(between) + 2)
    assert [line["block"] for run in runs for line in _run_lines(folders, run)] == (
        ["Long"] * 5 + ["Next"] * 2)
    assert [line["block"] for line in _run_lines(folders, runs[-1])] == ["Long"] * left + ["Next"] * 2


TWO_STAGES = [_stage("Long", set_size=1, extra=", trials=5"), _stage("Next", set_size=1)]


def _two_crashes(tmp_path, between):
    """Stage Long of five trials: two Long trials and the process stops (killed); `between(folders)`
    changes what it will; the resumed session's run, started at Long by name, plays one Long trial
    and stops again; and a third service resumes it. The record's last run is the one of one."""
    folders, second = _stranded_in(tmp_path, TWO_STAGES, ["right"] * 2, {}, killed=True,
                                   order="ByCriterion()")
    between(folders)
    _plays(second, ["right"], {}, dies_at=1)
    with pytest.raises(KeyboardInterrupt):
        _step(second, _start(start_block="Long"))
    path = _xcon(folders) / "runs.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in _jsonl(path)[:-1]))
    third = _service(folders)
    _step(third)
    _step(third, ResumeSession(by=JAKE, session_id="2027-01-14_01"))
    _plays(third, ["right"] * 6)
    _step(third, _start())
    return folders


def test_a_block_count_walks_back_only_through_runs_gone_on_from_by_content(tmp_path):
    """The walk back (`taskd._stage_carry`) stops at a run of a task since changed: the task file is
    edited while the process is down the first time, so the run after it, started at Long, counts
    Long afresh -- and the next, gone on from it, carries its one trial alone: four more Long."""
    def edited(folders):
        task = folders[1] / "search.py"
        task.write_text(task.read_text().replace(
            "], order=ByCriterion()", ", " + _stage("Last", set_size=1) + "], order=ByCriterion()",
            1))

    folders = _two_crashes(tmp_path, edited)

    assert [line["block"] for line in _run_lines(folders, 2)] == ["Long"] * 4 + ["Next", "Last"]


def test_a_block_count_walks_back_only_through_runs_gone_on_from_by_the_stage(tmp_path):
    """Nor past a run that did not go on: the first stopped run's record is torn, so the run after
    it starts at its plan's first block, Long, afresh (its start naming no block), and the next,
    gone on from it, carries its one trial alone: four more Long."""
    def torn(folders):
        path = _xcon(folders) / "trials.jsonl"
        lines = _jsonl(path)
        del lines[0]["index"]
        path.write_text("".join(json.dumps(line) + "\n" for line in lines))

    folders, second = _stranded_in(tmp_path, TWO_STAGES, ["right"] * 2, {}, killed=True,
                                   order="ByCriterion()")
    torn(folders)
    # Read back again, torn: a further service resumes it before any run.
    second = _service(folders)
    _step(second)
    _step(second, ResumeSession(by=JAKE, session_id="2027-01-14_01"))
    again = _again(folders, second, 1)
    _plays(again, ["right"] * 6)
    _step(again, _start())

    assert _jsonl(_xcon(folders) / "runs.jsonl")[1]["start_block"] is None
    assert [line["block"] for line in _run_lines(folders, 2)] == ["Long"] * 4 + ["Next", "Next"]


def test_a_block_count_walks_back_only_through_runs_stopped_with_their_process(tmp_path):
    """Nor past a run a person ended: two Long trials and a person's Stop; the next run, started at
    Long by name, plays one and the process stops. The run that goes on carries that one alone."""
    folders = _folders(tmp_path, TWO_STAGES, "ByCriterion()")
    first = _service(folders)
    _step(first, _open())
    _plays(first, ["right"] * 2)
    _step(first, _start())
    _plays(first, ["right"], {}, dies_at=1)
    with pytest.raises(KeyboardInterrupt):
        _step(first, _start(start_block="Long"))
    path = _xcon(folders) / "runs.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in _jsonl(path)[:-1]))
    second = _service(folders)
    _step(second)
    _step(second, ResumeSession(by=JAKE, session_id="2027-01-14_01"))
    _plays(second, ["right"] * 6)

    _step(second, _start())

    assert [line["block"] for line in _run_lines(folders, 2)] == ["Long"] * 4 + ["Next", "Next"]


def test_a_block_count_walks_back_no_further_than_the_stages_entry(tmp_path):
    """Nor past where the stage was entered again: two Long trials and the process stops; the run
    that goes on plays one Long, is moved on to Next for one, back to Long for one, and stops. Long
    entered again counts from there, so the run that goes on next carries one: four more Long."""
    folders, second = _stranded_in(tmp_path, TWO_STAGES, ["right"] * 2, {}, killed=True,
                                   order="ByCriterion()")
    again = _again(folders, second, 3,
                   commands={0: [NextBlock(by=JAKE)], 1: [BackBlock(by=JAKE)]})
    _plays(again, ["right"] * 6)

    _step(again, _start())

    assert [line["block"] for line in _run_lines(folders, 1)] == ["Long", "Next", "Long"]
    assert [line["block"] for line in _run_lines(folders, 2)] == ["Long"] * 4 + ["Next", "Next"]


def test_a_staff_stop_after_trials_carries_through_restarts_in_a_row(tmp_path):
    """The Task 12 re-review, I3's question for stops: a stop after five more trials, set at the
    boundary after trial 0; two ran after it, the process stopped, the resumed run played one and
    none, stopping each time. The last resumed run holds the two left, and ends on them."""
    folders, service = _stranded_in(
        tmp_path, LONG_STAGE, ["right"] * 3,
        {0: [ScheduleStop(kind="trials", value=5, by=JAKE)]}, killed=True)
    service = _again(folders, service, 1)
    service = _again(folders, service, 0)
    _plays(service, ["right"] * 10)

    _step(service, _start())

    assert len(_run_lines(folders, 3)) == 2
    assert _end_row(folders, 3)["stopped_because"].startswith("scheduled stop")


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


# --- a rerun of the dots in the middle of a block (the eye-calibration block's plan, Task 11) ----


def _interlude(number: int) -> dict:
    """A rerun's trial's line, as `record.trial` writes it: index -1, no block (Call 9)."""
    return {"index": -1, "block": None, "condition": None, "outcome": "correct",
            "trial_number": number, "interlude": "eye_calibration", "fluid_ml": 0.075}


def test_a_reruns_trials_neither_end_a_blocks_count_nor_add_to_it():
    """`_stage_lines` and `_stage_carry` pass over an interlude's lines: 12 of Long, a rerun of 19,
    5 more of Long carries 17; and the walk back goes on through a run whose every trial of its
    own was in the stage, a rerun among them."""
    own = [{"index": index, "block": "Long", "outcome": "correct"} for index in range(17)]
    lines = own[:12] + [_interlude(13 + n) for n in range(19)] + own[12:]
    assert taskd._stage_lines(lines, "Long") == own
    start = {"plan": "day", "versions": {"task": "t"}, "start_block": "Long"}
    first = LastRun("s", 0, {**start, "start_block": None}, None, tuple(lines), (), ())
    second = LastRun("s", 1, start, None, tuple(own[:3] + [_interlude(60)]), (), (),
                     before=first)
    assert len(taskd._stage_carry(second, "Long")) == 20


def test_a_reruns_trials_are_not_counted_toward_a_stop_after_trials():
    """`_stop_left`: a rerun's 19 trials, index -1, are no trials of the run its stop counts."""
    schedule = {"kind": "schedule", "stop": "trials", "target": 40.0, "said": "after trial 40",
                "by": {"kind": "box", "name": "jake"}, "trial_index": 0}
    own = [{"index": index, "outcome": "correct"} for index in range(12)]
    lines = own + [_interlude(13 + n) for n in range(19)]
    kind, target, _, _ = taskd._stop_left(LastRun("s", 0, {}, None, tuple(lines), (),
                                                  (schedule,)))
    assert (kind, target) == ("trials", 28.0)
