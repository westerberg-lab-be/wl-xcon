"""**Standing assignments**: each animal's kiosk task, plan, stage and settings, and the pre-flight
items a person acknowledged for it (the kiosk design `docs/superpowers/specs/2026-12-06-kiosk-several-
animals-design.md` §5.1, approved 2026-12-06; its plan's Task 3).

**Where it is kept.** `subjects/<animal>/kiosk.json`, beside the animal's `bounds.py` (`path`), in
a shape chosen to move to wl.works later:

    {"schema": 1, "animal": "<id>", "current": {...}, "history": [...]}

`current` is the assignment as it stands (`recorded`'s map: `task`, `plan`, `start_block`,
`values`, `trials`, `acknowledged`, `approved_by`, `approved_at`, `version`), and `history` one row per
change (`Change`): when, who, the version it left, and each changed field's `was` and `now`, as the
file holds them (an actor as `actor.to_map`'s map, the acknowledged items as a list). The file is
written whole to a temporary file beside it and renamed over it, so a crash leaves the old one.

**Only a person changes it** (`_person`): a typed name (`Box`, not empty) or a wl.works member.
The rig itself (`System`) is refused, as is anything that is not an actor. A proposal (`propose`)
is a new version, unapproved and acknowledging nothing; approving it (`approve`) keeps its version
and records the pre-flight items a person acknowledged, by name, with who and when. **This module
only stores the acknowledgement**: what it opens is `preflight.gate`'s rule, asked at a lane's
open with `acknowledged` (the plan's Task 8, after the PI's welfare review, Task 6). Nothing here
judges a value against the animal's bounds; a lane's `Session` does that as it does at a rig.

**The settings are stored as a run's values are** (`RunSpec.values`): a map of each setting's name
to its value, in the task's own units, a reward in mL among them. JSON-normalized as written (a
tuple becomes a list), and refused where JSON cannot hold it exactly (`nan`, `inf`).

**And a plain run's length** (`trials`, XC-639; the kiosk plan's Task 9): the trials a lane whose
assignment names no plan plays, as a console's start gives a rig's run its trials (`RunSpec.trials`;
the PI, 2026-11-07: every task number is a console setting). A whole number from 1, and
`PLAIN_TRIALS` until a person sets one, an engineering default: so many that only the session's end
or the lane's own stops end the run. A planned run's lengths are its plan's.

**A file that cannot be read is refused** (`Torn`), naming its path: never read as no assignment,
so a lane cannot open from nothing, and never written over, so what was there can be mended by
hand.

**Carrying over** (`carried`): a lane goes on where the animal's last kiosk session left it, read
with `taskd.went_on` as a resumed run is, while the assignment is the one that record ran under;
from the assignment as it now stands otherwise. Approving again changes no task, stage or setting,
so it carries; a proposal is a new version, so it does not -- **unless its lane took it mid-session**:
a kiosk lane whose settings alone were edited records the new version in its `config.json` as it
takes them (`kiosk.Kiosk.route`; the kiosk plan's Task 9), so its next session carries on from it.

Standard library only but for the rig's own `actor`, `animals`, `link` (the wire's bound on a
trial count), `record`, `resume` and `taskd`. It runs at the console's request and at a lane's open,
never in a trial's frames.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from wl_xcon import actor as actors
from wl_xcon import resume
from wl_xcon.actor import Actor, Box, Member
from wl_xcon.animals import is_id
from wl_xcon.link import TRIALS_LIMIT
from wl_xcon import record as _record
from wl_xcon.record import CONFIG, CONTROLS, RUNS, XCON_DIRNAME

if TYPE_CHECKING:
    from wl_xcon.task import Task
    from wl_xcon.taskd import _WentOn

#: The file's schema, written as `schema`; any other is refused (`Torn`).
SCHEMA = 1
#: The file's name, in the animal's folder beside `bounds.py`.
FILE = "kiosk.json"
#: **The key a kiosk record's `config.json` holds its animal's assignment under**, as it stood, in
#: `recorded`'s form: what `carried` compares with the assignment now. The plan's Task 14 writes it.
CONFIG_KEY = "assignment"
#: **The kiosk session's shared folder**, `<session_id>/kiosk/` (the design §5.7; the plan's Call
#: 6): what tells a kiosk session's folder from a rig's, whose record is `<session_id>/xcon/`.
KIOSK_DIRNAME = "kiosk"
#: What a proposal may set: the task file, the plan, the stage it starts at, the settings, and a plain
#: run's length.
FIELDS = ("task", "plan", "start_block", "values", "trials")
#: **A plain run's length until a person sets one** (XC-639): engineering default, unmeasured, and a
#: console setting (`trials`), so many trials that only the session's end or the lane's own stops
#: (the kiosk plan's Task 9) end its run.
PLAIN_TRIALS = 100_000
#: What says where a lane goes, and so whether a record ran under the assignment (`carried`).
_CARRIES = ("version", *FIELDS)
#: `current`'s keys, in the order `recorded` gives them.
_CURRENT = (*FIELDS, "acknowledged", "approved_by", "approved_at", "version")
#: The fields as they stand before an animal's first proposal, so its row names each one it sets.
_NOTHING = {"task": None, "plan": None, "start_block": None, "values": None, "trials": None,
            "acknowledged": [], "approved_by": None, "approved_at": None}


class Refused(ValueError):
    """A change or a question this module will not take: its message is a sentence for the page."""


class Torn(ValueError):
    """**A file that cannot be read as what it should be**, an assignment or a kiosk record: its
    message names its path. Never read as no assignment, or as nothing to carry."""


@dataclass(frozen=True, slots=True)
class Assignment:
    """**An animal's standing assignment** as it stands: its task file (one file name ending
    `.py`, as a rig's start names one), the plan it plays and the stage it starts at (`None`, the
    plain run or the first stage), its settings, the pre-flight items acknowledged at its approval,
    who approved it and when (`None` until a person does), its version, from 1, one more at each
    proposal, and a plain run's length (`trials`; the module docstring)."""

    animal: str
    task: str
    plan: str | None
    start_block: str | None
    values: dict
    acknowledged: tuple[str, ...]
    approved_by: Actor | None
    approved_at: str | None
    version: int
    trials: int = PLAIN_TRIALS

    @property
    def approved(self) -> bool:
        """Whether a person approved it as it stands."""
        return self.approved_by is not None and self.approved_at is not None


