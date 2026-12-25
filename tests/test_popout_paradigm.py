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
import dataclasses
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from test_taskd import _contract
from wl_xcon.cli import _load_task, _load_task_parts
from wl_xcon.declarations import content_hash
from wl_xcon.library import (
    Config, _foreign_imports, config_for_start, config_version, declared, load_config,
    load_paradigm, offered_configs, paradigm_version,
)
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
#: **Computed again 2026-12-13**, at the merge of `kiosk-design`: wl-xcon's review itself gained the
#: every-task setting `fixation_settle` (the eye codes) and, in each "After each outcome" table, the
#: outcomes `left` and `animal_changed` (the kiosk), and no other line. It was `ce580cc4...`, one
#: value over steps 0 to 3 before the merge, as this is after it. And 2026-12-24, for the one sentence
#: `POPOUT_REVIEW_APPROVED`'s note names (XC-952); it was `538fc49f...`.
POPOUT_REVIEW_0 = "sha256:a0423117e84b07cab4cd46d629105dc5db08acf56d88a718ddc3efc7922d4aaa"
#: **The pop-out's content hash at its home** (step 3; §5.12): `content_hash(cli._load_task(path))`
#: once it declares `home="search_and_attention"`, computed 2026-12-05 in the plan's Task 13. The
#: only move of the migration: its home is part of what it declares (the PI's answer 13), so this is
#: `POPOUT_HASH_0`'s task with that one field set, and its review is `POPOUT_REVIEW_0`'s but for
#: the hash it shows (Ruling 7).
POPOUT_HASH_3 = "sha256:1ac7ab3c54db1bb70af7286eaf690f41b7f1219b4a9ee493f34d0901818c0ac1"
#: **The pop-out as the PI approved it on 2026-12-06** (BAS-01, BAS-06; wl-xtasks `popout-analysis`
#: a53bd3b): the bar to move up starts at 0.75, Crowd shows one number of discs (6 to start) with no
#: staircase, and `crowd_step` and `crowd_floor` are gone. A checkout at step 3 holds it, so its
#: hash, the same task with no home and its review replace `POPOUT_HASH_3`, `POPOUT_HASH_0` and
#: `POPOUT_REVIEW_0` there; the migration's pins stand for the steps before. `POPOUT_HASH_APPROVED`
#: is the version wl-xtasks' `tasks/index.json` gives it. **Its review's pin was computed again
#: 2026-12-24**, at the merge of main's kiosk and eye codes, for wl-xcon's own lines alone, the ones
#: `POPOUT_REVIEW_0`'s note names; it was `fd08f07f...`, and both hashes stayed. And
#: again the same day, for one sentence of wl-xcon's: a break on a catch trial steps a staircase
#: easier (XC-952); it was `00c0e225...`, and both hashes stayed.
POPOUT_HASH_APPROVED = "sha256:cf56a51c55954ae8f8334b10deea2ce713cd5ab585e5320f63bfc935f577a960"
POPOUT_HASH_APPROVED_UNHOMED = (
    "sha256:fcedbe37129d2e6b704b8a96cad95b210830bf43d3925595318fad2fbb1fc266")
