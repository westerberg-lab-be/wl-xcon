"""Replayed OpenIrisDPI samples reaching a `Window` test in degrees.

This is P6's exit condition, and the reason it is one test file rather than three:
`eye` parsing correctly, `calibration` fitting correctly and `run` looping correctly
were each already true separately, and none of that proves an animal's gaze reaches a
criterion. The path has four joints and every one of them is somewhere a sign, a unit
or a clock can be wrong without any single module being wrong.
"""

from __future__ import annotations

import json
import math
import os
import random
from dataclasses import replace

import pytest

from _builds import built_on, builds_of
from _rig import DIRECT
from wl_xcon.calibration import (
    Collector,
    conditions,
    EyeMap,
    Fixation,
    Mapping,
    MappingLog,
    Model,
    constellation,
    fit_eye,
)
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.dio import Simulated as Card
from wl_xcon.eye import Replay, Sample, Tracker, lost as lost_eye, parse
from wl_xcon.eyes import EyeRule, Eyes
from wl_xcon.findings import NOT_RECORDING, Finding
from wl_xcon.gaze import Calibrating, Tracked
from wl_xcon.geometry import Geometry
from wl_xcon.photometry import SRGB
from wl_xcon.saccade import HALF_WINDOW
from wl_xcon.run import Recorded, run_trial
from wl_xcon.scheduler import Block, Scheduler
from wl_xcon.taskd import Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump
from wl_xcon.task import Outcome, SaccadeOnset, SaccadeTo
from tasks.calibration import calibration
from wl_xcon import screen
from wl_xcon.photometry import Gray
from wl_xcon.task import (After, Array, Blank, Disc, Entered, Exited, Hide, Hold, ObjectWindows,
                          On, P, Polar, Show, State, Stimulus, Trial, Update, Window)

GEOMETRY = Geometry.stereoscope(
    panel_width_cm=58.997, panel_height_cm=33.293, screen_distance_cm=50.0, half_ipd_cm=1.6
)


def _targets() -> tuple[tuple[float, float], ...]:
    """The calibration constellation, computed when a test asks rather than at import.

    It was a module constant, `TARGETS = constellation(GEOMETRY)`. That ran at
    collection, so a broken `geometry` property aborted the whole suite with a
    collection error and no test ran -- and the mutation harness read that exit as a
    catch (`docs/CHECKPOINT.md`, 2026-09-20 sweep). Called here, the same breakage fails
    the tests that use it, and `tests/test_geometry.py` asserts each property itself.
    """
    return constellation(GEOMETRY)

#: Their reader, or a refusal. **`importorskip` is wrong here**: a contract test that is
#: allowed not to run is not a contract test, and the whole point of writing this file is
#: that *they* accept it. So a missing checkout skips locally and **fails** under
#: `WLX_REQUIRE_PREPROC=1`, which is what CI sets. Same guard as `test_calibration.py`.
_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
try:
    from wl_preproc.eye.xcon import read_xcon_map as _read_their_map
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(
            f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc}). The "
            f"session's calibration file is only useful if their reader accepts it, "
            f"and skipping that check reports a compatibility nobody verified"
        ) from exc
    _read_their_map = None

_contract = pytest.mark.skipif(
    _read_their_map is None,
    reason="wl-preproc checkout not beside this repo; the contract cannot run",
)

#: A camera whose raw vector is a plain affine function of gaze, so a test can state
#: where the animal is looking in degrees and know what the tracker would report.
#: Deliberately affine and not the design tool's optics: this exercises the join, not
#: the physics, and a second copy of the physics here would drift from that one.
_SCALE_X, _SCALE_Y = 4.0, -3.5
_ORIGIN_X, _ORIGIN_Y = 300.0, 230.0


def _raw_for(x_deg: float, y_deg: float) -> tuple[float, float]:
    return (_ORIGIN_X + _SCALE_X * x_deg, _ORIGIN_Y + _SCALE_Y * y_deg)


def _payload(x_deg: float, y_deg: float, frame: int = 1) -> str:
    """What OpenIrisDPI would emit for an animal looking there.

    P1 carries the signal and P4 sits at a fixed place, so `dpi()` -- their
    difference -- is `_raw_for`. P4 is not at the origin: a lost image's place (`eye.parse`). Building the payload rather than the
    `Sample` keeps the parser in the path: a unit or an index error in `eye.parse`
    is precisely the sort of thing this test exists to catch.
    """
    raw_x, raw_y = _raw_for(x_deg, y_deg)
    p4x, p4y = 16.0, 16.0
    p1x, p1y = raw_x + p4x, raw_y + p4y
    eye = {
        "FrameNumber": frame,
        "Pupil": {"Center": {"X": p1x, "Y": p1y}, "Size": {"Width": 30.0, "Height": 28.0}},
        "CRs": [
            {"X": p1x, "Y": p1y},
            {"X": 0.0, "Y": 0.0},
            {"X": 0.0, "Y": 0.0},
            {"X": p4x, "Y": p4y},
        ],
    }
    return json.dumps({"Left": eye, "Right": dict(eye)})


def _fitted_mapping(version: int = 1) -> Mapping:
    """A map fit from the reference constellation, through the real fit."""
    fixations = tuple(
        Fixation(raw=_raw_for(x, y), target=(x, y)) for x, y in _targets()
    )
    eye_map, findings = fit_eye(fixations)
    assert eye_map is not None and not [f for f in findings if f.blocking]
    return Mapping(version=version, targets=_targets(), left=eye_map, right=eye_map)


def _tracker_at(x_deg: float, y_deg: float, at: float = 0.0) -> Tracker:
    tracker = Tracker()
    tracker.accept(parse(_payload(x_deg, y_deg), at=at))
    return tracker


# ---------------------------------------------------------------------------
# The path, joint by joint
# ---------------------------------------------------------------------------


def test_a_replayed_payload_becomes_degrees():
    """Parser, `dpi()`, fit and map, in one line. An affine camera is recoverable
    exactly, so anything but an exact answer is a defect rather than noise."""
    mapping = _fitted_mapping()
    world = Tracked(_tracker_at(6.0, -4.0), mapping, calibration, frame_period=0.008)

    assert world.gaze("left", frame=0) == pytest.approx((6.0, -4.0), abs=1e-6)
    assert world.gaze("right", frame=0) == pytest.approx((6.0, -4.0), abs=1e-6)


def test_gaze_in_degrees_decides_a_window():
    values = {"target_x": 6.0, "target_y": -4.0, "cal_window": 2.0,
              "fix_acquisition": 3.0, "cal_hold": 0.2}
    mapping = _fitted_mapping()

    inside = Tracked(_tracker_at(6.0, -4.0), mapping, calibration, 0.008, values)
    assert inside.in_window("cal", frame=0)

    # Just outside the 2 deg radius, on the diagonal: 2.5 deg away.
    outside = Tracked(_tracker_at(7.77, -5.77), mapping, calibration, 0.008, values)
    assert not outside.in_window("cal", frame=0)


# ---------------------------------------------------------------------------
# A window is measured in true visual angle at its own location
# ---------------------------------------------------------------------------
#
# The PI, 2026-10-19: "Measure each window as the true angle between where the eye points
# and the window's center, at its own location." Each gaze point below is built from a
# direction, never from per-axis degrees: per-axis arithmetic is what is under test, and a
# point placed with it would agree with it by construction.


def _direction(x_deg: float, y_deg: float) -> tuple[float, float, float]:
    """A position's direction from the eye, `D · tan` per axis (`viewport.center`), unit."""
    t = (math.tan(math.radians(x_deg)), math.tan(math.radians(y_deg)), 1.0)
    norm = math.sqrt(sum(c * c for c in t))
    return (t[0] / norm, t[1] / norm, t[2] / norm)


def _away(center, angle_deg: float, toward, turn_deg: float = 0.0) -> tuple[float, float]:
    """The position `angle_deg` of true visual angle from `center`: along the great circle
    toward the position `toward`, turned `turn_deg` about the center's own direction."""
    c, w = _direction(*center), _direction(*toward)
    dot = sum(a * b for a, b in zip(c, w))
    t0 = [b - dot * a for a, b in zip(c, w)]
    norm = math.sqrt(sum(v * v for v in t0))
    t0 = [v / norm for v in t0]
    t90 = (c[1] * t0[2] - c[2] * t0[1], c[2] * t0[0] - c[0] * t0[2], c[0] * t0[1] - c[1] * t0[0])
    turn, angle = math.radians(turn_deg), math.radians(angle_deg)
    t = [math.cos(turn) * a + math.sin(turn) * b for a, b in zip(t0, t90)]
    d = [math.cos(angle) * a + math.sin(angle) * b for a, b in zip(c, t)]
    return (math.degrees(math.atan2(d[0], d[2])), math.degrees(math.atan2(d[1], d[2])))


def _window_world(gaze, center, radius: float = 2.0, mapping: Mapping | None = None) -> Tracked:
    """The calibration task's `cal` window at `center`, the animal looking at `gaze`."""
    values = {"target_x": center[0], "target_y": center[1], "cal_window": radius,
              "fix_acquisition": 3.0, "cal_hold": 0.2}
    return Tracked(_tracker_at(*gaze), mapping or _fitted_mapping(), calibration, 0.008, values)


@pytest.mark.parametrize("center, toward, turn", [
    ((20.0, 0.0), (20.0, 10.0), 0.0),
    ((30.0, 0.0), (30.0, 10.0), 0.0),
    ((20.0, 20.0), (40.0, 40.0), 0.0),
    ((20.0, 20.0), (40.0, 40.0), 90.0),
], ids=["straight up at 20", "straight up at 30", "out along the diagonal", "across the diagonal"])
def test_a_window_holds_gaze_by_true_visual_angle_at_its_own_location(center, toward, turn):
    """A 2° window holds gaze 1.99° from its center and not gaze 2.01° away, in every
    direction and wherever it is. The per-axis test, `hypot(x - cx, y - cy)`, made a 2° window
    at (20°, 0°) 1.879° tall, at (30°, 0°) 1.732° tall, and at (20°, 20°) 1.778° deep along the
    diagonal and 2.013° wide across it: smaller than declared in most directions off center, and
    larger in one."""
    inside = _away(center, 1.99, toward, turn)
    outside = _away(center, 2.01, toward, turn)

    assert _window_world(inside, center).in_window("cal", frame=0)
    assert not _window_world(outside, center).in_window("cal", frame=0)


@pytest.mark.parametrize("bearing", range(0, 360, 45))
def test_a_window_straight_ahead_is_as_it_was(bearing):
    """The control, which passes under the per-axis test too: straight ahead a per-axis degree
    is a degree of visual angle to within 0.0004° at 2°, so a window at (0°, 0°) is unchanged."""
    toward = (10.0 * math.cos(math.radians(bearing)), 10.0 * math.sin(math.radians(bearing)))

    assert _window_world(_away((0.0, 0.0), 1.99, toward), (0.0, 0.0)).in_window("cal", frame=0)
    assert not _window_world(_away((0.0, 0.0), 2.01, toward), (0.0, 0.0)).in_window(
        "cal", frame=0)


def test_every_window_in_the_field_holds_gaze_by_true_visual_angle():
    """Seeded, over direct view's whole field: a window anywhere in it, 0.5-8° in radius, holds
    gaze 0.5% inside its radius in any direction and not gaze 0.5% outside it."""
    rng = random.Random(20261019)
    mapping = _fitted_mapping()
    wrong = []
    for _ in range(200):
        center = (rng.uniform(-DIRECT.half_field_h_deg, DIRECT.half_field_h_deg),
                  rng.uniform(-DIRECT.half_field_v_deg, DIRECT.half_field_v_deg))
        radius, turn = rng.uniform(0.5, 8.0), rng.uniform(0.0, 360.0)
        toward = (center[0], center[1] + 10.0)
        inside = _away(center, 0.995 * radius, toward, turn)
        outside = _away(center, 1.005 * radius, toward, turn)
        if not _window_world(inside, center, radius, mapping).in_window("cal", frame=0):
            wrong.append(("missed", center, radius, turn))
        if _window_world(outside, center, radius, mapping).in_window("cal", frame=0):
            wrong.append(("held", center, radius, turn))

    assert wrong == []


def test_a_window_is_missed_when_the_map_is_the_wrong_one():
    """The failure this whole path exists to make visible. Uncalibrated gaze lands
    somewhere plausible and the trial scores as behaviour, not as a rig fault."""
    values = {"target_x": 6.0, "target_y": -4.0, "cal_window": 2.0,
              "fix_acquisition": 3.0, "cal_hold": 0.2}
    wrong = Mapping(
        version=1,
        targets=_targets(),
        left=EyeMap(Model.AFFINE, (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), 1.0, 0.0, 13),
        right=EyeMap(Model.AFFINE, (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), 1.0, 0.0, 13),
    )
    world = Tracked(_tracker_at(6.0, -4.0), wrong, calibration, 0.008, values)
    assert not world.in_window("cal", frame=0)


def test_before_the_first_sample_gaze_is_unavailable_not_centred():
    """`Tracker.state` refuses to report (0, 0) at startup; this asserts the refusal
    survives the join. A world reporting the origin would put gaze exactly on a
    centre target and score a hold against an empty chair."""
    world = Tracked(Tracker(), _fitted_mapping(), calibration, 0.008,
                    {"target_x": 0.0, "target_y": 0.0, "cal_window": 3.0,
                     "fix_acquisition": 3.0, "cal_hold": 0.2})
    assert world.gaze("left", frame=0) is None
    assert world.signal(frame=0) == "lost"
    assert not world.in_window("cal", frame=0)


def test_a_stale_sample_is_not_a_position():
    """The staleness ceiling belongs to `Tracker` and is not re-derived here. At
    8 ms a frame, the 50 ms default expires part-way through frame 7."""
    world = Tracked(_tracker_at(0.0, 0.0, at=0.0), _fitted_mapping(), calibration, 0.008,
                    {"target_x": 0.0, "target_y": 0.0, "cal_window": 3.0,
                     "fix_acquisition": 3.0, "cal_hold": 0.2})
    assert world.in_window("cal", frame=6)
    assert world.signal(frame=6) == "ok"
    assert not world.in_window("cal", frame=7)
    assert world.signal(frame=7) == "lost"


def test_an_eye_without_a_map_reports_no_gaze():
    mapping = Mapping(version=1, targets=_targets(), left=_fitted_mapping().left, right=None)
    world = Tracked(_tracker_at(3.0, 3.0), mapping, calibration, 0.008)
    assert world.gaze("left", frame=0) is not None
    assert world.gaze("right", frame=0) is None


def test_version_zero_maps_nothing():
    """A session before its calibration block. Asked for degrees it answers `None`,
    which is what stops an uncalibrated session silently scoring windows."""
    log = MappingLog(_targets())
    world = Tracked(_tracker_at(0.0, 0.0), log.current, calibration, 0.008,
                    {"target_x": 0.0, "target_y": 0.0, "cal_window": 3.0,
                     "fix_acquisition": 3.0, "cal_hold": 0.2})
    assert world.mapping_version == 0
    assert world.gaze("left", frame=0) is None
    assert not world.in_window("cal", frame=0)


def _saccade_source(dwell: int, steps: int, to: tuple[float, float], tail: int = 200,
                    noise: float = 0.02, seed: int = 5):
    """Payloads that fixate at the origin, saccade linearly to `to`, then hold.

    **With fixational noise, and that is not decoration.** Engbert-Kliegl's threshold
    is estimated from the trace's own velocity distribution, so a perfectly still eye
    gives a scale of exactly zero and the detector refuses to fire at all -- which is
    what `wl-preproc`'s does too (`if eta_x <= 0 or eta_y <= 0: return []`). A
    noiseless trace tests a case no eye produces.
    """
    rng = random.Random(seed)
    frames = [(0.0, 0.0)] * dwell
    frames += [((to[0] * k) / steps, (to[1] * k) / steps) for k in range(1, steps + 1)]
    frames += [to] * tail
    return Replay(payloads=[
        (0.0, _payload(x + rng.gauss(0, noise), y + rng.gauss(0, noise), frame=n))
        for n, (x, y) in enumerate(frames)
    ])


def _drive(world, frames: int, frame_period: float = 0.002):
    """Pump the world's own per-frame hook, which is where gaze is polled, through one state, "s",
    begun on the first frame as the loop tells the world (`run.World.began`, XC-410)."""
    world.began("s", 0)
    for frame in range(frames):
        world.display({}, frame)
        yield frame


def test_a_saccade_onset_is_reported_once_and_only_once():
    """One saccade is one response. A guard that stayed true would turn a single
    saccade into a stream of them for as long as the state lasted."""
    world = Tracked(
        Tracker(), _fitted_mapping(), calibration, 0.002,
        source=_saccade_source(dwell=120, steps=10, to=(8.0, 0.0)),
    )
    fired = [f for f in _drive(world, 320) if world.happened(SaccadeOnset(), "s", f)]
    assert len(fired) == 1, f"fired on frames {fired}"


def test_saccade_to_waits_for_the_eye_to_land():
    """At confirmation the eye is still in flight and has landed nowhere. Firing
    `SaccadeTo` then would report a saccade heading somewhere as having arrived."""
    values = {"target_x": 8.0, "target_y": 0.0, "cal_window": 2.0,
              "fix_acquisition": 3.0, "cal_hold": 0.2}
    world = Tracked(
        Tracker(), _fitted_mapping(), calibration, 0.002, values,
        source=_saccade_source(dwell=120, steps=10, to=(8.0, 0.0)),
    )
    onset_frame = landed_frame = None
    for frame in _drive(world, 320):
        if onset_frame is None and world.detector.onset is not None:
            onset_frame = frame
        if world.happened(SaccadeTo("cal"), "s", frame):
            landed_frame = frame
            break
    assert onset_frame is not None, "no saccade was detected at all"
    assert landed_frame is not None, "the saccade never landed in the window"
    assert landed_frame > onset_frame
    # The load-bearing part: the eye is not still moving when the landing is
    # reported. `landed > onset` alone is satisfied by firing one frame later.
    assert not world.detector.in_flight
    assert world.gaze_cyclopean(landed_frame) == pytest.approx((8.0, 0.0), abs=0.5)


def test_saccade_to_does_not_fire_when_the_saccade_lands_elsewhere():
    """The distinction between `SaccadeTo` and 'a saccade happened'. A saccade away
    from the target must not satisfy a guard naming the target."""
    values = {"target_x": 8.0, "target_y": 0.0, "cal_window": 2.0,
              "fix_acquisition": 3.0, "cal_hold": 0.2}
    world = Tracked(
        Tracker(), _fitted_mapping(), calibration, 0.002, values,
        source=_saccade_source(dwell=120, steps=10, to=(-9.0, 4.0)),
    )
    fired = [f for f in _drive(world, 320) if world.happened(SaccadeTo("cal"), "s", f)]
    assert fired == []


def test_a_saccade_is_consumed_by_whichever_guard_takes_it():
    """Otherwise one saccade satisfies `SaccadeTo` on every later frame gaze stays in
    the window, which is indistinguishable from saccading there over and over."""
    values = {"target_x": 8.0, "target_y": 0.0, "cal_window": 2.0,
              "fix_acquisition": 3.0, "cal_hold": 0.2}
    world = Tracked(
        Tracker(), _fitted_mapping(), calibration, 0.002, values,
        source=_saccade_source(dwell=120, steps=10, to=(8.0, 0.0)),
    )
    fired = [f for f in _drive(world, 400) if world.happened(SaccadeTo("cal"), "s", f)]
    assert len(fired) == 1, f"fired on frames {fired}"


def test_a_still_eye_produces_no_saccade():
    world = Tracked(
        Tracker(), _fitted_mapping(), calibration, 0.002,
        source=Replay(payloads=[(0.0, _payload(1.0, 1.0, frame=n)) for n in range(400)]),
    )
    assert [f for f in _drive(world, 350) if world.happened(SaccadeOnset(), "s", f)] == []


# ---------------------------------------------------------------------------
# End to end: a calibration trial, scored from replayed gaze
# ---------------------------------------------------------------------------


def test_a_calibration_trial_is_scored_from_replayed_gaze():
    """P6's exit condition. Payloads in, `CORRECT` out, through the parser, the
    tracker, a fitted map, the window geometry and the trial loop."""
    values = {"target_x": 6.0, "target_y": -4.0, "cal_window": 2.0,
              "fix_acquisition": 2.0, "cal_hold": 0.1,
              "target_size": 0.3, "lost_for": 2.0}
    frame_period = 0.008
    world = Tracked(
        Tracker(),
        _fitted_mapping(),
        calibration,
        frame_period,
        values,
        source=Replay(payloads=[(0.0, _payload(6.0, -4.0, frame=n)) for n in range(400)]),
    )

    result = run_trial(calibration, world, frame_period, values=values,
                       effects=Recorded())
    assert result.outcome is Outcome.CORRECT