@dataclass(frozen=True, slots=True)
class Change:
    """**One row of an assignment's history**: when (ISO 8601, with the host's zone), who, the
    version it left, and each field it changed, by name, as `{"was": ..., "now": ...}` in the
    file's form."""

    at: str
    by: Actor
    version: int
    what: dict


def path(subjects: Path, animal: str) -> Path:
    """`subjects/<animal>/kiosk.json`. `animal` is an animal ID (`animals.is_id`), refused
    otherwise, so no path is built from anything else."""
    if not isinstance(animal, str) or not is_id(animal):
        raise Refused(f"{animal!r} is not an animal ID: 1 to 8 lowercase letters or digits")
    return Path(subjects) / animal / FILE


def recorded(assignment: Assignment) -> dict:
    """**The assignment as the file's `current` holds it**, and as a kiosk record's `config.json`
    holds it under `CONFIG_KEY`."""
    return {
        "task": assignment.task,
        "plan": assignment.plan,
        "start_block": assignment.start_block,
        "values": assignment.values,
        "trials": assignment.trials,
        "acknowledged": list(assignment.acknowledged),
        "approved_by": actors.to_map_or_none(assignment.approved_by),
        "approved_at": assignment.approved_at,
        "version": assignment.version,
    }


def from_record(data: object, animal: str) -> Assignment:
    """**The assignment a kiosk record's `config.json` holds** (`recorded`; under `CONFIG_KEY`), as
    `animal`'s: what a lane rebuilt after a restart runs, never the file's as it now stands (the
    PI, 2026-12-07, asked in the UI: "a rebuilt lane keeps the assignment it was running"). Raises
    `ValueError` for one that is not an assignment."""
    try:
        return _assignment(data, animal)
    except (KeyError, TypeError, actors.NotAnActor) as why:
        raise ValueError(f"it is not an assignment ({why})") from why


def load(subjects: Path, animal: str) -> Assignment | None:
    """The animal's assignment as it stands, or `None` where it has none. `Torn` for a file that
    cannot be read."""
    read = _read(path(subjects, animal), animal)
    return None if read is None else read[0]


