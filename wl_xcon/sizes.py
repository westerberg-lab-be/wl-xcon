"""The trial's size table: every size a trial can pay, and what each pays (XC-451; the reward
structure design's §7, §9, §10 and §13; its plan's Task 5).

**Welfare-critical: the PI's item 6, and item 10's writer** (design approved 2026-12-19; the code
comes back to him before the merge, and the whole module joins the welfare list then, the plan's
Task 20). **A rule picks a name, and this module says what the name pays** (item 6): the rules
(`rewardrules`, off the list) only choose which entry of the table a trial pays, so a wrong rule
pays the wrong size but never an amount past its maximum.

**Built at the trial boundary, never in a frame** (the plan's Global Constraints): `build` makes the
trial's `Table` before the trial starts, and a reward in a frame is a lookup in it.

**What each size pays** (§7, §9, §10):

- an **independent** size of the animal's: its entry's value in the animal's limits;
- a **linked** size: its base's amount (itself capped at the base's maximum) times its multiple,
  `reward:<size>:multiple` where a person set it, else the declared multiple;
- a **task's own** size: its `ml`, `reward:<size>:ml` where a person changed it.

Each amount goes through `Bounds.cap` against the maximum of its own name (the one cap, item 2) and
is never more than that maximum; then, **with a dose calibration**, it is rounded **down** to whole
doses, never up (the PI, 2026-12-19, "Round down, record exact"). The entry keeps the amount asked
(`uncapped_ml`), the amount after the cap and before rounding (`exact_ml`) and what is paid (`ml`,
`doses`). **The arithmetic is exact**: each number is read as the decimal a person wrote
(`Fraction(repr(x))`), so `0.6 / 0.05` is 12 doses and not 11.999..., and `ml` is the float nearest
the exact whole doses -- never above the maximum, so the delivery check (`Bounds.check_amount`)
never refuses a table's amount for a rounding error. (`welfare.dose_ml(12, 0.05)` is
`0.6000000000000001`, past a 0.6 mL maximum; the table's `ml` is `0.6`.)

**Units** (the plan's Task 5): a size is in the unit of its entry in the animal's limits, mL (a chair
rig) or doses (a kiosk; `welfare.DOSES`). In doses, a value, a multiple's product and an `ml`
converted at the calibration's volume of a dose are compared in doses. **With no calibration** (a
chair rig on the Python loop, the plan's Call 3: "mL only until the engine"), an entry is in mL,
`doses` is `None`, nothing is rounded and no dose limit applies; every maximum is enforced as ever.

**Refused at build** (`Exceeded`; the run does not start): a size with no maximum (a person enters
one first, §8); with a calibration, a size whose **maximum** is more than `MOST_DOSES` doses, the
pump's queue (§10; the controller's ruling F6: the one 15-dose rule -- every amount is capped at its
maximum, so no computed amount can pass it, and one asked past it is recorded capped); a size in
doses with no calibration; and a size in neither unit.

**The ask for a missing size writes its row here** (item 10's writer, §8): `write_added` appends
one row of `subjects/<animal>/sizes_added.jsonl` (`ADDED`), starting a line of its own after a
torn one (P38) and synced before it returns; `read_added` reads them back, refusing a row it
cannot read with a sentence naming the file and the line.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType

from wl_xcon.actor import Actor, NotAnActor, from_map, to_map
from wl_xcon.bounds import Bounds, Ceiling, Exceeded, _magnitude
from wl_xcon.declarations import is_reward_setting
from wl_xcon.rewardrules import Pick
from wl_xcon.task import (
    ANIMAL, TOKEN_ACTION_SETTING, ByChance, BySchedule, ByStreak, EveryN, Pulses, Reward, Rewards,
    Size, Token, TokenExchange, Tokens, actions_of,
)
from wl_xcon.welfare import DOSES, dose_ml

#: **The most doses one reward may be** (§10): the depth of wl-juicer's queue, read in its
#: generator's source at `d0b9144` (§22) and held equal to `bridge.QUEUE` by a test, so a reward
#: can never overflow the pump's queue whatever its form.
MOST_DOSES = 15

#: A chair rig's unit for a reward size (`kiosk.MILLILITERS` is the same word).
ML = "mL"
UNITS = (ML, DOSES)

#: The two delivery forms (§10), as the record and a person's setting write them.
POUR = "pour"
PULSES = "pulses"
FORMS = (POUR, PULSES)

#: **A maximum above this many mL per reward is warned before it is saved** (§8; the PI's "Any
#: signed-in person, warn high"; REW-03's runaway bound, `reward_correct`'s maximum).
HIGH_ML = 10.0

#: **The file of sizes people added** (§8), beside the animal's `bounds.py`.
ADDED = "sizes_added.jsonl"

#: A size's reward settings (the plan's Call 1, `reward:<size>:<field>`).
SIZE_FIELDS = ("multiple", "ml", "form", "groups", "gap_s", "delay_s")
#: A rule's, by its kind (`reward:rule:<rule>:<field>`; a block's list is
#: `reward:rule:<rule>:trials:<block>`, a word of places, the controller's ruling F17).
RULE_PREFIX = "reward:rule:"
#: **The token settings' names** (the plan's Call 1; the controller's rulings F16 and F38):
#: `reward:tokens:gain:<key>`, `reward:tokens:loss:<key>`, `reward:tokens:every` and
#: `reward:tokens:action:<name>`.
TOKENS_PREFIX = "reward:tokens:"
GAIN_PREFIX = TOKENS_PREFIX + "gain:"
LOSS_PREFIX = TOKENS_PREFIX + "loss:"
EVERY = TOKENS_PREFIX + "every"
#: **An exchange entry's `why`** (the token design's §6; the plan's Task 16).
EXCHANGE = "exchange"


@dataclass(frozen=True, slots=True)
class Entry:
    """**One size the trial can pay, and what it pays** (§10, §13). `size`, its name; `kind`, the
    declaration's (`"animal"` or `"task"`); `why`, the rule's (`default`, `named`, `hand`, ...);
    `ml`, what is paid; `uncapped_ml`, the amount asked; `exact_ml`, after the cap and before
    rounding down; `capped`, whether its maximum cut it; `doses`, whole doses (`None` with no
    calibration); `form` (`"pour"` or `"pulses"`), `groups` (doses in each group, the earlier
    groups taking the remainder), `gap_s` and `delay_s`; `spent`, the tokens an exchange entry
    spends (the plan's Task 16). `base` and `multiple` are a linked size's, for its warning and
    the run's start row; neither is in a trial's record."""

    size: str
    kind: str
    why: str
    ml: float
    uncapped_ml: float
    exact_ml: float
    capped: bool
    doses: "int | None"
    form: str
    groups: "tuple[int, ...]"
    gap_s: float
    delay_s: float
    spent: int = 0
    base: "str | None" = None
    multiple: "float | None" = None

    def as_record(self, at: float) -> dict:
        """**The trial line's `rewards[]` entry** (§13), its keys exactly and in order; `at`, when
        it was earned, on the session's wall clock."""
        return {"size": self.size, "kind": self.kind, "why": self.why, "ml": self.ml,
                "uncapped_ml": self.uncapped_ml, "exact_ml": self.exact_ml,
                "capped": self.capped, "doses": self.doses, "form": self.form,
                "groups": list(self.groups), "gap_s": self.gap_s, "delay_s": self.delay_s,
                "at": at}


def _frozen(entries: "Mapping | None" = None) -> Mapping:
    return MappingProxyType(dict(entries or {}))


@dataclass(frozen=True, slots=True)
class Table:
    """**The trial's size table** (§10): `named`, by name, every size the trial can pay, the
    default size's name holding the rule's pick (the plan's Call 2: its `size` the picked name,
    its `why` the rule's) and every other declared size under its own name, `why` `"named"`;
    `exchange`, a token balance to its exchange entry (empty until the plan's Task 16);
    `most_doses`, the most one reward may be (`MOST_DOSES`, or `inf` with no calibration);
    `sizes`, every declared size under its own name whatever the pick, which the warnings read;
    and `ml_per_dose`, the calibration it was built at (`None`: none)."""

    named: Mapping[str, Entry]
    exchange: Mapping[int, Entry] = field(default_factory=_frozen)
    most_doses: "int | float" = MOST_DOSES
    sizes: Mapping[str, Entry] = field(default_factory=_frozen)
    ml_per_dose: "float | None" = None

    def entry(self, ref: "str | Reward | object") -> Entry:
        """The entry `ref` (a name, a `Bounded` or a `Reward`) pays; `KeyError` for a name not in
        the table, which is refused with nothing charged (item 4)."""
        if isinstance(ref, Exchanged):
            try:
                return self.exchange[ref.balance]
            except KeyError:
                raise KeyError(f"a balance of {ref.balance!r} tokens has no exchange entry in this "
                               f"trial's table; an exchange not in it is refused, nothing charged"
                               ) from None
        name = _name_of(ref)
        try:
            return self.named[name]
        except KeyError:
            raise KeyError(f"{name!r} is no size in this trial's table; a size not in it is "
                           f"refused, nothing charged") from None


@dataclass(frozen=True, slots=True)
class Exchanged:
    """**A token exchange at `balance`, as a reward's reference** (the token design's §6; the plan's
    Task 16): what `Table.entry` resolves in the table's exchange entries, so a kiosk lane's exchange
    is charged by `kiosk.Kiosk.charge` exactly as its rewards are."""

    balance: int


def _name_of(ref: object) -> object:
    if isinstance(ref, Reward):
        ref = ref.ref
    return getattr(ref, "name", ref)


# --- The arithmetic, exact -----------------------------------------------------------------------


def _exact(value: float) -> Fraction:
    """`value` as the decimal a person wrote: `Fraction(repr(x))`, so `0.35 * 2` is `0.7`."""
    return Fraction(repr(float(value)))


def _calibration(ml_per_dose: "float | None") -> "Fraction | None":
    """The volume of one dose, exact, or `None`; refused (`Exceeded`, by `welfare.dose_ml`'s own
    rule) where it is not a real volume above 0."""
    if ml_per_dose is None:
        return None
    if isinstance(ml_per_dose, bool) or not isinstance(ml_per_dose, (int, float)):
        raise Exceeded(f"the calibrated volume of a dose is {ml_per_dose!r}, and it is a number "
                       f"of mL above 0")
    dose_ml(1, ml_per_dose)
    return _exact(ml_per_dose)


def _ceiling(bounds: Bounds, name: str, per_dose: "Fraction | None") -> Ceiling:
    """`name`'s entry in the animal's limits: refused with none (§8), in a unit no reward size is
    in, or in doses with no calibration to turn a dose into mL; and, with a calibration, refused
    with a maximum past `MOST_DOSES` doses (§10)."""
    ceiling = bounds.ceilings.get(name)
    if ceiling is None:
        raise Exceeded(
            f"{name!r} has no maximum in subject {bounds.subject!r}'s limits, so no trial can pay "
            f"it: a size is never paid unbounded, and a person enters its maximum before the run "
            f"starts")
    if ceiling.unit not in UNITS:
        raise Exceeded(f"{name!r} is in {ceiling.unit!r} in subject {bounds.subject!r}'s limits, "
                       f"and a reward size is in {ML} or {DOSES}")
    if ceiling.unit == DOSES and per_dose is None:
        raise Exceeded(
            f"{name!r} is in doses in subject {bounds.subject!r}'s limits, and with no dose "
            f"calibration no dose can be turned into mL; nothing is paid without one")
    if per_dose is not None:
        most = _doses_of(_exact(ceiling.maximum), ceiling.unit, per_dose)
        if most > MOST_DOSES:
            given = (f"{ceiling.maximum:g} doses" if ceiling.unit == DOSES else
                     f"{ceiling.maximum:g} mL, {float(most):.4g} doses at "
                     f"{float(per_dose):g} mL a dose")
            raise Exceeded(
                f"{name!r}'s maximum in subject {bounds.subject!r}'s limits is {given}, and one "
                f"reward is at most {MOST_DOSES} doses, the pump's queue; lower its maximum to "
                f"{MOST_DOSES} doses or fewer before the run starts")
    return ceiling


def _doses_of(amount: Fraction, unit: str, per_dose: Fraction) -> Fraction:
    return amount if unit == DOSES else amount / per_dose


def _ml_of(amount: Fraction, unit: str, per_dose: "Fraction | None") -> Fraction:
    return amount * per_dose if unit == DOSES else amount


# --- A person's settings, checked ----------------------------------------------------------------


def _said(value: object) -> str:
    return repr(value)


def _real(value: object) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


def _whole_from_1(value: object, what: str) -> int:
    if not _real(value) or value != int(value) or value < 1:
        raise Exceeded(f"{what} is {_said(value)}, and it is a whole number, 1 or more")
    return int(value)


def _from_zero(value: object, what: str) -> float:
    if not _real(value) or value < 0:
        raise Exceeded(f"{what} is {_said(value)}, and it is a finite number, 0 or more")
    return float(value)


def _value(field_: str, value: object, what: str) -> object:
    """A size's setting `field_`, checked by its own rule (item 7): a multiple a finite number above
    0; an amount a magnitude (`bounds._magnitude`); a form `"pour"` or `"pulses"`; groups a whole
    number from 1; a gap and a delay finite and not negative. `Exceeded` otherwise."""
    if field_ == "multiple":
        if not _real(value) or value <= 0:
            raise Exceeded(f"{what} is {_said(value)}, and a linked size's multiple is a finite "
                           f"number above 0")
        return float(value)
    if field_ == "ml":
        if not _real(value):
            raise Exceeded(f"{what} is {_said(value)}, and an amount is a number of mL")
        _magnitude(what, float(value))
        return float(value)
    if field_ == "form":
        if value not in FORMS or not isinstance(value, str):
            raise Exceeded(f"{what} is {_said(value)}, and a form is the word {POUR!r} or "
                           f"{PULSES!r}")
        return value
    if field_ == "groups":
        return _whole_from_1(value, what)
    return _from_zero(value, what)


def _setting(settings: Mapping[str, object], size: Size, field_: str, declared: object) -> object:
    name = f"reward:{size.name}:{field_}"
    if name not in settings:
        return declared
    return _value(field_, settings[name], f"setting {name!r}")


def _places(value: object, what: str) -> tuple[int, ...]:
    """A block's list (the controller's ruling F17): a word of places, `"3 7 12"`, or a tuple."""
    items = value.split() if isinstance(value, str) else value
    if not isinstance(items, (tuple, list)) or not items:
        raise Exceeded(f"{what} is {_said(value)}, and it names one or more trials by their "
                       f"place in the block, such as \"3 7 12\"")
    places = []
    for item in items:
        if isinstance(item, str):
            if not item.isdigit():
                raise Exceeded(f"{what} is {_said(value)}, and each place is a whole number "
                               f"from 1")
            item = int(item)
        places.append(_whole_from_1(item, what))
    return tuple(places)


# --- One size's entry ----------------------------------------------------------------------------


def _declared(rewards: Rewards, name: str) -> Size:
    """`name`'s declared size, or, for one the declaration does not name (a hand reward's
    `reward_correct` in a task-defined session, §11), the animal's own entry of that name."""
    for size in rewards.sizes:
        if size.name == name:
            return size
    return Size(name)


def _linked(size: Size) -> bool:
    return size.base is not None


def _capped_amount(size: Size, rewards: Rewards, settings: Mapping[str, object], bounds: Bounds,
                   per_dose: "Fraction | None", ceiling: Ceiling
                   ) -> tuple[Fraction, Fraction, bool, "float | None"]:
    """`size`'s amount in its ceiling's unit: asked, after the cap (`Bounds.cap`, and never past
    the maximum read exactly), whether it was capped, and a linked size's multiple."""
    unit = ceiling.unit
    multiple = None
    if _linked(size):
        base = _declared(rewards, size.base)
        base_ceiling = _ceiling(bounds, base.name, per_dose)
        if base_ceiling.unit != unit:
            raise Exceeded(
                f"{size.name!r} is in {unit} and its base {base.name!r} in {base_ceiling.unit} in "
                f"subject {bounds.subject!r}'s limits; a linked size and its base are in one unit")
        _, base_paid, _, _ = _capped_amount(base, rewards, settings, bounds, per_dose,
                                            base_ceiling)
        multiple = _setting(settings, size, "multiple", size.multiple)
        multiple = _value("multiple", multiple, f"{size.name!r}'s multiple")
        asked = base_paid * _exact(multiple)
    elif size.ml is not None:
        ml = _value("ml", _setting(settings, size, "ml", size.ml), f"{size.name!r}'s ml")
        asked = _exact(ml) if unit == ML else _exact(ml) / per_dose
    else:
        asked = _exact(ceiling.value)
    _, capped = bounds.cap(size.name, float(asked))
    most = _exact(ceiling.maximum)
    paid = min(asked, most)
    return asked, paid, capped or asked > most, multiple


def _entry(size: Size, rewards: Rewards, settings: Mapping[str, object], bounds: Bounds,
           per_dose: "Fraction | None", why: str) -> Entry:
    ceiling = _ceiling(bounds, size.name, per_dose)
    asked, paid, capped, multiple = _capped_amount(size, rewards, settings, bounds, per_dose,
                                                   ceiling)
    unit = ceiling.unit
    declared = size.form
    form = _setting(settings, size, "form", PULSES if isinstance(declared, Pulses) else POUR)
    form = _value("form", form, f"{size.name!r}'s form")
    count = _setting(settings, size, "groups",
                     declared.groups if isinstance(declared, Pulses) else 1)
    count = _whole_from_1(count, f"{size.name!r}'s groups")
    gap_s = _setting(settings, size, "gap_s", declared.gap_s if isinstance(declared, Pulses) else 0.0)
    gap_s = _from_zero(gap_s, f"{size.name!r}'s gap_s")
    delay_s = _from_zero(_setting(settings, size, "delay_s", size.delay_s),
                         f"{size.name!r}'s delay_s")
    if per_dose is None:
        doses, ml, groups = None, float(paid), ()
    else:
        doses = math.floor(_doses_of(paid, unit, per_dose))      # down, never up
        ml = float(doses * per_dose)
        groups = (doses,) if form == POUR else _split(doses, count)
    if form == POUR:
        gap_s = 0.0
    kind = rewards.kind if any(s.name == size.name for s in rewards.sizes) else ANIMAL
    return Entry(size=size.name, kind=kind, why=why, ml=ml,
                 uncapped_ml=float(_ml_of(asked, unit, per_dose)),
                 exact_ml=float(_ml_of(paid, unit, per_dose)), capped=capped, doses=doses,
                 form=form, groups=groups, gap_s=gap_s, delay_s=delay_s,
                 base=size.base, multiple=multiple)


def _split(doses: int, count: int) -> tuple[int, ...]:
    """`doses` in `count` groups, the doses `count` does not divide going to the earlier groups
    (§10)."""
    each, left = divmod(doses, count)
    return tuple(each + (1 if i < left else 0) for i in range(count))


# --- The table -----------------------------------------------------------------------------------


def _exchanged(size: Size, rewards: Rewards, settings: Mapping[str, object], bounds: Bounds,
               per_dose: "Fraction | None", balance: int) -> Entry:
    """**A per-token exchange's entry at `balance`** (the token design's §6, item T2; the plan's
    Call 9 and the controller's rulings F6 and F7): `size`'s amount per token (capped at its maximum
    as any amount is) times the tokens spent, which are the balance or, where that would pass the
    maximum, only as many as the maximum pays for (`spent`); then rounded down to whole doses with a
    calibration. The maximum is at most `MOST_DOSES` doses (`_ceiling`), so no entry passes 15
    doses. `uncapped_ml` is the whole balance's asked amount, and `capped` says the maximum cut it.
    Exact throughout (`Fraction`)."""
    ceiling = _ceiling(bounds, size.name, per_dose)
    asked, each, capped, _ = _capped_amount(size, rewards, settings, bounds, per_dose, ceiling)
    most = _exact(ceiling.maximum)
    spent = balance if each == 0 else min(balance, math.floor(most / each))
    paid = each * spent
    unit = ceiling.unit
    one = _entry(size, rewards, settings, bounds, per_dose, EXCHANGE)
    if per_dose is None:
        doses, ml, groups = None, float(paid), ()
    else:
        doses = math.floor(_doses_of(paid, unit, per_dose))      # down, never up
        ml = float(doses * per_dose)
        groups = (doses,) if one.form == POUR else _split(doses, len(one.groups) or 1)
    return replace(one, ml=ml, uncapped_ml=float(_ml_of(asked * balance, unit, per_dose)),
                   exact_ml=float(_ml_of(paid, unit, per_dose)),
                   capped=capped or spent < balance, doses=doses, groups=groups, spent=spent)


def _exchange(rewards: Rewards, settings: Mapping[str, object], bounds: Bounds,
              per_dose: "Fraction | None", own: Mapping[str, Entry],
              exchange: "TokenExchange | None", balances: range) -> dict[int, Entry]:
    """**The table's exchange entries** (item T2): for each balance in `balances` from 1, what an
    exchange at it pays. A fixed exchange pays its size's own entry and spends the whole balance (the
    plan's Call 9); a per-token one is `_exchanged`'s. None without an exchange."""
    if exchange is None:
        return {}
    if exchange.size not in own:
        raise ValueError(f"the tokens exchange for {exchange.size!r}, which is no size the "
                         f"declaration declares; nothing can be built for it")
    size = _declared(rewards, exchange.size)
    out: dict[int, Entry] = {}
    for balance in balances:
        if isinstance(balance, bool) or not isinstance(balance, int) or balance < 1:
            continue
        out[balance] = (
            _exchanged(size, rewards, settings, bounds, per_dose, balance) if exchange.per_token
            else replace(own[exchange.size], why=EXCHANGE, spent=balance))
    return out


def build(rewards: Rewards, settings: Mapping[str, object], bounds: Bounds, pick: Pick, *,
          ml_per_dose: "float | None", exchange: "TokenExchange | None" = None,
          balances: range = range(0)) -> Table:
    """**The trial's size table** (§10), built at the boundary from the declaration, a person's
    reward `settings` (the plan's Call 1 names; each re-checked here by its own rule), the
    animal's limits, the rule's `pick` and the dose calibration (`None`: none, Call 3); **and, for a
    task declaring tokens, its exchange's entries** (`exchange`, the declaration's; item T2), one
    for each balance in `balances` from 1 (`_exchange`), each `why` `"exchange"`.
    `Exceeded` for a size with no maximum, a maximum past `MOST_DOSES` doses, a setting its rule
    refuses; `ValueError` for a pick, or an exchange, of a size the declaration does not declare."""
    per_dose = _calibration(ml_per_dose)
    own = {size.name: _entry(size, rewards, settings, bounds, per_dose, "named")
           for size in rewards.sizes}
    if pick.size not in own:
        raise ValueError(f"the rule picked {pick.size!r}, which is no size the declaration "
                         f"declares; nothing can be built for it")
    named = dict(own)
    named[rewards.default] = replace(own[pick.size], why=pick.why)
    exchanged = _exchange(rewards, settings, bounds, per_dose, own, exchange, balances)
    return Table(named=_frozen(named), exchange=_frozen(exchanged),
                 most_doses=math.inf if per_dose is None else MOST_DOSES,
                 sizes=_frozen(own), ml_per_dose=ml_per_dose)


def now(name: str, rewards: Rewards, settings: Mapping[str, object], bounds: Bounds, *,
        ml_per_dose: "float | None", why: str = "hand") -> Entry:
    """**One size at its current amount** (§11, the hand reward): `name` as `build` would pay it
    under its own name, `why` `"hand"`. A name the declaration does not declare is the animal's
    own entry of that name (`reward_correct`, the usual size, in a task-defined session), capped
    and refused as any."""
    return _entry(_declared(rewards, name), rewards, settings, bounds, _calibration(ml_per_dose),
                  why)


# --- What the console warns ----------------------------------------------------------------------


def _mL(value: float) -> str:
    return f"{value:.2f} mL"


def _warned(entry: Entry, base: "Entry | None", bounds: Bounds, task: bool,
            ml_per_dose: "float | None") -> list[str]:
    """`entry`'s warnings: its cap (§7, §9) and its paying nothing for less than a dose."""
    said = []
    if entry.capped:
        if entry.base is not None and base is not None:
            if base.ml > 0:
                contrast = f"{entry.ml / base.ml:.1f} times {entry.base}"
            else:
                contrast = f"{entry.base} pays nothing"
            said.append(f"{entry.size} is capped at its maximum, {_mL(entry.exact_ml)}: "
                        f"{contrast}, not the {entry.multiple:g} times set.")
        elif task:
            said.append(f"{entry.size} is set by the task at {_mL(entry.uncapped_ml)}; this "
                        f"animal's maximum is {_mL(entry.exact_ml)}; it will pay {_mL(entry.ml)}")
        else:
            said.append(f"{entry.size}'s value in subject {bounds.subject!r}'s limits, "
                        f"{_mL(entry.uncapped_ml)}, is past its maximum, {_mL(entry.exact_ml)}; "
                        f"it will pay {_mL(entry.ml)}")
    if entry.doses == 0:
        if entry.exact_ml > 0:
            said.append(f"{entry.size} pays nothing: its {entry.exact_ml:g} mL is less than one "
                        f"dose, {ml_per_dose:g} mL, and an amount pays the whole doses below it")
        else:
            said.append(f"{entry.size} pays nothing: its amount is 0 mL")
    return said


def warnings(table: Table, rewards: Rewards, bounds: Bounds) -> tuple[str, ...]:
    """**The table's warnings, for the console's list** (§7, §9): each capped size, a linked one
    with the contrast it actually pays, a task's own in its loud sentence; and each size that pays
    no dose. In the declaration's order."""
    said: list[str] = []
    for size in rewards.sizes:
        entry = table.sizes[size.name]
        base = table.sizes.get(size.base) if size.base is not None else None
        said += _warned(entry, base, bounds, size.ml is not None, table.ml_per_dose)
    return tuple(said)


# --- A person's change, checked as it is offered -------------------------------------------------


def check_setting(rewards: Rewards, bounds: Bounds, name: str, value: object, *,
                  settings: "Mapping[str, object] | None" = None,
                  ml_per_dose: "float | None" = None, engine: bool = False,
                  tokens: "Tokens | None" = None,
                  actions: "Mapping[str, int] | None" = None) -> "str | None":
    """**A reward setting a person offers, checked while they are looking** (item 7): refused
    (`Exceeded`, the sentence saying why) for a name that is no setting of this declaration, a
    value its rule refuses, a task's own amount past its maximum (§9: cap-and-warn is for the
    task file, which nobody watches as it loads), and, on the Python loop (`engine` false, the
    controller's ruling F5), pulses or a delay above 0, naming the Rust engine. Returns a warning
    -- a multiple whose size is then capped, a delay past 10 s -- or `None`. Lowering is never
    refused for being a reward change. `settings` are the ones in force, `ml_per_dose` the
    session's calibration. **A token setting** (`reward:tokens:*`; the controller's ruling F38)
    is checked against the task's `tokens` and its `Token`s' counts by name (`actions`,
    `token_actions`): `_check_tokens`."""
    from wl_xcon.check import DELAY_WARNED_PAST_S, PACER_SAID

    settings = dict(settings or {})
    per_dose = _calibration(ml_per_dose)
    if not is_reward_setting(name):
        raise Exceeded(f"{name!r} is not a reward setting (reward:<size>:<field> or "
                       f"reward:rule:<rule>:<field>)")
    parts = name.split(":")
    what = f"setting {name!r}"
    if name.startswith(TOKENS_PREFIX):
        return _check_tokens(tokens, actions or {}, name, value, what)
    if len(parts) >= 4 and parts[1] == "rule":
        return _check_rule(rewards, parts, value, what)
    sizes = {size.name: size for size in rewards.sizes}
    if len(parts) != 3 or parts[1] not in sizes:
        raise Exceeded(f"{what} names no size this task declares ({', '.join(sizes) or 'none'})")
    size, field_ = sizes[parts[1]], parts[2]
    allowed = ["form", "groups", "gap_s", "delay_s"]
    if _linked(size):
        allowed.insert(0, "multiple")
    if size.ml is not None:
        allowed.insert(0, "ml")
    if field_ not in allowed:
        raise Exceeded(f"{what} is no setting of size {size.name!r}, whose settings are "
                       f"{', '.join(allowed)}")
    checked = _value(field_, value, what)
    if not engine and (checked == PULSES or (field_ == "delay_s" and checked > 0)):
        raise Exceeded(PACER_SAID.format(size=size.name,
                                         what="pulses" if field_ == "form" else "a delay"))
    if field_ == "delay_s" and checked > DELAY_WARNED_PAST_S:
        return f"{size.name}'s delay is {checked:g} s, past {DELAY_WARNED_PAST_S:g} s"
    if field_ not in ("multiple", "ml"):
        return None
    settings[name] = checked
    entry = _entry(size, rewards, settings, bounds, per_dose, "named")
    if not entry.capped:
        return None
    if field_ == "ml":
        raise Exceeded(f"{size.name} may not exceed {entry.exact_ml:g} mL for {bounds.subject} "
                       f"(asked for {checked:g}); the previous value stands")
    base = _entry(_declared(rewards, size.base), rewards, settings, bounds, per_dose, "named")
    return _warned(entry, base, bounds, False, ml_per_dose)[0]


def _check_rule(rewards: Rewards, parts: list[str], value: object, what: str) -> None:
    rules = {rule.name: rule for rule in rewards.rules}
    rule = rules.get(parts[2])
    if rule is None:
        raise Exceeded(f"{what} names no rule this task declares ({', '.join(rules) or 'none'})")
    if len(parts) == 5 and parts[3] == "trials" and isinstance(rule, BySchedule) \
            and rule.trials is not None and parts[4]:
        _places(value, what)
        return None
    if len(parts) == 4:
        field_ = parts[3]
        if isinstance(rule, ByChance) and field_ == "one_in" \
                or isinstance(rule, ByStreak) and field_ == "after" \
                or isinstance(rule, BySchedule) and field_ == "every" and rule.every is not None:
            _whole_from_1(value, what)
            return None
        if isinstance(rule, BySchedule) and field_ == "every_s" and rule.every_s is not None:
            _from_zero(value, what)
            return None
    raise Exceeded(f"{what} is no setting of rule {rule.name!r}")


def _check_tokens(tokens: "Tokens | None", actions: Mapping[str, int], name: str, value: object,
                  what: str) -> None:
    """**A token setting, by its own rule** (the plan's Call 1; the controller's rulings F16 and
    F38): an outcome's or a condition's gain or loss the tokens declare, and the every-N trigger's
    count where they declare one, each a whole number from 1; a `Token`'s count a whole number of
    its declared count's sign, never 0 (+n gains n, -n loses n). Refused otherwise, as is any of
    them for a task declaring no tokens."""
    if tokens is None:
        raise Exceeded(f"{what} is a token setting, and this task declares no tokens")
    for prefix, declared in ((GAIN_PREFIX, tokens.gain), (LOSS_PREFIX, tokens.loss)):
        if name.startswith(prefix):
            key = name[len(prefix):]
            if key not in declared:
                raise Exceeded(f"{what} names no {prefix.split(':')[2]} these tokens declare "
                               f"({', '.join(declared) or 'none'})")
            _whole_from_1(value, what)
            return None
    if name == EVERY:
        if not any(isinstance(trigger, EveryN) for trigger in tokens.triggers):
            raise Exceeded(f"{what} is the every-N exchange's count, and these tokens declare no "
                           f"EveryN trigger")
        _whole_from_1(value, what)
        return None
    if name.startswith(TOKEN_ACTION_SETTING):
        token = name[len(TOKEN_ACTION_SETTING):]
        if token not in actions:
            raise Exceeded(f"{what} names no Token this task has ({', '.join(actions) or 'none'})")
        declared = actions[token]
        if not _real(value) or value != int(value) or value == 0 or (value > 0) != (declared > 0):
            sign = "a gain, 1 or more" if declared > 0 else "a loss, -1 or less"
            raise Exceeded(f"{what} is {_said(value)}, and Token {token!r} is {sign}, a whole "
                           f"number; its sign is the task's")
        return None
    raise Exceeded(f"{what} is no token setting (reward:tokens:gain:<key>, "
                   f"reward:tokens:loss:<key>, reward:tokens:every or "
                   f"reward:tokens:action:<name>)")


def token_actions(structures: Mapping[str, object]) -> dict[str, int]:
    """**Each `Token`'s declared count, by its name** (the controller's ruling F16), over a task's
    trial structures: the defaults of `reward:tokens:action:<name>`."""
    found: dict[str, int] = {}
    for trial in structures.values():
        for _, action in actions_of(trial):
            if isinstance(action, Token):
                found.setdefault(action.name, action.count)
    return found


def defaults(rewards: Rewards, tokens: "Tokens | None" = None,
             actions: "Mapping[str, int] | None" = None) -> dict[str, object]:
    """**Every reward setting's default, by the plan's Call 1 names**: each size's form, groups,
    gap and delay, a linked size's multiple and a task's own size's amount; each rule's count, a
    timed schedule's seconds and a block's list as a word of places; **and, for a task declaring
    `tokens`, the token ones** (the plan's Task 16): each outcome's and condition's gain and loss,
    the every-N exchange's count, and each `Token`'s count (`actions`, by name)."""
    out: dict[str, object] = {}
    for size in rewards.sizes:
        at = f"reward:{size.name}:"
        if size.ml is not None:
            out[at + "ml"] = size.ml
        if _linked(size):
            out[at + "multiple"] = size.multiple
        pulsed = isinstance(size.form, Pulses)
        out[at + "form"] = PULSES if pulsed else POUR
        out[at + "groups"] = size.form.groups if pulsed else 1
        out[at + "gap_s"] = size.form.gap_s if pulsed else 0.0
        out[at + "delay_s"] = size.delay_s
    for rule in rewards.rules:
        at = f"{RULE_PREFIX}{rule.name}:"
        if isinstance(rule, ByChance):
            out[at + "one_in"] = rule.one_in
        elif isinstance(rule, ByStreak):
            out[at + "after"] = rule.after
        elif isinstance(rule, BySchedule):
            if rule.every is not None:
                out[at + "every"] = rule.every
            if rule.every_s is not None:
                out[at + "every_s"] = rule.every_s
            for block, places in (rule.trials or {}).items():
                out[f"{at}trials:{block}"] = " ".join(str(place) for place in places)
    if tokens is not None:
        for key, count in tokens.gain.items():
            out[GAIN_PREFIX + key] = count
        for key, count in tokens.loss.items():
            out[LOSS_PREFIX + key] = count
        for trigger in tokens.triggers:
            if isinstance(trigger, EveryN):
                out[EVERY] = trigger.n
        for token, count in (actions or {}).items():
            out[TOKEN_ACTION_SETTING + token] = count
    return out


# --- The sizes people added (§8; item 10's writer) -----------------------------------------------


@dataclass(frozen=True, slots=True)
class Added:
    """**A size a person added to an animal's limits** (§8): its `name`, starting `value` and
    `maximum` in `unit` (mL on a rig, doses on a kiosk), who entered it (`by`) and when (`at`, the
    wall clock), the run it was asked for (`run`, `None` outside one), and whether a maximum above
    `HIGH_ML` mL was warned and accepted (`warned_high`)."""

    name: str
    value: float
    maximum: float
    unit: str
    by: Actor
    at: float
    run: "int | None"
    warned_high: bool


_ROW = ("name", "value", "maximum", "unit", "by", "at", "run", "warned_high")


def _added_fault(added: Added) -> "str | None":
    """What is wrong with `added` as a row, or `None`: the checks the writer and the reader share."""
    name = added.name
    if not isinstance(name, str) or not name or ":" in name:
        return f"its name is {name!r}, and a size's name is text, not empty, without ':'"
    if added.unit not in UNITS:
        return f"its unit is {added.unit!r}, and a reward size is in {ML} or {DOSES}"
    for what in ("value", "maximum"):
        number = getattr(added, what)
        if not _real(number) or number < 0:
            return f"its {what} is {number!r}, and it is a finite number, 0 or more"
    if added.value > added.maximum:
        return (f"its starting value {added.value!r} is past its maximum {added.maximum!r}")
    if not isinstance(added.warned_high, bool):
        return f"its warned_high is {added.warned_high!r}, and it is true or false"
    if added.unit == ML and added.maximum > HIGH_ML and not added.warned_high:
        return (f"its maximum is {added.maximum!r} mL, above {HIGH_ML:g} mL per reward, and no "
                f"warning was accepted for it")
    if not _real(added.at):
        return f"its time is {added.at!r}, and it is a real number of seconds"
    run = added.run
    if run is not None and (isinstance(run, bool) or not isinstance(run, int) or run < 0):
        return f"its run is {run!r}, and it is a run's number or null"
    try:
        to_map(added.by)
    except TypeError:
        return f"who entered it is {added.by!r}, and it is a person or the rig"
    return None


def write_added(path: Path, added: Added) -> None:
    """**Append `added` to `path`** (item 10's writer, §8): one JSON row, **starting a line of its
    own** where a killed process left the last one torn (P38), and **synced** to the disk -- the
    file, and the folder when the file is new -- before it returns. `Exceeded` for a row the reader
    would refuse, nothing written."""
    fault = _added_fault(added)
    if fault is not None:
        raise Exceeded(f"the size {added.name!r} is not saved: {fault}")
    row = {"name": added.name, "value": added.value, "maximum": added.maximum,
           "unit": added.unit, "by": to_map(added.by), "at": added.at, "run": added.run,
           "warned_high": added.warned_high}
    data = (json.dumps(row) + "\n").encode("utf-8")
    new = not path.exists()
    with open(path, "a+b", buffering=0) as out:
        if out.seek(0, os.SEEK_END):
            out.seek(-1, os.SEEK_END)
            if out.read(1) != b"\n":
                data = b"\n" + data
        while data:
            data = data[out.write(data):]
        os.fsync(out.fileno())
    if new:
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)


