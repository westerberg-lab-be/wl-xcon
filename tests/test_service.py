"""`wlx taskd` -- the rig service (P4d-2b spec §6): one animal's session at a time, any
number a day, opened, run and ended by a console's commands, and nothing opened while an
animal is stranded. The unit tests drive `Service.step` over an in-process link with an
injected wall; the end-to-end tests at the bottom drive a real service over ZeroMQ."""

from __future__ import annotations

import dataclasses
import gc
import inspect
import json
import os
import shutil
import threading
import time
import weakref
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

import _sync
from _calibrations import BACKGROUND, LINEAR, OBSERVER, PRIMARIES, SPECTRA, measured, promptly
from _frames import view
from _ports import endpoints as free_endpoints
from _rig import PATH as RIG_FILE
from _rig import RIG, naming
from _sessions import (
    OPEN_ACCEPTED, WALL, cue_task, fixture_text, malformed_task, planned_task, typed,
)
from _zmq_release import _every_zmq_context_released  # noqa: F401
from wl_xcon import preflight, resume, stranded, syncbox, warnlist
from wl_xcon.actor import Box
from wl_xcon.cli import _load_allocation, _load_rig, main
from wl_xcon.bounds import Exceeded
from wl_xcon.findings import SESSION_KINDS
from wl_xcon.link import (
    NOTE_LIMIT,
    REFUSAL_HISTORY,
    SCHEMA,
    CheckRun,
    Drawn,
    EndSession,
    Idle,
    ManualReward,
    OpenSession,
    Pause,
    Refused,
    Resume,
    ResumeSession,
    SetParameter,
    Simulated,
    StartRun,
    Stop,
    Stranded,
    Telemetry,
    ZmqCommands,
    ZmqConsole,
    ZmqLink,
)
from wl_xcon.photometry import ID_LIMIT, RECORD_FIELDS, SRGB
from wl_xcon.record import welfare_note
from wl_xcon.scheduler import EVERY_TRIAL, Block, Condition
from wl_xcon.service import Service, _fresh_seed
from wl_xcon.taskd import Session
from wl_xcon.warnlist import Entry
from wl_xcon.web import fragments
from wl_xcon.welfare import Deployment, Welfare

#: wl-preproc's decoder and trial assembler, for the path through two crashes (XC-026):
#: `tests/test_taskd.py`'s guard. A missing checkout skips that test locally and fails
#: this module under `WLX_REQUIRE_PREPROC=1`, which CI sets.
_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
try:
    from wl_xsavefile.contracts import events as their_events
    from wl_xsavefile.events.assemble import assemble as their_assemble
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(
            f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc}). A resumed "
            f"session's stream read by wl-preproc's own code is the only check that one "
            f"recording repeats no number; skipping it would report numbers nobody read"
        ) from exc
    their_events = their_assemble = None

_contract = pytest.mark.skipif(
    their_assemble is None,
    reason="wl-preproc checkout not beside this repo; the path through its assembler cannot run",
)

ALLOCATION = "tasks/allocation.py"
EIGHT_HOURS = Path("tasks/eight_hour_bounds.py")
TEN_MINUTES = Path("tasks/reference_bounds.py")
TASK = "fixation_detection.py"
BY = Box("jake")
#: `BY` as the record writes it: `actor.to_map`'s map (b2b spec §6).
BY_MAP = {"kind": "box", "name": "jake"}


class _Wall:
    """The service's wall, moved by a test: `WALL` until then."""

    def __init__(self) -> None:
        self.at = WALL

    def __call__(self) -> float:
        return self.at


def _folders(tmp_path, bounds: Path = EIGHT_HOURS, animals=("testmonk",)):
    """`--subjects`, `--tasks` and `--root` for a service: each animal a folder with its
    bounds (the reference file, renamed for it), `testmonk` with its settings too, and
    one task. **Copies, never imports**: a file `--subjects` or `--tasks` points at must
    load by path under the installed `wlx`, as `tests/_rig.py`'s docstring says."""
    subjects, tasks, root = tmp_path / "subjects", tmp_path / "tasks", tmp_path / "sessions"
    for animal in animals:
        (subjects / animal).mkdir(parents=True)
        (subjects / animal / "bounds.py").write_text(
            bounds.read_text().replace('subject="testmonk"', f'subject="{animal}"')
        )
    if "testmonk" in animals:
        shutil.copy("tasks/reference_subject.py", subjects / "testmonk" / "settings.py")
    tasks.mkdir()
    shutil.copy(f"tasks/{TASK}", tasks / TASK)
    root.mkdir()
    return subjects, tasks, root


def _made(
    folders, *, link=None, wall=None, seed=lambda: 7, card=None, rig=RIG, rig_path=RIG_FILE,
    **more
) -> Service:
    subjects, tasks, root = folders
    wall = wall if wall is not None else _Wall()
    return Service(
        rig=rig, rig_path=rig_path, subjects=subjects, tasks=tasks,
        allocation=_load_allocation(Path(ALLOCATION)), allocation_path=ALLOCATION,
        root=root, link=link if link is not None else Simulated(), seed=seed,
        wall_clock=wall, sync_box=_sync.box(root),
        **({} if card is None else {"card": card}), **more,
    )


def _service(tmp_path, *, bounds=EIGHT_HOURS, animals=("testmonk",), link=None, wall=None):
    return _made(_folders(tmp_path, bounds, animals), link=link, wall=wall)


def _open(**over) -> OpenSession:
    fields = dict(
        by=BY, session_id="", animal="testmonk", deployment="rig_fixed",
        view="direct", session_kind="training", departure=typed(60), delivered_today=0.0,
        answer=None, amend_to=None, amend_reason="", accepted=OPEN_ACCEPTED,
    )
    fields.update(over)
    return OpenSession(**fields)


def _end(returned: str | None = "now", **over) -> EndSession:
    fields = dict(by=BY, session_id=None, returned=returned, confirm=False)
    fields.update(over)
    return EndSession(**fields)


def _step(service, *commands):
    """One housekeeping pass with `commands` waiting; the last frame it published."""
    for command in commands:
        service.link.queue(command)
    service.step()
    return service.link.published[-1]


def _rows(root, session_id="2027-01-14_01") -> list[dict]:
    path = root / session_id / "xcon" / "welfare_notes.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _kinds(root, session_id="2027-01-14_01") -> list[str]:
    return [row["kind"] for row in _rows(root, session_id)]


def _refused(frame) -> list[str]:
    return [refusal.why for refusal in frame.refusals]


def _strand(root, session_id="2027-01-13_01", left_at=WALL - 3600, *also):
    directory = root / session_id / "xcon"
    directory.mkdir(parents=True)
    for kind in ("departure", *also):
        welfare_note(directory, kind=kind, subject="testmonk", was=left_at, now=left_at,
                     reason="", by=Box("jake"), how="t", recorded_at=left_at)
    return directory


# --- idle ----------------------------------------------------------------------


def test_with_no_session_open_the_service_publishes_idle_frames_offering_animals_and_tasks(tmp_path):
    service = _service(tmp_path, animals=("B", "testmonk"))

    frame = _step(service)

    assert isinstance(frame, Idle)
    assert (frame.phase, frame.animals, frame.offered_tasks) == ("idle", ("B", "testmonk"), (TASK,))
    assert (frame.stranded, frame.question, frame.refusals) == ((), None, ())


def test_only_an_animal_whose_folder_name_an_open_accepts_is_offered(tmp_path):
    """Fix round 1 of Task 7: the idle frame offered any folder holding a bounded
    config, so it could offer an animal every open refuses."""
    folders = _folders(tmp_path, animals=("B", "testmonk"))
    for name in ("Monkey A", "a..b"):
        (folders[0] / name).mkdir()
        shutil.copy(folders[0] / "B" / "bounds.py", folders[0] / name / "bounds.py")

    assert _step(_made(folders)).animals == ("B", "testmonk")


def test_with_no_session_a_run_command_or_a_mark_is_refused_and_said(tmp_path):
    link = Simulated()
    link.marks.append(4)
    service = _service(tmp_path, link=link)

    frame = _step(service, Pause(by=BY))

    assert [(r.name, r.why) for r in frame.refusals] == [
        ("mark", "no session is open, so the mark was not recorded"),
        ("pause", "no session is open, so a command for a run is not applied; open a session first"),
    ]


def test_the_idle_frame_lists_what_an_open_will_ask_to_accept(tmp_path):
    frame = _step(_service(tmp_path))

    assert [(w.code, w.by) for w in frame.warnings] == [("default calibration", None), ("head free", None)]


def test_the_idle_frames_warnings_are_listed_once_a_day_and_a_fault_never_stops_publishing(
    tmp_path, monkeypatch
):
    """The review's minor ruling (Call 27): `publish` runs every pass, the stranded-return
    path among them."""
    service = _service(tmp_path)
    asked = []
    real = service.open_warnings
    monkeypatch.setattr(service, "open_warnings", lambda deployment: asked.append(deployment) or real(deployment))
    _step(service)
    _step(service)
    assert len(asked) == 1, "once a calendar day"

    def broken(deployment):
        raise RuntimeError("broken on purpose")

    monkeypatch.setattr(service, "open_warnings", broken)
    service.wall_clock.at += 86_400

    (row,) = _step(service).warnings
    assert (row.code, row.accepted_in) == ("warnings", ())
    assert "RuntimeError: broken on purpose" in row.detail


def test_an_open_lists_the_rigs_calibration_and_only_a_chaired_sessions_free_head(tmp_path):
    service = _service(tmp_path)

    assert [e.code for e in service.open_warnings(Deployment.RIG_FIXED)] == ["default calibration"]
    assert [e.code for e in service.open_warnings(Deployment.RIG_CHAIRED)] == [
        "default calibration", "head free",
    ]


def test_an_idle_frames_sentences_are_cut_as_the_wire_cuts_its_other_text(tmp_path, monkeypatch):
    """Nothing bounds these where they are made: a record that will not load is quoted with
    its path and whatever its loader said, and a fault's own message is anything. On the idle
    frame each is cut to `link.NOTE_LIMIT` characters and "…" (`link.WarningRow.of`), as a
    session's frame cuts the warnings it accepted; the code and the kinds are untouched."""
    service = _service(tmp_path)
    service.calibration_refused = "refused: " + "x" * 2_000

    unloaded, default, head = _step(service).warnings

    # XC-352's E1: a warning every kind accepts, quoting its refusal cut, so it reaches the frame
    # whole (`warnlist.of_unloaded`).
    assert (unloaded.code, unloaded.accepted_in) == ("calibration record", SESSION_KINDS)
    assert len(unloaded.detail) <= NOTE_LIMIT and not unloaded.detail.endswith("…")
    assert default.code == "default calibration"
    assert head.code == "head free" and not head.detail.endswith("…")

    def broken(deployment):
        raise RuntimeError("y" * 2_000)

    monkeypatch.setattr(service, "open_warnings", broken)
    service.wall_clock.at += 86_400

    (row,) = _step(service).warnings
    assert row.code == "warnings" and len(row.detail) == NOTE_LIMIT + 1
    assert row.detail.startswith("listing the warnings an open asks to accept raised RuntimeError: yyy")


class _Unsayable(Exception):
    """A fault whose own sentence raises."""

    def __str__(self) -> str:
        raise RuntimeError("nor can this be said")


def test_a_listing_fault_that_cannot_be_said_never_stops_publishing_or_a_stranded_return(
    tmp_path, monkeypatch
):
    """The fix round's item 2: the fault is said by its type when its `str()` raises -- formatted
    outside the listing's containment, it stopped `wlx taskd` with an animal stranded. The idle
    frame publishes, pass after pass, and the stranded session's return is taken."""
    folders = _folders(tmp_path)
    _strand(folders[2])
    service = _made(folders)

    def broken(deployment):
        raise _Unsayable

    monkeypatch.setattr(service, "open_warnings", broken)

    (row,) = _step(service).warnings
    assert (row.code, row.accepted_in) == ("warnings", ())
    assert "raised _Unsayable;" in row.detail
    closed = _step(service, _end(session_id="2027-01-13_01"))
    assert isinstance(closed, Idle) and closed.stranded == ()
    assert _kinds(folders[2], "2027-01-13_01") == ["departure", "returned"]


def test_every_warning_an_open_can_be_asked_to_accept_reaches_the_frame_whole(tmp_path):
    """Call 25's bound, pinned: the open's form sends each accepted warning back by its
    sentence, of at most `NOTE_LIMIT` characters, so a sentence the frame cut could never be
    accepted. In the worst case today -- a chaired open (the idle frame always lists the free
    head), the default calibration, and a measured one whose id is `ID_LIMIT` characters long
    and whose age has four digits -- every row an open can be asked to accept fits whole, and
    is the warning the open lists."""
    oldest = (date.fromtimestamp(WALL) - timedelta(days=9_999)).isoformat()
    worst = measured(measured_on=oldest, id="x" * ID_LIMIT)
    # Since XC-352's E1 and E2, a record that will not load (quoting any refusal) and one dated
    # after today are offered at an open too.
    future = measured(measured_on="9999-12-31", id="y" * ID_LIMIT)
    expected = {
        "default": ["default calibration", "head free"],
        "measured": ["calibration age", "head free"],
        "future": ["calibration age", "head free"],
        "unloaded": ["calibration record", "default calibration", "head free"],
    }

    for name in expected:
        service = _service(tmp_path / name)
        if name == "measured":
            service.calibration = worst
        if name == "future":
            service.calibration = future
        if name == "unloaded":
            service.calibration_refused = "refused: " + "z" * 2_000

        offered = [w for w in _step(service).warnings if w.accepted_in]

        listed = [e for e in service.open_warnings(Deployment.RIG_CHAIRED) if e.accepted_in]
        assert [(w.code, w.detail) for w in offered] == [e.key for e in listed], name
        assert all(len(w.detail) <= NOTE_LIMIT for w in offered), name
        assert [w.code for w in offered] == expected[name], name
        if name == "measured":
            # The worst case is the one measured: its age has four digits (Task 6's minor).
            assert "9999 days ago" in offered[0].detail


@pytest.fixture
def zone(monkeypatch):
    """Sets the host's zone (`TZ`) for one test, and puts this host's back after."""

    def to(name: str) -> None:
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield to
    monkeypatch.undo()
    time.tzset()


def test_a_calibrations_age_and_its_date_are_counted_on_the_rigs_local_calendar(tmp_path, zone):
    """Task 6's review: `measured_on` carries no zone, so the day a calibration's age counts
    to is the rig's own local date (`Service._today`), never UTC's. One instant,
    2027-02-19 13:00 UTC, is 2027-02-20 fourteen hours east and still 2027-02-19 twelve
    hours west: a record measured 2027-01-20 is 31 days old in the first and listed, 30 in
    the second and not; one measured 2027-02-20 is today's in the first and dated after
    today in the second, a warning in every kind since XC-352's E2."""
    instant = datetime(2027, 2, 19, 13, 0, tzinfo=timezone.utc).timestamp()
    service = _service(tmp_path, wall=lambda: instant)
    month_old = measured(measured_on="2027-01-20", id="rig1@2027-01-20")
    east_today = measured(measured_on="2027-02-20", id="rig1@2027-02-20")

    zone("EAST-14")
    assert service._today() == date(2027, 2, 20)
    service.calibration = month_old
    assert [(e.code, e.accepted_in) for e in service.calibration_warnings()] == [
        ("calibration age", SESSION_KINDS)
    ]
    service.calibration = east_today
    assert service.calibration_warnings() == []

    zone("WEST+12")
    assert service._today() == date(2027, 2, 19)
    service.calibration = month_old
    assert service.calibration_warnings() == []
    service.calibration = east_today
    (future,) = service.calibration_warnings()
    assert future.accepted_in == SESSION_KINDS and "after today (2027-02-19)" in future.detail


# --- open -----------------------------------------------------------------------


def test_open_marks_the_departure_opens_the_session_and_waits_between_runs(tmp_path):
    service = _service(tmp_path)

    frame = _step(service, _open())

    assert isinstance(frame, Telemetry)
    assert (frame.phase, frame.service, frame.run_index) == ("between_runs", True, None)
    assert (frame.session_id, frame.offered_tasks) == ("2027-01-14_01", (TASK,))
    assert _kinds(service.root) == ["departure", "session opened"]
    assert service.session.card.codes == [4128], "head fixed once, as the session opens"
    config = json.loads((service.root / "2027-01-14_01" / "xcon" / "config.json").read_text())
    assert config["service"] is True and config["subject"] == "testmonk"


def test_an_opened_session_is_for_what_its_open_said(tmp_path):
    service = _service(tmp_path)

    _step(service, _open(session_kind="piloting"))

    assert service.session.spec.session_kind == "piloting"
    config = json.loads((service.root / "2027-01-14_01" / "xcon" / "config.json").read_text())
    assert config["session_kind"] == "piloting"


def test_a_calibration_record_that_will_not_load_runs_sessions_on_the_default_with_a_warning(
    tmp_path,
):
    """XC-352's E1 (the PI, 2026-10-11): `wlx taskd` starts on the sRGB default in the record's
    place. An open asks to accept that, beside the default's own warning, and is refused, nothing
    recorded, until both are accepted; then it opens, a run starts, and the session's config.json
    names the default. Until then no kind accepted it and every run failed on it."""
    (tmp_path / "cal.json").write_text("{")
    folders = _folders(tmp_path)
    service = _made(folders, rig=dataclasses.replace(RIG, calibration=str(tmp_path / "cal.json")))

    assert service.calibration is SRGB
    assert service.calibration_refused.startswith("refused: the calibration")
    assert "not JSON" in service.calibration_refused
    record, default = service.open_warnings(Deployment.RIG_FIXED)
    assert (record.code, record.accepted_in, default.code) == (
        "calibration record", SESSION_KINDS, "default calibration")
    # The default's own sentence says why it stands in, not that the rig names none (M4).
    assert default.detail.startswith("the calibration the rig names would not load, so ")

    unaccepted = _step(service, _open())
    assert service.session is None and "calibration record: refused: the calibration" in _refused(
        unaccepted)[-1]
    assert not (service.root / "2027-01-14_01").exists()
    _step(service, _open(accepted=(record.key, default.key)))
    started = _step(service, _start())

    assert started.run_index == 0
    folder = service.root / "2027-01-14_01" / "xcon"
    assert json.loads((folder / "config.json").read_text())["calibration"]["id"] == "srgb-standard"
    assert [r["code"] for r in _jsonl(folder / "warnings.jsonl") if r["how"] == "open"] == [
        "calibration record", "default calibration"]


def test_a_calibration_record_that_is_a_named_pipe_never_holds_wlx_taskd_at_its_start(tmp_path):
    """The engine B final review, on call 19's promise: a rig naming a named pipe held the
    service's start in its open until something wrote to the pipe. It starts at once, the
    pipe refused by its path as every record that will not load is, and a session opens."""
    pipe = tmp_path / "cal.json"
    os.mkfifo(pipe)
    folders = _folders(tmp_path)

    service = promptly(lambda: _made(folders, rig=dataclasses.replace(RIG, calibration=str(pipe))), pipe)

    assert service.calibration is SRGB
    assert service.calibration_refused.startswith(
        f"refused: the calibration {RIG_FILE} names, {pipe}: it is a named pipe, not a regular file"
    )
    accepted = tuple(e.key for e in service.open_warnings(Deployment.RIG_FIXED))
    assert _step(service, _open(accepted=accepted)).phase == "between_runs"


def test_a_stranded_sessions_return_is_taken_alike_when_the_calibration_record_will_not_load(tmp_path):
    """The review's C1, on the path it exists for: a stranded animal's return is taken only
    through a running `wlx taskd`. A session stranded under a good record, and `wlx taskd`
    started again with one that will not load: its `EndSession` is served, and writes the
    rows a restart with a good record writes."""
    (tmp_path / "cal.json").write_text("{")
    bad = dataclasses.replace(RIG, calibration=str(tmp_path / "cal.json"))

    def stranded_then_ended(where, rig) -> list[dict]:
        folders = _folders(where)
        first = _made(folders)
        _step(first, _open())
        _step(first, _start())
        _run_to_its_end(first)
        # the process stops; `wlx taskd` starts again over the same root, under `rig`
        second = _made(folders, rig=rig)
        assert [s.session_id for s in second.stranded] == ["2027-01-14_01"]

        frame = _step(second, _end(session_id="2027-01-14_01"))

        assert isinstance(frame, Idle) and second.stranded == []
        assert bool(second.calibration_refused) == (rig is bad)
        return _rows(folders[2])

    good_rows = stranded_then_ended(tmp_path / "good", RIG)
    bad_rows = stranded_then_ended(tmp_path / "bad", bad)

    assert [row["kind"] for row in bad_rows] == ["departure", "session opened", "returned"]
    assert bad_rows == good_rows


def _calibration_record(folder, measured_on: date) -> Path:
    """A measured calibration record, dated `measured_on`, for a rig that names one."""
    path = folder / "cal.json"
    path.write_text(json.dumps({
        "id": "rig1", "measured_on": measured_on.isoformat(), "observer": OBSERVER,
        "primaries": PRIMARIES, "background": BACKGROUND,
        "transfer": {c: [list(p) for p in zip(LINEAR.levels, LINEAR.fractions)]
                     for c in ("red", "green", "blue")},
    }))
    return path


def test_an_open_that_does_not_accept_its_warnings_is_refused_and_writes_nothing(tmp_path):
    service = _service(tmp_path)

    frame = _step(service, _open(accepted=()))

    assert isinstance(frame, Idle) and service.session is None
    (why,) = _refused(frame)
    assert "default calibration" in why and "Nothing was recorded" in why
    assert not (service.root / "2027-01-14_01").exists()


# --- the display (build E's Task 7) ---------------------------------------------------------------


class _Down:
    """A display client whose mode cannot be had until it is `up`: the display process not
    running, as `display.Display` refuses (`shm.RegionRefused`), then running, as a no-op."""

    def __init__(self) -> None:
        self.up = None

    def __getattr__(self, name):
        if self.up is None:
            raise AssertionError(f"{name} asked of a display that is down")
        return getattr(self.up, name)

    def mode(self):
        from wl_xcon import shm

        if self.up is None:
            raise shm.RegionRefused("there is no display region at /dev/shm/wlx-display: the "
                                    "display process is not running, or has not made its region yet")
        return self.up.mode()


def test_an_open_while_the_display_is_down_is_refused_with_a_sentence(tmp_path):
    """**The plan's Call 7**: an open while the display's mode cannot be had -- no region, or
    `display.Absent` -- is refused, "the display process is not running: ...", with its own
    sentence after it, and nothing is written; once the display is there, the same open opens."""
    from wl_xcon import display

    folders = _folders(tmp_path)
    down = _Down()
    service = _made(folders)
    service.display = down

    (why,) = _refused(_step(service, _open()))
    assert why.startswith("the display process is not running: there is no display region at "
                          "/dev/shm/wlx-display")
    assert service.session is None and not any(folders[2].iterdir())

    service.display = display.Absent("the display process runs on Linux only")
    why = _refused(_step(service, _open()))[-1]
    assert why == ("the display process is not running: no display mode: the display process "
                   "runs on Linux only")
    assert service.session is None and not any(folders[2].iterdir())

    down.up = display.NoOp.at(RIG)
    service.display = down
    assert isinstance(_step(service, _open()), Telemetry) and service.session is not None


def test_a_sessions_frame_period_display_and_mode_warnings_are_its_displays(tmp_path):
    """**The session's frame period comes from the reported mode** (design §5.6), and it is paced
    on the service's display; the mode against the rig file's joins the setup's warnings, asked
    with the first run's (`warnlist.of_display`). A display that draws is given the session's
    setup: the field's viewports, the calibration and the rig file's patches."""
    from dataclasses import replace

    from wl_xcon import display, viewport

    service = _service(tmp_path)
    assert service.display.mode() == display.NoOp.at(RIG).mode()
    _step(service, _open())
    assert service.session.spec.frame_period == 1 / 240
    assert service.session.display is service.display
    assert service.session.display_setup is None, "a no-op display is given no setup"
    # It shows the animal nothing, and says so (`display-none`; build E's Task 7 follow-up).
    assert [e.code for e in service.session.spec.setup_warnings] == [warnlist.DISPLAY_NONE]
    _step(service, _end())

    class Drawing(display.NoOp):
        wants_screens = True

    reported = replace(display.NoOp.at(RIG).mode(), refresh_mhz=119_880, gpu="GPU", driver="1",
                       format="a2b10g10r10", present_timing=True, output_table="identity")
    service.display = Drawing(reported)
    _step(service, _open())
    session = service.session
    assert session.spec.frame_period == 1000 / 119_880
    assert [e.code for e in session.spec.setup_warnings] == [
        warnlist.MODE_MISMATCH, warnlist.TIMING_UNVALIDATED]
    assert "refresh as 119.88 Hz, and the rig file says 240 Hz" in session.spec.setup_warnings[0].detail
    assert session.display_setup == display.Setup(
        viewports=viewport.viewports(RIG, session.spec.geometry), calibration=service.calibration,
        task_patch=RIG.task_patch, flip_patch=RIG.flip_patch, pixels=RIG.pixels)
    checked = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert "display-mode-mismatch" in item.said and "display-timing-unvalidated" in item.said


def _disc_width_px(setup, shown) -> int:
    """How many of the panel's pixels the disc in `shown` covers, more than half, along the row
    through its center: `exact.draw` over that one row, at one sample a pixel."""
    from wl_xcon import exact

    (vp,) = setup.viewports
    row = vp.height_px // 2
    image = exact.draw(shown, vp, region=(0, row, vp.width_px, row + 1), supersample=1)
    luminance = image[0, :, 1]
    background, disc = shown.background_left[1], shown.items[0].fill.xyz[1]
    return int((np.abs(luminance - disc) < np.abs(luminance - background)).sum())


def test_a_display_at_another_resolution_draws_at_its_own_and_sizes_stay_in_degrees(tmp_path):
    """**The PI's decision of 2026-11-24, "Draw at the display's"** (build E's whole-build review,
    I1): a display that reports 1920 × 1080 px where the rig file says 3840 × 2160 px is given a
    setup at its own pixels, so its layouts are drawn, not refused: the viewports' pitch the rig
    file's panel over the reported pixels, the light-sensor patches scaled to keep their size on the
    panel (100 px to 50 px), and the warning saying the session draws at the display's. **A
    stimulus keeps its size in degrees**: a 2° disc drawn at the center covers half as many pixels
    across at half the pixels, and 2° of the field at either."""
    import math
    from dataclasses import replace

    from wl_xcon import display, look, screen, viewport
    from wl_xcon.geometry import Patch
    from wl_xcon.photometry import Gray
    from wl_xcon.task import Show, State, Stimulus, Trial

    class Drawing(display.NoOp):
        wants_screens = True

    service = _service(tmp_path)
    at_rig = replace(display.NoOp.at(RIG).mode(), gpu="GPU", driver="1", format="a2b10g10r10",
                     present_timing=True, output_table="identity")
    half = replace(at_rig, width_px=1920, height_px=1080)
    service.display = Drawing(half)
    _step(service, _open())
    session = service.session
    setup, geometry = session.display_setup, session.spec.geometry

    assert setup.pixels == (1920, 1080)
    assert setup == display.Setup(
        viewports=viewport.viewports(RIG, geometry, pixels=(1920, 1080)),
        calibration=service.calibration, task_patch=Patch("bottom-left", 50, 50),
        flip_patch=Patch("bottom-right", 50, 50), pixels=(1920, 1080))
    (vp,) = setup.viewports
    assert vp.pitch_cm == (RIG.panel_width_cm / 1920, RIG.panel_height_cm / 1080)
    (said,) = [e.detail for e in session.spec.setup_warnings if e.code == warnlist.MODE_MISMATCH]
    assert said.startswith("the display reports its resolution as 1920 × 1080 px, and the rig "
                           "file says 3840 × 2160 px: the session draws at the display's.")
    assert "keeps its size in degrees" in said and "now 50 × 50 and 50 × 50 px" in said
    _step(service, _end())

    # The same session's setup at the rig file's own pixels, as a display in its mode is given.
    service.display = Drawing(at_rig)
    _step(service, _open())
    full = service.session.display_setup
    assert full.pixels == RIG.pixels and full.task_patch == RIG.task_patch

    disc = Stimulus("disc", at=(0.0, 0.0), looks=look.Look(shape=look.Circle(size=2.0),
                                                           fill=look.Flat(color=Gray(60.0))))
    trial = Trial(start="s", background=Gray(20.0), states=[State("s", enter=[Show(disc)])])
    shown = screen.Resolver(trial, geometry, service.calibration, 1 / 240).resolve(
        {"disc": disc}, {}, 1, {"disc": 1})
    wide = {pixels: _disc_width_px(drawn, shown) for pixels, drawn in ((1920, setup), (3840, full))}
    assert abs(wide[3840] - 2 * wide[1920]) <= 2, wide
    for pixels, drawn in ((1920, setup), (3840, full)):
        (vp,) = drawn.viewports
        degrees = 2 * math.degrees(math.atan(wide[pixels] * vp.pitch_cm[0] / 2 / vp.distance_cm))
        one = math.degrees(math.atan(vp.pitch_cm[0] / vp.distance_cm))
        assert abs(degrees - 2.0) <= 1.5 * one, (pixels, degrees, one)


def test_a_display_in_its_development_window_refuses_every_run(tmp_path):
    """**The plan's Call 8**: the development window is accepted in no kind, so a session on it
    opens and every run's pre-flight fails its warnings item, saying why."""
    from dataclasses import replace

    from wl_xcon import display

    service = _service(tmp_path)
    service.display = display.NoOp(replace(display.NoOp.at(RIG).mode(), development=True,
                                           gpu="GPU"))
    _step(service, _open())
    checked = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert item.result == "fail" and "does not accept display-development" in item.said


def test_a_chaired_open_also_accepts_its_free_head(tmp_path):
    service = _service(tmp_path)
    (default,) = warnlist.of_calibration(SRGB, date(2027, 1, 14))

    (why,) = _refused(_step(service, _open(deployment="rig_chaired", accepted=(default.key,))))

    assert "head free" in why and service.session is None


def test_an_open_that_accepted_an_older_sentence_is_refused(tmp_path):
    """Call 7: the same code with another sentence is not what was accepted."""
    service = _service(tmp_path)

    (why,) = _refused(_step(service, _open(accepted=(("default calibration", "an older sentence"),))))

    assert "default calibration: the rig names no measured calibration" in why
    assert service.session is None


def test_a_calibration_problem_is_a_warning_the_open_asks_to_accept(tmp_path):
    """XC-352's E1 and E2 (the PI, 2026-10-11): a record dated after today, or one that will not
    load, is a warning every kind accepts, offered at the open like the default's; an open that
    does not accept it is refused before anything is marked, and one that does records it."""
    future = _calibration_record(tmp_path, date.fromtimestamp(WALL) + timedelta(days=1))
    (tmp_path / "broken.json").write_text("{")

    for name, record, code in (("future", future, "calibration age"),
                               ("broken", tmp_path / "broken.json", "calibration record")):
        folders = _folders(tmp_path / name)
        service = _made(folders, rig=dataclasses.replace(RIG, calibration=str(record)))
        listed = service.open_warnings(Deployment.RIG_FIXED)

        refused = _step(service, _open(accepted=()))
        assert service.session is None and f"{code}: " in _refused(refused)[-1], name
        assert _kinds(folders[2]) == [], name
        opened = _step(service, _open(accepted=tuple(e.key for e in listed)))

        assert opened.phase == "between_runs", name
        rows = _jsonl(folders[2] / "2027-01-14_01" / "xcon" / "warnings.jsonl")
        assert code in [r["code"] for r in rows], name


