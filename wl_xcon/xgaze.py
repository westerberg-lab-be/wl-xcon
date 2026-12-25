"""**The eye tracker's session, from our side** (XC-958; the contract with wl-xgaze, its part 7,
agreed 2026-12-25): opening and closing it, saying whether the animal's head is fixed, going on
without eyes, and holding a trial back while an eye cannot be trusted. **Welfare-relevant: a head
said "fixed" is what alone may light an infrared lamp at the animal's eye.** The PI reviews it, as
built, before any animal.

The rules this module holds, each with a test in `tests/test_xgaze.py`:

1. **What lights a lamp is sent once, at once, never queued and never repeated** (7.3 point 7):
   `open`, `head` "fixed", `behavior_lamps`, `lamp` above 0. An answer that does not come is looked
   for in `state`; the act itself is not sent again but by a person who chooses again.
2. **What darkens them is repeated until it is answered**: `head` "free" and `close`.
3. **"fixed" is sent only for a person's own act just made**, and only once that act is on the disk.
   Nothing here remembers a head and says it again.
4. **`state` is compared with the head last sent** (7.2a): the opposite, a missing or an unreadable
   one closes the session there and a person chooses again; "unknown" asks a person.
5. **No trial that reads the eyes starts** until each eye it uses is "known" or "unmatched" in a
   `state` that answered; no time-out of ours starts one (7.4).
6. **Nothing is sent, waited for or heard in a trial.** Every ask is made by the session's own
   thread between trials (`Tracker.turn`), carried by a thread that ends with its answer (`Lane`), and
   a trial is let go only with every such thread ended (`before_trial`, `trial_begins`).
7. **What is not known is never shown as off.**

**The wire is not built**: wl-xgaze's commands wait for its plan's Tasks 15 to 19, so only the
stand-in (`xgazesim.Simulated`) answers, and an address is refused (`named`). On a rig that names
no tracker every command is refused, saying so (`NOT_NAMED`). The live sample's reader and each eye's `pulse_mark` are not
here either: until they are, `state`'s `pulses` decides whether a trial starts and nothing marks a
trial's own samples (XC-971).

Standard library only.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .actor import Actor, to_map_or_none

#: The record of it all, in the session's `xcon` folder, one JSON row a line.
ROWS = "eye_tracker.jsonl"
#: The tracker's own folder in the session's.
FOLDER = "xeyes"
EYES = ("left", "right")
#: The words a head is sent as. Anything that is not head-fixed is free (7.1 point 3).
FIXED, FREE = "fixed", "free"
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
#: How long after an unanswered "free" or `close` it is sent again.
REPEAT_S = 1.0
#: How often a tracker that does not answer is asked, before a trial that uses no eye.
SILENT_LOOK_S = 30.0

#: **What each refusal says** where the tracker's own sentence does not come with it (7.2).
REFUSALS = {
    "session_open": "A session is open already. Close it first, or join it.",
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
                 "ended and the lamps are dark. Look at the head, choose, and try again.",
    "too_old": "The request waited too long to be safe. Look at the head again, and choose again.",
    "no_lamp_level": "There is no measured voltage for this lamp level. Choose another level in "
                     "setup, or call whoever keeps the light meter.",
    "not_watched": "The tracker was started without the program that watches it, so no lamp may be "
                   "lit. Start it with xgaze-run.",
    "box_silent": "The eye box does not answer. The lamps may still be on: keep the animal out, and "
                  "check the box's fiber and power.",
    "box_refused": "The eye box refused to open the session. Try once more, then call for help.",
    "box_memory": "The eye box cannot store the confirmation, so the lamps stay dark. Go on without "
                  "eye tracking, or end the session and restart the box.",
    "tracker_starting": "The eye tracker is being started. Wait a few seconds and try again.",
    "tracker_stopped": 'The eye tracker is stopped. Press "start the tracker again".',
    "busy": "The eye tracker has too much to answer. Try again.",
    "bad_request": "This console sent something the tracker cannot read. This is a fault of the "
                   "programs: call for help.",
    "not_known": "The eye tracker did not answer in time, or stopped before it did. The session may "
                 "be open all the same: the console looks.",
}
#: The refusals after which the session may be open all the same, so `state` is asked first.
UNSETTLED = ("not_known", "session_open")
MAYBE_ON = "The lamps may still be on."
IN_TRIAL = "a trial is about to run, and nothing is sent to the eye tracker in one; press again"


class NoAnswer(Exception):
    """No answer came, so whether the tracker acted is not known; `why` in plain words."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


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
    word = answer.get("refused")
    if word is None:
        return None
    word = word if isinstance(word, str) else repr(word)[:80]
    why = answer.get("why")
    if word == "box_memory" or not isinstance(why, str) or not why.strip():
        why = REFUSALS.get(word, f"The eye tracker refused ({word}), and did not say why.")
    return word, why


