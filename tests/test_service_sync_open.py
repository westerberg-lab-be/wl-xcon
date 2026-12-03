"""**The open takes its number from the sync box** (XC-460; the sync box client's design §3 and §7,
Task 3 of its plan): the one welfare-listed change of the build, `Service._open`, approved by the PI
on 2026-12-03 with the design's five welfare items ("Approve design and items", in the UI). Items 1 to
4 are this file's:

1. A real open asks the box for its number only after all of `_open`'s refusals and the departure's
   decision (a far departure asked and answered), and before the departure is marked, the first
   thing written.
2. If the box gives no number, the open is refused and nothing is written.
3. If marking the departure is refused after the box gave a number, the open is refused as today
   and the box is told to close the unused number.
4. A typed number is refused on every real open; a far departure's question stays bound to the
   animal, deployment and setup it was asked for, no longer also to a typed number.

Through the link, as the page sends (`Service.step` over `link.Simulated`), on the simulated box
(`tests/_sync.py`, minting on its own day, 2027-01-14) or, for the token and the resends, the stub
of `tests/test_syncbox.py`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import _sync
from _sessions import typed
from test_service import (
    TEN_MINUTES, _end, _folders, _kinds, _made, _open, _refused, _rows, _service, _step, _strand,
)
from test_syncbox import TOKEN, _opened, _Sleep, _Stub
from wl_xcon import syncbox
from wl_xcon.link import Idle, OpenSession, Telemetry, decode, encode

FIRST, SECOND = _sync.number(1), _sync.number(2)
#: The open's refusal when the box gives no number: its start, and what it says of the record.
NOT_OPENED = "Not opened: "
NOTHING = "Nothing was recorded"


@pytest.fixture
def stub():
    server = _Stub()
    yield server
    server.shutdown()
    server.server_close()


def _box_rows(root: Path, session_id: str = FIRST) -> list[dict]:
    path = root / session_id / "xcon" / "sync_box.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _opens(box) -> list:
    return [argument for verb, argument in box.asked if verb == "open"]


def _http(port: int, token_file: Path) -> syncbox.Http:
    return syncbox.Http("127.0.0.1", port, token_file, connect_s=1.0, reply_s=2.0, attempts=3,
                        gap_s=0.5, sleep=_Sleep())


def _token(tmp_path) -> Path:
    path = tmp_path / "session-token"
    path.write_text(TOKEN + "\n", encoding="utf-8")
    return path


# --- the number, from the box ------------------------------------------------------------------


def test_an_open_takes_the_box_number_and_its_folder(tmp_path):
    """The open sends no number; the box's is the session's, its folder, its header, and its
    record's; one `sync_box.jsonl` row after the departure says the exchange."""
    service = _service(tmp_path)

    frame = _step(service, _open())

    assert isinstance(frame, Telemetry) and frame.session_id == FIRST
    assert service.session.spec.session_id == FIRST
    assert (service.root / FIRST / "xcon" / "welfare_notes.jsonl").is_file()
    assert sorted(path.name for path in service.root.iterdir()) == [FIRST]
    assert json.loads((service.root / FIRST / "xcon" / "config.json").read_text())[
        "session_id"] == FIRST
    assert _kinds(service.root, FIRST)[0] == "departure"
    (request,) = _opens(service.sync_box)
    (row,) = _box_rows(service.root)
    assert row["asked"] == "open" and row["address"] == "simulated"
    assert row["request_id"] == request
    assert row["answer"]["session_id"] == FIRST and row["answer"]["closed"] is None
    assert "pending" not in json.dumps(_rows(service.root, FIRST))

    _step(service, _end())
    again = _step(service, _open())

    assert again.session_id == SECOND, "the next open's number is the box's next"
    assert len(set(_opens(service.sync_box))) == 2, "each open its own request"


