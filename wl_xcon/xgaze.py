"""**The eye tracker's session, from our side** (XC-958; the contract with wl-xgaze, its part 7,
agreed 2026-12-25): opening and closing it, saying whether the animal's head is fixed, going on
without eyes, and holding a trial back while an eye cannot be trusted. **Welfare-relevant: a head
said "fixed" is what alone may light an infrared lamp at the animal's eye.** The PI approved its rules as
built on 2026-12-26 (`docs/design/welfare-list-proposal-eye-lamp.md`).

**When the eye lamp may be lit, what darkens it, what a person reads of it and all that leaves for the
tracker is `eyelamp`'s** (`eyelamp.Gate`, on which `Tracker` is built), one rule for all of it; this
module never decides it by itself. The rest, each with a test
in `tests/test_xgaze.py` (the rule's own is `tests/test_eyelamp.py`):

1. **What lights a lamp is sent once, at once, never queued and never repeated** (7.3 point 7):
   `open` and `head` "fixed". An answer that does not come is looked for in `state`; the act itself is
   not sent again but by a person who chooses again.
2. **`state` is compared with the head last sent** (7.2a): the opposite, a missing or an unreadable
   one closes the session there and a person chooses again; "unknown" asks a person. **A session taken
   up again after a restart of ours asks whether the head is still fixed** (`Visit.still`).
3. **No trial that reads the eyes starts** without the permission, nor until each eye it uses is
   "known" or "unmatched" in a `state` that answered; no time-out of ours starts one (7.4).
4. **Nothing but what darkens is sent in a trial, and none waits for anything here.** What darkens has
   a thread of its own (`eyelamp.Keeper`), alive before any trial; a person's release, or End, starts it from the thread it
   arrives on (`release`, `ending`; `xgazelink.Listener`). Every other ask is made by the session's
   own thread between trials (`Tracker.turn`), carried by a thread that ends with its answer (`Lane`),
   and a trial is let go only with every such thread ended (`before_trial`, `trial_begins`).

**The wire is not built, and stays closed for sessions**: wl-xgaze's program, as built at its `f3cba6b` (what it
says of its commands is the same at `2419076`), has none of part 7's commands yet, so only the stand-in
(`xgazesim.Simulated`, which follows the text of part 7) answers, and an address is refused (`named`; XC-971). On a rig that names no tracker every command
is refused, saying so (`NOT_NAMED`). Its live samples are read by `xgazelive`, which no session is given yet
either.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import eyelamp
from .actor import Actor, to_map_or_none
from .eyelamp import (  # noqa: F401 -- some are this module's to those who use it
    EYES, FIXED, FREE, ROWS, UNASKED, Beside, Click, Gate, Keeper, Lighting, NoAnswer, Orders, Permission,
    Seen, State, _Press, refused_word, taken)
from .welfare import steady_seconds

#: **Where the number on each request is kept** (`eyelamp.Orders`): one file for every process and
#: root on this computer. `WLX_EYE_ORDER` names another, for tests.
#: **Beside it, for each eye tracker by its address**: the last word on the head (`eyelamp.Permission`).
ORDER_FILE = Path(os.environ.get("WLX_EYE_ORDER") or Path.home() / ".wlx" / "eye_tracker_order")


def _locks() -> Path:
    """The first of these that every account of this computer may write to, by its mode, so that every
    account finds the same one."""
    for folder in ("/run/lock", "/Users/Shared"):
        try:
            if os.stat(folder).st_mode & 0o002:
                return Path(folder)
        except OSError:
            pass
    return Path("/var/tmp")


#: **Where the lock of the one program for each eye tracker is** (`eyelamp.only_one`): one place for every
#: account of this computer. `WLX_EYE_LOCKS` names another, for tests.
LOCKS = Path(os.environ.get("WLX_EYE_LOCKS") or _locks())
#: The tracker's own folder in the session's, **named here alone**: `xgaze` from version 2 of wl-xgaze's
#: files, which refuse the `xeyes` of version 1. Nothing of ours reads what is in it, under either name;
#: `handoff.SYSTEMS` gets it once the pipeline does (XC-742).
FOLDER = "xgaze"
#: The two `pulses` a trial may start on, and the one that is a failed start (7.4 points 3 and 4).
SURE = ("known", "unmatched")
OFF = "off"

# **Every number here is an engineering default, unmeasured, but the first two**, which are the
# contract's (its parts 4 and 5: "once a second", "within 2 s"; 7.4 point 3: "every 100 ms").
#: How often `state` is asked, and how often while an eye is being started.
LOOK_EVERY_S, LOOK_FAST_S = 1.0, 0.1
#: How long `state`, and `apply`, are waited for (`wlx taskd --eye-tracker-state-timeout`).
STATE_S = 2.0
#: How long every other act is waited for (`--eye-tracker-reply-timeout`).
REPLY_S = 10.0
#: How long a release may go unproved before staff are told to pull the box's plug: "free" is answered
#: only once the box has said that the lamps are dark. wl-xgaze's proposal of 2026-12-25, unmeasured.
DARK_SAID_S = 0.5
#: How often a tracker that does not answer is asked, before a trial that uses no eye.
SILENT_LOOK_S = 30.0

#: **What each refusal says** where the tracker's own sentence does not come with it (7.2).
REFUSALS = {
    "session_open": "A session is open already. Close it first, or join it.",
    "released": "The head was released before this could be sent, so nothing was sent. Look at the head, "
                "and choose again.",
    "no_number": "This console could not store the number that each request to the eye tracker carries, "
                 "so nothing that lights a lamp was sent. Make room on the disk, look at the head, and "
                 "choose again.",
    "closing": "The session before is still being closed. Wait a few seconds and try again.",
    "change_waits": "A change of settings has not been taken up yet. Wait a second and try again.",
    "drive_silent": "The drive for the video does not answer. Check that it is connected, then try "
                    "again.",
    "drive_full": "The drive for the video is full. Copy the waiting recordings to the lab's "
                  "storage, then try again.",
    "no_storage": "The tracker was not told where video goes. Start it with a storage folder.",
    "folder_missing": "The session's own folder is not there. Check the lab's drive, or open the "
                      "session anew here.",
    "other_session": "Another session's recordings lie in that folder. Do not use it: open a new "
                     "session.",
    "already_done": "This session is finished and marked complete, so nothing can be added to it. "
                    "Open a new session.",
    "folder_busy": "The session's recordings are being copied to the lab's storage. Wait until that "
                   "is done, then try again.",
    "cannot_write": "The files could not be made. Check the drives, then try again.",
    "cameras_ended": "Both eye cameras have stopped. Start the tracker again, then try again.",
    "count_too_high": "The tracker has run for too long to begin a session. Start it again, then try "
                      "again.",
    "count_check": "The pictures of one eye do not match the box's pulses, after two tries. Start "
                   "that eye again, or go on without the proof, which marks its samples.",
    "no_animal": "The booth was confirmed empty, and an animal may come now. That confirmation has "
                 "ended. Look at the head, choose, and try again.",
    "too_old": "The request waited too long to be safe, or one that you sent later was here first. "
               "Look at the head again, and choose again.",
    "no_lamp_level": "There is no measured voltage for this lamp level. Choose another level in "
                     "setup, or call whoever keeps the light meter.",
    "not_watched": "The tracker was started without the program that watches it, so no lamp may be "
                   "lit. Start it with xgaze-run.",
    "box_silent": "The eye box does not answer. The lamps may still be on: take the animal out as "
                  "usual, or do not bring it in, and check the box's fiber and power.",
    "box_restarting": "Not confirmed: the eye box was restarting. All lamps are dark, the behavior lamps "
                      "too. Confirm again.",
    "box_refused": "The eye box refused to open the session. Try once more, then call for help.",
    "box_memory": "The eye box cannot store the confirmation, so it does not light the lamps. Go on "
                  "without eye tracking, or end the session and restart the box.",
    "tracker_starting": "The eye tracker is being started. Wait a few seconds and try again.",
    "tracker_stopped": 'The eye tracker is stopped. Press "start the tracker again".',
    "busy": "The eye tracker has too much to answer. Try again.",
    "bad_request": "This console sent something the tracker cannot read. This is a fault of the "
                   "programs: call for help.",
    eyelamp.UNNAMED: "The eye tracker refused, and did not say why.",
    "not_known": "The eye tracker did not answer in time, or stopped before it did. The session may "
                 "be open all the same: the console looks.",
}
#: The refusals after which the session may be open all the same, so `state` is asked first.
UNSETTLED = ("not_known", "session_open", eyelamp.UNNAMED)
MAYBE_ON = "The lamps may still be on."
#: What stands on the page until the tracker has confirmed what darkens (`eyelamp.Permission.unproved`).
UNCONFIRMED = "The eye lamp may still be on: the eye tracker has not confirmed the release."
#: What a start that does not name the eye tracker says of what it finds (`left_lit`).
LEFT_LIT = "The eye lamp may still be on: this computer lit it and never confirmed that it is off."
LEFT_DO = "Pull the eye box's plug, or start with the eye tracker."
PULL_PLUG = f"{MAYBE_ON} Keep trying, or pull the box's plug."
CHANGED_SINCE = ("Something changed after the form was sent (the head, the eye box or its session), so "
                 "the form's word on the head was not sent. Look at the head, and say how it is.")
LOOK_AGAIN = ("something changed since that was shown (the head, the eye box or its session), so "
              "nothing was sent; look at the head, and press again")
STILL_ANSWERING = "the eye tracker is still answering; choose again in a moment"
#: What stands on the page after a `box_restarting`, but while both lamps are known to be off: the behavior
#: lamps come back by themselves.
NOT_CONFIRMED = "Not confirmed: the eye box was restarting. Look at the head, and confirm again."
#: The box's warnings after which it does not know the head any more (7.3 point 4).
HEAD_LOST = ("box_power_lost", "box_restarts")
#: Why a permission ended, where a person's own word ended it; and where nobody said, for
#: `eyelamp.UNASKED_S` after a restart of ours, that the head is still fixed.
RELEASES = ("released", "said to be free", "ended")
STILL_ASKED = "wlx taskd was started again, so what was said of the head before no longer counts."
#: What a "free" that was taken says where the tracker cannot say what the lamps do: the eye box never took
#: that session (7.3 point 3). Said once for each answer, and the lamps stay "not known" on the page.
UNPROVED = (f"The eye tracker took the head as released, but the eye box never took this session, so what "
            f"its lamps do is not known. {MAYBE_ON} Check the box's fiber and power.")
#: Why a "free" does not count as taken: its answer has no word on the lamps at all.
NO_WORD = "its answer does not say what the lamps do"
#: What stands on the page while the rule on the eye lamp is not whole on our side.
NOT_KEPT = ("The last word on the head could not be written to the disk. It holds now, but a restart of "
            "wlx taskd would not know of it. It is tried again: make room on the disk.")
#: The same, of the number that each request carries (`eyelamp.Orders`).
NOT_STORED = ("This computer cannot store what it must before a lamp is lit (the folder .wlx of the account "
              "that runs wlx taskd), so it lights none. It is tried again: make room on the disk, or make "
              "that folder writable.")
#: While it is not known whether another program uses the same eye tracker.
NOT_ALONE = ("This computer cannot tell whether another wlx taskd uses this eye tracker (its lock could not "
             "be made), so this one lights no lamp. See to the disk, then stop wlx taskd and start it "
             "again.")
#: What a program before this one left is not taken (`eyelamp.Permission.lost`), in words.
WORD_LOST = {
    eyelamp.UNREAD: "What was said of the head before wlx taskd was started again could not be read, so the "
                    "eye tracker is told that the head is free.",
    eyelamp.UNKEPT: "What was said of the head before wlx taskd was started again cannot be kept on this "
                    "computer's disk, so it does not count, and the eye tracker is told that the head is free.",
}
NO_KEEPER = ("The part of wlx taskd that turns the eye lamp off is not running, so no trial starts. Take "
             "the animal out of the booth, then stop wlx taskd and start it again.")
IN_TRIAL = "a trial is about to run, and nothing is sent to the eye tracker in one; press again"


class Unwired(Exception):
    """An eye tracker that cannot be reached from here, by name."""


#: What a command to the eye tracker is refused with on a rig that names none.
NOT_NAMED = ("this rig names no eye tracker (wlx taskd --eye-tracker), so this console neither "
             "lights nor watches any lamp at the eye; nothing was sent")


def named(name: str):
    """**The wire `--eye-tracker` names**: `simulated`, the stand-in. An address is refused until
    wl-xgaze's commands are built and their transport is agreed (XC-971)."""
    if name == "simulated":
        from .xgazesim import Simulated

        return Simulated()
    raise Unwired(f"--eye-tracker {name[:80]!r} cannot be reached yet: wl-xgaze's commands are not "
                  f"built (its plan's Tasks 15 to 19), so only 'simulated' answers (XC-971)")


