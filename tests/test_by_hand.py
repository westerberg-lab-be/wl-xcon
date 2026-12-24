"""**The calibration key** (the eye-calibration block's plan, Task 7; its design §3 and §11): a person
accepts the hold on the dot up now by a key, which travels the mark's fast path (`link.BY_HAND`), is
read in the frame it arrives **before the gaze signal's test** (`task.ByHand`, `run_trial`'s
`by_hand`), ends the trial `CORRECT` and pays from the calibration's own entry, `reward_calibration`.
One press pays once, and none counts for the next dot (Review Focus 1).

Every session here runs in the simulator."""

from __future__ import annotations

import dataclasses
import json
import types
from dataclasses import field
from pathlib import Path

import pytest

from _builds import built_on
from test_play_one_trial import SID, _session, _spec, clocks  # noqa: F401 -- `clocks` is a fixture
from wl_xcon import run, taskd
from wl_xcon.actor import Box
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.check import check
from wl_xcon.cli import _load_bounds, _load_task
from wl_xcon.codes import TRIAL_START
from wl_xcon.link import BY_HAND, MARK_LIMIT, Pause, Resume, SetParameter, Simulated
from wl_xcon.run import Recorded, run_trial
from wl_xcon.serve import MARK_ID_LIMIT
from wl_xcon.task import After, ByHand, Hide, On, Outcome, Show, State, Stimulus, Trial

JAKE = Box("jake")
CALIBRATION = "tasks/calibration.py"
DETECTION = "tasks/fixation_detection.py"
TASK = _load_task(Path(CALIBRATION))
#: Every setting at its start, the dot straight ahead.
VALUES = {**{param.name: param.start for param in TASK.params if param.start is not None},
          "target_x": 0.0, "target_y": 0.0}
PERIOD = 1 / 240
OPERATOR_MARK = 4133


@dataclasses.dataclass
class _Eye:
    """**A simulated eye and the person beside it**: the signal lost from `lost_from` on, gaze in
    the dot's window on the frames `inside`, and the signals in `sends[frame]` put on the link's
    mark socket as that frame is drawn (so the next frame reads them), those in `after` as the
    trial ends."""

    lost_from: "int | None" = None
    inside: frozenset = frozenset()
    sends: dict = field(default_factory=dict)
    after: tuple = ()
    link: object = None

    def in_window(self, window: str, frame: int, eye: str = "both") -> bool:
        return window == "cal" and frame in self.inside

    def happened(self, guard, state: str, frame: int) -> bool:
        return False

    def began(self, state: str, frame: int) -> None:
        return None

    def signal(self, frame: int) -> str:
        return "lost" if self.lost_from is not None and frame >= self.lost_from else "ok"

    def display(self, visible, frame: int) -> None:
        for signal in self.sends.get(frame, ()):
            self.link.signals.append(signal)

    def ended(self) -> None:
        self.link.signals.extend(self.after)


class _Keyed(Simulated):
    """**A mark socket and a console**: `signals`, read one a call as the socket is; `at[n]` sent
    before the `n`th drain and `held[n]` at the `n`th wait of a pause, a callable called."""

    def __init__(self, at=None, held=None) -> None:
        super().__init__()
        self.signals: list = []
        self.at, self.held = at or {}, held or {}
        self.drains = self.waits = 0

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

    def mark_signal(self) -> int:
        return self.signals.pop(0) if self.signals else 0

    def idle(self, timeout: float) -> int:
        self.waits += 1
        assert self.waits < 50, "nothing ends this pause"
        self._send(self.held.get(self.waits, ()))
        return self.mark_signal()


def _keyed_at(*frames):
    """`each_frame` and `by_hand` for `run_trial`: a press arrives on each of `frames`."""
    waiting = []

    def each_frame(frame: int) -> None:
        if frame in frames:
            waiting.append(frame)

    def by_hand(waits: bool) -> bool:
        if waiting:
            waiting.pop()
            return waits
        return False

    return each_frame, by_hand


