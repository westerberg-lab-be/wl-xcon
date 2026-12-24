"""The kiosk camera's logs of its pictures, copied into a kiosk session's folder at its close
(`picturelog`; XC-933; the kiosk design §5.4b). The logs are wl-xarcade's own program's
(`tests/fixtures/picture-logs/README.md`), their times moved into the session's."""

from __future__ import annotations

import errno
import json
import os
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import _pipeline
import test_handoff as handing
from test_bridge import _taskd
from wl_xcon import cli, handoff, kiosk, picturelog, service
from wl_xcon.kiosk import SessionLog

LOGS = Path(__file__).parent / "fixtures" / "picture-logs"
#: 2027-01-15 08:00 UTC, the demo kiosk's clock.
WALL = 1.8e9
BOOT = "c55a3cf8-81a3-4562-b857-0098bd1c992a"
FIELDS = {"kind", "at", "at_local", "file", "run", "format", "boot_id", "start", "stop",
          "still_going", "rows", "copied", "problem"}


def _sample(kind: str, which: int = 0) -> bytes:
    return sorted((LOGS / kind).glob("*/2*.csv"))[which].read_bytes()


def _put(folder: Path, text: bytes, at: float, mark: str = "00aa", *, mono: float | None = None) -> str:
    """The log `text` as if its run had started at `at`, put where the program would: its name, its
    UTC times and, given `mono`, its running clock moved. Its run's name."""
    start = json.loads(text.partition(b"\n")[0][2:])["start"]
    run = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(at)) + "-" + mark
    text = text.replace(start["run"].encode(), run.encode())
    for was, by in ((start["utc_ns"], round(at * 1e9) - start["utc_ns"]),
                    (start["mono_ns"], 0 if mono is None else round(mono * 1e9) - start["mono_ns"])):
        near = str(was)[:4].encode()  # The clock's first digits, which only its own numbers have.
        text = re.sub(rb"(?<![0-9])" + near + rb"[0-9]{%d}(?![0-9])" % (len(str(was)) - 4),
                      lambda found: str(int(found[0]) + by).encode(), text)
    day = folder / time.strftime("%Y-%m-%d", time.gmtime(at))
    day.mkdir(parents=True, exist_ok=True)
    (day / f"{run}.csv").write_bytes(text)
    return run


def _closed(tmp_path, began=WALL, ended=WALL + 3600) -> Path:
    """A closed kiosk session's `kiosk/`, its log alone."""
    shared = tmp_path / "2027-01-15_01" / "kiosk"
    log = SessionLog(shared)
    log.row("opened", began)
    log.row("closed", ended)
    return shared


def _rows(shared: Path) -> list[dict]:
    return [row for row in map(json.loads, (shared / "session.jsonl").read_text().splitlines())
            if row["kind"] == picturelog.ROW]


def _file(shared: Path, folder, now=lambda: WALL + 3700) -> list[str]:
    log = [json.loads(line) for line in (shared / "session.jsonl").read_text().splitlines()]
    return [said for said in picturelog.file(shared, folder, log, now) if said is not None]


def _runs(shared: Path) -> list[str]:
    return [row["run"] for row in _rows(shared)]


def _warned(serving) -> list[str]:
    return [control.said for control in serving.controls if control.kind == "warning"]


# --- the whole path --------------------------------------------------------------------------------


def _session(tmp_path):
    serving, page, folder = handing._demo_kiosk(tmp_path)
    serving.kiosk_pictures = tmp_path / "pictures"
    serving.kiosk_pictures.mkdir()
    handing._works(page, serving, 1)
    serving.wall_clock = lambda: WALL + 600
    return serving, page, folder


