"""**The library above tasks** (the paradigms design,
`docs/superpowers/specs/2026-12-02-paradigms-design.md`; the PI, 2026-11-20 and 2026-12-02): the
one name rule and wl.works' comparison of two names, the `Paradigm`, `Config` and `Designing`
declarations, the versions of a shared part, a config and a paradigm, and the parser's read of a
file's declared literals.

**Every declaration is refused as it is built where it cannot be** (§5.2), as a `Task`'s shape is:
a name that breaks the rule, a design document that is not `"<repository>:<path>"`, a config value
the console could not send, a config setting that is bounded or welfare-capped. These are values
that cannot be, never limits on the experimenter; each refusal is one sentence naming the field.

**The versions** (§5.3) mirror the task's rule, identity and authorship out and content in: a part
by its file's bytes, a config by its task and settings, a paradigm by its text, each written as JSON
as `declarations.content_hash` writes it.

**`declared` reads, never runs** (§5.7): the rig's duplicate check and pre-flight, and wl-xtasks'
CI, read a file's declared name, title, code and paradigms with `ast`, so a file that would raise,
or do anything, when run is still read. A name, and a task's code, are literals in the declaring
call.

**Loading** (§5.4): a task imports shared parts as `from parts.<name> import ...`, through a
**load-scoped `__import__`** (`scoped_import`) in its module's builtins: each part is compiled from
its source by `cli._from_source` into a fresh module once per load, shared within that load, never
put in `sys.modules` or a bytecode cache, so no load sees another's and none sees a stale one. A
paradigm, config or designing file is loaded the same way, and a config only after both names that
build its path are held to the rule. `offered_configs` is the one rule (the plan's Ruling 5) for the
configs a rig offers for a task and the ones it refuses at a start.

Between runs, at load, at a pre-flight, at a run's start or end, or once per housekeeping pass;
never in a frame or a trial. **Not welfare-critical**: nothing here reaches reward, the session's
clocks or stimulation; a config's refusal of a bounded setting keeps a config away from them, and
`offered_configs` leaves out a config naming one of the session's capped settings (the rig calls it
from the paradigms plan's Task 7, `Service._start_offers` and `Service._route`, not yet built).
"""

from __future__ import annotations

import ast
import builtins
import hashlib
import json
import math
import re
import types
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from wl_xcon.declarations import BOUNDED
from wl_xcon.link import TEXT_LIMIT
from wl_xcon.task import NAME_MAX, NAME_MIN, NAME_RULE, Task, _breaks_name_rule, _text_tuple

__all__ = [
    "LEVELS", "NAME_MAX", "NAME_MIN", "NAME_RULE", "Config", "Declared", "Designing", "LoadedTask",
    "Paradigm", "PartFailed", "config_version", "declared", "library_root", "load_config",
    "load_designing", "load_paradigm", "normalise", "offered_configs", "paradigm_version",
    "part_version", "run_scoped", "scoped_import", "valid_name",
]

#: The version formats (§5.3): a change to what a config's or paradigm's version is computed over
#: raises its number, so an old version is never compared with a new one as if alike.
CONFIG_FORMAT = 1
PARADIGM_FORMAT = 1

#: A designing entry's levels (§5.2): what it will be once its file exists.
LEVELS = ("paradigm", "task", "config")

_RULE = (f"lowercase words joined by single underscores, {NAME_MIN}-{NAME_MAX} characters, "
         f"starting with a letter")
#: wl.works' `normaliseTaskName` (`src/features/tasks/words.ts`): `s.toLowerCase()` with
#: `/[\s_-]+/g` removed. The two languages' `\s` differ only outside ASCII, and the names compared
#: are held to `NAME_RULE`, which is ASCII.
_SPACING = re.compile(r"[\s_-]+")


def valid_name(text: str) -> bool:
    """Whether `text` is a name under the one rule (§3.1): `NAME_RULE`, matched whole, and
    `NAME_MIN` to `NAME_MAX` characters; for paradigms, tasks, configs and part file stems."""
    return not _breaks_name_rule(text)


