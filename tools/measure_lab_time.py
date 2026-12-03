#!/usr/bin/env python3
"""What lab time costs, and what the host clock's readers say, on the host it runs on (lab-time
spec §6; its plan's Task 7).

CLAUDE.md: no timing claim without a measurement. The lab-time build adds work to a session --
`codelog.Timed.emit` in a trial's frames, a clock pair and a flush at its boundaries, a host-clock
reading at the open, the close and each pair -- and states none of its costs until this script has
run and its output is committed under `docs/measurements/<host>/<date>-lab-time/`, with a `.md`
beside it. Its numbers are the only ones anyone may quote for them, and only for the host it ran on.

**What it measures**, each into a file of its own in `--out`:
- `emit.csv`: per word, the time of `Timed.emit` over a `dio.Simulated` and of a bare
  `Simulated.emit`, each one call timed by `time.perf_counter_ns`, and the first minus the second.
  The two calls alternate which goes first, word by word, so neither always runs on a warmer
  cache. The log's capacity is the words asked for, so every word is kept: a kept word's cost,
  the one a trial's frames pay.
- `pairs.csv`: each clock pair's `spread`, read as `hostclock.write_row` reads it (`a1 =
  wall_now(); host = host_time(); a2 = wall_now()`, `spread = a2 - a1`), in seconds.
- `flush.csv`: `Timed.flush` of a trial's words, `run.longest_trial_frames(1/120) + 256` (the
  session's capacity at 120 Hz, a full log), and of 20 words, `FLUSHES` times each, the two sizes
  taken in turn. Each size appends to one file of its own, as a session's flushes do; the folder
  is made first, as a session's is. The files are removed afterwards.
- `readers.csv`: `hostclock.kernel` and `hostclock.chrony`, each called directly `--reads` times,
  each call's duration and its reading. A reader stops early once its calls have taken
  `READS_BUDGET_S` in all: "as many as the timeout allows" (spec §6), so a `chronyc` that times
  out every time cannot hold the run for `--reads` seconds.
- `chronyc.txt`: one raw `chronyc -n tracking` output, run exactly as `hostclock.chrony` runs it
  (its own call, with `LC_ALL=C` and `CHRONY_TIMEOUT_S`), with its exit status and standard error,
  or why there is none; and what `hostclock.chrony` read from it.
- `agree.csv`: every `AGREE_EVERY_S` for `--agree-minutes`, both readers side by side, with what
  each read raw: chronyc's `Leap status`, `System time` and `Last offset` text, and `adjtimex`'s
  state, `status`, `offset`, `maxerror` and `esterror` as the kernel returned them (`maxerror`
  since the whole-build review's I1: the kernel reader's `error` since). Minute zero is one row.
- `summary.txt`: per file, the median, the 99th percentile (linear interpolation) and the
  maximum; the machine (`platform.uname` without its node name, which the folder names, and the
  CPU), the commit, `git status --short`, the Python version, the load average before and after
  each part, and whether chronyd and the kernel's reader were present.

**The clocks.** `wall_now` is a session's own: `taskd.Session.wall_now` bound to a holder with no
injected wall, so it reads a `welfare.SessionClock`, as every session's does. `host_time` is
`time.time`, `Session.host_time`'s default. The collector is left on, as a session has it.

**It runs unprivileged and reads only.** It never asks for root, never sets a clock (`adjtimex`
is called with `modes` 0 through `hostclock`'s own call) and never writes outside `--out`. The
readers are called directly, so `WLX_HOST_CLOCK` (the suite's seam) does not change what they
read; the summary names its value.

**It measures this checkout's code.** It puts this checkout first on `sys.path` and refuses to
run when `wl_xcon` was imported from anywhere else (a venv's editable install of another copy).
On a copy with no `.git` (an rsync'd tree), `--commit` names the commit it was made from; the
summary marks it as given, not read, beside the measured modules' sha256s.

    python tools/measure_lab_time.py --out docs/measurements/<host>/<date>-lab-time
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import math
import os
import platform
import shutil
import subprocess
import sys
import time
import types
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# This checkout's package first, never an installed copy; checked after the import.
sys.path.insert(0, str(ROOT))

from wl_xcon import codelog, dio, hostclock, taskd, welfare  # noqa: E402
from wl_xcon.run import longest_trial_frames  # noqa: E402

WORDS = 100_000
PAIRS = 10_000
READS = 1_000
AGREE_MINUTES = 10.0
#: How often the agreement table reads both readers (spec §6: "every 10 s").
AGREE_EVERY_S = 10.0
#: The flush sizes: a full log at 120 Hz, the session's capacity there, and a short trial's words.
FLUSH_WORDS = (longest_trial_frames(1 / 120) + 256, 20)
#: How many times each flush size is timed.
FLUSHES = 10
#: The most one reader's calls may take in all before it stops short of `--reads`.
READS_BUDGET_S = 120.0
#: The scratch folder the flushes write into, inside `--out`, removed when they are done.
_SCRATCH = ".flush-scratch"


def session_wall_now():
    """A session's anchored clock: `taskd.Session.wall_now` itself, bound to a holder with no
    injected wall and a fresh `welfare.SessionClock`, so each call runs a session's own code."""
    holder = types.SimpleNamespace(wall_clock=None, _anchored=welfare.SessionClock())
    return types.MethodType(taskd.Session.wall_now, holder)


