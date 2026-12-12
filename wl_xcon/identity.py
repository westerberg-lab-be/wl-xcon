"""Identity: the kiosk's input of who is at the screen (the kiosk design §5.3; its plan's Task 1).

**An apparatus beside the card, the pump and the sync box**, with the same face in every form, so a
kiosk cannot tell a simulated cage from a real one (S6 §6, the rule `dio` keeps):

- `latest()`, the newest `Reading`: at most one confirmed animal with its confidence, or nobody,
  or an unknown face, or several faces; stamped `at` on the host's `CLOCK_MONOTONIC` seconds. **A
  reference to a reading already built**, never a new one per call: a kiosk reads it every frame
  of a trial (the plan's Global Constraints), and a reading is rebuilt only when what is seen
  changes;
- `drank(dose)`, who was seen drinking dose `dose` (§5.5): a `Drank`, naming nobody when nobody
  was, and `None` until the source has answered;
- `frame()`, the camera frame of the latest reading, or `None` (the session log keeps one for an
  unknown face between trials, §5.3);
- `alive()`, whether the source is answering at all (a camera that stopped is a fault, §5.6).

**The forms.**

- `Simulated` plays a script of `Step`s by an injected clock: arrivals, departures, swaps, unsure
  spells, unknown faces and several faces, each from its `at`; an unknown face carries
  `SYNTHETIC_FRAME`. Every reading is built when the script is given.
- `Keys`, the demo's form: number key `k` confirms the `k`th animal, `0` is nobody, `u` an
  unknown face, `s` several. **Only the number keys 1 to 9 reach it from the page today**:
  `pointer.Source` carries those alone (`pointer.KEYS`; the page's report, `pointer.MESSAGE`), so
  `0`, `u` and `s` reach `Keys.press` from nothing yet. Carrying them is XC-653, for the
  demo-mode kiosk (the kiosk plan's Task 13, which changes `pointer.py`); until then a test
  presses them.
- `Absent`, used when no identity source is named: **every call refuses** (`IdentityAbsent`).
  It never answers "nobody", which would read as an empty cage: a kiosk with no camera would sit
  idle saying so while an animal stood at the screen, and nothing would say why.
- `Hardware`, `wl-touchtrain`'s camera stream, is not built: it refuses (`NotBuilt`), naming the
  note it waits for (`HARDWARE_WAITS_FOR`).

**Two sources of a confirmation (D17).** `Asserted` wraps any form: during enrollment a staff
member may assert who is at the screen on the tablet console, and while the assertion holds
`latest()` is the staff's reading (`source` `"staff_asserted"`, `by` who asserted it) and the
camera's answers are still read, through `camera()`, but do not override it. An assertion is
refused unless enrollment is on; it ends when its staff member ends it or when enrollment ends
(§5.3, the designer's call), each change a row of `Asserted.log`. A session's end and a restart end
it too (the plan's Call 9): `Asserted` is built per session and holds nothing on disk.

**`confirmed`** is the one rule for which readings name an animal: a confirmed reading at or above
the threshold, or a staff assertion whatever its confidence. **`Group`** is the cage and group a
kiosk session serves (D19); its roster, when not empty, narrows who may work (§5.8).

**No timing claim** (CLAUDE.md): the threshold is a console setting whose default is an engineering
default until the camera is measured (the plan's Call 8); nothing here measures a camera.

Standard library only. `pointer` is named for its type alone, never imported to run.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Protocol

from wl_xcon.actor import Actor
from wl_xcon.animals import is_id

if TYPE_CHECKING:
    from wl_xcon.pointer import Source

#: **What a reading saw**: exactly one animal confirmed; nobody in view; a face the group's
#: enrollment does not know; or more than one face.
SEEN = ("confirmed", "nobody", "unknown", "several")
#: **Who said so**: the camera, or a staff member asserting it during enrollment (D17).
SOURCES = ("camera", "staff_asserted")
#: **The frame an unknown face carries in a simulated cage and a demo**: a 16-by-16 mid-gray
#: binary PGM image, fixed, so a test can see that the frame reached the session log, and a
#: reader of that log opens an image, not bytes standing for one.
SYNTHETIC_FRAME = b"P5 16 16 255\n" + bytes([128]) * 256
#: **What `Hardware` waits for**, as a person can look it up.
HARDWARE_WAITS_FOR = "wl-touchtrain's interface note, identity-sample format (its spec §14)"
#: **The demo's keys** (`Keys`) for the three readings that name no animal.
KEY_NOBODY = "0"
KEY_UNKNOWN = "u"
KEY_SEVERAL = "s"
#: How many animals the demo's number keys can name: 1 to 9, the pointer's own keys.
KEYS_ANIMALS = 9


class IdentityAbsent(RuntimeError):
    """No identity source is named, so nobody can be said to be at the screen, or not."""


class NotBuilt(RuntimeError):
    """A form of identity that is not built yet. The message names what it waits for."""


class Refused(Exception):
    """A staff action on identity that cannot be taken now. The message is a sentence."""


def _reading_refused(seen: str, animal: str | None, confidence: float | None) -> str | None:
    """Why a reading's `seen`, `animal` and `confidence` cannot stand together, or `None`."""
    if seen not in SEEN:
        return f"what a reading saw is one of {SEEN}, not {seen!r}"
    if seen == "confirmed":
        if not isinstance(animal, str) or not is_id(animal):
            return ("a confirmed reading names an animal by its ID (1 to 8 lowercase letters or "
                    "digits)")
    elif animal is not None:
        return f"a reading of {seen!r} names no animal"
    if confidence is not None and not 0.0 <= confidence <= 1.0:
        return f"a confidence is 0 to 1, not {confidence!r}"
    return None


