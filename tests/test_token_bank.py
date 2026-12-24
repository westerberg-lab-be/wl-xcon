"""**Each run's token bank, every change a row** (XC-289; the reward structure plan's Task 15; the
token economy design's §5, §7 and §10, and its welfare items T5 and T7, approved by the PI
2026-12-19).

- **The bank is the run's** (§5): an exact whole number, zero as a run of a task declaring tokens
  starts, ended with the run. Every change is a row -- `gain`, `loss`, `hand_give`, `hand_take`,
  `lost_at_end`, and `refused` for the part the task's rules or the maximum balance did not take --
  with the frame it happened on (none, between trials), its reason and who, for a person.
- **A `Token` action changes it on its frame** (`welfare.Rig.token`, which moves no fluid), and
  **an outcome's or a condition's gain or loss at the trial's end** (§7). A gain past the maximum
  balance is refused and recorded; a loss past zero, where the task allows no debt, stops at zero
  and the rest is refused; with debt the balance goes below zero.
- **Every trial line carries the balance at its start and its end, and the trial's changes in
  order** (§10), so each line's end is the next line's start plus the hand tokens between them.
- **Tokens left when a run ends are lost** (T5; the PI's "lost"), by the session's end or a switch
  of task: a `lost_at_end` row and the end row's `lost_at_end`, no fluid paid for them; the next run
  starts at zero.
- **A balance at or below zero for the set number of trials is a warning** (T7): on the warnings
  list and the changes feed, "<animal>'s token balance has been at or below zero for <N> trials",
  never a refusal.

The sessions are `wlx taskd`'s service on the simulators (`tests/test_start_block.py`'s), the task
the reference search task declaring tokens, with a `Token` on its saccade to the target and one on
its saccade to a distractor: engine test material, run only in the simulator. The controller's
ruling F22 drops the plan's `test_service_end_is_unchanged`: the manifest test, which never
deselects `service.Service._end`, holds its hash. The new names are imported inside each test, so
that before they exist a test fails rather than erroring at collection.
"""

from __future__ import annotations

import math

import pytest

from test_reward_console import _declaring
from test_start_block import (
    JAKE, UNKNOWN, _jsonl, _open, _service, _start, _step, _trial, _xcon,
)
from wl_xcon.link import EndSession, Stop

#: The task's sizes: the animal's, its jackpot the size an exchange pays.
REWARDS = ("Rewards('animal', (Size('reward_correct'), Size('jackpot')), 'reward_correct')")
#: One stage of `trials` trials of one object.
STAGE = ('Block("Long", [Condition("c", {{\'set_size\': 1}}, target={trials})], '
         'counting=EVERY_TRIAL, trials={trials})')
#: The tokens a test's task declares: a correct trial gains one and a wrong one loses one, beside
#: its `Token`s, six at most; `debt` and `debt_warn_trials` as the test gives them.
#: Exchanged every 1,000 completed trials, so never in these sessions: the exchange is
#: `test_token_exchange.py`'s (the plan's Task 16), and the bank's tests count tokens alone.
TOKENS = ("Tokens(gain={{'correct': 1}}, loss={{'wrong_target': 1}}, max_balance={most}, "
          "debt={debt}, triggers=(EveryN(1000),), exchange=TokenExchange('jackpot', False), "
          "look=TokenLook('disc', Gray(40.0), Polar(10.0, 270.0), 0.8, 1.2), "
          "debt_warn_trials={warn})")
#: Why a run a person stopped ended (`stopped_because`), the reason its lost tokens' row gives.
STOPPED = "stopped by jake (box, unverified)"
#: The debt warning's sentence for the test animal (T7), the brief's words.
DEBT = "testmonk's token balance has been at or below zero for {n} trials"


