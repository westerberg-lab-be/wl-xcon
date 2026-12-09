"""**A kiosk lane whose own record cannot be saved keeps going, and its record is rebuilt later** (the
kiosk plan's Task 15b; the PI, 2026-12-09, asked in the UI: "Keep going, rebuild later"; the design
§5.7, "When a lane's own record cannot be written"):

- **The animal goes on.** A row a lane's file refuses -- `trials.jsonl`, `trial_starts.jsonl`, the gap
  rows, `runs.jsonl`, `welfare_notes.jsonl`, `config.json`, `controls.jsonl`,
  `parameter_changes.jsonl`, `warnings.jsonl` or `refusals.jsonl` (`record.LANE_FILES`) -- never
  stops its lane: its trials and its water go on, and every other animal's. The row, and every later
  row of that file, is carried on the kiosk's session log as a `lane_row` row; staff are warned once,
  loudly, the animal and that it goes on first, with a `fault` row naming the animal and the file.
- **The file is made whole, in order, each row once**: at the first boundary it takes rows again
  (a `fault_cleared` row), or at a restart, before the lane is rebuilt -- its trial counter, gap rows
  and stage carry coming out as if no write had failed. A restart while the disk still refuses it
  rebuilds the lane from the file and the carried rows together, and the animal goes on.
- **An End while a file is behind closes the session** (warnings over refusals), saying exactly whose
  file, how many rows and where they are, and the `closed` row lists them; the animal's next kiosk
  lane makes that record whole from the log as it reads its stage carry.
- **A rig is unchanged**: its trial loop still aborts its run on a refused write.
- The lane-fault warning (a lane a fault does stop) puts the animal and its water first, the cause
  last, so a long path never cuts them (the Task 15 re-review 2, M2); a lane fault nothing took is
  let go at the next pass (its M1).

Every kiosk test runs the real `Kiosk` and `Service` on the simulated cage (`tests/_cage.py`), the
disk refusing one animal's files at the record's one open (`record._opened`), as a full disk or a
folder's permissions refuse them. **"As if no write had failed"** is read against a twin: the same
scripted day, run again on a disk that refuses nothing, every file of the animal compared byte for
byte, the folders' roots aside.
"""

from __future__ import annotations

import dataclasses
import json
import re
import shutil
from pathlib import Path

import pytest

import _cage
from test_kiosk_controls import _scripted, _to
from test_kiosk_doses import ANIMALS, _boundary, _earn, _lanes, _opened
from test_kiosk_lanes import _planned, _runs, _warnings
from test_kiosk_open import FIRST, _kiosk_open, _log, _service
from test_kiosk_restart import _counted_plan, _lines, _play_out, _restarted, _starts
from test_service import BY, _end, _refused, _step
from wl_xcon import kiosk, link, record

#: Every lane's run seed in these tests, so a twin draws what its day drew.
SEED = 11


def _seeded(service) -> None:
    """Every lane `service`'s kiosk opens from now on draws its run from `SEED`."""
    service.kiosk.parts = dataclasses.replace(service.kiosk.parts, seed=lambda: SEED)


def _disk(monkeypatch, root: Path, animal: str, names) -> dict:
    """The disk under `root` refuses `animal`'s lane files named `names` -- each write's open, a whole
    file's temporary too -- while the returned switch's `on` holds, in every session or, once its
    `session` is set, in that one alone; reads it allows."""
    opened = record._opened
    switch = {"on": True, "session": None}
    root = str(root)

    def opening(path, mode):
        path = Path(path)
        if (switch["on"] and str(path).startswith(root) and path.parent.parent.name == animal
                and switch["session"] in (None, path.parents[2].name)
                and any(path.name == name or path.name.startswith(f".{name}.") for name in names)):
            raise PermissionError(13, "Permission denied", str(path))
        return opened(path, mode)

    monkeypatch.setattr(record, "_opened", opening)
    return switch


