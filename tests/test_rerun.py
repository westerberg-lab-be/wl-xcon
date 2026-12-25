"""**The dots run again in the middle of a task, and back to the same place in it** (the
eye-calibration block's plan, Task 11; its design §9): a person's `rerun` steps the task's run aside
at its next boundary inside its open block (`taskd.Session._step_aside`), the calibration's dots are
played on the rig's own trial loop, one trial each, numbered by the session and marked as an
interlude, bounded by `CALIBRATION_START` and `CALIBRATION_END`, and the run goes on where it was:
its block, counts, order, staircase and index untouched. The welfare limits, a pause and a stop act
on the rerun as on any run's trial, its rewards are the session's fluid, and its new map stands
beside the old until a person chooses one.

Every session here runs in the simulator."""

from __future__ import annotations

import json
import random
import types
from collections import deque
from enum import Enum
from pathlib import Path

import pytest

from test_by_hand import CALIBRATION, JAKE
from test_calibration_session import (
    _Desk, _eye, _rows, _session_of, _xcon,
)
from test_play_one_trial import (  # noqa: F401 -- `clocks` is a fixture
    WALL, _search_task, _search_values, _searched, clocks,
)
from wl_xcon import calblock, simulate
from wl_xcon.codes import BLOCK_END, CALIBRATION_END, CALIBRATION_START, TRIAL_END, TRIAL_START
from wl_xcon.encode import BLOCK_START
from wl_xcon.eyemaps import EyeMaps, scored
from wl_xcon.link import EyeCommand, Pause, Resume, Stop
from wl_xcon.record import EYE_MAPS, INTERLUDE, TRIAL_STARTS
from wl_xcon.taskd import RunSpec, Session

#: A planned run: a block of 40 trials whose set size a staircase moves, then a short one.
CROWD = ("Block('Crowd', [Condition('c', {}, target=40)], counting=EVERY_TRIAL, "
         "staircase=Staircase('set_size', (4, 6, 8, 10), down=2)), "
         "Block('Tail', [Condition('c', {}, target=4)], counting=EVERY_TRIAL)")


def _kind(index: int) -> str:
    """How the task's trial `index` of its run goes: right but every fifth, so the staircase moves
    both ways."""
    return "wrong" if index % 5 == 4 else "right"


class _Worlds:
    """**The task's trials scripted, the dots on the simulated eye**: a trial whose values place a
    calibration dot (`cal_window`) is the eye's, any other a scripted search trial by its index, so
    the task's outcomes are the same however many dots the eye was asked to look at."""

    def __init__(self, eye, period) -> None:
        self.eye = simulate.agent(simulate.Subject(seed=1), eye, period)
        self.facts = self.eye.facts

    def __call__(self, trial, values, index, **given):
        if "cal_window" in values:
            return self.eye(trial, values, index, **given)
        return _searched(_kind(index), values)


def _wide(seed: int = 3):
    """An eye every dot is in reach of, so each of the 19 is held and paid."""
    return _eye(seed=seed, p4_limit_deg=90.0)


def _asked(after: int, *also):
    """A hook that asks for a rerun once the task's run has played `after` trials, and sends each
    of `also`'s `(trials, command)` once that many have played."""
    sent = set()

    def hook(session, where):
        if where != "drain" or session._task is None or calblock.is_block(session._task):
            return []
        played = session._played_count
        out = []
        if played == after and "rerun" not in sent:
            sent.add("rerun")
            out.append(EyeCommand(JAKE, "rerun"))
        for n, (trials, command) in enumerate(also):
            if played == trials and n not in sent:
                sent.add(n)
                out.append(command)
        return out

    return hook


def _calibrated(root: Path, monkeypatch, hook=None, *, eye=None, **over) -> Session:
    """A session whose calibration block ran to its end on an eye every dot is in reach of, its
    map in force; then its link's hook is `hook`."""
    link = _Desk()
    session = _session_of(root, monkeypatch, eye or _wide(), link, **over)
    session.world = _Worlds(eye or _wide(), session.spec.frame_period)
    session.run()
    assert session.eyemaps.current.version >= 1
    link.hook = hook
    return session


def _count_played(monkeypatch) -> None:
    """`Session._played_count`: the task's own trials played in the run, from its record."""
    def played(self) -> int:
        path = Path(self.spec.root) / self.spec.session_id / "xcon" / "trials.jsonl"
        lines = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return sum(1 for line in lines if line.get("run") == self.run_index
                   and line.get("interlude") is None and "kind" not in line)

    monkeypatch.setattr(Session, "_played_count", property(played), raising=False)


def _task(root: Path) -> str:
    return str(_search_task(root / "tasks", CROWD))


def _ran(session: Session, task: str) -> None:
    session.run(RunSpec(task=task, trials=1000, seed=2, values=_search_values(), plan="day"))


def _lines(root: Path, run: int = 1) -> list[dict]:
    return [line for line in _rows(root, "trials.jsonl") if line.get("run") == run]


def _theirs(lines) -> list[dict]:
    return [line for line in lines if "interlude" not in line]


