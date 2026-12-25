"""The trial stream (`wl_xcon/trialstream.py`): each trial's record line, published at the trial
boundary on a socket of its own, for the live-analysis PC (wl-xlivefeed's plan, Task 2).

What these tests pin, each from the plan's Global Constraints or the PI's ruling:

- **The line on the wire is the line in the file**, byte for byte without its `\\n`, behind an
  envelope of exactly seven keys (the plan's Call 2).
- **The record does not move**: `trials.jsonl`, and every other file of the record, byte-identical
  with the stream off, on with no reader, and on with a reader that never reads.
- **No trial waits on the stream**: a reader that never reads cannot hold an offer, and a broken
  socket never reaches the trial loop.
- **The offer is at the boundary and nowhere else**, read from the code with `ast`.
- **The PI's ruling, "Require a key" (2026-12-06), with separate keys** (the controller's ruling
  on Task 2's review): the rig holds the stream's keypair and lists each reader's public key; a
  listed reader sees every line, an unlisted one with a valid keypair sees nothing, a reader
  removed from the list sees nothing once the stream starts again, and with no ZAP handler
  nobody is let in.

The pop-out search is read from wl-xtasks (`test_popout_search.XTASKS`), as its own tests read it.
"""

from __future__ import annotations

import ast
import contextlib
import gc
import importlib
import json
import threading
import time
import weakref
from pathlib import Path

import pytest

zmq = pytest.importorskip("zmq")
import zmq.auth  # noqa: E402
from zmq.utils import z85  # noqa: E402

import test_popout_search as popout  # noqa: E402
from wl_xcon.actor import Box  # noqa: E402
from wl_xcon.dio import Simulated as Card  # noqa: E402
from wl_xcon.link import Simulated, Stop  # noqa: E402
from wl_xcon.levels import Position  # noqa: E402
from wl_xcon.record import SessionRecord  # noqa: E402
from wl_xcon.taskd import Session  # noqa: E402
from wl_xcon.welfare import Simulated as Pump  # noqa: E402

class _Module:
    """`wl_xcon.trialstream`, imported as each test first reaches it, so a missing module fails
    each test that needs it rather than erroring the whole file at collection."""

    def __getattr__(self, name: str):
        return getattr(importlib.import_module("wl_xcon.trialstream"), name)


trialstream = _Module()

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "wl_xcon"
LOOPBACK = "tcp://127.0.0.1:0"
#: The seven keys of the plan's Call 2, and nothing else.
ENVELOPE_KEYS = {"schema", "publisher", "seq", "session", "task", "run", "demo"}
#: The host clock's reading in these sessions, so a record's `clock.jsonl` is the same in every
#: run and the whole folder can be compared byte for byte; its `CLOCK_MONOTONIC` too, which
#: `words.jsonl` holds beside each word since the kiosk plan's Task 2 (`codelog.Timed`'s `mono`).
HOST = 1_700_000_000.0
TRIALS = 30

needs_xtasks = pytest.mark.skipif(
    popout.XTASKS is None,
    reason="no wl-xtasks checkout holding tasks/popout_search.py; the pop-out search is read there",
)


# --- Helpers -------------------------------------------------------------------------------------


@pytest.fixture
def steady(monkeypatch):
    """`hostclock`'s steady clock held, so an open's reading, taken on a thread of its own, is dated
    alike in every run."""
    from wl_xcon import hostclock

    monkeypatch.setattr(hostclock, "_monotonic", lambda: 0.0)


class _StopAt(Simulated):
    """A person's stop, queued at drain `stop`: `stop - 1` trials, one drain a boundary."""

    def __init__(self, stop: int) -> None:
        super().__init__()
        self.stop, self.drains = stop, 0

    def drain(self) -> list:
        self.drains += 1
        if self.drains == self.stop:
            self.queue(Stop(by=Box("jake")))
        return super().drain()


def _session(root: Path, *, stream=None, seed: int = 5) -> Session:
    """The pop-out search on the simulated eye, `TRIALS` trials, its walls fixed, its stream
    `stream` (`Off` when `None`), not yet run."""
    session = Session(popout._spec(root, seed=seed), card=Card(), pump=Pump(),
                      link=_StopAt(TRIALS + 1), host_time=lambda: HOST)
    if stream is not None:
        session.trial_stream = stream
    session.wall_clock = lambda: 1_700_000_000.0 + session.now()
    session._words._mono_clock = lambda: HOST
    session.left_cage(at=session.wall_now())
    session.head_fixed(at=session.wall_now())
    return session


def _lines(session: Session, name: str = "trials.jsonl") -> list[bytes]:
    return (session.directory / name).read_bytes().splitlines()


class _Keys:
    """The rig's key, read back from its file, and its listed readers' keys by name; `reader` is
    the first."""

    def __init__(self, rig, readers: dict, folder: Path) -> None:
        self.rig, self.readers, self.folder = rig, readers, folder
        self.reader = next(iter(readers.values()))


def _keys(tmp_path: Path, *names: str) -> _Keys:
    """The rig's key and one listed reader's key per name (`live-pc` alone by default), made
    for the test in a folder of its own."""
    folder = tmp_path / "keys"
    trialstream.make_rig_key(folder / "rig.key")
    readers = {name: trialstream.make_reader_key(folder / f"{name}.key", rig=folder / "rig.key",
                                                 name=name)
               for name in (names or ("live-pc",))}
    return _Keys(trialstream.read_rig_key(folder / "rig.key"), readers, folder)


@pytest.fixture
def readers():
    """Make SUB sockets in a context of the test's own, each closed and the context terminated
    at teardown. `make(endpoint, security)`: `security` is a `trialstream.ReaderKey` (a reader's
    own key), `None` (no security at all), or `(server_public, public, secret)`, a CURVE client's
    own choice of keys."""
    context = zmq.Context()
    made: list = []

    def make(endpoint: str, security):
        sub = context.socket(zmq.SUB)
        made.append(sub)
        sub.setsockopt(zmq.LINGER, 0)
        if isinstance(security, trialstream.ReaderKey):
            trialstream.keyed(sub, security)
        elif security is not None:
            server, public, secret = security
            sub.curve_serverkey, sub.curve_publickey, sub.curve_secretkey = server, public, secret
        sub.setsockopt(zmq.SUBSCRIBE, b"")
        sub.connect(endpoint)
        return sub

    yield make
    for sub in made:
        sub.close(linger=0)
    context.term()


