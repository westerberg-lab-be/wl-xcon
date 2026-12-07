"""**Binding a trial to one animal, and who is at the kiosk during it** (the kiosk plan's Task 10; the
design §5.3 and §5.9's item 10, approved as written by the PI in the UI on 2026-12-06 -- staff-asserted
identity gates trials and credits doses, recorded `staff_asserted` with who asserted it -- and item
11, `kiosk.bind` and `kiosk.Kiosk.charge` joining the welfare list):

- **A trial starts only when exactly one animal is confirmed** (`kiosk.bind`): by the camera at the
  threshold or by a staff assertion, an animal of the group, on the roster when there is one, with a
  lane that is running. Nobody, an unknown face, several faces or a confidence below the threshold
  start nothing: no trial, no reward, the card silent.
- **Who is at the kiosk during the trial** (`kiosk.Watch`, the lane's per-frame hook): another
  animal confirmed ends it `animal_changed`, unpaid and counted for neither; nobody for longer than
  the grace ends it `left`; unsure is ignored; a finger down on the panel during the grace keeps it.
- **An unknown face between trials** starts nothing and is a row with a camera frame, the frames
  bounded per session.
- **A reward is charged only to the bound lane** (`Kiosk.charge`), at the pump's calibrated volume
  of a dose (the plan's Task 11; `tests/test_kiosk_doses.py` has the doses themselves).
- **A staff assertion gates trials**, each line saying `staff_asserted` and who asserted it, while
  the camera's answers are logged and override nothing; one left on while the camera confirms
  another animal is warned, naming both, once each (Review Focus 4), and it ends with the session.
- **A lane switches only at a boundary**, and a kiosk serving trials runs them back to back, never
  waiting on a console between them (XC-637).

On the simulated cage (`tests/_cage.py`), whose clock moves only on a refresh, an idle or
`clock.advance`: never on the host's.
"""

from __future__ import annotations

import json
import tracemalloc

import pytest

import _cage
import _rig
from test_kiosk_lanes import _rows, _warnings
from test_kiosk_open import FIRST, _block, _kiosk_open, _log, _service
from test_service import BY, _step
from wl_xcon import actor as actors
from wl_xcon import display, identity, kiosk, link, touch
from wl_xcon.run import Interrupted
from wl_xcon.service import HOUSEKEEPING_S
from wl_xcon.task import Outcome

#: The animals of every cage here, each missing the target unless a test says otherwise (a reward
#: is refused until the plan's Task 11), and slow enough that it touches only when a test means it.
ANIMALS = ("ab01", "cd02")


def _cage_of(tmp_path, script, animals=None, *, staff=(), touches=None):
    cage = _cage.Cage(tmp_path, animals or [_cage.Animal(animal, accuracy=0.0, rt_s=100.0)
                                            for animal in ANIMALS], script, staff=staff)
    if touches is not None:
        # The panel playing `touches` alone, whoever is at the screen.
        cage.panel = _cage.Panel(touches, cage.clock, ())
    return cage


def _kiosk(cage, *, asserted: bool = False, **block):
    """A kiosk opened on `cage`, its block's fields as `block` overrides them; with `asserted`, its
    identity the cage's staff source over its camera (`identity.Asserted`)."""
    service = _service(cage)
    if asserted:
        service.identity = cage.asserted
    _step(service, _kiosk_open(kiosk=_block(**block)))
    assert service.kiosk is not None
    return service


def _lanes(service, cage, *animals):
    """`animals`' lanes opened now, by hand, with nobody at the screen binding a trial."""
    for animal in animals:
        assert service.kiosk.open_lane(animal, cage.clock.wall()) is not None
    return [service.kiosk.lanes[animal] for animal in animals]


def _until(service, cage, seconds: float) -> None:
    """Boundaries, each with its trial, until the cage's clock reaches `seconds`."""
    while cage.clock() < seconds:
        service.kiosk.step()