def test_a_calibration_trial_aborts_when_the_animal_looks_elsewhere():
    """The same path, with the animal looking well away from the target.
    `NO_FIXATION` rather than `CORRECT` is what says the window test is actually
    being applied rather than passing everything."""
    values = {"target_x": 6.0, "target_y": -4.0, "cal_window": 2.0,
              "fix_acquisition": 0.5, "cal_hold": 0.1,
              "target_size": 0.3, "lost_for": 2.0}
    frame_period = 0.008
    world = Tracked(
        Tracker(),
        _fitted_mapping(),
        calibration,
        frame_period,
        values,
        source=Replay(payloads=[(0.0, _payload(-6.0, 6.0, frame=n)) for n in range(400)]),
    )

    result = run_trial(calibration, world, frame_period, values=values,
                       effects=Recorded())
    assert result.outcome is Outcome.NO_FIXATION


def test_a_tracker_that_stops_delivering_is_equipment_not_behaviour():
    """The source runs dry part-way through the hold. That has to reach the loop as
    `TRACKER_LOST`, not as a fixation break: scoring a dropped camera as the animal
    looking away inflates a session's break rate with equipment failure, invisibly."""
    values = {"target_x": 6.0, "target_y": -4.0, "cal_window": 2.0,
              "fix_acquisition": 3.0, "cal_hold": 2.0,
              "target_size": 0.3, "lost_for": 2.0}
    frame_period = 0.008
    world = Tracked(
        Tracker(),
        _fitted_mapping(),
        calibration,
        frame_period,
        values,
        source=Replay(payloads=[(0.0, _payload(6.0, -4.0, frame=n)) for n in range(20)]),
    )

    result = run_trial(calibration, world, frame_period, values=values,
                       effects=Recorded())
    assert result.outcome is Outcome.TRACKER_LOST


# ---------------------------------------------------------------------------
# One eye lost (the eye-calibration block's design, section 5)
# ---------------------------------------------------------------------------


def _eyes(x: float, y: float, *, lost: str = "", frame: int = 1) -> str:
    """`_payload`, the eyes named in `lost` (`"Left"`, `"Right"`, `"Left Right"`) with their fourth
    image at exactly 0, as OpenIris sends one it has not found."""
    datagram = json.loads(_payload(x, y, frame=frame))
    for eye in lost.split():
        datagram[eye]["CRs"][3] = {"X": 0.0, "Y": 0.0}
    return json.dumps(datagram)


def _holding(eye: str) -> Trial:
    """Gaze held 0.3 s in a 2° window at the center, scored on `eye`, and leaving it a break."""
    return Trial(start="hold", windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on="s", eye=eye)],
                 states=[State("hold", enter=[Show(Stimulus("s", at=(0.0, 0.0)))],
                               go=[On(Exited("fix"), Outcome.FIXATION_BREAK),
                                   On(Hold("fix", 0.3), Outcome.CORRECT),
                                   On(After(1.0), Outcome.NO_RESPONSE)])])


def _overflowing_map() -> EyeMap:
    """A map that takes a raw value of 1e308, a finite one, past a float's range."""
    return EyeMap(Model.AFFINE, (0.0, 10.0, 0.0), (0.0, 0.0, 10.0), 1.0, 0.0, 13)


def test_one_eyes_map_failing_loses_that_eye_alone():
    """The left eye's map overflows: that eye has no position and the right keeps its own, so a
    trial scored on the right eye goes on. Until 2026-12-12 the whole sample was lost."""
    mapping = replace(_fitted_mapping(), left=_overflowing_map())
    datagram = json.loads(_payload(1.0, -1.0, frame=7))
    datagram["Left"]["CRs"][0]["X"] = 1e308
    world = Tracked(Tracker(), mapping, _holding("right"), 0.002,
                    source=Replay(payloads=[(0.0, json.dumps(datagram))]))

    world.display({}, 1)

    assert world.gaze("left", 1) is None and not world.in_window("fix", 1, "left")
    assert world.gaze("right", 1) == pytest.approx((1.0, -1.0), abs=1e-9)
    assert world.in_window("fix", 1, "right")
    assert world.signal(1) == "ok"
    left = world.tracker.latest.left
    assert (left.valid, left.why, left.said_by, left.frame) == (False, "map", "inferred", 7)
    assert (world.tracker.received, world.tracker.dropped) == (1, 0)


def test_the_right_eyes_map_failing_loses_the_right_and_both_failing_loses_the_sample():
    mapping = replace(_fitted_mapping(), right=_overflowing_map())
    datagram = json.loads(_payload(1.0, -1.0))
    datagram["Right"]["CRs"][0]["X"] = 1e308
    source = Replay(payloads=[(0.0, json.dumps(datagram))])
    world = Tracked(Tracker(), mapping, _holding("left"), 0.002, source=source)
    world.display({}, 1)

    assert world.gaze("right", 1) is None and world.signal(1) == "ok"
    assert world.gaze("left", 1) == pytest.approx((1.0, -1.0), abs=1e-9)
    assert world.tracker.latest.right.why == "map"

    datagram["Left"]["CRs"][0]["X"] = 1e308
    neither = Tracked(Tracker(), replace(mapping, left=_overflowing_map()), _holding("left"), 0.002,
                      source=Replay(payloads=[(0.0, json.dumps(datagram))]))
    neither.display({}, 1)

    assert (neither.tracker.received, neither.tracker.dropped) == (0, 1)
    assert neither.signal(1) == "lost" and neither.tracker.latest is None


@pytest.mark.parametrize("seen, gone", [("left", "right"), ("right", "left")])
def test_a_lost_eye_is_held_on_its_own_and_both_from_the_last_whole_sample(seen, gone):
    """The eye `gone` lost from frame 2 on while gaze moves from the center to 5° right. A window on
    the eye still seen follows it at once. A window on the lost one holds its last position for the
    staleness, 0.045 s at 0.01 s a frame, and then has none. So does a window on both, and the
    detector: never one eye's new place against the other's old one, nor the seen eye alone."""
    source = Replay(payloads=[(0.0, _eyes(0.0, 0.0))]
                    + [(0.0, _eyes(5.0, 0.0, lost=gone.capitalize()))] * 9)
    world = Tracked(Tracker(staleness=0.045), _fitted_mapping(), _holding("both"), 0.01,
                    source=source)
    world.display({}, 1)
    assert world.gaze_cyclopean(1) == pytest.approx((0.0, 0.0), abs=1e-9)

    inside = []
    for frame in range(2, 9):
        world.display({}, frame)
        inside.append((world.in_window("fix", frame, seen), world.in_window("fix", frame, gone),
                       world.in_window("fix", frame, "both"), world.signal(frame)))
        assert world.gaze(seen, frame) == pytest.approx((5.0, 0.0), abs=1e-9)
        assert world.gaze_cyclopean(frame) \
            == (pytest.approx((0.0, 0.0), abs=1e-9) if frame < 6 else None)

    assert inside == [(False, True, True, "ok")] * 4 + [(False, False, False, "lost")] * 3


def test_two_eyes_never_seen_together_are_no_gaze_for_a_window_on_both():
    """Each eye lost on every other sample: either alone is held throughout, and a whole sample
    never arrives."""
    source = Replay(payloads=[(0.0, _eyes(0.0, 0.0, lost=("Left", "Right")[n % 2]))
                              for n in range(6)])
    world = Tracked(Tracker(), _fitted_mapping(), _holding("both"), 0.002, source=source)
    for frame in range(1, 7):
        world.display({}, frame)

    assert world.in_window("fix", 6, "left") and world.in_window("fix", 6, "right")
    assert not world.in_window("fix", 6, "both") and world.gaze_cyclopean(6) is None
    assert world.signal(6) == "lost"


@pytest.mark.parametrize("eye, lost, outcome", [
    ("both", "Left", Outcome.TRACKER_LOST),
    ("both", "Right", Outcome.TRACKER_LOST),
    ("left", "Right", Outcome.CORRECT),
    ("left", "Left", Outcome.TRACKER_LOST),
    ("right", "Left", Outcome.CORRECT),
    ("right", "Right", Outcome.TRACKER_LOST),
])
def test_an_eye_lost_for_good_ends_only_a_trial_that_needs_it_and_never_as_a_break(
        eye, lost, outcome):
    """**Through the trial loop**, one eye lost 0.1 s into a 0.3 s hold the animal keeps: a window
    on the other eye alone is held to the end. One that needs the lost eye ends as the rig's loss,
    as the stereoscope's always has, never the animal's `FIXATION_BREAK`, which a signal of "ok"
    while either eye tracked would have made of it."""
    trial = _holding(eye)
    source = Replay(payloads=[(0.0, _eyes(0.0, 0.0, lost=lost if n >= 50 else "", frame=n))
                              for n in range(400)])
    world = Tracked(Tracker(), _fitted_mapping(), trial, 0.002, {}, source=source)

    assert run_trial(trial, world, 0.002, values={}, effects=Recorded()).outcome is outcome


@pytest.mark.parametrize("guard", [SaccadeTo("fix"), SaccadeOnset(),
                                   After(0.1, since=SaccadeOnset())],
                         ids=["to", "onset", "a clock from one"])
def test_a_trial_waiting_for_a_saccade_needs_both_eyes_whatever_its_window_names(guard):
    """The detector runs on the two eyes' mean, so with an eye lost it reports nothing: the trial
    is the rig's loss, not an animal that never answered."""
    trial = Trial(start="wait", windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on="s",
                                                eye="left")],
                  states=[State("wait", enter=[Show(Stimulus("s", at=(0.0, 0.0)))],
                                go=[On(guard, Outcome.CORRECT),
                                    On(After(0.5), Outcome.NO_RESPONSE)])])
    source = Replay(payloads=[(0.0, _eyes(0.0, 0.0, lost="Right", frame=n)) for n in range(400)])
    world = Tracked(Tracker(), _fitted_mapping(), trial, 0.002, {}, source=source)

    assert run_trial(trial, world, 0.002, values={}, effects=Recorded()).outcome \
        is Outcome.TRACKER_LOST


@pytest.mark.parametrize("mapped, lost", [("left", "Right"), ("right", "Left")])
def test_losing_an_eye_that_has_no_map_loses_nothing(mapped, lost):
    """With one eye mapped, the detector's position is that eye's, whole without the other."""
    mapping = replace(_fitted_mapping(), **{"right" if mapped == "left" else "left": None})
    source = Replay(payloads=[(0.0, _eyes(0.1 * n, 0.0, lost=lost)) for n in range(40)])
    world = Tracked(Tracker(), mapping, _holding("both"), 0.01, source=source)
    for frame in range(1, 41):
        world.display({}, frame)
        assert world.signal(frame) == "ok"
        assert world.gaze_cyclopean(frame) == pytest.approx((0.1 * (frame - 1), 0.0), abs=1e-9)


@pytest.mark.parametrize("lost", ["Left", "Right"])
def test_before_any_map_either_eye_is_a_signal(lost):
    """Version 0 places nothing, so it needs no eye in particular: the tracker is answering."""
    source = Replay(payloads=[(0.0, _eyes(0.0, 0.0, lost=lost))] * 40)
    world = Tracked(Tracker(), MappingLog(_targets()).current, _holding("both"), 0.01,
                    source=source)
    for frame in range(1, 41):
        world.display({}, frame)
        assert world.signal(frame) == "ok" and not world.in_window("fix", frame)


@pytest.mark.parametrize("one_position", [False, True], ids=["each eye", "one position"])
@pytest.mark.parametrize("lost, conversions", [("", ["left", "right"]), ("Right", ["left"]),
                                               ("Left", ["right"]), ("Left Right", [])])
def test_a_frame_converts_each_valid_eye_once_and_rebuilds_no_sample(
        lost, conversions, one_position, monkeypatch):
    """After a whole sample, a frame with the eyes in `lost` lost, every reader of its gaze asked:
    each valid eye goes through its map once, a held one not again, the sample the tracker keeps is
    the one the source gave, and nothing is built beyond the tuples of `_ONCE_A_FRAME`. With
    `eyes.Eyes` taking one position from them, no more."""
    whole = parse(_eyes(0.0, 0.0), at=0.002)
    sample = parse(_eyes(0.5, 0.0, lost=lost), at=0.004)
    world = Tracked(Tracker(), _fitted_mapping(), _holding("both"), 0.002,
                    source=_Arrived([whole, sample]),
                    eyes=Eyes(EyeRule(), 0.002) if one_position else None)
    world.display({}, 1)
    converted = []
    degrees_of = Mapping.degrees_of

    def counted(self, which, dx, dy):
        converted.append(which)
        return degrees_of(self, which, dx, dy)

    def frame() -> None:
        world.display({}, 2)
        for eye in ("both", "left", "right"):
            world.in_window("fix", 2, eye)
        world.signal(2)

    monkeypatch.setattr(Mapping, "degrees_of", counted)
    built = {(name, what) for name, what in built_on(frame) if "<locals>" not in name}

    assert converted == conversions
    assert world.tracker.latest is (whole if lost == "Left Right" else sample)
    assert built <= _ONCE_A_FRAME


# ---------------------------------------------------------------------------
# One position from one eye or both (the eye-calibration block's design, section 6; `eyes.Eyes`)
# ---------------------------------------------------------------------------

#: Each eye's map off by 0.4° across, so the two disagree by 0.8°, the left reading more.
_APART = ((0.4, 0.0), (-0.4, 0.0))


def _one_position(trial: Trial, payloads: list, frame_period: float, *, mapping=None,
                  source=None, tracker=None, **rule) -> "tuple[Tracked, Eyes]":
    """A world that takes one position by `eyes.Eyes`, its maps `_APART`, and those eyes."""
    eyes = Eyes(EyeRule(**rule), frame_period)
    eyes.new_trial()
    mapping = mapping or replace(_fitted_mapping(), offsets=_APART)
    source = source or Replay(payloads=[(0.0, payload) for payload in payloads])
    return Tracked(tracker or Tracker(), mapping, trial, frame_period, {}, source=source,
                   eyes=eyes), eyes


def _changes(eyes: Eyes) -> list:
    return [(change.frame, change.eyes, change.why) for change in eyes.changes()]


@pytest.mark.parametrize("gone", ["Left", "Right"])
def test_with_an_eye_lost_windows_and_the_detector_go_on_by_the_other(gone):
    """Both readers of gaze have the one position, on every frame: the two eyes' mean, and from the
    frame an eye is lost the other's corrected to it. It follows the eye left, at once."""
    payloads = ([_eyes(1.0, 0.0)] * 20 + [_eyes(1.0, 0.0, lost=gone)] * 20
                + [_eyes(5.0, 0.0, lost=gone)] * 20)
    world, eyes = _one_position(_holding("both"), payloads, 0.008)
    fed = _fed_to(world)
    for frame in range(1, 61):
        world.display({}, frame)
        where = (1.0 if frame <= 40 else 5.0, 0.0)
        assert world.gaze_cyclopean(frame) == pytest.approx(where, abs=1e-9)
        assert fed[-1] == world.gaze_cyclopean(frame) == (eyes.x, eyes.y)
        assert world.in_window("fix", frame) is (frame <= 40)
        assert world.signal(frame) == "ok"
    other = "right" if gone == "Left" else "left"
    assert _changes(eyes) == [(1, "both", "start"), (21, other, f"{gone.lower()} lost: no P4")]


def _fed_to(world: Tracked) -> list:
    """What `world`'s detector is given from now on, in order."""
    fed, accept = [], world.detector.accept

    def keeping(at, gaze_deg):
        fed.append(gaze_deg)
        return accept(at, gaze_deg)

    world.detector.accept = keeping
    return fed


@pytest.mark.parametrize("neither", ["marked lost", "no datagram"])
def test_neither_eye_holds_the_last_position_then_is_lost(neither):
    """From frame 11 no eye is seen. The position stands while it is younger than 0.05 s, six
    frames of 8 ms, and then there is none, never the center. One row, at the frame it began,
    whether the tracker said so or went quiet. Seen again from frame 31, they return on the 7th
    frame, and **until then the signal is still "lost"**: read as "ok" it would put gaze out of
    the window and score the animal a break."""
    payload = _eyes(1.0, 0.0, lost="Left Right") if neither == "marked lost" else ""
    world, eyes = _one_position(_holding("both"), [_eyes(1.0, 0.0)] * 10 + [payload] * 20
                                + [_eyes(1.0, 0.0)] * 10, 0.008)
    fed = _fed_to(world)
    for frame in range(1, 41):
        world.display({}, frame)
        held = frame <= 16 or frame >= 37
        assert world.signal(frame) == ("ok" if held else "lost"), frame
        assert world.in_window("fix", frame) is held
        assert world.gaze_cyclopean(frame) == (pytest.approx((1.0, 0.0), abs=1e-9) if held
                                               else None)
        assert fed[-1] == world.gaze_cyclopean(frame)
    assert _changes(eyes) == [(1, "both", "start"), (11, "none", "both lost"),
                              (37, "left", "left back"), (37, "both", "right back")]


def test_a_late_datagram_loses_neither_eye():
    """Every fifth datagram never comes, as a poll-based tracker's do not: neither eye is lost by
    it, so neither waits 0.05 s to return; and one eye's return is not begun again by it."""
    payloads = [_eyes(1.0, 0.0, lost="Right" if 20 <= n < 30 else "") if n % 5 else ""
                for n in range(60)]
    world, eyes = _one_position(_holding("both"), payloads, 0.008)
    for frame in range(1, 61):
        world.display({}, frame)
        assert world.signal(frame) == ("lost" if frame == 1 else "ok")
        if frame > 1:
            assert world.gaze_cyclopean(frame) == pytest.approx((1.0, 0.0), abs=1e-9)
    # Back on its 7th valid frame, 0.05 s being 6.25: datagrams 31 to 34 and 36 to 38.
    assert _changes(eyes) == [(1, "none", "start"), (2, "left", "left back"),
                              (2, "both", "right back"), (22, "left", "right lost: no P4"),
                              (39, "both", "right back")]


def test_a_single_late_datagram_does_not_begin_a_long_lost_eye_s_return_again():
    """Both eyes lost far longer than the staleness, then seen, every other datagram missing: the
    silence between two that come is short, so they return on the 7th that comes."""
    payloads = ([_eyes(1.0, 0.0)] * 5 + [_eyes(1.0, 0.0, lost="Left Right")] * 20
                + [_eyes(1.0, 0.0), ""] * 10)
    world, eyes = _one_position(_holding("both"), payloads, 0.008)
    for frame in range(1, 46):
        world.display({}, frame)
    assert _changes(eyes)[1:] == [(6, "none", "both lost"), (38, "left", "left back"),
                                  (38, "both", "right back")]


@pytest.mark.parametrize("which, other", [("right", "left"), ("left", "right")])
def test_a_window_naming_one_eye_gets_that_eye_or_nothing(which, other):
    """The eye named lost from frame 11: judged on its last position for 0.05 s and then on none,
    though the other eye is in the window and the one position with it. Its own position, never the
    corrected one."""
    world, _ = _one_position(_holding(which), [_eyes(1.0, 0.0)] * 10
                             + [_eyes(0.5, 0.0, lost=which.capitalize())] * 20, 0.008)
    for frame in range(1, 31):
        world.display({}, frame)
        assert world.in_window("fix", frame, which) is (frame <= 16)
        assert world.signal(frame) == ("ok" if frame <= 16 else "lost")
        assert world.in_window("fix", frame, other) and world.in_window("fix", frame)
        offset = _APART[0 if other == "left" else 1][0]
        assert world.gaze(other, frame) == pytest.approx(
            ((1.0 if frame <= 10 else 0.5) + offset, 0.0), abs=1e-9)


@pytest.mark.parametrize("fails", ["left", "right"])
def test_an_eye_whose_map_fails_or_is_missing_gives_no_position(fails):
    """A map that overflows loses its eye for `"map"`, as the world says it; an eye with no map is
    never used, and losing it changes nothing."""
    good = _fitted_mapping()
    datagram = json.loads(_payload(1.0, 0.0))
    datagram[fails.capitalize()]["CRs"][0]["X"] = 1e308
    other = "right" if fails == "left" else "left"
    world, eyes = _one_position(_holding("both"), [_payload(1.0, 0.0), json.dumps(datagram)], 0.008,
                                mapping=replace(good, **{fails: _overflowing_map()}))
    # Its ordinary reading, 300 camera units through a map of ten degrees each, is a number.
    for frame in (1, 2):
        world.display({}, frame)
    assert _changes(eyes) == [(1, "both", "start"), (2, other, f"{fails} lost: map")]

    world, eyes = _one_position(
        _holding("both"), [_eyes(1.0, 0.0, lost=fails.capitalize() if n % 2 else "")
                           for n in range(20)], 0.008, mapping=replace(good, **{fails: None}))
    for frame in range(1, 21):
        world.display({}, frame)
        assert world.gaze_cyclopean(frame) == pytest.approx((1.0, 0.0), abs=1e-9)
    assert _changes(eyes) == [(1, other, "start")]


@pytest.mark.parametrize("lost, outcome", [("Left", Outcome.CORRECT), ("Right", Outcome.CORRECT),
                                           ("Left Right", Outcome.TRACKER_LOST)])
