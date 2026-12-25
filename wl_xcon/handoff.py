"""**The two files that hand a session to the data pipeline** (XC-356; its design,
`docs/superpowers/specs/2026-12-13-session-manifest-design.md`): `session_manifest.yaml` at the
session folder's root, which tells wl-xpreproc's watcher that the folder is a session, and
`xcon/DONE`, which tells it that the rig's record is whole.

**The contract is wl-xpreproc's** (its `contracts/manifest.py`, `done.py`, `paths.py` and
`kiosk.py`), copied here because nothing on a task PC imports it; `tests/test_handoff.py` reads
theirs and fails if the two part, and takes real sessions through their watcher and their verifier.

**The manifest is declared in the record first**: `config.json`'s `manifest` key
(`taskd.Session._fixed_config`), written as the session opens, so the file can be made again from
the record alone, by the next start or by `wlx hand-over`. A record without the key -- `wlx run`'s
simulated sessions, a session opened before 2026-12-13, a kiosk lane opened before 2026-12-20 -- is
handed to nobody.

**A kiosk session is handed over one animal at a time** (XC-678; wl-xpreproc's kiosk intake design
`docs/superpowers/specs/2026-12-13-kiosk-intake-design.md` §5, items 1, 2 and 4, on its `main`;
`write_kiosk`): a manifest for each animal that had a lane, at `<sid>/<animal>/`, from its lane's
own declaration, naming the kiosk's `session_id`, that animal as `subject` and its folder as
`animal_folder`; each animal's own `xcon/DONE`, a drinker's too, since every file under the
folder must be listed by a marker; and one `kiosk/DONE`, `system: kiosk`, for the shared files.
**An animal with no lane gets no manifest. An animal whose record is behind gets no `DONE`** until a
later lane's mend makes it whole (their §5.7): a `DONE` that changed after it landed would be
refused, and the mended rows lost.

**`DONE` is written once, after the record's last row, and nothing it lists changes after**: only a
closed session gets one (`closed`, `kiosk_closed`), and only if no file changed while it was read
(`_marker`).

**Between sessions only, and in slices** (`write` yields between reads of `SLICE` bytes), so
`service.Service` takes a command before each. Nothing here is reached in a run. **A closed kiosk
session whose camera's logs are to be copied in is handed over by a process of its own instead**
(`Apart`; XC-933), which the service starts and never waits for. **One process at a time writes to a
kiosk session's folder** (`_alone`). `blake3` is
imported as a `DONE` is written, never before, so a rig without it still starts and still takes a
stranded animal's return."""

from __future__ import annotations

import errno
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from wl_xcon import picturelog as _picturelog
from wl_xcon import record as _record
from wl_xcon.record import CONFIG, WELFARE_NOTES, WHOLE, XCON_DIRNAME

#: `wl_xsavefile.contracts.paths.SYSTEMS`, in its order: the systems its watcher can wait for. **Not
#: the lab's own eye tracker**, listed as `xgaze` once its reader of version 2 is merged there (XC-742).
SYSTEMS = ("syncbox", "spikeglx", "rhs", "ohdpi", "bcam")

#: Each system as the New session dialog names it, for the person ticking it.
SYSTEM_NAMES = {
    "syncbox": "sync box",
    "spikeglx": "SpikeGLX (Neuropixels)",
    "rhs": "Intan RHS (stimulation and recording)",
    "ohdpi": "OpenIris DPI eye tracker",
    "bcam": "behavior cameras",
}

#: `wl_xsavefile.contracts.paths.MANIFEST_FILENAME` and `DONE_MARKER_FILENAME`.
MANIFEST = "session_manifest.yaml"
DONE = "DONE"

#: `wl_xsavefile.contracts.kiosk.KIOSK_DIRNAME`: a kiosk session's shared folder, the name its marker
#: gives as its `system` (`assignment.KIOSK_DIRNAME`, `kiosk.Kiosk.directory`).
KIOSK = "kiosk"
#: The kiosk's session log in it (`kiosk.SESSION_LOG`), which says whether it has closed and what of
#: each animal's record it carries (`record.behind`).
SESSION_LOG = "session.jsonl"

#: `config.json`'s key holding the manifest as declared at the open (`taskd.Session._fixed_config`).
DECLARED = "manifest"

#: How many bytes one slice of a `DONE` reads (`write`): the most a command waits on.
SLICE = 4 << 20

