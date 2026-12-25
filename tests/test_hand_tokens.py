"""**Hand tokens and the pay-out of tokens held, from the console** (XC-289; the reward structure
plan's Task 17; the token economy design's §9 and §10, item T4, approved by the PI 2026-12-19; and the
PI's ruling of 2026-12-20 on paying out).

- **A person gives or takes tokens** (`link.HandTokens`, a count above 0 to give, below to take),
  **applied at the next trial boundary** as a setting is, so no trial's count changes under it, and
  **recorded with who**: a `controls.jsonl` row of kind `tokens` with who, when, the count taken
  (and asked), the balance after and the trial it applies before (`trial_number`, which a resume
  reads; the controller's ruling F25), and a row on the changes feed. A hand token is no line's
  change: each line's end is the next line's start plus the hand tokens between them.
- **Given between runs, it waits for the next run**, and is applied as that run starts; a session
  that ends first, or a next run whose task declares no tokens, drops it, saying so. Awaiting the
  animal's return there is no next run, so it is refused.
- **A take below zero follows the task's debt rule**: without debt the balance stops at zero and the
  rest is a `refused` row; with debt it goes below zero.
- **A resume restores a hand token given before the crash** (T6): its row, after the last line, is
  in the rebuilt balance.
- **A block ended early pays no end-of-block exchange by itself** (the PI, 2026-12-20: "paying early
  should be explicitly clicked by the experimenter, not done auto"): a run that ends with tokens
  holds them, and a person's *pay out held tokens* (`link.PayOut`) exchanges them through the
  exchange (`exchange.pay_out`), charged and held to the animal's limits as any exchange is, and
  recorded with who; refused, nothing spent, where the limits refuse it. Held tokens not paid out
  are lost when the next run starts or the session ends (T5).

The sessions are `wlx taskd`'s service on the simulators (`tests/test_start_block.py`'s), the task
the reference search task declaring tokens (`tests/test_token_bank.py`'s and
`tests/test_token_exchange.py`'s): engine test material, run only in the simulator. Every command
goes the console's way: built by `serve.parse_command` from the page's body, then through the wire's
encoding (`link._encode_command`, `_decode_command`), then to the service. The new names are imported
inside each test, so that before they exist a test fails rather than erroring at collection.
"""

from __future__ import annotations

import dataclasses
import json
import math

import pytest

from _sessions import undeclaring
from test_start_block import (
    JAKE, UNKNOWN, _jsonl, _open, _plays, _service, _start, _step, _xcon,
)
from test_token_bank import _token_task as _bank_task
from wl_xcon import actor as actors
from wl_xcon import link, serve
from wl_xcon.link import EndSession, ResumeSession

SESSION = "2027-01-14_01"


def _sent(body: dict):
    """A command as the console sends it: the page's body, signed by jake's box, parsed by
    `wlx serve` and carried over the wire."""
    command = serve.parse_command({**body, "by": "jake"})
    return link._decode_command(link._encode_command(command))


def _give(count: int):
    return _sent({"kind": "tokens", "count": count})


def _opened(folders):
    service = _service(folders)
    _step(service, _open())
    return service


def _run(service, script, commands=None, task="search.py", dies_at=None):
    _plays(service, script, commands, dies_at=dies_at)
    return _step(service, _start(task=task, acknowledged=(*UNKNOWN,)))


def _lines(folders) -> list[dict]:
    return _jsonl(_xcon(folders) / "trials.jsonl")


def _controls(folders, kind: str) -> list[dict]:
    return [row for row in _jsonl(_xcon(folders) / "controls.jsonl") if row["kind"] == kind]


def _feed(service, kind: str) -> list[str]:
    return [row.said for row in service.link.published[-1].controls if row.kind == kind]


def _ends(folders) -> list[dict]:
    return [row for row in _jsonl(_xcon(folders) / "runs.jsonl") if row["event"] == "end"]


JAKE_MAP = actors.to_map(JAKE)


# --- give and take --------------------------------------------------------------------------------


