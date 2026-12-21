"""A task's token declaration and the `Token` action (XC-289; the reward structure plan's Task 14;
the token economy design's §5 to §8, §10 and §16).

A task declares its tokens (`task.Tokens`): what gains and loses them (an outcome's value, or a
condition's, `condition:<name>`), the maximum balance, whether the balance may go below zero, when
they are exchanged (`FullRow()`, `CashOut()`, `EveryN(n)`, `EndOfBlock()`), which of its sizes an
exchange pays and whether per token (`TokenExchange`), how the row looks (`TokenLook`), and after how
many trials at or below zero the console warns. A `Token(count, name)` on an edge gains or loses
tokens on its frame, its count the default of the reward setting `reward:tokens:action:<name>` (the
controller's ruling F16); an `Exchange()` is the animal's cash-out. `check.check_task` refuses a
malformed declaration in a sentence, and on the Python loop refuses the two triggers paid inside a
trial, naming the Rust engine (the plan's Call 5). The kiosk's room count counts each `Exchange`
and each positive `Token` as the dearest exchange entry (the controller's rulings F19, F41).

The new names are imported inside each test, so that before they exist a test fails rather than
erroring at collection.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

import _token_codes
from wl_xcon.check import check_task
from wl_xcon.cli import _load_allocation, _load_task
from wl_xcon.photometry import Gray
from wl_xcon.task import (
    After, Block, Condition, Mark, On, Outcome, Plan, Polar, Reward, State, Trial,
)

ROOT = Path(__file__).resolve().parents[1]
BASE = _load_task(ROOT / "tasks" / "fixation_detection.py")
#: The allocation a session loads the reference tasks with, so their codes are allocated.
#: With the four token codes' stand-ins (`_token_codes`): a token task is refused without them.
ALLOCATION = _token_codes.given(_load_allocation(ROOT / "tasks" / "allocation.py"))

#: The codes the token declaration's checks give: a malformed declaration, and a trigger paid
#: inside a trial on the Python loop.
CODES = ("bad-tokens", "needs-engine")

#: The engine refusal's sentence (the plan's Call 5), for a trigger.
ENGINE = ("the token trigger {trigger} exchanges tokens inside a trial, which needs the Rust "
          "trial engine (ADR-0015); on today's loop nothing in a trial could pay it, so the task "
          "is refused")

NEAR = Condition("near", {"target_x": 5.0}, target=2)
FAR = Condition("far", {"target_x": 12.0}, target=2)
PLAN = Plan([Block("b", [NEAR, FAR])])


def _found(task, *, engine: bool = False, codes: tuple = CODES) -> list:
    return [f for f in check_task(task, engine=engine) if f.code in codes]


def _rewards():
    from wl_xcon.task import Rewards, Size

    return Rewards("animal", (Size("reward_correct"), Size("reward_jackpot")), "reward_correct")


def _tokens(**over):
    """Seo and colleagues' economy, as a task writes it: a correct trial gains one, a fixation
    break loses one, six exchanged for the jackpot every six trials."""
    from wl_xcon.task import EveryN, TokenExchange, TokenLook, Tokens

    fields = dict(gain={"correct": 1}, loss={"fixation_break": 1}, max_balance=6, debt=False,
                  triggers=(EveryN(6),), exchange=TokenExchange("reward_jackpot", per_token=False),
                  look=TokenLook("disc", Gray(40.0), Polar(10.0, 270.0), 0.8, 1.2),
                  debt_warn_trials=20)
    fields.update(over)
    return Tokens(**fields)


def _edges(trial: Trial, state: str, guard_type: type, *extra) -> Trial:
    """`trial` with `extra` actions appended to `state`'s edge guarded by `guard_type`."""
    states = []
    for each in trial.states:
        if each.name == state:
            each = dataclasses.replace(each, go=[
                dataclasses.replace(edge, do=[*edge.do, *extra])
                if isinstance(edge.guard, guard_type) else edge
                for edge in each.go])
        states.append(each)
    return dataclasses.replace(trial, states=states)


def _with(*extra, state: str = "stim_on", guard: str = "SaccadeTo", tokens="default", **over):
    """The fixation detection task declaring a jackpot and `tokens`, with `extra` on an edge."""
    from wl_xcon import task as vocabulary

    trial = _edges(BASE.trial, state, getattr(vocabulary, guard), *extra)
    return dataclasses.replace(
        BASE, structures={BASE.default: trial}, rewards=_rewards(),
        tokens=_tokens() if tokens == "default" else tokens, **over)


