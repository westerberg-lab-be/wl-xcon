"""**The rig's own reaction time on each trial's line**, `rig_rt_s` (the PI, 2026-12-06, so a live
panel can show it; XC-953): the seconds from the frame a trial entered the state its task's
`ReactionTime` names to the frame it left it for one of the endings named, frames counted at the
session's frame period. The key is absent where there was none: no go, no response, a break.

Simulated frames throughout: nothing here measures the rig's accuracy or its latency.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from test_staircase import FRAMES, SEARCH, SEARCHED, _block, _lines, _session
from wl_xcon.cli import _load_task
from wl_xcon.levels import Position
from wl_xcon.record import SessionRecord
from wl_xcon.run import Recorded, Scripted, rig_rt_s, run_trial
from wl_xcon.simulate import Subject, simulate
from wl_xcon.task import (
    After, Entered, Exited, On, Outcome, ReactionTime, SaccadeTo, Staircase, State, Trial, Window,
)

FRAME = 0.01


def _trial(*states: State) -> Trial:
    return Trial(start=states[0].name, windows=[Window("fix", at=(0.0, 0.0), radius=1.0)],
                 states=list(states))


def _ran(trial: Trial, inside: dict, timed: "ReactionTime | None"):
    return run_trial(trial, Scripted({}, inside=inside), FRAME, values={}, effects=Recorded(),
                     timed=timed)


#: A wait on the fixation point, then a go: leaving the point is the answer, and its state goes on
#: for 0.05 s before the trial ends.
GO = _trial(
    State("wait", go=[On(After(0.1), "go")]),
    State("go", go=[On(Exited("fix"), "flight"), On(After(0.5), Outcome.NO_RESPONSE)]),
    State("flight", go=[On(After(0.05), Outcome.CORRECT)]))
TIMED = ReactionTime("go", ("flight",), "from the go to the eye leaving")


def test_a_reaction_time_runs_from_entering_its_state_to_leaving_it_for_an_ending_named():
    """The wait ends on frame 10, the go; the eye is out on frame 31: 21 frames, 0.21 s. What the
    trial does after does not move it."""
    result = _ran(GO, {frame: "fix" for frame in range(1, 31)}, TIMED)

    assert result.visited == ("wait", "go", "flight") and result.outcome is Outcome.CORRECT
    assert result.reaction == (10, 31)
    assert rig_rt_s(result, FRAME) == pytest.approx(0.21)


def test_there_is_none_with_no_response_no_go_or_no_definition():
    """The deadline passed; the trial ended before the state; a state left another way than the
    ones named; and a trial asked for none."""
    held = {frame: "fix" for frame in range(1, 200)}
    missed = _ran(GO, held, TIMED)
    assert missed.outcome is Outcome.NO_RESPONSE and missed.reaction is None
    assert rig_rt_s(missed, FRAME) is None

    never = _trial(State("wait", go=[On(After(0.1), Outcome.NO_FIXATION)]), *GO.states[1:])
    assert _ran(never, held, TIMED).reaction is None

    left = {frame: "fix" for frame in range(1, 31)}
    other = ReactionTime("go", (Outcome.CORRECT,), "an ending this trial never takes")
    assert _ran(GO, left, other).reaction is None
    assert _ran(GO, left, None).reaction is None


def test_an_outcome_may_end_it():
    """A task whose answer ends the trial, as a touch task's does."""
    trial = _trial(State("wait", go=[On(After(0.1), "go")]),
                   State("go", go=[On(Exited("fix"), Outcome.CORRECT),
                                   On(After(0.5), Outcome.NO_RESPONSE)]))
    timed = ReactionTime("go", (Outcome.CORRECT,), "from the go to the answer")

    result = _ran(trial, {frame: "fix" for frame in range(1, 25)}, timed)

    assert (result.outcome, result.frames, result.reaction) == (Outcome.CORRECT, 25, (10, 25))


def test_the_first_is_kept_and_runs_from_its_own_entry():
    """A state entered again: a visit that ended another way starts nothing, and once there is a
    reaction time a later one never replaces it."""
    trial = _trial(
        State("go", go=[On(Entered("fix"), "answered"), On(After(0.1), "again")]),
        State("again", go=[On(After(0.05), "go")]),
        State("answered", go=[On(After(0.05), "last")]),
        State("last", go=[On(After(0.05), "go"), On(Exited("fix"), Outcome.CORRECT)]))
    timed = ReactionTime("go", ("answered",), "from the go to the eye entering")
    # go: 0 to 10; again: to 15; go: from 15, the eye in on 18; answered: to 23; last: to 28; go:
    # from 28, the eye still inside, so it is entered on 29; answered to 34; last, left on 36.
    inside = {frame: "fix" for frame in range(18, 36)}

    result = _ran(trial, inside, timed)

    assert result.visited == ("go", "again", "go", "answered", "last", "go", "answered", "last")
    assert result.reaction == (15, 18)


