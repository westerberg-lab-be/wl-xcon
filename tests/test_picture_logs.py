"""The kiosk camera's logs of its pictures, copied into a kiosk session's folder at its close
(`picturelog`; XC-933; the kiosk design §5.4b). The logs are wl-xarcade's own program's
(`tests/fixtures/picture-logs/README.md`), their times moved into the session's."""

from __future__ import annotations

import errno
import json
import os
import re
import signal
import stat
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import _pipeline
import test_handoff as handing
from test_bridge import _taskd
from wl_xcon import cli, handoff, kiosk, link, picturelog, service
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


def _long_on(monkeypatch) -> float:
    """This computer's running clock, set as if it had been on for ten days: a log hours old then has a
    time after its start, on a computer just started too, as CI's are."""
    real, ahead = time.clock_gettime, 10 * 86400
    monkeypatch.setattr(time, "clock_gettime",
                        lambda which: real(which) + (ahead if which == time.CLOCK_MONOTONIC else 0))
    return time.clock_gettime(time.CLOCK_MONOTONIC)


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
    said = picturelog.file(shared, folder, log, now)
    return [] if said is None else [said]


def _runs(shared: Path) -> list[str]:
    return [row["run"] for row in _rows(shared)]


def _warned(serving, kind: str = "warning") -> list[str]:
    return [control.said for control in serving.controls if control.kind == kind]


def _until(serving, done) -> None:
    """The service's idle passes until `done()`, a process of its own given the time it takes."""
    before = time.monotonic()
    while not done():
        serving.step()
        time.sleep(0.01)
        assert time.monotonic() - before < 60, _warned(serving)


def _settled(serving) -> None:
    _until(serving, lambda: not serving._handing() and not serving._apart)


def _written(folder: Path, pictures, now=lambda: WALL + 9000) -> list[tuple[str, str]]:
    """The session handed over in this process, and what it said."""
    return [told for told in handoff.write(folder, now=now, pictures=pictures) if told is not None]


def _marked(shared: Path) -> None:
    """Its `DONE` lists every file as it is."""
    marker = _pipeline.their_done.DoneMarker.from_yaml((shared / "DONE").read_text())
    assert {entry.path for entry in marker.files} == handing._every_file(shared) - {"DONE"}
    for entry in marker.files:
        assert handoff._blake3("")((shared / entry.path).read_bytes()).hexdigest() == entry.blake3


# --- the whole path --------------------------------------------------------------------------------


def _session(tmp_path):
    serving, page, folder = handing._demo_kiosk(tmp_path)
    serving.kiosk_pictures = tmp_path / "pictures"
    serving.kiosk_pictures.mkdir()
    handing._works(page, serving, 1)
    serving.wall_clock = lambda: WALL + 600
    return serving, page, folder


def test_a_kiosk_sessions_logs_are_in_its_folder_and_its_marker_and_the_pipeline_takes_it_in(
        tmp_path, monkeypatch):
    """By a process of its own: nothing of `picturelog` runs in the service's."""
    serving, page, folder = _session(tmp_path)
    monkeypatch.setattr(picturelog, "file", lambda *_: 1 / 0)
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
    _settled(serving)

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

    assert _rows(shared)[-1]["at"] == pytest.approx(WALL + 600, abs=60), "on the service's clock"
    _marked(shared)
    pipeline = _pipeline.Pipeline(folder.parent)
    assert pipeline.kiosk.unlisted_files(folder) == []
    assert pipeline.kiosk.check_animal(folder, folder / "ab01", verify=True)[0] == "ready"
    assert set(pipeline.scan_paths().values()) == {"ingested"} and pipeline.quarantined == {}
    assert not [said for said in _warned(serving) if "picture" in said]
    (said,) = [said for said in _warned(serving, "note") if "camera logs are being copied" in said]
    assert folder.name in said


def test_a_close_a_restart_finishes_copies_them_too_each_once(tmp_path, monkeypatch):
    serving, page, folder = _session(tmp_path)
    runs = [_put(serving.kiosk_pictures, _sample("lost", which), WALL + 60 * which, f"000{which}")
            for which in range(3)]
    handing._ended(serving, page)
    shared, real = folder / "kiosk", picturelog._copied

    def cut_short(run, *rest):
        if run.path.stem == runs[1]:
            raise KeyboardInterrupt
        real(run, *rest)
    with monkeypatch.context() as patched:
        patched.setattr(picturelog, "_copied", cut_short)
        with pytest.raises(KeyboardInterrupt):
            _written(folder, serving.kiosk_pictures)
    assert _runs(shared) == runs[:1] and not (shared / "DONE").exists()
    # A power cut's leftovers: a half copy, its process's number another program's now (this one's
    # parent), and a copy whose row was never written.
    (shared / "pictures" / f".{runs[1]}.csv.{os.getppid()}.tmp").write_bytes(b"half")
    (shared / "pictures" / f"{runs[1]}.csv").write_bytes(b"old")

    assert [kind for kind, _said in _written(folder, serving.kiosk_pictures)] == ["note"]
    assert _runs(shared) == runs
    assert sorted(path.stem for path in (shared / "pictures").iterdir()) == runs
    assert (shared / "pictures" / f"{runs[1]}.csv").read_bytes() == _sample_of_folder(
        serving.kiosk_pictures, runs[1])
    _marked(shared)


