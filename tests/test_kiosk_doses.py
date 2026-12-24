"""**Dose attribution, and a kiosk dose turned into volume** (the kiosk plan's Task 11; the design §5.4a,
§5.5 and §5.9, items 6, 8, 10 and 12, the PI's welfare review in the UI on 2026-12-06):

- **Item 8.** Each dose records who earned it (`earned_by`), who drank it (`received_by`) and on
  what `basis`: `seen_drinking` -- the animal seen at the spout, by the camera or by a staff
  assertion -- or `credited_to_earner` when nobody was seen. A dose drunk by another animal is in
  both records, earned in the earner's and received in the drinker's, and counted once: received
  water is summed from the received side only, earned from the earned side only, so the session's
  received total is the pump's commanded total. Each animal's daily figures -- received while
  seen, received as credited, earned, and its floor beside them -- are kept per lab day
  (`welfare.Ledger`).
- **Item 10.** A staff-asserted drinker receives the dose, `staff_asserted` with who asserted it,
  bound when the dose is charged: an assertion made after a dose does not take it.
- **Item 6, as the PI changed it.** A manual reward names no animal: it is charged to the animal
  seen drinking it, or, with none seen, given anyway and recorded `unattributed` -- no animal's
  figures take it -- and listed for staff. A press gives three doses to start (the PI), a console
  setting.
- **Item 12.** A kiosk reward is a whole number of doses; its volume is that count times the
  calibrated volume of a dose from the pump's calibration record (revolutions per dose times uL per
  revolution), snapshotted into the kiosk's folder at its open. **No record, no conversion**: no
  lane opens and no manual reward is given, saying why; a dose count is never charged as mL.
- **A dose past the animal's ceiling is refused**, and each dose is held to the bound animal's own.
- **A manual press is capped** (the PI, 2026-12-06, asked in the UI: "Animal's reward limit") by the
  per-trial reward limit of the animal seen at the spout, or the smallest lane's when none is seen or
  the camera is unsure; past it, or with no lane's limit, refused, never trimmed. It strobes
  `MANUAL_REWARD` first, as a rig's press does (XC-644).
- **The kiosk's lanes have no daily figure from wl.works** (XC-438): `shortfall()` is `None`.

On the simulated cage (`tests/_cage.py`, whose pump's calibration is 2 x 46.5 uL a dose, not the
nominal 50 uL), each lane scripted to touch the target on each trial's second frame
(`test_kiosk_controls._scripted`) and turned by hand with the binding a boundary would give it.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

import _cage
from test_kiosk_controls import _scripted, _to
from test_kiosk_lanes import _bounds, _rows, _warnings
from test_kiosk_open import FIRST, _block, _kiosk_open, _service
from test_service import BY, _refused, _step
from wl_xcon import kiosk, link, taskd, welfare
from wl_xcon.bounds import Ceiling, Exceeded

ANIMALS = ("ab01", "cd02")
#: One dose of the cage's pump, in mL.
ML = _cage.ML_PER_DOSE
STAFF = _cage.STAFF


def _opened(tmp_path, drinks=None, *, animals=None, calibrated=True, touches=None, script=(),
            manual_doses=3):
    """A kiosk on a cage whose camera answers `drinks` (dose to drinker, `None` for nobody), its
    staff source over the camera as its identity (`identity.Asserted`), nobody at the screen unless
    `script` says otherwise; each lane opened from now on scripted to touch `touches`' window (the
    target by default); its manual press, `manual_doses`, set at its open as a console sets it."""
    cage = _cage.Cage(tmp_path, animals or [_cage.Animal(animal) for animal in ANIMALS],
                      list(script), drinks or {})
    service = _service(cage, calibrated=calibrated)
    service.identity = cage.asserted
    _step(service, _kiosk_open(kiosk=_block(manual_doses=manual_doses)))
    assert service.kiosk is not None
    _scripted(service, touches or {animal: "target" for animal in ANIMALS})
    return cage, service


def _lanes(service, cage, *animals):
    for animal in animals:
        assert service.kiosk.open_lane(animal, cage.clock.wall()) is not None, animal
    return [service.kiosk.lanes[animal] for animal in animals]


def _earn(service, animal: str, source: str = "camera", by=None) -> None:
    """One trial of `animal`'s lane, bound as a boundary binds it: the scripted touch earns its
    reward."""
    assert service.kiosk.turn(animal, kiosk.Binding(animal, source, by))


def _table(service, lane):
    """The size table `lane`'s trial pays from, as its session builds one at the boundary (the
    reward structure's Task 6): its task's sizes at the kiosk's calibration."""
    from wl_xcon.rewardrules import Pick
    from wl_xcon.sizes import build

    return build(lane.rewards, {}, lane.session.welfare.bounds,
                 Pick(lane.rewards.default, "default"),
                 ml_per_dose=service.kiosk.calibration.ml_per_dose)