def _aside(lines) -> list[dict]:
    return [line for line in lines if line.get("interlude") == INTERLUDE]


#: What a task's trial's line says of its place and draw, which a rerun must leave as it was.
PLACE = ("index", "block", "condition", "params", "outcome", "trial_in_run", "trial_in_block",
         "block_in_run", "block_in_task", "block_in_session")


def _snapshot(value, depth: int = 0):
    """**What an object holds, all of it**, so two moments of it compare equal only where nothing
    in it moved: its fields, each read the same way, a random generator by its state; a function,
    which holds no count, passed over."""
    if depth > 12:
        raise AssertionError("too deep to compare")
    if isinstance(value, random.Random):
        return ("rng", value.getstate())
    if isinstance(value, (str, int, float, bool, type(None), Enum)):
        return value
    if callable(value) and not hasattr(value, "__dict__") and not hasattr(value, "__slots__"):
        return "callable"
    if isinstance(value, types.FunctionType | types.MethodType):
        return "callable"
    if isinstance(value, dict):
        return tuple((repr(key), _snapshot(item, depth + 1)) for key, item in value.items())
    if isinstance(value, (list, tuple, deque)):
        return (type(value).__name__, tuple(_snapshot(item, depth + 1) for item in value))
    if isinstance(value, (set, frozenset)):
        return ("set", tuple(sorted(repr(item) for item in value)))
    names = (list(getattr(value, "__dict__", {}))
             + [name for kind in type(value).__mro__ for name in getattr(kind, "__slots__", ())])
    if not names:
        return repr(value)
    return (type(value).__name__, tuple(
        (name, _snapshot(getattr(value, name), depth + 1)) for name in dict.fromkeys(names)
        if hasattr(value, name)))


def _watch(monkeypatch) -> list:
    """`Session._step_aside` watched: the run's state as it steps aside and as it comes back."""
    seen = []
    original = Session._step_aside

    def state(self, index, levels):
        return dict(index=index, scheduler=_snapshot(self._scheduler),
                    climb=_snapshot(self._climb), tally=_snapshot(self._tally),
                    levels=(levels.task, levels.runs, levels.run_trials, levels.block_trials,
                            levels.blocks, levels.run_blocks, dict(levels.task_blocks),
                            _snapshot(levels.block_tally)),
                    block_from=self._block_from, run_from=self._run_from)

    def watched(self, index, publish, make_world, *, each_frame, levels):
        before = state(self, index, levels)
        elapsed = self._elapsed
        yield from original(self, index, publish, make_world, each_frame=each_frame,
                            levels=levels)
        seen.append((before, state(self, index, levels), self._elapsed - elapsed))

    monkeypatch.setattr(Session, "_step_aside", watched)
    return seen


# --- back to the same place -----------------------------------------------------------------------


def test_a_rerun_returns_to_the_same_block_with_its_counts_unchanged(tmp_path, monkeypatch):
    """A planned run with a staircase, stepped aside after trial 12 of the 40 its first block owes:
    the scheduler, the staircase, the place in the block, the trials owed and the run's index are
    as they were before it, its block's and run's time limits count from starts moved on by the
    time it took, and every one of the task's trials is the same as in a run with no rerun -- its
    index, block, condition, drawn values (the staircase's set size among them) and place."""
    _count_played(monkeypatch)
    seen = _watch(monkeypatch)
    with pytest.MonkeyPatch.context() as alone:
        plain = _calibrated(tmp_path / "plain", alone)
        _ran(plain, _task(tmp_path / "plain"))
    session = _calibrated(tmp_path / "rerun", monkeypatch, _asked(12))
    _ran(session, _task(tmp_path / "rerun"))

    ((before, after, spent),) = seen
    assert before["index"] == 12
    for key in ("index", "scheduler", "climb", "tally", "levels"):
        assert after[key] == before[key], key
    assert spent > 0
    assert (after["block_from"], after["run_from"]) == (before["block_from"] + spent,
                                                        before["run_from"] + spent)
    lines = _lines(tmp_path / "rerun")
    aside = _aside(lines)
    assert len(aside) == 19
    theirs, plains = _theirs(lines), _lines(tmp_path / "plain")
    assert len(theirs) == len(plains) == 44
    assert [{key: line[key] for key in PLACE} for line in theirs] == [
        {key: line[key] for key in PLACE} for line in plains]
    assert len({line["params"]["set_size"] for line in theirs[:40]}) > 1, "the staircase moved"
    first = lines.index(aside[0])
    assert [line["index"] for line in lines[first - 1:first + 20]] == [11] + [-1] * 19 + [12]
    numbers = [line["trial_number"] for line in lines]
    assert numbers == list(range(numbers[0], numbers[0] + len(lines))), "the session's numbering"
    for line in aside:
        assert (line["index"], line["block"], line["condition"], line["run"]) == (-1, None, None, 1)
        assert all(line[key] == 0 for key in ("trial_in_run", "trial_in_block", "block_in_run",
                                              "block_in_task", "block_in_session", "run_in_task",
                                              "run_in_session", "task_in_session"))
        assert isinstance(line["params"], dict) and line["outcome"]
    assert [line["trial_in_task"] for line in aside] == list(range(
        aside[0]["trial_in_task"], aside[0]["trial_in_task"] + 19)), "the calibration task's count"
    end = [row for row in _rows(tmp_path / "rerun", "runs.jsonl")
           if row["event"] == "end" and row["run"] == 1][0]
    plain_end = [row for row in _rows(tmp_path / "plain", "runs.jsonl")
                 if row["event"] == "end" and row["run"] == 1][0]
    assert end["presentations"] == plain_end["presentations"] == 44


