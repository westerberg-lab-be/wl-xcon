"""**Tokens on the screen, on the trial line, and as event codes** (the token economy design's §8,
§10 and §13; the reward structure plan's Task 18 and its Call 8).

- **The screen draws the bank's count**: at each trial's boundary one stimulus is built for each
  count from 0 to the most the bank can hold (`tokens.row`), at the look in force -- its five console
  settings (`task.TOKENS_LOOK`, the controller's ruling F18) -- and each frame shows the one at the
  bank's balance, none at or below zero (`run.TokenShow`, `run._Loop.frame`). A token is drawn at
  its own place, never from a mean pixels-per-degree (the PI, 2026-10-19; `tokens.TokenRow`).
- **The console shows it signed**, with the trials since the last exchange and the debt warning
  (`link.TokenState`, `web._token_controls`).
- **Every line carries `tokens`**, its start, its end and its changes; the run's start row its
  declaration, its end row `lost_at_end`.
- **The four codes** -- `TOKEN_GAINED` and `TOKEN_LOST` on the frame the bank takes a change,
  `TOKEN_EXCHANGED` with an exchange's row and `HAND_TOKEN` with a hand token's at the boundary --
  looked up by name; a task declaring tokens is refused at load while any is unallocated, naming
  wl-xtasks (ADR-0007). These tests run against `tasks/allocation.py`, which gives the four the
  numbers wl-xtasks allocated (XC-873).
- **Tokens held when the process stops between runs are held again** (XC-823): a resume restores
  them from the end row, to be paid out or lost, recorded -- never dropped unrecorded.
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys

import msgpack
import pytest

from _frames import frame
from test_hand_tokens import _give
from tasks.allocation import ALLOCATION
from test_page_browser import rig  # noqa: F401 -- `rig`, a fixture
from test_start_block import JAKE, UNKNOWN, _jsonl, _open, _service, _start, _step, _trial, _xcon
from test_token_bank import _token_task as _bank_task
from test_token_exchange import _stage
from test_token_exchange import _token_task as _exchange_task
from wl_xcon import link
from wl_xcon.link import ResumeSession, Stop

SESSION = "2027-01-14_01"
GAINED, LOST = ALLOCATION.code_for("TOKEN_GAINED"), ALLOCATION.code_for("TOKEN_LOST")
EXCHANGED, HAND = ALLOCATION.code_for("TOKEN_EXCHANGED"), ALLOCATION.code_for("HAND_TOKEN")
TOKEN_CODES = (GAINED, LOST, EXCHANGED, HAND)


class _Watched:
    """**The frame log**: the trial's world, its every `display` written down before it is passed
    on -- the frame, the row of tokens it shows (its count, and the stimulus itself) and how many
    codes the card had strobed by then. Everything else is the world's."""

    def __init__(self, world, log: list, card) -> None:
        self._world, self._log, self._card = world, log, card

    def __getattr__(self, name):
        return getattr(self._world, name)

    def display(self, visible, frame: int) -> None:
        from wl_xcon.tokens import TOKEN_ROW

        shown = visible.get(TOKEN_ROW)
        self._log.append((frame, None if shown is None else shown.looks.n, shown,
                          len(self._card.codes)))
        self._world.display(visible, frame)


def _played(service, script: list[str], commands: dict | None = None):
    """The open session's animal plays `script`, each trial's world watched (`_Watched`); the
    commands of `commands[n]` sent as trial `n` is built; the run stopped by a person once the
    script is played. Returns each trial's frame log and the count of codes strobed when its world
    was built, before its `TRIAL_START`."""
    session = service.session
    logs: list[list] = []
    built_at: list[int] = []

    def built(trial, values, index):
        for command in (commands or {}).get(index, ()):
            service.link.queue(command)
        if index == len(script) - 1:
            service.link.queue(Stop(by=JAKE))
        built_at.append(len(session.card.codes))
        logs.append([])
        return _Watched(_trial(script[index], values), logs[-1], session.card)

    session.world = built
    _step(service, _start(acknowledged=(*UNKNOWN,)))
    return logs, built_at


def _opened(folders):
    service = _service(folders)
    _step(service, _open())
    return service