# --- the parts ---------------------------------------------------------------------------------

def measure_emit(words: int, wall_now, ns=time.perf_counter_ns) -> list[tuple]:
    """Per word: `(n, word, first, bare_ns, timed_ns, added_ns)`."""
    bare = dio.Simulated()
    timed = codelog.Timed(dio.Simulated(), clock=wall_now, capacity=words)
    rows = []
    for n in range(words):
        code = n & 0xFFFF
        if n % 2 == 0:
            t0 = ns()
            bare.emit(code)
            t1 = ns()
            timed.emit(code)
            t2 = ns()
            bare_ns, timed_ns, first = t1 - t0, t2 - t1, "bare"
        else:
            t0 = ns()
            timed.emit(code)
            t1 = ns()
            bare.emit(code)
            t2 = ns()
            timed_ns, bare_ns, first = t1 - t0, t2 - t1, "timed"
        rows.append((n, code, first, bare_ns, timed_ns, timed_ns - bare_ns))
    if timed.lost:
        raise RuntimeError(f"{timed.lost} words were lost; every word was to be kept")
    return rows


def measure_pairs(pairs: int, wall_now, host_time=time.time) -> list[tuple]:
    """Per pair: `(i, a1, host, a2, spread_s)`, read as `hostclock.write_row` reads one."""
    rows = []
    for i in range(pairs):
        a1 = wall_now()
        host = host_time()
        a2 = wall_now()
        rows.append((i, a1, host, a2, a2 - a1))
    return rows


def measure_flush(scratch: Path, wall_now, ns=time.perf_counter_ns) -> list[tuple]:
    """Per flush: `(words, k, duration_ns, rows_written, file_bytes_after)`."""
    rows = []
    capacity = FLUSH_WORDS[0]
    for k in range(FLUSHES):
        for words in FLUSH_WORDS:
            directory = scratch / str(words)
            directory.mkdir(parents=True, exist_ok=True)
            log = codelog.Timed(dio.Simulated(), clock=wall_now, capacity=capacity)
            for n in range(words):
                log.emit(n & 0xFFFF)
            t0 = ns()
            written = log.flush(directory, 0)
            t1 = ns()
            rows.append((words, k, t1 - t0, written,
                         (directory / codelog.WORDS).stat().st_size))
    return rows