def test_a_stop_after_forty_trials_is_not_brought_nearer(tmp_path, monkeypatch):
    """A stop scheduled after 40 trials, set before a rerun of 19: the task still plays its 40."""
    from wl_xcon.link import ScheduleStop

    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch, _asked(
        12, (0, ScheduleStop("trials", 40, JAKE))))
    _ran(session, _task(tmp_path))
    lines = _lines(tmp_path)
    assert len(_aside(lines)) == 19
    assert len(_theirs(lines)) == 40
    assert "40" in session.stopped_because


# --- the stream -----------------------------------------------------------------------------------


def test_their_codes_bound_the_reruns_trials(tmp_path, monkeypatch):
    """`CALIBRATION_START` (258) just before the rerun's first `TRIAL_START`, each of its trials'
    words between, `CALIBRATION_END` (259) right after its last `TRIAL_END`, inside the task's block
    and with no `BLOCK_START` between; then the task's next trial's `TRIAL_START`. Its dots are
    shown at the size the block ran them at."""
    _count_played(monkeypatch)
    # The block run with its dots' size set, which holds in its rerun.
    session = _calibrated(tmp_path, monkeypatch, _asked(12), values={"target_size": 0.45})
    codes = session.card.codes
    began = len(codes)
    _ran(session, _task(tmp_path))
    codes = codes[began:]
    assert {line["params"]["target_size"] for line in _aside(_lines(tmp_path))} == {0.45}
    assert codes.count(CALIBRATION_START) == codes.count(CALIBRATION_END) == 1
    start, end = codes.index(CALIBRATION_START), codes.index(CALIBRATION_END)
    inside = codes[start + 1:end]
    assert codes[start + 1] == TRIAL_START and codes[end - 1] == TRIAL_END
    assert inside.count(TRIAL_START) == inside.count(TRIAL_END) == 19
    assert BLOCK_START not in inside
    assert codes[end + 1] == TRIAL_START, "the task's next trial, in the same block"
    assert codes[:start].count(TRIAL_END) == 12
    assert codes[:start].count(BLOCK_START) == 1, "inside the task's first block"


def test_a_block_moved_while_the_dots_run_moves_once_they_are_over(tmp_path, monkeypatch):
    """A person's *Next* sent between two of the rerun's dots is held, said, and carried out as
    they end: `BLOCK_END` after `CALIBRATION_END`, never between the rerun's trials, and the run
    then in its next block."""
    from wl_xcon.link import NextBlock

    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    hook = _asked(12)
    sent = []

    def moved(session, where):
        out = list(hook(session, where))
        block = session._block
        if (where == "drain" and block is not None and block.aside and not sent
                and len(_aside(_lines(tmp_path))) == 3):
            sent.append(True)
            out.append(NextBlock(JAKE))
        return out

    session.link.hook = moved
    codes = session.card.codes
    began = len(codes)
    _ran(session, _task(tmp_path))
    codes = codes[began:]
    assert sent
    start, end = codes.index(CALIBRATION_START), codes.index(CALIBRATION_END)
    assert BLOCK_END not in codes[start:end]
    assert codes[end + 1] == BLOCK_END
    theirs = _theirs(_lines(tmp_path))
    assert [line["block"] for line in theirs] == ["Crowd"] * 12 + ["Tail"] * 4
    assert len(_aside(_lines(tmp_path))) == 19


# --- the welfare limits, a pause, a restart -------------------------------------------------------


def test_the_out_of_cage_limit_ends_a_rerun(tmp_path, monkeypatch):
    """The out-of-cage limit reached in the middle of a rerun ends it at its next boundary: no
    further dot, 259 strobed, and the run ends with the limit's reason."""
    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch, _asked(12))
    original = Session._play
    dots = []

    def played(self, trial, values, index, **given):
        result = original(self, trial, values, index, **given)
        if "cal_window" in values:
            dots.append(index)
            if len(dots) == 3:
                # The animal has been out of its cage longer than its limit from here on.
                self.wall_clock = lambda: WALL + 40_000.0 + self.now()
        return result

    monkeypatch.setattr(Session, "_play", played)
    codes = session.card.codes
    began = len(codes)
    _ran(session, _task(tmp_path))
    codes = codes[began:]
    assert len(dots) == 3
    assert codes.count(CALIBRATION_START) == codes.count(CALIBRATION_END) == 1
    assert codes[codes.index(CALIBRATION_END) - 1] == TRIAL_END
    assert codes[codes.index(CALIBRATION_END) + 1:].count(TRIAL_START) == 0
    assert "out of its cage" in session.stopped_because
    assert len(_theirs(_lines(tmp_path))) == 12


