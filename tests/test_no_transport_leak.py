"""The core must never acquire a transport dependency (`wl_xcon/link.py`'s
own docstring; CLAUDE.md's core/display split; S9a §5's argument, which holds
identically for the console). A rig operator running `wlx run` from a terminal needs
neither `zmq` nor `msgpack`, and this repository keeps a Python 3.13 CI leg that
installs only the core specifically so that a transport dependency leaking into
`taskd.py`, `link.py`, or (Task 6's fix round 1 added this: `cli.py` now imports
`link` by name at module level for `wlx console`/`wlx run --link`) `cli.py` fails
that leg loudly.

`link.py` is the first module in this repository to `import zmq` (Task 5 of the
console-link slice); this is its permanent regression test, not a one-off
verification that lives only in a session's scratchpad and a report. Task 1 shipped
exactly such a one-off, and Task 1's own fix round found it had been proving nothing
-- see `_transport_import_blocker.py`'s module docstring for the full story. That
script is re-run here, by every future test run, rather than trusted once and
forgotten.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_BLOCKER_SCRIPT = Path(__file__).resolve().parent / "_transport_import_blocker.py"
_REPO_ROOT = _BLOCKER_SCRIPT.parent.parent


def test_link_taskd_cli_health_serve_web_shm_and_display_import_with_transport_and_signin_unavailable():
    """Runs the blocker **in a subprocess, on purpose.** By the time this test runs,
    `tests/test_link.py` has almost certainly already imported real `zmq`/`msgpack`
    into this pytest process's `sys.modules` -- and once a module is cached there,
    `import zmq` returns the cached module without ever consulting `sys.meta_path`,
    so a blocker installed here, in-process, would protect nothing. Only a fresh
    interpreter, blocked before either name is first imported, proves anything.

    Asserts on the subprocess's own stdout rather than only its exit code, per
    CLAUDE.md's "read the harness's output, not its exit code" -- the script aborts
    with a non-zero exit for more than one reason (blocker failed to engage; import
    itself failed; import resolved to the wrong checkout), and the message says
    which one actually happened.
    """
    result = subprocess.run(
        [sys.executable, str(_BLOCKER_SCRIPT)],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(_REPO_ROOT),
    )

    assert result.returncode == 0, (
        f"blocker script failed (exit {result.returncode}):\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )
    # The blocker proved it can fail -- shown before anything it protects is
    # trusted -- ...
    assert "BLOCKED: import zmq raised" in result.stdout, result.stdout
    assert "BLOCKED: import msgpack raised" in result.stdout, result.stdout
    # P4d-2b b2b: nor does anything but `signin.py` need PyJWT or `cryptography`.
    assert "BLOCKED: import jwt raised" in result.stdout, result.stdout
    assert "BLOCKED: import cryptography raised" in result.stdout, result.stdout
    # ...and only then did the nine modules under test import successfully, from
    # this worktree specifically (R9).
    assert "PASS: wl_xcon.link imported" in result.stdout, result.stdout
    assert "PASS: wl_xcon.taskd imported" in result.stdout, result.stdout
    assert "PASS: wl_xcon.cli imported" in result.stdout, result.stdout
    # P4d-2b b1: the browser console imports no transport either.
    assert "PASS: wl_xcon.health imported" in result.stdout, result.stdout
    assert "PASS: wl_xcon.serve imported" in result.stdout, result.stdout
    assert "PASS: wl_xcon.web imported" in result.stdout, result.stdout
    # Build E: the display's shared-memory region (ADR-0013).
    assert "PASS: wl_xcon.shm imported" in result.stdout, result.stdout
    # Build E's Task 2: what crosses to the display, msgpack imported only where it packs.
    assert "PASS: wl_xcon.display imported" in result.stdout, result.stdout
    # wl-xlivefeed's Task 2: the trial stream `taskd` holds, and its `Off`, with no transport.
    assert "PASS: wl_xcon.trialstream imported" in result.stdout, result.stdout
    assert ("PASS: trialstream.Off offered nothing and frames made 2 parts, with no transport"
            in result.stdout), result.stdout
    assert str(_REPO_ROOT) in result.stdout, (
        f"expected all nine imports to resolve under {_REPO_ROOT}:\n{result.stdout}"
    )


def test_display_and_shm_import_with_no_transport():
    """**Build E's Task 6: the display's client runs with no transport**, not only imports. In the
    blocker's fresh interpreter, with `zmq` and `msgpack` refused, `wl_xcon.display` and
    `wl_xcon.shm` import from this worktree, a trial paced on `display.NoOp` through `display.Paced`
    and a `screen.Resolver` runs to its outcome, and a `display.Display` is made (it attaches only
    when asked): the rig service's per-frame path never needs the console extra. The layout message
    is the one thing on it that packs, and only for a display that draws."""
    result = subprocess.run(
        [sys.executable, str(_BLOCKER_SCRIPT)],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(_REPO_ROOT),
    )

    assert result.returncode == 0, (
        f"blocker script failed (exit {result.returncode}):\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )
    assert "BLOCKED: import msgpack raised" in result.stdout, result.stdout
    assert "PASS: wl_xcon.shm imported" in result.stdout, result.stdout
    assert "PASS: wl_xcon.display imported" in result.stdout, result.stdout
    assert ("PASS: a trial paced on display.NoOp ran to correct in 12 frames, and "
            "display.Display was made, with no transport") in result.stdout, result.stdout
