#!/usr/bin/env python3
"""A sample session whose task is scored in tokens, with an account of every token and every payment
beside it, worked out apart from the record: what wl-xpreproc needs to test its reading of tokens.

    cd <a checkout> && python3 tools/token_session.py OUT

writes, whole or refused if there is something at OUT:

    OUT/<session id>/     the session folder as `wl_xcon.taskd` writes it: `xcon/`, its manifest and
                          its `DONE`. Three runs of `tests/fixtures/token_task.py`, a task of ours for
                          this alone, in no task library, its animal's every trial written down here
                          (`RUNS`)
    OUT/expected.json     what the record should say (`account`): for each trial its balance at the
                          start and the end, every change between, what it paid; each hand token,
                          exchange, refusal, pay-out and loss; and the day's fluid. It is worked out
                          from `RUNS` and the rules below by a few lines of arithmetic here, never
                          read from the record and never by the program's own token code. This tool
                          then compares the two (`disagreements`) and refuses to finish if they differ

**What happens in it**, each at least once: tokens gained on a frame of the trial and at its end, and
lost; a gain past the maximum of six and a loss past zero, the rest refused; tokens a person gives and
takes, during a run and before one; a full row of six exchanged and wholly paid; a full row at twice
the size, held to the size's maximum, which spends four and keeps two; an exchange refused, a person
having set its size to 0 mL; tokens a person pays out, in a pause and between runs; and tokens left at
the end of a run, lost as the next run started, and at the end of the session.

**What cannot happen in it, so is not here**:

- **An exchange owed** (`exchange_owed`). Only a kiosk's lane writes it. A rig's next trial waits for
  the pump, so a rig owes none; and a kiosk's lane refuses a person's pay-out, so no one session can
  hold both.
- **The triggers `FullRow` and `CashOut`**, an exchange as the row fills or as the animal asks. They
  need the Rust trial engine, and a task declaring one is refused at load here. A full row is
  exchanged below because the every-fourth-trial exchange finds it full.
- **Tokens lost on a run's own end row** (`lost_at_end` above 0). A `wlx taskd` session, as this is,
  holds them for a pay-out (`tokens_held`) and writes the loss later, in a `tokens_lost` row.

**Every trigger, size and trial here was chosen to reach those, not for an animal.** A simulation,
start to end: no animal, no water, no eye tracker; `config.json` carries `demo`, its gaze `scripted`, so
nothing reads it as a real session. **Its clocks are the simulated session's**, a frame 1/240 s, and a
person's act between runs `ACT_S` after what came before it; its times say nothing of a rig.

The paths its record holds are relative to the folder this is run from, so it names no computer and no
person when that is the checkout; read a record through all the same before committing it.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wl_xcon import codelog, handoff, software  # noqa: E402
from wl_xcon.actor import Box  # noqa: E402
from wl_xcon.bounds import Bounds, Ceiling, Floor  # noqa: E402
from wl_xcon.cli import _load_rig  # noqa: E402
from wl_xcon.dio import Simulated as Card  # noqa: E402
from wl_xcon.geometry import stand_in_housings  # noqa: E402
from wl_xcon.link import (  # noqa: E402
    HandTokens, Pause, PayOut, Resume, SetParameter, Simulated as Link, Stop,
)
from wl_xcon.photometry import SRGB  # noqa: E402
from wl_xcon.run import Scripted  # noqa: E402
from wl_xcon.task import Entered, SaccadeTo  # noqa: E402
from wl_xcon.taskd import Demo, RunSpec, Session, SessionSpec  # noqa: E402
from wl_xcon.welfare import Deployment, Simulated as Pump  # noqa: E402

FRAME_S = 1 / 240
ANIMAL = "testmonk"
#: The demo's gaze, as its record says it.
GAZE = "scripted"
TASK = ROOT / "tests" / "fixtures" / "token_task.py"
PERSON = Box("demo")
#: The seconds a person takes to act between runs.
ACT_S = 5.0

# --- The rules, said again here for the account: the task's, and the animal's limits -----------------

#: What a trial does to the balance, by how the animal plays it: `(reason, count)`, in order.
PLAYED = {
    "right": (("action:landed", 1), ("correct", 1)),
    "early": (("action:landed", 1),),
    "wrong": (("wrong_target", -2),),
    "none": (),
}
OUTCOMES = {"right": "correct", "early": "target_break", "wrong": "wrong_target",
            "none": "no_response"}
#: The most tokens held, and the completed trials between exchanges. A target left early is shown
#: again, so it is no completed trial.
MOST, EVERY = 6, 4
#: In µL, whole numbers, so the account's sums are exact: a correct trial's reward, what one token
#: pays to start with, and the most one exchange pays.
CORRECT_UL, TOKEN_UL, EXCHANGE_MOST_UL = 100, 50, 400


class Step(NamedTuple):
    """One trial: how the animal plays it, and what a person did before it: what one token pays from
    then, in µL, the tokens given (or, below 0, taken), and whether the tokens were paid out in a
    pause."""

    played: str
    token_ul: int = TOKEN_UL
    hand: int = 0
    paid_out: bool = False


#: The session: each run's trials, and whether a person pays out the tokens it ends with.
RUNS = (
    ((
        Step("right"), Step("wrong"), Step("wrong"), Step("none"),   # an exchange due at 0: none
        Step("right"), Step("right"), Step("early"), Step("right"),  # one refused at the maximum
        Step("right"),                                               # a full row, wholly paid
        Step("right", hand=3), Step("wrong"), Step("right", hand=-1),
        Step("right", token_ul=100),                                 # a full row, held to the cap
        Step("right", token_ul=100), Step("right", token_ul=100, paid_out=True),
        Step("right", token_ul=100), Step("right", token_ul=0),      # refused: it pays nothing
        Step("none"),
    ), True),
    ((Step("right", hand=1), Step("right")), False),                 # lost as the next run starts
    ((Step("right"), Step("right"), Step("early")), False),          # lost as the session ends
)


def account() -> dict:
    """**What the record should say**, from `RUNS` and the rules above alone. Volumes are counted in
    whole µL and written in mL."""
    trials, hands, exchanges, refusals, payouts, lost, runs = [], [], [], [], [], [], []
    balance = given = gone = fluid = number = 0

    def paid(token_ul: int) -> tuple[int, int]:
        """The tokens an exchange of the whole balance spends, and what it pays, in µL."""
        spent = min(balance, EXCHANGE_MOST_UL // token_ul)
        return spent, spent * token_ul

    for run, (steps, pays_out) in enumerate(RUNS):
        completed, last_ul = 0, TOKEN_UL
        for index, step in enumerate(steps):
            number += 1
            if step.paid_out:
                spent, ul = paid(last_ul)
                balance, gone, fluid = balance - spent, gone + spent, fluid + ul
                payouts.append({"run": run, "trial_number": number, "spent": spent,
                                "kept": balance, "ml": ul / 1000})
            if step.hand:
                taken = max(min(step.hand, MOST - balance), -balance)
                balance += taken
                given, gone = given + max(taken, 0), gone + max(-taken, 0)
                hands.append({"run": run, "trial_number": number, "asked": step.hand,
                              "count": taken, "balance": balance})
            start, changes = balance, []
            for reason, count in PLAYED[step.played]:
                taken = max(min(count, MOST - balance), -balance)
                if taken:
                    changes.append({"kind": "gain" if taken > 0 else "loss", "count": taken,
                                    "reason": reason})
                if taken != count:
                    changes.append({"kind": "refused", "count": count - taken, "reason": reason})
                balance += taken
                given, gone = given + max(taken, 0), gone + max(-taken, 0)
            ul = CORRECT_UL if step.played == "right" else 0
            counted = step.played != "early"
            completed += counted
            reason = f"every {EVERY} trials"
            if counted and completed % EVERY == 0 and balance > 0:
                if step.token_ul == 0:
                    refusals.append({"run": run, "trial_index": index, "reason": reason,
                                     "balance": balance})
                else:
                    spent, pays = paid(step.token_ul)
                    balance, gone, ul = balance - spent, gone + spent, ul + pays
                    changes.append({"kind": "exchange", "count": -spent, "reason": reason,
                                    "spent": spent, "kept": balance})
                    exchanges.append({"run": run, "trial_number": number, "spent": spent,
                                      "kept": balance, "ml": pays / 1000})
            fluid += ul
            trials.append({"trial_number": number, "run": run, "index": index,
                           "outcome": OUTCOMES[step.played], "start": start, "end": balance,
                           "changes": changes, "fluid_ml": ul / 1000})
            last_ul = step.token_ul
        runs.append({"run": run, "tokens_held": balance, "lost_at_end": 0})
        if pays_out:
            spent, ul = paid(last_ul)
            balance, gone, fluid = balance - spent, gone + spent, fluid + ul
            payouts.append({"run": run, "trial_number": None, "spent": spent, "kept": balance,
                            "ml": ul / 1000})
        if balance:
            lost.append({"count": -balance})
            gone, balance = gone + balance, 0
    return {"about": "worked out by tools/token_session.py from its own script, never from the "
                     "record; a volume is commanded mL",
            "rules": {"most": MOST, "every": EVERY, "correct_ml": CORRECT_UL / 1000,
                      "exchange_most_ml": EXCHANGE_MOST_UL / 1000},
            "trials": trials, "hand_tokens": hands, "exchanges": exchanges,
            "exchanges_refused": refusals, "payouts": payouts, "tokens_lost": lost, "runs": runs,
            "given": given, "gone": gone, "fluid_ml": fluid / 1000}


def disagreements(folder: Path, expected: dict) -> list[str]:
    """Each place the session at `folder` and the account `expected` differ, a sentence each; none
    where they agree."""
    def rows(name: str) -> list[dict]:
        text = (folder / "xcon" / name).read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines()]

    def differs(was: object, meant: object) -> bool:
        if isinstance(meant, float) and isinstance(was, (int, float)):
            return not math.isclose(was, meant, abs_tol=1e-9)
        return was != meant

    found = []

    def compare(what: str, kept: list[dict], meant: list[dict], named=lambda n, one: n + 1) -> None:
        if len(kept) != len(meant):
            found.append(f"{what}: the record holds {len(kept)}, and the account {len(meant)}")
        for n, (row, one) in enumerate(zip(kept, meant)):
            for key, value in one.items():
                if differs(row.get(key), value):
                    found.append(f"{what} {named(n, one)}: {key} is {row.get(key)!r}, and the "
                                 f"account says {value!r}")

    lines, controls, ends = rows("trials.jsonl"), rows("controls.jsonl"), rows("runs.jsonl")
    keys = ("kind", "count", "reason", "spent", "kept")
    if len(lines) != len(expected["trials"]):
        found.append(f"trials: the record holds {len(lines)}, and the account "
                     f"{len(expected['trials'])}")
    compare("trial", [{**line, "start": line["tokens"]["start"], "end": line["tokens"]["end"],
                       "changes": [{key: change[key] for key in keys if key in change}
                                   for change in line["tokens"]["changes"]]} for line in lines],
            expected["trials"], lambda _, one: one["trial_number"])
    for kind, held in (("tokens", "hand_tokens"), ("exchange", "exchanges"),
                       ("exchange_refused", "exchanges_refused"), ("payout", "payouts"),
                       ("tokens_lost", "tokens_lost"), ("exchange_owed", None)):
        compare(kind, [row for row in controls if row["kind"] == kind],
                [] if held is None else expected[held])
    compare("run", [row for row in ends if row["event"] == "end"], expected["runs"],
            lambda n, _: n)
    commanded = (sum(line["fluid_ml"] for line in lines)
                 + sum(row["ml"] for row in controls if row["kind"] == "payout"))
    if differs(commanded, expected["fluid_ml"]):
        found.append(f"fluid: the record's lines and pay-outs come to {commanded:g} mL, and the "
                     f"account to {expected['fluid_ml']:g}")
    return found


# --- The session -----------------------------------------------------------------------------------


class Played:
    """**One trial as the script plays it**: `run.Scripted`, each frame counted for the clock."""

    def __init__(self, played: str) -> None:
        #: The frame the eye enters the fixation window on, the one it leaves for a disc on (after
        #: the hold, before the deadline), the one it leaves the target early on, and a last frame no
        #: trial reaches.
        enters, looks, leaves, last = 10, 120, 140, 1000
        to = {"right": "target", "early": "target", "wrong": "distractor"}.get(played)
        fires = {Entered("fix"): enters}
        if to is not None:
            fires[SaccadeTo(to)] = looks
        where = {frame: "fix" for frame in range(enters, last if to is None else looks)}
        if to is not None:
            where.update({frame: to for frame in range(looks, leaves if played == "early" else last)})
        self._script = Scripted(fires, where)
        self.frames = 0

    def __getattr__(self, name: str):
        return getattr(self._script, name)

    def display(self, visible, frame: int) -> None:
        self.frames = frame


class Wall:
    """**The session's wall clock**: its start, the frames of the trials played, those of the trial
    being played, which the session adds only once it is over, and a person's time between runs."""

    def __init__(self, start: float) -> None:
        self.start = start
        self.session = self.world = None
        self._last = start
        self._trial_from: "float | None" = None

    def passes(self, seconds: float) -> None:
        self.start += seconds

    def __call__(self) -> float:
        if self.session is not None:
            now = self.start + self.session.now()
            # The trial being played: its own frames, until `now` has them.
            if self._trial_from != now:
                self._trial_from = now
                if self.world is not None:
                    self.world.frames = 0
            frames = 0 if self.world is None else self.world.frames
            self._last = max(self._last, now + frames * FRAME_S)
        return self._last


