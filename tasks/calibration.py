"""The calibration block: one target, held, per trial.

**Written in the ordinary task vocabulary on purpose.** S5 §7 calls this a planned
block, and the cheapest way to find out whether the vocabulary can express its own
calibration was to write it there rather than build a special-purpose driver beside
it. It can, and the exercise cost nothing -- which is itself the finding, since the
previous four times a real artifact was written against this vocabulary it exposed a
gap (trap 5).

**The target position is a parameter, so the constellation is the block's schedule
rather than this file's business.** `calibration.constellation` says where the
thirteen targets go; the scheduler walks them one trial each, and an animal that
refuses one simply leaves that condition short. That is why `fit_eye` accepts fewer
targets than were presented and reports what it could reach.

**Nothing here fits anything.** The trial's job is to put a target up, decide whether
the animal really held it, and reward that. Turning held fixations into a map is
`calibration.Collector`'s, and it deliberately consumes only trials this task scored
`CORRECT` -- a fixation the task would not pay for is not one to calibrate against.

**Written for direct view** (`view="direct"`, direct-view spec §8), over its ±15° region.
The stereoscope's constellation, over its ±12° mask, is `calibration.constellation`'s too, and
the task that presents it does not exist yet: it is backlog item XC-005, not yet written.
(`wlx run --view stereoscope` exists since direct view part 2.)
"""

from wl_xcon.photometry import Gray
from wl_xcon.task import (
    After,
    Disc,
    Entered,
    Exited,
    Hold,
    Mark,
    On,
    Outcome,
    P,
    Param,
    Reward,
    Show,
    State,
    Stimulus,
    CLEAR_CUT,
    CRITERION,
    EASIER,
    HARDER,
    NO_CHOICE,
    Meaning,
    OWED,
    Counting,
    ReactionTime,
    Task,
    Trial,
    Window,
)

#: Why a hold keeps a highest: the state it is held in ends at a fixed 10 s, so a longer hold
#: cannot finish (the engine C2a plan's O2; `hold-cut-short`).
HOLD_WHY_10 = "the state ends at 10 s, so a longer hold cannot finish"

TARGET = Stimulus(
    "cal_target", at=(P("target_x"), P("target_y")), looks=Disc(size=0.3, color=Gray(P("target_luminance")))
)

calibration = Trial(
    start="await_fix",
    view="direct",
    # Its counting table (the engine C2a plan's Appendix B, item 10): a target is up from the
    # trial's first frame, in `await_fix`, and one the animal broke on is owed, shown again: every
    # target is fitted.
    counting=Counting(after_stimulus=OWED, appears="await_fix"),
    windows=[
        Window(
            "cal",
            at=(P("target_x"), P("target_y")),
            radius=P("cal_window"),
            on="cal_target",
        )
    ],
    params=[
        # No range (the PI, 2026-11-16, "Hard limits only where impossible"): a target off
        # the field is refused where it is set, and one past direct view's calibration region
        # (±15°, direct-view spec §6) is warned of as extrapolation, not held by a guess.
        Param("target_x", unit="deg"),
        Param("target_y", unit="deg"),
        # Wider than an ordinary fixation window. A calibration window has to admit
        # gaze that is *wrong by the amount calibration is about to correct*; sized
        # for a good map it would reject every fixation on the uncalibrated animal
        # it exists to measure.
        Param("cal_window", unit="deg"),
        Param("fix_acquisition", unit="s", low=0.0),
        Param("cal_hold", unit="s", low=0.0, high=10.0, why=HOLD_WHY_10),
        # Absolute luminance, D65 white (the PI, 2026-10-07: "Absolute cd/m²", starting
        # at "40 cd/m²"). Bounded at 80, the default calibration's white (the sRGB
        # standard's), until a measured calibration and V9's brightness cap say otherwise
        # (engine spec §7.1, §7.7).
        Param("target_luminance", unit="cd/m2", low=0.0, high=80.0, start=40.0,
              why="white on the default calibration, the published sRGB 80 cd/m² (COL-29)"),
    ],
    states=[
        State(
            "await_fix",
            enter=[Show(TARGET), Mark(4105)],
            go=[
                On(Entered("cal"), "hold"),
                On(After(P("fix_acquisition")), Outcome.NO_FIXATION, do=[Mark(4100)]),
            ],
        ),
        State(
            "hold",
            go=[
                On(
                    Hold("cal", P("cal_hold")),
                    Outcome.CORRECT,
                    do=[Mark(4106), Mark(4110), Reward("reward_correct")],
                ),
                On(Exited("cal"), Outcome.FIXATION_BREAK, do=[Mark(4101)]),
                # Bounded even though the two guards above are exhaustive in
                # practice, for the reason `fixation_detection` gives: check 4
                # refuses a state that could wait forever, and "in practice" is the
                # reasoning that produced the S1 bake-off's unbounded hold. 10 s,
                # longer than any legal `cal_hold`, so a hold in progress is never cut
                # off (the engine C2a plan), and no longer than `fix_acquisition`'s
                # highest, which bounded it before.
                On(After(10.0), Outcome.NO_FIXATION),
            ],
        ),
    ],
)


#: The task object (engine spec §3.5; engine build C1): its reaction time is the latency to
#: acquire the target, it offers no choice, and it declares two settings only it has (the engine
#: C1 plan's Appendix B, items 24 and 25, as the PI confirmed them on 2026-10-11; decisions.md
#: TRN-10); its `target_x` and `target_y` are the shared list's, the detection tasks' too. Where a
#: target goes is the constellation's schedule, so its two positions are set by the schedule more
#: than by a trainer.
TASK = Task(
    # An engine fixture, not a lab task (those are wl-xtasks'): its name is its file's stem, and it
    # declares no home paradigm and no code (the paradigms design, 2026-12-02, §5.2).
    name="calibration",
    structures={"calibration": calibration},
    default="calibration",
    reaction_time=ReactionTime(
        state="await_fix",
        to=("hold",),
        note=(
            "from entering await_fix, the frame the calibration target is commanded, to gaze "
            "entering its window: the latency to acquire it"
        ),
    ),
    choice=NO_CHOICE,
    meanings={
        "cal_window": Meaning(CLEAR_CUT, CRITERION, raising=EASIER),
        "cal_hold": Meaning(CLEAR_CUT, CRITERION, raising=HARDER),
    },
    # The rig fixes the head, which has no tracking there (the PI, 2026-10-11: "kiosk will be head
    # free, in the rig will be head fixed. we do not have head tracking in the rig"; the engine C1
    # plan's Appendix B, item 31): a warning in any session not declared head-fixed (`RIG_FIXED`).
    needs_fixed_head=True,
)
