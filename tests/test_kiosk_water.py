"""**Each animal's water, filed per lab day, each dose counted once** (the kiosk plan's Task 15; the
design §5.5, "Where the dose is recorded", "Each animal's daily figures" and "The reservoir", and §5.7,
"The record"; the PI's welfare item 8, approved 2026-12-06):

- **A dose is two rows of its animals' `doses.jsonl`** (`record.DOSE_ROWS`, `SessionRecord.dose`):
  `charged` in its earner's file, at the end of the trial that earned it (the PI, 2026-12-07: never in
  a trial's frames), after the ledger charged it before the pump ran; and `attributed` once identity
  answers who drank it, in the earner's file and, when another animal drank it, in the drinker's too
  -- a drinker with no lane in a folder of its own.
- **Totals never count a dose twice**: earned is read from `charged` rows, received from `attributed`
  rows naming the file's own animal, so a dose two files hold is counted once in every sum.
- **The lab day** turns at local midnight in Brussels (the plan's Call 7), 23 h long on 2027-03-28
  and 25 h on 2027-10-31; a `lab_day` row says so at the first boundary past it; each animal's
  figures (`Kiosk.day_figures`) start again there; a trial is filed to the day it started on and its
  dose to the day it was charged on (Review Focus 2).
- **The reservoir is shared**, so its water is reconciled for the session as a whole, per lab day
  (`Kiosk.reconciliation`, `Welfare.report`'s rule).
- An animal whose record cannot be a folder of its own -- `kiosk` (XC-683; the Task 14 review's M6) --
  gets no `doses.jsonl`, with a warning; and a restart writes each animal's dose rows the stopped
  process kept and never wrote.
- **A dose the ledger charged keeps its `charged` row whatever the pump does** (the Task 15 review,
  I1): a pump that raises, or a manual press whose log write fails, leaves no dose of null volume,
  no hole in the day's commanded total, and no restart held.
- **An animal's `doses.jsonl` that cannot be written stops nothing** (the PI, 2026-12-09, asked in
  the UI: "Warn loudly, keep going"; the Task 15 review, I2): every animal's trials and water go on,
  staff are warned once, naming the animal and the file, the End is never refused over it, and a
  restart makes the file whole from the session log.

Every test runs a scripted kiosk day through the real `Kiosk`, its `welfare.Ledger` and its lanes on
the simulated cage (`tests/_cage.py`), each lane's animal touching the target on each trial's second
frame (`test_kiosk_controls._scripted`).
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

import _cage
from test_kiosk_controls import _scripted
from test_kiosk_doses import ML, _boundary, _earn, _lanes
from test_kiosk_lanes import _warnings
from test_kiosk_open import _block, _kiosk_open, _service
from test_kiosk_restart import _restarted
from test_service import BY, _end, _step
from wl_xcon import bounds, kiosk, link, record, welfare

ANIMALS = ("ab01", "cd02")


def _brussels(text: str) -> float:
    """The wall instant `text` names on the clock in Brussels, the lab's (`kiosk.LAB_ZONE`)."""
    return datetime.fromisoformat(text).replace(tzinfo=kiosk.LAB_ZONE).timestamp()


def _kiosk(tmp_path, drinks=None, *, animals=None, at="2027-01-14T21:00:00", enrolled=None):
    """A kiosk opened at `at`, Brussels time, on a cage whose camera answers `drinks` (dose to the
    animal seen drinking it, `None` for nobody), nobody at the screen, its staff source over the
    camera as its identity; every lane opened from now on scripted to touch the target."""
    animals = animals or [_cage.Animal(animal) for animal in ANIMALS]
    cage = _cage.Cage(tmp_path, animals, [], drinks or {}, wall_start=_brussels(at))
    service = _service(cage)
    service.identity = cage.asserted
    names = tuple(animal.id for animal in animals) if enrolled is None else enrolled
    _step(service, _kiosk_open(kiosk=_block(enrolled=names)))
    assert service.kiosk is not None
    _scripted(service, {animal.id: "target" for animal in animals})
    return cage, service


def _to(cage, text: str) -> None:
    """The cage's clock moved on, between trials, to `text`, Brussels time."""
    wall = _brussels(text)
    assert wall >= cage.clock.wall(), (text, cage.clock.wall())
    cage.clock.advance(wall - cage.clock.wall())


def _doses(service, animal: str) -> list[dict]:
    """`animal`'s `doses.jsonl`, row by row; none where it has none."""
    path = (service.kiosk.root / service.kiosk.session_id / animal / record.XCON_DIRNAME
            / record.DOSE_ROWS)
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _log(service, kind: str) -> list[dict]:
    path = service.kiosk.directory / kiosk.SESSION_LOG
    return [row for row in map(json.loads, path.read_text().splitlines()) if row["kind"] == kind]


def _trials(service, animal: str) -> list[dict]:
    """`animal`'s trial lines, its gap rows left out."""
    path = service.kiosk.lanes[animal].session.directory / "trials.jsonl"
    return [line for line in map(json.loads, path.read_text().splitlines())
            if line.get("kind", "trial") == "trial"]