def test_a_hold_goes_on_with_one_eye_and_ends_as_the_rig_s_loss_with_neither(lost, outcome):
    """**Through the trial loop**: an eye lost for good 0.1 s into a 0.3 s hold on both, which the
    animal keeps. Without `eyes`, either alone ends it `TRACKER_LOST`, as the stereoscope's
    always has."""
    payloads = [_eyes(0.0, 0.0, lost=lost if n >= 50 else "", frame=n) for n in range(400)]
    trial = _holding("both")
    world, _ = _one_position(trial, payloads, 0.002)

    assert run_trial(trial, world, 0.002, values={}, effects=Recorded()).outcome is outcome


def test_a_trial_reading_gaze_for_one_eye_and_for_both_needs_each():
    """The one position there, and the eye a window names gone: lost."""
    trial = Trial(start="s", windows=[Window("a", at=(0.0, 0.0), radius=2.0, on="s", eye="left"),
                                      Window("b", at=(0.0, 0.0), radius=2.0, on="s")],
                  states=[State("s", enter=[Show(Stimulus("s", at=(0.0, 0.0)))],
                                go=[On(After(1.0), Outcome.NO_RESPONSE)])])
    for gone, at_the_end in (("Left", "lost"), ("Right", "ok"), ("Left Right", "lost")):
        world, _ = _one_position(trial, [_eyes(0.0, 0.0)] * 10
                                 + [_eyes(0.0, 0.0, lost=gone)] * 20, 0.008)
        for frame in range(1, 31):
            world.display({}, frame)
        assert world.signal(30) == at_the_end


def test_a_world_refuses_eyes_it_cannot_use():
    """Eyes still holding another trial, whose difference between the eyes would carry over and
    whose changes would run on, and a world with no source, which settles nothing."""
    world, eyes = _one_position(_holding("both"), [_eyes(0.0, 0.0)], 0.008)
    world.display({}, 1)
    with pytest.raises(ValueError, match="new_trial"):
        Tracked(Tracker(), _fitted_mapping(), _holding("both"), 0.008, source=Replay(payloads=[]),
                eyes=eyes)
    eyes.new_trial()
    Tracked(Tracker(), _fitted_mapping(), _holding("both"), 0.008, source=Replay(payloads=[]),
            eyes=eyes)
    with pytest.raises(ValueError, match="source"):
        Tracked(Tracker(), _fitted_mapping(), _holding("both"), 0.008, eyes=eyes)
    with pytest.raises(ValueError, match="frame"):
        Tracked(Tracker(), _fitted_mapping(), _holding("both"), 0.004, source=Replay(payloads=[]),
                eyes=eyes)


@pytest.mark.parametrize("gone", ["Left", "Right"])
def test_without_eyes_the_stereoscope_is_as_it_was(gone):
    """No `eyes` given: with one eye lost, a window on both has the last whole sample for the
    staleness and then nothing, and the detector is fed that one mean and then nothing, though the
    eye still seen has moved."""
    world = Tracked(Tracker(), replace(_fitted_mapping(), offsets=_APART), _holding("both"), 0.008,
                    source=Replay(payloads=[(0.0, _eyes(1.0, 0.0))] * 10
                                  + [(0.0, _eyes(0.0, 1.0, lost=gone))] * 20))
    fed = _fed_to(world)
    for frame in range(1, 31):
        world.display({}, frame)
        assert world.in_window("fix", frame) is (frame <= 16)
        assert world.signal(frame) == ("ok" if frame <= 16 else "lost")
    assert fed[:16] == [pytest.approx((1.0, 0.0), abs=1e-9)] * 16 and fed[16:] == [None] * 14


# ---------------------------------------------------------------------------
# The collector, and the versioned map
# ---------------------------------------------------------------------------


def test_the_collector_fits_both_eyes_from_held_fixations():
    collector = Collector()
    for x, y in _targets():
        assert collector.accept((x, y), [parse(_payload(x, y), at=0.0)])

    left, right, findings = collector.fit()
    assert left is not None and right is not None
    # `_raw_for` is linear, which both maps carry exactly: a tie, and the straight line's (the
    # fit has chosen by the dots left out since 2026-12-12; it took the curved one wherever it could).
    assert left.model is Model.AFFINE
    assert findings == []
    assert left.n_points == 13


@pytest.mark.parametrize("raw", [1e200, 1e308])
def test_a_held_reading_too_large_for_the_map_s_basis_is_a_blocking_finding(raw):
    """**Calibration's fit never raises on one huge reading** (the review of 498460d and d932cb3,
    its M3): one held sample, among one target's two, whose left first Purkinje image reads
    `raw` across, finite, so parse keeps it. The second-order basis squares the vector past a
    float's range, and the fit raised `LinAlgError` with LAPACK's complaints on stderr. That eye
    now has no map and a blocking finding that says why, and the other eye is fitted as ever."""
    collector = Collector()
    for k, (x, y) in enumerate(_targets()):
        held = [parse(_payload(x, y), at=0.0), parse(_payload(x, y), at=0.0)]
        if k == 4:
            datagram = json.loads(_payload(x, y))
            datagram["Left"]["CRs"][0]["X"] = raw
            held[1] = parse(json.dumps(datagram), at=0.0)
            assert held[1] is not None, "a finite reading is a sample"
        assert collector.accept((x, y), held)

    left, right, findings = collector.fit()

    assert left is None and right is not None
    assert [(f.code, f.blocking) for f in findings if f.code.startswith("unusable-reading")] \
        == [("unusable-reading:left", True)]


def test_the_collector_tags_each_finding_by_eye_and_keeps_every_other_field(monkeypatch):
    """The engine B final review: the tag rebuilt each finding from its code, detail and
    blocking, so a warning came out accepted in no session kind."""
    said = "a warning fit_eye gives"
    warned = Finding("a-stand-in", said, blocking=False, accepted_in=NOT_RECORDING)
    monkeypatch.setattr("wl_xcon.calibration.fit_eye", lambda fixations, **_: (None, [warned]))

    _, _, findings = Collector().fit()

    assert findings == [
        Finding("a-stand-in:left", said, blocking=False, accepted_in=NOT_RECORDING),
        Finding("a-stand-in:right", said, blocking=False, accepted_in=NOT_RECORDING),
    ]


def test_the_collector_takes_each_eyes_valid_readings_alone():
    """A lost eye's images are no numbers (`eye.lost`): averaged in, one sample of a hold would take
    that eye's whole fit. The other eye's readings are all kept, an eye with too few is declined
    alone, and a target neither eye has is declined."""
    collector = Collector(minimum_samples=2)
    held = [parse(_eyes(2.0, 2.0), at=0.0), parse(_eyes(2.0, 2.0), at=0.0),
            parse(_eyes(5.0, 2.0, lost="Left"), at=0.0)]

    assert collector.accept((2.0, 2.0), held)
    assert collector.fixations("left")[0].raw == pytest.approx(_raw_for(2.0, 2.0))
    assert collector.fixations("right")[0].raw == pytest.approx(_raw_for(3.0, 2.0))

    assert collector.accept((4.0, 0.0), [parse(_eyes(4.0, 0.0, lost="Right"), at=0.0)] * 2)
    assert len(collector.fixations("left")) == 2 and len(collector.fixations("right")) == 1
    assert not collector.accept((6.0, 0.0), [parse(_eyes(6.0, 0.0, lost="Left Right"), at=0.0)] * 3)
    assert not Collector(0).accept((6.0, 0.0), [])


def test_a_target_worked_twice_still_counts_once():
    """`fit_eye` weights by target, so a target the scheduler happened to present
    twice would otherwise pull the fit toward wherever the animal was asked twice."""
    collector = Collector()
    for x, y in _targets():
        collector.accept((x, y), [parse(_payload(x, y), at=0.0)])
    collector.accept(_targets()[0], [parse(_payload(*_targets()[0]), at=0.0)])

    assert len(collector.fixations("left")) == 13


def test_a_target_with_too_few_samples_is_declined():
    collector = Collector(minimum_samples=3)
    assert not collector.accept((0.0, 0.0), [parse(_payload(0.0, 0.0), at=0.0)])
    assert collector.fixations("left") == ()


def test_the_collector_averages_the_samples_it_is_given():
    collector = Collector()
    collector.accept(
        (2.0, 2.0),
        [parse(_payload(1.0, 1.0), at=0.0), parse(_payload(3.0, 3.0), at=0.0)],
    )
    (fixation,) = collector.fixations("left")
    assert fixation.raw == pytest.approx(_raw_for(2.0, 2.0))


def test_the_map_is_versioned_and_every_change_is_logged():
    log = MappingLog(_targets())
    assert log.version == 0

    fitted = _fitted_mapping().left
    log.install(at=100.0, targets=_targets(), left=fitted, right=fitted, why="block 1")
    assert log.version == 1

    log.recenter(at=250.0, left=(0.5, -0.25), right=(0.5, -0.25), why="chair shifted")
    assert log.version == 2
    assert [c.why for c in log.changes] == ["block 1", "chair shifted"]
    assert [c.at for c in log.changes] == [100.0, 250.0]

    # Reconstructible after the fact, which is the point of keeping versions.
    assert log.at_version(1).offsets == ((0.0, 0.0), (0.0, 0.0))
    assert log.at_version(2).offsets == ((0.5, -0.25), (0.5, -0.25))


def test_recentering_shifts_gaze_without_refitting():
    fitted = _fitted_mapping().left
    log = MappingLog(_targets())
    log.install(at=0.0, targets=_targets(), left=fitted, right=fitted)
    before = Tracked(_tracker_at(3.0, 3.0), log.current, calibration, 0.008)
    assert before.gaze("left", 0) == pytest.approx((3.0, 3.0), abs=1e-6)

    log.recenter(at=1.0, left=(0.5, -0.25), right=(0.5, -0.25))
    after = Tracked(_tracker_at(3.0, 3.0), log.current, calibration, 0.008)
    assert after.gaze("left", 0) == pytest.approx((3.5, 2.75), abs=1e-6)
    # The coefficients themselves are untouched, so the correction is reversible.
    assert log.current.left.x == fitted.x


def test_recentering_replaces_rather_than_accumulates():
    """Two recenterings are two statements about where the animal is now. The
    second was measured against gaze the first had already corrected, so adding
    them applies the first twice."""
    fitted = _fitted_mapping().left
    log = MappingLog(_targets())
    log.install(at=0.0, targets=_targets(), left=fitted, right=fitted)
    log.recenter(at=1.0, left=(0.5, 0.0), right=(0.5, 0.0))
    log.recenter(at=2.0, left=(0.2, 0.0), right=(0.2, 0.0))

    world = Tracked(_tracker_at(3.0, 3.0), log.current, calibration, 0.008)
    assert world.gaze("left", 0) == pytest.approx((3.2, 3.0), abs=1e-6)


def test_a_refit_drops_the_offset():
    """A recentering describes a chair position under the map it was measured
    against. Carrying it across a refit applies a correction the new fit already
    contains."""
    fitted = _fitted_mapping().left
    log = MappingLog(_targets())
    log.install(at=0.0, targets=_targets(), left=fitted, right=fitted)
    log.recenter(at=1.0, left=(3.0, 3.0), right=(3.0, 3.0))
    log.install(at=2.0, targets=_targets(), left=fitted, right=fitted, why="block 2")

    assert log.current.offsets == ((0.0, 0.0), (0.0, 0.0))


def test_recentering_without_a_map_is_refused():
    with pytest.raises(ValueError, match="no map to recenter"):
        MappingLog(_targets()).recenter(at=1.0, left=(1.0, 0.0))


def test_a_name_that_is_no_eye_is_refused_by_the_map():
    """`Mapping` converts for `"left"` or `"right"` and refuses any other name, in the trial
    loop's form (`degrees_of`, the vector as its two numbers) and the pair's, by its own message
    (`calibration._not_an_eye`, which builds it as it raises; XC-414)."""
    mapping = _fitted_mapping()

    with pytest.raises(ValueError, match="'cyclops' is not an eye"):
        mapping.degrees_of("cyclops", 300.0, 230.0)
    with pytest.raises(ValueError, match="'cyclops' is not an eye"):
        mapping.degrees("cyclops", (300.0, 230.0))


def test_the_offset_is_folded_into_the_file_because_their_schema_has_no_room():
    """Their model forbids fields it does not declare, so a recentered map has to
    reach the file as coefficients. Folding into the constant is exact for an
    additive offset; what is lost is that a recentering happened, and that survives
    in the change log."""
    fitted = _fitted_mapping().left
    log = MappingLog(_targets())
    log.install(at=0.0, targets=_targets(), left=fitted, right=fitted)
    log.recenter(at=1.0, left=(0.5, -0.25), right=(0.0, 0.0))

    written = log.current.as_calibration()
    assert written.left.x[0] == pytest.approx(fitted.x[0] + 0.5)
    assert written.left.y[0] == pytest.approx(fitted.y[0] - 0.25)
    assert written.left.x[1:] == fitted.x[1:]
    assert written.right.x[0] == pytest.approx(fitted.x[0])
    assert written.mapping_version == 2


# ---------------------------------------------------------------------------
# A whole calibration block, from scheduled targets to an installed map
# ---------------------------------------------------------------------------


def test_a_whole_calibration_block_produces_an_installed_map():
    """Every piece of P6 at once: the scheduler walks the constellation, the task
    scores each target from replayed gaze, the collector averages what was held, the
    fit runs, and the result is installed as a new mapping version.

    This is the shape the `taskd` driver has to take, written as a test because
    `taskd` is still a spine and wiring a calibration block into a real session is
    P4b's. Until then this is what says the pieces compose -- each was tested alone,
    and alone none of them proves an animal's gaze becomes a map.
    """
    frame_period = 0.008
    block = Block(
        name="calibration",
        conditions=conditions(
            GEOMETRY, window_deg=3.0, hold_s=0.1, acquisition_s=1.0,
            luminance_cd_m2=40.0, repeats=2
        ),
    )
    scheduler = Scheduler(blocks=[block], seed=11)
    collector = Collector()
    log = MappingLog(_targets())

    # Version 0 maps nothing, so the block cannot be scored through the map it is
    # about to produce. A calibration window is sized for that: wide enough to admit
    # gaze that is wrong by the amount calibration is about to correct.
    bootstrap = _fitted_mapping()

    trials = 0
    while not scheduler.finished and trials < 200:
        condition = scheduler.next_trial()
        trials += 1
        target = (condition.values["target_x"], condition.values["target_y"])
        world = Tracked(
            Tracker(),
            bootstrap,
            calibration,
            frame_period,
            condition.values,
            source=Replay(payloads=[(0.0, _payload(*target, frame=n)) for n in range(400)]),
        )
        result = run_trial(calibration, world, frame_period, values=condition.values,
                           effects=Recorded())
        scheduler.record(condition.name, result.outcome)

        # Only trials the task paid for contribute. A fixation the task would not
        # reward is not one to calibrate against.
        if result.outcome is Outcome.CORRECT:
            collector.accept(target, [parse(_payload(*target), at=0.0)])

    assert scheduler.finished
    assert trials == 26, "thirteen targets, twice each"

    left, right, findings = collector.fit(tested_eccentricity_deg=16.0)
    assert left is not None and right is not None
    assert [f for f in findings if f.blocking] == []
    assert left.model is Model.AFFINE, "a linear signal, which both maps carry: the tie's"
    assert left.n_points == 13, "a target worked twice contributes one pairing"

    installed = log.install(at=42.0, targets=_targets(), left=left, right=right,
                            why="calibration block")
    assert installed.version == 1
    assert log.changes[0].why == "calibration block"

    # And the installed map is the one a later trial would be scored through.
    scored = Tracked(_tracker_at(6.0, -4.0), log.current, calibration, frame_period)
    assert scored.mapping_version == 1
    assert scored.gaze("left", 0) == pytest.approx((6.0, -4.0), abs=1e-6)


# ---------------------------------------------------------------------------
# A whole session, not a composition test
# ---------------------------------------------------------------------------
#
# The test above composes every piece by hand and its docstring says it is "the
# shape the `taskd` driver has to take". That was true and it is not a driver: a
# session never ran a calibration block, and nothing wrote the map at close, so the
# artifact `wl-preproc` reads existed only as bytes a test could produce.


def _calibration_bounds() -> Bounds:
    return Bounds(
        subject="testmonk",
        ceilings={
            "reward_correct": Ceiling(value=0.05, maximum=0.20, unit="mL"),
            # The calibration's own reward, half the correct one (the eye-calibration block's
            # design §11).
            "reward_calibration": Ceiling(value=0.025, maximum=0.20, unit="mL"),
            # The session's one duration ceiling (PI, 2026-09-19). A calibration
            # block is twenty-six trials of at most a second and a half, so this
            # admits them several times over -- and still bounds a scheduler whose
            # counters stop advancing, which since `max_trials` went is the only
            # backstop a criterion-free block has besides its own quota. It is read
            # on the wall since P4d-2a (spec §10), so these sessions are given a
            # wall that follows their frames (`_marked`); against this host's own
            # clock it would bound nothing for ten real minutes.
            "out_of_cage": Ceiling(value=600.0, maximum=600.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=20.0, unit="mL")},
    )


#: The wall instant these sessions start at, in POSIX seconds. Only differences
#: from it matter.
WALL_NOW = 1_700_000_000.0


def _marked(session: Session) -> Session:
    """The marks a `RIG_FIXED` session needs, on a wall that follows its frames.

    Every welfare duration is read on the wall since P4d-2a (spec §10), and both
    marks are wall instants. The wall is `WALL_NOW` plus the session's frame clock,
    so the out-of-cage ceiling above still ends a runaway block on simulated seconds
    -- the same arrangement `tests/test_taskd.py`'s `_session` makes.
    """
    session.wall_clock = lambda: WALL_NOW + session.now()
    session.left_cage(at=session.wall_now())
    session.head_fixed(at=session.wall_now())
    return session


def _calibration_session(tmp_path, repeats: int = 2):
    frame_period = 0.008
    block = Block(
        name="calibration",
        conditions=conditions(
            GEOMETRY, window_deg=3.0, hold_s=0.1, acquisition_s=1.0,
            luminance_cd_m2=40.0, repeats=repeats
        ),
    )
    driver = Calibrating(
        bootstrap=_fitted_mapping(),
        log=MappingLog(_targets()),
        frame_period=frame_period,
        replay=lambda target: [
            (0.0, _payload(*target, frame=n)) for n in range(400)
        ],
    )
    spec = SessionSpec(
        task="tasks/calibration.py",
        allocation="tasks/allocation.py",
        root=tmp_path,
        session_id="2027-01-14_01",
        subject="testmonk",
        trials=0,
        frame_period=frame_period,
        seed=11,
        values={"cal_window": 3.0, "fix_acquisition": 1.0, "cal_hold": 0.1},
        bounds=_calibration_bounds(),
        already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED,
        geometry=DIRECT,
        session_kind="training",
        calibration=SRGB,
        blocks=[block],
    )
    session = Session(
        spec,
        card=Card(),
        pump=Pump(),
        world=driver.world,
        observe=driver.observe,
    )
    return _marked(session), driver


def test_a_session_runs_the_calibration_block_and_installs_the_map(tmp_path):
    """The exit condition P6 left open. A session -- with its ceilings, its record
    and its event stream -- walks the constellation and ends with a map installed."""
    session, driver = _calibration_session(tmp_path)

    session.run()
    mapping, findings = driver.install(at=42.0, tested_eccentricity_deg=16.0)

    assert session.stopped_because == "every block is finished"
    assert [f for f in findings if f.blocking] == []
    assert mapping.version == 1
    assert mapping.left is not None and mapping.left.n_points == 13


@_contract
def test_a_calibration_session_writes_the_file_wl_preprocs_reader_accepts(tmp_path):
    """`GazeCalibration.to_yaml` already produced the right bytes; nothing put them
    on disk under a session. Round-tripped through their real reader below, because a
    file we believe is readable is not the claim worth making."""
    session, driver = _calibration_session(tmp_path)
    session.run()
    driver.install(at=42.0, tested_eccentricity_deg=16.0)

    written = driver.write(session.directory)

    assert written == tmp_path / "2027-01-14_01" / "xcon" / "eye_calibration.yaml"
    assert _read_their_map(written) is not None


def test_only_trials_the_task_paid_for_reach_the_fit(tmp_path):
    """A fixation the task would not reward is not one to calibrate against, and the
    session is now what enforces that rather than a test doing it by hand."""
    session, driver = _calibration_session(tmp_path)

    census = session.run()

    assert driver.collected == census.outcomes[Outcome.CORRECT]
    assert driver.collected > 0


def test_a_calibration_session_is_paid_and_counted_like_any_other(tmp_path):
    """Calibration is a block, not an exception. The animal works and is paid, and
    the day's total counts it -- so calibration work counts toward the day's floor
    rather than being unpaid setup."""
    session, _ = _calibration_session(tmp_path)

    census = session.run()

    assert session.welfare.deliveries == census.outcomes[Outcome.CORRECT]
    assert session.welfare.total_today() > 0.0