def refusal(answer: dict) -> tuple[str, str] | None:
    """The word and the sentence of a refused answer, or `None`. The tracker's own sentence is shown
    as it is, but for `box_memory`, whose words were agreed for this console; a word not known here
    is a refusal like any other."""
    word = refused_word(answer)
    if word is None:
        return None
    why = answer.get("why")
    if word == "box_memory" or not isinstance(why, str) or not why.strip():
        why = REFUSALS.get(word, f"The eye tracker refused ({word}), and did not say why.")
    return word, why


def unasked_said(seconds: float) -> str:
    """What is said once nobody has said for that long that the head is still fixed."""
    return (f"Nobody said within {seconds / 60:g} minutes after wlx taskd was started again that the head "
            f"is still fixed, so the eye tracker was told that it is free.")


# ---- one ask at a time, on a thread of its own -------------------------------------------------


class _Ask:
    __slots__ = ("command", "fields", "dropped", "ended", "answer", "why", "thread", "heard")

    def __init__(self, command: str, fields: dict):
        self.command, self.fields = command, fields
        self.dropped, self.ended = threading.Event(), False
        self.answer: dict | None = None
        self.why = ""
        #: Told once it has ended.
        self.heard: Callable[[_Ask], None] = lambda ask: None


class Lane:
    """**One ask at a time**, carried by a thread that ends with its answer. **It holds no queue**:
    an ask while one is out raises. The session's thread hands one over (`send`) and picks its answer
    up (`take`); it never waits for one here. `drop` lets go of the ask that is out: its answer is
    never read, and the wire is told to end it, so its thread ends too (`at_rest`)."""

    def __init__(self, ask, heard: threading.Event):
        self._ask, self._heard = ask, heard
        self._out: _Ask | None = None
        self._dropped: list[_Ask] = []

    @property
    def out(self) -> str | None:
        """The command now out, or `None`."""
        return None if self._out is None else self._out.command

    @property
    def at_rest(self) -> bool:
        """No thread of this lane is alive, a dropped ask's among them."""
        self._dropped = [ask for ask in self._dropped if ask.thread.is_alive()]
        return self._out is None and not self._dropped

    def send(self, command: str, fields: dict, reply_s: float | None, **with_it) -> None:
        if self._out is not None:
            raise RuntimeError(f"{command} while {self._out.command} is out: nothing is queued")
        ask = _Ask(command, dict(fields))
        for name, call in with_it.items():
            setattr(ask, name, call)

        def carry() -> None:
            try:
                answer = self._ask(command, ask.fields, reply_s, ask.dropped)
                if isinstance(answer, dict):
                    ask.answer = answer
                else:
                    ask.why = "its answer could not be read"
            except NoAnswer as none:
                ask.why = none.why
            except Exception as broken:  # noqa: BLE001 -- it may have acted: no answer, said
                ask.why = f"{type(broken).__name__}: {broken}"[:200]
            ask.heard(ask)
            ask.ended = True
            self._heard.set()

        ask.thread = threading.Thread(target=carry, name=f"wlx eye tracker {command}", daemon=True)
        self._out = ask
        try:
            ask.thread.start()
        except RuntimeError as none:
            ask.why, ask.ended = f"no thread could carry it ({none})", True

    def take(self) -> _Ask | None:
        """The ask that was out, once its answer or its silence is there."""
        ask = self._out
        if ask is None or not ask.ended:
            return None
        if ask.thread.ident is not None:
            ask.thread.join()
        self._out = None
        return ask

    def drop(self) -> None:
        if self._out is not None:
            self._out.dropped.set()
            if self._out.thread.ident is not None:
                self._dropped.append(self._out)
            self._out = None


# ---- a session of ours, there ------------------------------------------------------------------


@dataclass
class Visit:
    """**One session of ours, as the tracker is told of it.** `phase`:

    - `opening`: an `open` is out; - `looking`: `state` is asked whether it is open there;
    - `choose`: not open there, and a person must choose; - `open`: open there, joined;
    - `closing`: another head is held there than was said, so it is being closed first;
    - `without`: a person went on without eyes and nothing of ours is open there."""

    session: str
    directory: Path
    animal: str
    phase: str = "looking"
    recording: int | None = None
    #: The head last said for the opening, for `without_eyes` alone (7.2b), and by whom.
    said: str | None = None
    #: The eye cameras' count check has passed for it, so an `open` with eyes may go (7.4 point 6).
    checked: bool = False
    #: Taken up again after a restart of ours: it was open there before.
    resumed: bool = False
    #: **The head last sent**, which `state`'s is compared with, and the one before it, which a
    #: refused `head` leaves in force.
    sent: str | None = None
    before: str | None = None
    #: How many times it was opened with the head fixed (`eyelamp.Permit.opening`).
    opening: int = 0
    #: Whether a "fixed" may be said while it is open: it was opened fixed and not released since.
    was_fixed: bool = False
    #: Whether `open` was sent with `without_eyes`.
    without: bool = False
    #: The head was released, and "free" is not answered yet: a head still held as fixed is then no
    #: disagreement.
    free_due: bool = False
    #: Its End was pressed.
    ending: bool = False
    #: Whether its last `open` had no answer.
    unanswered: bool = False
    #: **Who chose to go on without eyes, and when**, while what is held there is closed first: one
    #: `open` more goes once it is, `without_eyes`, or none if that takes `eyelamp.TOO_OLD_S`.
    reopen: "tuple[Actor, float] | None" = None
    #: The refusal, or the reason, a person is shown.
    word: str = ""
    why: str = ""
    #: Whether an `open` was refused, or was not taken, so going on without eyes is offered (7.2b).
    settled: bool = False
    #: Taken up again after a restart of ours with a lamp that may be lit: a person is asked whether the
    #: head is still fixed, and nobody has said (`eyelamp`, rule 3).
    still: bool = False
    #: `state` says "unknown": a person is asked how the head is (7.2a).
    unknown: bool = False
    #: The box could not store a confirmation in this session, so no other act is sent (`box_memory`).
    memory: bool = False
    #: A person went on without eyes in the open session.
    gone_on: bool = False
    #: `apply` for the trial about to come: "" not sent, "out", "answered", "none".
    applied: str = ""
    starting: tuple[str, ...] = ()
    #: `state` must be asked again, after what was just answered, before a trial starts.
    look_again: bool = False

    @property
    def rows(self) -> Path:
        return self.directory / ROWS


@dataclass
class _Ended:
    """**A session of ours that has ended**, until the tracker holds it no more. Its `close` goes with
    `over`, **which is ours to say**: nothing more of this session will be recorded. It is no word that
    any file is written: `close` is answered at once, `state`'s `recording` says `closing` until the
    files are finished, then `last_recording` has `whole`; `DONE` and `VIDEO_DONE` come later still, from
    the copying. `tried`: its first `close` was answered, or was not, so its files are being handed over
    and no row is added to them any more; what comes later is on the feed."""

    directory: Path
    tried: bool = False


GO, WAIT, PAUSE = "go", "wait", "pause"

#: **The fixed words of an `eyes` row's `why`**, and the sentence beside each.
EYES_WHY = {
    "looked_for": "",
    "without_eyes": "a person went on without eye tracking",
    "box_memory": "the eye box cannot store the confirmation",
    "head_free": "the head is free",
}

#: **What each kind of row holds** beside `at`, `run`, `trial`, `during`, `by` and `what`: always all of
#: it, null where there is nothing to say. `docs/pending-wl-preproc-amendments.md` says what each means,
#: and is held to this. **No person's name is in any of them**: a name is in `by`.
FIELDS = {
    "head": ("head", "how", "where"),
    "eye_lamp": ("may_be_lit", "session", "opening", "why", "where"),
    "asked": ("command", "head", "confirmed", "without_eyes", "eye", "over"),
    "answered": ("command", "answer", "refused", "why", "recording", "session_is", "starting"),
    "eyes": ("looked_for", "why", "said", "chosen", "where"),
    "lamps": ("eye_lamp_on", "behavior_lamps_lit", "behavior_video_recording", "lamp_w_m2", "head",
              "answered", "not_before"),
    "pulses": ("left", "right", "not_before"),
    "warnings": ("warnings", "warning_codes"),
    "check": ("result", "why", "waited_s"),
    "paused": ("why",),
    "joining": ("head", "without_eyes"),
    "mismatch": ("said", "held", "without_eyes", "held_without_eyes"),
}


