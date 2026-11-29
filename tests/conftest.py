"""Make `wl-preproc`'s frozen codec and calibration model importable for the
round-trip tests.

The dependency is **test-time only, deliberately**. `wl-preproc` is a pipeline
package that pulls DataJoint, Kilosort and SpikeInterface behind it; none of that
belongs on a task PC. So the rig runs our encoder and our own copy of their basis,
and the tests prove both agree with theirs (S2 §6.2). What we never do is write a
second *decoder* -- a second implementation of the framing is a second definition
free to drift.

**Two locations, because CI cannot use the first.** Beside this repo is the natural
layout on a laptop with both checkouts. It is unavailable to `actions/checkout`,
which resolves its `path` against `$GITHUB_WORKSPACE` and **throws** on anything
that escapes it -- so `path: ../wl-preproc` fails the step outright rather than
placing a sibling. That was found on 2026-09-05, in a CI run that had been red since
2026-08-31 with three encoder mutations SURVIVING: `words_for`, `words_for_code` and
`_checksum` are caught by the round-trip alone, and the round-trip was skipping.
CI therefore checks out into `<repo>/wl-preproc`, and both locations are searched.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

from wl_xcon import hostclock

_ROOT = Path(__file__).resolve().parents[1]

#: Beside the repo (local), then inside it (CI). First one that exists wins; a
#: checkout in neither place leaves the contract tests to skip, which is a failure
#: rather than a skip whenever `WLX_REQUIRE_PREPROC=1`.
_CANDIDATES = (_ROOT.parent / "wl-preproc", _ROOT / "wl-preproc")

for _candidate in _CANDIDATES:
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))
        break


@pytest.fixture
def zmq_cleanup():
    """Registers `ZmqLink`/`ZmqConsole` instances for guaranteed teardown, on a code
    path that does not go through `close()`/`__exit__` at all.

    **Moved here from `test_link.py` in Task 6's fix round 1** -- a pytest fixture is
    module-local unless it lives in `conftest.py`, and `test_cli.py` grew its own
    `ZmqLink`/`ZmqConsole` instances (`wlx run --link`'s end-to-end test) without this
    protection, which reintroduced the exact 300 s mutation hang the next paragraph
    describes, one commit after it was fixed: `tools/mutate.py --returns None
    wl_xcon/link.py close` timed out again, this time from contexts
    `test_cli.py` left abandoned rather than `test_link.py`'s. Same fixture, same
    reasoning, just visible to every file in this directory instead of one.

    **Fix round 2 (Task 5) -- why this exists rather than every test's own
    `try`/`finally` or `with`.** `tools/mutate.py --all` neuters `close()`'s entire
    body to prove it is covered (and, because `__exit__` only calls `close()`,
    neuters that too). Every test that used to clean up by calling `link.close()` or
    `with ZmqLink(...) as link:` left an abandoned `Context` behind under that
    mutation, because the call site still ran but the method did nothing. That is
    what made `tools/mutate.py wl_xcon/link.py close` hang past its 300 s
    timeout. This paragraph used to blame pytest's own object graph, and to call
    the `weakref.finalize` safety net no help. **The actual mechanism was found on
    2026-09-27, and it was the net itself** (`link._release`'s docstring has it).
    The old finalizer, `ctx.destroy`, deadlocked whenever the cyclic collector
    freed an unclosed object, because the collector had already dropped the
    object's sockets from the context's `WeakSet`. Any cyclic collection did it, in a
    bare script too, not only pytest's. Ruling 18 fixed the net: it now holds the
    sockets itself, so a collection of an unclosed link or console releases it and
    returns.

    This fixture is still worth having. A fixture's teardown does not wait for a
    collection that may never come: it always runs when the requesting test returns,
    pass or fail, and calls `Context.destroy(linger=0)` directly on the raw `._ctx`
    -- bypassing `close()`/`__exit__` entirely, so neutering either one cannot stop
    it, and a test's sockets and ports never outlive it. Verified this actually
    removes the hang before relying on it:
    a throwaway three-test file using this exact pattern, with `close()` neutered by
    hand, ran in 0.18s (one clean, fast, expected failure from the test that calls
    `close()` on purpose; no hang anywhere) where the equivalent `try`/`finally`
    version hung past 300s.

    Calling `destroy()` on an already-destroyed `Context` is a safe no-op (checked
    directly, not assumed), so a test that calls `close()`/uses `with` on purpose --
    because that is the behaviour it is testing -- registers here too, as a backup
    rather than a replacement for what it actually tests.
    """
    contexts = []

    def _register(obj):
        contexts.append(obj._ctx)
        return obj

    yield _register
    for ctx in contexts:
        ctx.destroy(linger=0)


#: **The rig lock this run's services take** (`service.rig_lock`; demo mode's Task 10): a file of
#: this process's own, so a `wlx taskd` a test serves never waits on a `wlx demo` running on this
#: computer, and a person's `wlx demo` is never refused for a test's. A test of the lock itself, and
#: each process a test starts, names its own.
os.environ.setdefault(
    "WLX_RIG_LOCK", str(Path(tempfile.mkdtemp(prefix="wlx-suite-")) / "wlx-taskd.lock"))


#: **The host clock the suite's subprocesses read** (lab-time spec §3.4): none, so every `wlx` a
#: test starts reads its clock as unknown and warns, deterministically on every host. Set, not
#: defaulted, so a developer's own environment cannot make a test's subprocess read a real clock.
#: It can only make a reading less certain.
os.environ[hostclock.ENV] = "unread"


@pytest.fixture(autouse=True)
def _host_clock(request, monkeypatch):
    """The suite's own process reads a fixed synchronized host clock whose source is `"test"`
    (lab-time spec §3.4), so no test's rows or warnings depend on the computer running it. A
    test marked `real_host_clock` tests the readers themselves and is left alone."""
    if request.node.get_closest_marker("real_host_clock") is not None:
        return

    def for_row(kind, read_at):
        assert kind in ("open", "pair", "close"), kind
        return hostclock.Reading("test", True, None, None, read_at)

    def for_warning(read_at):
        return hostclock.Reading("test", True, None, None, read_at)

    monkeypatch.setattr(hostclock, "for_row", for_row)
    monkeypatch.setattr(hostclock, "for_warning", for_warning)
