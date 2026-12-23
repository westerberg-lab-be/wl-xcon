"""**The kiosk's console page** (the kiosk plan's Task 18; the kiosk design §5.8), in a real browser
over a real `wlx taskd` service on the simulated cage (`_cage`): each frame the service publishes
crosses the wire's encoding into `wlx serve`'s hub, and each press on the page is parsed by `wlx
serve` and queued into the service, which takes it at its next pass. Nothing here builds a frame by
hand: what the page shows is what the kiosk's record says.

The look is the PI's (2026-12-10): rows, one per animal; dark by default with a switch; the whole bar
red while paused, its countdown the largest text; a red border around the page while a fault pauses
the kiosk. `test_no_text_overlaps_or_is_cut_at_1024_1280_1440` holds every state of it, in both
themes, to the polished-visuals rule (the PI, 2026-11-20). With `WLX_KIOSK_SHOTS` naming a folder it
also saves the page at 1280, dark and light, paused and not, there.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import threading
import time
from datetime import date, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import _cage
from _browser import browser
from _frames import view
from _ports import endpoints as free_endpoints
from _rig import DIRECT
from test_kiosk_open import FIRST, _block, _kiosk_open, _log, _service
from test_service import _step
from wl_xcon import assignment, check, identity, link, preflight, sizes, welfare
from wl_xcon import web as _web
from wl_xcon.cli import _load_task
from wl_xcon.codes import PROVISIONAL
from wl_xcon.photometry import SRGB
from wl_xcon.serve import Hub, make_handler
from wl_xcon.welfare import lab_day

WAIT_S = 10.0
#: A second task the page may choose (`_opened`'s `second_task`), a copy of the fixture's.
SECOND_TASK = "touch_task_b.py"
TOKEN = "t0ken-for-tests"
NAME = "Box Op"
ENDPOINT = "tcp://127.0.0.1:5571"
WIDTHS = (1024, 1280, 1440)
THEMES = ("dark", "light")


class _DeadPump(welfare.Simulated):
    """A pump with no `fault()` reading that raises at every dose, as `test_kiosk_faults`' does: the
    kiosk pauses for its retry wait, with a countdown."""

    def deliver(self, ml: float) -> None:
        raise _cage.PumpFault("the pump did not answer")


class _Page:
    """**A kiosk service, `wlx serve`'s hub and its page in a browser**: `at(s)` moves the cage's
    clock and runs one pass, then offers the frame it published to the hub, through the wire's
    encoding; a press on the page is parsed by `wlx serve` and handed to `dispatch`, which queues it
    and runs one pass, as `wlx taskd` takes a command at its next."""

    def __init__(self, launched, cage, service, *, theme: str = "dark", width: int = 1280) -> None:
        self.cage, self.service = cage, service
        self.lock = threading.Lock()
        self.hub = Hub(steady=time.monotonic, endpoint=ENDPOINT)
        self.offer()
        port = int(free_endpoints(1)[0].rsplit(":", 1)[1])
        self.server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(
            self.hub, token=TOKEN, stale_after_s=30.0, dispatch=self.dispatch))
        self._thread = threading.Thread(target=self.server.serve_forever,
                                        kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        self.url = f"http://127.0.0.1:{port}/"
        self.context = launched.new_context(viewport={"width": width, "height": 800})
        self.context.add_init_script(
            f"window.localStorage.setItem('wlx-console-name', {json.dumps(NAME)});"
            f"window.localStorage.setItem('wlx.theme', {json.dumps(theme)});")
        self.page = self.context.new_page()
        self.page.set_default_timeout(WAIT_S * 1000)
        self.page.goto(self.url)

    def offer(self) -> None:
        sent = self.service.link.published[-1]
        self.hub.offer(link.decode(link.encode(sent)))

    def dispatch(self, request):
        with self.lock:
            _step(self.service, request)
            self.offer()
        # As `wlx serve` words an answer: small first, an ASCII dash; the page writes it as prose.
        return 200, {"status": "sent", "said": "sent -- taken at taskd's next pass"}

    def at(self, seconds: float) -> None:
        with self.lock:
            self.cage.clock.advance(max(0.0, seconds - self.cage.clock()))
            _step(self.service)
            self.offer()

    def until(self, expression: str, seconds: float = WAIT_S) -> None:
        """Wait until `expression` is true in the page, asked every 50 ms. Not
        `wait_for_function`: its polling evaluates a string with `eval`, which the page's
        Content-Security-Policy refuses (as `test_page_browser._until` says)."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if self.page.evaluate(expression):
                    return
            except Exception:  # noqa: BLE001 -- the page is loading again (a kind changed)
                pass
            self.page.wait_for_timeout(50)
        raise AssertionError(f"never true in {seconds:g} s: {expression}")

    def close(self) -> None:
        for step in (self.context.close, self.server.shutdown, self.server.server_close,
                     self.hub.close):
            try:
                step()
            except Exception:  # noqa: BLE001
                pass


@pytest.fixture
def launched():
    with browser() as made:
        yield made


def _opened(tmp_path, script, animals=None, *, pump=None, drinks=None, unassigned=(),
            second_task=False, staff=(), **block):
    cage = _cage.Cage(tmp_path, animals or [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3),
                                            _cage.Animal("cd02", accuracy=1.0, rt_s=0.3)], script,
                      drinks or {}, staff=list(staff))
    if pump is not None:
        cage.pump = pump
    for animal in unassigned:
        # An animal no one has given an assignment yet: its file is not there.
        assignment.path(cage.subjects, animal).unlink()
    if second_task:
        # Two tasks offered, so one can be changed for the other: the fixture's, and a copy of it.
        tasks = tmp_path / "tasks"
        tasks.mkdir()
        for name in (_cage.TASK, SECOND_TASK):
            shutil.copy(cage.tasks / _cage.TASK, tasks / name)
        cage.tasks = tasks
    service = _service(cage)
    _step(service, _kiosk_open(kiosk=_block(**block)))
    assert service.kiosk is not None
    return cage, service


def _rows(cage, kind: str) -> list[dict]:
    return [row for row in _log(cage.sessions) if row["kind"] == kind]


def _tab(page, tab: str) -> None:
    page.click(f'label[for="kt-{tab}"]')


def _lines(cage, animal: str) -> list[dict]:
    path = cage.sessions / FIRST / animal / "xcon" / "trials.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


# --- who is at the kiosk ---------------------------------------------------------------------------


def test_the_page_shows_who_is_at_the_kiosk_with_confidence_and_image(tmp_path, launched):
    """ab01 confirmed at the kiosk: the page names it, with the confidence its `seen` row in the
    session log holds and the source, and shows the camera's frame (`Identity.frame()`, taken at a
    housekeeping pass) as an image, the 16-by-16 frame the simulated camera gives, in the tab and in
    the aside. Nobody before: the page says so and shows no ab01."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])
    cage.identity.frame = lambda: identity.SYNTHETIC_FRAME
    rig = _Page(launched, cage, service)
    try:
        rig.until("document.querySelector('#k-here') !== null")
        assert rig.page.text_content("#k-here").strip() == "nobody in view"

        rig.at(5.0)
        rig.at(6.0)
        rig.until("document.querySelector('#k-here').textContent === 'ab01'")

        (seen,) = [row for row in _rows(cage, "seen") if row["animal"] == "ab01"]
        assert rig.page.text_content("#k-conf").startswith(f"{seen['confidence']:.2f}")
        assert "camera" in rig.page.text_content("#kp-now")
        size = rig.page.evaluate("""() => Array.from(document.querySelectorAll('img[data-camera]'))
            .map((img) => [img.src.slice(0, 22), img.naturalWidth, img.naturalHeight])""")
        assert size == [["data:image/png;base64,", 16, 16]] * 2
        assert "ab01" in rig.page.text_content("#k-aside")
    finally:
        rig.close()


# --- one row per animal ---------------------------------------------------------------------------


def test_one_row_per_animal_with_its_water_trials_task_and_state(tmp_path, launched):
    """Two animals take turns at the kiosk, each right every trial, seven doses each; the camera
    sees ab01 drink its first six and cd02 its seventh, and cd02 drink its own first, then nobody
    drinking the rest of cd02's, each credited to cd02 as the earner.
    The Animals tab has one row each, in the group's order, and each row's trials today are its own
    trial lines on disk filed to today's lab day (none ended `animal_changed`); its water received
    today, seen and credited to it as the earner, the session log's `attributed` rows naming it the
    receiver; its task its assignment's and its state its lane's. The dose cd02 drank of ab01's is
    listed as drunk by another animal."""
    drinks = {**{dose: "ab01" for dose in range(1, 7)}, 7: "cd02", 8: "cd02",
              **{dose: None for dose in range(9, 15)}}
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.leave(40.0),
                                       _cage.arrive(45.0, "cd02"), _cage.leave(80.0)],
                            drinks=drinks)
    rig = _Page(launched, cage, service)
    try:
        for second in range(5, 90, 5):
            rig.at(float(second))
        today = lab_day(cage.clock.wall())
        _tab(rig.page, "animals")
        rig.until("document.querySelectorAll('#k-lanes .lane[data-animal]').length === 2")
        rows = rig.page.evaluate("""() => Array.from(document.querySelectorAll('#k-lanes .lane[data-animal]'))
            .map((row) => ({animal: row.getAttribute('data-animal'), state: row.getAttribute('data-state'),
                            pill: row.querySelector('.pill').textContent,
                            task: row.querySelector('.task .mono').textContent,
                            trials: row.querySelector('.trials .n').textContent,
                            water: row.querySelector('.wtop b').textContent,
                            parts: Array.from(row.querySelectorAll('.wsub .mono')).map((n) => n.textContent),
                            bars: Array.from(row.querySelectorAll('.bar.two .fill')).map((n) => parseFloat(n.style.width))}))""")
        assert [row["animal"] for row in rows] == ["ab01", "cd02"]
        attributed = _rows(cage, "attributed")
        assert len(attributed) == len(drinks)
        assert [row["earned_by"] for row in _rows(cage, "charged")] == ["ab01"] * 7 + ["cd02"] * 7
        assert {row["basis"] for row in attributed} == {"seen_drinking", "credited_to_earner"}
        for row in rows:
            animal = row["animal"]
            trials = [line for line in _lines(cage, animal)
                      if line.get("kind", "trial") == "trial" and line["lab_day"] == today
                      and line["outcome"] != "animal_changed"]
            assert trials, f"{animal} ran no trial"
            assert row["trials"] == str(len(trials))
            mine = [item for item in attributed
                    if item["received_by"] == animal and item["lab_day"] == today]
            seen = sum(item["ml"] for item in mine if item["basis"] == "seen_drinking")
            credited = sum(item["ml"] for item in mine if item["basis"] == "credited_to_earner")
            assert seen > 0
            assert row["water"] == f"{seen + credited:.1f}"
            assert row["parts"][:2] == [f"{seen:.1f}", f"{credited:.1f}"]
            floor = service.kiosk.frame().lanes[[r["animal"] for r in rows].index(animal)].floor_ml
            assert floor and row["bars"] == [round(100 * seen / floor, 1),
                                             round(100 * credited / floor, 1)]
            assert (row["state"], row["pill"], row["task"]) == ("running", "running",
                                                                 "touch_task.py")
        shown = rig.page.text_content("#kp-animals")
        (other,) = [row for row in attributed if row["received_by"] != row["earned_by"]]
        assert (f"{other['earned_by']} earned dose {other['dose']}" in shown
                and f"{other['received_by']} was seen drinking it" in shown)
    finally:
        rig.close()


# --- faces and swaps ------------------------------------------------------------------------------


def test_unknown_faces_and_swaps_are_counted_and_listed_with_frames(tmp_path, launched):
    """cd02 confirmed during ab01's trial, then an unknown face between trials: the Faces tab counts
    one swap and one unknown face, as the session log's rows do, and lists both, newest first, the
    unknown face with the frame the kiosk kept for it (its row's `frame`, a file under the session's
    `kiosk/` folder) and the swap naming both animals and the trial it ended."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.swap(5.5, "cd02"),
                                       _cage.unknown(20.0), _cage.leave(26.0)])
    rig = _Page(launched, cage, service)
    try:
        for second in (5.0, 6.0, 10.0, 15.0, 20.0, 21.0, 26.0, 27.0):
            rig.at(second)
        (swap,) = _rows(cage, "swap")
        (unknown,) = _rows(cage, "unknown_face")
        assert unknown["frame"] and (cage.sessions / FIRST / "kiosk" / unknown["frame"]).exists()
        _tab(rig.page, "faces")
        rig.until("document.querySelectorAll('#k-facelist [data-face]').length === 2")
        counts = rig.page.evaluate("""() => Object.fromEntries(Array.from(
            document.querySelectorAll('#k-counts [data-count]')).map((n) => [n.getAttribute('data-count'), n.textContent]))""")
        assert (counts["unknown"], counts["swaps"]) == ("1", "1")
        cards = rig.page.evaluate("""() => Array.from(document.querySelectorAll('#k-facelist [data-face]'))
            .map((card) => [card.getAttribute('data-face'), card.textContent])""")
        assert [kind for kind, _ in cards] == ["unknown_face", "swap"]
        assert unknown["frame"] in cards[0][1]
        assert "cd02 was confirmed during ab01's trial" in cards[1][1]
        assert str(swap["index"]) in cards[1][1]
    finally:
        rig.close()


