"""The trial's size table (`wl_xcon/sizes.py`; the reward structure plan's Task 5; the PI's item 6,
and item 10's writer, approved as design 2026-12-19).

Every size a trial can pay, built at the boundary: an independent size's value, a linked size's
base times its multiple, a task's own amount; each capped through `Bounds.cap`, then, with a dose
calibration, rounded **down** to whole doses (the PI's "Round down, record exact"); a size whose
maximum is past the pump's 15-dose queue refused at build (the controller's ruling F6: the one
15-dose rule). The rule's pick sits under the default size's name (the plan's Call 2).

The module is imported inside each test, so a missing name fails the test rather than erroring
at collection.
"""

from __future__ import annotations

import json
import math
import os
from fractions import Fraction

import pytest

from wl_xcon.actor import Box, Member
from wl_xcon.bounds import Bounds, Ceiling, Exceeded
from wl_xcon.rewardrules import Pick
from wl_xcon.task import ByChance, BySchedule, ByStreak, Pulses, Reward, Rewards, Size


def _sizes():
    from wl_xcon import sizes

    return sizes


DEFAULT = Pick("reward_correct", "default")

LINKED = Rewards(
    "animal",
    (Size("reward_correct"), Size("reward_big", base="reward_correct", multiple=2)),
    "reward_correct",
)

#: The worked example's limits (reward §7: base 0.35, big 2x capped at 0.6), in each unit a
#: size can be in, with the calibration each is paid at: a kiosk's doses at 0.05 mL a dose; mL at
#: the same calibration (a chair rig once it has one, Stage E); and mL with no calibration
#: (Call 3, a chair rig on the Python loop today).
WORKED = {
    "doses": ({"reward_correct": Ceiling(7, 15, "doses"),
               "reward_big": Ceiling(7, 12, "doses")}, 0.05),
    "mL-calibrated": ({"reward_correct": Ceiling(0.35, 0.6, "mL"),
                       "reward_big": Ceiling(0.35, 0.6, "mL")}, 0.05),
    "mL-uncalibrated": ({"reward_correct": Ceiling(0.35, 0.6, "mL"),
                         "reward_big": Ceiling(0.35, 0.6, "mL")}, None),
}


def _bounds(ceilings: dict) -> Bounds:
    return Bounds("A", dict(ceilings))


def _task(*sizes: Size, default: str | None = None, rules=()) -> Rewards:
    return Rewards("task", tuple(sizes), default or sizes[0].name, rules)


@pytest.mark.parametrize("units", sorted(WORKED))
def test_base_035_times_2_against_06_pays_06_uncapped_07_capped_and_warns_1_7_times(units):
    sizes = _sizes()
    ceilings, per_dose = WORKED[units]
    bounds = _bounds(ceilings)
    table = sizes.build(LINKED, {}, bounds, DEFAULT, ml_per_dose=per_dose)
    big = table.named["reward_big"]
    assert (big.size, big.kind, big.why) == ("reward_big", "animal", "named")
    assert big.ml == 0.6
    assert big.exact_ml == 0.6
    assert big.uncapped_ml == 0.7
    assert big.capped is True
    assert big.doses == (None if per_dose is None else 12)
    base = table.named["reward_correct"]
    assert (base.ml, base.capped, base.why) == (0.35, False, "default")
    assert base.doses == (None if per_dose is None else 7)
    said = sizes.warnings(table, LINKED, bounds)
    assert said == ("reward_big is capped at its maximum, 0.60 mL: 1.7 times reward_correct, "
                    "not the 2 times set.",)
    # The amount the table pays is one the delivery check passes (`Bounds.check_amount`, item 3).
    bounds.check_amount("reward_big", big.ml if units != "doses" else big.doses)


