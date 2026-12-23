"""**A config picked at a run's start: offered, picked, attached** (the paradigms design §5.8; its
plan's Task 7, Ruling 3, Ruling 5 and Review Focus 1; the controller's ruling of Task 3 on values
outside the task's range).

The pre-flight offers the task's configs (`Preflight.configs`, each a `ConfigRow`) from
`<library>/tasks/<the loaded task's declared name>/`, and says each it left out in a line
(`Preflight.configs_unread`), never as an item. A start naming a config (`StartRun.config`) is
judged by **the one rule** the offer is (`library.offered_configs`): refused with one sentence,
before the welfare-listed `Service._start` is called, exactly when the config would have been left
out; otherwise `_start` runs unchanged and, when it kept the run to start, the run's `RunSpec`
carries the config (`taskd.RunConfig`). Its values are never merged in: the run starts with the
values the start sent, which `_start`'s pre-flight judged. And each frame names the offered task
files' declared names and titles (`offered_titles`), read with the parser.

`service` is `test_service`'s, its `--tasks` holding `fixation_detection.py`, here declaring the
name `fixation`, so its configs are in `tasks/fixation/` (the library root is `--tasks`' parent)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from test_rig_names import _declaring, _undeclaring
from test_service import (
    BY, EIGHT_HOURS, TASK, VALUES, _open, _refused, _runs, _service, _start, _step,
)
from wl_xcon import preflight
from wl_xcon import service as service_module
from wl_xcon.library import Config, config_for_start, config_version, offered_configs
from wl_xcon.link import CheckRun, ConfigRow, ConfigSetting, Idle, StartRun, decode, encode
from wl_xcon.task import After, On, Outcome, P, Param, State, Task, Trial
from wl_xcon.taskd import RunConfig

STANDARD = {"fix_luminance": 30.0, "fix_hold": 0.5}


def _config_text(name: str, *, task: str = "fixation", settings: dict | None = None,
                 title: str = "Standard", body: str = "") -> str:
    settings = STANDARD if settings is None else settings
    return (
        f'"""A config of the test\'s fixation task."""\n\n'
        f"from wl_xcon.library import Config\n\n{body}"
        f"CONFIG = Config(\n"
        f"    name={name!r},\n"
        f"    task={task!r},\n"
        f"    title={title!r},\n"
        f'    purpose="A dimmer fixation point, held longer.",\n'
        f"    settings={settings!r},\n"
        f")\n"
    )


def _write(service, name: str, text: str | None = None, *, folder: str = "fixation") -> Path:
    path = service.tasks / folder / f"{name}.py"
    path.parent.mkdir(exist_ok=True)
    path.write_text(_config_text(name) if text is None else text)
    return path


def _declared(service, **keywords) -> None:
    """The service's task file, declaring `keywords` (by default the name `fixation`)."""
    path = service.tasks / TASK
    path.write_text(_declaring(path.read_text(), **(keywords or {"name": "fixation"})))


def _opened(tmp_path, *, bounds=EIGHT_HOURS, **declared):
    service = _service(tmp_path, bounds=bounds)
    _declared(service, **declared)
    _step(service, _open())
    return service


def _forbid_start(service, monkeypatch) -> None:
    def never(command):
        raise AssertionError(f"Service._start was called for {command!r}")

    monkeypatch.setattr(service, "_start", never)


def _refused_before_start(service, monkeypatch, config: str) -> str:
    """The sentence a start naming `config` is refused with, `Service._start` never called and
    nothing kept to start."""
    _forbid_start(service, monkeypatch)
    service._routed(_start(config=config))
    assert service._starting is None
    frame = _step(service)
    assert frame.run_index is None and _runs(service.root) == []
    return _refused(frame)[-1]


def _checked(service):
    return _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES))).preflight


# --- the offered tasks' titles (Ruling 3) -----------------------------------------------------