def test_a_stop_for_fluid_counts_the_reruns_rewards(tmp_path, monkeypatch):
    """A stop scheduled at a day's fluid the task alone would not reach until well after the rerun
    is reached in it, counting the rerun's rewards: it ends at the rerun's next boundary."""
    from wl_xcon.link import ScheduleStop

    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    before = session.welfare.session_total()
    # 12 of the task's trials, about 10 paid at 0.15 mL, and 5 dots at 0.075 mL.
    at = round(before + 10 * 0.15 + 5 * 0.075, 3)
    session.link.hook = _asked(12, (0, ScheduleStop("fluid", at, JAKE)))
    _ran(session, _task(tmp_path))
    lines = _lines(tmp_path)
    aside = _aside(lines)
    assert 0 < len(aside) < 19, "ended in the rerun"
    assert len(_theirs(lines)) == 12
    assert session.welfare.session_total() >= at
    assert sum(line["fluid_ml"] for line in aside) > 0
    assert "mL" in session.stopped_because


def test_a_pause_in_a_rerun_holds_and_resumes_there(tmp_path, monkeypatch):
    """A pause between two of the rerun's dots holds the session there, and a resume goes on with
    the next dot, then the task where it was."""
    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    hook = _asked(12)
    state = {"paused": False, "waits": 0}

    def paused(session, where):
        out = list(hook(session, where))
        block = session._block
        if (where == "drain" and block is not None and block.aside and not state["paused"]
                and block.chooser.passes == 0 and len(_aside(_lines(tmp_path))) == 4):
            state["paused"] = True
            out.append(Pause(JAKE))
        if where == "idle":
            state["waits"] += 1
            if state["waits"] == 3:
                out.append(Resume(JAKE))
        return out

    session.link.hook = paused
    _ran(session, _task(tmp_path))
    assert state["paused"] and state["waits"] >= 3
    lines = _lines(tmp_path)
    assert len(_aside(lines)) == 19
    assert len(_theirs(lines)) == 44
    pauses = [row for row in _rows(tmp_path, "controls.jsonl") if row.get("kind") in ("pause",
                                                                                      "resume")]
    assert [row["kind"] for row in pauses][:2] == ["pause", "resume"]


def _killed_and_resumed(root: Path, monkeypatch, after: int, rerun: bool) -> tuple:
    """A session whose task's run, stepped aside at 12 where `rerun`, is killed `after` of its
    trials after that, its end row lost, then resumed by another process an hour on, its next run
    of the same task and plan played to its end: the record's paid fluid before the restart, the
    day's total the resumed session starts from, and the resumed run's lines."""
    from wl_xcon.resume import read

    _count_played(monkeypatch)
    hook = _asked(12) if rerun else (lambda session, where: [])

    def killed(session, where):
        if (where == "drain" and session.run_index == 1 and session._block is None
                and session._played_count == 12 + after
                and len(_aside(_lines(root))) == (19 if rerun else 0)):
            raise KeyboardInterrupt
        return hook(session, where)

    first = _calibrated(root, monkeypatch, killed)
    task = _task(root)
    with pytest.raises(KeyboardInterrupt):
        _ran(first, task)
    lines = _lines(root)
    assert (len(_theirs(lines)), len(_aside(lines))) == (12 + after, 19 if rerun else 0)
    paid = sum(line["fluid_ml"] for line in _rows(root, "trials.jsonl"))

    runs = _xcon(root) / "runs.jsonl"
    runs.write_text("".join(line for line in runs.read_text().splitlines(keepends=True)
                            if (json.loads(line)["event"], json.loads(line)["run"]) != ("end", 1)))
    spec = first.spec
    second = Session(spec, card=first.card, pump=first.pump, link=_Desk(), service=True)
    second.link.session = second
    second.wall_clock = lambda: WALL + 3600.0 + second.now()
    restored = read(_xcon(root), WALL)
    second.resume(restored, by=JAKE, how="test")
    total = (restored.commanded, second.welfare.session_total())
    second.world = _Worlds(_wide(), spec.frame_period)
    _ran(second, task)
    return paid, total, _lines(root, 2)


@pytest.mark.parametrize("after", [5, 0], ids=["five-after", "right-after"])
def test_a_restart_after_a_rerun_carries_the_blocks_count(tmp_path, monkeypatch, after):
    """Killed 5 of the task's trials after a rerun at 12 (and, too, right after it): the restarted
    run carries 17 (12) of its block's 40, its staircase and draws going on as after a restart with
    no rerun, and the day's fluid holds the rerun's 19 rewards."""
    with pytest.MonkeyPatch.context() as alone:
        _, _, plain = _killed_and_resumed(tmp_path / "plain", alone, after, rerun=False)
    paid, (commanded, total), resumed = _killed_and_resumed(tmp_path / "rerun", monkeypatch,
                                                            after, rerun=True)
    aside = _aside(_lines(tmp_path / "rerun"))
    assert sum(line["fluid_ml"] for line in aside) == pytest.approx(19 * 0.075)
    assert commanded == pytest.approx(paid) and total == pytest.approx(paid)
    assert len([line for line in resumed if line["block"] == "Crowd"]) == 40 - 12 - after
    assert [{key: line[key] for key in PLACE} for line in resumed] == [
        {key: line[key] for key in PLACE} for line in plain]
    before = max(line["trial_number"] for line in _lines(tmp_path / "rerun", 1))
    assert [line["trial_number"] for line in resumed] == list(
        range(before + 1, before + 1 + len(resumed))), "the session's numbering goes on"


