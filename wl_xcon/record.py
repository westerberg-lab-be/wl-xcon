"""The session record on disk.

Written into `<root>/<YYYY-MM-DD_NN>/xcon/`, which `wl-preproc`'s frozen
path contract already reserves for us by name -- **deliberately outside `SYSTEMS`**,
because a member needs a `DONE` marker, an `AcquisitionSystem` row and a timebase
extractor, and *"an experiment controller's log carries no barcode and needs no
alignment."* Our alignment comes entirely from the codes we strobe. A `DONE` here is not a
member's: it is the rig's record saying it is whole, which the session's manifest tells the
pipeline to wait for (`handoff.py`, XC-356), written after the session has closed and never by
this module.

**Streamed, never accumulated.** A crash loses the tail, not the day -- the lesson
`wl-sync` learned when its own recorder held a whole session in memory and a crash
took all of it. That rules out writing Parquet as we go, since a Parquet file is only
valid once closed: JSONL is the durable record and the columnar table is derived from
it at session close, where a crash costs a conversion rather than a session.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from wl_xcon import actor as actors
from wl_xcon.actor import Actor

if TYPE_CHECKING:
    # For the annotation only: `levels` imports the simulator (for `Tally`), which a
    # record has no use for at run time, and `trial` needs only `as_record`.
    from wl_xcon.levels import Position

#: The session's folder: `wl_xsavefile.contracts.paths.XCON_DIRNAME`, copied rather than
#: imported, because nothing on a task PC imports `wl-preproc`. It was `expcontroller`
#: until 2026-09-28, when the package became wl-xcon (PI) and wl-preproc renamed its
#: constant first. `tests/test_record.py` reads theirs and fails if the two drift.
XCON_DIRNAME = "xcon"

#: How many refusal rows one session writes before it stops writing them (PI,
#: 2026-09-19), across all of its runs (b3a).
#:
#: **A bound on an untrusted peer's reach into the record, and on the write load
#: between trials.** `taskd.Session._command` records a row for every refused
#: welfare-bounded write, and nothing about that is rate-limited by a human: a
#: console looping on a rejected volume produces one per packet, each one a file
#: open, an encode and a flush -- in the inter-trial interval, where the session has
#: work to do. Unbounded, the file grows with the peer and so does the work.
#:
#: **Deliberately equal to `link.REFUSAL_HISTORY`**, and a test in `test_record.py`
#: keeps them equal. Two constants rather than an import because the durable record
#: must not depend on the console link -- the console is a view, never a source --
#: but a session that keeps fifty refusals in memory and a different number on disk
#: is two policies nobody chose.
#:
#: **The file keeps the oldest rows; the in-memory feeds keep the newest.** That is
#: the decision, not an oversight. A console answers "what is happening now". A
#: record answers "what happened", and a flood is a fault or a misbehaving console
#: while a genuine mistake appears early, when a person is typing -- so the last
#: fifty of a thousand would be exactly the rows no human wrote.
REFUSAL_LOG_LIMIT = 50

#: Operator acts on a welfare input that is not a parameter and not a refusal (PI,
#: 2026-09-20). One row per act, in the session directory.
#:
#: **Why its own file rather than one of the two beside it.** A row of
#: `parameter_changes.jsonl` that strobed `PARAM_CHANGED` (`STROBED`) carries a `sequence`
#: whose entire purpose is to join it to a `PARAM_CHANGE` escape on the recording clock -- and
#: the out-of-cage marks are
#: deliberately *not* event-coded (PI, 2026-09-20, closing S8 open item 8), so such a
#: row would look alignable and be nothing of the kind. `refusals.jsonl` is for writes
#: that did **not** happen, is capped at `REFUSAL_LOG_LIMIT` against a flooding
#: console peer, and drops its newest rows; a confirmed or amended departure happened,
#: is one per session, and must not be droppable.
WELFARE_NOTES = "welfare_notes.jsonl"

#: A console's controls, one row each (P4d-2b spec §5.1: "every one is written to
#: the session record with who sent it and when"): a stop, a pause, a resume, a
#: mark's stamp and its note, a schedule, a cancellation, a scheduled stop firing, and
#: a manual reward given while paused, with its mL (PI, 2026-09-28).
#:
#: **Its own file**, for `WELFARE_NOTES`' reason: a strobed row of `parameter_changes.jsonl`
#: carries a `sequence` for joining to a `PARAM_CHANGED` code, and these join to their
#: own codes (`PAUSE`, `RESUME`, `OPERATOR_MARK`, `MANUAL_REWARD`, `HEAD_RELEASED`) by
#: each row's `event_code`, the number its act strobed, or `null` when it strobed nothing
#: (wl-preproc's ask, approved by the PI 2026-10-18, XC-321 ask 1; the join was "by
#: order and instant" until then, which fails when an allocation lacks a code or a
#: resumed session comes back on another). A row written before that lacks the key,
#: which a reader takes as unknown.
#: **Uncapped**, unlike `refusals.jsonl`: each row is something that happened, made
#: by whoever can reach the session's link -- this machine alone, since `ZmqLink`
#: binds loopback only by default: the box's own page through `wlx serve`, or `wlx
#: console`. Marks are bounded besides at one per frame (`link.ZmqLink.mark_signal`).
#: **`wlx run --link-allow-remote` removes that premise**: any host that can reach
#: the REP port can then pause and resume the session, give manual rewards while it
#: is paused, schedule, cancel and stop, each a row here, as fast as it can send them,
#: and nothing caps this file against it.
#: **A clear, a drumming switch and a training switch are written to the change log too**
#: (engine build C3's spec §8; XC-363): each a row of its own kind there (`KINDS`), without a
#: `sequence`, since it strobes nothing, and each still written here exactly as engine build C2a
#: writes it, until wl-preproc reads and times the change log's rows (XC-442; the C3 ask in
#: `docs/pending-wl-preproc-amendments.md`).
CONTROLS = "controls.jsonl"

#: **The change log's kinds** (`parameter_changes.jsonl`; XC-288 §3.4, engine build C3's spec
#: §8), one row for each setting an act moves (`SessionRecord.change`): a person's value (`set`),
#: a setting handed back (`hand_back`), a draw's numbers changed live (`range`), each setting a
#: revert restores (`revert`), and a clear, a drumming switch and a training switch (`clear`,
#: `drum`, `training`), which `CONTROLS` keeps as well. A row written before engine build C3 has
#: no `kind`, and is a `set`, the only kind there was (`resume._read`). **Since the pop-out search
#: build (2026-11-07), a confirmed progression's two** (`task.ByCriterion.confirm`; wl-preproc's
#: answer of that day): the rig's suggestion of a move (`suggested`: `name` `"block"`, `was` the
#: open stage and `now` the stage suggested, `by` none, and its `move`, `block`, `bar` --
#: `{"correct", "of"}` -- and `at_hardest`), and a person's hold of one (`declined`: `was` and
#: `now` the stage it stays in, and the `suggestion` it answers, the suggested row's `change`); a
#: confirmation is the `next_block` or `back_block` row of `CONTROLS`, naming that `suggestion`.
#: **Since the console settings build (2026-11-17), a person's form** (`form`: a timing setting
#: switched to drawn on its card, `now` its draw every field, its `shape` beside; XC-513, the ask in
#: `docs/pending-wl-preproc-amendments.md`), and **the training switch** (`shaping`, which the
#: build's Task 10 writes: `name` `"shaping"`, `was` and `now` its positions, `meaning` null, no
#: `sequence`). **Since the console interface rework (2026-11-19), a change withdrawn while it
#: waited** (`withdrawn`, which `taskd.Session._withdraw` writes; XC-529, the ask in
#: `docs/pending-wl-preproc-amendments.md`): one row for each setting the withdrawn act covered,
#: sharing one fresh `change` id taken as it is withdrawn, `was` and `now` equal -- what the setting
#: held and holds, null where a draw, a staircase, a pool or the conditions give it -- `meaning`
#: null, no `sequence`, `event_code` null, and its own `cid` (the page's id for the Apply taken
#: back), `withdrawn` (`{"kind", "now"}`: the row it would have been) and `staged_by` (who sent it,
#: an actor map or null). **Appended only**: a reader keys on the
#: names, and `STROBED` names its kinds.
KINDS = ("set", "hand_back", "range", "revert", "clear", "drum", "training", "suggested",
         "declined", "form", "shaping", "withdrawn")

#: **The kinds that strobe `PARAM_CHANGED`**, once for each row, and so carry its `sequence`, which
#: joins the n-th such row to the n-th such code (XC-288 §3.4), **by name** (it was the first four
#: `KINDS` by place until `form`, appended after `declined`, strobed too; XC-513): a person's
#: value, a hand-back, a live range, a revert's rows and a person's form. A clear, a switch, a
#: suggestion, a hold, the training switch and a withdrawal strobe nothing.
STROBED = ("set", "hand_back", "range", "revert", "form")

#: One row when each run starts and one when it ends (P4d-2b spec §6.3), joined by
#: `run`: the task, the allocation and their versions, the values and the bounded values
#: it started with, the pre-flight with who acknowledged each unknown item, which wl-xcon
#: ran it (`software`; XC-340), and who started it; then when it ended, why, and how many
#: trials it ran. **No `unplanned`** since 2026-10-01: the start row carried `unplanned: true` on every run until the PI
#: retired the unplanned run (P4d-2b spec §4.0); wl-preproc reads no such field (its
#: `main`, `b0f8b52`, read 2026-10-01).
#:
#: **`strobed` means the allocation's own codes and nothing else**: on the start row,
#: whether its `RUN_START` (4135) went out; on the end row, whether its `RUN_END` (4136)
#: did. wl-preproc's run escape opens every run, and its `RUN_END` marker closes every
#: run that ends by design, whatever `strobed` says (XC-205), so a completed run on an
#: allocation without 4135/4136 records `strobed: false` and is still framed.
#:
#: **Two rows, not the spec's one** (the b3a-1 plan, decision 4), so a run's start, and
#: the acknowledgements it started on, are on disk before its first trial: a process
#: that dies mid-run leaves the start row, and the missing end row is the signal, as a
#: missing `returned` row is for the out-of-cage interval.
RUNS = "runs.jsonl"

#: Each trial's position, written as the trial starts (XC-026 spec §8a item 1): at the
#: boundary, after its words are computed and before its first strobe, never in a frame.
#: A trial that dies mid-trial has strobed its number and has no `trials.jsonl` line,
#: so a resume takes every number from here and never issues one twice in a recording.
TRIAL_STARTS = "trial_starts.jsonl"

#: The warnings a session accepted (engine spec §19.3: "Accepted once per session, at open,
#: recorded"): one row each, when it was accepted, by whom, how -- at the open (`open`), at a
#: run's start (`start`), by `wlx run --accept-warnings`, or as it happened: a live value
#: outside its declared range (`set`) and a pause the allocation cannot mark (`pause`), since
#: XC-352's D2 and D5 -- in which run, and in what kind of session. Its sentence is `detail`,
#: as a load-time finding's is. Uncapped: a row is a person's act, at most one per warning per
#: session.
ACCEPTED_WARNINGS = "warnings.jsonl"

#: **A gap row's `kind`** in `trials.jsonl` (the kiosk design §5.7; its plan's Task 14): the one row
#: of that file that is not a trial. A trial's line carries no `kind`, and a reader takes a row with
#: none as a trial (`kiosk._counted`, `taskd._stage_lines`, `resume.read`); one whose `kind` is
#: this is a kiosk lane's break, never a trial, and carries no `index`, `run` or `trial_number`.
GAP = "gap"

#: **An interlude line's `interlude`** in `trials.jsonl` (`SessionRecord.trial`; the eye-calibration
#: block's design §9 and its plan's Call 9): a trial of a rerun of the calibration dots, stepped
#: aside into in the middle of another task's run. It is a trial, with no `kind`, so its fluid is
#: counted back (`resume.read`); it is no trial of the run's own, so the readers that count those
#: pass over it (`taskd._played`).
INTERLUDE = "eye_calibration"

#: **What a line of a session that is no kiosk lane leaves out**: `trial`'s four lane keys
#: (`trial_in_animal`, `identity_source`, `asserted_by`, `lab_day`) default to it, and a line given
#: none of them carries none, so a rig's line keeps its shape.
_NO_LANE = object()

#: **A kiosk animal's doses**, `<sid>/<animal>/xcon/doses.jsonl` (the kiosk design §5.5 and §5.7; its
#: plan's Call 6 and Task 15; the PI's welfare item 8): one row a line, each a dose this animal earned
#: or drank, of one of `DOSE_KINDS` (`SessionRecord.dose`). **`charged`**: a dose it earned, written in
#: its earner's file alone, at the end of the trial that earned it (the PI, 2026-12-07, asked in the
#: UI: a kiosk's charged rows are written at the end of each trial, never in its frames).
#: **`attributed`**: who drank it, written in the earner's file and, when another animal drank it,
#: in the drinker's too -- so the earner's record shows the dose earned and drunk by the other, and
#: the drinker's shows it received. **Each total is read from its own side**: earned from `charged`
#: rows, received from `attributed` rows whose `received_by` is the file's own animal, so a dose two
#: files hold is counted once in every sum. A manual reward nobody was seen drinking (`unattributed`)
#: is in no animal's file, only in the kiosk's session log. Every row carries the lab day its dose
#: was charged on (`lab_day`), its volume (`ml`) and its count of doses (`doses`), so each animal's
#: figures per lab day are read from its own file alone. **A reader de-duplicates on `(kind,
#: dose)`** (the Task 15 re-review, N3): a row whose write raised is written again at the next
#: boundary (`kiosk.Kiosk._flush_doses`), and one that reached the disk before its write raised
#: is then there twice, as a restart's mend (`Kiosk._mend_doses`) never writes one twice.
DOSE_ROWS = "doses.jsonl"
#: The kinds of row `DOSE_ROWS` takes, in the order a dose gets them.
DOSE_KINDS = ("charged", "attributed")

#: A session's trial lines (and a kiosk lane's gap rows), the file `SessionRecord.trial` writes.
TRIALS = "trials.jsonl"
#: **A session's eye maps, one row each change** (`SessionRecord.eye_map`; `eyemaps.EyeMaps`, whose
#: `EYE_MAPS` this is: that module reads the record, so the record cannot import it). Only a session
#: with gaze writes it.
EYE_MAPS = "eye_maps.jsonl"
#: **Which eyes gave the one position, as each changed** (`SessionRecord.eyes_used`; the
#: eye-calibration block's design §6, `eyes.Eyes`): written as each trial ends, never in one.
EYES_USED = "eyes_used.jsonl"
#: **The map in force, in wl-xpreproc's form** (`calibration.GazeCalibration.to_yaml`), rewritten
#: whole as each map is put in force (`SessionRecord.eye_calibration`); none while no eye is usable.
EYE_CALIBRATION = "eye_calibration.yaml"
#: What is fixed for the session, written whole (`SessionRecord.configure`).
CONFIG = "config.json"
#: The change log (`SessionRecord.change`).
CHANGES = "parameter_changes.jsonl"
#: The refused welfare-bounded writes (`SessionRecord.refusal`).
REFUSALS = "refusals.jsonl"

#: **A kiosk lane's own record, every file of it** (the kiosk plan's Task 15b; the PI, 2026-12-09,
#: asked in the UI: "Keep going, rebuild later"): what a lane's `SessionRecord` and its welfare notes
#: write, and what its restart (`resume.read`), its stage carry (`assignment.carried`) and the
#: kiosk's counts read back. **A row one of them refuses is carried on the kiosk's session log**
#: (`SessionRecord.keeper`; `kiosk._LaneFiles`), the animal going on, and written to its file once
#: the file takes it again, or rebuilt from the log (`behind`, `mend`). `doses.jsonl` is not here: it
#: is a copy of the session log's rows already (the PI, 2026-12-09, WEL-26).
LANE_FILES = (TRIALS, TRIAL_STARTS, RUNS, WELFARE_NOTES, CONTROLS, CHANGES, ACCEPTED_WARNINGS,
              REFUSALS, CONFIG)
#: **The lane files written whole, not appended to**: a later one replaces an earlier, so only the
#: last of its rows carried is ever owed.
WHOLE = (CONFIG,)
#: **The kiosk session log's row carrying one row of a lane's record** (`kiosk.KINDS`): `animal`,
#: `file`, one of `LANE_FILES`, and `row`, the row as its file holds it -- a JSON object, the whole
#: `config.json` for that file.
LANE_ROW = "lane_row"


@dataclass(frozen=True, slots=True)
class Gap:
    """**A kiosk lane's break between two of its trials** (the kiosk design §5.7, "Gap rows"; the PI,
    2026-12-06: "split record per animal, but ensure there is information on what was done between
    trials"), written into the animal's own `trials.jsonl` before the trial that ends it
    (`SessionRecord.gap`):

    - `began` and `ended`: when the break began -- its animal's last trial ended, or, after a restart,
      the last instant the stopped process's session log holds -- and when it ended, the next trial
      starting; each a wall instant, POSIX seconds;
    - `others`: the other animals' trials in it, by animal, a trial ended `animal_changed` counted for
      neither (the design §5.3);
    - `idle_s`: how long nobody was confirmed at the kiosk in it, in seconds;
    - `faults`: each fault the kiosk logged in it, `{"at", "why"}`;
    - `pauses`: each pause of this animal's lane in it, `{"began", "ended", "by"}`, `by` an actor's
      map;
    - `restarts`: the restarts of `wlx taskd` in it;
    - `lab_days`: each lab day it entered (`kiosk.lab_day`), a boundary crossed for each;
    - `after_trial` and `before_trial`: the trial numbers it lies between, the session's one count
      (§5.7), so every lane's rows in it are found by number; `after_trial` null where none is
      known;
    - `began_from`: what `began` is (the Task 14 review's M1): `"trial"`, its animal's last trial's
      end, measured; or `"restart"`, the last instant the stopped process's session log holds,
      which may fall after that trial's end (other animals worked on) or before it (the log is
      written only at its events), since no trial line carries its time (XC-651)."""

    began: float
    ended: float
    others: dict[str, int]
    idle_s: float
    faults: list
    pauses: list
    restarts: int
    lab_days: list[str]
    after_trial: int | None = None
    before_trial: int | None = None
    began_from: str = "trial"


def _torn(path: Path) -> bool:
    """**Whether `path` ends inside a line**: its last byte is not a newline, as a process killed
    mid-write leaves it (`docs/pitfalls.md` P38). A file not there, or empty, is not."""
    try:
        with path.open("rb") as raw:
            if raw.seek(0, os.SEEK_END) == 0:
                return False
            raw.seek(-1, os.SEEK_END)
            return raw.read(1) != b"\n"
    except FileNotFoundError:
        return False


def _opened(path: Path, mode: str) -> TextIO:
    """**Every file the record writes, opened to write** (`"a"` or `"w"`), in one place: where the
    disk refuses a row, as a full disk or a folder's permissions refuse one."""
    return path.open(mode, encoding="utf-8")