def test_an_open_records_each_warning_it_accepted_with_who_and_how(tmp_path):
    service = _service(tmp_path)

    _step(service, _open(deployment="rig_chaired"))

    rows = _jsonl(service.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")
    assert [(r["code"], r["how"], r["by"], r["session_kind"], r["run"]) for r in rows] == [
        ("default calibration", "open", BY_MAP, "training", None),
        ("head free", "open", BY_MAP, "training", None)]


def test_an_open_that_accepted_an_older_list_is_refused_naming_what_it_missed(tmp_path):
    """Review Focus 2: a dialog drawn while the calibration was 30 days old, sent once it is
    31 or more; the wall moves two days so a 25-hour day cannot hide the second."""
    wall = _Wall()
    record = _calibration_record(tmp_path, date.fromtimestamp(WALL) - timedelta(days=30))
    service = _made(_folders(tmp_path), wall=wall, rig=dataclasses.replace(RIG, calibration=str(record)))
    assert [w.code for w in _step(service).warnings] == ["head free"], "no age yet; the chaired one always"
    wall.at += 2 * 86_400

    (why,) = _refused(_step(service, _open(departure=typed(-2 * 86_400 + 60), accepted=())))

    assert "calibration age" in why and service.session is None


def test_a_fault_writing_the_opens_warnings_leaves_the_session_held_and_records_that_its_return_was_not(
    tmp_path, monkeypatch
):
    """The review's I1: the rows are written once the service holds the session, and a fault
    writing them is not caught in `_open`, as its other writes after the departure are not.
    `wlx taskd`'s fault handler (`service.run`), which ends only a held session, then records
    the return as not recorded and the session's end, and the next start finds the session
    stranded and resumable."""
    folders = _folders(tmp_path)
    service = _made(folders)

    def disk_full(self, entries, **_fields):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Session, "accept", disk_full)

    with pytest.raises(OSError, match="No space left on device"):
        _step(service, _open())

    assert service.session is not None and service.session.spec.session_id == "2027-01-14_01"
    service.shutdown("wlx taskd stopped on a fault with the session open: OSError")
    assert _kinds(folders[2]) == ["departure", "session opened", "return not recorded", "session ended"]
    (found,) = _made(folders).stranded
    assert (found.session_id, found.resumable) == ("2027-01-14_01", True)


def test_a_fault_listing_the_warnings_never_refuses_an_open(tmp_path, monkeypatch):
    """The second review's Minor 1, as ruled (Call 31): the open goes ahead with nothing
    offered for acceptance and says so on the session's feed; every run's pre-flight then
    fails on the same listing until it lists (Task 12)."""
    service = _service(tmp_path)

    def broken(self):
        raise RuntimeError("broken on purpose")

    monkeypatch.setattr(Service, "calibration_warnings", broken)

    opened = _step(service, _open(accepted=()))

    assert opened.phase == "between_runs"
    assert _kinds(service.root) == ["departure", "session opened"]
    assert "could not be listed (RuntimeError: broken on purpose)" in _refused(opened)[-1]
    assert not (service.root / "2027-01-14_01" / "xcon" / "warnings.jsonl").exists()


def test_a_listing_fault_that_cannot_be_said_never_refuses_an_open(tmp_path, monkeypatch):
    """Call 31 again, for a fault whose own `str()` raises: said by its type (`_fault`), as the
    idle frame says one, so saying it never becomes a second fault that stops `wlx taskd`."""
    service = _service(tmp_path)

    def broken(self):
        raise _Unsayable

    monkeypatch.setattr(Service, "calibration_warnings", broken)

    opened = _step(service, _open(accepted=()))

    assert opened.phase == "between_runs"
    assert "could not be listed (_Unsayable)" in _refused(opened)[-1]


#: The start of the open's one new refusal (welfare item 1 of engine build B): none of the
#: refusals an open already had says it.
_UNACCEPTED = "a session opens once its warnings are accepted"


def test_an_open_for_a_stranded_animal_is_refused_for_that_before_its_warnings_are_asked(tmp_path):
    """Welfare item 1's order: "The refusals an open already has run first, as before" -- here
    an animal stranded, sent accepting nothing, refused with its own sentence alone."""
    folders = _folders(tmp_path)
    _strand(folders[2])
    service = _made(folders)

    (why,) = _refused(_step(service, _open(accepted=())))

    assert why.startswith("no session opens while an animal's return is not recorded")
    assert _UNACCEPTED not in why and service.session is None
    assert not (folders[2] / "2027-01-14_01").exists()


def test_an_open_that_cannot_be_built_is_refused_for_that_before_its_warnings_are_asked(tmp_path):
    """Welfare item 1's order, for a session that cannot be built: an animal with no folder."""
    service = _service(tmp_path)

    (why,) = _refused(_step(service, _open(animal="NOBODY", accepted=())))

    assert why.startswith("there is no animal 'NOBODY'")
    assert _UNACCEPTED not in why and service.session is None
    assert not (service.root / "2027-01-14_01").exists()


def test_an_answer_nobody_asked_for_is_refused_for_that_before_its_warnings_are_asked(tmp_path):
    """Welfare item 1's order, for an answer nobody asked for (`_unasked`): a confirm sent blind."""
    service = _service(tmp_path)

    (why,) = _refused(_step(service, _open(answer="confirm", accepted=())))

    assert why.startswith("a confirmation or an amendment answers the warning a far departure")
    assert _UNACCEPTED not in why and service.session is None
    assert not (service.root / "2027-01-14_01").exists()


def test_a_warning_only_training_accepts_is_asked_of_a_training_open_and_never_of_a_recording_one(
    tmp_path, monkeypatch
):
    """Welfare item 1's "that the session's kind accepts": what is offered, and so required, is
    read from the open's own kind. No warning today is accepted in some kinds and not others,
    so one is listed here by hand."""
    only_training = Entry("training only", "a warning only a training session accepts", ("training",))
    monkeypatch.setattr(Service, "calibration_warnings", lambda self: [only_training])

    recording = _service(tmp_path / "recording")
    opened = _step(recording, _open(session_kind="recording", accepted=()))

    assert opened.phase == "between_runs" and recording.session.spec.session_kind == "recording"
    assert not (recording.root / "2027-01-14_01" / "xcon" / "warnings.jsonl").exists()

    training = _service(tmp_path / "training")
    (why,) = _refused(_step(training, _open(session_kind="training", accepted=())))

    assert "training only: a warning only a training session accepts" in why
    assert training.session is None
    _step(training, _open(session_kind="training", accepted=(only_training.key,)))
    rows = _jsonl(training.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")
    assert [(r["code"], r["session_kind"]) for r in rows] == [("training only", "training")]


def test_a_session_id_or_animal_that_is_not_one_folder_name_is_refused_and_nothing_is_written(tmp_path):
    """Review Focus 1: each becomes a path, and arrives over the wire. **A real open's id is
    refused whatever it is** (XC-460): its number comes from the sync box, so none typed ever
    becomes a path; a demo's own id is held to the folder rule."""
    from wl_xcon.service import TYPED_NUMBER, demo_folder

    service = _service(tmp_path)

    for over in ({"session_id": "../2027-01-14_01"}, {"session_id": "a/b"},
                 {"session_id": "."}, {"animal": "../testmonk"}):
        frame = _step(service, _open(**over))
        assert isinstance(frame, Idle)
        said = TYPED_NUMBER if "session_id" in over else "one folder name"
        assert said in _refused(frame)[-1], over

    assert list(service.root.iterdir()) == []
    assert not (tmp_path / "2027-01-14_01").exists()

    subjects, root = demo_folder(tmp_path / "demo")
    demo = _service_with((subjects, service.tasks, root), demo_service=True)
    for named in ("../2027-01-14_01", "a/b", "."):
        frame = _step(demo, _open(session_id=named))
        assert isinstance(frame, Idle) and "one folder name" in _refused(frame)[-1], named
    assert not (tmp_path / "demo" / "2027-01-14_01").exists()


@pytest.mark.parametrize(
    ("over", "said"),
    [
        ({"animal": "C"}, "there is no animal 'C'"),
        ({"departure": "half past nine"}, "is not a clock time"),
        ({"departure": typed(-3600)}, "in the future"),
        ({"delivered_today": -1.0}, "cannot be negative"),
        ({"view": "stereoscope"}, "no positive optical path"),
    ],
)
def test_an_open_that_is_refused_says_why_and_writes_nothing(tmp_path, over, said):
    service = _service(tmp_path, animals=("B", "testmonk"))
    if over.get("view") == "stereoscope":
        # Task 7's review, M3: a half-IPD that leaves no optical path has no field, still refused.
        (service.subjects / "testmonk" / "settings.py").write_text(
            "from wl_xcon.geometry import SubjectSettings\n"
            "SETTINGS = SubjectSettings(subject='testmonk', half_ipd_cm=80.0)\n")

    frame = _step(service, _open(**over))

    assert isinstance(frame, Idle)
    assert any(said in why for why in _refused(frame)), _refused(frame)
    assert list(service.root.iterdir()) == []


def test_an_animal_whose_bounds_name_another_is_refused_naming_both(tmp_path):
    folders = _folders(tmp_path, animals=("testmonk",))
    (folders[0] / "C").mkdir()
    shutil.copy(folders[0] / "testmonk" / "bounds.py", folders[0] / "C" / "bounds.py")

    frame = _step(_made(folders), _open(animal="C"))

    assert any("'testmonk''s bounded config" in why and "'C'" in why for why in _refused(frame))


def test_a_departure_past_the_animals_ceiling_is_refused_without_a_question(tmp_path):
    service = _service(tmp_path, bounds=TEN_MINUTES)

    frame = _step(service, _open(departure=typed(900)))

    assert frame.question is None
    assert any("at or outside the limit" in why for why in _refused(frame))


def test_a_number_used_under_the_root_is_never_the_one_a_session_opens_on(tmp_path):
    """The box mints above the day's folders (XC-460), so a used number is skipped; one a box gives
    that is used is refused (`tests/test_service_sync_open.py`)."""
    service = _service(tmp_path)
    (service.root / "2027-01-14_01").mkdir()

    frame = _step(service, _open())

    assert frame.session_id == "2027-01-14_02"


def test_a_far_departure_is_asked_confirm_or_amend_and_opens_once_confirmed(tmp_path):
    service = _service(tmp_path)
    far = typed(3 * 3600)

    asked = _step(service, _open(departure=far))

    assert isinstance(asked, Idle)
    # The question of a real open names no session: its number is the box's, asked once it is
    # answered (XC-460; welfare item 4).
    assert (asked.question.mark, asked.question.session_id) == ("departure", "")
    assert asked.question.answers == ("confirm", "amend")
    assert list(service.root.iterdir()) == [], "the id is still free"

    opened = _step(service, _open(departure=far, answer="confirm"))

    assert opened.phase == "between_runs" and opened.question is None
    rows = _rows(service.root)
    assert [r["kind"] for r in rows] == ["departure", "departure confirmed", "session opened"]
    assert (rows[1]["how"], rows[1]["by"]) == ("confirmed on the page", BY_MAP)


def test_an_answered_question_is_gone_from_the_idle_frame_after_its_session(tmp_path):
    """A question is kept until it is answered: once its departure is marked it is gone,
    so the idle frame after that session ends asks nothing of the next animal's."""
    service = _service(tmp_path)
    far = typed(3 * 3600)
    _step(service, _open(departure=far))
    _step(service, _open(departure=far, answer="confirm"))

    idle = _step(service, _end())

    assert isinstance(idle, Idle) and idle.question is None


def test_the_idle_frames_refusals_start_fresh_with_each_session(tmp_path):
    """The b3a-1 final review, Minor 7: a refusal from before a session -- "send it again
    answering confirm" among them -- still showed on the idle frame after that session
    closed, reading as something pending. Each session's opening starts the idle feed
    afresh; while it is open, refusals go to its own feed."""
    service = _service(tmp_path)
    before = _step(service, *[Pause(by=BY)] * REFUSAL_HISTORY, _open(answer="confirm"))
    assert before.refusals_dropped == 1 and "none is owed" in _refused(before)[-1]

    _step(service, _open())
    after = _step(service, _end())

    assert isinstance(after, Idle)
    assert (after.refusals, after.refusals_dropped) == ((), 0)


def test_a_far_departure_amended_on_the_page_is_marked_at_the_corrected_time(tmp_path):
    """Asked first: an amendment answers the warning (Ruling 1 of the b3a-1 review)."""
    service = _service(tmp_path)
    _step(service, _open(departure=typed(5 * 3600)))

    _step(service, _open(departure=typed(5 * 3600), answer="amend",
                         amend_to=typed(600), amend_reason="typed 09:30 for 17:30"))

    rows = _rows(service.root)
    assert [r["kind"] for r in rows] == ["departure", "departure amended", "session opened"]
    assert rows[1]["reason"] == "typed 09:30 for 17:30"
    assert service.session.welfare.left_cage_wall_at == pytest.approx(WALL - 600, abs=1.0)


def test_an_amendment_with_no_reason_is_refused_and_its_question_stays_to_answer(tmp_path):
    """`welfare.amend_mark`'s blank-reason refusal, through the page. The question stays
    on the frame until it is answered: a refused answer is not an answer, and a corrected
    one sent next is taken."""
    service = _service(tmp_path)
    far = typed(5 * 3600)
    _step(service, _open(departure=far))

    refused = _step(service, _open(departure=far, answer="amend", amend_to=typed(600),
                                   amend_reason=""))

    assert isinstance(refused, Idle)
    assert "no reason" in _refused(refused)[-1]
    assert refused.question is not None and refused.question.mark == "departure"
    assert list(service.root.iterdir()) == []

    opened = _step(service, _open(departure=far, answer="amend", amend_to=typed(600),
                                  amend_reason="typed 09:30 for 17:30"))

    assert opened.phase == "between_runs"
    assert _kinds(service.root) == ["departure", "departure amended", "session opened"]


# --- a confirm or an amend answers a question the service posed (Ruling 1) ---------


@pytest.mark.parametrize(
    "over",
    [
        {"departure": typed(3 * 3600), "answer": "confirm"},
        {"departure": typed(5 * 3600), "answer": "amend", "amend_to": typed(600),
         "amend_reason": "typed 09:30 for 17:30"},
        {"departure": typed(60), "answer": "confirm"},
    ],
    ids=["a far confirm", "a far amend", "an in-band confirm"],
)
def test_a_confirm_or_an_amend_nobody_was_asked_for_is_refused_and_nothing_is_written(tmp_path, over):
    """PI, 2026-09-20: a far departure is "a warning ... that the experimenter must click
    through". The wire cannot tell a click-through from a confirm sent blind in the first
    request, so an answer is taken only as the answer to the question this service posed,
    and one sent with none owed is refused before anything is built or marked."""
    service = _service(tmp_path)

    frame = _step(service, _open(**over))

    assert isinstance(frame, Idle) and frame.question is None
    assert "answers the warning" in _refused(frame)[-1]
    assert "nothing was recorded" in _refused(frame)[-1]
    assert list(service.root.iterdir()) == []


@pytest.mark.parametrize(
    "over",
    [{"animal": "B"}, {"deployment": "rig_chaired"}, {"view": "stereoscope"}],
    ids=["another animal", "another deployment", "another setup"],
)
def test_a_confirm_for_another_animal_deployment_or_setup_than_the_one_asked_is_refused(
    tmp_path, over
):
    """Fix round 1 of Task 7: the warning names an animal, and is asked about one open.
    A confirm sent with the same id and time for another animal, deployment or setup is
    a confirm of an open no warning was shown for, and is refused with nothing marked."""
    service = _service(tmp_path, animals=("B", "testmonk"))
    far = typed(3 * 3600)
    _step(service, _open(departure=far))

    frame = _step(service, _open(departure=far, answer="confirm", **over))

    assert isinstance(frame, Idle)
    assert "the warning shown was for" in _refused(frame)[-1]
    assert list(service.root.iterdir()) == []
    assert frame.question is not None, "still owed"
    assert _step(service, _open(departure=far, answer="confirm")).phase == "between_runs"
    assert service.session.spec.subject == "testmonk"


def test_a_confirm_for_another_time_or_session_than_the_one_asked_about_is_refused(tmp_path):
    """The warning is for one session's departure at one instant; a confirm of another
    time, or of another session's, was never shown one."""
    service = _service(tmp_path)
    far = typed(3 * 3600)
    _step(service, _open(departure=far))

    other_time = _step(service, _open(departure=typed(4 * 3600), answer="confirm"))
    # A real open's question names no session (XC-460): a confirm naming one was never asked.
    other_session = _step(service, _open(session_id=_sync.number(2), departure=far,
                                         answer="confirm"))

    assert "the warning shown was for" in _refused(other_time)[-1]
    assert "answers the warning" in _refused(other_session)[-1]
    assert list(service.root.iterdir()) == []
    assert other_session.question.session_id == "", "still owed"

    assert _step(service, _open(departure=far, answer="confirm")).phase == "between_runs"


def test_a_confirmed_return_nobody_was_asked_about_is_refused_and_nothing_is_marked(tmp_path):
    """The same rule on the closing mark: a blind confirm on End session is refused before
    the runs end, so not even the head's release is recorded."""
    wall = _Wall()
    service = _service(tmp_path, wall=wall)
    _step(service, _open(departure=typed(1200)))
    wall.at = WALL + 3 * 3600

    frame = _step(service, _end(returned=typed(-1800), confirm=True))

    assert frame.phase == "between_runs"
    assert "answers the warning" in _refused(frame)[-1]
    assert service.session.card.codes == [4128], "the head was not released"
    assert _kinds(service.root) == ["departure", "session opened"]


def test_a_confirmed_return_of_another_time_than_the_one_asked_is_refused(tmp_path):
    wall = _Wall()
    service = _service(tmp_path, wall=wall)
    _step(service, _open(deployment="rig_chaired", departure=typed(1200)))
    wall.at = WALL + 3 * 3600
    far = typed(-1800)
    _step(service, _end(returned=far))

    other = _step(service, _end(returned=typed(-1500), confirm=True))

    assert other.phase == "awaiting_return"
    assert "the warning shown was for" in _refused(other)[-1]
    assert "returned" not in _kinds(service.root)
    assert other.question is not None, "the question is still owed"
    assert isinstance(_step(service, _end(returned=far, confirm=True)), Idle)


def test_a_stranded_return_confirmed_blind_is_refused_and_taken_once_asked(tmp_path):
    folders = _folders(tmp_path)
    _strand(folders[2])
    service = _made(folders)
    far = typed(2400)

    blind = _step(service, _end(session_id="2027-01-13_01", returned=far, confirm=True))

    assert "answers the warning" in _refused(blind)[-1]
    assert blind.stranded != () and _kinds(folders[2], "2027-01-13_01") == ["departure"]

    asked = _step(service, _end(session_id="2027-01-13_01", returned=far))
    assert (asked.question.mark, asked.question.session_id) == ("return", "2027-01-13_01")
    closed = _step(service, _end(session_id="2027-01-13_01", returned=far, confirm=True))

    assert closed.stranded == () and closed.question is None
    assert _kinds(folders[2], "2027-01-13_01") == ["departure", "returned", "return confirmed"]


def test_two_opens_in_one_pass_open_one_session_and_refuse_the_other(tmp_path):
    """Review Focus 3."""
    service = _service(tmp_path, animals=("B", "testmonk"))

    frame = _step(service, _open(), _open(animal="B"))

    assert frame.session_id == "2027-01-14_01"
    assert any("a session is open for 'testmonk'" in why for why in _refused(frame))
    assert [p.name for p in service.root.iterdir()] == ["2027-01-14_01"]


# --- end ------------------------------------------------------------------------


def test_end_releases_the_head_takes_the_return_and_goes_back_to_idle(tmp_path):
    service = _service(tmp_path)
    _step(service, _open())
    card = service.session.card

    idle = _step(service, _end())

    assert isinstance(idle, Idle) and service.session is None
    # One closed frame first; then an idle one shown before the sync box is told (the sync box
    # client's whole-build review, M3), and the pass's own.
    assert [frame.phase for frame in service.link.published[-3:]] == ["closed", "idle", "idle"]
    assert card.codes == [4128, 4129]
    assert _kinds(service.root) == ["departure", "session opened", "returned", "session ended"]


def test_end_without_a_return_waits_for_it_and_refuses_a_run(tmp_path):
    service = _service(tmp_path)
    _step(service, _open())

    waiting = _step(service, _end(returned=None))

    assert (waiting.phase, waiting.stop_kind) == ("awaiting_return", "operator")
    assert waiting.stopped_because == f"session ended by {BY}, before any run"
    refused = _step(service, Pause(by=BY))
    assert (
        "recorded by an EndSession sent over the link (the page's record return…)"
    ) in _refused(refused)[-1]
    assert isinstance(_step(service, _end()), Idle)


def test_a_return_typed_before_the_session_was_ended_is_refused_and_now_closes_it(tmp_path):
    """Review Focus 2: End session pressed after the animal is home, with its real,
    earlier time. The head's release was recorded at the End (plan decision 6), so the
    earlier return is refused with `welfare`'s sentence, and the session waits."""
    wall = _Wall()
    service = _service(tmp_path, wall=wall)
    _step(service, _open(departure=typed(1200)))
    wall.at = WALL + 600

    refused = _step(service, _end(returned=typed(-300)))

    assert refused.phase == "awaiting_return"
    assert any("released from head-fixation" in why for why in _refused(refused))
    assert isinstance(_step(service, _end()), Idle)


def test_a_far_return_is_asked_confirm_or_retype_and_taken_once_confirmed(tmp_path):
    wall = _Wall()
    service = _service(tmp_path, wall=wall)
    _step(service, _open(deployment="rig_chaired", departure=typed(1200)))
    wall.at = WALL + 3 * 3600
    far = typed(-1800)

    asked = _step(service, _end(returned=far))

    assert asked.question.answers == ("confirm", "re-type")
    assert asked.phase == "awaiting_return"
    assert isinstance(_step(service, _end(returned=far, confirm=True)), Idle)
    assert _kinds(service.root)[-3:] == ["returned", "return confirmed", "session ended"]


def test_a_closed_session_is_collected_as_it_closes(tmp_path):
    """Plan decision 17: a session is a reference cycle (`welfare.Rig`'s docstring), so
    the service collects it as it closes, between sessions -- not later, by an automatic
    collection that could land in the next session's run. With automatic collection off,
    only the service's own can free it."""
    service = _service(tmp_path)
    _step(service, _open())
    closing = weakref.ref(service.session)
    enabled = gc.isenabled()
    gc.disable()
    try:
        _step(service, _end())
        assert closing() is None, "freed by the collection at close, not left for a later one"
    finally:
        if enabled:
            gc.enable()


def test_the_idle_frame_carries_the_closed_sessions_summary_until_the_next_open(tmp_path):
    """The b3a-2 final review, I2 (spec §6.2: "The session then closes and the page shows
    its summary"): `_end` closes and drops the session in one pass, so the frames after it
    are idle. They carry that session's last frame -- its supplement owed among it --
    through a refused open, until a session opens; a session that closes without a
    summary (Ctrl-C at the terminal) then leaves none behind it."""
    service = _service(tmp_path, animals=("B", "testmonk"))
    _step(service, _open(delivered_today=5.0))
    _step(service, ManualReward(by=BY))

    idle = _step(service, _end())

    assert isinstance(idle, Idle)
    closed = idle.closed
    assert (closed.phase, closed.session_id, closed.subject) == ("closed", "2027-01-14_01", "testmonk")
    assert closed.fluid_session_ml == pytest.approx(0.05)
    assert closed.shortfall_ml == pytest.approx(max(0.0, closed.floor_ml - 5.05))
    refused = _step(service, _open(session_id="../outside"))
    assert isinstance(refused, Idle) and refused.closed == closed, "a refused open keeps it"

    _step(service, _open(animal="B", delivered_today=None))
    service.shutdown()
    after = _step(service)

    assert isinstance(after, Idle) and after.closed is None, "cleared when the next opened"


def test_an_unknown_day_stays_unknown_in_the_closed_summary(tmp_path):
    """Unknown stays `None`, never `0` (S9a §9): a session opened with no fluid given
    today has no day's total and no supplement figure, and its summary says so."""
    service = _service(tmp_path)
    _step(service, _open(delivered_today=None))

    closed = _step(service, _end()).closed

    assert (closed.fluid_today_ml, closed.shortfall_ml) == (None, None)


def test_an_end_with_nothing_open_to_end_is_refused(tmp_path):
    """A double click on End session: the second finds no session, and never touches
    another."""
    service = _service(tmp_path)
    _step(service, _open())
    _step(service, _end())

    frame = _step(service, _end())

    assert "no session is open" in _refused(frame)[-1]


def test_any_number_of_sessions_a_day_each_its_own_animal_and_welfare(tmp_path):
    """Spec §6.1: monkey A in the morning, monkey B in the afternoon, and nothing carries
    from one to the next."""
    service = _service(tmp_path, animals=("B", "testmonk"))
    _step(service, _open(delivered_today=5.0))
    first = service.session
    _step(service, _end())

    frame = _step(service, _open(animal="B", delivered_today=None))

    second = service.session
    assert second is not first and second.welfare is not first.welfare
    assert (frame.subject, frame.fluid_session_ml, frame.fluid_today_ml) == ("B", 0.0, None)
    assert _kinds(service.root, "2027-01-14_01")[-1] == "session ended"
    assert _kinds(service.root, "2027-01-14_02") == ["departure", "session opened"]


def test_every_mark_is_taken_on_the_thread_that_serves(tmp_path, monkeypatch):
    """Ruling 2 of the b3a-1 review: `returned_to_cage`'s single-caller invariant -- the
    reason `_mark_lock` was removed -- holds per process because the service takes every
    mark on its one loop thread: the departure, its amendment, the head's fixation and
    release, and the return, each from `serve`'s own pass."""
    taken = []
    for name in ("amend_mark", "left_cage", "head_fixed", "head_released", "returned_to_cage"):
        real = getattr(Session, name)

        def spy(self, *args, _real=real, _name=name, **kwargs):
            taken.append((_name, threading.get_ident()))
            return _real(self, *args, **kwargs)

        monkeypatch.setattr(Session, name, spy)
    stop = threading.Event()

    class _UntilQuiet(Simulated):
        def drain(self):
            drained = super().drain()
            if not drained:
                stop.set()
            return drained

    service = _service(tmp_path, link=_UntilQuiet())
    far = typed(5 * 3600)
    for command in (
        _open(departure=far),
        _open(departure=far, answer="amend", amend_to=typed(600), amend_reason="a typo"),
        _end(),
    ):
        service.link.queue(command)
    # A watchdog, so a pass that never drains fails this test rather than hanging the
    # suite: the harness noticing a hang is not a test noticing (CLAUDE.md).
    watchdog = threading.Timer(10.0, stop.set)
    watchdog.start()
    try:
        service.serve(stop)
    finally:
        watchdog.cancel()

    assert [name for name, _ in taken] == [
        "amend_mark", "left_cage", "head_fixed", "head_released", "returned_to_cage",
    ]
    assert {thread for _, thread in taken} == {threading.get_ident()}


def test_a_service_given_no_seed_draws_each_one_fresh_as_the_record_can_hold_it():
    """Plan decision 15: a run's seed is the service's to draw, and is written into its
    start row so the run can be replayed -- a whole number from 0 below 2**31. Each run
    the service starts draws one (`Service._start`; the test below reads it back)."""
    drawn = [_fresh_seed() for _ in range(64)]

    assert all(type(seed) is int and 0 <= seed < 2**31 for seed in drawn)
    assert len(set(drawn)) > 1, "fresh, not one number"
    assert inspect.signature(Service).parameters["seed"].default is _fresh_seed


# --- between runs ---------------------------------------------------------------


def test_between_runs_a_mark_is_stamped_and_strobed(tmp_path):
    link = Simulated()
    service = _service(tmp_path, link=link)
    _step(service, _open())
    link.marks.append(4)

    frame = _step(service)

    assert frame.controls[-1].said == "mark 1 stamped with no run in progress"
    assert service.session.card.codes[-1] == 4133


# --- stranded -------------------------------------------------------------------


def test_a_stranded_session_found_at_start_refuses_every_open_until_its_return_is_recorded(tmp_path):
    folders = _folders(tmp_path)
    _strand(folders[2])
    service = _made(folders)

    idle = _step(service)
    assert [(s.session_id, s.subject, s.left_at) for s in idle.stranded] == [
        ("2027-01-13_01", "testmonk", WALL - 3600)
    ]
    refused = _step(service, _open())
    assert "no session opens while an animal's return is not recorded" in _refused(refused)[-1]

    closed = _step(service, _end(session_id="2027-01-13_01"))

    assert closed.stranded == ()
    assert _kinds(folders[2], "2027-01-13_01") == ["departure", "returned"]
    assert _rows(folders[2], "2027-01-13_01")[-1]["how"] == "the page, after a restart"
    assert _step(service, _open()).phase == "between_runs"


def test_a_session_wlx_run_left_with_its_return_not_recorded_is_stranded(tmp_path):
    folders = _folders(tmp_path)
    _strand(folders[2], "2027-01-13_01", WALL - 600, "return not recorded")

    assert [s.session_id for s in _made(folders).stranded] == ["2027-01-13_01"]


def test_a_crashed_sessions_torn_last_line_leaves_it_stranded_never_skipped(tmp_path):
    """Review Focus 5: a crash mid-write leaves a line that is not a row. Fail closed:
    the session stays stranded, its return is refused with what to do, and nothing opens."""
    folders = _folders(tmp_path)
    directory = _strand(folders[2])
    with (directory / "welfare_notes.jsonl").open("a") as handle:
        handle.write('{"kind": "retur')
    service = _made(folders)

    assert _step(service).stranded == (
        Stranded("2027-01-13_01", "", None, False, "its welfare record cannot be read"),
    )
    refused = _step(service, _end(session_id="2027-01-13_01"))
    assert "cannot be read" in _refused(refused)[-1] and "repair" in _refused(refused)[-1]
    assert _step(service, _open()).phase == "idle"


def test_a_stranded_animal_whose_bounds_file_is_gone_is_refused_saying_so(tmp_path):
    folders = _folders(tmp_path)
    _strand(folders[2])
    (folders[0] / "testmonk" / "bounds.py").unlink()
    service = _made(folders)

    refused = _step(service, _end(session_id="2027-01-13_01"))

    assert "restore it" in _refused(refused)[-1]
    assert service.stranded != []


@pytest.mark.parametrize("where", ["relative", "absolute"])
def test_a_stranded_record_whose_animal_is_no_folder_name_runs_nothing_outside_subjects(
    tmp_path, where
):
    """Fix round 1 of Task 7 (Critical): a stranded record's subject becomes a path, and
    the bounded config at that path is code. `wlx run --subject` took any text before XC-161,
    and a record may still be hand-edited to name `../outside` or an absolute path; nothing outside `--subjects` may
    run for it. Refused before any path is built, and the animal stays stranded."""
    folders = _folders(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    marker = tmp_path / "ran.txt"
    (outside / "bounds.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n"
    )
    subject = "../outside" if where == "relative" else str(outside)
    directory = folders[2] / "2027-01-13_01" / "xcon"
    directory.mkdir(parents=True)
    welfare_note(directory, kind="departure", subject=subject, was=WALL - 3600,
                 now=WALL - 3600, reason="", by=Box("jake"), how="t", recorded_at=WALL - 3600)
    service = _made(folders)

    refused = _step(service, _end(session_id="2027-01-13_01"))

    assert not marker.exists(), "a file outside --subjects ran"
    assert "names no animal folder" in _refused(refused)[-1]
    assert [s.session_id for s in service.stranded] == ["2027-01-13_01"]
    assert _kinds(folders[2], "2027-01-13_01") == ["departure"]


def test_a_welfare_record_this_host_cannot_read_is_stranded_not_a_crash(tmp_path):
    """Fix round 1 of Task 7: `welfare_notes.jsonl` that is not a readable file -- here a
    folder -- crashed the service at start. It is stranded and unreadable, failing closed
    as a torn line does."""
    folders = _folders(tmp_path)
    (folders[2] / "2027-01-13_01" / "xcon" / "welfare_notes.jsonl").mkdir(parents=True)
    service = _made(folders)

    assert _step(service).stranded == (
        Stranded("2027-01-13_01", "", None, False, "its welfare record cannot be read"),
    )
    refused = _step(service, _end(session_id="2027-01-13_01"))
    assert "cannot be read" in _refused(refused)[-1]
    assert _step(service, _open()).phase == "idle"


@pytest.mark.parametrize(
    ("text", "said"),
    [("BOUNDS = not_defined_anywhere\n", "NameError"), ("x = 1\n", "must define BOUNDS")],
)
def test_a_stranded_animal_whose_bounds_file_will_not_load_is_refused_not_a_crash(
    tmp_path, text, said
):
    """The animal's files are code, as `_open` says of them: a broken bounded config is a
    refusal with what to do, never the service's end, and the animal stays stranded."""
    folders = _folders(tmp_path)
    _strand(folders[2])
    (folders[0] / "testmonk" / "bounds.py").write_text(text)
    service = _made(folders)

    refused = _step(service, _end(session_id="2027-01-13_01"))

    assert said in _refused(refused)[-1] and "repair it" in _refused(refused)[-1]
    assert [s.session_id for s in service.stranded] == ["2027-01-13_01"]
    assert _kinds(folders[2], "2027-01-13_01") == ["departure"]


def test_a_service_stopped_with_a_session_open_leaves_it_stranded_for_the_next(tmp_path):
    folders = _folders(tmp_path)
    service = _made(folders)
    _step(service, _open())

    service.shutdown()

    assert _kinds(folders[2])[-2:] == ["return not recorded", "session ended"]
    assert [s.session_id for s in _made(folders).stranded] == ["2027-01-14_01"]


# --- runs -----------------------------------------------------------------------

VALUES = {
    "fix_acquisition": 4.0, "fix_hold": 0.3, "response_deadline": 0.6, "target_hold": 0.2,
    "fix_window": 2.0, "target_window": 3.0, "target_x": 10.0,
}
#: Starting values for `tasks/visual_search_training.py`, which declares no start for these.
SEARCH_VALUES = {
    "fix_acquisition": 4.0, "fix_hold": 0.3, "response_deadline": 0.6, "target_hold": 0.2,
    "fix_window": 2.0, "object_window": 1.0, "array_eccentricity": 8.0, "set_size": 4,
    "target_index": 0, "array_rotation": 0.0,
}
UNKNOWN = ("warnings", "pump calibration", "eye tracker")


def _start(**over) -> StartRun:
    fields = dict(by=BY, task=TASK, values=dict(VALUES), trials=3, acknowledged=UNKNOWN)
    fields.update(over)
    return StartRun(**fields)


def _runs(root, session_id="2027-01-14_01") -> list[dict]:
    path = root / session_id / "xcon" / "runs.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class _Script(Simulated):
    """A link whose `n`th drain also hands over `script[n]`: the service's own drains
    and a run's, at its boundaries, counted alike."""

    def __init__(self, script: dict) -> None:
        super().__init__()
        self.script, self.drains = script, 0

    def drain(self):
        self.drains += 1
        for command in self.script.get(self.drains, ()):
            self.queue(command)
        return super().drain()


def test_a_run_is_checked_or_started_only_between_the_runs_of_an_open_session(tmp_path):
    """With no session open there is no animal to run; once End session has been sent,
    the session waits for its animal's return, and no run starts in it."""
    service = _service(tmp_path)
    never = "no session is open, so no run starts; open a session first"
    ended = "the session has ended and waits for its animal's return, so no run starts"

    idle = _step(service, CheckRun(by=BY, task=TASK, values={}), _start())

    assert isinstance(idle, Idle)
    assert [(r.name, r.why) for r in idle.refusals] == [("check", never), ("start", never)]
    _step(service, _open())
    _step(service, _end(returned=None))

    waiting = _step(service, CheckRun(by=BY, task=TASK, values={}), _start())

    assert (waiting.phase, waiting.preflight, waiting.run_index) == ("awaiting_return", None, None)
    assert [(r.name, r.why) for r in waiting.refusals[-2:]] == [("check", ended), ("start", ended)]
    assert _runs(service.root) == [] and 4135 not in service.session.card.codes


def test_a_check_shows_the_runs_preflight_and_starts_nothing(tmp_path):
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))

    assert (frame.phase, frame.run_index) == ("between_runs", None)
    assert frame.preflight.task == TASK
    assert [(i.name, i.result) for i in frame.preflight.items] == [
        ("task checks", "pass"), ("reward sizes", "pass"), ("warnings", "unknown"),
        ("starting values", "pass"), ("bounded config", "pass"), ("out of cage", "pass"),
        ("pump calibration", "unknown"), ("eye tracker", "unknown"),
    ]
    assert _runs(service.root) == [] and service.session.card.codes == [4128], "nothing ran"


