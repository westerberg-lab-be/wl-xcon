"""**A release and an End past the trial, from the page's server to the rig's lamp** (XC-973;
`xgazelink`): `wlx serve`'s dispatch over a real socket to a tracker's listener, and what the page is
told when nobody answers there."""

from __future__ import annotations

import threading
import time

import pytest

from _bounds import bounded  # noqa: F401 -- holds for every test here
from _frames import frame, idle, tracker
from test_xgaze import KIT, LEE, ONE
from wl_xcon import eyelamp, link, serve, xgaze, xgazelink
from wl_xcon.eyelamp import FIXED
from wl_xcon.link import EndSession, TrackerCommand, ZmqLink
from wl_xcon.serve import Server
from wl_xcon.xgazesim import Simulated


@pytest.fixture
def rig(tmp_path):
    """A tracker with a head-fixed session open and its lamp lit, its keeper on its own thread; nobody
    takes a pass of it from here on, as in a trial."""
    sim = Simulated()
    made = xgaze.Tracker(sim, wall=time.time, orders=tmp_path / "order", locks=tmp_path)
    folder = tmp_path / ONE / "xcon"
    folder.mkdir(parents=True)
    made.lighting = xgaze.Lighting()  # Nothing is on its way from before it.
    until(lambda: (made.turn(), made.may_open)[1])
    made.check = "passed"
    made.open(ONE, folder, "testmonk", FIXED, KIT, confirmed=eyelamp.PageShown(made.changes))
    until(lambda: (made.turn(), made.visit.phase == "open")[1])
    assert sim.eye_lamp
    made.sim = sim
    return made


def until(holds, seconds=10.0):
    limit = time.monotonic() + seconds
    while not holds():
        assert time.monotonic() < limit
        time.sleep(0.005)


@pytest.fixture
def served(rig):
    """`wlx serve` beside the rig's real command socket, which nobody reads: a trial is on."""
    with ZmqLink("tcp://127.0.0.1:0", "tcp://127.0.0.1:0") as wire:
        listener = xgazelink.Listener(rig, wire.rep_endpoint)
        server = Server(sub=wire.pub_endpoint, req=wire.rep_endpoint, http=("127.0.0.1", 0), token="t",
                        reply_timeout_s=0.3)
        server.start()
        server.hub.offer(frame(tracker=tracker(release_port=listener.port)))
        try:
            yield server
        finally:
            server.close()
            listener.close()


def test_a_release_is_answered_with_the_lamp_off_while_no_command_is_read(rig, served):
    code, answer = served.dispatch(TrackerCommand(by=LEE, act="released"))
    assert (code, answer["status"]) == (200, "sent") and not rig.sim.eye_lamp
    assert answer["said"] == "The release was taken. The eye lamp is off."


def test_a_release_not_proved_is_never_answered_as_sent(rig, served):
    rig.sim.box = False
    code, answer = served.dispatch(TrackerCommand(by=LEE, act="released"))
    assert answer["status"] == "maybe_on" and answer["said"].endswith(xgaze.PULL_PLUG)
    assert rig.sim.eye_lamp and rig.permission.held is None


def test_free_said_in_a_trial_darkens_too_and_goes_on_as_a_command(rig, served):
    code, answer = served.dispatch(TrackerCommand(by=LEE, act="free"))
    assert answer["status"] == "not_delivered", "the rig's commands are read by nobody"
    until(lambda: not rig.sim.eye_lamp)


def test_an_end_darkens_before_the_rig_reads_it(rig, served):
    served.dispatch(EndSession(by=KIT, session_id=None, returned=None, confirm=False))
    until(lambda: not rig.sim.eye_lamp)
    assert [name for name, _ in rig.sim.asked if name != "state"][-1] == "close"
    assert rig.visit is not None and rig.visit.ending


def test_a_release_with_no_listener_says_that_the_lamps_may_be_on(rig, served):
    for shown in (frame(tracker=tracker(release_port=0)), idle()):
        served.hub.offer(shown)
        code, answer = served.dispatch(TrackerCommand(by=LEE, act="released"))
        assert answer["status"] != "sent" and answer["said"].endswith(xgaze.PULL_PLUG)
    assert rig.sim.eye_lamp


@pytest.mark.parametrize("what", ["opening asked", "open"])
def test_free_goes_past_the_trial_but_where_it_answers_the_question_that_opens(rig, what):
    """There it is an answer, which the rig reads as a command, and no release that would end the asking."""
    if what == "opening asked":
        rig.ending(ONE, KIT)
        until(lambda: (rig.turn(), rig.visit.phase == "choose")[1])
    ends = rig.permission.ends
    listener = xgazelink.Listener(rig, "tcp://127.0.0.1:1")
    releases = xgazelink.Releases("tcp://127.0.0.1:1")
    try:
        answer = releases.tell(TrackerCommand(by=LEE, act="free"), listener.port)
    finally:
        releases.close()
        listener.close()
    assert releases._context.closed
    assert answer["taken"] is (what == "open") and rig.permission.ends == ends + (what == "open")


def test_a_listener_whose_thread_never_listened_still_closes(rig, monkeypatch):
    monkeypatch.setattr(xgazelink.Listener, "_listen", lambda self: None)
    listener = xgazelink.Listener(rig, "tcp://127.0.0.1:1")
    listener._thread.join(5)
    closing = threading.Thread(target=listener.close, daemon=True)
    closing.start()
    closing.join(5)
    assert not closing.is_alive()


def test_the_listener_ends_with_its_thread(rig):
    listener = xgazelink.Listener(rig, "ipc:///tmp/never-made")
    assert rig.release_port == listener.port
    listener.close()
    assert rig.release_port == 0 and not listener._thread.is_alive()


def test_a_message_it_cannot_read_is_answered_and_it_listens_on(rig, served):
    import zmq

    with zmq.Context() as context, context.socket(zmq.REQ) as socket:
        socket.setsockopt(zmq.LINGER, 0)
        socket.connect(f"tcp://127.0.0.1:{rig.release_port}")
        for sent in (b"nonsense", link._encode_command(TrackerCommand(by=LEE, act="restart"))):
            socket.send(sent)
            assert socket.poll(5000) and b'"taken": false' in socket.recv()
    assert served.dispatch(TrackerCommand(by=LEE, act="released"))[1]["status"] == "sent"


def test_where_a_command_came_from_is_the_servers_to_say():
    body = {"kind": "tracker", "act": "fixed", "confirmed": 3, "where": "a page's own word"}
    with pytest.raises(serve.BadCommand):
        serve.parse_command(body, KIT)
    del body["where"]
    assert serve.parse_command(body, KIT).confirmed == 3
    for bad in ({"confirmed": True}, {"confirmed": "3"}, {"act": "free"}):
        with pytest.raises(serve.BadCommand):
            serve.parse_command({**body, **bad}, KIT)