@pytest.mark.parametrize("case", [
    "a session open", "an animal stranded", "a far departure unanswered", "warnings not accepted",
    "an animal that is not there", "a demo for another animal", "an answer nobody asked for",
    "a typed number",
])
def test_a_refused_open_sends_nothing_to_the_box(tmp_path, case):
    """Review Focus 1, item 1: every refusal `_open` has comes before the box is asked, so a refused
    open never reaches it, and the box never closes a session the rig holds."""
    folders = _folders(tmp_path, animals=("B", "REFERENCE"))
    if case == "an animal stranded":
        _strand(folders[2])
    service = _made(folders)
    if case == "a session open":
        _step(service, _open())
        service.sync_box.asked.clear()
    command = {
        "a session open": _open(),
        "an animal stranded": _open(),
        "a far departure unanswered": _open(departure=typed(3 * 3600)),
        "warnings not accepted": _open(accepted=()),
        "an animal that is not there": _open(animal="NOBODY"),
        "a demo for another animal": _open(animal="B", demo=True),
        "an answer nobody asked for": _open(answer="confirm"),
        "a typed number": _open(session_id=FIRST),
    }[case]

    frame = _step(service, command)

    assert service.sync_box.asked == []
    assert _refused(frame), "refused, saying why"
    if case != "a session open":
        assert isinstance(frame, Idle) and service.session is None
        assert not (folders[2] / FIRST).exists()


def test_a_typed_number_is_refused_and_nothing_written(tmp_path):
    """Item 4: the session number comes only from the box. A typed one is refused, whatever it is,
    and nothing is marked or written."""
    service = _service(tmp_path)

    for typed_number in (FIRST, "s1", "2027-01-14_00"):
        frame = _step(service, _open(session_id=typed_number))
        assert isinstance(frame, Idle) and service.session is None
        assert _refused(frame)[-1] == (
            "the session number comes from the sync box; this open named one, so nothing was "
            "recorded")

    assert list(service.root.iterdir()) == []
    assert service.sync_box.asked == []


def _faulted(service, faults: list) -> None:
    service.sync_box = _sync.box(service.root, faults=faults)


@pytest.mark.parametrize("fault, said", [
    ("unreachable", "did not answer the open"),
    (503, "was busy and changed nothing"),
    (500, "whether it acted is unknown"),
    (401, "missing or wrong bearer token"),
    (403, "this box has no token configured"),
    ("the 99th", "already has 99 sessions"),
    ("no box", "this rig names no sync box"),
])
def test_each_box_failure_refuses_with_its_sentence_and_writes_nothing(tmp_path, fault, said):
    """Item 2: the box gives no number, so the open is refused with the box's own sentence, and
    nothing is written: no folder, no session, and the far departure's question as it was, so the
    same answer is sent again once the box answers."""
    service = _service(tmp_path)
    if fault == "the 99th":
        (service.root / _sync.number(99)).mkdir()
        service.sync_box = _sync.box(service.root)
    elif fault == "no box":
        service.sync_box = syncbox.Absent()
    else:
        _faulted(service, [fault])
    far = typed(3 * 3600)
    asked = _step(service, _open(departure=far)).question

    frame = _step(service, _open(departure=far, answer="confirm"))

    assert isinstance(frame, Idle) and service.session is None
    why = _refused(frame)[-1]
    assert why.startswith(NOT_OPENED) and said in why and NOTHING in why, why
    assert "The session number comes only from the sync box" in why
    assert frame.question == asked, "the departure's question untouched"
    expected = [_sync.number(99)] if fault == "the 99th" else []
    assert sorted(path.name for path in service.root.iterdir()) == expected

    if fault not in ("the 99th", "no box"):
        opened = _step(service, _open(departure=far, answer="confirm"))
        assert isinstance(opened, Telemetry) and opened.session_id == FIRST, "opens once it answers"


