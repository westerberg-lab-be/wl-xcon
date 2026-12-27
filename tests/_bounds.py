"""**A bound on each test that waits for a thread, a socket or an answer**: one that waits for ever fails there,
with its own name, instead of holding a whole run (the mutation runs of 2026-12-26: `xgazelink.Listener._listen`
emptied held one for 12,208 s, `xgaze.Tracker.within` another for 9,210 s, until each was cut off)."""

from __future__ import annotations

import signal
import threading

import pytest

#: Many times what the slowest of them takes alone, on GitHub's slower computers too.
BOUND_S = 60.0


@pytest.fixture(autouse=True)
def bounded():
    """Imported by name into a test module, it holds for each test there. An alarm in the test's own thread, which
    also ends a wait inside a lock or ZeroMQ."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def over(_signal, _frame):
        pytest.fail(f"the test still waits after {BOUND_S:g} s")

    before = signal.signal(signal.SIGALRM, over)
    signal.setitimer(signal.ITIMER_REAL, BOUND_S, 5.0)  # Again while what it left behind is ended.
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
