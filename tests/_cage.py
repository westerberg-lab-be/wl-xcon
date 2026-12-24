"""**A simulated cage**: the kiosk's whole apparatus on one clock, scripted, for every kiosk test (the
kiosk plan's Task 5; the design's §6, "every piece ships with a simulated-cage test"). Never
collected: its name does not start with `test_`.

`Cage(root, animals, script, drinks, seed)` writes each animal's folder under `root/subjects/` --
its `bounds.py` and its approved `kiosk.json` where its `Animal` asks for them -- and gives what a
kiosk is built from:

- `identity`, an `identity.Simulated` camera playing `script` (`arrive`, `leave`, `swap`,
  `unsure`, `unknown`, `several`), answering `drinks` (dose to who was seen drinking it, `None`
  for nobody: shared drinking), and **stopping and starting as `camera_off` says** (a camera that
  stopped is `alive()` false and holds the reading it stopped on, as a stopped stream would; the
  kiosk plan's Task 16), and **refusing every call as `identity_off` says** (`identity.IdentityAbsent`,
  as `identity.Absent` refuses: identity gone, not a camera stopped);
- `asserted`, an `identity.Asserted` over that camera playing `staff` (`enrolling`, `asserts`,
  `assertion_ends`, `enrolling_ends`) on the cage's clock: staff assertions (D17);
- `panel`, a `touch.Simulated` **touching for whichever animal is at the screen, at its
  accuracy** (below), stopping as `panel_off` says;
- `pump` (`Pump`, a `welfare.Simulated` that **faults as `pump_off` says**: its `fault()` reads why,
  and a dose asked of it then raises `PumpFault`), and `reservoir` (`Reservoir`, **reading empty as
  `reservoir_empty` says**, its `empty()`; the kiosk plan's Task 16), the pump's
  `dose_calibration` record (`CALIBRATION`), `card`
  (`dio.Simulated`), `box` (`syncbox.Simulated`, minting above `sessions` on the cage's wall
  clock), `group` (the cage's `identity.Group`, every animal enrolled);
- `clock`, the host's monotonic clock in the cage, **moved by `display`**: every refresh of the
  cage's no-op display (`Paced`) moves it one refresh on, so a script's seconds are a trial's
  frames, and a test moves it by hand with `clock.advance`; `clock.wall()` is its wall;
- `tasks`, `task`, `contains`: the fixture task (`tests/fixtures/touch_task.py`) its assignments
  name, and its windows on the panel (`touch.OnPanel`) where that task's starting values place
  them, the dot's (`fix`) among them.

**Who is at the screen**, for the panel: the animal a staff assertion names while one holds, else
the animal the camera names, at any confidence (an unsure spell is still that animal at the
screen); nobody for nobody, an unknown face or several faces, which touch nothing. **How it
touches** (the fixture's trial since the kiosk plan's Task 13b: a held touch on the center dot,
then go, then the answer): from the moment it is at the screen, after a reaction time of `rt_s`
times a draw between 0.5 and 1.5, its finger goes down on the dot's center (`start`) and stays
through the fixture's starting `fix_hold` and `target_hold` and `HOLD_MARGIN_S` more (`lift`), past
the go; after the next reaction time it goes down for `PRESS_S` on the target's center with
probability `accuracy` and the distractor's otherwise (`down`, `up`); then again after the next
reaction time, until it leaves. **A press is drawn only if it ends before the animal leaves**, so
no finger is left down. It plays open-loop, as a script: a press whose dot touch lands while the
kiosk is between trials decides nothing, as a real animal's mistimed touch would not. Every touch
is drawn when the cage is built, from `random.Random(seed)` in time order, and each is in
`presses` with who made it, so a test can count; the panel itself is a plain `touch.Simulated`
playing them.

**The script.** Steps are given in any order and played in order of their times (a stable sort);
`unsure(at, seconds)` is the camera seeing the animal at the screen below the confirmation
threshold for `seconds`, then confirming it again, unless another step comes first. Every animal a
step, a drink or an assertion names is one of the cage's, so a misspelled one is refused rather
than played as a stranger.

**Engineering defaults, all unmeasured** (CLAUDE.md: no timing claim): the reaction time, the
press, the hold's margin, the unsure confidence, the horizon touches are drawn to. `THRESHOLD` is the plan's
confirmation threshold default (its Call 8), what an unsure spell is under.
"""