def test_the_fit_uses_the_hold_and_not_the_whole_trial(tmp_path):
    """A calibration trial *begins* with the animal looking somewhere else -- that is
    what `Entered("cal")` waits for. Averaging every sample the trial saw would drag
    each target toward wherever gaze happened to start, by an amount that depends on
    how long acquisition took, and the resulting map would be wrong in a way no
    conditioning or extent check can see."""
    frame_period = 0.008
    hold_s = 0.1

    def replay(target):
        """Fifty frames looking 8.5 deg off this target, then at it.

        Relative to the target rather than at a fixed point, because a fixed one
        lands inside *some* target's 3 deg window and that trial's hold would then
        be satisfied by gaze that never moved -- which would make this test pass for
        a reason that has nothing to do with the slice under test.
        """
        away = (target[0] + 6.0, target[1] + 6.0)
        payloads = [(0.0, _payload(*away, frame=n)) for n in range(50)]
        payloads += [(0.0, _payload(*target, frame=n)) for n in range(50, 400)]
        return payloads

    driver = Calibrating(
        bootstrap=_fitted_mapping(),
        log=MappingLog(_targets()),
        frame_period=frame_period,
        replay=replay,
    )
    spec = SessionSpec(
        task="tasks/calibration.py",
        allocation="tasks/allocation.py",
        root=tmp_path,
        session_id="2027-01-14_01",
        subject="testmonk",
        trials=0,
        frame_period=frame_period,
        seed=11,
        values={"cal_window": 3.0, "fix_acquisition": 1.0, "cal_hold": hold_s},
        bounds=_calibration_bounds(),
        already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED,
        geometry=DIRECT,
        session_kind="training",
        calibration=SRGB,
        blocks=[
            Block(
                name="calibration",
                conditions=conditions(
                    GEOMETRY, window_deg=3.0, hold_s=hold_s, acquisition_s=1.0,
                    luminance_cd_m2=40.0, repeats=1
                ),
            )
        ],
    )
    session = _marked(
        Session(spec, card=Card(), pump=Pump(), world=driver.world,
                observe=driver.observe)
    )

    session.run()
    mapping, findings = driver.install(at=1.0, tested_eccentricity_deg=16.0)

    assert [f for f in findings if f.blocking] == []
    # The camera is affine, so a map fit from the held samples alone recovers gaze
    # exactly. Samples from before acquisition would show up here as error.
    world = Tracked(_tracker_at(6.0, -4.0), mapping, calibration, frame_period)
    assert world.gaze("left", 0) == pytest.approx((6.0, -4.0), abs=1e-6)


def test_a_window_whose_center_is_a_polar_position_holds_gaze_by_true_visual_angle():
    """A window written as its eccentricity and direction (the PI, 2026-10-19), here 20° out at
    120° by its settings, is scored where that position is: gaze 1.99° from it in true visual
    angle is inside its 2° radius and 2.01° is outside, in any direction."""
    from wl_xcon.task import After, Disc, Hold, On, Outcome, P, Polar, Show, State, Stimulus
    from wl_xcon.task import Trial, Window

    trial = Trial(
        start="on",
        windows=[Window("w", at=Polar(P("ecc"), P("dir")), radius=2.0, on="s")],
        states=[State("on", enter=[Show(Stimulus("s", at=Polar(P("ecc"), P("dir"))))],
                      go=[On(Hold("w", 0.1), Outcome.CORRECT), On(After(1.0), Outcome.ABORT)])],
    )
    values = {"ecc": 20.0, "dir": 120.0}
    t = math.tan(math.radians(20.0))
    center = (math.degrees(math.atan(t * math.cos(math.radians(120.0)))),
              math.degrees(math.atan(t * math.sin(math.radians(120.0)))))
    mapping = _fitted_mapping()
    for turn in (0.0, 45.0, 90.0, 200.0):
        toward = (center[0], center[1] + 10.0)
        inside = Tracked(_tracker_at(*_away(center, 1.99, toward, turn)), mapping, trial, 0.008,
                         values)
        outside = Tracked(_tracker_at(*_away(center, 2.01, toward, turn)), mapping, trial, 0.008,
                          values)
        assert inside.in_window("w", frame=0) and not outside.in_window("w", frame=0)


# ---------------------------------------------------------------------------
# An array's object windows follow an `Update` that moves it (XC-402)
# ---------------------------------------------------------------------------
#
# Each object's window is where the object is drawn (STE-28), so an `Update` that moves an array
# -- its position, as a pair, as eccentricity and direction or as a setting; its ring's radius;
# its rotation; its set size; which object is its target -- moves the windows with it, from the
# frame the display first carries the change. Until 2026-10-27 they stayed where the array's
# `Show` had put it for the whole trial, and the animal was scored where the objects had been.
# Gaze is placed where `screen` draws each object, never where the windows are built: the windows
# are what is under test.

#: Four 0.5° discs on a 3° ring, object 1 the target. With 1° windows, neighbors' windows are
#: 4.24° apart and never touch.
_DISC = Disc(size=0.5, color=Gray(40.0))
_RING = Array(n=4, radius=3.0, target=1, looks=_DISC, among=_DISC)
_FRAME = 0.008
_HOLD = 0.05


def _drawn(stimulus: Stimulus, values: dict, trial: Trial) -> dict:
    """Where `screen` draws each of an array stimulus's objects, by name, in direct view."""
    shown = screen.resolve({stimulus.name: stimulus}, values, trial, DIRECT, frame_period=_FRAME)
    return {item.name: item.at_left for item in shown.items}


def _moved(shown: Stimulus, update: Update) -> Stimulus:
    """The stimulus as the display carries it after `update`, made as `run._apply` makes it."""
    return replace(shown, **update.changes())


def _apart(p, q) -> float:
    """The angle at the eye between two positions, from their directions."""
    a, b = _direction(*p), _direction(*q)
    return math.degrees(math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b))))))


def _then_moved(shown: Stimulus, update: Update, held: str = "search.1", before=None,
                scored_as: Outcome = Outcome.CORRECT, windows=None, waits: float = 0.5) -> Trial:
    """`shown`, moved by `update` once `before` fires (0.04 s by default) within `waits`, or else
    `NO_FIXATION`; then 0.5 s for a `_HOLD` on `held`, scored `scored_as`, or else
    `NO_RESPONSE`."""
    return Trial(
        start="shown",
        windows=windows or [ObjectWindows(of="search", radius=1.0)],
        states=[
            State("shown", enter=[Show(shown)],
                  go=[On(before or After(0.04), "moved"), On(After(waits), Outcome.NO_FIXATION)]),
            State("moved", enter=[update],
                  go=[On(Hold(held, _HOLD), scored_as), On(After(0.5), Outcome.NO_RESPONSE)]),
        ],
    )


def _run(trial: Trial, values: dict, gaze: list, eyes: "list | None" = None):
    """The trial through the loop, gaze held at `gaze[k]` on frame k + 1 (and the right eye at
    `eyes[k]` when given), through the parser, the tracker, a fitted map and `Tracked`."""
    payloads = []
    for n, at in enumerate(gaze):
        payload = json.loads(_payload(*at, frame=n))
        if eyes is not None:
            payload["Right"] = json.loads(_payload(*eyes[n], frame=n))["Right"]
        payloads.append((0.0, json.dumps(payload)))
    world = Tracked(Tracker(), _fitted_mapping(), trial, _FRAME, values,
                    source=Replay(payloads=payloads))
    return run_trial(trial, world, _FRAME, values=values, effects=Recorded())


#: Each way an `Update` moves an array without changing its objects: the array shown, the update,
#: and the settings the trial runs with.
_MOVES = {
    "to another x-y position": (
        Stimulus("search", at=(0.0, 0.0), looks=_RING), Update("search", at=(10.0, 5.0)), {}),
    "to another eccentricity and direction, by its settings": (
        Stimulus("search", at=Polar(5.0, 30.0), looks=_RING),
        Update("search", at=Polar(P("ecc"), P("dir"))), {"ecc": 12.0, "dir": 200.0}),
    "to a position one setting holds whole": (
        Stimulus("search", at=(0.0, 0.0), looks=_RING), Update("search", at=P("where")),
        {"where": Polar(8.0, 135.0)}),
    "its ring grown": (
        Stimulus("search", at=(4.0, -2.0), looks=_RING),
        Update("search", looks=replace(_RING, radius=7.0)), {}),
    "rotated": (
        Stimulus("search", at=(4.0, -2.0), looks=_RING),
        Update("search", looks=replace(_RING, phase=90.0)), {}),
    "to an array a setting holds": (
        Stimulus("search", at=(4.0, -2.0), looks=_RING), Update("search", looks=P("ring")),
        {"ring": replace(_RING, radius=6.0, phase=45.0)}),
}


def _object_1(move: str):
    """A move's trial, its settings, and where object 1 is drawn before and after it."""
    shown, update, values = _MOVES[move]
    trial = _then_moved(shown, update)
    old = _drawn(shown, values, trial)["search.1"]
    new = _drawn(_moved(shown, update), values, trial)["search.1"]
    assert _apart(old, new) > 2.0, "the move must take the window off where it was"
    return trial, values, old, new


@pytest.mark.parametrize("move", list(_MOVES))
def test_an_array_s_object_windows_follow_an_update_that_moves_it(move):
    """After the update, gaze where object 1 is now drawn holds its window. Until 2026-10-27 it
    held nothing there (XC-402)."""
    trial, values, _, new = _object_1(move)

    assert _run(trial, values, [new] * 200).outcome is Outcome.CORRECT


@pytest.mark.parametrize("move", list(_MOVES))
def test_after_the_update_an_object_s_old_place_holds_nothing(move):
    """After the update, gaze where object 1 was drawn holds no window: until 2026-10-27 the
    animal was scored there, looking at where the object had been (XC-402)."""
    trial, values, old, _ = _object_1(move)

    assert _run(trial, values, [old] * 200).outcome is Outcome.NO_RESPONSE


def test_before_the_update_the_windows_are_where_the_array_was_shown():
    """The in-between: gaze held where object 1 is shown completes the first hold, and the update
    follows; held then where the update draws it, the second completes too. Gaze stays where the
    object was shown for as long as the first hold is waited for (0.07 s), too short a time after
    the update for a second hold there."""
    shown, update, values = _MOVES["to another x-y position"]
    trial = _then_moved(shown, update, before=Hold("search.1", _HOLD), waits=0.07)
    old = _drawn(shown, values, trial)["search.1"]
    new = _drawn(_moved(shown, update), values, trial)["search.1"]

    result = _run(trial, values, [old] * math.ceil(0.07 / _FRAME) + [new] * 200)

    assert result.visited == ("shown", "moved")
    assert result.outcome is Outcome.CORRECT


def test_the_windows_move_on_the_frame_the_display_first_carries_the_update():
    """Not a frame after: with gaze already where object 1 is going, `Entered` on it fires on the
    frame the loop records the update as first shown (`Result.changed`). That frame is `moved`'s
    first, where since 2026-11-16 an eye already inside a window has entered it (EYE-30), so a
    window switched a frame early would fire it there too: **not a frame before** is the next
    test's, `Exited` being an edge against the frame before still."""
    shown, update, values = _MOVES["to another x-y position"]
    trial = Trial(
        start="shown",
        windows=[ObjectWindows(of="search", radius=1.0)],
        states=[
            State("shown", enter=[Show(shown)], go=[On(After(0.04), "moved")]),
            State("moved", enter=[update], go=[On(Entered("search.1"), Outcome.CORRECT),
                                               On(After(0.5), Outcome.NO_RESPONSE)]),
        ],
    )
    new = _drawn(_moved(shown, update), values, trial)["search.1"]

    result = _run(trial, values, [new] * 200)

    assert result.outcome is Outcome.CORRECT
    assert result.frames == result.changed[0].frame


def test_gaze_left_where_an_object_was_has_exited_it_on_the_frame_it_moves():
    """The other edge of the same frame: gaze that stays where object 1 was shown is inside its
    window until the update and has left it, an `Exited`, on the frame the update is first shown,
    though the eye never moved (EYE-29)."""
    shown, update, values = _MOVES["to another x-y position"]
    trial = Trial(
        start="shown",
        windows=[ObjectWindows(of="search", radius=1.0)],
        states=[
            State("shown", enter=[Show(shown)], go=[On(After(0.04), "moved")]),
            State("moved", enter=[update], go=[On(Exited("search.1"), Outcome.FIXATION_BREAK),
                                               On(After(0.5), Outcome.NO_RESPONSE)]),
        ],
    )
    old = _drawn(shown, values, trial)["search.1"]

    result = _run(trial, values, [old] * 200)

    assert result.outcome is Outcome.FIXATION_BREAK
    assert result.frames == result.changed[0].frame


@pytest.mark.parametrize("before, after, at, outcome", [
    (4, 8, "after", Outcome.WRONG_TARGET),
    (8, 4, "before", Outcome.NO_RESPONSE),
], ids=["an object only the larger set has", "an object the smaller set no longer has"])
def test_an_update_of_set_size_moves_the_objects_and_who_the_distractors_are(
        before, after, at, outcome):
    """Object 5 exists in an eight-object array and not in a four-object one: gaze where an
    update to eight draws it holds `search.distractor`, and gaze where an update to four took it
    from holds nothing."""
    shown = Stimulus("search", at=(0.0, 0.0), looks=replace(_RING, n=before))
    update = Update("search", looks=replace(_RING, n=after))
    trial = _then_moved(shown, update, held="search.distractor",
                        scored_as=Outcome.WRONG_TARGET)
    drawn = _drawn(shown if at == "before" else _moved(shown, update), {}, trial)["search.5"]

    assert _run(trial, {}, [drawn] * 200).outcome is outcome


def test_an_object_a_smaller_set_no_longer_has_holds_nothing_where_it_was():
    """Object 5 of eight, named directly rather than through an alias: after an update to four
    objects it has no window, and gaze where it was drawn holds nothing (the review's R1). Kept
    from the eight-object placement, it would still hold gaze there."""
    shown = Stimulus("search", at=(0.0, 0.0), looks=replace(_RING, n=8))
    update = Update("search", looks=_RING)
    trial = _then_moved(shown, update, held="search.5")

    assert _run(trial, {}, [_drawn(shown, {}, trial)["search.5"]] * 200).outcome is \
        Outcome.NO_RESPONSE


def test_two_updates_in_turn_place_the_windows_where_both_put_the_objects():
    """Moved by one update and its ring grown by a later one: the windows are where both put
    the objects, an update's position paired with another update's appearance (the review's R4),
    not where the move alone did."""
    shown = Stimulus("search", at=(0.0, 0.0), looks=_RING)
    move, grow = Update("search", at=(10.0, 5.0)), Update("search", looks=replace(_RING, radius=7.0))
    trial = Trial(
        start="shown",
        windows=[ObjectWindows(of="search", radius=1.0)],
        states=[
            State("shown", enter=[Show(shown)], go=[On(After(0.024), "moved")]),
            State("moved", enter=[move], go=[On(After(0.024), "grown")]),
            State("grown", enter=[grow], go=[On(Hold("search.1", _HOLD), Outcome.CORRECT),
                                             On(After(0.5), Outcome.NO_RESPONSE)]),
        ],
    )
    both = _drawn(_moved(_moved(shown, move), grow), {}, trial)["search.1"]

    result = _run(trial, {}, [both] * 200)

    assert result.visited == ("shown", "moved", "grown")
    assert result.outcome is Outcome.CORRECT


@pytest.mark.parametrize("on, outcome", [
    ("search.3", Outcome.CORRECT), ("search.1", Outcome.NO_RESPONSE),
], ids=["the new target", "the old target"])
def test_an_update_that_changes_the_target_moves_what_holds_the_target(on, outcome):
    """The objects stay where they are and object 3 becomes the target: a hold on
    `search.target` is then a hold on object 3, and no longer on object 1."""
    shown = Stimulus("search", at=(0.0, 0.0), looks=_RING)
    update = Update("search", looks=replace(_RING, target=3))
    trial = _then_moved(shown, update, held="search.target")

    assert _run(trial, {}, [_drawn(shown, {}, trial)[on]] * 200).outcome is outcome


def test_a_saccade_to_the_target_is_scored_where_an_update_made_it_the_target():
    """`SaccadeTo` asks the world about the target by its alias's own name, so the world's own
    reading of `search.target` must follow the update, not only the loop's membership."""
    ring = replace(_RING, radius=8.0)
    shown = Stimulus("search", at=(0.0, 0.0), looks=ring)
    update = Update("search", looks=replace(ring, target=3))
    trial = Trial(
        start="shown",
        windows=[ObjectWindows(of="search", radius=2.0)],
        states=[
            State("shown", enter=[Show(shown)], go=[On(After(0.02), "moved")]),
            State("moved", enter=[update], go=[On(SaccadeTo("search.target"), Outcome.CORRECT),
                                               On(After(0.6), Outcome.NO_RESPONSE)]),
        ],
    )
    to = _drawn(_moved(shown, update), {}, trial)["search.3"]
    world = Tracked(Tracker(), _fitted_mapping(), trial, 0.002, {},
                    source=_saccade_source(dwell=120, steps=10, to=to))

    result = run_trial(trial, world, 0.002, values={}, effects=Recorded())

    assert result.outcome is Outcome.CORRECT


def test_an_object_window_an_update_adds_scores_the_eye_its_family_declares():
    """A family scoring the left eye scores it in an object only the update draws: the left eye
    on object 5 holds it while the right looks 6° away, where their mean would not."""
    shown = Stimulus("search", at=(0.0, 0.0), looks=_RING)
    update = Update("search", looks=replace(_RING, n=8))
    trial = _then_moved(shown, update, held="search.5",
                        windows=[ObjectWindows(of="search", radius=1.0, eye="left")])
    left = _drawn(_moved(shown, update), {}, trial)["search.5"]
    right = (left[0] + 6.0, left[1])

    assert _run(trial, {}, [left] * 200, eyes=[right] * 200).outcome is Outcome.CORRECT


def test_an_array_shown_twice_is_scored_where_each_show_draws_it():
    """Hidden and shown again elsewhere: each presentation's windows are where it is drawn. Built
    once from the `Show`, they were where the last `Show` in the task put it, for every one. Gaze
    stays where object 1 is first shown for as long as the first presentation waits for it."""
    first = Stimulus("search", at=(0.0, 0.0), looks=_RING)
    second = replace(first, at=(10.0, 5.0))
    trial = Trial(
        start="first",
        windows=[ObjectWindows(of="search", radius=1.0)],
        states=[
            State("first", enter=[Show(first)], go=[On(Hold("search.1", _HOLD), "gone"),
                                                    On(After(0.1), Outcome.NO_FIXATION)]),
            State("gone", enter=[Hide("search")], go=[On(After(0.016), "second")]),
            State("second", enter=[Show(second)], go=[On(Hold("search.1", _HOLD), Outcome.CORRECT),
                                                      On(After(0.5), Outcome.NO_RESPONSE)]),
        ],
    )
    at_first = _drawn(first, {}, trial)["search.1"]
    at_second = _drawn(second, {}, trial)["search.1"]

    result = _run(trial, {}, [at_first] * math.ceil(0.1 / _FRAME) + [at_second] * 200)

    assert result.visited == ("first", "gone", "second")
    assert result.outcome is Outcome.CORRECT


def test_an_update_that_draws_no_array_leaves_the_windows_where_the_objects_were_drawn():
    """An appearance that is not an array -- here `Blank` -- draws no objects, so their windows
    have nowhere new to go: they stay where the objects were last drawn, as they do when the
    array is hidden, and not where the array was first shown."""
    shown, moving, values = _MOVES["to another x-y position"]
    trial = Trial(
        start="shown",
        windows=[ObjectWindows(of="search", radius=1.0)],
        states=[
            State("shown", enter=[Show(shown)], go=[On(After(0.024), "moved")]),
            State("moved", enter=[moving], go=[On(After(0.024), "blanked")]),
            State("blanked", enter=[Update("search", looks=Blank())],
                  go=[On(Hold("search.1", _HOLD), Outcome.CORRECT),
                      On(After(0.5), Outcome.NO_RESPONSE)]),
        ],
    )
    new = _drawn(_moved(shown, moving), values, trial)["search.1"]

    result = _run(trial, values, [new] * 200)

    assert result.visited == ("shown", "moved", "blanked")
    assert result.outcome is Outcome.CORRECT


# ---------------------------------------------------------------------------
# A saccade to an array's distractor is one to any distractor, wherever it is
# ---------------------------------------------------------------------------
#
# `SaccadeTo` reaches the world directly (`World.happened`), so `Tracked` itself must judge an
# alias by the objects it names, each with its own eye. Until 2026-10-27 it judged
# `<of>.distractor` by a stand-in window at the target, so on a rig `WRONG_TARGET` was
# unreachable in the reference search task, a saccade to a distractor and then a corrective one to
# the target was rewarded, and a task listing the distractor edge first punished a saccade to the
# target. The simulated animal has no geometry, so no census could see it. The reference search
# task is run here whole, its settings below; its objects are drawn in grays, since where they are
# does not depend on their color.

_SEARCH_FRAME = 0.002
_SEARCH = {
    "fix_acquisition": 1.0, "fix_hold": 0.1, "response_deadline": 0.8, "target_hold": 0.1,
    "fix_window": 2.0, "object_window": 1.0, "array_eccentricity": 8.0, "set_size": 4,
    "target_index": 1, "array_rotation": 0.0, "fix_luminance": 40.0,
    "target_appearance": Disc(size=1.0, color=Gray(30.0)),
    "distractor_appearance": Disc(size=1.0, color=Gray(20.0)),
}


