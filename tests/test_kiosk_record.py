"""**A kiosk session's record** (the kiosk plan's Task 14; the design §5.7, "The record"): one folder per
kiosk session, its shared files in `kiosk/` and each animal's own in `<animal>/xcon/`, and **gap rows**
between an animal's trials. The PI, 2026-12-06: "split record per animal, but ensure there is
information on what was done between trials" -- A does some trials, B does five, A comes back, and A's
record shows its trials across that time were not continuous.

- **The folders.** `<sid>/kiosk/` holds the session log, the word log every lane strobes through and
  the clock log (`words.jsonl`, `clock.jsonl`: the kiosk's, never a lane's); `<sid>/<animal>/xcon/`
  holds that animal's `config.json`, `trials.jsonl` and `trial_starts.jsonl`, shaped as a one-animal
  record is.
- **Gap rows.** Before a lane's trial that follows any break -- another animal's trials, a spell with
  nobody confirmed, a fault, a pause of its own, a restart, a lab day turned -- its `trials.jsonl` gets
  a `{"kind": "gap"}` row saying what the break held, written at the boundary as the trial starts,
  never in a frame; back-to-back trials of one animal get none.
- **Trial numbers** are the session's, unique across every lane; `trial_in_animal` is each animal's
  own count, which a trial ended `animal_changed` does not take.
- **After a kill**, every lane's files read back whole: a line a killed process left torn stays one
  line, and the rows after it are whole (`docs/pitfalls.md` P38).

On the simulated cage (`tests/_cage.py`), whose clock moves only on a refresh, an idle or
`clock.advance`; a kill is the service dropped without its `shutdown`, and a restart a new service on
the same root, box and apparatus.
"""

from __future__ import annotations

import errno
import json
import threading

import pytest

import _cage
from test_kiosk_controls import _to
from test_kiosk_doses import ANIMALS, _earn, _lanes, _opened
from test_kiosk_lanes import _warnings
from test_kiosk_open import FIRST, _log
from test_kiosk_restart import _restarted
from test_lab_time_clock import no_new_thread
from test_service import BY, _end, _step
from wl_xcon import actor as actors
from wl_xcon import assignment, codelog, hostclock, kiosk, link
from wl_xcon.task import Outcome


def _all(lane) -> list[dict]:
    """Every row of the lane's `trials.jsonl`, its trial lines and its gap rows, in order; a line
    that is not a row (half a row a killed process left) passed over."""
    path = lane.session.directory / "trials.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if _is_row(line)]


def _trials(lane) -> list[dict]:
    return [row for row in _all(lane) if "kind" not in row]


def _gaps(lane) -> list[dict]:
    return [row for row in _all(lane) if row.get("kind") == "gap"]


