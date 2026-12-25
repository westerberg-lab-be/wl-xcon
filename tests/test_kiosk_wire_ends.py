"""**Every run and block of a kiosk's shared card is in its record, end and start** (the kiosk wire
answers, Q1 and Q3, 2026-12-13; wl-xpreproc's kiosk intake design, items 5 and 6).

A code carries no animal, and on a kiosk several lanes' runs and blocks are open on one card at once,
their trials interleaved, so `BLOCK_END` and `RUN_END`, which carry no number, cannot be told apart
on the wire. So:

- **each end word has an `ended` row** in `kiosk/session.jsonl`, naming its lane's animal, the run or
  block it ends (`level`, `own`, `wire`), the `word`, and its place in `kiosk/words.jsonl`
  (`process`, `n`), whatever ended it: a person's Stop, the run's own end, a plan's block advance, a
  person's Next, the kiosk's End, Ctrl-C at `wlx taskd`, and in a process after a restart;
- **the kiosk's End and Ctrl-C close every lane still running on the card**, as a person's Stop
  closes one;
- **a restart names the block a kill cut short**, whose `BLOCK_START` went out with its first trial
  before its `numbered` row was written, and records the numbers it skips, which the next restart
  counts on from.

Each scenario is read back as wl-xpreproc will read it: each process's words decoded with
wl-preproc's own framing, every plain end word joined to its row by place and checked word for word,
and each animal's runs and blocks, its starts mapped by the `numbered` rows and its ends by the
`ended` rows, nested and closed.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

import _cage
from test_kiosk_controls import _to
from test_kiosk_doses import ANIMALS, _earn, _lanes, _opened, _scripted
from test_kiosk_lanes import _planned
from test_kiosk_open import FIRST, _kiosk_open, _log, _service
from test_kiosk_restart import RESTART, _restarted
from test_service import BY, _end, _step
from wl_xcon import dio, kiosk, link
from wl_xcon.codes import BLOCK_END, RUN_END_MARKER
from wl_xcon.encode import BLOCK_START, RUN_ESCAPE, TRIAL_NUMBER

#: wl-preproc's framing, so a payload or checksum word that equals an end word is never read as one.
#: A missing checkout skips locally and fails under `WLX_REQUIRE_PREPROC=1`, as `test_taskd.py`'s.
_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
try:
    from wl_xsavefile.contracts import events as their_events
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc})") \
            from exc
    their_events = None

pytestmark = pytest.mark.skipif(their_events is None, reason="wl-preproc checkout not beside this "
                                                             "repo; its framing cannot be read")

ENDS = {BLOCK_END: "block", RUN_END_MARKER: "run"}
STARTS = {BLOCK_START: "block", RUN_ESCAPE: "run"}


def _words(cage) -> dict[int, list[int]]:
    """Each process's words in `kiosk/words.jsonl`, in order of `n`, none lost."""
    by: dict[int, dict[int, int]] = {}
    path = cage.sessions / FIRST / "kiosk" / "words.jsonl"
    for line in path.read_text().splitlines():
        row = json.loads(line)
        assert "lost" not in row, row
        by.setdefault(row["process"], {})[row["n"]] = row["word"]
    return {process: [words[n] for n in range(len(words))] for process, words in by.items()}


def _framed(words: list[int]) -> list[tuple[int, int, tuple]]:
    """`(n, code, payload)` for each event of one process's words, framed as wl-preproc frames them
    (`decode_stream`): an escape takes its payload and checksum words, anything else is one word."""
    found, at = [], 0
    while at < len(words):
        try:
            escape = their_events.Escape(words[at])
        except ValueError:
            found.append((at, words[at], ()))
            at += 1
            continue
        count = their_events.PAYLOAD_WORD_COUNTS[escape]
        found.append((at, words[at], tuple(words[at + 1:at + 1 + count])))
        at += 2 + count
    return found


