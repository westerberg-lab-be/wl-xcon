"""The open's host-clock warning (lab-time spec §4, plan Task 5; the PI: "Warn for unknown too"):
whenever the host clock is not confirmed synchronized, a session is asked to accept
`warnlist.HOST_CLOCK` -- at the open (`Service.open_warnings`, so `Service._open` asks it), on the
idle list within `service.HOST_CLOCK_EVERY_S`, with a resumed session's first run, by `wlx run`'s
list and by `wlx demo`, which accepts what the idle frame lists. A warning in every kind, never a
refusal.

**Paths, not pieces** (spec §10): the service's open, resume and runs go through `Service.step`
over an in-process link; `wlx run` through `cli.main`; `wlx demo`'s open through its own
`_Demo.open` against an in-process demo service. The suite's fixture (`tests/conftest.py`) gives
this process a synchronized reading, so each test that wants another injects it:
`Service._host_clock_reading` on one service, or `hostclock.for_warning` where the cache itself is
under test."""

from __future__ import annotations

import json
import threading
import time
from datetime import date
from pathlib import Path

import pytest

from _rig import PATH as RIG_FILE
from _sessions import OPEN_ACCEPTED, WALL
from test_lab_time_clock import no_new_thread
from test_service import (
    BY,
    TASK,
    VALUES,
    _end,
    _folders,
    _jsonl,
    _made,
    _open,
    _refused,
    _run_to_its_end,
    _start,
    _step,
)
from wl_xcon import hostclock, link, service as service_module, warnlist
from wl_xcon.cli import main
from wl_xcon.findings import SESSION_KINDS
from wl_xcon.hostclock import Reading
from wl_xcon.link import (CheckRun, Idle, ManualReward, ResumeSession, Simulated, Stop,
                          Telemetry)
from wl_xcon.service import Service

#: The PI's sentence, which every one of the warning's sentences ends with (spec §4).
SYNC_BOX = ("If the sync box fails, the eye tracker and cameras cannot be placed on this "
            "session's clock")
#: The session the service tests open.
SESSION = "2027-01-14_01"


#: The entry point itself, kept from the suite's fixture.
_FOR_ROW = hostclock.for_row


def _unknown() -> Reading:
    return hostclock.unread(WALL)


def _host_clock_rows(folder: Path) -> list[dict]:
    path = folder / SESSION / "xcon" / "warnings.jsonl"
    return [row for row in _jsonl(path) if row["code"] == warnlist.HOST_CLOCK] if path.exists() else []


def _asked(frame) -> list:
    return [row for row in frame.warnings if row.code == warnlist.HOST_CLOCK]


# --- the entry ---------------------------------------------------------------------------------


def test_the_entry_for_each_state(monkeypatch):
    """Spec §4: none for a synchronized reading, whatever its source; one, under `host clock` and
    accepted in every kind, for each other state. Its sentence is chosen by the source and whether
    the state is false or unknown alone, so two readings differing in a number give one key, and
    no sentence holds a digit. (`WLX_HOST_CLOCK`, which the suite sets, is cleared here, as on a
    rig: `test_a_reading_the_environment_suppressed_says_so` is the other case.)"""
    monkeypatch.delenv(hostclock.ENV, raising=False)
    for source in ("chrony", "kernel", "none", "test"):
        assert warnlist.of_host_clock(Reading(source, True, 0.25, 0.5, WALL)) == []

    said = {}
    for source in ("chrony", "kernel", "none", "test"):
        for synchronized in (False, None):
            (entry,) = warnlist.of_host_clock(Reading(source, synchronized, None, None, WALL))
            assert (entry.code, entry.accepted_in) == ("host clock", SESSION_KINDS)
            assert warnlist.HOST_CLOCK == "host clock"
            assert entry.detail.endswith(". " + SYNC_BOX)
            assert not any(character.isdigit() for character in entry.detail), entry.detail
            for other in (Reading(source, synchronized, 0.003, None, WALL),
                          Reading(source, synchronized, None, 1.5, WALL),
                          Reading(source, synchronized, -2.0, 7.0, WALL + 3600.0)):
                (again,) = warnlist.of_host_clock(other)
                assert again.key == entry.key, "a number never changes the key"
            said[(source, synchronized)] = entry.detail[: -len(SYNC_BOX) - 1]

    assert said == {
        ("chrony", False): "this computer's clock is not synchronized (as chrony reports it).",
        ("kernel", False): "this computer's clock is not synchronized (as the kernel reports it).",
        ("chrony", None): ("this computer's clock could not be confirmed synchronized (chrony "
                           "answered without a state)."),
        ("kernel", None): ("this computer's clock could not be confirmed synchronized (the kernel "
                           "answered without a state)."),
        ("none", None): ("this computer's clock could not be confirmed synchronized: no time "
                         "daemon could be read."),
        # A source no rig reads (`none` never says false; `test` is the suite's): its state alone.
        ("none", False): "this computer's clock is not synchronized.",
        ("test", False): "this computer's clock is not synchronized.",
        ("test", None): "this computer's clock could not be confirmed synchronized.",
    }