# --- the maps, side by side -----------------------------------------------------------------------


def _eye_rows(root: Path) -> list[dict]:
    return _rows(root, EYE_MAPS)


def test_old_and_new_are_scored_on_the_same_holds_and_nothing_switches_unasked(
        tmp_path, monkeypatch):
    """Over, the rerun's new map stands beside the old, both scored on the rerun's holds, and the
    old stays in force -- its trials cite its version -- until `use_new`, which puts the new in force
    as a new version, its net shift zero, its row's holds the rerun's trial numbers."""
    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    maps = session.eyemaps
    maps.shift((0.1, 0.0), (0.1, 0.0), "drift", JAKE, WALL, 1, ((), ()))
    old = maps.current
    session.link.hook = _asked(12, (20, EyeCommand(JAKE, "use_new")))
    frames = []
    publish = Session._publish

    def published(self):
        frames.append(self.eye_frame)
        return publish(self)

    monkeypatch.setattr(Session, "_publish", published)
    pending = []
    chosen = Session._rerun_chosen

    def choosing(self, choice, by):
        pending.append(self._rerun)
        return chosen(self, choice, by)

    monkeypatch.setattr(Session, "_rerun_chosen", choosing)
    _ran(session, _task(tmp_path))
    lines = _lines(tmp_path)
    aside = _aside(lines)
    assert len(aside) == 19
    (compared,) = pending
    numbers = {line["trial_number"] for line in aside}
    assert {hold.trial_number for eye in compared.holds for hold in eye} == numbers
    assert compared.old == scored(old, compared.holds, session._eye_settings), (
        "the old map, with its shift, scored on the rerun's own holds")
    assert compared.new != compared.old
    after = [line for line in _theirs(lines)]
    assert {line["mapping_version"] for line in after[:20]} == {old.version}, "nothing unasked"
    awaiting = [frame for frame in frames if frame.rerun == "awaiting"]
    assert awaiting and all(frame.new_miss_left is not None and frame.old_miss_left is not None
                            for frame in awaiting)
    assert any(frame.rerun == "running" for frame in frames)
    rows = _eye_rows(tmp_path)
    choice = [row for row in rows if row["row"] == "choice"][-1]
    assert choice["choice"] == "use_new" and choice["version"] == old.version
    assert set(choice["scores"]) == {"old", "new"}
    new = rows[-1]
    assert new["row"] == "map" and new["version"] == old.version + 1
    numbers = {line["trial_number"] for line in aside}
    held = {hold["trial_number"] for eye in ("left", "right") for hold in new[eye]["holds"]}
    assert held and held <= numbers
    assert maps.current.version == old.version + 1
    assert maps.current.offsets == ((0.0, 0.0), (0.0, 0.0))
    assert {line["mapping_version"] for line in after[21:]} == {old.version + 1}


def test_keep_old_writes_a_choice_and_changes_nothing(tmp_path, monkeypatch):
    """`keep_old` after a rerun: a `choice` row, no version, the old map in force with its shift,
    and "start anyway" as it was, now and after a resume."""
    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    maps = session.eyemaps
    maps.shift((0.1, 0.0), (0.1, 0.0), "drift", JAKE, WALL, 1, ((), ()))
    maps.choose("anyway", JAKE, WALL, 1, {})
    old = maps.current
    session.link.hook = _asked(12, (20, EyeCommand(JAKE, "keep_old")))
    _ran(session, _task(tmp_path))
    rows = _eye_rows(tmp_path)
    choice = rows[-1]
    assert (choice["row"], choice["choice"]) == ("choice", "keep_old")
    assert "version" not in choice or choice["version"] == old.version
    assert maps.current is old and maps._anyway
    assert {line["mapping_version"] for line in _theirs(_lines(tmp_path))} == {old.version}
    again = EyeMaps.resumed(_xcon(tmp_path), maps.facts, maps.view, lambda row: None)
    assert again.current.version == old.version and again._anyway
    assert again.current.offsets == old.offsets


def test_a_new_rerun_says_it_lets_the_last_ones_map_go(tmp_path, monkeypatch):
    """The dots run again while the last rerun's new map still awaits its choice: a feed line says
    that map is let go, once, and the old one stays in force."""
    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    old = session.eyemaps.current
    said = []
    original = Session._feed
    monkeypatch.setattr(Session, "_feed", lambda self, kind, by, at, text, *rest, **given: (
        said.append(text), original(self, kind, by, at, text, *rest, **given))[1])
    session.link.hook = _asked(12, (20, EyeCommand(JAKE, "rerun")))
    _ran(session, _task(tmp_path))
    assert said.count("the last rerun's new map, never chosen, is let go: the dots are run "
                      "again") == 1
    assert session._rerun is not None and session.eyemaps.current is old


