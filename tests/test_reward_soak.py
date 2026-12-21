"""**A long session with every rule in play, killed mid-run and resumed** (XC-451; the reward
structure plan's Task 13 and its Review Focus 3; its design's §6 and §13, approved by the PI
2026-12-19).

A `wlx taskd` run whose process is killed (its record holding no end row for the run) is resumed
by a second service over the same root, and its next run goes on from the stopped one
(`taskd.Session._going_on`). **The rules go on with it**: the run that goes on draws its chances as
the stopped run would have -- seeded by that run's seed and number and the trial's number (the
plan's Call 4) -- its streak and paid counts are rebuilt from the stopped run's lines
(`rewardrules.Tally.rebuild`), and its run clock and the last paid timed pick are where the stopped
run's last line left them, so a timed schedule neither picks early nor late. **So the sizes paid
after the resume are the ones an unbroken run pays**, trial by trial, and the day's fluid is the
same: the sum of every line's `fluid_ml`, which is the sum of its `rewards[].ml`.

Test the path, not the piece: the same scripted animal plays the same session twice, once unbroken
and once killed and resumed, on the simulators. Engine test material, run only in the simulator.
"""

from __future__ import annotations

import json
import math

import pytest

from test_reward_console import _declaring, _opened
from test_start_block import JAKE, UNKNOWN, _jsonl, _plays, _service, _start, _step, _xcon
from wl_xcon.link import ResumeSession

#: The run clock a timed schedule picks at, in seconds: about every fourth trial of this task's,
#: whose trials here run a little over a second each.
EVERY_S = 4.0
#: Every rule, in order: the first stage's places 3 and 13 the listed size; the timed schedule the
#: timed size; every third paid trial the fifth size (a count the kill leaves at no multiple of
#: three, so a resume that lost it would pay it on other trials); one in four the jackpot; three
#: paid in a row the streak size; and the condition of the second stage the small size.
RULES = (
    "Rewards('animal', (Size('reward_correct'), Size('reward_small'), Size('reward_listed'), "
    "Size('jackpot'), Size('reward_streak'), Size('reward_fifth'), Size('reward_timed')), "
    "'reward_correct', ("
    "BySchedule('listed', 'reward_listed', trials={'Long': (3, 13)}), "
    f"BySchedule('timed', 'reward_timed', every_s={EVERY_S}), "
    "BySchedule('third', 'reward_fifth', every=3), "
    "ByChance('lucky', 'jackpot', 4), "
    "ByStreak('hot', 'reward_streak', 3), "
    "ByCondition('second', {'n': 'reward_small'})))")
#: Twenty trials of `Long`, then eight of `Next`, whose one condition is `n`.
STAGES = [
    "Block(\"Long\", [Condition(\"c\", {'set_size': 1}, target=1)], counting=EVERY_TRIAL, trials=20)",
    "Block(\"Next\", [Condition(\"n\", {'set_size': 1}, target=1)], counting=EVERY_TRIAL, trials=8)",
]
#: What the animal does, trial by trial: right, with wrong answers that break a streak.
SCRIPT = (["right"] * 3 + ["wrong"] + ["right"] * 4 + ["wrong"] + ["right"] * 2 + ["wrong"]
          + ["right"] * 6 + ["wrong"] + ["right"] * 2 + ["right", "wrong"] + ["right"] * 5)
#: The trials played before the kill: the process stops as the next is built.
KILLED_AT = 10


def _paid(folders) -> dict[int, tuple]:
    """Each trial's outcome, and each reward it paid: its size, why and mL, by trial number."""
    return {line["trial_number"]: (line["outcome"], tuple(
        (entry["size"], entry["why"], entry["ml"]) for entry in line["rewards"]))
        for line in _jsonl(_xcon(folders) / "trials.jsonl")}


def _unbroken(tmp_path):
    folders = _declaring(tmp_path / "unbroken", RULES, STAGES)
    service = _opened(folders)
    _plays(service, SCRIPT)
    _step(service, _start(acknowledged=(*UNKNOWN,)))
    return folders, service