def _bounds(correct: float = 0.15, calibration: "float | None" = 0.075) -> Bounds:
    ceilings = {"reward_correct": Ceiling(value=correct, maximum=0.40, unit="mL"),
                "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s")}
    if calibration is not None:
        ceilings["reward_calibration"] = Ceiling(value=calibration, maximum=0.40, unit="mL")
    return Bounds(subject="A", ceilings=ceilings,
                  minima={"daily_fluid": Floor(value=250.0, unit="mL")})


def _calibrating(root: Path, monkeypatch, link, worlds, *, trials: int, task=CALIBRATION,
                 values=None, bounds=None, **over):
    """A session of `trials` trials of `task`, each played on `worlds[index]` (the last again past
    the list), on `link`."""
    spec = _spec(root, task, trials=trials, bounds=bounds or _bounds(),
                 values={"target_x": 0.0, "target_y": 0.0} if values is None else values, **over)
    session = _session(root, monkeypatch, spec, link)
    for world in worlds:
        world.link = link
    session.world = lambda trial, shown, index: worlds[min(index, len(worlds) - 1)]
    return session


def _rows(root: Path, name: str, session_id: str = SID) -> list[dict]:
    path = root / "sessions" / session_id / "xcon" / name
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _presses(root: Path) -> list[tuple]:
    return [(row["how"], row["frame"], row["accepted"]) for row in _rows(root, "controls.jsonl")
            if row["kind"] == "by_hand"]


def _said(session) -> list[str]:
    return [said for kind, _, _, said in session._controls if kind == "by_hand"]


# --- the trial ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("lost_from", "inside", "state"), [
    (1, (), "await_fix"),
    (11, range(1, 11), "hold"),
    (None, (), "await_fix"),
    (None, range(1, 200), "hold"),
], ids=["lost", "lost in the hold", "ok", "ok in the hold"])
def test_the_key_ends_the_trial_correct_and_pays_while_the_signal_is_lost(lost_from, inside, state):
    """The design's §3: the key works when no eye is tracked. The signal lost from the first frame,
    the key on frame 30: `CORRECT` on frame 30, one `reward_calibration`, and no
    `CALIBRATION_TARGET_HELD` (4106), since nothing was held. The same in `hold`, the window entered
    and the signal lost after, its 0.6 s hold not yet run; and with the signal ok."""
    each_frame, by_hand = _keyed_at(30)
    effects = Recorded()

    result = run_trial(TASK.trial, _Eye(lost_from, frozenset(inside)), PERIOD, values=VALUES,
                       effects=effects, each_frame=each_frame, by_hand=by_hand)

    assert (result.outcome, result.frames) == (Outcome.CORRECT, 30)
    assert result.visited[-1] == state
    assert [entry for entry in effects.log if entry[0] == "reward"] == [
        ("reward", "reward_calibration")]
    assert ("mark", 4106) not in effects.log and ("mark", 4110) in effects.log


def test_without_the_key_a_lost_signal_ends_at_two_seconds():
    """`lost_for`, this task's tracker-loss tolerance (§13: 2 s, time to press the key): lost from
    the first frame, `TRACKER_LOST` on the first frame past 2.0 s, 481 at 240 Hz, nothing paid; and
    as a console setting, at 1.0 s, on frame 241."""
    for lost_for, ends in ((2.0, 481), (1.0, 241)):
        effects = Recorded()
        result = run_trial(TASK.trial, _Eye(lost_from=1), PERIOD,
                           values={**VALUES, "lost_for": lost_for}, effects=effects,
                           by_hand=lambda waits: False)
        assert (result.outcome, result.frames) == (Outcome.TRACKER_LOST, ends)
        assert ("reward", "reward_calibration") not in effects.log