def _boundary(service) -> None:
    """One boundary with nobody at the screen: no trial, and identity asked about every dose owed
    an answer."""
    service.kiosk.step()


def _attributed(service, dose: int) -> welfare.Attribution:
    (found,) = [a for a in service.kiosk.ledger.attributions() if a.dose == dose]
    return found


def _today(service, cage, animal: str) -> welfare.DayFigures:
    return service.kiosk.ledger.day(animal, welfare.lab_day(cage.clock.wall()))


# --- item 12: a dose is the calibrated volume ------------------------------------------------------


def test_a_one_dose_reward_charges_the_calibrated_volume_not_one_ml(tmp_path):
    """ab01's reward is one dose. The pump is commanded the record's volume of one dose, 2 x 46.5 uL
    = 0.093 mL -- not 1 mL, not a nominal 50 uL -- and ab01's lane is charged it, its trial's line
    saying so."""
    cage, service = _opened(tmp_path, {1: "ab01"})
    (a,) = _lanes(service, cage, "ab01")

    _earn(service, "ab01")

    assert cage.pump.delivered == [ML] and ML == 0.093
    assert a.session.welfare.commanded == ML and a.session.welfare.deliveries == 1
    lines = [json.loads(line) for line in (a.session.directory / "trials.jsonl").read_text()
             .splitlines()]
    assert lines[-1]["fluid_ml"] == ML


def test_the_calibration_record_is_snapshotted_into_the_kiosk_folder(tmp_path):
    """At the kiosk's open the pump's calibration record is read once and kept: a copy in
    `<sid>/kiosk/dose_calibration.json` and a `calibration` row saying the volume of a dose. A
    record changed afterwards changes nothing in this session."""
    cage, service = _opened(tmp_path)
    folder = cage.sessions / FIRST / "kiosk"

    snapshot = json.loads((folder / "dose_calibration.json").read_text())
    assert snapshot == _cage.CALIBRATION
    (row,) = _rows(cage, "calibration")
    assert row["ml_per_dose"] == ML and row["record"] == _cage.CALIBRATION and row["why"] is None
    assert service.kiosk.calibration.ml_per_dose == ML

    cage.dose_calibration.write_text(json.dumps({**_cage.CALIBRATION, "ul_per_revolution": 99.0}))
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    assert cage.pump.delivered == [ML]


def test_no_calibration_record_means_no_lane_and_no_manual_reward(tmp_path):
    """A kiosk opened with no calibration record opens, says so -- a `calibration` row and one
    warning -- and converts nothing: an arriving animal gets no lane, naming the record, and a
    manual reward is refused, naming it, with nothing given or charged. Never a guess of 50 uL."""
    cage, service = _opened(tmp_path, calibrated=False)

    (row,) = _rows(cage, "calibration")
    assert row["record"] is None and "calibration" in row["why"], row
    assert len([said for said in _warnings(service, "calibration")]) == 1
    assert not (cage.sessions / FIRST / "kiosk" / "dose_calibration.json").exists()
    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is None
    (refused,) = _rows(cage, "lane_refused", "ab01")
    assert "calibration" in refused["why"], refused

    frame = _step(service, link.ManualReward(by=BY))

    (why,) = _refused(frame)
    assert "calibration" in why and "no reward was given" in why, why
    with pytest.raises(kiosk.Uncalibrated, match="calibration"):
        service.kiosk.manual_reward(BY)
    assert cage.pump.delivered == [] and service.kiosk.ledger.attributions() == ()


