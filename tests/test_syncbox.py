"""The sync box client, `wl_xcon.syncbox` (XC-460; its design's §1, §3 and §5, Task 1 of its plan).

`Http` is driven against a stub in this file, a stdlib `ThreadingHTTPServer` answering as wl-sync's
endpoint answers (`wl_sync/endpoint.py` at wl-sync `d10df6c`): each status of its table, and the
answers it never gives (a page that is not JSON, a reply that never comes, a connection dropped
after the request). `tests/test_syncbox_contract.py` drives it against wl-sync's own endpoint.
`Simulated` is wl-sync's rules in process, and `Absent` refuses.

No timing claim: the bounds here are test settings, and the one real wait (a stub that never answers)
is a tenth of a second per try.
"""

from __future__ import annotations

import datetime
import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from wl_xcon import syncbox
from wl_xcon.syncbox import (
    NUMBER,
    Absent,
    Closed,
    Current,
    Http,
    Opened,
    Refused,
    Simulated,
    usable,
)

#: Distinctive, so finding it in a message cannot be chance.
TOKEN = "tok-7f3a9c41-DISTINCTIVE-e58b"
OPENED_AT = "2026-12-03T09:15:02.123456-05:00"


# ---- the stub box -------------------------------------------------------------------------------


class _Stub(ThreadingHTTPServer):
    """Answers each request with the next of `answers`, recording each in `seen`.

    An answer is `(status, body)`, a dict body sent as JSON, a bytes one as given with
    `type`'s Content-Type (`text/html` by default)."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.answers: list[tuple[int, object]] = []
        self.seen: list[dict] = []
        self.type = "text/html"
        threading.Thread(target=lambda: self.serve_forever(poll_interval=0.05), daemon=True).start()

    @property
    def port(self) -> int:
        return self.server_address[1]


class _Handler(BaseHTTPRequestHandler):
    server: _Stub

    def log_message(self, format, *args):
        pass

    def _answer(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        self.server.seen.append({
            "method": self.command,
            "path": self.path,
            "headers": dict(self.headers.items()),
            "body": json.loads(raw) if raw else None,
        })
        status, body = self.server.answers.pop(0) if self.server.answers else (418, {"error": "no answer scripted"})
        if isinstance(body, bytes):
            data, kind = body, self.server.type
        else:
            data, kind = json.dumps(body).encode(), "application/json"
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _answer


@pytest.fixture
def stub():
    server = _Stub()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def token_file(tmp_path) -> Path:
    path = tmp_path / "session-token"
    path.write_text(TOKEN + "\n", encoding="utf-8")
    return path


class _Sleep:
    """A fake `sleep`: records each gap and never waits."""

    def __init__(self):
        self.gaps: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.gaps.append(seconds)


def _box(port: int, token_file: Path, sleep=None, **settings) -> Http:
    settings.setdefault("connect_s", 1.0)
    settings.setdefault("reply_s", 2.0)
    return Http("127.0.0.1", port, token_file, attempts=3, gap_s=0.5,
                sleep=sleep if sleep is not None else _Sleep(), **settings)


def _refusal(call) -> Refused:
    with pytest.raises(Refused) as caught:
        call()
    return caught.value


def _opened(session_id="2026-12-03_01", closed=None) -> dict:
    return {"session_id": session_id, "opened_at": OPENED_AT, "closed": closed}


# ---- the answers wl-sync gives, one status at a time ---------------------------------------------


def test_an_open_answered_200_gives_the_box_number(stub, token_file):
    stub.answers = [(200, _opened())]
    assert _box(stub.port, token_file).open("r-1") == Opened("2026-12-03_01", OPENED_AT, None)
    (sent,) = stub.seen
    assert (sent["method"], sent["path"], sent["body"]) == ("POST", "/session/open", {"request_id": "r-1"})
    assert sent["headers"]["Content-Type"] == "application/json"


def test_an_open_that_closed_another_names_it(stub, token_file):
    stub.answers = [(200, _opened("2026-12-03_02", closed="2026-12-03_01"))]
    assert _box(stub.port, token_file).open("r-2").closed == "2026-12-03_01"


def test_a_close_answered_200_is_closed(stub, token_file):
    stub.answers = [(200, {"closed": "2026-12-03_01"})]
    assert _box(stub.port, token_file).close("2026-12-03_01") == Closed("2026-12-03_01", None)
    (sent,) = stub.seen
    assert (sent["method"], sent["path"], sent["body"]) == (
        "POST", "/session/close", {"session_id": "2026-12-03_01"})


@pytest.mark.parametrize("answer, expected", [
    ({"session_id": None, "opened_at": None}, Current(None, None)),
    ({"session_id": "2026-12-03_04", "opened_at": OPENED_AT}, Current("2026-12-03_04", OPENED_AT)),
])
def test_current_reads_get_session(stub, token_file, answer, expected):
    stub.answers = [(200, answer)]
    assert _box(stub.port, token_file).current() == expected
    (sent,) = stub.seen
    assert (sent["method"], sent["path"]) == ("GET", "/session")


@pytest.mark.parametrize("close_open, already", [("2026-12-03_02", "2026-12-03_02"), (None, "none")])
def test_a_409_close_with_open_says_the_session_was_not_open(stub, token_file, close_open, already):
    error = "open session is 2026-12-03_02" if close_open else "no session is open"
    stub.answers = [(409, {"error": error, "open": close_open})]
    assert _box(stub.port, token_file).close("2026-12-03_01") == Closed("2026-12-03_01", already)
    assert len(stub.seen) == 1


@pytest.mark.parametrize("first, earlier", [(500, True), (503, False)])
def test_a_resent_close_told_not_open_says_an_earlier_try_may_have_closed_it(stub, token_file,
                                                                             first, earlier):
    """The whole-build review's M4: a close resent after a try that may have acted (a 500) and told
    "not open" may have been closed by that try (wl-sync's handover, "Retrying"): `earlier` says so.
    A 503 changed nothing, so its resend's "not open" is the box's own."""
    stub.answers = [(first, {"error": "the recording loop failed the close"}),
                    (409, {"error": "no session is open", "open": None})]
    closed = _box(stub.port, token_file).close("2026-12-03_01")
    assert closed == Closed("2026-12-03_01", "none", earlier=earlier)
    assert len(stub.seen) == 2


#: wl-sync's refusals (`endpoint.py`), each final: never resent, nothing done.
FINAL = [
    (400, "request_id must be a non-empty string"),
    (401, "missing or wrong bearer token"),
    (403, "this box has no token configured, so it refuses opens and closes"),
    (404, "no such path: /session/open"),
    (405, "GET not allowed on /session/open"),
    (409, "2026-12-03 already has 99 sessions"),
    (413, "body is 70000 bytes; the limit is 65536"),
]


@pytest.mark.parametrize("status, error", FINAL)
def test_each_refusal_quotes_the_box_and_is_not_resent(stub, token_file, status, error):
    stub.answers = [(status, {"error": error})]
    refused = _refusal(lambda: _box(stub.port, token_file).open("r-1"))
    assert (refused.status, refused.unknown) == (status, False)
    assert error in refused.sentence and f"127.0.0.1:{stub.port}" in refused.sentence
    assert len(stub.seen) == 1


def test_a_close_refused_409_without_open_is_refused(stub, token_file):
    stub.answers = [(409, {"error": "something else"})]
    refused = _refusal(lambda: _box(stub.port, token_file).close("2026-12-03_01"))
    assert (refused.status, refused.unknown) == (409, False) and "something else" in refused.sentence


def test_a_500_is_resent_with_the_same_request_id_and_its_outcome_unknown(stub, token_file):
    error = "OSError: [Errno 28] No space left on device"
    stub.answers = [(500, {"error": error})] * 3
    sleep = _Sleep()
    refused = _refusal(lambda: _box(stub.port, token_file, sleep).open("r-500"))
    assert (refused.status, refused.unknown) == (500, True)
    assert error in refused.sentence and "3 tries" in refused.sentence
    assert [sent["body"] for sent in stub.seen] == [{"request_id": "r-500"}] * 3
    assert sleep.gaps == [0.5, 0.5]


def test_a_503_is_resent_and_changed_nothing(stub, token_file):
    error = "the recording loop did not take the request in time; nothing was changed"
    stub.answers = [(503, {"error": error})] * 3
    refused = _refusal(lambda: _box(stub.port, token_file).open("r-503"))
    assert (refused.status, refused.unknown) == (503, False)
    assert error in refused.sentence and "3 tries" in refused.sentence
    assert [sent["body"] for sent in stub.seen] == [{"request_id": "r-503"}] * 3


def test_a_503_then_an_answer_gives_the_answer(stub, token_file):
    stub.answers = [(503, {"error": "busy"}), (200, _opened())]
    assert _box(stub.port, token_file).open("r-1").session_id == "2026-12-03_01"
    assert [sent["body"] for sent in stub.seen] == [{"request_id": "r-1"}] * 2


def test_a_500_then_503s_stays_unknown(stub, token_file):
    stub.answers = [(500, {"error": "boom"}), (503, {"error": "busy"}), (503, {"error": "busy"})]
    refused = _refusal(lambda: _box(stub.port, token_file).open("r-1"))
    assert (refused.status, refused.unknown) == (503, True)


def test_a_close_is_resent_with_the_same_id(stub, token_file):
    stub.answers = [(500, {"error": "boom"}), (409, {"error": "no session is open", "open": None})]
    assert _box(stub.port, token_file).close("2026-12-03_01") == Closed("2026-12-03_01", "none",
                                                                       earlier=True)
    assert [sent["body"] for sent in stub.seen] == [{"session_id": "2026-12-03_01"}] * 2


def test_attempts_bounds_the_resends(stub, token_file):
    stub.answers = [(503, {"error": "busy"})] * 5
    box = Http("127.0.0.1", stub.port, token_file, attempts=2, gap_s=0.25, sleep=(sleep := _Sleep()))
    assert _refusal(lambda: box.open("r-1")).status == 503
    assert len(stub.seen) == 2 and sleep.gaps == [0.25]


# ---- answers wl-sync never gives ------------------------------------------------------------------


def test_an_html_page_is_not_the_box(stub, token_file):
    stub.answers = [(404, b"<html><body>Not Found</body></html>")]
    refused = _refusal(lambda: _box(stub.port, token_file).open("r-1"))
    assert (refused.status, refused.unknown) == (404, False)
    assert "not JSON" in refused.sentence and len(stub.seen) == 1


def test_a_200_that_is_not_json_leaves_the_open_unknown(stub, token_file):
    stub.type = "text/plain"
    stub.answers = [(200, b"ok")]
    refused = _refusal(lambda: _box(stub.port, token_file).open("r-1"))
    assert (refused.status, refused.unknown) == (200, True)
    assert "not JSON" in refused.sentence and len(stub.seen) == 1


@pytest.mark.parametrize("answer", [
    ["2026-12-03_01"],
    {"session_id": 7, "opened_at": OPENED_AT, "closed": None},
    {"opened_at": OPENED_AT, "closed": None},
    {"session_id": "2026-12-03_01", "opened_at": OPENED_AT, "closed": 3},
])
def test_a_200_open_not_shaped_as_wl_syncs_is_unknown(stub, token_file, answer):
    stub.answers = [(200, answer)]
    refused = _refusal(lambda: _box(stub.port, token_file).open("r-1"))
    assert (refused.status, refused.unknown) == (200, True)


def test_a_200_close_not_shaped_as_wl_syncs_is_unknown(stub, token_file):
    stub.answers = [(200, {"closed": None})]
    refused = _refusal(lambda: _box(stub.port, token_file).close("2026-12-03_01"))
    assert (refused.status, refused.unknown) == (200, True)


def test_a_current_not_shaped_as_wl_syncs_is_refused(stub, token_file):
    stub.answers = [(200, {"session_id": 1, "opened_at": None})]
    refused = _refusal(lambda: _box(stub.port, token_file).current())
    assert (refused.status, refused.unknown) == (200, False)


def test_an_answer_over_the_cap_is_not_read(stub, token_file):
    # Valid JSON whatever its length, so only the cap refuses it.
    stub.type = "application/json"
    stub.answers = [(200, json.dumps(_opened()).encode() + b" " * syncbox.MAX_ANSWER)]
    refused = _refusal(lambda: _box(stub.port, token_file).open("r-1"))
    assert (refused.status, refused.unknown) == (200, True)


def test_an_answer_at_the_cap_is_read(stub, token_file):
    stub.type = "application/json"
    body = json.dumps(_opened()).encode()
    stub.answers = [(200, body + b" " * (syncbox.MAX_ANSWER - len(body)))]
    assert _box(stub.port, token_file).open("r-1").session_id == "2026-12-03_01"


def test_a_read_answered_500_never_acted(stub, token_file):
    stub.answers = [(500, {"error": "boom"})] * 3
    refused = _refusal(lambda: _box(stub.port, token_file).current())
    assert (refused.status, refused.unknown) == (500, False) and len(stub.seen) == 3
    assert "unknown" not in refused.sentence


def test_another_5xx_is_final_and_unknown(stub, token_file):
    stub.answers = [(502, b"<html>Bad Gateway</html>")]
    refused = _refusal(lambda: _box(stub.port, token_file).open("r-1"))
    assert (refused.status, refused.unknown) == (502, True) and len(stub.seen) == 1


# ---- no answer ------------------------------------------------------------------------------------


def _closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_connection_refused_is_resent_and_nothing_was_sent(token_file):
    sleep = _Sleep()
    port = _closed_port()
    refused = _refusal(lambda: _box(port, token_file, sleep).open("r-1"))
    assert (refused.status, refused.unknown) == (None, False)
    assert f"127.0.0.1:{port}" in refused.sentence and "3 tries" in refused.sentence
    assert "refused" in refused.sentence.lower()
    assert sleep.gaps == [0.5, 0.5]


class _Silent:
    """Accepts, reads the request, and then either never answers or hangs up."""

    def __init__(self, hang_up: bool):
        self.socket = socket.socket()
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(8)
        self.port = self.socket.getsockname()[1]
        self.requests: list[bytes] = []
        self.held: list[socket.socket] = []
        self.hang_up = hang_up
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                peer, _ = self.socket.accept()
            except OSError:
                return
            peer.settimeout(2)
            try:
                self.requests.append(self._read(peer))
            except OSError:
                pass
            if self.hang_up:
                peer.close()
            else:
                self.held.append(peer)

    @staticmethod
    def _read(peer: socket.socket) -> bytes:
        """The whole request: its head, then the body its Content-Length gives."""
        got = b""
        while b"\r\n\r\n" not in got:
            chunk = peer.recv(65536)
            if not chunk:
                return got
            got += chunk
        head, _, body = got.partition(b"\r\n\r\n")
        length = next((int(line.split(b":", 1)[1]) for line in head.split(b"\r\n")
                       if line.lower().startswith(b"content-length:")), 0)
        while len(body) < length:
            chunk = peer.recv(65536)
            if not chunk:
                break
            body += chunk
        return head + b"\r\n\r\n" + body

    def close(self):
        self.socket.close()
        for peer in self.held:
            peer.close()


@pytest.fixture
def silent():
    made = []

    def make(hang_up: bool) -> _Silent:
        made.append(_Silent(hang_up))
        return made[-1]

    yield make
    for server in made:
        server.close()


def test_a_reply_that_never_comes_is_bounded_by_reply_s(silent, token_file):
    server = silent(hang_up=False)
    sleep = _Sleep()
    box = _box(server.port, token_file, sleep, reply_s=0.1)
    began, ended = time.monotonic(), []
    # On a thread, so a client that waits forever fails this test rather than hanging the suite.
    asking = threading.Thread(target=lambda: ended.append(_refusal(lambda: box.open("r-hung"))),
                              daemon=True)
    asking.start()
    asking.join(timeout=5)
    assert ended, "the open was still waiting after 5 s"
    (refused,) = ended
    assert time.monotonic() - began < 1.0
    assert (refused.status, refused.unknown) == (None, True)
    assert "3 tries" in refused.sentence and "0.1 s" in refused.sentence
    assert len(server.requests) == 3 and all(b"r-hung" in sent for sent in server.requests)
    assert sleep.gaps == [0.5, 0.5]


def test_a_read_that_never_comes_back_did_nothing(silent, token_file):
    server = silent(hang_up=False)
    refused = _refusal(lambda: _box(server.port, token_file, reply_s=0.1).current())
    assert (refused.status, refused.unknown) == (None, False)


def test_a_connection_dropped_after_the_request_is_unknown_and_resent(silent, token_file):
    server = silent(hang_up=True)
    refused = _refusal(lambda: _box(server.port, token_file).open("r-drop"))
    assert (refused.status, refused.unknown) == (None, True)
    assert len(server.requests) == 3 and all(b"r-drop" in sent for sent in server.requests)


class _Drip(_Silent):
    """Reads the request, then answers wl-sync's 200 to an open one byte at a time, `gap_s` apart:
    every byte comes well within any one wait, and the whole answer takes far longer than any."""

    def __init__(self, gap_s: float):
        self.gap_s = gap_s
        super().__init__(hang_up=False)

    def _serve(self):
        try:
            peer, _ = self.socket.accept()
        except OSError:
            return
        self.held.append(peer)
        try:
            self.requests.append(self._read(peer))
            body = json.dumps(_opened()).encode()
            answer = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                      + str(len(body)).encode() + b"\r\n\r\n" + body)
            for byte in answer:
                peer.sendall(bytes([byte]))
                time.sleep(self.gap_s)
        except OSError:
            pass


def test_a_reply_that_drips_is_bounded_by_reply_s_over_the_whole_reply(token_file):
    """The ruling of 2026-12-03: `reply_s` is a deadline over the whole reply, not a limit on each
    read, so a box that sends its answer a byte at a time is still cut off at `reply_s`. Here each
    byte comes 0.02 s after the last, and the answer's ~150 bytes take ~3 s; `reply_s` is 0.3 s."""
    server = _Drip(gap_s=0.02)
    try:
        box = Http("127.0.0.1", server.port, token_file, connect_s=1.0, reply_s=0.3, attempts=1,
                   sleep=_Sleep())
        began, ended = time.monotonic(), []

        def ask():
            try:
                ended.append(box.open("r-drip"))
            except Refused as refused:
                ended.append(refused)

        asking = threading.Thread(target=ask, daemon=True)
        asking.start()
        asking.join(timeout=10)
        took = time.monotonic() - began
        assert ended, "the open was still waiting after 10 s"
        (refused,) = ended
        assert isinstance(refused, Refused), f"the dripped answer was read whole in {took:.2f} s"
        assert took < 1.5, f"the wait ran {took:.2f} s against a 0.3 s deadline"
        assert (refused.status, refused.unknown) == (None, True)
        assert "no answer within 0.3 s" in refused.sentence and "1 try" in refused.sentence
        assert len(server.requests) == 1
    finally:
        server.close()


def test_a_deadline_passed_between_reads_times_out_at_once():
    """`_Deadline`: once its instant has passed, the next read raises `TimeoutError` without
    waiting -- never a negative timeout, which `socket.settimeout` refuses with a `ValueError`
    that no caller would read as a box that did not answer."""
    from wl_xcon.syncbox import _Deadline

    ours, theirs = socket.socketpair()
    try:
        bounded = _Deadline.after(ours, 0.05)
        time.sleep(0.1)
        began = time.monotonic()
        with pytest.raises(TimeoutError):
            bounded.recv(1)
        with pytest.raises(TimeoutError):
            bounded.recv_into(bytearray(1))
        with pytest.raises(TimeoutError):
            bounded.sendall(b"x")
        with pytest.raises(TimeoutError):
            bounded.send(b"x")
        assert time.monotonic() - began < 0.05
        bounded.close()
    finally:
        theirs.close()


def test_a_deadline_bounds_a_read_by_what_is_left():
    from wl_xcon.syncbox import _Deadline

    ours, theirs = socket.socketpair()
    try:
        bounded = _Deadline.after(ours, 0.2)
        theirs.sendall(b"ab")
        assert bounded.recv(1) == b"a"
        assert 0 < bounded.gettimeout() <= 0.2
        began = time.monotonic()
        assert bounded.recv(1) == b"b"
        with pytest.raises(TimeoutError):
            bounded.recv(1)
        assert time.monotonic() - began < 1.0
        bounded.close()
    finally:
        theirs.close()


# ---- the connection: the name looked up and every address within connect_s -------------------------
#
# The whole-build review's I1 and its ruling of 2026-12-03: a try is bounded by `connect_s + reply_s`,
# the name's lookup included, and `connect_s` is one budget across every address the lookup gives.
# `socket.getaddrinfo` and `socket.socket` are faked here, as `http.client` and `socket` reach them,
# so the client under test is the same whether it connects itself or through `http.client`.


def _within(seconds: float, call) -> tuple[object, float]:
    """`call()` on a thread, waited on `seconds`: its result or exception and how long it took. A
    client that outlives the wait fails the test, never hangs the suite."""
    began, ended = time.monotonic(), []

    def ask():
        try:
            ended.append(call())
        except BaseException as error:  # noqa: BLE001 - handed to the test
            ended.append(error)

    asking = threading.Thread(target=ask, daemon=True)
    asking.start()
    asking.join(timeout=seconds)
    took = time.monotonic() - began
    assert ended, f"the call was still waiting after {seconds} s"
    return ended[0], took


def test_a_name_lookup_that_hangs_is_bounded_by_connect_s(monkeypatch, token_file):
    """A resolver that never answers (an mDNS name, its box off) ends each try at `connect_s`, as
    a box that never connects does: unreachable, nothing sent."""
    released = threading.Event()
    looked: list[str] = []

    def hangs(host, *args, **kwargs):
        looked.append(host)
        released.wait(10)
        raise socket.gaierror(socket.EAI_NONAME, "the probe's resolver, released")

    monkeypatch.setattr(socket, "getaddrinfo", hangs)
    sleep = _Sleep()
    box = Http("wl-rig-sync0.local", 8740, token_file, connect_s=0.2, reply_s=0.2, attempts=2,
               gap_s=0.5, sleep=sleep)
    try:
        refused, took = _within(4, lambda: box.open("r-lookup"))
    finally:
        released.set()
    assert isinstance(refused, Refused), refused
    assert took < 2.0, f"two tries of a 0.2 s lookup took {took:.2f} s"
    assert (refused.status, refused.unknown) == (None, False)
    assert "wl-rig-sync0.local" in refused.sentence and "0.2 s" in refused.sentence
    assert "2 tries" in refused.sentence
    assert looked == ["wl-rig-sync0.local"] * 2 and sleep.gaps == [0.5]


class _Dead:
    """A socket whose connection never comes: `connect` waits out its timeout, then times out.
    Each one made, and the timeout it was given, is in `made`."""

    made: list["_Dead"] = []

    def __init__(self, family=socket.AF_INET, kind=socket.SOCK_STREAM, proto=0, *args, **kwargs):
        self.family, self.timeout, self.address = family, None, None
        _Dead.made.append(self)

    def settimeout(self, timeout):
        self.timeout = timeout

    def connect(self, address):
        self.address = address
        time.sleep(self.timeout)
        raise TimeoutError("timed out")

    def setsockopt(self, *args):
        pass

    def close(self):
        pass


#: Four addresses a name might resolve to, an IPv6 and an IPv4 each twice, none answering.
_DEAD = [
    (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fd00::5", 8740, 0, 0)),
    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 8740)),
    (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fd00::6", 8740, 0, 0)),
    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.6", 8740)),
]


def test_connect_s_is_one_budget_across_every_address(monkeypatch, token_file):
    """A name giving four dead addresses, its lookup taking 0.1 s: the try ends at `connect_s` in
    all, never `connect_s` for each. The timeouts the addresses are given add up to what the lookup
    left of `connect_s`, at most."""

    def slow(*args, **kwargs):
        time.sleep(0.1)
        return list(_DEAD)

    monkeypatch.setattr(socket, "getaddrinfo", slow)
    monkeypatch.setattr(_Dead, "made", [])
    monkeypatch.setattr(socket, "socket", _Dead)
    box = Http("wl-rig-sync0.local", 8740, token_file, connect_s=0.25, reply_s=0.25, attempts=1,
               sleep=_Sleep())

    refused, took = _within(4, box.current)

    assert isinstance(refused, Refused), refused
    given = [made.timeout for made in _Dead.made]
    assert given and sum(given) <= 0.25 - 0.1 + 1e-3, f"the addresses were given {given} s"
    assert took < 0.9, f"four dead addresses took {took:.2f} s against a 0.25 s budget"
    assert (refused.status, refused.unknown) == (None, False)
    assert "no connection within 0.25 s" in refused.sentence and "1 try" in refused.sentence


def test_an_address_that_refuses_moves_on_to_the_next(monkeypatch, stub, token_file):
    """Within the budget, a refused address is passed for the next the name gives."""
    closed = _closed_port()
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", closed)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", stub.port)),
    ])
    stub.answers = [(200, _opened())]
    box = Http("wl-rig-sync0.local", 8740, token_file, connect_s=1.0, reply_s=2.0, attempts=1,
               sleep=_Sleep())

    assert box.open("r-next").session_id == "2026-12-03_01"
    assert len(stub.seen) == 1


