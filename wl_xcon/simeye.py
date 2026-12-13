"""The simulated eye: a gaze source `gaze.Tracked` reads, looking at what the display draws (XC-456).

**Why it exists.** A simulated session's animal was `simulate.Subject`, which fires a guard by a
hazard rate per guard type and has no gaze: its saccade "to the target" was a weighted coin,
wherever the task drew the target, so the saccade rules the rig scores by (EYE-19) were never asked,
and a census could not show what they do to a task's outcomes. The XC-410 review's probe L: a state
entered as gaze leaves the fixation window, asking for a saccade to the target, scored where the eye
lands on the rig, 24 of 24, and 115 CORRECT / 85 WRONG_TARGET by the simulator's rates. This eye
makes samples, and `gaze.Tracked` -- the rig's gaze world, its map, its tracker's staleness, its
saccade detector and its rules for which saccade counts where -- scores them, every guard of it.

**It reacts to the display, never to a precomputed trace.** Each frame it is shown what the display
draws (`Seeing.display`, before the frame's sample is polled) and told each state's first frame
(`Seeing.began`), and decides from those as a trained animal would:

- **It fixates the fixation point when it is shown**: a state that asks for gaze in a window
  (`Entered`, `Hold`) whose stimulus is drawn, and the eye not in it, gets a saccade to it after a
  latency. An eye already in it makes none, and has entered it as the state begins (EYE-30; until
  2026-11-16 it waited there, as a slow eye left at the center by a no response then did for every
  trial after).
- **It answers at the go**: a state that asks for the answer -- a saccade to a target
  (`SaccadeTo` on a window whose edge does not end the trial wrong), any saccade
  (`SaccadeOnset`), or the eye leaving a window it is not asked to stay in (`Exited` to another
  state, the pop-out search's "next saccade from fixation", its design §3.1) -- gets one saccade,
  after a latency from the state's first frame or from when something to answer is first drawn.
  It lands on the target with probability `accuracy`; otherwise on a distractor if one is drawn,
  else on empty space. Where each is, is where the display draws it on the frame the saccade
  starts (an array's objects wherever its last `Show` or `Update` put them, `task.placements`).
- **It holds what only ends a trial wrong**: an `Exited` edge to a wrong outcome, or to a state
  from which no right outcome can be reached (`_lost`; the delayed pop-out's `delay`, whose
  `Exited("fix")` enters the timeout state `early`), asks the eye to stay, not to answer: it waits
  for the go (2026-11-19, the whole-build review's I2).
- **Early, before the go, at its early rate**: on a trial drawn early (`early_rate`), the eye
  holding a fixation window it is asked to stay in leaves it once, after a latency from when the
  hold began, as an answer would go; so a hold shorter than the latency answers the go instead.
- **A false alarm, at its false-alarm rate**: a state that is a catch's go (`_read`: a `Hold` on a
  window that is no target, ending the trial in a right outcome, `CORRECT_REJECT`) is answered, on
  a trial drawn to false-alarm (`false_alarm_rate`), by the eye leaving that window once, after a
  latency from the state's first frame, to a drawn object, else to empty space. At a rate of 0 it
  draws nothing for it, so every draw a trial made before is made in the same order.
- **Not at all, at `1 - engagement`**: a trial drawn disengaged looks at empty space and nothing
  else, staying there if it already does, so a task's no-fixation path is reachable, as the hazard
  animal's engagement made it.

It never corrects an answer, never leaves a target it landed on, and makes one answer a trial. It
begins a trial where the last one left it, and its first away from every window. **It
knows the task's rules, not its outcomes**: which state asks for what is read from the trial between
trials (`_read`), as an animal trained on the task knows them; whether a saccade counted, and where,
is `gaze.Tracked`'s alone. **It cannot look at what is not drawn**: a window whose stimulus is off
the display is not looked at, but for one declared `REMEMBERED`.

**Its saccades are ones the rig's detector finds** (`saccade.Detector`, version 11): a
minimum-jerk position profile (a bell-shaped velocity), lasting `DURATION_S` plus
`DURATION_PER_DEG_S` a degree of its true-angle size, straight in per-axis degrees, every sample
carrying independent Gaussian noise of `NOISE_DEG` per axis, without which the detector's
threshold, estimated from the trace's own velocities, is zero and it reports nothing. One sample a
frame, as `gaze.Tracked` polls a tracker: at the 240 Hz a simulated session runs at, the detector
confirms its saccades of 1° to 12°, once each, from where it took off, once its warmup is past
(`tests/test_simeye.py`). At a slower frame rate the detector's minimum of six samples can outlast
a short saccade, as it would on a rig sampled that slowly. **These numbers are
engineering defaults, with no published source sought**: the noise is the repository's own test
traces' (`tests/test_gaze.py`), the profile its saccade-rules probes' (`docs/research/
2026-11-06-saccade-rules-probes/probe_common.py`), and the latency a log-normal of spread
`RT_SPREAD` about `rt_median_s`. It is a stand-in an engine is tested against, not a model of a
macaque, and no timing claim rests on it.

**Its map is the identity** (`MAPPING`): its Purkinje vector, P1 less a P4 at the origin, is its
gaze in degrees, so its samples pass through `gaze.Tracked`'s map, staleness and usability tests as
a tracker's do, without a calibration to invert.

**Given a `Realism`, it is an eye a calibration has work to do on** (the eye-calibration block's
design, §16): each eye's raw vector comes from its own curved optics (`Optics`), what that vector
means drifts and jumps, P4 is lost past an eccentricity, an eye is lost for a stretch, flickering or
for good (`EyeLoss`), and where it looks scatters about the dot, by habit to one side, and never at
a dot it refuses. `Eye.truth` keeps which eyes were truly seen and where it truly looked. It looks
**at** the dot then, not merely into its window: a calibration's window holds the next dot too, and
an eye left on one would be read as held on the other. Each trial begins with a fixation of its own,
on what the last one left it looking at, so two holds of one dot are two landings. The noise stays
in degrees of gaze, the same in both eyes. **`MAPPING` is not its map**: until a world is given one
fitted to its optics, its readings mean nothing in degrees. Its optics are the design tool's
(`tools/calibration_design.py`), an assumption and not a measurement of the rig, and its faults are
settings, not findings. With `realism=None` every draw and sample is as it was.

**Hot path.** `Seeing.display` and `Seeing.began` run on the trial loop's path, and so do the eye's
`see`, `began` and `poll`: everything they read was built between trials (`new_trial`), a decision
or a saccade's launch builds nothing, and a frame builds only the eye's sample (its reading's image
position, the pair `(x, y)`; `tests/test_simeye.py` measures the whole frame). With realism the
decisions still build nothing, but the sample builds more (`_observed`): two readings, the truth's
row and, for OpenIris's form, a datagram. It is a simulator's cost, on no rig's path.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass

from wl_xcon.calibration import EyeMap, Mapping, Model
from wl_xcon.eye import WHY, EyeReading, Sample, Tracker, lost, parse
from wl_xcon.geometry import separation_deg
from wl_xcon.eyes import Eyes
from wl_xcon.gaze import Tracked
from wl_xcon.task import (
    RIGHT,
    Entered,
    Exited,
    Hold,
    Outcome,
    P,
    Remembered,
    SaccadeOnset,
    SaccadeTo,
    Trial,
    Window,
    expand_windows,
    placements,
    position_of,
)

#: One eye's map, the identity: degrees are the raw vector, `[1, dx, dy]` with coefficients
#: `(0, 1, 0)` across and `(0, 0, 1)` up.
_IDENTITY = EyeMap(model=Model.AFFINE, x=(0.0, 1.0, 0.0), y=(0.0, 0.0, 1.0), conditioning=1.0,
                   rms_residual_deg=0.0, n_points=0)
#: **The map a simulated eye's samples are read through** (the module docstring): its version is
#: the one every trial it scores cites.
MAPPING = Mapping(version=1, targets=(), left=_IDENTITY, right=_IDENTITY,
                  why="the simulated eye's: its raw vector is its gaze in degrees")

#: Each sample's Gaussian noise, in degrees, per axis: the repository's test traces' (engineering
#: default, the module docstring).
NOISE_DEG = 0.02
#: A saccade's duration, `DURATION_S + DURATION_PER_DEG_S * size`, in seconds: 8° in 40 ms, 1° in
#: 22.5 ms (engineering default).
DURATION_S = 0.020
DURATION_PER_DEG_S = 0.0025
#: The spread of the log-normal latency about its median: the standard deviation of its logarithm
#: (engineering default; 90% of latencies within 0.66 and 1.51 times the median).
RT_SPREAD = 0.25
#: How far past a window's edge empty space must lie, in degrees, and how many directions are drawn
#: before it goes beyond every window instead (`Eye._empty`).
MARGIN_DEG = 0.5
TRIES = 32

#: What the eye's reading carries that no gaze reads: its pupil, and P4 at the origin.
_PUPIL = (0.0, 0.0)
_PUPIL_AREA = 1.0
_P4 = (0.0, 0.0)
#: Where P4 lies in an OpenIris datagram, on both axes, its P1 the raw vector from there, and the
#: pupil's width and height: `eye.parse` reads an exact zero in any of them as a lost eye, and the
#: optics' raw vector is well under 1.
_P4_AT = 64.0
_PUPIL_SIZE = 30.0
#: What a moment is given to fall on the near side of a time, in seconds, samples being counted and
#: times written in decimals; and how near a dot is the same dot, in degrees.
_TICK_S = 1e-9
_SAME_DEG = 1e-6
#: The display before a trial's first frame shows it.
_NOTHING: dict = {}

#: What a planned saccade is for.
_NONE = 0
_FIXATE = 1
_ANSWER = 2
_EARLY = 3
_AWAY = 4
_ALARM = 5


@dataclass(frozen=True, slots=True)
class Optics:
    """**One eye's optics: gaze to the raw Purkinje vector**, the forward model of
    `tools/calibration_design.py` (`forward`, which says what each term stands for), on plain
    floats. An assumption that gives a fit something curved to find, not our rig's."""

    #: How far off the eye's axis the camera stands, across and up.
    yaw_deg: float
    pitch_deg: float
    #: The radial distortion a cornea that is no sphere adds.
    kappa: float

    def raw(self, x: float, y: float) -> tuple[float, float]:
        """The raw vector, P1 less P4, in arbitrary sensor units, of gaze at `(x, y)` degrees."""
        tx, ty = math.radians(x), math.radians(y)
        gx, gy, gz = math.sin(tx) * math.cos(ty), math.sin(ty), math.cos(tx) * math.cos(ty)
        a, b = math.radians(self.yaw_deg), math.radians(self.pitch_deg)
        sin_a, cos_a, sin_b, cos_b = math.sin(a), math.cos(a), math.sin(b), math.cos(b)
        # Gaze along the camera's three axes: right, up, and right x up, away from it.
        across = gx * cos_a - gz * sin_a
        up = gx * (sin_a * sin_b) + gy * cos_b + gz * (cos_a * sin_b)
        ahead = gx * (sin_a * cos_b) - gy * sin_b + gz * (cos_a * cos_b)
        depth = 6.0 + ahead
        across /= depth
        up /= depth
        bent = 1.0 + self.kappa * (across * across + up * up) * 100.0
        return (across * bent, up * bent)


