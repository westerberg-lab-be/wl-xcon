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
import platform
import sys
import tempfile
from pathlib import Path

import pytest

from wl_xcon import hostclock, software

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
# The eye tracker's request numbers (`xgaze.ORDER_FILE`), never the computer's own.
os.environ.setdefault("WLX_EYE_ORDER", str(Path(tempfile.mkdtemp(prefix="wlx-suite-")) / "order"))
# And the lock of the one program for each eye tracker (`xgaze.LOCKS`): each worker's own.
os.environ["WLX_EYE_LOCKS"] = tempfile.mkdtemp(prefix="wlx-suite-")


#: **The host clock the suite's subprocesses read** (lab-time spec §3.4): none, so every `wlx` a
#: test starts reads its clock as unknown and warns, deterministically on every host. Set, not
#: defaulted, so a developer's own environment cannot make a test's subprocess read a real clock.
#: It can only make a reading less certain.
os.environ[hostclock.ENV] = "unread"


#: **Which wl-xcon the suite's own process says it is** (`software`; XC-340): a made one, all of it
#: known, so no test's record or warnings depend on the checkout running it, and no test asks git
#: but those of the module itself.
software._taken = software.Taken("0.0.0", "0" * 40, True)


@pytest.fixture(autouse=True)
def _host_clock(request, monkeypatch):
    """The suite's own process reads a fixed synchronized host clock whose source is `"test"`
    (lab-time spec §3.4), so no test's rows or warnings depend on the computer running it. A
    test marked `real_host_clock` tests the readers themselves and is left alone.

    **Patched on the test's own `monkeypatch`**, so a test that calls `monkeypatch.undo()` ends
    this seam with its own patches, and its service then reads this host's clock, which
    `WLX_HOST_CLOCK=unread` makes unknown: such a test sets its patch back by hand instead (lab-time
    Task 5). A module-scoped fixture is built before this runs and reads it unknown too."""
    # chrony's held reading (`hostclock._held`, the pairs' since the whole-build review's I1)
    # starts empty in every test, so one test's reading never reaches another's pairs.
    monkeypatch.setattr(hostclock, "_held", None)
    if request.node.get_closest_marker("real_host_clock") is not None:
        return

    def for_row(kind, read_at):
        assert kind in ("open", "pair", "close"), kind
        return hostclock.Reading("test", True, None, None, read_at)

    def for_warning(read_at):
        return hostclock.Reading("test", True, None, None, read_at)

    monkeypatch.setattr(hostclock, "for_row", for_row)
    monkeypatch.setattr(hostclock, "for_warning", for_warning)


# ---------------------------------------------------------------------------
# The display's tests (build E): Linux on x86-64 only, required where they can run
# ---------------------------------------------------------------------------

#: `display`: needs the built `display/` binaries (`cargo build --release` in `display/`).
#: `display_gpu`: needs a Vulkan device as well, so it runs on wh-dws0.
_DISPLAY_MARKS = ("display", "display_gpu")
#: Where `cargo build --release` puts the display workspace's binaries.
DISPLAY_TARGET = _ROOT / "display" / "target" / "release"
#: `WLX_REQUIRE_DISPLAY`'s values: unset (skip on Linux, with the reason), `protocol` (the
#: `display` tests required, the GPU's deselected: CI's Linux runners), `1` (both required:
#: wh-dws0, through `tools/display_remote.sh`).
_DISPLAY_FLAGS = ("", "protocol", "1")
_DISPLAY_COUNTS = pytest.StashKey[dict]()


def _display_flag() -> str:
    flag = os.environ.get("WLX_REQUIRE_DISPLAY", "")
    if flag not in _DISPLAY_FLAGS:
        raise pytest.UsageError(
            f"WLX_REQUIRE_DISPLAY is {flag!r}; it is unset, 'protocol' (the display tests required, "
            f"the GPU's deselected) or '1' (both required)")
    return flag


def _display_can_run() -> bool:
    """The region and the display program are Linux on x86-64 only (ADR-0013)."""
    return platform.system() == "Linux" and platform.machine().lower() in ("x86_64", "amd64")


