"""**The pop-out's migration onto the paradigm layer** (the paradigms design §5.12; its plan's Tasks
11-13 and Rulings 6 and 7). wl-xtasks' `tasks/popout_search.py` moves in three commits: **step 1**,
its fixation point, its ring and its next-saccade answer move into the library's shared `parts/`;
**step 2**, it declares its name, title, designers, design documents and code; **step 3**, its home
paradigm. **Its content hash and its review hold through steps 1 and 2** -- the built task is the
one it was, which is the proof the move changed no setting, value, label or behavior -- and move
once, at step 3, the hash alone.

**Dual-state** (Ruling 6): wl-xcon's CI checks out wl-xtasks' branch named like ours, else its
`main`, which holds the pop-out before or after any step while the two repositories merge in turn.
So each test reads which step the checkout holds (`_step`) and asserts that step's pins, never
skipping one. Once both have merged, one wl-xcon commit drops the steps before the last (the plan's
Task 15)."""

from __future__ import annotations

import ast
import hashlib
import os
import sys
from pathlib import Path

import pytest

from wl_xcon.cli import _load_task, _load_task_parts
from wl_xcon.declarations import content_hash
from wl_xcon.library import _foreign_imports, declared
from wl_xcon.review import render_task

ROOT = Path(__file__).resolve().parents[1]
#: Where a wl-xtasks checkout is looked for, as `tests/test_popout_search.py` looks: the link at
#: `<repo>/wl-xtasks`, CI's checkout there, or a checkout beside this repository.
XTASKS = next((c for c in (ROOT / "wl-xtasks", ROOT.parent / "wl-xtasks")
               if (c / "tasks" / "popout_search.py").is_file()), None)

#: **The pop-out's content hash before the migration** (step 0): `content_hash(cli._load_task(
#: path))`, computed 2026-12-05 at the start of the plan's Task 11, from wl-xcon `paradigms`
#: 38f4c704 and wl-xtasks `drawings-revision` bd15a5b (the T0 ruling: wl-xtasks' work branches from
#: it, not from its `main`), before any wl-xtasks edit. It is Task 0's
#: (`.superpowers/paradigms/hashes-T0.json`, `tests/test_task_identity.py`'s `POPOUT_T0`).
POPOUT_HASH_0 = "sha256:938c7ecd3c2edca68a736c75836fbc28c6d66bbe24e8a26e8eb1e4031eb9d19f"
#: **Its review before the migration** (Ruling 7): the SHA-256 of `review.render_task(task)`'s
#: text, UTF-8, its content hash replaced by the literal `HASH`, so only the hash line may move at
#: step 3; computed with `POPOUT_HASH_0`. `render_task` renders none of the identity fields.
POPOUT_REVIEW_0 = "sha256:ce580cc4d8e4889bc3ca11abe34c9220ff762d2b53529e043417e8b14eacfa8f"
#: **The parts the pop-out imports from step 1** (§5.12): its fixation point's two looks and their
#: hues (`fixation`), its ring of discs with its layouts and target place (`ring`), and the next
#: saccade's answer (`next_saccade`). The catch's answer and the four special kinds stay in the task.
PARTS = ("fixation", "next_saccade", "ring")


def _xtasks() -> Path:
    if XTASKS is None:
        if os.environ.get("WLX_REQUIRE_XTASKS") == "1":  # pragma: no cover - CI's
            pytest.fail("WLX_REQUIRE_XTASKS=1 but no wl-xtasks checkout holding "
                        "tasks/popout_search.py was found")
        pytest.skip("no wl-xtasks checkout holding tasks/popout_search.py")
    return XTASKS


def _step(root: Path) -> int:
    """**Which migration step `root` holds** (Ruling 6), read from the checkout, never run: 3 where
    the pop-out declares a home, 2 where it declares a name, 1 where the library has `parts/`, and
    0 otherwise."""
    said = declared(root / "tasks" / "popout_search.py")
    if said.home:
        return 3
    if said.name is not None:
        return 2
    return 1 if (root / "parts").is_dir() else 0