def _jump(cage, seconds: float) -> None:
    """The cage's clock moved on to `seconds` with no boundary between: the next boundary is the
    first to see what the script holds from then."""
    cage.clock.advance(max(0.0, seconds - cage.clock()))


def _lines(lane) -> list[dict]:
    path = lane.session.directory / "trials.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _starts(lane) -> list[dict]:
    path = lane.session.directory / "trial_starts.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _unpaid(cage, service) -> None:
    assert cage.pump.delivered == []
    for lane in service.kiosk.lanes.values():
        assert lane.session.welfare.commanded == 0.0 and lane.session.welfare.deliveries == 0


def _deadline(cage, animal: str, seconds: float) -> None:
    """`animal`'s assignment with its wait for a touch on the dot (`fix_acquisition`) and its
    response deadline both `seconds`, approved as the cage's are: a trial nobody touches ends
    `no_fixation` that long after it starts (the fixture's held-dot trial, the kiosk plan's Task
    13b)."""
    from wl_xcon import assignment

    assignment.propose(cage.subjects, animal,
                       {"values": {"response_deadline": seconds, "fix_acquisition": seconds}},
                       _cage.STAFF, clock=cage.clock.wall)
    assignment.approve(cage.subjects, animal, _cage.ACKNOWLEDGED, _cage.STAFF,
                       clock=cage.clock.wall)


STAFF = actors.to_map(_cage.STAFF)


# --- starting a trial -------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["nobody", "unknown", "several", "below the threshold"])
def test_no_trial_without_exactly_one_confirmed_animal(tmp_path, kind):
    """With both lanes open and running, a camera seeing nobody, an unknown face, several faces, or
    ab01 below the confirmation threshold binds no trial: none starts, no reward is commanded and
    the card is silent, boundary after boundary -- though ab01, at the screen below the threshold,
    touches the target."""
    step = {"nobody": _cage.leave(5.0), "unknown": _cage.unknown(5.0),
            "several": _cage.several(5.0),
            "below the threshold": identity.Step(5.0, "confirmed", "ab01", 0.89)}[kind]
    cage = _cage_of(tmp_path, [step], [_cage.Animal("ab01", accuracy=1.0, rt_s=0.2),
                                       _cage.Animal("cd02", accuracy=1.0, rt_s=0.2)])
    service = _kiosk(cage)
    a, b = _lanes(service, cage, "ab01", "cd02")
    codes = list(cage.card.codes)

    _until(service, cage, 8.0)

    assert _starts(a) == _starts(b) == [] and (a.count, b.count) == (0, 0)
    assert cage.card.codes == codes
    _unpaid(cage, service)
    if kind == "below the threshold":
        assert any(press.animal == "ab01" and press.down.at < 8.0 for press in cage.presses)
        assert kiosk.bind(cage.identity.latest(), service.kiosk) is None
        made = identity.Reading("confirmed", "ab01", 0.90, 0.0, "camera", None)
        assert kiosk.bind(made, service.kiosk) == kiosk.Binding("ab01", "camera", None)


def test_the_roster_refuses_an_animal_outside_it(tmp_path):
    """A kiosk restricted to ab01: cd02's arrivals are logged, and it gets no lane and no trial, a
    `lane_refused` row and one warning naming the roster; ab01 works. And `bind` holds the roster
    itself: an animal taken off it binds no trial, its lane open or not."""
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "cd02"), _cage.swap(10.0, "ab01"),
                               _cage.swap(15.0, "cd02")])
    service = _kiosk(cage, roster=("ab01",))

    _until(service, cage, 20.0)

    assert list(service.kiosk.lanes) == ["ab01"]
    assert len(_rows(cage, "seen", "cd02")) == 2
    (row,) = _rows(cage, "lane_refused", "cd02")
    assert "roster" in row["why"] and "ab01" in row["why"], row
    assert len(_warnings(service, "cd02")) == 1
    assert not (cage.sessions / FIRST / "cd02").exists()
    assert len(_starts(service.kiosk.lanes["ab01"])) >= 1

    reading = identity.Reading("confirmed", "ab01", 1.0, 0.0, "camera", None)
    assert kiosk.bind(reading, service.kiosk) == kiosk.Binding("ab01", "camera", None)
    group = service.kiosk.group
    service.kiosk.group = identity.Group(group.cage, group.group, group.enrolled,
                                         frozenset({"cd02"}))
    assert kiosk.bind(reading, service.kiosk) is None