def test_a_kiosk_sessions_logs_are_in_its_folder_and_its_marker_and_the_pipeline_takes_it_in(tmp_path):
    serving, page, folder = _session(tmp_path)
    before = _put(serving.kiosk_pictures, _sample("stopped"), WALL - 7200, "0001")
    runs = [_put(serving.kiosk_pictures, _sample("lost", which), WALL + 60 * which, f"000{which + 2}")
            for which in range(5)]
    going = _put(serving.kiosk_pictures, _sample("killed") + b"211,70333", WALL + 500, "0009")
    day = serving.kiosk_pictures / "2027-01-15"
    (day / "kept.csv").write_text("not a log\n")
    (day / f"{going}-3.jpg").write_bytes(b"jpeg")
    handing._ended(serving, page)
    shared = folder / "kiosk"
    assert not _rows(shared) and not (shared / "pictures").exists(), "nothing in the End itself"
    handing._settled(serving)

    assert before not in _runs(shared)
    assert _runs(shared) == [*runs, going]
    for row in _rows(shared):
        source = (day / f"{row['run']}.csv").read_bytes()
        copy = shared / row["file"]
        assert set(row) == FIELDS and row["problem"] is None
        assert row["file"] == f"pictures/{row['run']}.csv"
        assert copy.read_bytes() == source.rpartition(b"\n")[0] + b"\n", "to its last whole line"
        start = json.loads(source.splitlines()[0][2:])["start"]
        assert (row["format"], row["boot_id"]) == (1, BOOT)
        assert row["start"] == {name: start[name] for name in ("mono_ns", "utc_ns")}
        assert row["rows"] == len(re.findall(rb"(?m)^[0-9].*\n", source))
        assert set(row["copied"]) == {"boot_id", "mono_ns", "utc_ns"}
        if row["run"] == going:
            assert row["still_going"] is True and row["stop"] is None
        else:
            stop = json.loads(source.splitlines()[-1][2:])["stop"]
            assert row["still_going"] is False
            assert row["stop"] == {name: stop[name] for name in ("mono_ns", "utc_ns")}
    assert sorted(path.name for path in (shared / "pictures").iterdir()) == sorted(
        f"{run}.csv" for run in (*runs, going)), "no picture, no kept.csv, nothing half copied"

    marker = _pipeline.their_done.DoneMarker.from_yaml((shared / "DONE").read_text())
    assert {entry.path for entry in marker.files} == handing._every_file(shared) - {"DONE"}
    pipeline = _pipeline.Pipeline(folder.parent)
    assert pipeline.kiosk.unlisted_files(folder) == []
    assert pipeline.kiosk.check_animal(folder, folder / "ab01", verify=True)[0] == "ready"
    assert set(pipeline.scan_paths().values()) == {"ingested"} and pipeline.quarantined == {}
    assert not [said for said in _warned(serving) if "picture" in said]


def test_a_close_a_restart_finishes_copies_them_too_each_once(tmp_path):
    serving, page, folder = _session(tmp_path)
    runs = [_put(serving.kiosk_pictures, _sample("lost", which), WALL + 60 * which, f"000{which}")
            for which in range(3)]
    handing._ended(serving, page)
    shared = folder / "kiosk"
    while len(_rows(shared)) < 1:
        serving.step()
    serving.shutdown()
    assert not (shared / "DONE").exists()
    # A power cut's leftovers: a half copy, and a copy whose row was never written.
    (shared / "pictures" / f".{runs[1]}.csv.999999.tmp").write_bytes(b"half")
    (shared / "pictures" / f"{runs[1]}.csv").write_bytes(b"old")

    for _slice in handoff.write(folder, now=lambda: WALL + 9000, pictures=serving.kiosk_pictures):
        pass
    assert _runs(shared) == runs
    assert sorted(path.stem for path in (shared / "pictures").iterdir()) == runs
    assert (shared / "pictures" / f"{runs[1]}.csv").read_bytes() == _sample_of(serving, runs[1])
    marker = _pipeline.their_done.DoneMarker.from_yaml((shared / "DONE").read_text())
    assert {entry.path for entry in marker.files} == handing._every_file(shared) - {"DONE"}


def _sample_of(serving, run: str) -> bytes:
    return (serving.kiosk_pictures / "2027-01-15" / f"{run}.csv").read_bytes()


def test_a_session_open_beside_it_waits_for_one_slice(tmp_path, monkeypatch):
    """The copying is taken a slice at a time, and the time another session holds it is not counted
    against its bound."""
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample("stopped"), WALL)
    monkeypatch.setattr(picturelog, "SLICE", 1000)
    clock = [0.0]
    monkeypatch.setattr(picturelog, "_clock", lambda: clock[0])
    slices = 0
    log = [json.loads(line) for line in (shared / "session.jsonl").read_text().splitlines()]
    for _slice in picturelog.file(shared, folder, log, lambda: WALL + 3700):
        slices += 1
        clock[0] += 10 * picturelog.WORK_S
    (row,) = _rows(shared)
    assert slices >= 13 and row["problem"] is None and row["rows"] == 213
    assert (shared / "pictures" / f"{run}.csv").read_bytes() == _sample_of_folder(folder, run)


def _sample_of_folder(folder: Path, run: str) -> bytes:
    (path,) = folder.glob(f"*/{run}.csv")
    return path.read_bytes()


