"""**`wlx describe`: the index wl.works reads** (the paradigms design §5.5; the plan's Task 4): every
task, part, config, paradigm and `DESIGNING` entry under a library root, written as
`tasks/index.json`, byte-exact (sorted keys, two-space indent, lists sorted by name, a final newline,
no timestamp), with each citation key resolved from the reference library into
`{key, authors, year, title, venue, doi, bibtex}`, and a key the library does not hold left out and
reported as one problem line.

The fixture library is `tests/fixtures/library/` (Task 3's), copied to `tmp_path` and given what an
index shows that Task 3's tests did not need (`_library`): a code, designers, design documents, an
event code and citations on `one`, a paradigm's knowledge citing, a config citing from its purpose
and its docstring, and designing entries at all three levels. Its references are a two-entry
library written beside it (`BIB`)."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

from wl_xcon import cli
from wl_xcon.cli import _load_allocation, _load_task, _load_task_parts
from wl_xcon.declarations import content_hash
from wl_xcon.library import (
    cited, config_version, describe, index_text, load_config, load_paradigm, paradigm_version,
    part_version, read_bib, write_index,
)
from wl_xcon.review import render_task

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "library"
LIBRARY_BIB = ROOT / "docs" / "references" / "library.bib"
ALLOCATION = ROOT / "tasks" / "allocation.py"

#: Two entries: `a` with a DOI and its own type, volume and pages, its venue its journal though it
#: names a publisher; `b` without a DOI, a book whose venue is its publisher and whose author is
#: corporate, with an `and` inside its braces.
BIB = """@article{a,
  author = {Ann, Alice B. and van Bee, C. and {The Lab}},
  title = {On {OLED} panels},
  journal = {Journal of Fixtures},
  publisher = {Fixture Society},
  year = {2001},
  volume = {3},
  pages = {10--20},
  doi = {10.1000/fixture.a},
  note = {checked 2026-12-03: full text},
}

@book{b,
  author = {{Fixture Standards and Methods Body}},
  title = {Second},
  publisher = {Fixture Press},
  year = {2002},
  note = {checked 2026-12-03: abstract},
}
"""

ONE = '''"""**One**: a fixture task of the fixture library, showing the shared dot and its twin
until the time to show them runs out [@b; @a].

It strobes one code as the dots come on, and its paradigm's ideas are the lab's [@a]."""

from parts import twin
from parts.dot import DOT, LUMINANCE, SIZE
from wl_xcon.task import After, Mark, On, Outcome, P, Param, Polar, Show, State, Task, Trial

looking = Trial(
    start="wait",
    view="either",
    params=[LUMINANCE, SIZE, twin.OFFSET,
            Param("show_for", unit="s", low=0.0, start=1.0, label="Show for",
                  help="How long the dots stay on."),
            Param("wait_for", unit="s", low=0.0, high=float("inf"), start=0.5),
            Param("place", unit="deg", choices=(Polar(8.0, 0.0), Polar(8.0, -90.0)),
                  start=Polar(8.0, -90.0))],
    states=[
        State("wait", go=[On(After(P("wait_for")), "show")]),
        State("show", enter=[Show(DOT), Show(twin.TWIN), Mark(4096)],
              go=[On(After(P("show_for")), Outcome.CORRECT)]),
    ],
)

TASK = Task(
    structures={"looking": looking},
    default="looking",
    name="one",
    title="One",
    designed_by=("The lab", "A. Designer"),
    design_documents=("wl-xcon:docs/one.md", "wl-xtasks:notes/a:b.md"),
    code=101,
    home="alpha",
    also_in=("gamma", "beta"),
)
'''

ALPHA = '''"""The fixture library's first paradigm, its docstring never published [@nosuch]."""

from wl_xcon.library import Paradigm

PARADIGM = Paradigm(
    name="alpha",
    title="Alpha",
    summary="The fixture library's first paradigm.",
    description="Home of the fixture task `one`.",
    knowledge="What the lab knows from it [@b].",
    design_considerations="A task in it shows a dot.",
    designed_by=("The lab",),
    design_documents=("wl-xcon:tests/test_describe.py",),
)
'''

STANDARD = '''"""The fixture task `one`'s standard config, after [@b] and again [@a]."""

from wl_xcon.library import Config

STANDARD = Config(
    name="standard",
    task="one",
    title="Standard",
    purpose="A dimmer dot than the task's own start [@a].",
    settings={"dot_luminance": 30, "twin_x": 4.5},
    designed_by=("The lab",),
)
'''

PLAIN = '''"""The fixture task `one`'s plain config."""

from wl_xcon.library import Config