class Unreadable(ValueError):
    """A row of `sizes_added.jsonl` that cannot be read (§8): refused, naming the file and the line,
    never guessed at -- a person repairs the file."""


def read_added(path: Path) -> tuple[Added, ...]:
    """**The sizes people added**, from `path` in order; none where there is no file. `Unreadable`
    for a line that is not a row of JSON, or not a size's row, naming the file and the line."""
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return ()
    except UnicodeDecodeError as why:
        raise Unreadable(f"{path} is not UTF-8 text ({why}); a person repairs it") from None
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    out = []
    for number, line in enumerate(lines, start=1):
        try:
            row = json.loads(line)
        except ValueError:
            raise _refused(path, number, f"not a row of JSON ({line[:60]!r})") from None
        if not isinstance(row, dict) or set(row) != set(_ROW):
            raise _refused(path, number, f"not a size's row, which has exactly {', '.join(_ROW)}")
        try:
            by = from_map(row["by"])
        except NotAnActor as why:
            raise _refused(path, number, f"who entered it cannot be read ({why})") from None
        added = Added(**{**row, "by": by})
        fault = _added_fault(added)
        if fault is not None:
            raise _refused(path, number, fault)
        out.append(added)
    return tuple(out)


def _refused(path: Path, number: int, why: str) -> Unreadable:
    return Unreadable(f"{path}, line {number}: {why}; a person repairs the file before a run "
                      f"reads it, as nothing here guesses")