def normalise(text: str) -> str:
    """`text` as wl.works compares two names (§3.1; `normaliseTaskName`): lowercase, with every run
    of whitespace, `_` and `-` removed, so `popout_search` and `popoutsearch` are one name."""
    return _SPACING.sub("", text.lower())


def _refuse_name(of: str, what: str, value: object) -> None:
    if _breaks_name_rule(value):
        raise ValueError(f"{of}'s {what} {value!r} breaks the name rule: {_RULE}")


def _refuse_text(of: str, what: str, value: object) -> None:
    if not isinstance(value, str):
        raise ValueError(f"{of}'s {what} is text, not {value!r}")


def _refuse_designers(of: str, designed_by: object) -> None:
    if not (_text_tuple(designed_by) and all(entry.strip() for entry in designed_by)):
        raise ValueError(
            f"{of}'s designed_by is a tuple of names, each non-empty text, not {designed_by!r}"
        )


def _refuse_documents(of: str, documents: object) -> None:
    """As `Task._refuse_a_broken_identity` refuses a task's: a tuple of `"<repository>:<path>"`,
    split on the first colon, both parts non-empty."""
    if not _text_tuple(documents):
        raise ValueError(
            f"{of}'s design_documents are a tuple of \"<repository>:<path>\" texts, not "
            f"{documents!r}"
        )
    for document in documents:
        repository, colon, path = document.partition(":")
        if not (repository and colon and path):
            raise ValueError(
                f"{of}'s design document {document!r} is not \"<repository>:<path>\" with both "
                f"parts non-empty"
            )


def _refuse_paradigms(of: str, home: object, also_in: object) -> None:
    """A task's paradigms, as `Task` refuses them: each held to the rule, `home` not among
    `also_in`, nothing listed twice."""
    _refuse_text(of, "home", home)
    if home:
        _refuse_name(of, "home", home)
    if not _text_tuple(also_in):
        raise ValueError(f"{of}'s also_in is a tuple of paradigm names, not {also_in!r}")
    for entry in also_in:
        _refuse_name(of, "also_in entry", entry)
        if also_in.count(entry) > 1:
            raise ValueError(f"{of}'s also_in names the paradigm {entry!r} twice")
    if home and home in also_in:
        raise ValueError(
            f"{of}'s home {home!r} is also in its also_in, which lists only the other paradigms "
            f"it belongs to"
        )


@dataclass(frozen=True)
class Paradigm:
    """**A paradigm** (§5.2): a group of tasks, declared once in wl-xtasks' `paradigms/<name>.py`,
    which runs nothing. Its text is separate fields, as wl.works' index takes them; long text is
    written as module constants passed in. `knowledge` and `design_considerations` may be empty
    until written. Its version is its text (`paradigm_version`)."""

    name: str
    title: str
    summary: str
    description: str
    knowledge: str = ""
    design_considerations: str = ""
    designed_by: tuple[str, ...] = ()
    design_documents: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        of = "a paradigm"
        for what in ("name", "title", "summary", "description", "knowledge",
                     "design_considerations"):
            _refuse_text(of, what, getattr(self, what))
        _refuse_name(of, "name", self.name)
        _refuse_designers(of, self.designed_by)
        _refuse_documents(of, self.design_documents)


def _setting_refusal(key: str, value: object) -> str | None:
    """Why `value` cannot be a config's starting value for `key`, or `None`: it takes exactly what
    `link._setting` takes (a finite real number that is not a `bool`, or a word of at most
    `link.TEXT_LIMIT` characters), since the config's values reach the run as the console sends
    them. `link._setting` is welfare-listed and raises its own wire sentence, so its rule is
    restated here and held to it by `test_config_refuses_values_link_setting_would`."""
    if isinstance(value, str):
        if len(value) > TEXT_LIMIT:
            return (f"a config's setting {key!r} is a word of {len(value)} characters; a "
                    f"categorical choice is at most {TEXT_LIMIT}")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return (f"a config's setting {key!r} is {value!r}: a setting is a finite number that is "
                f"not True or False, or a word for a categorical parameter")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        # An `int` too large to become a `float`, as `link._setting` reads it.
        finite = False
    if not finite:
        return (f"a config's setting {key!r} is {value!r}, which is not a real number the "
                f"console could send")
    return None