def test_offered_titles_round_trip_and_name_each_file(tmp_path):
    """Each frame, idle or a session's, names each offered task file's declared name and title,
    read with the parser once per housekeeping pass, `""` where the file declares none -- and it
    crosses the wire as sent. `offered_tasks` stays the files, which a start still sends."""
    service = _service(tmp_path)
    _declared(service, name="fixation", title="Fixation, then a target")
    plain = (service.tasks / TASK).read_text().replace('name="fixation"', 'name="Not A Name"')
    (service.tasks / "plain.py").write_text(plain.replace(
        '    title="Fixation, then a target",\n', ""))
    (service.tasks / "undeclared.py").write_text('"""Declares nothing."""\n')
    (service.tasks / "broken.py").write_text("def (\n")
    expected = (
        ("broken.py", "", ""),
        (TASK, "fixation", "Fixation, then a target"),
        ("plain.py", "", ""),
        ("undeclared.py", "", ""),
    )

    idle = _step(service)
    opened = _step(service, _open())

    assert isinstance(idle, Idle) and idle.offered_titles == expected
    assert opened.offered_titles == expected
    assert opened.offered_tasks == tuple(file for file, _, _ in expected)
    for frame in (idle, opened):
        assert decode(encode(frame)) == frame
    (service.tasks / "undeclared.py").write_text(_declaring(plain, name="later", title="Later"))
    assert ("undeclared.py", "later", "Later") in _step(service).offered_titles, "read each pass"


# --- the offer ---------------------------------------------------------------------------------

def test_preflight_offers_the_tasks_configs_and_names_one_that_did_not_load(tmp_path):
    """A pre-flight of a task declaring a name offers each config in its folder that loads, as a
    `ConfigRow` (name, title, purpose, version and settings), sorted; one that does not load is
    left out and said in one line naming its file, never as an item, so nothing fails for it. The
    rows and the lines cross the wire as sent."""
    service = _opened(tmp_path)
    _write(service, "standard")
    _write(service, "bright",
           _config_text("bright", title="Bright", settings={"fix_luminance": 60}))
    _write(service, "broken", "raise RuntimeError('half written')\n")

    checked = _checked(service)

    standard = Config(name="standard", task="fixation", title="Standard",
                      purpose="A dimmer fixation point, held longer.", settings=STANDARD)
    assert [row.name for row in checked.configs] == ["bright", "standard"]
    assert checked.configs[1] == ConfigRow(
        name="standard", title="Standard", purpose="A dimmer fixation point, held longer.",
        version=config_version(standard), settings=STANDARD,
        # What the page shows each setting by, from the loaded task (the paradigms build's Task 9).
        params=(ConfigSetting("fix_luminance", "", "cd/m2", 0.0, 80.0, 1.0),
                ConfigSetting("fix_hold", "", "s", 0.0, 10.0, 0.05)))
    assert checked.configs[0].settings == {"fix_luminance": 60}
    assert checked.configs_unread == (
        "tasks/fixation/broken.py: it did not load: RuntimeError: half written",)
    assert all("broken" not in item.said for item in checked.items)
    frame = _step(service)
    assert decode(encode(frame)).preflight == frame.preflight == checked


def test_each_offered_setting_carries_what_the_page_shows_it_by_from_the_loaded_task():
    """The paradigms build's Task 9 (the coordinator's ruling): each setting a config sets that the
    task declares carries the task's label, unit, limits, step (`task.step_of`: its own, else 1 for
    a whole one, else its unit's), whole and percent, in the config's order; an open or infinite
    side is none; a setting the task does not declare carries nothing."""
    from types import SimpleNamespace

    from wl_xcon.service import _shown_by
    from wl_xcon.task import Param

    task = SimpleNamespace(params=(
        Param("fix_hold", "s", 0.1, 3.0, label="Target hold", step=0.05),
        Param("set_size", "objects", 1, None, label="Set size", whole=True),
        Param("share", "fraction", 0.0, 1.0, label="Share", percent=True),
        Param("far", "deg", 0.0, float("inf")),
    ))

    shown = _shown_by(task, {"share": 0.2, "set_size": 8, "gone": 1, "fix_hold": 0.5, "far": 3})

    assert shown == (
        ConfigSetting("share", "Share", "fraction", 0.0, 1.0, 0.05, percent=True),
        ConfigSetting("set_size", "Set size", "objects", 1.0, None, 1.0, whole=True),
        ConfigSetting("fix_hold", "Target hold", "s", 0.1, 3.0, 0.05),
        ConfigSetting("far", "", "deg", 0.0, None, 0.1),
    )