from __future__ import annotations

import json
import math
import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

import _rig
import _sync
from wl_xcon import assignment, dio, display, identity, preflight, touch, viewport, welfare
from wl_xcon.actor import Actor, Box
from wl_xcon.animals import is_id
from wl_xcon.cli import _load_task
from wl_xcon.task import Touched, Touching

#: Where the fixture task is, as a kiosk's `--tasks` folder, and its file name, as an assignment
#: names it.
FIXTURES = Path(__file__).resolve().parent / "fixtures"
TASK = "touch_task.py"
#: The confirmation threshold's default (the kiosk plan's Call 8, `kiosk.Settings.threshold`):
#: what an unsure spell's confidence is below. Engineering default, unmeasured.
THRESHOLD = 0.90
#: An unsure spell's confidence: below `THRESHOLD`.
UNSURE_CONFIDENCE = 0.5
#: How long a finger stays down on its answer, seconds (engineering default, unmeasured).
PRESS_S = 0.1
#: How long past the fixture's two holds a finger stays on the dot, seconds, so it lifts after the
#: go (engineering default, unmeasured: a few of the loop's frames, with room).
HOLD_MARGIN_S = 0.1
#: How far past the script's last step touches are drawn, seconds, where `until` is not given.
HORIZON_S = 3600.0
#: What the cage's identity says while it refuses every call (`identity_off`), and what its pump's
#: `fault()` reads while it is faulted (`pump_off`).
IDENTITY_GONE = "the cage's identity stream is gone, so who is at the screen is not known"
PUMP_STALLED = "the cage's pump reports a stall"
#: Who approves the cage's assignments and makes its scripted staff assertions.
STAFF = Box("staff")
#: The pre-flight items each approved assignment acknowledges: what a simulated session leaves
#: unknown (the simulated pump's calibration, an eye tracker no one reads, warnings to accept).
ACKNOWLEDGED = (preflight.PUMP_CALIBRATION, preflight.EYE_TRACKER, preflight.WARNINGS)
#: The cage and the group its kiosk serves (D19).
CAGE = "c01"
GROUP = "g01"
#: The wall the cage's clock starts at: noon of the test box's day, so the first session is
#: `_sync.number(1)`.
WALL = _sync.on_the_day()
#: The panel's one viewport: a kiosk's screen is seen whole, in direct view.
VIEWPORT = viewport.viewports(_rig.RIG, _rig.DIRECT)[0]

#: A cage-side bounded config: a reward entry, a whole number of doses as a kiosk reward is (the
#: PI's item 12, 2026-12-06; `kiosk.DOSES`), and the daily floor, and no out-of-cage ceiling, which
#: `Welfare` refuses cage-side. Placeholder numbers, as `_sessions.bounds`'s: no protocol's.
BOUNDS_SOURCE = '''"""A simulated cage's animal's bounds: placeholder numbers, no protocol's."""

from wl_xcon.bounds import Bounds, Ceiling, Floor

BOUNDS = Bounds(
    subject={animal!r},
    ceilings={{"reward_correct": Ceiling(value=1, maximum=3, unit="doses")}},
    minima={{"daily_fluid": Floor(value=250.0, unit="mL")}},
)
'''


