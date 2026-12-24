"""**What a kiosk host tells wl.works of its animals' water**: `GET /sessions` and the water `/health`
shows (the kiosk plan's Task 19; its field draft, `.superpowers/sdd/2026-12-06-kiosk-several-animals/
task-19-field-draft.md` §2-§3, which wl.works accepted as a whole on 2026-12-11, with yes to all five
of its questions).

**One reader of the rows as written**, which `wlx serve` runs and `/health` and the listing share,
so the two never disagree: each kiosk session's log, `<root>/<sid>/kiosk/session.jsonl`, read from
where it was last read (it is only appended to), and each lane's `trial_starts.jsonl` by the reader's
rule (`record.whole_lines`, the rows the session log carries for it among them). **Nothing in
memory of `wlx taskd`'s is read**: a dose counts only once its `charged` row *and* its `attributed`
row are on disk, so one a crash kept from being written is listed only once the restart has filed
it, marked `uncertain` and never received (the kiosk design §5.5a), and **a received total never
falls** (the field draft §3, rule 1; the ledger's ruling, line 57). A row is read once by its dose's
number: a write taken back after a fault (`codelog.append_lines`) and written again is the same row,
read once.

**The listing** (`Listing.page`): wl-xpreproc's `{"cursor", "sessions"}` paging (its
`docs/ops/lab-host-protocol.md`, "landed-session listing"), one entry per kiosk session with a flat
`subjects` list, one per (animal, lab day), and a `days` list, one per lab day (`entry`). **A session
is listed again whenever any figure in it changes**, found at the request that reads it. The cursor
is this process's own counter, from the wall's whole seconds when `wlx serve` starts. **A `since`
this process did not give lists every session again** (the field draft §2.1: "if the host cannot
honor a `since` ... it lists every session"), numbered past it: an earlier process's cursor may
number the same changes lower than this one does, as when `wlx serve` restarts within seconds of
the last (the Task 19 review, m2), so it is never compared, only recognized. A session's entry is
made again only when its log or a lane's start rows changed. Housekeeping, not a measurement:
nothing here is timed.

**Not measured, never a fault** (the field draft §2.5): no row carries the sync box's delivered
line (XC-384) or the reservoir's readings (XC-389), so every day lists them `null`, its `verdict`
`null`, and `not_measured` naming all three; `bounds.reconcile_report` is never called on a figure
that was not given, so no day says "delivered below commanded".

**A dose the pump raised on is not received water** (the PI, 2026-12-11, asked in the UI: "Don't
count it"): it is in its earner's `earned` and its day's `commanded_ml`, and listed apart as
`pump_raised`, never in `received`. **So is a dose a stop of `wlx taskd` left uncertain** (the kiosk
design §5.5a; the PI, 2026-12-13), and `uncertain` says how much of `pump_raised` that is.

Demo sessions are never listed (their `opened` row says `demo`). Standard library only.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from wl_xcon import record as _record
from wl_xcon.health import iso_local
from wl_xcon.welfare import CREDITED_TO_EARNER, LAB_ZONE, SEEN_DRINKING, UNATTRIBUTED, lab_day

#: The kiosk's shared folder and its session log, as `kiosk` names them (`assignment.KIOSK_DIRNAME`,
#: `kiosk.SESSION_LOG`); repeated here so `wlx serve` imports no engine, and held equal by a test.
KIOSK_DIRNAME = "kiosk"
SESSION_LOG = "session.jsonl"
#: The machine's kind, as an entry and `/health` give it.
KIND = "kiosk"
#: **The marks received water arrives under** (the field draft §3, rule 3): closed.
MARKS = (SEEN_DRINKING, CREDITED_TO_EARNER)
#: **What no row measures yet** (the field draft §2.5): the delivered line (XC-384) and the
#: reservoir's readings (XC-389).
NOT_MEASURED = ("delivered", "reservoir_start", "reservoir_end")


def _instant(at: float | None) -> str | None:
    """An instant as the field draft gives one: ISO 8601 in `Europe/Brussels` with its offset,
    whole seconds rounded down (`health.iso_local`); `None` for none."""
    return None if at is None else iso_local(at, LAB_ZONE)


def _ml(value: float) -> float:
    """A volume as listed: mL to 0.001 (1 µL). Rounding is monotone, so a growing sum never falls."""
    return round(value, 3)


def _finite(value: object) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _count(value: object) -> int:
    """**A `charged` row's count of doses, as an `int`**: a whole number, or a float with a whole
    value -- a reward the console set is a float (`link._setting`), and a log written before the
    Task 19 review (I1) holds it so -- and 0 for anything else."""
    if _whole(value):
        return value
    if _finite(value) and float(value).is_integer():
        return int(value)
    return 0


def _actor(by: object) -> dict | None:
    """Who asserted a drinker, in the record's form, **a member's display name left out** (the field
    draft §2.3): `{"kind": "member", "account", "issuer", "token_id"}` or `{"kind": "box", "name"}`."""
    if not isinstance(by, dict):
        return None
    if by.get("kind") == "member":
        return {key: by.get(key) for key in ("kind", "account", "issuer", "token_id")}
    return {key: by.get(key) for key in ("kind", "name")}


class _Starts:
    """One lane's `trial_starts.jsonl`, read again only when it, or what the log carries for it,
    changed: each lab day's first and last start instant."""

    __slots__ = ("stamp", "days")

    def __init__(self) -> None:
        self.stamp: tuple | None = None
        self.days: dict[str, tuple[float, float]] = {}