def test_a_task_declaring_no_name_offers_no_configs(tmp_path, monkeypatch):
    """A task declaring no name has no configs (§5.8), even with a folder named for its file's
    stem: none offered, none said, and a start naming one is refused, saying so, before `_start`."""
    service = _service(tmp_path)
    path = service.tasks / TASK
    path.write_text(_undeclaring(path.read_text(), "name"))
    _step(service, _open())
    _write(service, "standard", folder="fixation_detection")

    checked = _checked(service)

    assert checked.configs == () and checked.configs_unread == ()
    said = _refused_before_start(service, monkeypatch, "standard")
    assert "declares no name" in said and "'standard'" in said


# --- the start -----------------------------------------------------------------------------------

def test_a_start_naming_a_config_attaches_it_to_the_run(tmp_path):
    """A start naming a config the offer holds is `_start`'s, unchanged, and the run it keeps to
    start carries the config -- its name, its version and its settings as read at the start --
    and then runs."""
    service = _opened(tmp_path)
    _write(service, "standard")

    service._routed(_start(config="standard"))

    run = service._starting[0]
    version = config_version(Config(name="standard", task="fixation", title="t", purpose="p",
                                    settings=STANDARD))
    assert run.config == RunConfig(name="standard", version=version, settings=STANDARD)
    ran = _step(service)
    assert ran.run_index == 0 and _runs(service.root)[0]["event"] == "start"


def test_a_config_naming_another_task_refuses_the_start_before_start_runs(tmp_path, monkeypatch):
    """A config in the task's folder that belongs to another task is refused at a start with one
    sentence naming its file and the other task, `Service._start` never called."""
    service = _opened(tmp_path)
    _write(service, "other", _config_text("other", task="two"))

    said = _refused_before_start(service, monkeypatch, "other")

    assert "tasks/fixation/other.py" in said and "'two'" in said
    assert "no run started" in said


@pytest.mark.parametrize("case", ["no such file", "raises", "two configs", "named otherwise"])
def test_an_unreadable_config_refuses_the_start(tmp_path, monkeypatch, case):
    """A config the rig cannot read -- no file, one that raises as it loads, one defining two
    configs, one whose declared name is not its file's -- refuses the start with the sentence the
    offer leaves it out with, before `_start`."""
    service = _opened(tmp_path)
    if case == "raises":
        _write(service, "bad", "raise RuntimeError('half written')\n")
    elif case == "two configs":
        _write(service, "bad", _config_text("bad") + _config_text("bad").split("Config\n\n")[1]
               .replace("CONFIG =", "AGAIN ="))
    elif case == "named otherwise":
        _write(service, "bad", _config_text("good"))
    else:
        (service.tasks / "fixation").mkdir()

    unread = _checked(service).configs_unread
    said = _refused_before_start(service, monkeypatch, "bad")

    assert "tasks/fixation/bad.py: " in said
    if case == "no such file":
        assert unread == () and "no such file" in said
    else:
        assert len(unread) == 1 and unread[0] in said