def test_a_host_no_resolver_can_encode_is_refused_as_unreachable(token_file):
    """The whole-build review's M1: a host label over 63 characters is no name a resolver takes
    (`UnicodeError` from the IDNA codec). It is refused as a box that cannot be reached, never an
    error that escapes the client."""
    host = "x" * 64 + ".local"
    box = Http(host, 8740, token_file, connect_s=0.5, reply_s=0.5, attempts=2, sleep=_Sleep())

    for call in (box.current, lambda: box.open("r-long"), lambda: box.close("2026-12-03_01")):
        refused = _refusal(call)
        assert (refused.status, refused.unknown) == (None, False)
        assert "did not answer" in refused.sentence and "2 tries" in refused.sentence


# ---- the token ------------------------------------------------------------------------------------


def test_the_bearer_token_goes_on_posts_only(stub, token_file):
    stub.answers = [(200, {"session_id": None, "opened_at": None}), (200, _opened()),
                    (200, {"closed": "2026-12-03_01"})]
    box = _box(stub.port, token_file)
    box.current(), box.open("r-1"), box.close("2026-12-03_01")
    get, open_, close = stub.seen
    assert "Authorization" not in get["headers"]
    assert open_["headers"]["Authorization"] == close["headers"]["Authorization"] == f"Bearer {TOKEN}"


