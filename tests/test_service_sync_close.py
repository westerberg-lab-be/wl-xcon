"""**The close tells the sync box** (XC-460; the sync box client's design §3 and §7 item 5, Task 4 of
its plan): the box is told of an end only after the return is recorded and the rig's session has
closed, and failing to tell it never holds up or changes the end. Told from `_end`'s callers
(`Service._route`, `Service.step`) once `_end` or `_close_stranded` has returned, so both stay as
they were (`Service._ended`).

Through the link, as the page sends (`Service.step` over `link.Simulated`), on the simulated box
(`tests/_sync.py`, minting on its own day, 2027-01-14) or, for the resends and the token, the stub of
`tests/test_syncbox.py`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import _sync
from _sessions import typed
from test_service import (
    _Script, _end, _kinds, _made, _folders, _open, _refused, _rows, _runs, _service, _start, _step,
    _strand,
)
from test_syncbox import TOKEN, _opened, _Sleep, _Stub
from wl_xcon import syncbox
from wl_xcon.link import Idle, Telemetry, decode, encode

FIRST, SECOND = _sync.number(1), _sync.number(2)


@pytest.fixture
def stub():
    server = _Stub()
    yield server
    server.shutdown()
    server.server_close()


class _Watching(syncbox.Simulated):
    """The simulated box, noting at each close what the rig had done by then: whether a session was
    still open in the service, and the closed session's last two welfare rows (`seen`)."""

    def __init__(self, root: Path, **over) -> None:
        super().__init__(root, _sync.on_the_day, **over)
        self.service = None
        self.seen: list[tuple[bool, list[str], int]] = []

    def close(self, session_id: str) -> syncbox.Closed:
        service = self.service
        if service is not None:
            self.seen.append((service.session is None, _kinds(_root_of(service, session_id),
                                                              session_id)[-2:],
                              len(_runs(_root_of(service, session_id), session_id))))
        return super().close(session_id)


def _root_of(service, session_id: str) -> Path:
    for root in (service.root, service.demo_root):
        if root is not None and (root / session_id).exists():
            return root
    return service.root


def _watched(service) -> _Watching:
    box = _Watching(service.root)
    box.service = service
    service.sync_box = box
    return box


def _box_rows(root: Path, session_id: str = FIRST) -> list[dict]:
    path = root / session_id / "xcon" / "sync_box.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _closes(box) -> list:
    return [argument for verb, argument in box.asked if verb == "close"]


def _said(frame, kind: str) -> list[str]:
    return [control.said for control in decode(encode(frame)).controls if control.kind == kind]


def _http(port: int, token_file: Path) -> syncbox.Http:
    return syncbox.Http("127.0.0.1", port, token_file, connect_s=1.0, reply_s=2.0, attempts=3,
                        gap_s=0.5, sleep=_Sleep())


def _token(tmp_path) -> Path:
    path = tmp_path / "session-token"
    path.write_text(TOKEN + "\n", encoding="utf-8")
    return path


# --- an end with its return ----------------------------------------------------------------------


def test_an_end_with_its_return_tells_the_box(tmp_path):
    """Item 5: the End records the return and closes the session, and only then is the box told to
    close the session's number; the box holds no session after, and the exchange is the session's
    second `sync_box.jsonl` row. The next open closes nothing, so it warns of no missed close."""
    service = _service(tmp_path)
    box = _watched(service)
    _step(service, _open())

    frame = _step(service, _end())

    assert isinstance(frame, Idle) and service.session is None
    assert _closes(box) == [FIRST]
    assert box.seen == [(True, ["returned", "session ended"], 0)], (
        "told after the return is recorded and the session closed")
    assert box.current().session_id is None
    opened, closed = _box_rows(service.root)
    assert opened["asked"] == "open"
    assert closed["asked"] == "close" and closed["address"] == "simulated"
    assert closed["answer"] == {"closed": FIRST} and "said" not in closed
    assert _said(frame, "warning") == [] and _said(frame, "note") == []

    again = _step(service, _open())

    assert isinstance(again, Telemetry) and again.session_id == SECOND
    assert not any(c.kind == "warning" for c in again.controls), "no missed close"


