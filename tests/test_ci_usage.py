"""`tools/ci_usage.py` sums runner hours by event and job, and nothing it should skip."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "tools" / "ci_usage.py"
_spec = importlib.util.spec_from_file_location("ci_usage", _PATH)
usage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usage)


def _job(name, start, end, conclusion="success"):
    return {"name": name, "conclusion": conclusion, "started_at": start, "completed_at": end}


def test_matrix_names_lose_their_shard_and_hours_are_start_to_end():
    jobs = [
        ("schedule", [_job("mutation-full (1)", "2026-12-01T00:00:00Z", "2026-12-01T02:00:00Z"),
                      _job("mutation-full (2)", "2026-12-01T00:00:00Z", "2026-12-01T01:30:00Z")]),
        ("push", [_job("mutation (3)", "2026-12-01T00:00:00Z", "2026-12-01T00:30:00Z")]),
    ]
    cells = usage.tally(jobs)
    assert cells == {("schedule", "mutation-full"): (2, 3.5), ("push", "mutation"): (1, 0.5)}


def test_a_skipped_or_unfinished_job_adds_nothing():
    jobs = [("push", [
        _job("test (3.11)", "2026-12-01T00:00:00Z", "2026-12-01T01:00:00Z", conclusion="skipped"),
        _job("test (3.12)", None, None, conclusion=None),
        _job("test (3.13)", "2026-12-01T00:00:00Z", None, conclusion=None),
    ])]
    assert usage.tally(jobs) == {}


def test_the_table_is_largest_first_with_shares_that_sum_to_one():
    cells = {("push", "test"): (1, 1.0), ("schedule", "mutation-full"): (4, 3.0)}
    rows = usage.table(cells)
    assert [r[1] for r in rows] == ["mutation-full", "test"]
    assert sum(r[4] for r in rows) == pytest.approx(1.0)
    assert rows[0][4] == pytest.approx(0.75)


def test_collect_walks_every_day_and_every_page_of_jobs():
    calls = []

    def fetch(path):
        calls.append(path)
        if "actions/runs?created=2026-12-01" in path:
            return {"total_count": 1, "workflow_runs": [{"id": 7, "event": "push"}]}
        if "actions/runs?created=" in path:
            return {"total_count": 0, "workflow_runs": []}
        page = int(path.rsplit("page=", 1)[1])
        full = [_job("test (3.11)", "2026-12-01T00:00:00Z", "2026-12-01T01:00:00Z")] * 100
        return {"jobs": full if page == 1 else full[:5]}

    cells, runs, notes = usage.collect(fetch, "o/r", "2026-12-01", "2026-12-03")
    assert runs == 1 and notes == []
    assert cells == {("push", "test"): (105, 105.0)}
    assert sum("actions/runs?created=" in c for c in calls) == 3


def test_a_day_past_the_listing_limit_is_reported_as_a_lower_bound():
    def fetch(path):
        if "runs?created=" in path:
            return {"total_count": 1500, "workflow_runs": []}
        return {"jobs": []}

    _, _, notes = usage.collect(fetch, "o/r", "2026-12-01", "2026-12-01")
    assert notes and "lower bound" in notes[0]


def test_a_5xx_is_retried_and_a_4xx_is_not(monkeypatch):
    answers = [
        subprocess.CompletedProcess([], 1, "", "gh: Bad Gateway (HTTP 502)"),
        subprocess.CompletedProcess([], 0, '{"ok": 1}', ""),
    ]
    monkeypatch.setattr(usage.subprocess, "run", lambda *a, **k: answers.pop(0))
    assert usage.gh_api("x", sleep=lambda s: None) == {"ok": 1}
    assert answers == []
    asked = []

    def refuse(*a, **k):
        asked.append(1)
        return subprocess.CompletedProcess([], 1, "", "HTTP 404")

    monkeypatch.setattr(usage.subprocess, "run", refuse)
    with pytest.raises(RuntimeError):
        usage.gh_api("x", sleep=lambda s: None)
    assert asked == [1]


def test_a_reversed_range_is_refused():
    with pytest.raises(ValueError):
        usage.days("2026-12-02", "2026-12-01")
