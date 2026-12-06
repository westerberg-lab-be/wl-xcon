"""The trial stream (`wl_xcon/trialstream.py`): each trial's record line, published at the trial
boundary on a socket of its own, for the live-analysis PC (wl-xonline's plan, Task 2).

What these tests pin, each from the plan's Global Constraints or the PI's ruling:

- **The line on the wire is the line in the file**, byte for byte without its `\\n`, behind an
  envelope of exactly seven keys (the plan's Call 2).
- **The record does not move**: `trials.jsonl`, and every other file of the record, byte-identical
  with the stream off, on with no reader, and on with a reader that never reads.
- **No trial waits on the stream**: a reader that never reads cannot hold an offer, and a broken
  socket never reaches the trial loop.
- **The offer is at the boundary and nowhere else**, read from the code with `ast`.
- **The PI's ruling, "Require a key" (2026-12-06)**: a reader without the stream's key sees
  nothing, a reader with it sees every line, and with no ZAP handler nobody is let in.

The pop-out search is read from wl-xtasks (`test_popout_search.XTASKS`), as its own tests read it.
"""

from __future__ import annotations

import ast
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
#: run and the whole folder can be compared byte for byte.
HOST = 1_700_000_000.0
TRIALS = 30

needs_xtasks = pytest.mark.skipif(
    popout.XTASKS is None,
    reason="no wl-xtasks checkout holding tasks/popout_search.py; the pop-out search is read there",
)


# --- Helpers -------------------------------------------------------------------------------------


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
    session.left_cage(at=session.wall_now())
    session.head_fixed(at=session.wall_now())
    return session


def _lines(session: Session, name: str = "trials.jsonl") -> list[bytes]:
    return (session.directory / name).read_bytes().splitlines()


def _key(tmp_path: Path):
    """A stream key, made for the test in its own folder."""
    return trialstream.make_key(tmp_path / "keys" / "stream.key_secret")


@pytest.fixture
def readers():
    """Make SUB sockets in a context of the test's own, each closed and the context terminated
    at teardown. `make(endpoint, security)`: `security` is a `trialstream.Key` (the key's
    reader), `None` (no security at all), or `(server_public, public, secret)`, a CURVE client's
    own choice of keys."""
    context = zmq.Context()
    made: list = []

    def make(endpoint: str, security):
        sub = context.socket(zmq.SUB)
        made.append(sub)
        sub.setsockopt(zmq.LINGER, 0)
        if isinstance(security, trialstream.Key):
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
        stream._pub.send_multipart([b"probe", b""])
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
    key = _key(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=key) as stream:
        sub = readers(stream.endpoint, key)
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
def test_the_record_is_byte_identical_with_the_stream_on_or_off(tmp_path, readers):
    """Global Constraints, "the record does not move": one seed, three runs -- `Off`; a stream
    nobody reads; a stream whose (keyed) reader connects and never reads, `hwm=1`. Every file of
    the record folder is byte-identical across the three (the host clock is held, so
    `clock.jsonl`'s `host` stamps agree too), and so is the trial count."""
    key = _key(tmp_path)
    folders, counts = [], []
    off = _session(tmp_path / "off")
    off.run()
    folders.append(off.directory)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=key) as stream:
        unread = _session(tmp_path / "nobody", stream=stream)
        unread.run()
        folders.append(unread.directory)
        counts.append(stream.seq)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1, key=key) as stream:
        sub = readers(stream.endpoint, key)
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
    key = _key(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1, key=key) as stream:
        sub = readers(stream.endpoint, key)
        _joined(stream, sub)
        worker = threading.Thread(target=_offer, args=(stream, 10_000), daemon=True)
        worker.start()
        worker.join(timeout=30)
        assert not worker.is_alive(), "an offer waited on a reader that never reads"
        assert stream.seq == 10_000
        assert stream.dropped + stream.sent == 10_000
        assert stream.failed == 0