@dataclass(frozen=True, slots=True)
class EyeLoss:
    """**A stretch of time one eye, or both, is lost**, in the eye's own seconds (`Realism`)."""

    #: `"left"`, `"right"` or `"both"`.
    which: str
    from_s: float
    #: When it is seen again; `None` is never.
    to_s: float | None = None
    #: Lost for this long, seen for as long, and so on through the stretch; `None` is lost
    #: throughout.
    flicker_s: float | None = None
    #: What our own tracker's mark says of it, one of `eye.WHY`. OpenIris's zeros say only which
    #: reflection is missing: P4 for `"P4 lost"` and `"no P4"`, P1 for `"no P1"`, else the whole
    #: eye.
    why: str = "other loss"

    def __post_init__(self) -> None:
        if self.which not in ("left", "right", "both"):
            raise ValueError(f"an eye loss's which is 'left', 'right' or 'both', "
                             f"not {self.which!r}")
        if not math.isfinite(self.from_s):
            raise ValueError(f"an eye loss's from_s is a number of seconds, not {self.from_s!r}")
        if self.to_s is not None and not self.to_s > self.from_s:
            raise ValueError(f"an eye loss's to_s is after its from_s, {self.from_s!r}, or None, "
                             f"not {self.to_s!r}")
        if self.flicker_s is not None and not self.flicker_s > 0.0:
            raise ValueError(f"an eye loss's flicker_s is a number of seconds above 0, or None, "
                             f"not {self.flicker_s!r}")
        if not self.why or self.why == "map" or self.why not in WHY:
            raise ValueError(f"an eye loss's why is a tracker's reason, one of eye.WHY, "
                             f"not {self.why!r}")

    def covers(self, which: str, at_s: float) -> bool:
        """Whether eye `which` is lost by it at `at_s`."""
        if self.which != which and self.which != "both":
            return False
        if at_s < self.from_s or (self.to_s is not None and at_s >= self.to_s):
            return False
        return self.flicker_s is None or int((at_s - self.from_s) / self.flicker_s) % 2 == 0