def _jsonl(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


# --- the folders -------------------------------------------------------------------------------------


def test_the_kiosk_folder_holds_the_shared_files_and_each_animal_its_own(tmp_path):
    """Two animals' trials, then the End. The session folder holds `kiosk/` and one folder per animal
    that worked, nothing else. `kiosk/` holds the session log, the calibration snapshot, and the word
    and clock logs -- every word either lane sent, as the card sent it, by this process, between its
    `open` clock row (joined to `opened` by its instant) and its `close` -- and no animal's file.
    Each `<animal>/xcon/` holds that animal's `config.json` (its subject, its assignment as it
    stood), `trials.jsonl` and `trial_starts.jsonl`, every row its own, and none of the shared
    files."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    for animal in ("ab01", "cd02", "ab01", "cd02"):
        _earn(service, animal)

    _step(service, _end(returned=None))

    session = cage.sessions / FIRST
    assert sorted(path.name for path in session.iterdir()) == ["ab01", "cd02", "kiosk"]
    shared = session / "kiosk"
    names = {path.name for path in shared.iterdir()}
    assert {kiosk.SESSION_LOG, codelog.WORDS, hostclock.CLOCK, kiosk.DOSE_CALIBRATION} <= names
    assert not names & {"trials.jsonl", "trial_starts.jsonl", "config.json", "runs.jsonl"}
    words = _jsonl(shared / codelog.WORDS)
    assert words and {row["process"] for row in words} == {0}
    assert [row["word"] for row in words] == list(cage.card.codes)
    assert [row["n"] for row in words] == list(range(len(words)))
    clock = _jsonl(shared / hostclock.CLOCK)
    assert (clock[0]["kind"], clock[-1]["kind"]) == ("open", "close"), clock
    assert {row["process"] for row in clock} == {0}
    (opened,) = [row for row in _log(cage.sessions) if row["kind"] == "opened"]
    assert clock[0]["opened"] == opened["at"]
    numbers = []
    for animal in ANIMALS:
        folder = session / animal / "xcon"
        names = {path.name for path in folder.iterdir()}
        assert {"config.json", "trials.jsonl", "trial_starts.jsonl", "runs.jsonl"} <= names
        assert not names & {kiosk.SESSION_LOG, codelog.WORDS, hostclock.CLOCK}
        config = json.loads((folder / "config.json").read_text())
        assert config["subject"] == animal and config["session_id"] == FIRST
        assert config[assignment.CONFIG_KEY]["task"] == _cage.TASK
        rows = _jsonl(folder / "trials.jsonl")
        assert rows and {row["subject"] for row in rows} == {animal}
        numbers += [row["trial_number"] for row in _jsonl(folder / "trial_starts.jsonl")]
    assert sorted(numbers) == [1, 2, 3, 4]


@pytest.mark.parametrize("how", ["open", "restart"])
def test_a_kiosk_never_waits_for_its_open_rows_reading(tmp_path, monkeypatch, how):
    """XC-930: a clock program that hangs as a kiosk opens, or is restarted at `wlx taskd`'s start.
    Its trials run and pay while it hangs, shown by the program's event; its reading is put in the
    one `open` row at a boundary after it comes, and the close follows it."""
    cage = None
    if how == "restart":
        cage, first = _opened(tmp_path)
        _lanes(first, cage, *ANIMALS)
    inside, release, answered = threading.Event(), threading.Event(), []

    def hangs(kind, read_at):
        if kind == "open":
            inside.set()
            release.wait(20.0)
            answered.append(kind)
        return hostclock.Reading("chrony", True, None, 1e-3, read_at)

    monkeypatch.setattr(hostclock, "for_row", hangs)
    try:
        if how == "restart":
            service, _ = _restarted(cage)
        else:
            cage, service = _opened(tmp_path)
        _lanes(service, cage, *ANIMALS)
        assert inside.wait(5.0)
        _earn(service, "ab01")
        assert answered == [], "nothing waited for the program"
        clock = cage.sessions / FIRST / "kiosk" / hostclock.CLOCK
        assert (_jsonl(clock)[-1]["kind"], _jsonl(clock)[-1]["sync"]["source"]) == ("open", "none")
        opening = service.kiosk._opening
    finally:
        release.set()
    assert opening._read.wait(5.0)
    service.kiosk._lab_time()
    assert _jsonl(clock)[-1]["sync"]["source"] == "chrony" and service.kiosk._opening is None
    _step(service, _end(returned=None))
    kinds = [(row["kind"], row["process"]) for row in _jsonl(clock) if row["kind"] != "pair"]
    assert kinds == ([("open", 0), ("close", 0)] if how == "open"
                     else [("open", 0), ("open", 1), ("close", 1)])


@pytest.mark.parametrize("how, last", [("end", "closed"), ("stop", "service_stopped")])
def test_a_kiosk_is_closed_and_its_pump_too_before_it_waits_for_the_clock(tmp_path, monkeypatch,
                                                                          how, last):
    """XC-930: what the close's clock reading, which may take `LONGEST_WAIT_S`, finds as it is asked:
    the pump gives no dose more, and the session log has its last row. The clock's `close` follows."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    held, found = service.kiosk, []
    assert held.pump._open

    def reads(kind, read_at):
        if kind == "close":
            found.append((held.pump._open, held.ended, _log(cage.sessions)[-1]["kind"],
                          len(_jsonl(held.directory / codelog.WORDS))))
        return hostclock.unread(read_at)

    monkeypatch.setattr(hostclock, "for_row", reads)
    if how == "end":
        _step(service, _end(returned=None))
        assert service.kiosk is None
    else:
        service.shutdown()
    words = len(_jsonl(held.directory / codelog.WORDS))
    assert found == [(False, how == "end", last, words)]
    assert _jsonl(held.directory / hostclock.CLOCK)[-1]["kind"] == "close"


@pytest.mark.parametrize("how", ["end", "stop"])
def test_a_kiosks_close_that_could_not_be_written_ends_its_clock_log(tmp_path, monkeypatch, how):
    """The `close` row lost to a full disk while the open's reading is held: nothing is put in the log
    after."""
    release = threading.Event()

    def hangs(kind, read_at):
        if kind == "open":
            release.wait(20.0)
        return hostclock.Reading("chrony", True, None, 1e-3, read_at)

    monkeypatch.setattr(hostclock, "for_row", hangs)
    append = codelog.append_lines

    def full(path, text):
        if '"kind": "close"' in text:
            raise OSError(errno.ENOSPC, "No space left on device")
        return append(path, text)

    monkeypatch.setattr(codelog, "append_lines", full)
    try:
        cage, service = _opened(tmp_path)
        held = service.kiosk
        opening = held._opening
        if how == "end":
            _step(service, _end(returned=None))
        else:
            service.shutdown()
        before = (held.directory / hostclock.CLOCK).read_bytes()
    finally:
        release.set()
    assert opening._read.wait(5.0)
    held._lab_time()
    held._settle_open()
    assert (held.directory / hostclock.CLOCK).read_bytes() == before
    assert [row["kind"] for row in _jsonl(held.directory / hostclock.CLOCK)] == ["open"]


def test_a_kiosk_whose_reader_cannot_start_opens_and_works(tmp_path, monkeypatch):
    tried = no_new_thread(monkeypatch, "wlx open's host clock")
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    assert len(tried) == 1
    _step(service, _end(returned=None))
    clock = _jsonl(cage.sessions / FIRST / "kiosk" / hostclock.CLOCK)
    assert [row["kind"] for row in clock if row["kind"] != "pair"] == ["open", "close"]


# --- gap rows ----------------------------------------------------------------------------------------


def test_a_gap_row_reads_b_5_trials_in_as_record(tmp_path):
    """The PI's case: ab01 runs three trials, cd02 five, and ab01 comes back. ab01's record holds its
    three lines back to back -- no gap between them -- then a gap row, then its fourth line: the gap
    says cd02 ran five trials in it, lies between trials 3 and 9, and names no idle time, fault,
    pause, restart or lab day. cd02's record, whose trials followed none of its own, holds no gap.
    Each animal's trials run while the camera confirms it: the first at a boundary, the rest
    straight after."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(1.0, "ab01"), _cage.swap(100.0, "cd02"),
                                              _cage.swap(200.0, "ab01")])
    _jump_to(cage, 1.0)
    service.kiosk.step()
    a = service.kiosk.lanes["ab01"]
    for _ in range(2):
        _earn(service, "ab01")
    _jump_to(cage, 100.0)
    service.kiosk.step()
    b = service.kiosk.lanes["cd02"]
    for _ in range(4):
        _earn(service, "cd02")
    assert cage.clock() < 200.0 and len(_trials(b)) == 5
    _jump_to(cage, 200.0)

    service.kiosk.step()

    assert [row.get("kind", "trial") for row in _all(a)] == ["trial"] * 3 + ["gap", "trial"]
    gap = _all(a)[3]
    assert gap["others"] == {"cd02": 5} and gap["began_from"] == "trial"
    lines = _trials(a)
    assert (gap["after_trial"], gap["before_trial"]) == (3, 9)
    assert (lines[2]["trial_number"], lines[3]["trial_number"]) == (3, 9)
    assert gap["subject"] == "ab01"
    assert (gap["idle_s"], gap["faults"], gap["pauses"], gap["restarts"], gap["lab_days"]) == (
        0.0, [], [], 0, [])
    assert gap["began"] < gap["ended"] and gap["seconds"] == pytest.approx(
        gap["ended"] - gap["began"])
    assert gap["began_local"].endswith("local") and gap["ended_local"].endswith("local")
    assert not {"index", "run", "trial_number", "outcome"} & set(gap)
    assert _gaps(b) == []


def _jump_to(cage, seconds: float) -> None:
    cage.clock.advance(max(0.0, seconds - cage.clock()))


def test_back_to_back_trials_of_one_animal_have_no_gap(tmp_path):
    """ab01 at the screen throughout: each boundary binds its next trial, and its record holds its
    lines back to back, no gap between any two."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(1.0, "ab01")])
    _jump_to(cage, 1.0)

    for _ in range(6):
        service.kiosk.step()

    a = service.kiosk.lanes["ab01"]
    assert len(_trials(a)) == 6 and _gaps(a) == []


def test_a_gap_counts_idle_time_with_nobody_confirmed(tmp_path):
    """ab01 runs a trial and goes; nobody is confirmed from the boundary at 12 s to the one at 30 s,
    when ab01 is back: its next trial's gap holds those 18 s of idle time, and no other animal's
    trial."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(5.0, "ab01"), _cage.leave(10.0),
                                              _cage.arrive(30.0, "ab01")])
    _jump_to(cage, 5.0)
    service.kiosk.step()
    a = service.kiosk.lanes["ab01"]
    assert len(_trials(a)) == 1 and cage.clock() < 10.0
    _jump_to(cage, 12.0)
    service.kiosk.step()
    assert len(_trials(a)) == 1
    _jump_to(cage, 30.0)

    service.kiosk.step()

    (gap,) = _gaps(a)
    assert gap["idle_s"] == pytest.approx(18.0)
    assert gap["others"] == {} and gap["restarts"] == 0
    assert gap["ended"] - gap["began"] >= gap["idle_s"]
    assert [row.get("kind", "trial") for row in _all(a)] == ["trial", "gap", "trial"]


def test_a_gap_names_faults_pauses_restarts_and_lab_days(tmp_path):
    """ab01 runs a trial and cd02 two; the kiosk is killed and restarted; cd02 runs one more; ab01's
    lane is paused by a staff member and resumed; the kiosk logs a fault; and the lab day turns.
    ab01's next trial's gap names all of it: cd02's three trials (two from its record, before the
    restart, and one after), the one restart, the pause with who paused it, the fault with why, and
    the lab day entered; it began when the stopped process last wrote, after ab01's trial."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    (before,) = _trials(service.kiosk.lanes["ab01"])
    _earn(service, "cd02")
    _earn(service, "cd02")
    stopped_at = _log(cage.sessions)[-1]["at"]

    again, _ = _restarted(cage)
    a, _b = _lanes(again, cage, *ANIMALS)
    _earn(again, "cd02")
    _step(again, _to("ab01", link.Pause(by=BY)))
    _step(again, _to("ab01", link.Resume(by=BY)))
    assert again.kiosk.fault("the camera stopped answering") is True
    day = kiosk.lab_day(cage.clock.wall())
    cage.clock.advance(24 * 3600.0)

    _earn(again, "ab01")

    (gap,) = _gaps(a)
    assert gap["others"] == {"cd02": 3}
    assert gap["restarts"] == 1
    (pause,) = gap["pauses"]
    assert pause["by"] == actors.to_map(BY) and pause["began"] <= pause["ended"] <= gap["ended"]
    (fault,) = gap["faults"]
    assert fault["why"] == "the camera stopped answering" and fault["at"] <= gap["ended"]
    assert gap["lab_days"] == [kiosk.lab_day(cage.clock.wall())] and gap["lab_days"] != [day]
    assert gap["began"] == stopped_at and gap["began_from"] == "restart"
    assert gap["after_trial"] == before["trial_number"] == 1
    assert gap["before_trial"] == _trials(a)[-1]["trial_number"] == 5