def test_lowering_the_base_lifts_the_cap_at_the_next_boundary():
    sizes = _sizes()
    bounds = _bounds(WORKED["doses"][0])
    first = sizes.build(LINKED, {}, bounds, DEFAULT, ml_per_dose=0.05)
    assert first.named["reward_big"].capped
    assert sizes.warnings(first, LINKED, bounds)
    bounds.set("reward_correct", 5, Box("tech"))           # applied at a boundary, as today
    second = sizes.build(LINKED, {}, bounds, DEFAULT, ml_per_dose=0.05)
    big = second.named["reward_big"]
    assert (big.ml, big.uncapped_ml, big.capped, big.doses) == (0.5, 0.5, False, 10)
    assert sizes.warnings(second, LINKED, bounds) == ()
    # The trial built before the change pays what it was built with (frozen, never rebuilt).
    assert first.named["reward_big"].doses == 12 and first.named["reward_big"].capped
    # Lowering the multiple lifts it too, through its reward setting.
    bounds.set("reward_correct", 7, Box("tech"))
    third = sizes.build(LINKED, {"reward:reward_big:multiple": 1.5}, bounds, DEFAULT,
                        ml_per_dose=0.05)
    assert (third.named["reward_big"].doses, third.named["reward_big"].capped) == (10, False)
    assert sizes.warnings(third, LINKED, bounds) == ()


@pytest.mark.parametrize("per_dose", [0.05, 0.03, 0.0125])
def test_a_computed_amount_pays_the_whole_doses_below_never_above(per_dose):
    sizes = _sizes()
    most = 15 * per_dose
    one = Fraction(repr(per_dose))
    task = _task(Size("reward_task", ml=0.1))
    linked = LINKED
    for i in range(1000):
        asked = round(i * most * 1.3 / 999, 6)       # past the maximum for the last ~quarter
        for rewards, settings, ceilings in (
            (task, {"reward:reward_task:ml": asked},
             {"reward_task": Ceiling(0.0, most, "mL")}),
            (linked, {"reward:reward_big:multiple": 0.25 + i / 400},
             {"reward_correct": Ceiling(round(asked / 1.3, 6), most, "mL"),
              "reward_big": Ceiling(0.0, most, "mL")}),
        ):
            bounds = _bounds(ceilings)
            table = sizes.build(rewards, settings, bounds, Pick(rewards.default, "default"),
                                ml_per_dose=per_dose)
            for entry in table.named.values():
                assert isinstance(entry.doses, int)
                assert entry.ml <= entry.exact_ml <= entry.uncapped_ml
                assert entry.exact_ml - entry.ml < per_dose
                # A whole number of doses, exactly: the amount below, never the one above.
                assert Fraction(repr(entry.ml)) == entry.doses * one
                assert (entry.doses + 1) * one > Fraction(repr(entry.exact_ml)) - Fraction(1, 10**12)
                bounds.check_amount(entry.size, entry.ml)


def test_an_amount_below_one_dose_pays_nothing_and_is_warned():
    sizes = _sizes()
    rewards = _task(Size("reward_task", ml=0.02), Size("reward_none", ml=0.0))
    bounds = _bounds({"reward_task": Ceiling(0.0, 0.5, "mL"),
                      "reward_none": Ceiling(0.0, 0.5, "mL")})
    table = sizes.build(rewards, {}, bounds, Pick("reward_task", "default"), ml_per_dose=0.05)
    entry = table.named["reward_task"]
    assert (entry.doses, entry.ml, entry.exact_ml, entry.capped) == (0, 0.0, 0.02, False)
    said = sizes.warnings(table, rewards, bounds)
    assert len(said) == 2
    assert said[0].startswith("reward_task pays nothing") and "0.02 mL" in said[0]
    assert "less than one dose" in said[0]
    assert said[1].startswith("reward_none pays nothing")
    # Without a calibration nothing is rounded, so nothing is warned for it.
    table = sizes.build(rewards, {}, bounds, Pick("reward_task", "default"), ml_per_dose=None)
    assert table.named["reward_task"].ml == 0.02
    assert sizes.warnings(table, rewards, bounds) == ()