def test_a_copy_gone_by_a_power_cut_is_made_again(tmp_path):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample("stopped"), WALL)
    _file(shared, folder)
    (shared / "pictures" / f"{run}.csv").unlink()
    assert _file(shared, folder) == [] and _runs(shared) == [run, run]
    assert (shared / "pictures" / f"{run}.csv").exists()


def test_a_log_there_was_no_room_for_is_tried_again_while_there_is_no_marker(tmp_path, monkeypatch):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample("stopped"), WALL)
    with monkeypatch.context() as patched:
        patched.setattr(picturelog, "SPARE", 1 << 62)
        for _try in range(2):
            (said,) = _file(shared, folder)
            assert "not tried again once kiosk/DONE is written" in said
    assert _runs(shared) == [run], "the same row is not written twice"
    assert _file(shared, folder) == []
    assert [row["file"] is None for row in _rows(shared)] == [True, False]


def test_a_folder_given_only_the_second_time_is_looked_in(tmp_path):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample("stopped"), WALL)
    _file(shared, None)
    for _try in range(2):
        assert _file(shared, folder) == []
        assert _runs(shared) == [None, run, None], "each said once"
    unset, _copied, cleared = _rows(shared)
    assert unset["problem"] == picturelog.UNSET
    assert set(cleared) == FIELDS and cleared["problem"] is None, "what the first says holds no more"
    assert picturelog._holding(_rows(shared)) == set()


def test_what_is_wrong_with_the_folder_is_said_again_only_as_it_changes(tmp_path, monkeypatch):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    asides = []
    monkeypatch.setattr(picturelog, "_days", lambda _folder, said: [said(aside) for aside in asides] and [])
    for now, more in ((["a", "b"], ["a", "b"]), (["b", "a"], []), (["a", "b", "c"], ["c"]),
                      (["b"], [None, "b"]), (["b"], []), ([], [None]), ([], [])):
        asides[:], before = now, len(_rows(shared))
        assert len(_file(shared, folder)) == (1 if now else 0)
        assert [row["problem"] for row in _rows(shared)[before:]] == more, now
        assert picturelog._holding(_rows(shared)) == set(now)
    _file(shared, None)
    _file(shared, None)
    assert picturelog._holding(_rows(shared)) == {picturelog.UNSET}
    assert [row["problem"] for row in _rows(shared)].count(picturelog.UNSET) == 1


# --- one writer, in a process of its own -----------------------------------------------------------


def _held(folder: Path) -> dict:
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_a_session_another_program_is_writing_is_left_alone_by_every_other(tmp_path, capsys):
    """The lock is the session's, whoever holds it: a hand-over under way, however long it is paused."""
    serving, page, folder = _session(tmp_path)
    run = _put(serving.kiosk_pictures, _sample("stopped"), WALL)
    handing._ended(serving, page)
    handing._aged(folder)
    writing = handoff.write(folder, now=lambda: WALL + 9000, pictures=serving.kiosk_pictures)
    next(writing)
    before = _held(folder)
    given = ["hand-over", str(folder), "--kiosk-pictures", str(serving.kiosk_pictures)]
    for more in ([], ["--again"]):
        assert cli.main([*given, *more]) == 1
        assert "another program is writing its files" in capsys.readouterr().err
    _settled(serving)
    assert _held(folder) == before
    for _slice in writing:
        pass
    assert _runs(folder / "kiosk") == [run]
    _marked(folder / "kiosk")
    before = _held(folder)
    assert cli.main(given) == 0 and _written(folder, serving.kiosk_pictures) == []
    assert _held(folder) == before, "a DONE there is never written again"


def test_a_marker_another_program_wrote_meanwhile_stands(tmp_path):
    session = handing._closed(tmp_path)
    (session / "xcon" / "DONE").unlink(missing_ok=True)
    first, second = handoff.write(session), handoff.write(session)
    next(first)
    for _slice in second:
        pass
    theirs = (session / "xcon" / "DONE").stat()
    for _slice in first:
        pass
    now = (session / "xcon" / "DONE").stat()
    assert (now.st_ino, now.st_mtime_ns) == (theirs.st_ino, theirs.st_mtime_ns)