def _lines(folders) -> list[dict]:
    return _jsonl(_xcon(folders) / "trials.jsonl")


def _runs(folders, event: str) -> list[dict]:
    return [row for row in _jsonl(_xcon(folders) / "runs.jsonl") if row["event"] == event]


def _controls(folders, kind: str) -> list[dict]:
    return [row for row in _jsonl(_xcon(folders) / "controls.jsonl") if row["kind"] == kind]


def _in_trial(changes: list[dict], last: int) -> list[dict]:
    """A line's gains and losses taken inside the trial, on a frame before its last: what its
    `Token`s took (an outcome's are taken after the trial's last frame is shown)."""
    return [change for change in changes
            if change["kind"] in ("gain", "loss") and change["frame"] is not None
            and change["frame"] < last]


# --- the screen draws the bank -----------------------------------------------------------------


def test_the_drawn_count_equals_the_bank_on_every_frame(tmp_path):
    """**From the frame log, a 500-trial session** (§13): a task declaring tokens, with debt, its
    animal right and wrong at random, so its balance climbs to the maximum and falls below zero.
    On every frame of every trial the row of tokens drawn holds `max(balance, 0)` tokens, the
    balance being the line's start plus every change the bank took on an earlier frame (a change
    shows from the frame after its edge, as anything an edge puts up does); and each count is
    always the same stimulus, one of those built between trials, never one a frame built."""
    trials = 500
    script = random.Random(18).choices(["right", "wrong"], weights=[3, 2], k=trials)
    folders = _bank_task(tmp_path, trials + 5, most=6, debt=True, warn=1000)
    service = _opened(folders)
    logs, _ = _played(service, script)

    lines = _lines(folders)
    assert len(lines) == trials == len(logs)
    shown: dict[int, object] = {}
    lowest = highest = 0
    for line, log in zip(lines, logs):
        tokens = line["tokens"]
        assert [frame for frame, *_ in log] == list(range(1, len(log) + 1)), line["trial_number"]
        for frame, drawn, stimulus, _ in log:
            balance = tokens["start"] + sum(change["count"] for change in tokens["changes"]
                                            if change["kind"] in ("gain", "loss")
                                            and change["frame"] < frame)
            assert drawn == max(balance, 0), (line["trial_number"], frame, balance, drawn)
            assert shown.setdefault(drawn, stimulus) is stimulus, (line["trial_number"], frame)
            lowest, highest = min(lowest, balance), max(highest, balance)
    # The session went both ways: the full row and a debt, which drew none.
    assert highest == 6 and lowest < 0
    assert sorted(shown) == list(range(7))


def test_a_negative_balance_draws_no_tokens_and_the_console_shows_it_signed(rig, tmp_path):
    """**Call 8**: the screen draws `max(balance, 0)`, the console the balance signed. A task with
    debt whose animal misses every trial: from the first loss on, the row of tokens drawn is empty
    while the bank holds less than zero, and the console's bar -- in a real browser, over the wire
    from the session -- says the balance with its sign, the trials since the last exchange, and the
    debt warning once the balance has been at or below zero for its trials, uncut at 1024, 1280 and
    1440 px wide."""
    from test_hand_reward_page import _FLAWS, WIDTHS
    from test_hand_tokens_page import _shown
    from test_page_browser import _sign_in

    folders = _bank_task(tmp_path, 12, most=6, debt=True, warn=3)
    service = _opened(folders)
    session = service.session
    page = rig.browser_page()
    _sign_in(page)
    seen = {}

    def at(index):
        if index != 6:
            return ()
        # The boundary before trial 7: six missed trials, each losing two. The session's frame as
        # the console receives it: encoded and decoded, over the wire.
        frame = link.decode(link.encode(service.link.published[-1]))
        seen["state"] = frame.tokens
        seen["balance"] = session.bank.balance
        rig.hub.offer(frame)
        want = f"tokens {session.bank.balance}"
        rig.wait_for(lambda: want in _shown(page))
        seen["said"] = _shown(page)
        seen["flaws"] = {}
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 800})
            page.wait_for_timeout(100)  # housekeeping: a layout after the resize
            seen["flaws"][width] = page.evaluate(_FLAWS)
        return ()

    commands = {index: (lambda index=index: at(index)) for index in range(8)}
    logs = []

    def built(trial, values, index):
        commands[index]()
        if index == 7:
            service.link.queue(Stop(by=JAKE))
        logs.append([])
        return _Watched(_trial("wrong", values), logs[-1], session.card)

    session.world = built
    _step(service, _start(acknowledged=(*UNKNOWN,)))

    lines = _lines(folders)
    assert [line["tokens"]["end"] for line in lines] == [-2, -4, -6, -8, -10, -12, -14, -16]
    for line, log in zip(lines, logs):
        assert all(drawn == 0 for _, drawn, _, _ in log), line["trial_number"]
    assert seen["balance"] == -12
    assert seen["state"] == link.TokenState(balance=-12, held=0, waiting=0, since_exchange=6,
                                            debt_trials=6)
    words = seen["said"]
    at_ = [words.find(said) for said in
           ("tokens -12", "6 trials since exchange", "IN DEBT 6 TRIALS", "give 1", "take 1")]
    assert all(found >= 0 for found in at_) and at_ == sorted(at_), words
    assert seen["flaws"] == dict.fromkeys(WIDTHS, []), seen["flaws"]


