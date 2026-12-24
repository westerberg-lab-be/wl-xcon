"""One capping rule, one delivery check, one way to add a size (the PI's items 1 and 2).

The reward structure design (`docs/superpowers/specs/2026-12-19-reward-structure-design.md`
§16 items 1 and 2, approved 2026-12-19). `Bounds.cap` is the one copy of the cap, so the
size table, the hand reward and the start page cannot disagree; `Bounds.check_amount` is
what the pump's charge asks again at delivery; `Bounds.add` is the one way a size a
person entered (§8) joins an animal's limits, while `validate` and `set` still refuse to
create one. Welfare-critical: `bounds.py` is listed whole.
"""

from __future__ import annotations

import copy

import pytest

from wl_xcon.actor import Box
from wl_xcon.bounds import Bounds, Ceiling, Exceeded, Floor

NOT_MAGNITUDES = (float("nan"), float("inf"), float("-inf"), -0.1)


def _bounds() -> Bounds:
    return Bounds(
        subject="A",
        ceilings={
            "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
            "reward_big": Ceiling(value=0.30, maximum=0.60, unit="mL"),
            "out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def _state(bounds: Bounds) -> tuple:
    return (bounds.subject, copy.deepcopy(bounds.ceilings), copy.deepcopy(bounds.minima))


def test_cap_returns_the_maximum_and_a_flag_past_it_and_the_amount_below_it():
    bounds = _bounds()
    # Below: the amount itself, not capped.
    assert bounds.cap("reward_big", 0.35) == (0.35, False)
    assert bounds.cap("reward_big", 0.0) == (0.0, False)
    # Exactly the maximum is not past it.
    assert bounds.cap("reward_big", 0.60) == (0.60, False)
    # Past it: the maximum, and the flag (reward §7's worked example, 0.35 x 2 = 0.7).
    assert bounds.cap("reward_big", 0.70) == (0.60, True)
    assert bounds.cap("reward_big", 1e9) == (0.60, True)
    # Each size's own maximum, never its value or another size's maximum.
    assert bounds.cap("reward_correct", 0.50) == (0.40, True)
    assert bounds.cap("reward_correct", 0.20) == (0.20, False)
    # Asking moves nothing.
    before = _state(bounds)
    bounds.cap("reward_big", 5.0)
    assert _state(bounds) == before


def test_cap_and_check_amount_refuse_an_unknown_name_and_nan_inf_and_negative():
    bounds = _bounds()
    before = _state(bounds)
    for ask in (bounds.cap, bounds.check_amount):
        with pytest.raises(Exceeded, match="reward_jackpot"):
            ask("reward_jackpot", 0.1)
        for bad in NOT_MAGNITUDES:
            with pytest.raises(Exceeded) as refused:
                ask("reward_correct", bad)
            assert ("not a real number" in str(refused.value)
                    or "cannot be negative" in str(refused.value)), str(refused.value)
    assert _state(bounds) == before


def test_check_amount_refuses_past_the_maximum_and_moves_nothing():
    bounds = _bounds()
    before = _state(bounds)
    with pytest.raises(Exceeded) as refused:
        bounds.check_amount("reward_big", 0.7)
    sentence = str(refused.value)
    assert "reward_big" in sentence
    assert "0.7" in sentence
    assert "0.6" in sentence
    assert "mL" in sentence
    # The smallest step past it is refused too: the comparison is `>`, nothing rounded.
    with pytest.raises(Exceeded):
        bounds.check_amount("reward_big", 0.6000000000000001)
    with pytest.raises(Exceeded):
        bounds.check_amount("reward_correct", 0.41)
    assert _state(bounds) == before


def test_check_amount_accepts_exactly_the_maximum():
    bounds = _bounds()
    before = _state(bounds)
    assert bounds.check_amount("reward_big", 0.60) is None
    assert bounds.check_amount("reward_big", 0.59) is None
    # Zero is an allowed size (REW-09; `_magnitude`), and the value is not the limit.
    assert bounds.check_amount("reward_correct", 0.0) is None
    assert bounds.check_amount("reward_correct", 0.40) is None
    assert _state(bounds) == before


def test_add_refuses_an_existing_name_a_bad_number_and_a_value_past_its_maximum():
    bounds = _bounds()
    before = _state(bounds)
    by = Box("console")

    # A name that exists is refused, even with the numbers it already has.
    with pytest.raises(Exceeded, match="reward_correct"):
        bounds.add("reward_correct", 0.15, 0.40, "mL", by=by, at=1000.0)
    with pytest.raises(Exceeded, match="reward_big"):
        bounds.add("reward_big", 0.1, 0.2, "mL", by=by, at=1000.0)
    # Neither number may be anything but a magnitude.
    for bad in NOT_MAGNITUDES:
        with pytest.raises(Exceeded):
            bounds.add("reward_jackpot", bad, 0.8, "mL", by=by, at=1000.0)
        with pytest.raises(Exceeded):
            bounds.add("reward_jackpot", 0.5, bad, "mL", by=by, at=1000.0)
    # A starting value past its own maximum.
    with pytest.raises(Exceeded) as refused:
        bounds.add("reward_jackpot", 0.9, 0.8, "mL", by=by, at=1000.0)
    assert "reward_jackpot" in str(refused.value)
    assert _state(bounds) == before

    # The value at its maximum is allowed, and the size is then a limit like any other.
    bounds.add("reward_jackpot", 0.8, 0.8, "mL", by=by, at=1000.0)
    assert bounds.ceilings["reward_jackpot"] == Ceiling(value=0.8, maximum=0.8, unit="mL")
    assert bounds.cap("reward_jackpot", 1.2) == (0.8, True)
    with pytest.raises(Exceeded):
        bounds.check_amount("reward_jackpot", 0.81)
    # Asked twice, the second is refused: an added size is added once.
    with pytest.raises(Exceeded, match="reward_jackpot"):
        bounds.add("reward_jackpot", 0.5, 0.8, "mL", by=by, at=1001.0)
    assert bounds.ceilings["reward_jackpot"] == Ceiling(value=0.8, maximum=0.8, unit="mL")
    # Nothing else moved.
    assert {k: v for k, v in bounds.ceilings.items() if k != "reward_jackpot"} == before[1]
    assert bounds.minima == before[2]


def test_validate_still_refuses_to_create_a_name():
    bounds = _bounds()
    before = _state(bounds)
    with pytest.raises(Exceeded, match="refused rather than created"):
        bounds.validate("reward_jackpot", 0.1)
    with pytest.raises(Exceeded, match="refused rather than created"):
        bounds.set("reward_jackpot", 0.1, by=Box("console"))
    assert "reward_jackpot" not in bounds.ceilings
    assert _state(bounds) == before

    # Once a person added it, `validate` and `set` move it within its maximum as any size.
    bounds.add("reward_jackpot", 0.5, 0.8, "mL", by=Box("console"), at=1000.0)
    bounds.validate("reward_jackpot", 0.7)
    bounds.set("reward_jackpot", 0.7, by=Box("console"))
    assert bounds.value("reward_jackpot") == 0.7
    with pytest.raises(Exceeded):
        bounds.validate("reward_jackpot", 0.9)