def test_a_disk_that_knows_no_locks_holds_nothing_back(tmp_path, monkeypatch):
    serving, page, folder = _session(tmp_path)
    handing._ended(serving, page)
    assert handoff.copies(folder)

    def none(*_args):
        raise OSError(errno.ENOLCK, "No locks available")
    monkeypatch.setattr(handoff.fcntl, "flock", none)
    assert _written(folder, None) == [], "no folder was given: no copying is said to begin"
    assert (folder / "kiosk" / "DONE").exists()
    assert not handoff.copies(folder), "nothing is copied in after its DONE"
    assert not handoff.copies(handing._closed(tmp_path / "rig")), "a rig's session has no such logs"


def test_an_animal_behind_is_said_by_the_copying_process_too(tmp_path, monkeypatch):
    serving, page, folder = _session(tmp_path)
    with handing.Disk(monkeypatch).full(
            lambda path, text: path.name == "trials.jsonl" and path.parent.parent.name == "cd02"):
        handing._works(page, serving, 2)
        handing._ended(serving, page)
    _settled(serving)
    (said,) = [said for said in _warned(serving) if "is handed to the data pipeline but for" in said]
    assert "cd02 (trials.jsonl)" in said and (folder / "kiosk" / "DONE").exists()


#: A process that has the session's lock, says so, and never ends.
HUNG = ("import sys, time\nfrom pathlib import Path\nfrom wl_xcon import handoff\n"
        "with handoff._alone(Path(sys.argv[1]) / 'kiosk'):\n"
        "    print('[\"note\", \"holding\"]', flush=True)\n    time.sleep(600)\n")


def test_a_pictures_disk_that_never_answers_holds_up_no_open_and_no_start(tmp_path, monkeypatch, capsys):
    """It is said once, and the next start tries again: the lock went with the process that held it."""
    serving, page, folder = _session(tmp_path)
    run = _put(serving.kiosk_pictures, _sample("stopped"), WALL)
    monkeypatch.setattr(handoff, "_APART", HUNG)
    handing._ended(serving, page)
    _until(serving, lambda: "holding" in _warned(serving, "note"))
    (hung,) = serving._apart
    try:
        serving._owed.append(folder)
        assert not serving._handing(), "nothing to do but wait, so the passes wait for a console"
        serving._owed.clear()
        assert os.getsid(hung.process.pid) != os.getsid(0), "a Ctrl-C at the terminal is not its"
        assert os.getpriority(os.PRIO_PROCESS, hung.process.pid) >= 19, "more where the tests themselves run at one"
        assert not [said for said in _warned(serving) if "has not finished" in said]
        monkeypatch.setattr(handoff, "APART_S", 0.0)
        for _pass in range(5):
            serving.step()
        (said,) = [said for said in _warned(serving) if "has not finished" in said]
        assert folder.name in said and "wlx hand-over" in said

        later = handing.KIOSK.replace("-01-14_", "-01-15_")
        serving.wall_clock = lambda: WALL + 1200
        handing.kiosk_demo._open(serving, page, session_id=later, enrolled=("ab01",), roster=("ab01",))
        assert serving.kiosk is not None
        handing._ended(serving, page)
        assert [owed.name for owed in serving._owed] == [later], "the hung one is not begun again"
        assert serving._handing(), "nor waited for"
        serving.shutdown()
        assert "camera logs were being copied" in capsys.readouterr().err
        assert hung.process.poll() is None
    finally:
        os.kill(hung.process.pid, signal.SIGKILL)
        hung.process.wait()
    assert not (folder / "kiosk" / "DONE").exists()
    _written(folder, serving.kiosk_pictures)
    assert _runs(folder / "kiosk") == [run]
    _marked(folder / "kiosk")


#: As `HUNG`, until the file its folder's `go` appears; then the session is handed over as it would be.
HELD = ("import sys, time\nfrom pathlib import Path\nfrom wl_xcon import handoff\n"
        "real = handoff._picturelog.file\n"
        "def slow(*given):\n"
        "    print('[\"note\", \"holding\"]', flush=True)\n"
        "    while not Path(sys.argv[2], 'go').exists():\n        time.sleep(0.01)\n"
        "    return real(*given)\n"
        "handoff._picturelog.file = slow\nraise SystemExit(handoff.apart(sys.argv[1:]))\n")