def test_an_end_awaiting_its_return_tells_the_box_nothing(tmp_path):
    """An End with no return time ends the runs and waits for the animal's return: the session is
    still open in the rig and on the box, so the box is told nothing. The End that records the
    return tells it."""
    service = _service(tmp_path)
    box = _watched(service)
    _step(service, _open())

    frame = _step(service, _end(returned=None))

    assert frame.phase == "awaiting_return" and service.session is not None
    assert _closes(box) == [] and box.current().session_id == FIRST

    _step(service, _end())

    assert _closes(box) == [FIRST] and box.current().session_id is None


@pytest.mark.parametrize("case", ["another session named", "a far return unanswered",
                                  "an answer nobody asked for"])
def test_an_end_that_ends_nothing_tells_the_box_nothing(tmp_path, case):
    """An End `_end` refuses, or one whose far return poses a question, closes nothing, so the box is
    told nothing; once its return is recorded, it is."""
    service = _service(tmp_path)
    box = _watched(service)
    _step(service, _open())
    command = {
        "another session named": _end(session_id="2027-01-13_01"),
        "a far return unanswered": _end(returned=typed(-3 * 3600)),
        "an answer nobody asked for": _end(confirm=True),
    }[case]

    frame = _step(service, command)

    assert isinstance(frame, Telemetry) and _refused(frame)
    assert _closes(box) == [] and box.current().session_id == FIRST

    _step(service, _end())

    assert _closes(box) == [FIRST]


# --- a box that cannot be told -------------------------------------------------------------------


def _ended_with(tmp_path, box_for) -> tuple:
    """A session opened and ended on a box `box_for(service)` gives once it is open: the service,
    its idle frame after the End, and the session's welfare rows without their instants."""
    service = _service(tmp_path)
    _step(service, _open())
    box_for(service)
    frame = _step(service, _end())
    rows = [{key: value for key, value in row.items() if not key.endswith("_at")}
            for row in _rows(service.root, FIRST)]
    return service, frame, rows


@pytest.mark.parametrize("failure, opens, said", [
    ("down", "the simulated sync box was not told", "did not answer the close"),
    ("busy, every attempt", "the sync box at 127.0.0.1:", "HTTP 503, 3 tries"),
    ("the token file missing", "the sync box at 127.0.0.1:", "does not exist"),
    ("its answer lost", "the simulated sync box may not have been told", "may have acted"),
    ("no box named", "no sync box was told", "this rig names no sync box"),
])
def test_a_box_that_cannot_be_told_leaves_the_end_standing(tmp_path, stub, failure, opens, said):
    """Review Focus 3, item 5: a box that cannot be told never holds up or changes the end. The
    record, the `closed` frame and the service are as they are with a working box; the console warns
    that the box was not told, quoting why, and that its next open closes that session."""
    working, working_frame, working_rows = _ended_with(tmp_path / "working", lambda service: None)
    token = _token(tmp_path)

    def failing(service):
        if failure == "down":
            service.sync_box.faults = ["unreachable"]
        elif failure == "its answer lost":
            service.sync_box.faults = ["lost"]
        elif failure == "no box named":
            service.sync_box = syncbox.Absent()
        else:
            service.sync_box = _http(stub.port, token)
            if failure == "busy, every attempt":
                stub.answers = [(503, {"error": "the recording loop did not take the request"})] * 3
            else:
                token.unlink()

    service, frame, rows = _ended_with(tmp_path / "failing", failing)

    assert isinstance(frame, Idle) and service.session is None
    assert rows == working_rows, "the record as with a working box"
    assert _kinds(service.root, FIRST)[-2:] == ["returned", "session ended"]
    assert service.closed is not None and service.closed.phase == "closed"
    assert (service.closed.session_id, service.closed.returned_at) == (
        working.closed.session_id, working.closed.returned_at)
    assert frame.closed == service.closed
    assert _refused(frame) == [] and _said(working_frame, "warning") == []
    (warned,) = _said(frame, "warning")
    assert warned.startswith(opens) and FIRST in warned and said in warned, warned
    assert ("was not told" in warned) == (failure in ("busy, every attempt",
                                                      "the token file missing", "down"))
    assert "next open closes" in warned and "The session's end stands" in warned
    assert TOKEN not in warned
    if failure == "busy, every attempt":
        assert len(stub.seen) == 3
    if failure == "the token file missing":
        assert stub.seen == [], "nothing sent without a token"
    *_, row = _box_rows(service.root)
    assert row["asked"] == "close" and said in row["said"] and "answer" not in row
    every = "".join(p.read_text() for p in (service.root / FIRST).rglob("*") if p.is_file())
    assert TOKEN not in every

    if failure in ("down", "its answer lost"):
        # On the simulated box, the next open: a box that was not told closes the session then,
        # and that open warns of it (`_missed_close`); one that acted before its answer was lost
        # has nothing to close.
        again = _step(service, _open())
        assert isinstance(again, Telemetry) and again.session_id == SECOND
        missed = [c.said for c in again.controls if c.kind == "warning"]
        if failure == "down":
            (warned_again,) = missed
            assert FIRST in warned_again and "missed" in warned_again
        else:
            assert missed == []


