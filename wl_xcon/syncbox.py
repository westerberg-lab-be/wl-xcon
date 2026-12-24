"""The sync box client: a real session's number comes only from the box (XC-460).

Design: `docs/superpowers/specs/2026-12-03-sync-box-client-design.md` (§1 the box, §3 each moment,
§5 the settings), approved by the PI 2026-12-03. **wl-sync's behavior is as read in its source**,
wl-sync `d10df6c` (its session code byte-identical to `fc18551`, the commit wl-preproc pins):
`wl_sync/endpoint.py`, `wl_sync/sessions.py` and `wl_sync/session.py`. Never infer it from its
README.

Three forms, one face (`open`, `close`, `current`, `address`), as the card has:

- **`Http`**, the real box: `GET /session`, and `POST /session/open` and `/session/close` with
  the box's bearer token, read from its file at every call so fixing the file needs no restart.
- **`Simulated`**, wl-sync's rules in process, for tests and development: minting one above the
  day's highest folder under the rig's root, a resent open by its `request_id`, a close by its id,
  `closed` on a missed close, the `_99` limit; and faults to take in order.
- **`Absent`**, used when no box is named: it refuses every call. A rig without a box cannot get
  a number, and a quiet stand-in would let a session open under none.

Every failure is a `Refused`: a plain sentence for the console, the box's HTTP status where it
answered, and `unknown`, true when the box may have acted (an answer lost after the request went,
a 500). **The token is never put in a sentence**: a token file is named by its path, never its
contents, and an answer that quotes the token has it struck out.

**The rig asks only when no session is open in it** (the design §2): nothing in a session, a run
or a trial calls this module, so no frame waits on the box. Each bound below is a setting of
`wlx taskd` (§5), a default and unmeasured; none is a timing claim.

Standard library only (`http.client`, `json`): no new dependency.
"""

from __future__ import annotations

import datetime
import http.client
import json
import math
import re
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

#: A session number's form, `YYYY-MM-DD_NN` (wl-sync `session.py`'s `_SESSION_ID_RE`). `usable` is
#: the whole check: `\d` takes any Unicode digit, so it also asks for ASCII and a real day.
NUMBER = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}")

#: The largest answer read. wl-sync's are one short JSON object; its own cap on a body is 64 KiB
#: (`endpoint.MAX_BODY_BYTES`).
MAX_ANSWER = 64 * 1024
#: The longest stretch of the box's own words quoted in a sentence.
_QUOTE = 300
#: The highest index of a day (wl-sync `sessions._MAX_INDEX`): the 100th open has nowhere to go.
_MAX_INDEX = 99
#: The faults `Simulated` takes, in the order a test lists them.
FAULTS = ("unreachable", 503, 500, 401, 403, "lost")


@dataclass(frozen=True, slots=True)
class Opened:
    """An open's answer: the box's number, when it opened, and the session it closed to make room
    (its close was missed), or `None`."""

    session_id: str
    opened_at: str
    closed: str | None


@dataclass(frozen=True, slots=True)
class Current:
    """`GET /session`: the session open on the box and when it opened, both `None` when none is."""

    session_id: str | None
    opened_at: str | None


@dataclass(frozen=True, slots=True)
class Closed:
    """A close's answer. `already` is `None` when the box closed `session_id`; otherwise the box
    said it was not open, and `already` is the session that is (`"none"` when none is). `earlier`
    is true when an earlier try of this close may have acted (no answer after it was sent, or a
    500), so the "not open" may be that try's doing: wl-sync's handover ("Retrying") calls it the
    expected outcome of a resent close (the whole-build review's M4)."""

    session_id: str
    already: str | None
    earlier: bool = False


class Refused(Exception):
    """The box gave no usable answer. `sentence` is plain, for the console; `status` the box's HTTP
    status, `None` where it did not answer; `unknown` true when the box may have acted."""

    def __init__(self, sentence: str, *, status: int | None = None, unknown: bool = False):
        super().__init__(sentence)
        self.sentence = sentence
        self.status = status
        self.unknown = unknown