@pytest.mark.parametrize("ends", ["before the End", "after the End"])
def test_an_animal_mended_while_its_sessions_logs_are_copied_gets_its_marker(tmp_path, monkeypatch, ends):
    """Session 1 closes with cd02's record behind; session 2 opens before session 1's copying has ended,
    and its lane mends cd02. The End of session 2 is the last thing anybody does."""
    serving, page, folder = _session(tmp_path)
    with handing.Disk(monkeypatch).full(
            lambda path, text: path.name == "trials.jsonl" and path.parent.parent.name == "cd02"):
        handing._works(page, serving, 2)
        handing._ended(serving, page)
    monkeypatch.setattr(handoff, "_APART", HELD)
    _until(serving, lambda: "holding" in _warned(serving, "note"))
    (copying,) = serving._apart
    go = serving.kiosk_pictures / "go"

    later = handing.KIOSK.replace("-01-14_", "-01-15_")
    serving.wall_clock = lambda: WALL + 1200
    handing.kiosk_demo._open(serving, page, session_id=later, enrolled=("ab01", "cd02", "ef03"),
                             roster=("ab01", "cd02", "ef03"))
    handing._works(page, serving, 2)
    marker = folder / "cd02" / "xcon" / "DONE"
    if ends == "before the End":
        go.touch()
        copying.process.wait(60)
        assert (folder / "kiosk" / "DONE").exists() and not marker.exists()
    handing._ended(serving, page)
    go.touch()
    _settled(serving)

    assert marker.exists() and handoff.owed(folder.parent) == []
    assert not [said for said in _warned(serving) if "waits for its next kiosk lane" in said], (
        "that lane has been")
    outcomes = _pipeline.Pipeline(folder.parent).scan_paths()
    assert set(outcomes.values()) == {"ingested"}


#: The first log copied; the second's disk stops answering in mid-copy.
STUCK = ("import sys, time\nfrom pathlib import Path\nfrom wl_xcon import handoff\n"
         "copied = handoff._picturelog._copied\n"
         "def stuck(run, folder, *rest):\n"
         "    if not list(folder.glob('*.csv')):\n        return copied(run, folder, *rest)\n"
         "    (folder / f'.{run.path.name}.1.tmp').write_bytes(b'half')\n"
         "    print('[\"note\", \"holding\"]', flush=True)\n    time.sleep(600)\n"
         "handoff._picturelog._copied = stuck\nraise SystemExit(handoff.apart(sys.argv[1:]))\n")


def test_what_the_console_says_to_do_where_the_disk_never_answers_hands_the_session_over(
        tmp_path, monkeypatch, capsys):
    """Restart the computer, then `wlx hand-over` without `--kiosk-pictures`, before `wlx taskd`: a
    `wlx taskd` started first with that flag begins the same copying, which holds the session."""
    serving, page, folder = _session(tmp_path)
    runs = [_put(serving.kiosk_pictures, _sample("lost"), WALL + 60 * which, f"000{which}")
            for which in range(2)]
    monkeypatch.setattr(handoff, "_APART", STUCK)
    handing._ended(serving, page)
    handing._aged(folder)

    def killed(process):
        os.kill(process.pid, signal.SIGKILL)
        process.wait()

    def holding(told) -> bool:
        return ("note", "holding") in told
    _until(serving, lambda: "holding" in _warned(serving, "note"))
    (hung,) = serving._apart
    monkeypatch.setattr(handoff, "APART_S", 0.0)
    serving.step()
    (said,) = [said for said in _warned(serving) if "has not finished" in said]
    words = ("restart the computer", "before wlx taskd is started again", "without --kiosk-pictures",
             "wlx hand-over /")
    assert [said.index(one) for one in words] == sorted(said.index(one) for one in words)
    killed(hung.process)  # As the computer's restart ends it.

    again = handoff.Apart(folder, serving.kiosk_pictures, lambda: WALL + 700)
    try:
        told = []
        while not holding(told):
            told += again.heard()[1]
            assert again.process.poll() is None
            time.sleep(0.01)
        handing._aged(folder)
        assert cli.main(["hand-over", str(folder)]) == 1, "so: before wlx taskd"
        assert "another program is writing its files" in capsys.readouterr().err
    finally:
        killed(again.process)
    assert not (folder / "kiosk" / "DONE").exists()

    handing._aged(folder)
    assert cli.main(["hand-over", str(folder)]) == 0
    shared = folder / "kiosk"
    assert [(row["run"], row["problem"]) for row in _rows(shared)] == [
        (runs[0], None), (None, picturelog.UNSET)]
    assert [path.name for path in (shared / "pictures").iterdir()] == [f"{runs[0]}.csv"]
    _marked(shared)
    assert handoff.owed(folder.parent) == [], "a wlx taskd started now begins no copying"


def test_a_start_beside_the_copying_an_earlier_one_began_says_that_and_asks_for_nothing(tmp_path):
    """It finishes by itself: a note, not a warning to put anything right."""
    serving, page, folder = _session(tmp_path)
    run = _put(serving.kiosk_pictures, _sample("stopped"), WALL)
    handing._ended(serving, page)
    writing = handoff.write(folder, now=lambda: WALL + 9000, pictures=serving.kiosk_pictures)
    next(writing)
    _settled(serving)
    serving.kiosk_pictures = None  # And the same where the service hands it over itself.
    serving._owed.append(folder)
    _settled(serving)
    notes = [said for said in _warned(serving, "note") if "another program is handing it" in said]
    assert len(notes) == 2 and notes[0] == notes[1]
    assert not [said for said in _warned(serving) if folder.name in said]
    assert "Put that right" not in notes[0] and "This one left it alone" in notes[0]
    assert "after 15 minutes" in notes[0] and "without --kiosk-pictures" in notes[0]
    for _slice in writing:
        pass
    assert _runs(folder / "kiosk") == [run]