@pytest.mark.parametrize("per_dose", [None, 0.05])
def test_a_task_amount_past_the_maximum_pays_the_maximum_and_is_warned(per_dose):
    sizes = _sizes()
    rewards = _task(Size("reward_task", ml=0.5))
    bounds = _bounds({"reward_task": Ceiling(0.1, 0.3, "mL")})
    table = sizes.build(rewards, {}, bounds, Pick("reward_task", "default"), ml_per_dose=per_dose)
    entry = table.named["reward_task"]
    assert (entry.kind, entry.ml, entry.exact_ml, entry.uncapped_ml, entry.capped) == (
        "task", 0.3, 0.3, 0.5, True)
    assert entry.doses == (None if per_dose is None else 6)
    said = sizes.warnings(table, rewards, bounds)
    assert len(said) == 1
    assert said[0].startswith("reward_task is ")
    assert ("set by the task at 0.50 mL; this animal's maximum is 0.30 mL; it will pay 0.30 mL"
            in said[0])


def test_a_size_whose_maximum_is_past_15_doses_is_refused_at_build():
    sizes = _sizes()
    rewards = _task(Size("reward_task", ml=0.1))
    for ceiling in (Ceiling(0.1, 0.8, "mL"), Ceiling(2, 16, "doses")):
        bounds = _bounds({"reward_task": ceiling})
        with pytest.raises(Exceeded, match=r"reward_task.*15 doses"):
            sizes.build(rewards, {}, bounds, Pick("reward_task", "default"), ml_per_dose=0.05)
        with pytest.raises(Exceeded, match=r"reward_task.*15 doses"):
            sizes.now("reward_task", rewards, {}, bounds, ml_per_dose=0.05)
    # Exactly 15 doses builds; with no calibration there are no doses to count (Call 3).
    for ceiling, per_dose in ((Ceiling(0.1, 0.75, "mL"), 0.05), (Ceiling(2, 15, "doses"), 0.05),
                              (Ceiling(0.1, 0.8, "mL"), None)):
        table = sizes.build(rewards, {}, _bounds({"reward_task": ceiling}),
                            Pick("reward_task", "default"), ml_per_dose=per_dose)
        assert table.most_doses == (math.inf if per_dose is None else 15)
    # A linked size's base past 15 doses is refused as well as its own.
    bounds = _bounds({"reward_correct": Ceiling(2, 16, "doses"),
                      "reward_big": Ceiling(2, 12, "doses")})
    with pytest.raises(Exceeded, match=r"reward_correct.*15 doses"):
        sizes.build(LINKED, {}, bounds, DEFAULT, ml_per_dose=0.05)


def test_a_computed_amount_past_15_doses_is_capped_and_marked():
    # The controller's ruling F6: one 15-dose rule, the refusal at build of a maximum past it.
    # Every amount is capped at its maximum, so none computed can pass 15 doses; this sweep holds
    # that, and that an amount asked past 15 doses is recorded capped.
    sizes = _sizes()
    seen_past = 0
    for most in range(1, 16):
        for multiple in (0.5, 1, 2, 3.7, 9, 40):
            for base in range(0, 16):
                bounds = _bounds({"reward_correct": Ceiling(min(base, most), most, "doses"),
                                  "reward_big": Ceiling(0, most, "doses")})
                table = sizes.build(LINKED, {"reward:reward_big:multiple": multiple}, bounds,
                                    DEFAULT, ml_per_dose=0.05)
                assert table.most_doses == sizes.MOST_DOSES
                for entry in (*table.named.values(), *table.exchange.values()):
                    assert entry.doses <= sizes.MOST_DOSES
                big = table.named["reward_big"]
                if min(base, most) * multiple > sizes.MOST_DOSES:
                    seen_past += 1
                    assert big.capped and big.uncapped_ml > sizes.MOST_DOSES * 0.05
    assert seen_past > 100