def test_each_box_failure_through_the_real_client_refuses_saying_so(tmp_path, stub):
    """The real client: three 503s (`--sync-attempts`), then a token file that is not there, which
    refuses before anything is sent, naming the file."""
    service = _service(tmp_path)
    token = _token(tmp_path)
    service.sync_box = _http(stub.port, token)
    stub.answers = [(503, {"error": "the recording loop did not take the request in 5 s"})] * 3

    busy = _refused(_step(service, _open()))[-1]

    assert busy.startswith(NOT_OPENED) and "HTTP 503, 3 tries" in busy and NOTHING in busy
    assert len(stub.seen) == 3 and service.session is None

    token.unlink()
    missing = _refused(_step(service, _open()))[-1]

    assert missing.startswith(NOT_OPENED) and str(token) in missing and "does not exist" in missing
    assert len(stub.seen) == 3, "nothing sent without a token"
    assert list(service.root.iterdir()) == []


def test_an_open_whose_answer_was_lost_gets_the_same_number_next_time(tmp_path):
    """Review Focus 2: the box opened, the rig never heard. The next open resends the same request,
    so the box gives that session back and closes nothing (the plan's call 2)."""
    service = _service(tmp_path)
    _faulted(service, ["lost"])

    lost = _step(service, _open())

    assert isinstance(lost, Idle) and NOTHING in _refused(lost)[-1]
    assert "the next open asks for it again" in _refused(lost)[-1]
    assert list(service.root.iterdir()) == []

    opened = _step(service, _open())

    assert isinstance(opened, Telemetry) and opened.session_id == FIRST
    first, second = _opens(service.sync_box)
    assert first == second, "the same request_id"
    assert not any(c.kind == "warning" for c in opened.controls), "nothing closed"
    assert _box_rows(service.root)[0]["answer"]["closed"] is None


@pytest.mark.parametrize("refusal", ["unreachable", 503, 401, 403])
def test_a_refusal_keeps_the_request_until_an_open_succeeds(tmp_path, refusal):
    """The ruling of 2026-12-03 on the whole-build review's I2: a refusal says nothing of an earlier
    request's outcome, so the request is kept until an open succeeds. After a lost open, a refusal
    that never reached the box, and then an open the box answers, every open sends the first's
    request; the box gives back the session it opened and closes nothing."""
    service = _service(tmp_path)
    _faulted(service, ["lost", refusal])

    _step(service, _open())
    _step(service, _open())
    opened = _step(service, _open())

    assert isinstance(opened, Telemetry) and opened.session_id == FIRST
    first, second, third = _opens(service.sync_box)
    assert first == second == third, "one request until an open succeeds"
    assert not any(c.kind == "warning" for c in opened.controls), "no close was missed"
    assert _box_rows(service.root)[0]["answer"]["closed"] is None
    assert sorted(path.name for path in service.root.iterdir()) == [FIRST]


def test_a_refusal_alone_keeps_the_request_and_a_success_forgets_it(tmp_path):
    """A refused open (401) keeps its request, so the next open resends it, harmless: the box
    opened nothing under it. Once an open succeeds, the next asks afresh."""
    service = _service(tmp_path)
    _faulted(service, [401])

    _step(service, _open())
    _step(service, _open())

    first, second = _opens(service.sync_box)
    assert first == second
    assert service._sync_request is None, "forgotten once the open succeeded"


def test_a_token_file_that_fails_keeps_a_lost_opens_request(tmp_path, stub):
    """The reviewer's reproduction of I2 on the real client: an open whose outcome is unknown (a 500
    at every try), then one refused before anything is sent (the token file missing), then an open
    the box answers. One box session results: the third open
    sends the first's request, and no close is said to be missed."""
    service = _service(tmp_path)
    token = _token(tmp_path)
    service.sync_box = _http(stub.port, token)
    stub.answers = [(500, {"error": "the recording loop failed the open"})] * 3

    lost = _refused(_step(service, _open()))[-1]
    assert "the next open asks for it again" in lost
    token.unlink()
    _step(service, _open())
    _token(tmp_path)
    stub.answers = [(200, _opened(FIRST))]
    opened = _step(service, _open())

    assert isinstance(opened, Telemetry) and opened.session_id == FIRST
    sent = [seen["body"]["request_id"] for seen in stub.seen]
    assert len(sent) == 4 and len(set(sent)) == 1, "the lost open's request, resent"
    assert not any(c.kind == "warning" for c in opened.controls)


