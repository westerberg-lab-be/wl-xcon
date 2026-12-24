"""The host clock's state, read four ways and never raising (lab-time spec §3.4).

This computer is a Mac, with no chrony and no Linux `adjtimex`, and CI is Linux without
chronyd. So chrony is tested on canned `chronyc tracking` reports, fed through an injected
`run`, and no real `chronyc` is ever started here. The reports are written from chronyc 4.6's
documented labels and its example (`chronyc.html`, "Last updated 2024-08-29", read at
chrony-project.org/doc/4.6 on 2026-11-29). The kernel reader is tested on a fake call, and once
for real on whatever platform runs the suite, asserted with no skip.

**wl-clock** (XC-930) is tested on invented reports in the shape of wl-time's schema 1, and on small
programs of that name on a test's own `PATH`; `_no_wl_clock` keeps a real one on this computer out.

Every test here but the fixture's own is marked `real_host_clock`, so the suite's fixture
(`tests/conftest.py`) leaves the entry points alone.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import tracemalloc

import pytest

from wl_xcon import hostclock
from wl_xcon.hostclock import CHRONY_TIMEOUT_S, ENV, SOURCES, Reading

T = 1234.5


@pytest.fixture(autouse=True)
def _no_wl_clock(monkeypatch):
    """No wl-clock installed, whatever this computer has; a test that wants one says so."""
    monkeypatch.setattr(hostclock, "installed", lambda: None)


#: chronyc 4.6's own example of `tracking`, verbatim from its documentation.
EXAMPLE = """\
Reference ID    : CB00710F (ntp1.example.net)
Stratum         : 3
Ref time (UTC)  : Fri Jan 27 09:49:17 2017
System time     : 0.000006523 seconds slow of NTP time
Last offset     : -0.000006747 seconds
RMS offset      : 0.000035822 seconds
Frequency       : 3.225 ppm slow
Residual freq   : -0.000 ppm
Skew            : 0.129 ppm
Root delay      : 0.013639022 seconds
Root dispersion : 0.001100737 seconds
Update interval : 64.2 seconds
Leap status     : Normal
"""


def report(leap="Normal", system="0.000006523 seconds slow of NTP time",
           delay="0.002000000 seconds", dispersion="0.001000000 seconds"):
    """The example, with the fields this reader uses replaced."""
    lines = []
    for line in EXAMPLE.splitlines():
        label = line.partition(":")[0].strip()
        value = {"Leap status": leap, "System time": system, "Root delay": delay,
                 "Root dispersion": dispersion}.get(label)
        if value is None and label in ("Leap status", "System time", "Root delay",
                                       "Root dispersion"):
            continue                         # `None` leaves the line out
        lines.append(line if value is None else f"{line.partition(':')[0]}: {value}")
    return "\n".join(lines) + "\n"


class Run:
    """An injected `subprocess.run`: records its call, then answers or raises."""

    def __init__(self, stdout="", returncode=0, raises=None):
        self.stdout, self.returncode, self.raises = stdout, returncode, raises
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(args, self.returncode, self.stdout, "")


def unknown(reading, source):
    return (reading.source == source and reading.synchronized is None
            and reading.offset is None and reading.error is None and reading.read_at == T)


@pytest.mark.real_host_clock
def test_chrony_parses_its_report():
    example = hostclock.chrony(T, run=Run(EXAMPLE))
    assert example == Reading("chrony", True, -0.000006523,
                              pytest.approx(0.000006523 + 0.001100737 + 0.5 * 0.013639022), T)

    assert hostclock.chrony(T, run=Run(report("Normal"))).synchronized is True
    assert hostclock.chrony(T, run=Run(report("Not synchronised"))).synchronized is False
    assert hostclock.chrony(T, run=Run(report("Insert second"))).synchronized is True
    assert hostclock.chrony(T, run=Run(report("Delete second"))).synchronized is True

    slow = hostclock.chrony(T, run=Run(report()))
    assert slow.source == "chrony" and slow.read_at == T
    assert slow.offset == -0.000006523
    assert slow.error == pytest.approx(0.000006523 + 0.001 + 0.001)
    # "fast" is the host clock ahead of true time, a positive offset: measured on wh-dws0 with the
    # clock stepped 0.2 s ahead (docs/measurements/wh-dws0/2026-12-03-chrony-sign.md).
    fast = hostclock.chrony(T, run=Run(report(system="0.000006523 seconds fast of NTP time")))
    assert fast.offset == 0.000006523
    assert fast.error == pytest.approx(0.000006523 + 0.001 + 0.001)

    # A state chrony names but this reader does not know is unknown, and what was read stays.
    odd = hostclock.chrony(T, run=Run(report("Sideways")))
    assert odd.synchronized is None and odd.offset == -0.000006523
    # A field in any unit but seconds (chronyc prints seconds: the wh-dws0 measurement of
    # 2026-12-03) is not read.
    ms = hostclock.chrony(T, run=Run(report(system="6.523 ms slow of NTP time")))
    assert ms.synchronized is True and ms.offset is None and ms.error is None
    no_delay = hostclock.chrony(T, run=Run(report(delay=None)))
    assert no_delay.offset == -0.000006523 and no_delay.error is None
    assert hostclock.chrony(T, run=Run(report(delay="nan seconds"))).error is None
    assert hostclock.chrony(T, run=Run(report(dispersion="-0.001 seconds"))).error is None


@pytest.mark.real_host_clock
@pytest.mark.parametrize("run", [
    Run(raises=FileNotFoundError(2, "No such file or directory", "chronyc")),
    Run(raises=subprocess.TimeoutExpired(["chronyc", "-n", "tracking"], CHRONY_TIMEOUT_S)),
    Run(raises=PermissionError(13, "Permission denied")),
    Run(raises=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")),
    Run(EXAMPLE, returncode=1),
    Run(""),
    Run("\x00garbage: : :\nnot a report\n"),
    Run(report(leap=None)),
], ids=["missing", "timeout", "permission", "undecodable", "exit 1", "empty", "garbage",
        "no leap status"])
def test_chrony_never_raises(run):
    assert unknown(hostclock.chrony(T, run=run), "chrony")
    assert len(run.calls) == 1


@pytest.mark.real_host_clock
def test_chrony_is_bounded_by_its_timeout():
    run = Run(EXAMPLE)
    hostclock.chrony(T, run=run)
    (args, kwargs), = run.calls
    assert args[0] == "chronyc" and args[-1] == "tracking"
    assert kwargs["timeout"] == CHRONY_TIMEOUT_S == 1.0
    assert kwargs["env"]["LC_ALL"] == "C"
    assert kwargs["env"]["PATH"] == os.environ.get("PATH", "")

    other = Run(EXAMPLE)
    hostclock.chrony(T, timeout=0.25, run=other)
    assert other.calls[0][1]["timeout"] == 0.25


@pytest.mark.real_host_clock
def test_the_kernel_reader_on_this_platform():
    reading = hostclock.kernel(T)
    assert reading.read_at == T
    if sys.platform.startswith("linux"):
        assert reading.source == "kernel"
        assert isinstance(reading.synchronized, bool)
    else:
        assert unknown(reading, "none")


@pytest.mark.real_host_clock
def test_the_kernel_reading_from_its_status():
    """The man page's rule on a fake call: `TIME_ERROR` or `STA_UNSYNC` is not synchronized.
    **`error` is `maxerror`**, the kernel's bound ("Maximum error"), never `esterror`, its
    estimate (the whole-build review's I1): the two differ here, and only `maxerror` is read. A
    `maxerror` at or past `KERNEL_SYNC_BOUND_S` is not synchronized, whatever the status says.
    **`offset` is never read** (I2, XC-610): under chrony the kernel's is 0 and means nothing, so
    it is unknown on every kernel reading, `STA_NANO` or not."""
    def call(state, status, offset, maxerror, esterror):
        return lambda: (state, status, offset, maxerror, esterror)

    assert hostclock.kernel(T, call(0, 0, 250, 5000, 40)) == Reading(
        "kernel", True, None, pytest.approx(5000e-6), T)
    nano = hostclock.kernel(T, call(1, hostclock.STA_NANO, -250, 5000, 40))
    assert nano.synchronized is True and nano.offset is None
    assert nano.error == pytest.approx(5e-3), "maxerror, in microseconds whatever STA_NANO says"
    assert hostclock.KERNEL_SYNC_BOUND_S == 1.0
    bound_us = round(hostclock.KERNEL_SYNC_BOUND_S * 1e6)
    assert hostclock.kernel(T, call(0, 0, 0, bound_us - 1, 40)).synchronized is True
    past = hostclock.kernel(T, call(0, 0, 0, bound_us, 40))
    assert past.synchronized is False and past.error == pytest.approx(1.0)
    assert past.source == "kernel" and past.offset is None
    assert hostclock.kernel(T, call(hostclock.TIME_ERROR, 0, 0, 0, 0)).synchronized is False
    assert hostclock.kernel(T, call(0, hostclock.STA_UNSYNC, 0, 0, 0)).synchronized is False
    assert hostclock.kernel(
        T, call(0, hostclock.STA_UNSYNC | hostclock.STA_NANO, 0, 0, 0)).synchronized is False
    assert (hostclock.TIME_ERROR, hostclock.STA_UNSYNC, hostclock.STA_NANO) == (5, 0x40, 0x2000)
    assert [name for name, _ in hostclock._Timex._fields_] == [
        "modes", "offset", "freq", "maxerror", "esterror", "status"]

    def fails():
        raise OSError(1, "Operation not permitted")
    assert unknown(hostclock.kernel(T, fails), "none")
    assert unknown(hostclock.kernel(T, call(-1, 0, 0, 0, 0)), "none")


class Spies:
    """`chrony`, `kernel` and `unread` replaced by recorders that answer what is set."""

    def __init__(self, monkeypatch, chrony, kernel):
        self.calls = []
        self.answers = {"chrony": chrony, "kernel": kernel, "unread": Reading("none", None,
                                                                              None, None, T)}
        for name in ("chrony", "kernel", "unread"):
            monkeypatch.setattr(hostclock, name, self._spy(name))

    def _spy(self, name):
        def spy(read_at, *args, **kwargs):
            assert read_at == T
            self.calls.append(name)
            return self.answers[name]
        return spy


SYNC_CHRONY = Reading("chrony", True, 1e-6, 2e-6, T)
SYNC_KERNEL = Reading("kernel", True, 3e-6, 4e-6, T)
BLANK_CHRONY = Reading("chrony", None, None, None, T)
BLANK_KERNEL = Reading("none", None, None, None, T)
#: What a pair writes from `SYNC_KERNEL`: its offset null, always (the whole-build review's I2).
PAIR_KERNEL = Reading("kernel", True, None, 4e-6, T)


@pytest.mark.real_host_clock
def test_the_order_of_readers(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)

    spies = Spies(monkeypatch, SYNC_CHRONY, SYNC_KERNEL)
    assert hostclock.for_row("pair", T) == PAIR_KERNEL, "nothing held: the kernel, offset null"
    assert spies.calls == ["kernel"]
    for kind in ("open", "close"):
        spies.calls.clear()
        assert hostclock.for_row(kind, T) is SYNC_CHRONY
        assert spies.calls == ["chrony"]
    spies.calls.clear()
    assert hostclock.for_warning(T) is SYNC_CHRONY
    assert spies.calls == ["chrony"]

    # A chrony that answered with something is kept, even without a state.
    partial = Reading("chrony", None, -1e-6, None, T)
    spies = Spies(monkeypatch, partial, SYNC_KERNEL)
    assert hostclock.for_row("open", T) is partial and spies.calls == ["chrony"]
    unsync = Reading("chrony", False, None, None, T)
    spies = Spies(monkeypatch, unsync, SYNC_KERNEL)
    assert hostclock.for_warning(T) is unsync and spies.calls == ["chrony"]

    # A chrony wholly unknown falls back to the kernel ...
    spies = Spies(monkeypatch, BLANK_CHRONY, SYNC_KERNEL)
    for kind in ("open", "close"):
        spies.calls.clear()
        assert hostclock.for_row(kind, T) is SYNC_KERNEL
        assert spies.calls == ["chrony", "kernel"]
    spies.calls.clear()
    assert hostclock.for_warning(T) is SYNC_KERNEL
    assert spies.calls == ["chrony", "kernel"]

    # ... and a kernel wholly unknown to none.
    spies = Spies(monkeypatch, BLANK_CHRONY, BLANK_KERNEL)
    for entry in (lambda: hostclock.for_row("open", T), lambda: hostclock.for_row("close", T),
                  lambda: hostclock.for_warning(T)):
        spies.calls.clear()
        assert entry().source == "none"
        assert spies.calls == ["chrony", "kernel", "unread"]
    spies.calls.clear()
    assert hostclock.for_row("pair", T).source == "none"
    assert spies.calls == ["kernel", "unread"]

    with pytest.raises(ValueError, match="row kind"):
        hostclock.for_row("pairs", T)


@pytest.mark.real_host_clock
def test_a_pair_takes_the_held_chrony_reading_while_it_is_fresh(monkeypatch):
    """**A pair's `sync` is chrony's latest reading, held** (the whole-build review's I1): every
    chrony read the open, the close and the warning's reader make is held, and a pair takes the
    held one while it is at most `HELD_CHRONY_MAX_AGE_S` old on the steady clock, its `read_at`
    the reading's own instant (the pair's instant less its age), its `offset` null and its
    `error` chrony's bound. **Taking it calls no reader.** Past the age, or once a chrony read
    answers without a state and a bound, the pair reads the kernel."""
    monkeypatch.delenv(ENV, raising=False)
    steady = [100.0]
    monkeypatch.setattr(hostclock, "_monotonic", lambda: steady[0])
    spies = Spies(monkeypatch, SYNC_CHRONY, SYNC_KERNEL)
    assert hostclock.HELD_CHRONY_MAX_AGE_S == 120.0

    assert hostclock.for_row("pair", T) == PAIR_KERNEL, "nothing held yet"
    hostclock.for_warning(T)                                 # the background reader's read
    spies.calls.clear()
    steady[0] += 30.0
    held = Reading("chrony", True, None, 2e-6, T)
    assert hostclock.for_row("pair", T + 30.0) == held, "read_at is the reading's own instant"
    steady[0] = 100.0 + hostclock.HELD_CHRONY_MAX_AGE_S
    assert hostclock.for_row("pair", T + hostclock.HELD_CHRONY_MAX_AGE_S) == held
    assert spies.calls == [], "a held reading is taken, never read"

    steady[0] += 0.001
    assert hostclock.for_row("pair", T) == PAIR_KERNEL, "too old: the kernel"
    assert spies.calls == ["kernel"]

    hostclock.for_row("open", T)                             # an open's read is held too
    spies.calls.clear()
    assert hostclock.for_row("pair", T) == held and spies.calls == []
    hostclock.for_row("close", T)
    spies.calls.clear()
    assert hostclock.for_row("pair", T) == held and spies.calls == []

    spies.answers["chrony"] = BLANK_CHRONY                   # chronyd stopped answering
    hostclock.for_warning(T)
    spies.calls.clear()
    assert hostclock.for_row("pair", T) == PAIR_KERNEL, "the held reading is dropped at once"
    assert spies.calls == ["kernel"]

    spies.answers["chrony"] = Reading("chrony", False, 1e-3, 9e-3, T)
    hostclock.for_warning(T)
    assert hostclock.for_row("pair", T) == Reading("chrony", False, None, 9e-3, T)

    spies.answers["chrony"] = Reading("chrony", True, 1e-6, None, T)    # a state, no bound
    hostclock.for_warning(T)
    assert hostclock.for_row("pair", T) == PAIR_KERNEL, "only a state with a bound is held"

    spies.answers["chrony"] = SYNC_CHRONY
    hostclock.for_warning(T)
    monkeypatch.setenv(ENV, "unread")
    assert hostclock.for_row("pair", T) == Reading("none", None, None, None, T)


@pytest.mark.real_host_clock
def test_a_pair_never_waits_on_a_chrony_read_under_way(monkeypatch):
    """**A pair never waits on chrony** (I1's ruling): while the warning's reader is held inside
    `chronyc` on another thread, a pair is taken at once from the reading held before, and the
    read under way is held only once it answers."""
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.setattr(hostclock, "_monotonic", lambda: 0.0)
    inside, go = threading.Event(), threading.Event()
    answers = [Reading("chrony", True, 1e-6, 2e-3, T)]

    def chrony(read_at, *args, **kwargs):
        if len(answers) > 1:
            inside.set()
            assert go.wait(5.0), "the test never let chronyc answer"
        return answers[-1]

    def kernel(read_at, *args, **kwargs):
        raise AssertionError("a fresh held reading needs no kernel read")

    monkeypatch.setattr(hostclock, "chrony", chrony)
    monkeypatch.setattr(hostclock, "kernel", kernel)
    hostclock.for_warning(T)
    answers.append(Reading("chrony", False, 1e-6, 7e-3, T))
    reader = threading.Thread(target=hostclock.for_warning, args=(T,))
    reader.start()
    try:
        assert inside.wait(5.0)
        began = time.monotonic()
        pair = hostclock.for_row("pair", T)
        took = time.monotonic() - began
    finally:
        go.set()
        reader.join(5.0)
    assert pair == Reading("chrony", True, None, 2e-3, T), "the reading held before"
    assert took < 1.0, "the pair did not wait for chronyc"
    assert hostclock.for_row("pair", T) == Reading("chrony", False, None, 7e-3, T)


@pytest.mark.real_host_clock
def test_unread_by_the_environment(monkeypatch):
    real_unread = hostclock.unread
    spies = Spies(monkeypatch, SYNC_CHRONY, SYNC_KERNEL)
    monkeypatch.setattr(hostclock, "unread", real_unread)
    monkeypatch.setenv(ENV, "unread")
    for entry in (lambda: hostclock.for_row("open", T), lambda: hostclock.for_row("pair", T),
                  lambda: hostclock.for_row("close", T), lambda: hostclock.for_warning(T)):
        assert entry() == Reading("none", None, None, None, T)
    assert spies.calls == []

    monkeypatch.setenv(ENV, "anything-else")
    assert hostclock.for_row("pair", T) == PAIR_KERNEL
    assert hostclock.for_row("open", T) is SYNC_CHRONY
    assert hostclock.for_warning(T) is SYNC_CHRONY
    assert spies.calls == ["kernel", "chrony", "chrony"]

    # No value of the variable makes an unread clock read as synchronized.
    spies = Spies(monkeypatch, BLANK_CHRONY, BLANK_KERNEL)
    for value in ("unread", "synchronized", "test", "chrony", "kernel", "1", ""):
        monkeypatch.setenv(ENV, value)
        for entry in (lambda: hostclock.for_row("open", T), lambda: hostclock.for_row("pair", T),
                      lambda: hostclock.for_warning(T)):
            assert entry().synchronized is None


@pytest.mark.real_host_clock
def test_the_reading_and_its_row():
    reading = Reading("kernel", False, -2e-6, 5e-6, T)
    assert reading.as_row() == {"source": "kernel", "synchronized": False, "offset": -2e-6,
                                "error": 5e-6, "read_at": T}
    assert list(reading.as_row()) == ["source", "synchronized", "offset", "error", "read_at"]
    assert hostclock.unread(T) == Reading("none", None, None, None, T)
    assert SOURCES == ("wl-clock", "chrony", "kernel", "none")
    assert ENV == "WLX_HOST_CLOCK"
    with pytest.raises(AttributeError):
        reading.source = "chrony"


def test_the_suites_fixture():
    """Without the marker the suite's process reads a fixed synchronized clock, and its
    subprocesses are told to read none."""
    for kind in ("open", "pair", "close"):
        reading = hostclock.for_row(kind, T)
        assert reading.source == "test" and reading.synchronized is True
        assert reading.read_at == T
    assert hostclock.for_warning(T).source == "test"
    assert hostclock.for_warning(T).synchronized is True
    assert "test" not in SOURCES
    assert os.environ[ENV] == "unread"


# --- wl-clock (XC-930) ----------------------------------------------------------------------------


def wl_report(**over) -> dict:
    """A report in schema 1's shape, every value invented; `over` replaces a field, `clock_*` one of
    its clock's."""
    clock = {"state": "locked", "synchronized": True, "source": "ptp", "set_by": "chrony",
             "offset_ns": -412, "bound_ns": 21000, "last_sync": "2027-02-03T09:14:06Z",
             "last_sync_age_s": 1, "ptp": None,
             "ntp": {"server": "192.0.2.1", "offset_ns": 15200, "bound_ns": 180000},
             "ptp_ntp_ns": None, "cross_check_ns": None}
    whole = {"schema": 1, "wl_clock": "9.9.9 (0000000)", "host": "wl-rig0-task", "boot_id": None,
             "taken_at": "2027-02-03T09:14:07.120Z", "verdict": "ok",
             "reason": "following the lab clock by PTP", "clock": clock, "readings": []}
    for name, value in over.items():
        if name.startswith("clock_"):
            clock[name.removeprefix("clock_")] = value
        else:
            whole[name] = value
    return whole


class WlRun:
    """`hostclock._first_bytes`: a report's JSON, or bytes as given, cut where the limit cuts them."""

    def __init__(self, report=None, raises=None):
        self.stdout = report if isinstance(report, bytes) else json.dumps(report).encode()
        self.raises, self.calls = raises, []

    def __call__(self, program, timeout, limit):
        self.calls.append((program, timeout, limit))
        if self.raises is not None:
            raise self.raises
        return self.stdout[:limit]


#: The reader itself, kept from a test's own stand-in for it.
_READ = hostclock.wl_clock


def asked(**over) -> Reading:
    return _READ(T, run=WlRun(wl_report(**over)))


def _program(folder, script: str, name: str = "wl-clock") -> str:
    """A real program at `folder`, `script` its shell commands."""
    path = folder / name
    path.write_text(f"#!/bin/sh\n{script}\n")
    path.chmod(0o755)
    return str(path)


def _says(report) -> str:
    return f"echo '{json.dumps(report)}'"


SILENT = hostclock.Judged("unknown", "wl-clock gave no answer")
UNASKED = hostclock.Judged("unknown", "wl-clock was not asked at this moment")


@pytest.mark.real_host_clock
def test_wl_clock_reads_its_report():
    reading = asked()
    assert reading.source == "wl-clock" and reading.synchronized is True and reading.read_at == T
    assert reading.offset == pytest.approx(-412e-9) and reading.error == pytest.approx(21e-6), (
        "nanoseconds to seconds, and the bound, which holds the offset already, as it is")
    assert reading.judged == hostclock.Judged(
        "ok", "following the lab clock by PTP", "locked", -412, 21000, "9.9.9 (0000000)",
        wl_report())

    # A holdover with no bound, and a field this reader does not know, kept in the report alone.
    held = asked(verdict="degraded", clock_state="holdover", clock_synchronized=False,
                 clock_offset_ns=None, clock_bound_ns=None, clock_new=[1], extra="x")
    assert (held.synchronized, held.offset, held.error) == (False, None, None)
    assert (held.judged.verdict, held.judged.state, held.judged.bound_ns) == (
        "degraded", "holdover", None)
    assert held.judged.report["extra"] == "x" and held.judged.report["clock"]["new"] == [1]
    assert "extra" not in held.as_row()


@pytest.mark.real_host_clock
def test_both_programs_give_one_sign_and_one_bound():
    """A clock 6523 ns ahead, as each says it: chrony's "fast" and wl-clock's positive offset."""
    fast = hostclock.chrony(T, run=Run(report(system="0.000006523 seconds fast of NTP time")))
    ahead = asked(clock_offset_ns=6523, clock_bound_ns=6523 + 1_000_000 + 1_000_000)
    assert fast.offset > 0 and ahead.offset == pytest.approx(fast.offset)
    assert ahead.error == pytest.approx(fast.error)


@pytest.mark.real_host_clock
@pytest.mark.parametrize("code, verdict", list(enumerate(hostclock.VERDICTS)))
def test_every_exit_code_comes_with_a_report(tmp_path, code, verdict):
    program = _program(tmp_path, f"{_says(wl_report(verdict=verdict))}\nexit {code}")
    reading = hostclock.wl_clock(T, program, timeout=30.0)
    assert reading.judged.verdict == verdict and reading.synchronized is True


@pytest.mark.real_host_clock
def test_its_limits_are_those_it_runs_with():
    run = WlRun(wl_report())
    assert hostclock.wl_clock(T, run=run).judged.verdict == "ok"
    assert run.calls == [("wl-clock", 2.5, 16 * 1024 + 1)]


@pytest.mark.real_host_clock
def test_a_word_outside_the_closed_lists_is_not_known():
    odd = asked(verdict="splendid")
    assert odd.judged.verdict == "unknown" and odd.judged.report["verdict"] == "splendid"
    assert odd.synchronized is True
    odd = asked(clock_state="drifting")
    assert odd.judged.state is None and odd.synchronized is None
    assert asked(clock_synchronized="yes").synchronized is None
    odd = asked(clock_offset_ns=True, clock_bound_ns=-1)
    assert (odd.offset, odd.judged.offset_ns, odd.error, odd.judged.bound_ns) == (None,) * 4


@pytest.mark.real_host_clock
def test_its_words_are_plain_and_bounded():
    odd = asked(reason="506 <b>Cannot</b>\ntalk & " + "x" * 900, wl_clock="v" * 900)
    assert odd.judged.reason.startswith("506 (lt)b(gt)Cannot(lt)/b(gt) talk (amp) xxx")
    assert len(odd.judged.reason) == hostclock.REASON_LIMIT and odd.judged.reason.endswith("…")
    assert len(odd.judged.wl_clock) == hostclock.VERSION_LIMIT
    assert "<b>" in odd.judged.report["reason"], "the report is kept as it came"
    assert asked(reason=None).judged.reason is None


def _sized(size: int) -> bytes:
    bare = len(json.dumps(wl_report(pad="")).encode())
    return json.dumps(wl_report(pad="p" * (size - bare))).encode()


@pytest.mark.real_host_clock
@pytest.mark.parametrize("run", [
    WlRun(raises=FileNotFoundError(2, "No such file or directory")),
    WlRun(raises=subprocess.TimeoutExpired(["wl-clock"], 2.5)),
    WlRun(raises=PermissionError(13, "Permission denied")),
    WlRun(b""), WlRun(b"\xff"), WlRun(b"{"), WlRun(b"[]"), WlRun(b"[" * 9000),
    WlRun(wl_report(schema=2)), WlRun(wl_report(schema=True)), WlRun(wl_report(schema="1")),
    WlRun(wl_report(verdict=None)), WlRun(wl_report(clock=None)), WlRun({"schema": 1}),
    WlRun(wl_report(clock_offset_ns=float("nan"))), WlRun(wl_report(extra=float("inf"))),
    WlRun(wl_report(clock_offset_ns=10 ** 400)),
    WlRun(_sized(hostclock.WL_CLOCK_REPORT_LIMIT + 1)),
], ids=["missing", "late", "permission", "empty", "undecodable", "cut", "a list", "deep",
        "schema 2", "schema true", "schema text", "no verdict", "no clock", "bare", "nan",
        "infinity", "too large a figure", "too large"])
def test_no_complete_report_is_unknown_and_never_raises(run):
    reading = hostclock.wl_clock(T, run=run)
    assert reading == Reading("wl-clock", None, None, None, T, SILENT)
    assert len(run.calls) == 1


@pytest.mark.real_host_clock
def test_a_report_of_the_largest_size_is_taken():
    run = WlRun(_sized(hostclock.WL_CLOCK_REPORT_LIMIT))
    assert len(run.stdout) == 16 * 1024
    assert hostclock.wl_clock(T, run=run).judged.verdict == "ok"


class WithWlClock(Spies):
    """`Spies`, with wl-clock installed and answering `wl` ("late" advances the steady clock)."""

    def __init__(self, monkeypatch, wl, chrony=SYNC_CHRONY, kernel=SYNC_KERNEL):
        super().__init__(monkeypatch, chrony, kernel)
        self.wl, self.steady, self.takes, self.read_ats = wl, 100.0, 0.0, []
        monkeypatch.delenv(ENV, raising=False)
        monkeypatch.setattr(hostclock, "installed", lambda: "/opt/wl-clock")
        monkeypatch.setattr(hostclock, "wl_clock", self._wl_clock)
        monkeypatch.setattr(hostclock, "_monotonic", lambda: self.steady)

    def _wl_clock(self, read_at, program):
        assert program == "/opt/wl-clock"
        self.calls.append("wl-clock")
        self.steady += self.takes
        return self.wl

    def _spy(self, name):
        def spy(read_at, *args, **kwargs):
            self.calls.append(name)
            self.read_ats.append(read_at)
            return self.answers[name]
        return spy


BLANK_WL = Reading("wl-clock", None, None, None, T, SILENT)
#: The six fields a row carries when wl-clock judged nothing, by its reason.
NOTHING = {"state": None, "offset_ns": None, "bound_ns": None, "wl_clock": None}


@pytest.mark.real_host_clock
def test_wl_clock_is_asked_first_where_it_is_installed(monkeypatch):
    good = asked()
    spies = WithWlClock(monkeypatch, good)
    for entry in (lambda: hostclock.for_row("open", T), lambda: hostclock.for_row("close", T),
                  lambda: hostclock.for_warning(T)):
        spies.calls.clear()
        assert entry() is good and spies.calls == ["wl-clock"], "asked now, though one is held"

    spies.wl = BLANK_WL
    spies.calls.clear()
    got = hostclock.for_row("open", T)
    assert spies.calls == ["wl-clock", "chrony"]
    assert (got.source, got.synchronized, got.offset, got.error) == ("chrony", True, 1e-6, 2e-6)
    assert got.as_row(whole=True) == {**SYNC_CHRONY.as_row(), "verdict": "unknown",
                                      "reason": "wl-clock gave no answer", **NOTHING,
                                      "wl_clock_report": None}
    spies.answers["chrony"] = BLANK_CHRONY
    got = hostclock.for_warning(T)
    assert got.source == "kernel" and got.judged == SILENT
    spies.answers["kernel"] = BLANK_KERNEL
    got = hostclock.for_warning(T)
    assert got.source == "none" and got.judged == SILENT

    # A complete report that knows nothing of the clock gives way too, and keeps its own words.
    spies.answers["chrony"] = SYNC_CHRONY
    spies.wl = asked(verdict="unknown", reason="chronyc did not answer", clock_state=None,
                     clock_synchronized=None, clock_offset_ns=None, clock_bound_ns=None)
    got = hostclock.for_row("open", T)
    assert got.source == "chrony" and got.judged.reason == "chronyc did not answer"
    assert got.as_row(whole=True)["wl_clock_report"]["schema"] == 1

    monkeypatch.setenv(ENV, "unread")
    spies.calls.clear()
    assert hostclock.for_row("open", T).judged is None and spies.calls == ["unread"]


@pytest.mark.real_host_clock
def test_a_reading_after_a_late_wl_clock_is_dated_when_it_was_taken(monkeypatch):
    spies = WithWlClock(monkeypatch, BLANK_WL, chrony=BLANK_CHRONY)
    spies.takes = 2.5
    hostclock.for_row("open", T)
    assert spies.read_ats == [T + 2.5, T + 2.5], "chrony's and the kernel's"
    spies.answers["chrony"] = Reading("chrony", True, 1e-6, 2e-6, T + 2.5)
    hostclock.for_row("open", T)                              # held, asked at the steady 105.0
    spies.steady += 10.0
    assert hostclock.for_row("pair", T + 12.5).read_at == T + 2.5


@pytest.mark.real_host_clock
def test_a_pair_carries_the_held_judgment_and_never_an_old_one(monkeypatch):
    spies = WithWlClock(monkeypatch, asked())
    six = {"verdict": "ok", "reason": "following the lab clock by PTP", "state": "locked",
           "offset_ns": -412, "bound_ns": 21000, "wl_clock": "9.9.9 (0000000)"}
    hostclock.for_warning(T)
    spies.calls.clear()
    spies.steady += hostclock.HELD_CHRONY_MAX_AGE_S
    assert hostclock.for_row("pair", T + hostclock.HELD_CHRONY_MAX_AGE_S).as_row() == {
        "source": "wl-clock", "synchronized": True, "offset": None, "error": 21000 / 1e9,
        "read_at": T, **six}
    assert spies.calls == [], "no program run, and no reader"

    spies.steady += 0.001
    not_asked = {"verdict": "unknown", "reason": "wl-clock was not asked at this moment", **NOTHING}
    assert hostclock.for_row("pair", T).as_row() == {**PAIR_KERNEL.as_row(), **not_asked}
    assert spies.calls == ["kernel"]
    spies.answers["kernel"] = BLANK_KERNEL
    assert hostclock.for_row("pair", T).judged == UNASKED

    # A holdover whose bound is not known is held: its verdict says what that means.
    spies.wl = asked(verdict="degraded", clock_state="holdover", clock_synchronized=False,
                     clock_offset_ns=None, clock_bound_ns=None)
    hostclock.for_warning(T)
    pair = hostclock.for_row("pair", T)
    assert (pair.source, pair.synchronized, pair.judged.state) == ("wl-clock", False, "holdover")

    # wl-clock silent and chrony answering: chrony's is held, with what the row said of wl-clock.
    spies.wl = BLANK_WL
    hostclock.for_warning(T)
    pair = hostclock.for_row("pair", T)
    assert (pair.source, pair.offset, pair.judged) == ("chrony", None, SILENT)
    # Both silent: nothing is held, and the pair was not judged at its moment.
    spies.answers["chrony"] = BLANK_CHRONY
    hostclock.for_warning(T)
    assert hostclock.for_row("pair", T).judged == UNASKED


def _rows(directory, process, *kinds):
    """An `open` row, its reading waited for and put in, then one of each of `kinds`."""
    clocks = {"wall_now": lambda: T, "host_time": lambda: T}
    opening = hostclock.Opening(directory, process, opened=T, **clocks)
    assert opening._read.wait(5.0) and opening.settle()
    for kind in kinds:
        hostclock.write_row(directory, kind, process, **clocks)


@pytest.mark.real_host_clock
def test_the_rows_that_carry_the_whole_report(tmp_path, monkeypatch):
    WithWlClock(monkeypatch, asked(reason="a <b> of 3"))
    _rows(tmp_path, 0, "pair", "close")
    rows = [json.loads(line)["sync"] for line in (tmp_path / hostclock.CLOCK).read_text()
            .splitlines()]
    assert [row.get("wl_clock_report", "left out") for row in rows] == [
        wl_report(reason="a <b> of 3"), "left out", wl_report(reason="a <b> of 3")]
    assert [row["reason"] for row in rows] == ["a (lt)b(gt) of 3"] * 3

    monkeypatch.setattr(hostclock, "installed", lambda: None)
    monkeypatch.setattr(hostclock, "_held", None)
    _rows(tmp_path, 1, "pair")
    for line in (tmp_path / hostclock.CLOCK).read_text().splitlines()[3:]:
        assert list(json.loads(line)["sync"]) == [
            "source", "synchronized", "offset", "error", "read_at"], "not installed: left out"


@pytest.mark.real_host_clock
def test_the_program_itself_is_run_and_cut_off(tmp_path, monkeypatch):
    """A real program named wl-clock on `PATH`: its report is read beside its exit code 2; one that
    hangs is cut off at its own limit, and chrony, hanging too, at its own."""
    monkeypatch.undo()
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.setattr(hostclock, "_held", None)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert hostclock.installed() is None

    def program(name, script):
        path = tmp_path / name
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    said = json.dumps(wl_report(verdict="down"))
    program("wl-clock", f"echo '{said}'\necho noise >&2\nexit 2")
    assert hostclock.installed() == str(tmp_path / "wl-clock")
    reading = hostclock.for_row("open", T)
    assert (reading.source, reading.judged.verdict) == ("wl-clock", "down")

    cut_at, read = [], hostclock._first_bytes

    def cut(real_run):
        def run(*args, **kwargs):
            try:
                return real_run(*args, **kwargs)
            except subprocess.TimeoutExpired as late:
                cut_at.append(late.timeout)
                raise
        return run

    program("wl-clock", "exec /bin/sleep 30")
    program("chronyc", "exec /bin/sleep 30")
    monkeypatch.setattr(hostclock, "WL_CLOCK_TIMEOUT_S", 0.3)
    monkeypatch.setattr(hostclock, "CHRONY_TIMEOUT_S", 0.2)
    real_wl, real_chrony = hostclock.wl_clock, hostclock.chrony
    monkeypatch.setattr(hostclock, "wl_clock", lambda at, program: real_wl(at, program, run=cut(read)))
    monkeypatch.setattr(hostclock, "chrony", lambda at: real_chrony(at, run=cut(subprocess.run)))
    assert hostclock.for_row("open", T).judged == SILENT
    assert cut_at == [0.3, 0.2]
    assert hostclock.LONGEST_WAIT_S == 3.5


#: More than a report may be, by far, and little enough that a reader that kept it all would fail
#: the test and not the computer.
_FLOOD = 64 << 20


def _peak(read) -> tuple:
    """What `read` gave, and the most memory Python held meanwhile, in bytes."""
    tracemalloc.start()
    try:
        return read(), tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _gone(pid_file) -> bool:
    """Whether the process whose number `pid_file` holds ends, looked at for up to 5 s."""
    pid, until = int(pid_file.read_text()), time.monotonic() + 5.0
    while time.monotonic() < until:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.01)
    os.kill(pid, 9)
    return False


@pytest.mark.real_host_clock
def test_a_program_that_floods_is_read_to_the_limit_and_killed(tmp_path):
    """A real program that writes 64 MiB and stays: read as one that gave no report, long before its
    time limit, its output never kept, and the program gone."""
    program = _program(tmp_path, f"echo $$ > {tmp_path}/pid\n"
                                 f"/usr/bin/head -c {_FLOOD} /dev/zero\nexec /bin/sleep 60")
    began = time.monotonic()
    reading, held = _peak(lambda: hostclock.wl_clock(T, program, timeout=30.0))
    assert reading == Reading("wl-clock", None, None, None, T, SILENT)
    assert time.monotonic() - began < 20.0, "cut at its limit in bytes, not in time"
    assert held < 1 << 20
    assert _gone(tmp_path / "pid")


@pytest.mark.real_host_clock
def test_a_programs_error_output_is_never_kept_and_never_blocks_it(tmp_path):
    program = _program(tmp_path, f"/usr/bin/head -c {_FLOOD} /dev/zero >&2\n{_says(wl_report())}")
    reading, held = _peak(lambda: hostclock.wl_clock(T, program, timeout=30.0))
    assert reading.judged.verdict == "ok" and held < 1 << 20


@pytest.mark.real_host_clock
@pytest.mark.parametrize("child, timeout, verdict", [
    ("/bin/sleep 60 >/dev/null 2>&1 &", 30.0, "ok"),    # it let the output go: the report is whole
    ("/bin/sleep 60 &", 1.0, "unknown"),                # it holds the output: never known to end
], ids=["output let go", "output held"])
def test_a_child_the_program_leaves_is_killed_with_it(tmp_path, child, timeout, verdict):
    program = _program(tmp_path, f"{child}\necho $! > {tmp_path}/pid\n{_says(wl_report())}")
    assert hostclock.wl_clock(T, program, timeout=timeout).judged.verdict == verdict
    assert _gone(tmp_path / "pid")


# --- a resume's number (lab-time Task 4) ---------------------------------------------------------


@pytest.mark.real_host_clock
def test_next_process_is_one_past_the_largest_readable_row(tmp_path):
    """`next_process` (spec §3.2): 0 over a folder with neither file; otherwise one past the
    largest whole, non-negative `process` in either file. Every other line but a blank one is
    skipped and named by its file and line, and a file that cannot be read counts as empty, said
    once. It never raises. `Session.resume`'s own tests are `tests/test_lab_time_clock.py`."""
    from wl_xcon.codelog import WORDS
    from wl_xcon.hostclock import CLOCK, PAIR_EVERY_S, next_process

    assert (CLOCK, WORDS, PAIR_EVERY_S) == ("clock.jsonl", "words.jsonl", 60.0)
    assert next_process(tmp_path) == (0, [])
    assert next_process(tmp_path / "not-there") == (0, [])
    (tmp_path / CLOCK).write_text('{"kind": "open", "process": 0}\n'
                                  '{"kind": "close", "process": 2}\n')
    (tmp_path / WORDS).write_bytes(b"\n".join([
        b'{"process": 1, "n": 0}',
        b"",
        b'{"process": -4, "n": 0}',
        b'{"process": true, "n": 0}',
        b'{"process": 7.0, "n": 0}',
        b"[7]",
        b'{"n": 3}',
        b"\xff\xfe",
        b'{"process": 9, "n"',
    ]))

    number, said = next_process(tmp_path)

    assert number == 3
    assert said == [f"line {line} from the end of {WORDS} could not be read as a row, so it was "
                    f"skipped in numbering this process" for line in (1, 2, 3, 4, 5, 6, 7)]

    (tmp_path / CLOCK).unlink()
    (tmp_path / CLOCK).mkdir()
    number, said = next_process(tmp_path)
    assert number == 2, "process 1, the largest left readable"
    assert said[0].startswith(f"{CLOCK} could not be read (")
    assert said[0].endswith("so it was counted as empty in numbering this process")
    assert len(said) == 8


@pytest.mark.real_host_clock
def test_next_process_reads_each_file_from_its_end(tmp_path, monkeypatch):
    """**The whole-build review's M6.** A resume runs on `wlx taskd`'s thread, which takes the
    Stop, and an 8 h session's word log holds hundreds of thousands of rows. Rows are appended in
    process order, so each file is read from its end, in blocks, until a line parses as a row:
    a torn last line costs one more line, never the file. Lines skipped are said, counted from
    the end."""
    from wl_xcon.codelog import WORDS
    from wl_xcon.hostclock import CLOCK, next_process

    rows = [json.dumps({"process": 0, "n": n, "word": 4130, "at": 1.0 + n}) for n in range(30000)]
    rows += [json.dumps({"process": 1, "n": n, "word": 4131, "at": 9.0 + n}) for n in range(3)]
    (tmp_path / WORDS).write_text("\n".join(rows) + "\n" + '{"process": 1, "n": 3, "wo')
    (tmp_path / CLOCK).write_text('{"kind": "open", "process": 0}\n{"kind": "open", "process": 1}'
                                  '\n\n')
    parsed = []
    real = hostclock._process_of

    def spy(line):
        parsed.append(line)
        return real(line)

    monkeypatch.setattr(hostclock, "_process_of", spy)
    assert next_process(tmp_path) == (2, [
        f"line 1 from the end of {WORDS} could not be read as a row, so it was skipped in "
        f"numbering this process"])
    assert len(parsed) == 3, "the clock's last row, the torn line, and the word log's last row"

    (tmp_path / WORDS).write_text('{"process": 4}' + "x" * 200_000 + "\n")
    parsed.clear()
    number, said = next_process(tmp_path)
    assert number == 2 and len(said) == 1, "a line longer than a block is one line"
    assert parsed == [b'{"kind": "open", "process": 1}', b'{"process": 4}' + b"x" * 200_000]