def _filed(service) -> dict[str, list[dict]]:
    """Every animal's `doses.jsonl` in the session, by animal."""
    folder = service.kiosk.root / service.kiosk.session_id
    return {path.parent.parent.name: [json.loads(line) for line in path.read_text().splitlines()]
            for path in sorted(folder.glob(f"*/{record.XCON_DIRNAME}/{record.DOSE_ROWS}"))}


def _earned(rows: list[dict]) -> float:
    return sum(row["ml"] for row in rows if row["kind"] == "charged")


def _received(animal: str, rows: list[dict], raised: frozenset = frozenset()) -> float:
    """What `animal` received by its rows: its `attributed` rows, **the doses the pump raised on
    left out** (`raised`; the PI, 2026-12-11, asked in the UI: "Don't count it")."""
    return sum(row["ml"] for row in rows if row["kind"] == "attributed"
               and row["received_by"] == animal and row["dose"] not in raised)


# --- the two rows of a dose -------------------------------------------------------------------------


def test_a_dose_is_charged_before_the_pump_and_attributed_after(tmp_path):
    """ab01 earns dose 1. As the pump runs, the ledger holds it charged, earned by ab01, and nobody
    has attributed it; ab01's `doses.jsonl` is not yet written, since a trial's frames write no row.
    At the trial's end the file holds the `charged` row -- the dose, its mL and doses, its lab day,
    who earned it and how they were known -- and at the next boundary, once the camera answers that
    ab01 drank it, the `attributed` row after it."""
    cage, service = _kiosk(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")
    as_pumped = []
    deliver = cage.pump.deliver

    def pumped(ml: float) -> None:
        as_pumped.append((service.kiosk.ledger.pending(), service.kiosk.ledger.attributions(),
                          _doses(service, "ab01")))
        deliver(ml)

    cage.pump.deliver = pumped

    _earn(service, "ab01")

    assert as_pumped == [((1,), (), [])]
    (charged,) = _doses(service, "ab01")
    assert {name: charged[name] for name in ("kind", "subject", "dose", "earned_by", "source",
                                             "doses", "ml", "lab_day")} == {
        "kind": "charged", "subject": "ab01", "dose": 1, "earned_by": "ab01", "source": "camera",
        "doses": 1, "ml": ML, "lab_day": "2027-01-14"}

    _boundary(service)

    rows = _doses(service, "ab01")
    assert [row["kind"] for row in rows] == ["charged", "attributed"]
    attributed = rows[1]
    assert {name: attributed[name] for name in ("dose", "earned_by", "received_by", "basis",
                                                "identity_source", "ml", "lab_day")} == {
        "dose": 1, "earned_by": "ab01", "received_by": "ab01", "basis": welfare.SEEN_DRINKING,
        "identity_source": "camera", "ml": ML, "lab_day": "2027-01-14"}
    assert attributed["at"] >= charged["at"]


def test_an_earners_record_shows_a_dose_drunk_by_another_and_the_drinkers_shows_it_received(
        tmp_path):
    """ab01 earns three doses: cd02 drinks the first, ef03 -- enrolled, with no bounds and so no lane
    -- the second, and ab01 the third; then a manual reward, which nobody earned, is seen drunk by
    cd02. ab01's record holds its three earned, and each attribution, the first two drunk by the
    others; cd02's holds the first and the manual reward as received and nothing else; ef03's, in a
    folder of its own under the session, the second. Read from its own side, each file's received
    water is its own animal's alone."""
    cage, service = _kiosk(
        tmp_path, {1: "cd02", 2: "ef03", 3: "ab01", 4: "cd02"},
        animals=[_cage.Animal("ab01"), _cage.Animal("cd02"), _cage.Animal("ef03", bounds=False)])
    _lanes(service, cage, "ab01", "cd02")
    assert service.kiosk.open_lane("ef03", cage.clock.wall()) is None

    for _ in range(3):
        _earn(service, "ab01")
    manual = service.kiosk.manual_reward(BY)
    _boundary(service)

    earner = _doses(service, "ab01")
    assert [(row["kind"], row["dose"]) for row in earner] == [
        ("charged", 1), ("charged", 2), ("charged", 3),
        ("attributed", 1), ("attributed", 2), ("attributed", 3)]
    assert [(row["earned_by"], row["received_by"], row["basis"]) for row in earner[3:]] == [
        ("ab01", "cd02", welfare.SEEN_DRINKING), ("ab01", "ef03", welfare.SEEN_DRINKING),
        ("ab01", "ab01", welfare.SEEN_DRINKING)]
    drunk, given = _doses(service, "cd02")
    assert (drunk["kind"], drunk["subject"], drunk["dose"], drunk["earned_by"],
            drunk["received_by"], drunk["ml"]) == ("attributed", "cd02", 1, "ab01", "cd02", ML)
    assert (given["kind"], given["dose"], given["earned_by"], given["received_by"],
            given["ml"]) == ("attributed", 4, None, "cd02", manual)
    (no_lane,) = _doses(service, "ef03")
    assert (no_lane["kind"], no_lane["dose"], no_lane["earned_by"], no_lane["received_by"]) == (
        "attributed", 2, "ab01", "ef03")
    assert "ef03" not in service.kiosk.lanes

    assert (_earned(earner), _received("ab01", earner)) == (3 * ML, ML)
    assert (_earned(_doses(service, "cd02")), _received("cd02", _doses(service, "cd02"))) == (
        0.0, ML + manual)
    assert _received("ef03", _doses(service, "ef03")) == ML


def test_totals_never_count_a_dose_twice(tmp_path):
    """A scripted day of 300 doses, ab01 and cd02 earning in turn: 40 drunk by the other animal, 52
    seen drunk by nobody and credited to their earners, the rest drunk by their earners. In every
    animal's record and in their daily figures, received water sums to the pump's commanded total
    and so does earned water: each of the 300 doses received once and earned once, the 40 shared ones
    each in two records. The kiosk's end counts none again."""
    drinks, shared, nobody = {}, 0, 0
    for dose in range(1, 301):
        earner, other = ("ab01", "cd02") if dose % 2 else ("cd02", "ab01")
        if dose % 7 == 0 and shared < 40:
            drinks[dose], shared = other, shared + 1
        elif dose % 5 == 0:
            drinks[dose], nobody = None, nobody + 1
        else:
            drinks[dose] = earner
    assert (shared, nobody) == (40, 52)
    cage, service = _kiosk(tmp_path, drinks)
    _lanes(service, cage, *ANIMALS)

    for dose in range(1, 301):
        _earn(service, "ab01" if dose % 2 else "cd02")
        if dose % 10 == 0:
            _boundary(service)
    service.kiosk.end(BY)

    commanded = sum(cage.pump.delivered)
    assert len(cage.pump.delivered) == 300 and commanded == pytest.approx(300 * ML)
    filed = _filed(service)
    assert sorted(filed) == list(ANIMALS)
    received = [row for animal, rows in filed.items() for row in rows
                if row["kind"] == "attributed" and row["received_by"] == animal]
    charged = [row for rows in filed.values() for row in rows if row["kind"] == "charged"]
    assert sorted(row["dose"] for row in received) == list(range(1, 301))
    assert sorted(row["dose"] for row in charged) == list(range(1, 301))
    assert sum(_received(animal, rows) for animal, rows in filed.items()) == pytest.approx(commanded)
    assert sum(_earned(rows) for rows in filed.values()) == pytest.approx(commanded)
    twice = [row["dose"] for animal, rows in filed.items() for row in rows
             if row["kind"] == "attributed" and row["received_by"] != animal]
    assert len(twice) == 40 and sorted(twice) == sorted(
        dose for dose, drinker in drinks.items()
        if drinker is not None and drinker != ("ab01" if dose % 2 else "cd02"))

    day = welfare.lab_day(cage.clock.wall())
    figures = [service.kiosk.day_figures(animal, day) for animal in ANIMALS]
    assert sum(f.received_seen_ml + f.received_credited_ml for f in figures) == pytest.approx(
        commanded)
    assert sum(f.earned_ml for f in figures) == pytest.approx(commanded)
    assert sum(f.received_credited_ml for f in figures) == pytest.approx(nobody * ML)
    assert service.kiosk.reconciliation(day).commanded == pytest.approx(commanded)


# --- the lab day --------------------------------------------------------------------------------------


def test_each_animals_figures_reset_at_the_lab_day(tmp_path):
    """ab01 earns two doses on 2027-01-14, the camera seeing it drink one; past midnight in Brussels
    the first boundary writes one `lab_day` row, and no other boundary writes another; ab01 earns one
    more on the 15th. Each day's figures hold that day's doses alone, every figure starting again at
    nothing on the 15th, the floor beside each; its record files each dose to its own day."""
    cage, service = _kiosk(tmp_path, {1: "ab01", 2: None, 3: None}, at="2027-01-14T23:00:00")
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _earn(service, "ab01")
    _boundary(service)
    assert _log(service, "lab_day") == []

    _to(cage, "2027-01-15T00:00:01")
    for _ in range(3):
        _boundary(service)
    _earn(service, "ab01")
    _boundary(service)

    (turned,) = _log(service, "lab_day")
    assert (turned["day"], turned["was"], turned["entered"]) == ("2027-01-15", "2027-01-14",
                                                                 ["2027-01-15"])
    assert _brussels("2027-01-15T00:00:00") <= turned["at"] < _brussels("2027-01-15T00:00:02")
    assert service.kiosk.day_figures("ab01", "2027-01-14") == welfare.DayFigures(
        received_seen_ml=ML, received_credited_ml=ML, earned_ml=2 * ML, floor_ml=250.0)
    assert service.kiosk.day_figures("ab01", "2027-01-15") == welfare.DayFigures(
        received_seen_ml=0.0, received_credited_ml=ML, earned_ml=ML, floor_ml=250.0)
    assert service.kiosk.day_figures("cd02", "2027-01-15") == welfare.DayFigures(
        received_seen_ml=0.0, received_credited_ml=0.0, earned_ml=0.0, floor_ml=None)
    assert [(row["kind"], row["dose"], row["lab_day"]) for row in _doses(service, "ab01")] == [
        ("charged", 1, "2027-01-14"), ("charged", 2, "2027-01-14"),
        ("attributed", 1, "2027-01-14"), ("attributed", 2, "2027-01-14"),
        ("charged", 3, "2027-01-15"), ("attributed", 3, "2027-01-15")]


@pytest.mark.parametrize("before, start, hours, day, after", [
    # Spring forward: the 28th of March 2027 is 23 hours long in Brussels.
    ("2027-03-27T23:59:59", "2027-03-28", 23, "2027-03-29", "2027-03-28T02:59:59"),
    # Fall back: the 31st of October 2027 is 25 hours long.
    ("2027-10-30T23:59:59", "2027-10-31", 25, "2027-11-01", "2027-10-31T02:30:00"),
])
def test_the_lab_day_follows_brussels_midnight_across_dst(tmp_path, before, start, hours, day,
                                                          after):
    """The lab day is the date in Brussels and turns at its local midnight, not every 24 h nor at
    midnight UTC: across a day the clocks change, the kiosk's `lab_day` rows fall at the two
    midnights, 23 h apart in March and 25 h in October. A boundary a minute before the second
    midnight writes none, and one a minute after it does -- where a 24-hour day would have it one way
    in March and the other in October."""
    cage, service = _kiosk(tmp_path, at=before)
    first = _brussels(f"{start}T00:00:00")
    assert kiosk.lab_day(first - 1) != start and kiosk.lab_day(first) == start
    assert kiosk.lab_day(_brussels(after)) == start

    cage.clock.advance(first + 1 - cage.clock.wall())
    _boundary(service)
    cage.clock.advance(first + hours * 3600 - 60 - cage.clock.wall())
    _boundary(service)
    assert [row["day"] for row in _log(service, "lab_day")] == [start]
    cage.clock.advance(120)
    _boundary(service)

    opened, turned = _log(service, "lab_day")
    assert (opened["day"], turned["day"], turned["was"]) == (start, day, start)
    assert turned["at"] - opened["at"] == pytest.approx(hours * 3600 + 60 - 1, abs=1)


def test_a_trial_across_midnight_files_its_trial_and_its_dose_each_to_its_own_day(tmp_path):
    """Review Focus 2: ab01 runs a trial on the 14th, and another that starts half a frame before
    midnight in Brussels and pays after it. The second trial is filed to the 14th, the day it
    started; its dose to the 15th, the day it was charged. Each day's figures hold their own, and
    their sum is the session's: earned, received and the pump's commanded water."""
    cage, service = _kiosk(tmp_path, {1: "ab01", 2: "ab01"}, at="2027-01-14T23:00:00")
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _boundary(service)
    cage.clock.advance(_brussels("2027-01-15T00:00:00") - cage.frame_period / 2
                       - cage.clock.wall())

    _earn(service, "ab01")
    _boundary(service)

    assert [line["lab_day"] for line in _trials(service, "ab01")] == ["2027-01-14", "2027-01-14"]
    (_, late) = _log(service, "charged")
    assert (late["dose"], late["lab_day"]) == (2, "2027-01-15")
    assert late["at"] >= _brussels("2027-01-15T00:00:00")
    assert [(row["kind"], row["dose"], row["lab_day"]) for row in _doses(service, "ab01")
            if row["dose"] == 2] == [("charged", 2, "2027-01-15"), ("attributed", 2, "2027-01-15")]
    days = [service.kiosk.day_figures("ab01", day) for day in ("2027-01-14", "2027-01-15")]
    assert [(f.earned_ml, f.received_seen_ml) for f in days] == [(ML, ML), (ML, ML)]
    session = sum(cage.pump.delivered)
    assert sum(f.earned_ml for f in days) == pytest.approx(session)
    assert sum(f.received_seen_ml + f.received_credited_ml for f in days) == pytest.approx(session)
    assert sum(service.kiosk.reconciliation(day).commanded
               for day in ("2027-01-14", "2027-01-15")) == pytest.approx(session)


def test_a_dose_is_filed_to_the_day_it_was_charged_whatever_the_pump_takes(tmp_path):
    """ab01's trial pays at 23:00 on the 14th, and the pump takes until past midnight to return. The
    ledger charged the dose before the pump ran, on the 14th; its `charged` rows, in the session log
    and in ab01's record, say the 14th too, with the charge's instant -- so its figures, its record
    and a restart's ledger all count it toward the same day."""
    cage, service = _kiosk(tmp_path, {1: "ab01"}, at="2027-01-14T23:00:00")
    _lanes(service, cage, "ab01")
    deliver = cage.pump.deliver

    def slow(ml: float) -> None:
        cage.clock.advance(_brussels("2027-01-15T00:30:00") - cage.clock.wall())
        deliver(ml)

    cage.pump.deliver = slow

    _earn(service, "ab01")
    _boundary(service)

    (charged,) = _log(service, "charged")
    assert charged["lab_day"] == "2027-01-14" and charged["at"] < _brussels("2027-01-15T00:00:00")
    assert [(row["kind"], row["lab_day"]) for row in _doses(service, "ab01")] == [
        ("charged", "2027-01-14"), ("attributed", "2027-01-14")]
    assert service.kiosk.day_figures("ab01", "2027-01-14").earned_ml == ML
    assert service.kiosk.reconciliation("2027-01-14").commanded == ML
    assert service.kiosk.reconciliation("2027-01-15").commanded == 0.0
    after, _ = _restarted(cage)
    assert after.kiosk.ledger.day("ab01", "2027-01-14").earned_ml == ML


# --- the reservoir --------------------------------------------------------------------------------


def test_the_reservoir_is_reconciled_per_session_per_lab_day(tmp_path):
    """The reservoir is shared, so its water is reconciled for the kiosk as a whole, per lab day, by
    `Welfare.report`'s rule: on the 14th ab01's and cd02's trial doses and a manual reward, on the
    15th one of ab01's; each day's commanded water is every dose charged on it, whoever earned it or
    nobody, and the two days sum to the pump's. With no delivered-line figure the report says so as a
    rig's does; given one, the divergence is reported, never absorbed. After a restart each day reads
    the same from the session log."""
    cage, service = _kiosk(tmp_path, {1: "cd02"}, at="2027-01-14T23:00:00")
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    _earn(service, "cd02")
    manual = service.kiosk.manual_reward(BY)
    _boundary(service)
    _to(cage, "2027-01-15T00:00:01")
    _boundary(service)
    _earn(service, "ab01")
    _boundary(service)

    first, second = (service.kiosk.reconciliation(day) for day in ("2027-01-14", "2027-01-15"))
    assert first.commanded == pytest.approx(2 * ML + manual) and manual == pytest.approx(3 * ML)
    assert second.commanded == pytest.approx(ML)
    assert first.commanded + second.commanded == pytest.approx(sum(cage.pump.delivered))
    assert first == bounds.reconcile_report(first.commanded, 0.0) and first.fault is not None
    assert service.kiosk.reconciliation("2027-01-16") == bounds.reconcile_report(0.0, 0.0)

    service.kiosk.reconcile("2027-01-14", first.commanded + 0.1)
    told = service.kiosk.reconciliation("2027-01-14")
    assert (told.fault, told.unexplained, told.manual_rewards_likely) == (
        None, pytest.approx(0.1), True)
    with pytest.raises(ValueError, match="volume"):
        service.kiosk.reconcile("2027-01-15", float("nan"))

    after, _ = _restarted(cage)
    for day, then in (("2027-01-14", first), ("2027-01-15", second)):
        assert after.kiosk.reconciliation(day).commanded == pytest.approx(then.commanded)


# --- a folder of its own --------------------------------------------------------------------------


def test_a_dose_drunk_by_an_animal_enrolled_as_kiosk_is_filed_in_no_folder_of_its_own(tmp_path):
    """The Task 14 review's M6: an animal enrolled as `kiosk`, the shared folder's name (XC-683), is
    refused a lane, and a dose of ab01's the camera sees it drink is still received by it and
    counted -- but its rows go into no `<sid>/kiosk/xcon/`: they are in the session log alone, and
    staff are warned once, by name, however many it drinks."""
    cage, service = _kiosk(tmp_path, {1: "kiosk", 2: "kiosk"},
                           animals=[_cage.Animal("ab01"), _cage.Animal("kiosk")])
    _lanes(service, cage, "ab01")

    _earn(service, "ab01")
    _earn(service, "ab01")
    _boundary(service)

    assert not (service.kiosk.directory / record.XCON_DIRNAME).exists()
    assert [row["received_by"] for row in _log(service, "attributed")] == ["kiosk", "kiosk"]
    assert [row["received_by"] for row in _doses(service, "ab01")
            if row["kind"] == "attributed"] == ["kiosk", "kiosk"]
    day = welfare.lab_day(cage.clock.wall())
    assert service.kiosk.day_figures("kiosk", day).received_seen_ml == pytest.approx(2 * ML)
    (said,) = _warnings(service, "filed in no record of its own")
    assert "'kiosk'" in said


# --- a restart -------------------------------------------------------------------------------------


def test_a_restart_writes_the_dose_rows_the_stopped_process_never_wrote(tmp_path, monkeypatch):
    """ab01 earns dose 1, written to its record. Then the disk refuses each animal's `doses.jsonl`
    while the session log is still written: dose 1's attribution -- drunk by cd02 -- and dose 2's
    charge reach the session log alone, trials going on (the PI, 2026-12-09), and the process stops
    with their rows kept and unwritten.
    The restart writes them from the session log -- ab01's `attributed` for dose 1 and `charged` for
    dose 2, cd02's `attributed` for dose 1 -- before crediting dose 2 to ab01; nothing already
    written is written twice, and a second restart writes nothing again."""
    cage, service = _kiosk(tmp_path, {1: "cd02"})
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")

    def full(self, kind, row):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(record.SessionRecord, "dose", full)
    _boundary(service)
    _earn(service, "ab01")
    monkeypatch.undo()
    assert [row["dose"] for row in _log(service, "attributed")] == [1]
    assert [row["dose"] for row in _log(service, "charged")] == [1, 2]
    assert [(row["kind"], row["dose"]) for row in _doses(service, "ab01")] == [("charged", 1)]
    assert _doses(service, "cd02") == []

    _restarted(cage)
    again, _ = _restarted(cage)

    assert [(row["kind"], row["dose"]) for row in _doses(again, "ab01")] == [
        ("charged", 1), ("attributed", 1), ("charged", 2), ("attributed", 2)]
    assert [(row["kind"], row["dose"], row["received_by"], row["ml"], row["lab_day"])
            for row in _doses(again, "cd02")] == [("attributed", 1, "cd02", ML, "2027-01-14")]
    (credited,) = [row for row in _doses(again, "ab01") if row["kind"] == "attributed"
                   and row["dose"] == 2]
    assert (credited["basis"], credited["ml"]) == (welfare.CREDITED_TO_EARNER, ML)


def test_a_restart_past_midnight_says_each_lab_day_entered_while_down(tmp_path):
    """The kiosk turns to the 15th, then stops and is down until the 17th. Its first boundary after
    the restart writes one `lab_day` row turning from the 15th, the last day its log said, entering
    the 16th and the 17th; a restart on the same day writes none."""
    cage, service = _kiosk(tmp_path, at="2027-01-14T23:00:00")
    _to(cage, "2027-01-15T00:00:01")
    _boundary(service)

    _to(cage, "2027-01-17T09:00:00")
    after, _ = _restarted(cage)
    _boundary(after)
    again, _ = _restarted(cage)
    _boundary(again)

    assert [(row["day"], row["was"], row["entered"]) for row in _log(again, "lab_day")] == [
        ("2027-01-15", "2027-01-14", ["2027-01-15"]),
        ("2027-01-17", "2027-01-15", ["2027-01-16", "2027-01-17"])]


# --- a dose charged whatever the pump does (the Task 15 review, I1) ---------------------------------


class Jammed(RuntimeError):
    """The pump's fault: it raised once the dose was charged."""


def _jam(cage) -> None:
    """The cage's pump raises at its next delivery, and only that one."""
    deliver = cage.pump.deliver
    jammed = [True]

    def pump(ml: float) -> None:
        if jammed[0]:
            jammed[0] = False
            raise Jammed("the pump stalled")
        deliver(ml)

    cage.pump.deliver = pump


def _whole(service, day: str, animals) -> None:
    """Every dose the ledger charged on `day` has its volume in the record: the session log's
    `charged` rows sum to the day's commanded total, each animal's `doses.jsonl` sums to its
    figures, and no row holds a dose of no volume. A dose the pump raised on is in no animal's
    received water and in its drinker's `pump_raised_ml` (the PI, 2026-12-11)."""
    kiosk_ = service.kiosk
    charged = _log(service, "charged")
    raised = frozenset(row["dose"] for row in charged if row.get("pump_raised"))
    assert all(row["ml"] is not None for row in charged + _log(service, "attributed"))
    assert kiosk_.reconciliation(day).commanded == pytest.approx(kiosk_.ledger.charged_ml())
    assert sum(row["ml"] for row in charged) == pytest.approx(kiosk_.ledger.charged_ml())
    for animal in animals:
        rows, figures = _doses(service, animal), kiosk_.day_figures(animal, day)
        assert all(row["ml"] is not None for row in rows), rows
        assert _earned(rows) == pytest.approx(figures.earned_ml)
        assert _received(animal, rows, raised) == pytest.approx(
            figures.received_seen_ml + figures.received_credited_ml)
        assert sum(row["ml"] for row in rows if row["kind"] == "attributed"
                   and row["received_by"] == animal and row["dose"] in raised) == pytest.approx(
            figures.pump_raised_ml)


def test_a_trial_dose_the_pump_failed_on_keeps_its_charged_row(tmp_path):
    """ab01's trial earns dose 1 and the pump raises after the ledger charged it. The dose stays
    charged, so its `charged` row is written at the trial's end with its volume and lab day; at the
    next boundary ab01 is seen drinking it and its `attributed` row carries the volume too. The
    day's commanded total, the session log and ab01's file agree with the ledger, and a restart
    resumes the kiosk rather than holding it. **The pump's raise pauses the kiosk, never stops
    ab01's lane** (the plan's Task 16): a `fault` row by the pump at the trial's end, and, though the
    pump reads clear, the kiosk paused for the console's wait (the PI, 2026-12-12: "Always wait the
    set time"); ab01's lane goes on after it."""
    cage, service = _kiosk(tmp_path, {1: "ab01"})
    (lane,) = _lanes(service, cage, "ab01")
    _jam(cage)

    _earn(service, "ab01")
    (fault,) = [row for row in _log(service, "fault") if row.get("source") == "pump"]
    assert fault["by"] == {"kind": "system", "name": "pump"} and "(the pump stalled)" in fault["why"]
    assert cage.pump.fault() is None and _log(service, "fault_cleared") == []
    assert fault["retry_at"] == pytest.approx(fault["at"] + service.kiosk.settings.pump_retry_s)
    assert lane.state == kiosk.RUNNING and service.kiosk.lane_fault is None
    assert service.kiosk.paused_for == fault["why"]
    _boundary(service)

    day = "2027-01-14"
    assert service.kiosk.ledger.pending() == ()
    (charged,) = _log(service, "charged")
    assert (charged["dose"], charged["earned_by"], charged["ml"], charged["doses"],
            charged["lab_day"]) == (1, "ab01", ML, 1, day)
    # Charged and counted, but marked as the pump's: never water a reconciliation takes as given.
    assert charged["pump_raised"] is True
    assert [row.get("pump_raised") for row in _doses(service, "ab01")] == [True, None]
    assert [(row["kind"], row["dose"], row["ml"]) for row in _doses(service, "ab01")] == [
        ("charged", 1, ML), ("attributed", 1, ML)]
    # Seen drunk, and never received water (the PI, 2026-12-11, asked in the UI: "Don't count it").
    figures = service.kiosk.day_figures("ab01", day)
    assert (figures.received_seen_ml, figures.received_credited_ml, figures.pump_raised_ml) == (
        0.0, 0.0, pytest.approx(ML))
    _whole(service, day, ["ab01"])

    again, _ = _restarted(cage)

    assert again.kiosk is not None and again.kiosk.held is None
    assert again.kiosk.reconciliation(day).commanded == pytest.approx(ML)
    assert again.kiosk.day_figures("ab01", day).earned_ml == pytest.approx(ML)
    # Restored from the rows, still never received water (the PI, 2026-12-11).
    figures = again.kiosk.day_figures("ab01", day)
    assert (figures.received_seen_ml, figures.pump_raised_ml) == (0.0, pytest.approx(ML))


@pytest.mark.parametrize("fault", ["pump", "log"])
def test_a_manual_press_keeps_its_charged_row_whatever_fails(tmp_path, fault):
    """A manual press gives dose 1, three doses' volume, seen drunk by cd02. Either its pump raises
    once the ledger has charged it, or the pump runs and the session log refuses the press's rows.
    The dose's `charged` row is written all the same -- at once, or kept for the next boundary --
    with its volume, and a log that refused it never refuses the press, which was given: staff are
    warned, and its `manual_reward` row is written at the next boundary too. cd02's figures, its
    file, the session log and the day's commanded total agree, and a restart resumes the kiosk."""
    cage, service = _kiosk(tmp_path, {1: "cd02"})
    _lanes(service, cage, *ANIMALS)
    log = service.kiosk.log
    written = log.row

    if fault == "pump":
        _jam(cage)
        with pytest.raises(Jammed):
            service.kiosk.manual_reward(BY)
        assert cage.pump.delivered == []
    else:
        def refused(kind, at, **fields):
            raise OSError(28, "No space left on device")

        log.row = refused
        assert service.kiosk.manual_reward(BY) == pytest.approx(3 * ML)
        log.row = written
        assert cage.pump.delivered == [pytest.approx(3 * ML)]
        assert _log(service, "charged") == _log(service, "manual_reward") == []
        (said,) = _warnings(service, "its rows are kept")
        assert "dose 1" in said and "No space left on device" in said
    _boundary(service)

    day = "2027-01-14"
    (charged,) = _log(service, "charged")
    assert (charged["dose"], charged["earned_by"], charged["ml"], charged["doses"]) == (
        1, None, pytest.approx(3 * ML), 3)
    if fault == "log":
        (press,) = _log(service, "manual_reward")
        assert (press["dose"], press["by"]) == (1, {"kind": "box", "name": "jake"})
    assert [(row["kind"], row["dose"], row["ml"]) for row in _doses(service, "cd02")] == [
        ("attributed", 1, pytest.approx(3 * ML))]
    figures = service.kiosk.day_figures("cd02", day)
    if fault == "pump":
        # The pump raised on it: never received water (the PI, 2026-12-11, asked in the UI).
        assert (figures.received_seen_ml, figures.pump_raised_ml) == (0.0, pytest.approx(3 * ML))
    else:
        assert (figures.received_seen_ml, figures.pump_raised_ml) == (pytest.approx(3 * ML), 0.0)
    _whole(service, day, ANIMALS)

    again, _ = _restarted(cage)

    assert again.kiosk is not None and again.kiosk.held is None
    assert again.kiosk.reconciliation(day).commanded == pytest.approx(3 * ML)


@pytest.mark.parametrize("fault", ["pump", None, "pump, then a restart"])
def test_a_manual_press_nobody_drank_is_said_given_only_if_the_pump_did_not_raise(tmp_path, fault):
    """A manual press nobody is seen drinking is unattributed, and staff are warned to assign it.
    Given, the warning says nothing of the pump; the pump raised on it, the warning says it is not
    known to have been given -- never that it was (the Task 19 review, m1) -- and so it does when a
    restart came between the press and the kiosk's end, which attributes it."""
    cage, service = _kiosk(tmp_path, {1: None} if fault != "pump, then a restart" else {})
    _lanes(service, cage, *ANIMALS)
    if fault is not None:
        _jam(cage)
        with pytest.raises(Jammed):
            service.kiosk.manual_reward(BY)
    else:
        assert service.kiosk.manual_reward(BY) == pytest.approx(3 * ML)
    _boundary(service)
    if fault == "pump, then a restart":
        assert service.kiosk.ledger.pending() == (1,)
        service, _ = _restarted(cage)
        service.kiosk.end(BY)

    (said,) = _warnings(service, "seen drunk by no animal")
    assert "recorded unattributed" in said and "was given" not in said
    assert ("not known to have been given" in said) is (fault is not None)


# --- an animal's own record that cannot be written (the PI, 2026-12-09) -----------------------------


def _refuse(monkeypatch, animal: str, times: int | None = None) -> None:
    """The disk refuses `animal`'s `doses.jsonl`, and only its -- every other record is written --
    each time, or its next `times` writes."""
    dose = record.SessionRecord.dose
    left = [times]

    def refused(self, kind, row):
        if self.subject == animal and left[0] != 0:
            if left[0] is not None:
                left[0] -= 1
            raise PermissionError(13, "Permission denied")
        return dose(self, kind, row)

    monkeypatch.setattr(record.SessionRecord, "dose", refused)


def _path(service, animal: str) -> str:
    return str(service.kiosk.root / service.kiosk.session_id / animal / record.XCON_DIRNAME
               / record.DOSE_ROWS)


def test_an_animals_record_that_cannot_be_written_stops_no_animals_trials_or_the_end(
        tmp_path, monkeypatch):
    """The disk refuses cd02's `doses.jsonl`. Both animals go on earning: each trial runs and each
    dose is pumped, ab01's file gets every row of its own -- dose 1, drunk by cd02, among them --
    and staff are warned once, naming cd02 and its file, with a `fault` row. A restart while the
    disk still refuses it resumes the kiosk rather than holding it, both animals earn again, and the
    End closes the session, saying which animal's record it leaves behind; the session log holds
    every row."""
    cage, service = _kiosk(tmp_path, {1: "cd02", 2: "cd02", 3: "ab01", 4: "cd02", 5: "ab01"})
    _lanes(service, cage, *ANIMALS)
    _refuse(monkeypatch, "cd02")

    for animal in ("ab01", "cd02", "ab01"):
        _earn(service, animal)
        _boundary(service)

    assert len(cage.pump.delivered) == 3
    assert [len(_trials(service, animal)) for animal in ANIMALS] == [2, 1]
    assert [(row["kind"], row["dose"]) for row in _doses(service, "ab01")] == [
        ("charged", 1), ("attributed", 1), ("charged", 3), ("attributed", 3)]
    assert _doses(service, "cd02") == []
    (said,) = _warnings(service, "cd02's own water record")
    assert _path(service, "cd02") in said and "trials and water go on" in said
    (fault,) = [row for row in _log(service, "fault") if "cd02" in row["why"]]
    assert (fault["animal"], fault["file"]) == ("cd02", _path(service, "cd02"))

    again, _ = _restarted(cage)

    assert again.kiosk is not None and again.kiosk.held is None
    assert _warnings(again, "cd02's own water record")
    _lanes(again, cage, *ANIMALS)
    for animal in ANIMALS:
        _earn(again, animal)
        _boundary(again)
    assert len(cage.pump.delivered) == 5

    log = again.kiosk.directory / kiosk.SESSION_LOG
    frame = _step(again, _end(returned=None))

    assert again.kiosk is None, frame
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    (closed,) = [row for row in rows if row["kind"] == "closed"]
    assert closed["by"]["name"] == "jake"
    (behind,) = _warnings(again, "ends with the own water record")
    assert "cd02" in behind and "ab01" not in behind
    assert [row["dose"] for row in rows if row["kind"] == "charged"] == [1, 2, 3, 4, 5]


def test_an_animals_record_written_again_catches_up_and_says_so(tmp_path, monkeypatch):
    """The disk refuses cd02's `doses.jsonl` for two of its doses, then once more, then takes it
    again. A row refused keeps every later one of cd02's behind it, so the boundary's next write
    takes them all in their order; staff are told the record is caught up, with a `fault_cleared` row; the
    warning was said once while it failed, not at every boundary."""
    cage, service = _kiosk(tmp_path, {1: "cd02", 2: "cd02"})
    _lanes(service, cage, *ANIMALS)
    _refuse(monkeypatch, "cd02")
    _earn(service, "cd02")
    _boundary(service)
    _earn(service, "cd02")
    _boundary(service)
    assert len(_warnings(service, "could not be written")) == 1

    monkeypatch.undo()
    _refuse(monkeypatch, "cd02", times=1)
    _boundary(service)

    assert [(row["kind"], row["dose"]) for row in _doses(service, "cd02")] == [
        ("charged", 1), ("attributed", 1), ("charged", 2), ("attributed", 2)]
    (cleared,) = _log(service, "fault_cleared")
    assert "cd02" in cleared["why"] and _path(service, "cd02") in cleared["why"]
    assert (cleared["animal"], cleared["file"]) == ("cd02", _path(service, "cd02"))
    assert _warnings(service, "is written again, and caught up")
    assert len(_warnings(service, "could not be written")) == 1
    _boundary(service)
    assert len(_log(service, "fault_cleared")) == 1


def test_a_restart_that_cannot_read_an_animals_record_resumes_and_says_so(tmp_path, monkeypatch):
    """cd02's `doses.jsonl` cannot be read when `wlx taskd` starts again. The restart resumes the
    kiosk rather than holding it, and warns, naming cd02 and the file, that the record is not made
    whole; ab01's is mended as ever."""
    cage, service = _kiosk(tmp_path, {1: "cd02"})
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    _boundary(service)
    unreadable = _path(service, "cd02")
    rows = kiosk._log_rows

    def read(path):
        if str(path) == unreadable:
            raise PermissionError(13, "Permission denied")
        return rows(path)

    monkeypatch.setattr(kiosk, "_log_rows", read)
    again, _ = _restarted(cage)

    assert again.kiosk is not None and again.kiosk.held is None
    (said,) = _warnings(again, "could not be read at the restart")
    assert unreadable in said and "cd02" in said