def test_a_gap_counts_every_restart_since_the_lanes_last_trial(tmp_path):
    """XC-646: ab01 runs a trial, the kiosk is killed and restarted, and ab01 runs another; killed
    again, ab01's lane is rebuilt (a `lane_opened` row of its own) and runs no trial before the
    kiosk is killed a third time, while cd02 runs one; restarted, ab01's next trial's gap counts the
    two restarts since its last trial, not the one before it nor only the last, and begins where the
    process its last trial ran in last wrote: the break is counted from ab01's last trial, never
    from its lane's last opening."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    once, _ = _restarted(cage)
    _lanes(once, cage, *ANIMALS)
    _earn(once, "ab01")
    last_stopped_at = _log(cage.sessions)[-1]["at"]

    twice, _ = _restarted(cage)
    _lanes(twice, cage, *ANIMALS)
    _earn(twice, "cd02")

    third, _ = _restarted(cage)
    a, _b = _lanes(third, cage, *ANIMALS)
    _earn(third, "ab01")

    earlier, gap = _gaps(a)
    assert earlier["restarts"] == 1
    assert gap["restarts"] == 2
    assert gap["began"] == last_stopped_at
    assert gap["others"] == {"cd02": 1}
    assert (gap["after_trial"], gap["before_trial"]) == (2, 4)


def test_a_pass_that_runs_no_trial_writes_no_gap(tmp_path):
    """ab01 owes a gap -- cd02 ran a trial since its last -- and its run ends at its next pass, by
    the trial-count stop a staff member set: no trial starts, so no gap row is written; a gap is
    written only before the trial that ends the break."""
    cage, service = _opened(tmp_path)
    a, _ = _lanes(service, cage, *ANIMALS)
    _step(service, _to("ab01", link.ScheduleStop(kind="trials", value=1, by=BY)))
    _earn(service, "ab01")
    _earn(service, "cd02")
    assert a.state == kiosk.RUNNING
    assert service.kiosk._gap(a, cage.clock.wall()) is not None

    service.kiosk.turn("ab01", kiosk.Binding("ab01", "camera", None))

    assert a.state == kiosk.STOPPED
    assert [row.get("kind", "trial") for row in _all(a)] == ["trial"]


# --- trial numbers ------------------------------------------------------------------------------------


def test_trial_numbers_are_unique_across_the_session_and_trial_in_animal_counts_each(tmp_path):
    """ab01, ab01, cd02, ab01, cd02, cd02: the session's numbers 1 to 6, each once, across both
    records, each line's `trial_number` its start row's; and each animal's own count, 1 to 3, in
    `trial_in_animal` -- a trial ended `left` takes its own, the animal's trial."""
    cage, service = _opened(tmp_path)
    a, b = _lanes(service, cage, *ANIMALS)
    for animal in ("ab01", "ab01", "cd02"):
        _earn(service, animal)
    a.session.each_frame_also.also.owed = [Outcome.LEFT]
    for animal in ("ab01", "cd02", "cd02"):
        _earn(service, animal)

    numbers = {animal: [line["trial_number"] for line in _trials(lane)]
               for animal, lane in (("ab01", a), ("cd02", b))}
    assert numbers == {"ab01": [1, 2, 4], "cd02": [3, 5, 6]}
    assert [line["outcome"] for line in _trials(a)][-1] == "left"
    for lane in (a, b):
        assert [line["trial_in_animal"] for line in _trials(lane)] == [1, 2, 3]
        starts = _jsonl(lane.session.directory / "trial_starts.jsonl")
        assert [row["trial_number"] for row in starts] == [
            line["trial_number"] for line in _trials(lane)]
    assert (a.count, b.count) == (3, 3)