def _token_task(tmp_path, trials: int, *, most: int = 6, debt: bool = False, warn: int = 20,
                also: str = ""):
    """`--subjects`, `--tasks` and `--root` for a service whose `search.py` declares tokens: a
    `Token(1, "saccade")` on the saccade to the target, a `Token(-1, "distractor")` on the saccade
    to a distractor, and `TOKENS`; one stage of `trials` trials. `also`, a second task file of the
    same content, for a switch of task."""
    folders = _declaring(tmp_path, REWARDS, [STAGE.format(trials=trials)])
    path = folders[1] / "search.py"
    text = path.read_text()
    # The search's own import of the vocabulary is the first; the plan's source adds more after it.
    text = text.replace("from wl_xcon.task import (",
                        "from wl_xcon.task import Token\nfrom wl_xcon.task import (", 1)
    for old, new in (
            ("do=[Mark(4098)]", 'do=[Mark(4098), Token(1, "saccade")]'),
            ("do=[Mark(4104), Mark(4113)],", 'do=[Mark(4104), Mark(4113), Token(-1, "distractor")],')):
        assert text.count(old) == 1, old
        text = text.replace(old, new, 1)
    text += ("from wl_xcon.task import EveryN, Polar, TokenExchange, TokenLook, Tokens\n"
             "TASK = _dataclasses.replace(TASK, tokens="
             + TOKENS.format(most=most, debt=debt, warn=warn) + ")\n")
    path.write_text(text)
    if also:
        from _sessions import undeclaring

        # Another task, so not of the same declared name, which the rig refuses.
        (folders[1] / also).write_text(undeclaring(text, "name"))
    return folders


def _opened(folders):
    service = _service(folders)
    _step(service, _open())
    return service


def _plays(service, script: list[str], at: dict | None = None) -> None:
    """The open session's animal plays `script`, and the run is stopped by a person once it is
    played. `at[n]`, a function called with the session as trial `n`'s world is built -- at the
    boundary before it, before its start row and its first strobe -- stands in for what a person
    does there (a hand token, which the plan's Task 17 puts on the console)."""
    session = service.session

    def built(trial, values, index):
        if at and index in at:
            at[index](session)
        if index == len(script) - 1:
            service.link.queue(Stop(by=JAKE))
        return _trial(script[index], values)

    session.world = built


def _run(service, script: list[str], at: dict | None = None, task: str = "search.py"):
    _plays(service, script, at)
    _step(service, _start(task=task, acknowledged=(*UNKNOWN,)))


def _lines(folders) -> list[dict]:
    return _jsonl(_xcon(folders) / "trials.jsonl")


def _ends(folders) -> list[dict]:
    return [row for row in _jsonl(_xcon(folders) / "runs.jsonl") if row["event"] == "end"]


def _taken(changes) -> int:
    """What a trial's (or the bank's) changes took: every row but a refused one."""
    return sum(change["count"] for change in changes if change["kind"] != "refused")


def _hand(session, count: int):
    """A person's hand token at a boundary: the bank's change with who (the plan's Task 17 sends it
    from the console)."""
    return lambda _session: session.bank.change(count, None, "hand", by=JAKE)


def _bank(**over):
    """A bank of the test economy, by its declaration alone."""
    from wl_xcon.photometry import Gray
    from wl_xcon.task import EveryN, Polar, TokenExchange, TokenLook, Tokens
    from wl_xcon.tokens import Bank

    fields = dict(gain={"correct": 1, "condition:hard": 2}, loss={"wrong_target": 1}, max_balance=6,
                  debt=False, triggers=(EveryN(6),), exchange=TokenExchange("jackpot", False),
                  look=TokenLook("disc", Gray(40.0), Polar(10.0, 270.0), 0.8, 1.2),
                  debt_warn_trials=3)
    settings = over.pop("settings", {})
    fields.update(over)
    return Bank(Tokens(**fields), settings)


#: Right four times, wrong three, right three: each right trial's saccade gains one and its outcome
#: one, each wrong one's loses one and one, at most six.
SCRIPT = ["right"] * 4 + ["wrong"] * 3 + ["right"] * 3
#: The balance each line of `SCRIPT` starts and ends at, a hand give of three before trial 5 (two
#: taken: six at most) and a hand take of one before trial 8 between them.
STARTS = [0, 2, 4, 6, 6, 6, 4, 2, 3, 5]
ENDS = [2, 4, 6, 6, 4, 4, 2, 4, 5, 6]


def _hand_session(tmp_path):
    folders = _token_task(tmp_path, len(SCRIPT))
    service = _opened(folders)
    session = service.session
    _run(service, SCRIPT, {5: _hand(session, 3), 8: _hand(session, -1)})
    return folders, service


# --- the record: every line, every change, the rows' sum ------------------------------------------


