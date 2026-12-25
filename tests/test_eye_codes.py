"""The eye-calibration codes (the eye-calibration codes design, 2026-12-08): what the trial loop
strobes so wl-xpreproc can fit each session's gaze map from the stream, read as wl-xpreproc reads it.

wl-xpreproc's consumer is `wl_xsavefile/schema/eye.py`, `EyeCalibration.make` (its main `f2cec1a`):
one pass over the decoded stream, a window opened at `FIXATION_ACQUIRED` with the last role-0
`TARGET_POSITION` before it, closed at `FIXATION_END`. That pass runs inside a DataJoint `make`, so
`_their_windows` transcribes it; the decode is theirs (`decode_stream`, through the `wl-preproc`
checkout, whose codec's escapes, task events, roles and DVA encoding are those of `f2cec1a`).
"""

from __future__ import annotations

import dataclasses
import os
import sys
from pathlib import Path

import pytest

import json

from wl_xcon import check, codes, encode
from wl_xcon.actor import Box
from wl_xcon.bounds import Ceiling
from wl_xcon.cli import _load_task
from wl_xcon.eyecodes import SETTLE_S, fixation, fixation_holds
from wl_xcon.dio import Simulated as Card
from wl_xcon.geometry import polar_deg
from wl_xcon.link import SetParameter, Simulated, Stop
from wl_xcon.run import Scripted, run_trial
from wl_xcon.task import (
    FIXATION_SETTLE,
    REMEMBERED,
    After,
    Disc,
    Entered,
    Exited,
    Hold,
    Mark,
    On,
    Outcome,
    Param,
    Polar,
    Show,
    State,
    Stimulus,
    Task,
    Trial,
    Update,
    Window,
)
from wl_xcon.taskd import RunSpec, Session
from wl_xcon.welfare import Simulated as Pump

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _sessions  # noqa: E402

_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
try:
    from wl_xsavefile.contracts import events as their_events
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(
            f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc}). Its decoder is the "
            f"only check that the eye-calibration codes are the ones its calibration reads"
        ) from exc
    their_events = None

_contract = pytest.mark.skipif(their_events is None, reason="wl-preproc checkout not beside this repo")

ACQUIRED, END = codes.FIXATION_ACQUIRED, codes.FIXATION_END
PERIOD = 0.01
FIX = Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3))
CENTER = tuple(encode.words_for_target(encode.FIXATION_POINT, 0.0, 0.0))


class Stamped:
    """Marks and rewards with the frame they left on: 0 before the first frame (the start state's
    entry), else the frame `each_frame` last named."""

    def __init__(self) -> None:
        self.frame = 0
        self.log: list = []

    def tick(self, frame: int) -> None:
        self.frame = frame

    def mark(self, code: int) -> None:
        self.log.append((self.frame, code))

    def reward(self, ref: str) -> None:
        self.log.append((self.frame, "reward"))


def _trial(hold_seconds: float = 0.1, *, exits: bool = True, extra=()) -> Trial:
    hold = [On(Hold("fix", hold_seconds), Outcome.CORRECT, do=[Mark(4110)])]
    if exits:
        hold.append(On(Exited("fix"), Outcome.FIXATION_BREAK, do=[Mark(4101)]))
    return Trial(
        start="await_fix",
        windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on="fix")],
        states=[
            State("await_fix", enter=[Show(FIX), Mark(4096)],
                  go=[On(Entered("fix"), "hold_fix"), On(After(1.0), Outcome.NO_FIXATION)]),
            State("hold_fix", go=[*hold, *extra, On(After(1.0), Outcome.NO_FIXATION)]),
        ],
    )


def _ran(trial: Trial, inside, *, codes_on: bool = True, values: dict | None = None
         ) -> tuple[Outcome | None, list]:
    stamped = Stamped()
    result = run_trial(trial, Scripted({}, inside={f: "fix" for f in inside}), PERIOD,
                       values=values, effects=stamped, each_frame=stamped.tick,
                       fixation_codes=codes_on)
    return result.outcome, stamped.log


def _eye(log: list) -> list:
    """The eye-calibration codes of a log, `TARGET_POSITION`'s five words as one entry."""
    out, index = [], 0
    while index < len(log):
        frame, code = log[index]
        if code == encode.TARGET_POSITION:
            out.append((frame, tuple(c for _, c in log[index:index + 5])))
            index += 5
            continue
        if code in (ACQUIRED, END):
            out.append((frame, code))
        index += 1
    return out


