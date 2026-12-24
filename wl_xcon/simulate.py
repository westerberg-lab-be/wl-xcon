"""Simulated sessions, and the census that makes them evidence.

S9 §5: this is the D4 acceptance test, not a convenience. The load-time checks
prove a task is well *formed*; simulation proves it is well *behaved* -- every
outcome reachable by something an animal might plausibly do, no state starved,
nothing hanging.

The subject models **outcome distributions and reaction times, not realistic gaze
traces** (M0 §4). A per-guard hazard rate gives geometric latencies, which is a
reaction-time model and is enough to answer the questions simulation is asked.
Anything more faithful is what replayed recordings are for, and a synthetic animal
that looked convincing would invite exactly the confusion between the two.

**A simulated session of a task with gaze guards plays it with the simulated eye instead**
(`agent`; XC-456, the pop-out search build, 2026-11-07): `simeye.Eye` makes gaze samples from what
the display draws, and `gaze.Tracked`, the rig's own gaze world, scores them, so a session's
outcomes are what the rig's eye rules (EYE-19) make of where the eye went. The hazard `Subject`
had no gaze: its saccade "to the target" landed wherever the guard asking named, at a rate, so the
XC-410 review's probe L scored 115 CORRECT / 85 WRONG_TARGET by the rates where the rig scored where
the eye landed. The `Subject` stays for a trial with no gaze guard, or with a guard no gaze world
answers (`gazes`), and for a census given one (`simulate`), as before.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from dataclasses import dataclass, field

from typing import TYPE_CHECKING

from wl_xcon.eye import SourceFacts
from wl_xcon.run import Result, rig_rt_s, run_trial
from wl_xcon.simeye import Eye
from wl_xcon.task import (
    After,
    ByHand,
    ObjectWindows,
    Entered,
    expand_windows,
    Exited,
    Guard,
    Hold,
    Outcome,
    RIGHT,
    Remembered,
    SaccadeOnset,
    SaccadeTo,
    Task,
    Trial,
    array_actions,
    place_targets,
    placements,
)

if TYPE_CHECKING:
    from wl_xcon.record import SessionRecord


@dataclass
class Subject:
    """A behaving animal, to the fidelity simulation needs.

    `hazards` maps a guard *type* to a **rate in events per second**, converted to a
    per-frame probability by the frame period. Rates rather than probabilities
    because a per-frame number means something different at every refresh rate --
    0.01 per frame is a 51% chance of breaking across a 0.3 s hold at 240 Hz and 16%
    at 60 Hz -- and the animal does not know the refresh rate. S0's dual-mode panel
    makes that a rate change *within* a session, so a subject expressed per frame
    would describe a different animal in each mode.

    Seeded, because a simulated session that cannot be reproduced is an anecdote.

    **`engagement` is not a refinement, it is what makes the model able to produce
    a no-response at all.** A pure hazard fires eventually given enough frames --
    at 0.25 per frame over a 2 s window the chance of never acquiring fixation is
    about 10^-25 -- so a hazard-only animal never fails to engage, and NO_FIXATION,
    the commonest real abort, would be unreachable in every simulated session. The
    first run of this module demonstrated exactly that, which is the kind of thing
    simulation exists to find. So engagement is decided **once per trial**: a
    disengaged animal ignores the world for the whole trial and the task falls
    through to its time bounds.

    **`lapse` is the same argument one level down, and it was found the same way.**
    Engagement decided once per trial cannot produce an animal that acquires
    fixation, holds it, and then stops -- so `NO_RESPONSE` was unreachable on the
    first reference task, and every task's no-response path would have gone untested
    by simulation while the report claimed a clean run. A per-frame lapse gives up
    mid-trial, which is behaviour animals actually produce and is the only route to
    that outcome.
    """

    seed: int
    hazards: dict[type, float] = field(default_factory=dict)
    engagement: float = 0.9
    #: Per-frame probability of giving up part-way through a trial.
    lapse: float = 0.0
    #: Blinks and tracker stalls, as rates per second with a mean duration in
    #: seconds. **Zero by default and that is a real limitation**: a subject that
    #: never blinks makes `BLINK_BREAK` and `TRACKER_LOST` unreachable in every
    #: simulated session, so a task's handling of them would go untested while the
    #: report claimed a clean run -- the failure that produced traps 8 and 9. A
    #: session meant to exercise them sets these.
    blinks: float = 0.0
    blink_seconds: float = 0.25
    stalls: float = 0.0
    stall_seconds: float = 0.03
    _rng: random.Random = field(init=False, repr=False)
    _engaged: bool = field(init=False, default=True, repr=False)
    _inside: set = field(init=False, default_factory=set, repr=False)
    _windows: set = field(init=False, default_factory=set, repr=False)
    _frame: int = field(init=False, default=0, repr=False)
    #: What is on the display right now, and which stimulus each window scores.
    #: The second is set by `simulate` from the trial, so a subject need not be
    #: constructed knowing the task.
    _visible: set = field(init=False, default_factory=set, repr=False)
    _interrupted: str = field(init=False, default="ok", repr=False)
    _interrupted_until: int = field(init=False, default=0, repr=False)
    _scores: dict = field(init=False, default_factory=dict, repr=False)
    #: Set by `simulate`, so a subject need not be constructed knowing the rig.
    _frame_period: float = field(init=False, default=1 / 240, repr=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def new_trial(self) -> None:
        self._engaged = self._rng.random() < self.engagement
        self._inside = set()
        self._visible = set()
        self._interrupted = "ok"
        self._interrupted_until = 0
        self._frame = 0

    def signal(self, frame: int) -> str:
        """Whether the gaze signal is available this frame.

        Two independent interruptions, because they are two phenomena: the animal
        blinks, and the tracker stalls. Durations are geometric about their declared
        mean, which is the same rate-based reasoning `hazards` uses and for the same
        reason -- a per-frame number describes a different animal at every refresh
        rate.
        """
        self._tick(frame)
        if frame < self._interrupted_until:
            return self._interrupted
        for kind, rate, mean in (
            ("blink", self.blinks, self.blink_seconds),
            ("lost", self.stalls, self.stall_seconds),
        ):
            if rate > 0.0 and self._rng.random() < self._per_frame(rate):
                frames = max(1, int(self._rng.expovariate(1.0 / mean) / self._frame_period))
                self._interrupted = kind
                self._interrupted_until = frame + frames
                return kind
        self._interrupted = "ok"
        return "ok"

    def display(self, visible, frame: int) -> None:
        """See the screen.

        **An animal cannot look at something that is not there**, and until this
        existed the subject responded to the transition graph alone -- so every
        "correct graph, wrong experiment" defect simulated perfectly. A task that
        took its fixation point down at the moment it asked for fixation ran 2,000
        trials and reported clean.
        """
        self._visible = set(visible)

    def began(self, state: str, frame: int) -> None:
        """Nothing to forget (XC-410): the simulated animal makes a saccade when a state's guard
        asks for one (`happened`), so every saccade it makes is made in the state that asks."""
        return None

    def _lookable(self, window: str) -> bool:
        """Whether there is anything at `window` to look at.

        An uncoupled window is not gated: the coupling is what the checker exists
        to require, and a subject that silently treated "not declared" as "not
        there" would report an authoring omission as an animal who will not work.
        `REMEMBERED` is not gated either, by definition -- a memory-guided saccade
        is scored against a blank location on purpose.
        """
        on = self._scores.get(window)
        if on is None or isinstance(on, Remembered):
            return True
        return on in self._visible

    def _per_frame(self, rate: float) -> float:
        """A rate in events per second as a per-frame probability."""
        return 1.0 - math.exp(-rate * self._frame_period)

    def _tick(self, frame: int) -> None:
        """Advance membership once per frame, however many windows are asked about.

        Guards are evaluated several times per frame, so drawing on every question
        would make an animal's behaviour depend on how many transitions a state
        happens to declare -- which is a property of the task file, not of the animal.
        """
        if frame == self._frame:
            return
        self._frame = frame
        if not self._engaged:
            return
        if self.lapse > 0.0 and self._rng.random() < self._per_frame(self.lapse):
            self._engaged = False
            self._inside = set()
            return
        enter = self._per_frame(self.hazards.get(Entered, 0.0))
        leave = self._per_frame(self.hazards.get(Exited, 0.0))
        # Name order, not the set's: a string's hash follows the process's PYTHONHASHSEED, and
        # the draws below come from one seeded generator, so set order made one seed play a
        # different animal in every process (XC-409). Name order is the only one the windows carry.
        for window in sorted(self._windows):
            if window in self._inside:
                # A stimulus that disappears takes the animal's gaze with it.
                # Conservative on purpose: an animal *can* hold gaze on a blank
                # location, but no paradigm asks it to without saying so, and this
                # is the assumption that turns a vanished stimulus into a visible
                # break rather than a silently different experiment.
                if not self._lookable(window):
                    self._inside.discard(window)
                elif leave > 0.0 and self._rng.random() < leave:
                    self._inside.discard(window)
            elif (
                enter > 0.0
                and self._lookable(window)
                and self._rng.random() < enter
            ):
                self._inside.add(window)

    def in_window(self, window: str, frame: int, eye: str = "both") -> bool:
        """Per-window and independent, which is not how an animal looks.

        Adequate rather than faithful, and deliberately so (M0 §4): agents model
        outcome distributions and reaction times, not gaze traces. A task whose
        conclusions depend on an animal being unable to occupy two windows at once
        is a task that needs replayed recordings, not a better synthetic animal.
        """
        self._windows.add(window)
        self._tick(frame)
        return window in self._inside

    def happened(self, guard: Guard, state: str, frame: int) -> bool:
        self._tick(frame)
        if not self._engaged:
            return False
        hazard = self._per_frame(self.hazards.get(type(guard), 0.0))
        if hazard <= 0.0 or self._rng.random() >= hazard:
            return False
        # A saccade that lands in a window leaves the animal *in* it, so a hold
        # that follows can complete. Without this a task could detect a saccade to
        # a target and then never register the animal as looking at it.
        window = getattr(guard, "window", None)
        if window is not None:
            if not self._lookable(window):
                return False
            self._inside.add(window)
        return True


def _structure(of: "Trial | Task") -> Trial:
    """The trial structure a simulation plays: a task's default (engine spec §3.5: the simulator
    takes the task object), or a bare trial. A census per condition and block, a plan's structures
    among them, is build C8's (engine spec §18.1); a run plays each condition's own (`taskd`)."""
    return of.trial if isinstance(of, Task) else of


@dataclass(frozen=True, slots=True)
class Census:
    outcomes: Counter
    states_visited: set[str]
    hangs: int
    #: Scored responses by `(window, classification)`. A free-viewing task ends the
    #: same mundane way every trial, so an outcome-only census says nothing about
    #: it -- what varies, and what the experiment is about, happens inside.
    responses: Counter = field(default_factory=Counter)

    def uncovered(self, trial: "Trial | Task") -> set[Outcome]:
        """Outcomes the task declares that no simulated trial reached.

        Not a failure by itself -- a rare error condition may legitimately need
        more trials than were run, and a subject configured not to make a mistake
        will never produce one. It is a question the report asks out loud, which
        is the difference between an outcome nobody reached and an outcome nobody
        noticed was unreachable.
        """
        trial = _structure(trial)
        declared = {
            edge.to
            for state in trial.states
            for edge in state.go
            if isinstance(edge.to, Outcome)
        }
        return declared - set(self.outcomes)


@dataclass
class Tally:
    """A census being accumulated, trial by trial.

    Extracted so `simulate` and a real session count the same things the same way.
    They run different loops -- one walks a task exhaustively, the other walks a
    session's blocks under its ceilings -- and two hand-written accumulators would be
    two definitions of what a census *is*, drifting the first time one gains a field.
    """

    outcomes: Counter = field(default_factory=Counter)
    responses: Counter = field(default_factory=Counter)
    visited: set = field(default_factory=set)
    hangs: int = 0
    #: Of those, a drum's repeats -- presentations and no new trials (the PI, 2026-10-18) -- and
    #: the right ones among them, so a session's strip shows right first time beside right per
    #: presentation. A census drums nothing.
    drummed: int = 0
    right_drummed: int = 0

    def add(self, result: Result, drummed: bool = False) -> None:
        self.visited.update(result.visited)
        for scored in result.scored:
            self.responses[(scored.window, scored.scored_as)] += 1
        if result.outcome is None:
            self.hangs += 1
        else:
            self.outcomes[result.outcome] += 1
        if drummed:
            self.drummed += 1
            self.right_drummed += result.outcome in RIGHT

    def census(self) -> Census:
        return Census(
            outcomes=self.outcomes,
            states_visited=self.visited,
            hangs=self.hangs,
            responses=self.responses,
        )


def prepare(subject: Subject, trial: Trial, frame_period: float, values: dict) -> None:
    """Tell a subject the rig's frame period and which stimulus each window scores.

    Per trial rather than per session, because an array's per-object windows are not
    known until `n` is bound and `n` can be a condition's value: a session running
    set size 2 and set size 12 in one block has a different window set on alternate
    trials. Between-trial code, so the work is free (ADR-0006).
    """
    subject._frame_period = frame_period
    declared, _ = expand_windows(trial, values or {})
    subject._scores = {window.name: window.on for window in declared}
    # And every object window an `Update` of an array can draw (XC-402): it scores the array as
    # the rest do, so the animal cannot hold it while the array is gone.
    for options in placements(trial, values or {}).values():
        for placement in options:
            for name, window in placement.windows.items():
                if window is not None:
                    subject._scores.setdefault(name, window.on)


#: **The guards a gaze world answers or the trial loop derives from its windows** (`gaze.Tracked`,
#: `run.run_trial`): gaze entering, leaving and held in a window, and a saccade.
_GAZE = (Entered, Exited, Hold, SaccadeTo, SaccadeOnset)


def gazes(trial: Trial) -> bool:
    """**Whether a simulated session plays `trial` with the simulated eye** (`agent`; XC-456): it
    asks about gaze, an edge's guard or a timer's `since` one of `_GAZE`, and asks nothing a gaze
    world never answers -- a lever, a touch, the photodiode -- which the hazard `Subject` answers by
    its rates. A timer from a window's edge
    (`After(t, since=Exited(...))`) is a gaze guard here: the rig's gaze world never starts it
    (XC-454), and the eye's world, being that world, does not either."""
    asked = False
    for state in trial.states:
        for edge in state.go:
            for guard in (edge.guard, getattr(edge.guard, "since", None)):
                # The calibration key (`task.ByHand`) is a person's, read by the loop before any
                # world is asked (`run_trial`'s `by_hand`), so a gaze world plays a trial with it.
                if guard is None or isinstance(guard, (After, ByHand)):
                    continue
                if not isinstance(guard, _GAZE):
                    return False
                asked = True
    return asked


