"""Colour pop-out search. The paradigm the vocabulary could not express.

Until 2026-08-31 this task was **unwritable**, twice over. There was no colour, so a
red target among green distractors could not be stated at all; and an array was N
separate `Show` actions, so set size was a change to the *shape* of the task rather
than a value -- a different file for four objects and eight, invisible to live editing.
Both are the commonest manipulations in visual search, which is the lab's programme.

What makes this the pop-out paradigm rather than a collection of shapes: the target
and the distractors differ in **exactly one** feature, and which feature is a
parameter. Swapping `target_appearance` from a red disc to a square turns a colour
pop-out into a shape pop-out between one trial and the next, with the same task
running and the same structure recorded.

`target_appearance` and `distractor_appearance` are isoluminant by construction -- `DKL(lum=0)` --
which is a claim about photometry, so this task **is meant for a measured display calibration that
carries its primaries' spectra** (engine spec §7.3; engine build A2). On the default it runs with
warnings that its colors are only nominally isoluminant and that the panel clips its red and green
(the PI's rulings of 2026-10-11, XC-352's A19 and A20; refused in every kind of session until
then). Its red and green are the PI's 2023 pop-out objects' (Westerberg et al.
2023, Methods, "Task design: Pop-out search"), made isoluminant in the lab's observer, as
contrasts about `BACKGROUND`, the gray the array is shown on (spec §7.5; the engine A2 plan's
Q1). No calibration for our panels exists yet.
"""

from wl_xcon.photometry import DKL, Gray
from wl_xcon.task import (
    After,
    Array,
    Bounded,
    Disc,
    Entered,
    Exited,
    Hold,
    Mark,
    ObjectWindows,
    On,
    Outcome,
    P,
    Param,
    Reward,
    SaccadeTo,
    Show,
    Square,
    State,
    Stimulus,
    EASIER,
    EXPECTED,
    STIMULUS,
    Choice,
    Meaning,
    SPENT,
    Counting,
    ReactionTime,
    Task,
    Trial,
    Window,
)

#: Why a hold keeps a highest: the state it is held in ends at a fixed 10 s (3 s for the target's),
#: so a longer hold cannot finish (the engine C2a plan's O2; `hold-cut-short`).
HOLD_WHY_10 = "the state ends at 10 s, so a longer hold cannot finish"
HOLD_WHY_3 = "the state ends at 3 s, so a longer hold cannot finish"

FIX = Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3, color=Gray(P("fix_luminance"))))

#: A red and a green of equal luminance, as cone contrasts from the background. Equal *by
#: construction* rather than by arithmetic somebody did once: the whole reason DKL is the space
#: this is written in. The PI's 2023 objects, carried over by his published numbers (the engine A2
#: plan's Q1): their cone contrasts (red L +0.27, M -0.54, S -0.94; green L -0.06, M +0.13,
#: S -0.87), computed in another cone set by Cole and Hine's (1992) method, taken as contrasts in
#: the lab's observer about a D65 gray, and L and M moved to the nearest point isoluminant under
#: V_F,10 (by at most 0.022), S kept (computed 2026-10-10). His published lights (their xy)
#: converted against a D65 gray instead would give l_m +0.643 and -0.118.
RED = DKL(lum=0.0, l_m=0.603, s_lm=-0.94)
GREEN = DKL(lum=0.0, l_m=-0.143, s_lm=-0.87)

#: Why a set size keeps a highest (`unbounded-set-size`): a run builds every object and its window
#: before a trial's first frame, so an unbounded one could stall it; 12 is TSK-39's, no guess added.
SET_SIZE_WHY = "a run builds every object before the first frame, so a set size needs a highest"

ARRAY = Stimulus(
    "search",
    at=(0.0, 0.0),
    looks=Array(
        n=P("set_size"),
        radius=P("array_eccentricity"),
        target=P("target_index"),
        looks=P("target_appearance"),
        among=P("distractor_appearance"),
        phase=P("array_rotation"),
    ),
)