def test_a_press_in_a_state_that_does_not_wait_never_carries_into_one_that_does(tmp_path, clocks):
    """The Task 7 review's I1, its probe: a `blank` state with nothing shown, then a `dot` state
    that waits on the key. A press on frame 2, with nothing on the screen, is taken there and pays
    nothing -- the session's own `_stamp`, `_by_hand` and `_press_ended`, through `run_trial` --
    so the dot runs to its own end, `NO_FIXATION`, and the press is written as `not_waiting`. It
    ended the dot `CORRECT` on frame 11 until the loop asked the key in every state. A press in
    the dot's own frames still pays."""
    dot = Stimulus("dot", at=(0.0, 0.0))
    trial = Trial(start="blank", states=[
        State("blank", go=[On(After(0.1), "dot")]),
        State("dot", enter=[Show(dot)],
              go=[On(ByHand(), Outcome.CORRECT), On(After(1.0), Outcome.NO_FIXATION)])])
    assert [f for f in check(trial) if f.code == "by-hand-without-a-dot"] == []
    session = _calibrating(tmp_path, clocks, _Keyed(), [_Eye()], trials=1)

    def played(pressed_on: int):
        session._presses.clear()
        session._by_hand_open = True
        result = run_trial(trial, run.Quiet(), 0.01, values={}, effects=Recorded(),
                           each_frame=lambda frame: (session._stamp(BY_HAND, frame)
                                                     if frame == pressed_on else None),
                           by_hand=session._by_hand)
        session._press_ended()
        return result, [(frame, how) for frame, _, how in session._presses]

    blank, said = played(2)
    assert (blank.outcome, blank.visited) == (Outcome.NO_FIXATION, ("blank", "dot"))
    assert said == [(2, "not_waiting")]
    assert "does not take the key" in taskd.PRESS_SAID["not_waiting"]

    shown, said = played(20)
    assert (shown.outcome, shown.frames) == (Outcome.CORRECT, 20)
    assert said == [(20, "accepted")]


def test_the_key_is_asked_in_every_state_and_told_whether_it_waits():
    """`run_trial` asks `by_hand` on every frame, with whether the state it is in waits on a
    `ByHand`, so a press can be taken, for nothing, where no state takes it."""
    trial = Trial(start="blank", states=[
        State("blank", go=[On(After(0.05), "dot")]),
        State("dot", enter=[Show(Stimulus("dot", at=(0.0, 0.0)))],
              go=[On(ByHand(), Outcome.CORRECT), On(After(0.05), Outcome.NO_FIXATION)])])
    asked: list[bool] = []

    def by_hand(waits: bool) -> bool:
        asked.append(waits)
        return False

    result = run_trial(trial, run.Quiet(), 0.01, values={}, effects=Recorded(), by_hand=by_hand)

    assert result.outcome is Outcome.NO_FIXATION
    assert asked == [False] * 5 + [True] * (result.frames - 5)


def test_every_reference_bounds_file_pays_a_calibration_half_its_correct_reward():
    """The design's §11 (the PI, 2026-12-12): `reward_calibration` in both reference bounds files,
    half their `reward_correct`, the same maximum, in mL."""
    for name in ("reference_bounds", "eight_hour_bounds"):
        ceilings = _load_bounds(Path(f"tasks/{name}.py")).ceilings
        assert "reward_calibration" in ceilings, f"tasks/{name}.py pays no calibration"
        correct, calibration = ceilings["reward_correct"], ceilings["reward_calibration"]
        assert calibration.value == pytest.approx(correct.value / 2), name
        assert (calibration.maximum, calibration.unit) == (correct.maximum, "mL"), name


