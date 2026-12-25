"""A stranded session's folder read back for a resume (XC-026 spec §3, §4, §8a).

**Pure.** It reads files and returns a `Restoration`, or raises `Unresumable` saying why.
It decides nothing about welfare: `Session.resume` and `Welfare` apply what it read, and
`Service._resume` decides whether to. The departure comes in from `stranded.find`, the
one reader of `welfare_notes.jsonl`.

**Every number comes from `trial_starts.jsonl`** (§8a item 1). A trial that died mid-trial
started, and strobed its number, with no `trials.jsonl` line, so no number it took is
issued again. **The fluid comes from the lines and the hand rewards** (§4). A trial that
died has no line, so its reward, if any, is not counted, and the supplement errs larger.
A record that cannot give the fluid so far cannot be resumed: it is never taken as zero.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from wl_xcon import actor as actors
from wl_xcon import link as _link
from wl_xcon.declarations import is_reward_setting
from wl_xcon.findings import SESSION_KINDS
from wl_xcon.levels import Levels, task_name
from wl_xcon.library import declared, valid_name
from wl_xcon.record import (
    ACCEPTED_WARNINGS, CONTROLS, KINDS, RUNS, STROBED, TRIAL_STARTS, XCON_DIRNAME,
)
from wl_xcon.simulate import Tally
from wl_xcon.task import RIGHT, Outcome
from wl_xcon.warnlist import Entry
from wl_xcon.welfare import OUT_OF_CAGE

#: The numbers a run's start row records (`Session.run`), which a resume continues from.
RUN_NUMBERS = ("run_in_session", "run_in_task", "task_in_session")

#: Why a record written before XC-026 cannot be resumed, said once, for the page.
PREDATES = (
    "its record was written before the rig recorded each trial's fluid (XC-026), so its "
    "fluid so far cannot be known; end it with its return instead"
)

#: Why a record written before engine build B cannot be resumed, said once, for the page.
PREDATES_KINDS = (
    "its record was written before sessions said what they are for (engine build B), so what "
    "it is for is unknown; end it with its return instead"
)


class Unresumable(Exception):
    """A folder that cannot be resumed; its message says why, for the page."""


class _Damaged(Exception):
    """A `warnings.jsonl` row that is not what `SessionRecord.warning` writes: left out of a
    resume, its message saying why (XC-352's C11)."""


def _cut(error: Exception) -> str:
    """What a reader said of a record it could not read, cut to `link.TEXT_LIMIT` characters
    and "…" as the file's quoted values are (`link._quoted`), shown as it is: why a session
    cannot be resumed is `Stranded.why`, on every idle frame and the page's banner, and a
    parser's message can quote what it could not read -- `float()`'s quotes all of it, and
    an `OSError`'s the whole path (XC-299)."""
    return _link.cut(str(error), _link.TEXT_LIMIT)


@dataclass(frozen=True)
class LastRun:
    """**A session's last run, as its record left it** (the pop-out search build's Task 6), for a
    resumed session's next run to go on from (`taskd.Session.run`) and for the start of a later
    session's run to show (`Service._preflight`): its session, its index, its `runs.jsonl` start
    row and its end row (`None` where its record holds none: its process was killed), and its own
    rows of `trials.jsonl`, `parameter_changes.jsonl` and `controls.jsonl`, each in the order
    written. **Read, never judged here**: what they mean is the task's (`taskd.went_on`), which
    this module never loads."""

    session_id: str
    run: int
    start: dict
    end: dict | None
    lines: tuple
    changes: tuple
    controls: tuple
    #: **The session's run before it, read back the same way**, and so on to its first (the kiosk
    #: plan's Task 12 re-review, I3), or `None`: what a block's count walks back through, a restart
    #: after a restart (`taskd._stage_carry`). Read for a stranded session's last run alone.
    before: "LastRun | None" = None


#: **The key a run that goes on writes its token bank's start under** (the token design's §10, item
#: T6; the reward structure plan's Task 16), on its `runs.jsonl` start row: `BankCarried.as_record`.
TOKENS_KEY = "tokens_from"
#: **The controls rows a token balance is read back from**: an exchange's (`taskd.Session.
#: _exchange_row`), and a person's hand tokens (the plan's Task 17), each naming its trial.
EXCHANGE_ROW = "exchange"
HAND_TOKENS_ROW = "tokens"
#: **A person's pay-out of the tokens held** (`taskd.Session._payout_row`; the PI, 2026-12-20): an
#: exchange no line holds, so a resume counts every one's mL as given, and one naming a trial after
#: the last line starts a run that goes on from what it kept.
PAYOUT_ROW = "payout"
#: **Tokens held and lost unpaid** (`taskd.Session._lose_held`; the PI, 2026-12-20): the held run's
#: tokens, lost as the next run started or the session closed.
TOKENS_LOST_ROW = "tokens_lost"
#: **The key a run that ended holding tokens writes what their pay-out would pay under** (XC-823; the
#: reward structure plan's Task 18), on its `runs.jsonl` end row: each balance up to the one held
#: with the last trial's exchange entry for it, every field.
HELD_EXCHANGE = "held_exchange"


@dataclass(frozen=True)
class HeldAfter:
    """**Tokens a run held for a pay-out, still held when its process stopped** (XC-823): the run,
    the count, and each exchange entry its end row recorded, by balance, as written."""

    run: int
    balance: int
    exchange: tuple


def held_after(run: "LastRun | None") -> "HeldAfter | None":
    """**What a session stopped between runs still held for a pay-out** (XC-823; the reward
    structure plan's Task 18): its last run's end row's `tokens_held`, less what a pay-out after the
    run kept (`payout` rows naming no trial, each leaving `kept`), and nothing once a `tokens_lost`
    row says they were lost; `None` where nothing is held. Read, never judged: `taskd.Session.resume`
    holds them again, as the run's end left them."""
    if run is None or run.end is None:
        return None
    balance = run.end.get("tokens_held") or 0
    if not isinstance(balance, int) or isinstance(balance, bool) or balance <= 0:
        return None
    for row in run.controls:
        if row.get("kind") == PAYOUT_ROW and row.get("trial_number") is None:
            balance = int(row["kept"])
        elif row.get("kind") == TOKENS_LOST_ROW:
            balance = 0
    if balance <= 0:
        return None
    return HeldAfter(run.run, balance, tuple(run.end.get(HELD_EXCHANGE) or ()))


def held_killed(run: "LastRun | None") -> "HeldAfter | None":
    """**What a run killed mid-run still had in its token bank** (the final review's I-1): a run of a
    task declaring tokens (its start row's `TOKENS_KEY`) with no end row, its balance as
    `bank_carried` reads it back; `None` where nothing is held. No end row recorded exchange entries
    for them, so none are given. Read, never judged: `taskd.Session.resume` holds them again, so a
    run that goes on from it carries them and any other run's start loses them, recorded."""
    if run is None or run.end is not None or TOKENS_KEY not in run.start:
        return None
    balance = bank_carried(run).balance
    return HeldAfter(run.run, balance, ()) if balance > 0 else None


@dataclass(frozen=True)
class BankCarried:
    """**What a run that goes on starts its token bank from** (item T6): the balance and the count
    of completed trials an every-N exchange counts by, read from the stopped run's record
    (`bank_carried`)."""

    balance: int
    completed: int

    def as_record(self) -> dict:
        return {"balance": self.balance, "completed": self.completed}


def bank_carried(run: LastRun) -> BankCarried:
    """**The stopped run's token balance and completed trials, from its record** (the token design's
    §10, item T6; the reward structure plan's Task 16): from what its own start row carried
    (`TOKENS_KEY`, a restart after a restart), the last line's `end` and each line counted toward its
    condition; then, in the order written, each row after its last line -- an exchange's whose
    trial has no line, its tokens kept and its completed count (spent, never paid again), and a
    person's hand tokens before a trial that has no line (the controller's ruling F25), and a person's
    pay-out before one, its tokens kept (the PI's ruling of 2026-12-20). **Never
    zero for a run that had tokens.** **An interlude's lines** (`record.INTERLUDE`: a rerun of the
    calibration dots in the middle of the run) hold none of it and are passed over, their trial
    numbers too, so a hand token or a pay-out made before a rerun is not taken for one a later line
    of the run counted. A trial in flight's own changes, never on a line, are not
    restored; `Session.resume` says how many trials' may be missing (`in_flight`)."""
    opened = run.start.get(TOKENS_KEY) or {}
    balance = int(opened.get("balance", 0))
    completed = int(opened.get("completed", 0))
    last = 0
    for line in run.lines:
        if line.get("interlude") is not None:
            continue
        held = line.get("tokens")
        if held is not None:
            balance = int(held["end"])
        completed += line.get("counting") == "counted"
        last = max(last, int(line.get("trial_number") or 0))
    for row in run.controls:
        number = row.get("trial_number")
        if number is None and row["kind"] in (PAYOUT_ROW, TOKENS_LOST_ROW):
            # **After the run, between runs** (the final review's I-1): a pay-out of the tokens held
            # keeps its `kept`, and their loss leaves none.
            balance = int(row["kept"]) if row["kind"] == PAYOUT_ROW else 0
            continue
        if not isinstance(number, int) or number <= last:
            continue
        if row["kind"] == EXCHANGE_ROW:
            balance, completed = int(row["kept"]), int(row["completed"])
        elif row["kind"] == PAYOUT_ROW:
            balance = int(row["kept"])
        elif row["kind"] == HAND_TOKENS_ROW:
            balance += int(row["count"])
    return BankCarried(balance, completed)


def in_flight(run: "LastRun | None", starts: list) -> int:
    """**How many trials of `run` started and wrote no line** (item T6): its `trial_starts.jsonl`
    rows, `starts`, whose trial number no line of it holds -- the trial its process was stopped in,
    whose token changes are not restored. 0 for none. A calibration dot's among them is none of
    these: it changes no token (its row's `trial_in_run` is 0, `Levels.start_aside`)."""
    if run is None:
        return 0
    lined = {line.get("trial_number") for line in run.lines}
    return len({row.get("trial_number") for row in starts
                if row.get("run") == run.run and row.get("trial_number") not in lined
                and row.get("trial_in_run") != 0})


def _exchanged_unlined(controls: list, lines: list) -> list:
    """Each exchange row whose trial wrote no line (`bank_carried`): its mL charged before its
    reward was commanded and on no line's `fluid_ml`, so a resume counts it as given (the token
    design's §10)."""
    lined = {(line.get("run"), line.get("trial_number")) for line in lines}
    return [row for row in controls if row["kind"] == EXCHANGE_ROW
            and (row.get("run"), row.get("trial_number")) not in lined]


@dataclass(frozen=True)
class Restoration:
    session_id: str
    subject: str
    deployment: str
    view: str
    session_kind: str
    subject_settings: str
    bounds_at_open: dict
    already_today: float | None
    #: The recorded departure, or `None` for a kiosk lane, whose animal never left its cage.
    departure: float | None
    commanded: float
    last_reward_at: float | None
    levels: Levels
    run_index: int | None
    sequence: int
    bounded: dict
    last_written_at: float
    #: Whether its runs were ended (End session's `end` row) before its process stopped.
    ended: bool
    #: How its last run ended, as `Session.stopped_because` and `stop_kind` say it.
    stopped_because: str
    stop_kind: str | None
    #: Each warning the session accepted, as `Session.warnings` gives it.
    accepted: tuple
    #: Why each damaged `warnings.jsonl` row was left out of `accepted` (the PI, 2026-10-11,
    #: XC-352's C11): its warning is asked again at the session's next run, if it runs again
    #: (one resumed waiting for its return runs none), and `Session.resume` says so.
    damaged: tuple = ()
    #: The id of the calibration `config.json` names, the one the session opened on, or `None`
    #: for none: `Service._resume` warns when the service now runs another (the
    #: warnings-over-refusals review's I2).
    calibration: str | None = None
    #: The half-IPD `config.json`'s `setup` names, in cm, and whether it was the nominal one, the
    #: stereoscope the session opened on. `half_ipd_cm` is `None` for a direct-view record, which
    #: has none; `half_ipd_nominal` is `None` there too, and `False` for a stereoscope record
    #: written before XC-352's C6, which opened from a settings file (a missing file was refused
    #: until then). `Service._resume` warns when the rebuilt session runs on another (Task 7's
    #: review, I1).
    half_ipd_cm: float | None = None
    half_ipd_nominal: bool | None = None
    #: The largest `change` id in its change log (engine build C3's spec §8), 0 for none: the
    #: resumed session's next act takes the one after it, so no id names two acts.
    change: int = 0
    #: **Its last run, as its record left it** (`LastRun`; the pop-out search build's Task 6), or
    #: `None` for a session that ran none.
    last_run: LastRun | None = None
    #: **Whether it is a demo's** (demo mode §3.7, §8): its `config.json` carries `demo`.
    #: `Service._resume` refuses one, so a demo is never resumed, only ended (`is_demo`).
    demo: bool = False
    #: **A kiosk lane's files its stopped process left torn** (`lane_rows`; the kiosk plan's Task
    #: 14): of its `trials.jsonl` and `trial_starts.jsonl`, each whose file ends in half a row,
    #: passed over -- how many (`torn`) and which (`torn_files`), for the lane's resume to end on
    #: disk (the Task 14 re-review's R1); none for a rig's record, which fails closed on one.
    torn: int = 0
    torn_files: tuple = ()
    #: **Each of those files' lines that are not rows, every one passed over** (`Rows.passed`; the
    #: Task 14 re-review's R2), by file name, earlier restarts' torn lines and any line damaged
    #: some other way alike; empty for a rig's.
    passed: dict = field(default_factory=dict)
    #: **The reward settings a person set for the last run's task** (the reward structure's item 7;
    #: `taskd.Session._rewarded`), by name, each at the `now` of its last `set` row in the change log
    #: in a run of that task (the PI's ruling R-D, 2026-12-21: a reward setting carries to later
    #: runs of the same task only); empty for none.
    rewarded: dict = field(default_factory=dict)
    #: **Every task's, by the task's content hash** (`versions.task` on each run's start row; the PI's
    #: ruling R-D): what `taskd.Session._rewarded_by` restores, so a later run of any task the
    #: session ran starts from that task's settings.
    rewarded_by: dict = field(default_factory=dict)
    #: **The first trial a person's change to a task's own amount applied to** (the design's §9;
    #: `taskd.Session.task_amounts_changed_from`): the least `trial_number` of a row carrying
    #: `departs_from_task`, or `None` for none.
    task_amounts_changed_from: int | None = None
    #: **How many trials of its last run started and wrote no line** (`in_flight`; the token
    #: design's §10, item T6): whose token changes a resume does not restore, which its `session
    #: resumed` row says.
    in_flight: int = 0


def _rows(directory: Path, name: str, extra: "Mapping[str, Sequence[str]] | None" = None
          ) -> list[dict]:
    """File `name`'s rows, one a line, then those `extra` gives it -- a kiosk lane's rows its file
    does not hold yet (`read`'s `extra`); none where the file is not there."""
    path = directory / name
    owed = [json.loads(line) for line in (extra or {}).get(name, ())]
    if not path.exists():
        return owed
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()] + owed
    except (OSError, ValueError) as error:
        raise Unresumable(f"its {name} cannot be read ({_cut(error)}); end it instead") from error