def test_every_lines_end_is_the_next_lines_start_plus_hand_tokens_between(tmp_path):
    """Test the path: a whole simulated session of a task declaring tokens gains and loses them
    through its `Token` actions, each on the frame its edge is taken, and through its outcomes, at
    the trial's end. Every line carries `tokens`: its start, its end, and its changes in order with
    their frames, the saccade's `Token` on the frame the saccade landed and the outcome's on the
    trial's last; a line's end is its start plus what its changes took, and the next line's start
    is that end plus the hand tokens a person gave or took between them, which are no line's."""
    folders, service = _hand_session(tmp_path)
    lines = _lines(folders)
    assert [line["outcome"] for line in lines] == (
        ["correct"] * 4 + ["wrong_target"] * 3 + ["correct"] * 3)
    tokens = [line["tokens"] for line in lines]
    assert [held["start"] for held in tokens] == STARTS
    assert [held["end"] for held in tokens] == ENDS

    hand = {5: 2, 8: -1}
    for number, held in enumerate(tokens):
        assert held["end"] == held["start"] + _taken(held["changes"]), (number, held)
        if number:
            assert held["start"] == tokens[number - 1]["end"] + hand.get(number, 0), number
        assert all(change["kind"] not in ("hand_give", "hand_take") for change in held["changes"])

    # Each change with its frame: the saccade's token on the frame it landed (`_trial`'s script: the
    # fixation hold's frames plus 30), then the outcome's on the trial's last frame -- after it on a
    # right trial, whose target is held; the same frame on a wrong one, which the saccade ends.
    for line, held in zip(lines, tokens):
        landed = round(line["params"]["fix_hold"] * 240) + 30
        action, *rest = held["changes"]
        # Its reason names the `Token` (the plan's Task 16): the saccade's or the distractor's.
        named = "action:saccade" if line["outcome"] == "correct" else "action:distractor"
        assert (action["reason"], action["frame"]) == (named, landed), held
        assert isinstance(action["frame"], int)
        outcome = [change for change in rest if change["reason"] == line["outcome"]]
        last = {change["frame"] for change in outcome}
        assert len(last) == 1 and (last.pop() > landed) == (line["outcome"] == "correct"), held
        assert "by" not in action or action["by"] is None

    # The first right trials gain, the fourth's are refused at six, the wrong ones lose.
    assert [(c["kind"], c["count"], c["reason"]) for c in tokens[0]["changes"]] == [
        ("gain", 1, "action:saccade"), ("gain", 1, "correct")]
    assert [(c["kind"], c["count"], c["reason"]) for c in tokens[3]["changes"]] == [
        ("refused", 1, "action:saccade"), ("refused", 1, "correct")]
    assert [(c["kind"], c["count"], c["reason"]) for c in tokens[4]["changes"]] == [
        ("loss", -1, "action:distractor"), ("loss", -1, "wrong_target")]

    # The hand rows are the bank's, with who, between trials.
    rows = service.session.bank.rows
    given = [row for row in rows if row.by is not None]
    assert [(row.kind, row.count, row.frame, row.by) for row in given] == [
        ("hand_give", 2, None, JAKE), ("refused", 1, None, JAKE), ("hand_take", -1, None, JAKE)]


def test_the_rows_sum_to_the_final_balance(tmp_path):
    """Every row the bank holds, but a refused one, sums to its balance: to the last line's end
    before the run's end, which is the end row's `token_balance`, held for a pay-out (the PI,
    2026-12-20), and, with the `lost_at_end` row written when the session ends unpaid, to zero. The
    record alone says the same: the lines' changes plus the hand tokens between them sum to the last
    line's end."""
    from wl_xcon import tokens

    folders, service = _hand_session(tmp_path)
    bank = service.session.bank
    assert bank.held and bank.balance == ENDS[-1]
    _step(service, EndSession(by=JAKE, session_id=None, returned="now", confirm=False))
    rows = bank.rows
    assert {row.kind for row in rows} <= set(tokens.KINDS)
    kept = [row for row in rows if row.kind != tokens.REFUSED]
    lost = [row for row in rows if row.kind == tokens.LOST_AT_END]
    assert [(row.count, row.frame, row.by) for row in lost] == [(-ENDS[-1], None, None)]
    assert sum(row.count for row in kept if row.kind != tokens.LOST_AT_END) == ENDS[-1]
    assert sum(row.count for row in kept) == bank.balance == 0

    lines = _lines(folders)
    hand = sum(row.count for row in kept if row.kind in (tokens.HAND_GIVE, tokens.HAND_TAKE))
    assert sum(_taken(line["tokens"]["changes"]) for line in lines) + hand == ENDS[-1]
    (end,) = _ends(folders)
    assert (end["token_balance"], end["tokens_held"], end["lost_at_end"]) == (
        ENDS[-1], ENDS[-1], 0)
    (row,) = [row for row in _jsonl(_xcon(folders) / "controls.jsonl")
              if row["kind"] == "tokens_lost"]
    assert (row["count"], row["reason"]) == (-ENDS[-1], "the session ended")


