"""**Give, take and pay out tokens from the console, in a real browser** (the reward structure plan's
Task 17; the token economy design's §9, item T4, approved by the PI 2026-12-19: "give or take from
the console, recorded with who, shown on screen"; and his ruling of 2026-12-20 on paying out:
"paying early should be explicitly clicked by the experimenter, not done auto").

- **The path**: a signed-in member clicks *give 1* in the console page; `wlx serve` builds the
  command from the page's body; it crosses the wire to a real `wlx taskd` service session on the
  simulators, where it is applied at the next trial boundary and recorded with the member's name;
  and the page shows the new balance on the next frame.
- **The pay-out**: a run a person stopped early pays no end-of-block exchange; its tokens are held,
  the page offers *pay out held tokens*, and a click exchanges them, charged and recorded with who.
- **The polish rule** (the PI, 2026-11-20): the token controls, beside the balance, fit uncut and
  overlap nothing at 1024, 1280 and 1440 px, during a run, paused, between runs and awaiting the
  animal's return, a long refusal among them.

The rig, its fake wl.works and its stand-in dispatch are `test_page_browser`'s (`rig`); the stand-in
keeps what the page sent, and the test hands it, through the wire's encoding, to the session.
"""

from __future__ import annotations

import math

from _frames import frame
from test_hand_reward_page import _FLAWS, WIDTHS
from test_page_browser import _sign_in, rig  # noqa: F401 -- `rig`, a fixture
from test_start_block import JAKE, UNKNOWN, _jsonl, _plays, _start, _step, _xcon
from wl_xcon import link
from wl_xcon.link import Refused

GIVE = '#controls [data-cmd="tokens"][data-count="1"]'
TAKE = '#controls [data-cmd="tokens"][data-count="-1"]'
PAY = '#controls [data-cmd="pay_out"]'
#: A refusal as long as the rig says one, to wrap inside the bar.
LONG_WHY = ("a balance of 14 tokens has no exchange entry in the last trial's table, so nothing is "
            "paid out; nothing was spent, charged or given")


def _sent(rig, kind: type) -> list:
    return [seen for seen in rig.dispatch.seen if isinstance(seen, kind)]


def _handed(rig, service, kind: type) -> None:
    """What the page sent of `kind`, the newest, carried over the wire to the session's link."""
    (command,) = _sent(rig, kind)[-1:]
    service.link.queue(link._decode_command(link._encode_command(command)))


def _shown(page) -> str:
    return " ".join(page.inner_text("#controls").split())


def _controls(folders, kind: str) -> list[dict]:
    return [row for row in _jsonl(_xcon(folders) / "controls.jsonl") if row["kind"] == kind]


def _member(page_by: dict) -> bool:
    return isinstance(page_by, dict) and "Jake Westerberg" in str(page_by)


def test_a_hand_token_shows_on_screen(rig, tmp_path):
    """A member clicks *give 1* while trial 3 runs: the session applies it at the boundary after
    that trial, before trial 4, recorded as theirs, and the page's next frame shows the balance one
    above where the trial left it -- the bank's own number."""
    from test_hand_tokens import _bank_task, _opened

    folders = _bank_task(tmp_path, 8, most=20)
    service = _opened(folders)
    session = service.session
    page = rig.browser_page()
    _sign_in(page)
    seen = {}

    def at(index):
        rig.hub.offer(service.link.published[-1])
        if index == 2:
            rig.wait_for(lambda: page.query_selector(GIVE) is not None
                         and not page.is_disabled(GIVE))
            page.click(GIVE)
            rig.wait_for(lambda: _sent(rig, link.HandTokens))
            _handed(rig, service, link.HandTokens)
        if index == 4:
            seen["balance"] = session.bank.balance
            seen["said"] = None
            want = f"tokens {session.bank.balance}"
            rig.wait_for(lambda: want in _shown(page))
            seen["said"] = _shown(page)

    commands = {index: (lambda _session, index=index: at(index) or ()) for index in range(6)}
    _plays(service, ["right"] * 6, commands)
    _step(service, _start(acknowledged=(*UNKNOWN,)))

    (row,) = _controls(folders, "tokens")
    assert (row["count"], row["trial_number"]) == (1, 4) and _member(row["by"]), row
    lines = [line for line in _jsonl(_xcon(folders) / "trials.jsonl")]
    assert lines[3]["tokens"]["start"] == lines[2]["tokens"]["end"] + 1
    assert seen["balance"] == lines[3]["tokens"]["end"] and f"tokens {seen['balance']}" in seen["said"]
    sent = _sent(rig, link.HandTokens)
    assert [(command.count, command.by.name) for command in sent] == [(1, "Jake Westerberg")]


