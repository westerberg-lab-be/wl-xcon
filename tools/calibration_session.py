#!/usr/bin/env python3
"""A demo session holding a real calibration block, with the simulated eye's true optics and every
raw sample beside it: what wl-xpreproc needs to test a fit from end to end.

    cd <a checkout> && python3 tools/calibration_session.py OUT

writes, whole or refused if there is something at OUT:

    OUT/<session id>/     the session folder as `wl_xcon.taskd` writes it: `xcon/`, its manifest and
                          its `DONE`. Run 0 is the session-start block, wl-xtasks' `gaze_calibration`
                          (task code 101) where a checkout holds it, all 19 dots of direct view, the
                          calibration key pressed until a first map is made; run 1 is
                          `tasks/fixation_detection.py`, scored through the session's map
    OUT/optics.json       the truth: each eye's optics, the noise, and P4's limit
    OUT/samples.jsonl     every raw sample the tracker gave, one a frame: `at`, on the clock
                          `words.jsonl`'s `at` is on; its number `n`; `left` and `right`, each eye's
                          first and fourth reflections `p1` and `p4` with `valid` and `why`, a lost
                          eye's reflections null, never zero; and `looked`, where the eyes truly
                          looked, in degrees, before the noise. A few short stretches are lost, in
                          one eye or both (`LOSSES`)

**A simulation, start to end**: no animal, no water, no tracker. `config.json` carries `demo`, its
gaze `simulated optics`, so nothing reads it as a real session. **Its clocks are the simulated
session's**, a frame 1/240 s, so words and samples lie on one time base however fast the computer
was; its numbers say nothing of a rig, and the optics are an assumption (`simeye.Optics`).

The paths its record holds are relative to the folder this is run from, so it names no computer and
no person when that is the checkout; read a record through all the same before committing it.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wl_xcon import codelog, handoff, simeye, simulate  # noqa: E402
from wl_xcon.bounds import Bounds, Ceiling, Floor  # noqa: E402
from wl_xcon.calblock import is_block  # noqa: E402
from wl_xcon.cli import _load_rig  # noqa: E402
from wl_xcon.dio import Simulated as Card  # noqa: E402
from wl_xcon.geometry import stand_in_housings  # noqa: E402
from wl_xcon.link import BY_HAND, Simulated as Link  # noqa: E402
from wl_xcon.photometry import SRGB  # noqa: E402
from wl_xcon.taskd import Demo, RunSpec, Session, SessionSpec  # noqa: E402
from wl_xcon.welfare import Deployment, Simulated as Pump  # noqa: E402

FRAME_S = 1 / 240
ANIMAL = "testmonk"
#: The demo's gaze, as its record says it.
GAZE = "simulated optics"
#: The eyes: the left's camera well off its axis, so its map bends, the right's nearly on it.
LEFT = simeye.Optics(25.0, 10.0, 0.04)
RIGHT = simeye.Optics(5.0, 2.0, 0.01)
#: How far each fixation lands from what it aims at, and where P4 is lost, in degrees.
SCATTER_DEG = 0.2
P4_LIMIT_DEG = 20.0
#: The short stretches lost, in the eye's own seconds (the trials' alone): a blink, then one eye's P4,
#: and so on, the last in the task. Each is shorter than the trial loop carries, so no hold is lost.
LOSSES = tuple(
    simeye.EyeLoss(which, at, at + 0.025, why=why) for which, at, why in (
        ("both", 6.0, "no P1"), ("left", 13.0, "P4 lost"), ("right", 20.0, "P4 lost"),
        ("both", 27.0, "no P1"), ("left", 34.0, "no P1"), ("right", 41.0, "no P1")))
#: **Where P4 lies in each eye's image, and how far the head carries both reflections about it**, in
#: the raw signal's units, once in `SWAY_S`: assumptions, so that P1 less P4, which a fit reads, is
#: the optics' own and neither reflection sits at zero, which some readers take as a lost one.
P4_AT = {"left": (318.0, 236.0), "right": (331.0, 244.0)}
SWAY, SWAY_S = 1.5, 40.0
#: The key pressed this many frames apart while a dot needs it.
PRESS_EVERY = 150


class Kept(simeye.Eye):
    """**The simulated eye, each sample it gives kept**, with the session's time it was given at."""

    def __init__(self, *args, **given) -> None:
        self.samples: list = []
        self.wall = None
        self.frames = 0
        super().__init__(*args, **given)

    def new_trial(self, trial, values, frame_period) -> None:
        super().new_trial(trial, values, frame_period)
        self.frames = 0

    def poll(self, at: float):
        self.frames += 1
        sample = super().poll(at)
        self.samples.append((self.wall(), sample, self.truth[-1]))
        return sample


class Desk(Link):
    """**The person at the rig**: the calibration key, pressed while only it can accept the dot."""

    def __init__(self) -> None:
        super().__init__()
        self.session = None
        self._frames = 0

    def mark_signal(self) -> int:
        session = self.session
        block = None if session is None else session._block
        if block is not None and session._by_hand_open and block.ask is not None and block.ask.by_key:
            self._frames += 1
            if self._frames % PRESS_EVERY == 0:
                return BY_HAND
        return super().mark_signal()


def calibration_task() -> str:
    """wl-xtasks' gaze calibration where a checkout beside or in this one holds it, else this
    checkout's own, which strobes code 0."""
    for held in (ROOT / "wl-xtasks", ROOT.parent / "wl-xtasks"):
        path = held / "tasks" / "gaze_calibration.py"
        if path.is_file():
            return os.path.relpath(path)
    return os.path.relpath(ROOT / "tasks" / "calibration.py")


