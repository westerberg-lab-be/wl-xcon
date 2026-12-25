"""**The token exchange: tokens into fluid through the trial's size table** (XC-289; the reward
structure plan's Task 16 and its Review Focus 3 and 4; the token economy design's §5, §6 and §10, and
its welfare items T1, T2, T3 and T6, approved by the PI 2026-12-19).

- **An exchange pays a reward, through the reward structure** (§6): the trial's size table holds one
  exchange entry for each balance the trial can reach (T2, `sizes.build`), each capped at the size's
  maximum and in whole doses. **A per-token exchange spends only the tokens it paid for** (the plan's
  Call 9 and the controller's ruling F7): six tokens at 0.1 mL against a 0.4 mL maximum pay 0.4 mL,
  spend four and keep two, and the record keeps the uncapped 0.6 mL. **A fixed one spends the whole
  positive balance.** Nothing is exchanged at a balance of 0 or below.
- **The bank's row is written before the reward is commanded** (T1, `exchange.exchange`), and synced
  to `controls.jsonl` (the controller's ruling F8), and the reward is paid by the rig's lookup of the
  balance in the table (`welfare.Rig.exchange`), charged as any reward is (`Welfare.deliver`).
- **Every N completed trials and the end of a block pay at the boundary** (T3, `exchange.due`,
  `exchange.at_boundary`), before the triggering trial's line is written, so its mL is in that line's
  `fluid_ml` and `rewards` once, with `why` `"exchange"`; the next trial waits for the pour.
- **A crash** (T6): a run that goes on rebuilds its balance from the last line's `end` and the hand
  rows after it, and its count of completed trials; an exchange its process died in is spent in the
  record, charged once, and never paid again; the `session resumed` row says how many trials' token
  changes may be missing.

The sessions are `wlx taskd`'s service on the simulators, the reference search task declaring tokens:
engine test material, run only in the simulator. The kill test kills a real process (SIGKILL) at each
step of an exchange (`tests/_token_killed.py`). The new names are imported inside each test, so that
before they exist a test fails rather than erroring at collection.
"""

from __future__ import annotations

import json
import math
import os
import random
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

from test_reward_console import _declaring
from test_start_block import JAKE, UNKNOWN, _jsonl, _open, _service, _start, _step, _trial, _xcon
from wl_xcon.bounds import Bounds, Ceiling, Exceeded, Floor
from wl_xcon.link import CheckRun, ResumeSession, SetParameter, Stop

#: The test animal's limits: its usual size, a jackpot, and `reward_token`, 0.1 mL a token against a
#: 0.4 mL maximum, the per-token exchange's size.
LIMITS = '''from wl_xcon.bounds import Bounds, Ceiling, Floor

BOUNDS = Bounds(
    subject="testmonk",
    ceilings={
        "reward_correct": Ceiling(value=0.35, maximum=0.80, unit="mL"),
        "jackpot": Ceiling(value=0.30, maximum=0.50, unit="mL"),
        "reward_token": Ceiling(value=0.10, maximum=0.40, unit="mL"),
        "out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s"),
    },
    minima={"daily_fluid": Floor(value=20.0, unit="mL")},
)
'''
#: The task's sizes: the animal's, the exchange's among them.
REWARDS = ("Rewards('animal', (Size('reward_correct'), Size('jackpot'), Size('reward_token')), "
           "'reward_correct')")
#: A correct trial gains one, beside its saccade's `Token`: two a right trial, ten at most.
TOKENS = ("Tokens(gain={{'correct': 1}}, loss={{}}, max_balance=10, debt=False, "
          "triggers={triggers}, exchange=TokenExchange({size!r}, {per_token}), "
          "look=TokenLook('disc', Gray(40.0), Polar(10.0, 270.0), 0.8, 1.2), debt_warn_trials=20)")
#: Every third completed trial, a per-token exchange of `reward_token`.
EVERY_3 = dict(triggers="(EveryN(3),)", size="reward_token", per_token=True)
#: **Every field of an `exchange_owed` and an `exchange_refused` row** (XC-955), as
#: `docs/pending-wl-preproc-amendments.md` tells wl-xpreproc.
NO_FLUID_ROW = {"kind", "by", "at", "at_local", "trial_index", "event_code", "run", "reason", "why",
                "balance"}
#: The amount `reward_correct` pays, and a per-token exchange at most.
CORRECT_ML, EXCHANGE_ML = 0.35, 0.40
SESSION = "2027-01-14_01"


def _token_task(tmp_path, stages: list[str], *, limits: str = LIMITS, **tokens) -> tuple:
    """`--subjects`, `--tasks` and `--root` for a service whose `search.py` plays `stages` in plan
    `train`, in order (`Fixed`), declares `REWARDS` and the tokens `TOKENS` with `tokens` in it,
    and gains a `Token(1, "saccade")` on the saccade to the target; the animal's limits `limits`."""
    folders = _declaring(tmp_path, REWARDS, stages, order="Fixed()")
    (folders[0] / "testmonk" / "bounds.py").write_text(limits)
    path = folders[1] / "search.py"
    text = path.read_text()
    # The search's own import of the vocabulary is the first, ahead of the plan that names `Fixed`.
    text = text.replace("from wl_xcon.task import (",
                        "from wl_xcon.task import Fixed, Token\nfrom wl_xcon.task import (", 1)
    old = "do=[Mark(4098)]"
    assert text.count(old) == 1, old
    text = text.replace(old, 'do=[Mark(4098), Token(1, "saccade")]', 1)
    declared = {**EVERY_3, **tokens}
    text += ("from wl_xcon.photometry import Gray\n"
             "from wl_xcon.task import EndOfBlock, EveryN, Polar, TokenExchange, TokenLook, Tokens\n"
             "TASK = _dataclasses.replace(TASK, tokens=" + TOKENS.format(**declared) + ")\n")
    path.write_text(text)
    return folders


def _stage(name: str, trials: int) -> str:
    """A stage `name` of `trials` trials of one object, every trial counting (`EVERY_TRIAL`)."""
    from test_start_block import _stage as _block

    return _block(name, set_size=1, extra=f", trials={trials}")


def _plays(service, script: list[str], at: dict | None = None, *,
           dies_at: int | None = None) -> None:
    """The open session's animal plays `script`; `at[n]` is called with the session as trial `n`'s
    world is built, before its start row; the run is stopped by a person once `script` is played,
    or, at trial `dies_at`, its process stopped there by Ctrl-C at `wlx taskd`'s terminal, after
    `at[dies_at]`."""
    session = service.session

    def built(trial, values, index):
        if at and index in at:
            at[index](session)
        if index == dies_at:
            raise KeyboardInterrupt
        if dies_at is None and index == len(script) - 1:
            service.link.queue(Stop(by=JAKE))
        return _trial(script[index], values)

    session.world = built


def _opened(folders):
    service = _service(folders)
    _step(service, _open())
    return service


def _run(service, script: list[str], at: dict | None = None) -> None:
    _plays(service, script, at)
    _step(service, _start(acknowledged=(*UNKNOWN,)))


def _lines(folders) -> list[dict]:
    return _jsonl(_xcon(folders) / "trials.jsonl")


def _controls(folders, kind: str) -> list[dict]:
    return [row for row in _jsonl(_xcon(folders) / "controls.jsonl") if row["kind"] == kind]


def _exchanges(line: dict) -> list[dict]:
    return [entry for entry in line["rewards"] if entry["why"] != "default"]


def _exchanged(line: dict) -> list[dict]:
    return [change for change in line["tokens"]["changes"] if change["kind"] == "exchange"]