def _saccades(*to, dwell: int = 200, steps: int = 10, stay: int = 100, seed: int = 5,
              right: "tuple[float, float]" = (0.0, 0.0)) -> Replay:
    """Payloads that fixate the origin for `dwell` frames, then saccade to each point of `to` in
    turn, `steps` frames each, staying `stay` frames at each but the last, where they stay; the
    right eye `right` degrees from the left throughout."""
    rng = random.Random(seed)
    path, at = [(0.0, 0.0)] * dwell, (0.0, 0.0)
    for k, point in enumerate(to):
        path += [(at[0] + (point[0] - at[0]) * j / steps, at[1] + (point[1] - at[1]) * j / steps)
                 for j in range(1, steps + 1)]
        path += [point] * (stay if k < len(to) - 1 else 600)
        at = point
    payloads = []
    for n, (x, y) in enumerate(path):
        x, y = x + rng.gauss(0, 0.02), y + rng.gauss(0, 0.02)
        payload = json.loads(_payload(x, y, frame=n))
        payload["Right"] = json.loads(_payload(x + right[0], y + right[1], frame=n))["Right"]
        payloads.append((0.0, json.dumps(payload)))
    return Replay(payloads=payloads)


def _searched(*to, distractor_first: bool = False):
    """`tasks/visual_search`'s trial through the loop, gaze saccading to each of `to` in turn."""
    from tasks.visual_search import search

    if distractor_first:
        states = [replace(s, go=[s.go[1], s.go[0], *s.go[2:]]) if s.name == "array_on" else s
                  for s in search.states]
        search = replace(search, states=states)
    world = Tracked(Tracker(), _fitted_mapping(), search, _SEARCH_FRAME, _SEARCH,
                    source=_saccades(*to))
    effects = Recorded()
    return run_trial(search, world, _SEARCH_FRAME, values=_SEARCH, effects=effects), effects


def _search_drawn() -> dict:
    from tasks.visual_search import ARRAY, search

    return _drawn(ARRAY, _SEARCH, search)


@pytest.mark.parametrize("distractor", ["search.0", "search.2", "search.3"])
def test_a_saccade_to_any_distractor_is_wrong_target(distractor):
    """Each of the three distractors, not only one, and with its marks."""
    result, effects = _searched(_search_drawn()[distractor])

    assert result.outcome is Outcome.WRONG_TARGET
    assert ("mark", 4104) in effects.log and ("reward", "reward_correct") not in effects.log


@pytest.mark.parametrize("distractor_first", [False, True],
                         ids=["the target edge first", "the distractor edge first"])
def test_a_saccade_to_the_target_is_correct_whichever_edge_is_listed_first(distractor_first):
    """With the distractor edge listed first, the stand-in at the target took the saccade, and a
    task punished the right answer as `WRONG_TARGET`."""
    result, effects = _searched(_search_drawn()["search.1"], distractor_first=distractor_first)

    assert result.outcome is Outcome.CORRECT
    assert ("reward", "reward_correct") in effects.log


def test_a_distractor_saccade_corrected_to_the_target_is_scored_by_the_first():
    """The first saccade is the response the task's edges score: a saccade to a distractor and a
    corrective one to the target is `WRONG_TARGET`, unrewarded. It was rewarded as `CORRECT`."""
    drawn = _search_drawn()

    result, effects = _searched(drawn["search.0"], drawn["search.1"])

    assert result.outcome is Outcome.WRONG_TARGET
    assert ("reward", "reward_correct") not in effects.log


def test_a_saccade_to_a_distractor_of_a_moved_array_is_wrong_target():
    """After an `Update` moved the array, a saccade to one of its distractors where it is now drawn
    is `WRONG_TARGET`, and one to where that distractor was is no response at all."""
    ring = replace(_RING, radius=8.0)
    shown = Stimulus("search", at=(0.0, 0.0), looks=ring)
    update = Update("search", at=(3.0, -2.0))
    trial = Trial(
        start="shown",
        windows=[ObjectWindows(of="search", radius=1.5)],
        states=[
            State("shown", enter=[Show(shown)], go=[On(After(0.02), "moved")]),
            State("moved", enter=[update],
                  go=[On(SaccadeTo("search.target"), Outcome.CORRECT),
                      On(SaccadeTo("search.distractor"), Outcome.WRONG_TARGET),
                      On(After(0.6), Outcome.NO_RESPONSE)]),
        ],
    )

    def to(where):
        world = Tracked(Tracker(), _fitted_mapping(), trial, 0.002, {}, source=_saccades(where))
        return run_trial(trial, world, 0.002, values={}, effects=Recorded()).outcome

    assert to(_drawn(_moved(shown, update), {}, trial)["search.2"]) is Outcome.WRONG_TARGET
    assert to(_drawn(shown, {}, trial)["search.2"]) is Outcome.NO_RESPONSE


def test_a_saccade_to_a_distractor_is_judged_for_the_eye_its_family_scores():
    """Each distractor's window is judged for its own eye: a family scoring the left eye takes a
    saccade landing the left eye on a distractor while the right eye looks 6° away, where the two
    eyes' mean would be 3° off it."""
    ring = replace(_RING, radius=8.0)
    shown = Stimulus("search", at=(0.0, 0.0), looks=ring)
    trial = Trial(
        start="shown",
        windows=[ObjectWindows(of="search", radius=1.5, eye="left")],
        states=[State("shown", enter=[Show(shown)],
                      go=[On(SaccadeTo("search.target"), Outcome.CORRECT),
                          On(SaccadeTo("search.distractor"), Outcome.WRONG_TARGET),
                          On(After(0.8), Outcome.NO_RESPONSE)])],
    )
    to = _drawn(shown, {}, trial)["search.2"]
    world = Tracked(Tracker(), _fitted_mapping(), trial, 0.002, {},
                    source=_saccades(to, right=(6.0, 0.0)))

    assert run_trial(trial, world, 0.002, values={}, effects=Recorded()).outcome is \
        Outcome.WRONG_TARGET


def test_judging_a_saccade_builds_nothing_in_its_frame():
    """`happened` runs on every frame a state asks for a saccade, so judging whether the last one
    began in the state (XC-410) and where it landed builds no tuple, list, dict or set: the
    bytecode of the functions on that path, and of `began`, which a transition calls, has no
    `BUILD_` instruction (the round-1 re-review). `in_window`, which both reach, builds nothing
    either (XC-413; `test_judging_a_window_builds_nothing_in_its_frame`)."""
    import dis

    built = sorted({(function.__name__, instruction.opname)
                    for function in (Tracked.happened, Tracked._began_in, Tracked._landed,
                                     Tracked.began)
                    for instruction in dis.get_instructions(function)
                    if instruction.opname.startswith("BUILD_")})

    assert built == []


# ---------------------------------------------------------------------------
# A saccade counts for a `SaccadeOnset` only if it began in the state, for a `SaccadeTo` where it
# landed (XC-410; the second since 2026-11-07)
# ---------------------------------------------------------------------------
#
# The PI, 2026-10-30, asked in the UI: "Only during the state" -- only a saccade made while the
# state is active counts; "No; it must start in the state" -- one that starts in the previous state
# and lands after this one begins does not count, judged by its onset ("one that began before the
# state is anticipatory, as an early response would be"); and "No; judged where it landed" -- "A
# saccade to X lands in X's window at the moment it lands." Until then `gaze.Tracked` kept the last
# saccade no guard had taken for the rest of the trial, so an object shown or moved onto where it
# had landed took it on the frame the object was drawn there (the XC-402 review's probe), and a
# saccade landing beside a window was taken when gaze drifted into it. Since the PI's answer of
# 2026-11-06, "Count it both ways", a saccade in flight as a state begins counts there, for its
# landing alone (below, after the exit carry); a stop following its onset, that makes a `SaccadeTo`
# count any saccade whose eye stops on the state's first frame or after, wherever its onset fell,
# and leaves "it must start in the state" to `SaccadeOnset` alone (review 9 of the saccade rules,
# its I1, 2026-11-07; the PI answered that day, asked in the UI whether a state that waits for a
# saccade to the target counts any saccade whose eye stops there, wherever its onset fell: "Yes,
# count where it lands (Recommended)"). A `SaccadeOnset` counts a saccade that begins in its state
# (his principle, 2026-11-07: "if it is still in the fix window when the fix dims (go cue), then it
# is fine"), and the loop tells the world each state's first frame.

#: The array the probes show: four objects 8° out, the target at 90° (`search.1`), each object's
#: window 1.5° in radius.
_PROBED = Stimulus("search", at=(0.0, 0.0), looks=replace(_RING, radius=8.0))
_PROBE_FRAME = 0.002


def _probe(states: list) -> Trial:
    """A trial of `states`, starting in the first, scoring `_PROBED`'s object windows."""
    return Trial(start=states[0].name, windows=[ObjectWindows(of="search", radius=1.5)],
                 states=states)


def _asks(guard=None) -> list:
    """A state's edges asking for a saccade: `guard` alone when given, `CORRECT`; else one to the
    target, `CORRECT`, and one to a distractor, `WRONG_TARGET`; and 0.3 s without, `NO_RESPONSE`."""
    asked = ([On(guard, Outcome.CORRECT)] if guard is not None else
             [On(SaccadeTo("search.target"), Outcome.CORRECT),
              On(SaccadeTo("search.distractor"), Outcome.WRONG_TARGET)])
    return [*asked, On(After(0.3), Outcome.NO_RESPONSE)]


def _replayed(trial: Trial, source: Replay):
    """`trial` through the loop and `Tracked`, gaze from `source`."""
    world = Tracked(Tracker(), _fitted_mapping(), trial, _PROBE_FRAME, {}, source=source)
    return run_trial(trial, world, _PROBE_FRAME, values={}, effects=Recorded())


def _timelines(trial: Trial, source: Replay) -> "list[tuple[int, int, int]]":
    """The frames of each of `source`'s saccades, the loop feeding the detector payload k on frame
    k + 1: its onset (its first sample, `Saccade.start`, is frame `start + 1`'s), the frame the
    detector confirms it on, and the frame its run closes on, where `Tracked` lands it."""
    world = Tracked(Tracker(), _fitted_mapping(), trial, _PROBE_FRAME, {}, source=source)
    found, onset, confirmed = [], None, None
    for frame in range(1, len(source.payloads) + 1):
        world.display({}, frame)
        if world.detector.onset is not None:
            onset, confirmed = world.detector.onset.start + 1, frame
        elif confirmed is not None and not world.detector.in_flight:
            found.append((onset, confirmed, frame))
            confirmed = None
    return found


def _timeline(trial: Trial, to) -> "tuple[int, int, int]":
    """The frames of `_saccades(to)`'s saccade (`_timelines`)."""
    (only,) = _timelines(trial, _saccades(to))
    return only


def _onset_frame(trial: Trial, to) -> int:
    """The frame the detector puts the onset of `_saccades(to)`'s saccade on (`_timeline`)."""
    return _timeline(trial, to)[0]


def _straddled(guard, last: int) -> Trial:
    """The array up from the first frame in `before`, which ends on frame `last`; `after` begins on
    the frame after it and asks for `guard`."""
    return _probe([
        State("before", enter=[Show(_PROBED)], go=[On(After(last * _PROBE_FRAME), "after")]),
        State("after", go=_asks(guard)),
    ])


def test_a_saccade_landed_before_an_update_moves_the_target_onto_it_is_not_taken():
    """**The XC-402 review's probe.** The eye saccades to empty space while the array is up; the
    next state moves the array so its target is drawn where the eye landed, and asks for a saccade
    to the target. The saccade was made in the state before: the trial was `CORRECT` on the frame
    of the move, and is now a trial with no response."""
    update = Update("search", at=(3.0, -2.0))
    trial = _probe([State("shown", enter=[Show(_PROBED)], go=[On(After(0.6), "moved")]),
                    State("moved", enter=[update], go=_asks())])
    to = _drawn(_moved(_PROBED, update), {}, trial)["search.1"]
    assert min(_apart(to, at) for at in _drawn(_PROBED, {}, trial).values()) > 3.0, \
        "the eye must land on empty space, before the move"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("shown", "moved")
    assert result.outcome is Outcome.NO_RESPONSE


def test_a_saccade_landed_before_a_show_draws_the_target_there_is_not_taken():
    """The probe through a `Show`, as it was on `main`: the eye saccades to where the target will
    be before anything is drawn there, and the next state shows the array and asks for a saccade to
    its target. `CORRECT` on the frame of the `Show`; now a trial with no response."""
    trial = _probe([State("blank", go=[On(After(0.6), "shown")]),
                    State("shown", enter=[Show(_PROBED)], go=_asks())])

    result = _replayed(trial, _saccades(_drawn(_PROBED, {}, trial)["search.1"]))

    assert result.visited == ("blank", "shown")
    assert result.outcome is Outcome.NO_RESPONSE


_SACCADE_GUARDS = pytest.mark.parametrize(
    "guard", [SaccadeTo("search.target"), SaccadeOnset()], ids=["SaccadeTo", "SaccadeOnset"])


@pytest.mark.parametrize("guard, outcome", [(SaccadeTo("search.target"), Outcome.CORRECT),
                                            (SaccadeOnset(), Outcome.NO_RESPONSE)],
                         ids=["SaccadeTo", "SaccadeOnset"])
def test_a_saccade_begun_the_frame_before_its_state_counts_there_for_its_landing_alone(guard, outcome):
    """**Straddling, XC-410's own case**: its onset on the last frame of the state before, and its
    landing on the target well inside the state that asks. **In flight as the state begins, it
    counts there for its landing** (the PI, 2026-11-06, asked in the UI: "Count it both ways": "a
    saccade already under way at the go cue counts where it lands"), whatever edge began the state,
    here a timer from the entry of the state before; its onset is not the state's, so a
    `SaccadeOnset` is never satisfied by it. From XC-410 (2026-10-30) until that answer its landing
    did not count either, and the state that asked for it had no response."""
    to = _drawn(_PROBED, {}, _straddled(guard, 1))["search.1"]
    onset = _onset_frame(_straddled(guard, 1), to)

    result = _replayed(_straddled(guard, last=onset), _saccades(to))

    assert result.visited == ("before", "after")
    assert result.outcome is outcome


@_SACCADE_GUARDS
def test_a_saccade_begun_on_its_state_s_first_frame_counts(guard):
    """Its onset on the state's first frame: the frame its guards are first asked on and its entry
    actions first drawn, as a hold first counts gaze in it."""
    to = _drawn(_PROBED, {}, _straddled(guard, 1))["search.1"]
    onset = _onset_frame(_straddled(guard, 1), to)

    result = _replayed(_straddled(guard, last=onset - 1), _saccades(to))

    assert result.visited == ("before", "after")
    assert result.outcome is Outcome.CORRECT


@pytest.mark.parametrize("on, outcome", [("search.1", Outcome.CORRECT),
                                         ("search.3", Outcome.WRONG_TARGET)])
def test_a_saccade_begun_inside_its_state_counts_where_it_lands(on, outcome):
    """Begun 0.1 s into the state that asks, it is scored at the object it lands on."""
    to = _drawn(_PROBED, {}, _straddled(None, 1))[on]
    onset = _onset_frame(_straddled(None, 1), to)

    result = _replayed(_straddled(None, last=onset - 50), _saccades(to))

    assert result.outcome is outcome


def test_a_saccade_that_lands_beside_the_target_is_not_taken_when_gaze_drifts_onto_it():
    """**Judged where it landed**: a saccade landing 2.5° from the target's center, outside its
    1.5° window, then gaze drifting onto the target at about 3°/s, too slowly to be a saccade.
    "A saccade to X lands in X's window at the moment it lands": this one did not, so the trial
    has no response. It was `CORRECT` once gaze reached the window, the saccade having waited."""
    trial = _probe([State("shown", enter=[Show(_PROBED)],
                          go=[On(SaccadeTo("search.target"), Outcome.CORRECT),
                              On(After(2.0), Outcome.NO_RESPONSE)])])
    target = _drawn(_PROBED, {}, trial)["search.1"]
    beside = (target[0], target[1] - 2.5)
    path = [(0.0, 0.0)] * 200
    path += [(beside[0] * k / 10, beside[1] * k / 10) for k in range(1, 11)] + [beside] * 30
    path += [(beside[0], beside[1] + 2.5 * k / 400) for k in range(1, 401)] + [target] * 500
    rng = random.Random(5)
    source = Replay(payloads=[(0.0, _payload(x + rng.gauss(0, 0.02), y + rng.gauss(0, 0.02),
                                             frame=n)) for n, (x, y) in enumerate(path)])
    world = Tracked(Tracker(), _fitted_mapping(), trial, _PROBE_FRAME, {}, source=source)

    result = run_trial(trial, world, _PROBE_FRAME, values={}, effects=Recorded())

    assert world.in_window("search.1", result.frames), "gaze must have drifted onto the target"
    assert result.outcome is Outcome.NO_RESPONSE


def test_a_world_not_told_its_state_began_refuses_to_judge_a_saccade():
    """**A world that cannot say when its state began refuses**, rather than counting every saccade
    of the trial (CLAUDE.md: a safety component's absence fails): the loop tells it each state's
    first frame (`run.World.began`), and a saccade guard asked from any other state is refused."""
    world = Tracked(Tracker(), _fitted_mapping(), calibration, 0.002,
                    source=_saccade_source(dwell=120, steps=10, to=(8.0, 0.0)))
    world.display({}, 1)

    with pytest.raises(RuntimeError, match="'s' was asked about a saccade"):
        world.happened(SaccadeOnset(), "s", 1)
    world.began("s", 2)
    world.display({}, 2)
    assert not world.happened(SaccadeTo("cal"), "s", 2)
    with pytest.raises(RuntimeError, match="'t' was asked about a saccade"):
        world.happened(SaccadeTo("cal"), "t", 2)


# The saccade whose onset ends a state carries into the next (the PI, 2026-10-30; XC-410's fix
# round 1). Asked: a design changes the display mid-saccade -- the eye starts moving, the target
# jumps while it is in flight, and the next state waits for "a saccade to the target" -- should the
# saccade that triggered the move count in the state that follows? "Yes, that one saccade carries
# (Recommended)": "Only the saccade whose start ended the previous state carries over.
# Intrasaccadic-displacement designs can then score where it lands. Every other earlier saccade
# still never counts." Since his answer of 2026-11-06, "Count it both ways", every saccade in flight
# as a state begins counts there, whatever edge began it (below, after the exit carry).

#: The jump: the array moved while the eye is in flight, its target from 8° up to about (3°, 6°).
_JUMP = Update("search", at=(3.0, -2.0))


def _contingent(after: list, by=None) -> Trial:
    """The array up from the first frame in `onset`, which goes to `jumped` moving it (`_JUMP`)
    when `by` is satisfied (a saccade's onset, `SaccadeOnset()`, unless given); `jumped`'s edges
    are `after`."""
    return _probe([
        State("onset", enter=[Show(_PROBED)],
              go=[On(by or SaccadeOnset(), "jumped", do=[_JUMP]),
                  On(After(1.0), Outcome.NO_FIXATION)]),
        State("jumped", go=after),
    ])


@pytest.mark.parametrize("lands_on, outcome", [
    ("the target, moved", Outcome.CORRECT),
    ("a distractor, moved", Outcome.WRONG_TARGET),
    ("where the target was", Outcome.NO_RESPONSE),
])
def test_the_saccade_whose_onset_moved_the_target_is_scored_where_it_lands(lands_on, outcome):
    """**The intrasaccadic displacement**: the saccade's onset ends `onset`, the array jumps while
    the eye is in flight, and `jumped` asks for a saccade to the target. That saccade began in the
    state before, and is the one saccade that carries: it is scored where it lands, against the
    windows drawn then, as the guards say. Until the PI's answer it could never count."""
    trial = _contingent(_asks())
    moved = _drawn(_moved(_PROBED, _JUMP), {}, trial)
    to = {"the target, moved": moved["search.1"], "a distractor, moved": moved["search.3"],
          "where the target was": _drawn(_PROBED, {}, trial)["search.1"]}[lands_on]

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("onset", "jumped")
    assert result.outcome is outcome


#: The two ways a saccade's onset ends a state, so that it carries: at once, and by a timer from it
#: (the PI's two answers of 2026-10-30), here with no delay.
_ENDED_BY = pytest.mark.parametrize("by", [SaccadeOnset(), After(0.0, since=SaccadeOnset())],
                                    ids=["its onset", "a timer from its onset"])


@_ENDED_BY
def test_the_carried_saccade_does_not_satisfy_an_onset_guard_in_the_next_state(by):
    """Its onset is spent: it ended the state before. Asked first in `jumped`, `SaccadeOnset` is
    never satisfied by it, and the saccade is still scored where it lands."""
    trial = _contingent([On(SaccadeOnset(), Outcome.ABORT), *_asks()], by=by)

    result = _replayed(trial, _saccades(_drawn(_moved(_PROBED, _JUMP), {}, trial)["search.1"]))

    assert result.visited == ("onset", "jumped")
    assert result.outcome is Outcome.CORRECT


