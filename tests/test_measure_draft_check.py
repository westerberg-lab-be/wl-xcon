"""`tools/measure_draft_check.py` (the setting drawings plan's Task 2): the tool writes its files,
names the budget and a verdict for every draft in both setups. The numbers it finds are what it
exists to find out, committed under `docs/measurements/`; what is tested is that it measures what it
says. Engine test material: no number here is a timing claim."""

from __future__ import annotations

import csv
import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "wlx_measure_draft_check", ROOT / "tools" / "measure_draft_check.py")
tool = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(tool)


def _needs_xtasks():
    if tool.xtasks() is None:
        if os.environ.get("WLX_REQUIRE_XTASKS") == "1":  # pragma: no cover - CI's
            pytest.fail("WLX_REQUIRE_XTASKS=1 but no wl-xtasks checkout holding "
                        "tasks/popout_search.py was found")
        pytest.skip("no wl-xtasks checkout holding tasks/popout_search.py")


def test_the_tool_writes_its_files_and_names_the_budget(tmp_path):
    _needs_xtasks()
    assert tool.main(["--out", str(tmp_path), "--repeats", "2", "--passes", "2"]) == 0

    rows = list(csv.DictReader((tmp_path / "judge.csv").read_text().splitlines()))
    assert {(r["setup"], r["draft"]) for r in rows} == {
        (setup, draft) for setup in tool.SETUPS for draft in tool.DRAFTS}
    assert len(rows) == 2 * len(tool.SETUPS) * len(tool.DRAFTS)
    assert all(int(r["ns"]) > 0 for r in rows)

    summary = (tmp_path / "summary.txt").read_text()
    assert "0.05" in summary
    for setup in tool.SETUPS:
        for draft in tool.DRAFTS:
            (line,) = [l for l in summary.splitlines() if l.startswith(f"{setup} | {draft} |")]
            assert line.endswith(("within", "over"))
    assert any(l in ("verdict: within", "verdict: over") for l in summary.splitlines())
    assert (tmp_path / "measure_draft_check.py").is_file()

    # The layout in force made at the run's first boundary, `repeats` times in each setup.
    first = list(csv.DictReader((tmp_path / "first.csv").read_text().splitlines()))
    assert sorted(r["setup"] for r in first) == sorted(tool.SETUPS * 2)
    assert all(int(r["ns"]) > 0 for r in first)
    # A paused pass's command latency, with an ask waiting and without, `passes` of each.
    paused = list(csv.DictReader((tmp_path / "paused.csv").read_text().splitlines()))
    assert sorted((r["setup"], r["case"]) for r in paused) == sorted(
        (setup, case) for setup in tool.SETUPS for case in tool.CASES for _ in range(2))
    assert {r["draft"] for r in paused if r["case"] == "with_ask"} <= set(tool.DRAFTS)
    assert all(int(r["ns"]) > 0 for r in paused)
    assert "the layout in force, made at the run's first boundary" in summary
    assert "a paused pass's command latency" in summary
    for setup in tool.SETUPS:
        assert any(l.startswith(f"{setup} | added by an ask") for l in summary.splitlines())


def test_a_paused_pass_with_an_ask_judges_a_new_draft_in_it(tmp_path):
    """Each paused pass timed with an ask waiting judged a draft in that pass's frame, one never
    asked before, and each pass without judged none: the latency the tool calls an ask's is one."""
    _needs_xtasks()
    judged = []
    real = tool.Session._judge

    def judge(self, ask):
        judged.append((self.paused_at is not None, ask.seq, len(tool.check._CHECKED)))
        return real(self, ask)

    tool.Session._judge = judge
    try:
        rows = tool.run_paused("direct", 3, tool.xtasks(), tmp_path)
    finally:
        tool.Session._judge = real
    assert [r["case"] for r in rows] == ["with_ask", "without"] * 3
    assert len(judged) == 3 and all(paused for paused, _, _ in judged)
    assert all(kept == 0 for _, _, kept in judged), "each draft judged was one never asked before"


def test_the_verdict_is_over_when_one_p99_is(tmp_path):
    """The rule: `within` only when every draft in both setups is; one over makes it over."""
    rows = [{"setup": s, "draft": d, "repeat": r, "ns": 1_000}
            for s in tool.SETUPS for d in tool.DRAFTS for r in range(100)]
    assert tool.verdicts(rows, 0.05)["all"] == "within"
    rows[0]["ns"] = 60_000_000_000
    rows[1]["ns"] = 60_000_000_000
    got = tool.verdicts(rows, 0.05)
    assert got["all"] == "over"
    assert got[(tool.SETUPS[0], next(iter(tool.DRAFTS)))]["verdict"] == "over"