@pytest.mark.parametrize("broken", [handoff.Busy("busy"), None])
def test_what_to_do_is_never_cut_off_the_consoles_sentence(broken, monkeypatch):
    folder = Path("/srv/wl-xcon/kiosk-sessions/a-long-name-for-the-kiosks-disk/2027-01-14_00")
    if broken is not None:
        said = handoff.said(folder, broken)
    else:
        monkeypatch.setattr(handoff, "_APART", "import time\ntime.sleep(600)")
        waiting = handoff.Apart(folder, folder, time.time)
        waiting.began -= handoff.APART_S
        try:
            ((_kind, said),) = waiting.heard()[1]
        finally:
            waiting.process.kill()
            waiting.process.wait()
    assert len(said) <= link.NOTE_LIMIT and said.endswith(str(folder))


@pytest.mark.parametrize("how", ["stopped", "never started", "said nonsense"])
def test_a_copying_that_fails_is_said_and_the_service_goes_on(tmp_path, monkeypatch, how):
    serving, page, folder = _session(tmp_path)
    if how == "stopped":
        monkeypatch.setattr(handoff, "_APART", "raise SystemExit(3)")
    elif how == "said nonsense":
        monkeypatch.setattr(handoff, "_APART", "print('nonsense')")
    else:
        def refused(*_args, **_kwargs):
            raise OSError(errno.EAGAIN, "Resource temporarily unavailable")
        monkeypatch.setattr(subprocess, "Popen", refused)
    handing._ended(serving, page)
    _settled(serving)
    (said,) = [said for said in _warned(serving) if "the data pipeline cannot take it in yet" in said]
    assert folder.name in said and "wlx hand-over" in said
    if how == "stopped":
        assert "stopped before it had finished (3)" in said