@dataclass(frozen=True, slots=True)
class Realism:
    """**What a simulated eye does that a perfect one does not** (the module docstring). **Times
    are the eye's own seconds**: the samples it has given before this one, by the frame period, so
    its first is at 0 and time stands still between trials."""

    left: Optics
    right: Optics
    #: How fast what the raw signal means moves, across and up, in both eyes: the dot seems to
    #: move, and where the eye looks does not.
    drift_deg_per_hour: tuple[float, float] = (0.0, 0.0)
    #: Sudden moves of the same kind, `(at_s, dx, dy)`, each kept from its instant on.
    jumps: tuple[tuple[float, float, float], ...] = ()
    #: The eccentricity past which P4 is lost, in both eyes, in true degrees from straight ahead,
    #: and the spread of the limit drawn about it for each fixation; `None` is never lost.
    p4_limit_deg: float | None = None
    p4_scatter_deg: float = 1.0
    losses: tuple[EyeLoss, ...] = ()
    #: How far each fixation lands from what it aims at: a Gaussian on each axis, about a habit of
    #: its own.
    scatter_deg: float = 0.0
    habit_deg: tuple[float, float] = (0.0, 0.0)
    #: The dots it never looks at, in degrees.
    refuses: tuple[tuple[float, float], ...] = ()
    #: How validity is sent: `"marks"`, as our own tracker's word, or `"openiris"`, a datagram
    #: whose lost part is exact zeros, read by `eye.parse`.
    message: str = "marks"

    def __post_init__(self) -> None:
        if self.message not in ("marks", "openiris"):
            raise ValueError(f"a simulated eye's message is 'marks' or 'openiris', "
                             f"not {self.message!r}")
        for name in ("scatter_deg", "p4_scatter_deg"):
            value = getattr(self, name)
            if not (value >= 0.0 and math.isfinite(value)):
                raise ValueError(f"a simulated eye's {name} is a number of degrees from 0, "
                                 f"not {value!r}")
        if self.p4_limit_deg is not None and not math.isfinite(self.p4_limit_deg):
            raise ValueError(f"a simulated eye's p4_limit_deg is a number of degrees, or None, "
                             f"not {self.p4_limit_deg!r}")


def _marked(frame: int, raw: tuple[float, float], why: str) -> EyeReading:
    """One eye as our own tracker would mark it: lost for `why`, or, for `""`, valid."""
    if why:
        return lost(why, "tracker", frame)
    return EyeReading(frame, _PUPIL, _PUPIL_AREA, raw, _P4, said_by="tracker")