PLAIN = Config(name="plain", task="one", title="Plain", purpose="Nothing cited.")
'''

DESIGNING = '''"""What the fixture library is designing."""

from wl_xcon.library import Designing

DOCS = ("wl-xcon:tests/test_describe.py",)

DESIGNING = (
    Designing(level="task", name="three", title="Three", design_documents=DOCS, home="alpha",
              also_in=("gamma", "beta"), designed_by=("The lab",)),
    Designing(level="task", name="four", title="Four", design_documents=("wl-xcon:docs/x:y.md",)),
    Designing(level="paradigm", name="delta", title="Delta", design_documents=DOCS),
    Designing(level="config", name="bright", title="Bright", task="one", design_documents=DOCS),
)
'''


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _rewrite(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert text.count(old) == 1, f"{old!r} is not in {path.name} exactly once"
    path.write_text(text.replace(old, new))


def _library(at: Path) -> Path:
    """The fixture library copied to `at`, with what the index shows written over it."""
    shutil.copytree(FIXTURE, at)
    _write(at / "tasks" / "one.py", ONE)
    _write(at / "paradigms" / "alpha.py", ALPHA)
    _write(at / "tasks" / "one" / "standard.py", STANDARD)
    _write(at / "tasks" / "one" / "plain.py", PLAIN)
    _write(at / "designing.py", DESIGNING)
    return at


@pytest.fixture()
def lib(tmp_path) -> Path:
    return _library(tmp_path / "library")


@pytest.fixture()
def bib(tmp_path) -> Path:
    return _write(tmp_path / "references.bib", BIB)


def _index(lib: Path, bib: Path, *, allocation=ALLOCATION, earlier=None, problems=None) -> dict:
    return describe(lib, references=bib, allocation=allocation, earlier=earlier,
                    problems=problems)


def _by_name(entries: list, name: str) -> dict:
    found = [entry for entry in entries if entry["name"] == name]
    assert len(found) == 1, f"{name!r} is listed {len(found)} times"
    return found[0]


TOP = {"schema", "paradigms", "tasks", "designing", "retired", "leftOut"}
TASK_KEYS = {"name", "title", "summary", "description", "references", "designedBy",
             "designDocuments", "paradigm", "version", "taskCode", "review", "settings",
             "eventCodes", "structure", "allocation", "file", "parts", "configs"}
PARADIGM_KEYS = {"name", "title", "summary", "description", "references", "designedBy",
                 "designDocuments", "knowledge", "designConsiderations", "version", "file"}
CONFIG_KEYS = {"name", "title", "designedBy", "purpose", "references", "version", "file",
               "settings"}
REFERENCE_KEYS = {"key", "authors", "year", "title", "venue", "doi", "bibtex"}
SETTING_KEYS = {"name", "label", "help", "unit", "start", "low", "high", "choices"}


def test_describe_writes_the_index_wl_works_reads(lib, bib, capsys):
    """Spec §5.5's shape, `schema` 1: every key the plan names, nothing more, at each level; and
    `wlx describe LIBRARY --references BIB --allocation PATH` writes it to `tasks/index.json`."""
    index = _index(lib, bib)
    assert set(index) == TOP
    assert index["schema"] == 1
    assert [task["name"] for task in index["tasks"]] == ["one", "two"]
    one, two = index["tasks"]
    assert set(one) == TASK_KEYS
    assert set(two) == TASK_KEYS - {"taskCode"}
    assert one["title"] == "One"
    assert one["summary"] == ("**One**: a fixture task of the fixture library, showing the shared "
                              "dot and its twin until the time to show them runs out [@b; @a].")
    assert one["description"] == ("It strobes one code as the dots come on, and its paradigm's "
                                  "ideas are the lab's [@a].")
    assert one["designedBy"] == ["The lab", "A. Designer"]
    assert one["version"] == content_hash(_load_task(lib / "tasks" / "one.py"))
    assert one["paradigm"] == {"home": "alpha", "alsoIn": ["beta", "gamma"]}
    assert two["paradigm"] == {"home": "beta", "alsoIn": []}
    assert one["file"] == "tasks/one.py" and two["file"] == "tasks/two.py"
    a, b = one["references"]
    assert set(a) == REFERENCE_KEYS and set(b) == REFERENCE_KEYS - {"doi"}
    assert [p["name"] for p in index["paradigms"]] == ["alpha", "beta"]
    alpha, beta = index["paradigms"]
    assert set(alpha) == set(beta) == PARADIGM_KEYS
    assert alpha == {
        "name": "alpha", "title": "Alpha", "summary": "The fixture library's first paradigm.",
        "description": "Home of the fixture task `one`.",
        "knowledge": "What the lab knows from it [@b].",
        "designConsiderations": "A task in it shows a dot.",
        "references": alpha["references"], "designedBy": ["The lab"],
        "designDocuments": [{"repository": "wl-xcon", "path": "tests/test_describe.py"}],
        "version": paradigm_version(load_paradigm(lib / "paradigms" / "alpha.py")),
        "file": "paradigms/alpha.py",
    }
    assert [r["key"] for r in alpha["references"]] == ["b"]
    for config in one["configs"]:
        assert set(config) == CONFIG_KEYS
    assert {"level", "name", "title", "designedBy", "designDocuments"} <= set(
        index["designing"][0])
    assert index["retired"] == []

    assert cli.main(["describe", str(lib), "--references", str(bib),
                     "--allocation", str(ALLOCATION)]) == 0
    written = (lib / "tasks" / "index.json").read_text()
    assert written == index_text(index)
    assert json.loads(written) == index
    assert "index.json" in capsys.readouterr().out


def test_settings_event_codes_and_structure(lib, bib):
    """The structured copy wl.works' task-pages spec §2 asks for: each setting's name, plain name,
    help, unit, start and range or choices, in the task's own order; each code with its event's
    name and the state that strobes it; the structures, their states and transitions."""
    one = _by_name(_index(lib, bib)["tasks"], "one")
    settings = {setting["name"]: setting for setting in one["settings"]}
    task = _load_task(lib / "tasks" / "one.py")
    assert [setting["name"] for setting in one["settings"]] == [p.name for p in task.params]
    for setting in one["settings"]:
        assert set(setting) == SETTING_KEYS
    assert settings["show_for"] == {"name": "show_for", "label": "Show for",
                                    "help": "How long the dots stay on.", "unit": "s",
                                    "start": 1.0, "low": 0.0, "high": None, "choices": []}
    assert settings["dot_luminance"]["high"] == 80.0
    # A polar start and choices as the record writes them: polar first, (x, y) beside, 0-360.
    assert settings["place"]["start"]["eccentricity"] == 8.0
    assert settings["place"]["start"]["direction"] == 270.0
    assert set(settings["place"]["start"]) == {"eccentricity", "direction", "x", "y"}
    assert [c["direction"] for c in settings["place"]["choices"]] == [0.0, 270.0]
    # A bound JSON cannot hold, an infinity, is no bound, and never `Infinity` in the file.
    assert settings["wait_for"]["high"] is None and settings["wait_for"]["low"] == 0.0
    assert "Infinity" not in index_text(_index(lib, bib))
    assert one["eventCodes"] == [{"code": 4096, "name": "FIX_ON", "structure": "looking",
                                  "state": "show"}]
    assert one["structure"] == {
        "default": "looking",
        "structures": {"looking": {"start": "wait", "states": [
            {"name": "wait", "unbounded": False,
             "transitions": [{"when": "After(wait_for)", "to": "show"}]},
            {"name": "show", "unbounded": False,
             "transitions": [{"when": "After(show_for)", "outcome": "correct"}]}]}},
    }
    two = _by_name(_index(lib, bib, allocation=None)["tasks"], "two")
    assert two["eventCodes"] == []
    unnamed = _by_name(_index(lib, bib, allocation=None)["tasks"], "one")["eventCodes"]
    assert unnamed == [{"code": 4096, "name": "", "structure": "looking", "state": "show"}]


def test_the_allocation_is_named_by_its_content(lib, bib, tmp_path):
    """`allocation` is what the entry was checked against, the same on every machine: `provisional`
    with none given, else its content's hash, which a copy elsewhere shares and a change moves."""
    assert _by_name(_index(lib, bib, allocation=None)["tasks"], "one")["allocation"] == "provisional"
    named = _by_name(_index(lib, bib)["tasks"], "one")["allocation"]
    assert named.startswith("sha256:")
    copy = shutil.copy(ALLOCATION, tmp_path / "elsewhere.py")
    assert _by_name(_index(lib, bib, allocation=Path(copy))["tasks"], "one")["allocation"] == named
    _rewrite(Path(copy), '4096: "FIX_ON"', '4096: "FIXATION_ON"')
    assert _by_name(_index(lib, bib, allocation=Path(copy))["tasks"], "one")["allocation"] != named


def test_the_index_is_byte_identical_twice(tmp_path, bib):
    """Twice in one process, and from two copies of the library at two paths: no timestamp, no
    path, no order a dict or a folder listing could give."""
    first = _library(tmp_path / "first")
    second = _library(tmp_path / "elsewhere" / "second")
    text = index_text(_index(first, bib))
    assert text == index_text(_index(first, bib))
    assert text == index_text(_index(second, bib))
    assert text.endswith("}\n") and not text.endswith("\n\n")
    assert text == json.dumps(json.loads(text), sort_keys=True, indent=2, ensure_ascii=True) + "\n"
    assert text.isascii()
    assert write_index(first, _index(first, bib)) == first / "tasks" / "index.json"
    assert (first / "tasks" / "index.json").read_bytes() == text.encode("ascii")


def test_every_list_is_sorted_by_name(lib, bib):
    """Tasks, paradigms, configs within their task, parts, designing entries, a task's `alsoIn`
    and references (by key) are sorted, whatever order the files declare or list them in: a task
    by its declared name, not its file's."""
    (lib / "tasks" / "one.py").rename(lib / "tasks" / "z_one.py")
    index = _index(lib, bib)
    assert [(t["name"], t["file"]) for t in index["tasks"]] == [("one", "tasks/z_one.py"),
                                                                ("two", "tasks/two.py")]
    one = _by_name(index["tasks"], "one")
    assert [c["name"] for c in one["configs"]] == ["plain", "standard"]
    assert [p["name"] for p in one["parts"]] == ["dot", "twin"]
    assert [(d["name"], d["level"]) for d in index["designing"]] == [
        ("bright", "config"), ("delta", "paradigm"), ("four", "task"), ("three", "task")]
    assert [r["key"] for r in one["references"]] == ["a", "b"]


def test_task_code_is_absent_when_zero(lib, bib):
    index = _index(lib, bib)
    assert _by_name(index["tasks"], "one")["taskCode"] == 101
    assert "taskCode" not in _by_name(index["tasks"], "two")
    assert '"taskCode": 0' not in index_text(index)


def test_review_is_render_task_as_generated(lib, bib, capsys):
    """`review` is `render_task`'s Markdown as `wlx review` prints it, against the same allocation,
    never edited."""
    for allocation in (ALLOCATION, None):
        one = _by_name(_index(lib, bib, allocation=allocation)["tasks"], "one")
        task = _load_task(lib / "tasks" / "one.py")
        assert one["review"] == render_task(task, _load_allocation(allocation).task_events)
        argv = ["review", str(lib / "tasks" / "one.py")]
        argv += ["--allocation", str(allocation)] if allocation else []
        assert cli.main(argv) == 0
        assert capsys.readouterr().out == one["review"] + "\n"
    assert "FIX_ON" in _by_name(_index(lib, bib)["tasks"], "one")["review"]


def test_a_task_lists_its_parts_and_configs_with_versions(lib, bib):
    """Each part the task's load read, a part's own part among them, by its file's version; each
    config in the task's folder by its version, its file, and its settings as the run receives them
    (a number as a float, so `30` and `30.0` write alike, as they are one version)."""
    index = _index(lib, bib)
    one, two = _by_name(index["tasks"], "one"), _by_name(index["tasks"], "two")
    dot, twin = lib / "parts" / "dot.py", lib / "parts" / "twin.py"
    assert one["parts"] == [{"name": "dot", "version": part_version(dot)},
                            {"name": "twin", "version": part_version(twin)}]
    assert two["parts"] == [{"name": "dot", "version": part_version(dot)}]
    assert _load_task_parts(lib / "tasks" / "one.py").parts == {
        p["name"]: p["version"] for p in one["parts"]}
    standard = _by_name(one["configs"], "standard")
    assert standard == {
        "name": "standard", "title": "Standard", "designedBy": ["The lab"],
        "purpose": "A dimmer dot than the task's own start [@a].",
        "references": standard["references"],
        "version": config_version(load_config(lib, "one", "standard")),
        "file": "tasks/one/standard.py",
        "settings": {"dot_luminance": 30.0, "twin_x": 4.5},
    }
    assert '"dot_luminance": 30.0' in index_text(index)
    assert _by_name(one["configs"], "plain")["settings"] == {}
    assert two["configs"] == []


def test_design_documents_are_written_as_repository_and_path(lib, bib):
    """Each `"<repository>:<path>"` split on its first colon, so a path holding a colon keeps it,
    in declared order, for a task, a paradigm and a designing entry alike."""
    index = _index(lib, bib)
    assert _by_name(index["tasks"], "one")["designDocuments"] == [
        {"repository": "wl-xcon", "path": "docs/one.md"},
        {"repository": "wl-xtasks", "path": "notes/a:b.md"}]
    assert _by_name(index["tasks"], "two")["designDocuments"] == []
    assert _by_name(index["paradigms"], "alpha")["designDocuments"] == [
        {"repository": "wl-xcon", "path": "tests/test_describe.py"}]
    assert _by_name(index["designing"], "four")["designDocuments"] == [
        {"repository": "wl-xcon", "path": "docs/x:y.md"}]


def test_references_resolve_from_the_bib(lib, bib):
    """A task's docstring's keys, and a paradigm's text fields' keys, each resolved to its entry:
    authors as the library writes each name, its year, title and venue (a journal, else a book's
    publisher), its DOI only where it has one; each key once, sorted. A docstring no published
    field reads (a paradigm's module's) cites nothing; nor does a task citing nothing."""
    index = _index(lib, bib)
    a, b = _by_name(index["tasks"], "one")["references"]
    assert {key: value for key, value in a.items() if key != "bibtex"} == {
        "key": "a", "authors": ["Ann, Alice B.", "van Bee, C.", "{The Lab}"], "year": "2001",
        "title": "On {OLED} panels", "venue": "Journal of Fixtures", "doi": "10.1000/fixture.a"}
    assert {key: value for key, value in b.items() if key != "bibtex"} == {
        "key": "b", "authors": ["{Fixture Standards and Methods Body}"], "year": "2002",
        "title": "Second",
        "venue": "Fixture Press"}
    assert _by_name(index["tasks"], "two")["references"] == []
    assert [r["key"] for r in _by_name(index["paradigms"], "alpha")["references"]] == ["b"]
    assert _by_name(index["paradigms"], "beta")["references"] == []


def test_a_config_cites_from_its_purpose_and_its_docstring(lib, bib, tmp_path):
    """`standard`'s purpose cites `a`, its module docstring `b` and `a` again: its references are
    `a` and `b`, once each, sorted; `plain` cites nothing and has `[]`. The docstring is read by the
    parser and is no field of the `Config`, so its version is the same without it."""
    one = _by_name(_index(lib, bib)["tasks"], "one")
    assert [r["key"] for r in _by_name(one["configs"], "standard")["references"]] == ["a", "b"]
    assert _by_name(one["configs"], "plain")["references"] == []
    with_docstring = config_version(load_config(lib, "one", "standard"))
    path = lib / "tasks" / "one" / "standard.py"
    _rewrite(path, '"""The fixture task `one`\'s standard config, after [@b] and again [@a]."""\n',
             "")
    assert config_version(load_config(lib, "one", "standard")) == with_docstring
    one = _by_name(_index(lib, bib)["tasks"], "one")
    assert [r["key"] for r in _by_name(one["configs"], "standard")["references"]] == ["a"]
    assert _by_name(one["configs"], "standard")["version"] == with_docstring


def _entry_text(bib_text: str, key: str) -> str:
    """The bib's own lines for `key`, from `@type{key,` through the `}` that closes it."""
    lines = bib_text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith("@") and
                 line.split("{", 1)[1].startswith(key + ","))
    end = next(i for i in range(start, len(lines)) if lines[i].strip() == "}")
    return "\n".join(lines[start:end + 1])


def test_each_reference_carries_its_key_and_raw_bibtex(lib, bib, tmp_path):
    """Every reference a task, a paradigm and a config cite carries its key and the bib's own text
    of its entry, byte for byte, `@<type>{<key>,` to `}`, which `read_bib` reads back to the same
    fields; a key cited from two places carries one `bibtex`."""
    index = _index(lib, bib)
    one = _by_name(index["tasks"], "one")
    places = {
        "task": one["references"],
        "paradigm": _by_name(index["paradigms"], "alpha")["references"],
        "config": _by_name(one["configs"], "standard")["references"],
    }
    entries = read_bib(bib)
    seen: dict[str, str] = {}
    for where, references in places.items():
        assert references, where
        for reference in references:
            key = reference["key"]
            assert reference["bibtex"] == _entry_text(BIB, key) == entries[key]["raw"]
            assert reference["bibtex"].startswith(f"@{entries[key]['type']}{{{key},")
            assert reference["bibtex"].endswith("}") and not reference["bibtex"].endswith("\n")
            again = read_bib(_write(tmp_path / f"{where}-{key}.bib", reference["bibtex"] + "\n"))
            assert again == {key: entries[key]}
            assert seen.setdefault(key, reference["bibtex"]) == reference["bibtex"]
    assert set(seen) == {"a", "b"}
    assert "volume = {3}" in seen["a"] and "pages = {10--20}" in seen["a"]


def test_an_unknown_citation_key_is_left_out_and_reported(lib, bib):
    """A task's docstring, a paradigm's description and a config's purpose each citing `[@nosuch]`:
    no `references` holds it, `describe` does not raise, `problems` has one line for each place,
    naming its file, its field and the key, and the index is still the same bytes twice."""
    _rewrite(lib / "tasks" / "one.py", "runs out [@b; @a].", "runs out [@b; @a; @nosuch].")
    _rewrite(lib / "paradigms" / "alpha.py", "task `one`.", "task `one` [@nosuch].")
    _rewrite(lib / "tasks" / "one" / "standard.py", "own start [@a].", "own start [@nosuch].")
    problems: list[str] = []
    index = _index(lib, bib, problems=problems)
    assert "nosuch" not in json.dumps(
        [index["tasks"], index["paradigms"]], sort_keys=True).replace("@nosuch", "")
    for references in _all_references(index):
        assert "nosuch" not in [r["key"] for r in references]
    assert problems == [
        "paradigms/alpha.py: its description cites @nosuch, which the reference library does "
        "not hold",
        "tasks/one.py: its docstring cites @nosuch, which the reference library does not hold",
        "tasks/one/standard.py: its purpose cites @nosuch, which the reference library does not "
        "hold",
    ]
    again: list[str] = []
    assert index_text(_index(lib, bib, problems=again)) == index_text(index)
    assert again == problems


def _all_references(index: dict) -> list:
    found = [p["references"] for p in index["paradigms"]]
    for task in index["tasks"]:
        found.append(task["references"])
        found.extend(config["references"] for config in task["configs"])
    return found


def test_designing_entries_carry_title_and_optional_also_in(lib, bib):
    """Every designing entry has its `title`; a designing task its `home` and, when it has any, its
    `alsoIn`, sorted; a task without writes no `alsoIn`; a config its `task`; a paradigm and a
    config no `alsoIn` and no `home`."""
    designing = {entry["name"]: entry for entry in _index(lib, bib)["designing"]}
    assert all(entry["title"] for entry in designing.values())
    assert designing["three"] == {
        "level": "task", "name": "three", "title": "Three", "designedBy": ["The lab"],
        "designDocuments": [{"repository": "wl-xcon", "path": "tests/test_describe.py"}],
        "home": "alpha", "alsoIn": ["beta", "gamma"]}
    assert designing["four"] == {
        "level": "task", "name": "four", "title": "Four", "designedBy": [],
        "designDocuments": [{"repository": "wl-xcon", "path": "docs/x:y.md"}], "home": ""}
    assert designing["delta"] == {
        "level": "paradigm", "name": "delta", "title": "Delta", "designedBy": [],
        "designDocuments": [{"repository": "wl-xcon", "path": "tests/test_describe.py"}]}
    assert designing["bright"] == {
        "level": "config", "name": "bright", "title": "Bright", "task": "one", "designedBy": [],
        "designDocuments": [{"repository": "wl-xcon", "path": "tests/test_describe.py"}]}


def test_the_bib_reader_matches_check_references():
    """`read_bib` reads every entry of `docs/references/library.bib` as `tools/check_references.py`'s
    parser does, type, key and fields alike, and its `raw` is the entry's text from the parser's
    `Entry.line` through its closing `}`; and refuses what that parser refuses."""
    spec = importlib.util.spec_from_file_location("wlx_check_references_describe",
                                                  ROOT / "tools" / "check_references.py")
    refs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = refs
    try:
        spec.loader.exec_module(refs)
        text = LIBRARY_BIB.read_text(encoding="utf-8")
        entries = refs.parse(text)
        read = read_bib(LIBRARY_BIB)
        assert len(read) == len(entries) > 200
        lines = text.splitlines()
        for entry in entries:
            ours = read[entry.key]
            assert (ours["type"], ours["fields"]) == (entry.type, entry.fields)
            end = next(i for i in range(entry.line, len(lines) + 1)
                       if lines[i - 1].strip() == "}")
            assert ours["raw"] == "\n".join(lines[entry.line - 1:end])
        upper = "@Article{x,\n  Title = {T},\n}\n"
        with pytest.raises(refs.Malformed):
            refs.parse(upper)
        upper = "@Article{x,\n  title = {T},\n}\n"
        assert read_bib_text(upper)["x"]["type"] == refs.parse(upper)[0].type == "article"
        for bad in ("@article{x,\n  title = {T},\n", '@article{x,\n  title = "T",\n}\n',
                    "@article{x,\n  title = {T},\n  title = {U},\n}\n",
                    "% c\n@article{x,\n}\n", "@article{x,\n  year = 2000,\n}\n",
                    "@article{x,\n  title = {T} x},\n}\n"):
            with pytest.raises(refs.Malformed):
                refs.parse(bad)
            with pytest.raises(ValueError):
                read_bib_text(bad)
    finally:
        sys.modules.pop(spec.name, None)


def read_bib_text(text: str) -> dict:
    """`read_bib` of `text`, through a scratch file."""
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        return read_bib(_write(Path(folder) / "x.bib", text))


def test_a_key_given_twice_in_the_bib_is_refused(tmp_path):
    """One key is one entry: a library naming a key twice cannot say which a citation means."""
    with pytest.raises(ValueError, match="'a' twice"):
        read_bib(_write(tmp_path / "x.bib", BIB + "\n" + BIB.split("\n\n")[0] + "\n"))


def test_citations_are_read_as_test_references_reads_them():
    """`cited` reads keys as `tests/test_references.py`'s `citations` does, in first-cited order,
    each once: over its own examples and over every document in `docs/`."""
    spec = importlib.util.spec_from_file_location("wlx_test_references_describe",
                                                  ROOT / "tests" / "test_references.py")
    theirs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = theirs
    try:
        spec.loader.exec_module(theirs)

        def expected(text: str) -> list[str]:
            keys: list[str] = []
            for _, key in theirs.citations(text):
                if key not in keys:
                    keys.append(key)
            return keys

        samples = [
            "Prose cites [@alpha1990one] and [see @beta1991two, p. 3; -@gamma1992three].",
            "A code span `[@delta1993four]` is not a citation, nor [mail a@b.org], nor @dataclass.",
            "```\n[@zeta1995six]\n```\n[@b; @a] and [@a] again, @{Smith:2020/a}, and @{}.",
            "[see,@Doe99] [see (@{Roe99})] @nc3rs2012refining says",
        ]
        documents = sorted((ROOT / "docs").rglob("*.md"))
        assert len(documents) > 20
        for text in samples + [path.read_text(encoding="utf-8") for path in documents]:
            assert cited(text) == expected(text)
        assert cited(samples[2]) == ["b", "a", "Smith:2020/a", ""]
    finally:
        sys.modules.pop(spec.name, None)


def test_retired_is_carried_and_a_removed_name_joins_it(lib, bib):
    """`retired` is the earlier index's, each entry kept, and each name the earlier index listed
    live that is now gone joins it: a task, a paradigm and a config (with its task), each once,
    sorted by name; with no earlier index it is empty."""
    earlier = _index(lib, bib)
    assert earlier["retired"] == []
    # `two` listed live and retired at once (a retired name reused, which check 2 fails): once.
    earlier["retired"] = [{"level": "task", "name": "zero"},
                          {"level": "config", "name": "old", "task": "two"},
                          {"level": "task", "name": "two"}]
    (lib / "tasks" / "two.py").unlink()
    (lib / "tasks" / "one" / "plain.py").unlink()
    (lib / "paradigms" / "beta.py").unlink()
    later = _index(lib, bib, earlier=earlier)
    assert later["retired"] == [
        {"level": "paradigm", "name": "beta"},
        {"level": "config", "name": "old", "task": "two"},
        {"level": "config", "name": "plain", "task": "one"},
        {"level": "task", "name": "two"},
        {"level": "task", "name": "zero"},
    ]
    assert _index(lib, bib, earlier=later)["retired"] == later["retired"]
    _write(lib / "tasks" / "one" / "plain.py", PLAIN)
    assert {"level": "config", "name": "plain", "task": "one"} in _index(
        lib, bib, earlier=later)["retired"]


def test_a_task_gone_takes_its_configs_into_retired(lib, bib):
    """A config is retired with its task: the earlier index listed it under a task now gone."""
    earlier = _index(lib, bib)
    (lib / "tasks" / "one.py").unlink()
    retired = _index(lib, bib, earlier=earlier)["retired"]
    assert {"level": "config", "name": "standard", "task": "one"} in retired
    # With the code it held, so check 5 can refuse the code to a later task (Task 5).
    assert {"level": "task", "name": "one", "taskCode": 101} in retired


def test_a_file_that_does_not_load_is_one_problem_line(lib, bib):
    """A task whose part raises, a config, a paradigm and `designing.py` that do not load are each
    left out with one line naming the file, never a traceback; the rest is described."""
    _rewrite(lib / "parts" / "twin.py", "from parts import dot\n",
             "from parts import dot\nraise RuntimeError('broken twin')\n")
    _rewrite(lib / "paradigms" / "beta.py", 'name="beta"', 'name="betta"')
    _rewrite(lib / "tasks" / "one" / "plain.py", 'task="one"', 'task="two"')
    _write(lib / "designing.py", "DESIGNING = [1]\n")
    _write(lib / "tasks" / "broken.py", "from wl_xcon.task import Task\nTask(\n")
    problems: list[str] = []
    index = _index(lib, bib, problems=problems)
    assert [task["name"] for task in index["tasks"]] == ["two"]
    assert [p["name"] for p in index["paradigms"]] == ["alpha"]
    assert index["designing"] == []
    assert len(problems) == 4
    assert problems[0].startswith("designing.py: ")
    assert problems[1].startswith("paradigms/beta.py: it declares the name 'betta'")
    assert problems[2].startswith("tasks/broken.py: ")
    assert problems[3].startswith("tasks/one.py: part twin did not load: RuntimeError: broken twin")
    assert str(lib) not in "\n".join(problems)


def test_a_task_that_cannot_be_hashed_is_one_problem_line(lib, bib, monkeypatch):
    """A task whose content the hash cannot read is left out with one line, as `wlx review` says
    such a content, never a traceback."""
    from wl_xcon import declarations

    real = declarations.content_hash

    def unreadable(task):
        if task.name == "two":
            raise TypeError("'object' is not a declaration the task's content hash can read")
        return real(task)

    monkeypatch.setattr(declarations, "content_hash", unreadable)
    problems: list[str] = []
    assert [t["name"] for t in _index(lib, bib, problems=problems)["tasks"]] == ["one"]
    assert problems == ["tasks/two.py: its content cannot be hashed: 'object' is not a "
                        "declaration the task's content hash can read"]


def test_a_config_of_a_task_that_loads_but_not_itself_is_one_line(lib, bib):
    _rewrite(lib / "tasks" / "one" / "plain.py", 'task="one"', 'task="two"')
    problems: list[str] = []
    one = _by_name(_index(lib, bib, problems=problems)["tasks"], "one")
    assert [c["name"] for c in one["configs"]] == ["standard"]
    assert problems == ["tasks/one/plain.py: it belongs to the task 'two', not 'one', whose "
                        "folder it is in"]


def test_a_file_declaring_no_task_is_passed_over(lib, bib):
    """`tasks/` may hold files that are not tasks (wl-xcon's `rig.py`, an allocation): a file
    making no `Task(...)` call is no entry and no problem (the plan's Ruling 4)."""
    shutil.copy(ALLOCATION, lib / "tasks" / "allocation.py")
    problems: list[str] = []
    index = _index(lib, bib, problems=problems)
    assert [task["name"] for task in index["tasks"]] == ["one", "two"]
    assert problems == []


def test_describe_reads_wl_xcons_own_tasks():
    """wl-xcon's own `tasks/`, its fixtures with appearances, polar positions and plans, and its
    non-task files: each task described, none named, nothing a problem, JSON throughout."""
    problems: list[str] = []
    index = describe(ROOT, references=LIBRARY_BIB, allocation=ALLOCATION, earlier=None,
                     problems=problems)
    assert problems == []
    assert sorted(task["file"] for task in index["tasks"]) == [
        "tasks/adaptive_detection.py", "tasks/calibration.py", "tasks/fixation_detection.py",
        "tasks/visual_search.py", "tasks/visual_search_training.py"]
    assert all(task["settings"] and task["structure"]["structures"] for task in index["tasks"])
    assert index["paradigms"] == [] and index["designing"] == []
    assert json.loads(index_text(index)) == index


def test_wlx_describe_refuses_what_it_cannot_read(lib, bib, tmp_path, capsys):
    """A library with no `tasks/` folder, a references file or an earlier index that is not
    there or not read, each one sentence; a library with problems is written and exits 1, each
    problem printed."""
    def run(*argv: str) -> int:
        return cli.main(["describe", *argv])

    with pytest.raises(SystemExit, match="no tasks/ folder"):
        run(str(tmp_path / "nowhere"), "--references", str(bib))
    with pytest.raises(SystemExit, match="--references"):
        run(str(lib), "--references", str(tmp_path / "none.bib"))
    with pytest.raises(SystemExit, match="line 2"):
        run(str(lib), "--references", str(_write(tmp_path / "bad.bib", "@article{x,\nno\n}\n")))
    with pytest.raises(SystemExit, match="--against"):
        run(str(lib), "--references", str(bib), "--against", str(_write(tmp_path / "e.json", "[")))
    capsys.readouterr()
    earlier = _write(tmp_path / "earlier.json", index_text(_index(lib, bib)))
    (lib / "tasks" / "two.py").unlink()
    _rewrite(lib / "tasks" / "one.py", "runs out [@b; @a].", "runs out [@nosuch].")
    assert run(str(lib), "--references", str(bib), "--allocation", str(ALLOCATION),
               "--against", str(earlier)) == 1
    said = capsys.readouterr()
    assert "tasks/one.py: its docstring cites @nosuch" in said.err
    written = json.loads((lib / "tasks" / "index.json").read_text())
    assert {"level": "task", "name": "two"} in written["retired"]