@pytest.mark.parametrize("state", [kiosk.PAUSED, kiosk.STOPPED])
def test_a_lane_not_running_binds_no_trial(tmp_path, state):
    """ab01 at the screen, its lane paused or stopped: `bind` binds nothing, so the kiosk is not
    ready for a trial and its service waits for a console as an idle one does; no trial starts.
    Running again, it binds."""
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01")])
    service = _kiosk(cage)
    (a,) = _lanes(service, cage, "ab01")
    _jump(cage, 5.0)
    reading = cage.identity.latest()
    assert kiosk.bind(reading, service.kiosk) == kiosk.Binding("ab01", "camera", None)
    assert service.kiosk.ready() is True

    a.state = state

    assert kiosk.bind(reading, service.kiosk) is None
    assert service.kiosk.ready() is False
    _until(service, cage, 6.0)
    assert _starts(a) == []

    a.state = kiosk.RUNNING

    assert service.kiosk.ready() is True


def test_a_lane_with_no_world_is_refused_never_played_by_the_simulated_animal(tmp_path):
    """A lane plays the kiosk's touch panel, whose world is not built (XC-640): a lane whose
    session was built with no world of its own is refused, saying so, rather than played by the
    simulated animal a session falls back on."""
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01")])
    service = _kiosk(cage)
    parts = service.kiosk.parts

    def session(*args, **kwargs):
        built = parts.session(*args, **kwargs)
        built.world = None
        return built

    import dataclasses

    service.kiosk.lanes_from(dataclasses.replace(parts, session=session))

    _until(service, cage, 6.0)

    assert service.kiosk.lanes == {}
    (row,) = _rows(cage, "lane_refused", "ab01")
    assert "XC-640" in row["why"] and row["why"] == kiosk.NO_WORLD


# --- during a trial ---------------------------------------------------------------------------------


def test_a_different_animal_mid_trial_ends_it_animal_changed_unpaid_counted_for_neither(tmp_path):
    """ab01's trial, bound as it started, ends `animal_changed` on the frame cd02 is confirmed: a
    line in ab01's record saying so, unpaid, its count untouched; nothing in cd02's; and one `swap`
    row naming both. cd02's trial starts at the next boundary, not in ab01's."""
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.swap(5.5, "cd02")])
    service = _kiosk(cage)
    a, b = _lanes(service, cage, "ab01", "cd02")
    _jump(cage, 5.0)

    service.kiosk.step()

    assert 5.5 <= cage.clock() < 5.5 + 3 * cage.frame_period
    (line,) = _lines(a)
    assert line["outcome"] == "animal_changed" and line["fluid_ml"] == 0.0
    assert (line["identity_source"], line["asserted_by"]) == ("camera", None)
    assert (a.count, b.count) == (0, 0) and _lines(b) == [] and _starts(b) == []
    (swap,) = _rows(cage, "swap")
    assert (swap["animal"], swap["to"], swap["index"]) == ("ab01", "cd02", line["trial_number"])
    _unpaid(cage, service)

    service.kiosk.step()

    assert len(_starts(b)) == 1 and _starts(b)[0]["trial_number"] == line["trial_number"] + 1


@pytest.mark.parametrize("unsure", ["below the threshold", "unknown", "several"])
def test_unsure_mid_trial_is_ignored(tmp_path, unsure):
    """A confidence below the threshold, an unknown face or several faces for longer than the grace,
    in ab01's trial, change nothing: the trial runs on for ab01 to its own end -- no touch on the
    dot by `fix_acquisition`, 5 s -- neither `animal_changed` nor `left`."""
    spell = {"below the threshold": [_cage.unsure(5.2, 2.5)],
             "unknown": [_cage.unknown(5.2), _cage.swap(7.7, "ab01")],
             "several": [_cage.several(5.2), _cage.swap(7.7, "ab01")]}[unsure]
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01"), *spell])
    service = _kiosk(cage)
    (a,) = _lanes(service, cage, "ab01")
    _jump(cage, 5.0)

    service.kiosk.step()

    (line,) = _lines(a)
    assert line["outcome"] == "no_fixation", line["outcome"]
    assert cage.clock() >= 10.0 and a.count == 1 and _rows(cage, "swap") == []