def _trial(line: dict) -> bool:
    """**Whether a row of `trials.jsonl` is a trial's line**: one with no `kind` is, as every line
    is but a kiosk lane's gap row (`record.GAP`, the kiosk plan's Task 14), which is no trial."""
    return line.get("kind", "trial") == "trial"


@dataclass(frozen=True, slots=True)
class Rows:
    """**A JSONL file's rows, read by the one rule for a file a killed process may have torn**
    (`docs/pitfalls.md` P38; the kiosk plan's Task 14 and its review's I1): `rows`, each line that
    is a row, in order; `passed`, how many lines are not one and were passed over; and
    `torn_last`, whether the file ends inside such a line, with no newline after it -- half a row
    the process writing it was stopped in. A torn line a later process ended on a line of its own
    (`record._appending`, `codelog.append_lines`, or the lane's resume at once, `kiosk.Kiosk._lane`;
    the Task 14 re-review's R1) is one it already passed over: read past by every reader alike,
    and counted in `passed` (its R2)."""

    rows: list
    passed: int
    torn_last: bool


def passing_over(text: str) -> Rows:
    """`text`'s rows by `Rows`' rule: a line that is not a JSON object is passed over, counted."""
    rows: list[dict] = []
    passed, torn_last = 0, False
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        torn_last = not isinstance(row, dict)
        if torn_last:
            passed += 1
        else:
            rows.append(row)
    return Rows(rows, passed, torn_last and not text.endswith("\n"))