# --- assignments ----------------------------------------------------------------------------------


def test_an_assignment_is_edited_approved_and_its_history_shown(tmp_path, launched):
    """cd02 has no lane. On the Assignments tab staff propose a setting for it: its file holds a new
    version, unapproved, and the page says *to approve*; ticking the run's warnings and approving it
    there approves that version by the person named on the page, acknowledging what was ticked; the
    history shows each change newest first, as the file holds them, with who made it."""
    cage, service = _opened(tmp_path, [])
    was = assignment.load(cage.subjects, "cd02")
    rig = _Page(launched, cage, service)
    try:
        _tab(rig.page, "assign")
        panel = '[data-assignment="cd02"]'
        rig.until(f"document.querySelector('{panel}') !== null")
        rig.page.fill(f'[data-edit="cd02"] [data-f="name"]', "fix_hold")
        rig.page.fill(f'[data-edit="cd02"] [data-f="value"]', "0.4")
        rig.page.click(f'[data-edit="cd02"] [data-k="edit"]')
        rig.until(f"document.querySelector('{panel} .top .ast').textContent === 'v{was.version + 1} · to approve'")
        proposed = assignment.load(cage.subjects, "cd02")
        assert (proposed.version, proposed.approved, proposed.values) == (
            was.version + 1, False, {**was.values, "fix_hold": 0.4})

        rig.page.check(f'{panel} [data-item="warnings"]')
        rig.page.click(f'{panel} [data-k="approve"]')
        # The unknowns left unticked are warned of by name first (the Task 18 re-review, R3).
        assert "warnings" not in rig.page.text_content("#k-confirm-say").split(".")[0]
        rig.page.click("#k-confirm-yes")
        rig.until(f"document.querySelector('{panel} .top .ast').textContent === 'v{was.version + 1} · approved'")
        approved = assignment.load(cage.subjects, "cd02")
        assert approved.approved and approved.acknowledged == ("warnings",)
        assert str(approved.approved_by).startswith(NAME)

        history = assignment.history(cage.subjects, "cd02")
        shown = rig.page.evaluate(f"""() => Array.from(document.querySelectorAll('{panel} .hist .hrow:not(.hd)'))
            .map((row) => row.textContent)""")
        assert len(shown) == len(history)
        assert "approved, acknowledging warnings" in shown[0] and NAME in shown[0]
        assert "fix_hold" in shown[1] and "0.4" in shown[1] and NAME in shown[1]
    finally:
        rig.close()


def _status(rig, animal: str, text: str) -> None:
    rig.until(f"(document.querySelector('[data-assignment=\"{animal}\"] .top .ast') || {{}})"
              f".textContent === {json.dumps(text)}")


def test_a_first_assignment_is_created_and_each_field_changed_on_the_page(tmp_path, launched):
    """**The Task 18 review, I1** (the design §5.1: an assignment "is created and changed only on the
    kiosk's console page"). cd02 has none: the page offers it a first, naming its task, and the file
    holds version 1 with it. Then its task is changed for another and its plain run lengthened, then
    a plan and stage named, then the plan taken away again, each a new version waiting for approval;
    the history shows each change as the file holds it, the two tasks among them."""
    cage, service = _opened(tmp_path, [], unassigned=("cd02",), second_task=True)
    assert assignment.load(cage.subjects, "cd02") is None
    rig = _Page(launched, cage, service)
    box = '[data-edit="cd02"]'
    try:
        _tab(rig.page, "assign")
        rig.until(f"document.querySelector('{box}') !== null")
        assert "Give it a first assignment" in rig.page.text_content(box)
        rig.page.select_option(f'{box} [data-f="task"]', _cage.TASK)
        rig.page.click(f'{box} [data-k="edit"]')
        _status(rig, "cd02", "v1 · to approve")
        first = assignment.load(cage.subjects, "cd02")
        assert (first.version, first.task, first.plan, first.approved) == (1, _cage.TASK, None, False)

        rig.page.select_option(f'{box} [data-f="task"]', SECOND_TASK)
        rig.page.fill(f'{box} [data-f="trials"]', "40")
        rig.page.click(f'{box} [data-k="edit"]')
        _status(rig, "cd02", "v2 · to approve")
        second = assignment.load(cage.subjects, "cd02")
        assert (second.task, second.trials, second.values) == (SECOND_TASK, 40, first.values)

        rig.page.fill(f'{box} [data-f="plan"]', "warmup")
        rig.page.fill(f'{box} [data-f="start_block"]', "first")
        rig.page.click(f'{box} [data-k="edit"]')
        _status(rig, "cd02", "v3 · to approve")
        third = assignment.load(cage.subjects, "cd02")
        assert (third.task, third.plan, third.start_block) == (SECOND_TASK, "warmup", "first")

        rig.page.fill(f'{box} [data-f="plan"]', "")
        rig.page.fill(f'{box} [data-f="start_block"]', "")
        rig.page.click(f'{box} [data-k="edit"]')
        _status(rig, "cd02", "v4 · to approve")
        fourth = assignment.load(cage.subjects, "cd02")
        assert (fourth.plan, fourth.start_block, fourth.task) == (None, None, SECOND_TASK)

        shown = rig.page.evaluate("""() => Array.from(document.querySelectorAll(
            '[data-history="cd02"] .hrow:not(.hd)')).map((row) => row.textContent)""")
        assert len(shown) == len(assignment.history(cage.subjects, "cd02")) == 4
        assert _cage.TASK in shown[3] and SECOND_TASK in shown[2] and "40" in shown[2]
        assert "warmup" in shown[1] and "first" in shown[1] and NAME in shown[0]
    finally:
        rig.close()