def _joined(stream, sub, *, within: float = 10.0) -> None:
    """Wait until `sub` receives what `stream`'s own socket sends, so no line offered after this
    is lost to a subscription still in flight (ZeroMQ's slow joiner). The probes go out on the
    socket directly, so they take no `seq`, and every one received is read away."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        stream._out.send_multipart([b"probe", b""])
        if sub.poll(20):
            break
    else:
        raise AssertionError(f"no probe reached the reader within {within:g} s")
    while sub.poll(100):
        assert sub.recv_multipart()[0] == b"probe"


def _read_all(sub, count: int, *, within: float = 30.0) -> list:
    """`count` messages from `sub`, or as many as came within `within` seconds."""
    got, deadline = [], time.monotonic() + within
    while len(got) < count and time.monotonic() < deadline:
        if sub.poll(50):
            got.append(sub.recv_multipart())
    return got


def _offer(stream, n: int, *, start: int = 0) -> None:
    for i in range(start, start + n):
        stream.offer(json.dumps({"i": i}), session="2027-01-14_01", task="t", run=0, demo=False)


# --- The line on the wire --------------------------------------------------------------------


@needs_xtasks
def test_the_line_on_the_wire_is_the_line_in_the_file(tmp_path, readers):
    """Call 2: each message is two parts; part 1 is the `trials.jsonl` line's bytes without its
    `\\n`, in the file's order; part 0 is the envelope, its seven keys exactly, `seq` from 0, the
    folder's session id, and the task its trial's start row names."""
    keys = _keys(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        sub = readers(stream.endpoint, keys.reader)
        _joined(stream, sub)
        got: list = []
        reader = threading.Thread(target=lambda: got.extend(_read_all(sub, TRIALS)), daemon=True)
        reader.start()
        session = _session(tmp_path, stream=stream)
        session.run()
        reader.join(timeout=60)
        assert not reader.is_alive()

    lines = _lines(session)
    assert len(lines) == TRIALS
    assert [len(message) for message in got] == [2] * TRIALS
    assert [line for _, line in got] == lines, "the stream's lines are the file's, byte for byte"
    starts = {row["trial_number"]: row["task"] for row in map(json.loads, _lines(
        session, "trial_starts.jsonl"))}
    envelopes = [json.loads(envelope) for envelope, _ in got]
    for seq, (envelope, line) in enumerate(zip(envelopes, lines)):
        assert set(envelope) == ENVELOPE_KEYS
        assert envelope["schema"] == trialstream.SCHEMA == 1
        assert envelope["seq"] == seq
        assert envelope["publisher"] == stream.publisher and len(stream.publisher) == 16
        int(stream.publisher, 16)
        assert envelope["session"] == session.spec.session_id == session.directory.parent.name
        assert envelope["task"] == starts[json.loads(line)["trial_number"]]
        assert envelope["run"] == json.loads(line)["run"] == 0
        assert envelope["demo"] is False
    assert (stream.seq, stream.sent, stream.dropped, stream.failed) == (TRIALS, TRIALS, 0, 0)


@needs_xtasks
def test_the_record_is_byte_identical_with_the_stream_on_or_off(tmp_path, readers, steady):
    """Global Constraints, "the record does not move": one seed, three runs -- `Off`; a stream
    nobody reads; a stream whose (keyed) reader connects and never reads, `hwm=1`. Every file of
    the record folder is byte-identical across the three (the host clock is held, so
    `clock.jsonl`'s `host` stamps agree too), and so is the trial count."""
    keys = _keys(tmp_path)
    folders, counts = [], []
    off = _session(tmp_path / "off")
    off.run()
    folders.append(off.directory)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        unread = _session(tmp_path / "nobody", stream=stream)
        unread.run()
        folders.append(unread.directory)
        counts.append(stream.seq)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1, key=keys.rig) as stream:
        sub = readers(stream.endpoint, keys.reader)
        _joined(stream, sub)
        stuck = _session(tmp_path / "stuck", stream=stream)
        stuck.run()
        folders.append(stuck.directory)
        counts.append(stream.seq)

    names = sorted(path.name for path in folders[0].iterdir())
    assert "trials.jsonl" in names and "clock.jsonl" in names
    for folder in folders[1:]:
        assert sorted(path.name for path in folder.iterdir()) == names
        for name in names:
            assert (folder / name).read_bytes() == (folders[0] / name).read_bytes(), name
    assert counts == [TRIALS, TRIALS] and len(_lines(off)) == TRIALS


# --- No trial waits on the stream ------------------------------------------------------------


def test_no_trial_waits_on_a_subscriber_that_never_reads(tmp_path, readers):
    """A reader that joined and never reads, at `hwm=1`: 10,000 offers on a worker thread finish
    well inside 30 s, each counted sent or dropped. A blocking send would leave the worker
    running, and the bounded join turns that into a failure, never a hung suite."""
    keys = _keys(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1, key=keys.rig) as stream:
        sub = readers(stream.endpoint, keys.reader)
        _joined(stream, sub)
        worker = threading.Thread(target=_offer, args=(stream, 10_000), daemon=True)
        worker.start()
        worker.join(timeout=30)
        assert not worker.is_alive(), "an offer waited on a reader that never reads"
        assert stream.seq == 10_000
        assert stream.dropped + stream.sent == 10_000
        assert stream.failed == 0


@needs_xtasks
def test_a_broken_socket_never_reaches_the_trial_loop(steady, tmp_path, monkeypatch):
    """Every send raises `zmq.ZMQError`: the session runs to its trial count, each offer is
    counted `failed`, and its record is the `Off` run's, byte for byte."""
    keys = _keys(tmp_path)
    off = _session(tmp_path / "off")
    off.run()
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        def broken(*args, **kwargs):
            raise zmq.ZMQError(zmq.ENOTSOCK, "broken on purpose")

        monkeypatch.setattr(stream._out, "send_multipart", broken)
        session = _session(tmp_path / "broken", stream=stream)
        session.run()
        assert (stream.seq, stream.sent, stream.dropped, stream.failed) == (
            TRIALS, 0, 0, TRIALS)
    assert len(_lines(session)) == TRIALS
    for path in off.directory.iterdir():
        assert (session.directory / path.name).read_bytes() == path.read_bytes(), path.name


def test_an_offer_never_raises_whatever_the_socket_does(tmp_path, monkeypatch):
    """`zmq.Again` is `dropped`, any other `zmq.ZMQError` is `failed`, and so is anything else a
    send could raise: nothing goes back to the trial loop."""
    keys = _keys(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1, key=keys.rig) as stream:
        raised = iter([zmq.Again(), zmq.ZMQError(zmq.EFSM), RuntimeError("anything")])

        def flaky(*args, **kwargs):
            raise next(raised)

        monkeypatch.setattr(stream._out, "send_multipart", flaky)
        _offer(stream, 3)
        assert (stream.seq, stream.sent, stream.dropped, stream.failed) == (3, 0, 1, 2)
    # And after `close`, an offer is still counted, never raised.
    _offer(stream, 1)
    assert (stream.seq, stream.failed) == (4, 3)


