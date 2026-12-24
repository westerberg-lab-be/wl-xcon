"""**The kiosk session in `Service`** (the kiosk plan's Task 7; the design §5.2 and §5.9, items 1 and
7, approved by the PI in the UI on 2026-12-06):

1. **One session number for the whole kiosk** (`Service._open`, `Service._end`): a kiosk open takes
   its number from the sync box exactly as a rig open does, after every refusal and before anything
   is written, makes `<sid>/kiosk/` and writes `opened` there; its End writes `closed` and the box
   is told. "One open session" and "none while one is stranded" hold for the kiosk as a whole.
7. **The wire's refusal of `cage_side`, lifted for a kiosk open only** (`link._command_from`, not
   welfare-listed): `cage_side` decodes only with a `kiosk` block, and a `kiosk` block only with
   `cage_side`.

Through the link as the page sends (`Service.step` over `link.Simulated`), on the simulated cage
(`tests/_cage.py`): its camera, panel, card, pump, display and box, and its wall clock.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest

import _cage
import _sync
from _rig import PATH as RIG_FILE
from _rig import RIG
from _sessions import OPEN_ACCEPTED
from test_service import ALLOCATION, BY, EIGHT_HOURS, _end, _open, _refused, _step, _strand
from wl_xcon import actor as actors
from wl_xcon import codes, kiosk, link, touch
from wl_xcon.cli import _load_allocation
from wl_xcon.link import CommandRefused, EndSession, Idle, OpenSession, Telemetry
from wl_xcon.run import Scripted
from wl_xcon.service import TEST_MONKEY, Service

FIRST, SECOND = _sync.number(1), _sync.number(2)
#: A test-only number for RESPONSE_TOUCH, which no allocation here gives (`codes.UNNUMBERED`): the
#: provisional allocation's numbers stop at 4145.
TOUCH_CODE = 4200
ENROLLED = ("ab01", "cd02")


def _allocation(touch: bool = True):
    allocation = _load_allocation(Path(ALLOCATION))
    if not touch:
        return allocation
    return dataclasses.replace(
        allocation, task_events={**allocation.task_events, TOUCH_CODE: "RESPONSE_TOUCH"})


def _cage_of(tmp_path) -> _cage.Cage:
    return _cage.Cage(tmp_path, [_cage.Animal(animal) for animal in ENROLLED],
                      [_cage.arrive(5.0, "ab01")])


class _Kiosked(Service):
    """**A service whose kiosk lanes play the cage's touch panel**: each lane's trials a
    `touch.World` over `cage.panel`, judged by `cage.contains` (the fixture task's windows where its
    starting values place them), strobing `RESPONSE_TOUCH`. A lane's world over the kiosk's own panel
    is not built (XC-640), so a lane built with none is refused (`kiosk.NO_WORLD`); this gives the
    cage's, test-side, as each kiosk test needs one."""

    def __init__(self, cage, **kwargs) -> None:
        super().__init__(**kwargs)
        self.cage = cage

    def _lane_session(self, kiosk_, animal, *args, **kwargs):
        built = super()._lane_session(kiosk_, animal, *args, **kwargs)
        cage = self.cage
        strobe = touch.response_touch(built.card, self.allocation)
        built.world = lambda trial, values, index: touch.World(
            cage.panel, cage.contains, Scripted({}), strobe=strobe)
        return built


