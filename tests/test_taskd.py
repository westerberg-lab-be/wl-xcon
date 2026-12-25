"""`taskd` — running a session end to end.

Roadmap M1's gate: a complete task, headless, deterministic over 1,000 trials, with
the full record on disk. Everything below runs against simulators, and the seam it
runs against is the same one hardware will plug into (S6 §6).

**P4b added the session around the trial loop**: blocks with criterion transitions,
the clocks, the one ceiling that ends a session, one validated path for live
parameter writes, and the reward path that reaches `bounds` -- which for a week
reached nothing at all. Several tests below exist to keep a session from being able
to run without those, which is a different claim from their being present.

**That ceiling is time out of the cage** (PI, 2026-09-19), and it is the only one.
This said "a restraint clock, ceilings that end a session", which was two errors in
one clause by the time it was read: chair time is recorded and bounds nothing, and
there is no trial cap at all.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from _sessions import fixture_text
from wl_xcon.actor import Box
from wl_xcon.bounds import Bounds, Ceiling, Exceeded, Floor
from wl_xcon.check import beyond_range
from wl_xcon.cli import _load_task
from wl_xcon.codes import BLOCK_END
from wl_xcon.declarations import canonical, content_hash
from wl_xcon.dio import Simulated as Card
from wl_xcon.encode import (
    BLOCK_START, FIXATION_POINT, UNALLOCATED_TASK_CODE, words_for_block, words_for_target,
)
from wl_xcon.findings import NOT_RECORDING, SESSION_KINDS, Finding
from wl_xcon.link import (
    CONTROL_HISTORY,
    RECENT_OUTCOMES,
    REFUSAL_HISTORY,
    BackBlock,
    CancelScheduledStop,
    ClearOwed,
    Drum,
    ManualReward,
    Mark,
    NextBlock,
    ParamRow,
    Pause,
    Preflight,
    PreflightItem,
    Resume,
    ScheduleStop,
    SetParameter,
    Simulated,
    Stop,
    Telemetry,
    Training,
)
from wl_xcon.photometry import SRGB
from wl_xcon.record import REFUSAL_LOG_LIMIT, SessionRecord
from wl_xcon.scheduler import EVERY_TRIAL, Block, Condition, Scheduler
from wl_xcon.simulate import Subject, Tally, prepare
from wl_xcon.task import ANSWERS, OWED, RIGHT, After, Counting, On, Outcome, State, Trial
from wl_xcon.taskd import (
    PAUSE_HOUSEKEEPING_S, RunSpec, Session, SessionSpec, _drum_warned, _minutes,
)
from wl_xcon.warnlist import Entry
from wl_xcon.welfare import Deployment, Simulated as Pump
import _angles
import _sessions
from _rig import DIRECT, STEREOSCOPE

#: wl-preproc's decoder and trial assembler, for the test that runs a session's stream
#: through them (XC-155): the code that turns a recording into trials. A missing
#: checkout skips that test locally and fails this module under `WLX_REQUIRE_PREPROC=1`,
#: which CI sets -- the guard `tests/test_calibration.py` uses.
_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
try:
    from wl_xsavefile.contracts import events as their_events
    from wl_xsavefile.events.assemble import assemble as their_assemble
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(
            f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc}). A session's "
            f"stream assembled into trials by wl-preproc's own code is the only check that "
            f"a recording from this rig holds its trials; skipping it would report trials "
            f"nobody assembled"
        ) from exc
    their_events = their_assemble = None

_contract = pytest.mark.skipif(
    their_assemble is None,
    reason="wl-preproc checkout not beside this repo; the path through its assembler cannot run",
)

VALUES = {
    "fix_acquisition": 4.0,
    "fix_hold": 0.3,
    "response_deadline": 0.6,
    "target_hold": 0.2,
    "fix_window": 2.0,
    "target_window": 3.0,
    "target_x": 10.0,
    "target_y": 0.0,
    "target_appearance": None,
    "fix_luminance": 40.0,
    "target_luminance": 40.0,
}

#: `tasks/fixation_detection.py`'s own starting values (`Param.start`; the b3a-2 plan,
#: decision 1).
FIXATION_STARTS = {
    "fix_acquisition": 4.0, "fix_hold": 0.3, "response_deadline": 0.6, "target_hold": 0.2,
    "fix_window": 2.0, "target_window": 3.0, "target_x": 10.0, "target_y": 0.0,
    "fix_luminance": 40.0, "target_luminance": 40.0,
    # Every task's own (the screen between trials, DISP-35): the background, its gray black.
    "between_trials": "background", "between_trials_gray": 0.0,
    # And, on a task that fixates, the settle before FIXATION_ACQUIRED (EYE-31), from its start.
    "fixation_settle": 0.05,
}
#: Every task's own settings' starts on a task that declares nothing of them (DISP-35), which a run
#: layers under what it was given as it does any task's starts; the settle before
#: FIXATION_ACQUIRED among them, since `fixation_detection` fixates (EYE-31).
EVERY_STARTS = {"between_trials": "background", "between_trials_gray": 0.0,
                "fixation_settle": 0.05}


def _bounds(daily_fluid: float = 250.0, **over: float) -> Bounds:
    ceilings = {
        "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
        # **The session's one duration ceiling** (PI, 2026-09-19), and since
        # `max_trials` went it is also what bounds a *broken* session here -- on
        # the wall since P4d-2a, so only for a session whose wall follows its
        # frames (`_session`, `_Wall.follow`; Ruling 10). Every test here whose
        # loop nothing else would end has one, or, cage-side and without this
        # ceiling, a trial budget (`_trial_budget`). Small enough that a scheduler
        # whose counts stop advancing runs out of session seconds in a fraction of
        # a wall second rather than grinding on forever --
        # which under a mutation run is a 300-second timeout per function, paid once
        # for every function in the module. Eight hundred seconds is a little over
        # four hundred trials of this task, so it replaces `max_trials=400` with a
        # bound of the same size expressed in the unit a real session ends on. Tests
        # that need more say so, and the two stop conditions that remain -- a block
        # quota and this -- are both ones a real session has.
        "out_of_cage": Ceiling(value=800.0, maximum=100_000.0, unit="s"),
    }
    for name, value in over.items():
        ceiling = ceilings[name]
        ceilings[name] = Ceiling(value, ceiling.maximum, ceiling.unit)
    return Bounds(
        subject="A",
        ceilings=ceilings,
        minima={"daily_fluid": Floor(value=daily_fluid, unit="mL")},
    )


def _spec(tmp_path, seed: int = 1, trials: int = 50, **kwargs) -> SessionSpec:
    spec = SessionSpec(
        task="tasks/fixation_detection.py",
        allocation="tasks/allocation.py",
        root=tmp_path,
        session_id="2027-01-14_01",
        subject="A",
        trials=trials,
        frame_period=1 / 240,
        seed=seed,
        values=dict(VALUES),
        bounds=_bounds(),
        already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED,
        geometry=DIRECT,
        session_kind="training",
        calibration=SRGB,
    )
    for name, value in kwargs.items():
        setattr(spec, name, value)
    return spec


#: A fixed wall-clock instant, in POSIX seconds, from which every session's wall
#: clock here is read. The out-of-cage mark became a clock time on 2026-09-20 (PI),
#: and a test that read the real one would make "stops at its ceiling" depend on
#: when the suite ran. Only the differences from it matter.
WALL_NOW = 1_700_000_000.0


def _session(spec, link=None, left_cage_ago: float = 0.0) -> Session:
    """A session wired to simulators, which is the only rig that exists.

    `link` defaults to `None`, i.e. omitted from the call -- `Session.link` then
    falls back to its own default, `link.Absent()`, exactly as a session with no
    console attached does outside a test.

    **Its wall clock advances with its simulated frames**: `WALL_NOW` plus
    `session.now()`. Every welfare duration is read on the wall since P4d-2a (spec
    §10), so a session whose wall stood still would never reach its out-of-cage
    ceiling -- and that ceiling is both what several tests below are about and the
    backstop that ends a broken scheduler's session on simulated seconds rather than
    at a 300-second mutation timeout (`_bounds`). A wall that follows the frames is
    what a rig has anyway, where frames are real time. Tests about the two clocks
    *disagreeing* inject a wall of their own (`_Wall`).

    **The marks this deployment kind needs** (`welfare.preflight`): the out-of-cage
    one starts the clock that bounds the session, and head-fixation is the restraint
    record -- required by `RIG_FIXED`, which `_spec` declares, and *refused* by the
    other two kinds since 2026-09-20. Both are wall instants.
    `test_a_session_refuses_to_run_before_the_animal_is_out_of_its_cage` is the
    fixture's own counter-example, built without this helper.

    `left_cage_ago` stays expressed as an interval because that is what a test about
    the *interval* means; it is turned into a clock time against `WALL_NOW` here,
    which is the one place a test has to know that the parameter changed base. It
    defaults to zero, which is the truth for a simulated session -- nothing was
    transported and nothing was chaired. See
    `test_transport_and_chairing_count_toward_the_sessions_limit`.
    """
    kwargs = {"link": link} if link is not None else {}
    session = Session(spec, card=Card(), pump=Pump(), **kwargs)
    session.wall_clock = lambda: WALL_NOW + session.now()
    session.left_cage(at=WALL_NOW - left_cage_ago)
    if spec.deployment is Deployment.RIG_FIXED:
        session.head_fixed(at=session.wall_now())
    return session


RUN_START, RUN_END = 4135, 4136
#: wl-preproc's own run markers (XC-205): its `Escape.RUN_START` and `Marker.RUN_END`,
#: written as numbers for the trial markers' reason below, and named apart from the
#: allocation's `RUN_START` and `RUN_END` codes above, which keep their meaning.
RUN_ESCAPE, RUN_END_MARKER = 0x8006, 4
#: wl-preproc's `Marker.TRIAL_START` and `TRIAL_END`, and its `Escape.TRIAL_NUMBER`
#: (XC-155), written here as numbers rather than read from `codes` or `encode`, so a
#: wrong value there fails these tests rather than agreeing with them.
TRIAL_START_CODE, TRIAL_END_CODE, TRIAL_NUMBER_ESCAPE = 32, 33, 0x8001


def _runs(session: Session) -> list[dict]:
    return [
        json.loads(line)
        for line in (session.directory / "runs.jsonl").read_text().splitlines()
    ]


def _trial_rows(session: Session) -> list[dict]:
    return [
        json.loads(line)
        for line in (session.directory / "trials.jsonl").read_text().splitlines()
    ]


def _run_spec(trials: int = 3, seed: int = 2, **values) -> RunSpec:
    return RunSpec(
        task="tasks/fixation_detection.py",
        trials=trials,
        seed=seed,
        values={**VALUES, **values},
    )


def _parameter_changes(session: Session) -> list[dict]:
    """Every parameter change actually written to `parameter_changes.jsonl`, in the
    order recorded. Reads the file on disk rather than `session._staged` or anything
    in memory -- this backs a test about what a console's command caused to be
    *written*, and a console that only says it changed something proves nothing
    about what a recording could ever be aligned to."""
    path = session.directory / "parameter_changes.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


# --- what was already true --------------------------------------------------


def test_a_session_refuses_to_start_if_the_task_fails_its_checks(tmp_path):
    """The load-time checks are load-time. A session that begins and *then*
    discovers the task is malformed has already put an animal in a chair."""
    bad = tmp_path / "bad.py"
    bad.write_text(
        "from wl_xcon.task import NO_CHOICE, After, On, Outcome, ReactionTime, State, Task, Trial\n"
        "t = Trial(start='a', states=[State('a', go=[On(After(1.0), Outcome.CORRECT)]),"
        " State('orphan', go=[On(After(1.0), Outcome.CORRECT)]), State('trap', go=[On(After(1.0), 'trap')])])\n"
        "TASK = Task({'t': t}, default='t', choice=NO_CHOICE,"
        " reaction_time=ReactionTime('a', (Outcome.CORRECT,), 'the wait'))\n"
    )
    spec = _spec(tmp_path)
    spec.task = str(bad)

    try:
        _session(spec).run()
    except SystemExit as exit_:
        assert "no-outcome-path" in str(exit_)
    else:
        raise AssertionError("a malformed task must not run")


def test_a_session_is_deterministic_for_a_seed(tmp_path):
    """M1's gate says deterministic, and it is the property that makes a simulated
    session evidence: two runs that disagree cannot both be describing the task."""
    first = _session(_spec(tmp_path / "a")).run()
    second = _session(_spec(tmp_path / "b")).run()

    assert first.outcomes == second.outcomes
    assert first.responses == second.responses


def test_a_different_seed_gives_a_different_session(tmp_path):
    """Otherwise the determinism test above passes for the wrong reason."""
    first = _session(_spec(tmp_path / "a", seed=1)).run()
    second = _session(_spec(tmp_path / "b", seed=2)).run()

    assert first.outcomes != second.outcomes


def test_a_session_writes_its_record_and_its_config(tmp_path):
    _session(_spec(tmp_path, trials=20)).run()

    directory = tmp_path / "2027-01-14_01" / "xcon"
    trials = (directory / "trials.jsonl").read_text().splitlines()
    config = json.loads((directory / "config.json").read_text())

    assert len(trials) == 20
    assert json.loads(trials[0])["subject"] == "A"
    runs = [json.loads(line) for line in (directory / "runs.jsonl").read_text().splitlines()]

    assert runs[0]["resolved"]["fix_hold"] == 0.3
    assert runs[0]["versions"]["task"] == content_hash(_load_task(Path("tasks/fixation_detection.py")))
    assert "resolved" not in config, "what varies by run is in runs.jsonl (spec §6.3)"


def test_the_run_a_session_spec_describes_is_run_0_in_every_file_it_writes(tmp_path):
    """Spec §6.3: a row per run -- as a start and an end (Plan decision 4) -- and every
    trial row names its run. `wlx run`'s one run is run 0, with no pre-flight taken and
    nobody named as starting it (b2b spec §6: null, never a blank box name)."""
    session = _session(_spec(tmp_path, trials=5))
    session.set("fix_hold", 0.5, by=Box("console"))

    session.run()

    start, end = _runs(session)
    assert (start["event"], start["run"], end["event"], end["run"]) == ("start", 0, "end", 0)
    # The task by its declared name, its file's stem for one declaring none, and the path it was
    # given beside it (the paradigms design §5.9).
    assert (start["task"], start["task_file"]) == (
        "fixation_detection", "tasks/fixation_detection.py")
    assert start["versions"] == {
        # The task by its content (XC-288 §4.4); the row's `task_file` keeps the path it was given.
        "task": content_hash(_load_task(Path("tasks/fixation_detection.py"))),
        "allocation": "tasks/allocation.py",
        # No config, no paradigm, no part (the paradigms design §5.9).
        "config": None, "paradigms": {}, "parts": {},
    }
    assert start["resolved"]["fix_hold"] == 0.3, "what it started with, before the staged 0.5"
    assert start["layers"] == {"task": FIXATION_STARTS, "run": {
        name: value for name, value in start["resolved"].items() if name not in EVERY_STARTS}}
    assert start["resolved"] == {**EVERY_STARTS, **start["layers"]["run"]}
    assert start["bounded"] == {"reward_correct": 0.15}
    assert (start["preflight"], start["by"], start["trials"], start["seed"]) == (None, None, 5, 1)
    assert "unplanned" not in start, "retired by the PI, 2026-10-01 (P4d-2b spec §4.0)"
    assert (end["stop_kind"], end["trials"], end["strobed"]) == ("completed", 5, True)
    assert {row["run"] for row in _trial_rows(session)} == {0}
    assert _parameter_changes(session)[0]["run"] == 0
    assert session.run_index == 0


def test_a_run_that_ends_with_no_reason_for_its_stop_is_refused_loudly(tmp_path):
    """A run that ends by itself with nobody having said why is a defect in the loop, never a
    quiet gap in the record (the kiosk plan's Task 12, round 7; "refuse rather than quietly do
    nothing"): it raises, naming the run, and writes no end row. Made here by a card that clears
    the reason as the run's end marker goes out."""
    session = _session(_spec(tmp_path, trials=3))
    emit = session.card.emit

    def cleared(code, *args, **kwargs):
        if code == RUN_END_MARKER:
            session.stopped_because = ""
        return emit(code, *args, **kwargs)

    session.card.emit = cleared

    with pytest.raises(RuntimeError, match="run 0 ended with no reason for its stop"):
        session.run()

    assert [row["event"] for row in _runs(session)] == ["start"]


def test_a_run_is_strobed_where_it_starts_and_where_it_ends(tmp_path):
    """The run's markers sit outside its one block's (session-levels spec §4):
    `RUN_START`, then wl-preproc's run escape -- 0x8006, run 1, task code 0, and the
    checksum (XC-205) -- then `BLOCK_START` with block 1 and task code 0, before the
    first trial opens; `BLOCK_END`, then wl-preproc's `RUN_END` marker (4), then
    `RUN_END`, after the last trial closes."""
    session = _session(_spec(tmp_path, trials=3))

    session.run()

    codes = session.card.codes
    assert codes[:11] == [
        4128, RUN_START,
        RUN_ESCAPE, 0x0001, 0x0000, 0x8007,
        BLOCK_START, 0x0001, 0x0000, 0x8003, TRIAL_START_CODE,
    ], "before the first trial opens"
    assert codes[-5:] == [TRIAL_END_CODE, BLOCK_END, RUN_END_MARKER, RUN_END, 4129], (
        "after the last trial closes"
    )
    assert codes.count(RUN_START) == codes.count(RUN_END) == 1
    assert _block_words(codes) == [("run", 1), ("start", 1), "end", "run end"]


def test_a_run_that_faults_writes_its_end_row_and_strobes_no_run_end(tmp_path, monkeypatch):
    """Plan decision 5: `RUN_END` marks a run that ended by design. A fault's end row is
    still written, from `run()`'s `finally`, and says what happened."""
    from wl_xcon import taskd

    def faults(*args, **kwargs):
        raise RuntimeError("the display went away")

    monkeypatch.setattr(taskd, "run_trial", faults)
    session = _session(_spec(tmp_path, trials=3))

    with pytest.raises(RuntimeError):
        session.run()

    end = _runs(session)[-1]
    assert (end["event"], end["stop_kind"], end["strobed"]) == ("end", "fault", False)
    assert "the display went away" in end["stopped_because"]
    assert RUN_END not in session.card.codes
    # Opened in wl-preproc's terms too, and never closed in them (XC-205).
    assert _block_words(session.card.codes) == [("run", 1), ("start", 1)]


@pytest.mark.parametrize(
    ("failure", "kind", "said"),
    [
        (OSError("the card did not answer"), "fault", "the card did not answer"),
        (KeyboardInterrupt(), "operator", "interrupted at the terminal"),
    ],
    ids=["card-fault", "ctrl-c"],
)
def test_a_run_that_fails_as_its_escape_goes_out_names_its_stop_and_writes_its_end_row(
    tmp_path, failure, kind, said
):
    """The run-markers final review, item 2: a card that fails on the run escape's first
    word, or a Ctrl-C there, before the loop's first boundary. Both handlers call
    `publish`, which was bound only after the run's opening emits, so either one raised
    `UnboundLocalError` from the handler, chained to the real exception, and published
    nothing. Now the failure goes on to the caller as itself, after one frame naming the
    stop, and the run's end row is written, as for a failure anywhere else in the run."""
    link = Simulated()
    session = _session(_spec(tmp_path, trials=3), link=link)
    real = session.card.emit

    def emit(code: int) -> None:
        if code == RUN_ESCAPE:
            raise failure
        real(code)

    session.card.emit = emit

    with pytest.raises(type(failure)):
        session.run()

    assert session.card.codes == [4128, RUN_START], "the escape's first word failed"
    assert (session.stop_kind, link.published[-1].stop_kind) == (kind, kind)
    assert said in link.published[-1].stopped_because
    start, end = _runs(session)
    assert (start["event"], end["event"], end["stop_kind"]) == ("start", "end", kind)
    assert (end["trials"], end["strobed"]) == (0, False)


def test_a_run_whose_allocation_has_no_run_codes_runs_and_says_it_was_not_strobed(tmp_path):
    allocation = tmp_path / "no_run_codes.py"
    allocation.write_text(
        textwrap.dedent(
            f"""
            import dataclasses, importlib.util
            _spec = importlib.util.spec_from_file_location(
                "_reference_allocation", {str(Path("tasks/allocation.py").resolve())!r}
            )
            _module = importlib.util.module_from_spec(_spec)
            _spec.loader.exec_module(_module)
            ALLOCATION = dataclasses.replace(
                _module.ALLOCATION,
                task_events={{
                    code: name
                    for code, name in _module.ALLOCATION.task_events.items()
                    if name not in ("RUN_START", "RUN_END")
                }},
            )
            """
        )
    )
    session = _session(_spec(tmp_path, trials=2, allocation=str(allocation)))

    session.run()

    start, end = _runs(session)
    assert (start["strobed"], end["strobed"], end["stop_kind"]) == (False, False, "completed")
    # **wl-preproc's run markers go out all the same** (XC-205): they are its framework
    # codes, not the allocation's, so the run is still opened and closed in its terms.
    codes = session.card.codes
    assert codes[:6] == [4128, RUN_ESCAPE, 0x0001, 0x0000, 0x8007, BLOCK_START]
    assert codes[-4:] == [TRIAL_END_CODE, BLOCK_END, RUN_END_MARKER, 4129]


def test_a_second_run_starts_afresh_and_the_session_goes_on(tmp_path):
    """Plan decision 2, the run's half and the session's half. Rig-chaired, so no head
    is released between the two runs of a session that is not a service's, and so the
    reference task's head-free copy (`_sessions.head_free_task`)."""
    task = str(_sessions.head_free_task(tmp_path / "task"))
    session = _session(_spec(tmp_path, deployment=Deployment.RIG_CHAIRED, task=task))
    first, second = _run_spec(trials=4, fix_hold=0.4), _run_spec(trials=2)
    first.task = second.task = task
    session.run(first)
    fluid = session.welfare.commanded
    session.scheduled_stop = ("trials", 99.0, Box("jake"), "after trial 99")

    census = session.run(second)

    assert session.run_index == 1
    assert sum(census.outcomes.values()) + census.hangs == 2, "the second run's own count"
    assert session.stop_kind == "completed" and session.scheduled_stop is None
    assert session.spec.values["fix_hold"] == 0.3, "the second run's own starting values"
    assert session.welfare.commanded >= fluid, "the session's fluid goes on"
    assert len(session.recent_outcomes) == 2
    rows = _trial_rows(session)
    assert [(row["run"], row["index"]) for row in rows] == [
        (0, 0), (0, 1), (0, 2), (0, 3), (1, 0), (1, 1),
    ]
    assert [(row["event"], row["run"]) for row in _runs(session)] == [
        ("start", 0), ("end", 0), ("start", 1), ("end", 1),
    ]


def test_an_explicit_run_starts_from_a_copy_of_its_values(tmp_path):
    session = _session(_spec(tmp_path))
    run = _run_spec(trials=1)

    session.run(run)

    assert session.spec.values == {**EVERY_STARTS, **run.values}
    assert session.spec.values is not run.values, "the RunSpec is the caller's, unchanged"


def test_the_config_holds_what_is_fixed_and_is_written_as_the_session_opens(tmp_path):
    """Spec §6.3: the animal, the deployment, the bounded config, the rig, the subject
    settings and the setup -- written by `open()`, before any run."""
    session = _session(
        _spec(tmp_path, bounds_config="subjects/A/bounds.py", rig_config="tests/_rig.py")
    )

    session.open()

    config = json.loads((session.directory / "config.json").read_text())
    assert (config["session_id"], config["subject"], config["deployment"]) == (
        "2027-01-14_01", "A", "rig_fixed",
    )
    assert config["bounds"]["ceilings"]["reward_correct"] == {
        "value": 0.15, "maximum": 0.4, "unit": "mL",
    }
    assert config["bounds"]["minima"]["daily_fluid"] == {"value": 250.0, "unit": "mL"}
    assert config["versions"] == {
        "bounds": "subjects/A/bounds.py",
        "rig": "tests/_rig.py",
        "subject_settings": "",
    }
    assert config["setup"]["view"] == "direct"
    assert not {"layers", "resolved"} & set(config)


def test_a_control_names_the_run_it_was_made_in(tmp_path):
    """Plan decision 4: rows in `controls.jsonl` name their run, as trial rows do."""
    link = _Scripted(script={1: [Resume(by=Box("sam"))]})
    # Two runs of a session that is not a service's: chaired, so the head-free copy.
    task = str(_sessions.head_free_task(tmp_path / "task"))
    session = _session(
        _spec(tmp_path, trials=2, deployment=Deployment.RIG_CHAIRED, task=task), link=link
    )
    run = _run_spec(trials=2)
    run.task = task
    link.queue(Pause(by=Box("jake")))
    session.run(run)
    link.script = {2: [Resume(by=Box("sam"))]}
    link.queue(Pause(by=Box("jake")))
    session.run(run)

    rows = _controls_rows(session)

    assert [(row["kind"], row["run"]) for row in rows] == [
        ("pause", 0), ("resume", 0), ("pause", 1), ("resume", 1),
    ]


def test_the_session_task_is_the_run_in_progress_or_the_last_one(tmp_path):
    """Spec §6.3: the spec's own task before any run, then the run's."""
    other = _run_spec(trials=1)
    other.task = "tasks/fixation_detection.py"
    described = _session(_spec(tmp_path, trials=1))
    assert described.task == "tasks/fixation_detection.py", "the spec's, before it starts"
    described.run()
    assert described.task == "tasks/fixation_detection.py"

    taskless = _session(_spec(tmp_path / "b", trials=1, task=""))
    assert taskless.task is None, "a spec that names no task, before any run"
    taskless.run(other)
    assert taskless.task == other.task


def test_a_spec_that_names_no_task_describes_no_run(tmp_path):
    session = _session(_spec(tmp_path, task=""))

    with pytest.raises(ValueError, match="names no task, so it describes no run"):
        session.run()
    with pytest.raises(ValueError, match="pass a RunSpec"):
        RunSpec.of(session.spec)


def test_a_setting_offered_before_any_run_of_a_taskless_session_is_refused(tmp_path):
    """`_params()` is `{}` then, so the write is refused as undeclared rather than
    raising out of a service that has not started a run."""
    session = _session(_spec(tmp_path, task=""))

    with pytest.raises(Exceeded, match="not a parameter this task declares"):
        session.set("fix_hold", 0.5, by=Box("console"))


def test_a_refused_run_leaves_the_last_runs_state_as_it_was(tmp_path):
    """`run()`'s docstring: what belongs to a run starts afresh only once the task and
    the marks pass."""
    bad = tmp_path / "bad.py"
    bad.write_text(
        "from wl_xcon.task import NO_CHOICE, After, On, Outcome, ReactionTime, State, Task, Trial\n"
        "t = Trial(start='a', states=[State('a', go=[On(After(1.0), Outcome.CORRECT)]),"
        " State('orphan', go=[On(After(1.0), Outcome.CORRECT)]), State('trap', go=[On(After(1.0), 'trap')])])\n"
        "TASK = Task({'t': t}, default='t', choice=NO_CHOICE,"
        " reaction_time=ReactionTime('a', (Outcome.CORRECT,), 'the wait'))\n"
    )
    session = _session(_spec(tmp_path))
    session.run(_run_spec(trials=2, fix_hold=0.4))
    values, rows = dict(session.spec.values), _runs(session)
    refused = RunSpec(task=str(bad), trials=3, seed=9, values={**VALUES, "fix_hold": 0.9})

    with pytest.raises(SystemExit, match="no-outcome-path: state 'trap' cannot reach any terminal outcome"):
        session.run(refused)

    assert session.run_index == 0
    assert session.spec.values == values and session.task == "tasks/fixation_detection.py"
    assert _runs(session) == rows, "no new start row"


#: A task of two structures (engine build C1): the reference detection trial, the default, and a
#: copy of it declaring one more setting, `cue_delay`, which only that copy has.
TWO_STRUCTURES = """
import importlib.util
from dataclasses import replace

from wl_xcon.task import CLEAR_CUT, HARDER, STIMULUS, Meaning, Param, Task

_spec = importlib.util.spec_from_file_location("reference_detection", "tasks/fixation_detection.py")
_reference = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_reference)
detection = _reference.detection
cued = replace(
    detection,
    params=[*detection.params, Param("cue_delay", unit="s", low=0.0, high=1.0, start=0.2)],
)
TASK = Task(
    {"detection": detection, "cued": cued},
    default="detection",
    reaction_time=_reference.TASK.reaction_time,
    choice=_reference.TASK.choice,
    meanings={"cue_delay": Meaning(CLEAR_CUT, STIMULUS, raising=HARDER)},
)
"""


def test_a_setting_only_another_structure_declares_is_settable_live(tmp_path):
    """Review Focus 3 (engine spec §3.5): `Session.set` validates against the union of the task's
    structures' settings, so one that only a structure other than the default declares is taken,
    and a name no structure declares is still refused. The union is built once, as the task is
    taken, never at each trial's publish (the plan's engineering review, M5)."""
    task = tmp_path / "two_structures.py"
    task.write_text(TWO_STRUCTURES)
    spec = _spec(tmp_path / "session")
    spec.task = str(task)
    session = _session(spec)

    session.set("cue_delay", 0.5, by=Box("console"))

    assert "cue_delay" in [row[0] for row in session.parameters]
    assert session._params() is session._params()
    with pytest.raises(Exceeded, match="not a parameter this task declares"):
        session.set("cue_dely", 0.5, by=Box("console"))


def test_a_session_refuses_a_task_whose_setting_says_nothing_of_what_it_means(tmp_path):
    """XC-288 §4.1, required: `Session.run` holds the task object to `check_task`, so a setting with
    no meaning refuses the run before anything is strobed: the card carries only the head's
    fixation, which the fixture strobed (`_session`)."""
    text = fixture_text("fixation_detection")
    was = '        Param("fix_hold", unit="s", low=0.0, high=10.0, start=0.3, why=HOLD_WHY_10),\n'
    assert text.count(was) == 1
    task = tmp_path / "unexplained.py"
    task.write_text(text.replace(
        was, was + '        Param("cue_delay", unit="s", low=0.0, high=1.0, start=0.2),\n'))
    spec = _spec(tmp_path / "session")
    spec.task = str(task)
    session = _session(spec)

    with pytest.raises(SystemExit, match="undeclared-meaning"):
        session.run()
    assert session.card.codes == [4128], "nothing of the run was strobed"


@pytest.mark.parametrize("deployment", [Deployment.RIG_CHAIRED, Deployment.CAGE_SIDE])
def test_a_session_runs_the_reference_task_with_its_head_not_fixed(tmp_path, deployment):
    """`Session.run`'s backstop, for a caller that took no pre-flight (engine spec §20.1): the
    reference task needs a fixed head (the PI, 2026-10-11; the engine C1 plan's Appendix B, item
    31), and in a chaired or cage-side session that is a warning, which its callers list, not a
    refusal (the PI, 2026-10-11: "the experimenter needs free control most of the time"), so the
    run goes ahead."""
    spec = _spec(tmp_path / "session", trials=3, deployment=deployment)
    if deployment is Deployment.CAGE_SIDE:
        spec.bounds = _cage_side_bounds()
    session = _session(spec) if deployment is Deployment.RIG_CHAIRED else Session(
        spec, card=Card(), pump=Pump(), wall_clock=lambda: WALL_NOW)

    session.run()

    assert RUN_START in session.card.codes
    assert len((session.directory / "trials.jsonl").read_text().splitlines()) == 3


def test_each_run_names_its_task_by_its_content_never_its_path(tmp_path):
    """Review Focus 4; XC-288 §4.4: each start row's `versions.task` is the task's content hash. A
    copy of the task under another name is the same task; one with a start value moved is another
    (the research note's §3.1 found the path there)."""
    text = fixture_text("fixation_detection")
    was = 'Param("fix_hold", unit="s", low=0.0, high=10.0, start=0.3, why=HOLD_WHY_10)'
    assert text.count(was) == 1
    same, moved = tmp_path / "same_task.py", tmp_path / "moved_task.py"
    same.write_text(text)
    moved.write_text(text.replace(was, was.replace("start=0.3", "start=0.4")))
    # A service session, whose head stays fixed between its runs.
    session = _service_session(tmp_path / "session")

    for path in ("tasks/fixation_detection.py", str(same), str(moved)):
        session.run(RunSpec(task=path, trials=1, seed=2, values=dict(VALUES)))

    starts = [row for row in _runs(session) if row["event"] == "start"]
    assert [row["task_file"] for row in starts] == [
        "tasks/fixation_detection.py", str(same), str(moved)]
    assert [row["task"] for row in starts] == ["fixation_detection", "same_task", "moved_task"]
    hashes = [row["versions"]["task"] for row in starts]
    assert hashes[0] == hashes[1] == content_hash(_load_task(Path("tasks/fixation_detection.py")))
    assert hashes[2] != hashes[0] and hashes[2].startswith("sha256:")


def test_a_run_after_the_session_ended_is_refused_before_anything_resets(tmp_path):
    session = _session(_spec(tmp_path, trials=1))
    session.run()
    session.end()

    with pytest.raises(RuntimeError, match="after session.end"):
        session.run(_run_spec(trials=1))

    assert session.run_index == 0
    assert len(_runs(session)) == 2


def test_the_m1_gate_one_thousand_deterministic_trials_with_full_outputs(tmp_path):
    """Roadmap M1, asserted rather than described.

    A thousand trials, headless, no hardware, deterministic for a seed, every outcome
    the task declares reached, nothing hanging, and the record on disk.
    """
    spec = _spec(tmp_path, trials=1_000)
    # The gate's own claim is a thousand trials, so the session has to be able to
    # reach them: the block quota is a thousand, and the duration ceiling is the
    # eight hours a real session runs under (S8 §5.2) rather than the deliberately
    # small backstop `_bounds` uses everywhere else in this file. The gate passing
    # is itself the statement that a thousand trials fit inside a real session.
    spec.bounds = _bounds(out_of_cage=28_800.0)
    census = _session(spec).run()

    trials = (
        tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl"
    ).read_text().splitlines()

    assert len(trials) == 1_000
    assert sum(census.outcomes.values()) == 1_000
    assert census.hangs == 0
    assert census.states_visited == {"await_fix", "hold_fix", "stim_on", "verify"}
    assert len(census.outcomes) >= 4, "a session reaching one outcome tests nothing"


# --- the reward path, which for a week went nowhere -------------------------


def test_a_session_delivers_reward_and_the_day_counts_every_one(tmp_path):
    """The headline defect P4b exists to fix. `bounds`' fluid check was called by
    nothing outside its own tests; a session commanded reward and no accounting ever
    saw it. This asserts the whole chain: task action, effects port, the day's total,
    pump."""
    session = _session(_spec(tmp_path, trials=200))
    census = session.run()

    correct = census.outcomes[Outcome.CORRECT]
    assert correct > 0, "a session that never rewards cannot test the reward path"
    assert session.welfare.deliveries == correct
    assert len(session.pump.delivered) == correct
    assert session.welfare.total_today() == pytest.approx(correct * 0.15)


def test_a_session_records_when_it_last_paid_on_its_own_wall_clock(tmp_path):
    """The path, not the piece: a task's `Reward`, through `Rig`, into `welfare`, on
    the session's wall. `_session` gives the wall `WALL_NOW` plus the frame clock, so
    a `Rig` that read `time.time()` instead would land years past this range --
    `WALL_NOW` is November 2023."""
    session = _session(_spec(tmp_path, trials=50))

    census = session.run()

    assert census.outcomes[Outcome.CORRECT] > 0
    assert WALL_NOW <= session.welfare.last_delivery_wall_at <= session.wall_now()


def _table(session: Session):
    """The size table a trial of a task declaring nothing pays from (`task.ANIMAL_DEFAULT`; the
    reward structure's Task 6), built against `session`'s limits: what `Rig.reward` pays from."""
    from wl_xcon.rewardrules import Pick
    from wl_xcon.sizes import build
    from wl_xcon.task import ANIMAL_DEFAULT

    return build(ANIMAL_DEFAULT, {}, session.welfare.bounds, Pick("reward_correct", "default"),
                 ml_per_dose=None)


def test_a_rewards_instant_is_on_the_sessions_anchored_clock_not_the_host_clock(
    tmp_path, monkeypatch
):
    """**Ruling 8, on the reward path.** With no wall injected, `Rig` reads
    `Session.wall_now`, which is the session's `welfare.SessionClock`: the host clock
    as it read when the session was created, carried forward on a steady clock. So
    the host clock stepped back an hour before a reward moves that reward's instant
    not at all, and it is the instant every other welfare reading of that moment
    gets. A `Rig` given `time.time` would record `WALL_NOW - 3_593.0` here; one given
    the `SessionClock` itself would pass this and fail the test above, whose wall is
    injected. Every steady clock `welfare.steady_seconds` could read is stubbed to one
    value, as `test_the_sessions_wall_does_not_step_when_the_host_clock_does` does."""
    host, steady = [WALL_NOW], [100.0]
    monkeypatch.setattr(time, "time", lambda: host[0])
    monkeypatch.setattr(time, "monotonic", lambda: steady[0])
    monkeypatch.setattr(time, "clock_gettime", lambda clock: steady[0])
    session = Session(_spec(tmp_path), card=Card(), pump=Pump())
    host[0], steady[0] = WALL_NOW - 3_600.0 + 7.0, 107.0

    session.rig.reward("reward_correct", _table(session))

    assert session.welfare.last_delivery_wall_at == WALL_NOW + 7.0
    assert session.welfare.last_delivery_wall_at == session.wall_now()


def test_a_session_strobes_the_codes_its_task_declares(tmp_path):
    """The other half of the same defect. A session that runs a full protocol and
    emits no event codes writes a record that cannot be aligned to any recording,
    and nothing in it says so."""
    session = _session(_spec(tmp_path, trials=20))
    session.run()

    assert 4096 in session.card.codes, "FIX_ON is an entry action"
    assert 4102 in session.card.codes, "REWARD_COMMANDED accompanies a delivery"


def test_a_session_strobes_the_outcome_marker_the_allocation_gives(tmp_path):
    """`Marker` 34-38 are `wl-preproc`'s and the framework's to emit -- a task
    declares an `Outcome`, never a marker. Without them a recording's trials have no
    outcomes, whatever else is in the stream. Each trial's is strobed just before its
    `TRIAL_END` (XC-155), and is the one the allocation gives its recorded outcome.

    **Read beside each `TRIAL_END`, not as every code below 256**, as it was until
    XC-155: the stream now carries each trial's number as payload words, and trial
    34's low word is 34, `TRIAL_CORRECT`'s value. Twenty trials put no payload word at
    33, so each `TRIAL_END` found here is one."""
    session = _session(_spec(tmp_path, trials=20))
    census = session.run()

    codes = session.card.codes
    markers = [codes[i - 1] for i, code in enumerate(codes) if code == TRIAL_END_CODE]
    assert len(markers) == sum(census.outcomes.values()) == 20
    assert set(markers) <= {34, 35, 36, 37, 38}
    assert markers == [
        session.allocation.outcomes[Outcome(row["outcome"])] for row in _trial_rows(session)
    ]


def test_a_session_never_stops_paying_an_animal_that_is_working(tmp_path):
    """**There is no fluid ceiling** (PI, 2026-09-06). A daily figure the session
    passes is a floor it cleared, not a limit it must stop at -- and a session that
    stopped there would be withholding fluid the animal earned."""
    spec = _spec(tmp_path, trials=200)
    spec.bounds = _bounds(daily_fluid=1.0)
    session = _session(spec)

    census = session.run()

    assert sum(census.outcomes.values()) == 200
    assert session.welfare.deliveries == census.outcomes[Outcome.CORRECT]
    assert session.welfare.shortfall() == 0.0


def test_a_session_reports_what_the_day_still_owes(tmp_path):
    """The number the session exists to hand a person at close: what to supplement."""
    spec = _spec(tmp_path, trials=20)
    spec.bounds = _bounds(daily_fluid=200.0)
    session = _session(spec)

    session.run()

    assert session.welfare.shortfall() == pytest.approx(
        200.0 - session.welfare.commanded
    )


def test_a_session_with_an_unknown_daily_total_still_pays_and_says_it_cannot_count(
    tmp_path,
):
    """Nothing came from the ELN at the open (wl.works unreachable, or nobody signed
    in to read it), so nobody knows what the animal has already had. Under a floor
    that must not stop the reward: an unknown day is a reporting failure, and the
    one thing it must not do is stop paying for work."""
    spec = _spec(tmp_path, trials=50)
    spec.already_delivered_today = None
    session = _session(spec)

    census = session.run()

    assert sum(census.outcomes.values()) == 50
    assert session.welfare.deliveries == census.outcomes[Outcome.CORRECT]
    assert session.welfare.shortfall() is None


def test_a_session_refuses_to_run_before_the_animal_is_out_of_its_cage(tmp_path):
    """**The refusal that makes the duration limit real** (PI, 2026-09-19). A rig
    session nobody marked has no start for the eight-hour clock, and running it
    against an assumed zero is how a limit gets disabled by forgetting rather than
    by deciding. `welfare.preflight` is what `run()` asks, so the rule has one
    home; `test_welfare.py` covers the refusal's own shape."""
    session = Session(_spec(tmp_path, trials=5), card=Card(), pump=Pump())
    session.head_fixed(at=session.wall_now())

    with pytest.raises(Exceeded, match="out of its cage"):
        session.run()


def test_a_head_fixed_session_refuses_to_run_before_the_animal_is_in_the_chair(
    tmp_path,
):
    """S8 §5.2's other preflight mark, kept -- **for the kind that declares it**
    (PI, 2026-09-20). Chair time stopped bounding the session on 2026-09-19 and did
    not stop being what `HEAD_FIXED`/`HEAD_RELEASED` record: a `RIG_FIXED` session
    with neither code in the stream has no record of a restraint that happened."""
    session = Session(
        _spec(tmp_path, trials=5),
        card=Card(),
        pump=Pump(),
        wall_clock=lambda: WALL_NOW,
    )
    session.left_cage(at=WALL_NOW)

    with pytest.raises(Exceeded, match="head-fixed"):
        session.run()


def test_a_chaired_session_runs_and_strobes_no_restraint_codes(tmp_path):
    """**Head-fixation is a property of the deployment, not of being on a rig** (PI,
    2026-09-20). A `RIG_CHAIRED` session runs with no head-fixation mark, is bounded
    by the same out-of-cage clock, and puts **neither 4128 nor 4129** in the stream --
    because it has no restraint to record, and a `HEAD_RELEASED` with no `HEAD_FIXED`
    before it would be a restraint record for restraint nothing marked.

    `run()` released the head unconditionally until this test existed, which would
    have strobed 4129 into exactly such a stream. The reference task needs a fixed head, so a
    chaired session runs its head-free copy."""
    spec = _spec(tmp_path, trials=5, task=str(_sessions.head_free_task(tmp_path / "task")))
    spec.deployment = Deployment.RIG_CHAIRED
    session = _session(spec)

    session.run()

    assert 4128 not in session.card.codes
    assert 4129 not in session.card.codes
    assert session.welfare.chair_seconds(session.wall_now()) is None, (
        "restrained and unmarked is ABSENT, never 0.00"
    )


def test_a_session_stops_at_its_out_of_cage_ceiling(tmp_path):
    """The session's one duration limit, and the only welfare ceiling that ends a
    session at all since `max_trials` went. Out of the cage, not in the chair: the
    clock started at `left_cage`, before head-fixation and before the first trial.

    A hundred trials rather than a thousand because the ceiling is the thing under
    test -- if it stops working, the block quota bounds what runs instead of a
    mutation sweep waiting for a timeout."""
    spec = _spec(tmp_path, trials=100)
    spec.bounds = _bounds(out_of_cage=2.0)
    session = _session(spec)

    census = session.run()

    assert sum(census.outcomes.values()) < 100
    assert "out_of_cage" in session.stopped_because


def test_putting_the_animal_back_in_its_cage_closes_the_sessions_clock(tmp_path):
    """**`run()` deliberately does not do this**, and that is the property under test.

    The limit is on an interval, not on a process (S8 §5.2 item 4): when the loop ends
    the animal is still in the chair, and the release, the unchairing and the walk back
    are all inside the eight hours. A `run()` that closed the clock itself would report
    a session as shorter than the animal's day actually was, every time. So the mark is
    the console's, and this drives it the way a console would.

    Found by a mutation sweep: `Session.returned_to_cage` was wired to `welfare` and
    called by nothing, which is `bounds.check_delivery`'s failure exactly -- a path that
    reads as present because it exists.

    It works **after** `run()` and not during it: `run()` releases the head as its last
    act, and `welfare.returned_to_cage` refuses while the animal is still recorded as
    head-fixed, so the whole loop is inside that refusal (see
    `test_the_console_cannot_freeze_the_clock_by_marking_the_animal_home_mid_session`)."""
    session = _session(_spec(tmp_path, trials=3))
    session.run()
    when_the_loop_ended = session.welfare.out_of_cage_seconds(session.wall_now())
    assert when_the_loop_ended > 0.0, "a session that took no time cannot test a clock"

    # **The walk back, which ruling 4 is about** (PI, 2026-09-20). The frames have
    # stopped, and so has this helper's wall, which follows them; the animal is
    # released, unchaired and walked back over the next ten minutes of *wall* time,
    # and the return is marked when it is actually home. Both ends of the interval
    # are wall instants, so the frames stopping no longer truncates it.
    wall = WALL_NOW + 600.0
    session.wall_clock = lambda: wall
    session.returned_to_cage(at=wall)

    closed = session.welfare.out_of_cage_seconds(WALL_NOW + 99_999.0)
    assert closed == pytest.approx(600.0), (
        "the clock did not close, so it would have run to the end of time"
    )
    assert closed > when_the_loop_ended, (
        "the release, the unchairing and the walk back are inside the eight hours, "
        "and marking the return on the frozen frame clock left every one of them out"
    )


def test_the_console_cannot_freeze_the_clock_by_marking_the_animal_home_mid_session(
    tmp_path,
):
    """**A session whose animal is recorded home is one whose limit cannot move.**

    Reproduced before it was fixed: marking the return mid-session froze
    `out_of_cage_seconds` at whatever it read, so `must_stop` answered `None` for the
    rest of a session that reported itself fully marked -- the missing-mark failure
    reached with both marks present. `run()` head-fixes before its first frame and
    releases after its last, so every pass of the loop is inside the refusal below."""
    session = _session(_spec(tmp_path, trials=3))

    with pytest.raises(Exceeded, match="head-fixed"):
        session.returned_to_cage(at=WALL_NOW)

    census = session.run()
    assert sum(census.outcomes.values()) == 3, "the refusal did not end the session"


def test_transport_and_chairing_count_toward_the_sessions_limit(tmp_path):
    """**The whole of Ruling 2, end to end through the session's own clock.**

    A departure marked at the moment the session starts makes out-of-cage time
    identical to chair time -- which is exactly the under-count the clock replaced
    chair time to remove, and which `wlx run` did, at the frame clock's zero, until a
    review caught it. Twenty minutes of transport and chairing here, and the limit
    counts every one of them while the restraint record counts none. Both are read
    on the wall since P4d-2a (spec §10).

    The eight-hour ceiling rather than `_bounds`' deliberately small backstop,
    because twenty minutes of transport is past an 800-second one -- which is
    `left_cage` refusing a session that starts outside its own limit, and is a
    different test (`test_welfare.py`)."""
    spec = _spec(tmp_path, trials=3)
    spec.bounds = _bounds(out_of_cage=28_800.0)
    session = _session(spec, left_cage_ago=1_200.0)

    session.run()

    out_of_cage = session.welfare.out_of_cage_seconds(session.wall_now())
    chair = session.welfare.chair_seconds(session.wall_now())
    assert out_of_cage == pytest.approx(chair + 1_200.0)
    assert session.welfare.left_cage_wall_at == WALL_NOW - 1_200.0, (
        "the mark must sit before the session started, or transport is free"
    )


def test_a_session_ends_on_its_block_quota_and_not_on_a_trial_ceiling(tmp_path):
    """PI, 2026-09-19: *"the max trials idea makes no sense to me"*. What ends a
    session of ordinary length is the plan running out -- the quota every condition
    carries -- and this is that, asserted where a trial ceiling used to be. A stale
    `max_trials` entry in the bounded config changes nothing, because nothing reads
    one."""
    spec = _spec(tmp_path, trials=30)
    spec.bounds.ceilings["max_trials"] = Ceiling(5.0, 5.0, "trials")
    session = _session(spec)

    census = session.run()

    assert sum(census.outcomes.values()) == 30
    assert session.stopped_because == "every block is finished"


def test_a_release_with_no_fixation_never_reaches_the_card(tmp_path):
    """**The console path, not the piece.** `welfare.head_released` refuses a release
    with nothing to release; this asserts the consequence that matters -- no `4129`
    in the stream -- through the object a console action would actually call.

    `Session.head_released` strobes the code straight after telling `welfare`, so a
    guard that let the call through would have put a `HEAD_RELEASED` into a stream
    with no `HEAD_FIXED` in it. `run()` never does this; a console action added to
    the panel would, which is the whole reason the guard exists.
    """
    session = Session(
        _spec(tmp_path, trials=5),
        card=Card(),
        pump=Pump(),
        wall_clock=lambda: WALL_NOW,
    )
    session.left_cage(at=WALL_NOW)

    with pytest.raises(Exceeded, match="nothing to release"):
        session.head_released(at=WALL_NOW + 10.0)

    assert 4129 not in session.card.codes, "the code must not reach the card"


def test_head_fixation_is_event_coded_at_both_ends(tmp_path):
    """S8 §5.2: restraint is the one welfare quantity with no hardware line, so the
    codes *are* its durable record and an offline reader recovers chair time from the
    sync box's capture of them. Chair time stopped bounding the session on 2026-09-19;
    that is why these two are still strobed."""
    session = _session(_spec(tmp_path, trials=5))
    session.run()

    codes = session.card.codes
    assert codes[0] == 4128, "HEAD_FIXED before anything else in the session"
    assert codes[-1] == 4129, "HEAD_RELEASED after the last trial"


# --- blocks -----------------------------------------------------------------


def _two_blocks() -> list[Block]:
    near = Condition("near", {"target_x": 5.0}, target=6)
    far = Condition("far", {"target_x": 12.0}, target=6)
    return [
        Block(name="near-far", conditions=[near, far]),
        Block(name="far-only", conditions=[Condition("far", {"target_x": 12.0}, target=4)]),
    ]


def test_a_session_runs_its_blocks_in_order_and_stops_when_they_are_done(tmp_path):
    """`taskd` never imported `scheduler`, so a session was a flat run of trials and
    blocks, quotas and criteria existed as a component nothing drove."""
    spec = _spec(tmp_path, trials=400, blocks=_two_blocks())
    session = _session(spec)

    census = session.run()

    assert session.stopped_because == "every block is finished"
    assert session.blocks_run == ["near-far", "far-only"]
    # Six each in the first block plus four in the second, all counted on completed
    # trials, so aborts add to the total without paying the debt.
    assert sum(census.outcomes.values()) >= 16


def test_a_settings_polar_value_is_recorded_wherever_a_value_is_and_reads_back(tmp_path):
    """The PI, 2026-10-20, "Both, polar first": a run whose setting holds a polar position
    (`task.Polar`, since true visual angle merged) writes it wherever a value is written -- its
    start row's layers and resolved values, each trial row's `params`, a live change's
    `parameter_changes.jsonl` row -- as its eccentricity and direction with its (x, y) beside them,
    where the run faulted writing its start row, a `Polar` not being JSON. A resume reads the
    record back as it reads any other."""
    from wl_xcon import resume
    from wl_xcon.geometry import polar_deg
    from wl_xcon.task import Polar

    path = _sessions.polar_task(tmp_path)
    link = _Drained({2: [SetParameter(name="target_pos", value=Polar(8.0, 45.0), by=Box("jake"))]})
    session = _session(_spec(tmp_path, task=str(path), trials=4, values={
        **_spec(tmp_path).values, "target_pos": Polar(8.0, 0.0)}), link=link)

    session.run()

    x, y = polar_deg(8.0, 45.0)
    right = {"eccentricity": 8.0, "direction": 0.0, "x": 8.0, "y": 0.0}
    oblique = {"eccentricity": 8.0, "direction": 45.0, "x": x, "y": y}
    start, _ = _runs(session)
    assert start["resolved"]["target_pos"] == start["layers"]["run"]["target_pos"] == right
    placed = [row["params"]["target_pos"] for row in _trial_rows(session)]
    assert placed[0] == right and placed[-1] == oblique
    assert all(value in (right, oblique) for value in placed)
    ((was, now),) = [(row["was"], row["now"]) for row in _parameter_changes(session)]
    assert (was, now) == (right, oblique)
    assert resume.read(session.directory, session.welfare.left_cage_wall_at).run_index == 0


def _is_at(entry: dict, x: float, y: float) -> None:
    """`entry` says it was at `(x, y)`, with that position's true eccentricity and direction by
    the PI's formulas (`_angles.true`), each to a billionth of a degree, the direction as the
    record writes it (`_angles.shown`: from 0° to 360°, none at the center; the PI, 2026-10-30)."""
    eccentricity, direction = _angles.true(x, y)
    assert (entry["x"], entry["y"]) == (pytest.approx(x, abs=1e-9), pytest.approx(y, abs=1e-9))
    assert entry["eccentricity"] == pytest.approx(eccentricity, abs=1e-9)
    shown = _angles.shown(eccentricity, direction)
    if shown is None:
        assert entry["direction"] is None
    else:  # read round the circle, so 359.99999999999994 and 0 are one direction
        assert 0.0 <= entry["direction"] < 360.0
        assert (entry["direction"] - shown + 180.0) % 360.0 - 180.0 == pytest.approx(0.0, abs=1e-9)


def test_each_trials_row_says_where_every_stimulus_it_showed_was_in_true_eccentricity_and_direction(
        tmp_path):
    """XC-399 (the PI, 2026-10-19, "Record both, tell wl-preproc"): each trial's row says where
    each stimulus it showed was -- its (x, y) and, beside them, its true eccentricity and direction,
    `atan(√(tan²x + tan²y))` and `atan2(tan y, tan x)`, never `√(x² + y²)` -- one entry for each
    `Show` and each `Update`, in order, with the frame it was first there. Off the axes the two
    differ: (20°, 20°) is 27.24° out, not 28.28°. A `Polar` is converted exactly, and an array's
    objects sit on their true circle about its center (STE-28). Run through the session, so a
    trial loop that drops what it drew, or a row that leaves it out, fails here."""
    path = _sessions.stimuli_task(tmp_path)
    near = dataclasses.replace(DIRECT, viewing_distance_cm=30.0)
    session = _session(_spec(tmp_path, task=str(path), trials=20, geometry=near))

    session.run()

    rows = _trial_rows(session)
    assert rows and any(row["shown"] for row in rows) and not all(row["shown"] for row in rows)
    for row in rows:
        entries = row["stimuli"]
        opening = entries[:4]
        assert [(e["name"], e["frame"]) for e in opening] == [
            ("fix", 1), ("corner", 1), ("oblique", 1), ("ring", 1)]
        fix, corner, oblique, ring = opening
        _is_at(fix, 0.0, 0.0)
        _is_at(corner, 20.0, 20.0)
        assert corner["eccentricity"] == pytest.approx(27.236313, abs=1e-6), "not 28.28"
        _is_at(oblique, *_angles.from_polar(10.0, 135.0))
        assert (oblique["eccentricity"], oblique["direction"]) == (
            pytest.approx(10.0, abs=1e-9), pytest.approx(135.0, abs=1e-9))
        _is_at(ring, -8.0, -6.0)
        expected = _angles.ring(-8.0, -6.0, 3.0, 30.0, 4)
        assert len(ring["objects"]) == 4
        for drawn, (x, y) in zip(ring["objects"], expected):
            _is_at(drawn, x, y)
            assert _angles.apart((drawn["x"], drawn["y"]), (-8.0, -6.0)) == pytest.approx(
                3.0, abs=1e-9)
        assert all("objects" not in e for e in (fix, corner, oblique))
        # The target appears, and `corner` moves, only on a trial that reached `stim_on`.
        if not row["shown"]:
            assert len(entries) == 4
            continue
        target, moved = entries[4:]
        assert (target["name"], moved["name"]) == ("target", "corner")
        assert target["frame"] == moved["frame"] > 1
        _is_at(target, VALUES["target_x"], VALUES["target_y"])
        _is_at(moved, *_angles.from_polar(12.0, -60.0))
        assert (moved["eccentricity"], moved["direction"]) == (
            pytest.approx(12.0, abs=1e-9), pytest.approx(300.0, abs=1e-9))
        assert [(e["kind"], e["changed"]) for e in (target, moved)] == [
            ("show", None), ("update", ["at"])]


def test_a_stimulus_whose_position_cannot_be_read_never_costs_a_trial_its_line(tmp_path):
    """The review of XC-399, I1, its probe: a cue placed by a setting the run left without a value,
    with no window on it, ran on every trial before its position was recorded. Since the PI's
    answer of 2026-10-30 ("Refuse to start"; XC-415) a run that would start so is refused
    (`test_a_run_whose_place_has_no_value_is_refused_before_it_starts`), so the record's guard is
    held here with what `wlx run` can still bind to the cue's setting: a number, which is no
    position (`wlx run --set cue_pos=5`; `wlx run` takes no pre-flight, XC-159). The record never
    loses a line: every trial that started has its line, every mL the trials commanded is on one,
    and the cue's entry has no position and says why."""
    path = _sessions.cue_task(tmp_path)
    session = _session(_spec(tmp_path, task=str(path), trials=8,
                             values={**VALUES, "cue_pos": 5.0}))

    session.run()

    rows = _trial_rows(session)
    starts = (session.directory / "trial_starts.jsonl").read_text().splitlines()
    assert session.stop_kind == "completed"
    assert len(rows) == len(starts) >= 8
    assert sum(row["fluid_ml"] for row in rows) == pytest.approx(session.welfare.commanded)
    assert session.welfare.commanded > 0
    for row in rows:
        (cue,) = [e for e in row["stimuli"] if e["name"] == "cue"]
        assert [cue[k] for k in ("eccentricity", "direction", "x", "y")] == [None] * 4
        assert cue["unresolved"].startswith("its position P(name='cue_pos') could not be read")
        assert cue["drawn"] is True


def test_a_run_whose_lines_hold_an_unresolved_stimulus_says_so_once_on_the_changes_feed(tmp_path):
    """The re-review of XC-399, its minor 5, under the PI's warnings over refusals: a stimulus the
    record cannot place is silent at the rig unless said, so the first trial whose line holds one
    puts one warning on the changes feed, naming the stimulus, the setting and how many of its
    entries were unresolved -- each once a run, never a trial, so a run of such trials is not a
    flood; a run whose lines resolve says nothing. The cue's setting holds a number, no position,
    as `wlx run --set` can bind (XC-159): a run that would start with it unset is refused (XC-415)."""
    path = _sessions.cue_task(tmp_path)
    session = _service_session(tmp_path)
    unread = {**VALUES, "cue_pos": 5.0}

    session.run(RunSpec(task=str(path), trials=3, seed=2, values=dict(unread)))
    session.run(RunSpec(task=str(path), trials=2, seed=3, values=dict(unread)))
    session.run(_run_spec(trials=2))

    (cue,) = [e for e in _trial_rows(session)[0]["stimuli"] if e["name"] == "cue"]
    assert cue["unresolved"].startswith("its position P(name='cue_pos') could not be read")
    said = [said for kind, by, _, said in session.controls
            if kind == "warning" and by is None and "could not resolve" in said]
    assert said == [
        f"trial 0's line could not resolve 1 stimulus entry: cue ({cue['unresolved']}); "
        "it is recorded so, null where unresolved, and each stimulus is said once a run for each "
        "reason",
    ] * 2
    assert len(_trial_rows(session)) >= 7


def test_each_new_unresolved_stimulus_is_said_once_a_run_and_a_repeat_is_not(tmp_path):
    """The scoped check of XC-399's second fix round: a later line can hold a different unresolved
    stimulus -- another condition leaving another setting without a value -- so the feed says each
    (stimulus, reason) once a run, naming what is new, and a repeat of one already said gives
    nothing. The run gives both settings a number, no position (as `wlx run --set` can, XC-159; a
    run that would start with either unset is refused, XC-415); a plan's first block sets the
    probe's, leaving the cue unread, and its second the cue's, leaving the probe."""
    path = _sessions.cue_task(tmp_path)
    text = path.read_text()
    for old, new in (
        ("            enter=[Show(FIX), Show(CUE), Mark(4096)],",
         "            enter=[Show(FIX), Show(CUE), Show(PROBE), Mark(4096)],"),
        ("\ndetection = Trial(\n",
         '\nPROBE = Stimulus("probe", at=P("probe_pos"), looks=Disc(size=0.5, '
         'color=Gray(P("fix_luminance"))))\n\ndetection = Trial(\n'),
        ('        Param("cue_pos", unit="deg", choices=(Polar(8.0, 0.0), Polar(8.0, 180.0))),\n',
         '        Param("cue_pos", unit="deg", choices=(Polar(8.0, 0.0), Polar(8.0, 180.0))),\n'
         '        Param("probe_pos", unit="deg", choices=(Polar(8.0, 90.0), Polar(8.0, -90.0))),\n'),
    ):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    path.write_text(text + (
        "\nfrom wl_xcon.task import Block, Condition, Plan\n"
        "TASK = _cue_dataclasses.replace(TASK, meanings={\n"
        "    **TASK.meanings, 'probe_pos': Meaning(NOT_DIFFICULTY, STIMULUS, note='a probe')},\n"
        "    plans={'two': Plan([\n"
        "        Block('cue unread', [Condition('probe set', {'probe_pos': Polar(8.0, 90.0)}, target=3)]),\n"
        "        Block('probe unread', [Condition('cue set', {'cue_pos': Polar(8.0, 0.0)}, target=3)])])})\n"))
    session = _session(_spec(tmp_path, task=str(path), plan="two", trials=400,
                             values={**VALUES, "cue_pos": 5.0, "probe_pos": 5.0}))

    session.run()

    rows = _trial_rows(session)
    unresolved = [{e["name"] for e in row["stimuli"] if e["unresolved"]} for row in rows]
    assert {frozenset(names) for names in unresolved} == {frozenset({"cue"}), frozenset({"probe"})}
    first_probe = next(row["index"] for row, names in zip(rows, unresolved) if "probe" in names)
    said = [said for kind, by, _, said in session.controls
            if kind == "warning" and by is None and "could not resolve" in said]
    assert [(text.split("'s line")[0], "cue (" in text, "probe (" in text) for text in said] == [
        ("trial 0", True, False), (f"trial {first_probe}", False, True)]
    assert "probe (its position P(name='probe_pos') could not be read" in said[1]


def _polar_planned(tmp_path, plans: str) -> Path:
    """`_sessions.polar_task`, its target window and target placed by `target_pos`, with `plans`
    (Python source for its plans dict)."""
    path = _sessions.polar_task(tmp_path)
    path.write_text(path.read_text() + (
        "\nfrom wl_xcon.task import Block, Condition, Plan\n"
        f"TASK = _polar_dataclasses.replace(TASK, plans={plans})\n"))
    return path


@pytest.mark.parametrize("case, said", [
    ("cue", "setting 'cue_pos' places the position of stimulus 'cue' as state 'await_fix' shows "
            "it and has no value: neither the task nor the run gives it one, and a stimulus "
            "placed by no value cannot be drawn, so the run does not start"),
    ("target", "setting 'target_pos' places the position of window 'target' and has no value: "
               "neither the task nor the run gives it one, and a window placed by no value cannot "
               "be judged, so the run does not start"),
    ("none", "setting 'target_x' places the x coordinate of window 'target' and the run's value "
             "of it is None, and a window placed by no value cannot be judged"),
    ("plan", "setting 'target_pos' places the position of window 'target' and has no value in "
             "condition 'far' of block 'b': neither the task, the run nor the condition gives it "
             "one"),
])
def test_a_run_whose_place_has_no_value_is_refused_before_it_starts(tmp_path, case, said):
    """XC-415 (the PI, 2026-10-30, asked whether a run whose stimulus is placed by a setting nobody
    gave a value should refuse to start: "Refuse to start"; "A stimulus that cannot be drawn is a
    case where the run cannot proceed"): a run that would start with a setting that places a window,
    a stimulus or an update holding no value -- one neither the task's starting values nor the run's
    give, as a whole position never is but by a plan's condition, or one given `None` -- is refused
    before it is numbered, strobed or written. `Session.run`'s refusal is the backstop for `wlx
    run`, which takes no pre-flight (XC-159), and for every caller; `wlx taskd`'s pre-flight refuses
    it first (`preflight.values`). Until then the run started: its stimulus could not be drawn,
    and its window raised when it was judged. A plan's run needs it given only where a condition
    playing the structure sets none."""
    if case == "cue":
        spec = _spec(tmp_path, task=str(_sessions.cue_task(tmp_path)), trials=4)
    elif case == "target":
        spec = _spec(tmp_path, task=str(_sessions.polar_task(tmp_path)), trials=4)
    elif case == "none":
        spec = _spec(tmp_path, trials=4, values={**VALUES, "target_x": None})
    else:
        path = _polar_planned(tmp_path, (
            '{"p": Plan([Block("b", [Condition("near", {"target_pos": Polar(8.0, 0.0)}, '
            'target=2), Condition("far", {}, target=2)])])}'))
        spec = _spec(tmp_path, task=str(path), plan="p", trials=400)
    session = _session(spec)
    before = list(session.card.codes)  # the head fixed, as `_session` marks it

    with pytest.raises(SystemExit) as refused:
        session.run()

    assert refused.value.code.startswith(f"task refused, run not started: {said}")
    assert session.run_index is None
    assert session.welfare.commanded == 0.0
    assert session.card.codes == before
    assert not (session.directory / "runs.jsonl").exists()
    assert not (session.directory / "trials.jsonl").exists()


def test_a_place_every_condition_playing_it_sets_needs_no_value_from_the_run(tmp_path):
    """XC-415: a whole position is given by a plan's conditions, so a plan whose every condition
    sets it runs with none given, to its end."""
    path = _polar_planned(tmp_path, (
        '{"p": Plan([Block("b", [Condition("near", {"target_pos": Polar(8.0, 0.0)}, target=2), '
        'Condition("far", {"target_pos": Polar(8.0, 45.0)}, target=2)])])}'))
    session = _session(_spec(tmp_path, task=str(path), plan="p", trials=400))

    session.run()

    assert session.stop_kind == "completed" and session.run_index == 0
    assert {row["params"]["target_pos"]["direction"] for row in _trial_rows(session)} == {0.0, 45.0}


def test_a_plain_run_is_not_refused_for_a_place_only_a_structure_it_never_plays_has(tmp_path):
    """The review of XC-415's fix, I1: a plain run plays its task's default structure alone
    (`Session._plan`, engine build C2b), so a cue placed by a setting nobody gave a value in
    another structure is never drawn, and the run starts. A whole position cannot be given by a
    starting value or by `wlx run --set`, so refusing it left the plain run of such a task no way
    to start. A plan whose condition playing that structure leaves the cue's setting unset is still
    refused, naming the condition; one that sets it runs."""
    path = _sessions.cued_task(tmp_path)

    plain = _session(_spec(tmp_path / "plain", task=str(path), trials=4))
    plain.run()
    cueing = _session(_spec(tmp_path / "cueing", task=str(path), plan="cueing", trials=400))
    cueing.run()
    unset = _session(_spec(tmp_path / "unset", task=str(path), plan="unset", trials=400))
    with pytest.raises(SystemExit) as refused:
        unset.run()

    assert (plain.stop_kind, plain.run_index, plain.blocks_run) == ("completed", 0, ["session"])
    assert (cueing.stop_kind, cueing.run_index) == ("completed", 0)
    assert refused.value.code == (
        "task refused, run not started: setting 'cue_pos' places the position of stimulus 'cue' as "
        "state 'await_fix' shows it and has no value in condition 'left' of block 'b': neither the "
        "task, the run nor the condition gives it one, and a stimulus placed by no value cannot be "
        "drawn, so the run does not start")
    assert unset.run_index is None and not (unset.directory / "runs.jsonl").exists()


@pytest.mark.parametrize("setting, place", [
    ("set_size", "the set size of the array of stimulus 'search' as state 'array_on' shows it"),
    ("array_eccentricity",
     "the ring radius of the array of stimulus 'search' as state 'array_on' shows it"),
])
def test_a_run_whose_arrays_objects_have_no_value_is_refused_before_it_starts(
        tmp_path, setting, place):
    """The review of XC-415's fix, M2 (the PI, 2026-10-30: "A stimulus that cannot be drawn is a
    case where the run cannot proceed"): `visual_search` with its set size, or its ring's radius,
    declared by choices and given no value passed its pre-flight, and the run started and faulted
    with `KeyError` as the array's world was built, after `RUN_START` and before any trial's line.
    It is refused before it starts, naming the setting and the array."""
    path = _sessions.search_by_choices(tmp_path, setting)
    given = {k: v for k, v in _sessions.SEARCH_VALUES.items() if k != setting}
    session = _session(_spec(tmp_path, task=str(path), trials=3, values=given))
    before = list(session.card.codes)

    with pytest.raises(SystemExit) as refused:
        session.run()

    assert refused.value.code == (
        f"task refused, run not started: setting {setting!r} gives {place} and has no value: "
        f"neither the task nor the run gives it one, and an array whose objects are placed by no "
        f"value cannot be drawn, so the run does not start")
    assert session.run_index is None and session.card.codes == before
    assert not (session.directory / "runs.jsonl").exists()


def test_a_settings_polar_value_reaches_the_console_polar_first_through_the_wire(tmp_path):
    """XC-401 (the PI, 2026-10-19, "Polar first, x-y allowed": the console shows eccentricity and
    direction first, with (x, y) beside them): the run above, whose setting holds a polar position
    and is changed live, publishes frames that cross the wire -- where a frame holding a `Polar`
    could not be encoded at all -- and the page's parameter card, its staged change, the changes
    feed's line and `wlx console` each show the position eccentricity and direction first, in the
    rig's words. Test the path: the session's own frames, through `encode` and `decode`,
    rendered."""
    from _frames import view

    from wl_xcon.cli import render
    from wl_xcon.link import decode, encode
    from wl_xcon.task import Polar
    from wl_xcon.web import fragments

    path = _sessions.polar_task(tmp_path)
    link = _Drained({2: [SetParameter(name="target_pos", value=Polar(8.0, 45.0), by=Box("jake"))]})
    session = _session(_spec(tmp_path, task=str(path), trials=4, values={
        **_spec(tmp_path).values, "target_pos": Polar(8.0, 0.0)}), link=link)

    session.run()

    frames = [decode(encode(frame)) for frame in link.published]
    right, oblique = "8° at 0° · (x, y) (8, 0)", "8° at 45° · (x, y) (5.675, 5.675)"
    shown = [row for frame in frames for row in frame.params if row.name == "target_pos"]
    assert shown[0].position == right and shown[-1].position == oblique
    assert {row.value for row in shown} == {None}
    staged = [(row.was, row.now) for frame in frames for row in frame.staged]
    assert staged and set(staged) == {(right, oblique)}
    (line,) = [control.said for control in frames[-1].controls if control.kind == "set"]
    assert line.startswith(f"target_pos {right} → {oblique}, from trial ")
    with_staged = next(frame for frame in frames if frame.staged)
    card = fragments(with_staged, view())["params"]
    assert f'<span class="pv">{right}</span>' in card and f"staged → {oblique}" in card
    assert f"target_pos {right} → {oblique}" in fragments(with_staged, view())["rt-changes"]
    assert f"  param: target_pos {oblique} " in render(frames[-1])
    assert f"  staged: target_pos {right} -> {oblique} " in render(with_staged)


def test_every_direction_reaches_the_record_and_the_console_from_0_to_360_and_none_at_the_center(
        tmp_path):
    """The PI, 2026-10-30, "0 to 360 everywhere" ("As tasks write it, e.g. 270. One form in the
    task, the console and the record") and "Empty at center" ("The record writes no direction at
    eccentricity 0, and the console shows only '0°'"). Test the path: a run whose target the task
    places at `Polar(8, -90)`, changed live to `Polar(8, 180)`, writes 270 and 180 wherever a value
    is written and in each stimulus's entry, where it wrote -90 before, and no direction for the
    fixation point at the center; and its own frames, through `encode` and `decode`, show 270 on
    the page's card, its staged change, the changes feed and `wlx console`."""
    from wl_xcon.cli import render
    from wl_xcon.link import decode, encode
    from wl_xcon.task import Polar
    from wl_xcon.web import fragments
    from _frames import view

    path = _sessions.polar_task(tmp_path)
    text = path.read_text()
    old = "choices=(Polar(8.0, 0.0), Polar(8.0, 45.0))"
    assert text.count(old) == 1
    path.write_text(text.replace(old, "choices=(Polar(8.0, -90.0), Polar(8.0, 180.0))"))
    link = _Drained({2: [SetParameter(name="target_pos", value=Polar(8.0, 180.0), by=Box("jake"))]})
    session = _session(_spec(tmp_path, task=str(path), trials=6, values={
        **_spec(tmp_path).values, "target_pos": Polar(8.0, -90.0)}), link=link)

    session.run()

    start, _ = _runs(session)
    assert start["resolved"]["target_pos"]["direction"] == 270.0
    ((was, now),) = [(row["was"], row["now"]) for row in _parameter_changes(session)]
    assert (was["direction"], now["direction"]) == (270.0, 180.0)
    rows = _trial_rows(session)
    assert [row["params"]["target_pos"]["direction"] for row in (rows[0], rows[-1])] == [
        270.0, 180.0]
    for row in rows:
        (fix,) = [e for e in row["stimuli"] if e["name"] == "fix"]
        assert (fix["eccentricity"], fix["direction"]) == (0.0, None)
        for target in (e for e in row["stimuli"] if e["name"] == "target"):
            want = row["params"]["target_pos"]["direction"]
            assert abs(target["direction"] - want) < 1e-9 and 0.0 <= target["direction"] < 360.0
    assert any(e["name"] == "target" for row in rows for e in row["stimuli"])
    frames = [decode(encode(frame)) for frame in link.published]
    down, left = "8° at 270° · (x, y) (0, -8)", "8° at 180° · (x, y) (-8, 0)"
    shown = [row.position for frame in frames for row in frame.params if row.name == "target_pos"]
    assert (shown[0], shown[-1]) == (down, left)
    with_staged = next(frame for frame in frames if frame.staged)
    assert f"staged → {left}" in fragments(with_staged, view())["params"]
    assert f"target_pos {down} → {left}" in fragments(with_staged, view())["rt-changes"]
    assert f"  staged: target_pos {down} -> {left} " in render(with_staged)
    assert f"  param: target_pos {left} " in render(frames[-1])


def test_a_settings_pair_position_reaches_the_console_polar_first_where_its_choices_declare_one(
        tmp_path):
    """XC-401's fix round (M2): a pair is a position only for a setting whose choices declare one
    (`review.declares_position`). The polar task with its target's choices written as (x, y)
    pairs: the session's own parameters carry each setting's choices, so its card, its staged
    change and the changes feed's line say the pair eccentricity and direction first -- (10°,
    10°) 14.002° out at 45°, not the 14.142° that `√(x² + y²)` gives -- through the wire."""
    from wl_xcon.link import decode, encode

    path = _sessions.polar_task(tmp_path)
    text = path.read_text()
    old = "choices=(Polar(8.0, 0.0), Polar(8.0, 45.0))"
    assert text.count(old) == 1
    path.write_text(text.replace(old, "choices=((8.0, 0.0), (10.0, 10.0))"))
    link = _Drained({2: [SetParameter(name="target_pos", value=(10.0, 10.0), by=Box("jake"))]})
    session = _session(_spec(tmp_path, task=str(path), trials=4, values={
        **_spec(tmp_path).values, "target_pos": (8.0, 0.0)}), link=link)

    session.run()

    frames = [decode(encode(frame)) for frame in link.published]
    right, oblique = "8° at 0° · (x, y) (8, 0)", "14.002° at 45° · (x, y) (10, 10)"
    shown = [row for frame in frames for row in frame.params if row.name == "target_pos"]
    assert (shown[0].position, shown[-1].position) == (right, oblique)
    staged = [(row.was, row.now) for frame in frames for row in frame.staged]
    assert staged and set(staged) == {(right, oblique)}
    (line,) = [control.said for control in frames[-1].controls if control.kind == "set"]
    assert line.startswith(f"target_pos {right} → {oblique}, from trial ")


def _target_appearances() -> tuple:
    """`tasks/fixation_detection.py`'s own choices for `target_appearance`, read from the task: its
    disc, then its square."""
    (param,) = [param for param in _load_task(Path("tasks/fixation_detection.py")).params
                if param.name == "target_appearance"]
    return param.choices


#: The reference task's disc as the record writes it (REC-27): its class and every field, the
#: contrast at its default included, and its luminance a reference to the setting by name, whose
#: value is the same line's `target_luminance`. Written out here, not computed by the code under
#: test, so a change to the form fails this file.
DISC_WRITTEN = {"class": "Disc", "fields": {
    "size": 1.0,
    "contrast": None,
    "color": {"class": "Gray", "fields": {
        "cd_m2": {"class": "P", "fields": {"name": "target_luminance"}}}},
}}
SQUARE_WRITTEN = {**DISC_WRITTEN, "class": "Square"}


def test_a_run_with_its_targets_appearance_chosen_runs_and_records_it_whole(tmp_path):
    """REC-27 (found 2026-10-28 by the XC-399 review): `fixation_detection` with its target's
    appearance set to its own disc choice faulted writing its run's start row, before the first
    strobe -- an appearance is not JSON -- so no trial ran. It runs to its end, and its start row's
    layers and resolved values and every trial line's `params` carry the disc as its class and
    every field, its luminance the setting it names, whose value is beside it."""
    disc, _ = _target_appearances()
    session = _session(_spec(tmp_path, trials=4, values={**VALUES, "target_appearance": disc}))

    session.run()

    assert session.stop_kind == "completed"
    start = _runs(session)[0]
    assert start["event"] == "start"
    assert start["resolved"]["target_appearance"] == DISC_WRITTEN
    assert start["layers"]["run"]["target_appearance"] == DISC_WRITTEN
    rows = _trial_rows(session)
    assert len(rows) == 4
    assert [row["params"]["target_appearance"] for row in rows] == [DISC_WRITTEN] * 4
    assert [row["params"]["target_luminance"] for row in rows] == [40.0] * 4


def test_a_live_switch_of_the_targets_appearance_is_recorded_and_the_run_goes_on(tmp_path):
    """REC-27: the switch `fixation_detection` advertises -- its target's appearance changed between
    trials -- ended the run at the next boundary, as its `parameter_changes.jsonl` row was written.
    Chosen live, from none to the disc and then to the square, each change's row names both
    values whole, the trial lines follow them, the run goes on to its end, and a resume reads the
    record back, since it reads no task setting's value."""
    from wl_xcon import resume

    disc, square = _target_appearances()
    link = _Drained({2: [SetParameter(name="target_appearance", value=disc, by=Box("jake"))],
                     4: [SetParameter(name="target_appearance", value=square, by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=6), link=link)

    session.run()

    assert session.stop_kind == "completed"
    assert [(row["name"], row["was"], row["now"]) for row in _parameter_changes(session)] == [
        ("target_appearance", None, DISC_WRITTEN),
        ("target_appearance", DISC_WRITTEN, SQUARE_WRITTEN),
    ]
    placed = [row["params"]["target_appearance"] for row in _trial_rows(session)]
    assert len(placed) == 6
    assert placed[0] is None and placed[-1] == SQUARE_WRITTEN and DISC_WRITTEN in placed
    assert resume.read(session.directory, session.welfare.left_cage_wall_at).run_index == 0


@pytest.mark.parametrize("source, said", [
    ("condition", "the value condition 'square' of block 'b' sets for 'target_appearance'"),
    ("choice", "choice 2 of setting 'target_appearance'"),
    ("run", "the run's value of 'target_appearance'"),
    ("staged", "the change to 'target_appearance' staged before the run"),
])
def test_a_value_the_record_cannot_write_faults_the_run_before_it_begins(
        tmp_path, monkeypatch, source, said):
    """REC-27; the appearance-record review's M2: a value the record refuses reached it only in the
    first row that held it -- a condition's, in its trial's line, after the trial ran and rewarded,
    so that trial's fluid was on no line and a resume would count it short; a choice set live, in
    its change row, ending the run; the run's own, in its start row, once the run was numbered.
    **Every value the run can record is tried in the record's own writer as the run starts**: its
    own values, a change staged before it, those its plan's conditions set and each setting's
    choices. One the record refuses faults the run before it is numbered, strobed or written, with
    a sentence naming where the value came from, and no fluid. Here the record refuses the
    reference task's square, as it refused every appearance before REC-27; `check` lets nothing in
    today that the record refuses, so this is the backstop for a value a later build lets in."""
    import wl_xcon.record as record

    _, square = _target_appearances()
    written = record._written

    def refusing(value):
        if value == square:
            raise TypeError("the record writes no Square value")
        return written(value)

    monkeypatch.setattr(record, "_written", refusing)
    values = {**VALUES, "target_appearance": square} if source == "run" else dict(VALUES)
    if source == "condition":
        path = _sessions.planned_task(tmp_path, (
            '{"shapes": Plan([Block("b", [Condition("square", {"target_appearance": '
            'Square(size=1.0, color=Gray(P("target_luminance")))}, target=3)])])}'))
        spec = _spec(tmp_path, task=str(path), plan="shapes", trials=400, values=values)
    else:
        spec = _spec(tmp_path, trials=4, values=values)
    session = _session(spec)
    if source == "staged":
        session.set("target_appearance", square, by=Box("jake"))
    before = list(session.card.codes)  # the head fixed, as `_session` marks it

    with pytest.raises(TypeError, match=re.escape(said)):
        session.run()

    assert session.run_index is None
    assert session.welfare.commanded == 0.0
    assert session.card.codes == before
    assert not (session.directory / "runs.jsonl").exists()
    assert not (session.directory / "trials.jsonl").exists()


def test_each_condition_plays_the_structure_it_names_and_its_row_says_which(tmp_path):
    """Engine spec §13.3 (the PI, 2026-10-07: "each condition names its own; interleaving them in a
    block is ordinary"; engine build C2b): each trial is built and run from its condition's
    structure, the task's default for one naming none, and its row names the structure played."""
    path = _sessions.planned_task(tmp_path, structures=(
        '{"detection": detection, "spent": _dataclasses.replace(detection, counting='
        '_dataclasses.replace(detection.counting, after_stimulus=SPENT))}'))
    task = _load_task(path)
    block = Block(name="mixed", conditions=[Condition("plain", {}, target=3),
                                            Condition("used", {}, target=3, structure="spent")])
    spec = _spec(tmp_path, task=str(path), trials=400, blocks=[block])
    subject = Subject(seed=1, hazards=spec.hazards, engagement=spec.engagement, lapse=spec.lapse)
    played = []

    def world(trial, values, index):
        played.append(trial)
        subject.new_trial()
        prepare(subject, trial, spec.frame_period, values)
        return subject

    session = _session(spec)
    session.world = world

    session.run()

    rows = _trial_rows(session)
    assert {(row["condition"], row["structure"]) for row in rows} == {
        ("plain", "detection"), ("used", "spent")}
    assert [trial.counting for trial in played] == [
        task.structures[row["structure"]].counting for row in rows]


def test_a_live_edit_wins_over_a_conditions_value_and_its_rows_say_so(tmp_path):
    """Engine spec §14.7 (§17.1's order: the task's start, the run's value, the condition's, a live
    edit): "A live edit to a value a condition sets wins, and the trial still counts toward its
    condition", the trial table carrying an "overridden" flag. A value the condition does not set
    is overridden by nothing; before the edit the condition's value holds."""
    link = _Drained({3: [SetParameter(name="target_x", value=12.0, by=Box("jake"))]})
    spec = _spec(tmp_path, trials=400, blocks=[
        Block(name="b", conditions=[Condition("near", {"target_x": 5.0}, target=6)])])
    session = _session(spec, link=link)

    session.run()

    rows = _trial_rows(session)
    assert [(row["params"]["target_x"], row["overridden"]) for row in rows[:3]] == [
        (5.0, [])] * 3
    assert {(row["params"]["target_x"], tuple(row["overridden"])) for row in rows[3:]} == {
        (12.0, ("target_x",))}
    assert {row["condition"] for row in rows} == {"near"}
    assert session.stopped_because == "every block is finished"


def test_setting_a_value_back_to_the_conditions_does_not_hand_control_back(tmp_path):
    """The engine C2b plan's Appendix B, item 1, confirmed by the PI on 2026-10-19: "setting the
    value back does not hand control back to the condition; it stays yours until the run ends"
    (the final review, T4). A live edit, then the value set back to the condition's own: every row
    after the edit still names the value overridden, the condition's value and the person's now
    the same."""
    link = _Drained({3: [SetParameter(name="target_x", value=12.0, by=Box("jake"))],
                     6: [SetParameter(name="target_x", value=5.0, by=Box("jake"))]})
    spec = _spec(tmp_path, trials=400, blocks=[
        Block(name="b", conditions=[Condition("near", {"target_x": 5.0}, target=9)])])
    session = _session(spec, link=link)

    session.run()

    rows = [(row["params"]["target_x"], row["overridden"]) for row in _trial_rows(session)]
    assert rows[:3] == [(5.0, [])] * 3
    edited = rows[3:].index((5.0, ["target_x"]))
    assert edited >= 1 and rows[3:3 + edited] == [(12.0, ["target_x"])] * edited
    assert rows[3 + edited:] == [(5.0, ["target_x"])] * (len(rows) - 3 - edited)
    assert [row["now"] for row in _parameter_changes(session)] == [12.0, 5.0]


def test_a_live_edits_feed_line_names_the_conditions_it_now_overrides(tmp_path):
    """The engine C2b plan's science review, I5: the edit's line on the changes feed names the
    conditions it overrides -- every condition of the run's blocks that sets the value -- and an
    edit of a value no condition sets names none. Since engine build C3 the console's cards and
    staged rows name them too (telemetry schema 19), and the line stays (TSK-19), saying the edit
    overrides them until it is handed back (the PI, 2026-10-30, Q7a)."""
    link = _Drained({1: [SetParameter(name="target_x", value=12.0, by=Box("jake")),
                         SetParameter(name="target_y", value=2.0, by=Box("jake"))]})
    spec = _spec(tmp_path, trials=400, blocks=[
        Block(name="b", conditions=[Condition("near", {"target_x": 5.0}, target=2),
                                    Condition("far", {"target_x": 9.0}, target=2)])])
    session = _session(spec, link=link)

    session.run()

    assert [said for kind, _, _, said in session.controls if kind == "set"] == [
        "target_x its conditions → 12.00, from trial 1; until handed back it overrides what conditions "
        "near, far set or draw",
        "target_y 0.00 → 2.00, from trial 1",
    ]


def test_each_trial_records_the_condition_it_actually_ran(tmp_path):
    """S8 §3.3: the complete resolved parameter set per trial, not a pointer to "the
    config". A condition's overrides are exactly what a pointer would lose."""
    spec = _spec(tmp_path, trials=400, blocks=_two_blocks())
    _session(spec).run()

    rows = [
        json.loads(line)
        for line in (
            tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl"
        ).read_text().splitlines()
    ]

    positions = {row["params"]["target_x"] for row in rows}
    assert positions == {5.0, 12.0}
    assert {row["condition"] for row in rows} == {"near", "far"}
    assert {row["block"] for row in rows} == {"near-far", "far-only"}


def test_a_criterion_block_ends_once_its_criterion_and_its_target_both_hold(tmp_path):
    """The transition S8 §1 calls a length rule. A block ends once its criterion is met and
    its target is used up -- a minimum (the PI, 2026-10-18) -- and the session moves on
    rather than ending. A criterion its target's 10 trials cannot meet, over 15 answers, keeps
    the shaping block going past them (the controller's ruling M7)."""
    blocks = [
        Block(
            name="shaping",
            conditions=[Condition("only", {}, target=10)],
            criterion=(0.2, 15),
            counting=EVERY_TRIAL,
        ),
        Block(name="test", conditions=[Condition("only", {}, target=5)]),
    ]
    spec = _spec(tmp_path, trials=400, blocks=blocks)
    session = _session(spec)

    session.run()

    assert session.blocks_run == ["shaping", "test"]
    assert session.stopped_because == "every block is finished"
    assert sum(row["block"] == "shaping" for row in _trial_rows(session)) > 10


def test_each_trial_row_says_what_it_did_to_its_count_and_whether_its_stimulus_appeared(tmp_path):
    """Engine spec §16.1-16.2, §16.4: a block counted by the reference task's own table -- no
    response a miss, counted; a fixation break owed -- and every row says which, and whether the
    target appeared (the trial entered `stim_on`, the state its table names)."""
    block = Block(name="b", conditions=[Condition("c", {}, target=30)])
    session = _session(_spec(tmp_path, trials=400, blocks=[block]))

    session.run()

    rows = _trial_rows(session)
    said = {(row["outcome"], row["counting"], row["shown"]) for row in rows}
    assert ("correct", "counted", True) in said
    for kind in ("no_response", "no_fixation", "fixation_break"):
        assert any(row["outcome"] == kind for row in rows), f"no {kind} row at this seed"
    assert all(row["counting"] == "counted" for row in rows if row["outcome"] == "no_response")
    assert all((row["counting"], row["shown"]) == ("owed", False)
               for row in rows if row["outcome"] in ("no_fixation", "fixation_break"))
    assert sum(row["counting"] == "counted" for row in rows) == 30


def test_whether_a_trials_stimulus_appeared_is_read_from_the_state_its_table_names():
    """The PI, 2026-10-13, "Task names it, required": "A cued task names the cue step." A trial that
    ended in its cue's state presented something, whatever its reaction time's state; one whose
    table names a later state had not. A structure with no table -- a test's, since the load-time
    check refuses one in a task -- counts every trial as shown."""
    from wl_xcon import taskd

    cue = Trial(start="cue", states=[State("cue", go=[On(After(0.1), "go")]),
                                     State("go", go=[On(After(0.1), Outcome.CORRECT)])],
                counting=Counting(after_stimulus=OWED, appears="cue"))
    later = dataclasses.replace(cue, counting=Counting(after_stimulus=OWED, appears="go"))
    broke_in_cue = SimpleNamespace(visited=("cue",))

    assert taskd._appeared(cue, broke_in_cue) and not taskd._appeared(later, broke_in_cue)
    assert taskd._appeared(dataclasses.replace(cue, counting=None), broke_in_cue)


def test_each_repeat_row_names_the_trial_it_shows_again_and_its_predecessor(tmp_path):
    """Engine spec §16.3-16.4: a repeat's row names the trial it shows again -- the same condition,
    owed -- at least two trials before it unless it came at once; every row names the condition of
    the trial before it in its block, the first none."""
    block = Block(name="b", conditions=[Condition(n, {"target_x": x}, target=8)
                                         for n, x in (("near", 5.0), ("far", 12.0), ("mid", 8.0))])
    session = _session(_spec(tmp_path, trials=400, blocks=[block]))

    session.run()

    rows = _trial_rows(session)
    by_index = {row["index"]: row for row in rows}
    repeats = [row for row in rows if row["repeat_of"] is not None]
    assert repeats, "the seed gives the block a repeat"
    for row in repeats:
        shown_again = by_index[row["repeat_of"]]
        assert (shown_again["condition"], shown_again["counting"]) == (row["condition"], "owed")
        assert (row["index"] - row["repeat_of"] == 1) == row["at_once"]
    assert [row["previous"] for row in rows] == [None] + [row["condition"] for row in rows[:-1]]


def test_a_flat_run_counts_a_detection_tasks_miss_as_an_answer(tmp_path):
    """The PI's decision 6, 2026-10-11: "'No response' in both detection tasks is a miss (counts,
    used up)". A flat run counts by `EVERY_TRIAL`, which spends a no response; the structure
    withholds, so the miss is an answer, counted, never an abort."""
    session = _session(_spec(tmp_path, trials=400))

    session.run()

    misses = [row for row in _trial_rows(session) if row["outcome"] == "no_response"]
    assert misses, "no miss at this seed"
    assert all(row["counting"] == "counted" for row in misses)


def test_a_drummed_blocks_rows_say_which_trials_were_drummed(tmp_path):
    """The PI, 2026-10-11: drumming is recorded. A block that declares it repeats every trial that
    is not correct at once; each such row is followed by its drum, which names it, and every row of
    the block says drumming was on."""
    block = Block(name="drill", conditions=[Condition("c", {}, target=20)], drum=True)
    session = _session(_spec(tmp_path, trials=400, blocks=[block]))

    session.run()

    rows = _trial_rows(session)
    assert {row["drumming"] for row in rows} == {"block"}
    assert [row["outcome"] for row in rows].count("correct") == 20
    for before, row in zip(rows, rows[1:]):
        assert row["drummed"] == (before["outcome"] != "correct")
        if row["drummed"]:
            assert (row["repeat_of"], row["at_once"]) == (before["index"], True)
    assert any(row["drummed"] for row in rows), "the seed gives the block a trial not correct"


def test_a_drummed_trial_that_fails_ten_tries_in_a_row_is_said_on_the_console(
        tmp_path, monkeypatch):
    """The PI, 2026-10-12, "After 10 in a row": "A warning on the console after 10 failed tries in a
    row" of one drummed trial, naming it; drumming goes on, and every try is recorded as it was."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def wrong_ten_times(*args, **kwargs):
        calls.append(None)
        result = real(*args, **kwargs)
        if len(calls) > 10:
            return result
        return dataclasses.replace(result, outcome=Outcome.WRONG_TARGET)

    monkeypatch.setattr(taskd, "run_trial", wrong_ten_times)
    block = Block(name="drill", conditions=[Condition("c", {}, target=2)], drum=True)
    session = _session(_spec(tmp_path, trials=400, blocks=[block]))

    session.run()

    rows = _trial_rows(session)
    warned = [said for kind, by, _, said in session.controls if kind == "warning" and by is None]
    assert warned == ["c has failed 10 tries in a row under drumming, the last trial 9; drumming "
                      "goes on: clear one moves past it once clear is switched on, stop drumming "
                      "ends it"]
    assert [row["outcome"] for row in rows[:10]] == ["wrong_target"] * 10
    assert [row["drummed"] for row in rows[:11]] == [False] + [True] * 10
    assert session.stop_kind == "completed"


def test_a_runs_end_row_records_each_conditions_counts_a_drummed_trial_one_trial(tmp_path):
    """The PI, 2026-10-18: "200 trials; drummed repeats inside them", and each condition's trials
    and presentations, right and wrong answers and right first time, what it owes, its repeats, the
    trials moved past and its drummed tries are "written into the run's end record as well". The
    end row's `trials` counts trials and its `presentations` its lines (the controller's ruling
    M5). The detection task withholds, so a miss is a wrong answer."""
    block = Block(name="drill", conditions=[Condition("c", {}, target=20)], drum=True)
    session = _session(_spec(tmp_path, trials=400, blocks=[block]))

    session.run()

    rows = _trial_rows(session)
    (end,) = [row for row in _runs(session) if row["event"] == "end"]
    (counts,) = end["conditions"]
    wrong = {o.value for o in ANSWERS - RIGHT} | {"no_response"}
    assert (counts["block"], counts["condition"], counts["trials"], counts["owed"]) == (
        "drill", "c", 20, 0)
    assert counts["presentations"] == len(rows) == end["presentations"]
    assert end["trials"] == 20 and counts["failing"] == 0
    assert counts["drummed"] == sum(row["drummed"] for row in rows) > 0
    assert (counts["right"], counts["wrong"]) == (20, sum(row["outcome"] in wrong for row in rows))
    assert counts["right_first"] == sum(row["outcome"] == "correct" and not row["drummed"]
                                        for row in rows)
    assert (counts["repeats"], counts["moved_past"], counts["possible_avoidance"]) == (0, 0, False)


def test_a_trial_that_faults_is_in_neither_the_end_rows_counts_nor_its_conditions(
        tmp_path, monkeypatch):
    """The controller's ruling M5: a trial that faulted has no line, so it is counted in neither
    the end row's `presentations` and `trials` nor its condition's. Here a trial's first try and
    three drummed tries fail, and the fifth try faults."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def wrong_then_a_fault(*args, **kwargs):
        calls.append(None)
        if len(calls) == 5:
            raise RuntimeError("the card stopped answering")
        return dataclasses.replace(real(*args, **kwargs), outcome=Outcome.WRONG_TARGET)

    monkeypatch.setattr(taskd, "run_trial", wrong_then_a_fault)
    block = Block(name="drill", conditions=[Condition("c", {}, target=20)], drum=True)
    session = _session(_spec(tmp_path, trials=400, blocks=[block]))

    with pytest.raises(RuntimeError, match="the card stopped answering"):
        session.run()

    (end,) = [row for row in _runs(session) if row["event"] == "end"]
    (counts,) = end["conditions"]
    assert (end["stop_kind"], len(_trial_rows(session))) == ("fault", 4)
    assert (end["trials"], end["presentations"]) == (1, 4)
    assert (counts["trials"], counts["presentations"], counts["drummed"]) == (1, 4, 3)
    # The fifth try is in flight, so the trial has failed four in a row (`next_trial` cleared the
    # drum at its draw).
    assert counts["failing"] == 4


def test_a_drum_failing_as_its_run_is_stopped_is_on_the_end_row(tmp_path, monkeypatch):
    """The controller's ruling M6: `failing`, the failed tries in a row of a trial being drummed,
    is on the end row's `conditions` too (decision 16: "all of them"): a run a person stops while
    a trial has failed five tries."""
    from wl_xcon import taskd

    real = taskd.run_trial

    def wrong(*args, **kwargs):
        return dataclasses.replace(real(*args, **kwargs), outcome=Outcome.WRONG_TARGET)

    monkeypatch.setattr(taskd, "run_trial", wrong)
    block = Block(name="drill", conditions=[Condition("c", {}, target=20)], drum=True)
    link = _Drained({6: [Stop(by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=[block]), link=link)

    session.run()

    (end,) = [row for row in _runs(session) if row["event"] == "end"]
    (counts,) = end["conditions"]
    assert (end["stop_kind"], end["trials"], end["presentations"]) == ("operator", 1, 5)
    assert (counts["failing"], counts["drummed"]) == (5, 4)


def test_the_strips_counts_carry_each_levels_drummed_tries(tmp_path):
    """The PI, 2026-10-18, "Show both": the strip's counts at the session, the task, the run and the
    block carry their drummed tries and the right ones among them (telemetry schema 16), so the
    page shows right first time beside right per presentation."""
    block = Block(name="drill", conditions=[Condition("c", {}, target=20)], drum=True)
    session = _session(_spec(tmp_path, trials=400, blocks=[block]))
    seen = []
    session.observe = lambda *_: seen.append(session.performance)

    session.run()

    rows = _trial_rows(session)
    drummed = sum(row["drummed"] for row in rows)
    right = sum(row["drummed"] and row["outcome"] == "correct" for row in rows)
    last = seen[-1]
    assert drummed > 0 and (last.run.drummed, last.run.right_drummed) == (drummed, right)
    assert (last.session.drummed, last.task.drummed, last.block.drummed) == (drummed,) * 3


def test_a_drummed_run_of_20_trials_shows_20_trials_and_its_presentations_beside(tmp_path):
    """The PI, 2026-10-18, "200 trials; drummed repeats inside them" -- "The console would show
    both: trials (200) and presentations (e.g. 260)" (the controller's ruling I1): a plain run of
    20 trials, drummed from its start, is 20 trials and more presentations, on the page and on
    /health, through the wire."""
    from _frames import ENDPOINT, view

    from wl_xcon.health import readings
    from wl_xcon.link import decode, encode
    from wl_xcon.web import fragments

    link = _Drained({1: [Drum(scope="run", by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=20), link=link)

    session.run()

    rows = _trial_rows(session)
    last = decode(encode(link.published[-1]))
    work = fragments(last, view())["rt-work"]
    values = {row["key"]: row["value"] for row in readings(
        last, frame_age_s=1.0, stale_after_s=30.0, rejected=None, endpoint=ENDPOINT)}
    assert len(rows) > 20 and (last.trials, last.trial_index) == (20, len(rows))
    assert (f'<span class="big">20</span><span class="unit">trials · {len(rows)} presentations'
            f'</span>') in work
    assert (values["trials"], values["presentations"]) == ("20", str(len(rows)))


def test_a_runs_end_row_records_each_shortfall_its_cap_forgave(tmp_path):
    """Engine spec §16.6: the shortfall is recorded, on the run's end row, flagged as possible
    avoidance. A block whose own table allows no repeat forgives a condition's debt at its first
    owed trial: the row names the block, the condition, the trials forgiven and the trial after
    which they were, an owed one."""
    table = Counting(after_stimulus=OWED, withholding=True, cap=0)
    block = Block(name="b", counting=table,
                  conditions=[Condition(n, {"target_x": x}, target=10)
                              for n, x in (("near", 5.0), ("far", 12.0))])
    session = _session(_spec(tmp_path, trials=400, blocks=[block]))

    session.run()

    (end,) = [row for row in _runs(session) if row["event"] == "end"]
    rows = {row["index"]: row for row in _trial_rows(session)}
    assert end["shortfalls"], "the seed breaks on a condition"
    for short in end["shortfalls"]:
        assert (short["block"], short["because"], short["possible_avoidance"], short["by"]) == (
            "b", "cap", True, None)
        assert rows[short["after_trial"]]["condition"] == short["condition"]
        assert rows[short["after_trial"]]["counting"] == "owed"
    assert session.stopped_because == "every block is finished"


def test_a_session_without_blocks_runs_one_of_its_declared_length(tmp_path):
    """The flat session is the block session with one block, not a second code path.
    Two loops would be two places for the ceilings to be checked differently."""
    session = _session(_spec(tmp_path, trials=12))

    census = session.run()

    assert sum(census.outcomes.values()) == 12
    assert session.blocks_run == ["session"]


# --- the live parameter path ------------------------------------------------


def test_a_live_write_is_staged_and_applied_at_a_trial_boundary(tmp_path):
    """S8 §3.2: staged, then applied atomically in the ITI. Never mid-trial -- a
    parameter that changed under a running trial makes that trial's record a
    description of neither value."""
    session = _session(_spec(tmp_path, trials=4))
    session.set("fix_hold", 0.5, by=Box("console"))

    assert session.spec.values["fix_hold"] == 0.3, "not until the boundary"

    session.run()

    rows = [
        json.loads(line)
        for line in (
            tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl"
        ).read_text().splitlines()
    ]
    assert rows[0]["params"]["fix_hold"] == 0.5


def test_a_live_write_is_recorded_with_its_origin(tmp_path):
    """One validated write path whatever the origin, and the actor recorded -- half
    a guarantee otherwise (S8 §3.3). The row as the change log writes it since engine build C3
    (XC-288 §3.4): its change id, kind, instant, first trial and meaning beside them."""
    from wl_xcon.record import _local

    session = _session(_spec(tmp_path, trials=4))
    session.set("fix_hold", 0.5, by=Box("console"))

    session.run()

    changes = [
        json.loads(line)
        for line in (
            tmp_path / "2027-01-14_01" / "xcon" / "parameter_changes.jsonl"
        ).read_text().splitlines()
    ]
    assert changes == [
        {
            "change": 1, "kind": "set", "sequence": 1, "name": "fix_hold", "was": 0.3,
            "now": 0.5, "by": {"kind": "box", "name": "console"}, "at": WALL_NOW,
            "at_local": _local(WALL_NOW), "trial_number": 1, "run": 0,
            "meaning": {"kind": "clear-cut", "role": "criterion", "raising": "harder",
                        "relative_to": None, "went": "harder", "step": 0.2},
            "offered": [], "odds": None, "event_code": 4130,
        }
    ]


def test_a_live_write_past_a_parameters_declared_bound_is_refused_with_its_reason(tmp_path):
    """The declaration S8 §3.1 turns into validation. From XC-352's D2 (the PI, 2026-10-11) a value
    outside its range was staged with a warning when nothing broke; **since the console settings
    plan's Task 4 every declared bound is a hard limit** (the PI, 2026-11-16, "Hard limits only
    where impossible"), so `set`, unchanged, refuses it through `_beyond_range` with the limit's
    reason -- here the state's 10 s a hold cannot outlast -- whether or not a record is open,
    nothing staged and no warning written."""
    said = ("'fix_hold' at 12 is refused, and the previous value stands: past-limit: 'fix_hold' at "
            "12 s is above its 10: the state ends at 10 s, so a longer hold cannot finish")
    unopened = _session(_spec(tmp_path / "unopened", trials=4))
    with pytest.raises(Exceeded) as refused:
        unopened.set("fix_hold", 12.0, by=Box("console"))
    assert str(refused.value) == said
    session = _session(_spec(tmp_path / "opened", trials=4))
    session.open()

    with pytest.raises(Exceeded) as refused:
        session.set("fix_hold", 12.0, by=Box("console"))

    assert str(refused.value) == said
    assert not session.staged and _warned(session) == []


def test_a_live_wait_longer_than_any_the_task_declares_is_staged_with_its_warning(tmp_path):
    """The plan's call 4, answered by the PI on 2026-10-12: "Allow, with a warning". A stop, a
    pause and the out-of-cage limit are heard between trials. **Since the console settings plan's
    Task 4** a value past a declared highest is refused (`past-limit`), so the warning is a wait's
    with no highest, set longer than any the task's own starting values give (the planner's call):
    `fix_acquisition` open above, from 4 s, set to 60 s live -- past the 10 s the task's longest
    wait is -- is staged with that warning, accepted by who sent it (`Session._laid_out`); on a
    task that declares its 10 s as the highest, 60 s is refused. (The reference task declares none
    since the console settings plan's Task 5, so it is the open one here.)"""
    path = tmp_path / "open_wait.py"
    text = fixture_text("fixation_detection")
    old = '        Param("fix_acquisition", unit="s", low=0.0, start=4.0),'
    assert text.count(old) == 1
    path.write_text(text)
    capped_path = tmp_path / "capped_wait.py"
    capped_path.write_text(text.replace(old, '        Param("fix_acquisition", unit="s", low=0.0, '
                                             'high=10.0, start=4.0, why="a stand-in"),'))
    link = Simulated()
    link.queue(SetParameter(name="fix_acquisition", value=60.0, by=Box("jake")))
    session = _session(_spec(tmp_path / "open", trials=2, task=str(path)), link=link)
    capped = Simulated()
    capped.queue(SetParameter(name="fix_acquisition", value=60.0, by=Box("jake")))
    refused = _session(_spec(tmp_path / "capped", trials=2, task=str(capped_path)), link=capped)

    session.run()
    refused.run()

    assert session.refusals == [] and session.spec.values["fix_acquisition"] == 60.0
    (row,) = _warned(session)
    assert (row["code"], row["how"], row["by"]) == (
        "longer-than-declared", "set", {"kind": "box", "name": "jake"})
    assert row["detail"].startswith(
        "'fix_acquisition' at 60 s is a wait longer than any the task declares (its longest, 10 s)")
    (refusal,) = refused.refusals
    assert "past-limit: 'fix_acquisition' at 60 s is above its 10" in refusal[2]


def test_a_live_write_to_an_undeclared_parameter_is_refused(tmp_path):
    """A typo must not become a parameter. `fix_hld` accepted silently is a session
    running the old value while the console shows the new one."""
    session = _session(_spec(tmp_path, trials=4))

    with pytest.raises(Exceeded, match="fix_hld"):
        session.set("fix_hld", 0.5, by=Box("console"))


def test_a_live_write_to_a_welfare_bounded_value_goes_through_its_ceiling(tmp_path):
    """Reward volume is the parameter most often adjusted mid-session and the one
    where a slip is a dose. The console may move it; it may not move it past the
    ceiling, and the two paths are the same path.

    **Refused when it is offered, applied at the next trial boundary** (PI,
    2026-09-19). The ceiling is checked here, in this call, so a person hears about
    a refusal while still looking at the console; the assignment belongs to
    `_apply_staged`, so a trial already under way is never re-priced.
    `test_a_welfare_bounded_change_applies_at_the_next_boundary_like_any_other` is
    the other half of that, through the loop rather than through this method.
    """
    session = _session(_spec(tmp_path, trials=4))

    session.set("reward_correct", 0.30, by=Box("console"))
    assert session.spec.bounds.value("reward_correct") == 0.15, (
        "the value moved as the command was offered rather than at the boundary"
    )
    assert session.staged[-1] == (
        "reward_correct", 0.15, 0.30, Box("console"), True, "set", (), False, "", None, ())

    with pytest.raises(Exceeded, match="reward_correct"):
        session.set("reward_correct", 0.90, by=Box("console"))


def test_a_parameter_change_is_strobed_so_the_discontinuity_is_on_the_clock(tmp_path):
    """P16. The `PARAM_CHANGE` escape carrying a sequence number is still what is
    wanted and is still unagreed by `wl-preproc`; until it exists a code in our own
    range puts the *timing* of the discontinuity in the stream, with the values in
    the session record beside it."""
    session = _session(_spec(tmp_path, trials=4))
    session.set("fix_hold", 0.5, by=Box("console"))

    session.run()

    assert 4130 in session.card.codes


def test_a_session_refuses_a_bounded_config_belonging_to_another_subject(tmp_path):
    """Running subject A against subject B's ceilings is a dose error with a
    plausible-looking session behind it, and nothing downstream would show it: every
    trial row says A while every limit came from B."""
    spec = _spec(tmp_path, trials=5)
    spec.bounds = Bounds(subject="B", ceilings=dict(_bounds().ceilings))

    with pytest.raises(Exceeded, match="'A'.*'B'"):
        Session(spec, card=Card(), pump=Pump())


# --- the console link --------------------------------------------------------


def test_a_session_publishes_one_frame_per_trial_then_two_when_it_stops(tmp_path):
    """One entry before each trial runs, plus two more at the close: `run()`
    publishes at the top of every pass through `while True:`, and the pass where the
    session finds its plan finished and stops -- without drawing a sixth trial -- is
    such a pass too, published once before the stop is known (`must_stop`/
    `scheduler.finished` sit *below* that publish) and once more right after, so the
    very last frame names the reason (`publish()` in `run()`). Both final frames
    share `trial_index=5`, one index past the last trial that actually ran; see
    `test_the_last_telemetry_names_a_welfare_ceilings_reason` for the reason itself."""
    link = Simulated()
    spec = _spec(tmp_path, trials=5)
    session = _session(spec, link=link)

    session.run()

    assert [t.trial_index for t in link.published] == [0, 1, 2, 3, 4, 5, 5]


def test_a_queued_commands_staged_value_is_visible_before_it_applies(tmp_path):
    """The load-bearing ordering, made to fail if it moves. The drain happens after
    `_apply_staged()`, so a command offered at one boundary is staged and visible in
    that same boundary's telemetry (S9a §8's live change feed) but does not land
    until the *next* one. Move the drain above `_apply_staged()` and this fails two
    ways at once: the first published frame's `staged` reads empty, since nothing
    else ever populates `Telemetry.staged`, and trial 0 runs under the *new* value
    instead of the old one, because staging and applying would happen in the same
    pass rather than a boundary apart."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    link.queue(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))

    session.run()

    staged = link.published[0].staged
    assert len(staged) == 1
    assert staged[0].name == "fix_hold"
    assert staged[0].now == 0.4

    rows = [
        json.loads(line)
        for line in (session.directory / "trials.jsonl").read_text().splitlines()
    ]
    assert rows[0]["params"]["fix_hold"] == 0.3, "trial 0 ran under the old value"


def test_a_command_from_a_console_lands_at_the_next_boundary_with_its_actor(tmp_path):
    """The console gains no second write path: the command goes through `Session.set`,
    so a welfare-bounded name still meets its ceiling and an undeclared name is still
    refused."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    link.queue(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))

    session.run()

    changes = _parameter_changes(session)
    assert changes[0]["name"] == "fix_hold"
    assert changes[0]["by"] == {"kind": "box", "name": "jake"}


def test_a_console_command_moving_reward_volume_goes_through_its_ceiling(tmp_path):
    """The highest-consequence capability in this diff -- a console moving reward
    volume -- proved end to end rather than assembled from two halves tested apart.
    `test_a_live_write_to_a_welfare_bounded_value_goes_through_its_ceiling` drove
    `Session.set` directly, and no test had driven a *bounded* name through a
    console command. `reward_correct`'s ceiling here is `Ceiling(value=0.15,
    maximum=0.40, unit="mL")` (see `_bounds`): a command asking for 0.90 is refused,
    visible as a refusal, and one asking for 0.30 is accepted, staged with
    `bounded=True`, and applied by `_apply_staged()` at the next trial boundary --
    the same deferral an ordinary parameter gets (PI, 2026-09-19). The assertion on
    the ceiling below is read after `run()`, i.e. after that boundary has passed;
    `test_a_welfare_bounded_change_applies_at_the_next_boundary_like_any_other`
    is what pins *which* trial first sees it."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    link.queue(SetParameter(name="reward_correct", value=0.90, by=Box("jake")))
    link.queue(SetParameter(name="reward_correct", value=0.30, by=Box("jake")))

    session.run()

    assert len(session.refusals) == 1
    assert session.refusals[0][0] == "reward_correct"
    assert session.refusals[0][1] == Box("jake")
    assert session.spec.bounds.value("reward_correct") == 0.30

    staged = link.published[0].staged
    assert len(staged) == 1
    assert staged[0].name == "reward_correct"
    assert staged[0].now == 0.30
    assert staged[0].bounded is True

    refused = link.published[0].refusals
    assert len(refused) == 1
    assert refused[0].name == "reward_correct"


def test_a_stop_command_ends_the_session_at_a_boundary_not_mid_trial(tmp_path):
    link = Simulated()
    spec = _spec(tmp_path, trials=100)
    session = _session(spec, link=link)
    link.queue(Stop(by=Box("jake")))

    census = session.run()

    assert session.stopped_because == "stopped by jake (box, unverified)"
    assert sum(census.outcomes.values()) < 100


def test_a_refused_command_does_not_stop_the_session(tmp_path):
    """A console offering a parameter the task does not declare is a mistake by a
    person, not a fault of the rig. The session records the refusal and runs on --
    stopping would let a typo end a session with an animal in the chair."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    link.queue(SetParameter(name="not_a_parameter", value=1.0, by=Box("jake")))

    census = session.run()

    assert sum(census.outcomes.values()) == 3, "the session ran its block quota"
    assert len(session.refusals) == 1
    assert session.refusals[0][0] == "not_a_parameter"
    assert session.refusals[0][1] == Box("jake")


def test_a_refusal_appears_in_the_telemetry_a_console_reads(tmp_path):
    """`Session.refusals` was in-memory only until now: the person who mistyped a
    name got no feedback, and nothing on any console showed that a write had even
    been attempted. `Telemetry.refusals` mirrors `session.refusals` (S9a §8's live
    change feed), cumulative like `outcomes` rather than cleared per boundary, since
    a refusal is a resolved event and not a pending one."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    link.queue(SetParameter(name="not_a_parameter", value=1.0, by=Box("jake")))

    session.run()

    refused = link.published[0].refusals
    assert len(refused) == 1
    assert refused[0].name == "not_a_parameter"
    assert refused[0].by == Box("jake")
    # Still on the very last frame -- refusals accumulate for the session's life,
    # unlike `staged`, which clears at the boundary the change actually applies.
    assert len(link.published[-1].refusals) == 1


# --- the last telemetry frame always names why (S9 "written for a stranger") ------


def test_the_last_telemetry_names_a_welfare_ceilings_reason(tmp_path):
    """A console watching a session hit the out-of-cage ceiling must not see the
    stream go quiet with no explanation -- that is precisely the failure the
    publish-before-break ordering exists to prevent, and it must hold for every stop
    path, not only a console-issued `Stop`. Asserts on the reason itself, not a
    frame count: a count assertion would pass even with an empty `stopped_because`.

    This was written against `max_trials` and now runs against the one welfare
    ceiling there is (PI, 2026-09-19). The property is unchanged; what changed is
    which limit can end a session."""
    link = Simulated()
    spec = _spec(tmp_path, trials=100)
    spec.bounds = _bounds(out_of_cage=2.0)
    session = _session(spec, link=link)

    session.run()

    assert "out_of_cage" in link.published[-1].stopped_because
    assert link.published[-1].stopped_because == session.stopped_because


def test_the_last_telemetry_names_a_consoles_stop_reason(tmp_path):
    """The path this was already true for, made explicit against the telemetry a
    console actually reads rather than the session's own attribute."""
    link = Simulated()
    spec = _spec(tmp_path, trials=100)
    session = _session(spec, link=link)
    link.queue(Stop(by=Box("jake")))

    session.run()

    assert link.published[-1].stopped_because == "stopped by jake (box, unverified)"


def test_the_last_telemetry_names_every_block_finished(tmp_path):
    """The third stop path: a flat session running to its declared length, with no
    welfare ceiling in the way. Same requirement, same assertion shape."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)

    session.run()

    assert link.published[-1].stopped_because == "every block is finished"


# --- the PI's four decisions of 2026-09-19 ----------------------------------


def _changes_so_far(session: Session) -> list[dict]:
    """`parameter_changes.jsonl` as it stands *right now*, mid-session.

    Separate from `_parameter_changes` because that one reads a file a completed
    session is known to have written, and this one is called from inside the loop,
    where the file does not exist until the first change is recorded. A missing
    file here means "no change recorded yet", which is the thing being measured.
    """
    path = session.directory / "parameter_changes.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def _watch(session: Session) -> list:
    """Record, after every trial, what that trial actually ran under.

    `observe` runs once per trial, after its outcome is recorded and before the
    next pass, so the ceiling it reads is the one that trial's rewards were priced
    at -- `welfare.deliver` reads `bounds.value(ref)` per delivery.
    """
    seen: list = []
    session.observe = lambda condition, values, result: seen.append(
        (session.spec.bounds.value("reward_correct"), len(_changes_so_far(session)))
    )
    return seen


def test_a_welfare_bounded_change_applies_at_the_next_boundary_like_any_other(
    tmp_path,
):
    """PI, 2026-09-19: a welfare-bounded change defers exactly as an ordinary
    parameter does -- validated when offered, applied atomically at the next trial
    boundary.

    It used to move the ceiling inside `Session.set`, as the command was drained,
    so the trial that ran later in that *same* pass was already at the new volume
    while every console displayed it as `staged`. An operator who had just lowered
    a reward volume was told it had not taken effect yet. It had.
    """
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    seen = _watch(session)
    link.queue(SetParameter(name="reward_correct", value=0.30, by=Box("jake")))

    session.run()

    assert seen[0][0] == 0.15, "trial 0 ran at the new volume; the change did not defer"
    assert seen[1][0] == 0.30, "the change never landed"


def test_a_bounded_changes_record_row_lands_in_the_pass_that_applies_it(tmp_path):
    """The off-by-one in fluid attribution, which is the reason the decision was
    made rather than a side effect of it.

    `_apply_staged` wrote the `PARAM_CHANGED` strobe and the
    `parameter_changes.jsonl` row one pass *after* `set` had already moved the
    ceiling, so the first trial rewarded at the new volume ran before its own row
    existed. Anyone reconciling commanded fluid against that file offline assigned
    one trial's delivery to the wrong value. Applying and recording in the same
    pass is what puts the row immediately before the first trial it describes.
    """
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    seen = _watch(session)
    link.queue(SetParameter(name="reward_correct", value=0.30, by=Box("jake")))

    session.run()

    assert seen[0] == (0.15, 0), "a row was recorded for a change no trial had yet run"
    assert seen[1] == (0.30, 1), "the row and the volume it describes are a pass apart"


def test_a_pump_fault_publishes_a_final_frame_before_it_propagates(tmp_path):
    """PI, 2026-09-19. `welfare.deliver` raises, `welfare.Rig` deliberately does not
    swallow it, and it used to propagate past `run()`'s `finally` with no telemetry
    at all -- so a console watching a rig break, unattended and cage-side, saw the
    stream simply stop with no reason anywhere on screen.

    One frame naming the fault is published at the loop boundary and the exception
    then propagates exactly as before. **The refusal is the behaviour that
    matters**: swallowing it would produce a session's worth of correct trials
    nobody was paid for, which is what `welfare.Absent` exists to prevent arrived
    at by a different route.
    """

    class Broken:
        def deliver(self, ml: float) -> None:
            raise RuntimeError("solenoid did not answer")

    link = Simulated()
    spec = _spec(tmp_path, trials=200)
    session = Session(
        spec, card=Card(), pump=Broken(), link=link, wall_clock=lambda: WALL_NOW
    )
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=WALL_NOW)

    with pytest.raises(RuntimeError, match="solenoid"):
        session.run()

    assert "solenoid" in link.published[-1].stopped_because, (
        "the last frame a broken rig ever publishes does not name the fault"
    )
    assert "solenoid" in session.stopped_because


def test_a_refused_welfare_bounded_set_reaches_the_session_record(tmp_path):
    """PI, 2026-09-19. A refusal used to reach telemetry and nothing else, and
    telemetry is lossy by design (S9a §9) -- so an attempt to set a dose above its
    limit left no durable trace at all unless a console happened to be attached and
    happened to still have the row. The durable record is what a welfare question
    is answered from months later."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    link.queue(SetParameter(name="reward_correct", value=0.90, by=Box("jake")))

    session.run()

    rows = [
        json.loads(line)
        for line in (session.directory / "refusals.jsonl").read_text().splitlines()
    ]
    assert len(rows) == 1
    assert rows[0]["name"] == "reward_correct"
    assert rows[0]["by"] == {"kind": "box", "name": "jake"}
    assert rows[0]["asked"] == 0.90
    assert "0.4" in rows[0]["why"], "the row does not say what the ceiling was"


def test_a_recorded_refusal_says_where_in_the_session_it_happened(tmp_path):
    """A row whose whole reason for existing is "this is asked months later" has to
    say *when* within the session, or a reader has only an ordering. `trial_index`
    is the trial about to run and `session_seconds` is `Session.now()` -- the
    frame-derived clock the trials are timed on, never a wall clock, because a wall
    clock here would invite someone to align a refusal to the neural recording. (The
    out-of-cage ceiling read the same clock until P4d-2a moved it to the wall.)

    The second refusal is queued from `observe`, after trial 0, so it drains on a
    later pass: a row that hardcoded zeros, or read the wrong index, passes on the
    first refusal alone and fails here."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    link.queue(SetParameter(name="reward_correct", value=0.90, by=Box("jake")))
    session.observe = lambda condition, values, result: (
        link.queue(SetParameter(name="reward_correct", value=0.80, by=Box("sam")))
        if not link._queued
        else None
    )

    session.run()

    rows = [
        json.loads(line)
        for line in (session.directory / "refusals.jsonl").read_text().splitlines()
    ]
    # Four, not three: `observe` queues after each of the three trials, and the
    # pass that finds the block quota filled drains the last one before it stops.
    # A *refused* command is recorded on that pass; an accepted one would be staged
    # and dropped, which is the open item this commit widened -- see
    # `docs/next-session.md` §6.
    assert [row["trial_index"] for row in rows] == [0, 1, 2, 3]
    assert rows[0]["session_seconds"] == 0.0
    assert rows[1]["session_seconds"] > 0.0, "every row reads as the session's start"
    seconds = [row["session_seconds"] for row in rows]
    assert seconds == sorted(seconds) and len(set(seconds)) == 4
    assert [row["by"]["name"] for row in rows] == ["jake", "sam", "sam", "sam"]


def test_an_ordinary_parameter_typo_stays_out_of_the_session_record(tmp_path):
    """The other half, and the reason this is not simply "record every refusal". A
    mistyped task-parameter name is a person's slip at a keyboard, not a welfare
    event; writing every one of them into the session record would bury the
    ceiling refusals that matter among the ones that do not. It is still on the
    live feed every console sees."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    link.queue(SetParameter(name="not_a_parameter", value=1.0, by=Box("jake")))

    session.run()

    assert not (session.directory / "refusals.jsonl").exists()
    assert len(session.refusals) == 1, "and it is still on the console's feed"


def _refusal_rows(session: Session) -> list[dict]:
    return [
        json.loads(line)
        for line in (session.directory / "refusals.jsonl").read_text().splitlines()
    ]


def _flood(link, n: int) -> None:
    """`n` ceiling refusals with distinguishable asked-values, so a test can tell
    which end of the flood survived."""
    for i in range(n):
        link.queue(SetParameter(name="reward_correct", value=1.0 + i / 100, by=Box("jake")))


def test_the_recorded_refusal_log_keeps_the_first_rows_not_the_last(tmp_path):
    """PI, 2026-09-19: `refusals.jsonl` is bounded, and it keeps the **oldest**.

    The opposite of `Telemetry.refusals`, deliberately, and the asymmetry is the
    decision rather than an oversight. A console feed answers "what is happening
    now", so it keeps the newest. A session record answers "what happened", and a
    flood of refusals is a fault or a misbehaving console while a *genuine* mistake
    appears early -- when a person is typing. Keeping the last fifty of a thousand
    would discard the only rows a human wrote.
    """
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    _flood(link, REFUSAL_LOG_LIMIT + 12)

    session.run()

    rows = _refusal_rows(session)
    kept = [row for row in rows if not row.get("truncated")]
    assert len(kept) == REFUSAL_LOG_LIMIT
    assert kept[0]["asked"] == 1.0, "the first refusal fell off"
    assert kept[-1]["asked"] == pytest.approx(1.0 + (REFUSAL_LOG_LIMIT - 1) / 100)


def test_a_truncated_refusal_log_says_so_and_says_how_many_are_missing(tmp_path):
    """A cap that reads as a quiet session is the silent drop the count exists to
    prevent -- the same argument as `Telemetry.refusals_dropped`, one layer down and
    on the durable side, where there is no live console to have noticed."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    _flood(link, REFUSAL_LOG_LIMIT + 12)

    session.run()

    rows = _refusal_rows(session)
    assert rows[-1]["truncated"] is True, "the log was capped and does not say so"
    assert rows[-1]["dropped"] == 12
    assert rows[-1]["kept"] == REFUSAL_LOG_LIMIT
    assert len(rows) == REFUSAL_LOG_LIMIT + 1, "one notice, not one per drop"


def test_an_untruncated_refusal_log_carries_no_notice_row(tmp_path):
    """The notice is evidence of a cap, so a session nobody flooded must not carry
    one -- a reader who saw it on every session would stop reading it."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    _flood(link, 3)

    session.run()

    rows = _refusal_rows(session)
    assert len(rows) == 3
    assert not any(row.get("truncated") for row in rows)


def test_the_sessions_own_refusal_list_is_capped_like_the_other_two(tmp_path):
    """`ZmqLink.refused` and `Telemetry.refusals` are both bounded at
    `REFUSAL_HISTORY` with the discards counted, because the party driving their
    growth is an untrusted network peer rather than the operator. `Session.refusals`
    is driven by exactly the same peer -- one entry per `SetParameter` it refuses,
    as fast as it can send them -- and was the third list, unbounded. Two bounded
    and one not is not a policy."""
    link = Simulated()
    spec = _spec(tmp_path, trials=3)
    session = _session(spec, link=link)
    for n in range(REFUSAL_HISTORY + 10):
        link.queue(SetParameter(name=f"not_a_parameter_{n}", value=1.0, by=Box("jake")))

    session.run()

    assert len(session.refusals) == REFUSAL_HISTORY
    assert session.refusals_dropped == 10
    assert session.refusals[-1][0] == f"not_a_parameter_{REFUSAL_HISTORY + 9}", (
        "the newest must survive the cap"
    )
    assert link.published[0].refusals_dropped == 10, (
        "a capped list read as a quiet session, which is the silent drop the count "
        "exists to prevent"
    )


def test_a_session_that_finishes_its_blocks_says_it_completed(tmp_path):
    link = Simulated()
    session = _session(_spec(tmp_path, trials=3), link=link)

    session.run()

    assert session.stop_kind == "completed"
    assert link.published[-1].stop_kind == "completed"
    assert link.published[-1].phase == "running"


def test_a_session_a_console_stopped_says_an_operator_stopped_it(tmp_path):
    link = Simulated()
    link.queue(Stop(by=Box("jake")))
    session = _session(_spec(tmp_path, trials=50), link=link)

    session.run()

    assert session.stop_kind == "operator"
    assert link.published[-1].stop_kind == "operator"


def test_a_session_ended_by_its_out_of_cage_ceiling_says_limit(tmp_path):
    link = Simulated()
    session = _session(_spec(tmp_path, trials=10_000), link=link)

    session.run()

    assert "out_of_cage" in session.stopped_because
    assert session.stop_kind == "limit"
    assert link.published[-1].stop_kind == "limit"


def test_a_session_ended_by_a_fault_says_fault(tmp_path):
    class Broken:
        def deliver(self, ml: float) -> None:
            raise RuntimeError("solenoid did not answer")

    link = Simulated()
    session = Session(
        _spec(tmp_path, trials=200),
        card=Card(),
        pump=Broken(),
        link=link,
        wall_clock=lambda: WALL_NOW,
    )
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=WALL_NOW)

    with pytest.raises(RuntimeError, match="solenoid"):
        session.run()

    assert session.stop_kind == "fault"
    assert link.published[-1].stop_kind == "fault"


def _interrupted_on(monkeypatch, call: int) -> None:
    """Make the `call`-th trial of a session raise `KeyboardInterrupt`, as Ctrl-C at
    the terminal does to whatever the main thread is running."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, [0]

    def run_trial(*args, **kwargs):
        calls[0] += 1
        if calls[0] == call:
            raise KeyboardInterrupt
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", run_trial)


def test_ctrl_c_in_the_loop_stops_the_session_as_an_operator_would(
    tmp_path, monkeypatch
):
    """**P4d-2a final review I4.** `run()` caught `Exception`, and `KeyboardInterrupt`
    is not one, so Ctrl-C at the terminal left the session with no stop reason at
    all: the post-loop frames read `('awaiting_return', None, '')`, breaking the rule
    that `stop_kind` is `None` only while the loop runs. It is an operator's stop,
    made at the terminal rather than from a console, and one frame now says so before
    the interrupt goes on to whoever called `run()`."""
    link = Simulated()
    session = _session(_spec(tmp_path, trials=10), link=link)
    _interrupted_on(monkeypatch, call=3)

    with pytest.raises(KeyboardInterrupt):
        session.run()

    assert session.stopped_because == "interrupted at the terminal"
    assert session.stop_kind == "operator"
    assert link.published[-1].stopped_because == "interrupted at the terminal"
    assert link.published[-1].stop_kind == "operator"
    # **Opened in the stream and never closed** (session-levels spec §4; XC-205): an
    # interrupted run sends no `BLOCK_END`, no `RUN_END` marker and no `RUN_END`, as a
    # faulted one sends none.
    assert _block_words(session.card.codes) == [("run", 1), ("start", 1)]
    assert RUN_END not in session.card.codes


def test_the_sessions_wall_does_not_step_when_the_host_clock_does(
    tmp_path, monkeypatch
):
    """**Ruling 8** (Task 7 fix round 1). With no `wall_clock` injected, the
    session's wall is `time.time()` as it read when the session was created,
    carried forward on a steady clock (`welfare.SessionClock`, since the final
    review's I5). A host clock stepped back an hour -- by NTP or by a person -- would
    otherwise shrink the out-of-cage interval by an hour mid-session, which the frame
    clock the wall replaced never could; a step forward would lengthen it. Every
    steady clock the platform choice could read is stubbed to the same value
    (`welfare.steady_seconds`), so this holds whichever one this host reads, and the
    arithmetic is exact."""
    host, steady = [WALL_NOW], [100.0]
    monkeypatch.setattr(time, "time", lambda: host[0])
    monkeypatch.setattr(time, "monotonic", lambda: steady[0])
    monkeypatch.setattr(time, "clock_gettime", lambda clock: steady[0])
    session = Session(_spec(tmp_path), card=Card(), pump=Pump())

    first = session.wall_now()
    host[0], steady[0] = WALL_NOW - 3_600.0, 105.0
    second = session.wall_now()
    host[0], steady[0] = WALL_NOW + 7_200.0, 110.0
    third = session.wall_now()

    assert first == WALL_NOW
    assert second >= first, "the host clock stepped back and took the session with it"
    assert second == WALL_NOW + 5.0, "five steady seconds passed, and only those"
    assert third == WALL_NOW + 10.0, "a forward step is not taken either"


@pytest.mark.skipif(
    not (hasattr(time, "CLOCK_BOOTTIME") or sys.platform == "darwin"),
    reason="this platform has no steady clock known to count suspend "
    "(welfare.steady_seconds' fallback, which says so)",
)
def test_a_host_that_sleeps_mid_session_does_not_take_the_time_off_the_clock(
    tmp_path, monkeypatch
):
    """**Final review I1.** The anchor used to be carried forward on
    `time.monotonic()`, which stops while the host sleeps -- `mach_absolute_time()` on
    macOS, `CLOCK_MONOTONIC` on Linux. A laptop lid closed for an hour mid-session put
    the session's wall an hour behind: the return typed `now` an hour early, the
    interval an hour short, and `must_stop` an hour late. The session now reads the
    clock `welfare.steady_seconds` chooses, which counts the suspend on both
    platforms; `time.monotonic()` is stubbed to stop, as it does."""
    host, awake, counting = [WALL_NOW], [100.0], [100.0]
    monkeypatch.setattr(time, "time", lambda: host[0])
    monkeypatch.setattr(time, "monotonic", lambda: awake[0])
    monkeypatch.setattr(time, "clock_gettime", lambda clock: counting[0])
    session = Session(_spec(tmp_path), card=Card(), pump=Pump())

    # Five seconds awake, then an hour asleep.
    awake[0] += 5.0
    counting[0] += 3_605.0
    host[0] += 3_605.0

    assert session.wall_now() == WALL_NOW + 3_605.0


def test_before_the_loop_a_session_has_no_phase(tmp_path):
    session = _session(_spec(tmp_path, trials=3))

    assert session.phase == ""
    assert session.stop_kind is None


def _welfare_notes(session: Session) -> list[dict]:
    path = session.directory / "welfare_notes.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def _chaired(tmp_path, **kwargs) -> Session:
    """A rig session with no head-fixation, so a return is refused for nothing but
    what the test is about."""
    spec = _spec(tmp_path, trials=3, deployment=Deployment.RIG_CHAIRED, **kwargs)
    return Session(spec, card=Card(), pump=Pump(), wall_clock=lambda: WALL_NOW)


def test_a_departure_is_recorded_whether_or_not_anyone_confirmed_it(tmp_path):
    """P4d-2a spec §1 item 2: the one number that bounds a session was in the record
    only when a far mark was confirmed or amended."""
    session = _session(_spec(tmp_path, trials=3), left_cage_ago=60.0)

    rows = _welfare_notes(session)

    assert [row["kind"] for row in rows] == ["departure"]
    assert rows[0]["was"] == WALL_NOW - 60.0
    assert rows[0]["how"] == "terminal"


def test_a_return_is_recorded_with_who_and_how(tmp_path):
    """`how` is an arbitrary label `returned_to_cage` records rather than validates
    -- this pins that it and `by` pass through untouched. Task 8: `"terminal"`
    rather than `"console"`, since a console can no longer be the one calling this."""
    session = _chaired(tmp_path)
    session.left_cage(at=WALL_NOW - 60.0)

    session.returned_to_cage(at=WALL_NOW, by=Box("jake"), how="terminal")

    rows = _welfare_notes(session)
    assert [row["kind"] for row in rows] == ["departure", "returned"]
    assert rows[1]["now"] == WALL_NOW
    assert rows[1]["by"] == {"kind": "box", "name": "jake"}
    assert rows[1]["how"] == "terminal"


def test_a_far_return_that_was_confirmed_says_so(tmp_path):
    session = _chaired(tmp_path, bounds=_bounds(out_of_cage=28_800.0))
    session.left_cage(at=WALL_NOW - 7_200.0, confirmed=True)

    session.returned_to_cage(at=WALL_NOW - 3_600.0, confirmed=True, by=Box("jake"))

    kinds = [row["kind"] for row in _welfare_notes(session)]
    assert kinds == ["departure", "returned", "return confirmed"]


def test_a_refused_return_writes_no_row(tmp_path):
    session = _chaired(tmp_path)
    session.left_cage(at=WALL_NOW - 60.0)

    with pytest.raises(Exceeded, match="before|negative"):
        session.returned_to_cage(at=WALL_NOW - 120.0)

    assert [row["kind"] for row in _welfare_notes(session)] == ["departure"]


def test_a_return_nobody_recorded_says_why(tmp_path):
    """`return_not_recorded` records whatever reason it is given verbatim -- this
    pins the pass-through, not any one reason's exact wording (`cli._close_interval`
    owns that; see `test_a_headless_run_records_that_nobody_could_mark_the_return`
    in `tests/test_cli.py`)."""
    session = _chaired(tmp_path)
    session.left_cage(at=WALL_NOW - 60.0)

    session.return_not_recorded("no terminal")

    rows = _welfare_notes(session)
    assert rows[-1]["kind"] == "return not recorded"
    assert rows[-1]["reason"] == "no terminal"


def test_the_session_says_when_a_return_needs_a_person(tmp_path):
    session = _chaired(tmp_path, bounds=_bounds(out_of_cage=28_800.0))
    session.left_cage(at=WALL_NOW - 7_200.0, confirmed=True)

    assert session.return_needs_confirmation(WALL_NOW - 60.0) is None
    assert "Confirm it" in session.return_needs_confirmation(WALL_NOW - 3_600.0)


def test_a_refused_departure_writes_no_row(tmp_path):
    """The symmetric case to `test_a_refused_return_writes_no_row`: a mark `welfare`
    refuses is not in the record either, because `_note` is only ever called after
    `welfare` has accepted."""
    session = _chaired(tmp_path)

    with pytest.raises(Exceeded, match="future"):
        session.left_cage(at=WALL_NOW + 60.0)

    assert _welfare_notes(session) == []


def test_a_failed_row_write_is_never_swallowed(tmp_path, monkeypatch):
    """P4d-2a spec §3: `_note` writes only after `welfare` has already taken the
    mark, so a failed write cannot be retried -- a second attempt would call
    `welfare.returned_to_cage` again and be refused by its own sentence, with the
    file still holding no row. This pins that the failure surfaces rather than
    being caught and turned into an `Exceeded` (or anything else) in this module."""
    session = _chaired(tmp_path)
    session.left_cage(at=WALL_NOW - 60.0)

    def _disk_full(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("wl_xcon.taskd.welfare_note", _disk_full)

    with pytest.raises(OSError, match="disk full"):
        session.returned_to_cage(at=WALL_NOW)


class _Wall:
    """A wall clock a test can move by hand -- and, while `follow` is set, one that
    advances with a session's frames, at `pace` wall seconds per frame second.

    **Ruling 10** (P4d-2a final review). With every welfare duration on the wall, a
    session whose wall stood still could never reach its out-of-cage ceiling, so a
    mutant that stops sessions finishing -- `scheduler.record` neutered -- ran eight
    tests here forever instead of failing them, and the harness read `timed out`.
    Following the frames while the loop runs puts the ceiling back in reach at
    simulated speed, as `_session`'s wall does. A test about the post-loop clock then
    calls `still()` and moves the wall by hand from wherever the loop left it.
    """

    def __init__(self, at: float) -> None:
        self.at = at
        self.follow = None
        self.pace = 1.0

    def __call__(self) -> float:
        if self.follow is None:
            return self.at
        return self.at + self.pace * self.follow()

    def still(self) -> None:
        """Stop following the frames, keeping the reading it had."""
        self.at = self()
        self.follow = None


def _trial_budget(spec: SessionSpec):
    """An `observe` hook that fails a session whose scheduler never finishes.

    **For the one session no wall can bound**: a cage-side session has no
    out-of-cage ceiling at all, so following the frames ends nothing (Ruling 10).
    Ten times the declared trials, and a hundred more, is far past anything a
    working scheduler runs here -- a hang is the only way a trial goes uncounted.
    """
    allowed, seen = 10 * spec.trials + 100, [0]

    def observe(condition, values, result) -> None:
        seen[0] += 1
        if seen[0] > allowed:
            raise RuntimeError(
                f"{seen[0]} trials in a session of {spec.trials}: its scheduler is "
                f"not finishing, and nothing else ends a cage-side session"
            )

    return observe


def _until(predicate, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


def _awaiting(session: Session, **kwargs) -> tuple[threading.Thread, threading.Event]:
    give_up = threading.Event()
    thread = threading.Thread(
        target=session.await_return, args=(give_up,), kwargs={"heartbeat": 0.01, **kwargs}
    )
    thread.start()
    return thread, give_up


def _fixed_and_run(tmp_path, link, wall) -> Session:
    """A head-fixed session, run to the end of its loop against `wall`.

    `RIG_FIXED`, this file's default kind and `wlx run`'s, and the one with a
    restraint cross-check to fail. This was `_chaired_and_run`, `RIG_CHAIRED`, until
    P4d-2a moved every welfare duration to the wall (spec §10): none of its callers
    is about chairing, and chaired sessions mark no head-fixation, so the
    frame-against-wall mismatch that refused a head-fixed session's post-loop frames
    never ran here.

    **The wall follows the frames while the loop runs, and stands still after it**
    (Ruling 10), so the loop ends -- at `_bounds()`' 800 s ceiling if nothing else
    ends it -- and each caller moves the wall by hand for the post-loop clock it is
    about. Three trials put the loop's end a few seconds after `WALL_NOW`.
    """
    spec = _spec(tmp_path, trials=3)
    session = Session(spec, card=Card(), pump=Pump(), link=link, wall_clock=wall)
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=wall())
    wall.follow = session.now
    session.run()
    wall.still()
    return session


def test_after_the_loop_the_out_of_cage_clock_keeps_running_on_the_wall(tmp_path):
    """P4d-2a spec §1 item 4: the clock went dark when the loop ended."""
    link, wall = Simulated(), _Wall(WALL_NOW)
    session = _fixed_and_run(tmp_path, link, wall)
    wall.at = WALL_NOW + 600.0

    thread, give_up = _awaiting(session)
    try:
        assert _until(lambda: link.published[-1].phase == "awaiting_return")
        frame = link.published[-1]
        assert frame.out_of_cage_seconds == pytest.approx(600.0)
        assert frame.stop_kind == "completed"
    finally:
        give_up.set()
        thread.join(timeout=2)
    assert not thread.is_alive()
    assert link.published[-1].phase == "awaiting_return", "no return, so never closed"


def test_past_the_limit_after_the_loop_the_warning_says_so(tmp_path):
    link, wall = Simulated(), _Wall(WALL_NOW)
    session = _fixed_and_run(tmp_path, link, wall)
    wall.at = WALL_NOW + 900.0  # `_bounds()`' ceiling is 800 s

    thread, give_up = _awaiting(session)
    try:
        assert _until(lambda: link.published[-1].phase == "awaiting_return")
        assert "against a ceiling of" in link.published[-1].duration_warning
    finally:
        give_up.set()
        thread.join(timeout=2)


def test_the_closed_frame_tells_nobody_to_bring_back_an_animal_already_home(
    tmp_path,
):
    """**P4d-2a final review I2**, reproduced by the reviewer: a ceiling of 800 s and a
    return at 60 s left the closed frame reading "has 740 s left ... finish the block
    and start bringing the animal back". That frame is the last one a console keeps,
    and in production any return between 11h30 and 12h would have left it. A return
    inside the warning band now closes the interval with no warning at all."""
    link, wall = Simulated(), _Wall(WALL_NOW)
    session = _fixed_and_run(tmp_path, link, wall)
    wall.at = WALL_NOW + 120.0

    thread, give_up = _awaiting(session)
    try:
        assert _until(lambda: link.published[-1].phase == "awaiting_return")
        assert link.published[-1].duration_warning is not None, "open, it warns"
        session.returned_to_cage(at=WALL_NOW + 60.0, by=Box("jake"))
        assert _until(lambda: session.phase == "closed")
    finally:
        give_up.set()
        thread.join(timeout=2)

    closed = link.published[-1]
    assert closed.phase == "closed"
    assert closed.out_of_cage_seconds == pytest.approx(60.0)
    assert closed.duration_warning is None


def test_a_return_past_the_ceiling_closes_with_no_warning_on_any_frame(tmp_path):
    """The other band of I2: the animal came home after the limit. `must_stop` is
    what speaks past the ceiling while the interval is open, and once it is closed
    nothing warns -- the out-of-cage clock on the frame, and the stop reason, carry
    the fact. **Including the one stale frame** a return recorded between
    `await_return`'s check and its publish can produce (Task 5's deferred minor):
    `phase` still reads `awaiting_return` there, and `must_stop`'s "recorded as back
    in its cage" sentence used to go out as the warning."""
    link, wall = Simulated(), _Wall(WALL_NOW)
    session = _fixed_and_run(tmp_path, link, wall)
    wall.at = WALL_NOW + 900.0  # `_bounds()`' ceiling is 800 s
    session.phase = "awaiting_return"  # where `await_return` has put it
    assert "against a ceiling of" in session.duration_warning(wall()), "open, past it"

    session.returned_to_cage(at=WALL_NOW + 850.0, by=Box("jake"))

    assert session.phase == "awaiting_return", "the window before the closed frame"
    assert session.duration_warning(wall()) is None
    session.phase = "closed"
    assert session.duration_warning(wall()) is None


def test_while_the_loop_runs_each_frame_carries_the_sessions_own_warning(tmp_path):
    """The other half of `Session.duration_warning`: while the loop runs, it is
    `welfare.approaching_limit`'s sentence (PI, 2026-09-20: a warning, so a block can
    be finished deliberately). **Task 10 found this half pinned by nothing.**
    `Telemetry.of` reads the warning through `Session.duration_warning` since P4d-2a,
    and `test_link.py` checks `Telemetry.of` against a stand-in whose
    `duration_warning` is a lambda, so a real session that said nothing until the loop
    ended failed no test. The harness could not see it: neutering the whole method is
    caught by the post-loop test above.

    `warn_within` is 1,800 s against `_bounds()`' 800 s ceiling, so the threshold
    spans the whole session and every running frame must warn. The wall follows the
    frames (Ruling 10), so each frame's sentence names the time left at that frame's
    own reading: the first is `approaching_limit`'s at the departure, asked before
    the loop, and every one says what its own out-of-cage clock leaves."""
    link, wall = Simulated(), _Wall(WALL_NOW)
    spec = _spec(tmp_path, trials=3, warn_within=1_800.0)
    session = Session(spec, card=Card(), pump=Pump(), link=link, wall_clock=wall)
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=WALL_NOW)
    first = session.welfare.approaching_limit(WALL_NOW)
    wall.follow = session.now
    session.run()

    running = [frame for frame in link.published if frame.phase == "running"]
    assert running, "the loop published its frames"
    assert first is not None, "the threshold spans the ceiling"
    assert running[0].duration_warning == first
    for frame in running:
        left = f"has {800.0 - frame.out_of_cage_seconds:.0f} s left of its 800 s"
        assert left in (frame.duration_warning or ""), frame


def test_a_head_fixed_session_whose_frames_outran_the_wall_publishes_after_the_loop(
    tmp_path,
):
    """**The simulator finding, at the session** (P4d-2a spec §10). The frame clock is
    counted, not waited for, so a simulated session's frames run far ahead of the
    wall. Two hundred trials here carry at least a hundred frame-clock seconds of
    inter-trial interval alone while the injected wall, following the frames at a
    hundredth of their pace (Ruling 10), moves a few seconds in all.

    While the welfare clocks read the frame base, this `RIG_FIXED` session's release
    landed at its frame-clock end, hundreds of seconds after its fixation, and the
    first post-loop frame read out-of-cage through the wall: the minute before the
    session plus the wall's few seconds, beside hundreds of seconds of restraint,
    which `out_of_cage_seconds` refuses as impossible. On the wall alone, both
    intervals are the wall's, and the frame is the wall's too.
    """
    link, wall = Simulated(), _Wall(WALL_NOW)
    spec = _spec(tmp_path, trials=200)
    # The ceiling is not what this is about and must not end the loop -- two hundred
    # trials move this wall a few seconds -- but it must be *reachable*: a scheduler
    # that never finishes then ends here at simulated speed, not never (Ruling 10).
    spec.bounds = _bounds(out_of_cage=120.0)
    session = Session(spec, card=Card(), pump=Pump(), link=link, wall_clock=wall)
    session.left_cage(at=WALL_NOW - 60.0)
    session.head_fixed(at=WALL_NOW)
    # The wall follows the frames at a hundredth of their pace.
    wall.follow, wall.pace = session.now, 0.01

    session.run()
    wall.still()
    assert session.stop_kind == "completed", "the ceiling must not end the loop"
    assert session.now() >= 100.0, "the frames must outrun the wall, or this is idle"
    assert wall.at == pytest.approx(WALL_NOW + session.now() / 100.0)

    thread, give_up = _awaiting(session)
    try:
        assert _until(lambda: link.published[-1].phase == "awaiting_return")
        frame = link.published[-1]
        assert frame.out_of_cage_seconds == pytest.approx(wall.at - (WALL_NOW - 60.0))
        assert frame.chair_seconds == pytest.approx(session.now() / 100.0), (
            "restraint is the wall's too"
        )
    finally:
        give_up.set()
        thread.join(timeout=2)
    assert not thread.is_alive(), "the post-loop phase did not end when given up"


def test_the_terminal_can_record_the_return_while_await_return_is_polling(tmp_path):
    """The shape `cli._close_interval` actually drives: `await_return` runs on a
    background thread, publishing the clock, while the terminal calls
    `returned_to_cage` from a different thread once a person answers.

    **Task 8:** this used to queue a console's `ReturnedToCage` on the link and let
    `await_return`'s own drain notice it -- that route is gone, the PI having ruled
    the wl-works ELN owns the return rather than a console, so `link.py` carries no
    such command any more. The terminal is the one caller of `returned_to_cage` left
    in production, and it calls it directly, from a thread of its own, exactly as
    reproduced here."""
    link, wall = Simulated(), _Wall(WALL_NOW)
    session = _fixed_and_run(tmp_path, link, wall)
    wall.at = WALL_NOW + 120.0

    thread, give_up = _awaiting(session)
    try:
        assert _until(lambda: link.published[-1].phase == "awaiting_return")
        session.returned_to_cage(at=WALL_NOW + 60.0, by=Box("jake"))
        assert _until(lambda: session.phase == "closed")
    finally:
        give_up.set()
        thread.join(timeout=2)
    assert not thread.is_alive()
    assert link.published[-1].phase == "closed"
    assert link.published[-1].out_of_cage_seconds == pytest.approx(60.0)
    assert [r["kind"] for r in _welfare_notes(session)][-1] == "returned"


def test_after_the_loop_a_parameter_or_a_stop_is_refused_not_applied(tmp_path):
    """Review Focus 5."""
    link, wall = Simulated(), _Wall(WALL_NOW)
    session = _fixed_and_run(tmp_path, link, wall)
    link.queue(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))
    link.queue(Stop(by=Box("sam")))

    thread, give_up = _awaiting(session)
    try:
        assert _until(lambda: len(session.refusals) == 2)
    finally:
        give_up.set()
        thread.join(timeout=2)

    assert [(n, b) for n, b, _ in session.refusals] == [
        ("fix_hold", Box("jake")), ("stop", Box("sam"))
    ]
    assert all("waiting for the animal's return" in why for _, _, why in session.refusals)
    assert session.staged == ()
    assert session.stop_kind == "completed", "a late stop changes nothing"


def test_a_fault_skipped_the_release_and_the_return_can_still_land(tmp_path):
    """Review Focus 4, and P4d-2a spec §1 item 3: a fault re-raises past the release
    at the end of `run()`, and `welfare` refuses a return for a head still fixed.
    `await_return` releases it before its own loop runs.

    **Task 8:** the return itself is the terminal's alone now, called from another
    thread once the release has happened -- the same shape `cli._close_interval`
    drives -- not the link's: the console route this test used to land it by is
    gone."""

    class Broken:
        def deliver(self, ml: float) -> None:
            raise RuntimeError("solenoid did not answer")

    link = Simulated()
    session = Session(
        _spec(tmp_path, trials=200), card=Card(), pump=Broken(), link=link,
        wall_clock=lambda: WALL_NOW,
    )
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=WALL_NOW)
    with pytest.raises(RuntimeError, match="solenoid"):
        session.run()
    assert session.welfare.released_wall_at is None, "the gap this test closes"

    thread, give_up = _awaiting(session)
    try:
        assert _until(lambda: session.welfare.released_wall_at is not None)
        session.returned_to_cage(at=WALL_NOW, by=Box("jake"))
        assert _until(lambda: session.phase == "closed")
    finally:
        give_up.set()
        thread.join(timeout=2)

    assert session.welfare.released_wall_at is not None
    assert session.welfare.returned_wall_at is not None
    assert link.published[-1].phase == "closed"
    assert link.published[-1].stop_kind == "fault"


def test_a_card_fault_releasing_the_head_after_the_loop_is_published_then_raised(
    tmp_path,
):
    """**Final review M7.** The head release `await_return` makes on entry sat outside
    its fault handler, so a card that failed strobing `HEAD_RELEASED` escaped with no
    fault frame -- the session's last word stayed whatever the loop said, and a
    console could not tell the post-loop phase had failed. It is inside now, and gets
    the one frame naming the fault that everything else there gets.

    `give_up` is set by a timer, as in the test above, so a release that no longer
    raises ends this with `DID NOT RAISE` rather than polling forever."""

    class Broken:
        def deliver(self, ml: float) -> None:
            raise RuntimeError("solenoid did not answer")

    link, card = Simulated(), Card()
    session = Session(
        _spec(tmp_path, trials=200), card=card, pump=Broken(), link=link,
        wall_clock=lambda: WALL_NOW,
    )
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=WALL_NOW)
    with pytest.raises(RuntimeError, match="solenoid"):
        session.run()
    published = len(link.published)

    def emit(code: int) -> None:
        raise OSError("the card did not answer")

    card.emit = emit
    give_up = threading.Event()
    deadline = threading.Timer(5.0, give_up.set)
    deadline.start()
    try:
        with pytest.raises(OSError, match="did not answer"):
            session.await_return(give_up, heartbeat=0.01)
    finally:
        deadline.cancel()

    assert len(link.published) == published + 1, "one frame naming the fault"
    assert link.published[-1].stop_kind == "fault"
    assert "after the loop" in link.published[-1].stopped_because
    assert "the card did not answer" in link.published[-1].stopped_because


def _cage_side_bounds() -> Bounds:
    """A cage-side config (S13, see `test_welfare._home_bounds`): the same fluid
    floor as `_bounds()` but **no `out_of_cage` ceiling** -- `welfare.Welfare`
    refuses a `Deployment.CAGE_SIDE` session declared *with* one, since the animal
    never left home and there is no interval for that ceiling to bound."""
    return Bounds(
        subject="A",
        ceilings={"reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL")},
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def test_a_cage_side_session_has_no_return_to_await(tmp_path):
    link = Simulated()
    spec = _spec(
        tmp_path, trials=3, deployment=Deployment.CAGE_SIDE, bounds=_cage_side_bounds(),
        task=str(_sessions.head_free_task(tmp_path / "task")),
    )
    session = Session(spec, card=Card(), pump=Pump(), link=link, wall_clock=lambda: WALL_NOW)
    session.observe = _trial_budget(spec)
    session.run()
    published = len(link.published)

    session.await_return(threading.Event(), heartbeat=0.01)

    assert len(link.published) == published


def test_await_return_before_the_loop_is_refused(tmp_path):
    session = _chaired(tmp_path)
    session.left_cage(at=WALL_NOW)

    with pytest.raises(RuntimeError, match="before run"):
        session.await_return(threading.Event())


def test_a_fault_after_the_loop_is_published_then_raised(tmp_path, monkeypatch):
    """Fix round 1: a fault raised while `await_return`'s own loop is running must
    mirror `run()`'s one-frame-then-propagate rule rather than leaving `phase` stuck
    at `awaiting_return` forever with no fault frame, which is what a background
    thread dying with an unjoined traceback would otherwise look like from a
    console.

    **Task 8:** this used to reproduce the fault through a queued console
    `ReturnedToCage` reaching a failed `_note` write, drained from inside this
    loop -- that route is gone, and `returned_to_cage` runs only on the terminal's
    own thread now (`test_a_failed_row_write_is_never_swallowed` above already pins
    that a failed write there is not swallowed). What is still `await_return`'s own
    work to fail at is publishing a frame, so this drives the same
    publish-then-raise contract through that instead: the loop's first `publish()`
    raises, and the `except` block's own recovery `publish()` -- the one frame
    naming the fault -- must still get out before the original exception does."""

    calls: list = []

    def _boom(telemetry) -> None:
        calls.append(telemetry)
        if len(calls) == 1:
            raise OSError("disk full")

    link, wall = Simulated(), _Wall(WALL_NOW)
    session = _fixed_and_run(tmp_path, link, wall)
    monkeypatch.setattr(link, "publish", _boom)

    # **Bounded, so a loop that never publishes fails here rather than hanging**
    # (Task 10's mutation gate). `await_return` ends only on a return, a fault or
    # `give_up`, and this test supplies no return, so its only way out is the
    # publish it expects to fail. With `Session._publish` neutered that publish
    # never happens, and an unset `give_up` kept this call -- on the test's own
    # thread -- looping until the harness's 300 s timeout, which it reported as
    # "timed out" rather than as a test noticing. The timer sets `give_up` long
    # after a working `_publish` has raised; if it fires, `pytest.raises` reports
    # the missing exception.
    give_up = threading.Event()
    deadline = threading.Timer(5.0, give_up.set)
    deadline.start()
    try:
        with pytest.raises(OSError, match="disk full"):
            session.await_return(give_up, heartbeat=0.01)
    finally:
        deadline.cancel()

    assert len(calls) == 2, "the fault frame must still be published after the first fails"
    assert session.stop_kind == "fault"
    assert "disk full" in session.stopped_because


# ---------------------------------------------------------------------------
# Task 9: the in-session clock, apart from out-of-cage (P4d-2a spec §10 item 3)
# ---------------------------------------------------------------------------


def test_open_writes_a_session_opened_row_and_a_second_call_raises(tmp_path):
    wall = _Wall(WALL_NOW)
    spec = _spec(
        tmp_path, trials=3, deployment=Deployment.CAGE_SIDE, bounds=_cage_side_bounds()
    )
    session = Session(spec, card=Card(), pump=Pump(), wall_clock=wall)

    session.open()

    assert session.opened_wall_at == WALL_NOW
    rows = _welfare_notes(session)
    assert [row["kind"] for row in rows] == ["session opened"]
    assert rows[0]["was"] == WALL_NOW

    with pytest.raises(RuntimeError, match="open"):
        session.open()


def test_end_refuses_before_open_and_a_second_call_after(tmp_path):
    wall = _Wall(WALL_NOW)
    spec = _spec(
        tmp_path, trials=3, deployment=Deployment.CAGE_SIDE, bounds=_cage_side_bounds()
    )
    session = Session(spec, card=Card(), pump=Pump(), wall_clock=wall)

    with pytest.raises(RuntimeError, match="open"):
        session.end()

    session.open()
    wall.at = WALL_NOW + 42.0
    session.end()

    assert session.ended_wall_at == WALL_NOW + 42.0
    rows = _welfare_notes(session)
    assert [row["kind"] for row in rows] == ["session opened", "session ended"]
    assert rows[-1]["was"] == WALL_NOW + 42.0

    with pytest.raises(RuntimeError, match="end"):
        session.end()


def test_run_opens_the_in_session_clock_itself_if_nothing_has(tmp_path):
    """The backstop for a direct API user who never calls `open()` -- `wlx run`
    calls it explicitly and earlier still (`tests/test_cli.py`), so this is the
    only path that ever reaches `run()`'s own call."""
    session = _session(_spec(tmp_path, trials=3))
    assert session.opened_wall_at is None

    session.run()

    assert session.opened_wall_at is not None
    kinds = [row["kind"] for row in _welfare_notes(session)]
    # `_session()` already marked the departure before `run()` was ever called
    # (see its own docstring), so `session opened` lands second here -- this test
    # is about `run()` opening the clock at all, not about row order, which
    # `tests/test_cli.py` pins for `wlx run`'s own call sequence.
    assert kinds == ["departure", "session opened"]


def test_in_session_seconds_advances_with_the_wall_and_stops_after_end(tmp_path):
    """P4d-2a spec §10 item 3: `Telemetry.in_session_seconds` reads
    `(ended_wall_at or wall_now) - opened_wall_at` -- `None` before `open()`, moving
    with the wall while the session is open, and frozen the instant `end()` has run.

    Cage-side, so no departure or head-fixation mark is needed just to ask
    `Telemetry.of` for a frame -- `welfare.out_of_cage_seconds` answers `None`
    outright rather than requiring one, and this test is about the clock `welfare`
    never sees at all.
    """
    wall = _Wall(WALL_NOW)
    spec = _spec(
        tmp_path, trials=3, deployment=Deployment.CAGE_SIDE, bounds=_cage_side_bounds()
    )
    session = Session(spec, card=Card(), pump=Pump(), wall_clock=wall)
    scheduler = Scheduler(
        blocks=[Block(name="only", conditions=[Condition("only", {}, target=1)])],
        seed=0,
    )
    tally = Tally()

    def frame() -> Telemetry:
        return Telemetry.of(session, tally, scheduler, index=0)

    assert session.opened_wall_at is None
    assert frame().in_session_seconds is None, "no clock before open()"

    session.open()
    assert frame().in_session_seconds == pytest.approx(0.0)

    wall.at = WALL_NOW + 90.0
    assert frame().in_session_seconds == pytest.approx(90.0), "moves with the wall"

    wall.at = WALL_NOW + 150.0
    session.end()
    assert frame().in_session_seconds == pytest.approx(150.0)

    wall.at = WALL_NOW + 999.0
    assert frame().in_session_seconds == pytest.approx(150.0), (
        "must not advance after end()"
    )


def test_the_in_session_clock_bounds_nothing(tmp_path):
    """P4d-2a spec §10 item 3, in the brief's own words: **it bounds nothing.** A
    session open thirteen hours by the wall, whose departure was only an hour ago,
    must have `must_stop` and `approaching_limit` say nothing about it -- both read
    `welfare` alone, and `welfare` never receives `opened_wall_at`/`ended_wall_at`
    (nothing in this file passes either to it, and `Welfare.__init__` takes no such
    argument)."""
    wall = _Wall(WALL_NOW)
    # Eight hours: well short of the thirteen the in-session clock will read,
    # so a `must_stop`/`approaching_limit` answer here can only be about the
    # departure, one hour old, never about the in-session clock this test is
    # actually asking about.
    spec = _spec(tmp_path, trials=3, bounds=_bounds(out_of_cage=28_800.0))
    session = Session(spec, card=Card(), pump=Pump(), wall_clock=wall)
    session.open()

    # Thirteen hours after the session opened -- the reading everything below is
    # taken at -- with the departure marked an hour before *that* instant, not
    # before the session's own opening.
    wall.at = WALL_NOW + 13 * 3_600.0
    session.left_cage(at=wall.at - 3_600.0, confirmed=True)

    scheduler = Scheduler(
        blocks=[Block(name="only", conditions=[Condition("only", {}, target=1)])],
        seed=0,
    )
    frame = Telemetry.of(session, Tally(), scheduler, index=0)
    assert frame.in_session_seconds == pytest.approx(13 * 3_600.0), (
        "the session really has been open thirteen hours"
    )

    assert session.welfare.must_stop(session.wall_now()) is None
    assert session.welfare.approaching_limit(session.wall_now()) is None
    assert frame.duration_warning is None


# --- what the browser console reads (P4d-2b b1) ------------------------------


def test_a_session_keeps_the_last_sixty_outcomes_as_the_record_wrote_them(tmp_path):
    """Spec §4.1: the Runtime pane's ticks. **The record's own strings**, `hang`
    included: one string is computed and handed to both, so a tick can never say what
    `trials.jsonl` does not."""
    session = _session(_spec(tmp_path, trials=100))
    assert session.recent_outcomes == ()

    session.run()

    recorded = [
        json.loads(line)["outcome"]
        for line in (session.directory / "trials.jsonl").read_text().splitlines()
    ]
    assert len(recorded) == 100
    assert session.recent_outcomes == tuple(recorded[-RECENT_OUTCOMES:])
    assert len(session.recent_outcomes) == RECENT_OUTCOMES == 60


def test_the_parameters_a_console_shows_are_the_declarations_then_the_ceilings(
    tmp_path,
):
    """Spec §3: the parameter pane is generated from `params`. The task's own
    declarations with their current values, then each ceiling a console could stage
    -- and not the out-of-cage ceiling, which is the limit a clock runs against and
    not a task setting."""
    session = _session(_spec(tmp_path))
    declared = _load_task(Path("tasks/fixation_detection.py")).params

    rows = session.parameters
    by_name = {row[0]: row for row in rows}

    assert [row[0] for row in rows[: len(declared)]] == [p.name for p in declared]
    fix_hold = next(p for p in declared if p.name == "fix_hold")
    # Before a run, no card says where its value comes from (schema 19), nor offers the timing
    # switch (schema 22): `None`, `()`, `None`, `None`, `None`, `None`, `None`, as a ceiling's never does.
    assert by_name["fix_hold"] == (
        "fix_hold",
        fix_hold.unit,
        fix_hold.low,
        fix_hold.high,
        0.3,
        False,
        fix_hold.choices,
        None,
        (),
        None,
        None,
        None,
        None,
        None,
        # Why each limit stands (schema 22; the console settings plan's Task 4): the standard
        # reason for a lowest of 0, and the task's for its state ending at 10 s (Task 5).
        {"low": "below 0 cannot be",
         "high": "the state ends at 10 s, so a longer hold cannot finish"},
        # What it gives each object in degrees (schema 22; the console settings plan's Task 6):
        # none before a run, and none for a timing setting.
        None,
        # A color setting's card (schema 22; the console settings plan's Task 7): none for a
        # timing setting.
        None,
        # Its section and whether it differs from the task's start (schema 22; the plan's Task 9):
        # a setting in seconds naming none is Timing, and the task's start is no change.
        "Timing", False,
        # What its box needs (schema 23; the console interface plan's Task 3): not whole, its
        # unit's step, its start, no plain name or sentence, no group, no percent, no pairings,
        # and no change in force before a run.
        False, 0.05, fix_hold.start, "", "", None, False, None, None, (),
    )
    assert by_name["reward_correct"] == (
        "reward_correct", "mL", 0.0, 0.40, 0.15, True, (), None, (), None, None, None, None, None,
        None, None, None, "Ceilings", False,
        False, 0.01, None, "", "", None, False, None, None, ())
    # Each setting's choices, seventh (schema 18, XC-401's fix round, M2): a pair is shown as a
    # position only for a setting whose choices declare one.
    looks = next(p for p in declared if p.name == "target_appearance")
    assert by_name["target_appearance"][6] == looks.choices != ()
    assert "out_of_cage" not in by_name


def test_a_parameter_nobody_set_is_unset_not_zero(tmp_path):
    spec = _spec(tmp_path)
    del spec.values["fix_hold"]
    session = _session(spec)

    values = {row[0]: row[4] for row in session.parameters}

    assert values["fix_hold"] is None


def test_a_session_holds_its_task_to_the_setup_it_runs_in(tmp_path):
    """Check 8 and the setup check ran only in the tests until direct view part 2:
    `run()` called `check()` without a geometry. `fixation_detection` is written for
    direct view, so in the stereoscope it is refused, naming both."""
    # Its starting 10° fits the mask now that no ±16° is declared (the PI, 2026-11-16, "Hard
    # limits only where impossible"), so the task that starts at 16°, what the range reached, is
    # the one refused: an open side is held at its start at load.
    text = fixture_text("fixation_detection")
    old = 'Param("target_x", unit="deg", start=10.0)'
    assert text.count(old) == 1
    far = tmp_path / "far.py"
    far.write_text(text.replace(old, 'Param("target_x", unit="deg", start=16.0)'))
    session = _session(_spec(tmp_path, geometry=STEREOSCOPE, task=str(far)))

    with pytest.raises(SystemExit) as refused:
        session.run()

    # The setups' mismatch is a warning (XC-352's A12); 16°, beyond the mask, still refuses.
    assert "stimulus-off-screen" in str(refused.value) and "wrong-setup" not in str(refused.value)


def test_the_config_snapshot_records_the_setup_it_ran_in(tmp_path):
    """Direct-view spec §3: the choice is "written into the session snapshot and the
    session record" -- the field, and which files it was built from."""
    session = _session(
        _spec(
            tmp_path,
            trials=1,
            geometry=DIRECT,
            rig_config="tests/_rig.py",
            subject_settings="",
        )
    )
    session.run()

    config = json.loads((session.directory / "config.json").read_text())
    assert config["setup"]["view"] == "direct"
    assert config["setup"]["half_ipd_cm"] is None
    assert config["setup"]["half_ipd_nominal"] is None, "direct view has no half-IPD"
    assert config["setup"]["viewing_distance_cm"] == DIRECT.viewing_distance_cm
    assert len(config["setup"]["housings"]) == 2
    assert config["versions"]["rig"] == "tests/_rig.py"
    assert config["versions"]["subject_settings"] == ""
    # What a disparity d means in this record (the PI, 2026-10-19, "Keep longitude, say so"): the
    # two eyes' images d apart in azimuth longitude, per-axis horizontal degrees (STE-07).
    assert config["setup"]["disparity_convention"] == "azimuth-longitude"


def test_a_session_cannot_be_specified_without_a_field():
    """The carry from direct view part 1: a missing geometry fails loudly. Required,
    as `bounds` is, so it fails before a session exists."""
    fields = {f.name for f in dataclasses.fields(SessionSpec)}
    required = {
        f.name
        for f in dataclasses.fields(SessionSpec)
        if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING
    }
    assert "geometry" in fields and "geometry" in required


def test_the_config_snapshot_names_the_bounded_config_it_ran_under(tmp_path):
    """S9a §3's "which bounded config" had no source: `SessionSpec` holds `Bounds`,
    never the file it came from. It is recorded where the task and allocation are."""
    session = _session(_spec(tmp_path, trials=2, bounds_config="subjects/A/bounds.py"))

    session.run()

    config = json.loads((session.directory / "config.json").read_text())
    assert config["versions"]["bounds"] == "subjects/A/bounds.py"


def test_a_sessions_config_says_what_it_is_for(tmp_path):
    made = _sessions.session(tmp_path)
    made.spec.session_kind = "recording"
    made.open()

    config = json.loads((made.directory / "config.json").read_text())
    assert config["session_kind"] == "recording"


def test_a_session_for_something_else_is_refused_when_it_is_built(tmp_path):
    spec = _sessions.session(tmp_path).spec
    with pytest.raises(ValueError, match="training, piloting or recording"):
        Session(dataclasses.replace(spec, session_kind="demo"))


def test_a_recording_session_refuses_a_task_its_kind_does_not_accept(tmp_path, monkeypatch):
    """Review Focus 4, `Session.run`'s own backstop: a warning its kind does not accept. No
    finding is one since COL-02's revision (the PI, 2026-10-11), so a stand-in is. **And nothing
    of the run is strobed or written** (the engine B final review): the animal is out of its cage,
    so the refusal is `run`'s alone, never `welfare.preflight`'s."""
    monkeypatch.setattr("wl_xcon.taskd.check_task", lambda *a, **k: [Finding(
        "color-on-default", "names colors", blocking=False, accepted_in=NOT_RECORDING)])
    made = _sessions.session(tmp_path)
    made.spec.session_kind = "recording"
    made.open()
    made.left_cage(at=_sessions.WALL)
    strobed = list(made.card.codes)

    with pytest.raises(SystemExit, match="color-on-default"):
        made.run()

    assert made.card.codes == strobed
    assert not (made.directory / "runs.jsonl").exists()


def test_a_run_refused_by_its_backstop_says_the_findings_through_the_terminal_guard(
    tmp_path, monkeypatch
):
    """The backstop's refusal quotes the task, as `wlx run`'s does: through `_printable`."""
    made = _sessions.session(tmp_path)
    made.open()
    monkeypatch.setattr("wl_xcon.taskd.check_task",
                        lambda *a, **k: [Finding("E1", "forged\x1b[2J\nSTOPPED: forged")])

    with pytest.raises(SystemExit) as refused:
        made.run()

    assert "\n  E1: forged\ufffd[2J\ufffdSTOPPED: forged" in str(refused.value)
    assert "\x1b" not in str(refused.value)


def test_a_session_with_no_calibration_runs_nothing(tmp_path):
    """Call 19's backstop, for a caller that gives a session no calibration: since XC-352's E1
    neither `wlx taskd` nor `wlx run` does, the default standing in for a record that will not
    load; `run` refuses one."""
    made = _sessions.session(tmp_path)
    made.spec.calibration = None
    made.open()

    with pytest.raises(SystemExit, match="no color calibration is loaded"):
        made.run()
    assert json.loads((made.directory / "config.json").read_text())["calibration"] is None
    assert not (made.directory / "runs.jsonl").exists()


def test_a_sessions_config_and_each_start_row_name_its_calibration(tmp_path):
    session = _session(_spec(tmp_path, trials=1))

    session.run()

    config = json.loads((session.directory / "config.json").read_text())
    rows = [json.loads(line) for line in (session.directory / "runs.jsonl").read_text().splitlines()]
    assert config["calibration"] == {
        "id": "srgb-standard", "standard": True, "measured_on": "",
        # Engine build A2: how its cone colors became light (A2's Q2 and Q4).
        "cones": {
            "observer": {
                "name": "CIE 2006 10°", "data": "10.25039/CIE.DS.nxsqeri8", "field_deg": 10.0,
                "peak_optical_density": [0.38, 0.38, 0.30], "macular_density_460nm": 0.095,
                "lens_density_400nm": 1.7649, "luminosity": "V_F,10",
                "luminosity_weights": [0.69283932, 0.34967567],
                "interpolation": "linear between the table's 5 nm points; zero outside 390-830 nm",
            },
            "via": "the inverse of the CIE's LMS-to-XYZ_F,10 matrix applied to the sRGB "
                   "standard's CIE 1931 XYZ, a use outside the CIE's definition",
            "luminance": "the standard's CIE 1931 Y, which the CIE's matrix equates with V_F,10",
            "dkl": "lum is luminance contrast under V_F,10; l_m and s_lm are pooled cone contrast "
                   "along their isolating directions, +l_m raising L, +s_lm raising S",
        },
    }
    assert [r["calibration"] for r in rows if r["event"] == "start"] == ["srgb-standard"]


HEAD = Entry("head free", "the head is free", SESSION_KINDS)
COLOR = Entry("color-on-default", "names colors", NOT_RECORDING)


def test_a_warning_is_accepted_once_and_recorded_once(tmp_path):
    made = _sessions.session(tmp_path)
    made.open()

    made.accept([HEAD, COLOR], by=Box("jake"), how="open", run=None)
    made.accept([HEAD], by=Box("ann"), how="start", run=0)

    rows = [json.loads(line) for line in (made.directory / "warnings.jsonl").read_text().splitlines()]
    assert [(r["code"], r["by"]["name"]) for r in rows] == [("head free", "jake"), ("color-on-default", "jake")]
    assert [(w[0], w[3]) for w in made.warnings] == [("head free", Box("jake")), ("color-on-default", Box("jake"))]
    assert made.accepted_keys() == {HEAD.key, COLOR.key}


def test_a_warning_the_sessions_kind_does_not_accept_is_never_accepted(tmp_path):
    made = _sessions.session(tmp_path)
    made.spec.session_kind = "recording"
    made.open()

    with pytest.raises(ValueError, match="does not accept"):
        made.accept([COLOR], by=Box("jake"), how="open", run=None)
    assert not (made.directory / "warnings.jsonl").exists()


def test_warnings_are_accepted_only_into_an_open_record(tmp_path):
    with pytest.raises(RuntimeError, match="open session"):
        _sessions.session(tmp_path).accept([HEAD], by=Box("jake"), how="open", run=None)


def test_an_unknown_accepted_earlier_is_carried_only_while_its_sentence_is_the_same(tmp_path):
    made = _sessions.session(tmp_path)
    made.open()
    made.accept([Entry("pump calibration", "no pump calibration", SESSION_KINDS)],
                by=Box("jake"), how="start", run=0)

    same = Preflight("t.py", (PreflightItem("pump calibration", "unknown", "no pump calibration"),))
    changed = Preflight("t.py", (PreflightItem("pump calibration", "unknown", "a new sentence"),))
    assert made.carried(same) == {"pump calibration": Box("jake")}
    assert made.carried(changed) == {}


def _accepted_rows(made) -> list[dict]:
    path = made.directory / "warnings.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_a_warning_whose_row_was_not_written_is_not_accepted(tmp_path, monkeypatch):
    """Nothing counts as accepted unless its row was written: the disk refuses the second
    row, the error surfaces (`test_a_failed_row_write_is_never_swallowed`'s rule), and that
    warning is still owed, so the next run's pre-flight asks for it again (Task 12)."""
    made = _sessions.session(tmp_path)
    made.open()
    write, written = SessionRecord.warning, []

    def second_refused(record, **row):
        if written:
            raise OSError("disk full")
        written.append(row["code"])
        write(record, **row)

    monkeypatch.setattr(SessionRecord, "warning", second_refused)

    with pytest.raises(OSError, match="disk full"):
        made.accept([HEAD, COLOR], by=Box("jake"), how="open", run=None)

    assert made.accepted_keys() == {HEAD.key}
    assert [row["code"] for row in _accepted_rows(made)] == ["head free"]
    assert [w[0] for w in made.warnings] == ["head free"]


def test_a_list_with_one_warning_the_kind_does_not_accept_writes_none_of_it(tmp_path):
    made = _sessions.session(tmp_path)
    made.spec.session_kind = "recording"
    made.open()

    refused = "a recording session does not accept color-on-default: names colors$"
    with pytest.raises(ValueError, match=refused):
        made.accept([HEAD, COLOR], by=Box("jake"), how="open", run=None)

    assert _accepted_rows(made) == [] and made.accepted_keys() == frozenset()


def test_warnings_given_as_a_generator_are_each_accepted(tmp_path):
    made = _sessions.session(tmp_path)
    made.open()

    made.accept((entry for entry in (HEAD, COLOR)), by=Box("jake"), how="open", run=None)

    assert [row["code"] for row in _accepted_rows(made)] == ["head free", "color-on-default"]
    assert made.accepted_keys() == {HEAD.key, COLOR.key}


def test_what_a_start_accepted_is_written_as_its_run_starts(tmp_path):
    session = _session(_spec(tmp_path, trials=1))

    session.run(accepted=[Entry("pump calibration", "no pump calibration", SESSION_KINDS)], by=Box("jake"))

    rows = [json.loads(line) for line in (session.directory / "warnings.jsonl").read_text().splitlines()]
    assert [(r["code"], r["how"], r["run"], r["by"]) for r in rows] == [
        ("pump calibration", "start", 0, {"kind": "box", "name": "jake"})]


def test_a_run_refused_by_its_backstop_writes_no_accepted_warning(tmp_path, monkeypatch):
    """The engine B plan, call 23: the rows are written once both refusals pass."""
    monkeypatch.setattr("wl_xcon.taskd.check_task", lambda *a, **k: [Finding(
        "color-on-default", "names colors", blocking=False, accepted_in=NOT_RECORDING)])
    made = _sessions.session(tmp_path)
    made.spec.session_kind = "recording"
    made.open()

    with pytest.raises(SystemExit):
        made.run(accepted=[Entry("pump calibration", "no pump calibration", SESSION_KINDS)])
    assert not (made.directory / "warnings.jsonl").exists()


# ---------------------------------------------------------------------------
# M8 (P4d-2b b2a): a malformed setting is refused and never ends the session
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "value", "said"),
    [
        ("fix_hold", "abc", "'fix_hold' takes a number (s)"),
        ("fix_hold", True, "'fix_hold' takes a number (s)"),
        ("reward_correct", "lots", "'reward_correct' is a welfare ceiling and takes a number"),
        ("reward_correct", False, "'reward_correct' is a welfare ceiling and takes a number"),
    ],
)
def test_a_malformed_setting_is_refused_and_the_session_runs_on(tmp_path, name, value, said):
    """M8, the backstop behind the decoder: a value that is not a number reaches
    `Session.set` only from inside this process (the wire refuses it first), and it is
    refused with a sentence rather than raising `TypeError` out of `bounds._finite`,
    which `run()`'s fault handler turned into the end of the session."""
    link = Simulated()
    link.queue(SetParameter(name=name, value=value, by=Box("jake")))
    session = _session(_spec(tmp_path, trials=5), link=link)

    session.run()

    assert session.stop_kind == "completed"
    assert [(n, b) for n, b, _ in session.refusals] == [(name, Box("jake"))]
    assert said in session.refusals[0][2]


def _warned(session) -> list[dict]:
    path = session.directory / "warnings.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_a_live_value_past_its_declared_bound_is_refused_saying_the_limits_reason(tmp_path):
    """XC-352's D2 (the PI, 2026-10-11) accepted a value outside its range with a warning that the
    task was not designed for it; **the PI's 2026-11-16 "Hard limits only where impossible"
    replaces it** (the console settings plan's Task 4): a fixation point's luminance of 90, past
    the PI's 80 cd/m2 (COL-29, the bound the reference task keeps), is refused as it is offered,
    saying the limit and its reason, the previous value standing, no warning written and nothing
    on the feed but the refusal."""
    link = Simulated()
    link.queue(SetParameter(name="fix_luminance", value=90.0, by=Box("jake")))
    session = _session(_spec(tmp_path, trials=3), link=link)

    session.run()

    assert session.refusals == [("fix_luminance", Box("jake"), (
        "'fix_luminance' at 90 is refused, and the previous value stands: past-limit: "
        "'fix_luminance' at 90 cd/m2 is above its 80: white on the default calibration, the "
        "published sRGB 80 cd/m² (COL-29)"))]
    assert session.spec.values["fix_luminance"] == 40.0 and _warned(session) == []
    assert not [c for c in session.controls if c[0] == "warning"]


def test_a_live_value_that_would_put_the_target_off_screen_is_refused_saying_so(tmp_path):
    """XC-352's D2: "refuse only what would break the run (off screen, ...), saying what". A
    target 40° out is off direct view's screen: refused, the previous value stands, and no
    warning is recorded. The reference task declares no range for it (the PI, 2026-11-16), so it
    is refused as off the field, the layout at the value it leaves (`Session._laid_out`); a task
    that declares ±16°, as this one did, refuses it past its declared 16° first since the
    console settings plan's Task 4 (`past-limit`)."""
    link = Simulated()
    link.queue(SetParameter(name="target_x", value=40.0, by=Box("jake")))
    path = tmp_path / "ranged_target.py"
    text = fixture_text("fixation_detection")
    old = 'Param("target_x", unit="deg", start=10.0)'
    assert text.count(old) == 1
    path.write_text(text.replace(old, 'Param("target_x", unit="deg", low=-16.0, high=16.0, '
                                      'start=10.0, why="a stand-in")'))
    session = _session(_spec(tmp_path / "ranged", trials=3, task=str(path)), link=link)
    opened = Simulated()
    opened.queue(SetParameter(name="target_x", value=40.0, by=Box("jake")))
    open_range = _session(_spec(tmp_path / "open", trials=3), link=opened)

    session.run()
    open_range.run()

    (refusal,) = session.refusals
    assert refusal[:2] == ("target_x", Box("jake"))
    assert "past-limit: 'target_x' at 40 deg is above its 16" in refusal[2]
    (off,) = open_range.refusals
    assert off[2].startswith("'target_x' at 40 is refused, and the previous value stands: the "
                             "layout it leaves refuses it: stimulus-off-screen: ")
    assert open_range.spec.values["target_x"] == 10.0 and _warned(open_range) == []
    assert session.spec.values["target_x"] == VALUES["target_x"] and _warned(session) == []


def test_a_live_set_size_that_draws_the_array_on_itself_is_refused_and_a_larger_one_staged(
    tmp_path,
):
    """The final review's I1, through `Session.set`: `visual_search` at a billion objects, which
    the run would stall building, is refused, and nothing is staged -- past its twelve first, as
    thirteen is, since the console settings plan's Task 4 made every declared bound hard
    (`past-limit`), the widened checks then saying its objects would be drawn on one another."""
    values = {"fix_acquisition": 4.0, "fix_hold": 0.3, "response_deadline": 0.6,
              "target_hold": 0.2, "fix_window": 2.0, "object_window": 0.5,
              "array_eccentricity": 8.0, "set_size": 6, "target_index": 0,
              "array_rotation": 0.0, "fix_luminance": 40.0}
    session = _session(_spec(tmp_path, trials=3, task="tasks/visual_search.py", values=values))
    session.open()

    with pytest.raises(Exceeded, match="past-limit: 'set_size' at 1e\\+09 objects is above its 12"):
        session.set("set_size", 1e9, by=Box("console"))
    assert not session.staged
    with pytest.raises(Exceeded, match="past-limit: 'set_size' at 13 objects is above its 12"):
        session.set("set_size", 13, by=Box("console"))
    assert not session.staged
    found = beyond_range(session._task, {"set_size": 1e9}, session.allocation,
                         geometry=session.spec.geometry, calibration=session.spec.calibration)
    assert "overlapping-objects" in {f.code for f in found if f.blocking}


def _layout_warns(monkeypatch) -> None:
    """A stand-in for the layout checks (`taskd.laid_out`) that warns at every value of
    `fix_window` but the reference task's start, saying the value: the reference task's own layout
    warns of nothing inside its ranges."""
    def warned(task, values, **kwargs):
        window = values.get("fix_window")
        return [] if window == VALUES["fix_window"] else [Finding(
            "crowded-array", f"crowded at {window:g}", blocking=False, accepted_in=SESSION_KINDS,
            subjects=(f"window at {window:g}",))]

    monkeypatch.setattr("wl_xcon.taskd.laid_out", warned)


def test_a_live_value_whose_widened_checks_raise_or_whose_warning_cannot_be_written_is_refused(
    tmp_path, monkeypatch
):
    """Nothing but `Exceeded` leaves `set` for a value outside its range (`Session._command`
    catches it alone): a check that raises refuses the value, and the session runs on. **Since the
    console settings plan's Task 4** a value outside its range is refused as past its limit, so a
    warning it writes is the layout's, for a value inside (`Session._laid_out`): a layout check
    that raises, a warning row that cannot be written, or a finding no warning can be made of,
    refuses the value, the session running on."""
    monkeypatch.setattr("wl_xcon.taskd.beyond_range", lambda *a, **k: 1 / 0)
    link = Simulated()
    link.queue(SetParameter(name="fix_luminance", value=90.0, by=Box("jake")))
    raised = _session(_spec(tmp_path / "raised", trials=3), link=link)
    raised.run()
    monkeypatch.undo()

    monkeypatch.setattr("wl_xcon.taskd.laid_out", lambda *a, **k: 1 / 0)
    link = Simulated()
    link.queue(SetParameter(name="fix_window", value=4.0, by=Box("jake")))
    unjudged = _session(_spec(tmp_path / "unjudged", trials=3), link=link)
    unjudged.run()
    monkeypatch.undo()

    def refused(record, **row):
        raise OSError("disk full")

    _layout_warns(monkeypatch)
    monkeypatch.setattr(SessionRecord, "warning", refused)
    link = Simulated()
    link.queue(SetParameter(name="fix_window", value=4.0, by=Box("jake")))
    unwritten = _session(_spec(tmp_path / "unwritten", trials=3), link=link)
    unwritten.run()

    monkeypatch.undo()
    # Its warnings made into entries inside the same guard (Task 11's minor; the final review,
    # row 31): a finding no `Entry` can carry refuses the value too.
    _layout_warns(monkeypatch)
    monkeypatch.setattr("wl_xcon.taskd.of_findings", lambda found: [Entry("", "x", ())])
    link = Simulated()
    link.queue(SetParameter(name="fix_window", value=4.0, by=Box("jake")))
    unlisted = _session(_spec(tmp_path / "unlisted", trials=3), link=link)
    unlisted.run()

    for session, said in ((raised, "could not be run again with the range widened (ZeroDivisionError"),
                          (unjudged, "the layout it leaves could not be judged (ZeroDivisionError"),
                          (unwritten, "the layout's warning could not be recorded (OSError: disk "
                                      "full)"),
                          (unlisted, "the layout's warning could not be recorded (ValueError: a "
                                     "warning's code is text")):
        assert session.stop_kind == "completed"
        (refusal,) = session.refusals
        assert said in refusal[2] and session.spec.values["fix_window"] == VALUES["fix_window"]


def test_a_live_value_is_checked_with_the_values_staged_ahead_of_it(tmp_path, monkeypatch):
    """Task 11's minor (the final review, row 30): `_beyond_range` checks a value outside its
    range with every value staged ahead of it, so two queued values that break the run only
    together refuse the second. A stand-in check refuses the pair alone (the reference task has
    no such pair); left out, the staged value was read as the session's own, and both staged.
    (Two lights past the PI's 80 cd/m2 stand for the two values outside their ranges: the
    reference task keeps no other bound a window or a hold passes.)"""
    def judged(task, values, *args, **kwargs):
        if values["fix_luminance"] == 85.0 and values["target_luminance"] == 90.0:
            return [Finding("overlapping-windows", "the two windows collide")]
        return [Finding("outside-range", "outside", blocking=False, accepted_in=SESSION_KINDS)]

    monkeypatch.setattr("wl_xcon.taskd.beyond_range", judged)
    session = _session(_spec(tmp_path, trials=4))
    session.open()

    session.set("fix_luminance", 85.0, by=Box("jake"))
    with pytest.raises(Exceeded, match="refuse it: overlapping-windows: the two windows collide"):
        session.set("target_luminance", 90.0, by=Box("jake"))
    assert [name for name, *_ in session.staged] == ["fix_luminance"]


def test_a_live_value_whose_warning_its_sessions_kind_does_not_accept_is_refused_saying_so(
    tmp_path, monkeypatch
):
    """Task 11's minor (the final review, row 30): a warning outside the session's kind refuses
    the value as the widened checks' own refusal (`Finding.refuses`), never only once its row
    fails to be written. Every warning a check gives is accepted in every kind today, so a stand-
    in limited to training and piloting is checked in a recording session."""
    monkeypatch.setattr("wl_xcon.taskd.beyond_range", lambda *a, **k: [Finding(
        "color-on-default", "names colors", blocking=False, accepted_in=NOT_RECORDING)])
    session = _session(_spec(tmp_path, trials=4, session_kind="recording"))
    session.open()

    with pytest.raises(Exceeded, match="the load-time checks refuse it: color-on-default: names "
                                       "colors; the previous value stands"):
        session.set("fix_luminance", 90.0, by=Box("jake"))
    assert not session.staged and _warned(session) == []


def test_a_live_values_warning_is_said_once_on_the_feed_by_who_sent_it(tmp_path, monkeypatch):
    """Task 11's minor (the final review, row 30): each warning a value brings is said on the
    changes feed by the person who sent it, and once a session, as `warnings.jsonl` takes it
    once: the same value sent again says nothing new. **Since the console settings plan's Task 4**
    the warning is the layout's at the value (`Session._laid_out`), a value outside its range
    being refused: a stand-in layout warning at 4°, sent by jake and again by sam."""
    _layout_warns(monkeypatch)
    link = Simulated()
    link.queue(SetParameter(name="fix_window", value=4.0, by=Box("jake")))
    link.queue(SetParameter(name="fix_window", value=4.0, by=Box("sam")))
    session = _session(_spec(tmp_path, trials=2), link=link)

    session.run()

    assert session.refusals == []
    warned = [c for c in session.controls if c[0] == "warning"]
    assert [(kind, by, said) for kind, by, _, said in warned] == [
        ("warning", Box("jake"), "crowded-array: crowded at 4 (on the trials of block 'session', "
                                 "condition 'session')")]
    assert [(row["code"], row["by"]["name"]) for row in _warned(session)] == [
        ("crowded-array", "jake")]


def test_a_type_error_in_a_setting_is_a_refusal_not_a_fault(tmp_path, monkeypatch):
    """The spec's second half of M8: `Session._command` refuses on a `TypeError` too,
    so no check `set` does not yet make can end a session with an animal in the
    chair."""

    def raises(self, name, value, by):
        raise TypeError("must be real number, not list")

    monkeypatch.setattr(Session, "set", raises)
    link = Simulated()
    link.queue(SetParameter(name="fix_hold", value=[0.4], by=Box("jake")))
    session = _session(_spec(tmp_path, trials=5), link=link)

    session.run()

    assert session.stop_kind == "completed"
    (refusal,) = session.refusals
    assert refusal[:2] == ("fix_hold", Box("jake"))
    assert "could not be checked" in refusal[2]
    assert "must be real number, not list" in refusal[2]


def test_a_malformed_ceiling_write_is_recorded_as_asked(tmp_path):
    """A refused write to a welfare ceiling goes to the session record (PI,
    2026-09-19), a malformed one included, with what was asked written as it came."""
    link = Simulated()
    link.queue(SetParameter(name="reward_correct", value="lots", by=Box("jake")))
    session = _session(_spec(tmp_path, trials=3), link=link)

    session.run()

    (row,) = _refusal_rows(session)
    assert row["name"] == "reward_correct"
    assert row["asked"] == "lots"
    assert row["by"] == {"kind": "box", "name": "jake"}


def test_a_ceiling_write_of_no_plain_type_is_recorded_as_its_repr(tmp_path):
    """XC-125. `set`'s ceiling guard (M8) refuses a value that is not a number, and
    `asked` is then written as its repr, so the refusal row is written whatever the
    value was. The wire never builds one (`link._setting`), so it is queued in
    process."""
    link = Simulated()
    link.queue(SetParameter(name="reward_correct", value=[0.4, "x"], by=Box("jake")))
    session = _session(_spec(tmp_path, trials=3), link=link)

    session.run()

    assert session.stop_kind == "completed"
    (row,) = _refusal_rows(session)
    assert row["name"] == "reward_correct"
    assert row["asked"] == "[0.4, 'x']"
    assert "takes a number" in row["why"]
    assert row["by"] == {"kind": "box", "name": "jake"}


def test_a_command_the_session_does_not_act_on_is_refused_not_a_fault(tmp_path):
    """A command type `_command` has no branch for -- a newer console's, say -- is
    refused under its kind and the session runs on, the rule `drain` already applies
    to an unknown kind on the wire."""

    class Recenter:
        KIND = "recenter"

        def __init__(self, by: Box) -> None:
            self.by = by

    link = Simulated()
    link.queue(Recenter(by=Box("jake")))
    session = _session(_spec(tmp_path, trials=3), link=link)

    session.run()

    assert session.stop_kind == "completed"
    assert session.refusals == [
        (
            "recenter",
            Box("jake"),
            "a 'recenter' command is not one this session acts on, so it is refused",
        )
    ]


# ---------------------------------------------------------------------------
# P4d-2b b2a: pause and resume (spec §5.1)
# ---------------------------------------------------------------------------

#: The three framework codes b2a allocates (`tasks/allocation.py`).
PAUSE_CODE, RESUME_CODE, MARK_CODE = 4131, 4132, 4133

#: How many times a `_Scripted` session may drain its commands. The loop drains once
#: at each trial boundary and once in each paused wait, so these sessions -- a few
#: trials, at most a few hundred waits -- stay far below it.
PASS_BUDGET = 2_000


class _Scripted(Simulated):
    """A link whose `idle` -- the paused loop's one wait -- runs a script: on its Nth
    call it queues `script[N]`, moves `wall` on by `step` seconds, and calls `each`.

    **Ruling 10, for a paused loop**: a session still paused after `budget` waits
    fails -- `idle` raises, the session faults -- rather than holding the suite until
    the mutation harness kills it, which is what a neutered `Resume` would otherwise
    do here. **And for a paused loop that never waits**: with `Session._hold`
    neutered, the loop goes round the boundary draining and publishing with no trial
    and no `idle`, so neither budget moves and the suite hung until the harness's
    300 s; a session that drains more than `PASS_BUDGET` times fails the same way."""

    def __init__(self, script=None, wall=None, step=0.0, budget=200, each=None):
        super().__init__()
        self.script = dict(script or {})
        self.wall = wall
        self.step = step
        self.budget = budget
        self.each = each
        self.waits: list = []
        self.drains = 0

    def drain(self) -> list:
        self.drains += 1
        if self.drains > PASS_BUDGET:
            raise RuntimeError(
                f"drained {PASS_BUDGET} times: the loop is going round with no trial "
                f"and no wait (tests/test_taskd.py, Ruling 10)"
            )
        return super().drain()

    def idle(self, timeout: float) -> int:
        self.waits.append(timeout)
        if len(self.waits) > self.budget:
            raise RuntimeError(
                f"still paused after {self.budget} waits: nothing ended the pause "
                f"(tests/test_taskd.py, Ruling 10)"
            )
        if self.wall is not None:
            self.wall.at += self.step
        for command in self.script.get(len(self.waits), ()):
            self.queue(command)
        if self.each is not None:
            self.each()
        return super().idle(timeout)


def _walled(tmp_path, link, *, trials: int = 5, **spec) -> tuple[Session, "_Wall"]:
    """A head-fixed session whose wall follows its frames while trials run and moves
    only when a test moves it while paused (`_Scripted.step`)."""
    wall = _Wall(WALL_NOW)
    session = Session(
        _spec(tmp_path, trials=trials, **spec),
        card=Card(),
        pump=Pump(),
        link=link,
        wall_clock=wall,
    )
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=wall())
    # The frames' seconds, on top of wherever `at` stands: a paused wait moves `at`.
    wall.follow = session.now
    return session, wall


def _controls_rows(session: Session) -> list[dict]:
    path = session.directory / "controls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


class _Drained(Simulated):
    """A link that queues `script[n]` as the `n`th drain begins: the commands reach the loop at
    the boundary before trial `n - 1`."""

    def __init__(self, script):
        super().__init__()
        self.script, self.drains = dict(script), 0

    def drain(self) -> list:
        self.drains += 1
        for command in self.script.get(self.drains, ()):
            self.queue(command)
        return super().drain()


def _near_far(**block) -> Block:
    return Block(name="b", conditions=[Condition("near", {"target_x": 5.0}, target=4),
                                       Condition("far", {"target_x": 12.0}, target=4)], **block)


def test_a_person_clears_a_trial_from_a_conditions_count_and_it_is_recorded(tmp_path):
    """The PI, 2026-10-11: "there should be some way in the console to manually advance beyond or
    clear a specific trial in the count", recorded. The block owes `near` one trial fewer; the
    control row and the run's end row say who and where; a clear of a condition the block does not
    have is refused with the sentence, and changes nothing."""
    link = _Drained({3: [Training(setting="clear", on=True, by=Box("jake")),
                         ClearOwed(condition="near", by=Box("jake")),
                         ClearOwed(condition="nowhere", by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=[_near_far()]), link=link)

    session.run()

    rows = _trial_rows(session)
    assert sum(r["condition"] == "near" and r["counting"] != "owed" for r in rows) == 3
    assert sum(r["condition"] == "far" and r["counting"] != "owed" for r in rows) == 4
    (cleared,) = [row for row in _controls_rows(session) if row["kind"] == "clear"]
    assert (cleared["condition"], cleared["block"], cleared["by"], cleared["trial_index"]) == (
        "near", "b", {"kind": "box", "name": "jake"}, 2)
    (end,) = [row for row in _runs(session) if row["event"] == "end"]
    assert [(s["condition"], s["trials"], s["because"], s["possible_avoidance"], s["by"],
             s["after_trial"]) for s in end["shortfalls"]] == [
        ("near", 1, "cleared", False, {"kind": "box", "name": "jake"}, 1)]
    assert [(name, why) for name, _, why in session.refusals] == [
        ("clear", "block 'b' has no condition 'nowhere', so nothing is cleared")]


def test_a_clear_sent_while_paused_is_applied_at_once(tmp_path):
    """The paused loop drains commands too (`_hold`), and a clear is applied there, before the
    resume: routed beside the pause, outside `Session._command`'s welfare-listed parts."""
    link = _Scripted(script={1: [Training(setting="clear", on=True, by=Box("sam")),
                                 ClearOwed(condition="near", by=Box("sam"))],
                             2: [Resume(by=Box("sam"))]}, step=1.0)
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=400, blocks=[_near_far()])
    link.wall = wall

    session.run()

    kinds = [row["kind"] for row in _controls_rows(session)]
    assert kinds[:4] == ["pause", "training", "clear", "resume"]
    assert session.stop_kind == "completed"


def test_a_trainer_switches_drumming_on_for_the_run_and_every_row_says_so(tmp_path):
    """The PI, 2026-10-11: drumming switched on by the trainer, and recorded: a control row naming
    who switched it and to what, and every trial row from then on drawn while drumming."""
    link = _Drained({1: [Drum(scope="run", by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=[_near_far()]), link=link)

    session.run()

    (switched,) = [row for row in _controls_rows(session) if row["kind"] == "drum"]
    assert (switched["scope"], switched["was"], switched["now"], switched["by"]) == (
        "run", None, "run", {"kind": "box", "name": "jake"})
    rows = _trial_rows(session)
    assert {row["drumming"] for row in rows} == {"run"}
    assert all(row["drummed"] == (before["outcome"] != "correct")
               for before, row in zip(rows, rows[1:]))
    assert any(row["drummed"] for row in rows), "the seed gives the run a trial that is not correct"


def test_a_person_clears_the_rest_of_a_condition_and_it_is_recorded(tmp_path):
    """The science review's D5 and the controller's ruling: beside *clear one*, *clear the rest of
    this condition*, so a condition the animal refuses is moved past in one command, recorded as a
    clear is: its control row says how many trials it cleared, and the end row's shortfall."""
    link = _Drained({2: [Training(setting="clear", on=True, by=Box("jake")),
                         ClearOwed(condition="far", by=Box("jake"), rest=True)]})
    session = _session(_spec(tmp_path, trials=400, blocks=[_near_far()]), link=link)

    session.run()

    rows = _trial_rows(session)
    (cleared,) = [row for row in _controls_rows(session) if row["kind"] == "clear"]
    (end,) = [row for row in _runs(session) if row["event"] == "end"]
    (short,) = end["shortfalls"]
    paid = sum(r["condition"] == "far" and r["counting"] in ("counted", "spent") for r in rows)
    assert (cleared["rest"], cleared["cleared"], cleared["owed"]) == (True, short["trials"], 0)
    assert (short["condition"], short["because"], short["trials"] + paid) == ("far", "cleared", 4)
    assert sum(r["condition"] == "near" and r["counting"] != "owed" for r in rows) == 4


def _carried_switch(tmp_path, next_block: Block) -> dict:
    """The control row of a `Drum("block")` sent as a drumming block A ends, before `next_block`."""
    blocks = [Block(name="A", conditions=[Condition("a", {}, target=1)], counting=EVERY_TRIAL,
                    drum=True), next_block]
    link = _Drained({2: [Drum(scope="block", by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=blocks), link=link)

    session.run()

    (switched,) = [row for row in _controls_rows(session) if row["kind"] == "drum"]
    rows = _trial_rows(session)
    assert [row["drumming"] for row in rows if row["block"] == "A"] == ["block"]
    assert {row["drumming"] for row in rows if row["block"] == "B"} == {"block"}
    return switched


def test_a_drumming_switch_sent_as_a_block_ends_is_for_the_next_block(tmp_path):
    """The engineering review's Minor 10: the loop drains commands before it advances, so a switch
    that arrives as a block's last trial pays was reset by the advance, its row naming the block
    that had ended. It is the next block's, and its row names that block -- and says what
    drumming read for *that* block before the switch (Task 8's review, Important 2), not the
    ending block's: B does not drum, so the switch changed it."""
    switched = _carried_switch(tmp_path, Block(name="B", conditions=[Condition("b", {}, target=3)]))

    assert (switched["block"], switched["was"], switched["now"]) == ("B", None, "block")


def test_a_carried_drumming_switch_says_so_when_the_next_block_drums_anyway(tmp_path):
    """Task 8's review, Important 2: where the next block declares `drum`, the switch changes
    nothing for it, and its row reads `was` as `"block"`."""
    switched = _carried_switch(
        tmp_path, Block(name="B", conditions=[Condition("b", {}, target=3)], drum=True))

    assert (switched["block"], switched["was"], switched["now"]) == ("B", "block", "block")


@pytest.mark.parametrize("next_drums", [False, True])
@pytest.mark.parametrize(("first", "second", "second_was"),
                         [("block", "off", "block"), ("off", "block", None)])
def test_two_drumming_switches_drained_at_one_block_end_read_the_pending_one(
        tmp_path, next_drums, first, second, second_was):
    """Task 8's re-review, minor: the second switch of one drain is for the block the first was
    carried to, so its `was` is the pending switch's, not the next block's own declaration."""
    blocks = [Block(name="A", conditions=[Condition("a", {}, target=1)], counting=EVERY_TRIAL,
                    drum=True),
              Block(name="B", conditions=[Condition("b", {}, target=3)], drum=next_drums)]
    link = _Drained({2: [Drum(scope=first, by=Box("jake")), Drum(scope=second, by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=blocks), link=link)

    session.run()

    one, two = [row for row in _controls_rows(session) if row["kind"] == "drum"]
    assert (one["block"], one["was"]) == ("B", "block" if next_drums else None)
    assert (two["block"], two["was"]) == ("B", second_was)


def test_a_clear_or_a_drum_that_reached_the_session_off_the_wire_meets_the_wires_rule(tmp_path):
    """Task 8's review, Minor 3: `_clear` and `_drum` check what the wire checks, as `_schedule`
    does, and refuse with the sentence rather than raise or act."""
    link = _Drained({1: [ClearOwed(condition="near", by=Box("jake"), rest="yes"),
                         Drum(scope="sometimes", by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=[_near_far()]), link=link)

    session.run()

    assert [(name, why) for name, _, why in session.refusals] == [
        ("clear", "a 'clear' command's rest is true or false, and 'yes' is neither, so it is "
                  "refused"),
        ("drum", "drumming is switched block, run or off, and 'sometimes' is none of them, so it "
                 "is refused")]
    assert not [row for row in _controls_rows(session) if row["kind"] in ("clear", "drum")]
    assert all(row["drumming"] is None for row in _trial_rows(session))


def test_a_training_switch_that_reached_the_session_off_the_wire_meets_the_wires_rule(tmp_path):
    """Task 14's review, Minor 1: `_train` checks what the wire checks, as `_clear` and `_drum`
    do, and refuses with the wire's sentence rather than raise or switch on a string."""
    link = _Drained({1: [Training(setting="drum", on=True, by=Box("jake")),
                         Training(setting="clear", on="yes", by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=[_near_far()]), link=link)

    session.run()

    assert [(name, why) for name, _, why in session.refusals] == [
        ("training", "a training setting is clear or first_answers, and 'drum' is neither, so it "
                     "is refused"),
        ("training", "a 'training' command's on is true or false, and 'yes' is neither, so it is "
                     "refused")]
    assert not [row for row in _controls_rows(session) if row["kind"] == "training"]
    assert not session._scheduler.clearing
    assert all(row["aids"] == [] for row in _trial_rows(session))


def test_the_clears_feed_sentence_counts_its_trials_in_the_singular_and_the_plural(tmp_path):
    """Task 8's review, Minor 4: "the rest, 1 trial", "the rest, 2 trials"."""
    def said(target: int) -> str:
        block = Block(name="b", conditions=[Condition("a", {}, target=target),
                                            Condition("z", {}, target=1)])
        link = _Drained({1: [Training(setting="clear", on=True, by=Box("jake")),
                             ClearOwed(condition="a", by=Box("jake"), rest=True)]})
        session = _session(_spec(tmp_path / str(target), trials=400, blocks=[block]), link=link)
        session.run()
        (feed,) = [said for kind, _, _, said in session.controls if kind == "clear"]
        return feed

    assert said(1).startswith("cleared the rest, 1 trial, of a in block b")
    assert said(2).startswith("cleared the rest, 2 trials, of a in block b")


def test_clear_is_refused_until_a_trainer_switches_it_on_and_each_row_marks_the_aids_on(tmp_path):
    """The PI, 2026-10-18: *clear* is a training aid, off by default; refused with the sentence
    until a trainer switches it on, which `controls.jsonl` records with who; and every trial's row
    marks the aids on as it was drawn. A second switch to the same value is refused with its
    sentence, as a pause of a paused session is, and records nothing."""
    link = _Drained({1: [ClearOwed(condition="near", by=Box("jake"))],
                     2: [Training(setting="clear", on=True, by=Box("jake")),
                         Training(setting="clear", on=True, by=Box("jake"))],
                     3: [ClearOwed(condition="near", by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=[_near_far()]), link=link)

    session.run()

    assert [(name, why) for name, _, why in session.refusals] == [
        ("clear", "clear is a training aid, and it is off in this run; a trainer switches it on "
                  "to clear a trial from the count"),
        ("training", "clear is already on, so nothing changed")]
    (switched,) = [row for row in _controls_rows(session) if row["kind"] == "training"]
    assert (switched["setting"], switched["was"], switched["now"], switched["by"],
            switched["trial_index"]) == ("clear", False, True, {"kind": "box", "name": "jake"}, 1)
    assert [row["kind"] for row in _controls_rows(session)] == ["training", "clear"]
    rows = _trial_rows(session)
    assert rows[0]["aids"] == [] and {tuple(row["aids"]) for row in rows[1:]} == {("clear",)}


def test_a_session_switches_clear_and_first_answers_on_and_off_and_refuses_a_repeat(tmp_path):
    """The training switch along the session's own path, in both directions: each control row's
    setting, what it was and is, and the trial it came before; the trial rows' aids; and a switch
    to the value already set, or of an aid that is off, refused with its sentence. The feed says
    "first answers only", the recorded setting stays `first_answers`."""
    jake = Box("jake")
    link = _Drained({1: [Training(setting="clear", on=True, by=jake)],
                     3: [Training(setting="clear", on=False, by=jake),
                         Training(setting="first_answers", on=True, by=jake)],
                     4: [ClearOwed(condition="near", by=jake),
                         Training(setting="first_answers", on=False, by=jake),
                         Training(setting="first_answers", on=False, by=jake)]})
    session = _session(_spec(tmp_path, trials=400, blocks=[_near_far()]), link=link)

    session.run()

    assert [(r["setting"], r["was"], r["now"], r["trial_index"]) for r in _controls_rows(session)
            if r["kind"] == "training"] == [
        ("clear", False, True, 0), ("clear", True, False, 2), ("first_answers", False, True, 2),
        ("first_answers", True, False, 3)]
    assert [said for kind, _, _, said in session.controls if kind == "training"] == [
        "clear on for the rest of the run", "clear off for the rest of the run",
        "first answers only on for the rest of the run",
        "first answers only off for the rest of the run"]
    assert [row["aids"] for row in _trial_rows(session)][:4] == [["clear"], ["clear"], [], []]
    assert [why for _, _, why in session.refusals] == [
        "clear is a training aid, and it is off in this run; a trainer switches it on to clear a "
        "trial from the count",
        "first answers only is already off, so nothing changed"]


def test_a_blocks_drumming_works_in_a_piloting_session_and_its_rows_mark_it(tmp_path):
    """The PI, 2026-10-18, "Allow it, with a warning": a training aid is meant for training
    sessions, and in a piloting or recording one "it works, and the console shows a standing warning
    ... The record says so on every trial." Nothing refuses it."""
    block = Block(name="drill", conditions=[Condition("c", {}, target=10)], drum=True)
    session = _session(_spec(tmp_path, trials=400, blocks=[block], session_kind="piloting"))

    session.run()

    rows = _trial_rows(session)
    assert {tuple(row["aids"]) for row in rows} == {("drumming",)}
    assert any(row["drummed"] for row in rows) and session.stop_kind == "completed"


def test_the_drum_warning_names_only_stop_drumming_where_the_condition_owes_nothing():
    """The controller's ruling M3 on the plan's revision review: past a criterion block's targets
    the drummed condition owes nothing, so *clear one* would be refused there; the warning after
    ten failed tries names only *stop drumming*. Where it owes, *clear one* once switched on."""
    owing = ("c has failed 10 tries in a row under drumming, the last trial 9; drumming goes on: "
             "clear one moves past it once clear is switched on, stop drumming ends it")

    assert _drum_warned("c", 9, 1) == owing
    assert _drum_warned("c", 9, 1, clearing=True) == (
        "c has failed 10 tries in a row under drumming, the last trial 9; drumming goes on: "
        "clear one moves past it, stop drumming ends it")
    assert _drum_warned("c", 9, 0, clearing=True) == _drum_warned("c", 9, 0)
    assert _drum_warned("c", 9, 0) == (
        "c has failed 10 tries in a row under drumming, the last trial 9; drumming goes on: stop "
        "drumming ends it")


def test_the_drum_warning_at_the_session_drops_once_clear_is_switched_on_where_clear_is_on(
        tmp_path, monkeypatch):
    """The wording, along the run loop's own call: where the condition owes a trial and *clear* is
    already on, the warning says *clear one* moves past it, without "once clear is switched on"."""
    from wl_xcon import taskd
    real, calls = taskd.run_trial, []

    def wrong_ten_times(*args, **kwargs):
        calls.append(None)
        result = real(*args, **kwargs)
        if len(calls) > 10:
            return result
        return dataclasses.replace(result, outcome=Outcome.WRONG_TARGET)

    monkeypatch.setattr(taskd, "run_trial", wrong_ten_times)
    block = Block(name="drill", conditions=[Condition("c", {}, target=2)], drum=True)
    link = _Drained({1: [Training(setting="clear", on=True, by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=[block]), link=link)

    session.run()

    warned = [said for kind, by, _, said in session.controls if kind == "warning" and by is None]
    assert warned == ["c has failed 10 tries in a row under drumming, the last trial 9; drumming "
                      "goes on: clear one moves past it, stop drumming ends it"]


def test_the_drum_warning_at_the_session_names_only_stop_drumming_past_a_blocks_targets(
        tmp_path, monkeypatch):
    """The controller's ruling M3, along the run loop's own call: a drummed streak block whose
    target is one trial, ten wrong answers after its first right one. The condition owes nothing
    by then, so the warning names only *stop drumming*, with *clear* on as with it off."""
    from wl_xcon import taskd
    real, calls = taskd.run_trial, []

    def scripted(*args, **kwargs):
        calls.append(None)
        result = real(*args, **kwargs)
        outcome = Outcome.WRONG_TARGET if 2 <= len(calls) <= 11 else Outcome.CORRECT
        return dataclasses.replace(result, outcome=outcome)

    monkeypatch.setattr(taskd, "run_trial", scripted)
    block = Block(name="drill", conditions=[Condition("c", {}, target=1)], drum=True,
                  criterion=(1.0, 3))
    link = _Drained({5: [Training(setting="clear", on=True, by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=[block]), link=link)

    session.run()

    warned = [said for kind, by, _, said in session.controls if kind == "warning" and by is None]
    assert warned == ["c has failed 10 tries in a row under drumming, the last trial 10; drumming "
                      "goes on: stop drumming ends it"]


def test_a_pause_holds_the_session_at_a_boundary_and_resume_continues(tmp_path):
    """Spec §5.1: at the next trial boundary the loop holds -- no trial runs -- and
    resume continues. Both are strobed so the recording shows the gap, and nothing
    else is strobed inside it."""
    link = _Scripted(script={3: [Resume(by=Box("sam"))]}, step=30.0)
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stop_kind == "completed"
    assert len(link.waits) == 3
    codes = session.card.codes
    assert codes.count(PAUSE_CODE) == 1 and codes.count(RESUME_CODE) == 1
    assert codes.index(RESUME_CODE) == codes.index(PAUSE_CODE) + 1, (
        "something was strobed while paused: a trial ran"
    )
    trials = (session.directory / "trials.jsonl").read_text().splitlines()
    assert len(trials) == 5
    held = [frame.trial_index for frame in link.published if frame.trial_index == 0]
    assert len(held) >= 4, "the paused loop published once per wait at trial 0"


def test_pause_and_resume_are_recorded_with_who_and_when(tmp_path):
    """Spec §5.1: every control is written to the session record with who sent it and
    when -- the instant on the session's anchored clock, as a number and as a clock
    time."""
    link = _Scripted(script={3: [Resume(by=Box("sam"))]}, step=30.0)
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    pause, resume = _controls_rows(session)
    assert (pause["kind"], pause["by"], pause["trial_index"]) == (
        "pause", {"kind": "box", "name": "jake"}, 0
    )
    assert (resume["kind"], resume["by"], resume["trial_index"]) == (
        "resume", {"kind": "box", "name": "sam"}, 0
    )
    assert resume["paused_s"] == pytest.approx(90.0)
    assert resume["at"] - pause["at"] == pytest.approx(90.0)
    assert pause["at_local"].endswith("local")


def test_a_stop_is_recorded_with_who_and_when(tmp_path):
    """Spec §5.1: every control is written to the session record with who sent it and
    when. A console's stop was in telemetry and at the terminal and nowhere on disk."""
    link = Simulated()
    link.queue(Stop(by=Box("sam")))
    session = _session(_spec(tmp_path, trials=5), link=link)

    session.run()

    (row,) = _controls_rows(session)
    assert (row["kind"], row["by"], row["trial_index"]) == (
        "stop", {"kind": "box", "name": "sam"}, 0
    )
    assert row["at"] == WALL_NOW
    assert session.controls[0][3] == "stopped by sam (box, unverified)"


def test_a_stop_with_a_blank_by_still_stops_and_is_recorded_with_its_blank(tmp_path):
    """XC-125. No path sends one today: the wire and the page refuse an empty box
    name, and `wlx console` requires `--as`. So it is queued in process. If one ever
    arrives it must still stop, at the boundary, and its row keeps the blank name
    rather than inventing one."""
    link = Simulated()
    link.queue(Stop(by=Box("")))
    session = _session(_spec(tmp_path, trials=5), link=link)

    census = session.run()

    assert session.stop_kind == "operator"
    assert sum(census.outcomes.values()) == 0  # drained before trial 0
    # today's wording; a blank Box prints as nothing
    assert session.stopped_because == "stopped by "
    (row,) = _controls_rows(session)
    assert (row["kind"], row["by"], row["trial_index"]) == (
        "stop", {"kind": "box", "name": ""}, 0
    )
    assert session.controls[0][1] == Box("")
    assert session.controls[0][3] == "stopped by "  # today's wording, as above


def test_nothing_is_rewarded_while_paused(tmp_path):
    """Human review item 1 (spec §5.5, amended 2026-09-28): while paused, the task
    rewards nothing. No trial runs, so no `Reward` action reaches the pump, and with
    no manual reward pressed the session's fluid stands still. Paused after six
    trials, so what stands still is not zero.

    `before` is read at the moment the pause is decided -- before `_pause` runs and
    before `_hold`'s `while` is entered -- because `seen`'s first reading is taken
    inside the first `idle`, which is after both. A delivery added in `_pause`, or
    at the top of `_hold` ahead of the loop, would land between `before` and
    `seen[0]` and pass unseen by `seen` alone (review item 2)."""
    seen: list = []
    before: list = []
    link = _Scripted(script={4: [Resume(by=Box("jake"))]}, step=10.0)
    session, wall = _walled(tmp_path, link, trials=9)
    link.wall = wall
    link.each = lambda: seen.append(
        (
            session.welfare.session_total(),
            session.welfare.deliveries,
            len(session.pump.delivered),
        )
    )
    ran = [0]

    def pause_after_six(condition, values, result) -> None:
        ran[0] += 1
        if ran[0] == 6:
            before.append(
                (
                    session.welfare.session_total(),
                    session.welfare.deliveries,
                    len(session.pump.delivered),
                )
            )
            link.queue(Pause(by=Box("jake")))

    session.observe = pause_after_six

    session.run()

    assert len(seen) == 4
    assert seen[0][0] > 0.0, "choose a pause point after a reward"
    assert len(set(seen)) == 1, f"fluid moved while paused: {seen}"
    assert seen[0] == before[0], "fluid moved between deciding to pause and the first reading"


def test_the_out_of_cage_limit_still_ends_a_paused_session(tmp_path):
    """Human review item 1 (spec §5.5): the out-of-cage clock keeps running while
    paused, and `welfare.must_stop` still ends the session on it, exactly as between
    trials. The wall moves five minutes per wait; `_bounds()`' limit is 800 s."""
    link = _Scripted(step=300.0)
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stop_kind == "limit"
    assert session.stopped_because.startswith("out_of_cage")
    assert len(link.waits) == 3, "800 s is past after the third five-minute wait"
    assert not (session.directory / "trials.jsonl").exists(), "no trial ran"
    clocks = [frame.out_of_cage_seconds for frame in link.published]
    assert clocks == sorted(clocks) and clocks[-1] > 800.0, "the clock kept running"
    assert link.published[-1].stop_kind == "limit"


def test_the_limit_still_ends_a_paused_session_with_refused_commands_on_the_way(tmp_path):
    """Regression (review round 1, item 3a): a refused command drained on a paused
    pass must not change when the out-of-cage limit ends the session. `_ends` is
    asked at the end of every pass in `_hold`, busy or not, so a `SetParameter` for
    an undeclared parameter -- refused, changing nothing -- drained on every pass on
    the way to the limit still lets it land on the same wait as with no commands at
    all (`test_the_out_of_cage_limit_still_ends_a_paused_session`)."""
    refuse = [SetParameter(name="not_a_parameter", value=1.0, by=Box("jake"))]
    link = _Scripted(script={1: refuse, 2: refuse, 3: refuse}, step=300.0)
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stop_kind == "limit"
    assert session.stopped_because.startswith("out_of_cage")
    assert len(link.waits) == 3, "the limit still lands on the third wait, same as with no commands"
    assert not (session.directory / "trials.jsonl").exists(), "no trial ran"
    assert len(session.refusals) == 3


def test_the_limit_still_ends_a_paused_session_with_a_mark_stamped_on_every_wait(tmp_path):
    """Task 6 review (welfare evidence for `_hold`): a mark stamped on a paused pass
    must not change when the out-of-cage limit ends the session, mirroring
    `test_the_limit_still_ends_a_paused_session_with_refused_commands_on_the_way` for
    a mark instead of a refused command. `_hold`'s own mark check stamps whatever
    `link.idle` hands back before `_ends` is asked (spec §5.1), so a mark on every
    wait must still let the limit land on the same wait as with no marks at all
    (`test_the_out_of_cage_limit_still_ends_a_paused_session`, wait 3), run no trial,
    and leave one `mark` control row behind for every wait that stamped one."""
    link = _Scripted(step=300.0)
    # The leading 0 is `_check_marks`'s own pre-pause check, at the top of `run()`'s
    # loop before `Pause` is even drained; 1-5 are `_hold`'s waits, a new mark number
    # on each -- more than the three this run needs.
    link.marks = [0, 1, 2, 3, 4, 5]
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stop_kind == "limit"
    assert session.stopped_because.startswith("out_of_cage")
    assert len(link.waits) == 3, "the limit still lands on the third wait, same as with no marks"
    assert not (session.directory / "trials.jsonl").exists(), "no trial ran"
    marks = [row for row in _controls_rows(session) if row["kind"] == "mark"]
    assert len(marks) == 3, "one mark row per wait before the end"


def test_the_limit_still_ends_a_paused_session_when_a_resume_lands_the_same_pass(tmp_path):
    """Regression (review round 1, item 3b): a resume landing in the same drain as
    the pass that crosses the out-of-cage limit does not race it. `_resume` clears
    `paused_at` and strobes `RESUME`, then `_hold` asks `_ends` before it loops back
    to check `paused_at` again, so the limit still ends the session on that same
    pass and `run()` never reaches a trial."""
    link = _Scripted(script={3: [Resume(by=Box("jake"))]}, step=300.0)
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stop_kind == "limit"
    assert session.stopped_because.startswith("out_of_cage")
    assert len(link.waits) == 3, "the limit still lands on the third wait, same as with no resume"
    assert RESUME_CODE in session.card.codes, "the resume still strobed before the limit ended it"
    assert not (session.directory / "trials.jsonl").exists(), "no trial ran after the pause"


def test_a_setting_staged_while_paused_applies_when_trials_resume(tmp_path):
    """Spec §5.1: settings staged while paused apply when trials resume -- at the top
    of the pass that runs the next trial, recorded and strobed there."""
    link = _Scripted(
        script={1: [SetParameter(name="fix_hold", value=0.4, by=Box("sam"))], 3: [Resume(by=Box("jake"))]}
    )
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=3)
    link.wall = wall

    session.run()

    assert _parameter_changes(session)[0]["now"] == 0.4
    rows = [json.loads(line) for line in (session.directory / "trials.jsonl").read_text().splitlines()]
    assert [row["params"]["fix_hold"] for row in rows] == [0.4, 0.4, 0.4]


def test_stop_while_paused_ends_the_session(tmp_path):
    link = _Scripted(script={2: [Stop(by=Box("sam"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stop_kind == "operator"
    assert session.stopped_because == "stopped by sam (box, unverified)"
    assert len(link.waits) == 2


def test_a_second_pause_and_a_resume_with_nothing_paused_are_refused(tmp_path):
    """A double click sends two pauses; the second is said, not stacked, and a stray
    resume is said too. Neither strobes."""
    link = _Scripted(script={2: [Resume(by=Box("jake")), Resume(by=Box("jake"))]})
    link.queue(Pause(by=Box("jake")))
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=2)
    link.wall = wall

    session.run()

    assert [(n, why.split(";")[0]) for n, _, why in session.refusals] == [
        ("pause", "the session is already paused"),
        ("resume", "the session is not paused"),
    ]
    assert session.card.codes.count(PAUSE_CODE) == 1
    assert session.card.codes.count(RESUME_CODE) == 1


def test_a_pause_pressed_after_a_stop_is_refused_and_the_session_ends(tmp_path):
    """Review Focus 3: pause pressed while a stop is already on its way. Both land in
    one drain; the stop ends the session at that boundary, and the pause is refused
    with a sentence rather than holding a session that is ending."""
    link = _Scripted()
    link.queue(Stop(by=Box("sam")))
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stopped_because == "stopped by sam (box, unverified)"
    assert link.waits == [], "a stopping session never held"
    ((name, by, why),) = session.refusals
    assert (name, by) == ("pause", Box("jake"))
    assert "the session is stopping (stopped by sam (box, unverified))" in why
    assert PAUSE_CODE not in session.card.codes


def test_a_resume_pressed_after_a_stop_is_refused_and_the_session_ends(tmp_path):
    """Important review item 1: a resume that reaches a paused session after a stop
    in the same drain resumes nothing. Both land in one drain, inside `_hold`; the
    stop ends the session at that boundary, and the resume is refused with a
    sentence -- mirroring `_pause`'s guard -- rather than strobing `RESUME`, writing
    a "resumed" row for a pause that never ended, and clearing `paused_at` on a
    session whose own field contract says a stop keeps it set."""
    link = _Scripted(script={2: [Stop(by=Box("sam")), Resume(by=Box("jake"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert RESUME_CODE not in session.card.codes
    assert [row["kind"] for row in _controls_rows(session)] == ["pause", "stop"]
    ((name, by, why),) = session.refusals
    assert (name, by) == ("resume", Box("jake"))
    assert "the session is already stopping" in why
    assert session.paused_at is not None, "a stop keeps paused_at, as the field says"
    assert session.stopped_because == "stopped by sam (box, unverified)"
    assert session.stop_kind == "operator"


def test_a_pause_the_allocation_cannot_mark_holds_with_a_warning_never_a_refusal(tmp_path):
    """XC-352's D5 (the PI, 2026-10-11): a pause the recording cannot show both ends of is taken,
    with a warning, never refused: the allocation has no `RESUME`, so the gap's end is unmarked.
    `PAUSE` is strobed, `RESUME` is not, the pause and its resume are in `controls.jsonl`, and the
    warning is on the changes feed and in `warnings.jsonl`, accepted by who paused."""
    from dataclasses import replace

    link = _Scripted(script={2: [Resume(by=Box("sam"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=2)
    link.wall = wall
    session.allocation = replace(
        session.allocation,
        task_events={
            code: name
            for code, name in session.allocation.task_events.items()
            if name != "RESUME"
        },
    )

    session.run()

    assert session.stop_kind == "completed" and session.refusals == []
    assert len(link.waits) == 2, "it held"
    assert PAUSE_CODE in session.card.codes and RESUME_CODE not in session.card.codes
    assert [row["kind"] for row in _controls_rows(session)] == ["pause", "resume"]
    (warned,) = [c for c in session.controls if c[0] == "warning"]
    assert "no RESUME event code" in warned[3] and "unexplained gap" in warned[3]
    rows = [json.loads(line) for line in (session.directory / "warnings.jsonl").read_text().splitlines()]
    assert [(r["code"], r["how"], r["by"]["name"]) for r in rows] == [("pause unmarked", "pause", "jake")]


def test_each_pause_an_allocation_without_pause_cannot_mark_is_said_and_recorded_once(tmp_path):
    """Task 9's minor (the final review, row 21): an allocation with no `PAUSE`, where the test
    above leaves out `RESUME`, holds the session at each pause with the warning, never a
    refusal: `RESUME` is strobed and `PAUSE` never; the warning is said on the changes feed at
    each pause, and `warnings.jsonl` takes it once a session, by who first paused."""
    from dataclasses import replace

    link = _Scripted(script={2: [Resume(by=Box("sam")), Pause(by=Box("sam"))],
                             4: [Resume(by=Box("jake"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=2)
    link.wall = wall
    session.allocation = replace(
        session.allocation,
        task_events={
            code: name
            for code, name in session.allocation.task_events.items()
            if name != "PAUSE"
        },
    )

    session.run()

    assert session.stop_kind == "completed" and session.refusals == []
    assert PAUSE_CODE not in session.card.codes and session.card.codes.count(RESUME_CODE) == 2
    assert [row["kind"] for row in _controls_rows(session)] == ["pause", "resume", "pause", "resume"]
    warned = [c for c in session.controls if c[0] == "warning"]
    assert [by for _, by, _, _ in warned] == [Box("jake"), Box("sam")]
    assert all("no PAUSE event code" in said for *_, said in warned)
    rows = [json.loads(line) for line in (session.directory / "warnings.jsonl").read_text().splitlines()]
    assert [(r["code"], r["how"], r["by"]["name"]) for r in rows] == [("pause unmarked", "pause", "jake")]


def test_the_paused_loop_waits_one_housekeeping_interval_at_a_time(tmp_path):
    link = _Scripted(script={2: [Resume(by=Box("jake"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=1)
    link.wall = wall

    session.run()

    assert link.waits == [PAUSE_HOUSEKEEPING_S, PAUSE_HOUSEKEEPING_S]


def test_after_the_loop_a_pause_or_a_resume_is_refused_not_applied(tmp_path):
    link, wall = Simulated(), _Wall(WALL_NOW)
    session = _fixed_and_run(tmp_path, link, wall)
    link.queue(Pause(by=Box("jake")))
    link.queue(Resume(by=Box("sam")))

    thread, give_up = _awaiting(session)
    try:
        assert _until(lambda: len(session.refusals) == 2)
    finally:
        give_up.set()
        thread.join(timeout=2)

    assert [(n, b) for n, b, _ in session.refusals] == [("pause", Box("jake")), ("resume", Box("sam"))]
    assert session.paused_at is None


def test_the_control_feed_keeps_the_newest_and_counts_what_fell_off(tmp_path):
    """The feed a console shows is bounded like the refusal feed, and a cap never
    reads as a quiet session. The record keeps every row."""
    pairs = CONTROL_HISTORY // 2 + 10
    # Resumed and paused again in one drain, so the loop stays held, and resumed for
    # good on the last wait: `pairs` pauses and `pairs` resumes.
    script = {n: [Resume(by=Box("jake")), Pause(by=Box("jake"))] for n in range(1, pairs)}
    script[pairs] = [Resume(by=Box("jake"))]
    link = _Scripted(script=script, budget=2 * pairs)
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=1)
    link.wall = wall

    session.run()

    assert len(session.controls) == CONTROL_HISTORY
    assert session.controls_dropped == 2 * pairs - CONTROL_HISTORY
    assert len(_controls_rows(session)) == 2 * pairs
    kinds = [row[0] for row in session.controls]
    assert kinds[-1] == "resume"


# ---------------------------------------------------------------------------
# P4d-2b b2a: marks, stamped in the frame they arrive (spec §5.0, §5.1)
# ---------------------------------------------------------------------------

#: `fixation_detection`'s first code on entering a trial, and the markers a trial ends
#: on (`codes._standing_outcomes`).
FIX_ON = 4096
MARKERS = {34, 35, 36, 37, 38}


class _MarkAfter(Simulated):
    """A link whose mark check answers `mark` on the `calls`-th check after it is
    armed, and zero otherwise -- so a test chooses the frame a mark arrives in."""

    def __init__(self, mark: int, calls: int) -> None:
        super().__init__()
        self.mark = mark
        self.calls = calls
        self.armed = False
        self.seen = 0

    def mark_signal(self) -> int:
        if not self.armed:
            return 0
        self.seen += 1
        if self.seen == self.calls:
            return self.mark
        return 0


def _trial_codes(codes: list, trial: int) -> list:
    """The codes strobed during trial `trial` (0-based): from its `FIX_ON` to its
    ending marker."""
    starts = [i for i, code in enumerate(codes) if code == FIX_ON]
    start = starts[trial]
    end = next(i for i in range(start, len(codes)) if codes[i] in MARKERS)
    return codes[start : end + 1]


def test_a_mark_is_strobed_and_stamped_in_the_frame_it_arrives(tmp_path):
    """Spec §5.0, the PI's ruling: marks must be instant -- stamped in the frame they
    reach the rig, not at the next trial boundary. Armed after the second trial, the
    link answers on its eleventh check: the first is the boundary's, so the mark
    arrives in the third trial's tenth frame, and that is where the code is strobed
    and what the record names."""
    link = _MarkAfter(mark=77, calls=11)
    session = _session(_spec(tmp_path, trials=4), link=link)
    ran = [0]

    def arm_after_two(condition, values, result) -> None:
        ran[0] += 1
        if ran[0] == 2:
            link.armed = True

    session.observe = arm_after_two

    session.run()

    assert MARK_CODE in _trial_codes(session.card.codes, 2)
    assert session.card.codes.count(MARK_CODE) == 1
    (stamp,) = _controls_rows(session)
    assert (stamp["kind"], stamp["mark"], stamp["number"]) == ("mark", 77, 1)
    assert (stamp["trial_index"], stamp["frame"]) == (2, 10)
    assert stamp["strobed"] is True
    assert session.controls[0][3] == "mark 1 stamped in trial 2, frame 10"


def test_a_mark_between_trials_is_stamped_at_the_boundary_with_no_frame(tmp_path):
    link = Simulated()
    link.marks.append(5)
    session = _session(_spec(tmp_path, trials=2), link=link)

    session.run()

    (stamp,) = _controls_rows(session)
    assert (stamp["trial_index"], stamp["frame"]) == (0, None)
    assert session.controls[0][3] == "mark 1 stamped between trials, before trial 0"
    assert session.card.codes.index(MARK_CODE) < session.card.codes.index(FIX_ON)


def test_a_mark_while_paused_is_stamped_when_it_arrives(tmp_path):
    class _MarkWhilePaused(_Scripted):
        def idle(self, timeout: float) -> int:
            super().idle(timeout)
            return 9 if len(self.waits) == 2 else 0

    link = _MarkWhilePaused(script={3: [Resume(by=Box("jake"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=1)
    link.wall = wall

    session.run()

    pause, stamp, resume = _controls_rows(session)
    assert (pause["kind"], stamp["kind"], resume["kind"]) == ("pause", "mark", "resume")
    assert (stamp["mark"], stamp["frame"]) == (9, None)
    assert session.controls[1][3] == "mark 1 stamped while paused, before trial 0"
    codes = session.card.codes
    assert codes.index(PAUSE_CODE) < codes.index(MARK_CODE) < codes.index(RESUME_CODE)


def test_a_note_joins_its_stamp_with_the_three_instants_and_their_gaps(tmp_path):
    """Spec §5.1: the record keeps when M was pressed (the browser's clock), when
    `wlx serve` received it (its clock), and when the rig stamped it (the session's
    anchored clock and frame), and the gaps between them are recorded, never hidden.
    The note arrives as a `Mark` command and is joined to its stamp by number."""
    link = Simulated()
    link.marks.append(5)
    link.queue(
        Mark(
            mark=5,
            note="reward line bubble",
            by=Box("jake"),
            pressed_at=WALL_NOW - 2.0,
            received_at=WALL_NOW - 1.5,
        )
    )
    session = _session(_spec(tmp_path, trials=2), link=link)

    session.run()

    stamp, note = _controls_rows(session)
    assert note["kind"] == "note" and note["by"] == {"kind": "box", "name": "jake"}
    assert (note["mark"], note["number"], note["note"]) == (5, 1, "reward line bubble")
    assert note["pressed_at"] == WALL_NOW - 2.0
    assert note["received_at"] == WALL_NOW - 1.5
    assert note["stamped_at"] == stamp["at"] == WALL_NOW
    assert note["received_after_pressed_s"] == pytest.approx(0.5)
    assert note["stamped_after_received_s"] == pytest.approx(1.5)
    assert (note["stamped_in_trial"], note["frame"]) == (0, None)
    assert session.controls[1][1:] == (
        Box("jake"), session.controls[1][2], 'mark 1: "reward line bubble"'
    )


def test_a_note_for_a_mark_stamped_in_a_later_trial_is_joined_to_that_trial(tmp_path):
    """XC-130's other half: the stamp a note joins keeps the trial it was stamped in,
    not 0 -- the only other note test stamps in trial 0."""
    link = _MarkAfter(mark=77, calls=11)  # trial 2, frame 10, once armed after trial 1
    session = _session(_spec(tmp_path, trials=5), link=link)
    ran = [0]

    def observe(condition, values, result) -> None:
        ran[0] += 1
        if ran[0] == 2:
            link.armed = True
        if ran[0] == 3:  # drained at the boundary before trial 3
            link.queue(
                Mark(mark=77, note="bubble", by=Box("jake"), pressed_at=None, received_at=None)
            )

    session.observe = observe
    session.run()

    stamp, note = _controls_rows(session)
    assert (stamp["trial_index"], stamp["frame"]) == (2, 10)
    assert (note["kind"], note["stamped_in_trial"], note["frame"]) == ("note", 2, 10)


def test_a_note_left_bare_and_a_note_whose_instants_are_unknown_still_record(tmp_path):
    """Esc leaves the mark bare; a `wlx serve` restarted between the signal and the
    note knows no instants. Both are recorded as they are, never filled in."""
    link = Simulated()
    link.marks.append(5)
    link.queue(Mark(mark=5, note="", by=Box("jake"), pressed_at=None, received_at=None))
    session = _session(_spec(tmp_path, trials=1), link=link)

    session.run()

    _, note = _controls_rows(session)
    assert note["note"] == ""
    assert note["received_after_pressed_s"] is None
    assert note["stamped_after_received_s"] is None
    assert session.controls[1][3] == "mark 1: no note"


def test_a_note_for_a_mark_this_session_never_stamped_says_so(tmp_path):
    link = Simulated()
    link.queue(Mark(mark=99, note="lost?", by=Box("jake"), pressed_at=None, received_at=None))
    session = _session(_spec(tmp_path, trials=1), link=link)

    session.run()

    (note,) = _controls_rows(session)
    assert note["number"] is None and note["stamped_at"] is None
    assert session.controls[0][3] == 'a note for mark 99, which this session never stamped: "lost?"'


def test_two_marks_pressed_fast_are_two_stamps_in_order(tmp_path):
    """Review Focus 2: M pressed twice fast. Two signals, two numbers, two codes, in
    order, neither lost -- the check reads one per frame, so the second is stamped in
    the next frame and its row names that frame."""
    link = Simulated()
    link.marks.extend([5, 6])
    session = _session(_spec(tmp_path, trials=1), link=link)

    session.run()

    first, second = _controls_rows(session)
    assert (first["mark"], first["number"], first["frame"]) == (5, 1, None)
    assert (second["mark"], second["number"], second["trial_index"], second["frame"]) == (6, 2, 0, 1)
    assert session.card.codes.count(MARK_CODE) == 2


def test_a_mark_the_allocation_cannot_strobe_is_stamped_and_says_so(tmp_path):
    """A mark cannot be refused -- it has already been pressed -- so without an
    `OPERATOR_MARK` code it is recorded unstrobed, and the feed says so rather than
    implying the recording has it."""
    from dataclasses import replace

    link = Simulated()
    link.marks.append(5)
    session = _session(_spec(tmp_path, trials=1), link=link)
    session.allocation = replace(
        session.allocation,
        task_events={
            code: name
            for code, name in session.allocation.task_events.items()
            if name != "OPERATOR_MARK"
        },
    )
    # The code is looked up once, at construction (b3a-1 Task 3), so a swap made after
    # it has to be looked up again, as a session built on that allocation would have.
    session._mark_code = session._code("OPERATOR_MARK")

    session.run()

    (stamp,) = _controls_rows(session)
    assert stamp["strobed"] is False
    assert session.controls[0][3].endswith(
        "; not strobed: this session's allocation has no OPERATOR_MARK event code"
    )
    assert MARK_CODE not in session.card.codes


def test_a_mark_in_a_trial_that_faults_is_still_recorded(tmp_path, monkeypatch):
    """The strobe is on the recording the instant it happens; the record row is
    written at the boundary after, and a trial that faults has no boundary after, so
    the stamps it holds are written as the session closes."""
    from wl_xcon import taskd

    def faults(trial, world, frame_period, values=None, effects=None, each_frame=None,
               fixation_codes=False, tokens=None, timed=None):
        each_frame(1)
        raise RuntimeError("the display went away")

    monkeypatch.setattr(taskd, "run_trial", faults)
    link = Simulated()
    link.marks.extend([0, 8])  # nothing at the boundary; mark 8 in frame 1
    session = _session(_spec(tmp_path, trials=3), link=link)

    with pytest.raises(RuntimeError, match="the display went away"):
        session.run()

    (stamp,) = _controls_rows(session)
    assert (stamp["mark"], stamp["trial_index"], stamp["frame"]) == (8, 0, 1)


def test_a_mark_in_a_later_trial_that_faults_is_recorded_with_that_trial_index(
    tmp_path, monkeypatch
):
    """XC-130. The test above faults in trial 0, where the index the close-time write
    uses and a hard-coded 0 agree. Here a trial runs clean first and the fault, with a
    mark stamped in its frame 1, is in trial 1: the stamp is written as the session
    closes, numbered 1 and saying trial 1, with trial 1 on its row."""
    from wl_xcon import taskd

    real = taskd.run_trial
    link = Simulated()
    calls = []

    def faults_second(trial, world, frame_period, values=None, effects=None, each_frame=None,
               fixation_codes=False, tokens=None, timed=None):
        calls.append(1)
        if len(calls) == 1:
            return real(trial, world, frame_period, values=values, effects=effects,
                        each_frame=each_frame, fixation_codes=fixation_codes, tokens=tokens)
        link.marks.append(8)  # mark 8 arrives in frame 1 of the second trial
        each_frame(1)
        raise RuntimeError("the display went away")

    monkeypatch.setattr(taskd, "run_trial", faults_second)
    session = _session(_spec(tmp_path, trials=3), link=link)

    with pytest.raises(RuntimeError, match="the display went away"):
        session.run()

    assert len(calls) == 2
    (stamp,) = [row for row in _controls_rows(session) if row["kind"] == "mark"]
    assert (stamp["mark"], stamp["trial_index"], stamp["frame"]) == (8, 1, 1)
    assert stamp["number"] == 1
    assert "trial 1, frame 1" in session.controls[-1][3]


def test_a_stamp_that_cannot_be_written_as_the_session_closes_still_closes_the_record(
    tmp_path, monkeypatch
):
    """The b2a final review: the close-time stamp write ran ahead of `record.close()`
    in `run()`'s `finally`, so a write that raised -- a full disk, say -- skipped the
    close, leaving the trial file open and a truncated refusal log without its
    notice row. The write's error still propagates; the record is closed first."""
    from wl_xcon import record, taskd

    def faults(trial, world, frame_period, values=None, effects=None, each_frame=None,
               fixation_codes=False, tokens=None, timed=None):
        each_frame(1)
        raise RuntimeError("the display went away")

    def refuses(self, *args, **kwargs):
        raise OSError("no space left on device")

    closed = []
    close = record.SessionRecord.close

    def counted(self) -> None:
        closed.append(self)
        close(self)

    monkeypatch.setattr(taskd, "run_trial", faults)
    monkeypatch.setattr(record.SessionRecord, "control", refuses)
    monkeypatch.setattr(record.SessionRecord, "close", counted)
    link = Simulated()
    link.marks.extend([0, 8])  # nothing at the boundary; mark 8 in frame 1
    session = _session(_spec(tmp_path, trials=3), link=link)

    with pytest.raises(OSError, match="no space left on device"):
        session.run()

    assert len(closed) == 1


# ---------------------------------------------------------------------------
# P4d-2b b2a: the scheduled stop (spec §5.1), held by `taskd`
# ---------------------------------------------------------------------------


@pytest.fixture
def utc(monkeypatch):
    """The host's zone as UTC, so a clock time names one instant whatever zone the
    suite runs in. `WALL_NOW` is 2023-11-14 22:13:20 UTC."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _scheduled_at_trial(link, session, after: int, *commands) -> None:
    """Queue `commands` once `after` trials have run, through `observe`."""
    ran = [0]

    def queue(condition, values, result) -> None:
        ran[0] += 1
        if ran[0] == after:
            for command in commands:
                link.queue(command)

    session.observe = queue


def _trials_run(session: Session) -> int:
    return len((session.directory / "trials.jsonl").read_text().splitlines())


def test_a_stop_after_n_trials_ends_the_session_there_with_its_reason(tmp_path):
    """Spec §5.1: after N more trials, counted from when the schedule is accepted,
    shown as the target trial number. It stops the session like the stop button --
    `stop_kind` `operator` -- with the reason *scheduled stop (...) set by NAME*."""
    link = Simulated()
    link.queue(ScheduleStop(kind="trials", value=3, by=Box("jake")))
    session = _session(_spec(tmp_path, trials=50), link=link)

    session.run()

    assert _trials_run(session) == 3
    assert session.stop_kind == "operator"
    assert session.stopped_because == "scheduled stop (after trial 3) set by jake (box, unverified)"
    assert session.scheduled_stop is None, "a stop that has happened is spent"
    assert link.published[-1].scheduled_stop is None
    rows = _controls_rows(session)
    assert [row["kind"] for row in rows] == ["schedule", "scheduled_stop"]
    assert (rows[0]["stop"], rows[0]["target"], rows[0]["said"]) == ("trials", 3.0, "after trial 3")
    assert rows[1]["by"] == {"kind": "box", "name": "jake"}


def test_after_n_trials_counts_from_when_the_schedule_is_accepted(tmp_path):
    link = Simulated()
    session = _session(_spec(tmp_path, trials=50), link=link)
    _scheduled_at_trial(link, session, 2, ScheduleStop(kind="trials", value=3, by=Box("jake")))

    session.run()

    assert _trials_run(session) == 5
    assert session.stopped_because == "scheduled stop (after trial 5) set by jake (box, unverified)"


def test_a_stop_at_a_clock_time_is_read_on_the_sessions_clock(tmp_path, utc):
    """At a clock time on the rig's session clock (spec §5.1): the next occurrence of
    that time, on the session's anchored clock -- `wall_now`, which here follows the
    frames from `WALL_NOW` (22:13:20) -- so 22:14 is forty seconds in."""
    link = Simulated()
    link.queue(ScheduleStop(kind="clock", value="22:14", by=Box("jake")))
    session = _session(_spec(tmp_path, trials=500), link=link)

    session.run()

    assert session.stopped_because == "scheduled stop (at 22:14) set by jake (box, unverified)"
    (schedule, fired) = _controls_rows(session)
    assert schedule["target"] == WALL_NOW + 40.0
    assert fired["at"] >= WALL_NOW + 40.0
    frames = [frame.wall_at for frame in link.published]
    assert frames[-3] < WALL_NOW + 40.0 <= frames[-1], "it stopped at the first boundary past 22:14"


def test_a_clock_time_already_past_or_exactly_now_is_tomorrows(tmp_path, utc):
    """Review Focus 4: a scheduled time that is past, or exactly now, is the next
    occurrence of it -- tomorrow's -- as the spec rules, and the feed and the strip
    say which day, so a slip of the hour is read rather than waited for."""
    from wl_xcon.taskd import _next_occurrence

    assert _next_occurrence("22:14", WALL_NOW) == WALL_NOW + 40.0
    assert _next_occurrence("22:13", WALL_NOW) == WALL_NOW - 20.0 + 86_400.0
    assert _next_occurrence("22:13", WALL_NOW - 20.0) == WALL_NOW - 20.0 + 86_400.0
    assert _next_occurrence("00:00", WALL_NOW) == WALL_NOW + 6_400.0

    link = Simulated()
    link.queue(ScheduleStop(kind="clock", value="22:13", by=Box("jake")))
    session = _session(_spec(tmp_path, trials=3), link=link)

    session.run()

    assert session.stop_kind == "completed"
    assert session.scheduled_stop[3] == "at 22:13 on 2023-11-15"
    assert session.controls[0][3] == "scheduled stop at 22:13 on 2023-11-15"


def test_a_stop_after_fluid_reads_welfares_session_fluid(tmp_path):
    """After X mL this session, read from `welfare`'s session fluid (spec §5.1) --
    `session_total()`, the figure the console shows -- and nothing else."""
    link = Simulated()
    link.queue(ScheduleStop(kind="fluid", value=0.3, by=Box("jake")))
    session = _session(_spec(tmp_path, trials=200), link=link)

    session.run()

    assert session.stopped_because == "scheduled stop (after 0.3 mL this session) set by jake (box, unverified)"
    assert session.welfare.session_total() >= 0.3
    before_last = [frame.fluid_session_ml for frame in link.published][-3]
    assert before_last < 0.3, "it stopped at the first boundary at or past 0.3 mL"


def test_a_new_schedule_replaces_the_old_and_says_so(tmp_path):
    link = Simulated()
    link.queue(ScheduleStop(kind="trials", value=2, by=Box("jake")))
    link.queue(ScheduleStop(kind="trials", value=4, by=Box("sam")))
    session = _session(_spec(tmp_path, trials=50), link=link)

    session.run()

    assert _trials_run(session) == 4
    assert session.stopped_because == "scheduled stop (after trial 4) set by sam (box, unverified)"
    assert session.controls[1][3] == "scheduled stop after trial 4, replacing after trial 2"


def test_cancel_removes_the_scheduled_stop(tmp_path):
    link = Simulated()
    link.queue(ScheduleStop(kind="trials", value=2, by=Box("jake")))
    link.queue(CancelScheduledStop(by=Box("sam")))
    session = _session(_spec(tmp_path, trials=5), link=link)

    session.run()

    assert session.stop_kind == "completed"
    assert session.scheduled_stop is None
    cancel = _controls_rows(session)[1]
    assert (cancel["kind"], cancel["by"], cancel["cancelled"]) == (
        "cancel", {"kind": "box", "name": "sam"}, "after trial 2"
    )


def test_cancel_with_nothing_scheduled_is_refused(tmp_path):
    link = Simulated()
    link.queue(CancelScheduledStop(by=Box("sam")))
    session = _session(_spec(tmp_path, trials=2), link=link)

    session.run()

    assert session.refusals == [
        ("cancel", Box("sam"), "there is no scheduled stop to cancel; nothing changed")
    ]


def test_a_malformed_schedule_that_never_crossed_the_wire_is_refused(tmp_path):
    """`link.check_schedule` is asked again of a schedule that reached the session
    without the wire, so one rule holds on both paths."""
    link = Simulated()
    link.queue(ScheduleStop(kind="clock", value="25:00", by=Box("jake")))
    session = _session(_spec(tmp_path, trials=2), link=link)

    session.run()

    ((name, by, why),) = session.refusals
    assert (name, by) == ("schedule", Box("jake"))
    assert "HH:MM" in why and why.endswith("so it is refused")
    assert session.scheduled_stop is None


def test_a_scheduled_stop_ends_a_paused_session(tmp_path, utc):
    """Checked at each trial boundary *and while paused* (spec §5.1)."""
    link = _Scripted(step=30.0)
    link.queue(Pause(by=Box("jake")))
    link.queue(ScheduleStop(kind="clock", value="22:14", by=Box("sam")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stopped_because == "scheduled stop (at 22:14) set by sam (box, unverified)"
    assert len(link.waits) == 2, "22:14 passed on the second thirty-second wait"


def test_the_limit_wins_when_it_and_a_schedule_fall_due_together(tmp_path, utc):
    """Both at one check: the out-of-cage limit is asked first, and a session that
    reached it ends as `limit`, never as an operator's stop."""
    link = _Scripted(step=900.0)
    link.queue(Pause(by=Box("jake")))
    link.queue(ScheduleStop(kind="clock", value="22:14", by=Box("sam")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stop_kind == "limit"
    # The premise: a single 900 s wait crosses both the 800 s out-of-cage ceiling
    # and 22:14 (40 s ahead of `WALL_NOW`), so this is genuinely "both due on the
    # same check" and not the limit merely winning a race across several.
    assert len(link.waits) == 1, "both the limit and the schedule are due on the first wait"
    assert session.scheduled_stop is not None, "the schedule was not spent: the limit alone decided this stop"


def _stopped_by_the_operator(tmp_path):
    link = Simulated()
    link.queue(ScheduleStop(kind="trials", value=1000, by=Box("jake")))
    link.queue(Stop(by=Box("sam")))
    session = _session(_spec(tmp_path, trials=50), link=link)
    session.run()
    return session, link


def _stopped_by_the_limit(tmp_path):
    link = _Scripted(step=900.0)
    link.queue(Pause(by=Box("jake")))
    # A "trials" target far past anything this session reaches: due only on
    # `index`, never on the wall the paused wait moves, so it stays unspent when
    # the limit ends the session -- the case this fix guards, not
    # `test_the_limit_wins_when_it_and_a_schedule_fall_due_together`'s "both due at
    # once", which asks a different question.
    link.queue(ScheduleStop(kind="trials", value=1000, by=Box("sam")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall
    session.run()
    return session, link


def _stopped_by_completion(tmp_path):
    link = Simulated()
    link.queue(ScheduleStop(kind="trials", value=1000, by=Box("jake")))
    session = _session(_spec(tmp_path, trials=3), link=link)
    session.run()
    return session, link


@pytest.mark.parametrize(
    ("make", "stop_kind"),
    [
        (_stopped_by_the_operator, "operator"),
        (_stopped_by_the_limit, "limit"),
        (_stopped_by_completion, "completed"),
    ],
    ids=["stop button", "out-of-cage limit", "natural completion"],
)
def test_a_finished_session_publishes_no_scheduled_stop_to_cancel(tmp_path, make, stop_kind):
    """Fix round 1 (review of Task 8, link.py:542-549): `_ends` clears
    `Session.scheduled_stop` only on the one path where the schedule itself fires;
    the stop button, the out-of-cage limit and natural completion all leave an
    unspent schedule on the session -- Task 7's
    `test_the_limit_wins_when_it_and_a_schedule_fall_due_together` depends on exactly
    that for the limit path, so `Session.scheduled_stop` must stay set here too. But
    a console must not be shown an ended session's schedule as one it could still
    cancel: `Telemetry.of` now publishes `scheduled_stop=None` once
    `session.stopped_because` is set, whatever ended it, while the session's own
    field is left alone."""
    session, link = make(tmp_path)

    assert session.stopped_because
    assert session.stop_kind == stop_kind
    assert session.scheduled_stop is not None, "the session's own record must stay unspent"
    assert link.published[-1].scheduled_stop is None, "the last frame must not offer to cancel it"


# ---------------------------------------------------------------------------
# P4d-2b b2a, Task 7 fix round 1: the fluid schedule's rounding, and one guard test
# ---------------------------------------------------------------------------


def test_after_fluid_ends_at_the_amount_not_one_reward_past_it(tmp_path):
    """Important: a sum of same-sized deliveries lands a whisker past a round target
    in a binary float -- ten deliveries of 0.1 mL sum to 0.9999999999999999, not
    1.0 -- so "after 1 mL" must not wait for an eleventh reward before it stops.
    `FLUID_TOLERANCE_ML` is what keeps it at ten rather than eleven."""
    link = Simulated()
    link.queue(ScheduleStop(kind="fluid", value=1.0, by=Box("jake")))
    session = _session(
        _spec(tmp_path, trials=400, bounds=_bounds(reward_correct=0.1)), link=link
    )

    session.run()

    assert session.stopped_because == "scheduled stop (after 1 mL this session) set by jake (box, unverified)"
    assert session.welfare.deliveries == 10, "ten deliveries of 0.1 mL, not eleven"


def test_a_fluid_schedule_at_or_below_the_current_total_is_refused(tmp_path):
    """Ruling 2: an "after X mL" schedule the session has already reached would be
    found due at the very next check, so it is refused instead -- named at the
    session's own current total, to two decimals -- and the session runs on. Trials
    and a clock time need no such guard (spec §5.1: trials count forward from now,
    and a past clock time rolls to tomorrow's), so only the fluid kind is refused
    this way."""
    link = Simulated()
    session = _session(
        _spec(tmp_path, trials=400, bounds=_bounds(reward_correct=0.1)), link=link
    )
    queued = [False]

    def queue_once_five_delivered(condition, values, result) -> None:
        if not queued[0] and session.welfare.deliveries >= 5:
            queued[0] = True
            link.queue(ScheduleStop(kind="fluid", value=0.5, by=Box("jake")))

    session.observe = queue_once_five_delivered

    session.run()

    assert session.stop_kind == "completed"
    assert session.scheduled_stop is None, "the schedule was refused, never held"
    schedules = [row for row in session.refusals if row[0] == "schedule"]
    assert len(schedules) == 1
    name, by, why = schedules[0]
    assert by == Box("jake")
    assert "0.50 mL" in why
    assert why.endswith("use Stop to end it now")


def test_a_schedule_queued_behind_a_stop_in_the_same_drain_is_refused(tmp_path):
    """The pause guard's mirror (`_pause`, `_resume`): a `Stop` drained just ahead of
    a `ScheduleStop` in the same pass leaves the session already stopping, so the
    schedule is refused rather than held for an `_ends` check the session never
    reaches -- the session ends by the `Stop` alone."""
    link = Simulated()
    link.queue(Stop(by=Box("jake")))
    link.queue(ScheduleStop(kind="trials", value=3, by=Box("sam")))
    session = _session(_spec(tmp_path, trials=50), link=link)

    session.run()

    schedules = [row for row in session.refusals if row[0] == "schedule"]
    assert len(schedules) == 1
    name, by, why = schedules[0]
    assert by == Box("sam")
    assert "a schedule is not applied" in why
    assert session.scheduled_stop is None
    assert session.stopped_because == "stopped by jake (box, unverified)"
    assert session.stop_kind == "operator"


def test_an_applied_setting_is_on_the_changes_feed_with_who_and_when(tmp_path):
    """Spec §5.2: the changes feed lists every setting change with who made it. A
    staged row leaves `Telemetry.staged` when it is applied; the feed keeps it, as
    `set`, with the trial it applies from. The record already has it, in
    `parameter_changes.jsonl`, so no control row repeats it there."""
    link = Simulated()
    link.queue(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))
    session = _session(_spec(tmp_path, trials=3), link=link)

    session.run()

    ((kind, by, at, said),) = session.controls
    assert (kind, by) == ("set", Box("jake"))
    assert said == "fix_hold 0.30 → 0.40, from trial 1"
    assert at >= WALL_NOW
    assert _controls_rows(session) == []


# ---------------------------------------------------------------------------
# P4d-2b b2a, amended 2026-09-28 (PI): a manual reward during a pause
# ---------------------------------------------------------------------------

#: `MANUAL_REWARD`'s code (`tasks/allocation.py`), after b2a's other three; and
#: `REWARD_COMMANDED`'s, which `fixation_detection` strobes with each reward it pays.
REWARD_CODE, TASK_REWARD_CODE = 4134, 4102


class _Watched(Pump):
    """A simulated pump that notes, as each delivery arrives, the last code the card
    had strobed: how a test tells that the strobe came before the valve."""

    def __init__(self, card) -> None:
        super().__init__()
        self.card = card
        self.strobed_before: list = []

    def deliver(self, ml: float) -> None:
        self.strobed_before.append(self.card.codes[-1] if self.card.codes else None)
        super().deliver(ml)


def _manual_rows(session: Session) -> list[dict]:
    return [row for row in _controls_rows(session) if row["kind"] == "reward"]


def test_a_manual_reward_while_paused_is_one_correct_trial_reward_through_the_tasks_path(
    tmp_path,
):
    """PI, 2026-09-28: "I want to be able to give manual rewards during pause", and one
    press is "Same as a correct trial". A `ManualReward` drained while the session is
    held is one delivery of the bounded config's `reward_correct` -- 0.15 mL here, the
    value it holds -- through `Rig.reward` and `Welfare.deliver`, the path a task's
    reward takes: `commanded`, `deliveries` and `last_delivery_wall_at` count it,
    `MANUAL_REWARD` is strobed before the valve opens, `controls.jsonl` has one row, and
    the frame published in that pass, still paused, carries the new fluid total."""
    link = _Scripted(script={1: [ManualReward(by=Box("jake"))], 2: [Resume(by=Box("sam"))]}, step=10.0)
    session, wall = _walled(tmp_path, link, trials=6)
    link.wall = wall
    pump = _Watched(session.card)
    session.welfare.pump = pump
    seen: list = []
    link.each = lambda: seen.append(
        (
            session.welfare.commanded,
            session.welfare.deliveries,
            len(pump.delivered),
            session.welfare.last_delivery_wall_at,
        )
    )
    _scheduled_at_trial(link, session, 3, Pause(by=Box("jake")))

    session.run()

    (commanded, deliveries, delivered, _), (after, then, now, last) = seen
    assert after == pytest.approx(commanded + 0.15)
    assert (then, now) == (deliveries + 1, delivered + 1), "exactly one delivery"
    assert pump.delivered[delivered] == 0.15
    assert pump.strobed_before[delivered] == REWARD_CODE, "strobed before the valve"
    codes = session.card.codes
    assert codes.count(REWARD_CODE) == 1
    assert codes.index(PAUSE_CODE) + 1 == codes.index(REWARD_CODE) == codes.index(RESUME_CODE) - 1
    (row,) = _manual_rows(session)
    assert (row["by"], row["trial_index"]) == ({"kind": "box", "name": "jake"}, 3)
    assert (row["ml"], row["entry"]) == (0.15, "reward_correct")
    assert row.get("where") == "given while paused before trial 3", "the record says where"
    assert row["at"] == last
    held = [frame for frame in link.published if frame.paused_at is not None]
    assert held[-1].fluid_session_ml == pytest.approx(after)
    assert held[-1].last_reward_at == last
    assert [c.kind for c in held[-1].controls][-1] == "reward"
    assert len((session.directory / "trials.jsonl").read_text().splitlines()) == 6
    # XC-026 §8a item 3: the lines' fluid and the hand's add up to what was commanded, so
    # a reward given while paused is in no trial's line and a resume still counts it.
    hand = [row["ml"] for row in _controls_rows(session) if row["kind"] == "reward"]
    assert hand, "the paused reward was given"
    total = sum(line["fluid_ml"] for line in _trial_rows(session)) + sum(hand)
    assert total == pytest.approx(session.welfare.commanded)


@pytest.mark.parametrize(
    ("first", "script", "where"),
    [
        ([ManualReward(by=Box("jake"))], {}, "given between trials, before trial 0"),
        (
            [Pause(by=Box("jake")), ManualReward(by=Box("jake"))],
            {1: [Resume(by=Box("sam"))]},
            "given while paused before trial 0",
        ),
        (
            [Pause(by=Box("jake"))],
            {1: [Stop(by=Box("sam")), ManualReward(by=Box("jake"))]},
            "given as the run stops, before trial 0",
        ),
        (
            [Pause(by=Box("jake"))],
            {1: [Resume(by=Box("sam")), ManualReward(by=Box("jake"))]},
            "given between trials, before trial 0",
        ),
    ],
    ids=["while-running", "pause-not-yet-held", "after-a-stop", "after-a-resume"],
)
def test_a_manual_reward_during_a_run_is_given_paused_or_not_and_after_a_stop(
    tmp_path, first, script, where
):
    """The PI's ruling R-A (2026-12-21): "Any time, except pump still pouring". Pressed while
    trials run (drained at the boundary), in the same drain as a pause before the boundary holds
    it, after a stop ahead of it in the paused loop's drain, or after a resume there: each is one
    reward of `reward_correct`, `MANUAL_REWARD` strobed, its row saying where it was given, and
    nothing refused. A press is never given in a frame: it waits for its boundary."""
    link = _Scripted(script=script)
    for command in first:
        link.queue(command)
    session, wall = _walled(tmp_path, link, trials=2)
    link.wall = wall

    session.run()

    assert [r for r in session.refusals if r[0] == "reward"] == []
    (row,) = _manual_rows(session)
    assert (row["entry"], row["ml"], row["where"]) == ("reward_correct", 0.15, where)
    assert session.card.codes.count(REWARD_CODE) == 1
    assert session.welfare.deliveries == session.card.codes.count(TASK_REWARD_CODE) + 1


def test_a_hand_reward_whose_size_cannot_be_built_now_is_refused_and_the_session_goes_on(
    tmp_path, monkeypatch
):
    """The final review's M-1: `sizes.now` refusing the size a press names (a setting or a limit
    changed since the list was shown) refuses the press with its sentence, nothing strobed or
    given, and the session runs on -- never a fault of the trial loop."""
    from wl_xcon import taskd as _taskd

    def unbuilt(*args, **kwargs):
        raise _taskd.Exceeded("a limit moved under it")

    monkeypatch.setattr(_taskd._sizes, "now", unbuilt)
    link = _Scripted()
    link.queue(ManualReward(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=2)
    link.wall = wall

    session.run()

    ((name, by, why),) = [r for r in session.refusals if r[0] == "reward"]
    assert (name, by) == ("reward", Box("jake"))
    assert why == "'reward_correct' cannot be paid now (a limit moved under it); no reward was given"
    assert REWARD_CODE not in session.card.codes
    assert _manual_rows(session) == []
    assert session.stop_kind != "fault" and _trials_run(session) == 2


def test_after_the_loop_a_manual_reward_is_refused_and_nothing_is_given(tmp_path):
    """After a `wlx run` session's run, a reward is refused with `_manual_reward`'s own
    sentence, which names XC-184, and the fluid total does not move."""
    link, wall = Simulated(), _Wall(WALL_NOW)
    session = _fixed_and_run(tmp_path, link, wall)
    given = (session.welfare.commanded, session.welfare.deliveries)
    link.queue(ManualReward(by=Box("jake")))

    thread, give_up = _awaiting(session)
    try:
        assert _until(lambda: len(session.refusals) == 1)
    finally:
        give_up.set()
        thread.join(timeout=2)

    ((name, by, why),) = session.refusals
    assert (name, by) == ("reward", Box("jake"))
    assert "the session has ended" in why
    assert "XC-184" in why, "wlx run's session after its run: its own item"
    assert (session.welfare.commanded, session.welfare.deliveries) == given
    assert REWARD_CODE not in session.card.codes


def test_a_manual_reward_with_no_reward_correct_in_the_bounded_config_is_refused(
    tmp_path,
):
    """One press is "Same as a correct trial": the bounded config's `reward_correct`. A
    config without that entry gives a press no size, so it is refused naming the entry
    -- and **never** paid from another entry, even one that is there."""
    bounds = Bounds(
        subject="A",
        ceilings={
            "reward_large": Ceiling(value=0.3, maximum=0.4, unit="mL"),
            "out_of_cage": Ceiling(value=800.0, maximum=100_000.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )
    link = _Scripted(script={1: [ManualReward(by=Box("jake"))], 2: [Stop(by=Box("jake"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, bounds=bounds)
    link.wall = wall

    # A run of a task paying `reward_correct` does not start without it (the reward structure's
    # Task 6: its table has no maximum to cap it by), so the press is asked between runs.
    with pytest.raises(SystemExit, match="'reward_correct' has no maximum"):
        session.run()
    session.service, session.phase = True, "between_runs"
    session._manual_reward(Box("jake"), 1, held=False)

    ((name, by, why),) = session.refusals
    assert (name, by) == ("reward", Box("jake"))
    assert "has no 'reward_correct' entry" in why
    assert "never taken from another entry" in why
    assert session.welfare.deliveries == 0 and session.pump.delivered == []
    assert REWARD_CODE not in session.card.codes


def test_a_press_in_a_calibration_with_no_reward_correct_is_refused(
    tmp_path,
):
    """One press is "Same as a correct trial": the bounded config's `reward_correct`. A
    config without that entry gives a press no size, so it is refused naming the entry
    -- and **never** paid from another entry, even one that is there.

    Played in a calibration, which pays through its own entry: since the eye-calibration
    block's Task 7 (the review's I2) a run whose task pays through an entry its bounds lack is
    refused before it starts, so a task paying through `reward_correct` no longer runs here."""
    bounds = Bounds(
        subject="A",
        ceilings={
            "reward_large": Ceiling(value=0.3, maximum=0.4, unit="mL"),
            "reward_calibration": Ceiling(value=0.2, maximum=0.4, unit="mL"),
            "out_of_cage": Ceiling(value=800.0, maximum=100_000.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )
    link = _Scripted(script={1: [ManualReward(by=Box("jake"))], 2: [Stop(by=Box("jake"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, bounds=bounds, task="tasks/calibration.py",
                            values={"target_x": 0.0, "target_y": 0.0})
    link.wall = wall

    session.run()

    ((name, by, why),) = session.refusals
    assert (name, by) == ("reward", Box("jake"))
    assert "has no 'reward_correct' entry" in why
    assert "never taken from another entry" in why
    assert session.welfare.deliveries == 0 and session.pump.delivered == []
    assert REWARD_CODE not in session.card.codes


def test_a_manual_reward_is_refused_when_the_allocation_cannot_mark_it(tmp_path):
    """A reward the recording could not show is refused, as a pause is: without
    `MANUAL_REWARD` a delivery in the event stream would look like nothing, or like a
    panel press."""
    from dataclasses import replace

    link = _Scripted(script={1: [ManualReward(by=Box("jake"))], 2: [Resume(by=Box("jake"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=2)
    link.wall = wall
    session.allocation = replace(
        session.allocation,
        task_events={
            code: name
            for code, name in session.allocation.task_events.items()
            if name != "MANUAL_REWARD"
        },
    )

    session.run()

    ((name, _, why),) = session.refusals
    assert name == "reward"
    assert "no MANUAL_REWARD event code" in why
    assert session.welfare.deliveries == session.card.codes.count(TASK_REWARD_CODE)


def test_a_manual_reward_that_reaches_a_fluid_stop_ends_the_paused_session_in_that_pass(
    tmp_path,
):
    """Items 1 and 2 of spec §5.5 together (amended 2026-09-28): a manual reward counts
    toward "stop after X mL". `_hold` gives it in its drain and asks `_ends` before the
    pass is over -- the pass that asks the out-of-cage limit -- so the session ends
    there, as a scheduled stop, without waiting for a resume."""
    link = _Scripted(script={1: [ManualReward(by=Box("jake"))]})
    link.queue(ScheduleStop(kind="fluid", value=0.15, by=Box("sam")))
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stop_kind == "operator"
    assert session.stopped_because == "scheduled stop (after 0.15 mL this session) set by sam (box, unverified)"
    assert len(link.waits) == 1, "it ended in the pass that gave the reward"
    assert session.welfare.session_total() == pytest.approx(0.15)
    assert [row["kind"] for row in _controls_rows(session)] == [
        "schedule", "pause", "reward", "scheduled_stop",
    ]
    assert not (session.directory / "trials.jsonl").exists(), "no trial ran"
    assert link.published[-1].stop_kind == "operator"


def test_a_reward_size_staged_while_paused_is_not_a_manual_rewards_until_trials_resume(
    tmp_path,
):
    """A setting staged while paused applies when trials resume (spec §5.1), so a
    manual reward given before then is the size a correct trial pays now -- the applied
    `reward_correct` -- and the staged size is the next trial's."""
    link = _Scripted(
        script={
            1: [SetParameter(name="reward_correct", value=0.3, by=Box("sam"))],
            2: [ManualReward(by=Box("jake"))],
            3: [Resume(by=Box("jake"))],
        }
    )
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=1)
    link.wall = wall

    session.run()

    assert session.pump.delivered[0] == 0.15
    (row,) = _manual_rows(session)
    assert row["ml"] == 0.15
    assert _parameter_changes(session)[0]["now"] == 0.3


def test_a_pump_that_fails_a_manual_reward_faults_the_session_as_a_tasks_would(tmp_path):
    """`welfare.Rig` swallows nothing for a task's reward, and a manual reward takes
    the same path: a pump that will not answer ends the session as a fault, published,
    with the reward charged, since it was charged before the valve opened."""

    class _Broken(Pump):
        def deliver(self, ml: float) -> None:
            raise RuntimeError("the pump did not answer")

    link = _Scripted(script={1: [ManualReward(by=Box("jake"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall
    session.welfare.pump = _Broken()

    with pytest.raises(RuntimeError, match="the pump did not answer"):
        session.run()

    assert session.stop_kind == "fault"
    assert link.published[-1].stop_kind == "fault"
    assert (session.welfare.commanded, session.welfare.deliveries) == (0.15, 1)
    assert session.card.codes[-1] == REWARD_CODE


def test_a_second_manual_reward_in_the_same_drain_as_one_that_reaches_a_fluid_stop_is_given(
    tmp_path,
):
    """Welfare-critical review round 1 of Task 13 (2026-09-28) refused a second press drained in
    the same pass as one reaching a "stop after X mL"; the PI's ruling R-A (2026-12-21) gives a
    hand reward after a stop is decided, so both presses are given, each charged and capped, and
    the session still ends by the schedule in that pass: two deliveries, two rows, the session's
    fluid the two together."""
    link = _Scripted(script={1: [ManualReward(by=Box("jake")), ManualReward(by=Box("jake"))]})
    link.queue(ScheduleStop(kind="fluid", value=0.15, by=Box("sam")))
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link)
    link.wall = wall

    session.run()

    assert session.stop_kind == "operator"
    assert session.stopped_because == "scheduled stop (after 0.15 mL this session) set by sam (box, unverified)"
    assert session.welfare.session_total() == pytest.approx(0.30), "both given"
    assert session.welfare.deliveries == 2
    assert session.card.codes.count(REWARD_CODE) == 2
    assert [row["by"] for row in _manual_rows(session)] == [{"kind": "box", "name": "jake"}] * 2
    assert [r for r in session.refusals if r[0] == "reward"] == []


# --- a session between runs (b3a-1 Task 3) ------------------------------------

MARK_CODE_B3A = 4133  # OPERATOR_MARK

def _service_session(tmp_path, link=None, **spec) -> Session:
    """A `wlx taskd` session, opened: its spec names no run, and it waits between runs.
    Its wall follows its frames, as `_session`'s does."""
    made = Session(
        _spec(tmp_path, task="", trials=0, values={}, **spec),
        card=Card(),
        pump=Pump(),
        link=link if link is not None else Simulated(),
        service=True,
    )
    made.wall_clock = lambda: WALL_NOW + made.now()
    made.left_cage(at=WALL_NOW)
    if made.spec.deployment is Deployment.RIG_FIXED:
        made.head_fixed(at=made.wall_now())
    made.open(how="wlx taskd")
    return made


def test_a_run_starts_from_its_tasks_own_values_under_the_ones_it_was_given(tmp_path):
    """P4d-2b spec §6.2 and S8 §3.4's task layer (the b3a-2 plan, decision 1): a run's
    values are its task's `Param.start`s with what the run was given over them, and its
    start row keeps the two layers apart."""
    session = _service_session(tmp_path)

    session.run(
        RunSpec(task="tasks/fixation_detection.py", trials=2, seed=2, values={"fix_hold": 0.5})
    )

    start, _ = _runs(session)
    assert start["layers"] == {"task": FIXATION_STARTS, "run": {"fix_hold": 0.5}}
    assert start["resolved"] == {**FIXATION_STARTS, "fix_hold": 0.5}
    assert session.stop_kind == "completed", "every parameter it uses had a value"


def test_wlx_runs_one_run_takes_the_tasks_own_value_where_set_gave_none(tmp_path):
    session = _session(_spec(tmp_path, trials=2, values={"fix_hold": 0.5}))

    session.run()

    assert session.stop_kind == "completed"
    assert session.spec.values == {**FIXATION_STARTS, "fix_hold": 0.5}
    start, _ = _runs(session)
    assert start["layers"] == {"task": FIXATION_STARTS, "run": {"fix_hold": 0.5}}


def test_a_service_session_waits_between_runs_and_keeps_the_head_fixed(tmp_path):
    """Plan decisions 1 and 6: a service session sits between runs before its first and
    after each, and its head is released only when the session is ended."""
    session = _service_session(tmp_path)
    assert session.phase == "between_runs" and session.run_index is None

    session.run(_run_spec(trials=2))

    assert (session.phase, session.run_index, session.stop_kind) == ("between_runs", 0, "completed")
    assert session.welfare.fixed_wall_at is not None and session.welfare.released_wall_at is None
    assert 4129 not in session.card.codes
    config = json.loads((session.directory / "config.json").read_text())
    assert config["service"] is True


def test_a_service_session_runs_only_between_runs_and_only_a_run_it_is_given(tmp_path):
    session = _service_session(tmp_path)

    with pytest.raises(ValueError, match="names no task"):
        session.run()
    session.end_runs(Box("jake"))
    with pytest.raises(RuntimeError, match="between runs"):
        session.run(_run_spec(trials=1))


def test_a_service_session_ended_without_a_run_still_builds_its_frames(tmp_path):
    """Task 3's carry, pinned: `Telemetry.of` read `scheduler.block` and raised for a
    session that never ran, so `publish()` and `close()` crashed after `end_runs`. Schema
    10's block and task are `None` before a first run, and the frame builds."""
    link = Simulated()
    session = _service_session(tmp_path, link=link)
    session.end_runs(Box("jake"))

    session.publish()

    frame = link.published[-1]
    assert (frame.run_index, frame.block, frame.task) == (None, None, None)
    assert (frame.outcomes, frame.hangs, frame.owed) == ({}, 0, {})
    assert frame.phase == "awaiting_return" and frame.service is True


def test_a_change_staged_as_a_service_run_ends_is_dropped_and_said(tmp_path):
    """Plan decision 2: nothing between runs applies a staged change, so it is dropped,
    and the feed says so rather than showing it staged for a run that may never come.
    The session's first run is run 1 on the feed, as a person reads it (session-levels
    spec §6)."""
    link = Simulated()
    session = _service_session(tmp_path, link=link)
    link.queue(SetParameter(name="fix_hold", value=0.5, by=Box("jake")))
    link.queue(Stop(by=Box("jake")))

    session.run(_run_spec(trials=5))

    assert session.staged == ()
    assert "fix_hold 0.30 → 0.50 was not applied: run 1 ended first" in [
        control[3] for control in session.controls
    ]


def test_a_between_runs_page_names_one_run_in_every_pane(tmp_path):
    """The session-levels final review, I3, the path and not the piece: a real
    between-runs frame -- the session's second run, stopped with a change staged --
    through the wire and rendered as `wlx serve` renders it. The pill, header and banner
    named it run 2 while *wl-works sees* (`/health`'s text) and the changes feed
    (`_after_service_run`) named it run 1, at the moment an operator decides whether to
    start another."""
    from _frames import view

    from wl_xcon.link import decode, encode
    from wl_xcon.web import fragments

    link = Simulated()
    session = _service_session(tmp_path, link=link)
    session.run(_run_spec(trials=2))
    link.queue(SetParameter(name="fix_hold", value=0.5, by=Box("jake")))
    link.queue(Stop(by=Box("jake")))
    session.run(_run_spec(trials=5))
    session.publish()

    between = decode(encode(link.published[-1]))
    panes = fragments(between, view())

    assert between.phase == "between_runs" and between.run_index == 1
    named = {
        "pill": re.findall(r"run (\d+) ended", panes["state"]),
        "header": re.findall(r'<span class="k">Run</span><span class="v">(\d+)</span>', panes["head-id"]),
        "banner": re.findall(r"Run (\d+) ended", panes["banners"]),
        "wl-works sees": re.findall(r"run (\d+) ended", panes["rt-health"]),
        "changes": re.findall(r"was not applied: run (\d+) ended first", panes["rt-changes"]),
    }
    assert named == dict.fromkeys(named, ["2"])


def test_between_runs_a_command_for_a_run_is_refused_and_a_mark_is_stamped_and_noted(tmp_path):
    session = _service_session(tmp_path)

    session.receive(Pause(by=Box("jake")))
    session.stamp(9)
    session.receive(
        Mark(mark=9, note="restless", by=Box("jake"), pressed_at=None, received_at=None)
    )

    assert "no run is in progress" in session.refusals[-1][2]
    said = [control[3] for control in session.controls]
    assert said[-2:] == ["mark 1 stamped with no run in progress", 'mark 1: "restless"']
    assert session.card.codes[-1] == MARK_CODE_B3A, "strobed, before any run too"


def test_each_phase_of_a_service_session_refuses_a_command_in_its_own_words(tmp_path):
    """Task 2's review: a command's refusal must describe the phase the session is in.
    Before the first run and between runs, no run is in progress -- never "ended"."""
    session = _service_session(tmp_path)

    session.receive(SetParameter(name="fix_hold", value=0.5, by=Box("jake")))
    session.receive(Stop(by=Box("jake")))
    before_first = [why for _, _, why in session.refusals]
    session.run(_run_spec(trials=1))
    session.receive(SetParameter(name="fix_hold", value=0.5, by=Box("jake")))
    between = session.refusals[-1][2]
    session.end_runs(Box("jake"))
    session.receive(SetParameter(name="fix_hold", value=0.5, by=Box("jake")))
    awaiting = session.refusals[-1][2]
    session.returned_to_cage(session.wall_now(), by=Box("jake"), how="the page")
    session.close(how="wlx taskd")
    session.receive(Stop(by=Box("jake")))
    closed = session.refusals[-1][2]

    for why in [*before_first, between]:
        assert "no run is in progress" in why and "start a run first" in why
        assert "ended" not in why and "return" not in why
    assert "the session has ended and is waiting for the animal's return" in awaiting
    assert "recorded by an EndSession sent over the link" in awaiting
    assert "(the page's record return…)" in awaiting
    assert "the session has ended" in closed


def test_a_run_session_keeps_the_terminal_sentence_after_its_loop(tmp_path):
    """`service=False` is unchanged: its post-loop refusal names wlx run's terminal."""
    session = _session(_spec(tmp_path, trials=1))
    session.run()
    session.phase = "awaiting_return"  # what `await_return` sets, without its heartbeat loop

    session.receive(SetParameter(name="fix_hold", value=0.5, by=Box("jake")))

    assert "marked at wlx run's terminal" in session.refusals[-1][2]


def test_between_runs_past_the_limit_the_warning_says_the_animal_must_come_back(tmp_path):
    """P4d-2a's rule for a session with no loop left to stop, between runs too: past the
    limit, the warning is `must_stop`'s sentence."""
    wall = [WALL_NOW]
    session = _service_session(tmp_path)
    session.wall_clock = lambda: wall[0]
    wall[0] = WALL_NOW + 900.0  # past `_bounds`' 800 s ceiling

    warning = session.duration_warning(session.wall_now())

    assert warning == session.welfare.must_stop(session.wall_now())
    assert "ceiling" in warning


def test_ending_the_runs_releases_the_head_once_and_waits_for_the_return(tmp_path):
    session = _service_session(tmp_path)

    session.end_runs(Box("jake"))

    assert session.phase == "awaiting_return"
    assert session.welfare.released_wall_at is not None
    assert session.card.codes.count(4129) == 1
    assert session.stop_kind == "operator"
    assert session.stopped_because == "session ended by jake (box, unverified), before any run"
    with pytest.raises(RuntimeError):
        session.end_runs(Box("jake"))


def test_ending_the_runs_after_a_run_keeps_how_the_run_ended(tmp_path):
    session = _service_session(tmp_path)
    session.run(_run_spec(trials=2))

    session.end_runs(Box("jake"))

    assert (session.stop_kind, session.stopped_because) == ("completed", "every block is finished")


def test_closing_needs_the_return_then_ends_the_session_with_one_closed_frame(tmp_path):
    link = Simulated()
    session = _service_session(tmp_path, link=link, deployment=Deployment.RIG_CHAIRED)
    # One run first: until Task 4, a frame needs a run's scheduler to be built from. Chaired, so
    # the reference task's head-free copy.
    run = _run_spec(trials=1)
    run.task = str(_sessions.head_free_task(tmp_path / "task"))
    session.run(run)
    session.end_runs(Box("jake"))

    with pytest.raises(RuntimeError, match="not home"):
        session.close(how="wlx taskd")
    session.returned_to_cage(session.wall_now(), by=Box("jake"), how="the page")
    session.close(how="wlx taskd")

    assert session.phase == "closed" and session.ended_wall_at is not None
    assert link.published[-1].phase == "closed"
    kinds = [
        json.loads(line)["kind"]
        for line in (session.directory / "welfare_notes.jsonl").read_text().splitlines()
    ]
    assert kinds[-2:] == ["returned", "session ended"]


def test_closing_is_refused_unless_a_service_session_is_awaiting_its_return(tmp_path):
    """Task 3's review, carried to Task 7: `close()` asked only whether the return was
    recorded, so a chaired service session that took one between runs went from
    `between_runs` to `closed` with no `end` row saying its runs had ended. It is refused
    unless the session is a service session awaiting its return; `wlx run`'s own close is
    `await_return`'s, never this."""
    chaired = _service_session(tmp_path / "chaired", deployment=Deployment.RIG_CHAIRED)
    chaired.returned_to_cage(chaired.wall_now(), by=Box("jake"), how="the page")

    with pytest.raises(RuntimeError, match="awaiting its animal's return"):
        chaired.close(how="wlx taskd")
    assert (chaired.phase, chaired.ended_wall_at) == ("between_runs", None)

    run = _session(_spec(tmp_path / "run", trials=1))
    run.run()
    run.phase = "awaiting_return"  # what `await_return` sets, without its heartbeat loop
    run.returned_to_cage(run.wall_now(), by=Box("jake"), how="terminal")
    with pytest.raises(RuntimeError, match="a service session"):
        run.close(how="wlx taskd")
    assert run.ended_wall_at is None


def test_a_closed_service_session_says_its_return_is_recorded_not_awaited(tmp_path):
    """Task 3's review, carried to Task 7: the `closed` phase answered a late command
    with "is waiting for the animal's return" after the return was recorded."""
    session = _service_session(tmp_path, deployment=Deployment.RIG_CHAIRED)
    session.end_runs(Box("jake"))
    session.returned_to_cage(session.wall_now(), by=Box("jake"), how="the page")
    session.close(how="wlx taskd")

    session.receive(Stop(by=Box("jake")))

    closed = session.refusals[-1][2]
    assert "the session has ended" in closed and "return to its cage is recorded" in closed
    assert "waiting" not in closed


# --- b3a-2: the hand reward between runs and while the return is awaited ------------


def test_between_runs_a_hand_reward_is_one_correct_trial_reward_through_the_tasks_path(tmp_path):
    """PI, 2026-09-29 (P4d-2b spec §6.0): "whenever the console is up, the manual reward
    should work". Between runs, one press is one delivery of `reward_correct` at the
    value it holds -- 0.15 mL here -- through `Rig.reward` and `Welfare.deliver`, the
    path a task's reward takes, `MANUAL_REWARD` strobed before the valve, one `reward`
    row at the instant it was commanded, and the feed saying where it was given."""
    session = _service_session(tmp_path)
    pump = _Watched(session.card)
    session.welfare.pump = pump
    commanded, deliveries = session.welfare.commanded, session.welfare.deliveries

    session.receive(ManualReward(by=Box("jake")))

    assert session.welfare.commanded == pytest.approx(commanded + 0.15)
    assert session.welfare.deliveries == deliveries + 1
    assert (pump.delivered, pump.strobed_before) == ([0.15], [REWARD_CODE])
    (row,) = _manual_rows(session)
    assert (row["by"], row["ml"], row["entry"]) == ({"kind": "box", "name": "jake"}, 0.15, "reward_correct")
    assert row.get("where") == "given between runs", "the record says where, as the feed does"
    assert row["at"] == session.welfare.last_delivery_wall_at
    assert session.controls[-1][3] == "0.15 mL of reward_correct, given between runs"
    assert [r for r in session.refusals if r[0] == "reward"] == []


def test_after_a_run_and_while_the_return_is_awaited_a_hand_reward_is_given_and_said_so(tmp_path):
    session = _service_session(tmp_path)
    session.run(_run_spec(trials=1))
    session.receive(ManualReward(by=Box("jake")))
    session.end_runs(Box("jake"))
    session.receive(ManualReward(by=Box("jake")))

    assert [row["run"] for row in _manual_rows(session)] == [0, 0]
    assert [row.get("where") for row in _manual_rows(session)] == [
        "given between runs",
        "given while the animal's return is awaited",
    ]
    assert [said for kind, _, _, said in session.controls if kind == "reward"] == [
        "0.15 mL of reward_correct, given between runs",
        "0.15 mL of reward_correct, given while the animal's return is awaited",
    ]
    assert session.card.codes.count(REWARD_CODE) == 2
    assert [r["event_code"] for r in _manual_rows(session)] == [REWARD_CODE] * 2


def test_a_closed_session_refuses_a_hand_reward_and_gives_nothing(tmp_path):
    session = _service_session(tmp_path)
    session.end_runs(Box("jake"))
    session.returned_to_cage(session.wall_now(), by=Box("jake"), how="the page")
    session.close(how="wlx taskd")
    given = session.welfare.deliveries

    session.receive(ManualReward(by=Box("jake")))

    ((name, by, why),) = [r for r in session.refusals if r[0] == "reward"]
    assert (name, by) == ("reward", Box("jake"))
    assert "the session has ended" in why and "no reward was given" in why
    assert session.welfare.deliveries == given and REWARD_CODE not in session.card.codes


def test_a_pump_that_fails_a_hand_reward_between_runs_is_not_caught(tmp_path):
    """As `welfare.Rig` catches no pump fault for a task's reward: the reward is charged
    before the valve, and the fault goes on to `wlx taskd`, which ends on it and leaves
    the animal stranded for its next start (the b3a-2 plan, decision 4)."""
    session = _service_session(tmp_path)

    class _Broken(Pump):
        def deliver(self, ml: float) -> None:
            raise RuntimeError("solenoid did not answer")

    session.welfare.pump = _Broken()

    with pytest.raises(RuntimeError, match="solenoid did not answer"):
        session.receive(ManualReward(by=Box("jake")))
    assert session.welfare.deliveries == 1, "charged before the valve"


def test_a_fluid_stop_left_from_the_last_run_does_not_refuse_a_reward_between_runs(tmp_path):
    """A scheduled stop belongs to the run it was set on (spec §6.1): a fluid one the run
    never reached is left on the session until the next run starts, which clears it,
    and between runs it is not asked. Here the second press takes the session past it,
    and is given, as the first was."""
    link = Simulated()
    session = _service_session(tmp_path, link=link)
    link.queue(ScheduleStop(kind="fluid", value=0.15, by=Box("sam")))
    link.queue(Stop(by=Box("sam")))
    session.run(_run_spec(trials=2))
    assert session.scheduled_stop[3] == "after 0.15 mL this session", "left from the run"
    assert session.welfare.session_total() == 0.0

    session.receive(ManualReward(by=Box("jake")))
    session.receive(ManualReward(by=Box("jake")))

    assert session.welfare.session_total() == pytest.approx(0.30)
    assert session.card.codes.count(REWARD_CODE) == 2
    assert [r for r in session.refusals if r[0] == "reward"] == []


def _outside_a_run_presses(session: Session) -> None:
    """One press between runs, and one after *End session* while the return is awaited."""
    session.receive(ManualReward(by=Box("jake")))
    session.end_runs(Box("jake"))
    session.receive(ManualReward(by=Box("jake")))


def test_outside_a_run_a_config_without_reward_correct_refuses_the_reward(tmp_path):
    """As during a run: no `reward_correct`, no size, and never another entry's."""
    bounds = Bounds(
        subject="A",
        ceilings={
            "reward_large": Ceiling(value=0.3, maximum=0.4, unit="mL"),
            "out_of_cage": Ceiling(value=800.0, maximum=100_000.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )
    session = _service_session(tmp_path, bounds=bounds)

    _outside_a_run_presses(session)

    whys = [why for name, _, why in session.refusals if name == "reward"]
    assert len(whys) == 2
    assert all("has no 'reward_correct' entry" in why for why in whys)
    assert session.welfare.deliveries == 0 and session.pump.delivered == []
    assert REWARD_CODE not in session.card.codes and _manual_rows(session) == []


def test_outside_a_run_an_allocation_without_manual_reward_refuses_the_reward(tmp_path):
    """As during a run: a reward the recording could not show is not given."""
    session = _service_session(tmp_path)
    session.allocation = dataclasses.replace(
        session.allocation,
        task_events={
            code: name
            for code, name in session.allocation.task_events.items()
            if name != "MANUAL_REWARD"
        },
    )

    _outside_a_run_presses(session)

    whys = [why for name, _, why in session.refusals if name == "reward"]
    assert len(whys) == 2
    assert all("no MANUAL_REWARD event code" in why for why in whys)
    assert session.welfare.deliveries == 0 and session.pump.delivered == []
    assert REWARD_CODE not in session.card.codes and _manual_rows(session) == []



# --- the session's trial number (XC-155) --------------------------------------------


def test_each_trial_line_carries_its_number_counted_across_the_sessions_runs(tmp_path):
    """XC-155 spec §2.2: the number counts from 1 across the whole session, whichever run
    a trial is in, and is written on its `trials.jsonl` line as `trial_number` -- the
    field wl-preproc joins a line to its recorded trial by. `index` and `run` stay
    beside it, per run."""
    session = _service_session(tmp_path)

    session.run(_run_spec(trials=3))
    session.run(_run_spec(trials=2))

    assert [(row["run"], row["index"], row["trial_number"]) for row in _trial_rows(session)] == [
        (0, 0, 1), (0, 1, 2), (0, 2, 3), (1, 0, 4), (1, 1, 5),
    ]


def test_a_new_session_numbers_its_trials_from_1_again(tmp_path):
    """Spec §2.2: unique within one session. A new session is another session --
    another id, another folder -- and starts again at 1."""
    first = _service_session(tmp_path / "a")
    first.run(_run_spec(trials=2))

    second = _service_session(tmp_path / "b")
    second.run(_run_spec(trials=2))

    assert [row["trial_number"] for row in _trial_rows(first)] == [1, 2]
    assert [row["trial_number"] for row in _trial_rows(second)] == [1, 2]


def test_a_trial_that_faults_keeps_its_number_and_the_next_trial_never_reuses_it(
    tmp_path, monkeypatch
):
    """The number is taken as a trial starts (`Session._levels`), so a trial that
    faults has used it -- the recording has it, though no line is written for the trial
    -- and the session's next trial takes the next one. A number used twice would be
    two trials in one recording, and wl-preproc keeps the first and drops the second
    silently (XC-155 spec §2.2)."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def faults_second(*args, **kwargs):
        calls.append(None)
        if len(calls) == 2:
            raise RuntimeError("the display went away")
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", faults_second)
    session = _service_session(tmp_path)

    with pytest.raises(RuntimeError, match="the display went away"):
        session.run(_run_spec(trials=3))
    session.run(_run_spec(trials=2))

    assert [(row["run"], row["trial_number"]) for row in _trial_rows(session)] == [
        (0, 1), (1, 3), (1, 4),
    ]


# --- the trial markers (XC-155) -----------------------------------------------------

#: A task with one state: `FIX_ON` on entering it, `CORRECT` 0.01 s later. No window, no
#: reward and no parameter, so every code its session strobes is one these tests name.
ONE_STATE_TASK = """
from wl_xcon.task import (
    NO_CHOICE, OWED, After, Counting, Mark, On, Outcome, ReactionTime, State, Task, Trial,
)

trial = Trial(
    start="only",
    states=[State("only", enter=[Mark(4096)], go=[On(After(0.01), Outcome.CORRECT)])],
    counting=Counting(after_stimulus=OWED, appears="only"),
)
TASK = Task(
    {"only": trial},
    default="only",
    reaction_time=ReactionTime("only", (Outcome.CORRECT,), "the one state's length"),
    choice=NO_CHOICE,
)
"""


def _escapes(codes: list) -> list:
    """Each `TRIAL_NUMBER` escape in a stream, as the four words from its escape word on.
    Found by the escape word alone, which holds for these tests' streams. A payload word
    is that value only for a trial numbered 0x8001 (32,769) or more, and the one stream
    here past that strobes 65,536, whose payload words are 1 and 0. A checksum is that
    value only when the number's high and low words are equal -- 0, 65,537, 131,074 and
    so on -- which no stream here strobes. **A block's `BLOCK_START` is an escape too**
    (session-levels spec §4): its payload word is that value only for block 32,769, and
    its checksum, 0x8002 XOR the block's number while every task code is 0, only for
    block 3. **So is a run's escape** (XC-205): its payload word is that value only for
    run 32,769, and its checksum, 0x8006 XOR the run's number, only for run 7. No stream
    read here opens a third block or a seventh run."""
    return [codes[i : i + 4] for i, code in enumerate(codes) if code == TRIAL_NUMBER_ESCAPE]


def test_each_trial_is_opened_numbered_and_closed_in_the_stream(tmp_path):
    """XC-155 spec §2.1, the whole stream of a `wlx run` session of two trials: after
    `HEAD_FIXED` and `RUN_START`, wl-preproc's run escape -- 0x8006, the run's number in
    the session, task code 0, and the checksum (XC-205) -- then the run's one block
    opens -- `BLOCK_START` (0x8002), its number in the session, task code 0, and the
    checksum (session-levels spec §4) -- then each trial is `TRIAL_START`, its number's
    escape -- 0x8001, the high word, the low word, and 0x8001 XOR both as the checksum --
    then the task's own `FIX_ON`, the outcome marker (34, correct) and `TRIAL_END`; then
    `BLOCK_END` (3), wl-preproc's `RUN_END` marker (4), `RUN_END` and `HEAD_RELEASED`."""
    task = tmp_path / "one_state.py"
    task.write_text(ONE_STATE_TASK)
    session = _session(_spec(tmp_path, trials=2, task=str(task), values={}))

    session.run()

    assert session.card.codes == [
        4128, RUN_START,
        RUN_ESCAPE, 0x0001, 0x0000, 0x8007,
        BLOCK_START, 0x0001, 0x0000, 0x8003,
        TRIAL_START_CODE, TRIAL_NUMBER_ESCAPE, 0x0000, 0x0001, 0x8000, 4096, 34, TRIAL_END_CODE,
        TRIAL_START_CODE, TRIAL_NUMBER_ESCAPE, 0x0000, 0x0002, 0x8003, 4096, 34, TRIAL_END_CODE,
        BLOCK_END,
        RUN_END_MARKER, RUN_END, 4129,
    ]
    assert [row["trial_number"] for row in _trial_rows(session)] == [1, 2]


def test_the_escapes_number_the_trials_across_runs_as_their_lines_do(tmp_path):
    """Spec §2.2, in the stream: the escapes of a `wlx taskd` session's two runs carry
    1 to 5, the numbers its lines carry, and a new session's first escape carries 1."""
    session = _service_session(tmp_path / "a")
    session.run(_run_spec(trials=3))
    session.run(_run_spec(trials=2))
    other = _service_session(tmp_path / "b")
    other.run(_run_spec(trials=1))

    assert _escapes(session.card.codes) == [
        [TRIAL_NUMBER_ESCAPE, 0x0000, number, TRIAL_NUMBER_ESCAPE ^ number]
        for number in range(1, 6)
    ]
    assert [row["trial_number"] for row in _trial_rows(session)] == [1, 2, 3, 4, 5]
    assert _escapes(other.card.codes) == [[TRIAL_NUMBER_ESCAPE, 0x0000, 0x0001, 0x8000]]


def test_nothing_is_strobed_inside_a_trial_numbers_escape(tmp_path):
    """S2 §6 item 3: an escape is atomic -- "no other code may be emitted between them,
    on any code path". wl-preproc reads the payload by position, so a word strobed
    inside it fails the checksum and loses the trial. Here a mark arrives at every
    check -- each boundary's, every frame's and each paused wait's -- a change is
    staged, and after the second trial the session is paused, given a hand reward while
    held, and resumed, so the loop strobes something everywhere it can. Each trial's
    escape still goes out whole, straight after its `TRIAL_START`, with its boundary's
    mark before the trial opens and its first frame's after `FIX_ON`; the pause, the
    reward and the resume all fall between the second trial's close and the third's
    opening. **The block's escape is atomic too** (session-levels spec §4): the first
    trial opens the run's one block, so its boundary's mark comes before `BLOCK_START`
    and the block's four words go out whole, straight before that trial's
    `TRIAL_START`. **And the run's** (XC-205): its four words go out whole, straight
    after `RUN_START` and before the first boundary's mark."""
    link = _Scripted(script={1: [ManualReward(by=Box("jake"))], 2: [Resume(by=Box("sam"))]}, step=10.0)
    link.marks.extend([5] * 100_000)
    link.queue(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=3)
    link.wall = wall
    _scheduled_at_trial(link, session, 2, Pause(by=Box("jake")))

    session.run()

    codes = session.card.codes
    opened = [i for i, code in enumerate(codes) if code == TRIAL_START_CODE]
    assert len(opened) == 3
    for number, at in enumerate(opened, start=1):
        if number == 1:
            assert codes[at - 4 : at] == [BLOCK_START, 0x0001, 0x0000, 0x8003], (
                "the block's escape, whole, just before its first trial opens"
            )
            assert codes[at - 5] == MARK_CODE, "the boundary's mark, before the block opens"
            assert codes[at - 10 : at - 5] == [RUN_START, RUN_ESCAPE, 0x0001, 0x0000, 0x8007], (
                "the run's escape, whole, straight after RUN_START and before the mark"
            )
        else:
            assert codes[at - 1] == MARK_CODE, "the boundary's mark, before the trial opens"
        assert codes[at : at + 5] == [
            TRIAL_START_CODE, TRIAL_NUMBER_ESCAPE, 0x0000, number, TRIAL_NUMBER_ESCAPE ^ number,
        ]
        # The fixation point's place (the eye-calibration codes, 2026-12-08), whole, as the start
        # state shows it, before the trial's first frame; then its `FIX_ON` and the first frame's mark.
        assert codes[at + 5 : at + 10] == list(
            words_for_target(FIXATION_POINT, 0.0, 0.0)), "the point's place, whole"
        assert codes[at + 10 : at + 12] == [FIX_ON, MARK_CODE], "the first frame's, after"
    assert 4130 in codes, "the staged change was strobed at a boundary"
    between = codes[codes.index(TRIAL_END_CODE, opened[1]) : opened[2]]
    assert [code for code in between if code in (PAUSE_CODE, REWARD_CODE, RESUME_CODE)] == [
        PAUSE_CODE, REWARD_CODE, RESUME_CODE,
    ], "held between the second trial and the third, and a hand reward given there"
    assert MARK_CODE in between[between.index(PAUSE_CODE) :], "a mark while held"
    assert codes.count(REWARD_CODE) == 1, "the one hand reward, given while held"


def test_a_trial_that_faults_is_opened_and_numbered_and_never_closed(tmp_path, monkeypatch):
    """Spec §2.1: a trial that faults strobes no `TRIAL_END` -- the card may be what
    failed -- and wl-preproc infers its end, as for any trial without one. Its opening
    and its number went out whole before its first frame, and nothing after them."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def faults_second(*args, **kwargs):
        calls.append(None)
        if len(calls) == 2:
            raise RuntimeError("the display went away")
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", faults_second)
    session = _session(_spec(tmp_path, trials=3))

    with pytest.raises(RuntimeError, match="the display went away"):
        session.run()

    codes = session.card.codes
    assert codes[-5:] == [TRIAL_START_CODE, TRIAL_NUMBER_ESCAPE, 0x0000, 0x0002, 0x8003]
    assert (codes.count(TRIAL_START_CODE), codes.count(TRIAL_END_CODE)) == (2, 1)


def test_a_trial_that_reaches_no_outcome_is_still_closed(tmp_path, monkeypatch):
    """A trial `run_trial` returns from without an outcome -- a hang, at `max_frames`,
    which a task that passes `check()` can still reach, since check 4 exempts a state
    declared `unbounded=True` (a lever never pressed) -- strobes no outcome marker, and
    it still ended: `TRIAL_END` closes it, and its line records `hang`. **It is one of a flat
    run's two trials** (the engine C2a plan: a missed acquisition, which a flat run's every-trial
    table spends), so the second runs whole and the run ends. Both trials lie in the run's one
    block, opened before the first and closed after the second (session-levels spec §4)."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def hangs_first(*args, **kwargs):
        calls.append(None)
        if len(calls) == 1:
            return real(*args, max_frames=1, **kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", hangs_first)
    task = tmp_path / "one_state.py"
    task.write_text(ONE_STATE_TASK)
    session = _session(_spec(tmp_path, trials=2, task=str(task), values={}))

    session.run()

    assert session.card.codes == [
        4128, RUN_START,
        RUN_ESCAPE, 0x0001, 0x0000, 0x8007,
        BLOCK_START, 0x0001, 0x0000, 0x8003,
        TRIAL_START_CODE, TRIAL_NUMBER_ESCAPE, 0x0000, 0x0001, 0x8000, 4096, TRIAL_END_CODE,
        TRIAL_START_CODE, TRIAL_NUMBER_ESCAPE, 0x0000, 0x0002, 0x8003, 4096, 34, TRIAL_END_CODE,
        BLOCK_END,
        RUN_END_MARKER, RUN_END, 4129,
    ]
    assert [(row["outcome"], row["counting"]) for row in _trial_rows(session)] == [
        ("hang", "spent"), ("correct", "counted")]


def test_a_trial_that_reaches_the_longest_trial_is_shown_again_as_a_missed_acquisition(
        tmp_path, monkeypatch):
    """XC-287; the PI, 2026-10-11: "it isn't a fixation break, it is a missed acquisition" --
    repeated like a fault. In a block of one condition owing one trial, the hang is owed and its
    condition, the only one still owed, comes straight back; its line still says `hang`. A hang
    neither counted nor came back before engine build C2a (the plan's fourth defect)."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def hangs_first(*args, **kwargs):
        calls.append(None)
        if len(calls) == 1:
            return real(*args, max_frames=1, **kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", hangs_first)
    task = tmp_path / "one_state.py"
    task.write_text(ONE_STATE_TASK)
    block = Block(name="b", conditions=[Condition("only", {}, target=1)])
    session = _session(_spec(tmp_path, trials=1, task=str(task), values={}, blocks=[block]))

    session.run()

    assert [(row["outcome"], row["counting"], row["repeat_of"], row["at_once"])
            for row in _trial_rows(session)] == [("hang", "owed", None, False),
                                                 ("correct", "counted", 0, True)]


@pytest.mark.parametrize(("blocks", "said"), [
    ([Block(name="b", conditions=[Condition("only", {}, target=1)])],
     "trial 0 (only) reached the longest trial, 5 minutes, with no outcome: recorded as a hang, a "
     "missed acquisition, and shown again"),
    (None, "trial 0 (session) reached the longest trial, 5 minutes, with no outcome: recorded as a "
           "hang, a missed acquisition, and used up as one of the run's trials"),
], ids=["block", "plain run"])
def test_a_trial_at_the_longest_trial_is_said_on_the_console(tmp_path, monkeypatch, blocks, said):
    """The engine C2a plan's science review, D4, and the controller's ruling: a trial that ran five
    minutes is a warning on the changes feed, naming the trial and what it did to the count -- shown
    again in a block, used up in a plain run of N -- and nothing stops."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def hangs_first(*args, **kwargs):
        calls.append(None)
        if len(calls) == 1:
            return real(*args, max_frames=1, **kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", hangs_first)
    task = tmp_path / "one_state.py"
    task.write_text(ONE_STATE_TASK)
    extra = {} if blocks is None else {"blocks": blocks}
    session = _session(_spec(tmp_path, trials=2, task=str(task), values={}, **extra))

    session.run()

    assert [s for kind, by, _, s in session.controls if kind == "warning" and by is None] == [said]
    assert session.stop_kind == "completed"


def test_a_hang_past_its_conditions_repeat_limit_says_its_debt_was_forgiven(
        tmp_path, monkeypatch):
    """Task 5's sentence reached through a run: a trial that ran the longest trial is owed, and a
    table whose `cap` is 0 allows no repeat, so the condition's remaining debt is forgiven (§16.6)
    and the console's changes feed says so, where `_hung` was only unit-tested with owed 0."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def hangs_first(*args, **kwargs):
        calls.append(None)
        if len(calls) == 1:
            return real(*args, max_frames=1, **kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", hangs_first)
    task = tmp_path / "one_state.py"
    task.write_text(ONE_STATE_TASK)
    block = Block(name="b", counting=Counting(after_stimulus=OWED, cap=0),
                  conditions=[Condition("only", {}, target=2)])
    session = _session(_spec(tmp_path, trials=2, task=str(task), values={}, blocks=[block]))

    session.run()

    assert [s for kind, by, _, s in session.controls if kind == "warning" and by is None] == [
        "trial 0 (only) reached the longest trial, 5 minutes, with no outcome: recorded as a "
        "hang, a missed acquisition, and owed, its condition's remaining debt forgiven"]
    (end,) = [row for row in _runs(session) if row["event"] == "end"]
    assert [(s["condition"], s["trials"], s["because"]) for s in end["shortfalls"]] == [
        ("only", 2, "cap")]


def _hang_after_the_targets(tmp_path, monkeypatch, drum: bool) -> list[str]:
    """A criterion block of one condition, target 1, "3 correct in a row": a right answer, a hang,
    then right answers. Returns the changes feed's warnings of the run."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def scripted(*args, **kwargs):
        calls.append(None)
        result = real(*args, **kwargs)
        outcome = None if len(calls) == 2 else Outcome.CORRECT
        return dataclasses.replace(result, outcome=outcome)

    monkeypatch.setattr(taskd, "run_trial", scripted)
    block = Block(name="drill", conditions=[Condition("c", {}, target=1)], criterion=(1.0, 3),
                  drum=drum)
    session = _session(_spec(tmp_path, trials=400, blocks=[block]))

    session.run()

    assert session.stop_kind == "completed"
    return [said for kind, by, _, said in session.controls if kind == "warning" and by is None]


_HANG = ("trial 1 (c) reached the longest trial, 5 minutes, with no outcome: recorded as a hang, "
         "a missed acquisition, and ")


def test_a_hang_past_a_criterion_blocks_targets_says_it_is_not_shown_again(tmp_path, monkeypatch):
    """The final review's probe: past the targets nothing is owed and nothing is forgiven (no
    shortfall is written), so the sentence says the block is past its targets, not that a debt was
    forgiven."""
    warned = _hang_after_the_targets(tmp_path, monkeypatch, drum=False)

    assert warned == [_HANG + "not shown again: its block is past its targets"]


def test_a_hang_under_drumming_past_the_targets_says_it_is_drummed_back(tmp_path, monkeypatch):
    """The same run with drumming on: the hang is not right, so it is drummed straight back, and
    the sentence says that, not that the block is past its targets."""
    warned = _hang_after_the_targets(tmp_path, monkeypatch, drum=True)

    assert warned == [_HANG + "drummed back at once"]


def test_first_answers_only_ends_a_percentage_block_where_first_answers_decide(
        tmp_path, monkeypatch):
    """The path of the training setting `first_answers` (the PI, 2026-10-18), through a session: a
    percentage block under drumming, "1 of the last 2", whose first trial is answered wrong, wrong
    again and then right. Judging every answer, the window reads wrong, wrong, right and the block
    would end at the third try; judging first answers only it reads the first wrong answer alone,
    the drummed tries leave it, and the block ends one trial later, when the next trial's first
    answer is right."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def scripted(*args, **kwargs):
        calls.append(None)
        result = real(*args, **kwargs)
        outcome = Outcome.WRONG_TARGET if len(calls) <= 2 else Outcome.CORRECT
        return dataclasses.replace(result, outcome=outcome)

    monkeypatch.setattr(taskd, "run_trial", scripted)
    block = Block(name="drill", conditions=[Condition("c", {}, target=1)], criterion=(0.5, 2),
                  drum=True)
    link = _Drained({1: [Training(setting="first_answers", on=True, by=Box("jake"))]})
    session = _session(_spec(tmp_path, trials=400, blocks=[block]), link=link)

    session.run()

    assert session.stop_kind == "completed"
    assert [(row["outcome"], row["drummed"]) for row in _trial_rows(session)] == [
        ("wrong_target", False), ("wrong_target", True), ("correct", True), ("correct", False)]


@pytest.mark.parametrize(("counted", "owed", "ending"), [
    ("owed", 2, "and shown again"),
    ("owed", 0, "and owed, its condition's remaining debt forgiven"),
    ("owed", 0, "and drummed back at once"),
    ("owed", 2, "and drummed back at once"),
    ("owed", 0, "and not shown again: its block is past its targets"),
    ("spent", 0, "and used up as one of the run's trials"),
    ("counted", 0, "and counted toward its condition"),
    ("unpaid", 0, "and left unpaid"),
], ids=["owed", "owed, debt forgiven", "owed, drummed", "owed, drummed with debt", "owed, past",
        "spent", "counted", "unpaid"])
def test_the_hang_warning_says_what_each_kind_of_count_did_to_the_trial(counted, owed, ending):
    """`_hung`'s sentences, each asserted: the console tells the trainer which trial of which
    condition hung and which way the table counted it (the controller's ruling, pre-flight Q6),
    and for an owed trial what is true of it: forgiven only where a shortfall was written."""
    from wl_xcon import taskd

    said = taskd._hung(
        7, "near", counted, owed,
        drummed="drummed" in ending, forgiven="forgiven" in ending, past="past" in ending)

    assert said.startswith("trial 7 (near) reached the longest trial, 5 minutes, with no outcome: ")
    assert said.endswith(f"recorded as a hang, a missed acquisition, {ending}")


def test_a_number_past_16_bits_is_strobed_whole_high_word_first(tmp_path):
    """Spec §2.2, the ceiling: the escape carries a uint32, and the session strobes the
    true number, never a truncated one -- a truncated number would name two trials in
    one recording. Trial 65,536 is the first whose high word is not 0. (Set on the
    counter directly: no test runs 65,535 trials to reach it.)"""
    task = tmp_path / "one_state.py"
    task.write_text(ONE_STATE_TASK)
    session = _session(_spec(tmp_path, trials=1, task=str(task), values={}))
    session._levels.trials = 0xFFFF

    session.run()

    assert _escapes(session.card.codes) == [[TRIAL_NUMBER_ESCAPE, 0x0001, 0x0000, 0x8000]]
    assert [row["trial_number"] for row in _trial_rows(session)] == [65_536]


def test_a_number_past_uint32_faults_the_session_before_its_trial_opens(tmp_path):
    """The escape's words are computed before `TRIAL_START`, so `words_for`, the one call
    at a trial's opening that can raise before anything is strobed, raises ahead of the
    stream: a number the escape cannot carry faults the session with nothing of that
    trial strobed, never a `TRIAL_START` left with no number after it. Nor the
    `BLOCK_START` that trial would have opened: the block's words are computed first
    and strobed with the trial's (session-levels spec §4). The run was opened, whole,
    before its first boundary: `RUN_START` and wl-preproc's run escape (XC-205), and no
    `RUN_END` marker for a run that faulted. (Set on the counter directly, as above.)"""
    task = tmp_path / "one_state.py"
    task.write_text(ONE_STATE_TASK)
    session = _session(_spec(tmp_path, trials=1, task=str(task), values={}))
    session._levels.trials = 0xFFFFFFFF

    with pytest.raises(ValueError, match="out of uint32 range"):
        session.run()

    assert session.card.codes == [4128, RUN_START, RUN_ESCAPE, 0x0001, 0x0000, 0x8007]
    assert session.stop_kind == "fault"


@_contract
def test_a_sessions_stream_assembles_in_wl_preproc_into_its_trials_numbered_across_runs(tmp_path):
    """XC-155 spec §4, the path and not the piece: a `wlx taskd` session's two runs on
    the simulated card, decoded by wl-preproc's `decode_stream` and assembled by its
    `assemble` -- the code that turns a recording into trials. One trial per trial run,
    numbered 1 to 43 across both runs, each with a start and a recorded end, nothing
    it could not decode; and every `trials.jsonl` line joins the assembled trial its
    `trial_number` names, whose outcome is the line's own. **Forty-three trials**, so
    trials 32 to 38 carry payload words equal to `TRIAL_START`, `TRIAL_END` and the
    outcome markers, and must be read as numbers."""
    session = _service_session(tmp_path)
    session.run(_run_spec(trials=3))
    session.run(_run_spec(trials=40, seed=5))
    session.end_runs(Box("jake"))

    stream = [(i * 0.001, word) for i, word in enumerate(session.card.codes)]
    assembly = their_assemble(their_events.decode_stream(stream))
    lines = _trial_rows(session)

    assert assembly.errors == []
    assert [trial.trial_id for trial in assembly.trials] == list(range(1, 44))
    # Two runs in wl-preproc's terms, each closed (XC-205), although trial 4's low word
    # is its `RUN_END` marker and trial 7's checksum its run escape.
    assert [(run.run_number, run.task_type) for run in assembly.runs] == [(1, 0), (2, 0)]
    assert all(run.end_s is not None for run in assembly.runs)
    assert [(line["run"], line["index"]) for line in lines] == [
        *[(0, index) for index in range(3)],
        *[(1, index) for index in range(40)],
    ]
    by_number = {line["trial_number"]: line for line in lines}
    assert sorted(by_number) == list(range(1, 44)), "one line for each number"
    for trial in assembly.trials:
        line = by_number[trial.trial_id]
        marker = their_events.Marker(session.allocation.outcomes[Outcome(line["outcome"])])
        assert trial.outcome == marker.name.removeprefix("TRIAL_").lower(), line
        assert trial.end_s is not None and trial.start_s < trial.end_s, line


# --- where each trial sits in the session (session-levels spec §3) ------------------


def _plan(*names, each=2):
    """A plan whose blocks recur by name: every trial pays, so each block runs exactly `each`."""
    return [
        Block(
            name=name,
            conditions=[Condition(name.lower(), {}, target=each)],
            counting=EVERY_TRIAL,
        )
        for name in names
    ]


def _levels_run(blocks=None, trials=50, seed=2):
    return RunSpec(
        task="tasks/fixation_detection.py", trials=trials, seed=seed, values=dict(VALUES), blocks=blocks
    )


def test_each_trial_line_carries_the_fluid_it_commanded_and_its_last_reward(tmp_path):
    """XC-026 spec §4 item 1, §8a item 3: a line's fluid is what was commanded during the
    trial; a rewarded trial has its last reward's instant, an unrewarded one null."""
    session = _service_session(tmp_path)
    session.run(_levels_run(blocks=_plan("X", each=4)))

    lines = _trial_rows(session)
    assert sum(line["fluid_ml"] for line in lines) == pytest.approx(session.welfare.commanded)
    rewarded = [line for line in lines if line["fluid_ml"] > 0]
    assert rewarded, "the plan's seed gives at least one rewarded trial"
    assert all(line["last_reward_at"] is not None for line in rewarded)
    assert all(line["last_reward_at"] is None for line in lines if line["fluid_ml"] == 0)


def test_each_trial_start_is_written_before_the_trial_runs(tmp_path, monkeypatch):
    """§8a item 1: a trial that faults has its start row and no line."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def faults_second(*args, **kwargs):
        calls.append(None)
        if len(calls) == 2:
            raise RuntimeError("the display went away")
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", faults_second)
    session = _service_session(tmp_path)
    run = _levels_run(blocks=_plan("X", each=3))
    try:
        session.run(run)
    except RuntimeError:
        pass  # a service session may raise or record the fault and return

    path = session.directory / "trial_starts.jsonl"
    starts = [json.loads(line) for line in path.read_text().splitlines()]
    assert [row["trial_number"] for row in starts] == [1, 2]
    assert [line["trial_number"] for line in _trial_rows(session)] == [1]
    # The task by its name, its file's stem for one declaring none (the paradigms design §5.9).
    assert (starts[0]["run"], starts[0]["task"]) == (0, Path(run.task).stem)


def test_config_records_the_days_earlier_fluid_known_and_unknown(tmp_path):
    """§4 item 3: null when unknown, never zero."""
    def read(s):
        return json.loads((s.directory / "config.json").read_text())

    known = _service_session(tmp_path / "a", already_delivered_today=42.5)
    unknown = _service_session(tmp_path / "b", already_delivered_today=None)
    assert read(known)["already_delivered_today"] == 42.5
    assert read(unknown)["already_delivered_today"] is None


def test_bounds_record_is_what_config_json_holds_after_an_open(tmp_path):
    """XC-026 plan ruling 3: one helper builds both sides of a resume's comparison."""
    from wl_xcon.taskd import bounds_record

    session = _service_session(tmp_path)
    held = json.loads((session.directory / "config.json").read_text())["bounds"]
    assert held == bounds_record(session.spec.bounds)
    assert held["ceilings"]["reward_correct"] == {"value": 0.15, "maximum": 0.40, "unit": "mL"}
    assert held["minima"] == {"daily_fluid": {"value": 250.0, "unit": "mL"}}


def _other_run(tmp_path, blocks):
    """A run of a second task: `ONE_STATE_TASK`, written to a file of its own."""
    path = tmp_path / "one_state.py"
    path.write_text(ONE_STATE_TASK)
    return RunSpec(task=str(path), trials=50, seed=2, values={}, blocks=blocks)


#: The ten position numbers in `trials.jsonl`'s names, in spec §3's order. Written out
#: rather than read from `levels.Position`, so a field misnamed there fails here.
POSITION_FIELDS = (
    "trial_number", "trial_in_task", "trial_in_run", "trial_in_block",
    "block_in_session", "block_in_task", "block_in_run",
    "run_in_session", "run_in_task", "task_in_session",
)


def test_every_line_carries_its_position_across_runs_blocks_and_tasks(tmp_path):
    """Spec §3 on a real service session: fixation with blocks X, Y, X; a second task
    (`one_state`); then fixation again with X, Y. Each line's ten numbers are what the
    spec's definitions give: trials 1-6 in blocks 1-3, trial 7 in block 4, trials 8-11
    in blocks 5-6."""
    session = _service_session(tmp_path)
    session.run(_levels_run(blocks=_plan("X", "Y", "X")))
    session.run(_other_run(tmp_path, _plan("C", each=1)))
    session.run(_levels_run(blocks=_plan("X", "Y")))
    session.end_runs(Box("jake"))

    lines = _trial_rows(session)
    last = lines[-1]
    assert [line["trial_number"] for line in lines] == list(range(1, 12))
    assert {k: last[k] for k in (
        "trial_in_task", "trial_in_run", "trial_in_block", "block_in_session",
        "block_in_task", "block_in_run", "run_in_session", "run_in_task", "task_in_session",
    )} == {
        "trial_in_task": 10, "trial_in_run": 4, "trial_in_block": 2, "block_in_session": 6,
        "block_in_task": 5, "block_in_run": 2, "run_in_session": 3, "run_in_task": 2,
        "task_in_session": 1,
    }
    assert [line["block"] for line in lines[:6]] == ["X", "X", "Y", "Y", "X", "X"]
    # **Every line, worked out by hand** (spec §9), in `POSITION_FIELDS`' order.
    assert [tuple(line[k] for k in POSITION_FIELDS) for line in lines] == [
        # fixation, its first run: blocks X, Y, X, the session's 1-3.
        (1, 1, 1, 1, 1, 1, 1, 1, 1, 1),
        (2, 2, 2, 2, 1, 1, 1, 1, 1, 1),
        (3, 3, 3, 1, 2, 2, 2, 1, 1, 1),
        (4, 4, 4, 2, 2, 2, 2, 1, 1, 1),
        (5, 5, 5, 1, 3, 3, 3, 1, 1, 1),
        (6, 6, 6, 2, 3, 3, 3, 1, 1, 1),
        # one_state, the session's second task: block C, the session's 4th.
        (7, 1, 1, 1, 4, 1, 1, 2, 1, 2),
        # fixation, its second run: blocks X, Y, the session's 5-6 and its own 4-5.
        (8, 7, 1, 1, 5, 4, 1, 3, 2, 1),
        (9, 8, 2, 2, 5, 4, 1, 3, 2, 1),
        (10, 9, 3, 1, 6, 5, 2, 3, 2, 1),
        (11, 10, 4, 2, 6, 5, 2, 3, 2, 1),
    ]
    assert [(line["run"], line["index"], line["block"]) for line in lines] == [
        (0, 0, "X"), (0, 1, "X"), (0, 2, "Y"), (0, 3, "Y"), (0, 4, "X"), (0, 5, "X"),
        (1, 0, "C"),
        (2, 0, "X"), (2, 1, "X"), (2, 2, "Y"), (2, 3, "Y"),
    ], "the 0-based fields and the block type stay as they were"


def test_a_runs_start_row_places_it_in_the_session(tmp_path):
    """Spec §3: `runs.jsonl`'s start row gains `run_in_session`, `run_in_task` and
    `task_in_session`, so a run is placed without reading its trials. A third run, of a
    second task, is what tells the three apart: its run in the task is 1, not 3."""
    session = _service_session(tmp_path)
    session.run(_levels_run(blocks=_plan("X")))
    session.run(_levels_run(blocks=_plan("X")))
    session.run(_other_run(tmp_path, _plan("C", each=1)))
    session.end_runs(Box("jake"))

    starts = [row for row in _runs(session) if row["event"] == "start"]
    assert [(r["run_in_session"], r["run_in_task"], r["task_in_session"]) for r in starts] == [
        (1, 1, 1),
        (2, 2, 1),
        (3, 1, 2),
    ]


# --- each block in the recording (session-levels spec §4) ---------------------------


def _framed(codes):
    """Each word of a stream that is not inside an escape, with its index, read by
    position as wl-preproc reads it: an escape (a word at or above 0x8000) is followed by
    its two payload words and its checksum, all three skipped -- `TRIAL_NUMBER`'s,
    `BLOCK_START`'s and the run's `0x8006` alike (XC-205), each two words and a checksum
    in wl-preproc's `PAYLOAD_WORD_COUNTS`. Trial 3's checksum is 0x8002 and its low word
    is 3, trial 4's low word is 4 and trial 7's checksum 0x8006, and run 4's checksum is
    0x8002, so a scan by value would misread each (XC-155's cut-escape finding)."""
    out, i = [], 0
    while i < len(codes):
        out.append((i, codes[i]))
        i += 4 if codes[i] >= 0x8000 else 1
    return out


def _block_words(codes):
    """The stream's run and block markers in order, read by position (`_framed`): a
    run's escape as `("run", run_in_session)` and its `RUN_END` marker as `"run end"`
    (XC-205), a block's `BLOCK_START` as `("start", block_in_session)` and its
    `BLOCK_END` as `"end"`."""
    out = []
    for i, word in _framed(codes):
        if word == RUN_ESCAPE:
            out.append(("run", codes[i + 1]))
        elif word == BLOCK_START:
            out.append(("start", codes[i + 1]))
        elif word == BLOCK_END:
            out.append("end")
        elif word == RUN_END_MARKER:
            out.append("run end")
    return out


def test_each_block_is_opened_and_closed_in_the_stream(tmp_path):
    session = _service_session(tmp_path)
    session.run(_levels_run(blocks=_plan("X", "Y", "X")))
    session.end_runs(Box("jake"))

    assert _block_words(session.card.codes) == [
        ("run", 1), ("start", 1), "end", ("start", 2), "end", ("start", 3), "end", "run end",
    ]


def test_a_block_opens_just_before_its_first_trial_and_closes_after_its_last(tmp_path):
    session = _service_session(tmp_path)
    session.run(_levels_run(blocks=_plan("X")))
    session.end_runs(Box("jake"))

    codes = session.card.codes
    first = codes.index(TRIAL_START_CODE)
    assert codes[first - 4 : first] == words_for_block(1, UNALLOCATED_TASK_CODE)
    last = len(codes) - 1 - codes[::-1].index(TRIAL_END_CODE)
    assert codes[last + 1 : last + 4] == [BLOCK_END, RUN_END_MARKER, RUN_END]


def test_every_run_opens_and_closes_in_the_stream(tmp_path):
    """XC-205 (session-levels spec §4: `RUN_START`, then each block, then `RUN_END`): a
    run opens with the allocation's `RUN_START` (4135) and then wl-preproc's run escape --
    0x8006, its `run_in_session`, task code 0, and the checksum -- unbroken, before its
    first `BLOCK_START`; it closes with its last block's `BLOCK_END`, wl-preproc's
    `RUN_END` marker (4), then the allocation's `RUN_END` (4136). A two-run service
    session numbers its runs 1 and 2, as their start rows do. Read by position
    (`_framed`), never by value."""
    session = _service_session(tmp_path)
    session.run(_levels_run(blocks=_plan("X")))
    session.run(_levels_run(blocks=_plan("X", "Y")))
    session.end_runs(Box("jake"))

    codes = session.card.codes
    assert _block_words(codes) == [
        ("run", 1), ("start", 1), "end", "run end",
        ("run", 2), ("start", 2), "end", ("start", 3), "end", "run end",
    ]
    framed = _framed(codes)
    opened = [i for i, word in framed if word == RUN_START]
    closed = [i for i, word in framed if word == RUN_END]
    assert [codes[i : i + 7] for i in opened] == [
        [RUN_START, RUN_ESCAPE, 0x0001, 0x0000, 0x8007, BLOCK_START, 0x0001],
        [RUN_START, RUN_ESCAPE, 0x0002, 0x0000, 0x8004, BLOCK_START, 0x0002],
    ]
    assert [codes[i - 2 : i + 1] for i in closed] == [[BLOCK_END, RUN_END_MARKER, RUN_END]] * 2
    starts = [row for row in _runs(session) if row["event"] == "start"]
    assert [row["run_in_session"] for row in starts] == [1, 2]


def _closes_its_block_before_run_end(codes) -> bool:
    """`BLOCK_END`, then wl-preproc's `RUN_END` marker (XC-205), are the two words just
    before the run's `RUN_END`, the stream's last."""
    end = len(codes) - 1 - codes[::-1].index(RUN_END)
    return codes[end - 2 : end] == [BLOCK_END, RUN_END_MARKER]


def test_a_run_ended_by_the_out_of_cage_limit_closes_its_open_block_first(tmp_path):
    """Spec §4: a limit is an end by design, so the block open when it lands gets its
    `BLOCK_END`, then `RUN_END` (the session-levels final review, M9)."""
    link = Simulated()
    session = _session(_spec(tmp_path, trials=10_000), link=link)

    session.run()

    assert session.stop_kind == "limit"
    assert _trials_run(session) > 0, "the limit landed mid-run, inside a block"
    assert _block_words(session.card.codes) == [("run", 1), ("start", 1), "end", "run end"]
    assert _closes_its_block_before_run_end(session.card.codes)


def test_a_run_ended_by_a_scheduled_stop_closes_its_open_block_first(tmp_path):
    """Spec §4: a scheduled stop is an operator's stop, an end by design, so the open
    block gets its `BLOCK_END`, then `RUN_END` (the session-levels final review, M9)."""
    link = Simulated()
    session = _session(_spec(tmp_path, trials=50), link=link)
    _scheduled_at_trial(link, session, 2, ScheduleStop(kind="trials", value=3, by=Box("jake")))

    session.run()

    assert session.stopped_because == "scheduled stop (after trial 5) set by jake (box, unverified)"
    assert _block_words(session.card.codes) == [("run", 1), ("start", 1), "end", "run end"]
    assert _closes_its_block_before_run_end(session.card.codes)


def test_a_run_stopped_before_its_first_trial_marks_no_block(tmp_path):
    """Review Focus 1: a Stop drained at the first boundary ends the run with no trial;
    the next run's first block is number 1. In a service session a `Stop` ends the run,
    not the session: the run returns to between runs (`Session._after_service_run`),
    and the next `run` clears its reason, so the second run starts. **The stopped run is
    still a run** (XC-205): ended by design, it opens with wl-preproc's escape and closes
    with its `RUN_END` marker, with no block between, and the next run is run 2."""
    link = Simulated()
    session = _service_session(tmp_path, link=link)
    link.queue(Stop(by=Box("jake")))
    session.run(_levels_run(blocks=_plan("X")))
    session.run(_levels_run(blocks=_plan("X")))
    session.end_runs(Box("jake"))

    codes = session.card.codes
    assert _block_words(codes) == [
        ("run", 1), "run end", ("run", 2), ("start", 1), "end", "run end",
    ]
    first = next(i for i, word in _framed(codes) if word == RUN_START)
    assert codes[first : first + 7] == [
        RUN_START, RUN_ESCAPE, 0x0001, 0x0000, 0x8007, RUN_END_MARKER, RUN_END,
    ], "opened and closed with nothing between"
    assert [row["block_in_session"] for row in _trial_rows(session)] == [1, 1]


@_contract
def test_a_faulted_run_leaves_its_block_open_and_the_next_takes_the_next_number(
    tmp_path, monkeypatch
):
    """Review Focus 2, through wl-preproc: no BLOCK_END for the faulted block; the next
    run's first block is 2; assemble yields both."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def faults_second(*args, **kwargs):
        calls.append(None)
        if len(calls) == 2:
            raise RuntimeError("the display went away")
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", faults_second)
    session = _service_session(tmp_path)
    with pytest.raises(RuntimeError, match="the display went away"):
        session.run(_levels_run(blocks=_plan("X", each=3)))
    session.run(_levels_run(blocks=_plan("X")))
    session.end_runs(Box("jake"))

    # The faulted run opened in wl-preproc's terms and sent no `RUN_END` marker; the next
    # takes run number 2 (XC-205).
    assert _block_words(session.card.codes) == [
        ("run", 1), ("start", 1), ("run", 2), ("start", 2), "end", "run end",
    ]
    stream = [(i * 0.001, word) for i, word in enumerate(session.card.codes)]
    assembly = their_assemble(their_events.decode_stream(stream))
    assert [block.block_id for block in assembly.blocks] == [1, 2]
    assert assembly.blocks[0].end_s is None, "the faulted block never closed"
    assert assembly.blocks[1].end_s is not None
    assert [(run.run_number, run.task_type) for run in assembly.runs] == [(1, 0), (2, 0)]
    assert assembly.runs[0].end_s is None, "the faulted run never closed"
    assert assembly.runs[1].end_s is not None


def test_a_pause_inside_a_block_keeps_one_block(tmp_path):
    """Review Focus 3: paused after the second of three trials, then resumed; one block."""
    link = _Scripted(script={1: [Resume(by=Box("sam"))]}, step=10.0)
    session, wall = _walled(tmp_path, link, trials=3)
    link.wall = wall
    _scheduled_at_trial(link, session, 2, Pause(by=Box("jake")))

    session.run()

    assert PAUSE_CODE in session.card.codes and RESUME_CODE in session.card.codes
    assert _block_words(session.card.codes) == [("run", 1), ("start", 1), "end", "run end"]


@_contract
def test_a_sessions_blocks_and_trials_assemble_in_wl_preproc(tmp_path):
    """Spec §9, the path: fixation X, Y, X; a second task; fixation again, stopped after
    its first trial, mid-block. Every block assembles with its block_in_session and an
    end, the stopped one closed by BLOCK_END; every trial lies inside one block, the one
    its line names; and every line's ten numbers are spec §3's."""
    link = Simulated()
    session = _service_session(tmp_path, link=link)
    _scheduled_at_trial(link, session, 8, Stop(by=Box("jake")))
    session.run(_levels_run(blocks=_plan("X", "Y", "X")))
    session.run(_other_run(tmp_path, _plan("C", each=1)))
    session.run(_levels_run(blocks=_plan("X", "Y")))
    session.end_runs(Box("jake"))

    stream = [(i * 0.001, word) for i, word in enumerate(session.card.codes)]
    events = their_events.decode_stream(stream)
    assembly = their_assemble(events)
    assert assembly.errors == []
    assert [block.block_id for block in assembly.blocks] == [1, 2, 3, 4, 5]
    assert all(block.end_s is not None for block in assembly.blocks)
    assert len(assembly.trials) == 8
    # **Each run in wl-preproc's terms** (XC-205): one `RUN_START` payload per run,
    # `(run_in_session, 0)`, and one assembled run each, closed by its `RUN_END` marker --
    # the stopped one too, since a stop is an end by design -- holding its own blocks.
    run_start = their_events.Escape.RUN_START
    assert [
        event.words
        for event in events
        if isinstance(event, their_events.PayloadEvent) and event.escape is run_start
    ] == [(1, 0), (2, 0), (3, 0)]
    assert [(run.run_number, run.task_type) for run in assembly.runs] == [(1, 0), (2, 0), (3, 0)]
    assert all(run.end_s is not None for run in assembly.runs)
    assert [
        [b.block_id for b in assembly.blocks if run.start_s < b.start_s <= b.end_s < run.end_s]
        for run in assembly.runs
    ] == [[1, 2, 3], [4], [5]]
    # Joined as wl-preproc joins them: a trial's id is the stream's `TRIAL_NUMBER`, and
    # a line's key is its `trial_number` (the session-levels final review, M8).
    lines = {line["trial_number"]: line for line in _trial_rows(session)}
    assert sorted(lines) == sorted(trial.trial_id for trial in assembly.trials)
    for trial in assembly.trials:
        inside = [b for b in assembly.blocks if b.start_s <= trial.start_s <= b.end_s]
        assert len(inside) == 1, trial
        assert inside[0].block_id == lines[trial.trial_id]["block_in_session"], trial
        run = [r for r in assembly.runs if r.start_s <= trial.start_s <= r.end_s]
        assert len(run) == 1, trial
        assert run[0].run_number == lines[trial.trial_id]["run_in_session"], trial
    # **Every line, worked out by hand** (spec §3), in `POSITION_FIELDS`' order: the
    # stopped run's one trial is the first of its block X.
    assert [tuple(lines[n][k] for k in POSITION_FIELDS) for n in sorted(lines)] == [
        # fixation, its first run: blocks X, Y, X, the session's 1-3.
        (1, 1, 1, 1, 1, 1, 1, 1, 1, 1),
        (2, 2, 2, 2, 1, 1, 1, 1, 1, 1),
        (3, 3, 3, 1, 2, 2, 2, 1, 1, 1),
        (4, 4, 4, 2, 2, 2, 2, 1, 1, 1),
        (5, 5, 5, 1, 3, 3, 3, 1, 1, 1),
        (6, 6, 6, 2, 3, 3, 3, 1, 1, 1),
        # one_state, the session's second task: block C, the session's 4th.
        (7, 1, 1, 1, 4, 1, 1, 2, 1, 2),
        # fixation, its second run, stopped after its first trial: block X, the
        # session's 5th and its own 4th.
        (8, 7, 1, 1, 5, 4, 1, 3, 2, 1),
    ]


# --- the strip's four levels on the feed (session-levels spec §5) -------------------


def test_the_performance_counts_the_session_the_task_the_run_and_the_block(tmp_path):
    """Spec §5: read at a boundary during a run (from `observe`), then between runs."""
    session = _service_session(tmp_path)
    seen = []
    session.observe = lambda condition, values, result: seen.append(session.performance)
    session.run(_levels_run(blocks=_plan("X", "Y")))
    session.run(_levels_run(blocks=_plan("X")))

    # The first run's fourth trial, the second of block Y: a boundary where the run's
    # count and the block's differ, and the open block's type is not the plan's first
    # (the session-levels final review, I2). Spec §9's four tallies at a boundary.
    in_y = seen[3]
    assert sum(in_y.run.outcomes.values()) + in_y.run.hangs == 4
    assert sum(in_y.block.outcomes.values()) + in_y.block.hangs == 2
    assert in_y.block_in_session == 2
    assert in_y.block_type == "Y"

    during = seen[-1]  # the second run's last trial
    assert during.task_name == "fixation_detection"
    assert (during.runs_of_task, during.run_in_session, during.block_in_session) == (2, 2, 3)
    assert during.block_type == "X"
    assert sum(during.session.outcomes.values()) + during.session.hangs == 6
    assert sum(during.task.outcomes.values()) + during.task.hangs == 6
    assert sum(during.run.outcomes.values()) + during.run.hangs == 2
    assert sum(during.block.outcomes.values()) + during.block.hangs == 2

    between = session.performance
    assert (between.task, between.run, between.block, between.task_name) == (None, None, None, None)
    assert sum(between.session.outcomes.values()) + between.session.hangs == 6


def test_the_frames_a_session_publishes_carry_its_performance(tmp_path):
    """The path, not the piece: what `Telemetry.of` puts on the wire is the session's own
    reading, at the boundary after a run's last trial and between runs. A second task's
    run counts in the session and not in the first task's line."""
    session = _service_session(tmp_path)
    seen = []
    session.observe = lambda condition, values, result: seen.append(session.performance)
    session.run(_levels_run(blocks=_plan("X", "Y")))
    session.run(_other_run(tmp_path, _plan("C", each=1)))

    running = [f for f in session.link.published if f.phase == "running"]
    assert running[-1].performance == seen[-1]
    last = running[-1].performance
    assert (last.task_name, last.runs_of_task, last.run_in_session) == ("one_state", 1, 2)
    assert (last.block_in_session, last.block_type) == (3, "C")
    assert sum(last.task.outcomes.values()) + last.task.hangs == 1
    assert sum(last.session.outcomes.values()) + last.session.hangs == 5

    session.publish()
    between = session.link.published[-1]
    assert between.phase == "between_runs"
    assert between.performance == session.performance
    assert between.performance.run is None


# --- a stranded session resumed from its record (XC-026 Task 3) ---------------


def _stage_bounded(session: Session, name: str, value: float) -> None:
    """Set a welfare-bounded value as a console does: queued on the link, drained at
    the run's first boundary and applied at the next."""
    session.link.queue(SetParameter(name=name, value=value, by=Box("jake")))


def _resumed(tmp_path, first: Session, **spec) -> Session:
    """A second `wlx taskd` session over `first`'s folder, resumed from its record. The
    record is read before anything writes to the folder (`last_written_at`)."""
    from wl_xcon import resume

    restoration = resume.read(first.directory, first.welfare.left_cage_wall_at)
    again = Session(
        _spec(tmp_path, task="", trials=0, values={}, **spec),
        card=Card(),
        pump=Pump(),
        link=Simulated(),
        service=True,
    )
    # The second process starts a minute after the first's last frame, so a departure
    # taken afresh at the resume would differ from the one restored.
    later = first.now() + 60.0
    again.wall_clock = lambda: WALL_NOW + later + again.now()
    again.resume(restoration, by=Box("jake"), how="test")
    return again


def test_a_resumed_session_carries_its_numbers_clock_fluid_and_reward_size(tmp_path):
    from wl_xcon import resume

    first = _service_session(tmp_path, link=Simulated(), already_delivered_today=40.0)
    _stage_bounded(first, "reward_correct", 0.2)
    first.run(_levels_run(blocks=_plan("X", each=3)))
    config_before = (first.directory / "config.json").read_bytes()
    restoration = resume.read(first.directory, first.welfare.left_cage_wall_at)

    again = _resumed(tmp_path, first, already_delivered_today=40.0)
    assert again.spec.bounds.value("reward_correct") == 0.2
    assert first.welfare.session_total() > 0
    assert again.welfare.session_total() == pytest.approx(first.welfare.session_total())
    assert again.welfare.total_today() == pytest.approx(first.welfare.total_today())
    assert again.welfare.last_delivery_wall_at == first.welfare.last_delivery_wall_at
    assert again._sequence == restoration.sequence
    assert again.welfare.out_of_cage_seconds(again.wall_now()) > 60.0, (
        "the clock runs from the first process's departure, not from the resume"
    )
    again.run(_levels_run(blocks=_plan("Y", each=2)))

    numbers = [row["trial_number"] for row in _trial_rows(again)]
    assert numbers == list(range(1, len(numbers) + 1)), "one file, its numbers continuing"
    assert len(numbers) > 3
    assert _runs(again)[-1]["run"] == 1
    assert again.welfare.left_cage_wall_at == first.welfare.left_cage_wall_at
    assert first.welfare.session_total() > 0, "the first process paid something"
    assert again.welfare.session_total() >= first.welfare.session_total()
    assert again.resumed_at is not None and again.opened_wall_at == again.resumed_at
    assert again.phase == "between_runs"
    assert (again.directory / "config.json").read_bytes() == config_before
    notes = (again.directory / "welfare_notes.jsonl").read_text().splitlines()
    kinds = [json.loads(line)["kind"] for line in notes]
    assert kinds.count("departure") == 1 and kinds.count("session resumed") == 1
    assert kinds.count("session opened") == 1, "a resume is not a second open"


def test_a_resume_strobes_session_resumed_once_before_the_next_runs_start(tmp_path):
    first = _service_session(tmp_path)
    first.run(_levels_run(blocks=_plan("X", each=2)))
    again = _resumed(tmp_path, first)
    again.run(_levels_run(blocks=_plan("Y", each=1)))

    assert again.card.codes.count(4137) == 1
    assert again.card.codes.index(4137) < again.card.codes.index(4135)


def test_a_resumed_head_fixed_session_is_fixed_at_the_resume_and_may_run(tmp_path):
    first = _service_session(tmp_path)
    first.run(_levels_run(blocks=_plan("X", each=2)))
    again = _resumed(tmp_path, first)

    assert again.card.codes.count(4128) == 1
    assert again.welfare.fixed_wall_at == again.resumed_at
    again.run(_levels_run(blocks=_plan("Y", each=1)))
    assert again.stop_kind == "completed"


def test_a_resumed_chaired_session_strobes_no_head_fixed_and_has_no_chair_time(tmp_path):
    first = _service_session(tmp_path, deployment=Deployment.RIG_CHAIRED)
    run = _levels_run(blocks=_plan("X", each=2))
    run.task = str(_sessions.head_free_task(tmp_path / "task"))
    first.run(run)
    again = _resumed(tmp_path, first, deployment=Deployment.RIG_CHAIRED)

    assert 4128 not in again.card.codes
    assert again.welfare.chair_seconds(again.wall_now()) is None


def test_resume_refuses_an_opened_session_and_a_non_service_one(tmp_path):
    from wl_xcon import resume

    first = _service_session(tmp_path)
    first.run(_levels_run(blocks=_plan("X", each=2)))
    restoration = resume.read(first.directory, first.welfare.left_cage_wall_at)
    with pytest.raises(RuntimeError, match="opened or resumed once"):
        first.resume(restoration, by=Box("jake"), how="test")
    terminal = _session(_spec(tmp_path))
    with pytest.raises(RuntimeError, match="only a wlx taskd session"):
        terminal.resume(restoration, by=Box("jake"), how="test")


def test_the_session_resumed_row_names_the_person_and_the_records_last_write(tmp_path):
    from wl_xcon.record import _local

    first = _service_session(tmp_path)
    first.run(_levels_run(blocks=_plan("X", each=2)))
    written = max(path.stat().st_mtime for path in first.directory.iterdir())
    again = _resumed(tmp_path, first)

    rows = [
        json.loads(line)
        for line in (again.directory / "welfare_notes.jsonl").read_text().splitlines()
    ]
    (row,) = [r for r in rows if r["kind"] == "session resumed"]
    assert row["by"] == {"kind": "box", "name": "jake"} and row["how"] == "test"
    assert _local(written) in row["reason"]


# --- the code each controls and parameter-change row strobed (XC-321 ask 1) -----------------


class _MarkOnWaitTwo(_Scripted):
    """A paused wait that carries an operator's mark signal on its second call."""

    def idle(self, timeout: float) -> int:
        super().idle(timeout)
        return 9 if len(self.waits) == 2 else 0


def _framework_codes(session: Session) -> list[int]:
    """What the card received of the codes a controls row can name, in the order it did."""
    named = {PAUSE_CODE, RESUME_CODE, MARK_CODE, REWARD_CODE}
    return [code for code in session.card.codes if code in named]


def test_each_controls_and_change_row_records_the_code_the_card_received_for_it(tmp_path):
    """XC-321 ask 1 (wl-preproc's ask, the PI's approval 2026-10-18): a session that pauses,
    marks, gives a manual reward while paused, resumes, applies a staged change, schedules a stop
    and is ended, writes on each row the number its act strobed -- the card's own record of what
    it received is the oracle -- and `null` on the rows that strobed nothing."""
    link = _MarkOnWaitTwo(
        script={
            1: [
                ManualReward(by=Box("jake")),
                SetParameter(name="fix_hold", value=0.5, by=Box("jake")),
                ScheduleStop("trials", 2, by=Box("jake")),
            ],
            3: [
                Mark(mark=9, note="restless", by=Box("jake"), pressed_at=None, received_at=None),
                Resume(by=Box("sam")),
            ],
        },
        step=10.0,
    )
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=8)
    link.wall = wall

    session.run()

    rows = _controls_rows(session)
    assert [row["kind"] for row in rows] == [
        "pause", "reward", "schedule", "mark", "note", "resume", "scheduled_stop",
    ]
    assert all("event_code" in row for row in rows), "the key is on every row"
    coded = [(row["kind"], row["event_code"]) for row in rows if row["event_code"] is not None]
    assert [code for _, code in coded] == _framework_codes(session), (
        "each row's number is the one the card received for it, in order"
    )
    assert {kind for kind, _ in coded} == {"pause", "mark", "reward", "resume"}
    for kind, code in coded:
        assert code == {"pause": PAUSE_CODE, "mark": MARK_CODE, "reward": REWARD_CODE,
                        "resume": RESUME_CODE}[kind]
    for row in rows:
        if row["kind"] in ("note", "schedule", "scheduled_stop", "cancel", "stop"):
            assert row["event_code"] is None, row["kind"]
    changes = _changes_so_far(session)
    assert [row["event_code"] for row in changes] == [4130] * len(changes) != []
    assert session.card.codes.count(4130) == len(changes)


def test_a_stop_row_and_an_unstrobed_end_row_read_null(tmp_path):
    link = Simulated()
    session = _service_session(tmp_path, link=link, deployment=Deployment.RIG_CHAIRED)
    link.queue(Stop(by=Box("jake")))
    run = _run_spec(trials=3)
    run.task = str(_sessions.head_free_task(tmp_path / "task"))
    session.run(run)
    session.end_runs(Box("jake"))

    rows = {row["kind"]: row for row in _controls_rows(session)}
    assert rows["stop"]["event_code"] is None
    assert rows["end"]["event_code"] is None, "a chaired session releases no head"
    assert 4129 not in session.card.codes


def test_ending_the_runs_records_the_head_released_code_it_strobed(tmp_path):
    session = _service_session(tmp_path)

    session.end_runs(Box("jake"))

    (end,) = _controls_rows(session)
    assert (end["kind"], end["event_code"]) == ("end", 4129)
    assert session.card.codes[-1] == 4129


def test_an_allocation_without_pause_writes_null_on_the_pause_row_and_warns_as_before(tmp_path):
    from dataclasses import replace

    link = _Scripted(script={2: [Resume(by=Box("sam"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=2)
    link.wall = wall
    session.allocation = replace(
        session.allocation,
        task_events={
            code: name for code, name in session.allocation.task_events.items() if name != "PAUSE"
        },
    )

    session.run()

    pause, resume = _controls_rows(session)
    assert (pause["kind"], pause["event_code"]) == ("pause", None)
    assert (resume["kind"], resume["event_code"]) == ("resume", RESUME_CODE)
    warned = [c for c in session.controls if c[0] == "warning"]
    assert len(warned) == 1 and "no PAUSE event code" in warned[0][3]


def test_a_mark_the_allocation_cannot_code_writes_null_beside_strobed_false(tmp_path):
    from dataclasses import replace

    link = _MarkOnWaitTwo(script={3: [Resume(by=Box("jake"))]})
    link.queue(Pause(by=Box("jake")))
    session, wall = _walled(tmp_path, link, trials=1)
    link.wall = wall
    session.allocation = replace(
        session.allocation,
        task_events={
            code: name
            for code, name in session.allocation.task_events.items()
            if name != "OPERATOR_MARK"
        },
    )
    session._mark_code = session._code("OPERATOR_MARK")

    session.run()

    (stamp,) = [row for row in _controls_rows(session) if row["kind"] == "mark"]
    assert (stamp["strobed"], stamp["event_code"]) == (False, None)


def test_an_allocation_without_param_changed_raises_before_any_value_or_row(tmp_path):
    """XC-321 ask 1: `_apply_staged` looks the code up before its loop, so an allocation
    without `PARAM_CHANGED` raises before the first value is applied or its row written. It
    used to apply the value and write the row, then raise at the strobe -- an orphan row."""
    from dataclasses import replace

    session = _session(_spec(tmp_path, trials=4))
    session.allocation = replace(
        session.allocation,
        task_events={
            code: name
            for code, name in session.allocation.task_events.items()
            if name != "PARAM_CHANGED"
        },
    )
    session.set("fix_hold", 0.5, by=Box("console"))
    before = dict(session.spec.values)

    with pytest.raises(KeyError, match="PARAM_CHANGED"):
        session.run()

    assert not (session.directory / "parameter_changes.jsonl").exists()
    assert session.spec.values == {**EVERY_STARTS, **before}, "no value was applied"


def test_a_card_that_faults_on_param_changed_leaves_no_row_naming_it(tmp_path):
    """A change is strobed before its row is written, so a card that fails on the strobe leaves
    no `parameter_changes.jsonl` row claiming a code that never went out (XC-321 ask 1)."""

    class _Faulty(Card):
        def emit(self, code: int) -> None:
            if code == 4130:
                raise RuntimeError("card fault")
            super().emit(code)

    session = _session(_spec(tmp_path, trials=4))
    # Replaced after construction, so this card bypasses the word log (`Session._words` keeps
    # the wrapped one): this test is about `parameter_changes.jsonl`, not the log (lab-time
    # plan, Call 7).
    session.card = _Faulty()
    session.set("fix_hold", 0.5, by=Box("console"))

    with pytest.raises(RuntimeError, match="card fault"):
        session.run()

    assert _changes_so_far(session) == []


# --- A run plays the plan it names (engine build C2b) -----------------------------------------

#: Two block types of `fixation_detection`'s one condition each, near then far.
_TWO = ('[Block("near", [Condition("near", {"target_x": 5.0}, target=2)]), '
        'Block("far", [Condition("far", {"target_x": 12.0}, target=2)])]')


def _planned(tmp_path, plans: str, *, plan: str, link=None, **spec) -> Session:
    path = _sessions.planned_task(tmp_path, plans)
    return _session(_spec(tmp_path, task=str(path), plan=plan, trials=400, **spec), link=link)


def test_a_run_plays_the_plan_it_names_and_its_rows_record_it(tmp_path):
    """Engine spec §13.1 (the PI, 2026-10-07: "the operator chooses at run start among the plans it
    declares"): the run plays the named plan's blocks in its order; its start row names the plan,
    whose blocks its task's content hash holds, and records no trial count of its own; its end row
    says how each block ended."""
    session = _planned(tmp_path, f'{{"short": Plan({_TWO}), "other": Plan({_TWO}[::-1])}}',
                       plan="short")

    session.run()

    start, end = _runs(session)
    assert (start["plan"], start["trials"], start["blocks"]) == ("short", None, ["near", "far"])
    assert session.blocks_run == ["near", "far"]
    assert session.stopped_because == "every block is finished"
    assert [(e["block"], e["ended"], e["by"]) for e in end["block_ends"]] == [
        ("near", "rule", None), ("far", "rule", None)]
    assert {row["block"] for row in _trial_rows(session)} == {"near", "far"}


def test_a_condition_setting_a_polar_position_plays_it_and_its_rows_record_it_polar_first(
        tmp_path):
    """The PI, 2026-10-20, "Both, polar first", through a plan: a condition may set a setting that
    holds a whole position to one of its `Polar` choices (since true visual angle merged); its
    trials play it, and each row records it as its eccentricity and direction with its (x, y)
    beside them."""
    from wl_xcon.geometry import polar_deg

    path = _sessions.polar_task(tmp_path)
    path.write_text(path.read_text() + (
        "\nfrom wl_xcon.task import Block, Condition, Plan\n"
        "TASK = _polar_dataclasses.replace(TASK, plans={'places': Plan([Block('b', [\n"
        "    Condition('right', {'target_pos': Polar(8.0, 0.0)}, target=2),\n"
        "    Condition('oblique', {'target_pos': Polar(8.0, 45.0)}, target=2)])])})\n"))
    session = _session(_spec(tmp_path, task=str(path), plan="places", trials=400))

    session.run()

    x, y = polar_deg(8.0, 45.0)
    assert {row["condition"]: row["params"]["target_pos"] for row in _trial_rows(session)} == {
        "right": {"eccentricity": 8.0, "direction": 0.0, "x": 8.0, "y": 0.0},
        "oblique": {"eccentricity": 8.0, "direction": 45.0, "x": x, "y": y}}
    assert session.stopped_because == "every block is finished"


def test_a_plain_run_records_no_plan_and_its_trial_count(tmp_path):
    session = _session(_spec(tmp_path, trials=3))

    session.run()

    start, end = _runs(session)
    assert (start["plan"], start["plan_form"], start["trials"], start["blocks"]) == (
        None, None, 3, None)
    assert end["block_ends"] == [{"block": "session", "ended": "rule", "by": None,
                                  "after_trial": 2, "block_in_session": 1, "position": 0,
                                  "passed_at": None, "varied": {}, "planned": None,
                                  "counts": {"session": {"trials": 3, "overridden": 0,
                                                         "eased": 0}}}]
    assert end["end_reason"] == "plan_done"


def test_a_cyclic_plan_runs_until_its_time_limit_and_ends_as_designed_not_as_the_welfare_stop(
        tmp_path, monkeypatch):
    """The PI, 2026-10-19, "Yes, in the plan": the run ends at the first pause between trials after
    its time; neither it nor a block's limit is a welfare limit, so its stop is `completed`, never
    `limit`, the out-of-cage welfare stop's kind. What the open block still owed is recorded as not
    run, "time ran out"."""
    _scripted_trials(monkeypatch, [Outcome.CORRECT] * 400, frames=240)
    session = _planned(tmp_path, f'{{"loop": Plan({_TWO}, order=Cyclic(), time_limit_s=31.0)}}',
                       plan="loop")

    session.run()

    (_, end) = _runs(session)
    assert session.stop_kind == "completed"
    assert session.stopped_because == "the plan's time limit is reached: 31 s of trials"
    assert session.blocks_run[:4] == ["near", "far", "near", "far"]
    assert end["block_ends"][-1]["ended"] == "run_time" and end["end_reason"] == "plan_time"
    owed = [s for s in end["shortfalls"] if s["because"] in ("time", "run_time")]
    assert all(s["block"] == session.blocks_run[-1] and s["because"] == "run_time" for s in owed)
    # Read between trials: each trial is 1 s and its 0.5 s ITI, so the 21st is the first boundary
    # at or past 31 s: the run overran by 0.5 s, less than the trial in flight.
    assert session._elapsed - session._run_from == 31.5


def test_a_blocks_time_limit_ends_it_between_trials_and_records_what_it_owed_as_not_run(tmp_path):
    """The PI, 2026-10-19, "Finish trial, then end": the trial in flight finishes and pays if
    earned; the block ends at the next pause between trials; trials it still owed are recorded as
    not run, "time ran out"; a fixed plan then plays its next block."""
    session = _planned(tmp_path, (
        '{"timed": Plan([Block("long", [Condition("near", {"target_x": 5.0}, target=500)], '
        'time_limit_s=10.0), Block("far", [Condition("far", {"target_x": 12.0}, target=2)])])}'),
        plan="timed")

    session.run()

    (_, end) = _runs(session)
    assert session.blocks_run == ["long", "far"]
    assert [e["ended"] for e in end["block_ends"]] == ["time", "rule"]
    (short,) = [s for s in end["shortfalls"] if s["because"] == "time"]
    assert (short["block"], short["condition"]) == ("long", "near") and short["trials"] > 0
    assert not short["possible_avoidance"]
    # Framed in the stream (Task 7's review, Minor 2): each block opens and closes, the one ended
    # by its time as well as the one ended by its rule.
    assert _block_words(session.card.codes) == [
        ("run", 1), ("start", 1), "end", ("start", 2), "end", "run end"]


def test_a_block_the_runs_time_ends_is_framed_in_the_stream_like_any_other(tmp_path, monkeypatch):
    """Task 7's review, Minor 2: a block ended by the run's time is closed by its `BLOCK_END`."""
    _scripted_trials(monkeypatch, [Outcome.CORRECT] * 400, frames=240)
    session = _planned(tmp_path, (
        '{"one": Plan([Block("a", [Condition("near", {"target_x": 5.0}, target=500)])], '
        'time_limit_s=7.0)}'), plan="one")

    session.run()

    assert _runs(session)[1]["block_ends"][-1]["ended"] == "run_time"
    assert _block_words(session.card.codes) == [("run", 1), ("start", 1), "end", "run end"]


def test_a_clear_that_finishes_a_block_does_not_stall_a_plan_that_can_still_draw(
        tmp_path, monkeypatch):
    """Task 7's review, Important 1: a one-block cyclic plan, its block cleared by a person after
    the first trial, goes on to its time limit; it is not "stalled" (the clear moves past a trial
    as an answer does)."""
    _scripted_trials(monkeypatch, [Outcome.CORRECT] * 400)
    link = _Drained({2: [Training(setting="clear", on=True, by=Box("jake")),
                         ClearOwed(condition="near", by=Box("jake"))]})
    session = _planned(tmp_path, (
        '{"loop": Plan([Block("a", [Condition("near", {"target_x": 5.0}, target=2)])], '
        'order=Cyclic(), time_limit_s=20.0)}'), plan="loop", link=link)

    session.run()

    assert _runs(session)[1]["end_reason"] == "plan_time"
    assert len(_trial_rows(session)) > 3


def test_time_paused_does_not_count_against_a_plans_time_limit(tmp_path):
    """The PI, 2026-10-19, "Pauses don't count": the clock runs only while trials run, so a pause
    longer than the limit leaves the run its minutes of work, and the welfare-listed paused loop
    (`Session._hold`) reads no time limit."""
    link = _Scripted(script={12: [Resume(by=Box("jake"))]}, step=5.0)
    path = _sessions.planned_task(tmp_path, f'{{"loop": Plan({_TWO}, order=Cyclic(), '
                                            f'time_limit_s=20.0)}}')
    session, wall = _walled(tmp_path, link, task=str(path), plan="loop", trials=400)
    link.wall = wall
    link.queue(Pause(by=Box("jake")))

    session.run()

    assert len(link.waits) == 12, "paused for 60 s of wall, three times the limit"
    assert session.stopped_because == "the plan's time limit is reached: 20 s of trials"
    assert len(_trial_rows(session)) > 0


def test_a_plan_that_can_draw_no_further_trial_ends_its_run_with_a_sentence(tmp_path):
    """The PI, 2026-10-19, "End run with a sentence": "The run ends cleanly, saying why in plain
    words; the session stays open so the operator can start another run at once. Recorded as the
    run's end, not a crash." A cyclic plan whose every block owes nothing would advance forever;
    the per-advance progress check ends it. Its passes are bounded (`_Scripted`, Ruling 10), so
    without the check the run faults rather than spinning the suite."""
    session = _planned(tmp_path, (
        '{"empty": Plan([Block("a", [Condition("x", {}, target=0)]), '
        'Block("b", [Condition("y", {}, target=0)])], order=Cyclic(), time_limit_s=60.0)}'),
        plan="empty", link=_Scripted())

    session.run()

    (_, end) = _runs(session)
    assert session.stop_kind == "completed"
    assert session.stopped_because == (
        "the plan can draw no further trial: since the run's last trial each of its blocks (a, b) "
        "ended before it drew one, so the run ends here")
    assert end["trials"] == 0 and session.blocks_run == ["a", "b"]
    assert [e["ended"] for e in end["block_ends"]] == ["rule", "run"]
    assert end["end_reason"] == "stalled"


def test_a_block_that_cannot_draw_and_does_not_end_ends_its_run_with_a_sentence(tmp_path):
    """The PI, 2026-10-19, "End run with a sentence": a block that can draw nothing and whose rule
    is not met -- here a criterion over no conditions, given in code past the load-time check that
    refuses it in a task (XC-381) -- ends the run saying why, where `next_trial` faulted it."""
    session = _session(_spec(tmp_path, trials=400,
                             blocks=[Block(name="empty", conditions=[], criterion=(0.8, 5))]))

    session.run()

    assert session.stop_kind == "completed"
    assert session.stopped_because == (
        "block empty has no condition left to draw and its end rule is not met, so the run ends "
        "here")
    assert [e["ended"] for e in _runs(session)[1]["block_ends"]] == ["run"]
    assert _runs(session)[1]["end_reason"] == "cannot_draw"


def test_a_training_progression_moves_up_falls_back_and_keeps_its_top_stage_in_a_run(
        tmp_path, monkeypatch):
    """The PI, 2026-10-19 ("Same, but top keeps going"), through a run: two right answers pass
    stage one; three wrong at stage two fall back to stage one, started fresh; two right pass it
    again; at the top the animal keeps working until the run's time limit."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []
    script = [Outcome.CORRECT] * 2 + [Outcome.WRONG_TARGET] * 3 + [Outcome.CORRECT] * 200

    def scripted(*args, **kwargs):
        calls.append(None)
        return dataclasses.replace(real(*args, **kwargs), outcome=script[len(calls) - 1])

    monkeypatch.setattr(taskd, "run_trial", scripted)
    session = _planned(tmp_path, (
        '{"train": Plan([Block("one", [Condition("near", {"target_x": 5.0}, target=1)], '
        'criterion=(1.0, 2)), Block("two", [Condition("far", {"target_x": 12.0}, target=1)], '
        'criterion=(1.0, 2))], order=ByCriterion(fall_back=(0.5, 3)), time_limit_s=40.0)}'),
        plan="train")

    session.run()

    (_, end) = _runs(session)
    assert session.blocks_run == ["one", "two", "one", "two"]
    assert [e["ended"] for e in end["block_ends"]] == ["rule", "fall_back", "rule", "run_time"]
    assert session.stopped_because == "the plan's time limit is reached: 40 s of trials"
    # The science review, I1: the top stage's rule was met after trial 8, and it worked on.
    assert end["block_ends"][-1]["passed_at"] == 8 and end["block_ends"][-1]["after_trial"] > 8
    # I2: each move to another block is said on the changes feed, with its numbers.
    assert [said for kind, _, _, said in session.controls if kind == "block"] == [
        "one → two: its rule met: 2 right in a row, every target used up",
        "two → one: fell back: 0 of its last 3 first answers right, under 50%",
        "one → two: its rule met: 2 right in a row, every target used up",
    ]


def _scripted_trials(monkeypatch, outcomes, frames: int | None = None) -> None:
    """Every trial `run_trial` runs ends with the next of `outcomes`, and lasts `frames` frames
    when given -- so a run's trial clock reads exactly frames at the frame period and the ITI."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, []

    def scripted(*args, **kwargs):
        calls.append(None)
        result = dataclasses.replace(real(*args, **kwargs), outcome=outcomes[len(calls) - 1])
        return result if frames is None else dataclasses.replace(result, frames=frames)

    monkeypatch.setattr(taskd, "run_trial", scripted)


def test_a_runs_time_limit_finishes_a_drummed_trial_first(tmp_path, monkeypatch):
    """The PI, 2026-10-19, "Finish the drum first", for a run's time limit: "Same as a block's
    limit: 'Training ends on a success.'" A drummed trial still coming back when the run's time is
    up comes back until it is right; the run ends at the boundary after it, its last line that
    drummed trial, right."""
    _scripted_trials(monkeypatch, [Outcome.WRONG_TARGET] * 30 + [Outcome.CORRECT] * 100)
    session = _planned(tmp_path, (
        '{"drill": Plan([Block("drill", [Condition("near", {"target_x": 5.0}, target=500)], '
        'drum=True)], time_limit_s=5.0)}'), plan="drill")

    session.run()

    rows = _trial_rows(session)
    assert len(rows) == 31, "thirty tries of one trial, the time up after the first ten"
    assert (rows[-1]["outcome"], rows[-1]["drummed"]) == ("correct", True)
    assert session.stopped_because == "the plan's time limit is reached: 5 s of trials"
    assert session._elapsed - session._run_from >= 15.0


def test_a_rule_met_as_the_runs_time_runs_out_closes_its_block_as_met(tmp_path, monkeypatch):
    """The science review, I3: a stage passed on the run's last trial is recorded as passed
    (`rule`), not as the run's time; a block the run's time ends unmet is the run's time's
    (`run_time`), apart from a block's own (`time`). Each trial lasts 1 s and its 0.5 s ITI, so
    the run's 7.4 s are up after the fifth -- the trial that meets the rule."""
    _scripted_trials(monkeypatch, [Outcome.WRONG_TARGET] * 2 + [Outcome.CORRECT] * 100,
                     frames=240)
    session = _planned(tmp_path, (
        '{"two": Plan([Block("a", [Condition("near", {"target_x": 5.0}, target=1)], '
        'criterion=(1.0, 3)), Block("b", [Condition("far", {"target_x": 12.0}, target=1)])], '
        'time_limit_s=7.4)}'), plan="two")

    session.run()

    (_, end) = _runs(session)
    assert len(_trial_rows(session)) == 5
    assert [(e["block"], e["ended"]) for e in end["block_ends"]] == [("a", "rule")]
    assert end["end_reason"] == "plan_time"


def test_each_block_end_names_its_block_in_the_stream_and_its_place_in_the_run(tmp_path):
    """The engineering review, I4: `block_ends` joins the stream's blocks by `block_in_session`,
    the number each block's `BLOCK_START` carried, null for a block that ran no trial and so was
    never opened in the stream; `position` is its place in the run's sequence."""
    session = _planned(tmp_path, (
        '{"three": Plan([Block("a", [Condition("x", {"target_x": 5.0}, target=2)]), '
        'Block("b", [Condition("y", {"target_x": 8.0}, target=0)]), '
        'Block("c", [Condition("z", {"target_x": 12.0}, target=2)])])}'), plan="three")

    session.run()

    (_, end) = _runs(session)
    assert [(e["block"], e["block_in_session"], e["position"]) for e in end["block_ends"]] == [
        ("a", 1, 0), ("b", None, 1), ("c", 2, 2)]
    opened = [word[1] for word in _block_words(session.card.codes)
              if isinstance(word, tuple) and word[0] == "start"]
    assert opened == [e["block_in_session"] for e in end["block_ends"]
                      if e["block_in_session"] is not None]
    assert {row["block"]: row["block_in_session"] for row in _trial_rows(session)} == {
        "a": 1, "c": 2}


def test_the_start_row_carries_the_plan_as_declared(tmp_path):
    """The science review, I4: the start row names the plan and writes it as declared, in the form
    the content hash reads it, so the record tells a balanced plan from a random one without the
    task file; `blocks` is the plan's block types as declared."""
    path = _sessions.planned_task(tmp_path, f'{{"mixed": Plan({_TWO}, order=Balanced(blocks=4))}}')
    session = _session(_spec(tmp_path, task=str(path), plan="mixed", trials=400))

    session.run()

    (start, _) = _runs(session)
    plan = _load_task(path).plans["mixed"]
    assert start["plan_form"] == json.loads(json.dumps(canonical(plan)))
    assert start["plan_form"]["fields"]["order"] == {"class": "Balanced",
                                                     "fields": {"blocks": 4}}
    assert start["blocks"] == ["near", "far"]


def test_a_time_limit_is_said_in_whole_minutes_and_seconds():
    """The engineering review, Minor 4: "1 minutes" and "3.33333 minutes" were said."""
    assert [_minutes(s) for s in (45, 60, 200, 3600)] == [
        "45 s", "1 minute", "3 minutes 20 s", "60 minutes"]


def test_a_run_naming_a_plan_its_task_lacks_is_refused_before_it_starts(tmp_path):
    """The backstop for a caller that took no pre-flight, as for a blocking finding."""
    session = _planned(tmp_path, f'{{"short": Plan({_TWO})}}', plan="long")

    with pytest.raises(SystemExit, match="the task declares no plan long; its plans are short"):
        session.run()

    assert not (session.directory / "runs.jsonl").exists()


# --- A person moves the run on a block, or back one (engine build C2b) ---------------------

#: Three block types of one condition each, every condition owed four trials.
_THREE = ('{"three": Plan([Block("a", [Condition("x", {"target_x": 5.0}, target=4)]), '
          'Block("b", [Condition("y", {"target_x": 8.0}, target=4)]), '
          'Block("c", [Condition("z", {"target_x": 12.0}, target=4)])])}')


def test_a_person_moves_a_run_on_a_block_and_back_one_and_each_is_recorded_with_who(tmp_path):
    """The PI, 2026-10-19, "'Next' and 'back one'": "Both directions by hand, each recorded with
    who". *Next* leaves `a` after its first trial; *back one*, after two trials of `b`, plays `a`
    again, started fresh; the stream closes each block as it is left, and the controls and the end
    row say who."""
    link = _Drained({2: [NextBlock(by=Box("kim"))], 4: [BackBlock(by=Box("kim"))]})
    session = _planned(tmp_path, _THREE, plan="three", link=link)

    session.run()

    (_, end) = _runs(session)
    assert session.blocks_run == ["a", "b", "a", "b", "c"]
    kim = {"kind": "box", "name": "kim"}
    assert [(e["block"], e["ended"], e["by"]) for e in end["block_ends"]] == [
        ("a", "next", kim), ("b", "back", kim), ("a", "rule", None), ("b", "rule", None),
        ("c", "rule", None)]
    moves = [(row["kind"], row["block"], row["to"], row["event_code"], row["by"])
             for row in _controls_rows(session) if row["kind"] in ("next_block", "back_block")]
    # The engineering review, C1: a move's row names no code -- every block that ends on its own
    # strobes `BLOCK_END` with no row, so wl-preproc could not time the n-th row naming 3 by the
    # n-th 3 -- and it is timed by its own instant; the stream still closes each block left. Each
    # row says who moved it (the final review, T9).
    assert moves == [("next_block", "a", "b", None, kim), ("back_block", "b", "a", None, kim)]
    rows = _trial_rows(session)
    assert [row["block"] for row in rows[:4]] == ["a", "b", "b", "a"]
    assert sum(row["block"] == "a" for row in rows) == 5, "one before next, four once back"
    assert _block_words(session.card.codes) == [
        ("run", 1), ("start", 1), "end", ("start", 2), "end", ("start", 3), "end", ("start", 4),
        "end", ("start", 5), "end", "run end"]


def test_a_move_back_before_a_blocks_first_trial_does_not_end_its_run_as_stalled(tmp_path):
    """The engineering review, I1 (its fuzz's seed 167): a fixed plan whose first block owes
    nothing and whose second owes three; a person moves back one before the second's first trial,
    the first ends on its rule again, and the second plays its three -- where the run ended with
    "the plan can draw no further trial", false for the second."""
    link = _Drained({2: [BackBlock(by=Box("kim"))]})
    # A seed whose simulated animal answers each of `b`'s three, so none is owed and shown again
    # (since XC-456 the simulated eye's, whose seed 1 breaks fixation in its second and does not
    # engage in its third).
    session = _planned(tmp_path, (
        '{"two": Plan([Block("a", [Condition("x", {"target_x": 5.0}, target=0)]), '
        'Block("b", [Condition("y", {"target_x": 12.0}, target=3)])])}'), plan="two", link=link,
        seed=4)

    session.run()

    (_, end) = _runs(session)
    assert session.blocks_run == ["a", "b", "a", "b"]
    assert [e["ended"] for e in end["block_ends"]] == ["rule", "back", "rule", "rule"]
    assert len(_trial_rows(session)) == 3 and end["end_reason"] == "plan_done"
    # A block left before it ran a trial was never opened in the stream, so the move closes
    # nothing: an unconditional `BLOCK_END` would be unpaired, against wl-preproc's framing (the
    # final review, T9). Only `b`'s second time, which ran its three trials, is framed.
    assert _block_words(session.card.codes) == [("run", 1), ("start", 1), "end", "run end"]


def test_a_move_into_a_timed_block_starts_its_time_afresh(tmp_path, monkeypatch):
    """The engine C2b plan's Task 9 (the final review, T9): a person's move starts the block moved
    to on its own time, as an advance does. Each trial lasts 1.5 s on the trial clock; `a` runs
    three before *next*, 4.5 s, and `b`'s 4 s limit, counted from the move, ends it after its own
    three -- counted from the run's start it would be over before `b`'s first."""
    _scripted_trials(monkeypatch, [Outcome.CORRECT] * 400, frames=240)
    link = _Drained({4: [NextBlock(by=Box("kim"))]})
    session = _planned(tmp_path, (
        '{"two": Plan([Block("a", [Condition("x", {"target_x": 5.0}, target=500)]), '
        'Block("b", [Condition("y", {"target_x": 12.0}, target=500)], time_limit_s=4.0)])}'),
        plan="two", link=link)

    session.run()

    (_, end) = _runs(session)
    assert [row["block"] for row in _trial_rows(session)] == ["a"] * 3 + ["b"] * 3
    assert [(e["block"], e["ended"]) for e in end["block_ends"]] == [("a", "next"), ("b", "time")]


def test_a_move_that_drops_a_drummed_trial_says_so_in_its_row(tmp_path, monkeypatch):
    """The science review, M5: a person's move acts at once, dropping a drummed trial waiting to
    come back (the engineering call; Appendix B), and its row says which."""
    _scripted_trials(monkeypatch, [Outcome.WRONG_TARGET] + [Outcome.CORRECT] * 50)
    link = _Drained({2: [NextBlock(by=Box("kim"))]})
    session = _planned(tmp_path, (
        '{"drill": Plan([Block("a", [Condition("x", {"target_x": 5.0}, target=4)], drum=True), '
        'Block("b", [Condition("y", {"target_x": 12.0}, target=2)])])}'), plan="drill", link=link)

    session.run()

    (row,) = [row for row in _controls_rows(session) if row["kind"] == "next_block"]
    assert (row["block"], row["to"], row["dropped"]) == ("a", "b", "x")
    (said,) = [said for kind, _, _, said in session.controls if kind == "next_block"]
    assert said == "next block: from block a to block b; the drummed trial of x waiting was dropped"


def test_a_move_with_no_block_to_go_to_is_refused_with_its_sentence_and_changes_nothing(tmp_path):
    """A plain run is one block; a plan's first block has none before it."""
    plain = _session(_spec(tmp_path / "plain", trials=3), link=_Drained(
        {1: [NextBlock(by=Box("kim"))]}))
    planned = _planned(tmp_path / "planned", _THREE, plan="three", link=_Drained(
        {1: [BackBlock(by=Box("kim"))]}))

    plain.run()
    planned.run()

    assert [why for _, _, why in plain.refusals] == [
        "a plain run is one block, so there is no block to move to; a run of one of the task's "
        "plans moves between its blocks"]
    assert [why for _, _, why in planned.refusals] == [
        "block 'a' is the first of the run's blocks, so there is no block before it"]
    assert planned.blocks_run == ["a", "b", "c"]


def test_a_move_sent_while_paused_is_applied_at_once(tmp_path):
    """As a clear or a drumming switch is: `_hold` drains it into `Session._command`, beside the
    pause, outside its welfare-listed parts, so the run resumes in the block moved to."""
    link = _Scripted(script={1: [NextBlock(by=Box("kim"))], 2: [Resume(by=Box("kim"))]})
    path = _sessions.planned_task(tmp_path, _THREE)
    session, _ = _walled(tmp_path, link, task=str(path), plan="three", trials=400)
    link.queue(Pause(by=Box("kim")))

    session.run()

    kinds = [row["kind"] for row in _controls_rows(session)]
    assert kinds[:3] == ["pause", "next_block", "resume"]
    assert _trial_rows(session)[0]["block"] == "b"
    assert session.blocks_run == ["a", "b", "c"]


# --- Schema 23: verdicts keyed to the page's command id, and the change in force --------------


def _searched(tmp_path, script: dict, trials: int = 8, **values) -> tuple[Session, "_Drained"]:
    """`visual_search` run on simulators for `trials` trials, nobody looking (each trial a missed
    acquisition), `script[n]` drained at the `n`th boundary (`_Drained`), its values
    `_sessions.SEARCH_VALUES` under `values`, its looks the first of each choice."""
    from wl_xcon.run import Scripted

    task = _load_task(Path("tasks/visual_search.py"))
    looks = {p.name: p.choices[0] for p in task.params
             if p.name in ("target_appearance", "distractor_appearance")}
    link = _Drained(script)
    session = _session(_spec(tmp_path, trials=trials, task="tasks/visual_search.py",
                             values={**_sessions.SEARCH_VALUES, **looks, **values}), link=link)
    session.world = lambda trial, values, index: Scripted({})
    session.run()
    return session, link


def _frames(link) -> list:
    """The running frames `link` was published, in order."""
    return [frame for frame in link.published if isinstance(frame, Telemetry)]


def _staged_rows(link, name: str) -> list:
    """Each staged row of `name` on the frames `link` was published, each once, in order."""
    found: list = []
    for frame in _frames(link):
        found += [row for row in frame.staged if row.name == name and row not in found]
    return found


def test_a_verdict_names_the_command_it_answers(tmp_path):
    """Schema 23 (the console interface design's goal 4: every outcome on the box that asked): a
    change staged names the command id its page made (`Staged.cid`), a hand-back's too; a refusal
    names it and carries the value refused (`Refused.cid`, `Refused.value`); a change sent with no
    id names none. Over the wire as made."""
    from wl_xcon.link import HandBack, decode, encode

    jake = Box("jake")
    _, link = _searched(tmp_path, {
        2: [SetParameter(name="set_size", value=6.0, by=jake, cid="box-1")],
        3: [SetParameter(name="set_size", value=13.0, by=jake, cid="box-2")],
        4: [HandBack(name="set_size", by=jake, cid="box-3")],
        5: [SetParameter(name="fix_hold", value=0.35, by=jake)],
    })

    assert [(row.kind, row.now, row.cid) for row in _staged_rows(link, "set_size")] == [
        ("set", 6.0, "box-1"), ("hand_back", 6, "box-3")]
    assert [(row.now, row.cid) for row in _staged_rows(link, "fix_hold")] == [(0.35, None)]
    (refused,) = [row for row in _frames(link)[-1].refusals if row.name == "set_size"]
    assert (refused.cid, refused.value, refused.by) == ("box-2", 13.0, jake)
    assert "past-limit: 'set_size' at 13 objects is above its 12" in refused.why
    for frame in _frames(link):
        assert decode(encode(frame)) == frame


def test_a_staged_change_carries_its_warnings(tmp_path):
    """Schema 23: a raised set size that crowds the ring's windows is staged with its warning
    (`Staged.warnings`), the same `code: detail` the changes feed says and `warnings.jsonl`
    accepts; a change that warns of nothing is staged with none."""
    jake = Box("jake")
    session, link = _searched(tmp_path, {
        2: [SetParameter(name="set_size", value=12.0, by=jake, cid="box-1")],
        4: [SetParameter(name="fix_hold", value=0.35, by=jake, cid="box-2")],
    }, object_window=1.6, array_eccentricity=6.0, set_size=4)

    (crowding,) = _staged_rows(link, "set_size")
    (warning,) = crowding.warnings
    assert warning.startswith("crowded-array: array 'search' can put 12 objects ('set_size') on "
                              "a 6° ring ('array_eccentricity')"), warning
    (accepted,) = [row for row in _warned(session) if row["code"] == "crowded-array"]
    assert warning == f"crowded-array: {accepted['detail']}"
    assert warning in [said for kind, _, _, said in session.controls if kind == "warning"]
    (plain,) = _staged_rows(link, "fix_hold")
    assert (plain.cid, plain.warnings) == ("box-2", ())


def test_a_row_says_the_trial_its_value_took_effect(tmp_path):
    """Schema 23 (the design's goal 4, "in force from trial N"): once a staged change applies, its
    setting's row says the trial it took effect at and who made it (`ParamRow.applied`), the trial
    the changes feed says it is from, and the warnings it carried (`ParamRow.warned`); before it
    applies, none. A ceiling's row too."""
    from wl_xcon.link import Applied

    jake = Box("jake")
    session, link = _searched(tmp_path, {
        2: [SetParameter(name="set_size", value=12.0, by=jake, cid="box-1"),
            SetParameter(name="reward_correct", value=0.2, by=jake)],
    }, object_window=1.6, array_eccentricity=6.0, set_size=4)

    frames = _frames(link)
    rows = [{row.name: row for row in frame.params} for frame in frames]
    staged_at = next(at for at, frame in enumerate(frames) if frame.staged)
    assert rows[staged_at]["set_size"].applied is None
    (fed,) = [said for kind, _, _, said in session.controls
              if kind == "set" and said.startswith("set_size")]
    trial = int(re.search(r"from trial (\d+)", fed).group(1))
    applied = rows[staged_at + 1]["set_size"]
    assert applied.applied == Applied(trial=trial, by="jake (box, unverified)")
    assert applied.value == 12 and frames[staged_at + 1].trial_index == trial
    (warning,) = frames[staged_at].staged[0].warnings
    assert applied.warned == (warning,)
    assert rows[staged_at + 1]["reward_correct"].applied == Applied(trial, "jake (box, unverified)")
    assert rows[staged_at + 1]["reward_correct"].warned == ()
    assert rows[staged_at + 1]["fix_hold"].applied is None


def test_a_whole_setting_refuses_a_fraction_with_a_sentence(tmp_path):
    """Review Focus 5 (the design's goal 6, the PI: "for necessary whole numbers ... there should
    not be a decimal option"): `set_size` given 4.5 -- a paste, a hand-made POST -- is refused by
    the rig with a sentence, its command id and the value refused named, nothing staged; so is
    `target_index` at 0.5. A whole number sent as a float, 6.0, is staged; a fraction of a setting
    that is not whole, `fix_hold` at 0.35, too. Made where `_impossible` judges a change, never in
    `Session.set`, which stages 4.5 asked directly."""
    jake = Box("jake")
    session, link = _searched(tmp_path, {
        2: [SetParameter(name="set_size", value=4.5, by=jake, cid="box-1")],
        3: [SetParameter(name="target_index", value=0.5, by=jake, cid="box-2")],
        4: [SetParameter(name="set_size", value=6.0, by=jake, cid="box-3"),
            SetParameter(name="fix_hold", value=0.35, by=jake, cid="box-4")],
    })

    refusals = {row.cid: row for row in _frames(link)[-1].refusals}
    assert refusals["box-1"].why == (
        "'set_size' at 4.5 is refused, and the previous value stands: set_size is a whole number "
        "of objects, and 4.5 is not one")
    assert (refusals["box-1"].name, refusals["box-1"].value) == ("set_size", 4.5)
    assert refusals["box-2"].why.endswith("target_index is a whole number of index, and 0.5 is "
                                          "not one")
    assert [row.now for row in _staged_rows(link, "set_size")] == [6.0]
    assert [row.cid for row in _staged_rows(link, "fix_hold")] == ["box-4"]
    assert not _staged_rows(link, "target_index")
    assert {r["name"] for r in _parameter_changes(session)} >= {"set_size", "fix_hold"}
    assert 4.5 not in [r["now"] for r in _parameter_changes(session) if r["name"] == "set_size"]

    direct = _session(_spec(tmp_path / "direct", trials=3, task="tasks/visual_search.py",
                            values=dict(_sessions.SEARCH_VALUES)))
    direct.open()
    direct.set("set_size", 4.5, by=jake)
    assert [row[2] for row in direct.staged] == [4.5]


# --- the setting drawings' description (the setting drawings plan's Task 6) ----------------------


def test_a_running_session_publishes_its_drawings(tmp_path, monkeypatch):
    """The description of the run's task, with the session's viewports, allocation and geometry
    (`drawings.describe`), is made once, at the first frame after the run starts -- between trials,
    never inside one -- and rides that frame and every one after it (Task 5's verdict, *every
    frame*), across the wire as made."""
    from _rig import RIG
    from wl_xcon import drawings, taskd
    from wl_xcon.link import decode, encode
    from wl_xcon.viewport import viewports

    shown = viewports(RIG, DIRECT)
    original, calls, inside = drawings.describe, [], []

    def counted(*args, **kwargs):
        assert not inside, "the description was made inside a trial"
        calls.append(args)
        return original(*args, **kwargs)

    def trial(*args, **kwargs):
        inside.append(True)
        try:
            return run_trial(*args, **kwargs)
        finally:
            inside.pop()

    run_trial = taskd.run_trial
    monkeypatch.setattr(drawings, "describe", counted)
    monkeypatch.setattr(taskd, "run_trial", trial)
    link = Simulated()
    session = _session(_spec(tmp_path, trials=3, viewports=shown), link)

    session.run()

    expected = original(_load_task(Path("tasks/fixation_detection.py")), shown,
                        allocation=session.allocation, geometry=DIRECT)
    assert len(calls) == 1
    assert calls[0][1] == shown
    frames = [frame for frame in link.published if isinstance(frame, Telemetry)]
    assert len(frames) >= 4
    assert all(frame.drawings is not None and frame.drawings["key"] == expected["key"]
               for frame in frames)
    assert session.drawings == expected
    assert decode(encode(frames[0])).drawings == expected


def test_a_describe_that_raises_leaves_drawings_none_and_says_so_once(tmp_path, monkeypatch):
    """A description that cannot be made leaves every frame without one (`None`, the page then
    drawing nothing) and the run going on, and says why once on the changes feed, a `warning`
    naming the error -- once for the task, not once a run nor once a frame."""
    from wl_xcon import drawings

    def broken(*args, **kwargs):
        raise ValueError("no place for the fixation dot")

    monkeypatch.setattr(drawings, "describe", broken)
    link = Simulated()
    session = _service_session(tmp_path, link)

    session.run(_run_spec(trials=2))
    session.run(_run_spec(trials=2, seed=3))

    assert session.run_index == 1
    assert session.drawings is None
    frames = [frame for frame in link.published if isinstance(frame, Telemetry)]
    assert frames and all(frame.drawings is None for frame in frames)
    said = [said for kind, by, _, said in session.controls
            if kind == "warning" and "no place for the fixation dot" in said]
    assert len(said) == 1
    assert "ValueError" in said[0] and "drawing" in said[0]
    assert [row.said for row in frames[-1].controls if row.kind == "warning"
            and "no place for the fixation dot" in row.said] == said
