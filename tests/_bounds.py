"""**A bound on each test that waits for a thread, a socket or an answer**: one that waits for ever fails there,
with its own name, instead of holding a whole run (the mutation runs of 2026-12-26: `xgazelink.Listener._listen`
emptied held one for 12,208 s, `xgaze.Tracker.within` another for 9,210 s, until each was cut off)."""

from __future__ import annotations

import signal
import threading

import pytest

#: At least five times what a test takes on a loaded computer; one that works for longer than about 20 s says its
#: own, `@pytest.mark.bound`.
BOUND_S = 120.0


@pytest.fixture(autouse=True)
def bounded(request):
    """Imported by name into a test module, it holds for each test there. An alarm in the test's own thread, which
    also ends a wait inside a lock or ZeroMQ."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    own = request.node.get_closest_marker("bound")
    seconds = BOUND_S if own is None else max(BOUND_S, own.args[0])

    def over(_signal, _frame):
        pytest.fail(f"the test still waits after {seconds:g} s")

    before = signal.signal(signal.SIGALRM, over)
    signal.setitimer(signal.ITIMER_REAL, seconds, 5.0)  # Again while what it left behind is ended.
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