def test_seq_rises_on_every_offer_sent_or_dropped(tmp_path, readers, monkeypatch):
    """`seq` counts offers, not sends: a dropped or failed line takes its number, so the reader
    sees the gap as a gap (Review Focus 2)."""
    keys = _keys(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        sub = readers(stream.endpoint, keys.reader)
        _joined(stream, sub)
        _offer(stream, 2)
        real = stream._out.send_multipart
        outcomes = iter([zmq.Again(), zmq.ZMQError(zmq.EFSM)])

        def once_each(*args, **kwargs):
            raise next(outcomes)

        monkeypatch.setattr(stream._out, "send_multipart", once_each)
        _offer(stream, 2, start=2)
        monkeypatch.setattr(stream._out, "send_multipart", real)
        _offer(stream, 2, start=4)
        got = _read_all(sub, 4, within=10)
    assert [json.loads(envelope)["seq"] for envelope, _ in got] == [0, 1, 4, 5]
    assert [json.loads(line)["i"] for _, line in got] == [0, 1, 4, 5]
    assert (stream.seq, stream.sent, stream.dropped, stream.failed) == (6, 4, 1, 1)


# --- At the boundary, and nowhere else -------------------------------------------------------


def _parsed(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _is_offer(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "offer" and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "trial_stream")


def _statement_lists(node: ast.AST):
    for child in ast.walk(node):
        for name in ("body", "orelse", "finalbody"):
            block = getattr(child, name, None)
            if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
                yield block


def test_the_offer_is_at_the_boundary_and_nowhere_else():
    """Global Constraints, "no trial waits on the stream": `.offer(` on a `trial_stream` is
    called in the package only by the trial loops, once in each: `Session.trials` (`Session.run`
    drives it, and a kiosk its lanes', since the kiosk plan's Task 4) and, since the eye-calibration
    block's Task 8, `Session._calibrate`, the block's own pass through the same boundary and trial
    player, and since its Task 11 `Session._step_aside`, a rerun of the dots in the middle of a
    task's run, through them too; each as the statement right after the one that assigns
    `record.trial(...)`'s return --
    after the line is written and flushed, never in a frame. And `trialstream` is imported by no
    module of the frame loop."""
    found = []
    for path in sorted(PACKAGE.glob("*.py")):
        for node in ast.walk(_parsed(path)):
            if _is_offer(node):
                found.append((path.name, node.lineno))
    assert len(found) == 3 and {name for name, _ in found} == {"taskd.py"}, found

    taskd = _parsed(PACKAGE / "taskd.py")
    (session,) = [n for n in taskd.body if isinstance(n, ast.ClassDef) and n.name == "Session"]
    for loop in ("trials", "_calibrate", "_step_aside"):
        (run,) = [n for n in session.body if isinstance(n, ast.FunctionDef) and n.name == loop]
        placed = []
        for block in _statement_lists(run):
            for at, statement in enumerate(block):
                if isinstance(statement, ast.Expr) and _is_offer(statement.value):
                    placed.append((block, at))
        assert len(placed) == 1, f"the offer is in Session.{loop}"
        block, at = placed[0]
        before = block[at - 1]
        assert at > 0 and isinstance(before, ast.Assign), ast.dump(before)
        call = before.value
        assert (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and call.func.attr == "trial" and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "record"), f"right after the line is written ({loop})"

    for name in ("run", "gaze", "display", "shm", "pointer", "simeye"):
        for node in ast.walk(_parsed(PACKAGE / f"{name}.py")):
            if isinstance(node, ast.Import):
                assert not any("trialstream" in alias.name for alias in node.names), name
            elif isinstance(node, ast.ImportFrom):
                assert "trialstream" not in (node.module or ""), name
                assert not any(alias.name == "trialstream" for alias in node.names), name


def test_the_stream_opens_one_network_socket_a_pub_and_its_key_gate(tmp_path, monkeypatch):
    """The plan's "binds one PUB and nothing else", under the PI's key ruling and the review's
    relay (2026-12-06, I1): the one socket any other host can reach is the PUB. The others are
    in-process alone, which nothing off this process can reach: the key's gate, a REP bound on
    ZAP's own address (RFC 27), and the relay's PULL, which the stream's PUSH connects to. Read
    from the code with `ast`, and at run time by a spy on `zmq.Context.socket` and
    `zmq.Socket.bind`."""
    keys = _keys(tmp_path)
    sockets = [node for node in ast.walk(_parsed(PACKAGE / "trialstream.py"))
               if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
               and node.func.attr == "socket"]
    kinds = sorted(ast.unparse(node.args[0]) for node in sockets)
    assert kinds == ["zmq.PUB", "zmq.PULL", "zmq.PUSH", "zmq.REP"], kinds
    binds = [ast.unparse(node.args[0]) for node in ast.walk(_parsed(PACKAGE / "trialstream.py"))
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and node.func.attr == "bind"]
    assert sorted(binds) == ["ZAP_ENDPOINT", "self._endpoint", "self._inbound"], binds
    assert trialstream.ZAP_ENDPOINT == "inproc://zeromq.zap.01"

    made, bound = [], []
    real_socket, real_bind = zmq.Context.socket, zmq.Socket.bind

    def socket(self, kind, *args, **kwargs):
        made.append(kind)
        return real_socket(self, kind, *args, **kwargs)

    def bind(self, address):
        bound.append((self.type, address))
        return real_bind(self, address)

    monkeypatch.setattr(zmq.Context, "socket", socket)
    monkeypatch.setattr(zmq.Socket, "bind", bind)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        inbound = f"inproc://wlx-trial-stream-{stream.publisher}"
    assert sorted(made) == sorted([zmq.PUB, zmq.REP, zmq.PULL, zmq.PUSH]), made
    assert sorted(bound) == sorted([(zmq.PUB, LOOPBACK), (zmq.REP, "inproc://zeromq.zap.01"),
                                    (zmq.PULL, inbound)])
    assert [bind for bind in bound if not bind[1].startswith("inproc://")] == [
        (zmq.PUB, LOOPBACK)]


# --- The envelope, and the record's line ------------------------------------------------------


#: `frames(LINE, ...)` on the fixed input below, committed. A key renamed, added or dropped, or the
#: framing changed, fails it, and `SCHEMA` rises with it (the plan's Call 1).
PINNED = (
    b'{"demo":false,"publisher":"0123456789abcdef","run":2,"schema":1,"seq":41,'
    b'"session":"2027-01-14_01","task":"popout_search"}',
    b'{"index":3,"outcome":"correct"}',
)


def test_the_envelope_is_pinned():
    """Call 2's envelope, compact JSON with sorted keys, and the line's UTF-8 bytes as given."""
    made = trialstream.frames('{"index":3,"outcome":"correct"}', publisher="0123456789abcdef",
                              seq=41, session="2027-01-14_01", task="popout_search", run=2,
                              demo=False)
    assert made == PINNED
    assert set(json.loads(made[0])) == ENVELOPE_KEYS
    renamed = PINNED[0].replace(b'"seq"', b'"sequence"')
    assert (renamed, PINNED[1]) != made, "a renamed key is a different envelope"
    assert trialstream.frames("é", publisher="p", seq=0, session="s", task="t", run=0,
                              demo=True)[1] == "é".encode("utf-8")


def test_last_line_is_the_written_line(tmp_path):
    """`SessionRecord.last_line` is the string `trial()` wrote, before its `\\n`: what the
    stream offers is the file's line by construction, not a second serialization of it."""
    record = SessionRecord.open(tmp_path, "2027-01-14_01", "A")
    assert record.last_line is None
    for index in (1, 2):
        record.trial(index=index, outcome="correct", params={"fix_hold": 0.3}, run=0,
                     position=Position.lone(index), fluid_ml=0.0, last_reward_at=None, placed=())
        written = (record.directory / "trials.jsonl").read_text(encoding="utf-8")
        assert written.endswith("\n")
        assert record.last_line + "\n" == written.splitlines(keepends=True)[-1]
        assert json.loads(record.last_line)["index"] == index


def test_off_offers_nothing_and_has_no_endpoint():
    """The default, `Session.trial_stream`: no socket, no endpoint, and an offer is nothing."""
    off = trialstream.Off()
    assert off.endpoint is None
    assert off.offer("{}", session="s", task="t", run=0, demo=False) is None
    with off as same:
        assert same is off


def test_a_session_streams_nothing_by_default(tmp_path):
    session = Session(popout._spec(tmp_path, seed=1), card=Card(), pump=Pump())
    assert isinstance(session.trial_stream, trialstream.Off)


# --- The keys (the PI, 2026-12-06: "Require a key"; separate keys) -----------------------------


def _strangers(keys: _Keys) -> dict:
    """Readers the rig does not list, each as `readers` takes its security."""
    other_public, other_secret = zmq.curve_keypair()
    _, wrong_secret = zmq.curve_keypair()
    return {
        "no security at all": None,
        "a keypair of its own, not knowing the rig's public key": (
            other_public, other_public, other_secret),
        "a listed reader's public key, without its secret": (
            keys.rig.public, keys.reader.public, wrong_secret),
        "the rig's own public key as its own, without its secret": (
            keys.rig.public, keys.rig.public, wrong_secret),
    }


def _unlisted(keys: _Keys):
    """A reader with a valid keypair of its own and the rig's public key, whom the rig does not
    list: exactly what a listed reader holds, but for the list."""
    public, secret = zmq.curve_keypair()
    return trialstream.ReaderKey(public=public, secret=secret, rig=keys.rig.public)


def _heard(stream, listening: dict, *, lines: int = 20) -> dict:
    """Offer `lines` lines over a second, then half a second more: how many lines each of
    `listening`'s readers holds, read away (a probe of `_joined`'s is no line)."""
    for i in range(lines):
        _offer(stream, 1, start=i)
        time.sleep(0.05)
    time.sleep(0.5)
    heard = {}
    for name, sub in listening.items():
        got = 0
        while sub.poll(0):
            got += sub.recv_multipart()[0] != b"probe"
        heard[name] = got
    return heard


def test_a_listed_reader_receives_and_an_unlisted_one_with_a_valid_keypair_gets_nothing(
        tmp_path, readers):
    """**The ruling's first two cases.** A listed reader gets every line. A reader holding a
    valid keypair of its own and the rig's public key, which the rig does not list, gets nothing:
    the gate refuses it, and `refused >= 1` proves the gate was asked. So do four other
    strangers: one with no security, one with keys that do not know the rig, one that claims a
    listed reader's public key without its secret, and one that claims the rig's own."""
    keys = _keys(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        strangers = {name: readers(stream.endpoint, security)
                     for name, security in _strangers(keys).items()}
        unlisted = readers(stream.endpoint, _unlisted(keys))
        sub = readers(stream.endpoint, keys.reader)
        _joined(stream, sub)
        for i in range(20):
            _offer(stream, 1, start=i)
            time.sleep(0.05)
        got = _read_all(sub, 20, within=10)
        time.sleep(0.5)
        heard = {name: stranger.poll(0) for name, stranger in strangers.items()}
        heard["a valid keypair the rig does not list"] = unlisted.poll(0)
        refused = stream.refused
        assert stream.readers == ("live-pc",)
    assert [json.loads(line)["i"] for _, line in got] == list(range(20))
    assert heard == dict.fromkeys(heard, 0), heard
    assert refused >= 1, "the unlisted reader was turned away by the gate"


def test_removing_a_reader_from_the_list_stops_it(tmp_path, readers):
    """**The ruling's third case: one reader revoked alone.** The rig lists `live-pc` and
    `laptop`, and both read. `laptop`'s line is deleted from the rig's key file, and the stream
    starts again from the file: `live-pc` still reads every line, and `laptop`, its key
    unchanged, gets nothing, refused by the gate."""
    keys = _keys(tmp_path, "live-pc", "laptop")
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        both = {name: readers(stream.endpoint, key) for name, key in keys.readers.items()}
        for sub in both.values():
            _joined(stream, sub)
        before = _heard(stream, both)
    assert before == {"live-pc": 20, "laptop": 20}, before

    rig_file = keys.folder / "rig.key"
    text = rig_file.read_text(encoding="ascii")
    line = f'    laptop = "{keys.readers["laptop"].public.decode()}"\n'
    assert text.count(line) == 1
    rig_file.write_text(text.replace(line, ""), encoding="ascii")
    revoked = trialstream.read_rig_key(rig_file)
    assert [reader.name for reader in revoked.readers] == ["live-pc"]

    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=revoked) as stream:
        both = {name: readers(stream.endpoint, key) for name, key in keys.readers.items()}
        _joined(stream, both["live-pc"])
        after = _heard(stream, both)
        refused = stream.refused
    assert after == {"live-pc": 20, "laptop": 0}, after
    assert refused >= 1, "the removed reader was turned away by the gate"


def test_with_no_gate_nobody_is_let_in(tmp_path, readers, monkeypatch):
    """**Fail closed.** Without a ZAP handler, libzmq's CURVE server lets in any reader that knows
    the server's public key unless the domain is enforced (`ZMQ_ZAP_ENFORCE_DOMAIN`; libzmq
    4.3.5's `curve_server.cpp`, `process_initiate`). Here the gate binds where libzmq never asks,
    and even the listed reader gets nothing."""
    keys = _keys(tmp_path)
    monkeypatch.setattr("wl_xcon.trialstream.ZAP_ENDPOINT", "inproc://not-the-zap-address")
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        sub = readers(stream.endpoint, keys.reader)
        for i in range(20):
            _offer(stream, 1, start=i)
            time.sleep(0.05)
        time.sleep(0.5)
        assert sub.poll(0) == 0
        assert stream.admitted == 0


def test_the_gate_answers_only_listed_readers(tmp_path):
    """The ZAP reply (RFC 27): 200 for CURVE in this stream's domain with a listed reader's
    public key, its name the user id; 400 for anything else, the request id echoed; 500 for a
    request too short to answer."""
    first, second = (z85.decode(zmq.curve_keypair()[0]) for _ in range(2))
    allowed = {first: "live-pc", second: "laptop"}
    other = z85.decode(zmq.curve_keypair()[0])

    def request(*, version=b"1.0", domain=trialstream.ZAP_DOMAIN.encode(), mechanism=b"CURVE",
                credentials=(first,)):
        return [version, b"id-7", domain, b"127.0.0.1", b"", mechanism, *credentials]

    def answer(frames):
        reply = trialstream._answer(frames, allowed)
        assert reply[0] == b"1.0" and len(reply) == 6
        return reply[1], reply[2], reply[4]

    assert answer(request()) == (b"id-7", b"200", b"live-pc")
    assert answer(request(credentials=(second,))) == (b"id-7", b"200", b"laptop")
    assert answer(request(credentials=(other,))) == (b"id-7", b"400", b"")
    assert answer(request(credentials=())) == (b"id-7", b"400", b"")
    assert answer(request(credentials=(first, first))) == (b"id-7", b"400", b"")
    assert answer(request(mechanism=b"NULL", credentials=())) == (b"id-7", b"400", b"")
    assert answer(request(mechanism=b"PLAIN", credentials=(b"u", b"p"))) == (b"id-7", b"400", b"")
    assert answer(request(domain=b"elsewhere")) == (b"id-7", b"400", b"")
    assert answer(request(version=b"2.0")) == (b"id-7", b"400", b"")
    assert trialstream._answer(request(), {})[2] == b"400", "an empty list admits nobody"
    assert answer([b"1.0"])[:2] == (b"", b"500")


def test_keys_made_here_are_read_back_and_by_pyzmq(tmp_path):
    """Both files are ZeroMQ secret certificates (the ZPL form `zmq.auth.create_certificates`
    writes), each readable by its owner only, so pyzmq's own `zmq.auth.load_certificate` loads
    either. The reader's file names the rig's public key, and the rig's lists the reader."""
    rig_file, reader_file = tmp_path / "rig.key", tmp_path / "live-pc.key"
    rig = trialstream.make_rig_key(rig_file)
    assert rig.readers == ()
    reader = trialstream.make_reader_key(reader_file, rig=rig_file, name="live-pc")
    for path in (rig_file, reader_file):
        assert path.stat().st_mode & 0o777 == 0o600, path
    assert trialstream.read_reader_key(reader_file) == reader
    assert reader.rig == rig.public and reader.public != rig.public
    read = trialstream.read_rig_key(rig_file)
    assert (read.public, read.secret) == (rig.public, rig.secret)
    assert read.readers == (trialstream.Reader(name="live-pc", public=reader.public),)
    assert zmq.auth.load_certificate(rig_file) == (rig.public, rig.secret)
    assert zmq.auth.load_certificate(reader_file) == (reader.public, reader.secret)
    for key in (rig, read, reader):
        assert key.secret.decode() not in repr(key) and key.secret.decode() not in str(key)


def test_a_key_file_is_never_overwritten_and_a_refused_reader_writes_nothing(tmp_path):
    rig_file, reader_file = tmp_path / "rig.key", tmp_path / "live-pc.key"
    rig = trialstream.make_rig_key(rig_file)
    with pytest.raises(trialstream.KeyRefused, match="already exists"):
        trialstream.make_rig_key(rig_file)
    reader = trialstream.make_reader_key(reader_file, rig=rig_file, name="live-pc")
    listed = rig_file.read_bytes()
    with pytest.raises(trialstream.KeyRefused, match="already exists"):
        trialstream.make_reader_key(reader_file, rig=rig_file, name="laptop")
    assert rig_file.read_bytes() == listed, "a reader refused is not listed"
    assert trialstream.read_reader_key(reader_file) == reader
    assert trialstream.read_rig_key(rig_file).public == rig.public


def test_a_reader_is_added_only_under_a_new_name_at_the_end_of_the_list(tmp_path):
    """A name that is no name, one listed already, or a rig file whose list is not its last
    section: refused, the reader's file not made and the rig's file unchanged. A rig file
    without its last newline still takes the reader on a line of its own."""
    rig_file = tmp_path / "rig.key"
    trialstream.make_rig_key(rig_file)
    trialstream.make_reader_key(tmp_path / "a.key", rig=rig_file, name="live-pc")
    listed = rig_file.read_bytes()
    for name, said in (("", "is not one"), ("../x", "is not one"), ("a b", "is not one"),
                       ("x" * 65, "is not one"), ("live-pc", "already")):
        with pytest.raises(trialstream.KeyRefused, match=said):
            trialstream.make_reader_key(tmp_path / "b.key", rig=rig_file, name=name)
        assert not (tmp_path / "b.key").exists() and rig_file.read_bytes() == listed, name

    rig_file.write_bytes(listed + b"extra\n")
    with pytest.raises(trialstream.KeyRefused, match="not its last section"):
        trialstream.make_reader_key(tmp_path / "b.key", rig=rig_file, name="laptop")
    assert not (tmp_path / "b.key").exists()

    rig_file.write_bytes(listed.rstrip(b"\n"))
    laptop = trialstream.make_reader_key(tmp_path / "b.key", rig=rig_file, name="laptop")
    assert [r.name for r in trialstream.read_rig_key(rig_file).readers] == ["live-pc", "laptop"]
    assert trialstream.read_rig_key(rig_file).readers[1].public == laptop.public


def _refusal(read, path: Path) -> str:
    with pytest.raises(trialstream.KeyRefused) as refused:
        read(path)
    return str(refused.value)


def _write(path: Path, content) -> None:
    """`content` at `path`, its owner's alone as a key file is made: a folder for `"FOLDER"`,
    nothing for `None`."""
    if content == "FOLDER":
        path.mkdir()
        return
    if isinstance(content, bytes):
        path.write_bytes(content)
    elif content is not None:
        path.write_text(content, encoding="utf-8")
    if content is not None:
        path.chmod(0o600)


def test_a_rig_key_file_that_cannot_be_the_rigs_key_is_refused_naming_it_never_its_contents(
        tmp_path):
    """As the sync box's token file is (`syncbox.Http._token`): each refusal is a sentence that
    names the file by its path and never quotes what it holds."""
    keys = _keys(tmp_path)
    secret = keys.rig.secret.decode()
    public = keys.rig.public.decode()
    pair = f'curve\n    public-key = "{public}"\n    secret-key = "{secret}"\n'
    reader = keys.reader.public.decode()
    other = zmq.curve_keypair()[0].decode()
    cases = {
        "missing": (None, "does not exist"),
        "folder": ("FOLDER", "is a folder"),
        "public-only": (f'curve\n    public-key = "{public}"\nreaders\n', "holds no secret key"),
        "not-z85": (f'curve\n    public-key = "{public}"\n    secret-key = "{secret[:-1]}~"\n'
                    f"readers\n", "not a CURVE key"),
        "short": ('curve\n    public-key = "abc"\n    secret-key = "def"\nreaders\n',
                  "not a CURVE key"),
        "halves": (f'curve\n    public-key = "{other}"\n    secret-key = "{secret}"\nreaders\n',
                   "do not belong together"),
        "binary": (b"\xff\xfe\x00", "is not"),
        "empty": ("", "holds no"),
        "no-list": (pair, "has no list of readers"),
        "empty-list": (pair + "readers\n", "lists no reader"),
        "bad-name": (pair + f'readers\n    a/b = "{reader}"\n', "whose name is not one"),
        "twice": (pair + f'readers\n    a = "{reader}"\n    a = "{other}"\n', "the reader a twice"),
        "not-a-key": (pair + 'readers\n    a = "abc"\n', "reader a has no CURVE public key"),
        "own": (pair + f'readers\n    a = "{public}"\n', "the rig's own public key"),
        "shared": (pair + f'readers\n    a = "{reader}"\n    b = "{reader}"\n',
                   "one public key for two readers, a and b"),
        "a-readers": ((keys.folder / "live-pc.key").read_text(), "is a reader's key"),
    }
    for name, (content, expected) in cases.items():
        path = tmp_path / f"{name}.key"
        _write(path, content)
        sentence = _refusal(trialstream.read_rig_key, path)
        assert expected in sentence, (name, sentence)
        assert str(path) in sentence, (name, sentence)
        assert secret not in sentence and secret[:-1] not in sentence, name


def test_a_reader_key_file_that_cannot_be_a_readers_key_is_refused_naming_it(tmp_path):
    keys = _keys(tmp_path)
    mine = (keys.folder / "live-pc.key").read_text()
    secret = keys.reader.secret.decode()
    cases = {
        "missing": (None, "does not exist"),
        "the-rigs": ((keys.folder / "rig.key").read_text(), "is the rig's key"),
        "no-rig": (mine.split("stream\n")[0], "names no rig"),
        "bad-rig": (mine.replace(keys.rig.public.decode(), "abc"), "rig-public-key is not a CURVE"),
        "halves": (mine.replace(keys.reader.public.decode(), zmq.curve_keypair()[0].decode()),
                   "do not belong together"),
    }
    for name, (content, expected) in cases.items():
        path = tmp_path / f"{name}.key"
        _write(path, content)
        sentence = _refusal(trialstream.read_reader_key, path)
        assert expected in sentence, (name, sentence)
        assert str(path) in sentence, (name, sentence)
        assert secret not in sentence and keys.rig.secret.decode() not in sentence, name


def test_a_key_file_inside_a_checkout_is_refused(tmp_path):
    """One `git add` from public, as `serve.read_token` refuses the /health token there."""
    keys = _keys(tmp_path)
    checkout = tmp_path / "repo"
    (checkout / ".git").mkdir(parents=True)
    (checkout / "keys").mkdir()
    for made in ("rig.key", "live-pc.key"):
        (checkout / "keys" / made).write_bytes((keys.folder / made).read_bytes())
    assert "inside a git checkout" in _refusal(trialstream.read_rig_key,
                                               checkout / "keys" / "rig.key")
    assert "inside a git checkout" in _refusal(trialstream.read_reader_key,
                                               checkout / "keys" / "live-pc.key")
    with pytest.raises(trialstream.KeyRefused, match="inside a git checkout"):
        trialstream.make_rig_key(checkout / "new.key")
    with pytest.raises(trialstream.KeyRefused, match="inside a git checkout"):
        trialstream.make_reader_key(checkout / "new.key", rig=keys.folder / "rig.key", name="b")
    assert [r.name for r in trialstream.read_rig_key(keys.folder / "rig.key").readers] == [
        "live-pc"], "a reader refused is not listed"


def test_the_stream_takes_tcp_only_and_the_rigs_key_listing_a_reader(tmp_path):
    """CURVE secures TCP (zmq_setsockopt(3), `ZMQ_CURVE_SERVER`: "when using the TCP
    transport"), so only `tcp://` is taken; and there is no stream without the rig's key, nor
    one with a key that lists nobody."""
    keys = _keys(tmp_path)
    for endpoint in ("ipc:///tmp/wlx-stream", "inproc://stream", "garbage", ""):
        with pytest.raises(ValueError, match="tcp://"):
            trialstream.ZmqTrialStream(endpoint, hwm=1000, key=keys.rig)
    with pytest.raises(TypeError):
        trialstream.ZmqTrialStream(LOOPBACK, hwm=1000)  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="rig's key"):
        trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.reader)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="lists no reader"):
        trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=trialstream.RigKey(
            public=keys.rig.public, secret=keys.rig.secret, readers=()))
    for hwm in (-1, 1.5, True):
        with pytest.raises(ValueError, match="hwm"):
            trialstream.ZmqTrialStream(LOOPBACK, hwm=hwm, key=keys.rig)  # type: ignore[arg-type]