def _struct(frame: int, raw: tuple[float, float], why: str) -> dict:
    """One eye's part of an OpenIris datagram, what `why` loses at exact zeros (`EyeLoss.why`)."""
    size, p1, p4 = _PUPIL_SIZE, (_P4_AT + raw[0], _P4_AT + raw[1]), (_P4_AT, _P4_AT)
    if why in ("P4 lost", "no P4"):
        p4 = (0.0, 0.0)
    elif why == "no P1":
        p1 = (0.0, 0.0)
    elif why:
        size, p1, p4 = 0.0, (0.0, 0.0), (0.0, 0.0)
    return {"FrameNumber": frame,
            "Pupil": {"Center": {"X": p4[0], "Y": p4[1]}, "Size": {"Width": size, "Height": size}},
            "CRs": [{"X": p1[0], "Y": p1[1]}, {"X": 0.0, "Y": 0.0}, {"X": 0.0, "Y": 0.0},
                    {"X": p4[0], "Y": p4[1]}]}


def _lost(trial: Trial) -> frozenset:
    """**The names of `trial`'s states from which no right outcome (`RIGHT`) can be reached**, by
    any path of their edges: between trials (`Eye._read`)."""
    edges = {state.name: [edge.to for edge in state.go] for state in trial.states}
    right: set = set()
    changed = True
    while changed:
        changed = False
        for name, ends in edges.items():
            if name in right:
                continue
            if any((isinstance(to, Outcome) and to in RIGHT)
                   or (isinstance(to, str) and to in right) for to in ends):
                right.add(name)
                changed = True
    return frozenset(name for name in edges if name not in right)


