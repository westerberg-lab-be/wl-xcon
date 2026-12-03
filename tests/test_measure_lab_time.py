"""`tools/measure_lab_time.py` (lab-time spec §6; its plan's Task 7): the measurement writes every
file it names, from the code of this checkout, and its summary says which commit it ran and whether
chronyd and the kernel's reader were there.

The numbers it produces are not tested -- they are what it exists to find out, committed under
`docs/measurements/<host>/<date>-lab-time/` with the script as it ran. What is tested is that the
tool, run as a person runs it, writes each file and nothing else.
"""

from __future__ import annotations

import csv
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "measure_lab_time.py"

FILES = {"emit.csv", "pairs.csv", "flush.csv", "readers.csv", "chronyc.txt", "agree.csv",
         "summary.txt", "measure_lab_time.py"}


def _rows(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as table:
        return list(csv.DictReader(table))


def test_the_tool_writes_its_files(tmp_path):
    out = tmp_path / "lab-time"
    done = subprocess.run(
        [sys.executable, str(TOOL), "--out", str(out), "--words", "50", "--pairs", "20",
         "--reads", "3", "--agree-minutes", "0"],
        cwd=ROOT, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stdout + done.stderr

    # Every file it names, and nothing else: the flushes' own scratch folder is gone.
    assert {path.name for path in out.iterdir()} == FILES
    assert len(_rows(out / "emit.csv")) == 50
    assert len(_rows(out / "pairs.csv")) == 20
    assert {row["words"] for row in _rows(out / "flush.csv")} == {"36256", "20"}
    readers = _rows(out / "readers.csv")
    assert sum(row["reader"] == "kernel" for row in readers) == 3
    assert 1 <= sum(row["reader"] == "chrony" for row in readers) <= 3
    assert len(_rows(out / "agree.csv")) == 1
    assert (out / "chronyc.txt").read_text(encoding="utf-8").strip()
    assert (out / "measure_lab_time.py").read_bytes() == TOOL.read_bytes()

    summary = (out / "summary.txt").read_text(encoding="utf-8").splitlines()
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()
    assert f"commit: {head}" in summary
    kernel = "yes" if sys.platform.startswith("linux") else "no"
    assert any(line.startswith(f"kernel reader present: {kernel}") for line in summary)
    assert any(line.startswith(("chronyd present: yes", "chronyd present: no"))
               for line in summary)