def test_a_task_the_checks_raise_on_fails_its_preflight_and_the_service_goes_on(tmp_path, monkeypatch):
    """Fix round 1 of Task 8: `check()` raising on an offered task (it did, XC-156; a stand-in
    raises `TypeError` now) went out of `step` uncaught, and `wlx taskd` ended with the animal
    out of its cage. It is the task checks item's fail now: shown by a check, refused on a
    start, and the next command served."""
    def unpack(*_args, **_kwargs):
        raise TypeError("cannot unpack non-iterable P object")

    monkeypatch.setattr(preflight, "check_task", unpack)
    service = _service(tmp_path)
    _step(service, _open())

    checked = _step(service, CheckRun(by=BY, task=TASK, values={}))
    started = _step(service, _start(task=TASK))
    ended = _step(service, _end())

    assert TASK in checked.offered_tasks
    items = {i.name: i for i in checked.preflight.items}
    assert items["task checks"].result == "fail" and "TypeError" in items["task checks"].said
    assert started.run_index is None and _runs(service.root) == []
    assert "pre-flight failed, so the run does not start: task checks: " in _refused(started)[-1]
    assert isinstance(ended, Idle) and _kinds(service.root)[-2:] == ["returned", "session ended"]


def test_the_reference_task_runs_in_a_chaired_session_once_its_head_warning_is_accepted(tmp_path):
    """Review Focus 5, revised; engine spec §20.1 (XC-277): the reference task needs a fixed head
    (the PI, 2026-10-11; the engine C1 plan's Appendix B, item 31), and in a chaired session that is
    a warning, not a refusal (the PI, 2026-10-11: "warnings are more appropriate most of the time
    ... the experimenter needs free control most of the time"). Its task checks pass and its
    warnings item asks, naming `head-not-fixed`; a start that does not accept it is refused, nothing
    strobed or written, and the session waits between runs; one that does starts, and
    `warnings.jsonl` records the warning with why. A head-fixed session is not warned."""
    chaired, fixed = _service(tmp_path / "chaired"), _service(tmp_path / "fixed")
    _step(chaired, _open(deployment="rig_chaired"))
    _step(fixed, _open())

    unaccepted = _step(chaired, _start(acknowledged=("pump calibration", "eye tracker")))
    codes = list(chaired.session.card.codes)
    started = _step(chaired, _start())
    plain = _step(fixed, _start())

    items = {i.name: i for i in unaccepted.preflight.items}
    assert items["task checks"].result == "pass"
    assert items["warnings"].result == "unknown" and "head-not-fixed" in items["warnings"].said
    assert "unknown item(s) nobody has acknowledged: warnings." in _refused(unaccepted)[-1]
    assert unaccepted.run_index is None and 4135 not in codes
    assert unaccepted.phase == "between_runs", "the session waits between runs"
    assert started.run_index == 0 and plain.run_index == 0
    warned = _jsonl(chaired.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")
    (head,) = [row for row in warned if row["code"] == "head-not-fixed"]
    assert head["how"] == "start" and "no head tracking" in head["detail"]
    assert "head-not-fixed" not in {
        row["code"] for row in _jsonl(fixed.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")}


def test_a_chaired_runs_head_warning_is_on_the_page_whole_before_it_is_accepted(tmp_path):
    """XC-353, from engine C1's final fix wave: on the default calibration the reference task's
    `head-not-fixed` came last in the `warnings` item, past its 500-character cut, so the page
    never showed why ("no head tracking") before a person accepted it. The item and the page's
    pre-flight panel now show every owed warning whole."""
    service = _service(tmp_path)
    _step(service, _open(deployment="rig_chaired"))

    checked = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))

    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert item.result == "unknown" and len(item.said) > NOTE_LIMIT
    head = item.said[item.said.index("head-not-fixed: "):]
    assert head.endswith("(engine spec §20.1)") and "no head tracking" in head
    panel = fragments(checked, view())["preflight"]
    assert "no head tracking, so" in panel and "(engine spec §20.1)" in panel


def test_a_task_with_a_state_nothing_reaches_runs_and_is_asked_nothing_about_it(tmp_path):
    """XC-352's A7 (the PI, 2026-10-11): dead code -- a state no transition reaches -- can never
    take effect, so it is a review note: `wlx check` shows it, and at the rig it neither fails the
    task checks nor joins the warnings a start accepts."""
    service = _service(tmp_path)
    text = fixture_text("fixation_detection")
    states = "    states=[\n"
    assert text.count(states) == 1
    (service.tasks / "orphaned.py").write_text(text.replace(
        states, states + '        State("orphan", go=[On(After(1.0), Outcome.NO_RESPONSE)]),\n'))
    _step(service, _open())

    started = _step(service, _start(task="orphaned.py"))

    items = {item["name"]: item for item in _runs(service.root)[0]["preflight"]}
    assert items["task checks"]["result"] == "pass"
    assert "unreachable-state" not in items["warnings"]["said"]
    assert started.run_index == 0


def test_a_direct_view_task_runs_in_the_stereoscope_once_its_setup_warning_is_accepted(tmp_path):
    """XC-352's A12 (the PI, 2026-10-11): a task written for direct view, whose stimuli the
    stereoscope's ±12° mask can show, runs there: its task checks pass, its warnings item asks
    for `wrong-setup` with what the stereoscope changes, and a start accepting it runs, recording
    it in `warnings.jsonl`."""
    service = _service(tmp_path)
    text = fixture_text("fixation_detection")
    for axis, start in (("x", "10.0"), ("y", "0.0")):
        wide = f'Param("target_{axis}", unit="deg", start={start})'
        assert text.count(wide) == 1
        text = text.replace(wide, f'Param("target_{axis}", unit="deg", low=-10.0, high=10.0, start={start})')
    (service.tasks / "narrow.py").write_text(text)
    _step(service, _open(view="stereoscope"))

    checked = _step(service, CheckRun(by=BY, task="narrow.py", values=dict(VALUES)))
    started = _step(service, _start(task="narrow.py"))

    items = {i.name: i for i in checked.preflight.items}
    assert items["task checks"].result == "pass"
    assert items["warnings"].result == "unknown"
    assert "wrong-setup: the task is written for 'direct'" in items["warnings"].said
    assert started.run_index == 0
    warned = _jsonl(service.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")
    assert [row["how"] for row in warned if row["code"] == "wrong-setup"] == ["start"]


def test_the_search_task_runs_on_the_default_and_records_the_light_the_panel_shows(tmp_path):
    """XC-352's A19 and A20 (the PI, 2026-10-11): the search task's isoluminant red and green,
    just outside the sRGB standard's gamut, are warnings, not refusals; once accepted the run
    starts, and `warnings.jsonl` records each color asked for beside the light the panel shows."""
    service = _service(tmp_path)
    shutil.copy("tasks/visual_search.py", service.tasks)
    _step(service, _open())

    checked = _step(service, CheckRun(by=BY, task="visual_search.py", values=dict(SEARCH_VALUES)))
    started = _step(service, _start(task="visual_search.py", values=dict(SEARCH_VALUES)))

    items = {i.name: i for i in checked.preflight.items}
    assert items["task checks"].result == "pass" and items["warnings"].result == "unknown"
    assert started.run_index == 0
    rows = _jsonl(service.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")
    # One warning naming each color asked for and the light the panel shows, each light once
    # (the warnings-over-refusals review's M8): the search task's red and green.
    (clipped,) = [r["detail"] for r in rows if r["code"] == "unrealizable-color"]
    assert clipped.count(" ask for DKL(") == 2 and clipped.count("so the panel shows x=") == 2
    # No limit with no reason is said any more (`unexplained-limit`; the console settings plan's
    # Task 5 gave each bound its reason or took it away).
    assert len(items["warnings"].said) < 3_000, (
        "5,392 with one per light and per isoluminant color")


#: **The calibration's own reward entry's line** in the reference bounds (the eye-calibration
#: block's design §11), as `_folders` copies it.
CALIBRATION_LINE = '        "reward_calibration": Ceiling(value=0.025, maximum=10.0, unit="mL"),\n'


def test_a_bounds_file_without_the_entry_refuses_a_calibration_and_not_a_task(tmp_path):
    """The design's §11, the block's one refusal: an animal's bounds file without
    `reward_calibration` refuses a calibration run before it starts -- its `reward sizes` item
    fails, naming the file and the line to add, half its `reward_correct` with the same maximum,
    never the full reward -- with no word strobed and nothing delivered; and the visual search,
    which pays through `reward_correct`, starts in the same session."""
    service = _service(tmp_path)
    bounds = service.subjects / "testmonk" / "bounds.py"
    assert bounds.read_text().count(CALIBRATION_LINE) == 1
    bounds.write_text(bounds.read_text().replace(CALIBRATION_LINE, ""))
    for task in ("calibration.py", "visual_search.py"):
        shutil.copy(f"tasks/{task}", service.tasks)
    _step(service, _open())
    codes = list(service.session.card.codes)

    refused = _step(service, _start(task="calibration.py",
                                    values={"target_x": 0.0, "target_y": 0.0}))

    assert refused.run_index is None and refused.preflight is not None, "the calibration started"
    item = {i.name: i for i in refused.preflight.items}["reward sizes"]
    line = '"reward_calibration": Ceiling(value=0.025, maximum=10, unit="mL"),'
    assert item.result == "fail"
    assert "subjects/testmonk/bounds.py" in item.said and line in item.said
    assert "pre-flight failed, so the run does not start: reward sizes: " in _refused(refused)[-1]
    assert (refused.phase, refused.run_index) == ("between_runs", None)
    assert service.session.card.codes == codes, "no word strobed"
    assert service.session.pump.delivered == [] and _runs(service.root) == []

    started = _step(service, _start(task="visual_search.py", values=dict(SEARCH_VALUES)))

    assert started.run_index == 0
    (start, _) = _runs(service.root)
    items = {row["name"]: row for row in start["preflight"]}
    assert items["reward sizes"]["result"] == "pass"


def test_a_calibration_lacking_its_own_entry_is_told_the_line_it_starts_from(tmp_path):
    """`preflight.reward_sizes`, by itself: `missing_sizes`' own result and sentence, and for a
    calibration without `reward_calibration` the line it starts from, half its `reward_correct` at
    the same maximum (the PI, 2026-12-13, W1); none where there is no `reward_correct` to halve, nor
    for another task's missing size."""
    from wl_xcon.bounds import Bounds, Ceiling
    from wl_xcon.cli import _load_task

    calibration = _load_task(Path("tasks/calibration.py"))
    search = _load_task(Path("tasks/visual_search.py"))
    where = str(tmp_path / "bounds.py")
    correct = {"reward_correct": Ceiling(value=0.2, maximum=0.5, unit="mL")}
    own = {"reward_calibration": Ceiling(value=0.1, maximum=0.5, unit="mL")}
    line = '"reward_calibration": Ceiling(value=0.1, maximum=0.5, unit="mL"),'

    def items(task, ceilings):
        bounds = Bounds(subject="testmonk", ceilings=ceilings)
        return (preflight.reward_sizes(task, bounds, where),
                preflight.missing_sizes(task, bounds, where))

    passed, plain = items(calibration, {**correct, **own})
    assert passed == plain and (passed.name, passed.result) == ("reward sizes", "pass")
    failed, plain = items(calibration, correct)
    assert failed.result == plain.result == "fail"
    assert failed.said.startswith(plain.said) and failed.said.endswith(line)
    assert where in failed.said
    bare, plain = items(calibration, {})
    assert bare == plain and bare.result == "fail"
    other, plain = items(search, own)
    assert other == plain and other.result == "fail"


def _narrow(service) -> str:
    """`fixation_detection`, its target held to ±10° so the stereoscope's ±12° mask shows it."""
    text = fixture_text("fixation_detection")
    for axis, start in (("x", "10.0"), ("y", "0.0")):
        wide = f'Param("target_{axis}", unit="deg", start={start})'
        assert text.count(wide) == 1
        text = text.replace(wide, f'Param("target_{axis}", unit="deg", low=-10.0, high=10.0, start={start})')
    (service.tasks / "narrow.py").write_text(text)
    return "narrow.py"


@pytest.mark.parametrize(("view", "eyes"), [("direct", ["both"]),
                                           ("stereoscope", ["left", "right"])])
def test_a_service_runs_frames_draw_this_rigs_panel(tmp_path, view, eyes):
    """**The setting drawings' description, the path whole** (the setting drawings plan's Task 6):
    `Service._build` gives the session this rig's viewports (`viewport.viewports` of the rig file
    and the setup's geometry), so a run's frames carry a description whose screen is this rig's
    panel, each eye's through the stereoscope -- not the empty screen of a spec built in code."""
    from wl_xcon.viewport import viewports

    service = _service(tmp_path)
    task = TASK if view == "direct" else _narrow(service)
    _step(service, _open(view=view))
    _step(service, CheckRun(by=BY, task=task, values=dict(VALUES)))
    _step(service, _start(task=task))

    session = service.session
    assert session.spec.viewports == viewports(RIG, session.spec.geometry)
    described = [frame.drawings for frame in service.link.published
                 if isinstance(frame, Telemetry) and frame.run_index == 0
                 and frame.drawings is not None]
    assert described, "no frame of the run carried its description"
    shown = described[-1]["screen"]["viewports"]
    assert [vp["eye"] for vp in shown] == eyes
    assert [vp["distance_cm"] for vp in shown] == [
        vp.distance_cm for vp in session.spec.viewports]


@pytest.mark.parametrize(("settings", "code"), [
    (None, "nominal half-IPD"),
    ("SubjectSettings(subject='B', half_ipd_cm=1.7)", "another animal's settings"),
    ("SubjectSettings(subject='testmonk', half_ipd_cm=2.0)", "half-IPD outside the optics"),
], ids=["no settings file", "another animal's", "outside the drawn optics"])
def test_a_stereoscope_session_runs_on_its_settings_warnings_once_they_are_accepted(
    tmp_path, settings, code
):
    """XC-352's C6, C7 and C8 (the PI, 2026-10-11): an animal with no settings file runs on the
    nominal half-IPD, recorded as nominal; another animal's settings, and a half-IPD outside the
    drawn optics, run as given. Each is a warning in the run's pre-flight, and the run starts once
    it is accepted, `warnings.jsonl` recording it; until then each refused the open."""
    service = _service(tmp_path)
    found = service.subjects / "testmonk" / "settings.py"
    if settings is None:
        found.unlink()
    else:
        found.write_text(f"from wl_xcon.geometry import SubjectSettings\nSETTINGS = {settings}\n")
    task = _narrow(service)
    _step(service, _open(view="stereoscope"))

    checked = _step(service, CheckRun(by=BY, task=task, values=dict(VALUES)))
    started = _step(service, _start(task=task))

    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert item.result == "unknown" and f"{code}: " in item.said
    assert started.run_index == 0
    folder = service.root / "2027-01-14_01" / "xcon"
    assert [r["how"] for r in _jsonl(folder / "warnings.jsonl") if r["code"] == code] == ["start"]
    setup = json.loads((folder / "config.json").read_text())["setup"]
    assert setup["half_ipd_nominal"] is (settings is None)
    assert setup["half_ipd_cm"] == {"nominal half-IPD": 1.6, "another animal's settings": 1.7,
                                    "half-IPD outside the optics": 2.0}[code]



# --- an animal's names (the rig readings design §4) ------------------------------------------


def _warned(frame) -> str:
    """A check's warnings item, as its pre-flight says it."""
    return {i.name: i for i in frame.preflight.items}["warnings"].said


def _codes(session) -> list[str]:
    """The setup's warnings but `display-none`, which build E's `warnlist.of_display` gives every
    open that is no demo on the no-op display these services run (`wlx taskd`'s default), and
    which its own tests above hold: what is left is what an animal's names gave."""
    return [entry.code for entry in session.spec.setup_warnings
            if entry.code != warnlist.DISPLAY_NONE]


def test_an_open_animal_with_a_bad_id_is_asked_to_accept_it_at_its_first_run(tmp_path):
    """The path, not the piece: an animal whose folder, `ZiggyStardust/`, gives no animal ID opens
    (warnings, never refusals; `Service._open` is welfare-listed and unchanged), and its first
    run's pre-flight lists `animal ID` until a start accepts it, which `warnings.jsonl` records;
    the next run's asks nothing about it."""
    service = _service(tmp_path, animals=("ZiggyStardust",))

    opened = _step(service, _open(animal="ZiggyStardust"))
    checked = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    unaccepted = _step(service, _start(acknowledged=("pump calibration", "eye tracker")))
    started = _step(service, _start())
    _run_to_its_end(service)
    again = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))

    assert opened.phase == "between_runs" and _codes(service.session) == [warnlist.ANIMAL_ID]
    assert ("animal ID: the folder 'ZiggyStardust' gives the animal ID 'ziggystardust'"
            in _warned(checked))
    assert "nobody has acknowledged: warnings." in _refused(unaccepted)[-1]
    assert unaccepted.run_index is None and started.run_index == 0
    folder = service.root / "2027-01-14_01" / "xcon"
    (row,) = [r for r in _jsonl(folder / "warnings.jsonl") if r["code"] == warnlist.ANIMAL_ID]
    assert row["how"] == "start" and "subject_unrepresentable" in row["detail"]
    assert "animal ID" not in _warned(again)
    # Folders and records keep the folder's name (the design §4.1).
    assert json.loads((folder / "config.json").read_text())["subject"] == "ZiggyStardust"


def _case_sensitive(path: Path) -> bool:
    """Whether two folders whose names differ only in case can stand side by side under `path`:
    Linux's, CI's, yes; a Mac's APFS, by default, no."""
    probe = path / "case-probe"
    probe.mkdir()
    try:
        return not (path / "CASE-PROBE").exists()
    finally:
        probe.rmdir()


def test_two_folders_with_one_id_warn_at_either_animals_first_run(tmp_path, monkeypatch):
    """`Ab1/` and `ab1/` both give the animal ID `ab1`, which wl.works matches exactly and
    wl-preproc's database compares without regard to case: each animal's first run asks
    `animal ID shared`, naming the other folder. **On a file system that folds case** (a Mac's, by
    default) the two cannot stand side by side, so the case cannot arise there: one folder stands
    in for both, its bounds naming the folder it is read through, and `--subjects`' listing is the
    one a case-sensitive host gives."""
    subjects = tmp_path / "subjects"
    subjects.mkdir()
    sensitive = _case_sensitive(subjects)
    (tmp_path / "rest").mkdir()
    folders = _folders(tmp_path / "rest", animals=())
    for animal in ("Ab1", "ab1") if sensitive else ("Ab1",):
        (subjects / animal).mkdir()
        (subjects / animal / "bounds.py").write_text(EIGHT_HOURS.read_text().replace(
            'subject="testmonk"', 'subject=__import__("pathlib").Path(__file__).parent.name'))
    service = _made((subjects, *folders[1:]))
    if not sensitive:
        monkeypatch.setattr(service, "_animals", lambda: ("Ab1", "ab1"))
    assert service._animals() == ("Ab1", "ab1")

    _step(service, _open(animal="Ab1"))
    first = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    _step(service, _end())
    _step(service, _open(animal="ab1"))
    second = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))

    # Each names itself first, then the other.
    assert ("animal ID shared: the folders 'Ab1' and 'ab1' under --subjects all give the animal "
            "ID 'ab1'") in _warned(first)
    assert ("animal ID shared: the folders 'ab1' and 'Ab1' under --subjects all give the animal "
            "ID 'ab1'") in _warned(second)
    assert _codes(service.session) == [warnlist.ANIMAL_ID_SHARED]


def test_the_nickname_reaches_the_session(tmp_path):
    service = _service(tmp_path, animals=("Ziggy", "nala"))
    (service.subjects / "Ziggy" / "nickname.txt").write_text("  Ziggy Stardust\n", encoding="utf-8")

    _step(service, _open(animal="Ziggy"))

    assert service.session.spec.nickname == "Ziggy Stardust"
    assert _codes(service.session) == [], "Ziggy gives the ID ziggy, and its Nickname is used"
    assert service._nicknames(("Ziggy", "nala")) == (("Ziggy", "Ziggy Stardust"),)
    assert service._nicknames(("nala", "Ziggy")) == (("Ziggy", "Ziggy Stardust"),)
    assert service._nicknames(()) == ()


def test_a_demo_and_the_test_monkey_are_never_asked_about_an_id(tmp_path):
    """No ID warning for a demo, or for `testmonk` in any session (the design §4, the planner's
    call): its folder, 9 characters, can be no ID, and a warning every simulation asks for would
    teach people to accept it unread. A demo built for another animal, which `_open` refuses before
    it is built, is held to the same rule where it is built."""
    folders = _folders(tmp_path, animals=("testmonk", "ZiggyStardust"))
    (folders[0] / "testmonk" / "nickname.txt").write_bytes(b"\xff")
    live = _made(folders)
    _step(live, _open())
    assert _codes(live.session) == []

    subjects, tasks, root = folders
    demos = tmp_path / "demos"
    service = Service(
        rig=RIG, rig_path=RIG_FILE, subjects=subjects, tasks=tasks,
        allocation=_load_allocation(Path(ALLOCATION)), allocation_path=ALLOCATION,
        root=tmp_path / "other", link=Simulated(), seed=lambda: 7, wall_clock=_Wall(),
        demo_root=demos,
    )
    (tmp_path / "other").mkdir()
    _step(service, _open(session_id="demo-20270114-1200", demo=True))
    assert service.session is not None and service.session.spec.demo is not None
    assert _codes(service.session) == []
    _step(service, _end())

    built = service._session_for(
        _open(session_id="demo-20270114-1201", demo=True, animal="ZiggyStardust"), demo=True)
    assert _codes(built) == []
    assert _codes(service._session_for(
        _open(animal="ZiggyStardust"))) == [warnlist.ANIMAL_ID]


_BAD_NICKNAMES = {
    "not UTF-8": (lambda path: path.write_bytes(b"\xff\xfe"), "the file is not UTF-8 text"),
    "a folder": (lambda path: path.mkdir(), "nickname.txt is a folder, not a file"),
    "unreadable": (lambda path: (path.write_text("Ziggy"), path.chmod(0o000)),
                   "nickname.txt could not be read: permission denied"),
    "huge": (lambda path: path.write_bytes(b"a" * 1_000_000),
             "the file is 1000000 bytes, past the 4096 read of it"),
}


@pytest.mark.parametrize("bad", list(_BAD_NICKNAMES))
def test_a_bad_nickname_file_never_stops_a_listing_or_an_open(tmp_path, bad):
    """Review Focus 1: a Nickname file that is not UTF-8, a folder, unreadable or huge. The idle
    frame still offers the animal and leaves its Nickname out, an open still opens, and the first
    run's pre-flight lists `nickname not used`, saying why."""
    if bad == "unreadable" and os.geteuid() == 0:
        pytest.skip("root reads a file whatever its mode")
    service = _service(tmp_path, animals=("Ziggy",))
    path = service.subjects / "Ziggy" / "nickname.txt"
    make, why = _BAD_NICKNAMES[bad]
    make(path)
    try:
        idle = _step(service)
        nicknames = service._nicknames(idle.animals)
        opened = _step(service, _open(animal="Ziggy"))
        checked = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    finally:
        if path.exists() and not path.is_dir():
            path.chmod(0o600)

    assert idle.animals == ("Ziggy",) and nicknames == ()
    assert opened.phase == "between_runs" and service.session.spec.nickname is None
    assert _codes(service.session) == [warnlist.NICKNAME_NOT_USED]
    assert (f"nickname not used: nickname.txt in the folder 'Ziggy' is not used, so the console "
            f"names the animal by its ID alone: {why}") in _warned(checked)


def test_a_subjects_folder_that_will_not_list_never_stops_an_open(tmp_path, monkeypatch):
    """`Service._build` lists `--subjects` for `animal ID shared`; a listing the system refuses is
    no reason to refuse an open it can build, and the animal's own ID is still asked about."""
    service = _service(tmp_path, animals=("ZiggyStardust",))

    def refusing():
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(service, "_animals", refusing)
    opened = _step(service, _open(animal="ZiggyStardust"))

    assert opened.phase == "between_runs" and _codes(service.session) == [warnlist.ANIMAL_ID]


def test_a_resumed_session_is_not_asked_an_accepted_id_warning_again(tmp_path):
    """Review Focus 4: `animal ID`, accepted at the first run before the process stopped, comes
    back with the resumed session (`resume.read`), so its next run does not ask it again, though the
    resume builds it again; and a Nickname changed meanwhile is the one the resumed session has."""
    folders = _folders(tmp_path, animals=("ZiggyStardust",))
    (folders[0] / "ZiggyStardust" / "nickname.txt").write_text("Ziggy", encoding="utf-8")
    first = _made(folders)
    _step(first, _open(animal="ZiggyStardust"))
    assert "animal ID: " in _warned(_step(first, CheckRun(by=BY, task=TASK, values=dict(VALUES))))
    _step(first, _start())
    _run_to_its_end(first)
    assert first.session.spec.nickname == "Ziggy"
    # the process stops; the Nickname is changed before `wlx taskd` starts again
    (folders[0] / "ZiggyStardust" / "nickname.txt").write_text("Ziggy Stardust", encoding="utf-8")
    second = _made(folders)

    resumed = _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))
    checked = _step(second, CheckRun(by=BY, task=TASK, values=dict(VALUES)))

    assert resumed.phase == "between_runs"
    assert _codes(second.session) == [warnlist.ANIMAL_ID], "built again by the resume"
    assert "animal ID" not in _warned(checked), "and accepted before the process stopped"
    assert second.session.spec.nickname == "Ziggy Stardust"


# --- schema 24 (the rig readings build): the Nicknames, the departure and a stranded demo ---------


def test_the_idle_frame_carries_the_offered_animals_nicknames(tmp_path):
    """The design §4.2, §6: every idle frame names each offered animal's Nickname (`Idle.nicknames`,
    `Service._nicknames`), read once per housekeeping pass, so the next pass has a Nickname changed
    meanwhile; one with none or with a file not used is left out, and so is a folder the frame
    does not offer. An open's frames carry the session's Nickname and its departure, as recorded."""
    from wl_xcon.link import decode, encode

    service = _service(tmp_path, animals=("Ziggy", "bowie", "nala"))
    (service.subjects / "Ziggy" / "nickname.txt").write_text("  Ziggy Stardust\n", encoding="utf-8")
    (service.subjects / "bowie" / "nickname.txt").write_bytes(b"\xff")
    (service.subjects / "ghost").mkdir()
    (service.subjects / "ghost" / "nickname.txt").write_text("Ghost", encoding="utf-8")

    first = _step(service)
    assert isinstance(first, Idle) and first.animals == ("Ziggy", "bowie", "nala")
    assert first.nicknames == (("Ziggy", "Ziggy Stardust"),)
    assert decode(encode(first)) == first

    (service.subjects / "Ziggy" / "nickname.txt").unlink()
    (service.subjects / "nala" / "nickname.txt").write_text("Nala", encoding="utf-8")
    assert _step(service).nicknames == (("nala", "Nala"),)

    (service.subjects / "Ziggy" / "nickname.txt").write_text("Ziggy Stardust", encoding="utf-8")
    opened = _step(service, _open(animal="Ziggy"))
    assert isinstance(opened, Telemetry) and opened.nickname == "Ziggy Stardust"
    assert opened.left_cage_at == service.session.welfare.left_cage_wall_at is not None
    assert decode(encode(opened)) == opened