@dataclass(frozen=True, slots=True)
class Reading:
    """**Who is at the screen**, as one source said at `at` (host `CLOCK_MONOTONIC` seconds).

    `seen` is one of `SEEN`; `animal` is the confirmed animal's ID, else `None`; `confidence` the
    camera's, 0 to 1, for a confirmed reading, else `None` (a staff assertion has none); `source`
    one of `SOURCES`; `by` who asserted it, for a staff assertion, else `None`."""

    seen: str
    animal: str | None
    confidence: float | None
    at: float
    source: str
    by: Actor | None

    def __post_init__(self) -> None:
        why = _reading_refused(self.seen, self.animal, self.confidence)
        if why is None and self.source not in SOURCES:
            why = f"a reading's source is one of {SOURCES}, not {self.source!r}"
        if why is None and (self.source == "staff_asserted") != (self.by is not None):
            why = ("a staff assertion names who asserted it, and only a staff assertion names "
                   "anyone")
        if why is not None:
            raise ValueError(why)


@dataclass(frozen=True, slots=True)
class Drank:
    """**Who was seen drinking dose `dose`** (§5.5): `animal` its ID, or `None` for nobody;
    `source` and `by` as a `Reading`'s."""

    dose: int
    animal: str | None
    source: str
    by: Actor | None

    def __post_init__(self) -> None:
        if self.source not in SOURCES:
            raise ValueError(f"a drinker's source is one of {SOURCES}, not {self.source!r}")
        if self.animal is not None and not is_id(self.animal):
            raise ValueError("a drinker is named by an animal ID (1 to 8 lowercase letters or "
                             "digits)")


class Identity(Protocol):
    """What a kiosk needs from identity, and nothing more (the module docstring)."""

    def latest(self) -> Reading:
        """The newest reading: a reference to one already built, allocating nothing."""

    def drank(self, dose: int) -> Drank | None:
        """Who was seen drinking dose `dose`, or `None` until the source answers."""

    def frame(self) -> bytes | None:
        """The camera frame of the latest reading, or `None`."""

    def alive(self) -> bool:
        """Whether the source is answering."""


@dataclass(frozen=True, slots=True)
class Step:
    """**One line of a simulated cage's script**: from `at` (the clock's seconds) the camera sees
    `seen`, naming `animal` with `confidence` when it is confirmed. A confirmed step below the
    kiosk's threshold is an unsure spell (`confirmed` decides, not the step)."""

    at: float
    seen: str
    animal: str | None = None
    confidence: float = 1.0

    def __post_init__(self) -> None:
        why = _reading_refused(self.seen, self.animal, self.confidence)
        if why is not None:
            raise ValueError(why)

    def reading(self) -> Reading:
        """The camera's reading this step makes; a confidence only where an animal is confirmed."""
        confidence = self.confidence if self.seen == "confirmed" else None
        return Reading(self.seen, self.animal, confidence, self.at, "camera", None)


#: A simulated camera's drinkers by default: none known, so every `drank` is unanswered.
_NO_DRINKS: Mapping[int, str | None] = MappingProxyType({})