# ---- what the tracker says of itself ---------------------------------------------------------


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
        real = (isinstance(level, (int, float)) and not isinstance(level, bool)
                and math.isfinite(level))
        pulses = answer.get("pulses")
        pulses = pulses if isinstance(pulses, dict) else {}
        said = answer.get("warnings")
        codes = answer.get("warning_codes")
        said = [str(text) for text in said] if isinstance(said, list) else []
        codes = [code if isinstance(code, str) else "" for code in codes] if isinstance(
            codes, list) else []
        # The two lists are parallel; one short of the other leaves a text with no code.
        codes = (codes + [""] * len(said))[:len(said)]
        reason = answer.get("reason")
        return cls(
            session, recording,
            head if head in (FIXED, FREE, "unknown", "no animal") else None,
            _bool(answer.get("without_eyes")), _bool(answer.get("eye_lamp_on")),
            float(level) if real else None, _bool(answer.get("behavior_lamps_lit")),
            _bool(answer.get("behavior_video_recording")),
            tuple(word if isinstance(word, str) else None
                  for word in (pulses.get(eye) for eye in EYES)),
            tuple(said), tuple(codes), reason if isinstance(reason, str) else "")


# ---- one ask at a time, on a thread of its own -------------------------------------------------


class _Ask:
    __slots__ = ("command", "fields", "dropped", "ended", "answer", "why", "thread")

    def __init__(self, command: str, fields: dict):
        self.command, self.fields = command, fields
        self.dropped, self.ended = threading.Event(), False
        self.answer: dict | None = None
        self.why = ""


class Lane:
    """**One ask at a time**, carried by a thread that ends with its answer. **It holds no queue**:
    an ask while one is out raises. The session's thread hands one over (`send`) and picks its answer
    up (`take`); it never waits for one here. `drop` lets go of the ask that is out: its answer is
    never read, and the wire is told to end it, so its thread ends too (`at_rest`)."""

    def __init__(self, wire, heard: threading.Event):
        self._wire, self._heard = wire, heard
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

    def send(self, command: str, fields: dict, reply_s: float | None) -> None:
        if self._out is not None:
            raise RuntimeError(f"{command} while {self._out.command} is out: nothing is queued")
        ask = _Ask(command, dict(fields))

        def carry() -> None:
            try:
                answer = self._wire.ask(command, ask.fields, reply_s, ask.dropped)
                if isinstance(answer, dict):
                    ask.answer = answer
                else:
                    ask.why = "its answer could not be read"
            except NoAnswer as none:
                ask.why = none.why
            except Exception as broken:  # noqa: BLE001 -- it may have acted: no answer, said
                ask.why = f"{type(broken).__name__}: {broken}"[:200]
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
    #: Whether a "fixed" may be said while it is open: it was opened fixed and not released since.
    was_fixed: bool = False
    #: Whether `open` was sent with `without_eyes`.
    without: bool = False
    #: "free" said by a person and not answered yet; when it was last sent.
    free_due: bool = False
    #: The feed has said that "free" was not answered, so it is said once and not at each try.
    free_told: bool = False
    #: The refusal, or the reason, a person is shown.
    word: str = ""
    why: str = ""
    #: Whether an `open` was refused, or was not taken, so going on without eyes is offered (7.2b).
    settled: bool = False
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


@dataclass
class _Close:
    """A session to close there, repeated until it is answered. `over`: ours has ended."""

    session: str
    recording: int | None
    directory: Path
    over: bool
    tried: bool = False

    @property
    def settled(self) -> bool:
        """**Its files are being handed over, so no row is added to them**: an ended session's record
        holds its first `close` and its answer, or that none came; the later tries are on the feed."""
        return self.over and self.tried


GO, WAIT, PAUSE = "go", "wait", "pause"