def test_pulses_split_with_the_remainder_early():
    sizes = _sizes()
    rewards = _task(Size("reward_task", ml=0.55, form=Pulses(3, 0.2)),
                    Size("reward_two", ml=0.1, form=Pulses(3, 0.25)),
                    Size("reward_pour", ml=0.3, delay_s=1.5))
    bounds = _bounds({name: Ceiling(0.0, 0.75, "mL")
                      for name in ("reward_task", "reward_two", "reward_pour")})
    table = sizes.build(rewards, {}, bounds, Pick("reward_task", "default"), ml_per_dose=0.05)
    pulsed = table.named["reward_task"]
    assert (pulsed.form, pulsed.doses, pulsed.groups, pulsed.gap_s) == ("pulses", 11, (4, 4, 3), 0.2)
    assert table.named["reward_two"].groups == (1, 1, 0)
    pour = table.named["reward_pour"]
    assert (pour.form, pour.groups, pour.gap_s, pour.delay_s) == ("pour", (6,), 0.0, 1.5)
    # A person's settings change the form, the groups, the gap and the delay.
    table = sizes.build(rewards, {"reward:reward_pour:form": "pulses",
                                  "reward:reward_pour:groups": 4,
                                  "reward:reward_pour:gap_s": 0.5,
                                  "reward:reward_pour:delay_s": 0.0},
                        bounds, Pick("reward_task", "default"), ml_per_dose=0.05)
    pour = table.named["reward_pour"]
    assert (pour.form, pour.groups, pour.gap_s, pour.delay_s) == ("pulses", (2, 2, 1, 1), 0.5, 0.0)


def test_the_default_key_carries_the_pick_and_other_sizes_are_named():
    sizes = _sizes()
    rewards = Rewards(
        "animal",
        (Size("reward_correct"), Size("reward_big", base="reward_correct", multiple=2),
         Size("reward_fix")),
        "reward_correct",
        (ByChance("jackpot", "reward_big", 20),),
    )
    bounds = _bounds({"reward_correct": Ceiling(4, 15, "doses"),
                      "reward_big": Ceiling(4, 15, "doses"),
                      "reward_fix": Ceiling(1, 2, "doses")})
    table = sizes.build(rewards, {}, bounds, Pick("reward_big", "chance 1 in 20"), ml_per_dose=0.05)
    paid = table.entry(Reward("reward_correct"))
    assert (paid.size, paid.why, paid.doses) == ("reward_big", "chance 1 in 20", 8)
    assert table.entry("reward_big").why == "named"
    assert table.entry("reward_fix").why == "named"
    assert set(table.named) == {"reward_correct", "reward_big", "reward_fix"}
    assert table.sizes["reward_correct"].size == "reward_correct"      # its own, for warnings
    with pytest.raises(KeyError, match="reward_jackpot"):
        table.entry("reward_jackpot")
    with pytest.raises(KeyError):
        table.entry(Reward("reward_jackpot"))
    default = sizes.build(rewards, {}, bounds, DEFAULT, ml_per_dose=0.05)
    assert (default.entry("reward_correct").size, default.entry("reward_correct").why) == (
        "reward_correct", "default")
    assert default.exchange == {}
    with pytest.raises(ValueError, match="reward_other"):
        sizes.build(rewards, {}, bounds, Pick("reward_other", "default"), ml_per_dose=0.05)


def test_a_size_with_no_maximum_is_refused():
    sizes = _sizes()
    bounds = _bounds({"reward_correct": Ceiling(0.1, 0.6, "mL")})
    # The build's own sentence, before any amount is computed (`Bounds.cap` refuses one too).
    said = r"has no maximum in subject 'A'.*a person enters its maximum before the run starts"
    with pytest.raises(Exceeded, match=rf"'reward_big' {said}"):
        sizes.build(LINKED, {}, bounds, DEFAULT, ml_per_dose=None)
    bounds = _bounds({"reward_big": Ceiling(0.1, 0.6, "mL")})
    with pytest.raises(Exceeded, match=rf"'reward_correct' {said}"):
        sizes.build(LINKED, {}, bounds, DEFAULT, ml_per_dose=None)
    with pytest.raises(Exceeded, match=rf"'reward_task' {said}"):
        sizes.build(_task(Size("reward_task", ml=0.1)), {}, bounds,
                    Pick("reward_task", "default"), ml_per_dose=0.05)
    with pytest.raises(Exceeded, match=rf"'reward_x' {said}"):
        sizes.now("reward_x", LINKED, {}, bounds, ml_per_dose=None)