@dataclass(frozen=True)
class Config:
    """**A config** (§5.2): a named set of starting values for one task's settings, in wl-xtasks'
    `tasks/<task name>/<config name>.py`, picked on the console at a run's start. It lists only the
    settings it sets; every other setting starts at the task's own start, and each stays editable
    before and during the run. Named within its task, so every task may have a `standard`.

    Refused as built: either name breaking the rule; `settings` not a dict, a key that is not
    text, a value `link._setting` would refuse, and **a key of `declarations.BOUNDED`** (the PI's
    approval of the spec's call, 2026-12-02: a config never sets a bounded or welfare-capped
    setting). A session's own capped settings are the rig's to refuse at a start (the plan's
    Ruling 5, Task 7's `offered_configs`). Holds its own copy of the settings it was given."""

    name: str
    task: str
    title: str
    purpose: str
    settings: dict = field(default_factory=dict)
    designed_by: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        of = "a config"
        for what in ("name", "task", "title", "purpose"):
            _refuse_text(of, what, getattr(self, what))
        _refuse_name(of, "name", self.name)
        _refuse_name(of, "task", self.task)
        _refuse_designers(of, self.designed_by)
        if not isinstance(self.settings, dict):
            raise ValueError(
                f"a config's settings are a dict of setting names to starting values, not "
                f"{self.settings!r}"
            )
        for key, value in self.settings.items():
            if not isinstance(key, str):
                raise ValueError(f"a config's setting key {key!r} is not text, a setting's name")
            if key in BOUNDED:
                raise ValueError(
                    f"a config may not set {key!r}: it is a bounded setting, set by the animal's "
                    f"bounds and the console, never by a config"
                )
            why = _setting_refusal(key, value)
            if why is not None:
                raise ValueError(why)
        object.__setattr__(self, "settings", dict(self.settings))


@dataclass(frozen=True)
class Designing:
    """**A paradigm, task or config being designed** (§5.2), before its file exists: wl-xtasks'
    `designing.py` lists them in one tuple, `DESIGNING`, so wl.works can show each with its title
    and its design documents. `task` names the task a config will belong to; `home` and `also_in`
    the paradigms a task is planned under (added 2026-12-03 at wl.works' ask, with `title`).

    Refused as built: a level not in `LEVELS`; a name breaking the rule; an empty title; no design
    document, or one not `"<repository>:<path>"`; a config without its task, or a task named on
    another level; `home` or `also_in` on anything but a task, an entry breaking the rule, `home`
    among `also_in`, or an entry listed twice."""

    level: str
    name: str
    title: str
    design_documents: tuple[str, ...]
    designed_by: tuple[str, ...] = ()
    task: str = ""
    home: str = ""
    also_in: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        of = "a designing entry"
        if self.level not in LEVELS:
            raise ValueError(
                f"{of}'s level is 'paradigm', 'task' or 'config', not {self.level!r}"
            )
        _refuse_name(of, "name", self.name)
        if not (isinstance(self.title, str) and self.title.strip()):
            raise ValueError(
                f"{of}'s title is non-empty text, the name its page shows before the file "
                f"exists, not {self.title!r}"
            )
        _refuse_documents(of, self.design_documents)
        if not self.design_documents:
            raise ValueError(
                f"{of} names at least one design document, and {self.name!r} names none"
            )
        _refuse_designers(of, self.designed_by)
        _refuse_text(of, "task", self.task)
        if self.level == "config":
            if not self.task:
                raise ValueError(
                    f"{of} for the config {self.name!r} names the task it will belong to, and "
                    f"its task is empty"
                )
            _refuse_name(of, "task", self.task)
        elif self.task:
            raise ValueError(
                f"{of}'s task names the task a config will belong to, and {self.name!r} is a "
                f"{self.level}, not a config"
            )
        if self.level != "task" and (self.home or self.also_in):
            what = "home" if self.home else "also_in"
            raise ValueError(
                f"{of}'s {what} names the paradigms a task is planned under, and {self.name!r} "
                f"is a {self.level}, not a task"
            )
        _refuse_paradigms(of, self.home, self.also_in)