def test_the_row_is_drawn_from_its_settings_each_token_at_its_own_place():
    """**The look is a set of console settings** (ruling F18): a task declaring tokens carries the
    five, starting at its `TokenLook`; the row a boundary builds reads them, so a changed setting is
    the next trial's look. Each token is drawn at its own place along the row from the first,
    `spacing` degrees of true visual angle apart (`geometry.on_circle_deg`), never a mean
    pixels-per-degree: at 10 degrees below center the per-axis step is longer than at the center."""
    from _rig import DIRECT

    from wl_xcon import screen
    from wl_xcon.geometry import on_circle_deg
    from wl_xcon.photometry import Gray
    from wl_xcon.task import (
        TOKENS_LOOK, EveryN, Polar, Square, State, TokenExchange, TokenLook, Tokens, Trial,
        token_settings,
    )
    from wl_xcon.tokens import TOKEN_ROW, look_in_force, row

    declared = Tokens(gain={"correct": 1}, loss={}, max_balance=5, debt=False,
                      triggers=(EveryN(3),), exchange=TokenExchange("jackpot", False),
                      look=TokenLook("disc", Gray(40.0), Polar(10.0, 270.0), 0.8, 1.2),
                      debt_warn_trials=20)
    params = {param.name: param for param in token_settings(declared)}
    assert [params[name].start for name in TOKENS_LOOK] == ["disc", 0.8, 1.2, 10.0, 270.0]
    looked = look_in_force(declared, {"tokens:look:shape": "square", "tokens:look:size_deg": 0.5,
                                      "tokens:look:eccentricity": 0.0})
    assert looked == TokenLook("square", Gray(40.0), Polar(0.0, 270.0), 0.5, 1.2)
    rows = row(looked, 5)
    assert [stimulus.looks.n for stimulus in rows] == [0, 1, 2, 3, 4, 5]
    assert all(stimulus.name == TOKEN_ROW and isinstance(stimulus.looks.looks, Square)
               for stimulus in rows)

    trial = Trial(start="a", states=[State("a", go=[])])
    for look in (declared.look, looked):
        drawn = screen.resolve({TOKEN_ROW: row(look, 3)[3]}, {}, trial, DIRECT,
                               frame_period=1 / 240).items
        first = drawn[0].at_left
        assert [item.name for item in drawn] == [f"{TOKEN_ROW}.{i}" for i in range(3)]
        assert [item.at_left for item in drawn] == [
            pytest.approx(on_circle_deg(first[0], first[1], 1.2 * i, 0.0)) for i in range(3)]
    below = screen.resolve({TOKEN_ROW: row(declared.look, 2)[2]}, {}, trial, DIRECT,
                           frame_period=1 / 240).items
    assert below[1].at_left[0] - below[0].at_left[0] > 1.2 + 1e-3
    assert screen.resolve({TOKEN_ROW: rows[0]}, {}, trial, DIRECT, frame_period=1 / 240).items == ()