def _parses(text: str) -> bool:
    """Whether wl-sync's `SessionId.parse` takes `text`: ASCII digits in `NUMBER`'s form and a real
    day (`_00` included)."""
    if not text.isascii() or NUMBER.fullmatch(text) is None:
        return False
    try:
        datetime.date.fromisoformat(text[:10])
    except ValueError:
        return False
    return True


def usable(text: object) -> str | None:
    """Why `text` is not a session number the box could have minted, or `None` when it is:
    `YYYY-MM-DD_NN` in ASCII digits, a real day, index 01 to 99. `_00` is the box's stand-in
    between sessions, never a session (wl-sync `sessions.unassigned_id`)."""
    if not isinstance(text, str):
        return f"{text!r} is not text"
    if not _parses(text):
        return f"{text[:40]!r} is not a session number of the form YYYY-MM-DD_NN"
    if text.endswith("_00"):
        return f"{text} is the box's between-sessions stand-in, never a session"
    return None


def _quote(said: object) -> str:
    text = said if isinstance(said, str) else json.dumps(said)
    return text if len(text) <= _QUOTE else text[:_QUOTE] + "..."


def _tries(count: int) -> str:
    return "1 try" if count == 1 else f"{count} tries"


class _NoAnswer(Exception):
    """No answer to read: `why` in words, and whether the request had gone (`sent`)."""

    def __init__(self, why: str, sent: bool):
        super().__init__(why)
        self.why, self.sent = why, sent


def _why(error: BaseException, bound_s: float) -> str:
    if isinstance(error, TimeoutError):
        return f"no answer within {bound_s:g} s"
    if isinstance(error, http.client.RemoteDisconnected):
        return "the connection closed without an answer"
    if isinstance(error, OSError) and error.strerror:
        return error.strerror[:1].lower() + error.strerror[1:]
    return type(error).__name__


class _Deadline(socket.socket):
    """A connected socket whose every wait ends by one instant, `deadline` on `time.monotonic`:
    before each send or receive its timeout is set to what is left, and once nothing is left it
    raises `TimeoutError` without waiting. `http.client` reads the answer through this socket's
    own `recv_into` (`socket.makefile`), so the bound is over the whole reply, however it is cut."""

    deadline: float

    @classmethod
    def after(cls, connected: socket.socket, seconds: float) -> "_Deadline":
        """`connected`, taken over (its own object detached), bounded `seconds` from now."""
        made = cls(fileno=connected.detach())
        made.deadline = time.monotonic() + seconds
        made._left()
        return made

    def _left(self) -> None:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("timed out")
        self.settimeout(left)

    def recv_into(self, *args, **kwargs):
        self._left()
        return super().recv_into(*args, **kwargs)

    def recv(self, *args, **kwargs):
        self._left()
        return super().recv(*args, **kwargs)

    def send(self, *args, **kwargs):
        self._left()
        return super().send(*args, **kwargs)

    def sendall(self, *args, **kwargs):
        # A timeout bounds `sendall` as a whole (Python 3.5 on), so what is left bounds it.
        self._left()
        return super().sendall(*args, **kwargs)


