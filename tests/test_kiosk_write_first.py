"""**A dose is on the disk before the pump is told** (the kiosk design §5.5a; the PI, 2026-12-13,
asked in the UI: a killed program or a power cut in the middle of a trial must not lose the record
of water the animal may have drunk).

- **Killed at every step of a dose**, earned or pressed, a real process by SIGKILL
(`_kiosk_killed`),
  the restart finds each dose the pump gave, once: with its outcome where its row was written, and
  uncertain where it was not -- charged, earned, never received, named beside the received figure on
  the page, in the session log, the listing and `/health`. Killed again inside that restart, the
  same.
- **The sync comes before the send**, held by the order of the calls, since a power cut cannot be
  played. A dose the disk refuses, at the write or at the sync, is not given, and staff are told
  why.
- **A trial's frames wait for none of it**, and a dose the disk has not taken in time is withdrawn,
never
  sent later.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import _cage
import _kiosk_killed as killed
from _disk import Disk, files_named, rows_of
from test_kiosk_doses import ANIMALS, ML, _boundary, _earn, _lanes, _opened, _scripted
from test_kiosk_open import FIRST, _block, _kiosk_open
from test_service import BY, _end, _refused, _step
from wl_xcon import codelog, dosing, health, kiosk, link, listing, record, web

DAY = "2027-01-14"
INTENTS = "dose_intents.jsonl"


def _log(root: Path, name: str = "session.jsonl") -> list[dict]:
    rows = []
    path = root / "sessions" / FIRST / "kiosk" / name
    for line in path.read_text().splitlines() if path.exists() else ():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass  # a line the kill tore
    return rows


def _die(root: Path, what: str, kind: str, stage: str) -> None:
    """A process that dies at `stage`; that it died by SIGKILL, and not some other way."""
    ended = subprocess.run([sys.executable, killed.__file__, str(root), what, kind, stage],
                           capture_output=True, text=True, timeout=120,
                           env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    assert ended.returncode == -9, (stage, ended.returncode, ended.stderr[-2000:])


def _again(root: Path):
    """`wlx taskd` started again after the kill, its first pass taken."""
    cage, service = killed.on(root, wall=_cage.WALL + 1200.0, again=True)
    frame = _step(service)
    assert service.kiosk is not None and service.kiosk.held is None, service.kiosk.held
    return cage, service, frame


def _row(service, animal: str):
    (row,) = [row for row in service.kiosk.frame().lanes if row.animal == animal]
    return row


def _by_dose(rows: list[dict], kind: str) -> dict[int, dict]:
    found = [row for row in rows if row["kind"] == kind]
    by_dose = {row["dose"]: row for row in found}
    assert len(by_dose) == len(found), f"a dose has two {kind} rows"
    return by_dose


def _checked(root: Path, kind: str, *, recorded: bool, uncertain: bool) -> None:
    """**After a kill on dose 2, the records against the pump**: the dose is there or not, uncertain
    or not, once, in every place that says who got what water; and still so after another
    restart."""
    doses = 3 if kind == "press" else 1
    _cage_, service, frame = _again(root)
    for _ in range(2):
        rows = _log(root)
        charged, attributed = _by_dose(rows, "charged"), _by_dose(rows, "attributed")
        assert set(charged) == set(attributed) == ({1, 2} if recorded else {1})
        assert "pump_raised" not in charged[1] and attributed[1]["received_by"] == "cd02"
        sure = [row["ml"] for row in charged.values() if not row.get("pump_raised")]
        gave = killed.pumped(root)
        assert len(gave) <= len(charged), "the pump gave a dose no record holds"
        assert sum(sure) <= sum(gave) + 1e-9, "a dose the pump did not give is counted as received"
        if not uncertain:
            assert sure == pytest.approx(gave)
        ledger = service.kiosk.ledger
        assert ledger.pending() == ()
        assert ledger.charged_ml() == pytest.approx(ML + (doses * ML if recorded else 0.0))
        if recorded:
            row = charged[2]
            assert (row["doses"], row["ml"], row["lab_day"]) == (doses, pytest.approx(doses * ML),
                                                                 DAY)
            assert row["at"] == pytest.approx(_cage.WALL + 5.0, abs=10.0), "the dose's own instant"
            assert row["earned_by"] == (None if kind == "press" else "ab01")
            assert (row.get("uncertain") is True) is uncertain
            if uncertain:
                assert row["pump_raised"] is True
                assert row["trial_number"] == (None if kind == "press" else 2)
                assert attributed[2]["uncertain"] is True
                assert attributed[2]["basis"] == ("unattributed" if kind == "press"
                                                  else "credited_to_earner")
        figures = service.kiosk.day_figures("ab01", DAY)
        earned = ML if kind == "press" or not recorded else 2 * ML
        assert figures.earned_ml == pytest.approx(earned)
        received = ML if recorded and not uncertain and kind == "earned" else 0.0
        assert figures.received_seen_ml + figures.received_credited_ml == pytest.approx(received)
        shown = _row(service, "ab01")
        assert shown.uncertain_ml == pytest.approx(ML if uncertain and kind == "earned" else 0.0)
        assert shown.pump_raised_ml == 0.0
        presses = [row for row in rows if row["kind"] == "manual_reward"]
        assert len(presses) == (1 if recorded and kind == "press" else 0)
        own = root / "sessions" / FIRST / "ab01" / "xcon" / "doses.jsonl"
        filed = [json.loads(line) for line in own.read_text().splitlines()]
        assert (sorted((line["kind"], line["dose"]) for line in filed)
                == sorted([("charged", 1), ("attributed", 1)]
                          + ([("charged", 2), ("attributed", 2)]
                             if recorded and kind == "earned" else [])))
        _cage_, service, frame = _again(root)
    # The kiosk goes on from there: the next dose has a number of its own, and the End closes the
    # day.
    _scripted(service, {animal: "target" for animal in ANIMALS})
    _lanes(service, _cage_, "ab01")
    _earn(service, "ab01")
    _step(service, _end(returned=None))
    assert service.kiosk is None
    charged = _by_dose(_log(root), "charged")
    assert len(charged) == (3 if recorded else 2) and len(killed.pumped(root)) <= len(charged)
    entry = listing.Listing(root / "sessions").entry(FIRST)
    assert all(day["day_closed"] for day in entry["days"])


@pytest.mark.parametrize("kind", ["earned", "press"])
@pytest.mark.parametrize("stage", list(killed.STAGES))
def test_a_dose_killed_at_every_step_is_found_at_the_restart_once(tmp_path, stage, kind):
    """The process is killed at `stage` of its second dose. Before the dose's line is whole the pump
    has not run and there is no dose; from then until its `charged` row is whole it is uncertain;
    after, it is the dose it was."""
    _die(tmp_path, "open", kind, stage)
    gave = killed.pumped(tmp_path)
    assert len(gave) == (2 if killed.STAGES[stage] else 1), "the kill fell somewhere else"
    order = list(killed.STAGES)
    _checked(tmp_path, kind,
             recorded=order.index(stage) >= order.index("before the sync"),
             uncertain=(order.index("before the sync") <= order.index(stage)
                        <= order.index("half the charged row")))


@pytest.mark.parametrize("kind", ["earned", "press"])
@pytest.mark.parametrize("stage", killed.RESTARTS)
def test_a_kill_inside_the_restart_that_finds_a_dose_leaves_it_one_uncertain_dose(tmp_path, stage,
                                                                                  kind):
    """The first kill falls after the send; the second at `stage` of the restart's own rows for
    it."""
    _die(tmp_path, "open", kind, "sent")
    _die(tmp_path, "restart", kind, stage)
    _checked(tmp_path, kind, recorded=True, uncertain=True)


# --- the order, and what never waits
# -----------------------------------------------------------------


class _Order:
    """The calls that put a dose on the disk and then to the pump, in the order they were made."""

    def __init__(self, monkeypatch) -> None:
        self.calls: list[tuple] = []
        append, sync = codelog.append_lines, os.fsync

        def append_lines(path, text):
            if Path(path).name == INTENTS:
                self.calls.append(("written", json.loads(text)["dose"]))
            append(path, text)

        def fsync(handle):
            sync(handle)
            self.calls.append(("synced", os.fstat(handle).st_ino))

        monkeypatch.setattr(codelog, "append_lines", append_lines)
        monkeypatch.setattr(os, "fsync", fsync)

    def pump(self, pump) -> None:
        deliver = pump.deliver

        def delivered(ml):
            self.calls.append(("given", ml))
            deliver(ml)

        pump.deliver = delivered

    def of_dose(self, intents: Path) -> list[str]:
        """The steps from the last dose written on, the syncs of other files left out."""
        node = intents.stat().st_ino
        steps = [what for what, which in self.calls if what != "synced" or which == node]
        return steps[len(steps) - 1 - steps[::-1].index("written"):]


@pytest.mark.parametrize("threaded", [False, True])
def test_a_dose_is_written_and_synced_before_the_pump_is_asked(tmp_path, monkeypatch, threaded):
    """Earned and pressed, with the thread a kiosk's computer has and without: written, synced,
    given, in that order, each once. And the file, with the folders that hold it, synced as the
    kiosk opens."""
    monkeypatch.setattr(_cage.Pump, "threaded", threaded)
    order = _Order(monkeypatch)
    cage, service = _opened(tmp_path, {})
    folder = cage.sessions / FIRST / "kiosk"
    opened = {which for what, which in order.calls if what == "synced"}
    assert {path.stat().st_ino for path in (folder / INTENTS, folder, folder.parent,
                                            cage.sessions, folder / "session.jsonl",
                                            folder / kiosk.DOSE_CALIBRATION)} <= opened
    order.pump(cage.pump)
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    assert order.of_dose(folder / INTENTS) == ["written", "synced", "given"]
    service.kiosk.manual_reward(BY)
    assert order.of_dose(folder / INTENTS) == ["written", "synced", "given"]
    assert [row["dose"] for row in _log(tmp_path, INTENTS)] == [1, 2]
    assert cage.pump.delivered == [ML, pytest.approx(3 * ML)]
    if not threaded:
        # And what became of them: the session log, synced at the next boundary, and not at one it
        # gained nothing before.
        order.calls.clear()
        _boundary(service)
        assert ("synced", (folder / "session.jsonl").stat().st_ino) in order.calls
        order.calls.clear()
        _boundary(service)
        assert order.calls == []
    service.shutdown()


def test_the_bridge_is_sent_a_dose_only_once_it_is_synced(tmp_path, monkeypatch):
    """The same through the USB bridge's own port: at the instant the board hears of a dose, its
    line is on the disk and synced, and the 0.1 s its answer may take is counted from the send."""
    from test_bridge import _bridged

    order = _Order(monkeypatch)
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(5000.0, "ab01")])
    send = port._send

    def sent(kind, arg, owner):
        if owner >= 0:
            order.calls.append(("given", arg))
        return send(kind, arg, owner)

    port._send = sent
    _lanes(service, cage, "ab01")
    service.kiosk.manual_reward(BY)
    intents = cage.sessions / FIRST / "kiosk" / INTENTS
    assert order.of_dose(intents) == ["written", "synced", "given"]
    assert cable.doses() == 3 and service.kiosk.paused_for is None


def test_a_trials_frames_wait_for_no_sync_and_its_end_for_every_one(tmp_path, monkeypatch):
    """The disk takes its time over a dose: the trial's frames go on to its end meanwhile, the pump
    is not asked until the sync returns, and the trial's end waits for both, so its dose's row says
    it was given."""
    monkeypatch.setattr(_cage.Pump, "threaded", True)
    cage, service = _opened(tmp_path, {})
    (lane,) = _lanes(service, cage, "ab01")
    kept, sync, slow = service.kiosk, os.fsync, threading.Event()
    over = threading.Event()
    seen: list[tuple] = []

    def fsync(handle):
        if threading.current_thread().name == "dose records" and not over.is_set():
            slow.set()
            assert over.wait(30.0)
            seen.append(("synced", len(cage.pump.delivered)))
        sync(handle)

    monkeypatch.setattr(os, "fsync", fsync)
    settle = kept.pump.settle

    def settled(wait=True):
        if kept._given and not over.is_set():
            # The trial's frames are over, and the sync is not.
            assert slow.wait(30.0)
            seen.append(("ended", len(cage.pump.delivered)))
            over.set()
        return settle(wait)

    kept.pump.settle = settled
    _earn(service, "ab01")
    assert seen == [("ended", 0), ("synced", 0)] and cage.pump.delivered == [ML]
    (row,) = _by_dose(_log(tmp_path), "charged").values()
    assert "pump_raised" not in row
    service.shutdown()


@pytest.mark.parametrize("threaded", [False, True])
@pytest.mark.parametrize("refused", ["write", "sync"])
def test_a_dose_the_disk_refuses_is_not_given_and_staff_are_told(tmp_path, monkeypatch, refused,
                                                                 threaded):
    """No water without its record: the write or the sync of a dose's line fails, the pump is never
    asked, the dose is charged and received by nobody, the kiosk pauses for the pump's wait, and the
    console says the disk refused it, in place of blaming the pump. A press says so at once. The
    disk back and the wait over, water is given again."""
    monkeypatch.setattr(_cage.Pump, "threaded", threaded)
    disk, sync, failing = Disk(monkeypatch), os.fsync, [False]
    intents = tmp_path / "sessions" / FIRST / "kiosk" / INTENTS

    def fsync(handle):
        if failing[0] and os.fstat(handle).st_ino == intents.stat().st_ino:
            raise OSError(5, "Input/output error")
        sync(handle)

    monkeypatch.setattr(os, "fsync", fsync)
    cage, service = _opened(tmp_path, {})
    _lanes(service, cage, "ab01")

    def broken(on: bool) -> None:
        if refused == "write":
            disk.refuses = files_named(INTENTS) if on else None
        failing[0] = on and refused == "sync"

    broken(True)
    _earn(service, "ab01")
    assert cage.pump.delivered == []
    said = service.kiosk.paused_for
    why = "No space left on device" if refused == "write" else "Input/output error"
    assert said.startswith("A dose was not given at ")
    assert f"its record could not be written to this computer's disk: {why}" in said
    assert "The pump failed" not in said and len(said) <= link.NOTE_LIMIT
    frame = _step(service, link.ManualReward(by=BY))
    assert cage.pump.delivered == []
    assert any("its manual reward was not given: its record could not be written" in why
               for why in _refused(frame))
    assert service.kiosk.paused_for.startswith("A dose was not given at ")
    charged = _by_dose(_log(tmp_path), "charged")
    assert set(charged) == {1, 2} and all(row["pump_raised"] for row in charged.values())
    assert not any("uncertain" in row for row in charged.values())
    broken(False)
    cage.clock.advance(service.kiosk.settings.pump_retry_s + 1.0)
    _boundary(service)
    _earn(service, "ab01")
    assert cage.pump.delivered == [ML] and service.kiosk.paused_for is None
    service.shutdown()


def test_a_dose_not_on_the_disk_in_time_is_withdrawn_and_never_given_later(tmp_path, monkeypatch):
    """The disk hangs: the trial's end waits `RECORD_S` and no longer, and the dose is withdrawn.
    When the disk comes back the line is written, and the pump is not asked; the next dose is,
    once."""
    monkeypatch.setattr(_cage.Pump, "threaded", True)
    monkeypatch.setattr(dosing, "RECORD_S", 0.2)
    cage, service = _opened(tmp_path, {})
    _lanes(service, cage, "ab01")
    sync, back, hung = os.fsync, threading.Event(), []

    def fsync(handle):
        if threading.current_thread().name == "dose records" and not back.is_set():
            hung.append(handle)
            assert back.wait(30.0)
        sync(handle)

    monkeypatch.setattr(os, "fsync", fsync)
    _earn(service, "ab01")
    assert hung and cage.pump.delivered == []
    assert "its record was not on this computer's disk within 0.2 s" in service.kiosk.paused_for
    back.set()
    monkeypatch.setattr(dosing, "RECORD_S", 30.0)
    cage.clock.advance(service.kiosk.settings.pump_retry_s + 1.0)
    _boundary(service)
    _earn(service, "ab01")
    assert cage.pump.delivered == [ML]
    charged = _by_dose(_log(tmp_path), "charged")
    assert [bool(row.get("pump_raised")) for row in charged.values()] == [True, False]
    assert [row["dose"] for row in _log(tmp_path, INTENTS)] == [1, 2]
    service.shutdown()


def test_a_withdrawn_doses_slot_never_sends_the_next_before_its_record(tmp_path, monkeypatch):
    """The disk still hangs on a withdrawn dose as the next is handed over: the thread, coming back
    from the first's sync, must not find the second in its hands and give it with no line
    written."""
    monkeypatch.setattr(dosing, "RECORD_S", 0.2)
    path, asked, seen = tmp_path / "a" / "b" / "c" / INTENTS, [], []
    path.parent.mkdir(parents=True)

    class Pump:
        def deliver(self, ml):
            seen.append((ml, [row["dose"] for _, row in dosing.read(path)]))

    def fill(handed, ml):
        asked.append(ml)
        handed.dose, handed.ml = len(asked), ml

    recorded = dosing.Recorded(Pump(), path, fill, lambda handed: {"dose": handed.dose})
    recorded.begin()
    sync, back, hung = os.fsync, threading.Event(), threading.Event()

    def fsync(handle):
        if not back.is_set():
            hung.set()
            assert back.wait(30.0)
        sync(handle)

    monkeypatch.setattr(os, "fsync", fsync)
    recorded.deliver(0.1)
    assert hung.wait(30.0)
    assert isinstance(recorded.settle()[1], dosing.Unrecorded)
    monkeypatch.setattr(dosing, "RECORD_S", 30.0)
    recorded.deliver(0.2)
    back.set()
    assert recorded.settle() == {2: None}
    assert seen == [(0.2, [1, 2])]
    recorded.close()


def test_a_dose_the_pump_fails_on_the_thread_ends_the_trial_and_is_not_received(tmp_path, monkeypatch):
    """The pump raises as the thread gives it the dose, after the frame that asked: the trial's next
    frames find it, once, and the dose is charged and received by nobody, as ever."""
    monkeypatch.setattr(_cage.Pump, "threaded", True)
    cage, service = _opened(tmp_path, {})
    _lanes(service, cage, "ab01")
    kept, found = service.kiosk, []
    settle = kept.pump.settle

    def broken(ml):
        raise _cage.PumpFault("stalled")

    def settled(wait=True):
        if kept._given and not found:
            limit = time.monotonic() + 30.0
            while kept.pump.failed is None and time.monotonic() < limit:
                time.sleep(0.001)
            found.append(kept._faulting.check(3))
        return settle(wait)

    monkeypatch.setattr(cage.pump, "deliver", broken)
    kept.pump.settle = settled
    _earn(service, "ab01")
    assert found == [True] and kept.pump.failed is None
    assert kept.paused_for.startswith("The pump failed") and "stalled" in kept.paused_for
    charged = _by_dose(_log(tmp_path), "charged")
    assert charged[1]["pump_raised"] is True and "uncertain" not in charged[1]
    service.shutdown()


def test_after_a_restart_no_number_is_given_again(tmp_path):
    """The dose and the trial a kill cut short keep their numbers: the next dose, and the next
    trial, take the ones after."""
    _die(tmp_path, "open", "earned", "sent")
    (lost,) = _log(tmp_path, INTENTS)[1:]
    cage, service, _ = _again(tmp_path)
    _scripted(service, {animal: "target" for animal in ANIMALS})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    given = _log(tmp_path, INTENTS)
    assert [row["dose"] for row in given] == [1, 2, 3]
    assert given[2]["trial_number"] > lost["trial_number"]
    assert set(_by_dose(_log(tmp_path), "charged")) == {1, 2, 3}
    service.shutdown()


def test_an_uncertain_dose_a_full_disk_refuses_is_kept_owed_and_named(tmp_path, monkeypatch):
    """The disk refuses the rows as the kiosk restarts: the dose is named among those not yet
    written, and filed, once, at the first boundary that can."""
    _die(tmp_path, "open", "earned", "sent")
    disk = Disk(monkeypatch)
    _, service = killed.on(tmp_path, wall=_cage.WALL + 1200.0, again=True)
    with disk.full(rows_of("charged", "attributed")):
        _step(service)
        assert set(_by_dose(_log(tmp_path), "charged")) == {1}
        assert service.kiosk.unwritten().startswith("dose 2 itself and who drank")
    _boundary(service)
    assert service.kiosk.unwritten() == ""
    assert _by_dose(_log(tmp_path), "charged")[2]["uncertain"] is True
    assert _by_dose(_log(tmp_path), "attributed")[2]["uncertain"] is True
    service.shutdown()


def test_the_pump_is_given_no_dose_the_ledger_did_not_charge(tmp_path):
    """Past the charge there is one way to the pump, and it asks the ledger: a volume nothing
    charged is refused, and so is a charged dose a second time."""
    cage, service = _opened(tmp_path, {})
    _lanes(service, cage, "ab01")
    with pytest.raises(dosing.Unrecorded, match="no dose was charged"):
        service.kiosk.pump.deliver(ML)
    _earn(service, "ab01")
    with pytest.raises(dosing.Unrecorded, match="no dose was charged"):
        service.kiosk.pump.deliver(ML)
    assert cage.pump.delivered == [ML] and len(_log(tmp_path, INTENTS)) == 1


# --- stopped twice, and what is shown
# ----------------------------------------------------------------


@pytest.mark.parametrize("kind", ["earned", "press"])
def test_a_second_ctrl_c_loses_no_dose(tmp_path, monkeypatch, kind):
    """Ctrl-C as the trial's end waits for its dose, and again as the kiosk writes what it has:
    nothing more is written, and the restart finds the dose, uncertain."""
    monkeypatch.setattr(_cage.Pump, "threaded", True)
    cage, service = _opened(tmp_path, {})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _boundary(service)
    kept = service.kiosk

    def interrupted(*_, **__):
        raise KeyboardInterrupt

    monkeypatch.setattr(kept, "_settle", interrupted)
    with pytest.raises(KeyboardInterrupt):
        _earn(service, "ab01") if kind == "earned" else kept.manual_reward(BY)
    with pytest.raises(KeyboardInterrupt):
        service.shutdown()
    limit = time.monotonic() + 30.0
    while len(cage.pump.delivered) < 2 and time.monotonic() < limit:
        time.sleep(0.001)
    assert len(cage.pump.delivered) == 2, "the dose was given"
    assert set(_by_dose(_log(tmp_path), "charged")) == {1}
    (tmp_path / "pumped.txt").touch()
    _again(tmp_path)
    charged = _by_dose(_log(tmp_path), "charged")
    assert set(charged) == {1, 2} and charged[2]["uncertain"] is True
    assert len(_by_dose(_log(tmp_path), "manual_reward")) == (kind == "press")


def test_uncertain_water_is_named_beside_the_received_wherever_it_is_shown(tmp_path):
    """ab01 is killed in the middle of its second dose. The page's row says how much is uncertain,
    apart from what it received and from a pump that failed; the console says how much and whose;
    the listing counts it in no received figure; `/health` says it; and the session log's
    `restarted` row names it. A press's, which no animal earned, is in the page's list of doses
    nobody was seen to drink."""
    _die(tmp_path, "open", "earned", "sent")
    _, service, frame = _again(tmp_path)
    row = _row(service, "ab01")
    assert (row.earned_ml, row.uncertain_ml, row.pump_raised_ml) == (
        pytest.approx(2 * ML), pytest.approx(ML), 0.0)
    assert row.received_seen_ml + row.received_credited_ml == 0.0
    assert f"uncertain <span class=\"mono\">{ML:.2f}</span>" in web._water(row)
    assert "pump raised" not in web._water(row)
    (said,) = [control.said for control in frame.controls if "may or may not have been given"
               in control.said]
    assert f"{ML:.2f} mL earned by ab01" in said
    (restarted,) = [row for row in _log(tmp_path) if row["kind"] == "restarted"]
    assert restarted["uncertain"] == [{"dose": 2, "earned_by": "ab01", "ml": ML}]
    entry = listing.Listing(tmp_path / "sessions").entry(FIRST)
    (listed,) = [found for found in entry["subjects"] if found["subject"] == "ab01"]
    assert listed["uncertain"] == listed["pump_raised"] == {"ml": ML, "doses": 1}
    assert sum(mark["ml"] for mark in listed["received"].values()) == 0.0
    assert entry["days"][0]["uncertain_ml"] == entry["days"][0]["pump_raised_ml"] == ML
    text = health._water_text(listed)
    assert f"uncertain {ML:.3f} mL, not received" in text and "pump raised" not in text
    service.shutdown()

    _die(tmp_path / "press", "open", "press", "sent")
    _, service, frame = _again(tmp_path / "press")
    page = service.kiosk.frame()
    assert [event.said for event in page.unattributed] == [
        "manual reward, dose 2 · 3 doses · 0.28 mL · recorded unattributed · uncertain: wlx taskd "
        "stopped as it was given"]
    assert any(f"{3 * ML:.2f} mL of a manual reward may" in control.said for control in frame.controls)
    assert any("it may not have been" in control.said for control in frame.controls)


def test_a_days_earlier_session_keeps_its_uncertain_water_on_the_page(tmp_path):
    """The kiosk with the uncertain dose ends and another opens the same day: the page still shows
    it."""
    _die(tmp_path, "open", "earned", "sent")
    cage, service, _ = _again(tmp_path)
    _step(service, _end(returned=None))
    _step(service, _kiosk_open(kiosk=_block()))
    row = _row(service, "ab01")
    assert row.uncertain_ml == pytest.approx(ML) and row.pump_raised_ml == 0.0


@pytest.mark.parametrize("unread", ["a folder in its place", "a read the disk refuses"])
def test_doses_whose_file_cannot_be_read_back_hold_the_kiosk_so_no_number_is_given_twice(
        tmp_path, monkeypatch, unread):
    """**The dose counter starts above every number in either file** (the design §5.5a; the
    write-first review, M2), so a file of doses about to be given that cannot be read back -- a
    folder in its place, or a file the disk refuses to read and still appends to -- holds the
    kiosk: staff are told its water may be too low and why, and it gives no dose, earned or
    pressed, whose number the unread file may hold. Its End closes it; or, the file read again at
    the next restart, the kiosk resumes, the dose the kill cut short uncertain and the next dose
    with a number of its own."""
    _die(tmp_path, "open", "earned", "sent")
    intents = tmp_path / "sessions" / FIRST / "kiosk" / INTENTS
    if unread == "a folder in its place":
        intents.unlink()
        intents.mkdir()
    else:
        read = dosing.read

        def refused(path):
            if Path(path).name == INTENTS:
                raise OSError(5, "Input/output error")
            return read(path)

        monkeypatch.setattr(dosing, "read", refused)
    cage, service = killed.on(tmp_path, wall=_cage.WALL + 1200.0, again=True)
    frame = _step(service)
    kept = service.kiosk
    assert kept.held is not None and "could not be read back" in kept.held
    assert any("could not be read back" in control.said and "may be too low" in control.said
               for control in frame.controls)
    _scripted(service, {animal: "target" for animal in ANIMALS})
    assert kept.open_lane("ab01", cage.clock.wall()) is None
    with pytest.raises(kiosk.ManualRefused, match="held"):
        kept.manual_reward(BY)
    assert [row["dose"] for row in _log(tmp_path) if row["kind"] == "charged"] == [1]
    if unread == "a folder in its place":
        assert _step(service, _end(returned=None)) is not None
        assert service.kiosk is None
        return
    service.shutdown()
    monkeypatch.setattr(dosing, "read", read)
    cage, service, _ = _again(tmp_path)
    _scripted(service, {animal: "target" for animal in ANIMALS})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    assert [row["dose"] for row in _log(tmp_path, INTENTS)] == [1, 2, 3]
    charged = _by_dose(_log(tmp_path), "charged")
    assert set(charged) == {1, 2, 3} and charged[2]["uncertain"] is True
    service.shutdown()


def test_a_kiosk_let_go_lets_its_thread_go(tmp_path, monkeypatch):
    """A closed kiosk's thread ends, and so does one of a kiosk dropped without a close."""
    import gc

    monkeypatch.setattr(_cage.Pump, "threaded", True)
    before = set(threading.enumerate())

    def started() -> threading.Thread:
        (new,) = [thread for thread in threading.enumerate()
                  if thread not in before and thread.name == "dose records"]
        return new

    cage, service = _opened(tmp_path, {})
    own = started()
    _step(service, _end(returned=None))
    own.join(30.0)
    assert service.kiosk is None and not own.is_alive()
    recorded = dosing.Recorded(_cage.Pump(cage.clock), tmp_path / "a" / "b" / "c" / INTENTS,
                               lambda handed, ml: None, dict)
    recorded.path.parent.mkdir(parents=True)
    recorded.begin()
    own = started()
    del recorded
    gc.collect()
    own.join(30.0)
    assert not own.is_alive()