# --- the loop's frames ------------------------------------------------------------------------


def test_acquired_once_the_hold_has_settled_and_end_as_it_completes_before_the_edges_marks():
    """Gaze inside from frame 3: `Entered` takes the edge on 3, the hold counts from 4 (entering a
    state clears every hold), has run `SETTLE_S` (5 frames) on 8, and its 0.1 s on 13."""
    assert SETTLE_S == 0.05
    outcome, log = _ran(_trial(), range(3, 40))

    assert outcome is Outcome.CORRECT
    assert _eye(log) == [(0, CENTER), (8, ACQUIRED), (13, END)]
    # The point's place before the task's own mark of it; the end before the completing edge's.
    assert log[5] == (0, 4096)
    assert log[-2:] == [(13, END), (13, 4110)]


def test_a_break_after_acquiring_sends_no_end():
    outcome, log = _ran(_trial(), range(3, 10))

    assert outcome is Outcome.FIXATION_BREAK
    assert _eye(log) == [(0, CENTER), (8, ACQUIRED)]


def test_a_hold_that_lapses_is_acquired_again_once_it_settles_again():
    """No `Exited` edge, so the hold restarts at 11 after gaze is out on 10: 256 again on 15, and
    257 on 20. wl-xpreproc's window opens at the later 256."""
    outcome, log = _ran(_trial(exits=False), [*range(3, 10), *range(11, 60)])

    assert outcome is Outcome.CORRECT
    assert _eye(log) == [(0, CENTER), (8, ACQUIRED), (15, ACQUIRED), (20, END)]


def test_a_hold_no_longer_than_the_settle_gives_no_window():
    outcome, log = _ran(_trial(hold_seconds=SETTLE_S), range(3, 40))

    assert outcome is Outcome.CORRECT
    assert _eye(log) == [(0, CENTER)]


def test_a_hold_one_frame_past_the_settle_gives_a_window_of_one_frame():
    outcome, log = _ran(_trial(hold_seconds=0.06), range(3, 40))

    assert outcome is Outcome.CORRECT
    assert _eye(log) == [(0, CENTER), (8, ACQUIRED), (9, END)]


def test_nothing_is_strobed_unless_the_loop_is_asked():
    """`run_trial`'s default: a census, which strobes nothing, and every test of the loop."""
    outcome, log = _ran(_trial(), range(3, 40), codes_on=False)

    assert outcome is Outcome.CORRECT
    assert _eye(log) == []


def test_a_hold_on_another_window_is_no_fixation():
    """A target hold is not framed as a fixation: their calibration would pair the target's gaze
    with the fixation point's place."""
    target = Stimulus("target", at=(10.0, 0.0))
    trial = Trial(
        start="await_fix",
        windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on="fix"),
                 Window("target", at=(10.0, 0.0), radius=2.0, on="target")],
        states=[
            State("await_fix", enter=[Show(FIX)],
                  go=[On(Entered("fix"), "target_on"), On(After(1.0), Outcome.NO_FIXATION)]),
            State("target_on", enter=[Show(target)],
                  go=[On(Hold("target", 0.1), Outcome.CORRECT), On(After(1.0), Outcome.NO_RESPONSE)]),
        ],
    )
    stamped = Stamped()
    world = Scripted({}, inside={f: "target" for f in range(5, 40)} | {3: "fix", 4: "fix"})
    result = run_trial(trial, world, PERIOD, effects=stamped, each_frame=stamped.tick,
                       fixation_codes=True)

    assert result.outcome is Outcome.CORRECT
    assert _eye(stamped.log) == [(0, CENTER)]


# --- the settle, a console setting --------------------------------------------------------------


@pytest.mark.parametrize("settle, acquired", [(0.08, 11), (0.0, 4), (0.03, 6)])
def test_the_settle_is_read_at_the_trials_values(settle, acquired):
    """The PI's rule of 2026-11-07: the settle is a setting, `task.FIXATION_SETTLE`, read at the
    trial's values. The hold counts from frame 4, so it has run `settle` on the frame named."""
    outcome, log = _ran(_trial(), range(3, 40), values={FIXATION_SETTLE: settle})

    assert outcome is Outcome.CORRECT
    assert _eye(log) == [(0, CENTER), (acquired, ACQUIRED), (13, END)]


