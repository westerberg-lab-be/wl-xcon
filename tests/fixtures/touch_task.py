"""**Touch the target**: the kiosk's engine fixture (the kiosk plan's Task 5, restructured by its
Task 13b), **not a task for an animal**. Real tasks are wl-xtasks', curated with the PI; this one
is test material, so a simulated cage (`tests/_cage.py`) and the demo-mode kiosk (the plan's Task
13) have a touch task to run.

**A touch trial starts with a held touch on a center dot, as an eye trial starts with fixation**
(the PI, 2026-12-07, asked in the UI: "touch starts the trial. A cue appears at center of screen
(like fixation dot), monkey must continue to touch the fixation dot until they make their response
to the target"; "Yes, dot dims = go"; and a finger already resting on the center when the dot
appears "must lift and touch again"):

1. the fixation dot appears at the center (`await_touch`);
2. a new touch on it starts the trial (`task.Touched`, a contact begun in the state);
3. the animal holds it for `fix_hold` (`task.HoldTouch`; `hold_fix`);
4. the target and the distractor appear, mirrored about the center, and the hold goes on for
   `target_hold` (`targets`);
5. go: the dot dims to `go_luminance` -- at the background's, 0 to start, it disappears;
6. the animal lifts and touches the target within `response_deadline` (`go`).

Lifting, or sliding off the dot, before go is a break (`FIXATION_BREAK`, `task.Untouched`): not an
answer and not scored, as leaving fixation before go is on the eye rig. After go, a touch on the
target is `CORRECT` and rewarded, one on the distractor `WRONG_TARGET`, and none by the deadline
`NO_RESPONSE`, which scores wrong (`withholding`: the PI, 2026-12-07, "no-response wrong"). No
eye: a kiosk's animal is head-free and nothing tracks its gaze.

Every number is a setting (the PI, 2026-11-07), each starting where a simulated cage's panel
aims (`_cage.Cage`, which reads these starts to know where the dot, the target and the distractor
are, and how long to hold). **The dot is drawn larger than a finger** (the PI, 2026-12-07: "the
size of the fixation dot should be larger than the finger, so the animal can see it disappear"):
`fix_size` starts at 3°, 30 mm across on a panel 57 cm away, and a kiosk warns when the dot at its
place is not wider than its `finger_mm` (`preflight.finger`).
"""

from wl_xcon.photometry import Gray
from wl_xcon.task import (
    NEITHER,
    NOT_DIFFICULTY,
    SPENT,
    STIMULUS,
    After,
    Choice,
    Counting,
    Disc,
    HoldTouch,
    Meaning,
    On,
    Outcome,
    P,
    Param,
    ReactionTime,
    Reward,
    Show,
    State,
    Stimulus,
    Task,
    Touched,
    Trial,
    Untouched,
    Update,
    Window,
)

#: Why a hold keeps a highest: the state it is held in ends at `touch_bound`, 10 s at the least,
#: so a longer hold cannot finish (`hold-cut-short`, as `tasks/fixation_detection.py` says).
HOLD_WHY_10 = "the state ends at touch_bound, 10 s at the least, so a longer hold cannot finish"
#: Why a luminance is at most 80 cd/m².
WHITE = "white on the default calibration, the published sRGB 80 cd/m² (COL-29)"

FIX = Stimulus("fix", at=(0.0, 0.0),
               looks=Disc(size=P("fix_size"), color=Gray(P("fix_luminance"))))
#: The go: the dot at `go_luminance`, the same size and place, on one uninterrupted presentation.
DIMMED = Disc(size=P("fix_size"), color=Gray(P("go_luminance")))
TARGET = Stimulus("target", at=(P("target_x"), P("target_y")),
                  looks=Disc(size=P("target_size"), color=Gray(P("target_luminance"))))
DISTRACTOR = Stimulus("distractor", at=(P("distractor_x"), P("target_y")),
                      looks=Disc(size=P("target_size"), color=Gray(P("target_luminance"))))

