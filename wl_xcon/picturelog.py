"""**The kiosk camera's logs of its pictures, copied into a kiosk session's folder** (XC-933; the
kiosk design §5.4b): wl-xarcade's `kiosk-camera` writes one a run, `<folder>/<UTC day>/<run>.csv`
(its `docs/picture-log-note.md`, format 1, read at `e8e21db`), and wl-xpreproc joins each picture in
it to the edge its exposure made on the recorder. The pictures themselves stay out.

**After the close and before `kiosk/DONE`** (`file`, called by `handoff.write_kiosk`), in slices on
the service's idle passes, so no End, trial or open waits for more than one slice, and a close a
restart finishes, or `wlx hand-over`, does the same. **Nothing here raises**: whatever is wrong with
these files is said in a `picture_log` row of the session log (`ROW`), and the `DONE` goes on.

**Which logs**: each whose run overlaps the session. The camera program takes one run at a time, so a
run with no stop line goes on until the next run starts, or is going on still. A run of this boot of
this computer is placed by `CLOCK_MONOTONIC`, any other by UTC.

**What it cannot bound** is one read a dying disk never answers, as nothing in this process can."""

from __future__ import annotations

import calendar
import errno
import json
import os
import re
import shutil
import stat
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

#: The kind of the session log's row (`kiosk.KINDS`), and the copies' folder in `<sid>/kiosk/`.
ROW = "picture_log"
PICTURES = "pictures"

#: How many bytes one slice copies: the most a command waits on, as `handoff.SLICE`.
SLICE = 4 << 20
#: **The most seconds of work one session's logs may take**, the passes between slices not counted.
#: From the logs' measured size (`tools/measure_picture_log.py`,
#: `docs/measurements/dev-machine/2026-12-23-picture-log-size.md`): a camera left on for 30 days
#: makes a log of about 5 GB, which a disk copying 17 MB/s finishes in this. An engineering default;
#: no disk's speed was measured.
WORK_S = 300.0
#: **What a copy leaves free on the sessions' disk**, in bytes: with none free, the next session's
#: doses could not be recorded, so none would be given. An engineering default, unmeasured.
SPARE = 1 << 30
#: How far apart, in seconds, a run and the session may be and still count as overlapping: a restart
#: sets the service's clock anew. A log too many does no harm, and each row says when its run was.
MARGIN_S = 60.0
#: How much of a file's beginning and end is read for its start and stop lines.
_ENDS = 1 << 16
_DAY_S = 86400.0

_DAY = re.compile(r"\d{4}-\d\d-\d\d")
#: A run's name (`run_name`, wl-xarcade's `camera/src/when.cpp`): its start in UTC, and four characters.
_RUN = re.compile(r"(\d{8}T\d{6}Z)-[0-9A-Za-z_-]{1,64}")

UNSET = "no pictures folder was given, so none was looked in (--kiosk-pictures)"

_clock = time.monotonic


@dataclass(slots=True)
class _Run:
    """One log as found: its path, when its run started and stopped on the session's clock, in
    seconds (`None`: not known; for the stop, no stop line)."""

    path: Path
    start_s: float | None = None
    stop_s: float | None = None


class _Work:
    """The seconds of work done, without the time between two slices, which is not ours."""

    def __init__(self) -> None:
        self.spent, self.since = 0.0, _clock()

    def over(self) -> bool:
        return self.spent + _clock() - self.since >= WORK_S

    def pause(self) -> Iterator[None]:
        self.spent += _clock() - self.since
        yield
        self.since = _clock()


