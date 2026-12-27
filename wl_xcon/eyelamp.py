"""**The lamp at the animal's eye: the one rule on when it may be lit** (XC-958; the contract with wl-xgaze,
its part 7; 2026-12-25). Welfare-relevant: the PI approved these rules as built on 2026-12-26, and kept
them off the protected list. All of the rule is here, so that a person can read it whole; `xgaze` holds
the rest of the eye tracker's session, and is built on `Gate`.

**One door for light: `Wire.ask`**, the only way to the tracker, whoever calls it. It judges a request by
what it says: one that could light a lamp leaves only on a `_Pass`, made here for exactly that request, once,
and good for a few seconds. One that lights the lamp at the eye gets its pass in the same step as the
person's permission (`Permission.give`), and that step takes nothing but a `Click` that was checked against
what has happened since its page was drawn (`Gate._clicked`).

**The rule: a person's last word decides.** The eye lamp may be lit only while the last word is a named
person's that the head is fixed, in this session, for this opening of it (`Permit`). Then:

1. **A release, or an End, is a word of its own**, whatever is open or known, and so is whatever else
   ends one: another session, a head the box does not know any more, a refusal (`Permission.end`). A
   "fixed" counts only if no such word came after what its person was shown as they clicked
   (`Gate.changes`).
2. **What lights waits for the disk; what darkens never does.** A "fixed" is on the disk before the
   first message that lights (`Permission.give`), and is looked at once more as that message leaves
   (`Permission.lets`). A word that ends it holds in memory at once, is sent at once, and is written
   beside that (`Beside`), until the disk takes it.
3. **After a restart of ours no permission counts by itself.** The lamp may stay as it was for
   `UNASKED_S` at most (a setting, "no limit" too), for a person to say that the head is still fixed; no
   trial reads the eyes until then, and nothing that lights is sent (`Permission.left`). Two clocks count
   it, across restarts too, and the shorter time holds (`Permission._found`, `time_left`). **The count
   begins with the first start after the word**: a computer that starts again before that leaves the time
   whole, and one that starts again after it leaves none (`this_boot`). **A last word
   that cannot be read, or cannot be written now, leaves no time at all**, whatever the setting. A start
   that fails, waits or hangs counts too (`xgaze.time_left`), and asks nobody, so it darkens what this
   computer's own last word left lit, again and again until it is confirmed (`service.run`, `Gate.no_start`,
   `Gate.goes_on`).
   **A word that darkens counts as "asked" until the tracker is seen to have done it** (`Permission.unproved`,
   on the disk too): the next start sends "free" again, and goes on until it is confirmed. **A start that
   names no eye tracker sends nothing, and warns** until a person says that the lamp is off (`may_be_lit`).
4. Whatever the tracker holds or lights that this does not cover is told to go dark, whoever's session
   it is, again and again until it is answered **and** a `state` asked after it shows it (`uncovered`,
   `Keeper`), before anything is opened. That waits for no trial.
5. Each request that acts carries a number that only rises (`Orders`), so the tracker refuses one that
   lights and arrives late, after a release; one that darkens it never refuses for its number.
6. **One program for each eye tracker**, of every account of this computer (`only_one`). Where that cannot
   be made sure of, this one darkens and lights nothing (`Permission.alone`).
7. What a person reads of a lamp comes from `lamp_word` alone: "off" only from a `state` that was asked
   after the last message of ours that could have changed it.

Standard library only, and POSIX (`fcntl`), but for `codelog.append_lines` and `actor`.
"""

from __future__ import annotations

import fcntl
import functools
import json
import math
import os
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .actor import Actor
from .codelog import append_lines

FIXED, FREE = "fixed", "free"

#: **How long the eye lamp may stay lit after a restart of ours with nobody saying that the head is still
#: fixed**, whether the session was taken up again or not. **Decided by the PI, 2026-12-26: 10 minutes,
#: and each rig can set another**, `wlx taskd --eye-lamp-limit`, or none (`math.inf`): then the lamp
#: stays until a person says. For a wl-xcon that is gone for good the PI's choice of 2026-12-25 stands,
#: "stay on until closed". The contract allows this "free" of ours by name, `who` "wl-xcon", and leaves
#: the minutes to the PI (at wl-xgaze's `2419076`). With any of them a person is asked, and no trial
#: reads the eyes before the answer. **While no program of ours runs nothing here counts**: by the
#: contract the lamps then stay on until a person closes the session (7.3 point 8), and only wl-xgaze's
#: own limit holds, every lamp dark after 60 s of silence of its own programs towards the box (7.3 point
#: 4).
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
#: How long a request that could light a lamp may take to leave, from the person's word on (`_Pass`): an
#: engineering default, unmeasured.
PASS_S = 5.0
#: Why what a program before this one left does not count.
UNREAD, UNKEPT = "not readable", "not kept"
#: Why one ended where the program did not start (`Gate.no_start`).
NOT_STARTED = "not started"
#: How long a start that failed sees to the lamp before it ends, at most: "off" is read from a `state` asked
#: once whatever a program before it sent can light nothing any more (`TOO_OLD_S`).
NO_START_S = 10.0
#: How often what goes on darkening after that is seen to: new numbers stored, its thread running
#: (`Gate.goes_on`); and how long until a try that broke is begun again (`service._go_dark`).
DARK_AGAIN_S = 5.0
#: How long a start that is told "off" waits at most for its word to reach the disk (`Gate.kept`).
KEPT_S = 5.0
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


#: Longer than any time a rig sets, in seconds: what has gone where there is no telling.
LONG_S = 1e12