def _killed_and_resumed(tmp_path):
    folders = _declaring(tmp_path / "killed", RULES, STAGES)
    first = _opened(folders)
    _plays(first, SCRIPT[:KILLED_AT], dies_at=KILLED_AT)
    with pytest.raises(KeyboardInterrupt):
        _step(first, _start(acknowledged=(*UNKNOWN,)))
    runs = _xcon(folders) / "runs.jsonl"
    rows = _jsonl(runs)
    assert (rows[-1]["event"], rows[-1]["stopped_because"]) == ("end", "interrupted at the terminal")
    # Killed: its record holds no end for the run.
    runs.write_text("".join(json.dumps(row) + "\n" for row in rows[:-1]))
    second = _service(folders)
    _step(second)
    assert _step(second, ResumeSession(by=JAKE, session_id="2027-01-14_01")).phase == (
        "between_runs")
    _plays(second, SCRIPT[KILLED_AT:])
    _step(second, _start(acknowledged=(*UNKNOWN,)))
    return folders, second


def test_a_resume_rebuilds_the_picks_the_counts_and_the_days_fluid(tmp_path):
    """Review Focus 3. Killed after trial 10 of 28 and resumed, the session pays, trial by trial,
    what the unbroken session pays -- the same size, why and mL on every line after the kill, with
    every rule's pick among them (a condition, a chance, a streak, every third paid trial, a timed
    schedule and a block's list) -- and its day's fluid is the unbroken one's: the session's
    commanded mL, the sum of every line's `fluid_ml` and the sum of every reward's `ml`. The run
    that went on says on its start row what its rules carried, and every line carries the run
    clock its timed schedule reads (`run_s`), the same in both."""
    whole, unbroken = _unbroken(tmp_path)
    broken, resumed = _killed_and_resumed(tmp_path)

    expected, got = _paid(whole), _paid(broken)
    assert len(expected) == len(SCRIPT) and sorted(got) == sorted(expected)
    after = {number: got[number] for number in got if number > KILLED_AT}
    assert after == {number: expected[number] for number in after}
    whys = {why.rsplit(" ", 1)[0] if why.startswith("chance") else why
            for _, paid in after.values() for _, why, _ in paid}
    assert {"condition n", "chance 1 in", "streak of 3", "schedule every 3",
            f"schedule every {EVERY_S:g} s", "schedule list"} <= whys, whys

    lines = {name: _jsonl(_xcon(folders) / "trials.jsonl") for name, folders in (
        ("whole", whole), ("broken", broken))}
    assert [line["run_s"] for line in lines["broken"]] == [line["run_s"] for line in lines["whole"]]
    assert {line["run"] for line in lines["broken"]} == {0, 1}
    for name, session in (("whole", unbroken.session), ("broken", resumed.session)):
        fluid = math.fsum(line["fluid_ml"] for line in lines[name])
        paid = math.fsum(entry["ml"] for line in lines[name] for entry in line["rewards"])
        assert math.isclose(fluid, paid, abs_tol=1e-9)
        assert math.isclose(session.welfare.commanded, fluid, abs_tol=1e-9), name
    assert math.isclose(resumed.session.welfare.commanded, unbroken.session.welfare.commanded,
                        abs_tol=1e-9)

    (went,) = [row for row in _jsonl(_xcon(broken) / "runs.jsonl")
               if row["event"] == "start" and row["run"] == 1]
    stopped = [line for line in lines["broken"] if line["run"] == 0]
    carried = went["reward_rules_from"]
    assert (carried["run"], carried["seed"]) == (0, _jsonl(_xcon(broken) / "runs.jsonl")[0]["seed"])
    assert carried["run_s"] == stopped[-1]["run_s"]
    assert carried["paid_trials"] == sum(bool(line["rewards"]) for line in stopped)
    for row in _jsonl(_xcon(whole) / "runs.jsonl"):
        assert "reward_rules_from" not in row, "an unbroken run goes on from nothing"


def test_the_carried_rules_go_on_through_a_second_restart(tmp_path):
    """A run that went on and is killed again carries on from what it carried, not afresh: the
    third run's start row names the first run's seed and number, and its paid count is every paid
    trial of both runs before it."""
    folders = _declaring(tmp_path, RULES, STAGES)
    first = _opened(folders)
    service = first
    played = 0
    for stop in (4, 8):
        _plays(service, SCRIPT[played:stop], dies_at=stop - played)
        with pytest.raises(KeyboardInterrupt):
            _step(service, _start(acknowledged=(*UNKNOWN,)))
        runs = _xcon(folders) / "runs.jsonl"
        runs.write_text("".join(json.dumps(row) + "\n" for row in _jsonl(runs)[:-1]))
        service = _service(folders)
        _step(service)
        _step(service, ResumeSession(by=JAKE, session_id="2027-01-14_01"))
        played = stop
    _plays(service, SCRIPT[played:played + 3])
    _step(service, _start(acknowledged=(*UNKNOWN,)))

    starts = [row for row in _jsonl(_xcon(folders) / "runs.jsonl") if row["event"] == "start"]
    assert [row["run"] for row in starts] == [0, 1, 2]
    lines = _jsonl(_xcon(folders) / "trials.jsonl")
    before = [line for line in lines if line["run"] < 2]
    third = starts[2]["reward_rules_from"]
    assert (third["run"], third["seed"]) == (0, starts[0]["seed"])
    assert third["paid_trials"] == sum(bool(line["rewards"]) for line in before)
    assert third["run_s"] == before[-1]["run_s"]


