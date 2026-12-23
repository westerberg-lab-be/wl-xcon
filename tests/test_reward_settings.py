"""Reward settings and task amounts changed between trials (XC-451; the reward structure plan's
Task 8; its design's §6, §7, §9 and §16, item 7, approved by the PI 2026-12-19).

- **Item 7, `Session.set`**: a reward setting (`declarations.is_reward_setting`: a size's
  multiple, amount, form, groups, gap or delay; a rule's N, K, T or list) is checked by its type
  guard and `sizes.check_setting` while the person is looking, a task's own amount past its
  maximum refused with the bounded sentence, then staged, as a bounded change is, and applied at
  the next trial boundary (`_apply_staged`, off the list by item 13), never inside a trial.
- Each applied change has its `parameter_changes.jsonl` row (`was`, `now`, `by`, the first trial),
  and a task amount's carries `departs_from_task: true` and marks the session from that trial on
  (`Session.task_amounts_changed_from`), for the rest of the session.
- REW-11 extended (the design's §6): a reward setting is never drawn, factored, staircased,
  carried by a run's starting values (a preset), reverted or handed back.
- On the Python loop a delay is refused naming the Rust engine (the controller's ruling F5); with
  the engine flag set, a delay past 10 s is warned and applied, never refused for its length.
- A resume restores the reward settings and the mark (`Session.resume`, off the list by item 13).

The new names are imported inside each test, so that before they exist a test fails rather than
erroring at collection. Each session runs on the simulators, its task the reference detection
task with a reward declaration added: engine test material, run only in the simulator.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from test_change_log import VALUES, WALL_NOW, _Drained, _rows, _session, _spec
from test_eased import _right
from wl_xcon import resume
from wl_xcon.actor import Box
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.dio import Simulated as Card
from wl_xcon.link import ApplyMany, HandBack, Revert, SetForm, SetParameter, SetRange, Simulated
from wl_xcon.taskd import RunSpec, Session
from wl_xcon.welfare import Simulated as Pump

JAKE = Box("jake")
TASK = Path("tasks/fixation_detection.py")
#: The task the session's spec names: none, as a `wlx taskd` session's, each run naming its own.
NO_TASK = dict(task="", trials=0, values={})


def _limits() -> Bounds:
    """A chair rig's animal: its usual size, a jackpot and a big size, each in mL with its
    maximum, the out-of-cage ceiling and the daily floor."""
    return Bounds(
        subject="A",
        ceilings={
            "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
            "jackpot": Ceiling(value=0.35, maximum=0.50, unit="mL"),
            "reward_big": Ceiling(value=0.25, maximum=0.40, unit="mL"),
            "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


#: A plan whose one block, `b`, a schedule's list names.
PLANNED = ", plans={'p': Plan([Block('b', [Condition('near', {'target_x': 5.0}, target=2)])])}"


def _task(folder: Path, rewards: str, extra: str = PLANNED, name: str = "declared.py") -> str:
    """The reference detection task declaring `rewards` (Python source of a `Rewards`), with
    `extra` (source of more `dataclasses.replace` fields) beside it: by default a plan."""
    from _sessions import fixture_text

    text = fixture_text(TASK.stem) + (
        "\nimport dataclasses as _dataclasses\n"
        "from wl_xcon.task import (Block, ByChance, BySchedule, ByStreak, Condition, Factorial,\n"
        "                          Plan, Rewards, Size, Staircase, Uniform)\n"
        f"TASK = _dataclasses.replace(TASK, rewards={rewards}{extra})\n")
    path = folder / name
    path.write_text(text)
    return str(path)


#: The animal's sizes: `reward_correct` its default, `reward_big` twice it, and `jackpot`; a
#: chance, a streak and a schedule of each kind, none of which picks in a short run.
ANIMAL = ("Rewards('animal', (Size('reward_correct'), Size('reward_big', base='reward_correct', "
          "multiple=2.0), Size('jackpot')), 'reward_correct', (ByChance('lucky', 'jackpot', 1000), "
          "ByStreak('run', 'reward_big', 1000), BySchedule('nth', 'jackpot', every=1000), "
          "BySchedule('timed', 'jackpot', every_s=100000.0), BySchedule('listed', 'jackpot', "
          "trials={'b': (900,)})))")
#: The animal's sizes again, every trial paying `reward_big` (a chance of 1 in 1).
BIG = ("Rewards('animal', (Size('reward_correct'), Size('reward_big', base='reward_correct', "
       "multiple={multiple})), 'reward_correct', (ByChance('big', 'reward_big', 1),))")
#: The task's own amount: `reward_correct` at 0.20 mL, under the animal's 0.40 mL maximum.
OWN = "Rewards('task', (Size('reward_correct', ml=0.2),), 'reward_correct', ({rules}))"


def _opened(tmp_path, link=None, **over) -> Session:
    """A `wlx taskd` session on the simulators whose animal gets every trial right."""
    session = _session(_spec(tmp_path, bounds=_limits(), **{**NO_TASK, **over}), link,
                       service=True)
    session.world = lambda trial, values, index: _right(values)
    return session


def _run(session: Session, task: str, trials: int, **values) -> None:
    session.run(RunSpec(task=task, trials=trials, seed=2, values={**VALUES, **values}))


def _changes(session: Session, prefix: str = "reward") -> list[dict]:
    if not (session.directory / "parameter_changes.jsonl").exists():
        return []
    return [row for row in _rows(session, "parameter_changes.jsonl")
            if row["name"].startswith(prefix)]


def _paid(session: Session) -> dict[int, float]:
    """What each trial paid, by its number."""
    return {line["trial_number"]: line["fluid_ml"] for line in _rows(session, "trials.jsonl")}


def _refused(session: Session) -> dict[str, str]:
    return {name: why for name, _, why in session.refusals}


def _set(*pairs) -> list:
    return [SetParameter(name=name, value=value, by=JAKE) for name, value in pairs]


# --- checked when offered, applied at the next boundary ------------------------------------------


#: Each reward setting a person may set, and a value its rule takes.
TAKEN = (
    ("reward:reward_big:multiple", 3.0),
    ("reward:reward_correct:form", "pour"),
    ("reward:reward_correct:groups", 1.0),
    ("reward:reward_correct:gap_s", 0.5),
    ("reward:reward_correct:delay_s", 0.0),
    ("reward:rule:lucky:one_in", 500.0),
    ("reward:rule:run:after", 400.0),
    ("reward:rule:nth:every", 300.0),
    ("reward:rule:timed:every_s", 50000.0),
    ("reward:rule:listed:trials:b", "800 850"),
)
#: Each it refuses, and the words of the sentence saying why.
REFUSED = (
    ("reward:reward_big:multiple", 0.0, "a finite number above 0"),
    ("reward:reward_big:multiple", math.inf, "a finite number above 0"),
    ("reward:reward_correct:form", "drip", "a form is the word"),
    ("reward:reward_correct:groups", 0.0, "a whole number, 1 or more"),
    ("reward:reward_correct:gap_s", -1.0, "a finite number, 0 or more"),
    ("reward:rule:lucky:one_in", 2.5, "a whole number, 1 or more"),
    ("reward:rule:run:after", 0.0, "a whole number, 1 or more"),
    ("reward:rule:nth:every", -3.0, "a whole number, 1 or more"),
    ("reward:rule:timed:every_s", math.nan, "a finite number, 0 or more"),
    ("reward:rule:listed:trials:b", "3 x", "each place is a whole number"),
    ("reward:reward_nope:form", "pour", "names no size this task declares"),
    ("reward:rule:lucky:after", 3.0, "is no setting of rule 'lucky'"),
    ("reward:reward_correct:multiple", 2.0, "is no setting of size 'reward_correct'"),
    ("reward:reward_big:multiple", True, "takes a number or a word"),
)


def test_each_reward_setting_is_checked_when_offered_and_applied_at_the_next_boundary(tmp_path):
    """Item 7: each reward setting a person offers is checked as it is offered -- refused with
    the sentence saying why, nothing staged, or staged -- and applied at the next boundary, where
    the trial's size table is built from it. Offered before trial 2, each first applies to trial
    2: its row says so, with `was` the value in force (the task's), `now`, and who; the card the
    console shows lists it at its new value; a multiple that caps its size is accepted with the
    cap's warning on the changes feed."""
    from wl_xcon import sizes

    task = _task(tmp_path, ANIMAL)
    offered = [SetParameter(name=name, value=value, by=JAKE) for name, value, _ in REFUSED]
    offered += _set(*TAKEN)
    session = _opened(tmp_path, _Drained({1: offered}))
    _run(session, task, 3)

    refused = [(name, why) for name, _, why in session.refusals]
    assert len(refused) == len(REFUSED)
    for (name, _, words), (refused_name, why) in zip(REFUSED, refused):
        assert refused_name == name and words in why, (name, why)
        assert "reward_big is capped" not in why

    rows = _changes(session)
    assert [(row["name"], row["now"]) for row in rows] == [
        (name, int(value) if isinstance(value, float) and name.split(":")[-1] in (
            "groups", "one_in", "after", "every") else value) for name, value in TAKEN]
    defaults = sizes.defaults(session._rewards())
    for row in rows:
        assert (row["kind"], row["trial_number"], row["run"], row["by"]) == (
            "set", 2, 0, {"kind": "box", "name": "jake"}), row
        assert row["was"] == defaults[row["name"]], row
        assert row["meaning"] is None and "departs_from_task" not in row
        assert isinstance(row["sequence"], int) and row["event_code"] is not None
    # The whole numbers are applied whole, as the record writes them.
    assert all(isinstance(row["now"], int) for row in rows
               if row["name"].split(":")[-1] in ("groups", "one_in", "after", "every"))
    assert session.reward_settings() == {row["name"]: row["now"] for row in rows}
    # The table of trial 2 on was built from them: reward_big at 3 times 0.15, capped at 0.40.
    big = session.table.sizes["reward_big"]
    assert (big.multiple, big.capped, big.ml) == (3.0, True, 0.4)
    capped = ("reward_big is capped at its maximum, 0.40 mL: 2.7 times reward_correct, not the 3 "
              "times set.")
    assert any(kind == "warning" and said == capped for kind, _, _, said in session.controls)
    # The console's card lists each setting at its value in force, in its own section.
    from wl_xcon.link import REWARD_SETTINGS

    cards = {row[0]: row for row in session.parameters if row[17] == REWARD_SETTINGS}
    assert set(cards) == set(defaults)
    for name, value in session.reward_settings().items():
        assert cards[name][4] == value and cards[name][18] is True, name
    assert cards["reward:reward_big:multiple"][5] is False


def test_a_base_change_applies_at_the_next_boundary_never_inside_a_trial(tmp_path):
    """Every trial pays `reward_big`, twice `reward_correct`. The base lowered to 0.10 mL and the
    multiple to 1.5, both offered before trial 3, apply from trial 4: trial 3, under way as they
    were offered, pays the old 0.30 mL, and trial 4 on pays 0.15 mL. Each row names trial 4."""
    task = _task(tmp_path, BIG.format(multiple=2.0))
    session = _opened(tmp_path, _Drained({3: _set(("reward_correct", 0.10),
                                                  ("reward:reward_big:multiple", 1.5))}))
    _run(session, task, 5)

    paid = _paid(session)
    assert [round(paid[n], 9) for n in (1, 2, 3, 4, 5)] == [0.3, 0.3, 0.3, 0.15, 0.15]
    rows = [row for row in _rows(session, "parameter_changes.jsonl") if row["kind"] == "set"]
    assert [(row["name"], row["was"], row["now"], row["trial_number"]) for row in rows] == [
        ("reward_correct", 0.15, 0.10, 4), ("reward:reward_big:multiple", 2.0, 1.5, 4)]


def test_a_persons_task_amount_past_the_maximum_is_refused_and_nothing_moves(tmp_path):
    """Item 7 (§9): a person's task amount past the animal's maximum is refused while they are
    looking, with the bounded sentence, and nothing moves: nothing staged or applied, no row, no
    mark, and every trial pays the task's 0.20 mL. One at the maximum is taken."""
    task = _task(tmp_path, OWN.format(rules=""))
    session = _opened(tmp_path, _Drained({1: _set(("reward:reward_correct:ml", 0.5))}))
    _run(session, task, 3)

    assert _refused(session) == {"reward:reward_correct:ml": (
        "reward_correct may not exceed 0.4 mL for A (asked for 0.5); the previous value stands")}
    assert _changes(session) == []
    assert session.reward_settings() == {} and session.staged == ()
    assert session.task_amounts_changed_from is None
    assert [round(ml, 9) for ml in _paid(session).values()] == [0.2, 0.2, 0.2]

    again = _opened(tmp_path / "again", _Drained({1: _set(("reward:reward_correct:ml", 0.4))}))
    _run(again, task, 3)
    assert _refused(again) == {}
    assert [round(ml, 9) for ml in _paid(again).values()] == [0.2, 0.4, 0.4]


def test_a_task_amount_change_marks_the_session_from_its_trial_and_stays_after_setting_it_back(
        tmp_path):
    """§9: a person's change to a task amount marks the session from the first trial it applies
    to (`task_amounts_changed_from`), and its row carries `departs_from_task: true`. Set back to
    the task's own amount, the mark stays, for the rest of the session, a later run included."""
    task = _task(tmp_path, OWN.format(rules=""))
    session = _opened(tmp_path, _Drained({2: _set(("reward:reward_correct:ml", 0.3)),
                                          4: _set(("reward:reward_correct:ml", 0.2))}))
    _run(session, task, 6)

    assert session.task_amounts_changed_from == 3
    rows = _changes(session)
    assert [(row["was"], row["now"], row["trial_number"], row["departs_from_task"])
            for row in rows] == [(0.2, 0.3, 3, True), (0.3, 0.2, 5, True)]
    paid = _paid(session)
    assert [round(paid[n], 9) for n in range(1, 7)] == [0.2, 0.2, 0.3, 0.3, 0.2, 0.2]

    _run(session, task, 2)
    assert session.task_amounts_changed_from == 3
    assert session.run_index == 1


def test_lowering_any_size_or_setting_is_never_refused_for_being_a_reward_change(tmp_path):
    """§7: lowering is never blocked. `reward_big`, three times `reward_correct`, is capped at its
    0.40 mL maximum and warned; the base lowered to 0.10 mL clears the cap and its warning at the
    next boundary (the controller's ruling F35: the path, not the piece). Lowering the multiple, a
    rule's counts and a task's own amount is taken too, none refused."""
    from wl_xcon import sizes

    task = _task(tmp_path, BIG.format(multiple=3.0))
    session = _opened(tmp_path, _Drained({2: _set(("reward_correct", 0.10)),
                                          4: _set(("reward:reward_big:multiple", 2.5))}))
    _run(session, task, 5)

    assert _refused(session) == {}
    paid = _paid(session)
    assert [round(paid[n], 9) for n in range(1, 6)] == [0.4, 0.4, 0.3, 0.3, 0.25]
    rewards = session._rewards()
    assert session.table.sizes["reward_big"].capped is False
    assert sizes.warnings(session.table, rewards, session.welfare.bounds) == ()

    own = _task(tmp_path, OWN.format(rules="ByChance('lucky', 'reward_correct', 10), "
                                           "ByStreak('run', 'reward_correct', 5)"), name="own.py")
    lowered = _opened(tmp_path / "own", _Drained({1: _set(
        ("reward:reward_correct:ml", 0.05), ("reward:rule:lucky:one_in", 2.0),
        ("reward:rule:run:after", 1.0), ("reward:reward_correct:ml", 0.0))}))
    _run(lowered, own, 3)
    assert _refused(lowered) == {}
    assert [row["now"] for row in _changes(lowered)] == [0.05, 2, 1, 0.0]
    assert [round(ml, 9) for ml in _paid(lowered).values()] == [0.2, 0.0, 0.0]


# --- never drawn, factored, staircased, preset, reverted or handed back --------------------------


def test_a_reward_setting_is_refused_as_a_draw_factor_staircase_preset_revert_and_hand_back(
        tmp_path):
    """REW-11 extended (the design's §6): a task drawing, factoring or staircasing a reward
    setting is refused at the run's start; a run started with one among its values (a preset, or
    an assignment's carried values) is refused before it starts; a person's draw or range of one,
    and an apply of several holding one, is refused; a hand-back of one is refused; a revert never
    carries one -- it reverts the task's settings and leaves the reward setting as it stands, and
    one naming the reward setting's own change has nothing to revert, nor one offered with a
    reward setting staged ahead of it."""
    name = "reward:reward_big:multiple"
    near = "[Condition('near', {'target_x': 5.0}, target=2)]"
    giving = {
        "draw": f", draws={{{name!r}: Uniform(1.5, 2.5, repeat='same')}}" + PLANNED,
        "factor": (f", plans={{'p': Plan([Block('b', {near}, factorial=Factorial("
                   f"{{{name!r}: (1.5, 2.5)}}))])}}"),
        "staircase": (f", plans={{'p': Plan([Block('b', {near}, staircase=Staircase({name!r}, "
                      f"levels=(2.5, 1.5)))])}}"),
    }
    for kind, extra in giving.items():
        task = _task(tmp_path, ANIMAL, extra, name=f"{kind}.py")
        session = _opened(tmp_path / kind)
        with pytest.raises(SystemExit, match=r"a reward setting, which a person sets between"):
            _run(session, task, 2)
        assert session.run_index is None, kind

    task = _task(tmp_path, ANIMAL)
    preset = _opened(tmp_path / "preset")
    with pytest.raises(SystemExit) as stopped:
        _run(preset, task, 2, **{name: 3.0})
    assert str(stopped.value) == (
        f"task refused, run not started: {name!r} is a reward setting, which a person sets "
        f"between trials; a run's starting values never carry one (REW-11)")
    assert preset.run_index is None and preset.reward_settings() == {}

    script = {
        1: _set(("fix_hold", 0.4), (name, 3.0)),
        3: [HandBack(name=name, by=JAKE),
            SetRange(name=name, numbers={"low": 1.0, "high": 2.0}, by=JAKE),
            SetForm(name=name, shape="uniform", numbers={"low": 1.0, "high": 2.0}, by=JAKE),
            ApplyMany(changes=(SetParameter(name="fix_hold", value=0.35, by=JAKE),
                               SetParameter(name=name, value=2.5, by=JAKE)), cid="c1", by=JAKE)],
        5: [Revert(change=2, by=JAKE)],
        6: [Revert(change=0, by=JAKE)],
        # A reward setting staged ahead of a revert is not held, so the revert hands none back.
        7: [*_set((name, 2.5)), Revert(change=0, by=JAKE)],
    }
    session = _opened(tmp_path / "live", _Drained(script))
    _run(session, task, 8)

    held = "it is a reward setting, which a person sets between trials"
    assert [(refused, why) for refused, _, why in session.refusals] == [
        (name, f"{name!r} is not handed back: {held} and never hands back (REW-11)"),
        (name, f"the range of {name!r} is not changed: {held}, which is never drawn (REW-11)"),
        (name, f"{name!r} is not drawn as asked: {held}, which is never drawn (REW-11)"),
        ("fix_hold", f"'fix_hold' is refused with {name!r}, applied together with it, and none of "
                     f"them is staged"),
        (name, f"{name!r} is a reward setting, which a person sets between trials, sent alone "
               f"with its own Apply and never applied with other settings (REW-11); so none of "
               f"the 2 applied together is staged"),
        ("revert", "the revert to change 2 is refused, and none of it applies: the run holds now "
                   "what it held then, so there is nothing to revert"),
        ("revert", "the revert to the run's start is refused, and none of it applies: the run "
                   "holds now what it held then, so there is nothing to revert"),
    ]
    rows = [(row["kind"], row["name"], row["now"], row["change"], row["trial_number"])
            for row in _rows(session, "parameter_changes.jsonl")]
    # The revert to the run's start hands fix_hold back and leaves the reward setting standing.
    assert rows == [("set", "fix_hold", 0.4, 1, 2), ("set", name, 3.0, 2, 2),
                    ("revert", "fix_hold", None, 3, 7), ("set", name, 2.5, 4, 8)], rows
    assert session.reward_settings() == {name: 2.5}


# --- a delay past 10 s ---------------------------------------------------------------------------


def test_a_delay_past_10_s_set_from_the_console_is_warned_and_applied(tmp_path):
    """The PI's "No top, warn past 10 s", under the controller's ruling F5: on the Python loop a
    delay above 0 set from the console is refused naming the Rust engine's pacer, nothing staged;
    with the engine flag set, 12 s is taken, warned on the changes feed and carried on its change,
    and applied at the next boundary -- its row written, the trial's table paying it with its
    delay -- never refused for its length."""
    task = _task(tmp_path, ANIMAL)
    delay = "reward:reward_correct:delay_s"
    loop = _opened(tmp_path / "loop", _Drained({1: _set((delay, 12.0))}))
    _run(loop, task, 2)
    assert "Rust trial engine" in _refused(loop)[delay]
    assert _changes(loop) == [] and loop.reward_settings() == {}

    engine = _opened(tmp_path / "engine", _Drained({1: _set((delay, 12.0))}))
    engine.engine = True
    _run(engine, task, 3)
    assert _refused(engine) == {}
    warned = "reward_correct's delay is 12 s, past 10 s"
    assert any(kind == "warning" and said == warned for kind, _, _, said in engine.controls)
    (row,) = _changes(engine)
    assert (row["was"], row["now"], row["trial_number"]) == (0.0, 12.0, 2)
    assert engine.reward_settings() == {delay: 12.0}
    assert engine.table.named["reward_correct"].delay_s == 12.0
    assert engine._applied[delay][2] == (warned,)


# --- a resume --------------------------------------------------------------------------------------


def test_a_resume_restores_the_reward_settings(tmp_path):
    """Item 13 (`Session.resume` off the list): a stranded session's reward settings -- the last
    of each a person set, in any of its runs -- and the trial its task amounts were first changed
    from are read back from its change log (`resume.read`) and restored, so its next run pays as
    its last did, and its mark stands."""
    task = _task(tmp_path, OWN.format(rules="ByChance('lucky', 'reward_correct', 10),"))
    root = tmp_path / "first"
    first = _opened(root, _Drained({2: _set(("reward:reward_correct:ml", 0.18),
                                            ("reward:rule:lucky:one_in", 5.0)),
                                    6: _set(("reward:rule:lucky:one_in", 3.0),
                                            ("reward:reward_correct:ml", 0.19))}))
    _run(first, task, 3)
    _run(first, task, 3)
    held = {"reward:reward_correct:ml": 0.19, "reward:rule:lucky:one_in": 3}
    assert first.reward_settings() == held and first.task_amounts_changed_from == 3

    restoration = resume.read(first.directory, first.welfare.left_cage_wall_at)
    assert restoration.rewarded == held
    assert restoration.task_amounts_changed_from == 3
    again = Session(_spec(root, bounds=_limits(), **NO_TASK), card=Card(), pump=Pump(),
                    link=Simulated(), service=True)
    later = first.now() + 60.0
    again.wall_clock = lambda: WALL_NOW + later + again.now()
    again.world = lambda trial, values, index: _right(values)
    again.resume(restoration, by=JAKE, how="test")
    assert again.reward_settings() == held and again.task_amounts_changed_from == 3
    _run(again, task, 2)
    paid = [line["fluid_ml"] for line in _rows(again, "trials.jsonl")][-2:]
    assert [round(ml, 9) for ml in paid] == [0.19, 0.19]
    assert again.task_amounts_changed_from == 3
    assert json.loads((again.directory / "config.json").read_text())["subject"] == "A"


def test_a_reward_setting_carries_to_later_runs_of_its_own_task_only(tmp_path):
    """The PI's ruling R-D (2026-12-21, revising REW-11): a reward setting a person changes carries
    to later runs of the same task only, kept by the task's content hash. Task A's amount set to
    0.18 mL in its first run; task B, its own amount 0.10 mL under the same size's name, pays its
    own; A's next run pays 0.18 again. A resume reads them back by task: the last run's task's
    settings, and each task's by its hash."""
    a = _task(tmp_path, OWN.format(rules=""))
    b = _task(tmp_path, OWN.format(rules="").replace("ml=0.2", "ml=0.1"), name="other.py")
    name = "reward:reward_correct:ml"
    session = _opened(tmp_path / "s", _Drained({2: _set((name, 0.18))}))
    _run(session, a, 3)
    _run(session, b, 2)
    assert session.reward_settings() == {}
    _run(session, a, 2)
    assert [round(ml, 9) for ml in _paid(session).values()] == [
        0.2, 0.2, 0.18, 0.1, 0.1, 0.18, 0.18]
    assert session.reward_settings() == {name: 0.18}
    # Each run's start row records its task's own amounts as it starts.
    starts = [row for row in _rows(session, "runs.jsonl") if row.get("event") == "start"]
    assert [round(row["rewards"]["sizes"][0]["ml"], 9) for row in starts] == [0.2, 0.1, 0.18]

    restoration = resume.read(session.directory, session.welfare.left_cage_wall_at)
    assert restoration.rewarded == {name: 0.18}
    assert list(restoration.rewarded_by.values()) == [{name: 0.18}]


# --- the kiosk's room count ----------------------------------------------------------------------


def test_a_staged_reward_setting_counts_in_the_kiosks_room_before_it_applies(tmp_path):
    """The kiosk's room count reads the lane's table with what is staged over it (the controller's
    ruling F4), reward settings among them: a multiple raised through `Session.set` counts from
    the moment it is staged, before it applies, so the count is never too few."""
    import dataclasses

    from test_kiosk_doses import _lanes, _opened as _kiosk
    from test_kiosk_lanes import _bounds as _lane_bounds
    from wl_xcon.task import Rewards, Size

    cage, service = _kiosk(tmp_path)
    _lane_bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=3, unit="doses"), '
                               '"reward_big": Ceiling(value=0, maximum=8, unit="doses")')
    (a,) = _lanes(service, cage, "ab01")
    declared = Rewards("animal", (Size("reward_correct"),
                                  Size("reward_big", base="reward_correct", multiple=2.0)),
                       "reward_correct")
    a.rewards = declared
    a.session._task = dataclasses.replace(a.session._task, rewards=declared)

    assert service.kiosk._pays("ab01") == 2
    a.session.set("reward:reward_big:multiple", 3.0, by=JAKE)
    assert service.kiosk._pays("ab01") == 3