@pytest.mark.parametrize("grace", [2.0, 0.5])
def test_walking_away_ends_the_trial_left_after_the_grace(tmp_path, grace):
    """ab01 walks away mid-trial: once nobody has been in view for the grace -- the kiosk's setting
    -- the trial ends `left`, unpaid, counted as ab01's own trial."""
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.leave(5.4)])
    service = _kiosk(cage, grace_s=grace)
    (a,) = _lanes(service, cage, "ab01")
    _jump(cage, 5.0)

    service.kiosk.step()

    (line,) = _lines(a)
    assert line["outcome"] == "left" and line["fluid_ml"] == 0.0
    assert 5.4 + grace <= cage.clock() < 5.4 + grace + 3 * cage.frame_period
    assert a.count == 1
    _unpaid(cage, service)


def _press(at: float, until: float, xy) -> list[touch.Touch]:
    return [touch.Touch(*xy, True, at), touch.Touch(*xy, False, until)]


#: When the dot is touched in a trial starting at 5.0 s, and when the finger lifts from it: past
#: both of the fixture's holds (0.3 s each) and the go, since the kiosk plan's Task 13b.
DOT = (5.1, 5.8)


@pytest.mark.parametrize("case", ["a touch in the grace", "a finger resting", "no touch"])
def test_a_touch_during_the_grace_counts_toward_the_trial(tmp_path, case):
    """ab01 walks away at 5.4 s, its deadline 10 s. Its finger on the dot from 5.1 s through the go
    keeps the trial, the grace starting from its lift at 5.8 s; a touch on the distractor within
    the grace then is the trial's: it ends `wrong_target`, never `left`. A finger resting on the
    panel off any window from 7.0 s to 7.6 s keeps the trial, the grace starting again from its
    lift, so a touch at 9.0 s is still the trial's. With no touch at all, the trial ends `left` 2 s
    after the face went."""
    corner = (10, 10)
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.leave(5.4)])
    distractor = cage.distractor_px
    dot = _press(*DOT, cage.fix_px)
    touches = {"a touch in the grace": dot + _press(6.5, 6.6, distractor),
               "a finger resting": dot + _press(7.0, 7.6, corner) + _press(9.0, 9.1, distractor),
               "no touch": []}[case]
    cage.panel = _cage.Panel(touches, cage.clock, ())
    _deadline(cage, "ab01", 10.0)
    service = _kiosk(cage)
    (a,) = _lanes(service, cage, "ab01")
    _jump(cage, 5.0)

    service.kiosk.step()

    (line,) = _lines(a)
    ended, at = {"a touch in the grace": ("wrong_target", 6.5),
                 "a finger resting": ("wrong_target", 9.0),
                 "no touch": ("left", 7.4)}[case]
    assert line["outcome"] == ended, line["outcome"]
    assert at <= cage.clock() < at + 3 * cage.frame_period