def test_an_edit_for_an_animal_whose_lane_stopped_is_proposed_for_its_next_session(tmp_path,
                                                                                   launched):
    """**The Task 18 review, I2**: ab01's lane is stopped on the page; an edit of its assignment there
    is proposed for its next session -- its version rises, unapproved, ready for the next open -- and
    is never refused by a lane that runs no more. The lane stays stopped."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])
    rig = _Page(launched, cage, service)
    try:
        for second in (5.0, 6.0):
            rig.at(second)
        was = assignment.load(cage.subjects, "ab01")
        _tab(rig.page, "animals")
        rig.page.click('[data-lane="ab01"][data-act="stop"]')
        rig.page.click("#k-confirm-yes")
        rig.until("document.querySelector('.lane[data-animal=\"ab01\"]').getAttribute('data-state') === 'stopped'")
        _tab(rig.page, "assign")
        rig.page.fill('[data-edit="ab01"] [data-f="name"]', "fix_hold")
        rig.page.fill('[data-edit="ab01"] [data-f="value"]', "0.4")
        rig.page.click('[data-edit="ab01"] [data-k="edit"]')
        _status(rig, "ab01", f"v{was.version + 1} · to approve")
        now = assignment.load(cage.subjects, "ab01")
        assert (now.version, now.approved, now.values) == (
            was.version + 1, False, {**was.values, "fix_hold": 0.4})
        assert not [r for r in rig.service.link.published[-1].refusals
                    if r.name == "edit_assignment"]
        assert service.kiosk.lanes["ab01"].state == "stopped"
    finally:
        rig.close()


def test_approval_shows_the_versions_pre_flight_and_acknowledges_its_unknowns_by_name(
        tmp_path, launched):
    """**The Task 18 review, I3** (the design §5.1: checks "acknowledged when the assignment is
    approved, by name, as they are at a rig's start"). cd02's proposal shows its pre-flight as its
    lane's start takes it: each item by name with its sentence, the run's warnings each by its code,
    and a box for each unknown item alone. Approved with none ticked, the page warns, naming each,
    and approves only when told to go on (the Task 18 re-review, R3); cd02's lane is then refused at
    its arrival, naming what was not acknowledged (the gate stays). The page offers that approved
    version's pre-flight and its approval again -- no edit -- and approved with every box ticked,
    the history records it, its lane opens, and the run warnings its lane accepts are the ones the
    page listed."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "cd02"), _cage.leave(8.0),
                                       _cage.arrive(20.0, "cd02")])
    _step(service, link.EditAssignment(animal="cd02", fields={"values": {"fix_hold": 0.4}},
                                       by=_cage.STAFF))
    rig = _Page(launched, cage, service)
    panel = '[data-assignment="cd02"]'
    try:
        _tab(rig.page, "assign")
        rig.until(f"document.querySelector('{panel} [data-preflight]') !== null")
        checks = rig.page.evaluate(f"""() => Array.from(document.querySelectorAll('{panel} [data-check]'))
            .map((row) => [row.getAttribute('data-check'), row.querySelector('.st').getAttribute('title'),
                           row.querySelector('.val').textContent, !!row.querySelector('[data-ack]')])""")
        names = [name for name, _, _, _ in checks]
        assert len(names) > 3 and len(set(names)) == len(names), names
        assert {"pass", "unknown"} <= {result for _, result, _, _ in checks}
        assert all(ticked == (result == "unknown") for _, result, _, ticked in checks), checks
        assert all(said.strip() for _, _, said, _ in checks)
        codes = rig.page.evaluate(f"""() => Array.from(document.querySelectorAll('{panel} [data-run-warning]'))
            .map((row) => row.getAttribute('data-run-warning'))""")
        assert codes, "the run's warnings are listed by code"
        unknowns = [name for name, result, _, _ in checks if result == "unknown"]

        version = assignment.load(cage.subjects, "cd02").version
        rig.page.click(f'{panel} [data-k="approve"]')
        assert rig.page.is_visible("#k-confirm")
        said = rig.page.text_content("#k-confirm-say")
        assert said.startswith("Not acknowledged: ") and all(name in said for name in unknowns)
        assert not assignment.load(cage.subjects, "cd02").approved, "a warning waits for its answer"
        rig.page.click("#k-confirm-yes")
        _status(rig, "cd02", f"v{version} · approved")
        assert assignment.load(cage.subjects, "cd02").acknowledged == ()
        for second in (5.0, 6.0):
            rig.at(second)
        assert "cd02" not in service.kiosk.lanes
        assert all(name in service.kiosk._refused["cd02"] for name in unknowns), \
            service.kiosk._refused["cd02"]

        rig.at(8.0)
        _status(rig, "cd02", f"v{version} · refused at its start")
        rig.until(f"document.querySelectorAll('{panel} [data-ack]').length === {len(unknowns)}")
        for name in unknowns:
            rig.page.check(f'{panel} [data-ack="cd02"][data-item="{name}"]')
        rig.page.click(f'{panel} [data-k="approve"]')
        _status(rig, "cd02", f"v{version} · approved")
        again = assignment.load(cage.subjects, "cd02")
        assert (again.version, set(again.acknowledged)) == (version, set(unknowns))
        history = assignment.history(cage.subjects, "cd02")
        assert [change.version for change in history[-2:]] == [version, version]
        for second in (20.0, 21.0):
            rig.at(second)
        assert "cd02" in service.kiosk.lanes
        path = cage.sessions / FIRST / "cd02" / "xcon" / "warnings.jsonl"
        accepted = {json.loads(line)["code"] for line in path.read_text().splitlines()}
        # Its run's warnings, each as the page listed it, beside the items acknowledged.
        assert set(codes) <= accepted and accepted - set(codes) <= set(unknowns), accepted
    finally:
        rig.close()


def test_a_second_kiosk_session_in_one_service_carries_none_of_the_firsts_assertions(tmp_path):
    """**The Task 18 re-review, R1.** One `wlx taskd`, two kiosk sessions: in the first, staff
    enroll, assert ab01 and end it, and leave enrollment on. The second's log and page hold none of
    the first's assertions, and the enrollment left on never reaches it: an assertion sent in the
    second is refused until staff enroll again."""
    import test_service

    cage, service = _opened(tmp_path, [])
    staff = _cage.STAFF
    _step(service, link.Enroll(on=True, by=staff))
    _step(service, link.AssertAnimal(animal="ab01", by=staff))
    _step(service, link.EndAssertion(by=staff))
    cage.clock.advance(1.0)
    _step(service)
    first = [row["what"] for row in _log(cage.sessions) if row["kind"] == "assertion"]
    assert first == ["enrolling", "asserted", "assertion_ended"], first
    _step(service, test_service._end(returned=None))
    assert service.kiosk is None
    # Enrollment left on however it was (the End turns it off; a kiosk opens with it off anyway).
    service.identity.enroll(True, staff)
    _step(service, _kiosk_open(kiosk=_block()))
    second_id = service.kiosk.session_id
    assert second_id != FIRST and service.kiosk.identity.enrolling is False
    cage.clock.advance(1.0)
    service.kiosk._page.frame = None
    assert _step(service).kiosk_frame.faces.asserted == 0
    assert [row for row in _log(cage.sessions, second_id) if row["kind"] == "assertion"
            and row.get("what") in ("enrolling", "asserted", "assertion_ended")] == []
    _step(service, link.AssertAnimal(animal="cd02", by=staff))
    cage.clock.advance(1.0)
    service.kiosk._page.frame = None
    assert _step(service).kiosk_frame.faces.asserted == 0, "an assertion needs enrollment, ended"
    _step(service, link.Enroll(on=True, by=staff))
    _step(service, link.AssertAnimal(animal="cd02", by=staff))
    cage.clock.advance(1.0)
    service.kiosk._page.frame = None
    assert _step(service).kiosk_frame.faces.asserted == 1
    rows = [(row["what"], row.get("animal")) for row in _log(cage.sessions, second_id)
            if row["kind"] == "assertion"]
    # The enrollment the open turned off is the second's own first row.
    assert rows == [("enrolling_ended", None), ("enrolling", None), ("asserted", "cd02")], rows


def test_an_approval_its_lanes_start_refuses_is_offered_again_and_its_lane_opens(tmp_path,
                                                                                 launched):
    """**The Task 18 re-review, R3: the path.** The approval's pre-flight and the lane's start
    disagree -- here the preview staff approve from leaves out the eye tracker, as one taken before
    a file changed would -- so staff acknowledge every box they are shown, and cd02's lane is refused
    at its arrival, naming the eye tracker. The page shows that approved version's pre-flight as
    its start now takes it, the eye tracker among its boxes; staff acknowledge it and approve again,
    the history records it, and cd02's lane opens at its next arrival. No setting is edited."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "cd02"), _cage.leave(8.0),
                                       _cage.arrive(20.0, "cd02")])
    _step(service, link.EditAssignment(animal="cd02", fields={"values": {"fix_hold": 0.4}},
                                       by=_cage.STAFF))
    taken = service.kiosk._preview

    def without_the_eye_tracker(animal, held):
        checks, *rest = taken(animal, held)
        found = (tuple(c for c in checks if c.name != "eye tracker"), *rest)
        # Kept as the kiosk keeps its own, so only dropping it shows the start's again.
        previews = service.kiosk._page.previews
        for key, value in list(previews.items()):
            if value[0] is checks:
                previews[key] = found
        return found

    service.kiosk._preview = without_the_eye_tracker
    service.kiosk.page_changed()
    _step(service)
    rig = _Page(launched, cage, service)
    panel = '[data-assignment="cd02"]'
    try:
        _tab(rig.page, "assign")
        rig.until(f"document.querySelector('{panel} [data-preflight]') !== null")
        shown = rig.page.evaluate(f"""() => Array.from(document.querySelectorAll('{panel} [data-ack]'))
            .map((box) => box.getAttribute('data-item'))""")
        assert shown and "eye tracker" not in shown
        for name in shown:
            rig.page.check(f'{panel} [data-ack="cd02"][data-item="{name}"]')
        rig.page.click(f'{panel} [data-k="approve"]')
        version = assignment.load(cage.subjects, "cd02").version
        _status(rig, "cd02", f"v{version} · approved")
        del service.kiosk._preview  # the preview as the kiosk takes it, from here on
        for second in (5.0, 6.0):
            rig.at(second)
        assert "cd02" not in service.kiosk.lanes and "eye tracker" in service.kiosk._refused["cd02"]

        _status(rig, "cd02", f"v{version} · refused at its start")
        rig.until(f"!!document.querySelector('{panel} [data-ack][data-item=\"eye tracker\"]')")
        for name in rig.page.evaluate(f"""() => Array.from(document.querySelectorAll('{panel} [data-ack]'))
                .map((box) => box.getAttribute('data-item'))"""):
            rig.page.check(f'{panel} [data-ack="cd02"][data-item="{name}"]')
        rig.page.click(f'{panel} [data-k="approve"]')
        _status(rig, "cd02", f"v{version} · approved")
        now = assignment.load(cage.subjects, "cd02")
        assert now.version == version and "eye tracker" in now.acknowledged
        assert "fix_hold" not in "".join(str(change.what) for change in
                                         assignment.history(cage.subjects, "cd02")[-1:])
        for second in (8.0, 20.0, 21.0):
            rig.at(second)
        assert "cd02" in service.kiosk.lanes
    finally:
        rig.close()


def test_the_approvals_pre_flight_is_taken_again_when_its_task_file_changes(tmp_path):
    """**The Task 18 re-review, R3**: the approval's pre-flight is kept while what it reads stands,
    and taken again when its task file changes -- here its dot drawn smaller than the finger, so the
    run's warnings gain `dot-under-finger` -- with no command sent."""
    cage, service = _opened(tmp_path, [], second_task=True)
    _step(service, link.EditAssignment(animal="cd02", fields={"values": {"fix_hold": 0.4}},
                                       by=_cage.STAFF))

    def codes():
        service.kiosk._page.frame = None
        service.kiosk._page.files_read_at = None
        (row,) = [r for r in _step(service).kiosk_frame.assignments if r.animal == "cd02"]
        return {code for code, _ in row.run_warnings}

    assert "dot-under-finger" not in codes()
    task = cage.tasks / _cage.TASK
    task.write_text(task.read_text().replace('Param("fix_size", unit="deg", low=0.0, start=3.0)',
                                             'Param("fix_size", unit="deg", low=0.0, start=0.5)'))
    assert "dot-under-finger" in codes()


