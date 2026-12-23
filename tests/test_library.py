"""**The library's declarations** (the paradigms design, §3.1 and §5.2-§5.3; the plan's Task 2):
the one name rule and wl.works' comparison of two names, the `Paradigm`, `Config` and `Designing`
declarations each refused as it is built where it cannot be, the versions of a part, a config and a
paradigm, and the parser's read of a task file's declared literals, which never runs the file."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path

import pytest

from wl_xcon import library, link
from wl_xcon.actor import Box
from wl_xcon.declarations import BOUNDED
from wl_xcon.library import (
    Config, Declared, Designing, Paradigm, config_version, declared, normalise, paradigm_version,
    part_version, valid_name,
)
from wl_xcon.task import NAME_MAX, NAME_MIN

ROOT = Path(__file__).resolve().parents[1]

#: Names the rule takes and refuses (`task.NAME_RULE`, `NAME_MIN`-`NAME_MAX` characters).
GOOD_NAMES = ("ab", "popout_search", "search_and_attention", "a1", "v4_attention_2",
              "a" * NAME_MAX)
BAD_NAMES = ("", "a", "A", "Popout", "popout search", "popout-search", "_popout", "popout_",
             "popout__search", "1popout", "a" * (NAME_MAX + 1), "ab\n", "\u00e9t\u00e9", 7, None)

DOCUMENT = "wl-xcon:docs/superpowers/specs/2026-12-02-paradigms-design.md"


def _paradigm(**changes) -> Paradigm:
    fields = {"name": "search_and_attention", "title": "Search and attention",
              "summary": "Finding a target among others.", "description": "What its tasks share."}
    return Paradigm(**{**fields, **changes})


def _config(**changes) -> Config:
    fields = {"name": "standard", "task": "popout_search", "title": "Standard",
              "purpose": "The lab's usual start.", "settings": {"fix_hold": 300, "look": "plain"}}
    return Config(**{**fields, **changes})


def _designing(**changes) -> Designing:
    fields = {"level": "task", "name": "popout_search", "title": "Pop-out search",
              "design_documents": (DOCUMENT,)}
    return Designing(**{**fields, **changes})


def _sha256(data: object) -> str:
    """`data` hashed as `declarations.content_hash` writes JSON, written out here independently."""
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(text.encode("ascii")).hexdigest()


# --- names ------------------------------------------------------------------------------------


def test_the_name_rule():
    """One rule for paradigms, tasks, configs and parts (§3.1), the task's own, re-exported."""
    assert (library.NAME_MIN, library.NAME_MAX) == (NAME_MIN, NAME_MAX) == (2, 48)
    for name in GOOD_NAMES:
        assert valid_name(name), name
    for name in BAD_NAMES:
        assert not valid_name(name), name


def test_normalise_matches_wl_works():
    """wl.works' `normaliseTaskName` (`words.ts`: `s.toLowerCase().replace(/[\\s_-]+/g, "")`), so
    `popout_search` and `popoutsearch` are one name and cannot both exist (§3.1)."""
    spellings = ("Popout_Search", "popout search", "popout-search", "popoutsearch",
                 "POPOUT \t_- SEARCH")
    assert {normalise(text) for text in spellings} == {"popoutsearch"}
    assert normalise("popout_search") != normalise("popout_searches")
    assert normalise("v4_attention") == "v4attention"


# --- Config -----------------------------------------------------------------------------------


def test_config_refuses_a_bounded_setting():
    """Configs never set a bounded or welfare-capped setting (the PI's approval, 2026-12-02)."""
    assert {"reward_correct", "out_of_cage"} <= set(BOUNDED)
    for key in ("reward_correct", "out_of_cage"):
        with pytest.raises(ValueError, match=f"'{key}'.*bounded"):
            _config(settings={"fix_hold": 300, key: 1})
    for key in BOUNDED:
        with pytest.raises(ValueError):
            _config(settings={key: 1})


def test_config_refuses_values_link_setting_would():
    """A config's values become the run's starting values as the console sends them, so it takes
    exactly what `link._setting` takes: each value refused here, `link._setting` refuses too, and
    each it takes, a config takes."""
    jake = Box("jake")
    refused = (True, False, float("nan"), float("inf"), -float("inf"), [1], None, {"a": 1},
               10**400, "w" * (link.TEXT_LIMIT + 1))
    for value in refused:
        with pytest.raises(link.CommandRefused):
            link._setting(value, "fix_hold", jake)
        with pytest.raises(ValueError, match="'fix_hold'"):
            _config(settings={"fix_hold": value})
    for value in (0, 1, -2.5, 1e300, "plain", "", "w" * link.TEXT_LIMIT):
        link._setting(value, "fix_hold", jake)
        assert _config(settings={"fix_hold": value}).settings == {"fix_hold": value}