def test_the_copying_asks_for_the_disks_lowest_priority_where_linux_has_it(monkeypatch):
    monkeypatch.setattr(handoff.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert handoff._lowest() == ["/usr/bin/nice", "-n", "19", "/usr/bin/ionice", "-c", "3", "-t"]
    monkeypatch.setattr(handoff.shutil, "which", lambda name: None)
    assert handoff._lowest() == []


def test_a_kiosk_handed_to_nobody_says_nothing_of_its_logs(tmp_path):
    serving, page, folder = _session(tmp_path)
    handing._ended(serving, page)
    config = folder / "ab01" / "xcon" / "config.json"
    held = json.loads(config.read_text())
    del held["manifest"]
    config.write_text(json.dumps(held))
    before = len(serving.controls)
    _settled(serving)
    assert len(serving.controls) == before and not _rows(folder / "kiosk")


def test_nothing_is_copied_where_no_marker_can_be_written(tmp_path, monkeypatch):
    serving, page, folder = _session(tmp_path)
    _put(serving.kiosk_pictures, _sample("stopped"), WALL)
    handing._ended(serving, page)
    real = handoff._blake3

    def none(named):
        if named.startswith("kiosk/"):
            raise handoff.NotWritten("no blake3")
        return real(named)
    monkeypatch.setattr(handoff, "_blake3", none)
    with pytest.raises(handoff.NotWritten, match="no blake3"):
        _written(folder, serving.kiosk_pictures)
    assert not _rows(folder / "kiosk") and not (folder / "kiosk" / "pictures").exists()


def test_each_slice_is_on_the_disk_before_the_next_and_the_rows_before_the_marker(tmp_path, monkeypatch):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    _put(folder, _sample("stopped"), WALL)
    monkeypatch.setattr(picturelog, "SLICE", 1000)
    synced, real = [], os.fsync

    def spied(handle):
        found = os.fstat(handle)
        synced.append((found.st_ino, found.st_size))
        real(handle)
    monkeypatch.setattr(os, "fsync", spied)
    _file(shared, folder)
    whole = len(_sample("stopped"))
    assert [size for _ino, size in synced[:14]] == [*range(1000, whole, 1000), whole]
    log = (shared / "session.jsonl").stat()
    assert synced[-1] == (log.st_ino, log.st_size)
    assert (shared / "pictures").stat().st_ino in [ino for ino, _size in synced]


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
    ("stopped", WALL - 7 - 50, True),    # within the 60 s allowed for a clock set anew
    ("stopped", WALL - 7 - 70, False),
    ("stopped", WALL + 3650, True),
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
    mono = _long_on(monkeypatch)
    # The close is 100 s ago on the session's clock; the run started 200 s ago, named 5 h early.
    run = _put(folder, _sample("stopped"), WALL - 5 * 3600, mono=mono - 200)
    monkeypatch.setattr(picturelog, "boot_id", lambda: "another")
    _file(shared, folder)
    assert _runs(shared) == []
    monkeypatch.setattr(picturelog, "boot_id", lambda: BOOT)
    _file(shared, folder)
    assert _runs(shared) == [run]


@pytest.mark.parametrize("off", [3 * 86400, -3 * 86400, None])
def test_a_run_of_this_boot_under_a_wrong_date_gets_its_row(tmp_path, monkeypatch, off):
    """The date days ahead, days behind with a run named later between, or 1970, as it started."""
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    mono = _long_on(monkeypatch)
    _put(folder, _sample("lost").replace(BOOT.encode(), b"an earlier boot"), WALL - 2 * 86400, "0001")
    _put(folder, _sample("lost").replace(BOOT.encode(), b"an earlier boot"), WALL + 9 * 86400, "0002")
    run = _put(folder, _sample("stopped"), 3600.0 if off is None else WALL + off, "0003",
               mono=mono - 200)
    outside = _put(folder, _sample("stopped"), WALL + 5 * 86400, "0004", mono=mono - 9000)
    monkeypatch.setattr(picturelog, "boot_id", lambda: BOOT)
    assert _file(shared, folder) == []
    assert _runs(shared) == [run] and outside != run


def test_the_search_leaves_time_to_copy_and_says_what_it_did_not_look_at(tmp_path, monkeypatch):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    mono = _long_on(monkeypatch)
    runs = [_put(folder, _sample("stopped"), WALL - days * 86400, f"000{days}", mono=mono - ago)
            for days, ago in ((0, 200), (5, 9000), (6, 9100), (7, 9200))]
    clock = [0.0]
    monkeypatch.setattr(picturelog, "_clock", lambda: clock[0])
    monkeypatch.setattr(picturelog, "boot_id", lambda: BOOT)
    looked = picturelog._boot_of

    def slow(path):
        clock[0] += picturelog.SEARCH_S
        return looked(path)
    with monkeypatch.context() as patched:
        patched.setattr(picturelog, "_boot_of", slow)
        (said,) = _file(shared, folder)
    assert "not every log was looked at" in said and _runs(shared) == [runs[0], None]
    assert _rows(shared)[0]["file"]

    again = _closed(tmp_path / "days")
    listed = os.scandir

    def slowly(path):
        clock[0] += picturelog.SEARCH_S / 1.5
        return listed(path)
    monkeypatch.setattr(os, "scandir", slowly)
    (said,) = _file(again, folder)
    assert "not every day's folder was looked in" in said and _runs(again) == [runs[0], None]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
@pytest.mark.parametrize("shut", [1, 5])
def test_a_log_under_a_wrong_date_that_cannot_be_opened_is_said(tmp_path, monkeypatch, shut):
    """Whether its run was in the session is not known, so its row is the folder's, naming it."""
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    mono = _long_on(monkeypatch)
    run = _put(folder, _sample("stopped"), WALL, mono=mono - 200)
    names = [_put(folder, _sample("stopped"), WALL + (9 - which) * 86400, f"000{which}", mono=mono - 200)
             for which in range(shut)]
    for path in folder.glob("*/*-000?.csv"):
        path.chmod(0)
    monkeypatch.setattr(picturelog, "boot_id", lambda: BOOT)
    (said,) = _file(shared, folder)
    copied, unknown = _rows(shared)
    assert (copied["run"], copied["problem"], unknown["run"]) == (run, None, None)
    assert "not known" in unknown["problem"] and unknown["problem"] in said
    assert "Permission denied" in unknown["problem"]
    assert [name in unknown["problem"] for name in names] == [which < 3 for which in range(shut)]
    assert ("and 2 more" in unknown["problem"]) is (shut == 5)


@pytest.mark.parametrize("why", ["going", "an earlier boot", "a later run"])
def test_still_going_says_there_is_no_stop_line_and_no_end_is_guessed(tmp_path, monkeypatch, why):
    """As agreed with wl-xpreproc, also for a run that is known to have ended: `stop` stays null."""
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample("killed"), WALL, "0001")
    if why == "a later run":
        _put(folder, _sample("stopped"), WALL + 100, "0002")
    monkeypatch.setattr(picturelog, "boot_id", lambda: "x" if why == "an earlier boot" else None)
    _file(shared, folder)
    row = _rows(shared)[0]
    assert (row["run"], row["still_going"], row["stop"]) == (run, True, None) and row["file"]
    assert all(row["stop"] and row["still_going"] is False for row in _rows(shared)[1:])