#: **The cage's pump calibration** (the kiosk plan's Task 11; the design §5.4a): revolutions per dose
#: and the gravimetric uL per revolution, as a kiosk's dose calibration record holds them
#: (`kiosk.DoseCalibration`), written to `Cage.dose_calibration`. Placeholder numbers, deliberately
#: not wl-juicer's nominal 50 uL a dose, so a test can tell the record's volume from a guess and
#: from a dose count taken as mL.
REVOLUTIONS_PER_DOSE = 2
UL_PER_REVOLUTION = 46.5
#: One dose of the cage's pump, in mL: 2 x 46.5 uL.
ML_PER_DOSE = REVOLUTIONS_PER_DOSE * UL_PER_REVOLUTION / 1000.0
CALIBRATION = {"revolutions_per_dose": REVOLUTIONS_PER_DOSE, "ul_per_revolution": UL_PER_REVOLUTION,
               "fluid": "water", "tube_batch": "test-batch", "measured_on": "2027-01-10",
               "measured_by": "staff"}


@dataclass(frozen=True, slots=True)
class Animal:
    """**One animal in the cage**: how often it touches the target (`accuracy`, 0 to 1), its mean
    reaction time (`rt_s`), and whether the cage writes its `bounds.py` and its approved
    `kiosk.json`."""

    id: str
    accuracy: float = 0.85
    rt_s: float = 0.6
    bounds: bool = True
    assignment: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not is_id(self.id):
            raise ValueError(f"an animal is named by an animal ID, not {self.id!r}")
        if not 0.0 <= self.accuracy <= 1.0:
            raise ValueError(f"an accuracy is 0 to 1, not {self.accuracy!r}")
        if not (math.isfinite(self.rt_s) and self.rt_s > 0):
            raise ValueError(f"a reaction time is a positive number of seconds, not {self.rt_s!r}")


@dataclass(frozen=True, slots=True)
class Unsure:
    """`unsure`'s step: from `at`, for `seconds`, the animal at the screen seen below the
    threshold. The cage makes it two camera steps (the module docstring)."""

    at: float
    seconds: float


@dataclass(frozen=True, slots=True)
class Staff:
    """**A scripted staff action at `at`**: `what` is `"enrolling"`, `"enrolling_ended"`,
    `"asserted"` (naming `animal`) or `"assertion_ended"`, as `identity.Asserted.log` names them."""

    at: float
    what: str
    animal: str | None
    by: Actor


@dataclass(frozen=True, slots=True)
class Press:
    """One trial's touches the cage drew: who made them, whether the answer was on the target, the
    finger down on the dot (`start`) and its lift there (`lift`), then the answer down and its
    lift (`down`, `up`)."""

    animal: str
    hit: bool
    start: touch.Touch
    lift: touch.Touch
    down: touch.Touch
    up: touch.Touch


# --- the script's steps --------------------------------------------------------------------------


def arrive(at: float, animal: str) -> identity.Step:
    """`animal` comes to the screen at `at`, confirmed."""
    return identity.Step(at, "confirmed", animal)


def leave(at: float) -> identity.Step:
    """Nobody at the screen from `at`."""
    return identity.Step(at, "nobody")


def swap(at: float, animal: str) -> identity.Step:
    """`animal` takes the place of the animal at the screen at `at`, with nobody between."""
    return identity.Step(at, "confirmed", animal)


def unsure(at: float, seconds: float) -> Unsure:
    """The animal at the screen seen below the threshold from `at` for `seconds`."""
    if not (math.isfinite(seconds) and seconds > 0):
        raise ValueError(f"an unsure spell lasts a positive number of seconds, not {seconds!r}")
    return Unsure(at, seconds)


def unknown(at: float) -> identity.Step:
    """A face the group's enrollment does not know, from `at`."""
    return identity.Step(at, "unknown")


def several(at: float) -> identity.Step:
    """More than one face, from `at`."""
    return identity.Step(at, "several")


def enrolling(at: float, by: Actor = STAFF) -> Staff:
    """Enrollment turned on at `at`."""
    return Staff(at, "enrolling", None, by)


def asserts(at: float, animal: str, by: Actor = STAFF) -> Staff:
    """A staff member asserts `animal` is at the screen, at `at`."""
    return Staff(at, "asserted", animal, by)


