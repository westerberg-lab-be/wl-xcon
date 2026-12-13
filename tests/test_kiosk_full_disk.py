"""**A kiosk whose disk fills** (the final whole-branch review's I1, M2 and M3, 2026-12-12). The water is
the animals' daily fluid, so whatever the disk refuses is kept and written once it can be, or said:

- **I1.** Who drank each dose is kept owed and written in order, at the next boundary that can, at an
  End, and as the process stops; an End says what it could not write. Once the disk clears and the
  kiosk ends, its ledger, its session log, each animal's `doses.jsonl`, the console and `GET
  /sessions` agree, and every day of it is closed.
- **M2.** A kiosk whose pump calibration record cannot be kept as it opens is not opened, says so, and
  leaves nothing a restart would resume.
- **M3.** `wlx taskd` stopped by a fault shuts an open kiosk down, as it does a session.

Through `Service.step` on a real folder; the disk is `tests/_disk.py`'s.
"""

from __future__ import annotations

import json
import os
import random

import pytest

import _cage
from _disk import Disk, files_named, rows_of
from test_kiosk_doses import ANIMALS, ML, _earn, _lanes, _opened
from test_kiosk_open import FIRST, SECOND, _block, _kiosk_open, _kinds, _service
from test_kiosk_restart import _restarted
from test_kiosk_water import _brussels
from test_service import BY, _end, _refused, _step
from test_service_sync_box import _rig
from wl_xcon import kiosk, link, listing, welfare
from wl_xcon.cli import main
from wl_xcon.service import Service

DAY = "2027-01-14"


def _log(cage, session: str = FIRST) -> list[dict]:
    return _whole_rows(cage.sessions / session / "kiosk" / "session.jsonl")


def _whole_rows(path) -> list[dict]:
    """The rows of a file a killed process may have left a torn line in."""
    rows = []
    for line in path.read_text().splitlines() if path.exists() else ():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows


def _said(frame) -> list[str]:
    return [control.said for control in frame.controls]


def _row(frame, animal: str):
    (row,) = [row for row in frame.kiosk_frame.lanes if row.animal == animal]
    return row


def agree(cage, held, animals, session: str = FIRST) -> list[str]:
    """**Every place that says who got what water, compared** for the closed kiosk `held`: its ledger
    (what the console shows), its session log, each animal's `doses.jsonl`, the listing, and the pump
    itself; what disagrees, in words, and nothing when all agree and every day is closed."""
    wrong = []
    rows = _log(cage, session)
    charged = {row["dose"]: row for row in rows if row["kind"] == "charged"}
    attributed = {row["dose"]: row for row in rows if row["kind"] == "attributed"}
    for kind, found in (("charged", charged), ("attributed", attributed)):
        if len(found) != sum(1 for row in rows if row["kind"] == kind):
            wrong.append(f"a dose has two {kind} rows")
    if set(charged) != set(attributed):
        wrong.append(f"doses {sorted(set(charged) ^ set(attributed))} lack a charged or an "
                     f"attributed row")
    if [row["kind"] for row in rows].count("closed") != 1 or rows[-1]["kind"] != "closed":
        wrong.append("the log does not end in its one closed row")
    raised = {dose for dose, row in charged.items() if row.get("pump_raised")}
    logged: dict = {}
    for dose, row in attributed.items():
        if row["received_by"] is not None and dose not in raised and dose in charged:
            key = (row["received_by"], charged[dose]["lab_day"])
            logged[key] = logged.get(key, 0.0) + charged[dose]["ml"]
    filed: dict = {}
    for animal in animals:
        path = cage.sessions / session / animal / "xcon" / "doses.jsonl"
        own = _whole_rows(path)
        for row in own:
            if (row["kind"] == "attributed" and row["received_by"] == animal
                    and row["dose"] not in raised):
                filed[animal, row["lab_day"]] = filed.get((animal, row["lab_day"]), 0.0) + row["ml"]
        expected = {("charged", dose) for dose, row in charged.items()
                    if row["earned_by"] == animal}
        expected |= {("attributed", dose) for dose, row in attributed.items()
                     if animal in (row["earned_by"], row["received_by"])}
        if sorted((row["kind"], row["dose"]) for row in own) != sorted(expected):
            wrong.append(f"{animal}'s doses.jsonl holds other doses than the log gives it")
    entry = listing.Listing(cage.sessions).entry(session)
    listed = {(found["subject"], found["lab_day"]):
              sum(mark["ml"] for mark in found["received"].values()) for found in entry["subjects"]}
    for animal, day in {*logged, *filed, *listed}:
        figures = held.day_figures(animal, day)
        shown = figures.received_seen_ml + figures.received_credited_ml
        told = [source.get((animal, day), 0.0) for source in (logged, filed, listed)]
        if any(abs(value - shown) > 2e-3 for value in told):
            wrong.append(f"{animal} on {day}: console {shown:.3f} mL, log {told[0]:.3f}, "
                         f"doses.jsonl {told[1]:.3f}, listing {told[2]:.3f}")
    for found in (*entry["subjects"], *entry["days"]):
        if not found["day_closed"] or found["pending_rewards"]:
            wrong.append(f"{found.get('subject', 'the kiosk')}'s {found['lab_day']} is not closed "
                         f"({found['pending_rewards']} pending)")
    # What a stop left uncertain may or may not have been given, and nothing else is in doubt.
    given = sum(row["ml"] for dose, row in charged.items() if dose not in raised)
    uncertain = sum(row["ml"] for row in charged.values() if row.get("uncertain"))
    if not given - 1e-6 <= sum(cage.pump.delivered) <= given + uncertain + 1e-6:
        wrong.append(f"the pump gave {sum(cage.pump.delivered):.3f} mL and the log says {given:.3f}, "
                     f"and {uncertain:.3f} uncertain")
    return wrong