def _renewed(folder: Path, at: float, *, day_long: bool = False) -> list[str]:
    """The camera program's own change of run with nobody there (`renewed/`): the old run's name and
    the new one's, the old one ending 4 s after `at`; and, `day_long`, begun 24 h before that."""
    old = _put(folder, _sample("renewed"), at, "0001")
    new = _put(folder, _sample("renewed", 1), at + 5, "0002")
    if day_long:
        (path,) = folder.glob(f"*/{old}.csv")
        first, rest = path.read_bytes().split(b"\n", 1)
        path.unlink()
        start = json.loads(first[2:])
        old = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(at - 86400)) + "-0001"
        start["start"].update(run=old, utc_ns=start["start"]["utc_ns"] - 86400 * 10**9,
                              mono_ns=start["start"]["mono_ns"] - 86400 * 10**9)
        day = folder / time.strftime("%Y-%m-%d", time.gmtime(at - 86400))
        day.mkdir(exist_ok=True)
        (day / f"{old}.csv").write_bytes(b"# " + json.dumps(start).encode() + b"\n" + rest)
    return [old, new]


@pytest.mark.parametrize("day_long", [False, True])
def test_the_cameras_daily_change_of_run_in_a_session_is_two_logs_and_no_warning(tmp_path, day_long):
    """wl-xarcade's camera ends a run 24 h old once nobody is there, and starts another (its 840d79f)."""
    serving, page, folder = _session(tmp_path)
    runs = _renewed(serving.kiosk_pictures, WALL + 60, day_long=day_long)
    handing._ended(serving, page)
    _settled(serving)
    shared = folder / "kiosk"
    old, new = _rows(shared)
    assert [old["run"], new["run"]] == runs
    assert not [said for said in _warned(serving) if folder.name in said]
    for row in (old, new):
        assert (row["problem"], row["still_going"], row["format"]) == (None, False, 1)
        assert (shared / row["file"]).read_bytes() == _sample_of_folder(serving.kiosk_pictures, row["run"])
    assert b'"why":"a run long enough, and nobody there"' in (shared / old["file"]).read_bytes()
    assert old["stop"]["mono_ns"] < new["start"]["mono_ns"]
    assert (old["start"]["utc_ns"] < (WALL - 80000) * 1e9) is day_long
    _marked(shared)


@pytest.mark.parametrize("at, taken", [(WALL - 4 * 3600, [1]), (WALL + 3595, [0, 1]), (WALL + 4 * 3600, [0])])
def test_a_change_of_run_outside_the_session_leaves_the_one_run_that_was_in_it(tmp_path, at, taken):
    """The new run going on still through a session after the change, or the old one through one before."""
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    runs = _renewed(folder, at, day_long=True)
    (path,) = folder.glob(f"*/{runs[1]}.csv")
    path.write_bytes(path.read_bytes().rpartition(b"# ")[0])  # It has not stopped.
    assert _file(shared, folder) == []
    assert _runs(shared) == [runs[which] for which in taken]


def test_a_run_with_no_picture_is_copied(tmp_path):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    lines = _sample("stopped").splitlines(keepends=True)
    _put(folder, b"".join([*lines[:2], lines[-1]]), WALL)
    assert _file(shared, folder) == []
    (row,) = _rows(shared)
    assert (row["rows"], row["still_going"], row["problem"]) == (0, False, None)
    assert (shared / row["file"]).exists()


def test_a_broken_picture_is_counted_too(tmp_path):
    """Format 2 gives it a line with no number, `complete` 0 (`picturelog`'s head)."""
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    text = _sample("broken")
    assert len(re.findall(rb"(?m)^,.*,0$", text)) == 1, "one broken picture"
    _put(folder, text, WALL)
    assert _file(shared, folder) == []
    (row,) = _rows(shared)
    assert (row["format"], row["rows"], row["still_going"], row["problem"]) == (2, 31, False, None)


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


def test_a_day_that_is_a_link_in_a_loop_loses_no_other(tmp_path):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample("stopped"), WALL)
    (folder / "2027-01-14").symlink_to(folder / "2027-01-14")
    (said,) = _file(shared, folder)
    assert _runs(shared) == [run, None] and "2027-01-14" in said


@pytest.mark.parametrize("end", ["", "# {\"sto", "#", "f", "211,70"])
def test_the_rows_are_the_pictures_wherever_a_slice_ends(tmp_path, monkeypatch, end):
    lines = _sample("stopped").splitlines(keepends=True)
    text = b"".join([*lines[:5], *([] if end else [lines[-1]])]) + end.encode()
    monkeypatch.setattr(os, "fsync", lambda _handle: None)
    (tmp_path / "20270115T080000Z-00aa.csv").write_bytes(text)
    whole = text[:text.rindex(b"\n") + 1]
    for size in range(1, len(text) + 1):
        monkeypatch.setattr(picturelog, "SLICE", size)
        row = {}
        picturelog._copied(picturelog._Run(tmp_path / "20270115T080000Z-00aa.csv"),
                           tmp_path / "pictures", row, picturelog._Work())
        assert (row["rows"], (tmp_path / "pictures" / "20270115T080000Z-00aa.csv").read_bytes()
                ) == (3, whole), size