# --- equality -------------------------------------------------------------------------------------


def test_token_and_exchange_compare_by_their_fields():
    """XC-342's lesson, from the start: two actions compare, and hash, by what they say, so a test
    holding two tasks' states equal can see a token's count or its setting differ."""
    from wl_xcon.declarations import canonical, content_hash
    from wl_xcon.task import Exchange, Token

    assert Token(1, "touch") == Token(1, "touch")
    assert hash(Token(1, "touch")) == hash(Token(1, "touch"))
    assert Token(1, "touch") != Token(2, "touch")
    assert Token(1, "touch") != Token(1, "look")
    assert Token(-1, "touch") != Token(1, "touch")
    assert Exchange() == Exchange() and hash(Exchange()) == hash(Exchange())
    assert Token(1, "touch") != Exchange() and Exchange() != Token(1, "touch")
    assert Token(1, "touch") != Mark(1) and Token(1, "touch") != Reward("touch")
    assert len({Token(1, "a"), Token(1, "a"), Token(2, "a"), Exchange(), Exchange()}) == 3
    with pytest.raises(dataclasses.FrozenInstanceError):
        Token(1, "touch").count = 2  # type: ignore[misc]

    one = State("s", go=[On(After(1.0), Outcome.CORRECT, do=[Token(1, "touch")])])
    two = State("s", go=[On(After(1.0), Outcome.CORRECT, do=[Token(2, "touch")])])
    assert one != two
    assert canonical(Token(2, "touch")) == {"class": "Token",
                                             "fields": {"count": 2, "name": "touch"}}
    assert canonical(Exchange()) == {"class": "Exchange", "fields": {}}
    # The declaration and its actions are part of what the task is.
    hashes = {content_hash(BASE), content_hash(_with(Token(1, "saccade"))),
              content_hash(_with(Token(2, "saccade"))),
              content_hash(_with(Token(1, "saccade"), tokens=_tokens(max_balance=8)))}
    assert len(hashes) == 4


# --- the load checks ------------------------------------------------------------------------------


