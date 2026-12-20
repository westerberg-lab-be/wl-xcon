"""**A test that cuts the process with its own tracer gives back the one it found.**
`test_bridge`'s stop-at-any-line test installs a tracer of its own, and used to end with
`sys.settrace(None)`, which threw away the tracer coverage had installed for the rest of a coverage
run: every in-process test sorting after it went unmeasured (CI sweep 49005462356, whose mutation map
then missed them). Run here in a subprocess under a tracer of this script's own, one case of it must
leave that tracer in place."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

#: Sets a tracer, runs one case of the test inside this interpreter, and says whether the tracer is
#: still the interpreter's.
SCRIPT = """
import sys
import pytest

def mine(frame, event, arg):
    return None

sys.settrace(mine)
code = pytest.main(["-q", "-p", "no:cacheprovider", "-x", sys.argv[1] + "::" + sys.argv[2]])
print("EXIT", int(code))
print("KEPT", sys.gettrace() is mine)
"""

TEST = "test_a_stop_at_any_line_keeps_the_charge_and_begins_the_pumps_wait"


def test_the_stop_at_any_line_test_leaves_the_tracer_it_found():
    ran = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(HERE / "test_bridge.py"), TEST + "[a press-True]"],
        capture_output=True, text=True, cwd=HERE.parent, timeout=600,
        env={**__import__("os").environ, "PYTHONPATH": str(HERE.parent)})

    assert "EXIT 0" in ran.stdout, ran.stdout[-2000:] + ran.stderr[-2000:]
    assert "KEPT True" in ran.stdout, "the test threw away the tracer it found"