class Http:
    """The real box at `host:port`, its token in `token_file`.

    Resends on no answer, a 503 or a 500, `attempts` times in all, `gap_s` apart, the same body
    each time: an open's `request_id` makes it safe to resend (wl-sync `sessions.open_session`), and
    a close names its session. Every other answer is final. `connect_s` bounds the connection, and
    `reply_s` the rest of a try, **a deadline over the whole of it**, from the connection made to
    the answer's last byte read (`_Deadline`), never a limit on each read: a box dripping its answer
    a byte at a time is cut off at `reply_s` as one that never answers is (the ruling of
    2026-12-03). **`connect_s` bounds the whole connection, the name's lookup included**
    (`_connect`; the ruling of 2026-12-03 on the whole-build review's I1): the lookup runs on a
    worker thread waited on for what is left of it, and every address the lookup gives shares
    what remains, never `connect_s` each. So a try waits at most `connect_s + reply_s`, plus the
    little work between the waits; a lookup still running when its wait ends is left to finish on
    its own (a daemon thread holding nothing of the call). An IP address needs no lookup, and is
    what a rig is best given.
    """

    def __init__(
        self,
        host: str,
        port: int,
        token_file: Path | str,
        *,
        connect_s: float = 2.0,
        reply_s: float = 10.0,
        attempts: int = 3,
        gap_s: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not 0 < port < 65536:
            raise ValueError(f"port {port} is not 1 to 65535")
        if attempts < 1:
            raise ValueError("attempts must be at least 1")
        if (not all(math.isfinite(value) for value in (connect_s, reply_s, gap_s))
                or connect_s <= 0 or reply_s <= 0 or gap_s < 0):
            raise ValueError("the timeouts must be numbers above 0 and the gap one not below it")
        self.host, self.port, self.token_file = host, port, Path(token_file)
        self.connect_s, self.reply_s, self.attempts, self.gap_s = connect_s, reply_s, attempts, gap_s
        self._sleep = sleep
        self.address = f"{host}:{port}"

    # ---- the three calls --------------------------------------------------------------------

    def open(self, request_id: str) -> Opened:
        status, data, unknown, tries = self._ask("the open", "/session/open", {"request_id": request_id})
        if status == 200:
            if (isinstance(data, dict) and isinstance(data.get("session_id"), str)
                    and isinstance(data.get("opened_at"), str)
                    and (data.get("closed") is None or isinstance(data.get("closed"), str))):
                return Opened(data["session_id"], data["opened_at"], data.get("closed"))
            raise self._unshaped("the open", data, unknown=True)
        raise self._final("the open", status, data, unknown, tries)

    def close(self, session_id: str) -> Closed:
        what = f"the close of {session_id}"
        status, data, unknown, tries = self._ask(what, "/session/close", {"session_id": session_id})
        if status == 200:
            if isinstance(data, dict) and isinstance(data.get("closed"), str):
                return Closed(data["closed"], None)
            raise self._unshaped(what, data, unknown=True)
        if status == 409 and isinstance(data, dict) and "open" in data:
            # wl-sync's `WrongSession`: the session named is not open, and `open` is the one that is.
            # On a resend, the first try may be what closed it (its handover, "Retrying").
            already = data["open"]
            if already is None or isinstance(already, str):
                return Closed(session_id, "none" if already is None else already, earlier=unknown)
        raise self._final(what, status, data, unknown, tries)

    def current(self) -> Current:
        what = "the question of which session is open"
        status, data, _, tries = self._ask(what, "/session", None)
        if status == 200:
            if (isinstance(data, dict) and {"session_id", "opened_at"} <= data.keys()
                    and all(data[key] is None or isinstance(data[key], str)
                            for key in ("session_id", "opened_at"))):
                return Current(data["session_id"], data["opened_at"])
            raise self._unshaped(what, data, unknown=False)
        # A read never acts, so its outcome is never unknown.
        raise self._final(what, status, data, False, tries, acts=False)

    # ---- the exchange -----------------------------------------------------------------------

    def _ask(self, what: str, path: str, payload: dict | None):
        """Send until a final answer: `(status, data, unknown, tries)`, `data` the JSON read or
        `None`. `unknown` is whether any try may have acted. Raises `Refused` when every try
        went unanswered, or was answered 500 or 503."""
        token = None if payload is None else self._token()
        # Kept for `_scrub`, so no sentence about this call can carry the token: a read sends none,
        # but the box holds it, so it is struck out of a read's sentences too where the file holds it.
        self._said_token = token if token is not None else self._token_if_any()
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        acts = payload is not None
        unknown = False
        for attempt in range(1, self.attempts + 1):
            if attempt > 1:
                self._sleep(self.gap_s)
            try:
                status, data = self._exchange("GET" if body is None else "POST", path, body, token)
            except _NoAnswer as none:
                unknown = unknown or (acts and none.sent)
                last: tuple[int | None, str] = (None, none.why)
                continue
            if status in (500, 503):
                unknown = unknown or (acts and status == 500)
                last = (status, _box_words(data, status))
                continue
            return status, data, unknown, attempt
        status, why = last
        if status is None:
            sentence = (f"the sync box at {self.address} did not answer {what} ({why}, "
                        f"{_tries(self.attempts)})")
            if unknown:
                sentence += "; it may have acted"
        elif status == 503:
            sentence = (f"the sync box at {self.address} was busy and changed nothing: {why} "
                        f"(HTTP 503, {_tries(self.attempts)})")
            if unknown:
                sentence += "; an earlier try may have acted"
        else:
            outcome = ", so whether it acted is unknown" if acts else ""
            sentence = (f"the sync box at {self.address} failed {what}{outcome}: {why} "
                        f"(HTTP 500, {_tries(self.attempts)})")
        raise Refused(self._scrub(sentence), status=status, unknown=unknown)

    def _exchange(self, method: str, path: str, body: bytes | None, token: str | None):
        """One request: `(status, data)`, `data` the JSON object or list read, or `None` where the
        answer is not JSON or over `MAX_ANSWER`. Raises `_NoAnswer`."""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=self.connect_s)
        try:
            # Connected here, never by `http.client`, whose `connect` looks the name up with no
            # bound and gives each address the whole timeout (`socket.create_connection`).
            connection.sock = _Deadline.after(self._connect(), self.reply_s)
            try:
                connection.putrequest(method, path, skip_accept_encoding=True)
                connection.putheader("Accept", "application/json")
                if body is not None:
                    connection.putheader("Content-Type", "application/json")
                    connection.putheader("Content-Length", str(len(body)))
                    # Bytes: wl-sync compares the header's bytes with the token's UTF-8.
                    connection.putheader("Authorization", b"Bearer " + token.encode("utf-8"))
                connection.endheaders(body)
                response = connection.getresponse()
                raw = response.read(MAX_ANSWER + 1)
            except (OSError, http.client.HTTPException) as error:
                raise _NoAnswer(_why(error, self.reply_s), sent=True) from None
            status = response.status
        finally:
            connection.close()
        if len(raw) > MAX_ANSWER:
            return status, None
        try:
            return status, json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return status, None

    def _connect(self) -> socket.socket:
        """**A connection to the box within `connect_s`, all of it**: the name looked up
        (`_lookup`) and each address it gives tried in turn, every wait given only what is left of
        one budget. Raises `_NoAnswer`, nothing sent: the budget spent (`no connection within`),
        or the last address's own failure (refused, unreachable) when every address failed
        within it."""
        deadline = time.monotonic() + self.connect_s
        failed: OSError | None = None
        for family, kind, proto, _, address in _lookup(self.host, self.port, self.connect_s):
            left = deadline - time.monotonic()
            if left <= 0:
                failed = None
                break
            made = socket.socket(family, kind, proto)
            try:
                made.settimeout(left)
                made.connect(address)
            except OSError as error:
                made.close()
                failed = error
                continue
            return made
        if failed is None or isinstance(failed, TimeoutError):
            raise _NoAnswer(f"no connection within {self.connect_s:g} s", sent=False)
        raise _NoAnswer(_why(failed, self.connect_s), sent=False)

    def _token(self) -> str:
        """The token, read now. Refused, naming the file and never its contents: missing, a
        folder, unreadable, not UTF-8, empty, or more than one line."""
        path = self.token_file
        where = f"the token file for the sync box at {self.address}, {path},"
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            raise Refused(f"{where} does not exist") from None
        except IsADirectoryError:
            raise Refused(f"{where} is a folder, not a file") from None
        except PermissionError:
            raise Refused(f"{where} cannot be read (permission denied)") from None
        except OSError as error:
            raise Refused(f"{where} cannot be read ({_why(error, 0)})") from None
        try:
            token = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            raise Refused(f"{where} is not UTF-8 text") from None
        if not token:
            raise Refused(f"{where} is empty")
        if not token.isprintable():
            raise Refused(f"{where} must hold the token on one line and nothing else; it holds a "
                          f"line break or a character no HTTP header can carry")
        return token

    def _token_if_any(self) -> str | None:
        try:
            return self._token()
        except Refused:
            return None

    # ---- sentences --------------------------------------------------------------------------

    def _scrub(self, sentence: str) -> str:
        token = getattr(self, "_said_token", None)
        return sentence.replace(token, "[the token]") if token else sentence

    def _final(self, what: str, status: int, data: object, unknown: bool, tries: int, *,
               acts: bool = True) -> Refused:
        """A final answer that is not the call's: refused with the box's own words. A 5xx other
        than wl-sync's 500 and 503 is not the box's, and an open or a close it answered may have
        acted."""
        unknown = unknown or (acts and status >= 500)
        sentence = (f"the sync box at {self.address} refused {what}: {_box_words(data, status)} "
                    f"(HTTP {status}{', ' + _tries(tries) if tries > 1 else ''})")
        return Refused(self._scrub(sentence), status=status, unknown=unknown)

    def _unshaped(self, what: str, data: object, *, unknown: bool) -> Refused:
        said = "not JSON" if data is None else f"not as wl-sync answers: {_quote(data)}"
        sentence = f"the sync box at {self.address} answered {what} with HTTP 200, {said}"
        if unknown:
            sentence += "; it may have acted"
        return Refused(self._scrub(sentence), status=200, unknown=unknown)


