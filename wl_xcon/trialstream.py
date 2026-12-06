"""The trial stream: each trial's record line, published at the trial boundary for the live-analysis
PC (wl-xonline's plan, Task 2; its spec, `2026-12-06-wl-xonline-design.md`, approved by the PI
2026-12-06).

**What goes out.** Each trial's `trials.jsonl` line, the record's own bytes without its `\\n`, as
one two-part ZeroMQ message (the plan's Call 2):

- part 0, the envelope, compact JSON with its keys sorted: `schema` (`SCHEMA`), `publisher` (16
  hex characters, fixed for the stream's life), `seq` (from 0, rising by 1 on every line offered,
  **sent or dropped**, so a reader sees a lost line as a gap), `session`, `task`, `run` and
  `demo`;
- part 1, the line's UTF-8 bytes as `record.SessionRecord.trial` wrote them (`last_line`).

`SCHEMA` covers the framing and the envelope's keys only (Call 1). The line inside carries no
version, as `trials.jsonl` carries none: its shape is the record's, versioned with it.

**When.** Once a trial, in `taskd.Session.run`, in the statement right after `record.trial`
returns, so after the line is written and flushed, and never in a frame. `offer` never blocks and
never raises: it sends with `DONTWAIT`, and a PUB socket at its high-water mark drops rather than
waits. libzmq's zmq_socket(3), on `ZMQ_PUB`: "When a ZMQ_PUB socket enters the mute state due to
having reached the high water mark for a subscriber, then any messages that would be sent to the
subscriber in question shall instead be dropped until the mute state ends. The zmq_send()
function shall never block for this socket type" (libzmq.readthedocs.io, page updated
2026-07-26, read 2026-12-06). **So a line dropped at the high-water mark is silent here**: the
send succeeds and is counted `sent`, and only the reader sees the gap in `seq`. `dropped` counts
`zmq.Again`, which `DONTWAIT` would give were the line not queued, and `failed` every other error;
neither is raised. The two parts go together or not at all: zmq_send(3), "0MQ ensures atomic
delivery of messages: peers shall receive either all message parts of a message or none at all"
(the same site, updated 2026-07-26, read 2026-12-06).

**Who can read it: only a holder of the key** (the PI, 2026-12-06, "Require a key", replacing
the plan's Call 7). The key is one CURVE keypair in one file, a ZeroMQ secret certificate
(`make_key`, `read_key`), copied to the live-analysis PC as the sync box's token is copied to
the rig. The rig serves CURVE with it, and its gate (`_answer`, a ZAP handler, RFC 27) admits a
reader only if that reader's long-term public key is the key's own, which CURVE lets a reader
claim only by holding the key's secret: the client's vouch is a box only that secret can make,
opened before the gate is asked (libzmq 4.3.5's `src/curve_server.cpp`, `process_initiate`, read
2026-12-06). **A reader without the key sees nothing**: no line, no envelope, no count. One with
no security, or a key of its own, fails the handshake; one that knows the key's public half but
not its secret fails CURVE's vouch, or is refused by the gate. Lines are also encrypted on the
wire. The gate fails closed: the socket names a ZAP domain and enforces it, so with no handler
bound libzmq refuses every reader rather than admitting any (`ZMQ_ZAP_ENFORCE_DOMAIN`,
zmq_setsockopt(3), and `process_initiate`'s "else ... event_handshake_failed_no_detail", the same
reading). CURVE is pyzmq's, through the libsodium its wheels have bundled since 22.0 (pyzmq's
changelog, read 2026-12-06): no new dependency.

**Imports `zmq` only inside what needs it**, so `taskd` holds an `Off` with no transport
installed (`tests/test_no_transport_leak.py`).
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import weakref
from dataclasses import dataclass, field
from pathlib import Path

#: The stream's own version: the framing and the envelope's keys (the plan's Call 1).
SCHEMA = 1

#: Where libzmq asks its ZAP handler (RFC 27, 27/ZAP, stable: "inproc://zeromq.zap.01"). In a
#: context of the stream's own, so the gate answers for this stream's socket alone.
ZAP_ENDPOINT = "inproc://zeromq.zap.01"

#: The ZAP domain the PUB names and enforces, so a missing gate refuses, never admits.
ZAP_DOMAIN = "wl-xcon.trial-stream"

#: The characters of Z85, the text form of a CURVE key (ZeroMQ RFC 32).
_Z85 = frozenset(
    "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&<>()[]{}@%$#"
)

_BANNER = (
    "#   ****  wl-xcon trial stream key: the rig's and the live-analysis PC's, one file  ****\n"
    "#   ZeroMQ CURVE secret certificate. Do not share it beyond those two computers, and\n"
    "#   never commit it: whoever holds it reads every trial's line.\n"
)


def frames(line: str, *, publisher: str, seq: int, session: str, task: str, run: int,
           demo: bool) -> tuple[bytes, bytes]:
    """The two parts of one line's message: the envelope and the line's UTF-8 bytes. Pure."""
    envelope = json.dumps(
        {"schema": SCHEMA, "publisher": publisher, "seq": seq, "session": session, "task": task,
         "run": run, "demo": demo},
        sort_keys=True, separators=(",", ":"),
    )
    return envelope.encode("utf-8"), line.encode("utf-8")


class Off:
    """No stream: `Session.trial_stream`'s default. No socket, no endpoint, no transport."""

    endpoint = None

    def offer(self, line: str, *, session: str, task: str, run: int, demo: bool) -> None:
        return None

    def close(self) -> None:
        return None

    def __enter__(self) -> Off:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# --- The key ---------------------------------------------------------------------------------