def test_config_refuses_a_broken_name_or_key():
    for name in BAD_NAMES:
        with pytest.raises(ValueError, match="name"):
            _config(name=name)
        with pytest.raises(ValueError, match="task"):
            _config(task=name)
    for settings in ({1: 2}, {None: 2}, {("a",): 2}):
        with pytest.raises(ValueError, match="key"):
            _config(settings=settings)
    with pytest.raises(ValueError, match="settings"):
        _config(settings=[("fix_hold", 300)])
    for what, value in (("title", None), ("purpose", 3), ("designed_by", ["A"]),
                        ("designed_by", ("",))):
        with pytest.raises(ValueError, match=what):
            _config(**{what: value})


def test_config_keeps_its_own_settings():
    """A config built from a dict holds its own copy: the dict it was given changing later does
    not change the config, nor its version."""
    given = {"fix_hold": 300}
    config = _config(settings=given)
    before = config_version(config)
    given["fix_hold"] = 900
    assert config.settings == {"fix_hold": 300}
    assert config_version(config) == before
    assert _config(settings={}).settings == {}
    assert Config(name="standard", task="popout_search", title="", purpose="").settings == {}


def test_config_version_ignores_identity_and_moves_with_settings():
    """A config's version (§5.3): its task and its settings, never its name, title, designers or
    purpose; a number written as the run receives it (`link._setting`'s `float`), so `300` and
    `300.0` are one version."""
    config = _config()
    assert config_version(config) == _sha256(
        {"format": 1, "task": "popout_search", "settings": {"fix_hold": 300.0, "look": "plain"}})
    assert config_version(config).startswith("sha256:")
    for change in ({"name": "easy_start"}, {"title": "Other"}, {"purpose": "Another reason."},
                   {"designed_by": ("A designer",)},
                   {"settings": {"look": "plain", "fix_hold": 300.0}}):
        assert config_version(dataclasses.replace(config, **change)) == config_version(config)
    for change in ({"task": "visual_search"}, {"settings": {"fix_hold": 301, "look": "plain"}},
                   {"settings": {"fix_hold": 300, "look": "Plain"}},
                   {"settings": {"fix_hold": 300}},
                   {"settings": {"fix_hold": 300, "look": "plain", "fix_size": 1}},
                   {"settings": {"fix_hold": "300", "look": "plain"}}):
        assert config_version(dataclasses.replace(config, **change)) != config_version(config)


# --- Paradigm ---------------------------------------------------------------------------------


def test_paradigm_refuses_a_broken_name_or_document():
    """A paradigm's name and documents are refused as a task's are (§5.2); its name has no
    default, so an empty one breaks the rule."""
    for name in BAD_NAMES:
        with pytest.raises(ValueError, match="name"):
            _paradigm(name=name)
    for documents in (("wl-xcon",), (":docs/a.md",), ("wl-xcon:",), "wl-xcon:a.md", ["wl-xcon:a"]):
        with pytest.raises(ValueError, match="document"):
            _paradigm(design_documents=documents)
    assert _paradigm(design_documents=("a:b:c", DOCUMENT)).design_documents == ("a:b:c", DOCUMENT)
    for what in ("title", "summary", "description", "knowledge", "design_considerations"):
        with pytest.raises(ValueError, match=what):
            _paradigm(**{what: None})
    for designed_by in (["A"], ("",), (" ",), "A"):
        with pytest.raises(ValueError, match="designed_by"):
            _paradigm(designed_by=designed_by)


def test_paradigm_version_ignores_identity_and_moves_with_text():
    """A paradigm's version is its text (§5.3): never its name, title, designers or documents."""
    paradigm = _paradigm(knowledge="What we know.")
    assert paradigm_version(paradigm) == _sha256({
        "format": 1, "summary": "Finding a target among others.",
        "description": "What its tasks share.", "knowledge": "What we know.",
        "design_considerations": ""})
    for change in ({"name": "attention"}, {"title": "Other"}, {"designed_by": ("A designer",)},
                   {"design_documents": (DOCUMENT,)}):
        assert paradigm_version(dataclasses.replace(paradigm, **change)) == \
            paradigm_version(paradigm)
    for what in ("summary", "description", "knowledge", "design_considerations"):
        moved = dataclasses.replace(paradigm, **{what: getattr(paradigm, what) + " More."})
        assert paradigm_version(moved) != paradigm_version(paradigm), what


# --- parts ------------------------------------------------------------------------------------


def test_part_version_is_the_files_bytes(tmp_path):
    """A part's version is its file's bytes (§5.3), so any change shows, a comment's too."""
    part = tmp_path / "ring.py"
    part.write_text('"""A ring."""\nRADIUS_DEG = 8.0\n', encoding="utf-8")
    first = part_version(part)
    assert first == "sha256:" + hashlib.sha256(part.read_bytes()).hexdigest()
    part.write_text('"""A ring."""\nRADIUS_DEG = 8.0  # a comment\n', encoding="utf-8")
    assert part_version(part) != first
    part.write_text('"""A ring."""\nRADIUS_DEG = 8.0\n', encoding="utf-8")
    assert part_version(part) == first