def test_the_command_copies_them_from_the_folder_it_is_given(tmp_path, capsys):
    serving, page, folder = _session(tmp_path)
    run = _put(serving.kiosk_pictures, _sample("stopped"), WALL)
    handing._ended(serving, page)
    assert cli.main(["hand-over", str(folder), "--kiosk-pictures", str(serving.kiosk_pictures)]) == 1
    assert "written to in the last 60 s" in capsys.readouterr().err
    # Its animals' records settled, and its own log not.
    handing._aged(folder)
    os.utime(folder / "kiosk" / "session.jsonl")
    assert cli.main(["hand-over", str(folder), "--kiosk-pictures", str(serving.kiosk_pictures)]) == 1
    capsys.readouterr()
    assert not _rows(folder / "kiosk"), "beside a running service nothing is copied"
    handing._aged(folder)
    assert cli.main(["hand-over", str(folder), "--kiosk-pictures", str(serving.kiosk_pictures)]) == 0
    assert "No --kiosk-pictures" not in capsys.readouterr().err
    assert _runs(folder / "kiosk") == [run] and (folder / "kiosk" / "DONE").exists()
    handing._aged(folder)
    assert cli.main(["hand-over", "--again", str(folder)]) == 0
    assert _runs(folder / "kiosk") == [run], "a marker made again copies nothing"


def test_the_command_says_when_it_was_given_no_folder(tmp_path, capsys):
    serving, page, folder = _session(tmp_path)
    handing._ended(serving, page)
    handing._aged(folder)
    assert cli.main(["hand-over", str(folder)]) == 0
    assert "No --kiosk-pictures was given" in capsys.readouterr().err


def test_the_folder_is_a_kiosks_flag_and_reaches_its_service(tmp_path, monkeypatch):
    given = _taskd(tmp_path, "--bridge", "/dev/x", "--kiosk-pictures", tmp_path)
    with pytest.raises(SystemExit, match="--bridge and --kiosk-pictures are a kiosk's"):
        cli.main([arg for arg in given if arg != "--kiosk"])
    handed = []
    port = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(service, "_bridge_opened", lambda _args: port)
    monkeypatch.setattr(service, "_kiosk_devices", lambda _args: {})
    monkeypatch.setattr(service, "_run", lambda _args, parts: handed.append(parts) or 0)
    assert cli.main(given) == 0
    assert handed == [{"bridge": port, "kiosk_pictures": tmp_path}]


# --- which runs ------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind, at, taken", [
    ("stopped", WALL - 7, True),         # 7 s long: it ends as the session opens
    ("stopped", WALL - 600, False),
    ("stopped", WALL + 3599, True),
    ("stopped", WALL + 3700, False),     # after the close
    ("killed", WALL - 3 * 86400, True),  # no stop line, and none after it: going on still
])
def test_a_run_is_taken_when_it_overlaps_the_session(tmp_path, kind, at, taken):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample(kind), at)
    assert _file(shared, folder) == []
    assert _runs(shared) == ([run] if taken else [])


def test_a_run_cut_off_before_the_session_is_not_its_own_once_another_has_started(tmp_path):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    _put(folder, _sample("killed"), WALL - 9000, "0001")
    _put(folder, _sample("stopped"), WALL - 8000, "0002")
    cut = _put(folder, _sample("killed"), WALL + 60, "0003")
    last = _put(folder, _sample("stopped"), WALL + 90, "0004")
    _file(shared, folder)
    assert _runs(shared) == [cut, last]


def test_a_session_and_a_run_across_midnight_utc(tmp_path):
    midnight = WALL + 16 * 3600
    assert time.gmtime(midnight)[3:6] == (0, 0, 0)
    folder, shared = tmp_path / "pictures", _closed(tmp_path, midnight - 100, midnight + 100)
    runs = [_put(folder, _sample("lost", which), at, f"000{which}")
            for which, at in enumerate((midnight - 50, midnight - 0.3, midnight + 50))]
    _file(shared, folder)
    assert _runs(shared) == runs
    assert len(list(folder.iterdir())) == 2


def test_a_run_of_this_boot_is_placed_by_the_running_clock_and_no_other_is(tmp_path, monkeypatch):
    """This computer's date was five hours behind as the run began: its running clock says it was in the
    session, where that clock is this boot's; of another boot, only UTC can say."""
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    mono = time.clock_gettime(time.CLOCK_MONOTONIC)
    # The close is 100 s ago on the session's clock; the run started 200 s ago, named 5 h early.
    run = _put(folder, _sample("stopped"), WALL - 5 * 3600, mono=mono - 200)
    monkeypatch.setattr(picturelog, "boot_id", lambda: "another")
    _file(shared, folder)
    assert _runs(shared) == []
    monkeypatch.setattr(picturelog, "boot_id", lambda: BOOT)
    _file(shared, folder)
    assert _runs(shared) == [run]