def test_a_reading_the_environment_suppressed_says_so(monkeypatch):
    """**The whole-build review's M5.** On a host where `WLX_HOST_CLOCK=unread` is set, nothing
    was asked: the warning says the variable is set, so a person diagnosing a rig is not told
    that no daemon could be read. It says this only for a reading of nothing (`none`, unknown),
    one key for that state, and the row's shape and source are unchanged."""
    nothing = Reading("none", None, None, None, WALL)
    monkeypatch.setenv(hostclock.ENV, "unread")
    (entry,) = warnlist.of_host_clock(nothing)
    assert entry.detail == (
        "this computer's clock could not be confirmed synchronized: WLX_HOST_CLOCK=unread is "
        "set, so no time daemon was asked. " + SYNC_BOX)
    assert entry.key == warnlist.of_host_clock(Reading("none", None, None, None, WALL + 9))[0].key
    (chrony,) = warnlist.of_host_clock(Reading("chrony", False, None, None, WALL))
    assert "WLX_HOST_CLOCK" not in chrony.detail, "a reading that was taken is said as it is"

    for value in ("", "anything-else"):
        monkeypatch.setenv(hostclock.ENV, value)
        (entry,) = warnlist.of_host_clock(nothing)
        assert "no time daemon could be read" in entry.detail and "WLX_HOST_CLOCK" not in entry.detail


def _judged(verdict, reason, synchronized=True, source="wl-clock") -> Reading:
    return Reading(source, synchronized, None, None, WALL, hostclock.Judged(verdict, reason))


def test_wl_clocks_verdict_decides_where_there_is_one():
    """XC-930: `ok` alone gives none, whatever `synchronized` says; each other verdict gives one, in
    every kind, with wl-clock's reason. A reason's figures never reach the key, and a clock's name
    does."""
    assert warnlist.of_host_clock(_judged("ok", "following", None)) == []

    def said(*args, **kwargs):
        (entry,) = warnlist.of_host_clock(_judged(*args, **kwargs))
        assert (entry.code, entry.accepted_in) == ("host clock", SESSION_KINDS)
        assert entry.detail.endswith(". " + SYNC_BOX)
        return entry.detail[: -len(SYNC_BOX) - 1]

    assert said("degraded", "following nothing now", False) == (
        "this computer's clock is not fully confirmed: following nothing now.")
    assert said("down", "the clock may be 12 ms off") == said("down", "the clock may be 340 ms off") == (
        "this computer's clock is not good enough for lab time: the clock may be … ms off.")
    assert said("unknown", "wl-clock gave no answer", source="chrony") == (
        "this computer's clock could not be confirmed synchronized: wl-clock gave no answer.")
    assert said("unknown", "wl-clock gave no answer", False, "chrony") == (
        "this computer's clock is not synchronized: wl-clock gave no answer.")
    assert said("degraded", None) == (
        "this computer's clock is not fully confirmed (as wl-clock reports it).")
    assert said("degraded", "this clock is -380 ns ahead by PTP, 1.5 ns by NTP") == (
        "this computer's clock is not fully confirmed: this clock is … ns ahead by PTP, … ns by NTP.")
    named = "PTP follows another clock, 001122.fffe.334455, not the lab clock at 192.0.2.1"
    assert said("degraded", named).endswith(f": {named}.")


def test_the_longest_reason_fits_an_open():
    (entry,) = warnlist.of_host_clock(_judged("down", "x" * hostclock.REASON_LIMIT))
    assert len(entry.detail) <= link.NOTE_LIMIT


