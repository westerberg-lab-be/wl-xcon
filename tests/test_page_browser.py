"""The rig's https page, driven in a real browser (b2b spec §8; closes XC-186).

The page's script was tested by reading its text, which let two of b3a-2's defects
through. These tests run it: a real browser (Chromium; `WLX_BROWSER=webkit` for WebKit) signs in against a fake wl.works served over https
(`_browser.FakeWlWorks`), and the rig is a real `_PageServer` with a real
`signin.Checker`; only the dispatch behind `/commands` is a stand-in.

Run with `WLX_REQUIRE_BROWSER=1` in CI, where a missing browser fails instead of skipping.
**No token is ever put in a failing assertion**: each check computes a bool first, because
pytest prints both operands of a failing `==`.
"""

from __future__ import annotations

import dataclasses
import json
import math
import re
import threading
import time
import xml.etree.ElementTree as ET
from types import SimpleNamespace
from datetime import date
from http.server import ThreadingHTTPServer

import pytest

from _browser import REQUIRED, FakeWlWorks, browser  # noqa: E402

try:
    import jwt  # noqa: F401
except ImportError:
    if REQUIRED:
        raise
    pytest.skip("PyJWT is not installed (the signin extra)", allow_module_level=True)

from _demo import ANSWERED_STATES, FIX, FIXATED_STATES, REST, Demo, shown_names, target  # noqa: E402
from _frames import ENDPOINT, frame, idle  # noqa: E402
from _issuer import Issuer  # noqa: E402
from _ports import endpoints as free_endpoints  # noqa: E402
from _rig import DIRECT, RIG, STEREOSCOPE  # noqa: E402
from _tls import client_context, material  # noqa: E402
from wl_xcon import demoscreen, pointer, serve, signin, viewport, warnlist, web  # noqa: E402
from wl_xcon import screen as screens  # noqa: E402
from wl_xcon.findings import SESSION_KINDS  # noqa: E402
from wl_xcon.link import (  # noqa: E402
    SCHEMA, BackBlock, CheckRun, ClearOwed, Decline, Drawn, Drum, ManualReward, NextBlock,
    OpenSession, Pause, Pooled, PoolRow, Preflight, PreflightItem, SetParameter, Shaping, StageRow,
    StaircaseRow, StartRun, Suggestion, Training, WarningRow,
)
from wl_xcon.photometry import SRGB, Gray  # noqa: E402
from wl_xcon.warnlist import HEAD_FREE  # noqa: E402
from wl_xcon.serve import (  # noqa: E402
    GazeRelease, GazeReport, Hub, Remote, Server, _PageServer, make_handler, tls_context,
)
from wl_xcon.task import EVERY_TASKS, Disc, Outcome, Stimulus, Trial  # noqa: E402

TOKEN = "t0ken-for-tests"
#: Housekeeping, not measurements: how long a wait may take before the test fails.
WAIT_S = 10.0
SIGNED_IN = "#member:has-text('Jake Westerberg (wl.works)')"
PAUSE = '[data-cmd="pause"]'
REWARD = '[data-cmd="reward"]'


class _Clock:
    def __call__(self) -> float:
        return 0.0


class _Dispatch:
    """What `Server.dispatch` would be. A `ManualReward` waits on `gate` when one is set.

    **A page's draft to check** (`link.Judge`, `POST /draft-check`; the setting drawings plan's
    Task 13) is no command: it is kept in `asked`, never in `seen`, so every test of what the page
    sends reads only its commands, and answered *asked* (`serve.ASKED`) -- after `judge_gate`, when
    one is set, as the rig holds a draft until its next boundary."""

    def __init__(self) -> None:
        self.seen: list = []
        #: Each `Judge` the page asked, with this host's monotonic clock when it came.
        self.asked: list = []
        self.asked_at: list = []
        self.judge_gate: threading.Event | None = None
        self.gate: threading.Event | None = None
        self.entered = threading.Event()
        #: A server fault after the command was handed over (XC-042): the backstop answers 500.
        self.raises = False
        #: The (status, body) the rig answers every command with, when set.
        self.answers: tuple[int, dict] | None = None
        #: Seconds the rig takes to answer, as it does until its next trial boundary.
        self.delay = 0.0

    def __call__(self, request):
        from wl_xcon.link import Judge

        if isinstance(request, Judge):
            self.asked.append(request)
            self.asked_at.append(time.monotonic())
            if self.judge_gate is not None:
                self.judge_gate.wait(timeout=20.0)  # bounded, as `gate`
            return serve.ASKED
        self.seen.append(request)
        if self.delay:
            time.sleep(self.delay)
        if isinstance(request, ManualReward) and self.gate is not None:
            self.entered.set()
            self.gate.wait(timeout=20.0)  # bounded: a failing test must not hang its teardown
        if self.raises:
            raise RuntimeError("a fault the server did not anticipate")
        if self.answers is not None:
            return self.answers
        return 200, {"status": "sent", "said": "sent: test"}


#: **A box acted on through a selector is opened in its tab's editor first** (`_Opening`; the
#: summary and editor design of 2026-11-19): the setting's summary line clicked, as a person does,
#: by the line's own `click()`, so no pointer press holds a frame the test is timing. The box the
#: selector's first match stands in; nothing where it is open already, stands in none, or is not
#: there yet (an action waits for it, as Playwright's would, up to `WAIT_S`). A pinned copy in
#: Runtime's editor is opened by its pinned line, as a person opens it (the build's Task 3).
_OPEN_ITS_BOX = """(selector) => {
  let node = null;
  try { node = document.querySelector(selector); } catch (e) { return "not css"; }
  if (!node) { return "none"; }
  const box = node.closest("#params > .editing > .box, #training-params > .editing > .box, " +
    "#pinned-editing > .box[data-pin]");
  if (!box || !box.hidden) { return "shown"; }
  const name = box.getAttribute("data-card") || box.getAttribute("data-pin");
  const line = Array.from(box.parentNode.parentNode.querySelectorAll(
    ":scope > .summary .line[data-open]")).find((one) => one.getAttribute("data-open") === name);
  if (!line) { return "no line"; }
  line.click();
  return box.hidden ? "still hidden" : "opened";
}"""


class _Opening:
    """**A Playwright page whose actions on a setting's box open it first** (the summary and
    editor design of 2026-11-19: every box stays as it was, in an editor that shows the one
    opened): a click, a fill, a key, a focus, a hover, a tick, a visibility read or a wait for a
    box to be shown, given a selector whose first match stands in a box of `#params`' or
    `#training-params`' editor, clicks that box's summary line first (`_OPEN_ITS_BOX`), so every test of a box's behavior reads as it did
    on the grid and goes through the line a person uses. Everything else is the page's own."""

    _ACTS = frozenset({"click", "dblclick", "fill", "press", "focus", "check", "uncheck", "hover",
                       "type", "select_option", "set_checked", "tap", "is_visible",
                       "wait_for_selector"})
    _WAITS = frozenset({"click", "dblclick", "fill", "press", "focus", "check", "uncheck", "hover",
                        "type", "select_option", "set_checked", "tap", "wait_for_selector"})

    def __init__(self, page) -> None:
        object.__setattr__(self, "_page", page)

    #: What a document going away under `_OPEN_ITS_BOX` says (WebKit's and Chromium's words): a
    #: page navigating -- a reload the test waits through, as XC-227's does -- has no box to open
    #: yet, so it is "none", and the wait goes on in the next document.
    _GONE = ("Execution context was destroyed", "Cannot find context with specified id",
             "Frame was detached", "Target closed")

    def _opening(self, selector: str) -> str:
        """`_OPEN_ITS_BOX` on `selector`, a navigation under it read as nothing there yet (the
        summary and editor build's Task 3: the WebKit sign-in reload flake's first cause, this
        poll's `evaluate` landing in a document the reload was tearing down)."""
        from playwright.sync_api import Error

        try:
            return self._page.evaluate(_OPEN_ITS_BOX, selector)
        except Error as error:
            if any(said in str(error) for said in self._GONE):
                return "none"
            raise

    def __setattr__(self, name, value) -> None:
        setattr(self._page, name, value)

    def __getattr__(self, name):
        attr = getattr(self._page, name)
        if name not in self._ACTS or not callable(attr):
            return attr

        def acting(selector, *args, **kwargs):
            if isinstance(selector, str) and kwargs.get("state", "visible") == "visible":
                waits = kwargs.get("timeout", WAIT_S * 1000) / 1000 if name in self._WAITS else 0
                end = time.monotonic() + waits
                while self._opening(selector) == "none" and time.monotonic() < end:
                    self._page.wait_for_timeout(50)
            return attr(selector, *args, **kwargs)

        return acting


class _Rig:
    def __init__(self, tmp_path, browser, *, keys: bool = True, gaze: bool = False) -> None:
        self._browser = browser
        self._contexts: list = []
        self._thread = None
        self.fake = None
        self.dispatch = _Dispatch()
        #: What `Server.steer` would be, for a demo's pointer (`gaze`: a console with the
        #: demo's gaze endpoint; demo mode's Task 9).
        self.steer = _Steer()
        self.hub = Hub(steady=_Clock(), endpoint=ENDPOINT, gaze=gaze)
        try:
            tls = material(tmp_path)
            self.context = client_context(tls["ca"])
            rig_port, fake_port = (int(item.rsplit(":", 1)[1]) for item in free_endpoints(2))
            self.port = rig_port
            self.page_url = f"https://127.0.0.1:{rig_port}/"
            self.origin = f"https://127.0.0.1:{rig_port}"
            self.issuer = Issuer(issuer=f"https://127.0.0.1:{fake_port}/api/auth")
            self.fake = FakeWlWorks(self.issuer, self.page_url, self.origin, tls, fake_port)
            self.fake.start()
            self.hub.offer(frame())
            rig_page = signin.parse_rig_page(f"rig-3={self.page_url}")
            self.checker = signin.Checker(
                page=rig_page, issuer=self.issuer.issuer, cache=tmp_path / "wl-works.json", fetch=self.issuer.fetch
            )
            if keys:
                self.checker.load()
            self.server = _PageServer(
                ("127.0.0.1", rig_port),
                make_handler(
                    self.hub, token=TOKEN, stale_after_s=30.0, dispatch=self.dispatch,
                    remote=Remote(rig_page, self.checker), steer=self.steer,
                ),
                tls_context(tls["cert"], tls["key"]),
            )
            self._thread = threading.Thread(
                target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
            )
            self._thread.start()
        except BaseException:
            self.close()
            raise

    def browser_page(self):
        """A Playwright page, in a context of its own, already at the rig's page."""
        context = self._browser.new_context(ignore_https_errors=True)
        self._contexts.append(context)
        page = _Opening(context.new_page())
        page.set_default_timeout(WAIT_S * 1000)
        page.goto(self.page_url)
        assert page.evaluate("window.isSecureContext"), "the page is not a secure context"
        return page

    def wait_for(self, predicate, seconds: float = WAIT_S) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(0.05)
        pytest.fail(f"timed out after {seconds:g} s waiting for {getattr(predicate, '__name__', 'a condition')}")

    def close(self) -> None:
        """Everything this rig opened, each step guarded so one failure leaves the rest."""
        for context in self._contexts:
            try:
                context.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            if self.dispatch.gate is not None:
                self.dispatch.gate.set()
            if self.dispatch.judge_gate is not None:
                self.dispatch.judge_gate.set()
            self.hub.close()
        finally:
            try:
                if self._thread is not None:
                    self.server.shutdown()
                    self.server.server_close()
                    self._thread.join(timeout=5)
            finally:
                if self.fake is not None:
                    self.fake.stop()


@pytest.fixture
def rig(tmp_path):
    with browser() as launched:
        made = _Rig(tmp_path, launched)  # closes what it opened itself if it fails
        try:
            yield made
        finally:
            made.close()


@pytest.fixture
def rig_without_keys(tmp_path):
    """A rig whose checker has not loaded: the page it serves first can offer no sign-in."""
    with browser() as launched:
        made = _Rig(tmp_path, launched, keys=False)
        try:
            yield made
        finally:
            made.close()


def _stored(page) -> dict | None:
    return page.evaluate("JSON.parse(window.sessionStorage.getItem('wlx-signin') || 'null')")


def _has_signin(page) -> bool:
    """Whether sessionStorage holds a sign-in. A bool, never the record: it holds tokens."""
    return page.evaluate("window.sessionStorage.getItem('wlx-signin') !== null")


def _sign_in(page) -> None:
    page.click("#signin")
    page.wait_for_selector(SIGNED_IN, timeout=WAIT_S * 1000)


def _post(rig, path: str, access: str):
    import http.client

    connection = http.client.HTTPSConnection("127.0.0.1", rig.port, timeout=5, context=rig.context)
    try:
        connection.putrequest("POST", path, skip_host=True)
        for name, value in {
            "Host": f"127.0.0.1:{rig.port}", "Origin": rig.origin,
            "Content-Type": "application/json", "Authorization": "Bearer " + access,
            "Content-Length": "2",
        }.items():
            connection.putheader(name, value)
        connection.endheaders(b"{}")
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _until(page, expression: str, seconds: float = WAIT_S) -> None:
    """Wait until `expression` is true in the page, asking it again every 50 ms (housekeeping).
    Not `wait_for_function`: its polling evaluates a string with `eval`, which the page's
    Content-Security-Policy refuses."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if page.evaluate(expression):
            return
        page.wait_for_timeout(50)  # lets Playwright answer the page's routed requests meanwhile
    pytest.fail(f"timed out after {seconds:g} s waiting for {expression}")


def _more(page, root: str = "#params") -> None:
    """**Open every box's *more* in `root`** as a person does, by its summary (the console
    interface rework's Task 5: *hand back*, a draw's live numbers and *change the range* sit in a
    box's *more*); the page keeps each open across the frames that replace the boxes."""
    names = page.eval_on_selector_all(
        f"{root} .box", "boxes => boxes.map((box) => box.getAttribute('data-card'))")
    for name in names:
        page.click(f'{root} .box[data-card="{name}"] > details.more > summary')
        page.wait_for_selector(f'{root} .box[data-card="{name}"] > details.more[open]',
                               state="attached")


def _pauses(rig) -> list:
    return [seen for seen in rig.dispatch.seen if isinstance(seen, Pause)]


def _rewards(rig) -> list:
    return [seen for seen in rig.dispatch.seen if isinstance(seen, ManualReward)]


def test_a_member_signs_in_and_a_pause_reaches_the_rig_as_theirs(rig):
    page = rig.browser_page()
    page.click("#signin")
    page.wait_for_selector(SIGNED_IN, timeout=10_000)
    no_code = "code=" not in page.url  # a bool: a failing assert would print the URL
    assert no_code
    page.click(PAUSE)
    rig.wait_for(lambda: rig.dispatch.seen)
    assert isinstance(rig.dispatch.seen[-1], Pause)
    assert rig.dispatch.seen[-1].by.name == "Jake Westerberg"


def test_a_member_clears_a_trial_and_switches_drumming_and_each_reaches_the_rig_as_theirs(rig):
    """Engine build C2a: *clear one* and *clear the rest* on a condition of the Still-needed pane
    send that condition, a drumming switch its scope, and a training switch its setting, each as
    the signed-in member's (the PI, 2026-10-11 and 2026-10-18; the rest, the science review's D5).
    *Clear* is offered while its training aid is on."""
    rig.hub.offer(frame(clearing=True))
    page = rig.browser_page()
    page.click("#signin")
    page.wait_for_selector(SIGNED_IN, timeout=10_000)

    page.click('[data-cmd="clear"][data-condition="ecc 10"]:not([data-rest])')
    rig.wait_for(lambda: rig.dispatch.seen)
    page.click('[data-cmd="clear"][data-condition="ecc 10"][data-rest]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    page.click('[data-cmd="drum"][data-scope="run"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 3)
    page.click('[data-cmd="training"][data-setting="first_answers"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 4)

    one, rest, drummed, setting = rig.dispatch.seen
    member = "Jake Westerberg"
    assert (type(one), one.condition, one.rest, one.by.name) == (ClearOwed, "ecc 10", False, member)
    assert (type(rest), rest.condition, rest.rest, rest.by.name) == (
        ClearOwed, "ecc 10", True, member)
    assert (type(drummed), drummed.scope, drummed.by.name) == (Drum, "run", member)
    assert (type(setting), setting.setting, setting.on, setting.by.name) == (
        Training, "first_answers", True, member)


def test_a_double_click_on_clear_one_clears_one_trial_and_a_training_switch_goes_off_as_well(rig):
    """Important 1 of Task 9's fix round: a double click, or two quick clicks, on *clear one* sent
    two commands; the page holds a second clear of the same button as it does a reward's. And the
    switch goes *off* as well as on."""
    rig.hub.offer(frame(clearing=True))
    page = rig.browser_page()
    page.click("#signin")
    page.wait_for_selector(SIGNED_IN, timeout=10_000)
    one = '[data-cmd="clear"][data-condition="ecc 10"]:not([data-rest])'

    page.dblclick(one)
    rig.wait_for(lambda: rig.dispatch.seen)
    page.click(one)  # a quick second click, as the button stays until the next trial boundary
    time.sleep(0.5)  # housekeeping: room for a wrong second send to arrive
    assert [type(seen) for seen in rig.dispatch.seen] == [ClearOwed]

    page.click('[data-cmd="training"][data-setting="clear"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    off = rig.dispatch.seen[1]
    assert (type(off), off.setting, off.on) == (Training, "clear", False)


def test_a_state_that_was_not_started_here_is_refused(rig):
    page = rig.browser_page()
    # A sign-in this tab did start, with a state of its own; the return carries another.
    page.evaluate(
        "window.sessionStorage.setItem('wlx-signin-pkce', JSON.stringify({verifier: 'v', state: 'real'}))"
    )
    page.goto(rig.page_url + "?code=X&state=forged")
    page.wait_for_selector("#sent:has-text('this sign-in was not started from this page')")
    assert rig.fake.attempts == 0  # the page never even asked wl.works
    assert rig.fake.exchanges == 0
    assert page.inner_text("#member") == ""
    assert not _has_signin(page)


def test_a_short_token_is_renewed_before_a_command(rig):
    # Housekeeping, from web.py's `FRESH_FOR_MS` (60 s) and `scheduleRenew` (half of what
    # is left, when under `RENEW_BEFORE_MS`): 64 s at sign-in, 6 s waited, so about 58 s
    # are left -- inside the 60 s a command renews for -- while the tab's own timer, at
    # about 32 s, is far off. Only the command's `fresh()` can renew here.
    rig.fake.expires_in = 64
    page = rig.browser_page()
    _sign_in(page)
    time.sleep(6)
    assert rig.fake.renewals == 0
    page.click(PAUSE)
    rig.wait_for(lambda: _pauses(rig))
    assert rig.fake.renewals == 1
    assert page.inner_text("#member") == "Jake Westerberg (wl.works)"


def test_a_refused_renewal_signs_the_page_out_with_wl_works_sentence(rig):
    rig.fake.expires_in = 4
    page = rig.browser_page()
    _sign_in(page)
    rig.fake.refuse_renewal = True
    page.wait_for_selector("#sent:has-text('24 hours old')")
    assert page.is_disabled(PAUSE)
    assert page.inner_text("#member") == ""
    assert not _has_signin(page)


def test_sign_out_makes_the_rig_refuse_the_old_token(rig):
    page = rig.browser_page()
    _sign_in(page)
    access = _stored(page)["access"]
    page.click("#signout")
    # wl.works stays signed in, and the next sign-in goes straight through as the same member
    # (spec §2): the sentence says so, for a shared browser (the final review, M6).
    assert page.inner_text("#sent") == (
        "signed out at this rig; wl.works is still signed in as Jake Westerberg, so anyone "
        "else using this browser must sign out of wl.works there first"
    )
    seen: list = []

    def refused() -> bool:
        seen[:] = [_post(rig, "/whoami", access)]
        return seen[0][0] == 401

    rig.wait_for(refused)
    assert seen[0][1]["reason"] == "signed_out"
    assert page.is_disabled(PAUSE)


def test_a_reward_refused_for_its_token_is_not_sent_again(rig):
    rig.hub.offer(frame(paused_at=1_700_000_030.0))
    page = rig.browser_page()
    _sign_in(page)
    rig.wait_for(lambda: not page.is_disabled(REWARD))
    rig.checker.sign_out("Bearer " + _stored(page)["access"])
    page.click(REWARD)
    page.wait_for_selector("#sent:has-text('signed out here')")
    time.sleep(2)  # housekeeping: long enough for a wrong second send to arrive
    assert len(_rewards(rig)) == 0  # a count: a failing assert would print the actor's token id
    assert page.inner_text("#member") == ""


def test_neither_the_code_nor_the_token_reaches_the_page_server_log(rig, capfd):
    page = rig.browser_page()
    _sign_in(page)
    access = _stored(page)["access"]
    refresh = _stored(page)["refresh"]
    page.click(PAUSE)
    rig.wait_for(lambda: _pauses(rig))
    logged = capfd.readouterr().err
    assert rig.fake.codes
    leaked = sum(1 for secret in (*rig.fake.codes, access, refresh) if secret in logged)
    assert leaked == 0  # a count: never the values


#: Counts, in the page, the renewals it asks wl.works for and the clicks it has handled. A
#: listener on `window` runs after the page's own on `document`, so a count of clicks there
#: means the page's handler for that click has finished.
_COUNTS = """
window.__renewals = 0;
window.__clicks = 0;
(function () {
  var real = window.fetch;
  window.fetch = function (url, init) {
    if (init && typeof init.body === "string" && init.body.indexOf("grant_type=refresh_token") >= 0) {
      window.__renewals += 1;
    }
    return real.apply(this, arguments);
  };
})();
window.addEventListener("click", function () { window.__clicks += 1; });
"""


def test_overlapping_renewal_triggers_present_one_renewal_token(rig):
    rig.fake.expires_in = 4  # housekeeping: a renewal is due as soon as the page is signed in
    rig.fake.renewal_gate = threading.Event()  # wl.works holds the first renewal until released
    page = rig.browser_page()
    page.add_init_script(_COUNTS)
    _sign_in(page)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    rig.wait_for(lambda: rig.fake.renewals >= 1)  # the first renewal is at wl.works, held
    page.click(PAUSE)  # under a minute left: the click's `fresh()` renews first
    _until(page, "window.__clicks >= 1")  # the click's handler has run
    asked = page.evaluate("window.__renewals")
    assert asked == 1  # the click joined the renewal in flight and asked for none of its own
    rig.fake.renewal_gate.set()
    rig.wait_for(lambda: _pauses(rig))
    assert rig.fake.renewals == 1
    assert len(rig.fake.presented) == 1  # a count: never the renewal token itself
    assert page.inner_text("#member") == "Jake Westerberg (wl.works)"
    assert _has_signin(page)


#: The page's own sentence once the token has lapsed with wl.works out of reach (the final
#: review, I1).
UNREACHED = "wl.works could not be reached to renew this sign-in; the rig PC's page keeps every control"
#: Counts, in the page, every command it sends to the rig.
_COMMANDS = """
window.__commands = 0;
(function () {
  var real = window.fetch;
  window.fetch = function (url) {
    if (String(url).indexOf("/commands") >= 0) { window.__commands += 1; }
    return real.apply(this, arguments);
  };
})();
"""

#: Counts, in the page, every sign-out it sends to the rig.
_SIGNOUTS = """
window.__signouts = 0;
(function () {
  var real = window.fetch;
  window.fetch = function (url) {
    if (String(url).indexOf("/signout") >= 0) { window.__signouts += 1; }
    return real.apply(this, arguments);
  };
})();
"""


def _signed_out_by_the_page(page) -> bool:
    return (
        page.evaluate("document.body.getAttribute('data-signed-in')") == "0"
        and page.inner_text("#member") == ""
        and page.is_visible("#signin")
        and not _has_signin(page)
    )


def test_an_outage_past_the_tokens_end_signs_the_page_out_on_its_own_and_a_press_sends_nothing(rig, monkeypatch):
    # Spec §7, row 1: the sign-in works until its hour ends, then the page signs out with the
    # reason. None of the rig's minute of leeway, so a lapsed token would be refused there too.
    monkeypatch.setattr(signin, "LEEWAY_S", 0)
    rig.fake.expires_in = 8  # housekeeping: renewed at half of it, tried again at its end
    page = rig.browser_page()
    page.add_init_script(_SIGNOUTS)
    _sign_in(page)
    rig.fake.stop()  # wl.works goes down, and stays down
    # The renewal fails with time left: the sign-in stands, and the page will try again.
    page.wait_for_selector("#sent:has-text('trying again until it lapses')")
    assert page.evaluate("document.body.getAttribute('data-signed-in')") == "1"
    assert _has_signin(page)
    # At the token's end, with no press, the page signs itself out and says why.
    _until(page, "document.body.getAttribute('data-signed-in') === '0'", rig.fake.expires_in + WAIT_S)
    assert _signed_out_by_the_page(page)
    assert page.inner_text("#sent") == "signed out: " + UNREACHED
    signouts = page.evaluate("window.__signouts")  # a lapsed token is never sent to /signout
    assert signouts == 0
    # A press then sends nothing, and the reason stays on the page.
    page.evaluate(_COMMANDS)
    page.click(PAUSE, force=True)  # a click on the greyed button
    page.keyboard.press("p")
    sent = page.evaluate("window.__commands")  # after both presses' handlers have run
    assert sent == 0
    assert len(_pauses(rig)) == 0
    assert page.inner_text("#sent") == "signed out: " + UNREACHED


def test_a_press_after_the_tokens_end_with_wl_works_out_of_reach_says_why_and_sends_nothing(rig):
    # A tab whose timers have not run (a background tab's are held back) is pressed after its
    # token's end: the press finds the lapse itself, and says so instead of "sign in".
    page = rig.browser_page()
    page.clock.install()  # the page's clock is the test's from here, the sign-in's return included
    _sign_in(page)
    rig.fake.stop()  # wl.works goes down
    now = page.evaluate("Date.now()") / 1000
    page.clock.pause_at(now + 1)  # no timer fires after this
    page.clock.set_system_time(now + rig.fake.expires_in + 60)  # past the hour, by the page's clock
    assert page.evaluate("document.body.getAttribute('data-signed-in')") == "1"
    page.evaluate(_COMMANDS)
    page.click(PAUSE)
    page.wait_for_selector("#sent:has-text('not sent:')")
    assert page.inner_text("#sent") == "not sent: " + UNREACHED
    sent = page.evaluate("window.__commands")
    assert sent == 0
    assert len(_pauses(rig)) == 0
    assert _signed_out_by_the_page(page)


def test_a_press_while_the_rig_confirms_a_renewal_waits_for_it_and_is_sent(rig, monkeypatch):
    # Between a renewal's new pair and /whoami's answer the sign-in has no name yet (`keep`),
    # while the controls stay live. A press then was refused with "sign in with wl.works";
    # found when the test below failed on a slow run of the suite. The rig holds its checks
    # here, so the press lands in that window every time.
    checks = threading.Event()
    checks.set()
    real = signin.Checker.check

    def held(self, authorization):
        checks.wait(timeout=20.0)  # bounded: a failing test must not hang its teardown
        return real(self, authorization)

    monkeypatch.setattr(signin.Checker, "check", held)
    rig.fake.expires_in = 4  # housekeeping: a renewal is due as soon as the page is signed in
    page = rig.browser_page()
    page.add_init_script(_COUNTS)
    _sign_in(page)
    page.evaluate("window.__first = JSON.parse(window.sessionStorage.getItem('wlx-signin')).access; 0")
    page.evaluate(_COMMANDS)
    checks.clear()  # the rig holds every check from here
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    # wl.works has renewed, and the rig has not yet confirmed the new token. A bool: never a token.
    _until(page, "JSON.parse(window.sessionStorage.getItem('wlx-signin')).access !== window.__first")
    page.click(PAUSE)
    _until(page, "window.__clicks >= 1")  # the click's handler has run
    told = page.inner_text("#sent")
    assert not told.startswith("not sent")  # the press waits for the renewal, refused by nothing
    # ...and sends nothing until the rig has confirmed the new token: the rig's held check
    # would hold a command too, so the page's own count is what tells the two apart.
    sent = page.evaluate("window.__commands")
    assert sent == 0
    checks.set()

    def paused() -> bool:
        return bool(_pauses(rig))

    rig.wait_for(paused)
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"
    page.wait_for_selector("#sent:has-text('sent: test')")


def test_an_outage_shorter_than_the_token_leaves_the_sign_in_standing(rig, monkeypatch):
    monkeypatch.setattr(signin, "LEEWAY_S", 0)
    rig.fake.expires_in = 8  # housekeeping: renewed at half of it, tried again at its end
    page = rig.browser_page()
    _sign_in(page)
    page.evaluate("window.__first = JSON.parse(window.sessionStorage.getItem('wlx-signin')).access; 0")
    page.route("**/oauth2/token", lambda route: route.abort())  # wl.works out of reach
    page.wait_for_selector("#sent:has-text('trying again until it lapses')")
    page.unroute("**/oauth2/token")  # and back, before the token's end
    renewed = (
        "(function () { var held = JSON.parse(window.sessionStorage.getItem('wlx-signin') || 'null');"
        " return !!held && held.access !== window.__first && document.body.getAttribute('data-signed-in') === '1'"
        " && !document.querySelector('" + PAUSE + "').disabled; })()"
    )
    _until(page, renewed, rig.fake.expires_in + WAIT_S)  # a bool from the page: never the token
    assert rig.fake.renewals == 1  # the retry, on its own: the aborted one never reached wl.works
    assert page.inner_text("#member") == "Jake Westerberg (wl.works)"
    page.click(PAUSE)
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"


def test_a_held_reward_stays_held_while_frames_arrive(rig):
    rig.hub.offer(frame(paused_at=1_700_000_030.0))
    rig.dispatch.gate = threading.Event()
    page = rig.browser_page()
    _sign_in(page)
    rig.wait_for(lambda: not page.is_disabled(REWARD))
    page.click(REWARD)
    rig.wait_for(rig.dispatch.entered.is_set)
    # A fragment swap runs `applySignIn` over every sign-in control, the held reward's
    # included: count the swaps the page makes, and offer frames that change something.
    page.evaluate(
        "window.__swaps = 0; new MutationObserver(function (m) { window.__swaps += m.length; })"
        ".observe(document.body, { childList: true, subtree: true, characterData: true })"
    )
    for number in range(3):
        before = page.evaluate("window.__swaps")
        rig.hub.offer(frame(paused_at=1_700_000_030.0, trial_index=41 + number, in_session_seconds=4400.0 + 60 * number))
        rig.wait_for(lambda: page.evaluate("window.__swaps") > before)
        assert page.is_disabled(REWARD)
    assert page.is_disabled(REWARD)
    page.evaluate(f"document.querySelector('{REWARD}').click()")
    page.click(REWARD, force=True)  # a forced click on the held button
    time.sleep(0.5)  # housekeeping: room for a wrong second send to arrive
    assert len(_rewards(rig)) == 1
    rig.dispatch.gate.set()
    rig.wait_for(lambda: page.inner_text("#sent") == "sent: test")
    assert len(_rewards(rig)) == 1


def test_a_reload_with_a_lapsed_token_renews_and_stays_signed_in(rig, monkeypatch):
    # The rig allows a minute past a token's end (`signin.LEEWAY_S`); none here, so a few
    # seconds is a lapse. The page is told the token lasts an hour, as a page whose
    # token ran out sooner than said would be: it asks the rig, which says `expired`.
    monkeypatch.setattr(signin, "LEEWAY_S", 0)
    rig.fake.expires_in = 5  # housekeeping: long enough to outlive the sign-in's own /whoami
    rig.fake.told_expires_in = 3600
    page = rig.browser_page()
    _sign_in(page)
    time.sleep(6)  # housekeeping: past the token's own end
    page.reload()
    page.wait_for_selector(SIGNED_IN)  # the stored name shows before anything is asked
    rig.wait_for(lambda: rig.fake.renewals >= 1)  # the lock is taken first, so not at once
    page.click(PAUSE)
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"


def test_a_sign_out_during_a_renewal_stands(rig):
    rig.fake.expires_in = 4
    rig.fake.renewal_gate = threading.Event()
    page = rig.browser_page()
    _sign_in(page)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    rig.wait_for(lambda: rig.fake.renewals >= 1)
    page.click("#signout")
    rig.fake.renewal_gate.set()
    rig.wait_for(lambda: rig.fake.replied >= 1)  # wl.works has answered, late
    page.evaluate("new Promise(function (done) { setTimeout(done, 250); })")  # housekeeping: the page reads it

    def signed_out() -> bool:
        return page.inner_text("#member") == "" and page.is_disabled(PAUSE) and not _has_signin(page)

    assert signed_out()
    time.sleep(1.5)  # housekeeping: nothing may bring the sign-in back later either
    assert signed_out()


def test_a_reload_with_little_time_left_renews_before_asking_the_rig(rig, monkeypatch):
    asked: list = []
    real = signin.Checker.check

    def recording(self, authorization):
        asked.append(authorization)
        return real(self, authorization)

    monkeypatch.setattr(signin.Checker, "check", recording)
    rig.fake.expires_in = 40  # housekeeping: under the 60 s `FRESH_FOR_MS`, over the sign-in's own needs
    page = rig.browser_page()
    _sign_in(page)
    old = "Bearer " + _stored(page)["access"]
    before = len(asked)
    page.reload()
    page.wait_for_selector(SIGNED_IN)
    rig.wait_for(lambda: rig.fake.renewals >= 1)
    rig.wait_for(lambda: len(asked) > before)
    after_reload = asked[before:]
    old_was_sent = any(sent == old for sent in after_reload)  # a bool: never the token
    assert not old_was_sent
    assert len(after_reload) >= 1  # the renewed token was checked


# --- b2b-ready §4.1-§4.4 ----------------------------------------------------------------

#: The page's sentences (b2b-ready §4), as `web._SCRIPT` holds them.
UNCONFIRMED = "this rig has not confirmed the sign-in; trying again"
BUSY = "wl.works could not renew this sign-in just now; trying again until it lapses"


def test_a_renewal_that_hangs_signs_the_page_out_at_the_lapse_and_a_waiting_press_sends_nothing(rig, monkeypatch):
    # XC-229: wl.works takes the renewal and does not answer until the test lets it.
    monkeypatch.setattr(signin, "LEEWAY_S", 0)
    rig.fake.expires_in = 6  # housekeeping: renewed at half of it, so held from about 3 s
    rig.fake.renewal_gate = threading.Event()
    page = rig.browser_page()
    page.add_init_script(_SIGNOUTS)
    _sign_in(page)
    rig.wait_for(lambda: rig.fake.renewals >= 1)  # the renewal is at wl.works, held
    page.evaluate(_COMMANDS)
    page.click(PAUSE)  # under a minute left: the press joins the renewal and waits
    _until(page, "document.body.getAttribute('data-signed-in') === '0'", rig.fake.expires_in + WAIT_S)
    assert _signed_out_by_the_page(page)
    page.wait_for_selector("#sent:has-text('not sent:')")
    assert page.inner_text("#sent") == "not sent: " + UNREACHED
    sent = page.evaluate("window.__commands")
    assert sent == 0
    assert len(_pauses(rig)) == 0
    signouts = page.evaluate("window.__signouts")
    assert signouts == 0
    rig.fake.renewal_gate.set()  # wl.works answers, late
    rig.wait_for(lambda: rig.fake.replied >= 1)
    page.wait_for_timeout(500)  # housekeeping: the page reads the late answer
    assert _signed_out_by_the_page(page)  # dropped: the sign-in stays ended


def test_a_server_error_or_a_body_that_is_not_json_keeps_the_sign_in_and_is_tried_again(rig, monkeypatch):
    # XC-230: only wl.works' own refusal, 400 or 401 with an OAuth error, ends a sign-in.
    monkeypatch.setattr(web, "SIGNIN_RETRY_MS", 500)  # housekeeping: try again soon
    rig.fake.expires_in = 120  # housekeeping: under five minutes, so a wake-up renews
    page = rig.browser_page()
    _sign_in(page)
    page.evaluate("window.__first = JSON.parse(window.sessionStorage.getItem('wlx-signin')).access; 0")
    cors = {"Access-Control-Allow-Origin": rig.origin}
    answers = [
        {"status": 503, "headers": {**cors, "Content-Type": "application/json"},
         "body": '{"error": "temporarily_unavailable"}'},
        {"status": 502, "headers": {**cors, "Content-Type": "text/html"}, "body": "<html>bad gateway</html>"},
        # A 400 without an OAuth `error` is no answer either: only wl.works' own refusal ends it.
        {"status": 400, "headers": {**cors, "Content-Type": "text/html"}, "body": "<html>bad request</html>"},
    ]

    def answer(route) -> None:
        if answers:
            route.fulfill(**answers.pop(0))
        else:
            route.continue_()

    page.route("**/oauth2/token", answer)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_selector("#sent:has-text('could not renew this sign-in just now')")
    assert page.inner_text("#sent") == BUSY
    assert page.evaluate("document.body.getAttribute('data-signed-in')") == "1"
    assert _has_signin(page)
    renewed = (
        "(function () { var held = JSON.parse(window.sessionStorage.getItem('wlx-signin') || 'null');"
        " return !!held && held.access !== window.__first && document.body.getAttribute('data-signed-in') === '1'"
        " && !document.querySelector('" + PAUSE + "').disabled; })()"
    )
    _until(page, renewed)  # a bool from the page: never the token
    assert not answers  # all three were answered before wl.works renewed
    assert rig.fake.renewals == 1  # only the last try reached wl.works
    page.click(PAUSE)
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"


def test_a_renewal_the_rig_cannot_confirm_greys_the_controls_and_a_waiting_press_says_so(rig, monkeypatch):
    # XC-231: wl.works renews, and /whoami cannot reach the rig. Ruling 1: one sentence for
    # every confirmation the rig cannot give.
    monkeypatch.setattr(web, "SIGNIN_RETRY_MS", 500)  # housekeeping: ask the rig again soon
    rig.fake.expires_in = 50  # housekeeping: under a minute, so a press renews first
    rig.fake.renewal_gate = threading.Event()
    page = rig.browser_page()
    page.add_init_script(_COUNTS)
    _sign_in(page)
    page.route("**/whoami", lambda route: route.abort())  # the rig, out of the page's reach
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    rig.wait_for(lambda: rig.fake.renewals >= 1)  # held at wl.works
    page.evaluate(_COMMANDS)
    page.click(PAUSE)  # joins the renewal
    _until(page, "window.__clicks >= 1")
    rig.fake.renewal_gate.set()
    page.wait_for_selector("#sent:has-text('not sent:')")
    assert page.inner_text("#sent") == "not sent: " + UNCONFIRMED
    assert page.inner_text("#member") == "Jake Westerberg (wl.works)"  # still signed in
    assert page.is_disabled(PAUSE)
    sent = page.evaluate("window.__commands")
    assert sent == 0
    assert len(_pauses(rig)) == 0
    page.unroute("**/whoami")  # the rig is back: the next try confirms
    rig.wait_for(lambda: not page.is_disabled(PAUSE))
    page.wait_for_timeout(1100)  # housekeeping: past the page's `TOGGLE_HOLD_MS` since the first click
    page.click(PAUSE)
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"


def test_the_rigs_expired_with_wl_works_out_of_reach_signs_out_and_never_says_renewed(rig, monkeypatch):
    # XC-231 (b2b-ready §4.4): the rig's word on expiry wins over the page's count.
    monkeypatch.setattr(signin, "LEEWAY_S", 0)
    rig.fake.expires_in = 5
    rig.fake.told_expires_in = 3600  # the page counts an hour; the rig, five seconds
    page = rig.browser_page()
    _sign_in(page)
    time.sleep(6)  # housekeeping: past the token's own end at the rig
    page.route("**/oauth2/token", lambda route: route.abort())  # wl.works out of reach
    page.evaluate(_COMMANDS)
    page.click(PAUSE)
    _until(page, "document.body.getAttribute('data-signed-in') === '0'")
    assert _signed_out_by_the_page(page)
    assert page.inner_text("#sent") == "signed out: " + UNREACHED
    assert len(_pauses(rig)) == 0
    sent = page.evaluate("window.__commands")
    assert sent == 1  # the one the rig refused as expired, never sent again


def test_a_press_while_the_rig_cannot_check_sign_ins_keeps_the_sign_in(rig, monkeypatch):
    # Review Focus 1: the seconds after `wlx serve` restarts, before its keys thread has
    # loaded (b2b-ready §3.2). Refused with that sentence; the sign-in stays.
    page = rig.browser_page()
    _sign_in(page)
    real = signin.Checker.check
    once: list = []

    def no_keys_once(self, authorization):
        if not once:
            once.append(1)
            raise signin.Refused("no_keys", signin.NO_KEYS)
        return real(self, authorization)

    monkeypatch.setattr(signin.Checker, "check", no_keys_once)
    page.click(PAUSE)
    page.wait_for_selector("#sent:has-text('has not reached wl.works')")
    assert page.inner_text("#member") == "Jake Westerberg (wl.works)" and _has_signin(page)
    assert len(_pauses(rig)) == 0
    page.wait_for_timeout(1100)  # housekeeping: past the page's `TOGGLE_HOLD_MS`
    page.click(PAUSE)
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"


def test_the_rigs_expired_while_a_renewal_is_held_makes_a_later_press_wait_for_it(rig, monkeypatch):
    # Review fix 1: `expired` acts on the token the rig refused, so a renewal already held at
    # wl.works is joined by the next press, never sent past with the refused token.
    monkeypatch.setattr(signin, "LEEWAY_S", 0)
    rig.fake.expires_in = 5
    rig.fake.told_expires_in = 120  # the page counts two minutes; the rig, five seconds
    page = rig.browser_page()
    _sign_in(page)
    time.sleep(6)  # housekeeping: past the token's own end at the rig
    rig.fake.renewal_gate = threading.Event()
    page.add_init_script(_COUNTS)
    page.evaluate(_COUNTS)
    page.evaluate(_COMMANDS)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # under five minutes by its count
    rig.wait_for(lambda: rig.fake.renewals >= 1)  # held at wl.works
    page.click(PAUSE)  # the page counts two minutes: sent, and the rig refuses it as expired
    page.wait_for_selector("#sent:has-text('expired')")
    page.wait_for_timeout(1100)  # housekeeping: past the page's `TOGGLE_HOLD_MS`
    page.click(PAUSE)
    _until(page, "window.__clicks >= 2")
    sent = page.evaluate("window.__commands")
    assert sent == 1  # the second press joined the held renewal and sent nothing
    assert len(_pauses(rig)) == 0
    rig.fake.renewal_gate.set()
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"
    sent = page.evaluate("window.__commands")
    assert sent == 2


# --- b2b-ready §4.5-§4.6 ----------------------------------------------------------------

DUPLICATE = "this sign-in is in use in another tab; use that tab, or sign in again here"


def test_a_duplicated_tab_forgets_its_copy_and_the_first_tab_keeps_working(rig):
    # XC-224: a duplicated tab copies sessionStorage, and with it the renewal token.
    first = rig.browser_page()
    _sign_in(first)
    copied = first.evaluate("window.sessionStorage.getItem('wlx-signin')")  # never asserted on
    second = _Opening(first.context.new_page())  # a tab of the same browser
    second.set_default_timeout(WAIT_S * 1000)
    second.add_init_script(f"window.sessionStorage.setItem('wlx-signin', {json.dumps(copied)});")
    second.add_init_script(_SIGNOUTS)
    second.goto(rig.page_url)
    second.wait_for_selector("#sent:has-text('in use in another tab')")
    assert second.inner_text("#sent") == "signed out: " + DUPLICATE
    assert second.evaluate("document.body.getAttribute('data-signed-in')") == "0"
    signouts = second.evaluate("window.__signouts")  # a copy is never signed out: it would
    assert signouts == 0                             # end the first tab's sign-in too
    first.click(PAUSE)  # the first tab still acts
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"
    # Review Focus 4: the second tab signs in on its own, and both act.
    second.click("#signin")
    second.wait_for_selector(SIGNED_IN)
    assert rig.fake.exchanges == 2
    rig.wait_for(lambda: not second.is_disabled(PAUSE))
    rig.wait_for(lambda: not first.is_disabled(PAUSE))


def test_a_duplicate_is_inert_while_it_waits_for_the_lock_and_never_signs_out_the_original(rig, monkeypatch):
    # The copy shows a signed-in view for the whole wait; a sign-out pressed then must not
    # reach the rig with the copied token, which would end the first tab's sign-in.
    monkeypatch.setattr(web, "SIGNIN_LOCK_WAIT_MS", 3000)  # housekeeping: holds the window open
    first = rig.browser_page()
    _sign_in(first)
    copied = first.evaluate("window.sessionStorage.getItem('wlx-signin')")  # never asserted on
    second = _Opening(first.context.new_page())
    second.set_default_timeout(WAIT_S * 1000)
    second.add_init_script(f"window.sessionStorage.setItem('wlx-signin', {json.dumps(copied)});")
    second.add_init_script(_SIGNOUTS)
    second.goto(rig.page_url)
    second.click("#signout")  # the wait is still running
    second.wait_for_selector("#sent:has-text('signed out')")
    assert second.evaluate("document.body.getAttribute('data-signed-in')") == "0"
    second.wait_for_timeout(3500)  # housekeeping: past the wait, where the lock request gives up
    signouts = second.evaluate("window.__signouts")
    assert signouts == 0
    first.click(PAUSE)  # the first tab's sign-in stands
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"


def test_a_duplicate_woken_during_its_wait_never_renews_with_the_originals_token(rig, monkeypatch):
    # A renewal by the copy is a reuse at wl.works, which ends every sign-in of the member.
    monkeypatch.setattr(web, "SIGNIN_LOCK_WAIT_MS", 3000)  # housekeeping: holds the window open
    rig.fake.expires_in = 200  # housekeeping: under RENEW_BEFORE_MS, so a wake-up would renew
    first = rig.browser_page()
    _sign_in(first)
    copied = first.evaluate("window.sessionStorage.getItem('wlx-signin')")  # never asserted on
    second = _Opening(first.context.new_page())
    second.set_default_timeout(WAIT_S * 1000)
    second.add_init_script(f"window.sessionStorage.setItem('wlx-signin', {json.dumps(copied)});")
    second.goto(rig.page_url)
    second.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # the wait is running
    second.wait_for_selector("#sent:has-text('in use in another tab')")
    assert second.evaluate("document.body.getAttribute('data-signed-in')") == "0"
    renewals = rig.fake.renewals
    assert renewals == 0
    first.click(PAUSE)  # the first tab's sign-in stands
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"


def test_a_reload_of_a_signed_in_tab_is_never_taken_for_a_duplicate(rig):
    # Review Focus 5: a reloading tab's old document gives its lock up as it goes.
    page = rig.browser_page()
    _sign_in(page)
    for _ in range(3):
        page.reload()
        page.wait_for_selector(SIGNED_IN)
        rig.wait_for(lambda: not page.is_disabled(PAUSE))
        assert "in use in another tab" not in page.inner_text("#sent")
        assert _has_signin(page)


def test_a_page_made_before_the_rig_had_keys_reloads_into_the_sign_in_once_it_has_them(rig_without_keys, monkeypatch):
    # XC-227 (b2b-ready §4.6).
    rig = rig_without_keys
    monkeypatch.setattr(web, "KEYS_RECHECK_MS", 300)  # housekeeping: ask again soon
    page = rig.browser_page()
    loads = []
    page.on("load", lambda *_: loads.append(1))
    assert page.inner_text("#mode") == "read-only · " + signin.NO_KEYS
    assert page.query_selector("#signin") is None
    page.wait_for_timeout(1000)  # housekeeping: several asks, while the rig still has no keys
    assert page.query_selector("#signin") is None
    assert len(loads) == 0  # asking again is not reloading
    rig.checker.load()  # what the keys thread does once wl.works answers
    page.wait_for_selector("#signin")
    # The sign-in is in the new document before its `load` (it waits on the fonts): Playwright
    # delivers the event only while it is called, so it is waited for, with a deadline (the
    # summary and editor build's Task 3: the flake's second cause, `readyState` "interactive").
    end = time.monotonic() + WAIT_S
    while not loads and time.monotonic() < end:
        page.wait_for_timeout(50)
    assert len(loads) == 1, f"the page reloaded {len(loads)} times into the sign-in, not once"
    _sign_in(page)
    page.click(PAUSE)
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"


# --- b2b-ready's final review -----------------------------------------------------------

#: The page's sentence at a lapse the rig never confirmed (b2b-ready §4.1), as `web._SCRIPT`
#: holds it.
NEVER_CONFIRMED = "this rig did not confirm the sign-in before it lapsed; the rig PC's page keeps every control"


def test_a_page_served_without_keys_never_asks_for_a_renewal_and_signs_out_at_the_lapse_with_its_own_sentence(
    rig_without_keys,
):
    # The final review, I1: a page whose `data-token-endpoint` is empty posted the renewal
    # token to its own `/`, and blamed wl.works for the rig's 405. Here a tab signed in before
    # `wlx serve` restarted holds a few seconds of its token: the start-up renews it, a
    # wake-up renews it, and so does the lapse.
    rig = rig_without_keys
    access = rig.issuer.mint(aud=rig.origin, exp_in=5)  # housekeeping: a few seconds, so the lapse comes soon
    page = rig.browser_page()
    grants: list = []
    page.on(
        "request",
        lambda request: grants.append(1) if "grant_type" in (request.post_data or "") else None,
    )
    stored = (
        "{id: 'tab-1', access: " + json.dumps(access) + ", refresh: 'r-1', expires: Date.now() + 5000,"
        " name: 'Jake Westerberg', shown: 'Jake Westerberg (wl.works)'}"
    )  # housekeeping: the page counts the token's own 5 s
    page.add_init_script(f"window.sessionStorage.setItem('wlx-signin', JSON.stringify({stored}));")
    page.goto(rig.page_url)
    assert page.inner_text("#mode") == "read-only · " + signin.NO_KEYS
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(1000)  # housekeeping: room for a wrong renewal to be sent
    assert len(grants) == 0  # a count: never the request, which would carry the renewal token
    assert page.evaluate("document.body.getAttribute('data-signed-in')") == "1"
    assert page.inner_text("#sent") == ""  # kept, with nothing said and nothing tried again
    _until(page, "document.body.getAttribute('data-signed-in') === '0'", 5 + WAIT_S)
    assert page.inner_text("#sent") == "signed out: " + signin.NO_KEYS  # the sentence, not the read-only mark
    assert not _has_signin(page)
    assert len(grants) == 0


def test_a_renewal_the_rig_never_confirms_signs_out_at_the_lapse_saying_so(rig):
    # The final review, M1: wl.works renewed and the rig's /whoami never answered. Spec §4.1
    # names this lapse's reason: the rig did not confirm, not wl.works out of reach.
    rig.fake.expires_in = 6  # housekeeping: the renewed token lapses this long after it is kept
    page = rig.browser_page()
    _sign_in(page)
    held: list = []
    page.route("**/whoami", lambda route: held.append(route))  # kept, never fulfilled
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    _until(page, "document.body.getAttribute('data-signed-in') === '0'", rig.fake.expires_in + WAIT_S)
    assert len(held) == 1  # the renewal's confirmation, held to the end
    assert rig.fake.renewals == 1
    assert page.inner_text("#sent") == "signed out: " + NEVER_CONFIRMED
    assert _signed_out_by_the_page(page)


def test_a_renewal_the_rig_cannot_check_yet_is_asked_again_and_comes_back(rig, monkeypatch):
    # The final review, M2: a renewal's confirmation that lands in a restart's window without
    # keys (b2b-ready §3.2) grays the controls with that sentence, and is asked again every
    # RETRY_MS, not left grayed until the lapse.
    monkeypatch.setattr(web, "SIGNIN_RETRY_MS", 2000)  # housekeeping: ask the rig again soon
    rig.fake.expires_in = 120  # housekeeping: under five minutes, so a wake-up renews
    page = rig.browser_page()
    _sign_in(page)
    real = signin.Checker.check
    once: list = []

    def no_keys_once(self, authorization):
        if not once:
            once.append(1)
            raise signin.Refused("no_keys", signin.NO_KEYS)
        return real(self, authorization)

    monkeypatch.setattr(signin.Checker, "check", no_keys_once)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    grayed = (
        "document.querySelector('" + PAUSE + "').disabled && document.getElementById('sent').textContent === "
        + json.dumps("signed in, but not usable now: " + signin.NO_KEYS)
    )
    _until(page, grayed)
    assert rig.fake.renewals == 1
    assert page.inner_text("#member") == "Jake Westerberg (wl.works)" and _has_signin(page)

    def confirmed_again() -> bool:
        return not page.is_disabled(PAUSE)

    rig.wait_for(confirmed_again)
    page.click(PAUSE)
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"


#: Counts, in the page, every /whoami the rig answers `signed_in`: the page's own reading of
#: the answer runs beside this one, on a copy of the response.
_CONFIRMS = """
window.__confirms = 0;
(function () {
  var real = window.fetch;
  window.fetch = function (url) {
    var sent = real.apply(this, arguments);
    if (String(url).indexOf("/whoami") >= 0) {
      sent.then(function (response) { return response.clone().json(); }).then(function (answer) {
        if (answer && answer.status === "signed_in") { window.__confirms += 1; }
      }, function () {});
    }
    return sent;
  };
})();
"""


def _held(page, held: list) -> None:
    """Wait until a route has held a request, letting Playwright run its handler meanwhile."""
    end = time.monotonic() + WAIT_S
    while not held:
        if time.monotonic() >= end:
            pytest.fail(f"timed out after {WAIT_S:g} s waiting for a held request")
        page.wait_for_timeout(50)  # housekeeping: lets Playwright run the route's handler meanwhile


def test_the_rigs_expired_for_a_token_already_renewed_neither_renews_again_nor_signs_out(rig, monkeypatch):
    # `expiredAtTheRig`'s guard (the Task 3 review's case c): the rig answers `expired` for a
    # command sent with the old token after a renewal has replaced it. That answer is about a
    # token the page no longer holds, and the renewal token it holds now is not spent on it.
    monkeypatch.setattr(signin, "LEEWAY_S", 0)
    rig.fake.expires_in = 5  # housekeeping: the token's own end at the rig, passed below
    rig.fake.told_expires_in = 120  # the page counts two minutes; the rig, five seconds
    page = rig.browser_page()
    _sign_in(page)
    time.sleep(6)  # housekeeping: past the token's own end at the rig
    page.evaluate("window.__first = JSON.parse(window.sessionStorage.getItem('wlx-signin')).access; 0")
    page.evaluate(_CONFIRMS)
    held: list = []
    page.route("**/commands", lambda route: held.append(route))  # kept until the renewal is done
    page.click(PAUSE)  # the page counts time left: sent with the old token, and held on the way
    _held(page, held)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # under five minutes by its count
    renewed = (
        "window.__confirms >= 1 && JSON.parse(window.sessionStorage.getItem('wlx-signin')).access"
        " !== window.__first"
    )
    _until(page, renewed)  # a bool from the page: never the token
    page.wait_for_timeout(300)  # housekeeping: the page finishes the renewal the rig confirmed
    held[0].continue_()  # the rig refuses the old token as expired
    page.wait_for_selector("#sent:has-text('this sign-in was renewed')")
    page.wait_for_timeout(500)  # housekeeping: room for a wrong second renewal to arrive
    assert rig.fake.renewals == 1
    assert page.evaluate("document.body.getAttribute('data-signed-in')") == "1"
    assert page.inner_text("#member") == "Jake Westerberg (wl.works)" and _has_signin(page)


#: Keeps a sign-in in a tab's first document only, numbers each document, and records in
#: sessionStorage whether the pause button was ever live in each, so the record outlives a
#: reload. `%s` is the stored sign-in, as a JavaScript object.
_LIVE_BY_DOCUMENT = """
(function () {
  var number = Number(window.sessionStorage.getItem('test-documents') || '0') + 1;
  window.sessionStorage.setItem('test-documents', String(number));
  if (number === 1) { window.sessionStorage.setItem('wlx-signin', JSON.stringify(%s)); }
  new MutationObserver(function () {
    var pause = document.querySelector('[data-cmd="pause"]');
    if (pause && !pause.disabled) { window.sessionStorage.setItem('test-live-in-' + number, '1'); }
  }).observe(document, { attributes: true, childList: true, subtree: true });
})();
"""


def test_a_page_without_keys_keeps_a_stored_sign_in_grayed_until_its_reload(rig_without_keys, monkeypatch):
    # The fix wave's re-review, Minor 1: on a page without keys, a confirmation retry could
    # confirm a stored sign-in once the rig had keys and make the controls live, and §4.6's
    # reload could then cut off a press in flight. Such a page waits for the reload instead.
    rig = rig_without_keys
    monkeypatch.setattr(web, "KEYS_RECHECK_MS", 5000)  # housekeeping: the §4.6 reload comes late,
    monkeypatch.setattr(web, "SIGNIN_RETRY_MS", 300)  # housekeeping: and a retry, were there one, early
    access = rig.issuer.mint(aud=rig.origin, exp_in=120)  # housekeeping: over a minute, so it is asked about
    page = rig.browser_page()
    stored = (
        "{id: 'tab-1', access: " + json.dumps(access) + ", refresh: 'r-1',"
        " expires: Date.now() + 120000, name: 'Jake Westerberg', shown: 'Jake Westerberg (wl.works)'}"
    )  # housekeeping: the page counts the token's own 120 s
    page.add_init_script(_LIVE_BY_DOCUMENT % stored)
    page.goto(rig.page_url)
    loads = []
    page.on("load", lambda *_: loads.append(1))
    grayed = (
        "document.querySelector('" + PAUSE + "').disabled && document.getElementById('sent').textContent === "
        + json.dumps("signed in, but not usable now: " + signin.NO_KEYS)
    )
    _until(page, grayed)  # the rig cannot check the stored sign-in yet
    rig.checker.load()  # what the keys thread does once wl.works answers

    def reloaded_and_live() -> bool:
        return not page.is_disabled(PAUSE) and bool(loads)  # Playwright first: it delivers `load`

    rig.wait_for(reloaded_and_live)
    assert len(loads) == 1
    live_before_the_reload = page.evaluate("window.sessionStorage.getItem('test-live-in-1') !== null")
    assert not live_before_the_reload
    page.click(PAUSE)
    rig.wait_for(lambda: _pauses(rig))
    assert _pauses(rig)[-1].by.name == "Jake Westerberg"


def test_a_member_opens_a_session_for_a_kind_and_accepts_the_warning_the_dialog_offers(rig):
    """Test the path, not the piece (ledger D8): the dialog's open, end to end through the
    page's own script and `_command_from`. The rig's dispatch is a stand-in (there is no
    `taskd` behind this page, so no `warnings.jsonl` to read), so what is checked is the
    request that reached it: the kind chosen, and the warning with its sentence, signed by
    the member. **The default calibration's own sentence** (the engine B final review): its
    "²", "§" and "'" go page, serve and `_command_from` and arrive as the `Entry.key` an open is
    held to, character for character."""
    (default,) = warnlist.of_calibration(SRGB, date.today())
    assert {"²", "§", "'"} <= set(default.detail), "the sentence must hold what this tests"
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(idle(warnings=(
        WarningRow.of(default.code, default.detail, default.accepted_in, None, None),
    )))
    page.wait_for_selector('#dn-warnings [data-warn="default calibration"]', state="attached")
    page.click('[data-cmd="new"]')
    page.check(_ANIMAL.format("A"))
    page.select_option("#dn-deployment", "rig_fixed")
    page.select_option("#dn-view", "direct")
    page.select_option("#dn-kind", "training")
    page.fill("#dn-left", "07:30")
    page.check("#dn-accept")
    page.click("#dn-ok")
    rig.wait_for(lambda: any(isinstance(seen, OpenSession) for seen in rig.dispatch.seen))
    opened = next(seen for seen in rig.dispatch.seen if isinstance(seen, OpenSession))
    assert opened.session_kind == "training"
    assert opened.by.name == "Jake Westerberg"
    assert opened.accepted == (default.key,)


def _opens(rig) -> list:
    return [seen for seen in rig.dispatch.seen if isinstance(seen, OpenSession)]


#: **The New session dialog's radio for one animal**, by its folder (the rig readings review, I1).
_ANIMAL = '#dn-subject input[type="radio"][value="{}"]'

#: The dialog's animal chosen, its folder or "" while none is, and whether every animal is locked.
_ANIMAL_STATE = """() => {
  const radios = Array.from(document.querySelectorAll('#dn-subject input[type="radio"]'));
  const chosen = radios.find((radio) => radio.checked);
  return [chosen ? chosen.value : '', radios.length > 0 && radios.every((radio) => radio.disabled)];
}"""


def _fill_open(page) -> None:
    page.click('[data-cmd="new"]')
    page.check(_ANIMAL.format("A"))
    page.select_option("#dn-deployment", "rig_fixed")
    page.select_option("#dn-view", "direct")
    page.select_option("#dn-kind", "training")
    page.fill("#dn-left", "07:30")


def test_an_open_with_no_deployment_chosen_is_refused_at_the_form(rig):
    """WEL-06 (XC-355): the form starts with no deployment, and an open without one is
    refused where it is typed -- nothing reaches the rig."""
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(idle())
    page.wait_for_selector('#dn-warnings [data-warn="default calibration"]', state="attached")
    _fill_open(page)
    page.select_option("#dn-deployment", "")
    assert page.input_value("#dn-deployment") == ""
    page.click("#dn-ok")
    page.locator("#dn-msg", has_text="a deployment must be chosen").wait_for(state="attached")
    time.sleep(0.3)
    assert _opens(rig) == []


def test_an_open_with_the_accept_box_unticked_accepts_nothing(rig):
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(idle())
    page.wait_for_selector('#dn-warnings [data-warn="default calibration"]', state="attached")
    _fill_open(page)
    assert not page.is_checked("#dn-accept")
    page.click("#dn-ok")
    rig.wait_for(lambda: _opens(rig))
    assert _opens(rig)[0].accepted == ()


def test_the_new_session_dialog_scrolls_to_its_button_in_a_short_window(rig):
    page = rig.browser_page()
    page.set_viewport_size({"width": 800, "height": 500})
    _sign_in(page)
    head_free = WarningRow(
        HEAD_FREE, "a chaired session leaves the head free to move: " + "words " * 60, SESSION_KINDS, None, None
    )
    rig.hub.offer(idle(warnings=idle().warnings + (head_free,)))
    page.wait_for_selector(f'#dn-warnings [data-warn="{HEAD_FREE}"]', state="attached")
    _fill_open(page)
    taller = page.evaluate('document.querySelector("#dlg-new .dialog").getBoundingClientRect().height > 500')
    assert taller, "the dialog must be taller than the window for this to test scrolling"
    page.click("#dn-ok")  # Playwright scrolls the button into view first
    rig.wait_for(lambda: _opens(rig))


def test_the_dialogs_animals_are_radios_a_keyboard_chooses_and_a_frame_keeps_the_choice(rig):
    """The rig readings review, I1: the New session dialog's animals are radios, every name whole.
    Opened, the dialog focuses the first animal, none chosen; the arrow keys choose; a frame that
    re-renders the animals (a Nickname added) keeps the one chosen, and its focus; the open sends
    its folder."""
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(idle(animals=("A", "B")))
    page.wait_for_selector(_ANIMAL.format("B"), state="attached")
    page.click('[data-cmd="new"]')
    focused = "document.activeElement.matches('#dn-subject input') && document.activeElement.value"
    assert page.evaluate(focused) == "A" and page.evaluate(_ANIMAL_STATE) == ["", False]
    page.keyboard.press("ArrowDown")
    assert page.evaluate(_ANIMAL_STATE) == ["B", False]
    rig.hub.offer(idle(animals=("A", "B"), nicknames=(("B", "Bea"),)))
    page.locator("#dn-subject", has_text="b (Bea)").wait_for()
    assert page.evaluate(_ANIMAL_STATE) == ["B", False] and page.evaluate(focused) == "B"
    # Its radios and checkboxes in the page's accent, as its *open session* button, in both themes.
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        assert page.evaluate(_UNACCENTED) == [], scheme
    page.select_option("#dn-deployment", "rig_fixed")
    page.select_option("#dn-view", "direct")
    page.select_option("#dn-kind", "training")
    page.fill("#dn-left", "07:30")
    page.click("#dn-ok")
    rig.wait_for(lambda: _opens(rig))
    assert _opens(rig)[0].animal == "B"


#: **What overlaps in the New session dialog**: each pair of its grid's shown cells whose boxes
#: cross, by their ids or text; and each shown cell whose content is wider than it is. The number's
#: line (XC-460) sits where the id field was, so the grid is measured whole.
_DIALOG_OVERLAPS = """() => {
  const cells = Array.from(document.querySelectorAll('#dlg-new .grid > *'))
    .filter((node) => node.getBoundingClientRect().width > 0);
  const name = (node) => node.id || node.textContent.slice(0, 20);
  const found = [];
  for (let i = 0; i < cells.length; i++) {
    const a = cells[i].getBoundingClientRect();
    if (cells[i].scrollWidth > cells[i].clientWidth + 1 && !['INPUT', 'SELECT'].includes(cells[i].tagName)) {
      found.push(name(cells[i]) + ' (cut)');
    }
    for (let j = i + 1; j < cells.length; j++) {
      const b = cells[j].getBoundingClientRect();
      if (a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5) {
        found.push(name(cells[i]) + ' / ' + name(cells[j]));
      }
    }
  }
  return found;
}"""


def _dialog_whole(page, said: str) -> None:
    """At 1024, 1280 and 1440 wide (`WIDTHS`), the New session dialog's cells overlap none and none
    is cut, nothing in it passes its edge, and the number's line shows `said` whole."""
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        assert page.evaluate(_DIALOG_OVERLAPS) == [], width
        assert page.evaluate(_NAME_OVERRUNS, [["#dlg-new .dialog"], [said]]) == [], width
        assert page.inner_text("#dn-number") == said


def test_the_new_session_dialog_has_no_number_field_on_a_rig(rig):
    """XC-460 (the sync box client's design §6): on a rig service the New session dialog has no id
    field; where it was, it says which sync box numbers the session, and the open it sends names no
    number. No text overlaps or is cut at 1024, 1280 and 1440 wide (the PI: "i hate unpolished
    elements"). Ticking a demo shows the demo's own id in its place."""
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(idle(sync_box="wl-rig-sync0.local:8740", gaze=True, animals=("A", "testmonk")))
    page.wait_for_selector('#dn-number [data-sync-box="wl-rig-sync0.local:8740"]', state="attached")
    page.click('[data-cmd="new"]')
    assert page.is_hidden("#dn-id") and page.is_hidden("#dn-id-k")
    assert page.is_visible("#dn-number") and page.inner_text("#dn-number-k") == "session number"
    _dialog_whole(page, "from the sync box at wl-rig-sync0.local:8740")

    page.check("#dn-demo-box")
    assert page.is_visible("#dn-id") and page.is_hidden("#dn-number")
    page.uncheck("#dn-demo-box")
    assert page.is_hidden("#dn-id") and page.is_visible("#dn-number")

    page.check(_ANIMAL.format("A"))
    page.select_option("#dn-deployment", "rig_fixed")
    page.select_option("#dn-view", "direct")
    page.select_option("#dn-kind", "training")
    page.fill("#dn-left", "07:30")
    page.click("#dn-ok")
    rig.wait_for(lambda: _opens(rig))
    (opened,) = _opens(rig)
    assert (opened.session_id, opened.demo, opened.animal) == ("", False, "A")


def test_the_new_session_dialog_says_when_no_box_is_named(rig):
    """XC-460: a rig that names no sync box says so where the number's line is, and *open session*
    is disabled, so no real session is sent, through a sign-in's re-enabling and a frame's swap;
    a demo still opens. No text overlaps or is cut at 1024, 1280 and 1440 wide."""
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(idle(sync_box="none", gaze=True, animals=("A", "testmonk")))
    page.wait_for_selector('#dn-number [data-sync-box="none"]', state="attached")
    page.click('[data-cmd="new"]')
    assert page.is_disabled("#dn-ok") and page.get_attribute("#dn-ok", "data-nobox") == "1"
    _dialog_whole(page, web.NO_SYNC_BOX)
    # A frame that changes the dialog's fragments, each swap the sign-in's pass over every control.
    rig.hub.offer(idle(sync_box="none", gaze=True, animals=("A", "B", "testmonk")))
    page.wait_for_selector(_ANIMAL.format("B"), state="attached")
    assert page.is_disabled("#dn-ok"), "still disabled"

    page.check("#dn-demo-box")
    assert page.is_enabled("#dn-ok"), "a demo still opens"
    page.uncheck("#dn-demo-box")
    assert page.is_disabled("#dn-ok")
    page.check("#dn-demo-box")
    page.select_option("#dn-deployment", "rig_fixed")
    page.select_option("#dn-view", "direct")
    page.select_option("#dn-kind", "training")
    page.click("#dn-ok")
    rig.wait_for(lambda: _opens(rig))
    (opened,) = _opens(rig)
    assert opened.demo is True and opened.session_id.startswith("demo-")

    # The dialog closes when the open's answer ("sent") reaches the page, which can be after the
    # rig has the command: wait for that, then open it again, never racing the close.
    page.wait_for_selector("#dlg-new", state="hidden")
    page.click('[data-cmd="new"]')
    page.wait_for_selector("#dn-demo-box", state="visible")
    page.uncheck("#dn-demo-box")
    assert page.is_disabled("#dn-ok")
    rig.hub.offer(idle(sync_box="simulated", gaze=True, animals=("A", "testmonk")))
    page.wait_for_selector('#dn-number [data-sync-box="simulated"]', state="attached")
    assert page.is_enabled("#dn-ok"), "a box named, open session is live again"


#: The dialog's recording systems (XC-356), each `[name, ticked]`, as shown.
_SYSTEMS = """() => Array.from(document.querySelectorAll('#dn-systems [data-system]'))
  .filter((box) => box.offsetParent !== null).map((box) => [box.dataset.system, box.checked])"""


def test_the_dialog_ticks_which_systems_record_the_session_and_sends_them(rig):
    """XC-356: the rig's systems, the sync box's tick on; what a person changes stays through a frame
    and goes with the open, and the next session's starts from the rig's ticks again. A demo has none, and
    says how one is numbered for the data pipeline. Nothing overlaps or is cut at 1024, 1280 and 1440
    wide, a rig with every system named."""
    from wl_xcon import handoff

    def offer(*animals, systems=handoff.SYSTEMS):
        rig.hub.offer(idle(sync_box="wl-rig-sync0.local:8740", gaze=True,
                           animals=(*animals, "testmonk"), systems=systems,
                           systems_ticked=("syncbox",)))

    page = rig.browser_page()
    _sign_in(page)
    offer("A")
    page.wait_for_selector('#dn-systems [data-system="bcam"]', state="attached")
    _fill_open(page)
    off = [[name, name == "syncbox"] for name in handoff.SYSTEMS]
    assert page.evaluate(_SYSTEMS) == off
    box = "from the sync box at wl-rig-sync0.local:8740"
    _dialog_whole(page, box)
    shown = page.inner_text("#dn-systems")
    assert all(name in shown for name in handoff.SYSTEM_NAMES.values())
    assert "waits for every one ticked" in shown and "YYYY-MM-DD_00" not in shown

    page.check('#dn-systems [data-system="spikeglx"]')
    page.uncheck('#dn-systems [data-system="syncbox"]')
    # A frame that draws the ticks again, with one system fewer (the last).
    offer("A", "B", systems=handoff.SYSTEMS[:-1])
    page.wait_for_selector('#dn-systems [data-system="bcam"]', state="detached")
    page.wait_for_selector(_ANIMAL.format("B"), state="attached")
    kept = [[name, name == "spikeglx"] for name in handoff.SYSTEMS[:-1]]
    assert page.evaluate(_SYSTEMS) == kept, "a frame keeps the person's ticks"

    page.check("#dn-demo-box")
    assert page.evaluate(_SYSTEMS) == [] and "YYYY-MM-DD_00" in page.inner_text("#dn-systems")
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        assert page.evaluate(_DIALOG_OVERLAPS) == [], width
    page.uncheck("#dn-demo-box")
    assert page.evaluate(_SYSTEMS) == kept

    page.check(_ANIMAL.format("A"))
    page.fill("#dn-left", "07:30")
    page.click("#dn-ok")
    rig.wait_for(lambda: _opens(rig))
    (opened,) = _opens(rig)
    assert opened.systems == ("spikeglx",)
    page.wait_for_selector("#dlg-new", state="hidden")
    page.click('[data-cmd="new"]')
    assert page.evaluate(_SYSTEMS) == kept, "kept for a retry until the session opens"
    page.click("#dn-cancel")
    rig.hub.offer(frame())
    page.wait_for_selector('#dn-systems [data-system="bcam"]', state="detached")
    offer("A")
    page.wait_for_selector('#dn-systems [data-system="bcam"]', state="attached")
    page.click('[data-cmd="new"]')
    assert page.evaluate(_SYSTEMS) == off, "the next session's starts from the rig's own"


# --- Plans (engine build C2b) ----------------------------------------------------------------


def _between_runs(**over):
    """A `wlx taskd` session between runs offering a task with plans, its first run ended."""
    fields = dict(phase="between_runs", service=True, run_index=0, stop_kind="completed",
                  stopped_because="every block is finished",
                  offered_tasks=("fixation_detection.py", "planned.py"))
    fields.update(over)
    return frame(**fields)


def _checks(rig) -> list:
    return [seen for seen in rig.dispatch.seen if isinstance(seen, CheckRun)]


def test_choosing_a_task_preselects_its_first_plan_and_start_sends_the_plan_its_preflight_is_for(
        rig):
    """The PI, 2026-10-19, "Preselect first, keep plain": choosing a task takes its pre-flight,
    and once that brings the task's plans the page preselects the first, takes the pre-flight for
    it and hides the plain run's trials box; *start run* then sends that plan, as the member's.
    Test the path through the page's own script: the select, the frame, the swap, the post."""
    rig.hub.offer(_between_runs())
    page = rig.browser_page()
    _sign_in(page)
    page.select_option("#task-sel", "planned.py")
    rig.wait_for(lambda: _checks(rig))
    passing = (PreflightItem("task checks", "pass", "planned.py passes its load-time checks"),)
    rig.hub.offer(_between_runs(preflight=Preflight("planned.py", passing, plan=None,
                                                    plans=("train", "test"))))
    rig.wait_for(lambda: len(_checks(rig)) == 2)
    rig.hub.offer(_between_runs(preflight=Preflight("planned.py", passing, plan="train",
                                                    plans=("train", "test"))))
    page.wait_for_selector('[data-cmd="start"][data-plan="train"]:not([disabled])')
    hidden = page.evaluate('document.getElementById("run-trials").closest("label").hidden')
    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: any(isinstance(seen, StartRun) for seen in rig.dispatch.seen))

    first, second = _checks(rig)
    started = next(seen for seen in rig.dispatch.seen if isinstance(seen, StartRun))
    assert (first.task, first.plan, second.task, second.plan) == (
        "planned.py", None, "planned.py", "train")
    assert hidden is True
    assert (started.task, started.plan, started.by.name) == (
        "planned.py", "train", "Jake Westerberg")


def test_the_only_task_offered_has_its_first_plan_preselected_as_its_plans_arrive(rig):
    """The engineering review, I3: on a rig offering one task, the task selector never changes, so
    the page preselected nothing. Its plans arrive with the pre-flight the pill takes, and the
    first is preselected then and its pre-flight taken -- once: the plan's own pre-flight leaves
    it standing."""
    rig.hub.offer(_between_runs(offered_tasks=("planned.py",)))
    page = rig.browser_page()
    _sign_in(page)
    page.click('[data-cmd="check"]')
    rig.wait_for(lambda: _checks(rig))
    passing = (PreflightItem("task checks", "pass", "planned.py passes its load-time checks"),)
    rig.hub.offer(_between_runs(offered_tasks=("planned.py",), preflight=Preflight(
        "planned.py", passing, plan=None, plans=("train", "test"))))
    rig.wait_for(lambda: len(_checks(rig)) == 2)
    rig.hub.offer(_between_runs(offered_tasks=("planned.py",), preflight=Preflight(
        "planned.py", passing, plan="train", plans=("train", "test"))))
    page.wait_for_selector('[data-cmd="start"][data-plan="train"]:not([disabled])')

    assert page.evaluate('document.getElementById("plan-sel").value') == "train"
    assert [(check.task, check.plan) for check in _checks(rig)] == [
        ("planned.py", None), ("planned.py", "train")]


def test_next_block_and_back_one_reach_the_rig_as_the_members(rig):
    """The PI, 2026-10-19, "'Next' and 'back one'": "Both directions by hand, each recorded with
    who"."""
    rig.hub.offer(frame(plan="train", block="easy", next_block="hard"))
    page = rig.browser_page()
    _sign_in(page)

    page.click('[data-cmd="next_block"]')
    rig.wait_for(lambda: rig.dispatch.seen)
    page.click('[data-cmd="back_block"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)

    moved, back = rig.dispatch.seen
    assert (type(moved), moved.by.name) == (NextBlock, "Jake Westerberg")
    assert (type(back), back.by.name) == (BackBlock, "Jake Westerberg")


def test_the_page_shows_a_settings_position_eccentricity_and_direction_first(rig):
    """XC-401 (the PI, 2026-10-19, "Polar first, x-y allowed"): a setting holding the per-axis
    position (20°, 20°) is shown on its card as the rig made it, eccentricity and direction first
    -- 27.236° out at 45°, the true visual angle, never the 28.284° `√(x² + y²)` gives -- with its
    (x, y) beside them, and no input to set it. Through the wire, in a real browser."""
    from wl_xcon.link import ParamRow, decode, encode

    row = ParamRow.of("target_pos", "deg", None, None, (20.0, 20.0), False,
                      ((20.0, 20.0), (0.0, 10.0)))
    held = ParamRow("fix_hold", "s", 0.1, 1.0, 0.3, False)
    rig.hub.offer(decode(encode(frame(params=(row, held)))))
    page = rig.browser_page()

    page.locator("#params", has_text="27.236° at 45°").wait_for(state="attached")
    card = page.locator("#params .box").first
    text = card.text_content()

    assert "target_pos" in text and "27.236° at 45° · (x, y) (20, 20)" in text
    assert text.index("27.236°") < text.index("(x, y)") and "28.28" not in text
    assert card.locator("input").count() == 0
    assert page.locator('#params input[data-param="fix_hold"]').count() == 1


def test_the_page_keeps_its_controls_while_a_setting_holds_no_number_or_word(rig):
    """XC-401's second fix round: a setting holding a value that is neither a number nor a word --
    here a pair held by a setting not declared a position -- made its card raise, and `serve`
    builds the page and its event stream unguarded, so the page went blank and the operator lost
    pause, mark, reward and stop for as long as the value stood. The card shows the value as
    written, with no input, and every control stays. Through the wire, in a real browser."""
    from wl_xcon.link import ParamRow, decode, encode

    span = ParamRow.of("span", "deg", 0.0, 1.0, (0.3, 0.6), False, ())
    rig.hub.offer(decode(encode(frame(params=(span,)))))
    page = rig.browser_page()

    page.locator("#params", has_text="[0.3, 0.6]").wait_for(state="attached")

    assert page.locator("#params .box").count() == 1
    assert page.locator("#params .box").first.locator("input").count() == 0
    for command in ("pause", "mark", "reward", "stop"):
        assert page.locator(f'#controls [data-cmd="{command}"]').count() == 1, command


ONE_TASK = ("planned.py",)
PASSING = (PreflightItem("task checks", "pass", "planned.py passes its load-time checks"),)


def _plans_of(taken, plans=("train", "test"), **over):
    """A between-runs frame offering the one task with plans, its pre-flight taken for `taken`."""
    return _between_runs(offered_tasks=ONE_TASK, preflight=Preflight(
        "planned.py", PASSING, plan=taken, plans=plans), **over)


def _second_run_pill(rig, page, last, plans, *, task="tasks/planned.py"):
    """A first run of `last` has ended: the frame between runs carries it, as taskd's does, the
    pill is pressed and the plain pre-flight's `plans` arrive."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, run_index=1, plan=last, block="easy",
                                task=task))
    page.wait_for_selector('[data-cmd="check"]:not([disabled])')
    before = len(_checks(rig))
    page.click('[data-cmd="check"]')
    rig.wait_for(lambda: len(_checks(rig)) == before + 1)
    rig.hub.offer(_plans_of(None, plans, run_index=1, plan=last, task=task))
    page.locator("#plan-sel option").nth(1).wait_for(state="attached")


#: A banner text no other frame says, to see that a frame was swapped in.
FRAME_MARKER = "frame-marker-7f3"


def _marker_shown(page, timeout_ms: float = WAIT_S * 1000) -> None:
    """Wait for `FRAME_MARKER` in the banners. A locator, not `wait_for_function`: that polls by
    evaluating a string in the page, which the page's Content-Security-Policy refuses, and only
    a condition already true at its first look got through (CI, Python 3.11 and 3.12)."""
    page.locator("#banners", has_text=FRAME_MARKER).wait_for(state="attached", timeout=timeout_ms)


def _after_a_frame_is_processed(rig, page, *, late_s: float = 0.0):
    """Wait until the page has swapped in a frame offered after it loaded (offered `late_s`
    seconds from now, to see the wait poll). `preselect` runs inside that synchronous swap and
    sets `#plan-sel` before it posts anything, so what the page would have sent on a frame is
    sent, or not, by the time this returns; no fixed wait."""
    offer = lambda: rig.hub.offer(_plans_of(None, stopped_because=FRAME_MARKER))  # noqa: E731
    late = threading.Timer(late_s, offer) if late_s else None
    if late:
        late.start()
    else:
        offer()
    try:
        _marker_shown(page)
    finally:
        if late:
            late.cancel()


def test_the_wait_for_a_frame_polls_when_the_frame_comes_late_and_fails_plainly_when_not(rig):
    """CI: the marker wait must work when it has to poll, which the page's Content-Security-Policy
    allows only for a locator; and a page that never gets the frame fails at the locator's
    timeout, naming what it waited for, not with an EvalError."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    rig.hub.offer(_plans_of(None))
    page = rig.browser_page()
    _after_a_frame_is_processed(rig, page, late_s=1.5)

    with pytest.raises(PlaywrightTimeoutError) as raised:
        page.locator("#banners", has_text="never-offered").wait_for(
            state="attached", timeout=500)
    assert "Timeout 500ms exceeded" in str(raised.value) and "never-offered" in str(raised.value)


def _preselected(rig, page):
    """The one-task rig's first run offered: the pill's plain pre-flight, its plans arriving, the
    first preselected and its pre-flight taken."""
    page.click('[data-cmd="check"]')
    rig.wait_for(lambda: len(_checks(rig)) == 1)
    rig.hub.offer(_plans_of(None))
    rig.wait_for(lambda: len(_checks(rig)) == 2)
    rig.hub.offer(_plans_of("train"))
    page.wait_for_selector('[data-cmd="start"][data-plan="train"]:not([disabled])')


def test_a_later_run_on_a_one_task_rig_preselects_the_first_plan_again(rig):
    """The task's first review, I1a: taskd clears the pre-flight at run start, so the next run's
    plans came back to a page that had "already" offered them, and nothing was preselected. A run
    is a plan's while it runs -- the bar shows that plan, the Trials box hidden -- and the next
    run's plain pre-flight, on the pill, preselects the plan last run (the PI, 2026-10-22, "The
    plan last run"), here the task's second, so "last" is told from "first"; the session's first
    run preselected the task's first (Q9)."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _preselected(rig, page)
    page.select_option("#plan-sel", "test")
    rig.wait_for(lambda: len(_checks(rig)) == 3)

    rig.hub.offer(frame(plan="test", block="easy", next_block="hard", offered_tasks=ONE_TASK,
                        task="tasks/planned.py", preflight=None))
    page.wait_for_selector('[data-cmd="next_block"]', state="attached")
    during = page.evaluate('[document.getElementById("plan-sel").value, '
                           'document.getElementById("run-trials").closest("label").hidden]')
    # As taskd sends it: between runs the frame still carries the last run's plan.
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, run_index=1, plan="test", block="easy",
                                task="tasks/planned.py"))
    page.wait_for_selector('[data-cmd="next_block"]', state="detached")
    plain_between = page.evaluate('document.getElementById("plan-sel").value')
    page.click('[data-cmd="check"]')
    rig.wait_for(lambda: len(_checks(rig)) == 4)
    rig.hub.offer(_plans_of(None, run_index=1, plan="test", task="tasks/planned.py"))
    rig.wait_for(lambda: len(_checks(rig)) == 5)

    assert during == ["test", True] and plain_between == ""
    assert [(check.task, check.plan) for check in _checks(rig)] == [
        ("planned.py", None), ("planned.py", "train"), ("planned.py", "test"),
        ("planned.py", None), ("planned.py", "test")]
    assert page.evaluate('document.getElementById("plan-sel").value') == "test"


def test_a_plain_last_run_is_repeated_as_the_plain_run_but_the_first_run_gets_the_first_plan(rig):
    """The PI, 2026-10-22, "The plan last run" -- "Repeats what the operator just ran": a session
    whose last run of this task was the plain run keeps the plain run for the next, the first plan
    being only for the session's first run (Q9; `_preselected` is that first run)."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _preselected(rig, page)
    page.select_option("#plan-sel", "")
    rig.wait_for(lambda: len(_checks(rig)) == 3)

    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, run_index=1, plan=None,
                                task="tasks/planned.py"))
    page.wait_for_selector('[data-cmd="check"]:not([disabled])')
    page.click('[data-cmd="check"]')
    rig.wait_for(lambda: len(_checks(rig)) == 4)
    again = dict(run_index=1, plan=None, task="tasks/planned.py")
    rig.hub.offer(_plans_of(None, **again))
    rig.hub.offer(_plans_of(None, stopped_because=FRAME_MARKER, **again))
    _marker_shown(page)

    assert [(check.task, check.plan) for check in _checks(rig)] == [
        ("planned.py", None), ("planned.py", "train"), ("planned.py", None),
        ("planned.py", None)]
    assert page.evaluate('document.getElementById("plan-sel").value') == ""


def test_a_last_plan_no_longer_among_the_tasks_plans_falls_back_to_its_first(rig):
    """The PI, 2026-10-22: the plan last run is preselected "if it is still among the task's
    plans"; the task was edited between the runs, so the first is."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _second_run_pill(rig, page, "test", ("alpha", "beta"))
    rig.wait_for(lambda: len(_checks(rig)) == 2)

    assert [(check.task, check.plan) for check in _checks(rig)] == [
        ("planned.py", None), ("planned.py", "alpha")]
    assert page.evaluate('document.getElementById("plan-sel").value') == "alpha"


def test_another_task_chosen_after_a_run_gets_its_own_first_plan(rig):
    """The PI, 2026-10-22: the plan last run is the same task's. The operator switches to another
    task whose plans include a plan of the same name: its first is preselected, not that one."""
    rig.hub.offer(_between_runs(offered_tasks=("planned.py", "other.py"), run_index=1,
                                plan="test", block="easy", task="tasks/planned.py"))
    page = rig.browser_page()
    _sign_in(page)
    page.select_option("#task-sel", "other.py")
    rig.wait_for(lambda: _checks(rig))
    rig.hub.offer(_between_runs(
        offered_tasks=("planned.py", "other.py"), run_index=1, plan="test", block="easy",
        task="tasks/planned.py", preflight=Preflight(
            "other.py", PASSING, plan=None, plans=("alpha", "test"))))
    rig.wait_for(lambda: len(_checks(rig)) == 2)

    assert [(check.task, check.plan) for check in _checks(rig)] == [
        ("other.py", None), ("other.py", "alpha")]
    assert page.evaluate('document.getElementById("plan-sel").value') == "alpha"


def test_a_reload_after_an_explicit_plain_choice_keeps_the_plain_run(rig):
    """The task's first review, I1b: the plain run, chosen by a person, stood only until the page
    was reloaded, when it preselected the first plan again and took its pre-flight. Only a
    pre-flight this page asked for arms the preselection."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _preselected(rig, page)
    page.select_option("#plan-sel", "")
    rig.wait_for(lambda: len(_checks(rig)) == 3)
    rig.hub.offer(_plans_of(None))
    page.wait_for_selector('[data-cmd="start"][data-plan=""]:not([disabled])')

    page.reload()
    _after_a_frame_is_processed(rig, page)

    assert len(_checks(rig)) == 3
    assert page.evaluate('document.getElementById("plan-sel").value') == ""


def test_a_page_not_signed_in_sends_and_says_nothing_as_it_loads(rig):
    """The task's first review, I1c: a page with no one signed in preselected a task's plan on
    load and said "not sent: sign in". Opening a page asks for nothing."""
    rig.hub.offer(_plans_of(None))
    page = rig.browser_page()
    _after_a_frame_is_processed(rig, page)

    assert _checks(rig) == []
    assert page.evaluate('document.getElementById("sent").textContent.trim()') == ""
    # Nor is a plan preselected on a page that cannot send (the final review, T10).
    assert page.evaluate('document.getElementById("plan-sel").value') == ""


def test_a_double_click_on_next_block_or_back_one_is_one_move(rig):
    """The task's first review, I2: pause, reward and clear are held against a double click; the
    moves between blocks are too. A second, different move is the synchronization: it arrives
    after the first double click's second click would have."""
    rig.hub.offer(frame(plan="train", block="easy", next_block="hard"))
    page = rig.browser_page()
    _sign_in(page)

    page.dblclick('[data-cmd="next_block"]')
    rig.wait_for(lambda: rig.dispatch.seen)
    page.dblclick('[data-cmd="back_block"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) >= 2)
    page.wait_for_timeout(800)

    assert [type(seen) for seen in rig.dispatch.seen] == [NextBlock, BackBlock]


def test_a_plan_start_ignores_the_hidden_trials_box(rig):
    """The task's first review, M4: the Trials box is hidden while a plan is chosen, so a bad value
    left in it must not refuse a plan's start and point at a box the person cannot see."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _preselected(rig, page)

    page.evaluate('document.getElementById("run-trials").value = "many"')
    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: any(isinstance(seen, StartRun) for seen in rig.dispatch.seen))

    started = next(seen for seen in rig.dispatch.seen if isinstance(seen, StartRun))
    assert (started.task, started.plan) == ("planned.py", "train")


def test_the_run_start_shows_yesterdays_end_and_sends_the_stage_level_and_pairings_picked(rig):
    """The pop-out search build's Task 6 (its design §3.5, the PI's sketch: "at the day's start,
    the stage, the staircase's starting level and the pairings to pick, with yesterday's end
    shown"): the Setup tab shows the previous session's end and offers the plan's stages, the
    picked stage's staircase level and the pool's pairings; picks survive a frame redrawing the
    pre-flight, and *start run* sends the stage picked and, as the start's values, only what the
    person changed from where the run would start."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _preselected(rig, page)
    previous = ("session 2027-01-13_01's last run of plan train ended in Crowd; set_size at 8, by "
                "its staircase; pairings 5 (blue>red, red>blue)")
    starting = Preflight(
        "planned.py", PASSING, plan="train", plans=("train", "test"),
        stages=(StageRow("Alone"), StageRow("Crowd", "set_size", (4, 6, 8, 10), 1, False)),
        pool=PoolRow("pairings", ("blue>red", "purple>red", "red>blue"), 1), previous=previous)
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, preflight=starting))
    page.click('label[for="t-setup"]')
    page.wait_for_selector("#start-block")

    shown = page.inner_text("#previous-end")
    crowd_hidden = page.evaluate(
        'document.querySelector(\'#run-start [data-stage="Crowd"]\').hidden')
    def starts() -> list:
        return [seen for seen in rig.dispatch.seen if isinstance(seen, StartRun)]

    # A start with nothing picked sends nothing: the run starts where it would.
    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: len(starts()) == 1)
    # A stage picked, its level and the pairings left as they would start: only the stage.
    page.select_option("#start-block", "Crowd")
    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: len(starts()) == 2)
    page.select_option("#start-block", "Crowd")
    page.select_option('select[data-start-setting="set_size"]', "8")
    page.check('input[data-pairing="2"]')
    # A frame redrawing the pre-flight, as a pre-flight taken again does: the page swaps only a
    # pane that changed.
    again = (PreflightItem("task checks", "pass", "planned.py passes its load-time checks again"),)
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, preflight=dataclasses.replace(
        starting, items=again), stopped_because=FRAME_MARKER))
    _marker_shown(page)
    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: len(starts()) == 3)

    plain, staged, picked = starts()
    assert previous in shown and crowd_hidden is True
    assert (plain.plan, plain.start_block, plain.values) == ("train", None, {})
    assert (staged.start_block, staged.values) == ("Crowd", {})
    assert (picked.plan, picked.start_block, picked.values) == (
        "train", "Crowd", {"set_size": 8, "pairings": 3})


def test_the_preflight_check_sends_the_stage_picked_and_keeps_the_picks(rig):
    """The pop-out search build's Task 7: the stage picked is sent with the pre-flight's check, not
    only with the start, so its task checks judge a start there before the trainer starts: picking a
    stage takes the pre-flight again at it, and so does the pill, for the task and plan it shows;
    the picks outlive it, the rig's answer redrawing the pre-flight included, and the first stage
    sends none."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _preselected(rig, page)
    starting = Preflight(
        "planned.py", PASSING, plan="train", plans=("train", "test"),
        stages=(StageRow("Alone"), StageRow("Crowd", "set_size", (4, 6, 8, 10), 1, False)),
        pool=PoolRow("pairings", ("blue>red", "purple>red", "red>blue"), 1))
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, preflight=starting))
    page.click('label[for="t-setup"]')
    page.wait_for_selector("#start-block")
    before = len(_checks(rig))

    page.check('input[data-pairing="2"]')
    page.select_option("#start-block", "Crowd")
    rig.wait_for(lambda: len(_checks(rig)) == before + 1)
    # The rig answers with the pre-flight taken at Crowd, which redraws the pane.
    again = (PreflightItem("task checks", "pass", "planned.py starts at Crowd"),)
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, stopped_because=FRAME_MARKER,
                                preflight=dataclasses.replace(starting, items=again,
                                                              start_block="Crowd")))
    _marker_shown(page)
    page.locator("#preflight", has_text="planned.py starts at Crowd").wait_for()
    kept = page.is_checked('input[data-pairing="2"]')
    page.click('[data-cmd="check"]')
    rig.wait_for(lambda: len(_checks(rig)) == before + 2)
    page.select_option("#start-block", "Alone")
    rig.wait_for(lambda: len(_checks(rig)) == before + 3)
    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: any(isinstance(seen, StartRun) for seen in rig.dispatch.seen))

    picked, again, first = _checks(rig)[before:]
    (start,) = [seen for seen in rig.dispatch.seen if isinstance(seen, StartRun)]
    assert (picked.task, picked.plan, picked.start_block) == ("planned.py", "train", "Crowd")
    assert (again.plan, again.start_block) == ("train", "Crowd")
    assert (first.plan, first.start_block) == ("train", None)
    assert kept is True
    assert (start.start_block, start.values) == (None, {"pairings": 3})


#: The trainer's panel's run (the pop-out search build's Task 7): a confirmed progression in
#: Fade-in, its staircase on the distractors' luminance, two of four pairings pooled, the bar to
#: move up met and the pool's widening with it, one prompt.
_UP = Suggestion(7, "up", "Fade-in", "Crowd", 41, 50, True)
_WIDEN = Suggestion(8, "widen", "Fade-in", None, 41, 50, True)
_TRAINING = dict(
    plan="train", block="Fade-in", next_block="Crowd",
    staircase=StaircaseRow("distractor_luminance", (0.25, 0.5, 0.75, 1.0), 2, False, 3, 1),
    pool=Pooled("pairings", ("blue>red", "red>blue", "purple>red", "red>purple"), 5),
    suggestion=_UP, widen=_WIDEN)


def test_a_suggestion_is_answered_from_the_trainers_panel(rig):
    """The pop-out search build's Task 7 (its design §3.5; the PI's sketch of the trainer's screen):
    *Move up* sends `next_block` naming the suggestion it confirms and *Hold* `decline` naming it;
    *lock at* holds the staircase's setting at its level, a person's `set`; the widening's picker
    keeps a tick across a frame that redraws the panel, sends nothing with none ticked, and *add*
    sends the pool's value now plus the pairings ticked; *Move back* sends `back_block` naming its
    suggestion. Each as the member signed in. Run in Chromium, and in WebKit (`WLX_BROWSER=webkit`),
    the engine of the PI's Safari."""
    rig.hub.offer(frame(**_TRAINING))
    page = rig.browser_page()
    _sign_in(page)
    # The trainer's panel is the Training tab's since the console settings build's Task 10 (its
    # design's §8).
    page.click('label[for="t-training"]')

    page.click('#rt-train [data-cmd="confirm"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 1)
    page.click('#rt-train [data-cmd="decline"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    page.click('#rt-train [data-cmd="lock"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 3)
    page.click('#rt-train [data-cmd="widen"]')
    page.locator("#sent", has_text="tick a pairing to add first").wait_for()
    page.check('#rt-train input[data-widen="8"]')
    # A frame redrawing the panel, as the next boundary's does with its bar's numbers moved.
    rig.hub.offer(frame(**{**_TRAINING, "suggestion": dataclasses.replace(_UP, correct=42)},
                        duration_warning=FRAME_MARKER))
    page.locator("#banners", has_text=FRAME_MARKER).wait_for(state="attached")
    page.locator("#rt-train", has_text="42 of the last 50").wait_for()
    kept = page.is_checked('#rt-train input[data-widen="8"]')
    page.click('#rt-train [data-cmd="widen"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 4)
    rig.hub.offer(frame(**{**_TRAINING, "widen": None, "suggestion": Suggestion(
        9, "back", "Fade-in", "Alone", 22, 50, False)}))
    page.locator('#rt-train [data-cmd="confirm"][data-move="back_block"]').wait_for()
    page.click('#rt-train [data-cmd="confirm"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 5)

    up, hold, lock, widened, back = rig.dispatch.seen
    assert (type(up), up.suggestion, up.by.name) == (NextBlock, 7, "Jake Westerberg")
    assert (type(hold), hold.suggestion, hold.by.name) == (Decline, 7, "Jake Westerberg")
    assert (type(lock), lock.name, lock.value) == (SetParameter, "distractor_luminance", 0.75)
    assert kept is True
    assert (type(widened), widened.name, widened.value) == (SetParameter, "pairings", 13)
    assert (type(back), back.suggestion) == (BackBlock, 9)


def test_freezing_from_the_training_tab_sends_shaping(rig):
    """**The training switch, from its own tab** (the console settings design's §8; the PI,
    2026-11-16: "a whole different tab ... easily toggleable"): the Runtime tab's one line names the
    switch and opens the Training tab; there *frozen* sends `shaping` `frozen` as the member signed
    in, staged to the next trial; and once the rig says it is frozen the switch shows it pressed,
    *full task* grayed where the plan declares none. Run in Chromium, and in WebKit
    (`WLX_BROWSER=webkit`), the engine of the PI's Safari."""
    rig.hub.offer(frame(**_TRAINING, shaping="on", full_task=True))
    page = rig.browser_page()
    _sign_in(page)

    page.locator("#rt-shaping", has_text="training on · stage Fade-in").wait_for()
    page.click('#rt-shaping label[for="t-training"]')
    opened = page.is_checked("#t-training")
    page.click('#shaping [data-cmd="shaping"][data-position="frozen"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 1)
    rig.hub.offer(frame(**_TRAINING, shaping="frozen", full_task=False))
    page.locator('#shaping [data-position="frozen"][aria-pressed="true"]').wait_for()
    page.locator('#shaping [data-position="full"][disabled]').wait_for(state="attached")
    page.locator("#rt-shaping", has_text="training frozen").wait_for(state="attached")

    (switched,) = rig.dispatch.seen
    assert opened is True
    assert (type(switched), switched.position, switched.by.name) == (
        Shaping, "frozen", "Jake Westerberg")


def test_the_pairings_are_picked_by_their_colors_names_at_the_start_and_on_the_panel(rig):
    """The pop-out search build's final fixes, 2 (Task 9's report: the trainer saw "pairing 1" to
    "pairing 12"): a pool whose looks are color-set lights names each pairing by its colors, the
    odd one's first, in the rig's own words (`task.Pool.named`). The trainer finds a pairing by
    those words -- each box's label, as a screen reader reads it -- ticks it at the run's start,
    which sends it among the run's values, and adds another at the panel's widening, which sends
    the pool's value now plus it. Run in Chromium, and in WebKit (`WLX_BROWSER=webkit`)."""
    from pathlib import Path

    from wl_xcon.photometry import ColorSet, ColorSetLight
    from wl_xcon.task import Disc, P, Pool

    isohue = ColorSet.load(Path(__file__).parent / "fixtures" / "isohue.json")
    disc = {(color, fraction): Disc(size=1.0, color=ColorSetLight(isohue, color, fraction))
            for color in isohue.colors for fraction in (1.0, P("distractor_fraction"))}
    pool = Pool("pairings", tuple(
        (disc[odd, 1.0], disc[among, P("distractor_fraction")])
        for odd, among in (("blue", "red"), ("red", "blue"), ("purple", "red"))),
        odd="odd_color", distractor="distractor_color")
    names = tuple(pool.named(at) for at in range(len(pool.choices)))
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _preselected(rig, page)
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, preflight=Preflight(
        "planned.py", PASSING, plan="train", plans=("train", "test"),
        stages=(StageRow("Alone"), StageRow("Crowd")), pool=PoolRow("pairings", names, 1))))
    page.click('label[for="t-setup"]')

    page.get_by_label("pairing red among blue", exact=True).check()
    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: any(isinstance(seen, StartRun) for seen in rig.dispatch.seen))
    rig.hub.offer(frame(**{**_TRAINING, "suggestion": None,
                           "pool": Pooled("pairings", names, 3)}))
    # The trainer's panel is the Training tab's since the console settings build's Task 10.
    page.click('label[for="t-training"]')
    page.locator("#rt-train", has_text="pairings on blue among red, red among blue").wait_for()
    page.get_by_label("add pairing purple among red", exact=True).check()
    page.click('#rt-train [data-cmd="widen"]')
    rig.wait_for(lambda: any(isinstance(seen, SetParameter) for seen in rig.dispatch.seen))

    assert names == ("blue among red", "red among blue", "purple among red")
    (start,) = [seen for seen in rig.dispatch.seen if isinstance(seen, StartRun)]
    (widened,) = [seen for seen in rig.dispatch.seen if isinstance(seen, SetParameter)]
    assert start.values == {"pairings": 3}
    assert (widened.name, widened.value) == ("pairings", 7)


class _BoxRig:
    """The rig PC's own page: http on loopback, no wl.works sign-in, the operator named in the
    page's own storage (b3a-2)."""

    def __init__(self, browser) -> None:
        self.dispatch = _Dispatch()
        self.hub = Hub(steady=_Clock(), endpoint=ENDPOINT)
        port = int(free_endpoints(1)[0].rsplit(":", 1)[1])
        self.server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(
            self.hub, token=TOKEN, stale_after_s=30.0, dispatch=self.dispatch))
        self._thread = threading.Thread(target=self.server.serve_forever,
                                        kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        self._context = browser.new_context()
        self._context.add_init_script(
            "window.localStorage.setItem('wlx-console-name', 'Box Op')")
        self.page = _Opening(self._context.new_page())
        self.page.set_default_timeout(WAIT_S * 1000)
        self.url = f"http://127.0.0.1:{port}/"

    def wait_for(self, predicate, seconds: float = WAIT_S) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(0.05)
        pytest.fail(f"timed out after {seconds:g} s waiting for a condition")

    def close(self) -> None:
        for step in (self._context.close, self.server.shutdown, self.server.server_close,
                     self.hub.close):
            try:
                step()
            except Exception:
                pass


@pytest.fixture
def box():
    with browser() as launched:
        made = _BoxRig(launched)
        try:
            yield made
        finally:
            made.close()


def test_the_rig_pcs_own_page_preselects_the_first_plan_and_keeps_a_plain_choice(box):
    """The task's first review, fix round 2: the rig PC's page has no wl.works sign-in, so
    "signed in" was never true there and the preselection was never armed. It is armed where the
    page can send; the operator's own plain choice then stands."""
    box.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    box.page.goto(box.url)
    box.page.wait_for_selector('[data-cmd="check"]:not([disabled])')
    box.page.click('[data-cmd="check"]')
    box.wait_for(lambda: len(_checks(box)) == 1)
    box.hub.offer(_plans_of(None))
    box.wait_for(lambda: len(_checks(box)) == 2)
    box.hub.offer(_plans_of("train"))
    box.page.wait_for_selector('[data-cmd="start"][data-plan="train"]:not([disabled])')
    box.page.select_option("#plan-sel", "")
    box.wait_for(lambda: len(_checks(box)) == 3)
    box.hub.offer(_plans_of(None))
    box.page.wait_for_selector('[data-cmd="start"][data-plan=""]:not([disabled])')
    box.hub.offer(_plans_of(None, stopped_because=FRAME_MARKER))
    _marker_shown(box.page)

    assert [(check.task, check.plan) for check in _checks(box)] == [
        ("planned.py", None), ("planned.py", "train"), ("planned.py", None)]
    assert box.page.evaluate('document.getElementById("plan-sel").value') == ""


# --- a server fault reads to the page as a lost answer (XC-042's backstop answers 500) -----------

_REWARD_LOST = (
    "unknown: this page lost wlx serve's answer, so whether the reward was given is not known, "
    "and it was not sent again; check the session's fluid total before pressing again"
)


def _after_a_reward_press(rig, make_it_fail) -> tuple[str, str, bool, bool]:
    """Press *give reward* with `make_it_fail(page)` in place; what the page says, in what class,
    whether the button is held, and whether the server was handed the command."""
    rig.hub.offer(frame(paused_at=1_700_000_030.0))
    page = rig.browser_page()
    _sign_in(page)
    rig.wait_for(lambda: not page.is_disabled(REWARD))
    make_it_fail(page)
    page.click(REWARD)
    rig.wait_for(lambda: page.evaluate("document.getElementById('sent').textContent") != "sending…")
    time.sleep(0.5)  # housekeeping: room for the line and the button to settle
    return (page.inner_text("#sent"), page.get_attribute("#sent", "class"),
            page.is_disabled(REWARD), bool(_rewards(rig)))


def test_a_reward_the_server_faulted_on_says_what_a_lost_answer_says(rig):
    """C1 of cli-refusals' review: at bcd2013 an answer the page lost to a server fault told the
    trainer the reward is unknown; the JSON 500 left the line blank."""
    rig.dispatch.raises = True
    said, klass, held, handed = _after_a_reward_press(rig, lambda page: None)

    assert handed, "the server was handed the reward before it faulted"
    assert said == _REWARD_LOST
    assert "crit" in klass


def test_a_reward_the_server_faulted_on_leaves_the_button_as_a_lost_answer_does(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    with browser() as launched:
        lost = _Rig(tmp_path / "a", launched)
        try:
            lost_said = _after_a_reward_press(
                lost, lambda page: page.route("**/commands", lambda route: route.abort()))
        finally:
            lost.close()
        faulted = _Rig(tmp_path / "b", launched)
        try:
            faulted.dispatch.raises = True
            faulted_said = _after_a_reward_press(faulted, lambda page: None)
        finally:
            faulted.close()

    assert faulted_said[:3] == lost_said[:3]


def test_a_whoami_the_server_faulted_on_keeps_the_sign_in_and_asks_again(rig, monkeypatch):
    """I2: a rig that faulted is a rig that could not confirm, as one out of reach is."""
    page = rig.browser_page()
    _sign_in(page)

    def fault(*args, **kwargs):
        # An answer without a member: the handler raises reading it, after the request's body
        # was read, so the 500 reaches the page whole (a raise before that resets the
        # connection, which the page already read as a lost answer).
        return SimpleNamespace(expires_at=0)

    monkeypatch.setattr(rig.checker, "check", fault)
    page.reload()
    page.wait_for_selector("#sent:has-text('has not confirmed')")
    assert page.inner_text("#sent") == UNCONFIRMED
    assert _has_signin(page), "the sign-in is kept"
    assert "not signed in" not in page.inner_text("#sent")


# --- the rig's own 5xx answers carry a `said` and are shown as they were (fix round 2, C2) --------

_NO_ACK = (
    "not delivered: the rig did not acknowledge it within 5 s. It may still be applied at the "
    "rig's next trial boundary"
)


@pytest.mark.parametrize("answer", [
    pytest.param(serve.BUSY, id="busy-503"),
    pytest.param(serve.REWARD_UNKNOWN, id="reward-unknown-504"),
    pytest.param(serve.not_delivered("the rig is not connected; no reward was given"),
                 id="reward-not-delivered-504"),
])
def test_a_reward_answered_by_the_rig_with_a_5xx_shows_the_rigs_own_sentence(rig, answer):
    """At bcd2013 the page showed the answer's `said`, whatever the status: the PI's 2026-09-28
    line between 'not delivered' and 'unknown' on a reward is the rig's, not the page's."""
    rig.dispatch.answers = answer
    said, klass, _, handed = _after_a_reward_press(rig, lambda page: None)

    assert handed
    assert said == answer[1]["said"]
    assert "crit" in klass


def test_a_next_block_the_rig_may_still_apply_says_so(rig):
    """The worst case of reading every 5xx as lost: 'it may still be applied at the next trial
    boundary' became 'could not reach wlx serve', which invites a second press."""
    answer = serve.not_delivered(_NO_ACK[len("not delivered: "):])
    rig.dispatch.answers = answer
    rig.hub.offer(frame(plan="train", block="easy", next_block="hard"))
    page = rig.browser_page()
    _sign_in(page)
    page.wait_for_selector('[data-cmd="next_block"]', state="attached")
    page.click('[data-cmd="next_block"]')
    page.wait_for_selector("#sent:has-text('may still be applied')")

    assert page.inner_text("#sent") == answer[1]["said"]


def test_hand_back_a_range_and_revert_send_their_bodies(rig):
    """Engine build C3 (the PI, 2026-10-30, Q7a: "Yes, a 'hand back' button"; Q7b: "Yes, range
    changes live"; TSK-43, "Yes, with revert"): *hand back* on a card a person holds sends its
    setting's name, the box's Apply the numbers of the card's draw a person changed, by name, and
    *revert to this* its moment's change id, each reaching the rig as the signed-in member's.
    Rewritten for the console interface rework's Task 6: *change the range* is gone, the box's
    Apply its one send. Through the wire, in a real browser."""
    from wl_xcon.link import HandBack, MomentRow, ParamRow, Revert, SetRange, decode, encode

    rows = (
        ParamRow("fix_hold", "s", 0.1, 1.0, 0.4, False, None, "person", ("near", "far")),
        ParamRow("wait", "s", 0.5, 2.0, None, False, None, "draw", (),
                 "uniform from 0.75 s to 1.25 s", {"low": 0.75, "high": 1.25}),
    )
    moments = (MomentRow(3, 1_700_000_030.0, "fix_hold 0.30 → 0.40", ("fix_hold → 0.30",)),
               MomentRow(0, 1_700_000_000.0, "the run's start", ("fix_hold → 0.30",)))
    rig.hub.offer(decode(encode(frame(params=rows, moments=moments))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)

    page.click('[data-cmd="hand_back"][data-name="fix_hold"]')
    rig.wait_for(lambda: rig.dispatch.seen)
    page.fill('#params input[data-number="high"]', "1.5")
    page.click('#params [data-apply="wait"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    page.click('#moments [data-cmd="revert"][data-change="3"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 3)

    handed, ranged, reverted = rig.dispatch.seen
    member = "Jake Westerberg"
    assert (type(handed), handed.name, handed.by.name) == (HandBack, "fix_hold", member)
    assert (type(ranged), ranged.name, ranged.numbers, ranged.by.name) == (
        SetRange, "wait", {"high": 1.5}, member)
    assert (type(reverted), reverted.change, reverted.by.name) == (Revert, 3, member)


def test_a_range_with_nothing_changed_or_a_word_for_a_number_is_not_sent(rig):
    """The page's own refusals of a range, each said and nothing sent, as a setting's are: a
    range none of whose numbers was changed -- `0.750` is the 0.75 shown -- is no draft at all,
    which would record a change that changed nothing, and a number that is not one is *cannot
    send*, its Apply off. Rewritten for the console interface rework's Task 6: the box's status
    line says it, where `#sent` did for *change the range*."""
    from wl_xcon.link import ParamRow, decode, encode

    row = ParamRow("wait", "s", 0.5, 2.0, None, False, None, "draw", (),
                   "uniform from 0.75 s to 1.25 s", {"low": 0.75, "high": 1.25})
    rig.hub.offer(decode(encode(frame(params=(row,)))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)

    page.fill('#params input[data-number="low"]', "0.750")
    assert "draft" not in _classes(page, "wait") and _bar(page) is None
    assert not page.is_visible('#params [data-apply="wait"]')
    page.fill('#params input[data-number="high"]', "soon")
    assert _say(page, "wait") == "cannot send · wait's high needs a number"
    assert page.is_disabled('#params [data-apply="wait"]')
    page.press('#params input[data-number="high"]', "Enter")
    time.sleep(0.3)  # housekeeping: room for a wrong send to arrive

    assert rig.dispatch.seen == []


def test_a_double_click_on_hand_back_change_the_range_or_revert_is_one_act(rig):
    """Each of the three is held as *clear one* is (the engine C2a plan's Task 9 fix round,
    Important 1): a double click, or two quick clicks, sends one command, never two -- a second
    hand-back the rig would refuse, a second range or revert it would record again. Rewritten for
    the console interface rework's Task 6: the range goes by the box's Apply, which is off while
    its act is out."""
    from wl_xcon.link import HandBack, MomentRow, ParamRow, Revert, SetRange, decode, encode

    rows = (
        ParamRow("fix_hold", "s", 0.1, 1.0, 0.4, False, None, "person", ("near",)),
        ParamRow("wait", "s", 0.5, 2.0, None, False, None, "draw", (),
                 "uniform from 0.75 s to 1.25 s", {"low": 0.75, "high": 1.25}),
    )
    rig.hub.offer(decode(encode(frame(params=rows, moments=(
        MomentRow(0, 1_700_000_000.0, "the run's start", ("fix_hold → 0.30",)),)))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)

    page.dblclick('[data-cmd="hand_back"][data-name="fix_hold"]')
    rig.wait_for(lambda: rig.dispatch.seen)
    page.fill('#params input[data-number="high"]', "1.5")
    page.dblclick('#params [data-apply="wait"]', force=True)
    rig.wait_for(lambda: len(rig.dispatch.seen) >= 2)
    page.dblclick('#moments [data-cmd="revert"][data-change="0"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) >= 3)
    time.sleep(0.5)  # housekeeping: room for a wrong second send to arrive

    assert [type(seen) for seen in rig.dispatch.seen] == [HandBack, SetRange, Revert]


def test_a_range_typed_while_a_frame_arrives_is_still_sent_after_the_field_is_left(rig):
    """Fix round 1 of the C3 plan's Task 18 (review, Important 1): a person types a range's number,
    a frame that changes the cards arrives, and the field is left before the send is pressed -- in
    WebKit, Safari's engine, pressing a button does not focus it, so the press itself leaves the
    field. Rewritten for the console interface rework's Task 6 (the per-box rule): the frame is no
    longer held for the tab -- the other box shows it at once -- and the box typed in keeps its
    draft and its nodes, so its Apply sends the number typed."""
    from wl_xcon.link import ParamRow, SetRange, decode, encode

    def rows(hold):
        return (
            ParamRow("fix_hold", "s", 0.1, 1.0, hold, False, None, "run"),
            ParamRow("wait", "s", 0.5, 2.0, None, False, None, "draw", (),
                     "uniform from 0.75 s to 1.25 s", {"low": 0.75, "high": 1.25}),
        )

    rig.hub.offer(decode(encode(frame(params=rows(0.3)))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)

    page.fill('#params input[data-number="high"]', "1.5")
    _offer(rig, 41, params=rows(0.4))
    _arrived(page, 41)
    rig.wait_for(lambda: _head(page, "fix_hold") == "0.40 s")  # the other box follows the frame
    assert page.input_value('#params input[data-number="high"]') == "1.5"
    page.evaluate("document.activeElement.blur()")
    time.sleep(0.3)  # housekeeping: the focus-out's release runs on a timer
    page.click('#params [data-apply="wait"]')
    rig.wait_for(lambda: rig.dispatch.seen)

    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.numbers) == (SetRange, "wait", {"high": 1.5})
    assert not page.inner_text("#sent").startswith("not sent")
    assert page.inner_text("#sent") != ""


def test_a_card_updates_once_a_hand_back_or_a_range_has_applied(rig):
    """Fix round 1 of the C3 plan's Task 18 (review, Important 2): Chromium focuses a button it
    clicks, and the page held every parameter frame while anything inside the cards had focus, so
    after *hand back* or a range's send the card went on saying a person held the setting, with a
    live *hand back*, after the rig had applied it. A focused button keeps nothing; the boxes show
    the applied hand-back and the applied range. Rewritten for the console interface rework's
    Task 6: the range goes by its box's Apply, and its box keeps its act's numbers until the frame
    shows them in force."""
    from wl_xcon.link import HandBack, ParamRow, SetRange, decode, encode

    held = (ParamRow("fix_hold", "s", 0.1, 1.0, 0.4, False, None, "person", ("near",)),
            ParamRow("wait", "s", 0.5, 2.0, None, False, None, "draw", (),
                     "uniform from 0.75 s to 1.25 s", {"low": 0.75, "high": 1.25}))
    rig.hub.offer(decode(encode(frame(params=held))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)

    page.click('[data-cmd="hand_back"][data-name="fix_hold"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 1)
    page.fill('#params input[data-number="high"]', "1.5")
    page.click('#params [data-apply="wait"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    applied = (ParamRow("fix_hold", "s", 0.1, 1.0, 0.3, False, None, "conditions", ("near",)),
               ParamRow("wait", "s", 0.5, 2.0, None, False, None, "range", (),
                        "uniform from 0.75 s to 1.5 s", {"low": 0.75, "high": 1.5}))
    rig.hub.offer(decode(encode(frame(params=applied))))

    # `text_content`: the editor shows one box (the summary and editor design of 2026-11-19), and
    # `inner_text` reads no box it hides.
    rig.wait_for(lambda: "set or drawn by its conditions" in page.text_content("#params")
                 and page.input_value('#params input[data-number="high"]') == "1.5"
                 and _say(page, "wait") != "sending…")
    assert [type(seen) for seen in rig.dispatch.seen] == [HandBack, SetRange]
    assert 'data-cmd="hand_back"' not in page.inner_html("#params")
    assert "draft" not in _classes(page, "wait")


def _offer(rig, trial, **fields) -> None:
    """Offer the page a frame of `fields` marked as trial `trial`. The header's trial number is a
    pane no press and no typed number holds, so `_arrived` can wait on it (the final whole-branch
    review of engine build C3, Minor 2): a test that only slept before saying a frame was held
    passed, under load, on a frame that had not yet come."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(frame(trial_index=trial, **fields))))


def _arrived(page, trial) -> None:
    """Wait until the frame marked `trial` (`_offer`) has reached the page. One frame's panes are
    all swapped in, or held, by one handler, so the held panes have had it too."""
    page.wait_for_selector(f'#head-id [data-trial="{trial}"]', state="attached")


def _range_rows(hold=0.3):
    from wl_xcon.link import ParamRow

    return (
        ParamRow("fix_hold", "s", 0.1, 1.0, hold, False, None, "run"),
        ParamRow("wait", "s", 0.5, 2.0, None, False, None, "draw", (),
                 "uniform from 0.75 s to 1.25 s", {"low": 0.75, "high": 1.25}),
    )


def test_a_range_typed_and_left_unsent_says_not_sent_and_the_boxes_follow_the_frame(rig):
    """Was `test_a_range_typed_and_left_unsent_says_the_cards_wait_for_it` (fix round 2 of the C3
    plan's Task 18, New Breakage 1: never a silent freeze of the cards). Rewritten for the console
    interface rework's Task 6, whose per-box rule replaces the freeze: a number typed into a range
    and walked away from is a draft its box says is *not sent*, Apply live, while every other box
    follows the frame at once; put back, the draft goes."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(frame(params=_range_rows(0.3)))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)
    page.fill('#params input[data-number="high"]', "1.5")
    page.mouse.click(2, 2)  # a neutral spot: the field loses focus
    _offer(rig, 41, params=_range_rows(0.4))

    rig.wait_for(lambda: _head(page, "fix_hold") == "0.40 s")
    assert _say(page, "wait") == "not sent" and page.is_visible('#params [data-apply="wait"]')
    assert page.input_value('#params input[data-number="high"]') == "1.5"
    assert _bar(page) == "1 edit not sent: wait"

    page.fill('#params input[data-number="high"]', "1.25")
    assert "draft" not in _classes(page, "wait") and _bar(page) is None


def test_a_range_typed_as_the_same_number_does_not_hold_the_cards(rig):
    """Fix round 2 (New Breakage 1): "1.250" over 1.25 is the number in force, as the rig reads
    it, so it is no draft (the console interface rework's Task 6: "a draft equal to what is in
    force is no draft"): its box says nothing is waiting to be sent, and the boxes follow the next
    frame."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(frame(params=_range_rows(0.3)))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)
    page.fill('#params input[data-number="high"]', "1.250")
    page.mouse.click(2, 2)
    rig.hub.offer(decode(encode(frame(params=_range_rows(0.4)))))

    rig.wait_for(lambda: "0.40" in page.text_content("#params"))
    assert "draft" not in _classes(page, "wait") and _bar(page) is None


def test_a_range_press_the_rig_did_not_take_can_be_sent_again(rig):
    """Fix round 2 (New Breakage 2): the typed numbers count as sent only when the answer says
    "sent". After "not delivered" the box has its draft back, saying why, and the same Apply
    sends it again. Rewritten for the console interface rework's Task 6: the box's Apply for *change
    the range*, its status line for `#sent`."""
    from wl_xcon.link import SetRange, decode, encode
    from wl_xcon import serve

    rig.hub.offer(decode(encode(frame(params=_range_rows()))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)
    rig.dispatch.answers = serve.not_delivered("the rig is not connected")
    page.fill('#params input[data-number="high"]', "1.5")
    page.click('#params [data-apply="wait"]')
    _says(rig, page, "wait", "not sent · not delivered", start=True)
    assert not page.is_disabled('#params [data-apply="wait"]')
    rig.dispatch.answers = None
    page.click('#params [data-apply="wait"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)

    assert [seen.numbers for seen in rig.dispatch.seen] == [{"high": 1.5}, {"high": 1.5}]
    assert [type(seen) for seen in rig.dispatch.seen] == [SetRange, SetRange]


def test_a_press_is_not_lost_when_a_frame_lands_between_the_mouse_down_and_up(rig):
    """Fix round 2 (New Breakage 3): the cards and the moments pane are held while a pointer is
    down inside them, so a frame that changes them mid-press does not replace the button under the
    mouse (WebKit never focused it; Chromium's focus no longer holds the cards). Both presses
    arrive."""
    from wl_xcon.link import HandBack, MomentRow, ParamRow, Revert

    def offer(trial, hold, moments):
        rows = (ParamRow("fix_hold", "s", 0.1, 1.0, 0.4, False, None, "person", ("near",)),
                ParamRow("gain", "", None, None, hold, False, None, "run"))
        _offer(rig, trial, params=rows, moments=moments)

    first = (MomentRow(3, 1_700_000_030.0, "fix_hold 0.30 → 0.40", ("fix_hold → 0.30",)),)
    offer(40, 2.0, first)
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)

    page.hover('[data-cmd="hand_back"][data-name="fix_hold"]')
    page.mouse.down()
    offer(41, 3.0, first)
    _arrived(page, 41)
    assert "2.00" in page.text_content("#params")  # held under the press
    page.mouse.up()
    rig.wait_for(lambda: len(rig.dispatch.seen) == 1)

    page.hover('#moments [data-cmd="revert"][data-change="3"]')
    page.mouse.down()
    offer(42, 3.0, (MomentRow(5, 1_700_000_090.0, "gain 3.00 → 4.00", ("gain → 4.00",)),) + first)
    _arrived(page, 42)
    assert "gain 3.00 → 4.00" not in page.inner_text("#moments")  # held under the press
    page.mouse.up()
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)

    assert [type(seen) for seen in rig.dispatch.seen] == [HandBack, Revert]
    assert rig.dispatch.seen[1].change == 3


def _gain_rows(gain):
    from wl_xcon.link import ParamRow

    return (ParamRow("fix_hold", "s", 0.1, 1.0, 0.4, False, None, "person", ("near",)),
            ParamRow("gain", "", None, None, gain, False, None, "run"))


def _moment(change, said):
    from wl_xcon.link import MomentRow

    return MomentRow(change, 1_700_000_000.0 + change, said, (said + " back",))


def test_an_older_held_frame_never_replaces_a_newer_one_after_a_press_expires(rig):
    """Fix round 3 of the C3 plan's Task 18 (re-review 2, New Breakage 1): a press that expired
    without a release held a frame (gain 3.00, a moment); the next frame (4.00, a newer moment)
    was shown, yet the older stayed in the held copy and the next release wrote it back over the
    newer, in the cards and the moments pane alike. A frame shown clears the held copy. The page's
    clock is set by hand here so that the press has expired and no timer has run."""
    from wl_xcon.link import decode, encode

    first, second = _moment(3, "fix_hold 0.30 to 0.40"), _moment(5, "gain 3.00 to 4.00")
    rig.hub.offer(decode(encode(frame(params=_gain_rows(2.0), moments=(first,)))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)
    page.evaluate("window.__t = performance.now(); performance.now = function () { return window.__t; };")

    page.hover('[data-cmd="hand_back"][data-name="fix_hold"]')
    page.mouse.down()
    _offer(rig, 41, params=_gain_rows(3.0), moments=(_moment(4, "gain 2.00 to 3.00"), first))
    _arrived(page, 41)
    assert "2.00" in page.text_content("#params") and "gain 2.00" not in page.inner_text("#moments")
    page.evaluate("window.__t += 10001")
    _offer(rig, 42, params=_gain_rows(4.0), moments=(second, first))
    rig.wait_for(lambda: "4.00" in page.text_content("#params"))
    # The focus-out's release runs on a timer of 0 ms; this returns once a later one has run.
    page.evaluate("() => { document.dispatchEvent(new Event('focusout'));"
                  " return new Promise(function (done) { setTimeout(done, 50); }); }")

    assert "4.00" in page.text_content("#params") and "3.00" not in page.text_content("#params")
    assert "gain 3.00 to 4.00" in page.inner_text("#moments")


def test_a_press_the_page_never_sees_end_shows_the_held_frame(rig):
    """Fix round 3 (New Breakage 1): a press ended by the window losing focus shows the held frame
    at once, and one whose release the page never sees (outside the window) shows it when the
    ten seconds it may hold the cards are up -- the cards are not left stale."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(frame(params=_gain_rows(2.0)))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)

    page.hover('[data-cmd="hand_back"][data-name="fix_hold"]')
    page.mouse.down()
    _offer(rig, 41, params=_gain_rows(3.0))
    _arrived(page, 41)
    assert "2.00" in page.text_content("#params")
    page.evaluate("window.dispatchEvent(new Event('blur'))")
    rig.wait_for(lambda: "3.00" in page.text_content("#params"), seconds=4)
    page.mouse.up()

    page.hover('[data-cmd="hand_back"][data-name="fix_hold"]')
    page.mouse.down()
    _offer(rig, 42, params=_gain_rows(4.0))
    _arrived(page, 42)
    assert "3.00" in page.text_content("#params")
    rig.wait_for(lambda: "4.00" in page.text_content("#params"), seconds=14)


def test_a_correction_typed_while_a_range_press_is_out_stays_to_be_sent(rig):
    """Fix round 3 (New Breakage 2): the rig answers a range at its next trial boundary. A number
    typed meanwhile (1.6 after 1.5 was sent) is not what was sent, so once the rig stages the
    first it is a draft over it, saying the first waits, and its Apply sends it. Rewritten for the
    console interface rework's Task 6: the box keeps its nodes while its act is out."""
    from wl_xcon.actor import Box
    from wl_xcon.link import SetRange, Staged, decode, encode

    rig.hub.offer(decode(encode(frame(params=_range_rows()))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)
    rig.dispatch.delay = 3.0
    page.fill('#params input[data-number="high"]', "1.5")
    page.click('#params [data-apply="wait"]')
    rig.wait_for(lambda: rig.dispatch.seen)
    page.fill('#params input[data-number="high"]', "1.6")
    assert _say(page, "wait") == "sending…"
    page.wait_for_selector("#sent:has-text('sent: test')", timeout=10000)
    rig.dispatch.delay = 0.0
    _offer(rig, 41, params=_range_rows(), staged=(Staged(
        "wait", "uniform from 0.75 s to 1.25 s", "uniform from 0.75 s to 1.5 s", Box("Jake Westerberg"),
        False, kind="range", cid=rig.dispatch.seen[-1].cid),))

    _says(rig, page, "wait", "not sent · range uniform from 0.75 s to 1.5 s is waiting")
    page.click('#params [data-apply="wait"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    assert [seen.numbers for seen in rig.dispatch.seen if isinstance(seen, SetRange)] == [
        {"high": 1.5}, {"high": 1.6}]


def test_a_second_apply_while_the_first_is_out_is_held_off_and_the_box_says_sending(rig):
    """Was `test_a_second_range_press_while_the_first_is_out_is_refused_and_said` (fix round 3, New
    Breakage 3: while a card's range is out and unanswered, a second press is not sent again).
    Rewritten for the console interface rework's Task 6: the box says *sending…* and its Apply is
    off while its act is out (the controls review's §2, rule 5), so a second press sends
    nothing."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(frame(params=_range_rows()))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)
    rig.dispatch.delay = 3.0
    page.fill('#params input[data-number="high"]', "1.5")
    page.click('#params [data-apply="wait"]')
    rig.wait_for(lambda: rig.dispatch.seen)
    time.sleep(1.3)  # housekeeping: past a double click's span
    assert _say(page, "wait") == "sending…"
    assert page.is_disabled('#params [data-apply="wait"]')
    page.click('#params [data-apply="wait"]', force=True)
    page.wait_for_selector("#sent:has-text('sent: test')", timeout=10000)

    assert len(rig.dispatch.seen) == 1


@pytest.mark.parametrize("ending", ["contextmenu", "dragstart", "middle"])
def test_a_press_a_menu_or_a_drag_takes_over_or_no_primary_press_leaves_the_cards_live(
        rig, ending):
    """The C3 plan's Task 18, its deferred minor (re-review 3, New Breakage 1; probes h1 to h3): a
    press on *hand back* holds the cards, and a card-changing frame that arrives under it is shown
    as soon as the press ends some way other than its pointer going up -- a context menu (on
    macOS a Control-click is button 0 and then `contextmenu`) or a drag taking it over -- and a
    press of any button but the primary holds nothing. Each frame shows within 4 s, where the
    hold would otherwise leave the cards stale until its 10 s expiry. The events are synthetic:
    a Control-click fires `contextmenu` only on macOS, and Playwright fires no `dragstart`."""
    _offer(rig, 40, params=_gain_rows(2.0))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)
    button = '[data-cmd="hand_back"][data-name="fix_hold"]'

    page.hover(button)
    page.mouse.down(button="middle" if ending == "middle" else "left")
    _offer(rig, 41, params=_gain_rows(3.0))
    _arrived(page, 41)
    if ending == "contextmenu":
        assert "2.00" in page.text_content("#params")  # held under the press
        page.evaluate("(b) => document.querySelector(b).dispatchEvent(new MouseEvent("
                      "'contextmenu', {bubbles: true, cancelable: true}))", button)
    elif ending == "dragstart":
        assert "2.00" in page.text_content("#params")  # held under the press
        page.evaluate("(b) => document.querySelector(b).dispatchEvent(new Event("
                      "'dragstart', {bubbles: true}))", button)

    rig.wait_for(lambda: "3.00" in page.text_content("#params"), seconds=4)
    page.mouse.up(button="middle" if ending == "middle" else "left")


def test_a_double_click_on_change_the_range_never_says_not_sent_while_the_rig_answers(rig):
    """The C3 plan's Task 18, its deferred minor (re-review 3, minor 2): the rig answers a range at
    its next trial boundary, and a double click's second press said in red "not sent: the range
    of wait is still being sent" until the answer came, though the range was sent. Rewritten for
    the console interface rework's Task 6, where the box's Apply sends the range: neither `#sent`
    nor the box's status line ever reads "not sent" -- each text shown is kept as it is shown --
    and one range is sent."""
    from wl_xcon.link import SetRange, decode, encode

    rig.hub.offer(decode(encode(frame(params=_range_rows()))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    _more(page)
    page.fill('#params input[data-number="high"]', "1.5")
    page.evaluate("""() => {
      window.__said = [];
      const keep = () => {
        window.__said.push(document.getElementById('sent').textContent);
        const say = document.querySelector('#params .box[data-card="wait"] > .status > .say');
        if (say) { window.__said.push(say.textContent); }
      };
      new MutationObserver(keep).observe(document.getElementById('sent'),
        {childList: true, characterData: true, subtree: true});
      new MutationObserver(keep).observe(document.getElementById('params'),
        {childList: true, characterData: true, subtree: true});
    }""")
    rig.dispatch.delay = 3.0
    page.dblclick('#params [data-apply="wait"]', force=True)
    page.wait_for_selector("#sent:has-text('sent: test')", timeout=10000)
    rig.dispatch.delay = 0.0

    said = page.evaluate("window.__said")
    # Before the press the box rightly says its draft is *not sent*; from the press on, never.
    assert "sending…" in said and "sent: test" in said
    after = said[said.index("sending…"):]
    assert [line for line in after if line.startswith("not sent")] == []
    assert [type(seen) for seen in rig.dispatch.seen] == [SetRange]


# --- A demo (demo mode §4.1-§4.6; its plan's Task 9) --------------------------------------------
#
# Two rigs. **A stand-in** (`_DemoBox`): the rig PC's own page over a real `wlx serve` handler
# whose steer is `_Steer`, which keeps each report as `parse_gaze` read it, and a hub offered a
# demo session's frame and a screen drawn by the real `demoscreen.Drawer`: for what the page sends
# and says. **A live demo** (`_LiveDemo`): a demo service in process over the real link
# (`tests/_demo.Demo`, its scripted pointer left out), `wlx serve` on its four endpoints, and the
# page at `#demo`, full-window, the person Playwright's mouse and keyboard: the pop-out played
# through the rig's own eye rules. Engine test material: the wall-clock pacing makes a trial run
# as a person's does, and no timing claim rests on it (CLAUDE.md).

#: A demo's session, as `wlx demo` names one.
DEMO_SESSION = "demo-20261114-120000"
#: The browser's window, as a person's might be: the full-window view letterboxes the drawing in it.
WINDOW = {"width": 1280, "height": 720}
#: How close the page's degrees must be to Python's at the same pixel: far under a pixel (about
#: 0.05° here), far over float rounding, and far under what an average pixels-per-degree would
#: be off by at the positions read (each test checks that it would be).
DEGREES_EXACT = 1e-3
#: **A hand's glide**: the mouse moved along a straight path for this many seconds, each move to
#: where the hand would be by then, as often as Playwright moves it (about once an animation frame
#: in Chromium, faster in WebKit), so every frame of the glide holds a move, as a mouse's events
#: do; the page reports one each frame, and the rig eases them into one path its saccade detector
#: sees whole. Found here: moves a fixed 15 ms apart left frames with none, the page sent no report
#: in them, and the eased path stopped between two, which the detector read as two saccades (a
#: correct answer scored a second look, an abort); and 24 moves a frame each took 0.4 s, a 20°/s
#: drift near the detector's threshold. Engine test material, claiming nothing about a hand.
GLIDE_S = 0.1
#: Between two moves of a glide, when Playwright returns at once: about a mouse's event interval.
GLIDE_STEP_S = 0.002
#: **A flick**, for an answer that must reach the rig as one saccade: the mouse moved at once, this
#: long after the page's last report, so the one report that carries the whole move is eased by
#: the rig over the time since the one before (`pointer.Source`), as `tests/_demo.py`'s scripted
#: pointer flicks. A glide reported a frame at a time is a saccade on a quiet machine, and split in
#: two under the suite's load until `pointer.EASE_SLACK_S` (2026-11-16, the build's review, I2,
#: whose glide test is `tests/test_pointer.py`'s, on an injected clock); a flick stays the answer
#: here, where the suite's load is on the wall clock. Engine test material.
FLICK_AFTER_S = 0.06


class _Steer:
    """What `Server.steer` would be (demo mode §4.5): each report and release, as `parse_gaze`
    read it, kept in order and answered `answer` (*sent* unless a test says otherwise; a release
    `RELEASED`), after `delay` seconds; and the most that were ever in flight at once."""

    def __init__(self) -> None:
        self.seen: list = []
        self.answer: tuple[int, dict] = (200, {"status": "sent", "said": serve.GAZE_SENT})
        self.delay = 0.0
        self.most = 0
        self._flying = 0
        self._lock = threading.Lock()

    def __call__(self, report):
        with self._lock:
            self._flying += 1
            self.most = max(self.most, self._flying)
        try:
            if self.delay:
                time.sleep(self.delay)
            self.seen.append(report)
            return serve.RELEASED if isinstance(report, GazeRelease) else self.answer
        finally:
            with self._lock:
                self._flying -= 1

    def reports(self) -> list:
        return [seen for seen in self.seen if isinstance(seen, GazeReport)]

    def releases(self) -> list:
        return [seen for seen in self.seen if isinstance(seen, GazeRelease)]


def _screen(geometry=DIRECT, *, session: str = DEMO_SESSION, keys=()) -> Drawn:
    """A demo's screen as `pointer.Drawing` publishes one: a fixation disc, on the test rig's
    direct view (its stand-in housings) or its stereoscope."""
    shown = {"fix": Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.5, color=Gray(40.0)))}
    return Drawn(
        schema=SCHEMA, phase="drawn", session_id=session, trial=0, frame=1,
        screen=screens.resolve(shown, {}, Trial(start="s", states=[]), geometry,
                               frame_period=1 / 240, frame=1, calibration=SRGB),
        windows=(), outlines=(), viewports=viewport.viewports(RIG, geometry),
        housings=tuple(geometry.housings), stand_in=geometry.view == "direct",
        mask_deg=geometry.mask_deg, keys=keys, vergence_half_deg=geometry.vergence_half_deg,
    )


class _DemoBox:
    """The rig PC's own page, steering a stand-in (`_Steer`): http on loopback, the operator named
    in the page's storage, a console with the demo's gaze endpoint."""

    def __init__(self, browser) -> None:
        self.dispatch = _Dispatch()
        self.steer = _Steer()
        self.hub = Hub(steady=_Clock(), endpoint=ENDPOINT, gaze=True)
        port = int(free_endpoints(1)[0].rsplit(":", 1)[1])
        self.server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(
            self.hub, token=TOKEN, stale_after_s=30.0, dispatch=self.dispatch, steer=self.steer))
        self._thread = threading.Thread(target=self.server.serve_forever,
                                        kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        self._context = browser.new_context(viewport=WINDOW)
        self._context.add_init_script("window.localStorage.setItem('wlx-console-name', 'Box Op')")
        # What the page's Content-Security-Policy refused, by directive: a demo's drawing needs
        # its `data:` images.
        self._context.add_init_script(
            "window.wlxBlocked = []; document.addEventListener('securitypolicyviolation',"
            " (e) => window.wlxBlocked.push(e.violatedDirective));")
        self.page = _Opening(self._context.new_page())
        self.page.set_default_timeout(WAIT_S * 1000)
        self.url = f"http://127.0.0.1:{port}/"

    def demo(self, geometry=DIRECT, *, keys=()) -> Drawn:
        """A demo session running, and its screen drawn and shown on the page."""
        shown = _screen(geometry, keys=keys)
        self.hub.offer(frame(demo=True, service=True, session_id=DEMO_SESSION))
        self.hub.offer_drawn(shown)
        return shown

    def wait_for(self, predicate, seconds: float = WAIT_S) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(0.05)
        pytest.fail(f"timed out after {seconds:g} s waiting for a condition")

    def close(self) -> None:
        for step in (self._context.close, self.server.shutdown, self.server.server_close,
                     self.hub.close):
            try:
                step()
            except Exception:
                pass


@pytest.fixture
def demo_box():
    with browser() as launched:
        made = _DemoBox(launched)
        try:
            yield made
        finally:
            made.close()


@pytest.fixture
def gaze_rig(tmp_path):
    """The https page of a rig whose console has the demo's gaze endpoint."""
    with browser() as launched:
        made = _Rig(tmp_path, launched, gaze=True)
        try:
            yield made
        finally:
            made.close()


_DRAWN = "#demo-drawing:not([hidden]) svg g.eye"


def _box_of(page, selector: str) -> dict:
    return page.locator(selector).bounding_box()


def _expected(page, svg_text: str):
    """**The pointer in degrees, computed by Python apart from the page's script**: the drawing's
    box as the browser laid it out, its viewBox fitted in it (`xMidYMid meet`, SVG's default), each
    eye's group placed by its own `transform` attribute and its `data-distance-cm`, and `geometry`'s
    rule, `atan(x_cm / D)` per axis (`demoscreen.degrees_of`). Returns `(to_degrees, to_pixels,
    linear)`: a client pixel's degrees and which eye, a position's client pixel in an eye, and what
    an average pixels-per-degree would say at a pixel -- the rule the PI retired, 2026-10-19."""
    root = ET.fromstring(svg_text)
    x0, y0, width, height = (float(v) for v in root.get("viewBox").split())
    eyes = []
    for group in root.findall("{http://www.w3.org/2000/svg}g[@class='eye']"):
        tx, ty = (float(v) for v in re.match(r"translate\(([^,]+),([^)]+)\)",
                                             group.get("transform")).groups())
        image = group.find("{http://www.w3.org/2000/svg}image[@class='frame']")
        left = tx + float(image.get("x"))
        eyes.append((group.get("data-eye"), tx, ty, float(group.get("data-distance-cm")),
                     left, left + float(image.get("width"))))
    box = page.evaluate(
        "(() => { const r = document.querySelector('#demo-drawing svg').getBoundingClientRect();"
        " return [r.left, r.top, r.width, r.height]; })()")
    scale = min(box[2] / width, box[3] / height)
    ox = box[0] + (box[2] - width * scale) / 2 - x0 * scale
    oy = box[1] + (box[3] - height * scale) / 2 - y0 * scale

    def eye_of(ux):
        return min(eyes, key=lambda e: 0.0 if e[4] <= ux <= e[5] else min(abs(ux - e[4]),
                                                                         abs(ux - e[5])))

    def to_degrees(px, py):
        ux, uy = (px - ox) / scale, (py - oy) / scale
        name, tx, ty, d, _, _ = eye_of(ux)
        x_cm, y_cm = ux - tx, ty - uy
        return name, (math.degrees(math.atan(x_cm / d)), math.degrees(math.atan(y_cm / d)))

    def to_pixels(name, x_deg, y_deg):
        _, tx, ty, d, _, _ = next(e for e in eyes if e[0] == name)
        x_cm, y_cm = d * math.tan(math.radians(x_deg)), d * math.tan(math.radians(y_deg))
        return ox + (x_cm + tx) * scale, oy + (ty - y_cm) * scale

    def linear(px, py):
        ux, uy = (px - ox) / scale, (py - oy) / scale
        _, tx, ty, d, _, _ = eye_of(ux)
        per_cm = math.degrees(1.0 / d)  # degrees per centimeter at the eye's straight-ahead point
        return (ux - tx) * per_cm, (ty - uy) * per_cm

    return to_degrees, to_pixels, linear


def _report_after(box, count: int, seconds: float = WAIT_S) -> GazeReport:
    """The latest report once two more than `count` have come: the pointer is still, so at least
    two reports a `GAZE_EVERY_MS` apart carry where it rests."""
    box.wait_for(lambda: len(box.steer.reports()) >= count + 2, seconds)
    return box.steer.reports()[-1]


@pytest.mark.parametrize("geometry", [DIRECT, STEREOSCOPE], ids=["direct", "stereoscope"])
def test_the_page_turns_the_pointer_into_degrees_as_python_does(demo_box, geometry):
    """§3.3, §4.4 (the PI, 2026-10-19: no average ppd): the page reports the pointer in degrees
    read from the drawing's own eye group, `atan(x_cm / D)` per axis, +y up, in the eye it is over
    -- the same number Python computes at that pixel from the layout, the transform and `D`, apart
    from the script, in the pane and in the full window's letterbox; off the drawing it reports
    `over` false. At each position read off-center, an average pixels-per-degree would be wrong by
    many times the tolerance, so the test tells the two rules apart."""
    page = demo_box.page
    page.goto(demo_box.url)
    shown = demo_box.demo(geometry)
    page.wait_for_selector(_DRAWN, state="attached")
    svg = demoscreen.render(shown)
    names = [vp.eye for vp in shown.viewports]
    targets = ([(names[0], 0.0, 0.0), (names[0], 12.0, -6.0), (names[0], -20.0, 8.0)]
               if len(names) == 1 else
               [("left", -10.0, 8.0), ("right", 11.0, -9.0), ("right", -9.0, 10.0)])
    for full in (False, True):
        if full:
            page.keyboard.press("f")
            page.wait_for_selector("#demo-pane.full", state="attached")
        to_degrees, to_pixels, linear = _expected(page, svg)
        for name, x_deg, y_deg in targets:
            px, py = (round(v) for v in to_pixels(name, x_deg, y_deg))
            count = len(demo_box.steer.reports())
            page.mouse.move(px, py)
            said = _report_after(demo_box, count)
            eye, (want_x, want_y) = to_degrees(px, py)
            assert eye == name and said.over is True, (full, name, x_deg, y_deg)
            assert abs(said.x - want_x) < DEGREES_EXACT and abs(said.y - want_y) < DEGREES_EXACT, (
                full, name, (x_deg, y_deg), (said.x, said.y), (want_x, want_y))
            assert abs(said.x - x_deg) < 0.2 and abs(said.y - y_deg) < 0.2, "a pixel's worth"
            if (x_deg, y_deg) != (0.0, 0.0):
                flat_x, flat_y = linear(px, py)
                assert max(abs(flat_x - said.x), abs(flat_y - said.y)) > 20 * DEGREES_EXACT
    # Off the drawing, in the full window's bar: gaze away, never a position; and out of the
    # window (as the browser says, which Playwright's mouse cannot leave): gaze away too.
    bar = _box_of(page, ".demo-bar")
    count = len(demo_box.steer.reports())
    page.mouse.move(bar["x"] + bar["width"] / 2, bar["y"] + bar["height"] / 2)
    said = _report_after(demo_box, count)
    assert (said.over, said.x, said.y) == (False, 0.0, 0.0)
    page.mouse.move(*(round(v) for v in to_pixels(names[0] if len(names) == 1 else "right",
                                                   1.0, 1.0)))
    _report_after(demo_box, len(demo_box.steer.reports()))
    assert demo_box.steer.reports()[-1].over is True
    page.evaluate("document.body.dispatchEvent(new MouseEvent('mouseout', {bubbles: true,"
                  " relatedTarget: null}))")
    assert _report_after(demo_box, len(demo_box.steer.reports())).over is False
    # The drawing's frames are images from `data:`, which the page's policy admits.
    assert page.evaluate("window.wlxBlocked") == []


def test_keys_do_nothing_while_typing_in_a_box(demo_box):
    """§4.6: the number keys and B are the demo's only over the drawing or in the full window, and
    never while typing in a box -- where P and M are not taken either. Over the drawing, out of a
    box, a key is held while down and counted once a press; B is held while down."""
    page = demo_box.page
    page.goto(demo_box.url)
    demo_box.demo(keys=("lever",))
    page.wait_for_selector(_DRAWN, state="attached")
    page.wait_for_selector("#demo-keys kbd:text-is('1')", state="attached")
    screen = _box_of(page, "#demo-drawing svg")
    page.mouse.move(screen["x"] + screen["width"] / 2, screen["y"] + screen["height"] / 2)
    demo_box.wait_for(lambda: len(demo_box.steer.reports()) >= 2)

    page.fill("#run-trials", "")  # focuses the box, empty
    for key in ("1", "b", "B", "9", "p", "m"):
        page.keyboard.press(key)
    page.keyboard.down("2")
    page.keyboard.down("b")
    said = _report_after(demo_box, len(demo_box.steer.reports()))
    page.keyboard.up("2")
    page.keyboard.up("b")
    assert (said.held, said.presses, said.b) == (0, (0,) * 9, False)
    assert page.input_value("#run-trials") == "1bB9pm2b", "the keys went to the box"
    assert not [seen for seen in demo_box.dispatch.seen if isinstance(seen, Pause)]

    page.evaluate("document.activeElement.blur()")
    page.mouse.move(screen["x"] + screen["width"] / 2, screen["y"] + screen["height"] / 2 + 1)
    page.keyboard.down("1")
    page.keyboard.down("b")
    held = _report_after(demo_box, len(demo_box.steer.reports()))
    page.keyboard.up("1")
    page.keyboard.up("b")
    let_go = _report_after(demo_box, len(demo_box.steer.reports()))
    assert (held.held, held.presses[0], held.b) == (1, 1, True)
    assert (let_go.held, let_go.presses[0], let_go.b) == (0, 1, False)

    # Off the drawing, the pane not full: a key is no demo's.
    page.mouse.move(5, 5)
    page.keyboard.press("1")
    off = _report_after(demo_box, len(demo_box.steer.reports()))
    assert off.over is False and off.presses[0] == 1

    # The mouse button, over the drawing: a touch while it is down (the click opens the full
    # window too).
    page.mouse.move(screen["x"] + screen["width"] / 2, screen["y"] + screen["height"] / 2)
    page.mouse.down()
    pressed = _report_after(demo_box, len(demo_box.steer.reports()))
    page.mouse.up()
    released = _report_after(demo_box, len(demo_box.steer.reports()))
    assert (pressed.button, released.button, released.over) == (True, False, True)


def test_a_page_says_steered_from_another_page_and_lets_go_on_escape_and_when_it_goes(demo_box):
    """§4.5: a report answered 409 *steered from another page* is said so; Escape lets go of the
    eye (`release`), and nothing more is sent until the pointer moves again; the page going away
    lets go too (`fetch` with `keepalive`). One report is in flight at a time, at most one an
    animation frame while the pointer moves."""
    page = demo_box.page
    page.goto(demo_box.url)
    demo_box.demo()
    page.wait_for_selector(_DRAWN, state="attached")
    screen = _box_of(page, "#demo-drawing svg")
    middle = (screen["x"] + screen["width"] / 2, screen["y"] + screen["height"] / 2)

    demo_box.steer.answer = serve.STEERED_ELSEWHERE
    page.mouse.move(*middle)
    page.wait_for_selector('#demo-pane[data-steer="elsewhere"]', state="attached")
    assert page.inner_text("#demo-steer").startswith("steered from another page")
    assert "warn" in page.get_attribute("#demo-steer", "class")

    demo_box.steer.answer = (200, {"status": "sent", "said": serve.GAZE_SENT})
    demo_box.steer.delay = 0.05
    for step in range(30):
        page.mouse.move(middle[0] + step, middle[1])
        time.sleep(0.005)
    page.wait_for_selector('#demo-pane[data-steer="steering"]', state="attached")
    assert demo_box.steer.most == 1, "one report in flight at a time"
    seqs = [report.seq for report in demo_box.steer.reports()]
    assert seqs == sorted(set(seqs)), "each report's seq rises"
    demo_box.steer.delay = 0.0
    # At most once an animation frame: moves every 2 ms for 0.3 s, the rig answering at once,
    # are at most a report a frame (60 a second, and a few for the frames' edges).
    before = len(demo_box.steer.reports())
    page.evaluate(
        "() => new Promise((done) => { const at = performance.now(); const tick = setInterval(() => {"
        " const t = performance.now() - at; document.dispatchEvent(new PointerEvent('pointermove',"
        " {clientX: %f + t / 10, clientY: %f, bubbles: true}));"
        " if (t > 300) { clearInterval(tick); done(); } }, 2); })" % middle)
    time.sleep(0.15)
    moved = len(demo_box.steer.reports()) - before
    assert 3 <= moved <= 0.45 * 60 + 4, moved

    page.keyboard.press("Escape")
    demo_box.wait_for(lambda: len(demo_box.steer.releases()) == 1)
    quiet = len(demo_box.steer.reports())
    time.sleep(0.4)
    assert len(demo_box.steer.reports()) <= quiet + 1, "nothing after Escape but one in flight"
    page.mouse.move(middle[0], middle[1] + 3)
    demo_box.wait_for(lambda: len(demo_box.steer.reports()) > quiet + 1)

    page.goto("about:blank")
    demo_box.wait_for(lambda: len(demo_box.steer.releases()) == 2)
    assert {release.page for release in demo_box.steer.releases()} == {
        demo_box.steer.reports()[0].page}


#: **The tab hidden, or shown again**, as the browser says it: `document.visibilityState` set and
#: `visibilitychange` sent, which is what a page sees when its tab goes behind another or comes back
#: (Playwright has no call that hides a page; this is the event the page listens for).
_VISIBILITY = (
    "(state) => { Object.defineProperty(document, 'visibilityState',"
    " {configurable: true, get: () => state});"
    " document.dispatchEvent(new Event('visibilitychange')); }")


def test_a_hidden_tab_lets_go_of_the_eye_and_steers_again_once_the_pointer_moves(demo_box):
    """The build's re-review, N1: a hidden tab's timers are throttled, not stopped, so a still
    pointer's reports would go on and let a trial through each boundary to end as tracker lost.
    **Hidden, the page lets go as Escape does** (`release`), and sends nothing more, its timer
    running or not; shown again, still nothing until the pointer moves on it, and then it steers."""
    page = demo_box.page
    page.goto(demo_box.url)
    demo_box.demo()
    page.wait_for_selector(_DRAWN, state="attached")
    screen = _box_of(page, "#demo-drawing svg")
    middle = (screen["x"] + screen["width"] / 2, screen["y"] + screen["height"] / 2)
    page.mouse.move(*middle)
    page.wait_for_selector('#demo-pane[data-steer="steering"]', state="attached")
    demo_box.wait_for(lambda: len(demo_box.steer.reports()) >= 3)

    page.evaluate(_VISIBILITY, "hidden")
    demo_box.wait_for(lambda: len(demo_box.steer.releases()) == 1)
    quiet = len(demo_box.steer.reports())
    time.sleep(0.5)  # five of the still pointer's report intervals (`GAZE_EVERY_MS`)
    assert len(demo_box.steer.reports()) <= quiet + 1, "nothing while hidden but one in flight"
    page.evaluate(_VISIBILITY, "visible")
    time.sleep(0.3)
    assert len(demo_box.steer.reports()) <= quiet + 1, "nothing shown again until it moves"
    page.mouse.move(middle[0], middle[1] + 3)
    demo_box.wait_for(lambda: len(demo_box.steer.reports()) > quiet + 1)
    page.wait_for_selector('#demo-pane[data-steer="steering"]', state="attached")
    assert len(demo_box.steer.releases()) == 1


def test_a_report_not_delivered_is_said_quietly_and_reports_go_on(demo_box):
    """Task 8's carried (a): a report answered 504 *not delivered* -- no rig on the gaze endpoint;
    before the whole-build review's M1, every report between runs and while paused -- is said
    quietly, never as an error; the page keeps sending, and steers again the moment one is
    taken."""
    page = demo_box.page
    page.goto(demo_box.url)
    demo_box.demo()
    page.wait_for_selector(_DRAWN, state="attached")
    screen = _box_of(page, "#demo-drawing svg")
    page.mouse.move(screen["x"] + screen["width"] / 2, screen["y"] + screen["height"] / 2)
    page.wait_for_selector('#demo-pane[data-steer="steering"]', state="attached")

    demo_box.steer.answer = serve.not_delivered(serve.GAZE_NOT_TAKEN)
    page.wait_for_selector('#demo-pane[data-steer="waiting"]', state="attached")
    tone = page.get_attribute("#demo-steer", "class")
    assert "crit" not in tone and "warn" not in tone
    assert "not reading the pointer now" in page.inner_text("#demo-steer")
    count = len(demo_box.steer.reports())
    demo_box.wait_for(lambda: len(demo_box.steer.reports()) >= count + 3)
    demo_box.steer.answer = (200, {"status": "sent", "said": serve.GAZE_SENT})
    page.wait_for_selector('#demo-pane[data-steer="steering"]', state="attached")


def test_a_viewer_who_cannot_write_sees_the_drawing_and_no_dot_and_one_signed_in_steers(gaze_rig):
    """§4.5: the https page not signed in sees the demo's drawing and no dot, and sends nothing;
    signed in, the dot is drawn where the pointer is and its reports reach the steer, past the
    token check `/gaze` shares with `/commands`."""
    page = gaze_rig.browser_page()
    gaze_rig.hub.offer(frame(demo=True, service=True, session_id=DEMO_SESSION))
    gaze_rig.hub.offer_drawn(_screen())
    page.wait_for_selector(_DRAWN, state="attached")
    screen = _box_of(page, "#demo-drawing svg")
    page.mouse.move(screen["x"] + screen["width"] / 2, screen["y"] + screen["height"] / 2)
    time.sleep(0.4)
    assert page.get_attribute("#demo-dot", "hidden") is not None
    assert gaze_rig.steer.seen == []

    _sign_in(page)
    page.wait_for_selector(_DRAWN, state="attached")
    screen = _box_of(page, "#demo-drawing svg")
    page.mouse.move(screen["x"] + screen["width"] / 2, screen["y"] + screen["height"] / 2)
    gaze_rig.wait_for(lambda: len(gaze_rig.steer.reports()) >= 2)
    page.wait_for_selector("#demo-dot:not([hidden])", state="attached")
    assert gaze_rig.steer.reports()[-1].over is True


def test_the_demo_screen_shows_only_this_sessions_drawing_and_goes_with_the_demo(demo_box):
    """Task 8's carried (c): the hub keeps the last drawing after a demo ends; the page shows the
    demo screen only while the frame says demo, and only the drawing of the session the frame is,
    so a drawing kept from an earlier demo never stands for the next."""
    page = demo_box.page
    page.goto(demo_box.url + "#demo")
    assert page.is_hidden("#demo-pane") and page.is_visible("#replica-pane")
    demo_box.demo()
    page.wait_for_selector(_DRAWN, state="attached")
    assert page.is_visible("#demo-pane.full") and page.is_hidden("#replica-pane")
    assert page.inner_text("#demo-tag") == "DEMO"

    demo_box.hub.offer(frame(demo=True, service=True, session_id="demo-20261114-130000"))
    page.wait_for_selector("#demo-none:not([hidden])", state="attached")
    assert page.is_hidden("#demo-drawing")
    demo_box.hub.offer(frame())
    page.wait_for_selector("#demo-pane[hidden]", state="attached")
    assert page.is_visible("#replica-pane") and page.inner_text("#demo-tag") == ""
    assert page.evaluate("document.body.classList.contains('demo-full')") is False


def test_a_demo_services_dialog_fills_now_offers_reference_and_opens_a_demo(demo_box):
    """§4.1: on a demo service *New session* offers `testmonk` alone, fills *←cage at* with the
    clock's minute and the id with `demo-YYYYMMDD-HHMMSS`, both editable, and the open sends
    `demo`."""
    page = demo_box.page
    demo_box.hub.offer(idle(demo=True, gaze=True, animals=("testmonk",)))
    page.goto(demo_box.url)
    before = time.time()
    page.click('[data-cmd="new"]')
    left, given = page.input_value("#dn-left"), page.input_value("#dn-id")
    after = time.time()
    minutes = {time.strftime("%H:%M", time.localtime(at)) for at in (before, after)}
    assert left in minutes, (left, minutes)
    assert re.fullmatch(r"demo-\d{8}-\d{6}", given), given
    stamps = {time.strftime("demo-%Y%m%d-%H%M%S", time.localtime(at))
              for at in range(math.floor(before), math.ceil(after) + 1)}
    assert given in stamps
    assert page.evaluate(_ANIMAL_STATE) == ["testmonk", True], "chosen, and fixed"
    # Edited, a fill is the person's: the dialog reopened keeps it, and refills one cleared.
    page.fill("#dn-id", given + "b")
    page.fill("#dn-left", "")
    page.click("#dn-cancel")
    page.click('[data-cmd="new"]')
    assert page.input_value("#dn-id") == given + "b"
    left = page.input_value("#dn-left")
    assert left in {time.strftime("%H:%M", time.localtime(at)) for at in (before, time.time())}
    page.select_option("#dn-deployment", "rig_fixed")
    page.select_option("#dn-view", "direct")
    page.select_option("#dn-kind", "training")
    page.click("#dn-ok")
    demo_box.wait_for(lambda: _opens(demo_box))
    (opened,) = _opens(demo_box)
    assert (opened.demo, opened.animal, opened.session_id, opened.departure) == (
        True, "testmonk", given + "b", left)


def test_the_rig_pages_demo_box_locks_reference_fills_now_and_opens_a_demo(demo_box):
    """§4.1 on a live rig: where the idle frame says `gaze` and offers `testmonk`, the demo box
    locks the subject to `testmonk` and fills the departure and id; unticked, the subject is the
    person's again and the fills go; the open sends `demo`. Grayed with its reason where the frame
    says no gaze."""
    page = demo_box.page
    demo_box.hub.offer(idle(gaze=True, animals=("A", "testmonk")))
    page.goto(demo_box.url)
    page.click('[data-cmd="new"]')
    assert page.evaluate(_ANIMAL_STATE) == ["", False] and page.input_value("#dn-id") == ""
    page.check("#dn-demo-box")
    assert page.evaluate(_ANIMAL_STATE) == ["testmonk", True]
    assert re.fullmatch(r"demo-\d{8}-\d{6}", page.input_value("#dn-id"))
    assert re.fullmatch(r"\d{2}:\d{2}", page.input_value("#dn-left"))
    page.uncheck("#dn-demo-box")
    assert page.evaluate(_ANIMAL_STATE) == ["testmonk", False], "the person's again"
    assert page.input_value("#dn-id") == "" and page.input_value("#dn-left") == ""
    page.check("#dn-demo-box")
    page.select_option("#dn-deployment", "rig_fixed")
    page.select_option("#dn-view", "direct")
    page.select_option("#dn-kind", "training")
    page.click("#dn-ok")
    demo_box.wait_for(lambda: _opens(demo_box))
    (opened,) = _opens(demo_box)
    assert (opened.demo, opened.animal) == (True, "testmonk")

    demo_box.hub.offer(idle(gaze=False, animals=("A", "testmonk")))
    page.wait_for_selector("#dn-demo-box[disabled]", state="attached")
    assert page.get_attribute("#dn-demo-box", "title") == web.NO_GAZE


# --- the pop-out, played with the mouse --------------------------------------------------------


class _LiveDemo:
    """**A demo, played in a real browser**: a demo service in process over the real link
    (`_demo.Demo`, its scripted pointer left out), `wlx serve` on its four endpoints, and the rig
    PC's own page at `#demo`, full-window; `register` is the suite's `zmq_cleanup`."""

    def __init__(self, tmp_path, launched, register) -> None:
        self.demo = Demo(tmp_path, None, register)
        link = self.demo.link
        self.server = Server(sub=link.pub_endpoint, req=link.rep_endpoint, http=("127.0.0.1", 0),
                             token=TOKEN, mark=link.mark_endpoint, gaze=link.gaze_endpoint)
        self._context = launched.new_context(viewport=WINDOW)
        self._context.add_init_script("window.localStorage.setItem('wlx-console-name', 'Box Op')")
        # When the page last sent a pointer report, for `flick`; the page itself is unchanged.
        self._context.add_init_script(
            "(() => { const sent = window.fetch; window.wlxGazeAt = 0;"
            " window.fetch = function (url) { if (url === '/gaze') {"
            " window.wlxGazeAt = performance.now(); } return sent.apply(this, arguments); }; })()")
        self.page = _Opening(self._context.new_page())
        self.page.set_default_timeout(WAIT_S * 1000)
        self.at: tuple[float, float] | None = None

    def __enter__(self) -> "_LiveDemo":
        self.demo.__enter__()
        self.server.start()
        self.page.goto(f"http://127.0.0.1:{self.server.address[1]}/#demo")
        return self

    def __exit__(self, *exc) -> None:
        try:
            self._context.close()
        finally:
            try:
                self.server.close()
            finally:
                self.demo.__exit__(*exc)

    def client(self, x_deg: float, y_deg: float) -> tuple[float, float]:
        """Where a position in degrees is in the window: the drawing's eye group's own transform,
        `D·tan` per axis, as the page reads a pointer back."""
        return tuple(self.page.evaluate(
            "([x, y]) => { const svg = document.querySelector('#demo-drawing svg');"
            " const eye = svg.querySelector('g.eye');"
            " const d = Number(eye.getAttribute('data-distance-cm'));"
            " const p = svg.createSVGPoint(); p.x = d * Math.tan(x * Math.PI / 180);"
            " p.y = d * Math.tan(y * Math.PI / 180);"
            " const c = p.matrixTransform(eye.getScreenCTM()); return [c.x, c.y]; }",
            [x_deg, y_deg]))

    def glide(self, x: float, y: float, seconds: float = GLIDE_S) -> None:
        """The mouse to client `(x, y)` along a hand's straight path taking `seconds` (`GLIDE_S`);
        at once with `seconds` 0."""
        x0, y0 = self.at if self.at is not None else (x, y)
        start = time.perf_counter()
        while True:
            share = 1.0 if seconds <= 0 else min(1.0, (time.perf_counter() - start) / seconds)
            self.page.mouse.move(x0 + (x - x0) * share, y0 + (y - y0) * share)
            if share >= 1.0:
                break
            time.sleep(GLIDE_STEP_S)
        self.at = (x, y)

    def look(self, at: tuple[float, float], seconds: float = GLIDE_S) -> None:
        self.glide(*self.client(*at), seconds=seconds)

    def flick(self, at: tuple[float, float]) -> None:
        """The mouse to `at`, degrees, in one move `FLICK_AFTER_S` after the page's next report."""
        x, y = self.client(*at)
        last = self.page.evaluate("window.wlxGazeAt")
        end = time.monotonic() + WAIT_S
        while self.page.evaluate("window.wlxGazeAt") == last:
            if time.monotonic() > end:
                pytest.fail("the page sent no pointer report")
            time.sleep(0.002)
        time.sleep(FLICK_AFTER_S)
        self.page.mouse.move(x, y)
        self.at = (x, y)

    def ready(self) -> None:
        """The session open, and the page steering its eye at `REST`: first a run of one trial,
        which waits for the page's pointer with the field drawn (demo mode's Task 10: before the
        first screen a page has nothing to point at), so the page puts its pointer on the field,
        which begins the trial, played at `REST` to its no fixation at its shortest wait; between
        runs the page keeps the eye, so the next run's first frame finds it live (Task 8's carried
        (a))."""
        self.demo.open()
        self.page.wait_for_selector("#demo-pane.full", state="attached")
        self.demo.start({**_QUICK, "fix_acquisition": 0.5}, trials=1)
        self.page.wait_for_selector(_DRAWN, state="attached")
        self.look(REST, seconds=0)
        self.page.wait_for_selector('#demo-pane[data-steer="steering"]', state="attached")
        self.demo.ended_run()

    def screen_with(self, wanted, what: str) -> Drawn:
        return self.demo.until(lambda f: isinstance(f, Drawn) and f.screen is not None
                               and wanted(f), what)

    def outcome(self) -> str:
        self.demo.ended_run()
        return self.demo.rows("trials.jsonl")[-1]["outcome"]


@pytest.fixture
def began(monkeypatch) -> list:
    """Each state the rig's world was told began, `(trial, state, frame)`, as the trial loop tells
    it (`run.World.began`): what the rig made of the pointer, seen without changing it."""
    told: list = []
    real = pointer.Pointing.began

    def spy(world, state, frame_):
        told.append((world.index, state, frame_))
        return real(world, state, frame_)

    monkeypatch.setattr(pointer.Pointing, "began", spy)
    return told


@pytest.fixture
def live(tmp_path, zmq_cleanup):
    with browser() as launched:
        with _LiveDemo(tmp_path, launched, zmq_cleanup) as made:
            yield made


def _states(began) -> tuple:
    return tuple(state for _, state, _ in began)


#: Every run here: no blank after an error, so the run ends on its outcome.
_QUICK = {"timeout": 0.0}


def test_the_popout_played_with_the_mouse_is_correct(live, began):
    """§9, played by hand: hold on the point, the ring appears, move to the odd one and stay. The
    rig's own eye rules score it correct, through the states a correct answer takes."""
    live.ready()
    began.clear()
    live.demo.start({**_QUICK, "fix_hold": 0.3, "target_hold": 0.2, "response_deadline": 3.0})
    live.screen_with(lambda f: "fix" in shown_names(f), "the fixation point")
    live.look(FIX)
    go = live.screen_with(lambda f: any(n.startswith("search.") for n in shown_names(f)),
                          "the ring")
    live.flick(target(go))

    assert live.outcome() == Outcome.CORRECT.value
    assert _states(began) == (*ANSWERED_STATES, "on_target")


def test_leaving_early_is_an_early_saccade(live, began):
    """§9, played by hand: on the point, then away before the go -- an early saccade, a fixation
    break."""
    live.ready()
    began.clear()
    live.demo.start({**_QUICK, "fix_hold": 2.0})
    live.screen_with(lambda f: "fix" in shown_names(f), "the fixation point")
    live.look(FIX)
    time.sleep(0.3)
    live.look(REST)

    assert live.outcome() == Outcome.FIXATION_BREAK.value
    assert _states(began) == (*FIXATED_STATES, "early")


def test_leaving_the_drawing_is_no_fixation(live, began):
    """§3.3: off the drawing is gaze away, never tracker loss: a page that steers and leaves the
    drawing keeps the eye, looking nowhere, and the trial ends on no fixation."""
    live.ready()
    began.clear()
    live.demo.start({**_QUICK, "fix_acquisition": 0.5})
    bar = _box_of(live.page, ".demo-bar")
    live.glide(bar["x"] + bar["width"] / 2, bar["y"] + bar["height"] / 2)

    assert live.outcome() == Outcome.NO_FIXATION.value
    assert _states(began) == ("between", "await_fix")


def test_holding_b_is_tracker_lost(live, began):
    """§3.3: B held is tracker loss, which the trial ends on as its `tracker_lost` says."""
    live.ready()
    began.clear()
    live.demo.start({**_QUICK, "fix_hold": 2.0})
    live.screen_with(lambda f: "fix" in shown_names(f), "the fixation point")
    live.look(FIX)
    time.sleep(0.3)
    live.page.keyboard.down("b")
    try:
        assert live.outcome() == Outcome.TRACKER_LOST.value
    finally:
        live.page.keyboard.up("b")
    assert _states(began) == FIXATED_STATES


def test_switching_fix_hold_to_nonaging_sends_its_shortest_and_longest(rig):
    """The timing switch (the console settings design's §3; the PI, 2026-11-16): on the card of a
    timing setting held fixed, *drawn* opens its shapes; non-aging, its shortest and longest typed,
    and the box's Apply (since the console interface rework's Task 6; its drawn side's own *apply*
    is gone) sends a `form` of those two numbers, reaching the rig as the signed-in member's. A
    frame arriving meanwhile leaves the card on its drawn side, a draft. Through the wire, in a
    real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import ParamRow, SetForm, decode, encode

    rows = (ParamRow.of("fix_hold", "s", 0.05, 2.0, 0.3, False, (), "task", (), None, None,
                        "drawn"),)
    rig.hub.offer(decode(encode(frame(params=rows))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')

    page.click('[data-switch="drawn"][data-name="fix_hold"]')
    rig.hub.offer(decode(encode(frame(params=rows, trial_index=41))))
    page.select_option('select[data-shape="fix_hold"]', "non_aging")
    fields = '#params [data-fields="non_aging"]'
    page.fill(f'{fields} input[data-form="shortest"]', "0.75")
    page.fill(f'{fields} input[data-form="longest"]', "1.25")
    page.click('#params [data-apply="fix_hold"]')
    rig.wait_for(lambda: rig.dispatch.seen)

    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.shape, sent.numbers, sent.values, sent.weights,
            sent.by.name) == (SetForm, "fix_hold", "non_aging",
                              {"shortest": 0.75, "longest": 1.25}, (), (), "Jake Westerberg")


def test_scaling_disc_size_sends_its_factor(rig):
    """A size's switch (the console settings design's §5; the PI, 2026-11-16, "Size = factor x
    eccentricity"): on the card of a size held fixed, *scaled* opens its factor; typed, the box's
    Apply (since the console interface rework's Task 6) sends a `form` of shape `scaled` with that
    one number, reaching the rig as the signed-in member's. A frame arriving meanwhile leaves the
    card on its scaled side. Through the wire, in a real browser: run with `WLX_BROWSER=webkit`
    too, for Safari."""
    from wl_xcon.link import ParamRow, SetForm, decode, encode

    rows = (ParamRow.of("disc_size", "deg", 0.0, None, 1.0, False, (), "task", (), None, None,
                        "scaled"),)
    rig.hub.offer(decode(encode(frame(params=rows))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')

    page.click('[data-switch="scaled"][data-name="disc_size"]')
    rig.hub.offer(decode(encode(frame(params=rows, trial_index=41))))
    assert page.is_visible('#params [data-fields="scaled"] input[data-form="factor"]')
    page.fill('#params [data-fields="scaled"] input[data-form="factor"]', "0.3")
    page.click('#params [data-apply="disc_size"]')
    rig.wait_for(lambda: rig.dispatch.seen)

    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.shape, sent.numbers, sent.values, sent.weights,
            sent.by.name) == (SetForm, "disc_size", "scaled", {"factor": 0.3}, (), (),
                              "Jake Westerberg")


def test_picking_a_hue_swatch_sends_color(rig):
    """A color setting's card (the console settings design's §6; the PI, 2026-11-16, "you select a
    set, and then you have hue options from the set"): pressing a hue's swatch is a draft, the
    swatch pressed and nothing sent (the console interface design's call: "a swatch or a tick is a
    draft"), and the box's Apply sends a `color` of its set and hue, reaching the rig as the
    signed-in member's; a frame arriving meanwhile leaves the box as it was. Rewritten for the
    rework's Task 6: the swatch sent on its click before. Through the wire, in a real browser: run
    with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import ParamRow, SetColor, decode, encode

    color = {
        "sets": {"isohue": {"apex": [0.31272, 0.329], "luminance_cd_m2": 15.0, "design": None,
                            "hues": {"green": {"xy": [0.31324, 0.50711], "srgb": "#4a9a3e"},
                                     "red": {"xy": [0.45955, 0.32918], "srgb": "#c76f6a"}}}},
        "set": "isohue", "hue": "green", "approximate": True,
        "saturation": {"setting": None, "value": 1.0, "cd_m2": 15.0},
        "luminance": {"setting": None, "value": 15.0, "cd_m2": 15.0, "set_wide": False},
    }
    rows = (ParamRow.of("distractor_appearance", "appearance", None, None, None, False,
                        source="run", color=color),)
    rig.hub.offer(decode(encode(frame(params=rows))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')

    page.select_option('select[data-colorset="distractor_appearance"]', "isohue")
    page.click('#params .hue[data-name="distractor_appearance"][data-color="red"]')
    rig.hub.offer(decode(encode(frame(params=rows, trial_index=41))))
    _arrived(page, 41)
    assert rig.dispatch.seen == [] and _say(page, "distractor_appearance") == "not sent"
    assert page.get_attribute('#params .hue[data-color="red"]', "aria-pressed") == "true"
    page.click('#params [data-apply="distractor_appearance"]')
    rig.wait_for(lambda: rig.dispatch.seen)

    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.colorset, sent.color, sent.by.name) == (
        SetColor, "distractor_appearance", "isohue", "red", "Jake Westerberg")


def _looks_row(look=None, **fields):
    """The fixation point's look as the rig makes its row (`ParamRow.of`): a disc, a ring or a
    square of one gray, `look` the one in force (the disc by default), its choices their words."""
    from wl_xcon.link import ParamRow
    from wl_xcon.task import Annulus, P, Square

    gray = Gray(P("fix_luminance"))
    looks = (Disc(size=0.3, color=gray), Annulus(inner=0.15, outer=0.3, color=gray),
             Square(size=0.3, color=gray))
    row = ParamRow.of("fix_look", "appearance", None, None, looks[0] if look is None else look,
                      False, choices=looks, source="task", section="Stimuli")
    return dataclasses.replace(row, **fields), looks


def test_a_looks_shape_is_picked_on_its_box_and_applied(rig):
    """The pop-out revision's design §2 (a look's shape is "a setting on the console"; its plan's
    Task 5b): a setting whose choices are looks, none a color-set light, shows them as segments,
    each saying its kind and its words whole in its title, the one in force pressed. Pressing the
    square is a draft, as a swatch is -- nothing sent, a frame arriving meanwhile leaving it, the
    summary line "in force → the square", **each said as its segment says it** ("Disc → Square",
    the words whole in the line's title; the pop-out revision's Amendments, item 6: a look's words
    run too long for a line) -- and the box's Apply sends a `choice` of the square's words as the
    signed-in member's; the box then waits, its line "Disc → Square" again, and is in force with
    the square pressed. The ring pressed and a hold typed ride one Apply all, and *withdraw* takes
    the act back. In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Applied, ApplyMany, SetChoice, Staged, Withdraw

    jake = Box("Jake Westerberg")
    row, looks = _looks_row()
    disc, ring, square = row.choices
    page = _task6_page(rig, params=_task6_rows() + (row,))
    _open(page, "fix_look")
    segments = f'{_b("fix_look")} [data-choices="fix_look"] .ch'
    assert page.eval_on_selector_all(segments, "(all) => all.map((one) => [one.textContent, "
                                     "one.parentElement.title, one.getAttribute('aria-pressed')])"
                                     ) == [
        ["Disc", disc, "true"], ["Ring", ring, "false"], ["Square", square, "false"]]

    page.click(f'{segments}[data-choice="{square}"]')
    _offer(rig, 41, params=_task6_rows() + (row,))
    _arrived(page, 41)
    assert rig.dispatch.seen == [] and _say(page, "fix_look") == "not sent"
    assert page.get_attribute(f'{segments}[data-choice="{square}"]', "aria-pressed") == "true"
    mark, said, title = _marked(page, "fix_look")
    assert (mark, said) == ("●", "Disc → Square"), (mark, said)
    assert disc in title, title
    page.click(f'{_b("fix_look")} [data-apply]')
    rig.wait_for(lambda: rig.dispatch.seen)

    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.choice, sent.by.name) == (
        SetChoice, "fix_look", square, "Jake Westerberg")
    _offer(rig, 42, params=_task6_rows() + (row,),
           staged=(Staged("fix_look", disc, square, jake, False, cid=sent.cid),))
    _says(rig, page, "fix_look", "waiting · you")
    assert _marked(page, "fix_look")[:2] == ("◷", "Disc → Square")
    held, _ = _looks_row(looks[2], applied=Applied(43, str(jake)))
    _offer(rig, 43, params=_task6_rows() + (held,))
    _says(rig, page, "fix_look", "in force from trial 43")
    assert page.get_attribute(f'{segments}[data-choice="{square}"]', "aria-pressed") == "true"
    assert "draft" not in _classes(page, "fix_look")

    page.click(f'{segments}[data-choice="{ring}"]')
    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.5")
    page.click("#drafts-apply")
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    together = rig.dispatch.seen[-1]
    assert type(together) is ApplyMany
    assert sorted((type(change).__name__, change.name) for change in together.changes) == [
        ("SetChoice", "fix_look"), ("SetParameter", "fix_hold")]
    (picked,) = [change for change in together.changes if isinstance(change, SetChoice)]
    assert picked.choice == ring
    _offer(rig, 44, params=_task6_rows() + (held,),
           staged=(Staged("fix_look", square, ring, jake, False, cid=together.cid),
                   Staged("fix_hold", 0.3, 0.5, jake, False, cid=together.cid)))
    _says(rig, page, "fix_look", "waiting · you")
    page.click(f'{_b("fix_look")} [data-withdraw="{together.cid}"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 3)
    assert (type(rig.dispatch.seen[-1]), rig.dispatch.seen[-1].cid) == (Withdraw, together.cid)


def test_a_choice_in_a_group_box_follows_the_frame_and_rides_its_apply(rig):
    """A setting's segments in a group's box (the console interface design's goal 8), its sentence
    with the segments in their place: a hold's luminance typed is a draft, and a frame that moves
    the look in force -- another person's change -- moves the segment pressed with it, the box kept
    for the draft (`follow`), so no look the rig no longer holds becomes a draft of its own; the
    ring pressed then rides the box's one Apply with the luminance, one `apply_many`. In a real
    browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import Applied, ApplyMany, GroupRow, ParamRow, SetChoice, SetParameter

    def rows(look=None, **fields):
        shown, looks = _looks_row(look, group="Fixation point", **fields)
        luminance = ParamRow.of("fix_luminance", "cd/m2", 0.0, 80.0, 40.0, False, source="task",
                                step=0.5, group="Fixation point", section="Stimuli")
        return _task6_rows() + (shown, luminance), looks

    groups = (GroupRow("Fixation point", ("fix_look", "fix_luminance"),
                       "The point is {fix_look} at {fix_luminance} cd/m²", "Stimuli"),)
    first, looks = rows()
    page = _task6_page(rig, params=first, groups=groups)
    _open(page, "Fixation point")
    box = _b("Fixation point")
    disc, ring, square = next(row for row in first if row.name == "fix_look").choices
    segment = f'{box} [data-choices="fix_look"] .ch'

    page.fill(f'{box} input[data-param="fix_luminance"]', "30")
    moved, _ = rows(looks[2], source="person", changed=True, applied=Applied(42, "kim"))
    _offer(rig, 42, params=moved, groups=groups)
    _arrived(page, 42)
    _until(page, "document.querySelector('" + box + " [data-choices=\"fix_look\"] .ch.on')"
                 ".getAttribute('data-choice').indexOf('Square') === 0")
    assert page.input_value(f'{box} input[data-param="fix_luminance"]') == "30"
    page.click(f'{segment}[data-choice="{ring}"]')
    page.click(f'{box} [data-apply]')
    rig.wait_for(lambda: rig.dispatch.seen)

    (sent,) = rig.dispatch.seen
    assert type(sent) is ApplyMany
    assert sorted((type(change).__name__, change.name, getattr(change, "choice", None) or
                   getattr(change, "value", None)) for change in sent.changes) == [
        (SetChoice.__name__, "fix_look", ring), (SetParameter.__name__, "fix_luminance", 30)]


def test_target_position_is_one_box_whose_choice_and_position_ride_one_apply(rig, tmp_path):
    """The drawings' try-out revision (its plan's Task 3, the controller's ruling B): **"Target
    position" is one idea, so one box** -- the pop-out's group of its place (`target_place`, "any"
    or "chosen") and its position (`target_position`) -- its sentence with the segments and the
    position's field in their places, one summary line, one Apply. Switching to "chosen" and typing
    a position sends both under the box's one `apply_many`; switching back to "any" sends the
    place alone, the position left as it is. Its line says the position only where it is chosen:
    "any" at any, the position at chosen, "2 → any" while any waits. In a real browser: run with
    `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.actor import Box
    from wl_xcon.link import ApplyMany, SetChoice, SetParameter, Staged

    made = _popout_own(tmp_path)
    (group,) = [group for group in made.groups if group.name == "Target position"]
    assert group.settings == ("target_place", "target_position")
    _show(rig, made)
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    line = '#params > .summary .line[data-open="Target position"]'
    assert page.text_content(f"{line} .lv").strip() == "any"
    for name in group.settings:
        assert page.locator(f'#params > .summary .line[data-open="{name}"]').count() == 0, name
    _open(page, "Target position")
    box = _b("Target position")
    assert page.eval_on_selector_all(
        f"{box} .editor .sentence > *",
        "parts => parts.map((p) => p.matches('.gs') ? p.textContent : p.matches('.chs') ?"
        " '[' + Array.from(p.querySelectorAll('.ch')).map((b) => b.textContent).join('|') + ']' :"
        " '[' + p.querySelector('input').value + ']')"
    ) == ["The target at ", "[any|chosen]", " position ", "[0]"]

    page.click(f'{box} [data-choices="target_place"] .ch[data-choice="chosen"]')
    page.fill(f'{box} input[data-param="target_position"]', "2")
    page.click(f"{box} [data-apply]")
    rig.wait_for(lambda: rig.dispatch.seen)
    time.sleep(0.3)  # housekeeping: room for a wrong second send to arrive
    (sent,) = rig.dispatch.seen
    assert type(sent) is ApplyMany
    assert sorted((type(change).__name__, change.name, getattr(change, "choice", None)
                   or getattr(change, "value", None)) for change in sent.changes) == [
        (SetChoice.__name__, "target_place", "chosen"),
        (SetParameter.__name__, "target_position", 2)]

    chosen = dataclasses.replace(made, trial_index=41, params=tuple(
        dataclasses.replace(row, value="chosen", words="chosen") if row.name == "target_place"
        else dataclasses.replace(row, value=2) if row.name == "target_position" else row
        for row in made.params))
    _show(rig, chosen)
    _until(page, "document.querySelector('" + line + " .lv').textContent.trim() === '2'")
    page.click(f'{box} [data-choices="target_place"] .ch[data-choice="any"]')
    assert page.input_value(f'{box} input[data-param="target_position"]') == "2"
    page.click(f"{box} [data-apply]")
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    time.sleep(0.3)  # housekeeping: room for a wrong second send to arrive
    assert len(rig.dispatch.seen) == 2
    back = rig.dispatch.seen[-1]
    assert type(back) is ApplyMany
    assert [(type(change).__name__, change.name, change.choice) for change in back.changes] == [
        (SetChoice.__name__, "target_place", "any")]
    waiting = dataclasses.replace(chosen, trial_index=42, staged=(
        Staged("target_place", "chosen", "any", Box("Jake Westerberg"), False, cid=back.cid),))
    _show(rig, waiting)
    _until(page, "document.querySelector('" + line + " .lv').textContent.trim() === '2 → any'")


def test_defining_a_color_by_hue_angle_previews_and_saves(rig):
    """A section's New color… panel (the console settings design's §6; the PI, 2026-11-16: "1,2,or
    3. you select an option and then enter the info", "Saved into a color set file"): by hue angle,
    290°, named violet, into the card's set, a frame arriving meanwhile; *preview* shows what `wlx
    serve` answers for it (`GET /color-preview`), its swatch and its sentence, and *save as a
    proposal* sends a `define_color` of those numbers as the signed-in member's. The panel says
    where it goes. Rewritten for the console interface rework's Task 7: the panel was each color
    card's own, keyed by its setting; it is now its section's one (the design's call), keyed by the
    section, here Other, the card's row naming none. Through the wire, in a real browser: run with
    `WLX_BROWSER=webkit` too, for Safari."""
    from pathlib import Path

    from wl_xcon.link import DefineColor, ParamRow, decode, encode
    from wl_xcon.photometry import ColorSet
    from wl_xcon.serve import color_preview
    from wl_xcon.web import NEW_COLOR_SAVED

    isohue = ColorSet.load(Path(__file__).parent / "fixtures" / "isohue_design.json")
    color = {
        "sets": {"isohue": {"apex": list(isohue.apex), "luminance_cd_m2": 15.0,
                            "design": dict(isohue.design),
                            "hues": {hue: {"xy": list(xy), "srgb": "#808080"}
                                     for hue, xy in isohue.colors.items()}}},
        "set": "isohue", "hue": "green", "approximate": True,
        "saturation": {"setting": None, "value": 1.0, "cd_m2": 15.0},
        "luminance": {"setting": None, "value": 15.0, "cd_m2": 15.0, "set_wide": False},
    }
    rows = (ParamRow.of("distractor_appearance", "appearance", None, None, None, False,
                        source="run", color=color),)
    rig.hub.offer(decode(encode(frame(params=rows))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    panel = '[data-newc="Other"]'
    _open(page, "new-color:Other")
    assert page.evaluate("document.querySelector('[data-newc=\"Other\"]').open")
    page.fill(f'{panel} [data-newc-fields="hue_angle"] input[data-newc-num="hue_deg"]', "290")
    page.fill(f"{panel} input[data-newc-name]", "violet")
    assert page.inner_text(f"{panel} .src") == f"{NEW_COLOR_SAVED[0]}isohue{NEW_COLOR_SAVED[1]}"
    rig.hub.offer(decode(encode(frame(params=rows, trial_index=41))))

    page.click(f'{panel} [data-cmd="preview_color"]')
    _, expected = color_preview(rig.hub.snapshot(on_box=False, stale_after_s=5.0)[0],
                                {"set": ["isohue"], "method": ["hue_angle"], "hue_deg": ["290"]})
    page.wait_for_function(
        "said => (document.querySelector('[data-newc=\"Other\"] .newc-out') || "
        "{}).textContent.trim() === said", arg=expected["said"])
    shown = page.eval_on_selector(f"{panel} .newc-out .chip", "chip => chip.style.background")
    rgb = tuple(int(expected["srgb"][i:i + 2], 16) for i in (1, 3, 5))
    assert shown in (expected["srgb"], "rgb({}, {}, {})".format(*rgb)), shown
    assert expected["in_srgb"] is True and expected["x"] is not None
    page.click(f'{panel} [data-cmd="define_color"]')
    rig.wait_for(lambda: rig.dispatch.seen)

    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.colorset, sent.new_set, sent.name, sent.method, dict(sent.numbers),
            sent.by.name) == (DefineColor, "isohue", False, "violet", "hue_angle",
                              {"hue_deg": 290.0}, "Jake Westerberg")


def _sectioned(rig, task="tasks/fixation_detection.py", **over):
    """A frame whose cards sit in three sections: Timing, Gaze windows and, nested under Stimuli,
    the fixation point; offered to the rig, through the wire."""
    from wl_xcon.link import ParamRow, decode, encode

    rows = (
        ParamRow.of("fix_hold", "s", 0.1, 1.0, 0.3, False, section="Timing"),
        ParamRow.of("fix_window", "deg", 0.0, 9.0, 2.0, False, section="Gaze windows",
                    changed=True),
        ParamRow.of("fix_size", "deg", 0.0, 9.0, 0.5, False, section="Stimuli/fixation point"),
    )
    rig.hub.offer(decode(encode(frame(params=rows, task=task, **over))))


def _open(page, name: str, root: str = "#params") -> None:
    """**Open setting `name` in its tab's editor** as a person does, by a click on its summary
    line (the summary and editor design of 2026-11-19)."""
    page.click(f'{root} > .summary .line[data-open="{name}"]')


def _opened(page, root: str = "#params") -> list:
    """What the editor of `root` shows: each box's or panel's name not hidden, or the
    placeholder's words; the drawings' pane beside them is not one (`_pane_state` reads it)."""
    return page.evaluate("""(root) => { const editor = document.querySelector(root + ' > .editing');
        return editor === null ? null : Array.from(editor.children).filter((child) => !child.hidden &&
        !child.classList.contains('drawings'))
        .map((child) => child.getAttribute('data-card') || child.getAttribute('data-newc') ||
        child.textContent.trim()); }""", root)


def test_a_store_that_throws_still_opens_a_setting(rig):
    """The summary and editor design's goal 5, with the browser's store failing -- a private
    window, blocked site data -- on every read and write before the page runs: a click still opens
    a setting and a frame keeps it opened, for as long as the page is shown; a reload shows the
    placeholder; nothing is raised into the page. Replaces `test_a_store_that_throws_leaves_every_
    section_open`: the sections no longer fold. In a real browser: run with `WLX_BROWSER=webkit`
    too, for Safari."""
    _sectioned(rig)
    page = rig.browser_page()
    page.add_init_script(
        "const boom = () => { throw new Error('storage is blocked'); };"
        "Storage.prototype.getItem = boom; Storage.prototype.setItem = boom;"
        "Storage.prototype.removeItem = boom;")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.reload()
    page.click('label[for="t-task"]')

    assert _opened(page) == ["click a setting above to change it"]
    _open(page, "fix_window")
    assert _opened(page) == ["fix_window"]
    _sectioned(rig, trial_index=41)
    _until(page, "document.querySelector('#params .summary') !== null")
    page.wait_for_timeout(300)  # housekeeping: past the frame's patch
    assert _opened(page) == ["fix_window"]
    page.reload()
    page.click('label[for="t-task"]')

    assert _opened(page) == ["click a setting above to change it"]
    assert not [e for e in errors if "storage is blocked" in e], errors


def _training_rows(gain, step=0.1):
    """A Training tab's cards: a bar a person holds (*hand back* live on it), the run's gain, and
    a stage's step in a section nested under Training, so a frame can change each."""
    from wl_xcon.link import ParamRow

    return tuple(dataclasses.replace(row, section=section) for row, section in (
        (ParamRow("move_up_bar", "fraction", 0.5, 1.0, 0.9, False, None, "person", ("near",)),
         "Training"),
        (ParamRow("gain", "", None, None, gain, False, None, "run"), "Training"),
        (ParamRow.of("fade_in_step", "fraction", 0.05, 1.0, step, False), "Training/Fade-in"),
    ))


def test_a_press_on_a_training_card_is_not_lost_when_a_frame_lands_under_it(rig):
    """The whole-build review's I3: the Training tab's cards are held while a pointer is down
    inside them, as the Task parameters tab's are (fix round 2 of the C3 plan's Task 18), so a
    frame that changes them mid-press does not replace *hand back* under the mouse -- WebKit never
    focuses a clicked button. The press arrives, and the frame held under it is shown once it is
    up. In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import HandBack

    _offer(rig, 40, params=_training_rows(2.0))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-training"]')
    _more(page, "#training-params")

    page.hover('#training-params [data-cmd="hand_back"][data-name="move_up_bar"]')
    page.mouse.down()
    _offer(rig, 41, params=_training_rows(3.0))
    _arrived(page, 41)
    assert "2.00" in page.text_content("#training-params")  # held under the press
    page.mouse.up()
    rig.wait_for(lambda: len(rig.dispatch.seen) == 1)
    rig.wait_for(lambda: "3.00" in page.text_content("#training-params"))

    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.by.name) == (HandBack, "move_up_bar", "Jake Westerberg")


def test_the_training_tabs_opened_setting_is_kept_under_its_own_key(rig):
    """The summary and editor design's goal 5 on the Training tab: the setting opened in its
    editor stays opened across a frame that changes its boxes and across a reload, kept for its
    task under the Training tab's own key, `wlx.training-opened.<task>`; the Task parameters tab's
    is not touched. Replaces `test_a_collapsed_training_section_stays_collapsed_across_a_frame`:
    the sections no longer fold. In a real browser: run with `WLX_BROWSER=webkit` too, for
    Safari."""
    _offer(rig, 40, params=_training_rows(2.0))
    page = rig.browser_page()
    page.click('label[for="t-training"]')
    assert _opened(page, "#training-params") == ["click a setting above to change it"]

    _open(page, "fade_in_step", "#training-params")
    assert _opened(page, "#training-params") == ["fade_in_step"]
    _offer(rig, 41, params=_training_rows(2.0, step=0.3))
    _arrived(page, 41)
    _until(page, "document.querySelector('#training-params').textContent.indexOf('0.30') !== -1")

    assert _opened(page, "#training-params") == ["fade_in_step"]
    assert page.evaluate("window.localStorage.getItem('wlx.training-opened.tasks/"
                         "fixation_detection.py')") == "fade_in_step"
    assert page.evaluate("window.localStorage.getItem('wlx.opened.tasks/"
                         "fixation_detection.py')") is None
    page.reload()
    page.click('label[for="t-training"]')
    assert _opened(page, "#training-params") == ["fade_in_step"]
    assert page.get_attribute('#training-params .line[data-open="fade_in_step"]',
                              "aria-pressed") == "true"


# --- the console interface rework's Task 5: the box, drawn (the design of 2026-11-19) ----------

#: The widths a trainer's laptop gives the page (the design's "How it is judged done": "no text
#: past a box at 1024, 1280 and 1440 wide"), each at a laptop's height.
WIDTHS = (1024, 1280, 1440)
LAPTOP_H = 800

#: A refusal as long as the one the layout review found on `fix_hold` (about 100 words), so a box
#: holding one is measured.
_LONG_WHY = ("'fix_hold' at 30 is refused, and the previous value stands: the trial ends "
             "NO_FIXATION after 10 s, while the hold can take up to 30 s, so some trials could "
             "never be answered, and an animal held that long learns nothing from the trial it "
             "cannot finish; shorten the hold, or lengthen the timeout so that the longest hold "
             "and the time to acquire the point both fit inside it, then apply again (XC-343)")


def _popout_session(tmp_path):
    """**The pop-out search's session** as `_popout_frame` and `_popout_own` read it: its rows
    (`Session.parameters`) and its groups (`Session.groups`), schema 23."""
    from wl_xcon.dio import Simulated as Card
    from wl_xcon.taskd import Session, SessionSpec
    from wl_xcon.welfare import Deployment, Simulated as Pump

    import _sessions
    from _demo import ALLOCATION, POPOUT, xtasks_or_skip

    spec = SessionSpec(
        task=str(xtasks_or_skip() / POPOUT), allocation=ALLOCATION, root=tmp_path,
        session_id="2027-01-14_01", subject="A", trials=1, frame_period=1 / 240, seed=1,
        values={"pairings": 66}, bounds=_sessions.bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=DIRECT, session_kind="training",
        calibration=SRGB, plan="training")
    return Session(spec, card=Card(), pump=Pump())


def _popout_own(tmp_path, **over):
    """**The pop-out search's own rows and groups, as its session makes them** (the ledger's ruling
    for the summary and editor build's Task 3: "a new test on the wl-xtasks pop-out's own rows"):
    nothing changed in them -- no long plain name, no staged change -- but a setting that holds no
    value yet shown at its task's start (`Param.start`), as a run shows it."""
    from wl_xcon.cli import _load_task
    from wl_xcon.link import GroupRow, ParamRow
    from _demo import POPOUT, xtasks_or_skip

    session = _popout_session(tmp_path)
    # Loaded as the rig loads it, since its shared parts resolve only through the load's own
    # import (the paradigms design §5.4), never a plain one.
    starts = {param.name: param.start for param in _load_task(xtasks_or_skip() / POPOUT).params}
    rows = tuple(ParamRow.of(*row) for row in session.parameters)
    rows = tuple(dataclasses.replace(row, value=starts[row.name])
                 if row.value is None and isinstance(starts.get(row.name), (int, float)) else row
                 for row in rows)
    return frame(params=rows, groups=tuple(GroupRow(*group) for group in session.groups),
                 task="tasks/popout_search.py", **over)


def _popout_frame(tmp_path, **over):
    """**The pop-out search's own settings as its session makes their rows** (`Session.parameters`,
    schema 23; the PI's try-out task), with the states a box must hold without overrunning: a plain
    name of the longest a task may declare (`task.LABEL_LIMIT`), `fix_hold` drawn by a person with
    its profile, a size scaled, a value over a draw with its live numbers, a change staged, the
    long refusal (`_LONG_WHY`), and a change in force with a warning; the color boxes as the rig
    makes them."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Applied, ParamRow, Refused, Staged
    from wl_xcon.task import LABEL_LIMIT, NonAging
    from wl_xcon.variation import profile

    from wl_xcon.link import GroupRow

    session = _popout_session(tmp_path)
    rows = {row[0]: ParamRow.of(*row) for row in session.parameters}
    # The task's groups, as the real page has them (the drawings' try-out revision, the
    # controller's ruling on its Task 3): each group one line and one box.
    over.setdefault("groups", tuple(GroupRow(*group) for group in session.groups))
    shape = {"shape": "non_aging", "numbers": {"shortest": 0.5, "longest": 1.25},
             "values": [], "weights": [], "by": "person"}
    drawn = profile(NonAging(minimum=0.5, mean=0.25, maximum=1.25)).as_dict()
    rows["fix_hold"] = dataclasses.replace(
        rows["fix_hold"], label="Fixation hold, before the array is shown"[:LABEL_LIMIT],
        source="form", switch="drawn", shape=shape, profile=drawn,
        help="How long gaze must stay on the fixation point before the array appears.")
    rows["fix_acquisition"] = dataclasses.replace(
        rows["fix_acquisition"], source="range", draw="uniform from 1 to 3.5 s, changed live",
        numbers={"low": 1.0, "high": 3.5}, conditions=("near", "far", "middle"), more=4)
    rows["disc_size"] = dataclasses.replace(rows["disc_size"], source="task", switch="scaled")
    rows["set_size"] = dataclasses.replace(
        rows["set_size"], applied=Applied(39, "jake (box, unverified)"),
        warned=("crowded-array: 12 objects on a 6° ring leave 1.1° between windows of 1.6°",))
    by = Box("Jake Westerberg")
    return frame(params=tuple(rows.values()), task="tasks/popout_search.py",
                 staged=(Staged("fix_window", 2.0, 1.5, by, False, cid="box-2"),),
                 refusals=(Refused("fix_hold", by, _LONG_WHY, cid="box-1", value=30.0),),
                 **over)


#: **What passes a box's edge, measured** (the layout review's finding 1: "this bug is invisible
#: to a test that reads the HTML"): for every box on the shown tab, each descendant whose right
#: edge passes the box's, and each whose own content is wider than it is. A text cut short on
#: purpose -- `text-overflow: ellipsis` over `overflow: hidden` -- is excepted only where its
#: `title` holds it whole, and so is what it holds, which it clips; a field, whose text scrolls
#: inside it, is excepted from the second; and what a closed `<details>` holds, which is not shown
#: (both engines still lay it out). Each found as `name: tag.class (why)`.
_OVERRUNS = """(root) => {
  const found = [];
  // A group box's head is never excepted (the whole-build review's I3): its code names and value
  // wrap, so one cut there is an overrun.
  const cut = (node) => {
    const style = getComputedStyle(node);
    return style.textOverflow === 'ellipsis' && style.overflowX === 'hidden' &&
      Boolean(node.getAttribute('title')) && !node.closest('.box.group > .head');
  };
  const clipped = (node, box) => {
    for (let at = node.parentElement; at && at !== box; at = at.parentElement) {
      if (cut(at)) { return true; }
      if (at.tagName === 'DETAILS' && !at.open && node.closest('summary') === null) { return true; }
    }
    return false;
  };
  for (const box of document.querySelectorAll(root + ' .box')) {
    const edge = box.getBoundingClientRect().right;
    for (const node of box.querySelectorAll('*')) {
      const rect = node.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) { continue; }
      if (clipped(node, box)) { continue; }
      const said = box.getAttribute('data-card') + ': ' + node.tagName.toLowerCase() + '.' +
        (node.getAttribute('class') || '').split(' ').join('.');
      if (rect.right > edge + 0.5) { found.push(said + ' (right edge ' + Math.round(rect.right - edge) + ' px past)'); }
      if (node instanceof SVGElement || ['INPUT', 'SELECT', 'TEXTAREA'].includes(node.tagName)) { continue; }
      if (node.scrollWidth > node.clientWidth + 1 && node.clientWidth > 0 && !cut(node)) {
        found.push(said + ' (' + node.scrollWidth + ' px of content in ' + node.clientWidth + ')');
      }
    }
  }
  return found;
}"""


#: **What passes a summary line's edge, a section's or the summary's** (the summary and editor
#: design's "How it is judged done": "no text past its line or the editor's edge"): each line's
#: mark, name and value inside its line, each section's header inside its section and each
#: section inside the summary; a text cut short with an ellipsis is a line's design (its whole in
#: the line's `title`, the header's in its own), so it is found only where no title holds it; and
#: the page scrolling across.
_LINE_OVERRUNS = """(root) => {
  const found = [];
  const past = (inner, outer) => inner.right > outer.right + 0.5 || inner.left < outer.left - 0.5 ||
    inner.bottom > outer.bottom + 0.5 || inner.top < outer.top - 0.5;
  for (const line of document.querySelectorAll(root + ' > .summary .line')) {
    const edge = line.getBoundingClientRect();
    for (const part of line.children) {
      const rect = part.getBoundingClientRect();
      if (rect.width > 0 && past(rect, edge)) { found.push(line.getAttribute('data-open') + ': ' + part.className); }
      if (part.scrollWidth > part.clientWidth + 1 && !line.getAttribute('title')) {
        found.push(line.getAttribute('data-open') + ': ' + part.className + ' cut with no title');
      }
    }
  }
  const whole = document.querySelector(root + ' > .summary').getBoundingClientRect();
  for (const section of document.querySelectorAll(root + ' > .summary .ssec')) {
    const head = section.querySelector(':scope > h4') || section.querySelector(':scope > .skeep > h4');
    if (past(head.getBoundingClientRect(), section.getBoundingClientRect())) { found.push('header ' + head.textContent); }
    if (head.scrollWidth > head.clientWidth + 1 && !head.title) { found.push('header cut ' + head.textContent); }
    if (past(section.getBoundingClientRect(), whole)) { found.push('section ' + section.getAttribute('data-section')); }
  }
  if (document.documentElement.scrollWidth > window.innerWidth) { found.push('the page scrolls across'); }
  return found;
}"""

#: **What passes the editor's edge, or its box's, for every setting opened in turn**: each line
#: of the tab clicked (its own `click()`, so no pointer press holds a frame), two animation frames
#: let pass so its drawings' pane is drawn beside it (the setting drawings plan's Task 7), then
#: every shown node in the editor whose right edge passes the editor's -- the pane's SVG and its
#: text measured too, never skipped -- each text of the pane's drawings inside its drawing, every
#: caption and word of the pane with no more content than room, and `_OVERRUNS` on the box shown.
_EDITOR_OVERRUNS = """async (root) => {
  const overruns = """ + _OVERRUNS + """;
  const found = [];
  const editor = document.querySelector(root + ' > .editing');
  const frames = () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
  for (const line of document.querySelectorAll(root + ' > .summary .line[data-open]')) {
    line.click();
    await frames();
    const pane = editor.querySelector(':scope > .drawings');
    if (pane && !pane.hidden) {
      for (const text of pane.querySelectorAll('svg:not(.measure) text')) {
        const box = text.getBoundingClientRect();
        const drawing = text.ownerSVGElement.getBoundingClientRect();
        if (box.left < drawing.left - 0.5 || box.right > drawing.right + 0.5) {
          found.push(line.getAttribute('data-open') + ': drawing text past its drawing');
        }
      }
      for (const node of pane.querySelectorAll(':scope > p, figcaption, figcaption *, :scope > .words, :scope > .words *')) {
        if (node.scrollWidth > node.clientWidth + 1 && node.clientWidth > 0) {
          found.push(line.getAttribute('data-open') + ': ' + node.tagName.toLowerCase() + '.' +
            (node.getAttribute('class') || '') + ' cut in the drawings');
        }
      }
    }
    const edge = editor.getBoundingClientRect().right;
    for (const node of editor.querySelectorAll('*')) {
      const rect = node.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) { continue; }
      const shut = node.parentElement && node.parentElement.closest('details:not([open])');
      if (shut && node.closest('summary') === null) { continue; }
      if (rect.right > edge + 0.5) {
        found.push(line.getAttribute('data-open') + ': ' + node.tagName.toLowerCase() + '.' +
          (node.getAttribute('class') || '') + ' past the editor by ' + Math.round(rect.right - edge));
      }
    }
    found.push(...overruns(root));
  }
  return found;
}"""


def test_no_text_passes_its_box_at_three_widths(rig, tmp_path):
    """The PI, trying the console in Safari (2026-11-19): "text overruns the boxes, eg, color
    section". At 1024, 1280 and 1440 wide, on the Task parameters and the Training tabs, no
    summary line's text passes its line (`_LINE_OVERRUNS`), and with each setting opened in turn
    no text passes the editor or its box (`_EDITOR_OVERRUNS`): not the color boxes, not the
    longest plain name, not the long refusal, not a drawn box's shapes; and again with every box's
    *more* and every New color panel open. Rewritten for the summary and editor design of
    2026-11-19 from the grid's boxes to the lines and the editor. Through the wire, in a real
    browser: run with `WLX_BROWSER=webkit` too, for Safari. **With each setting's drawings beside
    its box** (the setting drawings plan's Task 7): the frame carries the pop-out's description, so
    the box is measured at the editor's first column and the pane's SVG is measured with it."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path, drawings=_popout_description(tmp_path)))))
    page = rig.browser_page()
    for tab, root in (("t-task", "#params"), ("t-training", "#training-params")):
        page.click(f'label[for="{tab}"]')
        page.wait_for_selector(f"{root} .box", state="attached")
        assert page.locator(f"{root} > .summary .line").count() > 0, (tab, "the summary's lines")
        if root == "#params":
            assert page.locator("#params .box .clr").count() >= 2, "the color boxes are measured"
            # One for each section holding a color card: Colors, and the fixation point's since
            # the pop-out's revision gave its two looks their hues.
            assert page.locator("#params > .summary .line.newcolor").count() == 2
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": LAPTOP_H})
            assert page.evaluate(_LINE_OVERRUNS, root) == [], (tab, width)
            page.evaluate(f"document.querySelectorAll('{root} > .editing details')"
                          ".forEach((d) => {{ d.open = false; }})")
            assert page.evaluate(_EDITOR_OVERRUNS, root) == [], (tab, width, "closed")
            page.evaluate(f"document.querySelectorAll('{root} > .editing details')"
                          ".forEach((d) => {{ d.open = true; }})")
            assert page.evaluate(_EDITOR_OVERRUNS, root) == [], (tab, width, "open")
            assert page.evaluate(_LINE_OVERRUNS, root) == [], (tab, width, "after")


def _between_frame(tmp_path, own: bool):
    """**The fixation detection task's own rows** (`Session.parameters`), every task's two for the
    screen between trials among them (DISP-35); with `own`, its words as a task declaring
    `Trial.between` offers them, the longest: *background*, *task's own*, *gray*."""
    import _sessions
    from wl_xcon.dio import Simulated as Card
    from wl_xcon.link import ParamRow
    from wl_xcon.taskd import Session, SessionSpec
    from wl_xcon.welfare import Deployment, Simulated as Pump

    spec = SessionSpec(
        task="tasks/fixation_detection.py", allocation="tasks/allocation.py", root=tmp_path,
        session_id="2027-01-14_01", subject="A", trials=1, frame_period=1 / 240, seed=1,
        values={"between_trials": "background", "between_trials_gray": 0.0},
        bounds=_sessions.bounds(), already_delivered_today=0.0, deployment=Deployment.RIG_FIXED,
        geometry=DIRECT, session_kind="training", calibration=SRGB)
    session = Session(spec, card=Card(), pump=Pump())
    rows = {row[0]: ParamRow.of(*row) for row in session.parameters}
    if own:
        rows["between_trials"] = dataclasses.replace(
            rows["between_trials"], choices=("background", "task's own", "gray"),
            value="task's own")
        rows["between_trials_gray"] = dataclasses.replace(rows["between_trials_gray"], value=12.5)
    return frame(params=tuple(rows.values()))


@pytest.mark.parametrize("own", [False, True], ids=["declares-nothing", "declares-its-own"])
def test_the_screen_between_trials_boxes_are_every_tasks_and_no_text_passes_them(rig, tmp_path,
                                                                                  own):
    """**Every task's console has its boxes for the screen between trials** (DISP-35; the PI,
    2026-11-21): on the fixation detection task, which declares nothing of it, *Between trials*,
    what it shows as segments -- *background* and *gray*, and *task's own* where a task declares
    one -- and *Gray between trials*, its gray's luminance in cd/m², both in the Stimuli section,
    each line's plain name whole. **No text passes its line, its box or the editor**
    (`_LINE_OVERRUNS`, `_EDITOR_OVERRUNS`; the PI, 2026-11-20: "i hate unpolished elements") at
    1024, 1280 and 1440 wide, every *more* closed and open. With `WLX_SHOTS` set, each width's tab
    is saved there as a PNG, each box open in turn. Through the wire, in a real browser: run with
    `WLX_BROWSER=webkit` too, for Safari."""
    import os
    from pathlib import Path

    from _browser import ENGINE
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_between_frame(tmp_path, own))))
    page = rig.browser_page()
    page.click('label[for="t-task"]')
    names = ("between_trials", "between_trials_gray")
    for name in names:
        page.wait_for_selector(_b(name), state="attached")
    assert page.eval_on_selector_all(
        '#params > .summary .ssec[data-section="Stimuli"] .line[data-open]',
        "lines => lines.map((line) => line.getAttribute('data-open'))") == list(names)
    _open(page, "between_trials")
    page.wait_for_selector(_b("between_trials"), state="visible")
    words = ["background", "task's own", "gray"] if own else ["background", "gray"]
    assert page.evaluate(
        "(box) => Array.from(document.querySelectorAll(box + ' [data-choices=\"between_trials\"] "
        ".ch')).map((s) => s.getAttribute('data-choice'))", _b("between_trials")) == words
    _open(page, "between_trials_gray")
    assert page.locator(f'{_b("between_trials_gray")} input[data-param="between_trials_gray"]'
                        ).count() == 1
    shots = os.environ.get("WLX_SHOTS")
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        assert page.evaluate(_LINE_OVERRUNS, "#params") == [], width
        cut = page.eval_on_selector_all("#params > .summary .line > .ln", """names => names.filter(
            (name) => name.scrollWidth > name.clientWidth + 0.5).map((name) => name.textContent)""")
        assert cut == [], (width, cut)
        for opened in (False, True):
            page.evaluate("(open) => document.querySelectorAll('#params > .editing details')"
                          ".forEach((d) => { d.open = open; })", opened)
            assert page.evaluate(_EDITOR_OVERRUNS, "#params") == [], (width, opened)
        if shots:
            Path(shots).mkdir(parents=True, exist_ok=True)
            for name in names:
                _open(page, name)
                page.locator("#params").screenshot(path=str(
                    Path(shots) / f"task-7b-{ENGINE}-{'own' if own else 'nothing'}-{width}-"
                                  f"{name}.png"))

def test_an_open_more_stays_open_across_a_frame(rig):
    """The console interface rework's Task 5: a box's *more* a person opened stays open when a
    frame replaces the boxes (as a section does, `applySections`), and one they closed again stays
    closed; the frame's news shows in it. In a real browser: run with `WLX_BROWSER=webkit` too, for
    Safari."""
    from wl_xcon.link import ParamRow

    def rows(why):
        return (ParamRow.of("fix_hold", "s", 0.0, None, 0.5, False, why={"low": why}),
                ParamRow.of("timeout", "s", 0.0, None, 2.0, False))

    _offer(rig, 40, params=rows("below 0 cannot be"))
    page = rig.browser_page()
    page.click('label[for="t-task"]')
    _more(page)
    page.click('#params .box[data-card="timeout"] > details.more > summary')
    _offer(rig, 41, params=rows("a reason of trial 41"))
    _arrived(page, 41)
    # `text_content`: the editor shows one box, and `inner_text` reads no box it hides.
    rig.wait_for(lambda: "a reason of trial 41" in page.text_content("#params"))

    assert page.evaluate("[document.querySelector('#params .box[data-card=\"fix_hold\"] > "
                         "details.more').open, document.querySelector('#params "
                         ".box[data-card=\"timeout\"] > details.more').open]") == [True, False]


def test_the_first_setting_starts_within_260px_at_1280x800(rig, tmp_path):
    """The design's "How it is judged done": "the first setting within the first 260 px at 1280 ×
    800" (the layout review's finding 4: about 500 px went before it), which the summary and
    editor design makes the first summary line's (its call: "The 260 px rule becomes: the first
    summary line within 260 px of the top at 1280 × 800"). Measured from the top of the page,
    unscrolled, on the Task parameters tab: the one bar that stays in view (the console interface
    rework's Task 8) put the session's details behind *session*, so the tabs follow it."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path))))
    page = rig.browser_page()
    page.set_viewport_size({"width": 1280, "height": 800})
    page.click('label[for="t-task"]')
    page.wait_for_selector("#params .box", state="attached")
    assert page.locator("#params > .summary .line").count() > 0, "the summary's lines"

    top = page.evaluate("document.querySelector('#params > .summary .line').getBoundingClientRect()"
                        ".top + window.scrollY")
    assert top <= 260, top


def test_every_popout_line_is_above_the_fold_at_1280x800(rig, tmp_path):
    """The summary and editor design's goal 1: "all of the pop-out's Task parameters fit above
    the editor on a 1280 × 800 screen with the top bar", judged as its call says: the pop-out as
    built, at 1280 × 800 with the demo screen's column shown (as in the PI's try-out), no banner,
    the drafts bar at the window's foot (fixed, not in the flow; none here), the last summary
    line's bottom within 800 px, unscrolled. Through the wire, in a real browser: run with
    `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path, demo=True))))
    page = rig.browser_page()
    page.set_viewport_size({"width": 1280, "height": LAPTOP_H})
    page.click('label[for="t-task"]')
    page.wait_for_selector("#params .box", state="attached")
    assert page.locator("#params > .summary .line").count() > 0, "the summary's lines"
    assert page.is_visible("#demo-pane"), "the demo screen's column is shown"
    assert not page.is_visible("#stream") and not page.is_visible("#drafts")

    bottoms = page.evaluate("""() => Array.from(document.querySelectorAll(
        '#params > .summary .line')).map((line) => [line.getAttribute('data-open'),
        line.getBoundingClientRect().bottom + window.scrollY])""")
    assert len(bottoms) >= 15, bottoms
    below = [(name, round(bottom)) for name, bottom in bottoms if bottom > LAPTOP_H]
    assert below == [], below
    # In columns (the design's goal 1): two at 1280 wide beside the demo screen, as wide as the
    # longest plain name a task may declare with its value (the ledger's ruling for the build's
    # Task 2, which the four of the design cut: `test_no_popout_name_is_cut_at_1280`).
    columns = page.evaluate("""() => new Set(Array.from(document.querySelectorAll(
        '#params > .summary > .ssec')).map((section) => Math.round(
        section.getBoundingClientRect().left))).size""")
    assert columns == 2, columns


#: **The special kinds' shares** (`popout_search.py`'s Special trials), by name.
SHARES = ("target_absent_percent", "odd_place_empty_percent", "distractor_alone_percent",
          "odd_one_alone_percent")


def _heads_kept(page, root: str = "#params") -> list:
    """Each section of subsections alone whose header stands in another column than its first
    subsection, or at a column's foot with nothing under it, by name: the header stranded."""
    return page.evaluate("""(root) => Array.from(document.querySelectorAll(
        root + ' > .summary > .ssec')).filter((section) => !section.querySelector(':scope > .line')
        && section.querySelector('.ssec')).filter((section) => {
          const head = section.querySelector(':scope > h4, :scope > .skeep > h4');
          const first = section.querySelector('.ssec');
          const h = head.getBoundingClientRect(), f = first.getBoundingClientRect();
          return Math.round(h.left) !== Math.round(f.left) || f.top < h.bottom - 1;
        }).map((section) => section.getAttribute('data-section'))""", root)


#: **The special trials' shares a test sets** (the PI, 2026-11-20, "Shorter line, no cut"): all at
#: 0, one at 10, two on, all at 10 and all at 100, each with the line it says.
SHARE_CASES = (
    ({}, "none"),
    ({"target_absent_percent": 10}, "absent 10%"),
    ({"target_absent_percent": 10, "odd_place_empty_percent": 5}, "absent 10% · empty 5%"),
    (dict.fromkeys(SHARES, 10), "4 kinds · 40% of trials"),
    (dict.fromkeys(SHARES, 100), "4 kinds · 400% of trials"),
)


@pytest.mark.parametrize("width", [1024, 1280, 1440])
def test_turning_special_trials_on_moves_nothing_in_the_summary(rig, tmp_path, width):
    """The pop-out revision's whole-build review, I1 (the summary and editor design's anti-goal:
    "the page jumping under the pointer"): **the summary's columns are sized from the widest value
    each setting can show** (`web._widest`), never from the values in force, and a group's line by
    its name. On the pop-out's own rows at 1024, 1280 and 1440 wide, 800 high, the demo screen's
    column shown, the four shares at 0, one at 10, two on, all at 10 and all at 100 move no line,
    no header, the legend nor the editor's top, and keep the columns; and **a section of subsections
    alone keeps its header with its first subsection** in its column (WebKit left "Stimuli · 16
    settings" alone at a column's foot). **And the Special trials line is never cut** (the PI,
    2026-11-20, from his try-out: "Shorter line, no cut"): it says only the shares that are on, in
    short words, "none" with every share at 0, or, where those would not fit, how many kinds and
    their sum -- its value never wider than its box (`scrollWidth <= clientWidth`) -- and its title
    holds every share whole. In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import decode, encode

    made = _popout_own(tmp_path, demo=True)
    labels = {row.name: row.label for row in made.params if row.name in SHARES}

    def offer(shares, trial):
        rig.hub.offer(decode(encode(dataclasses.replace(made, trial_index=trial, params=tuple(
            dataclasses.replace(row, value=shares.get(row.name, 0)) if row.name in SHARES else row
            for row in made.params)))))

    offer({}, 40)
    page = rig.browser_page()
    page.set_viewport_size({"width": width, "height": LAPTOP_H})
    page.click('label[for="t-task"]')
    page.wait_for_selector("#params > .summary .line", state="visible")
    _arrived(page, 40)
    before = _rects(page)
    assert before[-1][0] == "editing", before[-1]
    assert _heads_kept(page) == []
    line = '#params > .summary .line[data-open="Special trials"]'
    for trial, (shares, said) in enumerate(SHARE_CASES, start=41):
        offer(shares, trial)
        _arrived(page, trial)
        page.wait_for_function(f"() => document.querySelector({line!r} + ' > .lv')"
                               f".textContent === {said!r}")
        assert _rects(page) == before, shares
        assert _heads_kept(page) == [], shares
        shown = page.evaluate(f"""() => {{ const lv = document.querySelector({line!r} + ' > .lv');
            return [lv.scrollWidth, lv.clientWidth]; }}""")
        assert shown[0] <= shown[1], (shares, said, shown)
        title = page.get_attribute(line, "title")
        for name, label in labels.items():
            assert f"{label} {shares.get(name, 0)}%" in title, (name, title)


def test_the_special_trials_line_says_the_rest_are_normal_search(rig, tmp_path):
    """The pop-out revision's plan, Amendments, item 4 (the console interface design's goal 8:
    "the remainder shown as "normal search""; the PI, 2026-11-19, "One box after Timing"): **the
    special trials are one box, its section right after Timing**, read as one sentence, and after
    it the trials it leaves normal -- "70 normal search" from the shares in force, as the rig
    renders it -- and while a draft is open, from the box's own fields as they are typed: "40
    normal search", "none normal search" at 100, and past 100 the warning's own words after it; a
    field emptied counts none, and Discard says the values in force again. Through the wire, in a
    real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon import web
    from wl_xcon.check import IN_PROPORTION
    from wl_xcon.link import decode, encode

    made = _popout_own(tmp_path)
    shares = {"target_absent_percent": 20, "odd_place_empty_percent": 10}
    made = dataclasses.replace(made, params=tuple(
        dataclasses.replace(row, value=shares[row.name]) if row.name in shares else row
        for row in made.params))
    rig.hub.offer(decode(encode(made)))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    page.wait_for_selector("#params > .summary .line", state="visible")
    sections = page.eval_on_selector_all("#params > .summary > .ssec", "(all) => all.map((one) => "
                                         "one.getAttribute('data-section'))")
    assert sections[:3] == ["Timing", "Special trials", "Gaze windows"], sections
    _open(page, "Special trials")
    box = _b("Special trials")
    rest = f"{box} > .editor > .gr"
    assert page.text_content(rest) == "70 normal search"
    assert web._rest_said(30) == "70 normal search"

    page.fill(f'{box} input[data-param="distractor_alone_percent"]', "30")
    assert page.text_content(rest) == "40 normal search"
    page.fill(f'{box} input[data-param="odd_one_alone_percent"]', "40")
    assert page.text_content(rest) == "none normal search" == web._rest_said(100)
    page.fill(f'{box} input[data-param="odd_one_alone_percent"]', "45")
    assert page.text_content(rest) == f"none normal search: {IN_PROPORTION}" == web._rest_said(105)
    page.fill(f'{box} input[data-param="odd_one_alone_percent"]', "")
    assert page.text_content(rest) == "40 normal search"
    page.click(f"{box} [data-discard]")
    page.wait_for_function(f"() => document.querySelector({rest!r}).textContent === "
                           f"'70 normal search'")


def _rects(page, root: str = "#params") -> list:
    """Where everything above the editor stands: each summary line, each section's header, the
    legend and the find box, in page coordinates."""
    return page.evaluate("""(root) => Array.from(document.querySelectorAll(
        root + ' > .summary .line, ' + root + ' > .summary .ssec > h4, ' + root +
        ' > .summary .skeep > h4, ' + root + ' > .legend, ' +
        root + ' > .editing')).map((node) => { const r = node.getBoundingClientRect();
        return [node.getAttribute('data-open') || node.className, Math.round(r.left * 10),
                Math.round((r.top + window.scrollY) * 10), Math.round(r.width * 10),
                Math.round(r.height * 10)]; })""", root)


def test_a_click_opens_a_setting_and_nothing_above_moves(rig, tmp_path):
    """The summary and editor design's goal 2 and its anti-goal ("the page jumping under the
    pointer: opening a setting changes nothing above the editor"): at 1280 × 800 the editor first
    says "click a setting above to change it"; a click on a summary line opens that setting's box
    there, alone, its line pressed; and opening three in turn -- a drawn hold with its long
    refusal, the pairings' grid, a whole count -- leaves every line, every header, the legend and
    the editor's top where they were. Through the wire, in a real browser: run with
    `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path))))
    page = rig.browser_page()
    page.set_viewport_size({"width": 1280, "height": LAPTOP_H})
    page.click('label[for="t-task"]')
    lines = page.locator("#params > .summary .line[data-open]")
    assert lines.count() == page.locator("#params > .editing > .box").count() + 2, (
        "a line for every box, and the New color… of Colors and of the fixation point")
    assert _opened(page) == ["click a setting above to change it"]
    before = _rects(page)
    editor_top = before[-1][2]
    heights = page.eval_on_selector_all(
        "#params > .summary .line", "lines => lines.map((line) => line.getBoundingClientRect().height)")
    assert len(set(heights)) == 1 and 18 <= heights[0] <= 22, heights

    for name in ("fix_hold", "pairings", "set_size"):
        _open(page, name)
        assert _opened(page) == [name], name
        pressed = page.eval_on_selector_all(
            "#params > .summary .line[aria-pressed='true']",
            "lines => lines.map((line) => line.getAttribute('data-open'))")
        assert pressed == [name], (name, pressed)
        after = _rects(page)
        assert after[:-1] == before[:-1], name
        assert after[-1][2] == editor_top, name
    assert page.is_visible(f'{_b("set_size")} input[data-param="set_size"]')
    assert rig.dispatch.seen == [], "opening a setting sends nothing"


def test_the_opened_setting_survives_a_frame_and_a_reload(rig):
    """The summary and editor design's goal 5: the setting opened stays opened across a frame that
    changes it, a tab switch and a reload, kept per task in the browser's own storage
    (`wlx.opened.<task>`); another task's settings open with nothing opened, and the first task's
    opens again on return. Replaces `test_sections_open_as_last_left_per_task`: the sections no
    longer fold. In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    _sectioned(rig)
    page = rig.browser_page()
    page.click('label[for="t-task"]')
    assert _opened(page) == ["click a setting above to change it"]
    _open(page, "fix_window")
    assert _opened(page) == ["fix_window"]

    from wl_xcon.link import ParamRow, decode, encode
    rows = (ParamRow.of("fix_hold", "s", 0.1, 1.0, 0.3, False, section="Timing"),
            ParamRow.of("fix_window", "deg", 0.0, 9.0, 3.5, False, section="Gaze windows",
                        changed=True),
            ParamRow.of("fix_size", "deg", 0.0, 9.0, 0.5, False, section="Stimuli/fixation point"))
    line = '#params > .summary .line[data-open="fix_window"]'
    page.evaluate("(line) => { document.querySelector(line).wlxSame = true; }", line)
    rig.hub.offer(decode(encode(frame(params=rows, trial_index=41))))
    _until(page, "document.querySelector('#params input[data-param=\"fix_window\"]')"
                 ".value === '3.50'")
    assert _opened(page) == ["fix_window"]
    # The line takes the frame's value in place, its node kept (`patchLine`).
    # Degrees said short on the line (the ledger's ruling for the build's Task 2).
    assert page.text_content(f"{line} > .lv") == "3.50°"
    assert page.evaluate("(line) => document.querySelector(line).wlxSame === true", line)
    assert "changed" in page.get_attribute(line, "class").split()
    page.click('label[for="t-runtime"]')
    page.click('label[for="t-task"]')
    assert _opened(page) == ["fix_window"]
    _open(page, "fix_size")
    kept = page.evaluate("window.localStorage.getItem('wlx.opened.tasks/fixation_detection.py')")
    assert kept == "fix_size"

    page.reload()
    page.click('label[for="t-task"]')
    assert _opened(page) == ["fix_size"]
    assert page.is_visible(f'{_b("fix_size")} input[data-param="fix_size"]')

    _sectioned(rig, task="tasks/popout_search.py", trial_index=42)
    _until(page, "document.querySelector('#params .summary').getAttribute('data-task')"
                 " === 'tasks/popout_search.py'")
    assert _opened(page) == ["click a setting above to change it"]
    _sectioned(rig, trial_index=43)
    _until(page, "document.querySelector('#params .summary').getAttribute('data-task')"
                 " === 'tasks/fixation_detection.py'")
    assert _opened(page) == ["fix_size"]


def test_an_opened_setting_that_is_gone_shows_the_placeholder(rig):
    """The plan's Review Focus 2: the setting opened disappears -- a run without it, a group
    regrouped -- and the editor falls back to "click a setting above to change it", the stored
    name dropped, so it does not come back with the setting, and nothing is raised into the page.
    In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    errors = []
    page = _task6_page(rig, params=_group_rows(), groups=_move_up())
    page.on("pageerror", lambda error: errors.append(str(error)))
    key = "wlx.opened.tasks/fixation_detection.py"
    assert page.locator('#params > .summary .line[data-open="set_size"]').count() == 1
    _open(page, "set_size")
    assert _opened(page) == ["set_size"]

    _offer(rig, 41, params=tuple(row for row in _group_rows() if row.name != "set_size"),
           groups=_move_up())
    _until(page, "document.querySelector('#params .box[data-card=\"set_size\"]') === null")
    assert _opened(page) == ["click a setting above to change it"]
    assert page.evaluate(f"window.localStorage.getItem('{key}')") is None
    _offer(rig, 42, params=_group_rows(), groups=_move_up())
    _until(page, "document.querySelector('#params .box[data-card=\"set_size\"]') !== null")
    assert _opened(page) == ["click a setting above to change it"], "dropped, not kept"

    _open(page, "Move up")
    assert _opened(page) == ["Move up"]
    _offer(rig, 43, params=_group_rows(), groups=())
    _until(page, "document.querySelector('#params .box[data-card=\"move_up_bar\"]') !== null")
    assert _opened(page) == ["click a setting above to change it"]
    assert page.evaluate(f"window.localStorage.getItem('{key}')") is None
    assert page.locator('#params > .summary .line[aria-pressed="true"]').count() == 0
    assert errors == []


def test_a_group_line_opens_its_sentence(rig):
    """The summary and editor design's goal 6: a group is one line -- its title, its settings'
    values joined -- and one editor, its sentence with its fields in place and one Apply, which
    sends one `apply_many` of what it changed under one command id, as its box did on the grid.
    In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import ApplyMany, SetParameter

    page = _task6_page(rig, params=_group_rows(), groups=_move_up())
    line = '#params > .summary .line[data-open="Move up"]'
    assert page.locator(line).count() == 1, "a group is one line"
    assert page.text_content(f"{line} > .ln") == "Move up"
    assert page.text_content(f"{line} > .lv") == "80% · 50"
    assert page.locator('#params > .summary .line[data-open="move_up_bar"]').count() == 0

    _open(page, "Move up")
    assert _opened(page) == ["Move up"]
    box = _b("Move up")
    assert page.eval_on_selector_all(
        f"{box} .editor .sentence > *",
        "parts => parts.map((p) => p.matches('.gs') ? p.textContent : '[' +"
        " p.querySelector('input').value + ']')"
    ) == ["Move up when at least ", "[80]", " of the last ", "[50]", " answers are right"]
    page.fill(f'{box} input[data-param="move_up_bar"]', "90")
    page.fill(f'{box} input[data-param="move_up_window"]', "51")
    assert page.locator(f"{box} [data-apply]").count() == 1
    page.click(f"{box} [data-apply]")
    rig.wait_for(lambda: rig.dispatch.seen)
    time.sleep(0.3)  # housekeeping: room for a wrong second send to arrive

    (sent,) = rig.dispatch.seen
    assert type(sent) is ApplyMany and sent.cid
    assert [(type(change), change.name, change.value) for change in sent.changes] == [
        (SetParameter, "move_up_bar", 0.9), (SetParameter, "move_up_window", 51.0)]


def test_new_color_opens_from_the_colors_section(rig):
    """The summary and editor design's call "Colors: the *New color…* panel opens from the Colors
    section's header in the summary, into the editor": the Colors section's lines end with *New
    color…*, which opens its section's panel in the editor, unfolded, the color boxes hidden; what
    is typed in it stays across a frame; opening a color box hides it again. In a real browser:
    run with `WLX_BROWSER=webkit` too, for Safari."""
    from pathlib import Path

    from wl_xcon.link import ParamRow, decode, encode
    from wl_xcon.photometry import ColorSet

    isohue = ColorSet.load(Path(__file__).parent / "fixtures" / "isohue_design.json")
    color = {
        "sets": {"isohue": {"apex": list(isohue.apex), "luminance_cd_m2": 15.0,
                            "design": dict(isohue.design),
                            "hues": {hue: {"xy": list(xy), "srgb": "#808080"}
                                     for hue, xy in isohue.colors.items()}}},
        "set": "isohue", "hue": "green", "approximate": True,
        "saturation": {"setting": None, "value": 1.0, "cd_m2": 15.0},
        "luminance": {"setting": None, "value": 15.0, "cd_m2": 15.0, "set_wide": False},
    }
    rows = (ParamRow.of("fix_hold", "s", 0.1, 1.0, 0.3, False, section="Timing"),
            ParamRow.of("odd_color", "appearance", None, None, None, False, source="run",
                        color=color, section="Colors"),
            ParamRow.of("distractor_color", "appearance", None, None, None, False, source="run",
                        color=color, section="Colors"))
    rig.hub.offer(decode(encode(frame(params=rows))))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    colors = page.eval_on_selector_all(
        '#params > .summary .ssec[data-section="Colors"] > .line',
        "lines => lines.map((line) => line.getAttribute('data-open'))")
    assert colors == ["odd_color", "distractor_color", "new-color:Colors"], colors

    _open(page, "new-color:Colors")
    assert _opened(page) == ["Colors"]
    assert page.evaluate("document.querySelector('#params > .editing > [data-newc=\"Colors\"]').open")
    page.fill('[data-newc="Colors"] input[data-newc-name]', "violet")
    rig.hub.offer(decode(encode(frame(params=rows, trial_index=41))))
    _arrived(page, 41)
    assert _opened(page) == ["Colors"]
    assert page.input_value('[data-newc="Colors"] input[data-newc-name]') == "violet"
    _open(page, "odd_color")
    assert _opened(page) == ["odd_color"]
    assert not page.is_visible('[data-newc="Colors"]')


def test_runtime_still_needed_reads_as_words_at_three_widths(rig):
    """The workflow review's F12: Runtime's "Still needed" drew `this block has no percentage
    rule, so this changes nothing here` one letter per line down 950 px. At 1024, 1280 and 1440
    wide, each sentence of the pane's rows is at least eight ems wide and no taller than three of
    its lines. In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(frame(rule=None, clearing=False, owed={"ecc 10": 18}))))
    page = rig.browser_page()
    page.wait_for_selector("#rt-need .kv .nm", state="visible")
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        shapes = page.evaluate("""() => Array.from(document.querySelectorAll('#rt-need .kv > .nm'))
          .map((span) => {
            const rect = span.getBoundingClientRect();
            const line = parseFloat(getComputedStyle(span).lineHeight) ||
              1.4 * parseFloat(getComputedStyle(span).fontSize);
            const em = parseFloat(getComputedStyle(span).fontSize);
            return [span.textContent.slice(0, 40), rect.width / em, rect.height / line];
          })""")
        assert any("no percentage rule" in said for said, _, _ in shapes), shapes
        narrow = [(said, round(wide, 1), round(tall, 1)) for said, wide, tall in shapes
                  if wide < 8 or tall > 3.2]
        assert narrow == [], (width, narrow)


# --- the console interface rework's Task 6: drafts, Apply, Apply all and withdraw ---------------
#
# The PI, 2026-11-19: "i prefer an apply button in each box for making a change". Nothing a box
# holds is sent until its Apply, Enter in one of its fields, or Apply all; each box says where it
# stands in one status line (the plan's "Words on the page"); a frame is patched box by box, so a
# press lands on a node no frame replaced. Through the wire, in a real browser: each runs in
# Chromium in the suite and in WebKit (`WLX_BROWSER=webkit`), for Safari, by the builder.

def _b(name: str, root: str = "#params") -> str:
    return f'{root} .box[data-card="{name}"]'


def _say(page, name: str, root: str = "#params") -> str:
    return page.text_content(f"{_b(name, root)} > .status > .say").strip()


def _says(rig, page, name: str, said: str, root: str = "#params", start: bool = False) -> None:
    """Wait until box `name`'s status line says `said` (or starts with it), failing with what it
    said instead."""
    end = time.monotonic() + WAIT_S
    while time.monotonic() < end:
        now = _say(page, name, root)
        if (now.startswith(said) if start else now == said):
            return
        page.wait_for_timeout(50)
    pytest.fail(f"{name}'s status line says {_say(page, name, root)!r}, not {said!r}")


def _classes(page, name: str, root: str = "#params") -> list:
    return page.get_attribute(_b(name, root), "class").split()


def _head(page, name: str, root: str = "#params") -> str:
    return page.text_content(f"{_b(name, root)} > .head .now").strip()


def _bar(page) -> str | None:
    """The drafts bar's words, or None while it is hidden."""
    if not page.is_visible("#drafts"):
        return None
    return page.text_content("#drafts-say").strip()


def _sent_of(rig, kind) -> list:
    return [seen for seen in rig.dispatch.seen if isinstance(seen, kind)]


def _task6_rows(hold=0.3, deadline=0.6, size=4, **over):
    """A Timing section's two holds, a whole count in Stimuli and the reward size, each as the rig
    makes their rows (`ParamRow.of`): `fix_hold` 0.1 to 1 s at a 0.05 step, `set_size` 1 to 36
    whole; `over` replaces fields of a row by its name."""
    from wl_xcon.link import ParamRow

    rows = {
        "fix_hold": ParamRow.of("fix_hold", "s", 0.1, 1.0, hold, False, source="task", step=0.05,
                                section="Timing"),
        "response_deadline": ParamRow.of("response_deadline", "s", 0.2, 2.0, deadline, False,
                                         source="task", step=0.05, section="Timing"),
        "set_size": ParamRow.of("set_size", "objects", 1.0, 36.0, size, False, source="task",
                                whole=True, step=1.0, section="Stimuli"),
        "reward_correct": ParamRow.of("reward_correct", "mL", 0.0, 0.4, 0.15, True, step=0.01),
    }
    for name, fields in over.items():
        rows[name] = dataclasses.replace(rows[name], **fields)
    return tuple(rows.values())


def _task6_page(rig, trial=40, **fields):
    _offer(rig, trial, params=fields.pop("params", _task6_rows()), **fields)
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    page.wait_for_selector(_b("fix_hold"), state="visible")
    return page


def test_nothing_is_sent_until_apply(rig):
    """The design's goal 2: typing, −/+ (Shift-click steps ten times as far) and a segment of the
    fixed/drawn switch each make a draft the box shows as *not sent*, and nothing is sent -- past
    the 600 ms the old fields and arrows waited before sending on their own; the head still says
    the value in force; a frame arriving leaves every draft; the drafts bar counts them in the
    boxes' order."""
    from wl_xcon.link import ParamRow

    wait = ParamRow.of("wait", "s", 0.05, 2.0, 0.5, False, source="task", step=0.05,
                       switch="drawn", section="Timing")
    page = _task6_page(rig, params=_task6_rows() + (wait,))

    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.5")
    page.click(f'{_b("set_size")} [data-dir="1"]')
    page.click(f'{_b("set_size")} [data-dir="1"]', modifiers=["Shift"])
    page.click(f'{_b("wait")} [data-switch="drawn"]')
    page.fill(f'{_b("wait")} [data-fields="non_aging"] input[data-form="shortest"]', "0.4")
    page.fill(f'{_b("wait")} [data-fields="non_aging"] input[data-form="longest"]', "0.9")
    _offer(rig, 41, params=_task6_rows() + (wait,))
    _arrived(page, 41)
    time.sleep(0.8)  # housekeeping: past the old fields' and arrows' 600 ms

    assert rig.dispatch.seen == []
    for name in ("fix_hold", "set_size", "wait"):
        assert _say(page, name) == "not sent", name
        assert "draft" in _classes(page, name), name
    assert page.input_value(f'{_b("set_size")} input[data-param="set_size"]') == "15"
    assert page.input_value(f'{_b("fix_hold")} input[data-param="fix_hold"]') == "0.5"
    assert _head(page, "fix_hold") == "0.30 s"
    assert _head(page, "set_size") == "4 objects"
    assert page.is_visible(f'{_b("wait")} [data-side="drawn"]')
    assert _bar(page) == "3 edits not sent: fix_hold, wait, set_size"
    assert "draft" not in _classes(page, "response_deadline")


def test_escape_leaves_a_drawn_settings_shape_select_and_returns_to_its_line(rig, tmp_path):
    """The pop-out revision's whole-build review, M3 (the summary and editor design's goal 7): in
    a drawn setting's editor **Esc leaves the shape `<select>`**, and a second Esc returns to the
    setting's summary line, as from a field. In a real browser: run with `WLX_BROWSER=webkit` too,
    for Safari."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path))))
    page = rig.browser_page()
    _sign_in(page)
    page.set_viewport_size({"width": 1280, "height": LAPTOP_H})
    page.click('label[for="t-task"]')
    _open(page, "fix_hold")
    shape = f'{_b("fix_hold")} select'
    page.focus(shape)
    assert page.evaluate("document.activeElement.tagName") == "SELECT"
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.tagName") != "SELECT"
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.getAttribute('data-open')") == "fix_hold"


def test_enter_applies_and_escape_undoes(rig):
    """The controls review's F7, as the design takes it: in a box's field Esc puts the box back to
    the value in force, the field keeping focus, and a second Esc leaves the field; ↑ and ↓ step
    it, Shift ten steps; Enter is Apply, sending the box's one change under a command id of the
    page's own, and the box says *sending…* until a frame answers it."""
    from wl_xcon.link import SetParameter

    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'

    page.fill(field, "0.5")
    assert _say(page, "fix_hold") == "not sent"
    page.press(field, "Escape")
    assert page.input_value(field) == "0.30"
    assert _say(page, "fix_hold") == "0.10 to 1.00"
    assert page.evaluate("document.activeElement.getAttribute('data-param')") == "fix_hold"
    page.press(field, "Escape")
    assert page.evaluate("document.activeElement.getAttribute('data-param')") is None

    size = f'{_b("set_size")} input[data-param="set_size"]'
    page.focus(size)
    page.press(size, "ArrowUp")
    assert page.input_value(size) == "5"
    page.press(size, "Shift+ArrowUp")
    assert page.input_value(size) == "15"
    page.press(size, "Escape")
    assert page.input_value(size) == "4"

    page.fill(field, "0.45")
    page.press(field, "Enter")
    rig.wait_for(lambda: rig.dispatch.seen)
    _says(rig, page, "fix_hold", "sending…")

    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.value, sent.by.name) == (
        SetParameter, "fix_hold", 0.45, "Jake Westerberg")
    assert isinstance(sent.cid, str) and 1 <= len(sent.cid) <= 64
    assert page.is_disabled(f'{_b("fix_hold")} [data-apply]')


def test_a_draft_equal_to_the_value_in_force_is_no_draft(rig):
    """The controls review's §2, rule 4: typing a value back to the one in force, as a number
    (`0.3` is `0.30`), or stepping away and back, clears *not sent*: no draft, no Apply, nothing
    in the drafts bar."""
    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'

    page.fill(field, "0.8")
    assert _say(page, "fix_hold") == "not sent" and _bar(page) == "1 edit not sent: fix_hold"
    page.fill(field, "0.3")
    assert _say(page, "fix_hold") == "0.10 to 1.00"
    assert "draft" not in _classes(page, "fix_hold")
    assert not page.is_visible(f'{_b("fix_hold")} [data-apply]')
    assert _bar(page) is None
    page.click(f'{_b("set_size")} [data-dir="1"]')
    assert _say(page, "set_size") == "not sent"
    page.click(f'{_b("set_size")} [data-dir="-1"]')
    assert _say(page, "set_size") == "1 to 36 · whole number"
    assert _bar(page) is None
    assert rig.dispatch.seen == []


def test_the_box_walks_through_its_states(rig):
    """The design's goal 4, every outcome in one reserved line: *not sent* → *sending…* →
    *waiting · you* (the rig's staged row naming the page's command id, the head
    saying what waits, *withdraw* offered) → *in force from trial N*; then *refused <value> ·
    <reason>*, the draft kept for correction with Apply live; and *in force, with a warning*."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Applied, Refused, Staged

    jake = Box("Jake Westerberg")
    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'

    page.fill(field, "0.5")
    assert _say(page, "fix_hold") == "not sent"
    page.click(f'{_b("fix_hold")} [data-apply]')
    rig.wait_for(lambda: rig.dispatch.seen)
    assert _say(page, "fix_hold") == "sending…"
    cid = rig.dispatch.seen[-1].cid
    _offer(rig, 41, params=_task6_rows(), staged=(Staged("fix_hold", 0.3, 0.5, jake, False, cid=cid),))
    _says(rig, page, "fix_hold", "waiting · you")
    assert _head(page, "fix_hold") == "0.30 → 0.50 s"
    assert page.is_visible(f'{_b("fix_hold")} [data-withdraw="{cid}"]')
    assert "staged" in _classes(page, "fix_hold") and "draft" not in _classes(page, "fix_hold")
    _offer(rig, 42, params=_task6_rows(0.5, fix_hold={"applied": Applied(42, str(jake))}))
    _says(rig, page, "fix_hold", "in force from trial 42")
    assert page.input_value(field) == "0.50"

    page.fill(field, "0.95")
    page.press(field, "Enter")
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    again = rig.dispatch.seen[-1].cid
    why = ("'fix_hold' at 0.95 is refused, and the previous value stands: the hold and the time "
           "to acquire the point no longer fit inside the timeout")
    _offer(rig, 43, params=_task6_rows(0.5, fix_hold={"applied": Applied(42, str(jake))}),
           refusals=(Refused("fix_hold", jake, why, cid=again, value=0.95),))
    _says(rig, page, "fix_hold", "refused 0.95 · the hold and the time to acquire", start=True)
    assert page.input_value(field) == "0.95"
    assert {"refused", "draft"} <= set(_classes(page, "fix_hold"))
    assert page.is_visible(f'{_b("fix_hold")} [data-apply]')
    assert not page.is_disabled(f'{_b("fix_hold")} [data-apply]')

    page.fill(f'{_b("response_deadline")} input[data-param="response_deadline"]', "0.8")
    page.click(f'{_b("response_deadline")} [data-apply]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 3)
    warned = "crowded-array: 12 objects on a 6° ring leave 1.1° between windows of 1.6°"
    _offer(rig, 44, params=_task6_rows(0.5, 0.8, fix_hold={"applied": Applied(42, str(jake))},
                                       response_deadline={"applied": Applied(44, str(jake)),
                                                          "warned": (warned,)}),
           refusals=(Refused("fix_hold", jake, why, cid=again, value=0.95),))
    _says(rig, page, "response_deadline", "in force, with a warning · from trial 44")
    assert "warned" in _classes(page, "response_deadline")


def test_a_later_accepted_change_clears_the_refusal(rig):
    """The design's goal 4: "a refusal is cleared by a later accepted change of that setting". The
    frame keeps its last refusals, so the rig still sends this one after a later change of the
    setting was staged and applied; the box says the change in force, not the old refusal, and so
    does its summary line, the rig's ! dropped (the summary and editor build's Task 2: the page's
    "cleared-refusal marks")."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Applied, Refused, Staged

    jake = Box("Jake Westerberg")
    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    page.fill(field, "0.95")
    page.press(field, "Enter")
    rig.wait_for(lambda: rig.dispatch.seen)
    refused = (Refused("fix_hold", jake, "'fix_hold' at 0.95 is refused, and the previous value "
                       "stands: it does not fit", cid=rig.dispatch.seen[-1].cid, value=0.95),)
    _offer(rig, 41, params=_task6_rows(), refusals=refused)
    _says(rig, page, "fix_hold", "refused 0.95 · it does not fit")

    page.fill(field, "0.4")
    page.press(field, "Enter")
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    cid = rig.dispatch.seen[-1].cid
    _offer(rig, 42, params=_task6_rows(), refusals=refused,
           staged=(Staged("fix_hold", 0.3, 0.4, jake, False, cid=cid),))
    _says(rig, page, "fix_hold", "waiting · you")
    _offer(rig, 43, params=_task6_rows(0.4, fix_hold={"applied": Applied(43, str(jake))}),
           refusals=refused)

    _says(rig, page, "fix_hold", "in force from trial 43")
    assert "refused" not in _classes(page, "fix_hold")
    assert "applied" in _classes(page, "fix_hold")
    assert page.get_attribute(_line("fix_hold"), "data-said").startswith("refused 0.95"), (
        "the rig's line still says the refusal")
    assert _marked(page, "fix_hold") == ("", "0.40 s", "fix_hold · 0.40 s · in force from trial 43")
    assert "refused" not in page.get_attribute(_line("fix_hold"), "class").split()


def test_apply_all_sends_one_command_and_both_take_effect_on_one_trial(rig):
    """The design's goal 2: "Apply all stages them together, on the same trial". Two drafts, one
    press: one `apply_many` of both changes under one command id; both boxes say *sending…*, then
    *waiting* as the rig stages them under that id, and *in force from trial 41* together."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Applied, ApplyMany, SetParameter, Staged

    jake = Box("Jake Westerberg")
    page = _task6_page(rig)
    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.5")
    page.fill(f'{_b("response_deadline")} input[data-param="response_deadline"]', "0.8")
    assert _bar(page) == "2 edits not sent: fix_hold, response_deadline"

    page.click("#drafts-apply")
    rig.wait_for(lambda: rig.dispatch.seen)
    time.sleep(0.3)  # housekeeping: room for a wrong second send to arrive

    (sent,) = rig.dispatch.seen
    assert type(sent) is ApplyMany and sent.by.name == "Jake Westerberg"
    assert [(type(change), change.name, change.value) for change in sent.changes] == [
        (SetParameter, "fix_hold", 0.5), (SetParameter, "response_deadline", 0.8)]
    assert _say(page, "fix_hold") == _say(page, "response_deadline") == "sending…"
    assert _bar(page) is None
    _offer(rig, 41, params=_task6_rows(), staged=(
        Staged("fix_hold", 0.3, 0.5, jake, False, cid=sent.cid),
        Staged("response_deadline", 0.6, 0.8, jake, False, cid=sent.cid)))
    _says(rig, page, "response_deadline", "waiting · you")
    assert _say(page, "fix_hold") == "waiting · you"
    applied = Applied(41, str(jake))
    _offer(rig, 42, params=_task6_rows(0.5, 0.8, fix_hold={"applied": applied},
                                       response_deadline={"applied": applied}))
    _says(rig, page, "response_deadline", "in force from trial 41")
    assert _say(page, "fix_hold") == "in force from trial 41"


def test_a_reward_box_is_left_out_of_apply_all_and_says_so(rig):
    """The design's call (XC-527): a reward size is sent alone, by its own Apply, never in Apply
    all and never withdrawn, and its box says so ("sent alone · cannot be withdrawn"); the bar says
    so too, and Apply all sends the rest without it."""
    from wl_xcon.actor import Box
    from wl_xcon.link import ApplyMany, SetParameter, Staged

    page = _task6_page(rig)
    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.5")
    page.fill(f'{_b("reward_correct")} input[data-param="reward_correct"]', "0.2")

    assert _say(page, "reward_correct") == "not sent · sent alone · cannot be withdrawn"
    assert _bar(page) == ("2 edits not sent: fix_hold, reward_correct · reward_correct is sent "
                          "alone, by its own Apply")
    page.click("#drafts-apply")
    rig.wait_for(lambda: rig.dispatch.seen)
    (together,) = rig.dispatch.seen
    assert type(together) is ApplyMany and [c.name for c in together.changes] == ["fix_hold"]
    assert _bar(page) == "1 edit not sent: reward_correct · reward_correct is sent alone, by its own Apply"
    assert page.is_disabled("#drafts-apply")
    assert _say(page, "reward_correct") == "not sent · sent alone · cannot be withdrawn"

    page.click(f'{_b("reward_correct")} [data-apply]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    alone = rig.dispatch.seen[-1]
    assert (type(alone), alone.name, alone.value) == (SetParameter, "reward_correct", 0.2)
    _offer(rig, 41, params=_task6_rows(), staged=(
        Staged("reward_correct", 0.15, 0.2, Box("Jake Westerberg"), True, cid=alone.cid),))
    _says(rig, page, "reward_correct", "waiting · you")
    assert page.locator(f'{_b("reward_correct")} [data-withdraw]').count() == 0


def test_withdraw_on_one_box_says_it_takes_back_the_whole_act(rig):
    """The design's call: "withdrawing from any of its boxes withdraws all of it, and the box says
    so first". Three applied together each offer *withdraw all 3*, its title naming them; one
    press sends one `withdraw` of the act's id, and all three go back to the value in force,
    saying so. And the plan's Review Focus 3: a withdrawal after the boundary passed is refused,
    "already in force from trial N", and the box says it is in force."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Applied, Refused, Staged, Withdraw

    jake = Box("Jake Westerberg")
    page = _task6_page(rig)
    for name, value in (("fix_hold", "0.5"), ("response_deadline", "0.8"), ("set_size", "6")):
        page.fill(f'{_b(name)} input[data-param="{name}"]', value)
    page.click("#drafts-apply")
    rig.wait_for(lambda: rig.dispatch.seen)
    cid = rig.dispatch.seen[-1].cid
    staged = (Staged("fix_hold", 0.3, 0.5, jake, False, cid=cid),
              Staged("response_deadline", 0.6, 0.8, jake, False, cid=cid),
              Staged("set_size", 4, 6, jake, False, cid=cid))
    _offer(rig, 41, params=_task6_rows(), staged=staged)
    _says(rig, page, "set_size", "waiting · you")

    for name in ("fix_hold", "response_deadline", "set_size"):
        button = f'{_b(name)} [data-withdraw="{cid}"]'
        assert page.text_content(button) == "withdraw all 3", name
        assert page.get_attribute(f'{_b(name)} .wd', "title") == (
            "withdraws the 3 applied together: fix_hold, response_deadline, set_size")
    page.click(f'{_b("set_size")} [data-withdraw="{cid}"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    assert _say(page, "fix_hold") == "withdrawing…"
    _offer(rig, 42, params=_task6_rows(), withdrawals=(cid,))
    for name, value in (("fix_hold", "0.30"), ("response_deadline", "0.60"), ("set_size", "4")):
        _says(rig, page, name, "withdrawn · it never applied")
        assert page.input_value(f'{_b(name)} input[data-param="{name}"]') == value, name
    taken = rig.dispatch.seen[-1]
    assert (type(taken), taken.cid) == (Withdraw, cid)
    assert len(_sent_of(rig, Withdraw)) == 1

    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    page.fill(field, "0.5")
    page.press(field, "Enter")
    rig.wait_for(lambda: len(rig.dispatch.seen) == 3)
    late = rig.dispatch.seen[-1].cid
    _offer(rig, 43, params=_task6_rows(), staged=(Staged("fix_hold", 0.3, 0.5, jake, False, cid=late),))
    _says(rig, page, "fix_hold", "waiting · you")
    assert page.text_content(f'{_b("fix_hold")} [data-withdraw]') == "withdraw"
    page.click(f'{_b("fix_hold")} [data-withdraw="{late}"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 4)
    why = (f"the change sent as '{late}' is not withdrawn: it is already in force from trial 44, "
           "so nothing of it waits to be taken back; change the setting again to move it")
    _offer(rig, 44, params=_task6_rows(0.5, fix_hold={"applied": Applied(44, str(jake))}),
           refusals=(Refused("withdraw", jake, why, cid=late),))
    _says(rig, page, "fix_hold", "not withdrawn · it is already in force from trial 44", start=True)
    assert "applied" in _classes(page, "fix_hold")
    assert page.input_value(field) == "0.50"


def test_a_withdrawal_answered_after_the_next_frame_still_puts_the_box_back(rig):
    """A withdrawal's answer may come after the frame that shows the act no longer waiting (found
    under the suite's load in the console interface rework's Task 7, on
    `test_withdraw_on_one_box_says_it_takes_back_the_whole_act`): that frame has not applied the
    act, so the box keeps no draft of what it sent, and once the answer comes it goes back to the
    value in force, saying it was withdrawn. The rig here answers the withdrawal a second late."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Staged, Withdraw

    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    page.fill(field, "0.5")
    page.press(field, "Enter")
    rig.wait_for(lambda: rig.dispatch.seen)
    cid = rig.dispatch.seen[-1].cid
    _offer(rig, 41, params=_task6_rows(),
           staged=(Staged("fix_hold", 0.3, 0.5, Box("Jake Westerberg"), False, cid=cid),))
    _says(rig, page, "fix_hold", "waiting · you")
    page.evaluate("document.activeElement.blur()")

    rig.dispatch.delay = 1.0
    page.click(f'{_b("fix_hold")} [data-withdraw="{cid}"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    _offer(rig, 42, params=_task6_rows(), withdrawals=(cid,))
    _arrived(page, 42)
    assert _say(page, "fix_hold") != "not sent" and _bar(page) is None

    _says(rig, page, "fix_hold", "withdrawn · it never applied")
    assert page.input_value(field) == "0.30" and _bar(page) is None
    assert [type(seen) for seen in rig.dispatch.seen][-1] is Withdraw


def test_a_withdrawal_is_said_done_only_on_the_rigs_word(rig):
    """The whole-build review's I1, its probe: a withdrawal answered *sent* whose act waits no more
    has not been shown withdrawn -- a frame in which the change is in force instead (the boundary
    applied it before the press arrived) leaves the box saying *withdrawing…*, never "withdrawn ·
    it never applied"; the rig's refusal that follows is said. And a withdrawal the rig did is
    said withdrawn only on the frame that lists its act (`Telemetry.withdrawals`)."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Applied, Refused, Staged

    jake = Box("Jake Westerberg")
    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    page.fill(field, "0.5")
    page.press(field, "Enter")
    rig.wait_for(lambda: rig.dispatch.seen)
    cid = rig.dispatch.seen[-1].cid
    _offer(rig, 41, params=_task6_rows(), staged=(Staged("fix_hold", 0.3, 0.5, jake, False, cid=cid),))
    _says(rig, page, "fix_hold", "waiting · you")
    page.evaluate("document.activeElement.blur()")
    page.click(f'{_b("fix_hold")} [data-withdraw="{cid}"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    rig.wait_for(lambda: page.text_content("#sent").strip().startswith("sent"))

    in_force = _task6_rows(0.5, fix_hold={"applied": Applied(42, str(jake))})
    _offer(rig, 42, params=in_force)
    _arrived(page, 42)
    assert _say(page, "fix_hold") == "withdrawing…"
    assert float(page.input_value(field)) == 0.5
    why = (f"the change sent as '{cid}' is not withdrawn: it is already in force from trial 42, "
           "so nothing of it waits to be taken back; change the setting again to move it")
    _offer(rig, 43, params=in_force, refusals=(Refused("withdraw", jake, why, cid=cid),))
    _says(rig, page, "fix_hold", "not withdrawn · it is already in force from trial 42", start=True)

    page.fill(field, "0.6")
    page.press(field, "Enter")
    rig.wait_for(lambda: len(rig.dispatch.seen) == 3)
    again = rig.dispatch.seen[-1].cid
    _offer(rig, 44, params=in_force, refusals=(Refused("withdraw", jake, why, cid=cid),),
           staged=(Staged("fix_hold", 0.5, 0.6, jake, False, cid=again),))
    _says(rig, page, "fix_hold", "waiting · you")
    page.evaluate("document.activeElement.blur()")
    page.click(f'{_b("fix_hold")} [data-withdraw="{again}"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 4)
    _offer(rig, 45, params=in_force, refusals=(Refused("withdraw", jake, why, cid=cid),))
    _arrived(page, 45)
    assert _say(page, "fix_hold") == "withdrawing…"
    _offer(rig, 46, params=in_force, refusals=(Refused("withdraw", jake, why, cid=cid),),
           withdrawals=(again,))
    _says(rig, page, "fix_hold", "withdrawn · it never applied")
    assert page.input_value(field) == "0.50"


def test_an_act_the_rig_never_answers_lets_its_box_go(rig):
    """The whole-build review's I2, its probe: an Apply answered *sent* that no frame then answers
    -- here another person's 0.35 comes into force and nothing names the act -- never leaves its
    box *sending…* with Apply, Discard and Esc dead. Esc lets it go at once, the box back to the
    value in force, saying the rig has not confirmed it, once a frame has come without the rig's
    word (before one, see the next test); and left alone, `ANSWER_FRAMES` frames
    later the box says so itself, the edit a draft again, Apply and Discard live, until its news
    changes."""
    from wl_xcon.link import Applied

    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    other = _task6_rows(0.35, fix_hold={"applied": Applied(41, "Kim")})
    unconfirmed = "not confirmed by the rig · check the value in force"

    page.fill(field, "0.5")
    page.evaluate("document.getElementById('sent').textContent = ''")
    page.press(field, "Enter")
    rig.wait_for(lambda: rig.dispatch.seen)
    rig.wait_for(lambda: page.text_content("#sent").strip().startswith("sent"))
    assert page.is_disabled(f'{_b("fix_hold")} [data-discard]'), "held until a frame has come"
    _offer(rig, 41, params=other)
    _arrived(page, 41)
    assert _say(page, "fix_hold") == "sending…"
    assert not page.is_disabled(f'{_b("fix_hold")} [data-discard]'), "Discard lets it go"
    page.focus(field)
    page.press(field, "Escape")
    _says(rig, page, "fix_hold", unconfirmed)
    assert page.input_value(field) == "0.35" and _bar(page) is None

    page.fill(field, "0.5")
    page.evaluate("document.getElementById('sent').textContent = ''")
    page.press(field, "Enter")
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    rig.wait_for(lambda: page.text_content("#sent").strip().startswith("sent"))
    page.evaluate("document.activeElement.blur()")
    for trial in (42, 43):
        _offer(rig, trial, params=other)
        _arrived(page, trial)
        assert _say(page, "fix_hold") == "sending…", trial
    _offer(rig, 44, params=other)
    _says(rig, page, "fix_hold", unconfirmed)
    assert page.input_value(field) == "0.5" and "draft" in _classes(page, "fix_hold")
    assert not page.is_disabled(f'{_b("fix_hold")} [data-apply]')
    assert not page.is_disabled(f'{_b("fix_hold")} [data-discard]')
    _offer(rig, 45, params=_task6_rows(0.4, fix_hold={"applied": Applied(45, "Kim")}))
    _says(rig, page, "fix_hold", "not sent · Kim changed this from trial 45")


def test_enter_then_escape_before_a_frame_keeps_the_change_on_its_way(rig):
    """The fix wave's re-review, N1: type, Enter, Esc to leave the field -- the design's keys, done
    before the rig's next frame -- never discards a change the rig has: the line stays *sending…*,
    the field keeps the sent value, Discard stays held, Esc leaves the field, and the frame that
    then shows it waiting says *waiting · you*. Discard and Esc let an answered act go only once a
    frame has passed without the rig's word on it. Run in WebKit too, for Safari."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Staged

    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    page.fill(field, "0.5")
    page.evaluate("document.getElementById('sent').textContent = ''")
    page.press(field, "Enter")
    rig.wait_for(lambda: rig.dispatch.seen)
    rig.wait_for(lambda: page.text_content("#sent").strip().startswith("sent"))
    assert page.is_disabled(f'{_b("fix_hold")} [data-discard]'), "Discard held before any frame"
    page.press(field, "Escape")
    assert page.evaluate("document.activeElement.getAttribute('data-param')") is None, (
        "Esc with no draft leaves the field")
    assert _say(page, "fix_hold") == "sending…"
    assert page.input_value(field) == "0.5" and _bar(page) is None
    cid = rig.dispatch.seen[-1].cid
    _offer(rig, 41, params=_task6_rows(),
           staged=(Staged("fix_hold", 0.3, 0.5, Box("Jake Westerberg"), False, cid=cid),))
    _says(rig, page, "fix_hold", "waiting · you")
    assert page.input_value(field) == "0.5"


def test_a_fault_in_the_answers_handler_is_never_said_not_delivered(rig):
    """The whole-build review's M4: `deliver`'s "not delivered" is for a command that did not reach
    `wlx serve`, never for one whose answer came and whose handler then raised -- here a page fault
    made while the rig took a second to answer. The answer's own words stay."""
    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    page.fill(field, "0.5")
    rig.dispatch.delay = 1.0
    page.press(field, "Enter")
    rig.wait_for(lambda: rig.dispatch.seen)
    # The fault: `CSS.escape`, which the page's answer handler calls (`cardOf`), raises until the
    # page puts it back itself, 2.5 s on -- Playwright's own calls use it too, so none is made
    # meanwhile; what `#sent` says is gathered by the page as it changes.
    page.evaluate("""() => {
        const sent = document.getElementById('sent');
        window.__said = [];
        new MutationObserver(() => window.__said.push(sent.textContent.trim())).observe(
            sent, {childList: true, characterData: true, subtree: true});
        const escape = CSS.escape;
        CSS.escape = () => { throw new Error('a fault in the answer handler'); };
        setTimeout(() => { CSS.escape = escape; }, 2500);
    }""")
    time.sleep(3.0)  # housekeeping: the answer comes at 1 s, the page's fault ends at 2.5 s
    said = page.evaluate("window.__said")
    assert said and said[-1] == "sent: test", said
    assert not any(line.startswith("not delivered") for line in said), said


def test_a_change_under_a_draft_leaves_the_draft_and_says_who(rig):
    """The plan's Review Focus 4: someone else changes a setting under a trainer's draft (another
    console, a staircase, a revert): the draft is untouched, the head shows the new value in force,
    and the status says who changed it -- while it waits, and once it is in force; the trainer's
    Apply still sends the draft."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Applied, SetParameter, Staged

    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    page.fill(field, "0.8")
    _offer(rig, 41, params=_task6_rows(), staged=(
        Staged("fix_hold", 0.3, 0.6, Box("Ana"), False, cid="other-console-1"),))
    _arrived(page, 41)

    _says(rig, page, "fix_hold", "not sent · Ana (box, unverified) is changing this to 0.60")
    assert page.input_value(field) == "0.8"
    assert _head(page, "fix_hold") == "0.30 → 0.60 s"
    page.evaluate("document.activeElement.blur()")
    _offer(rig, 42, params=_task6_rows(0.6, fix_hold={"applied": Applied(42, "Ana (box, unverified)")}))
    _arrived(page, 42)
    _says(rig, page, "fix_hold", "not sent · Ana (box, unverified) changed this from trial 42")
    assert page.input_value(field) == "0.8"
    assert _head(page, "fix_hold") == "0.60 s"

    page.click(f'{_b("fix_hold")} [data-apply]')
    rig.wait_for(lambda: rig.dispatch.seen)
    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.value) == (SetParameter, "fix_hold", 0.8)


def _matrix_rows(trial):
    """The boxes a press is tried on, each with a head the frame of trial 41 changes: a plain
    field, a whole count's −/+, a timing switch, a pool's ticks (66, then 70: blue among green
    added), a color's swatches and a held setting's *hand back*."""
    from wl_xcon.link import ParamRow

    later = trial > 40
    color = {
        "sets": {"isohue": {"apex": [0.31272, 0.329], "luminance_cd_m2": 15.0, "design": None,
                            "hues": {"green": {"xy": [0.31324, 0.50711], "srgb": "#4a9a3e"},
                                     "red": {"xy": [0.45955, 0.32918], "srgb": "#c76f6a"}}}},
        "set": "isohue", "hue": "green", "approximate": True,
        "saturation": {"setting": None, "value": 1.0, "cd_m2": 15.0},
        "luminance": {"setting": None, "value": 15.0, "cd_m2": 15.0, "set_wide": False},
    }
    look = ParamRow.of("distractor_appearance", "appearance", None, None, None, False,
                       source="run", color=color, section="Colors")
    look = dataclasses.replace(look, words="Disc, " + ("darker" if later else "green"))
    return _task6_rows(0.35 if later else 0.3, size=6 if later else 4) + (
        ParamRow.of("wait", "s", 0.05, 2.0, 0.55 if later else 0.5, False, source="task",
                    step=0.05, switch="drawn", section="Timing"),
        ParamRow.of("gap", "s", 0.1, 2.0, 0.65 if later else 0.6, False, source="person",
                    conditions=("near",), step=0.05, section="Timing"),
        look, _pool_row(70 if later else 66))


_PRESSED = {
    "field": (_b("fix_hold") + ' input[data-param="fix_hold"]', "fix_hold", "0.35 s"),
    "stepper": (_b("set_size") + ' [data-dir="1"]', "set_size", "6 objects"),
    "segment": (_b("wait") + ' [data-switch="drawn"]', "wait", "0.55 s"),
    "tick": (_b("pairings") + ' input.tick[aria-label="green among red"]', "pairings",
             "3 of 12 pairs"),
    "swatch": (_b("distractor_appearance") + ' .hue[data-color="red"]', "distractor_appearance",
               "Disc, darker"),
    "apply": (_b("fix_hold") + " [data-apply]", "fix_hold", "0.35 s"),
    "withdraw": (_b("fix_hold") + " [data-withdraw]", "fix_hold", "0.35 → 0.50 s"),
    "hand back": (_b("gap") + ' [data-cmd="hand_back"]', "gap", "0.65 s"),
    # A summary line (the summary and editor build's Task 2: the plan's Review Focus 1).
    "line": ('#params > .summary .line[data-open="set_size"]', "set_size", "6 objects"),
    # Runtime's pinned line and its box's + there (the summary and editor build's Task 3).
    "pinned line": ('#pinned > .line[data-open="set_size"]', "set_size", "6 objects"),
    "pinned stepper": ('#pinned-editing > .box[data-pin="set_size"] [data-dir="1"]', "set_size",
                       "6 objects"),
}


@pytest.mark.parametrize("control", [
    "field", "stepper", "segment", "tick", "swatch", "apply", "withdraw", "hand back", "line",
    "pinned line", "pinned stepper"])
def test_a_press_during_frames_acts_once(rig, control):
    """The plan's Review Focus 1: a frame lands while a trainer presses a box's control -- a field,
    −/+, a segment of the switch, a tick, a swatch, Apply, *withdraw*, *hand back*, a summary line
    (the summary and editor build's Task 2, which opens its setting), Runtime's pinned line and
    its box's + there (the build's Task 3) -- a frame that
    changes that box's head and every neighbor's: the press acts once, and the box shows the
    frame's news after. The mouse goes down, the frame of trial 41 arrives, the mouse comes up.
    Run in WebKit too, where earlier fix rounds found a frame replacing the button under a press."""
    from wl_xcon.actor import Box
    from wl_xcon.link import HandBack, SetColor, SetParameter, Staged, Withdraw

    jake = Box("Jake Westerberg")
    page = _task6_page(rig, params=_matrix_rows(40))
    if control == "hand back":
        _more(page)
    if control.startswith("pinned"):
        _pin(page, "set_size")
        page.click('label[for="t-runtime"]')
        if control == "pinned stepper":
            page._page.click('#pinned > .line[data-open="set_size"]')
    staged = ()
    if control == "apply":
        page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.5")
    if control == "withdraw":
        page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.5")
        page.press(f'{_b("fix_hold")} input[data-param="fix_hold"]', "Enter")
        rig.wait_for(lambda: rig.dispatch.seen)
        staged = (Staged("fix_hold", 0.3, 0.5, jake, False, cid=rig.dispatch.seen[-1].cid),)
        _offer(rig, 40, params=_matrix_rows(40), staged=staged)
        _says(rig, page, "fix_hold", "waiting · you")
        page.evaluate("document.activeElement.blur()")
    before = len(rig.dispatch.seen)
    target, name, news = _PRESSED[control]

    page.hover(target)
    page.mouse.down()
    _offer(rig, 41, params=_matrix_rows(41), staged=staged)
    _arrived(page, 41)
    page.mouse.up()
    rig.wait_for(lambda: _head(page, name) == news)
    time.sleep(0.3)  # housekeeping: room for a wrong second send to arrive
    sent = rig.dispatch.seen[before:]

    if control == "field":
        field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
        assert page.evaluate("document.activeElement.getAttribute('data-param')") == "fix_hold"
        assert page.input_value(field) == "0.35", "an untouched field follows the frame"
        assert _say(page, "fix_hold") != "not sent"
        page.fill(field, "0.5")
        page.press(field, "Enter")
        rig.wait_for(lambda: len(rig.dispatch.seen) == before + 1)
        assert [(type(s), s.value) for s in rig.dispatch.seen[before:]] == [(SetParameter, 0.5)]
    elif control == "stepper":
        assert sent == []
        assert page.input_value(f'{_b("set_size")} input[data-param="set_size"]') == "5"
        assert _say(page, "set_size") == "not sent"
    elif control == "segment":
        assert sent == []
        assert page.is_visible(f'{_b("wait")} [data-side="drawn"]')
        assert _say(page, "wait") == "cannot send · wait's shortest needs a number"
    elif control == "tick":
        # The tick pressed stays a draft; the one the frame added follows it, untouched by hand;
        # its Apply sends the pool's number with both.
        assert sent == []
        assert page.is_checked(target) and page.is_checked(
            _b("pairings") + ' input.tick[aria-label="blue among green"]')
        assert _say(page, "pairings") == "not sent"
        page.click(f'{_b("pairings")} [data-apply]')
        rig.wait_for(lambda: len(rig.dispatch.seen) == before + 1)
        (ticked,) = rig.dispatch.seen[before:]
        assert (type(ticked), ticked.name, ticked.value) == (SetParameter, "pairings", 70 + 2048)
    elif control == "swatch":
        assert sent == []
        assert page.get_attribute(target, "aria-pressed") == "true"
        assert _say(page, "distractor_appearance") == "not sent"
        page.click(f'{_b("distractor_appearance")} [data-apply]')
        rig.wait_for(lambda: len(rig.dispatch.seen) == before + 1)
        (picked,) = rig.dispatch.seen[before:]
        assert (type(picked), picked.colorset, picked.color) == (SetColor, "isohue", "red")
    elif control == "apply":
        assert [(type(s), s.name, s.value) for s in sent] == [(SetParameter, "fix_hold", 0.5)]
        assert _say(page, "fix_hold") == "sending…"
    elif control == "withdraw":
        assert [(type(s), s.cid) for s in sent] == [(Withdraw, staged[0].cid)]
    elif control == "line":
        assert sent == [] and _opened(page) == ["set_size"]
        assert page.text_content(target + " > .lv") == "6"
    elif control == "pinned line":
        assert sent == [] and page._page.is_visible(_pinned("set_size"))
        assert page.get_attribute(target, "aria-pressed") == "true"
        assert page.text_content(target + " > .lv") == "6"
    elif control == "pinned stepper":
        assert sent == []
        assert page.input_value(f'{_pinned("set_size")} input[data-param="set_size"]') == "5"
        assert page.input_value(f'{_b("set_size")} input[data-param="set_size"]') == "5"
        assert _say(page, "set_size") == "not sent"
    else:
        assert [(type(s), s.name) for s in sent] == [(HandBack, "gap")]
    for neighbor, shown in (("response_deadline", "0.60 s"), ("set_size", "6 objects"),
                            ("wait", "0.55 s"), ("gap", "0.65 s")):
        assert _head(page, neighbor) == shown, neighbor


def test_tab_reaches_apply_on_every_box(rig):
    """The controls review's F7: in Safari, Tab did not reach a single button on a card (its
    default Tabs to fields and pop-ups only). From a box's field with a draft, Tab reaches that
    box's Discard and then its Apply, on every box, before leaving it: both carry `tabindex="0"`.
    Run in WebKit, where this is the test."""
    page = _task6_page(rig)
    for name, value in (("fix_hold", "0.5"), ("response_deadline", "0.8"), ("set_size", "6"),
                        ("reward_correct", "0.2")):
        field = f'{_b(name)} input[data-param="{name}"]'
        page.fill(field, value)
        page.focus(field)
        reached = []
        for _ in range(2):
            page.keyboard.press("Tab")
            reached.append(page.evaluate(
                "(() => { const at = document.activeElement; const box = at.closest('.box');"
                " return [box ? box.getAttribute('data-card') : null,"
                " at.getAttribute('data-discard') !== null ? 'Discard' :"
                " at.getAttribute('data-apply') !== null ? 'Apply' : at.tagName]; })()"))
        assert reached == [[name, "Discard"], [name, "Apply"]], (name, reached)


def test_drafts_survive_a_tab_switch_and_are_dropped_at_the_runs_end(rig):
    """The design's call: drafts are kept per setting across frames and tab switches, dropped at
    the run's end and on a reload, and closing the page with drafts asks once (`beforeunload`)."""
    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    page.fill(field, "0.5")
    page.click('label[for="t-training"]')
    _offer(rig, 41, params=_task6_rows())
    _arrived(page, 41)
    page.click('label[for="t-task"]')

    assert page.input_value(field) == "0.5" and _say(page, "fix_hold") == "not sent"
    asked = []
    page.on("dialog", lambda dialog: (asked.append(dialog.type), dialog.accept()))
    page.reload()
    page.click('label[for="t-task"]')
    assert page.input_value(field) == "0.30" and _bar(page) is None
    assert asked in ([], ["beforeunload"]), asked

    page.fill(field, "0.5")
    page.fill(f'{_b("set_size")} input[data-param="set_size"]', "6")
    page.evaluate("document.activeElement.blur()")
    _offer(rig, 42, params=_task6_rows(), phase="between_runs")
    _arrived(page, 42)
    rig.wait_for(lambda: page.input_value(field) == "0.30")
    assert page.input_value(f'{_b("set_size")} input[data-param="set_size"]') == "4"
    assert "draft" not in _classes(page, "fix_hold") and _bar(page) is None


def test_a_whole_box_refuses_a_point_at_the_keyboard_and_on_paste(rig):
    """The plan's Review Focus 5 and the design's goal 6: a whole setting's field takes no `.` at
    the keyboard, saying so; a fraction that arrives anyway -- pasted, here inserted as a paste
    inserts it, with no key pressed -- is *cannot send · whole numbers only*, its Apply off, Enter
    and Apply all sending nothing."""
    page = _task6_page(rig)
    field = f'{_b("set_size")} input[data-param="set_size"]'
    page.fill(field, "")
    page.type(field, "4.")
    assert page.input_value(field) == "4"
    assert _say(page, "set_size") == "whole numbers only"
    # The whole-build review's I5: the fraction's digits after a refused point are refused too, so
    # "12.5" never reads "125", and what was typed cannot be sent while it stands.
    page.type(field, "5")
    assert page.input_value(field) == "4" and _say(page, "set_size") == "whole numbers only"
    page.fill(field, "")
    page.type(field, "12.5")
    assert page.input_value(field) == "12"
    assert _say(page, "set_size") == "cannot send · whole numbers only"
    assert page.is_disabled(f'{_b("set_size")} [data-apply]')
    page.press(field, "Enter")
    time.sleep(0.3)  # housekeeping: room for a wrong send to arrive
    assert rig.dispatch.seen == []
    page.press(field, "Backspace")
    assert page.input_value(field) == "1" and _say(page, "set_size") == "not sent"
    page.type(field, "5")
    assert page.input_value(field) == "15", "a digit after any other edit is typed"

    page.fill(field, "")
    page.focus(field)
    page.keyboard.insert_text("4.5")
    assert page.input_value(field) == "4.5"
    assert _say(page, "set_size") == "cannot send · whole numbers only"
    assert "cannot" in _classes(page, "set_size")
    assert page.is_disabled(f'{_b("set_size")} [data-apply]')
    page.press(field, "Enter")
    assert _bar(page) == "1 edit not sent: set_size · set_size cannot send: whole numbers only"
    assert page.is_disabled("#drafts-apply")
    time.sleep(0.3)  # housekeeping: room for a wrong send to arrive
    assert rig.dispatch.seen == []


def test_an_act_refused_on_one_box_is_refused_on_every_box_of_it(rig):
    """The controls' ruling (the plan's Review Focus 2): a frame keeps only the last refusals, so a
    large act refused whole may not leave one on every box of it; any refusal carrying the act's
    id refuses all of it. A box of the act with no refusal of its own in the frame says it was
    refused with the changes applied together, its draft back; the one that has its own says it."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Refused

    page = _task6_page(rig)
    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.95")
    page.fill(f'{_b("response_deadline")} input[data-param="response_deadline"]', "0.8")
    page.click("#drafts-apply")
    rig.wait_for(lambda: rig.dispatch.seen)
    cid = rig.dispatch.seen[-1].cid
    _offer(rig, 41, params=_task6_rows(), refusals=(Refused(
        "fix_hold", Box("Jake Westerberg"), "'fix_hold' at 0.95 is refused, and the previous "
        "value stands: it does not fit; so none of the 2 applied together is staged", cid=cid,
        value=0.95),))

    _says(rig, page, "response_deadline", "refused · with the changes applied together")
    assert {"refused", "draft"} <= set(_classes(page, "response_deadline"))
    assert page.input_value(f'{_b("response_deadline")} input[data-param="response_deadline"]') == "0.8"
    assert _say(page, "fix_hold").startswith("refused 0.95 · it does not fit")
    assert _bar(page) == "2 edits not sent: fix_hold, response_deadline"


def test_a_box_the_find_box_hides_stays_hidden_while_its_act_is_out(rig):
    """The find box's mark is the page's own (`nofind`), kept when the script brings a box up to
    date: Apply all of a draft the find box now hides leaves it hidden while its act is out."""
    page = _task6_page(rig)
    page.fill(f'{_b("response_deadline")} input[data-param="response_deadline"]', "0.8")
    page.fill("#pfind", "fix_")
    assert not page.is_visible(_b("response_deadline")) and page.is_visible(_b("fix_hold"))
    rig.dispatch.delay = 2.0
    # Pressed and read in one turn of the page's script (the console interface rework's Task 8): a
    # box brought up to date as its act is sent keeps its mark, whatever answers or frames follow.
    assert page.evaluate("(() => { document.getElementById('drafts-apply').click(); return "
                         "document.querySelector('#params .box[data-card=\"response_deadline\"]')"
                         ".classList.contains('nofind'); })()")
    rig.wait_for(lambda: rig.dispatch.seen)

    assert _say(page, "response_deadline") == "sending…"
    assert not page.is_visible(_b("response_deadline")) and page.is_visible(_b("fix_hold"))


# --- the console interface rework's Task 7: the pairings grid, group boxes and percents ---------

#: The pop-out's four colors in its pool's order, each with a swatch as the rig sends one.
_POOL_COLORS = {"blue": "#2476c8", "purple": "#8a5cc2", "red": "#bf5c5c", "green": "#3f9a4a"}


def _pool_row(value=66, **fields):
    """A pool's setting's row as the rig makes it (`taskd.pool_members`): its twelve pairs in the
    pool's order -- blue among purple 1, blue among red 2 ... green among red 2048 -- `on` as
    `value` holds them, in the Colors section."""
    from wl_xcon.link import ParamRow, PoolMember

    pairs = [(odd, among) for odd in _POOL_COLORS for among in _POOL_COLORS if among != odd]
    members = tuple(
        PoolMember(bit=1 << at, odd=odd, among=among, odd_hex=_POOL_COLORS[odd],
                   among_hex=_POOL_COLORS[among], on=bool(value >> at & 1))
        for at, (odd, among) in enumerate(pairs))
    return ParamRow.of("pairings", "pairings", 1.0, 4095.0, value, False, source="run",
                       whole=True, step=1.0, section="Colors", members=members, **fields)


def _tick(name: str) -> str:
    return f'{_b("pairings")} input.tick[aria-label="{name}"]'


def test_pairings_are_a_grid_of_twelve_ticks(rig):
    """The design's goal 7 (the PI, 2026-11-19: "what are pairings?"; "4 × 4 grid, add or
    remove"): the pool's 66 shows as a grid of twelve ticks, blue among red and red among blue
    ticked, the diagonal empty; ticking green among red is a draft, nothing sent, and its Apply
    sends one `set` of the pool's number, 66 + 2048, as the record keeps it; a tick put back is no
    draft; unticking sends less, a pair taken away live as one is added. None ticked cannot be
    sent."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Applied, SetParameter, Staged

    jake = Box("Jake Westerberg")
    page = _task6_page(rig, params=_task6_rows() + (_pool_row(),))

    ticks = page.eval_on_selector_all(
        f'{_b("pairings")} input.tick', "ticks => ticks.map((t) => [t.getAttribute('aria-label'),"
        " Number(t.getAttribute('data-bit')), t.checked])")
    assert len(ticks) == 12 and [bit for _, bit, _ in ticks] == [1 << n for n in range(12)]
    assert [said for said, _, on in ticks if on] == ["blue among red", "red among blue"]
    assert page.eval_on_selector_all(f'{_b("pairings")} td.diag',
                                     "cells => cells.map((c) => c.children.length)") == [0] * 4
    assert _head(page, "pairings") == "2 of 12 pairs"
    assert "wide" in _classes(page, "pairings")

    page.click(_tick("green among red"))
    assert _say(page, "pairings") == "not sent" and rig.dispatch.seen == []
    assert _bar(page) == "1 edit not sent: pairings"
    page.click(_tick("green among red"))
    assert _say(page, "pairings") != "not sent" and _bar(page) is None
    page.click(_tick("green among red"))
    page.click(f'{_b("pairings")} [data-apply]')
    rig.wait_for(lambda: rig.dispatch.seen)
    time.sleep(0.3)  # housekeeping: room for a wrong second send to arrive
    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.value) == (SetParameter, "pairings", 66 + 2048)

    _offer(rig, 41, params=_task6_rows() + (_pool_row(),),
           staged=(Staged("pairings", 66.0, 2114.0, jake, False, cid=sent.cid),))
    _says(rig, page, "pairings", "waiting · you")
    assert _head(page, "pairings") == "2 of 12 pairs → 3 of 12 pairs"
    _offer(rig, 42, params=_task6_rows() + (_pool_row(2114, applied=Applied(42, str(jake))),))
    _says(rig, page, "pairings", "in force from trial 42")
    assert page.is_checked(_tick("green among red"))

    page.click(_tick("blue among red"))
    page.click(_tick("red among blue"))
    page.click(_tick("green among red"))
    assert _say(page, "pairings") == "cannot send · tick at least one pair"
    page.click(_tick("green among red"))
    page.click(f'{_b("pairings")} [data-apply]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    assert (rig.dispatch.seen[-1].name, rig.dispatch.seen[-1].value) == ("pairings", 2048)


def _group_rows(bar=0.8, window=50, **over):
    from wl_xcon.link import ParamRow

    rows = {
        "move_up_bar": ParamRow.of("move_up_bar", "fraction", 0.0, 1.0, bar, False,
                                   source="task", step=0.05, percent=True, label="Bar to move up",
                                   group="Move up", section="Rules"),
        "move_up_window": ParamRow.of("move_up_window", "answers", 1.0, 200.0, window, False,
                                      source="task", whole=True, step=1.0, label="Answers judged",
                                      group="Move up", section="Rules"),
    }
    for name, fields in over.items():
        rows[name] = dataclasses.replace(rows[name], **fields)
    return _task6_rows() + tuple(rows.values())


def _move_up():
    from wl_xcon.link import GroupRow

    return (GroupRow("Move up", ("move_up_bar", "move_up_window"),
                     "Move up when at least {move_up_bar} of the last {move_up_window} answers "
                     "are right", "Rules"),)


def test_a_group_box_applies_its_settings_together(rig):
    """The design's goal 8 and its call "withdraw takes back the whole act": a group's box is one
    box with one Apply -- its sentence with each field in place -- and that Apply sends one
    `apply_many` of the settings it changed under one command id, staged together or refused
    whole; its box says *sending…*, then *waiting · you*, and *withdraw all 2* takes the whole act
    back by that id. A group with one field changed still sends one `apply_many`. Its draft is
    named by the group in the drafts bar, and Apply all carries it."""
    from wl_xcon.actor import Box
    from wl_xcon.link import ApplyMany, SetParameter, Staged, Withdraw

    jake = Box("Jake Westerberg")
    page = _task6_page(rig, params=_group_rows(), groups=_move_up())
    box = _b("Move up")
    assert page.eval_on_selector_all(
        f"{box} .editor .sentence > *",
        "parts => parts.map((p) => p.matches('.gs') ? p.textContent : '[' +"
        " p.querySelector('input').value + ']' + (p.querySelector('.unit') ?"
        " p.querySelector('.unit').textContent : ''))"
    ) == ["Move up when at least ", "[80]%", " of the last ", "[50]", " answers are right"]
    assert page.locator('#params .box[data-card="move_up_bar"]').count() == 0

    page.fill(f'{box} input[data-param="move_up_bar"]', "90")
    page.click(f'{box} input[data-param="move_up_window"] ~ [data-dir="1"]')
    assert _say(page, "Move up") == "not sent" and rig.dispatch.seen == []
    assert _bar(page) == "1 edit not sent: Move up"
    page.click(f"{box} [data-apply]")
    rig.wait_for(lambda: rig.dispatch.seen)
    time.sleep(0.3)  # housekeeping: room for a wrong second send to arrive

    (sent,) = rig.dispatch.seen
    assert type(sent) is ApplyMany and sent.cid
    assert [(type(change), change.name, change.value) for change in sent.changes] == [
        (SetParameter, "move_up_bar", 0.9), (SetParameter, "move_up_window", 51.0)]
    assert _say(page, "Move up") == "sending…"
    staged = (Staged("move_up_bar", 0.8, 0.9, jake, False, cid=sent.cid),
              Staged("move_up_window", 50.0, 51.0, jake, False, cid=sent.cid))
    _offer(rig, 41, params=_group_rows(), groups=_move_up(), staged=staged)
    _says(rig, page, "Move up", "waiting · you")
    assert page.text_content(f"{box} [data-withdraw]") == "withdraw all 2"
    assert _head(page, "Move up") == "80 → 90 % · 50 → 51 answers"
    page.click(f'{box} [data-withdraw="{sent.cid}"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    assert (type(rig.dispatch.seen[-1]), rig.dispatch.seen[-1].cid) == (Withdraw, sent.cid)

    _offer(rig, 42, params=_group_rows(), groups=_move_up(), withdrawals=(sent.cid,))
    _says(rig, page, "Move up", "withdrawn · it never applied")
    page.fill(f'{box} input[data-param="move_up_window"]', "60")
    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.5")
    assert _bar(page) == "2 edits not sent: fix_hold, Move up"
    page.click(f"{box} [data-apply]")
    rig.wait_for(lambda: len(rig.dispatch.seen) == 3)
    alone = rig.dispatch.seen[-1]
    assert type(alone) is ApplyMany and [(c.name, c.value) for c in alone.changes] == [
        ("move_up_window", 60.0)]
    _offer(rig, 43, params=_group_rows(), groups=_move_up(), staged=(
        Staged("move_up_window", 50.0, 60.0, jake, False, cid=alone.cid),))
    _says(rig, page, "Move up", "waiting · you")
    assert _bar(page) == "1 edit not sent: fix_hold"


def test_a_percent_field_shows_80_and_sends_0_8(rig):
    """The design's call: "a fraction may be shown as a percent ... its steps, limits and the rig's
    sentences are converted on the page, and the setting, the command and the record keep the
    fraction": the bar's 0.8 shows as 80 with `%`, steps by 5 and stops at 100; typed back to 80 it
    is no draft; 80 is sent as 0.8, and 33.3 as 0.333 -- never 0.33299999999999996, the noise of
    33.3 / 100 -- and the value in force comes back as 33.3."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Applied, SetParameter

    jake = Box("Jake Westerberg")
    page = _task6_page(rig, params=_group_rows(), groups=())
    field = f'{_b("move_up_bar")} input[data-param="move_up_bar"]'
    assert page.input_value(field) == "80" and _head(page, "move_up_bar") == "80 %"
    assert page.text_content(f'{_b("move_up_bar")} .editor .unit') == "%"

    page.click(f'{_b("move_up_bar")} [data-dir="1"]')
    assert page.input_value(field) == "85" and _say(page, "move_up_bar") == "not sent"
    page.click(f'{_b("move_up_bar")} [data-dir="1"]', modifiers=["Shift"])
    assert page.input_value(field) == "100"
    page.fill(field, "80")
    assert _say(page, "move_up_bar") != "not sent" and _bar(page) is None
    page.fill(field, "90")
    page.fill(field, "80.0")
    assert _bar(page) is None, "80.0 is the 80 in force"

    page.fill(field, "33.3")
    page.press(field, "Enter")
    rig.wait_for(lambda: rig.dispatch.seen)
    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name) == (SetParameter, "move_up_bar")
    assert sent.value == 0.333 and repr(sent.value) == "0.333"
    _offer(rig, 41, params=_group_rows(0.333, move_up_bar={"applied": Applied(41, str(jake))}))
    _says(rig, page, "move_up_bar", "in force from trial 41")
    assert page.input_value(field) == "33.3" and _head(page, "move_up_bar") == "33.3 %"

    page.fill(field, "80")
    page.press(field, "Enter")
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    assert repr(rig.dispatch.seen[-1].value) == "0.8"


# --- the console interface rework's Task 8: the page around the boxes ---------------------------
#
# One bar that stays in view, the find box on both settings tabs, what is not sent counted where a
# person looks, pins to Runtime, the demo's keys folded, and the density that brings the page to
# the mock-up the PI approved (`ui-review/shots/layout/mockup.html`). Through the wire, in a real
# browser: each runs in Chromium in the suite and in WebKit (`WLX_BROWSER=webkit`), for Safari, by
# the builder.

def _rect(page, selector: str) -> dict:
    return page.evaluate("(s) => { const r = document.querySelector(s).getBoundingClientRect();"
                         " return {top: r.top, bottom: r.bottom, left: r.left, right: r.right,"
                         " height: r.height}; }", selector)


def test_the_top_bar_stays_in_view_while_settings_scroll(rig, tmp_path):
    """The design's call: "the top of the page becomes one bar that stays in view: state, trial,
    correct, fluid, cage time and the run's buttons; the session's details behind a *session*
    button" (the layout review's finding 4: *stop run*, *give reward* and the trial count scrolled
    away). At 1280 × 800 on the Task parameters tab, scrolled to its foot, the bar is still at the
    top of the window with the trial, the right answers, the fluid and the cage time, and the run's
    buttons in it; *stop run* there opens its confirm in view and sends nothing; the session's
    details are behind *session* on the settings tabs and shown on Runtime."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path, trial_index=9))))
    page = rig.browser_page()
    _sign_in(page)
    page.set_viewport_size({"width": 1280, "height": LAPTOP_H})
    assert page.is_visible("#head-id") and page.get_attribute("#session-btn", "aria-expanded") == "true"
    page.click('label[for="t-task"]')
    page.wait_for_selector("#params > .summary .line", state="visible")
    assert not page.is_visible("#head-id"), "the session's details are behind *session* here"
    assert page.get_attribute("#session-btn", "aria-expanded") == "false"
    # A tall setting opened, its reasons and its draw's profile shown, so the page runs past the
    # window (rewritten for the summary and editor design of 2026-11-19: one box is shown).
    _open(page, "fix_hold")
    page.click(f'{_b("fix_hold")} > details.more > summary')

    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    # One box shown, not the grid's twenty, so the page runs less far past the window than it did.
    assert page.evaluate("window.scrollY") > 100, "the settings scroll"
    bar = _rect(page, "#bar")
    assert abs(bar["top"]) < 1 and bar["bottom"] < 100, bar
    said = " ".join(page.text_content("#bar-nums").split())
    for word in ("trial 9", "correct", "fluid today", "cage"):
        assert word in said, (word, said)
    for cmd in ("pause", "mark", "reward", "stop"):
        button = _rect(page, f'#bar [data-cmd="{cmd}"]')
        assert bar["top"] <= button["top"] and button["bottom"] <= bar["bottom"], cmd
    last = page.evaluate("document.querySelector('#params > .editing > .box:not([hidden])')"
                         ".getBoundingClientRect().bottom")
    assert last <= LAPTOP_H + 1, "the opened box is scrolled up under the bar"

    page.click('#bar [data-cmd="stop"]')
    confirm = _rect(page, "#stop-confirm")
    assert page.is_visible("#stop-confirm") and 0 <= confirm["top"] and confirm["bottom"] <= LAPTOP_H
    page.click("#stop-no")
    page.click("#session-btn")
    assert page.is_visible("#head-id") and page.is_visible("#task-sel")
    assert page.get_attribute("#session-btn", "aria-expanded") == "true"
    page.click("#session-btn")
    assert not page.is_visible("#head-id")
    page.click('label[for="t-runtime"]')
    assert page.is_visible("#head-id"), "shown on Runtime"
    assert rig.dispatch.seen == []


def _found(page, root: str = "#params") -> list:
    """The summary lines the find box leaves undimmed, by the setting each opens (rewritten for
    the summary and editor design of 2026-11-19: the boxes are in the editor, one shown)."""
    return page.eval_on_selector_all(
        f"{root} > .summary .line[data-open]:not(.nofind):not(.newcolor)",
        "lines => lines.map((line) => line.getAttribute('data-open'))")


def test_find_matches_a_plain_name_a_code_name_and_a_section(rig):
    """The design's goal 5 ("the find box matches both, and section names") and the ledger's find
    ruling for Task 8: on both settings tabs, the find box finds a box by its plain name, its code
    name, or the name of a section it stands in -- a parent's finding its subsections' boxes -- and
    a group's box by its title and by each of its settings' plain and code names; each tab's box
    finds on its own tab alone; cleared, every box is shown again."""
    from wl_xcon.link import ParamRow

    rows = _group_rows() + (
        ParamRow.of("fix_window", "deg", 0.0, 9.0, 2.0, False, label="Fixation window",
                    section="Gaze windows"),
        ParamRow.of("fix_size", "deg", 0.0, 9.0, 0.5, False, section="Stimuli/fixation point"),
        ParamRow.of("move_back_bar", "fraction", 0.0, 1.0, 0.5, False, label="Bar to move back",
                    section="Training"),
        ParamRow.of("crowd_step", "objects", 1.0, 10.0, 1.0, False, whole=True, step=1.0,
                    section="Training/staircases"),
    )
    rows = tuple(dataclasses.replace(row, label="Fixation hold") if row.name == "fix_hold" else row
                 for row in rows)
    page = _task6_page(rig, params=rows, groups=_move_up())
    every = _found(page)
    assert {"fix_hold", "Move up", "fix_window", "fix_size", "set_size"} <= set(every)

    page.fill("#pfind", "fix_win")
    assert page.is_visible('#params > .summary .line[data-open="set_size"]'), (
        "a line not found is dimmed, not hidden (the summary and editor design's goal 8)")
    for typed, found in (("fixation hold", ["fix_hold"]), ("FIX_WIN", ["fix_window"]),
                         ("stimuli", ["set_size", "fix_size"]),
                         ("fixation point", ["fix_size"]), ("gaze", ["fix_window"]),
                         ("move up", ["Move up"]), ("answers judged", ["Move up"]),
                         ("move_up_window", ["Move up"]), ("rules", ["Move up"])):
        page.fill("#pfind", typed)
        assert _found(page) == found, typed
    page.click('label[for="t-training"]')
    assert set(_found(page, "#training-params")) == {"move_back_bar", "crowd_step"}, (
        "the Task parameters tab's find box finds there alone")
    for typed, found in (("bar to move back", ["move_back_bar"]), ("crowd_st", ["crowd_step"]),
                         ("staircases", ["crowd_step"]),
                         ("training", ["move_back_bar", "crowd_step"])):
        page.fill("#tfind", typed)
        assert _found(page, "#training-params") == found, typed
    page.fill("#tfind", "")
    page.click('label[for="t-task"]')
    page.fill("#pfind", "")
    assert _found(page) == every


def test_a_section_and_its_tab_count_the_edits_not_sent(rig):
    """The console interface rework's Task 8: each section's header counts what in it is not sent
    after the rig's counts ("Timing · 2 settings · 1 not sent"), a group's settings
    each once and a parent taking in its subsections, and each settings tab's label says how many
    while any exists; a frame keeps them, and Discard all clears them, leaving the rig's counts
    as they were."""
    from wl_xcon.link import ParamRow

    rows = _group_rows() + (
        ParamRow.of("crowd_step", "objects", 1.0, 10.0, 1.0, False, whole=True, step=1.0,
                    section="Training/staircases"),)
    page = _task6_page(rig, params=rows, groups=_move_up())

    def header(name, root="#params"):
        # The summary's section header (the summary and editor design of 2026-11-19).
        return " ".join(page.text_content(
            f'{root} .ssec[data-section="{name}"] > h4, '
            f'{root} .ssec[data-section="{name}"] > .skeep > h4').split())

    def tab(which):
        return " ".join(page.text_content(f'label[for="{which}"]').split())

    assert (header("Timing"), tab("t-task")) == ("Timing · 2 settings", "Task parameters")
    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.5")
    assert header("Timing") == "Timing · 2 settings · 1 not sent"
    assert tab("t-task") == "Task parameters · 1 not sent"
    page.fill(f'{_b("response_deadline")} input[data-param="response_deadline"]', "0.8")
    page.fill(f'{_b("Move up")} input[data-param="move_up_bar"]', "90")
    page.fill(f'{_b("Move up")} input[data-param="move_up_window"]', "51")
    assert header("Timing") == "Timing · 2 settings · 2 not sent"
    assert header("Rules") == "Rules · 2 settings · 2 not sent"
    assert header("Stimuli") == "Stimuli · 1 setting"
    assert tab("t-task") == "Task parameters · 4 not sent"
    page.click('label[for="t-training"]')
    page.fill(f'{_b("crowd_step", "#training-params")} input[data-param="crowd_step"]', "2")
    assert header("Training", "#training-params") == "Training · 1 setting · 1 not sent"
    assert header("Training/staircases", "#training-params") == (
        "staircases · 1 setting · 1 not sent")
    assert tab("t-training") == "Training · 1 not sent"
    _offer(rig, 41, params=rows, groups=_move_up())
    _arrived(page, 41)
    page.click('label[for="t-task"]')
    assert header("Timing") == "Timing · 2 settings · 2 not sent"
    page.click(f'{_b("fix_hold")} [data-discard]')
    assert header("Timing") == "Timing · 2 settings · 1 not sent"

    page.click("#drafts-discard")
    assert (header("Timing"), header("Rules"), tab("t-task"), tab("t-training")) == (
        "Timing · 2 settings", "Rules · 2 settings", "Task parameters",
        "Training")
    assert rig.dispatch.seen == []


#: Each text of a box that is cut short where it is drawn (`scrollWidth` past `clientWidth`): what
#: a person reads is what fits, so a test that reads `textContent` cannot tell (the whole-build
#: review's I4).
_CUT = """(selector) => Array.from(document.querySelectorAll(selector)).filter(
    (node) => node.scrollWidth > node.clientWidth + 0.5).map(
    (node) => [node.closest('.box').getAttribute('data-card'), node.className, node.textContent,
               node.scrollWidth, node.clientWidth])"""


def test_a_waiting_box_shows_what_waits_and_for_whom_at_three_widths(rig):
    """The whole-build review's I4: a box waiting for the next trial -- this page's change and
    another console's, beside *withdraw* -- shows the value in force and what waits in its head
    ("0.30 → 0.50 s") and who sent it on its status line, nothing of either cut short, at 1024, 1280
    and 1440 wide; and its height is its height at rest, its field where it was. Run in WebKit too,
    for Safari."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Staged

    jake, kim = Box("Jake Westerberg"), Box("Kim")
    rows = _task6_rows(fix_hold={"label": "Fixation hold, before the array is shown"})
    _offer(rig, 40, params=rows)
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    page.wait_for_selector(_b("fix_hold"), state="visible")
    names = ("fix_hold", "response_deadline", "set_size")

    def measured():
        return [(round(_rect(page, _b(name))["height"], 1),
                 round(_rect(page, f'{_b(name)} input[data-param="{name}"]')["top"], 1))
                for name in names]

    rests = {}
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        rests[width] = measured()
    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.5")
    page.click(f'{_b("fix_hold")} [data-apply]')
    rig.wait_for(lambda: rig.dispatch.seen)
    mine = rig.dispatch.seen[-1].cid
    _offer(rig, 41, params=rows, staged=(
        Staged("fix_hold", 0.3, 0.5, jake, False, cid=mine),
        Staged("response_deadline", 0.6, 0.85, kim, False, cid="other-1"),
        Staged("set_size", 4, 12, kim, False, cid="other-2")))
    _says(rig, page, "fix_hold", "waiting · you")
    _says(rig, page, "response_deadline", "waiting · Kim", start=True)
    assert page.get_attribute(f'{_b("fix_hold")} > .status > .say', "title") == (
        "waiting for the next trial · you")
    assert _head(page, "fix_hold") == "0.30 → 0.50 s"
    assert _head(page, "response_deadline") == "0.60 → 0.85 s"
    assert _head(page, "set_size") == "4 → 12 objects"
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        cut = page.evaluate(_CUT, "#params .box.staged > .head .now, #params .box.staged > .status > .say")
        assert cut == [], (width, cut)
        assert measured() == rests[width], (width, "waiting")


def test_a_box_keeps_its_height_as_its_status_changes(rig):
    """The design's anti-goal ("a box whose height jumps as its status changes, moving Apply under
    the pointer") under the ledger's density ruling for Task 8: the head says the value in force
    only while it differs from the field, and a plain name wraps rather than being cut, so a box
    must keep its height and its field's place as it goes from rest to *not sent* (its head now
    saying the value in force), *sending…*, *waiting* (the head saying what waits, *withdraw*
    offered) and *refused*. At 1280 × 800, a box with the longest plain name and one without.
    **Since the setting drawings plan's Task 14** a status line wraps inside its box rather than
    being cut, so a long one (the refusal's) may grow the box at its foot: what is held is that
    nothing above the status line moves: the field and the status line keep their places."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Refused, Staged

    jake = Box("Jake Westerberg")
    rows = _task6_rows(fix_hold={"label": "Fixation hold, before the array is shown"})
    _offer(rig, 40, params=rows)
    page = rig.browser_page()
    page.set_viewport_size({"width": 1280, "height": LAPTOP_H})
    _sign_in(page)
    page.click('label[for="t-task"]')
    page.wait_for_selector(_b("fix_hold"), state="visible")
    rig.dispatch.delay = 0.5  # housekeeping: long enough to measure *sending…*

    def measured():
        # Each opened in the editor in turn, measured where it stands (rewritten for the summary
        # and editor design of 2026-11-19, which shows one box at a time).
        found = []
        for name in ("fix_hold", "response_deadline"):
            _open(page, name)
            found.append((round(_rect(page, f"{_b(name)} > .status")["top"], 1),
                          round(_rect(page, f'{_b(name)} input[data-param="{name}"]')["top"], 1)))
        return found

    rest = measured()
    for name, value in (("fix_hold", "0.5"), ("response_deadline", "0.8")):
        page.fill(f'{_b(name)} input[data-param="{name}"]', value)
    assert _say(page, "fix_hold") == "not sent" and _head(page, "fix_hold") == "0.30 s"
    assert page.is_visible(f'{_b("fix_hold")} > .head .now')
    assert measured() == rest, "not sent"
    page.click(f'{_b("fix_hold")} [data-apply]')
    page.click(f'{_b("response_deadline")} [data-apply]')
    _says(rig, page, "fix_hold", "sending…")
    assert measured() == rest, "sending"
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    first, second = (sent.cid for sent in rig.dispatch.seen)
    _offer(rig, 41, params=rows,
           staged=(Staged("fix_hold", 0.3, 0.5, jake, False, cid=first),
                   Staged("response_deadline", 0.6, 0.8, jake, False, cid=second)))
    _says(rig, page, "fix_hold", "waiting · you")
    assert _head(page, "fix_hold") == "0.30 → 0.50 s"
    assert measured() == rest, "waiting"
    applied = _task6_rows(0.5, 0.8, fix_hold={"label": "Fixation hold, before the array is shown"})
    _offer(rig, 42, params=applied, refusals=(
        Refused("fix_hold", jake, _LONG_WHY, cid="box-9", value=30.0),
        Refused("response_deadline", jake, _LONG_WHY, cid="box-8", value=3.0)))
    _says(rig, page, "fix_hold", "refused", start=True)
    assert measured() == rest, "refused"


#: **`localStorage` blocked**, as a private window or blocked site data leave it: reading the store
#: itself throws. `sessionStorage`, which holds the sign-in, is left alone.
_NO_LOCAL_STORE = ("Object.defineProperty(window, 'localStorage', { configurable: true,"
                   " get() { throw new Error('storage is blocked'); } });")


def _pinned(name: str) -> str:
    """A pinned setting's box in Runtime's editor (the summary and editor build's Task 3)."""
    return f'#pinned-editing > .box[data-pin="{name}"]'


def test_nothing_is_pinned_at_first(rig):
    """The design's goal 9 (the PI, 2026-11-19: "Yes, you choose only"): nothing is pinned until a
    person pins it -- Runtime's Pinned strip hidden, holding no line and its editor no box, every
    box's *more* offering *pin to Runtime*, and nothing kept in the store. In a real browser: run
    with `WLX_BROWSER=webkit` too, for Safari."""
    page = _task6_page(rig)
    page.click('label[for="t-runtime"]')
    assert not page.is_visible("#pinned-pane")
    assert page.locator("#pinned .line").count() == 0
    assert page.locator("#pinned-editing .box").count() == 0
    toggles = page.eval_on_selector_all("#params [data-pin-toggle]", "(all) => all.map((b) => [b.textContent, b.getAttribute('aria-pressed')])")
    assert len(toggles) == 4 and set(map(tuple, toggles)) == {("pin to Runtime", "false")}, toggles
    assert page.evaluate("window.localStorage.getItem('wlx.pins.tasks/fixation_detection.py')") is None


def _pin_line(name: str) -> str:
    """A pinned setting's summary line on Runtime (the summary and editor build's Task 3)."""
    return f'#pinned > .line[data-open="{name}"]'


def test_a_pinned_line_opens_the_editor_on_runtime_and_survives_a_reload(rig):
    """The summary and editor design's goal 9: "Runtime's Pinned strip is a short summary of the
    pinned settings, and a click opens the same editor on Runtime (one editor per tab, the
    setting's one draft shared)". A box's *pin to Runtime*, in its *more*, puts the setting's line
    in the strip (`#pinned` holds lines, not boxes), shown whatever its tab's find box dims; a
    click on it opens the setting's box in Runtime's own editor, as a mirror of the setting's one
    box (the ledger's pin ruling: "one draft per setting, never two diverging copies"). A draft
    made on Runtime shows ● on its Task parameters line too, and back; Esc, Esc returns to the
    pinned line; −/+, Apply from Runtime sends once, *withdraw*; the pin and the setting opened on
    Runtime are kept per task across a reload, and *unpin* takes both away. Rewrites
    `test_a_pinned_box_works_on_runtime_and_survives_a_reload`, whose copy stood in the strip.
    In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.actor import Box
    from wl_xcon.link import SetParameter, Staged, Withdraw

    jake = Box("Jake Westerberg")
    page = _task6_page(rig)
    assert page.text_content(f'{_b("fix_hold")} [data-pin-toggle]') == "pin to Runtime"
    page.click(f'{_b("fix_hold")} > details.more > summary')
    page.click(f'{_b("fix_hold")} [data-pin-toggle]')
    assert page.text_content(f'{_b("fix_hold")} [data-pin-toggle]') == "unpin from Runtime"
    page.click(f'{_b("fix_hold")} > details.more > summary')

    page.fill("#pfind", "set_size")
    page.click('label[for="t-runtime"]')
    line = _pin_line("fix_hold")
    copy = _pinned("fix_hold")
    field = f'{copy} input[data-param="fix_hold"]'
    assert page.locator("#pinned > *").count() == 1 and page.is_visible(line)
    assert "nofind" not in page.get_attribute(line, "class").split(), (
        "a pinned line is shown whatever its tab's find box dims")
    assert page.text_content(f"{line} > .ln") == "fix_hold"
    assert page.text_content(f"{line} > .lv") == "0.30 s"
    assert page.locator("#pinned-editing > .box").count() == 1, "the strip holds lines, the editor one box"
    assert page._page.is_hidden(copy), "closed until its line is clicked"
    assert page.inner_text("#pinned-editing > .placeholder") == web.PINNED_EMPTY
    widths = page.evaluate("""() => [getComputedStyle(document.getElementById('pinned')).columnWidth,
        getComputedStyle(document.querySelector('#params > .summary')).columnWidth]""")
    assert widths[0] == widths[1] and widths[0].endswith("px"), (widths, "its tab's columns")
    page._page.click(line)
    assert page._page.is_visible(copy) and page.is_hidden("#pinned-editing > .placeholder")
    assert page.get_attribute(line, "aria-pressed") == "true"
    assert page.locator('[data-card="fix_hold"]').count() == 1, "one box by the setting's name"

    page.fill(field, "0.50")
    assert page.text_content(f"{copy} > .status > .say").strip() == "not sent"
    assert _bar(page) == "1 edit not sent: fix_hold"
    assert _marked(page, "fix_hold", "#pinned")[:2] == ("●", "0.30 → 0.50 s"), "Runtime's line"
    page.click('label[for="t-task"]')
    assert _marked(page, "fix_hold")[:2] == ("●", "0.30 → 0.50 s"), "the Task parameters line too"
    page.fill("#pfind", "")
    original = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    assert page.input_value(original) == "0.50" and _say(page, "fix_hold") == "not sent"
    page.fill(original, "0.55")
    page.click('label[for="t-runtime"]')
    assert page.input_value(field) == "0.55", "the copy follows its box's draft"
    assert _marked(page, "fix_hold", "#pinned")[:2] == ("●", "0.30 → 0.55 s"), "and its line"
    page.press(field, "Escape")
    assert page.input_value(field) == "0.30"
    assert page.text_content(f"{copy} > .status > .say").strip() == "0.10 to 1.00"
    assert _bar(page) is None and _marked(page, "fix_hold", "#pinned")[:2] == ("", "0.30 s")
    page.press(field, "Escape")
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.matches('#pinned > .line[data-open=\"fix_hold\"]')"), (
        "a second Esc returns to the pinned line")
    page.click(f'{copy} [data-dir="1"]')
    assert page.input_value(field) == "0.35"
    page.click(f"{copy} [data-apply]")
    rig.wait_for(lambda: rig.dispatch.seen)
    page.wait_for_timeout(300)  # housekeeping: room for a second send, were there one
    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.value) == (SetParameter, "fix_hold", 0.35)
    _offer(rig, 41, params=_task6_rows(), staged=(Staged("fix_hold", 0.3, 0.35, jake, False,
                                                         cid=sent.cid),))
    _arrived(page, 41)
    rig.wait_for(lambda: page.text_content(f"{copy} > .status > .say").strip() ==
                 "waiting · you")
    assert _marked(page, "fix_hold", "#pinned")[:2] == ("◷", "0.30 → 0.35 s")
    page.click(f'{copy} [data-withdraw="{sent.cid}"]')
    rig.wait_for(lambda: len(rig.dispatch.seen) == 2)
    assert (type(rig.dispatch.seen[-1]), rig.dispatch.seen[-1].cid) == (Withdraw, sent.cid)

    _offer(rig, 42, params=_task6_rows(), withdrawals=(sent.cid,))
    # Another setting opened on the Task parameters tab: Runtime's editor keeps its own.
    page.click('label[for="t-task"]')
    _open(page, "set_size")
    page.click('label[for="t-runtime"]')
    page.reload()
    page.wait_for_selector(SIGNED_IN, timeout=WAIT_S * 1000)
    page._page.wait_for_selector(copy, state="visible")
    assert page.get_attribute(line, "aria-pressed") == "true"
    assert page.evaluate("window.localStorage.getItem('wlx.pinned-opened.tasks/"
                         "fixation_detection.py')") == "fix_hold"
    assert _opened(page) == ["set_size"], "the Task parameters tab's own"
    assert page.input_value(field) == "0.30"
    page.click(f"{copy} > details.more > summary")
    page.click(f"{copy} [data-pin-toggle]")
    assert not page.is_visible("#pinned-pane")
    assert page.locator("#pinned > *").count() == 0 and page.locator("#pinned-editing .box").count() == 0
    page.reload()
    page.wait_for_selector("#params .box", state="attached")
    assert page.locator("#pinned > *").count() == 0 and page.locator("#pinned-editing .box").count() == 0


def test_a_pinned_line_says_a_refusal_and_its_editor_opens_one_at_a_time(rig):
    """The summary and editor design's goal 9 with two pins: Runtime's editor shows one pinned
    setting at a time, the line clicked; a draft left in one survives opening the other, its line
    keeping ●; a refusal the rig says is on the pinned line as on its tab's (`!`); and a pin of a
    setting no longer among the task's drops its line, its box and what Runtime had open.
    In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Refused

    page = _task6_page(rig)
    _pin(page, "fix_hold")
    _pin(page, "set_size")
    page.click('label[for="t-runtime"]')
    assert page.eval_on_selector_all("#pinned > .line", "(all) => all.map((l) => l.getAttribute('data-open'))") == [
        "fix_hold", "set_size"], "in the order pinned"
    page._page.click(_pin_line("fix_hold"))
    page.fill(f'{_pinned("fix_hold")} input[data-param="fix_hold"]', "0.40")
    page._page.click(_pin_line("set_size"))
    assert page._page.is_visible(_pinned("set_size")) and page._page.is_hidden(_pinned("fix_hold"))
    assert page.get_attribute(_pin_line("fix_hold"), "aria-pressed") == "false"
    assert _marked(page, "fix_hold", "#pinned")[:2] == ("●", "0.30 → 0.40 s")
    page.click("#drafts-discard")
    _offer(rig, 41, params=_task6_rows(), refusals=(
        Refused("set_size", Box("Jake Westerberg"), "'set_size' at 40 is above its 36", value=40.0),))
    _arrived(page, 41)
    rig.wait_for(lambda: _marked(page, "set_size", "#pinned")[0] == "!")
    assert _marked(page, "set_size", "#pinned") == _marked(page, "set_size"), "as its tab's line"
    _offer(rig, 42, params=tuple(row for row in _task6_rows() if row.name != "set_size"))
    _arrived(page, 42)
    rig.wait_for(lambda: page.locator("#pinned > .line").count() == 1)
    assert page.locator("#pinned-editing > .box").count() == 1
    assert page.is_visible("#pinned-editing > .placeholder"), "what Runtime had open is gone"
    assert page.evaluate("window.localStorage.getItem('wlx.pinned-opened.tasks/"
                         "fixation_detection.py')") is None, "and is no longer kept"


def _pin(page, name: str) -> None:
    page.click(f'{_b(name)} > details.more > summary')
    page.click(f'{_b(name)} [data-pin-toggle]')
    page.click(f'{_b(name)} > details.more > summary')


def test_a_pinned_copys_tick_segment_and_swatch_work_as_its_box(rig):
    """The whole-build review's I3 (the design's goal 9: a pinned copy works the same way): a tick
    in a pinned pairings grid ticks it -- the copy and its box both, a draft on the box, its Apply
    sending the pool's number with it -- as a segment of a pinned switch and a pinned swatch do.
    Run in WebKit too, for Safari."""
    from wl_xcon.link import SetParameter

    page = _task6_page(rig, params=_matrix_rows(40))
    for name in ("pairings", "wait", "distractor_appearance"):
        _pin(page, name)
    page.click('label[for="t-runtime"]')
    tick = f'{_pinned("pairings")} input.tick[aria-label="green among red"]'
    page.wait_for_selector(tick, state="visible")

    page.click(tick)
    assert page.is_checked(tick), "the copy's tick stays ticked"
    assert page.is_checked(_tick("green among red")), "its box is ticked"
    assert page.text_content(f'{_pinned("pairings")} > .status > .say').strip() == "not sent"
    page.click(f'{_pinned("wait")} [data-switch="drawn"]')
    assert page.is_visible(f'{_pinned("wait")} [data-side="drawn"]')
    page.click(f'{_pinned("distractor_appearance")} .hue[data-color="red"]')
    assert page.get_attribute(f'{_pinned("distractor_appearance")} .hue[data-color="red"]',
                              "aria-pressed") == "true"
    assert _bar(page).startswith("3 edits not sent: wait, distractor_appearance, pairings")
    page.click(tick)
    assert not page.is_checked(tick) and not page.is_checked(_tick("green among red"))
    page.click(tick)
    page.click(f'{_pinned("pairings")} [data-apply]')
    rig.wait_for(lambda: rig.dispatch.seen)
    (sent,) = rig.dispatch.seen
    assert (type(sent), sent.name, sent.value) == (SetParameter, "pairings", 66 + 2048)


def test_leaving_a_pinned_copys_field_ends_a_refused_points_fraction(rig):
    """The fix wave's re-review, M-a: a point refused in a pinned copy of a whole box refuses the
    digits after it, as in the box; leaving the copy's field ends that, as leaving the box's own
    does, so the box's draft can be sent again (its note kept until the box's news or value moves).
    Run in WebKit too, for Safari."""
    page = _task6_page(rig)
    _pin(page, "set_size")
    page.click('label[for="t-runtime"]')
    copy = _pinned("set_size")
    field = f'{copy} input[data-param="set_size"]'
    page.wait_for_selector(field, state="visible")
    page.fill(field, "")
    page.type(field, "12.5")
    assert page.input_value(field) == "12"
    assert page.text_content(f"{copy} > .status > .say").strip() == "cannot send · whole numbers only"
    assert page.is_disabled(f"{copy} [data-apply]")
    page.mouse.click(2, 2)  # a neutral spot: the copy's field loses focus
    rig.wait_for(lambda: not page.is_disabled(f"{copy} [data-apply]"))
    assert page.text_content(f"{copy} > .status > .say").strip() == "whole numbers only"
    assert not page.is_disabled(f'{_b("set_size")} [data-apply]'), "the box's own Apply too"


def test_a_pin_with_its_store_blocked_lasts_the_page_and_nothing_breaks(rig):
    """The design's goal 9 with `localStorage` failing (a private window, blocked site data):
    every access is inside `try`, so a pin still works for as long as the page is shown, nothing
    is raised into the page, and after a reload nothing is pinned."""
    page = _task6_page(rig)
    page.add_init_script(_NO_LOCAL_STORE)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.reload()
    page.wait_for_selector(SIGNED_IN, timeout=WAIT_S * 1000)
    page.click('label[for="t-task"]')
    page.click(f'{_b("set_size")} > details.more > summary')
    page.click(f'{_b("set_size")} [data-pin-toggle]')
    page.click('label[for="t-runtime"]')
    page.click(f'{_pinned("set_size")} [data-dir="1"]')
    assert page.input_value(f'{_pinned("set_size")} input[data-param="set_size"]') == "5"
    assert _bar(page) == "1 edit not sent: set_size"
    page.click("#drafts-discard")
    page.reload()
    page.wait_for_selector("#params .box", state="attached")
    assert page.locator("#pinned-editing .box").count() == 0 and not page.is_visible("#pinned-pane")
    assert errors == [], errors


def test_the_demo_keys_fold_after_the_first_visit(rig):
    """The design's call: "the demo's key list and caveats fold to one line ("keys and demo
    limits"), open on the first visit only" (the layout review's finding 4: 1,326 px on every
    tab). Pages that showed no demo -- two loads of one -- do not use up the first visit; the first demo
    screen this browser shows has them open, a reload has them folded to their one line, and a
    click opens them. With the store blocked every visit is a first: open."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(frame())))
    page = rig.browser_page()
    for _ in range(2):
        page.wait_for_selector("#head-id [data-trial]", state="attached")
        assert not page.is_visible("#demo-pane")
        page.reload()
    rig.hub.offer(decode(encode(frame(demo=True, trial_index=41))))
    page.wait_for_selector("#demo-pane", state="visible")
    assert page.text_content("#demo-fold > summary") == "keys and demo limits"
    assert page.evaluate("document.getElementById('demo-fold').open") is True
    assert page.is_visible("#demo-keys .demo-limits")

    page.reload()
    page.wait_for_selector("#demo-pane", state="visible")
    assert page.evaluate("document.getElementById('demo-fold').open") is False
    assert not page.is_visible("#demo-keys .demo-limits")
    fold = _rect(page, "#demo-fold")
    assert fold["height"] < 2 * 20, "one line"
    page.click("#demo-fold > summary")
    assert page.is_visible("#demo-keys .demo-limits")

    blocked = rig.browser_page()
    blocked.add_init_script(_NO_LOCAL_STORE)
    for _ in range(2):
        blocked.reload()
        blocked.wait_for_selector("#demo-pane", state="visible")
        assert blocked.evaluate("document.getElementById('demo-fold').open") is True


# **The summary and editor build's Task 2: what only the page knows, on the lines; find and the
# keyboard.**


def _line(name: str, root: str = "#params") -> str:
    """A setting's summary line on a settings tab, or (`root` "#pinned") its pinned line on
    Runtime, which stands in a summary of its own (the build's Task 3)."""
    if root == "#pinned":
        return _pin_line(name)
    return f'{root} > .summary .line[data-open="{name}"]'


def _marked(page, name: str, root: str = "#params") -> tuple:
    """A summary line's marks, its value and its title, as the page shows them."""
    return tuple(page.evaluate(
        "(s) => { const l = document.querySelector(s); return [l.querySelector('.mk').textContent,"
        " l.querySelector('.lv').textContent, l.getAttribute('title')]; }", _line(name, root)))


def _popout_started(tmp_path, **over):
    """`_popout_frame` with each setting that holds no value yet at its task's start (the pop-out's
    `Param.start`), as a run shows them: the values a line says, and so how much of its width
    they take."""
    from wl_xcon.cli import _load_task
    from _demo import POPOUT, xtasks_or_skip

    made = _popout_frame(tmp_path, **over)
    # As `_popout_own` loads it: as the rig does, its parts through the load's own import.
    starts = {param.name: param.start for param in _load_task(xtasks_or_skip() / POPOUT).params}
    return dataclasses.replace(made, params=tuple(
        dataclasses.replace(row, value=starts[row.name])
        if row.value is None and isinstance(starts.get(row.name), (int, float)) else row
        for row in made.params))


def test_no_popout_name_is_cut_at_1280(rig, tmp_path):
    """The ledger's ruling for the summary and editor build's Task 2, on the Task 1 screenshot at
    1280 × 800 ("Time to find the fixation…", "Ring distance from cen…", "Disc wind… 0.0 × disc
    radi…"): no plain name of the pop-out's Task parameters is cut short -- at 1280 × 800 with the
    demo screen's column shown, its settings at their start values, and every line still above
    the fold -- nor at 1024 or 1440 wide. The columns are as wide as the longest plain name a task
    may declare with a value beside it, and the summary says "°" and "cd/m²". Through the wire, in
    a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_started(tmp_path, demo=True))))
    page = rig.browser_page()
    page.set_viewport_size({"width": 1280, "height": LAPTOP_H})
    page.click('label[for="t-task"]')
    page.wait_for_selector("#params .box", state="attached")
    assert page.is_visible("#demo-pane"), "the demo screen's column is shown"
    said = dict(page.eval_on_selector_all("#params > .summary .line[data-open]", """lines =>
        lines.map((line) => [line.getAttribute('data-open'), line.querySelector('.lv').textContent])"""))
    assert said["fix_hold"] == "0.5–1.25 s" and said["ring_radius"] == "8.0°", said
    assert said["fix_luminance"] == "40 cd/m²", said
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        cut = page.eval_on_selector_all("#params > .summary .line > .ln", """names => names.filter(
            (name) => name.scrollWidth > name.clientWidth + 0.5).map((name) => name.textContent)""")
        assert cut == [], (width, cut)
        if width == 1280:
            below = page.eval_on_selector_all("#params > .summary .line", """lines => lines.filter(
                (line) => line.getBoundingClientRect().bottom + window.scrollY > 800).map(
                (line) => line.getAttribute('data-open'))""")
            assert below == [], below


def test_a_draft_survives_opening_another_and_its_line_says_so(rig):
    """The summary and editor design's goal 4 and its anti-goal ("a trainer who believes an unsent
    edit is in force"): a value typed in one setting, then another opened, the first's box hidden
    keeps the draft, and its line says so -- ● after the name, the value in force and then the
    draft, "0.30 → 0.50 s", *not sent* in its title -- across a frame; the drafts bar names it, and
    Apply all sends it, the line then saying … *sending…*. In a real browser: run with
    `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import ApplyMany

    page = _task6_page(rig)
    rest = _marked(page, "fix_hold")
    assert rest == ("", "0.30 s", "fix_hold · 0.30 s"), rest
    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.50")
    _open(page, "set_size")
    assert _opened(page) == ["set_size"]
    assert _marked(page, "fix_hold") == ("●", "0.30 → 0.50 s", "fix_hold · 0.30 → 0.50 s · not sent")
    assert "draft" in page.get_attribute(_line("fix_hold"), "class").split()
    _offer(rig, 41, params=_task6_rows())
    _arrived(page, 41)
    assert _marked(page, "fix_hold")[:2] == ("●", "0.30 → 0.50 s")
    assert _marked(page, "set_size") == ("", "4", "set_size · 4"), "a line with no draft as drawn"
    assert _bar(page) == "1 edit not sent: fix_hold"

    page.click("#drafts-apply")
    rig.wait_for(lambda: rig.dispatch.seen)
    (sent,) = rig.dispatch.seen
    assert type(sent) is ApplyMany
    assert [(change.name, change.value) for change in sent.changes] == [("fix_hold", 0.5)]
    mark, value, title = _marked(page, "fix_hold")
    assert (mark, value) == ("…", "0.30 → 0.50 s") and "sending…" in title.split(" · ")


def test_a_draft_over_a_waiting_change_shows_both_marks(rig):
    """The plan's Review Focus 3: a draft typed over a change already waiting for the next trial
    shows ●◷, the arrow's value the draft's, and its title says both -- *not sent* with who is
    changing it, and the waiting change with who sent it; discarded, the line is the rig's again,
    word for word. In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Staged

    page = _task6_page(rig, staged=(Staged("fix_hold", 0.3, 0.6, Box("Ana"), False, cid="other-1"),))
    rig_line = _marked(page, "fix_hold")
    assert rig_line[:2] == ("◷", "0.30 → 0.60 s"), rig_line
    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.80")
    _open(page, "set_size")

    mark, value, title = _marked(page, "fix_hold")
    assert (mark, value) == ("●◷", "0.30 → 0.80 s")
    told = title.split(" · ")
    assert told[:2] == ["fix_hold", "0.30 → 0.80 s"], told
    assert "not sent · Ana (box, unverified) is changing this to 0.60" in title, title
    assert "waiting for the next trial · Ana (box, unverified)" in title, title
    assert {"draft", "waiting"} <= set(page.get_attribute(_line("fix_hold"), "class").split())

    page.click(f'{_b("fix_hold")} [data-discard]')
    assert _marked(page, "fix_hold") == rig_line


def test_a_lines_draft_text_for_each_kind(rig):
    """The plan's Global Constraints, "draft text on a line", read from the box's own fields: one
    number field, the value in force, then the typed number with its unit once ("0.30 → 0.5 s"), a
    percent's `%` ("80 → 85%"), a degree's "°", a whole number as typed ("4 → 6"); a draw, its two
    ends as typed ("0.50 s → 0.5–1.25 s"); a pool, "N of 12" from its ticks; a color and a group,
    "edited"; and a draft that cannot send, the typed text alone, marked ! as well as ●, *cannot
    send* and its reason in the title. In a real browser: run with `WLX_BROWSER=webkit` too, for
    Safari."""
    from wl_xcon.link import ParamRow

    extra = (
        ParamRow.of("distractor_fraction", "fraction", 0.0, 1.0, 0.8, False, source="task",
                    step=0.05, percent=True, section="Stimuli"),
        ParamRow.of("fix_window", "deg", 0.0, 9.0, 2.0, False, source="task", step=0.1,
                    section="Gaze windows"),
        ParamRow.of("wait", "s", 0.05, 2.0, 0.5, False, source="task", step=0.05, switch="drawn",
                    section="Timing"),
    )
    colors = tuple(row for row in _matrix_rows(40) if row.name in ("distractor_appearance", "pairings"))
    page = _task6_page(rig, params=_group_rows() + extra + colors, groups=_move_up())

    page.fill(f'{_b("fix_hold")} input[data-param="fix_hold"]', "0.5")
    page.fill(f'{_b("set_size")} input[data-param="set_size"]', "6")
    page.fill(f'{_b("distractor_fraction")} input[data-param="distractor_fraction"]', "85")
    page.fill(f'{_b("fix_window")} input[data-param="fix_window"]', "2.5")
    page.click(f'{_b("wait")} [data-switch="drawn"]')
    page.fill(f'{_b("wait")} [data-fields="non_aging"] input[data-form="shortest"]', "0.5")
    page.fill(f'{_b("wait")} [data-fields="non_aging"] input[data-form="longest"]', "1.25")
    page.click(_tick("green among red"))
    page.click(f'{_b("distractor_appearance")} .hue[data-color="red"]')
    page.fill(f'{_b("Move up")} input[data-param="move_up_bar"]', "90")
    page.fill(f'{_b("response_deadline")} input[data-param="response_deadline"]', "abc")

    for name, value in (("fix_hold", "0.30 → 0.5 s"), ("set_size", "4 → 6"),
                        ("distractor_fraction", "80 → 85%"), ("fix_window", "2.0 → 2.5°"),
                        ("wait", "0.50 s → 0.5–1.25 s"), ("pairings", "2 of 12 → 3 of 12"),
                        ("distractor_appearance", "green → edited"),
                        ("Move up", "80% · 50 → edited")):
        mark, said, title = _marked(page, name)
        assert (mark, said) == ("●", value), (name, mark, said)
        assert "not sent" in title.split(" · "), (name, title)
    mark, said, title = _marked(page, "response_deadline")
    assert (mark, said) == ("!●", "0.60 s → abc"), (mark, said)
    assert "cannot send · response_deadline needs a number" in title, title
    assert "refused" in page.get_attribute(_line("response_deadline"), "class").split()
    assert rig.dispatch.seen == []


def test_a_refusal_stays_on_its_line_while_another_is_open(rig):
    """The plan's Review Focus 5: a draft applied and refused, then another setting opened -- the
    refused one's line keeps ! and ● with its draft after the arrow, the refusal and *not sent* in
    its title, across a frame; opening it again shows the refusal on its status line and the draft
    back in its field. In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.actor import Box
    from wl_xcon.link import Refused

    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    page.fill(field, "0.90")
    page.press(field, "Enter")
    rig.wait_for(lambda: rig.dispatch.seen)
    refusal = Refused("fix_hold", Box("Jake Westerberg"), "'fix_hold' at 0.9 is refused: too long",
                      cid=rig.dispatch.seen[-1].cid, value=0.9)
    _offer(rig, 41, params=_task6_rows(), refusals=(refusal,))
    _says(rig, page, "fix_hold", "refused 0.90", start=True)
    _open(page, "set_size")

    for trial in (None, 42):
        if trial is not None:
            _offer(rig, trial, params=_task6_rows(), refusals=(refusal,))
            _arrived(page, trial)
        mark, value, title = _marked(page, "fix_hold")
        assert (mark, value) == ("!●", "0.30 → 0.90 s"), (trial, mark, value)
        assert "refused 0.90 · " in title and "not sent" in title.split(" · "), title
    assert _opened(page) == ["set_size"]
    _open(page, "fix_hold")
    assert _opened(page) == ["fix_hold"]
    assert _say(page, "fix_hold").startswith("refused 0.90")
    assert page.input_value(field) == "0.90"
    assert len(rig.dispatch.seen) == 1


def test_sending_and_not_confirmed_marks(rig):
    """The plan's Global Constraints: an act sent and not yet answered by a frame marks its line …
    (*sending…* in the title), the value the one sent after the arrow; left with no word from the
    rig for `ANSWER_FRAMES` frames, the box lets it go (the whole-build review's I2) and the line
    says ? with the box's words, "not confirmed by the rig", the edit a draft again (●). In a real
    browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    page = _task6_page(rig)
    field = f'{_b("fix_hold")} input[data-param="fix_hold"]'
    page.fill(field, "0.5")
    page.evaluate("document.getElementById('sent').textContent = ''")
    page.press(field, "Enter")
    rig.wait_for(lambda: rig.dispatch.seen)
    rig.wait_for(lambda: page.text_content("#sent").strip().startswith("sent"))
    page.evaluate("document.activeElement.blur()")
    _open(page, "set_size")
    for trial in (None, 41, 42):
        if trial is not None:
            _offer(rig, trial, params=_task6_rows())
            _arrived(page, trial)
        mark, value, title = _marked(page, "fix_hold")
        assert (mark, value) == ("…", "0.30 → 0.5 s"), (trial, mark, value)
        assert "sending…" in title.split(" · "), title
    _offer(rig, 43, params=_task6_rows())
    _says(rig, page, "fix_hold", "not confirmed by the rig · check the value in force")
    mark, value, title = _marked(page, "fix_hold")
    assert (mark, value) == ("●?", "0.30 → 0.5 s"), (mark, value)
    assert "not confirmed by the rig · check the value in force" in title
    assert "unconfirmed" in page.get_attribute(_line("fix_hold"), "class").split()


def test_find_highlights_lines_and_enter_opens_the_first(rig):
    """The summary and editor design's goal 8: the find box highlights the lines it finds -- by a
    plain name, a code name, a section, a group's setting -- and dims the rest; Enter in it opens
    the first found, in the summary's order, sending nothing; cleared, nothing is highlighted or
    dimmed. In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import ParamRow

    rows = tuple(dataclasses.replace(row, label="Fixation hold") if row.name == "fix_hold" else row
                 for row in _group_rows()) + (
        ParamRow.of("fix_window", "deg", 0.0, 9.0, 2.0, False, section="Gaze windows"),
        ParamRow.of("fix_size", "deg", 0.0, 9.0, 0.5, False, section="Stimuli/fixation point"),
    )
    page = _task6_page(rig, params=rows, groups=_move_up())
    every = page.locator("#params > .summary .line[data-open]").count()

    def found():
        return page.eval_on_selector_all("#params > .summary .line.found",
                                         "lines => lines.map((line) => line.getAttribute('data-open'))")

    for typed, expected in (("fixation hold", ["fix_hold"]), ("FIX_WIN", ["fix_window"]),
                            ("stimuli", ["set_size", "fix_size"]), ("move_up_window", ["Move up"])):
        page.fill("#pfind", typed)
        assert found() == expected and _found(page) == expected, typed
        assert page.locator("#params > .summary .line.nofind").count() == every - len(expected)
        assert not page.is_visible("#pfind-none"), typed
    page.fill("#pfind", "stimuli")
    page.press("#pfind", "Enter")
    assert _opened(page) == ["set_size"]
    page.fill("#pfind", "move_up_window")
    page.press("#pfind", "Enter")
    assert _opened(page) == ["Move up"]
    page.fill("#pfind", "")
    assert found() == [] and page.locator("#params > .summary .line.nofind").count() == 0
    assert rig.dispatch.seen == []


def test_find_with_no_match_opens_nothing(rig):
    """The plan's Review Focus 4: a find that matches nothing dims every line, highlights none and
    says "no setting matches"; Enter then opens nothing -- the editor keeps its placeholder, or the
    setting already opened -- and sends nothing; cleared, the words go. In a real browser: run with
    `WLX_BROWSER=webkit` too, for Safari."""
    _offer(rig, 40, params=_task6_rows())
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    every = page.locator("#params > .summary .line[data-open]").count()
    assert every > 0
    for opened in (None, "fix_hold"):
        if opened is not None:
            page.fill("#pfind", "")
            _open(page, opened)
        page.fill("#pfind", "no such setting")
        assert page.locator("#params > .summary .line.nofind").count() == every
        assert page.locator("#params > .summary .line.found").count() == 0
        assert page.is_visible("#pfind-none")
        assert page.text_content("#pfind-none") == "no setting matches"
        page.press("#pfind", "Enter")
        # The opened setting stays opened, the editor saying find hides it (the ledger's ruling
        # for the build's Task 3: `test_the_editor_says_when_find_hides_the_opened_setting`).
        assert _opened(page) == (["click a setting above to change it"] if opened is None
                                 else [web.FIND_HIDES_OPENED, opened])
    page.fill("#pfind", "")
    assert not page.is_visible("#pfind-none")
    assert rig.dispatch.seen == []


def test_the_editor_says_when_find_hides_the_opened_setting(rig):
    """The ledger's ruling for the summary and editor build's Task 3: where the find box hides the
    setting opened in the editor, the editor says "the opened setting is hidden by find · clear
    find to see it" in place of going blank (Task 2's concern 3) -- across a frame, and on the
    Training tab as on Task parameters; a find that finds it, or none, takes the words away and
    shows its box again, still opened. In a real browser: run with `WLX_BROWSER=webkit` too, for
    Safari."""
    rows = _task6_rows() + _training_rows(2.0)
    page = _task6_page(rig, params=rows)
    note = "#params > .editing > .findhid"
    assert page.is_hidden(note), "no find, no words"
    _open(page, "fix_hold")
    page.fill("#pfind", "set_size")
    assert page.is_visible(note) and page.text_content(note) == web.FIND_HIDES_OPENED
    assert page._page.is_hidden(_b("fix_hold")) and page.is_hidden("#params > .editing > .placeholder")
    assert _opened(page) == [web.FIND_HIDES_OPENED, "fix_hold"]
    _offer(rig, 41, params=rows)
    _arrived(page, 41)
    assert page.is_visible(note), "a frame keeps the words"
    page.fill("#pfind", "fix")
    assert page.is_hidden(note) and page._page.is_visible(_b("fix_hold"))
    page.fill("#pfind", "set_size")
    page.fill("#pfind", "")
    assert page.is_hidden(note) and _opened(page) == ["fix_hold"]

    page.click('label[for="t-training"]')
    _open(page, "fade_in_step", "#training-params")
    page.fill("#tfind", "gain")
    assert page.is_visible("#training-params > .editing > .findhid")
    assert page.is_hidden(note), "each tab's own find"


def test_the_training_tab_is_a_summary_below_the_switch_and_ladder(rig, tmp_path):
    """The summary and editor design's call on the Training tab: "the training switch and the stage
    ladder stay where they are; the summary and the editor replace the boxes in its settings
    panel, below them". On the pop-out's own Training settings (`_popout_own`): the switch and the
    trainer's panel stand above the summary; each of the three rules is one line (the group's
    title, its settings' values), none of their settings a line of its own, and each opens as its
    sentence with its fields in place; its find works as Task parameters' does; its columns are as
    wide as its own longest line (the ledger's ruling for the build's Task 3), no name cut. Through
    the wire, in a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_own(tmp_path, **_TRAINING, shaping="on", full_task=True))))
    page = rig.browser_page()
    page.set_viewport_size({"width": 1280, "height": LAPTOP_H})
    page.click('label[for="t-training"]')
    page.wait_for_selector("#training-params > .summary .line", state="visible")
    top = page.evaluate("document.querySelector('#training-params > .summary').getBoundingClientRect().top")
    for above in ("#shaping", "#rt-train"):
        assert page.is_visible(above), above
        bottom = page.evaluate(f"document.querySelector('{above}').getBoundingClientRect().bottom")
        assert bottom <= top, (above, bottom, top)
    assert page.locator("#shaping [data-cmd=shaping]").count() == 3, "the switch"

    lines = dict(page.eval_on_selector_all("#training-params > .summary .line[data-open]", """all =>
        all.map((line) => [line.getAttribute('data-open'), [line.querySelector('.ln').textContent,
        line.querySelector('.lv').textContent, line.getBoundingClientRect().height]])"""))
    sentences = {"Move up": "Move up when at least ", "Move back": "Move back when fewer than ",
                 "Staircase": "One level harder after "}
    for rule, starts in sentences.items():
        label, value, height = lines[rule]
        assert label == rule and 18 <= height <= 22, (rule, lines[rule])
        assert " · " in value, (rule, value, "its settings' values")
        page._page.click(_line(rule, "#training-params"))
        assert _opened(page, "#training-params") == [rule]
        said = page.text_content(f'{_b(rule, "#training-params")} .editor .sentence > .gs')
        assert said == starts, (rule, said)
    members = {"move_up_bar", "move_up_window", "move_back_bar", "move_back_window",
               "staircase_down", "staircase_up"}
    assert not members & set(lines), "a rule's settings are its one line"

    page.fill("#tfind", "staircase")
    assert "Staircase" in _found(page, "#training-params")
    page.fill("#tfind", "")
    width = page.get_attribute("#training-params > .summary", "style")
    assert width is not None and re.fullmatch(r"column-width: [0-9.]+ch", width), width
    assert page.get_attribute("#params > .summary", "style") != width, "each tab its own"
    cut = page.eval_on_selector_all("#training-params > .summary .line > .ln, "
                                    "#training-params > .summary .line > .lv", """parts =>
        parts.filter((part) => part.scrollWidth > part.clientWidth + 0.5).map((part) =>
        part.textContent)""")
    assert cut == [], cut


def test_the_real_popout_summary_has_three_columns_or_more_at_1280(rig, tmp_path):
    """The ledger's ruling for the summary and editor build's Task 3: "size the summary's columns
    from the tab's own longest line ... so the real pop-out gets 3-4 columns at 1280 while a
    40-character label still fits uncut" (`test_no_popout_name_is_cut_at_1280`, beside it). On the
    wl-xtasks pop-out's own rows at their start values, at 1280 × 800 with the demo screen's
    column shown: three columns or more on Task parameters and on Training, no name and no value
    cut, every Task parameters line above the fold; and at 1024 and 1440 nothing cut. Through the
    wire, in a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_own(tmp_path, demo=True))))
    page = rig.browser_page()
    page.set_viewport_size({"width": 1280, "height": LAPTOP_H})
    page.click('label[for="t-task"]')
    page.wait_for_selector("#params > .summary .line", state="visible")
    assert page.is_visible("#demo-pane"), "the demo screen's column is shown"
    columns = """(root) => new Set(Array.from(document.querySelectorAll(root + ' > .summary .line'))
        .filter((line) => line.getClientRects().length).map((line) =>
        Math.round(line.getBoundingClientRect().left))).size"""
    cuts = """(root) => Array.from(document.querySelectorAll(root + ' > .summary .line > .ln, ' + root +
        ' > .summary .line > .lv')).filter((part) => part.getClientRects().length &&
        part.scrollWidth > part.clientWidth + 0.5).map((part) => part.textContent)"""
    assert page.evaluate(columns, "#params") >= 3
    below = page.eval_on_selector_all("#params > .summary .line", """lines => lines.filter(
        (line) => line.getBoundingClientRect().bottom + window.scrollY > 800).map(
        (line) => line.getAttribute('data-open'))""")
    assert below == [], below
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        assert page.evaluate(cuts, "#params") == [], width
    page.set_viewport_size({"width": 1280, "height": LAPTOP_H})
    page.click('label[for="t-training"]')
    page.wait_for_selector("#training-params > .summary .line", state="visible")
    # Its eight lines are fewer than three columns' worth, so the engine balances them into what
    # it needs (WebKit two): its columns' width leaves room for three.
    room = page.evaluate("""() => { const summary = document.querySelector('#training-params > .summary');
        const style = getComputedStyle(summary);
        return [parseFloat(style.columnWidth), parseFloat(style.columnGap), summary.clientWidth]; }""")
    assert 3 * room[0] + 2 * room[1] <= room[2], room
    assert page.evaluate(columns, "#training-params") >= 2, "its one section breaks between its subsections"
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        assert page.evaluate(cuts, "#training-params") == [], width


def test_a_frame_that_lengthens_a_name_widens_its_columns_in_place(rig):
    """The ledger's ruling for the summary and editor build's Task 3, across frames: a frame whose
    longest line is longer -- a plain name the rig now gives -- widens the summary's columns, the
    summary and its lines patched in place (the nodes kept, a focused line keeping its focus), and
    one that shortens it again narrows them. In a real browser: run with `WLX_BROWSER=webkit` too,
    for Safari."""
    page = _task6_page(rig)
    narrow = page.get_attribute("#params > .summary", "style")
    page.evaluate("document.querySelector('#params > .summary').wlxKept = 1")
    page._page.focus(_line("set_size"))
    long = _task6_rows(fix_hold={"label": "Fixation hold, before the array is shown"})
    _offer(rig, 41, params=long)
    _arrived(page, 41)
    _until(page, "document.querySelector('#params > .summary').getAttribute('style') !== " + json.dumps(narrow))
    wide = page.get_attribute("#params > .summary", "style")
    assert float(wide.split()[-1][:-2]) > float(narrow.split()[-1][:-2]), (narrow, wide)
    assert page.evaluate("document.querySelector('#params > .summary').wlxKept === 1"), "patched in place"
    assert page.evaluate(f"document.activeElement === document.querySelector('{_line('set_size')}')")
    _offer(rig, 42, params=_task6_rows())
    _arrived(page, 42)
    _until(page, "document.querySelector('#params > .summary').getAttribute('style') === " + json.dumps(narrow))


def test_the_summary_steps_with_the_arrow_keys(rig):
    """The summary and editor design's goal 7: on a summary line, ↓ and ↑ move to the next and the
    previous line in the summary's order, past the lines the find box dims, and stop at the ends;
    Enter opens the setting and puts its editor's first field in focus; Esc in that field, with no
    draft, leaves it, and a second Esc returns focus to its line (the design's call). Nothing is
    sent. In a real browser: run with `WLX_BROWSER=webkit` too, for Safari."""
    page = _task6_page(rig)
    order = page.eval_on_selector_all("#params > .summary .line[data-open]",
                                      "lines => lines.map((line) => line.getAttribute('data-open'))")
    assert order[:3] == ["fix_hold", "response_deadline", "set_size"], order

    def focused():
        return page.evaluate("document.activeElement.getAttribute('data-open') || "
                             "document.activeElement.getAttribute('data-param') || "
                             "document.activeElement.tagName")

    page.focus(_line("fix_hold"))
    for key, expected in (("ArrowDown", "response_deadline"), ("ArrowDown", "set_size"),
                          ("ArrowUp", "response_deadline"), ("ArrowUp", "fix_hold"),
                          ("ArrowUp", "fix_hold")):
        page.keyboard.press(key)
        assert focused() == expected, (key, expected)
    page.focus(_line(order[-1]))
    page.keyboard.press("ArrowDown")
    assert focused() == order[-1]
    page.fill("#pfind", "set_size")
    page.focus(_line("fix_hold"))
    page.keyboard.press("ArrowDown")
    assert focused() == "set_size", "past the lines the find box dims"
    page.fill("#pfind", "")

    page.focus(_line("response_deadline"))
    page.keyboard.press("Enter")
    assert _opened(page) == ["response_deadline"]
    assert focused() == "response_deadline" and page.evaluate(
        "document.activeElement.tagName") == "INPUT", "the editor's first field"
    page.keyboard.press("Escape")
    assert focused() == "BODY", "Esc with no draft leaves the field"
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.matches('.summary .line[data-open=\"response_deadline\"]')")
    assert rig.dispatch.seen == []


def test_a_frame_during_a_press_on_a_line_opens_it_once(rig):
    """The plan's Review Focus 1: a frame lands while a summary line is pressed -- one changing that
    line's value and its neighbors' -- and the press opens the setting once, the line's node kept
    and its value the frame's after; then, a field of the opened box being typed in, another frame
    changes the setting's value in force: the field keeps its focus and its draft, and the line
    says the draft over the new value in force. In a real browser: run with `WLX_BROWSER=webkit`
    too, for Safari."""
    page = _task6_page(rig, params=_matrix_rows(40))
    line = _line("set_size")
    page.evaluate("""(line) => {
        window.__opens = 0;
        document.querySelector(line).wlxSame = true;
        document.addEventListener('click', (e) => {
            if (e.target.closest && e.target.closest(line)) { window.__opens += 1; } }, true);
    }""", line)
    page.hover(line)
    page.mouse.down()
    _offer(rig, 41, params=_matrix_rows(41))
    _arrived(page, 41)
    assert page.text_content(f"{line} > .lv") == "4", "held while the line is pressed"
    page.mouse.up()
    rig.wait_for(lambda: page.text_content(f"{line} > .lv") == "6")
    assert _opened(page) == ["set_size"]
    assert page.evaluate("window.__opens") == 1
    assert page.evaluate("(line) => document.querySelector(line).wlxSame === true", line)

    field = f'{_b("set_size")} input[data-param="set_size"]'
    page.fill(field, "8")
    rows = tuple(dataclasses.replace(row, value=7) if row.name == "set_size" else row
                 for row in _matrix_rows(41))
    _offer(rig, 42, params=rows)
    _arrived(page, 42)
    rig.wait_for(lambda: page.text_content(f"{line} > .lv") == "7 → 8")
    assert page.evaluate("document.activeElement.getAttribute('data-param')") == "set_size"
    assert page.input_value(field) == "8" and _marked(page, "set_size")[0] == "●"
    assert page.evaluate("(line) => document.querySelector(line).wlxSame === true", line)
    assert rig.dispatch.seen == []


# --- The setting drawings' pane (the setting drawings plan's Task 7; its design's §5.4-§5.7) ------

#: The pop-out's description (`drawings.describe`), made once per rig geometry: it holds names,
#: never values, so it is the same for every test's rows.
_DESCRIBED: dict = {}


def _popout_description(tmp_path, geometry=DIRECT) -> dict:
    """**The pop-out search's description** (`drawings.describe`, the run's task and this rig's
    viewports, as `Session` makes it at a run's start), made once per geometry; a copy each time."""
    import copy

    from wl_xcon import drawings
    from wl_xcon.cli import _load_task
    from wl_xcon.viewport import viewports as viewports_of
    from _demo import POPOUT, xtasks_or_skip

    key = "stereoscope" if geometry is STEREOSCOPE else "direct"
    if key not in _DESCRIBED:
        session = _popout_session(tmp_path)
        task = _load_task(xtasks_or_skip() / POPOUT)
        _DESCRIBED[key] = drawings.describe(task, viewports_of(RIG, geometry),
                                            allocation=session.allocation, geometry=geometry)
    return copy.deepcopy(_DESCRIBED[key])


def _described(tmp_path, description=None, rows=None, **over):
    """**The pop-out's own rows with its description** (`_popout_own`), as a run's frame carries
    them (`Telemetry.drawings`): `fix_hold` with its timing switch (`ParamRow.switch`), so a draw
    can be drafted on it; `rows` maps a setting to the fields its row is given."""
    made = _popout_own(tmp_path, drawings=(_popout_description(tmp_path) if description is None
                                           else description), **over)
    changes = {"fix_hold": {"switch": "drawn"}, **(rows or {})}
    return dataclasses.replace(made, params=tuple(
        dataclasses.replace(row, **changes[row.name]) if row.name in changes else row
        for row in made.params))


def _show(rig, made) -> None:
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(made)))


#: **A settings tab's pane, as the tests read it**: hidden or not, the setting it is drawn for
#: (`data-for`), how many times it has been drawn (`data-drawn`), what it was drawn from
#: (`data-merged`), its figures' kinds, captions and drawing widths, and its words.
_PANE_STATE = """(root) => {
  const pane = document.querySelector(root + ' > .editing > .drawings');
  if (!pane) { return null; }
  const all = (selector) => Array.from(pane.querySelectorAll(selector));
  return {
    hidden: pane.hidden, for: pane.getAttribute('data-for'),
    drawn: Number(pane.getAttribute('data-drawn') || 0),
    merged: pane.hasAttribute('data-merged') ? JSON.parse(pane.getAttribute('data-merged')) : null,
    kinds: all(':scope > figure.drawing').map((one) => one.getAttribute('data-kind')),
    captions: all(':scope > figure.drawing > figcaption').map((one) => one.textContent),
    widths: all(':scope > figure.drawing > svg').map((one) => Number(one.getAttribute('width'))),
    viewBoxes: all(':scope > figure.drawing > svg[viewBox]').length,
    none: all(':scope > p.nodrawing').map((one) => one.textContent),
    cannot: all(':scope > p.cannot').map((one) => one.textContent),
    room: pane.clientWidth - parseFloat(getComputedStyle(pane).paddingLeft) -
      parseFloat(getComputedStyle(pane).paddingRight),
  };
}"""


def _pane_state(page, root: str = "#params") -> dict:
    return page.evaluate(_PANE_STATE, root)


def _until_drawn(page, name: str, before: int, root: str = "#params") -> None:
    """Wait until `root`'s pane is shown, drawn for `name`, and drawn more than `before` times."""
    pane = json.dumps(f"{root} > .editing > .drawings")
    _until(page, f"(() => {{ const pane = document.querySelector({pane}); return !!pane && "
                 f"!pane.hidden && pane.getAttribute('data-for') === {json.dumps(name)} && "
                 f"Number(pane.getAttribute('data-drawn') || 0) > {before}; }})()")


def _open_drawn(page, name: str, root: str = "#params") -> None:
    """**A test opens a setting and waits for its pane to be drawn** (the reference for the
    drawing tasks): the setting's summary line clicked by its own `click()`, as `_OPEN_ITS_BOX`
    does, so no pointer press holds a frame; then the pane drawn for it (`_until_drawn`). The
    setting must not be the one opened already, which draws nothing new."""
    before = _pane_state(page, root)["drawn"]
    found = page.evaluate("([root, name]) => { const line = Array.from(document.querySelectorAll("
                          "root + ' > .summary .line[data-open]')).find((one) => "
                          "one.getAttribute('data-open') === name); if (line) { line.click(); } "
                          "return Boolean(line); }", [root, name])
    assert found, (root, name, "no summary line")
    _until_drawn(page, name, before, root)


def _frames_pass(page, count: int = 2) -> None:
    """Let `count` of the page's animation frames pass, so any redraw it queued has run."""
    page.evaluate("(count) => new Promise((done) => { const next = (left) => left ? "
                  "requestAnimationFrame(() => next(left - 1)) : done(true); next(count); })", count)


def _task_tab(page) -> None:
    page.click('label[for="t-task"]')
    page.wait_for_selector("#params .box", state="attached")


#: **What breaks the polish rules in a settings tab's pane** (the setting drawings design's §5.7;
#: the plan's Global Constraints, "Polished visuals"), JS evaluated in the page on a root
#: (`#params` or `#training-params`): every SVG `text` overlapping another, leaving its `svg` or
#: within 1.5 px of its left or right side (flush text reads as cut at the pane's edge), leaving the
#: pane or the editor (`.editing`), under 11 px, or whose leader (`line.leader`, matched to its
#: label by `data-label`) does not end on it; and the page scrolling sideways. Each as words. The
#: drawing tasks' polish test (`test_drawings_never_overlap_or_leave`) runs it on every pane.
_DRAWING_OVERLAPS = """(root) => {
  const found = [];
  const editor = document.querySelector(root + ' > .editing');
  const pane = editor ? editor.querySelector(':scope > .drawings') : null;
  if (pane && !pane.hidden) {
    const rect = (node) => node.getBoundingClientRect();
    const past = (inner, outer) => inner.left < outer.left - 0.5 || inner.right > outer.right + 0.5 ||
      inner.top < outer.top - 0.5 || inner.bottom > outer.bottom + 0.5;
    // Text flush with a drawing's side reads as cut at the pane's edge: it keeps this much clear.
    const SIDE = 1.5;
    const meet = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 &&
      a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;
    const said = (text) => {
      const figure = text.closest('figure');
      return (figure ? figure.getAttribute('data-kind') : 'the pane') + ' "' + text.textContent + '"';
    };
    const texts = Array.from(pane.querySelectorAll('svg:not(.measure) text'))
      .filter((text) => text.textContent !== '');
    texts.forEach((text, at) => {
      const box = rect(text);
      const size = parseFloat(getComputedStyle(text).fontSize);
      if (size < 11) { found.push(said(text) + ' is ' + size + ' px'); }
      const drawing = rect(text.ownerSVGElement);
      if (past(box, drawing)) { found.push(said(text) + ' leaves its drawing'); }
      else if (box.left < drawing.left + SIDE || box.right > drawing.right - SIDE) {
        found.push(said(text) + ' touches a side of its drawing');
      }
      if (past(box, rect(pane))) { found.push(said(text) + ' leaves the pane'); }
      if (past(box, rect(editor))) { found.push(said(text) + ' leaves the editor'); }
      for (let other = at + 1; other < texts.length; other += 1) {
        if (meet(box, rect(texts[other]))) { found.push(said(text) + ' overlaps ' + said(texts[other])); }
      }
    });
    pane.querySelectorAll('svg:not(.measure) line.leader').forEach((line) => {
      const svg = line.ownerSVGElement;
      const tag = line.getAttribute('data-label');
      const label = tag === null ? null : svg.querySelector('text[data-label="' + CSS.escape(tag) + '"]');
      if (!label) { found.push('a leader with no label'); return; }
      const into = line.getCTM();
      const x2 = line.x2.baseVal.value;
      const y2 = line.y2.baseVal.value;
      const origin = rect(svg);
      const x = origin.left + into.a * x2 + into.c * y2 + into.e;
      const y = origin.top + into.b * x2 + into.d * y2 + into.f;
      const box = rect(label);
      if (x < box.left - 1.5 || x > box.right + 1.5 || y < box.top - 1.5 || y > box.bottom + 1.5) {
        found.push(said(label) + "'s leader does not end on it");
      }
    });
    // The words atop the pane (the estimate's, Task 12): each line inside the pane and the editor,
    // never cut, never under 11 px.
    pane.querySelectorAll(':scope > .words, :scope > .words *').forEach((node) => {
      const box = rect(node);
      const words = 'the words "' + node.textContent.slice(0, 60) + '"';
      if (box.width === 0 && box.height === 0) { return; }
      if (parseFloat(getComputedStyle(node).fontSize) < 11) { found.push(words + ' under 11 px'); }
      if (past(box, rect(pane))) { found.push(words + ' leave the pane'); }
      if (past(box, rect(editor))) { found.push(words + ' leave the editor'); }
      if (node.scrollWidth > node.clientWidth + 1 && node.clientWidth > 0) { found.push(words + ' are cut'); }
    });
  }
  if (document.documentElement.scrollWidth > window.innerWidth) { found.push('the page scrolls across'); }
  return found;
}"""

#: **Drafts typed before the polish test checks every pane again** (the setting drawings design's
#: §5.7, "Stress drafts, each checked the same way"), by what each stresses: the settings typed
#: and what is typed in each -- a setting's own field (`input[data-param]`) by its name, or a
#: drawn side's field by `box/field` (`input[data-form]`; its box's side switched to drawn first)
#: -- never sent. Each drawing task adds the drafts its kinds are stressed by (Tasks 9 to 11:
#: `set_size` 36, ...). Task 8's, the timeline's and the distribution's: the go's delay at 0 (one
#: tick, its marks joined) and 3 s; the fixation hold drawn 0.75-1.25; a 60 s timeout (an axis
#: break); no time between trials (a tick at the very start); the graces at 0 and at 0.5; and a
#: catch hold of 3 s.
STRESS_DRAFTS: dict[str, dict] = {
    "go_delay 0": {"go_delay": "0"},
    "go_delay 3": {"go_delay": "3"},
    "fix_hold drawn 0.75-1.25": {"fix_hold/shortest": "0.75", "fix_hold/longest": "1.25"},
    "timeout 60": {"timeout": "60"},
    "inter_trial 0": {"inter_trial": "0"},
    "graces 0": {"blink_grace": "0", "tracker_lost_grace": "0"},
    "graces 0.5": {"blink_grace": "0.5", "tracker_lost_grace": "0.5"},
    "catch_hold 3": {"catch_hold": "3"},
    # Task 9's, the screen's and the close-up's: the most discs a run builds; a ring past the
    # panel's top and bottom; discs a tenth of a degree and six degrees across (windows overlapping
    # every neighbour's and the fixation window's); a fixation window 12 degrees out; discs'
    # windows six times their radius; and the hold look a ring whose hole is as wide as it is.
    "set_size 36": {"set_size": "36"},
    "ring_radius 30": {"ring_radius": "30"},
    "disc_size 0.1": {"disc_size": "0.1"},
    "disc_size 6": {"disc_size": "6"},
    "fix_window 12": {"fix_window": "12"},
    "object_window 6": {"object_window": "6"},
    "fix_hole at fix_size": {"choice:fix_look": "Ring", "fix_hole": "0.3"},
    # Task 10's, the pairings' and the brightness pair's: every pairing ticked (twelve small
    # arrays); the distractors as bright as the odd disc and at none (black on the ground); and
    # the color brightness at its highest, 80 cd/m2, past what an sRGB screen shows.
    "pairings all 12": {"ticks:pairings": "all"},
    "distractor_fraction 1.0": {"distractor_fraction": "100"},
    "distractor_fraction 0": {"distractor_fraction": "0"},
    "color_luminance 80": {"color_luminance": "80"},
    # Task 11's, the shares', the answers counted's and the staircase's: every special kind at 30%
    # (120 in all: 20 cells drawn past the grid, the words of what past 100 does); the window to
    # move up at its longest, 200 answers; and the fade-in at its finest step, 5% (nineteen
    # brightness pairs). The crowd stepping one disc from one went with Crowd's staircase (the PI,
    # 2026-12-06, BAS-06).
    "every share 30": {"target_absent_percent": "30", "odd_place_empty_percent": "30",
                       "distractor_alone_percent": "30", "odd_one_alone_percent": "30"},
    "move_up_window 200": {"move_up_window": "200"},
    "fade_in_step 0.05": {"fade_in_step": "5"},
    # Task 4 of the drawings' try-out revision, "Array layouts" and "Target position": the PI's
    # two layouts (eight discs at 4); three layouts of the crowd's hardest ring (36 discs, every
    # position numbered); a chosen position past a 4-disc ring, drawn as any with its words; and
    # the target at none of the color brightness (black on the ground).
    "layouts 0 45": {"array_rotation/values": "0, 45", "set_size": "4"},
    "layouts 0 15 30 at 12": {"array_rotation/values": "0, 15, 30", "set_size": "12"},
    "place 11 at 4": {"choice:target_place": "chosen", "target_position": "11", "set_size": "4"},
    "target_fraction 0": {"target_fraction": "0"},
}

#: The sizes the polish test runs at: the trainer's laptop widths (`WIDTHS`) and a phone's.
_DRAWING_SIZES = tuple((width, LAPTOP_H) for width in WIDTHS) + ((390, 844),)
_SETTING_TABS = (("t-task", "#params"), ("t-training", "#training-params"))

#: Who the status states below name: the longest a sign-in says of a person.
_STATUS_WHO = "Jake Westerberg (wl.works)"

#: **Every state a box's status line can be in, at its longest words** (the setting drawings
#: plan's Task 14: beside the pane at 1024 the box is about 307 px wide, and its line wraps inside
#: it, never cut with an ellipsis): the classes the box takes in that state, its words (`{name}`
#: the box's own name), and whether *withdraw* stands beside them. The rig's words are `web`'s
#: (`_status`, `_under`, `_gist` of the long refusal); the page's are its script's, each piece held
#: to `web._SCRIPT` by `test_the_status_states_say_the_pages_own_words`.
STATUS_STATES: tuple = (
    ("draft", f"not sent · {_STATUS_WHO} changed this from trial 12345", False),
    ("draft ceiling", "not sent · sent alone · cannot be withdrawn", False),
    ("draft staged", "not sent · 0.75 to 1.25 s is waiting", True),
    ("draft cannot", "cannot send · a value over {name}'s draw and its range go one at a time", False),
    ("draft cannot", "cannot send · {name}'s shortest needs a number", False),
    ("sending", "sending…", False),
    ("staged", "withdrawing…", True),
    ("staged", f"{web.WAITING} · {_STATUS_WHO}", True),
    ("staged", "waiting · you", True),
    ("refused", "refused 30.00 · " + web._gist(_LONG_WHY), False),
    ("refused", "refused · with the changes applied together", False),
    ("warned", "in force, with a warning · from trial 12345", False),
    ("applied", "in force from trial 12345", False),
    ("", "not confirmed by the rig · check the value in force", False),
    ("", "withdrawn · it never applied", False),
    ("", web.POOL_REST, False),
    ("", "approximate on this screen", False),
)

#: **What cuts a box's status line or lets it leave its box** (JS, `(root, states) => [words]`),
#: for every box shown in `root`'s editor: its line as it stands, then -- where `states` is given
#: (`STATUS_STATES`) -- in each state in turn, the box given that state's classes and words (and
#: *withdraw* beside them where the state has it), then put back as it was. Found: a line whose
#: words are more than its room across or down (cut, as an ellipsis cuts it), a line or its
#: status leaving the box, the buttons beside it leaving the box or lying over it.
_STATUS_CUT = """(root, states) => {
  const found = [];
  const editor = document.querySelector(root + ' > .editing');
  if (!editor) { return found; }
  const STATES = ['draft', 'sending', 'cannot', 'staged', 'refused', 'warned', 'applied'];
  const past = (inner, outer) => inner.left < outer.left - 0.5 || inner.right > outer.right + 0.5 ||
    inner.top < outer.top - 0.5 || inner.bottom > outer.bottom + 0.5;
  const meet = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 &&
    a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;
  for (const box of editor.querySelectorAll(':scope > .box')) {
    if (box.hidden || box.getClientRects().length === 0) { continue; }
    const status = box.querySelector(':scope > .status');
    const say = status ? status.querySelector(':scope > .say') : null;
    if (!say) { continue; }
    const acts = status.querySelector(':scope > .acts');
    const name = box.getAttribute('data-card');
    const check = (label) => {
      const said = name + ': the status line "' + say.textContent + '" (' + label + ')';
      const edge = box.getBoundingClientRect();
      const line = say.getBoundingClientRect();
      if (say.scrollWidth > say.clientWidth + 1 || say.scrollHeight > say.clientHeight + 1) {
        found.push(said + ' is cut');
      }
      if (past(line, edge)) { found.push(said + ' leaves its box'); }
      if (past(status.getBoundingClientRect(), edge)) { found.push(said + ': its status leaves its box'); }
      if (acts && getComputedStyle(acts).visibility === 'visible') {
        const buttons = acts.getBoundingClientRect();
        if (buttons.width > 0 && past(buttons, edge)) { found.push(said + ': its buttons leave its box'); }
        if (buttons.width > 0 && meet(buttons, line)) { found.push(said + ' lies under its buttons'); }
      }
    };
    check('as it stands');
    if (!states) { continue; }
    const kept = { cls: box.className, html: say.innerHTML, title: say.title };
    const base = kept.cls.split(/\\s+/).filter((one) => one && STATES.indexOf(one) === -1);
    for (const [classes, words, withdraw] of states) {
      box.className = base.concat(classes.split(' ').filter(Boolean)).join(' ');
      say.textContent = words.split('{name}').join(name);
      let added = null;
      if (withdraw && acts && !acts.querySelector('[data-withdraw]')) {
        added = document.createElement('span');
        added.className = 'wd';
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn small';
        button.setAttribute('data-withdraw', 'polish');
        button.textContent = 'withdraw all 3';
        added.appendChild(button);
        acts.prepend(added);
      }
      check(classes || 'at rest');
      if (added) { added.remove(); }
    }
    box.className = kept.cls;
    say.innerHTML = kept.html;
    say.title = kept.title;
  }
  return found;
}"""

#: **What passes the window's right side on the page as it stands** (Runtime and every tab): each
#: shown node past it, by tag, id and class, the first eight; and the page scrolling across.
_ACROSS = """() => {
  const found = [];
  for (const node of document.querySelectorAll('body *')) {
    if (found.length >= 8) { break; }
    const r = node.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) { continue; }
    if (r.right > window.innerWidth + 0.5) {
      found.push(node.tagName.toLowerCase() + (node.id ? '#' + node.id : '') + '.' +
        (node.getAttribute('class') || '').split(' ').join('.') + ' to ' + Math.round(r.right));
    }
  }
  if (document.documentElement.scrollWidth > window.innerWidth) { found.push('the page scrolls across'); }
  return found;
}"""


#: **Every screen stand-in's words closer to its sides than the page's padding** (`.screen`, the
#: Runtime tab's Replica and Subject display; the fix wave's Fix 2: at 1280 and 1440 "subject
#: display · no source yet" ran to its panel's edges): each shown `.screen` whose text's own box
#: comes within `PAD` (a panel's 12 px, `.panel`'s padding) of its left or right side.
_SCREEN_PADDED = """() => {
  const PAD = 12, found = [];
  for (const node of document.querySelectorAll('.screen')) {
    if (node.getClientRects().length === 0 || !node.textContent.trim()) { continue; }
    const box = node.getBoundingClientRect();
    const range = document.createRange();
    range.selectNodeContents(node);
    for (const r of range.getClientRects()) {
      if (r.width === 0) { continue; }
      if (r.left < box.left + PAD - 0.5 || r.right > box.right - PAD + 0.5) {
        found.push('"' + node.textContent.trim() + '" within ' +
          Math.round(Math.min(r.left - box.left, box.right - r.right)) + ' px of its side');
        break;
      }
    }
  }
  return found;
}"""


#: **Every box head shown in `root` whose words are cut** (more words than room across, as an
#: ellipsis cuts them): its setting, the node's class and words.
_HEAD_CUT = """(root) => {
  const found = [];
  for (const box of document.querySelectorAll(root + ' > .editing > .box')) {
    if (box.hidden || box.getClientRects().length === 0) { continue; }
    for (const node of box.querySelectorAll(':scope > .head, :scope > .head *')) {
      if (node.getClientRects().length === 0) { continue; }
      if (node.scrollWidth > node.clientWidth + 1 && node.clientWidth > 0) {
        found.push(box.getAttribute('data-card') + ': its head\\'s ' + node.className + ' "' +
          node.textContent.slice(0, 60) + '" is cut');
      }
    }
  }
  return found;
}"""


#: **Every line of a tab opened in turn, its pane checked** (`[root, states]`): each line's own
#: `click()`, then its pane waited for -- drawn for it, and drawn again since the click -- or, for a
#: ceiling or a New color... line, two animation frames; then the polish rules on the pane
#: (`_DRAWING_OVERLAPS`) and the box's status line (`_STATUS_CUT`, in every state of `states`
#: where given). Returns what was found, how many panes were drawn, and `read`: each setting a
#: drawing shown drew a draft of (its figure's `data-drafted`), so a stress draft no drawing reads
#: is found by its caller.
_EVERY_PANE_DRAWN = """async ([root, states]) => {
  const overlaps = """ + _DRAWING_OVERLAPS + """;
  const statuses = """ + _STATUS_CUT + """;
  const heads = """ + _HEAD_CUT + """;
  const found = [];
  const read = new Set();
  let drawn = 0;
  const frame = () => new Promise((done) => requestAnimationFrame(done));
  const pane = () => document.querySelector(root + ' > .editing > .drawings');
  let values = null;
  try { values = JSON.parse(document.getElementById('drawing-values-data').textContent); } catch (e) { values = null; }
  const ceiling = (name) => Boolean(values && values.rows[name] && values.rows[name].ceiling);
  for (const line of document.querySelectorAll(root + ' > .summary .line[data-open]')) {
    const name = line.getAttribute('data-open');
    const quiet = ceiling(name) || line.classList.contains('newcolor');
    const was = pane();
    const before = was ? Number(was.getAttribute('data-drawn') || 0) : 0;
    const again = Boolean(was && !was.hidden && was.getAttribute('data-for') === name);
    line.click();
    let shown = false;
    for (let waited = 1; waited <= 300; waited += 1) {
      await frame();
      const now = pane();
      shown = Boolean(now && !now.hidden && now.getAttribute('data-for') === name &&
        (again || Number(now.getAttribute('data-drawn') || 0) > before));
      if (shown ? waited >= 2 : (quiet || again) && waited >= 2) { break; }
    }
    if (shown) {
      drawn += 1;
      pane().querySelectorAll(':scope > figure.drawing[data-drafted]').forEach((figure) => {
        figure.getAttribute('data-drafted').split(' ').filter(Boolean).forEach((one) => read.add(one));
      });
    } else if (!quiet) {
      found.push(name + ': its pane is never drawn for it');
    }
    found.push(...overlaps(root).map((said) => name + ': ' + said));
    found.push(...statuses(root, states).map((said) => name + ': ' + said));
    found.push(...heads(root).map((said) => name + ': ' + said));
  }
  return { found: found, drawn: drawn, read: Array.from(read) };
}"""
def _type_drafts(page, typed: dict) -> None:
    """Type a stress draft (`STRESS_DRAFTS`) into its boxes, sending nothing: each in the tab that
    holds it, that tab shown first (a reload shows the page's first). A key `choice:<setting>`
    presses that box's choice whose words begin with the value (`.ch[data-choice]`); a key
    `ticks:<setting>` with "all" ticks every pairing of that pool's grid not ticked yet. A field
    is the setting's own box's where it has one (a color card's level field may carry the same
    `data-param` earlier on the page)."""
    for key, value in typed.items():
        if key.startswith("ticks:"):
            name = key.partition(":")[2]
            tab, root = next((tab, root) for tab, root in _SETTING_TABS
                             if page.query_selector(f'{root} .box[data-card="{name}"]') is not None)
            page.click(f'label[for="{tab}"]')
            page.wait_for_selector(f"{root} .box", state="attached")
            page.evaluate("([root, name]) => { const line = Array.from(document.querySelectorAll(root + "
                          "' > .summary .line[data-open]')).find((one) => one.getAttribute('data-open') "
                          "=== name); if (line) { line.click(); } }", [root, name])
            assert value == "all", value
            ticks = f'{root} .box[data-card="{name}"] input.tick[data-bit]'
            for at in range(page.locator(ticks).count()):
                tick = page.locator(ticks).nth(at)
                if not tick.is_checked():
                    tick.click()
            continue
        if key.startswith("choice:"):
            # The setting's own box, or the group's box that holds its choices (Task 4 of the
            # drawings' try-out revision: "Target position"'s place).
            name = key.partition(":")[2]
            tab, root, card = next(
                (tab, root, found.get_attribute("data-card")) for tab, root in _SETTING_TABS
                for found in (page.query_selector(f'{root} .box[data-card="{name}"]') or page.query_selector(
                    f'{root} .box:has([data-choices="{name}"])'),) if found is not None)
            page.click(f'label[for="{tab}"]')
            page.wait_for_selector(f"{root} .box", state="attached")
            page.evaluate("([root, name]) => { const line = Array.from(document.querySelectorAll(root + "
                          "' > .summary .line[data-open]')).find((one) => one.getAttribute('data-open') "
                          "=== name); if (line) { line.click(); } }", [root, card])
            choices = (f'{root} .box[data-card="{card}"] [data-choices="{name}"]' if card != name
                       else f'{root} .box[data-card="{card}"]')
            page.click(f'{choices} .ch[data-choice^="{value}"]')
            continue
        box, _, field = key.partition("/")
        found = (f'.box[data-card="{box}"]' if field else f'input[data-param="{key}"]')
        tab, root = next((tab, root) for tab, root in _SETTING_TABS
                         if page.query_selector(f"{root} {found}") is not None)
        page.click(f'label[for="{tab}"]')
        page.wait_for_selector(f"{root} .box", state="attached")
        if field:
            # The drawn side, on the first shape whose fields hold this one (a list's `values`
            # before a weighted list's), picked where another is (Task 4 of the drawings' try-out
            # revision: "Array layouts" opens on uniform).
            card = f'{root} .box[data-card="{box}"]'
            page.click(f'{card} [data-switch="drawn"]')
            shape = page.get_attribute(f'{card} [data-fields]:has(input[data-form="{field}"])', "data-fields")
            if page.input_value(f'{card} select[data-shape]') != shape:
                page.select_option(f'{card} select[data-shape]', shape)
            page.fill(f'{card} [data-fields="{shape}"] input[data-form="{field}"]', value)
        else:
            own = f'{root} .box[data-card="{key}"] input[data-param="{key}"]'
            page.fill(own if page.query_selector(own) is not None else f'{root} input[data-param="{key}"]',
                      value)


def _typed_setting(key: str) -> str:
    """The setting a `STRESS_DRAFTS` key types into: `box/field`'s box, `choice:`'s and `ticks:`'s
    setting, else the key itself."""
    return key.partition(":")[2] if ":" in key else key.partition("/")[0]


def _already_in_force(made, key: str, typed: str) -> bool:
    """Whether a `STRESS_DRAFTS` field types the value its setting holds in force (the pop-out's
    `go_delay` 0, `blink_grace` 0): no draft, then, but the value every pane is
    drawn at, so the matrix's pass at rest already draws that stress. A drawn side's field, a
    choice or a tick is always a draft."""
    if ":" in key or "/" in key:
        return False
    row = next((row for row in made.params if row.name == key), None)
    if row is None or not isinstance(row.value, (int, float)):
        return False
    try:
        number = float(typed)
    except ValueError:
        return False
    return math.isclose(number, row.value * 100 if row.percent else row.value, abs_tol=1e-9)


#: **The values in force the polish matrix runs at** (the whole-build review's M4): the pop-out's
#: own, but where a stress draft types the pop-out's own value -- `go_delay` 0, `blink_grace` 0
#: -- another value is in force, so each stress is a real draft, drawn teal and dashed beside the
#: in-force outline.
MATRIX_IN_FORCE = {"go_delay": {"value": 0.2}, "blink_grace": {"value": 0.1},
                   # And the rows a run gives "Array layouts" and "Target position" (`_RUN_ROWS`).
                   "array_rotation": {"switch": "drawn"}, "target_place": {"value": "any"}}


def test_every_stress_draft_is_a_draft(tmp_path):
    """The whole-build review's M4: at the polish matrix's values in force (`MATRIX_IN_FORCE`), no
    field a stress draft types holds the value already in force, so every stress draws a draft."""
    made = _described(tmp_path, rows=MATRIX_IN_FORCE)
    same = [(said, key) for said, drafts in STRESS_DRAFTS.items() for key, typed in drafts.items()
            if _already_in_force(made, key, typed)]
    assert same == []


def _run_matrix(rig, tmp_path) -> dict:
    """**The whole polish matrix** (the setting drawings design's §5.7; the plan's Task 14), on the
    pop-out's own rows and description, signed in, every request the page makes heard: at each size
    of `_DRAWING_SIZES`, every line of both settings tabs opened in turn at rest (`_EVERY_PANE_DRAWN`)
    with the box's status line in every state of `STATUS_STATES` and each box's head uncut
    (`_HEAD_CUT`), with Explanations off and then on (the drawings' try-out revision's Task 8);
    Runtime, nothing past the window's side (`_ACROSS`) and each screen stand-in's words inside its
    padding (`_SCREEN_PADDED`); then, Explanations on (the longer words),
    for each stress draft of `STRESS_DRAFTS`, the page reloaded, the draft typed into its boxes
    (`_type_drafts`), and every line of both tabs opened again. What is found is kept, never raised, so every test of it reads
    the whole run: `found`, each polish finding with its size, tab and draft; `unread`, each stress
    setting no drawing shown drew a draft of (each a real draft at `MATRIX_IN_FORCE`); `rest`, the
    panes drawn at rest by size, tab and Explanations;
    `typed`, the stress drafts typed; `requests`, every URL the page asked for; `seen`, every
    command the rig was handed."""
    made = _described(tmp_path, rows=MATRIX_IN_FORCE)
    _show(rig, made)
    page = rig.browser_page()
    requests: list = []
    page.on("request", lambda request: requests.append(request.url))
    _sign_in(page)
    found, unread, rest, typed = [], [], {}, 0
    for width, height in _DRAWING_SIZES:
        page.set_viewport_size({"width": width, "height": height})
        # At rest with Explanations off, as the page opens, then on (Task 8 of the drawings'
        # try-out revision): every line of both tabs in each.
        for explain in ("off", "on"):
            if page.get_attribute("body", "data-explain") != explain:
                _press_explain(page)
            assert page.get_attribute("body", "data-explain") == explain
            for tab, root in _SETTING_TABS:
                page.click(f'label[for="{tab}"]')
                page.wait_for_selector(f"{root} .box", state="attached")
                seen = page.evaluate(_EVERY_PANE_DRAWN, [root, [list(state) for state in STATUS_STATES]])
                found += [(width, tab, f"at rest, explanations {explain}", said) for said in seen["found"]]
                rest[(width, tab, explain)] = seen["drawn"]
        # Runtime too, as the page stands at this size: nothing past the window's side.
        page.click('label[for="t-runtime"]')
        _frames_pass(page)
        found += [(width, "t-runtime", "at rest", said) for said in page.evaluate(_ACROSS)]
        # And each screen stand-in's words inside its padding (the fix wave's Fix 2).
        found += [(width, "t-runtime", "at rest", said)
                  for said in page.evaluate(_SCREEN_PADDED)]
        # The stress drafts with Explanations on, the longer words (kept through each reload).
        for said, drafts in STRESS_DRAFTS.items():
            page.reload()
            page.wait_for_selector("#params .box", state="attached")
            assert page.get_attribute("body", "data-explain") == "on"
            _type_drafts(page, drafts)
            typed += 1
            read: set = set()
            for tab, root in _SETTING_TABS:
                page.click(f'label[for="{tab}"]')
                page.wait_for_selector(f"{root} .box", state="attached")
                seen = page.evaluate(_EVERY_PANE_DRAWN, [root, None])
                found += [(width, tab, said, words) for words in seen["found"]]
                read.update(seen["read"])
            drafted = {_typed_setting(key) for key in drafts}
            unread += [(width, said, name) for name in sorted(drafted - read)]
        _press_explain(page)
    return {"found": found, "unread": unread, "rest": rest, "typed": typed, "requests": requests,
            "seen": list(rig.dispatch.seen)}


@pytest.fixture(scope="module")
def polish_matrix(tmp_path_factory):
    """**The whole polish matrix, run once for the tests that read it** (`_run_matrix`): what it
    found and every request the page made, so the matrix is walked once, not once per test. Its
    browser is closed before the result is handed on: Playwright's sync API allows one at a time,
    and the module's other tests each start their own."""
    tmp_path = tmp_path_factory.mktemp("matrix")
    with browser() as launched:
        made = _Rig(tmp_path, launched)
        try:
            return _run_matrix(made, tmp_path)
        finally:
            made.close()


def test_drawings_never_overlap_or_leave(polish_matrix):
    """The setting drawings design's §5.7 test, the polish harness every drawing task extends, over
    the whole matrix (`_run_matrix`): on the pop-out's own rows and description, at 1024, 1280 and
    1440 by 800 and 390 by 844, in both settings tabs, with Explanations off and on, each summary
    line opened in turn and its pane waited for, no text in any drawing overlapping another, leaving its drawing, its pane or the
    editor, under 11 px, or off its leader, nothing scrolling sideways (`_DRAWING_OVERLAPS`), and no
    box's status line cut or leaving its box in any of its states (`STATUS_STATES`, `_STATUS_CUT`),
    no box's head cut (`_HEAD_CUT`), and Runtime never scrolling sideways (`_ACROSS`); then again with each stress draft typed, not sent (`STRESS_DRAFTS`), each drawn by a drawing
    shown with its own line opened -- a stress no drawing reads stresses nothing. Through the wire,
    in a real browser: the plan's commit chain runs it in WebKit too, for Safari."""
    assert polish_matrix["found"] == []
    assert polish_matrix["unread"] == [], "each stress draft is drawn by a drawing its lines open"
    assert len(polish_matrix["rest"]) == len(_DRAWING_SIZES) * len(_SETTING_TABS) * 2
    assert all(drawn > 0 for drawn in polish_matrix["rest"].values()), polish_matrix["rest"]


def test_nothing_in_the_matrix_was_sent(polish_matrix):
    """The setting drawings design's "nothing sent", over the whole polish matrix: every stress
    draft typed at every size, every line of both tabs opened, and in the whole run the page asked
    for no `/commands` and the rig was handed no command. The page was heard (its own page and
    fonts are among its requests), so an empty list is not a deaf one."""
    from urllib.parse import urlsplit

    paths = [urlsplit(url).path for url in polish_matrix["requests"]]
    assert polish_matrix["typed"] == len(STRESS_DRAFTS) * len(_DRAWING_SIZES)
    assert "/" in paths and any(path.startswith("/fonts/") for path in paths), "the page was heard"
    assert [path for path in paths if path.startswith("/commands")] == []
    assert polish_matrix["seen"] == [], "typing sends nothing"


def test_the_status_states_say_the_pages_own_words():
    """`STATUS_STATES` says what the page says: each piece of the page's own words it uses is in the
    page's script, so the polish matrix measures the words a box can show, not made-up ones."""
    import inspect

    source = inspect.getsource(web)
    for piece in ("not sent", "sent alone · cannot be withdrawn", " is waiting", "cannot send · ",
                  "'s draw and its range go one at a time", " needs a number", "sending…",
                  "withdrawing…", "waiting · you", "refused · with the changes applied together",
                  "not confirmed by the rig · check the value in force", "withdrawn · it never applied",
                  " changed this from trial ", "withdraw all "):
        assert piece in web._SCRIPT or piece in source, piece


#: **Every summary line of a tab opened in turn, what its pane shows** (`root`): its setting, whether
#: it is a ceiling's or a New color... line, and the pane after it -- hidden, drawn for whom, its
#: "no drawing" words, and each figure's kind and drawn height -- waited for as `_EVERY_PANE_DRAWN`
#: waits.
_EVERY_LINE_OPENED = """async (root) => {
  const frame = () => new Promise((done) => requestAnimationFrame(done));
  const pane = () => document.querySelector(root + ' > .editing > .drawings');
  const values = JSON.parse(document.getElementById('drawing-values-data').textContent);
  const opened = [];
  for (const line of document.querySelectorAll(root + ' > .summary .line[data-open]')) {
    const name = line.getAttribute('data-open');
    const ceiling = Boolean(values.rows[name] && values.rows[name].ceiling);
    const newcolor = line.classList.contains('newcolor');
    const was = pane();
    const before = was ? Number(was.getAttribute('data-drawn') || 0) : 0;
    const again = Boolean(was && !was.hidden && was.getAttribute('data-for') === name);
    line.click();
    for (let waited = 1; waited <= 300; waited += 1) {
      await frame();
      const now = pane();
      const shown = Boolean(now && !now.hidden && now.getAttribute('data-for') === name &&
        (again || Number(now.getAttribute('data-drawn') || 0) > before));
      if (shown ? waited >= 2 : (ceiling || newcolor || again) && waited >= 2) { break; }
    }
    const now = pane();
    opened.push({ name: name, ceiling: ceiling, newcolor: newcolor, hidden: now.hidden,
      for: now.getAttribute('data-for'),
      none: Array.from(now.querySelectorAll(':scope > p.nodrawing')).map((one) => one.textContent),
      figures: Array.from(now.querySelectorAll(':scope > figure.drawing')).map((one) => [
        one.getAttribute('data-kind'), Number(one.querySelector(':scope > svg').getAttribute('height'))]) });
  }
  return opened;
}"""


def test_every_popout_line_opens_a_drawing_but_the_ceilings(rig, tmp_path):
    """The setting drawings design's §5.3 ("a test fails if any pop-out setting" says "no drawing for
    this setting yet") and its "No drawing for the ceilings": on the pop-out's own rows and
    description, every summary line of both settings tabs opened in turn draws its pane for it, with
    no "no drawing" words and every figure in it a drawing (an SVG of some height); a ceiling's line
    (`reward_correct`; `out_of_cage` is the session's clock, no row) and a New color... line leave
    the pane hidden; and every one of the pop-out's settings but the ceilings is opened by a line,
    its own or its group's."""
    made = _described(tmp_path)
    _show(rig, made)
    page = rig.browser_page()
    page.set_viewport_size({"width": 1280, "height": LAPTOP_H})
    opened = []
    for tab, root in _SETTING_TABS:
        page.click(f'label[for="{tab}"]')
        page.wait_for_selector(f"{root} .box", state="attached")
        opened += page.evaluate(_EVERY_LINE_OPENED, root)

    # The pop-out's one ceiling row; the time out of the cage is the session's clock, not a row.
    ceilings = {row.name for row in made.params if row.bounded}
    assert "reward_correct" in ceilings and ceilings <= {"reward_correct", "out_of_cage"}, ceilings
    for line in opened:
        if line["ceiling"] or line["newcolor"]:
            assert line["hidden"], line
            continue
        assert not line["hidden"] and line["for"] == line["name"], line
        if line["name"] in EVERY_TASKS:
            # The screen between trials' two, every task's own, which no structure places and so
            # no drawing draws yet (XC-606): their pane says so.
            assert line["none"] == ["no drawing for this setting yet"], line
            continue
        assert line["none"] == [] and line["figures"], line
        assert all(height > 0 for _, height in line["figures"]), line
    names = {line["name"] for line in opened if not line["newcolor"]}
    assert {line["name"] for line in opened if line["ceiling"]} == ceilings
    members = {name for group in made.groups if group.name in names for name in group.settings}
    assert {row.name for row in made.params} - ceilings - names - members == set()


def test_the_polish_harness_finds_what_it_must(rig, tmp_path):
    """The polish harness can fail (the repo's rule, "Prove a test can fail"): a test kind that
    draws two texts on each other, a text past its drawing's edge, a text at 9 px, and a leader
    that ends away from its label is found on each count; and so are words atop the pane at 9 px,
    and words there that are cut."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    page.evaluate("""() => WLX_DRAWINGS.register('screen', (ctx) => {
        ctx.text(10, 4, 'one', 'ink');
        ctx.text(14, 8, 'two', 'ink');
        ctx.text(ctx.width - 8, 30, 'past the edge', 'ink');
        ctx.text(10, 60, 'small', 'ink').style.fontSize = '9px';
        ctx.text(200, 60, 'far away', 'ink').setAttribute('data-label', 'x');
        ctx.shape('line', { x1: 10, y1: 90, x2: 40, y2: 90 }, 'leader').setAttribute('data-label', 'x');
        return { height: 100 };
    })""")
    _task_tab(page)
    _open_drawn(page, "ring_radius")

    found = page.evaluate(_DRAWING_OVERLAPS, "#params")

    for words in ('"one" overlaps screen "two"', '"past the edge" leaves its drawing',
                  '"small" is 9 px', '"far away"\'s leader does not end on it'):
        assert any(words in said for said in found), (words, found)
    # The words atop the pane (Task 12): a line at 9 px, and one that cannot wrap, cut.
    page.evaluate("""() => {
        const area = document.querySelector('#params > .editing > .drawings > .words');
        const small = document.createElement('p');
        small.textContent = 'tiny words';
        small.style.fontSize = '9px';
        const long = document.createElement('p');
        long.textContent = 'x'.repeat(400);
        long.style.whiteSpace = 'nowrap';
        long.style.overflow = 'hidden';
        long.style.overflowWrap = 'normal';
        area.append(small, long);
    }""")
    found = page.evaluate(_DRAWING_OVERLAPS, "#params")
    for words in ('the words "tiny words" under 11 px', 'the words "xxxxxxxx'):
        assert any(said.startswith(words) for said in found), (words, found)
    assert any(said.startswith('the words "xxxx') and said.endswith(" are cut") for said in found), found


def test_opening_a_setting_draws_its_pane_beside_the_editor(rig, tmp_path, capsys):
    """The setting drawings design's §5.6: at 1024, 1280 and 1440 by 800 the pane stands beside the
    box opened (its left at or past the box's right), at least 360 px wide at 1024 and at most 640
    at 1440, each drawing at the pane's own width with no scaled viewBox; the widths are printed
    for the ledger, not held to the design's estimates (about 420, 560 and 640)."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _task_tab(page)
    widths = {}
    for width in WIDTHS:
        # Read before the resize: the pane may be drawn at its new width before the next read.
        before = _pane_state(page)["drawn"]
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        if before == 0:
            _open_drawn(page, "set_size")
        else:
            _until(page, "Number(document.querySelector('#params > .editing > .drawings')"
                         f".getAttribute('data-drawn')) > {before}")
        _frames_pass(page)
        rects = page.evaluate("""() => {
            const box = document.querySelector('#params > .editing > .box[data-card="set_size"]');
            const pane = document.querySelector('#params > .editing > .drawings');
            return [box.getBoundingClientRect().toJSON(), pane.getBoundingClientRect().toJSON()];
        }""")
        state = _pane_state(page)
        box, pane = rects
        assert pane["left"] >= box["right"] - 0.5, (width, box, pane)
        assert state["kinds"] and state["viewBoxes"] == 0, state
        assert set(state["widths"]) == {math.floor(state["room"])}, state
        widths[width] = (round(pane["width"]), math.floor(state["room"]))
    assert widths[1024][0] >= 360 and widths[1440][0] <= 640, widths
    with capsys.disabled():
        print(f"\npane widths (pane, drawing) by window width: {widths}")


def test_below_900px_the_pane_sits_under_the_box(rig, tmp_path):
    """The setting drawings design's §5.6: below 900 px the shell is one column and the drawings sit
    under the box, inside the editor, tested at 390 by 844, with nothing scrolling sideways."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    page.set_viewport_size({"width": 390, "height": 844})
    _task_tab(page)
    _open_drawn(page, "set_size")

    box, pane, editor = page.evaluate("""() => [
        document.querySelector('#params > .editing > .box[data-card="set_size"]'),
        document.querySelector('#params > .editing > .drawings'),
        document.querySelector('#params > .editing')].map((one) => one.getBoundingClientRect().toJSON())""")

    assert pane["top"] >= box["bottom"] - 0.5, (box, pane)
    assert pane["left"] >= editor["left"] - 0.5 and pane["right"] <= editor["right"] + 0.5
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_typing_redraws_and_sends_nothing(rig, tmp_path):
    """The setting drawings design's §5.4: "They redraw from the draft on every keystroke, −/+
    press, switch or tick, with nothing sent": in five boxes -- keys typed in `set_size`'s field,
    `ring_radius`'s +, `fix_hold`'s switch to drawn, a pairing's tick and a look's choice -- the
    pane is drawn again each time, and no request reaches `/commands`."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    _sign_in(page)
    _task_tab(page)

    def redraws(name, act):
        _open_drawn(page, name)
        before = _pane_state(page)["drawn"]
        act()
        _until_drawn(page, name, before)

    def keys():
        page.fill('#params input[data-param="set_size"]', "")
        page.keyboard.type("42")

    redraws("set_size", keys)
    redraws("ring_radius", lambda: page.click('#params .box[data-card="ring_radius"] .stp[data-dir="1"]'))
    redraws("fix_hold", lambda: page.click('#params .box[data-card="fix_hold"] [data-switch="drawn"]'))
    redraws("pairings", lambda: page.click('#params .box[data-card="pairings"] input.tick[data-bit]'))
    redraws("fix_look", lambda: page.click(
        '#params .box[data-card="fix_look"] .ch[data-choice^="Ring"]'))

    merged = _pane_state(page)["merged"]["values"]
    assert merged["set_size"] == 42 and merged["ring_radius"] == 8.1
    assert merged["fix_look"].startswith("Ring")
    assert rig.dispatch.seen == []
    assert [url for url in asked if "/commands" in url] == []


def test_every_unsent_draft_counts(rig, tmp_path):
    """The setting drawings design's §5.4 ("Every unsent draft counts, so the drawings show what
    Apply all would send"): with `set_size`, a draw of `fix_hold`, a hue and a look drafted in their
    own boxes and none of them opened, the pane of `ring_radius` is drawn from all of them
    (`data-merged`), each over the value in force."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    hue = page.evaluate("""() => Array.from(document.querySelectorAll(
        '#params .box[data-card="odd_color"] .hues:not([hidden]) .hue[data-color]')).find((one) =>
        !one.classList.contains('on')).getAttribute('data-color')""")

    page.fill('#params input[data-param="set_size"]', "12")
    page.click('#params .box[data-card="fix_hold"] [data-switch="drawn"]')
    page.fill('#params .box[data-card="fix_hold"] input[data-form="shortest"]', "0.75")
    page.fill('#params .box[data-card="fix_hold"] input[data-form="longest"]', "1.25")
    page.click(f'#params .box[data-card="odd_color"] .hue[data-color="{hue}"]')
    page.click('#params .box[data-card="fix_look"] .ch[data-choice^="Square"]')
    _open_drawn(page, "ring_radius")

    state = _pane_state(page)
    values, shapes, drawn = (state["merged"][key] for key in ("values", "shapes", "drawn"))
    assert values["set_size"] == 12 and values["ring_radius"] == 8.0
    assert shapes["fix_hold"]["shape"] == "non_aging"
    assert shapes["fix_hold"]["numbers"] == {"shortest": 0.75, "longest": 1.25}
    assert drawn["fix_hold"] is True
    assert values["odd_color"] == hue and values["fix_look"].startswith("Square")
    assert "reward_correct" not in values, "the ceilings are left out"
    assert rig.dispatch.seen == []


def test_a_draft_that_cannot_send_draws_the_value_in_force_with_its_words(rig, tmp_path):
    """The plan's Review Focus 2: a half-typed draft is drawn at the value in force, with the box's
    own *cannot send* words in the pane -- "" and "-" (no number) and 4.5 in a whole setting.
    "1." is the number 1 to the page's checks, as to the rig's, so it is drawn as the 1 Apply would
    send, with no such words."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "set_size")
    field = '#params input[data-param="set_size"]'

    # Each typed draws something new (a pane drawn from the same is not drawn again).
    for typed, words in (("", "set_size needs a number"), ("4.5", "whole numbers only"),
                         ("-", "set_size needs a number"), ("1.", None), ("", "set_size needs a number")):
        before = _pane_state(page)["drawn"]
        page.fill(field, typed)
        _until_drawn(page, "set_size", before)
        state = _pane_state(page)
        if words is None:
            assert state["merged"]["values"]["set_size"] == 1 and state["cannot"] == [], state
        else:
            # 6, Crowd's start since the PI's answer of 2026-12-06 (BAS-06).
            assert state["merged"]["values"]["set_size"] == 6, (typed, state["merged"]["values"])
            assert state["cannot"] == [f"Number of discs: {words} · drawn at the value in force"], (
                typed, state["cannot"])
    assert rig.dispatch.seen == []


def test_the_pane_survives_a_frame_and_redraws_only_if_its_values_moved(rig, tmp_path):
    """The setting drawings design's §5.4: the pane sits in the editor, outside the boxes, so a
    frame that changes boxes in place keeps it -- the same node -- and draws it again only if a
    value it reads moved: a frame with the same values leaves it as drawn; one moving
    `ring_radius` draws it again from the new value."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "ring_radius")
    page.evaluate("document.querySelector('#params > .editing > .drawings').wlxSame = true")
    before = _pane_state(page)["drawn"]

    _show(rig, _described(tmp_path, trial_index=41))
    _arrived(page, 41)
    _frames_pass(page, 3)
    assert _pane_state(page)["drawn"] == before, "the same values draw nothing new"

    _show(rig, _described(tmp_path, trial_index=42, rows={"ring_radius": {"value": 10.0}}))
    _arrived(page, 42)
    _until_drawn(page, "ring_radius", before)
    assert _pane_state(page)["merged"]["values"]["ring_radius"] == 10.0
    assert page.evaluate("document.querySelector('#params > .editing > .drawings').wlxSame === true")


def test_a_rebuilt_tab_draws_its_pane_again(rig, tmp_path):
    """The setting drawings design's §5.4 and the plan's Review Focus 5: a frame that lays the boxes
    out anew -- a setting come -- makes `patchCards` rebuild the tab, its pane a new node, which is
    drawn again for the setting still opened, with its figures."""
    from wl_xcon.link import ParamRow

    made = _described(tmp_path)
    _show(rig, made)
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "ring_radius")
    page.evaluate("document.querySelector('#params > .editing > .drawings').wlxSame = true")
    before = _pane_state(page)
    extra = ParamRow.of("extra_wait", "s", 0.0, 5.0, 1.0, False)

    _show(rig, dataclasses.replace(_described(tmp_path, trial_index=41),
                                   params=made.params + (extra,)))
    _arrived(page, 41)
    _until_drawn(page, "ring_radius", before["drawn"])
    assert page.evaluate("document.querySelector('#params > .editing > .drawings').wlxSame !== true"), (
        "the tab was rebuilt")
    assert _pane_state(page)["kinds"] == before["kinds"] != []


def test_a_new_description_redraws_the_open_pane(rig, tmp_path):
    """The plan's Review Focus 1: a new description while a setting's pane is open (a new run, a new
    task, the stereoscope's viewports) draws the pane again at once, the rows unchanged; and where
    the new one lacks the setting, the pane says "no drawing for this setting yet"."""
    from wl_xcon import web

    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "ring_radius")
    before = _pane_state(page)["drawn"]

    stereo = _popout_description(tmp_path, STEREOSCOPE)
    _show(rig, _described(tmp_path, description=stereo, trial_index=41))
    _until_drawn(page, "ring_radius", before)
    assert _pane_state(page)["none"] == []

    lacking = _popout_description(tmp_path)
    del lacking["drawings"]["ring_radius"]
    lacking["key"] = "0000000000000000:00000000"
    before = _pane_state(page)["drawn"]
    _show(rig, _described(tmp_path, description=lacking, trial_index=42))
    _until_drawn(page, "ring_radius", before)
    state = _pane_state(page)
    assert state["none"] == [web.DRAWING_WORDS["none"]] and state["kinds"] == []


def test_a_pane_drawn_while_its_tab_is_hidden_is_laid_out_when_shown(rig, tmp_path):
    """The plan's Review Focus 5: a setting opened in the Training tab while that tab is hidden is
    not drawn at width 0; shown, its pane is drawn at its real width."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _task_tab(page)
    page.evaluate("document.querySelector('#training-params > .summary "
                  ".line[data-open=\"fade_in_step\"]').click()")
    _frames_pass(page, 3)
    assert _pane_state(page, "#training-params")["drawn"] == 0, "nothing drawn at width 0"

    page.click('label[for="t-training"]')
    _until_drawn(page, "fade_in_step", 0, "#training-params")
    state = _pane_state(page, "#training-params")
    assert state["room"] > 0 and state["kinds"]
    assert set(state["widths"]) == {math.floor(state["room"])}, state


def test_the_caption_says_your_edit_not_sent_only_while_a_draft_stands(rig, tmp_path):
    """The setting drawings design's §5.2: each drawing's caption adds "your edit, not sent" while a
    draft stands, and says it no more once the box holds the value in force again."""
    from wl_xcon import web

    said = web.DRAWING_WORDS["not_sent"]
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "set_size")
    field = '#params input[data-param="set_size"]'
    assert _pane_state(page)["captions"] and not any(said in one for one in _pane_state(page)["captions"])

    for typed, stands in (("8", True), ("6", False)):  # 6 in force (the PI, 2026-12-06, BAS-06)
        before = _pane_state(page)["drawn"]
        page.fill(field, typed)
        _until_drawn(page, "set_size", before)
        captions = _pane_state(page)["captions"]
        assert captions and all((said in one) is stands for one in captions), (typed, captions)


def test_a_setting_with_no_kind_says_so(rig, tmp_path):
    """The setting drawings design's §5.4: a setting the description gives no drawing says "no
    drawing for this setting yet" in its pane."""
    from wl_xcon import web
    from wl_xcon.link import ParamRow

    made = _described(tmp_path)
    _show(rig, dataclasses.replace(made, params=made.params + (
        ParamRow.of("extra_wait", "s", 0.0, 5.0, 1.0, False),)))
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "extra_wait")

    state = _pane_state(page)
    assert state["none"] == [web.DRAWING_WORDS["none"]] and state["kinds"] == []


def test_a_description_of_another_version_says_the_drawings_need_a_newer_console(rig, tmp_path):
    """The plan's Review Focus 1: a description this page's drawings cannot read (another
    `version`) is not drawn; the pane says "the drawings need a newer console"."""
    from wl_xcon import web

    newer = _popout_description(tmp_path)
    newer["version"] += 1
    _show(rig, _described(tmp_path, description=newer))
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "set_size")

    state = _pane_state(page)
    assert state["none"] == [web.DRAWING_WORDS["newer"]] and state["kinds"] == []


def test_a_ceiling_opens_no_pane(rig, tmp_path):
    """The setting drawings design: "No drawing for the ceilings" (`reward_correct`,
    `out_of_cage`): a ceiling opened shows no pane; another setting opened after it does."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "set_size")
    page.evaluate("document.querySelector('#params > .summary .line[data-open=\"reward_correct\"]')"
                  ".click()")
    _frames_pass(page)

    assert page.is_visible('#params > .editing > .box[data-card="reward_correct"]')
    assert _pane_state(page)["hidden"] is True
    _open_drawn(page, "ring_radius")


def test_opening_and_drafting_never_moves_the_editors_top(rig, tmp_path):
    """The setting drawings design's §5.6: "A minimum pane height per kind keeps the editor's top
    still": at 1280 by 800 and 390 by 844, the editor's top and the opened box's top stay where
    they were through opening a setting, drafting it, and opening another."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    top = ("[document.querySelector('#params > .editing').getBoundingClientRect().top + "
           "window.scrollY, Array.from(document.querySelectorAll('#params > .editing > .box'))"
           ".filter((box) => !box.hidden).map((box) => box.getBoundingClientRect().top + "
           "window.scrollY)[0]]")
    for width, height in ((1280, LAPTOP_H), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        _frames_pass(page)
        editor = page.evaluate(top)[0]
        _open_drawn(page, "set_size" if width == 1280 else "fix_window")
        opened = page.evaluate(top)
        before = _pane_state(page)["drawn"]
        # A draft away from the value in force: set_size's is 6 since the PI's answer of 2026-12-06.
        page.fill('#params input[data-param="set_size"]' if width == 1280 else
                  '#params input[data-param="fix_window"]', "8" if width == 1280 else "6")
        _until_drawn(page, "set_size" if width == 1280 else "fix_window", before)
        drafted = page.evaluate(top)
        _open_drawn(page, "ring_radius" if width == 1280 else "disc_size")
        assert opened[0] == editor == drafted[0] == page.evaluate(top)[0], width
        assert opened[1] == drafted[1] == page.evaluate(top)[1], width


def _tokens_kind(page) -> None:
    """**A trivial test kind** for every kind (`drawings.KINDS`), registered before a setting is
    opened: each draws a quiet fill, a draft's outline, the in-force outline, a hairline, an ink
    and a quiet text and one placed label, and names two swatches in its key."""
    from wl_xcon import drawings

    page.evaluate("""(kinds) => kinds.forEach((kind) => WLX_DRAWINGS.register(kind, (ctx) => {
        ctx.shape('rect', { x: 1, y: 1, width: 60, height: 20 }, 'fill');
        ctx.shape('rect', { x: 70, y: 1, width: 60, height: 20 }, 'draft');
        ctx.shape('rect', { x: 140, y: 1, width: 60, height: 20 }, 'force');
        ctx.shape('line', { x1: 0, y1: 30, x2: ctx.width, y2: 30 }, 'hair');
        ctx.text(2, 62, ctx.figure(ctx.merged.values[ctx.opened], ctx.rows[ctx.opened]), 'ink num');
        ctx.text(80, 62, 'quiet', '');
        ctx.labels([{ words: 'a label too long to fit', cls: 'ink', anchor: { x: 100, y: 21 },
                      inside: { x0: 70, x1: 130, y0: 1, y1: 21 } }],
                   { x0: 0, x1: ctx.width, y0: 0, y1: 56 });
        return { height: 90, key: [{ swatch: 'draft', words: 'your edit' },
                                   { swatch: 'force', words: 'in force' }] };
    }))""", list(drawings.KINDS))


#: **The colors a pane draws in, against the page's tokens** (the plan's Global Constraints, "Lab
#: colors"): each token resolved by a probe; every SVG element's fill and stroke never
#: `--distract`'s; every text's fill `--ink`'s or `--muted`'s; no opacity, fill or stroke opacity
#: below 1; and the key's swatches never `--distract`'s.
_PANE_COLORS = """(root) => {
  const pane = document.querySelector(root + ' > .editing > .drawings');
  const probe = (token) => {
    const span = document.createElement('span');
    span.style.color = 'var(' + token + ')';
    pane.appendChild(span);
    const color = getComputedStyle(span).color;
    span.remove();
    return color;
  };
  const ink = probe('--ink'), muted = probe('--muted'), distract = probe('--distract');
  const found = [];
  const nodes = Array.from(pane.querySelectorAll('svg:not(.measure) *'));
  nodes.forEach((node) => {
    const style = getComputedStyle(node);
    const said = node.tagName + '.' + (node.getAttribute('class') || '');
    if (style.fill === distract || style.stroke === distract) { found.push(said + ' is magenta'); }
    for (const which of ['opacity', 'fillOpacity', 'strokeOpacity']) {
      if (parseFloat(style[which]) < 1) { found.push(said + ' ' + which + ' ' + style[which]); }
    }
    if (node.tagName === 'text' && style.fill !== ink && style.fill !== muted) {
      found.push(said + ' text in ' + style.fill);
    }
  });
  pane.querySelectorAll('.key .sw').forEach((swatch) => {
    const style = getComputedStyle(swatch);
    if ([style.backgroundColor, style.borderTopColor].includes(distract)) { found.push('a magenta swatch'); }
  });
  const strokes = (cls) => nodes.filter((node) => node.classList.contains(cls))
    .map((node) => getComputedStyle(node).stroke);
  return { found: found, count: nodes.length, draft: strokes('draft'), hair: strokes('hair'),
           accent: probe('--accent') };
}"""


def test_the_drawings_use_the_lab_tokens(rig, tmp_path):
    """The plan's Global Constraints, "Lab colors": in the light and the dark theme, a pane drawn by
    a trivial test kind (`_tokens_kind`) uses the page's tokens alone -- no magenta, text in ink or
    the quiet gray, nothing made quiet by opacity, a draft in the accent, the hairline `#8894a6`
    solid -- and `drawings.js` writes no color of its own (`test_web`'s ASCII test)."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _tokens_kind(page)
    _task_tab(page)
    _open_drawn(page, "set_size")

    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        _frames_pass(page)
        seen = page.evaluate(_PANE_COLORS, "#params")
        assert seen["found"] == [], (scheme, seen["found"])
        assert seen["count"] >= 8, scheme
        assert set(seen["draft"]) == {seen["accent"]}, (scheme, seen)
        assert set(seen["hair"]) == {"rgb(136, 148, 166)"}, (scheme, seen)
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []


# --- Kinds 1 and 2: the trial timeline and the distribution (the setting drawings plan's Task 8) --

#: **A drawn figure of one kind, as the timeline tests read it** (`[root, kind]`): its segments
#: (`rect.seg[data-state]`, each part of a drawn wait apart), its texts with their boxes, its
#: ticks, limits, outlines in force, error words, blanks, grace marks, axis breaks and patterns,
#: its caption and key items, the bar's top and bottom, and the page's accent and its soft tint
#: resolved, all in the figure's own pixels.
_FIGURE = """([root, kind]) => {
  const figure = document.querySelector(root + ' > .editing > .drawings > figure.drawing[data-kind="' + kind + '"]');
  if (!figure) { return null; }
  const svg = figure.querySelector(':scope > svg');
  const all = (selector) => Array.from(svg.querySelectorAll(selector));
  const num = (node, name) => Number(node.getAttribute(name));
  const probe = (token) => {
    const span = document.createElement('span');
    span.style.color = 'var(' + token + ')';
    figure.appendChild(span);
    const color = getComputedStyle(span).color;
    span.remove();
    return color;
  };
  const rect = (node) => ({ state: node.getAttribute('data-state'), part: node.getAttribute('data-part'),
    x: num(node, 'x'), y: num(node, 'y'), w: num(node, 'width'), h: num(node, 'height'),
    cls: node.getAttribute('class'), fill: getComputedStyle(node).fill, style: node.style.fill,
    grace: node.getAttribute('data-grace'), blank: node.getAttribute('data-blank'),
    force: node.getAttribute('data-force') });
  const line = (node) => ({ state: node.getAttribute('data-state'), limit: node.getAttribute('data-limit'),
    far: node.getAttribute('data-far'), grace: node.getAttribute('data-grace'), cls: node.getAttribute('class'),
    x1: num(node, 'x1'), y1: num(node, 'y1'), x2: num(node, 'x2'), y2: num(node, 'y2'),
    stroke: getComputedStyle(node).stroke, force: node.getAttribute('data-force') });
  const segments = all('rect.seg[data-state]').map(rect);
  return {
    segments: segments.filter((one) => one.grace === null && one.blank === null && !one.state.includes(' ') &&
                                       one.h > 10),
    strips: all('rect[data-grace], line[data-grace]').map((node) => node.tagName === 'rect' ? rect(node) : line(node)),
    texts: all('text').map((node) => { const box = node.getBBox(); return {
      words: node.textContent, cls: node.getAttribute('class'), state: node.getAttribute('data-state'),
      zero: node.getAttribute('data-zero'), error: node.getAttribute('data-error'),
      limit: node.getAttribute('data-limit'), open: node.getAttribute('data-open'),
      blank: node.getAttribute('data-blank'), grace: node.getAttribute('data-grace'),
      x: box.x, y: box.y, w: box.width, h: box.height }; }),
    ticks: all('line.tick').map(line),
    limits: all('line.limit').map(line),
    forces: all('[data-force]').map((node) => node.tagName === 'rect' ? rect(node) : line(node)),
    blanks: all('rect[data-blank]').map(rect),
    breaks: all('line.break').length,
    patterns: all('pattern').length,
    bars: all('rect.dbar').length,
    caption: figure.querySelector(':scope > figcaption .cap').textContent,
    keys: Array.from(figure.querySelectorAll(':scope > figcaption .key .ki')).map((one) => one.textContent),
    barTop: segments.length ? Math.min(...segments.filter((one) => one.h > 10).map((one) => one.y)) : null,
    barBottom: segments.length ? Math.max(...segments.filter((one) => one.h > 10).map((one) => one.y + one.h)) : null,
    accent: probe('--accent'), soft: probe('--accent-soft'),
  };
}"""


def _figure(page, kind: str = "timeline", root: str = "#params") -> dict:
    return page.evaluate(_FIGURE, [root, kind])


def _per_second(drawn: dict) -> float:
    """The figure's pixels per second, from the time between trials (1 s in force)."""
    between = [one for one in drawn["segments"] if one["state"] == "between"]
    assert len(between) == 1, drawn["segments"]
    return between[0]["w"]


def _named(drawn: dict, state: str) -> list:
    """The words naming `state` on the timeline: its label above the bar, or the key's words for
    the number standing in its segment."""
    said = [one["words"] for one in drawn["texts"] if one["state"] == state and one["cls"] != "marker"]
    numbers = [one["words"] for one in drawn["texts"] if one["state"] == state and one["cls"] == "marker"]
    for number in numbers:
        said += [item[len(number):] for item in drawn["keys"] if item.startswith(number) and
                 not item[len(number):len(number) + 1].isdigit()]
    return said


def test_the_timeline_names_each_state_by_its_setting_left_to_right(rig, tmp_path):
    """The setting drawings design's §5.2, item 1, and §6 ("Segments are named by the settings that
    time them"): opened on the time between trials, the timeline is one correct trial, its
    segments the path's states left to right (the go's delay, 0 s, a tick), each named by its
    setting's label -- above the bar, or by a number in its segment and the key."""
    description = _popout_description(tmp_path)
    path = description["timelines"]["search"]["path"]
    labels = description["labels"]
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _task_tab(page)

    for width in (1024, 390):
        page.set_viewport_size({"width": width, "height": 844 if width < 900 else LAPTOP_H})
        _open_drawn(page, "inter_trial" if width == 1024 else "target_hold")
        drawn = _figure(page)

        lasting = [step["state"] for step in path if step["state"] != "delay"]
        ordered = sorted(drawn["segments"], key=lambda one: one["x"])
        assert [one["state"] for one in ordered] == lasting, width
        assert all(a["x"] + a["w"] <= b["x"] + 0.5 for a, b in zip(ordered, ordered[1:])), width
        for step in path:
            if step["state"] == "delay":
                continue
            label = labels[step["time"]["setting"]]
            assert any(said.startswith(label) for said in _named(drawn, step["state"])), (
                width, step["state"], _named(drawn, step["state"]), drawn["keys"])
        assert drawn["caption"] == description["timelines"]["search"]["title"]
        assert [one["state"] for one in drawn["ticks"] if "zero" in one["cls"]] == ["delay"]


def test_the_opened_segment_is_teal_and_the_value_in_force_an_outline_only_under_a_draft(rig, tmp_path):
    """The setting drawings design's §5.2, item 1, and §6: the setting opened is teal (the page's
    accent), labeled with its value; the value in force is drawn as a quiet dashed outline only
    while a draft stands, at its own length: the target's hold, 0.30 s, drafted 0.60 s."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "target_hold")

    drawn = _figure(page)
    held = [one for one in drawn["segments"] if one["state"] == "on_target"]
    assert len(held) == 1 and "open" in held[0]["cls"] and held[0]["fill"] == drawn["accent"], held
    assert all("open" not in one["cls"] for one in drawn["segments"] if one["state"] != "on_target")
    assert drawn["forces"] == []
    assert [one["words"] for one in drawn["texts"] if one["open"]] == ["Target hold 0.30 s"]

    before = _pane_state(page)["drawn"]
    page.fill('#params input[data-param="target_hold"]', "0.6")
    _until_drawn(page, "target_hold", before)
    drawn = _figure(page)
    second = _per_second(drawn)
    held = [one for one in drawn["segments"] if one["state"] == "on_target"][0]
    assert held["w"] == pytest.approx(0.6 * second, abs=0.01)
    assert [(one["state"], one["force"]) for one in drawn["forces"]] == [(None, "on_target")]
    assert drawn["forces"][0]["w"] == pytest.approx(0.3 * second, abs=0.01)
    assert drawn["forces"][0]["x"] == pytest.approx(held["x"], abs=0.01)
    assert any("in force 0.30 s" in item for item in drawn["keys"]), drawn["keys"]
    assert [one["words"] for one in drawn["texts"] if one["open"]] == ["Target hold 0.60 s"]
    assert rig.dispatch.seen == []


def test_a_zero_go_delay_is_one_tick_in_an_upper_lane(rig, tmp_path):
    """The setting drawings design's §5.3 (`go_delay`: "at 0, 'array on · go cue' as one tick"):
    the go's delay in force, 0 s, is no segment but one tick through the bar, teal when opened,
    labeled above the bar with its value and every mark struck there joined by a middle dot; at
    3 s it is a segment again, three seconds long."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "go_delay")

    drawn = _figure(page)
    assert "delay" not in [one["state"] for one in drawn["segments"]]
    ticks = [one for one in drawn["ticks"] if one["state"] == "delay"]
    assert len(ticks) == 1 and "open" in ticks[0]["cls"] and ticks[0]["stroke"] == drawn["accent"], ticks
    hold = [one for one in drawn["segments"] if one["state"] == "hold_fix"][0]
    assert ticks[0]["x1"] == pytest.approx(hold["x"] + hold["w"], abs=0.01)
    assert ticks[0]["y2"] >= drawn["barBottom"] - 0.01 and ticks[0]["y1"] < drawn["barTop"]
    zero = [one for one in drawn["texts"] if one["zero"]]
    assert [one["words"] for one in zero] == ["Delay before the go 0.00 s \u00b7 array on \u00b7 go cue"]
    assert zero[0]["y"] + zero[0]["h"] < drawn["barTop"]

    before = _pane_state(page)["drawn"]
    page.fill('#params input[data-param="go_delay"]', "3")
    _until_drawn(page, "go_delay", before)
    drawn = _figure(page)
    delay = [one for one in drawn["segments"] if one["state"] == "delay"]
    assert len(delay) == 1 and delay[0]["w"] == pytest.approx(3 * _per_second(drawn), abs=0.01)
    assert [one for one in drawn["ticks"] if one["state"] == "delay"] == []
    assert [one["words"] for one in drawn["texts"] if one["open"]] == ["Delay before the go 3.00 s"]


def test_an_up_to_wait_is_hatched_and_a_drawn_wait_shows_its_range(rig, tmp_path):
    """The setting drawings design's §5.2, item 1: an "up to" wait (the time to find the fixation
    point) is hatched, by a pattern, teal when opened, and the key says what hatching means; a
    drawn wait (the fixation hold drafted non-aging 0.75-1.25 s) is solid to its least and the
    accent's soft tint to its most, each part to scale."""
    from wl_xcon import web

    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "fix_acquisition")

    drawn = _figure(page)
    finding = [one for one in drawn["segments"] if one["state"] == "await_fix"]
    assert len(finding) == 1 and "hatched" in finding[0]["cls"] and "open" in finding[0]["cls"]
    assert finding[0]["style"].startswith("url(") and drawn["patterns"] >= 3
    assert web.DRAWING_WORDS["timeline"]["hatched"] in drawn["keys"]
    assert [one["words"] for one in drawn["texts"] if one["open"]] == [
        "Time to find the fixation point up to 2.00 s"]

    _open_drawn(page, "fix_hold")
    page.click('#params .box[data-card="fix_hold"] [data-switch="drawn"]')
    page.fill('#params .box[data-card="fix_hold"] input[data-form="shortest"]', "0.75")
    page.fill('#params .box[data-card="fix_hold"] input[data-form="longest"]', "1.25")
    _until(page, "document.querySelectorAll('#params > .editing > .drawings > figure[data-kind=\"timeline\"] "
                 "rect.seg[data-state=\"hold_fix\"][data-part=\"rest\"]').length === 1 && "
                 "document.querySelector('#params > .editing > .drawings > figure[data-kind=\"timeline\"] "
                 "text[data-open]').textContent.endsWith('1.25 s')")
    drawn = _figure(page)
    second = _per_second(drawn)
    parts = {one["part"]: one for one in drawn["segments"] if one["state"] == "hold_fix"}
    assert set(parts) == {"least", "rest"}
    assert parts["least"]["w"] == pytest.approx(0.75 * second, abs=0.01)
    assert parts["rest"]["w"] == pytest.approx(0.5 * second, abs=0.01)
    assert parts["least"]["fill"] == drawn["accent"] and parts["rest"]["fill"] == drawn["soft"]
    assert [one["words"] for one in drawn["texts"] if one["open"]] == ["Fixation hold 0.75\u20131.25 s"]
    assert web.DRAWING_WORDS["timeline"]["drawn"] in drawn["keys"]
    assert rig.dispatch.seen == []


def test_errors_drop_below_to_their_timeout(rig, tmp_path):
    """The setting drawings design's §5.2, item 1 ("Errors drop below to 'timeout 2.00 s'") and
    §5.3 (`timeout`: every error branch's blank, together): each error off a lasting state is words
    under the bar, "<outcome> → timeout <figure> s"; opened on the timeout drafted at 60 s, every
    error says 60.00 s and the blank they share is one teal bar, behind an axis break."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "fix_hold")

    drawn = _figure(page)
    errors = {one["error"]: one["words"] for one in drawn["texts"] if one["error"]}
    assert errors == {"hold_fix": "fixation break \u2192 timeout 2.00 s",
                      "flight": "wrong target \u00b7 abort \u2192 timeout 2.00 s",
                      "on_target": "target break \u2192 timeout 2.00 s"}
    assert all(one["y"] > drawn["barBottom"] for one in drawn["texts"] if one["error"])
    assert drawn["blanks"] == [] and drawn["breaks"] == 2, "the far fixation limit's break alone"

    _open_drawn(page, "timeout")
    before = _pane_state(page)["drawn"]
    page.fill('#params input[data-param="timeout"]', "60")
    _until_drawn(page, "timeout", before)
    drawn = _figure(page)
    errors = [one["words"] for one in drawn["texts"] if one["error"]]
    assert len(errors) == 3 and all(said.endswith("\u2192 timeout 60.00 s") for said in errors), errors
    assert len(drawn["blanks"]) == 2 and all("open" in one["cls"] for one in drawn["blanks"])
    assert drawn["breaks"] == 2, "the blank's own break"
    assert [one["words"] for one in drawn["texts"] if one["blank"]] == ["Timeout after an error 60.00 s"]
    assert any("in force 2.00 s" in item for item in drawn["keys"]), drawn["keys"]


def test_a_limit_is_a_tick_past_its_hold(rig, tmp_path):
    """The setting drawings design's §5.2, item 1 ("A limit is a tick past its hold, behind an axis
    break when it is far off scale"): the target's hold limit drafted at 1 s is a teal tick 1 s
    past that hold's start, to scale; the fixation hold's, 10 s, lies further than FAR times the
    trial and stands behind an axis break."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "target_hold_limit")
    before = _pane_state(page)["drawn"]
    page.fill('#params input[data-param="target_hold_limit"]', "1")
    _until_drawn(page, "target_hold_limit", before)

    drawn = _figure(page)
    held = [one for one in drawn["segments"] if one["state"] == "on_target"]
    assert len(held) == 1, drawn["segments"]
    held = held[0]
    limit = [one for one in drawn["limits"] if one["limit"] == "target_hold_limit"]
    assert len(limit) == 1 and "open" in limit[0]["cls"] and limit[0]["far"] == "false", limit
    assert limit[0]["x1"] == pytest.approx(held["x"] + _per_second(drawn), abs=0.01)
    assert limit[0]["stroke"] == drawn["accent"] and drawn["breaks"] == 0
    assert [one["words"] for one in drawn["texts"] if one["limit"]] == ["Target hold limit 1.00 s"]

    _open_drawn(page, "fix_hold_limit")
    drawn = _figure(page)
    limit = [one for one in drawn["limits"] if one["limit"] == "fix_hold_limit"]
    assert len(limit) == 1 and limit[0]["far"] == "true" and drawn["breaks"] == 2, (limit, drawn["breaks"])
    last = max(one["x"] + one["w"] for one in drawn["segments"])
    assert limit[0]["x1"] > last + 10
    assert [one["words"] for one in drawn["texts"] if one["limit"]] == ["Fixation hold limit 10.00 s"]
    assert rig.dispatch.seen == []


def test_the_catch_settings_show_the_catch_trial(rig, tmp_path):
    """The setting drawings design's Q2 ("the catch settings show the catch trial") and §5.3: the
    special trials' box draws the catch trial -- its states the target-absent trial's, its caption
    that trial's title -- with the catch hold teal once its field is focused; the time between
    trials draws the correct search trial, no catch."""
    description = _popout_description(tmp_path)
    catch = description["timelines"]["target_absent"]
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "Special trials")

    assert _pane_state(page)["kinds"] == ["shares", "timeline-catch"]
    drawn = _figure(page, "timeline-catch")
    assert [one["state"] for one in sorted(drawn["segments"], key=lambda one: one["x"])] == [
        step["state"] for step in catch["path"] if step["state"] != "delay"]
    assert drawn["caption"] == catch["title"]

    before = _pane_state(page)["drawn"]
    page.focus('#params input[data-param="catch_hold"]')
    _until_drawn(page, "Special trials", before)
    drawn = _figure(page, "timeline-catch")
    held = [one for one in drawn["segments"] if one["state"] == "go"]
    assert len(held) == 1 and "open" in held[0]["cls"], held
    assert [one["words"] for one in drawn["texts"] if one["open"]] == ["Catch hold 0.50 s"]

    _open_drawn(page, "inter_trial")
    assert _pane_state(page)["kinds"] == ["timeline"]
    assert _figure(page)["caption"] == description["timelines"]["search"]["title"]


def test_the_graces_show_the_allowance_strip(rig, tmp_path):
    """The setting drawings design's §5.2, item 1 ("an allowance strip for the graces") and §5.3
    ("the gap a grace lets pass"): under each hold, a strip for each grace, named by its setting
    with its value; the blink's, 0 s, a tick, teal when opened; the tracker's 0.05 s gap to scale;
    the blink's drafted at 0.5 s a teal gap half a second long."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "blink_grace")

    assert _pane_state(page)["kinds"] == ["allowance"]
    drawn = _figure(page, "allowance")
    second = _per_second(drawn)
    blink = [one for one in drawn["strips"] if one["grace"] == "blink_grace"]
    lost = [one for one in drawn["strips"] if one["grace"] == "tracker_lost_grace"]
    assert sorted(one["state"] for one in blink) == sorted(one["state"] for one in lost) == ["hold_fix", "on_target"]
    assert all("tick" in one["cls"] and "open" in one["cls"] for one in blink), blink
    assert all(one["w"] == pytest.approx(0.05 * second, abs=0.01) and "open" not in one["cls"] for one in lost)
    assert {one["grace"]: one["words"] for one in drawn["texts"] if one["grace"]} == {
        "blink_grace": "Blink allowance 0.00 s", "tracker_lost_grace": "Tracker dropout allowance 0.05 s"}
    assert all(one.get("y", one.get("y1")) > drawn["barBottom"] for one in drawn["strips"])

    before = _pane_state(page)["drawn"]
    page.fill('#params input[data-param="blink_grace"]', "0.5")
    _until_drawn(page, "blink_grace", before)
    drawn = _figure(page, "allowance")
    blink = [one for one in drawn["strips"] if one["grace"] == "blink_grace"]
    assert all("gap" in one["cls"] and "open" in one["cls"] for one in blink), blink
    assert all(one["w"] == pytest.approx(0.5 * _per_second(drawn), abs=0.01) for one in blink)
    assert rig.dispatch.seen == []


def test_the_distribution_shows_only_on_the_drawn_side_and_says_it_is_declared(rig, tmp_path):
    """The setting drawings design's §5.2, item 2: the declared distribution is drawn only while
    the setting is drawn each trial -- not for the fixation hold held fixed, nor for the time
    between trials; drafted drawn 0.75-1.25 s, its twenty bars and hazard, captioned "the declared
    distribution, not a measurement", from the draft; switched back to fixed, gone again."""
    from wl_xcon import web

    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "fix_hold")
    assert _pane_state(page)["kinds"] == ["timeline"]

    page.click('#params .box[data-card="fix_hold"] [data-switch="drawn"]')
    page.fill('#params .box[data-card="fix_hold"] input[data-form="shortest"]', "0.75")
    page.fill('#params .box[data-card="fix_hold"] input[data-form="longest"]', "1.25")
    _until(page, "document.querySelectorAll('#params > .editing > .drawings rect.dbar').length === 20 && "
                 "Array.from(document.querySelectorAll('#params > .editing > .drawings > figure[data-kind=\"distribution\"] "
                 "text')).some((one) => one.textContent === '1.25 s')")
    state = _pane_state(page)
    assert state["kinds"] == ["timeline", "distribution"]
    drawn = _figure(page, "distribution")
    assert drawn["caption"] == web.DRAWING_WORDS["said"] == web._PROFILE_SAID and drawn["bars"] == 20
    words = [one["words"] for one in drawn["texts"]]
    assert words[:1] == [web.DRAWING_WORDS["timeline"]["share"]] and "0.75 s" in words and "1.25 s" in words
    assert web.DRAWING_WORDS["not_sent"] in state["captions"][1]

    page.click('#params .box[data-card="fix_hold"] [data-switch="fixed"]')
    _until(page, "document.querySelectorAll('#params > .editing > .drawings > figure.drawing').length === 1")
    assert _pane_state(page)["kinds"] == ["timeline"]
    _open_drawn(page, "inter_trial")
    assert _pane_state(page)["kinds"] == ["timeline"]
    assert rig.dispatch.seen == []


# --- Kinds 3 and 4: the screen to scale and the fixation close-up (the setting drawings plan's Task 9) --

#: **A screen or close-up figure, as these tests read it** (`[root, kind]`): each eye's group
#: (`g.eye`: its eye, its centimeters-to-pixels scale, its straight-ahead point in pixels, its
#: panel, its quiet parts and its items -- each ring, band, direction, disc, window and look with
#: what it is, its center and radius in degrees, its class, whether it is the value in force, and
#: its points in pixels, read from the attribute so nothing is rounded to a float32), each
#: dimension; each look of a close-up (`g.fx`: its scale, center, look's points and swatch, scale
#: bar); every text with its box; the caption and key; the accent resolved.
_SCALED = """([root, kind]) => {
  const figure = document.querySelector(root + ' > .editing > .drawings > figure.drawing[data-kind="' + kind + '"]');
  if (!figure) { return null; }
  const svg = figure.querySelector(':scope > svg');
  const num = (node, name) => node.hasAttribute(name) ? Number(node.getAttribute(name)) : null;
  const pairs = (text) => text.trim().split(/\\s+/).map((pair) => pair.split(',').map(Number));
  const loops = (d) => d.split('Z').filter((part) => part.trim()).map((part) =>
    part.replace('M', '').split('L').map((pair) => pair.split(',').map(Number)));
  const line = (node) => [num(node, 'x1'), num(node, 'y1'), num(node, 'x2'), num(node, 'y2')];
  const item = (node) => ({ what: node.getAttribute('data-what'), index: num(node, 'data-index'),
    layout: num(node, 'data-layout'), target: node.getAttribute('data-target') === '1',
    x: num(node, 'data-x-deg'), y: num(node, 'data-y-deg'), r: num(node, 'data-r-deg'),
    cls: node.getAttribute('class'), force: node.getAttribute('data-force'), band: node.getAttribute('data-band'),
    direction: num(node, 'data-direction'), stroke: getComputedStyle(node).stroke,
    loops: node.tagName === 'polygon' ? [pairs(node.getAttribute('points'))] :
      node.tagName === 'path' ? loops(node.getAttribute('d')) : [],
    line: node.tagName === 'line' ? line(node) : null });
  const box = (node) => { const b = node.getBBox(); return { x: b.x, y: b.y, w: b.width, h: b.height }; };
  const probe = (token) => {
    const span = document.createElement('span');
    span.style.color = 'var(' + token + ')';
    figure.appendChild(span);
    const color = getComputedStyle(span).color;
    span.remove();
    return color;
  };
  return {
    width: Number(svg.getAttribute('width')), height: Number(svg.getAttribute('height')),
    eyes: Array.from(svg.querySelectorAll('g.eye')).map((eye) => ({
      eye: eye.getAttribute('data-eye'), s: num(eye, 'data-px-per-cm'), ox: num(eye, 'data-ox'), oy: num(eye, 'data-oy'),
      panel: box(eye.querySelector('rect[data-panel]')),
      masks: Array.from(eye.querySelectorAll('[data-mask]')).map((one) => one.getAttribute('data-mask')),
      items: Array.from(eye.querySelectorAll('[data-what]')).map(item),
      dims: Array.from(eye.querySelectorAll('line[data-dim]')).map((one) => ({ dim: one.getAttribute('data-dim'), line: line(one) })),
    })),
    looks: Array.from(svg.querySelectorAll('g.fx')).map((one) => ({
      look: one.getAttribute('data-look'), shape: one.getAttribute('data-shape'), m: num(one, 'data-px-per-cm'),
      cx: num(one, 'data-cx'), cy: num(one, 'data-cy'), x: num(one, 'data-x-deg'), y: num(one, 'data-y-deg'),
      ground: box(one.querySelector('rect.fx-ground')),
      outline: loops(one.querySelector('path.fx-look').getAttribute('d')),
      cls: one.querySelector('path.fx-look').getAttribute('class'),
      stroke: getComputedStyle(one.querySelector('path.fx-look')).stroke,
      srgb: one.querySelector('path.fx-look').getAttribute('data-srgb'),
      fill: getComputedStyle(one.querySelector('path.fx-look')).fill,
      bar: line(one.querySelector('line[data-bar]')),
      forces: one.querySelectorAll('[data-force]').length })),
    texts: Array.from(svg.querySelectorAll('text')).map((node) => ({ words: node.textContent,
      dim: node.getAttribute('data-dim'), eye: node.getAttribute('data-eye-name'),
      title: node.getAttribute('data-title'), bar: node.getAttribute('data-bar-words'),
      says: node.getAttribute('data-says'), position: num(node, 'data-position'), ...box(node) })),
    caption: figure.querySelector(':scope > figcaption .cap').textContent,
    keys: Array.from(figure.querySelectorAll(':scope > figcaption .key .ki')).map((one) => one.textContent),
    swatches: Array.from(figure.querySelectorAll(':scope > figcaption .key .sw')).map((one) => one.style.background),
    accent: probe('--accent'),
  };
}"""


def _scaled(page, kind: str = "screen", root: str = "#params") -> dict:
    return page.evaluate(_SCALED, [root, kind])


def _to_cm(eye: dict, point) -> tuple:
    """A pixel of an eye's group as centimeters from its straight-ahead point, +y up."""
    return ((point[0] - eye["ox"]) / eye["s"], (eye["oy"] - point[1]) / eye["s"])


def _same_points(eye: dict, drawn: list, want: list) -> bool:
    got = [_to_cm(eye, point) for point in drawn]
    return len(got) == len(want) and all(abs(a - b) <= 1e-9 for p, q in zip(got, want)
                                         for a, b in zip(p, q))


def _row_of(made, name: str):
    return next(row for row in made.params if row.name == name)


def _started_looks() -> dict:
    """**Each fixation look as a run starts it** (the pop-out's `Param.start`, in the rig's words,
    `review.appearance_words`), a row's `words` (`ParamRow.of`): the hold look a disc, the act look
    a ring."""
    from wl_xcon.cli import _load_task
    from wl_xcon.review import appearance_words
    from _demo import POPOUT, xtasks_or_skip

    # As `_popout_own` loads it: as the rig does, its parts through the load's own import.
    starts = {param.name: param.start for param in _load_task(xtasks_or_skip() / POPOUT).params}
    return {name: {"words": appearance_words(starts[name])} for name in ("fix_look", "fix_act_look")}


def test_the_screen_draws_the_panel_in_cm_with_each_circle_its_own(rig, tmp_path):
    """The setting drawings design's §5.2, item 3, and the plan's "No average pixels-per-degree":
    the panel is drawn in centimeters (its width and height over the drawing's one scale are the
    viewport's), and **each circle is its own** -- the ring, each disc at its place on the ring
    (`task.Array.positions`), each disc's window of its own radius, the fixation window and the
    fixation point, each at its own center and of its own size, its points `demoscreen._circle`'s
    for exactly that center and radius. So no two circles of one size share a radius in
    centimeters unless they stand at one eccentricity: the fixation window made as wide as a disc's
    window (1.5 degrees) is drawn smaller on the panel than each disc's, at 8 degrees out."""
    from itertools import combinations

    from wl_xcon.demoscreen import _circle, cm_of
    from wl_xcon.geometry import on_circle_deg, polar_of_deg
    from wl_xcon.viewport import viewports as viewports_of

    _show(rig, _described(tmp_path, rows={"fix_window": {"value": 1.5}}))
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "fix_window")
    drawn = _scaled(page)

    vp = viewports_of(RIG, DIRECT)[0]
    assert len(drawn["eyes"]) == 1, drawn["eyes"]
    (eye,) = drawn["eyes"]
    assert eye["eye"] == "both"
    # The panel's size as the browser reads it back is single precision: the PG32UCDM3's
    # 39.473 cm height reads 39.4729985 at 57 cm, 1.5e-6 off.
    assert eye["panel"]["w"] / eye["s"] == pytest.approx(vp.width_px * vp.pitch_cm[0], abs=1e-5)
    assert eye["panel"]["h"] / eye["s"] == pytest.approx(vp.height_px * vp.pitch_cm[1], abs=1e-5)
    # Crowd's six discs, its start since the PI's answer of 2026-12-06 (BAS-06).
    places = [on_circle_deg(0.0, 0.0, 8.0, 0.0 + 360.0 * i / 6) for i in range(6)]
    want = {("ring", None): (0.0, 0.0, 8.0), ("window", None): (0.0, 0.0, 1.5),
            ("look", None): (0.0, 0.0, 0.15)}
    for at, (x, y) in enumerate(places):
        want[("disc", at)] = (x, y, 0.5)
        want[("disc-window", at)] = (x, y, 3.0 * 1.0 / 2.0)
    circles = [item for item in eye["items"] if item["r"] is not None and item["force"] is None]
    assert sorted(((one["what"], one["index"]) for one in circles), key=str) == sorted(want, key=str)
    for one in circles:
        assert (one["x"], one["y"], one["r"]) == pytest.approx(want[(one["what"], one["index"])], abs=1e-9)
        assert len(one["loops"]) == 1, one["what"]
        assert _same_points(eye, one["loops"][0], _circle(vp, one["x"], one["y"], one["r"])), one["what"]
    lit = [one for one in circles if "sc-open" in (one["cls"] or "")]
    assert [one["what"] for one in lit] == ["window"] and lit[0]["stroke"] == drawn["accent"]

    def across(one) -> float:
        cx, cy = cm_of(vp, one["x"], one["y"])
        points = [_to_cm(eye, point) for point in one["loops"][0]]
        return sum(((px - cx) ** 2 + (py - cy) ** 2) ** 0.5 for px, py in points) / len(points)

    apart = 0
    for a, b in combinations(circles, 2):
        if abs(a["r"] - b["r"]) > 1e-12:
            continue
        if abs(polar_of_deg(a["x"], a["y"])[0] - polar_of_deg(b["x"], b["y"])[0]) < 1e-9:
            assert across(a) == pytest.approx(across(b), abs=1e-9), (a["what"], b["what"])
        else:
            apart += 1
            assert abs(across(a) - across(b)) > 1e-3, (a["what"], b["what"])
    assert apart == 6, "the fixation window against each disc's window, at one size"


def test_the_screen_labels_only_the_opened_dimension_along_the_widest_gap(rig, tmp_path):
    """§5.7, rule 5: the screen labels only the opened setting's dimension, along the widest gap
    between the discs: with five discs turned 30 degrees, the ring's distance a line from the
    array's center to the ring at the middle of the first widest gap from the odd disc (30 + 36
    degrees), a disc's size a line across the odd disc, square to the ring, and the count a label
    in that gap with no line; each label its setting's name and its value as its box writes it, and
    no other text is a dimension's."""
    from wl_xcon import web
    from wl_xcon.demoscreen import cm_of
    from wl_xcon.geometry import on_circle_deg
    from wl_xcon.viewport import viewports as viewports_of

    made = _described(tmp_path, rows={"set_size": {"value": 5}, "array_rotation": {"value": 30.0}})
    _show(rig, made)
    page = rig.browser_page()
    _task_tab(page)
    vp = viewports_of(RIG, DIRECT)[0]
    odd = on_circle_deg(0.0, 0.0, 8.0, 30.0)
    cases = (
        ("ring_radius", "Ring distance from center", 8, [(0.0, 0.0), on_circle_deg(0.0, 0.0, 8.0, 30.0 + 36.0)]),
        ("disc_size", "Disc size", 1, [on_circle_deg(*odd, 0.5, 30.0 - 90), on_circle_deg(*odd, 0.5, 30.0 + 90)]),
        ("set_size", "Number of discs", 5, None),
    )
    for name, label, value, ends in cases:
        _open_drawn(page, name)
        drawn = _scaled(page)
        assert len(drawn["eyes"]) == 1, drawn["eyes"]
        (eye,) = drawn["eyes"]
        dims = [one for one in drawn["texts"] if one["dim"] is not None]
        row = _row_of(made, name)
        assert [(one["dim"], one["words"]) for one in dims] == [
            (name, f"{label} {web._figure(row, value)}{' ' + row.unit if row.unit else ''}")], name
        if ends is None:
            assert eye["dims"] == [], name
            continue
        (line,) = eye["dims"]
        assert line["dim"] == name
        x1, y1, x2, y2 = line["line"]
        for (px, py), (x, y) in zip(((x1, y1), (x2, y2)), ends):
            assert _to_cm(eye, (px, py)) == pytest.approx(cm_of(vp, x, y), abs=1e-6), name


def test_a_drawn_direction_is_a_band(rig, tmp_path):
    """§5.2, item 3: a direction each trial draws (`array_rotation`, from 30 to 120 degrees here)
    is a band around the ring, from the ring less half a disc to the ring plus half a disc, over
    the draw's ends, lit while its setting is opened, with the discs at its least; a direction a
    draft types (90) is a single line from the array's center past the odd disc, the band gone,
    teal and dashed as a draft is, and the key says the value in force."""
    from wl_xcon.demoscreen import cm_of
    from wl_xcon.geometry import on_circle_deg
    from wl_xcon.viewport import viewports as viewports_of

    shape = {"shape": "uniform", "numbers": {"low": 30.0, "high": 120.0}, "values": [],
             "weights": [], "by": "task"}
    _show(rig, _described(tmp_path, rows={"array_rotation": {
        "source": "draw", "shape": shape, "draw": "uniform from 30 to 120 deg"}}))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "array_rotation")
    drawn = _scaled(page)
    vp = viewports_of(RIG, DIRECT)[0]
    assert len(drawn["eyes"]) == 1, drawn["eyes"]
    (eye,) = drawn["eyes"]

    (band,) = [one for one in eye["items"] if one["what"] == "band"]
    assert band["band"] == "30 120" and "sc-open" in band["cls"]
    assert [one for one in eye["items"] if one["what"] == "direction"] == []
    (outline,) = band["loops"]
    steps = len(outline) // 2 - 1
    for at, turn, reach in ((0, 30.0, 8.5), (steps, 120.0, 8.5), (steps + 1, 120.0, 7.5),
                            (len(outline) - 1, 30.0, 7.5)):
        assert _to_cm(eye, outline[at]) == pytest.approx(
            cm_of(vp, *on_circle_deg(0.0, 0.0, reach, turn)), abs=1e-6), at
    (odd,) = [one for one in eye["items"] if one["what"] == "disc" and one["index"] == 0]
    assert (odd["x"], odd["y"]) == pytest.approx(on_circle_deg(0.0, 0.0, 8.0, 30.0), abs=1e-9)

    before = _pane_state(page)["drawn"]
    page.fill('#params input[data-param="array_rotation"]', "90")
    _until_drawn(page, "array_rotation", before)
    drawn = _scaled(page)
    assert len(drawn["eyes"]) == 1, drawn["eyes"]
    (eye,) = drawn["eyes"]
    assert [one for one in eye["items"] if one["what"] == "band"] == []
    (aim,) = [one for one in eye["items"] if one["what"] == "direction"]
    assert aim["direction"] == 90 and aim["cls"] == "draft" and aim["stroke"] == drawn["accent"]
    x1, y1, x2, y2 = aim["line"]
    assert _to_cm(eye, (x1, y1)) == pytest.approx((0.0, 0.0), abs=1e-6)
    assert _to_cm(eye, (x2, y2)) == pytest.approx(cm_of(vp, *on_circle_deg(0.0, 0.0, 8.5, 90.0)), abs=1e-6)
    assert any(key.startswith("in force") for key in drawn["keys"]), drawn["keys"]
    assert rig.dispatch.seen == [], "typing sends nothing"


def _listed(turns) -> dict:
    """**"Array layouts" set to a person's list in force** (a `ParamRow`'s fields): each trial one
    of `turns`, as the rig's frame carries a drawn card's shape, its card offering its drawn side
    as a run's does (a ring's turn, `task.turn_settings`)."""
    return {"source": "form", "draw": "a list of " + ", ".join(f"{turn:g}" for turn in turns) + " deg",
            "switch": "drawn",
            "shape": {"shape": "list", "numbers": {}, "values": list(turns), "weights": [], "by": "person"}}


#: **The rows a run gives "Array layouts" and "Target position"** that the pop-out's rows before a
#: run do not (`_popout_own`): the ring's turn's card offering its drawn side (Task 2 of the
#: drawings' try-out revision), and the place at its start, "any", a word a run's row holds.
_RUN_ROWS = {"array_rotation": {"switch": "drawn"}, "target_place": {"value": "any"}}


def _discs(eye: dict, force: bool = False) -> list:
    return [one for one in eye["items"] if one["what"] == "disc" and (one["force"] is not None) == force]


def _type_layouts(page, typed: str) -> None:
    """Draft "Array layouts" as a list on its card's drawn side, sending nothing, and wait until the
    pane is drawn from that list (`data-merged`, set as it is drawn): the switch and the shape each
    redraw it first, so a count of draws alone may stop at one of those."""
    card = '#params .box[data-card="array_rotation"]'
    page.click(f'{card} [data-switch="drawn"]')
    page.select_option(f"{card} select[data-shape]", "list")
    page.fill(f'{card} [data-fields="list"] input[data-form="values"]', typed)
    values = [float(one) for one in typed.split(",")]
    _until(page, "((values) => { const merged = JSON.parse(document.querySelector('#params > .editing > "
                 ".drawings').getAttribute('data-merged') || '{}'); const shape = merged.shapes && "
                 "merged.shapes.array_rotation; return Boolean(shape && shape.by === 'draft' && "
                 "shape.shape === 'list' && JSON.stringify(shape.values) === JSON.stringify(values)); })("
                 + json.dumps(values) + ")")


def test_the_screen_draws_every_layout_with_the_opened_one_lit(rig, tmp_path):
    """The drawings' try-out revision (its plan's Task 4; the spec's Goal 2, the PI's example):
    **"Array layouts" at 0 and 45 with 4 discs draws both layouts**, eight discs, each a
    true-angle circle of its own at `turn + 90 i` on the ring (its points `demoscreen._circle`'s),
    the first layout in ink and the second in the quiet in-force outline, each layout's first disc's
    direction a line, and no band; opened, every layout's discs are lit teal. A list drafted on the
    card's drawn side (0 and 15) draws its eight discs teal and dashed, the eight in force quiet
    outlines beside them, the label saying the list; nothing is sent."""
    from wl_xcon.demoscreen import _circle
    from wl_xcon.geometry import on_circle_deg
    from wl_xcon.viewport import viewports as viewports_of

    made = _described(tmp_path, rows={**_RUN_ROWS, "set_size": {"value": 4},
                                      "array_rotation": _listed([0.0, 45.0])})
    _show(rig, made)
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    vp = viewports_of(RIG, DIRECT)[0]
    words = web.DRAWING_WORDS["screen"]

    def placed(eye, discs, turns):
        assert sorted((one["layout"], one["index"]) for one in discs) == [
            (k, i) for k in range(len(turns)) for i in range(4)]
        for one in discs:
            x, y = on_circle_deg(0.0, 0.0, 8.0, turns[one["layout"]] + 90.0 * one["index"])
            assert (one["x"], one["y"], one["r"]) == pytest.approx((x, y, 0.5), abs=1e-9), one
            assert len(one["loops"]) == 1 and _same_points(eye, one["loops"][0], _circle(vp, x, y, 0.5))

    _open_drawn(page, "ring_radius")
    (eye,) = _scaled(page)["eyes"]
    discs = _discs(eye)
    placed(eye, discs, [0.0, 45.0])
    assert {one["cls"] for one in discs if one["layout"] == 0} == {"sc-disc"}
    assert {one["cls"] for one in discs if one["layout"] == 1} == {"force"}
    assert sorted(one["direction"] for one in eye["items"] if one["what"] == "direction") == [0.0, 45.0]
    assert [one for one in eye["items"] if one["what"] == "band"] == []
    assert words["layouts"] in _scaled(page)["keys"]

    _open_drawn(page, "array_rotation")
    drawn = _scaled(page)
    (eye,) = drawn["eyes"]
    discs = _discs(eye)
    placed(eye, discs, [0.0, 45.0])
    assert all("sc-open" in one["cls"] for one in discs) and len(discs) == 8
    assert all(one["stroke"] == drawn["accent"] for one in discs)
    turned = _row_of(made, "array_rotation")
    listed = ", ".join(web._figure(turned, turn) for turn in (0.0, 45.0))
    assert [one["words"] for one in drawn["texts"] if one["dim"] == "array_rotation"] == [
        f"Array layouts {listed} deg"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []

    _type_layouts(page, "0, 15")
    drawn = _scaled(page)
    (eye,) = drawn["eyes"]
    placed(eye, _discs(eye), [0.0, 15.0])
    assert {one["cls"] for one in _discs(eye)} == {"draft"}
    placed(eye, _discs(eye, force=True), [0.0, 45.0])
    listed = ", ".join(web._figure(turned, turn) for turn in (0.0, 15.0))
    assert [one["words"] for one in drawn["texts"] if one["dim"] == "array_rotation"] == [
        f"Array layouts {listed} deg"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == [], "typing sends nothing"


def test_opening_the_place_lights_where_the_target_may_be(rig, tmp_path):
    """The drawings' try-out revision (its plan's Task 4; the PI's answers 2 and 4 of 2026-11-28):
    **opening "Target position" lights where the target may stand, in every layout**: at "any"
    all eight discs of the layouts 0 and 45 at 4 discs, and the first layout's positions numbered
    0 to 3 from its first disc counterclockwise (as the record numbers `stimuli[].objects`), each
    number beside its own disc; a chosen position 2 drafted lights the two discs at 180 and 225
    degrees, teal and dashed, the in-force places quiet beside them and the key saying "in force:
    any"; a chosen position 6, past the 4-disc ring, is drawn as any, with the words of the rig's
    fall-back (`check.PLACE_PAST_RING`). Nothing is sent."""
    import math

    from wl_xcon.geometry import on_circle_deg

    _show(rig, _described(tmp_path, rows={**_RUN_ROWS, "set_size": {"value": 4},
                                          "array_rotation": _listed([0.0, 45.0])}))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    words = web.DRAWING_WORDS["screen"]
    _open_drawn(page, "Target position")
    drawn = _scaled(page)
    (eye,) = drawn["eyes"]
    discs = _discs(eye)
    assert len(discs) == 8 and all(one["target"] and "sc-open" in one["cls"] for one in discs)
    numbers = sorted((one for one in drawn["texts"] if one["position"] is not None), key=lambda one: one["position"])
    assert [(one["position"], one["words"]) for one in numbers] == [(i, str(i)) for i in range(4)]
    firsts = {one["index"]: one for one in discs if one["layout"] == 0}

    def nearest(number) -> int:
        cx, cy = number["x"] + number["w"] / 2, number["y"] + number["h"] / 2
        return min(firsts, key=lambda i: math.dist((cx, cy), _px(eye, firsts[i])))

    assert [nearest(one) for one in numbers] == [0, 1, 2, 3]
    assert words["places"] in drawn["keys"] and words["numbered"] in drawn["keys"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []

    box = _b("Target position")
    before = _pane_state(page)["drawn"]
    page.click(f'{box} [data-choices="target_place"] .ch[data-choice="chosen"]')
    page.fill(f'{box} input[data-param="target_position"]', "2")
    _until(page, "(() => { const merged = JSON.parse(document.querySelector('#params > .editing > .drawings')"
                 ".getAttribute('data-merged') || '{}'); return merged.values && merged.values.target_place === "
                 "'chosen' && merged.values.target_position === 2; })()")
    _until_drawn(page, "Target position", before)
    drawn = _scaled(page)
    (eye,) = drawn["eyes"]
    lit = [one for one in _discs(eye) if one["cls"] == "draft"]
    assert sorted((one["layout"], one["index"]) for one in lit) == [(0, 2), (1, 2)]
    for one in lit:
        turn = (0.0, 45.0)[one["layout"]] + 180.0
        assert (one["x"], one["y"]) == pytest.approx(on_circle_deg(0.0, 0.0, 8.0, turn), abs=1e-9)
    assert sorted(math.degrees(math.atan2(one["y"], one["x"])) % 360 for one in lit) == pytest.approx([180.0, 225.0])
    assert len(_discs(eye, force=True)) == 8, "the places in force, any, quiet beside them"
    assert f"{web.DRAWING_WORDS['timeline']['in_force']} {words['any']}" in drawn["keys"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []

    before = _pane_state(page)["drawn"]
    page.fill(f'{box} input[data-param="target_position"]', "6")
    _until_drawn(page, "Target position", before)
    drawn = _scaled(page)
    (eye,) = drawn["eyes"]
    assert len([one for one in _discs(eye) if one["cls"] == "draft"]) == 8
    past = words["past_ring"].replace("{p}", "6").replace("{n}", "4 " + words["discs"])
    assert past in drawn["keys"], drawn["keys"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == [], "typing sends nothing"


def _px(eye: dict, one: dict) -> tuple:
    """A circle's center (its degrees) as the drawing's pixels, from its loop's mean."""
    loop = one["loops"][0]
    return (sum(p[0] for p in loop) / len(loop), sum(p[1] for p in loop) / len(loop))


def test_layouts_listed_twice_or_at_360_are_drawn_once(rig, tmp_path):
    """The drawings' try-out revision's Review Focus 3 (its plan's Task 4): **a list of layouts as a
    person types it**. The same turn twice (0, 0, 45) draws two layouts, eight discs; 0 and 360 one
    layout, four; one value (45) one; a value past 360 (405) is its turn on the circle, 45, as the
    rig shows a direction, and drawn once beside 45. Each is a draft, drawn teal and dashed; none
    is sent."""
    _show(rig, _described(tmp_path, rows={**_RUN_ROWS, "set_size": {"value": 4}}))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "array_rotation")
    for typed, turns in (("0, 0, 45", [0.0, 45.0]), ("0, 360", [0.0]), ("45", [45.0]), ("45, 405", [45.0])):
        _type_layouts(page, typed)
        (eye,) = _scaled(page)["eyes"]
        discs = _discs(eye)
        assert len(discs) == 4 * len(turns), (typed, len(discs))
        assert sorted({(one["layout"], round(one["x"], 9), round(one["y"], 9)) for one in discs}) == sorted(
            (one["layout"], round(one["x"], 9), round(one["y"], 9)) for one in discs), typed
        assert sorted(one["direction"] for one in eye["items"] if one["what"] == "direction"
                      and one["force"] is None) == turns, typed
        assert {one["cls"] for one in discs} == {"draft"}, typed
        assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == [], "typing sends nothing"


def test_a_stereoscope_shows_both_eyes(rig, tmp_path):
    """§5.2, item 3: through the stereoscope the screen shows both eyes, side by side as the panel
    holds them, each its own viewport in centimeters (half the panel), each named under it, each
    with what lies outside its field quiet; each eye's discs and windows where that eye sees them
    (`screen._eyes`: the left eye's image moved right by the vergence offset, the right's left),
    each circle `demoscreen._circle`'s on that eye's viewport."""
    from wl_xcon.demoscreen import _circle
    from wl_xcon.geometry import on_circle_deg
    from wl_xcon.viewport import viewports as viewports_of

    _show(rig, _described(tmp_path, description=_popout_description(tmp_path, STEREOSCOPE)))
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "set_size")
    drawn = _scaled(page)

    vps = viewports_of(RIG, STEREOSCOPE)
    v = STEREOSCOPE.vergence_half_deg
    assert v > 1.0
    assert [eye["eye"] for eye in drawn["eyes"]] == ["left", "right"]
    left, right = drawn["eyes"]
    assert left["panel"]["x"] + left["panel"]["w"] == pytest.approx(right["panel"]["x"], abs=1e-6)
    for eye, vp, shift in zip(drawn["eyes"], vps, (v, -v)):
        assert eye["panel"]["w"] / eye["s"] == pytest.approx(vp.width_px * vp.pitch_cm[0], abs=1e-6)
        assert eye["masks"] == ["field"], eye["eye"]
        discs = [one for one in eye["items"] if one["what"] == "disc" and one["force"] is None]
        assert len(discs) == 6  # Crowd's start since the PI's answer of 2026-12-06 (BAS-06)
        for one in discs:
            x, y = on_circle_deg(0.0, 0.0, 8.0, 360.0 * one["index"] / 6)
            assert (one["x"], one["y"]) == pytest.approx((x + shift, y), abs=1e-9), eye["eye"]
            assert _same_points(eye, one["loops"][0], _circle(vp, one["x"], one["y"], one["r"]))
        (fix_window,) = [one for one in eye["items"] if one["what"] == "window"]
        assert (fix_window["x"], fix_window["y"]) == pytest.approx((0.0 + shift, 0.0), abs=1e-9)
        (named,) = [one for one in drawn["texts"] if one["eye"] == eye["eye"]]
        assert named["words"] == f"{eye['eye']} eye"
        assert eye["panel"]["x"] <= named["x"] and named["x"] + named["w"] <= eye["panel"]["x"] + eye["panel"]["w"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []


def test_the_stereoscope_reads_its_vergence_from_the_screen(rig, tmp_path):
    """The whole-build review's M3: the vergence offset is a rig number the screen carries
    (`screen.vergence_half_deg`, as it carries the viewports), never read from the estimate's
    relations, so a first stimulus with per-eye positions (whose relation carries no vergence), or
    no relations at all, leaves every other stimulus in each eye where that eye sees it."""
    description = _popout_description(tmp_path, STEREOSCOPE)
    v = STEREOSCOPE.vergence_half_deg
    assert description["screen"]["vergence_half_deg"] == pytest.approx(v)
    description["estimate"]["relations"] = [
        {"code": "stimulus-off-screen", "subject": "elsewhere", "kind": "field", "eye": eye,
         "signs": [], "at": None, "at_left": [0.0, 0.0], "at_right": [0.0, 0.0],
         "disparity": None, "shift_deg": 0.0, "radius": None, "structures": []}
        for eye in ("left", "right")]
    _show(rig, _described(tmp_path, description=description))
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "set_size")
    drawn = _scaled(page)

    for eye, shift in zip(drawn["eyes"], (v, -v)):
        (fix_window,) = [one for one in eye["items"] if one["what"] == "window"]
        assert (fix_window["x"], fix_window["y"]) == pytest.approx((0.0 + shift, 0.0), abs=1e-9), eye["eye"]


def test_a_one_eyed_window_is_drawn_where_that_eye_is_scored(rig, tmp_path):
    """The whole-build review's M2: the rig scores a window seen by one eye in that eye's own
    degrees, the vergence offset away, against the window's center (`gaze.py`), so the window is
    drawn there -- x plus v in the left eye's half -- and not about that eye's image of a stimulus
    with disparity d (x - d/2 + v); the other eye's half has no such window."""
    description = _popout_description(tmp_path, STEREOSCOPE)
    v = STEREOSCOPE.vergence_half_deg
    (fix,) = [one for one in description["screen"]["windows"] if one.get("name") == "fix"]
    fix["eye"] = "left"
    for stimulus in description["screen"]["stimuli"]:
        if stimulus["name"] == fix["on"]:
            stimulus["disparity"] = 0.4
    _show(rig, _described(tmp_path, description=description))
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "fix_window")
    drawn = _scaled(page)

    left, right = drawn["eyes"]
    (window,) = [one for one in left["items"] if one["what"] == "window"]
    assert (window["x"], window["y"]) == pytest.approx((0.0 + v, 0.0), abs=1e-9)
    assert [one for one in right["items"] if one["what"] == "window"] == []


def test_the_fixation_close_up_shows_both_looks_with_a_1_degree_bar(rig, tmp_path):
    """§5.2, item 4: the fixation point's two looks side by side -- its hold look, a disc, and its
    look at the go, a ring -- each magnified at true angle: its outline `demoscreen._circle`'s at
    its own place (a ring's outer and inner circles) at one magnification, on the screen's
    background, with a scale bar the length 1 degree of true angle is at the look's place
    (`cm_of` of half a degree either side), labeled; each titled by its setting; the opened look
    lit; each filled with the swatch `wlx serve` answers for it (`GET /look-preview`), and the key
    says the colors are approximate."""
    from wl_xcon import web
    from wl_xcon.demoscreen import _circle, cm_of
    from wl_xcon.geometry import on_circle_deg
    from wl_xcon.serve import look_preview
    from wl_xcon.viewport import viewports as viewports_of

    _show(rig, _described(tmp_path, rows=_started_looks()))
    page = rig.browser_page()
    _task_tab(page)
    _open_drawn(page, "fix_size")
    _until(page, "(() => { const look = document.querySelector('#params .drawings figure[data-kind=\"fixation\"] "
                 "g.fx[data-look=\"fix_look\"] path.fx-look'); return !!look && look.hasAttribute('data-srgb'); })()")
    drawn = _scaled(page, "fixation")

    vp = viewports_of(RIG, DIRECT)[0]
    hold, act = drawn["looks"]
    assert (hold["look"], hold["shape"], act["look"], act["shape"]) == ("fix_look", "disc", "fix_act_look", "ring")
    assert hold["ground"]["x"] + hold["ground"]["w"] < act["ground"]["x"], "side by side"
    assert hold["m"] == act["m"] and hold["m"] > 0
    degree = cm_of(vp, *on_circle_deg(0.0, 0.0, 0.5, 0.0))[0] - cm_of(vp, *on_circle_deg(0.0, 0.0, 0.5, 180.0))[0]
    for look, circles in ((hold, [0.15]), (act, [0.15, 0.075])):
        x1, _, x2, _ = look["bar"]
        assert (x2 - x1) / look["m"] == pytest.approx(degree, abs=1e-9)
        assert len(look["outline"]) == len(circles)
        for loop, radius in zip(look["outline"], circles):
            got = [((px - look["cx"]) / look["m"], (look["cy"] - py) / look["m"]) for px, py in loop]
            want = _circle(vp, 0.0, 0.0, radius)
            assert len(got) == len(want) and all(abs(a - b) <= 1e-9 for p, q in zip(got, want)
                                                 for a, b in zip(p, q)), (look["look"], radius)
    assert "fx-open" in hold["cls"] and hold["stroke"] == drawn["accent"] and "fx-open" not in act["cls"]
    assert [one["words"] for one in drawn["texts"] if one["bar"]] == [web.DRAWING_WORDS["fixation"]["degree"]] * 2
    assert [one["words"] for one in drawn["texts"] if one["title"]] == ["Fixation point shape", "Fixation shape at go"]
    snapshot = rig.hub.snapshot(on_box=False, stale_after_s=5.0)[0]
    _, answer = look_preview(snapshot, {"set": ["isohue"], "color": ["blue"], "saturation": ["0"],
                                        "luminance": ["40"]})
    assert hold["srgb"] == answer["srgb"]
    assert web.COLOR_APPROXIMATE in drawn["keys"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []


def test_a_saturation_draft_asks_once_and_says_approximate(rig, tmp_path):
    """The plan's Call 12: a look's color at a saturation is asked of `wlx serve`
    (`GET /look-preview`), which writes nothing: once typing has stopped for `ASK_QUIET_MS`, one ask
    in flight, each answer kept by its query. Opened, the close-up asks once for the two looks'
    one color; a draft typed "5" then "50" within a quiet interval asks once more, for 50%, never
    for 5%; the hold look is filled with that answer's swatch; drawing it again asks nothing; the
    key says the colors are approximate; and nothing is sent."""
    from wl_xcon import web
    from wl_xcon.serve import look_preview

    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    asked = []
    page.on("request", lambda request: asked.append(request.url) if "/look-preview" in request.url else None)
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "fix_saturation")
    filled = ("(srgb) => { const look = document.querySelector('#params .drawings figure[data-kind=\"fixation\"] "
              "g.fx[data-look=\"fix_look\"] path.fx-look'); return !!look && look.getAttribute('data-srgb') === srgb; }")
    snapshot = rig.hub.snapshot(on_box=False, stale_after_s=5.0)[0]
    query = {"set": ["isohue"], "color": ["blue"], "luminance": ["40"]}
    at_zero = look_preview(snapshot, {**query, "saturation": ["0"]})[1]["srgb"]
    at_half = look_preview(snapshot, {**query, "saturation": ["0.5"]})[1]["srgb"]
    assert at_zero != at_half
    page.wait_for_function(filled, arg=at_zero, timeout=WAIT_S * 1000)
    assert len(asked) == 1 and "saturation=0&" in asked[0], asked

    page.evaluate("""() => new Promise((done) => {
        const input = document.querySelector('#params .box[data-card="fix_saturation"] input[data-param="fix_saturation"]');
        input.focus();
        input.value = '5';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        requestAnimationFrame(() => requestAnimationFrame(() => {
          input.value = '50';
          input.dispatchEvent(new Event('input', { bubbles: true }));
          done(true);
        }));
    })""")
    page.wait_for_function(filled, arg=at_half, timeout=WAIT_S * 1000)
    page.wait_for_timeout(900)
    _frames_pass(page, 4)
    later = asked[1:]
    assert len(later) == 1 and "saturation=0.5&" in later[0], asked
    assert not any("saturation=0.05&" in url for url in asked)
    drawn = _scaled(page, "fixation")
    assert web.COLOR_APPROXIMATE in drawn["keys"]
    assert any(key.startswith("in force") for key in drawn["keys"]), drawn["keys"]
    page.set_viewport_size({"width": 1280, "height": 800})
    page.wait_for_timeout(900)
    assert len(asked) == 2, "an answer is kept by its query"
    assert rig.dispatch.seen == [], "typing sends nothing"


# --- Kinds 5 and 6: the color pairings and the brightness pair (the setting drawings plan's Task 10) -

#: **A colored figure as the tests read it** (`[root, kind]`): the pairings' tiles (`g.pr-tile`,
#: each with its pairing's number, its hues, whether the draft keeps, adds or takes it off, its
#: frame's class, its discs, its caption and the strike through it), the brightness pair's discs
#: (`g.br-one`), every text, the key's items and the caption.
_COLORED = """([root, kind]) => {
  const figure = document.querySelector(root + ' > .editing > .drawings > figure.drawing[data-kind="' + kind + '"]');
  if (!figure) { return null; }
  const svg = figure.querySelector(':scope > svg');
  const box = (node) => { const r = node.getBoundingClientRect(); return { x0: r.left, x1: r.right, y0: r.top, y1: r.bottom }; };
  const disc = (node) => ({ role: node.getAttribute('data-role'), srgb: node.getAttribute('data-srgb'),
    clipped: node.getAttribute('data-clipped') === '1', cd: node.getAttribute('data-cd-m2'),
    cls: node.getAttribute('class') });
  return {
    tiles: Array.from(svg.querySelectorAll('g.pr-tile')).map((g) => {
      const frame = g.querySelector('.pr-frame');
      const caption = g.querySelector('text.pr-cap');
      const strike = g.querySelector('line.pr-strike');
      return { bit: Number(g.getAttribute('data-pairing')), odd: g.getAttribute('data-odd'),
        among: g.getAttribute('data-among'), state: g.getAttribute('data-state'),
        frame: frame ? frame.getAttribute('class') : null,
        discs: Array.from(g.querySelectorAll('circle.pr-disc')).map(disc),
        caption: caption ? caption.textContent : null, captionBox: caption ? box(caption) : null,
        captionCls: caption ? caption.getAttribute('class') : null, named: g.getAttribute('data-named'),
        said: Array.from(g.querySelectorAll('text.pr-cap')).map((one) => one.textContent).join(' '),
        strike: strike ? box(strike) : null };
    }),
    pair: Array.from(svg.querySelectorAll('g.br-one')).map((g) => ({
      role: g.getAttribute('data-role'), hue: g.getAttribute('data-hue'),
      disc: disc(g.querySelector('circle.pr-disc')),
      says: Array.from(g.querySelectorAll('text')).map((one) => one.textContent) })),
    texts: Array.from(svg.querySelectorAll('text')).map((one) => one.textContent),
    keys: Array.from(figure.querySelectorAll('figcaption .key .ki')).map((one) => one.textContent),
    caption: figure.querySelector('figcaption').textContent,
  };
}"""


def _colored(page, kind: str, root: str = "#params") -> dict:
    return page.evaluate(_COLORED, [root, kind])


def _pool_hex(hue: str, luminance: float, fraction: float) -> str:
    """**A pool light's swatch as Python makes it**: the pop-out's color set as the sRGB standard
    shows it at its own luminance (`realized`), scaled by `luminance` over the set's and by
    `fraction`, as `photometry.srgb_hex` encodes it."""
    from wl_xcon.cli import _load_task
    from wl_xcon.declarations import color_set_lights
    from wl_xcon.photometry import realized, srgb_hex
    from _demo import POPOUT, xtasks_or_skip

    colorset = color_set_lights(_load_task(xtasks_or_skip() / POPOUT))[0].colorset
    scale = luminance / colorset.luminance_cd_m2 * fraction
    return srgb_hex(tuple(scale * value for value in realized(colorset, SRGB).xyz[hue]))


def test_pairings_draw_one_array_per_ticked_pairing_named(rig, tmp_path):
    """§5.2, item 5: one small array per pairing ticked, in the pool's order, each captioned
    "<odd> among <distractor>": the run's pool (66, blue among red and red among blue) draws two,
    each of `set_size` discs, one the odd one at the color brightness and the rest at the
    distractors' share of it, each swatch `photometry.srgb_hex`'s; a set size drafted in its own
    box redraws every array at its count; and nothing is sent."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "pairings")

    drawn = _colored(page, "pairings")

    assert [(tile["bit"], tile["caption"]) for tile in drawn["tiles"]] == [
        (2, "blue among red"), (64, "red among blue")]
    for tile in drawn["tiles"]:
        assert tile["state"] == "kept" and tile["frame"] is None
        roles = [disc["role"] for disc in tile["discs"]]
        assert len(roles) == 6 and roles.count("odd") == 1, roles  # Crowd's 6 (the PI, 2026-12-06)
        for disc in tile["discs"]:
            hue, fraction = (tile["odd"], 1.0) if disc["role"] == "odd" else (tile["among"], 0.1)
            assert disc["srgb"] == _pool_hex(hue, 15.0, fraction), (tile["caption"], disc)
            assert not disc["clipped"]
    assert drawn["caption"].lower().startswith(web.DRAWING_WORDS["captions"]["pairings"])

    _type_drafts(page, {"set_size": "8"})
    _open_drawn(page, "distractor_fraction")
    _open_drawn(page, "pairings")
    assert [len(tile["discs"]) for tile in _colored(page, "pairings")["tiles"]] == [8, 8]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == [], "drawing sends nothing"


def test_added_pairings_are_framed_and_removed_struck_through(rig, tmp_path):
    """§5.2, item 5: a pairing the draft ticks is drawn framed, teal and dashed as a draft is; one
    it takes off is drawn in its place, its frame the quiet in-force outline and its caption struck
    through; the one kept is drawn plain; the key says which is which, and the caption says the
    edit is not sent."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "pairings")
    before = _pane_state(page)["drawn"]
    page.click('#params .box[data-card="pairings"] input.tick[data-bit="1"]')
    _until_drawn(page, "pairings", before)
    before = _pane_state(page)["drawn"]
    page.click('#params .box[data-card="pairings"] input.tick[data-bit="2"]')
    _until_drawn(page, "pairings", before)

    drawn = _colored(page, "pairings")

    states = {tile["bit"]: (tile["caption"], tile["state"]) for tile in drawn["tiles"]}
    assert states == {1: ("blue among purple", "added"), 2: ("blue among red", "removed"),
                      64: ("red among blue", "kept")}
    framed = {tile["bit"]: tile["frame"] for tile in drawn["tiles"]}
    assert "draft" in framed[1].split() and "force" in framed[2].split() and framed[64] is None
    for tile in drawn["tiles"]:
        if tile["bit"] == 2:
            strike, words = tile["strike"], tile["captionBox"]
            assert strike is not None
            assert strike["x0"] <= words["x0"] + 0.5 and strike["x1"] >= words["x1"] - 0.5
            assert words["y0"] < strike["y0"] <= strike["y1"] < words["y1"]
        else:
            assert tile["strike"] is None, tile
    words = web.DRAWING_WORDS["pairings"]
    assert words["added"] in drawn["keys"] and words["removed"] in drawn["keys"]
    assert web.DRAWING_WORDS["not_sent"] in drawn["caption"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == [], "ticking sends nothing"


def _hues_in_force(tmp_path, **hues):
    """The pop-out's own rows with its description, each color setting of `hues` holding that hue
    of its set in force (`ParamRow.color`'s `set` and `hue`, as a run's frame says the trial's)."""
    made = _described(tmp_path)
    return dataclasses.replace(made, params=tuple(
        dataclasses.replace(row, color={**row.color, "set": "isohue", "hue": hues[row.name]})
        if row.name in hues else row for row in made.params))


def test_opening_a_color_singles_out_the_pairings_it_names(rig, tmp_path):
    """§5.3's "the pairing named" for `odd_color` and `distractor_color`: opening the odd disc's
    color lights, teal, the odd disc of each array whose odd disc is its hue, and opening the
    distractors' color the distractors of each array whose distractors are its hue, the caption of
    each array named teal and the key saying which; every other array stays as it was. A hue
    drafted on the card plays instead of the pool's on every array (the drawings' try-out revision,
    Ruling 8, which changed this part): each is drawn as it would play, its target red and ringed
    dashed as a draft is, and the array the draft leaves red among red says it has no target, its
    target disc in the quiet in-force outline; the key says the hue in force. Nothing is sent."""
    _show(rig, _hues_in_force(tmp_path, odd_color="blue", distractor_color="blue"))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)

    def lit(tile, role, cls):
        return [cls in disc["cls"].split() for disc in tile["discs"] if disc["role"] == role]

    for name, role, other, bit, quiet in (("odd_color", "odd", "among", 2, 64),
                                          ("distractor_color", "among", "odd", 64, 2)):
        _open_drawn(page, name)
        tiles = {tile["bit"]: tile for tile in _colored(page, "pairings")["tiles"]}
        named, rest = tiles[bit], tiles[quiet]
        assert named["named"] == "now" and all(lit(named, role, "pr-lit")), (name, named)
        assert not any(lit(named, role, "pr-dash")) and not any(lit(named, other, "pr-lit")), named
        assert "pr-named" in named["captionCls"].split(), named
        assert rest["named"] is None and not any("pr-lit" in disc["cls"] for disc in rest["discs"]), rest
        assert "pr-named" not in rest["captionCls"].split(), rest
        keys = _colored(page, "pairings")["keys"]
        assert any(key.endswith(" blue") for key in keys), keys
        assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []

    _open_drawn(page, "odd_color")
    before = _pane_state(page)["drawn"]
    page.click('#params .box[data-card="odd_color"] .hues:not([hidden]) .hue[data-color="red"]')
    _until_drawn(page, "odd_color", before)
    _frames_pass(page)
    drawn = _colored(page, "pairings")
    tiles = {tile["bit"]: tile for tile in drawn["tiles"]}
    assert tiles[64]["named"] == "now" and all(lit(tiles[64], "odd", "pr-dash")), tiles[64]
    assert tiles[64]["said"] == "red among blue", tiles[64]
    assert (tiles[2]["odd"], tiles[2]["among"]) == ("red", "red"), tiles[2]
    # One color at the starts' two brightnesses, 100% against 10%: told by brightness only.
    assert tiles[2]["said"] == web.DRAWING_WORDS["pairings"]["one_color"], tiles[2]
    assert all(lit(tiles[2], "odd", "pr-was")) and not any(lit(tiles[2], "odd", "pr-lit")), tiles[2]
    assert "in force: blue" in drawn["keys"], drawn["keys"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == [], "drawing sends nothing"


def _popout_played(tmp_path, commands=None, stop: int = 4):
    """**The pop-out's own rows from a run past its first trial** (the drawings' try-out revision's
    Task 7: the PI picked a color on a run's page, not on a hand-made frame): its session on the
    simulators, as `test_popout_search._opened` opens one, the pool at 66 (blue among red, red among
    blue), `commands` a person's, queued at the drains they key, stopped at drain `stop`; the frame
    its rows (`Session.parameters`) and groups make, with the pop-out's description. **The pool
    gives each trial its colors**: `odd_color`'s and `distractor_color`'s source is `"pool"` and
    their cards hold no hue (`ParamRow.color`'s `hue` `None`), unless a person holds one."""
    from wl_xcon.actor import Box
    from wl_xcon.dio import Simulated as Card
    from wl_xcon.link import GroupRow, ParamRow, Simulated, Stop
    from wl_xcon.taskd import Session
    from wl_xcon.welfare import Simulated as Pump

    class Played(Simulated):
        def __init__(self) -> None:
            super().__init__()
            self.drains = 0

        def drain(self) -> list:
            self.drains += 1
            for command in (commands or {}).get(self.drains, ()):
                self.queue(command)
            if self.drains == stop:
                self.queue(Stop(by=Box("Jake Westerberg")))
            return super().drain()

    spec = _popout_session(tmp_path).spec
    session = Session(spec, card=Card(), pump=Pump(), link=Played())
    session.wall_clock = lambda: 1_700_000_000.0 + session.now()
    session.left_cage(at=session.wall_now())
    session.head_fixed(at=session.wall_now())
    session.run()
    lines = (session.directory / "trials.jsonl").read_text().splitlines()
    assert len(lines) >= 2, "the run is past its first trial"
    return frame(params=tuple(ParamRow.of(*row) for row in session.parameters),
                 groups=tuple(GroupRow(*group) for group in session.groups),
                 drawings=_popout_description(tmp_path), task="tasks/popout_search.py")


def _pick_hue(page, name: str, hue: str) -> None:
    """A hue picked on `name`'s card, not applied, and the pane drawn again for it."""
    before = _pane_state(page)["drawn"]
    page.click(f'#params .box[data-card="{name}"] .hues:not([hidden]) .hue[data-color="{hue}"]')
    _until_drawn(page, name, before)
    _frames_pass(page)


def _tiles(page) -> dict:
    return {tile["bit"]: tile for tile in _colored(page, "pairings")["tiles"]}


def _role_discs(tile, role: str) -> list:
    return [disc for disc in tile["discs"] if disc["role"] == role]


def test_choosing_a_color_redraws_the_pairings(rig, tmp_path):
    """**The PI's try-out** (2026-11-27, "choosing disc color doesnt seem to update the
    visualization"), on a run's own rows: a hue picked on the target's color card, not applied, is
    drawn as it would play once applied -- a person's color plays instead of the pool's on every
    trial (`Session.run`'s pairing step) -- so every pooled array is drawn with that role's discs in
    that hue (`swatchAt`), ringed teal and dashed as a draft is, captioned "<target> among
    <distractor>" as it would play, and an array whose two colors the pick makes one says it has no
    target, its target disc in the in-force outline. Green is in no ticked pairing; red is in one.
    The same for the distractors' color. Nothing is sent."""
    made = _popout_played(tmp_path)
    rows = {row.name: row for row in made.params}
    assert rows["odd_color"].source == "pool" and rows["odd_color"].color["hue"] is None
    assert rows["pairings"].value == 66
    _show(rig, made)
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    words = web.DRAWING_WORDS["pairings"]
    fractions = {"odd": 1.0, "among": 0.1}

    def plays(tile, odd, among, role):
        assert (tile["odd"], tile["among"]) == (odd, among), tile
        assert tile["said"] == f"{odd} among {among}", tile
        assert tile["named"] == "now" and "pr-named" in tile["captionCls"].split(), tile
        for disc in tile["discs"]:
            hue = odd if disc["role"] == "odd" else among
            assert disc["srgb"] == _pool_hex(hue, 15.0, fractions[disc["role"]]), (tile["said"], disc)
            ringed = disc["role"] == role
            assert ("pr-lit" in disc["cls"].split()) is ringed, (tile["said"], disc)
            assert ("pr-dash" in disc["cls"].split()) is ringed, (tile["said"], disc)

    def none_plays(tile, hue, role):
        assert (tile["odd"], tile["among"]) == (hue, hue), tile
        # One color at 100% against 10%: the target told by its brightness only (M2).
        assert tile["said"] == words["one_color"], tile
        (odd,) = _role_discs(tile, "odd")
        assert "pr-was" in odd["cls"].split() and "pr-lit" not in odd["cls"].split(), odd
        for disc in tile["discs"]:
            assert disc["srgb"] == _pool_hex(hue, 15.0, fractions[disc["role"]]), disc
        for disc in _role_discs(tile, "among"):
            assert ("pr-lit" in disc["cls"].split()) is (role == "among"), disc

    for name, role in (("odd_color", "odd"), ("distractor_color", "among")):
        if role == "among":
            # The target's draft left behind: a page loaded afresh, still signed in.
            page.reload()
            page.wait_for_selector(SIGNED_IN, timeout=WAIT_S * 1000)
            _task_tab(page)
        _open_drawn(page, name)
        rest = _tiles(page)
        assert [(t["bit"], t["said"]) for t in rest.values()] == [
            (2, "blue among red"), (64, "red among blue")]

        _pick_hue(page, name, "green")
        tiles = _tiles(page)
        if role == "odd":
            plays(tiles[2], "green", "red", role)
            plays(tiles[64], "green", "blue", role)
        else:
            plays(tiles[2], "blue", "green", role)
            plays(tiles[64], "red", "green", role)
        assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []

        _pick_hue(page, name, "red")
        tiles = _tiles(page)
        if role == "odd":
            none_plays(tiles[2], "red", role)
            plays(tiles[64], "red", "blue", role)
        else:
            plays(tiles[2], "blue", "red", role)
            none_plays(tiles[64], "red", role)
        assert words["one_color"] in " ".join(_colored(page, "pairings")["texts"])
        assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
        # The widest caption, on a phone's width: nothing overlaps, nothing leaves.
        page.set_viewport_size({"width": 390, "height": 844})
        _frames_pass(page, 4)
        assert words["one_color"] in [tile["said"] for tile in _tiles(page).values()]
        assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
        page.set_viewport_size({"width": 1280, "height": 800})
        _frames_pass(page, 4)
    assert rig.dispatch.seen == [], "choosing a color sends nothing"


def test_a_held_color_draws_the_pairings_as_they_play(rig, tmp_path):
    """**A color a person holds plays on every trial** (the drawings' try-out revision, Ruling 8;
    `Session.run`'s pairing step, "a look a person holds, whose value plays instead"): green applied
    on the target's card, in a run, is in force on its row (`source` `"person"`, `held`), and at
    rest, with no draft, every pooled array is drawn green among its own distractors -- green is in
    no ticked pairing -- its target ringed teal, solid, and the key saying the hue in force is held
    by a person; opened on the pairings' own card, the arrays are drawn as they play, unringed. A
    hue drafted over it (red) is drawn as it would play, dashed, the key keeping the held hue. Nothing
    is sent."""
    from wl_xcon.actor import Box
    from wl_xcon.link import SetColor

    made = _popout_played(tmp_path, commands={2: [SetColor(
        name="odd_color", colorset="isohue", color="green", by=Box("Jake Westerberg"))]}, stop=6)
    row = {row.name: row for row in made.params}["odd_color"]
    assert (row.source, row.color["hue"]) == ("person", "green")
    _show(rig, made)
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    words = web.DRAWING_WORDS["pairings"]
    held = f"in force: green, {words['held']}"

    _open_drawn(page, "odd_color")
    drawn = _colored(page, "pairings")
    tiles = {tile["bit"]: tile for tile in drawn["tiles"]}
    assert [(bit, tile["said"]) for bit, tile in tiles.items()] == [
        (2, "green among red"), (64, "green among blue")]
    for tile in tiles.values():
        assert tile["named"] == "now", tile
        (odd,) = _role_discs(tile, "odd")
        assert "pr-lit" in odd["cls"].split() and "pr-dash" not in odd["cls"].split(), odd
        assert odd["srgb"] == _pool_hex("green", 15.0, 1.0), odd
        assert not any("pr-lit" in disc["cls"].split() for disc in _role_discs(tile, "among")), tile
    assert held in drawn["keys"], drawn["keys"]
    assert web.DRAWING_WORDS["not_sent"] not in drawn["caption"], "nothing is drafted"
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []

    _open_drawn(page, "pairings")
    tiles = _tiles(page)
    assert [tile["said"] for tile in tiles.values()] == ["green among red", "green among blue"]
    assert not any("pr-lit" in disc["cls"].split() for tile in tiles.values()
                   for disc in tile["discs"]), tiles

    # **The brightness pair and the staircase's levels draw the hue that plays too** (the
    # whole-build review's M1): the held green target beside the first pairing's red distractors,
    # never the pool's blue.
    _open_drawn(page, "target_fraction")
    pair = {one["role"]: one for one in _colored(page, "brightness")["pair"]}
    assert (pair["odd"]["hue"], pair["among"]["hue"]) == ("green", "red"), pair
    assert pair["odd"]["disc"]["srgb"] == _pool_hex("green", 15.0, 1.0), pair
    assert web.DRAWING_WORDS["not_sent"] not in _colored(page, "brightness")["caption"]
    _training_tab(page)
    _open_drawn(page, "fade_in_floor", "#training-params")
    levels = _planned(page, "staircase-levels", "#training-params")["tiles"]
    assert levels, "no levels drawn"
    for tile in levels:
        roles = {disc["role"]: disc["srgb"] for disc in tile["discs"]}
        assert roles["odd"] == _pool_hex("green", 15.0, 1.0), tile
        assert roles["among"] == _pool_hex("red", 15.0, tile["level"]), tile
    _task_tab(page)

    _open_drawn(page, "odd_color")
    _pick_hue(page, "odd_color", "red")
    drawn = _colored(page, "pairings")
    tiles = {tile["bit"]: tile for tile in drawn["tiles"]}
    # Red among red at 100% against 10%: one color, the target told by brightness only (M2).
    assert tiles[2]["said"] == words["one_color"] and tiles[64]["said"] == "red among blue"
    (odd,) = _role_discs(tiles[64], "odd")
    assert "pr-dash" in odd["cls"].split(), odd
    assert held in drawn["keys"], drawn["keys"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    # The drafted red is the pair's too.
    _open_drawn(page, "target_fraction")
    pair = {one["role"]: one for one in _colored(page, "brightness")["pair"]}
    assert pair["odd"]["hue"] == "red", pair
    assert web.DRAWING_WORDS["not_sent"] in _colored(page, "brightness")["caption"]

    # **One color and one brightness leave no target** (M2): the distractors drafted at 100%.
    _open_drawn(page, "distractor_fraction")
    before = _pane_state(page)["drawn"]
    page.fill('#params .box[data-card="distractor_fraction"] input[data-param="distractor_fraction"]',
              "100")
    _until_drawn(page, "distractor_fraction", before)
    tiles = _tiles(page)
    assert tiles[2]["said"] == words["no_target"] and tiles[64]["said"] == "red among blue", tiles
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == [], "drawing sends nothing"


def test_every_colored_drawing_says_approximate(rig, tmp_path):
    """The design's Q4 ("drawn in color, marked approximate"): every drawing in color -- the
    pairings, the brightness pair and the fixation close-up -- says `COLOR_APPROXIMATE` in its key,
    for every setting that draws one."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _task_tab(page)
    description = _popout_description(tmp_path)
    colored = {"pairings", "brightness", "fixation"}
    names = [name for name, kinds in description["drawings"].items() if colored & set(kinds)]
    lines = page.evaluate("() => Array.from(document.querySelectorAll('#params > .summary .line[data-open]'))"
                          ".map((one) => one.getAttribute('data-open'))")
    seen = set()
    for name in [name for name in lines if name in names]:
        _open_drawn(page, name)
        for kind in [kind for kind in _pane_state(page)["kinds"] if kind in colored]:
            assert web.COLOR_APPROXIMATE in _colored(page, kind)["keys"], (name, kind)
            seen.add(kind)
    assert seen == colored


def test_a_clipped_swatch_is_flagged(rig, tmp_path):
    """§5.2, item 5: "exact up to a flagged gamut clip". At the run's 15 cd/m2 no swatch is
    clipped and the key says nothing of it; at 80 (the color brightness's highest) the odd discs
    leave what an sRGB screen shows, each such disc is marked, its swatch is `srgb_hex`'s clipped
    one, and both colored drawings' keys say the set is clipped at 80 cd/m2."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "color_luminance")
    clipped = web.DRAWING_WORDS["pairings"]["clipped"]
    for kind in ("brightness", "pairings"):
        assert not any(clipped in key for key in _colored(page, kind)["keys"]), kind

    before = _pane_state(page)["drawn"]
    page.fill('#params .box[data-card="color_luminance"] input[data-param="color_luminance"]', "80")
    _until_drawn(page, "color_luminance", before)

    for kind in ("brightness", "pairings"):
        drawn = _colored(page, kind)
        flagged = [key for key in drawn["keys"] if clipped in key]
        assert len(flagged) == 1 and "80" in flagged[0], (kind, drawn["keys"])
    tiles = _colored(page, "pairings")["tiles"]
    odd = [(tile["odd"], disc) for tile in tiles for disc in tile["discs"] if disc["role"] == "odd"]
    assert odd and all(disc["clipped"] for _, disc in odd)
    assert all(disc["srgb"] == _pool_hex(hue, 80.0, 1.0) for hue, disc in odd)
    pair = {one["role"]: one["disc"] for one in _colored(page, "brightness")["pair"]}
    assert pair["odd"]["clipped"] and pair["odd"]["srgb"] == _pool_hex("blue", 80.0, 1.0)
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == []


def test_the_brightness_pair_says_each_cd_m2(rig, tmp_path):
    """§5.2, item 6: the odd disc and a distractor of the first pairing ticked (blue among red), at
    the draft's levels, each saying its cd/m2 as its box writes numbers (`web._figure` of the color
    brightness's row): 15 and 1.5 in force; with the distractors' share drafted at 50%, 7.5, the
    distractor's swatch redrawn at it."""
    made = _described(tmp_path)
    row = next(one for one in made.params if one.name == "color_luminance")
    _show(rig, made)
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "color_luminance")

    def pair():
        return {one["role"]: one for one in _colored(page, "brightness")["pair"]}

    unit = " " + row.unit
    shown = pair()
    assert sorted(shown) == ["among", "odd"], shown
    assert (shown["odd"]["hue"], shown["among"]["hue"]) == ("blue", "red")
    assert web._figure(row, 15.0) + unit in shown["odd"]["says"]
    assert web._figure(row, 15.0 * 0.1) + unit in shown["among"]["says"]
    assert shown["odd"]["disc"]["srgb"] == _pool_hex("blue", 15.0, 1.0)
    assert shown["among"]["disc"]["srgb"] == _pool_hex("red", 15.0, 0.1)

    _open_drawn(page, "distractor_fraction")
    before = _pane_state(page)["drawn"]
    page.fill('#params .box[data-card="distractor_fraction"] input[data-param="distractor_fraction"]', "50")
    _until_drawn(page, "distractor_fraction", before)
    shown = pair()
    assert web._figure(row, 15.0) + unit in shown["odd"]["says"]
    assert web._figure(row, 15.0 * 0.5) + unit in shown["among"]["says"]
    assert shown["among"]["disc"]["srgb"] == _pool_hex("red", 15.0, 0.5)
    assert web.DRAWING_WORDS["not_sent"] in _colored(page, "brightness")["caption"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == []



def test_the_brightness_pair_puts_the_target_at_its_percent(rig, tmp_path):
    """The drawings' try-out revision (its plan's Task 4; the spec's Goal 3, "Base plus two
    percents"): **"Target brightness" twins "Distractor brightness"**. At 60%, drafted, the
    brightness pair's target is `figure(0.6 x 15)` cd/m2 and "60% of the color brightness", its
    swatch `photometry.srgb_hex`'s at that level, the distractor still 1.5 and "10% of the color
    brightness"; every pairing's target is redrawn at the same level, the targets lit; the in-force
    levels in the key; nothing sent."""
    made = _described(tmp_path)
    row = _row_of(made, "color_luminance")
    _show(rig, made)
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "target_fraction")
    of_full = web.DRAWING_WORDS["pairings"].get("of_full")
    assert of_full == "of the color brightness"

    def pair():
        return {one["role"]: one for one in _colored(page, "brightness")["pair"]}

    unit = " " + row.unit
    shown = pair()
    assert web._figure(row, 15.0) + unit in shown["odd"]["says"] and f"100% {of_full}" in shown["odd"]["says"]
    assert f"10% {of_full}" in shown["among"]["says"]
    before = _pane_state(page)["drawn"]
    page.fill('#params .box[data-card="target_fraction"] input[data-param="target_fraction"]', "60")
    _until_drawn(page, "target_fraction", before)
    shown = pair()
    assert web._figure(row, 0.6 * 15.0) + unit in shown["odd"]["says"], shown["odd"]["says"]
    assert f"60% {of_full}" in shown["odd"]["says"]
    assert float(shown["odd"]["disc"]["cd"]) == pytest.approx(0.6 * 15.0, abs=1e-12)
    assert shown["odd"]["disc"]["srgb"] == _pool_hex("blue", 15.0, 0.6)
    assert "pr-lit" in shown["odd"]["disc"]["cls"] and "pr-lit" not in shown["among"]["disc"]["cls"]
    assert web._figure(row, 15.0 * 0.1) + unit in shown["among"]["says"]
    assert shown["among"]["disc"]["srgb"] == _pool_hex("red", 15.0, 0.1)
    keys = _colored(page, "brightness")["keys"]
    assert any(key.startswith(web.DRAWING_WORDS["timeline"]["in_force"]) and web._figure(row, 15.0) in key
               for key in keys), keys
    tiles = _colored(page, "pairings")["tiles"]
    targets = [(tile["odd"], disc) for tile in tiles for disc in tile["discs"] if disc["role"] == "odd"]
    assert targets and all(disc["srgb"] == _pool_hex(hue, 15.0, 0.6) for hue, disc in targets)
    assert all("pr-lit" in disc["cls"] for _, disc in targets)
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == []


#: **Every word a settings tab's panes say**, each line opened in turn (as `_EVERY_PANE_DRAWN`
#: opens them): each pane's figures' texts, captions and keys and its other words, the measuring
#: SVG left out, by the line that drew them.
_EVERY_PANE_SAYS = """async (root) => {
  const said = [];
  const frame = () => new Promise((done) => requestAnimationFrame(done));
  const pane = () => document.querySelector(root + ' > .editing > .drawings');
  for (const line of document.querySelectorAll(root + ' > .summary .line[data-open]')) {
    const name = line.getAttribute('data-open');
    const was = pane();
    const before = was ? Number(was.getAttribute('data-drawn') || 0) : 0;
    line.click();
    for (let waited = 1; waited <= 120; waited += 1) {
      await frame();
      const now = pane();
      if (now && (now.hidden || Number(now.getAttribute('data-drawn') || 0) > before) && waited >= 2) { break; }
    }
    const now = pane();
    if (!now || now.hidden) { continue; }
    Array.from(now.children).filter((child) => !child.matches('svg.measure')).forEach((child) => {
      child.querySelectorAll('text, .cap, .ki, .ns').forEach((one) => said.push([name, one.textContent]));
      if (child.matches('p')) { said.push([name, child.textContent]); }
    });
  }
  return said;
}"""


def test_the_drawings_say_target_not_odd_disc(rig, tmp_path):
    """The drawings' try-out revision (its plan's Task 4; the spec's Goal 1, the PI's "too task
    specific"): **no drawing says "odd"**: every pane of both settings tabs, every line opened in
    turn, at rest and with "Target brightness", "Distractor brightness" and "Target position"
    drafted, its texts, captions and keys holding the word nowhere; and the drawings' own words
    (`web.DRAWING_WORDS`) hold it nowhere either. The event codes the timeline names are the
    allocation's (`wl-preproc`'s frozen codec), not the drawings' words: none of them is said on a
    trial a pane draws."""
    def words_of(value) -> list:
        if isinstance(value, dict):
            return [one for each in value.values() for one in words_of(each)]
        return [value] if isinstance(value, str) else []

    assert [one for one in words_of(web.DRAWING_WORDS) if "odd" in one.lower()] == []
    _show(rig, _described(tmp_path, rows=_RUN_ROWS))
    page = rig.browser_page()
    _sign_in(page)
    seen = 0
    for drafted in (False, True):
        if drafted:
            page.reload()
            page.wait_for_selector("#params .box", state="attached")
            _type_drafts(page, {"target_fraction": "50", "distractor_fraction": "20",
                                "choice:target_place": "chosen", "target_position": "2"})
        for tab, root in _SETTING_TABS:
            page.click(f'label[for="{tab}"]')
            page.wait_for_selector(f"{root} .box", state="attached")
            said = page.evaluate(_EVERY_PANE_SAYS, root)
            seen += len(said)
            assert [(name, words) for name, words in said if "odd" in words.lower()] == [], (drafted, tab)
    assert seen > 200, "the panes said something to read"
    assert rig.dispatch.seen == []

# --- Kinds 7, 8 and 9: the shares, the answers counted, the staircase (the plan's Task 11) ------

#: **A drawing of kinds 7 to 9, as the tests read it**: each cell of the shares' grid and past it,
#: the legend's lines, the answers' rows and their cells, the walk's trials and texts, and the
#: levels' tiles.
_PLANNED = """([root, kind]) => {
  const figure = document.querySelector(root + ' > .editing > .drawings > figure.drawing[data-kind="' + kind + '"]');
  if (!figure) { return null; }
  const svg = figure.querySelector(':scope > svg');
  const all = (selector, from) => Array.from((from || svg).querySelectorAll(selector));
  const at = (node, name) => node.getAttribute(name);
  return {
    caption: figure.querySelector('figcaption').textContent,
    height: Number(at(svg, 'height')),
    grid: all('rect.sh-cell[data-cell]').map((cell) => ({ cell: Number(at(cell, 'data-cell')),
      share: at(cell, 'data-share'), pattern: at(cell, 'data-pattern'), cls: at(cell, 'class') })),
    over: all('rect.sh-over[data-over]').map((cell) => ({ cell: Number(at(cell, 'data-over')),
      share: at(cell, 'data-share') })),
    legend: all('text[data-legend]').map((text) => [at(text, 'data-legend'), text.textContent]),
    past: all('text[data-past]').map((text) => text.textContent).join(' '),
    rows: all('g.an-row').map((g) => ({ move: at(g, 'data-move'), needed: Number(at(g, 'data-needed')),
      window: Number(at(g, 'data-window')), band: at(g, 'data-band'),
      says: all('text[data-says]', g).map((text) => text.textContent).join(' '),
      cells: all('rect[data-cell]', g).map((cell) => at(cell, 'class')),
      bar: all('rect[data-bar]', g).map((cell) => Number(at(cell, 'data-cell'))),
      bands: all('rect.an-band', g).map((band) => at(band, 'class')),
      force: all('rect.force[data-force]', g).map((cell) => Number(at(cell, 'data-force'))) })),
    example: all('text[data-example]').map((text) => text.textContent),
    trials: all('rect[data-trial]').map((cell) => ({ right: at(cell, 'data-right') === '1',
      level: Number(at(cell, 'data-level')), stepped: at(cell, 'data-stepped'), cls: at(cell, 'class') })),
    tiles: all('g.lv-tile[data-level]').map((g) => ({ level: Number(at(g, 'data-level')),
      floor: at(g, 'data-floor') === '1', hardest: at(g, 'data-hardest') === '1',
      value: (g.querySelector('text[data-value]') || {}).textContent,
      valueCls: g.querySelector('text[data-value]') ? at(g.querySelector('text[data-value]'), 'class') : null,
      end: (g.querySelector('text[data-end]') || {}).textContent || null,
      discs: all('circle', g).map((disc) => ({ role: at(disc, 'data-role'), srgb: at(disc, 'data-srgb') })),
      frame: g.querySelector('rect.lv-frame') ? at(g.querySelector('rect.lv-frame'), 'class') : null })),
    more: all('g.lv-tile[data-more]').map((g) => Number(at(g, 'data-more'))),
  };
}"""


def _planned(page, kind: str, root: str = "#params") -> dict:
    return page.evaluate(_PLANNED, [root, kind])


def _training_tab(page) -> None:
    page.click('label[for="t-training"]')
    page.wait_for_selector("#training-params .box", state="attached")


#: The pop-out's special kinds' shares, in the order its description gives them.
_SHARES = ("target_absent_percent", "odd_place_empty_percent", "distractor_alone_percent",
           "odd_one_alone_percent")


def _type_shares(page, values: dict) -> None:
    """Type each share into its field in the special trials' box, the box opened already."""
    for name, value in values.items():
        page.fill(f'#params .box[data-card="Special trials"] input[data-param="{name}"]', value)


def test_shares_fill_a_ten_by_ten_grid_with_normal_search_the_rest(rig, tmp_path):
    """§5.2, item 7: the special trials' shares are a 10 x 10 grid, a cell a percent, each kind's
    cells in the description's order and the rest "normal search" (`NORMAL_REST`), said as the box
    says its remainder (`_rest_said`): all 100 normal in force; with 10% target absent and 5% odd
    place empty drafted, cells 1-10 and 11-15 theirs, 85 normal, nothing past the grid; the share
    focused ringed teal; nothing sent."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "Special trials")

    shown = _planned(page, "shares")
    assert [cell["cell"] for cell in shown["grid"]] == list(range(1, 101))
    assert {cell["share"] for cell in shown["grid"]} == {""}
    assert ["", f"100 {web.NORMAL_REST}"] in shown["legend"]
    assert shown["over"] == [] and shown["past"] == ""

    before = _pane_state(page)["drawn"]
    _type_shares(page, {"target_absent_percent": "10", "odd_place_empty_percent": "5"})
    _until(page, "document.querySelectorAll('#params figure.drawing[data-kind=\"shares\"] "
                 "rect.sh-cell[data-share=\"odd_place_empty_percent\"]').length === 5")
    assert _pane_state(page)["drawn"] > before
    shown = _planned(page, "shares")
    owners = [cell["share"] for cell in shown["grid"]]
    assert owners == ["target_absent_percent"] * 10 + ["odd_place_empty_percent"] * 5 + [""] * 85
    assert len({cell["pattern"] for cell in shown["grid"] if cell["share"]}) == 2
    assert ["", web._rest_said(15)] in shown["legend"] and web._rest_said(15) == f"85 {web.NORMAL_REST}"
    legend = dict(shown["legend"])
    assert legend["target_absent_percent"].endswith(" 10%") and legend["odd_place_empty_percent"].endswith(" 5%")
    focused = [cell for cell in shown["grid"] if "sh-open" in cell["cls"]]
    assert focused and {cell["share"] for cell in focused} == {"odd_place_empty_percent"}
    assert shown["over"] == [] and shown["past"] == ""
    assert web.DRAWING_WORDS["not_sent"] in shown["caption"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == []


def test_shares_past_100_draw_the_overflow(rig, tmp_path):
    """§5.2, item 7, Q5 ("Draw the overflow"), drawn as the rig draws it (the whole-build review's
    I2): every kind at 30% makes 120, and the rig draws each kind in proportion
    (`check.IN_PROPORTION`), so the 100 cells are each kind's `value / total` of them, 25 each
    (largest remainder, summing to 100), none normal; the 20 asked past 100 are neutral outlined
    cells beyond the grid (101 to 120) naming no kind, never lit when a share is opened, keyed
    "asked past 100 by 20: " and what shares past 100 do, word for word; and the cell key says the
    grid shows the proportions. Uneven shares (50, 30, 20, 10: 110) are split by
    their remainders: 46, 27, 18 and 9."""
    from wl_xcon.check import IN_PROPORTION

    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "Special trials")
    _type_shares(page, {name: "30" for name in _SHARES})
    _until(page, "document.querySelectorAll('#params figure.drawing[data-kind=\"shares\"] "
                 "rect.sh-over[data-over]').length === 20")

    shown = _planned(page, "shares")
    owners = [cell["share"] for cell in shown["grid"]]
    assert len(owners) == 100
    assert owners == [_SHARES[0]] * 25 + [_SHARES[1]] * 25 + [_SHARES[2]] * 25 + [_SHARES[3]] * 25
    assert [cell["cell"] for cell in shown["over"]] == list(range(101, 121))
    assert {cell["share"] for cell in shown["over"]} == {""}
    assert not page.query_selector('#params figure.drawing[data-kind="shares"] rect.sh-over.sh-open')
    assert shown["past"] == "asked past 100 by 20: " + IN_PROPORTION
    assert web.DRAWING_WORDS["past_100"] == "asked past 100 by {n}: " + IN_PROPORTION
    assert web.DRAWING_WORDS["plan"]["cell_over"] in shown["caption"]
    assert ["", f"none {web.NORMAL_REST}"] in shown["legend"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []

    _type_shares(page, dict(zip(_SHARES, ("50", "30", "20", "10"))))
    _until(page, "document.querySelectorAll('#params figure.drawing[data-kind=\"shares\"] "
                 "rect.sh-over[data-over]').length === 10")
    owners = [cell["share"] for cell in _planned(page, "shares")["grid"]]
    assert [owners.count(name) for name in _SHARES] == [46, 27, 18, 9]
    assert rig.dispatch.seen == []


#: **A group box's head as the tests read it**: its title's, code names' and value's boxes, each
#: one's text-overflow and whether its text passes its box.
_GROUP_HEAD = """([root, card]) => {
  const box = document.querySelector(root + ' .box.group[data-card="' + card + '"]');
  if (!box) { return null; }
  const one = (selector) => {
    const node = box.querySelector(':scope > .head ' + selector);
    if (!node) { return null; }
    const rect = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    return { top: rect.top, bottom: rect.bottom, left: rect.left, right: rect.right,
             ellipsis: style.textOverflow === 'ellipsis',
             cut: node.scrollWidth > node.clientWidth + 1, text: node.textContent };
  };
  return { box: box.getBoundingClientRect().right, lbl: one('.lbl'), code: one('.code'), now: one('.now') };
}"""


@pytest.mark.parametrize("width,height", [(1024, 800), (390, 844)])
def test_a_group_heads_value_wraps_under_its_title_never_cut(rig, tmp_path, width, height):
    """The whole-build review's I3 and the controller's ruling: beside the pane a group box is
    narrow, and its head's code names and value in force are never cut with an ellipsis: the value
    wraps under the title, as the status line wraps, and the code names wrap too, each inside the
    box. The Special trials group and the Move up group, each drafted, at 1024 and 390."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    page.set_viewport_size({"width": width, "height": height})
    _sign_in(page)
    for tab, card, typed in (("task", "Special trials", {name: "30" for name in _SHARES}),
                             ("training", "Move up", {"move_up_window": "200"})):
        root = "#params" if tab == "task" else "#training-params"
        if tab == "task":
            _task_tab(page)
        else:
            _training_tab(page)
        _open_drawn(page, card, root=root)
        # Drafted, as the PI's shots 04 and 06 are: a draft's box says its value in its head.
        for name, value in typed.items():
            page.fill(f'{root} .box[data-card="{card}"] input[data-param="{name}"]', value)
        _until(page, f"!!document.querySelector('{root} .box.group.draft[data-card=\"{card}\"]')")
        head = page.evaluate(_GROUP_HEAD, [root, card])
        assert head is not None, card
        for part in ("lbl", "code", "now"):
            assert not head[part]["ellipsis"], (card, part, head[part]["text"])
            assert not head[part]["cut"], (card, part, head[part]["text"])
            assert head[part]["right"] <= head["box"] + 0.5, (card, part)
        assert head["now"]["top"] >= head["lbl"]["bottom"] - 0.5, (card, "the value sits under the title")


def _png_gray(png: bytes) -> float:
    """**The mean gray of a PNG screenshot**, 0 (black) to 1 (white): Rec. 601 luma of each pixel's
    8-bit sRGB values, averaged. Decoded here, by the PNG standard's filters, so the test needs no
    imaging library: 8-bit RGB or RGBA, not interlaced, as the browser writes it."""
    import struct
    import zlib

    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    at, data, width = 8, b"", 0
    while at < len(png):
        length, kind = struct.unpack(">I4s", png[at:at + 8])
        body = png[at + 8:at + 8 + length]
        if kind == b"IHDR":
            width, height, depth, color, _, _, laced = struct.unpack(">IIBBBBB", body)
            assert depth == 8 and color in (2, 6) and not laced, (depth, color, laced)
            channels = 4 if color == 6 else 3
        elif kind == b"IDAT":
            data += body
        at += 12 + length
    raw = zlib.decompress(data)
    stride = width * channels
    rows, prior, total = [], bytearray(stride), 0.0
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for x in range(stride):
            left = line[x - channels] if x >= channels else 0
            up = prior[x]
            corner = prior[x - channels] if x >= channels else 0
            if kind == 1:
                line[x] = (line[x] + left) & 255
            elif kind == 2:
                line[x] = (line[x] + up) & 255
            elif kind == 3:
                line[x] = (line[x] + (left + up) // 2) & 255
            elif kind == 4:
                guess = left + up - corner
                near = min((abs(guess - left), 0, left), (abs(guess - up), 1, up),
                           (abs(guess - corner), 2, corner))[2]
                line[x] = (line[x] + near) & 255
        for x in range(0, stride, channels):
            total += (0.299 * line[x] + 0.587 * line[x + 1] + 0.114 * line[x + 2]) / 255
        rows.append(line)
        prior = line
    return total / (width * height)


def test_share_fills_differ_in_grayscale(rig, tmp_path):
    """§5.2, item 7, "each kind with its own fill and pattern": every special kind's cells, and the
    normal search's, read apart in grayscale as the browser draws them -- each cell's inside
    screenshot and its mean gray at least 0.08 from every other's, in light and in dark -- each
    kind with a pattern of its own, and no cell in the lab's magenta."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "Special trials")
    _type_shares(page, {name: "10" for name in _SHARES})
    _until(page, "document.querySelectorAll('#params figure.drawing[data-kind=\"shares\"] "
                 "rect.sh-cell[data-share=\"odd_one_alone_percent\"]').length === 10")
    page.evaluate("() => document.activeElement && document.activeElement.blur()")
    shown = _planned(page, "shares")
    patterns = {cell["share"]: cell["pattern"] for cell in shown["grid"] if cell["share"]}
    assert sorted(patterns) == sorted(_SHARES) and len(set(patterns.values())) == 4

    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        _frames_pass(page)
        boxes = page.evaluate("""() => {
          const svg = document.querySelector('#params figure.drawing[data-kind="shares"] > svg');
          // In view, whatever the words above it say (the rig's "checking..." among them).
          svg.scrollIntoView({ block: 'center' });
          const first = {};
          svg.querySelectorAll('rect.sh-cell[data-cell]').forEach((cell) => {
            const name = cell.getAttribute('data-share');
            if (!(name in first)) {
              const r = cell.getBoundingClientRect();
              first[name] = { x: r.left + 3, y: r.top + 3, width: r.width - 6, height: r.height - 6 };
            }
          });
          const colors = Array.from(svg.querySelectorAll('*')).map((node) => {
            const style = getComputedStyle(node);
            return [style.fill, style.stroke];
          }).flat();
          return { first: first, magenta: colors.filter((c) => /201, 24, 123|214, 87, 156/.test(c)) };
        }""")
        assert boxes["magenta"] == [], scheme
        assert sorted(boxes["first"]) == sorted(("",) + _SHARES), scheme
        grays = {}
        for name, clip in boxes["first"].items():
            page.mouse.move(0, 0)
            grays[name] = _png_gray(page.screenshot(clip=clip, type="png"))
        names = sorted(grays)
        apart = [(a, b, round(abs(grays[a] - grays[b]), 3)) for at, a in enumerate(names)
                 for b in names[at + 1:] if abs(grays[a] - grays[b]) < 0.08]
        assert apart == [], (scheme, grays)
    page.emulate_media(color_scheme="light")
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []


def test_answers_counted_marks_the_bars_cell(rig, tmp_path):
    """§5.2, item 8: each bar's window as cells, the bar's cell marked by the scheduler's rule
    (`WLX_DRAWINGS.needed`): to move up "at least 38 of the last 50" at 75% of 50, the PI's bar
    since 2026-12-06 (BAS-01) (cells 1-37 the right answers before it, 39-50 empty), to move back
    "fewer than 25 of the last 50" at 50%; the opened bar's cell teal; the window drafted at 200,
    200 cells and the bar's cell 150, the one in force (38) a quiet dashed outline."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _training_tab(page)
    _open_drawn(page, "Move up", "#training-params")

    rows = {row["move"]: row for row in _planned(page, "answers", "#training-params")["rows"]}
    assert sorted(rows) == ["back", "up"], rows
    up, back = rows["up"], rows["back"]
    assert (up["needed"], up["window"], len(up["cells"]), up["bar"]) == (38, 50, 50, [38])
    assert up["cells"][:37] == ["an-right"] * 37 and up["cells"][38:] == ["an-empty"] * 12
    assert "an-open" in up["cells"][37]
    assert up["says"].endswith("75%: at least 38 of the last 50"), up["says"]
    assert (back["needed"], back["window"], back["bar"]) == (25, 50, [25])
    assert back["says"].endswith("50%: fewer than 25 of the last 50"), back["says"]
    assert "an-open" not in back["cells"][24]

    # Filling a field focuses it first, which may redraw before the value lands: wait on the count.
    page.fill('#training-params .box[data-card="Move up"] input[data-param="move_up_window"]', "200")
    _until(page, "(() => { const row = document.querySelector('#training-params figure.drawing"
                 "[data-kind=\"answers\"] g.an-row[data-move=\"up\"]'); "
                 "return !!row && row.getAttribute('data-window') === '200'; })()")
    up = next(row for row in _planned(page, "answers", "#training-params")["rows"] if row["move"] == "up")
    assert (up["needed"], up["window"], len(up["cells"]), up["bar"], up["force"]) == (150, 200, 200, [150], [38])
    assert up["says"].endswith("at least 150 of the last 200"), up["says"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#training-params") == []
    assert rig.dispatch.seen == []


def test_the_margin_is_a_band(rig, tmp_path):
    """§5.2, item 8, "the margin as a band": the suggestion margin's answers under the counts a
    suggestion standing still holds at (`Scheduler.holds`): 3 below the bar to move up (35-37, the
    bar at 75% since the PI's answer of 2026-12-06) and 3 from the bar to move back (25-27), teal
    with the margin opened; drafted at 5, 33-37 and 25-29; drafted at 0, no band."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _training_tab(page)
    _open_drawn(page, "suggestion_margin", "#training-params")

    def rows():
        return {row["move"]: row for row in _planned(page, "answers", "#training-params")["rows"]}

    shown = rows()
    assert sorted(shown) == ["back", "up"], shown
    assert (shown["up"]["band"], shown["back"]["band"]) == ("35 37", "25 27")
    assert shown["up"]["bands"] == ["an-band an-open"] * 3 and len(shown["back"]["bands"]) == 3
    field = '#training-params .box[data-card="suggestion_margin"] input[data-param="suggestion_margin"]'
    for typed, up, back in (("5", "33 37", "25 29"), ("0", None, None)):
        before = _pane_state(page, "#training-params")["drawn"]
        page.fill(field, typed)
        _until_drawn(page, "suggestion_margin", before, "#training-params")
        shown = rows()
        assert (shown["up"]["band"], shown["back"]["band"]) == (up, back), typed
        assert len(shown["up"]["bands"]) == (0 if up is None else 5), typed
    assert page.evaluate(_DRAWING_OVERLAPS, "#training-params") == []
    assert rig.dispatch.seen == []


def test_the_staircase_levels_run_floor_to_hardest(rig, tmp_path):
    """§5.2, item 9: a staircase's levels from its floor to its hardest, `task.Steps.levels`' own:
    the fade-in's ten (10% to 100% by 10%) as brightness pairs, each distractor at its level of the
    odd disc's brightness (`photometry.srgb_hex`'s swatch), the floor's framed teal with the floor
    opened; at a 5% step nineteen, every value teal with the step opened. The crowd's, from 4 to 12
    discs as tiny rings of that many, went with Crowd's staircase (the PI, 2026-12-06, BAS-06)."""
    from wl_xcon.task import Steps

    made = _described(tmp_path)
    values = {row.name: row.value for row in made.params}
    _show(rig, made)
    page = rig.browser_page()
    _sign_in(page)
    _training_tab(page)
    _open_drawn(page, "fade_in_floor", "#training-params")

    def tiles():
        return _planned(page, "staircase-levels", "#training-params")["tiles"]

    shown = tiles()
    want = list(Steps(values["fade_in_floor"], 1.0, 1).levels(values["fade_in_step"], start=values["fade_in_floor"]))
    assert [tile["level"] for tile in shown] == want and len(want) == 10
    assert (shown[0]["floor"], shown[-1]["hardest"], shown[0]["end"], shown[-1]["end"]) == (True, True, "floor", "hardest")
    assert [tile["value"] for tile in shown][:2] == ["10%", "20%"] and shown[-1]["value"] == "100%"
    assert shown[0]["frame"] is not None and "lv-open" in shown[0]["frame"]
    assert all(tile["frame"] is None for tile in shown[1:])
    lum = values["color_luminance"]
    for tile in shown:
        roles = {disc["role"]: disc["srgb"] for disc in tile["discs"]}
        assert roles == {"odd": _pool_hex("blue", lum, 1.0), "among": _pool_hex("red", lum, tile["level"])}, tile

    _open_drawn(page, "fade_in_step", "#training-params")
    before = _pane_state(page, "#training-params")["drawn"]
    page.fill('#training-params .box[data-card="fade_in_step"] input[data-param="fade_in_step"]', "5")
    _until_drawn(page, "fade_in_step", before, "#training-params")
    shown = tiles()
    want = list(Steps(values["fade_in_floor"], 1.0, 1).levels(0.05, start=values["fade_in_floor"]))
    assert [tile["level"] for tile in shown] == want and len(want) == 19
    assert all("lv-open" in tile["valueCls"] for tile in shown)

    assert page.evaluate(_DRAWING_OVERLAPS, "#training-params") == []
    assert rig.dispatch.seen == []


def test_the_example_walk_is_labeled_an_example(rig, tmp_path):
    """§5.2, item 9, "an example walk of the rule, labeled as an example": the staircase's counts
    walked as `down` right twice, `up` wrong, `down` right again, each trial's level as the run's
    own staircase steps it (`taskd._Climb.step`, over three levels), and the words "an example";
    the right runs teal with the count to step harder opened; drafted at 2 right and 2 wrong,
    walked again."""
    from wl_xcon.task import RIGHT, STAIRCASE_FAILURES, Outcome, Staircase
    from wl_xcon.taskd import _Climb

    right, wrong = next(iter(RIGHT)), sorted(STAIRCASE_FAILURES, key=lambda one: one.value)[0]
    assert isinstance(right, Outcome)

    def walked(down, up):
        answers = [True] * down * 2 + [False] * up + [True] * down
        climb = _Climb(Staircase("set_size", (1, 2, 3), down, up), 0)
        levels = []
        for answer in answers:
            climb.step(right if answer else wrong, True)
            levels.append(climb.level)
        return answers, levels

    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _training_tab(page)
    _open_drawn(page, "Staircase", "#training-params")

    for typed in (None, ("2", "2")):
        if typed:
            before = _pane_state(page, "#training-params")["drawn"]
            for name, value in zip(("staircase_down", "staircase_up"), typed):
                page.fill(f'#training-params .box[data-card="Staircase"] input[data-param="{name}"]', value)
            _until(page, "document.querySelectorAll('#training-params figure.drawing[data-kind=\"staircase-rule\"] "
                         "rect[data-trial]').length === 8")
            assert _pane_state(page, "#training-params")["drawn"] > before
        shown = _planned(page, "staircase-rule", "#training-params")
        down, up = (3, 1) if typed is None else (2, 2)
        answers, levels = walked(down, up)
        assert shown["example"] == [web.DRAWING_WORDS["example"]] == ["an example"]
        assert [trial["right"] for trial in shown["trials"]] == answers
        assert [trial["level"] for trial in shown["trials"]] == levels
        assert [trial["stepped"] for trial in shown["trials"]].count("harder") == 3
        assert [trial["stepped"] for trial in shown["trials"]].count("easier") == 1
    focused = page.evaluate("() => document.activeElement && document.activeElement.getAttribute('data-param')")
    opened = [trial for trial in shown["trials"] if "st-open" in trial["cls"]]
    assert opened and {trial["right"] for trial in opened} == {focused == "staircase_down"}
    assert page.evaluate(_DRAWING_OVERLAPS, "#training-params") == []
    assert rig.dispatch.seen == []


def test_the_overflow_reads_apart_from_normal_search(rig, tmp_path):
    """§5.2, item 7, Q5: the cells past 100 are unmistakable beside normal search's -- a dashed
    outline in a color no normal-search cell uses, in light and in dark, its legend swatch drawn the
    same -- and set apart from the 10 x 10 grid by a rule in a visible gap."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "Special trials")
    _type_shares(page, {name: "30" for name in _SHARES[:3]})
    page.fill('#params .box[data-card="Special trials"] input[data-param="odd_one_alone_percent"]', "0")
    _type_shares(page, {"target_absent_percent": "50"})
    _until(page, "document.querySelectorAll('#params figure.drawing[data-kind=\"shares\"] "
                 "rect.sh-over[data-over]').length === 10")
    looks = """() => {
      const svg = document.querySelector('#params figure.drawing[data-kind="shares"] > svg');
      const look = (node) => { const s = getComputedStyle(node);
        return { stroke: s.stroke, dash: s.strokeDasharray, fill: s.fill }; };
      const box = (node) => node.getBoundingClientRect();
      const grid = Array.from(svg.querySelectorAll('rect.sh-cell[data-cell]'));
      const over = Array.from(svg.querySelectorAll('rect.sh-over[data-over]'));
      const rule = svg.querySelector('line.sh-rule');
      return {
        over: over.map(look), normal: look(svg.querySelector('rect.sh-normal[data-swatch]')),
        overSwatch: look(svg.querySelector('rect.sh-over[data-swatch="over"]')),
        normalCells: grid.filter((cell) => cell.getAttribute('data-share') === '').map(look),
        gap: Math.min(...over.map((cell) => box(cell).top)) - Math.max(...grid.map((cell) => box(cell).bottom)),
        rule: rule ? { top: box(rule).top, bottom: box(rule).bottom } : null,
        gridBottom: Math.max(...grid.map((cell) => box(cell).bottom)),
        overTop: Math.min(...over.map((cell) => box(cell).top)),
      };
    }"""
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        _frames_pass(page)
        seen = page.evaluate(looks)
        assert seen["normalCells"] == [], scheme  # 120 in all: no normal cell in the grid
        normal = seen["normal"]
        assert normal["dash"] in ("none", ""), (scheme, normal)
        for one in seen["over"] + [seen["overSwatch"]]:
            assert one["dash"] not in ("none", ""), (scheme, one)
            assert one["stroke"] != normal["stroke"], (scheme, one, normal)
        assert seen["overSwatch"] == seen["over"][0], scheme
        assert seen["gap"] >= 10, (scheme, seen["gap"])
        assert seen["rule"] is not None, scheme
        assert seen["gridBottom"] < seen["rule"]["top"] and seen["rule"]["bottom"] < seen["overTop"], (scheme, seen)
    page.emulate_media(color_scheme="light")
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == []


# --- The estimate's words atop the pane (the setting drawings plan's Task 12; its design's §5.5) --

#: **The words area atop a settings tab's pane, as the tests read it**: whether it is the pane's
#: first child, where its words come from (`data-from`), and each line's kind, source and words,
#: with each finding it names, by code and the subjects `check.laid_out` gives it.
_WORDS = """(root) => {
  const area = document.querySelector(root + ' > .editing > .drawings > .words');
  if (!area) { return null; }
  return {
    first: area.parentElement.firstElementChild === area,
    from: area.getAttribute('data-from'),
    lines: Array.from(area.querySelectorAll(':scope > p')).map((line) => ({
      kind: line.getAttribute('data-kind'), source: line.getAttribute('data-source'),
      text: line.textContent,
      items: Array.from(line.querySelectorAll('.w-item')).map((one) => ({
        code: one.getAttribute('data-code'), subjects: JSON.parse(one.getAttribute('data-subjects')),
        text: one.textContent })),
    })),
  };
}"""

#: The kinds of line that name findings, or none (the estimate's own lines).
_FINDING_LINES = ("warn", "clear", "already", "none")


def _words(page, root: str = "#params") -> dict:
    return page.evaluate(_WORDS, root)


def _codes(words: dict, kind: str) -> list:
    return [item["code"] for line in words["lines"] if line["kind"] == kind for item in line["items"]]


def _type_set_size(page, value: str) -> None:
    """Type `value` into the set size's own field and wait for the pane to be drawn from it."""
    before = _pane_state(page)["drawn"]
    page.fill('#params .box[data-card="set_size"] input[data-param="set_size"]', value)
    _until_drawn(page, "set_size", before)


def test_estimate_lines_are_marked_estimate(rig, tmp_path):
    """The design's §5.5: the estimate is shown at once, atop the pane, **marked "estimate"**:
    with the ring at 2 degrees in force and 36 discs typed, not sent, each line naming a finding
    starts "estimate, from the layout alone · ", says "would warn:" of the discs touching (new)
    and "already warned of:" of the windows crowding and the fixation window reaching them (found
    in force too), each finding by its plain words and what it is about; and nothing is sent."""
    words = web.DRAWING_WORDS
    _show(rig, _described(tmp_path, rows={"ring_radius": {"value": 2.0}}))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "set_size")
    _type_set_size(page, "36")

    shown = _words(page)

    assert shown["first"] and shown["from"] == "estimate"
    named = [line for line in shown["lines"] if line["kind"] in _FINDING_LINES]
    assert named and [line["kind"] for line in named] == ["warn", "already"]
    for line in named:
        assert line["source"] == "estimate"
        assert line["text"].startswith(words["estimate"] + " · "), line["text"]
    warn, already = named
    assert _codes(shown, "warn") == ["objects-touch"]
    assert warn["text"] == (words["estimate"] + " · " + words["would_warn"] + ": "
                            + words["codes"]["objects-touch"] + " (search)")
    assert warn["items"][0]["subjects"] == ["odd_place_empty: array 'search'",
                                            "search: array 'search'", "target_absent: array 'search'"]
    assert sorted(_codes(shown, "already")) == ["answer-window-reaches-objects", "crowded-array"]
    assert already["text"].startswith(words["estimate"] + " · " + words["already"] + ": ")
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == []


def test_the_estimate_says_what_it_checked_and_never_nothing_to_warn_of(rig, tmp_path):
    """The design's §5.5: "With nothing to estimate it never says 'nothing to warn of': it says
    what it checked", and it says outright what it does not judge. At the pop-out's starts with
    nothing typed, and with 5 discs typed, it says "none of these found", then what it checked and
    its limits; with 36 discs typed (crowded at 8 degrees) it says "would warn:" instead of "none
    of these found", and still what it checked and its limits, last. Never "nothing to warn of"."""
    words = web.DRAWING_WORDS
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "set_size")
    seen = [_words(page)]
    _type_set_size(page, "5")
    seen.append(_words(page))
    _type_set_size(page, "36")
    seen.append(_words(page))

    for at, shown in enumerate(seen):
        # The estimate's own lines; the rig's (Task 13: "checking…" while a draft's ask is out)
        # come after them.
        own = [line for line in shown["lines"] if line["source"] == "estimate"]
        assert shown["lines"][:len(own)] == own, at
        texts = [line["text"] for line in own]
        assert texts[-2:] == [words["checked"], words["limits"]], at
        assert [line["kind"] for line in own[-2:]] == ["checked", "limits"], at
        assert all("nothing to warn of" not in line["text"].lower() for line in shown["lines"]), at
    for shown in seen[:2]:
        assert [line["text"] for line in shown["lines"] if line["source"] == "estimate"][:-2] == [
            words["estimate"] + " · " + words["none_found"]]
    assert [line["kind"] for line in seen[2]["lines"] if line["source"] == "estimate"][:-2] == [
        "warn"]
    assert _codes(seen[2], "warn") == ["crowded-array"]
    assert rig.dispatch.seen == []


def test_the_estimate_compares_with_the_layout_in_force(rig, tmp_path):
    """The design's §5.5: "It compares the draft with the layout in force, as the rig does", by
    Task 1's rule (cleared only where no finding of the draft has the same code and subject). With
    36 discs on a 6 degree ring in force, their windows crowd: that is no new warning at rest, nor
    with 30 discs typed (still crowded); lowering the set size to 4 says "would clear:" of it, and
    no longer that it was already warned of."""
    words = web.DRAWING_WORDS
    _show(rig, _described(tmp_path, rows={"set_size": {"value": 36}, "ring_radius": {"value": 6.0}}))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "set_size")
    at_rest = _words(page)
    _type_set_size(page, "30")
    still = _words(page)
    _type_set_size(page, "4")
    lowered = _words(page)

    for shown in (at_rest, still):
        assert _codes(shown, "warn") == [] and _codes(shown, "clear") == []
        assert _codes(shown, "already") == ["crowded-array"]
    assert _codes(lowered, "clear") == ["crowded-array"]
    assert _codes(lowered, "warn") == [] and _codes(lowered, "already") == []
    (cleared,) = [line for line in lowered["lines"] if line["kind"] == "clear"]
    assert cleared["text"] == (words["estimate"] + " · " + words["would_clear"] + ": "
                               + words["codes"]["crowded-array"] + " (search)")
    assert rig.dispatch.seen == []


# --- The rig's words (the setting drawings plan's Task 13; its design's §5.5) --------------------

#: **What the page asks and when** (an init script, before the page's own): each `POST
#: /draft-check`'s time on the page's clock and its body, each `POST /commands`, and each key
#: pressed, so a test reads the quiet interval on one clock.
_ASKS = """
window.__asks = [];
window.__commands = 0;
window.__keys = [];
(function () {
  var real = window.fetch;
  window.fetch = function (url, init) {
    var path = String(url);
    if (path.indexOf("/draft-check") === 0) {
      window.__asks.push({ at: performance.now(), body: JSON.parse(init.body) });
    }
    if (path.indexOf("/commands") === 0) { window.__commands += 1; }
    return real.apply(this, arguments);
  };
})();
window.addEventListener("keydown", function () { window.__keys.push(performance.now()); }, true);
"""

#: **The words area as the rig's tests read it**: where its words come from, and each line's kind,
#: source, text, whether it is quiet (`stale`) and its color beside the page's quiet token, and
#: each gist's opened state.
_RIG_WORDS = """(root) => {
  const area = document.querySelector(root + ' > .editing > .drawings > .words');
  if (!area) { return null; }
  const muted = getComputedStyle(document.body).getPropertyValue('--muted').trim();
  const probe = document.createElement('span');
  probe.style.color = muted;
  document.body.appendChild(probe);
  const quiet = getComputedStyle(probe).color;
  probe.remove();
  return {
    from: area.getAttribute('data-from'),
    lines: Array.from(area.querySelectorAll(':scope > p')).map((line) => ({
      kind: line.getAttribute('data-kind'), source: line.getAttribute('data-source'),
      text: line.textContent, stale: line.getAttribute('data-stale') === '1',
      quiet: getComputedStyle(line).color === quiet,
      opened: Array.from(line.querySelectorAll('.w-gist')).map((one) => one.getAttribute('aria-expanded')),
    })),
  };
}"""

RIG_WORDS = web.DRAWING_WORDS["rig"]
#: **Scripted findings**, for the tests of how the page shows an answer, whatever it says: never
#: the words a screenshot of the rig's words is taken from, which are the real judge's
#: (`_real_answer`; the whole-build review's M1).
CROWDED = "crowded-array: the windows of 36 discs on the 8 deg ring overlap their neighbors'"
TOUCHING = "objects-touch: neighboring discs touch on the 8 deg ring"


def _real_answer(tmp_path, monkeypatch, ask, force: dict, draft: dict):
    """**The rig's own answer to `draft`**, `force` in force (the whole-build review's M1): the
    pop-out run on the simulators (`tests/test_taskd_judge._judged_at`), `force` set by a person
    and applied ahead of the boundary, then `draft` judged there by `Session._judge`, its answer
    readdressed to the page's `ask`."""
    from test_taskd_judge import JAKE, _draft, _judged_at

    from wl_xcon.link import SetParameter
    from wl_xcon.taskd import Session

    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    if hasattr(Session, "JUDGE_WHILE_PAUSED"):
        monkeypatch.setattr(Session, "JUDGE_WHILE_PAUSED", True)
    script = {1: [SetParameter(name=name, value=value, by=JAKE) for name, value in force.items()]}
    judged, _ = _judged_at(tmp_path / "judged", _draft(*draft.items()), script=script)
    assert judged.state == "judged", judged
    return dataclasses.replace(judged, asker=ask.asker, seq=ask.seq, at_trial=40)


def _asking_page(rig):
    """`rig.browser_page()` with `_ASKS` installed before the page's own script."""
    context = rig._browser.new_context(ignore_https_errors=True)
    rig._contexts.append(context)
    raw = context.new_page()
    raw.add_init_script(_ASKS)
    page = _Opening(raw)
    page.set_default_timeout(WAIT_S * 1000)
    page.goto(rig.page_url)
    return page


def _asks(page) -> list:
    return page.evaluate("window.__asks")


def _rig_words(page, root: str = "#params") -> dict:
    return page.evaluate(_RIG_WORDS, root)


def _drafting(rig, tmp_path, typed: str = "36", **over):
    """The pop-out's rows and description shown, a page signed in on the task's tab with the set
    size opened, and `typed` typed into it, not sent: the frame shown and the page."""
    made = _described(tmp_path, **over)
    _show(rig, made)
    page = _asking_page(rig)
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "set_size")
    if typed:
        _type_set_size(page, typed)
    return made, page


def _asked(rig, page, count: int = 1):
    """Wait until the page has asked `count` drafts; the newest asked."""
    _until(page, f"window.__asks.length >= {count}")
    rig.wait_for(lambda: len(rig.dispatch.asked) >= count)
    return rig.dispatch.asked[-1]


def _answer(rig, made, *answers, trial: int = 40) -> None:
    """The rig's frame `made`, carrying `answers` (`Telemetry.judged`)."""
    _show(rig, dataclasses.replace(made, trial_index=trial, judged=tuple(answers)))


def _judged(ask, *, seq=None, state="judged", new=(), cleared=(), refused=None, asker=None):
    from wl_xcon.link import Judged

    return Judged(asker=asker or ask.asker, seq=ask.seq if seq is None else seq, at_trial=40,
                  state=state, new=tuple(new), cleared=tuple(cleared), refused=refused)


def _until_words(page, predicate: str, root: str = "#params") -> dict:
    """Wait until the words area satisfies `predicate` (JS over `_RIG_WORDS`' result, `w`)."""
    _until(page, f"(() => {{ const w = ({_RIG_WORDS})({json.dumps(root)}); "
                 f"return !!w && ({predicate}); }})()")
    return _rig_words(page, root)


def test_typing_asks_the_rig_once_after_typing_stops(rig, tmp_path):
    """The design's §5.5, "sent after typing stops": ten keystrokes in about 300 ms into the set
    size make one ask of `POST /draft-check`, at least `ASK_QUIET_MS` (400 ms, a display choice)
    after the last keystroke, holding this page's asker, a count, and the draft's change; nothing
    goes to `/commands`."""
    _, page = _drafting(rig, tmp_path, typed="")
    page.fill('#params .box[data-card="set_size"] input[data-param="set_size"]', "")
    page.type('#params .box[data-card="set_size"] input[data-param="set_size"]', "1234567890",
              delay=30)
    ask = _asked(rig, page)
    page.wait_for_timeout(1200)  # housekeeping: room for a second ask, which must not come

    asks, keys = _asks(page), page.evaluate("window.__keys")
    assert len(asks) == 1 and len(rig.dispatch.asked) == 1
    assert len(keys) >= 10 and asks[0]["at"] - keys[-1] >= 400, (asks[0]["at"], keys[-10:])
    assert set(asks[0]["body"]) == {"asker", "seq", "changes"}
    assert re.fullmatch(r"[0-9a-f]{16}", ask.asker) and ask.asker == asks[0]["body"]["asker"]
    assert asks[0]["body"]["changes"] == [{"kind": "set", "name": "set_size", "value": 1234567890}]
    assert [(change.name, change.value) for change in ask.changes] == [("set_size", 1234567890)]
    assert page.evaluate("window.__commands") == 0 and rig.dispatch.seen == []


def test_one_ask_in_flight_while_the_rig_is_in_a_trial(rig, tmp_path):
    """Review Focus 4: the rig deep in a long trial while a person keeps typing. The first draft
    is asked; three more, each after typing stops, are not (one ask out), the words saying
    "checking…" meanwhile; when the rig answers the first, the newest draft is asked at once, its
    count the newest, and the first's words stand quiet, "(before your last edit)"."""
    made, page = _drafting(rig, tmp_path, typed="36")
    first = _asked(rig, page)
    for typed in ("30", "24", "12"):
        _type_set_size(page, typed)
        page.wait_for_timeout(600)  # housekeeping: past the quiet interval
    words = _rig_words(page)
    assert len(_asks(page)) == 1 and len(rig.dispatch.asked) == 1
    assert [line["text"] for line in words["lines"] if line["kind"] == "checking"] == [
        RIG_WORDS["checking"]]

    _answer(rig, made, _judged(first, new=(CROWDED,)))
    newest = _asked(rig, page, 2)
    assert newest.seq > first.seq and newest.asker == first.asker
    assert [(change.name, change.value) for change in newest.changes] == [("set_size", 12)]
    words = _until_words(page, "w.lines.some((line) => line.stale)")
    (stale,) = [line for line in words["lines"] if line["source"] == "rig" and line["stale"]]
    assert stale["kind"] == "new" and stale["quiet"]
    assert stale["text"] == (RIG_WORDS["if_applied"] + web._gist(CROWDED) + RIG_WORDS["stale"])
    assert len(_asks(page)) == 2 and rig.dispatch.seen == []


def test_the_rigs_words_replace_the_estimate(rig, tmp_path, monkeypatch):
    """The design's §5.5: the rig's answer to the newest draft replaces the estimate's words,
    its "checked" and "does not judge" lines too: "If applied: ⚠ …" of each new warning, "Would
    clear: …" of each it clears, each the gist of the rig's own sentence, its whole on a click
    (and kept open through a redraw), and on a second click the gist again; nothing cut or
    overlapping; nothing sent. **The answer is the real judge's** (`_real_answer`; the whole-build
    review's M1): the ring at 2 degrees in force, 36 discs on a 4-degree ring drafted, which the
    rig says makes neighbors touch and clears the fixation window reaching the discs' windows."""
    in_force = {"ring_radius": 2.0}
    made, page = _drafting(rig, tmp_path, typed="", rows={"ring_radius": {"value": 2.0}})
    page.fill('#params .box[data-card="ring_radius"] input[data-param="ring_radius"]', "4")
    _type_set_size(page, "36")
    ask = _asked(rig, page)
    while dict((change.name, change.value) for change in ask.changes) != {
            "ring_radius": 4.0, "set_size": 36}:
        ask = _asked(rig, page, len(rig.dispatch.asked) + 1)
    assert _rig_words(page)["from"] == "estimate"
    real = _real_answer(tmp_path, monkeypatch, ask, in_force, {"set_size": 36, "ring_radius": 4.0})
    (touch,), (reach,) = real.new, real.cleared
    assert touch.startswith("objects-touch: ") and reach.startswith("answer-window-reaches-objects: ")
    _answer(rig, made, real)
    words = _until_words(page, "w.from === 'rig'")

    assert [(line["kind"], line["source"]) for line in words["lines"]] == [
        ("new", "rig"), ("cleared", "rig")]
    assert [line["text"] for line in words["lines"]] == [
        RIG_WORDS["if_applied"] + web._gist(touch), RIG_WORDS["would_clear"] + web._gist(reach)]
    assert not any(line["stale"] or line["quiet"] for line in words["lines"])
    page.click("#params .drawings > .words .w-gist[data-at$=':0']")
    opened = _until_words(page, "w.lines[0].opened[0] === 'true'")
    assert opened["lines"][0]["text"] == RIG_WORDS["if_applied"] + touch
    page.focus('#params .box[data-card="set_size"] input[data-param="set_size"]')
    _frames_pass(page, 3)
    assert _rig_words(page)["lines"][0]["text"] == RIG_WORDS["if_applied"] + touch
    page.click("#params .drawings > .words .w-gist[data-at$=':0']")
    closed = _until_words(page, "w.lines[0].opened[0] === 'false'")
    assert closed["lines"][0]["text"] == RIG_WORDS["if_applied"] + web._gist(touch)
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == [] and page.evaluate("window.__commands") == 0


def test_older_words_turn_quiet_before_your_last_edit(rig, tmp_path):
    """The design's §5.5, "Older words turn quiet, '(before your last edit)'": the rig's words for
    36 discs, then 30 typed: the estimate is back, with "checking…" under it and the 36's words
    quiet in `--muted`, marked; once the rig answers the 30, its words replace them all."""
    made, page = _drafting(rig, tmp_path, typed="36")
    first = _asked(rig, page)
    _answer(rig, made, _judged(first, new=(CROWDED,)))
    _until_words(page, "w.from === 'rig'")
    _type_set_size(page, "30")
    words = _until_words(page, "w.from === 'estimate' && w.lines.some((line) => line.stale)")

    kinds = [(line["source"], line["kind"]) for line in words["lines"]]
    assert ("estimate", "checked") in kinds and ("estimate", "limits") in kinds
    assert kinds[-2:] == [("rig", "checking"), ("rig", "new")]
    stale = words["lines"][-1]
    assert stale["stale"] and stale["quiet"]
    assert stale["text"].endswith(RIG_WORDS["stale"])

    second = _asked(rig, page, 2)
    _answer(rig, made, _judged(second, new=(CROWDED,)), trial=41)
    fresh = _until_words(page, "w.from === 'rig'")
    assert [(line["kind"], line["stale"], line["quiet"]) for line in fresh["lines"]] == [
        ("new", False, False)]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []


def test_nothing_new_to_warn_of_only_from_the_rig(rig, tmp_path):
    """The design's §5.5: "Nothing new to warn of" is the rig's words alone: the estimate never
    says it (it says what it checked), and the rig's answer with no finding says exactly that."""
    made, page = _drafting(rig, tmp_path, typed="5")
    ask = _asked(rig, page)
    before = _rig_words(page)
    assert all(RIG_WORDS["nothing_new"].lower() not in line["text"].lower()
               for line in before["lines"])
    _answer(rig, made, _judged(ask))
    words = _until_words(page, "w.from === 'rig'")
    assert [(line["kind"], line["source"], line["text"]) for line in words["lines"]] == [
        ("nothing", "rig", RIG_WORDS["nothing_new"])]


def test_the_rig_would_refuse_this(rig, tmp_path):
    """The design's §5.5: a draft the rig would refuse is said so, "The rig would refuse this: …",
    the gist of its sentence, its whole on a click; words, not a lock: Apply and Apply all stay
    live (warnings over refusals)."""
    refused = ("set_size: 40 is refused, and the previous value stands: the search array has 36 "
               "places on its ring, and 40 discs cannot each have one, so no trial could be shown")
    made, page = _drafting(rig, tmp_path, typed="40")
    ask = _asked(rig, page)
    _answer(rig, made, _judged(ask, refused=refused))
    words = _until_words(page, "w.from === 'rig'")

    assert [(line["kind"], line["text"]) for line in words["lines"]] == [
        ("refused", RIG_WORDS["would_refuse"] + web._gist(refused))]
    page.click("#params .drawings > .words .w-gist")
    opened = _until_words(page, "w.lines[0].opened[0] === 'true'")
    assert opened["lines"][0]["text"] == RIG_WORDS["would_refuse"] + refused
    assert not page.is_disabled('#params .box[data-card="set_size"] [data-apply="set_size"]')
    assert not page.is_disabled("#drafts-apply")
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []


def test_paused_only_and_no_run_are_said_and_the_estimate_kept(rig, tmp_path, monkeypatch):
    """Task 2's measured `JUDGE_WHILE_RUNNING` False: a running rig answers `paused-only`, and the
    page says so under the estimate, which stands, with no "checking…"; the page asks again after
    `REASK_MS` (a display choice) and, the rig now paused, its words replace the estimate. A rig
    with no run says `no-run`, the estimate standing."""
    made, page = _drafting(rig, tmp_path, typed="36")
    ask = _asked(rig, page)
    _answer(rig, made, _judged(ask, state="paused-only"))
    words = _until_words(page, "w.lines.some((line) => line.kind === 'state')")

    kinds = [(line["source"], line["kind"]) for line in words["lines"]]
    assert words["from"] == "estimate" and ("estimate", "checked") in kinds
    assert kinds[-1] == ("rig", "state") and ("rig", "checking") not in kinds
    assert words["lines"][-1]["text"] == RIG_WORDS["paused_only"]
    again = _asked(rig, page, 2)
    assert again.seq == ask.seq
    _answer(rig, made, _judged(again, new=(CROWDED,)), trial=41)
    assert _until_words(page, "w.from === 'rig'")["lines"][0]["kind"] == "new"

    _type_set_size(page, "30")
    later = _asked(rig, page, 3)
    _answer(rig, made, _judged(later, state="no-run"), trial=42)
    words = _until_words(page, f"w.lines.some((line) => line.text === {json.dumps(RIG_WORDS['no_run'])})")
    assert words["from"] == "estimate"
    assert [line["kind"] for line in words["lines"] if line["source"] == "rig"] == ["state"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []


def test_a_rig_whose_checks_are_off_says_so_and_is_not_asked_again(rig, tmp_path):
    """The PI, 2026-11-25, "Make it fast or turn it off", and the measurement over budget: a rig
    that judges no draft answers `estimate-only`, and the page says plainly, under the estimate,
    which stands, that the rig's checks of drafts are off for now and only the estimate is shown
    (`DRAWING_WORDS["rig"]["estimate_only"]`), with no "checking…"; it does not ask the same draft
    again after `REASK_MS` (5 s, a display choice)."""
    made, page = _drafting(rig, tmp_path, typed="36")
    ask = _asked(rig, page)
    _answer(rig, made, _judged(ask, state="estimate-only"))
    words = _until_words(page, "w.lines.some((line) => line.kind === 'state')")

    kinds = [(line["source"], line["kind"]) for line in words["lines"]]
    assert words["from"] == "estimate" and ("estimate", "checked") in kinds
    assert kinds[-1] == ("rig", "state") and ("rig", "checking") not in kinds
    assert words["lines"][-1]["text"] == RIG_WORDS["estimate_only"]
    assert RIG_WORDS["estimate_only"] == (
        "the rig's checks of drafts are off for now; only the estimate is shown")
    page.wait_for_timeout(6500)  # housekeeping: past the page's re-ask of 5 s
    assert len(_asks(page)) == 1 and len(rig.dispatch.asked) == 1
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []


def test_a_dropped_ask_is_asked_again_and_gets_its_words(rig, tmp_path):
    """Task 3's carry: the rig keeps at most four asks waiting and drops the oldest unanswered,
    so a page whose ask was dropped hears nothing. It keeps "checking…" and asks its newest draft
    again after `REASK_MS` (a display choice), and gets its words then."""
    made, page = _drafting(rig, tmp_path, typed="36")
    ask = _asked(rig, page)
    others = [_judged(ask, asker=f"{n:016x}", seq=1) for n in range(1, 5)]
    _answer(rig, made, *others)  # four other pages answered; this one's ask was dropped
    _frames_pass(page, 3)
    assert [line["kind"] for line in _rig_words(page)["lines"] if line["source"] == "rig"] == [
        "checking"]
    again = _asked(rig, page, 2)
    assert (again.asker, again.seq) == (ask.asker, ask.seq)
    assert rig.dispatch.asked_at[1] - rig.dispatch.asked_at[0] >= 1.0
    _answer(rig, made, *others[1:], _judged(again, new=(CROWDED,)), trial=41)
    words = _until_words(page, "w.from === 'rig'")
    assert words["lines"][0]["text"] == RIG_WORDS["if_applied"] + web._gist(CROWDED)


@pytest.mark.parametrize("status", [413, 403])
def test_a_draft_wlx_serve_refuses_is_not_asked_again(rig, tmp_path, monkeypatch, status):
    """The whole-build review's M5: `wlx serve` refusing a draft outright -- 413, a body past
    `serve.BODY_LIMIT` (an Apply-all draft of many drawn forms), or 403, an origin it does not
    take (here answered for it) -- is final, as a 400 is: the estimate stands with no "checking…",
    and the page does not post the same draft again after `REASK_MS` (5 s, a display choice)."""
    from wl_xcon import serve

    if status == 413:
        monkeypatch.setattr(serve, "BODY_LIMIT", 40)
    _, page = _drafting(rig, tmp_path, typed="")
    if status == 403:
        page.route("**/draft-check", lambda route: route.fulfill(status=403, body="{}"))
    _type_set_size(page, "36")
    _until(page, "window.__asks.length >= 1")
    words = _until_words(page, "!w.lines.some((line) => line.kind === 'checking')")
    assert words["from"] == "estimate"
    assert all(line["source"] != "rig" for line in words["lines"])
    page.wait_for_timeout(6500)  # housekeeping: past the page's re-ask of 5 s
    assert len(_asks(page)) == 1
    assert rig.dispatch.asked == []


def test_another_pages_answer_is_ignored(rig, tmp_path):
    """Review Focus 3: an answer for another page's asker, even at this page's count, is never
    shown here: the estimate and "checking…" stand."""
    made, page = _drafting(rig, tmp_path, typed="36")
    ask = _asked(rig, page)
    _answer(rig, made, _judged(ask, asker="f" * 16, new=(CROWDED,)))
    _frames_pass(page, 3)
    page.wait_for_timeout(300)  # housekeeping: the frame has been read
    words = _rig_words(page)
    assert words["from"] == "estimate"
    assert [line["kind"] for line in words["lines"] if line["source"] == "rig"] == ["checking"]


def test_an_answer_from_before_a_new_task_is_dropped(rig, tmp_path):
    """Review Focus 1: a new description (a new run, a new task) while a draft's ask is out: the
    page counts its draft anew and asks again; the answer to the ask made under the old
    description -- arriving on the very frame that brings the new one -- is dropped, and the answer
    to the new ask is shown."""
    made, page = _drafting(rig, tmp_path, typed="36")
    ask = _asked(rig, page)
    described = dict(made.drawings)
    described["key"] = "another-task"
    renewed = dataclasses.replace(made, drawings=described)
    _answer(rig, renewed, _judged(ask, new=(CROWDED,)))
    again = _asked(rig, page, 2)
    assert again.seq > ask.seq
    words = _rig_words(page)
    assert words["from"] == "estimate"
    assert [line["kind"] for line in words["lines"] if line["source"] == "rig"] == ["checking"]
    _answer(rig, renewed, _judged(again, new=(TOUCHING,)), trial=41)
    words = _until_words(page, "w.from === 'rig'")
    assert [line["text"] for line in words["lines"]] == [RIG_WORDS["if_applied"] + web._gist(TOUCHING)]


def test_a_draft_that_cannot_send_is_never_asked(rig, tmp_path):
    """Review Focus 2: a half-typed draft ("", "-", a fraction in a whole setting) is never asked
    of the rig, and with nothing sendable no ask goes; beside a sendable draft of another setting,
    the ask carries that one alone."""
    _, page = _drafting(rig, tmp_path, typed="")
    for typed in ("", "-", "4.5"):
        page.fill('#params .box[data-card="set_size"] input[data-param="set_size"]', typed)
        page.wait_for_timeout(600)  # housekeeping: past the quiet interval
    assert _asks(page) == [] and rig.dispatch.asked == []
    assert all(line["source"] != "rig" for line in _rig_words(page)["lines"])

    before = _pane_state(page)["drawn"]
    page.fill('#params .box[data-card="ring_radius"] input[data-param="ring_radius"]', "6")
    _until_drawn(page, "ring_radius", before)
    ask = _asked(rig, page)
    assert [(change.name, change.value) for change in ask.changes] == [("ring_radius", 6.0)]


def test_two_pages_each_get_their_own_words(rig, tmp_path):
    """Review Focus 3: two pages (two browser contexts) drafting at once, each with its own asker;
    one frame holds both answers, and each page shows its own words alone."""
    made, first = _drafting(rig, tmp_path, typed="36")
    one = _asked(rig, first)
    second = _asking_page(rig)
    _sign_in(second)
    _task_tab(second)
    _open_drawn(second, "set_size")
    _type_set_size(second, "5")
    _until(second, "window.__asks.length >= 1")
    rig.wait_for(lambda: len(rig.dispatch.asked) >= 2)
    other = rig.dispatch.asked[-1]
    assert other.asker != one.asker
    _answer(rig, made, _judged(one, new=(CROWDED,)), _judged(other))

    mine = _until_words(first, "w.from === 'rig'")
    theirs = _until_words(second, "w.from === 'rig'")
    assert [line["kind"] for line in mine["lines"]] == ["new"]
    assert [line["kind"] for line in theirs["lines"]] == ["nothing"]


def test_apply_all_is_never_held_by_an_ask(rig, tmp_path):
    """The design's §5.5, "It never delays a command" (and warnings over refusals): an ask out and
    unanswered, the rig holding it, then Apply all: the change is sent at once, as one act."""
    from wl_xcon.link import ApplyMany

    rig.dispatch.judge_gate = threading.Event()
    _, page = _drafting(rig, tmp_path, typed="36")
    _asked(rig, page)
    page.click("#drafts-apply")
    rig.wait_for(lambda: len(rig.dispatch.seen) == 1, seconds=5.0)
    (sent,) = rig.dispatch.seen
    assert isinstance(sent, ApplyMany)
    assert [(change.name, change.value) for change in sent.changes] == [("set_size", 36.0)]
    assert not rig.dispatch.judge_gate.is_set(), "the ask was still held as Apply all went"
    rig.dispatch.judge_gate.set()


# **The drawings' try-out revision's Task 5: the Explanations switch** (the PI, 2026-11-27: "a
# toggle near the top that turns on/off explanatory/tutorial text so that people who already know
# what things are can just turn off the distracting text", Off at first; its plan's Ruling 7).

#: **What a settings tab's pane shows of its tutorial lines and of what always stays** (JS, on a
#: root): the switch's state; each caption's words (`.cap`), each key item that hides
#: (`.ki:not(.ki-keep)`) and each that stays (`.ki-keep`), each "your edit, not sent", and each
#: line of the words atop the pane, with whether it is shown (`offsetParent`, null inside anything
#: not displayed) and, for a line, the words a person sees (`innerText`); and every caption or key
#: line or words area that shows nothing yet takes room (a gap where hidden lines were).
_EXPLAINED = """(root) => {
  const pane = document.querySelector(root + ' > .editing > .drawings');
  const shown = (node) => node.offsetParent !== null;
  const all = (selector) => Array.from(pane.querySelectorAll(selector));
  const each = (selector) => all(selector).map((node) => ({ text: node.textContent, shown: shown(node) }));
  const empty = all(':scope > figure.drawing > figcaption, :scope > figure.drawing > figcaption .key, :scope > .words')
    .filter((node) => Array.from(node.children).every((child) => !shown(child)) &&
      node.getBoundingClientRect().height > 0)
    .map((node) => node.className || node.tagName);
  return {
    explain: document.body.getAttribute('data-explain'),
    checked: document.getElementById('explain').getAttribute('aria-checked'),
    caps: each(':scope > figure.drawing > figcaption .cap'),
    tutorial: each(':scope > figure.drawing > figcaption .key .ki:not(.ki-keep)'),
    kept: each(':scope > figure.drawing > figcaption .key .ki.ki-keep'),
    notSent: each(':scope > figure.drawing > figcaption .ns'),
    lines: all(':scope > .words > p').map((line) => ({
      kind: line.getAttribute('data-kind'), text: line.textContent, seen: line.innerText,
      shown: shown(line) })),
    empty: empty,
  };
}"""


def _explained(page, root: str = "#params") -> dict:
    return page.evaluate(_EXPLAINED, root)


def _has_switch(page) -> None:
    assert page.query_selector("#bar #explain") is not None, "no Explanations switch in the bar"


def _press_explain(page) -> None:
    """Press *Explanations* and let the frames after it pass."""
    _has_switch(page)
    page.click("#explain")
    _frames_pass(page, 2)


def _check_hidden(seen: dict, opened: str) -> None:
    """With Explanations off: no caption, no tutorial key item, and neither the estimate's
    "checked" nor its "limits" line shown; no gap where they were; the estimate's verdict lines
    shown, each led by "estimate", in their shortest form."""
    words = web.DRAWING_WORDS
    assert (seen["explain"], seen["checked"]) == ("off", "false"), opened
    assert seen["caps"] and not any(one["shown"] for one in seen["caps"]), (opened, seen["caps"])
    assert not any(one["shown"] for one in seen["tutorial"]), (opened, seen["tutorial"])
    hidden = [line for line in seen["lines"] if line["kind"] in ("checked", "limits")]
    assert [line["text"] for line in hidden] == [words["checked"], words["limits"]], opened
    assert not any(line["shown"] for line in hidden), opened
    assert seen["empty"] == [], (opened, seen["empty"])
    warn = [line for line in seen["lines"] if line["kind"] == "warn"]
    assert len(warn) == 1 and warn[0]["shown"], (opened, seen["lines"])
    assert warn[0]["text"].startswith(words["estimate"] + " · " + words["would_warn"]), warn
    assert warn[0]["seen"].startswith(words["estimate_short"] + " · " + words["would_warn"] + ": "), warn


def _check_shown(seen: dict, opened: str) -> None:
    """With Explanations on: every caption, key item and line of the words shown, the estimate's
    lines led by its whole mark."""
    words = web.DRAWING_WORDS
    assert (seen["explain"], seen["checked"]) == ("on", "true"), opened
    assert seen["caps"] and all(one["shown"] for one in seen["caps"]), (opened, seen["caps"])
    assert seen["tutorial"] and all(one["shown"] for one in seen["tutorial"]), (opened, seen["tutorial"])
    assert all(one["shown"] for one in seen["kept"]), opened
    assert seen["lines"] and all(line["shown"] for line in seen["lines"]), (opened, seen["lines"])
    warn = [line for line in seen["lines"] if line["kind"] == "warn"]
    assert len(warn) == 1 and warn[0]["seen"].startswith(words["estimate"] + " · "), warn


#: The settings opened in turn: the set size (the screen), the ring's radius (the screen, a draft
#: of another setting standing), and the pairings (colored: `COLOR_APPROXIMATE`, which stays).
_EXPLAINED_OPENED = ("set_size", "ring_radius", "pairings")


def _drafted_36(page) -> None:
    """The set size drafted at 36 (crowded on the pop-out's 8 degree ring: the estimate would
    warn) and opened, on the Task parameters tab."""
    _task_tab(page)
    _open_drawn(page, "set_size")
    _type_set_size(page, "36")


def _each_opened(page, check) -> None:
    """`check` each pane of `_EXPLAINED_OPENED` in turn, and what stays in every one: "your edit,
    not sent" on each figure the draft reaches, and `COLOR_APPROXIMATE` on the pairings."""
    for name in _EXPLAINED_OPENED:
        if _pane_state(page)["for"] != name:
            _open_drawn(page, name)
        seen = _explained(page)
        check(seen, name)
        if name != "pairings":
            assert seen["notSent"] and all(one["shown"] for one in seen["notSent"]), name
        else:
            kept = [one["text"] for one in seen["kept"] if one["shown"]]
            assert web.COLOR_APPROXIMATE in kept, (name, seen["kept"])


def test_explanations_are_off_at_first_and_hide_the_tutorial_lines(rig, tmp_path):
    """Ruling 7: in a fresh browser the switch is off; with `set_size` 36 drafted and opened, then
    `ring_radius` and the pairings opened in turn, no caption, no key item but those that stay,
    and neither the estimate's "checked" nor its "limits" line is shown, none leaving a gap; the
    pictures' `COLOR_APPROXIMATE`, "your edit, not sent" and the estimate's "would warn" line,
    led by "estimate", are shown."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _has_switch(page)
    assert page.get_attribute("#explain", "aria-checked") == "false"
    _drafted_36(page)
    _each_opened(page, _check_hidden)
    assert rig.dispatch.seen == []


def test_explanations_on_shows_every_line_and_is_remembered(rig, tmp_path):
    """A press shows every line `test_explanations_are_off_at_first_and_hide_the_tutorial_lines`
    hides; a reload in the same browser keeps it on; a second press and a reload, off."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _drafted_36(page)
    _press_explain(page)
    _each_opened(page, _check_shown)

    page.reload()
    page.wait_for_selector(SIGNED_IN)
    assert page.get_attribute("body", "data-explain") == "on"
    assert page.get_attribute("#explain", "aria-checked") == "true"
    _drafted_36(page)
    _each_opened(page, _check_shown)

    _press_explain(page)
    page.reload()
    page.wait_for_selector(SIGNED_IN)
    assert page.get_attribute("body", "data-explain") == "off"
    _drafted_36(page)
    _each_opened(page, _check_hidden)
    assert rig.dispatch.seen == []


#: **A browser store whose every read and write throws** (Review Focus 4: a Safari private window
#: can): `localStorage` is a store whose `getItem`, `setItem` and `removeItem` each throw.
_THROWING_LOCAL_STORE = """(() => {
  const fail = () => { throw new Error('storage is blocked'); };
  const store = { getItem: fail, setItem: fail, removeItem: fail, clear: fail, key: fail, length: 0 };
  Object.defineProperty(window, 'localStorage', { configurable: true, get() { return store; } });
})();"""


@pytest.mark.parametrize("blocked", ("throwing", "unreachable"))
def test_explanations_survive_storage_that_throws(rig, tmp_path, blocked):
    """Review Focus 4: with the browser's store throwing at every read and write (or at its very
    reach, `_NO_LOCAL_STORE`), the switch is off at first, a press turns the explanations on for
    the page's life and a second off, and the page throws nothing."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(_THROWING_LOCAL_STORE if blocked == "throwing" else _NO_LOCAL_STORE)
    page.reload()
    _sign_in(page)
    assert page.get_attribute("body", "data-explain") == "off"
    _drafted_36(page)
    _check_hidden(_explained(page), "set_size")
    _press_explain(page)
    _check_shown(_explained(page), "set_size")
    _press_explain(page)
    _check_hidden(_explained(page), "set_size")
    assert errors == []


def test_toggling_explanations_sends_nothing_and_keeps_the_pane(rig, tmp_path):
    """Review Focus 5: with a draft standing and its pane open, three presses ask the network for
    nothing and redraw nothing (`data-drawn` as it was); the draft and the opened setting are kept,
    the SVGs keep their heights, and the polish rules hold after each press.

    **The draft's own ask settled first**: the draft asks the rig `ASK_QUIET_MS` after it is typed,
    and asks again every `REASK_MS` while unanswered, each a `POST /draft-check` the switch did not
    send. A loaded host can take longer than either between the draft and the last press, so the
    ask is waited for at the rig and answered `estimate-only`, after which the page asks that draft
    nothing more (`test_a_rig_whose_checks_are_off_says_so_and_is_not_asked_again`); the listener
    goes on once the answer is shown."""
    made = _described(tmp_path)
    _show(rig, made)
    page = rig.browser_page()
    _sign_in(page)
    _drafted_36(page)
    rig.wait_for(lambda: len(rig.dispatch.asked) >= 1)
    _answer(rig, made, _judged(rig.dispatch.asked[-1], state="estimate-only"))
    _until_words(page, "w.lines.some((line) => line.source === 'rig' && line.kind === 'state')")
    _has_switch(page)
    _frames_pass(page, 4)
    before = _pane_state(page)
    heights = page.evaluate("Array.from(document.querySelectorAll('#params > .editing > .drawings "
                            "> figure.drawing > svg')).map((svg) => svg.getAttribute('height'))")
    field = '#params .box[data-card="set_size"] input[data-param="set_size"]'
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    for press in range(3):
        _press_explain(page)
        now = _pane_state(page)
        assert now["drawn"] == before["drawn"] and now["for"] == "set_size", press
        assert now["merged"] == before["merged"], press
        assert page.evaluate("Array.from(document.querySelectorAll('#params > .editing > .drawings "
                             "> figure.drawing > svg')).map((svg) => svg.getAttribute('height'))") == heights
        assert page.input_value(field) == "36", press
        assert page.evaluate(_DRAWING_OVERLAPS, "#params") == [], press
    assert page.get_attribute("body", "data-explain") == "on"
    assert asked == [] and rig.dispatch.seen == []


#: **What crowds the switch in the top bar** (JS): the switch outside `#bar`, its words cut or
#: wrapped onto a second line, or any other control of the bar (each child of its line, and each
#: button of the run's) lying over it.
_SWITCH_CROWDED = """() => {
  const found = [];
  const button = document.getElementById('explain');
  const box = button.getBoundingClientRect();
  const bar = document.getElementById('bar').getBoundingClientRect();
  if (box.left < bar.left || box.right > bar.right || box.top < bar.top || box.bottom > bar.bottom) {
    found.push('outside the bar');
  }
  if (button.scrollWidth > button.clientWidth + 1) { found.push('its words are cut'); }
  const line = parseFloat(getComputedStyle(button).lineHeight) || 18;
  if (box.height > 2 * line) { found.push('its words wrap: ' + box.height); }
  if (box.width === 0 || getComputedStyle(button).visibility !== 'visible') { found.push('not shown'); }
  const meet = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 &&
    a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;
  const others = Array.from(document.querySelectorAll('#bar .barline > *, #bar .barline button'))
    .filter((node) => node !== button && !node.contains(button) && node.getClientRects().length);
  others.forEach((node) => {
    if (meet(box, node.getBoundingClientRect())) { found.push('lies over ' + (node.id || node.className || node.tagName)); }
  });
  return found;
}"""


@pytest.mark.parametrize("size", tuple((width, LAPTOP_H) for width in WIDTHS) + ((390, 844),))
def test_the_switch_fits_the_top_bar(rig, tmp_path, size):
    """The switch in the top bar at the trainer's laptop widths and a phone's, a run's bar full
    (signed in, trial 9): inside the bar, its words whole on one line, over no other control of
    the bar, on or off."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path, trial_index=9))))
    page = rig.browser_page()
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _sign_in(page)
    page.wait_for_selector("#bar [data-cmd='stop']", state="visible")
    _has_switch(page)
    assert page.evaluate(_SWITCH_CROWDED) == []
    _press_explain(page)
    assert page.evaluate(_SWITCH_CROWDED) == []
    # The bar itself never runs past the window (the session's details below it are not the
    # switch's to fit).
    assert page.evaluate("(() => { const bar = document.getElementById('bar'); return "
                         "bar.scrollWidth <= bar.clientWidth + 1 && "
                         "bar.getBoundingClientRect().right <= window.innerWidth + 0.5; })()")


# --- The Log (the drawings' try-out revision's Task 6) ------------------------------------------

def _log_rows():
    from wl_xcon.link import ParamRow

    return (ParamRow("fix_hold", "s", 0.1, 1.0, 0.4, False, None, "person", ("near",)),
            ParamRow("gain", "", None, None, 2.0, False, None, "run"))


def _log_frame(rig, trial, *moments):
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(frame(trial_index=trial, params=_log_rows(), moments=moments))))


def _log_open(page) -> bool:
    shown = page.evaluate("(() => { const node = document.getElementById('moments'); "
                          "return node.offsetParent !== null; })()")
    said = page.get_attribute("#log-fold", "aria-expanded")
    assert said == ("true" if shown else "false")
    return shown


def test_the_log_folds_and_is_remembered(rig):
    """Open at first; a press hides `#moments` and the head's sentence and shows the hint; a reload
    keeps it closed; a press opens it, and a revert button in it still works."""
    from wl_xcon.link import Revert

    _log_frame(rig, 40, _moment(3, "fix_hold 0.30 to 0.40"), _moment(0, "the run's start"))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    assert page.text_content("#log-fold") == "Log"
    assert _log_open(page) is True
    assert page.is_hidden("#log-hint") and page.is_visible("#log > .top > .sub:not(.hint)")

    page.click("#log-fold")
    assert _log_open(page) is False
    assert page.is_visible("#log-hint") and page.is_hidden("#log > .top > .sub:not(.hint)")
    page.reload()
    page.wait_for_selector(SIGNED_IN)
    page.click('label[for="t-task"]')
    assert _log_open(page) is False

    page.click("#log-fold")
    assert _log_open(page) is True
    page.click('#moments [data-cmd="revert"][data-change="3"]')
    rig.wait_for(lambda: rig.dispatch.seen)
    assert (type(rig.dispatch.seen[0]), rig.dispatch.seen[0].change) == (Revert, 3)
    page.reload()
    page.wait_for_selector(SIGNED_IN)
    assert page.get_attribute("#log-fold", "aria-expanded") == "true"
    assert page.evaluate("window.localStorage.getItem('wlx.log-open')") is None


def test_a_closed_log_is_patched_by_frames(rig):
    """Closed, two frames with new moments arrive; opened, the newest are shown and none is lost."""
    _log_frame(rig, 40, _moment(0, "the run's start"))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-task"]')
    page.click("#log-fold")
    assert _log_open(page) is False
    _log_frame(rig, 41, _moment(4, "gain 2.00 to 3.00"), _moment(0, "the run's start"))
    _arrived(page, 41)
    _log_frame(rig, 42, _moment(5, "gain 3.00 to 4.00"), _moment(4, "gain 2.00 to 3.00"),
               _moment(0, "the run's start"))
    _arrived(page, 42)
    assert _log_open(page) is False
    page.click("#log-fold")
    assert _log_open(page) is True
    text = page.inner_text("#moments")
    assert "gain 3.00 to 4.00" in text and "gain 2.00 to 3.00" in text and "the run's start" in text


@pytest.mark.parametrize("blocked", ("throwing", "unreachable"))
def test_the_log_survives_storage_that_throws(rig, blocked):
    """Review Focus 4: with the store throwing (or out of reach) the Log is open at first, folds,
    opens again, and the page throws nothing."""
    _log_frame(rig, 40, _moment(0, "the run's start"))
    page = rig.browser_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(_THROWING_LOCAL_STORE if blocked == "throwing" else _NO_LOCAL_STORE)
    page.reload()
    _sign_in(page)
    page.click('label[for="t-task"]')
    assert _log_open(page) is True
    page.click("#log-fold")
    assert _log_open(page) is False
    page.click("#log-fold")
    assert _log_open(page) is True
    assert errors == []


_LOG_CROWDED = """() => {
  const found = [];
  const panel = document.getElementById('log').getBoundingClientRect();
  const top = document.querySelector('#log > .top');
  const fold = document.getElementById('log-fold');
  const meet = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 &&
    a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;
  const kids = Array.from(top.querySelectorAll('h2, .sub')).filter((n) => n.getClientRects().length);
  kids.concat([fold]).forEach((node) => {
    const box = node.getBoundingClientRect();
    if (box.left < panel.left - 0.5 || box.right > panel.right + 0.5) { found.push('past the panel: ' + node.className); }
    if (node.scrollWidth > node.clientWidth + 1) { found.push('cut: ' + (node.id || node.className)); }
  });
  for (let i = 0; i < kids.length; i += 1) {
    for (let j = i + 1; j < kids.length; j += 1) {
      if (meet(kids[i].getBoundingClientRect(), kids[j].getBoundingClientRect())) { found.push('overlap'); }
    }
  }
  if (fold.getBoundingClientRect().height < 20) { found.push('control too short'); }
  if (document.documentElement.scrollWidth > window.innerWidth + 1) { found.push('page scrolls sideways'); }
  return found;
}"""


@pytest.mark.parametrize("size", tuple((width, LAPTOP_H) for width in WIDTHS) + ((390, 844),))
def test_the_log_head_fits_open_and_closed(rig, size):
    """The Log's head inside its panel at the laptop widths and a phone's, open and closed: the
    heading, its control and its sentence or hint whole, over nothing and past nothing."""
    _log_frame(rig, 40, _moment(3, "fix_hold 0.30 to 0.40"), _moment(0, "the run's start"))
    page = rig.browser_page()
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _sign_in(page)
    page.click('label[for="t-task"]')
    assert page.evaluate(_LOG_CROWDED) == []
    page.click("#log-fold")
    assert page.evaluate(_LOG_CROWDED) == []


# --- The polish items the try-out's screenshots showed (the drawings' try-out revision's Task 8) -

#: **Each place's halo in the screen drawing** (`root`'s pane): its layout and index, its class,
#: its stroke's width and dashes, how far its disc stands inside it on its nearest side, in pixels,
#: and whether it is drawn over every in-force overlay (after it, in the drawing's order).
_HALOS = """(root) => {
  const svg = document.querySelector(root + ' > .editing > .drawings > figure.drawing[data-kind="screen"] > svg');
  const all = Array.from(svg.querySelectorAll('*'));
  const force = all.map((node, at) => node.hasAttribute('data-force') ? at : -1).filter((at) => at >= 0);
  return Array.from(svg.querySelectorAll('[data-halo]')).map((halo) => {
    const disc = svg.querySelector('[data-what="disc"][data-layout="' + halo.getAttribute('data-layout') +
      '"][data-index="' + halo.getAttribute('data-index') + '"]:not([data-force])');
    const a = halo.getBoundingClientRect();
    const b = disc.getBoundingClientRect();
    const style = getComputedStyle(halo);
    return { layout: Number(halo.getAttribute('data-layout')), index: Number(halo.getAttribute('data-index')),
      cls: halo.getAttribute('class'), width: parseFloat(style.strokeWidth), dash: style.strokeDasharray,
      stroke: style.stroke, disc: getComputedStyle(disc).stroke,
      margin: Math.min(b.left - a.left, a.right - b.right, b.top - a.top, a.bottom - b.bottom),
      over: force.every((at) => all.indexOf(halo) > at) };
  });
}"""


def test_a_chosen_place_reads_at_a_glance_at_1_degree(rig, tmp_path):
    """The drawings' try-out revision's Task 8 (the controller's polish item a, seen in Task 4's
    shots): **a chosen place is drawn heavier than the outlines over it**. At the pop-out's 1-degree
    discs, the layouts 0 and 45 at 4 discs, "any" in force: opening "Target position" draws no
    halo; position 2 drafted rings each layout's disc at 2 with a halo of its own outline set out
    from it (`data-halo`), dashed teal as a draft is, at least 2.5 px wide, its disc at least 2 px
    inside it, and drawn over every in-force overlay, so no quiet outline lies on it. Position 2 in
    force rings them solid (`sc-open`). Nothing is sent."""
    rows = {**_RUN_ROWS, "set_size": {"value": 4}, "array_rotation": _listed([0.0, 45.0])}
    made = _described(tmp_path, rows=rows)
    assert {row.name: row.value for row in made.params}["disc_size"] == 1.0
    _show(rig, made)
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "Target position")
    assert page.evaluate(_HALOS, "#params") == [], "at any every disc is lit, none ringed"

    box = _b("Target position")
    before = _pane_state(page)["drawn"]
    page.click(f'{box} [data-choices="target_place"] .ch[data-choice="chosen"]')
    page.fill(f'{box} input[data-param="target_position"]', "2")
    _until(page, "(() => { const merged = JSON.parse(document.querySelector('#params > .editing > .drawings')"
                 ".getAttribute('data-merged') || '{}'); return merged.values && merged.values.target_place === "
                 "'chosen' && merged.values.target_position === 2; })()")
    _until_drawn(page, "Target position", before)
    halos = page.evaluate(_HALOS, "#params")
    assert sorted((one["layout"], one["index"]) for one in halos) == [(0, 2), (1, 2)], halos
    for one in halos:
        assert one["cls"].split() == ["draft", "sc-halo"], one
        assert one["width"] >= 2.5 and one["dash"] not in ("none", ""), one
        assert one["margin"] >= 2 and one["over"], one
        assert one["stroke"] == one["disc"], "the draft's own teal"
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []

    chosen = {**rows, "target_place": {"value": "chosen", "words": "chosen"},
              "target_position": {"value": 2}}
    _show(rig, _described(tmp_path, rows=chosen))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "Target position")
    halos = page.evaluate(_HALOS, "#params")
    assert sorted((one["layout"], one["index"]) for one in halos) == [(0, 2), (1, 2)], halos
    for one in halos:
        assert one["cls"].split() == ["sc-open", "sc-halo"], one
        assert one["width"] >= 2.5 and one["dash"] in ("none", ""), one
        assert one["margin"] >= 2, one
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []
    assert rig.dispatch.seen == [], "typing sends nothing"


#: **How "Target position"'s sentence lies** in its box (`box`, a selector): its shown pieces in
#: order (each literal's words, "choices" or "field"), how many rows they lie on (pieces whose
#: heights overlap share a row), any literal wrapped inside itself, and whether the position's
#: field is shown.
_PLACED_SENTENCE = """(box) => {
  const sentence = document.querySelector(box + ' > .editor .sentence');
  const shown = (node) => node.getClientRects().length > 0 && node.offsetParent !== null;
  const parts = Array.from(sentence.children).filter(shown);
  const rows = [];
  parts.forEach((part) => {
    const r = part.getBoundingClientRect();
    const row = rows.find((one) => r.top < one.bottom - 2 && one.top < r.bottom - 2);
    if (row) { row.top = Math.min(row.top, r.top); row.bottom = Math.max(row.bottom, r.bottom); }
    else { rows.push({ top: r.top, bottom: r.bottom }); }
  });
  const lineHeight = (node) => parseFloat(getComputedStyle(node).lineHeight) || 18;
  const field = sentence.querySelector('input[data-param="target_position"]');
  return {
    said: parts.map((part) => part.matches('.gs') ? part.textContent.trim() : part.matches('.chs') ? 'choices' : 'field'),
    rows: rows.length,
    broken: parts.filter((part) => part.matches('.gs') && part.getBoundingClientRect().height > 1.5 * lineHeight(part))
      .map((part) => part.textContent),
    field: Boolean(field) && shown(field),
    past: parts.filter((part) => part.getBoundingClientRect().right > sentence.getBoundingClientRect().right + 0.5).length,
  };
}"""


@pytest.mark.parametrize("size", tuple((width, LAPTOP_H) for width in WIDTHS) + ((390, 844),))
def test_the_target_position_box_reads_cleanly(rig, tmp_path, size):
    """The drawings' try-out revision's Task 8 (the controller's polish items b and c, XC-601):
    **"Target position"'s box reads as one sentence**, beside the pane at the laptop widths and
    alone at a phone's. At "any", "The target at [any|chosen] position", on one row, the position's
    field not shown: each trial draws where the target is, so no value stands there as if it
    played. Pressing "chosen" shows the field after "position", the sentence on at most two rows,
    no literal wrapped inside itself, nothing past the box; pressing "any" hides it again. Nothing
    is sent."""
    _show(rig, _described(tmp_path, rows=_RUN_ROWS))
    page = rig.browser_page()
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _sign_in(page)
    _task_tab(page)
    _open(page, "Target position")
    box = _b("Target position")
    page.wait_for_selector(f"{box} .sentence", state="visible")
    at_any = page.evaluate(_PLACED_SENTENCE, box)
    assert at_any == {"said": ["The target at", "choices", "position"], "rows": 1, "broken": [],
                      "field": False, "past": 0}, at_any

    page.click(f'{box} [data-choices="target_place"] .ch[data-choice="chosen"]')
    chosen = page.evaluate(_PLACED_SENTENCE, box)
    assert chosen["said"] == ["The target at", "choices", "position", "field"], chosen
    assert chosen["field"] and chosen["rows"] <= 2 and chosen["broken"] == [] and chosen["past"] == 0, chosen

    page.click(f'{box} [data-choices="target_place"] .ch[data-choice="any"]')
    assert page.evaluate(_PLACED_SENTENCE, box) == at_any
    assert rig.dispatch.seen == []


def test_choosing_a_place_sends_no_position_it_was_not_given(rig, tmp_path):
    """The drawings' try-out revision's Task 8: the position's field, hidden at "any" and shown at
    "chosen", is a field of the box all along, so pressing "chosen" and *Apply* with the position
    untouched sends the place alone (`SetChoice`), never the position's own value back as a change
    a person made."""
    from wl_xcon.link import ApplyMany, SetChoice

    _show(rig, _described(tmp_path, rows=_RUN_ROWS))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open(page, "Target position")
    box = _b("Target position")
    page.click(f'{box} [data-choices="target_place"] .ch[data-choice="chosen"]')
    page.click(f"{box} [data-apply]")
    rig.wait_for(lambda: rig.dispatch.seen)
    time.sleep(0.3)  # housekeeping: room for a wrong second send to arrive
    (sent,) = rig.dispatch.seen
    assert type(sent) is ApplyMany
    assert [(type(change).__name__, change.name, change.choice) for change in sent.changes] == [
        (SetChoice.__name__, "target_place", "chosen")]


def test_with_explanations_off_the_estimates_none_line_stands_alone(rig, tmp_path):
    """The drawings' try-out revision's Task 8 (the controller's polish item e): with Explanations
    off, the estimate's line where it found none of its findings says "estimate · no layout
    warnings" (`DRAWING_WORDS["none_short"]`, the line's `::after`), the words "none of these
    found" hidden with the list they refer to; on, the line is as it was. Its `textContent` stays
    the whole words, and the switch redraws nothing."""
    _show(rig, _described(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    _task_tab(page)
    _open_drawn(page, "set_size")
    read = """() => {
      const line = document.querySelector('#params > .editing > .drawings > .words > .w-line[data-kind="none"]');
      const none = line.querySelector('.w-none');
      return { text: line.textContent, none: none ? getComputedStyle(none).display : null,
               after: getComputedStyle(line, '::after').content, mark: line.querySelector('.w-est').innerText,
               drawn: document.querySelector('#params > .editing > .drawings').getAttribute('data-drawn') };
    }"""
    words = web.DRAWING_WORDS
    off = page.evaluate(read)
    assert off["text"] == words["estimate"] + " · " + words["none_found"]
    assert off["none"] == "none" and off["after"] == json.dumps(words["none_short"]), off
    assert off["mark"] == words["estimate_short"]
    _press_explain(page)
    on = page.evaluate(read)
    assert on["none"] != "none" and on["after"] in ("none", "normal"), on
    assert on["drawn"] == off["drawn"]
    assert page.evaluate(_DRAWING_OVERLAPS, "#params") == []


@pytest.mark.parametrize("size", tuple((width, LAPTOP_H) for width in WIDTHS) + ((390, 844),))
def test_runtime_never_scrolls_sideways(rig, tmp_path, size):
    """The drawings' try-out revision's Task 8 (the controller's polish item g; Task 5's report):
    **Runtime at the laptop widths and a phone's never scrolls sideways**, a run's frame shown
    (signed in, trial 9), the session's details as the page opens and after *session* folds and
    unfolds them: the session's head (session, subject, deployment, ...) and its strip wrap inside
    the window, nothing past its right side."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path, trial_index=9))))
    page = rig.browser_page()
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _sign_in(page)
    page.wait_for_selector("#bar [data-cmd='stop']", state="visible")
    assert page.evaluate(_ACROSS) == []
    assert page.evaluate(_PAST_ITS_PANEL) == []
    page.click("#session-btn")
    _frames_pass(page)
    assert page.evaluate(_ACROSS) == []
    page.click("#session-btn")
    _frames_pass(page)
    assert page.evaluate(_ACROSS) == []
    assert page.evaluate(_PAST_ITS_PANEL) == []


#: **Each word of a node's text broken across lines** (a Range per word, more than one line box).
_WORDS_BROKEN = """(selector) => {
  const broken = [];
  for (const node of document.querySelectorAll(selector)) {
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    for (let text = walker.nextNode(); text; text = walker.nextNode()) {
      const re = /\\S+/g;
      let found;
      while ((found = re.exec(text.data)) !== null) {
        const range = document.createRange();
        range.setStart(text, found.index);
        range.setEnd(text, found.index + found[0].length);
        const lines = new Set(Array.from(range.getClientRects()).map((r) => Math.round(r.top)));
        if (lines.size > 1) { broken.push(found[0]); }
      }
    }
  }
  return broken;
}"""


@pytest.mark.parametrize("size", [(390, 844), (1280, 800)])
def test_the_training_pane_says_not_counting_unbroken(rig, tmp_path, size):
    """The PI's "Don't count them" (TRN-15), as the console says it where the stage's progress
    shows, at a phone's width and a laptop's: **the row reads whole, no word broken across lines**
    (the PI, 2026-11-20: "i hate unpolished elements"), and nothing scrolls sideways."""
    from wl_xcon.link import Bars

    played = _popout_played(tmp_path)
    rows = tuple(dataclasses.replace(row, value="chosen") if row.name == "target_place" else row
                 for row in played.params)
    _show(rig, dataclasses.replace(played, params=rows, phase="running", plan="training",
                                   block="Alone", next_block="Fade-in",
                                   bars=Bars(0, 0, 50, {}, {}, 0, 0, 50, 0.8, 0.5)))
    page = rig.browser_page()
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _sign_in(page)
    page.click('label[for="t-training"]')
    page.wait_for_selector("#rt-train .kv", state="visible")
    _frames_pass(page)
    text = page.inner_text("#rt-train")
    assert "not counting: Target position is chosen" in text, text
    assert "leave the staircase where it is" in text, text
    assert page.evaluate(_WORDS_BROKEN, "#rt-train .kv") == []
    assert page.evaluate(_ACROSS) == []


#: **A select's own width against what its widest option needs** (`flex: none`, `width: auto`, no
#: `max-width`), restored after: `[needs, has, the chosen option's words]`.
_SELECT_FITS = """(id) => {
  const s = document.getElementById(id);
  const has = s.getBoundingClientRect().width;
  const kept = [s.style.maxWidth, s.style.width, s.style.flex];
  s.style.maxWidth = 'none'; s.style.width = 'auto'; s.style.flex = 'none';
  const needs = s.getBoundingClientRect().width;
  [s.style.maxWidth, s.style.width, s.style.flex] = kept;
  return [needs, has, s.options[s.selectedIndex] ? s.options[s.selectedIndex].text : null];
}"""


@pytest.mark.parametrize("size", _DRAWING_SIZES)
def test_runtimes_screen_words_keep_the_pages_padding(rig, tmp_path, size):
    """The fix wave's Fix 2 (the PI's polish rule): **"subject display · no source yet" and
    "replica · V11" stay inside their panels with the page's padding** at every size -- at 1280
    and 1440 the first ran to its panel's edges -- wrapping where they must, nothing past the
    window."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path, trial_index=9))))
    page = rig.browser_page()
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _sign_in(page)
    page.wait_for_selector("#bar [data-cmd='stop']", state="visible")
    _frames_pass(page)
    assert page.evaluate("document.querySelectorAll('.screen').length") >= 1
    assert page.evaluate(_SCREEN_PADDED) == []
    assert page.evaluate(_ACROSS) == []


@pytest.mark.parametrize("size", [(390, 844), (1024, 800)])
def test_the_plan_picker_is_never_cut(rig, tmp_path, size):
    """The whole-build review's M4 (XC-603): **the Runtime plan picker's words are never cut**, at
    a phone's width and a laptop's: its options are short ("plain run", "plan training"), the plain
    run's sentence its option's title (`web.PLAIN_RUN`), so the select is as wide as its widest
    option needs."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path, trial_index=9))))
    page = rig.browser_page()
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _sign_in(page)
    page.wait_for_selector("#bar [data-cmd='stop']", state="visible")
    needs, has, chosen = page.evaluate(_SELECT_FITS, "plan-sel")
    assert chosen == web.PLAIN_RUN_LABEL
    assert page.evaluate("document.querySelector('#plan-sel option').title") == web.PLAIN_RUN
    assert needs <= has + 0.5, (needs, has)
    assert page.evaluate(_ACROSS) == []


#: **What passes the side of its panel in the session's details** (`#session`'s `.glass` panels):
#: each shown node past its panel's left or right side -- the scheduled stop's form past the next
#: run's bar at a phone's width, say.
_PAST_ITS_PANEL = """() => {
  const found = [];
  for (const panel of document.querySelectorAll('#session > .glass')) {
    if (panel.getClientRects().length === 0) { continue; }
    const edge = panel.getBoundingClientRect();
    for (const node of panel.querySelectorAll('*')) {
      const r = node.getBoundingClientRect();
      if (r.width === 0 && r.height === 0) { continue; }
      if (r.right > edge.right + 0.5 || r.left < edge.left - 0.5) {
        found.push((node.id || node.className || node.tagName) + ' past ' + panel.className);
      }
    }
  }
  return found;
}"""


def test_no_box_head_is_cut_on_a_runs_rows(rig, tmp_path):
    """The drawings' try-out revision's Task 8 (the controller's polish item i; Task 7's shots):
    **no box's head line is cut with an ellipsis**. On a pop-out run's own rows past its first
    trial (`_popout_played`: the colors "drawn each trial from its pool", the looks and the
    fixation colors in the rig's words, the set size "set or drawn by its conditions"), at the
    laptop widths and a phone's, every line of both settings tabs opened in turn: each box's head
    wraps inside it, as the status line and a group's head do."""
    _show(rig, _popout_played(tmp_path))
    page = rig.browser_page()
    _sign_in(page)
    found = []
    for width, height in _DRAWING_SIZES:
        page.set_viewport_size({"width": width, "height": height})
        for tab, root in _SETTING_TABS:
            page.click(f'label[for="{tab}"]')
            page.wait_for_selector(f"{root} .box", state="attached")
            for name in page.eval_on_selector_all(f"{root} > .summary .line[data-open]",
                                                  "lines => lines.map((one) => one.getAttribute('data-open'))"):
                page.evaluate("([root, name]) => Array.from(document.querySelectorAll(root + ' > .summary "
                              ".line[data-open]')).find((one) => one.getAttribute('data-open') === name).click()",
                              [root, name])
                _frames_pass(page)
                found += [(width, tab, said) for said in page.evaluate(_HEAD_CUT, root)]
    assert found == []


@pytest.mark.parametrize("size", tuple((width, LAPTOP_H) for width in WIDTHS) + ((390, 844),))
def test_the_bars_end_stays_together_at_its_right(rig, tmp_path, size):
    """The drawings' try-out revision's Task 8 (seen in its top bar's shots at 1280): **the bar's
    end -- *Explanations*, *session* and close -- stays one group on one row, at the bar's right**,
    a run's bar full (signed in, trial 9), at the laptop widths and a phone's: never *session* and
    close wrapped alone onto a row of their own at its left."""
    from wl_xcon.link import decode, encode

    rig.hub.offer(decode(encode(_popout_frame(tmp_path, trial_index=9))))
    page = rig.browser_page()
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _sign_in(page)
    page.wait_for_selector("#bar [data-cmd='stop']", state="visible")
    seen = page.evaluate("""() => {
      const box = (id) => document.getElementById(id).getBoundingClientRect();
      const line = document.querySelector('#bar .barline').getBoundingClientRect();
      const [a, b, c] = ['explain', 'session-btn', 'close'].map(box);
      const mid = (r) => (r.top + r.bottom) / 2;
      return { rows: Math.max(mid(a), mid(b), mid(c)) - Math.min(mid(a), mid(b), mid(c)),
               order: a.right <= b.left && b.right <= c.left, gap: line.right - c.right };
    }""")
    assert seen["rows"] < 4 and seen["order"], seen
    assert 0 <= seen["gap"] < 2, seen


# --- the rig readings build's Task 4: the animal's ID and Nickname on the console -------------

#: **The longest names an animal can have** (the rig readings design §4.2, "Polish"): a folder of
#: 64 letters, the most `service._NAME` takes, whose ID is the same 64 lowercased; and a Nickname of
#: 64 characters with spaces, `animals.NICKNAME_MAX_LEN`.
LONGEST_FOLDER = ("Ziggy" + "Stardust" * 8)[:64]
LONGEST_NICKNAME = ("Ziggy Stardust and the Spiders from Mars, " * 2)[:63] + "Z"

#: **What a long name cuts or overlaps, measured**, for each container a selector names: every
#: shown descendant whose right edge passes the container's, every element whose content is wider
#: than it is (a field's own text excepted, which scrolls inside it), every element showing one of
#: `names` with `text-overflow: ellipsis`, a container past the window's right edge, and the page
#: scrolling across. Each found as `container: tag.class (why)`.
_NAME_OVERRUNS = """([roots, names]) => {
  const found = [];
  const say = (root, node) => root + ': ' + node.tagName.toLowerCase() + '.' +
    (node.getAttribute('class') || '').split(' ').join('.');
  for (const root of roots) {
    const box = document.querySelector(root);
    if (box === null) { found.push(root + ': not on the page'); continue; }
    const edge = box.getBoundingClientRect();
    if (edge.width === 0) { found.push(root + ': not shown'); continue; }
    if (edge.right > window.innerWidth + 0.5) { found.push(root + ': past the window'); }
    for (const node of [box, ...box.querySelectorAll('*')]) {
      const rect = node.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) { continue; }
      if (node !== box && rect.right > edge.right + 0.5) {
        found.push(say(root, node) + ' (right edge ' + Math.round(rect.right - edge.right) + ' px past)');
      }
      const style = getComputedStyle(node);
      if (names.some((name) => node.textContent.includes(name)) && style.textOverflow === 'ellipsis') {
        found.push(say(root, node) + ' (an ellipsis on a name)');
      }
      if (node instanceof SVGElement || ['INPUT', 'SELECT', 'TEXTAREA', 'OPTION'].includes(node.tagName)) { continue; }
      if (node.clientWidth > 0 && node.scrollWidth > node.clientWidth + 1) {
        found.push(say(root, node) + ' (' + node.scrollWidth + ' px of content in ' + node.clientWidth + ')');
      }
    }
  }
  if (document.documentElement.scrollWidth > window.innerWidth) { found.push('the page scrolls across'); }
  return found;
}"""

#: Each pair of the head's cells that overlap, by their boxes.
_HEAD_OVERLAPS = """() => {
  const cells = Array.from(document.querySelectorAll('#head-id > span'));
  const found = [];
  for (let i = 0; i < cells.length; i++) {
    for (let j = i + 1; j < cells.length; j++) {
      const a = cells[i].getBoundingClientRect(), b = cells[j].getBoundingClientRect();
      if (a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5) {
        found.push(cells[i].textContent.slice(0, 20) + ' / ' + cells[j].textContent.slice(0, 20));
      }
    }
  }
  return found;
}"""

#: **The dialog's chosen animal, as shown**: its label's text, and whether the label lies inside
#: the dialog. Its label is an ordinary element since the rig readings review's I1, so
#: `_NAME_OVERRUNS` measures it as it measures every other name; a native select's face it could not.
_CHOSEN_SHOWN = """() => {
  const label = document.querySelector('#dn-subject input:checked').closest('label');
  const box = label.getBoundingClientRect();
  const dialog = document.querySelector('#dlg-new .dialog').getBoundingClientRect();
  return [label.textContent, box.width > 0 && box.left >= dialog.left - 0.5 &&
          box.right <= dialog.right + 0.5];
}"""


#: **Each command-line flag shown in the New session dialog, and those broken across lines**: a
#: line breaks after a hyphen, and the demo line's note read "under --" over "subjects" (the rig
#: readings review's fixes). Measured on the text itself, by a range over each flag, whatever holds
#: it: `[flags shown, flags whose characters lie on more than one line]`.
_FLAGS_BROKEN = """() => {
  const walker = document.createTreeWalker(document.querySelector('#dlg-new .dialog'), NodeFilter.SHOW_TEXT);
  const broken = [];
  let flags = 0;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    for (const match of node.textContent.matchAll(/--[A-Za-z][A-Za-z0-9-]*/g)) {
      const range = document.createRange();
      range.setStart(node, match.index);
      range.setEnd(node, match.index + match[0].length);
      const tops = new Set(Array.from(range.getClientRects()).filter((r) => r.width > 0).map((r) => Math.round(r.top)));
      if (tops.size === 0) { continue; }
      flags += 1;
      if (tops.size > 1) { broken.push(match[0]); }
    }
  }
  return [flags, broken];
}"""

#: Each of the New session dialog's radios and checkboxes not in the page's accent, the color of
#: its *open session* button (the rig readings review's fixes).
_UNACCENTED = """() => {
  const accent = getComputedStyle(document.querySelector('#dn-ok')).backgroundColor;
  return Array.from(document.querySelectorAll('#dlg-new input[type="radio"], #dlg-new input[type="checkbox"]'))
    .filter((input) => getComputedStyle(input).accentColor !== accent)
    .map((input) => (input.id || input.value) + ': ' + getComputedStyle(input).accentColor + ' not ' + accent);
}"""


def _named_frames():
    """The longest names on a running frame, a closed summary, a stranded animal's idle frame and
    an idle frame whose New session dialog can open, each through the wire."""
    from wl_xcon.link import Stranded, decode, encode

    named = dict(subject=LONGEST_FOLDER, nickname=LONGEST_NICKNAME)
    offered = dict(animals=(LONGEST_FOLDER, "nala"), nicknames=((LONGEST_FOLDER, LONGEST_NICKNAME),))
    closed = frame(phase="closed", stop_kind="operator", service=True, **named)
    stranded = (Stranded("2027-01-13_01", LONGEST_FOLDER, 1_700_000_000.0, resumable=True),)
    return tuple(decode(encode(made)) for made in (
        frame(**named), idle(closed=closed), idle(stranded=stranded, **offered), idle(**offered)))


def test_the_longest_names_are_never_cut_or_overlapping(rig):
    """The rig readings design §4.2, "Polish" (the PI: "i hate unpolished elements"): with the
    longest names an animal can have, a 64-letter folder and a 64-character Nickname, no text is cut
    or overlaps and no name takes an ellipsis, at 1024, 1280 and 1440 wide: the head and the
    Configuration pane of a running session, a closed summary's pill, and with no session open the
    stranded banner, the Setup tab, *wl-works sees* (the ID, `subject`) and the New session dialog,
    the long animal chosen; the head's cells overlap no other, and the dialog's chosen animal is
    shown whole, inside the dialog (its radio's label, since the review's I1). Through the wire, in a real browser: run with `WLX_BROWSER=webkit` too, for
    Safari."""
    shown = f"{LONGEST_FOLDER.lower()} ({LONGEST_NICKNAME})"
    names = [LONGEST_FOLDER.lower(), LONGEST_NICKNAME]
    running, closed, stranded, offered = _named_frames()
    page = rig.browser_page()
    _sign_in(page)

    def measured(roots, *checks):
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": LAPTOP_H})
            assert page.evaluate(_NAME_OVERRUNS, [list(roots), names]) == [], (roots, width)
            for check, expected in checks:
                assert page.evaluate(check) == expected, (roots, width, check[:40])

    rig.hub.offer(running)
    page.locator("#head-id", has_text=shown).wait_for()
    animal = page.locator("#head-id > span", has_text="Animal").locator(".v")
    assert animal.text_content() == shown, "the Animal cell, whole"
    measured((".session > .head",), (_HEAD_OVERLAPS, []))
    page.click('label[for="t-setup"]')
    assert page.locator("#setup dd", has_text=LONGEST_NICKNAME).count() == 1
    measured(("#setup", ".session > .head"))

    rig.hub.offer(closed)
    page.click('label[for="t-end"]')
    page.locator("#end-actions", has_text=shown).wait_for()
    measured(("#tp-end > .panel > .top",))

    rig.hub.offer(stranded)
    page.locator("#banners", has_text=f"{shown} left its cage").wait_for()
    page.click('label[for="t-setup"]')
    measured(("#banners", "#setup"))
    page.click('label[for="t-runtime"]')
    measured(("#banners", "#rt-health"))

    rig.hub.offer(offered)
    page.locator("#banners", has_text="no session open").wait_for()
    page.click('[data-cmd="new"]')
    page.check(_ANIMAL.format(LONGEST_FOLDER))
    # The note under the demo box names `--demo-root` and `--subjects`: each kept on one line.
    measured(("#dlg-new", "#dlg-new .dialog", "#dn-subject"), (_CHOSEN_SHOWN, [shown, True]),
             (_FLAGS_BROKEN, [2, []]))


# --- The eye calibration (the eye-calibration block's Task 12; its design §8, §10 and §13) -------

from wl_xcon.link import EyeDot, EyeFrame, EyeLogRow, GazeNow, ParamRow  # noqa: E402
from wl_xcon.serve import ByHandSignal  # noqa: E402

#: **The block's 19 dots** (the design's §10, as corrected: 19 dots and 95 holds): the center, six
#: at 5°, eight at 10° and four at 14° on the diagonals, each needing five good holds.
EYE_DOTS = ((0.0, 0.0), *((round(5 * math.cos(math.radians(a)), 2),
                           round(5 * math.sin(math.radians(a)), 2)) for a in range(0, 360, 60)),
            *((round(10 * math.cos(math.radians(a)), 2), round(10 * math.sin(math.radians(a)), 2))
              for a in range(0, 360, 45)),
            (-14.0, 10.0), (14.0, 10.0), (-14.0, -10.0), (14.0, -10.0))
#: **The longest words the eye screens carry**: the longest shift reason drift gives, and a warning.
LONGEST_SHIFT_WHY = ("the dots are being run again against the map in force, which does not move "
                     "under them until they are over")
LONGEST_WARNING = ("the right eye's map is only fair and the left eye's is poor, so the tasks use "
                   "the right eye alone until the calibration is run again; " * 2).strip()


class _EyeRig(_BoxRig):
    """The rig PC's own page with a mark endpoint, so the calibration key can be sent."""

    def __init__(self, browser) -> None:
        super().__init__(browser)
        self.hub._marks = True


@pytest.fixture
def eyes():
    with browser() as launched:
        made = _EyeRig(launched)
        try:
            yield made
        finally:
            made.close()


def _eye_dots(done: int = 0, current: int | None = None, aside: dict | None = None) -> tuple:
    """The 19 dots, the first `done` done, the one at `current` part held, `aside` by index the
    reason a dot is set aside."""
    made = []
    for index, (x, y) in enumerate(EYE_DOTS):
        closed = (aside or {}).get(index, "done" if index < done else "")
        held = 5 if closed == "done" else 3 if index == current else 0
        made.append(EyeDot(x, y, held, held if closed == "done" else max(0, held - 1), 5, closed))
    return tuple(made)


def _eye_settings_held() -> tuple:
    from wl_xcon import calblock, drift

    return tuple((item.name, getattr(settings, item.name))
                 for settings in (calblock.Settings(), drift.Settings())
                 for item in dataclasses.fields(settings))


def _eye_frame(**over) -> EyeFrame:
    fields = dict(version=7, shift_left=(0.75, -0.27), shift_right=(0.68, -0.31),
                  quality_left="good", quality_right="fair", used="both", awaiting="",
                  drift_used=(0.31, -0.12), drift_left=(0.33, -0.1), drift_right=(0.29, -0.14),
                  drift_count=10, drift_over=10, drift_measured=True, drift_warning=True,
                  calibrated_at=frame().wall_at - 3600, settings=_eye_settings_held(),
                  log=(EyeLogRow(frame().wall_at - 60, 318, "shift", (0.27, -0.16), (0.24, -0.18),
                                 "Box Op (box, unverified)", 6, 7),
                       EyeLogRow(frame().wall_at - 900, 203, "shift", (0.08, -0.05), (0.1, -0.07),
                                 "rig, automatic", 5, 6),
                       EyeLogRow(frame().wall_at - 3600, None, "calibrated", None, None,
                                 "the block", 2, 3)))
    fields.update(over)
    return EyeFrame(**fields)


def _calibrating(**over) -> EyeFrame:
    fields = dict(dots=_eye_dots(done=6, current=7, aside={17: "out of the tracker's reach"}),
                  current=EYE_DOTS[7], miss_left=0.21, miss_right=0.74, start_left=1.32,
                  start_right=1.41, kind_left="second_order", kind_right="affine",
                  affine_left=0.38, affine_right=0.74, second_left=0.21, second_right=None,
                  seconds=372.0, rewards=51, ml=2.55, by_key=4, set_aside=1, shift_why=
                  "the calibration block is running, and its map is shifted on its own center")
    fields.update(over)
    return _eye_frame(**fields)


def _poor_eye(**over) -> EyeFrame:
    aside = {15: "never held", 16: "never held", 18: "out of the tracker's reach"}
    # Each eye off by its miss toward a direction of its own, so the arrows can be checked.
    per_dot = tuple((x, y, 0.1 + 0.02 * index, x + (0.1 + 0.02 * index) * 0.6,
                     y - (0.1 + 0.02 * index) * 0.8)
                    for index, (x, y) in enumerate(EYE_DOTS) if index not in aside)
    fields = dict(dots=_eye_dots(done=19, aside=aside), awaiting="choice", quality_left="good",
                  quality_right="poor", used="left", miss_left=0.21, miss_right=1.42,
                  kind_left="second_order", kind_right="second_order", affine_left=0.3,
                  affine_right=0.93, second_left=0.21, second_right=1.42,
                  per_dot_left=per_dot,
                  per_dot_right=tuple((x, y, miss * 6, x - miss * 6, y)
                                      for x, y, miss, _, _ in per_dot),
                  choices=(("repeat", "", "Shows the missing and worst dots again, then judges "
                                          "the map again."),
                           ("simpler", "left", "The straight-line map, which needs fewer dots. "
                                               "Left eye off by about 0.30°: good; right eye off "
                                               "by about 0.93°: fair."),
                           ("last", "both", "Shifted to today's center and scored on today's dots. "
                                            "Left eye off by about 0.25°: good; right eye off by "
                                            "about 0.41°: good."),
                           ("anyway", "left", "Keeps today's maps as they are.")),
                  seconds=410.0, rewards=88, ml=4.4, set_aside=3)
    fields.update(over)
    return _eye_frame(**fields)


def _eye_telemetry(eye: EyeFrame, *, long: bool = True, **over):
    """A running frame of the calibration task carrying `eye`, with the longest animal name and
    a long warning where `long`."""
    from wl_xcon.link import WarningRow

    fields = dict(eye=eye, params=(
        ParamRow("cal_hold", "s", 0.0, 10.0, 0.6, False),
        ParamRow("reward_calibration", "mL", 0.0, 0.4, 0.05, True),
        ParamRow("target_size", "deg", 0.0, None, 0.3, False),
        ParamRow("target_luminance", "cd/m2", 0.0, 80.0, 40.0, False),
        ParamRow("fix_acquisition", "s", 0.0, None, 4.0, False),
        ParamRow("lost_for", "s", 0.0, None, 2.0, False)))
    if long:
        fields.update(subject=LONGEST_FOLDER, nickname=LONGEST_NICKNAME, warnings=(
            WarningRow("EYE_FAIR", LONGEST_WARNING, (), None, None),))
    fields.update(over)
    return frame(**fields)


def _eye_open(rig, telemetry) -> None:
    rig.hub.offer(telemetry)
    rig.page.goto(rig.url)
    rig.page.wait_for_selector("#eye-tab .cal")


def _sent(rig, kind):
    return [one for one in rig.dispatch.seen if isinstance(one, kind)]


def test_the_eye_calibration_tab_shows_the_choosers_counts(eyes):
    """The design's §10, as corrected: a block begins at 0 of 19 dots and 0 of 95 holds, its tab
    opened by itself; the next frame's counts replace them; a dot out of the tracker's reach is
    drawn hollow, named on the field, and named apart under it by its place."""
    _eye_open(eyes, _eye_telemetry(_calibrating(dots=_eye_dots(), current=EYE_DOTS[0],
                                                set_aside=0, miss_left=None, miss_right=None,
                                                start_left=None, start_right=None), long=False))
    page = eyes.page
    assert page.is_checked("#t-eye") and page.is_visible("#tp-eye")
    assert page.inner_text("#eye-tab .counts") == "0 of 19 dots done · 0 of 95 holds"
    eyes.hub.offer(_eye_telemetry(_calibrating(), long=False))
    page.wait_for_function(
        "() => document.querySelector('#eye-tab .counts').textContent.includes('of 95 holds') && "
        "!document.querySelector('#eye-tab .counts').textContent.startsWith('0 of')")
    # Each dot counts the eye with fewer good holds (§2, §10): the dot up now is 3 left, 2 right.
    assert page.inner_text("#eye-tab .counts") == "6 of 19 dots done · 32 of 95 holds"
    hollow = page.locator("#eye-tab .field-wrap circle.hollow")
    assert hollow.count() == 1
    assert "out of the tracker's reach" in hollow.first.inner_html()
    assert page.locator("#eye-tab .field-wrap text.named").all_text_contents() == ["out of reach"]
    assert page.inner_text("#eye-tab .aside-dots") == "Out of the tracker's reach: 14° left, 10° down"


def test_the_live_eye_marks_follow_the_gaze(eyes):
    """The design's §10, "live eye marks": each `gaze` event places each eye's mark on the field at
    its degrees, hides an eye with no position, and fills the hold's bar, "held 0.4 of 0.6 s"."""
    _eye_open(eyes, _eye_telemetry(_calibrating(), long=False))
    page = eyes.page
    eyes.hub.offer_gaze(GazeNow((5.0, 5.0), None, (5.0, 5.0), "left", 0.4, frame().wall_at))
    page.wait_for_function("() => document.getElementById('gz-l').getAttribute('visibility') "
                           "=== 'visible'")
    placed = page.evaluate("""() => {
      const svg = document.querySelector('#eye-tab svg[data-ppd]');
      const ppd = Number(svg.dataset.ppd), cx = Number(svg.dataset.cx), cy = Number(svg.dataset.cy);
      return [document.getElementById('gz-l').getAttribute('transform'), cx + 5 * ppd, cy - 5 * ppd,
              document.getElementById('gz-r').getAttribute('visibility')];
    }""")
    assert placed[0] == f"translate({placed[1]:.1f} {placed[2]:.1f})" and placed[3] == "hidden"
    assert page.inner_text("#hold-said") == "held 0.4 of 0.6 s"
    width = page.evaluate("() => document.getElementById('hold-fill').style.width")
    assert width == "66.7%"


def test_a_poor_result_opens_with_its_reasons_and_four_choices(eyes):
    """The design's §7 and §10: a poor result opens on its reasons -- the poor eye's miss, the dots
    never held and out of reach by their places, the good eye -- and four choices, each saying which
    eyes the tasks would use; a click sends that choice as an `eye` command. Either eye's misses are
    shown at a time, and the one chosen stays across frames."""
    from wl_xcon.link import EyeCommand

    _eye_open(eyes, _eye_telemetry(_poor_eye(), long=False))
    page = eyes.page
    banner = page.inner_text("#eye-tab .eyepoor")
    for said in ("CALIBRATION IS POOR", "The right eye's map is off by about 1.4° on average.",
                 "2 dots were never held: 14° left, 10° up; 14° right, 10° up.",
                 "1 dot was out of the tracker's reach: 14° right, 10° down.",
                 "The left eye's map is good."):
        assert said.lower() in banner.lower(), said
    options = page.locator("#eye-tab .opt")
    assert options.count() == 4
    uses = [" ".join(options.nth(index).locator(".then").inner_text().split())
            for index in range(4)]
    assert uses == ["tasks use decided after the repeat", "tasks use L the left eye alone",
                    "tasks use L R both, averaged", "tasks use L the left eye alone"]
    assert page.get_attribute("#errs", "data-eye") == "l"
    page.click('#eye-tab [data-show="r"]')
    assert page.get_attribute("#errs", "data-eye") == "r"
    eyes.hub.offer(_eye_telemetry(_poor_eye(miss_right=1.62), long=False))
    page.wait_for_function("() => document.getElementById('eye-tab').textContent.includes('1.6°') "
                           "&& document.querySelector('#eye-tab .eyecard[data-eye=right] .big')"
                           ".textContent === '1.6°'")
    assert page.get_attribute("#errs", "data-eye") == "r", "the eye chosen stays across frames"
    for choice, label in (("simpler", "Use simpler map"), ("last", "Use last session's")):
        page.click(f'#eye-tab [data-choice="{choice}"]')
        eyes.wait_for(lambda: any(one.choice == choice for one in _sent(eyes, EyeCommand)))
        assert page.inner_text(f'#eye-tab [data-choice="{choice}"]') == label
    sent = _sent(eyes, EyeCommand)
    assert [(one.act, one.choice) for one in sent] == [("choose", "simpler"), ("choose", "last")]
    assert all(one.by.name == "Box Op" for one in sent)


def test_the_drift_strip_stands_above_every_tab(eyes):
    """The design's §8 and §10: on every tab the drift strip stands above the tabs and says how far
    the gaze in use is off and over how many fixations, past the warning; each eye's correction
    since calibration across, up and in all; the eyes in use; when calibrated; and the map's
    version. Its log opens on *Show log*, newest first, and stays open across frames."""
    eyes.hub.offer(_eye_telemetry(_eye_frame(), long=False))
    page = eyes.page
    page.goto(eyes.url)
    page.wait_for_selector("#drift .driftline")
    for tab in ("t-eye", "t-runtime", "t-task", "t-training", "t-setup", "t-warn", "t-end"):
        page.click(f'label[for="{tab}"]')
        assert page.is_visible("#drift .driftline"), tab
        strip = page.locator("#drift").bounding_box()
        tabs = page.locator(".tabs").bounding_box()
        assert strip["y"] + strip["height"] <= tabs["y"], tab
    said = page.inner_text("#drift").replace("\n", " ")
    for part in ("GAZE IS OFF BY", "0.33°", "PAST 0.30°",
                 "middle of the last 10 central fixations, of 10",
                 "CORRECTED SINCE CALIBRATION", "0.75° right", "0.27° down", "0.80° in all",
                 "0.68° right", "0.31° down", "0.75° in all", "EYES IN USE", "both, averaged",
                 f"calibrated {web._wall_minute(frame().wall_at - 3600)} · map 7"):
        assert part.lower() in said.lower(), part
    assert not page.is_visible("#eye-log")
    page.click("#eye-log-btn")
    assert page.is_visible("#eye-log")
    # A frame that changes the strip alone, so its log is put back by the strip's own swap.
    eyes.hub.offer(_eye_telemetry(_eye_frame(drift_count=9), long=False))
    page.wait_for_function("() => document.getElementById('drift').textContent.includes('last 9')")
    assert page.is_visible("#eye-log") and page.inner_text("#eye-log-btn") == "Hide log"
    rows = page.locator("#eye-log tbody tr")
    assert rows.count() == 3 and "6 → 7" in rows.first.inner_text()


def test_key_a_sends_by_hand_only_outside_a_text_box(eyes):
    """The design's §2: the A key presses the calibration key while its button stands, once a
    press: held down, its repeats send nothing more. In the mark's note, or a setting's box, A types
    an a and sends nothing."""
    _eye_open(eyes, _eye_telemetry(_calibrating(), long=False))
    page = eyes.page
    page.click("body", position={"x": 5, "y": 5})
    page.keyboard.down("a")
    for _ in range(5):
        page.keyboard.down("a")
    page.keyboard.up("a")
    eyes.wait_for(lambda: len(_sent(eyes, ByHandSignal)) == 1)
    time.sleep(0.3)
    assert len(_sent(eyes, ByHandSignal)) == 1
    page.click('#eye-tab [data-cmd="by_hand"]')
    eyes.wait_for(lambda: len(_sent(eyes, ByHandSignal)) == 2)
    page.evaluate("() => { document.getElementById('mark-form').hidden = false; }")
    page.fill("#mark-note", "")
    page.focus("#mark-note")
    page.keyboard.type("aaa")
    assert page.input_value("#mark-note") == "aaa"
    page.click('label[for="t-eye"]')
    box = '#eye-settings input[data-eye-set="holds_per_dot"]'
    page.fill(box, "")
    page.focus(box)
    page.keyboard.type("a")
    time.sleep(0.3)
    assert len(_sent(eyes, ByHandSignal)) == 2
    assert page.input_value(box) == "a"


def test_a_calibration_setting_is_sent_by_enter(eyes):
    """The design's §13: a block's setting typed and sent by Enter goes as an `eye` command's
    `set`; the calibration task's own as any task's setting does; a word that is no number is not
    sent, and the page says so."""
    from wl_xcon.link import EyeCommand, SetParameter

    _eye_open(eyes, _eye_telemetry(_calibrating(), long=False))
    page = eyes.page
    page.click('label[for="t-eye"]')
    # First, before any answer could overwrite what the page says.
    page.fill('#eye-settings input[data-eye-set="window_deg"]', "wide")
    page.press('#eye-settings input[data-eye-set="window_deg"]', "Enter")
    page.wait_for_function("() => document.getElementById('sent').textContent.includes('not sent')")
    page.fill('#eye-settings input[data-eye-set="holds_per_dot"]', "6")
    page.press('#eye-settings input[data-eye-set="holds_per_dot"]', "Enter")
    eyes.wait_for(lambda: _sent(eyes, EyeCommand))
    assert [(one.act, one.name, one.value) for one in _sent(eyes, EyeCommand)] == [
        ("set", "holds_per_dot", 6.0)]
    page.fill('#eye-settings input[data-task-set="cal_hold"]', "0.8")
    page.press('#eye-settings input[data-task-set="cal_hold"]', "Enter")
    eyes.wait_for(lambda: _sent(eyes, SetParameter))
    assert [(one.name, one.value) for one in _sent(eyes, SetParameter)] == [("cal_hold", 0.8)]
    assert len(_sent(eyes, EyeCommand)) == 1, "the word was never sent"


#: **What on the eye screens is cut or overlaps** (the PI, 2026-11-20: "i hate unpolished
#: elements"): in each region given, every shown element whose content is wider than its box
#: (cut, or spilling out), every one past its panel's edge, and every two neighbors in a row of words, buttons
#: or cells that overlap; and the page scrolling across.
_EYE_UNPOLISHED = """(roots) => {
  const found = [];
  const shown = (node) => { const r = node.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const name = (node) => node.tagName.toLowerCase() + '.' + (node.getAttribute('class') || '').split(' ').join('.') +
    ' "' + (node.textContent || '').trim().slice(0, 40) + '"';
  for (const root of roots) {
    for (const node of document.querySelectorAll(root + ' *')) {
      if (!shown(node) || node.closest('svg') && node.tagName.toLowerCase() !== 'svg') { continue; }
      if (!['INPUT', 'SELECT', 'TEXTAREA'].includes(node.tagName) && node.tagName.toLowerCase() !== 'svg' &&
          node.scrollWidth > node.clientWidth + 1 && node.clientWidth > 0) {
        found.push('cut: ' + name(node) + ' ' + node.scrollWidth + ' in ' + node.clientWidth);
      }
      const panel = node.closest('.panel, .driftline, .elogp, .banner');
      if (panel && panel !== node) {
        const r = node.getBoundingClientRect(), p = panel.getBoundingClientRect();
        if (r.right > p.right + 0.5 || r.left < p.left - 0.5) {
          found.push('past its panel: ' + name(node) + ' by ' + Math.round(Math.max(r.right - p.right, p.left - r.left)));
        }
      }
    }
    for (const row of document.querySelectorAll(root + ' .top, ' + root + ' .driftline, ' + root + ' .acts, ' +
                                                 root + ' .net, ' + root + ' .opt, ' + root + ' .erow, ' +
                                                 root + ' .holdline, ' + root + ' .doneline, ' + root + ' .key, ' +
                                                 root + ' .two, ' + root + ' .eyes2, ' + root + ' .calcols, ' +
                                                 root + ' .poorcols, ' + root + ' .qual, ' + root + ' .maps, ' +
                                                 root + ' .cells, ' + root + ' .ends')) {
      const kids = Array.from(row.children).filter(shown);
      for (let i = 0; i < kids.length; i++) {
        for (let j = i + 1; j < kids.length; j++) {
          const a = kids[i].getBoundingClientRect(), b = kids[j].getBoundingClientRect();
          const w = Math.min(a.right, b.right) - Math.max(a.left, b.left);
          const h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
          if (w > 0.5 && h > 0.5) { found.push('overlap in ' + name(row) + ': ' + name(kids[i]) + ' and ' + name(kids[j])); }
        }
      }
    }
  }
  // On the field: no word over another, or over a dot it does not belong to (its own dot's marks
  // are the ones in its group, `g.dot`).
  for (const svg of document.querySelectorAll('#eye-tab .field-wrap svg')) {
    const words = Array.from(svg.querySelectorAll('text')).filter((t) => !t.closest('.gz'));
    const marks = Array.from(svg.querySelectorAll('circle, path.seg')).filter((c) => !c.closest('.gz'));
    const boxes = words.map((t) => t.getBoundingClientRect());
    const over = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5 &&
      Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5;
    for (let i = 0; i < words.length; i++) {
      for (let j = i + 1; j < words.length; j++) {
        if (over(boxes[i], boxes[j])) { found.push('field words overlap: ' + words[i].textContent + ' / ' + words[j].textContent); }
      }
      const group = words[i].closest('g.dot');
      for (const mark of marks) {
        if (group && mark.closest('g.dot') === group) { continue; }
        if (over(boxes[i], mark.getBoundingClientRect())) {
          found.push('field word over a dot: ' + words[i].textContent);
          break;
        }
      }
    }
  }
  // Hairline gray is for rules only, never text (the lab's colors): no word drawn in it.
  for (const root of roots) {
    for (const node of document.querySelectorAll(root + ', ' + root + ' *')) {
      const own = Array.from(node.childNodes).some((c) => c.nodeType === 3 && c.textContent.trim());
      if (!own || !shown(node)) { continue; }
      const style = getComputedStyle(node);
      const ink = node.closest('svg') ? style.fill : style.color;
      if (ink.replace(/ /g, '') === 'rgb(136,148,166)') { found.push('hairline gray as text: ' + name(node)); }
    }
  }
  if (document.documentElement.scrollWidth > window.innerWidth) { found.push('the page scrolls across'); }
  return found;
}"""

#: **The three screens of the design's §10**, the poor one with each eye's misses shown, each a
#: frame and the tab it is seen on, and whether
#: the drift strip's log is open.
EYE_SCREENS = (("calibrating", "t-eye", False), ("poor", "t-eye", False),
               ("poor-right", "t-eye", False), ("drift", "t-runtime", True))


def _eye_screen(kind: str):
    if kind == "calibrating":
        return _eye_telemetry(_calibrating())
    if kind in ("poor", "poor-right"):
        return _eye_telemetry(_poor_eye())
    return _eye_telemetry(_eye_frame(shift_why=LONGEST_SHIFT_WHY, rerun_suggested=True,
                                     automatic=True))


def test_nothing_is_cut_or_overlapping(eyes, tmp_path):
    """The PI's rule (2026-11-20): nothing on a shown screen is cut, overlaps or is unpolished. The
    three screens -- the block running, a poor result (each eye's misses), drift during a task with
    its log open --
    at 1024, 1280 and 1440 px, dark and light, with the longest animal name, reason and warning:
    the session's head with that name, the banners, the drift strip, the tab and its settings each
    inside their panels, every row of words, buttons and cells clear of its neighbors, no word in
    hairline gray, and the page never scrolling across. Each screen is shot, into
    `WLX_EYE_SHOTS` where that names a folder (the PI's screenshots), else the test's own."""
    import os
    from pathlib import Path

    shots = Path(os.environ.get("WLX_EYE_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    page = eyes.page
    found = {}
    for kind, tab, log in EYE_SCREENS:
        eyes.hub.offer(_eye_screen(kind))
        for scheme in ("dark", "light"):
            page.emulate_media(color_scheme=scheme)
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": LAPTOP_H})
                page.goto(eyes.url)
                page.wait_for_selector("#drift .driftline")
                page.click(f'label[for="{tab}"]')
                if log:
                    page.click("#eye-log-btn")
                if kind == "poor-right":
                    page.click('#eye-tab [data-show="r"]')
                page.evaluate("() => document.fonts.ready")
                where = f"{kind} {scheme} {width}"
                found[where] = page.evaluate(
                    _EYE_UNPOLISHED, ["#head-id", "#banners", "#drift"]
                    + (["#eye-tab", "#eye-settings"] if tab == "t-eye" else []))
                if width in (1280, 1024):
                    page.screenshot(path=str(shots / f"eye-{kind}-{scheme}-{width}.png"),
                                    full_page=True)
    assert {where: said for where, said in found.items() if said} == {}


def test_a_session_without_gaze_shows_no_eye_calibration(eyes):
    """No gaze, no eye frame: neither the drift strip nor the Eye calibration tab is shown, and the
    Runtime tab is the one open; the frame that brings an eye shows both. Run in WebKit too, for
    Safari's `:has`."""
    eyes.hub.offer(frame())
    page = eyes.page
    page.goto(eyes.url)
    page.wait_for_selector('label[for="t-runtime"]')
    assert not page.is_visible('label[for="t-eye"]') and not page.is_visible("#drift")
    assert page.is_checked("#t-runtime")
    eyes.hub.offer(_eye_telemetry(_eye_frame(), long=False))
    page.wait_for_selector("#drift .driftline")
    assert page.is_visible('label[for="t-eye"]') and page.is_visible("#drift")
    # Its tab open, then a frame without gaze: never a blank panel left showing.
    page.click('label[for="t-eye"]')
    eyes.hub.offer(frame(trial_index=3))
    page.wait_for_function("() => !document.getElementById('eye-tab').firstElementChild")
    assert page.is_checked("#t-runtime") and page.is_visible("#tp-runtime")


def test_the_poor_result_draws_each_eyes_miss_toward_where_the_map_puts_the_gaze(eyes):
    """The approved mock-up (the PI, 2026-12-13): on a poor result, an arrow per dot per eye, from
    the dot toward where the map puts the gaze there, drawn `web._MISS_DRAWN` times longer, in the
    eye's own color -- left sky, right violet -- one eye at a time, and the key drawn as the field
    draws the eye shown."""
    _eye_open(eyes, _eye_telemetry(_poor_eye(), long=False))
    page = eyes.page
    poor = _poor_eye()
    drawn = page.evaluate("""() => {
      const svg = document.querySelector('#errs svg');
      const shown = (n) => getComputedStyle(n).display !== 'none';
      const arrows = (eye) => Array.from(svg.querySelectorAll('g.miss.' + eye)).map((g) => ({
        d: g.querySelector('path.ray').getAttribute('d'), shown: shown(g),
        ink: getComputedStyle(g.querySelector('path.ray')).stroke,
        cut: g.classList.contains('cut'), bar: Boolean(g.querySelector('path.cap')),
        disc: Boolean(g.querySelector('circle'))}));
      const key = (eye) => { const g = document.querySelector('#errs-key g.miss.' + eye);
        return {shown: shown(g), ink: getComputedStyle(g.querySelector('path.ray')).stroke}; };
      return {ppd: Number(svg.dataset.ppd), cx: Number(svg.dataset.cx), cy: Number(svg.dataset.cy),
              l: arrows('l'), r: arrows('r'), kl: key('l'), kr: key('r')};
    }""")
    sky, violet = "rgb(103, 178, 234)", "rgb(69, 45, 129)"
    assert len(drawn["l"]) == len(poor.per_dot_left) == 16
    assert len(drawn["r"]) == len(poor.per_dot_right) == 16
    assert all(one["shown"] and one["ink"] == sky for one in drawn["l"])
    assert not any(one["shown"] for one in drawn["r"]) and all(one["ink"] == violet
                                                               for one in drawn["r"])
    assert drawn["kl"] == {"shown": True, "ink": sky} and not drawn["kr"]["shown"]
    ppd, cx, cy = drawn["ppd"], drawn["cx"], drawn["cy"]
    for eye, rows in (("l", poor.per_dot_left), ("r", poor.per_dot_right)):
        for one, (x, y, miss, gx, gy) in zip(drawn[eye], rows):
            start, end = one["d"][1:].split("L")
            x0, y0 = (float(v) for v in start.split())
            x1, y1 = (float(v) for v in end.split())
            assert (x0, y0) == (pytest.approx(cx + x * ppd, abs=0.06),
                                pytest.approx(cy - y * ppd, abs=0.06))
            dx, dy = (gx - x) * web._MISS_DRAWN, (gy - y) * web._MISS_DRAWN
            longest = math.hypot(dx, dy)
            cut = longest > web._MISS_LONGEST
            # Cut at the longest drawn, it ends in a bar across it and no disc; else in a disc.
            assert (one["cut"], one["bar"], one["disc"]) == (cut, cut, not cut), (eye, x, y)
            if cut:
                dx, dy = dx * web._MISS_LONGEST / longest, dy * web._MISS_LONGEST / longest
            # Right on the field is right on the screen, and up is up.
            assert (x1 - x0, y1 - y0) == (pytest.approx(dx * ppd, abs=0.15),
                                          pytest.approx(-dy * ppd, abs=0.15)), (eye, x, y)
    cuts = [one["cut"] for one in drawn["l"] + drawn["r"]]
    assert any(cuts) and not all(cuts), "the fixture draws both kinds"
    assert page.get_attribute("#errs svg", "aria-label") == web.MISS_SAID
    key = page.inner_text("#errs-key")
    assert "drawn 4 times longer, at most 3° on the field" in key and "a longer miss, cut at 3°" in key
    page.click('#eye-tab [data-show="r"]')
    assert page.evaluate("""() => [
      getComputedStyle(document.querySelector('#errs g.miss.r')).display !== 'none',
      getComputedStyle(document.querySelector('#errs g.miss.l')).display === 'none',
      getComputedStyle(document.querySelector('#errs-key g.miss.r')).display !== 'none',
      getComputedStyle(document.querySelector('#errs-key g.miss.l')).display === 'none']""") == [
        True, True, True, True]


def test_a_switch_in_the_settings_turns_with_its_frame_while_it_has_focus(eyes):
    """Chromium focuses a button on a click, which Safari does not: the settings panel is held from
    frames only while a text box in it has focus, so the early-stop switch clicked, and still
    focused, shows the frame that turned it. A box being typed in is still never written over."""
    from wl_xcon.link import EyeCommand

    _eye_open(eyes, _eye_telemetry(_calibrating(), long=False))
    page = eyes.page
    switch = '#eye-settings button[data-name="early"]'
    assert page.get_attribute(switch, "aria-checked") == "true"
    page.click(switch)
    eyes.wait_for(lambda: _sent(eyes, EyeCommand))
    assert [(one.act, one.name, one.value) for one in _sent(eyes, EyeCommand)] == [
        ("set", "early", "off")]
    assert page.evaluate(f"() => document.activeElement === document.querySelector('{switch}')")
    turned = tuple((name, False if name == "early" else value)
                   for name, value in _eye_settings_held())
    eyes.hub.offer(_eye_telemetry(_calibrating(settings=turned), long=False))
    page.wait_for_function(f"() => document.querySelector('{switch}')"
                           f".getAttribute('aria-checked') === 'false'")
    assert page.inner_text(switch) == "off"
    box = '#eye-settings input[data-eye-set="window_deg"]'
    page.fill(box, "5")
    eyes.hub.offer(_eye_telemetry(_calibrating(settings=_eye_settings_held(), seconds=999.0),
                                  long=False))
    page.wait_for_function("() => document.getElementById('eye-tab').textContent.includes('16:39')")
    assert page.input_value(box) == "5" and page.get_attribute(switch, "aria-checked") == "false"


def test_every_miss_drawn_stays_inside_the_field(eyes):
    """The longest miss drawn, from the outermost dot, and the bar that ends it, stay inside the
    poor screen's grid -- the field's degrees, not its margin of labels -- with half a degree to
    spare, for either eye. Each eye is measured while it is the one shown: a hidden mark has no box
    (Chrome 161 gives it an empty one at the corner)."""
    _eye_open(eyes, _eye_telemetry(_poor_eye(), long=False))
    page = eyes.page
    for eye in ("l", "r"):
        page.click(f'#eye-tab [data-show="{eye}"]')
        drawn, room = page.evaluate("""(eye) => {
          const svg = document.querySelector('#errs svg');
          const ppd = Number(svg.dataset.ppd), cx = Number(svg.dataset.cx), cy = Number(svg.dataset.cy);
          const half = cx - 40;  // the grid runs from the 40-unit margin to its mirror
          const boxes = Array.from(svg.querySelectorAll(`g.miss.${eye}`)).map((g) => g.getBBox());
          return [boxes.filter((b) => b.width > 0 && b.height > 0).length,
                  Math.min(...boxes.map((b) => Math.min(
                    b.x - (cx - half), (cx + half) - (b.x + b.width), b.y - (cy - half),
                    (cy + half) - (b.y + b.height)) / ppd))];
        }""", eye)
        assert drawn == len(_poor_eye().per_dot_left), (eye, drawn)
        assert room >= 0.5, (eye, room)


# --- the paradigms build's Task 9: titles, the Config select, the changed-from mark -------------

#: The offered tasks' titles as the rig reads them (`offered_titles`, `(file, name, title)`): one
#: titled and named, one declaring neither.
_TITLES = (("planned.py", "planned", "Planned search"), ("fixation_detection.py", "", ""))
#: **The longest fixture title** the polish test measures (the Config select's widest option is
#: still *None*'s sentence, `web.NO_CONFIG`, which every rig offers).
LONGEST_CONFIG_TITLE = "A gentle start for a new animal"


def _offered_configs():
    """The two configs the planned task's pre-flight offers, each setting with what the page shows
    it by (`ConfigRow.params`: the loaded task's label, unit, limits, step), as `_start_offers`
    fills them."""
    from wl_xcon.link import ConfigRow, ConfigSetting

    hold = ConfigSetting("fix_hold", "Target hold", "s", 0.1, 1.0, 0.05)
    return (
        ConfigRow("standard", "Standard", "the pop-out as designed", "sha256:1",
                  {"fix_hold": 0.5, "target_x": 10.0, "look": "Ring"},
                  (hold, ConfigSetting("target_x", "Target's distance across from the fixation "
                                       "point", "deg", -20.0, 20.0, 0.5),
                   ConfigSetting("look", "Fixation look"))),
        ConfigRow("gentle_start", LONGEST_CONFIG_TITLE, "for an animal's first weeks with the task",
                  "sha256:2", {"fix_hold": 0.25, "fade_in_step": 0.05},
                  (hold, ConfigSetting("fade_in_step", "Fade-in step", "fraction", 0.01, 0.5, 0.05,
                                       percent=True))),
    )


def _configs_of(taken="train", *, preflight=None, **over):
    """A between-runs frame offering the one task, its pre-flight taken for `taken`, offering the
    two configs (`_offered_configs`) and whatever `preflight` adds."""
    fields = dict(task="planned.py", items=PASSING, plan=taken, plans=("train", "test"),
                  configs=_offered_configs())
    fields.update(preflight or {})
    shown = Preflight(**fields)
    return _between_runs(offered_tasks=ONE_TASK, offered_titles=_TITLES[:1], preflight=shown,
                         **over)


def _starts(rig) -> list:
    return [seen for seen in rig.dispatch.seen if isinstance(seen, StartRun)]


def _configs_shown(rig, page, **over):
    """The one-task rig's first run offered with its plan preselected (`_preselected`), then the
    pre-flight for it offering the configs."""
    _preselected(rig, page)
    rig.hub.offer(_configs_of(**over))
    page.locator("#config-sel option").nth(2).wait_for(state="attached")


STANDARD_VALUES = {"fix_hold": 0.5, "target_x": 10, "look": "Ring"}


def test_the_task_picker_shows_titles_and_sends_file_names(rig):
    """The paradigms design §5.8: each offered task's title with its declared name beside it, a
    file declaring none by its file name alone; choosing one by its words takes the pre-flight of
    its file, as before, so the rig's `_task` and `_folder_name` are unchanged."""
    rig.hub.offer(_between_runs(offered_titles=_TITLES))
    page = rig.browser_page()
    _sign_in(page)
    page.locator("#task-sel option", has_text="Planned search").wait_for(state="attached")

    said = page.eval_on_selector_all("#task-sel option", "os => os.map((o) => [o.value, o.text])")
    page.select_option("#task-sel", label="Planned search · planned")
    rig.wait_for(lambda: _checks(rig))

    assert said == [["fixation_detection.py", "fixation_detection.py"],
                    ["planned.py", "Planned search · planned"]]
    assert [(check.task, check.plan) for check in _checks(rig)] == [("planned.py", None)]


def test_none_is_first_and_starts_with_the_tasks_own_values(rig):
    """§5.8: the Config select's first option is *None: the task's own starting values*, chosen
    until a person picks another; the Task parameters tab shows no config's values, and *start run*
    sends the task's own values (none) and names no config."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _configs_shown(rig, page)

    options = page.eval_on_selector_all("#config-sel option", "os => os.map((o) => [o.value, o.text])")
    chosen = page.evaluate('document.getElementById("config-sel").value')
    page.click('label[for="t-task"]')
    pane_hidden = page.evaluate('document.getElementById("start-pane").hidden')
    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: _starts(rig))

    (start,) = _starts(rig)
    assert options == [["", web.NO_CONFIG], ["standard", "Standard"],
                       ["gentle_start", LONGEST_CONFIG_TITLE]]
    assert chosen == "" and pane_hidden is True
    assert (start.task, start.plan, start.values, start.config) == ("planned.py", "train", {}, None)


def test_picking_a_config_loads_its_values_and_checks_again(rig):
    """§5.8: picking a config puts its settings into the run's starting values on the Task
    parameters tab, each in a field, and takes the pre-flight again for them (`CheckRun`, as any
    edit does); picking None again takes it for the task's own and shows none."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _configs_shown(rig, page)
    before = len(_checks(rig))

    page.select_option("#config-sel", "standard")
    rig.wait_for(lambda: len(_checks(rig)) == before + 1)
    page.click('label[for="t-task"]')
    page.wait_for_selector("#start-pane", state="visible")
    shown = page.eval_on_selector_all(
        '#start-values .cfg:not([hidden]) input[data-start-value]',
        "fs => fs.map((f) => [f.getAttribute('data-start-value'), f.value])")
    said = page.inner_text("#start-pane")
    # The bar is the Runtime tab's: the settings tabs fold the session away (`.session`).
    page.click('label[for="t-runtime"]')
    page.select_option("#config-sel", "")
    rig.wait_for(lambda: len(_checks(rig)) == before + 2)
    page.wait_for_selector("#start-pane", state="hidden")

    # Another member's pre-flight for another task, offering a config of the same name: this page's
    # check is still for its own task, and sends none of that task's values.
    page.select_option("#config-sel", "standard")
    rig.wait_for(lambda: len(_checks(rig)) == before + 3)
    foreign = Preflight("fixation_detection.py", PASSING, configs=_offered_configs())
    rig.hub.offer(_between_runs(offered_tasks=("fixation_detection.py",) + ONE_TASK,
                                preflight=foreign))
    page.locator('#config-sel option[data-for="fixation_detection.py"]').first.wait_for(
        state="attached")
    page.click('[data-cmd="check"]')
    rig.wait_for(lambda: len(_checks(rig)) == before + 4)

    picked, none, _, own = _checks(rig)[before:]
    assert (own.task, own.values) == ("planned.py", {})
    assert (picked.task, picked.plan, picked.values) == ("planned.py", "train", STANDARD_VALUES)
    assert shown == [["fix_hold", "0.50"], ["target_x", "10.0"], ["look", "Ring"]]
    assert "Standard" in said and "the pop-out as designed" in said
    assert (none.task, none.plan, none.values) == ("planned.py", "train", {})


def test_a_value_changed_from_the_config_is_marked(rig):
    """§5.8: each value that then differs from the config's carries a small *changed from <config
    title>* mark, and only it; a value typed back to the config's, as a number (10.0 is 10), loses
    it; an edit takes the pre-flight again with it; what was typed and its mark outlive a frame
    redrawing the values; and picking the config again loads its own values afresh."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _configs_shown(rig, page)
    page.select_option("#config-sel", "standard")
    page.click('label[for="t-task"]')
    page.wait_for_selector("#start-pane", state="visible")
    before = len(_checks(rig))
    target = '#start-values .cfg:not([hidden]) .cfgrow[data-setting="target_x"]'

    def marked() -> list:
        return page.eval_on_selector_all(
            "#start-values .cfg:not([hidden]) .cfgrow",
            "rows => rows.filter((r) => !r.querySelector('.chg').hidden).map((r) => "
            "[r.getAttribute('data-setting'), r.querySelector('.chg').textContent])")

    unmarked = marked()
    page.fill(f"{target} input", "12")
    changed = marked()
    page.press(f"{target} input", "Tab")
    rig.wait_for(lambda: len(_checks(rig)) == before + 1)
    # The rig's answer redraws the values (a config's purpose reworded), as a new pre-flight may.
    reworded = tuple(dataclasses.replace(row, purpose=row.purpose + ", reworded")
                     for row in _offered_configs())
    rig.hub.offer(_configs_of(stopped_because=FRAME_MARKER, preflight={"configs": reworded, "items": (
        PreflightItem("task checks", "pass", "planned.py passes its load-time checks again"),)}))
    page.locator("#start-pane", has_text="reworded").wait_for(state="attached")
    _marker_shown(page)
    page.locator("#preflight", has_text="again").wait_for(state="attached")
    kept = (page.input_value(f"{target} input"), marked())
    page.fill(f"{target} input", "10.0")
    back = marked()
    page.fill(f"{target} input", "13")
    page.click('label[for="t-runtime"]')
    page.select_option("#config-sel", "gentle_start")
    page.select_option("#config-sel", "standard")
    page.click('label[for="t-task"]')
    afresh = (page.input_value(f"{target} input"), marked())

    edited = _checks(rig)[before]
    assert unmarked == []
    assert changed == [["target_x", "changed from Standard"]]
    assert edited.values == {**STANDARD_VALUES, "target_x": 12}
    assert kept == ("12", [["target_x", "changed from Standard"]])
    assert back == []
    assert afresh == ("10.0", [])


def test_an_unread_config_is_named_under_the_select(rig):
    """§5.8: a config the rig left out of its offer is named, with why, in one quiet line under the
    Config select, and the line takes no room when none is left out."""
    unread = ("tasks/planned/fast.py: it names fix_holdd, which the task does not declare",)
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _configs_shown(rig, page, preflight={"configs_unread": unread})
    page.wait_for_selector("#config-unread", state="visible")

    said = page.inner_text("#config-unread")
    under = page.evaluate("""() => {
      const line = document.getElementById('config-unread').getBoundingClientRect();
      const select = document.getElementById('config-sel').getBoundingClientRect();
      return line.top >= select.bottom - 0.5;
    }""")
    quiet = page.evaluate("""() => {
      const line = getComputedStyle(document.getElementById('config-unread'));
      const head = getComputedStyle(document.querySelector('.tsel .k'));
      return [line.color === head.color, parseFloat(line.fontSize) >= 11, line.opacity];
    }""")
    rig.hub.offer(_configs_of())
    page.wait_for_selector("#config-unread", state="hidden")

    assert said == f"{web.CONFIGS_UNREAD} {unread[0]}"
    assert under is True
    assert quiet == [True, True, "1"]


def test_a_continued_run_preselects_its_config(rig):
    """§5.8's call: a run that goes on from an interrupted one preselects the config that run
    recorded (`Preflight.continues_config`) and takes the pre-flight for its values; once, so a
    person's own choice afterwards stands across frames; *start run* names it."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _preselected(rig, page)
    before = len(_checks(rig))
    going_on = {"continues": "run 3 of plan train, at Crowd, trial 41",
                "continues_config": "gentle_start"}
    rig.hub.offer(_configs_of(preflight=going_on))
    rig.wait_for(lambda: len(_checks(rig)) == before + 1)

    preselected = page.evaluate('document.getElementById("config-sel").value')
    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: len(_starts(rig)) == 1)
    page.select_option("#config-sel", "")
    rig.wait_for(lambda: len(_checks(rig)) == before + 2)
    # A later frame redraws the select (a config retitled), still naming the run gone on from.
    retitled = (dataclasses.replace(_offered_configs()[0], title="Standard, retitled"),
                _offered_configs()[1])
    rig.hub.offer(_configs_of(preflight={**going_on, "configs": retitled},
                              stopped_because=FRAME_MARKER))
    _marker_shown(page)
    page.locator("#config-sel option", has_text="retitled").wait_for(state="attached")
    stands = page.evaluate('document.getElementById("config-sel").value')

    check = _checks(rig)[before]
    (start,) = _starts(rig)
    assert preselected == "gentle_start"
    assert check.values == {"fix_hold": 0.25, "fade_in_step": 0.05}
    assert (start.config, start.values) == ("gentle_start", {"fix_hold": 0.25, "fade_in_step": 0.05})
    assert stands == "" and len(_checks(rig)) == before + 2


def test_start_sends_the_picked_config_and_none_sends_none(rig):
    """§5.8: *start run* names the config picked (`StartRun.config`) with its values as edited, over
    which the start's own picks lie; None sends none and the task's own values; a field holding no
    number where its config gives one sends nothing and says why."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _configs_shown(rig, page)
    page.select_option("#config-sel", "standard")
    page.click('label[for="t-task"]')
    page.wait_for_selector("#start-pane", state="visible")
    page.fill('#start-values .cfg:not([hidden]) .cfgrow[data-setting="fix_hold"] input', "0.75")
    page.fill('#start-values .cfg:not([hidden]) .cfgrow[data-setting="look"] input', "Disc")

    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: len(_starts(rig)) == 1)
    page.fill('#start-values .cfg:not([hidden]) .cfgrow[data-setting="target_x"] input', "ten")
    page.click('[data-cmd="start"]')
    page.locator("#sent", has_text="not sent: target_x").wait_for()
    refused = len(_starts(rig))
    page.click('label[for="t-runtime"]')
    page.select_option("#config-sel", "")
    page.click('[data-cmd="start"]')
    rig.wait_for(lambda: len(_starts(rig)) == 2)

    picked, none = _starts(rig)
    assert (picked.config, picked.values) == (
        "standard", {"fix_hold": 0.75, "target_x": 10, "look": "Disc"})
    assert refused == 1
    assert (none.config, none.values) == (None, {})


#: **The bar's and the starting values' text, measured** (the PI's polish rule): each text in
#: `roots` under 11 px, and each pair of the bar's own items that overlap.
_BAR_CROWDED = """(roots) => {
  const found = [];
  for (const root of roots) {
    for (const node of document.querySelectorAll(root + ', ' + root + ' *')) {
      const rect = node.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) { continue; }
      const own = Array.from(node.childNodes).some((c) => c.nodeType === 3 && c.textContent.trim());
      if ((own || node.tagName === 'SELECT' || node.tagName === 'INPUT') &&
          parseFloat(getComputedStyle(node).fontSize) < 11) {
        found.push(root + ': ' + (node.textContent || node.value).slice(0, 30) + ' under 11 px');
      }
    }
  }
  const items = Array.from(document.querySelectorAll('.controlbar > *')).filter((n) => {
    const r = n.getBoundingClientRect(); return r.width > 0 && r.height > 0;
  });
  for (let i = 0; i < items.length; i++) {
    for (let j = i + 1; j < items.length; j++) {
      const a = items[i].getBoundingClientRect(), b = items[j].getBoundingClientRect();
      if (a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5) {
        found.push((items[i].id || items[i].className) + ' overlaps ' + (items[j].id || items[j].className));
      }
    }
  }
  for (const row of document.querySelectorAll('#start-values .cfg:not([hidden]) .cfgrow')) {
    const parts = Array.from(row.children).filter((n) => !n.hidden);
    for (let i = 0; i < parts.length; i++) {
      for (let j = i + 1; j < parts.length; j++) {
        const a = parts[i].getBoundingClientRect(), b = parts[j].getBoundingClientRect();
        if (a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5) {
          found.push(row.getAttribute('data-setting') + ': ' + parts[i].className + ' overlaps ' + parts[j].className);
        }
      }
    }
  }
  return found;
}"""


@pytest.mark.parametrize("unread", [False, True], ids=["all-offered", "one-left-out"])
def test_the_config_select_never_overlaps_or_clips(rig, unread):
    """The PI's polish rule (2026-11-20, "i hate unpolished elements"), for the paradigms build's
    Task 9: with the longest fixture title picked and a value changed from it (its mark shown), in
    light and dark, at 1024, 1280 and 1440 by 800 and 390 by 844, with and without the line naming a
    config left out: the Task, Plan and Config selects each as wide as their widest option needs
    (`_SELECT_FITS`), no text in the bar or the starting values cut or past its container
    (`_NAME_OVERRUNS`), none under 11 px, none of the bar's items or a row's parts overlapping
    (`_BAR_CROWDED`), and nothing scrolling sideways (`_ACROSS`). With `WLX_SHOTS` set, the bar and
    the Task parameters tab are saved there at each size, in each theme. Run with
    `WLX_BROWSER=webkit` too, for Safari."""
    import os
    from pathlib import Path

    from _browser import ENGINE

    left_out = ("tasks/planned/" + "a_config_named_at_length_" * 2 + "x.py: it names fix_holdd, "
                "which the task does not declare, so it is left out of the offer",)
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, offered_titles=_TITLES[:1]))
    page = rig.browser_page()
    _sign_in(page)
    _configs_shown(rig, page, preflight={"configs_unread": left_out} if unread else None)
    page.select_option("#config-sel", "gentle_start")
    assert page.is_visible("#config-unread") is unread
    page.click('label[for="t-task"]')
    page.wait_for_selector("#start-pane", state="visible")
    page.fill('#start-values .cfg:not([hidden]) .cfgrow[data-setting="fix_hold"] input', "0.3")
    assert page.is_visible('#start-values .cfg:not([hidden]) .cfgrow[data-setting="fix_hold"] .chg')
    # Past its limits too, so the warning is measured with the mark beside it.
    page.fill('#start-values .cfg:not([hidden]) .cfgrow[data-setting="fade_in_step"] input', "80")
    assert page.is_visible(
        '#start-values .cfg:not([hidden]) .cfgrow[data-setting="fade_in_step"] .beyond')
    shots = os.environ.get("WLX_SHOTS")
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        for width, height in _DRAWING_SIZES:
            page.set_viewport_size({"width": width, "height": height})
            name = f"t9-{ENGINE}-{scheme}-{width}-{'unread' if unread else 'offered'}"
            # The bar on the Runtime tab (the settings tabs fold the session away), then the
            # starting values on the Task parameters tab.
            for tab, roots in (("t-runtime", [".controlbar"]), ("t-task", ["#start-pane"])):
                page.click(f'label[for="{tab}"]')
                at = (scheme, width, tab)
                if tab == "t-runtime":
                    for select in ("task-sel", "plan-sel", "config-sel"):
                        needs, has, _ = page.evaluate(_SELECT_FITS, select)
                        assert needs <= has + 0.5, (at, select, needs, has)
                assert page.evaluate(_NAME_OVERRUNS, [roots, [LONGEST_CONFIG_TITLE]]) == [], at
                assert page.evaluate(_BAR_CROWDED, roots) == [], at
                assert page.evaluate(_ACROSS) == [], at
                if shots:
                    Path(shots).mkdir(parents=True, exist_ok=True)
                    shot = Path(shots) / f"{name}-{'bar' if tab == 't-runtime' else 'tab'}.png"
                    page.locator(roots[0]).screenshot(path=str(shot))


def test_the_starting_values_show_labels_not_names(rig):
    """The coordinator's review of Task 9's screenshots and its ruling (the PI's polish rule): at a
    session's first run -- the frame carrying none of the task's settings -- each starting value is
    shown as the console shows a setting, by its label with its unit beside its field, from what
    the offer carries for it (`ConfigRow.params`); its code name kept in its title as a summary
    line's is; in the console's text, never monospace; its field the editor's own -- − and +
    stepping by its step within its limits, which a pre-flight is taken again for -- with its limits
    in short and a warning while it is typed past them; a percent shown x100 and sent as the
    fraction. Run with `WLX_BROWSER=webkit` too, for Safari."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, run_index=None, params=()))
    page = rig.browser_page()
    _sign_in(page)
    _configs_shown(rig, page, run_index=None, params=())
    page.select_option("#config-sel", "standard")
    page.click('label[for="t-task"]')
    page.wait_for_selector("#start-pane", state="visible")
    shown = '#start-values .cfg:not([hidden])'

    named = page.eval_on_selector_all(f"{shown} .cfgrow > .cfgn", """ns => ns.map((n) => [
      n.textContent, n.title, getComputedStyle(n).fontFamily.includes('Mono')])""")
    units = page.eval_on_selector_all(f"{shown} .cfgrow", """rows => rows.map((r) => [
      r.getAttribute('data-setting'), (r.querySelector('.unit') || {}).textContent || '',
      (r.querySelector('.lim') || {}).textContent || ''])""")
    before = len(_checks(rig))
    page.click(f'{shown} .cfgrow[data-setting="fix_hold"] [data-dir="1"]')
    rig.wait_for(lambda: len(_checks(rig)) == before + 1)
    stepped = (page.input_value(f'{shown} .cfgrow[data-setting="fix_hold"] input'),
               page.is_visible(f'{shown} .cfgrow[data-setting="fix_hold"] .chg'))
    page.fill(f'{shown} .cfgrow[data-setting="target_x"] input', "25")
    beyond = page.inner_text(f'{shown} .cfgrow[data-setting="target_x"] .beyond')
    page.fill(f'{shown} .cfgrow[data-setting="target_x"] input', "12")
    within = page.is_visible(f'{shown} .cfgrow[data-setting="target_x"] .beyond')
    # A percent's field shows the fraction x100, and sends the fraction, as the editor's does.
    # Leaving the typed field (this click) is its `change`, which takes the pre-flight again for
    # target_x 12: counted only once it has landed, or a loaded runner's late one answers the
    # wait for the config's below (CI run 47629244490).
    page.click('label[for="t-runtime"]')
    rig.wait_for(lambda: len(_checks(rig)) == before + 2)
    typed = _checks(rig)[-1].values
    picking = len(_checks(rig))
    page.select_option("#config-sel", "gentle_start")
    rig.wait_for(lambda: len(_checks(rig)) == picking + 1)
    percent = page.input_value(f'{shown} .cfgrow[data-setting="fade_in_step"] input')

    assert named == [
        ["Target hold", "Target hold (fix_hold)", False],
        ["Target's distance across from the fixation point",
         "Target's distance across from the fixation point (target_x)", False],
        ["Fixation look", "Fixation look (look)", False]]
    assert units == [["fix_hold", "s", "0.10 to 1.00"], ["target_x", "deg", "-20.0 to 20.0"],
                     ["look", "", ""]]
    assert stepped == ("0.55", True)
    assert _checks(rig)[before].values == {**STANDARD_VALUES, "fix_hold": 0.55}
    assert beyond == web.START_BEYOND and within is False
    assert typed == {**STANDARD_VALUES, "fix_hold": 0.55, "target_x": 12}
    assert percent == "5"
    assert _checks(rig)[-1].values == {"fix_hold": 0.25, "fade_in_step": 0.05}


# --- the eye tracker's lamps, its questions and the form's choices (XC-958, XC-185) ---------------

from _frames import tracker  # noqa: E402
from wl_xcon.link import Stranded, TrackerCommand  # noqa: E402
from wl_xcon.xgaze import (  # noqa: E402
    NO_KEEPER, NOT_KEPT, PULL_PLUG, STILL_ASKED, unasked_said)

#: Whether any two of these cross, or one is cut: each lamp, button and banner line of the panel.
_TRACKER_CROSSED = """() => {
  const parts = Array.from(document.querySelectorAll(
    '#tracker .one, #tracker .alloff, #tracker button, #tracker .banner > .tag, #tracker .pill, #tracker b'));
  const found = [];
  const box = (n) => n.getBoundingClientRect();
  parts.forEach((a, i) => {
    if (a.scrollWidth > a.clientWidth + 1 && a.clientWidth) { found.push(a.textContent + ' (cut)'); }
    parts.slice(i + 1).forEach((b) => {
      if (a.contains(b) || b.contains(a)) { return; }
      const p = box(a), q = box(b);
      if (p.left < q.right - 0.5 && q.left < p.right - 0.5 && p.top < q.bottom - 0.5 && q.top < p.bottom - 0.5) {
        found.push(a.textContent + ' / ' + b.textContent);
      }
    });
  });
  return found;
}"""


def _told(rig) -> list:
    return [(s.act, s.eye) for s in rig.dispatch.seen if isinstance(s, TrackerCommand)]


def _choices(page) -> list:
    return [page.input_value("#dn-deployment"), page.input_value("#dn-view")]


def _choose(page) -> None:
    page.select_option("#dn-deployment", "rig_fixed")
    page.select_option("#dn-view", "stereoscope")


def _ready(rig, **over):
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(idle(**over))
    page.wait_for_selector('#dn-warnings [data-warn="default calibration"]', state="attached")
    return page


def test_the_head_and_the_setup_start_empty_and_both_are_asked_for(rig):
    page = _ready(rig)
    page.click('[data-cmd="new"]')
    assert _choices(page) == ["", ""]
    page.click("#dn-cancel")
    _fill_open(page)
    page.select_option("#dn-view", "")
    page.click("#dn-ok")
    page.locator("#dn-msg", has_text="choose the setup").wait_for(state="attached")
    time.sleep(0.3)
    assert _opens(rig) == []


def test_the_head_and_the_setup_are_empty_after_a_sent_open(rig):
    page = _ready(rig)
    _fill_open(page)
    _choose(page)
    page.click("#dn-ok")
    page.wait_for_selector("#dlg-new", state="hidden")
    assert (_opens(rig)[0].deployment, _opens(rig)[0].view) == ("rig_fixed", "stereoscope")
    assert _choices(page) == ["", ""], "whatever comes of it: the rig may refuse it yet"
    page.click('[data-cmd="new"]')
    assert _choices(page) == ["", ""]


def test_the_head_and_the_setup_are_empty_after_a_refused_open(rig):
    page = _ready(rig)
    rig.dispatch.answers = (409, {"status": "refused", "said": "refused: no box answers"})
    _fill_open(page)
    _choose(page)
    page.click("#dn-ok")
    page.locator("#dn-msg", has_text="no box answers").wait_for()
    assert page.is_visible("#dlg-new") and _choices(page) == ["", ""]
    assert "choose the deployment and the setup again" in page.inner_text("#dn-msg")
    page.click("#dn-ok")
    page.locator("#dn-msg", has_text="a deployment must be chosen").wait_for()
    assert len(_opens(rig)) == 1, "the old choice is never sent again"


@pytest.mark.parametrize("how", ["cancel", "escape"])
def test_the_head_and_the_setup_are_empty_after_a_cancel(rig, how):
    page = _ready(rig)
    _fill_open(page)
    _choose(page)
    if how == "cancel":
        page.click("#dn-cancel")
    else:
        page.press("#dn-left", "Escape")
    page.wait_for_selector("#dlg-new", state="hidden")
    assert _choices(page) == ["", ""] and _opens(rig) == []


def test_the_dialog_checks_the_eye_cameras_and_waits_for_the_answer(rig):
    closed = dict(session="", phase="", eye_lamp="off", head="not known")
    page = _ready(rig, tracker=tracker(**closed))
    page.wait_for_selector('#dn-tracker [data-check=""]', state="attached")
    page.click('[data-cmd="new"]')
    rig.wait_for(lambda: _told(rig) == [("check", None)])
    rig.hub.offer(idle(tracker=tracker(**closed, check="running", check_s=65.0)))
    page.wait_for_selector('#dn-tracker [data-check="running"]')
    assert "for 1:05 so far" in page.inner_text("#dn-tracker-wait")
    page.check(_ANIMAL.format("A"))
    _choose(page)
    page.select_option("#dn-kind", "training")
    page.fill("#dn-left", "07:30")
    page.click("#dn-ok")
    page.locator("#dn-msg", has_text="still being checked").wait_for()
    assert _opens(rig) == []
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        assert page.evaluate(_DIALOG_OVERLAPS) == []
        assert page.evaluate(_NAME_OVERRUNS, [["#dlg-new .dialog"], ["being checked"]]) == []
    page.click('#dn-tracker [data-act="stop_check"]')
    rig.wait_for(lambda: _told(rig)[-1] == ("stop_check", None))
    rig.hub.offer(idle(tracker=tracker(**closed, check="stopped", check_why="Somebody stopped it.")))
    page.wait_for_selector('#dn-tracker [data-check="stopped"]')
    page.click("#dn-ok")
    rig.wait_for(lambda: len(_opens(rig)) == 1)
    assert _opens(rig)[0].confirmed == 3, "what the page showed as it was clicked"


def test_the_eye_trackers_choices_are_sent_as_pressed(rig):
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(frame(tracker=tracker()))
    page.click('#tracker [data-act="released"]')
    rig.wait_for(lambda: _told(rig) == [("released", None)])
    rig.hub.offer(frame(tracker=tracker(
        phase="choose", question="choose", said="The drive for the video is full.", eye_lamp="off",
        may_go_without=True, may_release=False)))
    page.click('#tracker [data-act="without_eyes"]')
    rig.wait_for(lambda: _told(rig)[-1] == ("without_eyes", None))
    rig.hub.offer(frame(tracker=tracker(doubted=("left", "right"))))
    page.click('#tracker [data-act="go_on_unmatched"][data-eye="right"]')
    rig.wait_for(lambda: _told(rig)[-1] == ("go_on_unmatched", "right"))
    page.dblclick('#tracker [data-act="start_eye"][data-eye="left"]')
    rig.wait_for(lambda: _told(rig)[-1] == ("start_eye", "left"))
    time.sleep(0.3)
    assert len(_told(rig)) == 4, "a double click is one press"
    rig.hub.offer(frame(tracker=tracker(phase="open", question="head", head="unknown", changes=7)))
    page.click('#tracker [data-act="fixed"]')
    rig.wait_for(lambda: _told(rig)[-1] == ("fixed", None))
    said = [s for s in rig.dispatch.seen if isinstance(s, TrackerCommand)][-1]
    assert (said.confirmed, said.where) == (7, "a signed-in page at 127.0.0.1")


def test_a_release_not_proved_is_shown_as_a_warning(rig):
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(frame(tracker=tracker()))
    rig.dispatch.answers = (200, {"status": "maybe_on", "said": "The release was taken. " + PULL_PLUG})
    page.click('#tracker [data-act="released"]')
    page.locator("#sent.crit", has_text="pull the box's plug").wait_for()


_SIGN = ("Session 2027-01-14_01 with testmonk, opened on 2027-01-14 at 09:12, is open: nobody has ended it. Its "
         "behavior lamps can come on by themselves, after a power cut too, until somebody does.")


@pytest.mark.parametrize("told", [
    lambda: frame(tracker=tracker(standing=(_SIGN,), behavior_lamps="on")),
    lambda: idle(stranded=(Stranded("2027-01-14_01", "testmonk", 1768378320.0, resumable=True),),
                 tracker=tracker(standing=(_SIGN,), phase="", behavior_lamps="on"))],
    ids=["session", "after a restart"])
def test_the_sign_that_a_session_is_open_stands_at_the_top_whatever_the_page_shows(rig, told):
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(told())
    page.locator("#standing", has_text=_SIGN).wait_for()
    for width in (800, *WIDTHS):
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        top, bottom, across = page.evaluate("""() => {
          const box = document.querySelector('#standing .banner').getBoundingClientRect();
          const middle = document.elementFromPoint(box.left + 30, (box.top + box.bottom) / 2);
          return [box.top, box.bottom, !!middle && !!middle.closest('#standing')]; }""")
        assert 0 <= top < bottom <= LAPTOP_H and across, (width, "in view, and nothing over it")
        assert page.evaluate(_NAME_OVERRUNS, [["#standing"], ["Session"]]) == [], width
    for tab in page.query_selector_all('[role="tab"]'):
        if tab.is_visible():
            tab.click()
            assert page.is_visible("#standing .banner")


@pytest.mark.parametrize("words, sent", [
    ("The head is fixed: I have looked", {"act": "fixed", "confirmed": 7}),
    ("The head is free", {"act": "free", "confirmed": None}),
    ("The head is released", {"act": "released", "confirmed": None}),
    ("Go on without eye tracking", {"act": "without_eyes", "confirmed": None})])
def test_a_press_on_what_a_button_says_sends_that_and_nothing_else(rig, words, sent):
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(frame(tracker=tracker(question="head", said="Say how the head is.", changes=7,
                                        may_go_without=True)))
    page.click(f'#tracker button:text-is("{words}")')
    rig.wait_for(lambda: rig.dispatch.seen)
    (told,) = rig.dispatch.seen
    assert {"act": told.act, "confirmed": told.confirmed} == sent


@pytest.mark.parametrize("told", [frame, idle], ids=["session", "no session"])
def test_a_lamp_left_on_warns_on_every_page_until_somebody_says_it_is_off(rig, told):
    from wl_xcon.xgaze import LEFT_LIT

    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(told(lamp_left=LEFT_LIT))
    page.locator("#standing", has_text=LEFT_LIT).wait_for()
    for width in (800, *WIDTHS):
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        assert page.evaluate(_NAME_OVERRUNS, [["#standing"], ["Session"]]) == [], width
        inside = page.evaluate("""() => {
          const box = document.querySelector('#standing .banner').getBoundingClientRect();
          const key = document.querySelector('#standing button').getBoundingClientRect();
          return key.left >= box.left && key.right <= box.right && key.top >= box.top
                 && key.bottom <= box.bottom; }""")
        assert inside, width
    for tab in page.query_selector_all('[role="tab"]'):
        if tab.is_visible():
            tab.click()
            assert page.is_visible("#standing .banner")
    assert "If it is on: pull the eye box's plug, or start with the eye tracker." in page.inner_text("#standing")
    page.click('#standing button:has-text("The lamp is off")')
    rig.wait_for(lambda: rig.dispatch.seen)
    assert (rig.dispatch.seen[-1].act, rig.dispatch.seen[-1].by.name) == ("said_off", "Jake Westerberg")


def test_each_control_that_turns_the_lamps_off_says_so_where_both_kinds_are_on(rig):
    from wl_xcon.web import ALL_LAMPS_OFF

    page = rig.browser_page()
    _sign_in(page)
    both = dict(eye_lamp="on", behavior_lamps="on")
    rig.hub.offer(frame(tracker=tracker(**both), service=True, phase="between_runs"))
    page.locator("#tracker .turnoff", has_text=ALL_LAMPS_OFF).wait_for()
    assert ALL_LAMPS_OFF in page.text_content("#end-actions")
    for question in ("still", "head", "choose"):
        rig.hub.offer(frame(tracker=tracker(**both, question=question, said=question, may_go_without=True)))
        page.locator("#tracker .acts", has_text=ALL_LAMPS_OFF).wait_for()
    for width in (800, *WIDTHS):
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        assert page.evaluate(_TRACKER_CROSSED) == [], width
    rig.hub.offer(frame(tracker=tracker(eye_lamp="on", behavior_lamps="off")))
    page.wait_for_function("() => !document.querySelector('.alloff')")
    assert ALL_LAMPS_OFF not in page.text_content("body")


def test_a_page_that_lost_the_rig_says_the_lamps_are_on(rig):
    page = rig.browser_page()
    rig.hub.offer(frame(tracker=tracker()))
    page.wait_for_selector('#tracker [data-lit="on"]')
    rig.server.shutdown()
    rig.server.server_close()
    for context in rig._contexts:
        context.set_offline(True)
    rig.hub.close()
    page.locator("#stream", has_text="The session is still open and the lamps are on.").wait_for()


@pytest.mark.parametrize("said", [tracker(), tracker(
    answers=False, silent_why="no answer came in 2 s", head="not known", eye_lamp="not known",
    level_w_m2=None, behavior_lamps="not known", behavior_video="not known", may_be_on=True,
    phase="choose", question="choose", said="The session's recordings are being copied to the lab's "
    "storage. Wait until that is done, then try again.", may_go_without=True, must_check=True,
    check="failed", check_why="The left eye's counts do not match the box's.",
    not_looked_for="the head is free", pull_plug=True,
    warnings=("The box restarts in 40 s: " + "say how the head is afterwards " * 4,) * 2,
    warning_codes=("", "")), tracker(doubted=("left", "right"), waited_s=700.0),
    tracker(question="still", said=STILL_ASKED, dark_in_s=599.0, faults=(NOT_KEPT, NO_KEEPER, unasked_said(600))),
    tracker(question="choose", phase="choose", said="A file in gaze_recordings_of_another_version.jsonl is odd. " * 9,
            close_refused="The eye tracker refused to close session 2027-01-14_01 as finished: "
            + "a file there is of a version not known here. " * 9, may_close_unfinished=True)],
    ids=["ordinary", "everything", "doubt", "restarted", "refused"])
def test_the_eye_trackers_panel_overlaps_and_cuts_nothing(rig, said):
    page = rig.browser_page()
    _sign_in(page)
    rig.hub.offer(frame(tracker=said))
    page.wait_for_selector("#tracker .lamps")
    for width in (800, *WIDTHS):
        page.set_viewport_size({"width": width, "height": LAPTOP_H})
        assert page.evaluate(_TRACKER_CROSSED) == [], width
        assert page.evaluate(_NAME_OVERRUNS, [["#tracker"], ["Eye lamp"]]) == [], width