class _Session:
    """**One kiosk session's log, read from where it was last read**, and what the listing needs of
    it: its `opened` and `closed` rows, the lab days it entered, each dose's `charged` and
    `attributed` row by its number, the animals with lanes, and the `lane_row` rows that carry
    their start rows (`record.behind`)."""

    def __init__(self, root: Path, session_id: str) -> None:
        self.root, self.session_id = root, session_id
        self.path = root / session_id / KIOSK_DIRNAME / SESSION_LOG
        self._reset()
        self.starts: dict[str, _Starts] = {}

    def _reset(self) -> None:
        self.offset = 0
        self.tail = b""
        self.opened: dict | None = None
        self.closed_at: float | None = None
        self.entered: set[str] = set()
        self.charges: dict[int, dict] = {}
        self.attributions: dict[int, dict] = {}
        self.animals: set[str] = set()
        self.carried: list[dict] = []
        #: The entry last made, and what it was made from (`entry`).
        self.made: tuple[tuple, dict] | None = None

    def read(self) -> None:
        """The rows written since the last read, each complete line once; a file shorter than what
        was read (a write taken back) is read again from its start."""
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if size < self.offset:
            self._reset()
        if size == self.offset:
            return
        try:
            with self.path.open("rb") as raw:
                raw.seek(self.offset)
                data = raw.read(size - self.offset)
        except OSError:
            return
        self.offset += len(data)
        data = self.tail + data
        end = data.rfind(b"\n") + 1
        self.tail = data[end:]
        for line in data[:end].splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a torn line, passed over as every reader of the log does
            if isinstance(row, dict):
                self._take(row)

    def _take(self, row: dict) -> None:
        kind, at = row.get("kind"), row.get("at")
        if kind == "opened" and self.opened is None:
            self.opened = row
        elif kind == "closed" and self.closed_at is None and _finite(at):
            self.closed_at = float(at)
        elif kind == "lab_day":
            for day in [row.get("day"), *(row.get("entered") or ())]:
                if isinstance(day, str):
                    self.entered.add(day)
        elif kind == "charged":
            dose = row.get("dose")
            if (_whole(dose) and dose not in self.charges and _finite(at)
                    and _finite(row.get("ml")) and isinstance(row.get("lab_day"), str)):
                self.charges[dose] = row
        elif kind == "attributed":
            dose = row.get("dose")
            if _whole(dose) and dose not in self.attributions and _finite(at):
                self.attributions[dose] = row
        elif kind == "lane_opened" and isinstance(row.get("animal"), str):
            self.animals.add(row["animal"])
        elif kind == _record.LANE_ROW and row.get("file") == _record.TRIAL_STARTS:
            self.carried.append(row)
        elif kind == "fault_cleared" and row.get("animal") and row.get("file"):
            self.carried.append(row)

    @property
    def demo(self) -> bool:
        return self.opened is not None and self.opened.get("demo") is True

    def _starts(self, animal: str) -> dict[str, tuple[float, float]]:
        """`animal`'s trial starts by lab day, first and last, by the reader's rule
        (`record.whole_lines`): its file's rows and the rows the log carries for it."""
        directory = self.root / self.session_id / animal / _record.XCON_DIRNAME
        try:
            stat = (directory / _record.TRIAL_STARTS).stat()
            stamp: tuple = (stat.st_size, stat.st_mtime_ns)
        except OSError:
            stamp = (None, None)
        carried = [row for row in self.carried if row.get("animal") == animal]
        stamp += (len(carried),)
        held = self.starts.setdefault(animal, _Starts())
        if held.stamp == stamp:
            return held.days
        days: dict[str, tuple[float, float]] = {}
        try:
            lines = _record.whole_lines(directory, _record.TRIAL_STARTS, carried, animal)
        except OSError:
            lines = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            at, day = (row.get("at"), row.get("lab_day")) if isinstance(row, dict) else (None, None)
            if _finite(at) and isinstance(day, str):
                first, last = days.get(day, (at, at))
                days[day] = (min(first, at), max(last, at))
        held.stamp, held.days = stamp, days
        return days

    def entry(self) -> dict | None:
        """**The session's entry as it stands now** (the field draft §2.2-§2.4), without its
        `change_seq`; `None` for a log with no `opened` row read yet, and for a demo's."""
        opened = self.opened
        if opened is None or self.demo or not _finite(opened.get("at")):
            return None
        # **Made again only when what it is made from changed** (the Task 19 review, m3): the log's
        # bytes read and each lane's start rows, so a session that has not changed -- every ended
        # one -- costs a page a `stat` per file, not a pass over every row it holds.
        starts = {animal: self._starts(animal) for animal in sorted(self.animals)}
        made_of = (self.offset, tuple(self.starts[animal].stamp for animal in starts))
        if self.made is not None and self.made[0] == made_of:
            return self.made[1]
        charges, attributions = self.charges, self.attributions
        days = {row["lab_day"] for row in charges.values()} | set(self.entered)
        days.add(lab_day(float(opened["at"])))
        latest = max(self.entered, default=None)
        pending: dict[str, int] = {}
        for dose, charge in charges.items():
            if dose not in attributions:
                pending[charge["lab_day"]] = pending.get(charge["lab_day"], 0) + 1

        def closed(day: str) -> bool:
            # The ledger's rule (line 72): the day has passed for the session, and no dose charged
            # on it waits for an answer on who drank it.
            passed = self.closed_at is not None or (latest is not None and latest > day)
            return passed and pending.get(day, 0) == 0

        subjects: dict[tuple[str, str], dict] = {}

        def subject(animal: str, day: str) -> dict:
            found = subjects.get((animal, day))
            if found is None:
                found = subjects[(animal, day)] = {
                    "activity": [], "earned": [0.0, 0], "raised": [0.0, 0],
                    "uncertain": [0.0, 0], "asserted": [],
                    "received": {mark: [0.0, 0, 0.0, None] for mark in MARKS}}
            return found

        commanded: dict[str, list] = {}
        unattributed: dict[str, list] = {}
        for dose in sorted(charges):
            charge = charges[dose]
            day, ml, at = charge["lab_day"], float(charge["ml"]), float(charge["at"])
            doses = _count(charge.get("doses"))
            raised = charge.get("pump_raised") is True
            figure = commanded.setdefault(day, [0.0, 0, 0.0, 0.0])
            figure[0] += ml
            figure[1] += doses
            if raised:
                figure[2] += ml
                if charge.get("uncertain") is True:
                    figure[3] += ml
            earner = charge.get("earned_by")
            if isinstance(earner, str):
                held = subject(earner, day)
                held["earned"][0] += ml
                held["earned"][1] += doses
                held["activity"].append(at)
            attribution = attributions.get(dose)
            if attribution is None:
                continue
            basis, drinker = attribution.get("basis"), attribution.get("received_by")
            if basis == UNATTRIBUTED:
                count = unattributed.setdefault(day, [0, 0, 0.0])
                count[0] += 1
                count[1] += doses
                count[2] += ml
                continue
            if basis not in MARKS or not isinstance(drinker, str):
                continue
            held = subject(drinker, day)
            held["activity"].append(at)
            if raised:
                # Never received water (the PI, 2026-12-11, asked in the UI: "Don't count it").
                held["raised"][0] += ml
                held["raised"][1] += doses
                if charge.get("uncertain") is True:
                    held["uncertain"][0] += ml
                    held["uncertain"][1] += doses
                continue
            mark = held["received"][basis]
            mark[0] += ml
            mark[1] += doses
            if attribution.get("identity_source") == "staff_asserted":
                mark[2] += ml
                who = _actor(attribution.get("asserted_by"))
                if who is not None and who not in held["asserted"]:
                    held["asserted"].append(who)
            when = float(attribution["at"])
            mark[3] = when if mark[3] is None else max(mark[3], when)
        for animal, found in starts.items():
            for day, (first, last) in found.items():
                held = subject(animal, day)
                held["activity"] += [first, last]
                days.add(day)
        listed = []
        for (animal, day) in sorted(subjects, key=lambda key: (key[1], key[0])):
            held = subjects[(animal, day)]
            listed.append({
                "subject": animal,
                "lab_day": day,
                "first_activity": _instant(min(held["activity"])),
                "last_activity": _instant(max(held["activity"])),
                "received": {mark: {"ml": _ml(figure[0]), "doses": figure[1],
                                    "staff_asserted_ml": _ml(figure[2]),
                                    "as_of": _instant(figure[3])}
                             for mark, figure in held["received"].items()},
                "asserted_by": held["asserted"],
                "pump_raised": {"ml": _ml(held["raised"][0]), "doses": held["raised"][1]},
                "uncertain": {"ml": _ml(held["uncertain"][0]), "doses": held["uncertain"][1]},
                "earned": {"ml": _ml(held["earned"][0]), "doses": held["earned"][1]},
                "day_closed": closed(day),
                "pending_rewards": pending.get(day, 0),
            })
        made = {
            "session": self.session_id,
            "kind": KIND,
            "cage": str(opened.get("cage") or ""),
            "group": str(opened.get("group") or ""),
            "start": _instant(float(opened["at"])),
            "end": _instant(self.closed_at),
            "subjects": listed,
            "days": [{
                "lab_day": day,
                "commanded_ml": _ml(commanded.get(day, [0.0, 0, 0.0])[0]),
                "commanded_doses": commanded.get(day, [0.0, 0, 0.0])[1],
                "pump_raised_ml": _ml(commanded.get(day, [0.0, 0, 0.0])[2]),
                "uncertain_ml": _ml(commanded.get(day, [0.0, 0, 0.0, 0.0])[3]),
                # No row carries them yet (XC-384, XC-389): not measured, never a fault.
                "delivered_ml": None,
                "reservoir_start_ml": None,
                "reservoir_end_ml": None,
                "verdict": None,
                "not_measured": list(NOT_MEASURED),
                "delivered_note": None,
                "unattributed": {"rewards": unattributed.get(day, [0, 0, 0.0])[0],
                                 "doses": unattributed.get(day, [0, 0, 0.0])[1],
                                 "ml": _ml(unattributed.get(day, [0, 0, 0.0])[2])},
                "day_closed": closed(day),
                "pending_rewards": pending.get(day, 0),
            } for day in sorted(days)],
        }
        self.made = (made_of, made)
        return made