def _service_with(folders, **over) -> Service:
    """`_made`'s service with `over` passed on: a demo service (`demo_service`), or a rig's
    demo folder (`demo_root`); a rig service's opens take their number from a box (`_sync`)."""
    subjects, tasks, root = folders
    if not over.get("demo_service"):
        over.setdefault("sync_box", _sync.box(root))
    return Service(
        rig=RIG, rig_path=RIG_FILE, subjects=subjects, tasks=tasks,
        allocation=_load_allocation(Path(ALLOCATION)), allocation_path=ALLOCATION,
        root=root, link=Simulated(), seed=lambda: 7, wall_clock=_Wall(), **over,
    )


def test_a_stranded_demo_is_marked_a_demo_wherever_it_was_found(tmp_path):
    """The design §3, §6 (`Stranded.demo`): a demo stranded under a demo service's `--root`, one in
    a rig service's `--demo-root`, and one `Service._resume` finds a demo's only as it reads its
    record are each a demo's on the published idle frame, so `/health` never names its animal or its
    departure; a real session left in `--demo-root`, and one under `--root`, are not."""
    from wl_xcon.link import decode, encode
    from wl_xcon.service import DEMO_UNRESUMED, demo_folder

    # A demo service's own root (`_demos_marked`).
    subjects, root = demo_folder(tmp_path / "demo")
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    shutil.copy(f"tasks/{TASK}", tasks / TASK)
    first = _service_with((subjects, tasks, root), demo_service=True)
    # A demo service's every open is a demo, whose number is its own.
    _step(first, _open(session_id="2027-01-14_01"))
    first.shutdown()
    again = _service_with((subjects, tasks, root), demo_service=True)
    frame = _step(again)
    assert [(s.session_id, s.why, s.demo_folder, s.demo) for s in frame.stranded] == [
        ("2027-01-14_01", DEMO_UNRESUMED, False, True)]
    assert decode(encode(frame)).stranded[0].demo is True
    # Found unmarked, then read as a demo's by a resume (`Service._resume`): marked there too.
    again.stranded = stranded.find(again.root)
    assert [s.demo for s in again.stranded] == [False]
    _step(again, ResumeSession(by=BY, session_id="2027-01-14_01"))
    assert [(s.why, s.demo) for s in _step(again).stranded] == [(DEMO_UNRESUMED, True)]

    # A rig service's demo folder (`_demo_folder_split`).
    folders = _folders(tmp_path / "rig")
    demos = tmp_path / "rig" / "demos"
    rig = _service_with(folders, demo_root=demos)
    _step(rig, _open(session_id="demo-20270114-1200", demo=True))
    rig.shutdown()
    frame = _step(_service_with(folders, demo_root=demos))
    assert [(s.session_id, s.demo_folder, s.demo) for s in frame.stranded] == [
        ("demo-20270114-1200", True, True)]

    # A real session left in a folder now named as `--demo-root`, and one under `--root`.
    old = _folders(tmp_path / "old")
    real = _service_with(old)
    _step(real, _open())
    real.shutdown()
    new = _folders(tmp_path / "new")
    _strand(new[2])
    frame = _step(_service_with(new, demo_root=old[2]))
    assert sorted((s.session_id, s.demo_folder, s.demo) for s in frame.stranded) == [
        ("2027-01-13_01", False, False), ("2027-01-14_01", False, False)]


def test_a_starting_value_outside_its_range_starts_with_a_warning_unless_it_breaks_the_run(tmp_path):
    """XC-352's D2 (the PI, 2026-10-11: "re-run the load-time checks with the range widened to the
    new value; accept with a warning that the task was not designed for it if nothing breaks;
    refuse only what would break the run"). **Since the console settings plan's Task 4 every
    declared bound is hard** (the PI, 2026-11-16, "Hard limits only where impossible"), and since
    its Task 5 the reference task declares only the bounds that stand: a luminance of 90, past the
    PI's 80 cd/m2 (COL-29), fails the starting values as past the limit, saying why, and a target
    at 40°, which no declared range holds now, fails as laid out off direct view's screen
    (`preflight.laid_out`); neither run starts. A fixation window of 7°, which the builder's 5°
    refused, starts, its layout judged at the run's values."""
    service = _service(tmp_path)
    _step(service, _open())

    off = _step(service, _start(values={**VALUES, "target_x": 40.0}))
    wide = _step(service, CheckRun(by=BY, task=TASK, values={**VALUES, "fix_luminance": 90.0}))
    refused = _step(service, _start(values={**VALUES, "fix_luminance": 90.0}))
    started = _step(service, _start(values={**VALUES, "fix_window": 7.0}))

    assert off.run_index is None and refused.run_index is None
    assert "starting values: stimulus-off-screen: " in _refused(off)[-1]
    items = {i.name: i for i in wide.preflight.items}
    assert items["starting values"].result == "fail"
    assert items["starting values"].said.startswith(
        "past-limit: 'fix_luminance' at 90 cd/m2 is above its 80: white on the default "
        "calibration, the published sRGB 80 cd/m² (COL-29)")
    assert started.run_index == 0
    rows = _jsonl(service.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")
    assert not [r for r in rows if r["code"] in ("outside-range", "past-limit")]


def test_a_task_whose_declarations_are_malformed_fails_its_preflight_and_the_service_goes_on(
    tmp_path,
):
    """The b3a-1 final review, Important 1: a bound typed as text passes `check()`, and
    the starting values' comparison with it raised out of `step` -- `wlx taskd` recorded
    "return not recorded" and ended, mid-session, on an ordinary check. It is the
    starting values item's fail now, and the session stays open between runs."""
    service = _service(tmp_path)
    malformed_task(service.tasks)
    _step(service, _open())

    checked = _step(service, CheckRun(by=BY, task="malformed.py", values={"fix_hold": 0.3}))
    started = _step(service, _start(task="malformed.py", values={"fix_hold": 0.3}))
    codes = list(service.session.card.codes)
    ended = _step(service, _end())

    items = {i.name: i for i in checked.preflight.items}
    assert items["task checks"].result == "pass", "check() does not compare a bound"
    assert items["starting values"].result == "fail"
    assert "'fix_hold' could not be checked against its declaration: TypeError" in (
        items["starting values"].said
    )
    assert (started.phase, started.run_index) == ("between_runs", None)
    assert _runs(service.root) == [] and codes == [4128], "nothing ran"
    assert "pre-flight failed, so the run does not start: starting values: " in (
        _refused(started)[-1]
    )
    assert isinstance(ended, Idle) and _kinds(service.root)[-2:] == ["returned", "session ended"]


#: What a check of the reference task shows, item by item, when nothing raises.
CHECKED = {
    "task checks": "pass", "reward sizes": "pass", "warnings": "unknown", "starting values": "pass",
    "bounded config": "pass", "out of cage": "pass", "pump calibration": "unknown",
    "eye tracker": "unknown",
}


@pytest.mark.parametrize(
    ("builder", "names"),
    [
        ("task", ("task checks",)),
        # The reward structure's §8, item 10: the sizes its task pays that the animal lacks.
        ("reward_sizes", ("reward sizes",)),
        ("warnings", ("warnings",)),
        ("values", ("starting values",)),
        ("files", ("bounded config",)),
        ("out_of_cage", ("out of cage",)),
        ("unmeasured", ("pump calibration", "eye tracker")),
    ],
)
def test_an_item_whose_check_raises_fails_by_its_name_and_the_service_goes_on(
    tmp_path, monkeypatch, builder, names
):
    """The b3a-1 final review's ruling: whatever raises while one item is built -- today's
    items or one a later change adds -- is that item's fail, under its own name, so a
    check or a start never ends `wlx taskd` through its pre-flight. The out-of-cage item
    keeps its name when its own check raises, so the gate sees it and blocks on the
    fail, never on its absence. The other items still show."""
    service = _service(tmp_path)
    _step(service, _open())

    def broken(*_args, **_kwargs):
        raise RuntimeError("broken on purpose")

    monkeypatch.setattr(preflight, builder, broken)

    checked = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    started = _step(service, _start())
    ended = _step(service, _end())

    shown = {i.name: i for i in checked.preflight.items}
    # A task that did not load pays no size anyone knows of, so none is asked about: the task
    # checks item's fail says why the run does not start (the reward structure's ruling F37).
    expected = [name for name in CHECKED if not (builder == "task" and name == "reward sizes")]
    assert list(shown) == expected, "every item shows, in its place"
    for name in names:
        assert shown[name].result == "fail"
        assert "RuntimeError: broken on purpose" in shown[name].said
    for name, result in CHECKED.items():
        if name not in names and not (builder == "task" and name in ("starting values", "warnings",
                                                                       "reward sizes")):
            assert shown[name].result == result, name
    assert (started.phase, started.run_index) == ("between_runs", None)
    assert f"pre-flight failed, so the run does not start: {names[0]}: " in _refused(started)[-1]
    assert _runs(service.root) == []
    assert isinstance(ended, Idle) and _kinds(service.root)[-2:] == ["returned", "session ended"]


#: A file that raises, as it loads, a fault whose own `str()` raises one it cannot say either:
#: `preflight`'s own sentence for what a task file or a `bounds.py` raised then raises that out
#: of the item's check, and `_unfinished` is what says it (XC-291).
_UNSAYABLE_FILE = '''\
class Unsayable(Exception):
    def __str__(self):
        raise Unsayable()


raise Unsayable()
'''


@pytest.mark.parametrize("where", ["task file", "bounds.py", "an item's check"])
def test_an_item_whose_check_raises_a_fault_that_cannot_be_said_fails_by_its_type_and_the_service_goes_on(
    tmp_path, monkeypatch, where
):
    """XC-291: `_unfinished` said an item's fault outside the pre-flight's containment, so one
    whose own `str()` raises stopped `wlx taskd` with the animal out, on a check or a start. It
    is said by its type (`_said`): the item fails under its own name, a start is refused, and
    the return is taken. From a task file, from an animal's `bounds.py`, and from any item's
    check."""
    service = _service(tmp_path)
    _step(service, _open())
    if where == "task file":
        (service.tasks / TASK).write_text(_UNSAYABLE_FILE)
        names, said = ("task checks",), "Unsayable"
    elif where == "bounds.py":
        (service.subjects / "testmonk" / "bounds.py").write_text(_UNSAYABLE_FILE)
        names, said = ("bounded config",), "Unsayable"
    else:
        def broken(*_args, **_kwargs):
            raise _Unsayable

        monkeypatch.setattr(preflight, "unmeasured", broken)
        names, said = ("pump calibration", "eye tracker"), "_Unsayable"

    checked = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    started = _step(service, _start())
    ended = _step(service, _end())

    shown = {i.name: i for i in checked.preflight.items}
    # As above: a task file that did not load is asked no size.
    expected = [name for name in CHECKED if not (where == "task file" and name == "reward sizes")]
    assert list(shown) == expected, "every item shows, in its place"
    for name in names:
        assert (shown[name].result, shown[name].said) == (
            "fail", f"this item's check did not finish: {said}",
        )
    assert (started.phase, started.run_index) == ("between_runs", None)
    assert f"pre-flight failed, so the run does not start: {names[0]}: " in _refused(started)[-1]
    assert _runs(service.root) == []
    assert isinstance(ended, Idle) and _kinds(service.root)[-2:] == ["returned", "session ended"]


def test_a_run_whose_unknowns_nobody_acknowledged_does_not_start(tmp_path):
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, _start(acknowledged=("pump calibration", "warnings")))

    assert frame.run_index is None and _runs(service.root) == []
    assert "nobody has acknowledged: eye tracker" in _refused(frame)[-1]
    assert frame.preflight is not None, "the pre-flight stays on the frame to acknowledge"


def test_an_acknowledged_run_starts_records_who_acknowledged_what_and_ends_between_runs(tmp_path):
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, _start())

    assert (frame.phase, frame.run_index, frame.stop_kind) == ("between_runs", 0, "completed")
    start, end = _runs(service.root)
    assert {r["name"]: r["acknowledged_by"] for r in start["preflight"]} == {
        "task checks": None, "reward sizes": None, "warnings": BY_MAP, "starting values": None,
        "bounded config": None, "out of cage": None, "pump calibration": BY_MAP,
        "eye tracker": BY_MAP,
    }
    assert (start["by"], start["seed"], start["trials"]) == (BY_MAP, 7, 3)
    assert "unplanned" not in start, "retired by the PI, 2026-10-01 (P4d-2b spec §4.0)"
    assert end["stop_kind"] == "completed"
    codes = service.session.card.codes
    # The run's one block opens after `RUN_START` and wl-preproc's run escape -- 0x8006,
    # run 1, task code 0, checksum (XC-205) -- with `BLOCK_START` (0x8002), block 1, task
    # code 0, checksum; it closes with `BLOCK_END` (3), then wl-preproc's `RUN_END` marker
    # (4), before `RUN_END` (session-levels spec §4).
    assert codes[:11] == [4128, 4135, 0x8006, 1, 0, 0x8007, 0x8002, 1, 0, 0x8003, 32]
    assert codes[-4:] == [33, 3, 4, 4136] and 4129 not in codes


@pytest.mark.parametrize(
    ("over", "item"),
    [
        # Off the screen: a starting value outside its range that breaks the run (XC-352's D2).
        ({"values": {**VALUES, "target_x": 40.0}}, "starting values"),
        ({"values": {**VALUES, "no_such": 1.0}}, "starting values"),
        ({"task": "empty.py"}, "task checks"),
    ],
)
def test_a_run_with_a_failing_item_does_not_start_even_acknowledged(tmp_path, over, item):
    service = _service(tmp_path)
    (service.tasks / "empty.py").write_text("x = 1\n")
    _step(service, _open())

    frame = _step(service, _start(**over))

    assert frame.run_index is None
    assert f"pre-flight failed, so the run does not start: {item}" in _refused(frame)[-1]


# --- warnings, once a session (engine build B; welfare items 2 and 3) -------------------


def test_the_unknowns_are_acknowledged_once_a_session(tmp_path):
    service = _service(tmp_path)
    _step(service, _open())
    _step(service, _start())

    _step(service, _start(acknowledged=()))

    starts = [r for r in _runs(service.root) if r["event"] == "start"]
    assert len(starts) == 2
    second = {row["name"]: row for row in starts[1]["preflight"]}
    for name in ("pump calibration", "eye tracker"):
        assert (second[name]["acknowledged_by"], second[name]["carried"]) == (BY_MAP, True), name
    assert second["warnings"]["result"] == "pass"
    rows = _jsonl(service.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")
    # `display-none` first: the setup's warning of a session on the no-op display, `wlx taskd`'s
    # default (build E's Task 7 follow-up).
    assert [(r["code"], r["run"]) for r in rows if r["how"] == "start"] == [
        ("display-none", 0), ("contrast-on-default", 0), ("pump calibration", 0),
        ("eye tracker", 0)]


def test_a_recording_session_on_the_default_runs_once_its_warnings_are_accepted(tmp_path):
    """COL-02, revised (the PI, 2026-10-11, XC-352's A21: "a warning in recording too"; the record
    names the default): a recording session's run of the reference task, on the default
    calibration, asks to accept `contrast-on-default` and starts once it is accepted; its
    config.json names the default."""
    service = _service(tmp_path)
    _step(service, _open(session_kind="recording"))

    asked = _step(service, _start(acknowledged=("pump calibration", "eye tracker")))
    started = _step(service, _start())

    item = {i.name: i for i in asked.preflight.items}["warnings"]
    assert item.result == "unknown" and "contrast-on-default" in item.said
    assert asked.run_index is None and started.run_index == 0
    folder = service.root / "2027-01-14_01" / "xcon"
    rows = _jsonl(folder / "warnings.jsonl")
    # After the setup's `display-none` (a session on the no-op display, `wlx taskd`'s default).
    assert [(r["code"], r["session_kind"]) for r in rows if r["how"] == "start"][:2] == [
        ("display-none", "recording"), ("contrast-on-default", "recording")]
    calibration = json.loads((folder / "config.json").read_text())["calibration"]
    assert (calibration["id"], calibration["standard"]) == ("srgb-standard", True)


def test_a_run_whose_new_warnings_are_not_acknowledged_does_not_start(tmp_path):
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, _start(acknowledged=("pump calibration", "eye tracker")))

    assert frame.run_index is None
    assert "warnings" in [r.why for r in frame.refusals if r.name == "start"][0]


def test_a_calibration_problem_accepted_at_the_open_lets_every_run_start(tmp_path):
    """XC-352's E1 and E2: accepted once at the open, a record dated after today, or one that
    will not load, is not asked again; the runs start, and the session ends with its return."""
    future = _calibration_record(tmp_path, date.fromtimestamp(WALL) + timedelta(days=1))
    (tmp_path / "broken.json").write_text("{")

    for name, record in (("future", future), ("broken", tmp_path / "broken.json")):
        folders = _folders(tmp_path / name)
        service = _made(folders, rig=dataclasses.replace(RIG, calibration=str(record)))
        _step(service, _open(accepted=tuple(
            e.key for e in service.open_warnings(Deployment.RIG_FIXED))))

        started = _step(service, _start())

        assert started.run_index == 0, name
        item = {r["name"]: r for r in _runs(folders[2])[0]["preflight"]}["warnings"]
        assert "calibration age" not in item["said"], name
        assert "calibration record" not in item["said"], name
        _run_to_its_end(service)
        ended = _step(service, _end())
        assert isinstance(ended, Idle) and _kinds(folders[2])[-2:] == ["returned", "session ended"], name


def test_no_run_starts_while_the_warnings_cannot_be_listed_and_one_does_once_they_can(
    tmp_path, monkeypatch
):
    """Call 31, the pre-flight's side: the open went ahead with none accepted (Task 11); each
    run's `warnings` item fails, saying so, until the listing works, and then asks for the
    rig's warnings as for any not yet accepted."""
    service = _service(tmp_path)

    def broken(self):
        raise RuntimeError("broken on purpose")

    real = Service.calibration_warnings
    monkeypatch.setattr(Service, "calibration_warnings", broken)
    _step(service, _open(accepted=()))

    refused = _step(service, _start())
    assert ("pre-flight failed, so the run does not start: warnings: the warnings could not be "
            "listed: RuntimeError: broken on purpose") in _refused(refused)[-1]
    assert _runs(service.root) == []
    # Only this patch, not `undo()`: that would end the suite's host-clock seam too
    # (`tests/conftest.py`), and the service would then read this host's clock.
    monkeypatch.setattr(Service, "calibration_warnings", real)

    started = _step(service, _start())
    assert started.run_index == 0
    rows = _jsonl(service.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")
    assert [r["code"] for r in rows][:3] == [
        "default calibration", "display-none", "contrast-on-default"]


def test_a_fault_writing_what_a_start_accepted_is_the_runs_and_never_the_services(tmp_path, monkeypatch):
    """The review's I3: `_start` writes nothing; the rows are written as the run starts,
    inside `_run`'s containment, so a fault there is "the run did not start"."""
    service = _service(tmp_path)
    _step(service, _open())

    def disk_full(self, entries, **_fields):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Session, "accept", disk_full)

    frame = _step(service, _start())

    assert frame.run_index is None and frame.phase == "between_runs"
    assert "the run did not start: OSError" in _refused(frame)[-1]
    assert _runs(service.root) == [] and 4135 not in service.session.card.codes


def test_a_calibration_that_turns_31_days_old_during_a_session_is_asked_at_the_next_run(tmp_path):
    """Review Focus 1: opened at 23:50 local on a calibration's 30th day, a run, then a run
    after midnight -- on a fixed wall, not this host's clock."""
    at = datetime(2027, 1, 14, 23, 50).timestamp()
    wall = _Wall()
    wall.at = at
    record = _calibration_record(tmp_path, date(2026, 12, 15))
    service = _made(_folders(tmp_path), wall=wall, rig=dataclasses.replace(RIG, calibration=str(record)))
    departure = datetime.fromtimestamp(at - 60).astimezone().isoformat()
    _step(service, _open(departure=departure, accepted=()))
    _step(service, _start())
    wall.at = at + 20 * 60

    refused = _step(service, _start(acknowledged=()))
    assert "warnings" in [r.why for r in refused.refusals if r.name == "start"][-1]
    item = {i.name: i for i in refused.preflight.items}["warnings"]
    assert item.result == "unknown" and "calibration age" in item.said
    _step(service, _start(acknowledged=("warnings",)))

    starts = [r for r in _runs(service.root) if r["event"] == "start"]
    assert len(starts) == 2
    rows = _jsonl(service.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")
    assert [(r["code"], r["run"]) for r in rows if r["code"] == "calibration age"] == [("calibration age", 1)]


def test_a_bare_string_acknowledgement_is_refused_though_every_unknown_is_carried(tmp_path):
    """`gate` is handed what was sent, with the carried names added only to a collection: a
    bare string is still refused by `gate`'s own rule (the second review's Minor 4), even at a
    later run where nothing is left to acknowledge, so no start goes ahead on one."""
    service = _service(tmp_path)
    _step(service, _open())
    _step(service, _start())

    frame = _step(service, _start(acknowledged="warnings, pump calibration, eye tracker"))

    assert frame.run_index == 0, "the second run did not start"
    assert "the acknowledgement must be a collection of item names" in _refused(frame)[-1]
    assert [r["run"] for r in _runs(service.root) if r["event"] == "start"] == [0]


def test_a_listing_fault_that_cannot_be_said_fails_the_runs_warnings_item_and_the_service_goes_on(
    tmp_path, monkeypatch
):
    """Call 31 for a fault whose own `str()` raises: the run's `warnings` item says it by its
    type (`_fault`), as the open and the idle frame do, so saying it never becomes a second
    fault that ends `wlx taskd` with the animal out. No run starts, and the return is taken."""
    service = _service(tmp_path)

    def broken(self):
        raise _Unsayable

    monkeypatch.setattr(Service, "calibration_warnings", broken)
    _step(service, _open(accepted=()))

    refused = _step(service, _start())
    ended = _step(service, _end())

    assert refused.run_index is None and _runs(service.root) == []
    assert ("pre-flight failed, so the run does not start: warnings: the warnings could not be "
            "listed: _Unsayable; no run starts until they can be") in _refused(refused)[-1]
    assert isinstance(ended, Idle) and _kinds(service.root)[-2:] == ["returned", "session ended"]


def test_a_listing_faults_sentence_is_cut_in_the_runs_warnings_item(tmp_path, monkeypatch):
    """A fault's own message is anything: the `warnings` item says it cut to `link.NOTE_LIMIT`
    characters and "…", as the idle frame's row for the same fault is cut."""
    service = _service(tmp_path)
    _step(service, _open())

    def broken(self):
        raise RuntimeError("y" * 2_000)

    monkeypatch.setattr(Service, "calibration_warnings", broken)

    checked = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))

    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert (item.result, len(item.said)) == ("fail", NOTE_LIMIT + 1)
    assert item.said.startswith("the warnings could not be listed: RuntimeError: yyy")


def test_a_runs_warnings_are_shown_whole_before_they_are_accepted_and_written_whole(
    tmp_path, monkeypatch
):
    """XC-353: nothing bounds a warning's sentence where it is made -- a task's
    `color-on-default` names every colored choice -- and the `warnings` item a start
    acknowledges shows each whole on the frame, before it is accepted; `warnings.jsonl` keeps
    every word. A fail, which accepts nothing, is cut in the refusal that quotes it."""
    service = _service(tmp_path)
    _step(service, _open())
    long = Entry("calibration age", "x" * 2_000, SESSION_KINDS)
    monkeypatch.setattr(Service, "calibration_warnings", lambda self: [long])

    checked = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert item.result == "unknown" and "calibration age: " + "x" * 2_000 in item.said
    _step(service, _start())
    rows = _jsonl(service.root / "2027-01-14_01" / "xcon" / "warnings.jsonl")
    assert [r["detail"] for r in rows if r["code"] == "calibration age"] == ["x" * 2_000]

    monkeypatch.setattr(Service, "calibration_warnings",
                        lambda self: [Entry("calibration record", "y" * 2_000, ())])
    refused = _step(service, _start())
    assert refused.run_index == 0, "the second run did not start"
    why = _refused(refused)[-1]
    assert "warnings: a training session does not accept calibration record: yyy" in why
    assert len(why) < 2 * NOTE_LIMIT and "y" * (NOTE_LIMIT + 1) not in why


def test_every_warning_a_start_accepts_is_named_in_the_item_it_accepted(tmp_path, monkeypatch):
    """Fix round 1 of Task 12 (the review's probe): one acknowledgement of `warnings` accepts
    every warning the item lists, so each is named in the item. A listing fault at the open
    leaves the default calibration owed with the visual search task's two warnings, and the
    item's sentence before this fix put the third code past `link.NOTE_LIMIT`, where the cut
    the item then had dropped it from the page while the start accepted it; since XC-353 the
    item is shown whole, uncut, and names each code first."""
    service = _service(tmp_path)
    shutil.copy("tasks/visual_search_training.py", service.tasks)

    def broken(self):
        raise RuntimeError("broken on purpose")

    real = Service.calibration_warnings
    monkeypatch.setattr(Service, "calibration_warnings", broken)
    _step(service, _open(accepted=()))
    # Only this patch, not `undo()`: that would end the suite's host-clock seam too
    # (`tests/conftest.py`), and the service would then read this host's clock.
    monkeypatch.setattr(Service, "calibration_warnings", real)

    service._start(_start(task="visual_search_training.py", values=dict(SEARCH_VALUES)))

    item = {i.name: i for i in service.session.preflight.items}["warnings"]
    accepted = service._starting[3]
    assert [e.code for e in accepted] == [
        "default calibration", "display-none", "color-on-default", "contrast-on-default",
        "pump calibration", "eye tracker"]
    first = accepted[:4]
    before = f"{len(first)} not yet accepted this session: {warnlist.sentence(first)}"
    assert before.index("contrast-on-default:") > NOTE_LIMIT, "past the cut before this fix"
    owed = [e for e in accepted if e.code not in ("pump calibration", "eye tracker")]
    assert item.said == (
        f"{len(owed)} not yet accepted this session (default calibration, display-none, "
        f"color-on-default, contrast-on-default): "
        f"{warnlist.sentence(owed)}"
    ), "each shown whole (XC-353)"


def test_a_carried_run_hands_its_run_nothing_to_accept(tmp_path):
    """What a later start hands its run (`_starting`'s fourth value) leaves the carried items
    out even when they are named again, as the page sends every unknown it shows -- held here,
    not only by `Session.accept` skipping what it already holds (fix round 1 of Task 12)."""
    service = _service(tmp_path)
    _step(service, _open())
    _step(service, _start())

    service._start(_start())

    assert service._starting[3] == []


def test_only_the_pump_calibration_and_the_eye_tracker_are_ever_carried(tmp_path, monkeypatch):
    """Welfare item 2 carries the two things nothing measures. The one other unknown item
    today, `warnings`, is never carried: one acknowledgement of it accepts its warnings, each on
    its own row, never the item. Asked again of the very pre-flight the first run started on,
    only the two are carried; and a later run's new warning is asked for by name."""
    service = _service(tmp_path)
    _step(service, _open())
    first = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES))).preflight
    _step(service, _start())

    assert [i.name for i in first.items if i.result == "unknown"] == list(UNKNOWN)
    assert service.session.carried(first) == {"pump calibration": BY, "eye tracker": BY}
    monkeypatch.setattr(Service, "calibration_warnings",
                        lambda self: [Entry("calibration age", "a new warning", SESSION_KINDS)])
    refused = _step(service, _start(acknowledged=()))
    assert "nobody has acknowledged: warnings." in _refused(refused)[-1]
    _step(service, _start(acknowledged=("warnings",)))
    second = [r for r in _runs(service.root) if r["event"] == "start"][1]
    assert [r["name"] for r in second["preflight"] if r["carried"]] == ["pump calibration", "eye tracker"]


def test_a_fault_before_a_run_starts_is_said_cut_on_the_feed(tmp_path, monkeypatch, capsys):
    """`Session.accept`'s refusal joins every sentence it refuses, unbounded, and it reaches
    the feed as the run's "did not start": cut there to `link.NOTE_LIMIT` characters and "…",
    while the traceback on stderr keeps every word."""
    service = _service(tmp_path)
    _step(service, _open())

    def refused(self, entries, **_fields):
        raise ValueError("a training session does not accept " + "z" * 2_000)

    monkeypatch.setattr(Session, "accept", refused)

    frame = _step(service, _start())

    assert frame.run_index is None and _runs(service.root) == []
    why = _refused(frame)[-1]
    assert why.startswith("the run did not start: ValueError: a training session does not accept zzz")
    assert len(why) == NOTE_LIMIT + 1 and why.endswith("…")
    assert "z" * 2_000 in capsys.readouterr().err


@pytest.mark.parametrize("task", ["missing.py", "../fixation_detection.py", "notes.txt"])
def test_a_task_that_is_not_a_file_under_the_tasks_folder_is_refused_by_name(tmp_path, task):
    service = _service(tmp_path)
    (service.tasks / "notes.txt").write_text("x = 1\n")  # a file, and not a task file
    _step(service, _open())

    frame = _step(service, _start(task=task))

    assert frame.run_index is None and "is not a task file under" in _refused(frame)[-1]


@pytest.mark.parametrize("name", ["../outside.py", "ABSOLUTE", "a..b.py", "_hidden.py", "two words.py"])
def test_a_task_named_by_no_one_file_name_loads_nothing_and_runs_nothing(tmp_path, name):
    """Carried from Task 7: a run's task arrives over the wire and becomes a path, and the
    file there is code the service loads. So it is one folder name (`_folder_name`), the
    rule a session id and an animal are held to, refused before any path is built -- a
    parent reference, an absolute path, and names `_NAME` or the `..` rule refuse -- and
    said on the feed. Each file is planted where its name would reach, so a refusal that
    did not happen would run it. None is offered, either."""
    service = _service(tmp_path)
    marker = tmp_path / "ran.txt"
    planted = f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n"
    (tmp_path / "outside.py").write_text(planted)
    for inside in ("a..b.py", "_hidden.py", "two words.py"):
        (service.tasks / inside).write_text(planted)
    if name == "ABSOLUTE":
        name = str(tmp_path / "outside.py")
    _step(service, _open())

    checked = _step(service, CheckRun(by=BY, task=name, values={}))
    started = _step(service, _start(task=name))

    assert not marker.exists(), "a task file was loaded"
    for frame, kind in ((checked, "check"), (started, "start")):
        refusal = frame.refusals[-1]
        assert (refusal.name, refusal.by) == (kind, BY)
        assert refusal.why.startswith(f"{name!r} is not a task file under {service.tasks}")
        assert refusal.why.endswith("so nothing was loaded")
    assert (started.preflight, started.run_index) == (None, None)
    assert _runs(service.root) == [] and service.session.card.codes == [4128]
    assert started.offered_tasks == (TASK,)


def test_the_out_of_cage_limit_reached_between_runs_refuses_a_new_run_and_says_so(tmp_path):
    """Spec §6.1: "reached between runs, it refuses a new run, and the page asks for the
    return"."""
    wall = _Wall()
    service = _service(tmp_path, bounds=TEN_MINUTES, wall=wall)
    _step(service, _open(departure=typed(300)))
    _step(service, _start(trials=2))
    wall.at = WALL + 400

    frame = _step(service, _start(trials=2))

    assert frame.run_index == 0, "no second run"
    assert "out of cage: out_of_cage" in _refused(frame)[-1]
    assert "ceiling" in frame.duration_warning
    assert [i.result for i in frame.preflight.items if i.name == "out of cage"] == ["fail"]