def test_a_config_setting_a_ceiling_is_left_out_and_refused(tmp_path, monkeypatch):
    """The PI's "bounded or welfare-capped" (Ruling 5): a setting the session's bounds cap, here
    an extra ceiling named as one of the task's settings, is never a config's to set. Left out of
    the offer with a line naming it; a start naming it refused before `_start`."""
    capped = tmp_path / "capped_bounds.py"
    capped.write_text(EIGHT_HOURS.read_text().replace(
        '        "out_of_cage":',
        '        "fix_luminance": Ceiling(value=80.0, maximum=80.0, unit="cd/m2"),\n'
        '        "out_of_cage":'))
    service = _opened(tmp_path / "capped", bounds=capped)
    assert "fix_luminance" in service.session.spec.bounds.ceilings
    _write(service, "standard")
    _write(service, "held", _config_text("held", settings={"fix_hold": 0.5}))

    checked = _checked(service)

    assert [row.name for row in checked.configs] == ["held"]
    (line,) = checked.configs_unread
    assert line.startswith("tasks/fixation/standard.py: ") and "'fix_luminance'" in line
    assert "cap" in line
    assert line in _refused_before_start(service, monkeypatch, "standard")


@pytest.mark.parametrize("case", ["a setting renamed", "a value outside its range"])
def test_a_config_naming_a_setting_the_task_no_longer_declares_is_left_out_and_refused(
        tmp_path, monkeypatch, case):
    """Review Focus 1: a config written for an older version of its task -- a setting it names
    the task no longer declares, or a value now outside the range the task declares for it (the
    controller's ruling of Task 3; `fix_hold` is at most 10 s) -- is left out of the offer with a
    line naming the config and the setting, and a start still naming it is refused with that
    sentence before `_start`. A value at the range's edge is offered."""
    service = _opened(tmp_path)
    if case == "a setting renamed":
        _write(service, "old", _config_text("old", settings={"fix_brightness": 30.0}))
        named = "'fix_brightness'"
    else:
        _write(service, "old", _config_text("old", settings={"fix_hold": 10.5}))
        named = "'fix_hold'"
    _write(service, "edge", _config_text("edge", settings={"fix_hold": 10, "fix_luminance": 0.0}))

    checked = _checked(service)

    assert [row.name for row in checked.configs] == ["edge"]
    (line,) = checked.configs_unread
    assert line.startswith("tasks/fixation/old.py: ") and named in line
    if case == "a value outside its range":
        # **Said as the hard limit it is** (the controller's ruling on the whole-build review's
        # I3): the setting's limit is hard for a typed value too, which is why it is not offered.
        assert "10.5" in line and "past the hard limit" in line and "(0 to 10)" in line
        assert "typed" in line and "not offered" in line
    assert line in _refused_before_start(service, monkeypatch, "old")


def _worded() -> Task:
    """A task with a categorical setting of words, a whole one and a bounded number."""
    trial = Trial(
        start="wait",
        params=[Param("side", unit="side", choices=("left", "right"), start="left"),
                Param("count", unit="objects", low=1, high=12, start=4, whole=True,
                      why="the fixture's widest ring"),
                Param("wait_for", unit="s", low=0.0, high=10.0, start=1.0,
                      why="the fixture's longest wait")],
        states=[State("wait", go=[On(After(P("wait_for")), Outcome.CORRECT)])],
    )
    return Task({"wait": trial}, default="wait", name="worded")


@pytest.mark.parametrize("settings, offered", [
    ({"side": "right"}, True),
    ({"side": "up"}, False),
    ({"side": 1.0}, False),
    ({"count": 12}, True),
    ({"count": 2.5}, False),
    ({"wait_for": 10}, True),
    ({"wait_for": "long"}, False),
], ids=["a choice", "a word no choice", "a number for words", "a whole number", "a fraction",
        "a number", "a word for a number"])
