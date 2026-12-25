"""The trial stream: each trial's record line, published at the trial boundary for the live-analysis
PC (wl-xlivefeed's plan, Task 2; its spec, `2026-12-06-wl-xonline-design.md`, approved by the PI
2026-12-06).

**What goes out.** Each trial's `trials.jsonl` line, the record's own bytes without its `\\n`, as
one two-part ZeroMQ message (the plan's Call 2):

- part 0, the envelope, compact JSON with its keys sorted: `schema` (`SCHEMA`), `publisher` (16
  hex characters, fixed for the stream's life), `seq` (from 0, rising by 1 on every line offered,
  **sent or dropped**, so a reader sees a lost line as a gap), `session`, `task` (as the trial's
  row in `trial_starts.jsonl` names it: the task's declared name, its file's stem for a task
  declaring none; its file's path until the paradigms build), `run` and `demo`;
- part 1, the line's UTF-8 bytes as `record.SessionRecord.trial` wrote them (`last_line`).

**One animal a session: a kiosk's trials are never on the stream** (the merge of 2026-12-12). The
envelope names a session, a task and a run, never an animal, which only the line inside does; a
kiosk session holds several animals, each lane counting its own runs from 0, so two animals' lines
would share a `session` and a `run`, and the one reader there is takes a session's animal from the
first line it sees (wl-xlivefeed's `live.py`, `LiveRunner.add`, read at its `96aab81`): it would show
every animal's trials as the first one's. So a lane is built on `Off()`
(`service.Service._lane_session`), and `wlx taskd` opens no stream where it serves a kiosk, saying
why where it was asked for one (`service.KIOSK_UNSTREAMED`). Adding the animal to the envelope is XC-690.

`SCHEMA` covers the framing and the envelope's keys only (Call 1). The line inside carries no
version, as `trials.jsonl` carries none: its shape is the record's, versioned with it.

**When.** Once a trial, in `taskd.Session.trials`, in the statement right after `record.trial`
returns, so after the line is written and flushed, and never in a frame. `offer` never blocks and
never raises: it sends with `DONTWAIT` on an in-process PUSH to the stream's relay thread
(`_Relay`), which owns the PUB, so no reader's subscription is ever read on the trial thread (the
review of 2026-12-06, I1); and a PUB socket at its high-water mark drops rather than waits. libzmq's zmq_socket(3), on `ZMQ_PUB`: "When a ZMQ_PUB socket enters the mute state due to
having reached the high water mark for a subscriber, then any messages that would be sent to the
subscriber in question shall instead be dropped until the mute state ends. The zmq_send()
function shall never block for this socket type" (libzmq.readthedocs.io, page updated
2026-07-26, read 2026-12-06). **So a line dropped at the high-water mark is silent here**: the
send succeeds and is counted `sent`, and only the reader sees the gap in `seq`. `dropped` counts
`zmq.Again`, which `DONTWAIT` gives when the relay's in-process queue is full, and `failed` every
other error;
neither is raised. The two parts go together or not at all: zmq_send(3), "0MQ ensures atomic
delivery of messages: peers shall receive either all message parts of a message or none at all"
(the same site, updated 2026-07-26, read 2026-12-06).

**Who can read it: only a reader the rig lists** (the PI, 2026-12-06, "Require a key",
replacing the plan's Call 7; separate keys, the controller's ruling on Task 2's review). **The
rig's key** (`make_rig_key`, `read_rig_key`) is the stream's CURVE keypair, a ZeroMQ secret
certificate, followed by a `readers` section listing each allowed reader by name and public key;
it never leaves the rig. **Each reader's key** (`make_reader_key`, `read_reader_key`) is that
reader's own CURVE keypair and the rig's public key, copied to the reader (the live-analysis
PC) as the sync box's token is copied to the rig. The rig serves CURVE with its keypair, and its
gate (`_answer`, a ZAP handler, RFC 27) admits a reader only if that reader's long-term public
key is a listed one, which CURVE lets a reader claim only by holding the matching secret: the
client's vouch is a box only that secret can make, opened before the gate is asked (libzmq
4.3.5's `src/curve_server.cpp`, `process_initiate`, read 2026-12-06). **So one reader is revoked
alone**: its line is deleted from the rig's list, and the next `wlx run` or `wlx taskd` reads the
list without it. The list is read once, as the stream starts; CURVE asks the gate only at a
reader's handshake, so a reader already connected keeps reading until the stream restarts.
**A reader not listed sees nothing**: no line, no envelope, no count. One with no security, or
keys that do not know the rig's public key, fails the handshake; one with a valid keypair of its
own that the rig does not list is refused by the gate; one that claims a listed key without its
secret fails CURVE's vouch. Lines are also encrypted on the wire. The gate fails closed: the
socket names a ZAP domain and enforces it, so with no handler bound libzmq refuses every reader
rather than admitting any (`ZMQ_ZAP_ENFORCE_DOMAIN`, zmq_setsockopt(3), and `process_initiate`'s
"else ... event_handshake_failed_no_detail", the same reading). CURVE is pyzmq's, through the
libsodium its wheels have bundled since 22.0 (pyzmq's changelog, read 2026-12-06): no new
dependency.

**Imports `zmq` only inside what needs it**, so `taskd` holds an `Off` with no transport
installed (`tests/test_no_transport_leak.py`).
"""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import threading
import time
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