class Desk(Link):
    """**The person at the rig**, who acts through the console's own commands: as each trial begins,
    what the script has them do before a later one, and in a pause the pay-out and the resume."""

    def __init__(self) -> None:
        super().__init__()
        self._paused: list = []

    def begins(self, steps: tuple, index: int) -> None:
        """Trial `index` begins. A setting applies two boundaries after it is sent, the first staging
        it; a hand token and a pause at the next."""
        later = steps[index:index + 3]
        if len(later) > 2 and later[2].token_ul != later[1].token_ul:
            self.queue(SetParameter("reward_token", later[2].token_ul / 1000, PERSON))
        if len(later) == 1:
            self.queue(Stop(PERSON))
            return
        if later[1].hand:
            self.queue(HandTokens(PERSON, later[1].hand))
        if later[1].paid_out:
            self.queue(Pause(PERSON))
            self._paused = [PayOut(PERSON), Resume(PERSON)]

    def idle(self, timeout: float) -> int:
        """Asked only while the session is paused: the next of what the person does there."""
        if self._paused:
            self.queue(self._paused.pop(0))
        return super().idle(timeout)


def session(out: Path, *, start: float) -> Path:
    """The whole session and its account under `out`; returns the session's folder."""
    software.take()
    expected = account()
    rig = _load_rig(ROOT / "tasks" / "rig.py")
    # The demos' stand-in housings: the rig's own are not measured yet (XC-056).
    rig = replace(rig, housings=stand_in_housings(rig.panel_width_cm))
    most = EXCHANGE_MOST_UL / 1000
    limits = Bounds(subject=ANIMAL, ceilings={
        "reward_correct": Ceiling(value=CORRECT_UL / 1000, maximum=0.40, unit="mL"),
        "reward_token": Ceiling(value=TOKEN_UL / 1000, maximum=most, unit="mL"),
        "out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s")},
        minima={"daily_fluid": Floor(value=250.0, unit="mL")})
    spec = SessionSpec(
        task="", allocation=os.path.relpath(ROOT / "tasks" / "allocation.py"), root=out,
        session_id=f"{datetime.fromtimestamp(start):%Y-%m-%d}_00", subject=ANIMAL, trials=0,
        frame_period=FRAME_S, seed=0, values={}, bounds=limits, already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=rig.direct(), session_kind="training",
        calibration=SRGB, demo=Demo(stand_in_housings=True, gaze=GAZE, noise_deg=0.0),
        expected_systems=())
    wall, desk = Wall(start), Desk()
    out.mkdir(parents=True)
    real, codelog._gettime = codelog._gettime, lambda clock: wall() - start
    try:
        made = Session(spec, card=Card(), pump=Pump(), link=desk, wall_clock=wall, host_time=wall,
                       service=True)
        wall.session = made
        made.left_cage(at=start)
        made.head_fixed(at=made.wall_now())
        for number, (steps, pays_out) in enumerate(RUNS):
            def world(trial, values, index, steps=steps):
                desk.begins(steps, index)
                wall.world = Played(steps[index].played)
                return wall.world

            made.world = world
            if steps[0].hand:
                made.receive(HandTokens(PERSON, steps[0].hand))
            made.run(RunSpec(task=os.path.relpath(TASK), trials=100, seed=number + 1, values={}),
                     by=PERSON)
            if made.stop_kind != "operator":
                raise SystemExit(f"token_session: a run stopped: {made.stopped_because}")
            wall.passes(ACT_S)
            if pays_out:
                made.receive(PayOut(PERSON))
                wall.passes(ACT_S)
        made.end_runs(PERSON)
        made.returned_to_cage(at=made.wall_now())
        # As `wlx taskd` ends one: the tokens still held are lost here.
        made.close(how="wlx taskd")
        for _slice in handoff.write(made.directory.parent, now=wall):
            pass
    finally:
        codelog._gettime = real
    folder = made.directory.parent
    found = disagreements(folder, expected)
    if found:
        raise SystemExit("token_session: the record is not what the script's account says:\n"
                         + "\n".join(found))
    (out / "expected.json").write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
    return folder


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("out", type=Path, help="a folder to make; refused where it is there already")
    given = parser.parse_args(argv)
    if given.out.exists():
        parser.error(f"{given.out} is there already; this writes only a new folder")
    print(session(given.out, start=float(int(datetime.now().timestamp()))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