@needs_xtasks
def test_a_broken_socket_never_reaches_the_trial_loop(tmp_path, monkeypatch):
    """Every send raises `zmq.ZMQError`: the session runs to its trial count, each offer is
    counted `failed`, and its record is the `Off` run's, byte for byte."""
    key = _key(tmp_path)
    off = _session(tmp_path / "off")
    off.run()
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=key) as stream:
        def broken(*args, **kwargs):
            raise zmq.ZMQError(zmq.ENOTSOCK, "broken on purpose")

        monkeypatch.setattr(stream._pub, "send_multipart", broken)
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
    key = _key(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1, key=key) as stream:
        raised = iter([zmq.Again(), zmq.ZMQError(zmq.EFSM), RuntimeError("anything")])

        def flaky(*args, **kwargs):
            raise next(raised)

        monkeypatch.setattr(stream._pub, "send_multipart", flaky)
        _offer(stream, 3)
        assert (stream.seq, stream.sent, stream.dropped, stream.failed) == (3, 0, 1, 2)
    # And after `close`, an offer is still counted, never raised.
    _offer(stream, 1)
    assert (stream.seq, stream.failed) == (4, 3)


def test_seq_rises_on_every_offer_sent_or_dropped(tmp_path, readers, monkeypatch):
    """`seq` counts offers, not sends: a dropped or failed line takes its number, so the reader
    sees the gap as a gap (Review Focus 2)."""
    key = _key(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=key) as stream:
        sub = readers(stream.endpoint, key)
        _joined(stream, sub)
        _offer(stream, 2)
        real = stream._pub.send_multipart
        outcomes = iter([zmq.Again(), zmq.ZMQError(zmq.EFSM)])

        def once_each(*args, **kwargs):
            raise next(outcomes)

        monkeypatch.setattr(stream._pub, "send_multipart", once_each)
        _offer(stream, 2, start=2)
        monkeypatch.setattr(stream._pub, "send_multipart", real)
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
    called once in the package, in `Session.run`, as the statement right after the one that
    assigns `record.trial(...)`'s return -- after the line is written and flushed, never in a
    frame. And `trialstream` is imported by no module of the frame loop."""
    found = []
    for path in sorted(PACKAGE.glob("*.py")):
        for node in ast.walk(_parsed(path)):
            if _is_offer(node):
                found.append((path.name, node.lineno))
    assert len(found) == 1 and found[0][0] == "taskd.py", found

    taskd = _parsed(PACKAGE / "taskd.py")
    (session,) = [n for n in taskd.body if isinstance(n, ast.ClassDef) and n.name == "Session"]
    (run,) = [n for n in session.body if isinstance(n, ast.FunctionDef) and n.name == "run"]
    placed = []
    for block in _statement_lists(run):
        for at, statement in enumerate(block):
            if isinstance(statement, ast.Expr) and _is_offer(statement.value):
                placed.append((block, at))
    assert len(placed) == 1, "the offer is in Session.run"
    block, at = placed[0]
    before = block[at - 1]
    assert at > 0 and isinstance(before, ast.Assign), ast.dump(before)
    call = before.value
    assert (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and call.func.attr == "trial" and isinstance(call.func.value, ast.Name)
            and call.func.value.id == "record"), "right after the line is written"

    for name in ("run", "gaze", "display", "shm", "pointer", "simeye"):
        for node in ast.walk(_parsed(PACKAGE / f"{name}.py")):
            if isinstance(node, ast.Import):
                assert not any("trialstream" in alias.name for alias in node.names), name
            elif isinstance(node, ast.ImportFrom):
                assert "trialstream" not in (node.module or ""), name
                assert not any(alias.name == "trialstream" for alias in node.names), name


def test_the_stream_opens_one_network_socket_a_pub_and_its_key_gate(tmp_path, monkeypatch):
    """The plan's "binds one PUB and nothing else", under the PI's key ruling: the one socket
    any other host can reach is the PUB. The only other is the key's gate, a REP bound on
    ZAP's own in-process address (RFC 27), which nothing off this process can reach. Read
    from the code with `ast`, and at run time by a spy on `zmq.Context.socket` and
    `zmq.Socket.bind`."""
    key = _key(tmp_path)
    sockets = [node for node in ast.walk(_parsed(PACKAGE / "trialstream.py"))
               if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
               and node.func.attr == "socket"]
    kinds = sorted(ast.unparse(node.args[0]) for node in sockets)
    assert kinds == ["zmq.PUB", "zmq.REP"], kinds
    binds = [ast.unparse(node.args[0]) for node in ast.walk(_parsed(PACKAGE / "trialstream.py"))
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and node.func.attr == "bind"]
    assert sorted(binds) == ["ZAP_ENDPOINT", "endpoint"], binds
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
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=key):
        pass
    assert sorted(made) == sorted([zmq.PUB, zmq.REP]), made
    assert sorted(bound) == sorted([(zmq.PUB, LOOPBACK), (zmq.REP, "inproc://zeromq.zap.01")])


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


# --- The key (the PI, 2026-12-06: "Require a key") --------------------------------------------


def _strangers(key: trialstream.Key) -> dict:
    """Readers without the key, each as `readers` takes its security."""
    other_public, other_secret = zmq.curve_keypair()
    _, wrong_secret = zmq.curve_keypair()
    return {
        "no security at all": None,
        "a key of its own, not knowing the stream's": (other_public, other_public, other_secret),
        "the stream's public key, its own keypair": (key.public, other_public, other_secret),
        "the stream's public key as its own, a secret not its own": (
            key.public, key.public, wrong_secret),
    }


def test_a_reader_without_the_key_sees_nothing_and_one_with_it_sees_every_line(tmp_path, readers):
    """**A reader without the key sees nothing**: no line, no envelope, not that the stream
    exists beyond its port answering. Four strangers connect beside the keyed reader: one with no
    security, one with keys of its own, one that knows the stream's public key but holds its own
    keypair (the gate refuses it), and one that claims the stream's public key as its own without
    its secret (CURVE's vouch fails). Lines are offered over a second, and the keyed reader gets
    every one while the strangers get none, half a second after."""
    key = _key(tmp_path)
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=key) as stream:
        strangers = {name: readers(stream.endpoint, security)
                     for name, security in _strangers(key).items()}
        sub = readers(stream.endpoint, key)
        _joined(stream, sub)
        for i in range(20):
            _offer(stream, 1, start=i)
            time.sleep(0.05)
        got = _read_all(sub, 20, within=10)
        time.sleep(0.5)
        heard = {name: stranger.poll(0) for name, stranger in strangers.items()}
        refused = stream.refused
    assert [json.loads(line)["i"] for _, line in got] == list(range(20))
    assert heard == dict.fromkeys(strangers, 0), heard
    assert refused >= 1, "the reader holding its own keypair was turned away by the key's gate"


def test_with_no_gate_nobody_is_let_in(tmp_path, readers, monkeypatch):
    """**Fail closed.** Without a ZAP handler, libzmq's CURVE server lets in any reader that knows
    the server's public key unless the domain is enforced (`ZMQ_ZAP_ENFORCE_DOMAIN`; libzmq
    4.3.5's `curve_server.cpp`, `process_initiate`). Here the gate binds where libzmq never asks,
    and even the keyed reader gets nothing."""
    key = _key(tmp_path)
    monkeypatch.setattr("wl_xcon.trialstream.ZAP_ENDPOINT", "inproc://not-the-zap-address")
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=key) as stream:
        sub = readers(stream.endpoint, key)
        for i in range(20):
            _offer(stream, 1, start=i)
            time.sleep(0.05)
        time.sleep(0.5)
        assert sub.poll(0) == 0
        assert stream.admitted == 0


def test_the_gate_answers_only_this_streams_key(tmp_path):
    """The ZAP reply (RFC 27): 200 for CURVE in this stream's domain with this key's public key,
    400 for anything else, the request id echoed; 500 for a request too short to answer."""
    key = _key(tmp_path)
    raw = z85.decode(key.public)
    other = z85.decode(zmq.curve_keypair()[0])

    def request(*, version=b"1.0", domain=trialstream.ZAP_DOMAIN.encode(), mechanism=b"CURVE",
                credentials=(raw,)):
        return [version, b"id-7", domain, b"127.0.0.1", b"", mechanism, *credentials]

    def status(frames):
        reply = trialstream._answer(frames, raw)
        assert reply[0] == b"1.0" and len(reply) == 6
        return reply[1], reply[2]

    assert status(request()) == (b"id-7", b"200")
    assert status(request(credentials=(other,))) == (b"id-7", b"400")
    assert status(request(credentials=())) == (b"id-7", b"400")
    assert status(request(credentials=(raw, raw))) == (b"id-7", b"400")
    assert status(request(mechanism=b"NULL", credentials=())) == (b"id-7", b"400")
    assert status(request(mechanism=b"PLAIN", credentials=(b"u", b"p"))) == (b"id-7", b"400")
    assert status(request(domain=b"elsewhere")) == (b"id-7", b"400")
    assert status(request(version=b"2.0")) == (b"id-7", b"400")
    assert status([b"1.0"]) == (b"", b"500")


def test_a_key_made_here_is_read_back_and_by_pyzmq(tmp_path):
    """The key file is a ZeroMQ secret certificate (the ZPL form `zmq.auth.create_certificates`
    writes), made readable by its owner only, so the live PC can load the same file with
    pyzmq's own `zmq.auth.load_certificate`; and a file pyzmq made is read here."""
    path = tmp_path / "stream.key_secret"
    made = trialstream.make_key(path)
    assert path.stat().st_mode & 0o777 == 0o600
    assert trialstream.read_key(path) == made
    assert zmq.auth.load_certificate(path) == (made.public, made.secret)
    assert zmq.curve_public(made.secret) == made.public
    assert made.secret.decode() not in repr(made) and made.secret.decode() not in str(made)

    (tmp_path / "pyzmq").mkdir()
    _, theirs = zmq.auth.create_certificates(str(tmp_path / "pyzmq"), "reader")
    public, secret = zmq.auth.load_certificate(theirs)
    assert (trialstream.read_key(theirs).public, trialstream.read_key(theirs).secret) == (
        public, secret)


def test_a_key_file_is_never_overwritten(tmp_path):
    path = tmp_path / "stream.key_secret"
    first = trialstream.make_key(path)
    with pytest.raises(trialstream.KeyRefused, match="already exists"):
        trialstream.make_key(path)
    assert trialstream.read_key(path) == first


def _refusal(path: Path) -> str:
    with pytest.raises(trialstream.KeyRefused) as refused:
        trialstream.read_key(path)
    return str(refused.value)


def test_a_key_file_that_cannot_be_the_key_is_refused_naming_the_file_never_its_contents(
        tmp_path):
    """As the sync box's token file is (`syncbox.Http._token`): each refusal is a sentence that
    names the file by its path and never quotes what it holds."""
    made = trialstream.make_key(tmp_path / "good.key_secret")
    secret = made.secret.decode()
    cases = {
        "missing": (None, "does not exist"),
        "folder": ("FOLDER", "is a folder"),
        "public-only": (f'curve\n    public-key = "{made.public.decode()}"\n',
                        "holds no secret key"),
        "not-z85": (f'curve\n    public-key = "{made.public.decode()}"\n'
                    f'    secret-key = "{secret[:-1]}~"\n', "not a CURVE key"),
        "short": ('curve\n    public-key = "abc"\n    secret-key = "def"\n', "not a CURVE key"),
        "halves": (f'curve\n    public-key = "{zmq.curve_keypair()[0].decode()}"\n'
                   f'    secret-key = "{secret}"\n', "do not belong together"),
        "binary": (b"\xff\xfe\x00", "is not"),
        "empty": ("", "holds no"),
    }
    for name, (content, expected) in cases.items():
        path = tmp_path / f"{name}.key_secret"
        if content == "FOLDER":
            path.mkdir()
        elif isinstance(content, bytes):
            path.write_bytes(content)
        elif content is not None:
            path.write_text(content, encoding="utf-8")
        sentence = _refusal(path)
        assert expected in sentence, (name, sentence)
        assert str(path) in sentence, (name, sentence)
        assert secret not in sentence and secret[:-1] not in sentence, name


def test_a_key_file_inside_a_checkout_is_refused(tmp_path):
    """One `git add` from public, as `serve.read_token` refuses the /health token there."""
    checkout = tmp_path / "repo"
    (checkout / ".git").mkdir(parents=True)
    outside = trialstream.make_key(tmp_path / "outside.key_secret")
    inside = checkout / "keys" / "stream.key_secret"
    inside.parent.mkdir()
    inside.write_bytes((tmp_path / "outside.key_secret").read_bytes())
    assert "inside a git checkout" in _refusal(inside)
    with pytest.raises(trialstream.KeyRefused, match="inside a git checkout"):
        trialstream.make_key(checkout / "new.key_secret")
    assert outside.public


def test_the_stream_takes_tcp_only_and_a_key(tmp_path):
    """CURVE secures TCP (zmq_setsockopt(3), `ZMQ_CURVE_SERVER`: "when using the TCP
    transport"), so only `tcp://` is taken; and there is no stream without a key."""
    key = _key(tmp_path)
    for endpoint in ("ipc:///tmp/wlx-stream", "inproc://stream", "garbage", ""):
        with pytest.raises(ValueError, match="tcp://"):
            trialstream.ZmqTrialStream(endpoint, hwm=1000, key=key)
    with pytest.raises(TypeError):
        trialstream.ZmqTrialStream(LOOPBACK, hwm=1000)  # type: ignore[call-arg]
    for hwm in (-1, 1.5, True):
        with pytest.raises(ValueError, match="hwm"):
            trialstream.ZmqTrialStream(LOOPBACK, hwm=hwm, key=key)  # type: ignore[arg-type]


def test_closing_releases_the_socket_the_gate_and_the_context(tmp_path):
    """`close()` closes the PUB, the gate's thread closes its own socket and ends, and the
    context terminates; a second `close()` does nothing."""
    key = _key(tmp_path)
    stream = trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=key)
    gate = stream._gate
    assert gate.is_alive()
    stream.close()
    gate.join(timeout=10)
    assert not gate.is_alive()
    assert stream._ctx.closed and stream._pub.closed
    stream.close()


def test_an_unclosed_stream_in_a_reference_cycle_is_released_by_the_collector(tmp_path):
    """`Session` sits in a reference cycle (`tests/_zmq_release.py` has it), and holds its
    stream: one never closed is freed by the cyclic collector, and its finalizer must release
    the socket, the gate and the context without hanging the collecting thread (`link._release`
    has the deadlock this guards against). A daemon collector and a bounded join make a hang a
    failure."""
    key = _key(tmp_path)
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        stream = trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=key)
        stream._cycle = stream
        context, gate, pub = stream._ctx, stream._gate, weakref.ref(stream._pub)
        del stream
        collector = threading.Thread(target=gc.collect, daemon=True)
        collector.start()
        collector.join(timeout=10)
        assert not collector.is_alive(), "collecting an unclosed stream hung for 10 s"
    finally:
        if was_enabled:
            gc.enable()
    gate.join(timeout=10)
    assert context.closed and not gate.is_alive() and pub() is None