def _malformed():
    """Each malformed declaration, with the one sentence that refuses it."""
    from wl_xcon.task import (
        CashOut, EndOfBlock, EveryN, Exchange, FullRow, Token, TokenExchange, TokenLook,
    )

    look = TokenLook("disc", Gray(40.0), Polar(10.0, 270.0), 0.8, 1.2)
    return [
        ("gain not whole", _with(tokens=_tokens(gain={"correct": 1.5})),
         "the tokens' gain for 'correct' is 1.5, and it is a whole number, 1 or more"),
        ("gain zero", _with(tokens=_tokens(gain={"correct": 0})),
         "the tokens' gain for 'correct' is 0, and it is a whole number, 1 or more"),
        ("loss a bool", _with(tokens=_tokens(loss={"fixation_break": True})),
         "the tokens' loss for 'fixation_break' is True, and it is a whole number, 1 or more"),
        ("gain not a dict", _with(tokens=_tokens(gain=[("correct", 1)])),
         "the tokens' gain is [('correct', 1)], and it is a dict of an outcome's value (such as "
         "'correct') or 'condition:<name>' to a whole number of tokens"),
        ("gain for no outcome", _with(tokens=_tokens(gain={"right": 1})),
         "the tokens' gain names 'right', which is neither an outcome's value (such as 'correct'), "
         "'condition:<name>' nor '<outcome>@condition:<name>'"),
        # **An outcome named in a condition** (the PI's ruling R-C, 2026-12-21): never the kiosk's
        # two ends, and a condition some plan has.
        ("gain for a kiosk end in a condition",
         _with(plans={"p": PLAN}, tokens=_tokens(gain={"left@condition:near": 1})),
         "the tokens' gain names 'left@condition:near', and before '@condition:' is an outcome's "
         "value (such as 'fixation_break'), never animal_changed or left, on which no condition's "
         "tokens move"),
        ("loss for an outcome in no condition",
         _with(tokens=_tokens(loss={"fixation_break@condition:far": 1})),
         "the tokens' loss names condition 'far', which no plan of the task has"),
        ("gain for no condition", _with(tokens=_tokens(gain={"condition:far": 1})),
         "the tokens' gain names condition 'far', which no plan of the task has"),
        ("gains and loses one outcome", _with(tokens=_tokens(loss={"correct": 1})),
         "the tokens' gain and loss both name 'correct'; an outcome or a condition gains or "
         "loses, not both"),
        ("max balance zero", _with(tokens=_tokens(max_balance=0)),
         "the tokens' max_balance is 0, and it is a whole number, 1 or more"),
        ("max balance not whole", _with(tokens=_tokens(max_balance=6.5)),
         "the tokens' max_balance is 6.5, and it is a whole number, 1 or more"),
        ("debt not a bool", _with(tokens=_tokens(debt="no")),
         "the tokens' debt is 'no', and it is True (the balance may go below zero) or False"),
        ("debt warning zero", _with(tokens=_tokens(debt_warn_trials=0)),
         "the tokens' debt_warn_trials is 0, and it is a whole number, 1 or more"),
        ("triggers a list", _with(tokens=_tokens(triggers=[EveryN(6)])),
         "the tokens' triggers are [EveryN(n=6)], and they are a tuple of FullRow(), CashOut(), "
         "EveryN(n) and EndOfBlock(), one or more"),
        ("no trigger", _with(tokens=_tokens(triggers=())),
         "the tokens' triggers are (), and they are a tuple of FullRow(), CashOut(), EveryN(n) "
         "and EndOfBlock(), one or more"),
        ("a trigger that is none", _with(tokens=_tokens(triggers=(EveryN(6), "row"))),
         "the tokens' triggers hold 'row', which is no trigger: FullRow(), CashOut(), EveryN(n) "
         "or EndOfBlock()"),
        ("every zero trials", _with(tokens=_tokens(triggers=(EveryN(0),))),
         "the token trigger EveryN's n is 0, and it is a whole number, 1 or more"),
        ("every 2.0 trials", _with(tokens=_tokens(triggers=(EveryN(2.0),))),
         "the token trigger EveryN's n is 2.0, and it is a whole number, 1 or more"),
        ("a trigger twice", _with(tokens=_tokens(triggers=(EndOfBlock(), EveryN(6),
                                                           EndOfBlock()))),
         "the tokens' triggers name EndOfBlock twice; each trigger is declared once"),
        ("no exchange", _with(tokens=_tokens(exchange="reward_jackpot")),
         "the tokens' exchange is 'reward_jackpot', and it is a TokenExchange(size, per_token)"),
        ("an undeclared exchange size", _with(tokens=_tokens(
            exchange=TokenExchange("reward_huge", per_token=True))),
         "the tokens' exchange pays 'reward_huge', which is no size the reward declaration "
         "declares; declare it, or pay one of: 'reward_correct', 'reward_jackpot'"),
        ("per token not a bool", _with(tokens=_tokens(
            exchange=TokenExchange("reward_jackpot", per_token=1))),
         "the tokens' exchange's per_token is 1, and it is True (a size per token exchanged) or "
         "False (one size for the whole balance)"),
        ("no look", _with(tokens=_tokens(look=None)),
         "the tokens' look is None, and it is a TokenLook(shape, color, at, size_deg, "
         "spacing_deg)"),
        ("a star", _with(tokens=_tokens(look=dataclasses.replace(look, shape="star"))),
         "the tokens' look's shape is 'star', and it is 'disc' or 'square'"),
        ("a color by name", _with(tokens=_tokens(look=dataclasses.replace(look, color="red"))),
         "the tokens' look's color is 'red', and it is a color (Gray, xyY, ...)"),
        ("a place that is none", _with(tokens=_tokens(look=dataclasses.replace(look, at=5.0))),
         "the tokens' look's at is 5.0, and it is a position: Polar(eccentricity, direction) or "
         "(x, y), in degrees"),
        ("no size", _with(tokens=_tokens(look=dataclasses.replace(look, size_deg=0.0))),
         "the tokens' look's size_deg is 0.0, and it is a finite number of degrees above 0"),
        ("an endless spacing", _with(tokens=_tokens(
            look=dataclasses.replace(look, spacing_deg=float("inf")))),
         "the tokens' look's spacing_deg is inf, and it is a finite number of degrees above 0"),
        ("a token count not whole", _with(Token(1.5, "saccade")),
         "Token 'saccade' counts 1.5, and it is a whole number other than 0: +n gains n tokens, "
         "-n loses n"),
        ("a token counting nothing", _with(Token(0, "saccade")),
         "Token 'saccade' counts 0, and it is a whole number other than 0: +n gains n tokens, "
         "-n loses n"),
        ("a token named nothing", _with(Token(1, "")),
         "a Token is named '', and a Token's name is text, not empty, without ':' (its count is "
         "the default of the setting reward:tokens:action:<name>)"),
        ("a token named with a colon", _with(Token(1, "a:b")),
         "a Token is named 'a:b', and a Token's name is text, not empty, without ':' (its count "
         "is the default of the setting reward:tokens:action:<name>)"),
        ("one token name, two counts", _with(Token(1, "saccade"), Token(2, "saccade")),
         "two Tokens named 'saccade' count 1 and 2; one name is one setting "
         "(reward:tokens:action:saccade), so one default"),
        ("a token in a task with none", _with(Token(1, "saccade"), tokens=None),
         "the task's structures hold Token(1, 'saccade'), and the task declares no tokens; "
         "declare them (Task(tokens=Tokens(...))) or take the Token out"),
        ("an exchange in a task with none", _with(Exchange(), tokens=None),
         "the task's structures hold Exchange(), and the task declares no tokens; declare them "
         "(Task(tokens=Tokens(...))) or take the Exchange out"),
        ("an exchange with no cash-out", _with(Exchange()),
         "the task's structures hold Exchange(), the animal's cash-out, and its tokens declare no "
         "CashOut() trigger; declare it among the triggers, or take the Exchange out"),
    ]


