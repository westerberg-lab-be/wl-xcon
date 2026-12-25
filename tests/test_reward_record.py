"""Each reward's size, why and cap on the trial line, and the declaration on the run's start row
(XC-451; the reward structure plan's Task 9; its design's §5, §13, §14 and §20, approved by the PI
2026-12-19).

- **Every trial line** gains `reward_sizes` (the label, `"animal"` or `"task"`), `rewards` (one
  entry per reward the trial paid, in order, `sizes.Entry.as_record`), `task_amounts_changed`
  (true from the first trial a person's change to a task's own amount applied to, absent before)
  and `pour_wait_s` (how long the trial's start waited for the pour, the plan's Task 12: 0.0 on a
  rig whose simulated pump pours at once; null on a kiosk lane's line). `params` never carries a
  size.
- **`fluid_ml` keeps its meaning**, the trial's whole commanded difference, and equals the sum of
  its `rewards[].ml` on every line (the controller's ruling F24: compared with
  `math.isclose(abs_tol=1e-9)`). A hand reward is never a trial's (ruling F2); a kiosk lane's line
  carries its doses (ruling F3).
- **The run's start row** records the declaration: its kind, every size with its amount, maximum,
  base and multiple, form and delay, and the rules with their settings in force.
- **wl-xpreproc reads the lines the fuzzer's sessions write** (`tools/fuzz_sessions.py`) through
  its own reader, with no problem, each new field there (`WLX_REQUIRE_PREPROC`).

Each session runs on the simulators, its task the reference detection task with a reward
declaration added: engine test material, run only in the simulator.
"""

from __future__ import annotations

import json
import math
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

import _cage
from test_eased import BREAK, JAKE, _Drained, _missed, _right, _rows, _session, _spec
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.link import SetParameter

ROOT = Path(__file__).resolve().parents[1]
TASK = ROOT / "tasks" / "fixation_detection.py"
FUZZER = ROOT / "tools" / "fuzz_sessions.py"
#: `sizes.Entry.as_record`'s keys (the design's §13), as the line writes every map: sorted.
KEYS = sorted(["size", "kind", "why", "ml", "uncapped_ml", "exact_ml", "capped", "doses", "form",
               "groups", "gap_s", "delay_s", "at"])
#: The saccade onto the target in the reference task, which a declaration here may make pay too.
SACCADE = 'On(SaccadeTo("target"), "verify", do=[Mark(4098)])'


def _limits() -> Bounds:
    """A chair rig's animal: its usual size, a small one, a jackpot and a big size, each in mL
    with its maximum, the out-of-cage ceiling and the daily floor."""
    return Bounds(
        subject="A",
        ceilings={
            "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
            "reward_small": Ceiling(value=0.05, maximum=0.10, unit="mL"),
            "jackpot": Ceiling(value=0.35, maximum=0.50, unit="mL"),
            "reward_big": Ceiling(value=0.25, maximum=0.40, unit="mL"),
            "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def _task(folder: Path, rewards: str, *, saccade_pays: str | None = None,
          block: int | None = None, name: str = "declared.py") -> Path:
    """The reference detection task declaring `rewards` (Python source of a `Rewards`), its
    saccade onto the target also paying `saccade_pays` where one is named, and, with `block`, a
    plan `p` of one block `b` of that many trials, its conditions `near` and `far`."""
    text = TASK.read_text()
    if saccade_pays is not None:
        assert text.count(SACCADE) == 1
        text = text.replace(SACCADE, SACCADE.replace(
            "do=[Mark(4098)]", f'do=[Mark(4098), Reward("{saccade_pays}")]'))
    text += ("\nimport dataclasses as _dataclasses\n"
             "from wl_xcon.task import (Block, ByChance, ByCondition, BySchedule, ByStreak,\n"
             "                          Condition, Plan, Rewards, Size)\n"
             f"TASK = _dataclasses.replace(TASK, rewards={rewards}")
    if block is not None:
        text += (", plans={'p': Plan([Block('b', [Condition('near', {'target_x': 5.0}, target=1), "
                 f"Condition('far', {{'target_x': 12.0}}, target=1)], trials={block})])}}")
    text += ")\n"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text)
    return path


def _opened(tmp_path: Path, path: Path, *, trials: int, world=None, link=None, **over):
    return _session(_spec(tmp_path, path, trials=trials, bounds=_limits(), **over), link,
                    world=world or (lambda trial, values, index: _right(values)))


