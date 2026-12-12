"""The simulated eye through `gaze.Tracked` (XC-456; the pop-out search plan's Task 8).

Until this, a simulated session's animal was `simulate.Subject`, which fires a guard by a hazard rate
per guard type and has no gaze: a saccade "to the target" was a coin weighted by rates, wherever the
task drew the target, and the saccade rules the rig scores by (EYE-19) were never asked. The XC-410
review's probe L showed it: a state entered as gaze leaves the fixation window, asking for a saccade
to the target, scored where the eye lands on the rig, 24 of 24, and 115 CORRECT / 85 WRONG_TARGET by
the simulator's rates (`docs/research/2026-11-06-saccade-rules-probes/pL_exited_then_saccade.py`).

`simeye.Eye` is a gaze source that looks at what the display draws, and `gaze.Tracked` scores it,
so a simulated session of a task with gaze guards is scored by the rig's own eye rules, sample by
sample. The task here is that probe's shape in a whole trial, the pop-out search's (its design
§3.1): fixate, hold, the dot goes off as the items come on (the go), and the next saccade from
fixation is the answer, a state the eye leaving the fixation window enters asking where it lands.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import random
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from _builds import built_on, builds_of
from _rig import DIRECT
from wl_xcon import simeye, simulate
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.calibration import Fixation, Mapping, constellation, fit_eye
from wl_xcon.cli import _load_task
from wl_xcon.dio import Simulated as Card
from wl_xcon.eye import EyeReading, Tracker
from wl_xcon.gaze import Tracked
from wl_xcon.geometry import separation_deg
from wl_xcon.photometry import SRGB
from wl_xcon.run import Recorded, run_trial
from wl_xcon.saccade import Detector, detect
from wl_xcon.task import (After, Entered, Exited, Hold, On, Outcome, Pressed, SaccadeTo, State, Trial,
                          Window, placements)
from wl_xcon.taskd import Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump

#: The rig's frame period in a simulated session (`wlx run`'s, `wlx taskd`'s).
FRAME = 1 / 240

#: The pop-out search's trial (its design §3.1), as a task file: fixate within 2 s, hold 0.5 s, the
#: dot off and the four items on in one frame, the go; the eye leaving the fixation window (a
#: remembered one, the dot being gone) enters `flight`, which scores the saccade where it lands: on
#: the odd one, then held 0.3 s; on another item, an error; on empty space, an abort.
_TASK = '''
from wl_xcon.photometry import Gray
from wl_xcon.task import (
    OWED, REMEMBERED, After, Array, Choice, Counting, Disc, Entered, Exited, Hide, Hold,
    ObjectWindows, On, Outcome, P, Param, ReactionTime, Reward, SaccadeTo, Show, Square, State,
    Stimulus, Task, Trial, Window,
)

FIX = Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3, color=Gray(40.0)))
ITEMS = Stimulus("search", at=(0.0, 0.0), looks=Array(
    n=4, radius=8.0, target=P("target_index"), looks=Disc(size=1.0, color=Gray(40.0)),
    among=Square(size=1.0, color=Gray(40.0))))

search = Trial(
    start="await_fix",
    counting=Counting(after_stimulus=OWED, appears="go"),
    windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on="fix"),
             Window("center", at=(0.0, 0.0), radius=2.0, on=REMEMBERED),
             ObjectWindows(of="search", radius=1.5)],
    params=[Param("target_index", unit="index", low=0, high=3, start=1)],
    states=[
        State("await_fix", enter=[Show(FIX)],
              go=[On(Entered("fix"), "hold_fix"), On(After(2.0), Outcome.NO_FIXATION)]),
        State("hold_fix",
              go=[On(Hold("fix", 0.5), "go", do=[Hide("fix"), Show(ITEMS)]),
                  On(Exited("fix"), Outcome.FIXATION_BREAK),
                  On(After(10.0), Outcome.NO_FIXATION)]),
        State("go", go=[On(Exited("center"), "flight"), On(After(1.0), Outcome.NO_RESPONSE)]),
        State("flight", go=[On(SaccadeTo("search.target"), "hold_target"),
                            On(SaccadeTo("search.distractor"), Outcome.WRONG_TARGET),
                            On(After(0.3), Outcome.ABORT)]),
        State("hold_target",
              go=[On(Hold("search.target", 0.3), Outcome.CORRECT, do=[Reward("reward_correct")]),
                  On(Exited("search.target"), Outcome.TARGET_BREAK),
                  On(After(3.0), Outcome.NO_RESPONSE)]),
    ],
)

TASK = Task(
    {"search": search},
    default="search",
    reaction_time=ReactionTime("go", ("flight",), "from the go to the eye leaving the fixation window"),
    choice=Choice(objects=("search.target", "search.distractor"), by="saccade"),
    needs_fixed_head=True,
)
'''


@pytest.fixture(scope="module")
def search(tmp_path_factory) -> Trial:
    path = tmp_path_factory.mktemp("simeye") / "relay_search.py"
    path.write_text(_TASK)
    return _load_task(path).trial


class _Kept:
    """A gaze source that keeps each sample it hands over: the eye's, as `gaze.Tracked` read it."""

    def __init__(self, source, kept: list) -> None:
        self.source = source
        self.kept = kept

    def poll(self, at: float):
        sample = self.source.poll(at)
        self.kept.append(sample)
        return sample


class _Arrived:
    """Samples already made, one a poll: a trial's samples handed to `gaze.Tracked` again."""

    def __init__(self, samples: list) -> None:
        self.samples = samples
        self.polled = 0

    def poll(self, at: float):
        if self.polled >= len(self.samples):
            return None
        sample = self.samples[self.polled]
        self.polled += 1
        return sample


def _played(trial: Trial, eye, trials: int, values: dict) -> Counter:
    """`trials` trials of `trial` through the eye's own world, their outcomes counted."""
    outcomes = Counter()
    for _ in range(trials):
        world = eye.world(trial, values, FRAME)
        outcomes[run_trial(trial, world, FRAME, values=values, effects=Recorded()).outcome] += 1
    return outcomes