#: **The largest message the stream's PUB accepts from any host** (`ZMQ_MAXMSGSIZE`; the review of
#: 2026-12-06, I1). Inbound only (zmq_setsockopt(3): "Limits the size of the inbound message"), so
#: it never bounds a line, which only goes out. What comes in is a reader's handshake and its
#: subscription: measured on the dev machine 2026-12-06 (pyzmq 27.1.0, libzmq 4.3.5), a listed
#: reader's CURVE handshake failed at 256 and passed at 300, its largest command its INITIATE,
#: and the empty subscription a reader sends is a few bytes. 1024 is about three times the
#: handshake's need; a choice, unmeasured beyond that.
MAX_INBOUND_BYTES = 1024

#: **How long a connection may take to finish its handshake** (`ZMQ_HANDSHAKE_IVL`, in ms; I1):
#: one that sends nothing holds a descriptor this long at most, where libzmq's default holds it
#: 30 s. A reader on the lab network handshakes in far less. 2000, a choice, unmeasured.
HANDSHAKE_MS = 2000

#: **ZeroMQ heartbeats on the PUB** (`ZMQ_HEARTBEAT_IVL`, `ZMQ_HEARTBEAT_TIMEOUT`, in ms; M3): a
#: reader that stops answering, a live PC that lost power, is disconnected and its queue freed
#: within about the timeout, where TCP alone takes hours. 2000 and 10000, choices, unmeasured.
HEARTBEAT_IVL_MS = 2000
HEARTBEAT_TIMEOUT_MS = 10_000

#: **How long the stream's constructor waits for its gate and its relay to bind** (M2), before it
#: refuses with a sentence. 10 s, a choice, unmeasured.
STARTUP_WAIT_S = 10.0

#: The characters of Z85, the text form of a CURVE key (ZeroMQ RFC 32).
_Z85 = frozenset(
    "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&<>()[]{}@%$#"
)

_RIG_BANNER = (
    "#   ****  wl-xcon trial stream: the rig's key  ****\n"
    "#   ZeroMQ CURVE secret certificate, and the readers allowed to read the stream.\n"
    "#   It stays on the rig: never copy it elsewhere, never commit it. A reader is\n"
    "#   listed below by `wlx trial-stream-key reader`, and revoked by deleting its\n"
    "#   line and starting wlx run or wlx taskd again.\n"
)