# --- I1: who drank each dose --------------------------------------------------------------------------


def test_who_drank_each_dose_is_kept_through_a_full_disk_and_written_in_order(tmp_path, monkeypatch):
    """ab01 earns two doses; the disk fills before either's drinker is written, and clears two passes
    later. Meanwhile the page shows the water. The next pass writes both `attributed` rows, in order,
    each once, with the instant each was known; the End then closes the day everywhere."""
    disk = Disk(monkeypatch)
    cage, service = _opened(tmp_path, {1: "cd02", 2: "ab01"})
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    _earn(service, "ab01")
    known = cage.clock.wall()
    with disk.full():
        _step(service)
        cage.clock.advance(30.0)
        during = _step(service)
    assert "attributed" not in _kinds(cage.sessions)
    assert _row(during, "cd02").received_seen_ml == pytest.approx(ML)
    cage.clock.advance(30.0)
    _step(service)

    rows = [row for row in _log(cage) if row["kind"] == "attributed"]
    assert [(row["dose"], row["received_by"], row["ml"], row["lab_day"]) for row in rows] == [
        (1, "cd02", ML, DAY), (2, "ab01", ML, DAY)]
    assert [row["at"] for row in rows] == [pytest.approx(known, abs=5.0)] * 2
    held = service.kiosk
    _step(service, _end(returned=None))
    assert service.kiosk is None
    assert agree(cage, held, ANIMALS) == []


def test_an_end_on_a_full_disk_says_what_it_could_not_write_and_the_next_writes_it(
        tmp_path, monkeypatch):
    """Three doses nobody has answered for. Each End pressed while the log refuses `attributed` rows is
    refused, naming the three doses whose drinkers are not written, and loses none of them; the
    End after the disk clears writes the three and closes, and everything agrees."""
    disk = Disk(monkeypatch)
    cage, service = _opened(tmp_path, {})
    _lanes(service, cage, "ab01")
    for _ in range(3):
        _earn(service, "ab01")
    with disk.full(rows_of("attributed")):
        for _ in range(3):
            frame = _step(service, _end(returned=None))
            assert service.kiosk is not None
            why = _refused(frame)[-1]
            assert "who drank doses 1, 2 and 3" in why and "not yet written" in why, why
            assert "send End again" in why
    held = service.kiosk
    _step(service, _end(returned=None))
    assert service.kiosk is None
    assert agree(cage, held, ANIMALS) == []


def test_a_dose_owed_its_row_comes_before_an_arrival_and_before_an_end_ends_a_lane(
        tmp_path, monkeypatch):
    """Who drank ab01's dose is known and its row refused. While it is, a boundary goes no further: cd02,
    arriving, is not taken as seen, so its arrival is not lost; and an End is refused before it ends
    a lane's run. The row written, cd02 is seen and gets its lane."""
    disk = Disk(monkeypatch)
    cage, service = _opened(tmp_path, {1: "ab01"}, script=[_cage.arrive(5.0, "cd02")])
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    with disk.full(rows_of("attributed")):
        _step(service)
        cage.clock.advance(max(0.0, 5.5 - cage.clock()))
        _step(service)
        assert all(row["animal"] is None for row in _log(cage) if row["kind"] == "seen")
        why = _refused(_step(service, _end(returned=None)))[-1]
        assert "ab01 runs on" in why and "who drank dose 1" in why, why
    service.kiosk.ending = None  # the End is not sent again: the kiosk goes on
    _step(service)
    rows = [(row["kind"], row.get("animal")) for row in _log(cage)]
    assert "cd02" in service.kiosk.lanes
    assert rows.index(("attributed", None)) < rows.index(("seen", "cd02"))