def test_animal_changed_takes_a_number_and_no_trial_in_animal(tmp_path):
    """ab01's trial ends `animal_changed` as cd02 is confirmed on its frames: its line takes the
    session's number 1, with `trial_in_animal` null, counted for neither animal; cd02's first trial
    is number 2, its own 1; and ab01's next trial is its own 1 as well. Ended so by any cause --
    here a second one, ended by the lane's own hook -- the same."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(5.0, "ab01"),
                                              _cage.swap(5.5, "cd02"), _cage.swap(50.0, "ab01")])
    _jump_to(cage, 5.0)
    service.kiosk.step()
    a = service.kiosk.lanes["ab01"]
    (changed,) = _trials(a)
    assert changed["outcome"] == "animal_changed" and changed["trial_number"] == 1
    assert changed["trial_in_animal"] is None and a.count == 0

    service.kiosk.step()

    b = service.kiosk.lanes["cd02"]
    (first,) = _trials(b)
    assert (first["trial_number"], first["trial_in_animal"]) == (2, 1)

    _jump_to(cage, 50.0)
    a.session.each_frame_also.also.owed = [Outcome.ANIMAL_CHANGED]
    _earn(service, "ab01")
    _earn(service, "ab01")

    lines = _trials(a)
    assert [line["outcome"] for line in lines][:2] == ["animal_changed", "animal_changed"]
    assert [line["trial_in_animal"] for line in lines] == [None, None, 1]
    assert a.count == 1


# --- after a kill -------------------------------------------------------------------------------------


#: Half a row, as a process killed mid-write leaves one: no newline, no closing brace.
TORN = '{"index": 99, "outc'


def test_every_lanes_files_are_complete_to_the_last_row_after_a_kill(tmp_path):
    """Both animals work, and the process is killed -- no `shutdown`, no `closed` -- in the middle of
    writing: ab01's `trials.jsonl` and `trial_starts.jsonl`, the session log and the word log each
    end in half a row. The restarted kiosk resumes; both lanes are rebuilt, ab01's warned of its
    torn lines and never refused; each runs on; the session ends. Every file of the session reads
    back whole: each row written before the kill is still there, in order; the torn half-rows are
    each one line of their own, the only lines that are not rows; and every row after them is
    whole -- none glued onto a torn line (`docs/pitfalls.md` P38)."""
    cage, service = _opened(tmp_path)
    a, b = _lanes(service, cage, *ANIMALS)
    for animal in ("ab01", "cd02", "ab01"):
        _earn(service, animal)
    service.kiosk._lab_time()
    session = cage.sessions / FIRST
    torn = [session / "ab01" / "xcon" / "trials.jsonl", session / "ab01" / "xcon" / "trial_starts.jsonl",
            session / "kiosk" / kiosk.SESSION_LOG, session / "kiosk" / codelog.WORDS]
    before = {path: path.read_text().splitlines()
              for path in session.rglob("*.jsonl")}
    for path in torn:
        with path.open("a") as handle:
            handle.write(TORN)
    del service

    again, _ = _restarted(cage)
    assert again.kiosk is not None and again.kiosk.held is None
    a, b = _lanes(again, cage, *ANIMALS)
    (said,) = [line for line in _warnings(again, "ab01") if "half written" in line]
    assert "2 line(s)" in said, said
    assert _warnings(again, "cd02") == [] or all("half written" not in line
                                                for line in _warnings(again, "cd02"))
    for animal in ("ab01", "cd02", "ab01"):
        _earn(again, animal)
    _step(again, _end(returned=None))

    assert kiosk.open_kiosks(cage.sessions) == []
    for path in session.rglob("*.jsonl"):
        lines = [line for line in path.read_text().splitlines() if line.strip()]
        kept = before.get(path, [])
        assert lines[:len(kept)] == kept, path
        broken = [line for line in lines if not _is_row(line)]
        assert broken == ([TORN] if path in torn else []), (path, broken)
        if path in torn:
            assert lines[len(kept)] == TORN and len(lines) > len(kept) + 1, path
    lines = _trials(a)
    assert [line["trial_number"] for line in lines] == [1, 3, 4, 6]
    assert [line["trial_in_animal"] for line in lines] == [1, 2, 3, 4]
    assert [row.get("kind", "trial") for row in _all(a)] == [
        "trial", "gap", "trial", "gap", "trial", "gap", "trial"]
    (restart,) = [row for row in _all(a) if row.get("restarts")]
    assert restart["after_trial"] == 3 and restart["before_trial"] == 4
    log = _jsonl_rows(session / "kiosk" / kiosk.SESSION_LOG)
    assert log[-1]["kind"] == "closed" and any(row["kind"] == "restarted" for row in log)
    assert {row["process"] for row in _jsonl_rows(session / "kiosk" / codelog.WORDS)} == {0, 1}


def _is_row(line: str) -> bool:
    try:
        return isinstance(json.loads(line), dict)
    except ValueError:
        return False


def _jsonl_rows(path) -> list[dict]:
    """A file's rows, a line that is not one passed over."""
    return [json.loads(line) for line in path.read_text().splitlines() if _is_row(line)]