def _limits(**ceilings) -> Bounds:
    """The piece tests' animal: every maximum 15 doses or fewer at each calibration they draw, and
    `ceilings` over them."""
    held = {"reward_correct": Ceiling(value=0.15, maximum=0.30, unit="mL"),
            "jackpot": Ceiling(value=0.30, maximum=0.30, unit="mL"),
            "reward_token": Ceiling(value=0.10, maximum=0.40, unit="mL"),
            "out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s")}
    held.update(ceilings)
    return Bounds(subject="A", ceilings=held, minima={"daily_fluid": Floor(value=20.0, unit="mL")})


def _rewards():
    from wl_xcon.task import Rewards, Size

    return Rewards("animal", (Size("reward_correct"), Size("jackpot"), Size("reward_token")),
                   "reward_correct")


def _built(bounds: Bounds, size: str, per_token: bool, balances, *, ml_per_dose=None,
           settings=None):
    from wl_xcon.rewardrules import Pick
    from wl_xcon.sizes import build
    from wl_xcon.task import TokenExchange

    return build(_rewards(), settings or {}, bounds, Pick("reward_correct", "default"),
                 ml_per_dose=ml_per_dose, exchange=TokenExchange(size, per_token),
                 balances=balances)


def _bank(balance: int, *, debt: bool = False, most: int = 10, size: str = "reward_token",
          per_token: bool = True):
    """A run's bank of the test economy, at `balance`."""
    from wl_xcon.photometry import Gray
    from wl_xcon.task import EveryN, Polar, TokenExchange, TokenLook, Tokens
    from wl_xcon.tokens import Bank

    bank = Bank(Tokens(gain={"correct": 1}, loss={"wrong_target": 1}, max_balance=most, debt=debt,
                       triggers=(EveryN(3),), exchange=TokenExchange(size, per_token),
                       look=TokenLook("disc", Gray(40.0), Polar(10.0, 270.0), 0.8, 1.2),
                       debt_warn_trials=20), {})
    if balance:
        bank.change(balance, None, "hand", by=JAKE)
    return bank


def _rig(bounds: Bounds, table):
    from wl_xcon.dio import Simulated as Card
    from wl_xcon.welfare import Deployment, Rig, Simulated, Welfare

    welfare = Welfare(bounds=bounds, pump=Simulated(), already_today=0.0,
                      deployment=Deployment.RIG_FIXED)
    return Rig(card=Card(), welfare=welfare, wall_clock=lambda: 1_700_000_000.0, table=table)


# --- the table's exchange entries (T2) --------------------------------------------------------------


def test_six_tokens_at_0_1_against_0_4_pay_0_4_spend_four_keep_two_and_record_0_6_uncapped():
    """Token §6's worked example, through the table and the exchange: the entry for six tokens pays
    0.4 mL, spends four, and keeps the asked 0.6 mL and the cap flag; the exchange writes the bank's
    row (spent four, kept two), charges 0.4 mL and leaves two in the bank. With a dose calibration
    the same in whole doses. A per-token amount that does not divide the maximum spends only the
    tokens it paid for (F7: 0.15 mL a token against 0.4 mL spends two and pays 0.3 mL), and the
    arithmetic is exact (0.1 mL a token against 0.3 mL spends three, not the float's two)."""
    from wl_xcon import exchange

    bounds = _limits()
    table = _built(bounds, "reward_token", True, range(1, 11))
    six = table.exchange[6]
    assert (six.size, six.why, six.spent, six.capped) == ("reward_token", "exchange", 4, True)
    assert six.ml == pytest.approx(0.4) and six.exact_ml == pytest.approx(0.4)
    assert six.uncapped_ml == pytest.approx(0.6) and six.doses is None
    assert six.ml <= 0.4
    for balance in (1, 2, 3, 4):
        entry = table.exchange[balance]
        assert (entry.spent, entry.capped) == (balance, False), entry
        assert entry.ml == pytest.approx(0.1 * balance)

    bank = _bank(6)
    rig = _rig(bounds, table)
    paid = exchange.exchange(bank, rig, table, None)
    assert paid == six and bank.balance == 2
    row = bank.rows[-1]
    assert (row.kind, row.count, row.spent, row.kept) == ("exchange", -4, 4, 2)
    assert rig.welfare.commanded == pytest.approx(0.4)
    assert rig.welfare.pump.delivered == [six.ml]
    assert [entry for entry, _ in rig.paid] == [six]

    dosed = _built(bounds, "reward_token", True, range(1, 11), ml_per_dose=0.05)
    assert (dosed.exchange[6].doses, dosed.exchange[6].spent) == (8, 4)
    assert dosed.exchange[6].ml == pytest.approx(0.4) and dosed.exchange[3].doses == 6

    uneven = _built(_limits(reward_token=Ceiling(value=0.15, maximum=0.40, unit="mL")),
                    "reward_token", True, range(1, 7))
    assert (uneven.exchange[6].spent, uneven.exchange[6].capped) == (2, True)
    assert uneven.exchange[6].ml == pytest.approx(0.3)
    assert uneven.exchange[6].uncapped_ml == pytest.approx(0.9)
    exact = _built(_limits(reward_token=Ceiling(value=0.10, maximum=0.30, unit="mL")),
                   "reward_token", True, range(1, 7))
    assert exact.exchange[6].spent == 3 and exact.exchange[6].ml == pytest.approx(0.3)


def test_a_fixed_exchange_spends_the_whole_positive_balance():
    """A fixed exchange pays its size whatever the balance (a full row pays `jackpot`, token §6) and
    spends every token; at a balance of 0 or below nothing is exchanged and no row is written."""
    from wl_xcon import exchange

    bounds = _limits()
    table = _built(bounds, "jackpot", False, range(1, 11))
    assert sorted(table.exchange) == list(range(1, 11))
    for balance, entry in table.exchange.items():
        assert (entry.size, entry.why, entry.spent, entry.ml) == ("jackpot", "exchange", balance,
                                                                  0.3), entry
    assert table.named["jackpot"].why == "named", "the table's own entry is unchanged"

    bank = _bank(5, size="jackpot", per_token=False)
    rig = _rig(bounds, table)
    assert exchange.exchange(bank, rig, table, None) == table.exchange[5]
    row = bank.rows[-1]
    assert (row.kind, row.count, row.spent, row.kept, bank.balance) == ("exchange", -5, 5, 0, 0)
    rows = len(bank.rows)
    assert exchange.exchange(bank, rig, table, None) is None
    assert len(bank.rows) == rows and rig.welfare.commanded == pytest.approx(0.3)

    owing = _bank(0, debt=True, size="jackpot", per_token=False)
    owing.change(-2, None, "wrong_target")
    assert exchange.exchange(owing, rig, table, None) is None and owing.balance == -2
    assert rig.welfare.pump.delivered == [0.3]


def test_a_missing_exchange_size_fails_the_run_start(tmp_path):
    """An exchange size the animal's limits lack is asked of a person before the run (token §6;
    reward §8; the controller's ruling F40): the run's pre-flight fails its `reward sizes` item naming
    it and the animal's limits file, and a start is refused with nothing run."""
    limits = LIMITS.replace('        "reward_token": Ceiling(value=0.10, maximum=0.40, unit="mL"),\n',
                            "")
    assert "reward_token" not in limits
    folders = _token_task(tmp_path, [_stage("Long", 6)], limits=limits)
    service = _opened(folders)
    checked = _step(service, CheckRun(by=JAKE, task="search.py",
                                      values=dict(_start().values), plan="train"))
    (item,) = [item for item in checked.preflight.items if item.name == "reward sizes"]
    assert item.result == "fail", item
    assert "'reward_token'" in item.said and "subjects/testmonk/bounds.py" in item.said, item.said
    refused = _step(service, _start(acknowledged=(*UNKNOWN,)))
    assert any("reward sizes" in refusal.why and "'reward_token'" in refusal.why
               for refusal in refused.refusals), refused.refusals
    assert service.session.run_index is None and service.session.welfare.pump.delivered == []


