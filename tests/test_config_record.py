"""**The run record: the declared name, its paradigms, its config, what changed and every version**
(the paradigms design §3.5 and §5.9; its plan's Task 8 and Review Focus 2, 3 and 5).

A run's start row names the task by **its declared name** (its file's stem when it declares none),
with the path it was given beside it as `task_file`, whose presence marks the new form (§3.5); its
code, its home and also-in paradigms as the version that ran declared them, the config it started
from with that config's settings, and **each of the task's settings whose starting value differs
from the config's** (the config's own value, else the task's start), compared in the record's form;
and `versions` gains the config's, each paradigm's and each part's. The end row gains the same
comparison at the run's end values. A run with no config writes exactly the spec's nulls. A value
changed and changed back is in the change log only, as every live change always was.

`trial_starts.jsonl`'s `task`, the session's levels and `/health`'s task reading name the declared
task too; the previous-session lookup finds a new row by the declared name and an old one by its
file name, as before; and a run that goes on from a stopped one says the config that run recorded,
for the page to preselect.

Two services: `test_service`'s, its `--tasks` holding `fixation_detection.py`, here declaring the
name `fixation` with the fixture library's paradigms and parts beside it; and `test_start_block`'s,
its `search.py` a plan of two stages, here declaring the name `search`."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
from pathlib import Path

import pytest

import _sync
import test_start_block as staged
from test_config_start import STANDARD, _config_text, _declared, _write
from test_rig_names import FIXTURE, _declaring
from test_taskd import ONE_STATE_TASK, _session, _spec
from test_service import BY, TASK, VALUES, _open, _runs, _Script, _service, _start, _step
from wl_xcon import health, resume
from wl_xcon.cli import _load_task_parts
from wl_xcon.declarations import content_hash
from wl_xcon.library import (
    Config, config_version, load_paradigm, paradigm_version, part_version,
)
from wl_xcon.link import CheckRun, FrameError, Preflight, ResumeSession, SetParameter, decode, encode
from wl_xcon.task import Param, Polar
from wl_xcon.taskd import config_changed

#: The record's key for a run's task file (§3.5): every new start row writes it.
NEW_FORM = ("task_file", "task_code", "paradigm_home", "paradigm_also_in", "config",
            "config_settings", "config_changed")


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _xcon(service, session_id: str = "2027-01-14_01") -> Path:
    return service.root / session_id / "xcon"


def _their_runs(xcon: Path):
    """**The record read by wl-preproc's own reader** (`read_rig_runs`, at the suite's link, main
    b7c0238; the whole-build review's Minor 2: test the path, not the piece), for the reference
    animal every service here records."""
    try:
        from wl_xsavefile.events.rigruns import read_rig_runs
    except ImportError as exc:  # pragma: no cover - exercised by the CI job
        if os.environ.get("WLX_REQUIRE_PREPROC") == "1":
            raise AssertionError(
                f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc})") from exc
        pytest.skip("wl-preproc checkout not beside this repo")
    return read_rig_runs(xcon.parent, "testmonk")


def _library(service) -> Path:
    """The fixture library's paradigms and parts, beside the service's `--tasks`: its library."""
    root = service.tasks.parent
    for folder in ("paradigms", "parts"):
        shutil.copytree(FIXTURE / folder, root / folder)
    return root


def _imports_parts(service) -> None:
    """The service's task importing the fixture library's `twin`, which imports `dot`."""
    path = service.tasks / TASK
    path.write_text(path.read_text() + "\nfrom parts import twin  # noqa: E402,F401\n")


def _homed(tmp_path, *, link=None, **declared):
    """`test_service`'s service, its task declaring the name `fixation`, home `alpha` and also in
    `beta` (or `declared`), importing the part `twin`, its `standard` config written, open."""
    service = _service(tmp_path, link=link)
    _library(service)
    _declared(service, **(declared or {"name": "fixation", "home": "alpha",
                                       "also_in": ("beta",), "code": 101}))
    _imports_parts(service)
    _write(service, "standard")
    _step(service, _open())
    return service


def _start_end(service, run: int = 0) -> tuple[dict, dict]:
    rows = [row for row in _runs(service.root) if row["run"] == run]
    assert [row["event"] for row in rows] == ["start", "end"], rows
    return rows[0], rows[1]


# --- a config's run: the path, from the page's command to the file -----------------------------

def test_a_configs_run_records_what_changed_at_start_and_end(tmp_path):
    """The design's §5.14: a `StartRun` naming `standard`, one of its values edited before the
    start (`fix_hold`, 0.4 against the config's 0.5) and one setting changed live during the run
    (`target_x`, 10 to 12, the task's own start): the start row names the config, its settings as
    read and the edit; the end row both; every version is the file's; and the live change is a
    `parameter_changes.jsonl` row of the shape it always had, joined to the run by `run`."""
    service = _homed(tmp_path, link=_Script({3: [SetParameter(name="target_x", value=12.0,
                                                               by=BY)]}))
    values = {**VALUES, **STANDARD, "fix_hold": 0.4}

    _step(service, _start(config="standard", values=values, trials=3))

    start, end = _start_end(service)
    loaded = _load_task_parts(service.tasks / TASK)
    root = service.tasks.parent
    standard = Config(name="standard", task="fixation", title="Standard", purpose="p",
                      settings=STANDARD)
    assert (start["task"], start["task_file"], start["task_code"]) == (
        "fixation", str(service.tasks / TASK), 101)
    assert (start["paradigm_home"], start["paradigm_also_in"]) == ("alpha", ["beta"])
    assert (start["config"], start["config_settings"]) == ("standard", STANDARD)
    assert start["config_changed"] == [{"name": "fix_hold", "config": 0.5, "run": 0.4}]
    assert start["versions"] == {
        "task": content_hash(loaded.task),
        "allocation": start["allocation"],
        "config": config_version(standard),
        "paradigms": {name: paradigm_version(load_paradigm(root / "paradigms" / f"{name}.py"))
                      for name in ("alpha", "beta")},
        "parts": {name: part_version(root / "parts" / f"{name}.py") for name in ("dot", "twin")},
    }
    assert set(loaded.parts) == {"dot", "twin"}
    assert end["config_changed"] == [{"name": "fix_hold", "config": 0.5, "run": 0.4},
                                     {"name": "target_x", "config": 10.0, "run": 12.0}]
    (changed,) = [row for row in _jsonl(_xcon(service) / "parameter_changes.jsonl")
                  if row["name"] == "target_x"]
    assert (changed["kind"], changed["was"], changed["now"], changed["run"]) == (
        "set", 10.0, 12.0, 0)
    assert not [key for key in changed if "config" in key or "paradigm" in key], changed
    # **As wl-preproc reads it** (Minor 2): every config field the run wrote, with no problem.
    read = _their_runs(_xcon(service))
    assert read.problems == ()
    (run,) = read.runs
    assert (run.new_form, run.task, Path(run.task_file).name, run.task_code) == (
        True, "fixation", TASK, 101)
    assert (run.paradigm_home, run.paradigm_also_in) == ("alpha", ("beta",))
    assert (run.config, run.config_settings, run.config_version) == (
        "standard", STANDARD, config_version(standard))
    assert run.config_changed_at_start == start["config_changed"]
    assert run.config_changed_at_end == end["config_changed"]
    assert (run.paradigm_versions, run.part_versions) == (
        start["versions"]["paradigms"], start["versions"]["parts"])


def test_a_run_with_no_config_writes_nulls_exactly(tmp_path):
    """§5.9: a run started on the task's own starting values writes `config`, `config_settings`
    and `config_changed` null, and `versions.config` null; its end row `config_changed` null --
    "started from no config", never "unknown". A task declaring no paradigm and importing no part
    writes no home, `[]` for also-in, and `{}` for both versions."""
    service = _service(tmp_path)
    _declared(service)
    _step(service, _open())

    _step(service, _start(trials=1))

    start, end = _start_end(service)
    assert {key: start[key] for key in NEW_FORM[1:]} == {
        "task_code": 0, "paradigm_home": None, "paradigm_also_in": [], "config": None,
        "config_settings": None, "config_changed": None}
    assert {key: start["versions"][key] for key in ("config", "paradigms", "parts")} == {
        "config": None, "paradigms": {}, "parts": {}}
    assert "config_changed" in end and end["config_changed"] is None


# --- the declared name -------------------------------------------------------------------------

def test_task_is_the_declared_name_and_task_file_the_path(tmp_path):
    """§5.9: the start row's `task` is the declared name, and `task_file` the path given, as
    `task` held until now; `wlx run`'s session (`Session.run` with no `RunSpec`) writes the same."""
    service = _service(tmp_path)
    _declared(service, name="fixation")
    _step(service, _open())

    _step(service, _start(trials=1))

    start, _ = _start_end(service)
    assert (start["task"], start["task_file"]) == ("fixation", str(service.tasks / TASK))
    assert all(key in start for key in NEW_FORM)
    lone = tmp_path / "lone" / "one_state.py"
    lone.parent.mkdir()
    lone.write_text(_declaring(ONE_STATE_TASK, name="only"))
    session = _session(_spec(tmp_path / "lone", trials=1, task=str(lone), values={}))
    session.run()
    (alone, _) = _jsonl(tmp_path / "lone" / "2027-01-14_01" / "xcon" / "runs.jsonl")
    assert (alone["task"], alone["task_file"]) == ("only", str(lone))


def test_an_undeclared_task_is_recorded_by_its_stem(tmp_path):
    """A task declaring no name (§5.9) is recorded by its file's stem, its path beside it, and its
    code as 0, the code it strobes."""
    service = _service(tmp_path)
    _step(service, _open())

    _step(service, _start(trials=1))

    start, _ = _start_end(service)
    assert (start["task"], start["task_file"], start["task_code"]) == (
        "fixation_detection", str(service.tasks / TASK), 0)


def test_paradigm_home_is_the_home_at_run_time(tmp_path):
    """§5.9: a run's `paradigm_home` is the home the version that ran declared: a later run of a
    task whose home moved names the new one, and the earlier row keeps the old. A paradigm the rig
    cannot read is named with a null version."""
    service = _homed(tmp_path)
    path = service.tasks / TASK
    _step(service, _start(trials=1))
    path.write_text(path.read_text().replace('home="alpha"', 'home="beta"')
                    .replace("also_in=('beta',)", "also_in=('gamma',)"))

    _step(service, _start(trials=1))

    first, _ = _start_end(service, 0)
    second, _ = _start_end(service, 1)
    beta = paradigm_version(load_paradigm(service.tasks.parent / "paradigms" / "beta.py"))
    assert (first["paradigm_home"], first["paradigm_also_in"]) == ("alpha", ["beta"])
    assert (second["paradigm_home"], second["paradigm_also_in"]) == ("beta", ["gamma"])
    assert set(first["versions"]["paradigms"]) == {"alpha", "beta"}
    assert second["versions"]["paradigms"] == {"beta": beta, "gamma": None}
    assert first["versions"]["task"] != second["versions"]["task"], "a home is hashed"


# --- what changed: Review Focus 5 --------------------------------------------------------------

def test_a_value_changed_and_changed_back_is_only_in_the_change_log(tmp_path):
    """Review Focus 5: a trainer who edits a value away from the config and back (`target_x`, 10
    to 12 to 10, the task's start) or to the value the config holds (`fix_luminance`, started at
    35, set live to the config's 30): neither is in the end row's `config_changed`; the start row
    has the one that differed then; every move is in `parameter_changes.jsonl`, as today."""
    service = _homed(tmp_path, link=_Script({
        3: [SetParameter(name="target_x", value=12.0, by=BY)],
        4: [SetParameter(name="target_x", value=10.0, by=BY),
            SetParameter(name="fix_luminance", value=30.0, by=BY)],
    }))

    _step(service, _start(config="standard", trials=5,
                          values={**VALUES, **STANDARD, "fix_luminance": 35.0}))

    start, end = _start_end(service)
    assert start["config_changed"] == [{"name": "fix_luminance", "config": 30.0, "run": 35.0}]
    assert end["config_changed"] == []
    moves = [(row["name"], row["was"], row["now"])
             for row in _jsonl(_xcon(service) / "parameter_changes.jsonl")]
    assert moves == [("target_x", 10.0, 12.0), ("target_x", 12.0, 10.0),
                     ("fix_luminance", 35.0, 30.0)]


def test_config_changed_compares_in_the_records_form():
    """§5.9: values are compared as the record writes them (`canonical(..., every_field=True)`):
    a config's `1` and a run's `1.0` are one value, as are two polar places written alike; a
    setting nobody gave and the task starts nowhere is no change; sorted by name."""
    params = [
        Param("width", unit="deg", low=0.0),
        Param("place", unit="deg", choices=(Polar(8, 0), Polar(8.0, -90.0)), start=Polar(8, 0)),
        Param("hold", unit="s", low=0.0, start=0.3),
    ]

    assert config_changed(params, {"hold": 1}, {"hold": 1.0, "place": Polar(8.0, 0.0)}) == []
    assert config_changed(params, {"hold": 1}, {"hold": 1.5, "place": Polar(8.0, -90.0),
                                                "width": 2.0}) == [
        {"name": "hold", "config": 1, "run": 1.5},
        {"name": "place", "config": Polar(8, 0), "run": Polar(8.0, -90.0)},
        {"name": "width", "config": None, "run": 2.0},
    ]
    assert config_changed(params, {}, {"place": Polar(8, 0)}) == [
        {"name": "hold", "config": 0.3, "run": None}]


# --- Review Focus 2: a renamed task file -------------------------------------------------------

def _searched(tmp_path, name: str = "search") -> tuple:
    """`test_start_block`'s folders, its `search.py` declaring the name `name` (`search`, its
    stem, unless given), and a `standard` config of it in `tasks/<name>/`."""
    folders = staged._folders(tmp_path, [staged.ALONE, staged.CROWD])
    tasks = folders[1]
    text = (tasks / "search.py").read_text()
    # In its literal `Task(...)` call too, which the parser reads (a resumed session's old rows,
    # `resume._counted_as`), as in the replace after it, which the load is.
    assert text.count('name="visual_search"') == 1
    (tasks / "search.py").write_text(text.replace('name="visual_search"', f"name={name!r}")
                                     + f"\nTASK = _dataclasses.replace(TASK, name={name!r})\n")
    (tasks / name).mkdir()
    (tasks / name / "standard.py").write_text(_config_text(
        "standard", task=name, settings={"fix_hold": staged.VALUES["fix_hold"]}))
    return folders


def _check(service, task: str = "search.py") -> Preflight:
    return staged._step(service, CheckRun(by=staged.JAKE, task=task, values=dict(staged.VALUES),
                                          plan="train")).preflight


def test_a_renamed_task_file_keeps_its_configs_its_previous_session_and_its_levels(tmp_path):
    """Review Focus 2: `search.py` renamed `renamed.py`, its declared name unchanged. Its config
    folder is still found, by the name; yesterday's session's run of it is found by the name, where
    the file name alone finds nothing; today's run after the rename is the task's second run in the
    session, the session's one task; and the record names the new path as `task_file`."""
    folders = _searched(tmp_path)
    tasks, root = folders[1], folders[2]
    yesterday = staged._service(folders)
    yesterday.sync_box = _sync.box(root, lambda: _sync.on_the_day() - 86_400)
    staged._step(yesterday, staged._open())
    assert yesterday.session.spec.session_id == "2027-01-13_01"
    staged._plays(yesterday, ["right"])
    staged._step(yesterday, staged._start(config="standard"))
    staged._step(yesterday, staged.EndSession(by=staged.JAKE, session_id=None, returned="now",
                                              confirm=False))
    today = staged._service(folders)
    staged._step(today, staged._open())
    staged._plays(today, ["right"])
    staged._step(today, staged._start())
    (tasks / "search.py").rename(tasks / "renamed.py")

    checked = _check(today, "renamed.py")
    staged._plays(today, ["right"])
    staged._step(today, staged._start(task="renamed.py", config="standard"))

    assert [row.name for row in checked.configs] == ["standard"] and not checked.configs_unread
    assert checked.previous is not None and "2027-01-13_01" in checked.previous
    found = resume.previous(root, "testmonk", "2027-01-14_01", "renamed.py", "train",
                            name="search")
    assert found is not None and found.session_id == "2027-01-13_01"
    assert resume.previous(root, "testmonk", "2027-01-14_01", "renamed.py", "train") is None
    starts = [row for row in _jsonl(staged._xcon(folders) / "runs.jsonl")
              if row["event"] == "start"]
    assert [(row["task"], Path(row["task_file"]).name, row["run_in_task"],
             row["task_in_session"], row["config"]) for row in starts] == [
        ("search", "search.py", 1, 1, None), ("search", "renamed.py", 2, 1, "standard")]
    assert {line["task"] for line in _jsonl(staged._xcon(folders) / "trial_starts.jsonl")} == {
        "search"}


# --- Review Focus 3: a session resumed across the upgrade -------------------------------------

def _old_form(xcon: Path, run: int) -> None:
    """Run `run`'s rows as a build before the paradigms build wrote them: its start row's `task`
    the path given and none of the new fields, its trial starts' `task` the path too."""
    rows = _jsonl(xcon / "runs.jsonl")
    for row in rows:
        if row["run"] == run and row["event"] == "start":
            row["task"] = row.pop("task_file")
            for key in NEW_FORM[1:]:
                row.pop(key)
            row["versions"] = {key: row["versions"][key] for key in ("task", "allocation")}
        if row["run"] == run and row["event"] == "end":
            row.pop("config_changed")
    (xcon / "runs.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    path = next(row["task"] for row in rows if row["run"] == run and row["event"] == "start")
    starts = _jsonl(xcon / "trial_starts.jsonl")
    for line in starts:
        if line["run"] == run:
            line["task"] = path
    (xcon / "trial_starts.jsonl").write_text("".join(json.dumps(line) + "\n" for line in starts))


def _stranded(tmp_path, old: int, name: str = "search") -> tuple:
    """A session of two runs of `search.py` (declaring `name`), each from `standard`, the second
    stopped with its process by Ctrl-C; the rows of run `old` rewritten as before the upgrade;
    then resumed by a second service over the same root."""
    folders = _searched(tmp_path, name)
    first = staged._service(folders)
    staged._step(first, staged._open())
    staged._plays(first, ["right"])
    staged._step(first, staged._start(config="standard"))
    staged._plays(first, ["right", "right"], dies_at=2)
    with pytest.raises(KeyboardInterrupt):
        staged._step(first, staged._start(config="standard"))
    _old_form(staged._xcon(folders), old)
    second = staged._service(folders)
    assert [found.session_id for found in staged._step(second).stranded] == ["2027-01-14_01"]
    assert staged._step(second, ResumeSession(by=staged.JAKE, session_id="2027-01-14_01")
                        ).phase == "between_runs"
    return folders, second


@pytest.mark.parametrize("old", [0, 1], ids=["the earlier run old", "the stopped run old"])
def test_a_session_resumed_across_the_upgrade_reads_old_and_new_rows(tmp_path, old):
    """Review Focus 3: a stranded session whose `runs.jsonl` holds an old start row (a path in
    `task`, no `task_file`) and a new one. Its levels rebuild into one task, so its next run is the
    task's third; `resume._last` finds the old row by its file name and the new one by the
    declared name, and neither by the other; and a run going on from the stopped run preselects
    its config when that row recorded one, none from an old row."""
    folders, second = _stranded(tmp_path, old)
    xcon = staged._xcon(folders)
    rows = _jsonl(xcon / "runs.jsonl")
    lines, controls = _jsonl(xcon / "trials.jsonl"), _jsonl(xcon / "controls.jsonl")

    def last(task: str, name: str | None):
        found = resume._last("s", rows, lines, [], controls, task, "train", name=name)
        return None if found is None else found.run

    checked = _check(second)
    staged._plays(second, ["right"])
    staged._step(second, staged._start(start_block="Alone"))

    new = 1 - old
    assert second.session._levels.task_runs == {"search": 3}
    assert second.session._levels.order == {"search": 1}
    assert last("search.py", "search") == 1
    assert last("renamed.py", "search") == new, "the new row by its declared name"
    assert last("search.py", "other") == old, "the old row by its file name"
    assert last("search.py", None) == 1, "a task declaring none: each row by its file's name"
    assert last("renamed.py", None) is None
    assert checked.continues is not None
    assert checked.continues_config == (None if old == 1 else "standard")
    start = [row for row in _jsonl(xcon / "runs.jsonl") if row["event"] == "start"][-1]
    assert (start["run"], start["task"], start["run_in_task"], start["task_in_session"]) == (
        2, "search", 3, 1)
    # **The mixed file as wl-preproc reads it** (Minor 2): the old run in the old form, with none
    # of the new fields; each new one in the new form, its config as its row recorded it.
    read = _their_runs(xcon)
    assert read.problems == ()
    written = {row["run"]: row for row in _jsonl(xcon / "runs.jsonl") if row["event"] == "start"}
    forms = {run.index: (run.new_form, run.config, run.config_changed_at_start)
             for run in read.runs}
    assert forms[old] == (False, None, None)
    assert forms[new] == (True, "standard", written[new]["config_changed"])
    assert written[new]["config_changed"], "the run's own values differ from the config's"
    assert forms[2] == (True, None, None)


@pytest.mark.parametrize("old", [0, 1], ids=["the earlier run old", "the stopped run old"])
def test_old_rows_count_as_the_name_their_file_declares_now(tmp_path, old):
    """**The whole-build review's Minor 4**: a task whose declared name (`seek`) is not its file's
    stem (`search`). An old row names its file, a new one the declared name; the levels rebuild
    each old row as the task its file loads as now, so the session holds one task and its next
    run is that task's third."""
    folders, second = _stranded(tmp_path, old, name="seek")
    staged._plays(second, ["right"])
    staged._step(second, staged._start(start_block="Alone"))

    assert second.session._levels.task_runs == {"seek": 3}
    assert second.session._levels.order == {"seek": 1}
    start = [row for row in _jsonl(staged._xcon(folders) / "runs.jsonl")
             if row["event"] == "start"][-1]
    assert (start["run"], start["task"], start["run_in_task"], start["task_in_session"]) == (
        2, "seek", 3, 1)


def test_a_continued_run_names_the_config_it_goes_on_from(tmp_path):
    """§5.8's call: the pre-flight of a run that would go on from a stopped one names the config
    that run recorded (`Preflight.continues_config`), for the page to preselect, and it crosses the
    wire; a run that goes on from nothing names none, nor does one picking its own block; and a
    frame whose `continues_config` is not a word is malformed."""
    folders, second = _stranded(tmp_path, old=0)

    gone_on = staged._step(second, CheckRun(by=staged.JAKE, task="search.py",
                                            values=dict(staged.VALUES), plan="train"))
    picked = _check_at(second, "Crowd")
    fresh = staged._service(_searched(tmp_path / "fresh"))
    staged._step(fresh, staged._open())

    assert gone_on.preflight.continues_config == "standard"
    assert decode(encode(gone_on)).preflight.continues_config == "standard"
    assert picked.continues_config is None
    assert _check(fresh).continues_config is None
    broken = dataclasses.replace(gone_on, preflight=dataclasses.replace(
        gone_on.preflight, continues_config=5))
    with pytest.raises(FrameError):
        decode(encode(broken))


def _check_at(service, block: str) -> Preflight:
    return staged._step(service, CheckRun(by=staged.JAKE, task="search.py",
                                          values=dict(staged.VALUES), plan="train",
                                          start_block=block)).preflight


# --- the levels, the trial lines and /health ---------------------------------------------------

def test_levels_trial_lines_and_health_name_the_declared_task(tmp_path):
    """§5.9: each `trial_starts.jsonl` line's `task` is the declared name; the session's levels key
    on it (the strip's task level, `Performance.task_name`); and `/health`'s task reading shows it,
    read from the frame's offered titles by the run's file -- its stem for a task declaring none --
    while the frame's `task` stays the file the page matches its pre-flight by."""
    service = _service(tmp_path)
    _declared(service, name="fixation")
    _step(service, _open())

    _step(service, _start(trials=2))

    assert [line["task"] for line in _jsonl(_xcon(service) / "trial_starts.jsonl")] == [
        "fixation", "fixation"]
    running = [frame for frame in service.link.published
               if getattr(frame, "phase", None) == "running"]
    assert running and {frame.performance.task_name for frame in running} == {"fixation"}
    frame = service.link.published[-1]
    assert Path(frame.task).name == TASK

    def reading(shown) -> str:
        rows = health.readings(shown, frame_age_s=1.0, stale_after_s=30.0, rejected=None,
                               endpoint="tcp://127.0.0.1:5571")
        return next(row["value"] for row in rows if row["key"] == "task")

    assert reading(frame) == "fixation"
    assert reading(dataclasses.replace(frame, offered_titles=((TASK, "", ""),))) == (
        "fixation_detection")
    assert reading(dataclasses.replace(frame, offered_titles=())) == "fixation_detection"
