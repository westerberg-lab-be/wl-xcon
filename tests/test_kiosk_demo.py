"""**The demo-mode kiosk** (the kiosk plan's Task 13; the kiosk design §6, "a demo-mode kiosk, with
the mouse as touch and keys choosing the confirmed animal ... so the PI can try it before any
hardware").

`wlx demo --kiosk ab01 cd02 TASK` runs `wlx taskd --demo DIR --demo-kiosk ab01 cd02
--demo-kiosk-task TASK` beside `wlx serve`: each animal a demo subject in the demo's own folder
(`service.demo_kiosk_animals`), the page's number keys its camera (`pointer.Keyed`, read between
trials too), the page's mouse its touch panel (`pointer.Panel`), the simulated card and pump, and no
sync box: the kiosk numbered by the demo (`Service._open_demo_kiosk`). Each lane plays the mouse
through the kiosk's own touch world (`pointer.KioskWorlds`, `touch.World` over the mouse).

The service is built here as `wlx taskd` builds it (`service.demo_kiosk_parts`) and driven pass by
pass over an in-process link whose pointer reports arrive at their moments on an injected wall clock
(the demo's pace), so nothing sleeps. Engine test material: no timing claim rests on any number here
(CLAUDE.md).
"""

from __future__ import annotations

import json
import re
import shutil
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from _rig import DIRECT, RIG
from _rig import PATH as RIG_FILE
from test_demo_command import (  # `wlx`, the process tests' fixture
    _ADDRESS, _FOLDER, _LINK, PATIENCE_S, _alive, _post_gaze, wlx,  # noqa: F401
)
from test_touch import _around, _deg, _px
from wl_xcon import cli, codes, encode, identity, link, pointer, run, syncbox, touch, viewport
from wl_xcon import kiosk as kiosk_module
from wl_xcon import service as service_module
from wl_xcon.actor import Box
from wl_xcon.cli import _load_allocation
from wl_xcon.link import EndSession, Idle, KioskOpen, OpenSession
from wl_xcon.task import Touched

ALLOCATION = Path("tasks/allocation.py")
TASK = "touch_task.py"
ANIMALS = ("ab01", "cd02")
DEMO = "demo-20270114-1200"
BY = Box("jake")
#: The fixture task's target and its center dot, where its starting values place them.
TARGET = (8.0, 0.0)
DOT = (0.0, 0.0)
VP = viewport.viewports(RIG, DIRECT)[0]