def test_a_run_past_the_out_of_cage_limit_is_refused_before_run_start_is_strobed(tmp_path):
    """Carried from Task 3: `Session.run` does not refuse a run past the limit --
    `welfare.preflight` checks no ceiling -- so it would strobe `RUN_START` and write its
    start row before `_ends` stopped it at the first boundary. The service's pre-flight
    refuses it first: the out-of-cage item fails once `must_stop` fires, and the gate
    blocks on it, acknowledged or not."""
    wall = _Wall()
    service = _service(tmp_path, bounds=TEN_MINUTES, wall=wall)
    _step(service, _open(departure=typed(300)))
    wall.at = WALL + 400

    frame = _step(service, _start(acknowledged=(*UNKNOWN, "out of cage")))

    why = _refused(frame)[-1]
    assert why.startswith("pre-flight failed, so the run does not start: out of cage: out_of_cage")
    assert "no run starts past the limit" in why
    assert service.session.card.codes == [4128], "no RUN_START"
    assert _runs(service.root) == [] and frame.run_index is None


def test_the_out_of_cage_limit_ends_a_run_in_progress_and_the_session_waits_for_its_return(tmp_path):
    service = None

    def wall() -> float:
        # Follows the frames while a run is in progress, as a rig's wall does.
        return WALL + (service.session.now() if service is not None and service.session else 0.0)

    service = _service(tmp_path, bounds=TEN_MINUTES, wall=wall)
    _step(service, _open(departure=typed(300)))

    frame = _step(service, _start(trials=100_000))

    assert (frame.phase, frame.stop_kind) == ("between_runs", "limit")
    assert isinstance(_step(service, _end()), Idle)


def test_end_during_a_run_stops_it_at_its_boundary_then_ends_the_session(tmp_path):
    link = _Script({3: [_end()]})
    service = _service(tmp_path, link=link)
    _step(service, _open())

    frame = _step(service, _start(trials=1000))

    assert isinstance(frame, Idle)
    _, end = _runs(service.root)
    assert (end["stop_kind"], end["stopped_because"]) == ("operator", f"stopped by {BY}")
    assert end["trials"] < 1000
    assert _kinds(service.root)[-2:] == ["returned", "session ended"]


def test_end_during_a_run_releases_the_head_only_once_the_run_has_ended(tmp_path):
    """Carried from Task 7: `_end` is for a session between runs or awaiting its return,
    so an End during a run stops it -- a `Stop` in its place -- and is finished once the
    run has returned: the head's release after `RUN_END`, never mid-run. Given no return
    time, the session then waits for one."""
    link = _Script({3: [_end(returned=None)]})
    service = _service(tmp_path, link=link)
    _step(service, _open())

    frame = _step(service, _start(trials=1000))

    assert (frame.phase, frame.stop_kind) == ("awaiting_return", "operator")
    codes = service.session.card.codes
    assert codes.index(4136) < codes.index(4129), "RUN_END, then the head's release"
    assert _runs(service.root)[-1]["stopped_because"] == f"stopped by {BY}"
    assert isinstance(_step(service, _end()), Idle)


def test_end_while_a_run_is_paused_stops_it_there_then_ends_the_session(tmp_path):
    """The paused loop drains through the same link (`Session._hold`), so an End sent
    while paused stops the run as one sent between trials does."""
    link = _Script({3: [Pause(by=BY)], 4: [_end()]})
    service = _service(tmp_path, link=link)
    _step(service, _open())

    frame = _step(service, _start(trials=1000))

    assert isinstance(frame, Idle)
    _, end = _runs(service.root)
    assert (end["stop_kind"], end["stopped_because"], end["trials"]) == (
        "operator", f"stopped by {BY}", 0,
    )
    assert _kinds(service.root)[-2:] == ["returned", "session ended"]


def test_during_a_run_an_end_that_would_be_refused_is_refused_and_stops_nothing(tmp_path):
    """An End `_end` refuses before anything is marked -- one naming another session, or
    a confirm nobody was asked for (`_unasked`) -- is refused during a run before anything
    is stopped, so a stale page cannot stop this animal's run by sending another's."""
    link = _Script({3: [_end(session_id="2027-01-13_01"), _end(confirm=True)]})
    service = _service(tmp_path, link=link)
    _step(service, _open())

    frame = _step(service, _start(trials=3))

    assert (frame.phase, frame.stop_kind) == ("between_runs", "completed")
    assert [r.name for r in frame.refusals] == ["end", "end"]
    assert "the session open is 2027-01-14_01, not 2027-01-13_01" in _refused(frame)[0]
    assert "answers the warning" in _refused(frame)[1]
    assert _kinds(service.root) == ["departure", "session opened"]
    assert isinstance(_step(service, _end()), Idle), "an End it would take is still taken"


def test_a_second_end_during_a_run_is_refused_and_the_first_is_the_one_taken(tmp_path):
    """A double click on End session during a run: the first stops the run and is
    finished once it returns; the second is refused, never taken in the first's place."""
    link = _Script({3: [_end(returned=None), _end()]})
    service = _service(tmp_path, link=link)
    _step(service, _open())

    frame = _step(service, _start(trials=1000))

    assert frame.phase == "awaiting_return", "the first End's: no return time given"
    assert [r.name for r in frame.refusals if "a run is in progress" in r.why] == ["end"]


def test_an_end_finished_after_a_run_ends_that_session_and_never_a_later_one(tmp_path):
    """The End a run was stopped for is spent once it is finished: the next animal's
    session runs its runs and waits between them, rather than being ended by it."""
    link = _Script({3: [_end()]})
    service = _service(tmp_path, link=link)
    _step(service, _open())
    _step(service, _start(trials=1000))
    _step(service, _open())

    frame = _step(service, _start(trials=1))

    assert (frame.phase, frame.session_id, frame.stop_kind) == (
        "between_runs", "2027-01-14_02", "completed",
    )
    assert _kinds(service.root, "2027-01-14_02") == ["departure", "session opened"]


def test_a_service_sessions_frames_carry_the_links_own_refusals(tmp_path):
    """`Link.refused` is part of the protocol so that a packet the link could not decode
    is a refusal on every frame (`Telemetry.of`). A service session reads its link
    through `_Routed`, which hands over the real link's, and its count of those dropped."""
    link = Simulated()
    service = _service(tmp_path, link=link)
    _step(service, _open())
    link.refused.append(Refused(name="set", by=None, why="not a command"))
    link.refused_dropped = 2

    frame = _step(service)

    assert [r.why for r in frame.refusals] == ["not a command"]
    assert frame.refusals_dropped == 2


def test_a_stop_during_a_run_is_the_runs_and_ends_only_the_run(tmp_path):
    """Spec §6.1: "Stop ends the run, not the session." `_Routed` hands a run every
    command that is not the service's own."""
    link = _Script({3: [Stop(by=BY)]})
    service = _service(tmp_path, link=link)
    _step(service, _open())

    frame = _step(service, _start(trials=1000))

    assert (frame.phase, frame.stop_kind, frame.stopped_because) == (
        "between_runs", "operator", f"stopped by {BY}",
    )
    assert _kinds(service.root) == ["departure", "session opened"]


def test_a_run_stopped_while_paused_leaves_no_pause_on_the_frames_between_runs(tmp_path):
    """The b3a-1 final review, Minor 3: the run's own last frame keeps its pause, as the
    truth of how it ended, but between runs nothing is paused, and a frame that said
    "paused" there would be read as a run held and waiting."""
    link = _Script({3: [Pause(by=BY)], 4: [Stop(by=BY)]})
    service = _service(tmp_path, link=link)
    _step(service, _open())

    frame = _step(service, _start(trials=1000))

    assert any(
        isinstance(f, Telemetry) and f.phase == "running" and f.paused_at is not None
        for f in link.published
    ), "the run was paused when it stopped"
    assert (frame.phase, frame.stop_kind, frame.paused_at) == ("between_runs", "operator", None)
    assert _step(service).paused_at is None


def test_during_a_run_the_services_own_commands_are_refused_not_queued(tmp_path):
    """Review Focus 4: a second start sent while a run is in progress -- a double click --
    is refused, never started after the first."""
    link = _Script({4: [_start(), _open(),
                        CheckRun(by=BY, task=TASK, values={}),
                        ResumeSession(by=BY, session_id="2027-01-14_01")]})
    service = _service(tmp_path, link=link)
    _step(service, _open())

    frame = _step(service, _start())

    assert frame.run_index == 0 and len(_runs(service.root)) == 2
    in_progress = [r.name for r in frame.refusals if "a run is in progress" in r.why]
    assert in_progress == ["start", "open", "check", "resume_session"]
    assert frame.preflight is None, "the check took no pre-flight"
    assert [p.name for p in service.root.iterdir()] == ["2027-01-14_01"]


def test_two_starts_in_one_pass_start_one_run(tmp_path):
    """Review Focus 4, in one pass."""
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, _start(), _start())

    assert frame.run_index == 0 and len(_runs(service.root)) == 2
    assert "a run is already starting" in _refused(frame)[-1]


def test_an_end_in_the_same_pass_as_a_start_ends_the_session_and_starts_nothing(tmp_path):
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, _start(), _end())

    assert isinstance(frame, Idle) and _runs(service.root) == []
    # The closed frame, then an idle one shown before the sync box is told (its whole-build review,
    # M3), and the pass's own.
    closed = service.link.published[-3]
    assert [shown.phase for shown in service.link.published[-3:]] == ["closed", "idle", "idle"]
    assert (closed.refusals[-1].name, closed.refusals[-1].why) == (
        "start", "the session was ended in the same pass, so the run does not start",
    )


def test_routed_publish_passes_a_drawn_through(tmp_path):
    """Demo mode §3.9: a demo's world publishes its screen, a `Drawn`, through the session's link,
    `_Routed`, inside a trial; `_Routed.publish` hands it to the real link as it is, and keeps it as
    no closed frame -- only a session's `closed` frame is that."""
    service = _service(tmp_path)
    _step(service, _open())
    routed, closed = service.session.link, service.closed
    drawn = Drawn(schema=SCHEMA, phase="drawn", session_id="2027-01-14_01", trial=0, frame=1,
                  screen=None, windows=(), outlines=(), viewports=(), housings=(),
                  stand_in=False, mask_deg=None, keys=())

    routed.publish(drawn)

    assert service.link.published[-1] is drawn
    assert service.closed is closed


def test_a_run_checks_for_marks_through_the_links_own_method(tmp_path):
    """Plan decision 18: `_Routed` hands a run the real link's `mark_signal`, so the
    per-frame check is the call V12 measured with nothing wrapped around it -- and a mark
    sent during a run is stamped and strobed inside it."""

    class _MarkInRun(_Script):
        def drain(self):
            if self.drains == 2:  # the run's first boundary
                self.marks.append(1)
            return super().drain()

    service = _service(tmp_path, link=_MarkInRun({}))
    _step(service, _open())
    routed = service.session.link

    assert routed.mark_signal == service.link.mark_signal
    assert routed.mark_signal.__self__ is service.link
    _step(service, _start())
    codes = service.session.card.codes
    assert codes.index(4135) < codes.index(4133) < codes.index(4136)


def test_a_run_that_faults_leaves_the_session_open_for_its_return(tmp_path, monkeypatch, capsys):
    """The b3a-1 plan, decision 14: published, recorded, said on stderr -- and the animal,
    still out, can have its return taken."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, [0]

    def faults_once(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 2:
            raise RuntimeError("the display went away")
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", faults_once)
    service = _service(tmp_path)
    _step(service, _open())

    faulted = _step(service, _start())

    assert (faulted.phase, faulted.stop_kind) == ("between_runs", "fault")
    assert "the display went away" in capsys.readouterr().err
    _, end = _runs(service.root)
    assert end["stop_kind"] == "fault" and "the display went away" in end["stopped_because"]
    assert not [r for r in faulted.refusals if r.name == "start"], "a fault, not a refusal"
    again = _step(service, _start())
    assert (again.run_index, again.stop_kind) == (1, "completed")
    assert isinstance(_step(service, _end()), Idle)
    assert _kinds(service.root)[-2:] == ["returned", "session ended"]


def test_a_welfare_refusal_during_a_run_is_that_runs_fault_not_a_refused_start(
    tmp_path, monkeypatch, capsys
):
    """`Exceeded` is what `welfare` raises in a run (a delivery it will not make) as well
    as what `Session.run` refuses a start with. Raised once the run has started, it is
    the run's fault -- published, in its end row, and on stderr -- never a start
    refusal on the feed."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, [0]

    def refuses_once(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 2:
            raise Exceeded("the pump would not give it")
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", refuses_once)
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, _start())

    assert (frame.phase, frame.stop_kind) == ("between_runs", "fault")
    assert "the pump would not give it" in capsys.readouterr().err
    assert not [r for r in frame.refusals if r.name == "start"]
    assert _runs(service.root)[-1]["stop_kind"] == "fault"


def test_a_run_its_session_refuses_as_it_starts_is_a_refusal_and_runs_nothing(
    tmp_path, monkeypatch, capsys
):
    """`Session.run`'s own refusals -- a blocking finding, `welfare.preflight` -- stand
    behind the pre-flight. Reached, each is a refusal on the feed, not a fault: nothing
    is strobed or written, and the session waits between runs."""
    from wl_xcon import taskd

    def blocked(path):
        raise SystemExit("task refused, session not started:\n  E1: a finding")

    monkeypatch.setattr(taskd, "_load_task_parts", blocked)
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, _start())

    assert (frame.phase, frame.run_index) == ("between_runs", None)
    assert (frame.refusals[-1].name, frame.refusals[-1].why) == (
        "start", "task refused, session not started:\n  E1: a finding",
    )
    assert service.session.card.codes == [4128] and _runs(service.root) == []
    assert capsys.readouterr().err == ""


def test_a_run_that_fails_before_it_starts_says_why_on_the_feed_and_on_stderr(
    tmp_path, monkeypatch, capsys
):
    """Fix round 1 of Task 8: anything else raised before a run starts -- here its task,
    edited to fail at import between the pre-flight and the run -- is said on the feed as
    a start refusal, so a page shows why no run started, and on stderr, since it is not
    one of the refusals `Session.run` means to make. Nothing is strobed or written."""
    from wl_xcon import taskd

    def broken(path):
        raise RuntimeError("the task file changed under the run")

    monkeypatch.setattr(taskd, "_load_task_parts", broken)
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, _start())

    assert (frame.phase, frame.run_index) == ("between_runs", None)
    assert (frame.refusals[-1].name, frame.refusals[-1].why) == (
        "start", "the run did not start: RuntimeError: the task file changed under the run",
    )
    assert "RuntimeError: the task file changed under the run" in capsys.readouterr().err
    assert service.session.card.codes == [4128] and _runs(service.root) == []


@pytest.mark.parametrize(
    ("raised", "said", "traced"),
    [(lambda: SystemExit(_Unsayable()), "SystemExit", False), (_Unsayable, "_Unsayable", True)],
    ids=["a refusal", "a fault"],
)
def test_a_run_that_fails_before_it_starts_on_a_fault_that_cannot_be_said_is_refused_and_the_service_goes_on(
    tmp_path, monkeypatch, capsys, raised, said, traced
):
    """XC-291: `_run` said what a run raised before it started outside its own containment -- a
    refusal through `_sentence`, anything else through its own `str()` -- so one from a task
    file edited between its pre-flight and its run, whose own `str()` raises, stopped `wlx
    taskd` with the animal out. It is said by its type (`_sentence_or`, `_said`), as a start
    refusal on the feed and, for a fault, a traceback on stderr; nothing is strobed or written,
    and the return is taken."""
    from wl_xcon import taskd

    def broken(path):
        raise raised()

    monkeypatch.setattr(taskd, "_load_task_parts", broken)
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, _start())
    codes = list(service.session.card.codes)
    ended = _step(service, _end())

    assert (frame.phase, frame.run_index) == ("between_runs", None)
    assert (frame.refusals[-1].name, frame.refusals[-1].why) == (
        "start", f"the run did not start: {said}",
    )
    assert ("_Unsayable" in capsys.readouterr().err) is traced
    assert codes == [4128] and _runs(service.root) == []
    assert isinstance(ended, Idle) and _kinds(service.root)[-2:] == ["returned", "session ended"]


def test_a_reward_size_changed_in_one_run_is_where_the_next_run_starts(tmp_path):
    """Question 1 (PI), as recommended: the bounded config is the session's, so a size a
    person set in run 0 is run 1's, and each start row says which."""
    link = _Script({3: [SetParameter(name="reward_correct", value=0.1, by=BY)]})
    service = _service(tmp_path, link=link)
    _step(service, _open())
    _step(service, _start(trials=3))

    _step(service, _start(trials=1))

    first, _, second, _ = _runs(service.root)
    assert (first["bounded"]["reward_correct"], second["bounded"]["reward_correct"]) == (0.05, 0.1)


def test_each_run_draws_its_own_seed_and_records_it(tmp_path):
    seeds = iter([11, 12])
    service = _made(_folders(tmp_path), seed=lambda: next(seeds))
    _step(service, _open())

    _step(service, _start(trials=1))
    _step(service, _start(trials=1))

    assert [row["seed"] for row in _runs(service.root) if row["event"] == "start"] == [11, 12]


def test_a_service_given_no_seed_records_a_fresh_one_in_each_runs_start_row(tmp_path):
    """Carried from Task 7: `_fresh_seed` has its caller -- the service's own runs."""
    subjects, tasks, root = _folders(tmp_path)
    service = Service(
        rig=RIG, rig_path=RIG_FILE, subjects=subjects, tasks=tasks,
        allocation=_load_allocation(Path(ALLOCATION)), allocation_path=ALLOCATION,
        root=root, link=Simulated(), wall_clock=_Wall(), sync_box=_sync.box(root),
    )
    _step(service, _open())

    _step(service, _start(trials=1))

    (seed,) = [row["seed"] for row in _runs(root) if row["event"] == "start"]
    assert type(seed) is int and 0 <= seed < 2**31


# --- resume (XC-026) -------------------------------------------------------------


def _run_to_its_end(service) -> Telemetry:
    """The run the last pass accepted, at its end. `Service.step` runs a run it accepted
    in the same pass, through to its end (`_run`), so no pass is left to drive: this
    checks that it completed and the session is back between runs, rather than assuming
    it."""
    frame = service.link.published[-1]
    assert (frame.phase, frame.stop_kind, service._starting) == ("between_runs", "completed", None)
    return frame


def _crashed(folders, *session_ids, delivered_today=0.0, run=False) -> None:
    """Sessions left as a process that died leaves them: each opened by a service of its
    own -- all built before any opened, so none finds another stranded -- given a run if
    `run`, and then dropped, with no end and no return."""
    services = [_made(folders) for _ in session_ids]
    for service, session_id in zip(services, session_ids):
        # Each service's box mints above the folders there: so in order, the numbers asked for.
        _step(service, _open(delivered_today=delivered_today))
        assert service.session.spec.session_id == session_id
        if run:
            _step(service, _start())
            _run_to_its_end(service)


def _written(root, session_id) -> dict:
    """Every file under a session's folder, by its path there, with its bytes."""
    folder = root / session_id
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _resume_refused(service, session_id) -> str:
    """A resume sent and refused: its sentence, once it is known that **nothing was
    written to the stranded folder** and the session is still stranded."""
    before = _written(service.root, session_id)

    frame = _step(service, ResumeSession(by=BY, session_id=session_id))

    assert _written(service.root, session_id) == before, "a refused resume wrote nothing"
    assert session_id in [s.session_id for s in service.stranded]
    assert frame.refusals[-1].name == "resume_session"
    return _refused(frame)[-1]


def test_a_stopped_session_is_resumed_and_its_numbers_go_on(tmp_path):
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    _step(first, _start())
    _run_to_its_end(first)
    # the process stops: a second service over the same root, with no end and no return
    second = _made(folders)
    idle = _step(second)
    assert [(s.session_id, s.resumable, s.why) for s in idle.stranded] == [("2027-01-14_01", True, "")]

    frame = _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert frame.session_id == "2027-01-14_01" and frame.phase == "between_runs"
    assert frame.resumed_at == WALL
    assert second.stranded == []
    _step(second, _start())
    _run_to_its_end(second)
    runs = _runs(folders[2])
    assert [row["run"] for row in runs if row["event"] == "start"] == [0, 1]


def _kept_cards() -> tuple[list, type]:
    """A card class whose every instance is kept, in the order the services build them,
    so their codes read as one recording; and the list they are kept in."""
    from wl_xcon import dio

    cards: list = []

    class _Kept(dio.Simulated):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            cards.append(self)

    return cards, _Kept


@_contract
def test_a_run_that_raised_before_its_start_row_leaves_no_number_a_resume_repeats(
    tmp_path, monkeypatch, capsys
):
    """The final review's I3, as it was driven: run 2 raises after `Levels.start_run` and
    before its start row is written -- its `Scheduler`, here -- which the service contains;
    run 3 runs; the process stops. The resumed session's next run is run 4: its numbers
    are rebuilt from those the start rows recorded, never by counting the rows, which
    strobed run 3 twice in one recording."""
    from wl_xcon import taskd

    real, calls = taskd.Scheduler, [0]

    def fails_once(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 2:
            raise RuntimeError("a scheduler that fails once")
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "Scheduler", fails_once)
    cards, kept = _kept_cards()
    folders = _folders(tmp_path)
    first = _made(folders, card=kept)
    _step(first, _open())
    for _ in range(3):
        _step(first, _start())
    assert "a scheduler that fails once" in capsys.readouterr().err
    second = _made(folders, card=kept)
    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))

    _step(second, _start())

    _run_to_its_end(second)
    stream = [(i * 0.001, word) for i, word in enumerate(w for card in cards for w in card.codes)]
    events = their_events.decode_stream(stream)
    assert [e.words for e in events if isinstance(e, their_events.PayloadEvent)
            and e.escape is their_events.Escape.RUN_START] == [(1, 0), (3, 0), (4, 0)]
    assert [run.run_number for run in their_assemble(events).runs] == [1, 3, 4]
    assert [(row["run"], row["run_in_session"]) for row in _runs(folders[2])
            if row["event"] == "start"] == [(0, 1), (2, 3), (3, 4)]


@pytest.mark.parametrize("today", [40.0, None])
def test_a_resumed_sessions_day_takes_the_earlier_fluid_from_its_record(tmp_path, today):
    """The day's earlier fluid is `config.json`'s `already_delivered_today`, as given at
    open: never read afresh, and never `0.0` for a day nobody measured -- `None` stays
    `None`, and the day's total with it (spec §4)."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01", delivered_today=today, run=True)
    service = _made(folders)

    frame = _step(service, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert service.session.welfare.already_today == today
    assert frame.fluid_session_ml > 0, "the run before the crash gave fluid"
    if today is None:
        assert (frame.fluid_today_ml, frame.shortfall_ml) == (None, None)
    else:
        assert frame.fluid_today_ml == pytest.approx(today + frame.fluid_session_ml)


def test_one_stranded_session_is_resumed_while_another_stays_stranded(tmp_path):
    """Plan ruling 7 (spec §5): each stranded session is resumed or ended on its own, so
    another still stranded is no bar to a resume -- and is still a bar to a new open.
    A resumed session starts the idle feed and the last summary afresh, as an open does."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01", "2027-01-14_02")
    service = _made(folders)
    assert [s.session_id for s in _step(service).stranded] == ["2027-01-14_01", "2027-01-14_02"]
    _step(service, _open())
    assert service.refusals != []

    frame = _step(service, ResumeSession(by=BY, session_id="2027-01-14_02"))

    assert (frame.session_id, frame.resumed_at) == ("2027-01-14_02", WALL)
    assert [s.session_id for s in service.stranded] == ["2027-01-14_01"]
    assert service.refusals == [], "the idle feed starts afresh with the resumed session"
    idle = _step(service, _end())
    assert isinstance(idle, Idle) and [s.session_id for s in idle.stranded] == ["2027-01-14_01"]
    assert idle.closed is not None and idle.closed.session_id == "2027-01-14_02"
    refused = _step(service, _open())
    assert isinstance(refused, Idle)
    assert "no session opens while an animal's return is not recorded" in _refused(refused)[-1]
    assert not (folders[2] / "2027-01-14_03").exists()

    frame = _step(service, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert frame.session_id == "2027-01-14_01" and service.stranded == []
    assert (service.refusals, service.closed) == ([], None)


def test_an_open_refused_for_a_stranded_animal_says_it_can_be_resumed_or_ended(tmp_path):
    folders = _folders(tmp_path)
    _strand(folders[2])

    refused = _step(_made(folders), _open())

    assert _refused(refused)[-1].endswith(
        ". Resume it, or record its return with End session, naming its session"
    )


def test_a_resume_while_a_session_is_open_is_refused_and_writes_nothing(tmp_path):
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01", "2027-01-14_02")
    service = _made(folders)
    _step(service, ResumeSession(by=BY, session_id="2027-01-14_01"))

    why = _resume_refused(service, "2027-01-14_02")

    assert why == (
        "a session is open (2027-01-14_01); a stranded session is resumed only while none is"
    )
    assert service.session.spec.session_id == "2027-01-14_01"


def test_a_stranded_session_whose_config_is_torn_cannot_be_resumed_and_says_so(tmp_path):
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01")
    config = folders[2] / "2027-01-14_01" / "xcon" / "config.json"
    config.write_text(config.read_text()[:40])
    service = _made(folders)

    (found,) = _step(service).stranded
    assert found.resumable is False and "config.json" in found.why

    why = _resume_refused(service, "2027-01-14_01")

    assert "config.json" in why and why.endswith("end it instead")


def test_a_stranded_session_with_no_config_cannot_be_resumed_and_says_so(tmp_path):
    """A record from before the service kept one: `_strand` writes only the departure."""
    folders = _folders(tmp_path)
    _strand(folders[2])
    service = _made(folders)

    (found,) = _step(service).stranded
    assert (found.left_at, found.resumable) == (WALL - 3600, False) and "config.json" in found.why

    assert "config.json" in _resume_refused(service, "2027-01-13_01")


def test_a_stranded_session_recorded_before_xc026_cannot_be_resumed_and_says_why(tmp_path):
    """Spec §4: its fluid so far cannot be known, and is never taken as zero."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01", run=True)
    path = folders[2] / "2027-01-14_01" / "xcon" / "config.json"
    config = json.loads(path.read_text())
    del config["already_delivered_today"]
    path.write_text(json.dumps(config))
    service = _made(folders)

    (found,) = _step(service).stranded
    assert (found.resumable, found.why) == (False, resume.PREDATES)

    assert _resume_refused(service, "2027-01-14_01") == resume.PREDATES


def test_a_resumed_session_is_for_what_it_was_opened_for(tmp_path):
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open(session_kind="piloting"))
    # the process stops: a second service over the same root, as the resume tests do
    second = _made(folders)

    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert second.session.spec.session_kind == "piloting"


def test_a_record_written_before_sessions_said_what_they_are_for_is_not_resumable(tmp_path):
    """Review Focus 5: as `test_a_stranded_session_recorded_before_xc026_cannot_be_resumed_and_says_why`."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01", run=True)
    path = folders[2] / "2027-01-14_01" / "xcon" / "config.json"
    config = json.loads(path.read_text())
    del config["session_kind"]
    path.write_text(json.dumps(config))
    service = _made(folders)

    (found,) = _step(service).stranded
    assert (found.resumable, found.why) == (False, resume.PREDATES_KINDS)
    assert _resume_refused(service, "2027-01-14_01") == resume.PREDATES_KINDS


def test_a_resumed_session_keeps_what_it_accepted(tmp_path):
    """Review Focus 5. Written against the rows on disk, so it holds before and after Task 11
    makes the open accept the rig's warnings too."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    first.session.accept([Entry("head free", "the head is free", SESSION_KINDS)],
                         by=BY, how="open", run=None)
    path = folders[2] / "2027-01-14_01" / "xcon" / "warnings.jsonl"
    before = path.read_text()
    second = _made(folders)

    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert [w[0] for w in second.session.warnings] == [json.loads(line)["code"] for line in before.splitlines()]
    assert "head free" in [w[0] for w in second.session.warnings]
    assert path.read_text() == before, "nothing accepted is written again"


def test_a_resume_names_who_resumed_it_not_who_accepted_a_warning(tmp_path):
    """Each restored warning keeps who accepted it, and the `session resumed` row names the
    person who sent the resume -- neither bea, who opened it and accepted its first warning,
    nor ann, who accepted the last."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open(by=Box("bea")))
    first.session.accept([Entry("head free", "the head is free", SESSION_KINDS)],
                         by=Box("ann"), how="open", run=None)
    second = _made(folders)

    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert [w[3] for w in second.session.warnings] == [Box("bea"), Box("ann")]
    (resumed,) = [row for row in _rows(folders[2]) if row["kind"] == "session resumed"]
    assert resumed["by"] == BY_MAP


def _accepted_then_stopped(folders, wall) -> tuple:
    """A session opened at `WALL` accepting the default calibration, a warning accepted by ann
    5 s later, and its process stopped: the warnings it gave while it ran."""
    first = _made(folders, wall=wall)
    _step(first, _open())
    wall.at = WALL + 5.0
    first.session.accept([Entry("head free", "the head is free", SESSION_KINDS)],
                         by=Box("ann"), how="open", run=None)
    return first.session.warnings


def test_a_restored_warning_keeps_when_it_was_accepted(tmp_path):
    folders, wall = _folders(tmp_path), _Wall()
    _accepted_then_stopped(folders, wall)
    wall.at = WALL + 100.0
    second = _made(folders, wall=wall)

    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert second.session.resumed_at == WALL + 100.0
    assert [w[4] for w in second.session.warnings] == [WALL, WALL + 5.0]


def test_a_resumed_session_gives_the_warnings_the_live_one_gave(tmp_path):
    """One type for `accepted_in`: an entry holds its kinds as a tuple, and refuses them
    otherwise (the engine B final review), as a resume reads them back, so the two sessions'
    `warnings` are equal."""
    folders, wall = _folders(tmp_path), _Wall()
    live = _accepted_then_stopped(folders, wall)
    wall.at = WALL + 100.0
    second = _made(folders, wall=wall)

    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert second.session.warnings == live
    assert live[-1] == ("head free", "the head is free", SESSION_KINDS, Box("ann"), WALL + 5.0)


def test_a_torn_warnings_file_is_resumed_and_its_lost_warning_asked_again(tmp_path):
    """XC-352's C11 (the PI, 2026-10-11), the whole path: a process that died writing an accepted
    warning leaves half a line. `wlx taskd` starts again, the session is resumable, the resume
    leaves the torn row out, saying so on the feed and in its `session resumed` row, and the next
    run's pre-flight asks for that warning again. Until then the session could only be ended."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    path = folders[2] / "2027-01-14_01" / "xcon" / "warnings.jsonl"
    whole = path.read_text()
    path.write_text(whole[: len(whole) // 2])
    second = _made(folders)

    (found,) = _step(second).stranded
    resumed = _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))
    checked = _step(second, CheckRun(by=BY, task=TASK, values=dict(VALUES)))

    assert found.resumable and resumed.phase == "between_runs"
    said = [c.said for c in resumed.controls if c.kind == "warning"]
    assert said and said[0].startswith("its warnings.jsonl row 1 is not JSON (")
    (row,) = [r for r in _rows(folders[2]) if r["kind"] == "session resumed"]
    assert "row 1 is not JSON" in row["reason"]
    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert item.result == "unknown" and "default calibration" in item.said
    assert "calibration changed" not in item.said, "the same calibration on both sides"


def test_an_accepted_warning_whose_code_an_entry_refuses_is_left_out_of_a_resume(tmp_path):
    """The engine B final review's case, since XC-352's C11: a `warnings.jsonl` row whose code
    holds "×", which `Entry` refuses and `Session.resume` would have raised on after restoring
    the departure. The session resumes, without that row, naming it on its feed."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    path = folders[2] / "2027-01-14_01" / "xcon" / "warnings.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[-1]["code"] = "luminance-step ×2"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    second = _made(folders)

    resumed = _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert resumed.phase == "between_runs"
    assert [w[0] for w in second.session.warnings] == [r["code"] for r in rows[:-1]]
    assert any(c.kind == "warning" and c.said.startswith(
        f"its warnings.jsonl row {len(rows)} is not a warning as the rig lists one (a warning's "
        f"code never holds '×'") for c in resumed.controls)