def test_give_and_take_apply_at_the_next_boundary_and_are_recorded_with_who(tmp_path):
    """Three given as trial 2 is built, and two taken as trial 4 is, each drained at the boundary
    after that trial: applied before trials 3 and 5, never inside a trial. Each line's end is the
    next line's start plus the hand tokens between them, and no line holds a hand token. Each is a
    `tokens` row with who, when, the count asked and taken, the balance after, the run and the trial
    it applies before, a feed row naming who, and a bank row of `hand_give` or `hand_take` with who."""
    folders = _bank_task(tmp_path, 8, most=20)
    service = _opened(folders)
    _run(service, ["right"] * 6, {1: [_give(3)], 3: [_give(-2)]})

    lines = _lines(folders)
    assert [line["tokens"]["end"] for line in lines] == [2, 4, 9, 11, 11, 13]
    assert [line["tokens"]["start"] for line in lines] == [0, 2, 7, 9, 9, 11]
    for line, after in zip(lines, lines[1:]):
        between = {2: 3, 4: -2}.get(line["trial_number"], 0)
        assert after["tokens"]["start"] == line["tokens"]["end"] + between, line["trial_number"]
    assert not any(change["kind"].startswith("hand")
                   for line in lines for change in line["tokens"]["changes"])

    rows = _controls(folders, "tokens")
    assert [(row["by"], row["count"], row["asked"], row["balance"], row["trial_number"], row["run"])
            for row in rows] == [(JAKE_MAP, 3, 3, 7, 3, 0), (JAKE_MAP, -2, -2, 9, 5, 0)]
    assert all(isinstance(row["at"], float) and row["at_local"] for row in rows)
    said = _feed(service, "tokens")
    assert len(said) == 2 and all("jake" in one for one in said), said
    assert "3 tokens given" in said[0] and "before trial 3" in said[0] and "balance 7" in said[0]
    assert "2 tokens taken" in said[1] and "balance 9" in said[1]
    held = [(row.kind, row.count, row.by) for row in service.session.bank.rows
            if row.kind.startswith("hand")]
    assert held == [("hand_give", 3, JAKE), ("hand_take", -2, JAKE)]


def test_a_hand_token_while_paused_applies_at_that_boundary(tmp_path, monkeypatch):
    """Paused as trial 2 is built, the run holds at the boundary before trial 3; a token given
    while it holds is drained by the held loop and applied there, before trial 3, and the run goes
    on when resumed: the line before ends at 4 and trial 3 starts at 7."""
    from wl_xcon.link import Pause, Resume

    sent = []
    armed = []

    def idle(self, timeout):
        if armed and not sent:
            sent.append(True)
            self.queue(_give(3))
            self.queue(Resume(by=JAKE))
        return 0

    def pause(session):
        armed.append(True)
        return [Pause(by=JAKE)]

    # Before the session opens: its link binds the link's `idle` then (`service._Routed`).
    monkeypatch.setattr(link.Simulated, "idle", idle)
    folders = _bank_task(tmp_path, 8, most=20)
    service = _opened(folders)
    _run(service, ["right"] * 4, {1: pause})
    (row,) = _controls(folders, "tokens")
    assert (row["count"], row["trial_number"], row["balance"]) == (3, 3, 7), row
    lines = _lines(folders)
    assert [(line["tokens"]["start"], line["tokens"]["end"]) for line in lines] == [
        (0, 2), (2, 4), (7, 9), (9, 11)]
    assert sent


def test_a_run_of_a_task_declaring_no_tokens_refuses_a_hand_token(tmp_path):
    """A run of a task declaring no tokens has no bank: a hand token sent during it is refused at
    the boundary with the sentence, nothing given and nothing recorded as given."""
    bare = _plain_task(tmp_path)
    other = _opened(bare)
    _run(other, ["right"] * 2, {0: [_give(2)]})
    assert not _controls(bare, "tokens")
    refused = [r for r in other.link.published[-1].refusals if r.name == "tokens"]
    assert refused and "declares no tokens" in refused[-1].why, refused


def _plain_task(tmp_path):
    """The bank task's folders, its `search.py` without tokens (the reward console's own)."""
    from test_reward_console import _declaring
    from test_token_bank import REWARDS, STAGE

    return _declaring(tmp_path, REWARDS, [STAGE.format(trials=8)])