def test_the_token_file_is_read_at_every_call(stub, token_file):
    stub.answers = [(200, _opened()), (200, _opened())]
    box = _box(stub.port, token_file)
    box.open("r-1")
    token_file.write_text("a-new-token\n", encoding="utf-8")
    box.open("r-1")
    assert [sent["headers"]["Authorization"] for sent in stub.seen] == [f"Bearer {TOKEN}", "Bearer a-new-token"]


def _missing(path: Path) -> Path:
    path.unlink()
    return path


def _folder(path: Path) -> Path:
    path.unlink()
    path.mkdir()
    return path


def _unreadable(path: Path) -> Path:
    if os.geteuid() == 0:
        pytest.skip("root reads a file whatever its mode")
    path.chmod(0)
    return path


def _empty(path: Path) -> Path:
    path.write_text(" \n\n", encoding="utf-8")
    return path


def _not_utf8(path: Path) -> Path:
    path.write_bytes(b"\xff\xfe" + TOKEN.encode())
    return path


def _two_lines(path: Path) -> Path:
    path.write_text(TOKEN + "\nsecond line\n", encoding="utf-8")
    return path


BAD_FILES = {
    "missing": (_missing, "does not exist"),
    "a folder": (_folder, "folder"),
    "unreadable": (_unreadable, "cannot be read"),
    "empty": (_empty, "empty"),
    "not UTF-8": (_not_utf8, "UTF-8"),
    "two lines": (_two_lines, "one line"),
}


