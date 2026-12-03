"""**A resume reads the sync box** (XC-460; the sync box client's design §3, Task 5 of its plan): once
every refusal `Service._resume` has is passed, and before `Session.resume` writes, the rig asks the box
which session it holds (`GET /session`). The box naming this session: carry on. The box naming another:
**refused**, saying which, nothing written, End session still offered (*my call*, the design's table).
The box holding none, or not answering: **resumed with a warning** saying the box cannot confirm it (the
PI, 2026-12-03: "Carry on, with a warning"). `_resume` is not welfare-listed.

Through the link, as the page sends (`Service.step` over `link.Simulated`), on the simulated box
(`tests/_sync.py`), which outlives the service that crashed as a rig's box does, or, for the real
client, the stub of `tests/test_syncbox.py`.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

import _sync
from test_service import (
    BY, _Wall, _crashed, _end, _folders, _kinds, _made, _open, _refused, _step, _written,
)
from test_service_sync_close import _closes, _http, _said, _token
from test_syncbox import OPENED_AT, TOKEN, _Stub
from wl_xcon import syncbox
from wl_xcon.link import Idle, ResumeSession, Telemetry

FIRST, SECOND = _sync.number(1), _sync.number(2)


@pytest.fixture
def stub():
    server = _Stub()
    yield server
    server.shutdown()
    server.server_close()


def _resume(session_id: str = FIRST) -> ResumeSession:
    return ResumeSession(by=BY, session_id=session_id)


def _stranded_on_its_box(tmp_path):
    """A real session opened on the box, then `wlx taskd` stopped (`shutdown`), so it is stranded at
    the next start; the rig's box, which outlives its service, still holds it."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    first.shutdown()
    service = _made(folders)
    service.sync_box = first.sync_box
    return service


def _box_rows(root: Path, session_id: str = FIRST) -> list[dict]:
    path = root / session_id / "xcon" / "sync_box.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _reads(box) -> int:
    return sum(1 for verb, _ in box.asked if verb == "current")


def _warnings(frame) -> list[str]:
    return [control.said for control in frame.controls if control.kind == "warning"]


# --- the box confirms --------------------------------------------------------------------------


def test_a_resume_the_box_confirms_carries_on(tmp_path):
    """The box names this session: resumed, as before the box, with no warning; the box is read once,
    and neither opened nor closed, so it still holds the session."""
    service = _stranded_on_its_box(tmp_path)
    box = service.sync_box
    asked = len(box.asked)

    frame = _step(service, _resume())

    assert isinstance(frame, Telemetry) and frame.session_id == FIRST
    assert frame.phase == "between_runs" and service.stranded == []
    assert box.asked[asked:] == [("current", None)], "read once, never opened or closed"
    assert box.current().session_id == FIRST
    assert _warnings(frame) == []
    assert _kinds(service.root, FIRST)[-1] == "session resumed"


def test_a_resume_writes_a_sync_box_row(tmp_path):
    """The exchange is one row of the session's `sync_box.jsonl` (the design §6), after the open's:
    `asked` `current`, the box's address, and its answer, the session it holds and when it opened."""
    service = _stranded_on_its_box(tmp_path)
    opened_at = service.sync_box.current().opened_at

    _step(service, _resume())

    opened, read = _box_rows(service.root)
    assert opened["asked"] == "open"
    assert set(read) == {"at", "asked", "address", "answer"}
    assert (read["asked"], read["address"]) == ("current", "simulated")
    assert read["answer"] == {"session_id": FIRST, "opened_at": opened_at}
    assert read["at"] == service.wall_now()


def test_a_resume_the_real_box_confirms_through_the_client(tmp_path, stub):
    """The real client: one `GET /session`, with no token sent, and the box's answer the row's."""
    service = _stranded_on_its_box(tmp_path)
    service.sync_box = _http(stub.port, _token(tmp_path))
    stub.answers = [(200, {"session_id": FIRST, "opened_at": OPENED_AT})]

    frame = _step(service, _resume())

    assert isinstance(frame, Telemetry) and _warnings(frame) == []
    (seen,) = stub.seen
    assert (seen["method"], seen["path"], seen["body"]) == ("GET", "/session", None)
    assert "Authorization" not in seen["headers"]
    (*_, read) = _box_rows(service.root)
    assert read["address"] == f"127.0.0.1:{stub.port}"
    assert read["answer"] == {"session_id": FIRST, "opened_at": OPENED_AT}


# --- the box holds another session --------------------------------------------------------------