POPOUT_REVIEW_APPROVED = "sha256:e07c24f94dce83f6e6bd25b59d93874eb3a43a1131d8ded9fbb44ece290c0a0a"
#: The pop-out's home paradigm from step 3 (§5.12), `paradigms/search_and_attention.py`.
HOME = "search_and_attention"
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
    and the identity fields arrive, and the built task is the one it was. Step 3 holds
    `POPOUT_HASH_3` and the same review (`test_the_popouts_hash_moves_once_at_its_home`)."""
    root = _xtasks()
    step = _step(root)
    task = _load_task(root / "tasks" / "popout_search.py")
    assert (step, content_hash(task), _review_pin(task)) == (
        (step, POPOUT_HASH_APPROVED, POPOUT_REVIEW_APPROVED) if step == 3
        else (step, POPOUT_HASH_0, POPOUT_REVIEW_0))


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
        "popout_search", "Pop-out search", ("Jake Westerberg",),
        ("wl-xcon:docs/superpowers/specs/2026-11-07-popout-search-design.md",
         "wl-xcon:docs/superpowers/specs/2026-11-16-popout-revision-design.md"), 100)
    assert (said.name, said.title, said.code, said.literal) == (
        "popout_search", "Pop-out search", 100, True)
    assert content_hash(task) == (POPOUT_HASH_APPROVED if step == 3 else POPOUT_HASH_0)


def test_the_popouts_hash_moves_once_at_its_home():
    """**The one move** (§5.12 step 3): at step 3 the pop-out's hash is `POPOUT_HASH_3`, not
    `POPOUT_HASH_0`, its review is `POPOUT_REVIEW_0` with only the hash line changed, and the task
    with its home taken away again hashes to `POPOUT_HASH_0`, so its home is all that moved it.
    Before step 3 it hashes to `POPOUT_HASH_0`, and the same task given its home hashes to
    `POPOUT_HASH_3`: the move is the one this pin says, whichever step the checkout holds."""
    root = _xtasks()
    step = _step(root)
    task = _load_task(root / "tasks" / "popout_search.py")
    homed, unhomed = (dataclasses.replace(task, home=HOME), dataclasses.replace(task, home=""))
    assert POPOUT_HASH_3 != POPOUT_HASH_0
    assert (task.home, task.also_in) == ((HOME, ()) if step == 3 else ("", ()))
    if step == 3:  # the approved task (`POPOUT_HASH_APPROVED`): its home is still all that moves it
        assert (content_hash(task), _review_pin(task)) == (
            POPOUT_HASH_APPROVED, POPOUT_REVIEW_APPROVED)
        assert (content_hash(unhomed), content_hash(homed)) == (
            POPOUT_HASH_APPROVED_UNHOMED, POPOUT_HASH_APPROVED)
        return
    assert (content_hash(task), _review_pin(task)) == (POPOUT_HASH_0, POPOUT_REVIEW_0)
    assert (content_hash(unhomed), content_hash(homed)) == (POPOUT_HASH_0, POPOUT_HASH_3)


#: **The pop-out's `standard` config** (§5.12 step 3; the planner's *Standard*): the pop-out as
#: designed, so it sets nothing.
STANDARD = Config(
    name="standard", task="popout_search", title="Standard",
    purpose="The pop-out as designed: every setting starts at the task's own start.",
    settings={}, designed_by=("Jake Westerberg",))


def test_the_standard_config_sets_nothing_and_is_offered():
    """From step 3 the pop-out has one config, `standard` (`tasks/popout_search/standard.py`), which
    sets nothing; the rig offers it and leaves nothing out (`offered_configs`, the one rule of the
    offer and the start), and its version is the SHA-256 of its task and its empty settings (§5.3),
    written here as the design writes it. Before step 3 the pop-out has no config folder and is
    offered none."""
    root = _xtasks()
    step = _step(root)
    task = _load_task(root / "tasks" / "popout_search.py")
    folder = root / "tasks" / "popout_search"
    if step < 3:
        assert not folder.exists()
        assert offered_configs(root, task) == ((), ())
        return
    # wl-xgameover's declaration of its base analyses lives beside the config (wl-xtasks' CLAUDE.md,
    # "Where things go"; approved by the PI on 2026-12-06), and no config is read from it.
    assert sorted(path.name for path in folder.glob("*")) == ["analysis.toml", "standard.py"]
    config = load_config(root, "popout_search", "standard")
    assert config == STANDARD and config.settings == {}
    assert offered_configs(root, task) == ((STANDARD,), ())
    assert config_for_start(root, task, "standard") == STANDARD
    text = json.dumps({"format": 1, "task": "popout_search", "settings": {}}, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True)
    assert config_version(config) == "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def _popout_service(tmp_path, root: Path):
    """**`wlx taskd`'s service** with `--tasks` the checkout's own `tasks/`, so its library is the
    checkout (its `parts/`, `paradigms/` and config folders), the reference animal's bounds and
    settings, a session open, and a link that stops the run at its fourth drain while one runs
    (`test_popout_search`'s, as its page-start test has it)."""
    import _sessions
    import _sync
    from _rig import PATH as RIG_FILE, RIG
    from _sessions import typed
    from test_popout_search import JAKE, _StopsTheRun
    from wl_xcon.cli import _load_allocation
    from wl_xcon.link import OpenSession
    from wl_xcon.service import Service
    from wl_xcon.welfare import Deployment

    subjects, sessions = tmp_path / "subjects", tmp_path / "sessions"
    (subjects / "testmonk").mkdir(parents=True)
    shutil.copy(ROOT / "tasks" / "eight_hour_bounds.py", subjects / "testmonk" / "bounds.py")
    shutil.copy(ROOT / "tasks" / "reference_subject.py", subjects / "testmonk" / "settings.py")
    sessions.mkdir()
    link = _StopsTheRun(4)
    allocation = ROOT / "tasks" / "allocation.py"
    service = Service(rig=RIG, rig_path=RIG_FILE, subjects=subjects, tasks=root / "tasks",
                      allocation=_load_allocation(allocation), allocation_path=str(allocation),
                      root=sessions, link=link, seed=lambda: 5,
                      wall_clock=lambda: _sessions.WALL, sync_box=_sync.box(sessions))
    link.service = service

    def step(command):
        link.queue(command)
        service.step()
        return link.published[-1]

    step(OpenSession(
        by=JAKE, session_id="", animal="testmonk", deployment="rig_fixed",
        view="direct", session_kind="training", departure=typed(60), delivered_today=0.0,
        answer=None, amend_to=None, amend_reason="",
        accepted=tuple(entry.key for entry in service.open_warnings(Deployment.RIG_FIXED))))
    assert service.session is not None
    return service, step


@_contract
def test_a_popout_run_from_standard_records_it(tmp_path):
    """**A pop-out run started from `standard`, through the page's path** (`CheckRun`, then
    `StartRun` naming the config, to `wlx taskd`'s service; §5.8-§5.10): the pre-flight offers
    `standard` alone; the start row names it, its settings (none) and no setting changed from it;
    its versions name the home paradigm by its file's version and the three parts by theirs; the
    task code is 100, and the card strobes 100 as the second word of the run's `RUN_START` and of
    its block's `BLOCK_START`, as wl-preproc decodes them. Before step 3 there is no config to
    start from: the run starts from none and writes the spec's nulls, its code 100 from step 2
    and 0 before."""
    from test_popout_search import JAKE
    from test_taskd import their_assemble, their_events
    from wl_xcon.link import CheckRun, StartRun
    from wl_xcon.preflight import UNKNOWN

    root = _xtasks()
    step_ = _step(root)
    service, step = _popout_service(tmp_path, root)
    run = dict(task="popout_search.py", values={}, plan="training")
    checked = step(CheckRun(by=JAKE, **run)).preflight
    assert ([config.name for config in checked.configs], checked.configs_unread) == (
        ["standard"] if step_ == 3 else [], ())
    unknown = tuple(item.name for item in checked.items if item.result == UNKNOWN)
    config = "standard" if step_ == 3 else None
    step(StartRun(by=JAKE, trials=1, acknowledged=unknown, config=config, **run))

    rows = [json.loads(line) for line in (
        tmp_path / "sessions" / "2027-01-14_01" / "xcon" / "runs.jsonl").read_text().splitlines()]
    assert [row["event"] for row in rows] == ["start", "end"], rows
    start, end = rows
    code = 100 if step_ >= 2 else 0
    parts = {} if step_ == 0 else {name: "sha256:" + hashlib.sha256(
        (root / "parts" / f"{name}.py").read_bytes()).hexdigest() for name in PARTS}
    assert (start["task"], start["task_code"]) == (
        "popout_search", code), (start["task"], start["task_code"])
    assert start["versions"]["parts"] == parts
    if step_ == 3:
        paradigm = load_paradigm(root / "paradigms" / f"{HOME}.py")
        assert (start["paradigm_home"], start["paradigm_also_in"]) == (HOME, [])
        assert (start["config"], start["config_settings"], start["config_changed"]) == (
            "standard", {}, [])
        assert end["config_changed"] == []
        assert start["versions"]["config"] == config_version(STANDARD)
        assert start["versions"]["paradigms"] == {HOME: paradigm_version(paradigm)}
    else:
        assert (start["paradigm_home"], start["paradigm_also_in"]) == (None, [])
        assert (start["config"], start["config_settings"], start["config_changed"],
                end["config_changed"]) == (None, None, None, None)
        assert (start["versions"]["config"], start["versions"]["paradigms"]) == (None, {})

    events = their_events.decode_stream(
        [(i * 0.001, word) for i, word in enumerate(service.session.card.codes)])
    assembly = their_assemble(events)
    assert assembly.errors == []

    def payloads(escape):
        return [event.words for event in events
                if isinstance(event, their_events.PayloadEvent) and event.escape is escape]

    assert (payloads(their_events.Escape.RUN_START), payloads(their_events.Escape.BLOCK_START),
            [run.task_type for run in assembly.runs]) == ([(1, code)], [(1, code)], [code])


def test_wl_xtasks_index_is_current(capsys):
    """**The library's own check passes on the checkout** (§5.5, §5.6; Ruling 11): from step 3,
    `wlx describe <checkout> --check --references <this repository's library.bib>`, as wl-xtasks'
    CI runs it with no earlier index (its first), exits 0, so `tasks/index.json` is the bytes
    `describe` writes and every check passes; and the index lists the pop-out under its home with
    its code, its parts and `standard`, and the paradigm. Before step 3 the checkout holds no index
    and the check fails by design (Ruling 11: the pop-out declares no home until then)."""
    from wl_xcon import cli

    root = _xtasks()
    step = _step(root)
    said = cli.main(["describe", str(root), "--check", "--references",
                     str(ROOT / "docs" / "references" / "library.bib")])
    out = capsys.readouterr().out
    if step < 3:
        assert (said, (root / "tasks" / "index.json").exists()) == (1, False), out
        return
    assert said == 0, out
    index = json.loads((root / "tasks" / "index.json").read_text(encoding="ascii"))
    # The library's other tasks are its own to list; each has a code of its own.
    codes = [entry["taskCode"] for entry in index["tasks"]]
    assert len(set(codes)) == len(codes)
    (task,) = [entry for entry in index["tasks"] if entry["name"] == "popout_search"]
    assert (task["name"], task["taskCode"], task["paradigm"], task["version"]) == (
        "popout_search", 100, {"home": HOME, "alsoIn": []}, POPOUT_HASH_APPROVED)
    assert [part["name"] for part in task["parts"]] == sorted(PARTS)
    assert [(c["name"], c["settings"]) for c in task["configs"]] == [("standard", {})]
    assert (HOME, "Search and attention") in [(p["name"], p["title"]) for p in index["paradigms"]]
    assert (index["designing"], index["retired"], index["leftOut"]) == ([], [], [])