@pytest.mark.parametrize("name", list(BAD_FILES))
@pytest.mark.parametrize("verb", ["open", "close"])
def test_a_bad_token_file_is_refused_before_any_request(stub, token_file, name, verb):
    spoil, said = BAD_FILES[name]
    path = spoil(token_file)
    stub.answers = [(200, _opened())]
    box = _box(stub.port, path)
    refused = _refusal(lambda: box.open("r-1") if verb == "open" else box.close("2026-12-03_01"))
    try:
        assert stub.seen == []
        assert (refused.status, refused.unknown) == (None, False)
        assert str(path) in refused.sentence and said in refused.sentence
        assert "second line" not in refused.sentence
    finally:
        if name == "unreadable":
            path.chmod(0o600)


def test_a_bad_token_file_does_not_stop_a_read(stub, token_file):
    _missing(token_file)
    stub.answers = [(200, {"session_id": None, "opened_at": None})]
    assert _box(stub.port, token_file).current() == Current(None, None)


def test_a_box_that_echoes_the_token_is_not_quoted_with_it(stub, token_file):
    stub.answers = [(401, {"error": f"token {TOKEN} is wrong"})]
    refused = _refusal(lambda: _box(stub.port, token_file).open("r-1"))
    assert TOKEN not in refused.sentence and TOKEN not in repr(refused)
    assert "is wrong" in refused.sentence


