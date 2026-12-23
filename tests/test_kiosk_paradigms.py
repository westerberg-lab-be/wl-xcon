"""**A paradigm's identity in a kiosk lane** (the merge of the paradigms build after the kiosk's,
2026-12-13): what a task declares of itself (its name, title, code, home and also-in paradigms; the
paradigms design §3.5, §5.7 to §5.10) holds in a lane as it holds in a rig's run.

- Each lane's run records its own task's declared name, file, code and paradigms, and its card words
  carry that code beside the kiosk's session-wide run and block numbers (XC-685).
- A lane that goes on from its animal's last kiosk session, or after a restart, opens and is counted
  under its task's declared name.
- The rig's one refusal of a name (a second task file beside it declaring it) refuses a lane by name;
  a shared code and an unread paradigm are the run's warnings, accepted with the approval's others.
- The kiosk's page offers each task by its title and declared name, and the pre-flight staff approve
  from is taken again when a neighbor the rig judges by changes.

The library is made in `tmp_path`: two copies of the cage's touch task (`tests/fixtures/touch_task.py`),
each under a file name that is not its declared name, so a reading that names the file shows."""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest

import _cage
from _frames import view
from test_kiosk_controls import _scripted
from test_kiosk_doses import _earn, _lanes
from test_kiosk_lanes import _earlier, _planned, _rows, _runs, _warnings
from test_kiosk_open import FIRST, _kiosk_open, _service
from test_kiosk_restart import _restarted
from test_rig_names import _declaring
from test_service import _step
from wl_xcon import assignment, check, library, link, preflight, web
from wl_xcon.encode import BLOCK_START, RUN_ESCAPE, TRIAL_NUMBER
from wl_xcon.record import ACCEPTED_WARNINGS

ALPHA = Path(__file__).parent / "fixtures" / "library" / "paradigms" / "alpha.py"
#: The two tasks: each animal's file, and what it declares.
TASKS = {
    "ab01": ("first_file.py", dict(name="touch_left", title="Touch left", code=217, home="alpha",
                                   also_in=("beta",))),
    "cd02": ("second_file.py", dict(name="touch_right", title="Touch right", code=218,
                                    home="beta")),
}


def _library(tmp_path) -> Path:
    """The library's `tasks/`: the two tasks, and the paradigms they name, `alpha` and `beta`."""
    tasks = tmp_path / "library" / "tasks"
    tasks.mkdir(parents=True)
    paradigms = tasks.parent / "paradigms"
    paradigms.mkdir()
    for name in ("alpha", "beta"):
        (paradigms / f"{name}.py").write_text(
            ALPHA.read_text().replace('name="alpha"', f'name="{name}"'))
    source = (_cage.FIXTURES / _cage.TASK).read_text()
    for file, declared in TASKS.values():
        (tasks / file).write_text(_declaring(source, **declared))
    return tasks


