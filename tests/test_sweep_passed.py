"""`tools/sweep_passed.py`: a full pass of an exact tree and pair of neighbor heads, for the monthly
sweep; and, for a push to `main`, a sweep that judged what the push changed."""

from __future__ import annotations

import datetime
import importlib.util
import subprocess
from pathlib import Path

import pytest

_TOOLS = Path(__file__).resolve().parents[1] / "tools"
_spec = importlib.util.spec_from_file_location("sweep_passed", _TOOLS / "sweep_passed.py")
sp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sp)

TREE, PRE, XT = "a" * 40, "b" * 40, "c" * 40
NAME = f"mutation-full-passed-{TREE}-{PRE}-{XT}"


def _fetch(runs, jobs_by_run):
    def fetch(path):
        if "/workflows/ci.yml/runs" in path:
            return {"workflow_runs": runs}
        run_id = int(path.split("/runs/")[1].split("/")[0])
        return {"jobs": jobs_by_run[run_id]}

    return fetch


def _job(name, conclusion="success"):
    return {"name": name, "conclusion": conclusion}


def test_the_job_name_is_the_tree_and_both_heads_and_refuses_a_non_sha():
    assert sp.job_name(TREE, PRE, XT) == NAME
    for bad in ("main", "a" * 39, ""):
        with pytest.raises(ValueError):
            sp.job_name(bad, PRE, XT)


def test_a_successful_job_of_that_exact_name_in_a_nightly_or_dispatch_is_found():
    runs = [{"id": 1, "event": "schedule"}, {"id": 2, "event": "workflow_dispatch"}]
    fetch = _fetch(runs, {1: [_job("test (3.12)")], 2: [_job("mutation-full (1)"), _job(NAME)]})
    assert sp.passed(fetch, "o/r", NAME, "2026-12-01") == "2"


def test_another_tree_another_head_a_failed_job_or_a_push_run_is_not_a_pass():
    other_tree = f"mutation-full-passed-{'d' * 40}-{PRE}-{XT}"
    other_head = f"mutation-full-passed-{TREE}-{'d' * 40}-{XT}"
    runs = [{"id": 1, "event": "schedule"}, {"id": 2, "event": "schedule"},
            {"id": 3, "event": "schedule"}, {"id": 4, "event": "push"}]
    jobs = {1: [_job(other_tree)], 2: [_job(other_head)], 3: [_job(NAME, "failure")],
            4: [_job(NAME)]}
    assert sp.passed(_fetch(runs, jobs), "o/r", NAME, "2026-12-01") is None


def test_the_command_prints_true_only_on_a_match_and_exits_nonzero_on_an_error(monkeypatch, capsys):
    monkeypatch.setattr(sp.ci_usage, "gh_api", _fetch([{"id": 9, "event": "schedule"}], {9: [_job(NAME)]}))
    assert sp.main(["o/r", TREE, PRE, XT]) == 0
    assert capsys.readouterr().out == "true\n"
    monkeypatch.setattr(sp.ci_usage, "gh_api", _fetch([], {}))
    assert sp.main(["o/r", TREE, PRE, XT]) == 0
    assert capsys.readouterr().out == ""

    def broken(path):
        raise RuntimeError("HTTP 403")

    monkeypatch.setattr(sp.ci_usage, "gh_api", broken)
    with pytest.raises(RuntimeError):
        sp.main(["o/r", TREE, PRE, XT])


BRANCH = f"mutation-branch-passed-{TREE}-{PRE}-{XT}"
BEFORE, TIP = "e" * 40, "f" * 40


def test_a_branchs_pass_never_skips_the_full_sweep():
    runs = [{"id": 1, "event": "workflow_dispatch", "head_sha": TIP}]
    assert sp.passed(_fetch(runs, {1: [_job(BRANCH)]}), "o/r", NAME, "2026-12-01") is None


def _judged(name, conclusion="success", event="workflow_dispatch", holds=True):
    asked = []

    def in_tip(commit, tip):
        asked.append((commit, tip))
        return holds

    runs = [{"id": 7, "event": event, "head_sha": TIP}]
    found = sp.judged(_fetch(runs, {7: [_job(name, conclusion)]}), "o/r", TREE, BEFORE, "2026-12-01", in_tip)
    assert set(asked) <= {(BEFORE, TIP)}
    return found