def test_the_approvals_pre_flight_reads_sizes_in_doses_and_is_taken_again_when_one_is_added(
        tmp_path):
    """The approval's task checks build the lane's sizes at the kiosk's calibration, as the lane
    will, so an animal's limits in doses pass them; and a size added beside those limits takes the
    kept pre-flight again, with no command sent -- here one the limits file defines too, which no
    lane opens on."""
    cage, service = _opened(tmp_path, [])

    def approval():
        service.kiosk._page.frame = None
        service.kiosk._page.files_read_at = None
        (row,) = [r for r in _step(service).kiosk_frame.assignments if r.animal == "cd02"]
        return row

    before = approval()
    (checked,) = [item for item in before.checks if item.name == preflight.TASK_CHECKS]
    assert (checked.result, before.checks_said) == (preflight.PASS, ""), checked.said

    (cage.subjects / "cd02" / sizes.ADDED).write_text(json.dumps({
        "name": "reward_correct", "value": 1.0, "maximum": 2.0, "unit": "doses",
        "by": {"kind": "box", "name": "ana"}, "at": cage.clock.wall() - 60, "run": None,
        "warned_high": False}) + "\n")

    assert "'reward_correct' is in" in approval().checks_said


@pytest.mark.parametrize("limits, said", [
    ("in mL", "is in mL, and a kiosk reward is a whole number of doses"),
    ("past the pump", "the kiosk's pump takes at most"),
    ("an added size nobody accepted", "no warning was accepted for it")])
def test_the_approval_says_which_limits_no_lane_opens_on(tmp_path, limits, said):
    """**The join review's m1** (2026-12-23): limits the lane's open refuses are refused on the page
    staff approve from too, in the lane's own words, never shown as a pre-flight that passed: the
    animal would have been approved and then earned nothing."""
    cage, service = _opened(tmp_path, [])
    bounds = cage.subjects / "cd02" / "bounds.py"
    ceiling = 'Ceiling(value=1, maximum=3, unit="doses")'
    assert ceiling in bounds.read_text()
    if limits == "in mL":
        bounds.write_text(bounds.read_text().replace(
            ceiling, 'Ceiling(value=0.1, maximum=0.3, unit="mL")'))
    elif limits == "past the pump":
        service.kiosk.pump.most = 2  # as the USB bridge's pump has (`bridge.Pump.most`)
        bounds.write_text(bounds.read_text() + "\n")
    else:
        (cage.subjects / "cd02" / sizes.ADDED).write_text(json.dumps({
            "name": "jackpot", "value": 2, "maximum": 120, "unit": "doses",
            "by": {"kind": "box", "name": "ana"}, "at": cage.clock.wall() - 60, "run": None,
            "warned_high": False}) + "\n")

    service.kiosk._page.frame = None
    service.kiosk._page.files_read_at = None
    (row,) = [r for r in _step(service).kiosk_frame.assignments if r.animal == "cd02"]
    assert said in row.checks_said and row.checks == ()

    assert service.kiosk.open_lane("cd02", cage.clock.wall()) is None
    assert said in service.kiosk._refused["cd02"]


def test_a_gaze_tasks_approval_says_nothing_untrue_of_a_settle_a_lane_never_uses(tmp_path):
    """**The merge review's M2** (2026-12-12): a gaze task proposed for cd02 with a fixation hold no
    longer than the settle before the fixation code. On a rig that is a warning; a lane strobes no
    such code, so cd02's approval lists no warning of it, and of a settle the assignment gives it
    says that it does nothing there."""
    cage, service = _opened(tmp_path, [], second_task=True)
    shutil.copy(Path("tasks/fixation_detection.py"), cage.tasks)

    def previewed(values):
        _step(service, link.EditAssignment(
            animal="cd02", fields={"task": "fixation_detection.py", "values": values},
            by=_cage.STAFF))
        service.kiosk._page.frame = None
        service.kiosk._page.files_read_at = None
        (row,) = [r for r in _step(service).kiosk_frame.assignments if r.animal == "cd02"]
        assert row.task == "fixation_detection.py"
        (starting,) = [item for item in row.checks if item.name == preflight.STARTING_VALUES]
        return {code for code, _ in row.run_warnings}, starting

    codes, starting = previewed({"fix_hold": 0.04})
    assert starting.result == preflight.PASS and "does nothing" not in starting.said
    assert check.SETTLE_SWALLOWS_HOLD not in codes and codes
    codes, starting = previewed({"fix_hold": 0.04, "fixation_settle": 0.1})
    assert starting.result == preflight.PASS and check.SETTLE_SWALLOWS_HOLD not in codes
    assert starting.said.endswith(
        "; 'fixation_settle' was given and does nothing here: no eye tracker reads an animal at a "
        "kiosk, so no fixation code is sent for it to time")
    task = _load_task(cage.tasks / "fixation_detection.py")
    for strobed, found in ((True, True), (False, False)):
        laid = preflight.laid_out(task, {"fix_hold": 0.04}, None, PROVISIONAL, DIRECT, SRGB, None,
                                  fixation_codes=strobed)
        assert (check.SETTLE_SWALLOWS_HOLD in {f.code for f in laid}) is found
        given = preflight.values(task, {"fixation_settle": 0.1}, fixation_codes=strobed)
        assert ("does nothing" in given.said) is not strobed


def test_the_approvals_pre_flight_is_taken_at_the_stage_its_lane_carries_on_from(tmp_path,
                                                                                 monkeypatch):
    """**The Task 18 re-review, R3**: where the animal's last kiosk record carries its lane on
    (`assignment.carried`), the approval's pre-flight is taken there, as the lane's start takes it:
    no start block of the assignment's, the carried stage on its session; where nothing carries,
    at the assignment's own start block."""
    import dataclasses
    import types

    from wl_xcon import kiosk as _kiosk_module

    cage, service = _opened(tmp_path, [])
    kiosk = service.kiosk
    taken = []

    def preflight(session, task_path, values, plan, start_block):
        taken.append((start_block, session.carried_on))
        raise RuntimeError("taken")

    kiosk.parts = dataclasses.replace(kiosk.parts, preflight=preflight)
    held = dataclasses.replace(assignment.load(cage.subjects, "cd02"), plan="training",
                               start_block="stage2")
    went = types.SimpleNamespace(position=1, stage="stage3")
    monkeypatch.setattr(_kiosk_module._assignment, "carried",
                        lambda root, animal, held, task, write=True, **_: went)
    kiosk._preview("cd02", held)
    monkeypatch.setattr(_kiosk_module._assignment, "carried",
                        lambda root, animal, held, task, write=True, **_: None)
    kiosk._page.previews.clear()
    kiosk._preview("cd02", held)
    assert taken == [(None, went), ("stage2", None)], taken


def test_the_approvals_pre_flight_reads_the_carried_record_and_writes_nothing(tmp_path):
    """**The Task 18 re-review, R3**: the preview reads where the lane would carry on from
    (`assignment.carried`) without writing: a record owed rows its session log carried is read with
    them and left as it was."""
    from wl_xcon import record as _record

    folder = tmp_path / "2027-01-13_01"
    (folder / "kiosk").mkdir(parents=True)
    xcon = folder / "ab01" / "xcon"
    xcon.mkdir(parents=True)
    (xcon / "trials.jsonl").write_text('{"a": 1}\n')
    row = {"kind": _record.LANE_ROW, "animal": "ab01", "file": "trials.jsonl", "row": {"a": 2}}
    (folder / "kiosk" / "session.jsonl").write_text(json.dumps(row) + "\n")
    left = assignment._mended(folder, "ab01", None, write=False)
    assert (xcon / "trials.jsonl").read_text() == '{"a": 1}\n'
    assert list(left) == ["trials.jsonl"] and len(left["trials.jsonl"]) == 1
    assignment._mended(folder, "ab01", None)
    assert (xcon / "trials.jsonl").read_text().count("\n") == 2


#: What no sentence the page writes for staff holds (the Task 18 review, I4): an ASCII double dash
#: used as a dash -- spaced, or between words; a command's flag (`--display`) may be named -- and an
#: exception's class name.
NOT_PROSE = re.compile(r"(?<=\S)--(?=\w)|(?<=\w)--(?=\S)|(?<=\s)--(?=\s)|--$"
                       r"|\w+(Error|Fault|Exception|Absent):"
                       # One-word class names the kiosk's own paths could raise (the Task 18
                       # re-review, R2), and any capitalized word at a sentence's head before a colon.
                       r"|\b(Refused|Torn|Exceeded|Unwired|Uncalibrated|Unresumable|Interrupted):"
                       r"|^[A-Z][A-Za-z]+: ")

PROSE = r"""() => Array.from(document.querySelectorAll('.prose, #k-said'))
  .map((node) => node.textContent.replace(/\s+/g, ' ').trim()).filter((text) => text)"""


def _not_prose(texts, animals=("ab01", "cd02")) -> list[str]:
    """Each sentence that is not prose for staff: a double dash, a class name, or a small first
    letter -- unless it opens with an animal's ID, which is small by rule, or a file's name."""
    return [text for text in texts
            if NOT_PROSE.search(text)
            or (text[:1].islower() and not text.startswith(tuple(animals))
                and not re.match(r"\S*\w[._/]\w", text))]


def test_every_sentence_the_page_writes_for_staff_is_prose(tmp_path, launched):
    """**The Task 18 review, I4**: a kiosk paused for its pump, whose lane cd02 a fault stopped, with
    a refusal, warnings, its pump's fault said and a command answered: every sentence the page writes
    for staff -- the pause band, each lane's state, each warning and refusal, each pre-flight item,
    the answer to a press -- has no ASCII `--`, no exception's class name and a capital first. The
    pause band says what stopped first, then when, with durations in units."""
    cage, service = _busy(tmp_path, paused=True)
    _step(service, link.EditAssignment(animal="cd02", fields={"values": {"fix_hold": 0.4}},
                                       by=_cage.STAFF))
    _step(service, link.EditAssignment(animal="cd02", fields={"values": {"fix_hold": 0.4}},
                                       by=_cage.STAFF))
    # `assignment.propose`'s own refusal, an `assignment.Refused` (the Task 18 re-review, R2),
    # worded at its source: no class name even before the page's filter.
    refused = _step(service, link.EditAssignment(animal="cd02", fields={"start_block": "stage2"},
                                                 by=_cage.STAFF)).refusals
    assert refused and not _not_prose([refused[-1].why[:1].upper() + refused[-1].why[1:]]), \
        refused
    for second in (5.0, 6.0, 10.0, 20.0, 21.0, 26.0, 27.0, 30.0):
        cage.clock.advance(max(0.0, second - cage.clock()))
        _step(service)
    assert service.kiosk.paused_for is not None and service.link.published[-1].refusals
    rig = _Page(launched, cage, service)
    try:
        rig.until("document.querySelector('[data-paused]') !== null")
        texts = []
        for tab in TABS:
            _tab(rig.page, tab)
            texts += rig.page.evaluate(PROSE)
        _tab(rig.page, "now")
        rig.page.click('[data-k="enroll"]')
        rig.until("!['', 'Sending…'].includes(document.querySelector('#k-said').textContent)")
        assert rig.page.text_content("#k-said") == "Sent — taken at taskd's next pass."
        texts += rig.page.evaluate(PROSE)
        assert len(texts) > 15, texts
        assert _not_prose(texts) == []
        band = rig.page.text_content("[data-paused] .prose")
        assert re.match(r"The pump failed at \d\d:\d\d:\d\d \(", band), band
        assert re.search(r"Paused for (\d+ s|\d+ min \d\d s) so far", band), band
        rig.page.wait_for_timeout(1200)  # past the countdown's first tick, which the script writes
        left = rig.page.text_content("#k-left").strip()
        assert re.fullmatch(r"\d+ min \d\d s|\d+ s", left), left
    finally:
        rig.close()


