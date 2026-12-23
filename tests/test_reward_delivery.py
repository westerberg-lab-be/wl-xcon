"""Each reward charged and routed from the trial's size table (XC-451; the reward structure plan's
Task 6; its design's §6, §10 and §16, items 3, 4 and 5, approved by the PI 2026-12-19).

- **Item 3**: `Welfare.deliver` pays the table's entry and checks its amount again against the
  maximum of the size it names (`Bounds.check_amount`) before it charges; a wrong table is refused
  with nothing charged or given, and the run ends as a fault.
- **Item 4**: `Rig.reward` pays only a size in the trial's table, a name not in it refused with
  nothing charged; the task's default size holds the rule's pick (the plan's Call 2), so
  `Reward("reward_correct")` pays the jackpot on a jackpot trial, and a `Reward` naming another
  size always pays that size.
- **Item 5**: a kiosk lane's charge takes its whole doses from the lane's table, checked again
  against their maximum in doses; the kiosk's room count reads the same table.
- The session builds each trial's table at its boundary, after what was staged applies and before
  the trial opens, from the rule's pick; and its run's start builds it once, a maximum past 15
  doses refusing the run.

The new names are imported inside each test, so that before they exist a test fails rather than
erroring at collection.
"""

from __future__ import annotations

import dataclasses
import json
import math
from pathlib import Path

import pytest

import _cage
from test_eased import JAKE, _Drained, _lines, _missed, _right, _session, _spec
from test_kiosk_doses import _earn, _lanes, _opened
from test_kiosk_lanes import _bounds as _lane_bounds, _rows
from wl_xcon import kiosk
from wl_xcon.bounds import Bounds, Ceiling, Exceeded, Floor
from wl_xcon.dio import Simulated as Card
from wl_xcon.link import SetParameter
from wl_xcon.task import ANIMAL_DEFAULT, Block, ByChance, Condition, Rewards, Size
from wl_xcon.welfare import Deployment, Simulated, Welfare

WALL_NOW = 1_700_000_000.0
TASK = Path("tasks/fixation_detection.py")
#: One dose of the simulated cage's pump, mL.
ML = _cage.ML_PER_DOSE

SIZES = (Size("reward_correct"), Size("jackpot"), Size("reward_small"),
         Size("reward_big", base="reward_correct", multiple=2.0))


