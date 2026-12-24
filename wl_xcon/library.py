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

**The index** (§5.5): `describe` reads the whole library into `tasks/index.json`'s shape, which
wl.works reads, and `index_text` writes it byte-exact (sorted keys, lists sorted by name, no
timestamp, no path on this machine). Citation keys resolve from the lab's reference library
(`read_bib`, `cited`), each with its entry's raw BibTeX; what cannot be described is left out and
said as one line, never raised, a file that did not load in the index's `leftOut`, its earlier
entry carried so a load failure retires no name.

**The checks** (§5.6): `check_index`, which `wlx describe --check` runs in wl-xtasks' CI, fails the
library on eight checks, one line per failure led by its check's number and naming the file.

Between runs, at load, at a pre-flight, at a run's start or end, or once per housekeeping pass;
never in a frame or a trial. **Not welfare-critical**: nothing here reaches reward, the session's
clocks or stimulation; a config's refusal of a bounded setting keeps a config away from them, and
`offered_configs` leaves out a config naming one of the session's capped settings (the rig calls it
for a pre-flight, `Service._start_offers`, and a start, `Service._start_from_config`).
"""

from __future__ import annotations

import ast
import builtins
import copy
import hashlib
import json
import math
import re
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from wl_xcon.declarations import BOUNDED
from wl_xcon.link import TEXT_LIMIT
from wl_xcon.task import NAME_MAX, NAME_MIN, NAME_RULE, Task, _breaks_name_rule, _text_tuple

__all__ = [
    "INDEX_PATH", "INDEX_SCHEMA", "LEVELS", "NAME_MAX", "NAME_MIN", "NAME_RULE",
    "PROVISIONAL_ALLOCATION", "BibMalformed", "Config", "Declared", "Designing", "LoadedTask",
    "Paradigm", "PartFailed", "check_index", "cited", "config_for_start", "config_version",
    "declared", "describe", "index_text", "library_root", "load_config", "load_designing",
    "load_paradigm", "normalise", "offered_configs", "offered_title", "paradigm_version",
    "paradigm_versions", "part_version", "read_bib", "resolved_reference", "rig_findings",
    "run_scoped", "scoped_import", "valid_name", "write_index",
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


def offered_title(path: Path) -> tuple[str, str, str]:
    """**An offered task file as the console's picker names it** (the plan's Ruling 3; §5.8):
    `(file name, declared name, title)`, read with the parser (`declared`), `""` for a name or a
    title the file does not declare as a literal, and for a name breaking the rule, which no load
    accepts. Never raises, never cached here: `Service._titles` keeps each while its file's
    stamp stands."""
    found = declared(path)
    name = found.name if found.name is not None and valid_name(found.name) else ""
    return Path(path).name, name, found.title or ""


# --- loading (§5.4) ---------------------------------------------------------------------------

def library_root(task_path: Path) -> Path:
    """The library a task file belongs to (§5.4): the folder above its `tasks/` folder, after
    resolving links, where `parts/`, `paradigms/` and `designing.py` sit. wl-xcon's own `tasks/`
    fixtures have none of them and import no part."""
    return Path(task_path).resolve().parent.parent


def file_stamp(path: Path) -> tuple | None:
    """A file as a cache sees it changed: its size and time of change, or `None` where it is not."""
    try:
        found = Path(path).stat()
    except OSError:
        return None
    return (found.st_size, found.st_mtime_ns)


def library_stamp(task_path: Path) -> tuple:
    """**Everything beside `task_path` its pre-flight reads, as a cache sees it changed**: the path
    and `file_stamp` of each `*.py` in its own folder (the neighbors `rig_findings` judges its name
    and code against), in its library's `tasks/<name>/` folders (its configs), in `paradigms/`, and
    in `parts/`, and of everything under `stimuli/`, whatever its kind (a task or part loads its
    color sets there) -- whichever task reads them, so a neighbor's change takes a pre-flight again
    that may not have needed it, and never leaves a stale one standing. Stamps alone: nothing is opened.
    Read between trials (the kiosk page's kept pre-flights, `kiosk.Kiosk._preview`)."""
    task_path = Path(task_path)
    root = library_root(task_path)
    files = {*task_path.parent.glob("*.py"), *(root / "tasks").glob("*/*.py"),
             *(root / "paradigms").glob("*.py"), *(root / "parts").glob("*.py"),
             *(root / "stimuli").rglob("*")}
    return tuple((str(path), file_stamp(path)) for path in sorted(files))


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


def _past_hard_limit(key: str, value: float, task_name: str, low, high) -> str:
    """**A config's value past its setting's limit, said as the hard limit it is** (Review Focus 1;
    the controller's rulings of Task 3 and of the whole-build review's I3): every declared bound is
    a hard limit (the PI, 2026-11-16; `check.PAST_LIMIT`), a typed value's too, so a config holding
    one is not offered. The offer, the start's refusal and `describe --check`'s check 4 say it in
    these words."""
    return (f"it sets {key!r} to {value:g}, past the hard limit the task {task_name!r} declares "
            f"for it ({'no least' if low is None else f'{low:g}'} to "
            f"{'no most' if high is None else f'{high:g}'}); a setting's limits are hard, so "
            f"{value:g} typed for it is refused at the start too, and a config holding it is not "
            f"offered")


def _value_unread(task_name: str, param, key: str, value: object) -> str | None:
    """**Why one of a config's values is not offered**, or `None` (the plan's Ruling 5; the
    whole-build review's Minor 3): **as the pre-flight's starting values item judges it**
    (`preflight.values`) -- a value none of a categorical setting's choices, a word where the
    setting takes a number, a fraction where it takes a whole number -- **and past the setting's
    hard limit** (`_past_hard_limit`), so a config is left out exactly when a start from it would
    be refused. A value the comparison cannot be made with is not offered either."""
    refused = ("; the pre-flight's starting values item refuses it at the start, so it is not "
               "offered")
    try:
        if param.choices:
            if value not in param.choices:
                return (f"it sets {key!r} to {value!r}, which is none of the choices the task "
                        f"{task_name!r} offers for it{refused}")
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return (f"it sets {key!r} to {value!r}, a word, where the task {task_name!r} takes "
                    f"a number for it{refused}")
        if param.whole and not float(value).is_integer():
            return (f"it sets {key!r} to {value:g}, where the task {task_name!r} takes a whole "
                    f"number for it{refused}")
        low, high = _bound(param.low), _bound(param.high)
        if low is not None and value < low or high is not None and value > high:
            return _past_hard_limit(key, value, task_name, low, high)
    except Exception as broken:  # noqa: BLE001 -- a task's declarations are code's output
        return (f"its {key!r} could not be judged against the task's declaration: "
                f"{type(broken).__name__}: {broken}")
    return None


def _offered(root: Path, task: Task, config_name: str, ceilings) -> Config:
    """**The one rule** (the plan's Ruling 5) for one config of `task`, named by its file's stem:
    the `Config`, or `_Unread` saying why the rig neither offers it nor starts a run from it."""
    if _breaks_name_rule(config_name):
        raise _Unread(f"the config name {config_name!r} breaks the name rule: {_RULE}")
    config = _config(root, task.name, config_name)
    declared_ = {param.name: param for param in task.params}
    unknown = sorted(key for key in config.settings if key not in declared_)
    if unknown:
        raise _Unread(f"it sets {', '.join(map(repr, unknown))}, which the task {task.name!r} "
                      f"does not declare as a setting")
    capped = sorted(key for key in config.settings if key in ceilings)
    if capped:
        raise _Unread(f"it sets {', '.join(map(repr, capped))}, which this session's bounds "
                      f"cap; a config never sets a capped setting")
    for key, value in config.settings.items():
        why = _value_unread(task.name, declared_[key], key, value)
        if why is not None:
            raise _Unread(why)
    return config


def offered_configs(root: Path, task: Task, ceilings=frozenset()
                    ) -> tuple[tuple[Config, ...], tuple[str, ...]]:
    """**The configs a rig offers for `task`, and why each other one is not** (the plan's
    Ruling 5): every `<root>/tasks/<task.name>/*.py`, sorted. Offered: those that load as
    `load_config` loads them (named as their file, belonging to the task, nothing bounded) and set
    only settings among `task.params`, none of them among `ceilings` (the session's
    `spec.bounds.ceilings`: the PI's "bounded or welfare-capped"), each value one the pre-flight's
    starting values item takes and each number within its setting's hard limit (`_value_unread`;
    Review Focus 1). Each other is one line,
    `"tasks/<task>/<file>: <why>"`. A task declaring no name, or with no folder, has none.

    **The one rule for the offer and the start** (`config_for_start`): a start naming a config is
    refused exactly when the config would have been left out here. Read at a pre-flight or a
    start, never cached."""
    folder = Path(root) / "tasks" / task.name
    if not task.name or not folder.is_dir():
        return (), ()
    offered: list[Config] = []
    unread: list[str] = []
    for path in sorted(folder.glob("*.py")):
        try:
            offered.append(_offered(root, task, path.stem, ceilings))
        except _Unread as why:
            unread.append(f"tasks/{task.name}/{path.name}: {why}")
    return tuple(offered), tuple(unread)


def config_for_start(root: Path, task: Task, config_name: str, ceilings=frozenset()) -> Config:
    """**The config a start names, by `offered_configs`' rule** (the plan's Ruling 5; §3.6, §5.8):
    the `Config`, or one sentence as a `SystemExit` -- the line the offer would have left it out
    with, `"tasks/<task>/<config>.py: <why>"`; for a task declaring no name, that it has no
    configs. **Both names are held to the rule before a path is built.** Read at a start, before
    `Service._start`, never cached."""
    if not task.name:
        raise SystemExit(f"the task declares no name, so it has no configs, and {config_name!r} "
                         f"is none of them")
    _refuse_names(task.name, config_name)
    try:
        return _offered(root, task, config_name, ceilings)
    except _Unread as why:
        raise SystemExit(f"tasks/{task.name}/{config_name}.py: {why}") from why


def _same_names(names: dict[str, str]) -> dict[str, list[str]]:
    """`names`, each file to the name it declares, grouped by the name as wl.works compares it,
    only the groups of two files or more."""
    grouped: dict[str, list[str]] = {}
    for file, name in names.items():
        grouped.setdefault(normalise(name), []).append(file)
    return {key: files for key, files in grouped.items() if len(files) > 1}


def rig_findings(path: Path, loaded: LoadedTask) -> tuple[list[str], list]:
    """**What the rig says of a task among its library** (§3.6, §5.7; the plan's Ruling 4): the
    refusals the pre-flight's task checks item fails with and `Session.run` refuses with, and the
    warnings that join the run's warnings item. Read at a pre-flight or a run's start, never in a
    trial; nothing is cached.

    **Refused, one sentence each -- the rig's only refusals of a name** (the PI, 2026-11-20, "the
    rig refuses a duplicate"):
    - **a duplicate task name**: the loaded task's declared name (authoritative for the file
      run) equal, as wl.works compares names (`normalise`), to the name another `*.py` beside it
      declares, read with the parser (`declared`) and **never run** (spec §5.2, §5.7: a manual
      reward or a Stop waits on this thread), naming both files. A file declaring nothing -- no
      `Task(...)` call, a `name` that is not a literal, as wl-xcon's own `rig.py`,
      `allocation.py` and bounds files -- and a name that breaks the rule, which no task can load
      under, are passed over. A task named other than by its literal -- built in a helper, or a
      literal call replaced after it -- is CI's to refuse (`leftOut` and check 2; the whole-build
      review's I1 and the re-review's ruling), never the rig's.
    - **a duplicate config name**: two `<library>/tasks/<name>/*.py` whose stems, each holding to
      the rule (a config's name is its file's stem, `load_config`), are one name as wl.works
      compares them, naming both files. A stem that breaks the rule is no config's name:
      `offered_configs` leaves it out with its line.

    **Warned, `findings.Finding`s accepted in every kind, never a refusal** (the design's calls):
    - `check.TASK_CODE_SHARED`: another file beside it declaring the task's code, naming both;
      a task declaring no code (0) shares none.
    - `check.PARADIGM_UNREAD`: its home or an also-in paradigm whose `paradigms/<name>.py`
      `load_paradigm` cannot read, naming the paradigm and why.

    **An undeclared name is nothing** (§5.7's call): a task declaring no name runs as today,
    recorded by its file stem, and is neither warned nor compared."""
    from wl_xcon.check import PARADIGM_UNREAD, TASK_CODE_SHARED
    from wl_xcon.findings import SESSION_KINDS, Finding

    path = Path(path)
    task = loaded.task
    refusals: list[str] = []
    warnings: list[Finding] = []
    others = [(other, declared(other)) for other in sorted(path.parent.glob("*.py"))
              if other.name != path.name]
    gone = "so the run is refused until one of the two files is removed"
    if task.name:
        for other, said in others:
            if said.name is None or not valid_name(said.name):
                continue
            if normalise(said.name) == normalise(task.name):
                how = (f"both declare the task name {task.name!r}" if said.name == task.name
                       else f"declare the task names {task.name!r} and {said.name!r}, one name "
                            f"as wl.works compares names ({normalise(task.name)!r})")
                refusals.append(f"{path.name} and {other.name} {how}; two tasks never share a "
                                f"name, {gone}")
    if task.code:
        warnings += [Finding(TASK_CODE_SHARED, (
            f"{path.name} and {other.name} both declare the task code {task.code}, so the "
            f"neural stream's RUN_START and BLOCK_START cannot tell their runs apart; the run "
            f"record names which task ran"), blocking=False, accepted_in=SESSION_KINDS)
            for other, said in others if said.code == task.code]
    root = library_root(path)
    folder = root / "tasks" / task.name
    if task.name and folder.is_dir():
        stems = {config.name: config.stem for config in sorted(folder.glob("*.py"))
                 if valid_name(config.stem)}
        for key, files in sorted(_same_names(stems).items()):
            refusals.append(
                f"the configs {', '.join(files[:-1])} and {files[-1]} in tasks/{task.name}/ are "
                f"one name as wl.works compares names ({key!r}); two configs of a task never "
                f"share a name, "
                + (gone if len(files) == 2 else "so the run is refused until one file is left"))
    for role, name in (("home", task.home), *(("also-in", each) for each in task.also_in)):
        if not name:
            continue
        file = root / "paradigms" / f"{name}.py"
        try:
            load_paradigm(file)
        except SystemExit as unread:
            why = str(unread.code)
            why = why[len(f"{file}: "):] if why.startswith(f"{file}: ") else why
            warnings.append(Finding(PARADIGM_UNREAD, (
                f"the task's {role} paradigm {name!r} could not be read from "
                f"paradigms/{name}.py: {why}; the run goes on without it"),
                blocking=False, accepted_in=SESSION_KINDS))
    return refusals, warnings


def paradigm_versions(path: Path, task: Task) -> dict[str, str | None]:
    """**The version of each paradigm `task` declares, for its run's record** (§5.9): its home and
    each also-in, by name, each `paradigm_version` of `<library>/paradigms/<name>.py` as
    `load_paradigm` reads it now, at the run's start, and `None` where it cannot be read (the
    run's `paradigm-unread` warning says why, `rig_findings`). `{}` for a task declaring none.
    Read at a run's start, never in a trial; nothing is cached."""
    root = library_root(path)
    versions: dict[str, str | None] = {}
    for name in (task.home, *task.also_in):
        if not name:
            continue
        try:
            versions[name] = paradigm_version(load_paradigm(root / "paradigms" / f"{name}.py"))
        except SystemExit:
            versions[name] = None
    return versions


# --- the reference library (§5.5) -------------------------------------------------------------
#
# `docs/references/library.bib`'s format, restated from `tools/check_references.py` (which is a
# tool, not a module `wl_xcon` can import) and held to it by
# `test_the_bib_reader_matches_check_references`: the subset of BibTeX this lab writes.

#: `@type{key,` alone on its line.
_ENTRY_START = re.compile(r"^@(?P<type>[A-Za-z]+)\{(?P<key>[^,\s{}]+),[ \t]*$")
#: `<indent>field = {value},` on one line; the trailing comma optional.
_FIELD = re.compile(r"^[ \t]+(?P<name>[a-z][a-z0-9_-]*)[ \t]*=[ \t]*\{(?P<value>.*)\},?[ \t]*$")
#: The one unbraced value: `month` as one of BibTeX's twelve month macros.
_MONTH = re.compile(
    r"^[ \t]+(?P<name>month)[ \t]*=[ \t]*"
    r"(?P<value>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec),?[ \t]*$"
)


class BibMalformed(ValueError):
    """A line of the reference library the subset does not allow, or a key given twice. The
    message starts with its line number."""


def _balanced(value: str) -> bool:
    depth = 0
    for char in value:
        depth += {"{": 1, "}": -1}.get(char, 0)
        if depth < 0:
            return False
    return depth == 0


def read_bib(path: Path) -> dict[str, dict]:
    """**The reference library** (§5.5), read as `tools/check_references.py`'s `parse` reads it:
    each key to `{"type", "fields", "raw"}`, `type` lowercased, `fields` each field's text as
    written, and **`raw` the entry's own text**, from its `@type{key,` line through the `}` that
    closes it, joined by newlines with none after, which `describe` publishes as a reference's
    `bibtex` (wl.works' ask (1), 2026-12-03: its Download needs the type, volume and pages the
    resolved fields leave out). Refused, as that parser refuses, with `BibMalformed` naming the
    first line that is not the subset, and also a key given twice, which a citation could not
    choose between."""
    entries: dict[str, dict] = {}
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    current: tuple[str, str, dict[str, str], int] | None = None
    for number, line in enumerate(lines, start=1):
        if current is None:
            if not line.strip():
                continue
            start = _ENTRY_START.match(line)
            if not start:
                raise BibMalformed(
                    f"line {number}: expected `@type{{key,` or a blank line, got {line!r}"
                )
            if start["key"] in entries:
                raise BibMalformed(f"line {number}: the key {start['key']!r} twice")
            current = (start["type"].lower(), start["key"], {}, number)
            continue
        if line.strip() == "}":
            kind, key, fields, first = current
            entries[key] = {"type": kind, "fields": fields,
                            "raw": "\n".join(lines[first - 1:number])}
            current = None
            continue
        found = _FIELD.match(line) or _MONTH.match(line)
        if not found:
            raise BibMalformed(
                f"line {number}: expected `field = {{value}},` or `}}`, got {line!r}"
            )
        if not _balanced(found["value"]):
            raise BibMalformed(f"line {number}: unbalanced braces in {found['name']!r}")
        if found["name"] in current[2]:
            raise BibMalformed(
                f"line {number}: {found['name']!r} given twice in {current[1]!r}"
            )
        current[2][found["name"]] = found["value"]
    if current is not None:
        raise BibMalformed(f"line {current[3]}: entry {current[1]!r} is never closed with `}}`")
    return entries


#: Where an entry's venue is, the first of these it gives: a journal; a book's title, for a
#: chapter or a paper in proceedings; a report's institution; a publisher; how a web page or a
#: standard was published.
_VENUES = ("journal", "booktitle", "institution", "publisher", "howpublished")


def _authors(text: str) -> list[str]:
    """BibTeX's names, split at each ` and ` outside braces, each as the library writes it: a
    corporate author in braces (`{CIE}`) is one name, braces kept."""
    names: list[str] = []
    depth, start = 0, 0
    for at, char in enumerate(text):
        depth += {"{": 1, "}": -1}.get(char, 0)
        if depth == 0 and text.startswith(" and ", at):
            names.append(text[start:at])
            start = at + len(" and ")
    names.append(text[start:])
    return [name.strip() for name in names if name.strip()]


def resolved_reference(key: str, entry: dict) -> dict:
    """**One cited key as the index writes it** (§5.5; wl.works' ask (1), 2026-12-03): `key`;
    `authors`, each name as written; `year`, `title` and `venue` (`_VENUES`'s first) as the
    library writes them, LaTeX braces and accents kept; `doi` only when the entry has one; and
    `bibtex`, the entry's own text (`read_bib`'s `raw`)."""
    fields = entry["fields"]
    reference = {
        "key": key,
        "authors": _authors(fields.get("author", "")),
        "year": fields.get("year", ""),
        "title": fields.get("title", ""),
        "venue": next((fields[name] for name in _VENUES if fields.get(name)), ""),
        "bibtex": entry["raw"],
    }
    if fields.get("doi"):
        reference["doi"] = fields["doi"]
    return reference


# --- citations (§5.5) -------------------------------------------------------------------------
#
# Pandoc's citations, read as `tests/test_references.py`'s `citations` reads the lab's documents
# (ADR-0010), and held to it by `test_citations_are_read_as_test_references_reads_them`: a key in
# brackets at any depth (`[@key]`, `[see @a; @b, p. 3]`), Pandoc's author-in-text form and anything
# shaped like this library's keys outside them, the braced form anywhere; never in code.

_CODE_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)\1(?!`)", re.DOTALL)
_TOKENS = re.compile(r"\[|\]|\n[ \t]*\n|@")
_PANDOC_KEY = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_]|[:.#$%&+?<>~/-](?=[A-Za-z0-9_]))*")
_LIBRARY_SHAPED = re.compile(r"[a-z0-9]+[0-9]{4}[a-z]+(?![A-Za-z0-9_])")
_BRACED_KEY = re.compile(r"\{([^{}\s]*)\}")


def _prose(text: str) -> str:
    """`text` with fenced code blocks and code spans blanked, newlines kept."""
    lines, fence = [], None
    for line in text.split("\n"):
        opening = _CODE_FENCE.match(line)
        if fence is None and opening:
            fence = opening[1]
            lines.append("")
        elif fence is not None:
            closing = line.strip()
            if closing and set(closing) == {fence[0]} and len(closing) >= len(fence):
                fence = None
            lines.append("")
        else:
            lines.append(line)
    return _CODE_SPAN.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), "\n".join(lines))


def cited(text: str) -> list[str]:
    """**Every citation key in `text`'s prose, in first-cited order, each once** (§5.5): what a
    task's docstring, a paradigm's text or a config's purpose and docstring cite. Read as the lab's
    documents are read (`tests/test_references.py`'s `citations`)."""
    text = _prose(text)
    found: list[str] = []
    depth = 0
    for token in _TOKENS.finditer(text):
        if token[0] == "[":
            depth += 1
        elif token[0] == "]":
            depth = max(0, depth - 1)
        elif token[0] != "@":
            depth = 0
        else:
            at = token.start()
            start = at - 1 if depth and at and text[at - 1] == "-" else at
            before = text[start - 1] if start else " "
            in_word = before.isalnum() or before in "_.@"
            if depth:
                starts_word = not in_word
                bare = starts_word and _PANDOC_KEY.match(text, at + 1) or None
            else:
                bare = None if in_word else _LIBRARY_SHAPED.match(text, at + 1)
            braced = None if in_word else _BRACED_KEY.match(text, at + 1)
            key = (braced[1] if braced and (not depth or starts_word)
                   else bare[0] if bare else None)
            if key is not None and key not in found:
                found.append(key)
    return found


# --- the index (§5.5) -------------------------------------------------------------------------

#: The index's first published shape; wl.works publishes its JSON Schema (task-pages spec §2).
INDEX_SCHEMA = 1
#: Where `wlx describe` writes the index, under the library's root.
INDEX_PATH = Path("tasks") / "index.json"
#: `allocation` when none is given: the provisional one, `codes.PROVISIONAL`, as `wlx review`'s.
PROVISIONAL_ALLOCATION = "provisional"


class _Problems:
    """What `describe` met and left out, each one line led by the file it concerns."""

    def __init__(self, bib: dict[str, dict]) -> None:
        self.bib = bib
        self.lines: list[str] = []
        #: Each file that did not load, to its line: the index's `leftOut`.
        self.left_out: dict[str, str] = {}

    def left(self, file: str, line: str) -> None:
        """`file` did not load, for the reason `line` says: left out of the index, and said."""
        self.left_out[file] = line
        self.lines.append(line)

    def references(self, file: str, texts: list[tuple[str, str]]) -> list[dict]:
        """The references `texts` (each a field's name and its text) cite, resolved, sorted by
        key; a key the library does not hold is left out and is one line, naming `file`, the
        field and the key."""
        keys: list[str] = []
        for where, text in texts:
            for key in cited(text):
                if key not in self.bib:
                    self.lines.append(f"{file}: its {where} cites @{key}, which the reference "
                                      f"library does not hold")
                elif key not in keys:
                    keys.append(key)
        return [resolved_reference(key, self.bib[key]) for key in sorted(keys)]


def _documents(documents: tuple[str, ...]) -> list[dict]:
    """Each `"<repository>:<path>"` as `{repository, path}`, split on its first colon."""
    return [dict(zip(("repository", "path"), document.split(":", 1))) for document in documents]


def _docstring(path: Path) -> str:
    """The module docstring of `path`, read by the parser (never run), cleaned as `inspect`
    cleans one; `""` where it has none."""
    return ast.get_docstring(ast.parse(Path(path).read_bytes(), filename=str(path))) or ""


def _summary_and_description(docstring: str) -> tuple[str, str]:
    """A task's `summary`, its docstring's first paragraph on one line, and its `description`, the
    paragraphs after it as written (wl.works' task-pages spec §2: the summary is the docstring's
    first line, a line which the lab's docstrings wrap)."""
    first, *after = re.split(r"\n[ \t]*\n", docstring, maxsplit=1)
    rest = after[0] if after else ""
    summary = " ".join(line.strip() for line in first.splitlines() if line.strip())
    return summary, re.sub(r"^(?:[ \t]*\n)+", "", rest).rstrip()


def _record_form(value: object) -> object:
    """A setting's start or choice as the record writes it (`record._written`): a number or a
    word as itself, a polar position or an appearance as plain data."""
    from wl_xcon.record import _written

    return json.loads(json.dumps(value, default=_written, sort_keys=True, ensure_ascii=True))


def _bound(value: object) -> object:
    """A setting's bound as a finite number, or `None` where it has none (or none JSON holds)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:
        return None


def _settings(task: Task) -> list[dict]:
    """Each of the task's settings (`Task.params`, its own order, the console's): name, plain name
    (`label`), help, unit, start, and its range or its choices."""
    return [{"name": param.name, "label": param.label, "help": param.help, "unit": param.unit,
             "start": _record_form(param.start), "low": _bound(param.low),
             "high": _bound(param.high), "choices": [_record_form(c) for c in param.choices]}
            for param in task.params]


def _event_codes(task: Task, names: dict) -> list[dict]:
    """Each code the task strobes (a `Mark`), with its event's name in the allocation (`""` where
    it gives none) and each structure and state that strobes it, once each, by code."""
    from wl_xcon.task import Mark, actions_of

    found = {(action.code, name, state)
             for name, structure in task.structures.items()
             for state, action in actions_of(structure) if isinstance(action, Mark)}
    return [{"code": code, "name": names.get(code, "") if isinstance(names.get(code), str) else "",
             "structure": structure, "state": state}
            for code, structure, state in sorted(found)]


def _structure(task: Task) -> dict:
    """The task's structures, its default named: each one's start and its states in declared
    order, each state's transitions in the order they are tried, each said as the review says its
    guard (`review._guard_label`) and going `to` a state or ending in an `outcome`."""
    from wl_xcon.review import _guard_label
    from wl_xcon.task import Outcome

    def transition(edge) -> dict:
        said = {"when": _guard_label(edge.guard)}
        if isinstance(edge.to, Outcome):
            said["outcome"] = edge.to.value
        else:
            said["to"] = edge.to
        return said

    return {"default": task.default, "structures": {
        name: {"start": trial.start, "states": [
            {"name": state.name, "unbounded": state.unbounded,
             "transitions": [transition(edge) for edge in state.go]}
            for state in trial.states]}
        for name, trial in task.structures.items()}}


def _allocation(path: Path | None) -> tuple[object, str]:
    """The allocation `wlx review` would load from `path`, and its name in the index: `provisional`
    when none is given, else `"sha256:"` and the hex digest of what it allocates (each task event's
    code and name, each outcome's marker), so a copy at another path is the same allocation and a
    change to it is not."""
    from wl_xcon import cli
    from wl_xcon.declarations import canonical

    allocation = cli._load_allocation(path)
    if path is None:
        return allocation, PROVISIONAL_ALLOCATION
    outcomes = sorted(([canonical(outcome), marker] for outcome, marker
                       in allocation.outcomes.items()), key=lambda pair: json.dumps(pair))
    return allocation, _sha256({"task_events": {str(code): name for code, name
                                                in allocation.task_events.items()},
                                "outcomes": outcomes})


def _is_task_file(path: Path) -> bool:
    """Whether `path` makes a module-level `Task(...)` call (the plan's Ruling 4): `tasks/` may hold
    files that are no task. Raises `SyntaxError` for a file that does not parse."""
    return bool(_module_level_calls(ast.parse(path.read_bytes(), filename=str(path)), "Task"))


#: **A task the parser cannot read** (the whole-build review's I1), as `leftOut` says it.
NOT_A_LITERAL_CALL = "its Task(...) is not a literal call at module level"


def _no_call(root: Path, path: Path, file: str, problems: _Problems) -> None:
    """**A `tasks/*.py` making no `Task(...)` call in its own statements** (the plan's Ruling 4;
    the whole-build review's I1): loaded, as every library file is, so a task built another way --
    in a helper, a part's builder -- is never passed over as a file that is no task. One that loads
    as no task is passed over (wl-xcon's own `rig.py`, an allocation); one that loads as a task, or
    does not load, is one `leftOut` line, which check 2 (or 8) fails."""
    try:
        namespace = _namespace(path, root)
    except _Unread as why:
        problems.left(file, _said(SystemExit(f"it makes no Task(...) call at module level, and "
                                             f"{why}"), path, file))
        return
    names = [value.name for value in namespace.values() if isinstance(value, Task)]
    if names:
        problems.left(file, (
            f"{file}: {NOT_A_LITERAL_CALL}: it loads as the task "
            f"{', '.join(repr(name) for name in names)}, and the rig and CI read a task's name, "
            f"title and code with the parser, never running the file, so a task file declares "
            f"them in one Task(...) call in its own statements"))


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _said(stopped: SystemExit, path: Path, file: str) -> str:
    """A loader's refusal as a problem line, led by `file` and naming no path on this machine."""
    text = str(stopped.code)
    for shown in (str(path), str(path.resolve())):
        text = text.replace(shown, file)
    return text if text.startswith(file) else f"{file}: {text}"


def _paradigm_entry(root: Path, path: Path, problems: _Problems) -> dict | None:
    file = _relative(path, root)
    try:
        paradigm = load_paradigm(path)
    except SystemExit as stopped:
        problems.left(file, _said(stopped, path, file))
        return None
    return {
        "name": paradigm.name, "title": paradigm.title, "summary": paradigm.summary,
        "description": paradigm.description, "knowledge": paradigm.knowledge,
        "designConsiderations": paradigm.design_considerations,
        "references": problems.references(file, [
            ("summary", paradigm.summary), ("description", paradigm.description),
            ("knowledge", paradigm.knowledge),
            ("design_considerations", paradigm.design_considerations)]),
        "designedBy": list(paradigm.designed_by),
        "designDocuments": _documents(paradigm.design_documents),
        "version": paradigm_version(paradigm), "file": file,
    }


def _config_entries(root: Path, task_name: str, problems: _Problems) -> list[dict]:
    """Each config in `tasks/<task_name>/`, by name (its file's stem, which a config's name is, and
    which sorts as its path does: `.` sorts before every character a name holds); one that does not
    load is a problem line."""
    folder = root / "tasks" / task_name
    entries: list[dict] = []
    for path in sorted(folder.glob("*.py")) if task_name and folder.is_dir() else []:
        file = _relative(path, root)
        try:
            config = load_config(root, task_name, path.stem)
            docstring = _docstring(path)
        except SystemExit as stopped:
            problems.left(file, _said(stopped, path, file))
            continue
        entries.append({
            "name": config.name, "title": config.title,
            "designedBy": list(config.designed_by), "purpose": config.purpose,
            "references": problems.references(file, [("purpose", config.purpose),
                                                     ("docstring", docstring)]),
            "version": config_version(config), "file": file,
            # As the run receives them (`link._setting`), as `config_version` writes them.
            "settings": {key: value if isinstance(value, str) else float(value)
                         for key, value in config.settings.items()},
        })
    return entries


def _task_entry(root: Path, path: Path, allocation, allocation_name: str,
                problems: _Problems) -> dict | None:
    """One task's entry (§5.5; wl.works' task-pages spec §2), or `None` and a problem line where
    the file does not parse, does not load or cannot be hashed. A file making no `Task(...)` call
    is no task and no problem when it loads as none (`_no_call`), and a problem when it loads as
    one."""
    from wl_xcon import cli
    from wl_xcon.declarations import content_hash
    from wl_xcon.review import render_task

    file = _relative(path, root)
    try:
        if not _is_task_file(path):
            _no_call(root, path, file, problems)
            return None
        loaded = cli._load_task_parts(path)
        task = loaded.task
        docstring = _docstring(path)
    except SyntaxError as unparsed:
        problems.left(file, f"{file}: it does not parse: {unparsed.msg} (line "
                            f"{unparsed.lineno})")
        return None
    except SystemExit as stopped:
        problems.left(file, _said(stopped, path, file))
        return None
    except Exception as broken:  # noqa: BLE001 -- a task file is code; as `preflight.task` says it
        # A task file that raises as it runs, a `Task` refusing its own shape among them (Task 5
        # found these raised out of `describe`).
        problems.left(file, _said(SystemExit(f"it did not load: {type(broken).__name__}: "
                                             f"{broken}"), path, file))
        return None
    try:
        version = content_hash(task)
    except (TypeError, ValueError) as unhashed:
        problems.left(file, f"{file}: its content cannot be hashed: {unhashed}")
        return None
    summary, description = _summary_and_description(docstring)
    entry = {
        "name": task.name, "title": task.title, "summary": summary,
        "description": description,
        "references": problems.references(file, [("docstring", docstring)]),
        "designedBy": list(task.designed_by),
        "designDocuments": _documents(task.design_documents),
        "paradigm": {"home": task.home, "alsoIn": sorted(task.also_in)},
        "version": version,
        "review": render_task(task, allocation.task_events),
        "settings": _settings(task),
        "eventCodes": _event_codes(task, allocation.task_events),
        "structure": _structure(task),
        "allocation": allocation_name,
        "file": file,
        "parts": [{"name": name, "version": loaded.parts[name]} for name in sorted(loaded.parts)],
        "configs": _config_entries(root, task.name, problems),
    }
    if task.code:
        entry["taskCode"] = task.code
    return entry


def _designing_entry(entry: Designing) -> dict:
    said = {"level": entry.level, "name": entry.name, "title": entry.title,
            "designedBy": list(entry.designed_by),
            "designDocuments": _documents(entry.design_documents)}
    if entry.level == "config":
        said["task"] = entry.task
    if entry.level == "task":
        said["home"] = entry.home
        if entry.also_in:
            said["alsoIn"] = sorted(entry.also_in)
    return said


def _live(index: dict) -> list[dict]:
    """Every name `index` lists live, as a `retired` entry would name it: a task's with the code it
    holds, so a code stays known once its task is retired (check 5)."""
    named: list[dict] = [{"level": "paradigm", "name": p.get("name", "")}
                         for p in index.get("paradigms", ())]
    for task in index.get("tasks", ()):
        entry = {"level": "task", "name": task.get("name", "")}
        if task.get("taskCode"):
            entry["taskCode"] = task["taskCode"]
        named.append(entry)
        named.extend({"level": "config", "name": config.get("name", ""),
                      "task": task.get("name", "")} for config in task.get("configs", ()))
    return [entry for entry in named if entry["name"]]


def _identity(entry: dict) -> tuple:
    """What names an entry at its level: its level, its name and, for a config, its task."""
    return entry.get("level", ""), entry.get("name", ""), entry.get("task", "")


def _order(entry: dict) -> tuple:
    return entry.get("name", ""), entry.get("level", ""), entry.get("task", "")


def _retired(earlier: dict | None, index: dict) -> list[dict]:
    """The earlier index's `retired`, each entry kept for good (a retired name is never reused,
    check 2), and each name it listed live that this one does not: `{level, name}`, a config's
    `task` and a task's `taskCode` beside, each once, by name. A name whose file did not load is
    listed live still (`_carried`), so a load failure never retires it."""
    if not earlier:
        return []
    live = {_identity(entry) for entry in _live(index)}
    kept: dict[tuple, dict] = {}
    for entry in earlier.get("retired", ()):
        kept.setdefault(_identity(entry), {key: entry[key] for key in
                                           ("level", "name", "task", "taskCode") if key in entry})
    for entry in _live(earlier):
        if _identity(entry) not in live:
            kept.setdefault(_identity(entry), entry)
    return sorted(kept.values(), key=_order)


def _named(earlier_entries, name: str | None, file: str) -> dict | None:
    """The earlier entry `name` names, else the one at `file`, or `None`."""
    for key, value in (("name", name), ("file", file)):
        found = [entry for entry in earlier_entries if value and entry.get(key) == value]
        if found:
            return copy.deepcopy(found[0])
    return None


def _carried(root: Path, earlier: dict | None, index: dict, left_out: dict[str, str]) -> None:
    """**A file that did not load keeps its place** (wl.works' review of Task 4, ruled
    2026-12-03): the earlier index's live entry for it, found by the name the parser reads in the
    file (`declared`) or, where the parser cannot read one, by its file, is carried into `index`
    unchanged, so no name is retired, or lost, for a load failure: the file is in `leftOut`, which
    wl.works refuses and `--check` fails, until it loads again."""
    if not earlier:
        return
    tasks = {task["name"]: task for task in index["tasks"] if task["name"]}
    for file in sorted(left_out):
        parts = Path(file).parts
        if parts[0] == "paradigms":
            name = declared(root / file, "Paradigm").name
            entry = _named(earlier.get("paradigms", ()), name, file)
            if entry is not None and entry.get("name") and all(
                    p["name"] != entry["name"] for p in index["paradigms"]):
                index["paradigms"].append(entry)
        elif len(parts) == 2 and parts[0] == "tasks":
            entry = _named(earlier.get("tasks", ()), declared(root / file).name, file)
            if entry is not None and entry.get("name") and entry["name"] not in tasks:
                entry.setdefault("file", file)
                entry.setdefault("configs", [])
                index["tasks"].append(entry)
                tasks[entry["name"]] = entry
    for file in sorted(left_out):
        parts = Path(file).parts
        if len(parts) == 3 and parts[0] == "tasks" and parts[1] in tasks:
            before = _named(earlier.get("tasks", ()), parts[1], "")
            entry = _named((before or {}).get("configs", ()),
                           declared(root / file, "Config").name, file)
            configs = tasks[parts[1]]["configs"]
            if entry is not None and entry.get("name") and all(
                    c.get("name") != entry["name"] for c in configs):
                configs.append(entry)
                configs.sort(key=lambda config: config.get("name", ""))
    index["paradigms"].sort(key=lambda paradigm: paradigm["name"])
    index["tasks"].sort(key=lambda task: (task["name"], str(task["file"])))


def describe(root: Path, *, references: Path, allocation: Path | None, earlier: dict | None,
             problems: list[str] | None = None) -> dict:
    """**The library's index** (the paradigms design §5.5), as `tasks/index.json` holds it: `schema`
    1; `paradigms`, each `paradigms/*.py`; `tasks`, each `tasks/*.py` that makes a `Task(...)` call,
    with the fields wl.works' task-pages spec §2 fixes, its paradigms, file, parts and configs;
    `designing`, `designing.py`'s entries; and `retired`, carried from `earlier` (the index this one
    follows; `None` for a first). **Every list is sorted by name** (references by key, event codes
    by code); the order a structure's states and a setting's choices are declared in is kept, as it
    means something. Citation keys resolve from `references` (`read_bib`).

    **What cannot be described is left out, never raised**: a file that does not parse or load, a
    task that cannot be hashed, a citation key the library does not hold, each one line in
    `problems` (when given), sorted, led by the file it concerns and naming no path on this
    machine, so `wlx describe --check` says each (`check_index`). **`leftOut`** (wl.works' review
    of Task 4, 2026-12-03) holds the lines of the files that did not load, always present, `[]`
    when every one did: wl.works refuses an index whose `leftOut` is not empty and keeps its last
    good one. Such a file's earlier entry is carried forward unchanged (`_carried`), so a load
    failure retires no name. Loads every file afresh; between runs, never on a rig's trial
    path."""
    root = Path(root)
    found = _Problems(read_bib(references))
    loaded_allocation, allocation_name = _allocation(allocation)
    paradigms = [entry for path in sorted((root / "paradigms").glob("*.py"))
                 if (entry := _paradigm_entry(root, path, found)) is not None]
    tasks = [entry for path in sorted((root / "tasks").glob("*.py"))
             if (entry := _task_entry(root, path, loaded_allocation, allocation_name,
                                      found)) is not None]
    try:
        designing = [_designing_entry(entry) for entry in load_designing(root)]
    except SystemExit as stopped:
        found.left("designing.py", _said(stopped, root / "designing.py", "designing.py"))
        designing = []
    index = {
        "schema": INDEX_SCHEMA,
        # By name: a paradigm's name is its file's stem (`load_paradigm`), sorted as its path is.
        "paradigms": paradigms,
        "tasks": sorted(tasks, key=lambda task: (task["name"], task["file"])),
        "designing": sorted(designing, key=_order),
        "leftOut": sorted(found.left_out.values()),
    }
    _carried(root, earlier, index, found.left_out)
    index["retired"] = _retired(earlier, index)
    if problems is not None:
        problems.extend(sorted(found.lines))
    return index


def index_text(index: dict) -> str:
    """**The index as its file holds it** (§5.5): JSON with sorted keys, a two-space indent and
    only ASCII, and one final newline, so two writes of one library are the same bytes and CI's
    comparison is exact. `describe` sorts every list."""
    return json.dumps(index, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def write_index(root: Path, index: dict) -> Path:
    """Write `index` to `<root>/tasks/index.json` (`index_text`) and return its path."""
    path = Path(root) / INDEX_PATH
    path.write_text(index_text(index), encoding="ascii")
    return path


# --- the library's checks (§5.6; the plan's Task 5) -------------------------------------------

#: The code range a task's code is allocated from (§3.2), as `Task` refuses it.
CODE_LOW, CODE_HIGH = 100, 255
#: A part that did not load, as `PartFailed` says it inside its task's line.
_PART_FAILED = re.compile(r": part \S+ did not load: ")
#: The roots a task or part may import from (§5.4): wl-xcon, the library's parts and the
#: standard library (`sys.stdlib_module_names`).
_OWN_ROOTS = frozenset({"wl_xcon", "parts"})


def _foreign_imports(path: Path) -> list[str]:
    """Each module `path` imports that is not `wl_xcon`, `parts` or the standard library, read by
    the parser (never run), anywhere in the file, in first-seen order; a relative import is
    foreign (a library file imports by absolute name). `[]` for a file that does not parse, which
    the load says."""
    try:
        tree = ast.parse(Path(path).read_bytes(), filename=str(path))
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = ["." * node.level + (node.module or "")]
        else:
            continue
        for name in names:
            # A relative import's name starts with its dots, so its root is "", which is foreign.
            top = name.split(".")[0]
            if top not in _OWN_ROOTS and top not in sys.stdlib_module_names and name not in found:
                found.append(name)
    return found


def _foreign_said(names: list[str]) -> str:
    return (f"it imports {', '.join(names)}, which "
            f"{'is' if len(names) == 1 else 'are'} not wl_xcon, parts or the standard library "
            f"(§5.4: a task or part imports nothing else)")


def _left_out_line(root: Path, file: str, line: str) -> str:
    """**A file that did not load, as one line led by the check it fails** (the plan's Task 5;
    Review Focus 4): the check its kind of file answers to, or, where the parser reads the cause
    in what the file declares, that cause's check. `designing.py` is check 7's; a paradigm's file
    check 2's (its name and text); a config's check 4's, or check 2's where its name breaks the
    rule or is not its file's stem; a task's check 5's for a code outside 100-255, check 3's for a
    paradigm name breaking the rule, check 8's for a foreign import (said first) or a part that did
    not load, and check 2's otherwise, a name breaking the rule among them (a file that loads as no
    task declares no name the index can hold)."""
    path = root / file
    parts = Path(file).parts
    if file == "designing.py":
        return f"7 {line}"
    if parts[0] == "paradigms":
        return f"2 {line}"
    if len(parts) == 3:
        name = declared(path, "Config").name
        broken = (not valid_name(parts[1]) or not valid_name(path.stem)
                  or name is not None and name != path.stem)
        return f"{2 if broken else 4} {line}"
    said = declared(path)
    if said.code is not None and not (said.code == 0 or CODE_LOW <= said.code <= CODE_HIGH):
        return f"5 {line}"
    if (said.home is not None and said.home and not valid_name(said.home)
            or any(not valid_name(entry) for entry in said.also_in or ())):
        return f"3 {line}"
    foreign = _foreign_imports(path)
    if foreign:
        why = line[len(file):].lstrip(":").strip()
        return f"8 {file}: {_foreign_said(foreign)}; and it did not load: {why}"
    return f"{8 if _PART_FAILED.search(line) else 2} {line}"


def _file_of(line: str, files: list[str]) -> str | None:
    """The library file `line` is led by: the one of `files` it starts with, followed by `:` or a
    space, as `describe`'s lines are (`_said`); no file's path and that mark lead another's."""
    return next((file for file in files if line.startswith(file)
                 and line[len(file):len(file) + 1] in (":", " ")), None)


def _library_files(root: Path) -> list[str]:
    """Every file `describe` reads that can be left out, relative to `root`."""
    found = ["designing.py"]
    for pattern in ("paradigms/*.py", "tasks/*.py", "tasks/*/*.py"):
        found += [_relative(path, root) for path in sorted(root.glob(pattern))]
    return found


def _check_1(written: str | None, built: dict) -> list[str]:
    """**1. The index is not current**: the file differs from what `describe` writes."""
    file = INDEX_PATH.as_posix()
    if written is None:
        return [f"1 {file}: there is no index; `wlx describe` writes it, and it is committed"]
    current = index_text(built)
    if written == current:
        return []
    ours, theirs = current.splitlines(), written.splitlines()
    at = next((n for n, (a, b) in enumerate(zip(ours, theirs), 1) if a != b),
              min(len(ours), len(theirs)) + 1)
    return [f"1 {file}: it is not what `wlx describe` writes (first difference at line {at}); "
            f"run `wlx describe` --against the index this one follows (main's), so the names it "
            f"retired stay retired, and commit the index it writes"]


def _members(built: dict) -> dict[tuple, list[tuple[str, str, str]]]:
    """Every name at each level (`("paradigm",)`, `("task",)` or `("config", <task>)`), each as
    `(name, where, kind)`: live (where = its file), designing (`designing.py`) or retired."""
    levels: dict[tuple, list[tuple[str, str, str]]] = {}

    def add(level: tuple, name: str, where: str, kind: str) -> None:
        if name:
            levels.setdefault(level, []).append((name, where, kind))

    for paradigm in built.get("paradigms", ()):
        add(("paradigm",), paradigm.get("name", ""), paradigm.get("file", ""), "live")
    for task in built.get("tasks", ()):
        add(("task",), task.get("name", ""), task.get("file", ""), "live")
        for config in task.get("configs", ()):
            add(("config", task.get("name", "")), config.get("name", ""), config.get("file", ""),
                "live")
    for entry in built.get("designing", ()):
        level = (("config", entry.get("task", "")) if entry.get("level") == "config"
                 else (entry.get("level", ""),))
        add(level, entry.get("name", ""), "designing.py", "designing")
    for entry in built.get("retired", ()):
        level = (("config", entry.get("task", "")) if entry.get("level") == "config"
                 else (entry.get("level", ""),))
        add(level, entry.get("name", ""), "retired", "retired")
    return levels


def _level_said(level: tuple) -> str:
    return f"config of the task {level[1]!r}" if level[0] == "config" else level[0]


def _duplicates(built: dict) -> list[str]:
    """**Check 2's duplicates** (§3.1): a name equal to another at its level, live, designing or
    retired, under wl.works' comparison (`normalise`); a config's level is its task. One line for
    each group of equal names holding a live or designing one, led by the first file in it. A
    designing entry whose name is built is check 7's, so it is passed over here."""
    lines: list[str] = []
    for level, members in sorted(_members(built).items()):
        built_names = {name for name, _, kind in members if kind == "live"}
        members = [m for m in members if not (m[2] == "designing" and m[0] in built_names)]
        groups: dict[str, list[tuple[str, str, str]]] = {}
        for member in members:
            groups.setdefault(normalise(member[0]), []).append(member)
        for group in groups.values():
            if len(group) < 2 or all(kind == "retired" for _, _, kind in group):
                continue
            group.sort(key=lambda m: (("live", "designing", "retired").index(m[2]), m[1], m[0]))
            name, lead, _ = group[0]
            others = ", ".join(f"{other!r} ({'retired' if kind == 'retired' else where})"
                               for other, where, kind in group[1:])
            lines.append(f"2 {lead}: the {_level_said(level)} name {name!r} is the same name as "
                         f"{others} under wl.works' comparison; a name is never shared at its "
                         f"level, live, designing or retired, and a retired one is never reused")
    return lines


def _loaded_as(kind: str, entry: dict) -> dict[str, object]:
    """What a described file loaded as, by the keyword its declaring call gives it, each in the
    form `_parsed_as` gives the parser's read."""
    loaded: dict[str, object] = {"name": entry.get("name") or "", "title": entry.get("title") or ""}
    if kind == "Task":
        paradigm = entry.get("paradigm", {})
        loaded.update(code=entry.get("taskCode") or 0, home=paradigm.get("home") or "",
                      also_in=tuple(sorted(paradigm.get("alsoIn") or ())))
    return loaded


def _parsed_as(said: Declared, key: str) -> object:
    """The parser's read of `key`, `None` where it read none, in `_loaded_as`'s form."""
    value = getattr(said, key)
    if value is None:
        return None
    return tuple(sorted(value)) if key == "also_in" else value


def _declared_otherwise(path: Path, kind: str, entry: dict) -> list[str]:
    """**Each way the parser's read of a file differs from what it loads as** (§5.2; the
    whole-build review's I1): the rig judges a name, a title and a code by the parser's read
    (`declared`), never running the file, and wl.works shows the load's, so the two are one.
    Compared for a task's `name`, `title`, `code`, `home` and `also_in`, and a paradigm's or
    config's `name` and `title`: one that is not a literal, said as before; **one declared
    as a literal and loaded as another** (a `dataclasses.replace` of the call, a later
    assignment), naming both; and where the parser cannot tell which call declares, that. **A
    title is compared only where the parser reads one** (the re-review's Minor 2): §5.2 makes
    names and a task's code literals, never a title, which the rig's offer shows as `""` where
    it is not one."""
    said = declared(path, kind)
    loaded = _loaded_as(kind, entry)
    fragments: list[str] = []
    for key, value in loaded.items():
        parsed = _parsed_as(said, key)
        empty = () if key == "also_in" else (0 if key == "code" else "")
        if parsed == value or parsed is None and (value == empty or key == "title"):
            continue
        if parsed is None:
            fragments.append(f"its {key} is not a literal in its {kind}(...) call; the rig and "
                             f"CI read it with the parser, never running the file")
        else:
            shown = (lambda v: f"{v}" if key == "code" else repr(v))
            fragments.append(
                f"its {kind}(...) call declares the {key} {shown(parsed)}, but the file loads as "
                f"{shown(value)}; a declaration is the literal in its {kind}(...) call, which the "
                f"rig and CI read with the parser, never running the file")
    if not fragments and not said.literal:
        fragments.append(f"its declaration is not a literal in its {kind}(...) call; the rig and "
                         f"CI read it with the parser, never running the file")
    return fragments


def _check_2(root: Path, built: dict, left: set[str]) -> list[str]:
    """**2. Names** (the citation keys and the files that did not load are said by `check_index`):
    a task declaring no name, title, designer or design document; a paradigm no title, summary,
    description or designer; a name (or a task's code) that is not a literal, or that the file
    loads as other than its call declares (`_declared_otherwise`; the whole-build review's I1); a
    part's file stem breaking the rule; a name equal to another at its level (`_duplicates`)."""
    lines: list[str] = []
    for paradigm in built.get("paradigms", ()):
        file = paradigm.get("file", "")
        if file in left:
            continue
        for field_, said in (("title", "title"), ("summary", "summary"),
                             ("description", "description"), ("designedBy", "designer")):
            if not paradigm.get(field_):
                lines.append(f"2 {file}: it declares no {said}; a paradigm declares its name, "
                             f"title, summary, description and designers")
        lines += [f"2 {file}: {said}"
                  for said in _declared_otherwise(root / file, "Paradigm", paradigm)]
    for task in built.get("tasks", ()):
        file = task.get("file", "")
        if file in left:
            continue
        for field_, said in (("name", "name"), ("title", "title"), ("designedBy", "designer"),
                             ("designDocuments", "design document")):
            if not task.get(field_):
                lines.append(f"2 {file}: it declares no {said}; a task declares its name, title, "
                             f"designers and at least one design document")
        lines += [f"2 {file}: {said}" for said in _declared_otherwise(root / file, "Task", task)]
        for config in task.get("configs", ()):
            config_file = config.get("file", "")
            if config_file in left:
                continue
            lines += [f"2 {config_file}: {said}"
                      for said in _declared_otherwise(root / config_file, "Config", config)]
    for path in sorted((root / "parts").glob("*.py")):
        if not valid_name(path.stem):
            lines.append(f"2 {_relative(path, root)}: its stem {path.stem!r}, the part's name, "
                         f"breaks the name rule: {_RULE}")
    return lines + _duplicates(built)


def _paradigm_files(root: Path) -> set[str]:
    return {path.stem for path in (root / "paradigms").glob("*.py")}


def _retired_names(built: dict, level: str) -> set[str]:
    return {entry.get("name", "") for entry in built.get("retired", ())
            if entry.get("level") == level}


def _paradigm_named(root: Path, built: dict, name: str) -> str | None:
    """Why `name` names no paradigm a task may belong to, or `None`: retired, or no file."""
    if name in _retired_names(built, "paradigm"):
        return f"{name!r}, a retired paradigm"
    if name not in _paradigm_files(root):
        return f"{name!r}, and paradigms/ has no file for it"
    return None


def _check_3(root: Path, built: dict, left: set[str]) -> list[str]:
    """**3. Paradigms named**: a task's `home` missing, or its `home` or an `also_in` entry naming
    no paradigm file or a retired one, so a paradigm still named cannot be removed."""
    lines: list[str] = []
    for task in built.get("tasks", ()):
        file = task.get("file", "")
        if file in left:
            continue
        paradigm = task.get("paradigm", {})
        home = paradigm.get("home", "")
        if not home:
            lines.append(f"3 {file}: it declares no home paradigm; a task in the library "
                         f"belongs to one")
        else:
            why = _paradigm_named(root, built, home)
            if why:
                lines.append(f"3 {file}: its home is {why}")
        for entry in paradigm.get("alsoIn", ()):
            why = _paradigm_named(root, built, entry)
            if why:
                lines.append(f"3 {file}: its also_in names {why}")
    return lines


def _task_names(root: Path, built: dict, left: set[str]) -> set[str] | None:
    """Every task name the library declares: each listed task's, and each that did not load as
    the parser reads it; `None` where a task file that did not load declares no name the parser
    can read, which could be any folder's."""
    names = {task.get("name", "") for task in built.get("tasks", ())} - {""}
    for file in left:
        parts = Path(file).parts
        if len(parts) == 2 and parts[0] == "tasks":
            name = declared(root / file).name
            if not (isinstance(name, str) and valid_name(name)):
                return None
            names.add(name)
    return names


def _config_runs(task: Task, settings: dict) -> list[str]:
    """**What the pre-flight's starting values item refuses in a run from `settings`** (§5.6
    item 4; `preflight.values` on `preflight.starting`), for the plain run and each plan, with no
    rig's geometry or calibration (the rig's pre-flight takes those): each refusal once, naming
    the runs it refuses."""
    from wl_xcon import preflight

    refused: dict[str, list[str]] = {}
    for plan in [None, *task.plans]:
        item = preflight.values(task, preflight.starting(task, settings), plan=plan)
        if item.result == preflight.FAIL:
            refused.setdefault(item.said, []).append(
                "the plain run" if plan is None else f"plan {plan!r}")
    return [f"{' and '.join(runs)}: {said}" for said, runs in refused.items()]


def _config_lines(file: str, task_name: str, task: Task, settings: dict) -> list[str]:
    """Check 4 for one listed config of `task`: each setting it names that the task does not
    declare, that is bounded, that `link._setting` refuses or that is outside its declared range
    (the controller's ruling of Task 3), then what the pre-flight refuses of a run from it."""
    from wl_xcon import link
    from wl_xcon.actor import System

    declared_ = {param.name: param for param in task.params}
    lines: list[str] = []
    known: dict = {}
    for key, value in settings.items():
        param = declared_.get(key)
        if key in BOUNDED:
            lines.append(f"4 {file}: it sets {key!r}, a bounded setting, which a config never "
                         f"sets")
            continue
        if param is None:
            lines.append(f"4 {file}: it sets {key!r}, which the task {task_name!r} does not "
                         f"declare as a setting")
            continue
        try:
            link._setting(value, key, System("describe"))
        except link.CommandRefused as refused:
            lines.append(f"4 {file}: its {key!r} is a value the console could not send: "
                         f"{refused}")
            continue
        known[key] = value
        number = not isinstance(value, (str, bool)) and isinstance(value, (int, float))
        low, high = _bound(param.low), _bound(param.high)
        if number and (low is not None and value < low or high is not None and value > high):
            lines.append(f"4 {file}: {_past_hard_limit(key, value, task_name, low, high)}")
    lines += [f"4 {file}: the pre-flight's starting values item refuses a run from it in {said}"
              for said in _config_runs(task, known)]
    return lines


def _check_4(root: Path, built: dict, left: set[str]) -> list[str]:
    """**4. Configs**: one in a folder named for no task (a config of another task, or one that
    names another, does not load, and is said with what was left out); and for each listed
    config, `_config_lines`."""
    from wl_xcon import cli

    lines: list[str] = []
    names = _task_names(root, built, left)
    folder = root / "tasks"
    if names is not None:
        for sub in sorted(path for path in folder.iterdir() if path.is_dir()):
            if sub.name in names or sub.name.startswith((".", "_")):
                continue
            for path in sorted(sub.glob("*.py")):
                lines.append(f"4 {_relative(path, root)}: it is in tasks/{sub.name}/, and no task "
                             f"is named {sub.name!r}; a config belongs to exactly one task, in "
                             f"the folder named for it")
    for entry in built.get("tasks", ()):
        file = entry.get("file", "")
        configs = [config for config in entry.get("configs", ())
                   if config.get("file", "") not in left]
        if file in left or not configs:
            continue
        try:
            task = cli._load_task_parts(root / file).task
        except (Exception, SystemExit):  # noqa: BLE001 -- it loaded for `describe`; said there
            continue
        for config in configs:
            lines += _config_lines(config.get("file", ""), entry.get("name", ""), task,
                                   config.get("settings", {}))
    return lines


def _check_5(built: dict, earlier: dict | None, left: set[str]) -> list[str]:
    """**5. Codes**: a task with no code, or one outside 100-255; a code another task holds, live
    or retired; a code other than the one the same task held in the earlier index (write-once, as
    wl.works holds it)."""
    lines: list[str] = []
    tasks = built.get("tasks", ())
    before = {task.get("name"): task.get("taskCode") for task in (earlier or {}).get("tasks", ())
              if task.get("name")}
    retired = [entry for entry in built.get("retired", ())
               if entry.get("level") == "task" and entry.get("taskCode")]
    holders: dict[int, list[str]] = {}
    for task in tasks:
        if task.get("taskCode"):
            holders.setdefault(task["taskCode"], []).append(task.get("file", ""))
    for code, files in sorted(holders.items()):
        if len(files) > 1:
            lines.append(f"5 {files[0]}: its code {code} is also the code of "
                         f"{', '.join(files[1:])}; a code is one task's")
    for task in tasks:
        file, code, name = task.get("file", ""), task.get("taskCode"), task.get("name", "")
        if file in left:
            continue
        held = before.get(name)
        if not code:
            lines.append(f"5 {file}: it declares no code; a task's code is a whole number from "
                         f"{CODE_LOW} to {CODE_HIGH}, given once"
                         + (f" (it held {held})" if held else ""))
            continue
        if not (isinstance(code, int) and CODE_LOW <= code <= CODE_HIGH):
            lines.append(f"5 {file}: its code {code!r} is outside {CODE_LOW}-{CODE_HIGH}")
        for entry in retired:
            if entry["taskCode"] == code and entry.get("name") != name:
                lines.append(f"5 {file}: its code {code} was the retired task "
                             f"{entry.get('name')!r}'s; a code is never given again")
        if held and held != code:
            lines.append(f"5 {file}: its code is {code}, and the earlier index gave it {held}; "
                         f"a task's code never changes")
    return lines


def _check_6(built: dict, earlier: dict | None) -> list[str]:
    """**6. History**: a name in the earlier index, live or retired, that this one holds neither
    way, so no name vanishes."""
    if not earlier:
        return []
    now = {_identity(entry) for entry in [*_live(built), *built.get("retired", ())]}
    gone = {_identity(entry): entry
            for entry in [*_live(earlier), *earlier.get("retired", ())] if entry.get("name")}
    lines = []
    for key in sorted(set(gone) - now, key=lambda key: (key[0] != "config", key[1], key[2])):
        level, name, task = key
        what = f"the config {name!r} of the task {task!r}" if level == "config" else \
            f"the {level} {name!r}"
        lines.append(f"6 {INDEX_PATH.as_posix()}: {what} was in the earlier index and is neither "
                     f"listed nor retired in this one; a name never vanishes")
    return lines


def _check_7(root: Path, built: dict) -> list[str]:
    """**7. Designing**: an entry with no design document or no title; a designing task whose
    also-in names no paradigm file, or a retired one; an entry whose name is built (it leaves
    `designing.py` in the commit that adds its file)."""
    live = {_identity(entry): entry for entry in _live(built)}
    files = {("task", task.get("name", ""), ""): task.get("file", "")
             for task in built.get("tasks", ())}
    files.update({("paradigm", p.get("name", ""), ""): p.get("file", "")
                  for p in built.get("paradigms", ())})
    for task in built.get("tasks", ()):
        files.update({("config", config.get("name", ""), task.get("name", "")):
                      config.get("file", "") for config in task.get("configs", ())})
    lines: list[str] = []
    for entry in built.get("designing", ()):
        level, name = entry.get("level", ""), entry.get("name", "")
        said = f"the designing {level} {name!r}"
        if not entry.get("designDocuments"):
            lines.append(f"7 designing.py: {said} names no design document")
        if not str(entry.get("title", "")).strip():
            lines.append(f"7 designing.py: {said} has no title")
        for paradigm in entry.get("alsoIn", ()):
            why = _paradigm_named(root, built, paradigm)
            if why:
                lines.append(f"7 designing.py: {said} names in its also_in {why}")
        key = _identity(entry)
        if key in live:
            lines.append(f"7 designing.py: the {level} {name!r} is built now ({files.get(key)}); "
                         f"remove it from designing.py in the commit that adds its file")
    return lines


def _check_8(root: Path, left: set[str]) -> list[str]:
    """**8. Imports**: a task or part importing anything but `wl_xcon`, `parts` and the standard
    library, read by the parser. A task that did not load is said with what was left out."""
    lines: list[str] = []
    for pattern in ("tasks/*.py", "parts/*.py"):
        for path in sorted(root.glob(pattern)):
            file = _relative(path, root)
            foreign = _foreign_imports(path)
            if foreign and file not in left:
                lines.append(f"8 {file}: {_foreign_said(foreign)}")
    return lines


def check_index(root: Path, built: dict, written: str | None, earlier: dict | None, *,
                problems: list[str]) -> list[str]:
    """**The library's checks** (the paradigms design §5.6; the plan's Task 5), which wl-xtasks'
    CI runs on every push: one line per failure, `"<check> <file>: <why>"`, sorted by check, or
    `[]`. `built` is the index `describe` built of `root` against `earlier` (the index it follows,
    main's; `None` for a first), `written` the committed `tasks/index.json`'s text (`None` where
    there is none), `problems` the lines `describe` met.

    1. The index is not current. 2. Names: a citation key the reference library does not hold, a
    name breaking the rule, missing or not a literal, a declaration missing, a name equal to
    another at its level. 3. A task's paradigms. 4. Configs: their task, their settings, their
    values, and the pre-flight's starting values item on a run from each (`preflight.values` on
    `preflight.starting`, the plain run and each plan, without a rig's geometry or calibration).
    5. Codes. 6. History. 7. Designing. 8. Imports.

    **A file that did not load is one line** (Review Focus 4), never a traceback, led by the check
    its cause or its kind answers to (`_left_out_line`); the other checks pass over it, as it is
    not described. The index's own `leftOut` is read as well as `problems`, so an index with a
    file left out never passes. Loads tasks again for check 4; between runs, never on a rig."""
    root = Path(root)
    left_lines = sorted(set(built.get("leftOut", ())))
    files = _library_files(root)
    left = {file for line in left_lines if (file := _file_of(line, files)) is not None}
    lines: list[str] = []
    for line in sorted(set(problems) | set(left_lines)):
        file = _file_of(line, files)
        if line in left_lines and file is not None:
            lines.append(_left_out_line(root, file, line))
        else:
            # The other line `describe` says: a citation key the bib does not hold (check 2).
            lines.append(f"2 {line}")
    lines += _check_1(written, built)
    lines += _check_2(root, built, left)
    lines += _check_3(root, built, left)
    lines += _check_4(root, built, left)
    lines += _check_5(built, earlier, left)
    lines += _check_6(built, earlier)
    lines += _check_7(root, built)
    lines += _check_8(root, left)
    return sorted(lines, key=lambda line: (int(line.split(" ", 1)[0]), line))