class BadQuery(ValueError):
    """A listing request whose query is not `since` and `limit`, each once, each a whole number."""


def query(text: str) -> tuple[int | None, int | None]:
    """**`GET /sessions`' query** (the field draft §2.1, as wl-xpreproc's): `since`, a whole number
    from 0, and `limit`, one from 1, each optional and each at most once. Any other key, a repeat, or
    a value that is not such a number is refused (`BadQuery`, a `422`)."""
    since = limit = None
    seen: set[str] = set()
    for part in text.split("&") if text else ():
        key, sep, value = part.partition("=")
        if not sep or key not in ("since", "limit") or key in seen:
            raise BadQuery(f"the listing takes since and limit, each at most once, and "
                           f"{part!r} is not one of them")
        seen.add(key)
        if not value.isascii() or not value.isdigit():
            raise BadQuery(f"{key} is a whole number, and {value!r} is not one")
        number = int(value)
        if key == "limit" and number < 1:
            raise BadQuery("limit is a whole number from 1")
        if key == "since":
            since = number
        else:
            limit = number
    return since, limit


#: **The cursors a listing holds as its own** (`Listing.page`): wl.works sends back the last it
#: was given, so a few are plenty; one forgotten costs a full listing, never a skipped session.
ISSUED_KEPT = 64