def history(subjects: Path, animal: str) -> list[Change]:
    """Each change to the animal's assignment, oldest first; empty where it has none. `Torn` for
    a file that cannot be read."""
    read = _read(path(subjects, animal), animal)
    return [] if read is None else list(read[1])


def propose(subjects: Path, animal: str, fields: Mapping, by: Actor, *,
            clock: Callable[[], float] = time.time) -> Assignment:
    """**A new version of the animal's assignment, unapproved**, and one history row: `fields`, a
    map of some of `FIELDS`, over the assignment as it stands (an animal's first names its
    `task`). Its acknowledgements and approval are cleared: they were another version's. Refused:
    anyone but a person, a field that is not one of `FIELDS` or not of its kind, a stage without a
    plan, an animal with no folder under `subjects`, and a proposal that changes nothing."""
    file, read, was, now = _proposal(subjects, animal, fields, by)
    return _write(file, animal, read, was, now, by, clock)


def proposed(subjects: Path, animal: str, fields: Mapping, by: Actor) -> Assignment:
    """**What `propose` would write, written nowhere**: the new version, refused as `propose` refuses
    it, so a caller may judge it before it is proposed (a kiosk lane's edit, `kiosk.Kiosk.route`)."""
    _, _, _, now = _proposal(subjects, animal, fields, by)
    return _assignment(now, animal)


def _proposal(subjects: Path, animal: str, fields: Mapping, by: Actor) -> tuple:
    """`propose`'s file, what it read, the assignment as it was and as it would be; `Refused` as
    `propose` says."""
    _person(by)
    file = path(subjects, animal)
    if not file.parent.is_dir():
        raise Refused(f"there is no animal {animal!r}: {file.parent} does not exist")
    read = _read(file, animal)
    if not isinstance(fields, Mapping):
        raise Refused("a proposal is a map of the fields it sets")
    unknown = sorted(str(name) for name in fields if name not in FIELDS)
    if unknown:
        raise Refused(f"an assignment has no field {', '.join(unknown)}; it holds "
                      f"{', '.join(FIELDS)}")
    was = _NOTHING if read is None else recorded(read[0])
    merged = {name: was[name] for name in FIELDS}
    if read is None:
        merged["values"], merged["trials"] = {}, PLAIN_TRIALS
    merged.update(fields)
    _fields(merged)
    merged["values"] = _settings(merged["values"])
    if read is not None and all(merged[name] == was[name] for name in FIELDS):
        raise Refused(f"the proposal changes nothing: {animal}'s assignment is version "
                      f"{read[0].version} as proposed")
    now = {**merged, "acknowledged": [], "approved_by": None, "approved_at": None,
           "version": 1 if read is None else read[0].version + 1}
    return file, read, was, now


def approve(subjects: Path, animal: str, acknowledged: Collection[str], by: Actor, *,
            clock: Callable[[], float] = time.time) -> Assignment:
    """**A person approves the assignment as it stands**, acknowledging the pre-flight items
    `acknowledged` names, in the order given, once each: who and the time are kept with them, and
    one history row. Its version is kept. Refused: anyone but a person, an animal with no
    assignment, and an `acknowledged` that is a bare string (whose `in` is a substring test, as
    `preflight.gate` refuses one) or holds anything but a name."""
    _person(by)
    file = path(subjects, animal)
    if isinstance(acknowledged, (str, bytes)) or not isinstance(acknowledged, Collection):
        raise Refused("the acknowledged items are a collection of pre-flight item names, not one "
                      "string, which would match any item whose name it merely contains")
    names = []
    for name in acknowledged:
        if not isinstance(name, str) or not name.strip() or len(name) > actors.TEXT_LIMIT:
            raise Refused(f"an acknowledged item is a pre-flight item's name, and {name!r} is "
                          f"not one")
        if name not in names:
            names.append(name)
    read = _read(file, animal)
    if read is None:
        raise Refused(f"{animal} has no assignment to approve; propose one first")
    was = recorded(read[0])
    now = {**was, "acknowledged": names, "approved_by": actors.to_map(by),
           "approved_at": _stamp(clock)}
    return _write(file, animal, read, was, now, by, clock, at=now["approved_at"])


