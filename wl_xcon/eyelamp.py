"""**The lamp at the animal's eye: the one rule on when it may be lit** (XC-958; the contract with
wl-xgaze, its part 7; 2026-12-25). Welfare-relevant, and all of the rule is here, so that a person can
read it whole; `xgaze` holds the rest of the eye tracker's session, and asks here.

**The rule.** The eye lamp may be lit only while there is a **permission**: a named person said that the
head is fixed, in this session, for this opening of it, at a time (`Permit`). Then:

1. A permission is on the disk before the first message that lights (`Permission.give`), and nothing
   that lights is sent without one, read as it is sent (`xgaze.Tracker._act`).
2. A release, an End, another session, a head the box does not know any more, and a refusal of what
   was to light it each end it, on the disk before anything is sent (`Permission.end`). None on the
   disk is none, and a line that cannot be read ends one too (`Permission.read`).
3. Whatever the tracker holds or lights that no permission covers is told to go dark, whoever's
   session it is, again and again until it is answered **and** a `state` asked after it shows it
   (`uncovered`, `Keeper`), before anything is opened. That waits for no trial.
4. Each request that acts carries a number that only rises (`Orders`), taken after what allows it, so
   the tracker refuses one that lights and arrives late, after a release; one that darkens it never
   refuses for its number.
5. What a person reads of a lamp comes from `lamp_word` alone: "off" only from a `state` that was asked
   after the last message of ours that could have changed it.

Standard library only, and POSIX (`fcntl`), but for `codelog.append_lines`.
"""

from __future__ import annotations

import fcntl
import json
import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .codelog import append_lines

FIXED, FREE = "fixed", "free"

# **Engineering defaults, unmeasured, but `TOO_OLD_S`**, which is the contract's (7.1 point 4).
#: How long after an unanswered "free" or `close` it is sent again.
REPEAT_S = 1.0
#: The pause while an act that may light a lamp is still out, or may still be taken.
WATCH_S = 0.1
#: The longest the lock on the numbers' file is waited for.
LOCK_S = 0.2
#: What lights a lamp is refused by the tracker once it is this old, so one that had no answer may
#: still be taken until then, and not after.
TOO_OLD_S = 5.0


# ---- the permission ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Permit:
    """**The eye lamp may be lit**: in `session`, for its `opening`-th opening, by whose word, since
    when (the rig's wall clock)."""

    session: str
    opening: int
    by: str
    at: float


class Permission:
    """**The one permission of this rig, or none.** `held` is what a trial that reads the eyes looks at
    once a frame: an attribute, no lock. `ends` counts every end, so what a person was shown before one
    is told from what holds now. Its lock is taken by a press and between trials, never in a trial."""

    def __init__(self) -> None:
        self.held: Permit | None = None
        self.ends = 0
        self._lock = threading.Lock()
        #: Ends that could not be written yet: `(path, row)`.
        self._owed: list[tuple[Path, dict]] = []

    def give(self, path: Path, permit: Permit, row: dict, ends: int) -> bool:
        """`permit` held once it is on the disk; not where it could not be written, nor where a
        permission was ended since `ends` was read."""
        with self._lock:
            if ends != self.ends or _over(path) or not _write(
                    path, {**row, "what": "eye_lamp", "may_be_lit": True,
                           "session": permit.session, "opening": permit.opening}):
                return False
            self.held = permit
            return True

    def end(self, path: Path | None, row: dict) -> None:
        """**No permission from here on**: here first, then on the disk, and only then does the caller
        send anything. **It never fails**: an end that cannot be written holds all the same, and is
        written as soon as it can be (`write_owed`)."""
        self.held = None
        with self._lock:
            self.held = None
            self.ends += 1
            if path is not None:
                row = {**row, "what": "eye_lamp", "may_be_lit": False}
                if not _write(path, row):
                    self._owed.append((path, row))

    def write_owed(self) -> bool:
        """The ends that could not be written, tried again; whether none is left."""
        if self._owed:
            with self._lock:
                self._owed = [(path, row) for path, row in self._owed if not _write(path, row)]
        return not self._owed

    @staticmethod
    def read(path: Path) -> Permit | None:
        """**The permission a session's own record holds**, for one taken up again after a restart of
        ours. Only the last word counts, and a line that cannot be read, a crash's, may have been an
        end: it leaves none."""
        permit = None
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return None
        for line in lines:
            try:
                row = json.loads(line)
                if row["what"] != "eye_lamp":
                    continue
                permit = Permit(row["session"], row["opening"], str((row["by"] or {}).get("name")),
                                row["at"]) if row["may_be_lit"] is True else None
            except (ValueError, KeyError, TypeError, AttributeError):
                permit = None
        return permit


_APPENDING = threading.Lock()