def test_a_rerun_adds_the_six_worst_until_the_eyes_in_use_are_good(tmp_path, monkeypatch):
    """One hold per dot, then passes of the 6 worst until every eye in use is good: with 'good'
    set out of reach before the rerun and back at the pass after next, 19 + 6 + 6 dots."""
    from wl_xcon.link import EyeCommand as Command

    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    hook = _asked(12, (0, Command(JAKE, "set", name="good_deg", value=0.0001)))
    put_back = {"done": False}

    def widened(session, where):
        out = list(hook(session, where))
        block = session._block
        if (where == "drain" and block is not None and block.aside
                and block.chooser.passes == 2 and not put_back["done"]):
            put_back["done"] = True
            out.append(Command(JAKE, "set", name="good_deg", value=0.5))
        return out

    session.link.hook = widened
    _ran(session, _task(tmp_path))
    assert len(_aside(_lines(tmp_path))) == 19 + 6 + 6


# --- refused --------------------------------------------------------------------------------------


def test_a_rerun_is_refused_between_runs_in_a_calibration_and_at_a_kiosk(tmp_path, monkeypatch):
    """Each refusal with its sentence: between runs, in the calibration block, a second rerun asked
    for before the first, a choice with no rerun's map awaiting it, and in a kiosk lane (the plan's
    Call 11)."""
    from dataclasses import replace

    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    refused = []
    original = Session._refuse
    monkeypatch.setattr(Session, "_refuse", lambda self, kind, by, said: (
        refused.append(said), original(self, kind, by, said)))

    # Between runs, as `wlx taskd` holds a session (`Session.run`'s end).
    session.phase = "between_runs"
    session._command(EyeCommand(JAKE, "rerun"), 0)
    assert refused[-1] == ("no run is in progress, so a command for a run is not applied; start a "
                           "run first")

    def in_block(session, where):
        if where == "drain" and session._block is not None and not in_block.sent:
            in_block.sent = True
            return [EyeCommand(JAKE, "rerun"), EyeCommand(JAKE, "use_new"), Stop(JAKE)]
        return []

    in_block.sent = False
    session.link.hook = in_block
    session.run(RunSpec(task=CALIBRATION, trials=1000, seed=4, values={}))
    assert ("a calibration block is running, and its own dots are being run, so a rerun in the "
            "middle of a task is refused") in refused
    assert "no rerun's new map awaits a choice, so 'use_new' is refused" in refused

    session.link.hook = _asked(12, (12, EyeCommand(JAKE, "rerun")))
    session.stopped_because = ""
    _ran(session, _task(tmp_path))
    assert ("a rerun of the dots is already asked for, at the next boundary inside the task's "
            "block, so a second is refused") in refused

    # A kiosk lane, in a run with gaze and a map: refused before anything else is asked.
    session.spec = replace(session.spec, lane=object())
    session.phase, session._gazing = "running", True
    session._eye_command(EyeCommand(JAKE, "rerun"), 0)
    assert refused[-1] == "a kiosk lane runs no eye calibration, so an 'eye' command is refused"
    assert session._aside_due is None


def test_a_rerun_is_refused_with_no_map_and_without_its_reward_entry(tmp_path, monkeypatch):
    """No eye has a map to run the dots again from: refused, the task going on; and a bounds file
    without `reward_calibration` refuses it as it refuses the block (the design's §11), never
    paying the dots from another entry."""
    from dataclasses import replace

    from test_by_hand import _bounds

    _count_played(monkeypatch)
    refused = []
    original = Session._refuse
    monkeypatch.setattr(Session, "_refuse", lambda self, kind, by, said: (
        refused.append(said), original(self, kind, by, said)))
    with pytest.MonkeyPatch.context() as alone:
        session = _session_of(tmp_path / "none", alone, _wide(), _Desk(_asked(2)))
        session.world = _Worlds(_wide(), session.spec.frame_period)
        _ran(session, _task(tmp_path / "none"))
    assert refused == ["no eye has a map to run the dots again from, so the rerun is refused; run "
                       "the calibration block"]
    assert not _aside(_lines(tmp_path / "none", 0)) and len(_lines(tmp_path / "none", 0)) == 44

    with pytest.MonkeyPatch.context() as alone:
        session = _calibrated(tmp_path / "unpaid", alone)
        session.spec = replace(session.spec, bounds=_bounds(calibration=None))
        session.welfare.bounds = session.spec.bounds
        session.phase, session._gazing = "running", True
        session._eye_command(EyeCommand(JAKE, "rerun"), 0)
    assert session._aside_due is None
    assert refused[-1].startswith("'reward_calibration' has no maximum in ")
    assert '"reward_calibration": Ceiling(value=0.075, maximum=0.4, unit="mL"),' in refused[-1]
    assert "before the dots are run again" in refused[-1]
    assert refused[-1].endswith("; so the rerun is refused")


