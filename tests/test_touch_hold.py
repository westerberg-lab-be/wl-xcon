"""**A touch trial starts with a held touch on a center dot** (the kiosk plan's Task 13b; the PI,
2026-12-07, asked in the UI): "touch starts the trial. A cue appears at center of screen (like
fixation dot), monkey must continue to touch the fixation dot until they make their response to the
target"; "Yes, dot dims = go"; and a finger already resting on the center when the dot appears
"must lift and touch again".

What is held here, through the trial loop (`run.run_trial`) and the kiosk's own touch world
(`touch.World` over a `touch.Simulated` panel), on the fixture task (`tests/fixtures/touch_task.py`):

- **`Touched` counts only a touch begun since its state began**: a finger down before -- resting as
  the trial starts, or still on the dot as the go begins and slid onto the target -- counts for
  nothing until it lifts and touches again. The edge lives in the touch world, which follows the
  contact frame by frame, never in a comparison of a touch's stamp with the trial's clock.
- **A touch hold and its break** (`HoldTouch`, `Untouched`): the loop derives them from whether a
  finger is down inside the window each frame (`Touching`), as it derives `Hold` and `Exited` from
  gaze; a lift or a slide off the dot before go is a fixation break, not an answer, not scored.
- **After go**: the target `correct` and paid, the distractor `wrong_target`, nothing by the
  deadline `no_response`, which scores wrong.
- **The dot drawn no wider than a finger warns** (`preflight.finger`), at its own place, through a
  kiosk lane's pre-flight onto the console's warnings list, never refusing.
- **A frame of a touch trial builds nothing** but its transitions' records.

Engine test material: every clock is the frames' own; nothing sleeps; no timing claim rests on any
number here (CLAUDE.md).
"""

from __future__ import annotations

import dataclasses
import json
import math
import sys

import pytest

import _cage
from _builds import built_on, builds_of
from test_kiosk_open import _block, _kiosk_open, _service
from test_run import _A_TRANSITION
from test_service import _step
from wl_xcon import assignment, pointer, preflight, run, touch
from wl_xcon.cli import _load_task
from wl_xcon.findings import SESSION_KINDS
from wl_xcon.photometry import Gray
from wl_xcon.run import Recorded, run_trial
from wl_xcon.task import (
    ANSWERS, COUNTED, OWED, RIGHT, Disc, HoldTouch, On, Outcome, P, Param, Show, State, Stimulus,
    Task, Touched, Touching, Trial, Untouched, Window, After, staircase_verdict,
)
from wl_xcon.touch import OnPanel, Simulated, Touch, World

#: The fixture, its one structure, and its starting values.
TASK = _load_task(_cage.FIXTURES / _cage.TASK)
TRIAL = TASK.structures["touch"]
STARTS = {param.name: param.start for param in TRIAL.params}
#: A frame, 10 ms: the fixture's holds (0.3 s each) are 30 frames.
PERIOD = 0.01
#: The panel's one viewport, as the simulated cage's.
VP = _cage.VIEWPORT
WINDOWS = {"fix": (0.0, 0.0, STARTS["fix_window"]),
           "target": (STARTS["target_x"], STARTS["target_y"], STARTS["target_window"]),
           "distractor": (STARTS["distractor_x"], STARTS["target_y"], STARTS["target_window"])}
DOT = _cage._pixel(0.0, 0.0)
TARGET = _cage._pixel(STARTS["target_x"], STARTS["target_y"])
DISTRACTOR = _cage._pixel(STARTS["distractor_x"], STARTS["target_y"])
#: Inside the target window's reach but off the dot's: where a slide off the dot goes.
OFF_THE_DOT = _cage._pixel(5.0, 0.0)


class _Frames:
    """**The frames' clock**, the inner world of the touch world: each frame's display sets the clock
    to that frame's moment, so the panel's script is played in seconds of the trial (frame `n` at
    `n * PERIOD`), read after the frame's display as a kiosk reads its panel. Nothing else
    happens; gaze is nowhere."""

    def __init__(self, clock: list) -> None:
        self.clock = clock

    def in_window(self, window: str, frame: int, eye: str = "both") -> bool:
        return False

    def happened(self, guard, state: str, frame: int) -> bool:
        return False

    def began(self, state: str, frame: int) -> None:
        return None

    def signal(self, frame: int) -> str:
        return "ok"

    def display(self, visible, frame: int) -> None:
        self.clock[0] = frame * PERIOD


def _down(at: float, xy) -> Touch:
    return Touch(*xy, True, at)


def _up(at: float, xy) -> Touch:
    return Touch(*xy, False, at)


def _played(script, values: "dict | None" = None, *, before: float = 0.0):
    """The fixture's trial played against a panel playing `script` (each touch at its seconds of the
    trial; the clock at `before` as the trial starts), through `touch.World`, its strobes and its
    marks and rewards kept: the result, the effects and the strobes."""
    clock = [before]
    strobes: list = []
    world = World(Simulated(script, lambda: clock[0]), OnPanel(VP, WINDOWS), _Frames(clock),
                  strobe=lambda: strobes.append(clock[0]))
    effects = Recorded()
    result = run_trial(TRIAL, world, PERIOD, values={**STARTS, **(values or {})}, effects=effects)
    return result, effects, strobes