class Eye:
    """**A simulated eye, the sample source `gaze.Tracked` reads** (the module docstring): its
    behavior in an animal's terms -- how often it answers right, its median latency, how often it
    goes early, how often it engages -- and a seed, as one session's eye. One for a session, not a
    trial: its generator carries the session's randomness, and it looks next trial from where it
    looked last."""

    def __init__(self, accuracy: float, rt_median_s: float, early_rate: float, seed: int,
                 engagement: float = 1.0, false_alarm_rate: float = 0.0,
                 realism: "Realism | None" = None) -> None:
        for name, value in (("accuracy", accuracy), ("early_rate", early_rate),
                            ("engagement", engagement), ("false_alarm_rate", false_alarm_rate)):
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"a simulated eye's {name} is a probability, from 0 to 1, "
                                 f"not {value!r}")
        if not (rt_median_s > 0.0 and math.isfinite(rt_median_s)):
            raise ValueError(f"a simulated eye's median latency is a number of seconds above 0, "
                             f"not {rt_median_s!r}")
        self.accuracy = accuracy
        self.rt_median_s = rt_median_s
        self.early_rate = early_rate
        self.engagement = engagement
        self.false_alarm_rate = false_alarm_rate
        self.seed = seed
        #: **Two generators from the one seed**: what it decides (engaged, early, each latency,
        #: where an answer goes) and its samples' noise, so how many frames a trial ran never moves
        #: what it decides next. A string seeds `random` the same way in every process.
        self._rng = random.Random(seed)
        self._noise = random.Random(f"{seed}: the simulated eye's noise")
        #: **Its optics and faults, `None` for the eye without them**, and a third generator, all
        #: they draw from, so the two above draw what they would have.
        self.realism = realism
        self._faults = random.Random(f"{seed}: the simulated eye's faults")
        #: **With realism, the truth of each sample given**: the eyes truly valid (`"both"`,
        #: `"left"`, `"right"` or `"none"`), and where it truly looked, in degrees, without its
        #: noise.
        self.truth: list[tuple[str, float, float]] = []
        #: The object it looks at, if it looks at one, and what this fixation drew: how far from it
        #: the eye lands, and the P4 limit (`_fixation`).
        self._at_object = False
        self._aim_x = self._aim_y = 0.0
        self._off_x = self._off_y = 0.0
        self._p4_limit = math.inf
        self._log_rt = math.log(rt_median_s)
        #: Where it looks, in degrees, kept across trials: a trial begins where the last left it.
        self._x = 0.0
        self._y = 0.0
        #: Samples given, numbering its readings as a tracker's frames are numbered.
        self._samples = 0
        self._frame_period = 1.0 / 240.0
        self._flying = False
        self.new_trial(None, {}, self._frame_period)

    # --- Between trials ---------------------------------------------------------------------

    def world(self, trial: Trial, values: "dict | None", frame_period: float, *,
              mapping: "Mapping | None" = None, eyes: "Eyes | None" = None) -> "Seeing":
        """**A trial's world**: `gaze.Tracked`, its gaze this eye's (`Seeing`), the eye readied for
        the trial first (`new_trial`). The shape `taskd.Session.world` takes, given the frame
        period (`simulate.agent`).

        **`mapping` is the session's map in force** (the eye-calibration block's Task 8), and
        `eyes` the session's choice of eyes (`eyes.Eyes`), each handed to `gaze.Tracked`. Without a
        map the world reads through `MAPPING`, the identity, which is this eye's map only without
        `realism`: with its optics on, the readings mean nothing in degrees until a map fitted to
        them is given, which a session does (`simulate.agent`)."""
        values = values or {}
        self.new_trial(trial, values, frame_period)
        return Seeing(self, trial, frame_period, values, mapping=mapping, eyes=eyes)

    def new_trial(self, trial: "Trial | None", values: dict, frame_period: float) -> None:
        """Ready for a trial: what each state asks (`_read`), where each window is in every way
        the trial can draw it, and the trial's two draws, engaged and early. Between trials, so
        what it builds is free (ADR-0006). A saccade the last trial's end cut off has landed by
        now, the trials a gap apart."""
        if self._flying:
            self._x = self._to_x
            self._y = self._to_y
        if self.realism is not None:
            # The trials a gap apart, each begins with a fixation of its own, on what it looked at.
            self._fixation()
            if self._at_object:
                self._x = self._aim_x + self._off_x
                self._y = self._aim_y + self._off_y
        self._frame_period = frame_period
        self._visible = _NOTHING
        self._flying = False
        self._plan_kind = _NONE
        self._plan_at = 0
        self._plan_name = ""
        self._answered = False
        self._broke = False
        self._away = False
        self._seek: tuple = ()
        self._fixating = False
        self._answers = False
        self._aims: tuple = ()
        self._wx = self._wy = self._wr = 0.0
        self._from_x = self._from_y = self._to_x = self._to_y = 0.0
        self._launched = 0
        self._duration = DURATION_S
        self._engaged = True
        self._early = False
        self._alarm = False
        self._alarmed = False
        self._catch = ""
        if trial is None:
            self._asks: dict = {}
            self._targets: tuple = ()
            self._distractors: tuple = ()
            self._lures: tuple = ()
            self._plain: dict = {}
            self._family: dict = {}
            self._arrays: dict = {}
            self._all: tuple = ()
            self._reach = self._beyond = 0.0
            return
        self._read(trial, values)
        self._engaged = self._rng.random() < self.engagement
        self._early = self._rng.random() < self.early_rate
        if self.false_alarm_rate > 0.0:
            # Drawn only above 0, and after the two draws above: at 0 no draw is added or moved.
            self._alarm = self._rng.random() < self.false_alarm_rate
        if self._samples == 0:
            # Its first trial: the animal has not yet found the fixation point.
            self._empty()
            self._x = self._wx
            self._y = self._wy

    def _read(self, trial: Trial, values: dict) -> None:
        """**The task's rules, as the eye plays them** (the module docstring), and its windows."""
        targets: list = []
        wrong: list = []
        for state in trial.states:
            for edge in state.go:
                guard = edge.guard
                if isinstance(guard, SaccadeTo):
                    if isinstance(edge.to, Outcome) and edge.to not in RIGHT:
                        if guard.window not in wrong:
                            wrong.append(guard.window)
                    elif guard.window not in targets:
                        targets.append(guard.window)
        self._targets = tuple(targets)
        # An answer that is not the target lands on what an error saccade is scored on, and on
        # an array's other objects when it aims at the array's target.
        distractors = [name for name in wrong if name not in targets]
        for name in targets:
            if name.endswith(".target"):
                other = name[: -len(".target")] + ".distractor"
                if other not in distractors:
                    distractors.append(other)
        self._distractors = tuple(distractors)
        # What a false alarm can land on: the error windows, and every array's distractors.
        lures = list(distractors)
        # **The states from which no right outcome can be reached** (follow their edges): leaving
        # a window into one ends the trial wrong as surely as an edge to a wrong outcome does,
        # however many states it passes through -- the delayed pop-out's `Exited("fix") ->
        # "early"`, a timeout state before its fixation break -- so the eye holds it.
        lost = _lost(trial)
        asks: dict = {}
        for state in trial.states:
            seek: list = []
            held: list = []
            left: list = []
            aims: list = []
            answers = False
            catch = ""
            for edge in state.go:
                guard = edge.guard
                if (isinstance(guard, Hold) and isinstance(edge.to, Outcome)
                        and edge.to in RIGHT and guard.window not in targets and not catch):
                    catch = guard.window
                if isinstance(guard, (Entered, Hold)) and guard.window not in seek:
                    seek.append(guard.window)
                if isinstance(guard, Hold):
                    held.append(guard.window)
                elif isinstance(guard, Exited):
                    if ((isinstance(edge.to, Outcome) and edge.to not in RIGHT)
                            or (isinstance(edge.to, str) and edge.to in lost)):
                        held.append(guard.window)
                    else:
                        left.append(guard.window)
                elif isinstance(guard, SaccadeTo):
                    answers = True
                    if guard.window in targets and guard.window not in aims:
                        aims.append(guard.window)
                elif isinstance(guard, SaccadeOnset):
                    answers = True
            # Leaving a window moves the trial on, and the state does not also ask for gaze there:
            # the eye leaving it is the answer (a relay; a hold that restarts asks for it).
            if any(name not in seek for name in left):
                answers = True
            if answers and not aims:
                aims = list(targets)
            asks[state.name] = (tuple(seek), any(name not in targets for name in held), answers,
                                tuple(aims), catch)
        self._asks = asks
        # Where each window is: a plain one once; an array's objects in every placement the trial
        # can draw it in, each placement's centers built now (as `gaze.Tracked` builds its own).
        self._family = {}
        self._arrays = {}
        every: list = []
        self._lures = ()
        for of, options in placements(trial, values).items():
            built = []
            for placement in options:
                centers = {name: _center(window, values)
                           for name, window in placement.windows.items()}
                built.append((placement, centers))
                every.extend(center for center in centers.values() if center is not None)
                for name in placement.windows:
                    self._family[name] = of
                for alias in placement.members:
                    self._family[alias] = of
            self._arrays[of] = tuple(built)
            if f"{of}.distractor" not in lures:
                lures.append(f"{of}.distractor")
        self._lures = tuple(lures)
        declared, _ = expand_windows(trial, values)
        self._plain = {}
        for window in declared:
            if window.name in self._family:
                continue
            center = _center(window, values)
            if center is not None:
                self._plain[window.name] = (center[0], center[1], center[2], window.on)
                every.append(center)
        self._all = tuple(every)
        # Empty space is drawn at the targets' eccentricity, away from every window by the margin,
        # and failing that, beyond every window (`_empty`).
        reach = [separation_deg(0.0, 0.0, x, y) for x, y, _ in self._centers_of(self._targets)]
        self._beyond = max((separation_deg(0.0, 0.0, x, y) + r for x, y, r in every),
                           default=0.0) + 2.0 * MARGIN_DEG
        self._reach = max(reach) if reach else self._beyond

    def _centers_of(self, names: tuple) -> list:
        """Every center a window of `names` has in any placement, between trials."""
        found = []
        for name in names:
            plain = self._plain.get(name)
            if plain is not None:
                found.append(plain[:3])
                continue
            for placement, centers in self._arrays.get(self._family.get(name), ()):
                for concrete in placement.members.get(name, (name,)):
                    if centers.get(concrete) is not None:
                        found.append(centers[concrete])
        return found

    # --- Each frame ---------------------------------------------------------------------------

    def began(self, state: str, frame: int) -> None:
        """State `state` began on `frame` (`run.World.began`): what it asks, read between trials.
        A saccade not yet launched is dropped and decided again in this state; one in flight goes
        on."""
        asks = self._asks[state]
        self._seek = asks[0]
        self._fixating = asks[1]
        self._answers = asks[2]
        self._aims = asks[3]
        self._catch = asks[4]
        self._plan_kind = _NONE

    def see(self, visible, frame: int) -> None:
        """What the display draws on `frame`, before its sample is polled (`Seeing.display`): a
        saccade in flight moves on or lands, one planned starts when its latency is up, and the
        eye otherwise decides what to do next (`_decide`)."""
        self._visible = visible
        if self._flying:
            self._fly(frame)
            if self._flying:
                return
        if self._plan_kind != _NONE:
            if frame >= self._plan_at:
                self._launch(frame)
            return
        self._decide(frame)

    def poll(self, at: float) -> Sample:
        """**The sample** `gaze.Tracked` reads: where the eye is, with its noise, in both eyes (one
        reading, the two eyes conjugate). Its image position is the one thing a frame builds. With
        realism, each eye has a reading of its own (`_observed`)."""
        if self.realism is not None:
            return self._observed(at)
        noise = self._noise
        self._samples += 1
        reading = EyeReading(self._samples, _PUPIL, _PUPIL_AREA,
                             (self._x + noise.gauss(0.0, NOISE_DEG),
                              self._y + noise.gauss(0.0, NOISE_DEG)), _P4)
        return Sample(at, reading, reading)

    def _observed(self, at: float) -> Sample:
        """**A sample with realism**: where the eye is, with its noise, moved by what drift and
        jumps have made the signal mean, through each eye's own optics; each eye lost or not, in
        the form `Realism.message` names; and the truth kept."""
        realism = self.realism
        noise = self._noise
        now = self._samples * self._frame_period
        self._samples += 1
        x = self._x + noise.gauss(0.0, NOISE_DEG) + realism.drift_deg_per_hour[0] * now / 3600.0
        y = self._y + noise.gauss(0.0, NOISE_DEG) + realism.drift_deg_per_hour[1] * now / 3600.0
        for since, dx, dy in realism.jumps:
            if now + _TICK_S >= since:
                x += dx
                y += dy
        left = self._why_lost("left", now + _TICK_S)
        right = self._why_lost("right", now + _TICK_S)
        seen = ("none" if right else "right") if left else ("left" if right else "both")
        self.truth.append((seen, self._x, self._y))
        raw_left = realism.left.raw(x, y)
        raw_right = realism.right.raw(x, y)
        if realism.message == "openiris":
            return parse(json.dumps({"Left": _struct(self._samples, raw_left, left),
                                     "Right": _struct(self._samples, raw_right, right)}), at)
        return Sample(at, _marked(self._samples, raw_left, left),
                      _marked(self._samples, raw_right, right))

    def _why_lost(self, which: str, now: float) -> str:
        """Why eye `which` is lost at `now`, or `""`: a stretch declared for it, or else P4 past
        this fixation's limit, judged on where the eye truly looks."""
        for loss in self.realism.losses:
            if loss.covers(which, now):
                return loss.why
        if separation_deg(0.0, 0.0, self._x, self._y) > self._p4_limit:
            return "P4 lost"
        return ""

    def _decide(self, frame: int) -> None:
        """What the eye does next, from what the state asks and the display draws (the module
        docstring): a saccade planned, or nothing."""
        if not self._engaged:
            if not self._away:
                # Looking at empty space already, it stays; else it looks there, once.
                self._wx = self._x
                self._wy = self._y
                if self._clear():
                    self._away = True
                else:
                    self._plan(_AWAY, frame)
            return
        if self._answers and not self._answered:
            if len(self._aims) == 0 or self._aimed(self._aims):
                self._plan(_ANSWER, frame)
            return
        if self._catch and self._alarm and not self._alarmed:
            window = self._plain.get(self._catch)
            if (window is not None
                    and separation_deg(self._x, self._y, window[0], window[1]) <= window[2]):
                self._plan(_ALARM, frame)
                return
        seek = self._seek
        index = 0
        while index < len(seek):
            name = seek[index]
            index += 1
            if not self._shown(name):
                continue
            outside = separation_deg(self._x, self._y, self._wx, self._wy) > self._wr
            if self._refused(self._wx, self._wy):
                if outside:
                    continue
                # Where it looks is inside the window of a dot it refuses: it looks away.
                self._plan(_AWAY, frame)
                return
            if outside or self._elsewhere():
                self._plan_name = name
                self._plan(_FIXATE, frame)
            elif self._early and not self._broke and self._fixating:
                self._plan(_EARLY, frame)
            return

    def _plan(self, kind: int, frame: int) -> None:
        """A saccade of `kind`, to start after a latency drawn now."""
        latency = self._rng.lognormvariate(self._log_rt, RT_SPREAD)
        self._plan_kind = kind
        self._plan_at = frame + int(latency / self._frame_period + 0.5)

    def _launch(self, frame: int) -> None:
        """The planned saccade starts, to where its kind sends it, judged on the display now."""
        kind = self._plan_kind
        self._plan_kind = _NONE
        if kind == _FIXATE:
            if self._where(self._plan_name):
                self._look(frame)
            return
        if kind == _AWAY:
            self._away = True
            self._look_away(frame)
            return
        if kind == _ALARM:
            # A catch's false alarm: off the window to an object drawn, else to empty space.
            self._alarmed = True
            count = self._distractor(-1, self._lures)
            if count > 0:
                pick = int(self._rng.random() * count)
                self._distractor(pick if pick < count else count - 1, self._lures)
                self._look(frame)
            else:
                self._look_away(frame)
            return
        if kind == _ANSWER:
            self._answered = True
            aims = self._aims
        else:
            self._broke = True
            aims = self._targets
        if self._rng.random() < self.accuracy and self._aimed(aims):
            self._look(frame)
            return
        count = self._distractor(-1)
        if count > 0:
            pick = int(self._rng.random() * count)
            self._distractor(pick if pick < count else count - 1)
            self._look(frame)
        else:
            self._look_away(frame)

    def _look(self, frame: int) -> None:
        """A saccade to the object whose center is in `_wx`, `_wy`, which with realism lands this
        fixation's scatter and the eye's habit from it."""
        if self.realism is None:
            self._go(frame, self._wx, self._wy)
            return
        self._at_object = True
        self._aim_x = self._wx
        self._aim_y = self._wy
        self._fixation()
        self._go(frame, self._aim_x + self._off_x, self._aim_y + self._off_y)

    def _look_away(self, frame: int) -> None:
        """A saccade to empty space (`_empty`), which has no center to scatter about: it lands where
        that is drawn, so outside every window."""
        self._empty()
        if self.realism is not None:
            self._at_object = False
            self._fixation()
        self._go(frame, self._wx, self._wy)

    def _fixation(self) -> None:
        """**What a fixation draws, once**, with realism: how far from its object it lands on each
        axis, and the P4 limit. Always all three, so no fault set or unset moves another's."""
        realism = self.realism
        faults = self._faults
        self._off_x = realism.habit_deg[0] + realism.scatter_deg * faults.gauss(0.0, 1.0)
        self._off_y = realism.habit_deg[1] + realism.scatter_deg * faults.gauss(0.0, 1.0)
        limit = realism.p4_scatter_deg * faults.gauss(0.0, 1.0)
        if realism.p4_limit_deg is not None:
            self._p4_limit = realism.p4_limit_deg + limit

    def _elsewhere(self) -> bool:
        """With realism, whether it looks at anything but the object in `_wx`, `_wy`: an eye inside
        a window is not looking at its dot for that (the module docstring). Without, never."""
        if self.realism is None:
            return False
        return not (self._at_object and self._aim_x == self._wx and self._aim_y == self._wy)

    def _refused(self, x: float, y: float) -> bool:
        """Whether `(x, y)` is a dot it never looks at (`Realism.refuses`)."""
        if self.realism is None:
            return False
        refuses = self.realism.refuses
        index = 0
        while index < len(refuses):
            dot = refuses[index]
            index += 1
            if abs(dot[0] - x) < _SAME_DEG and abs(dot[1] - y) < _SAME_DEG:
                return True
        return False

    def _go(self, frame: int, x: float, y: float) -> None:
        """A saccade from where the eye is to `(x, y)`, starting on `frame`."""
        self._from_x = self._x
        self._from_y = self._y
        self._to_x = x
        self._to_y = y
        self._duration = DURATION_S + DURATION_PER_DEG_S * separation_deg(self._x, self._y, x, y)
        self._launched = frame
        self._flying = True

    def _fly(self, frame: int) -> None:
        """Where the saccade has the eye on `frame`: a minimum-jerk profile, `10τ³ - 15τ⁴ + 6τ⁵` of
        the way, `τ` the share of its duration gone; landed at its end."""
        tau = (frame - self._launched) * self._frame_period / self._duration
        if tau >= 1.0:
            self._x = self._to_x
            self._y = self._to_y
            self._flying = False
            return
        share = tau * tau * tau * (10.0 - 15.0 * tau + 6.0 * tau * tau)
        self._x = self._from_x + (self._to_x - self._from_x) * share
        self._y = self._from_y + (self._to_y - self._from_y) * share

    # --- Where things are drawn, on the frame asked ---------------------------------------------

    def _aimed(self, aims: tuple) -> bool:
        """The first of `aims` drawn now, into `_wx`, `_wy`, `_wr`; whether there is one."""
        index = 0
        while index < len(aims):
            name = aims[index]
            index += 1
            if self._where(name):
                return True
        return False

    def _where(self, name: str) -> bool:
        """Whether window `name` has something drawn now that the eye will look at (`_shown`), one
        it does not refuse."""
        return self._shown(name) and not self._refused(self._wx, self._wy)

    def _shown(self, name: str) -> bool:
        """**Whether window `name` has something drawn to look at now**, its center and radius into
        `_wx`, `_wy` and `_wr` if so: a plain window's stimulus on the display (or the window
        `REMEMBERED`, or scoring none), an array's object where the array is drawn now. An alias,
        `<of>.target`, is its first object."""
        plain = self._plain.get(name)
        if plain is not None:
            on = plain[3]
            if on is not None and not isinstance(on, Remembered) and on not in self._visible:
                return False
            self._wx = plain[0]
            self._wy = plain[1]
            self._wr = plain[2]
            return True
        option = self._drawn(self._family.get(name))
        if option is None:
            return False
        members = option[0].members.get(name)
        if members is not None:
            if len(members) == 0:
                return False
            name = members[0]
        center = option[1].get(name)
        if center is None:
            return False
        self._wx = center[0]
        self._wy = center[1]
        self._wr = center[2]
        return True

    def _drawn(self, of: "str | None"):
        """The placement array `of` is drawn in now, with its centers, or `None` if it is not
        drawn (or `of` names no array)."""
        if of is None:
            return None
        stimulus = self._visible.get(of)
        if stimulus is None:
            return None
        options = self._arrays[of]
        index = 0
        while index < len(options):
            option = options[index]
            index += 1
            if option[0].draws(stimulus):
                return option
        return None

    def _distractor(self, pick: int, names: "tuple | None" = None) -> int:
        """How many distractors are drawn now, and the `pick`th of them into `_wx`, `_wy`, `_wr`
        (none for a `pick` of -1): each window an error saccade is scored on, an alias's objects
        each one."""
        if names is None:
            names = self._distractors
        count = 0
        index = 0
        while index < len(names):
            name = names[index]
            index += 1
            plain = self._plain.get(name)
            if plain is not None:
                if self._where(name):
                    if count == pick:
                        return count + 1
                    count += 1
                continue
            option = self._drawn(self._family.get(name))
            if option is None:
                continue
            members = option[0].members.get(name)
            if members is None:
                if self._where(name):
                    if count == pick:
                        return count + 1
                    count += 1
                continue
            member = 0
            while member < len(members):
                center = option[1].get(members[member])
                member += 1
                if center is None or self._refused(center[0], center[1]):
                    continue
                if count == pick:
                    self._wx = center[0]
                    self._wy = center[1]
                    self._wr = center[2]
                    return count + 1
                count += 1
        return count

    def _empty(self) -> None:
        """**Empty space**, into `_wx`, `_wy`: a direction drawn at random, at the targets'
        eccentricity from the screen's center, outside every window the trial can draw by
        `MARGIN_DEG`; after `TRIES` directions that are not, the last one beyond every window."""
        rng = self._rng
        reach = math.radians(self._reach)
        tries = 0
        while True:
            direction = rng.random() * (2.0 * math.pi)
            self._toward(reach, direction)
            if self._clear():
                return
            tries += 1
            if tries >= TRIES:
                self._toward(math.radians(self._beyond), direction)
                return

    def _toward(self, eccentricity: float, direction: float) -> None:
        """The position `eccentricity` radians of true angle from straight ahead, `direction`
        radians counter-clockwise from rightward, as per-axis degrees into `_wx`, `_wy`
        (`geometry.polar_deg`'s arithmetic, within 90°, built of floats alone)."""
        across = math.sin(eccentricity)
        ahead = math.cos(eccentricity)
        self._wx = math.degrees(math.atan2(across * math.cos(direction), ahead))
        self._wy = math.degrees(math.atan2(across * math.sin(direction), ahead))
        self._wr = 0.0

    def _clear(self) -> bool:
        """Whether `(_wx, _wy)` is outside every window the trial can draw by `MARGIN_DEG`."""
        every = self._all
        index = 0
        while index < len(every):
            center = every[index]
            index += 1
            if separation_deg(self._wx, self._wy, center[0], center[1]) <= center[2] + MARGIN_DEG:
                return False
        return True