def assertion_ends(at: float, by: Actor = STAFF) -> Staff:
    """The staff member ends the assertion at `at`."""
    return Staff(at, "assertion_ended", None, by)


def enrolling_ends(at: float, by: Actor = STAFF) -> Staff:
    """Enrollment turned off at `at`, which ends an assertion too."""
    return Staff(at, "enrolling_ended", None, by)


def off(at: float, seconds: float) -> tuple[float, float]:
    """A spell in which a camera or a panel is stopped: from `at` for `seconds`."""
    return (at, at + seconds)


# --- the cage's clock and display --------------------------------------------------------------


class Clock:
    """**The host's monotonic clock in a simulated cage**, seconds from 0: the display's refreshes
    times its period, plus whatever a test moved it by hand (`advance`). Callable, as every
    injected clock is. `wall()` is the wall at that instant, from `wall_start`."""

    def __init__(self, period: float, wall_start: float) -> None:
        self.period = period
        self.wall_start = wall_start
        self._ticks = 0
        self._offset = 0.0

    def __call__(self) -> float:
        return self._offset + self._ticks * self.period

    def tick(self, refreshes: int = 1) -> None:
        """`refreshes` of the display's period on."""
        self._ticks += refreshes

    def advance(self, seconds: float) -> None:
        """`seconds` on, by hand: time no display refresh passes (between a kiosk's trials)."""
        if not (math.isfinite(seconds) and seconds >= 0):
            raise ValueError(f"a clock moves on by a number of seconds, 0 or more, not {seconds!r}")
        self._offset += seconds

    def wall(self) -> float:
        return self.wall_start + self()


class Paced(display.NoOp):
    """**The cage's display**: a no-op display whose every refresh moves the cage's clock on by
    its period, in a trial (`wait`, two for a late refresh) and between trials (`idle`)."""

    def __init__(self, mode: display.Mode, clock: Clock) -> None:
        super().__init__(mode)
        self._clock = clock
        self._seen = 0

    def wait(self) -> int:
        tick = super().wait()
        self._clock.tick(tick - self._seen)
        self._seen = tick
        return tick

    def idle(self) -> None:
        super().idle()
        self._seen += 1
        self._clock.tick(1)


# --- the apparatus -------------------------------------------------------------------------------


def _in_spell(spells: tuple, now: float) -> int:
    """The index of the spell `now` is in (`start <= now < end`), or -1. Builds nothing."""
    index = 0
    count = len(spells)
    while index < count:
        start, end = spells[index]
        if start <= now < end:
            return index
        index += 1
    return -1


def _spells(given: Iterable, what: str) -> tuple[tuple[float, float], ...]:
    spells = tuple(sorted((float(start), float(end)) for start, end in given))
    for start, end in spells:
        if not (math.isfinite(start) and math.isfinite(end) and start < end):
            raise ValueError(f"a spell the {what} is stopped runs from a time to a later one, not "
                             f"{start!r} to {end!r}")
    for (_, end), (start, _) in zip(spells, spells[1:]):
        if start < end:
            raise ValueError(f"the {what}'s stopped spells overlap, at {start:g} s")
    return spells


class Camera(identity.Simulated):
    """**The cage's camera**: `identity.Simulated`, stopping in each of `stopped`'s spells, where
    `alive()` is false and `latest()` is the reading it stopped on, and coming back after, caught
    up to the script; and in each of `gone`'s, **refusing every call** as `identity.Absent` does
    (`IdentityAbsent`, `IDENTITY_GONE`)."""

    def __init__(self, script: Sequence[identity.Step], clock, drinks, stopped,
                 gone=()) -> None:
        super().__init__(script, clock, drinks)
        self._now = clock
        self._stopped = stopped
        self._gone = gone
        held = []
        for start, _ in stopped:
            before = [step for step in script if step.at <= start]
            held.append(before[-1].reading() if before else
                        identity.Reading("nobody", None, None, start, "camera", None))
        self._held = tuple(held)

    def _refuse(self) -> None:
        if _in_spell(self._gone, self._now()) >= 0:
            raise identity.IdentityAbsent(IDENTITY_GONE)

    def latest(self) -> identity.Reading:
        self._refuse()
        spell = _in_spell(self._stopped, self._now())
        if spell >= 0:
            return self._held[spell]
        return super().latest()

    def alive(self) -> bool:
        self._refuse()
        return _in_spell(self._stopped, self._now()) < 0

    def drank(self, dose: int) -> identity.Drank | None:
        self._refuse()
        return super().drank(dose)

    def frame(self) -> bytes | None:
        self._refuse()
        return super().frame()