def test_while_the_dots_run_again_a_second_rerun_and_a_shift_are_refused(tmp_path, monkeypatch):
    """Between two of the rerun's dots: a second rerun, and a shift of the map they are judged
    against, each refused with its sentence; the rerun goes on to its end."""
    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    refused = []
    original = Session._refuse
    monkeypatch.setattr(Session, "_refuse", lambda self, kind, by, said: (
        refused.append(said), original(self, kind, by, said)))
    hook = _asked(12)
    sent = []

    def during(session, where):
        out = list(hook(session, where))
        block = session._block
        if where == "drain" and block is not None and block.aside and not sent:
            sent.append(True)
            out += [EyeCommand(JAKE, "rerun"), EyeCommand(JAKE, "shift")]
        return out

    session.link.hook = during
    _ran(session, _task(tmp_path))
    assert refused == [
        "the dots are already being run again, so a second rerun is refused",
        "the dots are being run again against the map in force, which does not move under them "
        "until they are over, so the shift is refused"]
    assert len(_aside(_lines(tmp_path))) == 19


# --- where it steps aside, and from what ----------------------------------------------------------


def test_a_rerun_asked_where_no_block_is_open_waits_for_the_next_blocks_first_trial(
        tmp_path, monkeypatch):
    """Asked before the run's first trial, and again as its first block ends, the dots wait for a
    block to be open: each rerun comes after that block's `BLOCK_START` and first trial, so its
    trials lie inside it."""
    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    first, second = _asked(0), _asked(40)
    session.link.hook = lambda session, where: [*first(session, where), *second(session, where)]
    codes = session.card.codes
    began = len(codes)
    _ran(session, _task(tmp_path))
    codes = codes[began:]
    starts = [at for at, code in enumerate(codes) if code == CALIBRATION_START]
    blocks = [at for at, code in enumerate(codes) if code == BLOCK_START]
    assert len(starts) == 2 and len(blocks) == 2
    for start, block in zip(starts, blocks):
        assert block < start
        assert codes[block:start].count(TRIAL_END) == 1, "after the block's first trial"
    lines = _lines(tmp_path)
    firsts = [n for n, line in enumerate(lines) if line.get("interlude")
              and (n == 0 or not lines[n - 1].get("interlude"))]
    assert [lines[n - 1]["index"] for n in firsts] == [0, 40]