#: **Files never listed by their endings** (XC-357): the XC-288 agent's SQLite file and its dated
#: snapshot, built and rebuilt after the session closes, and SQLite's own files beside them.
UNLISTED = (".sqlite", ".sqlite3", ".db", "-wal", "-shm", "-journal")


#: **Our own temporary file, left by a power cut** inside `record._replace`: `.<name>.<pid>.tmp`. The
#: one file a `DONE` never lists, removed first (`_tidied`), since wl-xpreproc's `unlisted_files`
#: names any file no marker lists and keeps the folder for it.
LEFTOVER = re.compile(r"\.(?P<name>.+)\.(?P<pid>[0-9]+)\.tmp")
#: **Where a removal is said**, in the folder it was made in (`_tidied`): one row each, listed in
#: the `DONE` after it.
NOTES = "handoff.jsonl"

#: `wlx hand-over` refuses a record written to this recently, in seconds: beside a running service,
#: a session just closed may still be given its sync box's answer.
SETTLED_S = 60.0

#: **How long a process of its own may take over one session** (`Apart`), in seconds, before the
#: console says it has not finished: the logs' own bound (`picturelog.WORK_S`), and as long twice
#: more for the marker, which reads every copy again. An engineering default, unmeasured.
APART_S = 3 * _picturelog.WORK_S


class NotWritten(Exception):
    """A file was not written, in words a person can act on. `kind` is how the console says it."""

    kind = "warning"


class Undeclared(NotWritten):
    """The record declares no manifest, so the session is handed to nobody."""


class StillOpen(NotWritten):
    """The session is not closed, so its record is not whole."""


class Busy(NotWritten):
    """Another process is handing the session over (`_alone`), so this one has nothing to do."""

    kind = "note"


class Behind(NotWritten):
    """**A kiosk animal's record is not whole yet** (`write_kiosk`): its `DONE` waits for its next
    lane's mend. Every other file was written; the console's End already said which rows are owed."""


def unknown_systems(names) -> list:
    """The names the pipeline does not know, in order: a session listing one would never be taken
    in (`SessionManifest._known`)."""
    return [name for name in names if name not in SYSTEMS]


def ordered(names) -> tuple[str, ...]:
    """`names` once each, in `SYSTEMS`' order."""
    return tuple(name for name in SYSTEMS if name in set(names))


def stamp(at: float) -> str:
    """A POSIX instant as ISO 8601 with this host's offset then, as both files give a time."""
    return datetime.fromtimestamp(at).astimezone().isoformat()


def manifest(*, session_id: str, subject: str, rig: str, started_at: float,
             expected_systems, stimulus_calibration_id: str | None,
             animal_folder: str | None = None) -> dict:
    """What `session_manifest.yaml` says, key for key (`wl_xsavefile.contracts.manifest`). **A kiosk
    lane's names its folder** (`animal_folder`, their kiosk intake's §5.1); no other session's has
    the key, so a rig's manifest is as it was."""
    return {
        "schema_version": 1,
        "session_id": session_id,
        "subject": subject,
        "rig": rig,
        "started_at": stamp(started_at),
        "started_at_source": "behavioral_control",
        "expected_systems": list(ordered(expected_systems)),
        "expects_rig_record": True,
        "stimulus_calibration_id": stimulus_calibration_id,
        **({} if animal_folder is None else {"animal_folder": animal_folder}),
    }


def _scalar(value: object) -> str:
    """One value as YAML. Text is a double-quoted scalar with everything but plain ASCII escaped, so
    it reads back as it was whatever it holds. By hand, since a rig has no YAML library
    (`pyproject.toml`'s `contract` extra)."""
    if isinstance(value, str):
        return '"' + "".join(
            c if " " <= c <= "~" and c not in '"\\' else f"\\U{ord(c):08X}" for c in value) + '"'
    if isinstance(value, list):
        return "[" + ", ".join(_scalar(item) for item in value) + "]"
    return json.dumps(value)


def _yaml(fields: dict) -> str:
    return "".join(f"{key}: {_scalar(value)}\n" for key, value in fields.items())