def _only_one(named: str, locks: Path | None = None):
    """`eyelamp.only_one` for the eye tracker whose address's hash is `named`."""
    return eyelamp.only_one((locks or LOCKS) / f"wlx-eye-tracker.{named}.lock",
                            f"process {os.getpid()}, started {time.strftime('%Y-%m-%d %H:%M')}")


def _hash(wire) -> str:
    """What the files of this eye tracker are called by: its address's hash."""
    return hashlib.sha256(str(wire.address).encode()).hexdigest()[:12]


def time_left(wire, unasked_s: float) -> float:
    """**How long the eye lamp may still stay lit as this start of `wlx taskd` finds it**, before anything
    else of it is made: the count begins here if no start had begun it, so a start that hangs counts too
    (`service.run`). None where a release was never confirmed; all of `unasked_s` where our last word left
    nothing lit. Sends nothing. Raises `eyelamp.TrackerTaken`."""
    named = _hash(wire)
    try:
        alone = _only_one(named)
    except OSError:
        alone = None
    try:
        permission = Permission(ORDER_FILE.with_name(f"{ORDER_FILE.name}.{named}.word"), time.time,
                                steady_seconds, unasked_s=unasked_s, alone=alone is not None,
                                boot=eyelamp.this_boot())
        if permission.left is None:
            return 0.0 if permission.unproved else unasked_s
        return permission.time_left()
    finally:
        if alone is not None:
            alone.close()


def left_lit(but: Path | None = None) -> tuple[Path, ...]:
    """**The last words of this computer that leave an eye lamp which may still be on** (`LEFT_LIT`,
    `eyelamp.may_be_lit`), but for `but`, our own eye tracker's, and for any whose lamp another program
    that runs now holds lit by a person's word (`eyelamp.by_a_persons_word`): one that is only starting, or
    that failed and still tries to darken it, does not count. **Two gaps** (XC-976): the last word of another account of this computer, in its own
    home, is not seen; and a program that uses the tracker now and is killed later leaves no warning here
    until our next start."""
    found = []
    for path in sorted(ORDER_FILE.parent.glob(f"{ORDER_FILE.name}.*.word")):
        if path != but and eyelamp.may_be_lit(path):
            try:
                _only_one(path.name.split(".")[-2]).close()
            except eyelamp.TrackerTaken:
                if eyelamp.by_a_persons_word(path):
                    continue
            except OSError:
                pass  # No telling whether anybody uses it, so it is said.
            found.append(path)
    return tuple(found)


def said_off(path: Path, by: str, at: float) -> bool:
    """`eyelamp.said_off`, never beside a program that uses that eye tracker now: its own word holds."""
    try:
        alone = _only_one(path.name.split(".")[-2])
    except eyelamp.TrackerTaken:
        return True
    except OSError:
        alone = None
    try:
        return eyelamp.said_off(path, by, at)
    finally:
        if alone is not None:
            alone.close()