touch = Trial(
    start="await_touch",
    view="direct",
    # The target and the distractor appear in `targets`; a break before go is a fixation break,
    # owed wherever it falls (`task.REPEATED`); no response after go is a miss, counted wrong.
    counting=Counting(after_stimulus=SPENT, appears="targets", withholding=True),
    windows=[
        Window("fix", at=(0.0, 0.0), radius=P("fix_window"), on="fix"),
        Window("target", at=(P("target_x"), P("target_y")), radius=P("target_window"),
               on="target"),
        Window("distractor", at=(P("distractor_x"), P("target_y")), radius=P("target_window"),
               on="distractor"),
    ],
    params=[
        Param("fix_acquisition", unit="s", low=0.0, start=5.0),
        Param("fix_hold", unit="s", low=0.0, high=10.0, start=0.3, why=HOLD_WHY_10),
        Param("target_hold", unit="s", low=0.0, high=10.0, start=0.3, why=HOLD_WHY_10),
        Param("response_deadline", unit="s", low=0.0, start=3.0),
        Param("fix_size", unit="deg", low=0.0, start=3.0),
        Param("fix_window", unit="deg", start=2.5),
        Param("target_window", unit="deg", start=3.0),
        Param("target_x", unit="deg", start=8.0),
        Param("distractor_x", unit="deg", start=-8.0),
        Param("target_y", unit="deg", start=0.0),
        Param("fix_luminance", unit="cd/m2", low=0.0, high=80.0, start=40.0, why=WHITE),
        Param("go_luminance", unit="cd/m2", low=0.0, high=80.0, start=0.0, why=WHITE),
        Param("target_luminance", unit="cd/m2", low=0.0, high=80.0, start=40.0, why=WHITE),
        Param("target_size", unit="deg", low=0.0, start=2.0),
        Param("touch_bound", unit="s", low=10.0, start=10.0,
              why="a bound shorter than the longest hold, 10 s, would end a hold it should not"),
    ],
    states=[
        State(
            "await_touch",
            enter=[Show(FIX)],
            go=[
                On(Touched("fix"), "hold_fix"),
                On(After(P("fix_acquisition")), Outcome.NO_FIXATION),
            ],
        ),
        State(
            "hold_fix",
            go=[
                On(HoldTouch("fix", P("fix_hold")), "targets"),
                On(Untouched("fix"), Outcome.FIXATION_BREAK),
                # A bound check 4 needs, no shorter than any legal `fix_hold`.
                On(After(P("touch_bound")), Outcome.NO_FIXATION),
            ],
        ),
        State(
            "targets",
            enter=[Show(TARGET), Show(DISTRACTOR)],
            go=[
                On(HoldTouch("fix", P("target_hold")), "go",
                   do=[Update("fix", looks=DIMMED)]),
                On(Untouched("fix"), Outcome.FIXATION_BREAK),
                On(After(P("touch_bound")), Outcome.NO_FIXATION),
            ],
        ),
        State(
            "go",
            go=[
                On(Touched("target"), Outcome.CORRECT, do=[Reward("reward_correct")]),
                On(Touched("distractor"), Outcome.WRONG_TARGET),
                On(After(P("response_deadline")), Outcome.NO_RESPONSE),
            ],
        ),
    ],
)

TASK = Task(
    structures={"touch": touch},
    default="touch",
    reaction_time=ReactionTime(
        state="go",
        to=(Outcome.CORRECT, Outcome.WRONG_TARGET),
        note="from entering go, the frame the dot is commanded to dim, to the new touch that "
             "decides",
    ),
    choice=Choice(objects=("target", "distractor"), by="touch"),
    meanings={
        "distractor_x": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
            "the distractor's horizontal position, the target's height")),
        "fix_size": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
            "the fixation dot's diameter, drawn wider than a finger so the animal sees it go")),
        "go_luminance": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
            "the dot's luminance at go; at the background's it disappears")),
        "target_size": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
            "the target's and the distractor's diameter")),
        "touch_bound": Meaning(NOT_DIFFICULTY, NEITHER, note=(
            "how long a hold state waits before ending the trial no_fixation: a bound, never "
            "reached by a finger held or lifted, at least the longest hold")),
    },
)
