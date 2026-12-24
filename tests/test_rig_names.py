"""**The rig: duplicate names, shared codes, unread paradigms, the strobed code** (the paradigms
design §3.6, §5.7 and §5.10; its plan's Task 6, Global Constraints "Warnings over refusals", and
Ruling 4).

The rig refuses a run only for **a duplicate name**: the task's declared name equal, as wl.works
compares names (`library.normalise`), to another task file's under `--tasks`, read with the parser;
or two configs in the task's folder sharing one name. **Two task files declaring one code**
(`task-code-shared`) and **a home or also-in paradigm the rig cannot read** (`paradigm-unread`) are
warnings that join the run's warnings item; **an undeclared name is nothing**. And `Session.run`
strobes the task's own code in its run's `RUN_START` and every `BLOCK_START`, 0 for a task
declaring none, read back through wl-preproc's own decoder and assembler.

`lib` is a copy of the fixture library, `tests/fixtures/library/` (its paradigms `alpha` and `beta`
and `one`'s `standard` config), whose two tasks are replaced by a one-state task that passes its
load-time checks, so the task checks item's result is the rig's alone: `tasks/one.py` (named `one`,
home `alpha`, also in `beta`) and `tasks/two.py` (named `two`, home `beta`). Every test that changes
a file changes a copy in `tmp_path`."""

from __future__ import annotations

import shutil
import threading
from pathlib import Path

import pytest

from _rig import DIRECT
from _sessions import undeclaring as _undeclaring
from test_service import BY, TASK, VALUES, _open, _service, _step
from test_taskd import ONE_STATE_TASK, _contract, _plan, _service_session, their_assemble, their_events
from wl_xcon import preflight
from wl_xcon.actor import Box
from wl_xcon.cli import _load_allocation, _load_task, _load_task_parts
from wl_xcon.findings import SESSION_KINDS
from wl_xcon.library import LoadedTask, check_index, describe, index_text, rig_findings
from wl_xcon.link import CheckRun
from wl_xcon.photometry import SRGB
from wl_xcon.taskd import RunSpec

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "library"
#: wl-xcon's own `tasks/`, which holds non-task files beside its task fixtures.
OWN_TASKS = Path(__file__).resolve().parent.parent / "tasks"
#: The lab's reference library, for `describe` of the fixture library.
LIBRARY_BIB = Path(__file__).resolve().parent.parent / "docs" / "references" / "library.bib"


@pytest.fixture()
def lib(tmp_path) -> Path:
    """A copy of the fixture library, to change."""
    copied = tmp_path / "library"
    shutil.copytree(FIXTURE, copied)
    _write_tasks(copied)
    return copied


def _write_tasks(lib: Path) -> None:
    """`lib`'s two tasks, as the module's docstring says."""
    (lib / "tasks" / "one.py").write_text(
        _declaring(ONE_STATE_TASK, name="one", home="alpha", also_in=("beta",)))
    (lib / "tasks" / "two.py").write_text(_declaring(ONE_STATE_TASK, name="two", home="beta"))