def _bounds() -> Bounds:
    return Bounds(
        subject="A",
        ceilings={
            "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
            "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def test_a_simulated_session_scores_as_gaze_tracked_does(tmp_path, monkeypatch):
    """**The XC-456 probe's case, a whole session**: a simulated session of a task with gaze guards,
    its world left to the session (`Session.world` unset), plays every trial through the eye, and
    each trial's recorded outcome is what `gaze.Tracked` makes of the samples the eye gave it,
    handed to a plain `Tracked` again: 200 trials, where the hazard simulator scored the same
    state 115 CORRECT / 85 WRONG_TARGET whatever its gaze did, having none. Its answers land on
    the odd one and on the others, as its accuracy has them."""
    path = tmp_path / "relay_search.py"
    path.write_text(_TASK)
    played = []
    made = simeye.Eye.world

    def world(eye, trial, values, frame_period):
        seen = made(eye, trial, values, frame_period)
        kept: list = []
        played.append((trial, dict(values), kept))
        seen.source = _Kept(seen.source, kept)
        return seen

    monkeypatch.setattr(simeye.Eye, "world", world)
    spec = SessionSpec(
        task=str(path), allocation="tasks/allocation.py", root=tmp_path,
        session_id="2027-01-14_01", subject="A", trials=200, frame_period=FRAME, seed=4,
        values={}, bounds=_bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=DIRECT, session_kind="training",
        calibration=SRGB,
    )
    session = Session(spec, card=Card(), pump=Pump())
    session.wall_clock = lambda: 1_700_000_000.0 + session.now()
    session.left_cage(at=session.wall_now())
    session.head_fixed(at=session.wall_now())

    session.run()

    rows = [json.loads(line)
            for line in (session.directory / "trials.jsonl").read_text().splitlines()]
    assert len(rows) >= 200
    assert len(played) == len(rows), "a trial of the session was not played through the eye"
    scored = [
        run_trial(trial, Tracked(Tracker(), simeye.MAPPING, trial, FRAME, values,
                                 source=_Arrived(kept)),
                  FRAME, values=values, effects=Recorded()).outcome.value
        for trial, values, kept in played
    ]
    assert [row["outcome"] for row in rows] == scored
    counted = Counter(scored)
    assert counted["correct"] >= 100 and counted["wrong_target"] >= 5, counted


def test_accuracy_one_scores_correct_every_answer(search):
    """An eye that always answers right, never early, scores CORRECT on every trial, wherever the
    display draws the odd one (each target index, so each a different place on the ring); one that
    never answers right lands on another item every time, WRONG_TARGET. The answer is where the
    eye goes, read from the display, and `gaze.Tracked` says where it landed."""
    for target in range(4):
        eye = simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=0.0, seed=target)
        assert _played(search, eye, 30, {"target_index": target}) == Counter(
            {Outcome.CORRECT: 30}), target

    wrong = simeye.Eye(accuracy=0.0, rt_median_s=0.2, early_rate=0.0, seed=9)
    assert _played(search, wrong, 30, {"target_index": 2}) == Counter({Outcome.WRONG_TARGET: 30})


def test_an_answer_with_no_distractor_drawn_lands_on_empty_space():
    """**Empty space** (the PI, 2026-11-07: "anything other than looking at the target with the
    next saccade from fix to the target is an error"; the pop-out search design §3.1): with nothing
    but the target drawn -- the reference detection task, one target
    10° out -- an answer that is not the target's lands at the target's eccentricity, in a
    direction away from every window by the margin, and the task scores no response; never in a
    window, and never anywhere but where a saccade of the answer's size goes."""
    trial = _load_task(Path("tasks/fixation_detection.py")).trial
    values = {param.name: param.start for param in trial.params}
    eye = simeye.Eye(accuracy=0.0, rt_median_s=0.2, early_rate=0.0, seed=4)
    directions = set()
    for _ in range(30):
        world = eye.world(trial, values, FRAME)
        result = run_trial(trial, world, FRAME, values=values, effects=Recorded())
        assert result.outcome is Outcome.NO_RESPONSE
        assert result.visited == ("await_fix", "hold_fix", "stim_on")
        assert separation_deg(0.0, 0.0, eye._x, eye._y) == pytest.approx(10.0)
        assert separation_deg(10.0, 0.0, eye._x, eye._y) > 3.0 + simeye.MARGIN_DEG
        assert separation_deg(0.0, 0.0, eye._x, eye._y) > 2.0 + simeye.MARGIN_DEG
        directions.add(round(eye._x, 6))
    assert len(directions) == 30, "each wrong answer a direction of its own"


def test_early_rate_produces_early_saccade_errors(search):
    """**Early, before the go** (the PI, 2026-11-07: "if a saccade starts during a cue, before the
    go period, that would be an early saccade error"): an eye early on every trial leaves the
    fixation window during the hold, FIXATION_BREAK, every trial; one never early never does; and
    one early on 30% of trials breaks on about that share, answering right on the rest."""
    values = {"target_index": 1}
    always = simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=1.0, seed=5)
    assert _played(search, always, 40, values) == Counter({Outcome.FIXATION_BREAK: 40})

    never = simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=0.0, seed=5)
    assert _played(search, never, 40, values) == Counter({Outcome.CORRECT: 40})

    some = _played(search, simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=0.3, seed=5),
                   400, values)
    assert set(some) == {Outcome.FIXATION_BREAK, Outcome.CORRECT}
    assert 0.24 <= some[Outcome.FIXATION_BREAK] / 400 <= 0.36, some


def test_the_detector_finds_its_saccades(search, monkeypatch):
    """**Its saccades are ones the rig's detector finds** (`saccade.Detector`, the online form
    `gaze.Tracked` feeds once a frame, and `saccade.detect`, the batch form it is checked against),
    at the 240 Hz a simulated session runs at: every saccade the eye makes in a trial and lands
    within it, once the detector has its warmup, is confirmed once, its onset within two samples of
    the eye's take-off, and the detector confirms none it did not make; the batch form measures
    each to within a quarter degree of the eye's own size; and so for a saccade of each size from
    1° to 12°, ten each. (One the eye makes during the warmup, its first sixty samples here, the
    detector may miss, or confirm from where it became ready, as it would a real eye's.)"""
    launched: list = []
    go = simeye.Eye._go

    def recorded(eye, frame, x, y):
        launched[-1].append((frame, separation_deg(eye._x, eye._y, x, y)))
        go(eye, frame, x, y)

    monkeypatch.setattr(simeye.Eye, "_go", recorded)
    eye = simeye.Eye(accuracy=0.7, rt_median_s=0.2, early_rate=0.2, seed=8)
    found = made = 0
    for trial_index in range(60):
        launched.append([])
        kept: list = []
        world = eye.world(search, {"target_index": trial_index % 4}, FRAME)
        world.source = _Kept(world.source, kept)
        run_trial(search, world, FRAME, values={"target_index": trial_index % 4},
                  effects=Recorded())
        gaze = [(sample.left.dpi_x(), sample.left.dpi_y()) for sample in kept]
        detector = Detector()
        onsets = []
        for index, position in enumerate(gaze):
            confirmed = detector.accept(index * FRAME, position)
            if confirmed is not None:
                onsets.append(confirmed.start)
        # The eye's frame `f` is sample `f - 1`; it is still at its start there, and moves from
        # the next. The warmup: no velocity threshold before 50 of them (`saccade.Params`).
        starts = [(frame - 1, size) for frame, size in launched[-1]]
        # A saccade the trial's end cuts off (an early one, ending it as it leaves the window) has
        # no landing in the trace to measure.
        late = [(start, size) for start, size in starts
                if start >= 60 and start + _samples_of(size) + 3 < len(gaze)]
        for start, _ in late:
            assert sum(1 for onset in onsets if abs(onset - start) <= 2) == 1, (trial_index,
                                                                               late, onsets)
        assert all(any(abs(onset - start) <= 2 for start, _ in starts)
                   for onset in onsets if onset >= 60), (trial_index, starts, onsets)
        runs = detect(gaze, [index * FRAME for index in range(len(gaze))])
        for start, size in late:
            measured = [run.amplitude_deg for run in runs if abs(run.start - start) <= 2]
            assert len(measured) == 1 and abs(measured[0] - size) <= 0.25, (start, size, runs)
        found += len(late)
        made += len(starts)
    assert found >= 40, (found, made)

    monkeypatch.setattr(simeye.Eye, "_go", go)
    for size in (1.0, 2.0, 4.0, 8.0, 12.0):
        for seed in range(10):
            still = simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=0.0, seed=seed)
            gaze = []
            for frame in range(1, 200):
                if frame == 100:
                    still._go(frame, size, 0.0)
                if still._flying:
                    still._fly(frame)
                sample = still.poll(frame * FRAME)
                gaze.append((sample.left.dpi_x(), sample.left.dpi_y()))
            detector = Detector()
            onsets = [confirmed.start for index, position in enumerate(gaze)
                      if (confirmed := detector.accept(index * FRAME, position)) is not None]
            assert len(onsets) == 1 and abs(onsets[0] - 99) <= 2, (size, seed, onsets)
            runs = detect(gaze, [index * FRAME for index in range(len(gaze))])
            assert len(runs) == 1 and abs(runs[0].amplitude_deg - size) <= 0.25, (size, runs)


