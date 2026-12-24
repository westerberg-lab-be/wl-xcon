"""The ask for a missing size (XC-451; the reward structure plan's Task 11; its design's §8 and
§16, item 10, approved by the PI 2026-12-19: "Any signed-in person, warn high").

A run whose task pays a size the animal's limits lack cannot start: the run's start pre-flight
has an item (`preflight.missing_sizes`) that fails naming each such size and
`subjects/<animal>/bounds.py`, and `preflight.gate`'s rule (a fail blocks) is unchanged. A person
answers on the console (`link.AddSize`): any signed-in person enters the size's starting value and
maximum, recorded by name. The answer is checked like any limit in `sizes.ask` (the controller's
ruling F9): both numbers real and not negative, the value not past the maximum, the unit the
animal's other reward entries use, a name not already there, and a maximum above 10 mL saved only
once its warning is accepted. It is saved beside the animal's limits (`sizes_added.jsonl`, with
who, when and the run), joins the session's limits, and is written into the session's
`config.json` too, so the session can still be resumed (the controller's ruling F10). The next
run does not ask again. `wlx run`, which has no console, refuses at start with the item's
sentence, and a kiosk lane's run fails its item (the plan's Call 7).

The new names are imported inside each test, so that before they exist a test fails rather than
erroring at collection.
"""

from __future__ import annotations

import json
import math

import pytest

from _sessions import WALL
from test_kiosk_doses import _opened
from test_kiosk_lanes import _bounds as _lane_bounds, _rows
from test_service import (
    BY, TASK, UNKNOWN, VALUES, _folders, _made, _open, _run_to_its_end, _start, _step,
)
from wl_xcon.actor import Box
from wl_xcon.bounds import Ceiling, Exceeded
from wl_xcon.cli import main
from wl_xcon.link import CheckRun, ResumeSession

#: Who answers, beside `BY` (jake): a second person, so a row is seen to name the one who answered.
ANA = Box("ana")
ITEM = "reward sizes"
SESSION = "2027-01-14_01"


def _paying_a_jackpot(folders) -> None:
    """The service's one task pays `jackpot` on every trial (a 1-in-1 chance), a size
    `testmonk`'s limits lack."""
    _, tasks, _ = folders
    task = tasks / TASK
    task.write_text(task.read_text() + (
        "\nimport dataclasses as _dataclasses\n"
        "from wl_xcon.task import ByChance, Rewards, Size\n"
        "TASK = _dataclasses.replace(TASK, rewards=Rewards(\"animal\", (Size('reward_correct'), "
        "Size('jackpot')), \"reward_correct\", (ByChance('jackpot', 'jackpot', 1),)))\n"))


def _service(tmp_path):
    folders = _folders(tmp_path)
    _paying_a_jackpot(folders)
    service = _made(folders)
    _step(service, _open())
    return folders, service


def _ask(name="jackpot", value=0.35, maximum=0.5, accept_high=False, by=BY):
    from wl_xcon.link import AddSize

    return AddSize(by=by, name=name, value=value, maximum=maximum, accept_high=accept_high)


def _item(frame):
    found = [item for item in frame.preflight.items if item.name == ITEM]
    assert len(found) == 1, frame.preflight.items
    return found[0]


def _checked(service):
    return _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))


def _added_rows(folders) -> list[dict]:
    from wl_xcon.sizes import ADDED

    path = folders[0] / "testmonk" / ADDED
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _refusals(frame) -> list[str]:
    return [refusal.why for refusal in frame.refusals]


def _config_bounds(service) -> dict:
    return json.loads((service.session.directory / "config.json").read_text())["bounds"]