class Tracker(Gate):
    """**The eye tracker, for the life of `wlx taskd`**, and the session of ours it is told of
    (`visit`). Every method is the session thread's own but `release`, `ending`, `released_said` and
    what `eyelamp.Keeper` calls (`ask_state`, `darken`, `uncovered_by`, `expire`); each but `released_said`, and
    the last three, returns at once.

    `wall` stamps the record, `clock` paces the asks. `ended_here(session)` is the `xcon` folder of a
    session that has ended on this rig, or `None`; `waiting()`, of each one that is open here or waits to
    be taken up again, by its number. `unasked_s`: `eyelamp.UNASKED_S`, as this rig sets it. **That
    time is counted by `clock`, which goes on while the computer sleeps, and by `day`, a wall clock**.
    `by_hand`: a test takes its threads' steps itself.

    **Raises `eyelamp.TrackerTaken` where another program has this eye tracker, and nothing else**: where
    nothing can be kept on the disk it is made all the same, darkens, lights nothing, and says why
    (`_sound`)."""

    def __init__(self, wire, *, wall: Callable[[], float],
                 clock: Callable[[], float] = steady_seconds,
                 ended_here: Callable[[str], Path | None] = lambda session: None,
                 waiting: Callable[[], dict[str, Path]] = dict,
                 state_s: float = STATE_S, reply_s: float = REPLY_S, by_hand: bool = False,
                 orders: Path | None = None, unasked_s: float | None = None,
                 locks: Path | None = None, day: Callable[[], float] = time.time):
        self.wire, self.wall, self.clock = wire, wall, clock
        self.ended_here, self.waiting = ended_here, waiting
        #: What each session is called on the standing sign, once it could be read (`_called`).
        self._names_said: dict[str, str] = {}
        self.state_s, self.reply_s = state_s, reply_s
        self._heard = threading.Event()
        self._acts, self._looks, self._checks = (Lane(self._ask, self._heard) for _ in range(3))
        #: The number on each request that acts, one for every process of this computer.
        orders = orders or ORDER_FILE
        self.orders = Orders(orders, wall)
        named = _hash(wire)
        try:
            self._alone = _only_one(named, locks)
        except OSError:
            self._alone = None
        self.orders.next()  # So that what darkens has a number from the start.
        #: Something that darkens has been answered since the tracker last said it has no number.
        self._numbered = False
        self.visit: Visit | None = None
        #: The sessions of ours that ended here and may still be held there.
        self.ended: dict[str, _Ended] = {}
        #: **Each session whose last `close` the tracker refused**: its words, and whether that `close` had
        #: `over`; those that a person has closed without it (`close_unfinished`); and the last one sent.
        self.close_refused: dict[str, tuple[str, bool]] = {}
        self.not_over: set[str] = set()
        self.over_sent = False
        #: **Whether the eye lamp may be lit** (`eyelamp`), and what sees to it that it is not.
        self.permission = Permission(orders.with_name(f"{orders.name}.{named}.word"), day, clock,
                                     unasked_s=unasked_s, alone=self._alone is not None,
                                     boot=eyelamp.this_boot())
        wire.permission = self.permission  # The door takes this one's passes from here on (`eyelamp.Wire`).
        self.keeper = Keeper(self, by_hand)
        self.beside = Beside(self.permission, self.orders, by_hand)
        #: This program did not start (`eyelamp.Gate.no_start`).
        self.leaving = False
        #: The last message of ours that could have changed a lamp, whatever it was; the last that could
        #: have lit one. **As this starts, one may be on its way still**, from before we were killed.
        self.last_sent: object = object()
        #: When a `close` was last done: a `state` asked before may still name its session.
        self.closed_at = -math.inf
        self.lighting = Lighting(sent=clock())
        #: The newest `state`, whoever asked for it: what a person reads of the lamps comes from it.
        self.seen = Seen(None, -math.inf, None)
        #: Pressed and not taken in yet: appended by the thread it came on, emptied by this one between
        #: trials.
        self.presses: deque[_Press] = deque()
        self._dark_from: float | None = None
        #: From anywhere, so that a page from before a restart of ours never matches (`changes`).
        self._turned = int.from_bytes(os.urandom(5))
        #: What is wrong on our side of the rule, as said last; and that nobody said the head is still
        #: fixed.
        self._faults: tuple[str, ...] = ()
        self._unasked = False
        #: The port where *The head is released* and End arrive without waiting for a trial
        #: (`xgazelink.Listener`), 0 where nothing listens.
        self.release_port = 0
        #: The last `state`, or `None` where the last ask of it had no answer; and why.
        self.state: State | None = None
        self.silent_why = "it has not been asked yet"
        self._looked_at = self._look_from = -math.inf
        self._look_after: object = None
        self._look_wall = 0.0
        #: The count check before a session: "", "running", "passed", "failed", "stopped".
        self.check = ""
        self.check_why = ""
        self._check_from = 0.0
        self._check_at = -math.inf
        self._check_row: dict | None = None
        #: Since when a trial waits for an eye, on `clock`.
        self._waiting_from: float | None = None
        #: A trial has been let go, so nothing is sent until it is over, but what darkens.
        self._let_go = False
        self._in_trial = False
        self._said: deque = deque(maxlen=50)
        #: Whether a tracker that does not answer is asked at its usual pace: not at a trial's
        #: boundary where no eye is used, which it would hold up each time.
        self._patient = True
        self._last: dict = {}
        #: The run, the trial, and whether that trial's frames go on: replaced whole, by the session's
        #: own thread, and read by any (`moment`).
        self._place: tuple = (None, None, False)
        self._unwritten = False
        #: The acts that darken whose first silence, or refusal, has been said.
        self._told: set = set()
        #: Whether the first pass was taken, and with it what was left lit from before was looked at.
        self.begun = False
        if self.permission.lost:
            self._say("warning", WORD_LOST[self.permission.lost])
        for worker in (self.beside, self.keeper):  # Last: they read the rest of this.
            worker.revive()
        if self.permission.unproved:  # Sent again, until it is confirmed, however long the first pass is off.
            self.keeper.stir(("head", None, None, None))

    def gone(self) -> None:
        """**This program lets go of the eye tracker**, and sends it nothing (7.3 point 8): its last word
        is given a moment to reach the disk, its threads end, and another program may take it."""
        until = time.monotonic() + eyelamp.REPEAT_S
        while self.permission.owed and self.beside.alive and time.monotonic() < until:
            time.sleep(0.01)
        self.keeper.gone()
        self.beside.gone()
        if self._alone is not None:
            self._alone.close()

    # ---- the record and the feed ----

    def _say(self, kind: str, said: str, by: Actor | None = None) -> None:
        self._said.append((kind, by, said))

    def heard(self) -> list:
        """What there is to say on the changes feed since the last call: `(kind, by, sentence)`."""
        said = list(self._said)
        self._said.clear()
        return said

    def _row(self, what: str, *, directory: Path | None = None, by: Actor | None = None,
             at: tuple | None = None, **fields) -> bool:
        """One row of the session's `ROWS`; whether it is on the disk. **None after its `DONE`**,
        which names every file as it is."""
        if directory is None:
            if self.visit is None:
                return False
            directory = self.visit.directory
        if (directory / "DONE").exists():
            return False
        row = {**self._stamp(by, at), "what": what, **dict.fromkeys(FIELDS[what]), **fields}
        try:
            eyelamp.append(directory / ROWS, row)
        except OSError as failed:
            if not self._unwritten:
                self._say("warning", f"the eye tracker's record ({ROWS}) could not be written "
                                     f"({type(failed).__name__}: {failed})")
            self._unwritten = True
            return False
        self._unwritten = False
        return True

    def moment(self) -> tuple:
        """**Now**: the wall clock, the run, the trial, and whether it is during that trial or before
        it. Taken where a thing happens, a trial's middle too, for a row that is written later."""
        return self.wall(), *self._place

    def _stamp(self, by: Actor | None, at: tuple | None = None) -> dict:
        """What every row holds, of the `moment` given, or of now."""
        when, run, trial, during = self.moment() if at is None else at
        return {"at": when, "run": run, "trial": trial, "during": during, "by": to_map_or_none(by)}

    def _changed(self, what: str, asked: float | None = None, **fields) -> None:
        """A row, only where it says another thing than the last of its kind. `asked`: when what it
        says was asked for, so that the next can say how long this one still held (`not_before`)."""
        was, held = self._last.get(what, (None, None))
        self._last[what] = fields, asked
        if was != fields:
            self._row(what, **({} if asked is None else {"not_before": held}), **fields)

    # ---- the eye lamp: what `eyelamp` asks of this side ----

    def waits_here(self, session: str) -> Path | None:
        return self.waiting().get(session)

    @property
    def asks_to_open(self) -> bool:
        """Whether *The head is free* would answer the question that opens the session, with no word there
        for it to end."""
        visit, permission = self.visit, self.permission
        return (visit is not None and visit.phase == "choose" and permission.held is None
                and permission.left is None)

    def failed(self, why: str) -> None:
        """This console's own side of it failed, so nothing is known of the tracker."""
        self.state, self.silent_why = None, why
        self.seen = Seen(None, self.clock(), None)

    def released_said(self) -> tuple[bool, str]:
        """**What the person who released the head reads**, `DARK_SAID_S` after it at the latest, and
        whether the eye lamp is off. Waited for on the thread the press came on."""
        until = time.monotonic() + DARK_SAID_S
        while self.keeper.busy and time.monotonic() < until and (
                self.permission.unproved or self.eye_word() != "off"):
            time.sleep(0.01)
        off = self.eye_word() == "off"
        return off, "The release was taken. " + ("The eye lamp is off." if off else PULL_PLUG)

    # ---- sending ----

    def _names(self) -> dict:
        return {"session": self.visit.session, "recording": self.visit.recording}

    def _asked(self, command: str, by: Actor | None = None, **fields) -> bool:
        return self._row("asked", by=by, command=command, **fields)

    def _send_open(self, head: str, by: Actor, where: str = "", *, without: bool,
                   click: Click | None = None) -> None:
        """**An `open`, sent once** (7.1 point 4), written down before it goes: one that could not
        be written is not sent, since it may light a lamp nobody could later account for."""
        visit = self.visit
        visit.said, visit.word, visit.why, visit.reopen = head, "", "", None
        lights = head == FIXED and not without
        fields = {"session": visit.session, "animal": visit.animal, "who": by.name,
                  "folder": str((visit.directory.parent / FOLDER).absolute()), "head": head}
        if without:
            fields["without_eyes"] = True
        visit.opening += lights
        if lights and not self._given(click, by, where, ("open", fields)) or not self._asked(
                "open", by, head=head, without_eyes=without):
            if lights:  # Its permission's row may be there all the same.
                self._no_more("not written")
            visit.phase, visit.word = "choose", "not_written"
            visit.why = ("The choice could not be written to the session's record, so nothing was "
                         "sent. Make room on the disk, then choose again.")
            return
        visit.sent, visit.without, visit.was_fixed = head, without, head == FIXED
        visit.phase, visit.recording, visit.unknown = "opening", None, False
        visit.free_due = visit.unanswered = False
        self._act("open", fields)

    # ---- what a person does ----

    def open(self, session: str, directory: Path, animal: str, head: str, by: Actor,
             where: str = "", *, confirmed: eyelamp.PageShown | None = None, ask: str = "") -> None:
        """**Our own session has opened, on this head** (7.1): the form's choice is the
        confirmation, and it goes at once. It does not go while the count check has not passed (7.4
        point 6), nor while anything is held or lit there that should not be (`may_open`): a person then
        chooses again. **Nor does a "fixed" go where anything changed since the person's click on the
        form**, which `confirmed` names as `say_head`'s does: a release that came while the session was
        being opened is the later word. **`ask` says why the form's choice is not a person's word of now**, and then the
        head is asked for and nothing is sent."""
        self._last, self._waiting_from = {}, None
        self._told.clear()
        self.between_runs()
        self._take_presses()
        click = self._clicked(confirmed)
        if not ask and head == FIXED and click is None:
            ask = CHANGED_SINCE
        if self.permission.held is not None or self.permission.left is not None:
            self._no_more("another session", click=click)
        self._turned += 1
        self._unasked = False
        self.visit = visit = Visit(session, Path(directory), animal, said=head)
        self._head_said(head, by, "form, not sent: asked again" if ask else "form", where)
        if self._check_row is not None:
            self._row("check", **self._check_row)
        visit.checked = self.check == "passed"
        visit.phase, visit.settled = "choose", True
        if not visit.checked:
            visit.word = "count_check"
            visit.why = {
                "running": "The eye cameras' count check had not ended as the session opened. Wait "
                           "for it, then choose again.",
                "": "The eye cameras' count check has not been run. Run it, then choose again.",
            }.get(self.check, self.check_why)
        elif ask:
            visit.word, visit.why = "ask", ask
        elif not self.may_open:
            visit.word, visit.why = self._not_yet()
        else:
            visit.settled = False
            self._send_open(head, by, where, without=False, click=click)
        if visit.checked:
            self.check = ""  # A pass is one session's: the next runs its own.
        if self.check != "running":
            self._check_row = None

    def _not_yet(self) -> tuple[str, str]:
        """Why nothing is opened there now (`may_open`)."""
        if self.state is None:
            return "not_known", ("The eye tracker does not answer, so what it holds is not known. Wait "
                                 "for it, or go on without eye tracking.")
        if self.state.session is not None or self.ended:
            return "closing", REFUSALS["closing"]
        if not self.permission.alone:
            return "not_alone", NOT_ALONE
        return "busy", f"What the eye tracker lights is not settled yet: {STILL_ANSWERING}."

    def _head_said(self, head: str, by: Actor, how: str, where: str = "",
                   at: tuple | None = None) -> bool:
        """**Who said how the head is, and from where** (`link.TrackerCommand.where`)."""
        return self._row("head", at=at, by=by, head=head, how=how, where=where)

    def say_head(self, head: str, by: Actor, where: str = "",
                 confirmed: eyelamp.PageShown | None = None) -> str | None:
        """**A person says how the head is**: chosen again after a refusal, from empty (7.2), or in
        an open session whose head `state` calls unknown (7.2a, 7.3 point 4). Why it is not sent, or
        `None`. **"fixed" goes only `confirmed` by a person who was shown things as they are now**
        (`changes`); **"free" always counts**, as a release wherever it opens nothing."""
        if head not in (FIXED, FREE):
            return "the head is fixed or free"
        if not self._busy_trial:
            self._take_presses()
        visit = self.visit
        if head == FREE:
            if (visit is not None and self.may_choose and self.may_open
                    and not self._busy_trial):
                self._no_more("said to be free", by, where)
                self._head_said(head, by, "chosen again", where)
                self._send_open(head, by, where, without=False)
                return None
            self.released(by, where, "said to be free")
            return (f"the head is taken as released, and the session is not open with the eye "
                    f"tracker: {visit.why or STILL_ANSWERING}"
                    if visit is not None and visit.phase == "choose" else None)
        if visit is None:
            return "no session is open with the eye tracker, so no head is said"
        if self._busy_trial:
            return IN_TRIAL
        if confirmed is None:
            return "a head is said to be fixed only by a person who confirms it on the console"
        click = self._clicked(confirmed)
        if click is None:
            return LOOK_AGAIN
        if visit.phase == "choose":
            if not self.may_choose:
                return visit.why or "the eye tracker cannot open the session yet"
            if not self.may_open:
                return self._not_yet()[1]
            self._head_said(head, by, "chosen again", where)
            self._send_open(head, by, where, without=False, click=click)
            return None
        if self._still_asked:
            # It is held as fixed there, so nothing is sent and no lamp changes (7.1 point 5).
            if not self._head_said(head, by, "still fixed, after a restart", where) or not self._given(
                    click, by, where):
                self._no_more("not written")
                return "the answer could not be written to the session's record, so it does not count"
            visit.still = False
            self._eyes()
            return None
        if visit.phase != "open" or not (visit.unknown or visit.memory):
            return "the eye tracker is not asking how the head is"
        if visit.memory and not visit.gone_on:
            return REFUSALS["box_memory"]
        if not self.may_fix:
            return ("this session was opened with a free head, or its head was released; a head "
                    "fixed since needs the session ended and a new one opened")
        if self._acts.out is not None or self.keeper.busy and not self.keeper.watching:
            return STILL_ANSWERING
        fields = {**self._names(), "head": FIXED, "confirmed": True, "who": by.name}
        if not visit.without and not self._given(click, by, where, ("head", fields)) or not self._head_said(
                head, by, "the head was asked for", where) or not self._asked(
                "head", by, head=FIXED, confirmed=True):
            self._no_more("not written")
            return "the answer could not be written to the session's record, so nothing was sent"
        visit.before, visit.sent, visit.still = visit.sent, FIXED, False
        # In a session without eyes the word is taken, and the eye lamp is not lit for it (7.2b).
        self._act("head", fields)
        return None

    def released(self, by: Actor, where: str = "", how: str = "released") -> None:
        """`release`, on the session's own thread, and taken in at once where no trial runs."""
        self.release(by, where, how)
        if not self._busy_trial:
            self._take_presses()

    def close_unfinished(self, by: Actor) -> str | None:
        """**A person closes a session that the tracker refused to close as finished**: `close` goes
        without `over`, at once and until it is answered. Its recordings there are not marked complete."""
        found = [session for session, (_, over) in self.close_refused.items() if over]
        if not found:
            return "the eye tracker has not refused to close a session as finished, so nothing was sent"
        held = self.state
        for session in found:
            recording = held.recording if held is not None and held.session == session else None
            self.not_over.add(session)
            self._told.discard(("close", session, recording))
            self._say("note", f"{by.name} closes session {session} at the eye tracker without marking it "
                              f"finished")
            # With no number known the keeper asks `state` first, and closes what that shows.
            self.keeper.stir(*([] if recording is None else [("close", session, recording, by)]))
        return None

    def _refused_close(self) -> tuple[str, bool]:
        """What the page says of a `close` that was refused, and whether a person may send it without
        `over`; "" where none is."""
        for session, (why, over) in self.close_refused.items():
            offered = over and session not in self.not_over
            there = self.state is not None and self.state.session == session and not self.state.closing
            return (f"The eye tracker refused to close session {session}{' as finished' if over else ''}: "
                    f"{why.strip()} {'The session is still open there, and it' if there else 'It'} is told again." + (
                        " You can close it without marking it finished. Its recordings at the eye tracker are "
                        "then not marked complete." if offered else "")), offered
        return "", False

    def _take_presses(self) -> None:
        """What was pressed, taken in: the permission has ended, and what darkens is on its way."""
        while self.presses:
            press = self.presses[0]
            visit = self.visit
            if press.how == UNASKED:
                self._say("warning", unasked_said(self.permission.unasked_s))
            if visit is not None and press.visit is visit:
                visit.still = False
                if press.how == UNASKED:  # Nobody released it: it may be said again, and opened anew.
                    self._close_there(UNASKED, f"{unasked_said(self.permission.unasked_s)} Look at the head, "
                                               f"and choose again.")
                elif press.ending:
                    self._close_there("ending", "The session's end was asked for, so it is being closed "
                                                "at the eye tracker. If it goes on after all, look at "
                                                "the head, and choose again.")
                else:
                    visit.was_fixed, visit.said = False, FREE
                    if visit.phase in ("opening", "looking", "open"):
                        visit.before = visit.sent = FREE
                        visit.free_due = True
                        if self._acts.out in ("head", "apply"):
                            self._acts.drop()
                            visit.applied = "" if visit.applied == "out" else visit.applied
                    self._head_said(FREE, press.by, press.how, press.where, press.at)
            self.presses.popleft()

    def _close_there(self, word: str, why: str) -> None:
        """**Not ours any more there, so the keeper closes it**; a person chooses again once it is."""
        visit = self.visit
        visit.phase, visit.sent, visit.unknown, visit.free_due = "closing", None, False, False
        visit.word, visit.why, visit.settled, visit.unanswered = word, why, False, False
        visit.without = visit.memory = visit.gone_on = False
        self.keeper.stir()

    def without_eyes(self, by: Actor, where: str = "") -> str | None:
        """**A person goes on without eye tracking** (7.2b), offered only where `may_go_without`. An
        `open` goes once more, `without_eyes`, once nothing is held there; where the tracker does not
        answer, or the box of an open session has no memory, nothing is sent."""
        visit = self.visit
        if visit is None or not self.may_go_without:
            return "going on without eye tracking is offered only after the eye tracker refused"
        if self._busy_trial:
            return IN_TRIAL
        if self._acts.out is not None:
            return STILL_ANSWERING
        self._no_more("without eyes", by, where)
        why = "box_memory" if visit.phase == "open" and visit.memory else "without_eyes"
        self._row("eyes", by=by, looked_for=False, why=why, said=visit.why or EYES_WHY[why],
                  chosen=True, where=where)
        if visit.phase == "open" and visit.memory:
            visit.gone_on = True
            self._eyes()
            return None
        if self.check == "running":
            self.stop_check(by)
        if self.state is None or visit.said is None:
            # Nobody answers, so nothing is sent; what it may hold is closed once it does.
            visit.phase, visit.without, visit.word, visit.why = "without", True, "", ""
            self.keeper.stir()
            return None
        if visit.phase == "open":  # With eyes, and its answer was lost.
            self._close_there("not_known", "")
        visit.why = ("What the eye tracker holds is being closed there; then the session is opened "
                     "without eyes.")
        visit.reopen = by, self.clock()
        self._reopen()
        return None

    def _reopen(self) -> None:
        """The `open` without eyes a person chose, as soon as it may go; too late, and the session goes
        on with none."""
        visit = self.visit
        if visit is None or visit.reopen is None:
            return
        by, at = visit.reopen
        if visit.phase == "choose" and self.may_open:
            self._send_open(visit.said, by, without=True)
        elif self.clock() - at >= eyelamp.TOO_OLD_S:
            visit.phase, visit.without, visit.reopen, visit.why = "without", True, None, ""
            self._say("warning", "the eye tracker could not open the session without eyes in time, so "
                                 "it goes on without the tracker")

    def start_check(self, by: Actor) -> str | None:
        """**The count check before a session** (7.4 point 6): only with nothing open there."""
        if self.visit is not None and self.visit.phase != "choose":
            return "the eye cameras are checked before a session, and one is open"
        if self._busy_trial:
            return IN_TRIAL
        if self.check == "running":
            return None
        self.check, self.check_why, self._check_from = "running", "", self.clock()
        self._check_row = None
        # No limit of ours: it is waited for as long as `state` answers (`_hear_look`).
        self._ask_check()
        return None

    def _ask_check(self) -> None:
        self._check_at = self.clock()
        self._checks.send("check", {"what": "triggers"}, None)

    def stop_check(self, by: Actor) -> str | None:
        """A person stops waiting, which counts as a failed check."""
        if self.check != "running":
            return "the eye cameras are not being checked"
        self._checks.drop()
        self._checked("stopped", "Somebody stopped waiting for the eye cameras' count check, which "
                                 "counts as a failed one.", by)
        return None

    def _checked(self, how: str, why: str, by: Actor | None = None) -> None:
        self.check, self.check_why = how, why
        self._check_row = {"by": by, "result": how, "why": why,
                           "waited_s": round(self.clock() - self._check_from, 3)}
        if self.visit is not None:
            self._row("check", **self._check_row)
            self._check_row = None
            self.visit.checked = how == "passed"
            if self.visit.phase == "choose" and self.visit.word == "count_check":
                self.visit.why = why or "The eye cameras' counts match. Say how the head is."

    def for_an_eye(self, command: str, eye: str, by: Actor) -> str | None:
        """**`start_eye` or `go_on_unmatched`** (7.4 point 5), a person's choice for one eye."""
        if eye not in EYES:
            return "the eye is left or right"
        return self._person(command, by, eye=eye)

    def restart(self, by: Actor) -> str | None:
        """**`restart`**: the tracker's program started again, a person's choice. A count check that
        passed was the program's before it."""
        why = self._person("restart", by)
        if why is None and self.check == "passed":
            self.check = ""
        return why

    def _person(self, command: str, by: Actor, **fields) -> str | None:
        if self._busy_trial:
            return IN_TRIAL
        if self._acts.out is not None or self.ended and command != "restart":
            return "the eye tracker is still answering; press again in a moment"
        if self.visit is not None and self.visit.memory:
            return "the eye box cannot store anything, so nothing more is sent until the session ends"
        sent = {"who": by.name, **fields}
        if command != "restart" and self.visit is not None and self.visit.phase == "open":
            sent.update(self._names())
        self._asked(command, by, **fields)
        self._act(command, sent)
        if self.visit is not None:
            self.visit.look_again = True
        return None

    # ---- our own session's other ends ----

    def resume(self, session: str, directory: Path, animal: str) -> None:
        """**A session taken up again after a restart of ours joins the one held there** (7.1 point
        5): no `open`, no lamp changed. The head last sent is read from our own record. **What was said
        of the head no longer counts**: a person is asked whether it is still fixed (`Visit.still`)."""
        self._last, self._waiting_from = {}, None
        self._told.clear()
        self._take_presses()
        permission = self.permission
        if permission.held is not None or permission.left is not None \
                and permission.left.session != session:
            self._no_more("another session")
        self._turned += 1
        self._unasked = False
        visit = Visit(session, Path(directory), animal)
        back = read_back(visit.rows)
        visit.sent, visit.without = back.sent, back.without
        visit.memory, visit.gone_on = back.memory, back.gone_on
        left = permission.left
        if left is not None:
            visit.opening, visit.still = left.opening, True
        elif visit.sent == FIXED and permission.why in RELEASES:  # Released, with no session known.
            visit.sent, back.released = FREE, True
        visit.was_fixed, visit.resumed = visit.sent == FIXED, True
        visit.said, visit.checked = visit.sent, visit.sent is not None
        visit.free_due = back.released
        self.visit = visit  # Whole, and after its permission: the keeper reads both at any time.
        self.keeper.stir()
        self._row("joining", head=visit.sent, without_eyes=visit.without)
        self._looked_at = -math.inf

    def close(self, session: str, directory: Path) -> None:
        """**Our session has ended**: the permission with it, and "free" goes, then `close` until it is
        answered (7.3 point 2)."""
        self._take_presses()
        self._waiting_from = None
        self._let_go = self._in_trial = False
        self._patient = True
        self._acts.drop()
        visit, held = self.visit, []
        if visit is not None and visit.session == session:
            self._no_more("ended")
            if not visit.ending:
                held = eyelamp.ends(session, visit.recording, None)
            self.visit = None
        self.ended[session] = _Ended(Path(directory))
        self.keeper.stir(*held)

    def left(self) -> str:
        """**What the person who stops us reads**: nothing of the tracker's goes dark for it (7.3 point 8;
        the PI, 2026-12-25), so a session open there stays as it is until it is closed."""
        self.released_said()
        if self.eye_word() == "off":
            return ""
        return ("the eye lamp may still be on, and stopping wlx taskd does not turn it off, nor does "
                "anything here count the time while it is stopped: start it again and end the session "
                "there, or pull the box's plug")

    def holds_files(self) -> bool:
        """Whether an ended session's first `close` is still out, so its files are not handed over
        before its answer, or its silence, is written: bounded by the time an answer is waited for. **And
        whether the row that ends a permission is still to be written** (`eyelamp.Beside`), unless the
        disk refuses it."""
        permission = self.permission
        return (any(not one.tried for one in self.ended.values())
                or permission.owed and not permission.refused)

    # ---- a pass, between trials ----

    def between_runs(self) -> None:
        """No run goes on, so the rows of a person's act name none."""
        self._place = (None, None, False)

    def turn(self, run: int | None = None, trial: int | None = None, *,
             between_runs: bool = True) -> None:
        """**One pass**: what was answered since the last is taken, and what is due is sent. Called
        between trials and nowhere else; nothing here waits."""
        self._place = (run, trial, False)
        if between_runs:
            self._let_go = self._in_trial = False
            self._patient = True
        if self._busy_trial:
            return
        if not self.begun:  # Whatever was left lit before we started (`eyelamp`, rule 3).
            self.begun = True
            self.keeper.stir()
        left = self.permission.left
        if self.visit is None and left is not None and self.waits_here(left.session) is None:
            self._no_more("ended")  # That session is not one of ours any more.
            self.keeper.stir(("head", None, None, None))
        self._sound()
        self._take_presses()
        self._hear_act()
        self._hear_keeper()
        self._hear_check()
        self._hear_look()
        self._reopen()
        self._look()

    def _sound(self) -> bool:
        """**Whether our own side of the rule is whole**: what darkens, and what writes beside it, run,
        and the last word is on the disk. What is not is said once, and stands on the page."""
        dead = [worker for worker in (self.keeper, self.beside) if not worker.revive()]
        for worker in (self.keeper, self.beside):
            if worker.died and worker.alive:
                worker.died = False
                self._say("warning", f"a part of wlx taskd that sees to the eye lamp had stopped "
                                     f"({worker.name}), and was started again")
        faults = ((NO_KEEPER,) * bool(dead) + (NOT_ALONE,) * (not self.permission.alone)
                  + (NOT_KEPT,) * self.permission.refused + (NOT_STORED,) * (not self.orders.stored))
        for said in faults:
            if said not in self._faults:
                self._say("warning", said)
        self._faults = faults
        return not dead

    @property
    def _still_asked(self) -> bool:
        """Whether a person is asked if the head is still fixed, after a restart of ours."""
        visit = self.visit
        return (visit is not None and visit.phase == "open" and visit.still
                and self.permission.left is not None and not visit.unknown and not visit.memory)

    @property
    def _busy_trial(self) -> bool:
        return self._let_go or self._in_trial

    def within(self, most: float) -> float:
        """How long the caller may wait before the next pass, at most `most`: a tenth of a second
        while an answer is awaited, else until the next `state` is due."""
        if self._acts.out is not None or self._looks.out is not None or self.keeper.busy:
            return min(most, LOOK_FAST_S)
        return min(most, max(0.0, self._look_every() - (self.clock() - self._looked_at)))

    def wait(self, most: float) -> None:
        """Until an answer comes, or `within(most)`. Between trials."""
        self._heard.wait(self.within(most))
        self._heard.clear()

    def _look_every(self) -> float:
        visit = self.visit
        if not self._patient:
            return SILENT_LOOK_S
        if visit is not None and visit.look_again:
            return 0.0 if self._waiting_from is None else LOOK_FAST_S
        return LOOK_EVERY_S

    def _look(self) -> None:
        if (self.check == "running" and self._checks.at_rest
                and self.clock() - self._check_at >= LOOK_EVERY_S):
            self._ask_check()  # Its last answer was "not yet".
        if self._looks.out is not None or self._acts.out is not None:
            return
        if self.clock() - self._looked_at < self._look_every():
            return
        self._looked_at = self._look_from = self.clock()
        self._look_wall = self.wall()
        self._look_after = self.last_sent
        self._looks.send("state", {}, self.state_s)

    # ---- answers ----

    def _hear_act(self) -> None:
        ask = self._acts.take()
        if ask is None:
            return
        refused = None if ask.answer is None else refusal(ask.answer)
        how = "none" if ask.answer is None else "refused" if refused else "yes"
        if ask.command != "apply":
            self._row("answered", command=ask.command, answer=how,
                      refused=refused[0] if refused else None,
                      why=refused[1] if refused else ask.why or ask.answer.get("why"),
                      recording=None if ask.answer is None else ask.answer.get("recording"),
                      session_is=None if ask.answer is None else ask.answer.get("session_is"))
        if ask.command != "apply":
            # Whatever it did, the next `state` is asked now, and is from after it.
            self._looked_at = -math.inf
        if self.visit is None:
            pass
        elif ask.command == "open":
            self._opened(ask, refused)
        elif ask.command == "head":
            self._head_answered(ask, refused)
        elif ask.command == "apply":
            self._apply_answered(ask, refused)
        else:
            self.visit.look_again = True
            if ask.command == "go_on_unmatched" and how == "yes" and self.visit.phase == "choose":
                self.visit.checked = True
                self.visit.why = "The eye goes on with its time marked as uncertain. Say how the " \
                                 "head is."
            if how != "yes":
                self._say("warning", refused[1] if refused
                          else f"the eye tracker did not answer {ask.command} ({ask.why})")

    def _hear_keeper(self) -> None:
        """What was sent to darken a lamp, and what came of it, written down and said."""
        while self.keeper.told:
            command, session, recording, who, at, answer, why, heard, *over = self.keeper.told.popleft()
            if command == "silent":
                for one in self.ended.values():
                    if not one.tried:
                        one.tried = True
                        self._row("answered", directory=one.directory, command="close", answer="none",
                                  why="the eye tracker does not answer")
            elif command == "rest":
                self._not_held(session)
            elif command == "broken":
                if command not in self._told:
                    self._told.add(command)
                    self._say("warning", f"what darkens the lamps failed here and is tried again ({why}). "
                                         f"{PULL_PLUG}")
            else:
                self._darkened(command, session, recording, who, at, answer, why, heard, over == [True])

    def _darkened(self, command, session, recording, who, at, answer, why, heard, with_over) -> None:
        self._looked_at = -math.inf  # The next `state` is asked now, and is from after it.
        visit, one = self.visit, self.ended.get(session)
        ours = visit is not None and visit.session == session
        gone = command == "close" and answer is not None and eyelamp.none_open(answer)
        refused = None if answer is None or gone else refusal(answer)
        came = taken(command, answer)
        done, unread = came is not False, came is False and answer is not None and refused is None
        if unread:
            answer, why = None, NO_WORD
        elif came is None:
            why = answer.get("why") or UNPROVED
        if command == "close":
            if done:
                self.close_refused.pop(session, None)
                self.not_over.discard(session)
            elif refused is not None and not eyelamp.being_closed(answer):
                self.close_refused[session] = refused[1], with_over
        named = command, session, recording
        again = named in self._told
        self._told.discard(named) if done else self._told.add(named)
        directory = visit.directory if ours else None if one is None or one.tried else one.directory
        if directory is not None and (done or not again):
            over = {"over": with_over} if command == "close" else {"head": FREE}
            if not again:
                self._row("asked", directory=directory, by=who, at=at, command=command, **over)
            self._row("answered", directory=directory, at=heard, command=command,
                      answer="yes" if done else "none" if answer is None else "refused",
                      refused=refused[0] if refused else None,
                      why=refused[1] if refused else why if answer is None or came is None
                      else answer.get("why"),
                      session_is=None if answer is None else answer.get("session_is"))
        if one is not None and command == "close":
            one.tried = True
        if not done:
            if not again:
                self._say("warning", (
                    "the eye tracker has not said that it took the release" if command == "head" else
                    f"the eye tracker has not said that it closed session {session}")
                    + f" ({refused[1] if refused else why}); it is told again. {MAYBE_ON}")
            return
        if ours and command == "head":
            visit.free_due, visit.look_again = False, True
        if gone and one is not None:
            del self.ended[session]
            self._say("note", f"the eye tracker does not hold session {session} any more")
        if gone:
            return
        text = why if came is None else answer.get("why")
        if isinstance(text, str) and text.strip():
            self._say("warning", text)
        if came is None:
            return  # Said once: the lamps stay "not known" on the page.
        if answer.get("session_is") == "not known":
            return  # Not under that number: `state` says what is held, and the keeper goes by it.
        if command == "head":
            self._say("note", "the eye tracker took the head as released")
        elif one is not None:
            del self.ended[session]
            self._say("note", f"the eye tracker has closed session {session}")
        elif not ours:
            self._say("warning", f"the eye tracker held session {session}, which is not open here, so it "
                                 f"was told to close it")

    def _not_held(self, session: str | None) -> None:
        """`state` holds `session`, or none: each ended one it does not hold is over there too."""
        for name in [name for name in self.close_refused if name != session]:
            if self.close_refused.pop(name)[1]:
                self._say("warning", f"the eye tracker has closed session {name}, but not as finished: its "
                                     f"recordings there are not marked complete")
            self.not_over.discard(name)
        for name in [name for name in self.ended if name != session]:
            if self.ended.pop(name).tried:
                self._say("note", f"the eye tracker does not hold session {name} any more")

    def _opened(self, ask: _Ask, refused) -> None:
        """An `open`'s answer. **Only a settled refusal is taken from it**; whether it is open, its
        number and its head are `state`'s to say, whatever the answer was."""
        visit = self.visit
        visit.unanswered = ask.answer is None or refused is not None and refused[0] == "not_known"
        if refused is None or refused[0] in UNSETTLED:
            visit.phase = "looking"
            visit.word, visit.why = refused or (
                ("not_known", REFUSALS["not_known"]) if ask.answer is None else ("", ""))
            return
        self._not_open(*refused)

    def _not_open(self, word: str, why: str, settled: bool = True) -> None:
        visit = self.visit
        self._no_more("not open there")
        visit.word, visit.why, visit.unknown = word, why, False
        visit.unanswered = visit.free_due = False
        if word == "count_check":
            visit.checked = False
        visit.settled = visit.settled or settled
        visit.recording = None
        # An open without eyes that is refused too: on without the tracker, and never a third (7.2b).
        visit.phase = "without" if visit.without else "choose"
        self._say("warning", f"the eye tracker did not open the session: {why}")

    def _head_answered(self, ask: _Ask, refused) -> None:
        """What came of "fixed"."""
        visit = self.visit
        visit.look_again = True
        if refused is None:
            if ask.answer is not None:
                visit.word = visit.why = ""
                visit.memory = visit.gone_on = visit.unknown = False
            return
        # Refused: what was sent before it is what counts as sent and taken.
        self._no_more("refused")
        visit.sent = visit.before
        visit.word, visit.why = refused
        if refused[0] == "box_memory":
            visit.memory, visit.gone_on = True, False
        self._say("warning", refused[1])

    def _apply_answered(self, ask: _Ask, refused) -> None:
        visit = self.visit
        if ask.answer is None:
            visit.applied = "none"
            self._row("answered", command="apply", answer="none", why=ask.why)
            return
        named_eyes = ask.answer.get("starting", ())
        if isinstance(named_eyes, (list, tuple)) and set(named_eyes) <= set(EYES):
            visit.starting = tuple(named_eyes)
        else:
            visit.starting = EYES  # Not readable, so either may be.
        visit.applied = "answered"
        # Its `state` from before is no word on an eye that is being started, nor on a session that
        # is not open there any more.
        gone = ask.answer.get("session_is") in ("closed", "not known")
        visit.look_again = bool(visit.starting) or gone
        if refused or visit.starting:
            self._row("answered", command="apply", answer="refused" if refused else "yes",
                      refused=refused[0] if refused else None, why=refused[1] if refused else None,
                      starting=list(visit.starting))
        if refused:
            self._say("warning", refused[1])

    def _hear_check(self) -> None:
        ask = self._checks.take()
        if ask is None:
            return
        refused = None if ask.answer is None else refusal(ask.answer)
        bad: list[str] = []
        if ask.answer is not None and refused is None:
            passed, bad = _passed(ask.answer)
            if passed is None:
                return  # Not yet, which is never passed: asked again (`_look`).
            if passed:
                self._checked("passed", "")
                return
        why = refused[1] if refused else (ask.answer or {}).get("why") or (
            bad and f"The pictures of the {' and the '.join(bad)} eye do not match the box's pulses."
        ) or (
            ask.why and f"The eye cameras' count check had no answer ({ask.why}).")
        self._checked("failed", why if isinstance(why, str) and why else REFUSALS["count_check"])

    def _hear_look(self) -> None:
        ask = self._looks.take()
        if ask is None:
            return
        # The next is due from this answer, never from its asking: an answer slower than the pace would
        # otherwise have the next one out at once, and no trial would ever be let go.
        self._looked_at = self.clock()
        if ask.answer is not None and (
                self._look_after is not self.last_sent or self._look_from < self.closed_at):
            self._looked_at = -math.inf  # From before the last act that could change a lamp.
            return
        read = None if ask.answer is None or refusal(ask.answer) else State.read(ask.answer)
        if read is None:
            refused = None if ask.answer is None else refusal(ask.answer)
            self.silent_why = refused[1] if refused else ask.why or "its answer could not be read"
            self._turned += self.state is not None
            self.state = None
            if self.check == "passed":
                self.check = ""  # It may be another program that answers next.
            if self.check == "running":
                self._checks.drop()
                self._checked("failed", "The eye tracker stopped answering during the eye cameras' "
                                        "count check, so it counts as failed.")
        else:
            before = () if self.state is None else self.state.codes
            self._turned += any(code in read.codes and code not in before for code in HEAD_LOST)
            self.state, self.silent_why = read, ""
        self._see(Seen(read, self._look_from, self._look_after))
        if self.visit is not None:
            self.visit.look_again = False
            self._state_rows()
        if self.state is None:
            return
        self._not_held(self.state.session if not self.state.closing else None)
        if self.visit is not None:
            self._judge()
        if not self.keeper.busy and self.uncovered_by(self.state) is not None:
            self.keeper.stir()

    def _state_rows(self) -> None:
        """What `state` says, a row at each change; with no answer, every word of it not known."""
        s = self.state
        asked = self._look_wall
        self._changed("lamps", asked, eye_lamp_on=s and s.eye_lamp_on, lamp_w_m2=s and s.lamp_w_m2,
                      behavior_lamps_lit=s and s.behavior_lamps_lit,
                      behavior_video_recording=s and s.behavior_video_recording,
                      head=s and s.head, answered=s is not None)
        self._changed("pulses", asked, left=s and s.pulses[0], right=s and s.pulses[1])
        if s is not None:
            self._changed("warnings", warnings=list(s.warnings), warning_codes=list(s.codes))

    def _judge(self) -> None:
        """**`state` compared with what was sent last** (7.2a)."""
        if self.presses:
            return  # Just pressed: taken in first, at the next pass.
        s, visit = self.state, self.visit
        held = s.session == visit.session and not s.closing
        if visit.phase == "closing" and not held:
            visit.phase, visit.recording = "choose", None
        if visit.phase in ("opening", "closing", "choose", "without"):
            return
        if not held:
            if visit.phase == "looking" and visit.unanswered and (
                    self._look_from < self.lighting.settled()):
                return  # Its `open` may still be taken: asked again once it is too old to be.
            other = s.session is not None
            fresh = visit.phase == "looking" and not visit.resumed
            # Its own sentence names the session that is open there, where `state` does not.
            told = visit.why if visit.word in ("session_open", eyelamp.UNNAMED) else ""
            self._not_open("closing" if other else visit.word or "not_known", (
                f"The eye tracker holds another session, {s.session}; it is being closed there. Wait a "
                f"moment, look at the head, and choose again." if other else
                told or "The eye tracker did not open the session. Look at the head, and choose again."
                if fresh else
                "The eye tracker does not hold this session any more. Look at the head, and "
                "choose again."), settled=fresh)
            return
        visit.recording = s.recording
        if visit.free_due:
            visit.phase = "open"  # "free" is on its way: what is held is not yet what was said.
            return
        if s.head == "unknown" and (not visit.without or s.without_eyes is True):
            visit.phase = "open"
            if self.permission.held is not None or self.permission.left is not None:
                self._no_more("the head is not known there")
                visit.still = False
            if not visit.unknown:
                self._turned += 1
                if not visit.memory:
                    self._say("warning", "the eye tracker does not know how the head is; a person must "
                                         "say")
            visit.unknown = True
            self._eyes()
            return
        if s.head == visit.sent and (s.without_eyes is True) == visit.without and (
                visit.without or s.head == FREE or self.permission.covers(visit.session)):
            if visit.phase != "open":
                visit.phase, visit.word, visit.why = "open", "", ""
            visit.unknown = False
            self._eyes()
            return
        if self.presses:
            return  # One came while this was compared, and what it ended is no disagreement.
        self._row("mismatch", said=visit.sent, held=s.head, without_eyes=visit.without,
                  held_without_eyes=s.without_eyes)
        self._no_more("the tracker held another head")
        self._close_there("mismatch", "The eye tracker held the head as another than was last said, so "
                                      "it is being closed there. Look at the head, and choose again.")
        self._say("warning", visit.why)

    def _eyes(self) -> None:
        """A row as the eyes begin, or cease, to be looked for."""
        why = self._eyes_why()
        self._changed("eyes", looked_for=why == "looked_for", why=why, said=EYES_WHY[why])

    # ---- what may go on ----

    @property
    def may_choose(self) -> bool:
        """Whether the head may be chosen again, and `open` sent once more."""
        visit = self.visit
        return (visit is not None and visit.phase == "choose" and visit.word != "box_memory"
                and visit.reopen is None and self.check != "running" and visit.checked)

    @property
    def may_fix(self) -> bool:
        """Whether "fixed" may be said in the open session (7.1 point 7, 7.2b)."""
        visit = self.visit
        return visit is not None and (visit.was_fixed or visit.without)

    @property
    def may_go_without(self) -> bool:
        """**Going on without eye tracking, where 7.2b allows it and only there**: after a settled
        refusal, never after one without eyes; in an open session whose box has no memory, or whose
        `open` had no answer; and where the tracker does not answer at all."""
        visit = self.visit
        if visit is None:
            return False
        if visit.phase == "open":
            return (visit.memory and not visit.gone_on
                    or visit.unanswered and not visit.without and not visit.free_due)
        if visit.without or visit.reopen is not None or self._acts.out is not None:
            return False
        return (visit.phase == "choose" and visit.settled
                or visit.phase in ("choose", "looking") and self.state is None)

    def not_looked_for(self) -> str:
        """**Why the eyes are not looked for in this session**, or "" where they are (7.5, 7.2b)."""
        return "" if self.visit is None else EYES_WHY[self._eyes_why()]

    def _eyes_why(self) -> str:
        """The same, as one of `EYES_WHY`'s words."""
        visit = self.visit
        if visit.without or visit.phase == "without":
            return "without_eyes"
        if visit.memory:
            return "box_memory"
        return "head_free" if visit.sent == FREE else "looked_for"

    def run_refused(self, reads_eyes: bool) -> str | None:
        """**Why no run, and no trial, starts now**, or `None`."""
        visit = self.visit
        if visit is None:
            return None
        if self.check == "running":
            return "the eye cameras are being checked, and no trial runs before the answer"
        if visit.phase in ("opening", "looking") and not (visit.without and not reads_eyes):
            return ("the eye tracker is being asked whether the session is open there"
                    + (f": {visit.why}" if visit.why else ""))
        if visit.reopen is not None:
            return visit.why
        if visit.phase in ("choose", "closing"):
            return f"the eye tracker waits for a person's choice: {visit.why}"
        if visit.unknown and not visit.gone_on or visit.memory and not visit.gone_on:
            return ("the eye tracker does not know how the head is, and a person must say"
                    + (f": {visit.why}" if visit.why else ""))
        if reads_eyes:
            why = self.not_looked_for()
            if why:
                return f"this task reads the eyes, and they are not looked for: {why}"
            if self._still_asked:
                return ("this task reads the eyes, and nobody has said since wlx taskd was started again "
                        "that the head is still fixed")
            if self.permission.held is None:
                return ("this task reads the eyes, and nobody has said that the head is fixed since that "
                        "last changed")
        return None

    def eyes_off(self, eyes: tuple[str, ...]) -> str | None:
        """**Why the eyes a trial uses cannot be trusted now** (7.4 point 5), or `None`: "off", a
        word that is missing, or no `state` at all, which counts as "off"."""
        if self.state is None:
            return f"the eye tracker's program does not answer ({self.silent_why})"
        for eye in eyes:
            word = self.state.pulses[EYES.index(eye)]
            if word is None or word == OFF:
                return (f"the {eye} eye could not be started, so its pictures cannot be matched to "
                        f"their pulses" if word else
                        f"the eye tracker does not say whether the {eye} eye's pictures match their "
                        f"pulses")
        return None

    def before_trial(self, reads_eyes: bool, eyes: tuple[str, ...],
                     at: tuple = (None, None)) -> tuple[str, str]:
        """**Whether the next trial may start** (7.4): `GO`; `WAIT`, ask again after a moment; or
        `PAUSE`, with why. Asked once the last trial is wholly over -- scored, written, its reward
        ordered and poured -- so `apply` goes from here and from nowhere else."""
        self._let_go = False
        self._patient = reads_eyes or self.state is not None
        self.turn(*at, between_runs=False)
        if not self._sound():
            return self._paused(NO_KEEPER)
        visit = self.visit
        if visit is None:
            return self._cleared()
        why = self.run_refused(reads_eyes)
        if why is not None:
            settling = visit.phase in ("opening", "looking") and self.state is not None
            return (WAIT, why) if settling else self._paused(why)
        if visit.phase == "open" and not visit.memory:
            silent = self.state is None and not reads_eyes
            if not visit.applied and self._acts.out is None and not silent:
                visit.applied, visit.starting = "out", ()
                self._act("apply", self._names(), self.state_s)
            if visit.applied == "out":
                return WAIT, "the eye tracker is taking up its settings"
            if reads_eyes:
                if visit.applied == "none":
                    visit.applied = ""
                    return self._paused("the eye tracker did not answer after the last trial")
                why = None if visit.look_again else self.eyes_off(eyes)
                if why is not None:
                    return self._paused(why)
                if visit.look_again or any(self.state.pulses[EYES.index(eye)] not in SURE
                                           for eye in eyes):
                    # Asked again every 100 ms; the limit on a start is the tracker's own, "off".
                    if self._waiting_from is None:
                        self._waiting_from = self.clock()
                    visit.look_again = True
                    self._look()
                    return WAIT, "an eye is being started again"
        self._waiting_from = None
        return self._cleared()

    def _paused(self, why: str) -> tuple[str, str]:
        self._waiting_from = None
        self._row("paused", why=why)
        return PAUSE, why

    def _cleared(self) -> tuple[str, str]:
        """The trial let go, with no thread of ours alive but the keeper's; until each other has ended,
        it waits."""
        if self.presses:
            return WAIT, "the head was released, or the session's end asked for"
        if not all(lane.at_rest for lane in (self._acts, self._looks, self._checks)):
            return WAIT, "the eye tracker is still answering"
        self._let_go = True
        return GO, ""

    def trial_begins(self) -> None:
        """The trial's frames begin: no thread of ours is alive but the keeper's, and no other starts
        until they end."""
        if not all(lane.at_rest for lane in (self._acts, self._looks, self._checks)):
            raise RuntimeError("a trial begins with an ask of the eye tracker still out")
        self._in_trial = True
        run, trial, _ = self._place
        self._place = run, trial, True

    def trial_over(self) -> None:
        """The trial's frames have ended; its `apply` is due at the next boundary."""
        self._in_trial = self._let_go = False
        run, trial, during = self._place
        if during:  # What comes now is before the next one.
            self._place = run, None if trial is None else trial + 1, False
        if self.visit is not None:
            self.visit.applied = ""

    # ---- the console ----

    def _called(self, session: str, directory: Path, animal: str = "") -> str:
        """The session by its number, its animal and when the eye tracker was told of it, by its own
        record, read once."""
        if session not in self._names_said:
            since = None
            try:
                with (directory / ROWS).open(encoding="utf-8") as rows:
                    since = float(json.loads(rows.readline())["at"])
                animal = animal or str(json.loads(
                    (directory / "config.json").read_text(encoding="utf-8"))["subject"])
            except (OSError, ValueError, KeyError, TypeError):
                pass
            when = "at a time not known" if since is None else time.strftime(
                "on %Y-%m-%d at %H:%M", time.localtime(since))
            called = f"Session {session} with {animal or 'an animal not known'}, opened {when},"
            if since is None or not animal:
                return called  # Asked again: the file may be there by then.
            self._names_said[session] = called
        return self._names_said[session]

    def standing(self) -> tuple[str, ...]:
        """**Each session that nobody has closed, with its animal and since when**, a sentence each, for a
        sign that stands on the page for as long as it is so, after a restart of ours or a night without
        power too: its behavior lamps come back by themselves whenever the eye box does, without a time
        limit (the PI, 2026-12-25)."""
        visit, here = self.visit, dict(self.waiting())
        if visit is not None:
            here[visit.session] = visit.directory
        said = []
        for session, directory in sorted(here.items()):
            ours = visit is not None and visit.session == session
            if not ours and not (directory / ROWS).exists():
                continue  # Never told to the eye tracker, so none of its lamps is lit for it.
            called = self._called(session, directory, visit.animal if ours else "")
            said.append(f"{called} is open: nobody has ended it. Its behavior lamps can come on by "
                        f"themselves, after a power cut too, until somebody does.")
        for session, one in sorted(self.ended.items()):
            said.append(f"{self._called(session, one.directory)} has "
                        f"ended here, and the eye tracker has not closed it yet. {MAYBE_ON}")
        held = self.seen.state and self.seen.state.session
        if held and held not in here and held not in self.ended:
            said.append(f"The eye tracker holds session {held}, which is not open here. {MAYBE_ON}")
        return tuple(said)

    def frame(self) -> dict:
        """**What the console shows** (`link.EyeTrackerFrame`'s fields). A lamp is "on", "off" or
        "not known", and is not known whenever `state` does not answer."""
        s, visit = self.seen.state, self.visit
        eye, behavior = self.eye_word(), self._word("behavior_lamps_lit")
        unconfirmed = (eye != "off" and self.permission.unproved
                       and self.clock() - self.permission.asked_at >= DARK_SAID_S)
        if eye == "off":
            self._dark_from = None
        video = {True: "on", False: "off", None: "not known"}[s and s.behavior_video_recording]
        doubted = [] if s is None else [
            eye for eye, said in zip(EYES, s.pulses) if said not in SURE]
        ours = visit is not None and visit.phase == "open"
        question = ""
        if visit is not None:
            if visit.phase in ("choose", "closing"):
                question = "choose"
            elif ours and (visit.unknown or visit.memory) and not visit.gone_on:
                question = "head"
            elif self._still_asked:
                question = "still"
        stuck = ours and visit.memory and not visit.gone_on
        said = ""
        if visit is not None and visit.phase == "without" or ours and visit.gone_on:
            said = "Going on without eye tracking."
        elif visit is not None and visit.word == "box_restarting" and (eye, behavior) != ("off", "off"):
            said = NOT_CONFIRMED  # The refusal's own sentence says that all lamps are dark.
        elif visit is not None:
            said = STILL_ASKED if question == "still" else visit.why or (
                "The eye tracker does not know how the head is. Look at the head, and say."
                if question == "head" else "")
        elif self.permission.left is not None:
            said = (f"{STILL_ASKED} The eye lamp may be lit for session {self.permission.left.session}. Look "
                    f"at the head. If it is fixed, resume the session and say so; if not, press The head is "
                    f"released.")
        return {
            "name": str(self.wire.address),
            "answers": s is not None,
            "silent_why": self.silent_why,
            "session": "" if s is None or s.session is None else s.session,
            "phase": "" if visit is None else visit.phase,
            "head": "not known" if s is None or s.head is None else s.head,
            "eye_lamp": eye,
            "level_w_m2": s and s.lamp_w_m2,
            "behavior_lamps": behavior,
            "behavior_video": video,
            "may_be_on": ("not known" in (eye, behavior)
                          or eye == "on" and not (
                              s.session is not None and self.permission.covers(s.session))),
            "pull_plug": (self._dark_from is not None
                          and self.clock() - self._dark_from >= DARK_SAID_S),
            "release_port": self.release_port,
            "changes": self.changes,
            "said": said,
            "question": question,
            "may_fix": (self.may_choose if question == "choose"
                        else question == "still" or self.may_fix and not stuck),
            "may_free": self.may_choose if question == "choose" else not stuck,
            "may_go_without": self.may_go_without,
            "faults": self._faults + (UNCONFIRMED,) * unconfirmed + (
                unasked_said(self.permission.unasked_s),) * self._unasked,
            "standing": self.standing(),
            "close_refused": self._refused_close()[0],
            "may_close_unfinished": self._refused_close()[1],
            "dark_in_s": (None if self.permission.left is None or math.isinf(self.permission.until)
                          else self.permission.time_left()),
            "may_release": (eye != "off" or self.permission.held is not None
                            or self.permission.left is not None
                            or visit is not None and visit.phase in ("opening", "looking")),
            "eyes_back": (ours and visit.memory and visit.gone_on and self.may_fix
                          and s is not None and "box_memory" not in s.codes),
            "must_check": visit is not None and visit.phase == "choose" and not visit.checked,
            "check": self.check,
            "check_why": self.check_why,
            "check_s": self.clock() - self._check_from if self.check == "running" else None,
            "waited_s": (None if self._waiting_from is None
                         else self.clock() - self._waiting_from),
            "doubted": tuple(doubted),
            "not_looked_for": self.not_looked_for(),
            "warnings": () if s is None else s.warnings,
            "warning_codes": () if s is None else s.codes,
        }