def test_a_hand_token_between_runs_waits_for_the_next_run(tmp_path):
    """Between runs a hand token waits: the frame says how many, the feed says it waits, and no
    `tokens` row is written until the next run starts, which takes each at its start, by who gave
    it, before its first trial -- after the held tokens of the run before are lost (T5). A next run
    of a task declaring no tokens drops them, saying so; awaiting the animal's return there is no
    next run, and a hand token is refused."""
    from wl_xcon.link import TokenState

    folders = _bank_task(tmp_path, 8, most=20)
    # Another task, so not of the same declared name, which the rig refuses.
    plain = (_plain_task(tmp_path / "plain")[1] / "search.py").read_text()
    (folders[1] / "plain.py").write_text(undeclaring(plain, "name"))
    service = _opened(folders)
    _run(service, ["right"] * 2)
    assert _step(service).tokens == TokenState(balance=None, held=4, waiting=0)
    frame = _step(service, _give(3), _give(1))
    assert frame.tokens == TokenState(balance=None, held=4, waiting=4)
    assert not _controls(folders, "tokens")
    waits = _feed(service, "tokens")
    assert len(waits) == 2 and all("waits for the next run" in one for one in waits), waits

    _run(service, ["right"] * 2)
    run2 = [line for line in _lines(folders) if line["run"] == 1]
    assert run2[0]["tokens"]["start"] == 4
    rows = _controls(folders, "tokens")
    assert [(row["by"], row["count"], row["balance"], row["trial_number"], row["run"])
            for row in rows] == [(JAKE_MAP, 3, 3, 3, 1), (JAKE_MAP, 1, 4, 3, 1)]
    (lost,) = _controls(folders, "tokens_lost")
    assert (lost["run"], lost["count"]) == (0, -4) and "run 2 started" in lost["reason"]

    _step(service, _give(2))
    _run(service, ["right"], task="plain.py")
    assert len(_controls(folders, "tokens")) == 2
    assert any("was not applied" in one and "declares no tokens" in one
               for one in _feed(service, "tokens")), _feed(service, "tokens")

    _step(service, _give(5))
    _step(service, EndSession(by=JAKE, session_id=None, returned=None, confirm=False))
    assert service.session.phase == "awaiting_return"
    assert any("was not applied" in one and "session ended" in one
               for one in _feed(service, "tokens")), _feed(service, "tokens")
    _step(service, _give(1))
    refused = [r for r in service.link.published[-1].refusals if r.name == "tokens"]
    assert refused and "no next run" in refused[-1].why, refused
    assert len(_controls(folders, "tokens")) == 2


@pytest.mark.parametrize("debt", [False, True], ids=["no debt", "debt"])
def test_a_take_below_zero_follows_the_debt_rule(tmp_path, debt):
    """Five taken at a balance of two: without debt two are taken and three refused, the balance
    stopping at zero, the row saying the two taken of five asked; with debt all five, and the next
    line starts at minus three."""
    folders = _bank_task(tmp_path, 8, most=20, debt=debt)
    service = _opened(folders)
    _run(service, ["right"] * 2, {0: [_give(-5)]})
    (row,) = _controls(folders, "tokens")
    taken, balance = (-5, -3) if debt else (-2, 0)
    assert (row["count"], row["asked"], row["balance"]) == (taken, -5, balance)
    assert _lines(folders)[1]["tokens"]["start"] == balance
    rows = [(r.kind, r.count, r.by) for r in service.session.bank.rows if r.by is not None]
    assert rows == ([("hand_take", -5, JAKE)] if debt
                    else [("hand_take", -2, JAKE), ("refused", -3, JAKE)])
    said = _feed(service, "tokens")[-1]
    assert ("3 refused" in said) != debt, said