def test_a_run_paying_a_missing_size_cannot_start_until_a_person_answers(tmp_path):
    """The run's pre-flight fails one item, naming the size and the animal's limits file, and the
    task checks item does not fail a second time for the same cause (the controller's ruling F37);
    a start is refused and nothing runs. Once a person has answered on the console, the same start
    runs, paying the size at the value entered."""
    folders, service = _service(tmp_path)

    checked = _checked(service)

    item = _item(checked)
    assert item.result == "fail", item
    assert "'jackpot'" in item.said and "subjects/testmonk/bounds.py" in item.said, item.said
    assert checked.preflight.missing == ("jackpot",)
    assert checked.preflight.missing_unit == "mL"
    tasks = next(i for i in checked.preflight.items if i.name == "task checks")
    assert tasks.result == "pass", tasks.said
    refused = _step(service, _start())
    assert any(ITEM in why and "'jackpot'" in why for why in _refusals(refused)), refused.refusals
    assert service.session.run_index is None and service.session.welfare.pump.delivered == []

    _step(service, _ask())
    _step(service, _start())
    _run_to_its_end(service)

    assert set(service.session.welfare.pump.delivered) == {0.35}


def test_every_size_the_task_pays_is_named_once_a_linked_one_among_them(tmp_path):
    """Every declared size is checked, a linked one too (the controller's ruling F40), each named
    once in the declaration's order, and the item's sentence counts them; its base, which
    `testmonk`'s limits hold, is not asked for."""
    folders = _folders(tmp_path)
    task = folders[1] / TASK
    task.write_text(task.read_text() + (
        "\nimport dataclasses as _dataclasses\n"
        "from wl_xcon.task import ByChance, Rewards, Size\n"
        "TASK = _dataclasses.replace(TASK, rewards=Rewards(\"animal\", (Size('reward_correct'), "
        "Size('double', base='reward_correct', multiple=2), Size('jackpot')), "
        "\"reward_correct\", (ByChance('jackpot', 'jackpot', 1),)))\n"))
    service = _made(folders)
    _step(service, _open())

    checked = _checked(service)

    item = _item(checked)
    assert checked.preflight.missing == ("double", "jackpot")
    assert item.said.startswith("'double', 'jackpot' have no maximum in testmonk's limits"), item.said
    assert "each one's starting value and maximum" in item.said


def test_the_row_records_who_and_when_and_the_run(tmp_path):
    """The answer is one row of `subjects/testmonk/sizes_added.jsonl`: the size, its starting value,
    maximum and unit, who entered it, when (the session's clock), and the run it was asked for --
    the session's first run, numbered from 0 as the record numbers runs, and after a run the next.
    The session's limits and its `config.json` hold it, and the console's feed says it."""
    folders, service = _service(tmp_path)

    _step(service, _ask(by=ANA))

    (row,) = _added_rows(folders)
    assert {key: row[key] for key in ("name", "value", "maximum", "unit", "run", "warned_high")} \
        == {"name": "jackpot", "value": 0.35, "maximum": 0.5, "unit": "mL", "run": 0,
            "warned_high": False}
    assert row["by"] == {"kind": "box", "name": "ana"}
    assert abs(row["at"] - WALL) < 3600, row["at"]
    assert service.session.spec.bounds.ceilings["jackpot"] == Ceiling(0.35, 0.5, "mL")
    assert _config_bounds(service)["ceilings"]["jackpot"] == {
        "value": 0.35, "maximum": 0.5, "unit": "mL"}
    frame = _step(service)
    assert any(control.kind == "size" and "jackpot" in control.said and control.by == ANA
               for control in frame.controls), frame.controls

    _step(service, _start())
    _run_to_its_end(service)
    _step(service, _ask(name="reward_small", value=0.05, maximum=0.1))

    assert [row["run"] for row in _added_rows(folders)] == [0, 1]