# --- the record ----------------------------------------------------------------------------------


def test_each_line_carries_start_end_and_its_changes(tmp_path):
    """Every line's `tokens`: its `start`, its `end`, and its `changes` in order, each with its
    `kind`, `count`, `reason` and `frame`, and an exchange its `spent` and `kept`; the end its start
    plus what the changes took. The run's start row records the task's token declaration, every
    field; its end row `lost_at_end`."""
    from wl_xcon.declarations import canonical
    from wl_xcon.cli import _load_task

    folders = _exchange_task(tmp_path, [_stage("Long", 30)])
    service = _opened(folders)
    _played(service, ["right"] * 7)

    lines = _lines(folders)
    assert len(lines) == 7
    exchanged = 0
    for line in lines:
        tokens = line["tokens"]
        assert set(tokens) == {"start", "end", "changes"}, line["trial_number"]
        for change in tokens["changes"]:
            want = {"kind", "count", "reason", "frame"}
            if change["kind"] == "exchange":
                want |= {"spent", "kept"}
                exchanged += 1
                assert change["count"] == -change["spent"]
            assert want <= set(change), change
        assert tokens["end"] == tokens["start"] + sum(
            change["count"] for change in tokens["changes"] if change["kind"] != "refused")
    assert exchanged == 2
    (start,) = _runs(folders, "start")
    task = _load_task(folders[1] / "search.py")
    assert start["tokens"] == json.loads(json.dumps(canonical(task.tokens, every_field=True)))
    assert {"gain", "loss", "max_balance", "debt", "triggers", "exchange", "look",
            "debt_warn_trials"} <= set(start["tokens"]["fields"])
    (end,) = _runs(folders, "end")
    assert end["lost_at_end"] == 0 and end["tokens_held"] == lines[-1]["tokens"]["end"]


def test_each_code_is_strobed_on_its_frame(tmp_path):
    """**Each code on its frame** (§10): `TOKEN_GAINED` or `TOKEN_LOST` on the frame its `Token`'s
    change is taken, one a change, between that frame's display and the next; an outcome's after
    the trial's outcome marker and before `TRIAL_END`; `TOKEN_EXCHANGED` with each exchange's row,
    between trials, the row carrying it; and `HAND_TOKEN` with each hand token's row at the
    boundary it applies, the row carrying it. No token code anywhere else."""
    from wl_xcon.codes import TRIAL_END
    from wl_xcon.task import Outcome

    folders = _exchange_task(tmp_path, [_stage("Long", 30)])
    service = _opened(folders)
    session = service.session
    script = ["right", "wrong", "right", "right", "wrong", "right", "right", "right"]
    logs, built_at = _played(service, script, {1: [_give(2)], 4: [_give(-1)]})
    codes = session.card.codes
    outcomes = session.allocation.outcomes

    lines = _lines(folders)
    assert len(lines) == len(script)
    ends = []
    for number, (line, log) in enumerate(zip(lines, logs)):
        changes, last = line["tokens"]["changes"], len(log)
        frames = [first for _, _, _, first in log]
        for at, (frame, _, _, first) in enumerate(log[:-1]):
            strobed = codes[first:frames[at + 1]]
            taken = [change for change in _in_trial(changes, last) if change["frame"] == frame]
            assert [code for code in strobed if code in TOKEN_CODES] == [
                GAINED if change["kind"] == "gain" else LOST for change in taken], (number, frame)
        until = built_at[number + 1] if number + 1 < len(built_at) else len(codes)
        tail = codes[frames[-1]:until]
        marker = tail.index(outcomes[Outcome(line["outcome"])])
        closed = tail.index(TRIAL_END, marker)
        on_last = [change for change in changes if change["kind"] in ("gain", "loss")
                   and change["frame"] == last and change["reason"].startswith("action:")]
        by_outcome = [change for change in changes if change["kind"] in ("gain", "loss")
                      and not change["reason"].startswith("action:")]
        assert [code for code in tail[:marker] if code in TOKEN_CODES] == [
            GAINED if change["kind"] == "gain" else LOST for change in on_last], number
        assert tail[marker + 1:closed] == [
            GAINED if change["kind"] == "gain" else LOST for change in by_outcome], number
        exchanges = [change for change in changes if change["kind"] == "exchange"]
        assert [code for code in tail[closed:] if code in TOKEN_CODES] == (
            [EXCHANGED] * len(exchanges) + [HAND] * {1: 1, 4: 1}.get(number, 0)), number
        ends.append(until)
    # Nothing strobed a token code before the run's first trial was built.
    assert not set(codes[:built_at[0]]) & set(TOKEN_CODES)
    rows = _controls(folders, "exchange")
    assert len(rows) == 2 and all(row["event_code"] == EXCHANGED for row in rows)
    hands = _controls(folders, "tokens")
    assert [(row["count"], row["event_code"]) for row in hands] == [(2, HAND), (-1, HAND)]
    assert codes.count(EXCHANGED) == 2 and codes.count(HAND) == 2