def lane_rows(directory: Path, name: str, extra: "Mapping[str, Sequence[str]] | None" = None
              ) -> Rows:
    """**A kiosk lane's per-trial file, read by one rule wherever it is read** (`Rows`): by the
    lane's resume (`_read`), by the next session's carry (`assignment.carried`) and by the kiosk's
    counts. A rig's record fails closed on a torn line (`_rows`); a lane's goes on without it, the
    controller's ruling, warnings over refusals: the line it loses is one trial's, whose number its
    start row or the kiosk's counter still holds and whose fluid the kiosk's `charged` rows floor
    (`kiosk.Kiosk._lane`). None where the file is not there; a file that cannot be read at all is
    `Unresumable`. **Then the rows `extra` gives it** (the kiosk plan's Task 15b): rows of a lane
    its file does not hold yet, carried on the kiosk's session log, each after every row the file
    holds, as it will be written."""
    path = directory / name
    owed = [json.loads(line) for line in (extra or {}).get(name, ())]
    if not path.exists():
        return Rows(owed, 0, False)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        raise Unresumable(f"its {name} cannot be read ({_cut(error)}); end it instead") from error
    read = passing_over(text)
    return Rows(read.rows + owed, read.passed, read.torn_last) if owed else read


def _whole(value: object) -> bool:
    """Whether `value` is a whole number as the record writes one: an `int`, never a `bool`."""
    return isinstance(value, int) and not isinstance(value, bool)