def _limits() -> Bounds:
    """A chair rig's animal: its usual size, a jackpot, a small and a big size, each in mL with its
    maximum, the out-of-cage ceiling and the daily floor."""
    return Bounds(
        subject="A",
        ceilings={
            "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
            "jackpot": Ceiling(value=0.35, maximum=0.50, unit="mL"),
            "reward_small": Ceiling(value=0.05, maximum=0.10, unit="mL"),
            "reward_big": Ceiling(value=0.25, maximum=0.40, unit="mL"),
            "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def _welfare(pump=None) -> Welfare:
    return Welfare(bounds=_limits(), pump=pump or Simulated(), already_today=0.0,
                   deployment=Deployment.RIG_FIXED)


def _table(welfare: Welfare, pick: str = "reward_correct", why: str = "default"):
    from wl_xcon.rewardrules import Pick
    from wl_xcon.sizes import build

    return build(Rewards("animal", SIZES, "reward_correct"), {}, welfare.bounds, Pick(pick, why),
                 ml_per_dose=None)


def _rig(welfare: Welfare):
    from wl_xcon.welfare import Rig

    return Rig(card=Card(), welfare=welfare, wall_clock=lambda: WALL_NOW)


def _declared(folder: Path, rules: str = "", *, sizes: str | None = None) -> Path:
    """`tasks/fixation_detection.py` declaring the animal's sizes `reward_correct` (its default)
    and `jackpot`, and `rules` (Python source of a tuple's items). Engine test material, run only
    in the simulator."""
    text = TASK.read_text()
    text += ("\nimport dataclasses as _dataclasses\n"
             "from wl_xcon.task import ByChance, ByStreak, Rewards, Size\n"
             "TASK = _dataclasses.replace(TASK, rewards=Rewards(\"animal\", ("
             + (sizes or "Size('reward_correct'), Size('jackpot')")
             + f"), \"reward_correct\", ({rules})))\n")
    path = folder / "declared.py"
    path.write_text(text)
    return path


def _run(tmp_path, path: Path, *, trials: int = 8, world=None, link=None, **over):
    session = _session(_spec(tmp_path, path, trials=trials, bounds=_limits(), **over), link,
                       world=world or (lambda trial, values, index: _right(values)))
    return session


# --- item 3: the charge checks the table's amount again ------------------------------------------


def test_deliver_refuses_an_amount_past_its_maximum_even_from_a_wrong_table(tmp_path, monkeypatch):
    """A hand-built entry past `reward_correct`'s 0.40 mL maximum -- a wrong table -- is refused at
    the charge: nothing charged, nothing pumped, no instant kept. Through a session whose table is
    wrong, its first correct trial's reward ends the run as a fault, nothing given."""
    from wl_xcon import sizes

    welfare = _welfare()
    right = _table(welfare).entry("reward_correct")
    wrong = dataclasses.replace(right, ml=0.45)

    with pytest.raises(Exceeded, match="past its maximum"):
        welfare.deliver(wrong, wall_now=WALL_NOW)

    assert welfare.pump.delivered == [] and welfare.commanded == 0.0
    assert welfare.deliveries == 0 and welfare.last_delivery_wall_at is None
    assert welfare.deliver(right, wall_now=WALL_NOW) == 0.15

    built = sizes.build

    def wrongly(*args, **kwargs):
        table = built(*args, **kwargs)
        return dataclasses.replace(table, named={
            **table.named, "reward_correct": dataclasses.replace(
                table.named["reward_correct"], ml=0.45)})

    monkeypatch.setattr(sizes, "build", wrongly)
    session = _run(tmp_path, TASK)

    with pytest.raises(Exceeded, match="past its maximum"):
        session.run()

    assert session.stop_kind == "fault"
    assert session.welfare.pump.delivered == [] and session.welfare.commanded == 0.0


# --- item 4: the rig pays only a size in the trial's table ---------------------------------------


def test_rig_refuses_a_name_not_in_the_trials_table():
    """`reward_big` is in the animal's limits and not in a table built for `ANIMAL_DEFAULT`: refused,
    nothing charged; and with no table at all, nothing pays."""
    from wl_xcon.rewardrules import Pick
    from wl_xcon.sizes import build

    welfare = _welfare()
    rig = _rig(welfare)

    with pytest.raises(Exceeded, match="no trial's size table"):
        rig.reward("reward_correct")
    rig.table = build(ANIMAL_DEFAULT, {}, welfare.bounds, Pick("reward_correct", "default"),
                      ml_per_dose=None)
    with pytest.raises(Exceeded, match="'reward_big' is no size in this trial's table"):
        rig.reward("reward_big")

    assert welfare.pump.delivered == [] and welfare.commanded == 0.0 and rig.paid == []
    assert rig.reward("reward_correct").ml == 0.15
    assert welfare.pump.delivered == [0.15]


def test_a_trials_reward_pays_the_tables_entry_not_the_bounds_value():
    """`reward_big` is linked, twice `reward_correct`: its table pays 0.30 mL, not the 0.25 its own
    entry in the animal's limits holds; and a change to the limits after the table was built pays
    nothing new until the next table. The entry is kept in the rig's `paid`, with its instant."""
    welfare = _welfare()
    rig = _rig(welfare)
    rig.table = _table(welfare)
    welfare.bounds.set("reward_correct", 0.30, JAKE)

    big = rig.reward("reward_big")
    usual = rig.reward("reward_correct")

    assert (big.size, big.ml, usual.ml) == ("reward_big", 0.30, 0.15)
    assert welfare.pump.delivered == [0.30, 0.15]
    assert welfare.commanded == pytest.approx(0.45)
    assert rig.paid == [(big, WALL_NOW), (usual, WALL_NOW)]


def test_a_jackpot_trial_pays_the_jackpot_through_reward_correct(monkeypatch):
    """On a jackpot trial the default size's entry is the jackpot's (the plan's Call 2):
    `Reward("reward_correct")` pays 0.35 mL, checked against the jackpot's own maximum, recorded
    with the rule's why."""
    welfare = _welfare()
    rig = _rig(welfare)
    rig.table = _table(welfare, "jackpot", "chance 1 in 20")
    checked = []
    original = Bounds.check_amount
    monkeypatch.setattr(Bounds, "check_amount",
                        lambda self, name, amount: (checked.append((name, amount)),
                                                    original(self, name, amount))[1])

    paid = rig.reward("reward_correct")

    assert (paid.size, paid.why, paid.ml) == ("jackpot", "chance 1 in 20", 0.35)
    assert checked == [("jackpot", 0.35)]
    assert welfare.pump.delivered == [0.35]


def test_a_reward_naming_another_size_is_never_replaced_by_a_rule():
    """A `Reward` naming `reward_small` pays `reward_small` on a jackpot trial too, `why` `named`."""
    welfare = _welfare()
    rig = _rig(welfare)
    rig.table = _table(welfare, "jackpot", "chance 1 in 20")

    small = rig.reward("reward_small")

    assert (small.size, small.why, small.ml) == ("reward_small", "named", 0.05)
    assert welfare.pump.delivered == [0.05]


# --- the session: a table at each boundary, the rule's pick in it ---------------------------------


def test_a_pick_the_outcome_never_uses_pays_nothing(tmp_path):
    """A jackpot drawn on every trial (1 in 1): each correct trial pays the jackpot, and each miss
    -- whose jackpot the outcome never uses -- pays nothing."""
    path = _declared(tmp_path, "ByChance('jackpot', 'jackpot', 1),")

    def world(trial, values, index):
        return _missed(values) if index % 2 else _right(values)

    session = _run(tmp_path, path, trials=6, world=world)
    session.run()

    lines = _lines(session)
    assert [line["outcome"] for line in lines] == ["correct", "no_response"] * 3
    assert [line["fluid_ml"] for line in lines] == pytest.approx([0.35, 0.0] * 3)
    assert session.welfare.pump.delivered == [0.35] * 3


def test_an_eased_trial_pays_what_its_rule_picks(tmp_path):
    """The design's §6: help given for difficulty does not change the dose. A fixation window
    widened from the third trial eases every trial after it, and each pays exactly what the same
    run with no ease pays, trial by trial, the jackpot (1 in 2) and the usual size among them."""
    path = _declared(tmp_path, "ByChance('jackpot', 'jackpot', 2),")
    blocks = [Block("b", [Condition("c", {}, target=10)])]
    eased = _run(tmp_path / "eased", path, trials=10, blocks=blocks,
                 link=_Drained({2: [SetParameter(name="fix_window", value=3.0, by=JAKE)]}))
    plain = _run(tmp_path / "plain", path, trials=10, blocks=blocks)

    eased.run()
    plain.run()

    lines, others = _lines(eased), _lines(plain)
    assert [line["eased"] for line in lines] == [[], []] + [["fix_window"]] * 8
    assert [line["fluid_ml"] for line in lines] == [line["fluid_ml"] for line in others]
    assert {round(line["fluid_ml"], 9) for line in lines[2:]} == {0.15, 0.35}


def test_the_session_delivers_reward_through_the_table_every_time(tmp_path, monkeypatch):
    """**The path, not the piece**: a simulated session whose task picks a jackpot 1 in 3. Every
    reward it pays is checked once against its size's maximum (`Bounds.check_amount`), by the
    size the table's entry names; the jackpot is paid and charged on the trials its rule picked;
    and the fluid charged is exactly what those entries pay, trial by trial."""
    path = _declared(tmp_path, "ByChance('jackpot', 'jackpot', 3),")
    checked = []
    original = Bounds.check_amount
    monkeypatch.setattr(Bounds, "check_amount",
                        lambda self, name, amount: (checked.append((name, amount)),
                                                    original(self, name, amount))[1])

    def world(trial, values, index):
        return _missed(values) if index % 4 == 3 else _right(values)

    session = _run(tmp_path, path, trials=16, world=world)
    session.run()

    lines = _lines(session)
    paid = session.welfare.pump.delivered
    assert checked == [("jackpot" if ml == 0.35 else "reward_correct", ml) for ml in paid]
    assert 0.35 in paid and 0.15 in paid
    assert [line["fluid_ml"] for line in lines if line["outcome"] == "correct"] == pytest.approx(
        paid)
    assert all(line["fluid_ml"] == 0.0 for line in lines if line["outcome"] != "correct")
    assert session.welfare.commanded == pytest.approx(sum(paid))
    assert session.pick is not None and session.table.named["reward_correct"].size in (
        "reward_correct", "jackpot")


def test_a_streak_counts_by_the_trials_own_table_and_pays_its_size(tmp_path):
    """The rules' counts are wired (the controller's ruling F15): a streak of 2 pays the jackpot from
    the third paid trial in a row, until a miss, which the task's table counts wrong, breaks it."""
    path = _declared(tmp_path, "ByStreak('streak', 'jackpot', 2),")

    def world(trial, values, index):
        return _missed(values) if index == 4 else _right(values)

    session = _run(tmp_path, path, trials=8, world=world)
    session.run()

    assert [line["fluid_ml"] for line in _lines(session)] == pytest.approx([
        0.15, 0.15, 0.35, 0.35, 0.0, 0.15, 0.15, 0.35])


def test_a_hand_reward_pays_reward_correct_from_the_animals_limits_never_the_trials_pick(tmp_path):
    """The controller's ruling F1: outside a run a press pays `reward_correct` from a table of its
    one size, at its amount now; and it is never a trial's (`Rig.paid` is cleared as each trial
    starts)."""
    from wl_xcon import taskd

    session = _run(tmp_path, _declared(tmp_path, "ByChance('jackpot', 'jackpot', 1),"), trials=1)
    session.run()
    session.service, session.phase = True, "between_runs"
    session.rig.paid.clear()

    session._manual_reward(JAKE, 1, held=False)

    assert session.refusals == []
    assert session.welfare.pump.delivered[-1] == 0.15
    (entry, _), = session.rig.paid
    assert (entry.size, entry.why, entry.ml) == (taskd.MANUAL_REWARD_ENTRY, "hand", 0.15)


# --- item 5: the kiosk's doses from the lane's table ----------------------------------------------


def test_kiosk_charge_takes_whole_doses_from_the_lanes_table_and_rechecks_the_maximum(tmp_path):
    """ab01's reward is 2 doses (maximum 3): the lane's table pays 2 whole doses at the cage's
    calibration, charged at the table's exact mL and kept in the lane's `paid`. A table past the
    maximum reaching the charge is refused in doses, and a name not in the table before any dose is
    numbered: nothing given, nothing charged."""
    from wl_xcon.sizes import Table

    cage, service = _opened(tmp_path)
    _lane_bounds(cage, "ab01", '"reward_correct": Ceiling(value=2, maximum=3, unit="doses")')
    (a,) = _lanes(service, cage, "ab01")

    _earn(service, "ab01")

    entry = a.session.table.entry("reward_correct")
    assert (entry.doses, entry.ml) == (2, 2 * ML)
    assert cage.pump.delivered == [entry.ml] and a.session.welfare.commanded == entry.ml
    assert [paid for paid, _ in a.session.rig.paid] == [entry]

    held = service.kiosk
    held.bound = kiosk.Binding("ab01", "camera", None)
    issued = held._issued_doses
    with pytest.raises(Exceeded, match="'reward_big' is no size in this trial's table"):
        held.charge(held.bound, "reward_big")
    assert held._issued_doses == issued
    a.session.table = Table(named={"reward_correct": dataclasses.replace(
        entry, doses=4, ml=4 * ML)})
    with pytest.raises(Exceeded, match="past its maximum"):
        held.charge(held.bound, "reward_correct")

    assert cage.pump.delivered == [entry.ml] and a.session.welfare.commanded == entry.ml
    assert held.ledger.charged_ml() == entry.ml


def test_most_paid_counts_the_tables_doses(tmp_path):
    """The kiosk's room count reads the lane's table (the controller's ruling F4): a trial of the
    touch task pays one `Reward("reward_correct")`, whose entry the rule may make the jackpot, so it
    can pay the most of every declared size -- the jackpot's 4 doses; and a value staged for the
    usual size counts from now, before it applies."""
    cage, service = _opened(tmp_path)
    _lane_bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=6, unit="doses"), '
                               '"jackpot": Ceiling(value=4, maximum=5, unit="doses")')
    (a,) = _lanes(service, cage, "ab01")
    a.rewards = Rewards("animal", (Size("reward_correct"), Size("jackpot")), "reward_correct",
                        (ByChance("j", "jackpot", 20),))

    assert service.kiosk._pays("ab01") == 4

    a.session.set("reward_correct", 6.0, by=JAKE)
    assert service.kiosk._pays("ab01") == 6


def test_a_maximum_past_15_doses_fails_the_run_start_with_its_sentence(tmp_path):
    """On a kiosk lane (the controller's ruling F32: a chair rig has no calibration), a size whose
    maximum is 16 doses fails the pre-flight's task checks item with the table's sentence, so the
    lane's run does not start."""
    cage, service = _opened(tmp_path)
    _lane_bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=16, unit="doses")')

    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is None

    (row,) = _rows(cage, "lane_refused", "ab01")
    assert "task checks" in row["why"], row
    assert "one reward is at most 15 doses" in row["why"], row
    assert cage.pump.delivered == []