def test_the_token_appears_in_no_message(stub, silent, token_file):
    """Every refusal this file makes, its sentence and its `repr`, is free of the token."""
    seen: list[Refused] = []

    def collect(box, call):
        try:
            call(box)
        except Refused as refused:
            seen.append(refused)

    calls = [lambda box: box.open("r-1"), lambda box: box.close("2026-12-03_01"), lambda box: box.current()]
    answers = [(status, {"error": error}) for status, error in FINAL] + [
        (409, {"error": "no session is open"}), (500, {"error": "boom"}), (503, {"error": "busy"}),
        (401, {"error": f"token {TOKEN} is wrong"}), (404, b"<html>no</html>"), (200, b"ok"),
        (200, {"session_id": 7}), (502, b"<html>Bad Gateway</html>"),
    ]
    for answer in answers:
        for call in calls:
            stub.answers = [answer] * 3
            collect(_box(stub.port, token_file), call)
    for port, settings in [(_closed_port(), {}), (silent(hang_up=False).port, {"reply_s": 0.05}),
                           (silent(hang_up=True).port, {})]:
        for call in calls:
            collect(_box(port, token_file, **settings), call)
    for name, (spoil, _) in BAD_FILES.items():
        if name == "unreadable":
            continue
        path = token_file.parent / f"spoiled-{name.replace(' ', '-')}"
        path.write_text(TOKEN + "\n", encoding="utf-8")
        spoil(path)
        for call in calls[:2]:
            collect(_box(stub.port, path), call)
    assert len(seen) > 60
    for refused in seen:
        assert TOKEN not in refused.sentence and TOKEN not in repr(refused) and TOKEN not in str(refused)