def test_a_charge_with_no_calibration_is_refused_before_anything_is_given(tmp_path):
    """The charge itself holds the rule, whatever opened the lane: with the kiosk's calibration gone,
    a bound trial's reward is refused (`Uncalibrated`) before `Welfare.deliver`, nothing given,
    charged or counted. And no trial's size table is built without it (the reward structure's
    Task 6: a size in doses is turned into mL only by a calibration), so the lane's next trial is
    refused at its boundary (`Uncalibrated`), before it opens, and the lane stops, saying why."""
    cage, service = _opened(tmp_path)
    (a,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    paid, charged = list(cage.pump.delivered), a.session.welfare.commanded
    pending = service.kiosk.ledger.pending()
    service.kiosk.calibration = None
    binding = kiosk.Binding("ab01", "camera", None)
    service.kiosk.bound = binding

    with pytest.raises(kiosk.Uncalibrated):
        service.kiosk.charge(binding, "reward_correct")
    assert cage.pump.delivered == paid and a.session.welfare.commanded == charged
    assert service.kiosk.ledger.pending() == pending

    with pytest.raises(kiosk.Uncalibrated, match="sizes cannot be built"):
        _earn(service, "ab01")

    assert cage.pump.delivered == paid and a.session.welfare.commanded == charged
    assert service.kiosk.ledger.pending() == pending and a.state == kiosk.STOPPED


@pytest.mark.parametrize("record, says", [
    (None, "not JSON"),
    ({**_cage.CALIBRATION, "ul_per_revolution": 0.0}, "ul_per_revolution"),
    ({**_cage.CALIBRATION, "ul_per_revolution": "50"}, "ul_per_revolution"),
    ({**_cage.CALIBRATION, "revolutions_per_dose": 0}, "revolutions_per_dose"),
    ({**_cage.CALIBRATION, "revolutions_per_dose": 5}, "revolutions_per_dose"),
    ({**_cage.CALIBRATION, "revolutions_per_dose": 1.5}, "revolutions_per_dose"),
    ({**_cage.CALIBRATION, "measured_on": "last week"}, "measured_on"),
    ({**_cage.CALIBRATION, "fluid": ""}, "fluid"),
    ({key: value for key, value in _cage.CALIBRATION.items() if key != "tube_batch"},
     "tube_batch"),
    ({**_cage.CALIBRATION, "ul_per_dose": 50.0}, "ul_per_dose"),
])
def test_a_calibration_record_that_cannot_be_read_converts_nothing(tmp_path, record, says):
    """A record that is not one -- not JSON, a volume that is not a positive number, revolutions per
    dose outside wl-juicer's 1 to 4, a date that is not one, a field missing, empty or unknown -- is
    refused by name, and the kiosk converts nothing, as with no record at all."""
    path = tmp_path / "record.json"
    path.write_text("{" if record is None else json.dumps(record))

    with pytest.raises(ValueError, match=says):
        kiosk.read_dose_calibration(path)

    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    cage.dose_calibration.write_text(path.read_text())
    service = _service(cage)
    _step(service, _kiosk_open())
    (row,) = _rows(cage, "calibration")
    assert row["record"] is None and says in row["why"], row
    assert service.kiosk.calibration is None


# --- item 8: who earned it, who drank it -----------------------------------------------------------


def test_a_dose_drunk_by_its_earner_is_seen_drinking(tmp_path):
    """ab01 earns a dose and the camera sees ab01 drink it: at the next boundary the dose is
    attributed, earned by and received by ab01, `seen_drinking`, by the camera; ab01's day has it
    received while seen and earned, its floor beside them."""
    cage, service = _opened(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")

    _earn(service, "ab01")
    assert service.kiosk.ledger.pending() == (1,)
    _boundary(service)

    assert service.kiosk.ledger.pending() == ()
    assert _attributed(service, 1) == welfare.Attribution(
        dose=1, earned_by="ab01", received_by="ab01", basis="seen_drinking",
        identity_source="camera", asserted_by=None)
    assert _today(service, cage, "ab01") == welfare.DayFigures(
        received_seen_ml=ML, received_credited_ml=0.0, earned_ml=ML, floor_ml=250.0)


def test_a_dose_nobody_was_seen_drinking_is_credited_to_the_earner(tmp_path):
    """The camera sees nobody drink ab01's dose: it is credited to ab01, the earner,
    `credited_to_earner`, with the binding's source; ab01's day has it received as credited, not
    as seen."""
    cage, service = _opened(tmp_path, {1: None})
    _lanes(service, cage, "ab01")

    _earn(service, "ab01")
    _boundary(service)

    assert _attributed(service, 1) == welfare.Attribution(
        dose=1, earned_by="ab01", received_by="ab01", basis="credited_to_earner",
        identity_source="camera", asserted_by=None)
    assert _today(service, cage, "ab01") == welfare.DayFigures(
        received_seen_ml=0.0, received_credited_ml=ML, earned_ml=ML, floor_ml=250.0)


def test_a_dose_drunk_by_another_animal_is_in_both_records_and_counted_once(tmp_path):
    """ab01 earns dose 1 and cd02 drinks it; ab01 drinks its dose 2; nobody is seen drinking dose 3.
    ab01's figures: earned three doses, received one seen and one credited; cd02's: received one,
    earned none. Summed over the animals, received equals earned equals the pump's commanded total,
    each dose counted once -- and the kiosk's end, or a second attribution, counts none again."""
    cage, service = _opened(tmp_path, {1: "cd02", 2: "ab01", 3: None})
    _lanes(service, cage, "ab01")

    for _ in range(3):
        _earn(service, "ab01")
    _boundary(service)

    first = _attributed(service, 1)
    assert (first.earned_by, first.received_by, first.basis) == ("ab01", "cd02", "seen_drinking")
    a, b = _today(service, cage, "ab01"), _today(service, cage, "cd02")
    assert (a.earned_ml, a.received_seen_ml, a.received_credited_ml) == (3 * ML, ML, ML)
    assert (b.earned_ml, b.received_seen_ml, b.received_credited_ml) == (0.0, ML, 0.0)
    pumped = sum(cage.pump.delivered)
    assert a.received_seen_ml + a.received_credited_ml + b.received_seen_ml == pytest.approx(pumped)
    assert a.earned_ml + b.earned_ml == pytest.approx(pumped)
    assert service.kiosk.ledger.charged_ml() == pytest.approx(pumped)

    with pytest.raises(Exceeded, match="once"):
        service.kiosk.ledger.attributed(first)
    service.kiosk.end(BY)
    assert _today(service, cage, "ab01") == a and _today(service, cage, "cd02") == b
    assert len(service.kiosk.ledger.attributions()) == 3


def test_a_staff_asserted_drinker_receives_the_dose_marked_staff_asserted(tmp_path):
    """While a staff member asserts ab01 is at the kiosk, ab01's trial earns a dose: it is received by
    ab01, `seen_drinking` by `staff_asserted`, naming who asserted it -- bound when the dose was
    charged, so the assertion ending before identity is next asked, and the camera saying cd02 drank
    it, change nothing."""
    cage, service = _opened(tmp_path, {1: "cd02"})
    _lanes(service, cage, "ab01")
    cage.asserted.enroll(True, STAFF)
    cage.asserted.assert_("ab01", STAFF)

    _earn(service, "ab01", "staff_asserted", STAFF)
    cage.asserted.end(STAFF)
    _boundary(service)

    assert _attributed(service, 1) == welfare.Attribution(
        dose=1, earned_by="ab01", received_by="ab01", basis="seen_drinking",
        identity_source="staff_asserted", asserted_by=STAFF)
    assert _today(service, cage, "ab01").received_seen_ml == ML
    assert _today(service, cage, "cd02").received_seen_ml == 0.0


def test_an_assertion_made_after_a_dose_does_not_take_it(tmp_path):
    """ab01 earns a dose with no assertion, and the camera has not answered for it. A staff member
    then asserts cd02: the dose is not handed to cd02 by an assertion that did not hold when it was
    charged; it waits for the camera, and at the kiosk's end, unanswered, it is credited to ab01."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")

    _earn(service, "ab01")
    cage.asserted.enroll(True, STAFF)
    cage.asserted.assert_("cd02", STAFF)
    _boundary(service)

    # The boundary may run cd02's own trial under the assertion (a dose of its own); dose 1 waits.
    assert 1 in service.kiosk.ledger.pending()
    service.kiosk.end(BY)
    assert _attributed(service, 1) == welfare.Attribution(
        dose=1, earned_by="ab01", received_by="ab01", basis="credited_to_earner",
        identity_source="camera", asserted_by=None)


def test_an_animal_with_no_lane_still_receives_what_it_drinks(tmp_path):
    """cd02 is enrolled with no bounds: it gets no lane and no trials (Review Focus 5), and still the
    dose of ab01's it is seen drinking is received by cd02 -- in cd02's figures, with no floor beside
    them -- and earned by ab01."""
    cage, service = _opened(tmp_path, {1: "cd02"},
                            animals=[_cage.Animal("ab01"), _cage.Animal("cd02", bounds=False)])
    _lanes(service, cage, "ab01")
    assert service.kiosk.open_lane("cd02", cage.clock.wall()) is None

    _earn(service, "ab01")
    _boundary(service)

    assert _today(service, cage, "cd02") == welfare.DayFigures(
        received_seen_ml=ML, received_credited_ml=0.0, earned_ml=0.0, floor_ml=None)
    assert _today(service, cage, "ab01").earned_ml == ML
    assert _today(service, cage, "ab01").received_seen_ml == 0.0


def test_a_dose_identity_never_answered_is_credited_to_its_earner_at_the_end(tmp_path):
    """The camera never answers for ab01's dose: it waits, boundary after boundary, and the kiosk's
    end credits it to ab01, once."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")

    _earn(service, "ab01")
    for _ in range(3):
        _boundary(service)
    assert service.kiosk.ledger.pending() == (1,)

    service.kiosk.end(BY)

    assert service.kiosk.ledger.pending() == ()
    assert _attributed(service, 1).basis == "credited_to_earner"
    assert _today(service, cage, "ab01").received_credited_ml == ML


# --- the ceiling ------------------------------------------------------------------------------------


def test_a_dose_past_the_animals_ceiling_is_refused(tmp_path, monkeypatch):
    """A bounds file whose reward is past its own maximum gets no lane, naming it; and a reward past
    the maximum reaching the charge -- from a table built wrong -- is refused there
    (`Exceeded`) before anything is given, charged or counted."""
    cage, service = _opened(tmp_path)
    _bounds(cage, "cd02", '"reward_correct": Ceiling(value=4, maximum=3, unit="doses")')
    assert service.kiosk.open_lane("cd02", cage.clock.wall()) is None
    (row,) = _rows(cage, "lane_refused", "cd02")
    assert "maximum" in row["why"], row

    (a,) = _lanes(service, cage, "ab01")
    a.session.welfare.bounds.ceilings["reward_correct"] = Ceiling(3, 3, "doses")
    # Every amount is capped as its trial's table is built (the reward structure's Task 5), so a
    # dose past the maximum reaches the charge only from a wrong table: one is made here.
    built = taskd.Session._size_table

    def wrong(self, task, at):
        built(self, task, at)
        entry = self.table.named["reward_correct"]
        self.table = dataclasses.replace(self.table, named={
            **self.table.named,
            "reward_correct": dataclasses.replace(entry, doses=4, ml=4 * ML)})

    monkeypatch.setattr(taskd.Session, "_size_table", wrong)

    with pytest.raises(Exceeded, match="maximum"):
        _earn(service, "ab01")

    assert cage.pump.delivered == [] and a.session.welfare.commanded == 0.0
    assert service.kiosk.ledger.charged_ml() == 0.0


def test_each_dose_is_held_to_the_bound_animals_own_ceiling(tmp_path):
    """A reward of 4 doses is within cd02's ceiling (5) and past ab01's (2): sent to each, ab01's is
    refused and cd02's applies. ab01's trial is charged its own one dose, to ab01; cd02's its four,
    to cd02."""
    cage, service = _opened(tmp_path)
    _bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=2, unit="doses")')
    _bounds(cage, "cd02", '"reward_correct": Ceiling(value=1, maximum=5, unit="doses")')
    a, b = _lanes(service, cage, "ab01", "cd02")

    _step(service, _to("ab01", link.SetParameter("reward_correct", 4.0, BY)),
          _to("cd02", link.SetParameter("reward_correct", 4.0, BY)))
    _earn(service, "ab01")
    _earn(service, "cd02")

    assert len(a.session.refusals) == 1 and b.session.refusals == []
    assert cage.pump.delivered == [ML, 4 * ML]
    assert a.session.welfare.commanded == ML and b.session.welfare.commanded == 4 * ML
    assert _today(service, cage, "ab01").earned_ml == ML
    assert _today(service, cage, "cd02").earned_ml == 4 * ML


