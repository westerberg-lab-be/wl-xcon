"""**The kiosk session**: one home-cage session in which several face-identified animals each run their
own task (the kiosk design `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md` §5.2;
its plan's Task 7, after the PI's welfare approval of 2026-12-06, items 1 and 7).

**One session, one number.** `service.Service._open` takes the kiosk's number from the sync box
exactly as it takes a rig session's, after every refusal it has, then builds a `Kiosk` and opens it
(`Kiosk.open`): `<sid>/kiosk/` is made and its session log, `session.jsonl`, starts with `opened`.
`Service._end` ends it (`Kiosk.end`, a `closed` row) and the box is told. "One open session" and
"none while one is stranded" hold for the kiosk as a whole.

**What a `Kiosk` holds** (the plan's Interfaces): the cage and group it serves (`identity.Group`),
its `Settings`, the apparatus every lane shares -- identity, the touch panel, the card, the pump,
the display -- and the box; its session log (`log`); its lanes, one per animal that has worked
(`lanes`, empty until the plan's Task 8 opens them: `Kiosk.open_lane`); and **one trial counter for
the whole session** (`next_index`), so trial numbers are unique across every lane (§5.7).

**`step()`** is one trial boundary: the display refreshes once (`display.idle`), identity is read
once, and the session log gets a `seen` row whenever the animal confirmed changes (`identity.
confirmed` at the threshold), never one per boundary. **Each arrival of an animal with no lane asks
for one** (`open_lane`). **It runs no trial**: lanes run from the plan's Task 10 (`bind`), and until
they do no trial of a kiosk reaches an animal: `wlx taskd --kiosk` refuses (`service.refuse_kiosk`),
and only a service given a camera and a panel opens a kiosk.

**A lane** (`Lane`; the plan's Task 8, after the PI's welfare approval of 2026-12-06, item 2) is one
animal's `taskd.Session` in lane form (the plan's Call 1), opened the first time the animal is
confirmed (`open_lane`) from what is the animal's alone: `subjects/<animal>/bounds.py`, held to
`bounds.subject == animal` as `service.Service._build` holds a rig's; a `Welfare` cage-side, built by
the lane's session, whose refusal of an `out_of_cage` ceiling stands; and its **approved standing
assignment** (`assignment`), whose acknowledged pre-flight items are what `preflight.gate` asks of
the pre-flight taken as the lane opens (the design §5.1: "a lane starts from an approved assignment
with no person present", for the kiosk only). Its run starts there, and is parked at its first
boundary (`Lane.trials`), **where the animal's last kiosk session under the same assignment left
it** (`assignment.carried`), or from the assignment as it stands. **A last kiosk record that cannot
be read** (`assignment.Torn`) is warned by name and the lane starts from the assignment as it
stands: the controller's ruling, warnings over refusals, the animal still works. **A kiosk reward is
a whole number of doses** (the PI's item 12): a lane's bounds holding a reward ceiling in mL, or a
fraction of a dose, refuse the lane; its mL, from the pump's calibration record in the session
snapshot, is not shown here, since no calibration record exists yet (the plan's Task 21).

**An animal refused a lane** gets no trials, a `lane_refused` row and **one warning by name** for
each reason it is refused (Review Focus 5: once a session, not once per arrival), and its arrivals
are still `seen` rows; nothing is written in its folder. Each later arrival asks again, so a lane
opens once what refused it is mended. **What a kiosk opens lanes with is its service's**
(`LaneParts`, `lanes_from`): the lane's session as the service builds one, the pre-flight as the
service takes one, the feed a warning goes to; a kiosk without them refuses to open a lane rather
than open one from nothing.

**The lab day** (the plan's Call 7) is the local date in `Europe/Brussels` (`LAB_ZONE`), wl.works'
own rule: it turns at local midnight, not every 24 h. `lab_day(wall)` is the day a wall instant
falls on.

**No timing claim** (CLAUDE.md): every number of `Settings` is a console setting whose default is an
engineering default, unmeasured (the plan's Call 8). Standard library only.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Generator
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from wl_xcon import assignment as _assignment
from wl_xcon import codelog
from wl_xcon import identity as _identity
from wl_xcon import preflight as _preflight
from wl_xcon import warnlist
from wl_xcon.actor import Actor
from wl_xcon.actor import to_map as _actor_map
from wl_xcon.animals import is_id
from wl_xcon.assignment import KIOSK_DIRNAME
from wl_xcon.cli import _load_bounds, _load_task
from wl_xcon.record import _local
from wl_xcon.run import longest_trial_frames
from wl_xcon.taskd import RunSpec, Session

#: **The lab day's zone** (the plan's Call 7): wl.works' own rule, the next local midnight in
#: Brussels (its plan 16 spec §4.3, read at wl-works `5d974d84`, 2026-12-06).
LAB_ZONE = ZoneInfo("Europe/Brussels")
#: The session log's file, in `<sid>/kiosk/`.
SESSION_LOG = "session.jsonl"
#: **The kinds of row the session log takes** (the plan's Interfaces, across its tasks): anything
#: else is refused, so a misspelled kind never becomes a row no reader looks for.
KINDS = (
    "opened", "closed", "seen", "unknown_face", "swap", "lane_opened", "lane_refused",
    "lane_paused", "lane_resumed", "lane_stopped", "assignment_edit", "fault", "fault_cleared",
    "restarted", "lab_day", "assertion", "scale",
)


#: **A kiosk reward's unit** (the PI, 2026-12-06, item 12): a whole number of doses, each the
#: pump's calibrated volume.
DOSES = "doses"
#: **The unit a kiosk reward is never in**: a rig's reward volume.
MILLILITERS = "mL"
#: **The trials of a lane's plain run** (its assignment naming no plan): a lane runs until the
#: session ends or its own stops end it (the plan's Task 9), so this only bounds a run nothing
#: else ends. Engineering default; it is a console setting with XC-639.
PLAIN_TRIALS = 100_000


def lab_day(wall: float) -> str:
    """The lab day `wall` (POSIX seconds) falls on: its date in `LAB_ZONE`, `YYYY-MM-DD`."""
    return datetime.fromtimestamp(wall, LAB_ZONE).date().isoformat()


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


@dataclass(frozen=True, slots=True)
class Settings:
    """**A kiosk session's settings**, each a console setting at the start and each an engineering
    default, unmeasured (the plan's Call 8): the confirmation `threshold`, above 0 and at most 1;
    the walk-away grace, `grace_s` seconds, at least 0; the unknown-face frames kept, at most
    `frames` and `frame_bytes` in a session, whole numbers from 0; and the bridge's heartbeat,
    `heartbeat_s`, and its timeout, `heartbeat_timeout_s`, above 0 and the timeout not below the
    heartbeat (wl-touchtrain's proposal, §5.4a). **Refuses what cannot be** (`ValueError`), the
    one rule the wire's kiosk block is held to too (`link._command_from`)."""

    threshold: float = 0.90
    grace_s: float = 2.0
    frames: int = 200
    frame_bytes: int = 64 * 2**20
    heartbeat_s: float = 0.25
    heartbeat_timeout_s: float = 1.0

    def __post_init__(self) -> None:
        if not _number(self.threshold) or not 0.0 < self.threshold <= 1.0:
            raise ValueError(f"a kiosk's threshold is a confidence above 0 and at most 1, and "
                             f"{self.threshold!r} is not one")
        if not _number(self.grace_s) or self.grace_s < 0.0:
            raise ValueError(f"a kiosk's grace_s is seconds from 0, and {self.grace_s!r} is not")
        for name in ("frames", "frame_bytes"):
            if not _whole(getattr(self, name)):
                raise ValueError(f"a kiosk's {name} is a whole number from 0, and "
                                 f"{getattr(self, name)!r} is not one")
        for name in ("heartbeat_s", "heartbeat_timeout_s"):
            value = getattr(self, name)
            if not _number(value) or value <= 0.0:
                raise ValueError(f"a kiosk's {name} is seconds above 0, and {value!r} is not")
        if self.heartbeat_timeout_s < self.heartbeat_s:
            raise ValueError(f"a kiosk's heartbeat_timeout_s ({self.heartbeat_timeout_s!r}) is "
                             f"not below its heartbeat_s ({self.heartbeat_s!r})")


@dataclass(slots=True)
class Lane:
    """**One animal's lane** (the module docstring): its `session`, a `taskd.Session` in lane form,
    and its run's generator, `trials`, parked at a boundary (`Session.trials`); its `state`,
    `"running"`, `"paused"` or `"stopped"` (the plan's Task 9); the trials it has run (`count`), the
    kiosk's number of its last (`last_index`), when it was last confirmed (`last_seen`), and when the
    break it is on began (`break_began`), each `None` until there is one."""

    animal: str
    session: Session
    trials: Generator
    state: str = "running"
    count: int = 0
    last_index: int | None = None
    last_seen: float | None = None
    break_began: float | None = None


@dataclass(frozen=True, slots=True)
class LaneParts:
    """**What a kiosk opens its lanes with, its service's** (`service.Service`, `Kiosk.lanes_from`):
    `tasks`, the folder an assignment's task is named in; `session(kiosk, animal, bounds,
    bounds_path, assigned)`, the lane's `taskd.Session`, built and not opened, `assigned` the
    assignment as its `config.json` holds it (`assignment.recorded`); `preflight(session, task,
    values, plan, start_block)`, the pre-flight taken now and the run's warnings not yet accepted,
    as a console's start takes them; `warn(sentence)`, the feed a warning goes to; and `seed()`, a
    run's seed."""

    tasks: Path
    session: Callable[..., Session]
    preflight: Callable[..., tuple]
    warn: Callable[[str], None]
    seed: Callable[[], int]


class Inbox:
    """**A lane's link** (`taskd.Session.link`): the commands routed to its animal (`queue`, the
    plan's Task 9) drained at its boundaries, and nothing else. It keeps only the last frame its
    session published (`latest`), since the page is the kiosk's, never waits, and has no marks, no
    gaze and no refusals of its own."""

    refused: tuple = ()
    refused_dropped: int = 0
    gaze_endpoint = None

    def __init__(self) -> None:
        self._queued: list = []
        self.latest = None

    def queue(self, command) -> None:
        self._queued.append(command)

    def publish(self, telemetry) -> None:
        self.latest = telemetry

    def drain(self) -> list:
        taken, self._queued = self._queued, []
        return taken

    def mark_signal(self) -> int:
        return 0

    def idle(self, timeout: float) -> int:
        return 0

    def gaze_into(self, buffer: bytearray) -> int:
        return 0


class _Wall:
    """The kiosk's one wall as a lane's anchored clock (`taskd.Session.anchored`)."""

    def __init__(self, wall: Callable[[], float]) -> None:
        self.now = wall


class _NoLane(Exception):
    """Why an animal gets no lane, in a sentence."""


class SessionLog:
    """**A kiosk session's log**, `<sid>/kiosk/session.jsonl` (§5.7): one JSON row a line, each its
    `kind` (one of `KINDS`), its wall instant `at` with `at_local` beside it, and its fields as
    given, appended as it happens and never rewritten."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.path = self.directory / SESSION_LOG

    def row(self, kind: str, at: float, **fields: Any) -> None:
        if kind not in KINDS:
            raise ValueError(f"a kiosk's session log takes rows of {', '.join(KINDS)}, not "
                             f"{kind!r}")
        if {"kind", "at", "at_local"} & set(fields):
            raise ValueError("a row's kind, at and at_local are the log's own")
        self.directory.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"kind": kind, "at": at, "at_local": _local(at), **fields},
                          sort_keys=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


class Kiosk:
    """**One kiosk session** (the module docstring). Built with nothing written; `open` makes its
    folder and writes `opened`, `end` writes `closed`. `wall` is the service's wall
    (`Service.wall_now`), each row's `at`."""

    def __init__(self, session_id: str, root: Path, subjects: Path, group: _identity.Group,
                 settings: Settings, identity: _identity.Identity, panel, card, pump, display,
                 box, *, wall: Callable[[], float]) -> None:
        self.session_id = session_id
        self.root, self.subjects = Path(root), Path(subjects)
        self.group, self.settings = group, settings
        self.identity, self.panel = identity, panel
        self.card, self.pump, self.display, self.box = card, pump, display, box
        self.wall = wall
        #: `<sid>/kiosk/`: the shared files (§5.7).
        self.directory = self.root / session_id / KIOSK_DIRNAME
        self.log = SessionLog(self.directory)
        #: The lanes, by animal: one per animal whose lane opened this session (`open_lane`).
        self.lanes: dict[str, Lane] = {}
        #: Why each animal refused a lane was last refused, by animal: a reason warned once.
        self._refused: dict[str, str] = {}
        #: What lanes open with (`lanes_from`), the kiosk's kind of session (`open`), its word log
        #: over the shared card (`words`), made with the first lane, and the lanes' one clock.
        self.parts: LaneParts | None = None
        self.session_kind: str | None = None
        self._words: codelog.Timed | None = None
        self.anchored = _Wall(wall)
        self._issued = 0
        #: The animal confirmed at the last boundary, or `None`; and what that reading saw.
        self._seen: tuple[str | None, str] | None = None
        self.ended = False

    def open(self, by: Actor, *, session_kind: str, accepted: tuple = ()) -> None:
        """**Make `<sid>/kiosk/` and write `opened`**: who opened it, the cage, the group, its
        enrolled animals and roster, its settings, what it is for, and the warnings accepted. The
        folder must be new (`FileExistsError` otherwise), so a kiosk never writes into another
        session's."""
        self.directory.mkdir(parents=True, exist_ok=False)
        self.session_kind = session_kind
        group = self.group
        self.log.row("opened", self.wall(), by=_actor_map(by), cage=group.cage,
                     group=group.group, enrolled=sorted(group.enrolled),
                     roster=sorted(group.roster), settings=asdict(self.settings),
                     session_kind=session_kind,
                     accepted=[list(pair) for pair in accepted])

    def lanes_from(self, parts: LaneParts) -> None:
        """**What this kiosk opens its lanes with**: its service's (`LaneParts`)."""
        self.parts = parts

    def words(self, frame_period: float) -> codelog.Timed:
        """**The kiosk's word log**: every lane strobes through this one `codelog.Timed` over the
        shared card (the plan's Call 1), sized as a session sizes its own, from the longest trial
        at `frame_period`, and made once, with the first lane."""
        if self._words is None:
            self._words = codelog.Timed(
                self.card, clock=self.wall,
                capacity=longest_trial_frames(frame_period) + 256)
        return self._words

    def open_lane(self, animal: str, at: float) -> Lane | None:
        """**`animal`'s lane, opened from its bounds and its approved assignment** (the module
        docstring), its run started and parked at its first boundary, with a `lane_opened` row;
        or `None`, with a `lane_refused` row and one warning by name for each reason it is
        refused. Its lane, if it has one already. Raises `RuntimeError` without its service's
        parts (`lanes_from`)."""
        if self.parts is None:
            raise RuntimeError(
                f"kiosk session {self.session_id} has no lane parts: a kiosk opens lanes only "
                f"with what its service gives it (Kiosk.lanes_from), so no lane opens for "
                f"{animal}")
        lane = self.lanes.get(animal)
        if lane is not None:
            return lane
        try:
            lane, opened = self._lane(animal, at)
        except _NoLane as refused:
            why = str(refused)
            if self._refused.get(animal) != why:
                self._refused[animal] = why
                self.log.row("lane_refused", at, animal=animal, why=why)
                self.parts.warn(f"{animal} gets no lane and no trials in kiosk session "
                                f"{self.session_id}: {why}. Its arrivals are logged")
            return None
        self._refused.pop(animal, None)
        self.lanes[animal] = lane
        self.log.row("lane_opened", at, **opened)
        return lane

    def _lane(self, animal: str, at: float) -> tuple[Lane, dict]:
        """`open_lane`'s lane and its row's fields, or `_NoLane` saying why not."""
        parts = self.parts
        if not (isinstance(animal, str) and is_id(animal)):
            raise _NoLane(f"{animal!r} is not an animal ID")
        bounds_path = self.subjects / animal / "bounds.py"
        if not bounds_path.is_file():
            raise _NoLane(f"it has no bounds file, {bounds_path}")
        try:
            bounds = _load_bounds(bounds_path)
        except SystemExit as refused:
            raise _NoLane(f"{bounds_path} did not load: {refused}") from None
        except Exception as broken:  # noqa: BLE001 -- a bounds file is code
            raise _NoLane(f"{bounds_path} did not load: {type(broken).__name__}: "
                          f"{broken}") from None
        if bounds.subject != animal:
            raise _NoLane(f"{bounds_path} holds {bounds.subject!r}'s bounded config, and this "
                          f"folder is {animal!r}'s; ceilings belong to an animal")
        rewards = _doses(bounds, bounds_path)
        try:
            held = _assignment.load(self.subjects, animal)
        except _assignment.Torn as torn:
            raise _NoLane(f"its assignment cannot be read ({torn})") from None
        if held is None:
            raise _NoLane(f"it has no assignment ({_assignment.path(self.subjects, animal)})")
        if not held.approved:
            raise _NoLane(f"its assignment, version {held.version}, is not approved: a lane "
                          f"starts only from an approved assignment")
        task_path = parts.tasks / held.task
        if not task_path.is_file():
            raise _NoLane(f"its assignment's task {held.task!r} is not a task file under "
                          f"{parts.tasks}")
        try:
            task = _load_task(task_path)
        except SystemExit as refused:
            raise _NoLane(f"its assignment's task {held.task!r} did not load: {refused}") from None
        except Exception as broken:  # noqa: BLE001 -- a task file is code
            raise _NoLane(f"its assignment's task {held.task!r} did not load: "
                          f"{type(broken).__name__}: {broken}") from None
        try:
            session = parts.session(self, animal, bounds, bounds_path,
                                    _assignment.recorded(held))
        except Exception as refused:  # noqa: BLE001 -- the welfare refusals among them
            raise _NoLane(f"its session could not be built: {refused}") from None
        torn = None
        try:
            went = _assignment.carried(self.root, animal, held, task)
        except _assignment.Torn as unread:
            # The controller's ruling (Task 3's call 3): never a refusal; warned by name.
            torn, went = str(unread), None
            parts.warn(f"{animal}'s last kiosk record cannot be read ({unread}); its lane "
                       f"starts from its assignment as it stands, version {held.version}")
        if went is not None and went.position is None:
            went = None
        session.carried_on = went
        start_block = None if went is not None else held.start_block
        values = dict(held.values)
        checked, owed = parts.preflight(session, task_path, values, held.plan, start_block)
        why = _preflight.gate(checked, held.acknowledged)
        if why is not None:
            raise _NoLane(f"{why} (its assignment's approval, version {held.version}, "
                          f"acknowledges {', '.join(held.acknowledged) or 'nothing'})")
        session.preflight = checked
        named = set(held.acknowledged)
        accepted = list(owed) if _preflight.WARNINGS in named else []
        accepted += warnlist.of_unknowns(
            item for item in checked.items
            if item.name in named and item.name != _preflight.WARNINGS)
        session.open(how="kiosk")
        run = RunSpec(task=str(task_path), trials=PLAIN_TRIALS, seed=parts.seed(), values=values,
                      plan=held.plan, start_block=start_block)
        trials = session.trials(
            run, preflight_rows=_preflight.rows(checked, held.approved_by, held.acknowledged),
            by=held.approved_by, accepted=accepted)
        try:
            next(trials)
        except Exception as refused:  # noqa: BLE001 -- the run's own backstop refusals
            raise _NoLane(f"its run did not start: {refused}") from None
        lane = Lane(animal=animal, session=session, trials=trials, last_seen=at)
        return lane, {
            "animal": animal, "version": held.version, "task": held.task, "plan": held.plan,
            "approved_by": _actor_map(held.approved_by), "approved_at": held.approved_at,
            "acknowledged": list(held.acknowledged), "goes_on": None if went is None else went.stage,
            "torn": torn, "rewards": rewards,
        }

    def next_index(self) -> int:
        """**The next trial's number**: one counter for the whole session, from 1 (§5.7)."""
        self._issued += 1
        return self._issued

    def step(self) -> None:
        """**One trial boundary** (the module docstring): the display refreshes once, identity is
        read once, and a `seen` row is written when the confirmed animal changes. No trial runs:
        lanes run from the plan's Tasks 8 and 10."""
        if self.ended:
            raise RuntimeError(f"kiosk session {self.session_id} has ended; it takes no boundary")
        self.display.idle()
        reading = self.identity.latest()
        animal = _identity.confirmed(reading, self.settings.threshold)
        seen = (animal, reading.seen)
        if self._seen is None or self._seen[0] != animal or (
                animal is None and self._seen[1] != reading.seen):
            self._seen = seen
            at = self.wall()
            self.log.row("seen", at, animal=animal, seen=reading.seen,
                         confidence=reading.confidence, source=reading.source,
                         by=None if reading.by is None else _actor_map(reading.by))
            if animal is not None and animal not in self.lanes:
                # An arrival with no lane asks for one (the module docstring).
                self.open_lane(animal, at)

    def end(self, by: Actor) -> None:
        """**Write `closed`**, with who ended it, once. The service tells the box."""
        if self.ended:
            raise RuntimeError(f"kiosk session {self.session_id} has already ended")
        self.log.row("closed", self.wall(), by=_actor_map(by))
        self.ended = True


def _whole_doses(value: object) -> bool:
    return _number(value) and float(value).is_integer()


def _doses(bounds, bounds_path: Path) -> dict:
    """**A kiosk reward is a whole number of doses** (the PI, 2026-12-06, item 12): each reward
    ceiling of a lane's bounds, by name, `{"doses": value, "maximum": maximum}`; `_NoLane` for
    one in mL, or a value or a maximum that is not a whole number of doses."""
    rewards = {}
    for name, ceiling in bounds.ceilings.items():
        if ceiling.unit == MILLILITERS:
            raise _NoLane(f"{bounds_path}'s {name!r} is in mL, and a kiosk reward is a whole "
                          f"number of doses (unit {DOSES!r}; the PI, 2026-12-06)")
        if ceiling.unit != DOSES:
            continue
        for what, value in (("value", ceiling.value), ("maximum", ceiling.maximum)):
            if not _whole_doses(value):
                raise _NoLane(f"{bounds_path}'s {name!r} has the {what} {value!r}, and a kiosk "
                              f"reward is a whole number of doses (the PI, 2026-12-06)")
        rewards[name] = {"doses": int(ceiling.value), "maximum": int(ceiling.maximum)}
    return rewards


__all__ = ["DOSES", "Inbox", "KINDS", "LAB_ZONE", "Kiosk", "Lane", "LaneParts", "PLAIN_TRIALS",
           "SESSION_LOG", "SessionLog", "Settings", "lab_day"]