def _changes(directory: Path, extra: "Mapping[str, Sequence[str]] | None" = None) -> list[dict]:
    """**The change log's rows, each as `SessionRecord.change` writes it, or `Unresumable`**
    (engine build C3's spec §8: resume "fails closed on a row without `sequence`; it learns every
    kind in the commit writing the first such row"). A resume continues the session's `sequence`
    and `change` numbers from these rows and its bounded values from its `set` rows, so **a row
    it cannot read fails closed, naming it**, never a guess, as the rest of the record does. A row
    written before engine build C3 has no `kind` and no `change`, and is a `set`, the only kind
    there was. Refused: a row that is not an object; a `kind` that is not one of `record.KINDS`;
    a row of a kind that strobes `PARAM_CHANGED` (`record.STROBED`), or with no kind, without a
    whole-number `sequence`, which joins it to its code; and a `change` that is not a whole
    number from 1, on a row with a kind or any row holding one."""
    rows = _rows(directory, "parameter_changes.jsonl", extra)
    for number, row in enumerate(rows, start=1):

        def damaged(what: str) -> Unresumable:
            return Unresumable(
                f"its parameter_changes.jsonl row {number} {what}, so the changes it records "
                f"cannot be read back; end it instead"
            )

        if not isinstance(row, dict):
            raise damaged("is not a row")
        if "kind" in row and row["kind"] not in KINDS:
            raise damaged(f"is of the kind {_link._quoted(row['kind'])}, which the rig never "
                          f"writes")
        if row.get("kind", "set") in STROBED and not _whole(row.get("sequence")):
            raise damaged("strobed PARAM_CHANGED and holds no whole-number sequence joining it "
                          "to its code")
        if ("kind" in row or "change" in row) and not (
            _whole(row.get("change")) and row["change"] >= 1
        ):
            raise damaged("holds no change id, a whole number from 1")
    return rows


def _of(row: dict, task: str, name: str | None) -> bool:
    """Whether the start row `row` is a run of the task file named `task`, declaring `name` (the
    paradigms design §5.9): **a row with `task_file`**, written since the paradigms build, by its
    `task`, the declared name, against `name` -- so a task file renamed under one name is found --
    and, for a task declaring none, by its `task_file`'s file name; **an older row**, whose `task`
    is the path it was given, by its file name, as before. Never the one by the other (Review
    Focus 3), so a row written while its task declared no name is not found once the task
    declares one other than its stem (pitfalls P50)."""
    if "task_file" in row:
        if name:
            return row.get("task") == name
        return Path(str(row.get("task_file"))).name == task
    return Path(str(row.get("task"))).name == task


def _counted_as(task: str, read: dict[str, str]) -> str:
    """**The task a row's `task` is counted as in the session's levels** (the paradigms design
    §5.9; the whole-build review's Minor 4): a declared name, as a new row writes it, is itself;
    **an old row's path** (a row written before the paradigms build) is the name the file there
    declares now, **read with the parser and never run** (`library.declared`; the re-review's
    ruling: `stranded.find` reads the record at every `wlx taskd` start), so a task whose declared
    name is not its file's stem is one task across the upgrade; a path whose file declares no
    name the parser reads, or is gone, is its stem (`levels.task_name`), as before. `read` holds
    each path's answer for one read of the record, never across reads.

    **Its limits** (pitfalls P50; XC-711): an old row whose file has since been renamed, under a
    declared name other than the old file's stem, or whose task is named other than by the
    literal in its `Task(...)` call (which CI refuses), is counted by its stem, a second task. No
    task does so today: each declares its stem (wl-xcon's fixtures, the pop-out)."""
    if task not in read:
        name = task_name(task)
        if Path(task).suffix == ".py":
            said = declared(Path(task)).name
            if said is not None and valid_name(said):
                name = said
        read[task] = name
    return read[task]


