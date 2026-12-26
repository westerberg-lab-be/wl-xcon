"""**The wire to wl-xgaze's own program, tried** (XC-971): msgpack over ZeroMQ, `open`, `state` and `close`,
and its live samples read. **Skipped without that program**: `WLX_XGAZE_RUN` names its built `xgaze-run`,
and `WLX_XGAZE_EYES` a folder with simulated eyes (`left.ximg`, `right.ximg`, `settings.toml`).

Tried on 2026-12-25 with wl-xgaze's `f3cba6b`, which is **the program from before the eye box**: it knows
nothing of `head`, `without_eyes` or `order`, the commands that say what lights a lamp. So no wire of ours
is built on it, `xgaze.named` still refuses an address, and the last test here says when that changes.
What it says of its commands is the same at its `2419076`."""

from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import time
from pathlib import Path

import pytest

from wl_xcon import xgaze
from wl_xcon.eyelamp import FIXED
from wl_xcon.xgazelive import LiveSource

RUN, EYES = os.environ.get("WLX_XGAZE_RUN"), os.environ.get("WLX_XGAZE_EYES")
pytestmark = pytest.mark.skipif(not (RUN and EYES), reason="no wl-xgaze program (WLX_XGAZE_RUN)")


def _free() -> int:
    with socket.socket() as one:
        one.bind(("127.0.0.1", 0))
        return one.getsockname()[1]


@pytest.fixture
def program(tmp_path):
    """The program on simulated eyes; `(ask, live, folder)`."""
    import msgpack
    import zmq

    control, live = _free(), LiveSource(0)
    (tmp_path / "video").mkdir()
    eyes = Path(EYES)
    running = subprocess.Popen(
        [RUN, "--", "--left", f"sim:{eyes / 'left.ximg'}", "--right", f"sim:{eyes / 'right.ximg'}",
         "--settings", str(eyes / "settings.toml"), "--to", f"127.0.0.1:{live.port}",
         "--control", f"127.0.0.1:{control}", "--pictures", f"127.0.0.1:{_free()}",
         "--storage", f"video={tmp_path / 'video'}", "--lamp", "simulated"],
        stdout=subprocess.DEVNULL, stderr=(tmp_path / "said").open("w"))
    context, count = zmq.Context(), [0]

    def ask(do: str, **fields) -> dict:
        count[0] += 1
        with context.socket(zmq.DEALER) as wire:  # A connection of its own for each, gone with it.
            wire.setsockopt(zmq.LINGER, 0)
            wire.connect(f"tcp://127.0.0.1:{control}")
            wire.send(msgpack.packb({"v": 1, "id": count[0], "do": do, **fields}))
            assert wire.poll(20_000), (tmp_path / "said").read_text()[-2000:]
            answer = msgpack.unpackb(wire.recv())
        assert (answer["v"], answer["id"]) == (1, count[0])
        return answer

    try:
        yield ask, live, tmp_path
    finally:
        running.send_signal(signal.SIGINT)
        try:
            running.wait(20)
        except subprocess.TimeoutExpired:
            running.kill()
        live.close()
        context.term()


def test_a_session_opens_is_said_and_closes_over_the_real_wire(program):
    ask, live, root = program
    until = time.monotonic() + 30
    sample = None
    while sample is None or not sample.left.valid and not sample.right.valid:
        assert time.monotonic() < until, (sample, live.refused, (root / "said").read_text()[-2000:])
        sample = live.poll(0.0) or sample
        if live._last is not None and time.monotonic() > until - 25:
            break  # Its samples read, whatever its clock without our time says of them.
    assert live._last is not None and live.refused == 0 and live.doubted == (0, 0)
    folder = root / "2027-01-14_01"
    folder.mkdir()
    names = dict(who="Kit", session=folder.name, animal="testmonk")
    opened = ask("open", **names, folder=str(folder / xgaze.FOLDER))
    if not opened["ok"]:  # A program of before version 2 of its files names its folder otherwise.
        (named,) = re.findall(r"ends in /(\w+)", str(opened))
        opened = ask("open", **names, folder=str(folder / named))
    assert opened["ok"] and opened["recording"] == 1, opened
    state = ask("state")
    assert state["ok"] and state["recording"]["session"] == folder.name, state
    assert ask("close", who="automatic")["ok"] is False
    closed = ask("close", who="wl-xcon", over=True)
    assert closed["ok"] and closed["recording"] == 1, closed


def test_it_does_not_know_yet_what_lights_a_lamp_so_no_address_is_taken(program):
    """The day this fails, its commands of part 7 are there: build the wire (XC-971)."""
    ask, _, _ = program
    assert ask("head", who="Kit", head=FIXED, confirmed=True)["ok"] is False
    state = ask("state")
    assert "highest_order" not in state and xgaze.State.read(state) is None
    with pytest.raises(xgaze.Unwired):
        xgaze.named("127.0.0.1:47002")