def test_a_held_kiosks_end_counts_the_dose_it_was_owed(tmp_path):
    """`wlx taskd` killed before ab01's dose was answered for, and the sync box holds another session, so
    the kiosk is held: its doses are read all the same, and its End leaves none uncounted."""
    cage, service = _opened(tmp_path, {})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    cage.box.close(FIRST)
    cage.box.open("another")
    again, _ = _restarted(cage)
    held = again.kiosk
    assert "holds session" in held.held
    assert held.day_figures("ab01", DAY).earned_ml == pytest.approx(ML)
    _step(again, _end(returned=None))
    assert again.kiosk is None
    assert agree(cage, held, ANIMALS) == []


def test_a_refused_end_says_a_dose_itself_is_not_yet_written(tmp_path, monkeypatch):
    """The log refuses the `charged` row too: the End's refusal says that dose 1 is not written at
    all, not only its drinker; and the next End writes both."""
    disk = Disk(monkeypatch)
    cage, service = _opened(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")
    with disk.full():
        with pytest.raises(OSError):
            _earn(service, "ab01")
        why = _refused(_step(service, _end(returned=None)))[-1]
    assert "dose 1 itself" in why and "not yet written" in why, why
    held = service.kiosk
    _step(service, _end(returned=None))
    assert agree(cage, held, ANIMALS) == []


def test_the_warning_for_an_unattributed_manual_dose_is_never_lost_to_the_disk(tmp_path, monkeypatch):
    """A press nobody is seen drinking, its answer come while the disk is full: staff are warned at
    once, and only once, and its row follows when the disk clears."""
    disk = Disk(monkeypatch)
    cage, service = _opened(tmp_path, {1: None})
    _lanes(service, cage, "ab01")
    service.kiosk.manual_reward(BY)
    with disk.full():
        during = _step(service)
        during = _step(service)
    assert sum("seen drunk by no animal" in said for said in _said(during)) == 1
    after = _step(service)
    after = _step(service)
    assert sum("seen drunk by no animal" in said for said in _said(after)) == 1
    (row,) = [row for row in _log(cage) if row["kind"] == "attributed"]
    assert (row["dose"], row["basis"]) == (1, welfare.UNATTRIBUTED)


def test_a_stop_writes_who_drank_what_the_disk_refused_before(tmp_path, monkeypatch):
    """The disk clears, and `wlx taskd` is stopped before another boundary: the stop writes who drank
    dose 1 -- cd02, which a restart could not know -- and the restart credits it to cd02."""
    disk = Disk(monkeypatch)
    cage, service = _opened(tmp_path, {1: "cd02"})
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    with disk.full():
        _step(service)
    service.shutdown("wlx taskd stopped with the session open")

    again, frame = _restarted(cage)

    assert _row(frame, "cd02").received_seen_ml == pytest.approx(ML)
    held = again.kiosk
    _step(again, _end(returned=None))
    assert agree(cage, held, ANIMALS) == []


@pytest.mark.parametrize("refuses", [None, "attributed"])
def test_a_restart_onto_a_full_disk_keeps_its_doses_and_its_end_closes_the_day(
        tmp_path, monkeypatch, refuses):
    """ab01's dose is charged, its drinker not yet known, and `wlx taskd` starts again while the disk
    refuses every write, or the `attributed` rows alone. The dose is never dropped: whether the kiosk
    came back held or running, once the disk clears and it ends, everything agrees and the day is
    closed. Held, it says why."""
    disk = Disk(monkeypatch)
    cage, service = _opened(tmp_path, {})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    with disk.full(*(() if refuses is None else (rows_of(refuses),))):
        again, _ = _restarted(cage)
    held = again.kiosk
    if refuses is None:
        assert "could not be resumed from its folder" in held.held
        assert any(f"{FIRST} was open when wlx taskd stopped" in control.said
                   for control in again.controls)
    else:
        assert held.held is None
    _step(again)
    _step(again, _end(returned=None))
    assert again.kiosk is None
    assert agree(cage, held, ANIMALS) == []


# --- M2: a disk full as the kiosk opens -----------------------------------------------------------------


def test_a_disk_full_as_the_calibration_is_kept_refuses_the_open(tmp_path, monkeypatch):
    """The pump calibration record cannot be copied into the new kiosk's folder: the service goes on,
    the open is refused in plain words, the sync box is told to close the number, and nothing is
    left for a restart, the listing or `/health` to take for an open kiosk. The disk cleared, the
    next open takes the box's next number."""
    disk = Disk(monkeypatch)
    cage = _cage.Cage(tmp_path, [_cage.Animal(animal) for animal in ANIMALS], [])
    service = _service(cage)
    service.identity = cage.asserted
    earlier = _step(service, link.ManualReward(by=BY))  # refused: no session is open
    before = _said(earlier)
    with disk.full(files_named("dose_calibration.json")):
        frame = _step(service, _kiosk_open())

    assert service.kiosk is None and frame.kiosk is None
    *kept, why = _refused(frame)
    assert kept == _refused(earlier) and len(kept) == 1
    assert "the disk is full" in why and FIRST in why and "not opened" in why
    assert ("close", FIRST) in [tuple(asked[:2]) for asked in cage.box.asked], cage.box.asked
    assert kiosk.open_kiosks(cage.sessions) == []
    assert listing.Listing(cage.sessions).page(None, None)["sessions"] == []
    assert _said(frame) == before
    _step(service, _kiosk_open())
    assert service.kiosk.session_id == SECOND
    assert service.kiosk.calibration is not None


def test_a_calibration_row_the_disk_refuses_refuses_the_open_too(tmp_path, monkeypatch):
    """A kiosk opened with no calibration record writes a row saying so; refused, the open is too."""
    disk = Disk(monkeypatch)
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01")], [])
    service = _service(cage, calibrated=False)
    service.identity = cage.asserted
    with disk.full(rows_of("calibration")):
        frame = _step(service, _kiosk_open())
    assert service.kiosk is None and "the disk is full" in _refused(frame)[-1]
    assert kiosk.open_kiosks(cage.sessions) == []


# --- M3: wlx taskd stopped by a fault ---------------------------------------------------------------------


def test_a_fault_out_of_the_service_loop_shuts_an_open_kiosk_down(tmp_path, monkeypatch, capsys):
    """`wlx taskd` ends on a fault while a kiosk is open and holds a dose's `charged` row the disk had
    refused: the kiosk is shut down as Ctrl-C shuts it -- the kept row written, then `service_stopped`
    with the fault -- and the terminal says the next start resumes it."""
    disk = Disk(monkeypatch)
    cage, opened = _opened(tmp_path / "cage", {1: "ab01"})
    _lanes(opened, cage, "ab01")
    with disk.full(), pytest.raises(OSError):
        _earn(opened, "ab01")

    def serve(self, stop):
        self.kiosk = opened.kiosk
        raise RuntimeError("the loop broke")

    monkeypatch.setattr(Service, "serve", serve)
    argv, _ = _rig(tmp_path / "rig")
    with pytest.raises(RuntimeError, match="the loop broke"):
        main(argv)

    rows = [row for row in _log(cage) if row["kind"] in ("charged", "service_stopped")]
    assert [row["kind"] for row in rows] == ["charged", "service_stopped"]
    assert "the loop broke" in rows[-1]["why"]
    said = capsys.readouterr().err
    assert FIRST in said and "the next start resumes it" in said
    assert "return to the cage" not in said


# --- random days --------------------------------------------------------------------------------------

#: How many random days run, and the seconds each lasts: few in the suite; `WLX_KIOSK_DAYS` runs more,
#: longer.
DAYS = int(os.environ.get("WLX_KIOSK_DAYS", "0"))
LASTS_S = 120.0 if DAYS else 60.0
THREE = ("ab01", "cd02", "ef03")
#: What a refusal refuses, one chosen at random each time.
REFUSALS = ((), rows_of("attributed"), rows_of("charged"), files_named("doses"),
            files_named("trials"), files_named("session"))


def _visits(rng, until: float) -> list:
    """Who comes to the kiosk over the day: animals one after another, swaps, unsure spells and
    unknown faces, at random."""
    at, here, steps = 2.0, None, []
    while at < until:
        if here is None:
            here = "?" if rng.random() < 0.1 else rng.choice(THREE)
            steps.append(_cage.unknown(at) if here == "?" else _cage.arrive(at, here))
        elif here != "?" and (drawn := rng.random()) < 0.45:
            here = rng.choice([animal for animal in THREE if animal != here])
            steps.append(_cage.swap(at, here))
        elif here != "?" and drawn < 0.6:
            steps.append(_cage.unsure(at, rng.uniform(0.2, 2.0)))
        else:
            steps.append(_cage.leave(at))
            here = None
        at += rng.uniform(1.5, 9.0)
    return steps


@pytest.mark.parametrize("seed", range(DAYS or 4))
def test_random_days_agree_everywhere_whatever_the_disk_refuses(tmp_path, monkeypatch, seed):
    """Random days at the kiosk, across midnight: three animals coming, swapping and leaving, the pump
    faulted at times, staff pressing for a reward, the disk refusing writes at random, `wlx taskd`
    stopped or killed and started again -- the disk full at that moment at times -- and Ends refused.
    At each day's end the pump, the ledger, the session log, each `doses.jsonl` and the listing agree
    and every day is closed; and opened again, the page shows the day's water as it was. A dose whose
    `charged` row the disk was refusing at the instant of a kill is uncertain from then on (the kiosk
    design §5.5a), and no other is."""
    rng, disk, lost = random.Random(seed), Disk(monkeypatch), set()
    drinks = {dose: rng.choice((*THREE, None)) for dose in range(1, 400) if rng.random() < 0.8}
    off, at = [], 15.0
    while seed % 2 and at < LASTS_S:
        spell = rng.uniform(0.5, 3.0)
        off.append(_cage.off(at, spell))
        at += spell + rng.uniform(20.0, 60.0)
    cage = _cage.Cage(tmp_path, [_cage.Animal(animal) for animal in THREE], _visits(rng, LASTS_S),
                      drinks, seed=seed, pump_off=off, until=LASTS_S + 20.0,
                      wall_start=_brussels("2027-01-14T23:59:30"))

    def started():
        service = _service(cage)
        service.identity = cage.asserted
        return service

    service = started()
    _step(service, _kiosk_open(kiosk=_block(enrolled=THREE, pump_retry_s=60.0)))
    assert service.kiosk is not None
    while cage.clock() < LASTS_S:
        refuses = rng.choice(REFUSALS) if rng.random() < 0.15 else None
        disk.refuses = (lambda path, text: True) if refuses == () else refuses
        command = rng.random()
        if command < 0.003:
            _step(service, link.ManualReward(by=BY))
        elif command < 0.006 and refuses == ():
            _step(service, _end(returned=None))
            assert service.kiosk is not None, "an End on a full disk closed the kiosk"
            disk.refuses = None
            service.kiosk.ending = None  # staff go on: the day's End comes last
        else:
            _step(service)
        if service.kiosk.paused_for is not None:
            cage.clock.advance(2.0)
        if rng.random() < 0.003:
            stopping = service.kiosk
            if rng.random() < 0.5:
                service.shutdown()
            charges = stopping._charges
            lost |= {slot[0] for slot in charges.slots[charges.written:charges.count]}
            lost |= {row["dose"] for row in stopping._found}
            service = started()
            _step(service)
            if service.kiosk.held is not None:
                # Held, since a full disk took no `restarted` row; started again once it can.
                assert disk.refuses is not None and "No space left" in service.kiosk.held
                disk.refuses = None
                service = started()
                _step(service)
            assert service.kiosk.held is None, service.kiosk.held
        disk.refuses = None
    _step(service)
    held = service.kiosk
    _step(service, _end(returned=None))
    assert service.kiosk is None
    assert agree(cage, held, THREE) == []
    charged = [row for row in _log(cage) if row["kind"] == "charged"]
    assert charged and {row["dose"] for row in charged if row.get("uncertain")} <= lost

    today = welfare.lab_day(cage.clock.wall())
    _step(service, _kiosk_open(kiosk=_block(enrolled=THREE)))
    shown = {row.animal: row for row in service.kiosk.frame().lanes}
    for animal in THREE:
        before, new = held.day_figures(animal, today), service.kiosk.day_figures(animal, today)
        row = shown[animal]
        for figure, told in (("received_seen_ml", row.received_seen_ml),
                             ("received_credited_ml", row.received_credited_ml),
                             ("earned_ml", row.earned_ml),
                             ("pump_raised_ml", row.pump_raised_ml + row.uncertain_ml)):
            assert told == pytest.approx(
                getattr(before, figure) + getattr(new, figure)), (animal, figure)