def test_a_state_that_waits_on_the_key_with_no_stimulus_up_is_refused():
    """`by-hand-without-a-dot`: a key would pay with nothing on the screen. A state that shows the
    dot as it is entered, or that every path into shows it, is not refused; one a path reaches
    after the dot is hidden is."""
    dot = Stimulus("dot", at=(0.0, 0.0))
    bare = Trial(start="wait", states=[
        State("wait", go=[On(ByHand(), Outcome.CORRECT), On(After(1.0), Outcome.NO_FIXATION)])])
    shown = dataclasses.replace(bare, states=[dataclasses.replace(bare.states[0],
                                                                  enter=[Show(dot)])])
    hidden = Trial(start="show", states=[
        State("show", enter=[Show(dot)], go=[On(After(0.5), "wait", do=[Hide("dot")])]),
        State("wait", go=[On(ByHand(), Outcome.CORRECT), On(After(1.0), Outcome.NO_FIXATION)])])
    kept = dataclasses.replace(hidden, states=[
        dataclasses.replace(hidden.states[0], go=[On(After(0.5), "wait")]), hidden.states[1]])

    def refused(trial) -> list[str]:
        return [f.detail for f in check(trial) if f.code == "by-hand-without-a-dot"]

    assert len(refused(bare)) == 1 and "state 'wait' waits on ByHand" in refused(bare)[0]
    assert refused(shown) == []
    assert len(refused(hidden)) == 1
    assert refused(kept) == []
    assert all(f.blocking for f in check(bare) if f.code == "by-hand-without-a-dot")


def test_a_frame_with_the_key_builds_nothing_more(monkeypatch):
    """CLAUDE.md's hot path, as `tests/test_run.py` measures a frame (`built_on`): every frame of a
    calibration trial that takes no edge builds the same with the key asked as without it, and the
    session's own answer (`Session._by_hand`) builds nothing, a press waiting or not."""
    frame_of = run._Loop.frame

    def measured(by_hand) -> set:
        built: set = set()

        def measured_frame(loop, frame: int) -> bool:
            ended, states = [], len(loop.visited)
            found = built_on(lambda: ended.append(frame_of(loop, frame)))
            if len(loop.visited) == states and not ended[0]:
                built.update(found)
            return ended[0]

        monkeypatch.setattr(run._Loop, "frame", measured_frame)
        run_trial(TASK.trial, run.Quiet(), PERIOD, max_frames=40, values=VALUES,
                  effects=Recorded(), by_hand=by_hand)
        return built

    asked = taskd.Session._by_hand
    assert measured(lambda waits: False) == measured(None) == set()
    for pressed in (False, True):
        for waits in (False, True):
            assert built_on(asked, types.SimpleNamespace(_pressed=pressed), waits) == []


# --- the session ----------------------------------------------------------------------------------


def test_three_presses_in_one_trial_pay_once_and_none_counts_for_the_next_dot(tmp_path, clocks):
    """Review Focus 1: the key pressed on frames 30, 31 and 32 of a dot -- the first read on frame
    30, which ends the trial, the other two arriving after it -- and twice more between trials. One
    delivery; the four after the first each say they paid nothing; and the next dot, which no one
    pressed for, runs to its own end, `NO_FIXATION` once its 4 s to look are up."""
    link = _Keyed()
    session = _calibrating(tmp_path, clocks, link, [
        _Eye(sends={29: [BY_HAND], 30: [BY_HAND, BY_HAND]}, after=(BY_HAND, BY_HAND)),
        _Eye()], trials=2)

    session.run()

    lines = _rows(tmp_path, "trials.jsonl")
    assert [line["outcome"] for line in lines] == ["correct", "no_fixation"]
    assert session.pump.delivered == [0.075] and lines[1]["fluid_ml"] == 0.0
    assert _presses(tmp_path) == [("accepted", 30, True)] + [("between", None, False)] * 4
    assert link.signals == []
    assert all("paid nothing" in said and "before trial 1" in said for said in _said(session)[1:])


def test_a_press_between_dots_or_in_a_pause_pays_nothing_and_says_so(tmp_path, clocks):
    """A press with no dot up does nothing, and says so (the design's §3): one at the boundary
    between the two dots, and one while paused there; neither is paid, neither counts for the dot
    after them, and each says on the changes feed and in `controls.jsonl` why it paid nothing."""
    link = _Keyed(
        at={2: [lambda: link.signals.append(BY_HAND), Pause(by=JAKE)]},
        held={1: [lambda: link.signals.append(BY_HAND)], 2: [Resume(by=JAKE)]})
    session = _calibrating(tmp_path, clocks, link, [_Eye()], trials=2,
                           values={"target_x": 0.0, "target_y": 0.0, "fix_acquisition": 0.2})

    session.run()

    assert [line["outcome"] for line in _rows(tmp_path, "trials.jsonl")] == [
        "no_fixation", "no_fixation"]
    assert session.pump.delivered == []
    assert _presses(tmp_path) == [("between", None, False), ("paused", None, False)]
    between, paused = _said(session)
    assert "between trials before trial 1, paid nothing" in between
    assert "while paused before trial 1, paid nothing: no dot is up in a pause" in paused


