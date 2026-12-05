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

import json
import os
import subprocess
import sys
import threading
import time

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