def _samples_of(size: float) -> int:
    """How many samples a saccade of `size` degrees lasts, at this frame period."""
    return int((simeye.DURATION_S + simeye.DURATION_PER_DEG_S * size) / FRAME) + 1


#: **What a frame of a trial through `gaze.Tracked` builds** (XC-414; `tests/test_gaze.py`'s
#: `_ONCE_A_FRAME`): each eye's gaze through its map, and the two eyes' mean the detector is fed.
_TRACKED_FRAME = {("Mapping.degrees_of", "tuple"), ("Tracked.gaze_cyclopean", "tuple")}
#: **And what the eye's sample needs**: its Purkinje image, the pair `(x, y)` the map reads, the
#: one thing the eye builds each frame (the sample and its reading are calls, not seen here).
_THE_SAMPLE = {("Eye.poll", "tuple")}
#: What a frame that takes an edge builds besides (`tests/test_gaze.py`'s `_A_TRANSITION`): the
#: trial's record of it, and the effects the simulator's port logs.
_A_TRANSITION = {
    ("Shown.__new__", "tuple"), ("Placed.__new__", "tuple"), ("Changed.__new__", "tuple"),
    ("_apply", "tuple"), ("_apply", "dict"), ("_apply", "arguments"),
    ("Recorded.mark", "tuple"), ("Recorded.reward", "tuple"),
}


def test_a_frame_of_a_simulated_trial_builds_only_the_rig_s_and_the_eye_s_sample(search,
                                                                                 monkeypatch):
    """**Hot-path discipline** (CLAUDE.md): every frame `run_trial` runs of a trial through the
    eye -- fixating, holding, the go, the answer's flight and landing, the target held -- builds
    only what `gaze.Tracked` builds on a rig's frame and the eye's sample; the eye's decisions, a
    saccade's launch among them, build nothing. Measured on the whole frame, `run._Loop.frame` as
    `run_trial` calls it (`tests/test_gaze.py`'s measure, XC-414)."""
    from wl_xcon import run
    from wl_xcon.run import Changed, Confirmed, Placed, Shown

    records = {record.__new__.__code__: f"{record.__name__}.__new__"
               for record in (Shown, Placed, Changed, Confirmed)}
    eye = simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=0.0, seed=2)
    eye._x, eye._y = 8.0, 3.0  # away from the dot, so the trial begins with a saccade to it
    world = eye.world(search, {"target_index": 3}, FRAME)
    frame_of = run._Loop.frame
    measured, steady, took = [], set(), set()

    def measured_frame(loop, frame: int) -> bool:
        ended, states = [], len(loop.visited)

        def step() -> None:
            ended.append(frame_of(loop, frame))

        built = set(built_on(step, named=records))
        measured.append(frame)
        (took if ended[0] or len(loop.visited) != states else steady).update(built)
        return ended[0]

    monkeypatch.setattr(run._Loop, "frame", measured_frame)
    result = run_trial(search, world, FRAME, values={"target_index": 3}, effects=Recorded())

    assert result.outcome is Outcome.CORRECT
    assert result.visited == ("await_fix", "hold_fix", "go", "flight", "hold_target")
    assert measured == list(range(1, result.frames + 1))
    assert sorted(steady - _TRACKED_FRAME - _THE_SAMPLE) == []
    assert sorted(took - _TRACKED_FRAME - _THE_SAMPLE - _A_TRANSITION) == []
    assert builds_of(simeye.Seeing.display) == builds_of(simeye.Seeing.began) == []
    # And every path the eye can take on a frame, read whole, those this trial did not take too:
    # an answer to a distractor or to empty space, a look away, an early break.
    on_a_frame = (simeye.Eye.began, simeye.Eye.see, simeye.Eye._decide, simeye.Eye._plan,
                  simeye.Eye._launch, simeye.Eye._go, simeye.Eye._fly, simeye.Eye._aimed,
                  simeye.Eye._where, simeye.Eye._drawn, simeye.Eye._distractor,
                  simeye.Eye._empty, simeye.Eye._toward, simeye.Eye._clear)
    assert [built for method in on_a_frame for built in builds_of(method)] == []
    assert builds_of(simeye.Eye.poll) == [("Eye.poll", "tuple")]


def test_a_session_plays_a_gaze_task_through_the_eye_and_any_other_through_hazards(search):
    """**Which world a simulated session's trial gets** (`simulate.agent`, the session's default,
    `taskd.Session._agent`): a trial with gaze guards the rig's gaze world answers, the eye through
    `gaze.Tracked`; a trial with none, or with a guard no gaze world answers (a lever here), the
    hazard `Subject`, as before, since the rig's gaze world would never answer it."""
    subject = simulate.Subject(seed=1)
    make = simulate.agent(subject, simeye.Eye(accuracy=0.8, rt_median_s=0.2, early_rate=0.05,
                                              seed=1), FRAME)
    assert isinstance(make(search, {"target_index": 0}, 0), simeye.Seeing)

    timed = Trial(start="s", states=[State("s", go=[On(After(0.1), Outcome.CORRECT)])])
    assert make(timed, {}, 1) is subject

    lever = Trial(start="s", windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on="fix")],
                  states=[State("s", go=[On(Entered("fix"), Outcome.CORRECT),
                                         On(Pressed("lever"), Outcome.FALSE_ALARM),
                                         On(After(1.0), Outcome.NO_FIXATION)])])
    assert make(lever, {}, 2) is subject