#: **What a simulated eye with optics says of itself** (`eye.SourceFacts`), saved with every map
#: made on it: its speed is the rig's frame rate, since it gives one sample a frame.
SIMULATED_EYE = "simulated eye"


def agent(subject: Subject, eye: Eye, frame_period: float, *,
          facts: "SourceFacts | None" = None):
    """**A simulated session's worlds**, one a trial, as `taskd.Session.world` takes them,
    `(trial, values, index) -> World`: a trial with gaze guards (`gazes`) through the simulated eye
    and `gaze.Tracked` (`simeye.Eye.world`), any other through the hazard `Subject`, told the
    trial's windows (`prepare`). One of each for the session, since each generator carries the
    session's randomness and the eye looks next trial from where it looked last.

    **An eye with optics (`simeye.Realism`) is a gaze source a session maps** (the eye-calibration
    block's Task 8): its worlds carry `facts`, what it says of itself, by default `SIMULATED_EYE`
    at the frame rate, and take the session's map in force and its eyes (`mapping`, `eyes`), which
    the session passes to every gaze trial's world. An eye without optics reads in degrees through
    the identity, so its session has no gaze to map, and its worlds no `facts`."""

    def make(trial: Trial, values: dict, index: int, *, mapping=None, eyes=None):
        if gazes(trial):
            if mapping is None and eyes is None:
                return eye.world(trial, values, frame_period)
            return eye.world(trial, values, frame_period, mapping=mapping, eyes=eyes)
        subject.new_trial()
        prepare(subject, trial, frame_period, values)
        return subject

    if eye.realism is not None:
        make.facts = facts if facts is not None else SourceFacts(
            SIMULATED_EYE, speed_hz=round(1.0 / frame_period, 6))
    return make


