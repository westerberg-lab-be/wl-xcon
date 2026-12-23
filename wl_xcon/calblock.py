"""The eye-calibration block's decisions: whether a hold is good, for each eye, and which dot next.

The block's design (`docs/superpowers/specs/2026-12-12-eye-calibration-block-design.md`), sections
2, 3, 4 and 9. **Pure logic, between trials**: no clock, no socket, no session. A session plays each
dot it asks for as an ordinary trial, judges the hold's last samples (`judge`), and says how it went
(`Chooser.tried`).

- **Each eye by itself.** A hold can be good for one eye and not the other, and a dot is finished
  once each eye has its holds there or is done trying.
- **It always ends.** A dot out of the tracker's reach is given up after three tries with no signal,
  any dot after ten failed tries, and an eye that never tracks after the first pass.
- **It never decides what the animal is paid, nor which eyes the tasks use**: those are the
  session's and `eyemaps.EyeMaps.rule`'s.

**How a session uses it**, once for each trial: `next`; then `new_map`, and where it is true the
maps of `fits` are put in force; then the dot is shown, or the block is over if `next` gave none.
"""

from __future__ import annotations

import math
import random
import statistics
from collections.abc import Mapping as Dict
from collections.abc import Sequence
from dataclasses import dataclass

from wl_xcon.calibration import DotHold, EyeFit, EyeMap, Mapping, Model, fit_holds
from wl_xcon.eye import Sample, SourceFacts
from wl_xcon.geometry import separation_deg

#: A dot's place, in degrees.
Dot = tuple[float, float]

EYES = ("left", "right")

#: Limits are kept to this many degrees, so a distance of exactly the limit is inside it whatever
#: the arithmetic's last digit.
_EDGE_DEG = 1e-9

#: What a fit calls an eye's map it would use without question (`calibration.quality`).
_GOOD = "good"

#: How a dot stands (`DotState.closed`); `""` is still worked.
DONE = "done"
SKIPPED = "skipped"
OUT_OF_REACH = "out of the tracker's reach"
NEVER_HELD = "never held"

#: Why a block is over (`Chooser.ended`).
ALL_DONE = "every dot is done"
EARLY = "stopped early"
BY_HAND = "ended by hand"

MODES = ("usual", "first", "rerun")

#: The dots of a first-ever session's rough map, in the order asked: the center, then around it.
ROUGH = ((0.0, 0.0), (7.0, 0.0), (0.0, 7.0), (-7.0, 0.0), (0.0, -7.0))

#: **The largest raw reading any camera could give, on either axis, with no range declared**
#: (XC-457's open corner, closed in the block's Task 8): a Purkinje vector is a difference of two
#: places in one image, so it is never more pixels than a camera has a side, and none has a million.
#: A tracker that declares its range (`SourceFacts.raw_range`) is held to that instead. Wrong only
#: for a tracker whose raw units are that large.
RAW_POSSIBLE = 1e6

#: **The settings a block's own dot is shown with** (`places`): where the dot is and its window,
#: which the block gives every trial, so a run of it asks no one to type them.
PLACED = ("target_x", "target_y", "cal_window")