def test_a_push_is_judged_by_a_branchs_or_a_full_pass_of_its_tree_whatever_the_neighbors():
    """A paired wl-xtasks merge gives its `main` a new head for the same files, so the heads in
    the name are not compared."""
    assert _judged(BRANCH) == "7"
    assert _judged(NAME) == "7"
    assert _judged(f"mutation-branch-passed-{TREE}-{'1' * 40}-{'2' * 40}") == "7"


def test_a_push_is_not_judged_by_another_tree_a_failure_or_a_push_run():
    assert _judged(f"mutation-branch-passed-{'d' * 40}-{PRE}-{XT}") is None
    assert _judged(f"mutation-full-passed-{'d' * 40}-{PRE}-{XT}") is None
    assert _judged(BRANCH, conclusion="failure") is None
    assert _judged(BRANCH, event="push") is None


def test_a_branchs_pass_counts_only_from_a_tip_that_held_the_main_the_push_replaced():
    """A full pass judged every function; a branch's judged only its own range."""
    assert _judged(BRANCH, holds=False) is None
    assert _judged(NAME, holds=False) == "7"


def test_a_revert_to_a_swept_merges_tree_is_not_judged_by_that_merges_sweep(tmp_path, monkeypatch):
    """With real git: branch one is swept and merged, branch two merged after it, then reverted.
    The revert's tree is branch one's, and branch one's sweep never judged what it undoes."""
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path,
                              capture_output=True, text=True, check=True).stdout.strip()

    def commit(text):
        (tmp_path / "f").write_text(text)
        git("add", ".")
        git("commit", "-qm", text)
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    root, one, two, reverted = commit("root"), commit("one"), commit("two"), commit("one")
    tree = git("rev-parse", f"{one}^{{tree}}")
    assert tree == git("rev-parse", f"{reverted}^{{tree}}")
    monkeypatch.chdir(tmp_path)
    runs = [{"id": 3, "event": "workflow_dispatch", "head_sha": one}]
    fetch = _fetch(runs, {3: [_job(f"mutation-branch-passed-{tree}-{PRE}-{XT}")]})

    assert sp.judged(fetch, "o/r", tree, root, "2026-12-01", sp.in_history) == "3"  # the merge
    assert sp.judged(fetch, "o/r", tree, two, "2026-12-01", sp.in_history) is None  # the revert
    assert sp.in_history("0" * 40, one) is False


def test_the_push_form_prints_true_only_on_a_match_and_refuses_what_is_no_sha(monkeypatch, capsys):
    runs = [{"id": 9, "event": "workflow_dispatch", "head_sha": TIP}]
    asked = []
    answer = _fetch(runs, {9: [_job(BRANCH)]})
    monkeypatch.setattr(sp.ci_usage, "gh_api", lambda path: (asked.append(path), answer(path))[1])
    monkeypatch.setattr(sp, "in_history", lambda commit, tip: True)
    assert sp.main(["--push", "o/r", TREE, BEFORE]) == 0
    assert capsys.readouterr().out == "true\n"
    monkeypatch.setattr(sp, "in_history", lambda commit, tip: False)
    assert sp.main(["--push", "o/r", TREE, BEFORE]) == 0
    assert capsys.readouterr().out == ""
    for bad in (["", BEFORE], [TREE, ""]):
        with pytest.raises(ValueError):
            sp.main(["--push", "o/r", *bad])
    assert sp.main(["--push", "o/r", TREE]) == 2


def test_the_window_is_the_days_asked_for_else_seven(monkeypatch):
    asked = []
    monkeypatch.setattr(sp.ci_usage, "gh_api", lambda path: (asked.append(path), {"workflow_runs": []})[1])
    for argv, days in ((["o/r", TREE, PRE, XT], 7), (["o/r", TREE, PRE, XT, "36"], 36),
                       (["--push", "o/r", TREE, BEFORE], 7)):
        asked.clear()
        assert sp.main(argv) == 0
        since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
        assert f"created=>={since}&" in asked[0], (argv, asked)