def _last(session_id: str, runs: list, lines: list, changes: list, controls: list,
          task: str | None = None, plan: str | None = None, *,
          name: str | None = None, chained: bool = False) -> LastRun | None:
    """**A session's last run, from its record's rows** (`LastRun`; the pop-out search build's
    Task 6) -- its last run of the task file named `task`, declaring `name` (`_of`), playing
    `plan`, where `task` is given -- or `None` for none; `chained`, each run before it too
    (`LastRun.before`)."""
    starts = [row for row in runs if row.get("event") == "start" and (
        task is None or (_of(row, task, name) and row.get("plan") == plan))]
    if not starts:
        return None
    found = None
    for start in (starts if chained else starts[-1:]):
        run = start["run"]
        end = next((row for row in runs if row.get("event") == "end" and row.get("run") == run),
                   None)
        found = LastRun(
            session_id=session_id, run=run, start=start, end=end,
            # A trial's own lines: a kiosk lane's gap rows (`record.GAP`) name no run.
            lines=tuple(line for line in lines if line.get("run") == run and _trial(line)),
            changes=tuple(row for row in changes if row.get("run") == run),
            controls=tuple(row for row in controls if row.get("run") == run),
            before=found,
        )
    return found


def previous(root: Path, subject: str, other_than: str, task: str,
             plan: str | None, *, name: str | None = None) -> LastRun | None:
    """**The animal's previous session's last run of `task`'s `plan`** (the pop-out search build's
    Task 6; its design §3.5, "with yesterday's end shown"), as its record left it, or `None` for
    none: the session folders under `root`, newest name first, but `other_than` -- the session the
    run is for -- whose `config.json` names `subject`, the first with a run of the task file named
    `task`, declaring `name` (`None` for a task declaring none; the paradigms design §5.9, `_of`),
    playing `plan`. **A folder it cannot read is passed over**, never a refusal: what it finds is
    shown, and decides nothing."""
    try:
        folders = sorted((path for path in Path(root).iterdir()
                          if path.is_dir() and path.name != other_than),
                         key=lambda path: path.name, reverse=True)
    except OSError:
        return None
    for folder in folders:
        directory = folder / XCON_DIRNAME
        try:
            config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
            if not isinstance(config, dict) or config.get("subject") != subject:
                continue
            found = _last(folder.name, _rows(directory, RUNS), _rows(directory, "trials.jsonl"),
                          _changes(directory), _rows(directory, CONTROLS), task, plan,
                          name=name)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, Unresumable):
            continue
        if found is not None:
            return found
    return None


def _accepted(row: dict, number: int, session_kind: str) -> tuple:
    """Row `number` of `ACCEPTED_WARNINGS`, as `SessionRecord.warning` writes it, read back as
    `Session.warnings` gives it -- or `_Damaged`, naming the field that is not what that method
    writes (the engine B plan, call 12). **Nothing is coerced**, as `Service._resume` says of
    the rest of the record: a damaged row is not what anyone accepted, so it is left out and
    its warning asked again (`_warnings`; XC-352's C11), never restored as a guess."""

    def damaged(what: str) -> _Damaged:
        return _Damaged(f"its {ACCEPTED_WARNINGS} row {number} {what}")

    if not isinstance(row, dict):
        raise damaged("is not a row")
    missing = [name for name in ("code", "detail", "accepted_in", "session_kind", "by", "at")
               if name not in row]
    if missing:
        raise damaged(f"has no {missing[0]!r}")
    code, detail, kinds, by, at = (
        row[name] for name in ("code", "detail", "accepted_in", "by", "at")
    )
    if not isinstance(code, str):
        raise damaged("has a code that is not text")
    if not isinstance(detail, str):
        raise damaged("has a detail that is not text")
    if not isinstance(kinds, list) or not all(kind in SESSION_KINDS for kind in kinds):
        raise damaged("has an accepted_in that is not a list of training, piloting or recording")
    # **Held to what `Entry` refuses** (the engine B final review): `Session.resume` builds one
    # from each row, after it restores the departure, so a row it would refuse is found damaged
    # here, left out of the resume and its warning asked again, never an exception out of a resume.
    try:
        Entry(code, detail, tuple(kinds))
    except (TypeError, ValueError) as error:
        raise damaged(f"is not a warning as the rig lists one ({_cut(error)})") from error
    if row["session_kind"] != session_kind:
        # Quoted cut (the engine B final review): this sentence is shown on every idle frame.
        raise damaged(
            f"has a session_kind of {_link._quoted(row['session_kind'])}, and its config.json "
            f"says the session is for {session_kind!r}"
        )
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at):
        raise damaged("has an at that is not a finite number")
    try:
        accepted_by = None if by is None else actors.from_map(by)
    except actors.NotAnActor as error:
        raise damaged(f"has a by that is not an actor's map or null ({_cut(error)})") from error
    return (code, detail, tuple(kinds), accepted_by, float(at))