def _day(root: Path, monkeypatch, refused=()):
    """**One scripted kiosk day** on a cage under `root`: ab01's and cd02's lanes open, ab01, cd02 and
    ab01 each run a trial, a staff member sets ab01's target window, asks a reward past its ceiling
    (refused, a row of `refusals.jsonl`), schedules a stop by trials and edits its assignment's
    settings (its `config.json` rewritten), and ab01 runs a trial more. Between them every lane file
    gets rows. ab01's files `refused` are refused by the disk from before its lane opens."""
    cage, service = _opened(root)
    _seeded(service)
    switch = _disk(monkeypatch, root, "ab01", refused) if refused else None
    _lanes(service, cage, *ANIMALS)
    for animal in ("ab01", "cd02", "ab01"):
        _earn(service, animal)
    for command in (link.SetParameter("target_window", 4.0, BY),
                    link.SetParameter("reward_correct", 99.0, BY),
                    link.ScheduleStop(kind="trials", value=50, by=BY),
                    link.EditAssignment("ab01", {"values": {"target_window": 5.0}}, BY)):
        assert not _refused(_step(service, _to("ab01", command)))
    _earn(service, "ab01")
    return cage, service, switch


def _folder(cage, animal: str = "ab01", session: str = FIRST) -> Path:
    return cage.sessions / session / animal / record.XCON_DIRNAME


def _files(cage, root: Path, animal: str = "ab01", session: str = FIRST) -> dict[str, str]:
    """Every file of `animal`'s folder, by name, its text with the cage's root written as `ROOT`; the
    restart's `session resumed` note's record time, which is the disk's own, read as `WHEN`; and a
    gap's start after a restart, which is the session log's last instant (XC-651) and moves with
    the rows the log carries, read as `BEGAN`."""
    texts = {}
    for path in sorted(_folder(cage, animal, session).iterdir()):
        text = path.read_text().replace(str(root), "ROOT")
        text = re.sub(r"its record was last written at [^;]*;", "WHEN;", text)
        if path.name == record.TRIALS:
            text = "\n".join(_restart_gap(line) for line in text.splitlines())
        texts[path.name] = text
    return texts


def _restart_gap(line: str) -> str:
    row = json.loads(line)
    if row.get("kind") == record.GAP and row.get("began_from") == "restart":
        row.update(began="BEGAN", began_local="BEGAN", seconds="BEGAN")
        return json.dumps(row, sort_keys=True)
    return line


def _carried(cage, name: str, animal: str = "ab01", session: str = FIRST) -> list[dict]:
    return [row for row in _log(cage.sessions, session)
            if row["kind"] == record.LANE_ROW and row["animal"] == animal and row["file"] == name]


def _faults(cage, kind: str, name: str, animal: str = "ab01", session: str = FIRST) -> list[dict]:
    return [row for row in _log(cage.sessions, session) if row["kind"] == kind
            and row.get("animal") == animal and Path(row.get("file", "")).name == name]


# --- the animal goes on -----------------------------------------------------------------------------


def test_an_animal_whose_trials_file_is_refused_goes_on_working_and_drinking(tmp_path, monkeypatch):
    """Through the service's own passes: ab01 arrives and its `trials.jsonl` is refused by the disk
    from the start; then cd02 swaps in. ab01's lane runs trial after trial and each is pumped, never
    stopped; cd02's trials and water go on too, its file written as ever. Staff are told once, ab01
    and that it goes on working and drinking first, the file and the path after, with a `fault` row
    naming ab01 and the file; every one of ab01's trial lines and gap rows is in the session log, as
    `lane_row` rows, in the order its trials ran."""
    cage, service = _opened(tmp_path, script=[_cage.arrive(1.0, "ab01"), _cage.swap(30.0, "cd02")])
    _disk(monkeypatch, tmp_path, "ab01", (record.TRIALS,))
    for _ in range(60):
        cage.clock.advance(1.0)
        _step(service)
        lanes = service.kiosk.lanes
        if "cd02" in lanes and lanes["cd02"].count >= 2 and lanes["ab01"].count >= 3:
            break

    a, b = service.kiosk.lanes["ab01"], service.kiosk.lanes["cd02"]
    assert (a.state, b.state) == (kiosk.RUNNING, kiosk.RUNNING)
    assert a.count >= 3 and b.count >= 2
    assert len(cage.pump.delivered) == a.count + b.count
    assert not _log_kind(cage, "lane_stopped")
    assert not (a.session.directory / record.TRIALS).exists()
    assert len(_lines(b)) == b.count
    lines = [row["row"] for row in _carried(cage, record.TRIALS)]
    numbers = [line["trial_number"] for line in lines if line.get("kind", "trial") == "trial"]
    assert len(numbers) == a.count and numbers == sorted(numbers)
    (said,) = [line for line in _warnings(service, "ab01") if "could not be written" in line]
    assert said.startswith("ab01 goes on working and drinking: its trials.jsonl")
    assert "Permission denied" in said
    (fault,) = _faults(cage, "fault", record.TRIALS)
    assert fault["file"] == str(a.session.directory / record.TRIALS)
    assert fault["why"].startswith(said.rstrip("…")) and fault["file"] in fault["why"]