def _service(cage, *, touch: bool = True, apparatus: bool = True, rig_animal: bool = False,
             calibrated: bool = True):
    """A service on `cage`'s apparatus and wall, its box minting above `cage.sessions`, its kiosk
    lanes playing the cage's panel (`_Kiosked`), its pump's dose calibration record the cage's
    unless not `calibrated` (the kiosk plan's Task 11); with `rig_animal`, the test monkey beside the
    cage's animals, with the eight-hour bounds a rig open takes. Without `apparatus`, a rig
    service's: no camera, no panel."""
    if rig_animal:
        (cage.subjects / TEST_MONKEY).mkdir()
        shutil.copy(EIGHT_HOURS, cage.subjects / TEST_MONKEY / "bounds.py")
        shutil.copy("tasks/reference_subject.py", cage.subjects / TEST_MONKEY / "settings.py")
    if apparatus:
        service = _Kiosked(
            cage, rig=RIG, rig_path=RIG_FILE, subjects=cage.subjects, tasks=cage.tasks,
            allocation=_allocation(touch), allocation_path=ALLOCATION, root=cage.sessions,
            link=link.Simulated(), card=lambda: cage.card, pump=lambda: cage.pump,
            wall_clock=cage.clock.wall, display=cage.display, sync_box=cage.box,
            identity=cage.identity, panel=cage.panel, reservoir=cage.reservoir)
        service.dose_calibration = cage.dose_calibration if calibrated else None
        return service
    return Service(
        rig=RIG, rig_path=RIG_FILE, subjects=cage.subjects, tasks=cage.tasks,
        allocation=_allocation(touch), allocation_path=ALLOCATION, root=cage.sessions,
        link=link.Simulated(), card=lambda: cage.card, pump=lambda: cage.pump,
        wall_clock=cage.clock.wall, display=cage.display, sync_box=cage.box,
    )


def _rig_open(cage) -> OpenSession:
    """A rig open for the test monkey, its departure a minute before the cage's wall."""
    departed = datetime.fromtimestamp(cage.clock.wall() - 60).astimezone()
    return _open(departure=departed.isoformat(timespec="seconds"))


def _block(**over) -> "link.KioskOpen":
    fields = dict(cage=_cage.CAGE, group=_cage.GROUP, enrolled=ENROLLED, roster=(),
                  threshold=0.90, grace_s=2.0, frames=200, frame_bytes=64 * 2**20,
                  manual_doses=3)
    fields.update(over)
    return link.KioskOpen(**fields)


def _kiosk_open(**over) -> OpenSession:
    fields = dict(by=BY, session_id="", animal="", deployment="cage_side", view="direct",
                  session_kind="training", departure="", delivered_today=None, answer=None,
                  amend_to=None, amend_reason="", accepted=OPEN_ACCEPTED, kiosk=_block())
    fields.update(over)
    return OpenSession(**fields)


def _log(root: Path, session_id: str = FIRST) -> list[dict]:
    path = root / session_id / "kiosk" / "session.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _kinds(root: Path, session_id: str = FIRST) -> list[str]:
    """The session log's kinds, its `seen` rows left out: each boundary may write one."""
    return [row["kind"] for row in _log(root, session_id) if row["kind"] != "seen"]


def _box_rows(root: Path, session_id: str = FIRST) -> list[dict]:
    path = root / session_id / "kiosk" / "sync_box.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _wire(command: OpenSession) -> dict:
    """`command` as the wire carries it."""
    import msgpack

    return msgpack.unpackb(link._encode_command(command), raw=False)


# --- item 1: one number ----------------------------------------------------------------------------