def test_without_a_calibration_entries_are_ml_with_no_doses():
    sizes = _sizes()
    rewards = _task(Size("reward_task", ml=0.333, form=Pulses(2, 0.1)),
                    Size("reward_big", base="reward_task", multiple=1.5))
    bounds = _bounds({"reward_task": Ceiling(0.0, 0.9, "mL"),
                      "reward_big": Ceiling(0.0, 0.9, "mL")})
    table = sizes.build(rewards, {}, bounds, Pick("reward_task", "default"), ml_per_dose=None)
    assert table.most_doses == math.inf
    assert table.ml_per_dose is None
    task = table.named["reward_task"]
    assert (task.ml, task.exact_ml, task.uncapped_ml, task.doses, task.groups) == (
        0.333, 0.333, 0.333, None, ())
    big = table.named["reward_big"]
    assert (big.ml, big.doses, big.capped) == (0.4995, None, False)
    # A size in doses cannot be paid in mL with no calibration to turn a dose into mL.
    with pytest.raises(Exceeded, match=r"'reward_correct' is in doses.*calibration"):
        sizes.build(LINKED, {}, _bounds(WORKED["doses"][0]), DEFAULT, ml_per_dose=None)


def test_most_doses_is_bridge_queue():
    from wl_xcon import bridge

    assert _sizes().MOST_DOSES == bridge.QUEUE == 15


def _added(**changed):
    sizes = _sizes()
    fields = dict(name="reward_jackpot", value=0.4, maximum=0.8, unit="mL",
                  by=Member("Ann", "acct-1", "wl.works", "tok-1"), at=1_766_000_000.5, run=3,
                  warned_high=False)
    fields.update(changed)
    return sizes.Added(**fields)


def test_a_row_after_a_torn_line_starts_its_own_line(tmp_path, monkeypatch):
    sizes = _sizes()
    path = tmp_path / sizes.ADDED
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(fd), real(fd))[1])
    first = _added()
    sizes.write_added(path, first)
    assert synced, "the row is synced to the disk"
    with open(path, "ab") as out:                     # a process killed mid-row
        out.write(b'{"name": "reward_ha')
    second = _added(name="reward_small", value=1, maximum=2, unit="doses", by=Box("tech"),
                    run=None)
    synced.clear()
    sizes.write_added(path, second)
    assert synced, "a row added to a file already there is synced too"
    lines = path.read_bytes().split(b"\n")
    assert lines[-1] == b""
    assert lines[1] == b'{"name": "reward_ha'
    assert json.loads(lines[0])["name"] == "reward_jackpot"
    assert json.loads(lines[2])["name"] == "reward_small"
    assert len(lines) == 4
    # The torn line is a row the reader cannot read, refused by its number (spec §8).
    with pytest.raises(ValueError, match=r"line 2"):
        sizes.read_added(path)
    path.write_bytes(lines[0] + b"\n" + lines[2] + b"\n")
    assert sizes.read_added(path) == (first, second)


def test_read_added_refuses_a_row_that_is_not_json_naming_the_line(tmp_path):
    sizes = _sizes()
    path = tmp_path / sizes.ADDED
    assert sizes.read_added(path) == ()                # no file: nobody added a size
    sizes.write_added(path, _added())
    with open(path, "a", encoding="utf-8") as out:
        out.write("not json\n")
    with pytest.raises(ValueError, match=rf"{sizes.ADDED}.*line 2.*not a row"):
        sizes.read_added(path)
    # A row that is JSON but not a size's row is refused by its line too.
    for bad in ({"name": "reward_x"},
                {**json.loads(path.read_text().splitlines()[0]), "value": -1},
                {**json.loads(path.read_text().splitlines()[0]), "value": 0.9},
                {**json.loads(path.read_text().splitlines()[0]), "by": "Ann"},
                {**json.loads(path.read_text().splitlines()[0]), "maximum": 11.0}):
        good = path.read_text().splitlines()[0]
        path.write_text(good + "\n" + json.dumps(bad) + "\n", encoding="utf-8")
        with pytest.raises(ValueError, match=r"line 2"):
            sizes.read_added(path)
    # The writer refuses what the reader would.
    with pytest.raises(Exceeded):
        sizes.write_added(tmp_path / "other.jsonl", _added(value=0.9))
    with pytest.raises(Exceeded, match="10 mL"):
        sizes.write_added(tmp_path / "other.jsonl", _added(maximum=11.0))
    sizes.write_added(tmp_path / "other.jsonl", _added(maximum=11.0, warned_high=True))