def test_a_warning_accepted_after_a_torn_row_is_on_a_line_of_its_own_and_resumed_again(tmp_path):
    """The warnings-over-refusals review's I1, the whole path: a torn row is left out of a resume,
    its warning is accepted again as the next run starts -- on a line of its own, not glued to
    the fragment -- and a second resume carries that acceptance, leaving out the torn row alone."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    path = folders[2] / "2027-01-14_01" / "xcon" / "warnings.jsonl"
    whole = path.read_text()
    path.write_text(whole[: len(whole) // 2])
    # The rig's sync box outlives each service and holds the session, so it confirms each resume
    # and adds no warning of its own (XC-460).
    second = _made(folders)
    second.sync_box = first.sync_box
    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))
    assert _step(second, _start()).run_index == 0
    _run_to_its_end(second)
    third = _made(folders)
    third.sync_box = first.sync_box

    resumed = _step(third, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert resumed.phase == "between_runs"
    assert "default calibration" in [w[0] for w in third.session.warnings]
    said = [c.said for c in resumed.controls if c.kind == "warning"]
    assert len(said) == 1 and said[0].startswith("its warnings.jsonl row 1 is not JSON (")


def test_a_session_resumed_on_another_calibration_asks_its_first_run_to_accept_that(tmp_path):
    """The warnings-over-refusals review's I2: a session opened on a measured record that stops
    loading while `wlx taskd` is down, so the service starts again on the default in its place
    (XC-352's E1). The resume is not refused (the PI's rule of 2026-10-11): its `session resumed`
    row names the calibration it now runs on, config.json keeps the one it opened on, and its
    first run's pre-flight asks to accept the change, naming both, which the start records."""
    today = date.fromtimestamp(WALL).isoformat()
    panel = measured(measured_on=today, id=f"rig1@{today}")
    record = tmp_path / "cal.json"
    record.write_text(json.dumps({
        "id": panel.id, "measured_on": panel.measured_on, "observer": OBSERVER,
        "primaries": PRIMARIES, "background": BACKGROUND,
        "transfer": {c: [list(p) for p in zip(LINEAR.levels, LINEAR.fractions)]
                     for c in ("red", "green", "blue")},
        "spectra": {name: list(getattr(SPECTRA, name)) for name in ("nm", "red", "green", "blue")},
    }))
    rig = dataclasses.replace(RIG, calibration=str(record))
    folders = _folders(tmp_path)
    first = _made(folders, rig=rig)
    _step(first, _open())
    record.write_text("{")
    second = _made(folders, rig=rig)

    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))
    checked = _step(second, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    started = _step(second, _start())

    assert first.calibration == panel and second.calibration is SRGB
    (row,) = [r for r in _rows(folders[2]) if r["kind"] == "session resumed"]
    assert "; it runs on calibration srgb-standard" in row["reason"]
    folder = folders[2] / "2027-01-14_01" / "xcon"
    assert json.loads((folder / "config.json").read_text())["calibration"]["id"] == panel.id
    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert (f"calibration changed: this session opened on calibration {panel.id}, which its "
            f"config.json names, and is resumed on calibration srgb-standard") in item.said
    assert started.run_index == 0
    assert [r["how"] for r in _jsonl(folder / "warnings.jsonl")
            if r["code"] == "calibration changed"] == ["start"]


def _settings_file(service, half) -> None:
    found = service.subjects / "testmonk" / "settings.py"
    if half is None:
        found.unlink(missing_ok=True)
    else:
        found.write_text("from wl_xcon.geometry import SubjectSettings\n"
                         f"SETTINGS = SubjectSettings(subject='testmonk', half_ipd_cm={half})\n")


def _resumed_stereoscope(tmp_path, before, after, edit=None):
    """A stereoscope session opened on settings of `before` cm (`None`: no file), its process
    stopped, its file made `after` cm (`None`: removed), and `wlx taskd` started again and asked to
    resume it. Returns the new service, the first run's check, the folders and the task."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _settings_file(first, before)
    task = _narrow(first)
    _step(first, _open(view="stereoscope"))
    if edit is not None:
        path = folders[2] / "2027-01-14_01" / "xcon" / "config.json"
        config = json.loads(path.read_text())
        edit(config)
        path.write_text(json.dumps(config))
    second = _made(folders)
    _settings_file(second, after)
    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))
    return second, _step(second, CheckRun(by=BY, task=task, values=dict(VALUES))), folders, task


@pytest.mark.parametrize(("before", "after", "was", "now", "row"), [
    (1.7, None, "1.7 cm (from the animal's settings)", "1.6 cm (nominal)", "1.6 cm (nominal)"),
    (None, 1.8, "1.6 cm (nominal)", "1.8 cm (from the settings file now read)",
     "1.8 cm (from the animal's settings)"),
    (None, 1.6, "1.6 cm (nominal)", "1.6 cm (from the settings file now read)",
     "1.6 cm (from the animal's settings)"),
], ids=["file removed", "file added", "same cm, nominal then a file"])
def test_a_stereoscope_session_resumed_on_another_half_ipd_asks_its_first_run_to_accept_that(
    tmp_path, before, after, was, now, row
):
    """Task 7's review, I1: `_build` reads the animal's settings as they are now, so a resume
    can run on a half-IPD `config.json` does not name. A warning, never a refusal (the PI's rule
    of 2026-10-11), asked with the first run, naming both; `config.json` keeps what the session
    opened on, and the `session resumed` row names what it now runs on."""
    second, checked, folders, task = _resumed_stereoscope(tmp_path, before, after)
    started = _step(second, _start(task=task))

    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert (f"setup changed: this session opened on a half-IPD of {was}, which its config.json "
            f"names, and is resumed on {now}: its runs") in item.said
    assert started.run_index == 0
    folder = folders[2] / "2027-01-14_01" / "xcon"
    assert [r["how"] for r in _jsonl(folder / "warnings.jsonl") if r["code"] == "setup changed"] == ["start"]
    (resumed,) = [r for r in _rows(folders[2]) if r["kind"] == "session resumed"]
    assert f"; it runs on a half-IPD of {row}" in resumed["reason"]
    setup = json.loads((folder / "config.json").read_text())["setup"]
    assert (setup["half_ipd_cm"], setup["half_ipd_nominal"]) == (
        (before or 1.6), before is None)


def test_a_record_with_a_half_ipd_and_no_nominal_flag_was_opened_from_a_file(tmp_path):
    """Task 7's fix round 2, minor 1: records written before XC-352's C6 have `half_ipd_cm` and no
    `half_ipd_nominal`, and a stereoscope open refused a missing file then, so it was read from one.
    Resumed with that file removed, the session is on the nominal half-IPD, which it says."""
    second, checked, _, _ = _resumed_stereoscope(
        tmp_path, 1.7, None, edit=lambda config: config["setup"].pop("half_ipd_nominal"))

    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert ("setup changed: this session opened on a half-IPD of 1.7 cm (from the animal's "
            "settings)") in item.said


def test_a_stereoscope_session_resumed_on_the_same_half_ipd_asks_nothing_about_its_setup(tmp_path):
    second, checked, folders, task = _resumed_stereoscope(tmp_path, 1.7, 1.7)

    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert "setup changed" not in item.said
    (row,) = [r for r in _rows(folders[2]) if r["kind"] == "session resumed"]
    assert "; it runs on a half-IPD of 1.7 cm (from the animal's settings)" in row["reason"]


def test_a_resume_after_the_rigs_calibration_changed_names_the_new_one_on_each_later_run(tmp_path):
    """Call 26 (Task 8's review): a session opened and run under the default calibration, and
    `wlx taskd` started again under a rig naming a measured record. The resume is not refused,
    `config.json` keeps the calibration the session opened with, and each run's start row names
    the one it ran against. The record is dated today, so no age is listed."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    _step(first, _start())
    _run_to_its_end(first)
    today = date.fromtimestamp(WALL).isoformat()
    panel = measured(measured_on=today, id=f"rig1@{today}")
    (tmp_path / "rig").mkdir()
    (tmp_path / "rig" / "cal.json").write_text(json.dumps({
        "id": panel.id, "measured_on": panel.measured_on, "observer": OBSERVER,
        "primaries": PRIMARIES, "background": BACKGROUND,
        "transfer": {c: [list(p) for p in zip(LINEAR.levels, LINEAR.fractions)]
                     for c in ("red", "green", "blue")},
        "spectra": {name: list(getattr(SPECTRA, name)) for name in ("nm", "red", "green", "blue")},
    }))
    rig_path = naming(tmp_path / "rig", "cal.json")
    # the process stops; `wlx taskd` starts again over the same root, under the new rig
    second = _made(folders, rig=_load_rig(rig_path), rig_path=str(rig_path))
    assert second.calibration == panel

    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))
    _step(second, _start())
    _run_to_its_end(second)

    starts = [row["calibration"] for row in _runs(folders[2]) if row["event"] == "start"]
    assert starts == ["srgb-standard", panel.id]
    config = json.loads((folders[2] / "2027-01-14_01" / "xcon" / "config.json").read_text())
    assert config["calibration"] == {
        "id": "srgb-standard", "standard": True, "measured_on": "",
        # Pinned as written out, not computed by `cone_record`, so a broken `cone_record` fails here too.
        "cones": {
            "observer": {
                "name": "CIE 2006 10°", "data": "10.25039/CIE.DS.nxsqeri8", "field_deg": 10.0,
                "peak_optical_density": [0.38, 0.38, 0.30], "macular_density_460nm": 0.095,
                "lens_density_400nm": 1.7649, "luminosity": "V_F,10",
                "luminosity_weights": [0.69283932, 0.34967567],
                "interpolation": "linear between the table's 5 nm points; zero outside 390-830 nm",
            },
            "via": "the inverse of the CIE's LMS-to-XYZ_F,10 matrix applied to the sRGB "
                   "standard's CIE 1931 XYZ, a use outside the CIE's definition",
            "luminance": "the standard's CIE 1931 Y, which the CIE's matrix equates with V_F,10",
            "dkl": "lum is luminance contrast under V_F,10; l_m and s_lm are pooled cone contrast "
                   "along their isolating directions, +l_m raising L, +s_lm raising S",
        },
    }


def test_a_stranded_session_past_its_out_of_cage_limit_is_refused_with_welfares_sentence(tmp_path):
    """Plan ruling 6: asked of `must_stop` on the recorded departure, before anything is
    written; the page then asks for the return."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01")
    wall = _Wall()
    service = _made(folders, wall=wall)
    (found,) = service.stranded
    wall.at = found.left_at + 28_800 + 1

    why = _resume_refused(service, "2027-01-14_01")

    assert why == (
        "out_of_cage: subject 'testmonk' has been out of its cage 28801 s against a "
        "ceiling of 28800; record its return with End session instead"
    )


def test_a_session_refused_past_its_limit_is_then_offered_only_end(tmp_path):
    """Spec §5 (fix round 1 of Task 7): past its out-of-cage limit a resume is refused,
    and "the page then asks for the return, and only *end* is offered". The entry is
    marked not resumable, with the refusal's sentence; a second resume, sent later, is
    refused with that same sentence, not asked again, and writes nothing; *end session…*
    still takes the return."""
    from _frames import view
    from wl_xcon.web import fragments

    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01")
    wall = _Wall()
    service = _made(folders, wall=wall)
    (found,) = service.stranded
    wall.at = found.left_at + 28_800 + 1
    why = _resume_refused(service, "2027-01-14_01")

    idle = _step(service)

    assert [(s.session_id, s.resumable, s.why) for s in idle.stranded] == [
        ("2027-01-14_01", False, why),
    ]
    banners = fragments(idle, view())["banners"]
    assert 'data-resume=' not in banners and 'data-return="2027-01-14_01"' in banners
    wall.at += 600
    assert _resume_refused(service, "2027-01-14_01") == why, "marked once, never re-asked"
    _step(service, _end(session_id="2027-01-14_01"))
    assert service.stranded == [], "end session… still takes the return"
    assert _kinds(folders[2])[-1] == "returned"


def _moved(seconds_later: float) -> _Wall:
    wall = _Wall()
    wall.at = WALL + seconds_later
    return wall


def test_a_session_ended_before_its_process_stopped_comes_back_waiting_for_its_return(tmp_path):
    """The final review's I1, and the PI's answer (2026-10-01): "Bring it back waiting". A
    rig-fixed session whose runs were ended with End session -- its head released, its
    return not yet given -- and whose process then stopped is resumed waiting for that
    return: no run starts, its head is not marked fixed again, and the return closes it
    with the usual summary, its fluid and its supplement shown."""
    cards, kept = _kept_cards()
    folders = _folders(tmp_path)
    first = _made(folders, card=kept)
    _step(first, _open())
    _step(first, _start())
    _run_to_its_end(first)
    assert _step(first, _end(returned=None)).phase == "awaiting_return"
    _step(first, ManualReward(by=BY))
    fluid = first.session.welfare.session_total()
    service = _made(folders, card=kept, wall=_moved(300))

    frame = _step(service, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert frame.phase == "awaiting_return"
    assert frame.fluid_session_ml == pytest.approx(fluid)
    refused = _step(service, _start())
    assert _refused(refused)[-1] == (
        "the session has ended and waits for its animal's return, so no run starts"
    )
    idle = _step(service, _end())
    assert isinstance(idle, Idle) and service.stranded == []
    summary = idle.closed
    assert (summary.session_id, summary.phase) == ("2027-01-14_01", "closed")
    assert summary.fluid_session_ml == pytest.approx(fluid)
    assert summary.fluid_today_ml == pytest.approx(fluid), "none given earlier that day"
    assert summary.shortfall_ml == pytest.approx(summary.floor_ml - fluid)
    restraint = [code for card in cards for code in card.codes if code in (4128, 4129, 4137)]
    assert restraint == [4128, 4129, 4137], "no HEAD_FIXED after the head was released"
    assert _kinds(folders[2])[-3:] == ["session resumed", "returned", "session ended"]


@pytest.mark.parametrize("asked_of", ["2027-01-14_01", "2027-01-14_02"], ids=["it", "another"])
def test_a_return_question_is_cleared_by_a_resume_of_its_own_session_only(tmp_path, asked_of):
    """The final review's I4: a far return asked about a stranded session that is then
    resumed came back on the idle page once that session closed -- a warning about an
    animal already recorded home, whose answer was refused. A question about another
    stranded session stays: it is still that session's to answer."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01", "2027-01-14_02")
    service = _made(folders, wall=_moved(3 * 3600))
    asked = _step(service, _end(returned=typed(-60), session_id=asked_of)).question
    assert asked is not None and (asked.mark, asked.session_id) == ("return", asked_of)

    _step(service, ResumeSession(by=BY, session_id="2027-01-14_01"))

    idle = _step(service, _end())
    assert isinstance(idle, Idle) and idle.closed.session_id == "2027-01-14_01"
    assert idle.question == (None if asked_of == "2027-01-14_01" else asked)


@pytest.mark.parametrize("before", ["a run to its end", "a run killed", "no run, ended"])
def test_a_resumed_session_says_how_its_last_run_ended_never_before_any_run(tmp_path, before):
    """The final review's M1: ended with no run since its resume, a session that ran a run
    before its crash said "session ended by …, before any run". A resume restores how its
    last run ended: its end row's reason, or, for a run its process died in, that it
    stopped with its process; "before any run" stays for a session that ran none."""
    folders = _folders(tmp_path)
    if before == "no run, ended":
        first = _made(folders)
        _step(first, _open())
        _step(first, _end(returned=None))
        expected = (f"session ended by {BY}, before any run", "operator")
    else:
        _crashed(folders, "2027-01-14_01", run=True)
        *started, end = _runs(folders[2])
        expected = (end["stopped_because"], end["stop_kind"])
        if before == "a run killed":
            path = folders[2] / "2027-01-14_01" / "xcon" / "runs.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in started))
            expected = ("run 1 stopped with its process; its record holds no end for it", "fault")
    service = _made(folders)

    frame = _step(service, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert (frame.stopped_because, frame.stop_kind) == expected
    ended = _step(service, _end(returned=None))
    assert (ended.phase, ended.stopped_because, ended.stop_kind) == ("awaiting_return", *expected)


def _lowered_live(folders, limit: float) -> None:
    """A session whose out-of-cage limit was lowered to `limit` during its run -- a
    page's `set`, or `wlx console --set out_of_cage=…`, which `Session.set` takes as it
    takes any ceiling -- and whose process then stopped, with no end and no return."""
    first = _made(folders, link=_Script({3: [SetParameter(name="out_of_cage", value=limit, by=BY)]}))
    _step(first, _open())
    _step(first, _start())
    _run_to_its_end(first)
    assert first.session.spec.bounds.value("out_of_cage") == limit


def test_an_out_of_cage_limit_lowered_during_the_session_is_the_resumed_sessions(tmp_path):
    """The final review's I2: a limit the session had lowered was reverted to its
    animal's file on resume, silently, though spec §3 says a session's limits do not
    change across a crash."""
    folders = _folders(tmp_path)
    _lowered_live(folders, 3600.0)
    service = _made(folders)

    frame = _step(service, ResumeSession(by=BY, session_id="2027-01-14_01"))

    assert service.session.spec.bounds.value("out_of_cage") == 3600.0
    assert frame.out_of_cage_limit_s == 3600.0


def test_a_stranded_session_past_its_lowered_limit_is_refused_though_inside_its_files(tmp_path):
    """The final review's I2: the past-limit check reads the limit the session had, not
    its animal's file's -- an hour past a limit lowered to one hour, seven inside eight."""
    folders = _folders(tmp_path)
    _lowered_live(folders, 3600.0)
    wall = _Wall()
    service = _made(folders, wall=wall)
    (found,) = service.stranded
    wall.at = found.left_at + 3600 + 1

    why = _resume_refused(service, "2027-01-14_01")

    assert why == (
        "out_of_cage: subject 'testmonk' has been out of its cage 3601 s against a "
        "ceiling of 3600; record its return with End session instead"
    )
    assert [(s.resumable, s.why) for s in _step(service).stranded] == [(False, why)]


@pytest.mark.parametrize(
    ("was", "now", "named"),
    [
        ('"reward_correct": Ceiling(value=0.05, maximum=10.0',
         '"reward_correct": Ceiling(value=0.05, maximum=9.0', "reward_correct"),
        ('Floor(value=20.0, unit="mL")', 'Floor(value=25.0, unit="mL")', "daily_fluid"),
        (
            '"out_of_cage": Ceiling(',
            '"reward_error": Ceiling(value=0.0, maximum=1.0, unit="mL"),\n        "out_of_cage": Ceiling(',
            "reward_error",
        ),
    ],
)
def test_a_stranded_session_whose_animals_bounds_changed_is_refused_naming_what(
    tmp_path, was, now, named
):
    """Plan ruling 3: what `config.json` recorded at open and the bounds loaded now must
    be equal -- a changed ceiling, a changed floor, or an entry added -- since a session's
    limits do not change across a restart."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01")
    path = folders[0] / "testmonk" / "bounds.py"
    assert path.read_text().count(was) == 1
    path.write_text(path.read_text().replace(was, now))
    # `cli._load_bounds` loads through Python's bytecode cache, which a same-size edit in
    # the same second as the open's load does not invalidate (`20.0` to `25.0`).
    shutil.rmtree(path.parent / "__pycache__", ignore_errors=True)
    service = _made(folders)

    why = _resume_refused(service, "2027-01-14_01")

    assert why == (
        f"'testmonk''s bounds changed since session 2027-01-14_01 opened ({named}); a "
        f"session's limits do not change across a restart, so end it instead"
    )
    # A plain refusal (fix round 1 of Task 7): restoring the animal's file makes the
    # session resumable again, so it is never marked otherwise.
    assert [(s.resumable, s.why) for s in _step(service).stranded] == [(True, "")]


def test_a_session_folder_copied_under_another_name_cannot_be_resumed(tmp_path):
    """The final review's M5: its `config.json` names the session it was, and the copy is
    not that session, so it is offered only *end*, saying why."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01")
    shutil.copytree(folders[2] / "2027-01-14_01", folders[2] / "2027-01-14_02")
    service = _made(folders)

    copied = [s for s in _step(service).stranded if s.session_id == "2027-01-14_02"]

    assert [s.resumable for s in copied] == [False]
    assert "config.json names session '2027-01-14_01'" in copied[0].why
    assert "config.json names session '2027-01-14_01'" in _resume_refused(service, "2027-01-14_02")


def test_a_resume_naming_no_stranded_session_is_refused_naming_it(tmp_path):
    service = _service(tmp_path)

    frame = _step(service, ResumeSession(by=BY, session_id="2027-01-14_09"))

    assert _refused(frame) == ["no stranded session '2027-01-14_09' can be resumed"]
    assert list(service.root.iterdir()) == []


def test_a_stranded_session_whose_welfare_record_cannot_be_read_is_refused_saying_so(tmp_path):
    folders = _folders(tmp_path)
    directory = _strand(folders[2])
    with (directory / "welfare_notes.jsonl").open("a") as handle:
        handle.write('{"kind": "retur')
    service = _made(folders)

    why = _resume_refused(service, "2027-01-13_01")

    assert why == (
        "no stranded session '2027-01-13_01' can be resumed: its welfare record cannot be read"
    )


@pytest.mark.parametrize("where", ["relative", "absolute"])
def test_a_resumable_record_whose_animal_is_no_folder_name_runs_nothing_outside_subjects(
    tmp_path, where
):
    """`_close_stranded`'s rule (fix round 1 of Task 7, Critical), for a resume: the
    record's animal becomes a path, and the bounded config there is code. `wlx run
    --subject` took any text before XC-161, and a record may still be hand-edited to name `../outside` or an absolute path;
    nothing outside `--subjects` runs for it, and nothing is written."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01")
    outside = tmp_path / "outside"
    outside.mkdir()
    marker = tmp_path / "ran.txt"
    (outside / "bounds.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n"
    )
    subject = "../outside" if where == "relative" else str(outside)
    directory = folders[2] / "2027-01-14_01" / "xcon"
    config = json.loads((directory / "config.json").read_text())
    (directory / "config.json").write_text(json.dumps({**config, "subject": subject}))
    rows = [{**row, "subject": subject} for row in _rows(folders[2])]
    (directory / "welfare_notes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    service = _made(folders)
    assert [(s.subject, s.resumable) for s in service.stranded] == [(subject, True)]

    why = _resume_refused(service, "2027-01-14_01")

    assert not marker.exists(), "a file outside --subjects ran"
    assert "one folder name" in why and repr(subject) in why


# The controller's ruling on Task 4 (2026-10-01): a record the service cannot read fails
# closed, as `stranded.find` always has -- it never stops `wlx taskd` starting, and never
# crashes `step()`.


def _infinite_trial_number(directory) -> None:
    rows = [json.loads(line) for line in (directory / "trial_starts.jsonl").read_text().splitlines()]
    rows[0]["trial_number"] = float("inf")
    (directory / "trial_starts.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def _bounds_as(bounds):
    def damage(directory) -> None:
        config = json.loads((directory / "config.json").read_text())
        config["bounds"] = bounds(config["bounds"])
        (directory / "config.json").write_text(json.dumps(config))
    return damage


@pytest.mark.parametrize(
    ("damage", "said"),
    [
        (_infinite_trial_number, "OverflowError"),
        (_bounds_as(lambda b: {"ceilings": b["ceilings"]}), "config.json"),
        (_bounds_as(lambda b: [b]), "config.json"),
    ],
    ids=["Infinity in trial_starts", "bounds without minima", "bounds not a mapping"],
)
def test_a_record_the_service_cannot_read_is_stranded_unresumable_and_never_stops_it(
    tmp_path, damage, said
):
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01", run=True)
    damage(folders[2] / "2027-01-14_01" / "xcon")

    service = _made(folders)

    (found,) = _step(service).stranded
    assert (found.session_id, found.left_at is not None, found.resumable) == (
        "2027-01-14_01", True, False,
    )
    assert said in found.why
    assert said in _resume_refused(service, "2027-01-14_01")
    assert isinstance(_step(service), Idle), "the service goes on"


def test_a_record_naming_two_animals_is_refused_before_anything_is_built(tmp_path, monkeypatch):
    """`config.json`'s animal is the one `_build` loads bounds for; the departure row's is
    the one the out-of-cage check holds them to. A record that disagrees with itself is
    refused, naming both, before either becomes a path."""
    folders = _folders(tmp_path, animals=("B", "testmonk"))
    _crashed(folders, "2027-01-14_01")
    path = folders[2] / "2027-01-14_01" / "xcon" / "config.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "subject": "B"}))
    service = _made(folders)
    monkeypatch.setattr(Service, "_build", lambda *_a, **_k: pytest.fail("a session was built"))

    why = _resume_refused(service, "2027-01-14_01")

    assert why == (
        "session 2027-01-14_01's config.json names 'B' and its departure names "
        "'testmonk'; a record that disagrees with itself is not resumed, so end it instead"
    )
    assert isinstance(_step(service), Idle), "the service goes on"


@pytest.mark.parametrize("where", ["restore", "must_stop"])
def test_what_the_out_of_cage_check_raises_is_a_refusal_never_the_services_end(
    tmp_path, monkeypatch, where
):
    """`stranded.restore` refuses a record it cannot hold a return to, by raising
    `Exceeded`; whatever it or `must_stop` raises that way is said, and nothing written."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01")
    service = _made(folders)

    def refuses(*_args, **_kwargs):
        raise Exceeded("the out-of-cage check refused it, in this test")

    monkeypatch.setattr(*((stranded, "restore") if where == "restore" else (Welfare, "must_stop")), refuses)

    assert _resume_refused(service, "2027-01-14_01") == "the out-of-cage check refused it, in this test"
    assert isinstance(_step(service), Idle), "the service goes on"


def _start_row_bounded_as(value):
    def damage(directory) -> None:
        rows = [json.loads(line) for line in (directory / "runs.jsonl").read_text().splitlines()]
        rows[0]["bounded"]["reward_correct"] = value
        (directory / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return damage


def _negative_fluid(directory) -> None:
    lines = [json.loads(line) for line in (directory / "trials.jsonl").read_text().splitlines()]
    lines[0]["fluid_ml"] = -1000.0
    (directory / "trials.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lines))


def _out_of_cage_changed_to(value):
    def damage(directory) -> None:
        with (directory / "parameter_changes.jsonl").open("a") as handle:
            handle.write(json.dumps({"sequence": 1, "name": "out_of_cage", "was": 28800.0,
                                     "now": value, "by": BY_MAP, "run": 0}) + "\n")
    return damage


@pytest.mark.parametrize(
    ("damage", "said"),
    [
        (_start_row_bounded_as(100.0), "'reward_correct' may not exceed 10.0 mL (asked for 100.0)"),
        (_negative_fluid, "a resumed session's commanded fluid is -"),
        (_start_row_bounded_as("0.05"), "must be real number, not str"),
        (_out_of_cage_changed_to(99_999.0), "'out_of_cage' may not exceed 28800.0 s (asked for 99999.0)"),
    ],
    ids=["bounded over its maximum", "negative fluid", "bounded not a number",
         "out-of-cage limit over its maximum"],
)
def test_a_record_the_session_will_not_take_back_is_a_refusal_never_the_services_end(
    tmp_path, damage, said
):
    """Review fix round 1, Important 1: `Session.resume` refuses a value its welfare
    rules refuse -- before its first write -- and a record `find` offers to resume can
    still hold one. Refused, saying it; nothing written; the service goes on."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01", run=True)
    damage(folders[2] / "2027-01-14_01" / "xcon")
    service = _made(folders)
    (found,) = _step(service).stranded
    assert found.resumable, "a record find offers to resume"

    assert said in _resume_refused(service, "2027-01-14_01")
    assert isinstance(_step(service), Idle), "the service goes on"


def _start_row_out_of_cage_as(value):
    def damage(directory) -> None:
        rows = [json.loads(line) for line in (directory / "runs.jsonl").read_text().splitlines()]
        rows[0]["bounded"]["out_of_cage"] = value
        (directory / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return damage


@pytest.mark.parametrize("value", ["x", None, [1]], ids=["a string", "null", "a list"])
def test_a_start_row_whose_out_of_cage_is_no_number_is_a_refusal_never_the_services_end(
    tmp_path, value
):
    """The final re-review's regression: `_resume` applies the restored limit to a copy
    of the loaded bounds before it checks the past-limit stop, and a non-number raised
    `TypeError` out of `step()` there, stopping `wlx taskd`. Refused; nothing written."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01", run=True)
    directory = folders[2] / "2027-01-14_01" / "xcon"
    _start_row_out_of_cage_as(value)(directory)
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    service = _made(folders)
    (found,) = _step(service).stranded
    assert found.resumable, "a record find offers to resume"

    assert "must be real number, not" in _resume_refused(service, "2027-01-14_01")
    assert isinstance(_step(service), Idle), "the service goes on"
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == before, "nothing written"


@pytest.mark.parametrize("sent", ["open", "resume_session"])
@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("BOUNDS = not_defined_anywhere\n", "the session could not be built: NameError: "),
        ("x = 1\n", "must define BOUNDS"),
    ],
    ids=["raises", "defines no BOUNDS"],
)
def test_an_animal_whose_bounds_will_not_load_is_refused_alike_by_an_open_and_a_resume(
    tmp_path, sent, text, said
):
    """Review fix round 1, Important 2: `_open` and `_resume` refuse a session they
    cannot build through one handler (`_built`), so they say the same thing, under
    their own kind, and neither ends the service."""
    folders = _folders(tmp_path)
    if sent == "resume_session":
        _crashed(folders, "2027-01-14_01")
    (folders[0] / "testmonk" / "bounds.py").write_text(text)
    service = _made(folders)

    if sent == "open":
        frame = _step(service, _open())
        assert list(service.root.iterdir()) == []
        why = frame.refusals[-1].why
        assert frame.refusals[-1].name == "open"
    else:
        why = _resume_refused(service, "2027-01-14_01")

    assert said in why
    assert isinstance(_step(service), Idle), "the service goes on"


@pytest.mark.parametrize("sent", ["open", "resume_session"])
@pytest.mark.parametrize("base", ["ValueError", "Exception"], ids=["a refusal", "a fault"])
def test_an_animal_whose_bounds_raise_a_fault_that_cannot_be_said_is_refused_and_the_service_goes_on(
    tmp_path, sent, base
):
    """XC-291: `_built` said what a build raised outside its own containment -- a refusal's own
    sentence through `_sentence`, a fault's through its own `str()` -- so an animal's `bounds.py`
    raising one whose own `str()` raises stopped `wlx taskd` on an open or a resume. Each is
    said by its type (`_sentence_or`, `_said`), refused under its own kind with nothing
    written, and the idle frame publishes."""
    folders = _folders(tmp_path)
    if sent == "resume_session":
        _crashed(folders, "2027-01-14_01")
    (folders[0] / "testmonk" / "bounds.py").write_text(
        f"class Unsayable({base}):\n"
        f"    def __str__(self):\n"
        f"        raise RuntimeError('nor can this be said')\n\n\n"
        f"raise Unsayable()\n"
    )
    service = _made(folders)

    if sent == "open":
        frame = _step(service, _open())
        assert list(service.root.iterdir()) == [] and frame.refusals[-1].name == "open"
        why = frame.refusals[-1].why
    else:
        why = _resume_refused(service, "2027-01-14_01")

    assert why == "the session could not be built: Unsayable"
    assert isinstance(_step(service), Idle), "the service goes on"