def test_the_next_run_does_not_ask_again(tmp_path):
    """**The path**: a size asked for mid-session is there for the session's next run, whose item
    passes; and after the process stops and the session is resumed -- which compares the animal's
    limits with `config.json`'s (F10) -- it is still there, the next run's item still passes, and
    it is still held under its maximum: a value past it is refused, and the run pays the value."""
    folders, service = _service(tmp_path)
    _step(service, _ask())
    _step(service, _start())
    _run_to_its_end(service)

    assert _item(_checked(service)).result == "pass"
    assert len(_added_rows(folders)) == 1
    # the process stops; a second service over the same folders resumes the session
    second = _made(folders)
    resumed = _step(second, ResumeSession(by=BY, session_id=SESSION))

    assert resumed.phase == "between_runs", _refusals(resumed)
    assert second.session.spec.bounds.ceilings["jackpot"] == Ceiling(0.35, 0.5, "mL")
    assert _item(_checked(second)).result == "pass"
    with pytest.raises(Exceeded, match="jackpot"):
        second.session.spec.bounds.validate("jackpot", 0.6)
    _step(second, _start(acknowledged=(*UNKNOWN, "warnings")))
    _run_to_its_end(second)
    assert set(second.session.welfare.pump.delivered) == {0.35}
    assert len(_added_rows(folders)) == 1


class _Killed(BaseException):
    """The process killed: nothing below the point it is raised at runs, no `except` takes it."""


def test_a_process_killed_between_the_row_and_config_json_resumes_with_the_size(
    tmp_path, monkeypatch
):
    """The controller's follow-up to Task 11: the process is killed after the size's row is
    written and before the session's `config.json` gains it. The session is resumed all the same
    -- the size taken from its row, as one added in this session, never as a change of limits --
    with the size there and still held under its maximum, and `config.json` repaired, so the next
    resume compares equal. A size its `config.json` lacks from before the session opened is still
    a change, and refused (`test_a_size_added_before_the_session_is_still_a_change`)."""
    from wl_xcon import taskd

    folders, service = _service(tmp_path)
    before = _config_bounds(service)

    def killed(*_args, **_kwargs):
        raise _Killed

    monkeypatch.setattr(taskd, "record_added_sizes", killed)
    with pytest.raises(_Killed):
        _step(service, _ask())
    monkeypatch.undo()
    assert [row["name"] for row in _added_rows(folders)] == ["jackpot"]
    assert _config_bounds(service) == before, "killed between the two writes"

    second = _made(folders)
    resumed = _step(second, ResumeSession(by=BY, session_id=SESSION))

    assert resumed.phase == "between_runs", _refusals(resumed)
    assert second.session.spec.bounds.ceilings["jackpot"] == Ceiling(0.35, 0.5, "mL")
    with pytest.raises(Exceeded, match="jackpot"):
        second.session.spec.bounds.validate("jackpot", 0.6)
    assert _config_bounds(second)["ceilings"]["jackpot"] == {
        "value": 0.35, "maximum": 0.5, "unit": "mL"}, "config.json repaired"
    assert _item(_checked(second)).result == "pass"
    _step(second, _start(acknowledged=(*UNKNOWN, "warnings")))
    _run_to_its_end(second)
    assert set(second.session.welfare.pump.delivered) == {0.35}


def test_a_size_added_before_the_session_is_still_a_change(tmp_path):
    """Only a row entered during the session (at or after its departure) is taken as its own: a
    row dated before the session opened, which its `config.json` lacks, is a change of the
    animal's limits since then, and the resume is refused, naming it, as before."""
    folders, service = _service(tmp_path)
    _step(service, _ask())
    path = folders[0] / "testmonk" / "sizes_added.jsonl"
    row = json.loads(path.read_text())
    path.write_text(path.read_text() + json.dumps(
        {**row, "name": "bonus", "at": row["at"] - 10 * 3600}) + "\n")

    second = _made(folders)
    resumed = _step(second, ResumeSession(by=BY, session_id=SESSION))

    assert second.session is None
    assert any("bounds changed" in why and "(bonus)" in why for why in _refusals(resumed)), (
        _refusals(resumed))