def test_a_rerun_in_a_session_whose_block_never_ran_plays_the_checkouts_and_resumes(
        tmp_path, monkeypatch):
    """A day after the first, the tasks start on yesterday's map with no block run (the PI,
    2026-12-13): a rerun then plays the checkout's calibration task, its trials that task's first
    of the session; killed after it, the session resumes and its next run goes on."""
    from test_calibration_session import _yesterday

    from wl_xcon.resume import read

    _count_played(monkeypatch)
    _yesterday(tmp_path, monkeypatch)
    hook = _asked(2)

    def killed(session, where):
        if (where == "drain" and session.run_index == 0 and session._block is None
                and session._played_count == 3):
            raise KeyboardInterrupt
        return hook(session, where)

    session = _session_of(tmp_path, monkeypatch, _wide(), _Desk(killed))
    session.world = _Worlds(_wide(), session.spec.frame_period)
    task = _task(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        _ran(session, task)
    assert session.eyemaps.carried
    lines = _lines(tmp_path, 0)
    aside = _aside(lines)
    assert len(aside) == 19 and len(_theirs(lines)) == 3
    assert [line["trial_in_task"] for line in aside] == list(range(1, 20))
    starts = [row for row in _rows(tmp_path, TRIAL_STARTS) if row["trial_in_run"] == 0]
    assert len(starts) == 19
    # By its declared name, as every trial's start row names its task (the paradigms design §5.9).
    assert {row["task"] for row in starts} == {"calibration"}

    runs = _xcon(tmp_path) / "runs.jsonl"
    runs.write_text("".join(line for line in runs.read_text().splitlines(keepends=True)
                            if json.loads(line)["event"] != "end"))
    second = Session(session.spec, card=session.card, pump=session.pump, link=_Desk(),
                     service=True)
    second.link.session = second
    second.wall_clock = lambda: WALL + 3600.0 + second.now()
    second.resume(read(_xcon(tmp_path), WALL), by=JAKE, how="test")
    second.world = _Worlds(_wide(), session.spec.frame_period)
    _ran(second, task)
    again = _lines(tmp_path, 1)
    assert len(again) == 44 - 3
    assert again[0]["trial_number"] == max(line["trial_number"] for line in lines) + 1


def test_a_hand_back_sent_while_the_dots_run_is_replayed_where_the_run_took_it(
        tmp_path, monkeypatch):
    """A restart replays the run's record (`taskd.went_on`): a person holds the set size at trial 5
    and hands it back to the staircase between two of a rerun's dots at 12; killed 5 trials on, the
    staircase replayed from the record is the one a run with no rerun leaves, the hand back applied
    before its trial 12 -- placed before the run's next trial of its own, never among the rerun's,
    where the rerun's first line would take it and its next clear it."""
    from wl_xcon.link import HandBack, SetParameter
    from wl_xcon.resume import read
    from wl_xcon.taskd import _load_task, went_on

    def replayed(root, mp, rerun: bool):
        _count_played(mp)
        hold = (5, SetParameter("set_size", 8, JAKE))
        handed = []
        # Without a rerun, sent at the boundary before trial 11, so it is applied at the next, before
        # trial 12, as one sent among the dots is applied at the dot after.
        asked = _asked(12, hold) if rerun else _asked(-1, hold, (11, HandBack("set_size", JAKE)))

        def hook(session, where):
            out = list(asked(session, where))
            block = session._block
            if (rerun and where == "drain" and block is not None and block.aside
                    and not handed and len(_aside(_lines(root))) == 3):
                handed.append(True)
                out.append(HandBack("set_size", JAKE))
            if (where == "drain" and session._block is None and session._task is not None
                    and not calblock.is_block(session._task) and session._played_count == 17):
                raise KeyboardInterrupt
            return out

        session = _calibrated(root, mp, hook)
        task = _task(root)
        with pytest.raises(KeyboardInterrupt):
            _ran(session, task)
        assert len(_aside(_lines(root))) == (19 if rerun else 0)
        went = went_on(_load_task(Path(task)), read(_xcon(root), WALL).last_run)
        return (went.stage, went.climb.level, went.climb.right, went.climb.wrong,
                [line["params"]["set_size"] for line in _theirs(_lines(root))])

    with pytest.MonkeyPatch.context() as alone:
        plain = replayed(tmp_path / "plain", alone, rerun=False)
    assert replayed(tmp_path / "rerun", monkeypatch, rerun=True) == plain
    assert len(set(plain[4][5:12])) == 1 and plain[4][5] == 8, "held from trial 5"


# --- a rerun cut short ----------------------------------------------------------------------------


def test_a_rerun_whose_first_trial_fails_before_258_sends_no_259(tmp_path, monkeypatch):
    """A rerun's first trial that fails before anything of it is strobed -- its start row cannot be
    written -- ends the run with no `CALIBRATION_START`, and so no `CALIBRATION_END`: 259 never
    closes an epoch 258 did not open."""
    from wl_xcon.record import SessionRecord

    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch, _asked(12))
    started = SessionRecord.trial_start

    def failing(record, position, **given):
        if position.trial_in_run == 0:
            raise RuntimeError("the start row could not be written")
        return started(record, position, **given)

    monkeypatch.setattr(SessionRecord, "trial_start", failing)
    codes = session.card.codes
    began = len(codes)
    try:
        _ran(session, _task(tmp_path))
    except (RuntimeError, SystemExit):
        pass
    codes = codes[began:]
    assert codes.count(TRIAL_END) == 12, "the task's 12, then the rerun's first failed"
    assert codes.count(CALIBRATION_START) == codes.count(CALIBRATION_END) == 0


def test_a_command_held_for_dots_a_run_never_came_back_from_is_not_carried_on(
        tmp_path, monkeypatch):
    """A block moved while the dots run is held for their end; the run is stopped by Ctrl-C among
    them, so it never comes back. The session's next run starts where its plan starts, and the
    move held for the run before is not carried out in it."""
    from wl_xcon.link import NextBlock

    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    hook = _asked(12)
    state = {"moved": False}

    def cut(session, where):
        out = list(hook(session, where))
        block = session._block
        if where == "drain" and block is not None and block.aside:
            dots = len(_aside(_lines(tmp_path)))
            if dots == 2 and not state["moved"]:
                state["moved"] = True
                out.append(NextBlock(JAKE))
            elif dots == 4:
                raise KeyboardInterrupt
        return out

    session.link.hook = cut
    task = _task(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        _ran(session, task)
    assert state["moved"] and session._after_dots
    session.link.hook = None
    session.stopped_because = ""
    _ran(session, task)
    assert session._after_dots == []
    lines = _lines(tmp_path, 2)
    assert [line["block"] for line in lines] == ["Crowd"] * 40 + ["Tail"] * 4
    assert not [row for row in _rows(tmp_path, "controls.jsonl")
                if row.get("kind") == "next_block"]


def test_the_console_counts_the_reruns_rewards_as_it_runs(tmp_path, monkeypatch):
    """The console's frame counts the rewards of the dots shown so far and their fluid, as the
    block's does: at each of the rerun's boundaries, what its trial lines say was paid."""
    _count_played(monkeypatch)
    session = _calibrated(tmp_path, monkeypatch)
    hook = _asked(12)
    seen = []

    def watch(session, where):
        block = session._block
        if where == "drain" and block is not None and block.aside:
            aside = _aside(_lines(tmp_path))
            frame = session.eye_frame
            seen.append((frame.rewards, frame.ml, sum(1 for line in aside if line["fluid_ml"] > 0),
                         sum(line["fluid_ml"] for line in aside)))
        return hook(session, where)

    session.link.hook = watch
    _ran(session, _task(tmp_path))
    assert seen and seen[-1][2] > 0
    for rewards, ml, paid, fluid in seen:
        assert rewards == paid and ml == pytest.approx(fluid)