def test_as_record_gives_the_records_keys_exactly():
    sizes = _sizes()
    bounds = _bounds(WORKED["doses"][0])
    entry = sizes.build(LINKED, {}, bounds, DEFAULT, ml_per_dose=0.05).named["reward_big"]
    record = entry.as_record(12.5)
    assert list(record) == ["size", "kind", "why", "ml", "uncapped_ml", "exact_ml", "capped",
                            "doses", "form", "groups", "gap_s", "delay_s", "at"]
    assert record["groups"] == [12] and record["at"] == 12.5
    json.dumps(record)


def test_now_pays_one_size_at_its_current_amount():
    sizes = _sizes()
    bounds = _bounds(WORKED["doses"][0])
    big = sizes.now("reward_big", LINKED, {}, bounds, ml_per_dose=0.05)
    assert (big.size, big.why, big.doses, big.capped) == ("reward_big", "hand", 12, True)
    usual = sizes.now("reward_correct", LINKED, {}, bounds, ml_per_dose=0.05, why="x")
    assert (usual.why, usual.doses) == ("x", 7)
    # A size the declaration does not name is paid as the animal's own entry, still capped.
    task = _task(Size("reward_task", ml=0.2))
    bounds = _bounds({"reward_task": Ceiling(0, 0.5, "mL"),
                      "reward_correct": Ceiling(0.9, 0.6, "mL")})
    usual = sizes.now("reward_correct", task, {}, bounds, ml_per_dose=None)
    assert (usual.kind, usual.ml, usual.uncapped_ml, usual.capped) == ("animal", 0.6, 0.9, True)
    # A linked size multiplies what its base pays, its base capped at the base's own maximum.
    bounds = _bounds({"reward_correct": Ceiling(9, 6, "doses"),
                      "reward_big": Ceiling(0, 15, "doses")})
    big = sizes.now("reward_big", LINKED, {}, bounds, ml_per_dose=0.05)
    assert (big.doses, big.uncapped_ml, big.capped, big.base, big.multiple) == (
        12, 0.6, False, "reward_correct", 2.0)


def test_defaults_by_call_1s_names():
    sizes = _sizes()
    rewards = Rewards(
        "task",
        (Size("reward_task", ml=0.2, form=Pulses(3, 0.25), delay_s=0.5),
         Size("reward_big", base="reward_task", multiple=2.5)),
        "reward_task",
        (ByChance("jackpot", "reward_big", 20), ByStreak("streak", "reward_big", 4),
         BySchedule("every", "reward_big", every=7), BySchedule("timed", "reward_big", every_s=30.0),
         BySchedule("listed", "reward_big", trials={"b1": (3, 7, 12)})),
    )
    assert sizes.defaults(rewards) == {
        "reward:reward_task:ml": 0.2, "reward:reward_task:form": "pulses",
        "reward:reward_task:groups": 3, "reward:reward_task:gap_s": 0.25,
        "reward:reward_task:delay_s": 0.5,
        "reward:reward_big:multiple": 2.5, "reward:reward_big:form": "pour",
        "reward:reward_big:groups": 1, "reward:reward_big:gap_s": 0.0,
        "reward:reward_big:delay_s": 0.0,
        "reward:rule:jackpot:one_in": 20, "reward:rule:streak:after": 4,
        "reward:rule:every:every": 7, "reward:rule:timed:every_s": 30.0,
        "reward:rule:listed:trials:b1": "3 7 12",
    }