def test_closing_releases_the_socket_the_gate_and_the_context(tmp_path):
    """`close()` closes the stream's PUSH, the gate's and the relay's threads close their own
    sockets and end, and the context terminates; a second `close()` does nothing."""
    keys = _keys(tmp_path)
    stream = trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig)
    gate, relay = stream._gate, stream._relay
    assert gate.is_alive() and relay.is_alive()
    stream.close()
    gate.join(timeout=10)
    relay.join(timeout=10)
    assert not gate.is_alive() and not relay.is_alive()
    assert stream._ctx.closed and stream._out.closed
    stream.close()


@pytest.mark.parametrize("raises", [False, True], ids=["leaving", "an exception"])
def test_leaving_the_with_block_closes_the_stream(tmp_path, raises):
    """`with ZmqTrialStream(...) as stream:` closes it however the block ends: the gate and the
    relay end, the context and the PUSH are closed, and nothing is sent after."""
    keys = _keys(tmp_path)
    with contextlib.ExitStack() as stack:
        if raises:
            stack.enter_context(pytest.raises(RuntimeError, match="boom"))
        with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
            gate, relay = stream._gate, stream._relay
            assert gate.is_alive() and relay.is_alive() and not stream._ctx.closed
            if raises:
                raise RuntimeError("boom")
    gate.join(timeout=10)
    relay.join(timeout=10)
    assert not gate.is_alive() and not relay.is_alive()
    assert stream._ctx.closed and stream._out.closed
    stream.offer("{}", session="s", task="t", run=0, demo=False)
    assert stream.sent == 0 and stream.failed == 1