@functools.cache
def this_boot() -> str | None:
    """**This start of this computer**, by the name its system gives it, another each time; `None` where it
    gives none."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip() or None
    except (OSError, ValueError):
        pass
    try:  # macOS.
        return subprocess.run(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], capture_output=True,
                              text=True, timeout=2.0).stdout.strip() or None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class PageShown(int):
    """**What a person's page showed of the head as they clicked "fixed"** (`Gate.changes`, then), made
    where their request is read and nowhere else (`link._confirmed`). A plain number is none (`_clicked`),
    so no caller can answer for a person with what holds now."""


class Click:
    """**A person's "the head is fixed", clicked on a page that shows things as they are now**: made by
    `Gate._clicked` alone, and good for one permission. `ends` is `Permission.ends` as it was checked."""

    __slots__ = ("ends", "used")

    def __init__(self, ends: int):
        self.ends, self.used = ends, False


@dataclass(frozen=True, slots=True)
class _Pass:
    """**One request that could light a lamp may leave**: this command with these fields, until `until`
    (`clock`), and only while `permit` is held; `None` for one that cannot light the lamp at the eye."""

    command: str
    fields: dict
    permit: Permit | None
    until: float


class Permission:
    """**The one permission of this rig, or none.** `held` is what a trial that reads the eyes looks at
    once a frame: an attribute, no lock. `left`: the permission a program before this one had, which lets
    the lamp stay as it is until `until` (`clock`) and does nothing else. `ends` counts every word that
    ended one, so what a person was shown before it is told from what holds now.

    **The last word is one file for each eye tracker** (`path`), whatever the session, replaced whole:
    `n`, a number that only rises; `fixed`; since when nobody has been asked; and, of one that ended it,
    `dark`, whether the lamp has been seen to be off since. The session's own
    record gets an `eye_lamp` row of each too, which nothing here reads."""

    def __init__(self, path: Path, wall: Callable[[], float], clock: Callable[[], float],
                 beside: Callable[[], None] = lambda: None, unasked_s: float | None = None,
                 alone: bool = True, boot: str | None = None):
        self.path, self.wall, self.clock, self._beside = path, wall, clock, beside
        #: Which start of the computer this is (`this_boot`), `None` where it cannot be told.
        self.boot = boot
        #: Whether no other program can have this eye tracker (`only_one`): if not, none is ever given.
        self.alone = alone
        #: `UNASKED_S`, or what this rig sets; `math.inf` for no limit.
        self.unasked_s = UNASKED_S if unasked_s is None else unasked_s
        self._held: Permit | None = None
        self._left: Permit | None = None
        #: The one request that could light a lamp and may leave now (`lets`), or `None`.
        self._pass: _Pass | None = None
        #: Until when, on `clock` and on `wall`: whichever says first that it is over (`time_left`).
        self.until = self._day = -math.inf
        #: Why what a program before this one left does not count: `UNREAD`, `UNKEPT`, or "".
        self.lost = ""
        self.ends = 0
        #: Short, and never held over a write; `_disk` is the writers' own.
        self._lock, self._disk = threading.Lock(), threading.Lock()
        #: The words that ended one and are not on the disk yet: `[n, rows, row]`; whether the first of
        #: them was tried in vain.
        self._owed: deque = deque()
        self.refused = False
        #: Why the last word ended one, where that is what it says.
        self.why = ""
        #: **What darkens was asked for, and the tracker has not confirmed it** (`proved`); since when.
        self.unproved, self.asked_at = False, -math.inf
        #: The last word that ended one: its number, and what it said.
        self._ended: tuple[int, dict] = (0, {})
        self._n = 0
        self._found()

    @property
    def held(self) -> Permit | None:
        """Read by anybody, and set by `give` and `end` alone."""
        return self._held

    @property
    def left(self) -> Permit | None:
        return self._left

    def _found(self) -> None:
        """**What a program before this one left** (rule 3). A file that is missing, or says anything but
        "fixed", leaves nothing. When the first program after the word started is kept in it, so that
        one started again and again does not begin the time anew. **One that cannot be read, or that
        cannot be written now, leaves nothing either**: a word that ended it may have been lost, and the
        time could not be kept. That is a word of its own, written as soon as the disk takes it.

        **How long it has been, by the clock that says longest**: the wall's, or `clock`, which nobody sets
        and which goes on from one program to the next until the computer starts again. Where either has
        gone back there is no telling, so no time is left. **Nor is any where the computer has started again
        since the count began** (`this_boot`), or may have: only the wall's clock would count across that,
        and one that a computer loses each time it starts would put the end off for ever. **What each start
        finds gone is kept as gone** (`since` and `steady` are moved back by it), so the count, once begun, is
        never longer at a later start, whatever a clock says then. A word that no program has found yet has no
        count to go on, so the first start gives the time whole, whatever happened to the computer."""
        now, steady = self.wall(), self.clock()
        try:
            word = json.loads(self.path.read_text(encoding="utf-8"))
            self._n = int(word["n"])
            if word["fixed"] is False:
                self.why, self.unproved = str(word.get("why") or ""), word.get("dark") is not True
                self._ended = self._n, {"by": {"name": word.get("by")}, "at": word.get("at"), "why": self.why}
                return
            if word["fixed"] is not True:
                raise ValueError
            left = Permit(str(word["session"]), int(word["opening"]), str(word["by"]), float(word["at"]))
            first = word.get("since") is None
            since, began = (now, steady) if first else (float(word["since"]), float(word["steady"]))
            same = first or self.boot is not None and word.get("boot") == self.boot
            gone = max(now - since, steady - began) if same and now >= since and steady >= began else LONG_S
            since, began = now - gone, steady - gone
            stays = self.unasked_s if math.isinf(self.unasked_s) else max(0.0, self.unasked_s - gone)
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            self.lost = UNREAD
        else:
            word.pop("said_off", None)  # That was of the time before this program.
            if self.alone and self._put({**word, "since": since, "steady": began, "boot": self.boot}):
                self._left, self._day, self.until = left, now + stays, steady + stays
                return
            self.lost = UNKEPT
        self.end(None, {"why": self.lost, "by": None, "at": now})

    def time_left(self) -> float:
        """How long the lamp may still stay as a program before this one left it, `math.inf` for no limit.
        **By both clocks, and the shorter counts**: `clock` may stand still while a computer sleeps (it
        does on neither Linux nor macOS, `welfare.steady_seconds`), and `wall` can be set back."""
        return max(0.0, min(self.until - self.clock(), self._day - self.wall()))

    def _next(self) -> int:
        self._n = max(self._n + 1, int(self.wall() * 1e6))
        return self._n

    def covers(self, session: str) -> bool:
        """Whether the lamp may stay lit in `session`."""
        held, left = self.held, self.left
        return (held is not None and held.session == session
                or left is not None and left.session == session and self.time_left() > 0)

    def give(self, rows: Path, permit: Permit, row: dict, click: Click | None,
             request: tuple[str, dict] | None = None) -> bool:
        """`permit` held once it is on the disk, after every word before it; not without a `click` of its
        own, nor where it could not be written, nor where a word ended one since the click was checked.
        `request`, `(command, fields)`: the one that lights the lamp for it, which may leave now."""
        if not isinstance(click, Click) or click.used or not self.alone or not self.write_owed():
            return False
        click.used, ends = True, click.ends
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
                self._held, self._left, self.unproved = permit, None, False
                if request is not None:
                    self._pass = _Pass(request[0], dict(request[1]), permit, self.clock() + PASS_S)
                return True
        self.end(rows, {**row, "why": "not written"})  # Either file may say "fixed" all the same.
        return False

    def unlit(self, command: str, fields: dict, without: bool) -> None:
        """**A request that could light the behavior lamps, and not the one at the eye, may leave**; for one
        that could light that one, nothing happens. `without`: the tracker itself says that the session it
        holds is one without eyes, where a head said to be fixed lights nothing at the eye (7.2b)."""
        if command == "open" and (fields.get("head") == FREE or fields.get("without_eyes") is True) or (
                command == "head" and without):
            with self._lock:
                self._pass = _Pass(command, dict(fields), None, self.clock() + PASS_S)

    def lets(self, command: str, fields: dict) -> bool:
        """**Whether this request, which could light a lamp, may leave now**: exactly the one a pass was
        made for (but for its `order`), once, and while its permission is held."""
        with self._lock:
            one, plain = self._pass, {name: said for name, said in fields.items() if name != "order"}
            if (one is None or (one.command, one.fields) != (command, plain) or self.clock() > one.until
                    or one.permit is not None and self._held is not one.permit):
                return False
            self._pass = None
            return True

    def end(self, rows: Path | None, row: dict) -> None:
        """**No permission from here on**: here and now, and the caller sends what darkens at once. **It
        never fails and never waits**: it is written beside that (`write_owed`), and a program that dies
        before leaves "fixed", which the next start darkens too."""
        self._held = self._left = None
        with self._lock:
            self._held = self._left = self._pass = None
            self.unproved, self.asked_at = True, self.clock()
            self.ends, self.why = self.ends + 1, row["why"]
            self._ended = self._next(), row
            self._owed.append([self._ended[0], rows, {**row, "what": "eye_lamp", "may_be_lit": False,
                                                      "session": None, "opening": None}])
        self._beside()

    def proved(self, asked: float) -> None:
        """**The tracker has confirmed the last word that darkens** (`Gate._proves`), in a `state` asked at
        `asked`: never one that came since. Written over that word, under its own number, so never over a
        "fixed" given since."""
        with self._lock:
            if not self.unproved or asked < self.asked_at:
                return
            self.unproved = False
            self._owed.append([self._ended[0], None, self._ended[1]])
        self._beside()

    def overdue(self) -> bool:
        """Whether nobody has said for `unasked_s` that the head is still fixed."""
        return self.left is not None and self.time_left() <= 0

    @property
    def owed(self) -> bool:
        return bool(self._owed)

    def write_owed(self) -> bool:
        """What is not on the disk yet, tried in its order; whether none is left. A session's own row
        that cannot be written keeps no word from its file."""
        with self._disk:
            for one in list(self._owed):
                n, rows, row = one
                put = self._put({"n": n, "fixed": False, "session": None, "opening": None,
                                 "by": None if row.get("by") is None else row["by"].get("name"),
                                 "at": row.get("at"), "why": row.get("why"), "since": None,
                                 "dark": not self.unproved})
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
            _whole(self.path, word)
            return True
        except OSError:
            return False


def _whole(path: Path, word: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    beside = path.with_name(path.name + ".new")
    with beside.open("w", encoding="utf-8") as file:
        file.write(json.dumps(word, sort_keys=True))
        file.flush()
        os.fsync(file.fileno())
    os.replace(beside, path)


def may_be_lit(path: Path) -> bool:
    """**Whether the last word at `path` leaves a lamp that may still be on**, for a program that does not
    use that eye tracker: "fixed", one that darkens and was never confirmed, or one that cannot be read;
    and nobody has said since that it is off (`said_off`)."""
    try:
        word = json.loads(path.read_text(encoding="utf-8"))
        return not word.get("said_off") and not (word["fixed"] is False and word.get("dark") is True)
    except FileNotFoundError:
        return False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return True


def by_a_persons_word(path: Path) -> bool:
    """**Whether the last word at `path` is a person's "fixed" that no start has come after**: what a
    program that uses the tracker now holds its lamp by. Not one that is only starting, or trying to
    darken, or that has had no answer yet to whether the head is still fixed."""
    try:
        word = json.loads(path.read_text(encoding="utf-8"))
        return word["fixed"] is True and word.get("since") is None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def said_off(path: Path, by: str, at: float) -> bool:
    """**A person says that this lamp is off**: written into the last word, which stays what it was, so that a
    start with the eye tracker still darkens it. Whether the disk took it."""
    try:
        word = json.loads(path.read_text(encoding="utf-8"))
        int(word["n"]), word["fixed"]
    except (OSError, ValueError, KeyError, TypeError):
        word = {"n": int(at * 1e6), "fixed": False, "dark": False, "why": UNREAD}
    try:
        _whole(path, {**word, "said_off": {"by": by, "at": at}})
    except OSError:
        return False
    return True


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
    ended: a lock on a file named for the eye tracker's address, **for every account of this computer**
    (`xgaze.LOCKS`), so one account's file must do for another's: opened to read is enough for a lock.
    `TrackerTaken` names who holds it; `OSError` where there is no telling whether anybody does."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.close(os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o666))
        os.chmod(path, 0o666)  # Whatever this account's own mask is.
    except FileExistsError:
        pass
    try:
        file = open(os.open(path, os.O_RDWR | os.O_NOFOLLOW), "r+", encoding="utf-8", errors="replace")
    except PermissionError:
        file = open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), encoding="utf-8", errors="replace")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        said = file.read(500).strip()
        file.close()
        raise TrackerTaken("another wlx taskd on this computer uses this eye tracker "
                           f"({said or 'it does not say which'})") from None
    except OSError:
        file.close()
        raise
    try:
        os.truncate(file.fileno(), 0)
        os.pwrite(file.fileno(), who.encode("utf-8"), 0)
    except OSError:
        pass  # Another account's file, or no room: locked all the same.
    return file


# ---- the number on each request that acts ------------------------------------------------------

#: **The requests that act**, each of which carries its `order` (wl-xgaze's rule of 2026-12-25).
ORDERED = ("open", "head", "lamp", "behavior_lamps", "close")
MOST = 2**63 - 1


#: **The requests that light nothing, whatever they say**; one that is not known here counts as one that
#: could.
LIGHTLESS = ("state", "check", "apply", "close", "start_eye", "go_on_unmatched", "restart")


def lights(command: str, fields: dict) -> bool:
    """**Whether a request could light a lamp**, one at the eye or a behavior lamp: any `open`, a head
    said to be anything but free, a level that is not zero."""
    if command == "head":
        return fields.get("head") != FREE
    if command == "lamp":
        return fields.get("w_m2") != 0
    return command not in LIGHTLESS


class Wire:
    """**What carries a request to an eye tracker, and the one door for light**: every wire is built on
    this and says only how bytes go (`_carry`), so there is no way to a tracker round `ask`. One that could
    light a lamp goes no further than here unless `permission` has a pass for exactly it."""

    address = ""
    #: Whose passes count: the `Permission` of the tracker this wire was given to; none, and none does.
    permission: Permission | None = None

    def __init_subclass__(cls, **named):
        super().__init_subclass__(**named)
        if "ask" in cls.__dict__:
            raise TypeError(f"{cls.__name__} has an `ask` of its own: a wire says only how it carries")

    def ask(self, command: str, fields: dict, reply_s: float | None, cut: threading.Event) -> dict:
        """The answer, waited for `reply_s` at most (`None`: no limit), or until `cut`; `NoAnswer`."""
        if lights(command, fields) and not (
                self.permission is not None and self.permission.lets(command, fields)):
            return {"refused": "released"}
        return self._carry(command, fields, reply_s, cut)

    def _carry(self, command: str, fields: dict, reply_s: float | None, cut: threading.Event) -> dict:
        raise NotImplementedError

    def renew(self) -> None:
        """The connection closed for good, with whatever was still to leave on it, and a new one made."""
        raise NotImplementedError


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
        #: Whether the last try to store one went well; `Beside` tries again until it does.
        self.stored = True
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
                    raise OverflowError
                file.seek(0)
                # As wide as any, so a shorter one never leaves digits of a longer one behind.
                file.write(f"{order + SPARE:019d}\n")
                file.truncate()
                file.flush()
                os.fsync(file.fileno())
        except (OSError, ValueError, OverflowError):
            self.stored = False
            return None
        with self._lock:
            self._highest = max(self._highest, order)
            self._spare = order + 1, order + SPARE
        self.stored = True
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


# ---- what the tracker says ----------------------------------------------------------------------

EYES = ("left", "right")


class NoAnswer(Exception):
    """No answer came, so whether the tracker acted is not known; `why` in plain words."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