def _sha256(data: object) -> str:
    """`data` as JSON written as `declarations.content_hash` writes it (sorted keys, no spaces,
    ASCII), hashed: `"sha256:"` and the hex digest."""
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(text.encode("ascii")).hexdigest()


def part_version(path: Path) -> str:
    """A shared part's version (§5.3): `"sha256:"` and the hex digest of its file's bytes, so any
    change to it shows, a comment's too, though a task's own version moves only by what the task
    takes from it."""
    return "sha256:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()


def config_version(config: Config) -> str:
    """A config's version (§5.3): its task and its settings, never its name, title, designers or
    purpose. A number is written as the run receives it (`link._setting` returns a `float`), so a
    config's `300` and `300.0` are one version, as they are one starting value."""
    settings = {key: value if isinstance(value, str) else float(value)
                for key, value in config.settings.items()}
    return _sha256({"format": CONFIG_FORMAT, "task": config.task, "settings": settings})


def paradigm_version(p: Paradigm) -> str:
    """A paradigm's version (§5.3): its text, never its name, title, designers or documents."""
    return _sha256({"format": PARADIGM_FORMAT, "summary": p.summary, "description": p.description,
                    "knowledge": p.knowledge, "design_considerations": p.design_considerations})


@dataclass(frozen=True)
class Declared:
    """What a file declares, read by the parser (`declared`): each field its literal in the
    declaring call, or `None` where the keyword is absent or not a literal of its kind (text, a
    whole number for `code`, a tuple of text for `also_in`). **`literal` is false when any of
    `name`, `code`, `home` or `also_in` is given and is not a literal** -- the rig cannot read it
    without running the file -- or when which call declares cannot be told."""

    name: str | None
    title: str | None
    code: int | None
    home: str | None
    also_in: tuple[str, ...] | None
    literal: bool


#: The keywords `declared` reads, with whether a non-literal one marks the declaration. A title is
#: free text, which may change (answer 12), so one that is not a literal is not read, and marks
#: nothing.
_READ = {"name": True, "title": False, "code": True, "home": True, "also_in": True}
_NOTHING = Declared(None, None, None, None, None, True)


def _literal(key: str, node: ast.expr) -> object:
    """The keyword's value if it is a literal of its kind, else `None`."""
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None
    if key == "code":
        return value if isinstance(value, int) and not isinstance(value, bool) else None
    if key == "also_in":
        return value if _text_tuple(value) else None
    return value if isinstance(value, str) else None


def _module_level_calls(tree: ast.Module, kind: str) -> list[ast.Call]:
    """Every call to `kind(...)`, by bare name or attribute (`Task(...)`, `wl.Task(...)`), in the
    module's own statements, a branch's or a `with`'s among them, never in a function's or class's
    body or a lambda, which run only when called."""
    calls: list[ast.Call] = []
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Call):
            func = node.func
            if ((isinstance(func, ast.Name) and func.id == kind)
                    or (isinstance(func, ast.Attribute) and func.attr == kind)):
                calls.append(node)
        pending.extend(ast.iter_child_nodes(node))
    return calls