def _lines(session) -> list[dict]:
    return _rows(session, "trials.jsonl")


def _start(session, run: int = 0) -> dict:
    return next(row for row in _rows(session, "runs.jsonl")
                if row["event"] == "start" and row["run"] == run)


def _summed(line: dict) -> float:
    return math.fsum(entry["ml"] for entry in line["rewards"])


# --- every line: the label, and each paid reward in order -----------------------------------------


def test_every_line_carries_the_label_and_each_paid_reward_in_order(tmp_path):
    """§13: a right trial pays `reward_small` as the animal's eyes land on the target, then
    `reward_correct` (or the jackpot its rule picked under that name) as it holds there; its line's
    `rewards` holds both, in that order, each `Entry.as_record`'s keys and the wall instant it was
    asked at; a missed trial's holds none. Every line carries the label and `pour_wait_s` (0.0: the
    simulated pump pours at once), and no `task_amounts_changed` in a session nobody changed a
    task's amount in. A hand reward given between runs is in `controls.jsonl`, never in the next
    trial's `rewards` (ruling F2).
    In a task's own sizes, the label is `"task"`, and from the first trial a person's change to
    its amount applied to, every line says `task_amounts_changed: true`."""
    animal = _task(tmp_path / "animal", "Rewards('animal', (Size('reward_correct'), "
                   "Size('reward_small'), Size('jackpot')), 'reward_correct', "
                   "(ByChance('lucky', 'jackpot', 2),))", saccade_pays="reward_small")

    def world(trial, values, index):
        return _missed(values) if index % 3 == 2 else _right(values)

    session = _opened(tmp_path / "a", animal, trials=9, world=world)
    session.run()

    lines = _lines(session)
    assert [line["outcome"] for line in lines] == ["correct", "correct", "no_response"] * 3
    seen = set()
    for line in lines:
        assert line["reward_sizes"] == "animal", line
        assert "pour_wait_s" in line and line["pour_wait_s"] == 0.0, line
        assert "task_amounts_changed" not in line, line
        for entry in line["rewards"]:
            assert list(entry) == KEYS, entry
            assert entry["kind"] == "animal" and entry["capped"] is False, entry
            assert (entry["doses"], entry["form"], entry["groups"]) == (None, "pour", []), entry
        if line["outcome"] == "no_response":
            assert line["rewards"] == [] and line["fluid_ml"] == 0.0, line
            continue
        first, second = line["rewards"]
        assert (first["size"], first["why"], first["ml"]) == ("reward_small", "named", 0.05)
        assert (second["size"], second["why"], second["ml"]) in (
            ("reward_correct", "default", 0.15), ("jackpot", "chance 1 in 2", 0.35)), second
        seen.add(second["size"])
        assert first["at"] <= second["at"], line
        assert line["last_reward_at"] == second["at"], line
    assert seen == {"reward_correct", "jackpot"}

    # A hand reward between runs: its row says so, and the next run's first line holds only what
    # that trial paid.
    session.service, session.phase = True, "between_runs"
    session._manual_reward(JAKE, 1, held=False)
    session.run()
    (hand,) = [row for row in _rows(session, "controls.jsonl") if row["kind"] == "reward"]
    assert hand["ml"] == 0.15
    later = [line for line in _lines(session) if line["run"] == 1]
    assert later and all(entry["why"] != "hand" for line in later for entry in line["rewards"])
    assert [entry["size"] for entry in later[0]["rewards"]][0] == "reward_small"

    # The task's own sizes: the label, and the mark from the trial a change to its amount applied to.
    own = _task(tmp_path / "own", "Rewards('task', (Size('reward_correct', ml=0.2),), "
                "'reward_correct')")
    changed = _opened(tmp_path / "b", own, trials=5, link=_Drained({2: [SetParameter(
        name="reward:reward_correct:ml", value=0.3, by=JAKE)]}))
    changed.run()
    lines = _lines(changed)
    assert [line["reward_sizes"] for line in lines] == ["task"] * 5
    assert [line.get("task_amounts_changed") for line in lines] == [None, None, True, True, True]
    assert ["task_amounts_changed" in line for line in lines] == [False, False, True, True, True]
    assert [[(e["size"], e["kind"], e["ml"]) for e in line["rewards"]] for line in lines] == (
        [[("reward_correct", "task", 0.2)]] * 2 + [[("reward_correct", "task", 0.3)]] * 3)