def test_an_animal_named_kiosk_gets_no_lane(tmp_path):
    """XC-683; the ledger's Task 14 ruling: `kiosk` is an animal ID by its rule, and it is the name
    of a kiosk session's shared folder, so its record `<sid>/kiosk/xcon/` would sit inside the
    kiosk's own: an animal enrolled as `kiosk` is refused its lane, by name, as any lane is refused
    (a `lane_refused` row and a warning), and nothing of it is written in the shared folder, while
    the group's other animals work."""
    from test_kiosk_lanes import _rows
    from test_kiosk_open import _block, _kiosk_open, _service

    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01"), _cage.Animal("kiosk")], [], {})
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open(kiosk=_block(enrolled=("ab01", "kiosk"))))

    assert service.kiosk.open_lane("kiosk", cage.clock.wall()) is None

    said = "the name of the kiosk session's shared folder"
    assert "kiosk" not in service.kiosk.lanes
    (row,) = _rows(cage, "lane_refused", "kiosk")
    assert said in row["why"], row["why"]
    (warning,) = _warnings(service, "kiosk")
    assert said in warning, warning
    assert not (cage.sessions / FIRST / "kiosk" / "xcon").exists()
    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is not None


def _numbered(codes: list[int], escape: int) -> list[int]:
    """The number each `escape` (`RUN_START` or `BLOCK_START`) on the card carried, in order: the
    word after it. The stream is walked escape by escape, each of the three numbered ones taking
    its three words after it, so a payload or checksum that equals an escape word (trial 7's
    checksum is `RUN_START`'s) is never read as one."""
    from wl_xcon.encode import BLOCK_START, RUN_ESCAPE, TRIAL_NUMBER

    found, at = [], 0
    while at < len(codes):
        code = codes[at]
        if code in (BLOCK_START, RUN_ESCAPE, TRIAL_NUMBER):
            if code == escape:
                found.append(codes[at + 1])
            at += 4
        else:
            at += 1
    return found