#: The word for a refusal that names none: `ok` false, and only a sentence in `why`. It may have been acted on
#: all the same (`xgaze-run` says so where a tracker stopped before it answered).
UNNAMED = "not_named"


def _says(answer: dict, words: str) -> bool:
    return any(isinstance(said, str) and words in said.lower() for said in (answer.get("refused"), answer.get("why")))


def none_open(answer: dict) -> bool:
    """**Whether a refused `close` says that no session is open**: then it is closed, though an earlier `close`
    was refused (the tracker's own words, 2026-12-27; it names no word for them)."""
    return refused_word(answer) is not None and _says(answer, "no session is open")


def being_closed(answer: dict) -> bool:
    """Whether a refused `close` says that the session is being closed already."""
    return answer.get("refused") == "closing" or _says(answer, "being closed already")


def refused_word(answer: dict) -> str | None:
    """The word a refused answer names, or `None` for one that is no refusal."""
    word = answer.get("refused")
    if word is None and answer.get("ok") is False:
        return UNNAMED
    return word if word is None or isinstance(word, str) else repr(word)[:80]


def taken(command: str, answer: dict | None) -> bool | None:
    """**What the answer to `close`, or to a "free", says** (7.3 points 2 and 3): done, `True`; not done, so
    it is sent again, `False`; or `None`, a "free" that was taken while the tracker cannot know whether the
    lamps are dark, which is not sent again and is never read as dark. **Only `lamps_dark` true is a word
    that they are.** A `close` refused because no session is open is done."""
    if command == "close" and answer is not None and none_open(answer):
        return True
    if answer is None or refused_word(answer) is not None:
        return False
    if command != "head" or answer.get("session_is", "open") != "open":
        return True
    dark = answer.get("lamps_dark", False)
    return True if dark is True else None if dark is None else False