#: A trial played as the PI's rule asks: the dot touched at 0.10 s, held through both holds (0.3 s
#: each, the go at about 0.71 s) to 0.80 s, lifted, and the answer touched at 1.00 s.
def _whole(answer, *, lift: float = 0.80, answered: float = 1.00) -> list:
    return [_down(0.10, DOT), _up(lift, DOT), _down(answered, answer), _up(answered + 0.1, answer)]


# --- the edge: a touch counts only if it began in the state ----------------------------------------


def test_a_finger_down_before_the_state_began_does_not_count():
    """**At the start**: a finger already resting on the dot as the trial starts (down at -1 s, the
    clock at 0 s) starts nothing: the trial waits on a new touch and ends `no_fixation` at
    `fix_acquisition`, never entering its hold. **At the target**: the finger held on the dot through
    the go and slid onto the target without a lift is a touch begun before the go, and decides
    nothing: `no_response` at the deadline -- a slide does not count, the animal must lift (the PI,
    2026-12-07, asked in the UI: "No, must lift (Recommended)"). Lifted and put down on the target,
    it is `correct`."""
    resting, _, strobes = _played([_down(-1.0, DOT)], before=0.0)
    assert (resting.outcome, resting.visited) == (Outcome.NO_FIXATION, ("await_touch",))
    assert resting.frames == round(STARTS["fix_acquisition"] / PERIOD)
    assert strobes == []

    slid, effects, _ = _played([_down(0.10, DOT), _down(0.90, TARGET), _up(1.10, TARGET)])
    assert slid.visited == ("await_touch", "hold_fix", "targets", "go")
    assert slid.outcome is Outcome.NO_RESPONSE
    assert effects.log == []

    lifted, effects, _ = _played(_whole(TARGET))
    assert lifted.outcome is Outcome.CORRECT and effects.log == [("reward", "reward_correct")]


def test_a_resting_finger_must_lift_and_touch_again_to_start():
    """The finger resting on the dot as the trial starts is lifted at 0.5 s and put down again at
    0.6 s: the new touch starts the trial, on the frame it lands, and the trial goes on as any other
    to `correct`. One `RESPONSE_TOUCH` strobe for the touch that started it and one for the answer,
    none for the finger resting."""
    script = [_down(-1.0, DOT), _up(0.50, DOT), _down(0.60, DOT), _up(1.30, DOT),
              _down(1.50, TARGET), _up(1.60, TARGET)]
    result, effects, strobes = _played(script)
    assert result.visited == ("await_touch", "hold_fix", "targets", "go")
    assert result.outcome is Outcome.CORRECT
    assert strobes == [pytest.approx(0.60), pytest.approx(1.50)]
    assert effects.log == [("reward", "reward_correct")]


def test_the_demo_mouse_holds_the_edge_as_the_panel_does():
    """**`wlx demo TASK` of a touch task** (`pointer.Pointing`, the button its finger): the button
    already down on the pad as the state begins touches nothing, through 10 frames held there;
    let go and pressed again, it touches. A button pressed after the state began touches at once.
    Nothing reads the reports before the trial (no `source.look()`), as in `wlx demo TASK`."""
    from test_pointer import T0, _drive, _rig, _world, frame_at

    trial = Trial(start="s", windows=[Window("pad", at=(5.0, 0.0), radius=2.0, on="d")],
                  states=[State("s", enter=[Show(Stimulus("d", at=(5.0, 0.0)))],
                                go=[On(Touched("pad"), Outcome.CORRECT),
                                    On(After(1.0), Outcome.NO_RESPONSE)])])
    script = {"resting": [True] * 10 + [False] * 2 + [True] * 3,
              "pressed": [False] * 2 + [True] * 3}
    answered = {}
    for case, buttons in script.items():
        clock, page, source, pace = _rig()
        page.pointer(T0 - 0.5, 5.0, 0.0, button=buttons[0])
        for frame, button in enumerate(buttons, 1):
            page.pointer(frame_at(T0, frame), 5.0, 0.0, button=button)
        world = _world(trial, source, pace)
        answered[case] = [touched for (touched,) in
                          _drive(world, len(buttons), guards=(Touched("pad"),))]
    assert answered["resting"] == [False] * 12 + [True] * 3
    assert answered["pressed"] == [False] * 2 + [True] * 3


@pytest.mark.parametrize("gap", ["held", "lifted and pressed again", "never pressed"])
def test_a_button_pressed_between_demo_trials_must_lift_and_press_again(gap):
    """**The Task 13b review's I1, through the path `wlx demo TASK` runs** (`pointer.worlds`, one
    trial after another, nothing reading the reports between them): a trial of the fixture ends
    with the button up, its last report the one in hand; in the gap before the next, the button is
    pressed on the center and held as the dot appears. That press began before the dot: the next
    trial waits for a new one and ends `no_fixation` (the PI, 2026-12-07: a finger resting "must
    lift and touch again"). Let go after the dot appears and pressed again, it starts the trial.
    Never pressed, `no_fixation` as well."""
    from test_pointer import FRAME, _rig, frame_at

    values = {**STARTS, "fix_acquisition": 1.0}
    clock, page, source, pace = _rig(noise_deg=0.0)
    made = pointer.worlds(source, pace=pace)
    t0 = clock.t
    for frame in range(1, round(1.1 / FRAME)):
        page.pointer(frame_at(t0, frame), 0.0, 0.0, button=False)
    first = run_trial(TRIAL, made(TRIAL, values, 0), FRAME, values=values, effects=Recorded())
    assert first.outcome is Outcome.NO_FIXATION and not source.button

    gap_at = clock.t + 0.2
    clock.t = gap_at + 0.3
    t1 = clock.t
    pressed = {"held": lambda t: True, "never pressed": lambda t: False,
               "lifted and pressed again": lambda t: not 0.3 <= t < 0.4}[gap]
    page.pointer(gap_at, 0.0, 0.0, button=gap != "never pressed")
    for frame in range(1, round(1.1 / FRAME)):
        page.pointer(frame_at(t1, frame), 0.0, 0.0, button=pressed(frame * FRAME))
    second = run_trial(TRIAL, made(TRIAL, values, 1), FRAME, values=values, effects=Recorded())

    if gap == "lifted and pressed again":
        assert second.visited[:2] == ("await_touch", "hold_fix"), second
    else:
        assert (second.outcome, second.visited) == (Outcome.NO_FIXATION, ("await_touch",)), second