def test_a_timer_from_a_window_edge_never_ends_its_state_through_the_eye_as_on_a_rig(search):
    """**XC-454, narrowed**: a timer counted from the eye leaving a window,
    `After(t, since=Exited(...))`, never starts through the rig's gaze world, which answers no
    window edge; the trial ends on another edge. Through the eye it never starts either, so a
    simulated session of such a task scores as the rig would; the hazard `Subject` fires it by its
    rate, so its census does not."""
    states = [
        state if state.name != "go" else replace(state, go=[
            On(After(0.05, since=Exited("center")), Outcome.EARLY_RESPONSE),
            On(SaccadeTo("search.target"), "hold_target"),
            On(SaccadeTo("search.distractor"), Outcome.WRONG_TARGET),
            On(After(1.0), Outcome.NO_RESPONSE)])
        for state in search.states
    ]
    timed = replace(search, states=states)
    eye = simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=0.0, seed=6)
    assert _played(timed, eye, 30, {"target_index": 0}) == Counter({Outcome.CORRECT: 30})

    hazards = simulate.Subject(seed=6, engagement=1.0, hazards={
        Entered: 20.0, Exited: 1.0, SaccadeTo: 2.0})
    census = simulate.simulate(timed, hazards, 200, FRAME, {"target_index": 0},
                               effects=Recorded())
    assert census.outcomes[Outcome.EARLY_RESPONSE] > 0


#: A catch trial, built here and not the pop-out's own: fixate, hold 0.3 s, four items (no target,
#: `found_by="none"`) come on beside the dot, the go; holding the fixation window 0.5 s is the
#: right answer (`CORRECT_REJECT`), leaving it a false alarm.
_CATCH = '''
from wl_xcon.photometry import Gray
from wl_xcon.task import (
    After, Array, Disc, Entered, Exited, Hold, ObjectWindows, On, Outcome, Show, Square, State,
    Stimulus, Task, Trial, Window,
)

FIX = Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3, color=Gray(40.0)))
ITEMS = Stimulus("ring", at=(0.0, 0.0), looks=Array(
    n=4, radius=8.0, target=0, looks=Square(size=1.0, color=Gray(40.0)),
    among=Square(size=1.0, color=Gray(40.0)), found_by="none"))

catch = Trial(
    start="await_fix",
    windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on="fix"),
             ObjectWindows(of="ring", radius=1.5)],
    states=[
        State("await_fix", enter=[Show(FIX)],
              go=[On(Entered("fix"), "hold_fix"), On(After(2.0), Outcome.NO_FIXATION)]),
        State("hold_fix",
              go=[On(Hold("fix", 0.3), "go", do=[Show(ITEMS)]),
                  On(Exited("fix"), Outcome.FIXATION_BREAK),
                  On(After(10.0), Outcome.NO_FIXATION)]),
        State("go", go=[On(Hold("fix", 0.5), Outcome.CORRECT_REJECT),
                        On(Exited("fix"), Outcome.FALSE_ALARM)]),
    ],
)

TASK = Task({"catch": catch}, default="catch", needs_fixed_head=True)
'''


@pytest.fixture(scope="module")
def catch(tmp_path_factory) -> Trial:
    path = tmp_path_factory.mktemp("simeye_catch") / "catch.py"
    path.write_text(_CATCH)
    return _load_task(path).trial


def test_at_its_false_alarm_rate_the_eye_leaves_a_catch_and_the_rig_scores_it_false_alarm(
        catch):
    """**A false alarm, scored by `gaze.Tracked`**: an eye that false-alarms on every trial leaves
    the fixation window in the catch's go, to an item drawn, and the rig scores FALSE_ALARM every
    time; one that false-alarms on about 30% is scored so on about that share. The landing is
    where the display draws an item (a distractor, the array having no target)."""
    always = simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=0.0, seed=3, false_alarm_rate=1.0)
    landed = []
    for _ in range(30):
        world = always.world(catch, {}, FRAME)
        result = run_trial(catch, world, FRAME, values={}, effects=Recorded())
        assert result.outcome is Outcome.FALSE_ALARM, result.outcome
        landed.append((round(always._to_x, 3), round(always._to_y, 3)))
        assert separation_deg(0.0, 0.0, always._to_x, always._to_y) == pytest.approx(8.0, abs=1e-6)
    assert len(set(landed)) <= 4, landed

    some = _played(catch, simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=0.0, seed=3,
                                     false_alarm_rate=0.3), 400, {})
    assert set(some) == {Outcome.FALSE_ALARM, Outcome.CORRECT_REJECT}, some
    assert 0.24 <= some[Outcome.FALSE_ALARM] / 400 <= 0.36, some


def test_otherwise_it_holds_a_catch_and_is_rewarded(catch):
    """At a false-alarm rate of 0 the eye holds the fixation window through the catch's go, and the
    rig scores CORRECT_REJECT on every trial (the right outcome a reward follows)."""
    eye = simeye.Eye(accuracy=0.5, rt_median_s=0.2, early_rate=0.0, seed=3, false_alarm_rate=0.0)
    assert _played(catch, eye, 30, {}) == Counter({Outcome.CORRECT_REJECT: 30})
    assert Outcome.CORRECT_REJECT in simeye.RIGHT


#: A seeded eye's 60 trials of the pop-out search as the eye played them before it had a false-alarm
#: rate (captured at 9fe57bcb), and the next draw of each of its two generators after them.
_BEFORE = (
    "correct wrong_target correct correct correct correct wrong_target correct fixation_break "
    "correct no_fixation fixation_break no_fixation correct no_fixation correct wrong_target "
    "correct correct no_fixation wrong_target wrong_target correct fixation_break no_fixation "
    "wrong_target correct correct correct fixation_break fixation_break correct correct correct "
    "fixation_break no_fixation correct correct correct fixation_break correct wrong_target "
    "correct correct fixation_break wrong_target fixation_break correct correct correct "
    "wrong_target correct correct fixation_break correct correct correct correct correct correct"
).split()