def _bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


@dataclass(frozen=True, slots=True)
class State:
    """**One answer to `state`**, read whole. `None` in a field is *not known*, never *off*.
    `session` and `recording` are the session the tracker holds, both `None` when it holds none."""

    session: str | None
    recording: int | None
    head: str | None
    without_eyes: bool | None
    eye_lamp_on: bool | None
    lamp_w_m2: float | None
    behavior_lamps_lit: bool | None
    behavior_video_recording: bool | None
    pulses: tuple[str | None, str | None]
    warnings: tuple[str, ...]
    codes: tuple[str, ...]
    reason: str
    #: The session was closed there, and its files are still being finished (`recording`'s own
    #: `closing`), so it is not open.
    closing: bool = False
    #: The highest `order` it has seen, `None` where it does not say; and whether it says that it has
    #: none, and so lights nothing until something that darkens has given it one (`Orders`).
    highest: int | None = None
    unordered: bool = False

    @classmethod
    def read(cls, answer: dict) -> "State | None":
        """`answer` read, or `None` where it does not say which session is held: with that missing
        nothing can be compared, so it counts as no `state` at all."""
        if "session" not in answer:
            return None
        held, session, recording = answer["session"], None, None
        if held is not None:
            if not isinstance(held, dict):
                return None
            session, recording = held.get("session"), held.get("recording")
            if (not isinstance(session, str) or isinstance(recording, bool)
                    or not isinstance(recording, int)):
                return None
        head = answer.get("head")
        level = answer.get("lamp_w_m2")
        try:
            level = None if isinstance(level, bool) or not isinstance(
                level, (int, float)) else float(level)
        except OverflowError:
            level = None
        pulses = answer.get("pulses")
        pulses = pulses if isinstance(pulses, dict) else {}
        said = answer.get("warnings")
        codes = answer.get("warning_codes")
        said = [str(text) for text in said] if isinstance(said, list) else []
        codes = [code if isinstance(code, str) else "" for code in codes] if isinstance(
            codes, list) else []
        # The two lists are parallel; one short of the other leaves a text with no code.
        codes = (codes + [""] * len(said))[:len(said)]
        reason, files = answer.get("reason"), answer.get("recording")
        highest = answer.get("highest_order")
        return cls(
            session, recording,
            head if isinstance(head, str) and head in (
                FIXED, FREE, "unknown", "no animal") else None,
            _bool(answer.get("without_eyes")), _bool(answer.get("eye_lamp_on")),
            level if level is not None and math.isfinite(level) else None,
            _bool(answer.get("behavior_lamps_lit")),
            _bool(answer.get("behavior_video_recording")),
            tuple(word if isinstance(word, str) else None
                  for word in (pulses.get(eye) for eye in EYES)),
            tuple(said), tuple(codes), reason if isinstance(reason, str) else "",
            isinstance(files, dict) and files.get("closing") is True,
            highest if isinstance(highest, int) and not isinstance(highest, bool)
            and 0 <= highest <= MOST else None,
            "highest_order" in answer and highest is None)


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