# --- the task's rules: zero, debt and the maximum ---------------------------------------------------


def test_a_loss_past_zero_without_debt_stops_at_zero_and_records_the_refused_part(tmp_path):
    """With no debt, a loss past zero takes the balance to zero and records the rest `refused`, its
    count the part not taken, on the same frame and for the same reason; at zero a loss is refused
    whole. Through a session: three wrong trials from zero leave every line at zero, each change
    refused."""
    from wl_xcon.tokens import Row

    bank = _bank()
    bank.begin_trial({})
    assert bank.change(1, 12, "action") == 1
    assert bank.change(-3, 40, "action") == -1
    assert bank.balance == 0
    assert bank.trial_changes() == (
        Row("gain", 1, "action", 12, None), Row("loss", -1, "action", 40, None),
        Row("refused", -2, "action", 40, None))
    bank.outcome("wrong_target", "c", 90, right=False, wrong=True)
    assert bank.trial_changes()[-1] == Row("refused", -1, "wrong_target", 90, None)
    assert bank.balance == 0

    folders = _token_task(tmp_path, 3)
    _run(_opened(folders), ["wrong"] * 3)
    for line in _lines(folders):
        assert (line["tokens"]["start"], line["tokens"]["end"]) == (0, 0)
        assert [(c["kind"], c["count"]) for c in line["tokens"]["changes"]] == [
            ("refused", -1), ("refused", -1)]


def test_with_debt_the_balance_goes_below_zero(tmp_path):
    """A task allowing debt keeps the balance below zero: a loss is taken whole, nothing refused,
    and a later gain counts up from the debt. Through a session, three wrong trials end at -2, -4
    and -6, and a right one at -4."""
    bank = _bank(debt=True)
    bank.begin_trial({})
    assert bank.change(-3, 40, "action") == -3
    assert bank.balance == -3 and [row.kind for row in bank.trial_changes()] == ["loss"]
    assert bank.change(2, 41, "action") == 2 and bank.balance == -1

    folders = _token_task(tmp_path, 4, debt=True)
    _run(_opened(folders), ["wrong"] * 3 + ["right"])
    lines = _lines(folders)
    assert [line["tokens"]["end"] for line in lines] == [-2, -4, -6, -4]
    assert not [c for line in lines for c in line["tokens"]["changes"] if c["kind"] == "refused"]


def test_a_gain_past_the_maximum_balance_is_refused_and_recorded():
    """A gain past the maximum balance takes the balance to it and records the rest `refused`; at
    the maximum a gain is refused whole. The maximum is the setting `tokens:max_balance` where the
    values in force give one (a task setting, item T9; the plan's Call 1), else the declaration's,
    read at each trial's boundary; a hand give is held to it too. An outcome's or a condition's gain
    is the reward setting `reward:tokens:gain:<key>` where one is in force, else the declaration's.
    (The path is `test_every_lines_end_is_the_next_lines_start_plus_hand_tokens_between`'s fourth
    trial, refused at six.)"""
    from wl_xcon.tokens import Row

    bank = _bank(max_balance=3)
    bank.begin_trial({})
    assert bank.change(5, 7, "action") == 3
    assert bank.trial_changes() == (Row("gain", 3, "action", 7, None),
                                    Row("refused", 2, "action", 7, None))
    assert bank.change(1, 8, "action") == 0
    assert bank.trial_changes()[-1] == Row("refused", 1, "action", 8, None)
    assert bank.balance == 3

    bank = _bank()
    bank.begin_trial({"tokens:max_balance": 2, "reward:tokens:gain:correct": 4})
    bank.outcome("correct", "hard", 60, right=True, wrong=False)
    # Four for the outcome, past the setting's two; the condition's two refused whole.
    assert bank.trial_changes() == (
        Row("gain", 2, "correct", 60, None), Row("refused", 2, "correct", 60, None),
        Row("refused", 2, "condition:hard", 60, None))
    bank.begin_trial({"tokens:max_balance": 9})
    assert bank.change(9, None, "hand", by=JAKE) == 7
    assert [row.kind for row in bank.rows[-2:]] == ["hand_give", "refused"]
    with pytest.raises(ValueError, match="tokens:max_balance"):
        bank.begin_trial({"tokens:max_balance": 2.5})


