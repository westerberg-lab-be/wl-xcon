"""**A page's draft reaches the rig and its words come back**, end to end with no stand-ins on the
path (the setting drawings design's §5.5; its plan's Task 13): an http client posts the page's
drafts to `POST /draft-check` on a real `wlx serve` (`serve.Server`), whose draft thread sends the
`link.Judge` over a real `link.ZmqLink` to the wl-xtasks pop-out's own `taskd.Session` on
simulators, which answers it at its next boundary; the frame it publishes reaches `wlx serve` over
the same link, and the page's next event (`GET /events`) carries the answer in the page's words
(`web.judged_words`).

**The session is paused** so that the judge runs: `Session.JUDGE_WHILE_RUNNING` keeps its
measured value, False (the plan's Task 2), under which a running rig answers `paused-only` and a
paused one judges the draft at its paused loop's next pass (`Session._hold`, unchanged). The pause
goes the page's way too, `POST /commands`.

Engine test material, run only in the simulator: no number here is a timing claim about the rig;
every wait is housekeeping.
"""

from __future__ import annotations

import http.client
import json
import threading
import time

import pytest

import _sessions
from _demo import ALLOCATION, POPOUT, xtasks_or_skip
from _ports import endpoints as free_endpoints
from _rig import DIRECT
# Autouse: every `ZmqLink`/`ZmqConsole` built here has its context destroyed at teardown.
from _zmq_release import _every_zmq_context_released  # noqa: F401
from wl_xcon import taskd
from wl_xcon.dio import Simulated as Card
from wl_xcon.link import ZmqLink
from wl_xcon.photometry import SRGB
from wl_xcon.run import Scripted
from wl_xcon.serve import Server
from wl_xcon.taskd import Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump

TOKEN = "t0ken-for-tests"
ASKER = "0123456789abcdef"
WALL_NOW = 1_700_000_000.0
#: Housekeeping: how long a wait may take before the test fails.
WAIT_S = 20.0
#: Housekeeping for the simulator, as `tests/test_serve.py`'s `CONTROL_TRIAL_PACE_S` and
#: `CONTROL_TRIAL_BUDGET`: each trial sleeps this long first, so `wlx serve`'s telemetry thread
#: keeps up, and a session nothing ends fails after this many trials. Not trial durations.
PACE_S = 0.005
BUDGET = 2000


def _post(port: int, path: str, body: dict) -> tuple[int, dict]:
    """A `POST` as the box's own page sends it: loopback `Host`, this page's `Origin`, JSON."""
    raw = json.dumps(body).encode("utf-8")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_S)
    try:
        connection.putrequest("POST", path, skip_host=True)
        for name, value in {"Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}",
                            "Content-Type": "application/json",
                            "Content-Length": str(len(raw))}.items():
            connection.putheader(name, value)
        connection.endheaders(raw)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _frame_events(response, deadline: float):
    """Each `frame` event's payload, as a browser's `EventSource` dispatches it."""
    name, data = None, None
    while time.monotonic() < deadline:
        line = response.readline()
        if not line:
            return
        line = line.decode("utf-8").rstrip("\n")
        if line == "":
            if name == "frame" and data is not None:
                yield json.loads(data)
            name, data = None, None
        elif line.startswith("event: "):
            name = line[len("event: "):]
        elif line.startswith("data: "):
            data = line[len("data: "):]


def _paced(monkeypatch) -> None:
    real, left = taskd.run_trial, [BUDGET]

    def run_trial(*args, **kwargs):
        left[0] -= 1
        if left[0] < 0:
            raise RuntimeError("this session ran past its budget: nothing ended it")
        time.sleep(PACE_S)
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", run_trial)