def test_a_pay_out_after_an_early_stop_is_clicked_recorded_and_charged(rig, tmp_path):
    """A person stops the run four trials into its block: nothing is exchanged, and the page shows
    the eight tokens held with *pay out held tokens*. A member's click exchanges them for one
    jackpot, 0.30 mL, charged once and recorded as theirs, and the next frame shows none held."""
    from test_hand_tokens import _exchange_task, _fluid, _opened

    folders = _exchange_task(tmp_path)
    service = _opened(folders)
    session = service.session
    _plays(service, ["right"] * 4)
    _step(service, _start(acknowledged=(*UNKNOWN,)))
    assert not _controls(folders, "exchange")
    before = session.welfare.commanded
    assert math.isclose(before, _fluid(folders), abs_tol=1e-9)

    rig.hub.offer(_step(service))
    page = rig.browser_page()
    _sign_in(page)
    rig.wait_for(lambda: "tokens held 8" in _shown(page))
    rig.wait_for(lambda: page.query_selector(PAY) is not None and not page.is_disabled(PAY))
    page.click(PAY)
    rig.wait_for(lambda: _sent(rig, link.PayOut))
    _handed(rig, service, link.PayOut)
    rig.hub.offer(_step(service))

    (row,) = _controls(folders, "payout")
    assert (row["spent"], row["kept"], row["size"]) == (8, 0, "jackpot") and _member(row["by"])
    assert math.isclose(session.welfare.commanded, before + 0.30, abs_tol=1e-9)
    rig.wait_for(lambda: "tokens held" not in _shown(page))
    assert page.query_selector(PAY) is None


def _frames():
    """The token controls in each place the bar shows them, a long refusal in the first."""
    from test_page_browser import _between_runs

    refused = (Refused("pay_out", JAKE, LONG_WHY),)
    return {
        "running": frame(tokens=link.TokenState(balance=-12, held=0, waiting=0, since_exchange=1,
                                                debt_trials=26), refusals=refused),
        "paying": frame(tokens=link.TokenState(balance=9, held=0, waiting=0, since_exchange=137)),
        "paused": frame(paused_at=1_700_000_030.0,
                        tokens=link.TokenState(balance=10, held=0, waiting=0),
                        hand_sizes=(link.HandSize("jackpot", 0.35, False),)),
        "between runs": _between_runs(tokens=link.TokenState(balance=None, held=14, waiting=-3),
                                      refusals=refused),
        "awaiting return": _between_runs(phase="awaiting_return",
                                         tokens=link.TokenState(balance=None, held=6, waiting=0)),
    }


#: What the bar says of tokens in each, in order.
SAID = {
    "running": ["tokens -12", "1 trial since exchange", "IN DEBT 26 TRIALS", "give 1", "take 1",
                "last refused:"],
    "paying": ["tokens 9", "137 trials since exchange", "give 1", "take 1", "pay out held tokens"],
    "paused": ["tokens 10", "give 1", "take 1", "pay out held tokens"],
    "between runs": ["tokens held 14", "pay out held tokens", "next run -3", "give 1", "take 1",
                     "last refused:"],
    "awaiting return": ["tokens held 6", "pay out held tokens"],
}


def test_the_controls_fit_uncut_at_1024_1280_1440(rig):
    """Each place's token controls say what they should, in order, and fit uncut, overlapping
    nothing in the bar and leaving neither it nor the window, at each width; *pay out held tokens*
    shows only with tokens to pay, and *give* and *take* never while the animal's return is
    awaited."""
    page = rig.browser_page()
    _sign_in(page)
    for place, shown in _frames().items():
        rig.hub.offer(shown)
        rig.wait_for(lambda: page.query_selector("#controls .hand-tokens") is not None
                     and SAID[place][0] in _shown(page))
        words = _shown(page)
        at = [words.find(said) for said in SAID[place]]
        assert all(found >= 0 for found in at) and at == sorted(at), (place, words)
        assert (page.query_selector(PAY) is not None) == ("pay out held tokens" in SAID[place])
        # **During a run, only while paused** (the PI's ruling R-B, 2026-12-21): greyed otherwise.
        if place in ("paying", "paused"):
            assert page.eval_on_selector(PAY, "b => b.disabled") == (place == "paying"), place
        assert (page.query_selector(GIVE) is not None) == (place != "awaiting return")
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 800})
            page.wait_for_timeout(100)  # housekeeping: a layout after the resize
            assert page.evaluate(_FLAWS) == [], (place, width)
