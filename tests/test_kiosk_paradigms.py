"""**A paradigm's identity in a kiosk lane** (the merge of the paradigms build after the kiosk's,
2026-12-13): what a task declares of itself (its name, title, code, home and also-in paradigms; the
paradigms design §3.5, §5.7 to §5.10) holds in a lane as it holds in a rig's run.

- Each lane's run records its own task's declared name, file, code and paradigms, and its card words
  carry that code beside the kiosk's session-wide run and block numbers (XC-685).
- A lane that goes on from its animal's last kiosk session, or after a restart, opens and is counted
  under its task's declared name.
- The rig's one refusal of a name (a second task file beside it declaring it) refuses a lane by name;
  a shared code and an unread paradigm are the run's warnings, accepted with the approval's others.

The library is made in `tmp_path`: two copies of the cage's touch task (`tests/fixtures/touch_task.py`),
each under a file name that is not its declared name, so a reading that names the file shows."""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import _cage
from test_kiosk_controls import _scripted
from test_kiosk_doses import _earn, _lanes
from test_kiosk_lanes import _earlier, _planned, _rows, _runs, _warnings
from test_kiosk_open import FIRST, _kiosk_open, _service
from test_kiosk_restart import _restarted
from test_rig_names import _declaring
from test_service import _step
from wl_xcon import assignment, check, preflight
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