def test_a_kiosk_lanes_line_carries_its_doses(tmp_path):
    """The controller's ruling F3: a kiosk lane's line carries the label and the entry its charge
    paid, in whole doses at the cage's calibration, and its `fluid_ml` is their sum -- a dose
    charged that the pump then raised on among them, since it is charged whatever the pump did."""
    from test_kiosk_doses import _earn, _lanes, _opened as _kiosk
    from test_kiosk_lanes import _bounds as _lane_bounds

    cage, service = _kiosk(tmp_path)
    _lane_bounds(cage, "ab01", '"reward_correct": Ceiling(value=2, maximum=3, unit="doses")')
    (a,) = _lanes(service, cage, "ab01")

    _earn(service, "ab01")

    (line,) = [line for line in _rows(a.session, "trials.jsonl") if line.get("kind") != "gap"]
    assert line["reward_sizes"] == "animal" and line["pour_wait_s"] is None
    (entry,) = line["rewards"]
    assert list(entry) == KEYS
    assert (entry["size"], entry["doses"], entry["groups"]) == ("reward_correct", 2, [2])
    assert math.isclose(entry["ml"], 2 * _cage.ML_PER_DOSE, abs_tol=1e-12)
    assert math.isclose(line["fluid_ml"], entry["ml"], abs_tol=1e-9)

    # The pump raises at a lane's first dose, after the kiosk charged it: the trial's line holds
    # the dose it was charged.
    from test_kiosk_binding import _jump, _kiosk as _cage_kiosk, _lanes as _cage_lanes
    from test_kiosk_faults import _cage_with, _rows_of, _until_paused

    cage = _cage_with(tmp_path / "raised", None)
    service = _cage_kiosk(cage)
    (lane,) = _cage_lanes(service, cage, "ab01")
    deliver, asked = cage.pump.deliver, []

    def once(ml: float) -> None:
        asked.append(ml)
        if len(asked) == 1:
            raise _cage.PumpFault(_cage.PUMP_STALLED)
        deliver(ml)

    cage.pump.deliver = once
    _jump(cage, 5.0)
    _until_paused(service, cage, 20.0)
    (raised,) = [line for line in _rows_of(lane) if line.get("kind") != "gap"
                 and line["fluid_ml"] > 0]
    assert len(asked) == 1 and len(raised["rewards"]) == 1, raised
    assert math.isclose(raised["fluid_ml"], _summed(raised), abs_tol=1e-9), raised
    assert math.isclose(raised["fluid_ml"], lane.session.welfare.commanded, abs_tol=1e-9)


# --- fluid_ml is the sum of rewards[].ml ----------------------------------------------------------


#: Every rule in play: a condition's size, a block's list, a chance, a streak, an every-Nth and a
#: timed schedule, each picking among four sizes, one of them capped (three times 0.15 mL against
#: a 0.40 mL maximum).
EVERY_RULE = (
    "Rewards('animal', (Size('reward_correct'), Size('reward_small'), Size('jackpot'), "
    "Size('reward_big', base='reward_correct', multiple=3.0)), 'reward_correct', ("
    "ByCondition('far', {'far': 'reward_small'}), "
    "BySchedule('listed', 'reward_big', trials={'b': (2, 5, 40)}), "
    "ByChance('lucky', 'jackpot', 9), "
    "ByStreak('run', 'reward_big', 6), "
    "BySchedule('nth', 'jackpot', every=7), "
    "BySchedule('timed', 'jackpot', every_s=30.0)))")
#: The `why` each rule gives, the chance's after a person set it 1 in 4, and the default's.
WHYS = {"condition far", "schedule list", "chance 1 in 9", "chance 1 in 4", "streak of 6",
        "schedule every 7", "schedule every 30 s", "default", "named"}


