"""**The kiosk camera's logs of its pictures, copied into a kiosk session's folder** (XC-933; the
kiosk design §5.4b): wl-xarcade's `kiosk-camera` writes one a run, `<folder>/<UTC day>/<run>.csv`
(its `docs/picture-log-note.md`, format 2, read at `074bbca`; format 1 is copied the same), and
wl-xpreproc joins each picture in it to the edge its exposure made on the recorder. The pictures themselves stay out.

**After the close and before `kiosk/DONE`** (`file`, called by `handoff.write_kiosk`, which holds the
session's lock), **in a process of its own** (`handoff.Apart`), started by the service or by a person's
`wlx hand-over`, so no End, trial, open or start waits for any of it, a disk that never answers
included. **Nothing here raises**: whatever is wrong with these files is said in a `picture_log` row
of the session log (`ROW`), and the `DONE` goes on.

**A row's `rows` counts every picture that has a line, broken ones included** (`complete` 0, which in
format 2 have no `frame`), so it is not the number of whole pictures.

**Which logs**: each whose run overlaps the session. The camera program takes one run at a time, so a
run with no stop line goes on until the next run starts, or is going on still. A run of this boot of
this computer is placed by `CLOCK_MONOTONIC`, whatever date its name has, any other by UTC."""

from __future__ import annotations

import calendar
import errno
import json
import os
import re
import shutil
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

#: The kind of the session log's row (`kiosk.KINDS`), and the copies' folder in `<sid>/kiosk/`.
ROW = "picture_log"
PICTURES = "pictures"

#: How many bytes are copied, and on the disk, before the next: the most that ever waits to be
#: written, so another process's own sync never waits for a whole log.
SLICE = 4 << 20
#: **The most seconds one session's logs may take**, the search for them included.
#: From the logs' measured size (`tools/measure_picture_log.py`,
#: `docs/measurements/dev-machine/2026-12-23-picture-log-size.md`): a camera left on for 30 days
#: makes a log of about 5 GB, which a disk copying 17 MB/s finishes in this. An engineering default;
#: no disk's speed was measured.
WORK_S = 300.0
#: The most of those the search may take, so that a folder of very many logs leaves time to copy.
SEARCH_S = 60.0
#: **What a copy leaves free on the sessions' disk**, in bytes: with none free, the next session's
#: doses could not be recorded, so none would be given. An engineering default, unmeasured.
SPARE = 1 << 30
#: How far apart, in seconds, a run and the session may be and still count as overlapping: a restart
#: sets the service's clock anew. A log too many does no harm, and each row says when its run was.
MARGIN_S = 60.0
#: How much of a file's beginning and end is read for its start and stop lines.
_ENDS = 1 << 16
#: How many logs one row names.
_NAMED = 3
_DAY_S = 86400.0

_DAY = re.compile(r"\d{4}-\d\d-\d\d")
#: A run's name (`run_name`, wl-xarcade's `camera/src/when.cpp`): its start in UTC, and four characters.
_RUN = re.compile(r"(\d{8}T\d{6}Z)-[0-9A-Za-z_-]{1,64}")
#: A copy a stopped process left half made (`_copied`).
_HALF = re.compile(r"\..+\.csv\.[0-9]+\.tmp")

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
    """The time taken so far."""

    def __init__(self) -> None:
        self.since = _clock()

    def over(self, allowed_s: float = WORK_S) -> bool:
        return _clock() - self.since >= allowed_s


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


def _days(folder: Path, said: Callable[[str], None]) -> list[str]:
    """The names of `folder`'s days, the newest first."""
    days = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if _DAY.fullmatch(entry.name) is None:
                continue
            try:
                if entry.is_dir():
                    days.append(entry.name)
            except OSError as broken:
                said(f"the pictures folder's {entry.name} could not be read ({_why(broken)})")
    return sorted(days, reverse=True)