def test_a_false_alarm_rate_of_0_moves_no_earlier_session(search):
    """**Nothing before moves at 0**: a seeded eye's 60 trials (engaged 90%, early 15%, accurate
    80%) score as they did before the rate existed, and each generator is where it was, so no draw
    was added or moved. The rate unset is the rate of 0."""
    for kwargs in ({}, {"false_alarm_rate": 0.0}):
        eye = simeye.Eye(accuracy=0.8, rt_median_s=0.2, early_rate=0.15, seed=11,
                         engagement=0.9, **kwargs)
        played = []
        for index in range(60):
            values = {"target_index": index % 4}
            world = eye.world(search, values, FRAME)
            played.append(run_trial(search, world, FRAME, values=values,
                                    effects=Recorded()).outcome.value)
        assert played == _BEFORE, kwargs
        assert eye._rng.random() == 0.07055165467659386
        assert eye._noise.random() == 0.8441510596975613


def test_a_false_alarm_rate_is_a_probability():
    for bad in (-0.1, 1.5):
        with pytest.raises(ValueError, match="false_alarm_rate"):
            simeye.Eye(accuracy=1.0, rt_median_s=0.2, early_rate=0.0, seed=1, false_alarm_rate=bad)


# --- Real optics, drift and lost reflections (the eye-calibration block's design §16) ----------

#: Four arrangements of the optics, as `tools/calibration_design.py` names them.
_MODERATE = {"yaw_deg": 25.0, "pitch_deg": 10.0, "kappa": 0.04}
_NEAR_AXIAL = {"yaw_deg": 5.0, "pitch_deg": 2.0, "kappa": 0.01}
#: Direct view's nineteen dots (the design's §2): `calibration.constellation`'s thirteen, and six.
_DOTS = tuple(sorted(set(constellation(DIRECT)) | {
    (7.0, 0.0), (-7.0, 0.0), (0.0, 7.0), (0.0, -7.0), (2.71, 2.71), (-2.71, -2.71)}))
#: The calibration task's trial, and what its display draws while its dot is up.
_DOT_UP = {"cal_target": None}


@pytest.fixture(scope="module")
def dot_trial() -> Trial:
    return _load_task(Path("tasks/calibration.py")).trial


def _eye(seed: int = 7, rt_median_s: float = 0.02, realism="plain", **faults) -> simeye.Eye:
    """An eye that always looks, soon; with realism, its two eyes' optics not alike."""
    if realism == "plain":
        realism = simeye.Realism(simeye.Optics(**_MODERATE), simeye.Optics(**_NEAR_AXIAL), **faults)
    return simeye.Eye(accuracy=1.0, rt_median_s=rt_median_s, early_rate=0.0, seed=seed,
                      realism=realism)


def _asked(dot, window: float = 4.0) -> dict:
    return {"target_x": dot[0], "target_y": dot[1], "cal_window": window, "fix_acquisition": 4.0,
            "cal_hold": 0.6, "target_luminance": 40.0}


def _looks(eye, trial: Trial, dot, window: float = 4.0, frames: int = 60):
    """A trial with one dot up, long enough for the eye to land: its sample then."""
    eye.new_trial(trial, _asked(dot, window), FRAME)
    eye.began("await_fix", 1)
    for frame in range(1, frames + 1):
        eye.see(_DOT_UP, frame)
    return eye.poll(0.0)


def _read_back(optics: simeye.Optics, raw) -> tuple:
    """Where gaze is for `optics` to send `raw`: the forward model turned around by Newton's
    method, so a test reads degrees without taking the eye's word for them."""
    x = y = 0.0
    h = 1e-6
    for _ in range(50):
        at = optics.raw(x, y)
        a, c = [(p - q) / h for p, q in zip(optics.raw(x + h, y), at)]
        b, d = [(p - q) / h for p, q in zip(optics.raw(x, y + h), at)]
        u, v = raw[0] - at[0], raw[1] - at[1]
        step = ((d * u - b * v) / (a * d - b * c), (a * v - c * u) / (a * d - b * c))
        x, y = x + step[0], y + step[1]
        if max(map(abs, step)) < 1e-12:
            break
    return (x, y)


def _seen(sample) -> str:
    """Which eyes a sample says are valid, in `Eye.truth`'s words."""
    return {(True, True): "both", (True, False): "left", (False, True): "right",
            (False, False): "none"}[sample.left.valid, sample.right.valid]


#: The first 2,000 samples of seed 7 in the search task, each its number and its image to nine
#: places, as the eye made them before it had realism (captured at 9313958b).
_SAMPLES_BEFORE = "c0feb3b0513d8fb3a32ee4b62c019f25191d46e3546b0d16d49575490d17f27c"


def test_no_realism_is_the_eye_it_was(search):
    """**`None` is the eye as it was**, sample for sample: the first 2,000 of seed 7 in the search
    task, over trials answered right and wrong, broken early and not engaged in, are those it made
    before (captured then), and the same whether `realism` is left out or given as `None`. One
    reading serves both eyes, P4 and the pupil at zero, and no truth is kept."""
    made = []
    for given in ({}, {"realism": None}):
        eye = simeye.Eye(accuracy=0.8, rt_median_s=0.2, early_rate=0.15, seed=7, engagement=0.9,
                         **given)
        kept: list = []
        index = 0
        while len(kept) < 2000:
            values = {"target_index": index % 4}
            world = eye.world(search, values, FRAME)
            world.source = _Kept(world.source, kept)
            run_trial(search, world, FRAME, values=values, effects=Recorded())
            index += 1
        made.append(kept[:2000])
        assert eye.truth == []
    assert made[0] == made[1]
    for sample in made[0]:
        assert sample.left is sample.right
        assert sample.left == EyeReading(sample.left.frame, (0.0, 0.0), 1.0, sample.left.p1,
                                         (0.0, 0.0))
    written = "\n".join(f"{s.left.frame} {s.left.p1[0]:.9f} {s.left.p1[1]:.9f}" for s in made[0])
    assert hashlib.sha256(written.encode()).hexdigest() == _SAMPLES_BEFORE