def _appending(path: Path) -> TextIO:
    """**`path` opened to append rows, on a line of its own** (`docs/pitfalls.md` P38): a last line
    a killed process left torn is ended first, so it stays one line a reader passes over and the
    first row after it is not glued onto it and lost with it. At a boundary only: the lazily opened
    trial files (`SessionRecord.trial`, `trial_start`, `gap`)."""
    torn = _torn(path)
    handle = _opened(path, "a")
    if torn:
        handle.write("\n")
    return handle


def line_of(name: str, row: dict) -> str:
    """**A row of file `name` as `SessionRecord` writes it** (the kiosk plan's Task 15b): its JSON,
    keys sorted, on one line -- or `config.json`'s whole text, indented as `configure` writes it.
    Every row the record writes is written so (`sort_keys`, and `_written` turning what `json`
    cannot write into what it can), so a row read back from the kiosk's session log is written
    again byte for byte, which is how a rebuild knows a row its file holds already (`unwritten`)."""
    if name in WHOLE:
        return json.dumps(row, indent=2, sort_keys=True)
    return json.dumps(row, sort_keys=True)


def behind(log_rows: list, animal: str) -> dict[str, list[str]]:
    """**The rows of `animal`'s lane record its files may not hold** (the kiosk plan's Task 15b), from
    a kiosk session log's rows, by file, in the log's order: each `LANE_ROW` of the animal's after
    the last `fault_cleared` row naming that animal and that file -- the rows before it were in the
    file when it was written. Each as `line_of` writes it; a whole file's, its last alone. A row of
    no file of `LANE_FILES`, or whose `row` is no object, is passed over."""
    owed: dict[str, list[str]] = {}
    for row in log_rows:
        if not isinstance(row, dict) or row.get("animal") != animal:
            continue
        kind = row.get("kind")
        if kind == "fault_cleared" and isinstance(row.get("file"), str):
            owed.pop(Path(row["file"]).name, None)
        elif kind == LANE_ROW and row.get("file") in LANE_FILES and isinstance(row.get("row"),
                                                                                 dict):
            name = row["file"]
            line = line_of(name, row["row"])
            if name in WHOLE:
                owed[name] = [line]
            else:
                owed.setdefault(name, []).append(line)
    return owed


