"""`tools/sweep_passed.py` finds a full pass of an exact tree and pair of neighbor heads."""

from __future__ import annotations

import importlib.util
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
