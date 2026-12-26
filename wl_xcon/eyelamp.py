"""**The lamp at the animal's eye: the one rule on when it may be lit** (XC-958; the contract with
wl-xgaze, its part 7; 2026-12-25). Welfare-relevant, and all of the rule is here, so that a person can
read it whole; `xgaze` holds the rest of the eye tracker's session, and asks here.

**The rule: a person's last word decides.** The eye lamp may be lit only while the last word is a named
person's that the head is fixed, in this session, for this opening of it (`Permit`). Then:

1. **A release, or an End, is a word of its own**, whatever is open or known, and so is whatever else
   ends one: another session, a head the box does not know any more, a refusal (`Permission.end`). A
   "fixed" counts only if no such word came after what its person was shown as they clicked
   (`xgaze.Tracker.changes`).
2. **What lights waits for the disk; what darkens never does.** A "fixed" is on the disk before the
   first message that lights (`Permission.give`), and is looked at once more as that message leaves. A
   word that ends it holds in memory at once, is sent at once, and is written beside that (`Beside`),
   until the disk takes it.
3. **After a restart of ours no permission counts by itself.** The lamp may stay as it was for
   `UNASKED_S` at most (a setting, "no limit" too), for a person to say that the head is still fixed; no
   trial reads the eyes until then, and nothing that lights is sent (`Permission.left`).
4. Whatever the tracker holds or lights that this does not cover is told to go dark, whoever's session
   it is, again and again until it is answered **and** a `state` asked after it shows it (`uncovered`,
   `Keeper`), before anything is opened. That waits for no trial.
5. Each request that acts carries a number that only rises (`Orders`), so the tracker refuses one that
   lights and arrives late, after a release; one that darkens it never refuses for its number.
6. **One program for each eye tracker** (`only_one`).
7. What a person reads of a lamp comes from `lamp_word` alone: "off" only from a `state` that was asked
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

#: **How long the eye lamp may stay lit after a restart of ours with nobody saying that the head is
#: still fixed**, whether the session was taken up again or not. **The PI's to decide**: a proposal of
#: 2026-12-25, and `wlx taskd --eye-lamp-limit` sets another, or none (`math.inf`): then the lamp stays
#: until a person says, which is what the PI chose for wl-xgaze that day for a wl-xcon that is gone. With
#: any of them a person is asked, and no trial reads the eyes before the answer. **While no program of ours runs nothing here counts**: by the contract the lamps then stay
#: on until a person closes the session (7.3 point 8), and only wl-xgaze's own limit holds, every lamp
#: dark after 60 s of silence of its own programs towards the box (7.3 point 4).
UNASKED_S = 600.0

# **Engineering defaults, unmeasured, but `TOO_OLD_S`**, which is the contract's (7.1 point 4).
#: How long after an unanswered "free" or `close` it is sent again; and a word the disk did not take.
REPEAT_S = 1.0
#: The pause while an act that may light a lamp is still out, or may still be taken.
WATCH_S = 0.1
#: The longest the lock on the numbers' file is waited for.
LOCK_S = 0.2
#: What lights a lamp is refused by the tracker once it is this old, so one that had no answer may
#: still be taken until then, and not after.
TOO_OLD_S = 5.0
#: How many numbers are kept for what darkens, with each one that is stored (`Orders.dark`).
SPARE = 1000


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
    once a frame: an attribute, no lock. `left`: the permission a program before this one had, which lets
    the lamp stay as it is until `until` (`clock`) and does nothing else. `ends` counts every word that
    ended one, so what a person was shown before it is told from what holds now.

    **The last word is one file for each eye tracker** (`path`), whatever the session, replaced whole:
    `n`, a number that only rises; `fixed`; and since when nobody has been asked. The session's own
    record gets an `eye_lamp` row of each too, which nothing here reads."""

    def __init__(self, path: Path, wall: Callable[[], float], clock: Callable[[], float],
                 beside: Callable[[], None] = lambda: None, unasked_s: float | None = None):
        self.path, self.wall, self.clock, self._beside = path, wall, clock, beside
        #: `UNASKED_S`, or what this rig sets; `math.inf` for no limit.
        self.unasked_s = UNASKED_S if unasked_s is None else unasked_s
        self.held: Permit | None = None
        self.left: Permit | None = None
        self.until = -math.inf
        self.ends = 0
        #: Short, and never held over a write; `_disk` is the writers' own.
        self._lock, self._disk = threading.Lock(), threading.Lock()
        #: The words that ended one and are not on the disk yet: `[n, rows, row]`; whether the first of
        #: them was tried in vain.
        self._owed: deque = deque()
        #: The word found, with when this program started, while the disk has not taken that.
        self._started: dict | None = None
        self.refused = False
        #: Why the last word ended one, where that is what it says.
        self.why = ""
        self._n = 0
        self._found()

    def _found(self) -> None:
        """**What a program before this one left** (rule 3). A file that is missing or cannot be read, or
        says anything but "fixed", leaves nothing. When the first program after the word started is
        kept in it, so that one started again and again does not begin the time anew."""
        try:
            word = json.loads(self.path.read_text(encoding="utf-8"))
            self._n = int(word["n"])
            if word["fixed"] is not True:
                self.why = str(word.get("why") or "")
                return
            left = Permit(str(word["session"]), int(word["opening"]), str(word["by"]), float(word["at"]))
            now = self.wall()
            since = float(now if word.get("since") is None else word["since"])
            # A clock set back since says nothing of how long it was: no time is left then.
            stays = (self.unasked_s if math.isinf(self.unasked_s)
                     else since + self.unasked_s - now if since <= now else 0.0)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            return
        if word.get("since") is None:
            started = {**word, "since": now}
            self._started = None if self._put(started) else started
        self.left, self.until = left, self.clock() + stays

    def _next(self) -> int:
        self._n = max(self._n + 1, int(self.wall() * 1e6))
        return self._n

    def covers(self, session: str) -> bool:
        """Whether the lamp may stay lit in `session`."""
        held, left = self.held, self.left
        return (held is not None and held.session == session
                or left is not None and left.session == session and self.clock() < self.until)

    def give(self, rows: Path, permit: Permit, row: dict, ends: int) -> bool:
        """`permit` held once it is on the disk, after every word before it; not where it could not be
        written, nor where a word ended one since `ends` was read."""
        if not self.write_owed():
            return False
        with self._lock:
            if ends != self.ends:
                return False
            n = self._next()
        with self._disk:
            put = _write(rows, {**row, "what": "eye_lamp", "may_be_lit": True,
                                "session": permit.session, "opening": permit.opening}) and self._put(
                {"n": n, "fixed": True, "session": permit.session, "opening": permit.opening,
                 "by": permit.by, "at": permit.at, "since": None})
            put = put and not _over(rows)
        with self._lock:
            if put and ends == self.ends:
                self.held, self.left = permit, None
                return True
        self.end(rows, {**row, "why": "not written"})  # Either file may say "fixed" all the same.
        return False

    def end(self, rows: Path | None, row: dict) -> None:
        """**No permission from here on**: here and now, and the caller sends what darkens at once. **It
        never fails and never waits**: it is written beside that (`write_owed`)."""
        self.held = self.left = None
        with self._lock:
            self.held = self.left = None
            self.ends, self.why = self.ends + 1, row["why"]
            self._owed.append([self._next(), rows, {**row, "what": "eye_lamp", "may_be_lit": False,
                                                    "session": None, "opening": None}])
        self._beside()

    def overdue(self) -> bool:
        """Whether nobody has said for `unasked_s` that the head is still fixed."""
        return self.left is not None and self.clock() >= self.until

    @property
    def owed(self) -> bool:
        return bool(self._owed or self._started)

    def write_owed(self) -> bool:
        """What is not on the disk yet, tried in its order; whether none is left. A session's own row
        that cannot be written keeps no word from its file."""
        with self._disk:
            if self._started is not None and not self._put(self._started):
                self.refused = True
                return False
            self._started = None
            for one in list(self._owed):
                n, rows, row = one
                put = self._put({"n": n, "fixed": False, "session": None, "opening": None,
                                 "by": None if row.get("by") is None else row["by"].get("name"),
                                 "at": row.get("at"), "why": row.get("why"), "since": None})
                if put and (rows is None or _write(rows, row)):
                    self._owed.remove(one)
                else:
                    self.refused = True
                    return False
            self.refused = False
            return True

    def _put(self, word: dict) -> bool:
        """The last word replaced by `word`, whole, on the disk itself; never by an older one."""
        try:
            try:
                if json.loads(self.path.read_text(encoding="utf-8"))["n"] > word["n"]:
                    return True
            except (OSError, ValueError, KeyError, TypeError):
                pass
            self.path.parent.mkdir(parents=True, exist_ok=True)
            beside = self.path.with_name(self.path.name + ".new")
            with beside.open("w", encoding="utf-8") as file:
                file.write(json.dumps(word, sort_keys=True))
                file.flush()
                os.fsync(file.fileno())
            os.replace(beside, self.path)
            return True
        except OSError:
            return False