def _opened(tmp_path, script=()):
    """A kiosk on the library, each animal's assignment its own task, approved as a cage's is."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in TASKS], list(script))
    cage.tasks = _library(tmp_path)
    for animal, (file, _) in TASKS.items():
        assignment.propose(cage.subjects, animal, {"task": file}, _cage.STAFF,
                           clock=cage.clock.wall)
        assignment.approve(cage.subjects, animal, _cage.ACKNOWLEDGED, _cage.STAFF,
                           clock=cage.clock.wall)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in TASKS})
    return cage, service


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def _payloads(codes: list[int], escape: int) -> list[tuple[int, int]]:
    """`(number, task code)` of each `escape` on the card, the stream walked escape by escape as
    `test_kiosk_record._numbered` walks it."""
    found, at = [], 0
    while at < len(codes):
        if codes[at] in (BLOCK_START, RUN_ESCAPE, TRIAL_NUMBER):
            if codes[at] == escape:
                found.append((codes[at + 1], codes[at + 2]))
            at += 4
        else:
            at += 1
    return found


# --- the record and the card ------------------------------------------------------------------------


def test_each_lanes_run_records_its_tasks_identity_and_strobes_its_code(tmp_path):
    """Two lanes on two tasks. Each lane's start row and trial rows name its own task by its declared
    name, its file beside it, its code and its paradigms with their versions, and no config; its card
    words carry its own code with the kiosk's numbers, its run's and its block's, so a reader of the
    neural stream tells the two lanes' tasks apart."""
    cage, service = _opened(tmp_path)
    lanes = dict(zip(TASKS, _lanes(service, cage, *TASKS)))
    for animal in ("ab01", "cd02", "ab01"):
        _earn(service, animal)

    for animal, (file, declared) in TASKS.items():
        folder = lanes[animal].session.directory
        (start,) = [row for row in _runs(folder) if row["event"] == "start"]
        assert (start["task"], start["task_file"]) == (declared["name"], str(cage.tasks / file))
        assert (start["task_code"], start["paradigm_home"]) == (declared["code"], declared["home"])
        assert start["paradigm_also_in"] == list(declared.get("also_in", ()))
        assert set(start["versions"]["paradigms"]) == {declared["home"],
                                                       *declared.get("also_in", ())}
        assert all(start["versions"]["paradigms"].values())
        assert (start["config"], start["config_settings"], start["config_changed"],
                start["versions"]["config"]) == (None, None, None, None)
        assert {row["task"] for row in _jsonl(folder / "trial_starts.jsonl")} == {declared["name"]}
    assert _payloads(cage.card.codes, RUN_ESCAPE) == [(1, 217), (2, 218)]
    assert _payloads(cage.card.codes, BLOCK_START) == [(1, 217), (2, 218)]


def test_a_rebuilt_lane_is_counted_under_its_declared_name(tmp_path):
    """After a restart the lane's next run is its task's second, by its declared name, with the same
    identity, and its block and run strobe the same code under new session-wide numbers."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")

    again, _ = _restarted(cage)
    (lane,) = _lanes(again, cage, "ab01")
    _earn(again, "ab01")

    first, second = [row for row in _runs(lane.session.directory) if row["event"] == "start"]
    assert (second["run_in_task"], second["task_in_session"]) == (2, 1)
    identity = ("task", "task_file", "task_code", "paradigm_home", "paradigm_also_in")
    assert [second[key] for key in identity] == [first[key] for key in identity]
    assert second["versions"]["paradigms"] == first["versions"]["paradigms"]
    assert {code for _, code in _payloads(cage.card.codes, RUN_ESCAPE)} == {217}
    numbers = [number for number, _ in _payloads(cage.card.codes, RUN_ESCAPE)]
    assert len(set(numbers)) == 2


# --- going on ----------------------------------------------------------------------------------------


def test_a_lane_that_goes_on_from_its_last_kiosk_session_names_no_config(tmp_path):
    """A lane goes on from its animal's last kiosk session (`Session.carried_on`), not from a run of
    its own session: its pre-flight says where it goes on from, and names no config that run would
    preselect, since no kiosk lane starts from one; and the lane opens."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal("ab01")], [])
    held = _planned(tmp_path, cage)
    _earlier(cage, held)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {"ab01": "target"})
    parts, taken = service.kiosk.parts, []

    def preflight_(*args, **kwargs):
        checked, owed = parts.preflight(*args, **kwargs)
        taken.append(checked)
        return checked, owed

    service.kiosk.lanes_from(dataclasses.replace(parts, preflight=preflight_))

    (lane,) = _lanes(service, cage, "ab01")

    (checked,) = taken
    assert "last kiosk session left it" in checked.continues
    assert checked.continues_config is None
    (start,) = _runs(lane.session.directory)
    assert start["start_block"] == "Hard"


# --- the rig's findings of a library ---------------------------------------------------------------


def test_a_task_name_declared_twice_refuses_the_lane_naming_both_files(tmp_path):
    """The rig's one refusal of a name, in a lane: a second task file declaring ab01's task's name
    refuses its lane by name with nothing written for it, while cd02's lane opens; with the file
    gone, ab01's opens."""
    cage, service = _opened(tmp_path)
    copied = cage.tasks / "copied.py"
    shutil.copy(cage.tasks / "first_file.py", copied)

    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is None

    (row,) = _rows(cage, "lane_refused", "ab01")
    (warning,) = _warnings(service, "ab01")
    for said in (row["why"], warning):
        assert "first_file.py" in said and "copied.py" in said and "touch_left" in said
    assert not (cage.sessions / FIRST / "ab01").exists()
    _lanes(service, cage, "cd02")
    copied.unlink()
    _lanes(service, cage, "ab01")