def test_an_opens_row_that_cannot_be_written_is_a_warning_and_the_session_stands(tmp_path):
    """XC-592, the PI's approval of 2026-12-03 ("Approve the fix"): the open's `sync_box.jsonl` row
    is informational, so a write that fails (here a full disk) is a warning on the session's feed,
    as at a close or a resume, never a fault that strands the session just opened. The departure
    is marked as before."""
    service = _service(tmp_path)

    def full(directory, row):
        raise OSError(28, "No space left on device")

    service._sync_row = full

    frame = _step(service, _open())

    assert isinstance(frame, Telemetry) and frame.session_id == FIRST
    assert service.session is not None and service.stranded == []
    assert _kinds(service.root, FIRST) == ["departure", "session opened"]
    (warned,) = [c.said for c in frame.controls if c.kind == "warning"]
    assert FIRST in warned and "was not written" in warned and "sync_box.jsonl" in warned, warned
    assert "No space left on device" in warned and "The session is open" in warned, warned


def test_a_far_departure_asked_then_answered_asks_the_box_once(tmp_path):
    """Item 1: the far departure's question is asked before the box; its answer opens, asking the
    box once."""
    service = _service(tmp_path)
    far = typed(3 * 3600)

    asked = _step(service, _open(departure=far))

    assert asked.question is not None and asked.question.session_id == ""
    assert service.sync_box.asked == []

    opened = _step(service, _open(departure=far, answer="confirm"))

    assert opened.phase == "between_runs" and opened.session_id == FIRST
    assert len(service.sync_box.asked) == 1
    assert _kinds(service.root, FIRST) == ["departure", "departure confirmed", "session opened"]


def test_a_number_already_used_is_refused_and_released(tmp_path):
    """A number this rig has used, under `--root` or `--demo-root`, is refused, nothing written, and
    the box told to close it; the next open's number is the box's next."""
    folders = _folders(tmp_path)
    demos = tmp_path / "demos"
    demos.mkdir()
    (demos / FIRST).mkdir()
    service = _made(folders)
    service.demo_root = demos

    frame = _step(service, _open())

    assert isinstance(frame, Idle) and service.session is None
    why = _refused(frame)[-1]
    assert why.startswith(NOT_OPENED) and FIRST in why and "already used" in why
    assert str(demos) in why and NOTHING in why
    assert service.sync_box.asked[-1] == ("close", FIRST)
    assert service.sync_box.current().session_id is None, "released"
    assert list(service.root.iterdir()) == []

    assert _step(service, _open()).session_id == SECOND


def test_a_number_used_under_the_root_is_refused_and_released(tmp_path):
    service = _service(tmp_path)
    (service.root / FIRST).mkdir()
    service.sync_box = _sync.Gives(FIRST)

    why = _refused(_step(service, _open()))[-1]

    assert "already used" in why and str(service.root) in why
    assert service.sync_box.asked[-1] == ("close", FIRST)
    assert sorted(path.name for path in service.root.iterdir()) == [FIRST]


@pytest.mark.parametrize("given", ["s1", "2027-01-14_00", "../x", "2027-02-30_01", "２０２７-01-14_01"])
def test_a_malformed_number_is_refused(tmp_path, given):
    """The number's form is checked by the service, whatever the box (`syncbox.usable` and the
    folder rule): a malformed one is refused and nothing written."""
    service = _service(tmp_path)
    service.sync_box = _sync.Gives(given)

    frame = _step(service, _open())

    assert isinstance(frame, Idle) and service.session is None
    why = _refused(frame)[-1]
    assert why.startswith(NOT_OPENED) and "no usable session number" in why and NOTHING in why
    assert list(service.root.iterdir()) == []
    assert not (tmp_path / "x").exists()