def darkened(state) -> bool:
    """**Whether `state` shows that "free" was taken**: the eye lamp off, and nothing held that could light it
    again. Whether the session is closed there is another matter."""
    return state.eye_lamp_on is False and not state.unordered and (
        state.session is None or state.closing or state.without_eyes is True
        or state.head in (FREE, "unknown", "no animal"))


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


def ends(session: str | None, recording: int | None, by) -> list[tuple]:
    """**What an End sends, in its order: the lamp first, the files after.** "Free" is taken at any time and
    refused by no rule of the tracker's; a `close` may be. The person ended the session and released nobody,
    so "free" goes in this program's name. With no number known yet, `close` waits until `state` gives it."""
    if recording is None:
        return [("head", None, None, None)]
    return [("head", session, recording, None), ("close", session, recording, by)]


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
    it; and numbers for `orders`, once it takes those again."""

    name = "wlx eye lamp writer"

    def __init__(self, permission: Permission, orders: Orders, by_hand: bool = False):
        self.permission, self.orders = permission, orders
        super().__init__(by_hand)
        permission._beside = self._wake.set
        if permission.owed or not orders.stored:
            self._wake.set()

    def due(self) -> float | None:
        self._wake.clear()
        try:
            written = self.permission.write_owed()
            stored = self.orders.stored or self.orders.next() is not None
            return None if written and stored else REPEAT_S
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
        #: What a person pressed, and what goes with it, newest first, until it is done: `(command,
        #: session, recording, who)`, `who` the person (`actor.Actor`). Each "free" goes before anything is
        #: asked.
        self._pressed: list[tuple] = []
        #: The command now out, let go when a person presses.
        self._cut: threading.Event | None = None
        self._last: tuple | None = None
        #: What was sent and what came of it, for the session's own thread to write down.
        self.told: deque = deque()
        super().__init__(by_hand)

    def gone(self) -> None:
        """Ended, and what is out let go: once this is back nothing more of it leaves, so that no late
        "free" of this one meets what a person says to the next program. Waits `REPEAT_S` at most."""
        super().gone()
        with self._lock:
            if self._cut is not None:
                self._cut.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(REPEAT_S)

    def stir(self, *pressed: tuple) -> None:
        """Look, now; and send `pressed` first. From any thread; it never waits, unless the keeper's own
        thread is gone and none can be had: then the caller's takes a step."""
        self._keep(*pressed)
        with self._lock:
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
            # Looked at every `REPEAT_S`: a wait would stand still, too, while the computer sleeps.
            return None if permission.left is None or math.isinf(permission.until) else min(
                REPEAT_S, permission.time_left())
        except Exception as broken:  # noqa: BLE001 -- what darkens never ends with a fault
            self._heard("broken", None, None, None, 0.0, None,
                        f"{type(broken).__name__}: {broken}"[:200], 0.0)
            return REPEAT_S

    def step(self) -> float | None:
        """**"Free" first, then a look, then `close`**: how long until the next, 0 once a `state`
        asked after all of it shows nothing uncovered, and nothing of ours can still light a lamp.
        **A `close` waits for no more than one answer to "free" and one `state`**, and neither its silence
        nor its refusal holds up the next "free"."""
        self._wake.clear()
        tracker = self.tracker
        pressed = list(self._pressed)  # One that comes later waits for the next step, "free" first again.
        heads = [one for one in pressed if one[0] == "head"]
        for one in heads:
            self._send(*one)
        lighting, sent = tracker.lighting, tracker.last_sent
        cut = self._going()
        seen = tracker.ask_state(cut)
        if seen.state is None and cut.is_set():
            return 0.0
        if seen.state is None:
            self.watching = False
            # **Never one for a session before the one opened since**: a tracker that goes by no name would end
            # that one. Once `state` answers, it goes only where that still names its session.
            for one in [one for one in pressed if one[0] == "close" and not tracker.opened_since(one[1])]:
                self._send(*one)
            self._heard("silent", None, None, None, "", None, "", seen.asked)
            return REPEAT_S
        state = seen.state
        dark = darkened(state)
        # Seen to be taken. A head that is unknown there is dark too, but has not heard the "free".
        heard = dark and (state.session is None or state.head == FREE)
        with self._lock:  # A "free" pressed since this step began has not been sent yet: it stays.
            self._pressed = [one for one in self._pressed if (
                one[1] == state.session and not (heard and one[0] == "head")
                or one[0] == "head" and one not in heads)]
        act = tracker.uncovered_by(state)
        if act is not None:
            self.watching = False
            held = state.session, state.recording
            told = self._last == ("head", *held) or any(one[1:3] == held for one in heads)
            if act == "head" and self._last == ("head", *held) and state.session is not None:
                act = "close"  # "Free" was not enough.
            if act == "close" and not dark and not told and self._send("head", *held, None):
                return 0.0  # Looked at before the `close`, so that its answer keeps nobody waiting.
            again = (act, *held) == self._last
            who = next((one[3] for one in self._pressed if one[:3] == (act, *held)), None)
            taken = self._send(act, *held, who)
            if taken is False and act == "close":
                self._keep(*(() if dark else (("head", *held, None),)), ("close", *held, who))
            # Taken with no word on the lamps (`None`): not sent again but for a `state` that shows one lit.
            return 0.0 if taken and not again else REPEAT_S
        closes = [one for one in self._pressed if one[0] == "close" and one in pressed]
        if closes:
            return 0.0 if all([self._send(*one) for one in closes]) else REPEAT_S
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
        self._heard("rest", state.session, None, None, "", None, "", seen.asked)
        return 0.0

    def _keep(self, *acts: tuple) -> None:
        """`acts`, in their order, sent at each step until they are done, before anything else is asked,
        whether `state` still answers or not. One that is kept already stays under its person's name."""
        with self._lock:
            for one in reversed(acts):
                same = [old for old in self._pressed if old[:3] == one[:3]]
                self._pressed = [same[0] if same and one[3] is None else one,
                                 *(old for old in self._pressed if old[:3] != one[:3])]

    def _heard(self, *row) -> None:
        """`row` kept for the session's own thread; **the last alone where the program did not start**,
        since nobody writes them down there (`Gate.no_start`)."""
        if self.tracker.leaving:
            self.told.clear()
        self.told.append(row)

    def _going(self) -> threading.Event:
        with self._lock:
            self._cut = threading.Event()
            if self._wake.is_set():
                self._cut.set()  # Pressed since this step began: nothing is waited for.
            return self._cut

    def _send(self, command: str, session: str | None, recording: int | None, who) -> bool | None:
        """Sent once; what came of it (`xgaze.Tracker.darken`). Nothing once this has ended (`gone`)."""
        if self._over:
            return False
        cut, at = self._going(), self.tracker.moment()
        done, answer, why = self.tracker.darken(command, session, recording, who, cut)
        self._heard(command, session, recording, who, at, answer, why, self.tracker.moment(),
                    self.tracker.over_sent)
        if done:
            self._last = command, session, recording
        elif command == "close":
            self._last = None  # "Free" may go again before the next one.
        if done is not False:
            with self._lock:
                self._pressed = [one for one in self._pressed
                                 if one[:3] != (command, session, recording)]
        return done