def _draft_answered(tmp_path, *, pause: bool, trials: int) -> tuple[list, list]:
    """**The pop-out's session on a real `ZmqLink` with a real `Server` beside it, asked of a
    page's draft**: once it runs -- and, where `pause`, once the page has paused it (`POST
    /commands`) -- the page posts its draft of 36 discs (`POST /draft-check`), answered *asked*,
    and the next event on the page's stream holding an answer is read; then the page stops the
    run. Returns that event's answers, in the page's words, and the session."""
    pub, rep = free_endpoints(2)
    server = Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN)
    server.start()
    port = server.address[1]
    spec = SessionSpec(
        task=str(xtasks_or_skip() / POPOUT), allocation=ALLOCATION, root=tmp_path,
        session_id="2027-01-14_01", subject="A", trials=trials, frame_period=1 / 240, seed=1,
        values={"pairings": 66}, bounds=_sessions.bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=DIRECT, session_kind="training",
        calibration=SRGB, plan="training")
    failed: list = []
    sessions: list = []

    def run() -> None:
        try:
            with ZmqLink(pub, rep) as link:
                session = Session(spec, card=Card(), pump=Pump(), link=link)
                sessions.append(session)
                session.wall_clock = lambda: WALL_NOW + session.now()
                session.left_cage(at=WALL_NOW)
                session.head_fixed(at=session.wall_now())
                session.world = lambda trial, values, index: Scripted({})
                session.run()
        except BaseException as exc:  # noqa: BLE001 -- reported by the test, never lost
            failed.append(exc)

    rig = threading.Thread(target=run, daemon=True)
    rig.start()
    connection = None
    try:
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            latest = server.hub.snapshot(on_box=True, stale_after_s=30.0)[0]
            if getattr(latest, "phase", None) == "running":
                break
            time.sleep(0.01)
        if pause:
            assert _post(port, "/commands", {"kind": "pause", "by": "jake"})[0] == 200
            while time.monotonic() < deadline:
                latest = server.hub.snapshot(on_box=True, stale_after_s=30.0)[0]
                if getattr(latest, "paused_at", None) is not None:
                    break
                time.sleep(0.01)
            assert getattr(latest, "paused_at", None) is not None, "the session never paused"

        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_S)
        connection.request("GET", "/events")
        response = connection.getresponse()
        events = _frame_events(response, time.monotonic() + WAIT_S)
        assert next(events)["judged"] == [], "no draft has been asked of yet"
        asked = _post(port, "/draft-check", {
            "asker": ASKER, "seq": 7, "changes": [{"kind": "set", "name": "set_size", "value": 36}]})
        assert asked == (200, {"status": "asked"})
        answer = next(event for event in events if event["judged"])["judged"]
    finally:
        if connection is not None:
            connection.close()
        try:
            _post(port, "/commands", {"kind": "stop", "by": "jake"})
        finally:
            rig.join(timeout=WAIT_S)
            server.close()
    assert not failed, failed
    assert not rig.is_alive(), "the session did not stop"
    return answer, sessions


def test_a_page_draft_reaches_the_rig_and_its_words_come_back(tmp_path, monkeypatch):
    """The pop-out's session runs on a real `ZmqLink`, with a real `Server` beside it; the page
    pauses it (`POST /commands`), then posts its draft of 36 discs (`POST /draft-check`), answered
    *asked*. The next event on the page's stream that holds an answer holds this asker's draft,
    judged at the paused loop's pass, with `crowded-array` among what it would newly warn of, in
    the page's words; the session's record holds no row of the draft."""
    assert Session.JUDGE_WHILE_RUNNING is False, "this test pauses: the measured value stands"
    # The path with the rig judging while paused (`JUDGE_WHILE_PAUSED`, false as measured on
    # 2026-11-25, so a rig as shipped answers `estimate-only`; `tests/test_taskd_judge.py`).
    monkeypatch.setattr(Session, "JUDGE_WHILE_PAUSED", True)
    _paced(monkeypatch)
    answer, sessions = _draft_answered(tmp_path, pause=True, trials=6)

    assert [(one["asker"], one["seq"], one["state"]) for one in answer] == [(ASKER, 7, "judged")]
    new = [line for line in answer[0]["lines"] if line["kind"] == "new"]
    assert any("crowded-array" in line["whole"] for line in new), answer
    assert all(line["gist"].startswith("If applied: ⚠ ") for line in new), new
    record = b"".join(path.read_bytes() for path in sessions[0].directory.rglob("*.jsonl"))
    assert b"draft, not sent" not in record


@pytest.mark.parametrize("pause", (False, True), ids=("running", "paused"))
def test_a_rig_as_shipped_tells_the_page_its_checks_are_off(tmp_path, monkeypatch, pause):
    """The drawings' try-out revision's Task 8 (the controller's polish item d): **where the PI
    tries the page, the rig as shipped answers its drafts `estimate-only`**, and the page's stream
    carries the rig's own words for it (`web.DRAWING_WORDS["rig"]["estimate_only"]`), not
    "checking…": both of `Session.JUDGE_WHILE_RUNNING` and `JUDGE_WHILE_PAUSED` as measured
    (false), trials running or paused, the draft posted by `POST /draft-check` to a real `wlx
    serve` and answered by the pop-out's own session over a real link -- the path `wlx demo` runs
    too, its two children the rig's own commands. Only a page with no rig behind it (the browser
    tests' stand-in) waits on "checking…"."""
    from wl_xcon import web

    assert (Session.JUDGE_WHILE_RUNNING, Session.JUDGE_WHILE_PAUSED) == (False, False)
    _paced(monkeypatch)
    answer, _ = _draft_answered(tmp_path, pause=pause, trials=6 if pause else 1500)

    said = web.DRAWING_WORDS["rig"]["estimate_only"]
    assert said == "the rig's checks of drafts are off for now; only the estimate is shown"
    assert [(one["asker"], one["seq"], one["state"], one["lines"]) for one in answer] == [
        (ASKER, 7, "estimate-only", [{"kind": "state", "gist": said, "whole": said}])]