# --- item 6, as changed: the manual reward ------------------------------------------------------------


def test_a_manual_reward_gives_three_doses_charged_to_whoever_is_seen_drinking_them(tmp_path):
    """A press gives three doses to start (the PI), at the spout, naming no animal: the pump is
    commanded three doses' volume, no lane's `Welfare` is charged, and the animal seen drinking it,
    cd02, receives it -- earned by nobody -- with a `manual_reward` row saying who pressed."""
    cage, service = _opened(tmp_path, {1: "cd02"})
    a, b = _lanes(service, cage, "ab01", "cd02")
    assert kiosk.Settings().manual_doses == 3

    _step(service, link.ManualReward(by=BY))
    _boundary(service)

    assert cage.pump.delivered == [3 * ML]
    assert a.session.welfare.commanded == b.session.welfare.commanded == 0.0
    assert _attributed(service, 1) == welfare.Attribution(
        dose=1, earned_by=None, received_by="cd02", basis="seen_drinking",
        identity_source="camera", asserted_by=None)
    assert _today(service, cage, "cd02") == welfare.DayFigures(
        received_seen_ml=3 * ML, received_credited_ml=0.0, earned_ml=0.0, floor_ml=250.0)
    (row,) = _rows(cage, "manual_reward")
    assert (row["dose"], row["doses"], row["ml"]) == (1, 3, 3 * ML), row
    assert row["by"] == {"kind": "box", "name": "jake"}