_APPENDING = threading.Lock()


def append(path: Path, row: dict) -> None:
    """One line more at the end of a session's record, **on a line of its own**, whatever a crash left
    half written there; all of it or none (`codelog.append_lines`). One thread at a time, since a
    release's row comes from a thread of its own; never the trial loop's."""
    with _APPENDING:
        append_lines(path, json.dumps(row, sort_keys=True) + "\n")


def _over(path: Path) -> bool:
    """Whether its session has its `DONE`: it is never taken up again, and no row is added to it."""
    return (path.parent / "DONE").exists()


def _write(path: Path, row: dict) -> bool:
    """One line more in a session's record; whether nothing is left to write."""
    try:
        if not _over(path):
            append(path, row)
    except OSError:
        return False
    return True


# ---- one program for each eye tracker ----------------------------------------------------------


class TrackerTaken(Exception):
    """Another program of this computer uses that eye tracker; who, in plain words."""


def only_one(path: Path, who: str):
    """**This program's alone, until the file given back is closed** or the program is gone, however it
    ended: a lock on a file named for the eye tracker's address. `TrackerTaken` names who holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    file = open(os.open(path, os.O_RDWR | os.O_CREAT, 0o666), "r+", encoding="utf-8")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        said = file.read(500).strip()
        file.close()
        raise TrackerTaken(f"another wlx taskd on this computer uses this eye tracker "
                    f"({said or 'it does not say which'})") from None
    file.truncate(0)
    file.write(who)
    file.flush()
    return file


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
    """**One rising number for every process of this computer**: the larger of the last one plus 1 and
    the microseconds since 1970, on the disk before it is given out, under a lock on the file. **What
    lights waits for that (`next`); what darkens does not (`dark`)**: `SPARE` numbers above each one are
    stored with it, and are kept for what darkens. A lost file or a clock set back costs nothing but a
    refusal: the tracker's own highest, as its `state` says it, is counted in (`heard`)."""

    def __init__(self, path: Path, wall: Callable[[], float]):
        self.path, self.wall = path, wall
        self._highest = 0
        #: The numbers stored and not given out yet: the next, and the last.
        self._spare = (1, 0)
        self._lock = threading.Lock()

    def heard(self, highest: int | None) -> None:
        """The highest number the tracker says it has seen."""
        if highest is not None and highest > self._highest:
            self._highest = highest

    def next(self) -> int | None:
        """The next number, or `None` where the disk cannot take it: then nothing that lights is
        sent."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o666), "r+", encoding="ascii",
                      errors="replace") as file:
                self._alone(file)
                said = file.read(32).strip()
                last = int(said) if said.isdecimal() and int(said) <= MOST else 0
                order = max(last, self._highest, self._spare[1], int(self.wall() * 1e6) - 1) + 1
                if order + SPARE > MOST:
                    return None
                file.seek(0)
                # As wide as any, so a shorter one never leaves digits of a longer one behind.
                file.write(f"{order + SPARE:019d}\n")
                file.truncate()
                file.flush()
                os.fsync(file.fileno())
        except (OSError, ValueError, OverflowError):
            return None
        with self._lock:
            self._highest = max(self._highest, order)
            self._spare = order + 1, order + SPARE
        return order

    def dark(self) -> int | None:
        """**A number for what darkens, at once**: stored already, and above every one of ours that
        lights. `None` where none could be stored, and it goes without; the last one again once they
        are used up, which the tracker takes."""
        with self._lock:
            order, last = self._spare
            if order > last:
                return last or None
            self._spare = min(order + 1, last), last
            return order

    @staticmethod
    def _alone(file) -> None:
        """The file's lock, waited for `LOCK_S` at most (`BlockingIOError`), so that a program that
        hangs with it is no reason to hang too."""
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


class Worker:
    """**A thread of its own for as long as the program runs** (`run`), so that nothing has to start one
    when it is needed. `revive` starts it; `alive` is looked at before each trial. `by_hand`, a test takes
    the steps itself."""

    name = "wlx eye lamp"

    def __init__(self, by_hand: bool = False):
        self._wake = threading.Event()
        self._over = False
        self._thread: threading.Thread | None = None
        self._by_hand, self._starting = by_hand, threading.Lock()
        #: It had a thread that ended by itself, and nobody has been told.
        self.died = False

    def revive(self) -> bool:
        """Started, or started again; whether it runs."""
        with self._starting:
            if not (self.alive or self._over):
                self.died = self.died or self._thread is not None
                thread = threading.Thread(target=self._run, name=self.name, daemon=True)
                try:
                    thread.start()
                    self._thread = thread
                except RuntimeError:  # No thread to be had.
                    pass
            return self.alive

    @property
    def alive(self) -> bool:
        return self._by_hand or self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._over:
            self._wake.wait(self.due())

    def gone(self) -> None:
        """Ended, as the program leaves."""
        self._over = True
        self._wake.set()

    def due(self) -> float | None:
        """What is due done; how long until the next, `None` until it is woken."""
        raise NotImplementedError


class Beside(Worker):
    """**The writing that nothing waits for**: each word that ended a permission, until the disk takes
    it."""

    name = "wlx eye lamp writer"

    def __init__(self, permission: Permission, by_hand: bool = False):
        self.permission = permission
        super().__init__(by_hand)
        permission._beside = self._wake.set
        if permission.owed:
            self._wake.set()

    def due(self) -> float | None:
        self._wake.clear()
        try:
            return None if self.permission.write_owed() else REPEAT_S
        except Exception:  # noqa: BLE001 -- tried again, whatever it was
            self.permission.refused = True
            return REPEAT_S


class Keeper(Worker):
    """**What darkens, sent until it is proved** (`step`), on a thread that waits for no trial and that
    no trial waits for. `tracker` is `xgaze.Tracker`, of which it uses `expire`, `uncovered_by`,
    `ask_state`, `darken`, `moment`, `lighting`, `last_sent` and `permission`."""

    name = "wlx eye lamp keeper"

    def __init__(self, tracker, by_hand: bool = False):
        self.tracker = tracker
        self._lock = threading.Lock()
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
        super().__init__(by_hand)

    def stir(self, *pressed: tuple) -> None:
        """Look, now; and send `pressed` first. From any thread; it never waits, unless the keeper's own
        thread is gone and none can be had: then the caller's takes a step."""
        with self._lock:
            for one in pressed:
                self._pressed = [one, *(old for old in self._pressed if old[:3] != one[:3])]
            self.busy, self.watching = True, False
            self._wake.set()
            if pressed and self._cut is not None:
                self._cut.set()
        if not self.alive and not self.revive() and pressed and not self._over:
            self.due()

    def due(self) -> float | None:
        try:
            self.tracker.expire()
            with self._lock:
                if not self.busy:
                    self._wake.clear()
            if self.busy:
                return self.step()
            permission = self.tracker.permission
            return None if permission.left is None or math.isinf(permission.until) else max(
                0.0, permission.until - self.tracker.clock())
        except Exception as broken:  # noqa: BLE001 -- what darkens never ends with a fault
            self.told.append(("broken", None, None, None, 0.0, None,
                              f"{type(broken).__name__}: {broken}"[:200], 0.0))
            return REPEAT_S

    def step(self) -> float | None:
        """**One look, and what it asks for sent**: how long until the next, 0 once a `state`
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
            # Taken with no word on the lamps (`None`): not sent again but for a `state` that shows one lit.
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
        return 0.0

    def _going(self) -> threading.Event:
        with self._lock:
            self._cut = threading.Event()
            if self._wake.is_set():
                self._cut.set()  # Pressed since this step began: nothing is waited for.
            return self._cut

    def _send(self, command: str, session: str | None, recording: int | None, who) -> bool | None:
        """Sent once; what came of it (`xgaze.Tracker.darken`)."""
        cut, at = self._going(), self.tracker.moment()
        done, answer, why = self.tracker.darken(command, session, recording, who, cut)
        self.told.append((command, session, recording, who, at, answer, why, self.tracker.moment()))
        if done:
            self._last = command, session, recording
        if done is not False:
            with self._lock:
                self._pressed = [one for one in self._pressed
                                 if one[:3] != (command, session, recording)]
        return done