_READER_BANNER = (
    "#   ****  wl-xcon trial stream: one reader's key  ****\n"
    "#   ZeroMQ CURVE secret certificate, and the rig it reads. Copy it to that reader\n"
    "#   alone (the live-analysis PC), then delete it where it was made. Never commit\n"
    "#   it: whoever holds it reads every trial's line while the rig lists it.\n"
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


# --- The keys ----------------------------------------------------------------------------------


class KeyRefused(Exception):
    """A key file cannot be what it was given as: a sentence naming the file, never its
    contents."""


@dataclass(frozen=True)
class Reader:
    """One reader the rig lets read the stream: its name, as the rig's key file lists it, and
    its public key, Z85 text (40 bytes)."""

    name: str
    public: bytes


@dataclass(frozen=True)
class RigKey:
    """The rig's key: the stream's CURVE keypair, each half Z85 text, and the readers it lets
    in. It stays on the rig. The secret never appears in its `repr`."""

    public: bytes
    secret: bytes = field(repr=False)
    readers: tuple[Reader, ...] = ()


@dataclass(frozen=True)
class ReaderKey:
    """One reader's key: its own CURVE keypair and the rig's public key, each Z85 text. It is
    copied to that reader (the live-analysis PC), as the sync box's token is copied to the rig.
    The secret never appears in its `repr`."""

    public: bytes
    secret: bytes = field(repr=False)
    rig: bytes


#: A reader's name in the rig's list: what a person types and reads, never a path or a key.
_READER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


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


def _is_z85_key(value: str) -> bool:
    return len(value) == 40 and set(value) <= _Z85


class _Parsed:
    """A key file read as ZeroMQ's certificate text (ZPL, ZeroMQ RFC 4, as far as these files
    use it): each unindented line opens a section, each indented `name = "value"` belongs to the
    section above it, and a `#` line is a comment. `sections` keeps each section's pairs in the
    file's order; `last` is the last section the file opens."""

    def __init__(self, text: str) -> None:
        self.sections: dict[str, list[tuple[str, str]]] = {}
        self.last: str | None = None
        current: str | None = None
        for raw in text.splitlines():
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            name, equals, value = stripped.partition("=")
            if raw[:1] not in (" ", "\t"):
                # A section, or a property at the root, which no key file here uses.
                current = None if equals else stripped
                if current is not None:
                    self.sections.setdefault(current, [])
                    self.last = current
                continue
            if current is not None and equals:
                self.sections[current].append((name.strip(), value.strip().strip("'\"")))

    def first(self, section: str, name: str) -> str | None:
        for key, value in self.sections.get(section, ()):
            if key == name:
                return value
        return None


def _read(path: Path | str, what: str) -> tuple[Path, _Parsed]:
    """`path`'s text, parsed; refused, naming the file and never its contents (as
    `syncbox.Http._token` refuses its token file), inside a git checkout, missing, a folder,
    unreadable, or not ASCII text."""
    where = f"{what} {path}"
    resolved = _outside_checkouts(Path(path), what)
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
    return resolved, _Parsed(text)


def _keypair(parsed: _Parsed, where: str) -> tuple[bytes, bytes]:
    """The `curve` section's two halves, each a CURVE key, belonging together."""
    secret = parsed.first("curve", "secret-key")
    public = parsed.first("curve", "public-key")
    if secret is None:
        raise KeyRefused(
            f"{where} holds no secret key: a key file is the whole certificate, its secret "
            f"half with its public one")
    if public is None:
        raise KeyRefused(f"{where} holds no public key beside its secret one")
    for half, value in (("public-key", public), ("secret-key", secret)):
        if not _is_z85_key(value):
            raise KeyRefused(f"{where}'s {half} is not a CURVE key (40 characters of Z85)")
    if _curve_public(secret.encode("ascii")) != public.encode("ascii"):
        raise KeyRefused(f"{where}'s public and secret keys do not belong together")
    return public.encode("ascii"), secret.encode("ascii")


_RIG = "the trial stream's rig key file"
_READER = "the trial stream's reader key file"


def _rig(path: Path | str) -> tuple[Path, _Parsed, RigKey]:
    """The rig's key file, read and checked whole, its list of readers perhaps empty. **Refused
    if anyone but its owner may read or write it** (the review of 2026-12-06, M4): one others can
    write lets any account on the host list a reader of its own; one they can read lets them pass
    as the rig to its readers."""
    where = f"{_RIG} {path}"
    resolved, parsed = _read(path, _RIG)
    mode = resolved.stat().st_mode & 0o777
    if mode & 0o077:
        raise KeyRefused(
            f"{where} may be read or written by others (mode {mode:o}): anyone who can write it "
            f"can list a reader of their own, and anyone who can read it can pass as the rig. "
            f"Make it its owner's alone (chmod 600 {path}) and start again")
    if "stream" in parsed.sections:
        raise KeyRefused(
            f"{where} is a reader's key (it names a rig to read), not the rig's: give the file "
            f"`wlx trial-stream-key rig` made")
    public, secret = _keypair(parsed, where)
    if "readers" not in parsed.sections:
        raise KeyRefused(
            f"{where} has no list of readers: the rig's key is made with `wlx trial-stream-key "
            f"rig`, which writes one")
    readers: list[Reader] = []
    names: set[str] = set()
    keys: dict[str, str] = {}
    for name, value in parsed.sections["readers"]:
        if not _READER_NAME.fullmatch(name):
            raise KeyRefused(
                f"{where} lists a reader whose name is not one: letters, digits, '_', '.' and "
                f"'-', starting with a letter or digit, at most 64")
        if name in names:
            raise KeyRefused(f"{where} lists the reader {name} twice")
        if not _is_z85_key(value):
            raise KeyRefused(f"{where}'s reader {name} has no CURVE public key (40 characters "
                             f"of Z85)")
        if value.encode("ascii") == public:
            raise KeyRefused(
                f"{where}'s reader {name} holds the rig's own public key: each reader has a "
                f"keypair of its own, made with `wlx trial-stream-key reader`")
        if value in keys:
            raise KeyRefused(f"{where} lists one public key for two readers, {keys[value]} and "
                             f"{name}")
        names.add(name)
        keys[value] = name
        readers.append(Reader(name=name, public=value.encode("ascii")))
    return resolved, parsed, RigKey(public=public, secret=secret, readers=tuple(readers))


def read_rig_key(path: Path | str) -> RigKey:
    """The rig's key, read from its file now: the stream's keypair and the readers it lets in.
    Refused, naming the file and never its contents: inside a git checkout, missing, a folder,
    unreadable, not text, a reader's key, without a secret key, a half that is no CURVE key, two
    halves that are not one keypair, no list of readers or an empty one, a reader's name that is
    no name or is listed twice, a reader's key that is no CURVE key, is the rig's own, or is
    listed for two readers."""
    _, _, key = _rig(path)
    if not key.readers:
        raise KeyRefused(
            f"{_RIG} {path} lists no reader, so nobody could read the stream: add one with "
            f"`wlx trial-stream-key reader PATH --rig {path} --name NAME`")
    return key


def read_reader_key(path: Path | str) -> ReaderKey:
    """A reader's key, read from its file now: its own keypair and the rig's public key.
    Refused as `read_rig_key` refuses, and as the rig's key, or one that names no rig."""
    where = f"{_READER} {path}"
    _, parsed = _read(path, _READER)
    if "readers" in parsed.sections:
        raise KeyRefused(
            f"{where} is the rig's key (it lists readers), not a reader's; the rig's key never "
            f"leaves the rig")
    public, secret = _keypair(parsed, where)
    rig = parsed.first("stream", "rig-public-key")
    if rig is None:
        raise KeyRefused(f"{where} names no rig to read: a reader's key is made with `wlx "
                         f"trial-stream-key reader`, which writes the rig's public key in it")
    if not _is_z85_key(rig):
        raise KeyRefused(f"{where}'s rig-public-key is not a CURVE key (40 characters of Z85)")
    return ReaderKey(public=public, secret=secret, rig=rig.encode("ascii"))


def _create(path: Path, text: str, where: str) -> None:
    """Write `text` to a new file at `path`, readable by its owner only; never over one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise KeyRefused(f"{where} already exists; a key file is never overwritten") from None
    with os.fdopen(handle, "w", encoding="ascii") as out:
        out.write(text)


def _certificate(banner: str, public: bytes, secret: bytes) -> str:
    return (f"{banner}\nmetadata\ncurve\n    public-key = \"{public.decode('ascii')}\"\n"
            f"    secret-key = \"{secret.decode('ascii')}\"\n")


def make_rig_key(path: Path | str) -> RigKey:
    """A new rig key, written to `path` as a ZeroMQ secret certificate (the form pyzmq's
    `zmq.auth.create_certificates` writes and `zmq.auth.load_certificate` reads) followed by an
    empty list of readers, readable by its owner only. Refused if the file exists, or is inside
    a git checkout."""
    import zmq

    resolved = _outside_checkouts(Path(path), _RIG)
    public, secret = zmq.curve_keypair()
    _create(resolved, _certificate(_RIG_BANNER, public, secret) + "readers\n",
            f"{_RIG} {path}")
    return RigKey(public=public, secret=secret, readers=())


def _listable(rig: Path | str, name: str, public: bytes | None = None) -> tuple[Path, RigKey]:
    """The rig's key file a reader `name` (with `public`, when given) may be added to: refused if
    `name` is no name or is listed already, if the rig's file is not the rig's key or its list
    is not its last section, or if `public` is no CURVE key, is the rig's own, or is listed
    already."""
    if not isinstance(name, str) or not _READER_NAME.fullmatch(name):
        raise KeyRefused(
            f"a reader's name is letters, digits, '_', '.' and '-', starting with a letter or "
            f"digit, at most 64, and {name!r} is not one")
    rig_file, parsed, rig_key = _rig(rig)
    if any(reader.name == name for reader in rig_key.readers):
        raise KeyRefused(f"{_RIG} {rig} lists a reader {name} already; a reader is listed "
                         f"once, under a name of its own")
    if parsed.last != "readers":
        raise KeyRefused(f"{_RIG} {rig}'s list of readers is not its last section, so a reader "
                         f"cannot be added at its end; move the list there")
    if public is not None:
        if not _is_z85_key(public.decode("ascii")):
            raise KeyRefused("the reader's public key is not a CURVE key (40 characters of Z85)")
        if public == rig_key.public:
            raise KeyRefused(
                "the reader's public key is the rig's own public key: each reader has a "
                "keypair of its own, made with `wlx trial-stream-key reader`")
        for reader in rig_key.readers:
            if reader.public == public:
                raise KeyRefused(f"that public key is listed already, for {reader.name}, in "
                                 f"{_RIG} {rig}")
    return rig_file, rig_key


def _append(rig_file: Path, name: str, public: bytes) -> None:
    """`name`'s line, at the end of the rig's list (its last section), on a line of its own."""
    ends_in_newline = rig_file.read_bytes().endswith(b"\n")
    with open(rig_file, "a", encoding="ascii") as out:
        out.write(("" if ends_in_newline else "\n")
                  + f"    {name} = \"{public.decode('ascii')}\"\n")


def _reader_file(path: Path | str, rig_public: bytes) -> ReaderKey:
    """A new reader's keypair, written to `path` with the rig's public key."""
    import zmq

    resolved = _outside_checkouts(Path(path), _READER)
    public, secret = zmq.curve_keypair()
    _create(resolved, _certificate(_READER_BANNER, public, secret)
            + f"stream\n    rig-public-key = \"{rig_public.decode('ascii')}\"\n",
            f"{_READER} {path}")
    return ReaderKey(public=public, secret=secret, rig=rig_public)


def make_reader_key(path: Path | str, *, rig: Path | str, name: str) -> ReaderKey:
    """A new reader's key, written to `path` as a ZeroMQ secret certificate with the rig's
    public key, readable by its owner only, **and the reader listed in the rig's key file**
    under `name`, a line added at its end. Refused, with nothing written, as `_listable` refuses,
    if `path` exists, or if either is inside a git checkout."""
    rig_file, rig_key = _listable(rig, name)
    made = _reader_file(path, rig_key.public)
    _append(rig_file, name, made.public)
    return made


def _ascii_key(value: bytes | str, what: str) -> bytes:
    """`value` as ASCII bytes, or refused as no CURVE key: a stray character is never replaced
    by `?`, which is itself a Z85 character (the re-review of 2026-12-06, N2)."""
    try:
        return value.encode("ascii") if isinstance(value, str) else value.decode(
            "ascii").encode("ascii")
    except (UnicodeEncodeError, UnicodeDecodeError):
        raise KeyRefused(f"{what} is not a CURVE key (40 characters of Z85)") from None


def make_reader_key_alone(path: Path | str, *, rig_public: bytes | str) -> ReaderKey:
    """**A reader's key made on the reader's own computer** (the review of 2026-12-06, M5): its
    keypair and the rig's public key `rig_public`, written to `path`, readable by its owner only.
    Nothing is listed: the rig lists the reader by its public key alone (`list_reader`), so the
    secret never leaves the computer it was made on. Refused if `rig_public` is no CURVE key, if
    `path` exists, or if it is inside a git checkout."""
    rig_public = _ascii_key(rig_public, "the rig's public key")
    if not _is_z85_key(rig_public.decode("ascii")):
        raise KeyRefused("the rig's public key is not a CURVE key (40 characters of Z85)")
    return _reader_file(path, rig_public)


def list_reader(rig: Path | str, *, name: str, public: bytes | str) -> Reader:
    """**The reader `name` listed in the rig's key file by its public key alone** (M5): a line
    added at the list's end. Refused, with nothing written, as `_listable` refuses."""
    public = _ascii_key(public, "the reader's public key")
    rig_file, _ = _listable(rig, name, public)
    _append(rig_file, name, public)
    return Reader(name=name, public=public)


def keyed(socket, reader: ReaderKey) -> None:
    """Make `socket` (a reader's SUB, before it connects) a CURVE client holding `reader`'s
    key: the rig's public key as the server's, and the reader's own keypair. What the
    live-analysis PC does with its key file."""
    socket.curve_serverkey = reader.rig
    socket.curve_publickey = reader.public
    socket.curve_secretkey = reader.secret


def _answer(request: list, allowed: dict) -> list:
    """The ZAP reply to `request`, as a REP socket gives and takes them (its empty delimiter
    removed), RFC 27: version, request id, status code, status text, user id, metadata. **200
    only** for version 1.0, this stream's domain, CURVE, and exactly one credential equal to a
    listed reader's 32-byte public key (`allowed`, each key to its reader's name), compared in
    constant time against every one, the reader's name its user id; 400 for anything else; 500
    for a request too short to read."""
    if len(request) < 6:
        return [b"1.0", request[1] if len(request) > 1 else b"", b"500", b"malformed request",
                b"", b""]
    version, request_id, domain, _address, _identity, mechanism, *credentials = request
    who = None
    if len(credentials) == 1:
        for public, name in allowed.items():
            if hmac.compare_digest(credentials[0], public):
                who = name
    admitted = (
        version == b"1.0"
        and domain == ZAP_DOMAIN.encode("utf-8")
        and mechanism == b"CURVE"
        and who is not None
    )
    if admitted:
        return [b"1.0", request_id, b"200", b"OK", who.encode("utf-8"), b""]
    return [b"1.0", request_id, b"400", b"not a listed reader", b"", b""]


def _say_safely(say, line: str) -> None:
    """`say(line)`, any failure of it swallowed: a log that cannot be written never stops the
    gate, which would then refuse every reader."""
    if say is None:
        return
    try:
        say(line)
    except Exception:  # noqa: BLE001 -- see the docstring
        pass


class _Gate(threading.Thread):
    """The readers' ZAP handler: a REP socket on `ZAP_ENDPOINT` in the stream's own context,
    answered on this thread (`_answer`). It opens, uses and closes its socket on this thread
    alone. **It ends when the context is terminated**: its blocked receive returns
    `ContextTerminated`, it closes its socket, and the termination waiting on that socket
    returns. A gate that dies leaves no handler, and the stream then refuses every reader; one
    that dies for any other reason says so (`say`). **`bound` is set on every way out of its
    start** (the review of 2026-12-06, M2), so the stream's constructor never waits on a gate that
    failed before binding. **Each listed reader's first admission is said** (`say`: its name,
    public key and address; M6), and every admission counted by name (`admissions`); a refusal is
    only counted, so no stranger can fill the log."""

    def __init__(self, context, allowed: dict, counts: dict, admissions: dict, say) -> None:
        super().__init__(name="wlx-trial-stream-gate", daemon=True)
        self._context, self._allowed, self._counts = context, allowed, counts
        self._admissions, self._say = admissions, say
        self.bound = threading.Event()
        self.error: BaseException | None = None

    def run(self) -> None:
        import zmq
        from zmq.utils import z85

        sock = None
        try:
            sock = self._context.socket(zmq.REP)
            sock.setsockopt(zmq.LINGER, 0)
            sock.bind(ZAP_ENDPOINT)
        except Exception as error:  # noqa: BLE001 -- said by the constructor
            self.error = error
            if sock is not None:
                sock.close(linger=0)
            return
        finally:
            self.bound.set()
        try:
            while True:
                request = sock.recv_multipart()
                reply = _answer(request, self._allowed)
                if reply[2] != b"200":
                    self._counts["refused"] += 1
                    sock.send_multipart(reply)
                    continue
                self._counts["admitted"] += 1
                name = reply[4].decode("utf-8")
                first = name not in self._admissions
                self._admissions[name] = self._admissions.get(name, 0) + 1
                sock.send_multipart(reply)
                if first:
                    public = z85.encode(request[6]).decode("ascii")
                    where = request[3].decode("utf-8", "replace")
                    _say_safely(self._say, (
                        f"trial stream: reader {name} admitted, public key {public}, from "
                        f"{where}, at {time.strftime('%Y-%m-%d %H:%M:%S %Z')}"))
        except zmq.ContextTerminated:
            return
        except Exception as error:  # noqa: BLE001 -- said, and the stream fails closed
            _say_safely(self._say, (
                f"trial stream: its key gate stopped ({type(error).__name__}: {error}); no reader "
                f"can connect until wlx run or wlx taskd starts again"))
        finally:
            sock.close(linger=0)


class _Relay(threading.Thread):
    """**The stream's PUB, on a thread of its own** (the review of 2026-12-06, I1). A PUB reads
    its readers' subscriptions in whichever call next touches it, every one queued (libzmq 4.3.5,
    `xpub_t::xread_activated`: "while (pipe_->read (&msg))", read 2026-12-06), so a listed
    reader's flood of subscriptions cost the next `offer` tens of milliseconds when `offer` sent on
    the PUB itself. Here `offer` sends only on an in-process PUSH (`inbound`), and this thread runs
    `zmq.proxy` from its PULL to the PUB, inside libzmq with the GIL released (pyzmq's
    `zmq.proxy`), so every subscription is read here and never on the trial thread.

    **The PUB's options, set before its bind** (libzmq copies a socket's options into its
    listener at bind):
    - `MAXMSGSIZE`, `MAX_INBOUND_BYTES`: ZeroMQ's decoder sizes every inbound frame, a handshake
      command or a subscription alike, by what its sender declares, and refuses one over this
      bound by dropping the connection (libzmq 4.3.5, `v2_decoder_t::size_ready`, "Message size
      must not exceed the maximum allowed size", no exemption for commands; read 2026-12-06), so
      no host, keyed or not, makes the rig allocate a frame it declares;
    - `HANDSHAKE_IVL`, `HANDSHAKE_MS`: a connection that has not finished its handshake by then
      is dropped, so a connection that sends nothing holds a descriptor that long at most;
    - `HEARTBEAT_IVL` and `HEARTBEAT_TIMEOUT`, `HEARTBEAT_IVL_MS` and `HEARTBEAT_TIMEOUT_MS`: a
      reader that stops answering is disconnected, and its queue freed;
    - `SNDHWM` `hwm`, `LINGER` 0, CURVE with the rig's secret, the ZAP domain enforced.

    Opens, uses and closes its two sockets on this thread alone, and ends when the context is
    terminated (the proxy returns `ContextTerminated`). **A relay that stops for any other
    reason says so** (`say`; the re-review of 2026-12-06, R2), and every later line is counted
    `dropped`, its PULL gone. `bound` is set on every way out of its
    start, `endpoint` what the PUB bound, `error` why it did not."""

    def __init__(self, context, endpoint: str, inbound: str, hwm: int, secret: bytes,
                 say=None) -> None:
        super().__init__(name="wlx-trial-stream-relay", daemon=True)
        self._context, self._endpoint, self._inbound = context, endpoint, inbound
        self._hwm, self._secret, self._say = hwm, secret, say
        self.bound = threading.Event()
        self.endpoint: str | None = None
        self.error: BaseException | None = None

    def run(self) -> None:
        import zmq

        sockets: list = []
        try:
            try:
                pull = self._context.socket(zmq.PULL)
                sockets.append(pull)
                pull.setsockopt(zmq.LINGER, 0)
                pull.setsockopt(zmq.RCVHWM, self._hwm)
                pull.bind(self._inbound)
                pub = self._context.socket(zmq.PUB)
                sockets.append(pub)
                for option, value in (
                        (zmq.LINGER, 0),
                        (zmq.SNDHWM, self._hwm),
                        (zmq.MAXMSGSIZE, MAX_INBOUND_BYTES),
                        (zmq.HANDSHAKE_IVL, HANDSHAKE_MS),
                        (zmq.HEARTBEAT_IVL, HEARTBEAT_IVL_MS),
                        (zmq.HEARTBEAT_TIMEOUT, HEARTBEAT_TIMEOUT_MS),
                        (zmq.CURVE_SERVER, 1),
                        (zmq.CURVE_SECRETKEY, self._secret),
                        (zmq.ZAP_DOMAIN, ZAP_DOMAIN.encode("utf-8")),
                        (zmq.ZAP_ENFORCE_DOMAIN, 1)):
                    pub.setsockopt(option, value)
                pub.bind(self._endpoint)
                self.endpoint = pub.getsockopt_string(zmq.LAST_ENDPOINT)
            except Exception as error:  # noqa: BLE001 -- said by the constructor
                self.error = error
                return
            finally:
                self.bound.set()
            zmq.proxy(pull, pub)
        except zmq.ContextTerminated:
            return
        except Exception as error:  # noqa: BLE001 -- said; the stream then drops every line
            _say_safely(self._say, (
                f"trial stream: its relay stopped ({type(error).__name__}: {error}); every later "
                f"line is dropped until wlx run or wlx taskd starts again"))
        finally:
            for sock in sockets:
                sock.close(linger=0)


def _release(context, sockets: list) -> None:
    """Close the stream's own socket (the in-process PUSH `offer` sends on), then terminate its
    context: the gate and the relay, each blocked in libzmq, are woken with `ContextTerminated`,
    close their own sockets and end, and the termination returns. **Termination, never
    `destroy`**: `destroy` would close their sockets from this thread while they use them, and
    pyzmq's sockets are not thread-safe. The PUSH is held in `sockets`, never only by the stream,
    so a cyclic collection cannot free it unclosed and leave the termination waiting on it
    (`link._release` has that deadlock). Idempotent."""
    for sock in sockets:
        if not sock.closed:
            sock.close(linger=0)
    if not context.closed:
        context.term()


class ZmqTrialStream:
    """The stream: one PUB socket bound at `endpoint` (TCP only), on a relay thread of its own
    (`_Relay`), sending with high-water mark `hwm`, served with the rig's `key` and readable only
    by the readers it lists. `endpoint` is what ZeroMQ bound (`LAST_ENDPOINT`), a port 0 resolved;
    `readers`, the listed readers' names. `publisher`, fixed for the stream's life; `seq`, lines
    offered; `sent`, `dropped` (`zmq.Again`, the relay's queue full) and `failed` (anything else),
    their outcomes; `admitted` and `refused`, the gate's answers, and `admissions`, each reader's
    admissions by name, its first said through `say` (a callable taking one line, called on the
    gate's thread; `None` says nothing). Construction may raise, before any session runs; `offer`
    never does."""

    def __init__(self, endpoint: str, *, hwm: int, key: RigKey, say=None) -> None:
        if not isinstance(endpoint, str) or not endpoint.startswith("tcp://"):
            raise ValueError(
                f"the trial stream takes a tcp:// endpoint, not {endpoint!r}: its key is CURVE, "
                f"which ZeroMQ applies on the TCP transport (zmq_setsockopt(3), "
                f"ZMQ_CURVE_SERVER)")
        if isinstance(hwm, bool) or not isinstance(hwm, int) or hwm < 1:
            raise ValueError(
                f"the trial stream's hwm is a whole number of lines, 1 or more, not {hwm!r}: 0 "
                f"is ZeroMQ's no limit, every line queued for a reader that has died until TCP "
                f"gives up on it")
        if not isinstance(key, RigKey):
            raise TypeError("the trial stream needs the rig's key (trialstream.read_rig_key)")
        if not key.readers:
            raise ValueError("the rig's key lists no reader, so nobody could read the stream")
        import zmq
        from zmq.utils import z85

        if not zmq.has("curve"):
            raise RuntimeError(
                "this pyzmq's libzmq has no CURVE, so the trial stream cannot require its key; "
                "install pyzmq from its wheels, which bundle libsodium")
        self._zmq = zmq
        self.publisher = secrets.token_hex(8)
        self.readers = tuple(reader.name for reader in key.readers)
        self.seq = self.sent = self.dropped = self.failed = 0
        self._counts = {"admitted": 0, "refused": 0}
        #: Each listed reader's admissions so far, by name; its first said through `say`.
        self.admissions: dict[str, int] = {}
        self.endpoint: str | None = None
        self._out = None
        self._gate: _Gate | None = None
        self._relay: _Relay | None = None
        self._ctx = zmq.Context()
        #: The PUSH, appended the moment it exists, held by the finalizer (`_release`).
        self._sockets: list = []
        self._finalizer = weakref.finalize(self, _release, self._ctx, self._sockets)
        try:
            # The gate first, so no reader can reach the PUB before its key is checked.
            allowed = {z85.decode(reader.public): reader.name for reader in key.readers}
            self._gate = _Gate(self._ctx, allowed, self._counts, self.admissions, say)
            self._start(self._gate, "key gate")
            inbound = f"inproc://wlx-trial-stream-{self.publisher}"
            self._relay = _Relay(self._ctx, endpoint, inbound, hwm, key.secret, say)
            self._start(self._relay, f"PUB on {endpoint}")
            self.endpoint = self._relay.endpoint
            out = self._ctx.socket(zmq.PUSH)
            self._sockets.append(out)
            self._out = out
            out.setsockopt(zmq.LINGER, 0)
            out.setsockopt(zmq.SNDHWM, hwm)
            out.connect(inbound)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _start(thread, what: str) -> None:
        """Start `thread` and wait, bounded, for its socket: a sentence if it fails or never
        says (`STARTUP_WAIT_S`), never a wait without end."""
        thread.start()
        if not thread.bound.wait(STARTUP_WAIT_S):
            raise RuntimeError(f"the trial stream's {what} did not start within "
                               f"{STARTUP_WAIT_S:g} s")
        if thread.error is not None:
            raise RuntimeError(f"the trial stream's {what} could not start: "
                               f"{type(thread.error).__name__}: {thread.error}")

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
            self._out.send_multipart(message, flags=self._zmq.DONTWAIT)
        except self._zmq.Again:
            self.dropped += 1
        except Exception:
            self.failed += 1
        else:
            self.sent += 1

    def close(self) -> None:
        """Release the PUSH, the relay and its PUB, the gate and the context (`_release`); a
        second call does nothing."""
        _release(self._ctx, self._sockets)
        self._finalizer.detach()

    def __enter__(self) -> ZmqTrialStream:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