#: The gray the array is shown on, D65 at 16 cd/m². RED and GREEN are contrasts about it, and on
#: black they would name no light (engine spec §7.5). The PI's answer to the engine A2 plan's Q1
#: (2026-10-10): the gray at the objects' own luminance, one level for all rigs, the brightest each
#: rig's measured screen makes with a small margin. On sRGB-like primaries at an 80 cd/m² white,
#: RED, made mostly by the red primary with a little green beside it, needs that primary at full
#: drive on a 17.7 cd/m² gray, so 16 leaves 9.4% (computed 2026-10-10); re-set when the panels
#: are measured (XC-310). **Both are just outside the sRGB standard's gamut all the same**: a
#: primary goes negative in each -- RED's blue (-0.006), GREEN's red and blue (-0.0034, -0.0054;
#: computed 2026-10-10) -- so the default's panel clips them, which `check` warns of (XC-352's
#: A20). The fixation point's starting 40 cd/m² stays
#: brighter (Weber +1.5).
BACKGROUND = Gray(16.0)

search = Trial(
    start="await_fix",
    # Direct view, with the detection tasks: the lab's programme runs there.
    view="direct",
    # Its counting table (the engine C2a plan's Appendix B, item 8): a break after the array
    # appears -- leaving the target before its hold, no saccade -- is spent, used up and marked an
    # abort: shown again, the array would repeat its target's color and position within a few
    # trials, which is what priming of pop-out modulates; spent, the sequence stays as drawn. The
    # array appears in `array_on`.
    counting=Counting(after_stimulus=SPENT, appears="array_on"),
    background=BACKGROUND,
    windows=[
        Window("fix", at=(0.0, 0.0), radius=P("fix_window"), on="fix"),
        # One declaration, `set_size` windows. The author cannot write them out,
        # because how many there are is not known until a trial runs.
        ObjectWindows(of="search", radius=P("object_window")),
    ],
    params=[
        Param("fix_acquisition", unit="s", low=0.0),
        Param("fix_hold", unit="s", low=0.0, high=10.0, why=HOLD_WHY_10),
        Param("response_deadline", unit="s", low=0.0),
        Param("target_hold", unit="s", low=0.0, high=3.0, why=HOLD_WHY_3),
        Param("fix_window", unit="deg"),
        # No range (the PI, 2026-11-16, "Hard limits only where impossible"; decisions.md
        # TSK-39): windows that crowd at the values set are warned of by the layout, so a
        # saccade to one distractor is not scored against another unseen (pitfalls P20).
        Param("object_window", unit="deg", start=1.0),
        # Its lowest is 0, a distance; the field is judged where it is set (direct view's
        # ±19.1° vertically), not by a guessed highest.
        Param("array_eccentricity", unit="deg", low=0.0, start=8.0),
        # The manipulation. A value, not a structure -- which is the entire point.
        Param("set_size", unit="objects", low=1, high=12, start=4, why=SET_SIZE_WHY, whole=True),
        # No highest: an index past the array is refused where it is set (`check.laid_out`),
        # against the set size it is set with, and the load holds it at its start, 0.
        Param("target_index", unit="index", low=0, start=0, whole=True),
        #: Randomised between trials so the animal cannot learn positions.
        Param("array_rotation", unit="deg", start=0.0),
        # Feature as a value. Red-among-green and square-among-discs are the same
        # task with a different setting.
        Param(
            "target_appearance",
            unit="appearance",
            choices=(
                Disc(size=1.0, color=RED),
                Disc(size=1.0, color=GREEN),
                Square(size=1.0, color=GREEN),
            ),
        ),
        Param(
            "distractor_appearance",
            unit="appearance",
            choices=(Disc(size=1.0, color=GREEN), Disc(size=1.0, color=RED)),
        ),
        # Absolute luminance, D65 white (the PI, 2026-10-07: "Absolute cd/m²", starting
        # at "40 cd/m²"). Bounded at 80, the default calibration's white (the sRGB
        # standard's), until a measured calibration and V9's brightness cap say otherwise
        # (engine spec §7.1, §7.7).
        Param("fix_luminance", unit="cd/m2", low=0.0, high=80.0, start=40.0,
              why="white on the default calibration, the published sRGB 80 cd/m² (COL-29)"),
    ],
    states=[
        State(
            "await_fix",
            enter=[Show(FIX), Mark(4096)],
            go=[
                On(Entered("fix"), "hold_fix"),
                On(After(P("fix_acquisition")), Outcome.NO_FIXATION, do=[Mark(4100)]),
            ],
        ),
        State(
            "hold_fix",
            go=[
                On(Hold("fix", P("fix_hold")), "array_on"),
                On(Exited("fix"), Outcome.FIXATION_BREAK, do=[Mark(4101)]),
                # Longer than any legal `fix_hold`, as `fixation_detection` says.
                On(After(10.0), Outcome.NO_FIXATION),
            ],
        ),
        State(
            "array_on",
            enter=[Show(ARRAY), Mark(4103)],
            go=[
                On(SaccadeTo("search.target"), "verify", do=[Mark(4098)]),
                # One transition for every distractor there will ever be. Enumerating
                # them would be the same structure-versus-value problem one level
                # down, and would make the measurement this task exists for --
                # target versus distractor -- unavailable.
                On(
                    SaccadeTo("search.distractor"),
                    Outcome.WRONG_TARGET,
                    do=[Mark(4104), Mark(4113)],
                ),
                On(After(P("response_deadline")), Outcome.NO_RESPONSE, do=[Mark(4117)]),
            ],
        ),
        State(
            "verify",
            go=[
                On(
                    Hold("search.target", P("target_hold")),
                    Outcome.CORRECT,
                    do=[Mark(4099), Mark(4110), Mark(4102), Reward("reward_correct")],
                ),
                On(Exited("search.target"), Outcome.TARGET_BREAK, do=[Mark(4120)]),
                # The hold runs its own time, as `fixation_detection` says.
                On(After(3.0), Outcome.NO_RESPONSE, do=[Mark(4117)]),
            ],
        ),
    ],
)


