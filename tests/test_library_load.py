"""**Loading the library** (the paradigms design, §5.4; the plan's Task 3): a task imports shared
parts through a load-scoped `__import__`, each part compiled from its source each load, shared
within that load and never put in `sys.modules` or a bytecode cache; the load returns the task and
each part's version; a part that cannot load fails the task checks item with one sentence; and the
paradigm, config and designing loaders, with the configs a rig offers for a task (Ruling 5).

The fixture library, `tests/fixtures/library/`, holds two parts (`twin` imports `dot`), two
paradigms, two tasks importing `dot`, `one`'s `standard` config and a `designing.py`. Every test that
changes a file changes a copy in `tmp_path`."""

from __future__ import annotations

import dataclasses
import math
import os
import shutil
import sys
from pathlib import Path

import pytest

from _rig import DIRECT
from test_rig_names import _declaring
from test_service import BY, TASK, VALUES, _open, _service, _step
from wl_xcon import cli, preflight
from wl_xcon.cli import _load_allocation, _load_task, _load_task_parts
from wl_xcon.declarations import content_hash
from wl_xcon.library import (
    Config, Designing, LoadedTask, Paradigm, library_root, load_config, load_designing,
    load_paradigm, offered_configs, part_version, scoped_import,
)
from wl_xcon.link import CheckRun
from wl_xcon.photometry import SRGB

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "library"
#: What a part's module could be called were it imported the ordinary way.
PART_MODULES = ("parts", "dot", "twin")
#: The name rule's refusal, as each loader says it.
RULE = "breaks the name rule"


@pytest.fixture()
def lib(tmp_path) -> Path:
    """A copy of the fixture library, to change."""
    copied = tmp_path / "library"
    shutil.copytree(FIXTURE, copied)
    return copied