def boot_id() -> str | None:
    """This boot of this computer, as the camera program names it, or `None` where Linux does not
    say."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip().lower()
    except (OSError, ValueError):
        return None


def _why(broken: BaseException) -> str:
    said = getattr(broken, "strerror", None)
    return said if isinstance(said, str) and said else f"{type(broken).__name__}: {broken}"


def _shown(name: str) -> str:
    """A file's name as text any reader takes: one that is not UTF-8 is a file's all the same."""
    return os.fsencode(name).decode("utf-8", errors="replace")


def _times(found: object) -> dict | None:
    """`{"mono_ns", "utc_ns"}` of a start or stop line, or `None` where either is no whole number."""
    if not isinstance(found, dict):
        return None
    times = {name: found.get(name) for name in ("mono_ns", "utc_ns")}
    return times if all(type(at) is int and 0 <= at < 1 << 63 for at in times.values()) else None


def _said(line: bytes, name: str) -> dict:
    """What a `# {"start": ...}` or `# {"stop": ...}` line holds, or `{}`."""
    try:
        found = json.loads(line.decode("utf-8").removeprefix("# ")) if line[:2] == b"# " else {}
        found = found.get(name) if isinstance(found, dict) else {}
    except (ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def _opened(path: Path) -> int:
    """`path` open to read. **Never waits**, as opening a pipe would, and only a plain file."""
    handle = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    if stat.S_ISREG(os.fstat(handle).st_mode):
        return handle
    os.close(handle)
    raise OSError(errno.EINVAL, "it is not a plain file")


def _ends(handle: int, size: int) -> tuple[dict, dict]:
    """What the start line and the stop line of the file's first `size` bytes hold, `{}` for one that
    is not there. A last line with no newline is half written, and passed over."""
    first = os.pread(handle, min(size, _ENDS), 0).partition(b"\n")
    at = max(0, size - _ENDS)
    whole = os.pread(handle, size - at, at).rpartition(b"\n")[0]
    return (_said(first[0], "start") if first[1] else {},
            _said(whole.rpartition(b"\n")[2], "stop"))


def _named_at(name: str) -> float | None:
    """When a run started, by its name."""
    found = _RUN.fullmatch(name)
    try:
        return None if found is None else float(
            calendar.timegm(time.strptime(found[1], "%Y%m%dT%H%M%SZ")))
    except ValueError:
        return None


def _found(folder: Path, began: float, ended: float, work: _Work, said: Callable[[str], None]
           ) -> Iterator[None]:
    """The logs that may be of a session from `began` to `ended`, as its generator's value: every one
    named within a day of it, and the last one named before those, whose run may have gone on."""
    days = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if _DAY.fullmatch(entry.name) and entry.is_dir():
                days.append(entry.name)
    before, after = (time.strftime("%Y-%m-%d", time.gmtime(at))
                     for at in (began - _DAY_S, ended + _DAY_S))
    logs: list[Path] = []
    for day in sorted((day for day in days if day <= after), reverse=True):
        if work.over():
            said("not every day's folder was looked in: it took longer than the time allowed")
            break
        yield from work.pause()
        try:
            with os.scandir(folder / day) as entries:
                names = sorted((entry.name for entry in entries
                                if entry.name.startswith("2") and entry.name.endswith(".csv")),
                               reverse=True)
        except OSError as broken:
            said(f"the pictures folder's {day} could not be read ({_why(broken)})")
            continue
        for name in names:
            at = _named_at(name[:-4])
            if at is None and day < before or at is not None and at > ended + _DAY_S:
                continue
            logs.append(folder / day / name)
            if at is not None and at < began - _DAY_S:
                return logs
    return logs


def _placed(path: Path, now: Callable[[], float], boot: str | None) -> _Run:
    """When a log's run started and stopped. One that cannot be read is placed by its name."""
    run = _Run(path, start_s=_named_at(path.stem))
    try:
        handle = _opened(path)
        try:
            start, stop = _ends(handle, os.fstat(handle).st_size)
        finally:
            os.close(handle)
    except OSError:
        return run  # Said when it is copied, or left out as another session's.
    ours = boot is not None and start.get("boot_id") == boot
    ahead = now() - time.clock_gettime(time.CLOCK_MONOTONIC) if ours else 0.0
    clock = "mono_ns" if ours else "utc_ns"
    if (times := _times(start)) is not None:
        run.start_s = times[clock] / 1e9 + ahead
    if (times := _times(stop)) is not None:
        run.stop_s = times[clock] / 1e9 + ahead
    return run


def _overlapping(runs: list[_Run], began: float, ended: float) -> list[_Run]:
    """Those of `runs` that overlap the session, in order. **A run with no stop line goes on until the
    next one starts**; one whose start nothing says is taken."""
    runs = sorted(runs, key=lambda run: (run.start_s is not None, run.start_s or 0.0, run.path.name))
    kept, following = [], float("inf")
    for run in reversed(runs):
        until = following if run.stop_s is None else run.stop_s
        if run.start_s is None:
            kept.append(run)
            continue
        if run.start_s <= ended + MARGIN_S and until >= began - MARGIN_S:
            kept.append(run)
        following = run.start_s
    return kept[::-1]


def _copied(run: _Run, folder: Path, row: dict, work: _Work) -> Iterator[None]:
    """**One log copied to `folder`, up to its last whole line, and `row` filled in.** Written beside
    its place under `record._replace`'s temporary name, then moved there whole, so a stop leaves no
    half copy that looks whole, and `handoff._tidied` clears what it leaves. Raises `OSError`."""
    handle = _opened(run.path)
    temporary = folder / f".{run.path.name}.{os.getpid()}.tmp"
    try:
        size = os.fstat(handle).st_size
        copied = {"boot_id": boot_id(), "mono_ns": time.clock_gettime_ns(time.CLOCK_MONOTONIC),
                  "utc_ns": time.time_ns()}
        start, stop = _ends(handle, size)
        number, boot = start.get("format"), start.get("boot_id")
        row.update(format=number if type(number) is int and abs(number) < 1 << 63 else None,
                   boot_id=boot if isinstance(boot, str) and len(boot) <= 64 else None,
                   start=_times(start), stop=_times(stop), still_going=_times(stop) is None)
        if work.over():
            row["problem"] = "not copied: the session's logs had taken the time allowed"
            return
        folder.mkdir(exist_ok=True)
        if shutil.disk_usage(folder).free - size < SPARE:
            row["problem"] = "not copied: too little room would be left on the sessions' disk"
            return
        read = whole = rows = 0
        before, cut = b"\n", False
        with temporary.open("wb") as out:
            while read < size:
                if read and work.over():
                    cut = True
                    break
                block = os.pread(handle, min(SLICE, size - read), read)
                if not block:
                    break
                out.write(block)
                # A picture's line ends, and starts with neither # nor f, as the columns' names do.
                rows += block.count(b"\n") - _beginning(before + block)
                before = block[-1:]
                if b"\n" in block:
                    whole = read + block.rindex(b"\n") + 1
                read += len(block)
                yield from work.pause()
            if whole < read:
                rows += _beginning(b"\n" + os.pread(handle, 1, whole))
            out.truncate(whole)
            out.flush()
            os.fsync(out.fileno())
        if not whole:
            row["problem"] = "not copied: it holds no whole line"
            return
        os.replace(temporary, folder / run.path.name)
        row.update(file=f"{PICTURES}/{run.path.name}", rows=rows, copied=copied)
        if cut:
            row["problem"] = (f"cut: only its first {whole} of {size} bytes were copied, in the time "
                              f"allowed ({WORK_S:g} s of work)")
        elif not start:
            row["problem"] = "copied, but its first line is no start line of a picture log"
    finally:
        os.close(handle)
        temporary.unlink(missing_ok=True)