#: Each case's label, so the cases are collected before the names they use exist.
LABELS = (
    "gain not whole", "gain zero", "loss a bool", "gain not a dict", "gain for no outcome",
    "gain for a kiosk end in a condition", "loss for an outcome in no condition",
    "gain for no condition", "gains and loses one outcome", "max balance zero",
    "max balance not whole", "debt not a bool", "debt warning zero", "triggers a list",
    "no trigger", "a trigger that is none", "every zero trials", "every 2.0 trials",
    "a trigger twice", "no exchange", "an undeclared exchange size", "per token not a bool",
    "no look", "a star", "a color by name", "a place that is none", "no size",
    "an endless spacing", "a token count not whole", "a token counting nothing",
    "a token named nothing", "a token named with a colon", "one token name, two counts",
    "a token in a task with none", "an exchange in a task with none",
    "an exchange with no cash-out",
)


@pytest.mark.parametrize("label", LABELS)
def test_each_malformed_token_declaration_is_refused(label):
    """The token design's §5 to §8: each fault refused in one sentence saying what to write. Checked
    on the Rust engine, so the Python loop's own refusal of the in-trial triggers says nothing."""
    from wl_xcon.task import Token

    cases = {case[0]: case[1:] for case in _malformed()}
    assert tuple(cases) == LABELS
    task, said = cases[label]
    # The well-formed declaration it varies loads, with a token on the saccade's edge.
    assert _found(_with(Token(1, "saccade")), engine=True) == []
    assert _found(_with(Token(1, "saccade"))) == []
    (refused,) = _found(task, engine=True)
    assert refused.blocking and refused.code == "bad-tokens"
    assert refused.detail == said


def test_a_well_formed_declaration_loads_with_conditions_debt_and_every_trigger():
    """A condition's gain (`condition:<name>`, the controller's ruling F16), debt, two tokens of one
    name and count, a loss by `Token(-n)`, a per-token exchange and the triggers paid at a
    boundary load on the Python loop with nothing found; and a task that is no `Tokens` is refused
    as it is built."""
    from wl_xcon.task import EndOfBlock, EveryN, Token, TokenExchange

    task = _with(Token(2, "saccade"), Token(2, "saccade"), plans={"p": PLAN}, tokens=_tokens(
        gain={"correct": 2, "condition:near": 1},
        loss={"fixation_break": 3, "no_response@condition:near": 1}, debt=True,
        triggers=(EveryN(3), EndOfBlock()),
        exchange=TokenExchange("reward_correct", per_token=True)))
    task = dataclasses.replace(task, structures={BASE.default: _edges(
        task.trial, "hold_fix", __import__("wl_xcon.task", fromlist=["Exited"]).Exited,
        Token(-1, "broke"))})
    assert [f for f in check_task(task, ALLOCATION) if f.blocking] == []
    with pytest.raises(ValueError, match="a task's tokens are a Tokens"):
        dataclasses.replace(BASE, tokens={"gain": {"correct": 1}})