def test_an_exchange_never_pays_past_its_maximum_or_15_doses_at_any_balance():
    """Every exchange entry, fixed or per token, at every balance the table holds, with and without
    a dose calibration and over many sizes and maximums: never past its size's maximum (the delivery
    check takes it, exactly), never past 15 doses, in whole doses where there is a calibration, never
    spending more than the balance or nothing, and the uncapped amount what the balance asked. A
    maximum past 15 doses is refused at the build (the controller's ruling F6)."""
    from wl_xcon.sizes import MOST_DOSES

    draw = random.Random(16)
    for _ in range(400):
        per_dose = draw.choice((None, 0.05, 0.03, 0.025))
        most_doses = draw.randint(1, MOST_DOSES)
        maximum = round(most_doses * (per_dose or 0.05), 4)
        value = min(round(draw.uniform(0.0, maximum), draw.choice((2, 3))), maximum)
        bounds = _limits(reward_token=Ceiling(value=value, maximum=maximum, unit="mL"))
        per_token = draw.random() < 0.7
        table = _built(bounds, "reward_token", per_token, range(1, 41), ml_per_dose=per_dose)
        assert sorted(table.exchange) == list(range(1, 41))
        for balance, entry in table.exchange.items():
            said = (per_dose, maximum, value, per_token, balance, entry)
            assert Fraction(repr(entry.ml)) <= Fraction(repr(maximum)), said
            bounds.check_amount("reward_token", entry.ml)
            assert 1 <= entry.spent <= balance, said
            assert entry.why == "exchange", said
            if per_dose is not None:
                assert entry.doses is not None and entry.doses <= MOST_DOSES, said
                assert entry.ml == pytest.approx(entry.doses * per_dose), said
            if per_token:
                assert entry.uncapped_ml == pytest.approx(balance * value), said
                assert entry.capped == (entry.spent < balance or value > maximum), said
            else:
                assert entry.spent == balance, said
    with pytest.raises(Exceeded, match="15 doses"):
        _built(_limits(reward_token=Ceiling(value=0.1, maximum=0.80, unit="mL")), "reward_token",
               True, range(1, 5), ml_per_dose=0.05)


def test_a_balance_not_in_the_table_is_refused_with_nothing_spent_or_charged():
    """The rig pays a balance only from the trial's table (`Rig.exchange`, as `Rig.reward` pays only a
    name in it): a balance the table lacks, or no table, is refused, nothing charged; and the
    exchange refuses it before the bank's row, so nothing is spent either."""
    from wl_xcon import exchange

    bounds = _limits()
    table = _built(bounds, "reward_token", True, range(1, 4))
    rig = _rig(bounds, table)
    with pytest.raises(Exceeded, match="no exchange entry"):
        rig.exchange(7)
    with pytest.raises(Exceeded):
        rig.exchange(True)
    bank = _bank(7)
    with pytest.raises(Exceeded, match="no exchange entry"):
        exchange.exchange(bank, rig, table, None)
    assert bank.balance == 7 and bank.rows[-1].kind == "hand_give"
    rig.table = None
    with pytest.raises(Exceeded, match="no trial's size table"):
        rig.exchange(2)
    assert rig.welfare.commanded == 0.0 and rig.welfare.pump.delivered == []


# --- the order: the bank's row first (T1) ------------------------------------------------------------


def test_the_bank_row_is_written_before_the_reward_is_commanded(tmp_path):
    """The bank's `exchange` row, and its synced `controls.jsonl` row (the controller's ruling F8),
    exist before the rig is asked to pay: in the piece, the rig finds both when it is asked; in a
    whole session, the pump, as it is told to pour the exchange, finds the bank's row last and the
    controls row on the disk, naming the trial, the tokens spent and kept and the mL."""
    from wl_xcon import exchange

    bounds = _limits()
    table = _built(bounds, "reward_token", True, range(1, 11))
    bank = _bank(6)
    seen = []

    class Asked:
        def exchange(self, balance):
            seen.append((balance, bank.rows[-1].kind, list(written)))
            return table.exchange[balance]

    written: list = []
    exchange.exchange(bank, Asked(), table, None, written=lambda row, entry: written.append(
        (row.kind, row.spent, entry.ml)))
    assert seen == [(6, "exchange", [("exchange", 4, 0.4)])]

    folders = _token_task(tmp_path, [_stage("Long", 20)])
    service = _opened(folders)
    session = service.session
    pump = session.welfare.pump
    poured = pump.deliver
    found = []

    def deliver(ml):
        if math.isclose(ml, EXCHANGE_ML):
            rows = _controls(folders, "exchange")
            found.append((session.bank.rows[-1].kind, [
                (row["trial_number"], row["spent"], row["kept"], row["ml"]) for row in rows]))
        poured(ml)

    pump.deliver = deliver
    _run(service, ["right"] * 3)
    assert found == [("exchange", [(3, 4, 2, pytest.approx(EXCHANGE_ML))])], found


def test_the_exchanges_row_is_on_the_disk_itself_before_the_pump_is_told_to_pour(
        tmp_path, monkeypatch):
    """**A power cut after the pour must still find the tokens spent** (ruling F8): as the pump is
    told to pour the exchange, `controls.jsonl` has been synced (`SessionRecord.sync`), and with the
    exchange's row already in it, not only handed to the system's buffers."""
    folders = _token_task(tmp_path, [_stage("Long", 20)])
    service = _opened(folders)
    session = service.session
    pump = session.welfare.pump
    poured, sync = pump.deliver, os.fsync
    synced: dict[int, int] = {}
    found = []

    def fsync(handle):
        sync(handle)
        state = os.fstat(handle)
        synced[state.st_ino] = state.st_size

    def deliver(ml):
        if math.isclose(ml, EXCHANGE_ML):
            (file,) = Path(tmp_path).rglob("controls.jsonl")
            state = file.stat()
            found.append((synced.get(state.st_ino), state.st_size))
        poured(ml)

    monkeypatch.setattr(os, "fsync", fsync)
    pump.deliver = deliver
    _run(service, ["right"] * 3)
    ((on_disk, written),) = found
    assert written > 0 and on_disk == written


# --- the boundary exchange (T3) ---------------------------------------------------------------------


def test_a_boundary_exchange_is_in_the_triggering_lines_fluid_once(tmp_path):
    """The exchange after every third completed trial is paid before that trial's line: its entry is
    in the line's `rewards` with `why` `"exchange"` and its uncapped mL and cap flag, its mL in the
    line's `fluid_ml` (the sum of `rewards`), its bank row in the line's `tokens` with the tokens spent
    and kept; the session's fluid is the sum of every line's, and a resume, which reads the record,
    rebuilds the same day's total -- the controls row for it is not counted a second time."""
    from wl_xcon import resume

    folders = _token_task(tmp_path, [_stage("Long", 20)])
    service = _opened(folders)
    _run(service, ["right"] * 7)
    lines = _lines(folders)
    assert [line["tokens"]["end"] for line in lines] == [2, 4, 2, 4, 6, 4, 6]
    for number, line in enumerate(lines, start=1):
        paid = math.fsum(entry["ml"] for entry in line["rewards"])
        assert math.isclose(line["fluid_ml"], paid, abs_tol=1e-9), line
        exchanged = _exchanges(line)
        if number % 3:
            assert exchanged == [] and _exchanged(line) == [], line
            continue
        (entry,) = exchanged
        assert (entry["size"], entry["why"], entry["capped"]) == ("reward_token", "exchange", True)
        assert entry["ml"] == pytest.approx(EXCHANGE_ML)
        assert entry["uncapped_ml"] == pytest.approx(0.1 * (line["tokens"]["end"] + 4))
        assert line["fluid_ml"] == pytest.approx(CORRECT_ML + EXCHANGE_ML)
        (row,) = _exchanged(line)
        assert (row["count"], row["spent"], row["kept"], row["frame"], row["reason"]) == (
            -4, 4, line["tokens"]["end"], None, "every 3 trials"), row
    rows = _controls(folders, "exchange")
    assert [(row["trial_number"], row["spent"]) for row in rows] == [(3, 4), (6, 4)]
    session = service.session
    total = math.fsum(line["fluid_ml"] for line in lines)
    assert math.isclose(session.welfare.commanded, total, abs_tol=1e-9)
    assert session.welfare.pump.delivered.count(EXCHANGE_ML) == 2
    read = resume.read(_xcon(folders), 1_700_000_000.0)
    assert math.isclose(read.commanded, total, abs_tol=1e-9)


