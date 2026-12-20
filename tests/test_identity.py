"""Identity, the kiosk's input of who is at the screen (the kiosk design §5.3; its plan's Task 1).

An apparatus beside the card, the pump and the sync box, in the same three forms: `Simulated`
plays a script, `Absent` refuses and never answers "nobody", and `Hardware` refuses naming what it
waits for. Two more stand on them: `Asserted`, a staff member's assertion during enrollment
overriding the camera (D17), and `Keys`, the demo's number keys choosing the animal. `Group` is
the cage and group a kiosk session serves (D19), narrowed by the console's roster; `confirmed`
is the one rule for which readings name an animal.
"""

import tracemalloc

import pytest

from wl_xcon import identity, pointer
from wl_xcon.actor import Box
from wl_xcon.identity import (
    SYNTHETIC_FRAME,
    Absent,
    Asserted,
    Drank,
    Group,
    Hardware,
    IdentityAbsent,
    Keys,
    NotBuilt,
    Reading,
    Refused,
    Simulated,
    Step,
    confirmed,
)

STAFF = Box("tech")


class _Clock:
    """A host clock a test sets by hand."""

    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def _camera(animal: str = "ab01", confidence: float = 0.97) -> tuple[Simulated, _Clock]:
    clock = _Clock(10.0)
    return Simulated([Step(5.0, "confirmed", animal, confidence)], clock), clock


def test_simulated_plays_its_script_by_the_clock():
    """Arrive, leave, swap, unsure, unknown, several: each reading from its own `at`, none before;
    before the first step nobody is in view. An unknown face carries the fixed synthetic frame, and
    nothing else does; a dose's drinker is the script's, `None` for a dose it has no answer for."""
    clock = _Clock(0.0)
    script = [
        Step(10.0, "confirmed", "ab01", 0.97),  # arrive
        Step(12.0, "nobody"),  # leave
        Step(13.0, "confirmed", "ab01"),
        Step(14.0, "confirmed", "cd02", 0.95),  # swap
        Step(15.0, "confirmed", "cd02", 0.60),  # unsure
        Step(16.0, "unknown"),
        Step(17.0, "several"),
    ]
    sim = Simulated(script, clock, drinks={3: "ab01", 4: None})

    first = sim.latest()
    assert (first.seen, first.animal, first.source) == ("nobody", None, "camera")
    assert sim.alive()

    expected = [
        ("confirmed", "ab01", 0.97),
        ("nobody", None, None),
        ("confirmed", "ab01", 1.0),
        ("confirmed", "cd02", 0.95),
        ("confirmed", "cd02", 0.60),
        ("unknown", None, None),
        ("several", None, None),
    ]
    previous = first
    for step, (seen, animal, confidence) in zip(script, expected):
        clock.t = step.at - 0.001
        assert sim.latest() is previous, step
        clock.t = step.at
        reading = sim.latest()
        assert (reading.seen, reading.animal, reading.confidence) == (seen, animal, confidence)
        assert (reading.at, reading.source, reading.by) == (step.at, "camera", None)
        assert sim.frame() == (SYNTHETIC_FRAME if seen == "unknown" else None)
        previous = reading

    assert sim.drank(3) == Drank(3, "ab01", "camera", None)
    assert sim.drank(4) == Drank(4, None, "camera", None)
    assert sim.drank(5) is None


def test_a_script_out_of_order_is_refused():
    with pytest.raises(ValueError, match="in order"):
        Simulated([Step(2.0, "nobody"), Step(1.0, "unknown")], _Clock())


def test_a_reading_is_one_of_its_four_kinds_and_two_sources():
    with pytest.raises(ValueError, match="names an animal"):
        Step(1.0, "confirmed")
    with pytest.raises(ValueError, match="names no animal"):
        Step(1.0, "nobody", "ab01")
    with pytest.raises(ValueError, match="one of"):
        Step(1.0, "maybe")
    with pytest.raises(ValueError, match="who asserted"):
        Reading("confirmed", "ab01", None, 1.0, "staff_asserted", None)
    with pytest.raises(ValueError, match="source"):
        Reading("confirmed", "ab01", 1.0, 1.0, "guess", None)