def test_a_clock_just_started_warns_and_clears_by_itself(tmp_path, monkeypatch):
    """wl-clock says `degraded` for up to a minute after chrony starts, counting the seconds. What the
    idle frame offered still opens a session after a reading with another count; and once a reading is
    `ok` the idle list holds nothing of it, with nobody doing anything."""
    now = [_judged("degraded", "chrony started 8 s ago", False)]
    monkeypatch.setattr(hostclock, "for_warning", lambda read_at: now[0])
    folders = _folders(tmp_path)
    service = _made(folders)
    offered = tuple((row.code, row.detail) for row in _step(service).warnings)
    assert [detail for code, detail in offered if code == "host clock"] == [
        f"this computer's clock is not fully confirmed: chrony started … s ago. {SYNC_BOX}"]
    now[0] = _judged("degraded", "chrony started 59 s ago")
    service.wall_clock.at = WALL + 60.0
    assert len(_asked(_read(service))) == 1
    now[0] = _judged("ok", "following the lab clock")
    service.wall_clock.at = WALL + 120.0
    assert _asked(_read(service)) == []

    now[0] = _judged("degraded", "chrony started 31 s ago")
    service.wall_clock.at = WALL + 180.0
    _read(service)
    assert isinstance(_step(service, _open(accepted=offered)), Telemetry)


# --- the open ------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", SESSION_KINDS)
def test_the_open_asks_it(tmp_path, kind):
    """Spec §4: an unknown reading is offered at the open in every kind. Accepting the rest alone
    is refused by `_open`'s own sentence, naming it, with nothing recorded; accepting it too opens,
    and `warnings.jsonl` records it as accepted at the open."""
    folders = _folders(tmp_path)
    service = _made(folders)
    service._host_clock_reading = _unknown
    (entry,) = warnlist.of_host_clock(_unknown())

    refused = _step(service, _open(session_kind=kind))

    assert isinstance(refused, Idle) and service.session is None
    assert [row.detail for row in _asked(refused)] == [entry.detail], "listed once, as offered"
    assert (f"a session opens once its warnings are accepted, and these are not, as they read "
            f"now: host clock: {entry.detail}. Nothing was recorded") in _refused(refused)[-1]
    assert not (folders[2] / SESSION).exists()

    opened = _step(service, _open(session_kind=kind, accepted=OPEN_ACCEPTED + (entry.key,)))

    assert isinstance(opened, Telemetry) and opened.session_id == SESSION
    (row,) = _host_clock_rows(folders[2])
    assert (row["detail"], row["how"], row["session_kind"]) == (entry.detail, "open", kind)


def test_a_synchronized_clock_asks_nothing_at_the_open(tmp_path):
    folders = _folders(tmp_path)
    service = _made(folders)

    assert isinstance(_step(service, _open()), Telemetry)
    assert _host_clock_rows(folders[2]) == []


# --- the idle list -------------------------------------------------------------------------------


class _Clock:
    """`hostclock.for_warning`, its state set by a test, each read counted."""

    def __init__(self) -> None:
        self.synchronized: bool | None = True
        self.reads: list[float] = []

    def __call__(self, read_at: float) -> Reading:
        self.reads.append(read_at)
        return Reading("chrony", self.synchronized, None, None, read_at)


def _read(service):
    """A pass, which starts a new reading of the host clock when one is due; that reading waited
    for; and the next pass's frame, which holds it."""
    _step(service)
    if service._host_clock_thread is not None:
        service._host_clock_thread.join(5.0)
    return _step(service)