# --- The ask for a missing size (§8; item 10) -----------------------------------------------------


def lacking(rewards: Rewards, bounds: Bounds) -> tuple[str, ...]:
    """**The sizes `rewards` pays that have no maximum in the animal's limits** (§8, item 10), in
    the declaration's order, each once: every declared size, and the base of each linked size (the
    controller's ruling F40, which covers every size a token exchange pays, since one must be
    declared). What the run's pre-flight item fails on (`preflight.missing_sizes`) and the page
    asks a person for, from one list."""
    names: list[str] = []
    for size in rewards.sizes:
        for name in (size.name, size.base):
            if isinstance(name, str) and name not in names:
                names.append(name)
    return tuple(name for name in names if name not in bounds.ceilings)


def latest_added(rows: "tuple[Added, ...]") -> "dict[str, Added]":
    """**Each added size's row in force**, by name, in the order the names first appear: the latest
    row of each (the PI's ruling R-E, 2026-12-21: a change on the console writes a new row, the
    latest for a name wins, and the history stays)."""
    out: dict[str, Added] = {}
    for row in rows:
        out[row.name] = row
    return out


def unwarned_high(rows: "tuple[Added, ...]", ml_per_dose: "float | None") -> tuple[str, ...]:
    """**An added size in doses whose maximum is above `HIGH_ML` mL at `ml_per_dose`, its warning
    never accepted** (the final review's M-9): a sentence for each row in force (`latest_added`)
    so; none without a calibration, which a size in doses is judged by, or for one in mL, whose
    row the reader judges itself (`read_added`)."""
    per_dose = _calibration(ml_per_dose)
    if per_dose is None:
        return ()
    out = []
    for row in latest_added(rows).values():
        if row.unit == DOSES and not row.warned_high:
            maximum_ml = _exact(row.maximum) * per_dose
            if maximum_ml > _exact(HIGH_ML):
                out.append(f"the added size {row.name!r}'s maximum is {row.maximum:g} doses, "
                           f"{float(maximum_ml):g} mL at this calibration, above {HIGH_ML:g} mL per "
                           f"reward, and no warning was accepted for it")
    return tuple(out)