def test_a_task_whose_token_codes_are_unallocated_is_refused(tmp_path):
    """**Refused at load, naming wl-xtasks** (ADR-0007: wl-xcon allocates nothing): a task declaring
    tokens against an allocation that numbers none of the four -- `tasks/allocation.py` without them,
    as it was before wl-xtasks numbered them (XC-873) -- is refused, each missing name said and who
    numbers them; against `tasks/allocation.py` it loads; and the reference tasks, which declare no
    tokens, load against either. Through the session too: its start is refused, and no trial runs."""
    from wl_xcon.check import UNALLOCATED_TOKEN_CODE, check_task
    from wl_xcon.cli import _load_allocation, _load_task
    from wl_xcon.codes import TOKEN_EVENTS
    from test_reference_tasks import TASK_FILES, TASKS

    folders = _bank_task(tmp_path, 4)
    task = _load_task(folders[1] / "search.py")
    path = tmp_path / "tokenless_allocation.py"
    path.write_text(
        "import dataclasses\n"
        "from pathlib import Path\n"
        "from wl_xcon.cli import _load_allocation\n"
        f"_BASE = _load_allocation(Path({str(TASKS / 'allocation.py')!r}))\n"
        "ALLOCATION = dataclasses.replace(_BASE, task_events={\n"
        f"    code: name for code, name in _BASE.task_events.items() if name not in {TOKEN_EVENTS!r}}})\n",
        encoding="utf-8")
    lacking = _load_allocation(path)
    assert set(TOKEN_EVENTS).isdisjoint(lacking.task_events.values())
    assert set(TOKEN_EVENTS) <= set(ALLOCATION.task_events.values())
    (refused,) = [found for found in check_task(task, lacking)
                  if found.code == UNALLOCATED_TOKEN_CODE]
    assert refused.blocking
    for name in ("TOKEN_GAINED", "TOKEN_LOST", "TOKEN_EXCHANGED", "HAND_TOKEN", "wl-xtasks",
                 "four token codes"):
        assert name in refused.detail, (name, refused.detail)
    assert not [found for found in check_task(task, ALLOCATION)
                if found.code == UNALLOCATED_TOKEN_CODE]
    for name in TASK_FILES:
        reference = _load_task(TASKS / f"{name}.py")
        for allocation in (lacking, ALLOCATION):
            assert not [found for found in check_task(reference, allocation)
                        if found.code == UNALLOCATED_TOKEN_CODE], name

    service = _service(folders)
    service.allocation, service.allocation_path = lacking, str(path)
    _step(service, _open())
    session = service.session
    session.world = lambda trial, values, index: _trial("right", values)
    frame = _step(service, _start(acknowledged=(*UNKNOWN,)))
    said = " ".join(refusal.why for refusal in frame.refusals)
    assert "TOKEN_GAINED" in said and "wl-xtasks" in said, said
    assert _lines(folders) == []


# --- the frame builds nothing for the row ---------------------------------------------------------