def _read_back(cage, *, closed: bool = True) -> dict[str, list]:
    """**The record read as wl-xpreproc reads it** (its kiosk intake, items 5 and 6): every plain end
    word on the card has exactly one `ended` row, joined by `(process, n)` and checked word for
    word, and every `ended` row has its word; each row's `wire` is the number its run's or block's
    start carried, which a `numbered` row maps to the same animal and own number. Then each animal's
    stream, in order: its runs and blocks nested, each block inside its animal's open run, none
    ended twice, and -- `closed` -- every one ended. Returns each animal's events, `(kind, level,
    wire)` in stream order."""
    log = _log(cage.sessions)
    ended = [row for row in log if row["kind"] == "ended"]
    numbered = {(row["level"], row["wire"]): row for row in log if row["kind"] == "numbered"}
    owner = {key: (row["animal"], row["own"]) for key, row in numbered.items()}
    assert len(numbered) == len([row for row in log if row["kind"] == "numbered"]), \
        "a number on the card is mapped twice"
    words = _words(cage)
    events: list[tuple[tuple[int, int], str, str, int | None]] = []
    on_card = set()
    for process, stream in words.items():
        for n, code, payload in _framed(stream):
            if code in STARTS:
                events.append(((process, n), "start", STARTS[code], payload[0]))
            elif code in ENDS:
                on_card.add((process, n))
                events.append(((process, n), "end", ENDS[code], None))
    by_place = {(row["process"], row["n"]): row for row in ended}
    assert len(by_place) == len(ended), "two ended rows name one word"
    assert set(by_place) == on_card, "an end word with no row, or a row with no end word"
    for (process, n), row in by_place.items():
        assert words[process][n] == row["word"], row
        assert ENDS[row["word"]] == row["level"], row
        assert owner[(row["level"], row["wire"])] == (row["animal"], row["own"]), row
    streams: dict[str, list] = {}
    for place, kind, level, wire in sorted(events):
        if kind == "end":
            row = by_place[place]
            animal, wire = row["animal"], row["wire"]
        else:
            animal = owner[(level, wire)][0]
        streams.setdefault(animal, []).append((kind, level, wire))
    for animal, stream in streams.items():
        run = block = None
        seen = set()
        for kind, level, wire in stream:
            if kind == "start":
                assert (level, wire) not in seen, (animal, level, wire)
                seen.add((level, wire))
                if level == "run":
                    run, block = wire, None
                else:
                    assert run is not None and block is None, (animal, stream)
                    block = wire
            elif level == "block":
                assert block == wire, (animal, stream)
                block = None
            else:
                assert run == wire and block is None, (animal, stream)
                run = None
        if closed:
            assert run is None and block is None, (animal, stream)
    return streams


def _ended(cage) -> list[tuple]:
    return [(row["animal"], row["level"], row["own"], row["wire"], row["word"], row["process"])
            for row in _log(cage.sessions) if row["kind"] == "ended"]


def _end_rows(lane) -> list[dict]:
    rows = [json.loads(line) for line in
            (lane.session.directory / "runs.jsonl").read_text().splitlines()]
    return [row for row in rows if row.get("event") == "end"]


# --- a person's Stop, the run's own end, and the End ----------------------------------------------


def test_two_animals_runs_stop_and_end_each_close_on_the_card_with_a_row_for_every_end(tmp_path):
    """ab01 and cd02 each run a trial; staff stop ab01; cd02 runs another and the kiosk is ended. ab01's
    block and run close at its Stop and cd02's at the End, as a Stop closes them, its end row saying
    so (`strobed`); each of the four end words has its `ended` row, joined by place; each animal's
    runs and blocks are whole."""
    cage, service = _opened(tmp_path)
    a, b = _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    _earn(service, "cd02")
    _step(service, _to("ab01", link.Stop(by=BY)))
    _earn(service, "cd02")
    _step(service, _end(returned=None))
    assert service.kiosk is None
    streams = _read_back(cage)
    assert streams == {
        "ab01": [("start", "run", 1), ("start", "block", 1), ("end", "block", 1),
                 ("end", "run", 1)],
        "cd02": [("start", "run", 2), ("start", "block", 2), ("end", "block", 2),
                 ("end", "run", 2)]}
    assert _ended(cage) == [("ab01", "block", 1, 1, BLOCK_END, 0),
                            ("ab01", "run", 1, 1, RUN_END_MARKER, 0),
                            ("cd02", "block", 1, 2, BLOCK_END, 0),
                            ("cd02", "run", 1, 2, RUN_END_MARKER, 0)]
    for lane in (a, b):
        (end,) = _end_rows(lane)
        assert end["strobed"] is True, lane.animal
    assert _end_rows(b)[0]["stopped_because"].startswith(kiosk.ENDED_BY_END)