def unrecorded(path: Path, recorded: "dict | frozenset | set", since: float) -> tuple[str, ...]:
    """**The sizes added to an animal's limits during a session that its `config.json` lacks**
    (item 10; the controller's ruling F10): the names of `path`'s rows (`read_added`) entered at or
    after `since`, the session's departure, which `recorded`, the names of the ceilings its
    `config.json` holds, does not. Each was written by `taskd.Session._add_size` in that session,
    since no other session of the animal opens while its return is missing, and the process was
    killed before `config.json` was rewritten: a resume takes each as the size it is, from its row
    (`service.Service._resume`), and repairs `config.json`. **And each changed in that session**
    (the PI's ruling R-E, 2026-12-21): its latest row's value, maximum or unit not the ceiling
    `recorded` holds, where `recorded` maps names to ceilings as `config.json` writes them.
    `Unreadable` as `read_added`."""
    out = []
    for row in latest_added(read_added(path)).values():
        if row.at < since:
            continue
        held = recorded.get(row.name) if isinstance(recorded, dict) else None
        if row.name not in recorded or (isinstance(held, dict) and (
                held.get("value"), held.get("maximum"), held.get("unit"))
                != (row.value, row.maximum, row.unit)):
            out.append(row.name)
    return tuple(out)


#: **A maximum above `HIGH_ML` mL per reward a person has not accepted** (§8; the PI, 2026-12-19,
#: "Any signed-in person, warn high"), the sentence the ask refuses it with.
HIGH_UNACCEPTED = ("a maximum of {maximum} mL per reward is above 10 mL, the runaway bound "
                   "(REW-03); accept the warning to save it")