class Tracker:
    """**The eye tracker, for the life of `wlx taskd`**, and the session of ours it is told of
    (`visit`). Every method is the session thread's own; each returns at once.

    `wall` stamps the record, `clock` paces the asks, `ended_here(session)` is the `xcon` folder of a
    session that has ended on this rig, or `None`: one the tracker still holds is then closed."""

    def __init__(self, wire, *, wall: Callable[[], float],
                 clock: Callable[[], float] = time.monotonic,
                 ended_here: Callable[[str], Path | None] = lambda session: None,
                 state_s: float = STATE_S, reply_s: float = REPLY_S):
        self.wire, self.wall, self.clock = wire, wall, clock
        self.ended_here = ended_here
        self.state_s, self.reply_s = state_s, reply_s
        self._heard = threading.Event()
        self._acts, self._looks, self._checks = (Lane(wire, self._heard) for _ in range(3))
        self.visit: Visit | None = None
        self.closes: list[_Close] = []
        #: The last `state`, or `None` where the last ask of it had no answer; and why.
        self.state: State | None = None
        self.silent_why = "it has not been asked yet"
        self._looked_at = -math.inf
        self._repeat_at = -math.inf
        #: The count check before a session: "", "running", "passed", "failed", "stopped".
        self.check = ""
        self.check_why = ""
        self._check_from = 0.0
        self._check_row: dict | None = None
        #: Since when a trial waits for an eye, on `clock`.
        self._waiting_from: float | None = None
        #: A trial has been let go, so nothing is sent until it is over.
        self._let_go = False
        self._in_trial = False
        self._said: deque = deque(maxlen=50)
        #: Whether a tracker that does not answer is asked at its usual pace: not at a trial's
        #: boundary where no eye is used, which it would hold up each time.
        self._patient = True
        self._last: dict = {}
        self._place: tuple = (None, None)
        self._unwritten = False

    # ---- the record and the feed ----

    def _say(self, kind: str, said: str, by: Actor | None = None) -> None:
        self._said.append((kind, by, said))

    def heard(self) -> list:
        """What there is to say on the changes feed since the last call: `(kind, by, sentence)`."""
        said = list(self._said)
        self._said.clear()
        return said

    def _row(self, what: str, *, directory: Path | None = None, by: Actor | None = None,
             **fields) -> bool:
        """One row of the session's `ROWS`; whether it is on the disk. **None after its `DONE`**,
        which names every file as it is."""
        if directory is None:
            if self.visit is None:
                return False
            directory = self.visit.directory
        if (directory / "DONE").exists():
            return False
        run, trial = self._place
        row = {"at": self.wall(), "what": what, "run": run, "trial": trial,
               "by": to_map_or_none(by), **fields}
        try:
            with (directory / ROWS).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, sort_keys=True) + "\n")
        except OSError as failed:
            if not self._unwritten:
                self._say("warning", f"the eye tracker's record ({ROWS}) could not be written "
                                     f"({type(failed).__name__}: {failed})")
            self._unwritten = True
            return False
        self._unwritten = False
        return True

    def _changed(self, what: str, **fields) -> None:
        """A row, only where it says another thing than the last of its kind."""
        if self._last.get(what) != fields:
            self._last[what] = fields
            self._row(what, **fields)

    # ---- sending ----

    def _act(self, command: str, fields: dict, reply_s: float | None = None) -> None:
        """**The one place an act leaves from.** A `state` out meanwhile is from before it, so it is
        let go **and asked again as soon as the act is answered**: an `apply` goes at every boundary,
        and would otherwise let go each `state` that fell due in the trial before, so that a run of
        long trials never heard one. None is sent in a trial."""
        if self._in_trial or self._let_go:
            raise RuntimeError(f"{command} in a trial: nothing is sent to the eye tracker in one")
        if self._looks.out is not None:
            self._looks.drop()
            self._looked_at = -math.inf
        self._acts.send(command, fields, self.reply_s if reply_s is None else reply_s)

    def _names(self) -> dict:
        return {"session": self.visit.session, "recording": self.visit.recording}

    def _asked(self, command: str, by: Actor | None = None, **fields) -> bool:
        return self._row("asked", by=by, command=command, **fields)

    def _send_open(self, head: str, by: Actor, *, without: bool) -> None:
        """**An `open`, sent once** (7.1 point 4), written down before it goes: one that could not
        be written is not sent, since it may light a lamp nobody could later account for."""
        visit = self.visit
        visit.said, visit.word, visit.why = head, "", ""
        fields = {"session": visit.session, "animal": visit.animal, "who": by.name,
                  "folder": str(visit.directory.parent / FOLDER), "head": head}
        if without:
            fields["without_eyes"] = True
        if not self._asked("open", by, head=head, without_eyes=without):
            visit.phase, visit.word = "choose", "not_written"
            visit.why = ("The choice could not be written to the session's record, so nothing was "
                         "sent and no lamp was lit. Make room on the disk, then choose again.")
            return
        visit.sent, visit.without, visit.was_fixed = head, without, head == FIXED
        visit.phase, visit.recording, visit.unknown = "opening", None, False
        visit.free_due = False
        self._act("open", fields)

    # ---- what a person does ----

    def open(self, session: str, directory: Path, animal: str, head: str, by: Actor) -> None:
        """**Our own session has opened, on this head** (7.1): the form's choice is the
        confirmation, and it goes at once. It does not go while the count check has not passed (7.4
        point 6) or the session before is still being closed there: a person then chooses again."""
        self._last, self._waiting_from = {}, None
        self.between_runs()
        self.visit = visit = Visit(session, Path(directory), animal, said=head)
        self._head_said(head, by, "form")
        if self._check_row is not None:
            self._row("check", **self._check_row)
        visit.checked = self.check == "passed"
        if self.closes:
            visit.phase, visit.settled = "choose", True
            visit.word, visit.why = "closing", REFUSALS["closing"]
        elif not visit.checked:
            visit.phase, visit.word, visit.settled = "choose", "count_check", True
            visit.why = {
                "running": "The eye cameras' count check had not ended as the session opened. Wait "
                           "for it, then choose again.",
                "": "The eye cameras' count check has not been run. Run it, then choose again.",
            }.get(self.check, self.check_why)
        else:
            self._send_open(head, by, without=False)
        if visit.checked:
            self.check = ""  # A pass is one session's: the next runs its own.
        if self.check != "running":
            self._check_row = None

    def _head_said(self, head: str, by: Actor, how: str) -> bool:
        return self._row("head", by=by, head=head, how=how)

    def say_head(self, head: str, by: Actor) -> str | None:
        """**A person says how the head is**: chosen again after a refusal, from empty (7.2), or in
        an open session whose head `state` calls unknown (7.2a, 7.3 point 4). Why it is not sent, or
        `None`."""
        visit = self.visit
        if visit is None:
            return "no session is open with the eye tracker, so no head is said"
        if self._busy_trial:
            return IN_TRIAL
        if head not in (FIXED, FREE):
            return "the head is fixed or free"
        if visit.phase == "choose":
            if not self.may_choose:
                return visit.why or "the eye tracker cannot open the session yet"
            if self._acts.out is not None:
                return "the eye tracker is still answering; choose again in a moment"
            self._head_said(head, by, "chosen again")
            self._send_open(head, by, without=False)
            return None
        if visit.phase != "open" or not (visit.unknown or visit.memory):
            return "the eye tracker is not asking how the head is"
        if visit.memory and not visit.gone_on:
            return REFUSALS["box_memory"]
        if head == FIXED and not self.may_fix:
            return ("this session was opened with a free head, or its head was released; a head "
                    "fixed since needs the session ended and a new one opened")
        if head == FREE:
            self._free(by, "the head was asked for")
            return None
        if self._acts.out is not None:
            return "the eye tracker is still answering; choose again in a moment"
        if not self._head_said(head, by, "the head was asked for") or not self._asked(
                "head", by, head=FIXED, confirmed=True):
            return ("the answer could not be written to the session's record, so nothing was sent "
                    "and no lamp was lit")
        visit.before, visit.sent = visit.sent, FIXED
        self._act("head", {**self._names(), "head": FIXED, "confirmed": True, "who": by.name})
        return None

    def released(self, by: Actor) -> str | None:
        """**"The head is released"** (7.3 point 3), a person's act: "free", ahead of whatever is
        out but an `open` or a `close`, and again until it is answered."""
        if self.visit is None:
            return "no session is open with the eye tracker, so there is no lamp to darken"
        self._free(by, "released")
        return None

    def _free(self, by: Actor, how: str) -> None:
        """"free" owed. Never held back by a disk that cannot be written."""
        visit = self.visit
        self._head_said(FREE, by, how)
        visit.was_fixed = False
        if visit.phase in ("choose", "without", "closing"):
            # Nothing of ours is open there, or it is being closed: no lamp to darken by a head.
            return
        visit.before = visit.sent = FREE
        visit.free_due, visit.free_told, self._free_by = True, False, by
        self._repeat_at = -math.inf
        if self._acts.out not in ("open", "close", None):
            self._acts.drop()
            if visit.applied == "out":
                visit.applied = ""
        self._repeat()

    def without_eyes(self, by: Actor) -> str | None:
        """**A person goes on without eye tracking** (7.2b), offered only where `may_go_without`.
        With no session of ours there, `open` goes once more, `without_eyes`; after `session_open`,
        and in an open session whose box has no memory, nothing is sent."""
        visit = self.visit
        if visit is None or not self.may_go_without:
            return "going on without eye tracking is offered only after the eye tracker refused"
        if self._busy_trial:
            return IN_TRIAL
        if self._acts.out is not None and not self.closes:
            return "the eye tracker is still answering; choose again in a moment"
        if visit.phase == "open":
            visit.gone_on = True
            self._eyes()
            self._row("eyes", by=by, looked_for=False, why="box_memory", chosen=True)
            return None
        self._row("eyes", by=by, looked_for=False, why=visit.word, chosen=True)
        if visit.word == "session_open" or self.closes or visit.said is None:
            # Another session is held there: nothing is sent (7.2b).
            visit.phase, visit.without = "without", True
            return None
        if self.check == "running":
            self.stop_check(by)
        self._send_open(visit.said, by, without=True)
        return None

    def start_check(self, by: Actor) -> str | None:
        """**The count check before a session** (7.4 point 6): only with nothing open there."""
        if self.visit is not None and self.visit.phase != "choose":
            return "the eye cameras are checked before a session, and one is open"
        if self._busy_trial:
            return IN_TRIAL
        if self._checks.out is not None:
            return None
        self.check, self.check_why, self._check_from = "running", "", self.clock()
        self._check_row = None
        # No limit of ours: it is waited for as long as `state` answers (`_hear_look`).
        self._checks.send("check", {"what": "triggers"}, None)
        return None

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
        """**`restart`**: the tracker's program started again, a person's choice."""
        return self._person("restart", by)

    def _person(self, command: str, by: Actor, **fields) -> str | None:
        if self._busy_trial:
            return IN_TRIAL
        if self._acts.out is not None or self.closes and command != "restart":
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

    def lamp(self, w_m2: float, by: Actor) -> None:
        """**`lamp`**, setup's: above 0 only as a person chose a level, sent once. No page asks for
        it yet (XC-972)."""
        self._act("lamp", {"w_m2": w_m2, "who": by.name})

    def behavior_lamps(self, on: bool, by: Actor) -> None:
        """**`behavior_lamps`**, sent once. No page asks for it yet (XC-972)."""
        self._act("behavior_lamps", {"on": on, "who": by.name})

    # ---- our own session's other ends ----

    def resume(self, session: str, directory: Path, animal: str) -> None:
        """**A session taken up again after a restart of ours joins the one held there** (7.1 point
        5): no `open`, no lamp changed. The head last sent is read from our own record."""
        self._last, self._waiting_from = {}, None
        self.visit = visit = Visit(session, Path(directory), animal)
        visit.sent, visit.without, visit.memory = read_back(Path(directory) / ROWS)
        visit.was_fixed, visit.resumed = visit.sent == FIXED, True
        visit.said, visit.checked = visit.sent, visit.sent is not None
        visit.gone_on = visit.memory
        self._row("joining", head=visit.sent, without_eyes=visit.without)
        self._looked_at = -math.inf

    def close(self, session: str, directory: Path) -> None:
        """**Our session has ended**: `close`, repeated until it is answered (7.3 point 2)."""
        recording = None
        if self.visit is not None and self.visit.session == session:
            recording = self.visit.recording
            self.visit = None
        self.closes = [one for one in self.closes if one.session != session]
        self.closes.append(_Close(session, recording, Path(directory), over=True))
        self._waiting_from, self._repeat_at = None, -math.inf
        self._let_go = self._in_trial = False
        self._patient = True
        if self._acts.out not in ("open", "close"):
            self._acts.drop()
        self._repeat()

    def holds_files(self) -> bool:
        """Whether an ended session's first `close` is still out, so its files are not handed over
        before its answer, or its silence, is written: bounded by the time an answer is waited for."""
        return any(one.over and not one.tried for one in self.closes)

    # ---- a pass, between trials ----

    def between_runs(self) -> None:
        """No run goes on, so the rows of a person's act name none."""
        self._place = (None, None)

    def turn(self, run: int | None = None, trial: int | None = None, *,
             between_runs: bool = True) -> None:
        """**One pass**: what was answered since the last is taken, and what is due is sent. Called
        between trials and nowhere else; nothing here waits."""
        self._place = (run, trial)
        if between_runs:
            self._let_go = self._in_trial = False
            self._patient = True
        if self._busy_trial:
            return
        self._hear_act()
        self._hear_check()
        self._hear_look()
        self._repeat()
        self._look()

    @property
    def _busy_trial(self) -> bool:
        return self._let_go or self._in_trial

    def within(self, most: float) -> float:
        """How long the caller may wait before the next pass, at most `most`: a tenth of a second
        while an answer is awaited, else until the next `state` is due."""
        if self._acts.out is not None or self._looks.out is not None:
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
        if self._looks.out is not None or self._acts.out is not None:
            return
        if self.clock() - self._looked_at < self._look_every():
            return
        self._looked_at = self.clock()
        self._looks.send("state", {}, self.state_s)

    def _repeat(self) -> None:
        """**What darkens, sent again until it is answered**: a `close` first, then "free"."""
        every, reply_s = (REPEAT_S, self.reply_s) if self._patient else (
            SILENT_LOOK_S, self.state_s)
        if (self._busy_trial or self._acts.out is not None
                or self.clock() - self._repeat_at < every):
            return
        if self.closes:
            one = self.closes[0]
            if one.recording is None:
                return  # `state` says its number first (`_judge_close`).
            self._repeat_at = self.clock()
            if not one.settled:
                self._row("asked", directory=one.directory, command="close", over=one.over)
            self._act("close", {"session": one.session, "recording": one.recording,
                                "over": one.over}, reply_s)
        elif (self.visit is not None and self.visit.free_due and self.visit.phase == "open"
              and self.visit.recording is not None):
            self._repeat_at = self.clock()
            self._asked("head", self._free_by, head=FREE)
            self._act("head", {**self._names(), "head": FREE, "who": self._free_by.name}, reply_s)

    # ---- answers ----

    def _hear_act(self) -> None:
        ask = self._acts.take()
        if ask is None:
            return
        refused = None if ask.answer is None else refusal(ask.answer)
        how = "none" if ask.answer is None else "refused" if refused else "yes"
        if ask.command != "apply" and not (
                ask.command == "close" and self.closes and self.closes[0].settled):
            directory = self.closes[0].directory if ask.command == "close" and self.closes else None
            self._row("answered", directory=directory, command=ask.command, answer=how,
                      refused=refused[0] if refused else None,
                      why=refused[1] if refused else ask.why or ask.answer.get("why"),
                      recording=None if ask.answer is None else ask.answer.get("recording"),
                      session_is=None if ask.answer is None else ask.answer.get("session_is"))
        if ask.command != "apply":
            # Whatever it did, the next `state` is asked now, and is from after it.
            self._looked_at = -math.inf
        if ask.command == "close":
            self._closed(ask, refused)
        elif self.visit is None:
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

    def _opened(self, ask: _Ask, refused) -> None:
        """An `open`'s answer. **Only a settled refusal is taken from it**; whether it is open, its
        number and its head are `state`'s to say, whatever the answer was."""
        visit = self.visit
        if refused is None or refused[0] in UNSETTLED:
            visit.phase = "looking"
            visit.word, visit.why = refused or (
                ("not_known", REFUSALS["not_known"]) if ask.answer is None else ("", ""))
            return
        self._not_open(*refused)

    def _not_open(self, word: str, why: str, settled: bool = True) -> None:
        visit = self.visit
        visit.word, visit.why, visit.unknown = word, why, False
        if word == "count_check":
            visit.checked = False
        visit.settled = visit.settled or settled
        visit.recording = None
        # An open without eyes that is refused too: on without lamps, and never a third (7.2b).
        visit.phase = "without" if visit.without else "choose"
        self._say("warning", f"the eye tracker did not open the session: {why}")

    def _head_answered(self, ask: _Ask, refused) -> None:
        visit = self.visit
        visit.look_again = True
        if ask.fields["head"] == FREE:
            if ask.answer is not None and refused is None:
                visit.free_due = False
                self._say("note", "the eye tracker has the head as free: the eye lamp is dark")
            elif not visit.free_told:
                visit.free_told = True
                self._say("warning", f"the eye tracker has not said that it darkened the lamps "
                                     f"({refused[1] if refused else ask.why}); it is told again. "
                                     f"{MAYBE_ON}")
            return
        if refused is None:
            if ask.answer is not None:
                visit.word = visit.why = ""
                visit.memory = visit.gone_on = visit.unknown = False
            return
        # Refused: what was sent before it is what counts as sent and taken.
        visit.sent = visit.before
        visit.word, visit.why = refused
        if refused[0] == "box_memory":
            visit.memory, visit.gone_on = True, False
        self._say("warning", refused[1])

    def _closed(self, ask: _Ask, refused) -> None:
        one = self.closes[0]
        told, one.tried = one.tried, True
        if ask.answer is None or refused is not None:
            if told:
                return
            self._say("warning", f"the eye tracker has not said that it closed session "
                                 f"{one.session} ({refused[1] if refused else ask.why}); it is told "
                                 f"again. {MAYBE_ON}")
            return
        if ask.answer.get("session_is") == "not known":
            # Not under that number: `state` says whether it is held under another.
            one.recording = None
            return
        why = ask.answer.get("why")
        if isinstance(why, str) and why.strip():
            self._say("warning", why)
        self._close_done(one)

    def _close_done(self, one: _Close, held: bool = True) -> None:
        self.closes.remove(one)
        if held or one.tried:
            self._say("note", f"the eye tracker has closed session {one.session}" if held else
                      f"the eye tracker does not hold session {one.session}, so none of its lamps "
                      f"are lit for it")
        if self.visit is not None and self.visit.phase == "closing":
            self.visit.phase, self.visit.recording = "choose", None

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
        if ask.answer is not None and refused is None and ask.answer.get("passed") is True:
            self._checked("passed", "")
            return
        why = refused[1] if refused else (ask.answer or {}).get("why") or (
            ask.why and f"The eye cameras' count check had no answer ({ask.why}).")
        self._checked("failed", why if isinstance(why, str) and why else REFUSALS["count_check"])

    def _hear_look(self) -> None:
        ask = self._looks.take()
        if ask is None:
            return
        # The next is due from this answer, never from its asking: an answer slower than the pace would
        # otherwise have the next one out at once, and no trial would ever be let go.
        self._looked_at = self.clock()
        read = None if ask.answer is None or refusal(ask.answer) else State.read(ask.answer)
        if read is None:
            refused = None if ask.answer is None else refusal(ask.answer)
            self.silent_why = refused[1] if refused else ask.why or "its answer could not be read"
            self.state = None
            if self.check == "running":
                self._checks.drop()
                self._checked("failed", "The eye tracker stopped answering during the eye cameras' "
                                        "count check, so it counts as failed.")
        else:
            self.state, self.silent_why = read, ""
        if self.visit is not None:
            self.visit.look_again = False
            self._state_rows()
        self._judge_close()
        if self.state is not None and self.visit is not None:
            self._judge()

    def _state_rows(self) -> None:
        """What `state` says, a row at each change; with no answer, every word of it not known."""
        s = self.state
        self._changed("lamps", eye_lamp_on=s and s.eye_lamp_on, lamp_w_m2=s and s.lamp_w_m2,
                      behavior_lamps_lit=s and s.behavior_lamps_lit,
                      behavior_video_recording=s and s.behavior_video_recording,
                      head=s and s.head, answered=s is not None)
        self._changed("pulses", left=s and s.pulses[0], right=s and s.pulses[1])
        if s is not None:
            self._changed("warnings", warnings=list(s.warnings), warning_codes=list(s.codes))

    def _judge_close(self) -> None:
        """What `state` says of a session to close; and one that ended on this rig and is held there
        still, its `close` lost with a restart of ours, is closed."""
        s = self.state
        if self.closes:
            one = self.closes[0]
            if s is None:
                if not one.tried:
                    one.tried = True
                    self._row("answered", directory=one.directory, command="close", answer="none",
                              why=self.silent_why)
            elif one.recording is None and self._acts.out is None:
                if s.session == one.session:
                    one.recording = s.recording
                else:
                    self._close_done(one, held=False)
        elif s is not None and s.session is not None and self.visit is None:
            directory = self.ended_here(s.session)
            if directory is not None:
                self.closes.append(_Close(s.session, s.recording, directory, over=True, tried=True))

    def _judge(self) -> None:
        """**`state` compared with what was sent last** (7.2a)."""
        s, visit = self.state, self.visit
        if visit.phase in ("opening", "closing"):
            return
        if s.session != visit.session:
            if visit.phase in ("choose", "without"):
                return
            other = s.session is not None
            fresh = visit.phase == "looking" and not visit.resumed
            why = (f"The eye tracker holds another session, {s.session}. Close it there first."
                   if other else
                   "The eye tracker did not open the session. Look at the head, and choose again."
                   if fresh else
                   "The eye tracker does not hold this session any more. Look at the head, and "
                   "choose again.")
            self._not_open("session_open" if other else visit.word or "not_known", why,
                           settled=fresh)
            return
        visit.recording = s.recording
        if visit.free_due:
            visit.phase = "open"  # "free" is on its way: what is held is not yet what was said.
            return
        if visit.phase == "without" and visit.sent is None:
            return
        if s.head == "unknown" and (not visit.without or s.without_eyes is True):
            visit.phase = "open"
            if not visit.unknown and not visit.memory:
                self._say("warning", "the eye tracker does not know how the head is; the eye lamp "
                                     "is dark until a person says")
            visit.unknown = True
            self._eyes()
            return
        if s.head == visit.sent and (s.without_eyes is True) == visit.without:
            if visit.phase != "open":
                visit.phase, visit.word, visit.why = "open", "", ""
            visit.unknown = False
            self._eyes()
            return
        self._row("mismatch", said=visit.sent, held=s.head, without_eyes=visit.without,
                  held_without_eyes=s.without_eyes)
        visit.phase, visit.sent, visit.unknown = "closing", None, False
        visit.word, visit.settled = "mismatch", False
        visit.without = visit.memory = visit.gone_on = False
        visit.why = ("The eye tracker held the head as another than was last said, so it is being "
                     "closed there. Look at the head, and choose again.")
        self._say("warning", visit.why)
        self.closes.append(_Close(visit.session, s.recording, visit.directory, over=False))
        self._repeat_at = -math.inf
        self._repeat()

    def _eyes(self) -> None:
        """A row as the eyes begin, or cease, to be looked for."""
        why = self.not_looked_for()
        self._changed("eyes", looked_for=not why, why=why or None)

    # ---- what may go on ----

    @property
    def may_choose(self) -> bool:
        """Whether the head may be chosen again, and `open` sent once more."""
        visit = self.visit
        return (visit is not None and visit.phase == "choose" and visit.word != "box_memory"
                and not self.closes and self.check != "running" and visit.checked)

    @property
    def may_fix(self) -> bool:
        """Whether "fixed" may be said in the open session (7.1 point 7, 7.2b)."""
        visit = self.visit
        return visit is not None and (visit.was_fixed or visit.without)

    @property
    def may_go_without(self) -> bool:
        """**Going on without eye tracking, where 7.2b allows it and only there**: after a settled
        refusal, never after one without eyes; or in an open session whose box has no memory."""
        visit = self.visit
        if visit is None:
            return False
        if visit.phase == "open":
            return visit.memory and not visit.gone_on
        return visit.phase == "choose" and visit.settled and not visit.without

    def not_looked_for(self) -> str:
        """**Why the eyes are not looked for in this session**, or "" where they are (7.5, 7.2b)."""
        visit = self.visit
        if visit is None:
            return ""
        if visit.without or visit.phase == "without":
            return "a person went on without eye tracking"
        if visit.memory:
            return "the eye box cannot store the confirmation, so the lamps are dark"
        if visit.sent == FREE:
            return "the head is free, so the eye lamp stays dark"
        return ""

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
        if visit.phase in ("choose", "closing"):
            return f"the eye tracker waits for a person's choice: {visit.why}"
        if visit.unknown and not visit.gone_on or visit.memory and not visit.gone_on:
            return ("the eye tracker does not know how the head is, and a person must say"
                    + (f": {visit.why}" if visit.why else ""))
        if reads_eyes:
            if visit.free_due:
                return "the head was released, so no task that reads the eyes runs"
            why = self.not_looked_for()
            if why:
                return f"this task reads the eyes, and they are not looked for: {why}"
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
        """The trial let go, with no thread of ours alive; until one has ended, it waits."""
        if not all(lane.at_rest for lane in (self._acts, self._looks, self._checks)):
            return WAIT, "the eye tracker is still answering"
        self._let_go = True
        return GO, ""

    def trial_begins(self) -> None:
        """The trial's frames begin: no thread of ours is alive, and none starts until they end."""
        if not all(lane.at_rest for lane in (self._acts, self._looks, self._checks)):
            raise RuntimeError("a trial begins with an ask of the eye tracker still out")
        self._in_trial = True

    def trial_over(self) -> None:
        """The trial's frames have ended; its `apply` is due at the next boundary."""
        self._in_trial = self._let_go = False
        if self.visit is not None:
            self.visit.applied = ""

    # ---- the console ----

    def frame(self) -> dict:
        """**What the console shows** (`link.EyeTrackerFrame`'s fields). A lamp is "on", "off" or
        "not known", and is not known whenever `state` does not answer."""
        s, visit = self.state, self.visit
        word = {True: "on", False: "off", None: "not known"}
        doubted = [] if s is None else [
            eye for eye, said in zip(EYES, s.pulses) if said not in SURE]
        ours = visit is not None and visit.phase == "open"
        in_doubt = bool(self.closes) or visit is not None and (
            visit.free_due or visit.phase == "looking" or s is None)
        question = ""
        if visit is not None:
            if visit.phase in ("choose", "closing"):
                question = "choose"
            elif ours and (visit.unknown or visit.memory) and not visit.gone_on:
                question = "head"
        stuck = ours and visit.memory and not visit.gone_on
        said = ""
        if visit is not None and visit.phase == "without" or ours and visit.gone_on:
            said = "Going on without eye tracking" + (
                ", and without lamps." if visit.phase == "without" else ".")
        elif visit is not None:
            said = visit.why or ("The eye tracker does not know how the head is. Look at the head, "
                                 "and say." if question == "head" else "")
        return {
            "name": str(self.wire.address),
            "answers": s is not None,
            "silent_why": self.silent_why,
            "session": "" if s is None or s.session is None else s.session,
            "phase": "" if visit is None else visit.phase,
            "head": "not known" if s is None or s.head is None else s.head,
            "eye_lamp": word[s and s.eye_lamp_on],
            "level_w_m2": s and s.lamp_w_m2,
            "behavior_lamps": word[s and s.behavior_lamps_lit],
            "behavior_video": word[s and s.behavior_video_recording],
            "may_be_on": in_doubt,
            "said": said,
            "question": question,
            "may_fix": self.may_choose if question == "choose" else self.may_fix and not stuck,
            "may_free": self.may_choose if question == "choose" else not stuck,
            "may_go_without": self.may_go_without,
            "may_release": visit is not None and visit.phase in ("opening", "looking", "open")
            and visit.sent != FREE,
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


def read_back(path: Path) -> tuple[str | None, bool, bool]:
    """**The head last sent and not refused, whether without eyes, and whether the box had no
    memory**, from a session's own rows: what a session taken up again compares `state` with. A
    file that is missing or cannot be read says nothing, so the session is closed there and a person
    chooses again."""
    sent, before, without, memory = None, None, False, False
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None, False, False
    for line in lines:
        try:
            row = json.loads(line)
            what, command = row["what"], row.get("command")
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # A torn last line: a crash's.
        if what == "asked" and command in ("open", "head"):
            before, sent = sent, row.get("head")
            if command == "open":
                before, without, memory = None, row.get("without_eyes") is True, False
        elif what == "answered" and command in ("open", "head"):
            if row.get("answer") == "refused" and row.get("refused") not in UNSETTLED:
                sent = before
                memory = memory or command == "head" and row.get("refused") == "box_memory"
            elif row.get("answer") == "yes" and command == "head":
                memory = False
        elif what == "mismatch":
            sent, without, memory = None, False, False
    return sent, without, memory
