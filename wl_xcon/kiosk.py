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
confirmed` at the threshold), never one per boundary. **It runs no trial**: lanes open and run from
the plan's Task 8 (`Kiosk.open_lane`) and Task 10 (`bind`), and until they do nothing of a kiosk can
reach an animal: `wlx taskd --kiosk` refuses (`service.refuse_kiosk`), and only a service given a
camera and a panel opens a kiosk.

**The lab day** (the plan's Call 7) is the local date in `Europe/Brussels` (`LAB_ZONE`), wl.works'
own rule: it turns at local midnight, not every 24 h. `lab_day(wall)` is the day a wall instant
falls on.

**No timing claim** (CLAUDE.md): every number of `Settings` is a console setting whose default is an
engineering default, unmeasured (the plan's Call 8). Standard library only.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from wl_xcon import identity as _identity
from wl_xcon.actor import Actor
from wl_xcon.actor import to_map as _actor_map
from wl_xcon.assignment import KIOSK_DIRNAME
from wl_xcon.record import _local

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
        #: The lanes, by animal: one per animal that has worked this session (the plan's Task 8).
        self.lanes: dict[str, object] = {}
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
        group = self.group
        self.log.row("opened", self.wall(), by=_actor_map(by), cage=group.cage,
                     group=group.group, enrolled=sorted(group.enrolled),
                     roster=sorted(group.roster), settings=asdict(self.settings),
                     session_kind=session_kind,
                     accepted=[list(pair) for pair in accepted])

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
            self.log.row("seen", self.wall(), animal=animal, seen=reading.seen,
                         confidence=reading.confidence, source=reading.source,
                         by=None if reading.by is None else _actor_map(reading.by))

    def end(self, by: Actor) -> None:
        """**Write `closed`**, with who ended it, once. The service tells the box."""
        if self.ended:
            raise RuntimeError(f"kiosk session {self.session_id} has already ended")
        self.log.row("closed", self.wall(), by=_actor_map(by))
        self.ended = True


__all__ = ["KINDS", "LAB_ZONE", "Kiosk", "SESSION_LOG", "SessionLog", "Settings", "lab_day"]