def _log_kind(cage, kind: str) -> list[dict]:
    return [row for row in _log(cage.sessions) if row["kind"] == kind]


# --- each file, made whole in order ------------------------------------------------------------------


@pytest.mark.parametrize("how", ["boundary", "restart"])
@pytest.mark.parametrize("name", record.LANE_FILES)
def test_each_lane_file_refused_is_carried_then_made_whole_as_if_no_write_had_failed(
        tmp_path, monkeypatch, name, how):
    """ab01's file `name` is refused through a whole scripted day (`_day`). ab01 goes on: every trial
    runs and is pumped, and that file's rows are carried on the session log, said once with a `fault`
    row. Then the disk takes it again, and the file is made whole -- at the next boundary, or by the
    restart before the lane is rebuilt -- with a `fault_cleared` row: every one of ab01's files then
    reads as its twin's, whose disk refused nothing, row for row, in order, each once."""
    plain_cage, plain, _ = _day(tmp_path / "plain", monkeypatch)
    cage, service, switch = _day(tmp_path / "refused", monkeypatch, (name,))

    a = service.kiosk.lanes["ab01"]
    assert (a.state, a.count) == (kiosk.RUNNING, 3)
    assert len(cage.pump.delivered) == len(plain_cage.pump.delivered) == 4
    assert _carried(cage, name)
    assert len([line for line in _warnings(service, "ab01") if "could not be written" in line]) == 1
    (fault,) = _faults(cage, "fault", name)
    assert fault["by"] == {"kind": "system", "name": "kiosk"}
    assert _files(cage, tmp_path / "refused") != _files(plain_cage, tmp_path / "plain")

    switch["on"] = False
    if how == "boundary":
        _boundary(service)
        _boundary(service)
        assert not service.kiosk._keepers["ab01"].owed
    else:
        again, _ = _restarted(cage)
        assert again.kiosk is not None and again.kiosk.held is None
        _restarted(plain_cage)

    assert _files(cage, tmp_path / "refused") == _files(plain_cage, tmp_path / "plain")
    (cleared,) = _faults(cage, "fault_cleared", name)
    assert cleared["file"] == str(_folder(cage) / name)


def test_a_file_that_refuses_its_rows_again_keeps_them_and_is_caught_up_once(tmp_path, monkeypatch):
    """ab01's `trial_starts.jsonl` is refused, then refused once more at the first boundary that tries
    it, then taken: the rows wait, in order, through the second refusal -- said once, not again --
    and are written once, never twice, and a later trial's row lands after them."""
    cage, service, switch = _day(tmp_path / "refused", monkeypatch, (record.TRIAL_STARTS,))
    plain_cage, plain, _ = _day(tmp_path / "plain", monkeypatch)

    _boundary(service)
    assert service.kiosk._keepers["ab01"].owed
    switch["on"] = False
    _boundary(service)
    for kiosk_ in (service.kiosk, plain.kiosk):
        kiosk_.turn("ab01", kiosk.Binding("ab01", "camera", None))

    numbers = [row["trial_number"] for row in _starts(service.kiosk.lanes["ab01"])]
    assert numbers == [row["trial_number"] for row in _starts(plain.kiosk.lanes["ab01"])]
    assert len(numbers) == len(set(numbers)) == 4
    assert len([line for line in _warnings(service, "ab01") if "could not be written" in line]) == 1
    assert len(_faults(cage, "fault_cleared", record.TRIAL_STARTS)) == 1


def test_a_half_written_row_is_cut_and_written_whole_once(tmp_path):
    """A refused write can leave half a row in its file. Caught up, the half is cut and the row
    written whole, once; a half line that is no beginning of an owed row -- a process killed earlier
    -- is left, on a line of its own."""
    rows = ['{"a": 1}', '{"b": 2}', '{"c": 3}']
    path = tmp_path / record.TRIALS
    path.write_text(rows[0] + "\n" + rows[1][:4])

    record.catch_up(tmp_path, record.TRIALS, rows)
    assert path.read_text().splitlines() == rows
    record.catch_up(tmp_path, record.TRIALS, rows)
    assert path.read_text().splitlines() == rows

    path.write_text('{"x": 0}\n{"half')
    record.catch_up(tmp_path, record.TRIALS, rows)
    assert path.read_text().splitlines() == ['{"x": 0}', '{"half', *rows]