def _passed(answer: dict) -> tuple[bool | None, list[str]]:
    """**What a `check`'s answer says**: passed, or `None` for *not yet*, which `null`, a missing word
    and an eye still without one are; and the eyes whose own check failed."""
    eyes = answer.get("eyes")
    eyes = eyes if isinstance(eyes, dict) else {}
    each = {eye: eyes[eye].get("passed") for eye in EYES if isinstance(eyes.get(eye), dict)}
    bad = [eye for eye, passed in each.items() if passed is False]
    passed = answer.get("passed")
    if passed is False:
        return False, bad
    if passed is not True or any(one is None for one in each.values()):
        return None, bad
    return all(one is True for one in each.values()), bad


@dataclass
class Back:
    """**What a session's own rows say of it**, for one taken up again: the head last sent and not
    refused, `None` where they do not say; whether it was opened without eyes, whether the box had no
    memory and whether a person went on all the same; and whether the head was released since."""

    sent: str | None = None
    without: bool = False
    memory: bool = False
    gone_on: bool = False
    released: bool = False


def read_back(path: Path) -> Back:
    """`Back` from `path`. **Whether a lamp may be lit is not here**, but `eyelamp.Permission`'s. A
    file that is missing or cannot be read says nothing, so the session is closed there and a person
    chooses again."""
    back, before = Back(), None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return back
    for line in lines:
        try:
            row = json.loads(line)
            what, command = row["what"], row.get("command")
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # A torn last line: a crash's.
        if what == "asked" and command == "open":
            before = None
            back = Back(row.get("head"), row.get("without_eyes") is True)
        elif what == "asked" and command == "head":
            before, back.sent, back.released = back.sent, row.get("head"), row.get("head") == FREE
        elif what == "eye_lamp" and row.get("why") in RELEASES and back.sent is not None:
            before = back.sent = FREE
            back.released = True
        elif what == "answered" and command in ("open", "head"):
            if row.get("answer") == "refused" and row.get("refused") not in UNSETTLED:
                if back.sent == FIXED:
                    back.sent = before
                if command == "head" and row.get("refused") == "box_memory":
                    back.memory, back.gone_on = True, False
            elif row.get("answer") == "yes" and command == "head":
                back.memory = back.gone_on = False
        elif what == "eyes" and row.get("chosen") and row.get("why") == "box_memory":
            back.gone_on = back.memory
        elif what == "mismatch":
            back = Back()
    return back