def _design_tool():
    """`tools/calibration_design.py`, which measures with wl-preproc's own metric and so cannot be
    read without it (`tests/test_calibration_design.py`)."""
    try:
        import wl_preproc.eye.calibration  # noqa: F401
    except ImportError as exc:  # pragma: no cover - exercised by the CI job
        if os.environ.get("WLX_REQUIRE_PREPROC") == "1":
            raise AssertionError(f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable "
                                 f"({exc})") from exc
        pytest.skip("wl-preproc checkout not beside this repo; the tool cannot run")
    path = Path(__file__).resolve().parents[1] / "tools" / "calibration_design.py"
    spec = importlib.util.spec_from_file_location("calibration_design_for_simeye", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        del sys.modules[spec.name]
    return module


def test_the_optics_are_the_design_tools():
    """**The eye's optics are the design tool's forward model**, on plain floats: for each of its
    four arrangements and the nineteen dots, the same raw vector to 1e-12."""
    tool = _design_tool()
    assert len(_DOTS) == 19 and len(tool.OPTICS) == 4
    for name, given in tool.OPTICS.items():
        optics = simeye.Optics(**given)
        expected = tool.forward(np.array(_DOTS), **given)
        for dot, theirs in zip(_DOTS, expected):
            ours = optics.raw(*dot)
            assert all(type(value) is float for value in ours)
            assert ours == pytest.approx(tuple(theirs), abs=1e-12, rel=0.0), (name, dot)


@pytest.mark.parametrize("message", ["marks", "openiris"])
def test_each_eye_sends_its_own_optics_of_where_it_looks(dot_trial, message, monkeypatch):
    """P1 less P4 is each eye's own optics at the gaze, noise aside, in both messages; a valid eye
    is the tracker's word with marks and this rig's without."""
    monkeypatch.setattr(simeye, "NOISE_DEG", 0.0)
    eye = _eye(message=message)
    for number, dot in enumerate([(0.0, 0.0), (7.0, 0.0), (-10.8375, 10.8375)], start=1):
        sample = _looks(eye, dot_trial, dot)
        assert eye.truth[-1] == ("both", *dot)
        for reading, optics in ((sample.left, _MODERATE), (sample.right, _NEAR_AXIAL)):
            assert reading.valid and reading.why == "" and reading.frame == number
            assert reading.said_by == ("tracker" if message == "marks" else "inferred")
            assert reading.dpi() == pytest.approx(simeye.Optics(**optics).raw(*dot), abs=1e-12)


def test_the_noise_is_in_degrees_before_the_optics(dot_trial):
    """Each sample's noise is `NOISE_DEG` of gaze, as it was, drawn from the same generator: the
    optics are asked for where the noisy eye looks."""
    eye = _eye()
    _looks(eye, dot_trial, (7.0, 0.0))
    expected = random.Random("7: the simulated eye's noise")
    expected.gauss(0.0, 1.0), expected.gauss(0.0, 1.0)
    for _ in range(20):
        x = 7.0 + expected.gauss(0.0, simeye.NOISE_DEG)
        y = expected.gauss(0.0, simeye.NOISE_DEG)
        sample = eye.poll(0.0)
        assert sample.left.dpi() == simeye.Optics(**_MODERATE).raw(x, y)
        assert sample.right.dpi() == simeye.Optics(**_NEAR_AXIAL).raw(x, y)


@pytest.mark.parametrize("message, why, said_by", [("marks", "P4 lost", "tracker"),
                                                   ("openiris", "no P4", "inferred")])
def test_p4_is_lost_past_its_limit_in_both_message_forms(dot_trial, message, why, said_by):
    """**P4 hidden past 10°**: fixating 10.8375° out loses both eyes, 7° neither, said as our own
    tracker would mark it and as OpenIris's zeros are read. The limit is a true angle: a dot 8°
    across and 8° up, 11.2° out, is past it."""
    eye = _eye(message=message, p4_limit_deg=10.0, p4_scatter_deg=0.0)

    for dot, lost in (((10.8375, 0.0), True), ((7.0, 0.0), False), ((0.0, -10.8375), True),
                      ((8.0, 8.0), True), ((0.0, 0.0), False)):
        sample = _looks(eye, dot_trial, dot)
        for reading in (sample.left, sample.right):
            assert (reading.valid, reading.why, reading.said_by) \
                == ((False, why, said_by) if lost
                    else (True, "", "tracker" if message == "marks" else "inferred")), dot
            assert reading.frame == sample.left.frame > 0
        assert eye.truth[-1] == ("none" if lost else "both", *dot)


def test_the_p4_limit_is_drawn_once_a_fixation(dot_trial):
    """**It varies from hold to hold, and not within one**: about a 10° limit with a 1° spread, a
    dot 10.8375° out is lost on the share of fixations whose limit fell short of it, 80%, in both
    eyes at once; and every sample of a fixation says the same. The same dot asked again is a new
    fixation."""
    eye = _eye(p4_limit_deg=10.0)
    lost = 0
    for _ in range(1000):
        first = _seen(_looks(eye, dot_trial, (10.8375, 0.0)))
        assert first in ("none", "both")
        assert {_seen(eye.poll(0.0)) for _ in range(5)} == {first}
        lost += first == "none"
    assert 0.75 <= lost / 1000 <= 0.85, lost


@pytest.mark.parametrize("message", ["marks", "openiris"])
def test_an_eye_lost_for_a_stretch_flickering_and_for_good(dot_trial, message):
    """**The three shapes of `EyeLoss`**, in the eye's own seconds, the first sample at 0: the left
    lost from 0.5 s to 1 s; the right, from 1.5 s to 2.5 s, lost for a tenth of a second and seen
    for the next; both from 3 s for good. `truth` says which eyes were seen on every sample, and
    each sample's `valid` agrees."""
    eye = _eye(message=message, losses=(
        simeye.EyeLoss("left", 0.5, 1.0), simeye.EyeLoss("right", 1.5, 2.5, 0.1, why="blink"),
        simeye.EyeLoss("both", 3.0, why="no P1")))
    eye.new_trial(dot_trial, _asked((0.0, 0.0)), FRAME)

    samples = [eye.poll(index * FRAME) for index in range(960)]

    def expected(index: int) -> str:
        if 120 <= index < 240:
            return "right"
        if 360 <= index < 600 and (index - 360) // 24 % 2 == 0:
            return "left"
        return "none" if index >= 720 else "both"

    assert [row[0] for row in eye.truth] == [expected(index) for index in range(960)]
    assert [_seen(sample) for sample in samples] == [row[0] for row in eye.truth]
    if message == "marks":
        assert (samples[120].left.why, samples[360].right.why, samples[720].left.why) \
            == ("other loss", "blink", "no P1")
        assert samples[120].left.said_by == "tracker"
    else:
        assert (samples[120].left.why, samples[360].right.why, samples[720].left.why) \
            == ("no pupil", "no pupil", "no P1")
        assert samples[120].left.said_by == "inferred"
    assert samples[120].left.frame == samples[120].right.frame == 121


def test_drift_and_a_jump_move_the_reading_not_the_gaze(dot_trial, monkeypatch):
    """**What the raw signal means moves, never where the eye looks**: at 3° an hour for 600 s the
    reading is 0.5° off, read back through each eye's own optics; a jump of 0.4° moves it by that
    from its instant on, two add up; and where it truly looks is the same without either."""
    monkeypatch.setattr(simeye, "NOISE_DEG", 0.0)

    def watched(**faults) -> tuple:
        eye = _eye(**faults)
        _looks(eye, dot_trial, (2.71, 2.71))
        eye._frame_period = 1.0  # a sample a second, so ten minutes are 600 samples
        samples = [eye.poll(0.0) for _ in range(600)]
        return eye, samples

    still, plain = watched()
    drifting, drifted = watched(drift_deg_per_hour=(3.0, -1.5))
    jumping, jumped = watched(jumps=((100.0, 0.4, 0.0), (300.0, 0.0, -0.2)))
    assert still.truth == drifting.truth == jumping.truth
    assert {row[1:] for row in still.truth} == {(2.71, 2.71)}

    for which, given in (("left", _MODERATE), ("right", _NEAR_AXIAL)):
        optics = simeye.Optics(**given)

        def moved(samples, index: int) -> tuple:
            """How far sample `index` of the eye, counted from 0, reads from where it looks."""
            reading = getattr(samples[index - 1], which)
            x, y = _read_back(optics, reading.dpi())
            return (x - 2.71, y - 2.71)

        assert moved(plain, 600) == pytest.approx((0.0, 0.0), abs=1e-9)
        assert moved(drifted, 600) == pytest.approx((0.5, -0.25), abs=1e-9)
        assert moved(drifted, 300) == pytest.approx((0.25, -0.125), abs=1e-9)
        assert moved(jumped, 99) == pytest.approx((0.0, 0.0), abs=1e-9)
        assert moved(jumped, 100) == pytest.approx((0.4, 0.0), abs=1e-9)
        assert moved(jumped, 600) == pytest.approx((0.4, -0.2), abs=1e-9)


def test_it_never_looks_at_a_dot_it_refuses(dot_trial):
    """**A refused dot is never looked at**, whichever dot was up before it: the eye stays where it
    was, or looks away where that is inside the refused dot's window, so a hold there is not its
    doing. Every other dot is looked at."""
    refused = ((0.0, 0.0), (10.8375, 10.8375))
    eye = _eye(refuses=refused)
    looked = 0
    for dot in [*_DOTS, (2.71, 2.71), (0.0, 0.0), (7.0, 0.0), (10.8375, 10.8375)] * 3:
        _looks(eye, dot_trial, dot)
        _, x, y = eye.truth[-1]
        if dot in refused:
            assert separation_deg(x, y, *dot) > 4.0, dot
        else:
            assert (x, y) == dot
            looked += 1
    assert looked == 3 * (17 + 2)

    # Having looked away, it is still away as the next trial begins, not back on the dot before.
    _looks(eye, dot_trial, (2.71, 2.71))
    _looks(eye, dot_trial, (0.0, 0.0))
    away = eye.truth[-1][1:]
    assert _looks(eye, dot_trial, (0.0, 0.0), frames=1) and eye.truth[-1][1:] == away


def _answers(search: Trial, accuracy: float, refuses) -> set:
    """Where an eye that refuses `refuses` is after the go of each of 20 search trials, the target
    the first item."""
    optics = simeye.Optics(**_MODERATE)
    eye = simeye.Eye(accuracy=accuracy, rt_median_s=0.02, early_rate=0.0, seed=3,
                     realism=simeye.Realism(optics, optics, refuses=tuple(refuses)))
    landed = set()
    for _ in range(20):
        eye.world(search, {"target_index": 0}, FRAME)
        eye.began("await_fix", 1)
        for frame in range(1, 61):
            eye.see({"fix": search.states[0].enter[0].stimulus}, frame)
        eye.began("go", 61)
        shown = {"search": search.states[1].go[0].do[1].stimulus}
        for frame in range(61, 200):
            eye.see(shown, frame)
        eye.poll(0.0)
        landed.add(eye.truth[-1][1:])
    return landed


def test_it_never_answers_to_a_target_or_a_distractor_it_refuses(search):
    """Refusing holds for what a saccade answers to as well. Of the search task's four items, 8°
    out: refusing the target, it does not answer, and stays at the center; an eye that always errs
    goes to the one distractor it does not refuse, and refusing all three, to empty space."""
    (option,) = next(iter(placements(search, {"target_index": 0}).values()))
    target, *others = [option.windows[name].at for of in ("search.target", "search.distractor")
                       for name in option.members[of]]
    assert len(others) == 3
    assert _answers(search, 1.0, ()) == {target}
    assert _answers(search, 1.0, (target,)) == {(0.0, 0.0)}

    assert _answers(search, 0.0, ()) == set(others)
    assert _answers(search, 0.0, others[:2]) == {others[2]}
    empty = _answers(search, 0.0, others)
    assert len(empty) == 20
    assert all(separation_deg(*at, *item) > 1.5 for at in empty for item in (target, *others))


def test_a_habit_moves_every_fixation_alike(dot_trial):
    """**An off-center habit**: with no scatter every landing is the dot plus the habit, at the
    center and 7° out, whichever dot it came from."""
    eye = _eye(habit_deg=(0.5, 0.0))
    for dot in ((0.0, 0.0), (7.0, 0.0)) * 20:
        _looks(eye, dot_trial, dot)
        assert eye.truth[-1][1:] == pytest.approx((dot[0] + 0.5, dot[1]), abs=1e-9)


def test_it_looks_at_the_dot_drawn_though_another_s_window_holds_it(dot_trial):
    """**It looks at the dot, not into the window**: the dots nearest the center are 3.8° from it,
    inside a 4° window, and an eye left on one would be read as held on the other. Without
    realism the eye stays, as it always has."""
    for dots in (((0.0, 0.0), (2.71, 2.71)), ((2.71, 2.71), (0.0, 0.0)),
                 ((7.0, 0.0), (10.8375, 0.0))):
        eye = _eye()
        _looks(eye, dot_trial, dots[0])
        _looks(eye, dot_trial, dots[1])
        assert eye.truth[-1][1:] == dots[1]

    before = _eye(realism=None)
    _looks(before, dot_trial, (2.71, 2.71))
    sample = _looks(before, dot_trial, (0.0, 0.0))
    assert sample.left.dpi() == pytest.approx((2.71, 2.71), abs=0.2)


def test_scatter_is_per_fixation(dot_trial):
    """**Scatter is where a fixation lands**, not a sample's noise: over 4,000 fixations its spread
    is the 0.35° asked for on each axis, about the dot and its axes apart from each other; a
    fixation stays where it landed. Asking the same dot again is a new fixation, and so is each
    saccade within a trial."""
    eye = _eye(scatter_deg=0.35)
    _looks(eye, dot_trial, (0.0, 0.0))
    _looks(eye, dot_trial, (7.0, 0.0), frames=1)
    _, x, y = eye.truth[-1]
    for frame in range(2, 61):
        eye.see(_DOT_UP, frame)
    eye.poll(0.0)
    assert eye.truth[-1][1:] != pytest.approx((x + 7.0, y), abs=1e-6)
    eye = _eye(scatter_deg=0.35)
    across, up = [], []
    for index in range(4000):
        dot = ((0.0, 0.0), (7.0, 0.0), (7.0, 0.0))[index % 3]
        _looks(eye, dot_trial, dot, frames=40)
        _, x, y = eye.truth[-1]
        across.append(x - dot[0])
        up.append(y - dot[1])
        if index < 50:
            eye.see(_DOT_UP, 41)
            eye.poll(0.0)
            assert eye.truth[-1][1:] == (x, y)
    assert len(set(across)) == len(set(up)) == 4000
    assert abs(np.std(across) - 0.35) < 0.02 and abs(np.std(up) - 0.35) < 0.02
    assert abs(np.mean(across)) < 0.03 and abs(np.mean(up)) < 0.03
    assert abs(np.corrcoef(across, up)[0, 1]) < 0.06


def test_the_faults_draw_from_a_generator_of_their_own(dot_trial):
    """**No fault moves a draw the eye made before**: with every fault on, what it decides and its
    samples' noise are drawn as with none, so each generator stands where it would; the faults' is
    seeded from the same seed, and another seed faults otherwise. Turning one fault on moves no
    other's draws."""
    def played(seed: int = 7, **faults):
        eye = _eye(seed=seed, **faults)
        for dot in _DOTS:
            _looks(eye, dot_trial, dot)
        return eye

    plain = played()
    faulty = played(scatter_deg=0.35, habit_deg=(0.2, 0.1), p4_limit_deg=10.0,
                    drift_deg_per_hour=(3.0, 0.0), jumps=((0.5, 0.4, 0.0),),
                    losses=(simeye.EyeLoss("left", 0.0, 1.0),), message="openiris")
    assert plain._rng.getstate() == faulty._rng.getstate()
    assert plain._noise.getstate() == faulty._noise.getstate()

    scattered = played(scatter_deg=0.35)
    assert [row[1:] for row in scattered.truth] == [
        row[1:] for row in played(scatter_deg=0.35, p4_limit_deg=10.0).truth]
    assert scattered.truth == played(scatter_deg=0.35).truth
    assert scattered.truth != played(seed=8, scatter_deg=0.35).truth
    # Three draws a fixation: across, up, and the P4 limit.
    expected = random.Random("7: the simulated eye's faults")
    eye = _eye(scatter_deg=1.0)
    fixations = [(expected.gauss(0.0, 1.0), expected.gauss(0.0, 1.0), expected.gauss(0.0, 1.0))
                 for _ in range(10)]
    _looks(eye, dot_trial, (0.0, 0.0), window=8.0)
    assert any(eye.truth[-1][1:] == pytest.approx(drawn[:2]) for drawn in fixations)
    # A look away is a fixation too, with a P4 limit of its own: here the eye's making, each of two
    # trials' beginnings, a look at a dot and a look away from one, five in all.
    expected = random.Random("7: the simulated eye's faults")
    for _ in range(5 * 3):
        expected.gauss(0.0, 1.0)
    eye = _eye(refuses=((0.0, 0.0),))
    _looks(eye, dot_trial, (2.71, 2.71))
    _looks(eye, dot_trial, (0.0, 0.0))
    assert eye._faults.getstate() == expected.getstate()


def test_a_calibrated_rig_scores_its_holds_and_its_losses(dot_trial, monkeypatch):
    """**The whole path**: the calibration task played by `gaze.Tracked` on this eye, through a map
    fitted to each eye's optics. Where it holds a dot the trial is CORRECT, at each dot P4 is seen
    at; a dot past the P4 limit is TRACKER_LOST, and one it refuses is never held. The loss
    tolerance is the 2 s the design gives this task (its §13): an eye still on a dot past the limit
    as the next trial begins is lost until it looks."""
    trial = replace(dot_trial, tolerances=replace(dot_trial.tolerances, tracker_lost=2.0))
    optics = (simeye.Optics(**_MODERATE), simeye.Optics(**_NEAR_AXIAL))
    maps = [fit_eye(tuple(Fixation(of.raw(*dot), dot) for dot in _DOTS))[0] for of in optics]
    monkeypatch.setattr(simeye, "MAPPING", Mapping(1, _DOTS, *maps))
    for message in ("marks", "openiris"):
        eye = _eye(message=message, rt_median_s=0.2, scatter_deg=0.2, p4_limit_deg=10.0,
                   p4_scatter_deg=0.0, refuses=((0.0, 7.0),))
        for dot in _DOTS:
            outcome = run_trial(trial, eye.world(trial, _asked(dot), FRAME), FRAME,
                                values=_asked(dot), effects=Recorded()).outcome
            if dot == (0.0, 7.0):
                assert outcome in (Outcome.NO_FIXATION, Outcome.FIXATION_BREAK,
                                   Outcome.TRACKER_LOST), dot
            elif separation_deg(0.0, 0.0, *dot) > 10.0:
                assert outcome is Outcome.TRACKER_LOST, dot
            else:
                assert outcome is Outcome.CORRECT, dot


def test_a_fault_that_cannot_be_is_refused():
    """A setting no eye could have is refused where it is written, not found out mid-test."""
    optics = simeye.Optics(**_MODERATE)
    for bad, says in (({"message": "openIris"}, "message"), ({"scatter_deg": -0.1}, "scatter_deg"),
                      ({"p4_scatter_deg": -1.0}, "p4_scatter_deg"),
                      ({"p4_limit_deg": float("nan")}, "p4_limit_deg")):
        with pytest.raises(ValueError, match=says):
            simeye.Realism(optics, optics, **bad)
    for bad, says in ((("neither", 0.0), "which"), (("left", 1.0, 1.0), "to_s"),
                      (("left", 0.0, None, 0.0), "flicker_s"),
                      (("left", 0.0, None, None, "asleep"), "why"),
                      (("left", 0.0, None, None, ""), "why"),
                      (("left", 0.0, None, None, "map"), "why"),
                      (("left", float("nan")), "from_s")):
        with pytest.raises(ValueError, match=says):
            simeye.EyeLoss(*bad)


def test_a_realistic_eye_s_decisions_build_nothing_on_a_frame():
    """**Hot-path discipline**: with realism on, a decision, a landing and the draws of a fixation
    still build nothing. The sample does: two readings' images and the truth's row, and OpenIris's
    datagram. No rig runs it."""
    on_a_frame = (simeye.Eye._look, simeye.Eye._look_away, simeye.Eye._fixation,
                  simeye.Eye._shown, simeye.Eye._refused, simeye.Eye._where, simeye.Eye._decide)
    assert [built for method in on_a_frame for built in builds_of(method)] == []
    assert builds_of(simeye.Eye.poll) == [("Eye.poll", "tuple")]