#: An animal's `bounds.py` raising, as it loads, a fault at `_said`'s and `_sentence_or`'s
#: edges (XC-291's review, M1): a `str()` raising what is not an `Exception`, a type whose name
#: its metaclass redefines -- to raise, or to give a number -- and a name that is a `str` of its
#: own kind, whose `__format__` raises. `BASE` is the fault's base.
_AT_THE_EDGE = {
    "SystemExit": (
        "class Unsayable(BASE):\n"
        "    def __str__(self):\n"
        "        raise SystemExit('nor can this be said')\n"
    ),
    "a BaseException": (
        "class Unsaid(BaseException):\n"
        "    pass\n\n\n"
        "class Unsayable(BASE):\n"
        "    def __str__(self):\n"
        "        raise Unsaid()\n"
    ),
    "a name that raises": (
        "class Named(type):\n"
        "    @property\n"
        "    def __name__(cls):\n"
        "        raise RuntimeError('nor can this be named')\n\n\n"
        "class Unsayable(BASE, metaclass=Named):\n"
        "    def __str__(self):\n"
        "        raise RuntimeError('nor can this be said')\n"
    ),
    "a name that is a number": (
        "class Named(type):\n"
        "    @property\n"
        "    def __name__(cls):\n"
        "        return 5\n\n\n"
        "class Unsayable(BASE, metaclass=Named):\n"
        "    def __str__(self):\n"
        "        raise RuntimeError('nor can this be said')\n"
    ),
    "a name of its own kind": (
        "class Named(str):\n"
        "    def __format__(self, spec):\n"
        "        raise RuntimeError('nor can this be formatted')\n\n\n"
        "class Unsayable(BASE):\n"
        "    def __str__(self):\n"
        "        raise RuntimeError('nor can this be said')\n\n\n"
        "Unsayable.__name__ = Named('Unsayable')\n"
    ),
}


@pytest.mark.parametrize("edge", list(_AT_THE_EDGE))
@pytest.mark.parametrize("base", ["ValueError", "Exception"], ids=["a refusal", "a fault"])
def test_a_fault_at_the_edge_of_what_can_be_said_is_still_said_by_its_type(tmp_path, base, edge):
    """XC-291's review, M1: XC-291's sites said a fault through `_fault`, which catches only an
    `Exception` from `str()` and reads the type's name through its metaclass, twice -- so a
    `str()` raising `SystemExit` or a bare `BaseException`, or a metaclass whose `__name__`
    raises or is not text, still stopped `wlx taskd` or said a number for the type. They say it
    through `_said` now, which reads the name past the metaclass as a plain `str` (`_type_name`)
    and catches whatever `str()` raises but a `KeyboardInterrupt`: the open is refused, saying
    the type, and the idle frame publishes."""
    folders = _folders(tmp_path)
    (folders[0] / "testmonk" / "bounds.py").write_text(
        _AT_THE_EDGE[edge].replace("BASE", base) + "\n\nraise Unsayable()\n"
    )
    service = _made(folders)

    frame = _step(service, _open())

    assert list(service.root.iterdir()) == [] and frame.refusals[-1].name == "open"
    assert frame.refusals[-1].why == "the session could not be built: Unsayable"
    assert isinstance(_step(service), Idle), "the service goes on"


@pytest.mark.parametrize("base", ["ValueError", "Exception"], ids=["a refusal", "a fault"])
def test_ctrl_c_as_a_fault_is_said_still_ends_wlx_taskd(tmp_path, base):
    """XC-291's review, M1: `_said` and `_sentence_or` catch whatever a fault's `str()` raises
    but a `KeyboardInterrupt` -- Ctrl-C arriving once, as the sentence is said -- which goes on
    out of `step` to `run`'s handler, so Ctrl-C still ends `wlx taskd` as `service`'s docstring
    says; the same `str()` asked again would have answered."""
    folders = _folders(tmp_path)
    (folders[0] / "testmonk" / "bounds.py").write_text(
        f"class Interrupted({base}):\n"
        f"    said = 0\n\n"
        f"    def __str__(self):\n"
        f"        type(self).said += 1\n"
        f"        if type(self).said == 1:\n"
        f"            raise KeyboardInterrupt\n"
        f"        return 'said at the second asking'\n\n\n"
        f"raise Interrupted()\n"
    )
    service = _made(folders)

    with pytest.raises(KeyboardInterrupt):
        _step(service, _open())
    assert list(service.root.iterdir()) == []


#: Appended to an animal's `bounds.py`: its `BOUNDS` remade as a subclass whose own `set`
#: refuses with a sentence that cannot be said (XC-291's review, M3). The file is code, so its
#: bounded config can be any `Bounds`, and a resume asks it to set what the record carries.
_REFUSING_BOUNDS = '''

class Unsayable(ValueError):
    def __str__(self):
        raise RuntimeError("nor can this be said")


class Refusing(type(BOUNDS)):
    def set(self, name, value, by):
        raise Unsayable()


BOUNDS = Refusing(BOUNDS.subject, BOUNDS.ceilings, BOUNDS.minima)
'''


@pytest.mark.parametrize("where", ["the past-limit check", "the resume"])
def test_a_resume_its_bounds_refuse_with_a_sentence_that_cannot_be_said_is_refused_and_the_service_goes_on(
    tmp_path, where
):
    """XC-291's review, M3: `_resume` said its bounds' refusal through `_sentence`, at the
    past-limit check (the out-of-cage limit a record carries, set on a copy of the bounds) and
    at `Session.resume` (each bounded value the record carries), so a `bounds.py` whose `Bounds`
    refuses with a sentence that cannot be said stopped `wlx taskd`. Said by its type now
    (`_sentence_or`): refused, nothing written, the session still stranded, the service on."""
    folders = _folders(tmp_path)
    _crashed(folders, "2027-01-14_01", run=True)
    if where == "the past-limit check":
        _start_row_out_of_cage_as(3600.0)(folders[2] / "2027-01-14_01" / "xcon")
    path = folders[0] / "testmonk" / "bounds.py"
    path.write_text(path.read_text() + _REFUSING_BOUNDS)
    service = _made(folders)

    assert _resume_refused(service, "2027-01-14_01") == "the session could not be resumed: Unsayable"
    assert isinstance(_step(service), Idle), "the service goes on"


# --- the path through two crashes (XC-026 spec §7; plan Task 7) ------------------


def _xy_plan() -> list[Block]:
    """Blocks X then Y, two trials each, every trial paying: four trials a run, and the
    run's third trial opens its second block."""
    return [
        Block(name=name, conditions=[Condition(name.lower(), {}, target=2)],
              counting=EVERY_TRIAL)
        for name in ("X", "Y")
    ]


def _dying(monkeypatch, *, ran: int, began: int) -> list[float]:
    """`taskd.run_trial`, counted across every service in the test. The trial of call
    `ran` runs its frames, and then its process dies: before its outcome, its
    `TRIAL_END` or its line. The trial of call `began` dies as it begins, before its first
    frame. **Each dies by `KeyboardInterrupt`**, which `Service._run` does not contain
    (it is no `Exception`), so it leaves `Service.step` in the middle of the trial; the
    test then drops the service with no `shutdown` -- no end, no return -- as `_Rig`'s
    `crash` leaves one. Unlike a kill, `Session.run`'s `finally` still writes the run's end
    row; `resume.read` reads only start rows, so what a resume restores is the same.
    Returns what each death took with it, in order: the fluid its trial's frames
    commanded, which no line holds."""
    from wl_xcon import taskd

    real, calls, lost = taskd.run_trial, [0], []

    def run_trial(*args, **kwargs):
        calls[0] += 1
        if calls[0] == began:
            lost.append(0.0)
            raise KeyboardInterrupt
        if calls[0] != ran:
            return real(*args, **kwargs)
        welfare = kwargs["effects"].welfare
        before = welfare.commanded
        real(*args, **kwargs)
        lost.append(welfare.commanded - before)
        raise KeyboardInterrupt

    monkeypatch.setattr(taskd, "run_trial", run_trial)
    return lost


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _recorded_fluid(xcon: Path) -> float:
    """The fluid so far as the record holds it (spec §4): every trial line's `fluid_ml`,
    then every hand reward's `ml`, summed in `resume.read`'s order."""
    lines = _jsonl(xcon / "trials.jsonl")
    hand = [row for row in _jsonl(xcon / "controls.jsonl") if row["kind"] == "reward"]
    return sum(float(line["fluid_ml"]) for line in lines) + sum(float(row["ml"]) for row in hand)


def _killed(xcon: Path, run: int) -> None:
    """The record exactly as a kill leaves it (spec §3: "a start row and no end row";
    fix round 1 of Task 7): `Session.run`'s `finally` wrote the interrupted run's end row,
    which a SIGKILL would not have, so it is taken out again."""
    rows = _jsonl(xcon / "runs.jsonl")
    assert (rows[-1]["event"], rows[-1]["run"], rows[-1]["stop_kind"]) == ("end", run, "operator")
    (xcon / "runs.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows[:-1]))


@_contract
def test_two_crashes_and_their_resumes_repeat_no_number_in_one_recording(tmp_path, monkeypatch):
    """XC-026, the path and not the piece (spec §7; the plan's Review Focus 1, 3 and 4).
    One rig-fixed session, three processes, one sync-box recording:

    1. the first opens it and runs run 1 on a block plan, its reward size changed during
       it and a hand reward given while it is paused; a hand reward between runs; then
       run 2, whose third trial, the first of block 4, runs its frames and dies;
    2. the second finds it stranded, resumes it, gives a hand reward, and runs run 3,
       whose second trial dies as it begins;
    3. the third resumes it again, runs run 4, a setting changed in it, and ends it.

    Every card's codes, in order, are one stream, read by wl-preproc's own
    `decode_stream` and `assemble`."""
    from wl_xcon import dio, taskd
    from wl_xcon import service as service_module

    cards: list = []

    class _KeptCard(dio.Simulated):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            cards.append(self)

    # Blocks given in code, this test's own: its task declares no plan (engine build C2b).
    monkeypatch.setattr(
        service_module, "RunSpec", lambda **fields: taskd.RunSpec(**fields, blocks=_xy_plan())
    )
    lost = _dying(monkeypatch, ran=7, began=9)
    folders = _folders(tmp_path)
    xcon = folders[2] / "2027-01-14_01" / "xcon"
    resumed = ResumeSession(by=BY, session_id="2027-01-14_01")

    def wall(seconds_later: float) -> _Wall:
        moved = _Wall()
        moved.at = WALL + seconds_later
        return moved

    # --- the first process ---
    # Run 1's seed gives rewarded and unrewarded trials; run 2's rewards its third, so the
    # first death takes a commanded reward with it.
    seeds = iter([7, 6])
    first = _made(folders, card=_KeptCard, seed=lambda: next(seeds), link=_Script({
        3: [SetParameter(name="reward_correct", value=0.1, by=BY)],
        5: [Pause(by=BY)], 6: [ManualReward(by=BY)], 7: [Resume(by=BY)],
    }))
    _step(first, _open())
    _step(first, _start())
    _run_to_its_end(first)
    _step(first, ManualReward(by=BY))
    with pytest.raises(KeyboardInterrupt):
        _step(first, _start())
    _killed(xcon, run=1)
    departure = first.session.welfare.left_cage_wall_at
    died_with = first.session.welfare.session_total()
    assert lost[0] > 0, "the first death took a reward its trial commanded, and no line holds it"

    # --- the second process: resumed, a hand reward, run 3 dies ---
    second = _made(folders, card=_KeptCard, wall=wall(600))
    assert [(s.session_id, s.resumable, s.left_at) for s in _step(second).stranded] == [
        ("2027-01-14_01", True, departure),
    ]
    frame = _step(second, resumed)
    assert (frame.phase, frame.run_index, frame.resumed_at) == ("between_runs", 1, WALL + 600)
    welfare = second.session.welfare
    assert welfare.left_cage_wall_at == departure, "the clock runs from the first departure"
    assert welfare.session_total() == _recorded_fluid(xcon)
    assert welfare.session_total() == pytest.approx(died_with - lost[0])
    assert second.session.spec.bounds.value("reward_correct") == 0.1
    _step(second, ManualReward(by=BY))
    with pytest.raises(KeyboardInterrupt):
        _step(second, _start())
    _killed(xcon, run=2)
    died_with = welfare.session_total()

    # --- the third process: resumed again, run 4 to its end, and the session ended ---
    third = _made(folders, card=_KeptCard, wall=wall(1200), link=_Script({
        4: [SetParameter(name="reward_correct", value=0.08, by=BY)],
    }))
    frame = _step(third, resumed)
    assert (frame.phase, frame.run_index, frame.resumed_at) == ("between_runs", 2, WALL + 1200)
    welfare = third.session.welfare
    assert welfare.left_cage_wall_at == departure, "the clock runs from the first departure"
    assert welfare.session_total() == _recorded_fluid(xcon)
    assert welfare.session_total() == pytest.approx(died_with - lost[1])
    assert third.session.spec.bounds.value("reward_correct") == 0.1, "run 1's size, twice carried"
    assert welfare.last_delivery_wall_at == WALL + 600, "the second process's hand reward"
    _step(third, _start())
    _run_to_its_end(third)
    assert welfare.session_total() == pytest.approx(_recorded_fluid(xcon)), "each reward once"
    assert isinstance(_step(third, _end()), Idle)

    # --- the recording, as wl-preproc reads it ---
    assert len(cards) == 3, "one card a process"
    stream = [(i * 0.001, word) for i, word in enumerate(w for card in cards for w in card.codes)]
    events = their_events.decode_stream(stream)
    assembly = their_assemble(events)
    escape = their_events.Escape

    def payloads(which) -> list[tuple]:
        return [e.words for e in events
                if isinstance(e, their_events.PayloadEvent) and e.escape is which]

    codes = [e.code for e in events if isinstance(e, their_events.SimpleEvent)]
    assert assembly.errors == []
    # No trial, block or run number repeats: as strobed, and as assembled.
    assert [(high << 16) | low for high, low in payloads(escape.TRIAL_NUMBER)] == list(range(1, 14))
    assert [trial.trial_id for trial in assembly.trials] == list(range(1, 14))
    assert [block for block, _task in payloads(escape.BLOCK_START)] == list(range(1, 8))
    assert [block.block_id for block in assembly.blocks] == list(range(1, 8))
    assert payloads(escape.RUN_START) == [(1, 0), (2, 0), (3, 0), (4, 0)]
    assert [run.run_number for run in assembly.runs] == [1, 2, 3, 4]
    # The two that died never closed: their trial, their block and their run.
    assert [trial.trial_id for trial in assembly.trials if trial.end_s is None] == [7, 9]
    assert [block.block_id for block in assembly.blocks if block.end_s is None] == [4, 5]
    assert [run.run_number for run in assembly.runs if run.end_s is None] == [2, 3]
    assert codes.count(4137) == 2, "SESSION_RESUMED, once at each resume"
    # Spec §8a item 2: a rig-fixed resume fixes the head again, with no release between:
    # the one release comes after the last fixation.
    last_fixed = len(codes) - 1 - codes[::-1].index(4128)
    assert codes.index(4129) > last_fixed, "no HEAD_RELEASED before the last HEAD_FIXED"
    assert (codes.count(4128), codes.count(4129)) == (3, 1)

    # --- the record ---
    lines = _jsonl(xcon / "trials.jsonl")
    numbers = [line["trial_number"] for line in lines]
    assert numbers == sorted(set(numbers)), "strictly increasing"
    started = [row["trial_number"] for row in _jsonl(xcon / "trial_starts.jsonl")]
    assert started == list(range(1, 14))
    assert sorted(set(range(1, numbers[-1] + 1)) - set(numbers)) == [7, 9], "the gaps are the deaths"
    # Each line joins the trial its number names, inside the block and the run it names.
    for line in lines:
        (trial,) = [t for t in assembly.trials if t.trial_id == line["trial_number"]]
        (block,) = [b for b in assembly.blocks if b.start_s <= trial.start_s <= b.last_s]
        (run,) = [r for r in assembly.runs if r.start_s <= trial.start_s <= r.last_s]
        assert (block.block_id, run.run_number) == (line["block_in_session"], line["run_in_session"])
    assert [(row["event"], row["run"]) for row in _jsonl(xcon / "runs.jsonl")] == [
        ("start", 0), ("end", 0), ("start", 1), ("start", 2), ("start", 3), ("end", 3),
    ], "each run that died has its start row and no end row, as a kill leaves it"
    runs = [row for row in _jsonl(xcon / "runs.jsonl") if row["event"] == "start"]
    assert [row["bounded"]["reward_correct"] for row in runs] == [0.05, 0.1, 0.1, 0.1]
    changes = _jsonl(xcon / "parameter_changes.jsonl")
    assert [(row["sequence"], row["run"]) for row in changes] == [(1, 0), (2, 3)], "none repeats"
    hand =[row["where"] for row in _jsonl(xcon / "controls.jsonl") if row["kind"] == "reward"]
    assert [where.split(" before")[0] for where in hand] == [
        "given while paused", "given between runs", "given between runs",
    ]
    assert _kinds(folders[2]) == [
        "departure", "session opened", "session resumed", "session resumed", "returned",
        "session ended",
    ]
    assert [(row["by"], row["how"]) for row in _rows(folders[2]) if row["kind"] == "session resumed"] == [
        (BY_MAP, "wlx taskd"),
    ] * 2


# --- wlx taskd -----------------------------------------------------------------


def _only(root) -> str:
    """The one session under `root`: `wlx taskd --sync-box simulated` numbers it on this host's
    own day, which a test does not fix (`tests/_sync.py` fixes its own box's)."""
    (folder,) = [path.name for path in root.iterdir()]
    return folder


def _taskd_args(folders, *extra, link="tcp://127.0.0.1:0,tcp://127.0.0.1:0") -> list[str]:
    subjects, tasks, root = folders
    return [
        "taskd", "--rig", RIG_FILE, "--subjects", str(subjects), "--tasks", str(tasks),
        "--root", str(root), "--link", link, *extra,
    ]


def test_wlx_taskd_refuses_an_allocation_without_the_codes_its_sessions_strobe(tmp_path):
    """Plan decision 12: the provisional allocation, used when `--allocation` is omitted,
    has none of them."""
    with pytest.raises(SystemExit, match="HEAD_FIXED, HEAD_RELEASED, PARAM_CHANGED, RUN_START, RUN_END"):
        main(_taskd_args(_folders(tmp_path)))


def test_wlx_taskd_refuses_a_folder_that_is_not_one_and_a_remote_bind(tmp_path, monkeypatch):
    folders = _folders(tmp_path)
    missing = (folders[0], tmp_path / "no-tasks", folders[2])

    def served(self, stop):
        # Both refusals come before the service serves. Without this, a refusal that
        # stopped refusing would serve until interrupted, and the test would hang
        # rather than fail: the b3a-1 full sweep's `_binds_beyond_this_machine`
        # timeout (2026-09-30).
        raise AssertionError("wlx taskd served when it should have refused")

    monkeypatch.setattr(Service, "serve", served)

    with pytest.raises(SystemExit, match="--tasks .* is not a folder"):
        main(_taskd_args(missing, "--allocation", ALLOCATION))
    with pytest.raises(SystemExit, match="refusing to bind"):
        main(_taskd_args(folders, "--allocation", ALLOCATION,
                         link="tcp://0.0.0.0:0,tcp://127.0.0.1:0"))


def test_wlx_taskd_display_process_off_linux_refuses_at_open(tmp_path, monkeypatch):
    """`wlx taskd --display process` off Linux runs on `display.Absent`, whose sentence reaches the
    console's refusal of every open (CLAUDE.md: a missing consumer raises); `--display noop`, the
    default, opens at the rig file's refresh. Linux is pretended away, so this runs everywhere."""
    import platform

    from wl_xcon import display

    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    seen = []

    def serve(self, stop):
        seen.append(self.display)
        self._open(_open(departure=time.strftime("%Y-%m-%dT%H:%M:%S")))
        seen.append(self.refusals[-1].why if self.refusals else self.session)
        if self.session is not None:
            seen.append(self.session.spec.frame_period)
            self.shutdown()

    monkeypatch.setattr(Service, "serve", serve)

    assert main(_taskd_args(_folders(tmp_path / "a"), "--allocation", ALLOCATION, "--display",
                            "process")) == 0
    absent, why = seen
    assert isinstance(absent, display.Absent)
    assert why == ("the display process is not running: no display mode: the display process runs "
                   "on Linux only, and this computer runs Darwin")
    assert not any((tmp_path / "a" / "sessions").iterdir())

    seen.clear()
    assert main(_taskd_args(_folders(tmp_path / "b"), "--allocation", ALLOCATION, "--sync-box",
                            "simulated")) == 0
    noop, session, period = seen
    assert isinstance(noop, display.NoOp) and noop.mode() == display.NoOp.at(RIG).mode()
    assert session is not None and period == 1 / 240
    with pytest.raises(SystemExit):
        main(_taskd_args(_folders(tmp_path / "c"), "--allocation", ALLOCATION, "--display", "gpu"))


def test_wlx_taskd_serves_until_interrupted_and_says_what_it_left_open(tmp_path, monkeypatch, capsys):
    folders = _folders(tmp_path)

    def serve(self, stop):
        # This service reads this host's clock, not `WALL`: the departure is typed from it.
        self._open(_open(departure=time.strftime("%Y-%m-%dT%H:%M:%S")))
        raise KeyboardInterrupt

    monkeypatch.setattr(Service, "serve", serve)

    assert main(_taskd_args(folders, "--allocation", ALLOCATION, "--sync-box", "simulated")) == 130
    assert _kinds(folders[2], _only(folders[2]))[-2:] == ["return not recorded", "session ended"]
    assert "the return to the cage was not recorded" in capsys.readouterr().err


def test_wlx_taskd_stopped_by_a_fault_records_why_the_return_was_not_and_raises_it(
    tmp_path, monkeypatch, capsys
):
    """Fix round 1 of Task 7: only Ctrl-C recorded the open session's return as not
    recorded. A fault out of the loop now records why too, then goes on to the caller."""
    folders = _folders(tmp_path)
    passes = []

    def step(self):
        if not passes:
            passes.append(1)
            # This service reads this host's clock, not `WALL`.
            self._open(_open(departure=time.strftime("%Y-%m-%dT%H:%M:%S")))
            return
        raise RuntimeError("the card stopped answering")

    monkeypatch.setattr(Service, "step", step)

    with pytest.raises(RuntimeError, match="the card stopped answering"):
        main(_taskd_args(folders, "--allocation", ALLOCATION, "--sync-box", "simulated"))
    rows = _rows(folders[2], _only(folders[2]))
    assert [row["kind"] for row in rows][-2:] == ["return not recorded", "session ended"]
    assert "RuntimeError: the card stopped answering" in rows[-2]["reason"]
    assert "the return to the cage was not recorded" in capsys.readouterr().err


class _Nameless(type):
    """A metaclass whose classes' `__name__` raises."""

    @property
    def __name__(cls):
        raise RuntimeError("nor can this be named")


class _Unnamed(Exception, metaclass=_Nameless):
    """A fault whose type's name raises, through its metaclass (XC-291's review, M1)."""


@pytest.mark.parametrize(
    ("fault", "said"),
    [
        (_Unsayable(), "_Unsayable"),
        (_Unnamed("the card stopped answering"), "_Unnamed: the card stopped answering"),
    ],
    ids=["its sentence raises", "its type's name raises"],
)
def test_wlx_taskd_stopped_by_a_fault_that_cannot_be_said_still_records_the_return_as_not_recorded(
    tmp_path, monkeypatch, capsys, fault, said
):
    """XC-291: `run`'s handler said the fault before it called `shutdown`, so one whose own
    `str()` raises skipped the rows that make the next start find the session stranded, and
    left with a second fault in the first's place. It is said by its type (`_said`): the open
    session's return is recorded as not recorded, saying why, its end follows, the next start
    finds it stranded, and the fault itself goes on to the caller -- its type's name read past
    its metaclass on stderr too (`_type_name`; the review's M1), so that line never takes the
    fault's place."""
    folders = _folders(tmp_path)
    passes = []

    def step(self):
        if not passes:
            passes.append(1)
            # This service reads this host's clock, not `WALL`.
            self._open(_open(departure=time.strftime("%Y-%m-%dT%H:%M:%S")))
            return
        raise fault

    monkeypatch.setattr(Service, "step", step)

    with pytest.raises(type(fault)) as raised:
        main(_taskd_args(folders, "--allocation", ALLOCATION, "--sync-box", "simulated"))
    assert raised.value is fault
    rows = _rows(folders[2], _only(folders[2]))
    assert [row["kind"] for row in rows][-2:] == ["return not recorded", "session ended"]
    assert rows[-2]["reason"] == f"wlx taskd stopped on a fault with the session open: {said}"
    assert f"taskd: stopped by {said.split(':')[0]} -- the session was open" in capsys.readouterr().err
    assert [found.session_id for found in stranded.find(folders[2])] == [_only(folders[2])]


def test_wlx_taskd_says_at_its_terminal_when_the_calibration_record_will_not_load(
    tmp_path, monkeypatch, capsys
):
    """The second review's Minor 12: the operator who started it sees why, before any page is
    opened, and that sessions run on the default in its place (XC-352's E1)."""
    folders = _folders(tmp_path)
    (tmp_path / "cal.json").write_text("{")
    args = _taskd_args(folders, "--allocation", ALLOCATION)
    args[args.index(RIG_FILE)] = str(naming(tmp_path / "rig", str(tmp_path / "cal.json")))

    def serve(self, stop):
        raise KeyboardInterrupt

    monkeypatch.setattr(Service, "serve", serve)

    assert main(args) == 130
    out = capsys.readouterr().out
    assert "  calibration: refused: the calibration" in out
    assert "sessions run on the default calibration, the sRGB standard, with a warning" in out


def test_wlx_taskd_prints_an_unloadable_records_sentence_safely_at_its_terminal(
    tmp_path, monkeypatch, capsys
):
    """The fix round's item 3: the sentence quotes what `read_calibration` said, a field name
    the record carries among it, so it reaches the terminal through `_printable`, as the
    console prints it -- a field name cannot clear the screen or forge a line."""
    folders = _folders(tmp_path)
    forged = "\x1b[2J\nSTOPPED: forged"
    (tmp_path / "cal.json").write_text(json.dumps({**{name: 0 for name in RECORD_FIELDS}, forged: 1}))
    args = _taskd_args(folders, "--allocation", ALLOCATION)
    args[args.index(RIG_FILE)] = str(naming(tmp_path / "rig", str(tmp_path / "cal.json")))

    def serve(self, stop):
        raise KeyboardInterrupt

    monkeypatch.setattr(Service, "serve", serve)

    assert main(args) == 130
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\nSTOPPED: forged" not in out
    assert "it has \ufffd[2J\ufffdSTOPPED: forged, which a calibration record does not" in out


# --- end to end: a real `wlx taskd` service over ZeroMQ (spec §6.5) ---------------------

#: Ruling 10, as `tests/test_serve.py`'s `CONTROL_TRIAL_BUDGET` sizes it for a session
#: with a mark socket, and each trial paced as it is there (read its comment for why).
E2E_TRIAL_BUDGET = 400
E2E_PACE_S = 0.005
#: How long a wait still looks once the service's thread has gone.
LAST_FRAME_S = 2.0


def _trial_budget(monkeypatch) -> None:
    """`taskd.run_trial` raises past the budget, so a session a mutant left running
    faults and ends; each trial sleeps `E2E_PACE_S` first. `tests/test_serve.py`'s,
    copied for the reason it copies `test_cli.py`'s."""
    from wl_xcon import taskd

    real, left = taskd.run_trial, [E2E_TRIAL_BUDGET]

    def run_trial(*args, **kwargs):
        left[0] -= 1
        if left[0] < 0:
            raise RuntimeError("this session has run more trials than its budget")
        time.sleep(E2E_PACE_S)
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", run_trial)


def _now(seconds_ago: float = 0.0) -> str:
    """A departure or a return typed as a clock time, from this host's clock now."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - seconds_ago))


class _Rig:
    """A real `wlx taskd` service on a thread, its `ZmqLink` built there; a command sender
    that waits for each acknowledgment, as `wlx serve`'s command thread does; and a
    recorder of every frame, as `tests/test_serve.py`'s `_Session.seen` reads one."""

    def __init__(self, tmp_path, monkeypatch, zmq_cleanup, *, folders=None,
                 bounds=EIGHT_HOURS, wall=None):
        from wl_xcon import dio

        _trial_budget(monkeypatch)
        self.cards: list = []
        cards = self.cards

        class _KeptCard(dio.Simulated):
            def __init__(self, *args, **kwargs) -> None:
                super().__init__(*args, **kwargs)
                cards.append(self)

        self._card = _KeptCard
        self.pub, self.rep, self.mark = free_endpoints(3)
        self.folders = folders or _folders(tmp_path, bounds)
        self.wall = wall
        self.stop = threading.Event()
        #: Set by a test to leave without `shutdown`, as a crash would.
        self.crash = False
        self.recorder = zmq_cleanup(ZmqConsole(self.pub, None, settle_s=0.0, receive_timeout_s=0.0))
        self.commands = zmq_cleanup(ZmqCommands(self.rep))
        self.frames: list = []
        self._looked = 0
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self) -> None:
        subjects, tasks, root = self.folders
        with ZmqLink(self.pub, self.rep, self.mark) as link:
            service = Service(
                rig=RIG, rig_path=RIG_FILE, subjects=subjects, tasks=tasks,
                allocation=_load_allocation(Path(ALLOCATION)), allocation_path=ALLOCATION,
                root=root, link=link, card=self._card, wall_clock=self.wall,
                sync_box=_sync.box(root),
            )
            try:
                service.serve(self.stop)
            finally:
                if not self.crash:
                    service.shutdown()

    def send(self, command) -> None:
        self.commands.deliver(command)

    def seen(self, predicate, seconds: float = 10.0):
        """The first frame published, from the last one this returned on, for which
        `predicate` is true -- each read as it arrives. Fails within `seconds`, or within
        `LAST_FRAME_S` once the service's thread has gone. **Ten seconds, not b2a's
        twenty**: a frame is due every `HOUSEKEEPING_S` and these runs are a few trials,
        and a mutant that stops the service answering must fail all five tests inside
        the harness's 300 s with the rest of the suite (Step 3)."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            while self._looked < len(self.frames):
                frame = self.frames[self._looked]
                self._looked += 1
                if predicate(frame):
                    return frame
            try:
                self.frames.append(self.recorder.receive())
                continue
            except TimeoutError:
                pass
            if not self.thread.is_alive():
                deadline = min(deadline, time.monotonic() + LAST_FRAME_S)
            time.sleep(0.005)
        ended = "" if self.thread.is_alive() else "; the service had ended"
        raise AssertionError(f"no frame within {seconds} s satisfied {predicate}{ended}")

    def __enter__(self) -> "_Rig":
        self.thread.start()
        try:
            self.seen(lambda frame: True)  # the subscription is live
        except BaseException:
            # `with` does not call `__exit__` when `__enter__` raises: stop the service here,
            # or its thread keeps its ports until the process ends.
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc_info) -> None:
        if self.thread.is_alive():
            try:
                self.send(Stop(by=Box("e2e-cleanup")))
            except Exception:  # noqa: BLE001 -- best-effort: a run left going is stopped
                pass
        self.stop.set()
        self.thread.join(timeout=30)
        assert not self.thread.is_alive(), "the service did not stop"


def _between(frame) -> bool:
    return isinstance(frame, Telemetry) and frame.phase == "between_runs"


def test_e2e_open_a_session_run_it_twice_and_end_it(tmp_path, monkeypatch, zmq_cleanup):
    """Spec §6.5: open a session, two runs, end it -- over the real link, with the
    simulated animal, card and pump."""
    with _Rig(tmp_path, monkeypatch, zmq_cleanup) as rig:
        rig.send(_open(departure=_now()))
        rig.seen(_between)
        for run in (0, 1):
            rig.send(_start(trials=3))
            rig.seen(lambda f, run=run: _between(f) and f.run_index == run and f.stop_kind == "completed")
        rig.send(_end())
        rig.seen(lambda f: isinstance(f, Telemetry) and f.phase == "closed")
        rig.seen(lambda f: isinstance(f, Idle))

    root = rig.folders[2]
    assert [(r["event"], r["run"]) for r in _runs(root)] == [
        ("start", 0), ("end", 0), ("start", 1), ("end", 1),
    ]
    trials = [
        json.loads(line)
        for line in (root / "2027-01-14_01" / "xcon" / "trials.jsonl").read_text().splitlines()
    ]
    # Each trial's number counts on across the session's two runs (XC-155).
    assert [(trial["run"], trial["trial_number"]) for trial in trials] == [
        (0, 1), (0, 2), (0, 3), (1, 4), (1, 5), (1, 6),
    ]
    codes = rig.cards[0].codes
    assert codes[0] == 4128 and codes[-1] == 4129
    assert codes.count(4135) == codes.count(4136) == 2
    # Each of the six trials opened and closed in the stream (XC-155); numbered 1..6, so
    # no payload word is 32 or 33.
    assert codes.count(32) == codes.count(33) == 6
    # Each run is one block, numbered on across the session, and a run in wl-preproc's
    # terms too (XC-205): after its `RUN_START`, the run escape (0x8006, its number, task
    # code 0, checksum), then its `BLOCK_START`; before its `RUN_END`, its `BLOCK_END` and
    # then the `RUN_END` marker (4) (session-levels spec §4). Read beside the
    # allocation's run codes, which no payload word or checksum here equals, and never
    # found by their own values: trial 3's escape carries a 3 and a 0x8002, and trial
    # 4's a 4.
    assert [codes[i + 1 : i + 9] for i, code in enumerate(codes) if code == 4135] == [
        [0x8006, 1, 0, 0x8007, 0x8002, 1, 0, 0x8003],
        [0x8006, 2, 0, 0x8004, 0x8002, 2, 0, 0x8000],
    ]
    assert [codes[i - 2 : i] for i, code in enumerate(codes) if code == 4136] == [[3, 4], [3, 4]]
    assert _kinds(root) == ["departure", "session opened", "returned", "session ended"]


def test_e2e_the_limit_reached_between_runs_refuses_a_new_run_and_asks_for_the_return(
    tmp_path, monkeypatch, zmq_cleanup
):
    """Spec §6.5. The service's wall is this host's, moved forward by the test once the
    first run has ended, so the ten-minute placeholder limit passes between runs."""
    offset = [0.0]
    with _Rig(tmp_path, monkeypatch, zmq_cleanup, bounds=TEN_MINUTES,
              wall=lambda: time.time() + offset[0]) as rig:
        rig.send(_open(departure=_now(120)))
        rig.seen(_between)
        rig.send(_start(trials=2))
        rig.seen(lambda f: _between(f) and f.run_index == 0 and f.stop_kind == "completed")
        offset[0] = 600.0

        warned = rig.seen(lambda f: _between(f) and f.duration_warning and "ceiling" in f.duration_warning)
        rig.send(_start(trials=2))
        refused = rig.seen(lambda f: _between(f) and any("out of cage" in r.why for r in f.refusals))
        rig.send(_end())
        rig.seen(lambda f: isinstance(f, Idle))

    assert warned.run_index == 0 and refused.run_index == 0, "no second run"
    assert len(_runs(rig.folders[2])) == 2


def test_e2e_a_crash_leaves_the_animal_stranded_and_the_restarted_service_waits_for_its_return(
    tmp_path, monkeypatch, zmq_cleanup
):
    """Spec §6.5: a crash and restart refuses a new session until the stranded animal's
    return is recorded."""
    folders = _folders(tmp_path, EIGHT_HOURS, ("B", "testmonk"))
    with _Rig(tmp_path, monkeypatch, zmq_cleanup, folders=folders) as first:
        first.send(_open(departure=_now()))
        first.seen(_between)
        first.crash = True

    with _Rig(tmp_path, monkeypatch, zmq_cleanup, folders=folders) as second:
        idle = second.seen(lambda f: isinstance(f, Idle))
        assert [s.session_id for s in idle.stranded] == ["2027-01-14_01"]
        second.send(_open(animal="B", departure=_now()))
        second.seen(lambda f: isinstance(f, Idle) and any("return is not recorded" in r.why for r in f.refusals))
        second.send(_end(session_id="2027-01-14_01"))
        second.seen(lambda f: isinstance(f, Idle) and f.stranded == ())
        second.send(_open(animal="B", departure=_now()))
        second.seen(lambda f: isinstance(f, Telemetry) and f.subject == "B")

    assert _kinds(folders[2], "2027-01-14_01") == ["departure", "session opened", "returned"]


def test_e2e_an_unknown_preflight_item_is_acknowledged_by_name_and_found_in_runs_jsonl(
    tmp_path, monkeypatch, zmq_cleanup
):
    """Spec §6.5."""
    with _Rig(tmp_path, monkeypatch, zmq_cleanup) as rig:
        rig.send(_open(departure=_now()))
        rig.seen(_between)
        rig.send(_start(acknowledged=()))
        shown = rig.seen(lambda f: _between(f) and f.preflight is not None)
        rig.send(_start(acknowledged=UNKNOWN))
        rig.seen(lambda f: _between(f) and f.run_index == 0 and f.stop_kind == "completed")

    assert [i.result for i in shown.preflight.items if i.name in UNKNOWN] == ["unknown"] * 3
    start = _runs(rig.folders[2])[0]
    assert {r["name"]: r["acknowledged_by"] for r in start["preflight"] if r["result"] == "unknown"} == {
        "warnings": BY_MAP, "pump calibration": BY_MAP, "eye tracker": BY_MAP,
    }


def test_e2e_the_departure_and_the_return_meet_the_terminals_rules_over_the_wire(
    tmp_path, monkeypatch, zmq_cleanup
):
    """Spec §6.5: every refusal of the departure and the return, through the service as
    through the terminal -- here, one of each over the real link; `test_marks.py` and the
    unit tests above hold every one."""
    with _Rig(tmp_path, monkeypatch, zmq_cleanup) as rig:
        rig.send(_open(departure=_now(-3600)))
        rig.seen(lambda f: isinstance(f, Idle) and any("in the future" in r.why for r in f.refusals))
        far_departure = _now(2 * 3600)
        rig.send(_open(deployment="rig_chaired", departure=far_departure))
        asked = rig.seen(lambda f: isinstance(f, Idle) and f.question is not None)
        rig.send(_open(deployment="rig_chaired", departure=far_departure, answer="confirm"))
        rig.seen(_between)
        # A return before the departure: the far question is asked first (as
        # `marks.take_return` asks it), and once it is confirmed `welfare`'s own refusal speaks.
        before = _now(3 * 3600)
        rig.send(_end(returned=before))
        rig.seen(lambda f: isinstance(f, Telemetry) and f.question is not None)
        rig.send(_end(returned=before, confirm=True))
        rig.seen(lambda f: isinstance(f, Telemetry) and any("having left it at" in r.why for r in f.refusals))
        far_return = _now(3600)
        rig.send(_end(returned=far_return))
        far = rig.seen(lambda f: isinstance(f, Telemetry) and f.question is not None and f.question.answers == ("confirm", "re-type"))
        rig.send(_end(returned=far_return, confirm=True))
        rig.seen(lambda f: isinstance(f, Idle))

    assert asked.question.answers == ("confirm", "amend")
    assert far.question.answers == ("confirm", "re-type")
    # The departure in the future was refused after the box gave its number, which it was told to
    # close and never gives again (XC-460; welfare item 3): the session is the box's next.
    assert sorted(path.name for path in rig.folders[2].iterdir()) == [_sync.number(2)]
    kinds = _kinds(rig.folders[2], _sync.number(2))
    assert kinds == ["departure", "departure confirmed", "session opened", "returned",
                     "return confirmed", "session ended"]


def test_e2e_a_departure_past_the_ceiling_is_refused_by_welfares_sentence_and_marks_nothing(
    tmp_path, monkeypatch, zmq_cleanup
):
    """Spec §6.5, through the service over the wire: no question, no session folder."""
    with _Rig(tmp_path, monkeypatch, zmq_cleanup, bounds=TEN_MINUTES) as rig:
        rig.send(_open(departure=_now(900)))
        refused = rig.seen(lambda f: isinstance(f, Idle) and any("at or outside the limit" in r.why for r in f.refusals))

    assert refused.question is None
    assert list(rig.folders[2].iterdir()) == []


def test_e2e_an_amendment_with_no_reason_or_no_sender_is_refused_and_marks_nothing(
    tmp_path, monkeypatch, zmq_cleanup
):
    """Spec §6.5. The amendment's actor is the command's `by`, which the wire's `_actor`
    refuses when blank before the service sees it, so a blank name is refused there (the
    link's sentence) and a blank reason by `welfare.amend_mark` (the service's)."""
    with _Rig(tmp_path, monkeypatch, zmq_cleanup) as rig:
        far = _now(5 * 3600)
        amend = dict(departure=far, answer="amend", amend_to=_now(600))
        rig.send(_open(departure=far))
        rig.seen(lambda f: isinstance(f, Idle) and f.question is not None)
        rig.send(_open(amend_reason="", **amend))
        no_reason = rig.seen(lambda f: isinstance(f, Idle) and any("no reason" in r.why for r in f.refusals))
        rig.send(_open(by=Box("  "), amend_reason="typed 09:30 for 17:30", **amend))
        no_sender = rig.seen(lambda f: isinstance(f, Idle) and any("must say who sent it" in r.why for r in f.refusals))
        assert no_reason.question is not None and no_sender.question is not None
        assert list(rig.folders[2].iterdir()) == []
        rig.send(_open(amend_reason="typed 09:30 for 17:30", **amend))
        rig.seen(_between)
        rig.send(_end())
        rig.seen(lambda f: isinstance(f, Idle))

    assert _kinds(rig.folders[2]) == ["departure", "departure amended", "session opened",
                                      "returned", "session ended"]


def test_a_run_started_with_no_values_starts_from_the_tasks_own(tmp_path):
    """What a page sends (P4d-2b spec §6.2: "Starting values are the task's own"): no
    values, and the run starts, and runs to its end, at the task's own."""
    service = _service(tmp_path)
    _step(service, _open())

    frame = _step(service, _start(values={}))

    assert (frame.phase, frame.run_index, frame.stop_kind) == ("between_runs", 0, "completed")
    assert _runs(service.root)[0]["resolved"]["fix_hold"] == 0.3