def _warnings(directory: Path, session_kind: str,
              extra: "Mapping[str, Sequence[str]] | None" = None) -> tuple[tuple, tuple]:
    """What the session accepted (`ACCEPTED_WARNINGS`), each row as `Session.warnings` gives it,
    and why each damaged row was left out: **a damaged row never makes the record unresumable**
    (the PI, 2026-10-11, XC-352's C11; it did until then) -- its warning is not carried, so it is
    asked again at the session's next run, if it runs again, the safe direction. A row is
    numbered among the file's non-blank lines; half a line, from a process that died writing
    it, is one that is not JSON. A file that cannot be read at all is still `Unresumable`."""
    path = directory / ACCEPTED_WARNINGS
    owed = list((extra or {}).get(ACCEPTED_WARNINGS, ()))
    if not path.exists() and not owed:
        return (), ()
    try:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines()
                 if line.strip()] if path.exists() else []
    except (OSError, ValueError) as error:
        raise Unresumable(
            f"its {ACCEPTED_WARNINGS} cannot be read ({_cut(error)}); end it instead") from error
    lines += owed
    accepted, damaged = [], []
    for number, line in enumerate(lines, start=1):
        try:
            try:
                row = json.loads(line)
            except ValueError as error:
                raise _Damaged(
                    f"its {ACCEPTED_WARNINGS} row {number} is not JSON ({_cut(error)})") from error
            accepted.append(_accepted(row, number, session_kind))
        except _Damaged as why:
            damaged.append(f"{why}, so it is not carried and its warning is asked again at the "
                           f"session's next run, if it runs again")
    return tuple(accepted), tuple(damaged)


def read(directory: Path, departure: float | None, *, lane: bool = False,
         extra: "Mapping[str, Sequence[str]] | None" = None) -> Restoration:
    """The session at `directory` (its `xcon` folder), left at `departure`, read back.
    **Fails closed**: whatever its record makes raise is `Unresumable`, naming it, so a
    record nobody can read is never resumed and never stops `wlx taskd`, whose start
    reads every stranded folder through here (`stranded.find`).

    **Or a kiosk lane's record** (`lane`; the kiosk plan's Task 12), `<session_id>/<animal>/xcon/`,
    read back as its kiosk resumes it after a restart (`kiosk.Kiosk`): its `config.json` names the
    kiosk's session and its own animal, and `departure` is `None`, since its animal never left its
    cage. **With `extra`, a lane's rows its files do not hold yet** (the kiosk plan's Task 15b): by
    file, each row as its file would hold it (`record.line_of`), carried on the kiosk's session log
    while the file refused it, read after the file's own rows; `config.json`'s, the whole file in
    its place."""
    directory = Path(directory)
    if lane and departure is not None:
        raise ValueError("a kiosk lane's animal never left its cage, so its record has no departure")
    if extra and not lane:
        raise ValueError("only a kiosk lane's record has rows carried on a kiosk's session log")
    try:
        return _read(directory, departure, lane, extra)
    except Unresumable:
        raise
    except Exception as error:  # noqa: BLE001 -- fail closed: an unreadable record is not resumed
        raise Unresumable(
            f"its record cannot be read ({type(error).__name__}: {_cut(error)}); end it instead"
        ) from error


