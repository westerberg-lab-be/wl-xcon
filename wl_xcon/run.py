"""The trial loop: the framework executing a task's declarative data.

This is the loop S1 §5.1 keeps out of task files. A task declares states and
guarded transitions; this runs them, frame by frame, and asks a `World` whether
each non-temporal guard is satisfied. On a rig the world is hardware; in a
simulated session it is a behaviour agent; in demo mode it is a mouse and keyboard.
**They are peers** (S6 §6) -- the loop cannot tell them apart, which is what makes
a simulated session evidence about the real one.

`After` is the one guard the loop evaluates itself, from elapsed frames, because
time is the loop's own property rather than something the world reports.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Mapping, NamedTuple, NoReturn, Protocol

from wl_xcon import eyecodes as _eyecodes
from wl_xcon.codes import FIXATION_ACQUIRED, FIXATION_END
from wl_xcon.eyecodes import SETTLE_S
from wl_xcon.tokens import TOKEN_ROW
from wl_xcon.task import (
    FIXATION_SETTLE,
    Action,
    After,
    ByHand,
    Entered,
    Exchange,
    Exited,
    Guard,
    Hide,
    Hold,
    HoldTouch,
    Mark,
    On,
    Onscreen,
    Outcome,
    P,
    ReactionTime,
    Reward,
    Score,
    Show,
    Stimulus,
    Token,
    Tolerances,
    Touching,
    Trial,
    Untouched,
    Update,
    actions_of,
    expand_windows,
    placements,
    token_setting,
)


class Fault(Exception):
    """**The world's display failed; the trial ends as `Outcome.FAULT`** (build E's plan, Call 5;
    the engine spec §11.3). Raised by a world's `display` -- `display.Paced`, when the display
    process stalls past `display.STALL_S`, its region is gone, or a layout is too large for its
    slot -- and caught by the trial loop (`_Loop.frame`), so for `run_trial` it is no exception: the
    trial returns, ended `FAULT`, on the frame it was raised. Its sentence says what failed."""


class Interrupted(Exception):
    """**The trial ends as `outcome`, on the frame this is raised** (the kiosk plan's Call 3): raised
    by the per-frame hook (`run_trial`'s `each_frame`) and caught by the trial loop (`_Loop.frame`)
    as `Fault` is, so for `run_trial` it is no exception -- the trial returns, ended `outcome`, with
    nothing drawn on that frame and no guard judged, so no reward of that frame is commanded. A
    kiosk ends a trial so when another animal is confirmed at the screen (`ANIMAL_CHANGED`) or the
    animal walks away (`LEFT`).

    **Built once, before any trial, and raised again in each trial it ends** (the plan's Global
    Constraints: the mid-trial ending raises a prebuilt exception), so ending a trial makes no
    object of its own; the loop lets go of the traceback each raise leaves on it, which would
    otherwise grow by its frames with every trial it ended."""

    def __init__(self, outcome: Outcome) -> None:
        super().__init__(outcome)
        self.outcome = outcome


class World(Protocol):
    """Whatever supplies the signals a guard asks about.

    **Two primitives, and the split is what makes worlds interchangeable.** A world
    reports where gaze is (`in_window`) and whether a discrete event occurred
    (`happened`). It does *not* decide what entering, leaving or holding mean --
    the loop derives those from membership, so those semantics, including the
    staleness policy S5 §4.1 requires, exist exactly once.

    If each world implemented them, the simulator and a mouse would disagree about
    what a hold is, and a person validating a task in demo mode would be validating
    different behaviour from the one the animal gets.
    """

    def in_window(self, window: str, frame: int, eye: str = "both") -> bool:
        """Is gaze inside `window`, for the eye the window declares?

        `eye` is `"both"` for an ordinary conjugate criterion, or `"left"`/`"right"`
        when a window scores one eye. The tracker is binocular, so this is a real
        primitive; and on a stereoscope it is the *correct* one, because under
        dichoptic presentation the non-viewing eye deviates to its phoria rather than
        following the stimulus, and a conjugate estimate averages one eye doing the task
        with one eye not looking at the stimulus (S1a §12).
        """

    def happened(self, guard: Guard, state: str, frame: int) -> bool: ...

    def began(self, state: str, frame: int) -> None:
        """State `state` began, and `frame` is its first: the frame its guards are first asked on
        and its entry actions first drawn, as a hold first counts gaze in it. The start state's is
        frame 1; every other's is the frame after the transition that enters it, **a state entered
        again included**. Which edge entered it is not told: nothing reads it (the PI's answers of
        2026-11-07 leave a rule that does not depend on it).

        **A saccade counts for a state's `SaccadeOnset` only if it began in that state** (XC-410;
        the PI, 2026-10-30: "one that began before the state is anticipatory, as an early response
        would be"), **and for its `SaccadeTo` if the detector puts its eye at rest on `frame` or
        after, wherever its onset fell**: one in flight as the state began counts there for its
        landing, whatever edge entered it (the PI, 2026-11-06, "Count it both ways": "a saccade
        already under way at the go cue counts where it lands"), and one begun in the state comes to
        rest on `frame` or after too, a stop following its onset. So for a `SaccadeTo` XC-410's "it
        must start in the state" decides nothing, and XC-410's own case, a saccade begun the frame
        before a plain timer's state and landing in it, counts where it lands (review 9 of the
        saccade rules, its I1, 2026-11-07; the PI, asked in the UI that day whether a state that
        waits for a saccade to the target counts any saccade whose eye stops there, wherever its
        onset fell: "Yes, count where it lands (Recommended)"). An anticipation begun just before
        the cue counts where it lands when the cue's state asks where the eye lands or an `Exited`
        relays it, though not when a `SaccadeOnset` relays it: **a `SaccadeOnset` counts a saccade
        that begins in its state** (XC-410), and the PI's principle of 2026-11-07 keeps that ("if a
        saccade starts during a cue, before the go period, that would be an early saccade error";
        of a saccade that starts a little before the fixation point goes off, still in the window
        then, and lands on the target just after: "if it is still in the fix window when the fix
        dims (go cue), then it is fine"); the one way of writing a task where such a saccade does
        not count is a state a timer or a completed hold begins whose `SaccadeOnset` edge goes on
        to another state, which gets a warning at load (XC-455, not built yet; waits on that
        item). So a world that remembers a saccade across frames (`gaze.Tracked`) is told here when
        each state begins, and refuses to judge a saccade for a state it was not told of: the loop
        tells the world each state's first frame. A world that draws each event as a guard asks
        for it has nothing to forget, and does nothing.
        """

    def signal(self, frame: int) -> str:
        """The state of the gaze signal: `"ok"`, `"blink"` or `"lost"`.

        Told apart because they are different events with the same appearance in the
        data -- a blink is the animal, tracker loss is the rig -- and scoring both as
        fixation breaks inflates a session's break rate with equipment failure,
        invisibly.
        """
        return "ok"

    def display(self, visible: Mapping[str, Stimulus], frame: int) -> None:
        """What is on the screen this frame.

        Called every frame, before the frame's guards are evaluated, with the
        stimuli a real display would be showing at that moment. On a rig this is
        what draws; in a simulated session it is what the subject can respond to.
        **A display that fails raises `Fault`**, which ends the trial as
        `Outcome.FAULT` on this frame (`_Loop.frame`).

        **Without it the display was not modelled anywhere**, so every check
        inspected the transition graph and none could see that a task was holding
        fixation on a point it had taken down.
        """


class Effects(Protocol):
    """What a trial *does*, as against what a `World` tells it.

    Deliberately not part of `World`. A world answers questions -- where gaze is,
    whether an event happened -- and a task's actions answer none: they strobe a code
    onto the recording clock and open a valve. Folding them together would let a
    world implementation report signals *and* deliver fluid, and the simulator would
    then be one edit away from being able to reward an animal.

    Three methods, matching the actions the vocabulary has that leave the trial: a code, a reward
    and, since the reward structure plan's Task 14, a token, which leaves it for the run's bank.
    `Score` stays the loop's, because it changes no state outside the trial.
    """

    def mark(self, code: int) -> None:
        """Strobe an event code. **Now, not on the next flip** -- see `_emit`."""

    def reward(self, ref: str) -> None:
        """Deliver the reward the trial's size table pays for `ref`.

        By name, because a `Reward` names a size and never a magnitude (S8 §4): the
        implementation resolves it in the table built at the trial's boundary
        (`sizes.Table`; the reward structure's items 3-5), where the task's default size
        holds the rule's pick, refuses a name not in it, and checks the entry's amount
        against its maximum before it charges (`welfare.Rig.reward`,
        `kiosk.Kiosk.charge`).
        """

    def token(self, count: int, frame: int, name: str | None = None) -> None:
        """Gain (`count` above 0) or lose (below) tokens, on `frame`, the frame the `Token`'s edge
        is taken (the token design's §7; the reward structure plan's Task 14). A count, never
        fluid: the run's bank keeps it, by the task's declaration (`task.Tokens`), and an exchange
        it brings about pays through the size table as any reward does. `name`, the `Token`'s, is its
        row's reason (`action:<name>`; the plan's Task 16)."""


@dataclass(frozen=True, slots=True)
class Unwired:
    """No I/O. **Refuses, rather than dropping the action.**

    The default, and the reason it is the default: for five days `_apply` executed
    the display actions and silently discarded `Mark` and `Reward`, so the M1 gate
    ran a thousand trials, strobed no codes and delivered no fluid, and every test
    passed. A dropped action is invisible in exactly the two records that would show
    it -- the recording has no codes to be missing from, and the animal cannot say.
    """

    def _refuse(self, what: str) -> None:
        raise RuntimeError(
            f"a task commanded {what} and no I/O is wired to this trial; the loop "
            f"refuses rather than discarding it. Pass effects=Recorded() for a test, "
            f"or the session's own port for a run"
        )

    def mark(self, code: int) -> None:
        self._refuse(f"event code {code}")

    def reward(self, ref: str) -> None:
        self._refuse(f"reward {ref!r}")

    def token(self, count: int, frame: int, name: str | None = None) -> None:
        self._refuse(f"{count} tokens on frame {frame}")


@dataclass
class Recorded:
    """Marks, rewards and tokens in the order they left the loop, a token with its frame.

    `log` keeps the order for `dio.Simulated`'s reason: the order *is* the contract.
    A `REWARD_COMMANDED` code trailing its own delivery describes a different
    sequence of events from the one that happened.
    """

    log: list = field(default_factory=list)

    def mark(self, code: int) -> None:
        self.log.append(("mark", code))

    def reward(self, ref: str) -> None:
        self.log.append(("reward", ref))

    def token(self, count: int, frame: int, name: str | None = None) -> None:
        self.log.append(("token", count, frame))


@dataclass(frozen=True, slots=True)
class Quiet:
    """A world where nothing ever happens.

    Useful on its own: it proves a trial terminates on its time bounds alone,
    which is the property S1 §9 check 4 exists to make true.
    """

    def in_window(self, window: str, frame: int, eye: str = "both") -> bool:
        return False

    def happened(self, guard: Guard, state: str, frame: int) -> bool:
        return False

    def began(self, state: str, frame: int) -> None:
        return None

    def signal(self, frame: int) -> str:
        return "ok"

    def display(self, visible: Mapping[str, Stimulus], frame: int) -> None:
        return None


@dataclass(frozen=True, slots=True)
class Scripted:
    """A world where named guards fire on given frames.

    Deterministic, so a test can assert a frame count rather than a distribution.
    Frames are counted from the start of the trial, not of the state, because a
    script describes what the animal did and the animal does not know about states.
    """

    at_frame: dict[Guard, int]
    #: Which window gaze occupies on each frame. Membership rather than events,
    #: because entering, leaving and holding are the loop's to derive.
    inside: dict[int, str] = field(default_factory=dict)

    def in_window(self, window: str, frame: int, eye: str = "both") -> bool:
        return self.inside.get(frame) == window

    def happened(self, guard: Guard, state: str, frame: int) -> bool:
        return self.at_frame.get(guard) == frame

    def began(self, state: str, frame: int) -> None:
        """A script fires each guard on the frame it names, in whatever state the trial is in."""
        return None

    def signal(self, frame: int) -> str:
        return "ok"

    def display(self, visible: Mapping[str, Stimulus], frame: int) -> None:
        return None


class Shown(NamedTuple):
    """One stimulus's time on the display.

    `on` is the first frame it was visible and `off` the first frame it was not,
    so a duration is a subtraction and a presentation still up when the trial ended
    has `off is None`. Half-open because the alternative -- last-visible-frame --
    makes every duration an off-by-one waiting to be reported as a result.
    """

    name: str
    on: int
    off: int | None


class Confirmed(NamedTuple):
    """A photodiode reporting a stimulus actually reached the display.

    The realized onset, against which a declared one can be compared. Without it the
    record says what was asked for and nothing about what happened -- and the two
    differ by exactly the amount `After(since=...)` exists to expose.
    """

    patch: str
    frame: int


class Changed(NamedTuple):
    """An `Update` taking effect: which stimulus, and the first frame it differed."""

    name: str
    frame: int


class Placed(NamedTuple):
    """A stimulus as a `Show` put it on the display or an `Update` left it, and the first frame
    it was so (XC-399): what the record turns into where it was, after the trial
    (`record.SessionRecord.trial`), never in a frame. The stimulus as given, its parameters
    unbound: a reference, kept, never copied. **With what reads it as a timeline** (the review of
    XC-399, I3): which action made it, the fields an `Update` set, its presentation, and when that
    presentation went off."""

    stimulus: Stimulus
    frame: int
    #: `"show"` or `"update"`.
    kind: str
    #: The fields an `Update` set, as `Update.changes()` names them, in its order; `()` for a
    #: `Show`.
    changed: tuple[str, ...]
    #: Its presentation: its index in `Result.shown`, the `Show` it belongs to.
    presentation: int
    #: The first frame its presentation was off the display, after a `Hide`, or `None` when it was
    #: on through the trial's last frame -- set as the trial returns (`_drawn`).
    off: int | None = None


@dataclass(frozen=True, slots=True)
class Scored:
    """One scored response inside a trial: what, where, and when."""

    window: str
    scored_as: Outcome
    frame: int


@dataclass(frozen=True, slots=True)
class Result:
    outcome: Outcome | None
    frames: int
    #: Every state this trial entered, in order. A census over many trials turns
    #: this into starvation detection: a state no trial ever entered is either
    #: unreachable in practice or gated on behaviour the animal never produces,
    #: and the static checks cannot tell the difference.
    visited: tuple[str, ...] = ()
    #: Scored responses in the order they happened. Empty for a task that scores
    #: only at the end, which is most of them.
    scored: tuple[Scored, ...] = ()
    #: What was on the display and when. This is the realized timeline, not the
    #: declared one: comparing the two is how a task whose stimulus was up for a
    #: different duration than its author wrote gets caught.
    shown: tuple[Shown, ...] = ()
    #: Every `Update` that took effect, in order.
    changed: tuple[Changed, ...] = ()
    #: Photodiode confirmations, in order: the display as the world reported it.
    confirmed: tuple[Confirmed, ...] = ()
    #: Every `Show` and every `Update` on the screen for a frame or more of the trial, in the order
    #: they did, each with the stimulus as it was drawn from its frame, which action made it and
    #: when its presentation went off (XC-399, `_drawn`): where each stimulus was, which `shown`
    #: and `changed` name but do not say.
    placed: tuple[Placed, ...] = ()
    #: **The trial's first completed hold on its fixation point** (the eye-calibration block's
    #: design §8; `drift`): the frame `FIXATION_ACQUIRED` was strobed for it, its settle run, and
    #: the frame it completed on, `FIXATION_END`'s, whatever the trial did after; `None` for a
    #: trial with no such hold, one whose every hold on the point broke, and a loop not asked to
    #: strobe the codes (`run_trial`'s `fixation_codes`).
    fixation: tuple[int, int] | None = None
    #: **The trial's reaction time as two frames** (`task.ReactionTime`; `rig_rt_s`): the frame it
    #: entered the state the definition names, and the frame it left it for one of the endings
    #: named, the first time it did; `None` for a trial that never did, and a loop given no
    #: definition (`run_trial`'s `timed`).
    reaction: tuple[int, int] | None = None


def rig_rt_s(result: Result, frame_period: float) -> "float | None":
    """**The rig's own reaction time for a trial, in seconds**, its line's `rig_rt_s` (the PI,
    2026-12-06; XC-953): the frames of `Result.reaction` from one to the other, at `frame_period`;
    `None` where there was none. Between trials. What it is and is not: `SessionRecord.trial`."""
    if result.reaction is None:
        return None
    began, left = result.reaction
    return (left - began) * frame_period


def _resolve(value: float | P, values: dict[str, float]) -> float:
    """A parameter reference against this trial's bound values.

    **Missing is an error, never a default.** A timeout that silently became 0.0
    would abort every trial immediately -- and that reads as an animal who will not
    work, not as a bug, which is the most expensive way for this to fail.

    **On the trial loop's path** (every `After` and `Hold` a frame evaluates), so the refusal's
    message is built by `_unbound`, as it raises (XC-414).
    """
    if isinstance(value, P):
        if value.name not in values:
            _unbound(value.name)
        return values[value.name]
    return value


def _zero(seconds: "float | P", values: dict[str, float]) -> bool:
    """Whether a wait of `seconds` lasts no frame (TSK-78): 0 or less at `values`, between trials
    (`_Loop.passes`). A setting with no value, or with a value that is no number, is no zero."""
    if isinstance(seconds, P):
        if seconds.name not in values:
            return False
        seconds = values[seconds.name]
    return isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds <= 0


def _unbound(name: str) -> NoReturn:
    """`_resolve`'s refusal, its message built as it is raised, never on a frame that resolves."""
    raise KeyError(
        f"no value bound for parameter {name!r}; a trial runs against "
        f"a resolved parameter set, not a partially resolved one"
    )


def _apply(
    actions: "list[Action]",
    visible: "dict[str, Stimulus]",
    shown: "list[Shown]",
    open_at: "dict[str, int]",
    changed: "list[Changed]",
    placed: "list[Placed]",
    frame: int,
) -> None:
    """Execute the display actions among `actions`, effective from `frame`.

    **A display action decided while processing frame N takes effect on frame N+1.**
    The loop chooses during a frame what the *next* flip will carry; recording it as
    though it were already visible would build the one-frame lie into every realized
    duration this system reports, and reporting durations honestly is most of why it
    exists.

    **Each `Show` and `Update` keeps the stimulus it drew** (`placed`, XC-399), a reference
    beside the name `shown` and `changed` keep, at the same transitions: nothing is resolved
    here, and the record says where it was after the trial.

    Non-display actions are not this function's business: `Score` is the loop's and
    `Mark` and `Reward` are `_emit`'s, on a different clock -- see there.

    **On the frame an edge is taken** (`_Loop._take`), so it builds the records it keeps and the
    stimulus an `Update` leaves, and nothing else (XC-414): the actions are walked by index, and a
    refusal's message is built by `_refused`, as it raises.
    """
    index = 0
    while index < len(actions):
        action = actions[index]
        index += 1
        if isinstance(action, Show):
            name = action.stimulus.name
            if name in visible:
                _refused(name, "is already on the display; two live stimuli under one name would "
                               "make Hide and Update ambiguous")
            visible[name] = action.stimulus
            open_at[name] = len(shown)
            shown.append(Shown(name, frame, None))
            placed.append(Placed(action.stimulus, frame, "show", (), open_at[name]))
        elif isinstance(action, Hide):
            if action.stimulus not in visible:
                _refused(action.stimulus, "is not on the display, so it cannot be hidden")
            del visible[action.stimulus]
            at = open_at.pop(action.stimulus)
            was = shown[at]
            shown[at] = Shown(was.name, was.on, frame)
        elif isinstance(action, Update):
            if action.stimulus not in visible:
                _refused(action.stimulus, "is not on the display, so it cannot be updated")
            changes = action.changes()
            visible[action.stimulus] = replace(visible[action.stimulus], **changes)
            changed.append(Changed(action.stimulus, frame))
            placed.append(Placed(visible[action.stimulus], frame, "update", tuple(changes),
                                 open_at[action.stimulus]))


def _refused(name: str, why: str) -> NoReturn:
    """`_apply`'s refusal of an action, its message built as it is raised."""
    raise ValueError(f"stimulus {name!r} {why}")


def _drawn(placed: "list[Placed]", shown: "list[Shown]", last: int) -> "tuple[Placed, ...]":
    """What the trial drew, as it returns -- once, never in a frame (XC-399): each placement that
    took effect by its last frame, with the first frame its presentation was off. **A `Show` or
    `Update` on an edge to an outcome** takes effect on the frame after the last, so it was never
    on the screen and is left out (the review's I2); **a `Hide` there** leaves its presentation on
    through the last frame, so its `off` is `None`, as a presentation still up at the end. **A
    placement its presentation's `Hide` took effect with** -- a `Show` and a `Hide`, or an `Update`
    and a `Hide`, on one transition -- was on the screen for no frame, and is left out too (the
    re-review's minor 2). A `Show` and an `Update` on one frame stay two placements: the first was
    so for no frame, which the `Update` at its frame says."""
    kept = []
    for place in placed:
        if place.frame > last:
            continue
        off = shown[place.presentation].off
        if off is not None and off <= place.frame:
            continue
        kept.append(place._replace(off=off if off is not None and off <= last else None))
    return tuple(kept)


def _emit(actions: "list[Action]", effects: "Effects",
          placed_words: "tuple[tuple[object, tuple[int, ...]], ...]" = (), frame: int = 1,
          counts: "tuple[tuple[Token, int], ...]" = (), shown: "TokenShow | None" = None) -> None:
    """Execute the actions that leave the machine, **on this frame, not the next**.

    The one-frame rule `_apply` follows is a fact about a display: what the loop
    decides during frame N is carried by the flip that ends it. It is not a fact
    about a digital line. A strobe written while frame N is processed is on the wire
    during frame N, so recording it as N+1 would be a lie in the opposite direction
    from the one `_apply` exists to prevent.

    That the two differ is not a wrinkle to smooth over -- it is the gap the
    photodiode measures and `After(since=Onscreen(...))` exposes. `FIX_ON` strobed at
    N with the point visible at N+1 is what actually happens, and a system reporting
    them as simultaneous would be hiding its own display latency inside its own
    event stream.

    On the frame an edge is taken, so the actions are walked by index (XC-414).

    **`placed_words` are the fixation point's `TARGET_POSITION` words** (`eyecodes.target_words`,
    built between trials): an action among them that puts the point up or moves it strobes its
    words here, with it, unbroken, as a `Mark` strobes its code -- found by identity, so nothing is
    built. Empty unless the trial strobes the eye-calibration codes (`run_trial`'s
    `fixation_codes`).

    **A `Token` leaves with `frame`**, the frame its edge is taken on (the reward structure plan's
    Task 14), at its count in `counts` (`_token_counts`, built between trials: its setting's value
    where the trial's values give one, else its own), found by identity, so nothing is built. **An
    `Exchange` is refused here**: it is paid in a trial only by the Rust trial engine (the plan's
    call 5), and a task declaring the cash-out that carries it is refused at load on this loop, so
    one reaching it is a fault, never a cash-out quietly dropped.

    **And its code, on the same frame** (the token design's §10; the reward structure plan's Task
    18): given the trial's tokens on the screen (`shown`), `TOKEN_GAINED` where the bank's balance
    rose and `TOKEN_LOST` where it fell, after the bank took the count -- one code for each `gain`
    or `loss` row, none for a change the maximum or the task's debt rule refused whole. Two integers
    compared; nothing built.
    """
    index = 0
    while index < len(actions):
        action = actions[index]
        index += 1
        if isinstance(action, Mark):
            effects.mark(action.code)
        elif isinstance(action, Reward):
            effects.reward(action.ref.name)
        elif isinstance(action, Token):
            counted = 0
            while counts[counted][0] is not action:
                counted += 1
            if shown is None:
                effects.token(counts[counted][1], frame, name=action.name)
            else:
                before = shown.bank.balance
                effects.token(counts[counted][1], frame, name=action.name)
                after = shown.bank.balance
                if after > before:
                    effects.mark(shown.gained)
                elif after < before:
                    effects.mark(shown.lost)
        elif isinstance(action, Exchange):
            raise RuntimeError(_EXCHANGE_REFUSED)
        placed = 0
        while placed < len(placed_words):
            if placed_words[placed][0] is action:
                words = placed_words[placed][1]
                word = 0
                while word < len(words):
                    effects.mark(words[word])
                    word += 1
                break
            placed += 1


@dataclass(frozen=True, slots=True)
class TokenShow:
    """**The run's tokens in a trial** (the token design's §8 and §10; the reward structure plan's
    Task 18), built between trials by the session: `rows`, one stimulus for each count from 0 to the
    most the bank can hold this trial (`tokens.row`), the frame drawing the one at `max(balance, 0)`
    (the plan's Call 8); `bank`, the run's bank, whose `balance` a frame reads; and `gained` and
    `lost`, the codes the allocation gives `TOKEN_GAINED` and `TOKEN_LOST`, strobed as a `Token`
    changes the balance (`_emit`). The count is never a task's setting or a stimulus's value: the
    screen and the record read one bank."""

    rows: "tuple[Stimulus, ...]"
    bank: object
    gained: int
    lost: int


#: **What `payments` names an exchange by** (the reward structure plan's Task 14; the controller's
#: ruling F41): an `Exchange`, and a positive `Token`, which can fill a row on the Rust engine, may
#: pay the task's exchange in the trial, so each counts as one payment of it. A size's name has no
#: ':', so no size is named this.
EXCHANGED = "tokens:exchange"

#: Why `_emit` refuses an `Exchange` on this loop.
_EXCHANGE_REFUSED = ("an Exchange reached the Python trial loop, which cannot pay one in a trial: "
                     "the animal's cash-out is paid only by the Rust trial engine (the reward "
                     "structure plan's call 5), and a task declaring CashOut() is refused at load "
                     "on this loop")


def _token_counts(trial: Trial, values: dict) -> "tuple[tuple[Token, int], ...]":
    """**Each `Token` of `trial` with the count it gains or loses this trial**: its setting's value
    in `values` (`task.token_setting`; the controller's ruling F16), else its own count. Between
    trials, so a frame finds a token's count by identity and builds nothing. A setting's value that
    is not a whole number is refused here, before the trial's first frame."""
    found = []
    for _, action in actions_of(trial):
        if not isinstance(action, Token):
            continue
        setting = token_setting(action.name)
        count = values.get(setting, action.count)
        if isinstance(count, bool) or not isinstance(count, (int, float)) or count != int(count):
            raise ValueError(f"setting {setting!r} is {count!r}, and a token count is a whole "
                             f"number")
        found.append((action, int(count)))
    return tuple(found)


class _PaidOnly:
    """What `payments` gives the loop as its world and its effects: each reward, by name, as paid,
    and each positive token as a payment of the exchange (`EXCHANGED`)."""

    def __init__(self) -> None:
        self.paid: list[str] = []

    def began(self, state: str, frame: int) -> None:
        pass

    def mark(self, code: int) -> None:
        pass

    def reward(self, ref: str) -> None:
        self.paid.append(ref)

    def token(self, count: int, frame: int, name: str | None = None) -> None:
        if count > 0:
            self.paid.append(EXCHANGED)


def payments(trial: Trial) -> "tuple[tuple[str, ...], dict[str, tuple]]":
    """**Every reward a trial of `trial` can pay, and where**: the rewards paid as it starts, and
    for each state, each of its edges as `(the rewards paid as it is taken, where it goes)`, a
    state's name or an `Outcome`. An edge's are its own and those of the state it enters.

    **Read off the loop itself** (`_Loop`), which takes each edge of `trial` in turn (`_take`), so
    what is counted here is what a trial pays, by one rule: the loop pays through `_emit` alone, as
    a trial starts, as an edge is taken and as a state is entered, and nothing is paid as a state is
    left, by a grace running out, or as a trial ends or hangs. The trial taken through it is
    `trial` with its rewards and its edges alone, every edge a plain wait, so one edge is taken at a
    time whatever the settings' values. Between trials only: it builds a trial.

    **And where it may pay an exchange** (`EXCHANGED`; the reward structure plan's Task 14): an
    `Exchange`, the animal's cash-out, and a `Token` gaining tokens at its own count, which can fill
    a row, each count as one exchange paid where it is, so the most a trial pays is never too few;
    a `Token` losing tokens pays nothing."""
    def kept(actions: list) -> list:
        return [Reward(EXCHANGED) if isinstance(do, Exchange) else do for do in actions
                if isinstance(do, (Reward, Token, Exchange))]

    plain = replace(trial, windows=[], params=[], tolerances=Tolerances(), states=[
        replace(state, enter=kept(state.enter),
                go=[replace(edge, guard=After(1.0), do=kept(edge.do)) for edge in state.go])
        for state in trial.states])
    paying = _PaidOnly()
    loop = _Loop(plain, paying, 1.0, None, paying, None)
    start, taken = tuple(paying.paid), {}
    for state in plain.states:
        edges = []
        for edge in state.go:
            paying.paid.clear()
            ended = loop._take(edge, 1)
            edges.append((tuple(paying.paid), loop.ended_as if ended else loop.current.name))
        taken[state.name] = tuple(edges)
    return start, taken


#: **The longest trial** (engine spec §6.8), in seconds: a trial that reaches it without an
#: outcome ends there as a hang (`Result.outcome` `None`), which `taskd` records as `hang` and
#: counts as a missed acquisition (`task.HANG_COUNTS_AS`; the PI, 2026-10-11, XC-287). Five
#: minutes; longer presentations are the continuous mode's (§13.6).
LONGEST_TRIAL_S = 300.0


def longest_trial_frames(frame_period: float) -> int:
    """`LONGEST_TRIAL_S` in whole frames at `frame_period` (engine spec §6.8: "the loop's frame cap
    derived from 300 s at the session's rate"), to the nearest frame: 72,000 at 240 Hz and 36,000
    at 120 Hz."""
    return round(LONGEST_TRIAL_S / frame_period)


def run_trial(
    trial: Trial,
    world: World,
    frame_period: float,
    max_frames: int | None = None,
    values: dict[str, float] | None = None,
    effects: "Effects | None" = None,
    each_frame: "Callable[[int], None] | None" = None,
    fixation_codes: bool = False,
    by_hand: "Callable[[bool], bool] | None" = None,
    tokens: "TokenShow | None" = None,
    timed: "ReactionTime | None" = None,
) -> Result:
    """Run one trial to its outcome.

    **`max_frames` is the longest trial** (engine spec §6.8), `longest_trial_frames` at this
    frame period unless a caller gives its own: five minutes at the session's rate, where the
    100,000 frames it was until engine build C2a were about 417 s at 240 Hz. A well-formed task
    reaches it only through a state declared `unbounded=True` -- check 4 proves every other wait
    bounded -- or a bound longer than five minutes, or a chain of bounded states, or a cycle among
    them, whose waits add up to more; the trial then ends with no outcome, a hang.

    `effects` is where marks and rewards go. It defaults to `Unwired`, which refuses:
    a task that commands neither never touches it, and one that does may not have the
    command quietly dropped.

    **`each_frame`, the loop's one per-frame hook** (P4d-2b spec §5.1): called with
    the frame's number first thing on every frame -- before the display, before any
    guard, and on a frame the gaze signal was lost -- so what it does happens in the
    frame it names. `taskd.Session` passes its mark check, which strobes an
    operator's mark in the frame it arrives. **Hot path**: whatever is passed must
    not block, log or allocate when there is nothing to do; this loop does not check.
    **It may end the trial** by raising `Interrupted`, on that frame, before it is drawn.

    **`fixation_codes` strobes the eye-calibration codes** through `effects` (`eyecodes`; the
    eye-calibration codes design, 2026-12-08): the fixation point's `TARGET_POSITION` as it is put
    up or moved, `FIXATION_ACQUIRED` once a hold on its window has settled, and `FIXATION_END` as
    that hold completes. **`taskd` asks for them in every session of one animal**, so every task it
    runs strobes them with no line of its own; never in a kiosk lane, whose animal no eye tracker
    reads, and a census, which strobes nothing, does not.

    **`tokens` is the run's row of tokens on the screen** (`TokenShow`; the token design's §8, the
    reward structure plan's Task 18): each frame draws the stimulus its bank's balance picks, and
    each `Token` strobes its code as the bank takes it (`_emit`). `None`, a trial of a task with no
    tokens, or a bare trial, draws no row and strobes no token code.

    **`by_hand` is the calibration key** (`task.ByHand`; the eye-calibration block's design §3):
    asked on **every** frame, after `each_frame` (which reads the press off the mark socket) and
    **before the gaze signal's test**, so a press is taken while no eye is tracked, and told whether
    the state the trial is in waits on a `ByHand`. It takes any press waiting, whatever its answer:
    `True`, given `True`, takes the state's first `ByHand` edge on that frame, before any other of
    its edges is judged; given `False`, a press is taken and pays nothing, so a press made in a state
    that does not wait on the key never carries into a later one that does (the Task 7 review's I1:
    a press with nothing on the screen ended a later dot `CORRECT`). `None`, the default, reads no
    press, and a `ByHand` edge never fires. **Hot path**, as `each_frame` is: it must not block, log
    or allocate.

    **`timed` is the task's reaction time** (`Task.reaction_time`): the frames it ran from and to
    are kept as its edges are taken (`Result.reaction`), two numbers the loop already holds.
    `None`, a bare trial, keeps none.
    """
    if max_frames is None:
        max_frames = longest_trial_frames(frame_period)
    loop = _Loop(trial, world, frame_period, values, effects, each_frame, fixation_codes,
                 by_hand, tokens, timed)
    # Frames counted, not iterated: this runs every frame of the trial, so its own code builds
    # nothing either (XC-414), and anything a frame builds is `_Loop.frame`'s, where it is measured.
    frame = 1
    while frame <= max_frames:
        if loop.frame(frame):
            return loop.result(loop.ended_as, frame)
        frame += 1
    return loop.result(None, max_frames)


class _Loop:
    """**One trial's loop**: what `run_trial` builds before the trial's first frame, and `frame`,
    one frame of it -- a function of its own so that a frame is what can be measured
    (`tests/test_gaze.py`, XC-414).

    **A frame builds nothing** (CLAUDE.md: "Inside trial loops: no allocation"). Every container a
    frame writes is built here, between trials, holding every key it ever will -- the membership of
    each window the world is asked about, whether each window a guard names is inside, the frame
    each hold began (`None` for none running), the frame each `since` clock started (`None` until
    it does) -- and a frame overwrites values. The windows' insides are two dicts the frames take in
    turn, this frame's becoming the next one's previous, as a fresh dict a frame used to be. Every
    walk is by index, so not even an iterator is made. **An edge taken is `_take`'s**, which builds
    the trial's record of it (`_apply`): never called on a frame that takes none. The trial's
    `Result` is built as it returns (`result`), after its last frame.
    """

    def __init__(
        self,
        trial: Trial,
        world: World,
        frame_period: float,
        values: "dict[str, float] | None",
        effects: "Effects | None",
        each_frame: "Callable[[int], None] | None",
        fixation_codes: bool = False,
        by_hand: "Callable[[bool], bool] | None" = None,
        tokens: "TokenShow | None" = None,
        timed: "ReactionTime | None" = None,
    ) -> None:
        self.world = world
        self.frame_period = frame_period
        self.effects = Unwired() if effects is None else effects
        self.each_frame = each_frame
        #: **The calibration key** (`run_trial`'s `by_hand`), and each state's first `ByHand` edge,
        #: `None` where it waits on none: built here, between trials, so a frame reads a key. Asked
        #: every frame, so a press in a state that does not wait on it is taken there, for nothing.
        self.by_hand = by_hand
        self.by_hand_edges: "dict[str, On | None]" = {
            state.name: next((edge for edge in state.go if isinstance(edge.guard, ByHand)), None)
            for state in trial.states
        }
        #: The values a frame resolves against: the trial's own, read as a frame reads them
        #: (`values or ...`), or this, one empty dict for the trial rather than a new one a frame.
        self.values = values
        self.no_values: dict[str, float] = {}
        bound = values or self.no_values
        self.by_name = {state.name: state for state in trial.states}
        #: **Each state's pass** (TSK-78; the pop-out revision's §3 item 5, the PI's "on one frame"):
        #: its first plain `After` (no `since`) whose seconds resolve to 0 or less at this trial's
        #: values, else `None`. An edge entering a state with one takes it on the same frame
        #: (`_take`), so a zero `go_delay` puts the array and the go on one frame. Built here,
        #: between trials, so a frame that takes a pass reads it by key and builds nothing. A wait
        #: naming a setting with no value is no pass: the frame that judges it refuses, as
        #: `_resolve` always has.
        self.passes: "dict[str, On | None]" = {
            state.name: next((
                edge for edge in state.go
                if isinstance(edge.guard, After) and edge.guard.since is None
                and _zero(edge.guard.seconds, bound)), None)
            for state in trial.states
        }
        self.current = self.by_name[trial.start]
        self.entered_at = 0
        self.visited = [self.current.name]
        self.scored: list[Scored] = []
        #: Window membership on the previous frame, so entering and leaving are edges
        #: rather than states (but for a state's first judged frame, `fresh`), and the frame a
        #: hold began, so leaving restarts it.
        tracked = {
            guard.window
            for state in trial.states
            for edge in state.go
            if isinstance(edge.guard, (Entered, Exited, Hold))
            for guard in (edge.guard,)
        }
        # An array's windows do not exist until `n` is bound, so aliases -- `<of>.target`
        # and `<of>.distractor` -- are resolved here against this trial's values. A
        # saccade guard reaches the world directly, which judges an alias by the objects it
        # names itself (`gaze.Tracked.happened`); membership is derived by the loop, so an
        # unresolved alias is simply never satisfied and the animal fixates the target while
        # the task waits forever.
        declared, aliases = expand_windows(trial, bound)
        # Which eye each window scores. A window that declares one and is asked about
        # the conjugate estimate is a criterion nobody applied.
        eyes = {window.name: window.eye for window in declared}
        asked = {
            name: aliases.get(name, (name,))
            for name in tracked
        }
        tracked = {concrete for names in asked.values() for concrete in names}
        # **And an array's aliases follow it** (XC-402): an `Update` can change its set size or its
        # target, and with them which objects `<of>.target` and `<of>.distractor` name. Every
        # placement the array can be drawn in is built now (`task.placements`), each with what it
        # makes of the aliases a guard here asks; the frame loop switches `asked` to the one on the
        # display, as `gaze.Tracked` switches the windows. Every object any of them can name is
        # asked of the world every frame -- one with no window where the array is drawn is outside
        # it -- and every window any of them builds has its eye.
        arrays = []
        for of, options in placements(trial, bound).items():
            switches = []
            for placement in options:
                members = {alias: concretes for alias, concretes in placement.members.items()
                           if alias in asked}
                switches.append((placement, members))
                tracked.update(concrete for concretes in members.values() for concrete in concretes)
                for name, window in placement.windows.items():
                    if window is not None:
                        eyes.setdefault(name, window.eye)
            if any(members for _, members in switches):
                arrays.append((of, tuple(switches)))
        self.arrays = tuple(arrays)
        self.drawn: dict[str, object] = {of: None for of, _ in arrays}
        self.asked = asked
        #: Each name a guard asks about, in `asked`'s order; each window the world is asked about,
        #: in the order the frames have always asked (the set's), with the eye it scores.
        self.names = tuple(asked)
        self.concretes = tuple(tracked)
        self.concrete_eyes = tuple(eyes.get(name, "both") for name in self.concretes)
        self.membership: dict[str, bool] = dict.fromkeys(self.concretes, False)
        self.was_inside: dict[str, bool] = dict.fromkeys(asked, False)
        self.inside_now: dict[str, bool] = dict.fromkeys(asked, False)
        self.holding_since: "dict[str, int | None]" = dict.fromkeys(asked)
        #: **Whether the state's first judged frame is still to come**: set as a state is entered
        #: (`_take`), cleared on the next frame that derives gaze edges, so one frozen inside a
        #: grace leaves it set. On that frame an eye already inside a window has entered it
        #: (EYE-30). The start state's is set too, as `was_inside` starting all `False` makes it.
        self.fresh = True
        #: **A touch hold and its break, derived as gaze's are** (the PI, 2026-12-07; `HoldTouch`,
        #: `Untouched`): each window one of them names, the loop's question for it built once
        #: (`Touching`, asked of the world every frame as `in_window` is for gaze), whether a
        #: finger was down inside it on the frame before and is now, and the frame its hold began.
        touched = tuple(dict.fromkeys(
            edge.guard.window
            for state in trial.states
            for edge in state.go
            if isinstance(edge.guard, (HoldTouch, Untouched))))
        self.touch_names = touched
        self.touch_asks = tuple(Touching(name) for name in touched)
        self.was_touching: dict[str, bool] = dict.fromkeys(touched, False)
        self.touching_now: dict[str, bool] = dict.fromkeys(touched, False)
        self.touch_since: "dict[str, int | None]" = dict.fromkeys(touched)

        #: When each `since` guard fired, per state entry. Reset on every transition,
        #: because a clock started in one state saying something about a later one is
        #: the same defect as a hold clocked from the wrong zero. Every `since` the trial's
        #: edges have is a key from the start, `None` until its clock starts.
        self.clocks = tuple(dict.fromkeys(
            since
            for state in trial.states
            for edge in state.go
            if (since := getattr(edge.guard, "since", None)) is not None
        ))
        self.started_at: "dict[Guard, int | None]" = dict.fromkeys(self.clocks)
        self.confirmed: list[Confirmed] = []
        self.visible: dict[str, Stimulus] = {}
        self.shown: list[Shown] = []
        self.open_at: dict[str, int] = {}
        self.changed: list[Changed] = []
        self.placed: list[Placed] = []
        # **The eye-calibration codes' plan** (`eyecodes`), built here, between trials: the
        # fixation window, the hold guard on it in each state (`None` where a state holds none),
        # the `TARGET_POSITION` words of each action that puts the point up or moves it, and
        # whether the hold now running has been acquired (`FIXATION_ACQUIRED` strobed for it).
        # **The settle is a console setting** (`task.FIXATION_SETTLE`, on every task that fixates;
        # the PI's rule of 2026-11-07), read once here at the trial's values, so a frame compares
        # two floats and a change takes effect at the next trial; where the values hold none, as a
        # bare trial's do, its start, `SETTLE_S`.
        fixed = _eyecodes.fixation(trial) if fixation_codes else None
        self.fix_settle = float(bound.get(FIXATION_SETTLE, SETTLE_S))
        # Each state's hold on any window scoring the fixation point (`eyecodes.fixation_holds`):
        # the acquisition window's, or a tighter one's around the same point.
        self.fix_holds: "dict[str, Hold | None]" = _eyecodes.fixation_holds(trial, fixed)
        self.fix_hold: "Hold | None" = self.fix_holds[self.current.name]
        self.fix_words = () if fixed is None else _eyecodes.target_words(trial, fixed, bound)
        self.fix_acquired = False
        # **The trial's first completed fixation hold** (`Result.fixation`), as two frames, 0 for
        # none, so a frame stores an int and builds no pair: the frame the hold now running was
        # acquired on, and the first completed hold's two.
        self.fix_from = 0
        self.fixed_from = 0
        self.fixed_to = 0
        # **The trial's reaction time** (`Result.reaction`), as two frames, `timed_to` 0 for none:
        # stored by `_take` as the edge that ends it is taken.
        self.timed = timed
        self.timed_from = 0
        self.timed_to = 0
        # **Each token's count this trial** (`_token_counts`), read once here at the trial's values,
        # so a frame finds it by identity and a change takes effect at the next trial.
        self.token_counts = _token_counts(trial, bound)
        # **The row of tokens** (`TokenShow`): on the display from frame 1, under its own name,
        # first, so a task's stimuli are drawn over it where they meet; each frame puts up the one
        # stimulus of those built for it that its bank's balance picks (`frame`).
        self.tokens = tokens
        self.token_rows: "tuple | None" = None
        self.token_bank = None
        if tokens is not None:
            self.token_rows, self.token_bank = tokens.rows, tokens.bank
            balance = tokens.bank.balance
            self.visible[TOKEN_ROW] = tokens.rows[balance if balance > 0 else 0]
        # The display. The start state's entry actions run before the loop, so what
        # they put up is visible on frame 1 -- the same one-frame rule every other
        # entry action follows, counted from a notional frame 0. And frame 1 is the
        # start state's first, which the world is told (`World.began`, XC-410).
        world.began(self.current.name, 1)
        _apply(self.current.enter, self.visible, self.shown, self.open_at, self.changed,
               self.placed, 1)
        _emit(self.current.enter, self.effects, self.fix_words, 1, self.token_counts, tokens)

        # Two independent graces, in frames. `None` is enforcement switched off.
        def _grace(value) -> "int | None":
            if value is None:
                return None
            return _resolve(value, bound) / frame_period

        self.graces = {
            "blink": (_grace(trial.tolerances.blink), Outcome.BLINK_BREAK),
            "lost": (_grace(trial.tolerances.tracker_lost), Outcome.TRACKER_LOST),
        }
        self.interrupted_for = 0
        self.interruption = "ok"
        #: How the trial ended, once `frame` says it has.
        self.ended_as: Outcome | None = None

    def frame(self, frame: int) -> bool:
        """Run frame `frame`; `True` when the trial ended on it, how in `ended_as`."""
        if self.each_frame is not None:
            # **The hook may end the trial here** (`Interrupted`; the kiosk plan's Call 3), before
            # the frame is drawn or any guard judged, as a display's `Fault` below does. A `try`
            # costs a frame nothing until it raises.
            try:
                self.each_frame(frame)
            except Interrupted as interrupted:
                interrupted.__traceback__ = None
                self.ended_as = interrupted.outcome
                return True
        world = self.world
        visible = self.visible
        # **The row of tokens shows the bank's count** (Call 8): the stimulus built for its balance,
        # 0 at or below zero, put up under its name before the display is told, so a token taken on
        # an edge of the frame before shows from this one, as anything an edge puts up does. A key
        # the dict holds, given an object built between trials: nothing built.
        token_rows = self.token_rows
        if token_rows is not None:
            count = self.token_bank.balance
            visible[TOKEN_ROW] = token_rows[count if count > 0 else 0]
        # **A display that failed ends the trial here, as `FAULT`** (build E's plan, Call 5): no
        # exception leaves `run_trial` for it, and no guard of this frame is judged. A `try` costs
        # a frame nothing until it raises.
        try:
            world.display(visible, frame)
        except Fault:
            self.ended_as = Outcome.FAULT
            return True
        # The aliases of what this frame draws (XC-402), on the frame the world's windows switch:
        # one identity test per array that has aliases asked, and a switch overwrites keys `asked`
        # already has.
        arrays = self.arrays
        index = 0
        while index < len(arrays):
            of, switches = arrays[index]
            index += 1
            stimulus = visible.get(of)
            if stimulus is None or stimulus is self.drawn[of]:
                continue
            self.drawn[of] = stimulus
            option = 0
            while option < len(switches):
                placement, members = switches[option]
                option += 1
                if placement.draws(stimulus):
                    self.asked.update(members)
                    break
        # **The calibration key, before the gaze signal's test** (`task.ByHand`; the eye-calibration
        # block's design §3), so a press is taken while no eye is tracked: asked every frame, told
        # whether this state waits on it, and its edge taken on this frame, before any other edge
        # is judged. A press in a state that does not wait is taken all the same, and pays nothing.
        by_hand = self.by_hand
        if by_hand is not None:
            pressed = self.by_hand_edges[self.current.name]
            if by_hand(pressed is not None) and pressed is not None:
                return self._take(pressed, frame)
        frame_period = self.frame_period
        elapsed = (frame - self.entered_at) * frame_period
        bound = self.values or self.no_values
        holding = self.holding_since
        names = self.names

        # The gaze signal, before anything reads membership. An interruption within
        # its grace **freezes** the trial's view of gaze rather than lapsing it: the
        # blind frames are not counted toward a hold, so a hold spanning a forgiven
        # stall completes later than an uninterrupted one. Counting them would report
        # a hold nobody observed (S5 4.1); restarting would punish the animal for the
        # camera.
        state_of_signal = world.signal(frame)
        if state_of_signal == "ok":
            self.interrupted_for = 0
            self.interruption = "ok"
        else:
            self.interrupted_for = (
                self.interrupted_for + 1 if self.interruption == state_of_signal else 1
            )
            self.interruption = state_of_signal
            allowed, ends_as = self.graces.get(state_of_signal, (None, None))
            if allowed is not None and self.interrupted_for > allowed:
                self.ended_as = ends_as
                return True
            # Frozen: hold clocks do not advance and no edges are derived, a touch hold's too.
            index = 0
            while index < len(names):
                since = holding[names[index]]
                if since is not None:
                    holding[names[index]] = since + 1
                index += 1
            touch_since = self.touch_since
            touch_names = self.touch_names
            index = 0
            while index < len(touch_names):
                since = touch_since[touch_names[index]]
                if since is not None:
                    touch_since[touch_names[index]] = since + 1
                index += 1
            return False

        # Membership first, once per frame: entering and leaving are edges against
        # the previous frame (an eye inside on a state's first judged frame has entered too:
        # `fresh`, below), and a hold that lapses restarts rather than pausing.
        membership = self.membership
        concretes = self.concretes
        concrete_eyes = self.concrete_eyes
        index = 0
        while index < len(concretes):
            membership[concretes[index]] = world.in_window(concretes[index], frame,
                                                           concrete_eyes[index])
            index += 1
        inside_now = self.inside_now
        asked = self.asked
        index = 0
        while index < len(names):
            name = names[index]
            index += 1
            members = asked[name]
            inside = False
            member = 0
            while member < len(members):
                if membership[members[member]]:
                    inside = True
                    break
                member += 1
            inside_now[name] = inside
            if not inside:
                holding[name] = None
            elif holding[name] is None:
                holding[name] = frame

        # **A finger down inside each window a touch hold or its break names**, once per frame,
        # as gaze's membership above: a hold counts frames since the finger was first down inside
        # in this state, and a lift or a slide out restarts it (`HoldTouch`, `Untouched`).
        touch_names = self.touch_names
        touch_asks = self.touch_asks
        touching_now = self.touching_now
        touch_since = self.touch_since
        current_name = self.current.name
        index = 0
        while index < len(touch_names):
            name = touch_names[index]
            down = world.happened(touch_asks[index], current_name, frame)
            index += 1
            touching_now[name] = down
            if not down:
                touch_since[name] = None
            elif touch_since[name] is None:
                touch_since[name] = frame

        # Arm any `since` clocks this frame, before the guards that read them, so a
        # zero-length interval fires on the frame the photodiode reports rather than
        # one frame later.
        current = self.current
        go = current.go
        started_at = self.started_at
        index = 0
        while index < len(go):
            since = getattr(go[index].guard, "since", None)
            index += 1
            if since is not None and started_at.get(since) is None:
                if world.happened(since, current.name, frame):
                    started_at[since] = frame
                    if isinstance(since, Onscreen):
                        self.confirmed.append(Confirmed(since.patch, frame))

        # **`FIXATION_ACQUIRED`, once the hold on the fixation window has settled** (`eyecodes`):
        # on the frame it has run the settle (`fix_settle`), counted as a `Hold` counts, if that
        # frame is before the hold completes, so the window wl-xpreproc averages always spans a
        # frame or more. A hold that lapses is acquired again once it has settled again; strobed
        # before this frame's edges, so a completion on a later frame finds it acquired.
        fix_hold = self.fix_hold
        if fix_hold is not None:
            since = holding[fix_hold.window]
            if since is None:
                self.fix_acquired = False
            elif not self.fix_acquired:
                held = (frame - since + 1) * frame_period
                if self.fix_settle <= held < _resolve(fix_hold.seconds, bound):
                    self.effects.mark(FIXATION_ACQUIRED)
                    self.fix_acquired = True
                    self.fix_from = frame

        was_inside = self.was_inside
        # **An eye already inside a window as its state begins has entered it** (the PI, during
        # demo mode's try-out, 2026-11-16: "If I am already at the center, i shouldn't have to
        # leave and reenter"; EYE-30): on the state's first judged frame `Entered` fires on being
        # inside, as on gaze coming in from outside on any later one. Membership is judged on
        # every frame whatever the state, so an edge against the frame before hid an eye resting
        # in a window through the state before from this state's `Entered` on it. `Exited` is
        # unchanged: an eye outside as its state begins has left nothing.
        fresh = self.fresh
        self.fresh = False
        index = 0
        while index < len(go):
            edge = go[index]
            index += 1
            guard = edge.guard
            if isinstance(guard, After):
                if guard.since is None:
                    fired = elapsed >= _resolve(guard.seconds, bound)
                else:
                    began = started_at.get(guard.since)
                    fired = began is not None and (
                        (frame - began) * frame_period
                        >= _resolve(guard.seconds, bound)
                    )
            elif isinstance(guard, Entered):
                fired = inside_now[guard.window] and (fresh or not was_inside[guard.window])
            elif isinstance(guard, Exited):
                fired = was_inside[guard.window] and not inside_now[guard.window]
            elif isinstance(guard, Hold):
                # The entry frame counts: gaze inside on frames 2, 3 and 4 is
                # 30 ms of hold at a 10 ms frame, completing on frame 4. Counting
                # from the frame *after* entry would make every hold one frame
                # longer than declared, which at 240 Hz is invisible and at 60 Hz
                # is 17 ms of unasked-for fixation.
                since = holding.get(guard.window)
                fired = since is not None and (
                    (frame - since + 1) * frame_period >= _resolve(guard.seconds, bound)
                )
            elif isinstance(guard, HoldTouch):
                # As `Hold`: the frame the finger was first down inside, in this state, counts.
                since = touch_since[guard.window]
                fired = since is not None and (
                    (frame - since + 1) * frame_period >= _resolve(guard.seconds, bound)
                )
            elif isinstance(guard, Untouched):
                fired = self.was_touching[guard.window] and not touching_now[guard.window]
            elif isinstance(guard, ByHand):
                # The key is read above, before the signal's test, never asked of the world.
                continue
            else:
                fired = world.happened(guard, current.name, frame)
            if not fired:
                continue
            if guard is fix_hold and self.fix_acquired:
                # **`FIXATION_END`: the acquired hold on the fixation point completed**, strobed
                # before the edge's own actions. Never on a break: no other edge strobes it.
                self.effects.mark(FIXATION_END)
                if not self.fixed_to:
                    self.fixed_from = self.fix_from
                    self.fixed_to = frame
            if self._take(edge, frame):
                return True
            break
        # This frame's insides are the next frame's previous ones, and the previous frame's
        # dict is the one the next frame writes.
        self.was_inside, self.inside_now = inside_now, was_inside
        self._touched_now()
        return False

    def _touched_now(self) -> None:
        """This frame's touches are the next frame's previous ones: the two dicts swapped."""
        self.was_touching, self.touching_now = self.touching_now, self.was_touching

    def _take(self, edge, frame: int, passing: bool = False) -> bool:
        """The edge `edge`, taken on `frame`: its scored responses, its actions, and the state it
        enters or the outcome it ends the trial with (`True`). **The trial's record of it is built
        here** (`Scored`, and `_apply`'s), on a frame that takes an edge only.

        **A state whose wait is zero lasts no frame** (TSK-78; the pop-out revision's §3 item 5):
        entering one, its pass (`passes`) is taken here, on the same `frame`, its actions applied
        at the same `frame + 1` after the entering edge's and the state's `enter`, no other edge of
        it judged; it is still visited, and the world is told the next state's first frame. **At
        most one pass a frame** (`passing`, the pass itself): the state a pass enters is judged from
        the next frame, so a cycle of zero waits ends on the longest trial, never looping in one."""
        do = edge.do
        index = 0
        while index < len(do):
            action = do[index]
            index += 1
            if isinstance(action, Score):
                self.scored.append(Scored(action.window, action.scored_as, frame))
        # **The reaction time, as its state is left for one of the endings its task names**
        # (`Result.reaction`), the first time only: two frames the loop already holds, stored.
        timed = self.timed
        if (timed is not None and not self.timed_to and self.current.name == timed.state
                and edge.to in timed.to):
            self.timed_from = self.entered_at
            self.timed_to = frame
        if isinstance(edge.to, Outcome):
            _apply(do, self.visible, self.shown, self.open_at, self.changed, self.placed,
                   frame + 1)
            _emit(do, self.effects, self.fix_words, frame, self.token_counts, self.tokens)
            self.ended_as = edge.to
            return True
        self.current = current = self.by_name[edge.to]
        self.entered_at = frame
        # Entering a state clears every hold (below), so no hold is acquired; and the fixation
        # hold, if this state has one, is the one a frame watches (`eyecodes`).
        self.fix_hold = self.fix_holds[current.name]
        self.fix_acquired = False
        # Its first judged frame is still to come: an eye already inside a window then has
        # entered it (read in `frame`; EYE-30).
        self.fresh = True
        # **A saccade counts for a state by its onset or its stop against the state's first frame**
        # (`World.began`: XC-410, the PI, 2026-10-30; "Count it both ways", the PI, 2026-11-06), as
        # a hold counts only gaze since its state began (below): the world is told the state's
        # first frame, the next, re-entered or not. Not the guard that took the edge: the PI's
        # answer of 2026-11-07 (a `SaccadeOnset` keeps waiting for a saccade that begins in its
        # state) left nothing that reads it, and the narrower reading that would have is not taken.
        self.world.began(current.name, frame + 1)
        _apply(do, self.visible, self.shown, self.open_at, self.changed, self.placed, frame + 1)
        _emit(do, self.effects, self.fix_words, frame, self.token_counts, self.tokens)
        _apply(current.enter, self.visible, self.shown, self.open_at, self.changed, self.placed,
               frame + 1)
        _emit(current.enter, self.effects, self.fix_words, frame, self.token_counts, self.tokens)
        # **Entering a state clears every hold.** A hold declared in a state
        # means held continuously *since that state began*. Carrying the window's
        # own entry frame across a transition let a later state's hold be
        # satisfied by presence that began before it -- a memory-guided structure
        # with a declared 0.3 s delay ran that delay for **one frame** and scored
        # CORRECT, with the task written correctly and every load-time check
        # passing. Found by review 2026-08-31; every working-memory delay in the
        # v1 inventory is written this way.
        holding = self.holding_since
        names = self.names
        index = 0
        while index < len(names):
            holding[names[index]] = None
            index += 1
        # A touch hold too: held since this state began, a finger already down counting from the
        # state's first frame, as gaze already inside does.
        touch_since = self.touch_since
        touch_names = self.touch_names
        index = 0
        while index < len(touch_names):
            touch_since[touch_names[index]] = None
            index += 1
        started_at = self.started_at
        clocks = self.clocks
        index = 0
        while index < len(clocks):
            started_at[clocks[index]] = None
            index += 1
        self.visited.append(current.name)
        if not passing:
            through = self.passes[current.name]
            if through is not None:
                return self._take(through, frame, True)
        return False

    def result(self, outcome: "Outcome | None", last: int) -> Result:
        """The trial's `Result`, ended `outcome` on frame `last` -- built once, as it returns."""
        return Result(
            outcome,
            last,
            tuple(self.visited),
            tuple(self.scored),
            tuple(self.shown),
            tuple(self.changed),
            tuple(self.confirmed),
            _drawn(self.placed, self.shown, last),
            fixation=(self.fixed_from, self.fixed_to) if self.fixed_to else None,
            reaction=(self.timed_from, self.timed_to) if self.timed_to else None,
        )
