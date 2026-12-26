"""`tools/measure_trial_stream.py` (wl-xlivefeed's plan, Task 2, Step 4): the measurement runs, times
every offer the session makes in each condition, and its report says what it is and what it is not.

The numbers it produces are not tested -- they are what it exists to find out, and are committed
under `docs/measurements/` by the task that runs it. What is tested is that the script cannot
quietly measure something else.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("zmq")

import test_popout_search as popout  # noqa: E402

_SPEC = importlib.util.spec_from_file_location(
    "wlx_measure_trial_stream",
    Path(__file__).resolve().parents[1] / "tools" / "measure_trial_stream.py",
)
tool = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(tool)

pytestmark = pytest.mark.skipif(
    popout.XTASKS is None,
    reason="no wl-xtasks checkout holding tasks/popout_search.py; the pop-out search is read there",
)


def test_a_small_measurement_times_every_offer_in_both_conditions_and_says_what_it_is(tmp_path):
    out = tmp_path / "report.md"
    assert tool.main(["--trials", "6", "--host-label", "test", "--xtasks", str(popout.XTASKS),
                      "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "Not a rig measurement, and not a latency" in text
    rows = [line for line in text.splitlines() if line.startswith("| no reader")
            or line.startswith("| a reading reader")]
    assert len(rows) == 2
    no_reader, reading = ([cell.strip() for cell in row.strip("|").split("|")] for row in rows)
    assert no_reader[1:4] == ["6", "6 / 0 / 0", ""], no_reader
    assert reading[1:4] == ["6", "6 / 0 / 0", "6"], "the reader read every line"
    for label in ("**Machine:**", "**Python:**", "**pyzmq:**", "**libzmq:**", "**Load:**",
                  "**Command:**", "CURVE: True"):
        assert label in text, label