def run_session(
    trial: "Trial | Task",
    subject: Subject,
    trials: int,
    frame_period: float,
    values: dict[str, float] | None = None,
    record: "SessionRecord | None" = None,
    effects=None,
) -> Census:
    """Run a session, optionally writing the record a rig would write.

    **The simulator and the rig write through the same code.** That is what makes a
    simulated session evidence about a real one rather than a rehearsal of it -- a
    separate "simulation output" path would be free to differ from the real one in
    exactly the ways that matter, and nobody would find out until January.
    """
    census = simulate(trial, subject, trials, frame_period, values, record, effects)
    return census


def _placed(trial: Trial, values: dict, index: int) -> tuple[dict, dict]:
    """**A census trial's target places** (`task.Array.place`; the drawings' try-out revision), as
    a run resolves them (`taskd.Session._place`) with the seed 0 and the trial's index:
    `variation.unit(0, index, name, 0)`, an index among the trial's own objects. Returns `values`
    with each place at "any" written into its setting, and each chosen position past the ring's
    fallen-back index apart, for what the trial shows and records of where its target was, its
    line keeping the position chosen. Between trials, never in a frame."""
    from wl_xcon import variation

    def drawn(name: str, n: int) -> int:
        return min(int(variation.unit(0, index, name, 0) * n), n - 1)

    found = place_targets(trial, values, drawn)
    return ({**values, **{name: at for name, (at, fell) in found.items() if not fell}},
            {name: at for name, (at, fell) in found.items() if fell})