def test_absent_refuses_and_never_answers_nobody():
    absent = Absent()
    for call in (absent.latest, lambda: absent.drank(1), absent.frame, absent.alive):
        with pytest.raises(IdentityAbsent, match="no identity source is named"):
            call()


def test_hardware_names_what_it_waits_for():
    with pytest.raises(NotBuilt, match=r"wl-touchtrain's interface note, identity-sample format "
                                        r"\(its spec §14\)"):
        Hardware()
    with pytest.raises(NotBuilt):
        Hardware("/dev/video0", rate=10)


def test_confirmed_needs_the_threshold():
    def camera(seen, animal=None, confidence=None):
        return Reading(seen, animal, confidence, 1.0, "camera", None)

    assert confirmed(camera("confirmed", "ab01", 0.89), 0.90) is None
    assert confirmed(camera("confirmed", "ab01", 0.90), 0.90) == "ab01"
    assert confirmed(camera("confirmed", "ab01", 0.99), 0.90) == "ab01"
    assert confirmed(camera("unknown"), 0.90) is None
    assert confirmed(camera("several"), 0.90) is None
    assert confirmed(camera("nobody"), 0.90) is None
    staff = Reading("confirmed", "ab01", None, 1.0, "staff_asserted", STAFF)
    assert confirmed(staff, 0.90) == "ab01"


def test_a_staff_assertion_overrides_the_camera_and_logs_it():
    """While it holds, `latest()` is the staff's reading, naming who asserted it, and the camera's
    answers are still read through `camera()`; the assertion and its end are logged with who and
    when; a dose's drinker is the asserted animal while it holds."""
    sim, clock = _camera("ab01")
    asserted = Asserted(sim, clock=clock)
    asserted.enroll(True, STAFF)
    clock.t = 11.0
    asserted.assert_("cd02", STAFF)

    reading = asserted.latest()
    assert (reading.seen, reading.animal, reading.source, reading.by) == (
        "confirmed", "cd02", "staff_asserted", STAFF)
    assert reading.at == 11.0
    assert confirmed(reading, 0.90) == "cd02"
    camera = asserted.camera()
    assert (camera.animal, camera.source) == ("ab01", "camera")
    assert camera is sim.latest()
    assert asserted.drank(7) == Drank(7, "cd02", "staff_asserted", STAFF)
    assert asserted.alive()

    clock.t = 12.0
    asserted.end(STAFF)
    assert asserted.latest() is sim.latest()
    assert [(c.what, c.animal, c.by, c.at) for c in asserted.log] == [
        ("enrolling", None, STAFF, 10.0),
        ("asserted", "cd02", STAFF, 11.0),
        ("assertion_ended", "cd02", STAFF, 12.0),
    ]


def test_an_assertion_needs_enrollment():
    sim, clock = _camera()
    asserted = Asserted(sim, clock=clock)
    with pytest.raises(Refused, match="enroll"):
        asserted.assert_("cd02", STAFF)
    assert asserted.latest() is sim.latest()
    assert asserted.log == []


def test_ending_enrollment_ends_the_assertion():
    sim, clock = _camera()
    asserted = Asserted(sim, clock=clock)
    asserted.enroll(True, STAFF)
    asserted.assert_("cd02", STAFF)
    assert asserted.latest().source == "staff_asserted"

    asserted.enroll(False, STAFF)
    assert asserted.latest() is sim.latest()
    assert [c.what for c in asserted.log] == [
        "enrolling", "asserted", "assertion_ended", "enrolling_ended"]
    with pytest.raises(Refused):
        asserted.assert_("cd02", STAFF)


def test_the_roster_narrows_the_group():
    enrolled = frozenset({"ab01", "cd02"})
    group = Group("cage7", "pair1", enrolled)
    assert group.may_work("ab01") and group.may_work("cd02")
    assert not group.may_work("ef03")

    narrowed = Group("cage7", "pair1", enrolled, frozenset({"ab01"}))
    assert narrowed.may_work("ab01")
    assert not narrowed.may_work("cd02")
    assert not narrowed.may_work("ef03")