def test_a_settle_as_long_as_the_hold_gives_no_window():
    outcome, log = _ran(_trial(), range(3, 40), values={FIXATION_SETTLE: 0.1})

    assert outcome is Outcome.CORRECT
    assert _eye(log) == [(0, CENTER)]


def test_the_settle_is_a_console_setting_on_every_task_that_fixates():
    """Every task with a fixation window carries it, after its own settings, starting at
    `SETTLE_S` and labeled an engineering default; a task without one does not; and no task may
    declare it (`check`'s `reserved-setting`)."""
    task = _load_task(Path("tasks/fixation_detection.py"))
    settle = {param.name: param for param in task.params}[FIXATION_SETTLE]
    assert (settle.unit, settle.low, settle.high, settle.start, settle.live) == (
        "s", 0.0, None, SETTLE_S, True)
    assert "engineering default" in settle.help and settle.label
    assert FIXATION_SETTLE not in {param.name for param in task.trial.params}

    looks = Trial(start="wait", states=[State("wait", go=[On(After(0.1), Outcome.CORRECT)])])
    assert FIXATION_SETTLE not in {param.name for param in Task({"t": looks}, "t").params}

    declared = Task({"t": dataclasses.replace(
        _trial(), params=[Param(FIXATION_SETTLE, unit="s", low=0.0, start=0.1)])}, "t")
    found = [f for f in check._every_tasks_faults(declared) if f.code == "reserved-setting"]
    assert len(found) == 1 and "FIXATION_ACQUIRED" in found[0].detail and found[0].blocking
    assert {param.name: param for param in declared.params}[FIXATION_SETTLE].start == 0.1, (
        "its own declaration stands, and is refused")


def test_the_settle_is_set_live_and_recorded_as_set(tmp_path):
    """A console's change of it, as of any timing: recorded as a change, carried by every trial
    row, and run -- at 0.3 s, `fixation_detection`'s whole `fix_hold`, no hold is ever acquired."""
    session = _sessions.session(tmp_path)
    session.spec.task, session.spec.values, session.spec.trials = (
        "tasks/fixation_detection.py", {}, 12)
    session.wall_clock = lambda: _sessions.WALL + session.now()
    session.left_cage(at=_sessions.WALL)
    session.set(FIXATION_SETTLE, 0.3, by=Box("console"))
    session.run()

    words = list(session.card.codes)
    assert words.count(4097) >= 5, "holds completed"
    assert words.count(ACQUIRED) == words.count(END) == 0
    start = json.loads((session.directory / "runs.jsonl").read_text().splitlines()[0])
    assert start["resolved"][FIXATION_SETTLE] == SETTLE_S, "the run starts at the start"
    rows = [json.loads(line) for line in
            (session.directory / "trials.jsonl").read_text().splitlines()]
    assert rows and all(row["params"][FIXATION_SETTLE] == 0.3 for row in rows)
    changes = (session.directory / "parameter_changes.jsonl").read_text()
    assert FIXATION_SETTLE in changes


def test_a_hold_on_a_tighter_window_around_the_point_is_framed():
    """The eye-codes review's Minor 2: acquired on a large window, held on a tight one, both scoring
    the point. Gaze is inside both from frame 3, so the hold counts from 4 as before."""
    trial = Trial(
        start="await_fix",
        windows=[Window("fixbig", at=(0.0, 0.0), radius=4.0, on="fix"),
                 Window("fix", at=(0.0, 0.0), radius=2.0, on="fix")],
        states=[
            State("await_fix", enter=[Show(FIX)],
                  go=[On(Entered("fixbig"), "hold_fix"), On(After(1.0), Outcome.NO_FIXATION)]),
            State("hold_fix", go=[On(Hold("fix", 0.1), Outcome.CORRECT),
                                  On(After(1.0), Outcome.NO_FIXATION)]),
        ],
    )
    class Both(Scripted):
        """Gaze inside both windows from frame 3 (a script names one window a frame)."""

        def in_window(self, window: str, frame: int, eye: str = "both") -> bool:
            return frame >= 3

    stamped = Stamped()
    result = run_trial(trial, Both({}), PERIOD, effects=stamped, each_frame=stamped.tick,
                       fixation_codes=True)

    assert fixation(trial).window == "fixbig"
    assert fixation_holds(trial, fixation(trial)) == {"await_fix": None,
                                                      "hold_fix": trial.states[1].go[0].guard}
    assert result.outcome is Outcome.CORRECT
    assert _eye(stamped.log) == [(0, CENTER), (8, ACQUIRED), (13, END)]