def _rewrite(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert text.count(old) == 1, f"{old!r} is not in {path.name} exactly once"
    path.write_text(text.replace(old, new))


def _start(task, name: str) -> object:
    return next(param.start for param in task.params if param.name == name)


def _part_modules(lib: Path) -> list[str]:
    """Every module in `sys.modules` named as a part could be, or read from a file in `lib`."""
    return sorted(name for name, module in list(sys.modules.items())
                  if name in PART_MODULES or name.startswith("parts.")
                  or str(getattr(module, "__file__", None) or "").startswith(str(lib)))


def _refused(call, *args) -> str:
    with pytest.raises(SystemExit) as refused:
        call(*args)
    assert isinstance(refused.value.code, str)
    return refused.value.code


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


PARADIGM = 'Paradigm(name="{name}", title="T", summary="S.", description="D.")'
CONFIG = 'Config(name="{name}", task="{task}", title="T", purpose="P.", settings={settings})'


# --- the scoped import ------------------------------------------------------------------------

def test_library_root_is_the_folder_above_tasks_after_links(tmp_path):
    (tmp_path / "real" / "tasks").mkdir(parents=True)
    (tmp_path / "linked").symlink_to(tmp_path / "real" / "tasks")

    assert library_root(tmp_path / "linked" / "one.py") == (tmp_path / "real").resolve()
    assert library_root(FIXTURE / "tasks" / "one.py") == FIXTURE


def test_a_task_reads_its_part_from_source_each_load(lib):
    """The case `cli._from_source` exists for: a part rewritten at the same size within the second
    it was last loaded loads as rewritten, never as a cached module or bytecode had it."""
    task_file, dot = lib / "tasks" / "one.py", lib / "parts" / "dot.py"
    assert _start(_load_task(task_file), "dot_luminance") == 40.0
    before = dot.stat()

    _rewrite(dot, "start=40.0", "start=30.0")
    os.utime(dot, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert (dot.stat().st_size, dot.stat().st_mtime_ns) == (before.st_size, before.st_mtime_ns)

    assert _start(_load_task(task_file), "dot_luminance") == 30.0


def test_no_part_lands_in_sys_modules_or_pycache(lib, monkeypatch):
    """Nothing a load imports from `parts` reaches `sys.modules`, so no later load or other task
    sees it, and nothing is written beside it, even where the interpreter would write bytecode."""
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    _write(lib / "tasks" / "one" / "dim.py",
           "from parts.dot import LUMINANCE\nfrom wl_xcon.library import Config\n"
           "A = " + CONFIG.format(name="dim", task="one", settings="{LUMINANCE.name: 20.0}"))

    for name in ("one", "two"):
        _load_task_parts(lib / "tasks" / f"{name}.py")
    load_paradigm(lib / "paradigms" / "alpha.py")
    load_config(lib, "one", "standard")
    assert load_config(lib, "one", "dim").settings == {"dot_luminance": 20.0}
    load_designing(lib)
    scoped_import(lib, {})("parts.twin", None, None, ("TWIN",), 0)

    assert _part_modules(lib) == []
    assert sorted(lib.rglob("__pycache__")) == []


def test_a_part_importing_a_part_shares_one_module_per_load(lib, monkeypatch):
    """`twin` imports `dot`, and `one` imports both: within one load `dot` is compiled once and is
    one module to both; the next load compiles each afresh."""
    compiled: list[str] = []
    real = cli._from_source

    def counting(path):
        compiled.append(Path(path).name)
        return real(path)

    monkeypatch.setattr(cli, "_from_source", counting)
    _load_task_parts(lib / "tasks" / "one.py")
    assert sorted(compiled) == ["dot.py", "one.py", "twin.py"]

    loaded: dict = {}
    first = scoped_import(lib, loaded)
    twin = first("parts.twin", None, None, ("TWIN",), 0)
    dot = first("parts.dot", None, None, ("DOT",), 0)
    package = first("parts", None, None, ("dot", "twin"), 0)
    assert twin.dot is dot and package.dot is dot and package.twin is twin
    assert first("parts.dot", None, None, None, 0) is package
    assert sorted(loaded) == ["dot", "twin"]

    again = scoped_import(lib, {})("parts.dot", None, None, ("DOT",), 0)
    assert again is not dot and again.DOT == dot.DOT


def test_other_imports_go_to_the_normal_machinery(lib):
    """Only `parts` and `parts.<name>` are the load's own: everything else is the interpreter's
    import, module for module, its refusals included."""
    imported = scoped_import(lib, {})

    assert imported("math", None, None, (), 0) is math
    assert imported("os.path", None, None, None, 0) is os
    assert imported("os.path", None, None, ("join",), 0) is sys.modules["os.path"]
    assert imported("wl_xcon.task", None, None, ("Task",), 0) is sys.modules["wl_xcon.task"]
    with pytest.raises(ModuleNotFoundError):
        imported("partsx_not_a_module", None, None, (), 0)
    task = _load_task(lib / "tasks" / "one.py")
    assert type(task) is sys.modules["wl_xcon.task"].Task


def test_a_load_returns_its_parts_with_versions(lib):
    """`_load_task_parts` returns the task and every part the load read, a part's part among them,
    each by `part_version`; `_load_task` the same task alone; a task importing no part, none."""
    versions = {name: part_version(lib / "parts" / f"{name}.py") for name in ("dot", "twin")}

    one = _load_task_parts(lib / "tasks" / "one.py")
    two = _load_task_parts(lib / "tasks" / "two.py")

    assert isinstance(one, LoadedTask)
    assert one.parts == versions
    assert two.parts == {"dot": versions["dot"]}
    assert content_hash(one.task) == content_hash(_load_task(lib / "tasks" / "one.py"))
    assert (one.task.name, two.task.name) == ("one", "two")
    assert _load_task_parts(Path("tasks") / TASK).parts == {}
    with pytest.raises(dataclasses.FrozenInstanceError):
        one.parts = {}  # type: ignore[misc]


def test_a_parts_fix_moves_each_users_version(lib):
    """The design's §5.3: a task's version is its declared content, so a value `dot` declares moves
    both `one` and `two`; a comment in `dot` moves neither, and moves `dot`'s own version."""
    dot = lib / "parts" / "dot.py"

    def versions() -> tuple[str, str, str]:
        one = _load_task_parts(lib / "tasks" / "one.py")
        two = _load_task_parts(lib / "tasks" / "two.py")
        assert one.parts["dot"] == two.parts["dot"]
        return content_hash(one.task), content_hash(two.task), one.parts["dot"]

    original = versions()
    _rewrite(dot, "#: The dot's size, a console setting.", "#: The dot's size, a setting.")
    commented = versions()
    _rewrite(dot, "start=40.0", "start=30.0")
    fixed = versions()

    assert commented[:2] == original[:2] and commented[2] != original[2]
    assert fixed[0] != commented[0] and fixed[1] != commented[1] and fixed[2] != commented[2]


# --- a part that cannot load (Review Focus 4) ---------------------------------------------------

BROKEN = {
    "raises": ("dot", "raise RuntimeError('the dot is broken')\n", None,
               "part dot did not load: RuntimeError: the dot is broken"),
    "missing": ("dot", None, "from parts import nowhere\n",
                "part nowhere did not load: ModuleNotFoundError: "),
    "cycle": ("dot", "from parts import twin\n", None,
              "part dot did not load: ImportError: parts dot and twin import each other"),
    "exits": ("dot", "import sys\nsys.exit('the dot gave up')\n", None,
              "part dot did not load: SystemExit: the dot gave up"),
    "a name breaking the rule": ("dot", None, "from parts import Dot\n",
                                 f"part Dot did not load: ImportError: 'Dot' {RULE}"),
}


@pytest.mark.parametrize("case", sorted(BROKEN))
def test_a_part_that_cannot_load_fails_the_task_checks_item_with_a_sentence(lib, case):
    """A part that raises as it loads, one that does not exist, two that import each other and a
    part named against the rule: the load says one sentence naming the task file and the part, and
    the pre-flight's task checks item fails with it."""
    part, prepend_part, prepend_task, said = BROKEN[case]
    task_file = lib / "tasks" / "one.py"
    if prepend_part:
        path = lib / "parts" / f"{part}.py"
        path.write_text(prepend_part + path.read_text())
    if prepend_task:
        task_file.write_text(prepend_task + task_file.read_text())

    sentence = _refused(_load_task_parts, task_file)
    item, loaded, findings = preflight.task(task_file, _load_allocation(None), DIRECT, SRGB)

    assert sentence.startswith(f"{task_file}: {said}")
    assert "\n" not in sentence and "Traceback" not in sentence
    assert (item.name, item.result, item.said) == (preflight.TASK_CHECKS, preflight.FAIL, sentence)
    assert loaded is None and findings == []


def test_a_part_that_failed_fails_alike_when_asked_for_again(lib):
    """Within one load, a part asked for again after it failed fails as it did, never as a part
    still loading that imports itself."""
    dot = lib / "parts" / "dot.py"
    dot.write_text("raise RuntimeError('the dot is broken')\n" + dot.read_text())
    imported = scoped_import(lib, {})

    for _ in range(2):
        with pytest.raises(ImportError) as failed:
            imported("parts.dot", None, None, ("DOT",), 0)
        assert str(failed.value) == "part dot did not load: RuntimeError: the dot is broken"


def test_a_part_that_cannot_load_fails_a_check_run_and_the_service_goes_on(tmp_path):
    """At the service: a `CheckRun` naming a task whose part raises fails its task checks item with
    the sentence, and the next `CheckRun`, of a task that loads, passes."""
    service = _service(tmp_path)
    (tmp_path / "parts").mkdir()
    (tmp_path / "parts" / "broken.py").write_text("raise RuntimeError('the part is broken')\n")
    text = (service.tasks / TASK).read_text()
    # Its own name, so the copy is no duplicate of the fixture it was copied from.
    (service.tasks / "uses_broken.py").write_text(
        "from parts import broken\n" + _declaring(text, name="uses_broken"))
    _step(service, _open())

    refused = _step(service, CheckRun(by=BY, task="uses_broken.py", values=dict(VALUES)))
    checked = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))

    item = {i.name: i for i in refused.preflight.items}[preflight.TASK_CHECKS]
    assert item.result == preflight.FAIL
    assert item.said.endswith(
        "uses_broken.py: part broken did not load: RuntimeError: the part is broken")
    assert {i.name: i for i in checked.preflight.items}[preflight.TASK_CHECKS].result == "pass"