def measure_readers(reads: int, wall_now, ns=time.perf_counter_ns,
                    budget_s: float = READS_BUDGET_S) -> tuple[list[tuple], dict]:
    """Per call: `(reader, i, duration_ns, source, synchronized, offset, error)`, the two readers
    taken in turn; and for each reader whether it stopped at the budget."""
    readers = {"kernel": hostclock.kernel, "chrony": hostclock.chrony}
    spent = {name: 0 for name in readers}
    stopped = {name: False for name in readers}
    rows = []
    for i in range(reads):
        for name, reader in readers.items():
            if stopped[name]:
                continue
            read_at = wall_now()
            t0 = ns()
            reading = reader(read_at)
            t1 = ns()
            spent[name] += t1 - t0
            rows.append((name, i, t1 - t0, reading.source, _cell(reading.synchronized),
                         _cell(reading.offset), _cell(reading.error)))
            if spent[name] > budget_s * 1e9 and i + 1 < reads:
                stopped[name] = True
        if all(stopped.values()):
            break
    return rows, stopped


def _capturing_run(store: list):
    """`subprocess.run`, keeping what it returned or raised in `store`."""
    def run(args, **kwargs):
        try:
            done = subprocess.run(args, **kwargs)
        except Exception as failed:
            store.append(failed)
            raise
        store.append(done)
        return done
    return run


def _capturing_call(store: list):
    """`hostclock`'s own `adjtimex(2)` call, keeping what it returned or raised in `store`."""
    def call():
        try:
            got = hostclock._adjtimex()
        except Exception as failed:
            store.append(failed)
            raise
        store.append(got)
        return got
    return call


def chronyc_raw(wall_now) -> tuple[str, hostclock.Reading, object]:
    """One `chronyc -n tracking`, run through `hostclock.chrony`: the text of `chronyc.txt`, the
    reading, and what the run returned or raised (None when it was never called)."""
    store: list = []
    reading = hostclock.chrony(wall_now(), run=_capturing_run(store))
    got = store[0] if store else None
    lines = [
        "chronyc -n tracking, run by hostclock.chrony with LC_ALL=C and a timeout of "
        f"{hostclock.CHRONY_TIMEOUT_S} s (hostclock.CHRONY_TIMEOUT_S)",
        f"chronyc on PATH: {shutil.which('chronyc') or 'not found'}",
        f"effective uid: {_euid()}",
        "",
    ]
    if isinstance(got, subprocess.CompletedProcess):
        lines += [f"exit status: {got.returncode}", "--- standard output ---",
                  got.stdout.rstrip("\n"), "--- standard error ---", got.stderr.rstrip("\n"),
                  "--- end ---"]
    elif got is None:
        lines.append("no output: hostclock.chrony did not run chronyc")
    else:
        lines.append(f"no output: chronyc did not complete ({type(got).__name__}: {got})")
    lines += ["", f"hostclock.chrony read it as: {reading!r}"]
    return "\n".join(lines) + "\n", reading, got


def _tracking_fields(text: str) -> dict:
    fields = {}
    for line in text.splitlines():
        label, colon, value = line.partition(":")
        if colon:
            fields[label.strip()] = value.strip()
    return fields


def agree_row(k: int, elapsed_s: float, wall_now) -> tuple:
    """Both readers at one instant, each with what it read raw."""
    read_at = wall_now()
    runs: list = []
    chrony = hostclock.chrony(read_at, run=_capturing_run(runs))
    calls: list = []
    kernel = hostclock.kernel(read_at, call=_capturing_call(calls))
    fields = {}
    if runs and isinstance(runs[0], subprocess.CompletedProcess):
        fields = _tracking_fields(runs[0].stdout)
    raw = calls[0] if calls and isinstance(calls[0], tuple) else (None,) * 5
    state, status, offset, maxerror, esterror = raw
    if chrony.synchronized is None or kernel.synchronized is None:
        agree = "unknown"
    else:
        agree = "yes" if chrony.synchronized == kernel.synchronized else "no"
    return (k, f"{elapsed_s:.3f}", repr(read_at),
            chrony.source, _cell(chrony.synchronized), _cell(chrony.offset),
            _cell(chrony.error), fields.get("Leap status", ""), fields.get("System time", ""),
            fields.get("Last offset", ""),
            kernel.source, _cell(kernel.synchronized), _cell(kernel.offset),
            _cell(kernel.error), _cell(state), _cell(status),
            "" if status is None else f"0x{status:04x}", _cell(offset), _cell(maxerror),
            _cell(esterror), agree)