def _review_pin(task) -> str:
    """Ruling 7's review pin: `render_task`'s text with its content hash, shown once, as `HASH`."""
    text = render_task(task)
    hashed = content_hash(task)
    assert text.count(hashed) == 1, "the review shows its content hash once"
    return "sha256:" + hashlib.sha256(text.replace(hashed, "HASH").encode("utf-8")).hexdigest()


def test_the_popouts_hash_and_review_are_pinned():
    """Steps 0, 1 and 2 hold the pop-out's hash and review byte for byte (§5.12): the parts move
    and the identity fields arrive, and the built task is the one it was."""
    root = _xtasks()
    step = _step(root)
    if step >= 3:
        pytest.fail("the checkout's pop-out declares its home (step 3); its pin is the plan's "
                    "Task 13's POPOUT_HASH_3, which this file does not hold yet")
    task = _load_task(root / "tasks" / "popout_search.py")
    assert (step, content_hash(task), _review_pin(task)) == (step, POPOUT_HASH_0, POPOUT_REVIEW_0)


def test_the_popout_loads_its_three_parts_with_versions():
    """From step 1 the pop-out's load reads exactly its three parts, each from the checkout's
    `parts/`, each by the SHA-256 of its file's bytes (§5.3), and leaves no module behind and
    nothing written beside them (§5.4). Before it, the load reads none."""
    root = _xtasks()
    step = _step(root)
    loaded = _load_task_parts(root / "tasks" / "popout_search.py")
    if step == 0:
        assert loaded.parts == {}
        return
    assert loaded.parts == {
        name: "sha256:" + hashlib.sha256((root / "parts" / f"{name}.py").read_bytes()).hexdigest()
        for name in PARTS}
    assert not any(name == "parts" or name.startswith("parts.") for name in sys.modules)
    assert not (root / "parts" / "__pycache__").exists()


def _imported(path: Path) -> set[str]:
    """Every module `path` names in an `import` or a `from ... import`, read by the parser."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add("." * node.level + (node.module or ""))
    return found


def test_the_popout_imports_only_wl_xcon_parts_and_the_standard_library():
    """The parser's read (§5.4; `describe --check`'s check 8): the pop-out and each of its parts
    import nothing but `wl_xcon`, `parts` and the standard library; from step 1 the pop-out takes
    each of its three parts by `parts.<name>`, before it none."""
    root = _xtasks()
    step = _step(root)
    task = root / "tasks" / "popout_search.py"
    files = [task] + ([] if step == 0 else [root / "parts" / f"{name}.py" for name in PARTS])
    assert {file.name: _foreign_imports(file) for file in files} == {file.name: [] for file in files}
    parts = {name for name in _imported(task) if name.split(".")[0] == "parts"}
    assert parts == (set() if step == 0 else {f"parts.{name}" for name in PARTS})


def test_the_popout_declares_its_identity():
    """From step 2 the pop-out declares who it is (§5.12 step 2): its name, title, designer, design
    documents and code, which `declared` reads by the parser and the loaded task carries. The hash
    pin above holds at the same step, so none of it moves the hash. Before step 2 it declares
    none."""
    root = _xtasks()
    step = _step(root)
    path = root / "tasks" / "popout_search.py"
    task = _load_task(path)
    said = declared(path)
    if step < 2:
        assert (task.name, task.title, task.designed_by, task.design_documents, task.code) == (
            "", "", (), (), 0)
        return
    assert (task.name, task.title, task.designed_by, task.design_documents, task.code) == (
        "popout_search", "Pop-out search", ("the PI",),
        ("wl-xcon:docs/superpowers/specs/2026-11-07-popout-search-design.md",
         "wl-xcon:docs/superpowers/specs/2026-11-16-popout-revision-design.md"), 100)
    assert (said.name, said.title, said.code, said.literal) == (
        "popout_search", "Pop-out search", 100, True)
    assert content_hash(task) == POPOUT_HASH_0