def test_a_run_with_no_picture_is_copied(tmp_path):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    lines = _sample("stopped").splitlines(keepends=True)
    _put(folder, b"".join([*lines[:2], lines[-1]]), WALL)
    assert _file(shared, folder) == []
    (row,) = _rows(shared)
    assert (row["rows"], row["still_going"], row["problem"]) == (0, False, None)
    assert (shared / row["file"]).exists()


# --- whatever is wrong with them -------------------------------------------------------------------


def test_no_folder_given_is_a_row_and_no_warning(tmp_path):
    shared = _closed(tmp_path)
    assert _file(shared, None) == [] and _file(shared, None) == []
    (row,) = _rows(shared)
    assert set(row) == FIELDS
    assert (row["file"], row["run"], row["problem"]) == (None, None, picturelog.UNSET)


@pytest.mark.parametrize("made", ["missing", "a file"])
def test_a_folder_that_cannot_be_read_is_a_row_and_a_warning(tmp_path, made):
    shared = _closed(tmp_path)
    if made == "a file":
        (tmp_path / "pictures").write_text("")
    (said,) = _file(shared, tmp_path / "pictures")
    (row,) = _rows(shared)
    assert row["run"] is None and "could not be read" in row["problem"]
    assert row["problem"] in said and str(tmp_path / "pictures") in said


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_a_day_or_a_log_not_allowed_is_named_and_the_others_are_copied(tmp_path):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    shut = _put(folder, _sample("lost"), WALL + 60, "0001")
    read = _put(folder, _sample("lost"), WALL + 90, "0002")
    (folder / "2027-01-15" / f"{shut}.csv").chmod(0)
    (folder / "2027-01-14").mkdir(mode=0)
    try:
        (said,) = _file(shared, folder)
    finally:
        (folder / "2027-01-14").chmod(0o700)
    first, second, day = _rows(shared)
    assert (first["run"], first["file"], second["run"], second["problem"]) == (shut, None, read, None)
    assert "Permission denied" in first["problem"]
    assert day["run"] is None and "2027-01-14" in day["problem"] and "more like it" in said


def test_odd_things_with_a_logs_name_are_rows_and_hold_nothing_up(tmp_path):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    day = folder / "2027-01-15"
    day.mkdir(parents=True)
    name = "20270115T0800{}Z-00aa.csv".format
    (day / name("01")).mkdir()
    os.mkfifo(day / name("02"))
    (day / name("03")).write_bytes(b"")
    (day / name("04")).write_bytes(bytes(range(256)).replace(b"\n", b"") * 1000)
    (day / name("05")).write_bytes(b"\xff\x00garbage\n1,2\nhalf")
    (day / name("06")).write_bytes(b"# " + b"[" * 60000 + b"\n")
    (day / "2 my notes.csv").write_text("hello\n")
    (day / name("07")).symlink_to(day / "nowhere")
    (folder / "2027-01-10").mkdir()
    (folder / "2027-01-10" / "2 older notes.csv").write_text("hello\n")
    assert len(_file(shared, folder)) == 1
    rows = {row["run"][13:15] if row["run"].startswith("2027") else row["run"]: row
            for row in _rows(shared)}
    assert set(rows) == {"01", "02", "03", "04", "05", "06", "07", "2 my notes"}
    assert all(row["problem"] and row["start"] is None for row in rows.values())
    assert "not a plain file" in rows["01"]["problem"] and "not a plain file" in rows["02"]["problem"]
    assert "no whole line" in rows["03"]["problem"] and "no whole line" in rows["04"]["problem"]
    assert "no start line" in rows["05"]["problem"]
    assert (shared / rows["05"]["file"]).read_bytes() == b"\xff\x00garbage\n1,2\n"
    assert sorted(path.name for path in (shared / "pictures").iterdir()) == [name("05"), name("06")]


