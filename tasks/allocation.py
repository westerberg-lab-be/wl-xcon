"""The reference event-code allocation.

**This is `wl-exptasks`' to own** (ADR-0007). It lives here until that repository has
one, and it is confined to **4096-32767** -- the task-specific range whose ownership
is not in dispute. `TaskEvent` 256-4095 is not used here. `wl-preproc` agreed on
2026-09-01 that it is `wl-exptasks`' to allocate, with its own 256-259 carried over as
already allocated and never to be renumbered (`wl-preproc` `docs/CHECKPOINT.md`, "ANSWERED
2026-09-01: we agree", read 2026-09-26). Allocating in that range is therefore
`wl-exptasks`' job, once it publishes an allocation.

Outcome markers are not here: those are `Marker` values, already allocated and frozen
by `wl-preproc`, and `codes.PROVISIONAL` carries them.
"""

from dataclasses import replace

from wl_xcon.codes import PROVISIONAL, Allocation

#: Looked up by name, not by type: this module imports `PROVISIONAL` to build on
#: it, so two `Allocation` instances are visible and picking "the only one" would
#: be picking arbitrarily.
ALLOCATION: Allocation = replace(
    PROVISIONAL,
    task_events={
        4096: "FIX_ON",
        4097: "TARGET_ON",
        4098: "SACCADE_ONSET",
        4099: "TARGET_ACQUIRED",
        4100: "ABORT_NO_FIXATION",
        4101: "ABORT_FIXATION_BREAK",
        4102: "REWARD_COMMANDED",
        4103: "ARRAY_ON",
        4104: "DISTRACTOR_ACQUIRED",
        # The calibration block (S5 sec 7). START/END bound the block; the per-trial
        # pair marks each target. `TaskEvent.CALIBRATION_START` is what S5 names, but
        # 256-4095 is not ours to allocate into until wl-preproc agrees ADR-0007, so
        # these live in the undisputed range like everything else here.
        4105: "CALIBRATION_TARGET_ON",
        4106: "CALIBRATION_TARGET_HELD",
        4107: "CALIBRATION_START",
        4108: "CALIBRATION_END",
        # Outcome reasons. A task's eighteen outcomes share five markers, so these are
        # what distinguish them in a recording -- strobed immediately before the marker.
        # A kiosk's two (`animal_changed`, `left`) are the framework's and have none.
        4110: "OUTCOME_CORRECT",
        4111: "OUTCOME_EARLY_RESPONSE",
        4112: "OUTCOME_LATE_RESPONSE",
        4113: "OUTCOME_WRONG_TARGET",
        4114: "OUTCOME_EARLY_ERROR",
        4115: "OUTCOME_LATE_ERROR",
        4116: "OUTCOME_NO_FIXATION",
        4117: "OUTCOME_NO_RESPONSE",
        4118: "OUTCOME_ABORT",
        4119: "OUTCOME_FIXATION_BREAK",
        4120: "OUTCOME_TARGET_BREAK",
        4121: "OUTCOME_CATCH_BREAK",
        4122: "OUTCOME_MOTION_BREAK",
        4123: "OUTCOME_CORRECT_REJECT",
        4124: "OUTCOME_FALSE_ALARM",
        4125: "OUTCOME_BLINK_BREAK",
        4126: "OUTCOME_TRACKER_LOST",
        4127: "OUTCOME_FAULT",
        # Session control. `HEAD_FIXED`/`HEAD_RELEASED` are S2's own names for the
        # restraint pair, and they are the *only* record of chair time: it is the one
        # welfare quantity with no hardware line, so a restart reconstructs the clock
        # from the sync box's capture of these (S8 sec 5.2).
        4128: "HEAD_FIXED",
        4129: "HEAD_RELEASED",
        # A live parameter change. **Not the thing S2 sec 5.2 asks wl-preproc for**:
        # that is a `PARAM_CHANGE` *escape* carrying a uint32 sequence number, so the
        # stream and the session record join exactly. This code carries no payload,
        # so it puts the discontinuity's timing on the recording clock and nothing
        # more -- which is strictly better than the silence P16 warns about, and
        # strictly worse than the escape. Two changes in one interval are told apart
        # by their order alone, and a dropped code desynchronises that ordering in a
        # way a sequence number would survive.
        4130: "PARAM_CHANGED",
        # Console controls the framework strobes (P4d-2b spec §5.1, 2026-09-27):
        # a pause and its resume, so the recording shows the gap, and an operator's
        # mark, strobed in the frame it reaches the rig. The spec calls them
        # `pause`, `resume` and `operator_mark`; spelled here as every other
        # framework name is. In this range while ADR-0007's `TaskEvent` range is
        # being moved; wl-exptasks owns the final numbering (spec §5.6).
        4131: "PAUSE",
        4132: "RESUME",
        4133: "OPERATOR_MARK",
        # A person's manual reward, given while paused (PI, 2026-09-28), strobed
        # before its delivery as `REWARD_COMMANDED` precedes a task's reward, so the
        # recording tells it from a task's reward and from a panel press (S6 §4). In
        # this range for the reason the three above are; wl-exptasks owns the final
        # numbering (P4d-2b spec §5.6).
        4134: "MANUAL_REWARD",
        # A run's start and end (P4d-2b spec §6.3, 2026-09-29): a session holds several
        # runs, and the recording shows where each task began and ended. `RUN_END` is
        # strobed for a run that ended by design, not after a fault (the b3a-1 plan,
        # decision 5). Provisional, in this range for the reason the four above are;
        # wl-xtasks owns the final numbering.
        4135: "RUN_START",
        4136: "RUN_END",
        # A stranded session resumed after its process stopped (XC-026 spec §3),
        # strobed once at the resume. Provisional, in this range for the reason the
        # five above are; wl-xtasks owns the final numbering.
        4137: "SESSION_RESUMED",
        # The blank screen after an error begins (wl-xtasks' pop-out search, its design
        # §3.1, "A short timeout"): the frame the discs or the fixation point go off after
        # a wrong disc, a look to empty space, leaving the odd one before its hold, or an
        # early saccade, so a recording times that offset, and a look to empty space has an
        # event of its own. A task's code, here until wl-xtasks publishes its allocation.
        4138: "TIMEOUT_ON",
        # The pop-out search's revision (its design, 2026-11-16, section 7), told to
        # wl-preproc before any record shape is written (docs/pending-wl-preproc-amendments.md,
        # XC-543). A task's codes, here until wl-xtasks publishes its allocation (ADR-0007).
        # The frame the fixation point's act look is decided, drawn on the next flip,
        # normal and catch trials alike; the task's reaction time runs from here.
        4139: "GO_CUE",
        # A catch's `catch_hold` completes, before OUTCOME_CORRECT_REJECT and REWARD_COMMANDED.
        4140: "CATCH_FIXATION_HELD",
        # Gaze leaves the fixation window on a catch after the go, before TIMEOUT_ON.
        4141: "CATCH_FIXATION_BREAK",
        # The four special trials' kinds, each on the array's frame, after ARRAY_ON (4103).
        4142: "SPECIAL_TARGET_ABSENT",
        4143: "SPECIAL_ODD_PLACE_EMPTY",
        4144: "SPECIAL_DISTRACTOR_ALONE",
        4145: "SPECIAL_ODD_ONE_ALONE",
        # The four token codes (the token economy design's §10; XC-873), numbered by wl-xtasks on
        # its branch `reward-structure-design` (its HANDOVER-wl-xcon.md, XC-289's answer) and
        # written here, by name, until it publishes its allocation (ADR-0007; XC-108). The framework
        # strobes them for a task declaring tokens (`codes.TOKEN_EVENTS`); the count is not strobed,
        # the trial line holds it. Named to wl-xpreproc in the reward structure's section of
        # docs/pending-wl-preproc-amendments.md.
        # A gain, on the frame the bank takes it (a `Token(+n)`, or an outcome's at the trial's end).
        4146: "TOKEN_GAINED",
        # A loss, likewise (a `Token(-n)`, or an outcome's).
        4147: "TOKEN_LOST",
        # An exchange of tokens for fluid, with its row.
        4148: "TOKEN_EXCHANGED",
        # Tokens a person gave or took from the console, at the trial boundary they apply.
        4149: "HAND_TOKEN",
    },
)