def _lookup(host: str, port: int, within_s: float) -> list:
    """**`host`'s addresses, looked up within `within_s`** (the whole-build review's I1):
    `socket.getaddrinfo`, which no timeout bounds, on a daemon thread waited on `within_s`. Raises
    `_NoAnswer`, nothing sent: the lookup still running then, its own failure (no such name), or a
    host no resolver can take (the review's M1: a label over 63 characters is a `UnicodeError`
    from the IDNA codec, which is no `OSError`)."""
    found: list = []

    def look() -> None:
        try:
            found.append(socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM))
        except BaseException as error:  # noqa: BLE001 - handed back to the caller below
            found.append(error)

    worker = threading.Thread(target=look, name="wlx-sync-box-lookup", daemon=True)
    worker.start()
    worker.join(within_s)
    if not found:
        raise _NoAnswer(f"the name {host[:80]} was not looked up within {within_s:g} s",
                        sent=False)
    (result,) = found
    if isinstance(result, OSError):
        raise _NoAnswer(f"the name {host[:80]} was not found ({_why(result, within_s)})",
                        sent=False)
    if isinstance(result, (UnicodeError, ValueError)):
        raise _NoAnswer(f"{host[:80]!r} is no host name a resolver takes", sent=False)
    if isinstance(result, BaseException):
        raise result
    return result