def test_a_close_row_that_cannot_be_written_leaves_the_end_standing(tmp_path):
    """The box told, and its row unwritable (here a folder where the file goes): the end stands, the
    box is closed, and a warning says the row was not written."""
    service = _service(tmp_path)
    _step(service, _open())
    rows = service.root / FIRST / "xcon" / "sync_box.jsonl"
    rows.unlink()
    rows.mkdir()

    frame = _step(service, _end())

    assert isinstance(frame, Idle) and service.session is None
    assert _kinds(service.root, FIRST)[-2:] == ["returned", "session ended"]
    assert service.sync_box.current().session_id is None
    (warned,) = _said(frame, "warning")
    assert FIRST in warned and "was not written" in warned and "sync_box.jsonl" in warned


def test_a_close_the_box_answers_through_the_real_client_is_closed(tmp_path, stub):
    """The real client: the box's 200 closes the session, and its row says the box's answer."""
    service = _service(tmp_path)
    service.sync_box = _http(stub.port, _token(tmp_path))
    stub.answers = [(200, _opened(FIRST, closed=None)), (200, {"closed": FIRST})]
    _step(service, _open())

    frame = _step(service, _end())

    assert stub.seen[-1]["path"] == "/session/close"
    assert stub.seen[-1]["body"] == {"session_id": FIRST}
    assert _said(frame, "warning") == [] and _said(frame, "note") == []
    assert _box_rows(service.root)[-1]["answer"] == {"closed": FIRST}


def test_a_box_that_says_the_session_is_not_open_is_noted(tmp_path):
    """The box holds another session (here it was opened behind the rig's back, closing ours): the
    end stands, a note says the box did not hold this one and which it does, and nothing is done to
    the one it holds."""
    service = _service(tmp_path)
    _step(service, _open())
    service.sync_box.open("an-open-from-elsewhere")

    frame = _step(service, _end())

    assert isinstance(frame, Idle) and service.session is None
    assert _kinds(service.root, FIRST)[-2:] == ["returned", "session ended"]
    assert _said(frame, "warning") == []
    (noted,) = _said(frame, "note")
    assert FIRST in noted and SECOND in noted and "was not open" in noted, noted
    assert "The session's end stands" in noted
    assert service.sync_box.current().session_id == SECOND, "nothing done to what is open"
    assert _closes(service.sync_box) == [FIRST]
    assert _box_rows(service.root)[-1]["answer"] == {"open": SECOND}


def test_a_resent_close_told_not_open_says_an_earlier_try_may_have_closed_it(tmp_path, stub):
    """The whole-build review's M4: the real client's first close may have acted (a 500), and its
    resend is told the session is not open. That is what wl-sync's handover calls the expected
    outcome ("Retrying"), so the note says the box had already closed it, an earlier try perhaps,
    and never that the session "was not open"."""
    service = _service(tmp_path)
    service.sync_box = _http(stub.port, _token(tmp_path))
    stub.answers = [(200, _opened(FIRST, closed=None)),
                    (500, {"error": "the recording loop failed the close"}),
                    (409, {"error": "no session is open", "open": None})]
    _step(service, _open())

    frame = _step(service, _end())

    assert _said(frame, "warning") == []
    (noted,) = _said(frame, "note")
    assert FIRST in noted and "had already closed" in noted and "earlier try" in noted, noted
    assert "was not open" not in noted and "The session's end stands" in noted
    assert _box_rows(service.root)[-1]["answer"] == {"open": None, "earlier": True}