def test_the_idle_list_follows_the_clock_within_a_minute(tmp_path, monkeypatch):
    """Spec §4: the service reads the clock as it starts, and again, on a thread of its own, at
    the first pass `HOST_CLOCK_EVERY_S` on its wall after its last reading; the idle list takes
    the host-clock entry from the reading held on every pass, while the calibration's rows are
    still listed once a calendar day (the engine B plan, call 27)."""
    clock = _Clock()
    monkeypatch.setattr(hostclock, "for_warning", clock)
    listed = []
    real = Service.calibration_warnings
    monkeypatch.setattr(Service, "calibration_warnings",
                        lambda self: listed.append(self.wall_now()) or real(self))
    service = _made(_folders(tmp_path))
    wall = service.wall_clock

    assert service_module.HOST_CLOCK_EVERY_S == 60.0
    assert _asked(_step(service)) == []
    clock.synchronized = None
    wall.at = WALL + 30.0
    assert _asked(_step(service)) == [], "the reading is kept for a minute"
    wall.at = WALL + 59.5
    assert _asked(_step(service)) == []
    wall.at = WALL + 60.0
    rows = _asked(_read(service))
    assert len(rows) == 1, "listed within a minute and a pass"
    (row,) = rows
    (entry,) = warnlist.of_host_clock(Reading("chrony", None, None, None, WALL))
    assert (row.code, row.detail, row.accepted_in) == (entry.code, entry.detail, SESSION_KINDS)
    assert clock.reads == [WALL, WALL + 60.0]
    wall.at = WALL + 61.0
    assert [r.detail for r in _asked(_step(service))] == [entry.detail]
    clock.synchronized = True
    wall.at = WALL + 125.0
    assert _asked(_read(service)) == []
    assert clock.reads == [WALL, WALL + 60.0, WALL + 125.0]

    days = {date.fromtimestamp(at) for at in (WALL, WALL + 125.0)}
    assert len(listed) == len(days), "the calibration's rows, once a calendar day"


def test_a_state_that_changes_before_the_open_is_asked_again(tmp_path, monkeypatch):
    """Review Focus 4: synchronized as the idle frame lists, unknown by the open (as at boot). The
    open refuses with `_open`'s sentence, naming the host clock; the idle list shows the new state
    within `HOST_CLOCK_EVERY_S` and a pass; the same open sent again accepting what the idle list now offers
    opens, the open and the idle list offering one key."""
    clock = _Clock()
    monkeypatch.setattr(hostclock, "for_warning", clock)
    folders = _folders(tmp_path)
    service = _made(folders)
    wall = service.wall_clock

    idle = _step(service)
    assert _asked(idle) == []
    accepted = tuple((row.code, row.detail) for row in idle.warnings)
    clock.synchronized = None
    wall.at = WALL + 60.0
    _read(service)

    refused = _step(service, _open(accepted=accepted))

    assert service.session is None
    assert "these are not, as they read now: host clock: " in _refused(refused)[-1]
    (row,) = _asked(refused)
    again = _step(service, _open(accepted=tuple((r.code, r.detail) for r in refused.warnings)))

    assert isinstance(again, Telemetry) and again.session_id == SESSION
    (recorded,) = _host_clock_rows(folders[2])
    assert (recorded["detail"], recorded["how"]) == (row.detail, "open")


# --- a resumed session ---------------------------------------------------------------------------