def test_check_setting_refuses_what_item_7_refuses_and_warns_the_rest():
    sizes = _sizes()
    rewards = Rewards(
        "task",
        (Size("reward_task", ml=0.2), Size("reward_big", base="reward_task", multiple=2)),
        "reward_task",
        (ByChance("jackpot", "reward_big", 20), BySchedule("listed", "reward_big",
                                                           trials={"b1": (3,)})),
    )
    bounds = _bounds({"reward_task": Ceiling(0.0, 0.3, "mL"),
                      "reward_big": Ceiling(0.0, 0.5, "mL")})
    check = sizes.check_setting
    assert check(rewards, bounds, "reward:reward_task:ml", 0.25) is None
    assert check(rewards, bounds, "reward:reward_task:ml", 0.0) is None
    with pytest.raises(Exceeded, match=r"reward_task.*0.3"):
        check(rewards, bounds, "reward:reward_task:ml", 0.35)      # past the maximum: refused
    for name, value in (("reward:reward_task:ml", -0.1), ("reward:reward_task:ml", math.nan),
                        ("reward:reward_big:multiple", 0), ("reward:reward_big:multiple", True),
                        ("reward:reward_big:multiple", math.inf),
                        ("reward:reward_task:groups", 0), ("reward:reward_task:groups", 1.5),
                        ("reward:reward_task:gap_s", -1), ("reward:reward_task:delay_s", math.nan),
                        ("reward:reward_task:form", "drip"),
                        ("reward:rule:jackpot:one_in", 0), ("reward:rule:jackpot:one_in", 2.5),
                        ("reward:rule:jackpot:after", 3), ("reward:rule:nope:one_in", 3),
                        ("reward:rule:listed:trials:b1", "3 x"),
                        ("reward:rule:listed:trials:b1", "0 2"),
                        ("reward:rule:listed:trials:b1", ""),
                        ("reward:reward_big:ml", 0.1), ("reward:reward_task:multiple", 2),
                        ("reward:reward_nope:ml", 0.1), ("reward:reward_task:colour", 1),
                        ("reward_task", 0.1)):
        with pytest.raises(Exceeded):
            check(rewards, bounds, name, value, engine=True)
    # A multiple that caps is accepted and warned, in the table's own sentence.
    said = check(rewards, bounds, "reward:reward_big:multiple", 3)
    assert said == ("reward_big is capped at its maximum, 0.50 mL: 2.5 times reward_task, not "
                    "the 3 times set.")
    assert check(rewards, bounds, "reward:reward_big:multiple", 1.5) is None
    assert check(rewards, bounds, "reward:rule:jackpot:one_in", 5) is None
    assert check(rewards, bounds, "reward:rule:listed:trials:b2", "3 7 12") is None
    # On the Python loop pulses and a delay are refused naming the Rust engine (ruling F5); on the
    # engine they are accepted, a delay past 10 s warned and never refused for its length.
    for name, value in (("reward:reward_task:form", "pulses"), ("reward:reward_task:delay_s", 2)):
        with pytest.raises(Exceeded, match="Rust trial engine"):
            check(rewards, bounds, name, value)
        assert check(rewards, bounds, name, value, engine=True) is None
    assert check(rewards, bounds, "reward:reward_task:delay_s", 0) is None
    assert check(rewards, bounds, "reward:reward_task:delay_s", 10, engine=True) is None
    assert check(rewards, bounds, "reward:reward_task:delay_s", 3600, engine=True) == (
        "reward_task's delay is 3600 s, past 10 s")
    with pytest.raises(Exceeded, match="Rust trial engine"):
        check(rewards, bounds, "reward:reward_task:delay_s", 3600)
    assert check(rewards, bounds, "reward:reward_task:form", "pour") is None


@pytest.mark.parametrize("name, value, shown", [
    ("reward:reward_task:ml", -0.1, "is -0.1, and"),
    ("reward:reward_task:groups", 1.5, "is 1.5, and"),
    ("reward:reward_task:form", "drip", "is 'drip', and"),
])
def test_a_refused_reward_setting_shows_the_value_it_was_given(name, value, shown):
    """The console shows the refusal, so it names the value that was typed (`sizes._said`)."""
    rewards = Rewards("task", (Size("reward_task", ml=0.2),), "reward_task")
    bounds = _bounds({"reward_task": Ceiling(0.0, 0.3, "mL")})
    with pytest.raises(Exceeded) as refused:
        _sizes().check_setting(rewards, bounds, name, value, engine=True)
    assert shown in str(refused.value)