def test_a_session_writes_it_on_each_line_that_has_one_and_nowhere_else(tmp_path):
    """The path, on the reference search, whose task times its array to a look landing on an object:
    a right look and a wrong one carry it, a look that then broke its hold too; no answer, an early
    look and no fixation have no key at all. It is the frames between the task's two states, at the
    session's period, and the trial stream offers the same line."""
    script = ["right", "wrong", "break", "none", "early", "away"]
    session = _session(tmp_path, [_block(Staircase("set_size", (4, 6)), script)], script)
    sent = []
    offer = session.trial_stream.offer
    session.trial_stream.offer = lambda line, **more: (sent.append(line), offer(line, **more))
    played = []
    session.observe = lambda condition, values, result: played.append((values, result))

    session.run()

    lines = _lines(session)
    assert [line["outcome"] for line in lines] == [
        "correct", "wrong_target", "target_break", "no_response", "fixation_break", "no_fixation"]
    assert ["rig_rt_s" in line for line in lines] == [True] * 3 + [False] * 3
    for line, (values, result) in zip(lines[:3], played):
        # Fixated on frame 1, the hold runs from frame 2 and the array comes on as it completes;
        # `_search_trial`'s look lands 30 frames after the hold's own length.
        held = round(values["fix_hold"] * FRAMES)
        assert result.reaction == (held + 1, held + 30)
        assert line["rig_rt_s"] == pytest.approx(29 / FRAMES)
    assert [json.loads(line) for line in sent] == lines


def test_the_pipelines_reader_takes_a_line_with_it(tmp_path):
    """wl-xsavefile's reader passes over a key it does not know: no trial lost, no problem said.

    Without their package it is skipped, and fails under `WLX_REQUIRE_PREPROC=1`, which is what CI
    sets, as `test_gaze.py`'s contract does. It named an old alias of theirs until 2026-12-25, and
    would have been skipped in silence once that was gone."""
    try:
        from wl_xsavefile.events import rigtrials
    except ImportError as error:
        if os.environ.get("WLX_REQUIRE_PREPROC") == "1":
            raise
        pytest.skip(f"wl-xsavefile is not beside this repository: {error}")
    script = ["right", "none"]
    session = _session(tmp_path, [_block(Staircase("set_size", (4, 6)), script)], script)
    session.run()

    read = rigtrials.read_rig_trials(session.directory.parent, "A")

    assert read.problems == () and [trial.outcome for trial in read.trials] == [
        "correct", "no_response"]


def test_a_record_line_holds_it_only_when_given(tmp_path):
    """`SessionRecord.trial`: in seconds as given, 0.0 kept, and no key for `None`."""
    record = SessionRecord.open(tmp_path, session_id="2027-01-14_01", subject="A")
    for index, seconds in enumerate((0.21, 0.0, None)):
        record.trial(index=index, outcome="correct", params={}, run=0, fluid_ml=0.0,
                     position=Position.lone(index), last_reward_at=None, placed=(),
                     rig_rt_s=seconds)

    lines = [json.loads(line) for line in
             (record.directory / "trials.jsonl").read_text().splitlines()]
    assert [line.get("rig_rt_s", "absent") for line in lines] == [0.21, 0.0, "absent"]


def test_a_calibrations_dots_carry_their_own(tmp_path, monkeypatch):
    """The two other places a line is written: a calibration block's dots, and the dots run again in
    the middle of a task, each timed as the calibration task says, from its dot to the eye reaching
    it. Every dot held has one; the first three, which a person accepted by key before the eye
    reached them, have none."""
    from test_rerun import _asked, _aside, _calibrated, _count_played, _lines, _ran, _task

    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch, _asked(2))
    _ran(session, _task(tmp_path))

    block, again = _lines(tmp_path, run=0), _aside(_lines(tmp_path))
    assert {line["outcome"] for line in block[:3]} == {"correct"}
    assert not any("rig_rt_s" in line for line in block[:3])
    for dots in (block[3:], again):
        held = [line for line in dots if line["outcome"] == "correct"]
        assert held and all(line["rig_rt_s"] > 0.0 for line in held)


def test_a_census_of_a_task_writes_it_too(tmp_path):
    """A simulated record's lines as a rig's: on each trial whose look landed on an object, and on
    no other. A bare trial, which says nothing of a reaction time, has none."""
    task = _load_task(Path(SEARCH))
    looked = {"correct", "wrong_target", "target_break"}

    def lines(of, session: str) -> list[dict]:
        record = SessionRecord.open(tmp_path, session_id=session, subject="A")
        simulate(of, Subject(seed=3, hazards={Entered: 20.0, SaccadeTo: 2.0, Exited: 0.5}), 60,
                 1 / FRAMES, values={**SEARCHED, "set_size": 6}, record=record,
                 effects=Recorded())
        return [json.loads(line) for line in
                (record.directory / "trials.jsonl").read_text().splitlines()]

    timed = lines(task, "2027-01-14_01")
    assert {line["outcome"] for line in timed} & looked
    assert {line["outcome"] for line in timed} - looked
    for line in timed:
        assert ("rig_rt_s" in line) is (line["outcome"] in looked), line["outcome"]
    assert not any("rig_rt_s" in line for line in lines(task.trial, "2027-01-14_02"))