def test_a_half_copy_is_known_by_its_name_to_both_that_clear_one(tmp_path, monkeypatch):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample("stopped"), WALL)
    seen = []
    monkeypatch.setattr(picturelog, "SLICE", 5000)
    _between_slices(monkeypatch, lambda: seen.extend(os.listdir(shared / "pictures")))
    _file(shared, folder)
    assert set(seen) == {f".{run}.csv.{os.getpid()}.tmp"}
    assert handoff.LEFTOVER.fullmatch(seen[0]) and picturelog._HALF.fullmatch(seen[0])


@pytest.mark.parametrize("short, copied", [(0, True), (1, False)])
def test_the_room_a_copy_needs_is_its_own_and_what_is_left_free(tmp_path, monkeypatch, short, copied):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    _put(folder, _sample("stopped"), WALL)
    free = picturelog.SPARE + len(_sample("stopped")) - short
    monkeypatch.setattr(picturelog.shutil, "disk_usage", lambda _path: SimpleNamespace(free=free))
    _file(shared, folder)
    assert (_rows(shared)[0]["file"] is not None) is copied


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
            if os.fstat(handle).st_size == len(_sample("stopped")) and stat.S_ISREG(
                    os.fstat(handle).st_mode):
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
    told = _written(folder, serving.kiosk_pictures)
    shared = folder / "kiosk"
    (row,) = _rows(shared)
    assert (row["run"], row["file"], row["rows"], row["copied"]) == (run, None, 0, None)
    assert row["start"] and row["stop"], "its run is known all the same"
    assert ("too little room" if kind == "room" else "No space left") in row["problem"]
    assert not (shared / "pictures").exists() or not list((shared / "pictures").iterdir())
    assert (shared / "DONE").exists()
    ((_kind, said),) = [one for one in told if one[0] == "warning"]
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


def _between_slices(monkeypatch, does) -> None:
    real = os.pread

    def read(handle, count, at):
        found = real(handle, count, at)
        if count == picturelog.SLICE:
            does()
        return found
    monkeypatch.setattr(os, "pread", read)


@pytest.mark.parametrize("left", [0, 1500, 5000])
def test_a_log_that_grows_shorter_never_passes_for_whole(tmp_path, monkeypatch, left):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample("stopped"), WALL)
    (path,) = folder.glob("*/2*.csv")
    monkeypatch.setattr(picturelog, "SLICE", 1000)
    _between_slices(monkeypatch, lambda: os.truncate(path, left))
    (said,) = _file(shared, folder)
    (row,) = _rows(shared)
    assert row["run"] == run and row["problem"].startswith("not whole: the log grew shorter")
    assert run in said


def test_a_log_still_written_is_copied_as_it_was_when_its_copy_began(tmp_path, monkeypatch):
    folder, shared = tmp_path / "pictures", _closed(tmp_path)
    run = _put(folder, _sample("killed"), WALL)
    (path,) = folder.glob("*/2*.csv")
    was = path.read_bytes()
    monkeypatch.setattr(picturelog, "SLICE", 1000)
    _between_slices(monkeypatch, lambda: path.open("ab").write(b"300,1,2,3,4,\n"))
    assert _file(shared, folder) == [] and path.stat().st_size > len(was)
    assert _runs(shared) == [run]
    assert (shared / "pictures" / f"{run}.csv").read_bytes() == was


def test_a_fault_of_its_own_is_a_row_and_the_marker_is_written(tmp_path, monkeypatch):
    serving, page, folder = _session(tmp_path)
    monkeypatch.setattr(picturelog, "_found", lambda *_: 1 / 0)
    handing._ended(serving, page)
    _written(folder, serving.kiosk_pictures)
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


@pytest.mark.parametrize(("said", "is_"), [
    ("9B2F0C1E-0000-4AAA-8BBB-0123456789AB\n", "9b2f0c1e-0000-4aaa-8bbb-0123456789ab"),
    (FileNotFoundError("no such file"), None),
], ids=["linux", "another-system"])
def test_this_boot_is_named_as_the_kernel_says_it(monkeypatch, said, is_):
    """The camera program writes the kernel's own boot id: ours must match it to the letter, or no
    log would ever be known as this boot's. `None` where the system has none."""
    asked = []

    def read_text(path, *_, **__):
        asked.append(str(path))
        if isinstance(said, Exception):
            raise said
        return said

    monkeypatch.setattr(Path, "read_text", read_text)
    assert picturelog.boot_id() == is_
    assert asked == ["/proc/sys/kernel/random/boot_id"]
