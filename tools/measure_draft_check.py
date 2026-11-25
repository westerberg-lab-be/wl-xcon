#!/usr/bin/env python3
"""How long the rig's judge of an unsent draft takes between trials (the setting drawings plan's
Call 2 and Task 2; `taskd.Session._judge`, `taskd.JUDGE_BUDGET_S`).

CLAUDE.md: no timing claim without a measurement. The page asks the rig, with `link.Judge`, what an
unsent draft would do; the rig answers it at a boundary -- between trials, lengthening the gap
between two trials by what the judge takes, or in a pause's pass, lengthening a pause's response to
Stop, Resume and a manual reward just as much (the PI, 2026-11-25: "Make it fast or turn it off").
Whether a rig may do either (`Session.JUDGE_WHILE_PAUSED`, `Session.JUDGE_WHILE_RUNNING`) is
decided by the written rule from this tool's verdict: true if every draft's 99th percentile, in both
setups, is at most `JUDGE_BUDGET_S`, else false, and the rig answers `estimate-only`.

It measures, per setup (direct view, stereoscope), on a sim pop-out session (the wl-xtasks pop-out
search on the simulators, the training plan, a run started, paused nowhere): `Session._judge` of
each of the heaviest drafts, `--repeats` times each, timed by `time.perf_counter_ns` at one boundary
of the run, the drafts interleaved so drift lands on every one. **Every repeat is judged as a draft
never asked before**: the structures' kept checks (`check._CHECKED`) are forgotten ahead of each,
since a person's next keystroke is a new draft whose settings pin every structure anew. The layout
at the values in force (`_laid`) stays made, as the run's first boundary leaves it, and so do the
panel's reach probes (`check._SHOWN`), whose luminances are those in force for every draft here.

It times too, per setup: **the layout in force made at the run's first boundary**
(`Session._in_force_laid`, the kept checks forgotten, `repeats` times), before trial 0, a cost no
judge pays; and **a paused pass's command latency with an ask waiting and without**: in a pause, a
manual reward queued the moment a pass's drain returns is drained by the next pass, and the time
from that drain's return to the next drain's start -- the pass's commands, its frame (with a draft
judged in it, one never asked before, or none) and `_ends` -- is what such a press waits beyond the
pause's housekeeping wait (`taskd.PAUSE_HOUSEKEEPING_S`, which the simulator's link does not wait).

**What this is not.** It is the judge's own time on this machine's CPU, on a simulator, with the
cyclic collector on as it is between trials. It is not the boundary's time (the drain, the frame,
the publish) and not a rig measurement; the boundary's effect on a real trial gap is not measured
here.

    python3 tools/measure_draft_check.py --out docs/measurements/dev-machine/2026-11-25-draft-check
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wl_xcon import check, taskd  # noqa: E402 -- after the path, so the checkout's package is
# measured
from wl_xcon.actor import Box  # noqa: E402
from wl_xcon.bounds import Bounds, Ceiling, Floor  # noqa: E402
from wl_xcon.cli import _load_rig  # noqa: E402
from wl_xcon.dio import Simulated as Card  # noqa: E402
from wl_xcon.geometry import stand_in_housings  # noqa: E402
from wl_xcon.link import (  # noqa: E402
    DRAFT, Judge, ManualReward, Pause, SetForm, SetParameter, Simulated, Stop,
)
from wl_xcon.photometry import SRGB  # noqa: E402
from wl_xcon.run import Scripted  # noqa: E402
from wl_xcon.taskd import Session, SessionSpec  # noqa: E402
from wl_xcon.welfare import Deployment, Simulated as Pump  # noqa: E402

TASK = Path("tasks") / "popout_search.py"
ALLOCATION = ROOT / "tasks" / "allocation.py"
RIG_FILE = ROOT / "tasks" / "rig.py"
REPEATS = 50
#: The half-IPD the stereoscope setup takes: the tests' own stand-in (`tests/_rig.py`).
HALF_IPD_CM = 1.6
#: A nominal wall time for the run's record, as the tests use; no part of any measurement.
WALL_NOW = 1_700_000_000.0
#: The boundary the judges are timed at: the third, two trials into the run.
AT = 3
ASKER = "0123456789abcdef"
SHARES = ("target_absent_percent", "odd_place_empty_percent", "distractor_alone_percent",
          "odd_one_alone_percent")
#: The twelve pairings' pool value: the sum of the numbers of those it holds, 1, 2, 4 ... 2048.
EVERY_PAIRING = float(sum(1 << n for n in range(12)))
#: The drift of `fix_hold`'s non-aging draw (the plan's Task 2): shortest and longest, seconds.
FIX_HOLD_DRAW = {"shortest": 0.75, "longest": 1.25}

SETUPS = ("direct", "stereoscope")


def _values(*pairs):
    return tuple(SetParameter(name=name, value=value, by=DRAFT) for name, value in pairs)


def _drawn():
    return (SetForm(name="fix_hold", shape="non_aging", numbers=dict(FIX_HOLD_DRAW), by=DRAFT),)


#: The heaviest drafts (the plan's Task 2), name -> the draft's changes.
DRAFTS = {
    "set_size_36_ring_radius_30": _values(("set_size", 36), ("ring_radius", 30)),
    "every_share_30": _values(*((name, 30) for name in SHARES)),
    "all_12_pairings_distractor_fraction_1": _values(("pairings", EVERY_PAIRING),
                                                     ("distractor_fraction", 1.0)),
    "fix_hold_drawn_non_aging": _drawn(),
    "all_four_at_once": (*_values(("set_size", 36), ("ring_radius", 30),
                                  *((name, 30) for name in SHARES),
                                  ("pairings", EVERY_PAIRING), ("distractor_fraction", 1.0)),
                         *_drawn()),
}


def xtasks() -> Path | None:
    """The wl-xtasks checkout holding the pop-out, looked for as the tests look: the link at this
    repository's root, then beside it."""
    for candidate in (ROOT / "wl-xtasks", ROOT.parent / "wl-xtasks"):
        if (candidate / TASK).is_file():
            return candidate
    return None