def test_a_carried_row_is_rebuilt_byte_for_byte():
    """A row read back from the session log is written again as its file held it (`record.line_of`):
    keys sorted, a number as written, a whole file indented."""
    row = {"z": 1.5e-07, "a": [1, None, "é"], "m": {"y": 2, "b": float("nan")}}
    line = json.dumps(row, sort_keys=True)
    assert record.line_of(record.TRIALS, json.loads(line)) == line
    whole = json.dumps(row, indent=2, sort_keys=True)
    assert record.line_of(record.CONFIG, json.loads(whole)) == whole


# --- the restart rebuilds in order ------------------------------------------------------------------


def _carry_day(root: Path, monkeypatch, refused=()):
    """ab01 plays plan `p` -- its stage Long five trials, then Next -- and cd02 a plain run; ab01,
    ab01, cd02 and ab01 each run a trial (ab01's third owing a gap row: cd02's trial between), every
    file of ab01's refused by the disk if `refused`. The process dies; the disk takes everything
    again; `wlx taskd` starts again, cd02 runs a trial and ab01's rebuilt lane plays its plan out."""
    cage = _cage.Cage(root / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _counted_plan(root, cage)
    shutil.copy(_cage.FIXTURES / _cage.TASK, cage.tasks / _cage.TASK)  # cd02's
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _seeded(service)
    _scripted(service, {animal: "target" for animal in ANIMALS})
    switch = _disk(monkeypatch, root, "ab01", refused) if refused else None
    _lanes(service, cage, *ANIMALS)
    for animal in ("ab01", "ab01", "cd02", "ab01"):
        _earn(service, animal)
    if switch is not None:
        assert not _lines(service.kiosk.lanes["ab01"])
        switch["on"] = False
    again, _ = _restarted(cage)
    _seeded(again)
    rebuilt, _ = _lanes(again, cage, *ANIMALS)
    _earn(again, "cd02")
    _play_out(again, "ab01", most=12)
    return cage, service, again, rebuilt


def test_a_restart_rebuilds_a_lanes_record_in_order_as_if_no_write_had_failed(tmp_path,
                                                                                monkeypatch):
    """Every one of ab01's files is refused through three trials of its plan's stage Long and a gap,
    and the process dies. The restart writes each file back from the session log, in order, before
    ab01's lane is rebuilt: its count, its last trial number, its stage carry -- two more trials in
    Long, then Next -- every trial number, its gap rows and every file come out as its twin's, whose
    disk refused nothing."""
    plain = _carry_day(tmp_path / "plain", monkeypatch)
    cage, service, again, rebuilt = _carry_day(tmp_path / "refused", monkeypatch,
                                               record.LANE_FILES)

    assert [line["block"] for line in _lines(rebuilt)] == ["Long"] * 5 + ["Next"]
    assert (rebuilt.count, rebuilt.last_index, rebuilt.state) == (
        plain[3].count, plain[3].last_index, plain[3].state)
    assert [row["trial_number"] for row in _starts(rebuilt)] == [
        row["trial_number"] for row in _starts(plain[3])]
    gaps = [json.loads(line) for line in (rebuilt.session.directory / record.TRIALS)
            .read_text().splitlines() if json.loads(line).get("kind") == record.GAP]
    assert [gap["others"] for gap in gaps] == [{"cd02": 1}, {"cd02": 1}]
    assert _files(cage, tmp_path / "refused") == _files(plain[0], tmp_path / "plain")
    faulted = {Path(row["file"]).name for row in _log(cage.sessions) if row["kind"] == "fault"}
    assert {record.TRIALS, record.TRIAL_STARTS, record.RUNS, record.CONFIG} <= faulted
    assert {Path(row["file"]).name for row in _log(cage.sessions)
            if row["kind"] == "fault_cleared"} == faulted


def test_a_restart_while_the_disk_still_refuses_rebuilds_from_the_log_and_goes_on(tmp_path,
                                                                                  monkeypatch):
    """ab01's `trials.jsonl` and `trial_starts.jsonl` are refused through two trials of stage Long, and
    still refused when `wlx taskd` starts again. The restart cannot write them, so it says so, and
    ab01's lane is rebuilt from its files and the rows the session log carries together: its count
    and stage go on and no trial number is taken twice. Its next trials are carried too, and once the
    disk takes the files they hold every trial, in order."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _counted_plan(tmp_path, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    switch = _disk(monkeypatch, tmp_path, "ab01", (record.TRIALS, record.TRIAL_STARTS))
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _earn(service, "ab01")

    again, _ = _restarted(cage)
    assert again.kiosk.held is None
    said = [line for line in _warnings(again, "ab01") if "still cannot be written" in line]
    assert len(said) == 2 and all(line.startswith("ab01 goes on working and drinking") for line in said)
    (rebuilt,) = _lanes(again, cage, "ab01")
    assert (rebuilt.count, rebuilt.last_index, rebuilt.state) == (2, 2, kiosk.RUNNING)
    _play_out(again, "ab01", most=12)
    switch["on"] = False
    _boundary(again)

    assert [line["block"] for line in _lines(rebuilt)] == ["Long"] * 5 + ["Next"]
    numbers = [row["trial_number"] for row in _starts(rebuilt)]
    assert numbers == sorted(set(numbers)) and len(numbers) == 6


# --- the End -----------------------------------------------------------------------------------------


def _planned_day(root: Path, monkeypatch, refused):
    """ab01 plays plan `train` (Warm, then Hard after two right touches) on a cage under `root`, its
    files `refused` by the disk, and reaches Hard."""
    cage = _cage.Cage(root / "cage", [_cage.Animal(animal) for animal in ANIMALS], [])
    _planned(root, cage)
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    switch = _disk(monkeypatch, root, "ab01", refused)
    (a,) = _lanes(service, cage, "ab01")
    for _ in range(6):
        if [row["row"].get("block") for row in _carried(cage, record.TRIALS)][-1:] == ["Hard"]:
            break
        _earn(service, "ab01")
    return cage, service, switch


def test_an_end_while_a_lane_record_is_behind_closes_and_says_what_is_left_and_where(
        tmp_path, monkeypatch):
    """ab01's `runs.jsonl` and `trials.jsonl` are refused while it reaches Hard, and staff End the
    session with them still refused. The End closes it -- never refused over a lane's record -- and
    says exactly whose files are behind, by how many rows, and where they are; the `closed` row lists
    them. The disk takes them again, and ab01's next kiosk lane reads its carry from that record made
    whole from the closed session's log: it goes on in Hard, and the closed session's files now hold
    every row, its run's end row too."""
    cage, service, switch = _planned_day(tmp_path, monkeypatch, (record.RUNS, record.TRIALS))

    _step(service, _end(returned=None))

    assert service.kiosk is None
    carried = {name: len(_carried(cage, name)) for name in (record.RUNS, record.TRIALS)}
    (closed,) = _log_kind(cage, "closed")
    assert closed["behind"] == {"ab01": {record.RUNS: carried[record.RUNS],
                                         record.TRIALS: carried[record.TRIALS]}}
    assert carried[record.RUNS] == 2  # its run's start and its end, which the End wrote
    (said,) = [line for line in _warnings(service, "ab01") if "ends with lane records behind" in line]
    assert (f"ab01's {record.RUNS} (2 row(s)), {record.TRIALS} ({carried[record.TRIALS]} row(s))"
            in said)
    assert str(cage.sessions / FIRST / "kiosk" / kiosk.SESSION_LOG) in said
    assert not (_folder(cage) / record.RUNS).exists()

    switch["on"] = False
    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    (b,) = _lanes(service, cage, "ab01")

    (start,) = _runs(b.session.directory)
    assert (start["plan"], start["start_block"]) == ("train", "Hard")
    runs = _runs(_folder(cage))
    assert [row["event"] for row in runs] == ["start", "end"]
    assert runs == [row["row"] for row in _carried(cage, record.RUNS)]
    assert [json.loads(line) for line in (_folder(cage) / record.TRIALS).read_text()
            .splitlines()] == [row["row"] for row in _carried(cage, record.TRIALS)]


def test_a_closed_record_the_disk_still_refuses_still_carries_its_stage(tmp_path, monkeypatch):
    """As above, but the disk still refuses ab01's closed record when its next lane opens: the carry
    reads the files and the rows the closed session's log carries together, and ab01 goes on in
    Hard; the files stay behind, the log holding every row."""
    cage, service, switch = _planned_day(tmp_path, monkeypatch, (record.RUNS, record.TRIALS))
    _step(service, _end(returned=None))
    assert service.kiosk is None
    switch["session"] = FIRST

    _step(service, _kiosk_open())
    _scripted(service, {animal: "target" for animal in ANIMALS})
    (b,) = _lanes(service, cage, "ab01")

    assert b.session.directory.parent.parent.name != FIRST
    (start,) = _runs(b.session.directory)
    assert (start["plan"], start["start_block"]) == ("train", "Hard")
    assert not (_folder(cage) / record.RUNS).exists()


def test_an_end_once_the_disk_takes_the_files_leaves_them_whole(tmp_path, monkeypatch):
    """ab01's `runs.jsonl` is refused while it works, then taken again just before the End: the End
    writes every row it owes, in order, with a `fault_cleared` row, and closes with nothing behind."""
    cage, service, switch = _planned_day(tmp_path, monkeypatch, (record.RUNS,))
    switch["on"] = False

    _step(service, _end(returned=None))

    assert service.kiosk is None
    (closed,) = _log_kind(cage, "closed")
    assert "behind" not in closed
    assert [row["event"] for row in _runs(_folder(cage))] == ["start", "end"]
    assert _runs(_folder(cage)) == [row["row"] for row in _carried(cage, record.RUNS)]
    assert len(_faults(cage, "fault_cleared", record.RUNS)) == 1


# --- a rig is unchanged ------------------------------------------------------------------------------


def test_a_rigs_refused_trial_line_still_aborts_its_run(tmp_path, monkeypatch):
    """A rig's session has no keeper: its `trials.jsonl` refused by the disk, its trial loop aborts the
    run as it always has -- the disk's error raised, the run's end row saying the fault -- and nothing
    is carried anywhere."""
    from test_taskd import _runs as _rig_runs
    from test_taskd import _session, _spec

    session = _session(_spec(tmp_path, trials=3))
    assert session.keeper is None
    _disk(monkeypatch, tmp_path, session.directory.parent.name, ())
    opened = record._opened

    def refusing(path, mode):
        if Path(path).name == record.TRIALS:
            raise PermissionError(13, "Permission denied", str(path))
        return opened(path, mode)

    monkeypatch.setattr(record, "_opened", refusing)

    with pytest.raises(PermissionError):
        session.run()

    end = _rig_runs(session)[-1]
    assert (end["event"], end["stop_kind"]) == ("end", "fault")
    assert "Permission denied" in end["stopped_because"]
    assert not (session.directory / record.TRIALS).exists()


# --- the lane-fault warning (the Task 15 re-review 2, M1 and M2) ------------------------------------


def test_a_lane_fault_warning_keeps_the_animal_and_its_water_whatever_the_cause_runs_to():
    """A lane a fault stops is said with the animal and its water first and the cause last, so a cause
    naming a path longer than a warning keeps (`link.NOTE_LIMIT`) cuts only the cause; a refused
    record write is said the same way, the animal going on."""
    long = "/" + "deep/" * 200 + "trials.jsonl"
    stopped = link.cut(kiosk._lane_faulted("ab01", FIRST, RuntimeError(long)), link.NOTE_LIMIT)
    assert stopped.startswith(f"ab01's lane stopped: ab01 gets no more trials, and so no water from "
                              f"the kiosk, for the rest of kiosk session {FIRST}")
    assert "End this session and open a new one" in stopped and stopped.endswith("…")
    going = link.cut(kiosk._lane_file_sentence(
        "ab01", record.TRIALS, FIRST, Path(long), PermissionError(13, "Permission denied", long)),
        link.NOTE_LIMIT)
    assert going.startswith(f"ab01 goes on working and drinking: its {record.TRIALS} in kiosk "
                            f"session {FIRST} could not be written")
    assert "rebuilt from the log at a restart" in going and going.endswith("…")


def test_a_lane_fault_nothing_took_is_let_go_at_the_next_pass(tmp_path):
    """The Task 15 re-review 2, M1: a lane fault contained by no service -- a pass turned by hand --
    is let go at the kiosk's next boundary, its exception with it, never held until the next fault."""
    cage, service = _opened(tmp_path)
    _lanes(service, cage, *ANIMALS)
    service.kiosk.calibration = None
    with pytest.raises(kiosk.Uncalibrated):
        _earn(service, "ab01")
    assert service.kiosk.lane_fault is not None

    _boundary(service)

    assert service.kiosk.lane_fault is None