def _center(window: Window, values: dict) -> "tuple[float, float, float] | None":
    """A window's center and radius as numbers, or `None` where these values cannot place it (the
    eye does not look at it; `gaze.Tracked` raises when asked about it, as it always has)."""
    if window is None:
        return None
    try:
        x, y = position_of(window.at, values)
        radius = values[window.radius.name] if isinstance(window.radius, P) else window.radius
        return (float(x), float(y), float(radius))
    except Exception:  # noqa: BLE001 -- an unplaceable window is one the eye does not look at
        return None


class Seeing(Tracked):
    """**`gaze.Tracked`, the rig's gaze world, whose tracker is a simulated eye** (`Eye`): every
    guard, map, staleness and saccade rule is `Tracked`'s, and the eye is shown the display and told
    each state's first frame before `Tracked` is, so its sample for a frame answers that frame."""

    def __init__(self, eye: Eye, trial: Trial, frame_period: float,
                 values: "dict | None" = None, *, mapping: "Mapping | None" = None,
                 eyes: "Eyes | None" = None) -> None:
        Tracked.__init__(self, Tracker(), MAPPING if mapping is None else mapping, trial,
                         frame_period, values, source=eye, eyes=eyes)
        self.eye = eye

    def began(self, state: str, frame: int) -> None:
        self.eye.began(state, frame)
        Tracked.began(self, state, frame)

    def display(self, visible, frame: int) -> None:
        self.eye.see(visible, frame)
        Tracked.display(self, visible, frame)