def test_the_hand_reward_works_between_runs_and_while_the_return_is_awaited(tmp_path):
    """PI, 2026-09-29 (P4d-2b spec §6.0), through the service: `tasks/eight_hour_bounds.py`'s
    `reward_correct`, 0.05 mL, once per press, on the frame's fluid total and feed."""
    service = _service(tmp_path)
    _step(service, _open())

    between = _step(service, ManualReward(by=BY))
    _step(service, _end(returned=None))
    awaiting = _step(service, ManualReward(by=BY))

    assert between.fluid_session_ml == pytest.approx(0.05)
    assert between.controls[-1].said == "0.05 mL of reward_correct, given between runs"
    assert awaiting.phase == "awaiting_return"
    assert awaiting.fluid_session_ml == pytest.approx(0.10)
    assert awaiting.controls[-1].said == (
        "0.05 mL of reward_correct, given while the animal's return is awaited"
    )
    assert service.session.card.codes.count(4134) == 2
    assert [r for r in awaiting.refusals if r.name == "reward"] == []


def test_with_no_session_open_a_hand_reward_is_refused_and_says_what_it_waits_for(tmp_path):
    """XC-158 is the button with no session open, a line flush counted to no animal;
    until it is built, a press is refused with its own sentence."""
    service = _service(tmp_path)

    frame = _step(service, ManualReward(by=BY))

    assert frame.refusals == (
        Refused(
            "reward",
            BY,
            "no session is open, so no reward was given: a reward with no session open, "
            "which flushes the line, waits on XC-158",
        ),
    )


def test_during_a_run_a_hand_reward_is_given_at_the_boundary_its_press_is_drained_at(tmp_path):
    """The PI's ruling R-A (2026-12-21): "Any time, except pump still pouring". A press while
    trials run is given at the next boundary, unpaused, `MANUAL_REWARD` strobed and its row saying
    so; giving it *in* the frame it reaches the rig stays XC-157's."""
    link = _Script({2: [ManualReward(by=BY)]})
    service = _service(tmp_path, link=link)

    frame = _step(service, _open(), _start())

    assert [r for r in frame.refusals if r.name == "reward"] == []
    assert 4134 in service.session.card.codes


def test_a_reward_drained_after_the_end_that_records_the_return_gives_nothing(tmp_path):
    """The animal is home once `EndSession` records its return, and the session is closed
    in that pass: a reward drained after it in the same pass finds no session open, and
    is refused with XC-158's sentence -- no fluid, no `MANUAL_REWARD`."""
    service = _service(tmp_path)
    _step(service, _open())
    session = service.session

    frame = _step(service, _end(), ManualReward(by=BY))

    assert isinstance(frame, Idle) and service.session is None
    assert [r for r in frame.refusals if r.name == "reward"] == [
        Refused(
            "reward",
            BY,
            "no session is open, so no reward was given: a reward with no session open, "
            "which flushes the line, waits on XC-158",
        )
    ]
    assert (session.welfare.commanded, session.welfare.deliveries) == (0.0, 0)
    assert 4134 not in session.card.codes


# --- A plan chosen at run start (engine build C2b) ---------------------------------------------

#: A plan of two blocks of `fixation_detection`'s, near then far, each owed two trials.
_PLANS = ('{"short": Plan([Block("near", [Condition("near", {"target_x": 5.0}, target=2)]), '
          'Block("far", [Condition("far", {"target_x": 12.0}, target=2)])]), '
          '"timed": Plan([Block("long", [Condition("near", {"target_x": 5.0}, target=500)])], '
          'time_limit_s=10.0)}')


def test_a_check_is_taken_for_the_plan_it_names_and_lists_the_plans_its_task_offers(tmp_path):
    """Engine build C2b: the plan names reach the page on the pre-flight, which loads the task --
    never by loading every task file on each pass (`Service._tasks`)."""
    service = _service(tmp_path)
    planned_task(service.tasks, _PLANS)
    _step(service, _open())

    planned = _step(service, CheckRun(by=BY, task="planned.py", values=dict(VALUES), plan="short"))
    plain = _step(service, CheckRun(by=BY, task="planned.py", values=dict(VALUES)))
    other = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))

    assert (planned.preflight.plan, planned.preflight.plans) == ("short", ("short", "timed"))
    assert (plain.preflight.plan, plain.preflight.plans) == (None, ("short", "timed"))
    assert (other.preflight.plan, other.preflight.plans) == (None, ())


def test_a_start_from_the_page_plays_its_plan_through_to_the_runs_end_row(tmp_path):
    """Test the path, not the piece (PIT P21): a page's start naming a plan, through
    `Service._start` -- the welfare-listed function whose one new field this is -- its own
    pre-flight and `Session.run`, to the start row naming the plan and the end row saying how each
    block ended."""
    service = _service(tmp_path)
    planned_task(service.tasks, _PLANS)
    _step(service, _open())

    frame = _step(service, _start(task="planned.py", plan="short"))

    start, end = _runs(service.root)
    assert (start["plan"], start["trials"], start["blocks"]) == ("short", None, ["near", "far"])
    assert [(e["block"], e["ended"]) for e in end["block_ends"]] == [("near", "rule"),
                                                                     ("far", "rule")]
    assert (frame.phase, frame.stop_kind, frame.plan) == ("between_runs", "completed", "short")


def test_a_start_naming_a_plan_its_task_lacks_is_refused_by_its_pre_flight(tmp_path):
    """The pre-flight's task checks item fails, so `preflight.gate` refuses the start unchanged and
    `Service._start` gains no branch of its own (the plan's call 11)."""
    service = _service(tmp_path)
    planned_task(service.tasks, _PLANS)
    _step(service, _open())

    frame = _step(service, _start(task="planned.py", plan="long"))

    assert frame.run_index is None and _runs(service.root) == []
    assert ("pre-flight failed, so the run does not start: task checks: the task declares no plan "
            "'long'; its plans are 'short', 'timed'") in _refused(frame)[-1]


def test_a_timed_plan_ends_its_run_as_designed_and_the_session_stays_open(tmp_path):
    """The PI, 2026-10-19: a plan's time limit is no welfare limit; the run ends `completed` with
    its sentence, and the session is back between runs, ready for another."""
    service = _service(tmp_path)
    planned_task(service.tasks, _PLANS)
    _step(service, _open())

    frame = _step(service, _start(task="planned.py", plan="timed"))

    assert (frame.phase, frame.stop_kind) == ("between_runs", "completed")
    assert frame.stopped_because == "the plan's time limit is reached: 10 s of trials"
    again = _step(service, _start())
    assert again.run_index == 1 and again.stop_kind == "completed"


def _running(service) -> list:
    """The frames a run published while it was running."""
    return [f for f in service.link.published if f.phase == "running"]


def test_a_timed_plans_frames_count_the_run_time_left_down_to_nothing(tmp_path):
    """`Session.left`, through a real session: the run's time limit read against the time its
    trials ran (the PI, 2026-10-19), 10 s at the first frame and none at the last; none of it
    between runs, when no block is open."""
    service = _service(tmp_path)
    planned_task(service.tasks, _PLANS)
    _step(service, _open())

    done = _step(service, _start(task="planned.py", plan="timed"))

    frames = _running(service)
    assert (frames[0].run_left_s, frames[0].block_left_s) == (10.0, None)
    assert frames[-1].run_left_s == 0.0
    assert [f.run_left_s for f in frames] == sorted((f.run_left_s for f in frames), reverse=True)
    assert (done.phase, done.plan) == ("between_runs", "timed")
    assert (done.run_left_s, done.block_left_s, done.next_block) == (None, None, None)


def test_a_blocks_time_limit_counts_from_the_block_not_the_run(tmp_path):
    """`Session.left("block")` reads the open block's limit against the time its trials began
    from, not the run's: the second block's 3 s begin at 3 s whatever the first took."""
    # A seed whose simulated animal does not engage on its first trial, which so runs to its 4 s
    # acquisition limit and, with the gap after it, uses up block `a`'s 4 s (since XC-456 the
    # simulated eye's; until then the hazard animal's, with the service's default seed, 7).
    service = _made(_folders(tmp_path), seed=lambda: 2)
    planned_task(service.tasks, (
        '{"t": Plan([Block("a", [Condition("n", {"target_x": 5.0}, target=500)], '
        'time_limit_s=4.0), Block("b", [Condition("f", {"target_x": 12.0}, target=500)], '
        'time_limit_s=3.0)], '
        'time_limit_s=10.0)}'))
    _step(service, _open())

    done = _step(service, _start(task="planned.py", plan="t"))

    frames = _running(service)
    assert [(f.block, f.block_left_s, f.run_left_s) for f in frames[:3]] == [
        ("a", 4.0, 10.0), ("a", 0.0, 5.5), ("b", 3.0, 5.5)]
    assert frames[0].next_block == "b" and frames[-1].next_block is None
    assert frames[-1].block_left_s == 0.0
    # Between runs no block is open: the last run's are not kept (the review, Minor 4).
    assert done.phase == "between_runs" and done.block == "b"
    assert (done.next_block, done.block_left_s, done.run_left_s) == (None, None, None)


def test_a_run_ended_with_blocks_still_to_come_names_no_next_block_between_runs(tmp_path):
    """The scheduler a run leaves is kept, and its next block with it; the frame says none, since
    no block is open (the review of Task 8, Minor 4)."""
    service = _service(tmp_path)
    planned_task(service.tasks, (
        '{"t": Plan([Block("a", [Condition("n", {"target_x": 5.0}, target=500)]), '
        'Block("b", [Condition("f", {"target_x": 12.0}, target=500)])], time_limit_s=3.0)}'))
    _step(service, _open())

    done = _step(service, _start(task="planned.py", plan="t"))

    frames = _running(service)
    assert frames[-1].block == "a" and frames[-1].next_block == "b"
    assert (done.phase, done.stop_kind) == ("between_runs", "completed")
    assert (done.next_block, done.block_left_s, done.run_left_s) == (None, None, None)


def test_a_start_whose_condition_puts_a_target_off_the_screen_is_refused_naming_it(tmp_path):
    """The path, not the piece (CLAUDE.md): `_start` takes its pre-flight for the plan, and
    `beyond` and `values` hold each condition's values to their ranges -- the only guard a planned
    run has against a target off the screen."""
    service = _service(tmp_path)
    planned_task(service.tasks, (
        '{"off": Plan([Block("b", [Condition("away", {"target_x": 16.0, "target_y": 40.0}, '
        'target=1)])])}'))
    _step(service, _open())

    frame = _step(service, _start(task="planned.py", plan="off"))

    assert frame.run_index is None and _runs(service.root) == []
    assert "pre-flight failed, so the run does not start" in _refused(frame)[-1]
    assert "condition 'away'" in _refused(frame)[-1]


def test_a_plan_whose_conditions_all_set_a_number_runs_without_it_sent_a_plain_run_does_not(
        tmp_path):
    """A number every condition of the plan sets needs no starting value (`values`, given the plan);
    the plain run of the same values lacks it and is refused."""
    service = _service(tmp_path)
    path = planned_task(service.tasks, '{"set": Plan([Block("b", [Condition("c", '
                                       '{"target_x": 5.0}, target=1)])])}')
    path.write_text(path.read_text() + (
        "\n_trial = TASK.structures['detection']\n"
        "TASK = _dataclasses.replace(TASK, structures={'detection': _dataclasses.replace(\n"
        "    _trial, params=[_dataclasses.replace(p, start=None) if p.name == 'target_x' else p\n"
        "                    for p in _trial.params])})\n"))
    _step(service, _open())
    sent = {k: v for k, v in VALUES.items() if k != "target_x"}

    plain = _step(service, _start(task="planned.py", values=dict(sent)))
    planned = _step(service, _start(task="planned.py", values=dict(sent), plan="set"))

    assert plain.run_index is None and "'target_x' is used by the task" in _refused(plain)[-1]
    assert (planned.phase, planned.stop_kind) == ("between_runs", "completed")


def test_a_start_whose_place_has_no_value_is_refused_by_its_pre_flight_naming_it(tmp_path):
    """XC-415 (the PI, 2026-10-30: "Refuse to start"; "A stimulus that cannot be drawn is a case
    where the run cannot proceed"), the path, not the piece: a page's start of a task whose cue is
    placed by a setting nobody gave a value fails its pre-flight's starting values, naming the
    setting and the place, and `preflight.gate` refuses it, `Service._start` unchanged; before, the
    run started and the cue could not be drawn. The same task under a plan whose every condition
    sets the cue's place starts and runs to its end."""
    service = _service(tmp_path)
    path = cue_task(service.tasks)
    path.write_text(path.read_text() + (
        "\nfrom wl_xcon.task import Block, Condition, Plan\n"
        "TASK = _cue_dataclasses.replace(TASK, plans={'set': Plan([Block('b', [\n"
        "    Condition('right', {'cue_pos': Polar(8.0, 0.0)}, target=2)])])})\n"))
    _step(service, _open())

    refused = _step(service, _start(task="cue.py"))
    planned = _step(service, _start(task="cue.py", plan="set"))

    assert refused.run_index is None
    assert ("pre-flight failed, so the run does not start: starting values: setting 'cue_pos' "
            "places the position of stimulus 'cue' as state 'await_fix' shows it and has no "
            "value") in _refused(refused)[-1]
    assert (planned.phase, planned.stop_kind, planned.run_index) == ("between_runs", "completed", 0)
    assert [row["plan"] for row in _runs(service.root) if row["event"] == "start"] == ["set"]


def test_a_wlx_run_whose_place_has_no_value_records_nothing_and_leaves_taskd_free(tmp_path):
    """The review of XC-415's fix, I2: `wlx run` of `adaptive_detection` with every setting but
    `target_x` (the target window's and target's x coordinate) was refused by `Session.run`, after
    its departure was marked: the session was stranded (`stranded.find`), with no return asked at
    the terminal, and `wlx taskd` under the same root opened no session for any animal until it was
    ended or resumed. It is refused before the session opens, beside the plan check, so nothing is
    recorded and `wlx taskd` opens a session there."""
    folders = _folders(tmp_path)
    subjects, _, root = folders
    sets = [part for pair in ("fix_acquisition=4.0", "fix_hold=0.3", "response_deadline=0.6",
                              "target_hold=0.2", "fix_window=2.0", "target_window=3.0",
                              "target_contrast=0.5", "target_eccentricity=10.0")
            for part in ("--set", pair)]
    argv = ["run", "tasks/adaptive_detection.py", "--rig", RIG_FILE, "--view", "direct",
            "--kind", "training", "--accept-warnings", "--allocation", ALLOCATION,
            "--bounds", str(subjects / "testmonk" / "bounds.py"), "--root", str(root),
            "--session-id", "2027-01-14_01", "--subject", "testmonk", "--delivered-today", "0",
            "--trials", "2", *sets, "--out-of-cage-at", time.strftime("%H:%M")]

    with pytest.raises(SystemExit) as refused:
        main(argv)

    assert [(s.session_id, s.subject) for s in stranded.find(root)] == []
    assert list(root.iterdir()) == []
    assert refused.value.code == (
        "task refused, session not started, nothing recorded: setting 'target_x' places the x "
        "coordinate of window 'target' and has no value: neither the task nor the run gives it "
        "one, and a window placed by no value cannot be judged, so the run does not start")
    service = _made(folders)
    _step(service, _open())
    assert service.session is not None and service.session.spec.session_id == "2027-01-14_01"


def test_wlx_taskd_says_a_missing_rig_or_allocation_in_a_sentence(tmp_path):
    """XC-145 (fix round 1, I1): as `wlx check` and `wlx run` do, never a FileNotFoundError."""
    folders = _folders(tmp_path)
    missing = str(tmp_path / "missing.py")
    argv = _taskd_args(folders, "--allocation", ALLOCATION)
    for flag, args in (
        ("--rig", argv[:argv.index("--rig") + 1] + [missing] + argv[argv.index("--rig") + 2:]),
        ("--allocation", argv[:argv.index("--allocation") + 1] + [missing]),
    ):
        with pytest.raises(SystemExit) as refused:
            main(args)
        assert isinstance(refused.value.code, str)
        assert flag in refused.value.code and missing in refused.value.code


# --- a live eye source (the eye-calibration block's Task 9) ---------------------------------


class _Quiet:
    """A gaze source that has nothing to say."""

    facts = None

    def poll(self, at):
        return None

    def close(self) -> None:
        pass


def _live(tmp_path, name="openiris:10.0.0.7"):
    from wl_xcon.eye import Newest, SourceFacts

    newest = Newest(_Quiet(), SourceFacts("OpenIris"))
    return _made(_folders(tmp_path), eye_source=newest, eye_source_name=name), newest


def test_a_real_session_with_a_source_has_tracked_worlds_with_eyes_and_one_without_is_as_today(
        tmp_path):
    """The session's worlds read the source (`gaze.Tracked`, given the map in force and the eyes in
    use), carry its facts so the session has gaze, and a trial that asks nothing of gaze is the
    hazard `Subject` as ever; a service with no source leaves the session's worlds as they were."""
    from tasks.calibration import calibration
    from test_gaze import _fitted_mapping
    from wl_xcon.eyes import EyeRule, Eyes
    from wl_xcon.gaze import Tracked
    from wl_xcon.simulate import Subject
    from wl_xcon.task import After, On, Outcome, State, Trial
    from wl_xcon.taskd import RunSpec

    service, newest = _live(tmp_path / "live")
    plain = _service(tmp_path / "plain")
    try:
        _step(service, _open())
        _step(plain, _open())
        assert plain.session.run_world is None and plain.session.eye_facts is None
        run = RunSpec(task=TASK, trials=1, seed=3, values={})
        worlds = service.session.run_world(run)
        assert worlds.facts is newest.facts
        eyes = Eyes(EyeRule(), service.session.spec.frame_period)
        values = {"target_x": 6.0, "target_y": -4.0, "cal_window": 2.0, "fix_acquisition": 3.0,
                  "cal_hold": 2.0, "target_size": 0.3, "lost_for": 2.0}

        seen = worlds(calibration, values, 0, mapping=_fitted_mapping(), eyes=eyes)
        blind = worlds(Trial(start="s", states=[State("s", go=[On(After(0.1), Outcome.CORRECT)])]),
                       {}, 1, mapping=_fitted_mapping(), eyes=eyes)

        assert isinstance(seen, Tracked) and seen.source is newest and seen.eyes is eyes
        assert isinstance(blind, Subject)
        assert service.session._gaze_facts(worlds) is newest.facts
    finally:
        newest.close()


def test_a_preflight_names_the_live_source_and_says_what_is_unmeasured(tmp_path):
    service, newest = _live(tmp_path, "openiris:10.0.0.7:9100")
    try:
        _step(service, _open())

        frame = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))

        item = {i.name: i for i in frame.preflight.items}["eye tracker"]
        assert item.result == "unknown"
        assert "--eye-source openiris:10.0.0.7:9100" in item.said
        assert "no frame waits on it" in item.said and "dev-machine" in item.said
    finally:
        newest.close()


def test_a_demo_or_a_kiosk_is_refused_a_live_source(tmp_path):
    from wl_xcon.eye import Newest

    newest = Newest(_Quiet())
    try:
        with pytest.raises(SystemExit, match="a demo's is the mouse"):
            subjects, tasks, root = _folders(tmp_path)
            Service(rig=RIG, rig_path=RIG_FILE, subjects=subjects, tasks=tasks,
                    allocation=_load_allocation(Path(ALLOCATION)), allocation_path=ALLOCATION,
                    root=root, link=Simulated(), demo_service=True, sync_box=syncbox.Absent(),
                    eye_source=newest)
    finally:
        newest.close()


def test_wlx_taskd_stops_a_bad_eye_source_with_a_sentence_and_closes_a_good_one(
        tmp_path, monkeypatch):
    folders = _folders(tmp_path)

    def served(self, stop):
        raise AssertionError("wlx taskd served when it should have refused")

    monkeypatch.setattr(Service, "serve", served)
    for name, said in (("openirs:1.2.3.4", "is not a gaze source; the form is openiris:HOST"),
                       ("openiris:1.2.3.4:70000", "not a whole number from 1 to 65535")):
        with pytest.raises(SystemExit, match=said) as stopped:
            main(_taskd_args(folders, "--allocation", ALLOCATION, "--eye-source", name))
        assert "Nothing was made" in str(stopped.value)
    assert not any((tmp_path / "sessions").iterdir())

    held = []

    def served_once(self, stop):
        held.append(self.eye_source)
        assert self.eye_source.alive and self.eye_source_name == "openiris:127.0.0.1:9"

    monkeypatch.setattr(Service, "serve", served_once)

    assert main(_taskd_args(folders, "--allocation", ALLOCATION, "--eye-source",
                            "openiris:127.0.0.1:9")) == 0
    (source,) = held
    assert not source.alive and source.source._socket is None, "closed as the service ended"