class Simulated:
    """**A camera that plays a script** (the module docstring): `latest()` is the reading of the
    last step whose `at` the clock has reached, and nobody before the first; `frame()` is
    `SYNTHETIC_FRAME` while an unknown face is seen; `drank(dose)` answers from `drinks` (dose to
    the animal seen drinking it, `None` for nobody) and is unanswered for a dose not in it.

    The steps must be in order of `at`. Every reading is built here, so a read only moves an index
    forward. The clock is the host's in a kiosk and a test's own in a test."""

    def __init__(self, script: Sequence[Step], clock: Callable[[], float],
                 drinks: Mapping[int, str | None] = _NO_DRINKS) -> None:
        steps = tuple(script)
        for earlier, later in zip(steps, steps[1:]):
            if later.at < earlier.at:
                raise ValueError(f"a script's steps are in order of their times; the step at "
                                 f"{later.at:g} s comes after the one at {earlier.at:g} s")
        self._clock = clock
        self._ats = tuple(step.at for step in steps)
        self._readings = tuple(step.reading() for step in steps)
        self._next = 0
        self._count = len(steps)
        self._reading = Reading("nobody", None, None, clock(), "camera", None)
        self._drinks = {dose: Drank(dose, animal, "camera", None)
                        for dose, animal in drinks.items()}

    def latest(self) -> Reading:
        now = self._clock()
        while self._next < self._count and self._ats[self._next] <= now:
            self._reading = self._readings[self._next]
            self._next += 1
        return self._reading

    def drank(self, dose: int) -> Drank | None:
        return self._drinks.get(dose)

    def frame(self) -> bytes | None:
        return SYNTHETIC_FRAME if self.latest().seen == "unknown" else None

    def alive(self) -> bool:
        return True


class Keys:
    """**The demo's identity: the keys say who is at the screen** (the module docstring).

    `latest()` reads the pointer's number keys (`Source.went_down`, which the demo's world updates
    each frame as it polls the source) and acts on a key that went down since the last read, the
    highest if several did; a key past the animals changes nothing. `press(key)` is the one place a
    key takes effect, the number keys' reading and `0`, `u` and `s` alike. A reading is built only
    when a key changes it, stamped by `clock`, the host's monotonic clock by default; the keys
    stand in for the camera, so its source is `"camera"`, a confirmation's confidence 1.0."""

    def __init__(self, source: "Source", animals: tuple[str, ...], *,
                 clock: Callable[[], float] = time.monotonic) -> None:
        animals = tuple(animals)
        if not 1 <= len(animals) <= KEYS_ANIMALS:
            raise ValueError(f"the demo's number keys name 1 to {KEYS_ANIMALS} animals, "
                             f"not {len(animals)}")
        if len(set(animals)) != len(animals) or not all(is_id(animal) for animal in animals):
            raise ValueError("the demo's animals are distinct animal IDs")
        self._source = source
        self._animals = animals
        self._clock = clock
        #: The number keys whose `went_down` the last read saw, bit `k - 1` for key `k`: a key is
        #: acted on once per press however often `latest()` is called in a frame.
        self._down = 0
        self._reading = Reading("nobody", None, None, clock(), "camera", None)

    def press(self, key: str) -> None:
        """Key `key` pressed: `"1"` to `"9"` an animal, `KEY_NOBODY`, `KEY_UNKNOWN` or
        `KEY_SEVERAL`. Anything else is refused."""
        if key in (KEY_NOBODY, KEY_UNKNOWN, KEY_SEVERAL):
            seen = _NAMED[key]
            animal = None
            confidence = None
        elif len(key) == 1 and "1" <= key <= "9":
            number = int(key)
            if number > len(self._animals):
                return
            seen = "confirmed"
            animal = self._animals[number - 1]
            confidence = 1.0
        else:
            raise ValueError(f"the demo's identity keys are 0 to 9, u and s, not {key!r}")
        current = self._reading
        if current.seen != seen or current.animal != animal:
            self._reading = Reading(seen, animal, confidence, self._clock(), "camera", None)

    def latest(self) -> Reading:
        source = self._source
        down = 0
        chosen = 0
        key = 1
        while key <= KEYS_ANIMALS:
            if source.went_down(key):
                bit = 1 << (key - 1)
                down |= bit
                if not self._down & bit:
                    chosen = key
            key += 1
        self._down = down
        if chosen:
            self.press(_DIGITS[chosen])
        return self._reading

    def drank(self, dose: int) -> Drank | None:
        """Whoever the keys say is at the screen when asked: a demo has no camera on the spout."""
        return Drank(dose, self._reading.animal, "camera", None)

    def frame(self) -> bytes | None:
        return SYNTHETIC_FRAME if self._reading.seen == "unknown" else None

    def alive(self) -> bool:
        return True


#: The readings the three named keys make.
_NAMED = {KEY_NOBODY: "nobody", KEY_UNKNOWN: "unknown", KEY_SEVERAL: "several"}
#: The number keys as `Keys.press` takes them, built once so a frame builds no string.
_DIGITS = tuple(str(key) for key in range(KEYS_ANIMALS + 1))


class Absent:
    """**No identity source is named. Refuses, rather than quietly answering "nobody".**

    `dio.Absent`'s argument at the kiosk: an absent camera answering "nobody" would read as an
    empty cage, so a kiosk would sit idle while an animal stood at the screen, its staff told the
    cage is quiet. Refusing at the first read says what is missing."""

    def _refuse(self) -> IdentityAbsent:
        return IdentityAbsent("no identity source is named, so who is at the screen is not known; "
                              "name a camera, or use identity.Simulated for a dry run")

    def latest(self) -> Reading:
        raise self._refuse()

    def drank(self, dose: int) -> Drank | None:
        raise self._refuse()

    def frame(self) -> bytes | None:
        raise self._refuse()

    def alive(self) -> bool:
        raise self._refuse()