def measure_agreement(minutes: float, wall_now, sleep=time.sleep,
                      clock=time.perf_counter) -> list[tuple]:
    """One row at minute zero and every `AGREE_EVERY_S` after, to `minutes`."""
    rows = []
    start = clock()
    for k in range(int(minutes * 60 // AGREE_EVERY_S) + 1):
        due = start + k * AGREE_EVERY_S
        wait = due - clock()
        if wait > 0:
            sleep(wait)
        rows.append(agree_row(k, clock() - start, wall_now))
    return rows


# --- the record --------------------------------------------------------------------------------

def _cell(value) -> str:
    """A CSV cell: empty for unknown, `true`/`false`, a number as Python writes it exactly."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return repr(value)


def _write_csv(path: Path, header: tuple, rows) -> None:
    with open(path, "w", newline="", encoding="utf-8") as table:
        writer = csv.writer(table)
        writer.writerow(header)
        writer.writerows(rows)


def spread(values) -> tuple[float, float, float]:
    """The median, the 99th percentile by linear interpolation, and the maximum."""
    ordered = sorted(values)
    if not ordered:
        return (math.nan, math.nan, math.nan)

    def at(fraction: float) -> float:
        rank = fraction * (len(ordered) - 1)
        low = math.floor(rank)
        high = min(low + 1, len(ordered) - 1)
        return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)

    return (at(0.5), at(0.99), ordered[-1])


def _stats_line(name: str, unit: str, values) -> str:
    median, p99, top = spread(list(values))
    return (f"{name}: n {len(values)}, median {median:g} {unit}, p99 {p99:g} {unit}, "
            f"max {top:g} {unit}")


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                              check=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.rstrip("\n")


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _euid() -> str:
    try:
        uid = os.geteuid()
    except AttributeError:
        return "not reported"
    return f"{uid} ({'root' if uid == 0 else 'not root'})"


def _cpu() -> str:
    """The CPU's name, as the host reports it."""
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                if line.lower().startswith(("model name", "hardware")):
                    return line.partition(":")[2].strip()
        except OSError:
            pass
    if sys.platform == "darwin":
        try:
            done = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"],
                                  capture_output=True, text=True, check=True, timeout=10)
            return done.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return platform.processor() or "not reported"


def _chronyd_process() -> str:
    """Whether a `chronyd` process is running: on Linux by each process's `/proc/<pid>/comm`,
    elsewhere by `pgrep -x chronyd`."""
    if sys.platform.startswith("linux") and Path("/proc").is_dir():
        for comm in Path("/proc").glob("[0-9]*/comm"):
            try:
                if comm.read_text(encoding="utf-8").strip() == "chronyd":
                    return "seen"
            except OSError:                       # a process that ended meanwhile
                continue
        return "not seen"
    try:
        done = subprocess.run(["pgrep", "-x", "chronyd"], capture_output=True, text=True,
                              timeout=10, check=False)
    except (OSError, subprocess.SubprocessError) as failed:
        return f"not looked for ({type(failed).__name__})"
    return {0: "seen", 1: "not seen"}.get(done.returncode,
                                          f"not known (pgrep exit {done.returncode})")


def _load() -> str:
    try:
        return ", ".join(f"{value:.2f}" for value in os.getloadavg())
    except OSError:
        return "not reported"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True,
                        help="a new or empty folder the output and the script go in")
    parser.add_argument("--words", type=int, default=WORDS)
    parser.add_argument("--pairs", type=int, default=PAIRS)
    parser.add_argument("--reads", type=int, default=READS)
    parser.add_argument("--agree-minutes", type=float, default=AGREE_MINUTES)
    parser.add_argument("--commit", default=None,
                        help="the commit this copy was made from, when it has no .git")
    args = parser.parse_args(argv)
    for name in ("words", "pairs", "reads"):
        if getattr(args, name) < 1:
            parser.error(f"--{name} must be at least 1")
    if not args.agree_minutes >= 0:
        parser.error("--agree-minutes must be 0 or more")
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error(f"{args.out} is not a new or empty folder; a run's files are never mixed "
                     f"with another's")
    package = Path(codelog.__file__).resolve().parent
    if package != ROOT / "wl_xcon":
        parser.error(f"wl_xcon was imported from {package}, not this checkout's "
                     f"{ROOT / 'wl_xcon'}; that is not the code to measure")

    def say(text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    args.out.mkdir(parents=True, exist_ok=True)
    started = datetime.now().astimezone()
    loads = [("before", _load())]
    wall_now = session_wall_now()

    say("chronyc: one raw output")
    text, raw_reading, raw_run = chronyc_raw(wall_now)
    (args.out / "chronyc.txt").write_text(text, encoding="utf-8")
    kernel_reading = hostclock.kernel(wall_now())
    loads.append(("after chronyc", _load()))

    say(f"emit: {args.words} words")
    emits = measure_emit(args.words, wall_now)
    _write_csv(args.out / "emit.csv",
               ("n", "word", "first", "bare_ns", "timed_ns", "added_ns"), emits)
    loads.append(("after emit", _load()))

    say(f"pairs: {args.pairs}")
    pairs = measure_pairs(args.pairs, wall_now)
    _write_csv(args.out / "pairs.csv", ("i", "a1", "host", "a2", "spread_s"),
               ((i, repr(a1), repr(host), repr(a2), repr(gap)) for i, a1, host, a2, gap in pairs))
    loads.append(("after pairs", _load()))

    say(f"flush: {FLUSHES} of {FLUSH_WORDS[0]} and of {FLUSH_WORDS[1]} words")
    scratch = args.out / _SCRATCH
    try:
        flushes = measure_flush(scratch, wall_now)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    _write_csv(args.out / "flush.csv",
               ("words", "k", "duration_ns", "rows_written", "file_bytes_after"), flushes)
    loads.append(("after flush", _load()))

    say(f"readers: up to {args.reads} each")
    reads, stopped = measure_readers(args.reads, wall_now)
    _write_csv(args.out / "readers.csv",
               ("reader", "i", "duration_ns", "source", "synchronized", "offset_s", "error_s"),
               reads)
    loads.append(("after readers", _load()))

    say(f"agreement: {args.agree_minutes:g} minutes, every {AGREE_EVERY_S:g} s")
    agreed = measure_agreement(args.agree_minutes, wall_now)
    _write_csv(args.out / "agree.csv",
               ("k", "elapsed_s", "read_at", "chrony_source", "chrony_synchronized",
                "chrony_offset_s", "chrony_error_s", "chrony_leap_status", "chrony_system_time",
                "chrony_last_offset", "kernel_source", "kernel_synchronized", "kernel_offset_s",
                "kernel_error_s", "kernel_state", "kernel_status", "kernel_status_hex",
                "kernel_offset_raw", "kernel_maxerror_raw", "kernel_esterror_raw",
                "synchronized_agree"), agreed)
    loads.append(("after agreement", _load()))
    finished = datetime.now().astimezone()

    head = _git("rev-parse", "HEAD")
    status = _git("status", "--short")
    if head is not None:
        commit = head + ("" if args.commit in (None, head) else
                         f" (--commit {args.commit} was given and differs)")
    elif args.commit:
        commit = f"{args.commit} (given with --commit, not read: no git checkout here)"
    else:
        commit = "not known (no git checkout here, and no --commit given)"
    chrony_answered = raw_reading.synchronized is not None or raw_reading.offset is not None
    process = _chronyd_process()
    chronyd = "yes" if chrony_answered or process == "seen" else "no"
    kernel_present = kernel_reading.source == "kernel"
    clock_info = time.get_clock_info("perf_counter")
    sample_at = pairs[0][1]
    by_reader = {name: [row[2] for row in reads if row[0] == name] for name in ("kernel", "chrony")}

    lines = [
        "lab-time measurement: tools/measure_lab_time.py (lab-time spec §6)",
        "This host's own cost, not a rig's unless this host is a rig.",
        "",
        f"started: {started.isoformat(timespec='seconds')}",
        f"finished: {finished.isoformat(timespec='seconds')}",
        f"command: {' '.join(['python', 'tools/measure_lab_time.py', *sys.argv[1:]])}",
        f"commit: {commit}",
        "git status --short:" + ("" if status else " (clean)" if status == "" else
                                 " not known (no git checkout here)"),
        *(f"  {line}" for line in (status or "").splitlines()),
        f"script sha256: {_sha256(Path(__file__))}",
        f"wl_xcon: {package}",
        f"codelog.py sha256: {_sha256(Path(codelog.__file__))}",
        f"hostclock.py sha256: {_sha256(Path(hostclock.__file__))}",
        "machine (platform.uname, its node name left out): " + ", ".join(
            f"{field}={getattr(platform.uname(), field)!r}"
            for field in ("system", "release", "version", "machine")),
        f"cpu: {_cpu()}",
        f"cpus: {os.cpu_count()}",
        f"python: {platform.python_implementation()} {platform.python_version()}",
        f"effective uid: {_euid()}",
        f"collector enabled: {'yes' if gc.isenabled() else 'no'}",
        f"perf_counter: {clock_info.implementation}, resolution {clock_info.resolution:g} s",
        "anchored clock: welfare.SessionClock through taskd.Session.wall_now; one float step at "
        f"its reading is {math.ulp(sample_at):g} s (math.ulp)",
        "load average (1, 5, 15 min):",
        *(f"  {when}: {value}" for when, value in loads),
        f"WLX_HOST_CLOCK: {os.environ.get(hostclock.ENV, 'unset')} (the readers here are "
        "called directly and do not read it)",
        "",
        f"chronyc on PATH: {shutil.which('chronyc') or 'no'}",
        f"chronyd process: {process}",
        f"chronyc answered: {'yes' if chrony_answered else 'no'} ({raw_reading!r})",
        f"chronyd present: {chronyd}",
        f"kernel reader present: {'yes' if kernel_present else 'no'} ({kernel_reading!r})",
        "",
        "per file: n, median, p99 (linear interpolation), max",
        _stats_line("emit.csv added_ns (Timed.emit minus Simulated.emit)", "ns",
                    [row[5] for row in emits]),
        _stats_line("emit.csv timed_ns (Timed.emit)", "ns", [row[4] for row in emits]),
        _stats_line("emit.csv bare_ns (Simulated.emit)", "ns", [row[3] for row in emits]),
        _stats_line("pairs.csv spread_s", "s", [row[4] for row in pairs]),
        *(_stats_line(f"flush.csv duration_ns, {words} words", "ns",
                      [row[2] for row in flushes if row[0] == words]) for words in FLUSH_WORDS),
        *(_stats_line(f"readers.csv {name} duration_ns"
                      + (f" (stopped at the {READS_BUDGET_S:g} s budget)" if stopped[name]
                         else ""), "ns", values)
          for name, values in by_reader.items()),
        f"agree.csv: {len(agreed)} rows; synchronized agree "
        f"{sum(row[-1] == 'yes' for row in agreed)}, disagree "
        f"{sum(row[-1] == 'no' for row in agreed)}, one or both unknown "
        f"{sum(row[-1] == 'unknown' for row in agreed)}",
        "chronyc.txt: " + (f"one raw output, exit status {raw_run.returncode}"
                           if isinstance(raw_run, subprocess.CompletedProcess)
                           else "no raw output; it says why"),
    ]
    (args.out / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    shutil.copyfile(Path(__file__), args.out / "measure_lab_time.py")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