def test_a_wait_begun_by_a_touch_holds_the_demo_mouse_to_the_edge():
    """The Task 13b review's M3: a task whose only `Touched` starts a wait
    (`After(seconds, since=Touched(window))`) holds the demo mouse to the edge too: a button resting
    on the pad from before the trial never starts the wait, which ends `no_response` at the
    state's own bound; pressed after the state began, the wait runs and ends `correct`."""
    from test_pointer import FRAME, T0, _rig, _world, frame_at

    trial = Trial(start="s", windows=[Window("pad", at=(5.0, 0.0), radius=2.0, on="d")],
                  states=[State("s", enter=[Show(Stimulus("d", at=(5.0, 0.0)))],
                                go=[On(After(0.1, since=Touched("pad")), Outcome.CORRECT),
                                    On(After(0.5), Outcome.NO_RESPONSE)])])
    ended = {}
    for case in ("resting", "pressed"):
        clock, page, source, pace = _rig(noise_deg=0.0)
        page.pointer(T0 - 0.5, 5.0, 0.0, button=case == "resting")
        for frame in range(1, round(0.7 / FRAME)):
            page.pointer(frame_at(T0, frame), 5.0, 0.0,
                         button=case == "resting" or frame * FRAME >= 0.1)
        ended[case] = run_trial(trial, _world(trial, source, pace), FRAME,
                                effects=Recorded()).outcome
    assert ended == {"resting": Outcome.NO_RESPONSE, "pressed": Outcome.CORRECT}


def test_the_demo_mouse_plays_the_fixture_through_its_holds():
    """**The path, not the piece**: the fixture played by `wlx demo TASK`'s world over the mouse
    (`pointer.Pointing`, as `pointer.worlds` makes it), the button down on the dot through both
    holds and the go, let go, and down on the target: the loop's touch hold is answered by the
    mouse (`Touching`), so the trial reaches the go and is `correct`; let go before the go, a
    fixation break."""
    from test_pointer import FRAME, T0, _rig, _world, frame_at

    def played(lift_s: float) -> run.Result:
        clock, page, source, pace = _rig(noise_deg=0.0)
        for frame in range(1, round(2.0 / FRAME)):
            t = frame * FRAME
            aim = STARTS["target_x"] if t >= lift_s + 0.1 else 0.0
            page.pointer(frame_at(T0, frame), aim, 0.0,
                         button=0.05 <= t < lift_s or t >= lift_s + 0.1)
        world = _world(TRIAL, source, pace, STARTS)
        return run_trial(TRIAL, world, FRAME, values=STARTS, effects=Recorded())

    held = played(0.9)
    assert (held.outcome, held.visited) == (
        Outcome.CORRECT, ("await_touch", "hold_fix", "targets", "go")), held
    early = played(0.5)
    assert early.outcome is Outcome.FIXATION_BREAK, early


# --- the hold and its break ------------------------------------------------------------------------


@pytest.mark.parametrize("lift, visited", [
    (0.30, ("await_touch", "hold_fix")),
    (0.60, ("await_touch", "hold_fix", "targets"))])
def test_lifting_before_go_is_a_break_not_an_answer(lift, visited):
    """The finger lifted from the dot before the go -- in its first hold, or once the target and
    the distractor are shown -- ends the trial a fixation break on the frame it lifts: no reward,
    no answer, owed by the fixture's counting (shown again), and moving no staircase -- not scored.
    The touch that follows on the target belongs to no trial."""
    result, effects, _ = _played(_whole(TARGET, lift=lift))
    assert (result.outcome, result.visited) == (Outcome.FIXATION_BREAK, visited)
    assert result.frames == round(lift / PERIOD)
    assert effects.log == []
    assert Outcome.FIXATION_BREAK not in ANSWERS
    assert TRIAL.counting.of(Outcome.FIXATION_BREAK, shown=len(visited) == 3) == OWED
    assert staircase_verdict(Outcome.FIXATION_BREAK, True) is None


def test_a_slide_off_the_dot_before_go_is_a_break():
    """The finger slid off the dot without a lift, once the target and the distractor are shown, is
    a fixation break on the frame it leaves the dot's window, as a lift is: the hold is of the dot,
    not of the panel."""
    result, effects, _ = _played([_down(0.10, DOT), _down(0.55, OFF_THE_DOT),
                                  _up(0.90, OFF_THE_DOT)])
    assert result.visited == ("await_touch", "hold_fix", "targets")
    assert result.outcome is Outcome.FIXATION_BREAK
    assert result.frames == round(0.55 / PERIOD)
    assert effects.log == []