def test_in_trial_triggers_are_refused_on_the_python_loop_naming_the_rust_engine():
    """The plan's Call 5: a full row and the animal's cash-out are paid inside a trial, which only
    the Rust engine can do (token §17); on the Python loop a task declaring either is refused at
    load naming it, and on the engine it loads. The triggers paid at a boundary load on both."""
    from wl_xcon.task import CashOut, EndOfBlock, EveryN, Exchange, FullRow

    for trigger, written in ((FullRow(), "FullRow()"), (CashOut(), "CashOut()")):
        task = _with(Exchange() if isinstance(trigger, CashOut) else Mark(4096),
                     tokens=_tokens(triggers=(EveryN(6), trigger)))
        (refused,) = _found(task)
        assert refused.blocking and refused.code == "needs-engine"
        assert refused.detail == ENGINE.format(trigger=written)
        assert _found(task, engine=True) == []
    both = _with(tokens=_tokens(triggers=(FullRow(), CashOut())))
    assert [f.detail for f in _found(both)] == [ENGINE.format(trigger="FullRow()"),
                                                ENGINE.format(trigger="CashOut()")]
    assert _found(_with(tokens=_tokens(triggers=(EveryN(6), EndOfBlock())))) == []


# --- the action, through the loop ------------------------------------------------------------------


def test_a_token_action_reaches_effects_with_its_frame():
    """Test the path: a task declaring tokens, checked as a session loads it, runs a whole simulated
    session of 400 trials, and every `Token` on an edge it takes reaches the session's effects on
    the frame the edge is taken -- the frame the world was asked about, the one before the state it
    enters begins -- in its place among the marks, at its setting's value where the values give
    one (`reward:tokens:action:<name>`) and its own count where they do not. A loop wired to no
    effects refuses a token rather than dropping it."""
    from wl_xcon.run import Recorded, Unwired, run_trial
    from wl_xcon.simulate import Subject, run_session
    from wl_xcon.task import Entered, Exited, Hold, SaccadeTo, Token

    task = _with(Token(1, "saccade"))
    trial = _edges(task.trial, "hold_fix", Exited, Token(-1, "broke"))
    task = dataclasses.replace(task, structures={BASE.default: trial})
    assert [f for f in check_task(task, ALLOCATION) if f.blocking] == []

    with pytest.raises(RuntimeError, match="a task commanded 2 tokens"):
        Unwired().token(2, 17)

    @dataclasses.dataclass
    class Timed(Subject):
        """The simulated animal, noting the frame it was last asked about and each state's
        first frame, each trial apart."""

        trials: list = dataclasses.field(default_factory=list)
        now: int = 0

        def new_trial(self) -> None:
            super().new_trial()
            self.trials.append({"began": [], "log": []})

        def signal(self, frame: int) -> str:
            self.now = frame
            return super().signal(frame)

        def began(self, state: str, frame: int) -> None:
            self.trials[-1]["began"].append((state, frame))
            return super().began(state, frame)

    class Effects(Recorded):
        def __init__(self, subject: Timed) -> None:
            super().__init__()
            self.subject = subject

        def mark(self, code: int) -> None:
            super().mark(code)
            self.subject.trials[-1]["log"].append(("mark", code))

        def reward(self, ref: str) -> None:
            super().reward(ref)
            self.subject.trials[-1]["log"].append(("reward", ref))

        def token(self, count: int, frame: int, name: str | None = None) -> None:
            super().token(count, frame, name)
            self.subject.trials[-1]["log"].append(("token", count, frame, self.subject.now))

    subject = Timed(seed=14, engagement=0.9, hazards={Entered: 6.0, Exited: 0.6,
                                                      SaccadeTo: 5.0, Hold: 0.0})
    effects = Effects(subject)
    run_session(task, subject, trials=400, frame_period=1 / 240,
                values={**{p.name: p.start for p in task.params},
                        "reward:tokens:action:saccade": 3}, effects=effects)

    gained = lost = 0
    for each in subject.trials:
        log, began = each["log"], dict(each["began"])
        tokens = [entry for entry in log if entry[0] == "token"]
        for entry in tokens:
            _, count, frame, asked = entry
            assert frame == asked, entry
            before = log[log.index(entry) - 1]
            if count == 3:
                gained += 1
                assert before == ("mark", 4098) and frame == began["verify"] - 1, (entry, each)
            else:
                lost += 1
                assert count == -1 and before == ("mark", 4101), (entry, each)
        assert len(tokens) == ("verify" in began) + (("mark", 4101) in log), each
    assert gained > 200 and lost > 30, (gained, lost)
    # `Recorded`'s own log keeps them in order too, a token with its frame.
    assert sum(1 for entry in effects.log if entry[0] == "token") == gained + lost
    # And on a trial alone with no values, a token pays its own count.
    one = Recorded()
    run_trial(Trial(start="a", states=[State("a", go=[On(After(0.01), Outcome.CORRECT,
                                                         do=[Token(2, "x")])])]),
              Subject(seed=1), frame_period=0.01, effects=one)
    assert one.log == [("token", 2, 1)]