@_ENDED_BY
def test_a_carried_saccade_carries_on_through_a_further_transition_while_in_flight(by):
    """`jumped` is left after two frames, before the eye lands, and `asks`, which asks for a saccade
    to the target, begins with it still in flight: **a saccade in flight when a state begins counts
    in that state** (the PI, 2026-11-06, "Count it both ways"), whatever edge began it, here a
    timer from `jumped`'s entry, so it is scored where it lands. From the PI's answers of
    2026-10-30 until that one the carry was into the very next state only, and `asks` had no
    response."""
    trial = _probe([
        State("onset", enter=[Show(_PROBED)],
              go=[On(by, "jumped", do=[_JUMP]), On(After(1.0), Outcome.NO_FIXATION)]),
        State("jumped", go=[On(After(2 * _PROBE_FRAME), "asks")]),
        State("asks", go=_asks()),
    ])
    to = _drawn(_moved(_PROBED, _JUMP), {}, trial)["search.1"]
    _, confirmed, landed = _timeline(trial, to)
    assert landed > confirmed + 3, "the eye must land in `asks`, which begins 3 frames after"
    assert _stopped(trial, _saccades(to))[1] >= confirmed + 3, "its eye must stop in `asks`"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("onset", "jumped", "asks")
    assert result.outcome is Outcome.CORRECT


def test_a_saccade_begun_two_states_back_counts_where_it_lands_if_still_in_flight():
    """Begun in `shown`, which ends on the frame it is confirmed, in flight through `between`, and
    landing on the target in `asks`: in flight as `asks` begins, it counts there (the PI,
    2026-11-06, "Count it both ways"), though no saccade's onset ended a state and only timers from
    the states' entries took each edge. From XC-410 (2026-10-30) until that answer it was
    anticipatory in `asks`, which had no response."""
    probe = _probe([State("shown", enter=[Show(_PROBED)], go=[On(After(1.0), Outcome.ABORT)])])
    to = _drawn(_PROBED, {}, probe)["search.1"]
    _, confirmed, landed = _timeline(probe, to)
    trial = _probe([
        State("shown", enter=[Show(_PROBED)], go=[On(After(confirmed * _PROBE_FRAME), "between")]),
        State("between", go=[On(After(2 * _PROBE_FRAME), "asks")]),
        State("asks", go=_asks()),
    ])
    assert landed > confirmed + 3, "the eye must land in `asks`, which begins 3 frames after"
    assert _stopped(trial, _saccades(to))[1] >= confirmed + 3, "its eye must stop in `asks`"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("shown", "between", "asks")
    assert result.outcome is Outcome.CORRECT


# A timer counted from a saccade's start ends a state: that saccade carries too (the PI,
# 2026-10-30; XC-410's fix round 2). Asked: some intrasaccadic designs wait a few milliseconds into
# the saccade before changing the display, a timer started at the saccade's start ending the state;
# should that saccade carry into the next state too? "Yes, carry it too (Recommended)": "A state
# ended by a timer counted from a saccade's start passes that same saccade to the next state, as a
# state ended at the start does. Delayed intrasaccadic jumps can then score where it lands." And the
# controller's ruling, engineering: a clock started by a saccade's onset does not use that saccade
# up within its own state, so a state can time a saccade and still score it.


@pytest.mark.parametrize("delay, lands_on, outcome", [
    (0.01, "search.1", Outcome.CORRECT),
    (0.01, "search.3", Outcome.WRONG_TARGET),
    (0.0, "search.1", Outcome.CORRECT),
], ids=["10 ms, the target", "10 ms, a distractor", "at once, the target"])
def test_the_saccade_whose_onset_started_a_jump_s_timer_is_scored_where_it_lands(
        delay, lands_on, outcome):
    """**The delayed intrasaccadic jump**: a timer from the saccade's onset
    (`After(delay, since=SaccadeOnset())`) ends `onset`, the array jumps while the eye is still in
    flight, and `jumped` asks for a saccade to the target: the saccade that started the timer
    carries, and is scored where it lands, against the windows drawn then. Until the PI's answer it
    could never count, at no delay either."""
    trial = _contingent(_asks(), by=After(delay, since=SaccadeOnset()))
    to = _drawn(_moved(_PROBED, _JUMP), {}, trial)[lands_on]
    _, confirmed, landed = _timeline(trial, to)
    first = confirmed + round(delay / _PROBE_FRAME) + 1
    assert landed > first, "it must land in `jumped`"
    assert _stopped(trial, _saccades(to))[1] >= first, \
        "its eye must stop in `jumped`, by the detector's stop field (the review's I1)"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("onset", "jumped")
    assert result.outcome is outcome


def test_a_saccade_that_lands_before_the_timer_ends_does_not_carry():
    """The timer from its onset runs 0.05 s, and the eye lands well inside it, in `onset`, which
    asks for no saccade: it landed in the earlier state, and `jumped` has nothing to score."""
    trial = _contingent(_asks(), by=After(0.05, since=SaccadeOnset()))
    to = _drawn(_moved(_PROBED, _JUMP), {}, trial)["search.1"]
    _, confirmed, landed = _timeline(trial, to)
    assert landed < confirmed + 25, "it must land before the timer ends"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("onset", "jumped")
    assert result.outcome is Outcome.NO_RESPONSE


def test_a_later_saccade_in_flight_when_the_timer_ends_carries_too():
    """The first saccade lands on empty space in `onset` and starts the timer; a second, to the
    target, is in flight when it ends: **in flight as `jumped` begins, it counts there** (the PI,
    2026-11-06, "Count it both ways"), though its onset started no clock, and is scored where it
    lands. From the PI's answer of 2026-10-30 ("Yes, carry it too") until that one only the saccade
    that started the timer carried, and `jumped` had no response."""
    probe = _probe([State("shown", enter=[Show(_PROBED)], go=[On(After(2.0), Outcome.ABORT)])])
    target = _drawn(_PROBED, {}, probe)["search.1"]
    source = lambda: _saccades((-3.0, 3.0), target, stay=30)  # noqa: E731
    (_, first, _), (_, second, landed) = _timelines(probe, source())
    trial = _probe([
        State("onset", enter=[Show(_PROBED)],
              go=[On(After((second + 1 - first) * _PROBE_FRAME, since=SaccadeOnset()), "jumped"),
                  On(After(1.0), Outcome.NO_FIXATION)]),
        State("jumped", go=_asks()),
    ])
    assert landed > second + 2, "the second must land in `jumped`"
    assert _stops(trial, source())[1] >= second + 2, "its eye must stop in `jumped`"

    result = _replayed(trial, source())

    assert result.visited == ("onset", "jumped")
    assert result.outcome is Outcome.CORRECT


def test_a_saccade_a_clock_timed_carries_when_another_timer_ends_its_state_in_flight():
    """Its onset started a clock in `onset`, but a plain timer from the state's entry ends the state
    while the eye is in flight: **in flight as `jumped` begins, it counts there** (the PI,
    2026-11-06, "Count it both ways"), whichever timer took the edge, and is scored where it lands.
    From the PI's answer of 2026-10-30 ("Yes, carry it too") until that one no timer counted from
    its start had ended the state, so it did not carry, and `jumped` had no response."""
    probe = _probe([State("shown", enter=[Show(_PROBED)], go=[On(After(2.0), Outcome.ABORT)])])
    to = _drawn(_moved(_PROBED, _JUMP), {}, probe)["search.1"]
    _, confirmed, landed = _timeline(probe, to)
    trial = _probe([
        State("onset", enter=[Show(_PROBED)],
              go=[On(After(1.0, since=SaccadeOnset()), Outcome.LATE_RESPONSE),
                  On(After((confirmed + 1) * _PROBE_FRAME), "jumped", do=[_JUMP])]),
        State("jumped", go=_asks()),
    ])
    assert landed > confirmed + 2, "it must land in `jumped`"
    assert _stopped(trial, _saccades(to))[1] >= confirmed + 2, "its eye must stop in `jumped`"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("onset", "jumped")
    assert result.outcome is Outcome.CORRECT


@pytest.mark.parametrize("on, outcome", [("search.1", Outcome.CORRECT),
                                         ("search.3", Outcome.WRONG_TARGET)])
def test_a_state_can_time_a_saccade_and_still_score_it(on, outcome):
    """**The controller's ruling** (engineering, 2026-10-30): a clock started by a saccade's onset
    does not use that saccade up within its own state. A state with `After(0.1,
    since=SaccadeOnset())` and saccades to the target and a distractor scores the saccade where it
    lands, before the timer ends; the timer's clock had taken it, and the trial ran out as a late
    response."""
    trial = _probe([State("shown", enter=[Show(_PROBED)], go=[
        *_asks()[:2],
        On(After(0.1, since=SaccadeOnset()), Outcome.LATE_RESPONSE),
        On(After(1.0), Outcome.NO_RESPONSE),
    ])])
    to = _drawn(_PROBED, {}, trial)[on]
    _, confirmed, landed = _timeline(trial, to)
    assert landed < confirmed + 50, "it must land before the timer ends"

    result = _replayed(trial, _saccades(to))

    assert result.outcome is outcome


# The review of 2026-10-30 (XC-410's fix round 3) and the controller's rulings on it. I1: a carried
# saccade counts in the next state only if the detector's estimate of where the eye stopped -- its
# stop field, `Saccade.stop`, the first sample after the run -- is on or after that state's first
# frame; a saccade whose eye stopped before the transition landed in the state before, whichever
# edge took it. Until then it carried while the detector's run was still open, which closes
# `HALF_WINDOW` samples after the stop. M1: a clock started by a saccade's onset observes the onset
# without taking it. M4: a world refuses a detector that has already been fed.


def _path(to, steps: int, profile: str = "linear", dwell: int = 200, tail: int = 600) -> list:
    """Gaze fixating the origin for `dwell` samples, moving to `to` in `steps` samples, linearly or
    with a minimum-jerk profile (a bell-shaped velocity), then staying there."""
    path = [(0.0, 0.0)] * dwell
    for j in range(1, steps + 1):
        s = j / steps
        if profile == "minimum jerk":
            s = 10 * s ** 3 - 15 * s ** 4 + 6 * s ** 5
        path.append((to[0] * s, to[1] * s))
    return path + [to] * tail


def _replay_path(path: list, seed: int = 5, lose: "set[int]" = frozenset()) -> Replay:
    """`path` as payloads, with `_saccades`' fixational noise, and the datagrams `lose` lost."""
    rng = random.Random(seed)
    return Replay(payloads=[(0.0, "" if n in lose else
                             _payload(x + rng.gauss(0, 0.02), y + rng.gauss(0, 0.02), frame=n))
                            for n, (x, y) in enumerate(path)])


def _stopped(trial: Trial, source: Replay, tracker: "Tracker | None" = None) -> "tuple[int, int]":
    """The frame the online detector confirms `source`'s saccade on, and the frame **the detector's
    own stop field** puts the eye at rest on: `saccade.detect`'s `Saccade.stop`, the first sample
    after the run, over the gaze the loop feeds it, sample k being frame k + 1's."""
    from wl_xcon.saccade import detect

    world = Tracked(tracker or Tracker(), _fitted_mapping(), trial, _PROBE_FRAME, {},
                    source=source)
    gaze, at, confirmed = [], [], None
    for frame in range(1, len(source.payloads) + 1):
        world.display({}, frame)
        gaze.append(world.gaze_cyclopean(frame))
        at.append(world.when(frame))
        if world.detector.onset is not None:
            confirmed = frame
    (saccade,) = detect(gaze, at)
    return confirmed, saccade.stop + 1


def _stops(trial: Trial, source: Replay) -> "list[int]":
    """`_stopped`'s stop frame for each of `source`'s saccades, however many: the frame the
    detector's stop field puts the eye at rest on, sample k being frame k + 1's."""
    from wl_xcon.saccade import detect

    world = Tracked(Tracker(), _fitted_mapping(), trial, _PROBE_FRAME, {}, source=source)
    gaze, at = [], []
    for frame in range(1, len(source.payloads) + 1):
        world.display({}, frame)
        gaze.append(world.gaze_cyclopean(frame))
        at.append(world.when(frame))
    return [saccade.stop + 1 for saccade in detect(gaze, at)]


@pytest.mark.parametrize("late", [0, 1, 2, 3, 4])
@pytest.mark.parametrize("profile, steps", [("linear", 10), ("minimum jerk", 12)])
def test_a_timer_jump_carries_a_saccade_only_if_its_eye_stopped_in_the_next_state(
        profile, steps, late):
    """**I1.** The eye saccades to empty space, where the timer's jump will draw the target, and
    `jumped` begins `late` frames after the frame the detector's stop field puts the eye at rest
    on. On that frame (0) the saccade carries and is scored at the target. On any later one the
    eye had stopped before the transition: it landed in `onset`, on empty space, and nothing
    carries. Until the review it carried while the detector's run was open, `HALF_WINDOW` frames
    more, and the trial was `CORRECT`."""
    probe = _contingent(_asks())
    to = _drawn(_moved(_PROBED, _JUMP), {}, probe)["search.1"]
    path = _path(to, steps, profile)
    confirmed, stopped = _stopped(probe, _replay_path(path))
    timer = (stopped + late - 1 - confirmed) * _PROBE_FRAME
    assert timer >= 0, "the timer must end the state after the saccade is confirmed"
    trial = _contingent(_asks(), by=After(timer, since=SaccadeOnset()))

    result = _replayed(trial, _replay_path(path))

    assert result.visited == ("onset", "jumped")
    assert result.outcome is (Outcome.CORRECT if late == 0 else Outcome.NO_RESPONSE)


@pytest.mark.parametrize("steps, outcome", [(3, Outcome.NO_RESPONSE), (4, Outcome.NO_RESPONSE),
                                            (5, Outcome.CORRECT), (6, Outcome.CORRECT)])
def test_a_short_saccade_on_the_onset_edge_carries_only_if_its_eye_stopped_in_the_next_state(
        steps, outcome):
    """**I1, on the onset's own edge.** A saccade of `steps` samples to empty space, where the
    edge's jump draws the target: the edge is taken on the frame the detector confirms it, and the
    detector's stop field puts the eye at rest before `jumped`'s first frame for 3 and 4 samples
    (it landed in `onset`, on empty space: nothing carries), and on or after it for 5 and 6 (it
    carries, and is scored at the target). Until the review all four were `CORRECT`."""
    trial = _contingent(_asks())
    to = _drawn(_moved(_PROBED, _JUMP), {}, trial)["search.1"]
    path = _path(to, steps)
    confirmed, stopped = _stopped(trial, _replay_path(path))
    assert (stopped >= confirmed + 1) == (outcome is Outcome.CORRECT), \
        "the stop must fall on the side of `jumped`'s first frame the case names"

    result = _replayed(trial, _replay_path(path))

    assert result.visited == ("onset", "jumped")
    assert result.outcome is outcome


def test_an_onset_clock_observes_the_onset_and_leaves_it_to_an_onset_edge():
    """**M1** (the controller's ruling, engineering): a clock started by a saccade's onset observes
    the onset without taking it, so the state's `SaccadeOnset` edge fires on the same saccade, on
    the frame it is confirmed. The clock had taken it, and the edge waited for the next saccade."""
    trial = _probe([State("shown", enter=[Show(_PROBED)], go=[
        On(After(1.0, since=SaccadeOnset()), Outcome.LATE_RESPONSE),
        On(SaccadeOnset(), Outcome.CORRECT),
        On(After(1.5), Outcome.NO_RESPONSE),
    ])])
    to = _drawn(_PROBED, {}, trial)["search.1"]
    _, confirmed, _ = _timeline(trial, to)

    result = _replayed(trial, _saccades(to))

    assert (result.outcome, result.frames) == (Outcome.CORRECT, confirmed)


@pytest.mark.parametrize("carry", ["the onset's edge", "the exit's edge"])
def test_a_carried_saccade_whose_landing_falls_in_a_short_loss_is_scored_where_it_lands(carry):
    """**Ruling 2 on the review of saccade version 7, its I1** (version 8). A 12-sample saccade to
    the target, its datagrams 8 to 10 samples in lost, the tracker's staleness half a frame so the
    detector is given them as lost samples, carried into the next state by its onset's edge (the
    array jumps while it is in flight) or by gaze leaving a 4° fixation window. Its run is carried
    through the loss and ends on the first measured sample after it, the landing, where the
    detector's stop field puts the eye at rest, in the next state: it carries, and is scored at the
    target. Version 7 stopped the run one past its last measured velocity before the loss, where the
    eye was still moving, before the next state's first frame, so neither carry took it, and the
    trial had no response (the review's probe, `docs/research/2026-11-06-saccade-rules-probes/
    carry_short_loss.py`: 122 of 1820 trials). Whole, it is `CORRECT` under both."""
    if carry == "the onset's edge":
        trial, states = _contingent(_asks()), ("onset", "jumped")
        to = _drawn(_moved(_PROBED, _JUMP), {}, trial)["search.1"]
    else:
        trial, states = _leaving(_asks(), radius=4.0), ("fix", "left")
        to = _drawn(_PROBED, {}, trial)["search.1"]
    path = _path(to, 12, "minimum jerk")

    def played(lose: "set[int]"):
        world = Tracked(Tracker(staleness=_PROBE_FRAME / 2), _fitted_mapping(), trial,
                        _PROBE_FRAME, {}, source=_replay_path(path, lose=lose))
        return run_trial(trial, world, _PROBE_FRAME, values={}, effects=Recorded())

    assert played(set()).outcome is Outcome.CORRECT, "whole, it is a saccade to the target"

    result = played({208, 209, 210})

    assert (result.visited, result.outcome) == (states, Outcome.CORRECT)


def test_a_short_saccade_a_lost_datagram_leaves_too_few_measured_velocities_is_no_response():
    """**I2's saccade, since version 3** (the PI, 2026-11-04, "Require measured samples"). A
    3-sample saccade to the target with the datagram 2 samples into it lost, the tracker's
    staleness half a frame so that frame has no sample: five of its velocities are unknown and
    fewer than six of the rest are measured, so the detector does not report it, and the trial
    has no response, where whole it is `CORRECT`. Version 2 confirmed it on the sample that ended
    its run (the review of XC-410's I2, at the merge with saccade-gap-onset), and the trial was
    `CORRECT`; version 3 confirms no run there (`test_saccade.py`), so since version 4 `Tracked`
    has no landing for a confirmation made as its run ends, which none of our detectors reached."""
    trial = _probe([State("s", enter=[Show(_PROBED)],
                          go=[*_asks()[:2], On(After(1.0), Outcome.NO_RESPONSE)])])
    path = _path(_drawn(_PROBED, {}, trial)["search.1"], 3)

    def played(lose: "set[int]"):
        world = Tracked(Tracker(staleness=_PROBE_FRAME / 2), _fitted_mapping(), trial,
                        _PROBE_FRAME, {}, source=_replay_path(path, lose=lose))
        return run_trial(trial, world, _PROBE_FRAME, values={}, effects=Recorded())

    assert played(set()).outcome is Outcome.CORRECT, "whole, it is a saccade to the target"

    assert played({202}).outcome is Outcome.NO_RESPONSE


class _ConfirmsOnAClosedRun:
    """**A stand-in detector that breaks `saccade.Detector`'s contract**: on its 260th sample it
    confirms a saccade whose run has already closed (`in_flight` false), as version 2 could and no
    `saccade.Detector` has since version 3."""

    seen = 0
    in_flight = False
    onset = None

    def __init__(self) -> None:
        self.fed = 0

    def accept(self, at: float, gaze_deg):
        from wl_xcon.saccade import Saccade

        self.fed += 1
        return Saccade(start=250, stop=256, amplitude_deg=8.0) if self.fed == 260 else None


def test_a_detector_that_confirms_a_saccade_on_a_closed_run_is_refused():
    """**Fail closed** (the controller's ruling on the review's M3, 2026-11-06): a gaze world
    lands a saccade as its detector's run closes, so it needs every saccade confirmed in flight,
    as `saccade.Detector` confirms each since version 3. One confirmed on a closed run would have
    landed a frame late, its stop two frames off, with nothing to say so; it is refused, naming the
    contract. Until version 4 a branch took it as landed, which no detector reached."""
    trial = _probe([State("s", enter=[Show(_PROBED)],
                          go=[*_asks()[:2], On(After(1.0), Outcome.NO_RESPONSE)])])
    world = Tracked(Tracker(), _fitted_mapping(), trial, _PROBE_FRAME, {},
                    source=_saccades(_drawn(_PROBED, {}, trial)["search.1"]),
                    detector=_ConfirmsOnAClosedRun())

    with pytest.raises(RuntimeError, match="confirmed a saccade .* on a run already closed"):
        run_trial(trial, world, _PROBE_FRAME, values={}, effects=Recorded())
    assert world.detector.fed == 260, "refused on the frame it was confirmed"


