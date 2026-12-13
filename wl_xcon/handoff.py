"""**The two files that hand a session to the data pipeline** (XC-356; its design,
`docs/superpowers/specs/2026-12-13-session-manifest-design.md`): `session_manifest.yaml` at the
session folder's root, which tells wl-xpreproc's watcher that the folder is a session, and
`xcon/DONE`, which tells it that the rig's record is whole.

**The contract is wl-xpreproc's** (its `contracts/manifest.py`, `done.py` and `paths.py`), copied
here because nothing on a task PC imports it; `tests/test_handoff.py` reads theirs and fails if the
two part, and takes real sessions through their watcher and their verifier.

**The manifest is declared in the record first**: `config.json`'s `manifest` key
(`taskd.Session._fixed_config`), written as the session opens, so the file can be made again from
the record alone, by the next start or by `wlx hand-over`. A record without the key -- a kiosk's
lane, `wlx run`'s simulated sessions, a session opened before 2026-12-13 -- is handed to nobody.

**`DONE` is written once, after the record's last row, and nothing it lists changes after**: only a
closed session gets one (`closed`), and only if no file changed while it was read (`write`).

**Between sessions only, and in slices** (`write` yields between reads of `SLICE` bytes), so
`service.Service` takes a command before each. Nothing here is reached in a run. `blake3` is
imported as a `DONE` is written, never before, so a rig without it still starts and still takes a
stranded animal's return."""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from wl_xcon import record as _record
from wl_xcon.record import CONFIG, WELFARE_NOTES, XCON_DIRNAME

#: `wl_xpreproc.contracts.paths.SYSTEMS`, in its order: the systems its watcher can wait for. **Not
#: `xeyes`**, the lab's own eye tracker, until its reader is merged there.
SYSTEMS = ("syncbox", "spikeglx", "rhs", "ohdpi", "bcam")

#: Each system as the New session dialog names it, for the person ticking it.
SYSTEM_NAMES = {
    "syncbox": "sync box",
    "spikeglx": "SpikeGLX (Neuropixels)",
    "rhs": "Intan RHS (stimulation and recording)",
    "ohdpi": "OpenIris DPI eye tracker",
    "bcam": "behavior cameras",
}

#: `wl_xpreproc.contracts.paths.MANIFEST_FILENAME` and `DONE_MARKER_FILENAME`.
MANIFEST = "session_manifest.yaml"
DONE = "DONE"

#: `config.json`'s key holding the manifest as declared at the open (`taskd.Session._fixed_config`).
DECLARED = "manifest"

#: How many bytes one slice of a `DONE` reads (`write`): the most a command waits on.
SLICE = 4 << 20

#: **Files never listed by their endings** (XC-357): the XC-288 agent's SQLite file and its dated
#: snapshot, built and rebuilt after the session closes, and SQLite's own files beside them.
UNLISTED = (".sqlite", ".sqlite3", ".db", "-wal", "-shm", "-journal")


#: `wlx hand-over` refuses a record written to this recently, in seconds: beside a running service,
#: a session just closed may still be given its sync box's answer.
SETTLED_S = 60.0


class NotWritten(Exception):
    """A file was not written, in words a person can act on."""


class Undeclared(NotWritten):
    """The record declares no manifest, so the session is handed to nobody."""


class StillOpen(NotWritten):
    """The session is not closed, so its record is not whole."""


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
             expected_systems, stimulus_calibration_id: str | None) -> dict:
    """What `session_manifest.yaml` says, key for key (`wl_xpreproc.contracts.manifest`)."""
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


def declared(session_dir: Path) -> dict:
    """The manifest the record declares. `Undeclared` with none, `NotWritten` for a `config.json`
    that cannot be read."""
    path = Path(session_dir) / XCON_DIRNAME / CONFIG
    if (Path(session_dir) / "kiosk").is_dir():
        raise Undeclared("it is a kiosk's, with several animals, and the data pipeline takes one "
                         "animal to a session, so it cannot take this one in yet")
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as broken:
        raise NotWritten(f"its {CONFIG} cannot be read ({_why(broken)})") from broken
    found = config.get(DECLARED) if isinstance(config, dict) else None
    if not isinstance(found, dict):
        raise Undeclared(
            "its record declares nothing for the data pipeline: wlx run opened it, whose sessions are "
            "simulated, or a version of wlx taskd from before 2026-12-13")
    return found


def write_manifest(session_dir: Path) -> None:
    """`session_manifest.yaml`, from the record's own declaration, whole or not at all; nothing
    where it is already there."""
    session_dir = Path(session_dir)
    fields = declared(session_dir)
    try:
        if not (session_dir / MANIFEST).exists():
            _record.write_whole(session_dir, MANIFEST, _yaml(fields))
    except OSError as broken:
        raise NotWritten(f"its {MANIFEST} could not be written ({_why(broken)})") from broken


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