def ask(path: Path, bounds: Bounds, name: str, value: float, maximum: float, *, unit: str,
        by: Actor, at: float, run: "int | None", accept_high: bool,
        ml_per_dose: "float | None" = None) -> Added:
    """**A person's answer to the ask for a missing size** (item 10, §8; the controller's ruling F9:
    every check of the item here, its caller thin): `name`'s starting `value` and `maximum` in
    `unit` -- the unit the session pays in, mL on a chair rig, doses on a kiosk -- entered by `by`
    at `at` for run `run`, saved as one row of `path` (`write_added`) and added to `bounds`
    (`Bounds.add`), in that order, so a row that cannot be written adds nothing. Returns the row.

    **And a change of a size added so** (the PI's ruling R-E, 2026-12-21: "done on the console,
    where the size was added"): a name `path` already holds is changed the same way -- its new row
    written, with who and when, the latest row of a name standing and the history kept, then
    `bounds` amended (`Bounds.amend`), in its own unit -- under every check below.

    Refused (`Exceeded`), nothing written and nothing added: a name `bounds.py` defines (a size there
    is its file's, and the one there stands); a starting value or maximum that is not a real number, 0 or more; a
    starting value past its maximum; a unit the animal's other reward entries are not in, or one
    that is no reward size's; a size in doses with no dose calibration, whose maximum in mL cannot
    be judged; and **a maximum above `HIGH_ML` mL per reward unless `accept_high`**, the person
    having accepted the warning (`HIGH_UNACCEPTED`), when the row records it (`warned_high`).
    `Bounds.add`'s own checks run on a copy of the limits before the row is written."""
    def refused(why: str) -> Exceeded:
        return Exceeded(f"the size {name!r} is not saved: {why}")

    if not isinstance(name, str):
        raise refused("its name is no text")
    added_before = name in latest_added(read_added(path)) and name in bounds.ceilings
    if (name in bounds.ceilings or name in bounds.minima) and not added_before:
        raise refused(f"it is in subject {bounds.subject!r}'s limits already; a size is added "
                      f"once, and the one there stands")
    if added_before and unit != bounds.ceilings[name].unit:
        raise refused(f"it is in {bounds.ceilings[name].unit}, and a change of it in {unit} is "
                      f"refused; its unit stays the one it was added in")
    for what, number in (("starting value", value), ("maximum", maximum)):
        if not _real(number) or number < 0:
            raise refused(f"its {what} is {number!r}, and it is a finite number, 0 or more")
    if value > maximum:
        raise refused(f"its starting value {value:g} is past its maximum {maximum:g}")
    if unit not in UNITS:
        raise refused(f"it would be in {unit!r}, and a reward size is in {ML} or {DOSES}")
    others = sorted({ceiling.unit for other, ceiling in bounds.ceilings.items()
                     if ceiling.unit in UNITS and other != name})
    if others and others != [unit]:
        raise refused(f"it would be in {unit}, and subject {bounds.subject!r}'s other reward "
                      f"entries are in {' and '.join(others)}")
    if not isinstance(accept_high, bool):
        raise refused(f"whether its warning was accepted is {accept_high!r}, true or false")
    if unit == ML:
        maximum_ml = _exact(maximum)
    else:
        per_dose = _calibration(ml_per_dose)
        if per_dose is None:
            raise refused("it is in doses, and with no dose calibration its maximum in mL cannot "
                          "be judged against 10 mL")
        maximum_ml = _exact(maximum) * per_dose
    high = maximum_ml > _exact(HIGH_ML)
    if high and not accept_high:
        raise refused(HIGH_UNACCEPTED.format(maximum=f"{float(maximum_ml):g}"))
    added = Added(name=name, value=float(value), maximum=float(maximum), unit=unit, by=by, at=at,
                  run=run, warned_high=high)
    join = Bounds.amend if added_before else Bounds.add
    join(replace(bounds, ceilings=dict(bounds.ceilings)), name, added.value, added.maximum, unit,
         by, at)
    write_added(path, added)
    join(bounds, name, added.value, added.maximum, unit, by, at)
    return added


__all__ = ["ADDED", "Added", "Entry", "FORMS", "HIGH_ML", "HIGH_UNACCEPTED", "MOST_DOSES", "ML",
           "POUR", "PULSES", "Table", "UNITS", "Unreadable", "ask", "build", "check_setting",
           "defaults", "is_reward_setting", "lacking", "latest_added", "now", "read_added",
           "unrecorded", "unwarned_high", "warnings", "write_added"]