def declared(path: Path, kind: str = "Task") -> Declared:
    """**What `path` declares, read with the parser and never run** (§5.2, §5.7; the plan's
    Ruling 4): the one call to `kind(...)` in the module's own statements, and each of its
    `name`, `title`, `code`, `home` and `also_in` keywords that is a literal. A file that cannot be
    read or does not parse, or makes no such call, declares nothing: every field `None`. Two such
    calls, or a `**` spread that may carry one of the four, give `literal` false.

    Read at a pre-flight, at a housekeeping pass or by CI, never in a trial; nothing is cached, so
    each read sees the file as it is now."""
    try:
        tree = ast.parse(Path(path).read_bytes(), filename=str(path))
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return _NOTHING
    calls = _module_level_calls(tree, kind)
    if not calls:
        return _NOTHING
    if len(calls) > 1:
        return Declared(None, None, None, None, None, False)
    keywords = {keyword.arg: keyword.value for keyword in calls[0].keywords}
    read: dict[str, object] = {}
    literal = True
    for key, marks in _READ.items():
        node = keywords.get(key)
        read[key] = None if node is None else _literal(key, node)
        if marks and (node is not None and read[key] is None
                      or node is None and None in keywords):
            literal = False
    return Declared(literal=literal, **read)  # type: ignore[arg-type]


# --- loading (§5.4) ---------------------------------------------------------------------------

def library_root(task_path: Path) -> Path:
    """The library a task file belongs to (§5.4): the folder above its `tasks/` folder, after
    resolving links, where `parts/`, `paradigms/` and `designing.py` sit. wl-xcon's own `tasks/`
    fixtures have none of them and import no part."""
    return Path(task_path).resolve().parent.parent


@dataclass(frozen=True)
class LoadedTask:
    """A task as one load read it (§5.4): the `Task`, and **every part that load read**, a part's
    own parts among them, each name to its `part_version`, for the run record and the index.
    `cli._load_task` returns the task alone, for every caller that needs nothing more."""

    task: Task
    parts: dict[str, str]


class PartFailed(ImportError):
    """**A part that did not load** (Review Focus 4): it raised as it ran, its file is not there or
    will not compile, its name breaks the rule, or it and another import each other. One sentence,
    `"part <name> did not load: <Type>: <message>"`, naming the innermost part that failed; a part
    whose own part failed passes that failure on unchanged. An `ImportError`, as the import that met
    it would raise; the loaders turn it into a `SystemExit` naming the file loaded."""

    def __init__(self, part: str, cause: BaseException) -> None:
        super().__init__(f"part {part} did not load: {type(cause).__name__}: {cause}")
        self.part = part
        self.cause = cause