def test_no_frame_allocates_for_the_token_row(monkeypatch):
    """**Hot-path discipline** (CLAUDE.md; XC-414): a trial of a task whose `Token`s change the bank
    on their frames, run by `run_trial` with its row of tokens (`run.TokenShow`): a frame that takes
    no edge builds nothing at all -- the row it puts up is one built between trials, picked by an
    index -- and one that takes an edge only its record and the bank's row (`_A_TRANSITION`, the
    bank's `Row`). Each frame measured as `run_trial` calls it, `_Loop.frame` wrapped on the class;
    the row on the display is the bank's count on every frame."""
    from _builds import builds_of, built_on
    from test_gaze import _A_TRANSITION, _records
    from test_token_bank import _bank

    from wl_xcon import run
    from wl_xcon.run import Scripted, TokenShow, run_trial
    from wl_xcon.task import (
        After, Disc, Mark, On, Outcome, Show, State, Stimulus, Token, Trial,
    )
    from wl_xcon.tokens import TOKEN_ROW, row

    trial = Trial(start="a", states=[
        State("a", enter=[Show(Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3)))],
              go=[On(After(0.05), "b", do=[Token(2, "early")])]),
        State("b", go=[On(After(0.05), "c", do=[Token(-1, "late"), Mark(4098)])]),
        State("c", go=[On(After(0.05), Outcome.CORRECT, do=[Token(1, "last")])]),
    ])
    bank = _bank(debt=True)
    bank.begin_trial({})

    class Port:
        """The rig's effects port as far as tokens go: the bank takes each `Token`."""

        def reward(self, ref):
            return None

        def token(self, count, frame, name=None):
            bank.change(count, frame, name)

    shown = TokenShow(row(bank.tokens.look, bank.max_balance), bank, GAINED, LOST)
    marks = []
    Port.mark = lambda self, code: marks.append(code)  # the codes the loop strobed, in order
    frame_of = run._Loop.frame
    records = _records()
    steady, took, drawn = set(), set(), []

    def measured_frame(loop, frame: int) -> bool:
        ended, states = [], len(loop.visited)

        def step() -> None:
            ended.append(frame_of(loop, frame))

        built = set(built_on(step, named=records))
        drawn.append((loop.visible[TOKEN_ROW].looks.n, bank.balance))
        (took if ended[0] or len(loop.visited) != states else steady).update(built)
        return ended[0]

    monkeypatch.setattr(run._Loop, "frame", measured_frame)
    result = run_trial(trial, Scripted({}), 1 / 240, values={}, effects=Port(), tokens=shown)

    assert result.outcome is Outcome.CORRECT
    assert builds_of(run_trial) == []
    assert sorted(steady) == []
    # The bank's change on a frame its edge takes (the plan's Task 15's): its row, and the
    # sentences of the faults it refuses with, read whole.
    changed = {("Bank.change", "tuple"), ("Bank.change", "string"), ("Row.__init__", "tuple")}
    assert sorted(took - _A_TRANSITION - changed) == [], sorted(took)
    # The row drawn on a frame is the bank's count as the frame began: the change an edge takes
    # shows from the frame after it.
    assert [n for n, _ in drawn[:3]] == [0, 0, 0] and drawn[-1][0] == 1
    assert marks.count(GAINED) == 2 and marks.count(LOST) == 1


# --- held tokens survive a restart between runs (XC-823) ------------------------------------------


