"""The event-code allocation this controller validates against.

**This module does not own the allocation and must never become its definition.**
Ownership is settled by ADR-0007: `wl-preproc` owns the framing, the escapes and
`Marker` 1-255; `wl-exptasks` owns `TaskEvent` 256-4095, `TaskTypeCode` 100+, and the
task-specific range 4096-32767. A second definition here would be exactly the
failure S2 found between `wl-exptasks`' manifest and `wl-preproc`'s frozen codec --
two repositories disagreeing about who allocates, with nothing able to detect it.

So `Allocation` is a *loaded* thing. `PROVISIONAL` below exists only until
`wl-exptasks` has one to load, and it is deliberately confined to **4096-32767**, the
one range whose ownership was never in dispute. ADR-0007 moves `TaskEvent` 256-4095 to
`wl-exptasks`. `wl-preproc` agreed on 2026-09-01, with its 256-259 carried over as
already allocated: ownership moving is not permission to renumber, which would relabel
every recorded event on disk (`wl-preproc` `docs/CHECKPOINT.md`, read 2026-09-26). The
confinement stays for a different reason now: that range is `wl-exptasks`' to allocate,
not this package's.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: The range ADR-0007 assigns to task-specific and condition encoding, and the only
#: range this project allocates into while the `TaskEvent` question is open.
TASK_SPECIFIC = range(4096, 32768)

#: **The events the framework strobes itself, by the names it looks their codes up by**
#: (`Allocation.code_for`, `taskd.Session._code`; XC-382), and the one list of them:
#: head-fixation and its release, a setting applied live, a pause and its resume, an
#: operator's mark, a manual reward, a run's start and end, a stranded session resumed, and
#: a kiosk's touch that a guard decided on (`RESPONSE_TOUCH`, `touch.response_touch`), and a token
#: task's four (`TOKEN_EVENTS`, below).
#: **Names, not numbers**: the allocation numbers them (`tasks/allocation.py` today, 4128 to
#: 4137 provisionally, and the four token events 4146 to 4149, numbered by wl-xtasks (XC-873);
#: wl-xtasks owns the final numbering). **`RESPONSE_TOUCH` has no number anywhere yet**
#: (`UNNUMBERED`, below). wl-preproc's frozen codec
#: (`wl_xsavefile/contracts/events.py`, read 2026-11-07) declares none of them by those numbers.
#: It declares three values beside them: `Escape.RUN_START` (0x8006) and `Marker.RUN_END` (4),
#: which the framework strobes beside the allocation's `RUN_START` and `RUN_END`
#: (`encode.RUN_ESCAPE`, `RUN_END_MARKER` below), and `Escape.PARAM_CHANGE` (0x8005), which it
#: does not strobe yet, sending the allocation's `PARAM_CHANGED` instead (XC-008). Its other
#: values are `Marker` 1-255 and the escapes, which no allocation here gives a task. A task's
#: `Mark` of one of these is warned at load (`check._framework_codes`): no controls or
#: change row explains it.
#: `service.FRAMEWORK_CODES` names those of them every `wlx taskd` session strobes, which its
#: allocation must give; `tests/test_task_checks.py` reads the package's source to hold this
#: list to the names it looks up.
FRAMEWORK_EVENTS = (
    "HEAD_FIXED", "HEAD_RELEASED", "PARAM_CHANGED", "PAUSE", "RESUME", "OPERATOR_MARK",
    "MANUAL_REWARD", "RUN_START", "RUN_END", "SESSION_RESUMED", "RESPONSE_TOUCH",
    "TOKEN_GAINED", "TOKEN_LOST", "TOKEN_EXCHANGED", "HAND_TOKEN",
)

#: **The four token events the framework strobes for a task declaring tokens** (the token economy
#: design's §10; the reward structure plan's Task 18), among `FRAMEWORK_EVENTS`: a gain and a loss on
#: the frame the bank takes it (`run._emit`; an outcome's at the trial's end, `taskd`), an exchange as
#: its row is written, and a person's hand tokens at the boundary they apply. **Numbered by wl-xtasks**
#: (XC-873, 2026-12-21): 4146 to 4149, written by name in `tasks/allocation.py` until it publishes its
#: own (`tests/test_allocation_codes.py` holds them). A task declaring tokens is still refused at load
#: while the allocation it runs against lacks any of them, naming wl-xtasks (`check`'s
#: `unallocated-token-code`); a task with none never needs them.
TOKEN_EVENTS = ("TOKEN_GAINED", "TOKEN_LOST", "TOKEN_EXCHANGED", "HAND_TOKEN")

#: **Framework events named here whose number is asked for and not given**, each with where the
#: ask is. `RESPONSE_TOUCH` is a `TaskEvent` in S2 §5.1's vocabulary (its Response row: "Touch
#: has no hardware line, so a code is its only route to the recording clock"), and ADR-0007 gives
#: `TaskEvent` numbering to wl-xtasks, so the kiosk plan's Call 10 asks wl-xtasks for it and
#: writes no number here, nor in `tasks/allocation.py`. Until an allocation gives it,
#: `touch.response_touch` refuses, naming this ask; a kiosk's open refuses too
#: (`service.KIOSK_CODES`, checked by `Service._open` since the kiosk plan's Task 7).
#: A name leaves this table in the commit that loads its number (XC-654).
UNNUMBERED = {
    "RESPONSE_TOUCH": "docs/pending-wl-xtasks-amendments.md, its section 'OPEN — a code for "
                      "RESPONSE_TOUCH' (2026-12-06; backlog XC-654)",
}


@dataclass(frozen=True, slots=True)
class Allocation:
    """Which numeric codes mean what. Loaded, never invented."""

    task_events: dict[int, str] = field(default_factory=dict)
    #: Which `Marker` each terminal outcome strobes. **These are `wl-preproc`'s**,
    #: from `Marker` 1-255, which ADR-0007 leaves in their ownership -- so unlike
    #: `task_events` this half is not waiting on anything and can be populated with
    #: their real, frozen values today.
    outcomes: dict[object, int] = field(default_factory=dict)

    def __contains__(self, code: int) -> bool:
        return code in self.task_events

    def code_for(self, name: str) -> int:
        """The code allocated to `name`, or a refusal.

        The framework needs this for the events it emits itself -- head-fixation, a
        parameter change -- which a task never declares and so never names. Looking
        a name up is not allocating one: an allocation that does not carry the name
        refuses here rather than having a number invented for it, which is the whole
        rule this module exists to hold.
        """
        for code, allocated in self.task_events.items():
            if allocated == name:
                return code
        raise KeyError(
            f"no code is allocated for {name!r}; the framework does not invent one. "
            f"Add it to the allocation (4096-32767 while ADR-0007 is open)"
        )


#: `Marker` values transcribed from `wl-preproc/wl_xsavefile/contracts/events.py`,
#: which is frozen and carries an explicit warning that renumbering silently
#: relabels every prior recording. Mirrored rather than imported so the rig carries
#: no pipeline dependency; the round-trip tests keep the mirror honest
#: (`tests/test_event_encoding.py` reads each value here against theirs).
#:
#: **`TRIAL_START` and `TRIAL_END` frame every trial, and the framework strobes them**
#: (XC-155): `taskd.Session.run` puts `TRIAL_START` and the trial's `TRIAL_NUMBER`
#: escape before the trial's first frame, and `TRIAL_END` after its outcome marker.
#: wl-preproc opens a trial at the one and closes it at the other
#: (`events/assemble.py`), so a stream without them holds no trials at all. Public,
#: unlike the five outcome markers, since `taskd` strobes them by name.
#: `BLOCK_END` below closes a block the same way, after its last `TRIAL_END`.
#:
#: **`NO_FIXATION` maps to `TRIAL_ABORT`, and that loses information on purpose.**
#: There is no dedicated marker for it, and asking for one would put a task-level
#: distinction into a range whose owner reserves it for trial structure. The reason
#: an abort happened is carried by a `TaskEvent` strobed just before the marker --
#: identity and timing in the stream, the specific meaning in our own range. Any
#: analysis distinguishing abort kinds reads the pair, not the marker alone.
TRIAL_START = 32
TRIAL_END = 33

#: **`BLOCK_END` closes a block** (session-levels spec §4): `taskd.Session.run` strobes
#: it after a block's last `TRIAL_END`, when its block type is done or its run ends by
#: design. A run that faults sends none, as it sends no `RUN_END`.
BLOCK_END = 3

#: **wl-preproc's `Marker.RUN_END` closes a run that ended by design** (XC-205;
#: session-levels spec §4): `taskd.Session.run` strobes it after the run's last
#: `BLOCK_END`, and just before the allocation's own `RUN_END` code (4136). A run that
#: faults or is interrupted sends neither. **Named apart from that code**, which `taskd`
#: looks up in the allocation by the name `RUN_END`: this is wl-preproc's marker, the
#: end of the run it measures, opened by `encode.RUN_ESCAPE`.
RUN_END_MARKER = 4

#: **wl-preproc's `TaskEvent.FIXATION_ACQUIRED` and `FIXATION_END`** (256 and 257), which bound
#: a completed hold on the fixation point: the window their eye calibration averages raw gaze
#: over, paired with the last `TARGET_POSITION` of role `FIXATION_POINT` before it
#: (`wl_xsavefile/schema/eye.py`, `EyeCalibration.make`, read at their main `f2cec1a`). **Emitted,
#: not allocated**: they predate ADR-0007's split and were carried over as already allocated,
#: never renumbered; `TaskEvent` 256-4095 is wl-xtasks' to allocate, and these two are not a new
#: allocation. The framework strobes them itself, never a task (`run._Loop`, `eyecodes`; the
#: eye-calibration codes design, 2026-12-08), so no allocation names them and a task's `Mark` of
#: either is an unallocated code, refused at load.
FIXATION_ACQUIRED = 256
FIXATION_END = 257
#: **wl-preproc's `TaskEvent.CALIBRATION_START` and `CALIBRATION_END`** (258 and 259), which bound
#: a calibration epoch inside any task (`wl_xsavefile/contracts/events.py`, read at their main
#: `cc7eb6ec`, 2026-12-13): the framework strobes them around a rerun of the calibration dots in the
#: middle of a task's run (`taskd.Session._step_aside`; the eye-calibration block's design §9 and
#: §12), the first just before its first trial's `TRIAL_START` and the second after its last
#: trial's `TRIAL_END`, inside the task's open block and with no `BLOCK_START` between. Emitted,
#: not allocated, as the two above.
CALIBRATION_START = 258
CALIBRATION_END = 259
_TRIAL_CORRECT = 34
_TRIAL_ERROR = 35
_TRIAL_ABORT = 36
_TRIAL_FIXATION_BREAK = 37
_TRIAL_NO_RESPONSE = 38


def _standing_outcomes() -> dict[object, int]:
    """Twenty outcomes onto five markers.

    **The marker gives the class; the reason travels as a `TaskEvent` strobed just
    before it** -- the rule S2 §4 already established for `NO_FIXATION`. So four
    different breaks all mark `TRIAL_ABORT`, and an analysis distinguishing them
    reads the pair rather than the marker alone.

    The alternative is asking `wl-preproc` for eight more `Marker` values. Not
    asked for, because `Marker` 1-255 is theirs and reserved for **trial
    structure**: whether a trial ended, and roughly how. Which distractor an animal
    went to, and whether it went early, is task meaning, and task meaning lives in
    the range this project allocates. Pushing it into their range would be
    convenient for one analysis and wrong about who owns what.
    """
    from wl_xcon.task import Outcome

    return {
        Outcome.CORRECT: _TRIAL_CORRECT,
        # A correct rejection *is* a correct trial: it is the hit on the no-signal
        # side of the matrix, and an analysis counting correct trials should count it.
        Outcome.CORRECT_REJECT: _TRIAL_CORRECT,
        Outcome.FALSE_ALARM: _TRIAL_ERROR,
        # Right thing, wrong time: still not a correct trial.
        Outcome.EARLY_RESPONSE: _TRIAL_ERROR,
        Outcome.LATE_RESPONSE: _TRIAL_ERROR,
        Outcome.WRONG_TARGET: _TRIAL_ERROR,
        Outcome.EARLY_ERROR: _TRIAL_ERROR,
        Outcome.LATE_ERROR: _TRIAL_ERROR,
        Outcome.NO_RESPONSE: _TRIAL_NO_RESPONSE,
        # Fixation break has its own marker; the other breaks do not.
        Outcome.FIXATION_BREAK: _TRIAL_FIXATION_BREAK,
        Outcome.TARGET_BREAK: _TRIAL_ABORT,
        Outcome.CATCH_BREAK: _TRIAL_ABORT,
        Outcome.MOTION_BREAK: _TRIAL_ABORT,
        Outcome.NO_FIXATION: _TRIAL_ABORT,
        Outcome.ABORT: _TRIAL_ABORT,
        # A blink break is structurally a fixation break, so it takes that marker;
        # which *kind* travels as the `TaskEvent` strobed just before it, the rule
        # this module already applies to `NO_FIXATION`.
        Outcome.BLINK_BREAK: _TRIAL_FIXATION_BREAK,
        # Equipment marks as an abort and never as a fixation break, so a session's
        # break rate stays a number about the animal.
        Outcome.TRACKER_LOST: _TRIAL_ABORT,
        Outcome.FAULT: _TRIAL_ABORT,
        # A kiosk's two (the kiosk plan's Call 4): who was at the screen changed, or the animal
        # left, mid-trial. Aborts, as the rig's own are; the outcome itself is in the record.
        Outcome.ANIMAL_CHANGED: _TRIAL_ABORT,
        Outcome.LEFT: _TRIAL_ABORT,
    }


#: Placeholder until `wl-exptasks` publishes one. `task_events` is empty on purpose --
#: a task emitting any code fails until a real allocation is loaded, which is right
#: for a project whose whole guardrail is that codes come from elsewhere. Outcomes
#: are populated, because their half of the allocation is already settled.
PROVISIONAL = Allocation(outcomes=_standing_outcomes())