@dataclass(frozen=True, slots=True)
class Settings:
    """**The block's numbers**, each a console setting with its start from the design's section 13,
    where their sources are. A value that cannot be is refused by name."""

    #: Good holds each eye needs of a dot.
    holds_per_dot: int = 5
    #: The gaze window's radius, and the center's until today has set the map (a moved chair).
    window_deg: float = 4.0
    first_window_deg: float = 8.0
    #: How much of the hold's end is read, in seconds: the caller's, who picks the samples.
    read_last_s: float = 0.3
    #: The least share of those samples an eye must be valid in.
    least_valid: float = 0.5
    #: The most their median distance from their own median may be.
    steady_deg: float = 0.5
    #: The farthest from straight ahead a reading may be.
    plausible_deg: float = 25.0
    #: How many tries in a row with no signal set a dot aside, and how far out it must be.
    out_of_reach_tries: int = 3
    out_of_reach_past_deg: float = 8.0
    #: How many failed tries in all set any dot aside.
    never_held_tries: int = 10
    #: Whether the block may stop by itself, and on how many holds and how still a map.
    early: bool = True
    early_holds: int = 2
    early_moved_deg: float = 0.1
    #: The greatest miss of a good map, and of a fair one.
    good_deg: float = 0.5
    fair_deg: float = 1.0
    #: A rerun's holds of each dot, and how many of the worst each further pass takes.
    rerun_holds: int = 1
    rerun_worst: int = 6
    #: How long a lost eye must be valid before it is used again, and how long the difference
    #: between the eyes is averaged over, in seconds (`eyes.EyeRule`; the design's §6 and §13,
    #: engineering starts), console settings as every number of section 13 is.
    return_after_s: float = 0.05
    difference_over_s: float = 0.1

    def __post_init__(self) -> None:
        for name in ("holds_per_dot", "out_of_reach_tries", "never_held_tries", "early_holds",
                     "rerun_holds", "rerun_worst"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} is a whole number from 1, not {value!r}")
        for name in ("window_deg", "first_window_deg", "read_last_s", "steady_deg",
                     "plausible_deg", "good_deg", "fair_deg", "difference_over_s"):
            value = getattr(self, name)
            if not (_is_number(value) and value > 0.0):
                raise ValueError(f"{name} is a number above 0, not {value!r}")
        for name in ("least_valid", "out_of_reach_past_deg", "early_moved_deg", "return_after_s"):
            value = getattr(self, name)
            if not (_is_number(value) and value >= 0.0):
                raise ValueError(f"{name} is a number from 0, not {value!r}")
        if self.least_valid > 1.0:
            raise ValueError(f"least_valid is a share, from 0 to 1, not {self.least_valid!r}")
        if self.fair_deg < self.good_deg:
            raise ValueError(f"fair_deg is no less than good_deg, {self.good_deg!r}, "
                             f"not {self.fair_deg!r}")
        if not isinstance(self.early, bool):
            raise ValueError(f"early is true or false, not {self.early!r}")


def _is_number(value: object) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


# ---------------------------------------------------------------------------
# One hold, one eye
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Judged:
    """One eye's part of a hold, judged."""

    good: bool
    #: The hold's reading, raw: the median of its valid samples, good or not; `None` with none.
    raw: tuple[float, float] | None
    #: Why it is refused: `"half its samples lost"`, `"outside the tracker's range"`,
    #: `"not plausible"` or `"not steady"`; `""` for a good one.
    why: str
    #: The share of the samples the eye was valid in.
    valid_share: float
    #: **Not one valid sample**: what three tries in a row of set a far dot aside for.
    no_signal: bool


def judge(samples: Sequence[Sample], which: str, mapping: Mapping, facts: SourceFacts,
          settings: Settings) -> Judged:
    """**Whether a hold is good for eye `which`** (the design's section 2, tests 2 to 5), from the
    samples of its last `read_last_s`: enough of them valid, their median within the range the
    tracker declares and, through the map in force, within `plausible_deg` of straight ahead
    (XC-457), and steady about it. The first test, that the hold was completed or taken by key, is
    `Chooser.tried`'s.

    **With no map for this eye a raw unit is no degree**, so only the first and the declared range
    are asked, and that the reading is a number at all."""
    raws = [getattr(sample, which).dpi() for sample in samples if getattr(sample, which).valid]
    if not raws:
        return Judged(False, None, "half its samples lost", 0.0, True)
    share = len(raws) / len(samples)
    raw = (statistics.median(x for x, _ in raws), statistics.median(y for _, y in raws))

    def refused(why: str) -> Judged:
        return Judged(False, raw, why, share, False)

    if share < settings.least_valid:
        return refused("half its samples lost")
    if facts.raw_range is not None:
        least, most = facts.raw_range
        if not (least <= raw[0] <= most and least <= raw[1] <= most):
            return refused("outside the tracker's range")
    if not (math.isfinite(raw[0]) and math.isfinite(raw[1])):
        return refused("not plausible")
    gaze = mapping.degrees(which, raw)
    if gaze is None and facts.raw_range is None and max(abs(raw[0]), abs(raw[1])) > RAW_POSSIBLE:
        # No camera gives this, and with no map nothing else would refuse it (XC-457).
        return refused("not plausible")
    if gaze is not None:
        if _apart((0.0, 0.0), gaze) > settings.plausible_deg + _EDGE_DEG:
            return refused("not plausible")
        away = statistics.median(_apart(gaze, mapping.degrees(which, one)) for one in raws)
        if away > settings.steady_deg + _EDGE_DEG:
            return refused("not steady")
    return Judged(True, raw, "", share, False)