# ---- the number -----------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["s1", "2026-12-03_00", "2026-12-03_100", "../x", "", "2026-12-03_1",
                                  "2026-13-03_01", "2026-12-03_01\n", "٢٠٢٦-12-03_01", " 2026-12-03_01",
                                  "2026-12-03_٠١"])
def test_usable_refuses_what_is_not_a_session_number(text):
    why = usable(text)
    assert isinstance(why, str) and why


@pytest.mark.parametrize("text", ["2026-12-03_01", "2026-12-03_99", "2027-01-14_10"])
def test_usable_takes_a_session_number(text):
    assert usable(text) is None
    assert NUMBER.fullmatch(text)


def test_usable_refuses_what_is_not_text():
    assert usable(None) and usable(20261203)


# ---- Absent ---------------------------------------------------------------------------------------


def test_absent_refuses_every_call_saying_no_box_is_named():
    box = Absent()
    assert box.address == "none"
    for call in (lambda: box.open("r-1"), lambda: box.close("2026-12-03_01"), box.current):
        refused = _refusal(call)
        assert "no sync box" in refused.sentence
        assert (refused.status, refused.unknown) == (None, False)


def test_http_names_its_address(token_file):
    assert Http("wl-rig-sync0.local", 8740, token_file).address == "wl-rig-sync0.local:8740"