def test_a_world_refuses_a_detector_that_has_already_been_fed():
    """**M4.** `Tracked` numbers the samples it feeds the detector from the detector's first, so a
    detector fed before would put every onset later than it was, and a saccade begun before its
    state would count. Refused, plainly; the same detector, reset, is taken."""
    from wl_xcon.saccade import Detector

    fed = Detector()
    for k in range(300):
        fed.accept(k * 0.002, (0.0, 0.0))

    with pytest.raises(ValueError, match="already been fed 300 samples"):
        Tracked(Tracker(), _fitted_mapping(), calibration, 0.002, detector=fed)
    fed.reset()
    assert Tracked(Tracker(), _fitted_mapping(), calibration, 0.002, detector=fed).detector is fed


# A saccade already under way when the eye leaves a window carries into the next state (the PI,
# 2026-11-04; the XC-410 review's M3). Asked: a state entered when the eye leaves the fixation
# window (`Exited("fix")`) asks for a saccade to the target; that saccade began in the state
# before, so it never counted, and the trial ended "no response" on a rig, where it was correct
# before XC-410. "Carry it over (Recommended)": "A saccade already under way when the eye leaves a
# window counts in the next state, as an onset already does: the movement that ended the state is
# the response."


def _leaving(after: list, radius: float = 1.5, then: "list | None" = None,
             windows: "list | None" = None) -> Trial:
    """The array up from the first frame in `fix`, which goes to `left` on the frame gaze leaves
    the fixation window, `radius` degrees about the origin where `_saccades` fixates
    (`Exited("fix")`); `left`'s edges are `after`, and `then` the states after it, beside any
    further `windows`."""
    return Trial(start="fix",
                 windows=[ObjectWindows(of="search", radius=1.5),
                          Window("fix", at=(0.0, 0.0), radius=radius), *(windows or [])],
                 states=[State("fix", enter=[Show(_PROBED)],
                               go=[On(Exited("fix"), "left"), On(After(1.0), Outcome.NO_FIXATION)]),
                         State("left", go=after), *(then or [])])


def _exit_frame(trial: Trial, source: Replay, window: str = "fix") -> int:
    """The first frame gaze from `source` is outside `window`: the frame `Exited(window)` fires
    on, the state it enters beginning on the next."""
    world = Tracked(Tracker(), _fitted_mapping(), trial, _PROBE_FRAME, {}, source=source)
    for frame in range(1, len(source.payloads) + 1):
        world.display({}, frame)
        if not world.in_window(window, frame):
            return frame
    raise AssertionError(f"gaze never left {window!r}")


@pytest.mark.parametrize("radius", [1.5, 6.0],
                         ids=["left before it is confirmed", "left once it is confirmed"])
@pytest.mark.parametrize("on, outcome", [("search.1", Outcome.CORRECT),
                                         ("search.3", Outcome.WRONG_TARGET)])
def test_the_saccade_that_left_the_fixation_window_is_scored_where_it_lands(radius, on, outcome):
    """**The review's probe** (`pL`): `fix` ends as gaze leaves the fixation window, and `left`
    asks for a saccade to the target. The saccade that left the window began in `fix` and carries
    into `left`, where it is scored at the object it lands on, whether gaze left a 1.5° window
    before the detector confirmed it or a 6° one after. It was `NO_RESPONSE` on a rig."""
    trial = _leaving(_asks(), radius)
    to = _drawn(_PROBED, {}, trial)[on]
    onset, confirmed, landed = _timeline(trial, to)
    left = _exit_frame(trial, _saccades(to))
    assert onset <= left < landed - HALF_WINDOW, "it must be in flight as gaze leaves the window"
    assert (left < confirmed) is (radius == 1.5), "the window must be left on the side named"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("fix", "left")
    assert result.outcome is outcome


def test_gaze_that_drifts_out_of_a_window_once_its_saccade_has_stopped_carries_nothing():
    """**An exit with no saccade in flight carries nothing.** The eye saccades to just inside a 4°
    fixation window's edge, where a window `near` also takes it, and drift too slow to be a
    saccade, 10°/s, carries gaze across the edge a frame after the detector's stop field puts the
    eye at rest. `left` begins after that and before the detector's run closes, where `Tracked`
    lands the saccade: it stopped in `fix`, so it does not carry, and `left`, asking for a saccade
    to `near`, has no response. Carried, it would be judged on the frame its run closes, in
    `near`."""
    trial = Trial(start="fix", windows=[Window("fix", at=(0.0, 0.0), radius=4.0),
                                        Window("near", at=(4.5, 0.0), radius=1.5)],
                  states=[State("fix", go=[On(Exited("fix"), "left"),
                                           On(After(1.0), Outcome.NO_FIXATION)]),
                          State("left", go=[On(SaccadeTo("near"), Outcome.CORRECT),
                                            On(After(0.3), Outcome.NO_RESPONSE)])])
    path = [(0.0, 0.0)] * 200 + [(3.96 * j / 10, 0.0) for j in range(1, 11)]
    path += [(3.96 + 0.02 * j, 0.0) for j in range(1, 41)] + [(4.76, 0.0)] * 400
    left = _exit_frame(trial, _replay_path(path))
    _, stopped = _stopped(trial, _replay_path(path))
    [(_, _, landed)] = _timelines(trial, _replay_path(path))
    assert stopped <= left < landed, \
        "the eye must stop by the frame gaze leaves, and its run close once `left` has begun"

    result = _replayed(trial, _replay_path(path))

    assert result.visited == ("fix", "left")
    assert result.outcome is Outcome.NO_RESPONSE


def test_the_saccade_that_left_the_window_does_not_satisfy_an_onset_guard_in_the_next_state():
    """**Carried for its landing alone**, as the onset's carry is: gaze leaves the 1.5° window
    before the detector confirms the saccade, so it is confirmed in `left`, but its onset was in
    `fix`, and `SaccadeOnset`, asked first in `left`, is not satisfied by it. The saccade is still
    scored where it lands."""
    trial = _leaving([On(SaccadeOnset(), Outcome.ABORT), *_asks()])
    to = _drawn(_PROBED, {}, trial)["search.1"]
    _, confirmed, _ = _timeline(trial, to)
    assert _exit_frame(trial, _saccades(to)) < confirmed, "it must be confirmed in `left`"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("fix", "left")
    assert result.outcome is Outcome.CORRECT


@pytest.mark.parametrize("by, outcome", [(After(2 * _PROBE_FRAME), Outcome.CORRECT),
                                         (Exited("wide"), Outcome.CORRECT)],
                         ids=["by a timer", "as gaze leaves a second window"])
def test_a_saccade_an_exit_carried_carries_on_through_any_edge_taken_while_it_is_in_flight(by, outcome):
    """**Left before it lands.** `left` ends two frames after it begins, or as gaze leaves a
    second window, 4° about the origin, the saccade still in flight either way: **in flight as
    `asks` begins, it counts there** (the PI, 2026-11-06, "Count it both ways"), whatever edge began
    it, and is scored where it lands. From the PI's answer of 2026-11-04 until that one only another
    `Exited` carried it on, and by the timer `asks` had no response."""
    trial = _leaving([On(by, "asks"), On(After(1.0), Outcome.ABORT)],
                     then=[State("asks", go=_asks())],
                     windows=[Window("wide", at=(0.0, 0.0), radius=4.0)])
    to = _drawn(_PROBED, {}, trial)["search.1"]
    _, _, landed = _timeline(trial, to)
    _, stopped = _stopped(trial, _saccades(to))
    asks = (_exit_frame(trial, _saccades(to)) + 3 if isinstance(by, After)
            else _exit_frame(trial, _saccades(to), "wide") + 1)
    assert stopped >= asks and landed > asks, "the eye must stop, and land, in `asks`"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("fix", "left", "asks")
    assert result.outcome is outcome

# The exit carry's reach (the PI, 2026-11-06, asked in the UI: "Say the eye leaves the fixation
# window, and the next state waits for a saccade to the target. Should a saccade that started BEFORE
# the go cue (an anticipation) count?" He chose "Yes, count it": "Widen the carry so a saccade already
# under way before the cue counts where it lands."): an `Exited` edge carries the saccade in flight on
# the frame it is taken, the one whose movement took the eye out of the window, whatever state its
# onset fell in. Superseded: the controller's ruling of that morning (the review's I1, the narrow
# reading of "as an onset already does"), under which an exit carried only a saccade begun in the
# state it ended, or carried into it, and the anticipatory saccade below had no response.

#: The first frame of `_relayed`'s cue: `hold` lasts 0.4 s.
_GO = round(0.4 / _PROBE_FRAME) + 1

#: `_relayed`'s relays, and the states each visits.
_RELAYS = {"one exit": ("hold", "go", "respond"),
           "through a second exit": ("hold", "go", "left", "respond"),
           "after a timed cue": ("hold", "cue", "go", "respond")}


def _relayed(relay: str = "one exit") -> Trial:
    """`hold` shows the array and keeps gaze in a 4° fixation window, leaving it an abort, for 0.4 s;
    then the cue, on frame `_GO`: `go`, left as gaze leaves the window; `respond` asks for a saccade to
    the target. "Through a second exit": `go` leads to `left`, left as gaze leaves a 6° window, and
    only then `respond`. "After a timed cue": the cue is `cue`, one frame long, left for `go` by its
    timer, so `go` begins on the frame after `_GO` and a saccade begun in `hold` is two states back
    from the state its exit ends."""
    go = State("go", go=[On(Exited("fix"), "left" if relay == "through a second exit" else "respond"),
                         On(After(1.0), Outcome.NO_FIXATION)])
    relayed = {"one exit": [go],
               "through a second exit": [go, State("left", go=[On(Exited("wide"), "respond"),
                                                               On(After(1.0), Outcome.ABORT)])],
               "after a timed cue": [State("cue", go=[On(Exited("fix"), Outcome.ABORT),
                                                      On(After(_PROBE_FRAME), "go")]), go]}[relay]
    return Trial(start="hold",
                 windows=[ObjectWindows(of="search", radius=1.5), Window("fix", at=(0.0, 0.0), radius=4.0),
                          Window("wide", at=(0.0, 0.0), radius=6.0)],
                 states=[State("hold", enter=[Show(_PROBED)],
                               go=[On(Exited("fix"), Outcome.ABORT), On(After(0.4), relayed[0].name)]),
                         *relayed,
                         State("respond", go=_asks())])


def _dwelling_until(trial: Trial, to, onset: int) -> int:
    """How long `_saccades` must fixate for the detector to put its saccade's onset on frame
    `onset`."""
    for dwell in range(onset - 10, onset + 10):
        if _timelines(trial, _saccades(to, dwell=dwell))[0][0] == onset:
            return dwell
    raise AssertionError(f"no dwell puts the onset on frame {onset}")


@pytest.mark.parametrize("relay", list(_RELAYS))
@pytest.mark.parametrize("onset", range(_GO - 6, _GO + 1),
                         ids=[*(f"begun {n} frames before the cue" for n in range(6, 1, -1)),
                              "begun a frame before the cue", "begun on the cue's first frame"])
def test_an_exit_carries_a_saccade_begun_before_the_go_cue(onset, relay):
    """**The review's probe** (`r1`, its I1), **as the PI answered it** (2026-11-06, "Yes, count it":
    "Widen the carry so a saccade already under way before the cue counts where it lands"): the
    saccade to the target leaves the fixation window once the cue has come, and the state it leaves
    was entered by a timer. Its detected onset is on the cue's first frame, or up to six
    frames before it, in `hold` (the eye first moves two frames after the detector's onset, so from
    three frames before the cue it truly moved before the cue). It carries into `respond` and is
    scored there, through one exit or two, and when `hold` is two states back from the state the exit
    ends. From the controller's ruling of that morning (the narrow reading) until his answer, each
    onset before the cue had no response, as it had when `go` itself asked for the saccade until his
    answer of the same evening ("Count it both ways"), under which `go` counts it too."""
    trial = _relayed(relay)
    to = _drawn(_PROBED, {}, trial)["search.1"]
    source = lambda: _saccades(to, dwell=_dwelling_until(trial, to, onset))  # noqa: E731
    go = _GO + (relay == "after a timed cue")
    assert _exit_frame(trial, source()) >= go, "gaze must leave the window once `go` has begun"
    _, stopped = _stopped(trial, source())
    assert stopped > _exit_frame(trial, source(), "wide"), "it must be in flight as gaze leaves both"

    result = _replayed(trial, source())

    assert result.visited == _RELAYS[relay]
    assert result.outcome is Outcome.CORRECT


def test_a_saccade_the_onset_carried_carries_on_through_an_exit():
    """**The onset carry's saccade, carried on by an exit**: the saccade's onset ends `onset` and
    moves the array (the onset carry), and the eye leaves a 5° fixation window in `jumped`, the
    saccade still in flight. It began before `jumped`, and the exit carries it as it carries any
    saccade in flight on its frame (the PI, 2026-11-06); `asks` scores it where it lands. It counted
    under the narrow reading too, as the saccade the onset carried into the state the exit ended."""
    trial = Trial(start="onset",
                  windows=[ObjectWindows(of="search", radius=1.5), Window("fix", at=(0.0, 0.0), radius=5.0)],
                  states=[State("onset", enter=[Show(_PROBED)],
                                go=[On(SaccadeOnset(), "jumped", do=[_JUMP]),
                                    On(After(1.0), Outcome.NO_FIXATION)]),
                          State("jumped", go=[On(Exited("fix"), "asks"), On(After(1.0), Outcome.ABORT)]),
                          State("asks", go=_asks())])
    to = _drawn(_moved(_PROBED, _JUMP), {}, trial)["search.1"]
    _, confirmed, _ = _timeline(trial, to)
    left = _exit_frame(trial, _saccades(to))
    _, stopped = _stopped(trial, _saccades(to))
    assert confirmed < left < stopped, "gaze must leave the window in `jumped`, the eye in flight"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("onset", "jumped", "asks")
    assert result.outcome is Outcome.CORRECT


#: `_drifted`'s `hold`, when it has one: the cue comes 0.41 s into the trial, on frame 206, five
#: frames after the eye first moves (frame 201) and with the saccade in flight.
_CUED = 0.41


def _drifted(begun: str, exits: int) -> Trial:
    """The exit carry's boundary: gaze saccades to just inside the edge of the window the last exit
    leaves, where `near` also takes it, and drifts out across that edge, as `_drift` draws it.
    `begun` "fix": `fix`, with no cue, is left for `left` as gaze leaves a 4° window. "hold": `hold`,
    in which the saccade begins, keeps gaze in that window, leaving it an abort, for `_CUED`, and
    the cue, `go`, is left for `left` so. With two `exits`, `left` is left for `asks` as gaze leaves
    a 6° window, `wide`, and the saccade leaves the 4° one in flight. The last state asks for a
    saccade to `near`."""
    reach = 4.0 if exits == 1 else 6.0
    asks = State("left" if exits == 1 else "asks", go=[On(SaccadeTo("near"), Outcome.CORRECT),
                                                       On(After(0.3), Outcome.NO_RESPONSE)])
    second = ([] if exits == 1 else
              [State("left", go=[On(Exited("wide"), "asks"), On(After(1.0), Outcome.ABORT)])])
    first = ([State("fix", go=[On(Exited("fix"), "left"), On(After(1.0), Outcome.NO_FIXATION)])]
             if begun == "fix" else
             [State("hold", go=[On(Exited("fix"), Outcome.ABORT), On(After(_CUED), "go")]),
              State("go", go=[On(Exited("fix"), "left"), On(After(1.0), Outcome.NO_FIXATION)])])
    return Trial(start=first[0].name,
                 windows=[Window("fix", at=(0.0, 0.0), radius=4.0),
                          Window("wide", at=(0.0, 0.0), radius=6.0),
                          Window("near", at=(reach + 0.5, 0.0), radius=1.5)],
                 states=[*first, *second, asks])


def _drift(exits: int) -> list:
    """`_drifted`'s gaze path: the origin for 200 samples, a 10-sample saccade to 0.02° inside the
    edge of the window the last exit leaves (4° or 6°), drift outward at 0.02° a sample (10°/s, too
    slow to be a saccade) for 40, then still."""
    to = 3.98 if exits == 1 else 5.98
    path = [(0.0, 0.0)] * 200 + [(to * j / 10, 0.0) for j in range(1, 11)]
    return path + [(to + 0.02 * j, 0.0) for j in range(1, 41)] + [(to + 0.8, 0.0)] * 400


@pytest.mark.parametrize("exits", [1, 2], ids=["one exit", "through a second exit"])
@pytest.mark.parametrize("begun", ["fix", "hold"],
                         ids=["begun in the state the exit ended", "begun before the cue"])
@pytest.mark.parametrize("seed, outcome", [(5, Outcome.CORRECT), (6, Outcome.NO_RESPONSE)],
                         ids=["it stops on the next state's first frame", "it stops on the exit's frame"])
def test_an_exit_carries_a_saccade_only_if_its_eye_stops_in_the_next_state(seed, outcome, begun,
                                                                           exits):
    """**The exit carry's boundary** (the review's M2), as the onset carry's is pinned: **in
    flight** on the exit's frame. The eye saccades to just inside a window's edge, where `near` also
    takes it, and drift too slow to be a saccade carries gaze across the edge. With one noise draw
    gaze leaves on the frame before the detector's stop field puts the eye at rest, so the stop is
    the next state's first frame and the saccade carries, scored in `near`; with the other it leaves
    on the stop's own frame, the eye at rest already, and nothing carries: it did not take the eye
    out. **Wherever it began** (the PI, 2026-11-06, "Yes, count it"): in the state the exit ended, or
    in `hold`, before the cue, which comes while it is in flight. **Through a second exit, that same
    saccade alone**: it leaves a 4° window in flight, so the first exit carries it, and it carries
    on through the second, as gaze drifts out of a 6° one, only if it is still in flight on that
    exit's frame."""
    trial = _drifted(begun, exits)
    source = lambda: _replay_path(_drift(exits), seed=seed)  # noqa: E731
    last = _exit_frame(trial, source(), "fix" if exits == 1 else "wide")
    _, stopped = _stopped(trial, source())
    assert last + 1 == stopped + (outcome is Outcome.NO_RESPONSE), \
        "gaze must leave on the frame the case names"
    if exits == 2:
        assert _exit_frame(trial, source()) < stopped - 1, "it must leave the 4° window in flight"
    if begun == "hold":
        [(onset, _, _)] = _timelines(trial, source())
        cue = round(_CUED / _PROBE_FRAME) + 1
        assert onset + 2 < cue <= _exit_frame(trial, source()), \
            "the eye must move before the cue, and leave the 4° window after it"

    result = _replayed(trial, source())

    assert result.visited == ((("fix",) if begun == "fix" else ("hold", "go"))
                              + (("left",) if exits == 1 else ("left", "asks")))
    assert result.outcome is outcome


def test_entering_a_window_carries_the_saccade_in_flight():
    """**`Entered` carries as any edge does** (the PI, 2026-11-06, "Count it both ways": a saccade
    in flight when a state begins counts in that state): `fix` is left for `check` as gaze enters
    the target's window, which it does before the saccade that took it there has stopped, and
    `check` asks for a saccade to the target. That saccade began in `fix` and is in flight as
    `check` begins, so it counts there, scored where it lands, the target. From XC-410 (2026-10-30)
    until that answer `Entered` carried nothing (engineering, the review of the exit carry, its M1)
    and `check` had no response."""
    trial = _probe([State("fix", enter=[Show(_PROBED)],
                          go=[On(Entered("search.target"), "check"), On(After(1.0), Outcome.NO_FIXATION)]),
                    State("check", go=_asks())])
    to = _drawn(_PROBED, {}, trial)["search.1"]
    _, stopped = _stopped(trial, _saccades(to))
    world = Tracked(Tracker(), _fitted_mapping(), trial, _PROBE_FRAME, {}, source=_saccades(to))
    entered = next(frame for frame in range(1, 400)
                   if (world.display({}, frame), world.in_window("search.1", frame))[1])
    assert entered < stopped, "gaze must enter the window before the eye stops"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("fix", "check")
    assert result.outcome is Outcome.CORRECT


# A saccade in flight when a state begins counts in that state (the PI, 2026-11-06, asked in the UI):
# "A task can wait for the go saccade in two ways: (1) the go state ends when the eye leaves the
# fixation window, and the next state waits for it to land on the target; or (2) the go state itself
# waits for a saccade to the target. Your answer now counts a saccade begun just before the go cue in
# way 1. In way 2 it still scores 'no response', because a saccade only counts for the state it began
# in. Should way 2 count it too?" "Count it both ways (Recommended)": "The same eye movement scores
# the same whichever way the task is written: a saccade already under way at the go cue counts where
# it lands. The rule that a saccade counts only in the state it began in gets one exception: a
# saccade in flight when the go cue's state begins." The engine cannot know which state is the go
# cue's, so any state entered while a saccade is in flight, whatever edge entered it, takes it, for
# its landing alone, if its eye stops there; the onset, timer and exit carries are that one rule.