def carried(root: Path, animal: str, assignment: Assignment, task: "Task", *,
            seen: dict | None = None, write: bool = True) -> "_WentOn | None":
    """**Where the animal's lane goes on** (the design §5.1, "Carrying over"): its last kiosk
    record -- `<session_id>/<animal>/xcon/` beside a `<session_id>/kiosk/`, the session folders
    under `root` newest name first, the first in which the animal ran a run -- read with
    `taskd.went_on`, where that record's `config.json` holds this assignment (`CONFIG_KEY`: the
    same version, task, plan, stage and settings); `None` where it holds another, since the
    assignment changed, or where there is none. A rig's record (`<session_id>/xcon/`) is never a
    kiosk session's. **A last record that cannot be read is `Torn`**, naming its folder: never
    passed over for an older one, and never read as nothing to carry; the lane's open decides. A
    line of its `trials.jsonl` that is not a row, its last included, is read past
    (`resume.lane_rows`; the Task 8 ruling as revised, 2026-12-08), and is no `Torn`.
    `seen`, when given, is told the record read (`record`), how many of its trial lines were read
    past (`passed`, `resume.Rows`) and whether its last was one (`torn_last`), for the lane's open to
    say (the Task 14 re-review's R2).

    **A record its disk refused rows of is read whole** (the kiosk plan's Task 15b; the PI,
    2026-12-09: "Keep going, rebuild later"): the rows that session's log carried for it and its
    files never took (`record.behind`) are written to them first, in order, each once
    (`record.mend`) -- how a closed session's lane record is made whole -- and those its files still
    refuse are read after the files' own rows, so the stage carried is the record's as it was
    written, never what the disk happened to take. **With `write` false nothing is written**: the
    rows owed are read after the files' own, as those a file refuses are (the kiosk page's preview of
    a lane's pre-flight, `kiosk.Kiosk._preview`; the Task 18 re-review, R3)."""
    from wl_xcon.taskd import went_on

    if assignment.animal != animal:
        raise Refused(f"the assignment given is {assignment.animal}'s, not {animal}'s")
    try:
        folders = sorted((folder for folder in Path(root).iterdir() if folder.is_dir()),
                         key=lambda folder: folder.name, reverse=True)
    except FileNotFoundError:
        return None
    for folder in folders:
        directory = folder / animal / XCON_DIRNAME
        if not (folder / KIOSK_DIRNAME).is_dir() or not directory.is_dir():
            continue
        owed = _mended(folder, animal, seen, write)
        if not (directory / CONFIG).is_file() and CONFIG not in owed:
            continue
        try:
            config = json.loads(owed[CONFIG][-1] if CONFIG in owed
                                else (directory / CONFIG).read_text(encoding="utf-8"))
            if not isinstance(config, dict) or config.get("subject") != animal:
                raise ValueError(f"its config.json is not {animal}'s")
            # **Its trial lines read as the lane's resume reads them** (`resume.lane_rows`; the
            # Task 14 review's I1), a torn line read past, its *last* too -- half a row a process
            # stopped in, which no resume ended because the animal never came back before the
            # session closed (the controller's Task 8 ruling as revised, 2026-12-08: its stage
            # follows its record, not whether it came back), said to the lane's open (`seen`).
            lines = resume.lane_rows(directory, "trials.jsonl", owed)
            if seen is not None:
                seen.update(record=directory, passed=lines.passed, torn_last=lines.torn_last)
            last = resume._last(folder.name, _rows(directory, RUNS, owed), lines.rows,
                                _rows(directory, "parameter_changes.jsonl", owed),
                                _rows(directory, CONTROLS, owed))
        except (OSError, ValueError, KeyError, TypeError, resume.Unresumable) as why:
            raise Torn(f"{directory} cannot be read for where {animal} left off ({why})") from why
        if last is None:
            continue
        held = config.get(CONFIG_KEY)
        if not isinstance(held, dict) or any(
                held.get(name) != value for name, value in recorded(assignment).items()
                if name in _CARRIES):
            return None
        try:
            return went_on(task, last)
        except (KeyError, TypeError, ValueError) as why:
            raise Torn(f"{directory} cannot be read for where {animal} left off ({why})") from why
    return None