class Panel(touch.Simulated):
    """**The cage's panel**: `touch.Simulated`, stopping in each of `stopped`'s spells, where
    `alive()` is false and `latest()` is `None`, no finger, as `touch.Evdev` clears its touch when
    its stream ends."""

    def __init__(self, script: Sequence[touch.Touch], clock, stopped) -> None:
        super().__init__(script, clock)
        self._now = clock
        self._stopped = stopped

    def latest(self) -> touch.Touch | None:
        touched = super().latest()
        return None if _in_spell(self._stopped, self._now()) >= 0 else touched

    def alive(self) -> bool:
        return _in_spell(self._stopped, self._now()) < 0


class PumpFault(RuntimeError):
    """What the cage's pump raises when a dose is asked of it while it is faulted."""


class Pump(welfare.Simulated):
    """**The cage's pump**: `welfare.Simulated`, faulted in each of `stopped`'s spells, where its
    `fault()` reads why (`PUMP_STALLED`) and a dose asked of it raises `PumpFault`, delivering
    nothing; `None` and delivering otherwise. The kiosk reads `fault()` (the kiosk plan's Task 16),
    as it does the bridge's, its witness line (`bridge.Pump`). **Each dose is recorded and given in
    the call that asks for it** (`threaded`; `dosing.Recorded`), since the cage's clock is moved by
    hand."""

    threaded = False

    def __init__(self, clock, stopped=()) -> None:
        super().__init__()
        self._now = clock
        self._stopped = stopped

    def fault(self) -> str | None:
        return PUMP_STALLED if _in_spell(self._stopped, self._now()) >= 0 else None

    def deliver(self, ml: float) -> None:
        if _in_spell(self._stopped, self._now()) >= 0:
            raise PumpFault(PUMP_STALLED)
        super().deliver(ml)


class Reservoir:
    """**The cage's reservoir's reading**: `empty()` in each of `stopped`'s spells (the kiosk plan's
    Task 16)."""

    def __init__(self, clock, stopped=()) -> None:
        self._now = clock
        self._stopped = stopped

    def empty(self) -> bool:
        return _in_spell(self._stopped, self._now()) >= 0


class Staffed(identity.Asserted):
    """**`identity.Asserted` playing a staff script** on the cage's clock: each action is taken the
    first time the assertion is read at or after its time (`latest`, `drank`, `camera`,
    `enrolling`), so its log row is stamped when it was taken."""

    def __init__(self, inner: identity.Identity, staff: Sequence[Staff], clock) -> None:
        super().__init__(inner, clock=clock)
        self._now = clock
        self._staff = tuple(staff)
        self._played = 0

    def _play(self) -> None:
        now = self._now()
        while self._played < len(self._staff) and self._staff[self._played].at <= now:
            action = self._staff[self._played]
            self._played += 1
            if action.what == "enrolling":
                self.enroll(True, action.by)
            elif action.what == "enrolling_ended":
                self.enroll(False, action.by)
            elif action.what == "asserted":
                self.assert_(action.animal, action.by)
            else:
                self.end(action.by)

    @property
    def enrolling(self) -> bool:
        self._play()
        return self._enrolling

    def latest(self) -> identity.Reading:
        self._play()
        return super().latest()

    def camera(self) -> identity.Reading:
        self._play()
        return super().camera()

    def drank(self, dose: int) -> identity.Drank | None:
        self._play()
        return super().drank(dose)