def test_runs_and_blocks_take_session_wide_numbers_on_the_card_and_each_record_keeps_its_own(
        tmp_path):
    """XC-685; the ledger's Task 4 ruling, built in Task 14: a code carries no animal, so two lanes'
    runs and blocks strobed into one recording each numbered from 1 would read as one run nested in
    another. On the card a kiosk session's runs and blocks take numbers from one counter each, unique
    across its lanes and across a restart, which skips one at each level since a stopped process
    may have strobed a block whose row its trial's end never wrote; each lane's own record keeps its
    own (`run_in_session`, `block_in_session`); and the session log maps one to the other, a
    `numbered` row for each, written at a boundary, never in a trial's frames."""
    from wl_xcon.encode import BLOCK_START, RUN_ESCAPE

    cage, service = _opened(tmp_path)
    a, b = _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    _earn(service, "cd02")
    again, _ = _restarted(cage)
    a, b = _lanes(again, cage, *ANIMALS)
    _earn(again, "cd02")
    _earn(again, "ab01")

    codes = cage.card.codes
    runs, blocks = _numbered(codes, RUN_ESCAPE), _numbered(codes, BLOCK_START)
    assert runs == [1, 2, 4, 5]
    assert blocks == [1, 2, 4, 5]
    numbered = [(row["animal"], row["level"], row["own"], row["wire"])
                for row in _log(cage.sessions) if row["kind"] == "numbered"]
    assert sorted(numbered, key=lambda row: (row[1], row[3])) == [
        ("ab01", "block", 1, 1), ("cd02", "block", 1, 2), ("cd02", "block", 2, 4),
        ("ab01", "block", 2, 5),
        ("ab01", "run", 1, 1), ("cd02", "run", 1, 2), ("ab01", "run", 2, 4), ("cd02", "run", 2, 5),
    ]
    for lane in (a, b):
        own = [row["run_in_session"] for row in _jsonl(lane.session.directory / "runs.jsonl")
               if row.get("event") == "start"]
        assert own == [1, 2], lane.animal
        assert [line["block_in_session"] for line in _trials(lane)] == [1, 2], lane.animal