def test_a_face_flickering_between_two_animals_charges_neither_and_counts_each_change_once(
        tmp_path, monkeypatch):
    """Review Focus 1: the camera flickering between ab01 and cd02 every two frames. Each trial binds
    once, to the animal confirmed at its boundary, and ends `animal_changed` on the frame the other
    is confirmed: every line says so, neither animal's count moves, no charge is ever asked, each
    change that ended a trial is one `swap` row, and each trial number is one trial's."""
    period = 1000.0 / display.NoOp.at(_rig.RIG).mode().refresh_mhz
    script = [_cage.arrive(5.0, "ab01")]
    for flip in range(1, 41):
        script.append(_cage.swap(5.0 + 2 * flip * period, "cd02" if flip % 2 else "ab01"))
    script.append(_cage.leave(5.0 + 82 * period))
    cage = _cage_of(tmp_path, script,
                    [_cage.Animal(animal, accuracy=1.0, rt_s=1.0) for animal in ANIMALS])
    service = _kiosk(cage)
    a, b = _lanes(service, cage, "ab01", "cd02")
    asked = []
    monkeypatch.setattr(kiosk.Kiosk, "charge",
                        lambda self, binding, ref: asked.append((binding, ref)))

    _until(service, cage, 5.0 + 90 * period)

    lines = _lines(a) + _lines(b)
    assert len(lines) >= 10
    assert {line["outcome"] for line in lines} == {"animal_changed"}
    assert all(line["fluid_ml"] == 0.0 for line in lines)
    assert (a.count, b.count) == (0, 0) and asked == []
    numbers = sorted(line["trial_number"] for line in lines)
    assert numbers == list(range(1, len(lines) + 1))
    swaps = _rows(cage, "swap")
    assert sorted(row["index"] for row in swaps) == numbers
    by_number = {line["trial_number"]: line for line in lines}
    for row in swaps:
        assert row["animal"] == by_number[row["index"]]["subject"] != row["to"]
    _unpaid(cage, service)


class _Held:
    """A camera or a panel that answers what a test set it to, a reference already built."""

    def __init__(self, held) -> None:
        self.held = held

    def latest(self):
        return self.held


def test_the_watch_allocates_nothing_per_frame():
    """**Hot path**: 10,000 frames each of a bound animal confirmed, unsure, an unknown face, nobody
    within the grace with a finger down and without, and of a watch with no binding, and 1,000
    trials ended each way -- a prebuilt `Interrupted`, its traceback let go as the trial loop lets
    it go -- keep nothing `kiosk.py` allocates."""
    seen = {name: identity.Reading(*fields, 0.0, "camera", None) for name, fields in {
        "ab01": ("confirmed", "ab01", 1.0), "unsure": ("confirmed", "ab01", 0.5),
        "unknown": ("unknown", None, None), "nobody": ("nobody", None, None),
        "cd02": ("confirmed", "cd02", 1.0)}.items()}
    down, up = touch.Touch(1, 1, True, 0.0), touch.Touch(1, 1, False, 0.0)
    camera, panel = _Held(seen["ab01"]), _Held(None)
    ended = {outcome: Interrupted(outcome) for outcome in (Outcome.ANIMAL_CHANGED, Outcome.LEFT)}
    binding = kiosk.Binding("ab01", "camera", None)
    watch = kiosk.Watch(binding, camera, panel, kiosk.Settings(), ended, frame_period=1 / 240)

    def frames(reading: str, finger, count: int) -> None:
        camera.held, panel.held = seen[reading], finger
        frame = 1
        while frame <= count:
            watch(frame)
            frame += 1

    def ends(reading: str, outcome: Outcome) -> None:
        for _ in range(1000):
            watch.arm(binding)
            try:
                frames(reading, up, 2000)
            except Interrupted as interrupted:
                assert interrupted.outcome is outcome
                interrupted.__traceback__ = None
            else:
                raise AssertionError(f"{reading} ended no trial")

    def everything() -> None:
        for reading, finger in (("ab01", None), ("unsure", None), ("unknown", up),
                                ("nobody", down)):
            watch.arm(binding)
            frames(reading, finger, 10_000)
        watch.arm(binding)
        frames("nobody", up, 400)
        watch.arm(None)
        frames("cd02", None, 10_000)
        ends("cd02", Outcome.ANIMAL_CHANGED)
        ends("nobody", Outcome.LEFT)

    everything()
    tracemalloc.start()
    try:
        everything()
        before = tracemalloc.take_snapshot()
        everything()
        after = tracemalloc.take_snapshot()
    finally:
        tracemalloc.stop()
    grown = [stat for stat in after.compare_to(before, "filename")
             if stat.size_diff > 0 and stat.traceback[0].filename == kiosk.__file__]
    assert grown == []