def test_a_missed_close_is_warned_of_at_the_next_open(tmp_path):
    """The box says it closed another session (`closed`): the session opens, and a warning on its
    feed names the session the box closed and says its close was missed."""
    service = _service(tmp_path)
    service.sync_box.open("a-request-from-before-a-restart")

    frame = _step(service, _open())

    assert isinstance(frame, Telemetry) and frame.session_id == SECOND
    frame = decode(encode(frame))
    (warned,) = [c.said for c in frame.controls if c.kind == "warning"]
    assert FIRST in warned and "missed" in warned
    assert _box_rows(service.root, SECOND)[0]["answer"]["closed"] == FIRST


def test_a_departure_refused_after_the_number_releases_it(tmp_path):
    """Item 3: the box gave a number and the departure is then refused (past the animal's ceiling):
    refused as today, nothing written, and the box told to close the unused number."""
    service = _service(tmp_path, bounds=TEN_MINUTES)

    frame = _step(service, _open(departure=typed(900)))

    assert isinstance(frame, Idle) and frame.question is None
    assert any("at or outside the limit" in why for why in _refused(frame))
    assert [verb for verb, _ in service.sync_box.asked] == ["open", "close"]
    assert service.sync_box.asked[1] == ("close", FIRST)
    assert service.sync_box.current().session_id is None
    assert list(service.root.iterdir()) == []


def test_a_release_the_box_refuses_is_said(tmp_path):
    """The box cannot be told to close the unused number: the open is still refused as today, and a
    second line says the box was not told, and that its next open closes it."""
    service = _service(tmp_path, bounds=TEN_MINUTES)
    service.sync_box.faults = []

    def close(session_id):
        service.sync_box.asked.append(("close", session_id))
        raise syncbox.Refused("the simulated sync box did not answer the close (a test)")

    service.sync_box.close = close

    refusals = _refused(_step(service, _open(departure=typed(900))))

    assert any("at or outside the limit" in why for why in refusals)
    assert any(FIRST in why and "was not told to close" in why for why in refusals)


def test_a_demo_on_a_rig_service_never_asks_the_box(tmp_path):
    """Design §4: a demo keeps its own number and never asks the box, on a rig's demo folder."""
    from test_demo_open import DEMO, _demo, _rig_service

    service = _rig_service(tmp_path, sync_box=_sync.Raising())

    frame = _step(service, _demo())

    assert isinstance(frame, Telemetry) and frame.session_id == DEMO
    assert service.sync_box.asked == []


def test_no_sync_box_row_holds_the_token(tmp_path, stub):
    """Review Focus 4: the token is in no row and no refusal, the box's answer quoting it struck
    out."""
    service = _service(tmp_path)
    service.sync_box = _http(stub.port, _token(tmp_path))
    stub.answers = [(401, {"error": f"wrong bearer token {TOKEN}"}),
                    (200, _opened(FIRST, closed=None))]

    refused = _step(service, _open())
    opened = _step(service, _open())

    assert TOKEN not in json.dumps([r.why for r in refused.refusals])
    assert isinstance(opened, Telemetry) and opened.session_id == FIRST
    every = "".join(path.read_text() for path in (service.root / FIRST).rglob("*") if path.is_file())
    assert TOKEN not in every
    (row,) = _box_rows(service.root)
    assert row["address"] == f"127.0.0.1:{stub.port}"


def test_the_open_sent_by_a_page_carries_no_number(tmp_path):
    """The wire takes a real open with an empty `session_id` (`link._command_from`)."""
    from wl_xcon.link import _decode_command, _encode_command

    sent = _open()
    assert isinstance(sent, OpenSession) and sent.session_id == ""
    assert _decode_command(_encode_command(sent)) == sent