def bounds() -> Bounds:
    """A bounded config as the tests' (`tests/_sessions.bounds`): a reward entry, the out-of-cage
    ceiling, the daily floor. None is read by the judge, which never touches a ceiling."""
    return Bounds(
        subject="A",
        ceilings={"reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
                  "out_of_cage": Ceiling(value=28_800.0, maximum=100_000.0, unit="s")},
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def geometry_of(setup: str, rig_file: Path = RIG_FILE):
    """The rig file's geometry for `setup`, its housings the stand-ins where it names none, as a
    demo takes them (demo mode §3.6)."""
    rig = _load_rig(rig_file)
    if not rig.housings:
        rig = replace(rig, housings=stand_in_housings(rig.panel_width_cm))
    return rig.direct() if setup == "direct" else rig.stereoscope(half_ipd_cm=HALF_IPD_CM)


class _Timing(Simulated):
    """A link that, on the frame published after the `AT`th drain (the boundary's own), times
    `Session._judge` of every draft `repeats` times, interleaved, then queues a `Stop` for the next
    drain: the training plan runs on past any trial count."""

    def __init__(self, repeats: int, setup: str):
        super().__init__()
        self.repeats, self.setup, self.drains = repeats, setup, 0
        self.session = None
        self.rows: list[dict] = []
        self.first: list[dict] = []
        self.done = False

    def drain(self) -> list:
        self.drains += 1
        if self.drains == AT + 1:
            self.queue(Stop(by=Box("measure")))
        return super().drain()

    def publish(self, telemetry) -> None:
        super().publish(telemetry)
        if self.drains == AT and not self.done:
            self.done = True
            self._measure()

    def _measure(self) -> None:
        session = self.session
        # The judge answers a running rig `paused-only` or `estimate-only` while the settings are
        # false; they are what the measurement decides, so they are held true for this session.
        session.JUDGE_WHILE_RUNNING = True
        session.JUDGE_WHILE_PAUSED = True
        asks = {name: Judge(asker=ASKER, seq=1, changes=changes) for name, changes in DRAFTS.items()}
        laid = session._laid
        for repeat in range(self.repeats):
            check._CHECKED.clear()
            session._laid = None
            started = time.perf_counter_ns()
            session._in_force_laid()
            took = time.perf_counter_ns() - started
            self.first.append({"setup": self.setup, "repeat": repeat, "ns": took})
        session._laid = laid if laid is not None else session._laid
        for repeat in range(self.repeats):
            for name, ask in asks.items():
                check._CHECKED.clear()
                started = time.perf_counter_ns()
                answer = session._judge(ask)
                took = time.perf_counter_ns() - started
                if answer.state != "judged":
                    raise RuntimeError(f"the judge answered {answer.state!r}, not 'judged'")
                self.rows.append({
                    "setup": self.setup, "draft": name, "repeat": repeat, "ns": took,
                    "new": len(answer.new), "cleared": len(answer.cleared),
                    "refused": "" if answer.refused is None else "yes",
                })


class _Paused(Simulated):
    """A link that pauses the run at the `AT`th drain, then, pass by pass of the pause, queues a
    `ManualReward` the moment a pass's drain returns, times until the next pass's drain begins, and
    on every other pass hands that drain a draft never asked before (the drafts in turn, the kept
    checks forgotten), so it is judged in that pass's frame; a `Stop` after `2 * passes` passes."""

    def __init__(self, passes: int, setup: str):
        super().__init__()
        self.passes, self.setup, self.drains = passes, setup, 0
        self.session = None
        self.rows: list[dict] = []
        self.returned: int | None = None
        self.case: tuple[str, str] | None = None
        self.order = list(DRAFTS)

    def drain(self) -> list:
        began = time.perf_counter_ns()
        self.drains += 1
        held = self.drains - AT - 1
        if self.returned is not None:
            self.rows.append({"setup": self.setup, "pass": held - 1, "case": self.case[0],
                              "draft": self.case[1], "ns": began - self.returned})
            self.returned = None
        if self.drains == AT:
            self.queue(Pause(by=Box("measure")))
        elif held >= 2 * self.passes:
            self.queue(Stop(by=Box("measure")))
        elif held >= 0:
            session = self.session
            session.JUDGE_WHILE_PAUSED = True
            if held % 2 == 0:
                name = self.order[(held // 2) % len(self.order)]
                check._CHECKED.clear()
                self.queue(Judge(asker=ASKER, seq=held + 1, changes=DRAFTS[name]))
                self.case = ("with_ask", name)
            else:
                self.case = ("without", "")
            taken = super().drain()
            self.queue(ManualReward(by=Box("measure")))
            self.returned = time.perf_counter_ns()
            return taken
        return super().drain()


def _session(link, setup: str, checkout: Path, root: Path) -> Session:
    spec = SessionSpec(
        task=str(checkout / TASK), allocation=str(ALLOCATION), root=root,
        session_id="2027-01-14_01", subject="A", trials=6, frame_period=1 / 240, seed=1,
        values={"pairings": 66}, bounds=bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=geometry_of(setup), session_kind="training",
        calibration=SRGB, plan="training")
    session = Session(spec, card=Card(), pump=Pump(), link=link)
    link.session = session
    session.wall_clock = lambda: WALL_NOW + session.now()
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=session.wall_now())
    session.world = lambda trial, values, index: Scripted({})
    session.run()
    return session


def run_setup(setup: str, repeats: int, checkout: Path, root: Path) -> tuple[list, list]:
    """`repeats` timed judges of every draft on a sim pop-out run in `setup`, and `repeats` timed
    makings of the layout in force; the two sets of rows."""
    link = _Timing(repeats, setup)
    _session(link, setup, checkout, root)
    if not link.done:
        raise RuntimeError("the run ended before the boundary the judges are timed at")
    return link.rows, link.first


def run_paused(setup: str, passes: int, checkout: Path, root: Path) -> list[dict]:
    """`passes` paused passes with a draft judged in them and `passes` without, interleaved, on a
    sim pop-out run in `setup`, each timed from its drain's return to the next drain; the rows."""
    link = _Paused(passes, setup)
    session = _session(link, setup, checkout, root)
    if len(link.rows) < 2 * passes:
        raise RuntimeError(f"the pause ended after {len(link.rows)} passes, not {2 * passes}: "
                           f"{session.stopped_because!r}")
    return link.rows


def spread(values: list[int]) -> dict:
    """Median, 99th percentile (nearest rank, rounded up: the smallest value at least 99% of the
    repeats are at or under) and maximum, in seconds."""
    ordered = sorted(values)
    rank = max(1, -(-99 * len(ordered) // 100))
    return {"median": statistics.median(ordered) / 1e9, "p99": ordered[rank - 1] / 1e9,
            "max": ordered[-1] / 1e9}


def verdicts(rows: list[dict], budget: float) -> dict:
    """Per (setup, draft): the spread and `within` or `over` (p99 at most the budget), then `all`:
    `within` only if every one is."""
    found: dict = {}
    for setup in SETUPS:
        for draft in DRAFTS:
            ns = [row["ns"] for row in rows if row["setup"] == setup and row["draft"] == draft]
            got = spread(ns)
            got["repeats"] = len(ns)
            got["verdict"] = "within" if got["p99"] <= budget else "over"
            found[(setup, draft)] = got
    found["all"] = ("within" if all(v["verdict"] == "within" for k, v in found.items()
                                    if k != "all") else "over")
    return found


def csv_text(rows: list[dict], fields=("setup", "draft", "repeat", "ns", "new", "cleared",
                                        "refused")) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(fields), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


FIRST_FIELDS = ("setup", "repeat", "ns")
PAUSED_FIELDS = ("setup", "pass", "case", "draft", "ns")
CASES = ("with_ask", "without")


def paused_spreads(rows: list[dict]) -> dict:
    """Per (setup, case): the spread of a paused pass's command latency; per setup, `added`: the
    p99 with an ask waiting less the p99 without."""
    found: dict = {}
    for setup in SETUPS:
        for case in CASES:
            found[(setup, case)] = spread([row["ns"] for row in rows
                                           if row["setup"] == setup and row["case"] == case])
        found[(setup, "added")] = found[(setup, "with_ask")]["p99"] - found[(setup, "without")]["p99"]
    return found


def _git(*args: str, where: Path = ROOT) -> str:
    try:
        done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError) as failed:
        return f"unavailable: {failed}"
    return done.stdout.strip()


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def summary_text(found: dict, *, budget: float, repeats: int, started: str, finished: str,
                 load_before, load_after, checkout: Path | None, first: dict | None = None,
                 paused: dict | None = None, passes: int = 0) -> str:
    lines = [
        "the rig's judge of an unsent draft, Session._judge, timed at a boundary",
        "not a rig measurement; the judge's own time on this machine, on simulators",
        "",
        f"budget (taskd.JUDGE_BUDGET_S, an engineering default): {budget:g} s",
        "rule (the PI, 2026-11-25): JUDGE_WHILE_PAUSED and JUDGE_WHILE_RUNNING are true if every "
        "p99 below is within the budget, else false",
        f"repeats per draft and setup: {repeats}, each a draft never asked before "
        f"(the kept checks forgotten)",
        "",
        "setup | draft | median (s) | p99 (s) | max (s) | verdict",
    ]
    for setup in SETUPS:
        for draft in DRAFTS:
            got = found[(setup, draft)]
            lines.append(f"{setup} | {draft} | {got['median']:.6f} | {got['p99']:.6f} | "
                         f"{got['max']:.6f} | {got['verdict']}")
    lines += ["", f"verdict: {found['all']}", ""]
    if first is not None:
        lines += ["the layout in force, made at the run's first boundary (before trial 0; no "
                  "judge pays it), the kept checks forgotten", "setup | median (s) | p99 (s) | max (s)"]
        for setup in SETUPS:
            got = first[setup]
            lines.append(f"{setup} | {got['median']:.6f} | {got['p99']:.6f} | {got['max']:.6f}")
        lines.append("")
    if paused is not None:
        lines += [f"a paused pass's command latency: a manual reward queued as a pass's drain "
                  f"returns, timed to the next drain's start ({passes} passes each, interleaved; "
                  f"the pause's housekeeping wait, taskd.PAUSE_HOUSEKEEPING_S = "
                  f"{taskd.PAUSE_HOUSEKEEPING_S:g} s on a rig, not waited by the simulator's "
                  f"link, comes on top)", "setup | case | median (s) | p99 (s) | max (s)"]
        for setup in SETUPS:
            for case in CASES:
                got = paused[(setup, case)]
                lines.append(f"{setup} | {case} | {got['median']:.6f} | {got['p99']:.6f} | "
                             f"{got['max']:.6f}")
            lines.append(f"{setup} | added by an ask (p99 less p99) | {paused[(setup, 'added')]:.6f}")
        lines.append("")
    lines += [
        f"machine: {platform.platform()}, {platform.machine()}, {os.cpu_count()} CPUs, "
        f"Python {platform.python_version()}",
        f"load average before: {', '.join(f'{x:.2f}' for x in load_before)}",
        f"load average after: {', '.join(f'{x:.2f}' for x in load_after)}",
        f"started: {started}",
        f"finished: {finished}",
        f"commit: {_git('rev-parse', 'HEAD')}",
        f"xtasks commit: {_git('rev-parse', 'HEAD', where=checkout) if checkout else 'none'}",
        "git status --porcelain:",
        _git("status", "--porcelain") or "(clean)",
        f"script sha256: {_sha256(Path(__file__))}",
        f"command: python3 {' '.join(sys.argv)}",
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True,
                        help="the folder judge.csv, summary.txt and the script go in")
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--passes", type=int, default=REPEATS,
                        help="paused passes with an ask waiting, and as many without")
    parser.add_argument("--tasks", type=Path, default=None,
                        help="a wl-xtasks checkout (default: the link here, then beside it)")
    args = parser.parse_args(argv)
    if args.repeats < 1 or args.passes < 1:
        parser.error("--repeats and --passes must each be at least 1")
    checkout = args.tasks or xtasks()
    if checkout is None or not (checkout / TASK).is_file():
        parser.error(f"no wl-xtasks checkout holding {TASK} was found; name one with --tasks")

    started = datetime.now().astimezone().isoformat(timespec="seconds")
    load_before = os.getloadavg()
    rows: list[dict] = []
    firsts: list[dict] = []
    held: list[dict] = []
    for setup in SETUPS:
        with tempfile.TemporaryDirectory() as folder:
            judged, made = run_setup(setup, args.repeats, checkout, Path(folder))
            rows += judged
            firsts += made
        with tempfile.TemporaryDirectory() as folder:
            held += run_paused(setup, args.passes, checkout, Path(folder))
    load_after = os.getloadavg()
    finished = datetime.now().astimezone().isoformat(timespec="seconds")

    found = verdicts(rows, taskd.JUDGE_BUDGET_S)
    first = {setup: spread([row["ns"] for row in firsts if row["setup"] == setup])
             for setup in SETUPS}
    paused = paused_spreads(held)
    text = summary_text(found, budget=taskd.JUDGE_BUDGET_S, repeats=args.repeats, started=started,
                        finished=finished, load_before=load_before, load_after=load_after,
                        checkout=checkout, first=first, paused=paused, passes=args.passes)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "judge.csv").write_text(csv_text(rows), encoding="utf-8")
    (args.out / "first.csv").write_text(csv_text(firsts, FIRST_FIELDS), encoding="utf-8")
    (args.out / "paused.csv").write_text(csv_text(held, PAUSED_FIELDS), encoding="utf-8")
    (args.out / "summary.txt").write_text(text, encoding="utf-8")
    shutil.copyfile(Path(__file__), args.out / "measure_draft_check.py")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
