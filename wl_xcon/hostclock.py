"""The host clock's synchronization state, read three ways and never raising (lab-time spec
§3.4).

The clock rows of `xcon/clock.jsonl` (spec §3.3) and the open's host-clock warning (spec §4) each
carry a `Reading` of this computer's clock: who said so (`source`), whether it is synchronized,
its offset and an error bound, and the anchored instant it was read. The rows are written here
too (`write_row`, into `CLOCK`), and a resume's process number is read from them and from the
word log (`next_process`); `taskd.Session` decides when (its `open`, `resume`, `_lab_time` and
`end`).

**Three readers, none of which ever raises.** A fault of any kind is an unknown reading
(`synchronized` None) with its source named, because lab time never refuses an animal's session:
- `chrony` runs `chronyc -n tracking`, bounded by `CHRONY_TIMEOUT_S`;
- `kernel` makes one read-only `adjtimex(2)` call, on Linux only;
- `unread` reads nothing: source `"none"`, everything unknown.

**Two entry points name the order**, so that no Stop or reward ever waits on a subprocess
(the plan's Global Constraints): `for_row("pair", ...)` never runs chrony, and only the open, the
close and the warning do, outside any run. Callers use them as `hostclock.for_row(...)` and
`hostclock.for_warning(...)`, never imported by name, so the suite's fixture can replace them.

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

**UNVERIFIED:** the sign of "slow" and "fast" in `System time` (read here as the plain words say).
Settling it needs a deliberately offset clock, which needs root.
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from wl_xcon import codelog

#: **How long `chronyc tracking` may take** before its reading is unknown, in seconds. An
#: engineering default, not a measurement. It bounds the open's and the close's wait on chronyc.
CHRONY_TIMEOUT_S = 1.0

#: The environment variable whose value `"unread"` makes both entry points return `unread`.
ENV = "WLX_HOST_CLOCK"

#: Every source a rig's reading can name. `"test"` is the suite fixture's alone.
SOURCES = ("chrony", "kernel", "none")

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


@dataclass(frozen=True, slots=True)
class Reading:
    """One reading of the host clock's state: the `sync` map of a clock row (spec §3.3).

    `synchronized`, `offset` and `error` are None when unknown, which wl-preproc reads as not
    synchronized. `offset` is the host clock's offset from its source's clock in seconds,
    positive when the host is fast. `error` is a bound on the host clock's error in seconds, as
    its source gives one. `read_at` is the anchored instant the state was read.
    """

    source: str
    synchronized: bool | None
    offset: float | None
    error: float | None
    read_at: float

    def as_row(self) -> dict:
        """The `sync` map, its keys in the spec's order."""
        return {"source": self.source, "synchronized": self.synchronized,
                "offset": self.offset, "error": self.error, "read_at": self.read_at}


def unread(read_at: float) -> Reading:
    """Nothing read: source `"none"`, everything unknown."""
    return Reading("none", None, None, None, read_at)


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
      **UNVERIFIED:** no deliberately offset host has tested that reading of "slow".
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


def _adjtimex() -> tuple[int, int, int, int]:
    """One read-only `adjtimex(2)` call (`modes` = 0): its state, `status`, `offset` and
    `esterror`. Raises off Linux or when libc cannot be loaded."""
    if not sys.platform.startswith("linux"):
        raise OSError("adjtimex(2) is Linux's")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.adjtimex.argtypes = [ctypes.c_void_p]
    libc.adjtimex.restype = ctypes.c_int
    buffer = (ctypes.c_char * _BUFFER_BYTES)()            # zeroed, so `modes` is 0
    state = libc.adjtimex(ctypes.byref(buffer))
    timex = _Timex.from_buffer(buffer)
    return state, timex.status, timex.offset, timex.esterror


def kernel(read_at: float, call=_adjtimex) -> Reading:
    """The kernel's own state of the clock, from one read-only `adjtimex(2)` call, never raising.

    **Source:** Linux man-pages 6.19, adjtimex(2), dated 2026-02-08, read at man7.org on
    2026-11-29:
    - "Ordinary users are restricted to a value of either 0 or ADJ_OFFSET_SS_READ for modes."
      This reader passes 0.
    - The call returns the clock state; `TIME_ERROR` is "The system clock is not synchronized to
      a reliable server", and `STA_UNSYNC` is "Clock unsynchronized". Either reads as not
      synchronized; any other state as synchronized.
    - `offset` is "Time offset; nanoseconds, if STA_NANO status flag is set, otherwise
      microseconds", converted to seconds here. `esterror` is "Estimated error (microseconds)", converted to
      seconds as `error`.
    - Under chronyd (wh-dws0, `docs/measurements/wh-dws0/2026-12-03-lab-time.md`): this reading's
      `synchronized` agreed with chrony's on all 61 rows of ten minutes, the host synchronized
      throughout (state `TIME_OK`, `STA_UNSYNC` clear), and `esterror` moved, so chronyd keeps it
      current. The step to not synchronized was not seen. The kernel's `offset` read 0 on every
      row, with the kernel's PLL off (`status` 0, so `STA_PLL` clear): under chrony `offset`
      carries nothing, its sign is moot, and a 0.0 here is not a measured zero.

    Off Linux, or when the call fails (it returns -1, or raises), the reading is `unread`'s.
    `call` is the system call unless a test injects one.
    """
    try:
        state, status, offset, esterror = call()
        if state < 0:
            return unread(read_at)
        synchronized = not (state == TIME_ERROR or status & STA_UNSYNC)
        scale = 1e-9 if status & STA_NANO else 1e-6
        return Reading("kernel", synchronized, offset * scale, esterror * 1e-6, read_at)
    except Exception:                         # a reader fault is an unknown reading, never a raise
        return unread(read_at)