class Wall:
    """**The session's wall clock**: its start, the frames of the trials played, and those of the
    trial being played, which the session adds only once it is over."""

    def __init__(self, start: float) -> None:
        self.start = start
        self.session = self.eye = None
        self._last = start
        self._trial_from: "float | None" = None

    def __call__(self) -> float:
        if self.session is not None:
            now = self.start + self.session.now()
            # The trial being played: its own frames, until `now` has them.
            if self._trial_from != now:
                self._trial_from, self.eye.frames = now, 0
            self._last = max(self._last, now + self.eye.frames * FRAME_S)
        return self._last


def session(out: Path, *, start: float, task: str, trials: int = 8, seed: int = 3) -> Path:
    """The whole session under `out`; returns its folder."""
    rig = _load_rig(ROOT / "tasks" / "rig.py")
    # The demos' stand-in housings: the rig's own are not measured yet (XC-056).
    rig = replace(rig, housings=stand_in_housings(rig.panel_width_cm))
    limits = Bounds(subject=ANIMAL, ceilings={
        "reward_correct": Ceiling(value=0.10, maximum=0.40, unit="mL"),
        "reward_calibration": Ceiling(value=0.05, maximum=0.40, unit="mL"),
        "out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s")},
        minima={"daily_fluid": Floor(value=250.0, unit="mL")})
    spec = SessionSpec(
        task=task, allocation=os.path.relpath(ROOT / "tasks" / "allocation.py"), root=out,
        session_id=f"{datetime.fromtimestamp(start):%Y-%m-%d}_00", subject=ANIMAL, trials=1000,
        frame_period=FRAME_S, seed=seed, values={}, bounds=limits, already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=rig.direct(), session_kind="training",
        calibration=SRGB, demo=Demo(stand_in_housings=True, gaze=GAZE), expected_systems=())
    eye = Kept(accuracy=0.95, rt_median_s=0.2, early_rate=0.0, seed=seed, realism=simeye.Realism(
        LEFT, RIGHT, scatter_deg=SCATTER_DEG, p4_limit_deg=P4_LIMIT_DEG,
        losses=LOSSES))
    wall, desk = Wall(start), Desk()
    eye.wall = wall
    out.mkdir(parents=True)
    real, codelog._gettime = codelog._gettime, lambda clock: wall() - start
    try:
        made = Session(spec, card=Card(), pump=Pump(), link=desk, wall_clock=wall, host_time=wall)
        wall.eye, wall.session = eye, made
        desk.session = made
        made.world = simulate.agent(simulate.Subject(seed=1), eye, FRAME_S)
        made.left_cage(at=start)
        made.head_fixed(at=made.wall_now())
        for run in (None, RunSpec(
                task=os.path.relpath(ROOT / "tasks" / "fixation_detection.py"), trials=trials,
                seed=2, values={})):
            made.run(run)
            if made.stop_kind != "completed":
                raise SystemExit(f"calibration_session: a run stopped: {made.stopped_because}")
            if run is None and (not is_block(made._task) or made.eyemaps.current.version < 1):
                raise SystemExit("calibration_session: the block made no map")
        made.returned_to_cage(at=made.wall_now())
        made.end()
        for _slice in handoff.write(made.directory.parent, now=wall):
            pass
    finally:
        codelog._gettime = real
    (out / "optics.json").write_text(json.dumps({
        "left": asdict(LEFT), "right": asdict(RIGHT), "raw": "P1 less P4, arbitrary units",
        "model": "wl_xcon.simeye.Optics.raw", "sample_noise_deg": simeye.NOISE_DEG,
        "fixation_scatter_deg": SCATTER_DEG, "p4_limit_deg": P4_LIMIT_DEG,
        "p4_at": P4_AT, "head_sway": SWAY, "lost": [asdict(loss) for loss in LOSSES],
        "samples_hz": round(1 / FRAME_S, 6)}, indent=2) + "\n", encoding="utf-8")
    with open(out / "samples.jsonl", "w", encoding="utf-8") as kept:
        for n, (at, sample, (_seen, x, y)) in enumerate(eye.samples):
            kept.write(json.dumps({"n": n, "at": at, "left": _eye(sample.left, "left", at - start),
                                   "right": _eye(sample.right, "right", at - start),
                                   "looked": [x, y]}) + "\n")
    return made.directory.parent


def _eye(reading, which: str, at_s: float) -> dict:
    """One eye of a sample `at_s` seconds in: its two reflections where its image has them (`P4_AT`,
    both carried alike by the head), or `None`s with why it is lost. The simulated eye gives the
    vector between them alone."""
    if not reading.valid:
        return {"valid": False, "why": reading.why, "p1": None, "p4": None}
    turn = 2.0 * math.pi * at_s / SWAY_S
    p4 = [at + SWAY * sway for at, sway in zip(P4_AT[which], (math.sin(turn), math.cos(turn)))]
    return {"valid": True, "why": reading.why,
            "p1": [at + one for at, one in zip(p4, reading.dpi())], "p4": p4}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("out", type=Path, help="a folder to make; refused where it is there already")
    parser.add_argument("--task", default=None, help="the calibration task; wl-xtasks' by default")
    given = parser.parse_args(argv)
    if given.out.exists():
        parser.error(f"{given.out} is there already; this writes only a new folder")
    start = float(int(datetime.now().timestamp()))
    print(session(given.out, start=start, task=given.task or calibration_task()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