class KeyRefused(Exception):
    """The key file cannot be the stream's key: a sentence naming the file, never its contents."""


@dataclass(frozen=True)
class Key:
    """The stream's key: one CURVE keypair, each half as Z85 text (40 bytes). The secret never
    appears in its `repr`."""

    public: bytes
    secret: bytes = field(repr=False)


def _checkout_containing(path: Path) -> Path | None:
    """The nearest of `path` and its parents with a `.git` entry, a file or a folder (a
    worktree's `.git` is a file), as `serve._git_checkout_containing` walks."""
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _outside_checkouts(path: Path, what: str) -> Path:
    resolved = Path(path).expanduser().resolve()
    checkout = _checkout_containing(resolved)
    if checkout is not None:
        raise KeyRefused(
            f"{what} {path} is inside a git checkout ({checkout}), one `git add` from being "
            f"published; keep it outside any checkout, as the sync box's token is kept")
    return resolved


def _curve_public(secret: bytes) -> bytes | None:
    import zmq

    try:
        return zmq.curve_public(secret)
    except (zmq.ZMQError, ValueError, TypeError):
        return None


def make_key(path: Path | str) -> Key:
    """A new stream key, written to `path` as a ZeroMQ secret certificate (the form pyzmq's
    `zmq.auth.create_certificates` writes and `zmq.auth.load_certificate` reads), readable by its
    owner only. Refused if the file exists, or is inside a git checkout."""
    import zmq

    where = f"the trial stream's key file {path}"
    resolved = _outside_checkouts(Path(path), "the trial stream's key file")
    public, secret = zmq.curve_keypair()
    text = (f"{_BANNER}\nmetadata\ncurve\n    public-key = \"{public.decode('ascii')}\"\n"
            f"    secret-key = \"{secret.decode('ascii')}\"\n")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(resolved, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise KeyRefused(f"{where} already exists; a key is never overwritten, since the "
                         f"live-analysis PC holds a copy of it") from None
    with os.fdopen(handle, "w", encoding="ascii") as out:
        out.write(text)
    return Key(public=public, secret=secret)


def read_key(path: Path | str) -> Key:
    """The stream's key, read from its file now. Refused, naming the file and never its
    contents (as `syncbox.Http._token` refuses its token file): inside a git checkout, missing,
    a folder, unreadable, not text, without a secret key, a half that is no CURVE key, or two
    halves that are not one keypair."""
    where = f"the trial stream's key file {path}"
    resolved = _outside_checkouts(Path(path), "the trial stream's key file")
    try:
        raw = resolved.read_bytes()
    except FileNotFoundError:
        raise KeyRefused(f"{where} does not exist") from None
    except IsADirectoryError:
        raise KeyRefused(f"{where} is a folder, not a file") from None
    except PermissionError:
        raise KeyRefused(f"{where} cannot be read (permission denied)") from None
    except OSError as error:
        raise KeyRefused(f"{where} cannot be read ({type(error).__name__})") from None
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        raise KeyRefused(f"{where} is not a key file: it is not ASCII text") from None
    halves: dict[str, str] = {}
    for line in text.splitlines():
        name, equals, value = line.strip().partition("=")
        if equals and name.strip() in ("public-key", "secret-key"):
            halves.setdefault(name.strip(), value.strip().strip("'\""))
    if "secret-key" not in halves:
        raise KeyRefused(
            f"{where} holds no secret key: the stream's key is the whole certificate (the "
            f"`.key_secret` file), not its public half")
    if "public-key" not in halves:
        raise KeyRefused(f"{where} holds no public key beside its secret one")
    for half in ("public-key", "secret-key"):
        value = halves[half]
        if len(value) != 40 or not set(value) <= _Z85:
            raise KeyRefused(f"{where}'s {half} is not a CURVE key (40 characters of Z85)")
    public, secret = halves["public-key"].encode("ascii"), halves["secret-key"].encode("ascii")
    if _curve_public(secret) != public:
        raise KeyRefused(f"{where}'s public and secret keys do not belong together")
    return Key(public=public, secret=secret)


def keyed(socket, key: Key) -> None:
    """Make `socket` (a reader's SUB, before it connects) a CURVE client holding the stream's
    key: the key's public half as the server's and as its own, and its secret. What the
    live-analysis PC does with the same file."""
    socket.curve_serverkey = key.public
    socket.curve_publickey = key.public
    socket.curve_secretkey = key.secret


def _answer(request: list, allowed: bytes) -> list:
    """The ZAP reply to `request`, as a REP socket gives and takes them (its empty delimiter
    removed), RFC 27: version, request id, status code, status text, user id, metadata. **200
    only** for version 1.0, this stream's domain, CURVE, and exactly one credential equal to
    `allowed` (the key's 32-byte public key), compared in constant time; 400 for anything else;
    500 for a request too short to read."""
    if len(request) < 6:
        return [b"1.0", request[1] if len(request) > 1 else b"", b"500", b"malformed request",
                b"", b""]
    version, request_id, domain, _address, _identity, mechanism, *credentials = request
    admitted = (
        version == b"1.0"
        and domain == ZAP_DOMAIN.encode("utf-8")
        and mechanism == b"CURVE"
        and len(credentials) == 1
        and hmac.compare_digest(credentials[0], allowed)
    )
    if admitted:
        return [b"1.0", request_id, b"200", b"OK", b"live-analysis", b""]
    return [b"1.0", request_id, b"400", b"not this stream's key", b"", b""]


class _Gate(threading.Thread):
    """The key's ZAP handler: a REP socket on `ZAP_ENDPOINT` in the stream's own context,
    answered on this thread (`_answer`). It opens, uses and closes its socket on this thread
    alone. **It ends when the context is terminated**: its blocked receive returns
    `ContextTerminated`, it closes its socket, and the termination waiting on that socket
    returns. A gate that dies leaves no handler, and the stream then refuses every reader."""

    def __init__(self, context, allowed: bytes, counts: dict) -> None:
        super().__init__(name="wlx-trial-stream-gate", daemon=True)
        self._context, self._allowed, self._counts = context, allowed, counts
        self.bound = threading.Event()
        self.error: BaseException | None = None

    def run(self) -> None:
        import zmq

        try:
            sock = self._context.socket(zmq.REP)
        except zmq.ZMQError as error:
            self.error = error
            self.bound.set()
            return
        try:
            sock.setsockopt(zmq.LINGER, 0)
            try:
                sock.bind(ZAP_ENDPOINT)
            except zmq.ZMQError as error:
                self.error = error
                return
            finally:
                self.bound.set()
            while True:
                request = sock.recv_multipart()
                reply = _answer(request, self._allowed)
                self._counts["admitted" if reply[2] == b"200" else "refused"] += 1
                sock.send_multipart(reply)
        except zmq.ZMQError:
            return
        finally:
            sock.close(linger=0)


def _release(context, sockets: list) -> None:
    """Close the stream's PUB, then terminate its context: the gate, blocked in its receive,
    is woken with `ContextTerminated`, closes its own socket and ends, and the termination
    returns. **Termination, never `destroy`**: `destroy` would close the gate's socket from this
    thread while the gate uses it, and pyzmq's sockets are not thread-safe. The PUB is held in
    `sockets`, never only by the stream, so a cyclic collection cannot free it unclosed and
    leave the termination waiting on it (`link._release` has that deadlock). Idempotent."""
    for sock in sockets:
        if not sock.closed:
            sock.close(linger=0)
    if not context.closed:
        context.term()


class ZmqTrialStream:
    """The stream: one PUB socket bound at `endpoint` (TCP only), sending with high-water mark
    `hwm`, readable only with `key`. `endpoint` is what ZeroMQ bound (`LAST_ENDPOINT`), a port
    0 resolved. `publisher`, fixed for the stream's life; `seq`, lines offered; `sent`,
    `dropped` (`zmq.Again`) and `failed` (anything else), their outcomes; `admitted` and
    `refused`, the gate's answers. Construction may raise, before any session runs; `offer`
    never does."""

    def __init__(self, endpoint: str, *, hwm: int, key: Key) -> None:
        if not isinstance(endpoint, str) or not endpoint.startswith("tcp://"):
            raise ValueError(
                f"the trial stream takes a tcp:// endpoint, not {endpoint!r}: its key is CURVE, "
                f"which ZeroMQ applies on the TCP transport (zmq_setsockopt(3), "
                f"ZMQ_CURVE_SERVER)")
        if isinstance(hwm, bool) or not isinstance(hwm, int) or hwm < 0:
            raise ValueError(f"the trial stream's hwm is a whole number of messages, 0 or more "
                             f"(0: no limit), not {hwm!r}")
        if not isinstance(key, Key):
            raise TypeError("the trial stream needs its key (trialstream.read_key)")
        import zmq
        from zmq.utils import z85

        if not zmq.has("curve"):
            raise RuntimeError(
                "this pyzmq's libzmq has no CURVE, so the trial stream cannot require its key; "
                "install pyzmq from its wheels, which bundle libsodium")
        self._zmq = zmq
        self.publisher = secrets.token_hex(8)
        self.seq = self.sent = self.dropped = self.failed = 0
        self._counts = {"admitted": 0, "refused": 0}
        self.endpoint: str | None = None
        self._pub = None
        self._gate: _Gate | None = None
        self._ctx = zmq.Context()
        #: The PUB, appended the moment it exists, held by the finalizer (`_release`).
        self._sockets: list = []
        self._finalizer = weakref.finalize(self, _release, self._ctx, self._sockets)
        try:
            # The gate first, so no reader can reach the PUB before its key is checked.
            self._gate = _Gate(self._ctx, z85.decode(key.public), self._counts)
            self._gate.start()
            self._gate.bound.wait()
            if self._gate.error is not None:
                raise RuntimeError(f"the trial stream's key gate could not start: "
                                   f"{self._gate.error}")
            pub = self._ctx.socket(zmq.PUB)
            self._sockets.append(pub)
            self._pub = pub
            pub.setsockopt(zmq.LINGER, 0)
            pub.setsockopt(zmq.SNDHWM, hwm)
            pub.setsockopt(zmq.CURVE_SERVER, 1)
            pub.setsockopt(zmq.CURVE_SECRETKEY, key.secret)
            pub.setsockopt(zmq.ZAP_DOMAIN, ZAP_DOMAIN.encode("utf-8"))
            pub.setsockopt(zmq.ZAP_ENFORCE_DOMAIN, 1)
            pub.bind(endpoint)
            self.endpoint = pub.getsockopt_string(zmq.LAST_ENDPOINT)
        except BaseException:
            self.close()
            raise

    @property
    def admitted(self) -> int:
        return self._counts["admitted"]

    @property
    def refused(self) -> int:
        return self._counts["refused"]

    def offer(self, line: str, *, session: str, task: str, run: int, demo: bool) -> None:
        """Send `line` behind its envelope, without waiting. Never blocks, never raises; `seq`
        rises whatever happens to the line."""
        seq = self.seq
        self.seq = seq + 1
        try:
            message = frames(line, publisher=self.publisher, seq=seq, session=session,
                             task=task, run=run, demo=demo)
            self._pub.send_multipart(message, flags=self._zmq.DONTWAIT)
        except self._zmq.Again:
            self.dropped += 1
        except Exception:
            self.failed += 1
        else:
            self.sent += 1

    def close(self) -> None:
        """Release the PUB, the gate and the context (`_release`); a second call does
        nothing."""
        _release(self._ctx, self._sockets)
        self._finalizer.detach()

    def __enter__(self) -> ZmqTrialStream:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