def _found(folder: Path, began: float, ended: float, boot: str | None, work: _Work,
           said: Callable[[str], None]) -> list[Path]:
    """The logs that may be of a session from `began` to `ended`: every one named within a day of it,
    the last one named before those, whose run may have gone on, **and every one of this boot,
    whatever its name's date**, since the date may have been wrong as its run started."""
    before, after = (time.strftime("%Y-%m-%d", time.gmtime(at))
                     for at in (began - _DAY_S, ended + _DAY_S))
    logs: list[Path] = []
    others: list[Path] = []
    past = False
    for day in _days(folder, said):
        if work.over(SEARCH_S):
            said("not every day's folder was looked in: it took longer than the time allowed")
            break
        try:
            with os.scandir(folder / day) as entries:
                names = sorted((entry.name for entry in entries
                                if entry.name[0].isdigit() and entry.name.endswith(".csv")),
                               reverse=True)
        except OSError as broken:
            said(f"the pictures folder's {day} could not be read ({_why(broken)})")
            continue
        for name in names:
            at = _named_at(name[:-4])
            if at is None:
                if before <= day <= after:
                    logs.append(folder / day / name)
            elif past or at > ended + _DAY_S:
                others.append(folder / day / name)
            else:
                logs.append(folder / day / name)
                past = at < began - _DAY_S
    shut: list[str] = []
    for path in others if boot is not None else ():
        if work.over(SEARCH_S):
            said("not every log was looked at for a run under a wrong date: it took longer than the "
                 "time allowed")
            break
        try:
            if _boot_of(path) == boot:
                logs.append(path)
        except OSError as broken:
            shut.append(f"{_shown(path.stem)} ({_why(broken)})")
    if shut:
        more = f" and {len(shut) - _NAMED} more" if len(shut) > _NAMED else ""
        said(f"these logs named under another date could not be opened, so whether their runs were in "
             f"the session is not known: {', '.join(shut[:_NAMED])}{more}")
    return logs


def _boot_of(path: Path) -> object:
    """The boot a log's first line names, or `None`. Raises `OSError`."""
    handle = _opened(path)
    try:
        return _ends(handle, min(os.fstat(handle).st_size, _ENDS))[0].get("boot_id")
    finally:
        os.close(handle)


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


def _copied(run: _Run, folder: Path, row: dict, work: _Work) -> None:
    """**One log copied to `folder`, up to its last whole line, and `row` filled in.** Written beside
    its place under `record._replace`'s temporary name, then moved there whole, so a stop leaves no
    half copy that looks whole. **`still_going` says that the log has no stop line, and no more**, as
    agreed with wl-xpreproc: `stop` is then null, whatever ended the run for the overlap. Each
    slice is on the disk before the next. Raises `OSError`."""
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
            row["problem"] = ("not copied: too little room would be left on the sessions' disk. It is "
                              "not tried again once kiosk/DONE is written")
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
                out.flush()
                os.fsync(out.fileno())
                # A picture's line ends, and starts with neither # nor f, as the columns' names do; a
                # broken picture's too, which in format 2 starts with a comma.
                rows += block.count(b"\n") - _beginning(before + block)
                before = block[-1:]
                if b"\n" in block:
                    whole = read + block.rindex(b"\n") + 1
                read += len(block)
            if whole < read:
                # What follows the last newline began a line and ended none.
                out.seek(whole)
                rows += _beginning(b"\n" + os.pread(handle, 1, whole))
                out.truncate()
                os.fsync(out.fileno())
        if not whole:
            row["problem"] = "not copied: it holds no whole line"
            return
        os.replace(temporary, folder / run.path.name)
        _synced(folder)
        row.update(file=f"{PICTURES}/{run.path.name}", rows=rows, copied=copied)
        if cut:
            row["problem"] = (f"cut: only its first {whole} of {size} bytes were copied, in the time "
                              f"allowed ({WORK_S:g} s)")
        elif read < size:
            row["problem"] = (f"not whole: the log grew shorter while it was copied, and {whole} of "
                              f"its {size} bytes are here")
        elif not start:
            row["problem"] = "copied, but its first line is no start line of a picture log"
    finally:
        os.close(handle)
        temporary.unlink(missing_ok=True)