# --- a run's end ------------------------------------------------------------------------------------


def test_tokens_left_at_a_runs_end_or_a_switch_of_task_are_lost_and_no_fluid_is_paid(tmp_path):
    """T5: tokens left when a run ends are lost, unless a person pays them out first (the PI,
    2026-12-20): held as the run ends -- the end row's `tokens_held` beside the balance it ended at
    -- and, not paid out, lost as the next run starts, a `lost_at_end` row naming that and a
    `tokens_lost` row; no fluid is paid for them: the day's commanded fluid is the lines'
    `fluid_ml`, each trial's own rewards. So when a person switches task the second task's run keeps
    none of them. A run that ends with nothing left holds none and writes zeros. A run of a task
    declaring no tokens has no bank and its rows say nothing of tokens."""
    from wl_xcon import tokens

    folders = _token_task(tmp_path, 3, also="other.py")
    service = _opened(folders)
    session = service.session
    _run(service, ["right"] * 3)
    first = session.bank
    paid = session.welfare.commanded
    assert first.held and first.balance == 6
    _run(service, ["right", "wrong", "wrong"], task="other.py")
    assert first.balance == 0 and first.rows[-1].kind == tokens.LOST_AT_END
    assert (first.rows[-1].count, first.rows[-1].reason) == (-6, "run 2 started")
    second = session.bank
    assert second is not first
    (lost,) = [row for row in _jsonl(_xcon(folders) / "controls.jsonl")
               if row["kind"] == "tokens_lost"]
    assert (lost["run"], lost["count"]) == (0, -6)

    lines = _lines(folders)
    assert math.isclose(session.welfare.commanded, math.fsum(line["fluid_ml"] for line in lines),
                        abs_tol=1e-9)
    assert math.isclose(math.fsum(line["fluid_ml"] for line in lines), 4 * 0.35, abs_tol=1e-9)
    ends = _ends(folders)
    assert [(end["token_balance"], end["tokens_held"], end["lost_at_end"]) for end in ends] == [
        (6, 6, 0), (0, 0, 0)]
    assert second.rows[-1].kind != tokens.LOST_AT_END

    plain = _declaring(tmp_path / "plain", REWARDS, [STAGE.format(trials=2)])
    service = _opened(plain)
    _run(service, ["right"] * 2)
    assert service.session.bank is None
    (end,) = _ends(plain)
    assert "lost_at_end" not in end and "token_balance" not in end
    assert all(line["tokens"] is None for line in _lines(plain))


def test_the_next_run_starts_at_zero(tmp_path):
    """The bank lives for one run (§5): the run after one that ended at six starts at zero, its
    first line's start 0, in a bank of its own; the ended bank takes no change, and between the runs
    the rig holds none."""
    folders = _token_task(tmp_path, 3)
    service = _opened(folders)
    _run(service, ["right"] * 3)
    ended = service.session.bank
    # Between runs the rig holds no bank, so a stray token is refused rather than counted.
    assert service.session.rig.bank is None
    _run(service, ["right"] * 2)
    lines = _lines(folders)
    assert [(line["run"], line["tokens"]["start"], line["tokens"]["end"]) for line in lines] == [
        (0, 0, 2), (0, 2, 4), (0, 4, 6), (1, 0, 2), (1, 2, 4)]
    assert service.session.bank is not ended
    with pytest.raises(RuntimeError, match="ended"):
        ended.change(1, None, "hand", by=JAKE)


