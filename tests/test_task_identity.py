"""**A task's declared identity** (the paradigms design, §5.2-§5.3; the PI, 2026-11-20 and 2026-12-02):
its permanent `name`, plain `title`, who designed it, its design documents, its own `code`, its
`home` paradigm and the paradigms it is `also_in`. Each is defaulted, so every task written before
them is unchanged, and each is refused as the task is built where it cannot be. **Six of them move
no hash** (`declarations.IDENTITY`): a task's version is what it declares, not what it is called or
who wrote it. **`home` moves it**: the PI ruled a change of home a new version (answer 13)."""

from __future__ import annotations

import dataclasses
import hashlib
import os
from pathlib import Path

import pytest

from wl_xcon.cli import _load_task
from wl_xcon.declarations import IDENTITY, content, content_hash
from wl_xcon.library import declared
from wl_xcon.task import NAME_MAX, NAME_MIN, NAME_RULE, After, On, Outcome, State, Task, Trial

ROOT = Path(__file__).resolve().parents[1]

#: **Every task's content hash at Task 0** (`.superpowers/paradigms/hashes-T0.json`, computed by
#: `content_hash(cli._load_task(path))` at the paradigms branch after its merges of main b71281be,
#: drawings 73372a67 and lab-time e656e371): the seven fields arrive at their defaults and move none.
#: `calibration`'s is as the eye-calibration block left it (its key, its settings' starts and its one
#: declared size), merged 2026-12-23.
HASHES_T0 = {
    "adaptive_detection": "sha256:6292bc68ce117b20aba2e3fda852ef3493ea3116ff7e89aba71386508a468ab5",
    "calibration": "sha256:52c7a26e709a4a5c03e2a3866c16c3ebd868a73a3f4887909407fdf9becec823",
    "fixation_detection":
        "sha256:6a464d9c89f9d0227f68ab788f7e5857a1f8f751b38efbf5cdffad9089e76878",
    "visual_search": "sha256:f639465d5567be3cf37c616f0cb25da3b984274043756aaf4f046079acb3d827",
    "visual_search_training":
        "sha256:077b0e9b57ab584a0ecf991d7dbfa6a284d6c6ff1b5434c32b1ef8053620f2e1",
}
#: The pop-out's hash at Task 0, at wl-xtasks `drawings-revision` bd15a5b, and the SHA-256 of the two
#: files it was computed from there: the task file and the color set it loads. **Pinned only while
#: the checkout holds those bytes**: CI's checkout of wl-xtasks `main` holds an earlier pop-out, and
#: the migration (Tasks 11-13) changes the file on purpose; its pins through the migration are
#: `tests/test_popout_paradigm.py`'s (the plan's Ruling 6). What this test holds is that the same
#: files give the same hash after this task's change.
POPOUT_T0 = "sha256:938c7ecd3c2edca68a736c75836fbc28c6d66bbe24e8a26e8eb1e4031eb9d19f"
POPOUT_BYTES_T0 = {
    "tasks/popout_search.py": "fd5f9e433a1e501801cc1f8e54506d1fd54906cfe7e3d12bee2e6ddeaed49522",
    "stimuli/isohue.json": "9fd0c3d329b5dd85c088cbbe55cd65ec2f6445c280ae97a9dfc5287901ebb381",
}
#: **Its hash once it declares its home** (`tests/test_popout_paradigm.py`'s `POPOUT_HASH_3`,
#: computed in the plan's Task 13): the one move of the migration.
POPOUT_HASH_3 = "sha256:1ac7ab3c54db1bb70af7286eaf690f41b7f1219b4a9ee493f34d0901818c0ac1"
#: **The pop-out as the PI approved it on 2026-12-06** (BAS-01, BAS-06; wl-xtasks `popout-analysis`
#: a53bd3b), with its home: `test_popout_paradigm.py`'s `POPOUT_HASH_APPROVED`, which a checkout
#: declaring its home now holds in `POPOUT_HASH_3`'s place.
POPOUT_HASH_APPROVED = "sha256:cf56a51c55954ae8f8334b10deea2ce713cd5ab585e5320f63bfc935f577a960"
XTASKS = next((c for c in (ROOT / "wl-xtasks", ROOT.parent / "wl-xtasks")
               if (c / "tasks" / "popout_search.py").is_file()), None)