#: "Recent at the kiosk", each row's words.
FEED = "Array.from(document.querySelectorAll('#k-recent .prose')).map((n) => n.textContent)"


def test_a_restart_is_acknowledged_on_the_page_and_its_words_are_prose(tmp_path, launched):
    """**The restart's acknowledgement** (the kiosk plan's Task 19; the field draft §1.4): a kiosk
    resumed after a crash shows a band saying when it restarted, that it resumed, and that the lab
    host is told until someone acknowledges it here, with the button that does. Pressed, a
    `restart_acknowledged` row names who, and the band goes. Every sentence of the band and of
    "Recent at the kiosk" -- the restart and its acknowledgement among them -- is prose (the Task 18
    review's m1)."""
    from test_kiosk_restart import _restarted

    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])
    for second in (5.0, 6.0, 10.0):
        cage.clock.advance(max(0.0, second - cage.clock()))
        _step(service)
    again, _ = _restarted(cage)
    (restarted,) = _rows(cage, "restarted")
    rig = _Page(launched, cage, again)
    try:
        rig.until("document.querySelector('[data-restart]') !== null")
        band = rig.page.text_content("[data-restart] .prose")
        assert band.startswith("This kiosk session was restarted at ") and "resumed" in band, band
        assert "acknowledges it here" in band
        texts = rig.page.evaluate(PROSE)
        feed = rig.page.evaluate(FEED)
        assert any("restart" in text.lower() for text in feed), feed
        rig.page.click('[data-k="ack-restart"]')
        rig.until("document.querySelector('[data-restart]') === null")
        (acknowledged,) = _rows(cage, "restart_acknowledged")
        assert acknowledged["by"] == {"kind": "box", "name": NAME}
        assert acknowledged["restarted_at"] == restarted["at"]
        texts += rig.page.evaluate(PROSE)
        assert _not_prose(texts) == [], texts
        feed = rig.page.evaluate(FEED)
        assert any(text.startswith("Restart acknowledged by ") for text in feed), feed
    finally:
        rig.close()


def test_the_prose_check_finds_what_it_is_for():
    """The check above, shown each fault it is there to find."""
    assert _not_prose(["The pump faulted -- no trial", "Stopped (OSError: gone).", "the pump.",
                       "Ab01 went."]) == ["The pump faulted -- no trial", "Stopped (OSError: gone).",
                                          "the pump."]
    named = ["Not changed: Refused: a stage.", "It (Torn: x).", "Exceeded: y.", "Unwired: z.",
             "Uncalibrated: w.", "Jammed: the pump stalled."]
    assert _not_prose(named) == named
    assert _not_prose(["touch_task.py passes its checks."]) == []
    assert _not_prose(["ab01's lane stopped.", "The pump failed at 12:00:08 (it stalled).",
                       "Run wlx taskd --display to draw on it."]) == []
    assert _not_prose(["It stopped--then went.", "It stopped -- then went."]) == [
        "It stopped--then went.", "It stopped -- then went."]


def test_last_seen_is_when_the_animal_was_last_seen_not_when_it_arrived(tmp_path, launched):
    """**The Task 18 review, I5**: ab01 arrives at 5 s and is in view until 10 s; at 30 s its row
    says it was last seen when it left view -- the instant the `seen` row after its own was written
    -- not when it arrived."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.leave(10.0)])
    for second in (5.0, 6.0, 10.0, 11.0, 30.0):
        cage.clock.advance(max(0.0, second - cage.clock()))
        _step(service)
    seen = _rows(cage, "seen")
    arrived = next(i for i, row in enumerate(seen) if row["animal"] == "ab01")
    left = seen[arrived + 1]
    assert left["animal"] != "ab01" and left["at"] > seen[arrived]["at"]
    (row,) = [lane for lane in service.link.published[-1].kiosk_frame.lanes if lane.animal == "ab01"]
    # To the millisecond: a wall instant's relative tolerance would be half an hour.
    assert row.last_seen == pytest.approx(left["at"], abs=1e-3) and not row.here


def test_staff_enroll_assert_end_reward_and_end_on_a_plain_identity(tmp_path, launched):
    """**The Task 18 review, I6 and M2**: a kiosk whose identity is a plain camera, as on real
    hardware, takes a staff member's word from the page -- the service wraps it in
    `identity.Asserted` -- so *turn enrollment on*, *assert who this is* and *end the assertion*
    each act, recorded in the session log with the name on the page; *give reward* gives the manual
    reward; *end session*, confirmed, ends the kiosk."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])
    assert not isinstance(cage.identity, identity.Asserted)
    assert isinstance(service.identity, identity.Asserted)
    rig = _Page(launched, cage, service)
    try:
        rig.at(5.0)
        rig.page.click('[data-k="enroll"]')
        rig.until("!!document.querySelector('#k-assert-who')")
        rig.page.select_option("#k-assert-who", "cd02")
        rig.page.click('[data-k="assert"]')
        rig.at(6.0)
        rig.until("!!document.querySelector('[data-k=\"end-assertion\"]')")
        rig.page.click('[data-k="end-assertion"]')
        rig.at(7.0)
        changes = [(row["what"], row.get("animal"), row["by"]["name"])
                   for row in _rows(cage, "assertion")
                   if row["what"] in ("enrolling", "asserted", "assertion_ended")]
        assert changes == [("enrolling", None, NAME), ("asserted", "cd02", NAME),
                           ("assertion_ended", "cd02", NAME)], changes

        rig.page.click('[data-k="reward"]')
        rig.at(8.0)
        (manual,) = _rows(cage, "manual_reward")
        assert manual["by"]["name"] == NAME

        rig.page.click('[data-k="end"]')
        rig.page.click("#k-confirm-yes")
        rig.until("document.body.getAttribute('data-page') === 'kiosk-open'")
        assert service.kiosk is None
    finally:
        rig.close()


def test_a_page_that_cannot_be_built_before_its_first_is_still_the_kiosks(tmp_path):
    """**The Task 18 review, M11**: a kiosk whose page raises before it was ever built publishes a
    frame with nothing read, its session and settings alone -- the kiosk's page, never the
    console's -- and says once, in plain words, why; the frame crosses the wire and draws. **Each
    animal's row is built as far as it can be** (the Task 20 review, I3): `/health` reads a lane's
    state from it, so it is the lane's now."""
    cage, service = _opened(tmp_path, [])
    service.kiosk._page.frame = None

    def broken():
        raise ValueError("a row of the page's own")

    service.kiosk.frame = broken
    sent = _step(service)
    _step(service)
    assert _web.page_kind(sent) == "kiosk" and sent.kiosk_frame.session_id == FIRST
    assert sent.kiosk_frame.assignments == ()
    assert [(row.animal, row.state) for row in sent.kiosk_frame.lanes] == [
        (animal, "no_lane") for animal in service.kiosk._animals()]
    assert sent.kiosk_frame.lanes
    said = [c.said for c in service.controls if "could not be built" in c.said]
    assert said == [f"Kiosk session {FIRST}'s console page could not be built (a row of the "
                    f"page's own); trials and water go on, and the page shows what it last could"]
    crossed = link.decode(link.encode(sent))
    assert set(_web.kiosk_fragments(crossed, view(can_write=True))) == set(
        _web.KIOSK_FRAGMENT_IDS)


def test_settings_too_long_to_carry_whole_are_not_edited_on_the_page(tmp_path):
    """The editor sends an assignment's settings whole (the wire's edit replaces them whole), so an
    assignment with a setting past what the frame carries whole says so, carries none of them, and
    its editor refuses a setting's change rather than send the others away (XC-667)."""
    cage, service = _opened(tmp_path, [])
    _step(service, link.EditAssignment(animal="cd02", fields={"values": {"note": "x" * 400}},
                                       by=_cage.STAFF))
    service.kiosk.page_changed()
    service.kiosk._page.frame = None
    sent = _step(service)
    (row,) = [row for row in sent.kiosk_frame.assignments if row.animal == "cd02"]
    assert (row.values_whole, row.values_json) == (False, ())
    assert 'data-whole="0"' in _web.kiosk_fragments(sent, view(can_write=True))["k-assign"]


def test_doses_listed_as_unattributed_or_drunk_by_another_are_todays_alone(tmp_path):
    """**The Task 18 review, M4**: the lists say *today*, so a dose charged on an earlier lab day is
    not in them, and one charged today is."""
    cage, service = _opened(tmp_path, [])
    memory, today = service.kiosk.log.memory, lab_day(cage.clock.wall())
    for day, dose in (("2000-01-01", 1), (today, 2)):
        row = {"kind": "attributed", "at": cage.clock.wall(), "dose": dose, "earned_by": None,
               "received_by": None, "ml": 0.1, "doses": 1, "lab_day": day}
        memory.unattributed.append(row)
        memory.shared.append({**row, "earned_by": "ab01", "received_by": "cd02"})
    service.kiosk.page_changed()
    service.kiosk._page.frame = None
    k = _step(service).kiosk_frame
    assert len(k.unattributed) == len(k.shared) == 1
    assert "dose 2" in k.unattributed[0].said and "dose 2" in k.shared[0].said


def test_another_kiosk_session_on_the_page_draws_it_afresh(tmp_path, launched):
    """**The Task 18 review, M5**: a frame of another kiosk session -- the same kind of page -- makes
    the page load again, so nothing of the last session's stays on it."""
    import dataclasses

    cage, service = _opened(tmp_path, [])
    rig = _Page(launched, cage, service)
    try:
        rig.until("document.querySelector('#k-lanes') !== null")
        rig.page.evaluate("() => { window.__before = 1; }")
        sent = link.decode(link.encode(service.link.published[-1]))
        other = dataclasses.replace(sent, kiosk_frame=dataclasses.replace(
            sent.kiosk_frame, session_id="2027-01-14_02"))
        rig.hub.offer(other)
        rig.until("window.__before === undefined && document.querySelector('#k-lanes') !== null")
    finally:
        rig.close()


# --- one animal's lane ----------------------------------------------------------------------------