def test_a_maximum_above_10_ml_is_saved_only_with_its_warning_accepted_and_names_who(tmp_path):
    """A maximum of 12 mL per reward is refused, with the warning's sentence, until the person
    accepts it; accepted, it is saved, the row naming who accepted it and that it was warned."""
    folders, service = _service(tmp_path)

    refused = _step(service, _ask(value=0.35, maximum=12.0))

    assert ("a maximum of 12 mL per reward is above 10 mL, the runaway bound (REW-03); accept "
            "the warning to save it") in _refusals(refused)[-1]
    assert _added_rows(folders) == [] and "jackpot" not in service.session.spec.bounds.ceilings

    _step(service, _ask(value=0.35, maximum=12.0, accept_high=True, by=ANA))

    (row,) = _added_rows(folders)
    assert (row["maximum"], row["warned_high"], row["by"]) == (
        12.0, True, {"kind": "box", "name": "ana"})
    assert service.session.spec.bounds.ceilings["jackpot"] == Ceiling(0.35, 12.0, "mL")


@pytest.mark.parametrize("value, maximum", [
    (0.35, -1.0), (0.35, math.nan), (0.35, math.inf), (0.35, 0.2), (-0.1, 0.5), (math.nan, 0.5),
])
def test_a_negative_nan_inf_or_below_its_value_maximum_is_refused(tmp_path, value, maximum):
    """Each refused with a sentence, nothing saved and nothing added; the item still fails."""
    folders, service = _service(tmp_path)

    refused = _step(service, _ask(value=value, maximum=maximum))

    assert "jackpot" in _refusals(refused)[-1] and "not saved" in _refusals(refused)[-1], \
        _refusals(refused)
    assert _added_rows(folders) == [] and "jackpot" not in service.session.spec.bounds.ceilings
    assert _item(_checked(service)).result == "fail"


def test_a_name_already_there_another_unit_or_outside_between_runs_is_refused(tmp_path):
    """`reward_correct` is in the animal's limits already, so it is never added again; an animal
    whose reward entries are in doses is not given a size in mL (`sizes.ask`, the unit check of
    §8); and nothing is added while a run's trials go on or once the session has ended."""
    from wl_xcon.sizes import ask

    folders, service = _service(tmp_path)

    refused = _step(service, _ask(name="reward_correct", value=0.1, maximum=0.4))

    assert "'reward_correct'" in _refusals(refused)[-1], _refusals(refused)
    assert _added_rows(folders) == []

    doses = type(service.session.spec.bounds)(
        subject="k", ceilings={"reward_correct": Ceiling(1, 3, "doses")}, minima={})
    with pytest.raises(Exceeded, match="doses"):
        ask(tmp_path / "added.jsonl", doses, "jackpot", 0.35, 0.5, unit="mL", by=BY, at=WALL,
            run=None, accept_high=False)
    assert not (tmp_path / "added.jsonl").exists()

    session = service.session
    session.phase = "running"
    session._command(_ask(), 1)
    session.phase = "between_runs"
    assert "between runs" in session.refusals[-1][2], session.refusals[-1]
    assert _added_rows(folders) == []


def test_an_answer_sent_during_a_run_is_refused_on_the_feed_and_saves_nothing(tmp_path):
    """The path, not the piece: an answer that reaches the rig while a run's trials go on is taken
    out of what the run sees (`service._Routed`, as the service's other commands are) and refused
    on the session's feed, and nothing is saved."""
    from test_service import _Script

    folders = _folders(tmp_path)
    _paying_a_jackpot(folders)
    service = _made(folders, link=_Script({4: [_ask(name="bonus")]}))
    _step(service, _open())
    _step(service, _ask())

    frame = _step(service, _start(trials=3))

    assert (frame.phase, frame.stop_kind) == ("between_runs", "completed")
    assert [r.name for r in frame.refusals if "a run is in progress" in r.why] == ["add_size"]
    assert "bonus" not in service.session.welfare.bounds.ceilings
    assert [row["name"] for row in _added_rows(folders)] == ["jackpot"]


def test_the_ask_travels_the_wire_by_its_rule():
    """The page's body becomes an `AddSize` by the wire's rule (`serve.parse_command`,
    `link._command_from`), and the command survives the wire; a value that is no number, a flag
    that is no true or false, and a blank name are refused before anything reaches the rig."""
    from wl_xcon import serve
    from wl_xcon.link import AddSize, _decode_command, _encode_command

    body = {"kind": "add_size", "name": "jackpot", "value": 0.35, "maximum": 0.5,
            "accept_high": False}
    parsed = serve.parse_command(body, ANA)

    assert parsed == AddSize(by=ANA, name="jackpot", value=0.35, maximum=0.5, accept_high=False)
    assert _decode_command(_encode_command(parsed)) == parsed
    for bad in ({"value": "0.35"}, {"maximum": True}, {"accept_high": 1}, {"name": " "}):
        with pytest.raises(serve.BadCommand):
            serve.parse_command({**body, **bad}, ANA)