# --- the entry points --------------------------------------------------------------------------

def _known(reading: Reading) -> bool:
    """Whether a reader said anything: a state, an offset or an error."""
    return not (reading.synchronized is None and reading.offset is None
                and reading.error is None)


def _first(read_at: float, readers) -> Reading:
    if os.environ.get(ENV) == "unread":
        return unread(read_at)
    for reader in readers:
        reading = reader(read_at)
        if _known(reading):
            return reading
    return unread(read_at)


def for_row(kind: str, read_at: float) -> Reading:
    """The reading for a clock row of `kind` (spec §3.3): chrony, then the kernel, then none for
    an `"open"` or a `"close"`; the kernel, then none, for a `"pair"`, which never runs chrony.

    A reader wholly unknown (no state, nothing parsed) gives way to the next. An unknown `kind` is
    the caller's bug, not a reader's fault, and raises `ValueError`.
    """
    if kind not in _KINDS:
        raise ValueError(f"no clock row kind {kind!r}: one of {_KINDS}")
    if kind == "pair":
        return _first(read_at, (kernel,))
    return _first(read_at, (chrony, kernel))


def for_warning(read_at: float) -> Reading:
    """The reading the open's host-clock warning is made from (spec §4): chrony, then the kernel,
    then none, as for an open."""
    return _first(read_at, (chrony, kernel))


# --- the clock log -----------------------------------------------------------------------------

#: One writer at a time, so two threads' rows (`wlx run`'s waiter and its main thread) are never
#: interleaved within a line.
_LOCK = threading.Lock()


def write_row(directory: Path, kind: str, process: int, *, wall_now: Callable[[], float],
              host_time: Callable[[], float], opened: float | None = None) -> float:
    """Append one row of `kind` for process `process` to `directory / CLOCK`, and return its
    `at` (spec §3.3).

    **`at` and `host` are read as one moment**: `a1 = wall_now(); host = host_time(); a2 =
    wall_now()`, then `at = (a1 + a2) / 2` and `spread = a2 - a1`, in seconds. `spread` is
    recorded so wl-preproc can weight each row, and no precision is claimed for one. The host
    clock's state is read after, `for_row(kind, read_at=a2)`: chrony, bounded by
    `CHRONY_TIMEOUT_S`, for an `"open"` or a `"close"`; the kernel alone for a `"pair"`.

    `wall_now` is the session's anchored clock (`Session.wall_now`), `host_time` the host's own
    (`Session.host_time`, `time.time`). An `"open"` row is given `opened`, that process's
    `session opened` or `session resumed` note's `now`, the join wl-preproc asked for (its W2),
    and no other row is. A write that fails raises `OSError` to the caller, which says so and goes
    on (`Session._write_clock_row`).
    """
    a1 = wall_now()
    host = host_time()
    a2 = wall_now()
    sync = for_row(kind, read_at=a2)
    at = (a1 + a2) / 2
    row = {"kind": kind, "process": process, "at": at, "host": host, "spread": a2 - a1,
           "sync": sync.as_row()}
    if opened is not None:
        row["opened"] = opened
    directory = Path(directory)
    with _LOCK:
        directory.mkdir(parents=True, exist_ok=True)
        codelog.append_lines(directory / CLOCK, json.dumps(row) + "\n")
    return at


def next_process(directory: Path) -> tuple[int, list[str]]:
    """A resumed process's number, and one sentence for each line skipped (spec §3.2).

    The number is "1 + the largest `process` in any readable row of `clock.jsonl` or
    `words.jsonl`, or 0 when neither has one": the largest, not a count, so a torn line never
    gives two processes one number. **It never raises**, because lab time never refuses a
    resume: a line that does not parse as a row with a whole, non-negative `process` is skipped,
    and named by its file and line number; a file that cannot be read counts as empty, and is
    said; a file that is not there is simply empty. `welfare_notes.jsonl` is not read here:
    `stranded.find` is its one reader.
    """
    largest, said = -1, []
    for name in (CLOCK, codelog.WORDS):
        try:
            text = (Path(directory) / name).read_bytes()
        except FileNotFoundError:
            continue
        except Exception as failed:               # an unreadable file is an empty one, said
            said.append(f"{name} could not be read ({type(failed).__name__}: {failed}), so "
                        f"it was counted as empty in numbering this process")
            continue
        for number, line in enumerate(text.split(b"\n"), start=1):
            if not line.strip():
                continue
            process = _process_of(line)
            if process is None:
                said.append(f"line {number} of {name} could not be read as a row, so it was "
                            f"skipped in numbering this process")
            else:
                largest = max(largest, process)
    return largest + 1, said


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