def test_a_manual_reward_nobody_is_seen_drinking_is_unattributed_and_listed_for_staff(tmp_path):
    """Nobody is seen drinking the press's doses: they were given anyway, and are recorded
    `unattributed` -- `received_by` empty -- in no animal's figures, listed for staff
    (`Ledger.unattributed`) and warned once on the console, naming the dose."""
    cage, service = _opened(tmp_path, {1: None})
    _lanes(service, cage, "ab01")

    _step(service, link.ManualReward(by=BY))
    _boundary(service)

    assert cage.pump.delivered == [3 * ML]
    unattributed = welfare.Attribution(dose=1, earned_by=None, received_by=None,
                                       basis="unattributed", identity_source=None,
                                       asserted_by=None)
    assert _attributed(service, 1) == unattributed
    assert service.kiosk.ledger.unattributed() == (unattributed,)
    for animal in ANIMALS:
        figures = _today(service, cage, animal)
        assert figures.received_seen_ml == figures.received_credited_ml == figures.earned_ml == 0.0
    warned = [control.said for control in service.controls
              if control.kind == "warning" and "unattributed" in control.said]
    assert len(warned) == 1 and "dose 1" in warned[0], warned


def test_the_manual_press_is_a_console_setting(tmp_path):
    """The press's dose count is a kiosk setting, three to start: a whole number from 1, anything
    else refused; set to five at the kiosk's open, as a console sets it (XC-643), a press gives five
    doses."""
    for bad in (0, -1, 2.5, True, float("nan")):
        with pytest.raises(ValueError, match="manual_doses"):
            kiosk.Settings(manual_doses=bad)
    cage, service = _opened(tmp_path, {1: "ab01"}, manual_doses=5)
    # A press is capped by a lane's per-trial reward limit (the PI, 2026-12-06): ab01's is 5.
    _bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=5, unit="doses")')
    _lanes(service, cage, "ab01")

    assert service.kiosk.manual_reward(BY) == 5 * ML

    assert cage.pump.delivered == [5 * ML]


