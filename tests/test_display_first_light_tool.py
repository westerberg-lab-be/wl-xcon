"""`tools/display_first_light.py`, the test peer of build E's first on-screen run (Task 8, Step 5):
**a display that dies ends it with a verdict** (XC-574, the sitting of 2026-11-24, checked here as in
the desktop proof's tool). Given the display's PID, the peer stops waiting for a region the moment
that process has ended -- gone, or a zombie the script has not reaped -- rather than after `--wait-s`,
and says so; without one it waits as before.
"""

from __future__ import annotations

import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PEER = ROOT / "tools" / "display_first_light.py"


def _peer(tmp_path: Path, *extra: str, wait_s: float = 60.0) -> tuple[subprocess.CompletedProcess, float]:
    path = f"/tmp/wlx-display-first-light-{uuid.uuid4().hex[:12]}"
    began = time.monotonic()
    done = subprocess.run([sys.executable, str(PEER), "--out", str(tmp_path / "peer"), "--path", path,
                           "--wait-s", f"{wait_s:g}", *extra],
                          capture_output=True, text=True, timeout=120, cwd=ROOT)
    return done, time.monotonic() - began


def test_a_display_that_exited_before_its_region_ends_the_wait_at_once(tmp_path):
    """The display process gone (reaped) and no region at the path: the peer ends within seconds, not
    after its 60 s wait, exit 1 and "the display process PID exited before it gave a region to stream
    into; no first light"."""
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    done, took = _peer(tmp_path, "--display-pid", str(gone.pid))
    assert done.returncode != 0
    said = f"the display process {gone.pid} exited before it gave a region to stream into; no first light"
    assert said in done.stderr, done.stderr[-3000:]
    assert took < 30, f"the peer waited {took:.1f} s for a display already gone"


@pytest.mark.display  # a zombie is read from /proc: Linux
def test_a_display_not_yet_reaped_counts_as_exited(tmp_path):
    """**The script's own case**: `display_first_light.sh` reaps its display only after the peer, so
    a dead display is a zombie while the peer waits; it counts as exited."""
    zombie = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        until = time.monotonic() + 10
        while Path(f"/proc/{zombie.pid}/stat").read_text().rsplit(") ", 1)[1][0] != "Z":
            assert time.monotonic() < until, "the child never became a zombie"
            time.sleep(0.02)
        done, took = _peer(tmp_path, "--display-pid", str(zombie.pid))
        assert f"the display process {zombie.pid} exited" in done.stderr, done.stderr[-3000:]
        assert took < 30
    finally:
        zombie.wait()


def test_without_a_display_pid_the_peer_waits_as_before(tmp_path):
    """No `--display-pid`: the wait for a region runs its `--wait-s` (here 1 s) and says so."""
    done, took = _peer(tmp_path, wait_s=1.0)
    assert done.returncode != 0 and "no display region at" in done.stderr, done.stderr[-3000:]
    assert took >= 1.0