def _box_words(data: object, status: int) -> str:
    """The box's own words for an answer: its `error`, quoted, or what the answer was instead."""
    if isinstance(data, dict) and isinstance(data.get("error"), str):
        return f'"{_quote(data["error"])}"'
    if data is None:
        return "its answer is not JSON, so not wl-sync's (is something else on that port?)"
    return f"an answer not shaped as wl-sync's: {_quote(data)}"


class Simulated:
    """wl-sync's session rules in process, for tests and development (`--sync-box simulated`).

    Mints `YYYY-MM-DD_NN` one above the day's highest `<day>_NN` folder under `root` (the rig's
    own folders) or the highest it gave, the day from `wall_clock` (seconds since the epoch, read
    in local time). A number given is spent whether or not its folder is ever made, as the box's
    folder is made before it answers.

    `faults` are taken one per call, in order, whatever the call: `"unreachable"` (no answer,
    nothing done), `503` (nothing done), `500` (nothing done, but an open's or close's outcome
    unknown), `401`, `403`, and `"lost"` (the call acts, then its answer is lost: unknown). A read
    never acts, so it is never unknown. `asked` records every call, a faulted one included.
    """

    address = "simulated"

    def __init__(self, root: Path, wall_clock: Callable[[], float], *, faults: list | None = None):
        self.root, self.wall_clock = Path(root), wall_clock
        self.faults = list(faults or [])
        for fault in self.faults:
            if fault not in FAULTS:
                raise ValueError(f"no simulated fault {fault!r}; the faults are {FAULTS}")
        self.asked: list[tuple[str, str | None]] = []
        self._open: tuple[str, str, str] | None = None
        self._given: set[str] = set()

    def open(self, request_id: str) -> Opened:
        self.asked.append(("open", request_id))
        fault = self._fault("the open", acts=True)
        if not isinstance(request_id, str) or not request_id:
            raise Refused("the simulated sync box refused the open: request_id must be a non-empty "
                          "string (HTTP 400)", status=400)
        if self._open is not None and self._open[2] == request_id:
            opened = Opened(self._open[0], self._open[1], None)
        else:
            now = datetime.datetime.fromtimestamp(self.wall_clock()).astimezone()
            session_id = self._next(now.date())
            closed = None if self._open is None else self._open[0]
            self._given.add(session_id)
            self._open = (session_id, now.isoformat(), request_id)
            opened = Opened(session_id, now.isoformat(), closed)
        self._lost(fault, "the open")
        return opened

    def close(self, session_id: str) -> Closed:
        self.asked.append(("close", session_id))
        fault = self._fault(f"the close of {session_id}", acts=True)
        if not isinstance(session_id, str) or not _parses(session_id):
            raise Refused(f"the simulated sync box refused the close: malformed session id: "
                          f"{session_id!r}, expected YYYY-MM-DD_NN (HTTP 400)", status=400)
        if self._open is not None and self._open[0] == session_id:
            self._open = None
            closed = Closed(session_id, None)
        else:
            closed = Closed(session_id, "none" if self._open is None else self._open[0])
        self._lost(fault, f"the close of {session_id}")
        return closed

    def current(self) -> Current:
        self.asked.append(("current", None))
        fault = self._fault("the question of which session is open", acts=False)
        current = Current(None, None) if self._open is None else Current(*self._open[:2])
        if fault == "lost":
            raise Refused("the simulated sync box's answer was lost (a fault for testing)")
        return current

    def _next(self, day: datetime.date) -> str:
        highest = 0
        named = [path.name for path in self.root.glob(f"{day.isoformat()}_??")] + list(self._given)
        for name in named:
            if name.startswith(day.isoformat()) and _parses(name):
                highest = max(highest, int(name[-2:]))
        if highest >= _MAX_INDEX:
            raise Refused(f'the simulated sync box refused the open: "{day.isoformat()} already '
                          f'has {_MAX_INDEX} sessions" (HTTP 409)', status=409)
        return f"{day.isoformat()}_{highest + 1:02d}"

    def _fault(self, what: str, *, acts: bool):
        """Take the next fault, raising for every one but `"lost"`, which acts first."""
        if not self.faults:
            return None
        fault = self.faults.pop(0)
        box = "the simulated sync box"
        if fault == "unreachable":
            raise Refused(f"{box} did not answer {what} (a fault for testing: unreachable)")
        if fault == 503:
            raise Refused(f"{box} was busy and changed nothing (a fault for testing; HTTP 503)",
                          status=503)
        if fault == 500:
            raise Refused(f"{box} failed {what}, so whether it acted is unknown (a fault for "
                          f"testing; HTTP 500)", status=500, unknown=acts)
        if fault == 401:
            raise Refused(f'{box} refused {what}: "missing or wrong bearer token" (a fault for '
                          f"testing; HTTP 401)", status=401)
        if fault == 403:
            raise Refused(f'{box} refused {what}: "this box has no token configured, so it refuses '
                          f'opens and closes" (a fault for testing; HTTP 403)', status=403)
        return fault

    @staticmethod
    def _lost(fault, what: str) -> None:
        if fault == "lost":
            raise Refused(f"the simulated sync box's answer to {what} was lost after it acted (a "
                          f"fault for testing); it may have acted", unknown=True)


class Absent:
    """No box is named: every call refused. **Refuses, rather than quietly doing nothing**, as
    `dio.Absent` does: a session's number comes only from the box, so no session opens here."""

    address = "none"

    def _refuse(self) -> Refused:
        return Refused("this rig names no sync box (wlx taskd --sync-box), so no session number "
                       "can come from one")

    def open(self, request_id: str) -> Opened:
        raise self._refuse()

    def close(self, session_id: str) -> Closed:
        raise self._refuse()

    def current(self) -> Current:
        raise self._refuse()