def test_a_hold_counts_from_the_states_first_frame_and_runs_its_own_time():
    """`HoldTouch` derived as `Hold` is: the dot touched at 0.10 s (frame 10) enters the hold on
    frame 11, whose first frame counts, so `fix_hold`'s 0.3 s ends it on frame 40; `target_hold`'s,
    counted from the next state's first frame, 41, ends it on frame 70, where the go's edge dims the
    dot to `go_luminance` for frame 71. A hold of another length moves the go with it."""
    result, _, _ = _played(_whole(TARGET))
    (dimmed,) = result.changed
    assert (dimmed.name, dimmed.frame) == ("fix", 71)
    longer, _, _ = _played(_whole(TARGET, lift=1.0, answered=1.2), {"target_hold": 0.5})
    assert longer.changed[0].frame == 91


# --- after go ---------------------------------------------------------------------------------------


def test_after_go_a_touch_on_the_target_is_correct_and_on_the_distractor_wrong():
    """After the go, the finger lifted from the dot and put down on the target is `correct` and
    rewarded; on the distractor, `wrong_target` and unpaid. Each is an answer, counted, and decided
    on the frame the touch lands."""
    right, paid, _ = _played(_whole(TARGET))
    wrong, unpaid, _ = _played(_whole(DISTRACTOR))
    assert right.visited == wrong.visited == ("await_touch", "hold_fix", "targets", "go")
    assert (right.outcome, wrong.outcome) == (Outcome.CORRECT, Outcome.WRONG_TARGET)
    assert right.frames == wrong.frames == 100
    assert paid.log == [("reward", "reward_correct")] and unpaid.log == []
    assert {TRIAL.counting.of(right.outcome), TRIAL.counting.of(wrong.outcome)} == {COUNTED}
    assert right.outcome in RIGHT and wrong.outcome in ANSWERS - RIGHT


def test_no_touch_after_go_is_no_response_and_scores_wrong():
    """The finger lifted after the go and never put down: `no_response` when `response_deadline`
    has run from the go, unpaid; the fixture makes withholding an answer, so it is counted, and
    wrong -- never right, a staircase's failure (the PI, 2026-12-07: "no-response wrong")."""
    result, effects, _ = _played([_down(0.10, DOT), _up(0.80, DOT)])
    assert result.outcome is Outcome.NO_RESPONSE
    assert result.frames == 70 + round(STARTS["response_deadline"] / PERIOD)
    assert effects.log == []
    assert TRIAL.counting.withholding and TRIAL.counting.of(Outcome.NO_RESPONSE) == COUNTED
    assert Outcome.NO_RESPONSE not in RIGHT
    assert staircase_verdict(Outcome.NO_RESPONSE, True) is False


def test_touching_is_the_loops_question_and_refused_in_a_task():
    """`Touching` is asked of the touch world by the loop, never written in a task: a task waiting
    on it is refused at load (`touch-membership`)."""
    from wl_xcon.check import check

    trial = Trial(start="s", windows=[Window("pad", at=(0.0, 0.0), radius=2.0, on="d")],
                  states=[State("s", enter=[Show(Stimulus("d", at=(0.0, 0.0)))],
                                go=[On(Touching("pad"), Outcome.CORRECT),
                                    On(After(1.0), Outcome.NO_RESPONSE)])])
    found = [f for f in check(trial) if f.code == "touch-membership"]
    assert len(found) == 1 and found[0].blocking


# --- the hot path -----------------------------------------------------------------------------------


#: Where this Python keeps `dataclasses.replace`'s body: 3.13 moved it, unchanged in what it builds,
#: into `dataclasses._replace`, which `replace` calls; 3.11 and 3.12 run it in `replace` itself (both
#: sources read 2026-12-12). One call of ours, `run._apply`'s, measured under two names.
_REPLACES = "_replace" if hasattr(dataclasses, "_replace") else "replace"
#: What an `Update` taking effect builds, besides `_A_TRANSITION`'s, on the frame of its edge: the
#: fields it sets (`Update.changes`) and the stimulus made from the one shown with them
#: (`dataclasses.replace`), as `run._apply` has built them for every `Update` since before the kiosk
#: plan; no touch trial's own.
_AN_UPDATE = {
    ("Update.changes", "dict"), ("Update.changes", "iterator"), ("Update.changes", "tuple"),
    (_REPLACES, "arguments"), (_REPLACES, "dict"), (_REPLACES, "iterator"),
    (_REPLACES, "string"), ("replace", "arguments"), ("replace", "dict"), ("replace", "tuple"),
}
if sys.version_info < (3, 12):
    # `Update.changes` is one dict comprehension: a function of its own until PEP 709 inlined it in
    # 3.12, so 3.11 names the same dict by that function, and the function beside it.
    _AN_UPDATE |= {("Update.changes", "function"), ("Update.changes.<locals>.<dictcomp>", "dict")}