def test_wlx_run_refuses_a_missing_size_with_its_sentence(tmp_path):
    """`wlx run` has no console to ask on (the plan's Call 7), so a task paying a size the
    animal's limits lack is refused at start with the item's sentence, and nothing is recorded.
    The sentence names the bounded config in use, `--bounds`'s file, where a person adds the size
    (the controller's follow-up to Task 11), never the `subjects/` file it did not read."""
    task = tmp_path / "jackpot_task.py"
    task.write_text(open("tasks/fixation_detection.py").read() + (
        "\nimport dataclasses as _dataclasses\n"
        "from wl_xcon.task import ByChance, Rewards, Size\n"
        "TASK = _dataclasses.replace(TASK, rewards=Rewards(\"animal\", (Size('reward_correct'), "
        "Size('jackpot')), \"reward_correct\", (ByChance('jackpot', 'jackpot', 1),)))\n"))
    from test_cli import _SETUP, _TASK_SETS, _hhmm

    with pytest.raises(SystemExit) as refused:
        main(["run", str(task), *_SETUP, "--allocation", "tasks/allocation.py",
              "--bounds", "tasks/reference_bounds.py", "--root", str(tmp_path / "root"),
              "--session-id", SESSION, "--subject", "testmonk", "--out-of-cage-at", _hhmm(),
              "--delivered-today", "0", "--trials", "3", *_TASK_SETS])

    said = str(refused.value.code)
    assert "'jackpot'" in said and "(tasks/reference_bounds.py)" in said, said
    assert "subjects/" not in said, said
    assert "has no maximum" in said, said
    assert not (tmp_path / "root" / SESSION).exists()


def test_a_kiosk_lane_with_a_missing_size_fails_its_item(tmp_path):
    """A kiosk lane's run (the plan's Call 7) fails the same item, naming the animal's limits
    file, so the lane does not open; the kiosk page's form is a backlog line. Its task checks
    item is not failed a second time for the same cause (F37), and nothing is given."""
    cage, service = _opened(tmp_path)
    _lane_bounds(cage, "ab01", '"jackpot": Ceiling(value=1, maximum=3, unit="doses")')

    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is None

    (row,) = _rows(cage, "lane_refused", "ab01")
    assert f"{ITEM}: " in row["why"], row
    assert "'reward_correct'" in row["why"] and "subjects/ab01/bounds.py" in row["why"], row
    assert "task checks:" not in row["why"], row
    assert cage.pump.delivered == []


# --- a size added, changed where it was added (the PI's ruling R-E, 2026-12-21) ---------------------


def _controls_rows(service, kind: str) -> list[dict]:
    path = service.session.directory / "controls.jsonl"
    return [row for row in map(json.loads, path.read_text().splitlines()) if row["kind"] == kind]