def test_every_n_and_end_of_block_pay_at_the_boundary_and_the_next_trial_waits_for_the_pour(
        tmp_path):
    """Two blocks of four trials, exchanging every third completed trial and at each block's end:
    the third trial pays every-N, the fourth the end of its block, the sixth every-N (counted over the
    run, not the block), the eighth its block's end; each at its boundary, `frame` none. A paced pump
    (wl-juicer's design pace on a test clock) still owes the reward and the exchange as the trial ends,
    and the next trial's start waits for all of it: its `pour_wait_s` is their pour time, and the pump
    owes nothing as the next trial's world is built."""
    from test_pour_wait import ML_PER_DOSE, _Clock, _pour_s

    from wl_xcon import welfare

    folders = _token_task(tmp_path, [_stage("A", 4), _stage("B", 4)],
                          triggers="(EveryN(3), EndOfBlock())")
    service = _opened(folders)
    session = service.session
    clock = _Clock()
    pump = welfare.Simulated(pace_s_per_dose=_pour_s(ML_PER_DOSE), ml_per_dose=ML_PER_DOSE,
                             clock=clock)
    session.pump = session.welfare.pump = pump
    session.pour_clock, session.pour_idle = clock, clock.idle
    owed = []
    _run(service, ["right"] * 8, {n: (lambda s: owed.append(pump.pouring_s())) for n in range(8)})
    lines = _lines(folders)
    assert [line["block"] for line in lines] == ["A"] * 4 + ["B"] * 4
    reasons = {line["trial_number"]: [row["reason"] for row in _exchanged(line)] for line in lines}
    assert reasons == {1: [], 2: [], 3: ["every 3 trials"], 4: ["end of block"], 5: [],
                       6: ["every 3 trials"], 7: [], 8: ["end of block"]}, reasons
    assert [line["tokens"]["end"] for line in lines] == [2, 4, 2, 0, 2, 0, 2, 0]
    assert owed == [0.0] * 8, owed
    for before, line in zip(lines, lines[1:]):
        assert line["pour_wait_s"] == pytest.approx(_pour_s(before["fluid_ml"])), (before, line)
    assert pump.delivered.count(EXCHANGE_ML) == 4


def test_the_every_n_setting_is_a_console_setting_and_a_tokens_count_keeps_its_sign(tmp_path):
    """`reward:tokens:every`, a gain's count and a `Token`'s are reward settings (the plan's Call 1;
    the controller's ruling F38), taken by `Session.set` and applied at the next boundary: every
    second trial from then on. A count that is not whole from 1, a gain the tokens do not declare, and
    a `Token`'s count of the other sign or 0 are refused while the person is looking. The console
    lists each with its default."""
    folders = _token_task(tmp_path, [_stage("Long", 20)])
    service = _opened(folders)
    session = service.session
    asked = [("reward:tokens:every", 2.0), ("reward:tokens:every", 0.0),
             ("reward:tokens:gain:correct", 1.5), ("reward:tokens:gain:wrong_target", 1.0),
             ("reward:tokens:action:saccade", -1.0), ("reward:tokens:action:saccade", 0.0),
             ("reward:tokens:action:nothing", 1.0), ("reward:tokens:loss:correct", 1.0)]
    frames = []

    def ask(_session):
        for name, value in asked:
            service.link.queue(SetParameter(name=name, value=value, by=JAKE))

    _plays(service, ["right"] * 7, {1: ask, 2: lambda s: frames.append(s.parameters)})
    _step(service, _start(acknowledged=(*UNKNOWN,)))
    refused = [(name, why) for name, _, why in session.refusals]
    assert [name for name, _ in refused] == [name for name, _ in asked[1:]], refused
    for name, why in refused:
        assert name in why, (name, why)
    lines = _lines(folders)
    paid = [line["trial_number"] for line in lines if _exchanged(line)]
    # Set as trial 2 was built, applied from trial 4 (staged at the next boundary): every second
    # completed trial from then on -- the fourth and sixth -- the third having paid at 3.
    assert paid == [3, 4, 6], paid
    (rows,) = frames
    names = {row[0]: row for row in rows}
    for name in ("reward:tokens:every", "reward:tokens:gain:correct",
                 "reward:tokens:action:saccade"):
        assert name in names, sorted(names)


def test_a_tokens_row_carries_its_name(tmp_path):
    """A `Token`'s row in the bank and on the line says which `Token` it was (`action:<name>`), the
    name its setting is the default of, beside the outcome's (`correct`)."""
    folders = _token_task(tmp_path, [_stage("Long", 20)])
    service = _opened(folders)
    _run(service, ["right"] * 2)
    for line in _lines(folders):
        assert [(c["kind"], c["count"], c["reason"]) for c in line["tokens"]["changes"]] == [
            ("gain", 1, "action:saccade"), ("gain", 1, "correct")], line["tokens"]