def _apart(a: tuple[float, float], b: tuple[float, float]) -> float:
    """The true angle between two places a map gave. **A place past 90° on an axis, or that is no
    number, is as far as can be**: `separation_deg` comes round again there, and would put a
    reading a whole turn away straight ahead."""
    if not all(abs(value) <= 90.0 for value in (*a, *b)):
        return 180.0
    return separation_deg(*a, *b)


# ---------------------------------------------------------------------------
# Which dot next
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ask:
    """The dot to show next, its window's radius, and whether only a person's key can accept it:
    there is no map yet, so no window can be met."""

    dot: Dot
    window_deg: float
    by_key: bool


@dataclass(frozen=True, slots=True)
class DotState:
    """How a dot stands: each eye's good holds, how many each needs, and why it is no longer
    worked, `""` while it is."""

    dot: Dot
    left: int
    right: int
    need: int
    closed: str


@dataclass(frozen=True, slots=True)
class Hold:
    """One eye's part of one hold, as the record keeps it, used or refused."""

    dot: Dot
    raw: tuple[float, float] | None
    good: bool
    why: str
    by_hand: bool
    trial_number: int | None = None


class Chooser:
    """**The block's dots, one at a time** (the module docstring says how a session uses it).

    `mode` is `"usual"`, starting on an earlier session's map, `start`; `"first"`, with no usable
    map, whose first dots are accepted by key until there is a rough one; or `"rerun"`, from the map
    in force: one hold a dot, then the worst, until the eyes `start` maps are good. `set_aside` are
    a rerun's dots not to ask, given up earlier today: the dots, or each with its `closed` reason.
    """

    def __init__(self, dots: Sequence[Dot], settings: Settings, seed: int, mode: str,
                 start: Mapping, set_aside: "Sequence[Dot] | Dict[Dot, str]" = ()) -> None:
        if mode not in MODES:
            raise ValueError(f"a block's mode is one of {', '.join(MODES)}, not {mode!r}")
        self.settings = settings
        self.mode = mode
        #: Why the block is over, or `""`.
        self.ended = ""
        #: **There is a map to put in force**: from the end of a pass, a block ended, or a first
        #: session's first rough map, until the session has put it in force and says so by clearing
        #: this, or the next try. A rerun's is for a person to decide on.
        self.new_map = False
        #: The ordinary passes finished.
        self.passes = 0
        self._dots = tuple(dots)
        self._random = random.Random(seed)
        self._aside: dict[Dot, str] = (
            dict(set_aside) if isinstance(set_aside, Dict)
            else dict.fromkeys(set_aside, OUT_OF_REACH))
        self._skipped: set[Dot] = set()
        #: Holds asked of a dot beyond the settings' number: a person's repeats, a rerun's worst.
        self._more = dict.fromkeys(self._dots, 0)
        #: **The dots a person's *Repeat* of a poor result works** (`again`): those lacking holds,
        #: and the worst, each of these with the good holds each eye had as it began. `None` before.
        self._lacking: tuple[Dot, ...] | None = None
        self._worse: dict[Dot, tuple[int, int]] = {}
        #: Per dot, each eye's: good holds; failed tries; tries in a row with no signal; and why it
        #: is done trying, or `""`.
        self._good = {dot: [0, 0] for dot in self._dots}
        self._failed = {dot: [0, 0] for dot in self._dots}
        self._lost = {dot: [0, 0] for dot in self._dots}
        self._shut = {dot: ["", ""] for dot in self._dots}
        self._holds: tuple[list[Hold], list[Hold]] = ([], [])
        self._kinds: list[Model | None] = [None, None]
        self._fitted: tuple | None = None
        self._last: tuple[EyeFit, EyeFit] | None = None
        #: **Eyes the block does not wait for**: one with no map in what a rerun starts from; and
        #: one out of service, which gave no sample at any near dot it was tried at in a pass.
        maps = (start.left is not None, start.right is not None)
        self._unused = [mode == "rerun" and any(maps) and not has for has in maps]
        self._out = [False, False]
        self._tried_near = [False, False]
        self._seen_near = [False, False]
        #: Whether any map is in force, so that a window can be met, and whether today has set it.
        self._mapped = mode != "first" and any(maps)
        self._today = mode == "rerun"
        self._asked: Dot | None = None
        self._rough = mode == "first"
        self._queue = ([dot for dot in ROUGH if dot in self._good] if self._rough
                       else self._first_pass())

    # --- What a session asks and says ----------------------------------------------------------

    def next(self) -> Ask | None:
        """**The dot to show**, the same until it was tried, or `None` once the block is over."""
        self._advance()
        if self.ended:
            self._asked = None
            return None
        dot = self._asked = self._queue[0]
        wide = dot == (0.0, 0.0) and not self._today
        settings = self.settings
        return Ask(dot, settings.first_window_deg if wide else settings.window_deg,
                   not self._mapped)

    def tried(self, left: Judged, right: Judged, completed: bool, by_hand: bool,
              trial_number: int | None = None) -> None:
        """**How the dot asked went.** `completed` is that the animal held it to the end, `by_hand`
        that a person's key took it; with neither it is no hold, whatever its samples."""
        dot, self._asked = self._asked, None
        if dot is None:
            raise RuntimeError("no dot was asked since the last try; `next` asks one")
        self.new_map = False
        settings = self.settings
        far = separation_deg(0.0, 0.0, *dot) > settings.out_of_reach_past_deg
        for eye, judged in enumerate((left, right)):
            if not far:
                self._tried_near[eye] = True
                self._seen_near[eye] |= not judged.no_signal
            if completed or by_hand:
                self._holds[eye].append(
                    Hold(dot, judged.raw, judged.good, judged.why, by_hand, trial_number))
                if judged.good:
                    self._good[dot][eye] += 1
                    self._lost[dot][eye] = 0
                    continue
            if self._out[eye] or self._finished(dot, eye):
                continue
            self._failed[dot][eye] += 1
            self._lost[dot][eye] = self._lost[dot][eye] + 1 if judged.no_signal and far else 0
            if self._lost[dot][eye] >= settings.out_of_reach_tries:
                self._shut[dot][eye] = OUT_OF_REACH
            elif self._failed[dot][eye] >= settings.never_held_tries:
                self._shut[dot][eye] = NEVER_HELD
        if dot == (0.0, 0.0) and any(self._good[dot]):
            self._today = True
        if (self.ended or not self._mapped) and self._has_map():
            # The rough map of a first session, as soon as three dots make one; or a block ended
            # while this dot was up, whose last hold counts.
            self._put_out()
        if dot in self._queue:
            self._queue.remove(dot)
        self._advance()

    def skip(self, dot: Dot) -> None:
        """Closes a dot, until `repeat`: the next `next` passes it by."""
        self._skipped.add(self._known(dot))

    def repeat(self, dot: Dot) -> None:
        """**Shows a dot again, next.** One skipped or given up is worked afresh, its failed tries
        forgotten and its holds kept; one that has its holds is asked for one more. It also brings
        back an eye out of service, judged once more at the end of the pass, and a block that was
        over."""
        dot = self._known(dot)
        self._skipped.discard(dot)
        self._aside.pop(dot, None)
        self._failed[dot] = [0, 0]
        self._lost[dot] = [0, 0]
        self._shut[dot] = ["", ""]
        self._back_in_service()
        if self._closed(dot):
            self._ask_one_more(dot)
        if self.ended:
            self.ended = ""
            self._queue = self._shuffled(d for d in self._dots if not self._closed(d))
        self._queue = [dot, *(d for d in self._queue if d != dot)]

    def again(self) -> None:
        """***Repeat the missing or worst dots* of a poor result** (the design's section 7, choice
        1): the block goes on, every hold made kept, on two kinds of dot alone. Those lacking good
        holds, until they have the number the block asks: never one skipped, nor one out of the
        tracker's reach, which is set aside for the day; one never held is tried afresh. And of the
        rest the `rerun_worst` its maps miss by most, once more a pass, each at most
        `holds_per_dot` good holds more. The maps are judged at the end of each pass, and it is
        over once they are good or those dots are done."""
        if not self._working():
            self._back_in_service()
        for dot, shut in self._shut.items():
            for eye in (0, 1):
                if shut[eye] == NEVER_HELD:
                    shut[eye] = ""
                    self._failed[dot][eye] = 0
        self.ended = ""
        self._rough = False
        self._last = self.fits()
        self._lacking = tuple(dot for dot in self._dots if not self._closed(dot))
        miss = self._misses()
        rest = [dot for dot in self._shuffled(self._dots) if dot in miss
                and dot not in self._lacking and dot not in self._skipped and dot not in self._aside]
        rest.sort(key=lambda dot: -miss[dot])
        self._worse = {dot: (self._good[dot][0], self._good[dot][1])
                       for dot in rest[:self.settings.rerun_worst]}
        self._queue = self._repeated()

    def end(self) -> None:
        """A person's *End now and use this map*."""
        if not self.ended:
            self.ended = BY_HAND
            if self._has_map():
                self._put_out()

    def take(self, which: str, kind: Model | None) -> None:
        """A person's choice of the kind of map for an eye, or `None` for the better one. It is in
        the next `fits`."""
        if which not in EYES:
            raise ValueError(f"{which!r} is not an eye; expected 'left' or 'right'")
        self._kinds[EYES.index(which)] = None if kind is None else Model(kind)

    @property
    def kinds(self) -> "tuple[Model | None, Model | None]":
        """The kinds a person chose, each eye's, `None` for the better one (`take`)."""
        return self._kinds[0], self._kinds[1]

    # --- How it stands -------------------------------------------------------------------------

    def dots(self) -> tuple[DotState, ...]:
        """Every dot, in the order given."""
        return tuple(DotState(dot, *self._good[dot], self._need(dot), self._closed(dot))
                     for dot in self._dots)

    def holds(self) -> tuple[tuple[Hold, ...], tuple[Hold, ...]]:
        """Each eye's part of every hold, completed or taken by key, in order: the good ones are
        those `fits` was given, so `EyeFit.dropped` counts among them."""
        return tuple(self._holds[0]), tuple(self._holds[1])

    def fits(self) -> tuple[EyeFit, EyeFit]:
        """**Each eye's map from its good holds so far.** Fitted again only when a hold, a person's
        choice or a limit has changed. Between trials only."""
        settings = self.settings
        key = (len(self._holds[0]), len(self._holds[1]), *self._kinds, settings.good_deg,
               settings.fair_deg)
        if self._fitted is None or self._fitted[0] != key:
            self._fitted = (key, tuple(
                fit_holds([DotHold(hold.dot, hold.raw) for hold in holds if hold.good],
                          kind=kind, good_deg=settings.good_deg, fair_deg=settings.fair_deg)
                for holds, kind in zip(self._holds, self._kinds)))
        return self._fitted[1]

    # --- Within --------------------------------------------------------------------------------

    def _known(self, dot: Dot) -> Dot:
        dot = tuple(dot)
        if dot not in self._good:
            raise ValueError(f"{dot} is no dot of this block")
        return dot

    def _need(self, dot: Dot) -> int:
        settings = self.settings
        base = settings.holds_per_dot
        if self.mode == "rerun":
            base = min(settings.rerun_holds, base)
        return base + self._more[dot]

    def _working(self) -> list[int]:
        """The eyes the block waits for."""
        return [eye for eye in (0, 1) if not (self._unused[eye] or self._out[eye])]

    def _finished(self, dot: Dot, eye: int) -> bool:
        return bool(self._shut[dot][eye]) or self._good[dot][eye] >= self._need(dot)

    def _closed(self, dot: Dot) -> str:
        """Why `dot` is no longer worked, or `""`. With its holds from one eye it is done, though
        the other gave up there."""
        if dot in self._skipped:
            return SKIPPED
        if dot in self._aside:
            return self._aside[dot]
        working = self._working()
        if not all(self._finished(dot, eye) for eye in working):
            return ""
        if any(self._good[dot][eye] >= self._need(dot) for eye in working):
            return DONE
        return OUT_OF_REACH if OUT_OF_REACH in self._shut[dot] else NEVER_HELD

    def _back_in_service(self) -> None:
        """An eye out of service is tried again, and judged at the end of the pass."""
        for eye in (0, 1):
            if self._out[eye]:
                self._out[eye] = self._tried_near[eye] = False
                # What it failed while it saw nothing anywhere says nothing of the dots.
                for tries in (self._failed, self._lost):
                    for one in tries.values():
                        one[eye] = 0

    def _ask_one_more(self, dot: Dot) -> None:
        """One good hold more than the eye with the fewest has, of those still trying there."""
        fewest = min((self._good[dot][eye] for eye in self._working()
                      if not self._shut[dot][eye]), default=self._need(dot))
        self._more[dot] = max(0, self._more[dot] + fewest + 1 - self._need(dot))

    def _has_map(self) -> bool:
        return any(fit.map is not None for fit in self.fits())

    def _put_out(self) -> None:
        self.new_map = self._mapped = self._today = True

    def _shuffled(self, dots) -> list[Dot]:
        dots = list(dots)
        self._random.shuffle(dots)
        return dots

    def _first_pass(self) -> list[Dot]:
        """Every dot, the center first."""
        return sorted(self._shuffled(self._dots), key=lambda dot: dot != (0.0, 0.0))

    def _advance(self) -> None:
        """To the next dot still worked, through the end of a pass where there is none."""
        while not self.ended:
            self._queue = [dot for dot in self._queue if not self._closed(dot)]
            if self._queue:
                return
            if self._rough:
                self._end_of_circle()
            else:
                self._end_of_pass()

    def _end_of_circle(self) -> None:
        """Around again for the dots an eye still lacks, until there is a rough map, or none of
        them is left to try: the ordinary passes then go on by key."""
        if not self._mapped:
            self._queue = [dot for dot in ROUGH if dot in self._good and not self._closed(dot)
                           and any(not self._good[dot][eye] and not self._shut[dot][eye]
                                   for eye in self._working())]
            if self._queue:
                return
        if self._has_map():
            self._put_out()
        self._rough = False
        self._tried_near = [False, False]
        self._seen_near = [False, False]
        self._queue = self._first_pass()

    def _end_of_pass(self) -> None:
        """Judges the block: which eyes still work, whether there is a map to put in force, whether
        it is over, and if not, the next pass's dots."""
        self.passes += 1
        for eye in (0, 1):
            if self._tried_near[eye] and not self._seen_near[eye]:
                self._out[eye] = True
        before, self._last = self._last, self.fits()
        if self._has_map():
            self._put_out()
        if self._lacking is not None:
            # A repeat: over once every eye is good, or its own dots are done.
            enough = all(self._last[eye].quality == _GOOD for eye in self._working())
            self._queue = [] if enough else self._repeated()
            if not self._queue:
                self.ended = EARLY if enough else ALL_DONE
            return
        if self.mode == "rerun":
            # Every dot has been asked for its holds before the map is judged on them.
            asked = self.passes >= self.settings.rerun_holds
            enough = asked and all(self._last[eye].quality == _GOOD for eye in self._working())
            if asked and not enough:
                self._queue = self._worst()
                if self._queue:
                    return
        else:
            enough = (self.settings.early and before is not None and self._settled(before))
        left = [dot for dot in self._dots if not self._closed(dot)]
        if left and not enough:
            self._queue = self._shuffled(left)
        else:
            self.ended = EARLY if left else ALL_DONE

    def _settled(self, before: tuple[EyeFit, EyeFit]) -> bool:
        """**Good and settled** (the design's section 2): for every eye the block waits for, a good
        map that hardly moved since the last pass's, and enough holds of every dot it can reach."""
        settings = self.settings
        for eye in self._working():
            now = self._last[eye]
            if now.quality != _GOOD or before[eye].map is None:
                return False
            if any(self._good[dot][eye] < settings.early_holds and not self._shut[dot][eye]
                   for dot in self._dots if dot not in self._skipped):
                return False
            if self._moved(eye, before[eye].map, now) > settings.early_moved_deg - _EDGE_DEG:
                return False
        return True

    def _moved(self, eye: int, before: EyeMap, now: EyeFit) -> float:
        """How far apart two maps put this eye's holds, on average: places, not coefficients, since
        the two may be of different kinds."""
        raws = [hold.raw for hold in self._holds[eye] if hold.good]
        apart = [_apart(before.degrees(raw), now.map.degrees(raw)) for raw in raws]
        return sum(apart) / len(apart)

    def _repeated(self) -> list[Dot]:
        """**A repeat's next pass** (`again`): its dots still lacking holds, and one hold more of
        each of its worst with room, for an eye still trying there."""
        settings = self.settings
        for dot, had in self._worse.items():
            if self._closed(dot) == DONE and any(
                    not self._shut[dot][eye]
                    and self._good[dot][eye] - had[eye] < settings.holds_per_dot
                    for eye in self._working()):
                self._ask_one_more(dot)
        return self._shuffled(dot for dot in (*self._lacking, *self._worse)
                              if not self._closed(dot))

    def _misses(self) -> dict[Dot, float]:
        """How far the last maps judged miss each dot held, whichever eye's is more."""
        miss: dict[Dot, float] = {}
        for eye in self._working():
            fit = self._last[eye]
            if fit.map is None:
                continue
            score = fit.second if fit.map.model is Model.SECOND_ORDER else fit.affine
            for dot, deg in score.per_dot if score is not None else ():
                miss[dot] = max(deg, miss.get(dot, 0.0))
        return miss

    def _worst(self) -> list[Dot]:
        """**A rerun's further pass**: the dots the maps miss by most, whichever eye's, of those
        with room under the settings' holds; then, where those are too few, dots with no hold."""
        miss = self._misses()
        room = [dot for dot in self._shuffled(self._dots)
                if dot not in self._skipped and dot not in self._aside
                and any(not self._shut[dot][eye]
                        and self._good[dot][eye] < self.settings.holds_per_dot
                        for eye in self._working())]
        room.sort(key=lambda dot: -miss.get(dot, -1.0))
        worst = room[:self.settings.rerun_worst]
        for dot in worst:
            self._ask_one_more(dot)
        return self._shuffled(worst)