def test_an_added_size_is_changed_on_the_console_a_new_row_the_latest_standing(tmp_path):
    """The PI's ruling R-E: a size a person added is changed on the console, where it was added.
    The pre-flight offers it at the values in force; the change is a new row of
    `sizes_added.jsonl` naming who and when, the earlier row kept; the session's limits, its
    `config.json` and the next run hold the new values; the session's record has a `size` row for
    each, the change saying what it was (the final review's M-7). A process started over the same
    folders reads the latest row (`cli._load_bounds`), and a resume compares equal. A size
    `bounds.py` defines is still never changed so."""
    from wl_xcon.cli import _load_bounds
    from wl_xcon.link import AddedRow

    folders, service = _service(tmp_path)
    _step(service, _ask())
    assert _checked(service).preflight.added == (AddedRow("jackpot", 0.35, 0.5, "mL"),)

    _step(service, _ask(value=0.2, maximum=0.4, by=ANA))

    rows = _added_rows(folders)
    assert [(row["value"], row["maximum"], row["by"]["name"]) for row in rows] == [
        (0.35, 0.5, "jake"), (0.2, 0.4, "ana")]
    assert service.session.spec.bounds.ceilings["jackpot"] == Ceiling(0.2, 0.4, "mL")
    assert _config_bounds(service)["ceilings"]["jackpot"] == {
        "value": 0.2, "maximum": 0.4, "unit": "mL"}
    assert _checked(service).preflight.added == (AddedRow("jackpot", 0.2, 0.4, "mL"),)
    sized = _controls_rows(service, "size")
    assert [(row["change"], row["value"], row["maximum"]) for row in sized] == [
        ("added", 0.35, 0.5), ("changed", 0.2, 0.4)]
    assert (sized[1]["was"], sized[1]["was_maximum"], sized[1]["by"]["name"]) == (0.35, 0.5, "ana")
    assert _load_bounds(folders[0] / "testmonk" / "bounds.py").ceilings["jackpot"] == Ceiling(
        0.2, 0.4, "mL")
    _step(service, _start())
    _run_to_its_end(service)
    assert set(service.session.welfare.pump.delivered) == {0.2}

    refused = _step(service, _ask(name="reward_correct", value=0.1, maximum=0.2))
    assert "'reward_correct'" in _refusals(refused)[-1], _refusals(refused)
    assert len(_added_rows(folders)) == 2

    second = _made(folders)
    resumed = _step(second, ResumeSession(by=BY, session_id=SESSION))
    assert resumed.phase == "between_runs", _refusals(resumed)
    assert second.session.spec.bounds.ceilings["jackpot"] == Ceiling(0.2, 0.4, "mL")


def test_a_process_killed_between_a_changes_row_and_config_json_resumes_with_the_change(
    tmp_path, monkeypatch
):
    """The change's row written, the process killed before `config.json` gains it: the session is
    resumed all the same, with the changed size, and `config.json` repaired -- the change taken
    from its row as one made in this session (`sizes.unrecorded`), never as a change of limits."""
    from wl_xcon import taskd

    folders, service = _service(tmp_path)
    _step(service, _ask())

    def killed(*_args, **_kwargs):
        raise _Killed

    monkeypatch.setattr(taskd, "record_added_sizes", killed)
    with pytest.raises(_Killed):
        _step(service, _ask(value=0.2, maximum=0.4))
    monkeypatch.undo()
    assert _config_bounds(service)["ceilings"]["jackpot"]["value"] == 0.35

    second = _made(folders)
    resumed = _step(second, ResumeSession(by=BY, session_id=SESSION))

    assert resumed.phase == "between_runs", _refusals(resumed)
    assert second.session.spec.bounds.ceilings["jackpot"] == Ceiling(0.2, 0.4, "mL")
    assert _config_bounds(second)["ceilings"]["jackpot"] == {
        "value": 0.2, "maximum": 0.4, "unit": "mL"}, "config.json repaired"


def test_a_change_in_another_unit_or_past_its_maximum_is_refused_nothing_written(tmp_path):
    """A change keeps the unit the size was added in, and its starting value under its maximum;
    each refused, nothing written and the limits unchanged (`sizes.ask`, `Bounds.amend`)."""
    from wl_xcon.bounds import Bounds
    from wl_xcon.sizes import ask

    path = tmp_path / "sizes_added.jsonl"
    bounds = Bounds(subject="k", ceilings={}, minima={})
    ask(path, bounds, "jackpot", 0.3, 0.5, unit="mL", by=BY, at=WALL, run=0, accept_high=False)
    with pytest.raises(Exceeded, match="unit stays"):
        ask(path, bounds, "jackpot", 1, 3, unit="doses", by=BY, at=WALL, run=0,
            accept_high=False, ml_per_dose=0.05)
    with pytest.raises(Exceeded, match="past its maximum"):
        ask(path, bounds, "jackpot", 0.6, 0.5, unit="mL", by=BY, at=WALL, run=0,
            accept_high=False)
    assert len(path.read_text().splitlines()) == 1
    assert bounds.ceilings["jackpot"] == Ceiling(0.3, 0.5, "mL")
    with pytest.raises(Exceeded, match="added before it is changed"):
        bounds.amend("bonus", 0.1, 0.2, "mL", BY, WALL)
    with pytest.raises(Exceeded, match="unit stays"):
        bounds.amend("jackpot", 1, 2, "doses", BY, WALL)
    with pytest.raises(Exceeded, match="past the maximum"):
        bounds.amend("jackpot", 0.4, 0.3, "mL", BY, WALL)
    assert bounds.ceilings["jackpot"] == Ceiling(0.3, 0.5, "mL")