def _cued(wiring: str) -> Trial:
    """Review 8's three wirings of one cue (its `q3_wirings.py`): `hold` shows the array and keeps
    gaze in a 4° fixation window, leaving it an abort, for 0.4 s; then the cue, `go`, on frame `_GO`.
    "The cue's state asks itself": `go` asks for a saccade to the target. "An exit relays it": `go`
    is left for `respond`, which asks, as gaze leaves the window. "An onset relays it": `go` is left
    for `respond` on a saccade's onset. 0.3 s without, no response."""
    respond = State("respond", go=_asks())
    go = {"the cue's state asks itself": State("go", go=_asks()),
          "an exit relays it": State("go", go=[On(Exited("fix"), "respond"),
                                               On(After(0.3), Outcome.NO_RESPONSE)]),
          "an onset relays it": State("go", go=[On(SaccadeOnset(), "respond"),
                                                On(After(0.3), Outcome.NO_RESPONSE)])}[wiring]
    return Trial(start="hold",
                 windows=[ObjectWindows(of="search", radius=1.5), Window("fix", at=(0.0, 0.0), radius=4.0)],
                 states=[State("hold", enter=[Show(_PROBED)],
                               go=[On(Exited("fix"), Outcome.ABORT), On(After(0.4), "go")]),
                         go, *([] if wiring == "the cue's state asks itself" else [respond])])


@pytest.mark.parametrize("wiring, visited, outcome", [
    ("the cue's state asks itself", ("hold", "go"), Outcome.CORRECT),
    ("an exit relays it", ("hold", "go", "respond"), Outcome.CORRECT),
    ("an onset relays it", ("hold", "go"), Outcome.NO_RESPONSE),
], ids=["the cue's state asks itself", "an exit relays it", "an onset relays it"])
def test_a_saccade_under_way_at_the_go_cue_counts_where_it_lands_however_the_cue_asks(
        wiring, visited, outcome):
    """**Review 8's wiring probe**: one eye trace, the eye first moving on frame 199, two frames
    before the cue (frame 201), the detector's onset on 197, gaze leaving the 4° window on 203, and
    the eye landing on the target, the detector's run closing on 212. **Way 2, the cue's own state
    asking, now scores it where it lands, as way 1, the exit's relay, already did** (the PI,
    2026-11-06, "Count it both ways"); until that answer way 2 had no response. **An onset relay
    does not**: the saccade counts in `go`, in flight as it begins, for its landing alone, and its
    onset, before `go`, never satisfies a `SaccadeOnset` there, so `go` asks for no landing, the
    saccade lands unasked, and `go` runs out, no response, as before the answer."""
    trial = _cued(wiring)
    to = _drawn(_PROBED, {}, trial)["search.1"]
    source = lambda: _saccades(to, dwell=198)  # noqa: E731
    assert _GO == 201
    assert [(onset, landed) for onset, _, landed in _timelines(trial, source())] == [(197, 212)]
    assert _exit_frame(_cued("an exit relays it"), source()) == 203

    result = _replayed(trial, source())

    assert result.visited == visited
    assert result.outcome is outcome


@pytest.mark.parametrize("late, outcome", [(0, Outcome.CORRECT), (1, Outcome.NO_RESPONSE),
                                           (2, Outcome.NO_RESPONSE)],
                         ids=["it stops on the state's first frame", "it stops a frame before",
                              "two frames before"])
def test_a_saccade_at_rest_before_a_state_s_first_frame_counts_for_nothing_there(late, outcome):
    """**The boundary, for any edge** (the exit carry's and the onset carry's, as pinned): a state
    entered by a timer from the entry of the state before, `late` frames after the frame the
    detector's stop field puts the eye at rest on. On that frame the saccade was in flight as the
    state began: it counts, scored at the target. A frame or two later it had stopped in the state
    before, where it landed, and counts for nothing in the state that asks, though the detector
    closes its run there."""
    to = _drawn(_PROBED, {}, _straddled(None, 1))["search.1"]
    onset, _, landed = _timeline(_straddled(None, 1), to)
    _, stopped = _stopped(_straddled(None, 1), _saccades(to))
    trial = _straddled(None, last=stopped - 1 + late)
    assert onset < stopped - 1 + late + 1 <= landed, \
        "begun before the state, and its run closed in it"

    result = _replayed(trial, _saccades(to))

    assert result.visited == ("before", "after")
    assert result.outcome is outcome


# ---------------------------------------------------------------------------
# Judging a window builds nothing in its frame (XC-413)
# ---------------------------------------------------------------------------
#
# `in_window` runs on every frame for every window a guard asks about (`run.run_trial`'s
# membership), so CLAUDE.md's hot-path discipline holds it: nothing allocated per frame. Until
# 2026-10-28 every call built a list of the eyes' positions, a one-eye tuple, two generators for
# their mean, the window's center again from however the task wrote it, and each eye's gaze again
# from the tracker's sample, window after window.

#: The settings `_judged_world`'s trial runs with.
_JUDGED = {"ecc": 12.0, "dir": 200.0, "r": 2.0}


def _judged_world():
    """A world over a window centered by eccentricity and direction, each a setting, and an array
    moved by an `Update`, its family scoring the left eye; with its tracker, its trial, and the
    array as shown and as moved."""
    from wl_xcon.task import Window

    shown = Stimulus("search", at=(0.0, 0.0), looks=_RING)
    move = Update("search", at=Polar(P("ecc"), P("dir")))
    trial = Trial(
        start="shown",
        windows=[Window("w", at=Polar(P("ecc"), P("dir")), radius=P("r"), on="s"),
                 ObjectWindows(of="search", radius=1.0, eye="left")],
        states=[
            State("shown", enter=[Show(Stimulus("s", at=Polar(P("ecc"), P("dir")))), Show(shown)],
                  go=[On(After(0.04), "moved")]),
            State("moved", enter=[move], go=[On(Hold("search.1", _HOLD), Outcome.CORRECT),
                                             On(After(0.5), Outcome.NO_RESPONSE)]),
        ],
    )
    tracker = Tracker()
    world = Tracked(tracker, _fitted_mapping(), trial, _FRAME, _JUDGED)
    return world, tracker, trial, shown, _moved(shown, move)


def test_judging_a_window_builds_nothing_in_its_frame():
    """Once the frame's display has run, as the trial loop runs it before asking: a window centered
    by settings, an array's object windows before and after an `Update` moves them, an object only
    a larger set would have, a window the task does not have, each for both eyes and for each eye
    alone, with gaze fresh and with it stale."""
    world, tracker, _, shown, moved = _judged_world()

    built = set()
    for frame, array, at in ((1, shown, (3.0, 0.0)), (2, moved, (-11.0, -4.0)), (100, moved, None)):
        if at is not None:
            tracker.accept(parse(_payload(*at), at=world.when(frame)))
        world.display({"s": Stimulus("s", at=(0.0, 0.0)), "search": array}, frame)
        for name in ("w", "search.1", "search.target", "search.distractor", "search.5", "nowhere"):
            for eye in ("both", "left", "right"):
                built.update(built_on(world.in_window, name, frame, eye))

    assert sorted(built) == []


def test_a_window_center_resolved_before_the_trial_follows_an_update_that_moves_the_array():
    """Resolved between trials, each placement's centers are swapped in on the frame the display
    first carries the `Update`: gaze where object 1 is drawn after it, by eccentricity and direction
    from settings, is inside its window, and gaze where object 1 was is no longer. Before it, the
    windows are where the `Show` drew the array."""
    world, tracker, trial, shown, moved = _judged_world()
    old = _drawn(shown, _JUDGED, trial)["search.1"]
    new = _drawn(moved, _JUDGED, trial)["search.1"]
    assert _apart(old, new) > 2.0

    def at(frame: int, gaze, array) -> bool:
        tracker.accept(parse(_payload(*gaze), at=world.when(frame)))
        world.display({"s": Stimulus("s", at=(0.0, 0.0)), "search": array}, frame)
        return world.in_window("search.1", frame, "left")

    assert at(1, old, shown) and not at(2, new, shown)
    assert at(3, new, moved) and not at(4, old, moved)


#: **What a frame of a running trial builds** (XC-414): only the tuples a function's interface
#: returns each frame, once a frame however many windows are asked. Until 2026-10-29 each eye's
#: conversion also built its dual-Purkinje vector (`eye.EyeReading.dpi`), its map and offset as a
#: pair (`Mapping._for`), the map's own pair before the offset was added (`EyeMap.degrees`) and its
#: polynomial's six terms.
_ONCE_A_FRAME = {
    # Each eye's gaze in degrees, `(x, y)`: what the map returns for that eye's raw vector, given
    # as its two numbers (`calibration.Mapping.degrees_of`), once a frame for each eye.
    ("Mapping.degrees_of", "tuple"),
    # The two eyes' mean, `(x, y)`, which the saccade detector is fed (`saccade.Detector.accept`).
    ("Tracked.gaze_cyclopean", "tuple"),
}


def test_each_eye_s_gaze_is_converted_once_a_frame_and_builds_only_the_map_s_tuples():
    """Where the frame's gaze is first read, for the detector, as the display reads it: each eye's
    sample through its map builds the tuples the map's interface returns, and nothing else does."""
    world, tracker, _, _, _ = _judged_world()
    tracker.accept(parse(_payload(3.0, 0.0), at=world.when(1)))

    assert set(built_on(world.gaze_cyclopean, 1)) <= _ONCE_A_FRAME


def test_a_second_sample_within_a_frame_is_judged_not_the_frame_s_first():
    """Each eye's gaze is converted once a frame, and again when the tracker accepts a sample
    since: after a second sample in the frame, a window is judged by it, and the detector's mean
    is taken from it, whichever is asked first. Keyed by the frame alone, either would read the
    frame's first sample."""
    from wl_xcon.task import position_of

    on_w = position_of(Polar(_JUDGED["ecc"], _JUDGED["dir"]), {})

    def second_sample():
        world, tracker, _, _, _ = _judged_world()
        tracker.accept(parse(_payload(*on_w), at=world.when(1)))
        world.display({}, 1)
        assert world.in_window("w", 1)
        tracker.accept(parse(_payload(-20.0, 10.0), at=world.when(1)))
        return world

    window_first = second_sample()
    assert not window_first.in_window("w", 1)
    assert window_first.gaze_cyclopean(1) == pytest.approx((-20.0, 10.0), abs=1e-6)

    mean_first = second_sample()
    assert mean_first.gaze_cyclopean(1) == pytest.approx((-20.0, 10.0), abs=1e-6)
    assert not mean_first.in_window("w", 1)


# ---------------------------------------------------------------------------
# A frame of a running trial builds nothing (XC-414)
# ---------------------------------------------------------------------------
#
# CLAUDE.md: "Inside trial loops: no allocation". Measured on the whole frame, `run.run_trial`'s
# loop as it runs one (`run._Loop.frame`), never on its pieces, so whatever the frame calls is
# read. Until 2026-10-29 every frame built the loop's membership and the windows' insides as two
# dicts, an iterator over each array the display switches and over an alias's objects, each eye's
# map conversion's pairs, and the saccade detector's lists, slices and generators.

#: **What a frame that takes an edge builds besides** (XC-414): the trial's record of the
#: transition, which `run.run_trial` returns, and the effects it hands the port. Preallocating that
#: record -- every presentation, change and scored response a trial can make, sized from what the
#: task declares -- is a design of its own (the engine spec's §2 item 6), not this.
_A_TRANSITION = {
    # Each record `collections.namedtuple` builds (`run.Shown`, `Placed`, `Changed`): its fields,
    # packed into the tuple it is, by the `__new__` it generates, named here by its record
    # (`_RECORDS`) where it is a `<lambda>` like any other.
    ("Shown.__new__", "tuple"),
    ("Placed.__new__", "tuple"),
    ("Changed.__new__", "tuple"),
    # An `Update`'s stimulus as the display carries it after, made from the one there with the
    # fields the `Update` sets (`dataclasses.replace`): the call's arguments, packed.
    ("_apply", "tuple"),
    ("_apply", "dict"),
    ("_apply", "arguments"),
    # The simulator's effects port, logging each mark and reward as it leaves the loop
    # (`run.Recorded`); a rig's port is the card's.
    ("Recorded.mark", "tuple"),
    ("Recorded.reward", "tuple"),
}


def _records() -> dict:
    """Each record's generated `__new__` by its record's name (`built_on`'s `named`): compiled from
    a string as a `<lambda>`, it is told from any other lambda only by being this code object
    (XC-414's review, M2)."""
    from wl_xcon.run import Changed, Confirmed, Placed, Shown

    return {record.__new__.__code__: f"{record.__name__}.__new__"
            for record in (Shown, Placed, Changed, Confirmed)}


class _Arrived:
    """A gaze source handing over samples already parsed, one a poll, as `eye.Replay` hands over the
    same samples, parsed as they are polled: what a frame does with a sample, measured apart from
    parsing a datagram into one (`eye.parse`, which builds the sample)."""

    def __init__(self, samples: list) -> None:
        self.samples = samples
        self.polled = 0

    def poll(self, at: float):
        if self.polled >= len(self.samples):
            return None
        sample = self.samples[self.polled]
        self.polled += 1
        return sample


@pytest.mark.parametrize("one_position", [False, True], ids=["each eye", "one position"])
@pytest.mark.parametrize("fixation_codes", [False, True])
def test_a_frame_of_a_running_trial_builds_only_each_eye_s_gaze_and_their_mean(
        monkeypatch, fixation_codes, one_position):
    """**Every frame `run_trial` runs of the reference search task**, through `gaze.Tracked`, the
    rig's gaze world, with the animal fixating, the array shown, a saccade to the target confirmed by
    the detector, landing there and held: a frame that takes no edge builds only the tuples a
    function's interface returns each frame (`_ONCE_A_FRAME`), and one that takes an edge, besides
    them, only its record (`_A_TRANSITION`). **The path, not the piece** (XC-414's review, M1): each
    frame is measured as `run_trial` calls it, `_Loop.frame` wrapped on the class, which must be
    called once for each frame the trial ran, and `run_trial`'s own code, which runs every frame
    of it, builds nothing. Not seen by this, a call: the confirming frame's `Saccade`, the
    detector's result. **With the eye-calibration codes too** (`fixation_codes`, as `taskd` runs
    every trial; the eye-calibration codes design, 2026-12-08): the frame that strobes
    `FIXATION_ACQUIRED` takes no edge, and builds only what the simulator's port logs it with
    (`Recorded.mark`'s tuple; a rig's port is the card's). **With one position taken from both
    eyes** (`one_position`, `eyes.Eyes`), the right lost and back throughout, both lost once, and
    the record of it overfull: not one object more."""
    from tasks.visual_search import search
    from wl_xcon import run

    to = _search_drawn()["search.1"]
    samples = [parse(text, at=(n + 1) * _SEARCH_FRAME)
               for n, (_, text) in enumerate(_saccades(to).payloads)]
    eyes = None
    if one_position:
        gone = lost_eye("no P4")
        samples = [Sample(sample.at, gone if n == 100 else sample.left,
                          gone if n == 100 or n % 40 < 5 else sample.right)
                   for n, sample in enumerate(samples)]
        eyes = Eyes(EyeRule(return_after_s=0.02, room=8), _SEARCH_FRAME)
    world = Tracked(Tracker(), _fitted_mapping(), search, _SEARCH_FRAME, _SEARCH,
                    source=_Arrived(samples), eyes=eyes)
    effects = Recorded()
    frame_of = run._Loop.frame
    records = _records()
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
    result = run_trial(search, world, _SEARCH_FRAME, values=_SEARCH, effects=effects,
                       fixation_codes=fixation_codes)

    assert result.outcome is Outcome.CORRECT
    assert result.visited == ("await_fix", "hold_fix", "array_on", "verify")
    assert measured == list(range(1, result.frames + 1))
    assert world.detector.ready and not world.detector.in_flight
    assert builds_of(run_trial) == []
    marked = [code for kind, code in effects.log if kind == "mark"]
    assert (256 in marked and 257 in marked) is fixation_codes
    logged = {("Recorded.mark", "tuple")} if fixation_codes else set()
    assert sorted(steady - _ONCE_A_FRAME - logged) == []
    assert sorted(took - _ONCE_A_FRAME - _A_TRANSITION) == []
    if one_position:
        assert {change.eyes for change in eyes.changes()} == {"left", "both", "none"}
        assert eyes.incomplete_from is not None


#: A task whose one window is centered by a whole-point setting (the gaze-followups review's first,
#: I1), judged only by `SaccadeTo`, so a trial with no saccade never asks about it. Its setting's
#: choices are positions: one that can hold no value is refused at load, and a run that would start
#: with it unset is refused before it starts (XC-415; the PI, 2026-10-30, "Refuse to start").
_NEVER_ASKED_TASK = """
from wl_xcon.photometry import Gray
from wl_xcon.task import (
    CRITERION, NO_CHOICE, NOT_DIFFICULTY, OWED, After, Counting, Disc, Meaning, On, Outcome, P,
    Param, Polar, ReactionTime, SaccadeTo, Show, State, Stimulus, Task, Trial, Window,
)

trial = Trial(
    start="only",
    params=[Param("where", unit="deg", choices=(Polar(8.0, 0.0), Polar(-8.0, 0.0)))],
    windows=[Window("w", at=P("where"), radius=1.0, on="t")],
    states=[State("only",
                  enter=[Show(Stimulus("t", at=(0.0, 0.0), looks=Disc(size=0.5, color=Gray(40.0))))],
                  go=[On(SaccadeTo("w"), Outcome.CORRECT), On(After(0.05), Outcome.NO_RESPONSE)])],
    counting=Counting(after_stimulus=OWED, appears="only"),
)
TASK = Task(
    {"only": trial},
    default="only",
    reaction_time=ReactionTime("only", (Outcome.CORRECT,), "the one state's length"),
    choice=NO_CHOICE,
    meanings={"where": Meaning(NOT_DIFFICULTY, CRITERION, note="where the window is")},
)
"""


def test_a_window_no_trial_asks_about_raises_only_when_asked(tmp_path):
    """**A window that cannot be placed with a trial's values raises where it is asked about, never
    when the world is built** (the gaze-followups review, I1): a session whose trials never ask
    about it runs to its end, as it did before XC-413 resolved each window between trials, and
    the window still raises when asked. Raised at the build, it stopped the session on its first
    trial. Its setting holds a number, which is no position: `wlx run --set where=5` binds one,
    since `wlx run` takes no pre-flight (XC-159); a setting with no value is refused before the
    run starts (below)."""
    path = tmp_path / "never_asked.py"
    path.write_text(_NEVER_ASKED_TASK)
    built = []

    def world(trial, values, index):
        built.append(Tracked(Tracker(), _fitted_mapping(), trial, 0.008, values,
                             source=Replay(payloads=[(0.0, _payload(0.0, 0.0, frame=n))
                                                     for n in range(100)])))
        return built[-1]

    spec = SessionSpec(
        task=str(path), allocation="tasks/allocation.py", root=tmp_path,
        session_id="2027-01-14_01", subject="testmonk", trials=2, frame_period=0.008, seed=11,
        values={"where": 5.0}, bounds=_calibration_bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=DIRECT, session_kind="training",
        calibration=SRGB,
    )
    session = _marked(Session(spec, card=Card(), pump=Pump(), world=world))

    session.run()

    assert session.stopped_because == "every block is finished"
    assert len(built) == 2
    with pytest.raises(TypeError):
        built[-1].in_window("w", 1)


def test_a_window_whose_setting_has_no_value_refuses_the_run_before_it_is_judged(tmp_path):
    """XC-415 (the PI, 2026-10-30, "Refuse to start": "A stimulus that cannot be drawn is a case
    where the run cannot proceed"): the window above, asked about on every frame (`Entered`), with
    its setting given no value. The run started, and raised when the window was first judged
    (`gaze._placed`), after `RUN_START` was strobed and the run's start row written. It is refused
    before it starts, naming the setting and the window, through the gaze world a rig runs."""
    path = tmp_path / "asked.py"
    text = _NEVER_ASKED_TASK.replace("On(SaccadeTo(\"w\"), Outcome.CORRECT)",
                                     "On(Entered(\"w\"), Outcome.CORRECT)")
    assert text != _NEVER_ASKED_TASK
    path.write_text(text.replace("    CRITERION,", "    CRITERION, Entered,"))
    built = []

    def world(trial, values, index):
        built.append(Tracked(Tracker(), _fitted_mapping(), trial, 0.008, values,
                             source=Replay(payloads=[(0.0, _payload(0.0, 0.0, frame=n))
                                                     for n in range(100)])))
        return built[-1]

    spec = SessionSpec(
        task=str(path), allocation="tasks/allocation.py", root=tmp_path,
        session_id="2027-01-14_01", subject="testmonk", trials=2, frame_period=0.008, seed=11,
        values={}, bounds=_calibration_bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=DIRECT, session_kind="training",
        calibration=SRGB,
    )
    session = _marked(Session(spec, card=Card(), pump=Pump(), world=world))
    before = list(session.card.codes)

    with pytest.raises(SystemExit) as refused:
        session.run()

    assert refused.value.code == (
        "task refused, run not started: setting 'where' places the position of window 'w' and has "
        "no value: neither the task nor the run gives it one, and a window placed by no value "
        "cannot be judged, so the run does not start")
    assert built == [] and session.run_index is None and session.card.codes == before
    assert not (session.directory / "runs.jsonl").exists()