def test_a_run_that_ends_of_itself_closes_when_its_animal_comes_back_and_the_end_closes_the_rest(
        tmp_path):
    """ab01's run is set to stop after one trial, which it runs; cd02 runs one, and ab01's next turn
    ends its run, after cd02's trial; cd02 runs another and the kiosk is ended. Every end has its
    row, the run's own among them."""
    cage, service = _opened(tmp_path)
    a, b = _lanes(service, cage, *ANIMALS)
    _step(service, _to("ab01", link.ScheduleStop(kind="trials", value=1, by=BY)))
    _earn(service, "ab01")
    _earn(service, "cd02")
    assert service.kiosk.turn("ab01", kiosk.Binding("ab01", "camera", None))
    assert a.state == kiosk.STOPPED
    _earn(service, "cd02")
    _step(service, _end(returned=None))
    streams = _read_back(cage)
    assert [event for event in streams["ab01"] if event[0] == "end"] == [
        ("end", "block", 1), ("end", "run", 1)]
    assert [event for event in streams["cd02"] if event[0] == "end"] == [
        ("end", "block", 2), ("end", "run", 2)]


# --- a plan's advance, a person's Next, Ctrl-C, and a process after a restart ------------------------


def _planned_kiosk(tmp_path):
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _planned(tmp_path, cage)
    for fixture in _cage.FIXTURES.iterdir():
        if fixture.is_file() and not (cage.tasks / fixture.name).exists():
            shutil.copy(fixture, cage.tasks / fixture.name)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    return cage, service


def _turn(service, animal: str) -> None:
    assert service.kiosk.turn(animal, kiosk.Binding(animal, "camera", None))


def test_ctrl_c_closes_every_running_lane_on_the_card_and_the_next_process_names_its_ends(tmp_path):
    """ab01 works a plan whose block advances after two right trials, interleaved with cd02; its
    advance's lone `BLOCK_END` falls after cd02's trial. Staff move ab01 back a block by hand, then Ctrl-C
    stops `wlx taskd`: both lanes' blocks and runs close on the card, each end row saying it was
    interrupted and strobed. The kiosk restarts, both animals work on, cd02 is stopped and the kiosk
    ended: the ends of process 1 are named in process 1's words. Every end word, of every source,
    has its row."""
    cage, service = _planned_kiosk(tmp_path)
    a, b = _lanes(service, cage, *ANIMALS)
    for animal in ("ab01", "ab01", "cd02", "ab01", "cd02"):
        _turn(service, animal)
    # ab01's third turn ran no trial: its plan's block advanced, a lone `BLOCK_END`.
    assert [row[:3] for row in _ended(cage)] == [("ab01", "block", 1)]
    _turn(service, "ab01")
    _step(service, _to("ab01", link.BackBlock(by=BY)))
    _step(service)
    # The move closes the block it leaves at once, its own number 2 (Hard).
    assert [row[:4] for row in _ended(cage)] == [("ab01", "block", 1, 1), ("ab01", "block", 2, 3)]
    service.shutdown()
    for lane in (a, b):
        (end,) = _end_rows(lane)
        assert (end["stop_kind"], end["strobed"]) == ("operator", True), lane.animal
        assert end["stopped_because"] == kiosk.INTERRUPTED
    _read_back(cage)
    before = len(_ended(cage))
    assert before == 5

    again, _ = _restarted(cage)
    _lanes(again, cage, *ANIMALS)
    _turn(again, "cd02")
    _turn(again, "ab01")
    _step(again, _to("cd02", link.Stop(by=BY)))
    _step(again, _end(returned=None))
    after = _ended(cage)[before:]
    assert {row[0] for row in after} == {"ab01", "cd02"}
    assert {row[5] for row in after} == {1}, "the second process's ends are named in its own words"
    _read_back(cage)


# --- a restart: the block a kill cut short, and the numbers skipped ------------------------------------


class _Kill:
    """**A kill emulated just after a trial's number goes out on the card** (the wire answers' probe
    Q3): armed, the disk is copied as it stands the moment the trial's `TRIAL_NUMBER` is whole --
    after its `BLOCK_START`, before its end writes its `numbered` row -- and `land` puts it back and
    cuts the card's words there, as a kill would leave both."""

    def __init__(self, monkeypatch, root: Path, keep: Path) -> None:
        self.root, self.keep = root, keep
        self.armed, self.cut = False, None
        emit = dio.Simulated.emit

        def emitted(card, code):
            emit(card, code)
            codes = card.codes
            if (self.armed and self.cut is None and len(codes) >= 4
                    and codes[-4] == TRIAL_NUMBER):
                self.cut = len(codes)
                shutil.copytree(self.root, self.keep)

        monkeypatch.setattr(dio.Simulated, "emit", emitted)

    def land(self, cage) -> None:
        assert self.cut is not None, "the trial never sent its number"
        shutil.rmtree(self.root)
        shutil.copytree(self.keep, self.root)
        del cage.card.codes[self.cut:]
        self.armed, self.cut = False, None
        shutil.rmtree(self.keep)


