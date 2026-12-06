"""**`wlx describe --check`: the library's eight checks** (the paradigms design §5.6; the plan's
Task 5), and the index's `leftOut` with the retirement it guards (wl.works' review of Task 4,
ruled 2026-12-03).

Each test starts from a clean fixture library (`_clean`: Task 3's `tests/fixtures/library/`, copied
to `tmp_path` and given every declaration the checks ask for), makes it wrong in one way, reads the
exact lines `check_index` returns, and makes it right again, so each check is shown both failing
and passing. A line is led by its check's number and names the file (`"<n> <file>: <why>"`)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from wl_xcon import cli
from wl_xcon.library import check_index, describe, index_text, write_index

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "library"

BIB = """@article{a,
  author = {Ann, Alice B.},
  title = {On {OLED} panels},
  journal = {Journal of Fixtures},
  year = {2001},
  note = {checked 2026-12-03: full text},
}

@book{b,
  author = {{Fixture Body}},
  title = {Second},
  publisher = {Fixture Press},
  year = {2002},
  note = {checked 2026-12-03: abstract},
}
"""

ONE = '''"""**One**: a fixture task of the clean library, showing the dot and its twin [@a]."""

from parts import twin
from parts.dot import DOT, LUMINANCE, SIZE
from wl_xcon.task import After, On, Outcome, P, Param, Show, State, Task, Trial

looking = Trial(
    start="show",
    view="either",
    params=[LUMINANCE, SIZE, twin.OFFSET, Param("show_for", unit="s", low=0.0, start=1.0)],
    states=[
        State("show", enter=[Show(DOT), Show(twin.TWIN)],
              go=[On(After(P("show_for")), Outcome.CORRECT)]),
    ],
)

TASK = Task(
    structures={"looking": looking},
    default="looking",
    name="one",
    title="One",
    designed_by=("The lab",),
    design_documents=("wl-xcon:docs/one.md",),
    code=101,
    home="alpha",
    also_in=("beta",),
)
'''

TWO = '''"""**Two**: a fixture task of the clean library, showing the shared dot alone."""

import parts.dot
from wl_xcon.task import After, On, Outcome, P, Param, Show, State, Task, Trial

looking = Trial(
    start="show",
    view="either",
    params=[parts.dot.LUMINANCE, parts.dot.SIZE, Param("show_for", unit="s", low=0.0, start=1.0)],
    states=[
        State("show", enter=[Show(parts.dot.DOT)],
              go=[On(After(P("show_for")), Outcome.CORRECT)]),
    ],
)

TASK = Task(
    structures={"looking": looking},
    default="looking",
    name="two",
    title="Two",
    designed_by=("The lab",),
    design_documents=("wl-xcon:docs/two.md",),
    code=102,
    home="beta",
)
'''

#: A task whose plan plays a structure placing a spot by a setting with no start, which only a
#: condition or a starting value can give: its plain run starts, its plan's does not, unless the
#: config gives the setting a value.
THREE = '''"""**Three**: a fixture task with a plan whose spot needs a place."""

from parts.dot import DOT, LUMINANCE, SIZE
from wl_xcon.task import (After, Block, Condition, On, Outcome, P, Param, Plan, Polar, Show,
                          State, Stimulus, Task, Trial)

SPOT = Stimulus("spot", at=Polar(8.0, P("place")), looks=DOT.looks)
SHOW_FOR = Param("show_for", unit="s", low=0.0, start=1.0)
PLACE = Param("place", unit="deg", choices=(0.0, 180.0))

plain = Trial(start="show", view="either", params=[LUMINANCE, SIZE, SHOW_FOR],
              states=[State("show", enter=[Show(DOT)],
                            go=[On(After(P("show_for")), Outcome.CORRECT)])])
placed = Trial(start="show", view="either", params=[LUMINANCE, SIZE, SHOW_FOR, PLACE],
               states=[State("show", enter=[Show(SPOT)],
                             go=[On(After(P("show_for")), Outcome.CORRECT)])])

TASK = Task(
    structures={"plain": plain, "placed": placed},
    default="plain",
    plans={"both": Plan([Block("b", [Condition("c", {}, 5, structure="placed")])])},
    name="three",
    title="Three",
    designed_by=("The lab",),
    design_documents=("wl-xcon:docs/three.md",),
    code=103,
    home="alpha",
)
'''

STANDARD = '''"""The fixture task `one`'s standard config."""