# --- the debt warning ---------------------------------------------------------------------------------


def test_the_debt_warning_appears_after_the_set_trials_and_never_stops_a_trial(tmp_path):
    """T7: once the balance has ended the set number of trials in a row at or below zero
    (`debt_warn_trials`, 3 here), the warnings list (`warnings.jsonl`, code `token debt`, accepted
    at the boundary by nobody) and the changes feed say "testmonk's token balance has been at or
    below zero for 3 trials" -- once a spell: a fourth and fifth trial there say nothing more, a
    spell of two says nothing, and the next spell of three says it again on the feed, the warnings
    list holding it once. Never a refusal: every trial runs and is recorded, and the run stops as
    the person stops it. The setting `tokens:debt_warn_trials` in force replaces the declaration's
    number."""
    from wl_xcon import warnlist

    script = ["wrong"] * 5 + ["right"] * 2 + ["wrong"] * 3 + ["right"] + ["wrong"] * 3
    folders = _token_task(tmp_path, len(script), warn=3)
    service = _opened(folders)
    _run(service, script)
    lines = _lines(folders)
    assert len(lines) == len(script)
    assert [line["tokens"]["end"] for line in lines] == [0] * 5 + [2, 4, 2, 0, 0, 2, 0, 0, 0]
    said = DEBT.format(n=3)
    feed = [row for row in service.session._controls if row[0] == "warning" and row[3] == said]
    assert len(feed) == 2 and all(row[1] is None for row in feed)
    rows = [row for row in _jsonl(_xcon(folders) / "warnings.jsonl")
            if row["code"] == warnlist.TOKEN_DEBT]
    assert [(row["detail"], row["by"], row["how"], row["run"]) for row in rows] == [
        (said, None, "boundary", 0)]
    (end,) = _ends(folders)
    assert (end["stop_kind"], end["stopped_because"]) == ("operator", STOPPED)

    bank = _bank(debt_warn_trials=3)
    for number in range(6):
        bank.begin_trial({"tokens:debt_warn_trials": 2} if number >= 3 else {})
        warned = bank.end_trial()
        assert warned == (number == 2), number
    assert bank.debt_warning("ab01") == "ab01's token balance has been at or below zero for 2 trials"


def test_the_consoles_debt_count_shows_from_the_warning_on_and_counts_on():
    """The console reads `debt_trials` off the bank: nothing until the spell is warned of, then the
    trials in a row at or below zero, counting on, and nothing again once a gain ends the spell."""
    bank = _bank(debt_warn_trials=3)
    shown = []
    for number in range(6):
        bank.begin_trial({})
        if number == 5:
            assert bank.change(1, 40, "action") == 1
        bank.end_trial()
        shown.append(bank.debt_trials)
    assert shown == [None, None, 3, 4, 5, None]


# --- the route: the rig, a kiosk lane, and the setting in force -----------------------------------------


def test_a_token_reaches_the_runs_bank_through_the_rig_and_moves_no_fluid(tmp_path):
    """`welfare.Rig.token` passes a `Token`'s count, with its frame, to the run's bank (reason
    `tokens.ACTION`) and charges nothing; with no bank open it refuses, never dropping the count.
    The count a `Token` gives is its reward setting's in force (`reward:tokens:action:<name>`, the
    controller's ruling F16), so a value the session holds -- as a console change of it, which the
    plan's Task 16 lets `Session.set` take (ruling F38), is held -- reaches the loop at the next
    trial."""
    from wl_xcon import tokens
    from wl_xcon.dio import Simulated as Card
    from wl_xcon.welfare import Rig

    rig = Rig(card=Card(), welfare=None, wall_clock=lambda: 0.0)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="no run's token bank"):
        rig.token(2, 17)
    bank = _bank()
    bank.begin_trial({})
    rig.bank = bank
    rig.token(2, 17)
    assert bank.trial_changes() == (tokens.Row("gain", 2, tokens.ACTION, 17, None),)
    assert rig.paid == []

    folders = _token_task(tmp_path, 3)
    service = _opened(folders)
    session = service.session
    held = lambda s: s._rewarded.__setitem__("reward:tokens:action:saccade", 3)  # noqa: E731
    _run(service, ["right"] * 3, {1: held})
    # Each `Token`'s row names it (`action:<name>`; the plan's Task 16).
    actions = [[(c["kind"], c["count"]) for c in line["tokens"]["changes"]
                if c["reason"] == f"{tokens.ACTION}:saccade"] for line in _lines(folders)]
    assert actions == [[("gain", 1)], [("gain", 3)], [("refused", 3)]]
    assert math.isclose(session.welfare.commanded, 3 * 0.35, abs_tol=1e-9)