def _rewrite(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert text.count(old) == 1, f"{old!r} is not in {path.name} exactly once"
    path.write_text(text.replace(old, new))


def _declaring(text: str, **keywords) -> str:
    """`text` with `keywords` added, as literals, to its `TASK = Task(...)` call, before its
    closing parenthesis, so the parser reads them as it reads any declared keyword. A keyword the
    call already gives on a line of its own is replaced, never repeated: wl-xcon's own fixtures
    declare their `name` (the paradigms plan, Task 10)."""
    text = _undeclaring(text, *keywords)
    start = text.index("TASK = Task(")
    end = text.index("\n)", start)
    added = "".join(f"    {key}={_literal(value)},\n" for key, value in keywords.items())
    return text[:end + 1] + added + text[end + 1:]



def _literal(value: object) -> str:
    """`value` as a literal, text in double quotes as the lab writes it."""
    return f'"{value}"' if isinstance(value, str) else repr(value)


def _checks(path: Path):
    """The pre-flight's task checks item for `path`, its task and its findings."""
    return preflight.task(path, _load_allocation(OWN_TASKS / "allocation.py"), DIRECT, SRGB)


def _findings(path: Path) -> tuple[list[str], list]:
    return rig_findings(path, _load_task_parts(path))


def _coded(lib: Path, one: int, two: int) -> None:
    for name, code in (("one", one), ("two", two)):
        path = lib / "tasks" / f"{name}.py"
        path.write_text(_declaring(path.read_text(), code=code))


# --- duplicate names: refused -----------------------------------------------------------------

@pytest.mark.parametrize("case", ["the same name", "popout_search against popoutsearch"])
def test_a_duplicate_name_fails_the_task_checks_item_naming_both_files(lib, case):
    """A task whose declared name another task file under `--tasks` declares too, compared as
    wl.works compares names (`popout_search` is `popoutsearch`): the task checks item fails, naming
    both files, whichever of the two is checked; with the other file gone, it passes."""
    one, two = lib / "tasks" / "one.py", lib / "tasks" / "two.py"
    if case == "the same name":
        _rewrite(two, 'name="two"', 'name="one"')
        other = two
    else:
        _rewrite(one, 'name="one"', 'name="popout_search"')
        other = lib / "tasks" / "popoutsearch.py"
        other.write_text(two.read_text().replace('name="two"', 'name="popoutsearch"'))

    for checked, beside in ((one, other), (other, one)):
        item, loaded, _ = _checks(checked)
        refusals, warnings = _findings(checked)
        assert (item.name, item.result) == (preflight.TASK_CHECKS, preflight.FAIL), item.said
        assert len(refusals) == 1 and warnings == []
        assert refusals[0] in item.said
        assert checked.name in refusals[0] and beside.name in refusals[0]
        assert loaded is not None

    other.unlink()
    item, _, _ = _checks(one)
    assert item.result == preflight.PASS, item.said
    assert _findings(one) == ([], [])


def test_a_name_the_parser_cannot_read_is_passed_over(lib):
    """Ruling 4: another file whose `name` is not a literal declares nothing the parser reads, so
    the rig, which never runs it (spec §5.2, §5.7), finds no duplicate in it; `describe --check`'s
    check 2 fails it instead (the whole-build review's I1). And a name that breaks the rule is no
    task's name, which no load or index holds."""
    one, two = lib / "tasks" / "one.py", lib / "tasks" / "two.py"
    _rewrite(two, 'name="two"', 'name="o" + "ne"')
    assert _findings(one)[0] == []
    _rewrite(two, 'name="o" + "ne"', 'name="One"')
    assert _findings(one)[0] == []
    _rewrite(two, 'name="One"', 'name="one"')
    assert len(_findings(one)[0]) == 1


def _built_by_a_helper(text: str, name: str) -> str:
    """**The whole-build review's first reproduction of I1**: `text`'s `TASK = Task(...)` built
    in a helper instead, so the file makes no `Task(...)` call the parser reads, and loads as
    `name`."""
    text = _declaring(text, name="NAME").replace('name="NAME"', "name=name")
    return (text.replace("TASK = Task(\n", "def build(name):\n    return Task(\n")
            + f"\nTASK = build({name!r})\n")


def _replaced_after(text: str, name: str) -> str:
    """**Its second reproduction**: `text`'s literal `Task(...)` call, which the parser reads,
    wrapped in `dataclasses.replace(..., name=name)`, which the load is."""
    head = text.index("TASK = Task(\n")
    end = text.index("\n)\n", head) + 2
    return ("import dataclasses\n" + text[:head] + "TASK = dataclasses.replace(Task(\n"
            + text[head + len("TASK = Task(\n"):end] + f", name={name!r})\n" + text[end + 1:])


@pytest.mark.parametrize("how, said", [
    (_built_by_a_helper, "its Task(...) is not a literal call at module level"),
    (_replaced_after, "declares the name 'three', but the file loads as 'one'"),
], ids=["built by a helper", "replaced after its literal call"])
def test_a_file_loading_as_the_tasks_name_is_passed_over_at_the_rig_and_failed_by_check_2(
        lib, how, said):
    """**Where the guarantee lives** (the whole-build review's I1, its two reproductions, and the
    re-review's ruling): `three.py` loading as the task `one` though the parser reads no name in
    it, or the name `three`, is passed over by the rig, which reads its neighbors with the parser
    and never runs them (spec §5.2, §5.7), so `one.py`'s task checks pass; and `describe
    --check`'s check 2 fails `three.py`, naming how, so no such library passes CI."""
    one, three = lib / "tasks" / "one.py", lib / "tasks" / "three.py"
    three.write_text(how(_declaring(ONE_STATE_TASK, name="three", home="beta"), "one"))
    assert _load_task(three).name == "one"

    assert _findings(one)[0] == []
    assert _checks(one)[0].result == preflight.PASS

    problems: list[str] = []
    built = describe(lib, references=LIBRARY_BIB, allocation=None, earlier=None,
                     problems=problems)
    lines = check_index(lib, built, index_text(built), None, problems=problems)
    assert [line for line in lines if line.startswith("2 tasks/three.py: ") and said in line], lines


#: A neighbor task file that announces it ran, by writing `marker`, then does `body`.
NEIGHBOR = """from pathlib import Path

Path({marker!r}).write_text("ran")
{body}
"""


@pytest.mark.parametrize("body", [
    "import time\n\ntime.sleep(3600)",
    "while True:\n    pass",
    "raise KeyboardInterrupt",
], ids=["sleeps", "loops", "raises KeyboardInterrupt"])
def test_a_neighbor_task_file_is_never_run_by_a_check_or_a_start(tmp_path, body):
    """**The rig reads its neighbors with the parser and never runs them** (spec §5.2, §5.7; the
    re-review's ruling): a manual reward or a Stop waits on the service thread, so a neighbor
    under `--tasks` that sleeps, loops or raises `KeyboardInterrupt` as it loads must never be
    run by the pre-flight's task checks or by `Session.run`'s start. Proven by the file writing a
    marker the moment it runs: both finish, and the marker is never written."""
    session = _service_session(tmp_path)
    tasks = tmp_path / "tasks"
    path = _one_state(tasks, "first.py", name="first")
    marker = tmp_path / "ran.txt"
    (tasks / "neighbor.py").write_text(NEIGHBOR.format(marker=str(marker), body=body))
    raised: list[BaseException] = []

    def check_and_start() -> None:
        try:
            assert _checks(path)[0].result == preflight.PASS
            session.run(RunSpec(task=str(path), trials=50, seed=2, values={}, blocks=_plan("X")))
        except BaseException as error:  # noqa: BLE001 -- said below, never lost in the thread
            raised.append(error)

    worker = threading.Thread(target=check_and_start, daemon=True)
    worker.start()
    worker.join(timeout=60)

    assert not worker.is_alive(), "a check or a start is held by the neighbor"
    assert not marker.exists(), "the neighbor was run"
    assert raised == [] and session.run_index == 0


def test_a_duplicate_config_name_fails_it(lib):
    """Two configs in the task's folder sharing one name as wl.works compares names
    (`stand_ard` is `standard`): the task checks item fails, naming both. A file whose stem breaks
    the name rule is no config's name (`offered_configs` leaves it out), so it duplicates
    nothing."""
    one = lib / "tasks" / "one.py"
    folder = lib / "tasks" / "one"
    standard = folder / "standard.py"
    twin = folder / "stand_ard.py"
    twin.write_text(standard.read_text().replace('name="standard"', 'name="stand_ard"'))

    item, _, _ = _checks(one)
    refusals, warnings = _findings(one)
    assert (item.name, item.result) == (preflight.TASK_CHECKS, preflight.FAIL), item.said
    assert len(refusals) == 1 and warnings == []
    assert refusals[0] in item.said
    assert "standard.py" in refusals[0] and "stand_ard.py" in refusals[0]

    twin.rename(folder / "stand-ard.py")
    assert _checks(one)[0].result == preflight.PASS
    assert _findings(one) == ([], [])


def _one_state(folder: Path, file: str, **keywords) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file
    path.write_text(_declaring(ONE_STATE_TASK, **keywords))
    return path


@pytest.mark.parametrize("case", ["a task", "a config"])
def test_session_run_refuses_a_duplicate(tmp_path, case):
    """The backstop for `wlx run` and any caller that took no pre-flight: `Session.run` refuses a
    duplicate as it refuses its other load refusals, a `SystemExit` before anything of the run is
    numbered, strobed or written; with the duplicate gone, the run runs."""
    session = _service_session(tmp_path)
    tasks = tmp_path / "tasks"
    path = _one_state(tasks, "first.py", name="dup")
    if case == "a task":
        duplicate = _one_state(tasks, "second.py", name="d_up")
    else:
        (tasks / "dup").mkdir()
        (tasks / "dup" / "slow.py").write_text("")
        duplicate = tasks / "dup" / "s_low.py"
        duplicate.write_text("")
    codes = list(session.card.codes)
    run = RunSpec(task=str(path), trials=50, seed=2, values={}, blocks=_plan("X"))

    with pytest.raises(SystemExit) as refused:
        session.run(run)

    said = str(refused.value.code)
    assert said.startswith("task refused, session not started: ")
    assert duplicate.name in said and (path.name if case == "a task" else "slow.py") in said
    assert session.card.codes == codes and session.run_index is None

    duplicate.unlink()
    session.run(run)
    assert session.run_index == 0


# --- warnings: a shared code, an unread paradigm ----------------------------------------------

def test_two_files_sharing_a_code_warn_task_code_shared(lib):
    """Two task files declaring one code: a warning naming both, accepted in every kind, never the
    item's fail. Two codes, or none declared, warn nothing."""
    one = lib / "tasks" / "one.py"
    _coded(lib, 100, 100)

    item, _, findings = _checks(one)
    refusals, warnings = _findings(one)
    assert item.result == preflight.PASS, item.said
    assert refusals == []
    shared = [f for f in findings if f.code == "task-code-shared"]
    assert len(shared) == 1 and warnings == shared
    (shared,) = shared
    assert not shared.blocking and shared.is_warning and shared.accepted_in == SESSION_KINDS
    assert "one.py" in shared.detail and "two.py" in shared.detail and "100" in shared.detail

    _write_tasks(lib)
    _coded(lib, 100, 101)
    assert _findings(one) == ([], [])
    assert not [f for f in _checks(one)[2] if f.code == "task-code-shared"]


def test_an_unreadable_home_warns_paradigm_unread(lib):
    """A home or also-in paradigm whose file the rig cannot read -- not there, or raising as it
    loads -- is a warning naming the paradigm and why, never the item's fail."""
    one = lib / "tasks" / "one.py"
    (lib / "paradigms" / "alpha.py").unlink()
    beta = lib / "paradigms" / "beta.py"
    beta.write_text("raise RuntimeError('beta is broken')\n" + beta.read_text())

    item, _, findings = _checks(one)
    refusals, warnings = _findings(one)
    assert item.result == preflight.PASS, item.said
    assert refusals == []
    unread = [f for f in findings if f.code == "paradigm-unread"]
    assert warnings == unread and len(unread) == 2
    alpha_said, beta_said = (f.detail for f in unread)
    assert "'alpha'" in alpha_said and "no such file" in alpha_said
    assert "'beta'" in beta_said and "RuntimeError: beta is broken" in beta_said
    assert all(not f.blocking and f.accepted_in == SESSION_KINDS for f in unread)

    shutil.copytree(FIXTURE / "paradigms", lib / "paradigms", dirs_exist_ok=True)
    assert _findings(one) == ([], [])


def test_the_rigs_findings_join_the_runs_warnings_item_and_its_refusals_its_task_checks(tmp_path):
    """At the service: a `CheckRun` of a task whose home the rig cannot read asks for the warning
    in the warnings item, its task checks passing; one of a task another file duplicates fails its
    task checks item."""
    service = _service(tmp_path)
    text = (service.tasks / TASK).read_text()
    (service.tasks / "homed.py").write_text(_declaring(text, name="homed", home="nowhere"))
    _step(service, _open())

    checked = _step(service, CheckRun(by=BY, task="homed.py", values=dict(VALUES)))
    items = {i.name: i for i in checked.preflight.items}
    assert items[preflight.TASK_CHECKS].result == preflight.PASS
    assert items[preflight.WARNINGS].result == preflight.UNKNOWN
    assert "paradigm-unread" in items[preflight.WARNINGS].said
    assert "'nowhere'" in items[preflight.WARNINGS].said

    (service.tasks / "copy.py").write_text(_declaring(text, name="homed"))
    refused = _step(service, CheckRun(by=BY, task="homed.py", values=dict(VALUES)))
    item = {i.name: i for i in refused.preflight.items}[preflight.TASK_CHECKS]
    assert item.result == preflight.FAIL and "copy.py" in item.said and "homed.py" in item.said


def test_an_undeclared_name_is_not_warned(lib):
    """A task declaring no name runs as today, recorded by its file stem (§5.7's call): no
    warning; and its file's stem is no name, so a task declaring one equal to it as wl.works
    compares names is no duplicate of it."""
    one, two = lib / "tasks" / "one.py", lib / "tasks" / "two.py"
    _rewrite(one, '    name="one",\n', "")
    named = lib / "tasks" / "named.py"
    named.write_text(two.read_text().replace('name="two"', 'name="o_ne"'))

    for path in (one, named):
        item, _, findings = _checks(path)
        assert item.result == preflight.PASS, item.said
        assert _findings(path) == ([], [])
        assert not [f for f in findings if f.code in ("task-code-shared", "paradigm-unread")]


def test_non_task_files_under_tasks_are_passed_over(tmp_path):
    """Ruling 4: wl-xcon's own `tasks/` holds non-task files (`rig.py`, `allocation.py`, the bounds
    and subject files) beside its task fixtures. They declare nothing, so a task named as one of
    them is no duplicate, and none of wl-xcon's fixtures is refused or warned."""
    for path in sorted(OWN_TASKS.glob("*.py")):
        if "TASK = Task(" in path.read_text():
            assert rig_findings(path, LoadedTask(_load_task(path), {})) == ([], []), path.name
    tasks = tmp_path / "tasks"
    shutil.copytree(OWN_TASKS, tasks)
    others = sorted(p.stem for p in tasks.glob("*.py") if "TASK = Task(" not in p.read_text())
    assert {"rig", "allocation", "eight_hour_bounds", "reference_subject"} <= set(others)
    fixation = tasks / "fixation_detection.py"
    text = fixation.read_text()
    for stem in others:
        fixation.write_text(_declaring(text, name=stem, code=100))
        assert _findings(fixation) == ([], []), stem


# --- the strobed code -------------------------------------------------------------------------

def _payloads(session) -> tuple[list, list, list, list]:
    """Each `RUN_START` and `BLOCK_START` payload in the session's card stream, through
    wl-preproc's `decode_stream`, and each run's and block's task type as its `assemble` reads
    them."""
    stream = [(i * 0.001, word) for i, word in enumerate(session.card.codes)]
    events = their_events.decode_stream(stream)
    assembly = their_assemble(events)
    assert assembly.errors == []

    def payloads(escape):
        return [event.words for event in events
                if isinstance(event, their_events.PayloadEvent) and event.escape is escape]

    return (payloads(their_events.Escape.RUN_START), payloads(their_events.Escape.BLOCK_START),
            [run.task_type for run in assembly.runs],
            [block.task_type for block in assembly.blocks])


def _two_block_run(tmp_path, **keywords) -> object:
    session = _service_session(tmp_path)
    path = _one_state(tmp_path / "tasks", "coded.py", **keywords)
    session.run(RunSpec(task=str(path), trials=50, seed=2, values={}, blocks=_plan("X", "Y")))
    session.end_runs(Box("jake"))
    return session


@_contract
def test_the_task_code_rides_run_start_and_every_block_start(tmp_path):
    """§5.10: a task declaring code 100 strobes it as the second word of its run's `RUN_START` and
    of each block's `BLOCK_START`, which wl-preproc decodes and assembles as the run's and each
    block's task type."""
    session = _two_block_run(tmp_path, name="coded", code=100)
    assert _payloads(session) == ([(1, 100)], [(1, 100), (2, 100)], [100], [100, 100])


@_contract
def test_a_task_with_no_code_strobes_0(tmp_path):
    """A task declaring no code strobes 0, as every task did before (§3.2)."""
    session = _two_block_run(tmp_path)
    assert _payloads(session) == ([(1, 0)], [(1, 0), (2, 0)], [0], [0, 0])