# ---- what leaves for the tracker ----------------------------------------------------------------

#: The record of it all, in the session's `xcon` folder, one JSON row a line.
ROWS = "eye_tracker.jsonl"
#: Why a permission ended where nobody said, for `UNASKED_S` after a restart, that the head is still fixed.
UNASKED = "not said again"


class _Press:
    """**A person's release, or End, as it was pressed**, for the session's own thread to write down."""

    __slots__ = ("ending", "visit", "by", "where", "at", "how")

    def __init__(self, ending: bool, visit: object, by: Actor | None, where: str, at: tuple,
                 how: str):
        self.ending, self.visit, self.by, self.where, self.at, self.how = (
            ending, visit, by, where, at, how)


class Gate:
    """**What `xgaze.Tracker` is built on: how anything leaves for the tracker**, and every word
    that begins or ends the permission. What only carries it (lanes, passes, the record's stamps, the
    session's own phases) is `Tracker`'s: `wire`, `clock`, `permission`, `orders`, `keeper`, `visit`,
    `ended`, `presses`, `leaving`, `moment`, `_stamp` and the rest are made there."""

    @property
    def changes(self) -> int:
        """**How often what a person is asked about the head has changed.** A "fixed" names the count
        its page showed, so one pressed on a page from before a release, a power cut or another change
        is refused (`_clicked`)."""
        return self.permission.ends + self._turned

    def _clicked(self, confirmed: PageShown | None) -> Click | None:
        """**A person's "fixed", if their page showed things as they are now** (`changes`); `None` for one
        from before a release or another change, or where something pressed waits: they look again."""
        ends = self.permission.ends
        same = isinstance(confirmed, PageShown) and confirmed == ends + self._turned
        return Click(ends) if same and not self.presses else None

    def no_start(self, stop: Callable[[], bool] = lambda: False) -> bool | None:
        """**The program that made this could not start, so nobody can be asked how the head is**: no
        permission, and "free", waited for `NO_START_S` at most; whether the lamp was then seen to be off.
        The session stays open there, for the next start to take up. **Only where this computer's own last
        word is that the head is fixed, cannot be read, or darkens and was never confirmed**, for otherwise
        what is lit there may be another computer's: `None`, and nothing is sent. `stop`: whether to wait no
        longer. **`goes_on` goes on with it.**"""
        if self.permission.left is None and not self.permission.unproved:
            return None
        self.leaving = True
        self._no_more(NOT_STARTED)
        self.keeper.stir(("head", None, None, None))
        until = time.monotonic() + NO_START_S
        while self.keeper.busy and time.monotonic() < until and not stop():
            time.sleep(0.01)
        return self._confirmed()

    def _confirmed(self) -> bool:
        """Whether "free" was seen to be done (`_proves`). **Not by a lamp that is off alone**: while the
        tracker still has the head fixed, a box that comes back lights it again."""
        return not self.permission.unproved

    def kept(self, stop: Callable[[], bool]) -> bool:
        """**Whether the disk has the last word, confirmed or not**: waited for `KEPT_S` at most, since a
        program that ends before leaves the word of before, and the next start and every other reader go by
        that."""
        until = time.monotonic() + KEPT_S
        while self.permission.owed and self.beside.alive and time.monotonic() < until and not stop():
            time.sleep(0.01)
        return not self.permission.owed

    def goes_on(self, stop: Callable[[], bool]) -> bool:
        """**"Free" after a `no_start` that was not confirmed, until it is**, or until `stop` says so;
        whether it was. The keeper sends it, every `REPEAT_S` while nothing answers, on the one connection
        there is; every `DARK_AGAIN_S` new numbers are stored for it, and its thread is seen to run."""
        again = time.monotonic() + DARK_AGAIN_S
        while not self._confirmed() and not stop():
            time.sleep(0.05)
            if time.monotonic() >= again:
                again = time.monotonic() + DARK_AGAIN_S
                self.orders.next()
                self.keeper.revive()
        return self._confirmed()

    @property
    def may_open(self) -> bool:
        """**Whether anything may be opened there now**: `state` answers and holds nothing, nothing that
        darkens is owed, and nothing pressed waits."""
        return (self.state is not None and self.state.session is None and not self.presses
                and (not self.keeper.busy or self.keeper.watching) and self._acts.out is None
                and self.keeper.alive and self.beside.alive and self.permission.alone)

    def uncovered_by(self, state: State) -> str | None:
        """`uncovered` for the session `state` names. **Ours** is the open one, unless it is
        being closed, was refused there, or a person goes on without it; or one that waits here."""
        session, visit = state.session, self.visit
        state = self._ordered(state)  # Told once by us: more would not help it.
        if session is None:
            return uncovered(state, False, False)
        if self.leaving:
            ours = True  # This program did not start: "free" is enough, and the next one sees to the rest.
        elif visit is not None and visit.session == session:
            ours = visit.phase in ("opening", "looking", "open") and not visit.ending
        else:
            ours = session not in self.ended and self.waits_here(session) is not None
        return uncovered(state, ours, self.permission.covers(session))

    def opened_since(self, session: str | None) -> bool:
        """Whether another session than `session` was sent to be opened there, and may be open."""
        visit = self.visit
        return visit is not None and visit.session != session and visit.phase in ("opening", "looking", "open")

    def expire(self) -> None:
        """**Nobody has said for `Permission.unasked_s` after a restart of ours that the head is still
        fixed**: "free" goes. Asked by the keeper's thread, whatever is open here."""
        if self.permission.overdue():
            self._unasked = True
            self._press(_Press(False, self.visit, None, "", self.moment(), UNASKED), "head")

    def _ask(self, command: str, fields: dict, reply_s: float | None, cut: threading.Event) -> dict:
        """**What every request goes through**, on a thread that is not the trial loop's, to the door
        (`Wire.ask`). What lights gets its number first and is let through after, so whatever ends the
        permission has the higher number or stops this; **what darkens waits for no disk**
        (`Orders.dark`). **What could
        light a lamp and has no answer has its connection closed for good** (`wire.renew`: linger 0, and a
        new one from here), so that nothing of it can still leave this computer."""
        lit = lights(command, fields)
        if command in ORDERED:
            order = self.orders.next() if lit else self.orders.dark()
            if order is not None:
                fields = {**fields, "order": order}
            elif lit:
                return {"refused": "no_number"}
        try:
            return self.wire.ask(command, fields, reply_s, cut)
        except Exception:
            if lit:
                self.wire.renew()
            raise

    def ask_state(self, cut: threading.Event) -> Seen:
        """`state`, asked by the keeper's thread and waited for there."""
        after, asked = self.last_sent, self.clock()
        read = None
        try:
            answer = self._ask("state", {}, self.state_s, cut)
            if isinstance(answer, dict) and refused_word(answer) is None:
                read = State.read(answer)
        except Exception as none:  # noqa: BLE001 -- none came, and the page says why
            if not cut.is_set():
                self.silent_why = getattr(none, "why", None) or f"{type(none).__name__}: {none}"[:200]
        seen = Seen(read, asked, after)
        if not cut.is_set():
            self._see(seen)
        return seen

    def _see(self, seen: Seen) -> None:
        if seen.asked >= self.seen.asked:
            self.seen = seen
            if seen.state is not None:
                self.orders.heard(seen.state.highest)
                if not seen.state.unordered:
                    self._numbered = False
                if self._proves(seen):
                    self.permission.proved(seen.asked)

    def _proves(self, seen: Seen) -> bool:
        """**Whether a `state` confirms the last word that darkens**: asked after it, and after all we sent
        but a `close`, which can light nothing, it shows the eye lamp off and nothing held that could light it
        again. A session that the tracker will not close keeps nothing from being confirmed."""
        return (seen.state.eye_lamp_on is False and seen.after is self.last_sent
                and seen.asked >= self.lighting.settled()
                and (darkened(self._ordered(seen.state)) or self.uncovered_by(seen.state) is None))

    def _ordered(self, state: State) -> State:
        """`state`, no longer without a number once something of ours that darkens gave it one."""
        return replace(state, unordered=False) if state.unordered and self._numbered else state

    def darken(self, command: str, session: str | None, recording: int | None, who: Actor | None,
               cut: threading.Event) -> tuple[bool | None, dict | None, str]:
        """**"free", or `close`, sent once**, by the keeper's thread: what came of it (`taken`), the answer,
        and why there is none. **One that no person pressed names this program, never a person.**"""
        fields = {} if session is None else {"session": session, "recording": recording}
        if command == "head":
            fields.update(head=FREE, who="wl-xcon" if who is None else who.name)
        else:
            visit = self.visit
            fields["over"] = self.over_sent = session not in self.not_over and (session in self.ended or (
                visit.ending if visit is not None and visit.session == session else
                _soon(lambda: self.ended_here(session) is not None)))
        # What was seen to be dark stays so: a "free" more lights nothing.
        seen = self.seen
        voids = command == "head" and not (
            seen.after is self.last_sent and seen.state is not None and darkened(seen.state))
        if voids:
            self.last_sent = object()
        answer, why = None, "its answer could not be read"
        try:
            answer = self._ask(command, fields, self.state_s, cut)
        except NoAnswer as none:
            why = none.why
        except Exception as broken:  # noqa: BLE001 -- it may not have acted: sent again
            why = f"{type(broken).__name__}: {broken}"[:200]
        answer = answer if isinstance(answer, dict) else None
        done = taken(command, answer)
        # A `state` asked while it was out may be from before it was taken. **A `close` can light nothing, so
        # what was seen of the lamps before it holds**, however often it is repeated.
        if voids:
            self.last_sent = object()
        elif command == "close" and done:
            self.closed_at = self.clock()
        self._heard.set()
        self._numbered = self._numbered or done is not False
        return done, answer, why

    def _act(self, command: str, fields: dict, reply_s: float | None = None) -> None:
        """**Every other act**, never in a trial. One that lights the lamp at the eye has had its pass from
        `_given`; one that could light the behavior lamps alone gets it here. A `state` out meanwhile is
        from before it, so it is let go **and asked again as soon as the act is answered**: an `apply`
        goes at every boundary, and would otherwise let go each `state` that fell due in the trial
        before, so that a run of long trials never heard one."""
        if self._in_trial or self._let_go:
            raise RuntimeError(f"{command} in a trial: nothing is sent to the eye tracker in one")
        held = self.seen.state
        self.permission.unlit(command, fields, held is not None and held.without_eyes is True and (
            held.session, held.recording) == (fields.get("session"), fields.get("recording")))
        if self._looks.out is not None:
            self._looks.drop()
            self._looked_at = -math.inf
        with_it = {}
        if command == "restart":
            self.last_sent = object()
        if command in ("open", "head"):
            self.last_sent, self.lighting = object(), Lighting(sent=self.clock())
            with_it = {"heard": self._settles(self.lighting)}
        self._acts.send(command, fields, self.reply_s if reply_s is None else reply_s, **with_it)

    def _settles(self, lighting: Lighting) -> Callable[[object], None]:
        """An act that may light, answered: it can light nothing later, unless the answer says that it
        may still be taken."""

        def heard(ask) -> None:
            refused = None if ask.answer is None else refused_word(ask.answer)
            if ask.answer is not None and refused not in ("not_known", UNNAMED):
                lighting.answered = self.clock()

        return heard

    def _given(self, click: Click | None, by: Actor, where: str,
               request: tuple[str, dict] | None = None) -> bool:
        """**The permission, by `by`'s own word just given**, and with it the pass for the one `request`
        that lights the lamp; `False` where the word is none (`_clicked`), could not be written, or was ended
        meanwhile."""
        visit = self.visit
        at = self.moment()
        permit = Permit(visit.session, visit.opening, by.name, at[0])
        return self.permission.give(
            visit.rows, permit, {**self._stamp(by, at), "why": None, "where": where}, click, request)

    def _no_more(self, why: str, by: Actor | None = None, where: str = "",
                 at: tuple | None = None, click: Click | None = None) -> None:
        """**The permission ended, here and now**, whatever is open or known; its row goes to the session
        it was for. `click`: the one this makes room for, which it does not outdate."""
        visit, was = self.visit, self.permission.held or self.permission.left
        directory = visit.directory if visit is not None else (
            None if was is None else self.waits_here(was.session))
        self.permission.end(None if directory is None else directory / ROWS,
                            {**self._stamp(by, at), "why": why, "where": where})
        if click is not None:
            click.ends += 1

    def release(self, by: Actor, where: str = "", how: str = "released") -> None:
        """**"The head is released", from any thread, at any time and in any phase, a trial's middle
        too, and never refused** (7.3 point 3): the permission ends, then "free" goes from the keeper's
        thread. The trial loop is not asked; one that reads the eyes ends on its next frame."""
        self._press(_Press(False, self.visit, by, where, self.moment(), how), "head")

    def ending(self, session: str | None, by: Actor, where: str = "") -> bool:
        """**The session's End, from any thread and at any time**: the permission ends, "free" goes at once
        and `close` after it; our own session ends as it always does, at the trial's end. **With none open here it
        counts too**: one may be opening. `False` where the End names another session than the one open
        here."""
        visit = self.visit
        if visit is not None:
            if session not in (None, visit.session):
                return False
            visit.ending = True
        self._press(_Press(True, visit, by, where, self.moment(), "ended"), "close")
        return True

    def _press(self, press: _Press, command: str) -> None:
        visit, seen = press.visit, self.seen.state
        # In this order, so that whoever sees the permission ended for it sees the press too (`_judge`).
        self.presses.append(press)
        self._no_more(press.how, press.by, press.where, press.at)
        if visit is not None and visit.recording is not None:
            held = visit.session, visit.recording
        elif seen is not None and seen.session is not None and command == "head":
            held = seen.session, seen.recording
        else:  # "Free" is taken with no session named; for a `close`, the keeper asks `state` first.
            held = None, None
        if self._dark_from is None:
            self._dark_from = self.clock()
        self.keeper.stir(*(ends(*held, press.by) if command == "close" else [(command, *held, press.by)]))
        self._heard.set()

    def _word(self, lit: str) -> str:
        visit = self.visit
        return lamp_word(
            None if self.seen.state is None else getattr(self.seen.state, lit), self.seen,
            self.last_sent, self.lighting,
            visit.session if visit is not None and visit.phase in (
                "opening", "looking", "open") else None)

    def eye_word(self) -> str:
        """The eye lamp, as a person reads it (`lamp_word`)."""
        return self._word("eye_lamp_on")


def _soon(ask: Callable[[], bool]) -> bool:
    """What `ask` says, or `False` where a disk that hangs keeps it from saying so in time."""
    said: list[bool] = []
    asked = threading.Thread(target=lambda: said.append(ask()), daemon=True)
    try:
        asked.start()
    except RuntimeError:
        return False
    asked.join(LOCK_S)
    return bool(said) and said[0]