class _Pace:
    """**The demo's wall clock, injected** (`Service(pace_clock=..., pace_sleep=...)`): its sleep
    moves it on, so a trial's frames move it and nothing sleeps."""

    def __init__(self) -> None:
        self.t = 1_000.0

    def clock(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


class _Page(link.Simulated):
    """**The link, its pointer reports sent by a page at their moments**: each report handed over
    once the demo's clock has reached its moment, one a call, as the gaze socket hands them; the
    number keys' running press counts kept, as the page keeps them."""

    def setup(self, pace: _Pace) -> "_Page":
        self.pace = pace
        self.timed: list = []
        self.seq = 0
        self.presses = [0] * pointer.KEYS
        return self

    def point(self, x: float, y: float, *, at: float | None = None, button: bool = False,
              key: int | None = None, over: bool = True) -> None:
        if key is not None:
            self.presses[key - 1] += 1
        self.seq += 1
        self.timed.append((self.pace.t if at is None else at, pointer.pack(
            self.seq, x, y, over=over, b=False, button=button, held=0, presses=self.presses)))
        self.timed.sort(key=lambda sent: sent[0])

    def gaze_into(self, buffer: bytearray) -> int:
        if not self.timed or self.timed[0][0] > self.pace.t + 1e-9:
            return -1
        message = self.timed.pop(0)[1]
        buffer[: len(message)] = message
        return len(message)


class _Box(syncbox.Absent):
    """**No sync box, watched**: `syncbox.Absent`, which refuses every call, each call counted."""

    def __init__(self) -> None:
        super().__init__()
        self.asked: list = []

    def open(self, *args, **kwargs):
        self.asked.append("open")
        return super().open(*args, **kwargs)

    def close(self, *args, **kwargs):
        self.asked.append("close")
        return super().close(*args, **kwargs)

    def read(self, *args, **kwargs):
        self.asked.append("read")
        return super().read(*args, **kwargs)


def _kiosk(tmp_path, box=None, task=Path("tests/fixtures") / TASK, stream=None, wall=1.8e9,
           animals=ANIMALS):
    """**A demo kiosk's service, as `wlx taskd --demo DIR --demo-kiosk ab01 cd02` builds it**: the
    demo's folder (`demo_folder`), its `animals` (`demo_kiosk_parts`), the touch fixture under its
    `--tasks`, or `task`; the page, its clock and the service, its trial stream `stream`, the
    computer's clock at `wall`."""
    subjects, root = service_module.demo_folder(tmp_path / "demo")
    tasks = tmp_path / "tasks"
    tasks.mkdir(parents=True)
    shutil.copy(task, tasks / task.name)
    pace = _Pace()
    page = _Page().setup(pace)
    rig, stand_in, parts = service_module.demo_kiosk_parts(
        page, RIG, subjects, animals, task.name, tasks, seed=1, clock=pace.clock)
    service = service_module.Service(
        rig=rig, rig_path=RIG_FILE, subjects=subjects, tasks=tasks,
        allocation=_load_allocation(ALLOCATION), allocation_path=str(ALLOCATION), root=root,
        link=page, seed=lambda: 7, wall_clock=lambda: wall, demo_service=True,
        pace_clock=pace.clock, pace_sleep=pace.sleep,
        **({} if box is None else {"sync_box": box}),
        **({} if stream is None else {"trial_stream": stream}), **parts)
    service.stand_in_housings = stand_in
    return service, page, root


def _open(service, page, session_id=DEMO, **block) -> None:
    """The demo kiosk opened as `wlx demo --kiosk` opens it, numbered `session_id`: every warning its
    idle frame lists for a training session accepted; its kiosk block's settings as `block`
    overrides them."""
    service.publish()
    idle = page.published[-1]
    accepted = tuple((row.code, row.detail) for row in idle.warnings
                     if "training" in row.accepted_in)
    page.queue(OpenSession(
        by=BY, session_id=session_id, animal="", deployment="cage_side", view="direct",
        session_kind="training", departure="", delivered_today=None, answer=None, amend_to=None,
        amend_reason="", accepted=accepted, demo=True,
        kiosk=KioskOpen(**{**dict(cage="demo", group="demo",
                                  enrolled=ANIMALS, roster=(),
                                  threshold=0.9, grace_s=2.0, frames=200,
                                  frame_bytes=64 * 2**20, manual_doses=3), **block})))
    service.step()
    assert service.kiosk is not None and service.kiosk.session_id == session_id, service.refusals


def _plays(page: _Page, aim, *, after: float = 0.05) -> None:
    """**One trial of the fixture played as a hand plays it** (its held-dot trial, the kiosk plan's
    Task 13b), its reports timed from the demo's clock now: the button down on the dot `after`
    seconds on, held there with a report every 0.1 s, as a page sends them, through both holds
    (0.3 s each) and the go, let go at 0.9 s, and down on `aim` from 1.0 s to 1.2 s."""
    t = page.pace.t + after
    for k in range(9):
        page.point(*DOT, at=t + 0.1 * k, button=True)
    page.point(*DOT, at=t + 0.9)
    page.point(*aim, at=t + 1.0, button=True)
    page.point(*aim, at=t + 1.1, button=True)
    page.point(*aim, at=t + 1.2)


def _log(root: Path) -> list[dict]:
    return [json.loads(line)
            for line in (root / DEMO / "kiosk" / "session.jsonl").read_text().splitlines()]


def _trials(root: Path, animal: str) -> list[dict]:
    path = root / DEMO / animal / "xcon" / "trials.jsonl"
    if not path.exists():
        return []
    return [row for row in map(json.loads, path.read_text().splitlines()) if "outcome" in row]


def test_a_demo_kiosk_runs_two_animals_by_key(tmp_path):
    """Key 1 says `ab01` is at the screen, between trials: its lane opens from its demo assignment
    and its trial runs, the mouse button its finger, held on the dot through the go and then down
    on the target, `correct`, its own folder holding it. Key 2, between trials, says `cd02`: its
    own lane, its own trial. Each confirmed animal is a `seen` row, the camera the keys."""
    service, page, root = _kiosk(tmp_path)
    _open(service, page)

    page.point(0.0, 0.0, key=1)
    _plays(page, TARGET)
    service.step()
    page.point(0.0, 0.0, key=2)
    _plays(page, TARGET)
    service.step()

    first, second = _trials(root, "ab01"), _trials(root, "cd02")
    assert first and second
    assert first[-1]["outcome"] == "correct" and second[-1]["outcome"] == "correct"
    assert {row["subject"] for row in first} == {"ab01"}
    assert {row["subject"] for row in second} == {"cd02"}
    rows = _log(root)
    assert [row["animal"] for row in rows if row["kind"] == "lane_opened"] == list(ANIMALS)
    seen = [row["animal"] for row in rows if row["kind"] == "seen" and row["seen"] == "confirmed"]
    assert seen == list(ANIMALS)
    assert sorted(path.name for path in (root / DEMO).iterdir()) == ["ab01", "cd02", "kiosk"]


@pytest.mark.parametrize("days", [-30, 365], ids=["a month before", "a year on"])
def test_a_demo_kiosks_placeholder_calibration_is_never_judged_by_its_date(tmp_path, days):
    """The re-review's N2. A demo's pump calibration is a placeholder nobody measured, so it has no
    age: with this computer's clock a year past its date, or a month before it, the kiosk warns of
    neither, and an animal's lane opens and its trial is paid. What says it is no measurement stays:
    the lane's warning that no pump calibration has been measured, on a simulated pump, and the
    session's copy of the record, which calls itself a placeholder and keeps its own date."""
    wrote = date.fromisoformat(service_module.DEMO_KIOSK_CALIBRATION["measured_on"])
    wall = datetime.combine(wrote + timedelta(days=days), datetime.min.time()).timestamp() + 43_200
    service, page, root = _kiosk(tmp_path, wall=wall)
    _open(service, page)
    page.point(0.0, 0.0, key=1)
    _plays(page, TARGET)
    service.step()

    shown = service.kiosk.frame().warnings
    assert [row.detail for row in shown if row.animal == link.KIOSK_ITSELF] == []
    (pump,) = [row.detail for row in shown if row.code == "pump calibration"]
    assert "no pump calibration has been measured" in pump and "the simulator" in pump
    record = json.loads((root / DEMO / "kiosk" / kiosk_module.DOSE_CALIBRATION).read_text())
    assert record == service_module.DEMO_KIOSK_CALIBRATION
    assert "placeholder" in record["measured_by"]
    assert _trials(root, "ab01")[-1]["outcome"] == "correct"
    assert any(row["kind"] == "charged" for row in _log(root))


def test_a_demo_kiosk_takes_the_pump_retry_wait_its_open_sends(tmp_path):
    """A demo kiosk's open carrying a two-minute pump retry wait (`Service._open_demo_kiosk`)
    opens a kiosk whose settings hold it; one sending none gets the PI's ten minutes."""
    service, page, _ = _kiosk(tmp_path / "set")
    _open(service, page, pump_retry_s=120.0)
    assert service.kiosk.settings.pump_retry_s == 120.0
    service, page, _ = _kiosk(tmp_path / "unset")
    _open(service, page)
    assert service.kiosk.settings.pump_retry_s == 600.0


@pytest.mark.parametrize("where", ["dot", "target"])
def test_a_held_click_in_the_demo_runs_one_trial_not_many(tmp_path, where):
    """**The button held down, never let go, for 20 s of the demo's clock** (the PI, 2026-12-07: a
    finger resting must lift and touch again). Held on the dot, it starts one trial, which runs
    through its holds and its go to `no_response` -- the finger never lifted to answer -- and every
    trial after it waits on a new touch the held button never makes, `no_fixation`. Held on the
    target, it starts none. Nothing is paid."""
    service, page, root = _kiosk(tmp_path)
    _open(service, page)
    page.point(0.0, 0.0, key=1)
    service.step()
    begun = page.pace.t
    aim = DOT if where == "dot" else TARGET
    for k in range(200):
        page.point(*aim, at=begun + 0.05 + 0.1 * k, button=True)

    while page.pace.t < begun + 20.0:
        service.step()

    outcomes = [row["outcome"] for row in _trials(root, "ab01")]
    # The first trial, run as key 1 was pressed, ended before the button went down.
    first, held = outcomes[0], outcomes[1:]
    assert first == "no_fixation" and len(held) >= 3, outcomes
    if where == "dot":
        assert held == ["no_response"] + ["no_fixation"] * (len(held) - 1), outcomes
    else:
        assert held == ["no_fixation"] * len(held), outcomes
    assert not [row for row in _log(root) if row["kind"] == "charged"], "a held click was paid"


def test_the_mouse_touches_as_the_panel_does():
    """**The mouse is the kiosk's touch panel** (`pointer.Panel`): put at a pixel's center in degrees
    with its button down, it touches that pixel, and the kiosk's touch world over it answers
    `Touched` as over a panel touched at that pixel (`touch.Simulated`), for 20 points around a
    window's edge, 0.05 degrees of true visual angle inside it and outside it in turn, half inside.
    Its button up, or the pointer off the drawing, touches nothing."""
    from test_pointer import T0, _Clock, _Page as _Reports

    cx, cy, radius = 20.0, 4.0, 2.0
    contains = touch.OnPanel(VP, {"pad": (cx, cy, radius)})
    table = [_px(*_around(cx, cy, radius + (-0.05 if k % 2 == 0 else 0.05), 18.0 * k))
             for k in range(20)]

    by_mouse, by_panel = [], []
    for x_px, y_px in table:
        clock = _Clock()
        reports = _Reports(clock)
        source = pointer.Source(reports.receive, seed=1, noise_deg=0.0)
        mouse = pointer.Panel(source, VP, clock=clock)
        reports.pointer(T0, *_deg(x_px, y_px), button=True)
        source.look()
        touched = mouse.latest()
        assert (touched.x_px, touched.y_px, touched.down) == (x_px, y_px, True)
        world = touch.World(mouse, contains, run.Quiet(), strobe=lambda: None)
        by_mouse.append(world.happened(Touched("pad"), "s", 1))
        panel = touch.World(touch.Simulated([touch.Touch(x_px, y_px, True, 1.0)], lambda: 2.0),
                            contains, run.Quiet(), strobe=lambda: None)
        by_panel.append(panel.happened(Touched("pad"), "s", 1))

        reports.pointer(T0, *_deg(x_px, y_px), button=False)
        source.look()
        assert not mouse.latest().down
        reports.pointer(T0, *_deg(x_px, y_px), button=True, over=False)
        source.look()
        assert not mouse.latest().down

    assert by_mouse == by_panel
    assert by_panel == [k % 2 == 0 for k in range(20)]


def test_a_key_swap_mid_trial_ends_it_animal_changed(tmp_path):
    """`ab01` is at the screen and its trial under way when key 2 is pressed, a second into it: the
    trial ends `animal_changed` on that frame, unpaid, a `swap` row naming both; at the next
    boundary `cd02`'s lane opens and its trial runs."""
    service, page, root = _kiosk(tmp_path)
    _open(service, page)
    page.point(0.0, 0.0, key=1)
    service.step()
    started = len(_trials(root, "ab01"))

    page.point(0.0, 0.0, at=page.pace.t + 1.0, key=2)
    service.step()

    ended = _trials(root, "ab01")
    assert len(ended) == started + 1
    assert ended[-1]["outcome"] == "animal_changed"
    (swap,) = [row for row in _log(root) if row["kind"] == "swap"]
    assert (swap["animal"], swap["to"]) == ("ab01", "cd02")
    assert not [row for row in _log(root) if row["kind"] == "charged"], "the swap was paid"
    service.step()
    assert _trials(root, "cd02")


def test_a_demo_kiosk_never_asks_a_box_or_writes_a_real_folder(tmp_path):
    """A demo kiosk is numbered by the demo and never asks a box, through its open, its trials and
    its End; it writes only in the demo's own folder -- its animals' subjects and its session -- its
    `opened` row says it is a demo, and the tasks folder is only read. `wlx taskd` refuses a demo
    kiosk's flags beside a rig's folders, and a demo kiosk's animal that is no animal ID, before
    anything is made."""
    box = _Box()
    service, page, root = _kiosk(tmp_path, box)
    tasks_before = sorted(path.name for path in (tmp_path / "tasks").iterdir())
    _open(service, page)
    page.point(0.0, 0.0, key=1)
    service.step()
    page.point(*TARGET, button=True)
    service.step()
    page.queue(EndSession(by=BY, session_id=None, returned=None, confirm=False))
    service.step()

    assert service.kiosk is None and box.asked == []
    rows = _log(root)
    assert rows[0]["kind"] == "opened" and rows[0]["demo"] is True
    assert rows[-1]["kind"] == "closed"
    assert isinstance(page.published[-1], Idle) and page.published[-1].kiosk is None
    assert sorted(path.name for path in tmp_path.iterdir()) == ["demo", "tasks"]
    assert sorted(path.name for path in (tmp_path / "tasks").iterdir()) == tasks_before
    assert sorted(path.name for path in (tmp_path / "demo" / "subjects").iterdir()) == sorted(
        [service_module.TEST_MONKEY, *ANIMALS])

    rig_root, rig_subjects = tmp_path / "rig-root", tmp_path / "rig-subjects"
    rig_root.mkdir()
    rig_subjects.mkdir()
    link_four = ",".join(["tcp://127.0.0.1:0"] * 4)
    with pytest.raises(SystemExit) as refused:
        cli.main(["taskd", "--rig", str(RIG_FILE), "--subjects", str(rig_subjects), "--root",
                  str(rig_root), "--tasks", str(tmp_path / "tasks"), "--allocation",
                  str(ALLOCATION), "--link", link_four, "--demo-kiosk", "ab01",
                  "--demo-kiosk-task", TASK])
    assert "beside --demo alone" in str(refused.value)
    with pytest.raises(SystemExit) as refused:
        cli.main(["taskd", "--rig", str(RIG_FILE), "--demo", str(tmp_path / "again"), "--tasks",
                  str(tmp_path / "tasks"), "--allocation", str(ALLOCATION), "--link", link_four,
                  "--demo-kiosk", "AB01", "--demo-kiosk-task", TASK])
    assert "is not an animal ID" in str(refused.value)
    assert list(rig_root.iterdir()) == [] and list(rig_subjects.iterdir()) == []
    assert not (tmp_path / "again").exists()


def test_wlx_demo_kiosk_refuses_what_a_lane_does_not_take(tmp_path, monkeypatch, capsys):
    """`wlx demo --kiosk` refuses, before anything starts (the rig lock never asked), what a lane's
    run does not take -- a plan, a stage, settings, the stereoscope, a chaired head: a lane runs its
    animal's standing assignment, direct view, cage-side -- and an animal that is no animal ID."""
    from wl_xcon import demo

    def asked(**_):
        raise AssertionError("the demo started")

    monkeypatch.setattr(demo._service, "lock_rig", asked)
    task = str(Path("tests/fixtures") / TASK)
    assert cli.main(["demo", task, "--kiosk", "ab01", "--plan", "p", "--no-browser"]) == 1
    assert "--plan cannot be given beside --kiosk" in capsys.readouterr().err
    assert cli.main(["demo", task, "--kiosk", "ab01", "Cd02", "--no-browser"]) == 1
    assert "'Cd02' is not an animal ID" in capsys.readouterr().err


def test_the_page_steers_a_demo_kiosk_and_has_its_field(tmp_path):
    """**Its page steers it** (demo mode §4.5, for a kiosk): while the demo kiosk is open its idle
    frame names it, `wlx serve` takes the page's reports (`Hub.demo_running`), and the page's DEMO
    tag names the kiosk and lets its pointer steer; a demo service's idle frame with no kiosk open
    still takes none. **And its field is drawn between trials**, for the page to point at before a
    key says who is there: a `Drawn` of the kiosk's number."""
    from wl_xcon import serve, web

    service, page, root = _kiosk(tmp_path)
    service.publish()
    closed = page.published[-1]
    hub = serve.Hub(endpoint="tcp://127.0.0.1:1", gaze=True)
    hub.offer(closed)
    assert not hub.demo_running()

    _open(service, page)
    service.step()
    idle = [frame for frame in page.published if isinstance(frame, Idle)][-1]
    assert idle.demo and idle.kiosk == DEMO
    hub.offer(idle)
    assert hub.demo_running()
    tag = web._demo_tag(idle)
    assert 'data-demo="kiosk"' in tag and f'data-session="{DEMO}"' in tag
    assert "data-steerable" in tag
    fields = [frame for frame in page.published if isinstance(frame, link.Drawn)]
    assert fields and fields[-1].session_id == DEMO


def test_a_fault_mid_trial_leaves_the_keys_working(tmp_path, monkeypatch):
    """The Task 13 review, I1: ab01's first trial raises on its third frame. Its lane is stopped and
    the fault said (XC-688), and the kiosk's keys are read again: key 2 says `cd02` is at the
    screen, its lane opens and its trials run, `correct` under the button on the target."""
    service, page, root = _kiosk(tmp_path)
    _open(service, page)
    shown = pointer.KioskScreen.display
    frames = [0]

    def faulting(self, *args, **kwargs):
        frames[0] += 1
        if frames[0] == 3:
            raise RuntimeError("a fault in the task, mid-trial")
        return shown(self, *args, **kwargs)

    monkeypatch.setattr(pointer.KioskScreen, "display", faulting)
    page.point(0.0, 0.0, key=1)
    service.step()
    monkeypatch.setattr(pointer.KioskScreen, "display", shown)
    assert service.kiosk.lanes["ab01"].state == kiosk_module.STOPPED
    assert any(row["kind"] == "fault" for row in _log(root))

    page.point(0.0, 0.0, key=2)
    _plays(page, TARGET)
    service.step()

    assert "cd02" in service.kiosk.lanes
    second = _trials(root, "cd02")
    assert second and second[-1]["outcome"] == "correct", second


def test_a_demo_kiosks_inputs_item_names_its_keys_and_refuses_a_task_waiting_on_inputs():
    """The Task 13 review (the builder's concern 4): a demo kiosk's "demo inputs" item says what its
    keys and button are -- never "no input but the gaze", for a touch task with no gaze -- and fails
    a task waiting on an input, which its number keys, the animals', leave no key for."""
    from test_preflight import _trial_waiting_on
    from wl_xcon import preflight
    from wl_xcon.task import Task

    touched = preflight.demo_inputs(cli._load_task(Path("tests/fixtures") / TASK), ANIMALS)
    assert touched.result == "pass", touched
    assert touched.said == ("a demo kiosk: the number keys say who is at the screen (1 ab01, "
                            "2 cd02), and the mouse button down on the screen is the finger")
    waiting = preflight.demo_inputs(
        Task(structures={"main": _trial_waiting_on("bar")}, default="main"), ANIMALS)
    assert waiting.result == "fail" and "(bar)" in waiting.said, waiting


@pytest.mark.parametrize("inputs", ["none", "one"])
def test_a_demo_kiosks_lane_asks_its_inputs_item(tmp_path, monkeypatch, inputs):
    """The Task 13 re-review's N1: **a demo kiosk's lane asks "demo inputs" at its own pre-flight**
    (`Service._preflight`), not only `wlx demo --kiosk`'s check as it starts, so an assignment
    changed while the demo runs is held to it too. The fixture passes, its start record saying the
    keys are its animals; a task the item fails (one waiting on an input, here the item's answer
    for one) opens no lane: `lane_refused`, and no trial."""
    from wl_xcon import preflight

    if inputs == "one":
        monkeypatch.setattr(preflight, "demo_inputs", lambda task, animals=(): preflight
                            .PreflightItem(preflight.DEMO_INPUTS, preflight.FAIL,
                                           "the task waits on an input (bar)"))
    service, page, root = _kiosk(tmp_path)
    _open(service, page)
    page.point(0.0, 0.0, key=1)
    service.step()

    if inputs == "one":
        assert "ab01" not in service.kiosk.lanes and _trials(root, "ab01") == []
        (refused,) = [row for row in _log(root) if row["kind"] == "lane_refused"]
        assert refused["animal"] == "ab01" and "bar" in json.dumps(refused), refused
        return
    runs = root / DEMO / "ab01" / "xcon" / "runs.jsonl"
    (start,) = [json.loads(line) for line in runs.read_text().splitlines()][:1]
    (item,) = [row for row in start["preflight"] if row["name"] == preflight.DEMO_INPUTS]
    assert item["result"] == "pass" and "1 ab01, 2 cd02" in item["said"], item


# --- `wlx demo --kiosk`, as a person runs it --------------------------------------------------------

_KIOSK_OPENED = re.compile(r"^wlx demo: demo kiosk (demo-\d{8}-\d{6}) opened for ab01, cd02, as ")


def test_wlx_demo_kiosk_opens_runs_a_lane_and_ends_at_ctrl_c(wlx, tmp_path, zmq_cleanup):
    """The Task 13 review, I2: **`wlx demo --kiosk ab01 cd02 TASK` as a person runs it**, its own
    process with its two children. Its kiosk opens (`_Demo.open_kiosk`, on the service its
    `--demo-kiosk` arguments made), its checks print what its keys are, and its page's pointer,
    posted to its `wlx serve` as the box's page posts it, plays it: key 1 opens ab01's lane, and the
    button held on the dot through the go, let go and put down on the target scores a trial
    `correct` (the fixture's held-dot trial since the kiosk plan's Task 13b; played in a loop of
    2 s, each a press on the dot, a lift and the target, until one lands in a trial). Ctrl-C ends it (`_Demo.end`'s kiosk
    branch): the kiosk closed, both children stopped, its folder deleted and `--keep`'s copy
    holding the session log from `opened` to `closed` and the row after it."""
    kept = tmp_path / "kept"
    demo = wlx.demo(str(Path("tests/fixtures") / TASK), "--kiosk", *ANIMALS, "--no-browser",
                    "--keep", str(kept))
    folder = Path(demo.line(_FOLDER).group(1))
    endpoints = demo.line(_LINK).group(1).split(",")
    session = demo.line(_KIOSK_OPENED).group(1)
    port = int(demo.line(_ADDRESS).group(2))
    children = wlx.children(demo)
    assert any("a demo kiosk: the number keys say who is at the screen (1 ab01, 2 cd02)" in line
               for line in demo.out), demo.said()
    screens = zmq_cleanup(link.ZmqConsole(endpoints[0], None, settle_s=0.0,
                                          receive_timeout_s=0.05))

    presses, seq, aim, button, answers = [0] * pointer.KEYS, 0, (0.0, 0.0), False, []
    trials: list[dict] = []
    deadline, due = time.monotonic() + PATIENCE_S, time.monotonic()
    cycle = None
    while not any(row.get("outcome") == "correct" for row in trials):
        assert time.monotonic() < deadline, ("no trial scored correct", answers, demo.said())
        if time.monotonic() >= due:
            seq += 1
            if seq == 3:
                presses[0] = 1  # key 1: ab01 is at the screen
                cycle = time.monotonic() + 0.3
            if cycle is not None:
                # The dot held 1.0 s, through both holds and the go; let go; the target 0.3 s.
                into = (time.monotonic() - cycle) % 2.0
                aim, button = ((DOT, True) if into < 1.0 else (DOT, False) if into < 1.2
                               else (TARGET, True) if into < 1.5 else (DOT, False))
            answers.append(_post_gaze(port, {
                "page": "scripted", "seq": seq, "x": aim[0], "y": aim[1], "over": True,
                "b": False, "button": button, "held": 0, "presses": presses}))
            due = time.monotonic() + 0.1
        try:
            screens.receive()
        except TimeoutError:
            pass
        made = list(folder.glob(f"**/{session}/ab01/xcon/trials.jsonl"))
        if made:
            trials = [json.loads(line) for line in made[0].read_text().splitlines()]
    assert {status for status, _ in answers} == {200}, answers

    demo.ctrl_c()
    assert demo.ended() == 130, demo.said()
    assert f"wlx demo: demo kiosk {session} ended" in demo.out, demo.said()
    assert not folder.exists() and wlx.folders() == []
    assert not any(map(_alive, children.values())), "a child outlived wlx demo"
    kinds = [json.loads(line)["kind"]
             for line in (kept / "kiosk" / "session.jsonl").read_text().splitlines()]
    # After the close, the one row saying that no folder of a camera's pictures was given (XC-933).
    assert kinds[0] == "opened" and kinds[-2:] == ["closed", "picture_log"], kinds
    assert "lane_opened" in kinds, kinds


# --- What a lane never sends: a fixation, and a line on the trial stream (the merge of main,
# 2026-12-12) ---------------------------------------------------------------------------------------

#: The eye-calibration codes (`eyecodes`), and `TARGET_POSITION`'s escape word.
EYE_CODES = {encode.TARGET_POSITION, codes.FIXATION_ACQUIRED, codes.FIXATION_END}


def _strobed(root: Path) -> list[int]:
    """Every word the kiosk's card sent, from its word log."""
    return [json.loads(line)["word"]
            for line in (root / DEMO / "kiosk" / "words.jsonl").read_text().splitlines()]


def test_a_lane_strobes_no_fixation_whatever_its_task_waits_on(tmp_path):
    """**A kiosk has no eye tracker** (its animals are head-free and answer by touch), so a lane's
    trials strobe none of the eye-calibration codes main's trial loop strobes for every rig task.
    Two tasks: the touch fixture, whose dot is held by a finger (`HoldTouch`), and a task that
    waits on gaze (`Hold` on its fixation window), which a lane's world answers from the mouse in
    the demo and from no eye anywhere: its hold completes, its trial goes on past fixation, and
    still no code says an eye was on the point. The same task in a rig's demo session does strobe
    them (`tests/test_eye_codes.py`)."""
    for task in (Path("tests/fixtures") / TASK, Path("tasks/fixation_detection.py")):
        service, page, root = _kiosk(tmp_path / task.stem, task=task)
        _open(service, page)
        page.point(0.0, 0.0, key=1)
        _plays(page, TARGET)
        for _ in range(3):
            service.step()
        outcomes = [row["outcome"] for row in _trials(root, "ab01")]
        assert outcomes, (task.name, [row for row in _log(root) if row["kind"] == "lane_refused"])
        assert outcomes[0] != "no_fixation", (task.name, outcomes)
        page.queue(EndSession(by=BY, session_id=None, returned=None, confirm=False))
        service.step()
        sent = _strobed(root)
        assert codes.TRIAL_START in sent, task.name
        assert not EYE_CODES & set(sent), (task.name, sorted(EYE_CODES & set(sent)))


class _Stream:
    """A trial stream that keeps what it is offered, standing for `trialstream.ZmqTrialStream`."""

    endpoint = "tcp://127.0.0.1:5590"
    readers = ("live-pc",)

    def __init__(self) -> None:
        self.offered: list[dict] = []

    def offer(self, line: str, **envelope) -> None:
        self.offered.append({"line": json.loads(line), **envelope})


def test_no_kiosk_trial_goes_out_on_the_trial_stream(tmp_path):
    """**The trial stream's envelope names a session and never an animal**, and its one reader
    takes a session's animal from its first line (wl-xlivefeed's `live.py`), so a kiosk's lanes offer
    it nothing: ab01 and cd02 each play a trial on a service holding an open stream, each line in
    its own animal's file, and the stream was offered none. **So a kiosk's service binds no port
    for one** (`tests/test_trial_stream_cli.py`)."""
    stream = _Stream()
    service, page, root = _kiosk(tmp_path / "played", stream=stream)
    assert service.trial_stream is stream
    _open(service, page)
    for key in (1, 2):
        page.point(0.0, 0.0, key=key)
        _plays(page, TARGET)
        service.step()
    for animal in ANIMALS:
        assert {row["subject"] for row in _trials(root, animal)} == {animal}
    assert stream.offered == []


def test_a_demo_kiosk_takes_no_animal_named_as_the_test_monkey():
    """The demo's folder holds the test monkey's own (`service.demo_folder`), and since its name,
    `testmonk`, is an animal ID (XC-639), a demo kiosk asked for it is refused in a sentence before
    anything is made, as one asked for `kiosk` is; `ab01` is taken."""
    fixtures = Path("tests/fixtures")
    for name in (service_module.TEST_MONKEY, "kiosk"):
        refused = service_module.demo_kiosk_refused(("ab01", name), TASK, fixtures)
        assert refused is not None and f"{name!r} is not an animal ID a demo kiosk takes" in refused
    assert service_module.demo_kiosk_refused(("ab01",), TASK, fixtures) is None


# --- what the kiosk sweep found unpinned (run 49119030463) ------------------------------------------


def test_a_demo_kiosks_keys_say_who_drank_each_dose(tmp_path):
    """**`pointer.Keyed.drank`**: a demo has no camera on the spout, so whoever the keys say is at the
    screen drank each dose (`identity.Keys.drank`). ab01, confirmed by key 1, earns its trial's
    reward, and the boundary after it writes the dose's `attributed` row naming ab01 as the one who
    drank it, seen by the camera the keys stand for -- never a dose left unanswered until the End
    credits it to its earner."""
    service, page, root = _kiosk(tmp_path)
    _open(service, page)
    page.point(0.0, 0.0, key=1)
    _plays(page, TARGET)
    service.step()
    service.step()

    assert _trials(root, "ab01")[0]["outcome"] == "correct"
    (charged,) = [row for row in _log(root) if row["kind"] == "charged"]
    (attributed,) = [row for row in _log(root) if row["kind"] == "attributed"]
    assert attributed["dose"] == charged["dose"]
    assert (attributed["earned_by"], attributed["received_by"]) == ("ab01", "ab01")
    assert (attributed["basis"], attributed["identity_source"]) == ("seen_drinking", "camera")


def test_a_demo_kiosks_unknown_face_keeps_the_keys_frame(tmp_path):
    """**`pointer.Keyed.frame`**: the keys' camera gives its synthetic frame while they say an unknown
    face is at the screen (`identity.Keys.frame`), and the kiosk keeps it, as it keeps a camera's: an
    `unknown_face` row naming the frame in the session's `faces/`, and the page's camera image. The
    page carries no `u` key yet (XC-653), so the key is pressed on the demo's `identity.Keys` itself,
    where that carry will land."""
    service, page, root = _kiosk(tmp_path)
    _open(service, page)
    service.identity.keys.press(identity.KEY_UNKNOWN)
    service.step()

    (row,) = [row for row in _log(root) if row["kind"] == "unknown_face"]
    assert row["frame"], row
    (kept,) = (root / DEMO / "kiosk" / "faces").iterdir()
    assert kept.name in row["frame"] and kept.read_bytes() == identity.SYNTHETIC_FRAME
    assert service.kiosk.frame().at_kiosk.image == identity.SYNTHETIC_FRAME


def test_a_lanes_own_marks_are_strobed_on_the_kiosks_card(tmp_path):
    """**`kiosk._Charged.mark`**, a lane's `run.Effects.mark`: each `Mark` of a lane's task is a word
    on the kiosk's card, in its word log. `fixation_detection.py` marks its fixation point's onset
    (4096) and its target's (4097) as each is shown."""
    task = Path("tasks/fixation_detection.py")
    service, page, root = _kiosk(tmp_path, task=task)
    _open(service, page)
    page.point(0.0, 0.0, key=1)
    _plays(page, TARGET)
    for _ in range(3):
        service.step()
    assert _trials(root, "ab01")
    page.queue(EndSession(by=BY, session_id=None, returned=None, confirm=False))
    service.step()
    sent = _strobed(root)
    assert codes.TRIAL_START in sent
    assert {4096, 4097} <= set(sent), sorted(set(sent))