from wl_xcon.library import Config

STANDARD = Config(
    name="standard",
    task="one",
    title="Standard",
    purpose="A dimmer dot than the task's own start.",
    settings={"dot_luminance": 30.0},
    designed_by=("The lab",),
)
'''

DESIGNING = '''"""What the clean library is designing."""

from wl_xcon.library import Designing

DOCS = ("wl-xcon:docs/designing.md",)

DESIGNING = (
    Designing(level="task", name="four", title="Four", design_documents=DOCS, home="alpha",
              also_in=("beta",)),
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


def _clean(at: Path) -> Path:
    """The fixture library with every declaration the eight checks ask for."""
    shutil.copytree(FIXTURE, at)
    _write(at / "tasks" / "one.py", ONE)
    _write(at / "tasks" / "two.py", TWO)
    _write(at / "tasks" / "one" / "standard.py", STANDARD)
    _write(at / "designing.py", DESIGNING)
    return at


@pytest.fixture()
def lib(tmp_path) -> Path:
    return _clean(tmp_path / "library")


@pytest.fixture()
def bib(tmp_path) -> Path:
    return _write(tmp_path / "references.bib", BIB)


def _check(lib: Path, bib: Path, *, earlier=None, against=None, written: object = True,
           ) -> list[str]:
    """The check's lines for `lib` as it now is: described against `earlier` and checked against
    `against` (by default the same), the written index the one `describe` writes (`True`), none
    (`None`), or the text given."""
    problems: list[str] = []
    built = describe(lib, references=bib, allocation=None, earlier=earlier, problems=problems)
    text = index_text(built) if written is True else written
    return check_index(lib, built, text, earlier if against is None else against,
                       problems=problems)


def _one_line(lines: list[str], check: int, file: str, *words: str) -> str:
    """The single line `lines` holds, led by `check` and `file`, with each of `words` in it."""
    assert len(lines) == 1, lines
    assert lines[0].startswith(f"{check} {file}: "), lines
    for word in words:
        assert word in lines[0], (word, lines)
    return lines[0]


def _index(lib: Path, bib: Path, *, earlier=None, problems=None) -> dict:
    return describe(lib, references=bib, allocation=None, earlier=earlier, problems=problems)


def test_a_clean_library_passes_and_exits_0(lib, bib, capsys):
    """The clean library fails no check; `wlx describe --check` writes nothing and exits 0 on it,
    and 1 with one line for a library made wrong in one way."""
    assert _check(lib, bib) == []
    assert cli.main(["describe", str(lib), "--references", str(bib)]) == 0
    index = lib / "tasks" / "index.json"
    before = index.read_bytes()
    capsys.readouterr()
    assert cli.main(["describe", str(lib), "--check", "--references", str(bib)]) == 0
    out = capsys.readouterr()
    assert "every check passes" in out.out
    assert index.read_bytes() == before

    _rewrite(lib / "tasks" / "two.py", '    title="Two",\n', "")
    assert cli.main(["describe", str(lib), "--check", "--references", str(bib)]) == 1
    out = capsys.readouterr()
    lines = out.out.splitlines()
    # The title is gone, so the index written before is no longer what describe writes.
    assert [line.split(":")[0] for line in lines] == ["1 tasks/index.json", "2 tasks/two.py"]
    assert "Traceback" not in out.out + out.err
    assert index.read_bytes() == before

    index.unlink()
    assert cli.main(["describe", str(lib), "--check", "--references", str(bib)]) == 1
    assert not index.exists()


def test_check_1_an_index_not_current(lib, bib):
    """No index, or one other than `describe` writes, fails check 1; the one it writes passes."""
    _one_line(_check(lib, bib, written=None), 1, "tasks/index.json", "no index")
    write_index(lib, _index(lib, bib))
    current = (lib / "tasks" / "index.json").read_text()
    assert _check(lib, bib, written=current) == []
    _rewrite(lib / "tasks" / "two.py", 'title="Two"', 'title="Two, retitled"')
    _one_line(_check(lib, bib, written=current), 1, "tasks/index.json", "line ")
    write_index(lib, _index(lib, bib))
    assert _check(lib, bib, written=(lib / "tasks" / "index.json").read_text()) == []


def test_check_2_names(lib, bib, tmp_path):
    """Check 2, each made wrong and right again: a name breaking the rule; a task declaring no
    name, title, designer or design document; a paradigm no summary; a name that is not a literal;
    `popout_search` beside `popoutsearch`; a retired name reused; a part's stem breaking the rule;
    a config whose name is not its file's stem."""
    two = lib / "tasks" / "two.py"
    for old, new, words in (
        ('name="two"', 'name="Two"', ("breaks the name rule",)),
        ('    name="two",\n', "", ("no name",)),
        ('    title="Two",\n', "", ("no title",)),
        ('    designed_by=("The lab",),\n', "", ("no designer",)),
        ('    design_documents=("wl-xcon:docs/two.md",),\n', "", ("no design document",)),
        ('name="two"', 'name="t" + "wo"', ("name", "literal")),
    ):
        _rewrite(two, old, new)
        _one_line(_check(lib, bib), 2, "tasks/two.py", *words)
        two.write_text(TWO)
        assert _check(lib, bib) == [], old

    beta = lib / "paradigms" / "beta.py"
    for old, new, words in (
            ('summary="The fixture library\'s second paradigm."', 'summary=""', ("no summary",)),
            ('name="beta"', 'name="be" + "ta"', ("name", "literal"))):
        _rewrite(beta, old, new)
        _one_line(_check(lib, bib), 2, "paradigms/beta.py", *words)
        shutil.copy(FIXTURE / "paradigms" / "beta.py", beta)
        assert _check(lib, bib) == []

    for name, code in (("popout_search", 104), ("popoutsearch", 105)):
        _write(lib / "tasks" / f"{name}.py",
               TWO.replace('name="two"', f'name="{name}"').replace("code=102", f"code={code}"))
    # The line names the level the two share (`_level_said`, which the full sweep of run
    # 47539866157 found no test reading): a task's by its word, a config's by its task.
    _one_line(_check(lib, bib), 2, "tasks/popout_search.py",
              "the task name 'popout_search' is the same name as 'popoutsearch'",
              "tasks/popoutsearch.py")
    (lib / "tasks" / "popoutsearch.py").unlink()
    assert _check(lib, bib) == []
    (lib / "tasks" / "popout_search.py").unlink()
    _write(lib / "tasks" / "one" / "stan_dard.py", STANDARD.replace('name="standard"',
                                                                   'name="stan_dard"'))
    _one_line(_check(lib, bib), 2, "tasks/one/stan_dard.py",
              "the config of the task 'one' name 'stan_dard' is the same name as 'standard'",
              "tasks/one/standard.py")
    (lib / "tasks" / "one" / "stan_dard.py").unlink()
    assert _check(lib, bib) == []

    earlier = _index(lib, bib)
    earlier["retired"] = [{"level": "task", "name": "two"}]
    _one_line(_check(lib, bib, earlier=earlier), 2, "tasks/two.py", "retired")
    earlier["retired"] = []
    assert _check(lib, bib, earlier=earlier) == []

    _write(lib / "parts" / "Dot2.py", '"""A part whose stem breaks the rule."""\n')
    _one_line(_check(lib, bib), 2, "parts/Dot2.py", "name rule")
    (lib / "parts" / "Dot2.py").unlink()
    assert _check(lib, bib) == []

    standard = lib / "tasks" / "one" / "standard.py"
    for new, words in (('name="usual"', ("'usual'",)),
                       ('name="stan" + "dard"', ("name", "literal"))):
        _rewrite(standard, 'name="standard"', new)
        _one_line(_check(lib, bib), 2, "tasks/one/standard.py", *words)
        standard.write_text(STANDARD)
        assert _check(lib, bib) == []


def test_check_2_unknown_citation_key(lib, bib):
    """A task's docstring, a paradigm's knowledge, a config's purpose and a config's docstring,
    each citing a key the bib does not hold: four lines led 2, each naming the file, the field and
    the key. Citing only keys it holds passes; a key it holds that nobody cites is nothing."""
    _rewrite(lib / "tasks" / "one.py", "[@a]", "[@nosuch]")
    _rewrite(lib / "paradigms" / "alpha.py", '    designed_by=("The lab",),\n',
             '    knowledge="What the lab knows [@nosuch].",\n    designed_by=("The lab",),\n')
    standard = lib / "tasks" / "one" / "standard.py"
    _rewrite(standard, "standard config.", "standard config [@nosuch].")
    _rewrite(standard, "own start.", "own start [@nosuch].")
    lines = _check(lib, bib)
    assert lines == [
        "2 paradigms/alpha.py: its knowledge cites @nosuch, which the reference library does "
        "not hold",
        "2 tasks/one.py: its docstring cites @nosuch, which the reference library does not hold",
        "2 tasks/one/standard.py: its docstring cites @nosuch, which the reference library does "
        "not hold",
        "2 tasks/one/standard.py: its purpose cites @nosuch, which the reference library does "
        "not hold",
    ]
    for path in (lib / "tasks" / "one.py", lib / "paradigms" / "alpha.py", standard):
        path.write_text(path.read_text().replace("@nosuch", "@a"))
    assert _check(lib, bib) == []


def test_check_3_paradigms_named(lib, bib):
    """A task with no home, a home or an also-in naming no paradigm file, and one naming a retired
    paradigm, each fail check 3."""
    two = lib / "tasks" / "two.py"
    _rewrite(two, '    home="beta",\n', "")
    _one_line(_check(lib, bib), 3, "tasks/two.py", "no home")
    two.write_text(TWO)
    _rewrite(two, 'home="beta"', 'home="gamma"')
    _one_line(_check(lib, bib), 3, "tasks/two.py", "'gamma'", "no file")
    two.write_text(TWO)
    _rewrite(lib / "tasks" / "one.py", 'also_in=("beta",)', 'also_in=("gamma",)')
    _one_line(_check(lib, bib), 3, "tasks/one.py", "'gamma'", "no file")
    (lib / "tasks" / "one.py").write_text(ONE)
    assert _check(lib, bib) == []

    earlier = _index(lib, bib)
    earlier["retired"] = [{"level": "paradigm", "name": "gamma"}]
    _rewrite(two, 'home="beta"', 'home="gamma"')
    _one_line(_check(lib, bib, earlier=earlier), 3, "tasks/two.py", "'gamma'", "retired")
    two.write_text(TWO)
    assert _check(lib, bib, earlier=earlier) == []


def test_check_4_configs(lib, bib):
    """Review Focus 1, check 4, each made wrong and right again: a config of another task; one in a
    folder named for no task; one setting what its task does not declare, or a bounded setting;
    a value `link._setting` would refuse; a value outside its setting's declared range (the
    controller's ruling of Task 3); and a value the pre-flight's starting values item refuses for
    one plan only."""
    standard = lib / "tasks" / "one" / "standard.py"
    for old, new, words in (
        ('task="one"', 'task="two"', ("'two'",)),
        ('{"dot_luminance": 30.0}', '{"gone": 1.0}', ("'gone'", "does not declare")),
        ('{"dot_luminance": 30.0}', '{"reward_correct": 1.0}', ("'reward_correct'", "bounded")),
        ('{"dot_luminance": 30.0}', '{"dot_luminance": True}', ("'dot_luminance'",)),
        ('{"dot_luminance": 30.0}', '{"dot_luminance": 90.0}', ("'dot_luminance'", "hard limit")),
    ):
        _rewrite(standard, old, new)
        _one_line(_check(lib, bib), 4, "tasks/one/standard.py", *words)
        standard.write_text(STANDARD)
        assert _check(lib, bib) == [], new

    ghost = _write(lib / "tasks" / "ghost" / "standard.py",
                   STANDARD.replace('task="one"', 'task="ghost"'))
    _one_line(_check(lib, bib), 4, "tasks/ghost/standard.py", "'ghost'", "no task")
    # A task file the parser cannot read could be the one the folder is named for: only its own
    # line is said until it reads.
    broken = _write(lib / "tasks" / "broken.py", "from wl_xcon.task import Task\nTask(\n")
    _one_line(_check(lib, bib), 2, "tasks/broken.py", "does not parse")
    broken.unlink()
    ghost.unlink()
    assert _check(lib, bib) == []

    _write(lib / "tasks" / "three.py", THREE)
    three = _write(lib / "tasks" / "three" / "standard.py",
                   STANDARD.replace('task="one"', 'task="three"')
                   .replace('{"dot_luminance": 30.0}', "{}"))
    _one_line(_check(lib, bib), 4, "tasks/three/standard.py", "plan 'both'", "'place'")
    _rewrite(three, "settings={}", 'settings={"place": 180.0}')
    assert _check(lib, bib) == []
    _rewrite(three, '{"place": 180.0}', '{"place": 90.0}')
    line = _one_line(_check(lib, bib), 4, "tasks/three/standard.py", "the plain run",
                     "plan 'both'")
    assert line.count("may only be one of") == 1, line


def test_check_5_codes(lib, bib):
    """A code outside 100-255; one shared by two live tasks; one a retired task held; one changed
    from the earlier index's; a task with none."""
    two = lib / "tasks" / "two.py"
    _rewrite(two, "code=102", "code=99")
    _one_line(_check(lib, bib), 5, "tasks/two.py", "99")
    _rewrite(two, "code=99", "code=101")
    _one_line(_check(lib, bib), 5, "tasks/one.py", "101", "tasks/two.py")
    _rewrite(two, "code=101", "code=102")
    assert _check(lib, bib) == []

    earlier = _index(lib, bib)
    earlier["retired"] = [{"level": "task", "name": "old", "taskCode": 104}]
    assert _check(lib, bib, earlier=earlier) == []
    _rewrite(two, "code=102", "code=104")
    lines = _check(lib, bib, earlier=earlier)
    assert len(lines) == 2 and all(line.startswith("5 tasks/two.py: ") for line in lines), lines
    assert sum("'old'" in line for line in lines) == 1, lines
    assert sum("102" in line and "104" in line for line in lines) == 1, lines
    _rewrite(two, "code=104", "code=102")
    assert _check(lib, bib, earlier=earlier) == []
    _rewrite(two, "    code=102,\n", "")
    _one_line(_check(lib, bib), 5, "tasks/two.py", "no code")
    two.write_text(TWO)
    assert _check(lib, bib) == []


def test_check_6_history(lib, bib):
    """A name the earlier index held, live or retired, that this index holds neither way fails
    check 6; `describe`, given that index, keeps every one."""
    earlier = _index(lib, bib)
    earlier["retired"] = [{"level": "task", "name": "zero"},
                          {"level": "config", "name": "old", "task": "one"}]
    (lib / "tasks" / "two.py").unlink()
    lines = _check(lib, bib, earlier=None, against=earlier)
    assert lines == [
        "6 tasks/index.json: the config 'old' of the task 'one' was in the earlier index and is "
        "neither listed nor retired in this one; a name never vanishes",
        "6 tasks/index.json: the task 'two' was in the earlier index and is neither listed nor "
        "retired in this one; a name never vanishes",
        "6 tasks/index.json: the task 'zero' was in the earlier index and is neither listed nor "
        "retired in this one; a name never vanishes",
    ]
    assert _check(lib, bib, earlier=earlier) == []


def test_check_7_designing(lib, bib):
    """An entry with no design document or no title; a designing task whose also-in names no
    paradigm file, or a retired one, the line naming both; an entry now built. A valid also-in
    passes."""
    designing = lib / "designing.py"
    for old, new, words in (
        ('name="delta", title="Delta", design_documents=DOCS',
         'name="delta", title="Delta", design_documents=()', ("design document",)),
        ('title="Delta"', 'title=""', ("title",)),
        ('also_in=("beta",)', 'also_in=("gamma",)', ("'four'", "'gamma'", "no file")),
        ('name="four"', 'name="two"', ("'two'", "tasks/two.py")),
    ):
        _rewrite(designing, old, new)
        _one_line(_check(lib, bib), 7, "designing.py", *words)
        designing.write_text(DESIGNING)
        assert _check(lib, bib) == [], new

    earlier = _index(lib, bib)
    earlier["retired"] = [{"level": "paradigm", "name": "gamma"}]
    _rewrite(designing, 'also_in=("beta",)', 'also_in=("gamma",)')
    _one_line(_check(lib, bib, earlier=earlier), 7, "designing.py", "'four'", "'gamma'",
              "retired")
    designing.write_text(DESIGNING)
    assert _check(lib, bib, earlier=earlier) == []


def test_check_8_imports(lib, bib):
    """A task or part importing anything but `wl_xcon`, `parts` and the standard library, read by
    the parser: `import os` passes; `import numpy`, `from tasks import x` and a relative import
    fail. A part importing what is not there fails its task's load too: two lines, two files."""
    two = lib / "tasks" / "two.py"
    _rewrite(two, "import parts.dot\n", "import os\nimport parts.dot\n")
    assert _check(lib, bib) == []
    for foreign, word in (("import numpy\n", "numpy"), ("from tasks import x\n", "tasks"),
                          ("from . import x\n", ".")):
        two.write_text(TWO.replace("import parts.dot\n", f"import parts.dot\n{foreign}"))
        _one_line(_check(lib, bib), 8, "tasks/two.py", f"it imports {word},")
    two.write_text(TWO)
    assert _check(lib, bib) == []

    twin = lib / "parts" / "twin.py"
    _rewrite(twin, "from parts import dot\n", "from parts import dot\nimport nosuchmodule\n")
    lines = _check(lib, bib)
    assert len(lines) == 2, lines
    assert lines[0].startswith("8 parts/twin.py: ") and "nosuchmodule" in lines[0]
    assert lines[1].startswith("8 tasks/one.py: part twin did not load")
    shutil.copy(FIXTURE / "parts" / "twin.py", twin)
    assert _check(lib, bib) == []


def test_a_part_that_cannot_load_is_one_failure_line(lib, bib, capsys):
    """Review Focus 4: a part that raises as it loads is one line, the task's, never a traceback,
    and `wlx describe --check` exits 1 with it."""
    _rewrite(lib / "parts" / "twin.py", "from parts import dot\n",
             "from parts import dot\nraise RuntimeError('broken twin')\n")
    assert _check(lib, bib) == [
        "8 tasks/one.py: part twin did not load: RuntimeError: broken twin"]
    capsys.readouterr()
    write_index(lib, _index(lib, bib))
    assert cli.main(["describe", str(lib), "--check", "--references", str(bib)]) == 1
    out = capsys.readouterr()
    assert out.out.splitlines() == [
        "8 tasks/one.py: part twin did not load: RuntimeError: broken twin"]
    assert "Traceback" not in out.out + out.err


def test_with_no_earlier_index_retired_starts_empty(lib, bib, capsys):
    """With no earlier index (no `--against`): `retired` is empty, nothing is history to keep, and
    the clean library passes; a retired name in the earlier one given is kept."""
    built = _index(lib, bib)
    assert built["retired"] == []
    assert _check(lib, bib, earlier=None) == []
    write_index(lib, built)
    assert cli.main(["describe", str(lib), "--check", "--references", str(bib)]) == 0
    earlier = dict(built, retired=[{"level": "task", "name": "zero"}])
    against = _write(lib.parent / "earlier.json", json.dumps(earlier))
    # The committed index is the first one, so against the earlier one it is not current.
    capsys.readouterr()
    assert cli.main(["describe", str(lib), "--check", "--against", str(against),
                     "--references", str(bib)]) == 1
    assert capsys.readouterr().out.splitlines()[0].startswith("1 tasks/index.json: ")
    assert _index(lib, bib, earlier=earlier)["retired"] == [{"level": "task", "name": "zero"}]


# --- `leftOut` and the retirement it guards (wl.works' review of Task 4, 2026-12-03) -----------

def test_left_out_lists_each_file_that_did_not_load(lib, bib):
    """`leftOut` is always present, `[]` when everything loaded, and holds the line of each task,
    part, config, paradigm or `designing.py` that did not; a citation key the bib lacks is no
    load failure. The check fails on it even when no problems are handed in."""
    clean = _index(lib, bib)
    assert clean["leftOut"] == []
    _rewrite(lib / "parts" / "twin.py", "from parts import dot\n",
             "from parts import dot\nraise RuntimeError('broken twin')\n")
    _rewrite(lib / "paradigms" / "beta.py", 'name="beta"', 'name="betta"')
    _write(lib / "designing.py", "DESIGNING = [1]\n")
    _rewrite(lib / "tasks" / "two.py", '"""**Two**', '"""**Two** [@nosuch]')
    problems: list[str] = []
    index = _index(lib, bib, problems=problems)
    assert [line.split(":")[0] for line in index["leftOut"]] == [
        "designing.py", "paradigms/beta.py", "tasks/one.py"]
    assert len(problems) == 4 and set(index["leftOut"]) < set(problems)
    lines = check_index(lib, index, index_text(index), None, problems=[])
    assert [line.split(":")[0] for line in lines] == [
        "2 paradigms/beta.py", "7 designing.py", "8 tasks/one.py"]


def test_a_name_left_out_is_never_retired(lib, bib):
    """A task whose file does not load keeps its name: it is in `leftOut`, its earlier entry is
    carried forward unchanged and nothing of it is retired, whether the parser reads its name or
    cannot read the file at all; fixed, it is live again and was never retired. A name whose file
    is really gone is retired, and stays retired when the file returns."""
    earlier = _index(lib, bib)
    # A snapshot, so a change made through the earlier index's own entry is seen.
    old_one = json.loads(json.dumps(next(t for t in earlier["tasks"] if t["name"] == "one")))
    one = lib / "tasks" / "one.py"
    for broken, said in (
            # A file raising as it runs is one line, not a traceback out of `describe`.
            (ONE.replace("TASK = Task(", "raise RuntimeError('broken')\nTASK = Task("),
             "tasks/one.py: it did not load: RuntimeError: broken"),
            # One the parser cannot read is carried by its file.
            (ONE.replace("TASK = Task(", "TASK = Task(("), "tasks/one.py: it does not parse: ")):
        one.write_text(broken)
        index = _index(lib, bib, earlier=earlier)
        assert len(index["leftOut"]) == 1 and index["leftOut"][0].startswith(said), index
        assert index["retired"] == []
        carried = next(task for task in index["tasks"] if task["name"] == "one")
        assert carried == old_one
        # A copy: what is done to the new index never reaches the earlier one.
        carried["configs"].clear()
        assert next(task for task in earlier["tasks"] if task["name"] == "one") == old_one
        # The next index, written against this one, still keeps the name.
        assert _index(lib, bib, earlier=index)["retired"] == []
        one.write_text(ONE)
        fixed = _index(lib, bib, earlier=index)
        assert fixed["leftOut"] == [] and fixed["retired"] == []
        assert fixed == _index(lib, bib, earlier=earlier)

    (lib / "tasks" / "two.py").unlink()
    gone = _index(lib, bib, earlier=earlier)
    assert gone["retired"] == [{"level": "task", "name": "two", "taskCode": 102}]
    _write(lib / "tasks" / "two.py", TWO)
    back = _index(lib, bib, earlier=gone)
    assert back["retired"] == gone["retired"]
    assert any(line.startswith("2 tasks/two.py: ") and "retired" in line
               for line in _check(lib, bib, earlier=gone))


def test_the_checks_read_the_index_they_are_given(lib, bib):
    """What a `Config`, a `Designing` entry and a `Task` refuse as they are built never reaches an
    index `describe` writes; the checks read the index they are given all the same (check 4's
    `link._setting`, as the plan asks), so each is said: a bounded setting, a value the console
    could not send, a code outside 100-255, a designing entry with no design document or title."""
    built = _index(lib, bib)
    assert check_index(lib, built, index_text(built), None, problems=[]) == []
    one = next(task for task in built["tasks"] if task["name"] == "one")
    one["configs"][0]["settings"] = {"reward_correct": 1.0, "dot_luminance": True}
    next(task for task in built["tasks"] if task["name"] == "two")["taskCode"] = 300
    four = next(entry for entry in built["designing"] if entry["name"] == "four")
    four["title"], four["designDocuments"] = " ", []
    lines = check_index(lib, built, index_text(built), None, problems=[])
    assert [line.split(":")[0] for line in lines] == [
        "2 tasks/two.py", "4 tasks/one/standard.py", "4 tasks/one/standard.py", "5 tasks/two.py",
        "7 designing.py", "7 designing.py"], lines
    # The code given is not the one the file's call declares (the whole-build review's I1).
    assert "declares the code 102" in lines[0] and "300" in lines[0]
    assert "'reward_correct', a bounded setting" in lines[1]
    assert "'dot_luminance' is a value the console could not send" in lines[2]
    assert "300" in lines[3]
    assert "no title" in lines[4] + lines[5] and "no design document" in lines[4] + lines[5]


# --- the parser's read held to the load (the whole-build review's I1) ---------------------------

#: **The review's first reproduction**: `tasks/three.py` builds its task in a helper, so the file
#: makes no `Task(...)` call in its own statements and the parser reads nothing, yet it loads as
#: the task `one`, code 103.
HELPER_BUILT = (TWO.replace("TASK = Task(\n", "def build(name, code):\n    return Task(\n")
                .replace('name="two"', "name=name").replace("code=102", "code=code")
                + '\nTASK = build("one", 103)\n')


def _replaced(text: str, call: str, **changed) -> str:
    """`text` with its `<call>(...)` wrapped in `dataclasses.replace(..., **changed)`: **the
    review's second reproduction**, a literal call the parser reads, and a load that is not it."""
    head = text.index(f"= {call}(\n")
    end = text.index("\n)\n", head) + 2
    given = ", ".join(f"{key}={value!r}" for key, value in changed.items())
    return ("import dataclasses\n" + text[:head] + f"= dataclasses.replace({call}(\n"
            + text[head + len(f"= {call}(\n"):end] + f", {given})\n" + text[end + 1:])


def test_a_task_built_by_a_helper_is_left_out_and_fails_check_2(lib, bib):
    """A task file whose `Task(...)` is no call in its own statements (I1's first reproduction)
    is in `leftOut` with one sentence, never passed over as a file that is no task, so check 2
    fails it; a file loading as no task is still passed over (Ruling 4)."""
    _write(lib / "tasks" / "three.py", HELPER_BUILT)
    index = _index(lib, bib)
    assert [task["file"] for task in index["tasks"]] == ["tasks/one.py", "tasks/two.py"]
    assert len(index["leftOut"]) == 1, index["leftOut"]
    said = index["leftOut"][0]
    assert said.startswith("tasks/three.py: its Task(...) is not a literal call at module level")
    assert "'one'" in said
    _one_line(_check(lib, bib), 2, "tasks/three.py", "not a literal call at module level")

    _write(lib / "tasks" / "three.py", '"""No task: a helper beside the tasks."""\n\nX = 1\n')
    assert _index(lib, bib)["leftOut"] == [] and _check(lib, bib) == []


@pytest.mark.parametrize("changed, words", [
    ({"name": "one"}, ("the name 'two'", "loads as 'one'")),
    ({"title": "Two, retitled"}, ("the title 'Two'", "loads as 'Two, retitled'")),
    ({"code": 104}, ("the code 102", "loads as 104")),
    ({"home": "alpha"}, ("the home 'beta'", "loads as 'alpha'")),
], ids=["name", "title", "code", "home"])
def test_a_task_declaring_other_than_it_loads_fails_check_2(lib, bib, changed, words):
    """**Check 2 holds the parser's read to the load** (I1's second reproduction): a task whose
    literal `Task(...)` call declares one name, title, code or home and whose file loads as
    another fails check 2, naming both; the name `one` is also `tasks/one.py`'s, a duplicate, and
    its config `standard` is then listed under both."""
    _write(lib / "tasks" / "two.py", _replaced(TWO, "Task", **changed))
    lines = _check(lib, bib)
    mine = [line for line in lines if line.startswith("2 tasks/two.py: ")]
    assert len(mine) == 1, lines
    for word in words:
        assert word in mine[0], (word, lines)
    duplicate = [line for line in lines if line.startswith(("2 tasks/one.py: ",
                                                            "2 tasks/one/standard.py: "))]
    assert len(duplicate) == (2 if "name" in changed else 0), lines
    assert len(lines) == len(mine) + len(duplicate), lines
    _write(lib / "tasks" / "two.py", TWO)
    assert _check(lib, bib) == []


def test_a_title_the_parser_cannot_read_is_not_check_2s(lib, bib):
    """**A title is compared only where the parser reads one** (the re-review's Minor 2): spec
    §5.2 makes names and a task's code literals, not titles, so a task, paradigm or config whose
    title is not a literal fails no check; one declared as a literal and loaded as another does
    (`test_a_task_declaring_other_than_it_loads_fails_check_2`)."""
    _rewrite(lib / "tasks" / "two.py", 'title="Two"', 'title="T" + "wo"')
    _rewrite(lib / "paradigms" / "beta.py", 'title="Beta"', 'title=f"{\'Beta\'}"')
    _rewrite(lib / "tasks" / "one" / "standard.py", 'title="Standard"', 'title="Stan" + "dard"')
    assert _check(lib, bib) == []


def test_a_paradigm_or_config_declaring_other_than_it_loads_fails_check_2(lib, bib):
    """The same rule for a `Paradigm(...)` and a `Config(...)` call: its title declared other than
    the file loads as fails check 2, naming both."""
    beta = lib / "paradigms" / "beta.py"
    beta.write_text(_replaced(beta.read_text(), "Paradigm", title="Beta, retitled"))
    _one_line(_check(lib, bib), 2, "paradigms/beta.py", "the title 'Beta'",
              "loads as 'Beta, retitled'")
    shutil.copy(FIXTURE / "paradigms" / "beta.py", beta)
    standard = lib / "tasks" / "one" / "standard.py"
    standard.write_text(_replaced(STANDARD, "Config", title="Standard, retitled"))
    _one_line(_check(lib, bib), 2, "tasks/one/standard.py", "the title 'Standard'",
              "loads as 'Standard, retitled'")
    standard.write_text(STANDARD)
    assert _check(lib, bib) == []