def test_a_kiosk_open_takes_one_number_and_makes_its_kiosk_folder(tmp_path):
    """The box's number is the kiosk's; its folder holds `kiosk/` alone, whose `session.jsonl`
    starts with `opened`, saying who opened it, the cage, the group and the settings, and whose
    `sync_box.jsonl` says the exchange. No rig session is open, the idle frame names the kiosk,
    and the kiosk numbers trials from one counter."""
    cage = _cage_of(tmp_path)
    service = _service(cage)
    at = cage.clock.wall()

    frame = _step(service, _kiosk_open())

    assert service.session is None and service.kiosk is not None
    assert service.kiosk.session_id == FIRST
    assert isinstance(frame, Idle) and frame.kiosk == FIRST
    assert [verb for verb, _ in cage.box.asked] == ["open"], "one number, asked once"
    assert sorted(path.name for path in cage.sessions.iterdir()) == [FIRST]
    assert sorted(path.name for path in (cage.sessions / FIRST).iterdir()) == ["kiosk"]
    assert _kinds(cage.sessions) == ["opened", "calibration"]
    opened = _log(cage.sessions)[0]
    assert opened["kind"] == "opened" and opened["at"] == at
    assert opened["by"] == actors.to_map(BY)
    assert (opened["cage"], opened["group"]) == (_cage.CAGE, _cage.GROUP)
    assert opened["enrolled"] == list(ENROLLED) and opened["roster"] == []
    assert opened["settings"]["threshold"] == 0.90 and opened["settings"]["grace_s"] == 2.0
    # The finger width its open sent none of: the start value, labeled a placeholder (Task 13b, M1).
    assert opened["settings"]["finger_mm"] is None and opened["finger_mm_placeholder"] is True
    assert opened["finger_width_mm"] == 15.0
    (row,) = _box_rows(cage.sessions)
    assert row["asked"] == "open" and row["answer"]["session_id"] == FIRST
    assert [service.kiosk.next_index() for _ in range(3)] == [1, 2, 3]


def test_a_kiosk_opens_with_the_manual_press_its_console_set(tmp_path):
    """XC-643 (the PI, 2026-12-07, asked in the UI: "Approve"): the doses a manual press gives are a
    console setting at the kiosk's open, carried by its block, not three for every kiosk; the
    `opened` row records them, so a restart resumes with them."""
    cage = _cage_of(tmp_path)
    service = _service(cage)

    _step(service, _kiosk_open(kiosk=_block(manual_doses=5)))

    assert service.kiosk is not None and service.kiosk.settings.manual_doses == 5
    assert _log(cage.sessions)[0]["settings"]["manual_doses"] == 5


def test_a_kiosk_open_is_refused_while_a_session_is_open_or_stranded(tmp_path):
    """"One open session" and "none while stranded" hold for the kiosk as a whole: a kiosk open is
    refused while a rig session or another kiosk is open, or an animal is stranded, and a rig open
    while a kiosk is open; each before the box is asked, nothing written."""
    for case in ("a rig session", "a kiosk", "a stranded animal", "a rig open beside a kiosk"):
        cage = _cage_of(tmp_path / case.replace(" ", "_"))
        if case == "a stranded animal":
            _strand(cage.sessions, "2027-01-13_01")
        service = _service(cage, rig_animal=True)
        first = {"a rig session": _rig_open(cage), "a kiosk": _kiosk_open(),
                 "a rig open beside a kiosk": _kiosk_open()}.get(case)
        if first is not None:
            _step(service, first)
            assert service.session is not None or service.kiosk is not None, case
        held = (service.session, service.kiosk)
        folders = sorted(path.name for path in cage.sessions.iterdir())
        asked = list(cage.box.asked)

        frame = _step(service,
                      _rig_open(cage) if case == "a rig open beside a kiosk" else _kiosk_open())

        assert (service.session, service.kiosk) == held, case
        assert cage.box.asked == asked, f"{case}: the box was asked"
        assert sorted(path.name for path in cage.sessions.iterdir()) == folders, case
        said = " ".join(_refused(frame))
        expected = {"a rig session": f"a session is open for '{TEST_MONKEY}'",
                    "a kiosk": f"a kiosk session is open ({FIRST})",
                    "a stranded animal": "no session opens while an animal's return is not "
                                         "recorded",
                    "a rig open beside a kiosk": f"a kiosk session is open ({FIRST})"}[case]
        assert expected in said, (case, said)


def _no_device():
    raise OSError("no DIO device at /dev/ttyACM0")


@pytest.mark.parametrize("case", ["no camera or panel", "a typed number", "a demo",
                                  "warnings not accepted", "no number from the box",
                                  "a rig deployment", "a card that cannot be made",
                                  "a pump that cannot be made"])