def test_a_press_in_a_task_without_the_guard_pays_nothing(tmp_path, clocks):
    """The detection task waits on no key: a press in its frames is read (it is no mark) and pays
    nothing, saying so, and the trial goes as it would have without it -- the same outcome on the
    same frame and the same fluid."""
    def ran(session_id, sends) -> tuple:
        link = _Keyed()
        session = _calibrating(tmp_path, clocks, link, [_Eye(sends=sends)], trials=1,
                               task=DETECTION, values={}, session_id=session_id)
        session.run()
        (line,) = _rows(tmp_path, "trials.jsonl", session_id)
        return line["outcome"], line["fluid_ml"], session.pump.delivered, session

    pressed = ran("2027-01-14_01", {9: [BY_HAND]})
    plain = ran("2027-01-14_02", {})

    assert pressed[:3] == plain[:3]
    assert _presses(tmp_path) == [("no_key", 10, False)]
    assert "this task has no hold a key accepts" in _said(pressed[3])[0]


def test_a_press_is_no_mark(tmp_path, clocks):
    """`link.BY_HAND` is a signal on the mark socket and no mark: no `mark` row, no stamp, no
    `OPERATOR_MARK`. A mark sent beside it is stamped as ever, in its frame, and the largest number
    a mark can have, 2^53 − 1 (`serve.MARK_ID_LIMIT`), is still a mark, between trials."""
    assert MARK_ID_LIMIT < BY_HAND <= MARK_LIMIT
    link = _Keyed()
    session = _calibrating(tmp_path, clocks, link, [
        _Eye(sends={8: [5], 9: [BY_HAND]}, after=(MARK_ID_LIMIT,)), _Eye()], trials=2,
        values={"target_x": 0.0, "target_y": 0.0, "fix_acquisition": 0.2})

    session.run()

    marks = [(row["mark"], row["frame"], row["trial_index"])
             for row in _rows(tmp_path, "controls.jsonl") if row["kind"] == "mark"]
    assert marks == [(5, 9, 0), (MARK_ID_LIMIT, None, 1)]
    assert BY_HAND not in session._stamped
    assert session.card.inner.codes.count(OPERATOR_MARK) == 2
    assert _presses(tmp_path) == [("accepted", 10, True)]
    assert session.card.inner.codes.count(TRIAL_START) == 2


def test_the_reward_is_its_own_entry_and_counts_as_fluid(tmp_path, clocks):
    """The design's §11: `reward_correct` 0.15 mL and `reward_calibration` 0.075: each completed
    hold delivers 0.075, through `Welfare.deliver` like any reward, so `commanded` is their sum and
    each line's fluid its own; setting `reward_correct` to 0.30 between them leaves the calibration
    at 0.075 (the PI: "it stays put")."""
    link = _Keyed(at={3: [SetParameter(name="reward_correct", value=0.30, by=JAKE)]})
    session = _calibrating(tmp_path, clocks, link, [_Eye(inside=frozenset(range(1, 400)))],
                           trials=3)

    session.run()

    lines = _rows(tmp_path, "trials.jsonl")
    assert [line["outcome"] for line in lines] == ["correct"] * 3
    assert session.pump.delivered == [0.075] * 3
    assert [line["fluid_ml"] for line in lines] == pytest.approx([0.075] * 3)
    assert session.welfare.commanded == pytest.approx(0.225)
    assert session.spec.bounds.value("reward_correct") == 0.30
    assert session.spec.bounds.value("reward_calibration") == 0.075