def _listed(xcon: Path) -> list[tuple[str, int, int]]:
    """Every file `DONE` lists, as `(path in xcon/, bytes, changed at)`, sorted: the regular files,
    but `DONE` itself, names starting with a dot (a temporary file, a desktop's own) and `UNLISTED`."""
    found = []
    for folder, folders, names in os.walk(xcon):
        folders[:] = [name for name in folders if not name.startswith(".")]
        for name in names:
            path = Path(folder) / name
            inside = path.relative_to(xcon).as_posix()
            if (name.startswith(".") or name.endswith(UNLISTED) or inside == DONE
                    or path.is_symlink() or not path.is_file()):
                continue
            stat = path.stat()
            found.append((inside, stat.st_size, stat.st_mtime_ns))
    return sorted(found)


def write(session_dir: Path, *, again: bool = False, settled_s: float = 0.0,
          now=time.time) -> Iterator[None]:
    """**Both files written, in slices**: the manifest if it is missing, then `DONE` if the session
    has closed, yielding after every `SLICE` bytes read. Nothing is written over a `DONE` already
    there unless `again`. Raises `NotWritten` with what went wrong, `Undeclared` and `StillOpen`
    among them, and then no `DONE` has been written.

    **No `DONE` for a record that changed while it was read**, or in the last `settled_s` seconds."""
    session_dir = Path(session_dir)
    write_manifest(session_dir)
    xcon = session_dir / XCON_DIRNAME
    if (xcon / DONE).exists() and not again:
        return
    if not closed(session_dir):
        raise StillOpen("it is not closed yet: its animal's return is not recorded")
    try:
        from blake3 import blake3
    except ImportError as missing:
        raise NotWritten(
            f"its {XCON_DIRNAME}/{DONE} could not be written, because this computer has no blake3 "
            f"package (python -m pip install blake3)") from missing
    try:
        before = _listed(xcon)
        if settled_s and any(now() - changed / 1e9 < settled_s for _name, _size, changed in before):
            raise NotWritten(f"its record was written to in the last {settled_s:g} s; wait a "
                             f"minute, then try again")
        rows = []
        for name, size, _changed in before:
            digest = blake3()
            with (xcon / name).open("rb") as handle:
                while block := handle.read(SLICE):
                    digest.update(block)
                    yield
            rows.append(f"  - path: {_scalar(name)}\n    bytes: {size}\n"
                        f"    blake3: {_scalar(digest.hexdigest())}\n")
        if _listed(xcon) != before:
            raise NotWritten("its record changed while it was being read")
        head = _yaml({"schema_version": 1, "system": XCON_DIRNAME,
                      "transfer_finished_at": stamp(now())})
        _record.write_whole(xcon, DONE, f"{head}files:\n{''.join(rows)}")
    except OSError as broken:
        raise NotWritten(
            f"its {XCON_DIRNAME}/{DONE} could not be written ({_why(broken)})") from broken


def owed(root: Path | None) -> list[Path]:
    """The session folders under `root` that lack either file, oldest name first, found without
    reading any: what a service looks at as it starts. Each is read later, by `write`."""
    if root is None or not Path(root).is_dir():
        return []
    return [config.parent.parent for config in sorted(Path(root).glob(f"*/{XCON_DIRNAME}/{CONFIG}"))
            if not ((config.parent.parent / MANIFEST).exists() and (config.parent / DONE).exists())]


def _why(broken: BaseException) -> str:
    """An error in a person's words: a full disk's `No space left on device`, never its path and
    number."""
    said = getattr(broken, "strerror", None)
    return said if isinstance(said, str) and said else f"{type(broken).__name__}: {broken}"


def said(session_dir: Path, broken: NotWritten) -> str:
    """The whole sentence a console shows: what is wrong, what still stands, and what to do."""
    return (f"Session {Path(session_dir).name} is recorded, but the data pipeline cannot take it in "
            f"yet: {broken}. Put that right, then run wlx hand-over {session_dir}; wlx taskd also "
            f"tries again when it next starts")


def command(args) -> int:
    """`wlx hand-over FOLDER`: the two files for a session the service could not write them for, or,
    with `--again`, a new `DONE` after a repair by hand."""
    session_dir = Path(args.session).expanduser().resolve()
    try:
        there = (session_dir / XCON_DIRNAME / DONE).exists()
        for _slice in write(session_dir, again=args.again, settled_s=SETTLED_S):
            pass
    except NotWritten as broken:
        print(f"refused: session {session_dir.name}: {broken}", file=sys.stderr)
        return 1
    if there and not args.again:
        print(f"session {session_dir.name} already has both files; nothing was written. After a "
              f"repair by hand, --again writes its {DONE} again")
        return 0
    print(f"session {session_dir.name} is ready for the data pipeline: {MANIFEST} and "
          f"{XCON_DIRNAME}/{DONE} are written")
    if there:
        print("If the pipeline took this session in before, it keeps what it took in then")
    return 0