def test_a_kiosk_lanes_token_reaches_its_own_animals_bank(tmp_path, monkeypatch):
    """A kiosk lane keeps its own animal's bank (§16): the fixture touch task, with a `Token` on its
    touch of the target, plays one trial in ab01's lane, and the lane's line carries the token and
    the outcome's gain on its own bank, nothing of it charged."""
    import json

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
        "max_balance=6, debt=False, triggers=(EveryN(6),), exchange=TokenExchange('jackpot', "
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
    assert (held["start"], held["end"]) == (0, 2)
    assert [(c["kind"], c["count"], c["reason"]) for c in held["changes"]] == [
        ("gain", 1, "action:touch"), ("gain", 1, "correct")]
    assert a.session.bank is not None and a.session.rig.bank is a.session.bank
    assert cage.pump.delivered == [_cage.ML_PER_DOSE]


# --- a condition's tokens (the PI's ruling R-C, 2026-12-21) ----------------------------------------


def test_a_conditions_tokens_move_by_the_counting_table_and_never_on_the_kiosks_two_ends():
    """The PI's ruling R-C (2026-12-21): a condition's gain pays only on a trial its counting table
    counts right, and its loss only on one it counts wrong; a trial it owes moves neither. A task
    names another outcome in a condition explicitly (`"<outcome>@condition:<name>"`), and that one
    moves on that outcome alone. On the kiosk's `animal_changed` and `left` no condition's tokens
    move, whatever the call says."""
    from wl_xcon.tokens import Row

    bank = _bank(gain={"condition:hard": 2, "fixation_break@condition:hard": 1},
                 loss={"condition:easy": 1}, debt=True)
    bank.begin_trial({})
    bank.outcome("correct", "hard", 10, right=True, wrong=False)
    bank.outcome("wrong_target", "hard", 11, right=False, wrong=True)
    bank.outcome("fixation_break", "hard", 12, right=False, wrong=False)
    bank.outcome("wrong_target", "easy", 13, right=False, wrong=True)
    bank.outcome("no_response", "easy", 14, right=False, wrong=False)
    bank.outcome("animal_changed", "hard", 15, right=True, wrong=False)
    bank.outcome("left", "easy", 16, right=False, wrong=True)
    bank.outcome("correct", "easy", 17, right=True, wrong=False)
    assert bank.trial_changes() == (
        Row("gain", 2, "condition:hard", 10, None),
        Row("gain", 1, "fixation_break@condition:hard", 12, None),
        Row("loss", -1, "condition:easy", 13, None))


def test_a_conditions_gain_is_not_paid_on_a_wrong_trial_in_a_session(tmp_path):
    """Through a session (the PI's ruling R-C): the search task gaining three in its condition `c`,
    right, wrong, right: each right trial gains its saccade's one and the condition's three (the
    second to the maximum of six), and the wrong trial loses its distractor's one and its outcome's
    one and gains nothing for its condition, as the counting table counts it wrong."""
    folders = _token_task(tmp_path, 3)
    path = folders[1] / "search.py"
    text = path.read_text()
    old = "Tokens(gain={'correct': 1}"
    assert text.count(old) == 1
    path.write_text(text.replace(old, "Tokens(gain={'condition:c': 3}"))
    _run(_opened(folders), ["right", "wrong", "right"])
    lines = _lines(folders)
    assert [[(c["kind"], c["count"], c["reason"]) for c in line["tokens"]["changes"]]
            for line in lines] == [
        [("gain", 1, "action:saccade"), ("gain", 3, "condition:c")],
        [("loss", -1, "action:distractor"), ("loss", -1, "wrong_target")],
        [("gain", 1, "action:saccade"), ("gain", 3, "condition:c")]]
    assert [line["tokens"]["end"] for line in lines] == [4, 2, 6]