def append(path: Path, row: dict) -> None:
    """One line more at the end of a session's record, **on a line of its own**, whatever a crash left
    half written there; all of it or none (`codelog.append_lines`). One thread at a time, since a
    release writes from its own; never the trial loop's."""
    with _APPENDING:
        append_lines(path, json.dumps(row, sort_keys=True) + "\n")


def _over(path: Path) -> bool:
    """Whether its session has its `DONE`: it is never taken up again, and no row is added to it."""
    return (path.parent / "DONE").exists()


def _write(path: Path, row: dict) -> bool:
    """One line more, on the disk itself before this returns; whether nothing is left to write."""
    if _over(path):
        return True
    try:
        append(path, row)
        with path.open("rb") as written:
            os.fsync(written.fileno())
    except OSError:
        return False
    return True


# ---- the number on each request that acts ------------------------------------------------------

#: **The requests that act**, each of which carries its `order` (wl-xgaze's rule of 2026-12-25).
ORDERED = ("open", "head", "lamp", "behavior_lamps", "close")
MOST = 2**63 - 1


def lights(command: str, fields: dict) -> bool:
    """**Whether a request could light a lamp**, one at the eye or a behavior lamp: any `open`, a head
    said to be anything but free, a level above zero."""
    if command == "head":
        return fields.get("head") != FREE
    if command == "lamp":
        return fields.get("w_m2") != 0
    return command in ("open", "behavior_lamps")