def test_a_hand_token_given_before_a_crash_is_in_the_rebuilt_balance(tmp_path):
    """Three given as trial 4 is built apply at the boundary before trial 5, whose world the
    process dies building (its run's end row removed, as a kill leaves it): the row is after the
    last line, and the run that goes on starts at the last line's end plus three."""
    folders = _bank_task(tmp_path, 30, most=20)
    first = _opened(folders)
    with pytest.raises(KeyboardInterrupt):
        _run(first, ["right"] * 6, {3: [_give(3)]}, dies_at=4)
    runs = _xcon(folders) / "runs.jsonl"
    runs.write_text("".join(json.dumps(row) + "\n" for row in _jsonl(runs)[:-1]))
    (row,) = _controls(folders, "tokens")
    assert (row["trial_number"], row["count"]) == (5, 3)
    last = _lines(folders)[-1]
    assert last["trial_number"] == 4

    second = _service(folders)
    _step(second)
    assert _step(second, ResumeSession(by=JAKE, session_id=SESSION)).phase == "between_runs"
    _run(second, ["right"] * 2)
    went = [line for line in _lines(folders) if line["run"] == 1]
    assert went[0]["trial_number"] == 5
    assert went[0]["tokens"]["start"] == last["tokens"]["end"] + 3


# --- the pay-out (the PI, 2026-12-20) -------------------------------------------------------------


def _exchange_task(tmp_path, triggers: str = "(EndOfBlock(),)"):
    """A task exchanging `jackpot` (0.30 mL) for the whole balance at the end of its one block of
    thirty trials (`tests/test_token_exchange.py`'s), two tokens a right trial, ten at most."""
    from test_token_exchange import _stage, _token_task

    return _token_task(tmp_path, [_stage("Long", 30)], triggers=triggers, size="jackpot",
                       per_token=False)


def _fluid(folders) -> float:
    return math.fsum(line["fluid_ml"] for line in _lines(folders))


def test_an_early_end_alone_pays_nothing(tmp_path):
    """A person stops the run four trials into its thirty-trial block: no end-of-block exchange is
    paid, no row says one was, and the fluid is the lines' alone. The run's eight tokens are held,
    the end row says so, and the frame offers them for a pay-out; not paid, they are lost when the
    next run starts, and still nothing is paid for them."""
    from wl_xcon.link import TokenState

    folders = _exchange_task(tmp_path)
    service = _opened(folders)
    _run(service, ["right"] * 4)
    assert not _controls(folders, "exchange") and not _controls(folders, "payout")
    assert not any(entry["why"] == "exchange" for line in _lines(folders)
                   for entry in line["rewards"])
    assert math.isclose(service.session.welfare.commanded, _fluid(folders), abs_tol=1e-9)
    (end,) = _ends(folders)
    assert (end["token_balance"], end["tokens_held"], end["lost_at_end"]) == (8, 8, 0)
    assert _step(service).tokens == TokenState(balance=None, held=8, waiting=0)

    _run(service, ["right"])
    (lost,) = _controls(folders, "tokens_lost")
    assert (lost["run"], lost["count"]) == (0, -8)
    assert not _controls(folders, "payout")
    assert math.isclose(service.session.welfare.commanded, _fluid(folders), abs_tol=1e-9)