def test_a_manual_reward_under_a_staff_assertion_is_received_by_the_asserted_animal(tmp_path):
    """While a staff member asserts ab01 is at the kiosk, a manual reward is received by ab01,
    `staff_asserted`, naming who asserted it, bound when it was given."""
    cage, service = _opened(tmp_path, {1: "cd02"})
    _lanes(service, cage, "ab01", "cd02")
    cage.asserted.enroll(True, STAFF)
    cage.asserted.assert_("ab01", STAFF)

    service.kiosk.manual_reward(BY)
    cage.asserted.end(STAFF)
    _boundary(service)

    assert _attributed(service, 1) == welfare.Attribution(
        dose=1, earned_by=None, received_by="ab01", basis="seen_drinking",
        identity_source="staff_asserted", asserted_by=STAFF)


# --- the manual press's cap (the PI, 2026-12-06, asked in the UI: "Animal's reward limit") ---------
#
# A press can never exceed the per-trial reward limit -- `reward_correct`'s maximum, in doses -- of
# the animal seen at the spout; with nobody seen, or the camera unsure which, the smallest such limit
# among the kiosk's lanes; with no lane holding one, refused. A press above its cap is refused with a
# reason, never trimmed. And it strobes `MANUAL_REWARD` first, as a rig's does (XC-644).


def _capped(tmp_path, script=(), *, doses: int, ab01: int = 2, cd02: int = 5):
    """A kiosk whose ab01 and cd02 have lanes with per-trial reward limits of `ab01` and `cd02`
    doses, its camera playing `script`, a press giving `doses`, set at the kiosk's open as a
    console sets it (XC-643)."""
    cage, service = _opened(tmp_path, script=script, manual_doses=doses)
    _bounds(cage, "ab01", f'"reward_correct": Ceiling(value=1, maximum={ab01}, unit="doses")')
    _bounds(cage, "cd02", f'"reward_correct": Ceiling(value=1, maximum={cd02}, unit="doses")')
    _lanes(service, cage, "ab01", "cd02")
    return cage, service


def _press(service, cage, seconds: float) -> float:
    """A press on the kiosk at `seconds` on the cage's clock."""
    cage.clock.advance(max(0.0, seconds - cage.clock()))
    return service.kiosk.manual_reward(BY)


def _refused_press(service, cage, seconds: float, *says: str) -> None:
    """A press at `seconds` refused (`kiosk.ManualRefused`), saying each of `says` and that nothing
    was given; and nothing was: no dose pumped, charged or strobed, and no `manual_reward` row."""
    pumped, codes = list(cage.pump.delivered), list(cage.card.codes)
    charged, rows = service.kiosk.ledger.charged_ml(), len(_rows(cage, "manual_reward"))
    with pytest.raises(kiosk.ManualRefused) as refused:
        _press(service, cage, seconds)
    why = str(refused.value)
    for said in says + ("no reward was given",):
        assert said in why, why
    assert cage.pump.delivered == pumped and cage.card.codes == codes
    assert service.kiosk.ledger.charged_ml() == charged
    assert len(_rows(cage, "manual_reward")) == rows