def _config(folder: Path, named: str = "its") -> dict | None:
    """The manifest `folder`'s `xcon/config.json` declares, or `None` where it declares none;
    `NotWritten` for one that cannot be read."""
    try:
        config = json.loads((Path(folder) / XCON_DIRNAME / CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError) as broken:
        raise NotWritten(f"{named} {CONFIG} cannot be read ({_why(broken)})") from broken
    found = config.get(DECLARED) if isinstance(config, dict) else None
    return found if isinstance(found, dict) else None


def declared(session_dir: Path) -> dict:
    """The manifest the record declares. `Undeclared` with none, `NotWritten` for a `config.json`
    that cannot be read."""
    found = _config(session_dir)
    if found is None:
        raise Undeclared(
            "its record declares nothing for the data pipeline: wlx run opened it, whose sessions are "
            "simulated, or a version of wlx taskd from before 2026-12-13")
    return found


def _put(folder: Path, fields: dict) -> None:
    """`session_manifest.yaml` in `folder`, whole or not at all; nothing where it is already there."""
    try:
        if not (folder / MANIFEST).exists():
            _record.write_whole(folder, MANIFEST, _yaml(fields))
    except OSError as broken:
        raise NotWritten(f"its {MANIFEST} could not be written ({_why(broken)})") from broken


def write_manifest(session_dir: Path) -> None:
    """`session_manifest.yaml`, from the record's own declaration, whole or not at all; nothing
    where it is already there. **A kiosk session's**, one for each animal that had a lane
    (`kiosk_manifests`)."""
    session_dir = Path(session_dir)
    if (session_dir / KIOSK).is_dir():
        kiosk_manifests(session_dir)
        return
    _put(session_dir, declared(session_dir))


def closed(session_dir: Path) -> bool:
    """Whether the session has closed: its last departure has a return after it, `stranded.find`'s
    own rule, and every line is a row. A record that cannot be read is not closed."""
    home = False
    try:
        text = (Path(session_dir) / XCON_DIRNAME / WELFARE_NOTES).read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.strip():
                kind = json.loads(line)["kind"]
                home = kind == "returned" or (home and kind != "departure")
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return home


def _listed(folder: Path) -> list[tuple[str, int, int]]:
    """Every file a `DONE` in `folder` lists, as `(path in folder, bytes, changed at)`, sorted: every
    regular file, a name starting with a dot among them (wl-xpreproc's kiosk intake §5 item 4,
    "every file"), but `DONE` itself and `UNLISTED`. **A link is refused** (`NotWritten`, naming it),
    a file's or a folder's: it would list what lies outside, and wl-xpreproc never frees a folder
    holding one."""
    found = []
    for at, folders, names in os.walk(folder):
        for name in (*folders, *names):
            if (Path(at) / name).is_symlink():
                raise NotWritten(
                    f"it holds a link, {(Path(at) / name).relative_to(folder).as_posix()}, which the "
                    f"data pipeline does not follow and which keeps the folder from ever being "
                    f"freed: put the file itself in its place, or remove it")
        for name in names:
            path = Path(at) / name
            inside = path.relative_to(folder).as_posix()
            if name.endswith(UNLISTED) or inside == DONE or not path.is_file():
                continue
            stat = path.stat()
            found.append((inside, stat.st_size, stat.st_mtime_ns))
    return sorted(found)


def _running(pid: int) -> bool:
    """Whether process `pid` is running on this computer (signal 0 asks, and sends nothing)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def _tidied(folder: Path, now) -> None:
    """**Our own temporary files removed from `folder`, each said** (`LEFTOVER`): one a power cut
    left inside `record._replace`, whose process is gone, after a row of `NOTES` naming it. One whose
    process still runs is being written: `NotWritten`, and the marker waits."""
    for at, _folders, names in os.walk(folder):
        for name in names:
            found = LEFTOVER.fullmatch(name)
            path = Path(at) / name
            if found is None or path.is_symlink():
                continue
            inside = path.relative_to(folder).as_posix()
            if _running(int(found["pid"])):
                raise NotWritten(f"its {inside} is being written by process {found['pid']}; try "
                                 f"again once it has finished")
            row = {"at": now(), "removed": inside,
                   "why": f"a temporary file of wl-xcon's own, left when process {found['pid']} "
                          f"stopped while it replaced {found['name']}"}
            with (Path(folder) / NOTES).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            path.unlink()


def _blake3(named: str):
    try:
        from blake3 import blake3
    except ImportError as missing:
        raise NotWritten(
            f"its {named} could not be written, because this computer has no blake3 "
            f"package (python -m pip install blake3)") from missing
    return blake3


def _unsettled(files, settled_s: float, now) -> None:
    """`NotWritten` where any of `files` (`_listed`) changed in the last `settled_s` seconds."""
    if settled_s and any(now() - changed / 1e9 < settled_s
                         for name, _size, changed in files if name != NOTES):
        raise NotWritten(f"its record was written to in the last {settled_s:g} s; wait a "
                         f"minute, then try again")


def _marker(folder: Path, system: str, named: str, *, settled_s: float, now,
            again: bool) -> Iterator[None]:
    """**`folder`'s `DONE`, `system` its system**, in slices: each file's size and BLAKE3 (`_listed`).
    **One that another process wrote meanwhile stands**, unless `again`.
    **None for a folder that changed while it was read**, or in the last `settled_s` seconds.
    `named` is how a refusal names the marker."""
    blake3 = _blake3(named)
    try:
        _tidied(folder, now)
        before = _listed(folder)
        _unsettled(before, settled_s, now)
        rows = []
        for name, size, _changed in before:
            digest = blake3()
            with (folder / name).open("rb") as handle:
                while block := handle.read(SLICE):
                    digest.update(block)
                    yield
            rows.append(f"  - path: {_scalar(name)}\n    bytes: {size}\n"
                        f"    blake3: {_scalar(digest.hexdigest())}\n")
        if _listed(folder) != before:
            raise NotWritten("its record changed while it was being read")
        if (folder / DONE).exists() and not again:
            return
        head = _yaml({"schema_version": 1, "system": system, "transfer_finished_at": stamp(now())})
        _record.write_whole(folder, DONE, f"{head}files:\n{''.join(rows)}")
    except OSError as broken:
        raise NotWritten(f"its {named} could not be written ({_why(broken)})") from broken


def write(session_dir: Path, *, again: bool = False, settled_s: float = 0.0,
          now=time.time, pictures: Path | None = None) -> Iterator[tuple[str, str] | None]:
    """**Both files written, in slices**: the manifest if it is missing, then `DONE` if the session
    has closed, yielding after every `SLICE` bytes read. Nothing is written over a `DONE` already
    there unless `again`. Raises `NotWritten` with what went wrong, `Undeclared` and `StillOpen`
    among them, and then no `DONE` has been written. **A kiosk session's** are `write_kiosk`'s, which
    may yield a sentence for the console with its kind, `note` or `warning`, and `pictures` is its
    camera's folder.

    **No `DONE` for a record that changed while it was read**, or in the last `settled_s` seconds."""
    session_dir = Path(session_dir)
    if (session_dir / KIOSK).is_dir():
        yield from write_kiosk(session_dir, again=again, settled_s=settled_s, now=now,
                               pictures=pictures)
        return
    write_manifest(session_dir)
    xcon = session_dir / XCON_DIRNAME
    if (xcon / DONE).exists() and not again:
        return
    if not closed(session_dir):
        raise StillOpen("it is not closed yet: its animal's return is not recorded")
    yield from _marker(xcon, XCON_DIRNAME, f"{XCON_DIRNAME}/{DONE}", settled_s=settled_s, now=now,
                       again=again)


# --- a kiosk session (XC-678) ---------------------------------------------------------------------


def animals(kiosk_dir: Path) -> list[Path]:
    """**The folders of a kiosk session's animals**, sorted: each child holding an `xcon/`, a lane's
    or a drinker's -- never `kiosk/`, a system's folder or a name starting with a dot."""
    return sorted(child for child in Path(kiosk_dir).iterdir()
                  if child.name not in (KIOSK, *SYSTEMS) and not child.name.startswith(".")
                  and (child / XCON_DIRNAME).is_dir())


def _lanes(kiosk_dir: Path) -> dict[str, dict]:
    """**Each animal that had a lane, and the manifest its lane declares** (`taskd.Session._manifest`):
    an animal whose `xcon/` holds a `config.json`, which only a lane writes. `Undeclared` where
    there is none, or where any lane declares nothing (a kiosk from before 2026-12-20): the session
    is then handed to nobody, whole. `NotWritten` for a declaration of another session or folder."""
    kiosk_dir = Path(kiosk_dir)
    found, undeclared = {}, []
    for folder in animals(kiosk_dir):
        if not (folder / XCON_DIRNAME / CONFIG).exists():
            continue
        fields = _config(folder, f"{folder.name}'s")
        if fields is None:
            undeclared.append(folder.name)
        elif (fields.get("session_id"), fields.get("animal_folder")) != (kiosk_dir.name, folder.name):
            raise NotWritten(
                f"{folder.name}'s record declares session {fields.get('session_id')!r} and folder "
                f"{fields.get('animal_folder')!r}, not its own")
        else:
            found[folder.name] = fields
    if undeclared:
        raise Undeclared(
            f"the records of {', '.join(undeclared)} declare nothing for the data pipeline: a "
            f"version of wlx taskd from before 2026-12-20 opened their lanes")
    if not found:
        raise Undeclared("no animal had a lane in it, so it holds no session for the data pipeline")
    return found


def kiosk_manifests(kiosk_dir: Path) -> None:
    """**A manifest for each animal of a kiosk session that had a lane**, at
    `<sid>/<animal>/session_manifest.yaml`, from its lane's declaration; nothing where one is
    already there. A drinker with no lane gets none (their §5.1)."""
    for name, fields in _lanes(kiosk_dir).items():
        _put(Path(kiosk_dir) / name, fields)


def _log(kiosk_dir: Path) -> list[dict]:
    """The kiosk's session log's rows, each line that is one. `NotWritten` for a log that cannot be
    read."""
    try:
        text = (Path(kiosk_dir) / KIOSK / SESSION_LOG).read_bytes().decode("utf-8", errors="replace")
    except OSError as broken:
        raise NotWritten(f"its {KIOSK}/{SESSION_LOG} cannot be read ({_why(broken)})") from broken
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def kiosk_closed(rows: list[dict]) -> bool:
    """Whether a kiosk session's log, `rows`, has its `closed` row (`kiosk.Kiosk.end`)."""
    return any(row.get("kind") == "closed" for row in rows)


def behind(rows: list[dict], animal: str, xcon: Path) -> list[str]:
    """**The files of `animal`'s record that do not hold every row its kiosk's log carried for
    them** (`record.behind`, `record.unwritten`; the kiosk design §5.7), sorted: the reader's own
    rule, so a file a later lane mended is whole again. A file that cannot be read is behind. **And
    a file of no lane's**, its `doses.jsonl`, that a `fault` row of the log says could not be written,
    with no `fault_cleared` after it, **unless it holds every dose row of the animal's that the log
    holds** (`_doses_whole`): a restart's `Kiosk._mend_doses` writes them with no `fault_cleared`
    row. Nothing mends one after the close (XC-660)."""
    late = []
    faulted: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("animal") != animal \
                or not isinstance(row.get("file"), str):
            continue
        name = Path(row["file"]).name
        if row.get("kind") == "fault":
            faulted.add(name)
        elif row.get("kind") == "fault_cleared":
            faulted.discard(name)
    late.extend(name for name in faulted if name not in _record.LANE_FILES
                and not (name == _record.DOSE_ROWS and _doses_whole(rows, animal, xcon)))
    for name, lines in _record.behind(rows, animal).items():
        path = Path(xcon) / name
        try:
            if name in WHOLE:
                missing = path.read_text(encoding="utf-8").rstrip("\n") != lines[-1].rstrip("\n")
            else:
                missing = bool(_record.unwritten(path, lines)[0])
        except OSError:
            missing = True
        if missing:
            late.append(name)
    return sorted(late)


def _doses_whole(rows: list[dict], animal: str, xcon: Path) -> bool:
    """**Whether `animal`'s `doses.jsonl` holds every dose row of its own the session log holds**, by
    `Kiosk._mend_doses`' own rule: each `charged` row it earned, and each `attributed` row it earned
    or drank, by kind and dose number. A file that cannot be read holds none."""
    owed = set()
    for row in rows:
        kind = row.get("kind")
        if kind == "charged" and row.get("earned_by") == animal:
            owed.add((kind, row.get("dose")))
        elif kind == "attributed" and animal in (row.get("earned_by"), row.get("received_by")):
            owed.add((kind, row.get("dose")))
    held = set()
    try:
        text = (Path(xcon) / _record.DOSE_ROWS).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return not owed
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            held.add((row.get("kind"), row.get("dose")))
    return owed <= held


def write_kiosk(kiosk_dir: Path, *, again: bool = False, settled_s: float = 0.0,
                now=time.time, pictures: Path | None = None) -> Iterator[tuple[str, str] | None]:
    """**A kiosk session handed over, in slices** (their kiosk intake §5): a manifest for each
    animal with a lane (`kiosk_manifests`); then, once the session log has its `closed` row, each
    animal's `xcon/DONE`, a drinker's too, and last `kiosk/DONE`, `system: kiosk`, listing every file
    under `kiosk/`. Nothing over a `DONE` already there unless `again`. **An animal whose record is
    behind** (`behind`) gets no `DONE`; every other file is written, and then `Behind` says whose.

    **The camera's picture logs are copied in just before `kiosk/DONE`** (`picturelog.file`, from
    `pictures`; XC-933), the one thing written to a session's folder after its `closed` row. Nothing
    wrong with them holds the `DONE` back: a sentence for the console is yielded.

    **Everything here is done holding the session's lock** (`_alone`), so what is read of the folder
    stays so, and a `DONE` another process wrote is seen. `NotWritten` where another holds it."""
    kiosk_dir = Path(kiosk_dir)
    with _alone(kiosk_dir / KIOSK):
        yield from _kiosk_written(kiosk_dir, again, settled_s, now, pictures)


@contextmanager
def _alone(folder: Path) -> Iterator[None]:
    """**A closed kiosk session's one writer, by a lock the system frees when its holder ends**,
    however it ends: an exclusive `flock` on its `kiosk/` folder, so no file is added to it. `NotWritten`
    while another holds it. A disk that knows no locks has none, and nothing is held back for it."""
    try:
        held = os.open(folder, os.O_RDONLY)
    except OSError as broken:
        raise NotWritten(f"its {KIOSK}/ cannot be read ({_why(broken)})") from broken
    try:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as refused:
            if refused.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                raise Busy(
                    "another program is writing its files at this moment, wlx taskd or a wlx "
                    "hand-over, so this one left it alone") from None
        yield
    finally:
        os.close(held)


def _kiosk_written(kiosk_dir: Path, again: bool, settled_s: float, now, pictures: Path | None
                   ) -> Iterator[tuple[str, str] | None]:
    """`write_kiosk`, with the session's lock held."""
    kiosk_manifests(kiosk_dir)
    rows = _log(kiosk_dir)
    if not kiosk_closed(rows):
        raise StillOpen("it is not closed yet: its session log has no closed row")
    late = {}
    for folder in animals(kiosk_dir):
        xcon = folder / XCON_DIRNAME
        if (xcon / DONE).exists() and not again:
            continue
        files = behind(rows, folder.name, xcon)
        if files:
            late[folder.name] = files
            continue
        yield from _marker(xcon, XCON_DIRNAME, f"{folder.name}/{XCON_DIRNAME}/{DONE}",
                           settled_s=settled_s, now=now, again=again)
    shared = kiosk_dir / KIOSK
    named = f"{KIOSK}/{DONE}"
    if not (shared / DONE).exists():
        # Before anything is copied: whether a marker can be made, and the record is settled.
        _blake3(named)
        try:
            _unsettled(_listed(shared), settled_s, now)
        except OSError as broken:
            raise NotWritten(f"its {named} could not be written ({_why(broken)})") from broken
        if pictures is not None:
            yield "note", (f"Kiosk session {kiosk_dir.name}'s camera logs are being copied into its "
                           f"folder. Nothing waits for it: a session can be opened meanwhile")
        wrong = _picturelog.file(shared, pictures, rows, now)
        if wrong is not None:
            yield "warning", wrong
        yield from _marker(shared, KIOSK, named, settled_s=0.0, now=now, again=again)
    elif again:
        yield from _marker(shared, KIOSK, named, settled_s=settled_s, now=now, again=True)
    if late:
        raise Behind("the records of " + "; ".join(
            f"{name} ({', '.join(files)})" for name, files in late.items())
            + " are behind, so each waits for its next kiosk lane to make it whole")


def owed(root: Path | None) -> list[Path]:
    """The session folders under `root` that lack a file, oldest name first, found without reading
    any: what a service looks at as it starts. Each is read later, by `write`. **A kiosk session's**
    lacks one when its `kiosk/DONE` is missing, an animal's `xcon/` has no `DONE`, or a lane's
    folder no manifest."""
    if root is None or not Path(root).is_dir():
        return []
    found = [config.parent.parent for config in Path(root).glob(f"*/{XCON_DIRNAME}/{CONFIG}")
             if not ((config.parent.parent / MANIFEST).exists() and (config.parent / DONE).exists())]
    for log in Path(root).glob(f"*/{KIOSK}/{SESSION_LOG}"):
        folder = log.parent.parent
        if (not (log.parent / DONE).exists()
                or any(not (xcon / DONE).exists() for xcon in folder.glob(f"*/{XCON_DIRNAME}"))
                or any(not (config.parent.parent / MANIFEST).exists()
                       for config in folder.glob(f"*/{XCON_DIRNAME}/{CONFIG}"))):
            found.append(folder)
    return sorted(found, key=lambda folder: folder.name)


def _why(broken: BaseException) -> str:
    """An error in a person's words: a full disk's `No space left on device`, never its path and
    number."""
    said = getattr(broken, "strerror", None)
    return said if isinstance(said, str) and said else f"{type(broken).__name__}: {broken}"


def said(session_dir: Path, broken: NotWritten) -> str:
    """The whole sentence a console shows: what is wrong, what still stands, and what to do."""
    if isinstance(broken, Busy):
        return (f"Session {Path(session_dir).name} is recorded, and another program is handing it to "
                f"the data pipeline: the copying a wlx taskd before this one began, or a wlx "
                f"hand-over. This one left it alone. If it has no {KIOSK}/{DONE} after "
                f"{APART_S / 60:g} minutes, {_without_logs(session_dir)}")
    return (f"Session {Path(session_dir).name} is recorded, but the data pipeline cannot take it in "
            f"yet: {broken}. Put that right, then run wlx hand-over {session_dir}; wlx taskd also "
            f"tries again when it next starts")


def _without_logs(session_dir: Path) -> str:
    """What a person does where the pictures' disk never answers. **Before `wlx taskd` starts**: with its
    `--kiosk-pictures` it begins the same copying again, and that holds the session's lock."""
    return (f"restart the computer, and before wlx taskd is started again run this, without "
            f"--kiosk-pictures, to hand it over without the logs not yet copied: "
            f"wlx hand-over {session_dir}")


def said_behind(session_dir: Path, late: Behind) -> str:
    """The sentence a console shows for a kiosk session handed over but for the animals `late` names
    (`write_kiosk`): whose, which files, and what makes them whole."""
    return (f"Kiosk session {Path(session_dir).name} is handed to the data pipeline but for this: "
            f"{late}. Nothing is lost: the session log holds their rows. Once a record is whole, "
            f"wlx taskd hands it over itself, or run wlx hand-over {session_dir}")


# --- a closed kiosk session, by a process of its own (XC-933) ---------------------------------------

#: The kind of its sentence about records behind, which `Apart` keeps for its end.
_BEHIND = "behind"
#: What that process runs.
_APART = "import sys\nfrom wl_xcon import handoff\nraise SystemExit(handoff.apart(sys.argv[1:]))\n"


def copies(session_dir: Path) -> bool:
    """Whether a session is a kiosk's whose `kiosk/DONE` is still to come, so its camera's logs may be
    copied in first."""
    shared = Path(session_dir) / KIOSK
    return shared.is_dir() and not (shared / DONE).exists()


def _lowest() -> list[str]:
    """What runs a program at the lowest priority for the processor and, where Linux's `ionice` is
    there, for the disk."""
    nice, ionice = shutil.which("nice"), shutil.which("ionice")
    return [*((nice, "-n", "19") if nice else ()), *((ionice, "-c", "3", "-t") if ionice else ())]


class Apart:
    """**One closed kiosk session handed over by a process of its own** (`write`, as `wlx hand-over`
    runs it), at the lowest priority, so a pictures disk that is slow, or never answers, holds up
    nothing of the service's. **It is asked, never waited for** (`heard`). In a process group of its
    own: a Ctrl-C at `wlx taskd`'s terminal ends the service and not it."""

    def __init__(self, folder: Path, pictures: Path, wall_now) -> None:
        self.folder = Path(folder)
        self.began = time.monotonic()
        #: Whether the console was told that it is past its time (`APART_S`).
        self.late = False
        #: **Whether a kiosk session has ended since**, whose lanes may have made whole a record this
        #: process found behind: the folder is then looked at again once it has ended
        #: (`service.Service._apart_heard`).
        self.again = False
        #: What it said of the records it found behind, or `None`: held until it has ended, since a
        #: lane may have mended them.
        self.behind: str | None = None
        # Its sentences, in a file, which never fills and stops it as a pipe no one reads would.
        self._told = tempfile.TemporaryFile()
        self._read = 0
        try:
            self.process = subprocess.Popen(
                [*_lowest(), sys.executable, "-c", _APART, str(folder), str(pictures),
                 # The service's wall on the clock both share: the date may be set right meanwhile.
                 repr(wall_now() - time.clock_gettime(time.CLOCK_MONOTONIC))],
                stdin=subprocess.DEVNULL, stdout=self._told, start_new_session=True)
        except BaseException:
            self._told.close()
            raise

    def heard(self) -> tuple[bool, list[tuple[str, str]]]:
        """Whether it has ended, and what it has said since it was last asked, each with its kind,
        `note` or `warning`; and once, that it is past its time. What it said of records behind is
        kept in `behind`."""
        ended = self.process.poll()
        text = os.pread(self._told.fileno(), 1 << 20, self._read)
        text = text[:text.rfind(b"\n") + 1]
        self._read += len(text)
        said = []
        for kind, sentence in map(json.loads, text.splitlines()):
            if kind == _BEHIND:
                self.behind = sentence
            else:
                said.append((kind, sentence))
        if ended is not None:
            self._told.close()
            if ended:
                said.append(("warning", _said_stopped(self.folder, ended)))
        elif not self.late and time.monotonic() - self.began >= APART_S:
            self.late = True
            said.append(("warning", (
                f"Kiosk session {self.folder.name} is recorded, but the copying of its camera's logs "
                f"has not finished in {APART_S / 60:g} minutes: their disk may not be answering. Only "
                f"the data pipeline waits for it. If it never ends, {_without_logs(self.folder)}")))
        return ended is not None, said


def _said_stopped(session_dir: Path, code: int) -> str:
    return said(session_dir, NotWritten(
        f"the program copying its camera's logs stopped before it had finished ({code})"))


def apart(argv: list[str]) -> int:
    """**What `Apart` starts**: the session's folder, the pictures' folder, and the service's wall
    less this computer's running clock. One JSON line for each sentence the console is to show."""
    folder, pictures, ahead = Path(argv[0]), Path(argv[1]), float(argv[2])

    def say(kind: str, sentence: str) -> None:
        print(json.dumps([kind, sentence]), flush=True)

    try:
        for told in write(folder, pictures=pictures,
                          now=lambda: ahead + time.clock_gettime(time.CLOCK_MONOTONIC)):
            if told is not None:
                say(*told)
    except (Undeclared, StillOpen):
        pass
    except Behind as late:
        say(_BEHIND, said_behind(folder, late))
    except NotWritten as broken:
        say(broken.kind, said(folder, broken))
    return 0


def command(args) -> int:
    """`wlx hand-over FOLDER`: the files for a session the service could not write them for, or,
    with `--again`, a new `DONE` after a repair by hand. A kiosk session's folder is the one that
    holds `kiosk/`."""
    session_dir = Path(args.session).expanduser().resolve()
    kiosk = (session_dir / KIOSK).is_dir()
    markers = [session_dir / XCON_DIRNAME / DONE] if not kiosk else [
        session_dir / KIOSK / DONE, *(folder / XCON_DIRNAME / DONE for folder in animals(session_dir))]
    try:
        there = all(marker.exists() for marker in markers)
        for told in write(session_dir, again=args.again, settled_s=SETTLED_S,
                          pictures=args.kiosk_pictures):
            if told is not None:
                print(": ".join(told), file=sys.stderr)
    except Behind as broken:
        print(f"session {session_dir.name}: every other file is written, but {broken}. The "
              f"console's End said which rows each record owes", file=sys.stderr)
        return 1
    except NotWritten as broken:
        print(f"refused: session {session_dir.name}: {broken}", file=sys.stderr)
        return 1
    if there and not args.again:
        print(f"session {session_dir.name} already has "
              f"{'its files' if kiosk else 'both files'}; nothing was written. After a repair by "
              f"hand, --again writes {'each ' + DONE if kiosk else 'its ' + DONE} again")
        return 0
    if kiosk:
        print(f"kiosk session {session_dir.name} is ready for the data pipeline: a {MANIFEST} for "
              f"each animal that had a lane, each animal's {XCON_DIRNAME}/{DONE} and "
              f"{KIOSK}/{DONE} are written")
    else:
        print(f"session {session_dir.name} is ready for the data pipeline: {MANIFEST} and "
              f"{XCON_DIRNAME}/{DONE} are written")
    if kiosk and args.kiosk_pictures is None and not there:
        print("No --kiosk-pictures was given, so a kiosk/DONE written now lists no log of a camera's "
              "pictures but those already in the folder", file=sys.stderr)
    if there:
        print("If the pipeline took this session in before, it keeps what it took in then")
    return 0