# --- between trials ---------------------------------------------------------------------------------


def test_an_unknown_face_between_trials_logs_a_frame_and_starts_nothing(tmp_path):
    """An unknown face at the screen between trials: a `seen` row and an `unknown_face` row with the
    camera's frame, kept in `<sid>/kiosk/faces/`, once for the spell; no trial starts and no lane
    opens for it."""
    cage = _cage_of(tmp_path, [_cage.unknown(5.0)])
    service = _kiosk(cage)
    (a,) = _lanes(service, cage, "ab01")

    _until(service, cage, 7.0)

    (row,) = _rows(cage, "unknown_face")
    assert row["frame"] == "faces/face-0001.pgm" and row["why"] is None
    assert row["bytes"] == len(identity.SYNTHETIC_FRAME)
    folder = cage.sessions / FIRST / "kiosk"
    assert (folder / row["frame"]).read_bytes() == identity.SYNTHETIC_FRAME
    assert [r["seen"] for r in _rows(cage, "seen")] == ["nobody", "unknown"]
    assert _starts(a) == [] and list(service.kiosk.lanes) == ["ab01"]


@pytest.mark.parametrize("bounds, kept", [({"frames": 2}, 2),
                                          ({"frame_bytes": 2 * len(identity.SYNTHETIC_FRAME) - 1},
                                           1)])
def test_unknown_face_frames_stop_at_their_bounds(tmp_path, bounds, kept):
    """Unknown-face frames are bounded per session, in frames and in bytes (the kiosk's settings):
    past either, each unknown face is still a row, without a frame and saying why, and staff are
    warned once. Their defaults
    are 200 frames and 64 MiB, each an engineering default, unmeasured; a test sets its own."""
    assert (kiosk.Settings().frames, kiosk.Settings().frame_bytes) == (200, 64 * 2**20)
    script = []
    for spell in range(5):
        script += [_cage.unknown(5.0 + spell), _cage.leave(5.5 + spell)]
    cage = _cage_of(tmp_path, script)
    service = _kiosk(cage, **bounds)

    _until(service, cage, 11.0)

    rows = _rows(cage, "unknown_face")
    assert len(rows) == 5
    assert [row["frame"] is not None for row in rows] == [True] * kept + [False] * (5 - kept)
    assert all("bounds" in row["why"] for row in rows[kept:])
    faces = cage.sessions / FIRST / "kiosk" / kiosk.FACES
    assert len(list(faces.iterdir())) == kept
    warned = [control.said for control in service.controls
              if control.kind == "warning" and "unknown-face frames" in control.said]
    assert len(warned) == 1


# --- the reward, and staff assertions ---------------------------------------------------------------


def test_a_reward_is_charged_only_to_the_bound_lane(tmp_path, monkeypatch):
    """ab01, bound, touches the target: each reward is asked of `Kiosk.charge` with ab01's binding,
    the trial in flight's, and charged to ab01's lane alone, at the calibrated volume of its doses
    (Task 11). A charge with another binding, or none, is refused (`Unbound`), and cd02's lane, its
    reward reaching the kiosk with no trial of its own in flight, is refused too: nothing more is
    given, and nothing is charged to cd02."""
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01")],
                    [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3),
                     _cage.Animal("cd02", accuracy=1.0, rt_s=0.3)])
    service = _kiosk(cage)
    (b,) = _lanes(service, cage, "cd02")
    charge = kiosk.Kiosk.charge
    asked = []

    def spied(self, binding, ref):
        asked.append((binding, ref, binding is self.bound))
        return charge(self, binding, ref)

    monkeypatch.setattr(kiosk.Kiosk, "charge", spied)

    _until(service, cage, 8.0)

    assert asked and set(asked) == {(kiosk.Binding("ab01", "camera", None), "reward_correct", True)}
    made = service.kiosk
    a = made.lanes["ab01"]
    paid = list(cage.pump.delivered)
    assert paid == [_cage.ML_PER_DOSE] * len(asked)
    assert a.session.welfare.commanded == pytest.approx(sum(paid))
    assert a.session.welfare.deliveries == len(asked)
    with pytest.raises(kiosk.Unbound):
        made.charge(kiosk.Binding("cd02", "camera", None), "reward_correct")
    with pytest.raises(kiosk.Unbound):
        made.charge(None, "reward_correct")
    with pytest.raises(kiosk.Unbound):
        b.session.rig.reward("reward_correct")
    assert cage.pump.delivered == paid and a.session.welfare.deliveries == len(paid)
    assert b.session.welfare.commanded == 0.0 and b.session.welfare.deliveries == 0