def test_a_configs_words_are_judged_by_the_offers_rule(tmp_path, settings, offered):
    """**The whole-build review's Minor 3**: a config's word, or its number where the setting
    takes words, is judged by the offer's one rule as the pre-flight's starting values item judges
    it -- a word none of a setting's choices, a word where it takes a number, a fraction where it
    takes a whole number -- so a config is left out of the offer exactly when a start from it is
    refused by that item (Ruling 5), and offered when that item passes."""
    task = _worded()
    folder = tmp_path / "tasks" / "worded"
    folder.mkdir(parents=True)
    (folder / "picked.py").write_text(_config_text("picked", task="worded", settings=settings))

    configs, unread = offered_configs(tmp_path, task)

    item = preflight.values(task, dict(settings))
    assert (item.result == preflight.PASS) is offered, item.said
    if offered:
        assert [config.name for config in configs] == ["picked"] and unread == ()
        assert config_for_start(tmp_path, task, "picked").settings == settings
        return
    assert configs == ()
    (line,) = unread
    (key,) = settings
    assert line.startswith("tasks/worded/picked.py: ") and repr(key) in line, line
    with pytest.raises(SystemExit) as refused:
        config_for_start(tmp_path, task, "picked")
    assert str(refused.value.code) == line


def test_a_refused_start_attaches_nothing(tmp_path):
    """A start naming a good config that `_start`'s gate refuses -- here, its unknown items not
    acknowledged -- keeps nothing to start, so nothing is attached and nothing runs."""
    service = _opened(tmp_path)
    _write(service, "standard")

    service._routed(_start(config="standard", acknowledged=()))

    assert service._starting is None
    frame = _step(service)
    assert "nobody has acknowledged" in _refused(frame)[-1]
    assert frame.run_index is None and _runs(service.root) == []


def test_start_judges_the_values_that_run(tmp_path):
    """The config is a label `_start` never sees: the run starts with exactly the values the start
    sent, which its pre-flight judged -- here one the trainer moved off the config's -- never the
    config's merged in; and what `_start` keeps is what the same start without a config keeps,
    apart from the `RunSpec`'s `config`."""
    service = _opened(tmp_path)
    _write(service, "standard")
    values = {**VALUES, "fix_hold": 0.4}

    service._routed(_start(values=dict(values), config="standard"))
    picked, service._starting = service._starting, None
    service._routed(_start(values=dict(values)))
    plain = service._starting

    run = picked[0]
    assert run.config is not None and plain[0].config is None
    assert run.values == values and "fix_luminance" not in run.values
    assert dataclasses.replace(run, config=None) == plain[0]
    assert picked[1:] == plain[1:]


def test_a_start_with_no_config_reaches_start_unchanged(tmp_path, monkeypatch):
    """A start naming no config goes to `_start` as it arrived, and nothing reads a config for it;
    the run it keeps carries none."""
    service = _opened(tmp_path)
    _write(service, "standard")
    called = []
    original = service._start
    monkeypatch.setattr(service, "_start", lambda command: (called.append(command),
                                                            original(command)))

    def unread(*_args, **_kwargs):
        raise AssertionError("a config was read for a start naming none")

    monkeypatch.setattr(service_module, "config_for_start", unread)
    command = _start()

    service._routed(command)

    assert called == [command] and called[0] is command
    assert service._starting[0].config is None


def test_a_start_naming_a_config_that_start_would_refuse_is_start_s_to_refuse(tmp_path,
                                                                                monkeypatch):
    """A start naming a config whose task file `_start` would refuse, or with no session open to
    start it in, is `_start`'s alone, which refuses it as it refuses any: nothing reads a config
    for a task file that is not one, or for no session."""
    def unread(*_args, **_kwargs):
        raise AssertionError("a config was read for a start _start refuses")

    monkeypatch.setattr(service_module, "config_for_start", unread)
    service = _service(tmp_path)
    _declared(service)
    _write(service, "standard")

    idle = _step(service, _start(config="standard"))
    _step(service, _open())
    missing = _step(service, _start(task="missing.py", config="standard"))
    outside = _step(service, _start(task="../tasks/" + TASK, config="standard"))

    assert "no session is open" in _refused(idle)[-1]
    assert "'missing.py' is not a task file" in _refused(missing)[-1]
    assert "is not a task file" in _refused(outside)[-1]
    assert missing.run_index is None and _runs(service.root) == []