def scoped_import(root: Path, loaded: dict) -> Callable:
    """**An `__import__` for one load's module builtins** (§5.4): `parts` and `parts.<name>` resolve
    to `<root>/parts/<name>.py`, the name held to the rule first; each part is compiled from its
    source by `cli._from_source` (unchanged) into a fresh module once per load and shared within it,
    and **never put in `sys.modules`**, nor anything written to disk. A part's own imports go
    through the same function, so two parts importing each other is an `ImportError` naming both
    rather than a half-built module. Every other import is the interpreter's (`builtins.__import__`),
    the standard library's and `wl_xcon`'s alike. As each part finishes loading, `loaded` gains its
    name and its `part_version`.

    One function is one load: a new load makes a new one, and reads every part afresh."""
    from wl_xcon import cli

    folder = Path(root) / "parts"
    package = types.ModuleType("parts", "The parts one load read (wl_xcon.library.scoped_import).")
    modules: dict[str, types.ModuleType] = {}
    loading: list[str] = []

    def part(name: str) -> types.ModuleType:
        if name in modules:
            return modules[name]
        if name in loading:
            chain = " imports ".join([*loading[loading.index(name):], name])
            raise ImportError(f"parts {loading[-1]} and {name} import each other ({chain})")
        loading.append(name)
        try:
            if _breaks_name_rule(name):
                raise ImportError(f"{name!r} breaks the name rule for a part's file: {_RULE}")
            path = folder / f"{name}.py"
            if not path.is_file():
                raise ModuleNotFoundError(f"the library has no {path}")
            version = part_version(path)
            module, code = cli._from_source(path)
            namespace = vars(module)
            namespace["__builtins__"] = scoped
            exec(code, namespace)
        except PartFailed:
            raise
        except (Exception, SystemExit) as broken:
            raise PartFailed(name, broken) from broken
        finally:
            loading.pop()
        modules[name] = module
        setattr(package, name, module)
        loaded[name] = version
        return module

    def scoped_import_(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
        if level != 0 or (name != "parts" and not name.startswith("parts.")):
            return builtins.__import__(name, globals, locals, fromlist, level)
        if name == "parts":
            for each in fromlist or ():
                if each != "*":
                    part(each)
            return package
        module = part(name[len("parts."):])
        return module if fromlist else package

    scoped = {**vars(builtins), "__import__": scoped_import_}
    return scoped_import_


def _scoped_builtins(root: Path, loaded: dict) -> dict:
    """The builtins a file loaded from the library runs with: the interpreter's, with this load's
    `scoped_import` as `__import__`."""
    return {**vars(builtins), "__import__": scoped_import(root, loaded)}


def run_scoped(path: Path, root: Path, loaded: dict) -> dict:
    """Run `path`, compiled from its source by `cli._from_source`, with `scoped_import` of `root`
    as its import, and return its namespace. A part that does not load raises `PartFailed`;
    whatever else the file raises is raised unchanged, for the caller to say."""
    from wl_xcon import cli

    module, code = cli._from_source(path)
    namespace = vars(module)
    namespace["__builtins__"] = _scoped_builtins(root, loaded)
    exec(code, namespace)
    return namespace


class _Unread(Exception):
    """Why a library file was not read, in words that follow its file's name."""


def _namespace(path: Path, root: Path) -> dict:
    """`path`'s namespace, run as `run_scoped` runs it, or `_Unread` saying why not."""
    if not path.is_file():
        raise _Unread("no such file")
    try:
        return run_scoped(path, root, {})
    except PartFailed as failed:
        raise _Unread(str(failed)) from failed
    except (Exception, SystemExit) as broken:
        raise _Unread(f"it did not load: {type(broken).__name__}: {broken}") from broken


def _one(namespace: dict, kind: type, what: str) -> object:
    found = [value for value in namespace.values() if isinstance(value, kind)]
    if len(found) != 1:
        raise _Unread(f"it defines {len(found)} {what}s; a {what}'s file defines exactly one "
                      f"{kind.__name__}")
    return found[0]


def load_paradigm(path: Path) -> Paradigm:
    """**A paradigm's file** (§5.4), `paradigms/<name>.py`: exactly one `Paradigm`, whose name is
    the file's stem, so a task's `home` finds its file by name. Refused with one sentence,
    `"<file>: <why>"`, as a `SystemExit`."""
    path = Path(path)
    try:
        paradigm = _one(_namespace(path, path.resolve().parent.parent), Paradigm, "paradigm")
        if paradigm.name != path.stem:
            raise _Unread(f"it declares the name {paradigm.name!r}; a paradigm's name is its "
                          f"file's stem, {path.stem!r}")
    except _Unread as why:
        raise SystemExit(f"{path}: {why}") from why
    return paradigm  # type: ignore[return-value]


def _config(root: Path, task_name: str, config_name: str) -> Config:
    """`load_config`'s read of a config whose names hold to the rule, or `_Unread`."""
    path = Path(root) / "tasks" / task_name / f"{config_name}.py"
    config = _one(_namespace(path, root), Config, "config")
    if config.name != config_name:
        raise _Unread(f"it declares the name {config.name!r}; a config's name is its file's "
                      f"stem, {config_name!r}")
    if config.task != task_name:
        raise _Unread(f"it belongs to the task {config.task!r}, not {task_name!r}, whose folder "
                      f"it is in")
    return config  # type: ignore[return-value]


def _refuse_names(task_name: object, config_name: object) -> None:
    for what, name in (("task", task_name), ("config", config_name)):
        if _breaks_name_rule(name):
            raise SystemExit(f"the {what} name {name!r} breaks the name rule: {_RULE}")


def load_config(root: Path, task_name: str, config_name: str) -> Config:
    """**A config** (§5.4), `<root>/tasks/<task name>/<config name>.py`: **both names are held to
    the rule before any path is built**, so a name sent over the wire never reaches another folder;
    then exactly one `Config`, named as its file's stem, belonging to `task_name`. Refused with one
    sentence as a `SystemExit`: a name's, or `"tasks/<task>/<config>.py: <why>"`. Whether the task
    declares what the config sets is `offered_configs`'."""
    _refuse_names(task_name, config_name)
    try:
        return _config(root, task_name, config_name)
    except _Unread as why:
        raise SystemExit(f"tasks/{task_name}/{config_name}.py: {why}") from why


def load_designing(root: Path) -> tuple[Designing, ...]:
    """**What the library is designing** (§5.2): `<root>/designing.py`'s `DESIGNING`, a tuple of
    `Designing` entries, or `()` when there is no such file. Refused with one sentence,
    `"designing.py: <why>"`, as a `SystemExit`."""
    path = Path(root) / "designing.py"
    if not path.exists():
        return ()
    try:
        namespace = _namespace(path, root)
        if "DESIGNING" not in namespace:
            raise _Unread("it defines no DESIGNING, the tuple of what is being designed")
        found = namespace["DESIGNING"]
        if not isinstance(found, tuple):
            raise _Unread(f"its DESIGNING is a {type(found).__name__}, not a tuple of Designing "
                          f"entries")
        for entry in found:
            if not isinstance(entry, Designing):
                raise _Unread(f"its DESIGNING holds {entry!r}, which is not a Designing entry")
    except _Unread as why:
        raise SystemExit(f"designing.py: {why}") from why
    return found


def offered_configs(root: Path, task: Task, ceilings=frozenset()
                    ) -> tuple[tuple[Config, ...], tuple[str, ...]]:
    """**The configs a rig offers for `task`, and why each other one is not** (the plan's
    Ruling 5): every `<root>/tasks/<task.name>/*.py`, sorted. Offered: those that load as
    `load_config` loads them (named as their file, belonging to the task, nothing bounded) and set
    only settings among `task.params`, none of them among `ceilings` (the session's
    `spec.bounds.ceilings`: the PI's "bounded or welfare-capped"). Each other is one line,
    `"tasks/<task>/<file>: <why>"`. A task declaring no name, or with no folder, has none.

    **The one rule for the offer and the start**: a start naming a config is refused exactly when
    the config would have been left out here. Read at a pre-flight or a start, never cached."""
    folder = Path(root) / "tasks" / task.name
    if not task.name or not folder.is_dir():
        return (), ()
    settings = {param.name for param in task.params}
    offered: list[Config] = []
    unread: list[str] = []
    for path in sorted(folder.glob("*.py")):
        try:
            if _breaks_name_rule(path.stem):
                raise _Unread(f"the config name {path.stem!r} breaks the name rule: {_RULE}")
            config = _config(root, task.name, path.stem)
            unknown = sorted(key for key in config.settings if key not in settings)
            if unknown:
                raise _Unread(f"it sets {', '.join(map(repr, unknown))}, which the task "
                              f"{task.name!r} does not declare as a setting")
            capped = sorted(key for key in config.settings if key in ceilings)
            if capped:
                raise _Unread(f"it sets {', '.join(map(repr, capped))}, which this session's "
                              f"bounds cap; a config never sets a capped setting")
        except _Unread as why:
            unread.append(f"tasks/{task.name}/{path.name}: {why}")
            continue
        offered.append(config)
    return tuple(offered), tuple(unread)