# --- a settle that swallows the hold: a warning ------------------------------------------------


def _swallowed(values: dict) -> list:
    task = _load_task(Path("tasks/fixation_detection.py"))
    return [f for f in check.laid_out(task, values) if f.code == check.SETTLE_SWALLOWS_HOLD]


@pytest.mark.parametrize("values, said", [
    ({FIXATION_SETTLE: 0.3}, "0.3 s ('fix_hold')"),
    ({FIXATION_SETTLE: 0.5}, "0.3 s ('fix_hold')"),
    ({FIXATION_SETTLE: 0.25, "fix_hold": 0.2}, "0.2 s ('fix_hold')"),
    ({FIXATION_SETTLE: (0.01, 0.3)}, "0.3 s ('fix_hold')"),
])
def test_a_settle_not_shorter_than_the_fixation_hold_is_a_warning_in_plain_words(values, said):
    (finding,) = _swallowed(values)
    assert not finding.blocking and finding.accepted_in, "a warning in every kind, never a refusal"
    assert said in finding.detail
    assert "no fixation is marked for the eye's calibration" in finding.detail
    assert "set the settle shorter than the hold" in finding.detail
    assert finding.subjects == (f"setting {FIXATION_SETTLE!r}",)
    assert check.SETTLE_SWALLOWS_HOLD in check.LAYOUT


@pytest.mark.parametrize("values", [{}, {FIXATION_SETTLE: 0.29}, {"fix_hold": 0.06}])
def test_a_settle_below_the_fixation_hold_warns_of_nothing(values):
    assert _swallowed(values) == []


class _Trainer(Simulated):
    """A trainer at the console who makes `changes` in turn, one every two drains, then stops."""

    def __init__(self, changes: list) -> None:
        super().__init__()
        self.changes, self.drains = changes, 0

    def drain(self) -> list:
        self.drains += 1
        sent, due = divmod(self.drains - 1, 2)
        if due == 0 and sent < len(self.changes):
            self.queue(SetParameter(*self.changes[sent], Box("jake")))
        if self.drains == 2 * (len(self.changes) + 1):
            self.queue(Stop(by=Box("jake")))
        return super().drain()


def test_a_live_settle_that_swallows_the_hold_is_warned_once_and_not_once_it_is_shorter(tmp_path):
    """On the session's warnings list as the change makes it so (`warnings.jsonl`, `how` `set`) and
    on the console's feed, once; set back below the hold, the layout at the values the run ends on
    holds no such warning. Each value applies: a warning, never a refusal."""
    built = _sessions.session(tmp_path)
    trainer = _Trainer([(FIXATION_SETTLE, 0.3), (FIXATION_SETTLE, 0.05)])
    session = Session(dataclasses.replace(built.spec, trials=40), card=Card(), pump=Pump(),
                      link=trainer)
    session.wall_clock = lambda: _sessions.WALL + session.now()
    session.left_cage(at=_sessions.WALL)

    session.run()

    assert session.refusals == []
    rows = [json.loads(line) for line in
            (session.directory / "warnings.jsonl").read_text().splitlines()]
    rows = [row for row in rows if row["code"] == check.SETTLE_SWALLOWS_HOLD]
    assert len(rows) == 1 and rows[0]["how"] == "set", rows
    fed = [said for kind, _, _, said in session.controls
           if kind == "warning" and said.startswith(check.SETTLE_SWALLOWS_HOLD)]
    assert fed == [f"{check.SETTLE_SWALLOWS_HOLD}: {rows[0]['detail']}"]
    params = [json.loads(line)["params"][FIXATION_SETTLE] for line in
              (session.directory / "trials.jsonl").read_text().splitlines()]
    assert {0.3, 0.05} <= set(params) and params[-1] == 0.05
    assert [f for f in session._layouts(dict(session.spec.values), set(session._edited), {}, {})
            if f.code == check.SETTLE_SWALLOWS_HOLD] == []


def test_which_window_is_the_fixation():
    assert fixation(_trial()) == ("fix", "fix")
    remembered = Trial(
        start="a", windows=[Window("m", at=(5.0, 0.0), radius=2.0, on=REMEMBERED)],
        states=[State("a", go=[On(Hold("m", 0.2), Outcome.CORRECT), On(After(1.0), Outcome.ABORT)])],
    )
    assert fixation(remembered) is None
    timed = Trial(start="a", states=[State("a", go=[On(After(0.1), Outcome.CORRECT)])])
    assert fixation(timed) is None