def test_a_run_whose_bounds_cannot_pay_it_is_refused_on_every_path(tmp_path, clocks):
    """The Task 7 review's I2: `Session.run`, where `wlx taskd` and `wlx run` meet, refuses a
    calibration whose session's bounds lack `reward_calibration` before the run starts -- no word
    strobed, nothing delivered, no trial written -- with the pre-flight's sentence and its line;
    `wlx run` refuses the same before its session opens (`tests/test_cli.py`). It raised a
    `KeyError` at the first hold that paid."""
    link = _Keyed()
    session = _calibrating(tmp_path, clocks, link, [_Eye(inside=frozenset(range(1, 400)))],
                           trials=2, bounds=_bounds(calibration=None))

    try:
        session.run()
    except SystemExit as refused:
        said = str(refused)
    except Exception as broken:  # noqa: BLE001 -- what it raised is the failure to read
        said = f"raised {broken!r}"
    else:
        said = "the run started and ended"
    assert said.startswith("task refused, run not started: 'reward_calibration' has no maximum in ")
    assert "half the correct-trial reward, with the same maximum: " in said
    assert '"reward_calibration": Ceiling(value=0.075, maximum=0.4, unit="mL"),' in said
    # The session's opening words (its `HEAD_FIXED`) and nothing of a run's.
    assert TRIAL_START not in session.card.inner.codes and session.pump.delivered == []
    assert _rows(tmp_path, "trials.jsonl") == []


def test_the_presses_waiting_before_a_dot_are_read_off_at_most_sixty_four():
    """Bounded, so a flood of presses never holds a boundary (`taskd.PRESSES_READ_OFF`)."""
    assert taskd.PRESSES_READ_OFF == 64


def test_a_second_press_and_one_the_trial_ended_on_pay_nothing(tmp_path, clocks):
    """Two presses of one frame's reach: `again` for one before the first is read, `unread` for one
    the trial ended before reading, and `outside` for one with no run in progress; each a row,
    none paid."""
    link = _Keyed()
    session = _calibrating(tmp_path, clocks, link, [_Eye()], trials=1)
    session.phase = "running"
    session._by_hand_open = True
    session._press(5)
    session._press(5)
    session._press_ended()
    session.phase = "between_runs"
    session._press(None)

    assert [how for _frame, _at, how in session._presses] == ["again", "unread", "outside"]
    assert not session._taken_by_hand and not session.pump.delivered
    assert not session._by_hand_open and not session._pressed


@pytest.mark.parametrize("left", [0, 1, 6])
def test_no_press_from_before_a_dot_pays_for_it_however_many_wait(tmp_path, clocks, left):
    """**The 65th press** (Review Focus 1, the final review's must-fix): more presses waiting than a
    boundary reads off are read in the next dot's first frames, one a frame, and pay nothing, each
    saying it was pressed before the dot; a mark among them is stamped and does not end them; and
    once a frame finds none, a press counts again."""
    # One is read by the boundary's mark check, then as many as it reads off; `left` are over.
    read_off = 1 + taskd.PRESSES_READ_OFF
    first = [BY_HAND] * (read_off + left)
    if left > 2:
        first[read_off + 2] = 5
    link = _Keyed()
    session = _calibrating(tmp_path, clocks, link, [
        _Eye(sends={9: [BY_HAND]}, after=tuple(first)), _Eye(sends={29: [BY_HAND]})], trials=2)

    session.run()

    presses = _presses(tmp_path)
    late = [("before", frame, False) for frame in range(1, left + 1)
            if not (left > 2 and frame == 3)]
    assert presses == ([("accepted", 10, True)] + [("between", None, False)] * read_off + late
                       + [("accepted", 30, True)])
    assert session.pump.delivered == [0.075] * 2
    marks = [row["frame"] for row in _rows(tmp_path, "controls.jsonl") if row["kind"] == "mark"]
    assert marks == ([3] if left > 2 else [])