# --- the paradigm, config and designing loaders -----------------------------------------------

def test_the_loaders_read_the_fixture_library():
    alpha = load_paradigm(FIXTURE / "paradigms" / "alpha.py")
    standard = load_config(FIXTURE, "one", "standard")
    designing = load_designing(FIXTURE)

    assert isinstance(alpha, Paradigm) and alpha.name == "alpha"
    assert isinstance(standard, Config) and (standard.name, standard.task) == ("standard", "one")
    assert standard.settings == {"dot_luminance": 30.0}
    assert all(isinstance(entry, Designing) for entry in designing)
    assert [entry.name for entry in designing] == ["three", "bright"]


@pytest.mark.parametrize("bad", ["../x", "/abs", "A", "", "one/standard"])
def test_config_names_are_checked_before_a_path_is_built(lib, monkeypatch, bad):
    """Both names are held to the rule before any file is looked for: no traversal, no absolute
    path, no other folder's file is read, whatever lies there."""
    (lib / "tasks" / "x.py").write_text((lib / "tasks" / "one" / "standard.py").read_text())

    def never(path):
        raise AssertionError(f"a file was read: {path}")

    monkeypatch.setattr(cli, "_from_source", never)
    as_config = _refused(load_config, lib, "one", bad)
    as_task = _refused(load_config, lib, bad, "standard")

    assert as_config.startswith(f"the config name {bad!r} {RULE}")
    assert as_task.startswith(f"the task name {bad!r} {RULE}")