def test_a_manual_press_is_capped_by_the_reward_limit_of_the_animal_seen(tmp_path):
    """cd02 at the spout: a press of 4 doses is within its limit (5), though past ab01's (2), and is
    given, its row saying the cap and whose it is. ab01 at the spout: the same press is past ab01's
    limit and refused, naming it."""
    cage, service = _capped(tmp_path, [_cage.arrive(1.0, "cd02"), _cage.swap(3.0, "ab01")],
                            doses=4)

    assert _press(service, cage, 2.0) == 4 * ML

    (row,) = _rows(cage, "manual_reward")
    assert (row["doses"], row["cap"], row["cap_of"], row["seen"]) == (4, 5, "cd02", "cd02"), row
    _refused_press(service, cage, 4.0, "4 doses is past ab01's per-trial reward limit of 2")
    assert cage.pump.delivered == [4 * ML]


def test_a_manual_press_with_nobody_seen_is_capped_by_the_smallest_lanes_limit(tmp_path):
    """Nobody at the spout: the cap is the smallest limit among the lanes, ab01's 2, so a press of 3
    is refused naming it, and through the console too, nothing given; a press of 2 is given."""
    cage, service = _capped(tmp_path, doses=3)

    _refused_press(service, cage, 1.0, "3 doses is past ab01's per-trial reward limit of 2")
    (why,) = _refused(_step(service, link.ManualReward(by=BY)))
    assert "per-trial reward limit" in why and "no reward was given" in why, why
    assert cage.pump.delivered == []

    service.kiosk.settings = dataclasses.replace(service.kiosk.settings, manual_doses=2)
    assert _press(service, cage, 2.0) == 2 * ML
    (row,) = _rows(cage, "manual_reward")
    assert (row["cap"], row["cap_of"], row["seen"]) == (2, "ab01", None), row


def test_a_manual_press_the_camera_cannot_place_is_capped_by_the_smallest_lanes_limit(tmp_path):
    """cd02 seen below the threshold, then several faces, then an unknown one: the camera cannot
    tell which animal is at the spout, so the cap is the smallest limit, ab01's 2, and a press of 4
    -- within cd02's 5, given while cd02 is seen at the threshold -- is refused each time."""
    cage, service = _capped(tmp_path, [_cage.arrive(1.0, "cd02"), _cage.unsure(2.0, 2.0),
                                       _cage.several(5.0), _cage.unknown(7.0)], doses=4)

    assert _press(service, cage, 1.5) == 4 * ML
    for seconds in (3.0, 6.0, 8.0):
        _refused_press(service, cage, seconds, "ab01's per-trial reward limit of 2")
    assert cage.pump.delivered == [4 * ML]


def test_a_manual_press_under_a_staff_assertion_is_capped_by_the_asserted_animals_limit(tmp_path):
    """A staff assertion stands for the camera (item 10): cd02 asserted, a press of 4 is within its
    limit and given."""
    cage, service = _capped(tmp_path, doses=4)
    cage.asserted.enroll(True, STAFF)
    cage.asserted.assert_("cd02", STAFF)

    assert _press(service, cage, 1.0) == 4 * ML
    (row,) = _rows(cage, "manual_reward")
    assert (row["cap_of"], row["seen"]) == ("cd02", "cd02"), row


def test_a_manual_press_past_its_cap_is_refused_never_trimmed(tmp_path):
    """ab01 at the spout, its limit 3 (the cage's): a press of 4 is refused whole -- not trimmed to
    3, nothing pumped, charged, strobed or attributed -- and a press of 3 is given whole."""
    cage, service = _capped(tmp_path, [_cage.arrive(1.0, "ab01")], doses=4, ab01=3)

    _refused_press(service, cage, 2.0, "4 doses is past ab01's per-trial reward limit of 3")
    assert cage.pump.delivered == [] and service.kiosk.ledger.pending() == ()

    service.kiosk.settings = dataclasses.replace(service.kiosk.settings, manual_doses=3)
    assert _press(service, cage, 3.0) == 3 * ML
    assert cage.pump.delivered == [3 * ML] and service.kiosk.ledger.pending() == (1,)