def simulate(
    trial: "Trial | Task",
    subject: Subject,
    trials: int,
    frame_period: float,
    values: dict[str, float] | None = None,
    record: "SessionRecord | None" = None,
    effects=None,
) -> Census:
    """Run `trials` trials and report what happened.

    A trial that reaches `max_frames` without an outcome counts as a **hang**
    rather than raising: one pathological path should not stop a run that exists
    to find pathological paths.

    `effects` is the port a task's marks and rewards leave through, and a census of a
    rewarding task needs one -- `run.Unwired` refuses rather than dropping them. A
    census wants `run.Recorded`, not a rig: it is an exhaustive walk of a task's
    outcomes, so it runs far past any daily ceiling on purpose, and enforcing one
    would turn an exploration into a session that stopped early.
    """
    # `levels` imports this module for `Tally`, so a module-level import would cycle.
    from wl_xcon.levels import Position

    timed = trial.reaction_time if isinstance(trial, Task) else None
    trial = _structure(trial)
    tally = Tally()
    prepare(subject, trial, frame_period, values or {})
    placing = any(array.place is not None for *_, array in array_actions(trial))
    for index in range(trials):
        subject.new_trial()
        these, fell = (_placed(trial, values or {}, index) if placing
                       else (values or {}, {}))
        if placing:
            # Its windows follow the target's place (`task.Array.place`), drawn each trial.
            prepare(subject, trial, frame_period, {**these, **fell})
        result: Result = run_trial(
            trial, subject, frame_period, values={**these, **fell}, effects=effects,
            timed=timed,
        )
        tally.add(result)
        if record is not None:
            record.trial(
                index=index,
                outcome=result.outcome.value if result.outcome else "hang",
                params=dict(these),
                places=fell,
                run=0,  # one simulated run; a session of several is `taskd`'s
                # One run of one block (`levels.Position.lone`): the numbers a rig's
                # session of this one run would strobe and write; a census strobes none.
                position=Position.lone(index),
                # A census commands nothing through `welfare`: no fluid, no reward.
                fluid_ml=0.0,
                last_reward_at=None,
                placed=result.placed,
                object_windows=tuple(w for w in trial.windows if isinstance(w, ObjectWindows)),
                rig_rt_s=rig_rt_s(result, frame_period),
            )
    return tally.census()
