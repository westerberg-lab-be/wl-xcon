"""The host clock's synchronization state, read four ways and never raising (lab-time spec
§3.4).

The clock rows of `xcon/clock.jsonl` (spec §3.3) and the open's host-clock warning (spec §4) each
carry a `Reading` of this computer's clock: who said so (`source`), whether it is synchronized,
its offset and an error bound, and the anchored instant it was read. The rows are written here
too (`write_row`, into `CLOCK`), and a resume's process number is read from them and from the
word log (`next_process`); `taskd.Session` decides when (its `open`, `resume`, `_lab_time` and
`end`).

**Four readers, none of which ever raises.** A fault of any kind is an unknown reading
(`synchronized` None) with its source named, because lab time never refuses an animal's session:
- `wl_clock` runs wl-time's `wl-clock` where it is installed (`installed`; XC-930), bounded by
  `WL_CLOCK_TIMEOUT_S`, read no further than a report may be long and killed with whatever it started
  (`_first_bytes`), and is asked first; where it is not, the other three are all there is. It alone
  judges the clock (`Judged`), and its judgment stays with the reading whichever reader then gives the
  state;
- `chrony` runs `chronyc -n tracking`, bounded by `CHRONY_TIMEOUT_S`;
- `kernel` makes one read-only `adjtimex(2)` call, on Linux only. Its `error` is `maxerror`, the
  kernel's bound, and it reads as synchronized only while that is under `KERNEL_SYNC_BOUND_S`;
  its `offset` is never read (the whole-build review's I1 and I2);
- `unread` reads nothing: source `"none"`, everything unknown.

**Two entry points name the order**, so that no Stop or reward in a run ever waits on a
subprocess (the plan's Global Constraints): `for_row("pair", ...)` never runs wl-clock or chrony, and
only the open, the close and the warning do. **The longest one of those takes** is
`WL_CLOCK_TIMEOUT_S + CHRONY_TIMEOUT_S`, wl-clock hanging and then chrony (`LONGEST_WAIT_S`), and
**while a session is open no command waits on one**: an open's reading is taken on a thread of its own
(`Opening`), as `wlx taskd`'s for the warning is; only a close, which nothing follows, waits.
Callers use them as `hostclock.for_row(...)` and
`hostclock.for_warning(...)`, never imported by name, so the suite's fixture can replace them.

**A pair takes wl-clock's or chrony's latest reading, held** (the whole-build review's I1; what is
said of chrony here holds for wl-clock's, by one age rule). A pair that reads the kernel instead
never carries the last judgment: where wl-clock is installed its verdict is `unknown`, not asked at
that moment. Every chrony read
the entry points make (the open's, the close's, and `wlx taskd`'s background reader's for the
warning) is held, with the steady clock's instant it was asked at; one that answers without a state
and a bound drops the one held. A pair takes the held reading, never reading chrony and never
waiting on a read under way, while it is at most `HELD_CHRONY_MAX_AGE_S` old, and reads the kernel
otherwise. So a chronyd that stops answering shows in every pair within
`STOPPED_DAEMON_SHOWS_WITHIN_S` of its last update, not after the kernel's own 16 s limit.

**The seams (spec §3.4).** `WLX_HOST_CLOCK=unread` (`ENV`) makes both entry points return
`unread` and call no reader; it can only make a reading less certain, and no value of it makes a
clock read as synchronized. `tests/conftest.py` sets it for the suite's subprocesses and replaces
both entry points in the suite's own process with a synchronized reading whose source is
`"test"`, a source no rig row can carry (`SOURCES` does not hold it).

**Measured on a chronyd host** (wh-dws0, `tools/measure_lab_time.py`, 2026-12-03;
`docs/measurements/wh-dws0/2026-12-03-lab-time.md`, spec §6):
- an unprivileged user (uid 1000) ran `chronyc tracking` there, exit status 0;
- chronyc prints each field read here in seconds (a field in any other unit is still not read);
- the kernel's reading agreed with chrony's on all 61 rows of ten minutes, the host synchronized
  throughout (`STA_UNSYNC` clear, state `TIME_OK`), and chronyd kept `esterror` current; the step
  to not synchronized was not seen;
- under chrony the kernel's `offset` reads 0: it carries nothing, so its sign is moot.

The run recorded the kernel's `esterror`, which this reader read then, and not `maxerror`, which
it reads since the whole-build review (I1): how far under `KERNEL_SYNC_BOUND_S` a healthy chronyd
keeps `maxerror` was not measured there (XC-609).

**The sign of "slow" and "fast"** in `System time` was read on wh-dws0 on 2026-12-03 with the clock
stepped 0.2 s ahead on purpose: every row from t+1 s to t+9 s read "fast of NTP time" with a
positive `Last offset` (`docs/measurements/wh-dws0/2026-12-03-chrony-sign.md`). So "fast" is a host
clock ahead of true time and reads as a positive offset.
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from wl_xcon import codelog

#: **How long `chronyc tracking` may take** before its reading is unknown, in seconds. An
#: engineering default, not a measurement. It bounds the open's and the close's wait on chronyc.
CHRONY_TIMEOUT_S = 1.0

#: **How long `wl-clock` may take** before its reading is unknown, in seconds: a little over the 2 s
#: within which it promises to answer (wl-time's `docs/wl-clock.md`, schema 1, read 2026-12-23). An
#: engineering default, not a measurement.
WL_CLOCK_TIMEOUT_S = 2.5

#: **The longest an open, a close or a reading for the warning waits on the readers**, in seconds, by
#: their limits and not measured: wl-clock hangs, then chronyc does.
LONGEST_WAIT_S = WL_CLOCK_TIMEOUT_S + CHRONY_TIMEOUT_S

#: The program, and its report's version this reader knows. Any other version is no report.
WL_CLOCK = "wl-clock"
WL_CLOCK_SCHEMA = 1

#: **The largest report taken**, in bytes; a larger one is no report, and no more than a byte past it is
#: ever read (`_first_bytes`). An engineering default: it bounds a clock row's size.
WL_CLOCK_REPORT_LIMIT = 16 * 1024

#: The longest `reason` and `wl_clock` (its version) a row or a warning carries, in characters:
#: engineering defaults. `reason` can quote another program.
REASON_LIMIT = 240
VERSION_LIMIT = 64

#: wl-clock's closed lists (its schema 1). A word outside them is not known.
VERDICTS = ("ok", "degraded", "down", "unknown")
STATES = ("locked", "holdover", "free-run")

#: What a row's `reason` says where wl-clock is installed and judged nothing: no complete report in
#: time, and a pair that read the kernel.
NO_ANSWER = "wl-clock gave no answer"
NOT_ASKED = "wl-clock was not asked at this moment"
#: And an open's row until its reading comes (`Opening`): what stays where the process was killed, or
#: its session closed, before that.
NOT_YET = "wl-clock had not answered when this row was written"

#: The environment variable whose value `"unread"` makes both entry points return `unread`.
ENV = "WLX_HOST_CLOCK"

#: Every source a rig's reading can name. `"test"` is the suite fixture's alone.
SOURCES = ("wl-clock", "chrony", "kernel", "none")

#: The row kinds of `clock.jsonl` (spec §3.3) that `for_row` takes.
_KINDS = ("open", "pair", "close")

#: **The clock log's file**, in a session's `xcon/` folder (spec §3.3): each process's `open`,
#: its `pair`s and its `close`.
CLOCK = "clock.jsonl"

#: **How long after a process's last clock row a pair is due**, in seconds on the anchored clock,
#: written at the first boundary after (spec §3.3). wl-preproc's ask ("once a minute", its W1),
#: an engineering default, not a timing claim: a trial runs to its end first, so the gap between
#: two rows can reach a trial's length.
PAIR_EVERY_S = 60.0

#: **How old chrony's held reading may be when a pair takes it**, in seconds on the steady clock
#: (the whole-build review's I1). A design choice, an engineering default, not a measurement: two
#: of `service.HOST_CLOCK_EVERY_S`, so between runs, where `wlx taskd` reads chrony once a minute
#: on a thread of its own, a pair always finds one, and in a run, where nothing reads chrony, a
#: pair turns to the kernel two minutes after the last reading.
HELD_CHRONY_MAX_AGE_S = 120.0

#: **The kernel's `maxerror` at or past which its reading is not synchronized**, in seconds (the
#: whole-build review's I1). A design choice, an engineering default, not a measurement. chronyd
#: writes `maxerror` at each update from a source it may select (chrony's `sys_timex.c`
#: `set_sync_status`, from `reference.c`'s `update_sync_status`, called from `sources.c`'s
#: `SRC_UpdateStatus`), and the kernel adds `KERNEL_MAXERROR_GROWTH` to it each second between
#: (below); chrony's default longest poll is 1024 s ("maxpoll ... The default is 10 (1024
#: seconds)", `doc/chrony.conf.adoc`), so a healthy chronyd at its default adds at most 0.512 s
#: between updates, under this bound. Both read at their sources' master on 2026-12-03 (chrony
#: `372462ca`, Linux `d06ce6f1`); not seen on a rig (XC-609).
KERNEL_SYNC_BOUND_S = 1.0

#: **What the kernel adds to `maxerror` each second**, in seconds a second: Linux's
#: `kernel/time/ntp.c` `second_overflow`, "Bump the maxerror field", `time_maxerror += MAXFREQ /
#: NSEC_PER_USEC`, with `MAXFREQ 500000 /* max frequency error (ns/s) */` (`include/linux/
#: timex.h`): 500 µs a second, until it passes `NTP_PHASE_LIMIT` (16 s) and the kernel sets
#: `STA_UNSYNC`. Read at Linux's master `d06ce6f1` on 2026-12-03; a source's constant, not a
#: measurement of any host.
KERNEL_MAXERROR_GROWTH = 500e-6

#: **How soon after a chronyd's last update every pair reads not synchronized**, in seconds, from
#: the constants above and not measured: a held reading is dropped by `HELD_CHRONY_MAX_AGE_S`, and
#: the kernel's `maxerror`, which chronyd last wrote at or above zero, reaches
#: `KERNEL_SYNC_BOUND_S` by `KERNEL_SYNC_BOUND_S / KERNEL_MAXERROR_GROWTH`. The kernel's own
#: `STA_UNSYNC` would take 16 s of `maxerror`: 32,000 s.
STOPPED_DAEMON_SHOWS_WITHIN_S = max(HELD_CHRONY_MAX_AGE_S,
                                    KERNEL_SYNC_BOUND_S / KERNEL_MAXERROR_GROWTH)

#: The steady clock a held reading's age is counted on; a seam the tests replace.
_monotonic = time.monotonic

#: **The latest reading held for the pairs and the steady instant it was asked at** (`_hold`): None
#: before any was asked for; its reading None when the last one asked for is not held; and third,
#: whether wl-clock was installed then, which a pair that reads the kernel says (`NOT_ASKED`).
#: Replaced whole, never changed in place, so a pair reads it without a lock.
_held: tuple | None = None


@dataclass(frozen=True, slots=True)
class Judged:
    """**What wl-clock said of the clock** (XC-930): the fields a clock row's `sync` carries beside
    `synchronized`, under wl-clock's own names and in its own units, as agreed with wl-xpreproc on
    2026-12-23. `verdict` is one of `VERDICTS`; `state` one of `STATES`, or None; `offset_ns`
    (positive when this computer is ahead) and `bound_ns` (which includes the offset's size) are
    nanoseconds or None; `reason` and `wl_clock` are plain text, cut to `REASON_LIMIT` and
    `VERSION_LIMIT`. `report` is the whole report as parsed, or None when no complete one came."""

    verdict: str
    reason: str | None = None
    state: str | None = None
    offset_ns: int | float | None = None
    bound_ns: int | float | None = None
    wl_clock: str | None = None
    report: dict | None = None

    def as_row(self, whole: bool) -> dict:
        """The keys of a row's `sync`; with `whole`, an `open`'s or a `close`'s, the report too."""
        said = {"verdict": self.verdict, "reason": self.reason, "state": self.state,
                "offset_ns": self.offset_ns, "bound_ns": self.bound_ns, "wl_clock": self.wl_clock}
        if whole:
            said["wl_clock_report"] = self.report
        return said


@dataclass(frozen=True, slots=True)
class Reading:
    """One reading of the host clock's state: the `sync` map of a clock row (spec §3.3).

    `synchronized`, `offset` and `error` are None when unknown, which wl-preproc reads as not
    synchronized. `offset` is the host clock's offset from its source's clock in seconds,
    positive when the host is fast; only wl-clock and chrony give one. `error` is a
    bound on the host clock's
    error in seconds, as its source gives one, at `read_at`. `read_at` is the anchored instant the
    state was read: for a pair that takes a held reading, that reading's own instant. `judged` is
    wl-clock's judgment, None only where wl-clock is not installed (or nothing was asked).
    """

    source: str
    synchronized: bool | None
    offset: float | None
    error: float | None
    read_at: float
    judged: Judged | None = None

    def as_row(self, whole: bool = False) -> dict:
        """The `sync` map, its keys in the spec's order. **wl-clock's keys are left out where it is
        not installed**, never null, so a reader tells a clock not judged from one judged unknown.
        `whole` adds the report itself (`Judged.as_row`)."""
        return {"source": self.source, "synchronized": self.synchronized,
                "offset": self.offset, "error": self.error, "read_at": self.read_at,
                **({} if self.judged is None else self.judged.as_row(whole))}


def unread(read_at: float) -> Reading:
    """Nothing read: source `"none"`, everything unknown."""
    return Reading("none", None, None, None, read_at)


def suppressed() -> bool:
    """Whether `WLX_HOST_CLOCK=unread` (`ENV`) is set, so the entry points read nothing: what the
    warning says when it is (`warnlist.of_host_clock`; the whole-build review's M5)."""
    return os.environ.get(ENV) == "unread"


# --- wl-clock ----------------------------------------------------------------------------------

def installed() -> str | None:
    """The path of `wl-clock` on this process's `PATH`, or None where it is not installed."""
    try:
        return shutil.which(WL_CLOCK)
    except Exception:                         # a PATH that cannot be searched holds none
        return None


def _first_bytes(program: str, timeout: float, limit: int) -> bytes:
    """**What `program` writes to its output, up to `limit` bytes**, read as it comes and never more:
    all of it, where it ends sooner. Raises `subprocess.TimeoutExpired` where neither has happened
    within `timeout` seconds, and what starting it raises. Its error output goes nowhere.

    **Nothing it started is left**: it runs in a session of its own, and that whole group is killed
    before this returns or raises, the program itself ended or not. (Not a child that left the group
    for a session of its own.) The program is waited for only after, so while its group is killed its
    number is still its own."""
    until = time.monotonic() + timeout
    child = subprocess.Popen([program], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    with child.stdout as output:
        try:
            ready = select.poll()
            ready.register(output, select.POLLIN)
            said = b""
            while len(said) < limit:
                left = until - time.monotonic()
                if left <= 0 or not ready.poll(left * 1000):
                    raise subprocess.TimeoutExpired([program], timeout)
                more = os.read(output.fileno(), limit - len(said))
                if not more:
                    break
                said += more
            return said
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass                          # nothing left in it to kill (macOS refuses the ended)
            child.kill()
            child.wait()


def wl_clock(read_at: float, program: str = WL_CLOCK, timeout: float | None = None,
             run=_first_bytes) -> Reading:
    """wl-time's own report of this computer's clock (XC-930), never raising.

    **Source:** wl-time's `docs/wl-clock.md`, "Schema 1, fixed on 2026-12-23", read at its commit
    `945477f` on 2026-12-23:
    - "The report is complete with every exit code" (0 `ok`, 1 `degraded`, 2 `down`, 3 `unknown`), so
      the output is read and the code never is.
    - "Every offset is positive when this computer's clock is ahead", which is this module's sign
      (`Reading.offset`, positive when the host is fast): nanoseconds become seconds, and the sign
      stays.
    - `bound_ns` is "the offset's size, plus root dispersion, plus half the root delay": `chrony`'s
      own `error`, so the offset is not added again. Null when chrony has no reference.
    - A `verdict` or a `state` outside the closed lists is not known, and a `synchronized` beside
      such a state is not either. A field this reader does not know stays in `Judged.report` and is
      otherwise ignored.

    **No complete report** is a missing or late answer, one over `WL_CLOCK_REPORT_LIMIT` or that is not
    JSON, another schema, and one without a verdict or a clock: everything unknown, the verdict
    `unknown` with the reason `NO_ANSWER`. `run` is `_first_bytes`, which reads no more than one byte
    past that limit and leaves nothing running, unless a test injects one; `timeout` is `WL_CLOCK_TIMEOUT_S` as it reads at the call unless one is given.
    """
    if timeout is None:
        timeout = WL_CLOCK_TIMEOUT_S
    try:
        return _from_report(run(program, timeout, WL_CLOCK_REPORT_LIMIT + 1), read_at)
    except Exception:                         # a reader fault is an unknown reading, never a raise
        return Reading("wl-clock", None, None, None, read_at, Judged("unknown", NO_ANSWER))


def _from_report(output: bytes, read_at: float) -> Reading:
    """The reading in one report; raises `ValueError` or a lookup's error where it is not a complete
    one."""
    if len(output) > WL_CLOCK_REPORT_LIMIT:
        raise ValueError("the report is larger than WL_CLOCK_REPORT_LIMIT")
    report = json.loads(output.decode("utf-8"))
    json.dumps(report, allow_nan=False)       # a NaN or an infinity is no JSON a row may hold
    if type(report["schema"]) is not int or report["schema"] != WL_CLOCK_SCHEMA:
        raise ValueError("not a schema this reader knows")
    verdict, clock = report["verdict"], report["clock"]
    if not isinstance(verdict, str) or not isinstance(clock, dict):
        raise ValueError("no verdict, or no clock")
    state = clock.get("state")
    state = state if state in STATES else None
    synchronized = clock.get("synchronized")
    if state is None or not isinstance(synchronized, bool):
        synchronized = None
    offset_ns, bound_ns = _nanoseconds(clock.get("offset_ns")), _nanoseconds(clock.get("bound_ns"))
    if bound_ns is not None and bound_ns < 0:
        bound_ns = None
    return Reading(
        "wl-clock", synchronized,
        None if offset_ns is None else offset_ns / 1e9,
        None if bound_ns is None else bound_ns / 1e9,
        read_at,
        Judged(verdict if verdict in VERDICTS else "unknown",
               _plain(report.get("reason"), REASON_LIMIT), state, offset_ns, bound_ns,
               _plain(report.get("wl_clock"), VERSION_LIMIT), report))


def _nanoseconds(value) -> int | float | None:
    """A figure of the report, or None for anything but a number (a true is none)."""
    return value if type(value) in (int, float) else None


def _plain(text, limit: int) -> str | None:
    """`text` on one line, its markup spelled out (`health.plain_text`), cut to `limit` characters;
    None for anything but text."""
    from wl_xcon.health import plain_text     # `health` imports `cli`, which imports this module

    if not isinstance(text, str):
        return None
    said = "".join(c if c.isprintable() else " " for c in plain_text(text))
    said = " ".join(said.split())
    return said if len(said) <= limit else said[:limit - 1] + "…"


# --- chrony ------------------------------------------------------------------------------------

#: `Leap status`'s values as chronyc 4.6 documents them, each to `synchronized`.
_LEAP = {"Normal": True, "Insert second": True, "Delete second": True,
         "Not synchronised": False}


def chrony(read_at: float, timeout: float | None = None, run=subprocess.run) -> Reading:
    """chrony's own report of the host clock, from `chronyc -n tracking`, never raising.

    **Source:** chronyc 4.6's documentation, `chronyc.html`, "Last updated 2024-08-29", read at
    chrony-project.org/doc/4.6 on 2026-11-29. The report is parsed by label, with `LC_ALL=C`:
    - `Leap status`: "This is the leap status, which can be Normal, Insert second, Delete second
      or Not synchronised." The first three read as synchronized and the last as not; any other
      value as unknown. A report without the label is not chrony's report, and reads wholly
      unknown.
    - `System time`: "This is the current offset between the NTP clock and system clock." Its
      words "slow of NTP time" give a negative `offset` and "fast of NTP time" a positive one.
      A clock stepped 0.2 s ahead read "fast" with a positive `Last offset` on wh-dws0
      (`docs/measurements/wh-dws0/2026-12-03-chrony-sign.md`); "slow" as negative is its mirror,
      read once there (0.000008 s slow, from t+10 s), not from a clock set behind.
    - `error` is chrony's documented bound, "An absolute bound on the computer's clock accuracy
      (assuming the stratum-1 computer is correct) is given by: clock_error <=
      |system_time_offset| + root_dispersion + (0.5 * root_delay)", from `System time`,
      `Root dispersion` and `Root delay`. Unknown when any of the three is.
    - The units are seconds: chronyc printed each field read here in seconds on wh-dws0
      (`docs/measurements/wh-dws0/2026-12-03-lab-time.md`). A field in any other unit is not read.
    - `-n` "disables resolving of IP addresses to hostnames, e.g. to avoid slow DNS lookups", so
      the read never waits on a name lookup for its `Reference ID`.
    - An unprivileged user may run `chronyc tracking`: uid 1000 did on wh-dws0, exit status 0
      (`docs/measurements/wh-dws0/2026-12-03-lab-time.md`). The documentation lists `tracking`
      among the monitoring commands chronyd answers from localhost; a configuration that refuses
      it gives a non-zero exit, read as unknown.

    A missing binary, a timeout, a non-zero exit, undecodable or empty output and garbage are each
    an unknown reading with source `"chrony"`. `run` is `subprocess.run` unless a test injects one.
    `timeout` is `CHRONY_TIMEOUT_S` as it reads at the call unless one is given.
    """
    if timeout is None:
        timeout = CHRONY_TIMEOUT_S
    try:
        done = run(["chronyc", "-n", "tracking"], capture_output=True, text=True,
                   timeout=timeout, env={**os.environ, "LC_ALL": "C"},
                   stdin=subprocess.DEVNULL, check=False)
        if done.returncode != 0:
            return Reading("chrony", None, None, None, read_at)
        return _from_tracking(done.stdout, read_at)
    except Exception:                         # a reader fault is an unknown reading, never a raise
        return Reading("chrony", None, None, None, read_at)


def _from_tracking(text: str, read_at: float) -> Reading:
    fields = {}
    for line in text.splitlines():
        label, colon, value = line.partition(":")
        if colon:
            fields[label.strip()] = value.strip()
    if "Leap status" not in fields:
        return Reading("chrony", None, None, None, read_at)
    synchronized = _LEAP.get(fields["Leap status"])
    offset = _system_time(fields.get("System time"))
    delay = _seconds(fields.get("Root delay"))
    dispersion = _seconds(fields.get("Root dispersion"))
    error = (None if offset is None or delay is None or dispersion is None
             else abs(offset) + dispersion + 0.5 * delay)
    return Reading("chrony", synchronized, offset, error, read_at)


def _number(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _system_time(value: str | None) -> float | None:
    """`System time`'s "<s> seconds slow of NTP time" or "... fast ...", as a signed offset."""
    words = (value or "").split()
    if len(words) != 6 or words[1] != "seconds" or words[3:] != ["of", "NTP", "time"]:
        return None
    size = _number(words[0])
    if size is None or size < 0 or words[2] not in ("slow", "fast"):
        return None
    return -size if words[2] == "slow" else size


def _seconds(value: str | None) -> float | None:
    """A non-negative "<s> seconds" field."""
    words = (value or "").split()
    if len(words) != 2 or words[1] != "seconds":
        return None
    size = _number(words[0])
    return None if size is None or size < 0 else size


# --- the kernel --------------------------------------------------------------------------------

#: From Linux's `<linux/timex.h>` (include/uapi/linux/timex.h, read at the kernel's master on
#: 2026-11-29): `TIME_ERROR 5 /* clock not synchronized */`, `STA_UNSYNC 0x0040 /* clock
#: unsynchronized (rw) */`, `STA_NANO 0x2000 /* resolution (0 = us, 1 = ns) (ro) */`.
TIME_ERROR = 5
STA_UNSYNC = 0x0040
STA_NANO = 0x2000


class _Timex(ctypes.Structure):
    """`struct timex`'s leading fields, as adjtimex(2) and `<linux/timex.h>` lay them out:
    `unsigned int modes`, then `long offset, freq, maxerror, esterror`, then `int status`.
    Only these are read; the call is given a zeroed buffer larger than the whole struct."""

    _fields_ = [("modes", ctypes.c_uint), ("offset", ctypes.c_long), ("freq", ctypes.c_long),
                ("maxerror", ctypes.c_long), ("esterror", ctypes.c_long),
                ("status", ctypes.c_int)]


#: Larger than the whole `struct timex` (its twenty fields and eleven reserved ints, at most
#: twenty-six 8-byte words on a 64-bit Linux), so the kernel never writes past the buffer.
_BUFFER_BYTES = 512


def _adjtimex() -> tuple[int, int, int, int, int]:
    """One read-only `adjtimex(2)` call (`modes` = 0): its state, `status`, `offset`,
    `maxerror` and `esterror`. Raises off Linux or when libc cannot be loaded."""
    if not sys.platform.startswith("linux"):
        raise OSError("adjtimex(2) is Linux's")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.adjtimex.argtypes = [ctypes.c_void_p]
    libc.adjtimex.restype = ctypes.c_int
    buffer = (ctypes.c_char * _BUFFER_BYTES)()            # zeroed, so `modes` is 0
    state = libc.adjtimex(ctypes.byref(buffer))
    timex = _Timex.from_buffer(buffer)
    return state, timex.status, timex.offset, timex.maxerror, timex.esterror


def kernel(read_at: float, call=_adjtimex) -> Reading:
    """The kernel's own state of the clock, from one read-only `adjtimex(2)` call, never raising.

    **Source:** Linux man-pages 6.19, adjtimex(2), dated 2026-02-08, read at man7.org on
    2026-11-29:
    - "Ordinary users are restricted to a value of either 0 or ADJ_OFFSET_SS_READ for modes."
      This reader passes 0.
    - The call returns the clock state; `TIME_ERROR` is "The system clock is not synchronized to
      a reliable server", and `STA_UNSYNC` is "Clock unsynchronized". Either reads as not
      synchronized, **and so does a `maxerror` at or past `KERNEL_SYNC_BOUND_S`** (the
      whole-build review's I1): the kernel sets `STA_UNSYNC` itself only once `maxerror` passes
      16 s (`KERNEL_MAXERROR_GROWTH`), which a chronyd that stopped would take about nine hours
      to reach. Any other state reads as synchronized.
    - **`error` is `maxerror`**, "Maximum error (microseconds)", converted to seconds: the bound
      the field promises, which grows once no daemon refreshes it. Never `esterror`, "Estimated
      error", an estimate; on wh-dws0 it read 0.82 to 0.85 ms while chrony's bound read 4.9 to
      5.9 ms (`agree.csv`).
    - **`offset` is never read**: the reading's is None (I2, XC-610). Under chronyd
      (wh-dws0, `docs/measurements/wh-dws0/2026-12-03-lab-time.md`) the kernel's `offset` read
      0 on every row, with its PLL off, while chrony read the host 167 to 225 µs fast; under a
      kernel PLL it is the phase still being slewed (UNVERIFIED). Neither is the host's offset.
    - Under chronyd on wh-dws0, this reading's `synchronized` (then without the `maxerror` rule)
      agreed with chrony's on all 61 rows of ten minutes, the host synchronized throughout (state
      `TIME_OK`, `STA_UNSYNC` clear). The step to not synchronized was not seen, and `maxerror`
      was not recorded (XC-609).
    - **chrony on Linux leaves `STA_UNSYNC` set unless `rtcsync` is configured** (chrony's
      `sys_timex.c`, "On Linux clear the UNSYNC flag only if rtcsync is enabled", read at
      `372462ca` on 2026-12-03), so on such a host this reading is not synchronized even while
      chrony is; wh-dws0 read it clear.

    Off Linux, or when the call fails (it returns -1, or raises), the reading is `unread`'s.
    `call` is the system call unless a test injects one.
    """
    try:
        state, status, _offset, maxerror, _esterror = call()
        if state < 0:
            return unread(read_at)
        error = maxerror * 1e-6
        synchronized = not (state == TIME_ERROR or status & STA_UNSYNC
                            or error >= KERNEL_SYNC_BOUND_S)
        return Reading("kernel", synchronized, None, error, read_at)
    except Exception:                         # a reader fault is an unknown reading, never a raise
        return unread(read_at)


# --- the entry points --------------------------------------------------------------------------

def _known(reading: Reading) -> bool:
    """Whether a reader said anything: a state, an offset or an error."""
    return not (reading.synchronized is None and reading.offset is None
                and reading.error is None)


def _hold(reading: Reading, asked_at: float) -> None:
    """Hold `reading`, wl-clock's or chrony's, asked at `asked_at` on the steady clock, for the
    pairs: chrony's only with a state and a bound, and wl-clock's with a state, since its verdict
    says what a bound it does not know means. Any other drops the one held, so a program that stops
    answering is not taken for one that still does."""
    global _held
    known = reading.synchronized is not None and (
        reading.error is not None or reading.source == "wl-clock")
    _held = (reading if known else None, asked_at, reading.judged is not None)


def _ask(read_at: float) -> Reading:
    """**The readers in their order**: wl-clock where it is installed, then chrony, the kernel and
    none, each only where the one before said nothing; the reading of the first two is held
    (`_hold`). What wl-clock judged stays with whichever reading is given: a report whose clock is
    wholly unknown keeps its own verdict and reason. **`read_at` moves on by the time wl-clock took**
    for the readers after it, so it is when theirs was taken."""
    if suppressed():
        return unread(read_at)
    asked_at, judged = _monotonic(), None
    program = installed()
    if program is not None:
        reading = wl_clock(read_at, program)
        if _known(reading):
            _hold(reading, asked_at)
            return reading
        judged, began, asked_at = reading.judged, asked_at, _monotonic()
        read_at += asked_at - began
    reading = _with(chrony(read_at), judged)
    _hold(reading, asked_at)
    if _known(reading):
        return reading
    reading = kernel(read_at)
    return _with(reading if _known(reading) else unread(read_at), judged)


def _with(reading: Reading, judged: Judged | None) -> Reading:
    return reading if judged is None else replace(reading, judged=judged)


def _for_pair(read_at: float) -> Reading:
    """**A pair's reading, never running a subprocess and never waiting on one** (the whole-build
    review's I1): the held reading, wl-clock's or chrony's, while it is at most
    `HELD_CHRONY_MAX_AGE_S` old, its `read_at` its own instant (the pair's less its age on the
    steady clock) and its judgment its own; otherwise the kernel, then none, **judged unknown where
    wl-clock is installed** (`NOT_ASKED`), never by the last verdict. **Its `offset` is None always**
    (I2, XC-610): a held offset is not the host's at the pair, and the kernel's is no offset at
    all."""
    if suppressed():
        return unread(read_at)
    held, judged = _held, None
    if held is not None:
        reading, asked_at, judges = held
        age = _monotonic() - asked_at
        if reading is not None and 0.0 <= age <= HELD_CHRONY_MAX_AGE_S:
            return replace(reading, offset=None, read_at=read_at - age)
        judged = Judged("unknown", NOT_ASKED) if judges else None
    reading = kernel(read_at)
    if not _known(reading):
        return _with(unread(read_at), judged)
    return _with(replace(reading, offset=None), judged)


def for_row(kind: str, read_at: float) -> Reading:
    """The reading for a clock row of `kind` (spec §3.3): wl-clock where it is installed, chrony,
    then the kernel, then none for an `"open"` or a `"close"`, asked now and never a held one; for a
    `"pair"`, which runs neither program, the held reading while it is fresh, then the kernel,
    then none (`_for_pair`).

    A reader wholly unknown (no state, nothing parsed) gives way to the next. An unknown `kind` is
    the caller's bug, not a reader's fault, and raises `ValueError`.
    """
    if kind not in _KINDS:
        raise ValueError(f"no clock row kind {kind!r}: one of {_KINDS}")
    if kind == "pair":
        return _for_pair(read_at)
    return _ask(read_at)


def for_warning(read_at: float) -> Reading:
    """The reading the open's host-clock warning is made from (spec §4): wl-clock, chrony, then the
    kernel, then none, as for an open. The reading is held for the pairs (`_hold`)."""
    return _ask(read_at)


# --- the clock log -----------------------------------------------------------------------------

#: One writer at a time, so two threads' rows (`wlx run`'s waiter and its main thread) are never
#: interleaved within a line.
_LOCK = threading.Lock()


def _moment(wall_now: Callable[[], float], host_time: Callable[[], float]) -> tuple:
    """`(a1, host, a2)`: the anchored clock, the host's and the anchored clock again."""
    a1 = wall_now()
    host = host_time()
    return a1, host, wall_now()


def _line(kind: str, process: int, moment: tuple, sync: Reading, opened: float | None) -> str:
    """One row of `clock.jsonl`, its newline included; the whole report on all but a pair's."""
    a1, host, a2 = moment
    row = {"kind": kind, "process": process, "at": (a1 + a2) / 2, "host": host, "spread": a2 - a1,
           "sync": sync.as_row(whole=kind != "pair")}
    if opened is not None:
        row["opened"] = opened
    return json.dumps(row) + "\n"


class Opening:
    """**A process's `open` row, its reading taken off the command path** (XC-930; the PI, 2026-11-25:
    a Stop or a manual reward is never noticeably delayed by background checking).

    Made as the process opens: `at`, `host` and `opened` are read then, and the row is appended at
    once, **whole and readable, its clock's state what can be read without waiting** -- the kernel's,
    judged `NOT_YET` where wl-clock is installed, its report null. The reading an open asks for
    (`for_row("open", ...)`) is taken on a thread of its own, which writes nothing. `settle`, at the
    session's boundaries, **puts the same row with that reading in the first one's place**: never a
    second row, never another order. So a process killed, or closed, before the reading came keeps
    the first row, and so does one whose thread cannot start: lab time never refuses a session.
    An `OSError` from the first write is the caller's, as `write_row`'s is, and nothing is then
    asked."""

    def __init__(self, directory: Path, process: int, *, wall_now: Callable[[], float],
                 host_time: Callable[[], float], opened: float) -> None:
        self.path = Path(directory) / CLOCK
        self._about = (process, _moment(wall_now, host_time), opened)
        a1, _, a2 = self._about[1]
        self.at = (a1 + a2) / 2
        self._reading: Reading | None = None
        self._read = threading.Event()
        self._first = _line("open", process, self._about[1], _unwaited(a2), opened)
        with _LOCK:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            codelog.append_lines(self.path, self._first)
        asked_at = _monotonic()

        def read() -> None:
            try:
                self._reading = for_row("open", a2 + (_monotonic() - asked_at))
            finally:
                self._read.set()

        try:
            threading.Thread(target=read, name="wlx open's host clock", daemon=True).start()
        except Exception:                     # no thread to be had: the first row stands
            self._read.set()

    def settle(self) -> bool:
        """Put the row with its reading in the first one's place, once the reading is there: True
        when nothing is left to do, False while it is awaited, **never waiting for it**. The file is
        replaced whole (`_replace`), so a crash leaves one row or the other. Raises the
        disk's `OSError`, the first row then left as it is."""
        if not self._read.is_set():
            return False
        with _LOCK:
            if self._reading is not None and self._first is not None:
                process, moment, opened = self._about
                first, self._first = self._first.encode("utf-8"), None
                held = self.path.read_bytes()
                start = held.rfind(first)
                if start >= 0:
                    settled = _line("open", process, moment, self._reading, opened).encode("utf-8")
                    _replace(self.path, held[:start] + settled + held[start + len(first):])
        return True


def _replace(path: Path, held: bytes) -> None:
    """`path` written whole with `held`, through a temporary file renamed over it: `record._replace`,
    in bytes, since a torn line may not be UTF-8, and under its temporary's name, which
    `handoff.LEFTOVER` knows."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(temporary, "wb") as out:
            out.write(held)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _unwaited(read_at: float) -> Reading:
    """What can be said of the clock with no program run: the kernel's state, its offset None, or
    none's; judged `NOT_YET` where wl-clock is installed."""
    if suppressed():
        return unread(read_at)
    judged = Judged("unknown", NOT_YET) if installed() is not None else None
    reading = kernel(read_at)
    return _with(reading if _known(reading) else unread(read_at), judged)


def write_row(directory: Path, kind: str, process: int, *, wall_now: Callable[[], float],
              host_time: Callable[[], float], opening: Opening | None = None) -> float:
    """Append one row of `kind`, a `"pair"` or a `"close"` (an `"open"` is `Opening`'s), for process
    `process` to `directory / CLOCK`, and return its `at` (spec §3.3).

    **`at` and `host` are read as one moment**: `a1 = wall_now(); host = host_time(); a2 =
    wall_now()`, then `at = (a1 + a2) / 2` and `spread = a2 - a1`, in seconds. `spread` is
    recorded so wl-preproc can weight each row, and no precision is claimed for one. The host
    clock's state is read after, `for_row(kind, read_at=a2)`: wl-clock where it is
    installed, then chrony, `LONGEST_WAIT_S` at most, for a `"close"`, whose row carries wl-clock's
    whole report too; for a `"pair"`, the held reading while fresh, else the kernel, never
    a subprocess.

    `wall_now` is the session's anchored clock (`Session.wall_now`), `host_time` the host's own
    (`Session.host_time`, `time.time`). An `"open"` row alone has `opened`, that process's
    `session opened` or `session resumed` note's `now`, the join wl-preproc asked for (its W2).
    **`opening`, the process's open still awaited, is settled just before a close's row is written**,
    after that row's own reading, which gives the open's the same time to come and waits no longer
    for it. A write that fails raises `OSError` to the caller, which says so and goes
    on (`Session._write_clock_row`).
    """
    moment = _moment(wall_now, host_time)
    line = _line(kind, process, moment, for_row(kind, read_at=moment[2]), None)
    if opening is not None:
        try:
            opening.settle()
        except OSError:                       # the open's first row stands, and this one is tried
            pass
    directory = Path(directory)
    with _LOCK:
        directory.mkdir(parents=True, exist_ok=True)
        codelog.append_lines(directory / CLOCK, line)
    return (moment[0] + moment[2]) / 2


#: The bytes `next_process` reads at a time from a file's end: an engineering default, not a
#: measurement. A row is far shorter, so one block normally holds the last line that parses.
_TAIL_BLOCK = 65536


def next_process(directory: Path) -> tuple[int, list[str]]:
    """A resumed process's number, and one sentence for each line skipped (spec §3.2).

    The number is "1 + the largest `process` in any readable row of `clock.jsonl` or
    `words.jsonl`, or 0 when neither has one": the largest, not a count, so a torn line never
    gives two processes one number. **Each file is read from its end** (the whole-build review's
    M6), in blocks of `_TAIL_BLOCK`, until a line parses as a row: rows are appended in process
    order, so a file's last readable row holds its largest, and a resume on `wlx taskd`'s thread
    reads a line or two, not an 8 h session's whole word log. **It never raises**, because lab
    time never refuses a resume: a line read that does not parse as a row with a whole,
    non-negative `process` is skipped, and named by its file and its line counted from the end;
    a file that cannot be read counts as empty, and is said; a file that is not there is simply
    empty. A torn line is said by the resume that follows it, the one that reads it last.
    `welfare_notes.jsonl` is not read here: `stranded.find` is its one reader.
    """
    largest, said = -1, []
    for name in (CLOCK, codelog.WORDS):
        try:
            process = _last_process(Path(directory) / name, name, said)
        except FileNotFoundError:
            continue
        except Exception as failed:               # an unreadable file is an empty one, said
            said.append(f"{name} could not be read ({type(failed).__name__}: {failed}), so "
                        f"it was counted as empty in numbering this process")
            continue
        if process is not None:
            largest = max(largest, process)
    return largest + 1, said


def _last_process(path: Path, name: str, said: list[str]) -> int | None:
    """The `process` of `path`'s last line that is a row, read from the file's end; each line
    after it is said in `said`, counted from the end (blank lines are counted and not said)."""
    with open(path, "rb") as file:
        position = file.seek(0, os.SEEK_END)
        if position:
            file.seek(position - 1)
            if file.read(1) == b"\n":
                position -= 1                     # the last newline ends a line, not one more
        fragment, from_end = b"", 0
        while position > 0:
            step = min(_TAIL_BLOCK, position)
            position -= step
            file.seek(position)
            lines = (file.read(step) + fragment).split(b"\n")
            # The block's first piece may be the end of a line that starts in an earlier block.
            fragment = lines.pop(0) if position > 0 else b""
            for line in reversed(lines):
                from_end += 1
                if not line.strip():
                    continue
                process = _process_of(line)
                if process is not None:
                    return process
                said.append(f"line {from_end} from the end of {name} could not be read as a "
                            f"row, so it was skipped in numbering this process")
    return None


def _process_of(line: bytes) -> int | None:
    """A row's `process`, or None when the line is not a row that has one."""
    try:
        row = json.loads(line)
    except Exception:                             # a torn or undecodable line, never a raise
        return None
    process = row.get("process") if isinstance(row, dict) else None
    if type(process) is not int or process < 0:
        return None
    return process