# --- the parser's read ------------------------------------------------------------------------


def test_declared_reads_literals_without_running_the_file(tmp_path):
    """The rig and CI read a task's declared names with the parser (§5.7): a file whose module body
    raises, and would write a file, still gives its literals, and nothing it says is done."""
    ran = tmp_path / "ran.txt"
    task = tmp_path / "popout.py"
    task.write_text(
        f'"""A task."""\n'
        f'from pathlib import Path\n'
        f'from wl_xcon import task as wl\n'
        f'Path({str(ran)!r}).write_text("ran")\n'
        f'raise SystemExit("this file was run")\n'
        f'TASK = wl.Task(\n'
        f'    structures={{}},\n'
        f'    name="popout_search", title="Pop-out " "search", code=100,\n'
        f'    home="search_and_attention", also_in=("basics", "attention"),\n'
        f')\n',
        encoding="utf-8")
    assert declared(task) == Declared(
        name="popout_search", title="Pop-out search", code=100, home="search_and_attention",
        also_in=("basics", "attention"), literal=True)
    assert not ran.exists()

    bare = tmp_path / "bare.py"
    bare.write_text('from wl_xcon.task import Task\n\n'
                    'def helper():\n    return Task(name="inside_a_function")\n\n'
                    'TASK = Task(name="bare_name")\n', encoding="utf-8")
    assert declared(bare) == Declared("bare_name", None, None, None, None, True)

    config = tmp_path / "standard.py"
    config.write_text('from wl_xcon.library import Config\n'
                      'CONFIG = Config(name="standard", task="popout_search", title="Standard",'
                      ' purpose="Usual.", settings={"fix_hold": 300})\n', encoding="utf-8")
    assert declared(config, "Config") == Declared("standard", "Standard", None, None, None, True)
    assert declared(config) == Declared(None, None, None, None, None, True)

    nothing = Declared(None, None, None, None, None, True)
    for text in ("x = (\n", "TASK = make_task()\n", "", "\x00",
                 "class A:\n    t = Task(name='ab')\n"):
        broken = tmp_path / "broken.py"
        broken.write_text(text, encoding="utf-8")
        assert declared(broken) == nothing, text
    assert declared(tmp_path / "missing.py") == nothing
    undecodable = tmp_path / "latin.py"
    undecodable.write_bytes(b'TASK = Task(name="\xe9t\xe9")\n')
    assert declared(undecodable) == nothing


def test_declared_marks_a_name_that_is_not_a_literal(tmp_path):
    """A declared name, code, home or paradigm list that is not a literal is marked (§5.2, "a
    literal in the declaring call"): the rig cannot read it without running the file. A title that
    is not a literal is not read, and marks nothing."""
    task = tmp_path / "t.py"

    def read(arguments: str, prefix: str = "") -> Declared:
        task.write_text(f'{prefix}TASK = Task(structures={{}}, {arguments})\n', encoding="utf-8")
        return declared(task)

    assert read('name=NAME', 'NAME = "popout_search"\n') == \
        Declared(None, None, None, None, None, False)
    assert read('name=f"popout_{1}"') == Declared(None, None, None, None, None, False)
    assert read('name="ab", code=100 + 1') == Declared("ab", None, None, None, None, False)
    assert read('name="ab", code=True') == Declared("ab", None, None, None, None, False)
    assert read('name="ab", code="100"') == Declared("ab", None, None, None, None, False)
    assert read('name="ab", home=HOME') == Declared("ab", None, None, None, None, False)
    assert read('name="ab", also_in=["basics"]') == Declared("ab", None, None, None, None, False)
    assert read('name="ab", also_in=("basics", 1)') == Declared("ab", None, None, None, None, False)
    assert read('name="ab", also_in=OTHERS') == Declared("ab", None, None, None, None, False)
    assert read('name=7') == Declared(None, None, None, None, None, False)
    assert read('name="ab", **MORE') == Declared("ab", None, None, None, None, False)
    assert read('name="ab", code=100, home="h", also_in=(), **MORE') == \
        Declared("ab", None, 100, "h", (), True)
    assert read('name="ab", title=TITLE') == Declared("ab", None, None, None, None, True)
    assert read('name="ab", title=7') == Declared("ab", None, None, None, None, True)
    assert read('name="ab", code=-1, also_in=()') == Declared("ab", None, -1, None, (), True)
    assert read('title="Plain"') == Declared(None, "Plain", None, None, None, True)
    # Two calls: which one the file declares cannot be told without running it.
    task.write_text('A = Task(name="ab")\nB = Task(name="cd")\n', encoding="utf-8")
    assert declared(task) == Declared(None, None, None, None, None, False)
    task.write_text('if FLAG:\n    TASK = Task(name="ab")\nelse:\n    TASK = Task(name="cd")\n',
                    encoding="utf-8")
    assert declared(task) == Declared(None, None, None, None, None, False)