def test_a_polar_point_is_placed_where_the_rig_draws_it():
    """The PI, 2026-10-19: every position forward-calculated at its own location, polar first. The
    words carry `polar_deg`'s per-axis degrees, never a mean pixels per degree."""
    point = Stimulus("fix", at=Polar(8.0, 45.0), looks=Disc(size=0.3))
    trial = Trial(
        start="a", windows=[Window("fix", at=Polar(8.0, 45.0), radius=2.0, on="fix")],
        states=[State("a", enter=[Show(point)],
                      go=[On(Hold("fix", 0.1), Outcome.CORRECT), On(After(1.0), Outcome.ABORT)])],
    )
    _, log = _ran(trial, range(1, 40))

    x, y = polar_deg(8.0, 45.0)
    assert abs(x - 5.6569) > 0.01, "per-axis degrees, not 8 cos 45"
    assert _eye(log)[0] == (0, tuple(encode.words_for_target(0, x, y)))


def test_a_point_that_moves_is_placed_again_and_one_that_only_changes_its_look_is_not():
    moved = Update("fix", at=(5.0, 0.0))
    dimmed = Update("fix", looks=Disc(size=0.5))
    trial = Trial(
        start="await_fix", windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on="fix")],
        states=[
            State("await_fix", enter=[Show(FIX)],
                  go=[On(Entered("fix"), "moved", do=[dimmed]), On(After(1.0), Outcome.NO_FIXATION)]),
            State("moved", go=[On(After(0.02), "held", do=[moved])]),
            State("held", go=[On(After(0.02), Outcome.CORRECT)]),
        ],
    )
    _, log = _ran(trial, range(3, 40))

    assert _eye(log) == [(0, CENTER), (5, tuple(encode.words_for_target(0, 5.0, 0.0)))]


# --- the framing, against theirs -------------------------------------------------------------


@_contract
def test_the_mirrored_values_are_theirs():
    assert (codes.FIXATION_ACQUIRED, codes.FIXATION_END) == (
        their_events.TaskEvent.FIXATION_ACQUIRED, their_events.TaskEvent.FIXATION_END)
    assert encode.TARGET_POSITION == their_events.Escape.TARGET_POSITION
    assert encode.FIXATION_POINT == their_events.TargetRole.FIXATION_POINT
    assert (encode.DVA_SCALE, encode.DVA_OFFSET) == (their_events.DVA_SCALE, their_events.DVA_OFFSET)
    assert their_events.PAYLOAD_WORD_COUNTS[their_events.Escape.TARGET_POSITION] == 3


@_contract
@pytest.mark.parametrize(("x", "y"), [
    (0.0, 0.0), (10.0, 5.0), (-7.25, 3.125), (0.005, -0.015), (327.67, -327.68), (-19.1, 31.5),
])
def test_a_target_position_is_framed_exactly_as_theirs(x, y):
    theirs = their_events.encode_payload(
        their_events.Escape.TARGET_POSITION,
        [0, their_events.encode_dva(x), their_events.encode_dva(y)])
    assert encode.words_for_target(0, x, y) == list(theirs)


@pytest.mark.parametrize("bad", [327.675, -327.685, 400.0, float("inf"), float("nan")])
def test_a_place_a_word_cannot_hold_is_refused_never_clamped(bad):
    with pytest.raises(ValueError, match="refused rather than clamped"):
        encode.words_for_target(0, bad, 0.0)
    with pytest.raises(ValueError, match="refused rather than clamped"):
        encode.words_for_target(0, 0.0, bad)


# --- the path: a session on the simulated card, read as wl-xpreproc reads it -----------------