@pytest.mark.parametrize("kind", ["write", "rename", "room"])
def test_a_disk_that_fills_leaves_no_half_copy_and_the_marker_is_written(tmp_path, monkeypatch, kind):
    serving, page, folder = _session(tmp_path)
    run = _put(serving.kiosk_pictures, _sample("stopped"), WALL)
    handing._ended(serving, page)

    if kind == "room":
        monkeypatch.setattr(picturelog, "SPARE", 1 << 62)
    elif kind == "write":
        real = os.fsync

        def full(handle):
            if os.fstat(handle).st_size == len(_sample("stopped")):
                raise OSError(errno.ENOSPC, "No space left on device")
            real(handle)
        monkeypatch.setattr(os, "fsync", full)
    else:
        moved = os.replace

        def refused(source, target):
            if "pictures" in str(target):
                raise OSError(errno.ENOSPC, "No space left on device")
            moved(source, target)
        monkeypatch.setattr(os, "replace", refused)
    handing._settled(serving)
    shared = folder / "kiosk"
    (row,) = _rows(shared)
    assert (row["run"], row["file"], row["rows"], row["copied"]) == (run, None, 0, None)
    assert row["start"] and row["stop"], "its run is known all the same"
    assert ("too little room" if kind == "room" else "No space left") in row["problem"]
    assert not (shared / "pictures").exists() or not list((shared / "pictures").iterdir())
    assert (shared / "DONE").exists()
    (said,) = [said for said in _warned(serving) if "pictures" in said]
    assert run in said


def test_a_copy_past_the_time_allowed_is_cut_at_a_whole_line_and_says_so(tmp_path, monkeypatch):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    first = _put(folder, _sample("stopped"), WALL, "0001")
    second = _put(folder, _sample("lost"), WALL + 60, "0002")
    monkeypatch.setattr(picturelog, "SLICE", 1000)
    clock, real = [0.0], os.pread
    monkeypatch.setattr(picturelog, "_clock", lambda: clock[0])

    def slow(handle, count, at):
        if count == 1000:
            clock[0] += picturelog.WORK_S / 2.5
        return real(handle, count, at)
    monkeypatch.setattr(os, "pread", slow)
    assert len(_file(shared, folder)) == 1
    cut, left = _rows(shared)
    source, copy = _sample_of_folder(folder, first), (shared / cut["file"]).read_bytes()
    assert cut["run"] == first and cut["problem"].startswith("cut: only its first")
    assert source.startswith(copy) and copy.endswith(b"\n") and 2000 < len(copy) <= 3000
    assert cut["rows"] == copy.count(b"\n") - 2
    assert cut["stop"] is not None and cut["still_going"] is False, "the run's own stop"
    assert (left["run"], left["file"]) == (second, None) and "time allowed" in left["problem"]


def test_a_log_still_written_is_copied_as_it_was_when_its_copy_began(tmp_path, monkeypatch):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample("killed"), WALL)
    (path,) = folder.glob("*/2*.csv")
    was = path.read_bytes()
    monkeypatch.setattr(picturelog, "SLICE", 1000)
    log = [json.loads(line) for line in (shared / "session.jsonl").read_text().splitlines()]
    for _slice in picturelog.file(shared, folder, log, lambda: WALL + 3700):
        with path.open("ab") as out:
            out.write(b"300,1,2,3,4,\n" if (shared / "pictures").exists() else b"")
    assert _runs(shared) == [run]
    assert (shared / "pictures" / f"{run}.csv").read_bytes() == was


def test_a_fault_of_its_own_is_a_row_and_the_marker_is_written(tmp_path, monkeypatch):
    serving, page, folder = _session(tmp_path)
    monkeypatch.setattr(picturelog, "_found", lambda *_: 1 / 0)
    handing._ended(serving, page)
    handing._settled(serving)
    (row,) = _rows(folder / "kiosk")
    assert row["run"] is None and "ZeroDivisionError" in row["problem"]
    assert (folder / "kiosk" / "DONE").exists()


def test_a_row_the_log_refuses_is_said_and_raises_nothing(tmp_path, monkeypatch):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    _put(folder, _sample("stopped"), WALL)

    def full(*_args, **_fields):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(SessionLog, "row", full)
    (said,) = _file(shared, folder)
    assert "a row of its session log could not be written" in said


def test_an_old_sessions_last_rows_do_not_have_it_read_through(tmp_path):
    """`kiosk._closed_before` finds the `closed` row behind the camera's rows."""
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    for which in range(3):
        _put(folder, _sample("lost"), WALL + 60 * which, f"000{which}")
    _file(shared, folder)
    log = shared / "session.jsonl"
    assert len(_rows(shared)) == 3
    assert kiosk._closed_before(log, "2027-01-16") and not kiosk._closed_before(log, "2027-01-15")