def _rows(directory: Path, name: str, owed: Mapping[str, list[str]] | None = None) -> list[dict]:
    """A record's rows, one per line, then those `owed` gives it, which its file does not hold
    (`_mended`); none where the file is not there."""
    file = directory / name
    rows = [json.loads(line) for line in (owed or {}).get(name, ())]
    if file.exists():
        rows = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()
                if line.strip()] + rows
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"its {name} holds a line that is not a row")
    return rows


def _mended(folder: Path, animal: str, seen: dict | None = None,
            write: bool = True) -> dict[str, list[str]]:
    """**`animal`'s lane record in kiosk session `folder`, made whole from that session's log** (the
    kiosk plan's Task 15b): the rows the log carried for it (`record.behind`) written to its files,
    in order, each once (`record.mend`); and, by file, those its files still refuse, for the reader
    to read after their own rows. Nothing where the log holds none, or cannot be read."""
    log = folder / KIOSK_DIRNAME / "session.jsonl"
    rows: list = []
    try:
        with log.open("rb") as lines:
            for line in lines:
                # Only the rows that can name a file's rows or its clearing are parsed (the Task
                # 15b review's M4): a day's log is read at each lane's open.
                if b'"lane_row"' not in line and b'"fault_cleared"' not in line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return {}
    owed = _record.behind(rows, animal)
    if not owed:
        return {}
    if not write:
        # What each file does not hold, read and never written.
        left: dict[str, list[str]] = {}
        for name, lines in owed.items():
            try:
                kept = (lines[-1:] if name in _record.WHOLE
                        else _record.unwritten(folder / animal / XCON_DIRNAME / name, lines)[0])
            except OSError:
                kept = list(lines)
            if kept:
                left[name] = kept
        return left
    written: dict[str, int] = {}
    left = _record.mend(folder / animal / XCON_DIRNAME, owed, written)
    if written and seen is not None:
        # The lane's open records it in its own session's log (`Kiosk._said_mended`; the Task 15b
        # review, I2): which session, which files, how many rows.
        seen.setdefault("mended", []).append({"session": folder.name, "files": written})
    return left


def _person(by: object) -> None:
    """Only a person changes an assignment: a typed name, not empty, or a wl.works member."""
    if isinstance(by, Box) and by.name.strip():
        return
    if isinstance(by, Member):
        return
    if isinstance(by, actors.System):
        who = f"the rig itself ({by}) is not one"
    elif isinstance(by, Box):
        who = "a box name with nothing typed names nobody"
    else:
        who = f"a {type(by).__name__} is not an actor"
    raise Refused(f"only a person changes an assignment, by name: {who}")


def _fields(fields: dict) -> None:
    task, plan, start_block, values, trials = (fields[name] for name in FIELDS)
    if (not isinstance(task, str) or not task.endswith(".py") or "/" in task or "\\" in task
            or task.startswith(".") or len(task) > actors.TEXT_LIMIT):
        raise Refused(f"an assignment's task is one task file's name ending .py, and {task!r} "
                      f"is not one")
    for name, value in (("plan", plan), ("start_block", start_block)):
        if value is not None and (not isinstance(value, str) or not value.strip()
                                  or len(value) > actors.TEXT_LIMIT):
            raise Refused(f"an assignment's {name} is a name or none, and {value!r} is not one")
    if start_block is not None and plan is None:
        raise Refused("an assignment's stage is a stage of its plan, and it names no plan")
    if not isinstance(values, dict) or not all(isinstance(name, str) for name in values):
        raise Refused("an assignment's settings are a map of each setting's name to its value")
    if not isinstance(trials, int) or isinstance(trials, bool) or not 1 <= trials <= TRIALS_LIMIT:
        raise Refused(f"an assignment's plain run is a whole number of trials from 1 to "
                      f"{TRIALS_LIMIT}, and {trials!r} is not one")


def _settings(values: dict) -> dict:
    """The settings as JSON holds them, refused where it cannot hold them exactly."""
    try:
        return json.loads(json.dumps(values, allow_nan=False))
    except (TypeError, ValueError) as why:
        raise Refused(f"an assignment's settings must be numbers, text, true, false, null, lists "
                      f"and maps of them, each number finite ({why})") from why


def _stamp(clock: Callable[[], float]) -> str:
    """The wall time `clock` reads, as ISO 8601 with the host's zone, to the second."""
    return datetime.fromtimestamp(clock()).astimezone().isoformat(timespec="seconds")