def test_a_staff_assertion_gates_a_trial_and_is_recorded_as_staff_asserted(tmp_path):
    """The camera confirms ab01 and its trials are bound by it, each line `camera`. During
    enrollment a staff member asserts ab01 is at the kiosk: from the next boundary its trials are
    bound by the assertion, each line `staff_asserted` with who asserted it, and the change of
    source is a `seen` row. The camera, confirming cd02 meanwhile, is logged -- `seen` rows naming
    the assertion -- and overrides nothing: no trial of cd02's, none ended `animal_changed`. Once
    the assertion ends, the camera's cd02 is bound, its lines `camera`."""
    cage = _cage_of(tmp_path, [_cage.arrive(3.0, "ab01"), _cage.swap(7.0, "cd02")],
                    staff=[_cage.enrolling(1.0), _cage.asserts(5.0, "ab01"),
                           _cage.assertion_ends(12.0)])
    _deadline(cage, "ab01", 1.0)
    _deadline(cage, "cd02", 1.0)
    service = _kiosk(cage, asserted=True)

    _until(service, cage, 10.5)

    a = service.kiosk.lanes["ab01"]
    assert list(service.kiosk.lanes) == ["ab01"]
    lines = _lines(a)
    assert {line["outcome"] for line in lines} == {"no_fixation"}
    bound = [(line["identity_source"], line["asserted_by"]) for line in lines]
    camera = bound.count(("camera", None))
    assert camera >= 1 and len(lines) - camera >= 3
    assert bound == [("camera", None)] * camera + [("staff_asserted", STAFF)] * (len(lines) - camera)
    seen = _rows(cage, "seen")
    assert [(row["animal"], row["source"], row["by"]) for row in seen
            if "asserted" not in row] == [(None, "camera", None), ("ab01", "camera", None),
                                          ("ab01", "staff_asserted", STAFF)]
    watched = [(row["animal"], row["seen"]) for row in seen if row.get("asserted") == "ab01"]
    assert watched == [("ab01", "confirmed"), ("cd02", "confirmed")]
    assert [row["what"] for row in _rows(cage, "assertion")] == [
        "enrolling", "asserted", "camera_disagrees"]

    _until(service, cage, 15.0)

    # The assertion ended in ab01's trial in flight, the camera confirming cd02: that trial ended
    # `animal_changed`, still ab01's as it was bound; then cd02's, bound by the camera.
    last = _lines(a)[-1]
    assert (last["outcome"], last["identity_source"]) == ("animal_changed", "staff_asserted")
    b = service.kiosk.lanes["cd02"]
    assert _lines(b) and all((line["identity_source"], line["asserted_by"]) == ("camera", None)
                             for line in _lines(b))
    assert _rows(cage, "assertion")[-1]["what"] == "assertion_ended"
    _unpaid(cage, service)