def test_pause_and_stop_act_on_one_animal(tmp_path, launched):
    """Both animals have lanes. *pause* on ab01's row pauses ab01's lane alone, with a `lane_paused`
    row naming ab01 and the person; *stop* on cd02's asks first, and once confirmed stops cd02's lane
    alone. ab01 stays paused, and each row says who."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.swap(15.0, "cd02"),
                                       _cage.leave(20.0)])
    rig = _Page(launched, cage, service)
    try:
        for second in (5.0, 10.0, 15.0, 20.0, 22.0):
            rig.at(second)
        assert set(service.kiosk.lanes) == {"ab01", "cd02"}
        _tab(rig.page, "animals")
        rig.page.click('[data-lane="ab01"][data-act="pause"]')
        rig.until("document.querySelector('.lane[data-animal=\"ab01\"]').getAttribute('data-state') === 'paused'")
        lanes = service.kiosk.lanes
        assert (lanes["ab01"].state, lanes["cd02"].state) == ("paused", "running")
        (paused,) = _rows(cage, "lane_paused")
        assert paused["animal"] == "ab01" and paused["by"]["name"] == NAME
        assert NAME in rig.page.text_content('.lane[data-animal="ab01"] .by')

        rig.page.click('[data-lane="cd02"][data-act="stop"]')
        assert rig.page.is_visible("#k-confirm")
        assert lanes["cd02"].state == "running", "a stop waits for its confirmation"
        rig.page.click("#k-confirm-yes")
        rig.until("document.querySelector('.lane[data-animal=\"cd02\"]').getAttribute('data-state') === 'stopped'")
        assert (lanes["ab01"].state, lanes["cd02"].state) == ("paused", "stopped")
        (stopped,) = _rows(cage, "lane_stopped")
        assert stopped["animal"] == "cd02" and stopped["by"]["name"] == NAME
    finally:
        rig.close()


# --- the open -------------------------------------------------------------------------------------


def _open_page(tmp_path, launched, **kwargs):
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01"), _cage.Animal("cd02")], [])
    service = _service(cage)
    _step(service)
    rig = _Page(launched, cage, service, **kwargs)
    rig.until("document.querySelector('#k-open') !== null")
    return cage, service, rig


def _fill_open(page) -> None:
    page.fill("#ko-cage", _cage.CAGE)
    page.fill("#ko-group", _cage.GROUP)
    page.fill("#ko-enrolled", "ab01 cd02")
    page.check("#ko-accept")


def test_the_roster_is_set_at_the_start_empty_by_default(tmp_path, launched):
    """A service with a camera and a panel and no kiosk open shows the kiosk's open form, its roster
    empty. Opened as it stands, the kiosk lets any enrolled face work: its `opened` row's roster is
    empty, and the page that loads in its place says who may work is any face in the group. Each
    setting's box starts at the kiosk's own start, the manual reward three doses. It no longer says
    that the data pipeline takes no kiosk session in: it does, an animal at a time (XC-678)."""
    cage, service, rig = _open_page(tmp_path, launched)
    try:
        page = rig.page
        assert page.input_value("#ko-roster") == ""
        assert "data pipeline" not in page.inner_text("body")
        assert page.input_value('[data-open="manual_doses"]') == "3"
        assert page.input_value('[data-open="pump_retry_s"]') == "600"
        assert page.input_value('[data-open="threshold"]') == "0.9"
        _fill_open(page)
        page.click("#ko-open")
        rig.until("document.body.getAttribute('data-page') === 'kiosk'")
        (opened,) = _rows(cage, "opened")
        assert opened["roster"] == [] and opened["enrolled"] == ["ab01", "cd02"]
        assert opened["settings"]["manual_doses"] == 3 and opened["settings"]["finger_mm"] is None
        assert service.kiosk.group.roster == frozenset()
        assert page.text_content("[data-roster]") == f"any face in {_cage.GROUP}"
    finally:
        rig.close()


def test_the_open_form_never_offers_the_test_monkey_and_refuses_it_in_plain_words(tmp_path,
                                                                                  launched):
    """**The merge review's M1** (2026-12-12): the folder of `testmonk`, the test monkey, sits among
    the animals' on every rig, and its name is an animal ID, so a kiosk opened with it would report
    its water to wl.works as an animal's. The form neither fills it in nor lists it; typed in, into
    either box and in any case, the page says why it does not open, and sends nothing. Taken out,
    the kiosk opens."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01"), _cage.Animal("cd02"),
                                 _cage.Animal("testmonk")], [])
    service = _service(cage)
    frame = _step(service)
    assert "testmonk" in frame.animals, "a rig's own open still offers it"
    rig = _Page(launched, cage, service)
    try:
        page = rig.page
        rig.until("document.querySelector('#k-open') !== null")
        assert page.input_value("#ko-enrolled") == "ab01 cd02"
        assert "testmonk" not in page.text_content("#k-open")
        _fill_open(page)
        for box, value, back in (("#ko-enrolled", "ab01 testmonk", "ab01 cd02"),
                                 ("#ko-roster", "Testmonk", "")):
            page.fill(box, value)
            page.click("#ko-open")
            assert page.text_content("#ko-msg") == (
                "Not sent: testmonk is the test monkey, not an animal in the cage, so a kiosk "
                "cannot enroll it or put it on the roster. Take it out, then open the kiosk.")
            page.fill(box, back)
        assert _step(service).kiosk is None
        page.click("#ko-open")
        rig.until("document.body.getAttribute('data-page') === 'kiosk'")
    finally:
        rig.close()


def test_a_roster_named_at_the_start_lets_only_its_animals_work(tmp_path, launched):
    """The roster box names ab01: the kiosk opens with ab01 alone on its roster, and the page says
    so."""
    cage, service, rig = _open_page(tmp_path, launched)
    try:
        _fill_open(rig.page)
        rig.page.fill("#ko-roster", "ab01")
        rig.page.click("#ko-open")
        rig.until("document.body.getAttribute('data-page') === 'kiosk'")
        (opened,) = _rows(cage, "opened")
        assert opened["roster"] == ["ab01"]
        assert rig.page.text_content("[data-roster]") == "ab01"
    finally:
        rig.close()


def test_the_finger_width_box_says_its_start_is_an_unmeasured_placeholder(tmp_path, launched):
    """The finger width's box starts blank and says its 15 mm start (`touch.FINGER_MM`) is a
    placeholder no one measured, that the lab should measure its animals' fingertip contact width on
    the panel and set it, and that it feeds only the dot-under-finger warning (TSK-84)."""
    cage, service, rig = _open_page(tmp_path, launched)
    try:
        box = '[data-setting="finger_mm"]'
        said = " ".join(rig.page.text_content(f"{box} [data-help]").split())
        for words in ("15 mm", "touch.FINGER_MM", "placeholder", "no one measured",
                      "should measure its animals' fingertip contact width on the panel",
                      "feeds only the dot-under-finger warning (TSK-84)"):
            assert words in said, words
        assert rig.page.input_value(f"{box} input") == ""
        assert "placeholder, not measured" in rig.page.text_content(f"{box} [data-say]")
        # Any width above zero, as the kiosk takes it, and no other (the Task 18 review, M13).
        for typed, said in (("0.2", ""), ("0", "Above 0.")):
            rig.page.fill(f"{box} input", typed)
            assert rig.page.text_content(f"{box} [data-say]") == said, typed
    finally:
        rig.close()


def test_a_pump_retry_wait_above_15_minutes_warns_and_still_opens(tmp_path, launched):
    """The PI, 2026-12-10, "Warn above 15 min": a pump retry wait of 16 minutes is warned on its box,
    saying the animals could go that long without kiosk water after a pump fault, never refused: the
    kiosk opens with it. 15 minutes exactly is not warned."""
    cage, service, rig = _open_page(tmp_path, launched)
    try:
        box = '[data-setting="pump_retry_s"]'
        rig.page.fill(f"{box} input", "900")
        assert rig.page.text_content(f"{box} [data-say]") == ""
        rig.page.fill(f"{box} input", "960")
        said = rig.page.text_content(f"{box} [data-say]")
        assert "above 15 min" in said and "without kiosk water" in said
        assert "warn" in rig.page.get_attribute(f"{box} [data-say]", "class")
        _fill_open(rig.page)
        rig.page.click("#ko-open")
        rig.until("document.body.getAttribute('data-page') === 'kiosk'")
        assert service.kiosk.settings.pump_retry_s == 960.0
    finally:
        rig.close()


# --- the warnings list ----------------------------------------------------------------------------


def test_each_lanes_run_warnings_are_in_the_warnings_list_dot_under_finger_among_them(tmp_path,
                                                                                       launched):
    """A finger as wide as 500 mm, so every held dot is under it: each lane's run accepts its warnings
    at its start, `dot-under-finger` among them. The Warnings tab lists every warning each lane's
    `warnings.jsonl` holds, named by its animal, in plain words."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.leave(10.0),
                                       _cage.arrive(15.0, "cd02")], finger_mm=500.0)
    rig = _Page(launched, cage, service)
    try:
        for second in (5.0, 10.0, 15.0, 16.0):
            rig.at(second)
        expected = set()
        for animal in ("ab01", "cd02"):
            path = cage.sessions / FIRST / animal / "xcon" / "warnings.jsonl"
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            assert "dot-under-finger" in [row["code"] for row in rows]
            # In plain words for staff (the Task 18 review, I4): its sentence, a capital first.
            expected |= {(animal, row["code"], " ".join(_web._prose(row["detail"]).split()))
                         for row in rows}
        _tab(rig.page, "warn")
        shown = rig.page.evaluate("""() => Array.from(document.querySelectorAll('#k-warnlist [data-warning]'))
            .map((row) => [row.getAttribute('data-animal'), row.getAttribute('data-warning'),
                           row.lastElementChild.textContent])""")
        assert {(a, c, " ".join(d.split())) for a, c, d in shown} == expected
        dots = [row for row in shown if row[1] == "dot-under-finger"]
        assert {row[0] for row in dots} == {"ab01", "cd02"}
        assert all("mm across on the panel" in row[2] for row in dots)
    finally:
        rig.close()


def test_the_kiosks_own_warning_stands_above_the_lanes_and_goes_by_itself(tmp_path, launched):
    """**The pump's calibration record past 30 days** is a warning of the kiosk's, nobody's to accept:
    a panel of its own above the lanes' run warnings, in plain words, counted on the tab, with no
    animal named, and never among the lanes'. With a record in force that says nothing, the panel
    isn't drawn."""
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])
    today = date.fromtimestamp(cage.clock.wall())
    ordinary = service.kiosk.calibration
    service.kiosk.calibration = dataclasses.replace(
        ordinary, measured_on=(today - timedelta(days=31)).isoformat())
    rig = _Page(launched, cage, service)
    text = "(q) => Array.from(document.querySelectorAll(q)).map((found) => found.innerText)"
    try:
        for second in (6.0, 12.0):
            rig.at(second)
        _tab(rig.page, "warn")
        rig.until("document.querySelector('#k-standing') && document.querySelector('#k-warnlist .idn')")
        (panel,) = rig.page.evaluate(text, "#k-standing")
        assert "The pump's calibration record is 31 days old" in panel
        lanes = rig.page.evaluate(text, "#k-warnlist .idn")
        assert lanes and set(lanes) == {"ab01"}
        (count,) = rig.page.evaluate(text, 'label[for="kt-warn"] .ct')
        assert int(count) == len(lanes) + 1
        service.kiosk.calibration = ordinary
        rig.at(14.0)
        rig.until("!document.querySelector('#k-standing')")
        assert set(rig.page.evaluate(text, "#k-warnlist .idn")) == {"ab01"}
    finally:
        rig.close()