# --- a scripted trial ---------------------------------------------------------------------------


class Played:
    """**A trial of the fixture played whole by a script** (`run.Scripted`'s kind, for a test that
    names the answer rather than drawing it): the finger comes down on the dot as the trial starts
    (`Touched("fix")` in `await_touch`), stays through both holds (`Touching("fix")` in `hold_fix`
    and `targets`), and after the go touches `answer`'s window on the go's `at`-th frame, or
    nothing with `answer` `None`. Keyed on the fixture's own state names (`tests/fixtures/
    touch_task.py`); nothing else is ever touched, and gaze is nowhere."""

    def __init__(self, answer: str | None, at: int = 1) -> None:
        self.answer = answer
        self.at = at
        self._go = 0

    def in_window(self, window: str, frame: int, eye: str = "both") -> bool:
        return False

    def began(self, state: str, frame: int) -> None:
        if state == "go":
            self._go = frame

    def happened(self, guard, state: str, frame: int) -> bool:
        if isinstance(guard, Touched):
            if guard.window == "fix":
                return state == "await_touch"
            return (state == "go" and guard.window == self.answer
                    and frame >= self._go + self.at - 1)
        if isinstance(guard, Touching):
            return guard.window == "fix" and state in ("hold_fix", "targets")
        return False

    def signal(self, frame: int) -> str:
        return "ok"

    def display(self, visible, frame: int) -> None:
        return None


# --- the script, resolved ------------------------------------------------------------------------


def _resolved(script: Iterable, animals: frozenset[str]) -> tuple[identity.Step, ...]:
    """The script's steps in order of time, each `Unsure` made two camera steps (the module
    docstring); a step naming an animal not in the cage refused."""
    items = sorted(script, key=lambda item: item.at)
    steps: list[identity.Step] = []
    # The confident step each unsure step interrupted, so a spell inside a spell returns to it.
    interrupted: dict[int, identity.Step] = {}
    for index, item in enumerate(items):
        if isinstance(item, identity.Step):
            if item.animal is not None and item.animal not in animals:
                raise ValueError(f"the script names {item.animal!r}, who is not in the cage")
            steps.append(item)
            continue
        if not isinstance(item, Unsure):
            raise ValueError(f"a script is identity.Steps and unsure spells, not {item!r}")
        if not steps or steps[-1].seen != "confirmed":
            raise ValueError(f"an unsure spell at {item.at:g} s is of an animal at the screen, "
                             f"and nobody is confirmed before it")
        held = interrupted.get(id(steps[-1]), steps[-1])
        dip = identity.Step(item.at, "confirmed", held.animal, UNSURE_CONFIDENCE)
        interrupted[id(dip)] = held
        steps.append(dip)
        end = item.at + item.seconds
        if index + 1 == len(items) or items[index + 1].at > end:
            steps.append(identity.Step(end, "confirmed", held.animal, held.confidence))
    return tuple(steps)


def _checked_staff(staff: Iterable, animals: frozenset[str]) -> tuple[Staff, ...]:
    """The staff script in order of time, refused where `identity.Asserted` would refuse it when
    played (an assertion while not enrolling) or where it names an animal not in the cage."""
    actions = tuple(sorted(staff, key=lambda action: action.at))
    on = False
    for action in actions:
        if not isinstance(action, Staff):
            raise ValueError(f"a staff script is cage.Staff actions, not {action!r}")
        if action.what == "asserted":
            if action.animal not in animals:
                raise ValueError(f"the staff script asserts {action.animal!r}, who is not in "
                                 f"the cage")
            if not on:
                raise ValueError(f"the staff script asserts {action.animal} at {action.at:g} s, "
                                 f"while not enrolling, which identity.Asserted refuses")
        on = {"enrolling": True, "enrolling_ended": False}.get(action.what, on)
    return actions