def test_a_shared_code_and_an_unread_paradigm_are_warnings_the_approval_accepts(tmp_path):
    """A second task declaring ab01's code, and its also-in paradigm's file gone: warnings, never a
    refusal. Its approval acknowledged the run's warnings, so the lane opens with both in its
    `accepted_warnings.jsonl`, the paradigm it could not read recorded with no version; an approval
    that did not acknowledge them refuses the lane, naming the item."""
    cage, service = _opened(tmp_path)
    (cage.tasks / "third_file.py").write_text(_declaring(
        (_cage.FIXTURES / _cage.TASK).read_text(), name="another", code=217))
    (cage.tasks.parent / "paradigms" / "beta.py").unlink()

    (lane,) = _lanes(service, cage, "ab01")

    said = {row["code"]: row["detail"]
            for row in _jsonl(lane.session.directory / ACCEPTED_WARNINGS)}
    assert "third_file.py" in said[check.TASK_CODE_SHARED]
    assert "'beta'" in said[check.PARADIGM_UNREAD]
    (start,) = _runs(lane.session.directory)
    assert start["versions"]["paradigms"]["alpha"]
    assert start["versions"]["paradigms"]["beta"] is None

    assignment.approve(cage.subjects, "cd02", (preflight.PUMP_CALIBRATION, preflight.EYE_TRACKER),
                       _cage.STAFF, clock=cage.clock.wall)
    assert service.kiosk.open_lane("cd02", cage.clock.wall()) is None
    (row,) = _rows(cage, "lane_refused", "cd02")
    assert preflight.WARNINGS in row["why"]


# --- the page ----------------------------------------------------------------------------------------


def _assigned(service, animal: str) -> link.AssignmentRow:
    """`animal`'s assignment on the next frame, the page's kept files read again."""
    service.kiosk._page.frame = None
    service.kiosk._page.files_read_at = None
    (row,) = [r for r in _step(service).kiosk_frame.assignments if r.animal == animal]
    return row


@pytest.mark.parametrize("changed", ["a neighbor takes its name", "its paradigm goes",
                                     "a part it imports breaks", "two of its configs share a name",
                                     "a stimulus file it reads goes bad"])
def test_the_approvals_pre_flight_is_taken_again_when_its_library_changes(tmp_path, changed):
    """The pre-flight staff approve from is kept while what it reads stands. Since the paradigms
    build it reads the task's neighbors, its configs, paradigms and parts too, and the stimulus files
    its task loads (the join review's m4), so each changing beside an unchanged task file takes it
    again, with no command sent."""
    cage, service = _opened(tmp_path)
    root = cage.tasks.parent
    if changed == "a part it imports breaks":
        (root / "parts").mkdir()
        (root / "parts" / "point.py").write_text("SIZE = 3.0\n")
        path = cage.tasks / "first_file.py"
        path.write_text(path.read_text().replace(
            "from wl_xcon.photometry import Gray",
            "from parts.point import SIZE\nfrom wl_xcon.photometry import Gray", 1))
        service.kiosk.page_changed()
    if changed == "a stimulus file it reads goes bad":
        (root / "stimuli" / "sets").mkdir(parents=True)
        (root / "stimuli" / "sets" / "dot.json").write_text("{}")
        path = cage.tasks / "first_file.py"
        path.write_text(path.read_text().replace(
            "from wl_xcon.photometry import Gray",
            "import json\nfrom pathlib import Path\nfrom wl_xcon.photometry import Gray\n"
            'json.loads((Path(__file__).resolve().parents[1] / "stimuli" / "sets" / "dot.json")'
            ".read_text())", 1))
        service.kiosk.page_changed()
    before = _assigned(service, "ab01")
    assert not [item for item in before.checks if item.result == preflight.FAIL]
    assert before.checks_said == ""

    if changed == "a neighbor takes its name":
        shutil.copy(cage.tasks / "first_file.py", cage.tasks / "copied.py")
        (failed,) = [item for item in _assigned(service, "ab01").checks
                     if item.result == preflight.FAIL]
        assert failed.name == preflight.TASK_CHECKS and "copied.py" in failed.said
    elif changed == "its paradigm goes":
        (root / "paradigms" / "beta.py").unlink()
        assert check.PARADIGM_UNREAD in {c for c, _ in _assigned(service, "ab01").run_warnings}
    elif changed == "two of its configs share a name":
        (cage.tasks / "touch_left").mkdir()
        for stem in ("easy_start", "easystart"):
            (cage.tasks / "touch_left" / f"{stem}.py").write_text("")
        (failed,) = [item for item in _assigned(service, "ab01").checks
                     if item.result == preflight.FAIL]
        assert "easy_start" in failed.said and "easystart" in failed.said
    elif changed == "a stimulus file it reads goes bad":
        (root / "stimuli" / "sets" / "dot.json").write_text("{not json")
        assert "could not be taken" in _assigned(service, "ab01").checks_said
    else:
        (root / "parts" / "point.py").write_text("SIZE = \n")
        assert "part point did not load" in _assigned(service, "ab01").checks_said