def test_a_refused_kiosk_open_writes_nothing(tmp_path, case):
    """Every refusal a kiosk open has comes before anything is written: a service with no camera
    and no touch panel (a rig's), a typed number, a demo (the demo-mode kiosk is its own path), its
    warnings not accepted, a box that gives no number, a rig's deployment (which the wire refuses
    first, and `_open` again), and a card or a pump whose factory raises, built before the box is
    asked (the Task 7 review's Important finding)."""
    cage = _cage_of(tmp_path)
    service = _service(cage, apparatus=case != "no camera or panel")
    if case == "no number from the box":
        cage.box.faults = ["unreachable"]
    if case == "a card that cannot be made":
        service._card = _no_device
    if case == "a pump that cannot be made":
        service._pump = _no_device
    command = {
        "a typed number": _kiosk_open(session_id=FIRST),
        "a demo": _kiosk_open(demo=True),
        "warnings not accepted": _kiosk_open(accepted=()),
        "a rig deployment": _kiosk_open(deployment="rig_fixed"),
    }.get(case, _kiosk_open())

    frame = _step(service, command)

    assert service.kiosk is None and service.session is None
    assert list(cage.sessions.iterdir()) == []
    said = " ".join(_refused(frame))
    assert {
        "no camera or panel": "no camera and no touch panel",
        "a typed number": "the session number comes from the sync box",
        "a demo": "a demo kiosk",
        "warnings not accepted": "a session opens once its warnings are accepted",
        "no number from the box": "Not opened: ",
        "a rig deployment": "a kiosk session is cage_side, and this open's deployment is "
                            "'rig_fixed'",
        "a card that cannot be made": "OSError: no DIO device at /dev/ttyACM0",
        "a pump that cannot be made": "OSError: no DIO device at /dev/ttyACM0",
    }[case] in said, said
    if case != "no number from the box":
        assert cage.box.asked == [], "refused before the box is asked"


def test_a_kiosk_open_clears_a_departures_question_left_unanswered(tmp_path):
    """A rig open's far departure posed its question and was never answered; a kiosk then opens.
    The question was about an open that did not happen, so the kiosk's idle frame no longer
    carries it."""
    cage = _cage_of(tmp_path)
    service = _service(cage, rig_animal=True)
    far = datetime.fromtimestamp(cage.clock.wall() - 3 * 3600).astimezone()
    asked = _step(service, _open(departure=far.isoformat(timespec="seconds")))
    assert asked.question is not None and service.session is None

    frame = _step(service, _kiosk_open())

    assert service.kiosk is not None and service.question is None
    assert frame.question is None


def test_a_kiosk_open_says_a_session_the_box_closed_for_it(tmp_path):
    """As a rig open does: a box that closed a session to give this one its number (the last kiosk's
    End could not reach the box, so the box still held it) is a warning on the idle feed the kiosk
    opens with, and the feed's earlier refusals are cleared. (A kiosk left open by a stopped `wlx
    taskd` is resumed by the next start instead, since the kiosk plan's Task 12.)"""
    cage = _cage_of(tmp_path)
    service = _service(cage)
    _step(service, _kiosk_open())
    cage.box.faults.append("unreachable")
    _step(service, _end(returned=None))
    assert service.kiosk is None and cage.box.asked[-1] == ("close", FIRST)
    service = _service(cage)
    _step(service, _end(returned=None, session_id="2027-01-13_01"))
    assert _refused(service.link.published[-1]), "a refusal on the idle feed before the open"

    frame = _step(service, _kiosk_open())

    assert service.kiosk.session_id == SECOND and frame.refusals == ()
    (warning,) = frame.controls
    assert warning.kind == "warning" and FIRST in warning.said, warning


