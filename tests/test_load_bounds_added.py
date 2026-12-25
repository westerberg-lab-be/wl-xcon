"""The limits loader reads the sizes people added (XC-451; the reward structure plan's Task 7; its
design's §8 and §16, item 9, approved by the PI 2026-12-19).

`cli._load_bounds` (welfare-listed) loads an animal's `bounds.py` and then the sizes people added
beside it, `sizes_added.jsonl` (`sizes.ADDED`, read by `sizes.read_added`), each through
`Bounds.add`. It refuses, with a sentence naming the file and the line, a name in both files, a
row it cannot read, and a row `Bounds.add` refuses; it never guesses. Without the file the limits
are `bounds.py`'s alone, as before.

The new names are imported inside each test, so that before they exist a test fails rather than
erroring at collection.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_service import TASK, _folders, _made, _open, _run_to_its_end, _start, _step
from wl_xcon.actor import Box
from wl_xcon.bounds import Ceiling
from wl_xcon.cli import _load_bounds

EIGHT_HOURS = Path("tasks/eight_hour_bounds.py")
WALL_AT = 1_700_000_000.0
JAKE = Box("jake")


def _animal(folder: Path) -> Path:
    """`folder/bounds.py`: the shipped eight-hour config, `testmonk`'s, with its `reward_correct`
    and `out_of_cage` entries."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "bounds.py"
    path.write_text(EIGHT_HOURS.read_text())
    return path


def _added(name: str, value: float, maximum: float, *, unit: str = "mL", run=None):
    from wl_xcon.sizes import Added

    return Added(name=name, value=value, maximum=maximum, unit=unit, by=JAKE, at=WALL_AT,
                 run=run, warned_high=False)


def _write(folder: Path, *rows) -> Path:
    from wl_xcon.sizes import ADDED, write_added

    path = folder / ADDED
    for row in rows:
        write_added(path, row)
    return path


def test_load_bounds_adds_each_added_row(tmp_path):
    """Two sizes a person added, saved beside the animal's limits, join them with their starting
    value, maximum and unit, in the file's order; `bounds.py`'s own entries are as it says."""
    path = _animal(tmp_path / "testmonk")
    alone = _load_bounds(path)
    _write(tmp_path / "testmonk", _added("jackpot", 0.35, 0.5, run=1),
           _added("reward_small", 0.05, 0.1))

    loaded = _load_bounds(path)

    assert loaded.ceilings == {
        **alone.ceilings,
        "jackpot": Ceiling(value=0.35, maximum=0.5, unit="mL"),
        "reward_small": Ceiling(value=0.05, maximum=0.1, unit="mL"),
    }
    assert list(loaded.ceilings)[-2:] == ["jackpot", "reward_small"]
    assert (loaded.subject, loaded.minima) == (alone.subject, alone.minima)


def test_load_bounds_refuses_a_torn_row_and_a_name_in_both_files(tmp_path):
    """Each refusal is a `SystemExit` whose sentence names the added file and its line, and nothing
    loads: a row torn by a kill and written over by the next (line 2); a size `bounds.py` already
    has (`reward_correct`, line 1, the sentence naming `bounds.py` too); and a file that is not
    text. A size added twice is no longer refused: it is a change, whose latest row stands (the
    PI's ruling R-E)."""
    from wl_xcon.sizes import ADDED

    torn = tmp_path / "torn"
    path = _animal(torn)
    added = _write(torn, _added("jackpot", 0.35, 0.5))
    with open(added, "ab") as out:
        out.write(b'{"name": "reward_sm')
    _write(torn, _added("reward_small", 0.05, 0.1))
    assert added.read_text().count("\n") == 3, "the writer began a line of its own after the tear"

    with pytest.raises(SystemExit) as refused:
        _load_bounds(path)
    said = str(refused.value.code)
    assert str(added) in said and "line 2" in said, said

    both = tmp_path / "both"
    path = _animal(both)
    added = _write(both, _added("reward_correct", 0.1, 0.4))

    with pytest.raises(SystemExit) as refused:
        _load_bounds(path)
    said = str(refused.value.code)
    assert str(added) in said and "line 1" in said and "'reward_correct'" in said, said
    assert str(path) in said, said

    # **A size added twice is a change** (the PI's ruling R-E, 2026-12-21): the latest row of a
    # name stands, the earlier kept as its history.
    twice = tmp_path / "twice"
    path = _animal(twice)
    _write(twice, _added("jackpot", 0.35, 0.5), _added("jackpot", 0.2, 0.3))
    assert _load_bounds(path).ceilings["jackpot"] == Ceiling(0.2, 0.3, "mL")

    garbled = tmp_path / "garbled"
    path = _animal(garbled)
    (garbled / ADDED).write_bytes(b"\xff\xfe not text\n")

    with pytest.raises(SystemExit) as refused:
        _load_bounds(path)
    assert str(garbled / ADDED) in str(refused.value.code), refused.value.code


def test_load_bounds_without_the_file_is_unchanged(tmp_path):
    """With no added file, or an empty one, the limits are `bounds.py`'s alone, as before Task 7;
    a file beside another folder's limits is never read."""
    from wl_xcon.sizes import ADDED

    path = _animal(tmp_path / "testmonk")
    _write(tmp_path, _added("jackpot", 0.35, 0.5))
    expected = {"reward_correct": Ceiling(value=0.05, maximum=10.0, unit="mL"),
                "reward_calibration": Ceiling(value=0.025, maximum=10.0, unit="mL"),
                "out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s")}

    assert _load_bounds(path).ceilings == expected
    (tmp_path / "testmonk" / ADDED).write_bytes(b"")
    assert _load_bounds(path).ceilings == expected


def test_a_session_started_after_an_ask_has_the_added_size(tmp_path):
    """**The path, not the piece**: a person added `jackpot` for `testmonk` (its row written by
    `sizes.write_added`, as the ask writes it); a `wlx taskd` session opened afterwards loads it
    with the animal's limits, and a run whose task pays the jackpot on every trial (a 1-in-1
    chance) starts and pays it at its starting value."""
    folders = _folders(tmp_path)
    subjects, tasks, _ = folders
    _write(subjects / "testmonk", _added("jackpot", 0.35, 0.5, run=1))
    task = tasks / TASK
    task.write_text(task.read_text() + (
        "\nimport dataclasses as _dataclasses\n"
        "from wl_xcon.task import ByChance, Rewards, Size\n"
        "TASK = _dataclasses.replace(TASK, rewards=Rewards(\"animal\", (Size('reward_correct'), "
        "Size('jackpot')), \"reward_correct\", (ByChance('jackpot', 'jackpot', 1),)))\n"))
    service = _made(folders)
    _step(service, _open())

    assert service.session.spec.bounds.ceilings["jackpot"] == Ceiling(0.35, 0.5, "mL")
    _step(service, _start(trials=3))
    _run_to_its_end(service)

    paid = service.session.welfare.pump.delivered
    assert paid and set(paid) == {0.35}, paid
    lines = [json.loads(line) for line in
             (service.session.directory / "trials.jsonl").read_text().splitlines()]
    assert [line["fluid_ml"] for line in lines if line["fluid_ml"]] == paid