# --- a file behind --------------------------------------------------------------------------------


def test_a_file_behind_shows_in_its_band_and_on_its_row_until_it_is_written(tmp_path, launched,
                                                                            monkeypatch):
    """XC-662: the disk refuses ab01's `trials.jsonl` from the start. While it does, the page shows a
    *file behind* band naming ab01 and the file, and ab01's row says so, however many rows it
    refuses, one band; cd02's row says nothing. Once the disk takes it (its `fault_cleared`), both
    are gone."""
    from test_kiosk_lane_record import _disk
    from wl_xcon import record

    cage, service = _opened(tmp_path, [_cage.arrive(1.0, "ab01"), _cage.swap(30.0, "cd02")])
    switch = _disk(monkeypatch, tmp_path, "ab01", (record.TRIALS,))
    rig = _Page(launched, cage, service)
    try:
        for second in range(2, 40, 2):
            rig.at(float(second))
        assert service.kiosk.lanes["ab01"].count >= 3
        rig.until("document.querySelectorAll('[data-behind]').length === 1")
        band = rig.page.text_content('[data-behind="ab01"]')
        assert "file behind · ab01" in band and record.TRIALS in band
        _tab(rig.page, "animals")
        assert rig.page.text_content('.lane[data-animal="ab01"] .behind') == (
            f"file behind · {record.TRIALS}")
        assert rig.page.query_selector('.lane[data-animal="cd02"] .behind') is None

        switch["on"] = False
        for second in range(40, 50, 2):
            rig.at(float(second))
        assert [row for row in _rows(cage, "fault_cleared") if row.get("animal") == "ab01"]
        rig.until("document.querySelectorAll('[data-behind]').length === 0")
        assert rig.page.query_selector('.lane[data-animal="ab01"] .behind') is None
    finally:
        rig.close()


# --- polish ---------------------------------------------------------------------------------------

#: The check, in the page (the mock-ups' `check.py`): every visible text run is measured by its own
#: line boxes; a run cut by its box or an ancestor that clips, off the window, over another run or
#: over a control, a dot or a bar is a problem; so is a page that scrolls sideways, and text below
#: 4.5:1 (3:1 large) against the first opaque ground behind it.
CHECK = r"""
() => {
  const problems = [];
  const vis = el => {
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (s.display === 'none' || s.visibility === 'hidden' || n.hidden) return false;
    }
    return true;
  };
  const name = el => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
    (typeof el.className === 'string' && el.className.trim() ? '.' + el.className.trim().split(/\s+/).join('.') : '');
  const texts = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let t = walker.nextNode(); t; t = walker.nextNode()) {
    if (!t.textContent.trim()) continue;
    const el = t.parentElement;
    if (!el || el.closest('script,style,svg') || !vis(el)) continue;
    const r = document.createRange(); r.selectNodeContents(t);
    const rects = [...r.getClientRects()].filter(q => q.width > 0.5 && q.height > 0.5);
    texts.push({node: t, el, rects, label: t.textContent.trim().slice(0, 40)});
  }
  for (const el of document.querySelectorAll('input:not([type=checkbox]):not([type=radio]),select')) {
    if (!vis(el)) continue;
    texts.push({node: null, el, rects: [el.getBoundingClientRect()], label: name(el)});
  }
  // A select's chosen words, cut by its own box, scroll nowhere: its width beside its own words' width.
  for (const el of document.querySelectorAll('select')) {
    if (!vis(el) || !el.selectedOptions.length) continue;
    const alone = el.cloneNode(false);
    alone.append(el.selectedOptions[0].cloneNode(true));
    alone.style.cssText = 'position:absolute;visibility:hidden;width:auto;min-width:0;max-width:none';
    el.parentElement.append(alone);
    const needs = alone.getBoundingClientRect().width;
    alone.remove();
    if (needs > el.getBoundingClientRect().width + 1) problems.push(`cut across: ${name(el)} "${el.selectedOptions[0].textContent.trim()}"`);
  }
  const hit = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 &&
                        Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
  const seen = new Set();
  for (const t of texts) {
    let el = t.el;
    while (el && getComputedStyle(el).display === 'inline') el = el.parentElement;
    if (!el || seen.has(el)) continue; seen.add(el);
    if (el.scrollWidth > el.clientWidth + 1) problems.push(`cut across: ${name(el)} "${t.label}"`);
    const s = getComputedStyle(el);
    if (s.overflowY !== 'visible' && el.scrollHeight > el.clientHeight + 1 && !['auto', 'scroll'].includes(s.overflowY))
      problems.push(`cut down: ${name(el)} "${t.label}"`);
  }
  for (const t of texts) {
    for (const q of t.rects) {
      if (q.left < -0.5 || q.right > window.innerWidth + 0.5) problems.push(`off the window: "${t.label}"`);
      for (let a = t.el.parentElement; a && a !== document.body; a = a.parentElement) {
        const s = getComputedStyle(a);
        if (s.overflowX === 'visible' && s.overflowY === 'visible') continue;
        if (['auto', 'scroll'].includes(s.overflowY) && s.overflowX !== 'hidden') continue;
        const b = a.getBoundingClientRect();
        if (q.left < b.left - 1 || q.right > b.right + 1 || q.top < b.top - 1 || q.bottom > b.bottom + 1)
          problems.push(`clipped by ${name(a)}: "${t.label}"`);
      }
    }
  }
  for (let i = 0; i < texts.length; i++) for (let j = i + 1; j < texts.length; j++) {
    const A = texts[i], B = texts[j];
    if (A.el.contains(B.el) && !A.node) continue;
    for (const a of A.rects) for (const b of B.rects) if (hit(a, b)) problems.push(`text over text: "${A.label}" / "${B.label}"`);
  }
  const boxes = [...document.querySelectorAll('button,.btn,.pill,.bar,.cam,img,.st,i.sw,input,select,.ct,.xbtn')].filter(vis);
  for (const t of texts) for (const box of boxes) {
    if (box.contains(t.el) || t.el.contains(box) || (t.node && box.contains(t.node))) continue;
    const b = box.getBoundingClientRect();
    for (const q of t.rects) if (hit(q, b)) problems.push(`text over ${name(box)}: "${t.label}"`);
  }
  const rgb = c => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null; const v = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return {r: v[0], g: v[1], b: v[2], a: v.length > 3 ? v[3] : 1}; };
  const lum = c => { const f = x => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const ground = el => { for (let n = el; n; n = n.parentElement) { const c = rgb(getComputedStyle(n).backgroundColor); if (c && c.a >= 0.99) return c; if (c && c.a > 0.01) return {translucent: true}; } return rgb(getComputedStyle(document.documentElement).backgroundColor) || {r: 255, g: 255, b: 255, a: 1}; };
  for (const t of texts) {
    if (!t.node) continue;
    const s = getComputedStyle(t.el), fg = rgb(s.color), bg = ground(t.el);
    if (!fg || t.el.closest('button:disabled,.btn:disabled')) continue;
    if (bg.translucent || fg.a < 0.99) { problems.push(`translucent color or ground: "${t.label}"`); continue; }
    const px = parseFloat(s.fontSize), bold = parseInt(s.fontWeight) >= 700;
    const need = (px >= 24 || (bold && px >= 18.66)) ? 3 : 4.5, got = ratio(fg, bg);
    if (got < need) problems.push(`contrast ${got.toFixed(2)} < ${need}: "${t.label}" (${s.color} on rgb(${bg.r}, ${bg.g}, ${bg.b}))`);
  }
  if (document.documentElement.scrollWidth > window.innerWidth + 1)
    problems.push(`page wider than the window: ${document.documentElement.scrollWidth} > ${window.innerWidth}`);
  return [...new Set(problems)];
}
"""
TABS = ("now", "animals", "faces", "assign", "warn")


def _problems(page, where: str) -> list[str]:
    page.evaluate("document.fonts.ready")
    found = [f"{where}: {problem}" for problem in page.evaluate(CHECK)]
    if not page.evaluate("document.head.firstElementChild.outerHTML.toLowerCase()"
                         ".startsWith('<meta charset=\"utf-8\"')"):
        found.append(f"{where}: <meta charset=\"utf-8\"> is not the head's first element")
    return found


#: **What the red border would cover**: any visible text or control within 5 px of the window's
#: sides, and any in the bar that stays put (the sticky top bar, the confirm bar) within 5 px of its
#: top or bottom, at the top of the page and scrolled down 300 px, where the sticky bar holds. The
#: page's own content scrolls past the top and bottom edges, as past any window's.
UNDER_BORDER = r"""
() => {
  const found = [], edge = 5;
  const look = () => {
    for (const el of document.querySelectorAll('body *')) {
      if (el.closest('#k-state,script,style') || el.offsetParent === null) continue;
      const own = Array.from(el.childNodes).some((c) => c.nodeType === 3 && c.textContent.trim());
      if (!own && !el.matches('button,input,select,.pill')) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1 || r.bottom < 0 || r.top > window.innerHeight) continue;
      const held = el.closest('.topbar,.confirm');
      if (r.left < edge || r.right > window.innerWidth - edge
          || (held && (r.top < edge || r.bottom > window.innerHeight - edge)))
        found.push(`under the red border at scroll ${window.scrollY}: ${el.tagName} "${el.textContent.trim().slice(0, 30)}"`);
    }
  };
  window.scrollTo(0, 0); look();
  window.scrollTo(0, 300); look();
  window.scrollTo(0, 0);
  return [...new Set(found)];
}
"""


def _under_border(page, where: str) -> list[str]:
    return [f"{where}: {problem}" for problem in page.evaluate(UNDER_BORDER)]