def test_a_frame_of_a_touch_trial_builds_only_its_transitions(monkeypatch):
    """**Every frame `run_trial` runs of the fixture** through `touch.World` over a simulated panel,
    the dot touched, held, lifted after the go and the target touched: a frame that takes no edge
    builds nothing, and one that takes an edge only its transition's records (`_A_TRANSITION`), as
    `tests/test_run.py` holds a gaze trial's, and the go's `Update` of the dot's look
    (`_AN_UPDATE`). Each frame measured as `run_trial` calls it."""
    from test_gaze import _records

    frame_of = run._Loop.frame
    records = _records()
    measured, steady, took = [], set(), set()

    def measured_frame(loop, frame: int) -> bool:
        ended, states = [], len(loop.visited)
        built = set(built_on(lambda: ended.append(frame_of(loop, frame)), named=records))
        measured.append(frame)
        (took if ended[0] or len(loop.visited) != states else steady).update(built)
        return ended[0]

    monkeypatch.setattr(run._Loop, "frame", measured_frame)
    result, _, _ = _played(_whole(TARGET))

    assert result.outcome is Outcome.CORRECT
    assert measured == list(range(1, result.frames + 1))
    assert builds_of(run_trial) == []
    assert sorted(steady) == []
    assert sorted(took - _A_TRANSITION - _AN_UPDATE) == []


def test_every_number_the_fixture_waits_or_draws_by_is_a_setting():
    """The Task 13b review's M4 (the PI, 2026-11-07: every number in a task is a console
    setting): every wait in the fixture is a setting's (`After(P(...))`), the hold states' bound
    `touch_bound` among them, and the target's and the distractor's size is `target_size`, as the
    trial's record of what it showed says."""
    waits = [edge.guard.seconds for state in TRIAL.states for edge in state.go
             if isinstance(edge.guard, After)]
    assert waits and all(isinstance(seconds, P) for seconds in waits), waits
    assert {seconds.name for seconds in waits} == {
        "fix_acquisition", "touch_bound", "response_deadline"}
    result, _, _ = _played(_whole(TARGET), {"target_size": 3.5})
    sizes = {placed.stimulus.name: placed.stimulus.looks.size for placed in result.placed
             if placed.stimulus.name in ("target", "distractor")}
    assert sizes == {"target": P("target_size"), "distractor": P("target_size")}, sizes


# --- the dot and the finger -------------------------------------------------------------------------


def _dot_task(x_deg: float, size: float) -> Task:
    """A task whose one touch hold is on a dot of `size` degrees at `(x_deg, 0)`."""
    dot = Stimulus("dot", at=(x_deg, 0.0), looks=Disc(size=P("dot_size"), color=Gray(40.0)))
    trial = Trial(
        start="s", view="direct",
        params=[Param("dot_size", unit="deg", low=0.0, start=size)],
        windows=[Window("dot", at=(x_deg, 0.0), radius=3.0, on="dot")],
        states=[State("s", enter=[Show(dot)],
                      go=[On(HoldTouch("dot", 0.3), Outcome.CORRECT),
                          On(Untouched("dot"), Outcome.FIXATION_BREAK),
                          On(After(1.0), Outcome.NO_FIXATION)])])
    return Task(structures={"s": trial}, default="s")


def test_a_fixation_dot_smaller_than_the_finger_warns():
    """**The fixture's dot at 1° is 10 mm across 57 cm away, under a 15 mm finger: a warning**,
    never a refusal, accepted in every kind, naming the dot, its width and the finger's. Its width
    is forward-calculated at its own place, `D · tan` of each edge (never a mean
    pixels-per-degree): the same 1.4° dot is narrower than the finger at the center and wider at
    40° out, where a degree spans more of the panel."""
    distance = 57.0
    (warned,) = preflight.finger(TASK, {**STARTS, "fix_size": 1.0}, distance, None)
    assert warned.code == preflight.DOT_UNDER_FINGER and not warned.blocking
    assert warned.is_warning and warned.accepted_in == SESSION_KINDS
    assert "'fix'" in warned.detail and "9.9 mm" in warned.detail and "15 mm" in warned.detail
    assert "none given: the placeholder, not measured" in warned.detail, "labeled (M1)"
    # A width sent is never the placeholder, 15 mm measured included (the review's concern 3).
    (measured,) = preflight.finger(TASK, {**STARTS, "fix_size": 1.0}, distance, 15.0)
    assert "placeholder" not in measured.detail and "15 mm" in measured.detail
    # A size given as a span, a draw's two ends, is judged at its smaller end.
    assert preflight.finger(TASK, {**STARTS, "fix_size": (1.0, 3.0)}, distance, None)
    assert preflight.finger(TASK, {**STARTS, "fix_size": (3.0, 4.0)}, distance, None) == []
    assert touch.width_mm(0.0, 0.0, 1.0, distance) == pytest.approx(
        2 * distance * math.tan(math.radians(0.5)) * 10.0)

    assert preflight.finger(_dot_task(0.0, 1.4), {"dot_size": 1.4}, distance, 15.0)
    assert preflight.finger(_dot_task(40.0, 1.4), {"dot_size": 1.4}, distance, 15.0) == []
    assert touch.width_mm(40.0, 0.0, 1.4, distance) > 15.0 > touch.width_mm(0.0, 0.0, 1.4,
                                                                             distance)


def test_a_fixation_dot_larger_than_the_finger_does_not_warn():
    """The fixture's dot at its start, 3°, is 30 mm across 57 cm away, wider than the 15 mm finger:
    no warning. Its dimmed look at the go is the same size, and is judged too."""
    assert preflight.finger(TASK, STARTS, 57.0, touch.FINGER_MM) == []
    assert preflight.finger(TASK, STARTS, 57.0, 31.0), "a finger wider than the dot is warned"