def test_the_idle_frame_is_published_before_the_box_is_told(tmp_path):
    """The whole-build review's M3: the end is recorded before the box is told, so the console is
    shown it then, an idle frame published before the close, never held until the box answers
    (which can take up to the box's bounds). After a run's deferred End too."""
    for during_a_run in (False, True):
        root = tmp_path / ("run" if during_a_run else "plain")
        root.mkdir()
        service = (_service(root, link=_Script({3: [_end()]})) if during_a_run
                   else _service(root))
        box = _Shown(service.root)
        box.service = service
        service.sync_box = box
        _step(service, _open())

        _step(service, _start(trials=1000) if during_a_run else _end())

        assert _closes(box) == [FIRST]
        (frame,) = box.shown
        assert isinstance(frame, Idle), f"the console was last shown {type(frame).__name__}"


class _Shown(_Watching):
    """The simulated box, noting at each close the frame the console was last shown (`shown`)."""

    def __init__(self, root: Path, **over) -> None:
        super().__init__(root, **over)
        self.shown: list = []

    def close(self, session_id: str) -> syncbox.Closed:
        self.shown.append(self.service.link.published[-1])
        return super().close(session_id)


def test_a_box_that_holds_no_session_is_noted(tmp_path):
    service = _service(tmp_path)
    _step(service, _open())
    service.sync_box.close(FIRST)

    (noted,) = _said(_step(service, _end()), "note")

    assert FIRST in noted and "no session is open on it" in noted, noted
    assert _box_rows(service.root)[-1]["answer"] == {"open": None}


# --- a stranded session --------------------------------------------------------------------------


def _stranded_on_its_box(tmp_path):
    """A real session opened on the box, then `wlx taskd` stopped (`shutdown`), so it is stranded at
    the next start, and the rig's box, which outlives its service, still holds it."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    first.shutdown()
    service = _made(folders)
    service.sync_box = first.sync_box
    return service


def test_a_stranded_sessions_end_tells_the_box(tmp_path):
    """Its return recorded into its own record (`_close_stranded`, unchanged), then the box told to
    close its number, as an open session's end tells it."""
    service = _stranded_on_its_box(tmp_path)
    assert [s.session_id for s in service.stranded] == [FIRST]
    box = service.sync_box
    assert box.current().session_id == FIRST

    refused = _step(service, _end(session_id=FIRST, returned=None))

    assert _refused(refused) and _closes(box) == [], "no return given, nothing closed"

    frame = _step(service, _end(session_id=FIRST))

    assert isinstance(frame, Idle) and frame.stranded == ()
    assert _kinds(service.root, FIRST)[-1] == "returned"
    assert _closes(box) == [FIRST] and box.current().session_id is None
    assert _box_rows(service.root)[-1]["answer"] == {"closed": FIRST}
    assert _said(frame, "warning") == [] and _said(frame, "note") == []


def test_a_stranded_session_before_the_box_is_noted_or_not_asked(tmp_path):
    """A stranded session the box never held (one opened before the box) is noted as the box answers;
    one whose number no box would give (`syncbox.usable`) is not asked about at all."""
    folders = _folders(tmp_path)
    _strand(folders[2], "2027-01-13_01")
    _strand(folders[2], "s1")
    service = _made(folders)

    noted = _step(service, _end(session_id="2027-01-13_01"))
    (said,) = _said(noted, "note")
    assert "2027-01-13_01" in said and "no session is open on it" in said

    ended = _step(service, _end(session_id="s1"))

    assert ended.stranded == ()
    assert _closes(service.sync_box) == ["2027-01-13_01"]
    assert not (folders[2] / "s1" / "xcon" / "sync_box.jsonl").exists()


def test_a_real_session_stranded_in_the_demo_folder_tells_the_box(tmp_path):
    """One astray in the demo folder (`_in_its_folder`) is a real session: its end tells the box, and
    the exchange is a row of its own record, where it is."""
    from test_demo_service import REAL, _old_root_as_demo_root
    from test_demo_service import _end as _demo_end

    service, old = _old_root_as_demo_root(tmp_path)
    assert service.sync_box.current().session_id == REAL

    frame = _step(service, _demo_end(session_id=REAL))

    assert frame.stranded == () and _closes(service.sync_box) == [REAL]
    assert service.sync_box.current().session_id is None
    assert _box_rows(old, REAL)[-1]["answer"] == {"closed": REAL}
    assert not (service.root / REAL).exists(), "nothing made under --root"


#: A demo's own number, in the box's form: a demo keeps the one it is given, so only its being a
#: demo's keeps it from the box.
LIKE_THE_BOX = _sync.number(7)