def test_fluid_ml_equals_the_sum_of_rewards_ml_on_every_line(tmp_path):
    """§13 and §17: a 500-trial simulated session with every rule in play, the saccade paying
    `reward_small` too, and a person changing the base and a rule's count as it goes: on every
    line `fluid_ml` -- the trial's whole commanded difference -- equals the sum of its
    `rewards[].ml` (ruling F24), every rule's `why` is seen, a capped entry records its uncapped
    amount beside it, and the session's whole commanded fluid is every line's rewards summed."""
    path = _task(tmp_path, EVERY_RULE, saccade_pays="reward_small", block=500)
    draw = random.Random(11)
    fates = [draw.random() for _ in range(600)]

    def world(trial, values, index):
        fate = fates[index]
        return (BREAK if fate < 0.1 else _missed(values) if fate < 0.25 else _right(values))

    link = _Drained({120: [SetParameter(name="reward_correct", value=0.1, by=JAKE)],
                     300: [SetParameter(name="reward:rule:lucky:one_in", value=4.0, by=JAKE)]})
    session = _opened(tmp_path / "s", path, trials=500, world=world, plan="p", link=link)
    session.run()

    lines = _lines(session)
    assert len(lines) == 500
    whys, capped = set(), []
    for line in lines:
        assert math.isclose(line["fluid_ml"], _summed(line), abs_tol=1e-9), line
        assert line["reward_sizes"] == "animal"
        whys |= {entry["why"] for entry in line["rewards"]}
        capped += [entry for entry in line["rewards"] if entry["capped"]]
    assert whys == WHYS, whys
    assert capped and all(entry["size"] == "reward_big" and entry["ml"] == 0.4
                          and math.isclose(entry["uncapped_ml"], 0.45, abs_tol=1e-12)
                          for entry in capped if entry["uncapped_ml"] > 0.4)
    assert math.isclose(session.welfare.commanded,
                        math.fsum(_summed(line) for line in lines), abs_tol=1e-9)
    assert math.isclose(math.fsum(session.welfare.pump.delivered),
                        math.fsum(_summed(line) for line in lines), abs_tol=1e-9)


# --- params never carries a size --------------------------------------------------------------------


def test_params_never_carries_a_size(tmp_path):
    """§13: a trial's `params` is its task's settings, never a size: not the name of a size the task
    declares or the animal's limits hold, and no reward setting, whatever a person set -- a size's
    value, a multiple, a rule's count -- and whatever the trial paid. Each is on the line's
    `rewards` and in `parameter_changes.jsonl`."""
    path = _task(tmp_path, EVERY_RULE, block=8)
    link = _Drained({2: [SetParameter(name="reward_correct", value=0.2, by=JAKE),
                         SetParameter(name="reward:reward_big:multiple", value=1.5, by=JAKE),
                         SetParameter(name="reward:rule:lucky:one_in", value=2.0, by=JAKE)]})
    session = _opened(tmp_path / "s", path, trials=8, plan="p", link=link)
    session.run()

    sizes = set(session.spec.bounds.ceilings) - {"out_of_cage"}
    lines = _lines(session)
    assert len(lines) == 8 and all(line["rewards"] for line in lines)
    for line in lines:
        assert not sizes & set(line["params"]), line["params"]
        assert not [name for name in line["params"] if name.startswith("reward")], line["params"]
    assert {entry["size"] for line in lines for entry in line["rewards"]} >= {"reward_small"}
    assert [row["name"] for row in _rows(session, "parameter_changes.jsonl")] == [
        "reward_correct", "reward:reward_big:multiple", "reward:rule:lucky:one_in"]


# --- the run's start row ----------------------------------------------------------------------------