def _lane_warnings(tmp_path, fix_size: "float | None",
                   finger_mm: "float | None" = None) -> list[str]:
    """ab01's lane opened on a simulated kiosk, its assignment's `fix_size` as given: the codes of
    the warnings its run accepted at its start (`warnings.jsonl`, its assignment acknowledging
    `preflight.WARNINGS`); the finger's warning there only if its start record's pre-flight
    warnings row names it too."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01"), _cage.Animal("cd02")], [])
    if fix_size is not None:
        assignment.propose(cage.subjects, "ab01", {"values": {"fix_size": fix_size}},
                           _cage.STAFF, clock=cage.clock.wall)
        assignment.approve(cage.subjects, "ab01", _cage.ACKNOWLEDGED, _cage.STAFF,
                           clock=cage.clock.wall)
    service = _service(cage)
    _step(service, _kiosk_open() if finger_mm is None else _kiosk_open(
        kiosk=_block(finger_mm=finger_mm)))
    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is not None
    directory = service.kiosk.lanes["ab01"].session.directory
    (start,) = [json.loads(line) for line in (directory / "runs.jsonl").read_text().splitlines()]
    (listed,) = [row["said"] for row in start["preflight"] if row["name"] == preflight.WARNINGS]
    codes = [json.loads(line)["code"]
             for line in (directory / "warnings.jsonl").read_text().splitlines()]
    assert (preflight.DOT_UNDER_FINGER in codes) == (preflight.DOT_UNDER_FINGER in listed)
    return codes


def test_a_kiosk_lane_with_a_dot_smaller_than_the_finger_lists_the_warning(tmp_path):
    """**On the console's warnings list**: a kiosk lane whose dot, at its run's starting values, is
    not wider than the kiosk's `finger_mm` has the warning among its run's, accepted by its
    assignment's acknowledgement and recorded, and its trials run (a warning, not a refusal); at
    the fixture's own start, 3°, it is not there."""
    assert preflight.DOT_UNDER_FINGER in _lane_warnings(tmp_path / "small", 1.0)
    assert preflight.DOT_UNDER_FINGER not in _lane_warnings(tmp_path / "start", None)


def test_a_real_kiosk_opened_with_a_finger_width_takes_it_and_warns_by_it(tmp_path):
    """**The path** (the PI, 2026-12-07, asked in the UI: "Approve (Recommended)"): a real kiosk's
    open -- no demo -- carrying a finger width, through the wire (`link._encode_command`,
    `link._decode_command`) and `Service._open`, opens a kiosk whose settings hold it, and its
    lane's pre-flight warns by it: the fixture's 3° dot, 30 mm across, is not wider than a 31 mm
    finger, and is wider than the 15 mm start value an open sending none is given."""
    import msgpack

    from wl_xcon import link

    sent = _kiosk_open(kiosk=_block(finger_mm=31.0))
    payload = link._encode_command(sent)
    assert msgpack.unpackb(payload, raw=False)["kiosk"]["finger_mm"] == 31.0
    received = link._decode_command(payload)
    assert received.kiosk.finger_mm == 31.0 and received.session_id == ""

    cage = _cage.Cage(tmp_path / "wide", [_cage.Animal("ab01"), _cage.Animal("cd02")], [])
    service = _service(cage)
    _step(service, received)
    assert service.kiosk is not None and service.kiosk.settings.finger_mm == 31.0
    opened = json.loads((cage.sessions / service.kiosk.session_id / "kiosk" / "session.jsonl")
                        .read_text().splitlines()[0])
    assert opened["settings"]["finger_mm"] == 31.0 and opened["finger_mm_placeholder"] is False
    assert opened["finger_width_mm"] == 31.0
    assert preflight.DOT_UNDER_FINGER in _lane_warnings(tmp_path / "lane", None, 31.0)

    bare = msgpack.unpackb(link._encode_command(_kiosk_open()), raw=False)
    del bare["kiosk"]["finger_mm"]
    assert link._decode_command(msgpack.packb(bare)).kiosk.finger_mm is None
    assert preflight.DOT_UNDER_FINGER not in _lane_warnings(tmp_path / "start", None)


def _opened_row(tmp_path, block) -> dict:
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01"), _cage.Animal("cd02")], [])
    service = _service(cage)
    _step(service, _kiosk_open(kiosk=block))
    path = cage.sessions / service.kiosk.session_id / "kiosk" / "session.jsonl"
    return json.loads(path.read_text().splitlines()[0])


def test_the_opened_record_says_whether_a_finger_width_was_sent_not_whether_it_is_15(tmp_path):
    """The Task 13b review's concern 3: the kiosk's `opened` record marks the placeholder by
    whether its open sent a finger width, never by its number. Sent none: `finger_mm` `None`, the
    placeholder, judged at 15 mm. Sent 15 mm, as a lab that measured it would: not the
    placeholder, though the number is the same."""
    none = _opened_row(tmp_path / "none", _block())
    sent = _opened_row(tmp_path / "sent", _block(finger_mm=15.0))
    assert (none["settings"]["finger_mm"], none["finger_mm_placeholder"],
            none["finger_width_mm"]) == (None, True, 15.0)
    assert (sent["settings"]["finger_mm"], sent["finger_mm_placeholder"],
            sent["finger_width_mm"]) == (15.0, False, 15.0)