def test_a_resume_the_box_holds_another_session_for_is_refused(tmp_path):
    """The design §3 (*my call*): the box records into another session, so resumed, this visit's box
    records would land in another visit's folder. Refused, naming both, **nothing written**, and the
    session stays stranded and resumable, so End session is still offered; its End records the return,
    and the box, told, says that it holds the other."""
    service = _stranded_on_its_box(tmp_path)
    box = service.sync_box
    box.open("someone else's open")  # the box closes FIRST for SECOND (a missed close, elsewhere)
    assert box.current().session_id == SECOND
    before = _written(service.root, FIRST)

    frame = _step(service, _resume())

    assert isinstance(frame, Idle) and service.session is None
    (why,) = _refused(frame)
    assert frame.refusals[-1].name == "resume_session"
    assert why.startswith(f"the simulated sync box holds session {SECOND}, not {FIRST}"), why
    assert "another visit's folder" in why and "End session" in why
    assert _written(service.root, FIRST) == before, "a refused resume wrote nothing"
    assert [(s.session_id, s.resumable) for s in service.stranded] == [(FIRST, True)]
    assert [(s.session_id, s.resumable) for s in frame.stranded] == [(FIRST, True)]
    assert box.current().session_id == SECOND, "nothing was done to the box's session"
    assert [verb for verb, _ in box.asked].count("open") == 2, "the rig opened nothing"

    ended = _step(service, _end(session_id=FIRST))

    assert isinstance(ended, Idle) and ended.stranded == ()
    assert _kinds(service.root, FIRST)[-1] == "returned"
    assert _closes(box) == [FIRST]
    (noted,) = _said(ended, "note")
    assert SECOND in noted


def test_a_refused_resume_is_resumed_once_the_box_holds_it(tmp_path):
    """A plain refusal, never a mark: once the box no longer names another session, the same session
    resumes (here with the warning of a box that holds none)."""
    service = _stranded_on_its_box(tmp_path)
    box = service.sync_box
    box.open("someone else's open")
    assert _refused(_step(service, _resume()))

    box.close(SECOND)
    frame = _step(service, _resume())

    assert isinstance(frame, Telemetry) and frame.session_id == FIRST
    (warned,) = _warnings(frame)
    assert "it holds no open session" in warned


# --- the box cannot confirm ----------------------------------------------------------------------


@pytest.mark.parametrize("failure, opens, said", [
    ("none open", "the simulated sync box cannot confirm", "holds no open session"),
    ("down", "the simulated sync box cannot confirm", "did not answer"),
    ("its answer lost", "the simulated sync box cannot confirm", "was lost"),
    ("busy, every attempt", "the sync box at 127.0.0.1:", "HTTP 503, 3 tries"),
    ("401", "the sync box at 127.0.0.1:", "HTTP 401"),
    ("no box named", "no sync box can confirm", "this rig names no sync box"),
])
def test_a_resume_the_box_cannot_confirm_carries_on_with_a_warning(tmp_path, stub, failure, opens,
                                                                  said):
    """The PI, 2026-12-03, "Carry on, with a warning": a box that holds no session, cannot be reached
    or is not named does not hold up the resume. Resumed as with a working box -- the same record
    written -- with a warning on its feed saying the box cannot confirm the session, and why; the
    exchange is the session's row, with what was said in place of an answer."""
    working = _stranded_on_its_box(tmp_path / "working")
    _step(working, _resume())
    service = _stranded_on_its_box(tmp_path / "failing")
    token = _token(tmp_path)
    if failure == "none open":
        service.sync_box = _sync.box(service.root)
    elif failure == "down":
        service.sync_box.faults = ["unreachable"]
    elif failure == "its answer lost":
        service.sync_box.faults = ["lost"]
    elif failure == "no box named":
        service.sync_box = syncbox.Absent()
    else:
        service.sync_box = _http(stub.port, token)
        stub.answers = ([(503, {"error": "the recording loop did not take the request"})] * 3
                        if failure == "busy, every attempt"
                        else [(401, {"error": "missing or wrong bearer token"})])

    frame = _step(service, _resume())

    assert isinstance(frame, Telemetry) and frame.session_id == FIRST
    assert frame.phase == "between_runs" and service.stranded == []
    assert _kinds(service.root, FIRST) == _kinds(working.root, FIRST)
    assert _refused(frame) == []
    (warned,) = _warnings(frame)
    assert warned.startswith(opens) and f"confirm session {FIRST}" in warned, warned
    assert said in warned and "The session resumes" in warned, warned
    assert ("could not be asked" in warned) == (failure not in ("none open", "no box named"))
    assert ("unassigned folder" in warned) == (failure == "none open")
    assert TOKEN not in warned
    (*_, read) = _box_rows(service.root)
    assert read["asked"] == "current"
    assert ("answer" in read) == (failure == "none open")
    if failure == "busy, every attempt":
        assert len(stub.seen) == 3 and read["status"] == 503
    every = "".join(p.read_text() for p in (service.root / FIRST).rglob("*") if p.is_file())
    assert TOKEN not in every