@pytest.mark.parametrize("file, kind", [
    ("session.jsonl", "charged"), ("session.jsonl", "attributed"), ("session.jsonl", "manual_reward"),
    (kiosk.DOSE_ROWS, "charged"), (kiosk.DOSE_ROWS, "attributed"),  # a press's is in no animal's
])
def test_a_row_ctrl_c_fell_just_after_is_not_written_again(tmp_path, monkeypatch, file, kind):
    """Ctrl-C in the instant between a row's write and the kiosk's knowing of it: the kiosk's stop
    asks for what is still owed, and the file is asked whether it holds it, so no dose has two
    rows."""
    cage, service = _opened(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")
    append, dose, struck = codelog.append_lines, record.SessionRecord.dose, []

    def append_lines(path, text):
        append(path, text)
        if Path(path).name == file and f'"kind": "{kind}"' in text and not struck:
            struck.append(text)
            raise KeyboardInterrupt

    def dosed(kept, what, row):
        dose(kept, what, row)
        if file == kiosk.DOSE_ROWS and what == kind and not struck:
            struck.append(what)
            raise KeyboardInterrupt

    monkeypatch.setattr(codelog, "append_lines", append_lines)
    monkeypatch.setattr(record.SessionRecord, "dose", dosed)
    with pytest.raises(KeyboardInterrupt):
        if kind == "manual_reward":
            service.kiosk.manual_reward(BY)
        else:
            _earn(service, "ab01")
            for _ in range(3):
                _boundary(service)
                cage.clock.advance(60.0)
    service.shutdown()
    assert struck
    (tmp_path / "pumped.txt").touch()
    _again(tmp_path)
    for path in (tmp_path / "sessions" / FIRST).rglob("*.jsonl"):
        if path.name not in ("session.jsonl", kiosk.DOSE_ROWS):
            continue
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        named = [(row["kind"], row["dose"]) for row in rows
                 if row.get("kind") in ("charged", "attributed", "manual_reward")]
        assert len(named) == len(set(named)), (path.name, named)