def test_a_kiosk_open_whose_warnings_cannot_be_listed_opens_and_says_so(tmp_path, monkeypatch):
    """As a rig open's (the engine B plan, call 31): a fault listing the warnings never refuses
    the open; the kiosk opens with none accepted, and the idle feed says why."""
    cage = _cage_of(tmp_path)
    service = _service(cage)

    def broken(deployment):
        raise RuntimeError("the calibration list is gone")

    monkeypatch.setattr(service, "open_warnings", broken)

    frame = _step(service, _kiosk_open(accepted=()))

    assert service.kiosk is not None and _log(cage.sessions)[0]["accepted"] == []
    assert any("could not be listed" in c.said and "calibration list is gone" in c.said
               for c in frame.controls), frame.controls


def test_a_kiosk_folder_that_cannot_be_made_refuses_the_open_and_releases_its_number(
        tmp_path, monkeypatch):
    """The box gave a number and the kiosk's folder could not be made: the open is refused, saying
    why, and the box is told to close the number, as after a rig departure refused late."""
    cage = _cage_of(tmp_path)
    service = _service(cage)

    def unwritable(self, by, **_):
        raise PermissionError(13, "Permission denied", str(self.directory))

    monkeypatch.setattr(kiosk.Kiosk, "open", unwritable)

    frame = _step(service, _kiosk_open())

    assert service.kiosk is None
    assert [verb for verb, _ in cage.box.asked] == ["open", "close"]
    assert cage.box.asked[-1] == ("close", FIRST)
    assert f"kiosk session {FIRST}'s folder could not be made" in " ".join(_refused(frame))


def test_a_kiosk_open_without_response_touch_is_refused_naming_the_ask(tmp_path):
    """A kiosk strobes `RESPONSE_TOUCH`, which no allocation numbers yet: its open is refused,
    naming the ask (`codes.UNNUMBERED`), before the box is asked or anything is written."""
    cage = _cage_of(tmp_path)
    service = _service(cage, touch=False)

    frame = _step(service, _kiosk_open())

    assert service.kiosk is None
    assert cage.box.asked == [] and list(cage.sessions.iterdir()) == []
    said = " ".join(_refused(frame))
    assert "RESPONSE_TOUCH" in said and codes.UNNUMBERED["RESPONSE_TOUCH"] in said, said


def test_ending_the_kiosk_writes_closed_and_tells_the_box(tmp_path):
    """An End naming another session ends nothing; an End of the kiosk writes `closed` with who
    ended it, then the box is told to close its number (its exchange in `kiosk/sync_box.jsonl`),
    and the next open takes the box's next number."""
    cage = _cage_of(tmp_path)
    service = _service(cage)
    _step(service, _kiosk_open())

    wrong = _step(service, _end(returned=None, session_id="2027-01-13_01"))

    assert service.kiosk is not None and _kinds(cage.sessions) == ["opened", "calibration"]
    assert f"the session open is the kiosk {FIRST}" in " ".join(_refused(wrong))
    assert [verb for verb, _ in cage.box.asked] == ["open"]

    frame = _step(service, _end(returned=None))

    assert service.kiosk is None and isinstance(frame, Idle) and frame.kiosk is None
    assert _kinds(cage.sessions) == ["opened", "calibration", "closed"]
    closed = _log(cage.sessions)[-1]
    assert closed["by"] == actors.to_map(BY) and closed["at"] == cage.clock.wall()
    assert cage.box.asked[-1] == ("close", FIRST)
    assert [row["asked"] for row in _box_rows(cage.sessions)] == ["open", "close"]

    _step(service, _kiosk_open())

    assert service.kiosk.session_id == SECOND


def test_a_kiosk_end_with_a_return_time_ends_it_and_says_none_was_recorded(tmp_path):
    """A kiosk has no departure and no return: an End carrying a return time still ends it (ending
    is never refused for it), and the idle feed says the time was not recorded."""
    cage = _cage_of(tmp_path)
    service = _service(cage)
    _step(service, _kiosk_open())

    frame = _step(service, _end(returned="now"))

    assert service.kiosk is None
    assert _kinds(cage.sessions) == ["opened", "calibration", "closed"]
    said = " ".join(control.said for control in frame.controls)
    assert "records no return" in said, said


