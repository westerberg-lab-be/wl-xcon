"""Drift, measured on the tasks' own fixations, and the shift of the map that corrects it.

The eye-calibration block's design (`docs/superpowers/specs/2026-12-12-eye-calibration-block-design.md`),
section 8.

- **A central fixation**, in any task: the trial's first completed hold on its fixation point
  (`run.Result.fixation`, the frames `FIXATION_ACQUIRED` and `FIXATION_END` were strobed on;
  `eyecodes`), the point within `Settings.center_deg` of straight ahead and the hold at least
  `Settings.hold_s` long. **One a trial, whatever the trial's outcome**: a wrong answer after the
  hold counts, a hold that broke does not. Its reading is each eye's median gaze from the frame
  the hold was acquired, its settle run, to the frame it completed, through the map the trial was
  scored on (`reading`).
- **The measure** (`Drift.offset`): per eye, the median of (gaze - point) over the last
  `Settings.over` central fixations, x and y apart; and the same for the position in use.
- **The warning** (`Drift.warning`) at `Settings.warn_deg` on the position in use.
- **The shift** (`Drift.shift`): each eye moved by minus its own median, for the session to put in
  force as a new map version (`eyemaps.EyeMaps.shift`). The list starts over at each new version
  (`Drift.restart`), so nothing is corrected twice; fewer than `Settings.least` fixations is no
  shift, and says why.
- **Automatic correction** (`Drift.due`): off at the start; when on, the shift is due once all
  `Settings.over` fixations are in and the warning stands.

Pure logic between trials, but for `Frames`, which a trial's frames write one reference into each.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from wl_xcon.eyecodes import SETTLE_S, fixation
from wl_xcon.task import FIXATION_SETTLE, Show, Trial, position_of

#: The positions a fixation is read for: each eye, and the position the tasks use.
WHICH = ("left", "right", "used")

#: What the shift's button says with no fixation in the list (the plan's Review Focus 5).
NONE_SINCE = "no central fixations since the last change"


@dataclass(frozen=True, slots=True)
class Settings:
    """**Drift's numbers**, each a console setting with its start from the design's section 13
    (`link.EyeCommand`'s `set`), applied from the next trial. A value that cannot be is refused by
    name."""

    #: The warning, on the position in use, in degrees (the PI; drift was at most 0.3° an hour in
    #: [@kimmel2012tracking]).
    warn_deg: float = 0.3
    #: The central fixations the measure is taken over, the last of them (the PI).
    over: int = 10
    #: The fewest a shift is made from, and a warning given on (engineering).
    least: int = 3
    #: How near straight ahead a fixation point is to be central, in degrees (engineering).
    center_deg: float = 1.0
    #: The shortest hold that counts, in seconds (engineering).
    hold_s: float = 0.3
    #: The net shift of an eye past which a rerun of the dots is suggested, in degrees
    #: (engineering).
    suggest_rerun_deg: float = 1.0
    #: Whether the shift is made by itself once due (the PI: off at the start).
    automatic: bool = False

    def __post_init__(self) -> None:
        for name in ("over", "least"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} is a whole number from 1, not {value!r}")
        if self.least > self.over:
            raise ValueError(f"least is no more than over, {self.over!r}, not {self.least!r}")
        for name in ("warn_deg", "suggest_rerun_deg"):
            value = getattr(self, name)
            if not (_is_number(value) and value > 0.0):
                raise ValueError(f"{name} is a number above 0, not {value!r}")
        for name in ("center_deg", "hold_s"):
            value = getattr(self, name)
            if not (_is_number(value) and value >= 0.0):
                raise ValueError(f"{name} is a number from 0, not {value!r}")
        if not isinstance(self.automatic, bool):
            raise ValueError(f"automatic is true or false, not {self.automatic!r}")


def _is_number(value: object) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


@dataclass(frozen=True, slots=True)
class Fixation:
    """**One central fixation**: its trial, when it was seen, where the point was, how long the
    hold was, and each eye's and the position in use's median gaze, degrees, `None` for none."""

    trial_number: int
    at: float
    point: tuple[float, float]
    hold_s: float
    left: "tuple[float, float] | None"
    right: "tuple[float, float] | None"
    used: "tuple[float, float] | None"

    def offset(self, which: str) -> "tuple[float, float] | None":
        """Where `which` read gaze less where the point was, or `None` without a reading."""
        gaze = _of(self, which)
        if gaze is None:
            return None
        return (gaze[0] - self.point[0], gaze[1] - self.point[1])


def _of(fixed: Fixation, which: str) -> "tuple[float, float] | None":
    if which not in WHICH:
        raise ValueError(f"{which!r} is not one of {', '.join(WHICH)}")
    return getattr(fixed, which)


class Drift:
    """**The central fixations since the map last changed, and what they say** (the module
    docstring). `settings` may be replaced at any time, and hold from the next fixation."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = Settings() if settings is None else settings
        self._seen: list[Fixation] = []

    def seen(self, trial_number: int, at: float, point: tuple[float, float], hold_s: float,
             left: "tuple[float, float] | None", right: "tuple[float, float] | None",
             used: "tuple[float, float] | None") -> bool:
        """**A trial's completed fixation hold**, kept where it is central: its point within
        `center_deg` of straight ahead, the hold `hold_s` or longer, and gaze read for an eye or
        the position in use. Whether it was kept. The list holds the last `over`."""
        settings = self.settings
        if math.hypot(point[0], point[1]) > settings.center_deg or hold_s < settings.hold_s:
            return False
        if left is None and right is None and used is None:
            return False
        self._seen.append(Fixation(trial_number, at, (float(point[0]), float(point[1])),
                                   hold_s, left, right, used))
        del self._seen[:-settings.over]
        return True

    def _last(self) -> list[Fixation]:
        return self._seen[-self.settings.over:]

    @property
    def count(self) -> int:
        """The central fixations the measure is taken over: since the last change, `over` at
        most."""
        return len(self._last())

    def offset(self, which: str) -> "tuple[float, float] | None":
        """**The measure**: the median of `which`'s (gaze - point) over the last `over` central
        fixations that read it, x and y apart; `None` with none. `which` is `left`, `right` or
        `used`."""
        if which not in WHICH:
            raise ValueError(f"{which!r} is not one of {', '.join(WHICH)}")
        offsets = [one for fixed in self._last() if (one := fixed.offset(which)) is not None]
        if not offsets:
            return None
        return (float(statistics.median(one[0] for one in offsets)),
                float(statistics.median(one[1] for one in offsets)))

    @property
    def warning(self) -> bool:
        """**Whether the position in use is off by the warning's limit or more**, once at least
        `least` fixations are in."""
        if self.count < self.settings.least:
            return False
        used = self.offset("used")
        return used is not None and math.hypot(used[0], used[1]) >= self.settings.warn_deg

    @property
    def due(self) -> bool:
        """**Whether automatic correction shifts the map now**: switched on, all `over` fixations
        in, and the warning standing."""
        return self.settings.automatic and self.count >= self.settings.over and self.warning

    def why_not(self) -> str:
        """Why a shift cannot be made now, `""` where it can: too few fixations since the last
        change."""
        count, least = self.count, self.settings.least
        if count == 0:
            return NONE_SINCE
        if count < least:
            return (f"only {count} central fixation{'s' if count > 1 else ''} since the last "
                    f"change, and a shift needs {least}")
        return ""

    def shift(self) -> "tuple[tuple[float, float], tuple[float, float]]":
        """**What moves each eye's map to cancel its drift**: minus its median offset, `(0.0, 0.0)`
        for an eye with no reading. Raises `ValueError`, saying why, with fewer than `least`."""
        why = self.why_not()
        if why:
            raise ValueError(why)
        moved = []
        for which in ("left", "right"):
            offset = self.offset(which)
            moved.append((0.0, 0.0) if offset is None else (-offset[0], -offset[1]))
        return moved[0], moved[1]

    def fixations(self) -> "tuple[list[dict], list[dict]]":
        """**The fixations a shift comes from**, per eye, as its record keeps them: trial, when,
        the point, the hold, the eye's median gaze and its offset, each that read the eye."""
        kept: tuple[list[dict], list[dict]] = ([], [])
        for fixed in self._last():
            for eye, which in enumerate(("left", "right")):
                gaze = _of(fixed, which)
                if gaze is None:
                    continue
                kept[eye].append({"trial_number": fixed.trial_number, "at": fixed.at,
                                  "point": fixed.point, "hold_s": fixed.hold_s, "gaze": gaze,
                                  "offset": fixed.offset(which)})
        return kept

    def restart(self) -> None:
        """The list starts over: the map changed."""
        self._seen.clear()


# ---------------------------------------------------------------------------
# A trial's fixation, read
# ---------------------------------------------------------------------------


class Frames:
    """**The samples a trial's frames were given, one slot a frame**: a gaze source wrapped for
    one trial, as `gaze.Tracked.display` polls it once a frame, its first frame's sample in the
    first slot. The slots are made once, for the longest trial (`run.longest_trial_frames`), so a
    frame stores one reference and makes nothing; frames past them are not kept. `between` reads
    them once the trial is over."""

    def __init__(self, room: int) -> None:
        if room < 1:
            raise ValueError(f"a trial's frames keep at least one sample, not {room}")
        self._samples: list = [None] * room
        self._count = 0
        self.source = None

    def wrap(self, source) -> "Frames":
        """These slots, emptied of the last trial's, around `source` for a new trial. Between
        trials."""
        samples = self._samples
        for slot in range(min(self._count, len(samples))):
            samples[slot] = None
        self._count = 0
        self.source = source
        return self

    def poll(self, at: float):
        """The source's sample for `at`, kept in this frame's slot, `None` there for none."""
        sample = self.source.poll(at)
        count = self._count
        if count < len(self._samples):
            self._samples[count] = sample
        self._count = count + 1
        return sample

    def between(self, first: int, last: int) -> list:
        """The samples of frames `first` to `last`, both counted from 1 and both included, oldest
        first, a frame with none left out."""
        return [sample for sample in self._samples[max(first, 1) - 1:min(last, self._count)]
                if sample is not None]

    def __getattr__(self, name: str):
        # Whatever else the world asks of its source.
        return getattr(self.__dict__["source"], name)


def point_of(trial: Trial, values: dict, placed: Sequence = (), before: int | None = None
             ) -> "tuple[float, float] | None":
    """**Where the trial's fixation point is** (`eyecodes.fixation`), in degrees at `values`: as it
    was last drawn on or before frame `before` (`run.Result.placed`), or, with no frame, as the
    trial first shows it. `None` for a trial with no fixation point, or one never drawn."""
    fixed = fixation(trial)
    if fixed is None:
        return None
    at = None
    if before is not None:
        for one in placed:
            if one.stimulus.name == fixed.stimulus and one.frame <= before:
                at = one.stimulus.at
    else:
        at = next((action.stimulus.at for state in trial.states
                   for action in (*state.enter, *(one for edge in state.go for one in edge.do))
                   if isinstance(action, Show) and action.stimulus.name == fixed.stimulus), None)
    if at is None:
        return None
    x, y = position_of(at, values)
    return (float(x), float(y))


def central(trial: Trial, values: dict, settings: Settings) -> bool:
    """**Whether the trial gives a central fixation**: its fixation point, as it first shows it,
    within `center_deg` of straight ahead. A task whose trials do not says "drift not measured"."""
    try:
        point = point_of(trial, values)
    except (KeyError, TypeError, ValueError):
        return False
    return point is not None and math.hypot(point[0], point[1]) <= settings.center_deg


def held(trial: Trial, values: dict, fixed: "tuple[int, int] | None", placed: Sequence,
         frame_period: float) -> "tuple[tuple[float, float], float] | None":
    """**The trial's completed fixation hold, as drift reads it**: where the point was as it was
    acquired, and how long the hold was, in seconds, `None` for a trial with none
    (`run.Result.fixation`, `fixed`, and `run.Result.placed`).

    **The hold's length is the loop's own count**: the frame it began on is the one the settle
    (`task.FIXATION_SETTLE` at `values`, else `eyecodes.SETTLE_S`) was first run on by the
    acquiring frame, `(frames) * frame_period` as `run._Loop` counts it, so a hold the loop
    completed at a declared 0.3 s reads 0.3 s or more here. A hold that froze for a lost signal
    after it was acquired reads those frames too."""
    if fixed is None:
        return None
    acquired, completed = fixed
    point = point_of(trial, values, placed, acquired)
    if point is None:
        return None
    settle = float(values.get(FIXATION_SETTLE, SETTLE_S))
    frames = 1
    while frames * frame_period < settle:
        frames += 1
    began = acquired - frames + 1
    return point, (completed - began + 1) * frame_period


def reading(samples: Sequence, mapping, left_used: bool, right_used: bool
            ) -> "tuple[tuple[float, float] | None, tuple[float, float] | None, tuple[float, float] | None]":
    """**A hold's reading**: each eye's median gaze over `samples`, through `mapping`, from its
    valid readings with a finite answer, x and y apart, `None` for an eye with none; and the
    position in use, the mean of the two where the tasks use both eyes (`eyes.Eyes` keeps its
    position at their mean when one is lost), else the one eye used, `None` where neither is."""
    medians = []
    for which in ("left", "right"):
        xs, ys = [], []
        for sample in samples:
            eye = getattr(sample, which)
            if not eye.valid:
                continue
            position = mapping.degrees_of(which, eye.dpi_x(), eye.dpi_y())
            if position is None or not (math.isfinite(position[0]) and math.isfinite(position[1])):
                continue
            xs.append(position[0])
            ys.append(position[1])
        medians.append((float(statistics.median(xs)), float(statistics.median(ys))) if xs
                       else None)
    left, right = medians
    if left_used and right_used and left is not None and right is not None:
        used = (left[0] * 0.5 + right[0] * 0.5, left[1] * 0.5 + right[1] * 0.5)
    elif left_used and left is not None:
        used = left
    elif right_used and right is not None:
        used = right
    else:
        used = None
    return left, right, used