def test_a_kiosk_lanes_exchange_is_charged_through_its_kiosk(tmp_path, monkeypatch):
    """A kiosk lane exchanges from its own animal's bank (§16), through `Kiosk.charge` with the lane
    table's exchange entry, in whole doses (the controller's ruling F20): the fixture touch task,
    exchanging every completed trial for `jackpot`, plays one trial in ab01's lane; the line carries
    the reward and the exchange, the pump gives both, and the kiosk's room counts the exchange."""
    import _cage
    from test_kiosk_doses import _earn, _lanes
    from test_kiosk_doses import _opened as _kiosk
    from test_kiosk_lanes import _bounds as _lane_bounds

    folder = tmp_path / "tasks"
    folder.mkdir()
    text = (_cage.FIXTURES / _cage.TASK).read_text(encoding="utf-8")
    old = 'On(Touched("target"), Outcome.CORRECT, do=[Reward("reward_correct")])'
    assert text.count(old) == 1
    text = text.replace(old, 'On(Touched("target"), Outcome.CORRECT, do=[_Token(1, "touch"), '
                             'Reward("reward_correct")])')
    (folder / _cage.TASK).write_text(
        "from wl_xcon.task import Token as _Token\n" + text + "\n\n"
        "from dataclasses import replace as _replace\n"
        "from wl_xcon.photometry import Gray as _Gray\n"
        "from wl_xcon.task import EveryN, Polar, Rewards, Size, TokenExchange, TokenLook, Tokens\n"
        "TASK = _replace(TASK, rewards=Rewards('animal', (Size('reward_correct'), "
        "Size('jackpot')), 'reward_correct'), tokens=Tokens(gain={'correct': 1}, loss={}, "
        "max_balance=6, debt=False, triggers=(EveryN(1),), exchange=TokenExchange('jackpot', "
        "False), look=TokenLook('disc', _Gray(40.0), Polar(8.0, 90.0), 1.0, 1.5), "
        "debt_warn_trials=20))\n", encoding="utf-8")
    monkeypatch.setattr(_cage, "FIXTURES", folder)
    cage, service = _kiosk(tmp_path / "cage", {1: "ab01"})
    _lane_bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=3, unit="doses"), '
                               '"jackpot": Ceiling(value=4, maximum=5, unit="doses")')
    (a,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    line = json.loads((a.session.directory / "trials.jsonl").read_text().splitlines()[-1])
    assert line["outcome"] == "correct"
    held = line["tokens"]
    assert (held["start"], held["end"]) == (0, 0)
    assert [(c["kind"], c["count"], c["reason"]) for c in held["changes"]] == [
        ("gain", 1, "action:touch"), ("gain", 1, "correct"), ("exchange", -2, "every 1 trials")]
    assert [(entry["size"], entry["why"], entry["doses"]) for entry in line["rewards"]] == [
        ("reward_correct", "default", 1), ("jackpot", "exchange", 4)]
    assert cage.pump.delivered == [_cage.ML_PER_DOSE, pytest.approx(4 * _cage.ML_PER_DOSE)]
    assert math.isclose(line["fluid_ml"], 5 * _cage.ML_PER_DOSE, abs_tol=1e-9)
    # The kiosk's room for a trial counts the exchange paid at its boundary: the default size at the
    # dearest declared size's doses (its pick not yet made, 4), the in-trial `Token` counted as the
    # dearest exchange (the jackpot's maximum, 5), and the boundary's exchange once more (5).
    assert service.kiosk._pays("ab01") == 4 + 5 + 5


def _kiosk_token_lane(tmp_path, monkeypatch, reward: str, jackpot: str, per_token: bool = False):
    """The kiosk lane of `test_a_kiosk_lanes_exchange_is_charged_through_its_kiosk`: the fixture
    touch task gaining a token on the touch and one for a correct trial, exchanging every completed
    trial for `jackpot`, a fixed exchange (or, `per_token`, `jackpot` for each token, at most 6
    held); ab01's limits `reward` and `jackpot` (ceilings' source). Returns the cage, the service
    and ab01's lane."""
    import _cage
    from test_kiosk_doses import _lanes
    from test_kiosk_doses import _opened as _kiosk
    from test_kiosk_lanes import _bounds as _lane_bounds

    folder = tmp_path / "tasks"
    folder.mkdir()
    text = (_cage.FIXTURES / _cage.TASK).read_text(encoding="utf-8")
    old = 'On(Touched("target"), Outcome.CORRECT, do=[Reward("reward_correct")])'
    assert text.count(old) == 1
    text = text.replace(old, 'On(Touched("target"), Outcome.CORRECT, do=[_Token(1, "touch"), '
                             'Reward("reward_correct")])')
    (folder / _cage.TASK).write_text(
        "from wl_xcon.task import Token as _Token\n" + text + "\n\n"
        "from dataclasses import replace as _replace\n"
        "from wl_xcon.photometry import Gray as _Gray\n"
        "from wl_xcon.task import EveryN, Polar, Rewards, Size, TokenExchange, TokenLook, Tokens\n"
        "TASK = _replace(TASK, rewards=Rewards('animal', (Size('reward_correct'), "
        "Size('jackpot')), 'reward_correct'), tokens=Tokens(gain={'correct': 1}, loss={}, "
        "max_balance=6, debt=False, triggers=(EveryN(1),), exchange=TokenExchange('jackpot', "
        f"{per_token}), look=TokenLook('disc', _Gray(40.0), Polar(8.0, 90.0), 1.0, 1.5), "
        "debt_warn_trials=20))\n", encoding="utf-8")
    monkeypatch.setattr(_cage, "FIXTURES", folder)
    cage, service = _kiosk(tmp_path / "cage", {1: "ab01"})
    _lane_bounds(cage, "ab01", reward + ", " + jackpot)
    (lane,) = _lanes(service, cage, "ab01")
    return cage, service, lane


def test_a_kiosk_exchange_with_no_room_in_the_queue_waits_and_is_paid_when_it_fits(
        tmp_path, monkeypatch):
    """The final review's I-7: a kiosk trial pays a 10-dose reward and its boundary is due a 10-dose
    exchange in the same turn. The queue (15 doses) has room for 5 with the reward in it, so the
    exchange is not spent, never poured past the queue: the line keeps the two tokens, an
    `exchange_owed` row says why, the pump gave the reward alone and nothing was refused or
    paused. At the next boundary with room it is paid: all four tokens for the jackpot."""
    import _cage
    from test_kiosk_doses import _earn

    cage, service, a = _kiosk_token_lane(
        tmp_path, monkeypatch, '"reward_correct": Ceiling(value=10, maximum=15, unit="doses")',
        '"jackpot": Ceiling(value=10, maximum=10, unit="doses")')
    each = _cage.ML_PER_DOSE
    # The queue as the bridge counts it: every dose given this test still in it, never poured.
    cage.pump.room = lambda: 15 - round(sum(cage.pump.delivered) / each)
    _earn(service, "ab01")
    first = json.loads((a.session.directory / "trials.jsonl").read_text().splitlines()[-1])
    assert first["outcome"] == "correct"
    assert (first["tokens"]["start"], first["tokens"]["end"]) == (0, 2)
    assert [c["kind"] for c in first["tokens"]["changes"]] == ["gain", "gain"]
    assert [(e["size"], e["doses"]) for e in first["rewards"]] == [("reward_correct", 10)]
    assert cage.pump.delivered == [pytest.approx(10 * each)]
    (owed,) = [row for row in _jsonl(a.session.directory / "controls.jsonl")
               if row["kind"] == "exchange_owed"]
    assert (owed["reason"], owed["balance"]) == ("every 1 trials", 2)
    assert "room for 5 doses" in owed["why"] and "is 10" in owed["why"]
    assert set(owed) == NO_FLUID_ROW, "the row as docs/pending-wl-preproc-amendments.md gives it"
    assert (owed["by"], owed["event_code"]) == (None, None)
    assert service.kiosk._faulting.pump_raised is None

    cage.pump.room = lambda: 15
    _earn(service, "ab01")
    second = json.loads((a.session.directory / "trials.jsonl").read_text().splitlines()[-1])
    assert [(c["kind"], c["count"], c["reason"]) for c in second["tokens"]["changes"]][-1] == (
        "exchange", -4, "every 1 trials")
    assert [(e["size"], e["why"], e["doses"]) for e in second["rewards"]] == [
        ("reward_correct", "default", 10), ("jackpot", "exchange", 10)]
    assert cage.pump.delivered == [pytest.approx(10 * each)] * 3


@pytest.mark.parametrize(("jackpot", "per_token", "warned"), [
    ('"jackpot": Ceiling(value=6, maximum=10, unit="doses")', False, True),
    ('"jackpot": Ceiling(value=5, maximum=10, unit="doses")', False, False),
    ('"jackpot": Ceiling(value=1, maximum=10, unit="doses")', True, True),
], ids=["16-doses", "15-doses", "per-token-at-its-most-balance"])
def test_a_kiosk_lane_whose_reward_and_exchange_pass_the_queue_is_warned_as_it_opens(
        tmp_path, monkeypatch, jackpot, per_token, warned):
    """XC-871 (the PI's welfare review item 9, 2026-12-21: "Warn when it loads"): a kiosk lane whose
    largest reward (`reward_correct`, 10 doses) and largest exchange (the fixed jackpot) together
    pass the pump's 15-dose queue gets a warning among its run's, accepted at its start by its
    assignment's acknowledgement and recorded in `warnings.jsonl`, naming both sizes and saying the
    exchange can never be paid while the reward pours and its tokens are lost at the run's end. The
    lane opens and runs: a warning, never a refusal. At exactly 15 doses together, none. A per-token
    exchange of 1 dose a token is read at the run's most balance, 6: 6 doses, not 1."""
    from wl_xcon import preflight, warnlist

    cage, service, a = _kiosk_token_lane(
        tmp_path, monkeypatch, '"reward_correct": Ceiling(value=10, maximum=15, unit="doses")',
        jackpot, per_token)
    assert service.kiosk.lanes["ab01"] is a and a.boundary is not None
    rows = [row for row in _jsonl(a.session.directory / "warnings.jsonl")
            if row["code"] == warnlist.EXCHANGE_NO_ROOM]
    (start,) = _jsonl(a.session.directory / "runs.jsonl")
    (listed,) = [row["said"] for row in start["preflight"] if row["name"] == preflight.WARNINGS]
    assert (warnlist.EXCHANGE_NO_ROOM in listed) == warned
    if not warned:
        assert rows == []
        return
    (row,) = rows
    assert row["how"] == "start"
    assert row["detail"] == (
        "the largest reward, reward_correct at 10 doses, and the largest token exchange, jackpot "
        "at 6 doses, together pass the pump's queue of 15 doses: the exchange can never be paid "
        "while reward_correct is still pouring, and the tokens it cannot pay will be lost at the "
        "run's end")


def test_the_exchange_room_warning_reads_the_largest_of_each_and_needs_whole_doses():
    """`warnlist.of_exchange_room` (XC-871) on tables built directly, at 0.05 mL a dose: the
    largest declared size and the largest exchange entry, whichever they are; none without a
    calibration (no whole doses) or without an exchange; and a per-token exchange read at the
    balance it was built at, 4 + 11 doses fitting the queue and 4 + 12 not."""
    from wl_xcon import sizes, warnlist

    fixed = _limits(reward_correct=Ceiling(value=0.20, maximum=0.75, unit="mL"),
                    jackpot=Ceiling(value=0.60, maximum=0.60, unit="mL"))
    for per_dose, balances, said in ((0.05, range(3, 4), True), (None, range(3, 4), False),
                                     (0.05, range(0), False)):
        found = warnlist.of_exchange_room(
            _built(fixed, "jackpot", False, balances, ml_per_dose=per_dose), sizes.MOST_DOSES)
        assert bool(found) == said, (per_dose, balances)
        if said:
            (entry,) = found
            assert entry.code == warnlist.EXCHANGE_NO_ROOM
            assert entry.detail.startswith("the largest reward, jackpot at 12 doses, and the "
                                           "largest token exchange, jackpot at 12 doses,")
    per_token = _limits(reward_correct=Ceiling(value=0.20, maximum=0.75, unit="mL"),
                        jackpot=Ceiling(value=0.10, maximum=0.30, unit="mL"),
                        reward_token=Ceiling(value=0.05, maximum=0.60, unit="mL"))
    # The largest of several entries, a balance of 12 among 1 to 12, never the first.
    (entry,) = warnlist.of_exchange_room(
        _built(per_token, "reward_token", True, range(1, 13), ml_per_dose=0.05), sizes.MOST_DOSES)
    assert "reward_token at 12 doses" in entry.detail
    for balance, said in ((11, False), (12, True)):
        found = warnlist.of_exchange_room(
            _built(per_token, "reward_token", True, range(balance, balance + 1),
                   ml_per_dose=0.05), sizes.MOST_DOSES)
        assert bool(found) == said, balance
        if said:
            assert "reward_correct at 4 doses" in found[0].detail
            assert "reward_token at 12 doses" in found[0].detail


def test_a_kiosk_exchange_after_animal_changed_or_left_waits_for_its_animal(tmp_path, monkeypatch):
    """The final review's M-10: at a lane's boundary due an exchange after a trial that ended
    `animal_changed` or `left`, nothing is poured -- the animal whose tokens they are is not at the
    spout -- and nothing is spent: an `exchange_owed` row, the tokens kept. At the lane's next
    boundary, its animal's trial ended right, the exchange is paid: the three kept and the two that
    trial gained."""
    from test_kiosk_doses import _earn
    from wl_xcon.task import Outcome

    cage, service, a = _kiosk_token_lane(
        tmp_path, monkeypatch, '"reward_correct": Ceiling(value=1, maximum=3, unit="doses")',
        '"jackpot": Ceiling(value=4, maximum=5, unit="doses")')
    _earn(service, "ab01")
    session = a.session
    poured = list(cage.pump.delivered)
    session.bank.change(3, None, "hand", by=JAKE)
    for ended in (Outcome.ANIMAL_CHANGED, Outcome.LEFT):
        session._exchange_after(session._task, "counted", None, None, 9, ended)
    assert session.bank.balance == 3 and cage.pump.delivered == poured
    (owed,) = [row for row in _jsonl(session.directory / "controls.jsonl")
               if row["kind"] == "exchange_owed"]
    assert "ended animal_changed" in owed["why"] and owed["balance"] == 3
    _earn(service, "ab01")
    line = json.loads((session.directory / "trials.jsonl").read_text().splitlines()[-1])
    assert [(c["kind"], c["count"]) for c in line["tokens"]["changes"]][-1] == ("exchange", -5)
    assert line["tokens"]["end"] == 0
    assert [(e["size"], e["why"]) for e in line["rewards"]][-1] == ("jackpot", "exchange")


def test_an_exchange_that_pays_nothing_is_refused_with_nothing_spent():
    """The final review's M-8: a per-token size of 0 mL, or a per-token amount that rounds down to no
    whole dose, would spend tokens for nothing; the exchange refuses it, nothing spent, charged or
    given."""
    from wl_xcon import exchange

    for bounds, per_dose in ((_limits(reward_token=Ceiling(value=0.0, maximum=0.40, unit="mL")),
                              None),
                             (_limits(reward_token=Ceiling(value=0.02, maximum=0.40, unit="mL")),
                              0.05)):
        table = _built(bounds, "reward_token", True, range(1, 4), ml_per_dose=per_dose)
        rig = _rig(bounds, table)
        bank = _bank(1)
        with pytest.raises(Exceeded, match="pays nothing"):
            exchange.exchange(bank, rig, table, None)
        assert bank.balance == 1 and bank.rows[-1].kind == "hand_give"
        assert rig.welfare.commanded == 0.0 and rig.welfare.pump.delivered == []


def test_an_exchange_the_table_pays_nothing_for_writes_an_exchange_refused_row(tmp_path):
    """XC-955. A person sets the per-token size to 0 mL between trials, so the exchange due after the
    third trial pays nothing: one `exchange_refused` row -- by nobody, no code strobed, why, the
    trigger's reason and the balance, still held -- and that trial's line holds no exchange, its tokens
    kept and its fluid its own reward's. Not tried again at the next boundary; the size set back,
    the next boundary due pays."""
    folders = _token_task(tmp_path, [_stage("Long", 20)])
    service = _opened(folders)
    session = service.session

    def sets(value):
        return lambda _session: service.link.queue(
            SetParameter(name="reward_token", value=value, by=JAKE))

    _run(service, ["right"] * 6, {0: sets(0.0), 3: sets(0.10)})
    lines = _lines(folders)
    (refused,) = _controls(folders, "exchange_refused")
    assert set(refused) == NO_FLUID_ROW
    assert (refused["by"], refused["event_code"], refused["run"], refused["trial_index"]) == (
        None, None, 0, 2)
    assert (refused["reason"], refused["balance"]) == ("every 3 trials", 6)
    assert "pays nothing" in refused["why"] and "nothing was spent" in refused["why"]
    assert _exchanged(lines[2]) == [] and _exchanges(lines[2]) == []
    assert lines[2]["tokens"]["end"] == 6
    assert lines[2]["fluid_ml"] == pytest.approx(CORRECT_ML)
    assert _controls(folders, "exchange_owed") == []
    (paid,) = _controls(folders, "exchange")
    assert paid["trial_number"] == 6 and [bool(_exchanged(line)) for line in lines] == [
        False, False, False, False, False, True]
    assert session.welfare.commanded == pytest.approx(6 * CORRECT_ML + EXCHANGE_ML)


def test_no_exchange_is_refused_once_its_tokens_are_spent():
    """XC-955: what an `exchange_refused` row says, "nothing was spent", is true of every refusal. The
    bank's row is written before `Welfare.deliver` (`deliver_doses` in a lane) checks the amount
    again, so a refusal there would come after the tokens were gone; believed unreachable, since the
    table's entry was capped by the same limits. Over drawn limits, in mL and in doses, with and
    without a calibration, fixed and per token, at every balance: a refused exchange has written no
    bank row, charged nothing and given nothing, and every other one paid what its row spent for."""
    from wl_xcon import exchange, welfare
    from wl_xcon.sizes import DOSES, MOST_DOSES

    class Lane:
        """A kiosk lane's rig as an exchange meets it: `Welfare.deliver_doses` and its ledger."""

        def __init__(self, bounds, table, per_dose):
            self.welfare = welfare.Welfare(bounds=bounds, pump=welfare.Simulated(),
                                           already_today=None,
                                           deployment=welfare.Deployment.CAGE_SIDE)
            self.table, self.per_dose, self.ledger, self.dose = table, per_dose, welfare.Ledger(), 0

        def exchange(self, balance):
            entry = self.table.exchange[balance]
            self.dose += 1
            self.welfare.deliver_doses(entry, self.per_dose, 1_700_000_000.0, dose=self.dose,
                                       ledger=self.ledger)
            return entry

    draw = random.Random(955)
    seen = {"refused": 0, "paid": 0, "lane": 0}
    for _ in range(300):
        per_dose = draw.choice((None, 0.05, 0.03, 0.025, 0.07))
        in_doses = per_dose is not None and draw.random() < 0.5
        if in_doses:
            maximum = draw.randint(1, MOST_DOSES)
            size = Ceiling(value=draw.randint(0, maximum), maximum=maximum, unit=DOSES)
            # A lane's limits, its animal at home: no out-of-cage ceiling (`welfare.Welfare`).
            bounds = Bounds(subject="ab01", ceilings={
                "reward_token": size, "reward_correct": Ceiling(value=1, maximum=2, unit=DOSES),
                "jackpot": Ceiling(value=1, maximum=2, unit=DOSES)},
                minima={"daily_fluid": Floor(value=20.0, unit="mL")})
        else:
            maximum = round(draw.randint(1, MOST_DOSES) * (per_dose or 0.05), 4)
            size = Ceiling(value=min(draw.choice((0.0, 0.01, round(draw.uniform(0, maximum), 3))),
                                     maximum), maximum=maximum, unit="mL")
            bounds = _limits(reward_token=size)
        per_token = draw.random() < 0.7
        table = _built(bounds, "reward_token", per_token, range(1, 21), ml_per_dose=per_dose)
        for balance in range(1, 22):
            bank = _bank(balance, most=30, per_token=per_token)
            rig = Lane(bounds, table, per_dose) if in_doses else _rig(bounds, table)
            rows = len(bank.rows)
            said = (per_dose, size, per_token, balance)
            try:
                paid = exchange.exchange(bank, rig, table, None)
            except Exceeded as refused:
                seen["refused"] += 1
                assert len(bank.rows) == rows and bank.balance == balance, (said, refused)
                assert rig.welfare.commanded == 0.0, said
                assert rig.welfare.pump.delivered == [], said
                continue
            seen["lane" if in_doses else "paid"] += 1
            assert bank.balance == balance - paid.spent, said
            assert rig.welfare.commanded == pytest.approx(paid.ml) and paid.ml > 0.0, said
    assert min(seen.values()) > 100, seen


# --- a crash (T6; Review Focus 3 and 4) -------------------------------------------------------------


def _hand(count: int):
    """A person's hand token at the boundary before the trial being built, as the plan's Task 17 will
    send it from the console: the bank's change with who, and its `controls.jsonl` row naming the
    trial it applies before and the count taken (the controller's ruling F25)."""
    def give(session):
        taken = session.bank.change(count, None, "hand", by=JAKE)
        session._control("tokens", JAKE, f"hand tokens {taken:+d}", 0,
                         trial_number=session._levels.trials + 1, count=taken,
                         balance=session.bank.balance)
    return give


#: Twelve right trials, with a hand give of three before the fifth trial, of two before the seventh
#: -- the trial the kill falls on, so its row is after the last line -- and a take of one before the
#: tenth; every third completed trial exchanges up to four tokens.
SCRIPT = ["right"] * 12
HANDS = {4: 3, 6: 2, 9: -1}
KILLED_AT = 6


def _hands(offset: int = 0, skip=()) -> dict:
    return {index - offset: _hand(count) for index, count in HANDS.items()
            if index - offset >= 0 and index not in skip}


def test_a_resume_restores_the_balance_from_the_last_line_and_the_hand_rows_after_it(tmp_path):
    """Review Focus 3 and T6. Killed as trial 7 is built -- after a hand give of two at its boundary,
    whose row is after the last line -- and resumed, the run that goes on starts its bank at the last
    line's `end` plus that hand row, never at zero, and counts its completed trials on from the
    stopped run's lines; so from trial 7 on every line's tokens and every exchange are the unbroken
    run's, and the day's fluid is the same. The went-on run's start row says what it carried."""
    whole = _token_task(tmp_path / "whole", [_stage("Long", 30)])
    unbroken = _opened(whole)
    _run(unbroken, SCRIPT, _hands())

    broken = _token_task(tmp_path / "broken", [_stage("Long", 30)])
    first = _opened(broken)
    _plays(first, SCRIPT, _hands(), dies_at=KILLED_AT)
    with pytest.raises(KeyboardInterrupt):
        _step(first, _start(acknowledged=(*UNKNOWN,)))
    runs = _xcon(broken) / "runs.jsonl"
    rows = _jsonl(runs)
    assert rows[-1]["event"] == "end"
    runs.write_text("".join(json.dumps(row) + "\n" for row in rows[:-1]))
    second = _service(broken)
    _step(second)
    assert _step(second, ResumeSession(by=JAKE, session_id=SESSION)).phase == "between_runs"
    _run(second, SCRIPT[KILLED_AT:], _hands(KILLED_AT, skip=(KILLED_AT,)))

    expected = {line["trial_number"]: line for line in _lines(whole)}
    got = {line["trial_number"]: line for line in _lines(broken)}
    assert sorted(got) == sorted(expected) == list(range(1, 13))
    for number in range(KILLED_AT + 1, 13):
        assert got[number]["tokens"] == expected[number]["tokens"], number
        assert [(e["size"], e["why"], e["ml"]) for e in got[number]["rewards"]] == [
            (e["size"], e["why"], e["ml"]) for e in expected[number]["rewards"]], number
    assert got[KILLED_AT + 1]["tokens"]["start"] == got[KILLED_AT]["tokens"]["end"] + 2
    assert got[KILLED_AT + 1]["run"] == 1
    assert any(_exchanged(got[number]) for number in range(KILLED_AT + 1, 13))
    for service, folders in ((unbroken, whole), (second, broken)):
        total = math.fsum(line["fluid_ml"] for line in _lines(folders))
        assert math.isclose(service.session.welfare.commanded, total, abs_tol=1e-9)
    (went,) = [row for row in _jsonl(runs) if row["event"] == "start" and row["run"] == 1]
    stopped = [line for line in _lines(broken) if line["run"] == 0]
    assert went["tokens_from"] == {"balance": stopped[-1]["tokens"]["end"] + 2,
                                   "completed": len(stopped)}


def _killed(tmp_path, stage: str) -> tuple:
    """A token run whose real process is killed (SIGKILL) at `stage` of trial 3's exchange
    (`_token_killed`), then a second service over the same root, which finds it stranded and
    resumes it. Returns the folders and the second service."""
    import _token_killed as killed

    folders = _token_task(tmp_path, [_stage("Long", 30)])
    import _sessions

    ended = subprocess.run([sys.executable, killed.__file__, str(tmp_path), stage,
                            repr(_sessions.WALL)],
                           capture_output=True, text=True, timeout=180,
                           env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    assert ended.returncode == -9, (stage, ended.returncode, ended.stderr[-3000:])
    second = _service(folders)
    _step(second)
    resumed = _step(second, ResumeSession(by=JAKE, session_id=SESSION))
    assert resumed.phase == "between_runs", (resumed.refusals, resumed.stranded)
    # The same truth for the run that goes on: what the pump gives, on the same file.
    second.session.pump = second.session.welfare.pump = killed.Pump(tmp_path)
    return folders, second


#: Each step a kill can fall on, in the order an exchange passes them, with what the record then
#: holds: whether trial 3 has a line, whether its exchange's row is on the disk, whether the pump
#: gave it, and the balance and completed trials the run that goes on starts from.
STEPS = {
    "before the row": (False, False, False, 4, 2),
    "after the row": (False, True, False, 2, 3),
    "after the dose": (False, True, True, 2, 3),
    "after the line": (True, True, True, 2, 3),
}


@pytest.mark.parametrize("stage", list(STEPS))
def test_a_kill_between_the_bank_row_and_the_dose_leaves_it_spent_charged_once_never_repaid(
        tmp_path, stage):
    """Review Focus 4. The real process killed at each step of trial 3's exchange. After the
    restart: its tokens stay spent (the run that goes on starts at the row's `kept`); its fluid is
    charged once -- in the line where the line was written, else from its synced row, as charged
    whether or not the pump gave it (token §10) -- and never twice; and it is not paid again: the
    pump's own record of what it gave holds the exchange at most once, and the run that goes on pays
    its next exchange at the sixth completed trial, counted on. Killed before the row, nothing was
    spent or charged, and the trial in flight's tokens are not restored."""
    import _token_killed as killed

    lined, rowed, given, balance, completed = STEPS[stage]
    folders, second = _killed(tmp_path, stage)
    lines = _lines(folders)
    assert [line["trial_number"] for line in lines] == ([1, 2, 3] if lined else [1, 2])
    rows = _controls(folders, "exchange")
    assert [row["trial_number"] for row in rows] == ([3] if rowed else [])
    pumped = killed.pumped(tmp_path)
    assert pumped.count(EXCHANGE_ML) == (1 if given else 0), pumped
    charged = math.fsum(line["fluid_ml"] for line in lines) + (
        EXCHANGE_ML if rowed and not lined else 0.0)
    assert math.isclose(second.session.welfare.commanded, charged, abs_tol=1e-9), stage

    _run(second, ["right"] * 4)
    after = [line for line in _lines(folders) if line["run"] == 1]
    assert [line["trial_number"] for line in after] == [4, 5, 6, 7]
    assert after[0]["tokens"]["start"] == balance
    # Counted on: the next exchange at the sixth completed trial of the run.
    paid = [line["trial_number"] for line in after if _exchanged(line)]
    assert paid == ([4, 7] if completed == 2 else [6]), (stage, paid)
    assert not any(row["trial_number"] == 3 for row in _controls(folders, "exchange")[len(rows):])
    total = math.fsum(line["fluid_ml"] for line in _lines(folders)) + (
        EXCHANGE_ML if rowed and not lined else 0.0)
    assert math.isclose(second.session.welfare.commanded, total, abs_tol=1e-9), stage
    # Never paid again: the pump gave the killed trial's exchange at most once, and after the
    # restart only the run's own exchanges.
    assert killed.pumped(tmp_path).count(EXCHANGE_ML) == (1 if given else 0) + len(paid)


def _resumed_note(folders) -> str:
    rows = [row for row in _jsonl(_xcon(folders) / "welfare_notes.jsonl")
            if row.get("kind") == "session resumed"]
    assert len(rows) == 1, rows
    return rows[0]["reason"]


def test_a_killed_runs_tokens_are_held_and_lost_recorded_when_a_run_not_going_on_starts(tmp_path):
    """The final review's I-1 (the token design's anti-goal: "a crash erasing tokens without a row
    saying so"): a token run killed between trials with four tokens is resumed; its tokens are held
    again, the resume's row says so, a pay-out of them is refused with its reason (no exchange
    entries were recorded for them, XC-870), and a plain run -- which does not go on from it --
    starts at zero with the four recorded lost: a `tokens_lost` row under the killed run."""
    from wl_xcon.link import PayOut

    folders = _token_task(tmp_path, [_stage("Long", 30)])
    first = _opened(folders)
    _plays(first, ["right"] * 4, dies_at=2)
    with pytest.raises(KeyboardInterrupt):
        _step(first, _start(acknowledged=(*UNKNOWN,)))
    runs = _xcon(folders) / "runs.jsonl"
    runs.write_text("".join(json.dumps(row) + "\n" for row in _jsonl(runs)[:-1]))
    again = _service(folders)
    _step(again)
    _step(again, ResumeSession(by=JAKE, session_id=SESSION))
    said = _resumed_note(folders)
    assert "token balance of 4 is held" in said and "starts at a token balance" not in said, said

    _step(again, PayOut(by=JAKE))
    (refused,) = _controls(folders, "payout_refused")
    assert "XC-870" in refused["reason"] and not _controls(folders, "payout")

    _plays(again, ["right"])
    _step(again, _start(plan=None, trials=1, acknowledged=(*UNKNOWN,)))
    (lost,) = _controls(folders, "tokens_lost")
    assert (lost["count"], lost["run"]) == (-4, 0)
    (line,) = [line for line in _lines(folders) if line["run"] == 1]
    assert line["tokens"]["start"] == 0


def test_the_resumed_row_says_how_many_trials_changes_may_be_missing(tmp_path):
    """T6: a restart restores the balance from the last line, so the tokens a trial in flight gained
    are not restored, and the `session resumed` row says how many trials' token changes may be
    missing -- the one in flight, killed in its frames as its `Token` fired -- and the balance the
    run that goes on starts from. Killed between trials, none is missing."""
    folders, second = _killed(tmp_path / "in", "in the trial")
    said = _resumed_note(folders)
    assert "token balance of 4" in said and "1 trial in flight" in said, said
    _run(second, ["right"])
    (line,) = [line for line in _lines(folders) if line["run"] == 1]
    assert line["tokens"]["start"] == 4

    between = _token_task(tmp_path / "between", [_stage("Long", 30)])
    first = _opened(between)
    _plays(first, ["right"] * 4, dies_at=2)
    with pytest.raises(KeyboardInterrupt):
        _step(first, _start(acknowledged=(*UNKNOWN,)))
    runs = _xcon(between) / "runs.jsonl"
    runs.write_text("".join(json.dumps(row) + "\n" for row in _jsonl(runs)[:-1]))
    again = _service(between)
    _step(again)
    _step(again, ResumeSession(by=JAKE, session_id=SESSION))
    said = _resumed_note(between)
    assert "token balance of 4" in said and "no trial's token changes are missing" in said, said


def test_a_rebuilt_tally_counts_an_exchange_as_no_paid_trial():
    """The rules' counts read back from the lines (`rewardrules.Tally.rebuild`) count a trial paid by
    its own rewards, never by the exchange its boundary paid, as the loop counts it (the exchange is
    paid after the trial's count), so a streak or an every-Nth schedule is the same after a resume."""
    from wl_xcon.rewardrules import Tally
    from wl_xcon.scheduler import EVERY_TRIAL

    exchange = {"size": "jackpot", "why": "exchange", "ml": 0.3}
    paid = {"size": "reward_correct", "why": "default", "ml": 0.35}
    lines = [{"outcome": "wrong_target", "rewards": [exchange]},
             {"outcome": "correct", "rewards": [paid, exchange]},
             {"outcome": "wrong_target", "rewards": [exchange]}]
    tally = Tally(EVERY_TRIAL).rebuild(lines)
    assert (tally.paid_trials, tally.paid_in_row) == (1, 0)