def _read(directory: Path, departure: float | None, lane: bool = False,
          extra: "Mapping[str, Sequence[str]] | None" = None) -> Restoration:
    extra = extra or {}
    try:
        owed_config = extra.get("config.json")
        config = json.loads(owed_config[-1] if owed_config else
                            (directory / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Unresumable(
            f"its config.json cannot be read ({_cut(error)}); end it instead"
        ) from error
    # The final review's M5: a folder copied under another name is not that session.
    # Its value quoted cut (`link._quoted`; the engine B final review), as the session kind's
    # below: this sentence is `Stranded.why`, shown on every idle frame and the page's banner.
    # The folder's name too (XC-299's review), which a file system lets run to 255 characters.
    if lane:
        # A lane's folder is its animal's, under the kiosk's session folder (the kiosk plan's Call 6).
        if (str(config["session_id"]) != directory.parent.parent.name
                or str(config["subject"]) != directory.parent.name):
            raise Unresumable(
                f"its config.json names session {_link._quoted(config['session_id'])} and animal "
                f"{_link._quoted(config['subject'])}, and its folder is "
                f"{_link._quoted(directory.parent.parent.name)}/"
                f"{_link._quoted(directory.parent.name)}, so it is not the lane it records")
    elif str(config["session_id"]) != directory.parent.name:
        raise Unresumable(
            f"its config.json names session {_link._quoted(config['session_id'])} and its folder "
            f"is {_link._quoted(directory.parent.name)}, so it is not the session it records; "
            f"end it instead"
        )
    if lane:
        # Each file whose last line its stopped process left half written, newly passed over; a
        # torn line an earlier restart already passed over is read past and not said again (the
        # Task 14 review's M8).
        read = {name: lane_rows(directory, name, extra) for name in (TRIAL_STARTS, "trials.jsonl")}
        starts, lines = read[TRIAL_STARTS].rows, read["trials.jsonl"].rows
        torn_files = tuple(name for name, r in read.items() if r.torn_last)
        passed = {name: r.passed for name, r in read.items()}
    else:
        starts, lines = _rows(directory, TRIAL_STARTS), _rows(directory, "trials.jsonl")
        torn_files, passed = (), {}
    # A kiosk lane's gap rows are no trial's (`record.GAP`): no fluid, no number.
    lines = [line for line in lines if _trial(line)]
    if (
        "already_delivered_today" not in config
        or any("fluid_ml" not in line for line in lines)
        or (lines and not starts)
    ):
        raise Unresumable(PREDATES)
    # What a resume compares the animal's bounds with (plan ruling 3), so it must be there.
    bounds = config.get("bounds")
    if not (
        isinstance(bounds, dict)
        and isinstance(bounds.get("ceilings"), dict)
        and isinstance(bounds.get("minima"), dict)
    ):
        raise Unresumable(
            "its config.json does not hold the bounds it opened with, as ceilings and "
            "minima, so whether they have changed cannot be checked; end it instead"
        )
    session_kind = config.get("session_kind")
    if session_kind is None:
        raise Unresumable(PREDATES_KINDS)
    if session_kind not in SESSION_KINDS:
        raise Unresumable(
            f"its config.json says the session is for {_link._quoted(session_kind)}, which is not "
            f"training, piloting or recording; end it instead"
        )
    runs = _rows(directory, RUNS, extra)
    run_rows = [row for row in runs if row["event"] == "start"]
    controls = _rows(directory, CONTROLS, extra)
    ends = [row for row in controls if row["kind"] == "end"]
    changes = _changes(directory, extra)
    # Only the kinds that strobed `PARAM_CHANGED` carry `sequence` (engine build C3's spec §8): a
    # clear and a switch strobe nothing.
    strobed = [row for row in changes if row.get("kind", "set") in STROBED]

    hand = [row for row in controls if row["kind"] == "reward"]
    # **Every trial's line, an interlude's among them** (`record.INTERLUDE`; the eye-calibration
    # block's design §9): a rerun's dots were paid, so their fluid is the session's, though they are
    # no trial of the run they stepped aside from.
    commanded = sum(float(line["fluid_ml"]) for line in lines)
    commanded += sum(float(row["ml"]) for row in hand)
    # **A token exchange whose trial wrote no line** (the token design's §10, item T6): charged as
    # given, once -- its row was on the disk before its reward was commanded, and a line that holds
    # it counts it already.
    commanded += sum(float(row["ml"]) for row in _exchanged_unlined(controls, lines))
    # **A person's pay-out of the tokens held** (the PI, 2026-12-20): on no line, ever -- paid at a
    # boundary before a trial, or after a run -- so each is counted from its synced row, once.
    paid_out = [row for row in controls if row["kind"] == PAYOUT_ROW]
    commanded += sum(float(row["ml"]) for row in paid_out)
    instants = [line["last_reward_at"] for line in lines if line["last_reward_at"] is not None]
    instants += [row["at"] for row in hand if row["at"] is not None]
    instants += [row["at"] for row in paid_out if row["at"] is not None]

    # The run and task numbers each start row recorded, the largest of each (the final
    # review's I3). Never counted from the rows: a run that raised after `start_run` and
    # before its row took numbers no row holds, and a count would issue them again. Its
    # row is written before the run's first strobe, so every run number strobed is here.
    # Trials and blocks are taken from the starts, the largest of each.
    levels = Levels()
    read: dict[str, str] = {}

    def counted(task: str) -> str:
        return _counted_as(task, read)

    for row in run_rows:
        if any(key not in row for key in RUN_NUMBERS):
            raise Unresumable(
                f"its runs.jsonl start row for run {_link._quoted(row['run'])} does not record "
                f"its run and task numbers, so the next run's could repeat one in the "
                f"recording; end it instead"
            )
        # **One task, old rows and new** (the paradigms design §5.9): a row with `task_file` names
        # it by its declared name, an older one by its path, counted as the task its file loads
        # as now (`counted`; the whole-build review's Minor 4).
        name = levels.task = counted(row["task"])
        levels.runs = max(levels.runs, int(row["run_in_session"]))
        levels.task_runs[name] = max(levels.task_runs.get(name, 0), int(row["run_in_task"]))
        levels.order[name] = max(levels.order.get(name, 0), int(row["task_in_session"]))
        levels.task_trials.setdefault(name, 0)
        levels.task_blocks.setdefault(name, 0)
        levels.task_tallies.setdefault(name, Tally())
    for row in starts:
        name = counted(row["task"])
        levels.trials = max(levels.trials, int(row["trial_number"]))
        levels.blocks = max(levels.blocks, int(row["block_in_session"]))
        levels.task_trials[name] = max(levels.task_trials.get(name, 0), int(row["trial_in_task"]))
        levels.task_blocks[name] = max(levels.task_blocks.get(name, 0), int(row["block_in_task"]))
        # **A trial stepped aside into names a task that may have no run** (`Levels.start_aside`;
        # the eye-calibration block's design §9): a rerun of the calibration dots in a session whose
        # block never ran. Its tally is the session's and that task's, as it was live.
        levels.task_tallies.setdefault(name, Tally())
    tasks = {int(row["trial_number"]): counted(row["task"]) for row in starts}
    for line in lines:
        number = int(line["trial_number"])
        if number not in tasks:
            raise Unresumable(
                f"its trials.jsonl names trial {_link._quoted(number)}, which "
                f"trial_starts.jsonl does not; end it instead"
            )
        for tally in (levels.session_tally, levels.task_tallies[tasks[number]]):
            if line["outcome"] == "hang":
                tally.hangs += 1
            else:
                tally.outcomes[Outcome(line["outcome"])] += 1
            # A drum's repeat is a presentation and no new trial (the PI, 2026-10-18); a line
            # written before engine build C2a has no `drummed`, and was a trial of its own.
            if line.get("drummed"):
                tally.drummed += 1
                right = line["outcome"] != "hang" and Outcome(line["outcome"]) in RIGHT
                tally.right_drummed += right

    # The values the last run started with, then the changes made during it: a change in
    # an earlier run is already in the last start row (`runs.jsonl`'s `bounded`). **The
    # out-of-cage limit is in no start row**, so its latest change, in any run, is carried
    # (the final review's I2): a limit the session lowered is never reverted to the file's.
    run_index = int(run_rows[-1]["run"]) if run_rows else None
    bounded = dict(run_rows[-1]["bounded"]) if run_rows else {}
    # **From `set` rows only** (engine build C3's spec §8): a person's value is the one kind that
    # moves a bounded setting; a hand-back and a range name a task's own setting, and a revert
    # never names a bounded one (engine spec §17.6).
    for change in sorted(strobed, key=lambda c: c["sequence"]):
        if change.get("kind", "set") == "set" and (
            change["name"] == OUT_OF_CAGE
            or (change["run"] == run_index and change["name"] in bounded)
        ):
            bounded[change["name"]] = float(change["now"])
    # **The reward settings a person set, and the mark of a task amount changed** (the reward
    # structure's item 13: `Session.resume` restores them): the last `set` row of each, by its
    # `sequence`, **for each task, by the content hash its run's start row names** (the PI's ruling
    # R-D, 2026-12-21: a setting carries to later runs of the same task only); a revert never names
    # one. The last run's task's are `rewarded`.
    task_of = {row["run"]: (row.get("versions") or {}).get("task") for row in run_rows}
    rewarded_by: dict = {}
    for change in sorted(strobed, key=lambda c: c["sequence"]):
        if change.get("kind", "set") == "set" and is_reward_setting(change["name"]):
            rewarded_by.setdefault(task_of.get(change["run"]), {})[change["name"]] = change["now"]
    rewarded = dict(rewarded_by.get(task_of.get(run_index), {}))
    departed = [int(change["trial_number"]) for change in strobed
                if change.get("departs_from_task") is True]
    # How the last run ended, for the frames and the summary (the final review's M1): its
    # end row's reason, or, with none, that its process died in it. A session that ran no
    # run and was ended says so, as `Session.end_runs` words it.
    stopped_because, stop_kind = "", None
    if run_index is not None:
        end = [row for row in runs if row["event"] == "end" and row["run"] == run_index]
        if end:
            stopped_because, stop_kind = str(end[-1]["stopped_because"]), end[-1]["stop_kind"]
        else:
            stopped_because = (
                f"run {run_index + 1} stopped with its process; its record holds no end for it"
            )
            stop_kind = "fault"
    elif ends:
        # A record written before b2b (2026-10-02) holds a string here, and `actor.read`
        # returns it as written.
        stopped_because = (
            f"session ended by {actors.shown(actors.read(ends[0]['by']))}, before any run"
        )
        stop_kind = "operator"
    accepted, damaged = _warnings(directory, session_kind, extra)
    damaged = damaged + _eye_maps_damaged(directory)
    last_run = _last(directory.parent.name, runs, lines, changes, controls, chained=True)
    return Restoration(
        session_id=str(config["session_id"]),
        subject=str(config["subject"]),
        deployment=str(config["deployment"]),
        view=str(config["setup"]["view"]),
        session_kind=session_kind,
        subject_settings=str(config["versions"]["subject_settings"]),
        bounds_at_open=bounds,
        already_today=config["already_delivered_today"],
        departure=departure,
        commanded=commanded,
        last_reward_at=max(instants) if instants else None,
        levels=levels,
        run_index=run_index,
        sequence=max((c["sequence"] for c in strobed), default=0),
        bounded=bounded,
        last_written_at=max(path.stat().st_mtime for path in directory.iterdir()),
        ended=bool(ends),
        stopped_because=stopped_because,
        stop_kind=stop_kind,
        accepted=accepted,
        damaged=damaged,
        calibration=(config["calibration"].get("id")
                     if isinstance(config.get("calibration"), dict) else None),
        half_ipd_cm=(
            config["setup"]["half_ipd_cm"]
            if isinstance(config["setup"].get("half_ipd_cm"), (int, float))
            and not isinstance(config["setup"]["half_ipd_cm"], bool)
            and math.isfinite(config["setup"]["half_ipd_cm"]) else None),
        half_ipd_nominal=(
            config["setup"]["half_ipd_nominal"]
            if isinstance(config["setup"].get("half_ipd_nominal"), bool)
            else (False if isinstance(config["setup"].get("half_ipd_cm"), (int, float))
                  and not isinstance(config["setup"]["half_ipd_cm"], bool) else None)),
        change=max((c["change"] for c in changes if "change" in c), default=0),
        last_run=last_run,
        in_flight=in_flight(last_run, starts),
        torn=len(torn_files), torn_files=torn_files, passed=passed,
        demo="demo" in config,
        rewarded=rewarded,
        rewarded_by=rewarded_by,
        task_amounts_changed_from=min(departed, default=None),
    )


def is_demo(directory: Path) -> bool:
    """**Whether the session at `directory`** (its `xcon` folder) **is a demo's** (demo mode
    §3.7): its `config.json` carries `demo`, as a demo's alone does (`taskd.Demo`). Asked of each
    stranded session as `wlx taskd` finds it (`service.Service`), which offers a demo's only
    *end*: a demo is never resumed. A `config.json` that cannot be read says no, since its record
    can be resumed by nothing anyway (`read`)."""
    try:
        config = json.loads((Path(directory) / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(config, dict) and "demo" in config


def _eye_maps_damaged(directory: Path) -> tuple:
    """**Why the eye map in force cannot be read back**, where it cannot (the eye-calibration
    block's Task 8; `eyemaps.last`): the session goes on with no map in force, its trials scored
    through version 0, and the next map is numbered above every earlier one. Half a last row is
    no damage: no trial cites it."""
    from wl_xcon import eyemaps

    mapping, highest = eyemaps.last(directory)
    if mapping is not None or not highest:
        return ()
    return (f"{eyemaps.EYE_MAPS} names map {highest} and the map in force cannot be read back "
            f"from it, so the session goes on with no eye map in force, its trials scored "
            f"through version 0, until another is put in force as version {highest + 1}",)