def _beginning(text: bytes) -> int:
    """How many lines begin in `text`, each after a newline, that are no picture's."""
    return text.count(b"\n#") + text.count(b"\nf")


def _span(rows: list[dict]) -> tuple[float, float]:
    """When the session began and ended, by its log: its `opened` row, or its first that can be read,
    to its `closed` row."""
    at = [(row.get("kind"), float(row["at"])) for row in rows
          if isinstance(row.get("at"), (int, float)) and not isinstance(row["at"], bool)]
    return (next((when for kind, when in at if kind == "opened"), at[0][1]),
            next((when for kind, when in at if kind == "closed"), at[-1][1]))


def file(kiosk_dir: Path, folder: Path | None, rows: list[dict],
         now: Callable[[], float]) -> Iterator[str | None]:
    """**Each picture log of the session copied to `<sid>/kiosk/pictures/`, in slices, with its
    `picture_log` row** (the module docstring); `rows` is the session log's. **Raises nothing.** Yields
    `None` after a slice, and last, where something was wrong, a sentence for the console. A folder
    that was not given (`None`), or that cannot be read, is one row naming no run. A run whose row is
    there already, from a close a stop cut short, is not copied again."""
    # Imported here: a rig hands its sessions over with no kiosk.
    from wl_xcon.kiosk import SessionLog

    shared = Path(kiosk_dir)
    log = SessionLog(shared)
    wrong: list[str] = []

    def write(**found) -> None:
        try:
            log.row(ROW, now(), **{
                "file": None, "run": None, "format": None, "boot_id": None, "start": None,
                "stop": None, "still_going": None, "rows": 0, "copied": None, "problem": None,
                **found})
        except (OSError, ValueError) as broken:
            wrong.append(f"a row of its session log could not be written ({_why(broken)})")

    held = [row for row in rows if row.get("kind") == ROW]
    if any(row.get("run") is None for row in held):
        return  # The folder's own row is the last written.
    if folder is None:
        write(problem=UNSET)
        return
    asides: list[str] = []
    try:
        yield from _filed(shared, Path(folder), rows, held, now, write, asides.append, wrong.append)
    except Exception as broken:  # noqa: BLE001 -- said in the row, never the `DONE`'s end
        asides.append(f"the pictures folder could not be read ({_why(broken)})")
    for aside in asides:
        write(problem=aside)
    wrong[:0] = asides
    if wrong:
        more = f", and {len(wrong) - 1} more like it" if len(wrong) > 1 else ""
        yield (f"Kiosk session {shared.parent.name} is recorded, but not every log of its camera's "
               f"pictures is with it: {wrong[0]}{more}. Its session log names each. They are looked "
               f"for in {_shown(str(folder))}")


def _filed(shared: Path, folder: Path, rows: list[dict], held: list[dict], now, write, aside,
           wrong) -> Iterator[None]:
    work, boot = _Work(), boot_id()
    began, ended = _span(rows)
    done = {row.get("run") for row in held
            if row.get("file") is None or (shared / str(row["file"])).is_file()}
    runs = []
    for path in (yield from _found(folder, began, ended, work, aside)):
        # Past the time allowed, a run is placed by its name alone, and its row says it was left.
        runs.append(_Run(path, start_s=_named_at(path.stem)) if work.over()
                    else _placed(path, now, boot))
        yield from work.pause()
    for run in _overlapping(runs, began, ended):
        name = _shown(run.path.stem)
        if name in done:
            continue
        done.add(name)
        row = {"run": name}
        if _RUN.fullmatch(run.path.stem) is None:
            row["problem"] = "not copied: its name is no run's"
        else:
            try:
                yield from _copied(run, shared / PICTURES, row, work)
            except Exception as broken:  # noqa: BLE001 -- as above, one log at a time
                row["problem"] = f"not copied ({_why(broken)})"
        write(**row)
        if row.get("problem"):
            wrong(f"{name}: {row['problem']}")
        yield from work.pause()