class Orders:
    """**One rising number for every process of this computer** (`next`): the larger of the last one
    plus 1 and the microseconds since 1970, on the disk before it is given out, under a lock on the
    file. A lost file or a clock set back costs nothing but a refusal: the tracker's own highest, as
    its `state` says it, is counted in (`heard`). Taken on the thread that sends, never on the trial
    loop's."""

    def __init__(self, path: Path, wall: Callable[[], float]):
        self.path, self.wall = path, wall
        self._highest = 0

    def heard(self, highest: int | None) -> None:
        """The highest number the tracker says it has seen."""
        if highest is not None and highest > self._highest:
            self._highest = highest

    def next(self) -> int | None:
        """The next number, or `None` where the disk cannot take it: then nothing that lights is sent,
        and what darkens goes without one."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o666), "r+", encoding="ascii",
                      errors="replace") as file:
                self._lock(file)
                said = file.read(32).strip()
                last = int(said) if said.isdecimal() and int(said) <= MOST else 0
                order = max(last, self._highest, int(self.wall() * 1e6) - 1) + 1
                if order > MOST:
                    return None
                file.seek(0)
                # As wide as any, so a shorter one never leaves digits of a longer one behind.
                file.write(f"{order:019d}\n")
                file.truncate()
                file.flush()
                os.fsync(file.fileno())
                self._highest = order
                return order
        except (OSError, ValueError, OverflowError):
            return None

    @staticmethod
    def _lock(file) -> None:
        """The file's lock, waited for `LOCK_S` at most (`BlockingIOError`): a program that hangs with
        it keeps nothing from going dark."""
        until = time.monotonic() + LOCK_S
        while True:
            try:
                return fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if time.monotonic() >= until:
                    raise
                time.sleep(0.002)


# ---- what the tracker holds, against it --------------------------------------------------------


def uncovered(state, ours: bool, permitted: bool) -> str | None:
    """**What must be sent for what `state` (`xgaze.State`) shows**: `"head"`, that the head is free;
    `"close"`; or `None`, where nothing is held or lit that may not be. `ours`: the session held is the
    one open here, or one of ours waiting to be taken up again; `permitted`: the permission is its."""
    lit = state.eye_lamp_on is True
    if state.session is None:
        # With no number to go by it lights nothing, until something that darkens has given it one.
        return "head" if lit or state.unordered else None
    if not ours:
        return "close" if lit or not state.closing else None
    if permitted:
        return None
    if state.unordered and state.head != FREE:
        return "close"
    dark = state.head in (FREE, "unknown", "no animal") or state.without_eyes is True
    return "head" if lit or not dark and not state.closing else None


@dataclass(slots=True)
class Lighting:
    """**The last message of ours that may light a lamp**: when it was sent, and when it was answered.
    `sent` is `-inf` for none."""

    sent: float = -math.inf
    answered: float | None = None

    def settled(self) -> float:
        """From when on it can change nothing any more."""
        return self.sent + TOO_OLD_S if self.answered is None else self.answered


@dataclass(frozen=True, slots=True)
class Seen:
    """One `state`, or that none came (`None`): when it was **asked**, and after which of our
    messages."""

    state: object
    asked: float
    after: object


def lamp_word(lit: bool | None, seen: Seen, last: object, lighting: Lighting,
              session: str | None) -> str:
    """**What a person reads of a lamp**: "on", "off" or "not known", which is never called off. `lit`
    is what `seen` says of it; `last`, our last message that could have changed it; `session`, ours that
    is open there, or `None`. **"off" only from a `state` that was asked after that message, once
    nothing sent before can still light it, and that names our session.**"""
    if lit is None or seen.state is None or seen.after is not last:
        return "not known"
    if lit:
        return "on"
    fresh = seen.asked >= lighting.settled()
    named = session is None or seen.state.session == session
    return "off" if fresh and named else "not known"


class Keeper:
    """**What darkens, sent until it is proved** (`step`), on a thread of its own that ends once there
    is nothing left to do, so that no trial is waited for. `tracker` is `xgaze.Tracker`, of which it
    uses `uncovered_by`, `ask_state`, `darken`, `moment`, `lighting`, `last_sent` and `permission`.
    `start` starts the thread; a test gives its own and takes the steps itself."""

    def __init__(self, tracker, start=None):
        self.tracker = tracker
        self._start = start or (lambda run: threading.Thread(
            target=run, name="wlx eye lamp keeper", daemon=True).start())
        self._lock = threading.Lock()
        self._wake = threading.Event()
        #: Something may be lit, or held, that should not be: nothing is opened until this is false.
        self.busy = False
        #: Of those, only that the box does not say whether the lamp is dark: that keeps no session from
        #: being opened, since the tracker then holds none.
        self.watching = False
        #: What a person pressed, newest first, sent before anything is asked: `(command, session,
        #: recording, who)`, `who` the person (`actor.Actor`).
        self._pressed: list[tuple] = []
        #: The command now out, let go when a person presses.
        self._cut: threading.Event | None = None
        self._last: tuple | None = None
        #: What was sent and what came of it, for the session's own thread to write down.
        self.told: deque = deque()

    def stir(self, *pressed: tuple) -> None:
        """Look, now; and send `pressed` first. From any thread; it never waits."""
        with self._lock:
            for one in pressed:
                self._pressed = [one, *(old for old in self._pressed if old[:3] != one[:3])]
            started, self.busy, self.watching = self.busy, True, False
            self._wake.set()
            if pressed and self._cut is not None:
                self._cut.set()
        if not started:
            try:
                self._start(self.run)
            except RuntimeError:  # No thread to be had: the next `state` stirs again.
                self.busy = False

    def run(self) -> None:
        while True:
            try:
                wait = self.step()
            except Exception as broken:  # noqa: BLE001 -- what darkens never ends with a fault
                self.told.append(("broken", None, None, None, 0.0, None,
                                  f"{type(broken).__name__}: {broken}"[:200], 0.0))
                wait = REPEAT_S
            if wait is None:
                return
            self._wake.wait(wait)

    def step(self) -> float | None:
        """**One look, and what it asks for sent**: how long until the next, or `None` once a `state`
        asked after all of it shows nothing uncovered, and nothing of ours can still light a lamp."""
        self._wake.clear()
        tracker = self.tracker
        for command, session, recording, who in list(self._pressed):
            self._send(command, session, recording, who)
        lighting, sent = tracker.lighting, tracker.last_sent
        cut = self._going()
        seen = tracker.ask_state(cut)
        if seen.state is None and cut.is_set():
            return 0.0
        if seen.state is None:
            self.watching = False
            self.told.append(("silent", None, None, None, "", None, "", seen.asked))
            return REPEAT_S
        state = seen.state
        with self._lock:
            self._pressed = [one for one in self._pressed if one[1] == state.session]
        act = tracker.uncovered_by(state)
        if act is not None:
            self.watching = False
            named = act, state.session, state.recording
            if named == self._last and act == "head":
                act = "close" if state.session is not None else act  # "free" was not enough.
            again = (act, state.session, state.recording) == self._last
            taken = self._send(act, state.session, state.recording, None)
            return 0.0 if taken and not again else REPEAT_S
        if self._pressed:
            return REPEAT_S
        if (tracker.last_sent is not sent or tracker.lighting is not lighting
                or seen.asked < lighting.settled()):
            return WATCH_S
        if state.eye_lamp_on is None and tracker.permission.held is None:
            self.watching = True
            return REPEAT_S  # Dark is not proved: the box does not answer the tracker.
        with self._lock:
            if self._wake.is_set():
                return 0.0
            self.busy, self._last = False, None
        self.told.append(("rest", state.session, None, None, "", None, "", seen.asked))
        return None

    def _going(self) -> threading.Event:
        with self._lock:
            self._cut = threading.Event()
            if self._wake.is_set():
                self._cut.set()  # Pressed since this step began: nothing is waited for.
            return self._cut

    def _send(self, command: str, session: str | None, recording: int | None, who) -> bool:
        """Sent once; whether it was answered as done."""
        cut, at = self._going(), self.tracker.moment()
        done, answer, why = self.tracker.darken(command, session, recording, who, cut)
        self.told.append((command, session, recording, who, at, answer, why, self.tracker.moment()))
        if done:
            self._last = command, session, recording
            with self._lock:
                self._pressed = [one for one in self._pressed
                                 if one[:3] != (command, session, recording)]
        return done