def test_a_command_for_a_run_is_refused_while_a_kiosk_is_open(tmp_path):
    """While a kiosk is open, a command for one session's run reaches no lane and nothing else: it
    is refused, saying so, and nothing is written. (A manual reward is the kiosk's own since the
    kiosk plan's Task 9, and given since its Task 11: `tests/test_kiosk_doses.py`.)"""
    cage = _cage_of(tmp_path)
    service = _service(cage)
    _step(service, _kiosk_open())

    frame = _step(service, link.Pause(by=BY),
                  link.ResumeSession(session_id="2027-01-12_01", by=BY))

    said = _refused(frame)
    assert len(said) == 2 and all("a kiosk session is open" in why for why in said), said
    assert cage.pump.delivered == [] and cage.card.codes == []
    assert _kinds(cage.sessions) == ["opened", "calibration"]


def test_a_rig_open_is_unchanged(tmp_path):
    """A rig open on a service that could serve a kiosk is a rig open as before: its session, its
    manifest and `xcon` folder, no `kiosk` folder, and no kiosk on the idle frame once it ends."""
    cage = _cage_of(tmp_path)
    service = _service(cage, rig_animal=True)

    frame = _step(service, _rig_open(cage))

    assert isinstance(frame, Telemetry) and service.kiosk is None
    assert sorted(path.name for path in (cage.sessions / FIRST).iterdir()) == [
        "session_manifest.yaml", "xcon"]
    idle = _step(service, _end())
    assert isinstance(idle, Idle) and idle.kiosk is None


# --- the kiosk's own parts -------------------------------------------------------------------------


def test_a_step_idles_the_display_and_logs_each_change_of_who_is_confirmed(tmp_path):
    """One boundary: the display refreshes once (the cage's clock moves on it, never on the host's),
    and the session log gets a `seen` row each time the confirmed animal changes, never one per
    boundary; the first boundary's included. Each animal's first confirmation opens its lane (the
    kiosk plan's Task 8; `tests/test_kiosk_lanes.py`), and its return opens none again. Each lane's
    trial, which a boundary runs since the kiosk plan's Task 10, ends within its first few frames
    here -- the dot touched at once, its two holds set to 0 s, the distractor touched at the go --
    so the boundaries come as often as the spells change."""
    from wl_xcon import assignment

    cage = _cage.Cage(tmp_path, [_cage.Animal(animal) for animal in ENROLLED],
                      [_cage.arrive(0.05, "ab01"), _cage.unsure(0.10, 0.05),
                       _cage.swap(0.20, "cd02"), _cage.leave(0.30), _cage.unknown(0.35),
                       _cage.several(0.38)])
    for animal in ENROLLED:
        assignment.propose(cage.subjects, animal, {"values": {"fix_hold": 0.0, "target_hold": 0.0}},
                           _cage.STAFF, clock=cage.clock.wall)
        assignment.approve(cage.subjects, animal, _cage.ACKNOWLEDGED, _cage.STAFF,
                           clock=cage.clock.wall)
    service = _service(cage)
    _step(service, _kiosk_open())
    parts = service.kiosk.parts

    def session(*args, **kwargs):
        built = parts.session(*args, **kwargs)
        built.world = lambda trial, values, index: _cage.Played("distractor")
        return built

    service.kiosk.lanes_from(dataclasses.replace(parts, session=session))
    before = cage.clock()
    _step(service)
    assert cage.clock() > before, "each service pass takes one kiosk boundary"
    started = cage.clock()

    for _ in range(100):
        service.kiosk.step()

    assert cage.clock() > started + 0.3
    seen = [(row["animal"], row["seen"]) for row in _log(cage.sessions) if row["kind"] == "seen"]
    assert seen == [(None, "nobody"), ("ab01", "confirmed"), (None, "confirmed"), ("ab01", "confirmed"),
                    ("cd02", "confirmed"), (None, "nobody"), (None, "unknown"),
                    (None, "several")], seen
    assert sorted(service.kiosk.lanes) == ["ab01", "cd02"]
    assert [row["animal"] for row in _log(cage.sessions) if row["kind"] == "lane_opened"] == [
        "ab01", "cd02"]