@pytest.mark.parametrize("setting", ["connect_s", "reply_s", "gap_s"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1.0])
def test_http_refuses_a_bound_that_is_no_number_above_zero(token_file, setting, value):
    """`wlx taskd` builds `Http` from its flags (Task 2): a `nan` passes every `<=` test, and an
    `inf` would wait forever, so neither is a bound."""
    with pytest.raises(ValueError, match="numbers above 0"):
        Http("127.0.0.1", 8740, token_file, **{setting: value})


def test_http_takes_a_gap_of_zero(token_file):
    assert Http("127.0.0.1", 8740, token_file, gap_s=0.0).gap_s == 0.0


# ---- Simulated ------------------------------------------------------------------------------------


def _clock(day=datetime.date(2026, 12, 3), hour=10):
    at = datetime.datetime(day.year, day.month, day.day, hour, 0).timestamp()
    return lambda: at


@pytest.fixture
def root(tmp_path) -> Path:
    folder = tmp_path / "sessions"
    folder.mkdir()
    return folder


def test_simulated_mints_one_above_the_days_highest_folder(root):
    for name in ("2026-12-03_04", "2026-12-03_02", "2026-12-02_09", "2026-12-03_xx", "unassigned"):
        (root / name).mkdir()
    box = Simulated(root, _clock())
    opened = box.open("r-1")
    assert (opened.session_id, opened.closed) == ("2026-12-03_05", None)
    assert datetime.datetime.fromisoformat(opened.opened_at).tzinfo is not None
    assert box.address == "simulated"


def test_simulated_starts_the_day_at_01(root):
    assert Simulated(root, _clock()).open("r-1").session_id == "2026-12-03_01"


def test_simulated_spends_a_number_it_gave_with_no_folder(root):
    box = Simulated(root, _clock())
    assert box.open("r-1").session_id == "2026-12-03_01"
    box.close("2026-12-03_01")
    assert box.open("r-2").session_id == "2026-12-03_02"


def test_simulated_gives_a_resent_open_the_same_number(root):
    box = Simulated(root, _clock())
    first = box.open("r-1")
    assert box.open("r-1") == Opened(first.session_id, first.opened_at, None)
    assert box.current() == Current(first.session_id, first.opened_at)


def test_simulated_open_over_an_open_closes_it_and_says_so(root):
    box = Simulated(root, _clock())
    box.open("r-1")
    opened = box.open("r-2")
    assert (opened.session_id, opened.closed) == ("2026-12-03_02", "2026-12-03_01")
    assert box.current().session_id == "2026-12-03_02"


def test_simulated_closes_only_the_open_session(root):
    box = Simulated(root, _clock())
    assert box.close("2026-12-03_01") == Closed("2026-12-03_01", "none")
    box.open("r-1")
    assert box.close("2026-12-03_07") == Closed("2026-12-03_07", "2026-12-03_01")
    assert box.current().session_id == "2026-12-03_01"
    assert box.close("2026-12-03_01") == Closed("2026-12-03_01", None)
    assert box.current() == Current(None, None)


def test_simulated_refuses_a_malformed_close(root):
    refused = _refusal(lambda: Simulated(root, _clock()).close("../x"))
    assert (refused.status, refused.unknown) == (400, False)


def test_simulated_refuses_the_days_100th(root):
    (root / "2026-12-03_99").mkdir()
    box = Simulated(root, _clock())
    refused = _refusal(lambda: box.open("r-1"))
    assert (refused.status, refused.unknown) == (409, False) and "99" in refused.sentence
    assert box.current() == Current(None, None)