@pytest.mark.parametrize("size, warned", [(1.0, True), (4.0, False)])
def test_a_mid_run_change_of_the_dots_size_is_judged_against_the_finger(tmp_path, size, warned):
    """The Task 13b review's M2: the dot judged again whenever a setting changes mid-run, not only
    at the run's start. ab01's lane, started with the fixture's 3° dot (30 mm, no warning), is sent
    `fix_size` 1° (10 mm, under the 15 mm placeholder): the change goes through, a warning and
    never a refusal, accepted into its `warnings.jsonl` as a change's warning (`how` `set`) and
    said on its changes feed; and its next trial plays the 1° dot. Sent 4°, nothing is warned."""
    from test_kiosk_controls import _both, _lines, _to
    from wl_xcon import link as wire

    cage, service, _ = _both(tmp_path)
    kiosk_ = service.kiosk
    a = kiosk_.lanes["ab01"]
    assert kiosk_.turn("ab01")

    _step(service, _to("ab01", wire.SetParameter("fix_size", size, _cage.STAFF)))
    assert kiosk_.turn("ab01")

    assert _lines(a)[-1]["params"]["fix_size"] == size
    rows = [json.loads(line) for line in
            (a.session.directory / "warnings.jsonl").read_text().splitlines()]
    set_rows = [row for row in rows if row["code"] == preflight.DOT_UNDER_FINGER]
    if warned:
        (row,) = set_rows
        assert row["how"] == "set" and "1° wide" in row["detail"] and "placeholder" in row["detail"]
    else:
        assert set_rows == []


def _placed_dot_task(where: tuple) -> Task:
    """A task whose one touch hold is on a dot placed by one setting of whole positions, `dot_at`,
    its choices the center and 40° out (the Task 13b re-review's R1), the window placed by it too."""
    dot = Stimulus("dot", at=P("dot_at"), looks=Disc(size=P("dot_size"), color=Gray(40.0)))
    trial = Trial(
        start="s", view="direct",
        params=[Param("dot_size", unit="deg", low=0.0, start=1.4),
                Param("dot_at", unit="deg", choices=((0.0, 0.0), (40.0, 0.0)), start=where)],
        windows=[Window("dot", at=P("dot_at"), radius=3.0, on="dot")],
        states=[State("s", enter=[Show(dot)],
                      go=[On(HoldTouch("dot", 0.3), Outcome.CORRECT),
                          On(Untouched("dot"), Outcome.FIXATION_BREAK),
                          On(After(1.0), Outcome.NO_FIXATION)])])
    return Task(structures={"s": trial}, default="s")


def test_a_dot_placed_by_one_point_setting_is_judged_at_that_point():
    """**A whole position is a place, not a span** (the Task 13b re-review's R1): a dot placed by
    one (x, y) setting is judged where that setting puts it, the 1.4° dot narrower than the finger
    at the center and wider 40° out, at a size given as a span too, never split into two ends;
    a `Polar` place as well."""
    from wl_xcon.task import Polar

    center, out = _placed_dot_task((0.0, 0.0)), _placed_dot_task((40.0, 0.0))
    assert [f.code for f in preflight.finger(center, {"dot_size": 1.4, "dot_at": (0.0, 0.0)},
                                             57.0, 15.0)] == [preflight.DOT_UNDER_FINGER]
    assert preflight.finger(out, {"dot_size": 1.4, "dot_at": (40.0, 0.0)}, 57.0, 15.0) == []
    assert preflight.finger(out, {"dot_size": (1.4, 2.0), "dot_at": (40.0, 0.0)}, 57.0, 15.0) == []
    assert preflight.finger(center, {"dot_size": (1.4, 9.0), "dot_at": (0.0, 0.0)}, 57.0, 15.0)
    assert preflight.finger(out, {"dot_size": 1.4, "dot_at": Polar(40.0, 0.0)}, 57.0, 15.0) == []


def test_a_finger_check_that_cannot_finish_warns_in_its_place(monkeypatch):
    """`finger_judged` is `finger` where it finishes, and where it raises one warning in its place,
    never a refusal, accepted in every kind, saying it could not judge and why."""
    values = {**STARTS, "fix_size": 1.0}
    assert preflight.finger_judged(TASK, values, 57.0, None) == preflight.finger(
        TASK, values, 57.0, None)

    def broken(*args):
        raise TypeError("a probe's fault")

    monkeypatch.setattr(preflight, "finger", broken)
    (said,) = preflight.finger_judged(TASK, values, 57.0, None)
    assert said.code == preflight.FINGER_NOT_JUDGED and not said.blocking
    assert said.is_warning and said.accepted_in == SESSION_KINDS
    assert "could not be judged" in said.detail and "a probe's fault" in said.detail


def _point_placed(tmp_path, monkeypatch) -> None:
    """The cage's tasks the fixture with its dot, and the window its touch holds wait on, placed by
    one setting of whole positions, `fix_at` (the Task 13b re-review's R1), at the center as the
    fixture's is."""
    folder = tmp_path / "tasks"
    folder.mkdir()
    text = (_cage.FIXTURES / _cage.TASK).read_text()
    for old, new in (
            ('FIX = Stimulus("fix", at=(0.0, 0.0),', 'FIX = Stimulus("fix", at=P("fix_at"),'),
            ('Window("fix", at=(0.0, 0.0),', 'Window("fix", at=P("fix_at"),'),
            ('Param("fix_size", unit="deg", low=0.0, start=3.0),',
             'Param("fix_size", unit="deg", low=0.0, start=3.0),\n        Param("fix_at", '
             'unit="deg", choices=((0.0, 0.0), (0.0, 1.0)), start=(0.0, 0.0)),'),
            ('    meanings={\n',
             '    meanings={\n        "fix_at": Meaning(NOT_DIFFICULTY, STIMULUS, note="where the '
             'dot is"),\n')):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    (folder / _cage.TASK).write_text(text)
    monkeypatch.setattr(_cage, "FIXTURES", folder)