def pytest_collection_modifyitems(config, items):
    """**Off Linux x86-64 the display tests are deselected, not skipped** (build E's design §9.4:
    the suite's "none skipped" means none skipped where they can run), and the summary counts
    them. On Linux they are skipped with the reason when `WLX_REQUIRE_DISPLAY` is unset; under
    `protocol` the `display` tests run and the `display_gpu` ones are deselected with a line saying
    where they run; under `1` both run, and a missing binary fails (`display_binary`)."""
    flag = _display_flag()
    can_run = _display_can_run()
    keep, off_linux, gpu = [], [], []
    for item in items:
        marks = {mark.name for mark in item.iter_markers()} & set(_DISPLAY_MARKS)
        if not marks:
            keep.append(item)
        elif not can_run:
            off_linux.append(item)
        elif "display_gpu" in marks and flag == "protocol":
            gpu.append(item)
        else:
            if not flag:
                item.add_marker(pytest.mark.skip(reason=(
                    "WLX_REQUIRE_DISPLAY is unset: the display tests need the display/ binaries "
                    "(cargo build --release in display/), so set it to 'protocol' (or '1' with a "
                    "Vulkan device) to run them, as CI and tools/display_remote.sh do")))
            keep.append(item)
    if off_linux or gpu:
        config.hook.pytest_deselected(items=off_linux + gpu)
        items[:] = keep
    config.stash[_DISPLAY_COUNTS] = {"off_linux": len(off_linux), "gpu": len(gpu), "flag": flag,
                                     "can_run": can_run}


def _display_devices() -> list:
    """The Vulkan devices `tests/_display_match.py` drew on in this process, `[name, type]` each."""
    helper = sys.modules.get("_display_match")
    return sorted([list(device) for device in getattr(helper, "DEVICES", ())])


_DISPLAY_DEVICES = pytest.StashKey[list]()


def _display_stretch() -> list:
    """The 500 Hz stretch's records `tests/_display_match.py` holds in this process (build E's
    design §9.1: reported, never a failure), one sentence each."""
    helper = sys.modules.get("_display_match")
    return list(getattr(helper, "STRETCH", ()))


_DISPLAY_STRETCH = pytest.StashKey[list]()


def pytest_sessionfinish(session):
    """An xdist worker hands its counts, and the devices its display_gpu tests drew on, to the
    controller, which collected nothing itself."""
    workeroutput = getattr(session.config, "workeroutput", None)
    if workeroutput is not None and _DISPLAY_COUNTS in session.config.stash:
        workeroutput["wlx_display_counts"] = session.config.stash[_DISPLAY_COUNTS]
    if workeroutput is not None:
        workeroutput["wlx_display_devices"] = _display_devices()
        workeroutput["wlx_display_stretch"] = _display_stretch()


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    """xdist's controller: every worker collects the same tests, so any worker's counts are the
    run's."""
    counts = getattr(node, "workeroutput", {}).get("wlx_display_counts")
    if counts is not None:
        node.config.stash[_DISPLAY_COUNTS] = counts
    devices = node.config.stash.get(_DISPLAY_DEVICES, [])
    for device in getattr(node, "workeroutput", {}).get("wlx_display_devices", []):
        if device not in devices:
            devices.append(device)
    node.config.stash[_DISPLAY_DEVICES] = devices
    stretch = node.config.stash.get(_DISPLAY_STRETCH, [])
    stretch.extend(getattr(node, "workeroutput", {}).get("wlx_display_stretch", []))
    node.config.stash[_DISPLAY_STRETCH] = stretch


def pytest_terminal_summary(terminalreporter, config):
    # **Which device the GPU's codes came from** (build E's Task 3): a software device's match is
    # development evidence; the rig's GPU's is checked on wh-dws0.
    devices = sorted(config.stash.get(_DISPLAY_DEVICES, []) + _display_devices())
    for name, kind in dict.fromkeys(tuple(device) for device in devices):
        terminalreporter.write_line(f"display_gpu tests drew on: {name} ({kind})")
    # **The 500 Hz stretch** (design §9.1): what the rate test saw there, reported, never failed on.
    for line in sorted(config.stash.get(_DISPLAY_STRETCH, []) + _display_stretch()):
        terminalreporter.write_line(f"500 Hz stretch (reported, not the pass mark): {line}")
    counts = config.stash.get(_DISPLAY_COUNTS, None)
    if counts is None:
        return
    if counts["off_linux"]:
        terminalreporter.write_line(
            f"{counts['off_linux']} display tests need Linux (deselected, not skipped)")
    if counts["can_run"] and counts["flag"] == "protocol":
        terminalreporter.write_line(
            f"{counts['gpu']} display_gpu tests deselected: they need a Vulkan device and run on "
            f"wh-dws0 under WLX_REQUIRE_DISPLAY=1 (tools/display_remote.sh), their results committed")


@pytest.fixture(scope="session")
def display_binary():
    """`display_binary("wlx-peer")`: the built program's path. A display test runs only with
    `WLX_REQUIRE_DISPLAY` set, so a missing binary fails it rather than skipping."""

    def find(name: str) -> Path:
        path = DISPLAY_TARGET / name
        if not path.is_file():
            pytest.fail(
                f"WLX_REQUIRE_DISPLAY={os.environ.get('WLX_REQUIRE_DISPLAY', '')!r} but {path} is "
                f"not built: run cargo build --release in display/")
        return path

    return find