# --- the kiosk's room count -----------------------------------------------------------------------


def test_most_paid_counts_an_exchange_as_its_dearest_entry(tmp_path, monkeypatch):
    """The controller's rulings F19 and F41: an `Exchange`, and a positive `Token`, which can fill
    a row on the engine, may pay the exchange in the trial, so the most a trial can pay counts each
    at the dearest exchange entry (`run.EXCHANGED`'s doses), and a `Token` that loses counts
    nothing. Through the kiosk: a lane whose task declares tokens carries them from its run's
    start, and its room count reads the exchange size's maximum in doses."""
    import _cage
    from test_kiosk_doses import _lanes, _opened
    from test_kiosk_lanes import _bounds as _lane_bounds
    from wl_xcon import kiosk
    from wl_xcon.run import EXCHANGED, payments
    from wl_xcon.task import Exchange, Token

    ends = Outcome.CORRECT
    paying = Trial(start="a", states=[
        State("a", go=[On(After(1.0), "b", do=[Token(1, "touch")]),
                       On(After(2.0), ends, do=[Token(-1, "miss"), Reward("reward_correct")])]),
        State("b", go=[On(After(1.0), ends, do=[Exchange(), Reward("reward_correct")]),
                       On(After(2.0), ends)]),
    ])
    start, taken = payments(paying)
    assert start == ()
    assert taken["a"] == (((EXCHANGED,), "b"), (("reward_correct",), ends))
    assert taken["b"] == (((EXCHANGED, "reward_correct"), ends), ((), ends))
    doses = {"reward_correct": 2, EXCHANGED: 5}
    # The token's row may fill (5), then the cash-out (5) and the reward (2).
    assert kiosk._most_paid(paying, doses) == 12
    assert kiosk._most_paid(paying, {"reward_correct": 2}) == 2
    alone = Trial(start="a", states=[State("a", go=[
        On(After(1.0), ends, do=[Token(-2, "miss")]), On(After(2.0), ends, do=[Exchange()])])])
    assert kiosk._most_paid(alone, doses) == 5

    # Through a lane: the fixture's touch task declaring tokens, exchanged for its jackpot.
    folder = tmp_path / "tasks"
    folder.mkdir()
    (folder / _cage.TASK).write_text(
        (_cage.FIXTURES / _cage.TASK).read_text(encoding="utf-8") + "\n\n"
        "from dataclasses import replace as _replace\n"
        "from wl_xcon.task import EveryN, Polar, Rewards, Size, TokenExchange, TokenLook, Tokens\n"
        "TASK = _replace(TASK, rewards=Rewards('animal', (Size('reward_correct'), "
        "Size('jackpot')), 'reward_correct'), tokens=Tokens(gain={'correct': 1}, loss={}, "
        "max_balance=6, debt=False, triggers=(EveryN(6),), exchange=TokenExchange('jackpot', "
        "False), look=TokenLook('disc', Gray(40.0), Polar(8.0, 90.0), 1.0, 1.5), "
        "debt_warn_trials=20))\n", encoding="utf-8")
    monkeypatch.setattr(_cage, "FIXTURES", folder)
    # The four token codes' stand-ins (`_token_codes`), beside the kiosk's touch.
    import test_kiosk_open
    monkeypatch.setattr(test_kiosk_open, "ALLOCATION", str(_token_codes.allocation_file(tmp_path)))
    cage, service = _opened(tmp_path / "cage")
    _lane_bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=3, unit="doses"), '
                               '"jackpot": Ceiling(value=4, maximum=5, unit="doses")')
    (a,) = _lanes(service, cage, "ab01")
    assert a.tokens is not None and a.tokens.exchange.size == "jackpot"
    # Its own trial holds neither, so it pays the most of a declared size: the jackpot's 4; and its
    # every-6 exchange is paid at the boundary in the trial's turn, the jackpot's maximum, 5 (the
    # plan's Task 16).
    assert service.kiosk._pays("ab01") == 4 + 5
    # Its trials are fixed for its run, so the count kept is let go when they are changed here.
    a.structures, a.pays = (paying,), None
    # The rule may pick the jackpot (4) for each `Reward`; each exchange is its maximum, 5, the
    # boundary's among them.
    assert service.kiosk._pays("ab01") == 5 + 5 + 4 + 5
