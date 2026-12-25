"""**Two seeded simulated sessions, as `Session.run` played them before it became a generator**
(the kiosk plan's Task 4, `test_run_behaves_as_before`): what each wrote to `trials.jsonl` and
what its card strobed. `tests/fixtures/run_before_a5f1b819.json` holds them as written at
`a5f1b819`, with that commit's code: this file, copied into `git archive a5f1b819`'s tree and run
there as `python -c "import sys; sys.path.insert(0, 'tests'); import _unchanged; _unchanged.main()"`
with `PYTHONPATH` at that tree. So it imports nothing `a5f1b819` lacks. **That commit is
`main`'s at the merge of 2026-12-12**, whose loop is no generator and which strobes each fixation for
the eye's calibration; the first fixture was `7b70ab8e`'s, before those codes. Never collected: its name
does not start with `test_`."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import _sessions
from _rig import DIRECT
from wl_xcon.cli import _load_task
from wl_xcon.dio import Simulated as Card
from wl_xcon.photometry import SRGB
from wl_xcon.scheduler import EVERY_TRIAL
from wl_xcon.task import Block, Condition, Staircase
from wl_xcon.taskd import Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump

FIXTURE = Path(__file__).parent / "fixtures" / "run_before_a5f1b819.json"
#: The wall the sessions read: their frames on from this instant, so even the wall-clock fields
#: are the same each run.
WALL = 1_800_000_000.0
SEARCH = "tasks/visual_search.py"
#: The fields of a line read from the wall clock: set aside when the lines are compared.
WALL_FIELDS = ("last_reward_at",)
#: **The keys a line gained after the fixture was written**, set aside too: the reward structure
#: plan's Task 9 (its design's §13) added the label, each reward paid, the pour's wait and the mark
#: of a task's own amount changed; its Task 13 the run clock a timed reward schedule reads
#: (`run_s`, held by `tests/test_reward_soak.py`); its Task 15 the run's token balance and changes
#: (`tokens`, null for a task declaring none; held by `tests/test_token_bank.py`); and the rig's
#: own reaction time, on the lines that have one (`rig_rt_s`, held by `tests/test_rig_rt.py`). The
#: rest are held by `tests/test_reward_record.py`; what the fixture holds, every other key and
#: every strobed word, is still compared whole.
ADDED_FIELDS = ("reward_sizes", "rewards", "pour_wait_s", "task_amounts_changed", "run_s", "tokens",
                "rig_rt_s")


def _played(task: str, trials: int, seed: int, values: dict, blocks) -> dict:
    """One session of `task` on the simulators, its behavior agent playing, the animal out of its
    cage and its head fixed: its lines and its card's codes."""
    with tempfile.TemporaryDirectory() as tmp:
        spec = SessionSpec(
            task=task, allocation="tasks/allocation.py", root=Path(tmp),
            session_id="2027-01-14_01", subject="A", trials=trials, frame_period=1 / 240,
            seed=seed, values=dict(values), bounds=_sessions.bounds(),
            already_delivered_today=0.0, deployment=Deployment.RIG_FIXED, geometry=DIRECT,
            session_kind="training", calibration=SRGB, blocks=blocks)
        card = Card()
        session = Session(spec, card=card, pump=Pump())
        session.wall_clock = lambda: WALL + session.now()
        session.left_cage(at=WALL)
        session.head_fixed(at=session.wall_now())
        session.run()
        text = (session.directory / "trials.jsonl").read_text()
        return {"trials": [json.loads(line) for line in text.splitlines()],
                "codes": list(card.codes)}


def sessions() -> dict:
    """The two: the reference detection task's plain run, and `visual_search` under a staircase
    on its set size, so a block, a staircase and its steps are in the lines too."""
    ((red, green, _),) = [param.choices for param in _load_task(Path(SEARCH)).params
                          if param.name == "target_appearance"]
    searched = {**{name: value for name, value in _sessions.SEARCH_VALUES.items()
                   if name != "set_size"},
                "target_appearance": red, "distractor_appearance": green}
    return {
        "detection": _played("tasks/fixation_detection.py", 24, 11, {}, None),
        "staircase": _played(SEARCH, 24, 7, searched, [
            Block("crowd", [Condition("c", {}, target=24)], counting=EVERY_TRIAL,
                  staircase=Staircase("set_size", (4, 6, 8, 10, 12)))]),
    }


def main() -> None:
    """Write the fixture from this tree's code."""
    FIXTURE.write_text(json.dumps({"commit": "a5f1b819", **sessions()}, sort_keys=True,
                                  indent=1) + "\n", encoding="utf-8")
