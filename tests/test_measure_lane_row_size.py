"""`tools/measure_lane_row_size.py` (the kiosk plan's Task 15b): the tool runs both scenarios through
the real kiosk and writes each of ab01's trials' `lane_row` bytes. The numbers it finds are what it
exists to find out, committed under `docs/measurements/`; what is tested is that it measures what it
says. Engine test material: no number here is a size claim."""

from __future__ import annotations

import csv
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "wlx_measure_lane_row_size", ROOT / "tools" / "measure_lane_row_size.py")
tool = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(tool)


def test_the_tool_writes_each_trials_carried_bytes_for_both_scenarios(tmp_path):
    assert tool.main(["--out", str(tmp_path), "--trials", "6"]) == 0

    rows = list(csv.DictReader((tmp_path / "rows.csv").read_text().splitlines()))
    for scenario in tool.SCENARIOS:
        mine = [row for row in rows if row["scenario"] == scenario]
        assert [int(row["trial"]) for row in mine] == list(range(1, 7))
        # Every trial carries its trial line at least, wrapped: more bytes on the log than in a file.
        assert all(int(row["lane_rows"]) >= 1 for row in mine)
        assert all(int(row["log_bytes"]) > int(row["file_bytes"]) > 0 for row in mine)
    trials = sum(int(row["lane_rows"]) for row in rows if row["scenario"] == "trials")
    every = sum(int(row["lane_rows"]) for row in rows if row["scenario"] == "all")
    assert every > trials
    summary = (tmp_path / "summary.txt").read_text()
    assert "p99" in summary and "commit:" in summary
    assert (tmp_path / "measure_lane_row_size.py").read_bytes() == (
        ROOT / "tools" / "measure_lane_row_size.py").read_bytes()
