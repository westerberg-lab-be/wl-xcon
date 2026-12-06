"""**Touch the target**: the kiosk's engine fixture (the kiosk plan's Task 5), **not a task for an
animal**. Real tasks are wl-xtasks', curated with the PI; this one is test material, so a simulated
cage (`tests/_cage.py`) and the demo-mode kiosk (the plan's Task 13) have a touch task to run.

A target and a distractor appear together, mirrored about the screen's center; touching the
target is `CORRECT` and rewarded, touching the distractor `WRONG_TARGET`, and touching neither
before the deadline `NO_RESPONSE`. A touch is `task.Touched`, which a kiosk's `touch.World`
answers from its panel. No fixation, no eye: a kiosk's animal is head-free and nothing tracks its
gaze.

Every number is a setting (the PI, 2026-11-07), each starting where a simulated cage's panel
aims (`_cage.Cage`, which reads these starts to know where the target and the distractor are).
"""

from wl_xcon.photometry import Gray
from wl_xcon.task import (
    NOT_DIFFICULTY,
    SPENT,
    STIMULUS,
    After,
    Choice,
    Counting,
    Disc,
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
    Window,
)

TARGET = Stimulus("target", at=(P("target_x"), P("target_y")),
                  looks=Disc(size=2.0, color=Gray(P("target_luminance"))))
DISTRACTOR = Stimulus("distractor", at=(P("distractor_x"), P("target_y")),
                      looks=Disc(size=2.0, color=Gray(P("target_luminance"))))

touch = Trial(
    start="choose",
    view="direct",
    counting=Counting(after_stimulus=SPENT, appears="choose"),
    windows=[
        Window("target", at=(P("target_x"), P("target_y")), radius=P("target_window"),
               on="target"),
        Window("distractor", at=(P("distractor_x"), P("target_y")), radius=P("target_window"),
               on="distractor"),
    ],
    params=[
        Param("response_deadline", unit="s", low=0.0, start=3.0),
        Param("target_window", unit="deg", start=3.0),
        Param("target_x", unit="deg", start=8.0),
        Param("distractor_x", unit="deg", start=-8.0),
        Param("target_y", unit="deg", start=0.0),
        Param("target_luminance", unit="cd/m2", low=0.0, high=80.0, start=40.0,
              why="white on the default calibration, the published sRGB 80 cd/m² (COL-29)"),
    ],
    states=[
        State(
            "choose",
            enter=[Show(TARGET), Show(DISTRACTOR)],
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
        state="choose",
        to=(Outcome.CORRECT, Outcome.WRONG_TARGET),
        note="from entering choose, the frame the target and the distractor are commanded, to "
             "the touch that decides",
    ),
    choice=Choice(objects=("target", "distractor"), by="touch"),
    meanings={"distractor_x": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
        "the distractor's horizontal position, the target's height"))},
)