# ---------------------------------------------------------------------------
# What a session asks of it
# ---------------------------------------------------------------------------


def is_block(task) -> bool:
    """**Whether a run of `task` is an eye-calibration block** (the plan's Call 6): its default
    structure waits on the calibration key (`task.ByHand`). Known by the guard, never by the task's
    name, so a copy of the task under another name is one too. Between runs."""
    from wl_xcon.task import ByHand

    trial = task.structures[task.default]
    return any(isinstance(edge.guard, ByHand) for state in trial.states for edge in state.go)


def places(task) -> dict:
    """**What a block gives each of its trials, so no one types it**: the dot straight ahead and the
    task's own window, for each of `PLACED` the task declares, as the pre-flight's starting values.
    The block sets each trial's own as it asks for the dot (`Chooser.next`)."""
    declared = {param.name: param for param in task.params}
    given = {"target_x": 0.0, "target_y": 0.0}
    window = declared.get("cal_window")
    if window is not None and window.start is not None:
        given["cal_window"] = window.start
    return {name: value for name, value in given.items() if name in declared}


#: A frame's moment computed two ways differs by rounding; one this close to the window's start
#: is outside it, so a ring of 240 Hz frames gives the same count however `at` was summed.
_EDGE_S = 1e-9


class HoldSamples:
    """**The raw samples a block's trial was shown, its last ones kept for the hold's judging**
    (`judge`): a gaze source wrapped for one trial, every sample it gives kept in a ring made
    between trials, with the moment it was asked for, so a frame stores two references and makes
    nothing. `last` reads the ring once the trial is over."""

    def __init__(self, room: int) -> None:
        if room < 1:
            raise ValueError(f"a hold's ring keeps at least one sample, not {room}")
        self._at = [0.0] * room
        self._samples: list = [None] * room
        self._next = 0
        self._kept = 0
        self._until = 0.0
        self.source = None

    def wrap(self, source) -> "HoldSamples":
        """This ring, emptied, around `source` for a new trial."""
        self.source = source
        self._next = self._kept = 0
        self._until = 0.0
        return self

    def poll(self, at: float):
        """The source's sample for `at`, kept. **Every frame asks**, so the frame's moment is kept
        whether a sample came or not, and `last` counts back from the trial's last frame."""
        sample = self.source.poll(at)
        self._until = at
        if sample is not None:
            slot = self._next
            self._at[slot] = at
            self._samples[slot] = sample
            self._next = slot + 1 if slot + 1 < len(self._at) else 0
            if self._kept < len(self._at):
                self._kept += 1
        return sample

    def last(self, seconds: float) -> list:
        """The samples asked for in the last `seconds` before the trial's last frame, that frame's
        own included, oldest first."""
        room = len(self._at)
        until = self._until
        kept = []
        for back in range(self._kept, 0, -1):
            slot = (self._next - back) % room
            if until - seconds < self._at[slot] - _EDGE_S:
                kept.append(self._samples[slot])
        return kept

    def __getattr__(self, name: str):
        # Whatever else the world asks of its source (`simeye.Eye`'s own calls go to it directly).
        return getattr(self.__dict__["source"], name)