def test_a_stranded_demos_end_and_a_demos_end_tell_the_box_nothing(tmp_path):
    """A demo never asks the box (the design §4): neither a demo's end on a rig service, even one
    numbered as the box numbers, nor a stranded demo's in its demo folder."""
    from test_demo_open import DEMO, _demo, _rig_service

    first = _rig_service(tmp_path, sync_box=_sync.Raising())
    opened = _step(first, _demo(session_id=LIKE_THE_BOX))
    assert isinstance(opened, Telemetry) and opened.session_id == LIKE_THE_BOX
    ended = _step(first, _end())

    assert isinstance(ended, Idle) and first.sync_box.asked == []

    crashed = _rig_service(tmp_path / "crashed", sync_box=_sync.Raising())
    _step(crashed, _demo())
    crashed.shutdown()
    from test_demo_service import _made as _rig_made

    service = _rig_made((crashed.subjects, crashed.tasks, crashed.root),
                        demo_root=crashed.demo_root, sync_box=_sync.Raising())
    assert [s.session_id for s in service.stranded_demos] == [DEMO]

    frame = _step(service, _end(session_id=DEMO))

    assert service.stranded_demos == [] and service.sync_box.asked == []
    assert _refused(frame) == []


def test_a_stranded_demo_under_a_rig_services_root_tells_the_box_nothing(tmp_path):
    """A demo stranded under the folder a rig service names as `--root` (a demo service's, named by
    mistake) is marked a demo's (`_demos_marked`): its end tells the box nothing, though its
    number is in the box's form."""
    from test_demo_service import SESSION, _demo_service
    from test_demo_service import _made as _rig_made
    from test_demo_service import _open as _demo_open

    crashed = _demo_service(tmp_path)
    _step(crashed, _demo_open())
    crashed.shutdown()
    service = _rig_made((crashed.subjects, crashed.tasks, crashed.root),
                        sync_box=_sync.Raising())
    assert [(s.session_id, s.demo) for s in service.stranded] == [(SESSION, True)]

    frame = _step(service, _end(session_id=SESSION))

    assert frame.stranded == () and service.sync_box.asked == []
    assert _refused(frame) == []


def test_a_demo_services_end_tells_the_box_nothing(tmp_path):
    from test_demo_service import _demo_service
    from test_demo_service import _end as _demo_end
    from test_demo_service import _open as _demo_open

    service = _demo_service(tmp_path)
    # A demo service refuses a box (`wlx taskd --demo`); one is put in its place, to see it unasked.
    service.sync_box = _sync.Raising()
    _step(service, _demo_open())

    frame = _step(service, _demo_end())

    assert isinstance(frame, Idle) and service.sync_box.asked == []
    assert _said(frame, "warning") == [] and _refused(frame) == []


# --- a run, and shutdown -------------------------------------------------------------------------


def test_an_end_deferred_during_a_run_tells_the_box_after_the_run(tmp_path):
    """An End during a run stops it at a boundary and is finished once the run returns (`step`); the
    box is told then, with the run's end row written and the session closed."""
    link = _Script({3: [_end()]})
    service = _service(tmp_path, link=link)
    box = _watched(service)
    _step(service, _open())

    frame = _step(service, _start(trials=1000))

    assert isinstance(frame, Idle) and service.session is None
    assert _closes(box) == [FIRST]
    assert box.seen == [(True, ["returned", "session ended"], 2)], "after the run's start and end"
    assert box.current().session_id is None


def test_an_end_deferred_during_a_run_awaiting_its_return_tells_the_box_nothing(tmp_path):
    link = _Script({3: [_end(returned=None)]})
    service = _service(tmp_path, link=link)
    _step(service, _open())

    frame = _step(service, _start(trials=1000))

    assert frame.phase == "awaiting_return"
    assert _closes(service.sync_box) == []
    assert service.sync_box.current().session_id == FIRST


def test_shutdown_tells_the_box_nothing(tmp_path):
    """`wlx taskd` stopping with a session open records its return as not recorded and ends it, and
    tells the box nothing: the visit goes on, and the box keeps the session open for the resume."""
    service = _service(tmp_path)
    _step(service, _open())

    service.shutdown()

    assert _closes(service.sync_box) == []
    assert service.sync_box.current().session_id == FIRST
    assert [row["asked"] for row in _box_rows(service.root)] == ["open"]