def test_the_approvals_pre_flight_is_not_taken_again_while_its_library_stands(tmp_path):
    """Nothing it reads changed, so nothing is loaded again: the page is built at a boundary, between
    two animals' trials."""
    cage, service = _opened(tmp_path)
    _assigned(service, "ab01")
    kept = dict(service.kiosk._page.previews)
    _assigned(service, "ab01")
    assert len(kept) == 2
    assert all(service.kiosk._page.previews[key] is found for key, found in kept.items())


def test_the_kiosks_page_offers_each_task_by_its_title_and_declared_name(tmp_path):
    """The kiosk page's task choice says what the rig's picker says (the paradigms design §5.8): the
    title and the declared name, its value the file name an assignment holds. A task not offered any
    more is shown as its assignment names it."""
    cage, service = _opened(tmp_path)
    frame = link.decode(link.encode(_step(service)))
    (row,) = [r for r in frame.kiosk_frame.assignments if r.animal == "ab01"]

    body = web._assignment_editor(row, frame, "")

    assert '<option value="first_file.py" selected>Touch left · touch_left</option>' in body
    assert '<option value="second_file.py">Touch right · touch_right</option>' in body
    page = web._kiosk_assign(frame, frame.kiosk_frame, view())
    assert "<dt>task</dt><dd>Touch left · touch_left · plain run" in page
    (cage.tasks / "first_file.py").unlink()
    frame = link.decode(link.encode(_step(service)))
    body = web._assignment_editor(row, frame, "")
    assert '<option value="" selected>first_file.py</option>' in body


def test_the_kiosks_lane_row_names_its_task_by_its_declared_name(tmp_path):
    """A lane's row says its running task as the picker does."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    service.kiosk._page.frame = None
    frame = _step(service)

    body = web._kiosk_animals(frame, frame.kiosk_frame, view())

    assert '<span class="mono">Touch left · touch_left</span>' in body
    (row,) = [r for r in frame.kiosk_frame.lanes if r.animal == "ab01"]
    assert row.task == "first_file.py", "the wire's reading stays the file, as published"


def test_a_kiosk_reads_a_tasks_title_again_only_when_its_file_changes(tmp_path, monkeypatch):
    """A kiosk publishes between every two trials, so the offered titles are not parsed at each
    boundary: a file is read again when its size or time of change does."""
    from wl_xcon import service as _service_module

    cage, service = _opened(tmp_path)
    read = []

    def counted(path):
        read.append(Path(path).name)
        return library.offered_title(path)

    monkeypatch.setattr(_service_module, "offered_title", counted)
    _step(service)
    _step(service)
    assert read == []
    path = cage.tasks / "second_file.py"
    path.write_text(path.read_text().replace('title="Touch right"', 'title="Touch the right"'))
    frame = _step(service)
    assert read == ["second_file.py"]
    assert dict((file, title) for file, _, title in frame.offered_titles)[
        "second_file.py"] == "Touch the right"
    (cage.tasks / "first_file.py").unlink()
    assert [file for file, *_ in _step(service).offered_titles] == ["second_file.py"]