def _their_windows(words: list[int]) -> list[tuple[int, int, tuple[float, float]]]:
    """`EyeCalibration.make`'s stream pass (wl-xpreproc `f2cec1a`, `schema/eye.py`), on wl-preproc's
    own decode of `words`, times being word indexes: each window's 256 and 257 and the role-0
    target it was paired with. A decode error fails the test rather than being skipped."""
    events = their_events.decode_stream([(float(i), w) for i, w in enumerate(words)])
    assert not [e for e in events if isinstance(e, their_events.DecodeError)]
    windows, current = [], {}
    open_start = open_target = None
    for event in events:
        if isinstance(event, their_events.PayloadEvent):
            if event.escape is their_events.Escape.TARGET_POSITION:
                role, x, y = event.words
                current[role] = (their_events.decode_dva(x), their_events.decode_dva(y))
            continue
        if event.code == their_events.TaskEvent.FIXATION_ACQUIRED:
            open_start = event.time_s
            open_target = current.get(their_events.TargetRole.FIXATION_POINT)
        elif event.code == their_events.TaskEvent.FIXATION_END and open_start is not None:
            if open_target is not None:
                windows.append((int(open_start), int(event.time_s), open_target))
            open_start = open_target = None
    return windows


def _session(tmp_path: Path, task: str, values: dict, trials: int):
    session = _sessions.session(tmp_path)
    session.spec.task, session.spec.values, session.spec.trials = task, values, trials
    session.wall_clock = lambda: _sessions.WALL + session.now()
    session.left_cage(at=_sessions.WALL)
    session.run()
    return session


@_contract
def test_a_sessions_stream_gives_wl_xpreproc_one_window_for_each_completed_fixation(tmp_path):
    """`fixation_detection`, which strobes none of these itself, played by the simulated eye on
    the simulated card through `taskd`: every completed fixation hold is one window paired with the
    point at straight ahead, a break none, and each window lies inside its own trial."""
    session = _session(tmp_path, "tasks/fixation_detection.py", {}, 40)
    words = list(session.card.codes)
    windows = _their_windows(words)

    # The hold completes as `stim_on` is entered, which strobes TARGET_ON (4097) first thing.
    completed = [i for i, w in enumerate(words) if w == 4097]
    assert len(completed) >= 10, "enough completed holds to mean something"
    assert [end for _, end, _ in windows] == [i - 1 for i in completed]
    assert all(target == (0.0, 0.0) for *_, target in windows)
    breaks = sum(1 for w in words if w == codes._TRIAL_FIXATION_BREAK)
    assert breaks >= 1, "a break among them, which must send no window"
    assert words.count(END) == len(windows)
    # Each window inside one trial, read from their decode (a payload word may equal a marker).
    events = their_events.decode_stream([(float(i), w) for i, w in enumerate(words)])
    starts = [int(e.time_s) for e in events if getattr(e, "code", None) == codes.TRIAL_START]
    ends = [int(e.time_s) for e in events if getattr(e, "code", None) == codes.TRIAL_END]
    for start, end, _ in windows:
        opened = max(i for i in starts if i < start)
        assert not [i for i in ends if opened < i < end], (start, end)
        assert words[start] == ACQUIRED and words[end] == END


def _service_session(tmp_path: Path) -> Session:
    """A `wlx taskd` session, opened, between runs, on the simulated card, pump and eye."""
    built = _sessions.session(tmp_path)
    # The calibration pays from its own entry (the eye-calibration block's design §11).
    bounds = _sessions.bounds()
    bounds.ceilings["reward_calibration"] = Ceiling(value=0.075, maximum=0.40, unit="mL")
    made = Session(dataclasses.replace(built.spec, task="", trials=0, values={}, bounds=bounds),
                   card=Card(), pump=Pump(), link=Simulated(), service=True)
    made.wall_clock = lambda: _sessions.WALL + made.now()
    made.left_cage(at=_sessions.WALL)
    made.open(how="wlx taskd")
    return made


@_contract
def test_a_calibration_runs_targets_reach_wl_xpreproc_at_their_places(tmp_path):
    """`tasks/calibration.py` at three places, one run each, in one `wlx taskd` session: each
    window pairs with its own run's place, in degrees, through the stream alone."""
    session = _service_session(tmp_path)
    places = [(8.0, -5.0), (-10.0, 6.5), (0.0, 12.25)]
    for seed, (x, y) in enumerate(places, start=1):
        session.run(RunSpec(task="tasks/calibration.py", trials=6, seed=seed,
                            values={"target_x": x, "target_y": y, "cal_window": 4.0,
                                    "fix_acquisition": 4.0, "cal_hold": 0.3}))
    words = list(session.card.codes)
    windows = _their_windows(words)

    assert len(windows) == words.count(4106), "one window for each target held (its 4106)"
    seen = [target for *_, target in windows]
    assert set(seen) == set(places)
    # In run order: every window of a run before any of the next.
    order = [places.index(target) for target in seen]
    assert order == sorted(order)