def test_a_staff_assertion_left_on_is_warned_when_the_camera_confirms_another_animal(tmp_path):
    """Review Focus 4: an assertion of ab01 left on while the camera confirms cd02 is warned on the
    console, naming both, and is an `assertion` row -- once per spell: cd02 seen unsure, or as an
    unknown face, within its spell warns nothing more; cd02 gone and back, the camera confirming
    ab01 between, or a new assertion, is a new spell, warned again. Its trials stay ab01's throughout. The session's end ends it."""
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "cd02"), _cage.unsure(5.3, 0.3),
                               _cage.unknown(5.8), _cage.swap(5.9, "cd02"), _cage.leave(6.5),
                               _cage.arrive(7.0, "cd02"), _cage.swap(7.5, "ab01"),
                               _cage.swap(8.0, "cd02")],
                    staff=[_cage.enrolling(1.0), _cage.asserts(2.0, "ab01"),
                           _cage.asserts(9.0, "ab01")])
    _deadline(cage, "ab01", 0.5)
    service = _kiosk(cage, asserted=True)

    def warned() -> list[str]:
        return [control.said for control in service.controls
                if control.kind == "warning" and "camera confirms" in control.said]

    def rows() -> list[dict]:
        return [row for row in _rows(cage, "assertion") if row["what"] == "camera_disagrees"]

    _until(service, cage, 6.9)

    (said,) = warned()
    assert "ab01" in said and "cd02" in said, said
    (row,) = rows()
    assert (row["animal"], row["camera"], row["by"]) == ("ab01", "cd02", STAFF)
    assert list(service.kiosk.lanes) == ["ab01"]

    _until(service, cage, 8.9)

    assert len(warned()) == len(rows()) == 3

    _until(service, cage, 11.0)

    assert len(warned()) == len(rows()) == 4
    assert list(service.kiosk.lanes) == ["ab01"]
    lines = _lines(service.kiosk.lanes["ab01"])
    assert lines and all(line["identity_source"] == "staff_asserted" for line in lines)

    service.kiosk.end(BY)

    assert [row["what"] for row in _rows(cage, "assertion")][-2:] == [
        "assertion_ended", "enrolling_ended"]
    assert cage.asserted.latest().source == "camera"
    assert _log(cage.sessions)[-1]["kind"] == "closed"


# --- boundaries -------------------------------------------------------------------------------------


def test_a_lane_switch_happens_only_at_a_boundary(tmp_path):
    """A boundary runs at most one trial, of one lane: cd02, confirmed in ab01's trial, ends it, and
    its own lane is not resumed until the next boundary binds it; its trial is the session's next
    number. ab01's parked run is untouched while cd02's plays."""
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.swap(5.3, "cd02")])
    service = _kiosk(cage)
    a, b = _lanes(service, cage, "ab01", "cd02")
    parked = b.boundary
    _jump(cage, 5.0)

    service.kiosk.step()

    assert (len(_starts(a)), len(_starts(b)), b.boundary) == (1, 0, parked)
    parked = a.boundary

    service.kiosk.step()

    assert (len(_starts(a)), len(_starts(b)), a.boundary) == (1, 1, parked)
    (first,), (second,) = _lines(a), _lines(b)
    assert (first["outcome"], second["outcome"]) == ("animal_changed", "no_fixation")
    assert second["trial_number"] == first["trial_number"] + 1


class _Waits(link.Simulated):
    """A simulated link that keeps each wait it was asked for."""

    def __init__(self) -> None:
        super().__init__()
        self.waits: list[float] = []

    def idle(self, timeout: float) -> int:
        self.waits.append(timeout)
        return super().idle(timeout)


def test_a_kiosk_serving_trials_runs_them_back_to_back(tmp_path):
    """XC-637: an idle kiosk's pass waits for a console as the service does; once a boundary binds a
    trial, each pass drains the link without waiting and runs the next trial at once, paced by the
    display alone."""
    cage = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.leave(20.0)])
    _deadline(cage, "ab01", 1.0)
    service = _service(cage)
    service.link = _Waits()
    _step(service, _kiosk_open(kiosk=_block()))
    (a,) = _lanes(service, cage, "ab01")
    for _ in range(3):
        _step(service)
    assert service.link.waits == [HOUSEKEEPING_S] * 4

    cage.clock.advance(5.0 - cage.clock())
    for _ in range(6):
        _step(service)

    assert service.link.waits[4:] == [0.0] * 6
    assert len(_starts(a)) == 6