def test_declared_reads_every_task_file_here(tmp_path):
    """Every file in wl-xcon's `tasks/`, the non-task files among them (`rig.py`, the bounds files),
    is read without raising (the plan's Ruling 4): each of the five task fixtures declares its
    file's stem and nothing else the parser reads (the plan's Task 10), and the non-task files
    declare nothing."""
    files = sorted((ROOT / "tasks").glob("*.py"))
    assert len(files) >= 5
    fixtures = 0
    for path in files:
        found = declared(path)
        assert found.literal, path.name
        if "TASK = Task(" in path.read_text():
            fixtures += 1
            assert (found.name, found.code, found.home, found.also_in) == (
                path.stem, None, None, None), path.name
        else:
            assert found.name is None, path.name
    assert fixtures == 5
    assert declared(ROOT / "tasks" / "visual_search.py").code is None


# --- Designing --------------------------------------------------------------------------------


def test_designing_needs_a_design_document():
    with pytest.raises(ValueError, match="design document"):
        _designing(design_documents=())
    for documents in (("wl-xcon",), ("wl-xcon:",), (":a.md",), DOCUMENT, [DOCUMENT]):
        with pytest.raises(ValueError, match="document"):
            _designing(design_documents=documents)
    assert _designing().design_documents == (DOCUMENT,)


def test_designing_needs_a_title():
    """A designing entry's page needs a name to show before the file exists (wl.works'
    ask, 2026-12-03): an empty or missing title is refused, and a title on every level is taken."""
    for title in ("", "   ", None, 3):
        with pytest.raises(ValueError, match="title"):
            _designing(title=title)
    with pytest.raises(TypeError):
        Designing(level="task", name="popout_search", design_documents=(DOCUMENT,))
    for level, extra in (("paradigm", {}), ("task", {}), ("config", {"task": "popout_search"})):
        entry = _designing(level=level, title="A plain title", **extra)
        assert (entry.level, entry.title) == (level, "A plain title")


def test_designing_refuses_a_level_name_or_task_that_cannot_be():
    for level in ("", "Task", "part", None):
        with pytest.raises(ValueError, match="level"):
            _designing(level=level)
    for name in BAD_NAMES:
        with pytest.raises(ValueError, match="name"):
            _designing(name=name)
    with pytest.raises(ValueError, match="names the task it will belong to"):
        _designing(level="config", name="standard")
    with pytest.raises(ValueError, match="task"):
        _designing(level="config", name="standard", task="Popout")
    for level in ("paradigm", "task"):
        with pytest.raises(ValueError, match="task"):
            _designing(level=level, task="popout_search")
    for designed_by in (["A"], ("",)):
        with pytest.raises(ValueError, match="designed_by"):
            _designing(designed_by=designed_by)
    entry = _designing(level="config", name="standard", task="popout_search",
                       designed_by=("A designer",))
    assert (entry.task, entry.designed_by) == ("popout_search", ("A designer",))


def test_designing_also_in_is_for_a_task_and_held_to_the_name_rule():
    """`home` and `also_in` say where a task is planned (§5.2, wl.works' ask, 2026-12-03): only on
    a task, each held to the name rule, `home` not among `also_in`, nothing listed twice."""
    for level, extra in (("config", {"task": "popout_search"}), ("paradigm", {})):
        with pytest.raises(ValueError, match="also_in"):
            _designing(level=level, also_in=("basics",), **extra)
        with pytest.raises(ValueError, match="home"):
            _designing(level=level, home="basics", **extra)
    with pytest.raises(ValueError, match="'A'"):
        _designing(also_in=("A",))
    with pytest.raises(ValueError, match="'A'"):
        _designing(home="A")
    with pytest.raises(ValueError, match="home"):
        _designing(home="basics", also_in=("attention", "basics"))
    with pytest.raises(ValueError, match="twice"):
        _designing(also_in=("basics", "basics"))
    for also_in in (["basics"], "basics", ("basics", 1)):
        with pytest.raises(ValueError, match="also_in"):
            _designing(also_in=also_in)
    entry = _designing(home="search_and_attention", also_in=("basics", "attention"))
    assert (entry.home, entry.also_in) == ("search_and_attention", ("basics", "attention"))
    assert _designing().home == "" and _designing().also_in == ()


def test_the_declarations_are_frozen():
    for built in (_paradigm(), _config(), _designing()):
        with pytest.raises(dataclasses.FrozenInstanceError):
            built.name = "other"  # type: ignore[misc]