def _numbered(cage) -> list[tuple]:
    return [(row["animal"], row["level"], row["own"], row["wire"], row.get("trial"),
             row.get("by")) for row in _log(cage.sessions) if row["kind"] == "numbered"]


def _restarts(cage) -> list[dict]:
    return [row["skipped"] for row in _log(cage.sessions) if row["kind"] == "restarted"]


def test_a_block_a_kill_cut_short_is_named_by_the_restart_and_no_number_goes_out_twice(
        tmp_path, monkeypatch):
    """**Two kills, two restarts.** ab01 runs a trial, its block 1 on the card, and `wlx taskd` dies
    between trials: the restart skips run 3 and block 2, a pure hole, and says so (`skipped`). Both
    animals work on; cd02's first trial after it opens block 3 and the process is killed just after
    that trial's number went out, before its `numbered` row. The second restart names block 3 as
    cd02's, written by the restart with the trial it framed, and counts on from the first restart's
    skip, never from the log's last `numbered` row alone, which would give block 3 out again. Every
    `BLOCK_START` on the card is one block, owned by one animal's record."""
    root = tmp_path / "cage"
    root.mkdir()
    cage, service = _opened(root)
    kill = _Kill(monkeypatch, root, tmp_path / "kept")
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    del service  # killed between trials

    again, _ = _restarted(cage)
    assert _restarts(cage) == [{"run": 3, "block": 2}]
    assert all(row[5] is None for row in _numbered(cage)), "nothing was cut short"
    _lanes(again, cage, *ANIMALS)
    kill.armed = True
    _earn(again, "cd02")  # killed in here
    kill.land(cage)
    del again

    third, _ = _restarted(cage)
    assert _restarts(cage) == [{"run": 3, "block": 2}, {"run": 6, "block": 3}]
    assert _numbered(cage)[-1] == ("cd02", "block", 1, 3, 2, RESTART)
    _lanes(third, cage, *ANIMALS)
    _earn(third, "cd02")
    _earn(third, "ab01")
    log = _log(cage.sessions)
    numbered = [row for row in log if row["kind"] == "numbered"]
    (by_restart,) = [row for row in numbered if row.get("by") == RESTART]
    restarted = [i for i, row in enumerate(log) if row["kind"] == "restarted"]
    assert log.index(by_restart) == restarted[-1] - 1, "written before its restart's row"
    blocks = []
    for stream in [cage.card.codes]:
        blocks = [payload[0] for _, code, payload in _framed(stream) if code == BLOCK_START]
    assert blocks == [1, 3, 4, 5], "block 2 was skipped and none went out twice"
    mapped = {row["wire"]: (row["animal"], row["own"]) for row in numbered
              if row["level"] == "block"}
    assert set(blocks) <= set(mapped)
    # Each block number on the card is the block the animal's own record says its trial was in.
    for animal in ANIMALS:
        starts = [json.loads(line) for line in (cage.sessions / FIRST / animal / "xcon" /
                                               "trial_starts.jsonl").read_text().splitlines()]
        owns = {start["block_in_session"] for start in starts}
        assert owns == {own for who, own in mapped.values() if who == animal}, animal
    _step(third, _end(returned=None))
    _read_back(cage, closed=False)


def test_a_restart_whose_killed_trial_opened_no_block_names_none(tmp_path, monkeypatch):
    """cd02's second trial in its block is cut short: no block opened, so the block number skipped
    is a pure hole and the restart writes no `numbered` row."""
    root = tmp_path / "cage"
    root.mkdir()
    cage, service = _opened(root)
    kill = _Kill(monkeypatch, root, tmp_path / "kept")
    _lanes(service, cage, *ANIMALS)
    _earn(service, "cd02")
    kill.armed = True
    _earn(service, "cd02")
    kill.land(cage)
    del service
    _restarted(cage)
    assert _restarts(cage) == [{"run": 3, "block": 2}]
    assert [row[:4] for row in _numbered(cage)] == [
        ("ab01", "run", 1, 1), ("cd02", "run", 1, 2), ("cd02", "block", 1, 1)]