def test_the_start_row_records_the_whole_declaration(tmp_path):
    """§13: the run's start row records the declaration -- its kind and default, each size with its
    amount at the run's start (asked, after the cap, paid), its maximum and unit, its base and
    multiple where linked, its form and delay; and the rules, in order, each with what it picks and
    its settings in force, a person's over the task's. A run after a person's change records the
    values it starts with. A task declaring nothing records the animal's `reward_correct` alone; a
    task's own sizes record the task's amounts."""
    path = _task(tmp_path, EVERY_RULE, block=3)
    session = _opened(tmp_path / "s", path, trials=3, plan="p", link=_Drained({2: [
        SetParameter(name="reward:rule:nth:every", value=11.0, by=JAKE),
        SetParameter(name="reward_correct", value=0.1, by=JAKE)]}))
    session.run()

    pour = {"form": "pour", "groups": [], "gap_s": 0.0, "delay_s": 0.0, "doses": None}

    def size(name, ml, maximum, *, asked=None, capped=False, base=None, multiple=None):
        return {"size": name, "ml": ml, "uncapped_ml": ml if asked is None else asked,
                "exact_ml": ml, "capped": capped, "maximum": maximum, "unit": "mL",
                "base": base, "multiple": multiple, **pour}

    def rules(every):
        return [
            {"rule": "far", "kind": "condition", "pays": {"far": "reward_small"}, "settings": {}},
            {"rule": "listed", "kind": "schedule", "size": "reward_big",
             "settings": {"trials:b": "2 5 40"}},
            {"rule": "lucky", "kind": "chance", "size": "jackpot", "settings": {"one_in": 9}},
            {"rule": "run", "kind": "streak", "size": "reward_big", "settings": {"after": 6}},
            {"rule": "nth", "kind": "schedule", "size": "jackpot", "settings": {"every": every}},
            {"rule": "timed", "kind": "schedule", "size": "jackpot",
             "settings": {"every_s": 30.0}},
        ]

    first = _start(session)["rewards"]
    assert first == {
        "kind": "animal", "default": "reward_correct",
        "sizes": [size("reward_correct", 0.15, 0.4), size("reward_small", 0.05, 0.1),
                  size("jackpot", 0.35, 0.5),
                  size("reward_big", 0.4, 0.4, asked=pytest.approx(0.45), capped=True,
                       base="reward_correct", multiple=3.0)],
        "rules": rules(7),
    }

    session.run()
    second = _start(session, 1)["rewards"]
    assert second["rules"] == rules(11)
    assert second["sizes"][0] == size("reward_correct", 0.1, 0.4)
    assert second["sizes"][3] == size("reward_big", 0.3, 0.4, asked=pytest.approx(0.3),
                                      base="reward_correct", multiple=3.0)

    plain = _opened(tmp_path / "plain", TASK, trials=1)
    plain.run()
    assert _start(plain)["rewards"] == {"kind": "animal", "default": "reward_correct",
                                        "sizes": [size("reward_correct", 0.15, 0.4)], "rules": []}

    own = _task(tmp_path / "own", "Rewards('task', (Size('reward_correct', ml=0.2), "
                "Size('jackpot', ml=0.6)), 'reward_correct')")
    task_sized = _opened(tmp_path / "own_s", own, trials=1)
    task_sized.run()
    assert _start(task_sized)["rewards"] == {
        "kind": "task", "default": "reward_correct",
        "sizes": [size("reward_correct", 0.2, 0.4),
                  size("jackpot", 0.5, 0.5, asked=0.6, capped=True)],
        "rules": []}


# --- wl-xpreproc reads what the fuzzer's sessions write ---------------------------------------------


_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"


def test_the_fuzzer_writes_lines_wl_xpreproc_reads(tmp_path):
    """§14 and §20: the fuzzer's sessions (`tools/fuzz_sessions.py`), some declaring a jackpot, write
    trial lines that wl-xpreproc's own reader (`events/rigtrials.read_rig_trials`) reads with no
    problem, one trial a line, each carrying the label, its rewards and `pour_wait_s`, the fluid
    wl-xpreproc reads equal to the line's rewards summed; and the fuzzer finds nothing, its own
    check of the same included."""
    try:
        from wl_xsavefile.events.rigtrials import read_rig_trials
    except ImportError as exc:  # pragma: no cover - exercised where no checkout is found
        if _REQUIRED:
            raise AssertionError(f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc})")
        pytest.skip("wl-preproc checkout neither beside this repo nor inside it")

    done = subprocess.run(
        [sys.executable, str(FUZZER), "4", "none", "0", str(tmp_path / "fuzz")], cwd=ROOT,
        env={**os.environ, "PYTHONHASHSEED": "0", "WLX_FUZZ_CPU_S": "120"},
        capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    assert "with_findings=0" in done.stdout, done.stdout[-3000:]

    folders = sorted((tmp_path / "fuzz").glob("c3fuzz*/task/*/xcon"))
    assert len(folders) >= 3, done.stdout[-3000:]
    sizes = set()
    for xcon in folders:
        raw = [json.loads(line) for line in (xcon / "trials.jsonl").read_text().splitlines()]
        read = read_rig_trials(xcon.parent, "A")
        assert read is not None and read.problems == (), (xcon, read and read.problems)
        assert len(read.trials) == len(raw) > 0, xcon
        for line, trial in zip(raw, read.trials):
            assert line["reward_sizes"] == "animal" and line["pour_wait_s"] == 0.0, line
            assert all(list(entry) == KEYS for entry in line["rewards"]), line
            assert math.isclose(trial.fluid_ml, _summed(line), abs_tol=1e-9), line
            sizes |= {entry["size"] for entry in line["rewards"]}
    assert sizes == {"reward_correct", "jackpot"}, sizes