#: How many objects the array shows, in this search: a pop-out search, so it overrides the shared
#: list's "not a difficulty setting" (the PI's confirmation of the engine C1 plan's Appendix B,
#: 2026-10-11; decisions.md TRN-10).
SET_SIZE = Meaning(
    EXPECTED,
    STIMULUS,
    raising=EASIER,
    note="in a pop-out search a denser array makes the odd object stand out more",
    overrides="a pop-out search: a denser array makes the odd object stand out more",
)

#: The task object (engine spec §3.5; engine build C1): a saccade landing on any object of the
#: array is the choice, the target or a distractor, and its reaction time runs from the array's
#: command to it (XC-288 §4.3). Every other setting it declares is on the shared list.
TASK = Task(
    # An engine fixture, not a lab task (those are wl-xtasks'): its name is its file's stem, and it
    # declares no home paradigm and no code (the paradigms design, 2026-12-02, §5.2).
    name="visual_search",
    structures={"search": search},
    default="search",
    reaction_time=ReactionTime(
        state="array_on",
        to=("verify", Outcome.WRONG_TARGET),
        note=(
            "from entering array_on, the frame the array is commanded, to a saccade landing on "
            "an object, the target or a distractor"
        ),
    ),
    choice=Choice(objects=("search.target", "search.distractor"), by="saccade"),
    meanings={"set_size": SET_SIZE},
    # The rig fixes the head, which has no tracking there (the PI, 2026-10-11: "kiosk will be head
    # free, in the rig will be head fixed. we do not have head tracking in the rig"; the engine C1
    # plan's Appendix B, item 31): a warning in any session not declared head-fixed (`RIG_FIXED`).
    needs_fixed_head=True,
)