def test_simulated_counts_each_day_apart(root):
    (root / "2026-12-02_07").mkdir()
    now = [datetime.datetime(2026, 12, 2, 23, 0).timestamp()]
    box = Simulated(root, lambda: now[0])
    assert box.open("r-1").session_id == "2026-12-02_08"
    now[0] = datetime.datetime(2026, 12, 3, 1, 0).timestamp()
    assert box.open("r-2").session_id == "2026-12-03_01"


def test_simulated_reads_the_day_from_its_clock(root):
    box = Simulated(root, _clock(datetime.date(2027, 1, 14)))
    assert box.open("r-1").session_id == "2027-01-14_01"


def test_simulated_takes_its_faults_in_order(root):
    faults = ["unreachable", 503, 500, 401, 403, "lost"]
    box = Simulated(root, _clock(), faults=list(faults))
    said = [(r.status, r.unknown) for r in (_refusal(lambda: box.open("r-1")) for _ in faults)]
    assert said == [(None, False), (503, False), (500, True), (401, False), (403, False), (None, True)]
    # "lost" acted: the resend gets the session the lost answer named; nothing before it acted.
    assert box.open("r-1") == Opened("2026-12-03_01", box.current().opened_at, None)
    assert [asked for asked, _ in box.asked] == ["open"] * 7 + ["current"]


def test_simulated_faults_apply_to_every_call(root):
    box = Simulated(root, _clock(), faults=[503, 500, "lost", "lost"])
    assert _refusal(box.current).status == 503
    # A read never acts: a 500 on it is not unknown.
    assert (lambda r: (r.status, r.unknown))(_refusal(box.current)) == (500, False)
    assert _refusal(box.current).unknown is False
    assert _refusal(lambda: box.close("2026-12-03_01")).unknown is True
    assert box.current() == Current(None, None)


def test_simulated_lost_close_acted(root):
    box = Simulated(root, _clock(), faults=[])
    box.open("r-1")
    box.faults.append("lost")
    assert _refusal(lambda: box.close("2026-12-03_01")).unknown is True
    assert box.current() == Current(None, None)


def test_simulated_refuses_an_unknown_fault(root):
    with pytest.raises(ValueError):
        Simulated(root, _clock(), faults=["sideways"])


def test_simulated_records_what_it_was_asked(root):
    box = Simulated(root, _clock())
    box.current(), box.open("r-1"), box.close("2026-12-03_01")
    assert box.asked == [("current", None), ("open", "r-1"), ("close", "2026-12-03_01")]


def test_every_form_has_the_same_face():
    for form in (Http, Simulated, Absent):
        for name in ("open", "close", "current"):
            assert callable(getattr(form, name)), (form, name)
    assert syncbox.Refused("x").sentence == "x"


# ---- the contract tests' gate -----------------------------------------------------------------------

#: A pytest plugin, loaded by `-p`, that makes `wl_sync` unimportable in the run it is given to, as a
#: host without wl-sync installed is.
_NO_WL_SYNC = '''
import sys

class _NoWlSync:
    def find_spec(self, name, path=None, target=None):
        if name == "wl_sync" or name.startswith("wl_sync."):
            raise ImportError(f"No module named {name!r} (hidden for the gate's test)")
        return None

sys.meta_path.insert(0, _NoWlSync())
'''


def _contract_without_wl_sync(tmp_path, required: bool):
    """`tests/test_syncbox_contract.py` run by a pytest of its own, with `wl_sync` hidden, under
    `WLX_REQUIRE_PREPROC=1` or without it: the finished process."""
    import subprocess
    import sys

    (tmp_path / "no_wl_sync.py").write_text(_NO_WL_SYNC, encoding="utf-8")
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("PYTEST_", "WLX_REQUIRE_PREPROC"))}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(tmp_path), env.get("PYTHONPATH")]))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if required:
        env["WLX_REQUIRE_PREPROC"] = "1"
    here = Path(__file__).resolve().parents[1]
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", "-p", "no_wl_sync",
         "tests/test_syncbox_contract.py"],
        cwd=here, env=env, capture_output=True, text=True, timeout=120)


def test_the_contract_tests_fail_without_wl_sync_when_it_is_required(tmp_path):
    """The whole-build review's contract tests may never skip silently: under
    `WLX_REQUIRE_PREPROC=1` (CI's, and every commit's chain) a host that cannot import `wl_sync`
    fails them, saying so, as every required sibling's tests fail."""
    done = _contract_without_wl_sync(tmp_path, required=True)

    assert done.returncode != 0, done.stdout
    assert "WLX_REQUIRE_PREPROC=1 but wl-sync is not importable" in done.stdout, done.stdout
    assert " passed" not in done.stdout and " skipped" not in done.stdout, done.stdout


def test_the_contract_tests_skip_without_wl_sync_saying_how_to_run_them(tmp_path):
    """Without the flag (a host with no wl-sync, run by hand) they skip, and the reason says what
    is missing and how to run them."""
    done = _contract_without_wl_sync(tmp_path, required=False)

    assert done.returncode == 0, done.stdout
    assert " skipped" in done.stdout and " passed" not in done.stdout, done.stdout
    assert "install wl-sync at the commit wl-preproc pins" in done.stdout, done.stdout
    assert "WLX_REQUIRE_PREPROC=1" in done.stdout, done.stdout