def test_a_resumed_session_asks_it_with_its_first_run(tmp_path):
    """Spec §4, Call 6: a session opened while synchronized and resumed on an unknown reading is
    asked with its first run -- once, by every run's pre-flight's listing of `open_warnings` -- and
    its start records it. A resume is never refused for it."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    second = _made(folders)
    second._host_clock_reading = _unknown
    (entry,) = warnlist.of_host_clock(_unknown())

    resumed = _step(second, ResumeSession(by=BY, session_id=SESSION))
    checked = _step(second, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    started = _step(second, _start())

    assert resumed.phase == "between_runs" and _refused(resumed) == []
    item = {i.name: i for i in checked.preflight.items}["warnings"]
    assert item.result == "unknown"
    head = item.said.split("): ")[0]
    assert "host clock" in head and "host clock ×" not in head, "asked once"
    assert item.said.count(f"host clock: {entry.detail}") == 1
    assert started.run_index == 0
    (row,) = _host_clock_rows(folders[2])
    assert (row["detail"], row["how"]) == (entry.detail, "start")


def test_a_resume_waiting_for_its_return_asks_nothing(tmp_path):
    """Spec §4: a session resumed waiting for its return runs nothing, so it is never asked; its
    return closes it."""
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    _step(first, _start())
    _run_to_its_end(first)
    assert _step(first, _end(returned=None)).phase == "awaiting_return"
    second = _made(folders)
    second._host_clock_reading = _unknown

    frame = _step(second, ResumeSession(by=BY, session_id=SESSION))

    assert frame.phase == "awaiting_return" and _refused(frame) == []
    assert frame.preflight is None
    closed = _step(second, _end())
    assert isinstance(closed, Idle) and second.stranded == []
    assert _host_clock_rows(folders[2]) == []


# --- wlx run -------------------------------------------------------------------------------------


def _run_argv(tmp_path, *extra: str) -> list[str]:
    return [
        "run", "tasks/fixation_detection.py", "--rig", RIG_FILE, "--view", "direct",
        "--kind", "training", "--allocation", "tasks/allocation.py",
        "--bounds", "tasks/reference_bounds.py", "--root", str(tmp_path),
        "--session-id", SESSION, "--subject", "testmonk",
        "--out-of-cage-at", time.strftime("%H:%M"), "--delivered-today", "0",
        "--trials", "2",
        *(item for name, value in VALUES.items() for item in ("--set", f"{name}={value}")),
        *extra,
    ]


def test_wlx_run_lists_it(tmp_path, monkeypatch, capsys):
    """Spec §4: `wlx run` adds it to the open's list. Without `--accept-warnings` the session does
    not start, naming it; with the flag it is shown whole, accepted and recorded."""
    monkeypatch.setattr(hostclock, "for_warning", hostclock.unread)
    (entry,) = warnlist.of_host_clock(_unknown())

    with pytest.raises(SystemExit) as refused:
        main(_run_argv(tmp_path))

    assert f"host clock: {entry.detail}" in str(refused.value.code)
    assert not (tmp_path / SESSION).exists()

    assert main(_run_argv(tmp_path, "--accept-warnings", "--as", "jake")) == 0

    assert f"  warning accepted: host clock: {entry.detail}" in capsys.readouterr().out.splitlines()
    (row,) = _host_clock_rows(tmp_path)
    assert (row["detail"], row["how"]) == (entry.detail, "--accept-warnings")


def test_wlx_run_on_a_synchronized_clock_lists_nothing_of_it(tmp_path, capsys):
    assert main(_run_argv(tmp_path, "--accept-warnings")) == 0
    assert "host clock" not in capsys.readouterr().out
    assert _host_clock_rows(tmp_path) == []


# --- wlx demo ------------------------------------------------------------------------------------


class _InProcess:
    """`wlx demo`'s console, in this process: each command queued on a demo service's own link,
    and each frame the last its next pass publishes."""

    def __init__(self, service: Service) -> None:
        self.service = service

    def deliver(self, command) -> None:
        self.service.link.queue(command)

    def receive(self):
        self.service.step()
        return self.service.link.published[-1]


def test_a_demo_prints_and_accepts_it(tmp_path, capsys):
    """Spec §4: a demo does not skip host-clock matters. `wlx demo` accepts each warning the idle
    frame lists, as a person would on the page, and prints it: on a host where the clock is not
    confirmed synchronized, every demo's open prints and accepts this one, and opens."""
    from test_demo_service import _demo_service

    from wl_xcon import demo
    from wl_xcon.actor import Box
    from wl_xcon.welfare import Deployment

    served = _demo_service(tmp_path)
    # `wlx demo`'s departure is this computer's clock now, to the minute: the service's wall too.
    served.wall_clock.at = time.time() + 60.0
    served._host_clock_reading = _unknown
    (entry,) = warnlist.of_host_clock(_unknown())
    folder = tmp_path / "wlx-demo-x"
    folder.mkdir()
    made = demo._Demo(folder, -1, Box("t"))
    made.frames = made.commands = _InProcess(served)

    made.open(view="direct", deployment=Deployment.RIG_FIXED, kind="training")

    out = capsys.readouterr().out.splitlines()
    assert f"wlx demo: warning accepted: host clock: {entry.detail}" in out
    assert served.session is not None and served.session.spec.session_id == made.session_id
    rows = [json.loads(line) for line in (
        served.root / made.session_id / "xcon" / "warnings.jsonl").read_text()
        .splitlines()]
    assert [(r["detail"], r["how"]) for r in rows if r["code"] == "host clock"] == [
        (entry.detail, "open")]


# --- no command waits on chrony ------------------------------------------------------------------


