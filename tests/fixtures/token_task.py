"""**A target and a distractor, scored in tokens**: the task of the sample session with tokens
(`tools/token_session.py`; XC-955), **not a task for an animal** and in no task library. Real tasks are
wl-xtasks', curated with the PI; this one is test material, run only in the simulator, and its
economy was chosen so that a short session meets every kind of token change a rig's session can hold.

Fixate, hold; a target and a distractor appear, mirrored about the center; look at the target and hold
it. **Its tokens**: one for a saccade landing on the target, on that frame (`Token(1, "landed")`), so a
target left before its hold keeps it; one more for a correct trial; two lost for the distractor; none
for no answer. Six at most, and no debt. Every fourth completed trial exchanges them for
`reward_token` a token, up to that size's maximum in the animal's limits. A correct trial also pays
`reward_correct`.
"""

from wl_xcon.photometry import Gray
from wl_xcon.task import (
    OWED,
    After,
    Choice,
    Counting,
    Disc,
    Entered,
    EveryN,
    Exited,
    Hold,
    Mark,
    On,
    Outcome,
    P,
    Param,
    Polar,
    ReactionTime,
    Reward,
    Rewards,
    SaccadeTo,
    Show,
    Size,
    State,
    Stimulus,
    Task,
    Token,
    TokenExchange,
    TokenLook,
    Tokens,
    Trial,
    Window,
)

WHITE = Gray(40.0)
FIX = Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3, color=WHITE))
TARGET = Stimulus("target", at=(10.0, 0.0), looks=Disc(size=1.0, color=WHITE))
DISTRACTOR = Stimulus("distractor", at=(-10.0, 0.0), looks=Disc(size=0.5, color=WHITE))

choice = Trial(
    start="await_fix",
    view="direct",
    # No answer is one counted; a target left before its hold is owed, shown again, so it counts
    # toward no exchange.
    counting=Counting(after_stimulus=OWED, appears="go", withholding=True),
    windows=[
        Window("fix", at=(0.0, 0.0), radius=2.0, on="fix"),
        Window("target", at=(10.0, 0.0), radius=3.0, on="target"),
        Window("distractor", at=(-10.0, 0.0), radius=3.0, on="distractor"),
    ],
    params=[
        Param("fix_acquisition", unit="s", low=0.0, start=4.0),
        Param("fix_hold", unit="s", low=0.0, high=10.0, start=0.3,
              why="the state ends at 10 s, so a longer hold cannot finish"),
        Param("response_deadline", unit="s", low=0.0, start=0.6),
        Param("target_hold", unit="s", low=0.0, high=3.0, start=0.2,
              why="the state ends at 3 s, so a longer hold cannot finish"),
    ],
    states=[
        State("await_fix", enter=[Show(FIX), Mark(4096)], go=[
            On(Entered("fix"), "hold_fix"),
            On(After(P("fix_acquisition")), Outcome.NO_FIXATION, do=[Mark(4100)]),
        ]),
        State("hold_fix", go=[
            On(Hold("fix", P("fix_hold")), "go"),
            On(Exited("fix"), Outcome.FIXATION_BREAK, do=[Mark(4101)]),
            On(After(10.0), Outcome.NO_FIXATION),
        ]),
        State("go", enter=[Show(TARGET), Show(DISTRACTOR), Mark(4097)], go=[
            On(SaccadeTo("target"), "verify", do=[Mark(4098), Token(1, "landed")]),
            On(SaccadeTo("distractor"), Outcome.WRONG_TARGET, do=[Mark(4113)]),
            On(After(P("response_deadline")), Outcome.NO_RESPONSE),
        ]),
        State("verify", go=[
            On(Hold("target", P("target_hold")), Outcome.CORRECT,
               do=[Mark(4099), Mark(4102), Reward("reward_correct")]),
            On(Exited("target"), Outcome.TARGET_BREAK, do=[Mark(4120)]),
            On(After(3.0), Outcome.NO_RESPONSE),
        ]),
    ],
)

TASK = Task(
    name="token_task",
    structures={"choice": choice},
    default="choice",
    reaction_time=ReactionTime(
        state="go", to=("verify", Outcome.WRONG_TARGET),
        note="from entering go, the frame the two are commanded, to the saccade that decides"),
    choice=Choice(objects=("target", "distractor"), by="saccade"),
    rewards=Rewards("animal", (Size("reward_correct"), Size("reward_token")), "reward_correct"),
    tokens=Tokens(
        gain={"correct": 1}, loss={"wrong_target": 2}, max_balance=6, debt=False,
        triggers=(EveryN(4),), exchange=TokenExchange("reward_token", per_token=True),
        look=TokenLook("disc", WHITE, Polar(8.0, 90.0), 0.8, 1.2), debt_warn_trials=20),
    needs_fixed_head=True,
)