def _killed_between_runs(tmp_path):
    """A token run a person stopped, its tokens held, whose real process is then killed (SIGKILL)
    before anyone pays them out (`_token_killed`'s `between runs`); then a second service over the
    same root, which finds the session stranded and resumes it."""
    import _sessions
    import _token_killed as killed

    folders = _exchange_task(tmp_path, [_stage("Long", 30)])
    ended = subprocess.run([sys.executable, killed.__file__, str(tmp_path), "between runs",
                            repr(_sessions.WALL)],
                           capture_output=True, text=True, timeout=180,
                           env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    assert ended.returncode == -9, (ended.returncode, ended.stderr[-3000:])
    second = _service(folders)
    _step(second)
    resumed = _step(second, ResumeSession(by=JAKE, session_id=SESSION))
    assert resumed.phase == "between_runs", (resumed.refusals, resumed.stranded)
    second.session.pump = second.session.welfare.pump = killed.Pump(tmp_path)
    return folders, second


@pytest.mark.parametrize("then", ["paid out", "lost at the next run"])
def test_tokens_held_when_the_process_stops_between_runs_are_held_again(tmp_path, then):
    """**XC-823**: a run a person stopped ends with its tokens held for a pay-out; its process is
    killed before anyone pays them out. The resumed session holds them again -- the console shows
    them, and its `session resumed` row says so -- so a person's *pay out held tokens* exchanges
    them through the entries the end row recorded, charged and given once; or the next run's start
    loses them, a `tokens_lost` row with their count. Never dropped unrecorded."""
    import _token_killed as killed

    folders, second = _killed_between_runs(tmp_path)
    (end,) = _runs(folders, "end")
    held = end["tokens_held"]
    assert held > 0 and end["lost_at_end"] == 0
    assert [entry["balance"] for entry in end["held_exchange"]] == list(range(1, held + 1))
    session = second.session
    assert session.bank.held and session.bank.balance == held
    rows = [row for row in _jsonl(_xcon(folders) / "welfare_notes.jsonl")
            if row.get("kind") == "session resumed"]
    assert len(rows) == 1 and f"the {held} tokens run 1 held" in rows[0]["reason"], rows
    frame = second.link.published[-1]
    assert frame.tokens is not None and frame.tokens.held == held
    given = killed.pumped(tmp_path)

    if then == "paid out":
        second.link.queue(_sent_pay_out())
        _step(second)
        (row,) = _controls(folders, "payout")
        entry = end["held_exchange"][held - 1]
        assert entry["spent"] > 0
        assert (row["spent"], row["kept"], row["trial_number"]) == (
            entry["spent"], held - entry["spent"], None)
        assert row["ml"] == entry["ml"] and row["event_code"] == EXCHANGED
        assert killed.pumped(tmp_path) == [*given, entry["ml"]]
        assert session.card.codes.count(EXCHANGED) == 1
        assert _controls(folders, "tokens_lost") == []
    else:
        _token_codes_world(second)
        _step(second, _start(acknowledged=(*UNKNOWN,)))
        (lost,) = _controls(folders, "tokens_lost")
        assert lost["count"] == -held and "run 2 started" in lost["reason"]
        # The next run's own reward the only fluid given since; none for the tokens lost.
        assert killed.pumped(tmp_path)[:len(given)] == given
        assert _controls(folders, "payout") == []


def _sent_pay_out():
    from wl_xcon import serve

    command = serve.parse_command({"kind": "pay_out", "by": "jake"})
    return link._decode_command(link._encode_command(command))


def _token_codes_world(service) -> None:
    """The resumed session's next run: one right trial, then a person's stop."""
    def built(trial, values, index):
        service.link.queue(Stop(by=JAKE))
        return _trial("right", values)

    service.session.world = built


def test_a_runs_tokens_survive_the_wire_a_debt_with_its_sign():
    """The console's token count is read off the frame (`link._tokens_in`): a balance in debt and
    tokens waiting to be taken back keep their sign, and a run that has never exchanged keeps its
    `None`s. A frame with no tokens decodes with none."""
    for state in (link.TokenState(balance=-12, held=0, waiting=-3, since_exchange=6, debt_trials=2),
                  link.TokenState(balance=None, held=4, waiting=1, since_exchange=None,
                                  debt_trials=None)):
        assert link.decode(link.encode(frame(tokens=state))).tokens == state
    assert link.decode(link.encode(frame())).tokens is None


@pytest.mark.parametrize("name, value", [
    ("balance", "gone"), ("balance", True), ("balance", 1.5), ("balance", "3"),
    ("waiting", None), ("waiting", False), ("waiting", 0.5),
    ("held", -1), ("held", None), ("since_exchange", -1), ("debt_trials", -1), ("other", 1),
])
def test_a_frame_misshaping_its_tokens_is_refused_as_a_frame(name, value):
    """A field gone, one too many, a count that is no whole number, or a count from 0 below 0."""
    sent = frame(tokens=link.TokenState(balance=2, held=2, waiting=0, since_exchange=1,
                                        debt_trials=0))
    bad = msgpack.unpackb(link.encode(sent), raw=False)
    if value == "gone":
        del bad["tokens"][name]
    else:
        bad["tokens"][name] = value
    with pytest.raises(link.FrameError):
        link.decode(msgpack.packb(bad, use_bin_type=True))