def _synced(path: Path) -> None:
    """What `path`, a file or a folder, holds is on the disk."""
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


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
         now: Callable[[], float]) -> str | None:
    """**Each picture log of the session copied to `<sid>/kiosk/pictures/`, with its `picture_log`
    row** (the module docstring); `rows` is the session log's. **Raises nothing.** Where something was
    wrong, a sentence for the console. A folder that was not given (`None`), or that cannot be read,
    is one row naming no run. **After a close a stop cut short**: half copies are cleared, a run
    copied already is left, and one that was not is tried again, with a second row only if that
    comes out otherwise. **Where what earlier rows say of the folder no longer holds** (it was not
    given then, and now was), a row with neither a run nor a problem says so (`_holding`)."""
    # Imported here: a rig hands its sessions over with no kiosk.
    from wl_xcon.kiosk import SessionLog

    shared = Path(kiosk_dir)
    log = SessionLog(shared)
    wrong: list[str] = []
    held = {row.get("run"): row for row in rows if row.get("kind") == ROW}

    def write(**found) -> None:
        last = held.get(found["run"]) if "run" in found else None
        if (last is not None and last.get("file") is None and found.get("file") is None
                and last.get("problem") == found.get("problem")):
            return
        try:
            log.row(ROW, now(), **{
                "file": None, "run": None, "format": None, "boot_id": None, "start": None,
                "stop": None, "still_going": None, "rows": 0, "copied": None, "problem": None,
                **found})
        except (OSError, ValueError) as broken:
            wrong.append(f"a row of its session log could not be written ({_why(broken)})")

    asides: list[str] = []
    holding = _holding(rows)
    try:
        _cleared(shared / PICTURES)
    except OSError as broken:
        asides.append(f"what a stop left in the copies' folder could not be cleared ({_why(broken)})")
    if folder is None:
        if UNSET not in holding:
            write(problem=UNSET)
    else:
        try:
            _filed(shared, Path(folder), rows, held, now, write, asides.append, wrong.append)
        except Exception as broken:  # noqa: BLE001 -- said in the row, never the `DONE`'s end
            asides.append(f"the pictures folder could not be read ({_why(broken)})")
        if not holding <= set(asides):
            write()
            holding = set()
    for aside in asides:
        if aside not in holding:
            write(problem=aside)
    try:
        _synced(log.path)  # The `DONE` lists it, and must not outlast its rows in a power cut.
    except OSError as broken:
        wrong.append(f"its session log could not be written ({_why(broken)})")
    wrong[:0] = asides
    if not wrong:
        return None
    more = f", and {len(wrong) - 1} more like it" if len(wrong) > 1 else ""
    return (f"Kiosk session {shared.parent.name} is recorded, but not every log of its camera's "
            f"pictures is with it: {wrong[0]}{more}. Its session log names each. They are looked "
            f"for in {_shown(str(folder))}")


def _holding(rows: list[dict]) -> set:
    """What the session log's rows of the folder, those with no run, say was wrong with it: each since
    the last such row that has no problem."""
    holding: set = set()
    for row in rows:
        if row.get("kind") == ROW and row.get("run") is None:
            if row.get("problem") is None:
                holding.clear()
            else:
                holding.add(row["problem"])
    return holding


def _cleared(copies: Path) -> None:
    """**The half copies a stopped process left** removed, whatever program has its number now: the
    session's lock says that no other is copying. Each log is where it was."""
    try:
        names = os.listdir(copies)
    except FileNotFoundError:
        return
    for name in names:
        if _HALF.fullmatch(name):
            (copies / name).unlink()


def _filed(shared: Path, folder: Path, rows: list[dict], held: dict, now, write, aside,
           wrong) -> None:
    work, boot = _Work(), boot_id()
    began, ended = _span(rows)
    done = {name for name, row in held.items()
            if row.get("file") is not None and (shared / str(row["file"])).is_file()}
    # Past the time allowed, a run is placed by its name alone, and its row says it was left.
    runs = [_Run(path, start_s=_named_at(path.stem)) if work.over() else _placed(path, now, boot)
            for path in _found(folder, began, ended, boot, work, aside)]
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
                _copied(run, shared / PICTURES, row, work)
            except Exception as broken:  # noqa: BLE001 -- as above, one log at a time
                row["problem"] = f"not copied ({_why(broken)})"
        write(**row)
        if row.get("problem"):
            wrong(f"{name}: {row['problem']}")