@pytest.mark.parametrize("raises", [False, True], ids=["leaving", "an exception"])
def test_leaving_off_with_block_closes_it(raises):
    """`Off.close` does nothing, so the with-block is pinned through the call: a subclass that
    counts its closes sees one, however the block ends, and no exception is swallowed."""
    class Counting(trialstream.Off):
        closes = 0

        def close(self) -> None:
            self.closes += 1

    off = Counting()
    if raises:
        with pytest.raises(RuntimeError, match="boom"):
            with off:
                raise RuntimeError("boom")
    else:
        with off:
            pass
    assert off.closes == 1


def test_an_unclosed_stream_in_a_reference_cycle_is_released_by_the_collector(tmp_path):
    """`Session` sits in a reference cycle (`tests/_zmq_release.py` has it), and holds its
    stream: one never closed is freed by the cyclic collector, and its finalizer must release
    the socket, the gate and the context without hanging the collecting thread (`link._release`
    has the deadlock this guards against). A daemon collector and a bounded join make a hang a
    failure."""
    keys = _keys(tmp_path)
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        stream = trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig)
        stream._cycle = stream
        context, gate, relay = stream._ctx, stream._gate, stream._relay
        pub = weakref.ref(stream._out)
        del stream
        collector = threading.Thread(target=gc.collect, daemon=True)
        collector.start()
        collector.join(timeout=10)
        assert not collector.is_alive(), "collecting an unclosed stream hung for 10 s"
    finally:
        if was_enabled:
            gc.enable()
    gate.join(timeout=10)
    relay.join(timeout=10)
    assert context.closed and not gate.is_alive() and not relay.is_alive() and pub() is None