def _write(file: Path, animal: str, read, was: dict, now: dict, by: Actor,
           clock: Callable[[], float], at: str | None = None) -> Assignment:
    """`now` as the file's `current`, with one history row naming each field that changed from
    `was`, written whole to a temporary file beside it and renamed over it."""
    rows = [] if read is None else [_change_map(row) for row in read[1]]
    rows.append({"at": at if at is not None else _stamp(clock), "by": actors.to_map(by),
                 "version": now["version"],
                 "what": {name: {"was": was[name], "now": now[name]} for name in _CURRENT
                          if name != "version" and was[name] != now[name]}})
    text = json.dumps({"schema": SCHEMA, "animal": animal, "current": now, "history": rows},
                      indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    handle, temporary = tempfile.mkstemp(dir=file.parent, prefix=f".{FILE}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, file)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return _assignment(now, animal)


def _change_map(change: Change) -> dict:
    return {"at": change.at, "by": actors.to_map(change.by), "version": change.version,
            "what": change.what}


def _read(file: Path, animal: str) -> tuple[Assignment, tuple[Change, ...]] | None:
    """The file's assignment and history, or `None` where there is no file; `Torn`, naming it,
    for one that cannot be read as an assignment of `animal`."""
    try:
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as why:
        raise _torn(file, why) from why
    try:
        data = json.loads(text)
        if not isinstance(data, dict) or set(data) != {"schema", "animal", "current", "history"}:
            raise ValueError("it is not an assignment file: schema, animal, current and history")
        if data["schema"] != SCHEMA:
            raise ValueError(f"its schema is {data['schema']!r}, and this rig reads {SCHEMA}")
        if data["animal"] != animal:
            raise ValueError(f"it is {data['animal']!r}'s, in {animal}'s folder")
        current = _assignment(data["current"], animal)
        if not isinstance(data["history"], list) or not data["history"]:
            raise ValueError("its history is not a list of its changes")
        rows = tuple(_change(row) for row in data["history"])
        if rows[-1].version != current.version:
            raise ValueError("its last change is not to the version it holds")
    except (ValueError, KeyError, TypeError, actors.NotAnActor) as why:
        raise _torn(file, why) from why
    return current, rows


def _torn(file: Path, why: Exception) -> Torn:
    return Torn(f"{file} cannot be read as an assignment ({why}); it was not read as no "
                f"assignment, and nothing was written over it: mend or remove it by hand")


def _assignment(data: object, animal: str) -> Assignment:
    if not isinstance(data, dict) or set(data) != set(_CURRENT):
        raise ValueError(f"its current assignment is not {', '.join(_CURRENT)}")
    _fields(data)
    acknowledged, version = data["acknowledged"], data["version"]
    if not isinstance(acknowledged, list) or not all(isinstance(name, str)
                                                     for name in acknowledged):
        raise ValueError("its acknowledged items are not a list of names")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ValueError("its version is not a whole number from 1")
    approved_at = data["approved_at"]
    if approved_at is not None and not isinstance(approved_at, str):
        raise ValueError("its approval's time is not text")
    _finite(data["values"])
    return Assignment(
        animal=animal, task=data["task"], plan=data["plan"], start_block=data["start_block"],
        values=data["values"], trials=data["trials"], acknowledged=tuple(acknowledged),
        approved_by=None if data["approved_by"] is None else actors.from_map(data["approved_by"]),
        approved_at=approved_at, version=version)


def _finite(value: object) -> None:
    """`json.loads` reads `NaN` and `Infinity`; the file never holds them."""
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("its settings hold a number that is not finite")
    if isinstance(value, dict):
        for item in value.values():
            _finite(item)
    elif isinstance(value, list):
        for item in value:
            _finite(item)


def _change(data: object) -> Change:
    if not isinstance(data, dict) or set(data) != {"at", "by", "version", "what"}:
        raise ValueError("a history row is not at, by, version and what")
    if not isinstance(data["at"], str) or not isinstance(data["what"], dict):
        raise ValueError("a history row's time or changes are not what it writes")
    version = data["version"]
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ValueError("a history row's version is not a whole number from 1")
    return Change(at=data["at"], by=actors.from_map(data["by"]), version=version,
                  what=data["what"])
