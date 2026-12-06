"""`wl_xcon.syncbox.Http` against wl-sync's own endpoint (XC-460's design §1 and §8).

wl-sync's `wl_sync.endpoint.serve` runs in process on 127.0.0.1, its `SessionRequest`s answered by a
thread that does what its run loop's `carry_out` does with them (`wl_sync/cli.py`): its own
`open_session` and `close_session`, a refusal or failure set on the request's future. So every answer
here is wl-sync's, from its own code, at the commit wl-preproc pins (ADR-0004's inventory), which
CI installs. Only the recording around it is not run.

Gated as `tests/test_c3_path.py` is: a missing `wl_sync` skips this module locally and fails it under
`WLX_REQUIRE_PREPROC=1`, which CI sets.
"""

from __future__ import annotations

import datetime
import os
import queue
import threading

import pytest

from wl_xcon.syncbox import NUMBER, Closed, Current, Http, Refused, usable

_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
try:
    from wl_sync import endpoint as their_endpoint
    from wl_sync.session import SessionId
    from wl_sync.sessions import close_session, open_session
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(
            f"WLX_REQUIRE_PREPROC=1 but wl-sync is not importable ({exc}). The sync box client's "
            f"only check against the box's own answers is this module; skipping it would report "
            f"a client no box ever answered"
        ) from exc
    their_endpoint = None

#: Never a silent skip (the whole-build review): it says what is missing and how to run the module,
#: and `WLX_REQUIRE_PREPROC=1` turns it into a failure (above; `tests/test_syncbox.py` holds both).
pytestmark = pytest.mark.skipif(
    their_endpoint is None,
    reason="wl-sync is not importable here, so the client is not checked against the box's own "
    "answers: install wl-sync at the commit wl-preproc pins, and set WLX_REQUIRE_PREPROC=1 to fail "
    "rather than skip",
)

TOKEN = "contract-token-5d1e"
DAY = datetime.date(2026, 12, 3)


class _Box:
    """wl-sync's endpoint with a run loop that only opens and closes."""

    def __init__(self, root, token):
        self.root, self.requests = root, queue.SimpleQueue()
        self.server = their_endpoint.serve(root, self.requests, token, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.running = True
        self.loop = threading.Thread(target=self._loop, daemon=True)
        self.loop.start()

    def _loop(self):
        while self.running:
            try:
                request = self.requests.get(timeout=0.05)
            except queue.Empty:
                continue
            if not request.reply.set_running_or_notify_cancel():
                continue
            try:
                if request.kind == "open":
                    now = datetime.datetime.now(datetime.timezone.utc)
                    result = open_session(self.root, request.argument, now, DAY)
                else:
                    result = SessionId.parse(request.argument)
                    close_session(self.root, result)
            except Exception as error:  # noqa: BLE001 - handed to the caller, as carry_out does
                request.reply.set_exception(error)
            else:
                request.reply.set_result(result)

    def close(self):
        self.running = False
        self.server.shutdown()
        self.server.server_close()
        self.loop.join(timeout=5)


@pytest.fixture
def box(tmp_path):
    (tmp_path / "box").mkdir()
    made = _Box(tmp_path / "box", TOKEN)
    yield made
    made.close()


def _client(box, tmp_path, token=TOKEN) -> Http:
    path = tmp_path / "token"
    path.write_text(token + "\n", encoding="utf-8")
    return Http("127.0.0.1", box.port, path, connect_s=2.0, reply_s=10.0, attempts=1)


def test_open_resend_close_through_wl_syncs_endpoint(box, tmp_path):
    client = _client(box, tmp_path)
    assert client.current() == Current(None, None)
    opened = client.open("rig-request-1")
    assert (opened.session_id, opened.closed) == ("2026-12-03_01", None)
    assert usable(opened.session_id) is None
    assert (box.root / opened.session_id).is_dir()
    assert client.current() == Current(opened.session_id, opened.opened_at)
    # A resent open is the same session, unchanged.
    assert client.open("rig-request-1") == opened
    assert client.close(opened.session_id) == Closed(opened.session_id, None)
    assert client.current() == Current(None, None)


def test_a_wrong_close_and_a_missed_close(box, tmp_path):
    client = _client(box, tmp_path)
    assert client.close("2026-12-03_05") == Closed("2026-12-03_05", "none")
    first = client.open("rig-request-1")
    assert client.close("2026-12-03_05") == Closed("2026-12-03_05", first.session_id)
    assert client.current().session_id == first.session_id
    # An open over an open: the box closes the first and says so.
    second = client.open("rig-request-2")
    assert (second.session_id, second.closed) == ("2026-12-03_02", first.session_id)
    assert client.current().session_id == second.session_id


def test_a_wrong_token_is_401(box, tmp_path):
    refused = _refused(lambda: _client(box, tmp_path, token="not-the-token").open("rig-request-1"))
    assert (refused.status, refused.unknown) == (401, False)
    assert "missing or wrong bearer token" in refused.sentence
    assert "not-the-token" not in refused.sentence


def test_a_box_with_no_token_is_403(tmp_path):
    (tmp_path / "box").mkdir()
    tokenless = _Box(tmp_path / "box", None)
    try:
        client = _client(tokenless, tmp_path)
        refused = _refused(lambda: client.open("rig-request-1"))
        assert (refused.status, refused.unknown) == (403, False)
        assert "no token configured" in refused.sentence
        assert client.current() == Current(None, None)
    finally:
        tokenless.close()


def test_a_malformed_close_is_wl_syncs_400(box, tmp_path):
    refused = _refused(lambda: _client(box, tmp_path).close("../x"))
    assert (refused.status, refused.unknown) == (400, False) and "malformed session id" in refused.sentence


def _refused(call) -> Refused:
    with pytest.raises(Refused) as caught:
        call()
    return caught.value


#: Strings `NUMBER` takes that `SessionId.parse` refuses: `\d` is any Unicode digit and the date may
#: be no real day. `usable` refuses both, and `_00`, which parse takes and the box never mints.
_WIDER = {"٢٠٢٦-12-03_01", "2026-12-03_٠١", "2026-13-03_01", "2026-02-30_01"}
TABLE = ["2026-12-03_01", "2026-12-03_99", "2027-01-14_10", "2026-12-03_00", "2026-12-03_100",
         "2026-12-03_1", "s1", "../x", "", "2026-12-03_01\n", " 2026-12-03_01", "2026-12-03-01",
         "2026_12_03_01", *sorted(_WIDER)]


@pytest.mark.parametrize("text", TABLE)
def test_number_agrees_with_wl_syncs_parse(text):
    try:
        parsed = SessionId.parse(text)
    except ValueError:
        parsed = None
    if text in _WIDER:
        assert NUMBER.fullmatch(text) and parsed is None and usable(text)
    else:
        assert (NUMBER.fullmatch(text) is not None) == (parsed is not None)
    assert (usable(text) is None) == (parsed is not None and parsed.index >= 1)
    if parsed is not None and parsed.index >= 1:
        assert str(parsed) == text