def test_a_kiosk_never_opens_into_a_folder_that_exists(tmp_path):
    """`Kiosk.open` makes `<sid>/kiosk/` new, so a kiosk never writes into another session's."""
    cage = _cage_of(tmp_path)
    made = kiosk.Kiosk(FIRST, cage.sessions, cage.subjects, cage.group, kiosk.Settings(),
                       cage.identity, cage.panel, cage.card, cage.pump, cage.display, cage.box,
                       wall=cage.clock.wall)
    (cage.sessions / FIRST / "kiosk").mkdir(parents=True)
    with pytest.raises(FileExistsError):
        made.open(BY, session_kind="training")
    assert list((cage.sessions / FIRST / "kiosk").iterdir()) == []


def test_kiosk_settings_are_engineering_defaults_and_refuse_what_cannot_be(tmp_path):
    settings = kiosk.Settings()
    assert (settings.threshold, settings.grace_s, settings.frames, settings.frame_bytes,
            settings.heartbeat_s, settings.heartbeat_timeout_s) == (
        0.90, 2.0, 200, 64 * 2**20, 0.25, 1.0)
    for bad in ({"threshold": 0.0}, {"threshold": 1.5}, {"threshold": float("nan")},
                {"grace_s": -1.0}, {"grace_s": float("inf")}, {"frames": -1}, {"frames": 2.5},
                {"frame_bytes": -1}, {"frame_bytes": True}, {"heartbeat_s": 0.0},
                {"heartbeat_s": 1.0, "heartbeat_timeout_s": 0.5}):
        with pytest.raises(ValueError):
            kiosk.Settings(**bad)


def test_the_lab_day_turns_at_brussels_midnight():
    """Call 7: the lab day is the local date in Europe/Brussels, wl.works' own rule, whatever zone
    this host is in."""
    assert str(kiosk.LAB_ZONE) == "Europe/Brussels"
    midnight = datetime(2027, 1, 15, tzinfo=kiosk.LAB_ZONE).timestamp()
    assert kiosk.lab_day(midnight - 1) == "2027-01-14"
    assert kiosk.lab_day(midnight) == "2027-01-15"
    summer = datetime(2027, 7, 1, tzinfo=kiosk.LAB_ZONE).timestamp()
    assert kiosk.lab_day(summer - 1) == "2027-06-30" and kiosk.lab_day(summer) == "2027-07-01"


def test_the_session_log_appends_rows_of_its_kinds_and_refuses_others(tmp_path):
    log = kiosk.SessionLog(tmp_path / "kiosk")
    log.row("opened", 1.5, by=actors.to_map(BY))
    log.row("lab_day", 2.5, day="2027-01-15")
    rows = [json.loads(line) for line in (tmp_path / "kiosk" / "session.jsonl").read_text()
            .splitlines()]
    assert [(row["kind"], row["at"]) for row in rows] == [("opened", 1.5), ("lab_day", 2.5)]
    assert rows[1]["day"] == "2027-01-15" and "at_local" in rows[0]
    with pytest.raises(ValueError):
        log.row("departure", 3.0)
    with pytest.raises(ValueError):
        log.row("seen", 3.0, at_local="noon")


# --- item 7: the wire ------------------------------------------------------------------------------


def test_a_kiosk_open_crosses_the_wire_whole():
    command = _kiosk_open(kiosk=_block(roster=("cd02",), manual_doses=5))
    assert link._decode_command(link._encode_command(command)) == command
    assert link._decode_command(link._encode_command(_open())) == _open()


