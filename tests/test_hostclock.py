"""The host clock's state, read three ways and never raising (lab-time spec §3.4).

This computer is a Mac, with no chrony and no Linux `adjtimex`, and CI is Linux without
chronyd. So chrony is tested on canned `chronyc tracking` reports, fed through an injected
`run`, and no real `chronyc` is ever started here. The reports are written from chronyc 4.6's
documented labels and its example (`chronyc.html`, "Last updated 2024-08-29", read at
chrony-project.org/doc/4.6 on 2026-11-29). The kernel reader is tested on a fake call, and once
for real on whatever platform runs the suite, asserted with no skip.

Every test here but the fixture's own is marked `real_host_clock`, so the suite's fixture
(`tests/conftest.py`) leaves the entry points alone.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from wl_xcon import hostclock
from wl_xcon.hostclock import CHRONY_TIMEOUT_S, ENV, SOURCES, Reading

T = 1234.5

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
    """The man page's rule on a fake call: `TIME_ERROR` or `STA_UNSYNC` is not synchronized,
    `STA_NANO` makes `offset` nanoseconds, and `esterror` is microseconds."""
    def call(state, status, offset, esterror):
        return lambda: (state, status, offset, esterror)

    assert hostclock.kernel(T, call(0, 0, 250, 40)) == Reading(
        "kernel", True, pytest.approx(250e-6), pytest.approx(40e-6), T)
    nano = hostclock.kernel(T, call(1, hostclock.STA_NANO, -250, 40))
    assert nano.synchronized is True and nano.offset == pytest.approx(-250e-9)
    assert hostclock.kernel(T, call(hostclock.TIME_ERROR, 0, 0, 0)).synchronized is False
    assert hostclock.kernel(T, call(0, hostclock.STA_UNSYNC, 0, 0)).synchronized is False
    assert hostclock.kernel(
        T, call(0, hostclock.STA_UNSYNC | hostclock.STA_NANO, 0, 0)).synchronized is False
    assert (hostclock.TIME_ERROR, hostclock.STA_UNSYNC, hostclock.STA_NANO) == (5, 0x40, 0x2000)

    def fails():
        raise OSError(1, "Operation not permitted")
    assert unknown(hostclock.kernel(T, fails), "none")
    assert unknown(hostclock.kernel(T, call(-1, 0, 0, 0)), "none")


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


@pytest.mark.real_host_clock
def test_the_order_of_readers(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)

    spies = Spies(monkeypatch, SYNC_CHRONY, SYNC_KERNEL)
    assert hostclock.for_row("pair", T) is SYNC_KERNEL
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
    assert hostclock.for_row("open", T) is SYNC_CHRONY
    assert hostclock.for_row("pair", T) is SYNC_KERNEL
    assert hostclock.for_warning(T) is SYNC_CHRONY
    assert spies.calls == ["chrony", "kernel", "chrony"]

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
    assert SOURCES == ("chrony", "kernel", "none")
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
    assert said == [f"line {line} of {WORDS} could not be read as a row, so it was skipped in "
                    f"numbering this process" for line in (3, 4, 5, 6, 7, 8, 9)]

    (tmp_path / CLOCK).unlink()
    (tmp_path / CLOCK).mkdir()
    number, said = next_process(tmp_path)
    assert number == 2, "process 1, the largest left readable"
    assert said[0].startswith(f"{CLOCK} could not be read (")
    assert said[0].endswith("so it was counted as empty in numbering this process")
    assert len(said) == 8
