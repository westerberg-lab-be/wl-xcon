"""**A stand-in for the eye tracker** (XC-958; `xgaze`), until wl-xgaze's commands are built: the
rules of its part 7 as built at its `2419076` (2026-12-25), in this process, with nothing behind them -- no camera,
no lamp, no box. For tests and for trying the console (`wlx taskd --eye-tracker simulated`).

It keeps what the tracker says it keeps, so a test can ask whether a lamp *would* be lit
(`eye_lamp`), and it can be made to fail in each way the contract names. Every ask is on `asked`.
"""

from __future__ import annotations

import threading
from pathlib import Path

from .eyelamp import ORDERED, Wire, lights
from .xgaze import EYES, MAYBE_ON, REFUSALS, NoAnswer

#: The level a simulated session opens at: the contract's first start level.
FIRST_W_M2 = 2.0


class Simulated(Wire):
    """The eye tracker's side of the contract. Its switches, each read as an ask comes:

    - `refuse[command]`: a list of words, one taken for each ask, each a refusal;
    - `odd`: what is said of a file in the session's folder that cannot be read, "" for none: an `open`, and a
      `close` with `over`, are refused then; **that `close` closes the session all the same**, but one that is
      not `recorded` since a restart of the tracker, which stays open;
    - `running`: whether a tracker runs behind `xgaze-run`, which else answers a `close` by itself;
    - `mute`: the commands that act but whose answer never comes; `deaf`: those that never arrive;
    - `hold[command]`: an `Event` the answer waits for, or the ask's own time, or its being dropped;
    - `box`: whether the eye box answers; `memory`: whether it can store a confirmation; `disk`: whether
      the tracker's own can take an `order`;
    - `counts`: whether the count check passes; `doubt`: the eyes the next `apply` starts again;
      `highest`: the highest `order` seen, `None` at the very first start, or for one that was lost;
      `starts`: how many times `state` says "starting" of one, and then `ends` ("known" or "off")."""

    address = "simulated"

    def __init__(self) -> None:
        #: What came through the wire's door (`eyelamp.Wire.ask`).
        self.asked: list[tuple[str, dict]] = []
        self.refuse: dict[str, list] = {}
        self.odd = ""
        self.recorded = self.running = True
        #: The session that a refused `close` closed, whose `over` is not written yet.
        self._unsaid: tuple | None = None
        self.mute: set[str] = set()
        self.deaf: set[str] = set()
        self.hold: dict[str, threading.Event] = {}
        self._box, self.memory, self.counts, self.disk = True, True, True, True
        #: The box's own program is starting again (`box_restarts`); and how often it did, within 10
        #: minutes.
        self.restarting, self.restarts = False, 0
        #: How many times `check` answers "not yet" before it says.
        self.checking = 0
        self._not_yet = 0
        self.doubt: tuple[str, ...] = ()
        self.starts, self.ends = 1, "known"
        #: Whether the PI has released the behavior lamps: not yet, so they stay dark (7.1 point 1).
        self.behavior_released = False
        self.behavior_video = False
        self.warnings: list[tuple[str, str]] = []
        self.pulses = dict.fromkeys(EYES, "known")
        self.recordings = 0
        self.held: dict | None = None
        self.highest: int | None = None
        #: The `order` of each ask that acts, `None` for one without; and how many times a connection
        #: was closed for good.
        self.orders: list[int | None] = []
        self.renewed = 0
        self.eye_lamp = self.behavior_lamps = False
        self._starting: dict[str, int] = {}
        self._lock = threading.RLock()

    # ---- what a test, or a fault, does to it ----

    @property
    def box(self) -> bool:
        """Whether the eye box answers the tracker. **While it does not, its lamps stay as they are**; once
        it does again, it is told what holds by then."""
        return self._box

    @box.setter
    def box(self, answers: bool) -> None:
        with self._lock:
            self._box = answers
            if answers:
                self._light()

    def power_cut(self) -> None:
        """The box lost its power: every lamp dark, and the head not known until a person says."""
        with self._lock:
            self.eye_lamp = self.behavior_lamps = False
            if self.held is not None:
                self.held["head"] = "unknown"
            self.warnings = [("The eye box lost its power. Say how the head is.", "box_power_lost")]

    def box_back(self) -> None:
        """The box has started again: the behavior lamps come back by themselves, whatever the cause and
        however long after (wl-xgaze's rule of 2026-12-25), the eye lamp only once a person has said how
        the head is. So the behavior lamps say nothing of the head."""
        with self._lock:
            self._light()

    def box_restarts(self) -> None:
        """The box's own program starts again: every lamp dark until `box_started`, and nothing is
        confirmed meanwhile (`box_restarting`)."""
        with self._lock:
            self.restarting, self._box = True, False
            self.eye_lamp = self.behavior_lamps = False

    def box_started(self) -> None:
        """It runs again: up to twice in 10 minutes every lamp comes back by itself, the third time the eye
        lamp waits for a person."""
        with self._lock:
            self.restarting, self._box, self.restarts = False, True, self.restarts + 1
            if self.restarts > 2 and self.held is not None:
                self.held["head"] = "unknown"
                self.warnings = [("The eye box restarts again and again. Say how the head is.",
                                  "box_restarts")]
            self._light()

    def names(self, command: str) -> list[dict]:
        """The fields of each ask of `command`, in order."""
        return [fields for name, fields in self.asked if name == command]

    # ---- the wire ----

    def _carry(self, command: str, fields: dict, reply_s: float | None,
               dropped: threading.Event) -> dict:
        self.asked.append((command, {k: v for k, v in fields.items() if k != "order"}))
        if command in ORDERED:
            self.orders.append(fields.get("order"))
        if command in self.deaf:
            raise NoAnswer("no answer came")
        waits = self.hold.get(command)
        if waits is not None:
            left = reply_s
            while not waits.wait(0.01):
                if dropped.is_set():
                    raise NoAnswer("let go")
                if left is not None and (left := left - 0.01) <= 0:
                    raise NoAnswer("no answer came")
        with self._lock:
            queued = self.refuse.get(command)
            answer = self._refused(queued.pop(0)) if queued else self.take(command, fields)
        if command in self.mute:
            raise NoAnswer("no answer came")
        return {"ok": "refused" not in answer} | answer

    def renew(self) -> None:
        self.renewed += 1

    def take(self, command: str, fields: dict) -> dict:
        """`command`, by the rule of its `order` first: what could light is refused unless its number is
        above every one seen; what darkens never is. An `open` while a session is open changes nothing,
        whatever its number."""
        with self._lock:
            order = fields.get("order")
            if command == "open" and self.held is not None:
                return self._refused("session_open")
            if command in ORDERED:
                lit = lights(command, fields)
                if lit:
                    if order is None:
                        return self._refused("bad_request")
                    if self.highest is None or order <= self.highest:
                        return self._refused("too_old")
                if not self.disk:
                    if not lit:  # Dark all the same: only its answer waits for the disk.
                        getattr(self, f"_{command}")(fields)
                    return self._refused("cannot_write")
                if order is not None:
                    self.highest = max(order, self.highest or 0)
            return getattr(self, f"_{command}")(fields)

    @staticmethod
    def _refused(word: str) -> dict:
        return {"refused": word, "why": REFUSALS.get(word, "")}

    def _light(self) -> None:
        """The box told what holds: nothing for a session that it never took (`_open`)."""
        held = self.held
        if not self.box:
            return
        taken = held is not None and held.get("taken", True)
        self.eye_lamp = taken and held["head"] == "fixed" and not held["without_eyes"]
        self.behavior_lamps = taken and self.behavior_released and self.memory

    def _is(self, fields: dict) -> str:
        if self.held is None or (fields.get("session"), fields.get("recording")) != (
                self.held["session"], self.held["recording"]):
            return "not known"
        return "open"

    def _open(self, fields: dict) -> dict:
        folder = Path(fields["folder"]).parent
        if not folder.is_dir():
            return self._refused("folder_missing")
        if (folder / "DONE").exists():
            return self._refused("already_done")
        if self.odd:
            return {"ok": False, "why": self.odd}
        without = fields.get("without_eyes") is True
        head = "fixed" if fields.get("head") == "fixed" else "free"
        if not without:
            for ok, word in ((not self.restarting, "box_restarting"), (self.box, "box_silent"), (self.counts, "count_check"),
                             (self.memory or head == "free", "box_memory")):
                if not ok:
                    return self._refused(word)
        self.recordings, self.recorded, self._unsaid = self.recordings + 1, True, None
        self.held = {"session": fields["session"], "recording": self.recordings, "head": head,
                     "without_eyes": without, "taken": self.box}
        if not self.box:
            self.warnings = [("The eye box does not answer, so all lamps stay dark in this session.", "")]
        self._light()
        return {"recording": self.recordings, "head": head}

    def _state(self, fields: dict) -> dict:
        for eye, left in list(self._starting.items()):
            if left > 0:
                self._starting[eye] = left - 1
            else:
                del self._starting[eye]
                self.pulses[eye] = self.ends
        held = self.held
        return {
            "session": None if held is None else {"session": held["session"],
                                                  "recording": held["recording"]},
            "head": None if held is None else held["head"],
            "without_eyes": held is not None and held["without_eyes"],
            "eye_lamp_on": self.eye_lamp if self.box else None,
            "lamp_w_m2": FIRST_W_M2 if self.box and self.eye_lamp else None,
            "behavior_lamps_lit": self.behavior_lamps if self.box else None,
            "behavior_video_recording": self.behavior_video and held is not None,
            "pulses": dict(self.pulses),
            "warnings": [text for text, _ in self.warnings],
            "warning_codes": [code for _, code in self.warnings],
            "reason": "",
            "highest_order": self.highest,
        }

    def _head(self, fields: dict) -> dict:
        if "session" not in fields and fields["head"] == "free":
            # Taken at any time: every lamp dark, and the head of a session open here is free.
            if self.held is not None:
                self.held["head"] = "free"
            self._light()
            return self._dark()
        if (known := self._is(fields)) != "open":
            return {"session_is": known}
        if fields["head"] == "fixed":
            if fields.get("confirmed") is not True:
                return self._refused("bad_request")
            if self.restarting:
                return self._refused("box_restarting")
            if not self.memory:
                return self._refused("box_memory")
        self.held["head"] = "fixed" if fields["head"] == "fixed" else "free"
        self.warnings = []
        self._light()
        return {"session_is": known} | (self._dark() if fields["head"] == "free" else {})

    def _dark(self) -> dict:
        """"free" is answered only once the box has said that the lamps are dark; but at once, and as not
        known, in a session that the box never took (7.3 point 3)."""
        if self.held is not None and not self.held.get("taken", True):
            return {"lamps_dark": None}
        if not self.box:
            raise NoAnswer("no answer came")
        return {"lamps_dark": True}

    def _close(self, fields: dict) -> dict:
        named, refused = (fields.get("session"), fields.get("recording")), self.odd and fields.get("over") is True
        if (known := self._is(fields)) != "open":
            if not self.running and self.held is None and not refused:
                return {"ok": False, "why": "no session is open"}
            if named != self._unsaid:
                return {"session_is": known}
            return {"ok": False, "why": self.odd} if refused else {"session_is": "closed", "recording": None}
        if refused and self.recorded:
            self.held, self._unsaid = None, named
            self._light()
        if refused:
            return {"ok": False, "why": self.odd}
        self.held = None
        self._light()
        return {"session_is": known} | ({} if self.box else {"why": MAYBE_ON})

    def _apply(self, fields: dict) -> dict:
        if (known := self._is(fields)) != "open":
            return {"session_is": known}
        for eye in self.doubt:
            self._start(eye)
        self.doubt = ()
        return {"session_is": known,
                "starting": [eye for eye in EYES if self.pulses[eye] not in ("known", "unmatched")]}

    def _start(self, eye: str) -> None:
        self.pulses[eye], self._starting[eye] = "starting", self.starts

    def _start_eye(self, fields: dict) -> dict:
        self._start(fields["eye"])
        return {}

    def _go_on_unmatched(self, fields: dict) -> dict:
        self._starting.pop(fields["eye"], None)
        self.pulses[fields["eye"]], self.counts = "unmatched", True
        return {}

    def _restart(self, fields: dict) -> dict:
        for eye in EYES:
            self._start(eye)
        return {}

    def _check(self, fields: dict) -> dict:
        self._not_yet += 1
        if self._not_yet <= self.checking:
            return {"passed": None, "stage": "running", "eyes": {eye: {"passed": None} for eye in EYES}}
        self._not_yet = 0
        eyes = {eye: {"passed": self.counts} for eye in EYES}
        return {"passed": True, "stage": "ready", "eyes": eyes} if self.counts else (
            self._refused("count_check") | {"passed": False, "stage": "ready", "eyes": eyes})