def test_cage_side_is_refused_without_a_kiosk_block():
    data = _wire(_kiosk_open())
    data["kiosk"] = None
    with pytest.raises(CommandRefused, match="cage_side opens only as a kiosk session"):
        link._command_from(data)
    del data["kiosk"]
    with pytest.raises(CommandRefused, match="cage_side opens only as a kiosk session"):
        link._command_from(data)


@pytest.mark.parametrize("deployment", ["rig_fixed", "rig_chaired"])
def test_a_kiosk_block_with_a_rig_deployment_is_refused(deployment):
    data = _wire(_kiosk_open())
    data["deployment"] = deployment
    with pytest.raises(CommandRefused, match="a kiosk block opens a cage_side session"):
        link._command_from(data)


@pytest.mark.parametrize("field, value, says", [
    ("enrolled", [], "enrolled"),
    ("enrolled", ["ab01", "ab01"], "enrolled"),
    ("enrolled", ["AB01"], "enrolled"),
    ("roster", ["zz09"], "roster"),
    ("cage", "", "cage"),
    ("threshold", 1.5, "threshold"),
    ("grace_s", "2", "grace_s"),
    ("frames", -1, "frames"),
    # XC-643: the manual press's doses, a whole number from 1, as `kiosk.Settings` holds it.
    ("manual_doses", 0, "manual_doses"),
    ("manual_doses", 2.5, "manual_doses"),
    ("manual_doses", True, "manual_doses"),
    ("manual_doses", None, "manual_doses"),
])
def test_a_malformed_kiosk_block_is_refused(field, value, says):
    data = _wire(_kiosk_open())
    data["kiosk"][field] = value
    with pytest.raises(CommandRefused, match=says):
        link._command_from(data)


def test_a_kiosk_block_without_its_manual_press_is_refused():
    """XC-643: the manual press's doses are on every kiosk block, as its other settings are."""
    data = _wire(_kiosk_open())
    assert data["kiosk"]["manual_doses"] == 3
    del data["kiosk"]["manual_doses"]
    with pytest.raises(CommandRefused, match="manual_doses"):
        link._command_from(data)


@pytest.mark.parametrize("field, value", [
    ("animal", "ab01"), ("departure", "now"), ("answer", "confirm"), ("delivered_today", 0.0),
])
def test_a_kiosk_open_names_no_animal_departure_or_answer(field, value):
    data = _wire(_kiosk_open())
    data[field] = value
    with pytest.raises(CommandRefused, match="a kiosk session names no animal"):
        link._command_from(data)


def test_an_end_command_still_ends_by_session_id():
    """`EndSession` is unchanged on the wire: a kiosk is ended as any session is."""
    end = EndSession(by=BY, session_id=FIRST, returned=None, confirm=False)
    assert link._decode_command(link._encode_command(end)) == end


def test_the_kiosk_commands_are_built_with_their_fields():
    """The kiosk's commands (the plan's Task 7 interfaces), each with its wire kind; routed by the
    tasks that consume them (Tasks 8 to 10)."""
    lane = link.ToLane(animal="ab01", command=link.Pause(by=BY))
    assert lane.KIND == "lane" and lane.command == link.Pause(by=BY)
    assert link.Enroll(on=True, by=BY).on
    assert link.AssertAnimal(animal="ab01", by=BY).animal == "ab01"
    assert link.EndAssertion(by=BY).by == BY
    assert link.EditAssignment(animal="ab01", fields={"task": "t.py"}, by=BY).fields == {
        "task": "t.py"}
    assert link.ApproveAssignment(animal="ab01", acknowledged=("warnings",),
                                  by=BY).acknowledged == ("warnings",)
    acknowledged = link.AcknowledgeRestart(by=BY)
    assert link._decode_command(link._encode_command(acknowledged)) == acknowledged
    kinds = {command.KIND for command in (link.Enroll, link.AssertAnimal, link.EndAssertion,
                                          link.EditAssignment, link.ApproveAssignment,
                                          link.AcknowledgeRestart)}
    assert len(kinds) == 6 and "lane" not in kinds