def test_a_torn_line_a_resumed_lane_passed_over_never_costs_the_next_session_its_stage(tmp_path):
    """The Task 14 review, I1: ab01's plan moves it from Warm to Hard after two right touches; it
    reaches Hard, and the kiosk is killed mid-write of a trial's line. The restarted kiosk passes the
    torn line over and ab01 works on in Hard, its next append ending the torn line on a line of its
    own, mid-file for good; the session is ended cleanly. The next kiosk session's lane goes on in
    Hard, with no warning: its record was resumed and finished, so the carry reads it as the lane's
    resume did, one reader for both, never as a record cut short."""
    from test_kiosk_doses import _scripted
    from test_kiosk_lanes import _planned, _runs
    from test_kiosk_open import _kiosk_open, _service

    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _planned(tmp_path, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    (a,) = _lanes(service, cage, "ab01")
    for _ in range(6):  # a pass that moves the plan on runs no trial
        if len(_trials(a)) == 3:
            break
        _earn(service, "ab01")
    assert [line["block"] for line in _trials(a)] == ["Warm", "Warm", "Hard"]
    with (a.session.directory / "trials.jsonl").open("a") as handle:
        handle.write(TORN)
    del service

    again, _ = _restarted(cage)
    (a,) = _lanes(again, cage, "ab01")
    _earn(again, "ab01")
    _step(again, _end(returned=None))
    lines = (a.session.directory / "trials.jsonl").read_text().splitlines()
    assert TORN in lines[:-1]
    assert [line["block"] for line in _trials(a)][-1] == "Hard"

    _step(again, _kiosk_open())
    _scripted(again, {animal: "target" for animal in ANIMALS})
    (b,) = _lanes(again, cage, "ab01")

    assert b.session.directory.parent.parent.name != FIRST
    (start,) = _runs(b.session.directory)
    assert (start["plan"], start["start_block"]) == ("train", "Hard")
    later = b.session.directory.parent.parent.name
    assert later != FIRST
    (opened,) = [row for row in _log(cage.sessions, later)
                 if row["kind"] == "lane_opened" and row["animal"] == "ab01"]
    assert (opened["goes_on"], opened["torn"]) == ("Hard", None)
    assert not [line for line in _warnings(again, "ab01") if "cannot be read" in line]


def test_a_torn_line_is_warned_at_the_restart_that_finds_it_and_never_again(tmp_path):
    """The Task 14 review's M8: ab01's trial line is torn by a kill, and the restart warns of it;
    ab01 works on, so the torn line is mid-file for good, and the kiosk is killed again between
    trials. The second restart rebuilds ab01's lane with no warning of a half-written line: the
    one in its record is the first stopped process's, already said."""
    cage, service = _opened(tmp_path)
    (a,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    with (a.session.directory / "trials.jsonl").open("a") as handle:
        handle.write(TORN)
    del service

    once, _ = _restarted(cage)
    _lanes(once, cage, "ab01")
    assert [line for line in _warnings(once, "ab01") if "half written" in line]
    _earn(once, "ab01")
    del once

    twice, _ = _restarted(cage)
    (a,) = _lanes(twice, cage, "ab01")
    assert not [line for line in _warnings(twice, "ab01") if "half written" in line]
    assert [line["trial_in_animal"] for line in _trials(a)] == [1, 2]


def test_a_block_opened_in_a_pass_bound_to_nobody_is_mapped_at_its_end(tmp_path):
    """The Task 14 review's M4: a pass given no binding (`turn(animal, None)`, which binds nothing
    and pays nothing) still runs a trial, and the block its trial opens is numbered on the card
    then; its `numbered` row is kept for the trial's end like any other, never written while the
    trial is in flight, since the session log is written in no trial's frames (the PI,
    2026-12-07)."""
    cage, service = _opened(tmp_path, touches={"ab01": "distractor"})
    (a,) = _lanes(service, cage, "ab01")
    log = service.kiosk.log
    written = log.row
    during: list[str] = []

    def row(kind, at, **fields):
        if service.kiosk._in_trial:
            during.append(kind)
        return written(kind, at, **fields)

    log.row = row
    assert service.kiosk.turn("ab01", None)

    assert during == []
    assert [(r["animal"], r["level"], r["own"]) for r in _log(cage.sessions)
            if r["kind"] == "numbered"] == [("ab01", "run", 1), ("ab01", "block", 1)]
    assert len(_trials(a)) == 1


@pytest.mark.parametrize("how", ["ended", "paused", "stopped", "run_over"])
def test_a_lane_rebuilt_past_a_torn_line_that_runs_no_trial_keeps_its_stage(tmp_path, how):
    """The Task 14 re-review's R1: ab01 reaches Hard and the kiosk is killed with its trial line
    torn; the restarted kiosk rebuilds ab01's lane, which runs no trial before the session ends --
    the session ended at once (`ended`), the lane paused at the kill (`paused`) or stopped by staff
    (`stopped`), or its trial-count stop reached by the trial that tore, its run over at its first
    pass (`run_over`). The resume that passed the torn line over ends it on disk at once, so the
    next kiosk session's lane goes on in Hard with no warning, as when a trial follows."""
    from test_kiosk_doses import _scripted
    from test_kiosk_lanes import _planned, _runs
    from test_kiosk_open import _kiosk_open, _service

    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _planned(tmp_path, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    (a,) = _lanes(service, cage, "ab01")
    if how == "run_over":
        _step(service, _to("ab01", link.ScheduleStop(kind="trials", value=3, by=BY)))
    for _ in range(6):  # a pass that moves the plan on runs no trial
        if len(_trials(a)) == 3:
            break
        _earn(service, "ab01")
    assert [line["block"] for line in _trials(a)] == ["Warm", "Warm", "Hard"]
    if how == "paused":
        _step(service, _to("ab01", link.Pause(by=BY)))
    elif how == "stopped":
        _step(service, _to("ab01", link.Stop(by=BY)))
    with (a.session.directory / "trials.jsonl").open("a") as handle:
        handle.write(TORN)
    del service

    again, _ = _restarted(cage)
    (a,) = _lanes(again, cage, "ab01")
    # Its torn line is the crash's own, said as that, and as no damage of another kind.
    assert [line for line in _warnings(again, "ab01") if "half written" in line]
    assert not [line for line in _warnings(again, "ab01") if "no crash" in line]
    if how == "run_over":
        again.kiosk.turn("ab01", kiosk.Binding("ab01", "camera", None))
        assert a.state == kiosk.STOPPED
    _step(again, _end(returned=None))
    assert len(_trials(a)) == 3
    text = (a.session.directory / "trials.jsonl").read_text()
    assert TORN in text.splitlines() and text.endswith("\n"), text[-40:]

    _step(again, _kiosk_open())
    _scripted(again, {animal: "target" for animal in ANIMALS})
    (b,) = _lanes(again, cage, "ab01")

    (start,) = _runs(b.session.directory)
    assert (start["plan"], start["start_block"]) == ("train", "Hard")
    later = b.session.directory.parent.parent.name
    assert later != FIRST
    (opened,) = [row for row in _log(cage.sessions, later)
                 if row["kind"] == "lane_opened" and row["animal"] == "ab01"]
    assert (opened["goes_on"], opened["torn"], opened["passed"]) == ("Hard", None,
                                                                    {"trials.jsonl": 1})
    assert not [line for line in _warnings(again, "ab01")
                if "cannot be read" in line or "no crash" in line]


def _damaged(lane) -> None:
    """The lane's first trial line overwritten by something no crash does -- a hand edit, a disk
    error -- in the middle of its file."""
    path = lane.session.directory / "trials.jsonl"
    lines = path.read_text().splitlines()
    path.write_text("\n".join(["not a record", *lines[1:]]) + "\n")


def test_a_damaged_line_a_restart_reads_past_is_said_and_recorded(tmp_path):
    """The Task 14 re-review's R2: ab01's first trial line is damaged mid-file, not torn by a crash,
    and the kiosk is killed between trials. The restart rebuilds its lane, reading the line past,
    and says so: one warning in plain words that a line no crash left was read past and its trial
    is not counted, and its `lane_opened` row records it (`passed`). Never silence."""
    cage, service = _opened(tmp_path)
    (a,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _earn(service, "ab01")
    _damaged(a)
    del service

    again, _ = _restarted(cage)
    _lanes(again, cage, "ab01")

    (said,) = [line for line in _warnings(again, "ab01") if "no crash" in line]
    assert "1 line(s)" in said and "not counted" in said, said
    assert not [line for line in _warnings(again, "ab01") if "half written" in line]
    opened = [row for row in _log(cage.sessions) if row["kind"] == "lane_opened"][-1]
    assert opened["passed"] == {"trials.jsonl": 1}


def test_a_damaged_line_the_next_sessions_carry_reads_past_is_said_and_recorded(tmp_path):
    """The Task 14 re-review's R2, at the carry: ab01's first trial line is damaged mid-file and the
    kiosk session ends cleanly, with no restart; the next session's lane carries on from the record
    and says it read a line past that no crash left, its `lane_opened` row recording it."""
    from test_kiosk_doses import _scripted
    from test_kiosk_open import _kiosk_open

    cage, service = _opened(tmp_path)
    (a,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _earn(service, "ab01")
    _damaged(a)
    _step(service, _end(returned=None))

    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    (b,) = _lanes(service, cage, "ab01")

    later = b.session.directory.parent.parent.name
    assert later != FIRST
    (said,) = [line for line in _warnings(service, "ab01") if "no crash" in line]
    assert str(a.session.directory) in said, said
    (opened,) = [row for row in _log(cage.sessions, later) if row["kind"] == "lane_opened"]
    assert opened["passed"] == {"trials.jsonl": 1}


def test_an_animal_that_never_returns_after_a_restart_keeps_its_stage_with_a_warning(tmp_path):
    """The Task 8 ruling as revised (the Task 14 re-review 2, 2026-12-08): ab01 reaches Hard and the
    kiosk is killed with ab01's trial line torn, its last; restarted, the kiosk takes a boundary with
    nobody there, and ab01 never comes back before the session ends, so no resume of its lane ends the torn line. The
    next kiosk session's carry reads past it, as a lane's resume does: ab01 goes on in Hard, never
    from its first stage, and staff are warned by name of the line read past, its `lane_opened` row
    saying so. Its stage follows its record, not whether it came back."""
    from test_kiosk_doses import _scripted
    from test_kiosk_lanes import _planned, _runs
    from test_kiosk_open import _kiosk_open, _service

    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _planned(tmp_path, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    (a,) = _lanes(service, cage, "ab01")
    for _ in range(6):  # a pass that moves the plan on runs no trial
        if len(_trials(a)) == 3:
            break
        _earn(service, "ab01")
    record = a.session.directory
    with (record / "trials.jsonl").open("a") as handle:
        handle.write(TORN)
    del service

    again, _ = _restarted(cage)
    again.kiosk.step()
    _step(again, _end(returned=None))
    assert (record / "trials.jsonl").read_text().endswith(TORN)

    _step(again, _kiosk_open())
    _scripted(again, {animal: "target" for animal in ANIMALS})
    (b,) = _lanes(again, cage, "ab01")

    later = b.session.directory.parent.parent.name
    assert later != FIRST
    (start,) = _runs(b.session.directory)
    assert (start["plan"], start["start_block"]) == ("train", "Hard")
    (said,) = [line for line in _warnings(again, "ab01") if "half written" in line]
    assert str(record) in said and "goes on" in said, said
    assert not [line for line in _warnings(again, "ab01") if "no crash" in line]
    (opened,) = [row for row in _log(cage.sessions, later)
                 if row["kind"] == "lane_opened" and row["animal"] == "ab01"]
    assert opened["goes_on"] == "Hard" and str(record) in opened["torn"]
    assert opened["passed"] == {"trials.jsonl": 1}