def test_a_lane_whose_dot_one_point_setting_places_is_warned_at_its_start(tmp_path, monkeypatch):
    """The re-review's R1 through a kiosk lane: the fixture's dot placed by `fix_at` is judged at
    the run's start as the fixture's own is -- warned at 1°, not at its 3° start -- never dropped,
    and nothing says the check could not judge."""
    _point_placed(tmp_path, monkeypatch)
    small = _lane_warnings(tmp_path / "small", 1.0)
    assert preflight.DOT_UNDER_FINGER in small and preflight.FINGER_NOT_JUDGED not in small
    start = _lane_warnings(tmp_path / "start", None)
    assert preflight.DOT_UNDER_FINGER not in start and preflight.FINGER_NOT_JUDGED not in start


def _changed(tmp_path, *sent) -> tuple:
    """ab01's lane, both open on a simulated kiosk, turned once, then sent each `(name, value)` of
    `sent` mid-run, turned after each: the lane, and its `warnings.jsonl` rows."""
    from test_kiosk_controls import _both, _to
    from wl_xcon import link as wire

    cage, service, _ = _both(tmp_path)
    a = service.kiosk.lanes["ab01"]
    assert service.kiosk.turn("ab01")
    for name, value in sent:
        _step(service, _to("ab01", wire.SetParameter(name, value, _cage.STAFF)))
        assert service.kiosk.turn("ab01")
    return a, [json.loads(line) for line in
               (a.session.directory / "warnings.jsonl").read_text().splitlines()]


def test_a_lane_whose_dot_one_point_setting_places_takes_every_change_mid_run(
        tmp_path, monkeypatch):
    """The re-review's R1: on a lane whose dot `fix_at` places, a change mid-run of a setting the
    dot does not hang on, `fix_hold`, goes through -- not refused by a finger check that could not
    read the place -- and a change of the dot's size to 1° goes through with the finger's warning,
    a change's (`how` `set`)."""
    from test_kiosk_controls import _lane_refusals, _lines

    _point_placed(tmp_path, monkeypatch)
    a, rows = _changed(tmp_path / "cage", ("fix_hold", 0.4), ("fix_size", 1.0))
    assert _lane_refusals(a) == []
    assert (_lines(a)[-1]["params"]["fix_hold"], _lines(a)[-1]["params"]["fix_size"]) == (0.4, 1.0)
    (row,) = [row for row in rows if row["code"] == preflight.DOT_UNDER_FINGER]
    assert row["how"] == "set" and "1° wide" in row["detail"]
    assert all(row["code"] != preflight.FINGER_NOT_JUDGED for row in rows)


def test_a_finger_check_that_cannot_finish_refuses_no_change_and_says_so(tmp_path, monkeypatch):
    """**A warning-only check never refuses a change over its own fault** (the re-review's R1): with
    `preflight.finger` raising, a kiosk lane's run starts warned that the dot could not be judged,
    and a change of the dot's size mid-run goes through."""
    from test_kiosk_controls import _lane_refusals, _lines

    def broken(*args):
        raise TypeError("a probe's fault")

    monkeypatch.setattr(preflight, "finger", broken)
    assert preflight.FINGER_NOT_JUDGED in _lane_warnings(tmp_path / "start", 1.0)
    a, rows = _changed(tmp_path / "cage", ("fix_size", 1.0))
    assert _lane_refusals(a) == [] and _lines(a)[-1]["params"]["fix_size"] == 1.0
    assert any(row["code"] == preflight.FINGER_NOT_JUDGED for row in rows)


# --- the simulated cage ------------------------------------------------------------------------------


def test_the_simulated_cage_runs_a_session_of_the_fixture_to_its_end(tmp_path):
    """ab01 at the screen of a simulated kiosk plays the fixture's held-dot trial by the cage's own
    panel -- the dot held through the go, lifted, the target or the distractor touched -- until its
    lane's 8 trials are done: every trial an answer, at least one `correct` and paid at the
    calibrated volume of a dose, and the lane stopped at its trial count."""
    from wl_xcon import kiosk

    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01", accuracy=0.7, rt_s=0.3),
                                 _cage.Animal("cd02")], [_cage.arrive(1.0, "ab01")])
    assignment.propose(cage.subjects, "ab01", {"trials": 8}, _cage.STAFF, clock=cage.clock.wall)
    assignment.approve(cage.subjects, "ab01", _cage.ACKNOWLEDGED, _cage.STAFF,
                       clock=cage.clock.wall)
    service = _service(cage)
    _step(service, _kiosk_open())
    while cage.clock() < 120.0 and not (
            "ab01" in service.kiosk.lanes
            and service.kiosk.lanes["ab01"].state == kiosk.STOPPED):
        service.kiosk.step()

    lane = service.kiosk.lanes["ab01"]
    assert lane.state == kiosk.STOPPED
    lines = [json.loads(line) for line in
             (lane.session.directory / "trials.jsonl").read_text().splitlines()]
    outcomes = [line["outcome"] for line in lines if "outcome" in line]
    assert len(outcomes) == 8, outcomes
    assert set(outcomes) <= {"correct", "wrong_target"} and "correct" in outcomes, outcomes
    assert cage.pump.delivered == [_cage.ML_PER_DOSE] * outcomes.count("correct")