def _busy(tmp_path, *, paused: bool):
    """A kiosk with both animals' lanes, an unknown face, a swap, a proposal waiting and run
    warnings; paused for its pump's retry wait when `paused`. Its tasks declare a title and a name,
    the longest text the page gives a task (`web._task_said`)."""
    from test_rig_names import _declaring

    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.swap(5.5, "cd02"),
                                       _cage.unknown(20.0), _cage.arrive(26.0, "ab01")],
                            finger_mm=500.0, pump=_DeadPump() if paused else None,
                            second_task=True)
    for file, name, title in ((_cage.TASK, "touch_after_the_dot_dims", "Touch the target after the dot dims"),
                              (SECOND_TASK, "touch_the_second_target", "Touch the second target")):
        path = cage.tasks / file
        path.write_text(_declaring(path.read_text(), name=name, title=title))
    return cage, service


def test_no_text_overlaps_or_is_cut_at_1024_1280_1440(tmp_path, launched):
    """**Polished visuals** (the PI, 2026-11-20): the open form, and a busy kiosk on each of its tabs,
    running and paused for its pump with the red bar, its countdown and the red border, in both
    themes at 1024, 1280 and 1440 px wide: no text over text or over a control, none cut, clipped or
    off the window, no sideways scroll, every run of text at 4.5:1 or more against its ground, UTF-8
    declared first. And the page takes the theme kept, dark to start."""
    shots = os.environ.get("WLX_KIOSK_SHOTS")
    found: list[str] = []
    states = []
    cage, service = _busy(tmp_path / "running", paused=False)
    states.append(("running", cage, service))
    cage, service = _busy(tmp_path / "paused", paused=True)
    states.append(("paused", cage, service))
    for _, cage, service in states:
        _step(service, link.EditAssignment(animal="cd02", fields={"values": {"fix_hold": 0.4}},
                                           by=_cage.STAFF))
        for second in (5.0, 6.0, 10.0, 20.0, 21.0, 26.0, 27.0, 30.0):
            cage.clock.advance(max(0.0, second - cage.clock()))
            _step(service)
    # The paused kiosk restarted and not yet acknowledged (the kiosk plan's Task 19): its band and
    # its button beside the pause's, the most a kiosk's page shows at once.
    from test_kiosk_restart import _restarted

    cage, service = states[1][1], _restarted(states[1][1])[0]
    _step(service)
    states[1] = ("paused", cage, service)
    assert states[1][2].kiosk.paused_for is not None, "the dead pump paused the kiosk"
    assert states[0][2].kiosk.paused_for is None
    open_dir = tmp_path / "open"
    open_dir.mkdir()
    open_cage = _cage.Cage(open_dir, [_cage.Animal("ab01"), _cage.Animal("cd02")], [])
    open_service = _service(open_cage)
    _step(open_service)
    for theme in THEMES:
        for width in WIDTHS:
            rig = _Page(launched, open_cage, open_service, theme=theme, width=width)
            try:
                rig.until("document.querySelector('#k-open') !== null")
                assert rig.page.evaluate("document.documentElement.getAttribute('data-theme')") == theme
                rig.page.fill('[data-setting="pump_retry_s"] input', "960")
                found += _problems(rig.page, f"open {theme} {width}")
                if shots and width == 1280:
                    Path(shots).mkdir(parents=True, exist_ok=True)
                    rig.page.screenshot(path=str(Path(shots) / f"kiosk-open-{theme}-1280.png"),
                                        full_page=True)
            finally:
                rig.close()
            for state, cage, service in states:
                rig = _Page(launched, cage, service, theme=theme, width=width)
                try:
                    rig.until("document.querySelector('#k-lanes') !== null")
                    faulted = rig.page.evaluate("document.body.classList.contains('faulted')")
                    assert faulted == (state == "paused")
                    restart = rig.page.evaluate("document.querySelector('[data-restart] button') !== null")
                    assert restart == (state == "paused")
                    # The red border around the whole page while a fault pauses the kiosk, and
                    # none otherwise.
                    border = rig.page.evaluate("""() => { const s = getComputedStyle(document.body, '::after');
                        return [s.content, s.display, s.position, s.borderTopWidth, s.borderTopColor,
                                s.borderLeftWidth, s.inset]; }""")
                    if state == "paused":
                        assert border[1:] == ["block", "fixed", "5px", "rgb(179, 38, 30)", "5px",
                                              "0px"], border
                    else:
                        assert border[0] in ("none", "normal"), border
                    if state == "paused":
                        # The bar solid #B3261E, its countdown 24 px and no text larger.
                        bar = rig.page.evaluate("""() => {
                            const bar = document.querySelector('.topbar');
                            const big = document.querySelector('.resume b');
                            const larger = Array.from(document.querySelectorAll('body *'))
                              .filter((n) => n.offsetParent !== null && !n.closest('svg') && n.childNodes.length
                                && Array.from(n.childNodes).some((c) => c.nodeType === 3 && c.textContent.trim())
                                && parseFloat(getComputedStyle(n).fontSize) > 24)
                              .map((n) => n.tagName + ' ' + n.textContent.trim().slice(0, 30));
                            return [bar.className, getComputedStyle(bar).backgroundColor,
                                    big ? getComputedStyle(big).fontSize : null, big ? big.textContent : null, larger]; }""")
                        assert "paused" in bar[0].split() and bar[1] == "rgb(179, 38, 30)", bar
                        assert bar[2] == "24px" and bar[4] == [], bar
                    assert "Touch the target after the dot dims · touch_after_the_dot_dims" in (
                        rig.page.text_content("#k-lanes"))
                    for tab in TABS:
                        _tab(rig.page, tab)
                        found += _problems(rig.page, f"{state} {theme} {width} {tab}")
                        if state == "paused":
                            found += _under_border(rig.page, f"{state} {theme} {width} {tab}")
                        if shots and width == 1280 and (tab == "animals" or (
                                tab == "assign" and state == "running")):
                            Path(shots).mkdir(parents=True, exist_ok=True)
                            name = (f"kiosk-{state}-{theme}-1280.png" if tab == "animals"
                                    else f"kiosk-assign-{theme}-1280.png")
                            rig.page.screenshot(path=str(Path(shots) / name), full_page=True)
                finally:
                    rig.close()
    assert not found, "\n".join(found)


# --- the final review's fixes (2026-12-12): no water is silent, and no figure is said whole that is not


def _said(page, selector: str) -> str:
    return " ".join(page.inner_text(selector).split())


def test_a_pause_for_the_usb_bridge_does_not_say_manual_rewards_still_go(tmp_path, launched):
    """M5. While the USB bridge is the fault a press is refused, so the pause's banner does not offer
    one; while the camera is the fault, it does, since one is given."""
    from test_bridge import _bridged, _until
    from test_kiosk_faults import _cage_with
    from test_kiosk_binding import _kiosk as _on

    cage, service, cable, _ = _bridged(tmp_path / "bridge")
    for _ in range(5):
        _step(service)
    cable.unplug()
    _until(service, cage, lambda: service.kiosk.paused_for is not None)
    for _ in range(3):
        _step(service)
    seen = _cage_with(tmp_path / "camera", "camera")
    camera = _on(seen)
    seen.clock.advance(8.2)
    for _ in range(3):
        _step(camera)
    assert camera.kiosk.paused_for is not None
    for cage_, service_, gives in ((cage, service, False), (seen, camera, True)):
        rig = _Page(launched, cage_, service_)
        try:
            rig.until("document.querySelector('.banner.crit') !== null")
            said = _said(rig.page, ".banner.crit")
            assert "so far" in said and ("manual rewards still go" in said) is gives, said
        finally:
            rig.close()


def _short_of_figures(tmp_path):
    """A kiosk opened again the same day, its morning's session unreadable and its lanes' water shown:
    the page with the most notes beside its figures."""
    from test_service import _end

    cage, service = _busy(tmp_path, paused=False)
    for second in (5.0, 6.0, 10.0):
        cage.clock.advance(max(0.0, second - cage.clock()))
        _step(service)
    _step(service, _end(returned=None))
    (cage.sessions / FIRST / "kiosk" / "session.jsonl").write_bytes(b"\xff\xfe" * 40)
    _step(service, _kiosk_open(kiosk=_block()))
    for second in (20.0, 21.0, 26.0, 27.0, 30.0):
        cage.clock.advance(max(0.0, second - cage.clock()))
        _step(service)
    return cage, service


def _uncalibrated(tmp_path):
    """A kiosk open with no pump calibration record."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01"), _cage.Animal("cd02")],
                      [_cage.arrive(5.0, "ab01")])
    service = _service(cage, calibrated=False)
    _step(service, _kiosk_open(kiosk=_block()))
    for second in (5.0, 6.0, 10.0):
        cage.clock.advance(max(0.0, second - cage.clock()))
        _step(service)
    return cage, service


def test_figures_that_may_be_short_and_a_kiosk_with_no_water_say_so_with_nothing_cut(
        tmp_path, launched):
    """I2 and I3 on the page. An earlier session today that could not be read is said in a band and
    beside each animal's water; a kiosk with no pump calibration says in red that no reward is given
    and what to do. At 1024, 1280 and 1440 px, in both themes, nothing overlaps or is cut."""
    shots = os.environ.get("WLX_KIOSK_SHOTS")
    (tmp_path / "short").mkdir()
    (tmp_path / "none").mkdir()
    states = {"short": _short_of_figures(tmp_path / "short"),
              "uncalibrated": _uncalibrated(tmp_path / "none")}
    found: list[str] = []
    for state, (cage, service) in states.items():
        for theme in THEMES:
            for width in WIDTHS:
                rig = _Page(launched, cage, service, theme=theme, width=width)
                try:
                    rig.until("document.querySelector('#k-lanes') !== null")
                    if state == "short":
                        band = _said(rig.page, "#k-earlier")
                        assert ("An earlier session today could not be read (2027-01-14_01), so the "
                                "water and trials shown for today may be too low.") in band
                        _tab(rig.page, "animals")
                        notes = rig.page.eval_on_selector_all(
                            ".lane .earlier", "(all) => all.map((one) => one.textContent)")
                        assert notes == ["An earlier session today could not be read"] * 2
                        assert "none today" not in rig.page.content()
                    else:
                        band = _said(rig.page, "#k-uncalibrated")
                        assert "No lane opens and no reward is given" in band
                        assert "no dose calibration record was given to this kiosk" in band
                        assert rig.page.query_selector("#k-earlier") is None
                    for tab in ("now", "animals"):
                        _tab(rig.page, tab)
                        found += _problems(rig.page, f"{state} {theme} {width} {tab}")
                        if shots and width == 1024:
                            Path(shots).mkdir(parents=True, exist_ok=True)
                            rig.page.screenshot(path=str(
                                Path(shots) / f"kiosk-{state}-{tab}-{theme}-1024.png"), full_page=True)
                finally:
                    rig.close()
    assert not found, "\n".join(found)