def test_a_resume_the_box_holds_none_for_writes_its_answer(tmp_path):
    """A box that answers, holding none, is an answer, not a failure: the row has it, both `null`."""
    service = _stranded_on_its_box(tmp_path)
    service.sync_box = _sync.box(service.root)

    _step(service, _resume())

    (*_, read) = _box_rows(service.root)
    assert set(read) == {"at", "asked", "address", "answer"}
    assert read["answer"] == {"session_id": None, "opened_at": None}


def test_a_resume_the_box_cannot_be_asked_by_writes_what_was_said(tmp_path):
    service = _stranded_on_its_box(tmp_path)
    service.sync_box.faults = ["unreachable"]

    _step(service, _resume())

    (*_, read) = _box_rows(service.root)
    assert set(read) == {"at", "asked", "address", "said", "status"}
    assert "did not answer" in read["said"] and read["status"] is None


def test_a_resume_whose_row_cannot_be_written_stands(tmp_path):
    """Informational: a row that cannot be written (here a folder where the file goes) is a warning,
    and the resume stands."""
    service = _stranded_on_its_box(tmp_path)
    rows = service.root / FIRST / "xcon" / "sync_box.jsonl"
    rows.unlink()
    rows.mkdir()

    frame = _step(service, _resume())

    assert isinstance(frame, Telemetry) and frame.session_id == FIRST and service.stranded == []
    (warned,) = _warnings(frame)
    assert "was not written" in warned and "sync_box.jsonl" in warned


def test_a_session_resumed_in_the_demo_folder_writes_its_row_there(tmp_path):
    """One astray in the demo folder is a real session, resumed in its own folder: the box is read,
    and the exchange is a row of its own record, where it is; nothing is made under `--root`."""
    from test_demo_service import REAL, _old_root_as_demo_root

    service, old = _old_root_as_demo_root(tmp_path)

    frame = _step(service, _resume(REAL))

    assert isinstance(frame, Telemetry) and _warnings(frame) == []
    read = _box_rows(old, REAL)[-1]
    assert read["asked"] == "current" and read["answer"]["session_id"] == REAL
    assert list(service.root.iterdir()) == []


# --- a refused resume never asks the box ---------------------------------------------------------


@pytest.mark.parametrize("refusal", ["a session open", "no such session", "past its limit"])
def test_a_resume_refused_by_the_rig_never_asks_the_box(tmp_path, refusal):
    """The box is read only after every refusal `_resume` has: one refused before never reaches it."""
    folders = _folders(tmp_path)
    _crashed(folders, FIRST, SECOND)
    wall = _Wall()
    service = _made(folders, wall=wall)
    target = FIRST
    if refusal == "a session open":
        _step(service, _resume(SECOND))
    elif refusal == "no such session":
        target = _sync.number(9)
    else:
        wall.at = service.stranded[0].left_at + 28_800 + 1
    box = _sync.Raising()
    service.sync_box = box

    frame = _step(service, _resume(target))

    assert _refused(frame) and box.asked == []


def test_a_demo_is_refused_its_resume_without_asking_the_box(tmp_path):
    """A demo is never resumed (demo mode §8): refused, even one not yet marked so, whose record says
    `demo` (`Restoration.demo`), before the box is asked (the design §4)."""
    from test_demo_service import SESSION, _demo_service
    from test_demo_service import _made as _demo_made
    from test_demo_service import _open as _demo_open

    first = _demo_service(tmp_path)
    _step(first, _demo_open())
    first.shutdown()
    service = _demo_made((first.subjects, first.tasks, first.root), demo_service=True)
    service.stranded[0] = dataclasses.replace(service.stranded[0], resumable=True, why="",
                                              demo=False)
    box = _sync.Raising()
    service.sync_box = box

    frame = _step(service, _resume(SESSION))

    assert _refused(frame) and box.asked == [] and service.session is None