def test_a_pay_out_exchanges_the_held_tokens_charged_and_recorded_with_who(tmp_path):
    """After the early stop, *pay out held tokens* exchanges the eight held for one jackpot: a
    `payout` row with who, the tokens spent and kept, the mL and the size, written before the reward
    and charged once; the frame's held tokens are then none, and a second press is refused and
    recorded, nothing paid. A resume counts its fluid. Where the animal's limit refuses the amount,
    it is refused and recorded, nothing spent, charged or given."""
    from wl_xcon.bounds import Ceiling
    from wl_xcon.link import TokenState

    folders = _exchange_task(tmp_path)
    service = _opened(folders)
    _run(service, ["right"] * 4)
    session = service.session
    before = session.welfare.commanded

    held = dataclasses.replace(session.welfare.bounds, ceilings={
        **session.welfare.bounds.ceilings,
        "jackpot": Ceiling(value=0.10, maximum=0.20, unit="mL")})
    kept, session.welfare.bounds = session.welfare.bounds, held
    _step(service, _sent({"kind": "pay_out"}))
    session.welfare.bounds = kept
    (refused,) = _controls(folders, "payout_refused")
    assert refused["by"] == JAKE_MAP and "past its maximum" in refused["reason"], refused
    assert not _controls(folders, "payout") and session.welfare.commanded == before
    assert _step(service).tokens == TokenState(balance=None, held=8, waiting=0)

    frame = _step(service, _sent({"kind": "pay_out"}))
    (row,) = _controls(folders, "payout")
    assert (row["by"], row["spent"], row["kept"], row["size"], row["run"], row["trial_number"]) == (
        JAKE_MAP, 8, 0, "jackpot", 0, None)
    assert math.isclose(row["ml"], 0.30) and "paid out by jake" in row["reason"]
    assert math.isclose(session.welfare.commanded, before + 0.30, abs_tol=1e-9)
    assert frame.tokens == TokenState(balance=None, held=0, waiting=0)
    assert any("paid out" in said for said in _feed(service, "payout"))

    _step(service, _sent({"kind": "pay_out"}))
    assert len(_controls(folders, "payout")) == 1
    assert len(_controls(folders, "payout_refused")) == 2
    assert math.isclose(session.welfare.commanded, before + 0.30, abs_tol=1e-9)

    from wl_xcon import resume

    notes = _jsonl(_xcon(folders) / "welfare_notes.jsonl")
    left_at = float(next(row for row in notes if row["kind"] == "departure")["now"])
    restored = resume.read(_xcon(folders), left_at)
    assert math.isclose(restored.commanded, before + 0.30, abs_tol=1e-9)


def test_a_pay_out_during_a_run_is_paid_while_paused_and_held(tmp_path, monkeypatch):
    """Paused as trial 3 is built, the run holds at the boundary before trial 4 (the PI's ruling
    R-B, 2026-12-21: during a run only while paused and held); clicked while it holds, the pay-out
    is paid there: the `payout` row names trial 4, the bank's balance is then zero, trial 4 starts
    at zero, and its fluid is on no line but charged once. A resume of a run killed then starts at
    what it kept."""
    from wl_xcon.link import Pause, Resume

    sent, armed = [], []

    def idle(self, timeout):
        if armed and not sent:
            sent.append(True)
            self.queue(_sent({"kind": "pay_out"}))
            self.queue(Resume(by=JAKE))
        return 0

    def pause(session):
        armed.append(True)
        return [Pause(by=JAKE)]

    monkeypatch.setattr(link.Simulated, "idle", idle)
    folders = _exchange_task(tmp_path)
    service = _opened(folders)
    _run(service, ["right"] * 5, {2: pause})
    assert sent
    (row,) = _controls(folders, "payout")
    assert (row["trial_number"], row["spent"], row["kept"], row["run"]) == (4, 6, 0, 0)
    lines = _lines(folders)
    assert lines[2]["tokens"]["end"] == 6 and lines[3]["tokens"]["start"] == 0
    assert math.isclose(service.session.welfare.commanded, _fluid(folders) + row["ml"],
                        abs_tol=1e-9)

    from wl_xcon.resume import BankCarried, LastRun, bank_carried

    run = LastRun(session_id=SESSION, run=0, start={}, end=None, lines=tuple(lines[:3]),
                  changes=(), controls=tuple(_controls(folders, "payout")))
    assert bank_carried(run) == BankCarried(0, 3)