def test_a_manual_reward_beside_a_pre_flight_never_waits_for_chrony(tmp_path, monkeypatch):
    """The PI's ruling for the drawings (2026-11-25), applied here: a Stop or a manual reward is
    never noticeably delayed by background checking. A pre-flight due a new reading of the host
    clock, chrony stubbed to take `hostclock.CHRONY_TIMEOUT_S`, and a manual reward drained after
    it in the same pass: the reward is given before chrony answers, the pre-flight taking the
    reading the service already holds."""
    folders = _folders(tmp_path)
    service = _made(folders)
    _step(service, _open())
    release, answered = threading.Event(), []

    def slow(read_at):
        release.wait(hostclock.CHRONY_TIMEOUT_S)
        answered.append(read_at)
        return Reading("chrony", True, None, None, read_at)

    monkeypatch.setattr(hostclock, "for_warning", slow)
    service.wall_clock.at = WALL + 61.0
    try:
        frame = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)),
                      ManualReward(by=BY))
        given, waited = service.session.welfare.session_total(), list(answered)
        _step(service)
    finally:
        release.set()
        reader = getattr(service, "_host_clock_thread", None)
        if reader is not None:
            reader.join(5.0)

    assert frame.preflight is not None, "the pre-flight was taken in that pass"
    assert given == pytest.approx(0.05), "the reward was given"
    assert waited == [], "the pass waited for chrony"
    assert answered == [WALL + 61.0], "chrony read once, in the background, not again meanwhile"


class _StopsARun(Simulated):
    """A person's Stop, sent at the first boundary of a run once `armed`."""

    armed, drains = False, 0

    def drain(self) -> list:
        if self.armed:
            self.drains += 1
            if self.drains == 3:
                self.queue(Stop(by=BY))
        return super().drain()


@pytest.mark.parametrize("how", ["open", "resume"])
def test_a_stop_and_a_reward_never_wait_for_a_wl_clock_that_hangs(tmp_path, monkeypatch, how):
    """XC-930: a wl-clock that hangs as a session opens, or is resumed. The open or the resume
    returns, a hand reward is given and a run is stopped, all **while the program still hangs** --
    shown by the program's own event, which nothing has set, never by a time."""
    folders = _folders(tmp_path)
    link = _StopsARun()
    if how == "resume":
        _step(_made(folders), _open())
    service = _made(folders, link=link)
    inside, release, answered = threading.Event(), threading.Event(), []

    def hangs(read_at, program):
        inside.set()
        release.wait(20.0)
        answered.append(read_at)
        return Reading("wl-clock", None, None, None, read_at,
                       hostclock.Judged("unknown", hostclock.NO_ANSWER))

    monkeypatch.delenv(hostclock.ENV)
    monkeypatch.setattr(hostclock, "for_row", _FOR_ROW)
    monkeypatch.setattr(hostclock, "installed", lambda: "/opt/wl-clock")
    monkeypatch.setattr(hostclock, "wl_clock", hangs)
    monkeypatch.setattr(hostclock, "chrony", lambda at: Reading("chrony", True, 0.0, 1e-3, at))
    try:
        frame = _step(service, _open() if how == "open"
                      else ResumeSession(by=BY, session_id=SESSION))
        assert isinstance(frame, Telemetry) and inside.wait(5.0)
        _step(service, ManualReward(by=BY))
        assert service.session.welfare.session_total() == pytest.approx(0.05)
        link.armed = True
        stopped = _step(service, _start())
        assert (stopped.phase, stopped.stop_kind) == ("between_runs", "operator")
        assert answered == [] and not release.is_set(), "nothing waited for the program"
        rows = _jsonl(folders[2] / SESSION / "xcon" / hostclock.CLOCK)
        assert rows[-1]["kind"] == "open" and rows[-1]["sync"]["reason"] == hostclock.NOT_YET
    finally:
        release.set()
    assert service.session._opening._read.wait(5.0)
    _step(service)
    rows = _jsonl(folders[2] / SESSION / "xcon" / hostclock.CLOCK)
    assert [row["process"] for row in rows] == ([0] if how == "open" else [0, 1])
    assert (rows[-1]["sync"]["source"], rows[-1]["sync"]["reason"]) == (
        "chrony", hostclock.NO_ANSWER)


def test_a_reader_that_cannot_start_stops_no_step(tmp_path, monkeypatch):
    """No thread to be had for the warning's next reading: the housekeeping pass goes on with the one
    held, asks again at the next, and holds a new one once a thread starts."""
    wall = [WALL]
    service = _made(_folders(tmp_path), wall=lambda: wall[0])
    held = service._host_clock
    with monkeypatch.context() as patched:
        tried = no_new_thread(patched, "wlx host clock")
        wall[0] += service_module.HOST_CLOCK_EVERY_S
        service.step()
        service.step()
        assert len(tried) == 2 and service._host_clock is held
    service.step()
    service._host_clock_thread.join(5.0)
    assert service._host_clock[0] == wall[0]