class Listing:
    """**A kiosk host's sessions, as `GET /sessions` lists them** (`page`), and one session's entry
    as `/health` reads it (`entry`), from one reader per session (`_Session`). Thread-safe: `wlx
    serve` answers each request on a thread of its own."""

    def __init__(self, root: Path, *, wall: Callable[[], float] = time.time) -> None:
        self.root = Path(root)
        self._lock = threading.Lock()
        self._sessions: dict[str, _Session] = {}
        #: Each session's entry as last listed, and the cursor value it was listed at.
        self._listed: dict[str, tuple[int, dict]] = {}
        #: **The cursor**: this process's counter, from the wall's whole seconds at its start, so a
        #: cursor is mostly above an earlier process's; but never trusted to be (`page`).
        self._seq = int(wall())
        #: **The cursors this process gave**, the newest `ISSUED_KEPT`: a `since` among them is
        #: one it can honor. Any other -- an earlier process's, or one too old to be held --
        #: lists every session again (the field draft §2.1; the Task 19 review, m2).
        self._issued: deque[int] = deque(maxlen=ISSUED_KEPT)

    def _found(self) -> list[str]:
        try:
            folders = sorted(folder.name for folder in self.root.iterdir()
                             if (folder / KIOSK_DIRNAME / SESSION_LOG).is_file())
        except OSError:
            return []
        return folders

    def _refresh(self, session_id: str) -> dict | None:
        """Read `session_id`'s new rows and give its entry, **numbered again when any figure in it
        changed** (the field draft §2.1). Under the lock."""
        held = self._sessions.get(session_id)
        if held is None:
            held = self._sessions[session_id] = _Session(self.root, session_id)
        held.read()
        entry = held.entry()
        if entry is None:
            return None
        listed = self._listed.get(session_id)
        if listed is None or listed[1] != entry:
            self._seq += 1
            listed = self._listed[session_id] = (self._seq, entry)
        return {**listed[1], "change_seq": listed[0]}

    def entry(self, session_id: str) -> dict | None:
        """**One session's entry as it stands now**, as `/health` reads it; `None` for one not on
        this host, not yet opened, or a demo's."""
        with self._lock:
            return self._refresh(session_id)

    def open_sessions(self) -> list[str]:
        """**The sessions this host holds open on disk** -- an entry whose `end` is `null` -- by
        number, as `/health` asks while no frame names a kiosk (XC-679; the Task 20 review). A demo's
        is never one. Gives no cursor, so a page's are untouched."""
        with self._lock:
            return [found["session"] for found in map(self._refresh, self._found())
                    if found is not None and found["end"] is None]

    def page(self, since: int | None = None, limit: int | None = None) -> dict:
        """**`GET /sessions?since=&limit=`'s body** (the field draft §2.1): every session whose entry
        changed after `since` (all of them without it), ordered by their latest change, at most
        `limit`; `cursor` the latest `change_seq` on the page, or `since` (0 without it) when it is
        empty. **A `since` this process did not give** -- an earlier process's, which may number
        the same changes lower than this one does (a restart within seconds of the last), or one
        given too long ago to be held -- lists every session again, numbered past both it and
        this process's counter, so no changed session is skipped and the cursor only increases
        (the Task 19 review, m2)."""
        with self._lock:
            entries = [found for found in map(self._refresh, self._found()) if found is not None]
            if since is not None and since not in self._issued:
                self._seq = max(self._seq, since)
                renumbered = []
                for found in entries:
                    self._seq += 1
                    self._listed[found["session"]] = (self._seq, self._listed[found["session"]][1])
                    renumbered.append({**found, "change_seq": self._seq})
                entries = renumbered
            after = 0 if since is None else since
            listed = sorted((found for found in entries if found["change_seq"] > after),
                            key=lambda found: found["change_seq"])
            if limit is not None:
                listed = listed[:limit]
            cursor = listed[-1]["change_seq"] if listed else after
            if cursor not in self._issued:
                self._issued.append(cursor)
            return {"cursor": cursor, "sessions": listed}


__all__ = ["BadQuery", "KIND", "Listing", "MARKS", "NOT_MEASURED", "query"]