def test_a_manual_press_with_no_lane_to_cap_it_is_refused(tmp_path):
    """No lane open, so no animal's limit to cap a press by: refused, saying so, through the console
    and at the kiosk, nothing given."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(1.0, "ab01")])

    (why,) = _refused(_step(service, link.ManualReward(by=BY)))
    assert "no lane" in why and "no reward was given" in why, why
    _refused_press(service, cage, 2.0, "no lane")
    assert cage.pump.delivered == [] and service.kiosk.ledger.pending() == ()


def test_a_manual_reward_strobes_MANUAL_REWARD_before_the_pump_runs(tmp_path):
    """XC-644: a press strobes the allocation's `MANUAL_REWARD` on the kiosk's shared card, through
    its word log, before the pump runs -- as a rig's does -- and its row says the code."""
    cage, service = _capped(tmp_path, doses=2)
    code = service.allocation.code_for("MANUAL_REWARD")
    before, logged = len(cage.card.codes), service.kiosk._words.sent
    strobed_by_then = []
    deliver = cage.pump.deliver

    def pumped(ml: float) -> None:
        strobed_by_then.append(list(cage.card.codes[before:]))
        deliver(ml)

    cage.pump.deliver = pumped

    _press(service, cage, 1.0)

    assert strobed_by_then == [[code]] and cage.card.codes[before:] == [code]
    assert service.kiosk._words.sent == logged + 1
    (row,) = _rows(cage, "manual_reward")
    assert row["event_code"] == code, row


def test_a_manual_reward_with_no_MANUAL_REWARD_code_is_refused(tmp_path):
    """An allocation giving `MANUAL_REWARD` no code: the recording could not show the press, so it
    is refused, saying so, nothing given -- as a rig's is."""
    cage, service = _capped(tmp_path, doses=2)
    service.kiosk.parts = dataclasses.replace(service.kiosk.parts, manual_code=None)

    _refused_press(service, cage, 1.0, "MANUAL_REWARD")


# --- XC-438 ---------------------------------------------------------------------------------------


def test_shortfall_is_none_cage_side(tmp_path):
    """A kiosk lane has no figure of the day's earlier water from wl.works (XC-438), so its day is
    uncountable, as S13 §4 rules: `shortfall()` is `None`, before a dose and after one."""
    cage, service = _opened(tmp_path, {1: "ab01"})
    (a,) = _lanes(service, cage, "ab01")
    assert a.session.welfare.shortfall() is None

    _earn(service, "ab01")

    assert a.session.welfare.commanded == ML and a.session.welfare.shortfall() is None


def test_a_charge_is_refused_unless_the_bound_lane_is_running(tmp_path):
    """The binding of the trial in flight is not enough: its animal must have a lane, and the lane
    must be running. A charge with that binding to an animal with no lane, or to a paused or stopped
    lane, is refused (`Unbound`), nothing given or charged; the same charge to the running lane is
    given."""
    cage, service = _opened(tmp_path)
    (a,) = _lanes(service, cage, "ab01")
    laneless = kiosk.Binding("cd02", "camera", None)
    service.kiosk.bound = laneless
    with pytest.raises(kiosk.Unbound):
        service.kiosk.charge(laneless, "reward_correct")
    binding = kiosk.Binding("ab01", "camera", None)
    service.kiosk.bound = binding

    for state in (kiosk.PAUSED, kiosk.STOPPED):
        a.state = state
        with pytest.raises(kiosk.Unbound):
            service.kiosk.charge(binding, "reward_correct")
    assert cage.pump.delivered == [] and service.kiosk.ledger.pending() == ()

    a.state = kiosk.RUNNING
    a.session.table = _table(service, a)
    assert service.kiosk.charge(binding, "reward_correct") == ML


def test_an_ended_kiosk_charges_nothing(tmp_path):
    """Once the kiosk has ended, a charge is refused as such, whatever binding it carries."""
    cage, service = _opened(tmp_path)
    (a,) = _lanes(service, cage, "ab01")
    binding = kiosk.Binding("ab01", "camera", None)
    service.kiosk.end(BY)
    service.kiosk.bound = binding
    a.state = kiosk.RUNNING

    with pytest.raises(RuntimeError, match="ended"):
        service.kiosk.charge(binding, "reward_correct")
    assert cage.pump.delivered == []


def test_a_dose_credited_to_its_earner_keeps_the_bindings_source(tmp_path):
    """A trial bound by a staff assertion that no longer holds when its dose is given, and nobody
    seen drinking it: the dose is credited to its earner as the binding knew it -- `staff_asserted`,
    with who asserted it (item 10)."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, "ab01")

    _earn(service, "ab01", source="staff_asserted", by=STAFF)
    service.kiosk.end(BY)

    assert _attributed(service, 1) == welfare.Attribution(
        dose=1, earned_by="ab01", received_by="ab01", basis="credited_to_earner",
        identity_source="staff_asserted", asserted_by=STAFF)