class _Page:
    """A page sending pointer reports, one waiting at a time, as `pointer.Source` receives them."""

    def __init__(self) -> None:
        self.waiting: list[bytes] = []
        self.seq = 0
        self.presses = [0] * pointer.KEYS

    def tap(self, key: int) -> None:
        """Key `key` pressed and released between two reports: counted, not held."""
        self.presses[key - 1] += 1
        self.seq += 1
        self.waiting.append(pointer.pack(self.seq, 0.0, 0.0, over=True, b=False, button=False,
                                         held=0, presses=self.presses))

    def receive(self, buffer: bytearray) -> int:
        if not self.waiting:
            return -1
        message = self.waiting.pop(0)
        buffer[:len(message)] = message
        return len(message)


def test_keys_choose_the_confirmed_animal():
    """Number key `k` confirms the `k`th animal, through the pointer's own keys; `0` is nobody,
    `u` an unknown face (with the synthetic frame), `s` several; a key past the animals changes
    nothing. A reading is rebuilt only when what the keys say changes."""
    page = _Page()
    source = pointer.Source(page.receive, seed=1, noise_deg=0.0)
    clock = _Clock(1.0)
    keys = Keys(source, ("ab01", "cd02"), clock=clock)
    assert keys.latest().seen == "nobody"

    def frame(at: float) -> Reading:
        clock.t = at
        source.poll(at)
        return keys.latest()

    frame(0.0)  # the source's first poll rebases its key counts
    page.tap(2)
    reading = frame(2.0)
    assert (reading.seen, reading.animal, reading.confidence, reading.at, reading.source) == (
        "confirmed", "cd02", 1.0, 2.0, "camera")
    assert keys.latest() is reading
    assert frame(2.1) is reading  # no edge, no new reading

    page.tap(1)
    assert frame(3.0).animal == "ab01"
    keys.press("0")
    # Key 1's edge still stands this frame; it was taken once, and is not taken again.
    assert (keys.latest().seen, keys.latest().animal) == ("nobody", None)
    page.tap(3)
    assert frame(4.0).seen == "nobody"

    clock.t = 5.0
    keys.press("u")
    assert keys.latest().seen == "unknown" and keys.frame() == SYNTHETIC_FRAME
    keys.press("s")
    assert keys.latest().seen == "several" and keys.frame() is None
    keys.press("2")
    assert keys.latest().animal == "cd02"
    assert keys.drank(9) == Drank(9, "cd02", "camera", None)
    with pytest.raises(ValueError, match="key"):
        keys.press("x")
    with pytest.raises(ValueError, match="1 to 9"):
        Keys(source, tuple(f"a{n}" for n in range(10)))


def _growth(before, after) -> list:
    return [stat for stat in after.compare_to(before, "filename")
            if stat.size_diff > 0 and stat.traceback[0].filename == identity.__file__]


def test_latest_allocates_nothing():
    """10,000 reads of each form's `latest()`, its reading unchanged, grow nothing `identity.py`
    allocates: a reference to a reading built once, never a new one per read."""
    sim = Simulated([Step(1.0, "confirmed", "ab01", 0.97), Step(2.0, "unknown")], _Clock(1.5))
    asserted = Asserted(sim, clock=_Clock(1.5))
    asserted.enroll(True, STAFF)
    asserted.assert_("cd02", STAFF)
    page = _Page()
    keys = Keys(pointer.Source(page.receive, seed=1, noise_deg=0.0), ("ab01",), clock=_Clock(1.5))
    for read in (sim.latest, asserted.latest, asserted.camera, keys.latest):
        read()
        tracemalloc.start()
        try:
            read()
            before = tracemalloc.take_snapshot()
            first = read()
            for _ in range(10_000):
                assert read() is first
            after = tracemalloc.take_snapshot()
        finally:
            tracemalloc.stop()
        assert _growth(before, after) == [], read