def test_a_loader_refuses_a_file_with_none_or_two(lib):
    """A paradigm's file defines exactly one `Paradigm` named as its file; a config's exactly one
    `Config` named as its file, of the task its folder is named for; `designing.py` a `DESIGNING`
    tuple of `Designing` entries. Each refusal is one sentence naming the file; a file that raises
    as it runs is one too. With no `designing.py` there is nothing being designed."""
    head = "from wl_xcon.library import Config, Designing, Paradigm\n"
    gamma = lib / "paradigms" / "gamma.py"
    for body, said in (
        ("", "it defines 0 paradigms"),
        ("A = " + PARADIGM.format(name="gamma") + "\nB = " + PARADIGM.format(name="delta"),
         "it defines 2 paradigms"),
        ("A = " + PARADIGM.format(name="delta"), "it declares the name 'delta'"),
        ("raise RuntimeError('no')", "it did not load: RuntimeError: no"),
    ):
        _write(gamma, head + body + "\n")
        assert _refused(load_paradigm, gamma).startswith(f"{gamma}: {said}")
    assert _refused(load_paradigm, lib / "paradigms" / "none.py") == (
        f"{lib / 'paradigms' / 'none.py'}: no such file")

    late = lib / "tasks" / "one" / "late.py"
    for body, said in (
        ("", "it defines 0 configs"),
        ("A = " + CONFIG.format(name="late", task="one", settings="{}") + "\nB = "
         + CONFIG.format(name="late", task="one", settings="{}"), "it defines 2 configs"),
        ("A = " + CONFIG.format(name="early", task="one", settings="{}"),
         "it declares the name 'early'"),
        ("A = " + CONFIG.format(name="late", task="two", settings="{}"),
         "it belongs to the task 'two'"),
        ("from parts import nowhere\n", "part nowhere did not load: ModuleNotFoundError: "),
        ("A = " + CONFIG.format(name="late", task="one", settings="{'reward_correct': 0.2}"),
         "it did not load: ValueError: a config may not set 'reward_correct'"),
    ):
        _write(late, head + body + "\n")
        assert _refused(load_config, lib, "one", "late").startswith(f"tasks/one/late.py: {said}")
    assert _refused(load_config, lib, "one", "absent") == "tasks/one/absent.py: no such file"

    designing = lib / "designing.py"
    for body, said in (
        ("", "it defines no DESIGNING"),
        ("DESIGNING = []", "its DESIGNING is a list"),
        ("DESIGNING = (1,)", "its DESIGNING holds 1"),
    ):
        _write(designing, head + body + "\n")
        assert _refused(load_designing, lib).startswith(f"designing.py: {said}")
    designing.unlink()
    assert load_designing(lib) == ()


def test_offered_configs_leaves_out_and_names_each_unloadable_one(lib):
    """Ruling 5, one rule for the offer and the start: of every config in the task's folder, those
    that load, belong to the task, are named as their file, set only the task's own settings and no
    capped one are offered; each other is one line naming its file and why."""
    folder = lib / "tasks" / "one"
    head = "from wl_xcon.library import Config\n"
    _write(folder / "wrong_task.py",
           head + "A = " + CONFIG.format(name="wrong_task", task="two", settings="{}"))
    _write(folder / "renamed.py",
           head + "A = " + CONFIG.format(name="other", task="one", settings="{}"))
    _write(folder / "unknown.py",
           head + "A = " + CONFIG.format(name="unknown", task="one",
                                         settings="{'gone': 1.0, 'dot_size': 0.5}"))
    _write(folder / "capped.py",
           head + "A = " + CONFIG.format(name="capped", task="one", settings="{'dot_size': 0.5}"))
    _write(folder / "Shouting.py",
           head + "A = " + CONFIG.format(name="shouting", task="one", settings="{}"))
    _write(folder / "broken.py", "raise RuntimeError('no')\n")
    _write(folder / "notes.txt", "not a config\n")
    task = _load_task(lib / "tasks" / "one.py")

    offered, unread = offered_configs(lib, task, frozenset({"dot_size"}))

    assert [config.name for config in offered] == ["standard"]
    assert unread == (
        "tasks/one/Shouting.py: the config name 'Shouting' breaks the name rule: lowercase words "
        "joined by single underscores, 2-48 characters, starting with a letter",
        "tasks/one/broken.py: it did not load: RuntimeError: no",
        "tasks/one/capped.py: it sets 'dot_size', which this session's bounds cap; a config "
        "never sets a capped setting",
        "tasks/one/renamed.py: it declares the name 'other'; a config's name is its file's stem, "
        "'renamed'",
        "tasks/one/unknown.py: it sets 'gone', which the task 'one' does not declare as a setting",
        "tasks/one/wrong_task.py: it belongs to the task 'two', not 'one', whose folder it is in",
    )
    every, _ = offered_configs(lib, task)
    assert [config.name for config in every] == ["capped", "standard"]


def test_a_task_with_no_name_or_no_folder_is_offered_no_configs(lib):
    assert offered_configs(lib, _load_task(lib / "tasks" / "two.py")) == ((), ())
    assert offered_configs(Path("."), _load_task(Path("tasks") / TASK)) == ((), ())