#: A stage whose own table owes a wrong answer -- shown again, breaking no streak -- where the
#: task's table counts it wrong.
OWING = ["Block(\"Long\", [Condition(\"c\", {'set_size': 1}, target=1)], counting=Counting("
         "after_stimulus=SPENT, outcomes={**EVERY_TRIAL.outcomes, 'wrong_target': 'owed'}), "
         "trials=8)"]
STREAK = ("Rewards('animal', (Size('reward_correct'), Size('reward_streak')), 'reward_correct', "
          "(ByStreak('hot', 'reward_streak', 3),))")


def test_a_resume_counts_each_stopped_line_by_its_blocks_own_table(tmp_path):
    """The streak a resume rebuilds counts each stopped line as the run counted it: by its block's
    own table, which here owes a wrong answer, so right, right, wrong, right is three paid in a row
    and the trial after the kill pays the streak size, as the unbroken session's does -- not the
    task's table, which would count the wrong answer and start the streak over."""
    script = ["right", "right", "wrong"] + ["right"] * 5
    whole = _declaring(tmp_path / "unbroken", STREAK, OWING)
    unbroken = _opened(whole)
    _plays(unbroken, script)
    _step(unbroken, _start(acknowledged=(*UNKNOWN,)))
    expected = _paid(whole)

    folders = _declaring(tmp_path / "killed", STREAK, OWING)
    first = _opened(folders)
    _plays(first, script[:4], dies_at=4)
    with pytest.raises(KeyboardInterrupt):
        _step(first, _start(acknowledged=(*UNKNOWN,)))
    runs = _xcon(folders) / "runs.jsonl"
    runs.write_text("".join(json.dumps(row) + "\n" for row in _jsonl(runs)[:-1]))
    second = _service(folders)
    _step(second)
    _step(second, ResumeSession(by=JAKE, session_id="2027-01-14_01"))
    _plays(second, script[4:])
    _step(second, _start(acknowledged=(*UNKNOWN,)))
    got = _paid(folders)

    assert expected[5][1][0][1] == "streak of 3", expected
    assert {number: got[number] for number in got if number > 4} == {
        number: expected[number] for number in expected if number > 4}


def test_a_plain_runs_rules_go_on_after_a_restart(tmp_path):
    """The final review's I-9 (closes XC-809; the reward structure's §17: reward rules hold across a
    resume): a run with no plan, killed after two right trials and resumed, goes on from the stopped
    run as a plan's run does -- killed after three right trials, the trial after the kill pays the
    streak size, as the unbroken run's fourth trial does -- and its start row names what its rules
    carried."""
    script = ["right"] * 5
    whole = _declaring(tmp_path / "unbroken", STREAK, OWING)
    unbroken = _opened(whole)
    _plays(unbroken, script)
    _step(unbroken, _start(plan=None, trials=5, acknowledged=(*UNKNOWN,)))
    expected = _paid(whole)
    assert [why for _, paid in expected.values() for _, why, _ in paid][3] == "streak of 3"

    folders = _declaring(tmp_path / "killed", STREAK, OWING)
    first = _opened(folders)
    _plays(first, script[:3], dies_at=3)
    with pytest.raises(KeyboardInterrupt):
        _step(first, _start(plan=None, trials=5, acknowledged=(*UNKNOWN,)))
    runs = _xcon(folders) / "runs.jsonl"
    runs.write_text("".join(json.dumps(row) + "\n" for row in _jsonl(runs)[:-1]))
    second = _service(folders)
    _step(second)
    _step(second, ResumeSession(by=JAKE, session_id="2027-01-14_01"))
    _plays(second, script[3:])
    _step(second, _start(plan=None, trials=2, acknowledged=(*UNKNOWN,)))

    assert _paid(folders) == expected
    (went,) = [row for row in _jsonl(runs) if row["event"] == "start" and row["run"] == 1]
    assert went["reward_rules_from"]["paid_trials"] == 3