# --- Hardening: the review of 2026-12-06 (I1, M1-M4, M6) ---------------------------------------


def _host_port(endpoint: str) -> tuple[str, int]:
    host, _, port = endpoint.removeprefix("tcp://").rpartition(":")
    return host, int(port)


#: A ZMTP 3.0 greeting naming CURVE, as a client sends it (ZeroMQ RFC 23): the signature, the
#: version, the mechanism padded to 20 bytes, as-server 0, and the filler.
GREETING = b"\xff" + b"\x00" * 8 + b"\x7f" + b"\x03\x00" + b"CURVE".ljust(20, b"\x00") + b"\x00" * 32


def _closed_by_the_rig(sock, *, within: float) -> bool:
    """Whether the rig closes `sock` within `within` seconds: end of stream or a reset."""
    import socket as _socket

    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        sock.settimeout(max(0.01, deadline - time.monotonic()))
        try:
            if sock.recv(65536) == b"":
                return True
        except (ConnectionResetError, BrokenPipeError):
            return True
        except _socket.timeout:
            return False
    return False


def test_an_oversized_frame_from_a_host_without_a_key_is_cut_off_and_the_stream_goes_on(
        tmp_path, readers, monkeypatch):
    """**I1, memory.** ZeroMQ's decoder sizes a frame by the length its sender declares, before
    any key is checked, and only `ZMQ_MAXMSGSIZE` bounds it. A bare TCP client sends the greeting
    and a command frame declaring 64 MiB: the rig closes it within a second, rather than wait
    for, and hold, the 64 MiB. The handshake's own timeout is held at a minute here, so it is
    the size bound that closes it. A listed reader then reads every line offered."""
    import socket as _socket

    monkeypatch.setattr("wl_xcon.trialstream.HANDSHAKE_MS", 60_000)
    keys = _keys(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        raw = _socket.create_connection(_host_port(stream.endpoint), timeout=5)
        try:
            raw.sendall(GREETING)
            raw.sendall(b"\x06" + (64 << 20).to_bytes(8, "big") + b"\x00" * 65536)
            assert _closed_by_the_rig(raw, within=1.0), "the rig kept a 64 MiB frame coming"
        finally:
            raw.close()
        sub = readers(stream.endpoint, keys.reader)
        _joined(stream, sub)
        _offer(stream, 5)
        got = _read_all(sub, 5, within=10)
    assert [json.loads(line)["i"] for _, line in got] == list(range(5))
    assert trialstream.MAX_INBOUND_BYTES < 64 << 20


def test_a_line_far_longer_than_the_inbound_bound_reaches_a_reader_whole(tmp_path, readers):
    """`ZMQ_MAXMSGSIZE` bounds what the rig *receives*, never what it sends (zmq_setsockopt(3):
    "Limits the size of the inbound message"): a line 64 times the bound reaches a listed reader
    byte for byte."""
    keys = _keys(tmp_path)
    line = json.dumps({"pad": "x" * (64 * trialstream.MAX_INBOUND_BYTES)})
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        sub = readers(stream.endpoint, keys.reader)
        _joined(stream, sub)
        stream.offer(line, session="s", task="t", run=0, demo=False)
        got = _read_all(sub, 1, within=10)
    assert [part for _, part in got] == [line.encode("utf-8")]


_CHILD = """
import os, select, sys, resource
from wl_xcon import trialstream as t
t.HANDSHAKE_MS = int(sys.argv[2])
stream = t.ZmqTrialStream("tcp://127.0.0.1:0", hwm=1000, key=t.read_rig_key(sys.argv[1]))
used = len(os.listdir("/dev/fd"))
soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
resource.setrlimit(resource.RLIMIT_NOFILE, (used + int(sys.argv[4]), hard))
print(stream.endpoint, flush=True)
opened = failed = 0
while not select.select([sys.stdin], [], [], 0.02)[0]:
    try:
        with open(sys.argv[3], "a"):
            opened += 1
    except OSError:
        failed += 1
print(opened, failed, flush=True)
stream.close()
"""


def _child(tmp_path: Path, script: str, *args: str):
    import os
    import subprocess
    import sys

    path = tmp_path / "child.py"
    path.write_text(script, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.Popen([sys.executable, str(path), *args], cwd=ROOT, env=env, text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def test_idle_connections_without_a_key_are_reaped_and_the_rigs_own_files_still_open(tmp_path):
    """**I1, descriptors.** libzmq has no connection cap, and holds each connection until its
    handshake ends or times out. In a rig process allowed 40 descriptors beyond those it holds,
    three waves of 30 bare connections that send nothing are each closed by the rig within its
    handshake interval (test-sized here, 300 ms), and the rig opens its own file throughout, every
    time. Without the bound, the second wave alone would take the last descriptors."""
    import socket as _socket

    keys = _keys(tmp_path)
    child = _child(tmp_path, _CHILD, str(keys.folder / "rig.key"), "300",
                   str(tmp_path / "probe.txt"), "40")
    try:
        endpoint = child.stdout.readline().strip()
        assert endpoint.startswith("tcp://127.0.0.1:"), endpoint
        for wave in range(3):
            idle = [_socket.create_connection(_host_port(endpoint), timeout=5) for _ in range(30)]
            try:
                reaped = [_closed_by_the_rig(sock, within=5.0) for sock in idle]
            finally:
                for sock in idle:
                    sock.close()
            assert all(reaped), f"wave {wave}: {reaped.count(False)} of 30 never reaped"
        child.stdin.write("stop\n")
        child.stdin.flush()
        opened, failed = map(int, child.stdout.readline().split())
    finally:
        child.kill()
        child.wait(timeout=10)
    assert failed == 0 and opened > 0, (opened, failed)


_FLOODER = """
import sys, zmq
from wl_xcon import trialstream as t
key = t.read_reader_key(sys.argv[1])
context = zmq.Context()
sub = context.socket(zmq.SUB)
sub.setsockopt(zmq.SNDHWM, 0)
t.keyed(sub, key)
sub.setsockopt(zmq.SUBSCRIBE, b"")
sub.connect(sys.argv[2])
print("connected", flush=True)
for line in sys.stdin:
    round_ = int(line)
    for i in range(int(sys.argv[3])):
        sub.setsockopt(zmq.SUBSCRIBE, b"%d-%05d-" % (round_, i) + b"x" * (int(sys.argv[4]) - 9))
    print("sent", flush=True)
"""

#: The flood: subscriptions a round, and each one's size, under `MAX_INBOUND_BYTES` with its
#: framing and CURVE's (a subscription of 1,000 bytes is over it, and is dropped with its
#: connection, measured 2026-12-06), so every one is admitted and read: the work it puts on
#: whichever thread reads it is the point.
FLOOD_COUNT, FLOOD_BYTES = 20_000, 900

#: The bound on one `offer` right after a listed reader's flood: well above an unhindered offer
#: here (tens of microseconds; the dev machine's p99 126 us under load, 2026-12-06) and below what
#: one round of the flood cost `offer` when its own socket read the subscriptions. A choice for
#: this test, not a measurement of the rig.
FLOODED_OFFER_S = 0.005


def test_a_listed_readers_subscription_flood_never_reaches_offer(tmp_path):
    """**I1, work on the trial thread.** A PUB reads its readers' subscriptions in whichever call
    next touches it, and libzmq reads every one queued (`xpub_t::xread_activated`, "while
    (pipe_->read (&msg))", libzmq 4.3.5, read 2026-12-06); `ZMQ_MAXMSGSIZE` bounds each one's size
    but not their number. A listed reader, in a process of its own, sends three rounds of
    `FLOOD_COUNT` distinct subscriptions of `FLOOD_BYTES` each, every one under the inbound bound,
    so it stays connected throughout (admitted once) and every one is read. After each round,
    `offer`'s next call takes under `FLOODED_OFFER_S` in at least two rounds of the three, so one
    stall of the host cannot fail it: the subscriptions are read on the stream's relay, never by
    `offer`."""
    keys = _keys(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        child = _child(tmp_path, _FLOODER, str(keys.folder / "live-pc.key"), stream.endpoint,
                       str(FLOOD_COUNT), str(FLOOD_BYTES))
        try:
            assert child.stdout.readline().strip() == "connected"
            deadline = time.monotonic() + 10
            while stream.admitted < 1 and time.monotonic() < deadline:
                time.sleep(0.02)
            assert stream.admitted >= 1, "the flooding reader is a listed one"
            took = []
            for round_ in range(3):
                child.stdin.write(f"{round_}\n")
                child.stdin.flush()
                assert child.stdout.readline().strip() == "sent", "the flooding reader died"
                time.sleep(1.0)
                start = time.perf_counter()
                _offer(stream, 1, start=round_)
                took.append(time.perf_counter() - start)
            admitted = stream.admitted
        finally:
            child.kill()
            child.wait(timeout=10)
    assert admitted == 1, "the flood stayed under the bound, so its reader was never dropped"
    assert sum(t < FLOODED_OFFER_S for t in took) >= 2, [f"{t * 1000:.2f} ms" for t in took]


def test_a_subscription_over_the_inbound_bound_drops_its_reader(tmp_path, readers, monkeypatch):
    """**I1, the bound on a listed reader.** A subscription over `MAX_INBOUND_BYTES` is refused
    with its connection (`ZMQ_MAXMSGSIZE`), whoever sends it: the PUB's monitor reports the reader
    disconnected after its handshake. (2 KB: the reader's own pyzmq is not this test's subject.)"""
    from zmq.utils.monitor import recv_monitor_message

    watched = f"inproc://test-monitor-{time.monotonic_ns()}"
    real_bind = zmq.Socket.bind

    def bind(self, address):
        if self.type == zmq.PUB:
            self.monitor(watched, zmq.EVENT_HANDSHAKE_SUCCEEDED | zmq.EVENT_DISCONNECTED)
        return real_bind(self, address)

    monkeypatch.setattr(zmq.Socket, "bind", bind)
    keys = _keys(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        events = stream._ctx.socket(zmq.PAIR)
        events.setsockopt(zmq.LINGER, 0)
        try:
            events.connect(watched)
            sub = readers(stream.endpoint, keys.reader)
            seen: list = []
            deadline = time.monotonic() + 10
            while zmq.EVENT_HANDSHAKE_SUCCEEDED not in seen and time.monotonic() < deadline:
                if events.poll(50):
                    seen.append(recv_monitor_message(events)["event"])
            assert zmq.EVENT_HANDSHAKE_SUCCEEDED in seen, seen
            sub.setsockopt(zmq.SUBSCRIBE, b"x" * (2 * trialstream.MAX_INBOUND_BYTES))
            deadline = time.monotonic() + 5
            while zmq.EVENT_DISCONNECTED not in seen and time.monotonic() < deadline:
                if events.poll(50):
                    seen.append(recv_monitor_message(events)["event"])
            assert zmq.EVENT_DISCONNECTED in seen, f"an over-bound subscription was taken: {seen}"
        finally:
            events.close(linger=0)


_HEARTBEAT_READER = """
import sys, zmq
from wl_xcon import trialstream as t
context = zmq.Context()
sub = context.socket(zmq.SUB)
t.keyed(sub, t.read_reader_key(sys.argv[1]))
sub.setsockopt(zmq.SUBSCRIBE, b"")
sub.connect(sys.argv[2])
print("connected", flush=True)
while True:
    sub.recv_multipart()
"""


def test_a_reader_that_stops_answering_is_reaped(tmp_path, monkeypatch):
    """**M3.** A live PC that loses power never closes its TCP connection. The PUB sends ZeroMQ
    heartbeats (`ZMQ_HEARTBEAT_IVL`, `ZMQ_HEARTBEAT_TIMEOUT`), so a reader that stops answering is
    disconnected and its queue freed. A listed reader, in a process of its own, handshakes and is
    then stopped (`SIGSTOP`): the PUB's monitor reports it disconnected within 5 s, the heartbeat
    test-sized here (100 ms, timed out at 500 ms)."""
    import signal

    from zmq.utils.monitor import recv_monitor_message

    monkeypatch.setattr("wl_xcon.trialstream.HEARTBEAT_IVL_MS", 100)
    monkeypatch.setattr("wl_xcon.trialstream.HEARTBEAT_TIMEOUT_MS", 500)
    watched = f"inproc://test-monitor-{time.monotonic_ns()}"
    real_bind = zmq.Socket.bind

    def bind(self, address):
        if self.type == zmq.PUB:
            self.monitor(watched, zmq.EVENT_HANDSHAKE_SUCCEEDED | zmq.EVENT_DISCONNECTED)
        return real_bind(self, address)

    monkeypatch.setattr(zmq.Socket, "bind", bind)
    keys = _keys(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        events = stream._ctx.socket(zmq.PAIR)
        events.setsockopt(zmq.LINGER, 0)
        events.connect(watched)
        child = _child(tmp_path, _HEARTBEAT_READER, str(keys.folder / "live-pc.key"),
                       stream.endpoint)
        seen = []
        try:
            assert child.stdout.readline().strip() == "connected"

            def wait_for(event, within):
                deadline = time.monotonic() + within
                while time.monotonic() < deadline:
                    if events.poll(50):
                        seen.append(recv_monitor_message(events)["event"])
                        if seen[-1] == event:
                            return True
                return False

            assert wait_for(zmq.EVENT_HANDSHAKE_SUCCEEDED, 10), seen
            child.send_signal(signal.SIGSTOP)
            assert wait_for(zmq.EVENT_DISCONNECTED, 5), f"a stopped reader stayed: {seen}"
        finally:
            child.kill()
            child.wait(timeout=10)
            events.close(linger=0)


def test_a_high_water_mark_of_zero_is_refused(tmp_path):
    """**M3.** `hwm=0` is ZeroMQ's "no limit": every line queued for a dead reader until TCP gives
    up, for hours, across a service's sessions. Refused."""
    keys = _keys(tmp_path)
    with pytest.raises(ValueError, match="hwm"):
        trialstream.ZmqTrialStream(LOOPBACK, hwm=0, key=keys.rig)


def test_the_gates_mechanism_check_refuses_one_credential_that_is_not_curve():
    """**M1.** A mechanism carrying exactly one credential equal to a listed key, GSSAPI's
    principal, is refused by the mechanism check alone."""
    listed = z85.decode(zmq.curve_keypair()[0])
    request = [b"1.0", b"id-7", trialstream.ZAP_DOMAIN.encode(), b"127.0.0.1", b"", b"GSSAPI",
               listed]
    assert trialstream._answer(request, {listed: "live-pc"})[2] == b"400"
    request[5] = b"CURVE"
    assert trialstream._answer(request, {listed: "live-pc"})[2] == b"200"


def test_a_gate_that_fails_before_binding_is_a_sentence_never_a_hang(tmp_path, monkeypatch):
    """**M2.** The gate's socket failing between its creation and its bind (its first option
    refused here) ends the stream's construction with a sentence, within a bounded wait, never a
    `wlx run` or `wlx taskd` that never starts. Run on a thread with a bounded join, so a hang is
    a failure, not a hung suite."""
    keys = _keys(tmp_path)
    real = zmq.Socket.setsockopt

    def setsockopt(self, option, value):
        if self.type == zmq.REP:
            raise zmq.ZMQError(zmq.EINVAL, "refused on purpose")
        return real(self, option, value)

    monkeypatch.setattr(zmq.Socket, "setsockopt", setsockopt)
    outcome: list = []

    def build():
        try:
            trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig).close()
            outcome.append(None)
        except Exception as refused:  # noqa: BLE001 -- what the test reads
            outcome.append(refused)

    worker = threading.Thread(target=build, daemon=True)
    worker.start()
    worker.join(timeout=30)
    assert not worker.is_alive(), "the stream's construction hung on a gate that never bound"
    (refused,) = outcome
    assert isinstance(refused, RuntimeError), refused
    assert "key gate could not start" in str(refused) and "refused on purpose" in str(refused)


def test_a_thread_that_never_says_it_bound_is_a_sentence_within_the_startup_wait(monkeypatch):
    """**M2's backstop.** Were a gate or relay never to say it bound, the constructor waits
    `STARTUP_WAIT_S` and no longer (test-sized here, 0.2 s), then refuses with a sentence."""
    monkeypatch.setattr("wl_xcon.trialstream.STARTUP_WAIT_S", 0.2)

    class Silent(threading.Thread):
        def __init__(self):
            super().__init__(daemon=True)
            self.bound, self.error = threading.Event(), None

        def run(self):
            pass

    outcome: list = []

    def start():
        try:
            trialstream.ZmqTrialStream._start(Silent(), "key gate")
        except RuntimeError as refused:
            outcome.append(str(refused))

    worker = threading.Thread(target=start, daemon=True)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive(), "the constructor waited without end"
    assert outcome == ["the trial stream's key gate did not start within 0.2 s"], outcome


def test_a_rig_key_others_can_read_or_write_is_refused(tmp_path):
    """**M4.** A rig key others can write lets any account on the host add a reader; one they can
    read lets them pass as the rig. Refused, naming the file and its mode and never its contents,
    as every key refusal is; 0600 and 0400 read."""
    keys = _keys(tmp_path)
    path = keys.folder / "rig.key"
    for mode in (0o644, 0o640, 0o604, 0o660, 0o606, 0o620):
        path.chmod(mode)
        said = _refusal(trialstream.read_rig_key, path)
        assert str(path) in said and oct(mode)[2:] in said and "chmod 600" in said, (mode, said)
        assert keys.rig.secret.decode() not in said
        with pytest.raises(trialstream.KeyRefused, match="chmod 600"):
            trialstream.make_reader_key(keys.folder / f"{mode}.key", rig=path, name=f"r{mode}")
    for mode in (0o600, 0o400):
        path.chmod(mode)
        assert trialstream.read_rig_key(path).public == keys.rig.public
    path.chmod(0o600)


def test_each_readers_first_admission_is_said_with_its_public_key_never_a_secret(
        tmp_path, readers):
    """**M6.** Who read a session, said afterward: the stream says each listed reader's first
    admission once (its name, its public key, where from), through `say`, and counts every
    admission by name (`admissions`). A reader that connects again is counted, not said again.
    No secret is ever said."""
    keys = _keys(tmp_path, "live-pc", "laptop")
    said: list = []
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig, say=said.append) as stream:
        for _ in range(2):
            sub = readers(stream.endpoint, keys.readers["live-pc"])
            _joined(stream, sub)
            sub.close(linger=0)
        admissions = dict(stream.admissions)
    assert admissions == {"live-pc": 2}, admissions
    (line,) = said
    assert "live-pc" in line and keys.readers["live-pc"].public.decode() in line, line
    assert "127.0.0.1" in line, line
    for secret in (keys.rig.secret, *(key.secret for key in keys.readers.values())):
        assert secret.decode() not in line


# --- The re-review of 2026-12-06 (R2, R3, N2) -------------------------------------------------


def _stalled(frontend, backend, *args):
    """A relay that never forwards: it waits on its PULL for what a PULL never is (writable),
    until the context ends, which ends it as it ends the real proxy."""
    frontend.poll(timeout=None, flags=zmq.POLLOUT)


def test_the_hand_off_to_a_stalled_relay_is_bounded_and_its_overflow_counted(tmp_path,
                                                                               monkeypatch):
    """**R3.** The in-process hand-off holds at most the PUSH's and the PULL's high-water marks,
    `2 * hwm`, whatever the relay does: with a relay that never forwards, 10,000 offers at
    `hwm=10` leave at most 20 sent and the rest counted `dropped`, none `failed`, and the stream
    still closes."""
    monkeypatch.setattr(zmq, "proxy", _stalled)
    keys = _keys(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=10, key=keys.rig) as stream:
        _offer(stream, 10_000)
        counts = (stream.seq, stream.sent, stream.dropped, stream.failed)
    seq, sent, dropped, failed = counts
    assert seq == 10_000 and failed == 0, counts
    assert 0 < sent <= 2 * 10, counts
    assert sent + dropped == 10_000, counts


def test_a_relay_that_dies_says_so_and_every_later_line_is_dropped(tmp_path, monkeypatch):
    """**R2.** A relay whose proxy fails says so through `say`, as a dead gate does, naming why
    and what follows; every later line is counted `dropped`, never raised."""
    def broken(frontend, backend, *args):
        raise zmq.ZMQError(zmq.EFAULT, "broken on purpose")

    monkeypatch.setattr(zmq, "proxy", broken)
    keys = _keys(tmp_path)
    said: list = []
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=10, key=keys.rig, say=said.append) as stream:
        stream._relay.join(timeout=10)
        _offer(stream, 50)
        counts = (stream.sent, stream.dropped, stream.failed)
    assert len(said) == 1 and "relay stopped" in said[0] and "broken on purpose" in said[0], said
    assert "dropped" in said[0], said
    assert counts[1] >= 50 - 2 * 10 and counts[2] == 0, counts


def test_a_relay_that_cannot_bind_is_a_sentence_naming_why_at_once(tmp_path):
    """**M2, the relay's half.** The PUB's port already taken: the constructor refuses within a
    few seconds, well inside `STARTUP_WAIT_S`, with a sentence naming the cause, never a wait
    for the startup bound that loses it."""
    import socket as _socket

    keys = _keys(tmp_path)
    holder = _socket.socket()
    holder.bind(("127.0.0.1", 0))
    holder.listen()
    taken = f"tcp://127.0.0.1:{holder.getsockname()[1]}"
    try:
        started = time.monotonic()
        with pytest.raises(RuntimeError) as refused:
            trialstream.ZmqTrialStream(taken, hwm=10, key=keys.rig)
        took = time.monotonic() - started
    finally:
        holder.close()
    assert took < trialstream.STARTUP_WAIT_S / 2, f"{took:.1f} s"
    assert f"PUB on {taken} could not start" in str(refused.value), refused.value
    assert "in use" in str(refused.value), refused.value


def test_a_public_key_with_a_character_outside_ascii_is_no_key(tmp_path):
    """**N2.** A mistyped key is refused, never listed with its stray character replaced by `?`,
    which is a Z85 character."""
    keys = _keys(tmp_path)
    rig_file = keys.folder / "rig.key"
    before = rig_file.read_bytes()
    typo = "é" + zmq.curve_keypair()[0].decode()[1:]
    with pytest.raises(trialstream.KeyRefused, match="not a CURVE key"):
        trialstream.list_reader(rig_file, name="typo", public=typo)
    with pytest.raises(trialstream.KeyRefused, match="not a CURVE key"):
        trialstream.make_reader_key_alone(tmp_path / "typo.key", rig_public=typo)
    assert rig_file.read_bytes() == before and not (tmp_path / "typo.key").exists()