@pytest.mark.parametrize("before, said", [
    ([], "the session is not paused, and during a run held tokens are paid out only while it is; "
         "nothing was paid out"),
    (["pause"], "the session's pause has not begun holding yet, and during a run held tokens are "
                "paid out only while it holds; nothing was paid out -- press again once the page "
                "shows the session paused"),
    (["stop"], "the session is stopping (stopped by jake (box, unverified)); nothing was paid out"),
], ids=["running", "pause-not-yet-held", "after-a-stop"])
def test_a_pay_out_during_a_run_not_paused_and_held_or_after_a_stop_is_refused(tmp_path, before,
                                                                               said):
    """The PI's ruling R-B (2026-12-21): during a run a pay-out is refused, recorded with who and
    why and nothing spent, charged or given, while the session runs, while its pause has not begun
    holding (a pause drained with it), and once a stop is decided (a stop ahead of it)."""
    from wl_xcon.link import Pause, Resume, Stop

    folders = _exchange_task(tmp_path)
    service = _opened(folders)
    ahead = {"pause": Pause(by=JAKE), "stop": Stop(by=JAKE)}
    # A pause drained with it is resumed in the same pass, so the run goes on to its end.
    after = [Resume(by=JAKE)] if before == ["pause"] else []
    _run(service, ["right"] * 5, {2: [*(ahead[name] for name in before),
                                      _sent({"kind": "pay_out"}), *after]})
    assert _controls(folders, "payout") == []
    (row,) = _controls(folders, "payout_refused")
    assert (row["reason"], row["by"]) == (said, JAKE_MAP)


# --- the token settings' boxes -----------------------------------------------------------------


def test_the_token_settings_are_console_boxes_the_bank_reads_at_the_next_boundary(tmp_path):
    """`tokens:max_balance` and `tokens:debt_warn_trials` are console settings of a task
    declaring tokens, starting at its declaration's numbers, whole from 1. Lowered from twenty to
    five from a box as trial 2 is built, the maximum applies from the trial its change row names:
    from there every gain is refused (the balance, six, is past it, and nothing takes it away), each
    a `refused` row. A value below 1 is refused at the box, nothing staged."""
    folders = _bank_task(tmp_path, 8, most=20, warn=20)
    service = _opened(folders)
    lowered = _sent({"kind": "set", "name": "tokens:max_balance", "value": 5})
    zero = _sent({"kind": "set", "name": "tokens:debt_warn_trials", "value": 0})
    _run(service, ["right"] * 6, {1: [lowered, zero]})
    session = service.session
    names = {param.name: param for param in session._task.params}
    assert (names["tokens:max_balance"].start, names["tokens:debt_warn_trials"].start) == (20, 20)
    assert names["tokens:max_balance"].whole and names["tokens:max_balance"].low == 1
    (change,) = [row for row in _jsonl(_xcon(folders) / "parameter_changes.jsonl")
                 if row.get("name") == "tokens:max_balance"]
    applied = change["trial_number"]
    assert applied == 4
    lines = _lines(folders)
    assert [line["tokens"]["end"] for line in lines] == [2, 4, 6, 6, 6, 6]
    for line in lines[applied - 1:]:
        assert [c["kind"] for c in line["tokens"]["changes"]] == ["refused", "refused"], line
    assert not [row for row in _jsonl(_xcon(folders) / "parameter_changes.jsonl")
                if row.get("name") == "tokens:debt_warn_trials"]
    assert any(name == "tokens:debt_warn_trials" for name, _, _ in session.refusals)


def test_a_rerun_of_the_calibration_dots_hides_no_token_a_resume_carries():
    """`bank_carried` and `in_flight` over a run with a rerun of the calibration dots in its middle:
    the dots' lines, numbered after a hand token's row, hold no balance and count toward none, and
    do not make that row look counted by a line; a dot in flight is no trial whose tokens were
    lost, and a trial in flight still is."""
    from wl_xcon.resume import BankCarried, LastRun, bank_carried, in_flight

    lines = ({"trial_number": 1, "counting": "counted", "tokens": {"end": 2}},
             {"trial_number": 3, "counting": "counted", "tokens": None,
              "interlude": "eye_calibration"},
             {"trial_number": 4, "counting": "counted", "tokens": None,
              "interlude": "eye_calibration"})
    run = LastRun(session_id=SESSION, run=0, start={}, end=None, lines=lines, changes=(),
                  controls=({"kind": "tokens", "trial_number": 2, "count": 3},))
    starts = [{"run": 0, "trial_number": 1, "trial_in_run": 1},
              *({"run": 0, "trial_number": n, "trial_in_run": 0} for n in (3, 4, 5))]

    assert bank_carried(run) == BankCarried(5, 1)
    assert in_flight(run, starts) == 0
    assert in_flight(run, [*starts, {"run": 0, "trial_number": 6, "trial_in_run": 2}]) == 1