#: A value for each of the six identity fields, away from its default.
IDENTITIES = {
    "name": "popout_search",
    "title": "Pop-out search",
    "designed_by": ("A designer",),
    "design_documents": ("wl-xcon:docs/superpowers/specs/2026-11-07-popout-search-design.md",),
    "code": 100,
    "also_in": ("basics",),
}

#: Names the rule refuses (`task.NAME_RULE`, 2-48 characters): a capital, one character, a leading,
#: doubled or trailing underscore, 49 characters, a trailing newline Python's `$` would let by.
BAD_NAMES = ("A", "a", "_a", "a__b", "a_", "a" * 49, "ab\n", "a-b", "1a", "")
GOOD_NAMES = ("ab", "a" * 48, "popout_search", "a1_b2", "x9")


def _bare(**declared) -> Task:
    """A one-structure task, its identity fields as `declared`."""
    trial = Trial(start="wait", states=[State("wait", go=[On(After(1.0), Outcome.CORRECT)])])
    return Task({"wait": trial}, default="wait", **declared)


def test_the_identity_is_the_six_fields_and_the_rule_is_the_spec_s():
    assert IDENTITY == ("name", "title", "designed_by", "design_documents", "code", "also_in")
    assert (NAME_RULE.pattern, NAME_MIN, NAME_MAX) == (r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$", 2, 48)
    assert [spec.name for spec in dataclasses.fields(Task)][-7:] == [
        "name", "title", "designed_by", "design_documents", "code", "home", "also_in"]
    bare = _bare()
    assert (bare.name, bare.title, bare.designed_by, bare.design_documents, bare.code, bare.home,
            bare.also_in) == ("", "", (), (), 0, "", ())


def test_identity_fields_move_no_hash():
    bare = content_hash(_bare())
    for field, value in IDENTITIES.items():
        declared = _bare(**{field: value})
        assert getattr(declared, field) == value
        assert content_hash(declared) == bare, field
    assert content_hash(_bare(**IDENTITIES)) == bare
    # The reset is the hash's, never the task's: the task still declares them.
    assert content(_bare(**IDENTITIES)) == content(_bare())
    assert _bare(**IDENTITIES).name == "popout_search"


def test_home_moves_the_hash():
    bare = content_hash(_bare())
    home = content_hash(_bare(home="search_and_attention"))
    assert home != bare
    assert content_hash(_bare(home="basics")) not in (bare, home)
    # With every identity field set too, only the home moves it.
    assert content_hash(_bare(home="search_and_attention", **IDENTITIES)) == home


@pytest.mark.parametrize("name", sorted(HASHES_T0))
def test_every_existing_tasks_hash_is_unchanged(name):
    assert content_hash(_load_task(ROOT / "tasks" / f"{name}.py")) == HASHES_T0[name]


@pytest.mark.parametrize("name", sorted(HASHES_T0))
def test_reference_tasks_declare_their_stems(name):
    """**wl-xcon's five reference tasks are engine fixtures** (the lab's tasks are wl-xtasks'):
    each declares its file's stem as its `name`, a literal the parser reads (the rig judges
    duplicates by that read, Ruling 4), and no home, paradigm or code (the paradigms plan, Task
    10). A name moves no hash, so each is still Task 0's (`.superpowers/paradigms/hashes-T0.json`,
    held here as `HASHES_T0`)."""
    path = ROOT / "tasks" / f"{name}.py"
    fixtures = {p.stem for p in (ROOT / "tasks").glob("*.py") if "TASK = Task(" in p.read_text()}
    assert fixtures == set(HASHES_T0)
    task = _load_task(path)
    assert task.name == name
    assert (task.home, task.also_in, task.code) == ("", (), 0)
    read = declared(path)
    assert (read.name, read.literal, read.home, read.code) == (name, True, None, None)
    assert content_hash(task) == HASHES_T0[name]


def test_the_popouts_hash_is_task_0s_until_it_declares_its_home():
    """**Never skipped where a checkout is required** (the whole-build review's Minor 1; it skipped
    in every environment once no checkout held bd15a5b's bytes): the checkout's pop-out hashes to
    `POPOUT_T0` at every migration step before it declares its home -- Task 0's bytes among them,
    and the identity fields arriving move nothing -- and to `POPOUT_HASH_3` from it (the PI's
    answer 13: a home is part of what a task declares), since the PI's answers of 2026-12-06 the
    approved task's `POPOUT_HASH_APPROVED`. Task 0's bytes declare no home."""
    if XTASKS is None:
        if os.environ.get("WLX_REQUIRE_XTASKS") == "1":  # pragma: no cover - CI's
            pytest.fail("WLX_REQUIRE_XTASKS=1 but no wl-xtasks checkout holding "
                        "tasks/popout_search.py was found")
        pytest.skip("no wl-xtasks checkout holding tasks/popout_search.py")
    path = XTASKS / "tasks" / "popout_search.py"
    home = declared(path).home
    held = {name: hashlib.sha256((XTASKS / name).read_bytes()).hexdigest()
            for name in POPOUT_BYTES_T0}
    assert not (held == POPOUT_BYTES_T0 and home), "Task 0's bytes declare no home"
    assert content_hash(_load_task(path)) == (POPOUT_HASH_APPROVED if home else POPOUT_T0)


@pytest.mark.parametrize("bad", BAD_NAMES)
def test_a_task_refuses_a_bad_name_home_or_also_in(bad):
    for field, value in (("name", bad), ("home", bad), ("also_in", (bad,)),
                         ("also_in", ("basics", bad))):
        if bad == "" and field != "also_in":
            continue  # "" is the default: undeclared, never a broken name.
        with pytest.raises(ValueError) as refused:
            _bare(**{field: value})
        message = str(refused.value)
        assert field in message and message.count(". ") == 0, message


def test_a_good_name_home_and_also_in_are_built():
    for good in GOOD_NAMES:
        assert _bare(name=good, home=good, also_in=("zz",)).home == good
        assert _bare(also_in=("zz", good)).also_in == ("zz", good)


def test_home_in_also_in_is_refused():
    with pytest.raises(ValueError, match="home"):
        _bare(home="search_and_attention", also_in=("basics", "search_and_attention"))
    with pytest.raises(ValueError, match="twice"):
        _bare(also_in=("basics", "basics"))
    assert _bare(home="search_and_attention", also_in=("basics",)).also_in == ("basics",)
    # Not a tuple: refused as the task's other tuples are.
    for value in (["basics"], "basics"):
        with pytest.raises(ValueError, match="also_in"):
            _bare(also_in=value)


def test_a_code_outside_100_to_255_is_refused():
    for code in (0, 100, 255, 187):
        assert _bare(code=code).code == code
    for code in (1, 99, 256, -1, True, False, 100.0, "100"):
        with pytest.raises(ValueError, match="code"):
            _bare(code=code)


def test_design_documents_are_repository_colon_path():
    good = ("wl-xcon:docs/superpowers/specs/2026-12-02-paradigms-design.md",
            "wl-xtasks:tasks/popout_search.py", "a:b:c")
    assert _bare(design_documents=good).design_documents == good
    for bad in ("wl-xcon", ":docs/a.md", "wl-xcon:", ":", ""):
        with pytest.raises(ValueError, match="design document"):
            _bare(design_documents=(bad,))
    for bad in (["wl-xcon:docs/a.md"], "wl-xcon:docs/a.md", (1,)):
        with pytest.raises(ValueError, match="design_documents"):
            _bare(design_documents=bad)


def test_title_and_designed_by_are_text():
    assert _bare(title="Pop-out search", designed_by=("One", "Two")).designed_by == ("One", "Two")
    for field, bad in (("title", 3), ("title", None), ("designed_by", ["One"]),
                       ("designed_by", "One"), ("designed_by", ("",)), ("designed_by", (" ",)),
                       ("designed_by", (1,)), ("name", None), ("home", 1)):
        with pytest.raises(ValueError, match=field):
            _bare(**{field: bad})