def test_the_added_sizes_travel_the_wire():
    """`Preflight.added` survives the wire (schema 31), and a malformed row is a malformed frame."""
    from wl_xcon.link import AddedRow, Preflight, PreflightItem, _added_rows_in, decode, encode
    from _frames import frame

    sent = frame(preflight=Preflight("t.py", (PreflightItem("out of cage", "pass", "ok"),),
                                     added=(AddedRow("jackpot", 0.2, 0.4, "mL"),)))
    assert decode(encode(sent)).preflight.added == (AddedRow("jackpot", 0.2, 0.4, "mL"),)
    for bad in ([{"name": "jackpot"}], {"name": "jackpot"}):
        with pytest.raises(TypeError):
            _added_rows_in(bad)


def test_a_kiosk_lane_with_an_added_size_in_doses_past_10_ml_unaccepted_does_not_open(tmp_path):
    """The final review's M-9: a size in doses whose maximum, at the kiosk's calibration, is above
    10 mL per reward, its warning never accepted, keeps the lane closed, naming it; its row's
    reader cannot judge a dose's volume, so the lane does. Accepted, the lane opens."""
    import _cage
    from wl_xcon.sizes import ADDED

    cage, service = _opened(tmp_path)
    _lane_bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=3, unit="doses")')
    doses = math.ceil(10.0 / _cage.ML_PER_DOSE) + 1
    row = {"name": "bonus", "value": 1.0, "maximum": float(doses), "unit": "doses",
           "by": {"kind": "box", "name": "ana"}, "at": WALL - 3600, "run": None,
           "warned_high": False}
    added = cage.subjects / "ab01" / ADDED
    added.write_text(json.dumps(row) + "\n")

    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is None
    (refused,) = _rows(cage, "lane_refused", "ab01")
    assert "'bonus'" in refused["why"] and "no warning was accepted" in refused["why"], refused

    added.write_text(json.dumps({**row, "warned_high": True}) + "\n")
    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is not None


def test_a_resumed_session_offers_the_last_runs_sizes_by_hand(tmp_path):
    """The final review's M-6 (closes XC-803): after a restart, between runs, the hand reward
    offers the sizes the last run used -- its task loaded again from its start row's path, its
    content the one recorded -- so a press naming `jackpot` is given, as it was before the
    restart; a task file changed since gives none, as before, and the button's size still is."""
    folders, service = _service(tmp_path)
    _step(service, _ask())
    _step(service, _start())
    _run_to_its_end(service)
    assert set(service.session.sizes_used) == {"reward_correct", "jackpot"}

    second = _made(folders)
    _step(second, ResumeSession(by=BY, session_id=SESSION))
    assert set(second.session.sizes_used) == {"reward_correct", "jackpot"}
    assert [name for name, _, _ in second.session.hand_sizes()] == ["jackpot"]

    _, tasks, _ = folders
    (tasks / TASK).write_text((tasks / TASK).read_text() + (
        "\nTASK = _dataclasses.replace(TASK, rewards=Rewards('animal', (Size('reward_correct'),), "
        "'reward_correct'))\n"))
    third = _made(folders)
    _step(third, ResumeSession(by=BY, session_id=SESSION))
    assert dict(third.session.sizes_used) == {}