def _present(steps: tuple[identity.Step, ...], staff: tuple[Staff, ...],
             until: float) -> list[tuple[float, float, str]]:
    """**Who is at the screen**, as spans `(start, end, animal)`, nobody's spans left out: the
    asserted animal while an assertion holds, else the camera's animal at any confidence; spans of
    one animal next to each other joined."""
    changes = sorted({step.at for step in steps} | {action.at for action in staff} | {until})
    spans: list[tuple[float, float, str]] = []
    for start, end in zip(changes, changes[1:]):
        if start >= until:
            break
        seen = [step for step in steps if step.at <= start]
        camera = seen[-1].animal if seen and seen[-1].seen == "confirmed" else None
        held = None
        for action in staff:
            if action.at > start:
                break
            if action.what == "asserted":
                held = action.animal
            elif action.what in ("assertion_ended", "enrolling_ended"):
                held = None
        animal = held if held is not None else camera
        if animal is None:
            continue
        if spans and spans[-1][2] == animal and spans[-1][1] == start:
            spans[-1] = (spans[-1][0], end, animal)
        else:
            spans.append((start, end, animal))
    return spans


def _pixel(x_deg: float, y_deg: float) -> tuple[int, int]:
    """The panel's pixel showing `(x_deg, y_deg)`, forward through `D · tan` per axis, as the
    drawer places a stimulus (`viewport`): rows run top to bottom, y is up. Never a mean ppd."""
    vp = VIEWPORT
    x_cm = vp.distance_cm * math.tan(math.radians(x_deg))
    y_cm = vp.distance_cm * math.tan(math.radians(y_deg))
    column = (x_cm + vp.ahead_cm[0]) / vp.pitch_cm[0] + vp.width_px / 2 - 0.5
    row = vp.height_px / 2 - (y_cm + vp.ahead_cm[1]) / vp.pitch_cm[1] - 0.5
    return round(column), round(row)


def _presses(spans, animals: Mapping[str, Animal], dot: tuple[int, int], held_s: float,
             target: tuple[int, int], distractor: tuple[int, int],
             rng: random.Random) -> tuple[Press, ...]:
    presses = []
    for start, end, who in spans:
        animal = animals[who]
        at = start
        while True:
            at += animal.rt_s * rng.uniform(0.5, 1.5)
            lift = at + held_s
            answer = lift + animal.rt_s * rng.uniform(0.5, 1.5)
            up = answer + PRESS_S
            if up >= end:
                break
            hit = rng.random() < animal.accuracy
            x_px, y_px = target if hit else distractor
            presses.append(Press(who, hit, touch.Touch(*dot, True, at),
                                 touch.Touch(*dot, False, lift),
                                 touch.Touch(x_px, y_px, True, answer),
                                 touch.Touch(x_px, y_px, False, up)))
            at = up
    return tuple(presses)