#: **How far back from a file's end `unwritten` reads**, past the rows it looks for: room for a line
#: half written before them. An engineering default, unmeasured.
_TAIL_SLACK = 1 << 16


def unwritten(path: Path, lines: list[str]) -> tuple[list[str], int]:
    """**Which of `lines`, rows owed to the file at `path` in their order, it does not hold yet**, and
    how many bytes to cut from its end first (the kiosk plan's Task 15b). A file is written up to a
    point and then refused, so it ends with the first of the rows owed to it, `lines[:k]`, written
    whole, and perhaps half of the next, `lines[k]`: the rest, `lines[k:]`, is owed, and that half
    line is cut, so the row is written once and whole. A half line that is no beginning of the next
    row -- a process killed mid-write before the fault -- is left, and ended on a line of its own as
    the record ends one (`_appending`). Read from the file's end alone. A file not there holds
    none. Raises the read's `OSError`."""
    encoded = [(line + "\n").encode("utf-8") for line in lines]
    want = sum(map(len, encoded)) + _TAIL_SLACK
    try:
        with path.open("rb") as raw:
            size = raw.seek(0, os.SEEK_END)
            start = max(0, size - want)
            raw.seek(start)
            tail = raw.read()
    except FileNotFoundError:
        return list(lines), 0
    end = tail.rfind(b"\n") + 1
    if end == 0 and start > 0:
        # No line ends in the window: the file's last line is longer than the rows owed and their
        # slack, so no row owed is in it.
        return list(lines), 0
    complete, torn = tail[:end], tail[end:]
    for k in range(len(encoded), 0, -1):
        block = b"".join(encoded[:k])
        if not complete.endswith(block):
            continue
        before = len(complete) - len(block)
        if (before == 0 and start == 0) or (before > 0 and complete[before - 1:before] == b"\n"):
            cut = len(torn) if torn and k < len(encoded) and encoded[k].startswith(torn) else 0
            return list(lines[k:]), cut
    cut = len(torn) if torn and encoded and encoded[0].startswith(torn) else 0
    return list(lines), cut