class Hardware:
    """**`wl-touchtrain`'s camera stream, not built.** It refuses, naming what it waits for
    (`HARDWARE_WAITS_FOR`), whatever it is given, so nothing configures a camera that reads
    nothing."""

    def __init__(self, *_: object, **__: object) -> None:
        raise NotBuilt(f"identity.Hardware is not built: it waits for {HARDWARE_WAITS_FOR}")


@dataclass(frozen=True, slots=True)
class Change:
    """**One row of `Asserted.log`**: `what` changed (`"enrolling"`, `"enrolling_ended"`,
    `"asserted"`, `"assertion_ended"`), the asserted animal where one is concerned, who did it,
    and when, on `Asserted`'s clock."""

    what: str
    animal: str | None
    by: Actor
    at: float


class Asserted:
    """**A staff member's assertion over a camera** (D17; the module docstring).

    `enroll(on, by)` turns enrollment on or off; `assert_(animal, by)` asserts who is at the screen,
    refused unless enrolling, replacing any assertion already held; `end(by)` ends the assertion,
    and changes nothing when none holds. While an assertion holds, `latest()` is its reading and
    `drank` names its animal, with who asserted it; `camera()` is always the inner source's reading,
    which a kiosk logs. Each change is a `Change` in `log`, stamped by `clock`, the host's
    monotonic clock by default."""

    def __init__(self, inner: Identity, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._inner = inner
        self._clock = clock
        self._enrolling = False
        self._asserted: Reading | None = None
        self.log: list[Change] = []

    @property
    def enrolling(self) -> bool:
        return self._enrolling

    def enroll(self, on: bool, by: Actor) -> None:
        if on == self._enrolling:
            return
        if not on:
            self._end(by)
        self._enrolling = on
        self.log.append(Change("enrolling" if on else "enrolling_ended", None, by, self._clock()))

    def assert_(self, animal: str, by: Actor) -> None:
        if not self._enrolling:
            raise Refused(f"{animal} cannot be asserted at the screen: a staff assertion is taken "
                          f"only while the session is enrolling")
        at = self._clock()
        self._asserted = Reading("confirmed", animal, None, at, "staff_asserted", by)
        self.log.append(Change("asserted", animal, by, at))

    def end(self, by: Actor) -> None:
        self._end(by)

    def _end(self, by: Actor) -> None:
        held = self._asserted
        if held is None:
            return
        self._asserted = None
        self.log.append(Change("assertion_ended", held.animal, by, self._clock()))

    def latest(self) -> Reading:
        held = self._asserted
        return held if held is not None else self._inner.latest()

    def camera(self) -> Reading:
        """The camera's reading, whatever is asserted."""
        return self._inner.latest()

    def drank(self, dose: int) -> Drank | None:
        """The asserted animal while an assertion holds, as it stands when asked; else the
        camera's answer."""
        held = self._asserted
        if held is not None:
            return Drank(dose, held.animal, "staff_asserted", held.by)
        return self._inner.drank(dose)

    def frame(self) -> bytes | None:
        return self._inner.frame()

    def alive(self) -> bool:
        return self._inner.alive()


@dataclass(frozen=True, slots=True)
class Group:
    """**The cage and group a kiosk session serves** (D19): the face model in use is the group's
    enrollment, and "any recognized face" is any of `enrolled`. `roster`, the console's
    restriction to named animals (§5.8), narrows who may work when it is not empty."""

    cage: str
    group: str
    enrolled: frozenset[str]
    roster: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        for name, members in (("enrolled", self.enrolled), ("roster", self.roster)):
            if not isinstance(members, frozenset) or not all(
                    isinstance(animal, str) and is_id(animal) for animal in members):
                raise ValueError(f"a group's {name} animals are a frozenset of animal IDs")

    def may_work(self, animal: str) -> bool:
        """Whether `animal` is enrolled in the group and, when the roster names anyone, on it."""
        return animal in self.enrolled and (not self.roster or animal in self.roster)


def confirmed(reading: Reading, threshold: float) -> str | None:
    """**The animal `reading` confirms at `threshold`, or `None`**: a confirmed reading whose
    confidence is at least the threshold, or a staff assertion, which has no confidence and needs
    none. Nobody, an unknown face and several faces confirm no one."""
    if reading.seen != "confirmed":
        return None
    if reading.source == "staff_asserted":
        return reading.animal
    confidence = reading.confidence
    if confidence is not None and confidence >= threshold:
        return reading.animal
    return None