class Cage:
    """**A simulated cage** (the module docstring)."""

    def __init__(self, root: Path, animals: Sequence[Animal], script: Sequence,
                 drinks: Mapping[int, str | None] = MappingProxyType({}), seed: int = 0, *,
                 staff: Sequence[Staff] = (), camera_off: Sequence[tuple[float, float]] = (),
                 panel_off: Sequence[tuple[float, float]] = (),
                 identity_off: Sequence[tuple[float, float]] = (),
                 pump_off: Sequence[tuple[float, float]] = (),
                 reservoir_empty: Sequence[tuple[float, float]] = (), until: float | None = None,
                 wall_start: float = WALL) -> None:
        animals = tuple(animals)
        names = [animal.id for animal in animals]
        if not animals or len(set(names)) != len(names):
            raise ValueError(f"a cage holds at least one animal, each once, not {names!r}")
        caged = frozenset(names)
        self.animals: dict[str, Animal] = {animal.id: animal for animal in animals}
        for dose, drinker in drinks.items():
            if drinker is not None and drinker not in caged:
                raise ValueError(f"dose {dose} is drunk by {drinker!r}, who is not in the cage")

        # The script is checked before anything is written, so a refused one leaves nothing.
        self.steps = _resolved(script, caged)
        self.staff = _checked_staff(staff, caged)
        camera_stopped = _spells(camera_off, "camera")
        panel_stopped = _spells(panel_off, "panel")
        identity_gone = _spells(identity_off, "identity")
        pump_stopped = _spells(pump_off, "pump")
        reservoir_stopped = _spells(reservoir_empty, "reservoir")

        self.root = Path(root)
        self.subjects = self.root / "subjects"
        self.sessions = self.root / "sessions"
        self.subjects.mkdir(parents=True, exist_ok=True)
        self.sessions.mkdir(parents=True, exist_ok=True)
        self.tasks = FIXTURES
        self.task = TASK
        self.group = identity.Group(CAGE, GROUP, caged)

        mode = display.NoOp.at(_rig.RIG).mode()
        self.frame_period = 1000.0 / mode.refresh_mhz
        self.clock = Clock(self.frame_period, wall_start)
        self.display = Paced(mode, self.clock)
        for animal in animals:
            self._write(animal)

        self.identity = Camera(self.steps, self.clock, drinks, camera_stopped, identity_gone)
        self.asserted = Staffed(self.identity, self.staff, self.clock)

        task = _load_task(self.tasks / self.task)
        starts = {param.name: param.start for param in task.params}
        radius = starts["target_window"]
        self.windows = {"fix": (0.0, 0.0, starts["fix_window"]),
                        "target": (starts["target_x"], starts["target_y"], radius),
                        "distractor": (starts["distractor_x"], starts["target_y"], radius)}
        self.contains = touch.OnPanel(VIEWPORT, self.windows)
        self.fix_px = _pixel(0.0, 0.0)
        self.target_px = _pixel(starts["target_x"], starts["target_y"])
        self.distractor_px = _pixel(starts["distractor_x"], starts["target_y"])
        #: How long each press keeps the finger on the dot: through both holds, past the go.
        self.held_s = starts["fix_hold"] + starts["target_hold"] + HOLD_MARGIN_S

        last = max([step.at for step in self.steps] + [action.at for action in self.staff] + [0.0])
        horizon = last + HORIZON_S if until is None else until
        spans = _present(self.steps, self.staff, horizon)
        self.presses = _presses(spans, self.animals, self.fix_px, self.held_s, self.target_px,
                                self.distractor_px, random.Random(seed))
        self.touches = tuple(t for press in self.presses
                             for t in (press.start, press.lift, press.down, press.up))
        self.panel = Panel(self.touches, self.clock, panel_stopped)

        self.pump = Pump(self.clock, pump_stopped)
        self.reservoir = Reservoir(self.clock, reservoir_stopped)
        #: The cage's dose calibration record (`CALIBRATION`), which a kiosk service is given.
        self.dose_calibration = self.root / "dose_calibration.json"
        self.dose_calibration.write_text(json.dumps(CALIBRATION), encoding="utf-8")
        self.card = dio.Simulated()
        self.box = _sync.box(self.sessions, self.clock.wall)

    def _write(self, animal: Animal) -> None:
        folder = self.subjects / animal.id
        folder.mkdir(parents=True, exist_ok=True)
        if animal.bounds:
            (folder / "bounds.py").write_text(BOUNDS_SOURCE.format(animal=animal.id),
                                              encoding="utf-8")
        if animal.assignment:
            assignment.propose(self.subjects, animal.id, {"task": self.task}, STAFF,
                               clock=self.clock.wall)
            assignment.approve(self.subjects, animal.id, ACKNOWLEDGED, STAFF,
                               clock=self.clock.wall)


__all__ = ["Animal", "Cage", "Played", "Pump", "PumpFault", "Reservoir", "arrive", "leave", "swap", "unsure", "unknown", "several",
           "enrolling", "asserts", "assertion_ends", "enrolling_ends", "off"]