def _replace(path: Path, text: str) -> None:
    """`path` written whole with `text`, through a temporary file beside it renamed over it, so a crash
    leaves the old one."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with _opened(temporary, "w") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def write_whole(directory: Path, name: str, text: str) -> None:
    """A whole file of a record, `config.json`, replaced by `text` (`_replace`)."""
    _replace(Path(directory) / name, text)


def catch_up(directory: Path, name: str, lines: list[str]) -> int:
    """**File `name` of the record in `directory` given the rows owed to it, in order, each once** (the
    kiosk plan's Task 15b): those it holds already are never written again (`unwritten`), a half
    line of the next is cut first, and the rest appended on lines of their own; a whole file is
    replaced by the last, unless it holds it. The folder is made. Returns how many rows it wrote;
    raises the disk's `OSError`, the file then holding what it took."""
    directory = Path(directory)
    path = directory / name
    directory.mkdir(parents=True, exist_ok=True)
    if name in WHOLE:
        text = lines[-1]
        try:
            # As bytes: a file that is not UTF-8 is replaced, never a decode error (the Task 15b
            # review's M4).
            if path.read_bytes() == text.encode("utf-8"):
                return 0
        except FileNotFoundError:
            pass
        _replace(path, text)
        return 1
    left, cut = unwritten(path, lines)
    if not left:
        return 0
    if cut:
        os.truncate(path, path.stat().st_size - cut)
    with _appending(path) as handle:
        handle.write("".join(line + "\n" for line in left))
    return len(left)


def mend(directory: Path, owed: dict[str, list[str]],
         written: dict[str, int] | None = None) -> dict[str, list[str]]:
    """**A lane's record made whole from the rows owed to each of its files** (`behind`; the kiosk
    plan's Task 15b), each file by `catch_up`; what each file that still refuses its rows does not
    hold, by file, which is nothing when every file took its rows. A file that cannot even be read
    is owed every row. `written`, when given, is told how many rows each file took, by file, a
    file that took none left out."""
    left: dict[str, list[str]] = {}
    for name, lines in owed.items():
        if not lines:
            continue
        try:
            count = catch_up(directory, name, lines)
            if written is not None and count:
                written[name] = count
        except OSError:
            try:
                rows = lines[-1:] if name in WHOLE else unwritten(Path(directory) / name, lines)[0]
            except OSError:
                rows = list(lines)
            if rows:
                left[name] = rows
    return left


def whole_lines(directory: Path, name: str, log_rows, animal: str) -> list[str]:
    """**The reader's rule for a kiosk lane's file** (the design §5.7; the Task 15b review, I2): the
    lines of file `name` in `directory` -- the animal's `<sid>/<animal>/xcon/` -- that are rows, then
    the rows its session's log carried for it (`log_rows`, that log's rows in order; `behind`) that
    the file does not already end with (`unwritten`). Each row once whether or not the file was ever
    mended -- by its own session's catch-up or restart, or by the animal's next kiosk lane
    (a `mended` row in that later session's log) -- since a mend writes exactly those rows, in
    order, at the file's end. **Exact for a file whose rows are distinct**, as `trials.jsonl`'s,
    `trial_starts.jsonl`'s and `runs.jsonl`'s are (each names a trial or an instant); in the others
    two byte-identical rows in a row (one boundary's two like refusals) cannot be told from one
    held twice (`docs/pitfalls.md` P45). A whole file (`config.json`) is its last carried text
    when one is owed. A file that cannot be read is all its carried rows."""
    path = Path(directory) / name
    owed = behind(log_rows, animal).get(name, [])
    if name in WHOLE:
        if owed:
            return owed[-1:]
        try:
            return [path.read_text(encoding="utf-8")]
        except FileNotFoundError:
            return []
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except FileNotFoundError:
        text = ""
    held = []
    for line in text.splitlines():
        try:
            json.loads(line)
        except ValueError:
            continue
        held.append(line)
    return held + (unwritten(path, owed)[0] if owed else [])


def append_note(directory: Path, line: str) -> None:
    """One row of `WELFARE_NOTES`, `line`, appended, the folder made first: `welfare_note`'s write."""
    directory.mkdir(parents=True, exist_ok=True)
    with _opened(directory / WELFARE_NOTES, "a") as handle:
        handle.write(line + "\n")


def welfare_note(
    directory: Path,
    *,
    kind: str,
    subject: str,
    was: float,
    now: float,
    reason: str,
    by: Actor | None,
    how: str,
    recorded_at: float,
) -> None:
    """One person's act on a welfare input, written where it can be found later.

    **A module function rather than a `SessionRecord` method, because a note needs
    only the folder, not an open record.** The departure time is confirmed or amended
    in `wlx run` before `Session.run` starts anything: the mark has to be settled
    before `welfare.preflight`, which is what lets the session refuse rather than
    start and stop. Writing it at the moment it happened also means it survives
    everything that can refuse the session afterwards -- a blocking finding in the
    task, a preflight refusal -- which is exactly when someone will want to know what
    the operator was told and what they did about it.

    **`was` and `now` are POSIX instants and each is written twice**, once as the
    number and once as local clock time with its zone. The question this row answers
    is asked by a person months later, and `1768394700.0` does not answer it; the
    float is kept beside it so nothing has to re-parse the text.

    Uncapped, unlike `refusal`: the party generating these is an operator typing at a
    prompt, not a console peer looping on a rejected volume.

    `reason` is written as given, and `by` as `actor.to_map`'s map, or null for the
    process's own rows, which nobody typed (b2b spec §6). **`welfare.amend_mark` is what
    refuses a blank pair**, so the rule has one home and the console path that P4d-2
    adds cannot reach the record around it.
    """
    append_note(directory, welfare_note_line(
        kind=kind, subject=subject, was=was, now=now, reason=reason, by=by, how=how,
        recorded_at=recorded_at))


def welfare_note_line(*, kind: str, subject: str, was: float, now: float, reason: str,
                      by: Actor | None, how: str, recorded_at: float) -> str:
    """**`welfare_note`'s row, as the line it writes** (no newline): what a kiosk lane's note is
    handed to its keeper as (`taskd.Session._note`; the kiosk plan's Task 15b)."""
    return json.dumps(
        {
            "kind": kind,
            "subject": subject,
            "was": was,
            "was_local": _local(was),
            "now": now,
            "now_local": _local(now),
            "reason": reason,
            "by": actors.to_map_or_none(by),
            "how": how,
            "recorded_at": recorded_at,
            "recorded_at_local": _local(recorded_at),
        },
        sort_keys=True,
    )


def _written(value: object) -> object:
    """**A value `json` cannot write, as the record writes it** (`json.dumps`'s `default`): a
    setting's value that is a polar position, a `task.Polar` -- since true visual angle merged, a
    setting whose value is a whole position may offer `Polar` values, and a plan's condition may
    set one -- **recorded as its eccentricity and direction, with the per-axis (x, y) the screen
    is drawn in beside them** (the PI, 2026-10-20, "Both, polar first": "Recorded as eccentricity
    and direction with (x, y) beside"): `{"eccentricity": 8.0, "direction": 45.0, "x": 5.675...,
    "y": 5.675...}`, (x, y) converted exactly (`geometry.polar_deg`), so a reader that wants either
    has it without converting. **The direction as the task wrote it, but from 0° to 360°, and null
    at eccentricity 0** (`geometry.shown_direction`; the PI, 2026-10-30, "0 to 360 everywhere" and
    "Empty at center"): `Polar(8, -90)` is written 270, `Polar(0, 45)` with a null direction. The
    keys are `Polar`'s own field names, which a reader rebuilds it from, and the (x, y) every
    per-axis position is written in. A position written as a pair is a
    two-item list, as it always was.

    **A setting's value that is an appearance** -- the reference task's `target_appearance`, a
    `Disc` or a `Square` -- **or a piece of one an appearance names by `P`** (a color, a contrast,
    a `Look`'s shape, fill, edge or outline) **is written as the task hash writes a
    declaration, but with every field** (REC-27; found 2026-10-28 by the XC-399 review, when a run
    with its target's appearance chosen faulted writing its start row): `{"class": "Disc",
    "fields": {"size": 1.0, "contrast": null, "color": {"class": "Gray", "fields": {"cd_m2":
    {"class": "P", "fields": {"name": "target_luminance"}}}}}}` (`declarations.canonical`,
    `every_field`). Every field, those at their defaults included, which the hash leaves out, so a
    reader never needs the defaults of the build that wrote the line; a setting the appearance
    refers to stays a reference by name, its value where that setting's is written (a trial line's
    own `params`, a start row's `resolved`; for a change row, the lines of the trials it applies
    to). Never a choice's index, which a reader would take for a number. **A color-set light**
    (`photometry.ColorSetLight`, the pop-out search's colors) **names its set by the set's name
    alone** (`canonical`'s `sets_by_name`; the pop-out search build's final fixes, 2026-11-07, told
    to wl-preproc before it was written): `{"class": "ColorSetLight", "fields": {"color": "blue",
    "colorset": "isohue", "fraction": 1.0, "luminance": null, "saturation": 1.0}}` -- **its
    `saturation` always written** (the console settings build, accepted by wl-preproc 2026-11-18:
    a number, or a setting by reference), the chromaticity it is drawn at its look's `light_xy`
    beside it on the line (`_stimuli`), so a reader computes its light from that and the
    realization (`photometry.colorset_xyz`'s rule) -- the set itself -- its colors, apex, held luminance,
    source and `design`, and how the rig drew it, each realization with its calibration's
    `macaque_row` -- defined once in each run's start row (`color_sets`), where written whole it
    rode every trial line once per look, about 3.9 KB a line.

    **A draw** (`task.Distribution`: a task's, a block's or a condition's own range) **is written
    the same way, every field** (engine build C3's call 12; the controller's ruling 2 of
    2026-10-30), its `repeat` among them: `{"class": "Uniform", "fields": {"low": -10.0, "high":
    10.0, "repeat": "fresh"}}`, so a reader never needs this build's defaults. A value drawn from
    one is written as the value it is. **A size scaled by eccentricity** (`task.Scaled`, a person's
    form for a size setting; the console settings design's §5) is a trial line's `params` value
    for its setting, written so too, `{"class": "Scaled", "fields": {"factor": 0.3}}`, each
    object's size in degrees beside it in `stimuli` (`_stimuli`'s `size_deg`).

    **Anything else raises `TypeError`**, as `json` does: a `Polar` holding a setting, or a bare
    setting reference, is no value, and a record never writes a stand-in for one; nor does it write
    any other object, which reached here by mistake."""
    from wl_xcon.declarations import canonical
    from wl_xcon.geometry import polar_deg, shown_direction
    from wl_xcon.look import Edge, Fill, Outline, Shape
    from wl_xcon.photometry import Color, Contrast
    from wl_xcon.task import Appearance, Distribution, Polar, Scaled

    def number(field: object) -> bool:
        return isinstance(field, (int, float)) and not isinstance(field, bool)

    if isinstance(value, Polar) and number(value.eccentricity) and number(value.direction):
        x, y = polar_deg(float(value.eccentricity), float(value.direction))
        # As the task wrote it, from 0° to 360°, and none at the center (the PI, 2026-10-30); a
        # zero 0, never -0 (review 1's M2).
        direction = None if value.eccentricity == 0 else shown_direction(value.direction)
        return {"eccentricity": value.eccentricity + 0, "direction": direction, "x": x + 0.0,
                "y": y + 0.0}
    if isinstance(value, (Appearance, Color, Contrast, Shape, Fill, Edge, Outline, Distribution,
                          Scaled)):
        return canonical(value, every_field=True, sets_by_name=True)
    raise TypeError(f"the record writes no {type(value).__name__} value ({value!r})")


#: What reading a position can raise: each is written as unresolved, never raised, for a line
#: written after a trial that ran and paid must be written (the review of XC-399, I1).
_UNREADABLE = (KeyError, TypeError, ValueError, IndexError, ArithmeticError)


def _light(looks, values: dict, calibration) -> "tuple[list[float] | None, list[float] | None]":
    """**The light a look is drawn in, where a color set's light draws it**
    (`photometry.ColorSetLight`): `(light_xy, light_xyz_cd_m2)`, its CIE 1931 `[x, y]` (accepted
    by wl-preproc 2026-11-18) and its CIE 1931 XYZ in cd/m² (XC-562; accepted by wl-preproc's
    requester 2026-11-28), the `color` of a named look drawn as one flat light (`task.FLAT_LOOKS`:
    `Disc`, `Square`, `Cross`, `Polygon`, and since XC-565 a `Bar` and a ring, an `Annulus`) or a
    `Look`'s flat fill's, bound from `values`, at its saturation and after any move into the gamut,
    **both from the one computation the rig draws it with** (`photometry.colorset_light`, whose XYZ
    `colorset_xyz` gives `screen`), never a second; `(None, None)` for any other look or light,
    with no calibration, and where it cannot be read, so each is null exactly where the other is."""
    from wl_xcon.look import Flat, Look
    from wl_xcon.photometry import ColorSetLight, colorset_light
    from wl_xcon.task import FLAT_LOOKS, P

    def value(field):
        return values.get(field.name) if isinstance(field, P) else field

    looks = value(looks)
    if isinstance(looks, FLAT_LOOKS):
        light = value(looks.color)
    elif isinstance(looks, Look) and isinstance(looks.fill, Flat):
        light = value(looks.fill.color)
    else:
        return None, None
    if not isinstance(light, ColorSetLight) or calibration is None:
        return None, None
    try:
        bound = ColorSetLight(light.colorset, light.color, fraction=value(light.fraction),
                              luminance=value(light.luminance),
                              saturation=value(light.saturation))
        (x, y), xyz = colorset_light(bound, calibration)
    except _UNREADABLE:
        return None, None
    return [float(x) + 0.0, float(y) + 0.0], [float(v) + 0.0 for v in xyz]


def _stimuli(placed: tuple, values: dict, windows: tuple = (), calibration=None) -> list[dict]:
    """**Where each stimulus a trial showed was** (XC-399; the PI, 2026-10-19, "Record both, tell
    wl-preproc"), as its line writes it: one entry for each `Show` and each `Update` the trial drew,
    in the order they took effect (`run.Result.placed`).

    **Every entry** is `{name, kind, frame, off, changed, drawn, unresolved, eccentricity,
    direction, x, y}`: `kind` `"show"` or `"update"`; `frame` the first frame it was so; `off` the
    first frame its presentation was off the display after a `Hide`, null when it was on through
    the trial's last frame; `changed` the fields an `Update` set, null for a `Show`; `drawn` false
    for a `Blank`, null when its appearance is a setting with no value, true otherwise; the
    per-axis position, a `Polar` and a whole-position setting converted as the screen converts them
    (`task.position_of`), and beside it the position's **true eccentricity and direction**,
    `atan(√(tan²x + tan²y))` and `atan2(tan y, tan x)` (`geometry.polar_of_deg`), never `√(x² +
    y²)`, which overstates it off the axes -- REC-25's keys -- **the direction from 0° to 360°, and
    null at eccentricity 0** (`geometry.shown_polar`; the PI, 2026-10-30, "0 to 360 everywhere" and
    "Empty at center"), so straight down is 270, never -90. **An array** adds `objects`, each
    object's, in index order, on its true circle about its center (`task.Array.positions`, as the
    screen places them), each with `drawn`, false at a place left empty (a `Blank`), and `target`,
    the index of the object it declares the target, with `found_by` and `odd_place`: an array with
    no target (`found_by` `"none"`, a catch) writes `target` null and the index it declares, the
    place an odd one would hold, as `odd_place`, null on every other array (XC-543; wl-preproc,
    2026-11-19). **A
    stimulus drawn by per-eye positions** (engine spec §5.4) is drawn at no cyclopean position, so
    those four are null and `left` and `right` give each eye's own, in that eye's frame.

    **And each size, in degrees, as drawn at its place** (the console settings design's §5; the
    wl-preproc ask of 2026-11-17, group 2): every entry's `size_deg`, its look's `size` at its
    cyclopean place (`task.size_at`: a fixed size as itself, a scaled one its factor times that
    place's true eccentricity), null for an array, whose objects carry theirs, for a look with no
    single `size`, and where it cannot be read; and each of an array's `objects` its own
    `size_deg` and `window_deg`, its object window's radius in degrees (`windows`, the trial's
    `ObjectWindows`; `ObjectWindows.radius_at`), both keys always written, `window_deg` null where
    the array has no object window.

    **And the light each look is drawn in** (the PI's CAM16-UCS answer of 2026-11-18; accepted by
    wl-preproc 2026-11-18 as named): every entry's and each of an array's `objects`' `light_xy`,
    the CIE 1931 `[x, y]` of the light, where a color set's light draws it (`ColorSetLight`), after
    its saturation and any move into the gamut its realization made (`_light`,
    `photometry.colorset_xy`) on `calibration`, the run's; null for an array's own entry (its
    objects carry theirs), for a look in no color set's light, and where it cannot be read; the key
    always written. A reader's light at any saturation: `u = (x/y, 1, (1 − x − y)/y)`, `L =
    fraction × luminance`, `XYZ = u × L / (macaque_row · u)`. **Since 2026-11-29 (XC-562), every
    `stimuli[]` and `objects[]` entry of a trial line that writes `light_xy`, an eye's own included,
    also writes `light_xyz_cd_m2`, the CIE 1931 XYZ in cd/m² the rig drew that look's light with,
    null exactly where `light_xy` is null** (the shape wl-preproc's requester accepted 2026-11-28):
    three floats from the one computation `screen` draws with (`photometry.colorset_light`), so a
    reader needs no rule for it. Its Y is CIE luminance; the look's macaque luminance is
    `macaque_row · XYZ`, and the two agree only at D65's chromaticity. **Since 2026-12-01
    (XC-565), a ring (`Annulus`) and a `Bar` drawn in a color set's light write `light_xy` and
    `light_xyz_cd_m2` as every other look drawn as one flat light does, where both were null
    before; a ring or a bar in a fixed color, no color set's light, still writes both null**
    (`task.FLAT_LOOKS`; the pop-out's fixation ring at the go among them).

    **Never raises on a position** (the review's I1): one naming a setting with no value, or one
    that cannot be read, is written null with why in `unresolved` (null when everything resolved),
    so a trial that ran and paid always has its line. Computed as the line is written, between
    trials, never in a frame."""
    from wl_xcon.geometry import shown_polar
    from wl_xcon.task import SIZED_LOOKS, Array, Blank, P, Polar, position_of, size_at

    def value(field):
        """A field as it stands: a setting's value, `None` where it has none."""
        return values.get(field.name) if isinstance(field, P) else field

    def unset(*fields) -> list[str]:
        """The settings `fields` name, a position's own included, that have no value."""
        names = []
        for field in fields:
            if isinstance(field, P) and value(field) is None:
                names.append(field.name)
                continue
            field = value(field)
            parts = ((field.eccentricity, field.direction) if isinstance(field, Polar)
                     else field if isinstance(field, (tuple, list)) else ())
            names += [part.name for part in parts if isinstance(part, P) and value(part) is None]
        return names

    def why(names: list[str]) -> str:
        named = ", ".join(repr(name) for name in dict.fromkeys(names))
        return (f"setting {named} has no value" if len(set(names)) == 1
                else f"settings {named} have no value")

    def where(x: float, y: float) -> dict:
        eccentricity, direction = shown_polar(x, y)
        return {"eccentricity": eccentricity, "direction": direction, "x": x + 0.0, "y": y + 0.0}

    def size_of(looks, place) -> "float | None":
        """A sized look's size at `place`, in degrees; `None` where it has none or it cannot be
        read."""
        looks = value(looks) if isinstance(looks, P) else looks
        if not isinstance(looks, SIZED_LOOKS) or place is None:
            return None
        size = value(looks.size)
        if size is None:
            return None
        try:
            return size_at(size, place) + 0.0
        except _UNREADABLE:
            return None

    families = {declared.of: declared for declared in windows}
    nowhere = {"eccentricity": None, "direction": None, "x": None, "y": None}
    entries = []
    for stimulus, frame, kind, changed, _, off in placed:
        # Only an array has objects. An appearance setting a run left unset (the reference
        # detection task's `target_appearance`, "left to the run") is no array: nothing draws a
        # trial's screen until the display process (engine build E), so a run without one runs.
        looks = value(stimulus.looks)
        array = isinstance(looks, Array)
        reasons: list[str] = []

        def at(position) -> dict:
            missing = unset(position)
            if missing:
                reasons.append(why(missing))
                return {**nowhere, "objects": None} if array else dict(nowhere)
            try:
                x, y = position_of(position, values)
            except _UNREADABLE as fault:
                reasons.append(f"its position {position!r} could not be read ({fault})")
                return {**nowhere, "objects": None} if array else dict(nowhere)
            entry = where(x, y)
            if array:
                entry["objects"] = None
                missing = unset(looks.n, looks.radius, looks.phase)
                if missing:
                    reasons.append(why(missing))
                else:
                    try:
                        places = looks.positions(values, (x, y))
                        entry["objects"] = [where(*p) for p in places]
                    except _UNREADABLE as fault:
                        reasons.append(f"its objects could not be placed ({fault})")
                    else:
                        family = families.get(stimulus.name)
                        for index, (place, object_entry) in enumerate(
                                zip(places, entry["objects"])):
                            try:
                                own = looks.object_looks(index, values)
                            except _UNREADABLE:
                                own = None
                            # **Whether the object was drawn** (XC-543, accepted 2026-11-19):
                            # false at a place left empty, a `Blank`; null where its look is a
                            # setting with no value, or cannot be read.
                            shown = value(own) if isinstance(own, P) else own
                            object_entry["drawn"] = (None if shown is None
                                                     else not isinstance(shown, Blank))
                            object_entry["size_deg"] = size_of(own, place)
                            object_entry["light_xy"], object_entry["light_xyz_cd_m2"] = (
                                _light(own, values, calibration))
                            object_entry["window_deg"] = None
                            if family is not None:
                                try:
                                    radius = family.radius_at(looks, index, place, values)
                                    radius = value(radius) if isinstance(radius, P) else radius
                                    object_entry["window_deg"] = (
                                        None if radius is None else float(radius) + 0.0)
                                except _UNREADABLE:
                                    pass
            return entry

        entry = {"name": stimulus.name, "kind": kind, "frame": frame, "off": off,
                 "changed": list(changed) if kind == "update" else None,
                 "drawn": None if looks is None else not isinstance(looks, Blank)}
        if stimulus.at_left is not None or stimulus.at_right is not None:
            # One eye's position alone, which the load check refuses (`per-eye-misused`), is null.
            entry.update(nowhere, left=None if stimulus.at_left is None else at(stimulus.at_left),
                         right=None if stimulus.at_right is None else at(stimulus.at_right))
        else:
            entry.update(at(stimulus.at))
        try:
            cyclopean = None if unset(stimulus.at) else position_of(stimulus.at, values)
        except _UNREADABLE:
            cyclopean = None
        entry["size_deg"] = None if array else size_of(looks, cyclopean)
        # **The light it is drawn in** (`_light`; wl-preproc, 2026-11-18, and XC-562, 2026-11-28):
        # its chromaticity and its XYZ in cd/m², both null for an array, whose objects carry theirs.
        entry["light_xy"], entry["light_xyz_cd_m2"] = (
            (None, None) if array else _light(looks, values, calibration))
        if array:
            # **What names its target, and the place an odd one would hold** (XC-543, wl-preproc's
            # answer of 2026-11-19): an array with no target (`found_by` "none", a catch) writes
            # `target` null and the index it declares as `odd_place`; every other array its target
            # and `odd_place` null. Both keys always written, as `size_deg` is.
            entry["found_by"] = looks.found_by
            entry["target"] = entry["odd_place"] = None
            place = "odd_place" if looks.found_by == "none" else "target"
            if unset(looks.target):
                reasons.append(why(unset(looks.target)))
            else:
                try:
                    # Read as every reader of the target reads it (`Array.target_index`): a placed
                    # array's (`Array.place`) is the index its trial resolved.
                    entry[place] = looks.target_index(values)
                except _UNREADABLE as fault:
                    reasons.append(f"its target could not be read ({fault})")
        entry["unresolved"] = "; ".join(dict.fromkeys(reasons)) or None
        entries.append(entry)
    return entries


def unwritable(value: object) -> str | None:
    """Why the record cannot write `value`, or `None` when it can: `value` written as every writer
    of a setting's value writes it (`json.dumps`, `_written` its `default`), and thrown away.
    `taskd.Session.run` asks it of every value a run can record before the run starts (REC-27), so
    a value refused here faults the run before it is numbered, never at a row written after a
    trial rewarded."""
    try:
        json.dumps(value, sort_keys=True, default=_written)
    except (TypeError, ValueError) as why:  # `ValueError`: a value that holds itself
        return str(why)
    return None


def _local(posix_seconds: float) -> str:
    """A POSIX instant as this host's local clock time, with its zone named.

    The zone **at that instant**, not at now, for the reason `wlx run`'s own
    session-start line resolves it that way: a departure made before a daylight-saving
    change and read after one would otherwise be labelled with the wrong offset, and
    that is the one hour a year the label carries information.
    """
    when = time.localtime(posix_seconds)
    return f"{time.strftime('%Y-%m-%d %H:%M:%S', when)} {time.strftime('%Z', when)} local"


@dataclass
class SessionRecord:
    directory: Path
    subject: str
    #: The trial file, opened by a run's first trial and closed with the run (`close`),
    #: `None` between runs. **The record itself lives for the session** (P4d-2b spec
    #: §6.3): one folder, one `config.json`, and one refusal cap across its runs.
    _trials: TextIO | None = None
    #: The start-row file (`TRIAL_STARTS`), opened by a run's first trial and closed
    #: with `_trials`.
    _starts: TextIO | None = None
    #: Refusal rows written this session, and refusals seen past the cap since the last
    #: notice. `close` turns a non-zero drop count into one notice row -- see `refusal`.
    _refusals_written: int = 0
    _refusals_dropped: int = 0
    #: **Where a row goes when its file refuses it** (the kiosk plan's Task 15b; the PI, 2026-12-09,
    #: asked in the UI: "Keep going, rebuild later"). `None` for every session but a kiosk lane:
    #: the disk's `OSError` goes on, as it always has, and a rig's trial loop aborts its run on it.
    #: A kiosk lane's is its kiosk's keeper of its files (`kiosk._LaneFiles`), handed every row
    #: (`_row`): it writes it (`write`), or, the file refusing it or a row before it, carries it on
    #: the kiosk's session log, so the animal goes on and the row reaches its file later.
    keeper: object = None
    #: **The last trial line written**, the string `trial` wrote before its `\n`, or `None`
    #: before the first: what `taskd.Session.trials` offers the trial stream (`trialstream`), so
    #: the line on the wire is the file's line by construction, never a second serialization.
    last_line: str | None = None

    @classmethod
    def open(cls, root: Path, session_id: str, subject: str) -> SessionRecord:
        """The session's folder, made now; no file is opened until something is
        written."""
        directory = Path(root) / session_id / XCON_DIRNAME
        directory.mkdir(parents=True, exist_ok=True)
        return cls(directory=directory, subject=subject)

    def trial(
        self,
        index: int,
        outcome: str,
        params: dict,
        block: str = "",
        condition: str = "",
        *,
        run: int,
        position: Position,
        fluid_ml: float,
        last_reward_at: float | None,
        placed: tuple,
        counting: str | None = None,
        shown: bool | None = None,
        repeat_of: int | None = None,
        at_once: bool = False,
        previous: str | None = None,
        drummed: bool = False,
        drumming: str | None = None,
        aids: tuple = (),
        structure: str | None = None,
        overridden: tuple = (),
        drawn: dict | None = None,
        live: tuple = (),
        eased: tuple = (),
        planned: dict | None = None,
        color_realized: dict | None = None,
        object_windows: tuple = (),
        shaping: str = "on",
        calibration=None,
        trial_kind: str | None = None,
        stepped: bool | None = None,
        places: dict | None = None,
        trial_in_animal: "int | None" = _NO_LANE,  # type: ignore[assignment]
        identity_source: "str | None" = _NO_LANE,  # type: ignore[assignment]
        asserted_by: "dict | None" = _NO_LANE,  # type: ignore[assignment]
        lab_day: "str | None" = _NO_LANE,  # type: ignore[assignment]
        mapping_version: "int | None" = None,
        interlude: "str | None" = None,
        reward_sizes: str = "animal",
        rewards: tuple = (),
        task_amounts_changed: bool = False,
        pour_wait_s: "float | None" = None,
        run_s: "float | None" = None,
        tokens: "dict | None" = None,
        rig_rt_s: "float | None" = None,
        eyes_in_doubt: "tuple[str, ...]" = (),
    ) -> list[dict]:
        """One trial's record, flushed before returning.

        **The whole resolved parameter set, per trial** -- not a pointer to "the
        config" (P16). A parameter changed at trial 300 is invisible at analysis time
        unless each trial says what it actually ran with, and that is the single most
        likely way live editing damages a dataset.

        **And the subject on every row**, because two animals routinely work in one
        day while the session directory is keyed on the sync box's day-scoped id
        (S3 §2). Naming it per trial makes a day partition correctly whatever
        `wl-sync` decides about `_02`.

        **And the run it is part of** (P4d-2b spec §6.3: "every trial row names its
        run"), since a session holds several and each counts its trials from 0.

        **And its position at every level** (session-levels spec §3): ten numbers, each
        counting from 1 -- `trial_number` (XC-155: the number `taskd` strobed in the
        trial's `TRIAL_NUMBER` escape, so the line and the recording's trial carry one
        number, which wl-preproc joins by) and the trial's place in its task, run and
        block, its block's in the session, task and run, its run's in the session and
        task, and its task's in the session. Required, as `run` is: a line written
        without them would join nothing, and nothing would say so.

        **And the fluid it commanded, and its last reward's instant** (XC-026 spec §4,
        §8a item 3): what a resume adds up, written with the line as the trial ends,
        never in a frame. Required, as `position` is: a line without them leaves its
        session's fluid unknowable after a crash.

        **And what it did to its condition's count, and whether its stimulus appeared** (engine
        spec §16.1-16.2, §16.4; engine build C2a): `counting`, `counted`, `spent`, `owed` or
        `unpaid` (`task.Counting`), and `shown`; `None` where no scheduler counted it -- a census.
        **And where it sits in the realized sequence** (§16.3-16.4): the `index` of the trial it
        shows again (`repeat_of`), whether it came straight after that one (`at_once`), and the
        condition of the trial before it in its block (`previous`), an aborted one included; and
        whether it is a drum's repeat (`drummed`) and drumming was on as it was drawn
        (`drumming`, `"block"` or `"run"`). **And the training aids on as it was drawn** (`aids`,
        a list: `"drumming"`, `"clear"`; the PI, 2026-10-18: "the record marks it on every
        trial"). **And the trial structure it played** (`structure`, its condition's or the task's
        default; engine build C2b), and **the values its condition set that a live edit
        overrode** (`overridden`, a list of names; engine spec §14.7: "the trial table carries an
        'overridden' flag"), so a grouping by condition can leave them out.

        **And what it drew, and who held what** (engine build C3's spec §10; its record shapes):
        `drawn`, each setting it drew and where that draw came from -- `"task"`, `"block"` or
        `"condition"` (its condition's own range), or the change id of the live range it was
        drawn from, or `"staircase"` where its block's staircase gave it (`task.Staircase`; the
        pop-out search build, 2026-11-07, as wl-preproc accepted that day), or `"pool"` for each of
        the two looks its task's pool of pairings gave it (`task.Pool`; the same build and answer)
        -- `{}` where it drew nothing, its values in `params` as every value is, the pool's own
        setting's among them;
        `live`, the settings a person held on it, sorted, of which `overridden` are those its
        condition gave, a value or its own range; `eased`, the settings whose live change kept it
        out of moving up; and `planned`, its place in a designed block's plan, or `None`. Design,
        nuisance and a person's hold are then told apart by a reader of the line alone.

        **And where each stimulus it showed was, and when** (`stimuli`, from `placed`, the
        trial's `run.Result.placed`; XC-399, `_stimuli`): for each `Show` and `Update` it drew, its
        kind, frame and `off`, its (x, y) and its true eccentricity and direction beside them, a
        position that cannot be resolved written null with why, never raised. Required, as
        `position` is: a line written without it would say the trial showed nothing, and nothing
        would say so. Each with its size in degrees at its place, and each array object's its own
        and its object window's radius (`size_deg`, `window_deg`), from `object_windows`, the
        trial's `ObjectWindows` (the console settings design's §5). **And the training switch for
        it** (`shaping`, one of `task.SHAPING`: `"on"`, `"frozen"` or `"full"`; the console
        settings design's §8, XC-513's group 4), so a reader tells a frozen trial, which counted
        toward no bar, and one of the full task from training as declared, its values the full
        task gave each named `drawn: "full"`. And each look's `light_xy` on `calibration`, the
        run's, and its `light_xyz_cd_m2` beside it (`_stimuli`; XC-562). **And its kind, and whether it stepped** (the pop-out revision's Task 3;
        wl-preproc accepted both on 2026-11-19, XC-543, renaming the first): `trial_kind`,
        `"normal"` or a special kind's name (`task.Special`) in a task declaring special trials,
        null in one declaring none, its `structure` the structure it played; `stepped`, whether its
        outcome counted on its block's staircase, a success or a failure on a trial whose value the
        staircase gave -- false where it moved nothing on it (a special trial, a value a person
        held, an outcome that is neither, a frozen trial), null where no staircase runs. **And, for a kiosk lane's trial, who it was bound to** (the kiosk plan's Task
        10; the PI's welfare approval of 2026-12-06, item 10): its `identity_source`, `camera` or
        `staff_asserted`, and `asserted_by`, who asserted it, each null for a pass the kiosk bound to
        no one; **and the animal's own count of it** (`trial_in_animal`, from 1; the design §5.7 and
        its plan's Task 14), beside `trial_number`, the session's: null for a trial ended
        `animal_changed`, which counts for neither animal (§5.3); **and the lab day it started on**
        (`lab_day`, `kiosk.lab_day` at the boundary it started from; the kiosk plan's Call 7 and Task
        15), so each animal's trials are filed per day, a trial running past midnight to the day it
        began. A lane gives all four; a session that is no lane gives none, and its lines carry none
        of the keys (`ValueError` for some and not all, before the file is opened). **And where a placed
        array's target was, where its line keeps another position** (`places`;
        `task.Array.place`, the drawings' try-out revision): each position setting's index a
        chosen position past the ring fell back to, read over `params` for `stimuli` alone, its
        search entry's `target` that index while `params` keeps the position chosen (the PI,
        2026-11-28). **Returns the line's `stimuli`**, so the session can say on the changes
        feed that one could not be resolved (`taskd`, once a run).

        **And the eye map it was scored through** (`mapping_version`; the eye-calibration block's
        design §12): the version in force as it started, `0` where a session with gaze had none in
        force, and null in a session without gaze, on every line.

        **And, for a trial stepped aside into in the middle of another task's run, what it was**
        (`interlude`; the eye-calibration block's design §9 and its plan's Call 9): `INTERLUDE` for
        a rerun of the calibration dots (`taskd.Session._step_aside`), its `index` -1, since the
        run's own index does not move, its place in run and block 0, its `run` the run it stepped
        aside from and its `block` and `condition` null. **Only such a line carries the key**, as
        only a kiosk lane's carries its four: the readers that count a run's trials back after a
        restart pass over a line with one (`taskd._stage_lines`, `went_on`), and the fluid reader
        does not (`resume.read`), since those trials were paid.

        **And what it paid, and from which sizes** (the reward structure's §13; its plan's Task 9):
        `reward_sizes`, the label, `"animal"` or `"task"` (§5), its task's declaration's kind,
        `"animal"` for a task declaring none; `rewards`, one map per reward the trial paid, in
        order, each `sizes.Entry.as_record` gives it -- its size, kind, why, the mL paid, asked
        (`uncapped_ml`) and after the cap before rounding (`exact_ml`), whether capped, its doses,
        form, groups, gap and delay, and when it was earned -- so `fluid_ml` is their sum (a test
        holds it); `task_amounts_changed`, true on every line from the first trial a person's
        change to a task's own amount applied to (§9), **the key absent otherwise**; and
        `pour_wait_s`, how long the trial's start waited for the pour before it (§12; the plan's
        Task 12): 0.0 when the pump had nothing left to give, null on a kiosk lane's line. A size
        is never in `params`. **And `run_s`** (the plan's Task 13): the run clock a timed reward
        schedule reads, at the trial's end -- seconds of trials run, frames at the frame period and
        each interval between trials, from the run's start, or, in a run that went on from one its
        process stopped in, from that run's (`rewardrules.Carried`) -- so a resume puts the clock
        where it was; null where none was given. **And `tokens`** (the token economy design's §10;
        the plan's Task 15): the run's token balance at the trial's start and end and the trial's
        changes in order, each its kind, count, reason and frame (`tokens.Bank.as_line`); null for a
        task declaring none.

        **And the rig's own reaction time, `rig_rt_s`** (the PI, 2026-12-06, so a live panel can
        show it; XC-953), in seconds, **the key absent where the trial had none**: no go, no
        response, or its state left another way, a break say. **From and to** what the trial's task
        declares (`task.ReactionTime`): from the frame the trial entered the state named to the
        frame it left it for one of the endings named, the first time it did, however the trial
        ended after. In the pop-out search: from the frame the go is commanded, whose `GO_CUE`
        (4139) is strobed on it and whose changed fixation point is drawn on the frame after, to
        the frame the loop first finds the eye outside the fixation window, whose `SACCADE_ONSET`
        (4098) is strobed on it. A task may time something else, a look's landing or a dot's
        acquisition, so it is compared within one task only. **Its clock is the trial's frame
        count** at the session's frame period (`run.rig_rt_s`): a whole number of frames, no
        timestamp of the eye tracker's and no photodiode's, and a refresh the display missed is not
        in it. **It is the rig's online estimate, unmeasured, and not the reaction time an analysis
        reports**, which wl-xgameover takes from wl-xpreproc's offline saccades.

        **And the eyes whose time may be off, `eyes_in_doubt`** (XC-971; the PI, 2026-12-25: such a trial
        goes on, is scored and is marked), a list of `"left"` and `"right"`, **the key absent where there
        was none**: from the trial's start to its end the eye tracker marked at least one of that eye's
        samples as used though it was not certain which image pulse its picture belongs to (its
        `pulse_mark` 2). Its position is as good as ever; its time may be off by one or more pulses.

        **The line has two readers**: wl-preproc, from the file, and wl-xlivefeed, the live-analysis
        PC, which reads the same string from the trial stream (`trialstream`; `last_line` holds it).
        A change that renames or removes a key is told to both (wl-xlivefeed's plan, Call 1).
        """
        lane = {"trial_in_animal": trial_in_animal, "identity_source": identity_source,
                "asserted_by": asserted_by, "lab_day": lab_day}
        given = [name for name, value in lane.items() if value is not _NO_LANE]
        if given and len(given) != len(lane):
            raise ValueError(f"a kiosk lane's line carries trial_in_animal, identity_source, "
                             f"asserted_by and lab_day together, and was given only "
                             f"{', '.join(given)}")
        stimuli = _stimuli(placed, {**params, **places} if places else params, object_windows,
                           calibration)
        line = json.dumps(
            {
                "index": index,
                "run": run,
                **position.as_record(),
                "subject": self.subject,
                "outcome": outcome,
                "params": params,
                "block": block,
                "condition": condition,
                "fluid_ml": fluid_ml,
                "last_reward_at": last_reward_at,
                "counting": counting,
                "shown": shown,
                "repeat_of": repeat_of,
                "at_once": at_once,
                "previous": previous,
                "drummed": drummed,
                "drumming": drumming,
                "aids": list(aids),
                "structure": structure,
                "trial_kind": trial_kind,
                "stepped": stepped,
                "overridden": list(overridden),
                "drawn": {} if drawn is None else dict(drawn),
                "live": list(live),
                # Engine build C3's lines: the keys are always here so a line's shape does
                # not move, `planned` null outside a designed block.
                "eased": list(eased),
                "planned": planned,
                "shaping": shaping,
                # The pop-out search build's fix round: each color set this trial drew at a
                # luminance its run had not yet written, realized on the run's panel, by set
                # name (`taskd.Session._realize`); null on every other line. Named
                # `color_realized` at wl-preproc's ask (2026-11-14, XC-491): "a bare
                # `realized` beside a trial's other fields reads as if the trial itself were
                # realized". The start row's `color_sets[name].realized` keeps its name.
                "color_realized": color_realized,
                "stimuli": stimuli,
                "mapping_version": mapping_version,
                # The reward structure's §13: the label, each reward paid, the pour's wait, and the
                # mark of a task's own amount changed, which only a marked line carries.
                "reward_sizes": reward_sizes,
                "rewards": list(rewards),
                "pour_wait_s": pour_wait_s,
                "run_s": run_s,
                "tokens": tokens,
                **({"task_amounts_changed": True} if task_amounts_changed else {}),
                **(lane if given else {}),
                **({} if interlude is None else {"interlude": interlude}),
                **({} if rig_rt_s is None else {"rig_rt_s": rig_rt_s}),
                **({"eyes_in_doubt": list(eyes_in_doubt)} if eyes_in_doubt else {}),
            },
            sort_keys=True,
            default=_written,
        )
        self._row(TRIALS, line)
        self.last_line = line
        return stimuli

    def eye_map(self, row: dict) -> None:
        """**One row of `EYE_MAPS`** (`eyemaps.EyeMaps`, which made it), flushed before returning,
        on a line of its own. Between trials."""
        self._row(EYE_MAPS, json.dumps(row, sort_keys=True, allow_nan=False))

    def eyes_used(self, row: dict) -> None:
        """**One row of `EYES_USED`**: a trial's `trial_number`, the `frame` and instant (`at`,
        `at_from`) the eyes changed on, which `eyes` (`"both"`, `"left"`, `"right"` or `"none"`),
        `why`, and `incomplete_from` where the trial's changes were cut short. Between trials."""
        self._row(EYES_USED, json.dumps(row, sort_keys=True, allow_nan=False))

    def eye_calibration(self, text: "str | None") -> None:
        """**`EYE_CALIBRATION` rewritten whole** through a temporary name (`_replace`), or taken away
        where `text` is `None`: no eye is usable, and a file would say one was. Between trials."""
        path = self.directory / EYE_CALIBRATION
        if text is None:
            path.unlink(missing_ok=True)
        else:
            _replace(path, text)

    def trial_start(self, position: Position, *, run: int, task: str,
                    started: tuple[float, str] | None = None) -> None:
        """One row of `TRIAL_STARTS`: the trial's position, its run (from 0) and its
        task, flushed before returning, since the trial it names may never end. **A kiosk
        lane's** (`started`, its wall instant and lab day; the kiosk plan's Task 19) carries
        `at`, `at_local` and `lab_day` too, so an animal's first and last activity of a lab day
        is read from its record; a rig's row is unchanged."""
        lane = {} if started is None else {"at": started[0], "at_local": _local(started[0]),
                                           "lab_day": started[1]}
        self._row(TRIAL_STARTS,
                  json.dumps({"run": run, "task": task, **position.as_record(), **lane},
                             sort_keys=True))

    def gap(self, gap: Gap) -> None:
        """**A kiosk lane's break, a row of `trials.jsonl`** (the kiosk design §5.7; its plan's Task
        14), written at the boundary before the trial that ends it -- after its number is taken, before
        its start row and its first strobe, never in a frame (`taskd.Session.trials`) -- and flushed
        before returning: `{"kind": "gap", ...}` (`GAP`), the animal as `subject`, and `Gap`'s fields,
        each instant written as the number and as local clock time with its zone, and `seconds`, its
        length. It is no trial: it carries no `index`, `run` or `trial_number`."""
        self._row(TRIALS, json.dumps({
            "kind": GAP, "subject": self.subject,
            "began": gap.began, "began_local": _local(gap.began), "began_from": gap.began_from,
            "ended": gap.ended, "ended_local": _local(gap.ended),
            "seconds": gap.ended - gap.began,
            "after_trial": gap.after_trial, "before_trial": gap.before_trial,
            "others": dict(sorted(gap.others.items())), "idle_s": gap.idle_s,
            "faults": list(gap.faults), "pauses": list(gap.pauses), "restarts": gap.restarts,
            "lab_days": list(gap.lab_days),
        }, sort_keys=True, default=_written))

    def dose(self, kind: str, row: dict) -> None:
        """**One row of a kiosk animal's doses** (`DOSE_ROWS`; the kiosk plan's Task 15): `kind`, one
        of `DOSE_KINDS`, the animal as `subject`, and `row`'s fields as given, **on a line of its
        own** (`_appending`: a last line a killed process left torn is ended first), flushed and
        closed before returning. Written by the kiosk at a boundary, never in a trial's frames.
        Refused (`ValueError`), nothing written: a kind not one of `DOSE_KINDS`, and a row naming
        its own `kind` or `subject`, which are the file's."""
        if kind not in DOSE_KINDS:
            raise ValueError(f"a dose row is one of {', '.join(DOSE_KINDS)}, not {kind!r}")
        if {"kind", "subject"} & set(row):
            raise ValueError("a dose row's kind and subject are the record's own")
        line = json.dumps({"kind": kind, "subject": self.subject, **row}, sort_keys=True,
                          default=_written)
        with _appending(self.directory / DOSE_ROWS) as handle:
            handle.write(line + "\n")

    def configure(self, fixed: dict) -> None:
        """What is fixed for the whole session (P4d-2b spec §6.3): the animal, the
        deployment, the bounded config, the rig, the subject settings and the setup,
        written as `taskd.Session.open` gives them. What varies by run -- the task, its
        values, its layers -- is in `runs.jsonl`."""
        self._row(CONFIG, json.dumps(fixed, indent=2, sort_keys=True, default=_written))

    def run_row(self, event: str, run: int, at: float, **fields: object) -> None:
        """One row of `RUNS`: `event` `"start"` or `"end"`, the run's index, the instant
        on the session's anchored clock with its local time and zone, and the run's own
        fields, written as given -- but a `by` among them, an `Actor` or `None` for
        nobody (`wlx run`'s start row), written as `actor.to_map`'s map or null (b2b spec
        §6)."""
        if "by" in fields:
            fields["by"] = actors.to_map_or_none(fields["by"])
        self._row(RUNS, json.dumps(
            {"event": event, "run": run, "at": at, "at_local": _local(at), **fields},
            sort_keys=True,
            default=_written,
        ))

    def warning(self, *, code: str, detail: str, accepted_in: tuple, session_kind: str,
                by: Actor | None, at: float, how: str, run: int | None) -> None:
        """One accepted warning, as `taskd.Session.accept` gives it, **on a line of its own**: a
        last row a process died writing -- half a line, which a resume leaves out (XC-352's C11)
        -- is ended first, so this row is never glued to it and lost with it (the
        warnings-over-refusals review's I1)."""
        self._row(ACCEPTED_WARNINGS, json.dumps({
            "code": code, "detail": detail, "accepted_in": list(accepted_in),
            "session_kind": session_kind, "by": actors.to_map_or_none(by), "at": at,
            "at_local": _local(at), "how": how, "run": run,
        }, sort_keys=True))

    def change(
        self,
        *,
        change: int,
        kind: str,
        name: str,
        was: object,
        now: object,
        by: Actor | None,
        at: float,
        trial_number: int,
        run: int | None,
        meaning: dict | None,
        event_code: int | None,
        sequence: int | None = None,
        **detail: object,
    ) -> None:
        """**One row of the change log** (`parameter_changes.jsonl`; XC-288 §3.4, engine build C3's
        spec §8): one setting one act moved, of one of `KINDS`, from `was` to `now`.

        - `change` is the act's id, from 1, shared by the rows of one act (a revert's); 0 names
          no act, and a revert's `moment` reads it as a run's start.
        - `at` is the instant it applied, on the session's anchored clock, written as the number
          and as local clock time with its zone, as a control row's is: the rig's bookkeeping, of
          no stated accuracy (XC-383), never a time on the recording's clock.
        - `trial_number` is the first trial it applies to, as that trial's line and its
          `TRIAL_NUMBER` escape number it; `run` the run it happened in.
        - `meaning` is the setting's declared meaning with the way this change went and its step
          (`taskd.Session._meaning`), or `None` on a row naming no task setting: a ceiling's, and
          every clear and switch.
        - `by` is who made it, an `Actor`, written as `actor.to_map`'s map, or `None`, null.
        - `offered` is written empty and `odds` null, until a later build and build D fill them
          (XC-288 §3.4, §4.5).
        - `event_code` is the number the act strobed, `null` when it strobed nothing (XC-321 ask
          1). **`sequence` is on a row of the kinds that strobe `PARAM_CHANGED` alone**
          (`STROBED`): it joins the n-th such row to the n-th such code. The `PARAM_CHANGE`
          escape is to carry that number and nothing else, the values living here (S2 §5.2);
          until XC-008 the payload-less word goes out, so the join is by count.
        - `detail` is the kind's own fields, written as given: a hand-back's `to`, a range's
          `from` and `block`, a revert's `moment`, and a clear's and a switch's control-row
          fields (`CONTROLS`).

        A value is written as given, a person's -90 as -90 (the PI, 2026-10-30, "Warn at load");
        `_written` writes what `json` cannot. **A row its readers would refuse is never written**:
        a kind not in `KINDS`, a `sequence` on a kind outside `STROBED` or none on one inside it,
        an empty `name` (wl-preproc leaves out a row naming nothing), and a `change` that is not a
        whole number from 1 each raise `ValueError` here, before the file is opened -- reached by
        no input, since every caller passes its own literal kind and the session's own counters.
        """
        if kind not in KINDS:
            raise ValueError(f"a change row's kind is one of {', '.join(KINDS)}, not {kind!r}")
        if (sequence is None) == (kind in STROBED):
            raise ValueError(
                f"a {kind} row carries a sequence exactly when its kind strobes PARAM_CHANGED "
                f"({', '.join(STROBED)}), and it was given {sequence!r}"
            )
        if not isinstance(name, str) or not name:
            raise ValueError(f"a change row names what it moved, and {name!r} names nothing")
        if isinstance(change, bool) or not isinstance(change, int) or change < 1:
            raise ValueError(f"a change id is a whole number from 1, not {change!r}")
        row = {
            "change": change, "kind": kind, "name": name, "was": was, "now": now,
            "by": actors.to_map_or_none(by), "at": at, "at_local": _local(at),
            "trial_number": trial_number, "run": run, "meaning": meaning, "offered": [],
            "odds": None, "event_code": event_code, **detail,
        }
        if sequence is not None:
            row["sequence"] = sequence
        self._row(CHANGES, json.dumps(row, sort_keys=True, default=_written))

    def control(
        self,
        kind: str,
        by: Actor | None,
        at: float,
        trial_index: int,
        *,
        event_code: int | None,
        **detail: object,
    ) -> None:
        """One console control, as it happened (P4d-2b spec §5.1).

        `at` is the instant `taskd` acted on it, **on the session's anchored clock**
        (`Session.wall_now`), written as the number and as local clock time with its
        zone, as `welfare_note` writes its instants. `trial_index` is the trial it
        happened in or, between trials, the trial about to run. `event_code` is the number
        the act strobed, `null` in the row when it strobed nothing (a note, a schedule, a
        pause the allocation has no code for), written on every row so wl-preproc joins a
        row to its code by it (XC-321 ask 1, the PI's approval 2026-10-18). `detail` is the
        row's own fields -- a mark's frame and its three instants, a schedule's target --
        written as given and never interpreted here."""
        self._row(CONTROLS, json.dumps(
            {
                "kind": kind,
                "by": actors.to_map_or_none(by),
                "at": at,
                "at_local": _local(at),
                "trial_index": trial_index,
                "event_code": event_code,
                **detail,
            },
            sort_keys=True,
            default=_written,
        ))

    def refusal(
        self,
        name: str,
        asked: float,
        by: Actor | None,
        why: str,
        trial_index: int,
        session_seconds: float,
    ) -> None:
        """A welfare-bounded write the session refused, kept durably (PI,
        2026-09-19).

        **Because telemetry is lossy by design and this is not a telemetry-shaped
        fact.** A refusal reached `link.Refused` and nothing else, so an attempt to
        set a dose above its limit left no trace at all unless a console happened to
        be attached at that moment and happened to still hold the row (S9a §9 caps
        the feed at `link.REFUSAL_HISTORY`). "Somebody tried to give this animal
        four times its volume" is exactly the kind of thing asked months later, and
        it is answered from the record or not at all.

        **Ceiling-bounded names only**, which `taskd.Session._command` decides. A
        mistyped task-parameter name is a slip at a keyboard, not a welfare event,
        and writing every one of those here would bury the rows that matter.

        **`trial_index` and `session_seconds` place it, and nothing else does.** A
        row whose own reason for existing is "this is asked months later" has to say
        *when* within the session, or a reader has only an ordering. `session_seconds`
        is `taskd.Session.now()` -- the frame-derived clock the trials are timed on,
        not a wall clock: a wall clock here would invite someone to align a refusal to
        the neural recording, which is exactly what a change row's `sequence` (`change`)
        exists to do properly and this cannot. (It was also the clock `chair_seconds`
        and the out-of-cage ceiling read, until P4d-2a moved every welfare duration to
        the wall -- spec §10. This row stays on the frame clock: it places a refusal
        among trials, and bounds nothing.)

        No `sequence`, unlike a change row: that number exists to join a
        change to the `PARAM_CHANGE` escape on the recording clock, and a change
        that did not happen strobes nothing.

        **Bounded at `REFUSAL_LOG_LIMIT`, oldest kept** (PI, 2026-09-19). Past the
        limit this returns having touched no file at all, which is the half of the
        bound that is about the inter-trial write load rather than the file's size.
        What was dropped is counted and `close` writes one notice row for it; see
        that constant for why the oldest are the ones worth keeping.
        """
        if self._refusals_written >= REFUSAL_LOG_LIMIT:
            self._refusals_dropped += 1
            return
        self._refusals_written += 1
        self._row(REFUSALS, json.dumps(
            {
                "name": name,
                "asked": asked,
                "by": actors.to_map_or_none(by),
                "why": why,
                "trial_index": trial_index,
                "session_seconds": session_seconds,
            },
            sort_keys=True,
        ))

    def close(self) -> None:
        """The end of a run: the notice for refusals dropped since the last one, then
        the trial file. **Called once per run, and again when the session ends**; a
        close with nothing to write or close does nothing.

        **The notice row carries `truncated`**, which no refusal row does, so the two
        are told apart by shape. `kept` is the session's count so far and `dropped` the
        run's, and the drop count starts again after it, so each notice says what its
        own run lost. A session nobody flooded gets none: evidence of a cap that
        appeared on every session would stop being read.

        A crash hard enough to skip this leaves the kept rows and no notice -- the
        tail-loss this module's docstring accepts everywhere else."""
        if self._refusals_dropped:
            self._row(REFUSALS, json.dumps(
                {
                    "truncated": True,
                    "kept": self._refusals_written,
                    "dropped": self._refusals_dropped,
                    "limit": REFUSAL_LOG_LIMIT,
                    "why": (
                        "this session refused more welfare-bounded writes "
                        "than the record keeps; the earliest are kept "
                        "because a flood is a fault and a genuine mistake "
                        "comes first"
                    ),
                },
                sort_keys=True,
            ))
            self._refusals_dropped = 0
        if self._trials is not None:
            self._trials.close()
            self._trials = None
        if self._starts is not None:
            self._starts.close()
            self._starts = None

    def _row(self, name: str, line: str) -> None:
        """**Row `line` (JSON, no newline) of file `name`, the record's one way to a file** (the kiosk
        plan's Task 15b): written (`write`), or, for a kiosk lane, handed to its keeper, which writes
        it or carries it on the kiosk's session log (`keeper`)."""
        keeper = self.keeper
        if keeper is None:
            self.write(name, line)
        else:
            keeper.row(name, line, self.write)

    def write(self, name: str, line: str) -> None:
        """**The write itself**, as each row was always written, flushed before returning; raises the
        disk's `OSError`. `trials.jsonl` and `trial_starts.jsonl` are kept open from a run's first
        trial to its close (`close`), each opened on a line of its own (`_appending`); a handle a
        write failed on is let go, so the next write opens the file afresh. `warnings.jsonl` ends a
        torn last line first (`warning`); `config.json` is written whole; every other file is opened,
        appended to and closed."""
        if name == TRIALS or name == TRIAL_STARTS:
            handle = self._trials if name == TRIALS else self._starts
            try:
                if handle is None:
                    handle = _appending(self.directory / name)
                    if name == TRIALS:
                        self._trials = handle
                    else:
                        self._starts = handle
                handle.write(line + "\n")
                handle.flush()
            except OSError:
                if handle is not None:
                    if name == TRIALS:
                        self._trials = None
                    else:
                        self._starts = None
                    try:
                        handle.close()
                    except OSError:
                        pass
                raise
            return
        path = self.directory / name
        if name == CONFIG:
            with _opened(path, "w") as handle:
                handle.write(line)
            return
        if name == EYE_MAPS or name == EYES_USED:
            # A last row a process died writing is ended first, as below (`_appending`).
            with _appending(path) as handle:
                handle.write(line + "\n")
            return
        if name == ACCEPTED_WARNINGS:
            # A last row a process died writing -- half a line, which a resume leaves out (XC-352's
            # C11) -- is ended first, so this row is never glued to it and lost with it.
            torn = path.exists() and path.read_bytes()[-1:] not in (b"", b"\n")
            with _opened(path, "a") as handle:
                handle.write(("\n" if torn else "") + line + "\n")
            return
        with _opened(path, "a") as handle:
            handle.write(line + "\n")

    def sync(self, name: str) -> None:
        """**File `name`'s rows on the disk itself**, not only in the system's buffers (`os.fsync`):
        for a row that must outlast a power cut before what follows it is done -- a token exchange's,
        before its reward is commanded (the reward structure plan's Task 16; the controller's ruling
        F8). A kiosk lane's rows are its keeper's to write, so nothing here; raises the disk's
        `OSError`."""
        if self.keeper is not None:
            return
        handle = os.open(self.directory / name, os.O_RDONLY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)

    def __enter__(self) -> SessionRecord:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
