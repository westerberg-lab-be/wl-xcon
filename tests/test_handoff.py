"""**A session handed to the data pipeline** (XC-356; `docs/superpowers/specs/
2026-12-13-session-manifest-design.md`): `session_manifest.yaml` and `xcon/DONE`, on the path and not
the piece. Each case is a real session through `Service.step`, its folder then read by wl-xpreproc's
own watcher and verifier (`tests/_pipeline.py`), which must take it as a complete session, or not."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import sys
import threading
from pathlib import Path

import msgpack
import pytest
import yaml

import _cage
import _pipeline
import _sync
import test_demo_open as rig_demo
import test_demo_service as demo
import test_kiosk_demo as kiosk_demo
import test_kiosk_open as kiosk_open
from _calibrations import measured
from _disk import Disk, files_named
from _rig import RIG
from _sessions import WALL, session as make_session
from test_service import (
    BY, _end, _folders, _kinds, _made, _open, _refused, _run_to_its_end, _service, _start, _step,
    _strand,
)
from wl_xcon import assignment, cli, handoff, hostclock, kiosk, link, syncbox
from wl_xcon import demo as command
from wl_xcon.link import CommandRefused, Idle, ResumeSession, Telemetry
from wl_xcon.photometry import SRGB

FIRST, SECOND = _sync.number(1), _sync.number(2)
#: A demo's number the pipeline takes: the day's `00`, which no sync box gives.
DEMO = _sync.number(0)


def _settled(service) -> None:
    """Idle passes until nothing is owed the pipeline."""
    for _pass in range(2000):
        if not service._handing():
            return
        service.step()
    raise AssertionError("the service never finished handing its sessions over")


def _manifest(session: Path) -> dict:
    return yaml.safe_load((session / "session_manifest.yaml").read_text(encoding="utf-8"))


def _warned(frame) -> list[str]:
    return [control.said for control in frame.controls if control.kind == "warning"]


# --- the contract ------------------------------------------------------------------------------


def test_the_names_copied_are_the_pipelines():
    theirs = _pipeline.their_paths
    assert handoff.SYSTEMS == tuple(handoff.SYSTEM_NAMES)
    # Their reader of version 1 of the lab's own eye tracker's files lists it as `xeyes`. No rig offers
    # that name: the files are `xgaze` from version 2, before any session is recorded (XC-742).
    assert theirs.SYSTEMS in (handoff.SYSTEMS, (*handoff.SYSTEMS, "xeyes"))
    assert (handoff.MANIFEST, handoff.DONE) == (theirs.MANIFEST_FILENAME, theirs.DONE_MARKER_FILENAME)
    assert not {"xeyes", "xgaze"} & set(handoff.SYSTEMS), "until their reader of version 2 is merged"


@pytest.mark.parametrize("text", ['a "quoted" \\ name', "Ångström", "line\nbreak \x85",
                                  "\U0001f412", "no", "2026-12-13", "", "'#: -"])
def test_any_text_reads_back_from_a_manifest_as_it_was(text):
    """Written by hand, with no YAML library on the rig, and read by theirs."""
    written = handoff._yaml(handoff.manifest(
        session_id=FIRST, subject="m1", rig=text, started_at=WALL, expected_systems=("syncbox",),
        stimulus_calibration_id=text))
    read = _pipeline.their_manifest.SessionManifest.from_yaml(written)
    assert (read.rig, read.stimulus_calibration_id) == (text, text)


# --- a session, from its open to the pipeline ----------------------------------------------------


def test_a_closed_session_is_taken_in_whole_and_not_before(tmp_path):
    """The whole path: a folder the pipeline sees as soon as the session opens, incomplete while it
    runs, waits for its return, and is not yet written out; then landed, every file verified, once."""
    service = _service(tmp_path)
    pipeline = _pipeline.Pipeline(service.root)
    session = service.root / FIRST

    _step(service, _open(systems=()))
    assert pipeline.scan() == {FIRST: "incomplete"}, "a session from its open"
    _step(service, _start())
    _run_to_its_end(service)
    _step(service, _end(returned=None))
    assert pipeline.scan() == {FIRST: "incomplete"}, "its animal is not home"
    _step(service, _end())
    assert not (session / "xcon" / "DONE").exists(), "nothing in the pass that took the End"
    assert pipeline.scan() == {FIRST: "incomplete"}

    _settled(service)

    assert pipeline.scan() == {FIRST: "ingested"} and pipeline.quarantined == {}
    assert pipeline.landed[FIRST]["integrity"] == "verified"
    assert pipeline.scan() == {FIRST: "already"}
    manifest = pipeline.landed[FIRST]["manifest"]
    assert (manifest.subject, manifest.started_at_source.value, manifest.expects_rig_record) == (
        "testmonk", "behavioral_control", True)
    assert manifest.started_at.timestamp() == pytest.approx(WALL, abs=1e-3)
    assert (manifest.rig, manifest.stimulus_calibration_id, manifest.expected_systems) == ("", None, [])
    named = {entry.path for entry in _pipeline.marker(session).files}
    on_disk = {path.name for path in (session / "xcon").iterdir()} - {"DONE"}
    assert named == on_disk >= {"config.json", "trials.jsonl", "words.jsonl", "clock.jsonl",
                                "welfare_notes.jsonl", "runs.jsonl", "sync_box.jsonl"}


def test_the_marker_comes_after_the_boxs_answer_to_the_close(tmp_path):
    """`sync_box.jsonl` gets its last row after the session has closed, and `DONE` lists the file with
    it: the one file of a record written after the End."""
    service = _service(tmp_path)
    _step(service, _open(), _end())
    rows = (service.root / FIRST / "xcon" / "sync_box.jsonl").read_text().splitlines()
    assert [json.loads(row)["asked"] for row in rows] == ["open", "close"]
    _settled(service)
    listed = {entry.path: entry for entry in _pipeline.marker(service.root / FIRST).files}
    path = service.root / FIRST / "xcon" / "sync_box.jsonl"
    assert listed["sync_box.jsonl"].blake3 == _pipeline.their_done.blake3_file(path)


def test_a_system_ticked_is_waited_for_and_one_left_out_is_not(tmp_path):
    service = _made(_folders(tmp_path), rig=dataclasses.replace(
        RIG, name="rig-1", systems=("spikeglx", "syncbox", "bcam")))
    pipeline = _pipeline.Pipeline(service.root)
    _step(service, _open(systems=("spikeglx", "syncbox")))
    _step(service, _end())
    _settled(service)

    assert _manifest(service.root / FIRST)["expected_systems"] == ["syncbox", "spikeglx"]
    assert _manifest(service.root / FIRST)["rig"] == "rig-1"
    assert pipeline.scan() == {FIRST: "incomplete"}, "the rig's record alone is not the session"
    _pipeline.land_system(service.root / FIRST, "syncbox")
    assert pipeline.scan() == {FIRST: "incomplete"}
    _pipeline.land_system(service.root / FIRST, "spikeglx")
    assert pipeline.scan() == {FIRST: "ingested"}


def test_the_measured_calibration_is_named_and_the_standard_is_not(tmp_path):
    service = _service(tmp_path)
    assert service.calibration is SRGB
    service.calibration = measured(measured_on="2027-01-13")
    listed = _step(service).warnings
    _step(service, _open(accepted=tuple((row.code, row.detail) for row in listed)))
    assert _manifest(service.root / FIRST)["stimulus_calibration_id"] == "rig1@2027-01-20"
    config = json.loads((service.root / FIRST / "xcon" / "config.json").read_text())
    assert config["manifest"] == _manifest(service.root / FIRST), "the record holds all it says"


def test_the_subject_is_the_animals_id_and_not_its_folder(tmp_path):
    service = _service(tmp_path, animals=("Ziggy",))
    _step(service, _open(animal="Ziggy"))
    assert _manifest(service.root / FIRST)["subject"] == "ziggy"


def test_a_refused_open_and_a_refused_end_hand_nothing_over(tmp_path):
    service = _service(tmp_path)
    _step(service, _open(accepted=()))
    assert list(service.root.iterdir()) == []
    _step(service, _open())
    frame = _step(service, _end(session_id=SECOND))
    assert "nothing was ended" in _refused(frame)[-1]
    assert not service._owed and not (service.root / FIRST / "xcon" / "DONE").exists()


# --- stopped, resumed, stranded ------------------------------------------------------------------


def test_a_session_stopped_in_mid_course_has_no_marker_and_a_resumed_one_goes_on_without(tmp_path):
    folders = _folders(tmp_path)
    pipeline = _pipeline.Pipeline(folders[2])
    first = _made(folders)
    _step(first, _open(systems=()))
    _step(first, _start())
    first.shutdown()
    assert pipeline.scan() == {FIRST: "incomplete"}

    second = _made(folders)
    _settled(second)
    assert pipeline.scan() == {FIRST: "incomplete"}, "stranded: the start writes it no marker"
    (folders[2] / FIRST / "session_manifest.yaml").unlink()
    opened = _step(second, ResumeSession(by=BY, session_id=FIRST))
    assert isinstance(opened, Telemetry) and pipeline.scan() == {FIRST: "incomplete"}, (
        "a manifest that was missing is written as the session resumes")
    _step(second, _start())
    _step(second, _end())
    _settled(second)

    assert pipeline.scan() == {FIRST: "ingested"} and pipeline.quarantined == {}


def test_a_stranded_session_closed_is_handed_over(tmp_path):
    """From `Service._ended`, once the welfare-listed `_close_stranded` has returned: only when it did
    record the return."""
    folders = _folders(tmp_path)
    pipeline = _pipeline.Pipeline(folders[2])
    first = _made(folders)
    _step(first, _open(systems=()))
    first.shutdown()
    second = _made(folders)
    _settled(second)

    _step(second, _end(returned=None, session_id=FIRST))
    _settled(second)
    assert [found.session_id for found in second.stranded] == [FIRST]
    assert pipeline.scan() == {FIRST: "incomplete"}, "no return was given, so it is not closed"

    _step(second, _end(session_id=FIRST))
    assert _kinds(folders[2])[-1] == "returned"
    _settled(second)
    assert pipeline.scan() == {FIRST: "ingested"} and pipeline.quarantined == {}


def test_a_service_stopped_before_the_marker_writes_it_as_it_next_starts(tmp_path, capsys):
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open(systems=()), _end())
    first.shutdown()
    assert "the next start writes them" in capsys.readouterr().err
    assert not (folders[2] / FIRST / "xcon" / "DONE").exists()
    (folders[2] / FIRST / "session_manifest.yaml").unlink()

    _settled(_made(folders))

    assert _pipeline.Pipeline(folders[2]).scan() == {FIRST: "ingested"}


def test_a_session_already_handed_over_is_never_touched_again(tmp_path):
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open(), _end())
    _settled(first)
    xcon = folders[2] / FIRST / "xcon"
    before = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in xcon.iterdir()}

    second = _made(folders)
    assert not second._handing(), "nothing is owed"
    frame = _step(second, ResumeSession(by=BY, session_id=FIRST), _end(session_id=FIRST))

    assert len(_refused(frame)) == 2, "neither resumed nor ended again"
    _settled(second)
    _step(second, _open())
    assert {path.name: (path.read_bytes(), path.stat().st_mtime_ns)
            for path in xcon.iterdir()} == before


def test_a_session_from_before_the_manifest_is_left_alone(tmp_path):
    """A record that declares none: no file is guessed for it, and nothing is said at every start."""
    folders = _folders(tmp_path)
    directory = _strand(folders[2], FIRST, WALL - 60, "returned")
    (directory / "config.json").write_text(json.dumps({"session_id": FIRST, "subject": "testmonk"}))
    service = _made(folders)
    assert service._handing()
    _settled(service)
    assert _warned(_step(service)) == [] and _pipeline.Pipeline(folders[2]).scan() == {}


# --- never in the way ------------------------------------------------------------------------------


def test_an_open_is_taken_before_the_rest_of_a_marker_and_nothing_is_read_beside_it(
        tmp_path, monkeypatch):
    """A `DONE` is written a slice to a pass, so an open sent meanwhile is taken by the next pass; while
    that session is open nothing is read, and once it has closed both are handed over."""
    monkeypatch.setattr(handoff, "SLICE", 1024)
    service = _service(tmp_path)
    _step(service, _open(systems=()), _end())
    service.step()
    assert service._handed is not None and not (service.root / FIRST / "xcon" / "DONE").exists()
    reads = []
    real = handoff.write
    monkeypatch.setattr(handoff, "write", lambda *a, **k: reads.append(a) or real(*a, **k))
    held = service._handed
    # The pipeline tells an animal's sessions apart by their opening, to the second.
    service.wall_clock.at += 10

    frame = _step(service, _open(systems=()))

    assert isinstance(frame, Telemetry) and frame.session_id == SECOND
    _step(service, _start())
    for _pass in range(60):
        service.step()
    assert service._handed is held and reads == []
    assert not (service.root / FIRST / "xcon" / "DONE").exists()
    _step(service, _end())
    _settled(service)
    assert _pipeline.Pipeline(service.root).scan() == {FIRST: "ingested", SECOND: "ingested"}


def test_an_idle_service_waits_for_a_console_once_nothing_is_owed(tmp_path):
    """While a file is owed the passes do not wait between slices; after, they do, as before."""
    waits = []

    class _Waits(link.Simulated):
        def idle(self, seconds):
            waits.append(seconds)
            return super().idle(seconds)

    service = _service(tmp_path, link=_Waits())
    _step(service, _open(), _end())
    _settled(service)
    service.step()
    assert waits[0] == waits[-1] > 0 and set(waits[1:-1]) == {0.0}


@pytest.mark.parametrize("refused", ["manifest", "marker"])
def test_a_full_disk_changes_no_open_and_no_end_and_is_said(tmp_path, monkeypatch, refused):
    service = _service(tmp_path)
    disk = Disk(monkeypatch)
    name = {"manifest": ".session_manifest", "marker": ".DONE"}[refused]
    with disk.full(files_named(name)):
        opened = _step(service, _open(systems=()))
        assert isinstance(opened, Telemetry) and opened.phase == "between_runs"
        if refused == "manifest":
            (said,) = _warned(opened)
            assert "session_manifest.yaml could not be written (No space left on device)" in said
        _step(service, _start())
        _run_to_its_end(service)
        closed = _step(service, _end())
        assert isinstance(closed, Idle) and closed.closed.session_id == FIRST
        _settled(service)
        (said,) = _warned(_step(service))
    assert said.startswith(f"Session {FIRST} is recorded, but the data pipeline cannot take it in yet")
    assert f"run wlx hand-over {service.root / FIRST}" in said
    assert _pipeline.Pipeline(service.root).scan().get(FIRST) != "ingested"
    assert [path.name for path in (service.root / FIRST).rglob(".*")] == [], "no half a file"

    again = _made((service.subjects, service.tasks, service.root))
    _settled(again)
    assert _pipeline.Pipeline(service.root).scan() == {FIRST: "ingested"}


def test_a_folder_gone_is_said_and_the_next_session_opens(tmp_path):
    service = _service(tmp_path)
    _step(service, _open(), _end())
    shutil.rmtree(service.root / FIRST)
    _settled(service)
    (said,) = _warned(_step(service))
    assert "cannot be read (No such file or directory)" in said
    assert isinstance(_step(service, _open()), Telemetry)


def test_a_rig_without_blake3_starts_and_records_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "blake3", None)
    service = _service(tmp_path)
    _step(service, _open(), _end())
    _settled(service)
    (said,) = _warned(_step(service))
    assert "has no blake3 package" in said
    assert (service.root / FIRST / "session_manifest.yaml").exists()


def test_a_fault_of_the_writers_own_never_ends_the_service(tmp_path, monkeypatch):
    def broken(*_args, **_rest):
        raise RuntimeError("a bug")
        yield

    service = _service(tmp_path)
    _step(service, _open(), _end())
    monkeypatch.setattr(handoff, "write", broken)
    _settled(service)
    (said,) = _warned(_step(service))
    assert "a bug" in said


# --- what the marker lists -------------------------------------------------------------------------


def _closed(tmp_path) -> Path:
    service = _service(tmp_path)
    _step(service, _open(systems=()), _end())
    return service.root / FIRST


def _write(session: Path, **over) -> None:
    for _slice in handoff.write(session, **over):
        pass


def test_the_agents_file_is_left_out(tmp_path):
    """The XC-288 agent's SQLite file is built, and built again, after the close (XC-357). A name
    starting with a dot is listed (the review, 2026-12-20): `test_our_own_temporary_leftover_...`."""
    session = _closed(tmp_path)
    left_out = ("training.sqlite", "training-2027-01-20.sqlite", "training.sqlite-wal")
    for name in left_out:
        (session / "xcon" / name).write_text("x")
    (session / "xcon" / "extra").mkdir()
    (session / "xcon" / "extra" / "eye.bin").write_text("kept")
    _write(session)
    listed = {entry.path for entry in _pipeline.marker(session).files}
    assert "extra/eye.bin" in listed and not listed & set(left_out)
    (session / "xcon" / "training.sqlite").write_text("built again")
    assert _pipeline.Pipeline(session.parent).scan() == {FIRST: "ingested"}


def test_a_record_changed_while_it_was_read_gets_no_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(handoff, "SLICE", 1024)
    session = _closed(tmp_path)
    writing = handoff.write(session)
    next(writing)
    with (session / "xcon" / "words.jsonl").open("a") as handle:
        handle.write("{}\n")
    with pytest.raises(handoff.NotWritten, match="changed while it was being read"):
        for _slice in writing:
            pass
    assert not (session / "xcon" / "DONE").exists()


def test_closed_is_the_stranded_rule(tmp_path):
    def closed(*kinds, torn=""):
        root = tmp_path / str(len(list(tmp_path.iterdir())))
        directory = _strand(root, FIRST, WALL, *kinds)
        with (directory / "welfare_notes.jsonl").open("a") as handle:
            handle.write(torn)
        return handoff.closed(root / FIRST)

    assert closed("returned") and closed("returned", "session ended")
    assert not closed() and not closed("session ended")
    assert not closed("returned", "departure")
    assert not closed("returned", torn='{"kind": "depart')
    assert not handoff.closed(tmp_path / "nowhere")


# --- which systems -----------------------------------------------------------------------------


def test_the_rigs_systems_are_offered_the_sync_box_ticked(tmp_path):
    """The PI, 2026-10-18: the sync box runs at every session. A simulated one records nothing, so it
    starts unticked: listed, every session on it would wait for it forever."""
    folders = _folders(tmp_path)
    service = _made(folders, rig=dataclasses.replace(RIG, systems=("spikeglx", "syncbox")))
    frame = _step(service)
    assert (frame.systems, frame.systems_ticked) == (("syncbox", "spikeglx"), ())
    service.sync_box = _sync.Gives(FIRST)
    frame = _step(service)
    assert frame.systems_ticked == ("syncbox",)
    _step(service, _open())
    assert _manifest(service.root / FIRST)["expected_systems"] == ["syncbox"], (
        "an open that names none lists the rig's own ticks")


def test_a_system_the_rig_does_not_have_is_refused_before_anything_is_written(tmp_path):
    service = _service(tmp_path)
    frame = _step(service, _open(systems=("syncbox", "rhs")))
    assert "this rig has no rhs" in _refused(frame)[-1] and list(service.root.iterdir()) == []


@pytest.mark.parametrize("field", ["systems", "systems_ticked"])
@pytest.mark.parametrize("given", [("syncbox", "xeyes"), "syncbox", ("SyncBox",)])
def test_a_rig_file_naming_a_system_the_pipeline_does_not_know_is_refused(field, given):
    with pytest.raises(ValueError, match="systems the data pipeline knows"):
        dataclasses.replace(RIG, **{field: given})


@pytest.mark.parametrize("name", [None, 7, "r" * 65])
def test_a_rigs_name_is_text_the_pipeline_can_keep(name):
    with pytest.raises(ValueError, match="at most 64 characters"):
        dataclasses.replace(RIG, name=name)


def test_the_checkouts_own_rig_lists_the_sync_box_alone():
    rig = cli._load_rig(Path("tasks/rig.py"))
    assert (rig.name, rig.systems, rig.systems_ticked) == ("", ("syncbox",), ("syncbox",))


def test_an_opens_systems_cross_the_wire(tmp_path):
    sent = _open(systems=("spikeglx", "syncbox"))
    def wire(command):
        return msgpack.unpackb(link._encode_command(command), raw=False)

    assert link._command_from(wire(sent)).systems == ("syncbox", "spikeglx")
    assert link._command_from(wire(_open())).systems is None
    for wrong in (["xeyes"], "syncbox", [1], {"syncbox": True}):
        with pytest.raises(CommandRefused, match="the data pipeline knows"):
            link._command_from({**wire(sent), "systems": wrong})


# --- demos, kiosks and simulated runs --------------------------------------------------------------


def test_a_demo_numbered_as_a_session_is_taken_in_and_still_says_it_is_a_demo(tmp_path):
    service = demo._demo_service(tmp_path)
    demo._step(service, demo._open(session_id=DEMO))
    demo._step(service, demo._end())
    _settled(service)
    pipeline = _pipeline.Pipeline(service.root)
    assert pipeline.scan() == {DEMO: "ingested"}
    assert pipeline.landed[DEMO]["manifest"].expected_systems == []
    assert "demo" in json.loads((service.root / DEMO / "xcon" / "config.json").read_text())
    assert syncbox.usable(DEMO) is not None, "no sync box gives a demo's number"


def test_a_demo_under_its_own_number_has_both_files_and_the_pipeline_refuses_the_number(tmp_path):
    """What wl-xpreproc does today with `demo-…`: pinned, so the day it takes one this says so."""
    service = demo._demo_service(tmp_path)
    number = "demo-20270114-120000"
    demo._step(service, demo._open(session_id=number))
    demo._step(service, demo._end())
    _settled(service)
    assert (service.root / number / "xcon" / "DONE").exists()
    pipeline = _pipeline.Pipeline(service.root)
    assert pipeline.scan() == {number: "quarantined"}
    reason, detail = pipeline.quarantined[number]
    assert reason == "manifest_invalid" and "malformed session id" in detail["error"]


def test_a_kept_demos_files_are_finished_before_its_copy_and_what_is_missing_is_said(
        tmp_path, monkeypatch, capsys):
    """`wlx demo --keep`, whose service may stop before it wrote the second file."""
    session = _closed(tmp_path)
    ending = command._Demo(tmp_path / "wlx-demo-x", os.open(tmp_path, os.O_RDONLY), BY)
    ending.session_id = FIRST
    shutil.copytree(session, ending.root / FIRST)
    ending.close(tmp_path / "kept" / FIRST)
    assert _pipeline.Pipeline(tmp_path / "kept").scan() == {FIRST: "ingested"}
    capsys.readouterr()
    command._handed_over(session)
    assert capsys.readouterr() == ("", "")
    assert _pipeline.Pipeline(session.parent).scan() == {FIRST: "ingested"}

    (session / "xcon" / "DONE").unlink()
    with Disk(monkeypatch).full(files_named(".DONE")):
        command._handed_over(session)
    assert "not ready for the data pipeline: its xcon/DONE could not" in capsys.readouterr().err
    with (session / "xcon" / "welfare_notes.jsonl").open("a") as handle:
        handle.write('{"kind": "departure"}\n')
    command._handed_over(session)
    assert f"session {FIRST}'s return was not recorded" in capsys.readouterr().err
    (session / "kiosk").mkdir()
    command._handed_over(session)
    assert "no animal had a lane" in capsys.readouterr().out


def test_a_rigs_demo_and_a_stranded_one_are_handed_over_in_the_demo_folder(tmp_path):
    service = rig_demo._rig_service(tmp_path)
    folders, demos = (service.subjects, service.tasks, service.root), service.demo_root
    _step(service, rig_demo._open(session_id=DEMO, demo=True))
    service.shutdown()
    again = rig_demo._made(folders, demo_root=demos)
    _settled(again)
    assert [found.session_id for found in again.stranded_demos] == [DEMO]
    assert _pipeline.Pipeline(demos).scan() == {DEMO: "incomplete"}
    _step(again, _end(session_id=DEMO))
    _settled(again)
    assert _pipeline.Pipeline(demos).scan() == {DEMO: "ingested"}


def test_a_rigs_demo_closed_as_its_service_stopped_is_handed_over_by_the_next_start(tmp_path):
    service = rig_demo._rig_service(tmp_path)
    folders, demos = (service.subjects, service.tasks, service.root), service.demo_root
    _step(service, rig_demo._open(session_id=DEMO, demo=True), rig_demo._end())
    service.shutdown()
    assert _pipeline.Pipeline(demos).scan() == {DEMO: "incomplete"}
    _settled(rig_demo._made(folders, demo_root=demos))
    assert _pipeline.Pipeline(demos).scan() == {DEMO: "ingested"}


def test_a_real_session_astray_in_the_demo_folder_is_handed_over_where_it_is(tmp_path):
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open(systems=()))
    first.shutdown()
    demos = tmp_path / "demos"
    demos.mkdir()
    shutil.move(folders[2] / FIRST, demos / FIRST)
    service = rig_demo._made(folders, demo_root=demos)
    _settled(service)
    _step(service, _end(session_id=FIRST))
    _settled(service)
    assert _pipeline.Pipeline(demos).scan() == {FIRST: "ingested"}


def test_a_session_that_declares_no_systems_writes_neither(tmp_path):
    """`wlx run`'s, all simulated, and a session a test or a tool builds in code."""
    session = make_session(tmp_path)
    session.open()
    session.end()
    assert "manifest" not in json.loads((tmp_path / FIRST / "xcon" / "config.json").read_text())
    with pytest.raises(handoff.Undeclared, match="wlx run opened it"):
        handoff.write_manifest(tmp_path / FIRST)


# --- wlx hand-over ---------------------------------------------------------------------------------


def _aged(session: Path) -> None:
    for path in session.rglob("*"):
        os.utime(path, (1_000_000_000, 1_000_000_000))


def test_the_command_writes_what_the_service_could_not(tmp_path, capsys):
    session = _closed(tmp_path)
    (session / "session_manifest.yaml").unlink()
    assert cli.main(["hand-over", str(session)]) == 1
    assert "written to in the last 60 s" in capsys.readouterr().err, "beside a running service"
    _aged(session)
    assert cli.main(["hand-over", str(session)]) == 0
    assert "is ready for the data pipeline" in capsys.readouterr().out
    assert _pipeline.Pipeline(session.parent).scan() == {FIRST: "ingested"}


def test_the_command_rewrites_a_marker_only_when_told(tmp_path, capsys):
    session = _closed(tmp_path)
    _write(session)
    with (session / "xcon" / "words.jsonl").open("a") as handle:
        handle.write("{}\n")
    _aged(session)
    assert _pipeline.Pipeline(session.parent).scan() == {FIRST: "quarantined"}, "repaired by hand"
    assert cli.main(["hand-over", str(session)]) == 0
    assert "already has both files" in capsys.readouterr().out
    assert _pipeline.Pipeline(session.parent).scan() == {FIRST: "quarantined"}
    assert cli.main(["hand-over", "--again", str(session)]) == 0
    assert "it keeps what it took in then" in capsys.readouterr().out
    assert _pipeline.Pipeline(session.parent).scan() == {FIRST: "ingested"}


def test_the_command_refuses_a_session_still_open_a_kiosk_nobody_worked_in_and_no_session(
        tmp_path, capsys):
    service = _service(tmp_path / "rig")
    _step(service, _open())
    (tmp_path / "k" / "kiosk").mkdir(parents=True)
    for folder, said in ((service.root / FIRST, "its animal's return is not recorded"),
                         (tmp_path / "k", "no animal had a lane"),
                         (tmp_path / "none", "cannot be read")):
        assert cli.main(["hand-over", str(folder)]) == 1
        assert said in capsys.readouterr().err
    assert not (service.root / FIRST / "xcon" / "DONE").exists()


# --- a kiosk session (XC-678; wl-xpreproc's kiosk intake design §5, items 1, 2 and 4) -------------

#: A demo kiosk numbered for the pipeline, `--session-id`'s: the day's `00`, which no box gives.
KIOSK = DEMO
#: Its animals: two that work, and `ef03`, which drinks with no lane (its assignment taken away).
WORKERS, DRINKER = ("ab01", "cd02"), "ef03"


def _demo_kiosk(tmp_path, *, roster=(*WORKERS, DRINKER), session_id=KIOSK):
    """A demo kiosk as `wlx demo --kiosk ab01 cd02 ef03 --session-id` opens it, `ef03` with no
    approved assignment, so it gets no lane and only drinks; its roster naming all three, as
    wl-xpreproc's drinker rule reads it (XC-790)."""
    service, page, made = kiosk_demo._kiosk(tmp_path, animals=(*WORKERS, DRINKER))
    (service.subjects / DRINKER / "kiosk.json").unlink()
    kiosk_demo._open(service, page, session_id=session_id, enrolled=(*WORKERS, DRINKER),
                     roster=roster)
    return service, page, made / session_id


def _works(page, service, key: int) -> None:
    """The animal of number key `key` at the screen, one trial played and its boundary taken."""
    page.point(0.0, 0.0, key=key)
    kiosk_demo._plays(page, kiosk_demo.TARGET)
    service.step()


def _ended(service, page) -> None:
    page.queue(link.EndSession(by=BY, session_id=None, returned=None, confirm=False))
    service.step()
    assert service.kiosk is None


def _opened_at(folder: Path) -> float:
    rows = [json.loads(line) for line in (folder / "kiosk" / "session.jsonl").read_text().splitlines()]
    (opened,) = [row for row in rows if row["kind"] == "opened"]
    return opened["at"]


def _every_file(folder: Path) -> set[str]:
    return {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()}


def test_the_kiosk_names_copied_are_the_pipelines():
    from wl_xsavefile.contracts import kiosk as theirs

    assert handoff.KIOSK == theirs.KIOSK_DIRNAME == assignment.KIOSK_DIRNAME
    assert handoff.SESSION_LOG == kiosk.SESSION_LOG


def test_a_kiosk_session_is_taken_in_one_animal_day_at_a_time(tmp_path):
    """**The whole path for a kiosk** (XC-678): two animals work in their lanes and a third only
    drinks. Nothing is handed over while it runs. Once it has ended: a manifest for each animal
    with a lane, naming the kiosk's one number, that animal and its folder, its start the kiosk's;
    none for the drinker; each animal's own `xcon/DONE`, the drinker's too; one `kiosk/DONE` for
    the shared files. wl-xpreproc's own watcher takes each animal's day in, verified, and nothing
    of the drinker, and every file in the folder is under a marker, so the folder can be freed."""
    from wl_xsavefile.archive.kiosk import drinker_folders

    service, page, folder = _demo_kiosk(tmp_path)
    pipeline = _pipeline.Pipeline(folder.parent)
    check_animal, unlisted_files = pipeline.kiosk.check_animal, pipeline.kiosk.unlisted_files
    service.wall_clock = lambda: 1.8e9 + 600  # the first animal comes ten minutes after the open
    _works(page, service, 1)
    page.point(0.0, 0.0, key=3)
    service.step()
    _works(page, service, 2)
    assert (folder / DRINKER / "xcon" / "doses.jsonl").exists(), "ef03 drank ab01's dose"
    assert not (folder / DRINKER / "xcon" / "config.json").exists(), "with no lane"
    assert pipeline.scan_paths() == {} and not service._handing(), "nothing while it is open"

    _ended(service, page)
    assert not list(folder.rglob("DONE")), "nothing in the pass that took the End"
    _settled(service)

    for animal in WORKERS:
        manifest = _manifest(folder / animal)
        assert manifest == {
            "schema_version": 1, "session_id": KIOSK, "subject": animal, "rig": "",
            "started_at": manifest["started_at"], "started_at_source": "behavioral_control",
            "expected_systems": [], "expects_rig_record": True, "stimulus_calibration_id": None,
            "animal_folder": animal}
        read = _pipeline.their_manifest.SessionManifest.from_yaml(
            (folder / animal / "session_manifest.yaml").read_text())
        assert read.started_at.timestamp() == pytest.approx(_opened_at(folder), abs=1e-3)
        assert read.started_at.timestamp() == pytest.approx(1.8e9, abs=1e-3), "not its lane's"
        assert check_animal(folder, folder / animal, verify=True)[0] == "ready"
    assert not (folder / DRINKER / "session_manifest.yaml").exists()
    for animal in (*WORKERS, DRINKER):
        marker = _pipeline.marker(folder / animal)
        assert marker.system == "xcon"
        assert {entry.path for entry in marker.files} == _every_file(folder / animal / "xcon") - {"DONE"}
    shared = _pipeline.their_done.DoneMarker.from_yaml((folder / "kiosk" / "DONE").read_text())
    assert shared.system == "kiosk"
    assert {entry.path for entry in shared.files} == _every_file(folder / "kiosk") - {"DONE"}
    assert {"session.jsonl", "words.jsonl", "clock.jsonl", "dose_intents.jsonl"} <= {
        entry.path for entry in shared.files}
    assert unlisted_files(folder) == []
    assert drinker_folders(folder) == {DRINKER}

    outcomes = pipeline.scan_paths()
    assert sorted(outcomes.values()) == ["ingested", "ingested"] and pipeline.quarantined == {}
    assert sorted(path.split("/")[1] for path in outcomes) == list(WORKERS)
    assert {(landed.subject, landed.animal_folder, landed.session_id)
            for landed, _integrity in pipeline.landings} == {(a, a, KIOSK) for a in WORKERS}
    assert {integrity for _landed, integrity in pipeline.landings} == {"verified"}
    assert sorted(pipeline.scan_paths().values()) == ["already", "already"]


def test_a_kiosk_waits_for_its_sync_box_as_a_rig_does_and_a_simulated_box_is_never_listed(tmp_path):
    """`syncbox` is listed when the kiosk's sync module runs, as on a rig (their §5.4): the rig file
    ticks it and the box is real, so each animal waits for the box's own marker too. A simulated
    box, which records nothing, is never listed."""
    for name, box, listed in (("simulated", None, []), ("real", _sync.Gives(FIRST), ["syncbox"])):
        cage = _cage.Cage(tmp_path / name, [_cage.Animal("ab01")], [_cage.arrive(0.05, "ab01")])
        service = kiosk_open._service(cage)
        if box is not None:
            service.sync_box = box
        _step(service, kiosk_open._kiosk_open())
        for _ in range(200):
            service.kiosk.step()
        assert "ab01" in service.kiosk.lanes
        _step(service, link.EndSession(by=BY, session_id=None, returned=None, confirm=False))
        _settled(service)
        folder = cage.sessions / FIRST
        assert _manifest(folder / "ab01")["expected_systems"] == listed, name
        pipeline = _pipeline.Pipeline(cage.sessions)
        if listed:
            assert pipeline.scan_paths() == {"2027-01-14_01/ab01": "deferred"}
            _pipeline.land_system(folder, "syncbox")
        assert list(pipeline.scan_paths().values()) == ["ingested"], name


def test_an_animal_behind_gets_no_marker_until_its_next_lane_mends_it(tmp_path, monkeypatch):
    """**Their §5.7**: an End that leaves `cd02`'s `trials.jsonl` short (the disk refusing it) hands
    over everything else -- `cd02`'s manifest, `ab01`'s marker, `kiosk/DONE` -- and not `cd02`'s own
    marker, so the pipeline takes `ab01` in and waits for `cd02`. `cd02`'s next kiosk lane mends
    the record as it reads its stage carry, and the End of that kiosk hands the old one over."""
    disk = Disk(monkeypatch)
    service, page, folder = _demo_kiosk(tmp_path)
    _works(page, service, 1)
    with disk.full(lambda path, text: path.name == "trials.jsonl" and path.parent.parent.name == "cd02"):
        _works(page, service, 2)
        _ended(service, page)
    assert "cd02" in json.loads((folder / "kiosk" / "session.jsonl").read_text().splitlines()[-1])["behind"]
    _settled(service)

    assert (folder / "cd02" / "session_manifest.yaml").exists()
    assert not (folder / "cd02" / "xcon" / "DONE").exists()
    assert (folder / "ab01" / "xcon" / "DONE").exists() and (folder / "kiosk" / "DONE").exists()
    with pytest.raises(handoff.Behind, match=r"cd02 \(trials.jsonl\)"):
        _write(folder)
    outcomes = _pipeline.Pipeline(folder.parent).scan_paths()
    assert outcomes.pop(f"{KIOSK}/cd02") == "deferred"
    assert list(outcomes.values()) == ["ingested"]

    later = KIOSK.replace("-01-14_", "-01-15_")
    kiosk_demo._open(service, page, session_id=later, enrolled=(*WORKERS, DRINKER),
                     roster=(*WORKERS, DRINKER))
    _works(page, service, 2)
    _ended(service, page)
    _settled(service)
    assert (folder / "cd02" / "xcon" / "DONE").exists(), "mended, then handed over"
    outcomes = _pipeline.Pipeline(folder.parent).scan_paths()
    (mended,) = [path for path in outcomes if path.startswith("kiosk-animals/cd02/")
                 and path.endswith(f"/{KIOSK}")]
    assert outcomes[mended] == "ingested"


def test_an_open_dose_fault_holds_the_animals_marker(tmp_path):
    """An animal's `doses.jsonl` a fault row says is behind, with no `fault_cleared` after it and a
    dose row of the log's missing from it, is behind (`handoff.behind`): no session mends it after
    its close (XC-660)."""
    xcon = tmp_path / "ab01" / "xcon"
    xcon.mkdir(parents=True)
    fault = {"kind": "fault", "animal": "ab01", "file": str(xcon / "doses.jsonl")}
    charged = {"kind": "charged", "dose": 1, "earned_by": "ab01", "ml": 0.5}
    assert handoff.behind([fault, charged], "ab01", xcon) == ["doses.jsonl"]
    assert handoff.behind([fault, charged, {**fault, "kind": "fault_cleared"}], "ab01", xcon) == []
    assert handoff.behind([fault, charged], "cd02", xcon) == []


def test_a_kiosk_from_before_the_manifest_and_one_nobody_worked_in_are_handed_to_nobody(tmp_path):
    service, page, folder = _demo_kiosk(tmp_path)
    _works(page, service, 1)
    _ended(service, page)
    config = folder / "ab01" / "xcon" / "config.json"
    held = json.loads(config.read_text())
    del held["manifest"]
    config.write_text(json.dumps(held))
    with pytest.raises(handoff.Undeclared, match="ab01 declare nothing"):
        _write(folder)
    nobody = tmp_path / "nobody" / KIOSK
    (nobody / "kiosk").mkdir(parents=True)
    with pytest.raises(handoff.Undeclared, match="no animal had a lane"):
        _write(nobody)
    assert not [path for path in tmp_path.rglob("*") if path.name in ("DONE", "session_manifest.yaml")]


def test_a_kiosk_still_open_has_its_manifests_and_no_marker(tmp_path):
    service, page, folder = _demo_kiosk(tmp_path)
    _works(page, service, 1)
    with pytest.raises(handoff.StillOpen, match="no closed row"):
        _write(folder)
    assert (folder / "ab01" / "session_manifest.yaml").exists()
    assert not list(folder.rglob("DONE"))
    assert _pipeline.Pipeline(folder.parent).scan_paths() == {f"{KIOSK}/ab01": "deferred"}


def test_a_lane_declaring_another_session_or_folder_is_refused(tmp_path):
    """A lane's declaration naming another kiosk session, or another animal's folder, is a record
    moved or copied by hand: `NotWritten`, and nothing written over it."""
    service, page, folder = _demo_kiosk(tmp_path)
    _works(page, service, 1)
    _ended(service, page)
    config = folder / "ab01" / "xcon" / "config.json"
    kept = config.read_text()
    for field, value in (("session_id", "2027-01-13_00"), ("animal_folder", "cd02")):
        held = json.loads(kept)
        held["manifest"][field] = value
        config.write_text(json.dumps(held))
        with pytest.raises(handoff.NotWritten, match="not its own"):
            _write(folder)
        assert not list(folder.rglob("DONE")) and not list(folder.rglob("session_manifest.yaml"))


def test_a_demo_kiosk_takes_a_session_number_no_box_gives_and_no_other(tmp_path):
    """`wlx demo --kiosk --session-id`: the day's `00`, which the pipeline takes and no box gives, is
    the kiosk's number; a box's number is refused, so no demo is ever filed under a real one."""
    service, page, _made = kiosk_demo._kiosk(tmp_path)
    page.queue(link.OpenSession(
        by=BY, session_id=_sync.number(1), animal="", deployment="cage_side", view="direct",
        session_kind="training", departure="", delivered_today=None, answer=None, amend_to=None,
        amend_reason="", accepted=(), demo=True,
        kiosk=link.KioskOpen(cage="demo", group="demo", enrolled=kiosk_demo.ANIMALS, roster=(),
                             threshold=0.9, grace_s=2.0, frames=200, frame_bytes=64 * 2**20,
                             manual_doses=3)))
    service.step()
    assert service.kiosk is None
    assert any("YYYY-MM-DD_00" in refusal.why for refusal in service.refusals), service.refusals
    kiosk_demo._open(service, page, session_id=_sync.number(0))
    assert service.kiosk.session_id == _sync.number(0)


def test_a_kiosk_stopped_before_its_markers_is_found_by_its_files_alone(tmp_path):
    service, page, folder = _demo_kiosk(tmp_path)
    _works(page, service, 1)
    _ended(service, page)
    assert handoff.owed(folder.parent) == [folder]
    _settled(service)
    assert handoff.owed(folder.parent) == []
    (folder / "kiosk" / "DONE").unlink()
    assert handoff.owed(folder.parent) == [folder], "found again, by the files alone"


# --- the review's four (2026-12-20) ------------------------------------------------------------------


def test_a_dose_record_a_restart_mended_is_handed_over(tmp_path, monkeypatch):
    """**A dose fault outlives no mend**: the disk refuses ab01's `doses.jsonl` (a `fault` row), the
    process stops, and the restart writes the rows from the session log (`Kiosk._mend_doses`), with
    no `fault_cleared` row. The End then hands ab01 over: its file holds every dose row of its own
    that the log holds."""
    from test_kiosk_doses import _boundary, _earn, _lanes
    from test_kiosk_restart import _restarted
    from test_kiosk_water import _kiosk as water_kiosk
    from wl_xcon import record

    cage, service = water_kiosk(tmp_path, {1: "cd02"})
    _lanes(service, cage, "ab01", "cd02")
    _earn(service, "ab01")

    def full(self, kind, row):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(record.SessionRecord, "dose", full)
    _boundary(service)
    _earn(service, "ab01")
    monkeypatch.undo()
    folder = service.kiosk.directory.parent
    rows = handoff._log(folder)
    assert [row["animal"] for row in rows if row["kind"] == "fault" and row.get("file")] == [
        "ab01", "cd02"]

    again, _ = _restarted(cage)
    _step(again, link.EndSession(by=BY, session_id=None, returned=None, confirm=False))
    _settled(again)
    assert not [row for row in handoff._log(folder) if row["kind"] == "fault_cleared"]
    for animal in ("ab01", "cd02"):
        assert (folder / animal / "xcon" / "DONE").exists(), animal
    _write(folder, again=True)


def test_a_dose_record_short_of_a_row_the_log_holds_is_still_behind(tmp_path):
    """The other side of the rule: a `doses.jsonl` a fault row names, lacking a dose row of its
    animal's that the session log holds, is behind; with the row, it is not."""
    xcon = tmp_path / "ab01" / "xcon"
    xcon.mkdir(parents=True)
    fault = {"kind": "fault", "animal": "ab01", "file": str(xcon / "doses.jsonl")}
    charged = {"kind": "charged", "dose": 4, "earned_by": "ab01", "ml": 0.5}
    drunk = {"kind": "attributed", "dose": 4, "earned_by": "ab01", "received_by": "cd02"}
    other = {"kind": "charged", "dose": 5, "earned_by": "cd02", "ml": 0.5}
    rows = [fault, charged, drunk, other]
    (xcon / "doses.jsonl").write_text(json.dumps({"kind": "charged", "dose": 4}) + "\n")
    assert handoff.behind(rows, "ab01", xcon) == ["doses.jsonl"]
    with (xcon / "doses.jsonl").open("a") as handle:
        handle.write(json.dumps({"kind": "attributed", "dose": 4}) + "\n")
    assert handoff.behind(rows, "ab01", xcon) == []


def test_an_animal_held_back_is_said_on_the_feed(tmp_path, monkeypatch):
    """`Behind` is never swallowed: the hand-over after the End says whose record waits, and why,
    on the idle feed."""
    disk = Disk(monkeypatch)
    service, page, folder = _demo_kiosk(tmp_path)
    _works(page, service, 1)
    with disk.full(lambda path, text: path.name == "trials.jsonl" and path.parent.parent.name == "cd02"):
        _works(page, service, 2)
        _ended(service, page)
    _settled(service)
    (said,) = [control.said for control in service.controls
               if control.kind == "warning" and "data pipeline" in control.said
               and "cd02" in control.said]
    assert "trials.jsonl" in said and "next kiosk lane" in said and "ab01" not in said


def test_a_rig_demo_takes_no_number_a_box_could_give(tmp_path, monkeypatch, capsys):
    """`wlx demo --session-id`: the day's `00`, or a demo's own `demo-…`; never a number a sync box
    gives, refused before anything starts, so no demo's record is filed under a real session's."""
    def asked(**_):
        raise AssertionError("the demo started")

    monkeypatch.setattr(command._service, "lock_rig", asked)
    task = str(Path("tests/fixtures") / kiosk_demo.TASK)
    for number in (_sync.number(1), "2027-01-14", "anything"):
        assert cli.main(["demo", task, "--session-id", number, "--no-browser"]) == 1, number
        assert "is not a demo's number" in capsys.readouterr().err, number
    with pytest.raises(AssertionError, match="the demo started"):
        cli.main(["demo", task, "--session-id", DEMO, "--no-browser"])


def test_our_own_temporary_leftover_is_removed_and_said_and_every_other_file_listed(tmp_path):
    """A power cut inside `record._replace` leaves `.<name>.<pid>.tmp`: removed before the listing,
    and said in the folder's `handoff.jsonl`, which is listed. Every other file is listed, a name
    starting with a dot among them, so wl-xpreproc's `unlisted_files` names nothing."""
    session = _closed(tmp_path)
    xcon = session / "xcon"
    (xcon / ".config.json.999999.tmp").write_text("{")
    (xcon / ".DS_Store").write_text("x")
    _write(session)
    listed = {entry.path for entry in _pipeline.marker(session).files}
    assert ".DS_Store" in listed and "handoff.jsonl" in listed
    assert not (xcon / ".config.json.999999.tmp").exists()
    (note,) = [json.loads(line) for line in (xcon / "handoff.jsonl").read_text().splitlines()]
    assert note["removed"] == ".config.json.999999.tmp"
    assert _pipeline.Pipeline(session.parent).scan() == {FIRST: "ingested"}


def test_a_live_writers_temporary_file_is_left_and_the_marker_waits(tmp_path):
    """One of a process still running is not ours to remove: no marker yet."""
    session = _closed(tmp_path)
    (session / "xcon" / f".config.json.{os.getpid()}.tmp").write_text("{")
    with pytest.raises(handoff.NotWritten, match="is being written"):
        _write(session)
    assert not (session / "xcon" / "DONE").exists()


def test_a_link_in_a_record_is_refused_and_named(tmp_path):
    """A symlink, a file's or a folder's, is never listed, and the pipeline would never free a
    folder holding one: the marker is refused, naming it."""
    session = _closed(tmp_path)
    (session / "xcon" / "elsewhere.jsonl").symlink_to(tmp_path)
    with pytest.raises(handoff.NotWritten, match="elsewhere.jsonl"):
        _write(session)
    assert not (session / "xcon" / "DONE").exists()


def test_the_command_reports_a_kiosk_animals_new_marker_as_written(tmp_path, capsys):
    """`wlx hand-over <kiosk>` says "already has its files" only when every marker is there: an
    animal's `DONE` written now, after its mend, is reported as written."""
    service, page, folder = _demo_kiosk(tmp_path)
    _works(page, service, 1)
    _ended(service, page)
    _settled(service)
    _aged(folder)
    assert cli.main(["hand-over", str(folder)]) == 0, capsys.readouterr()
    assert "already has its files" in capsys.readouterr().out
    (folder / "ab01" / "xcon" / "DONE").unlink()
    assert cli.main(["hand-over", str(folder)]) == 0, capsys.readouterr()
    assert "is ready for the data pipeline" in capsys.readouterr().out
    assert (folder / "ab01" / "xcon" / "DONE").exists()


# --- an open's clock reading that comes too late (XC-930) ----------------------------------------------


@pytest.fixture
def late(monkeypatch):
    """wl-clock installed, an open's reading held until `go` is set, a close's given at once; each
    `Opening` made is in `made`."""
    monkeypatch.setattr(hostclock, "installed", lambda: "/opt/wl-clock")
    go, made = threading.Event(), []

    def for_row(kind, read_at):
        if kind == "open":
            go.wait(60.0)
        return hostclock.Reading("wl-clock", True, 0.0, 1e-5, read_at,
                                 hostclock.Judged("ok", "following", "locked", report={"k": kind}))

    class Opening(hostclock.Opening):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(hostclock, "for_row", for_row)
    monkeypatch.setattr(hostclock, "Opening", Opening)
    yield go, made
    go.set()


def _as_it_is(folder: Path) -> dict:
    """Every file under `folder`: its bytes, and its inode, which a file replaced changes."""
    return {path.relative_to(folder).as_posix(): (path.read_bytes(), path.stat().st_ino)
            for path in folder.rglob("*") if path.is_file()}


@pytest.mark.parametrize("where", ["rig", "kiosk"])
def test_nothing_is_replaced_once_it_is_hashed_for_done(tmp_path, late, where):
    """wl-xpreproc's third condition (XC-930): the open's reading comes only once `DONE` holds the
    clock log's hash. Every file stays the file it was, whatever the service or the closed session
    does after."""
    go, made = late
    if where == "rig":
        service = _service(tmp_path)
        _step(service, _open(systems=()))
        closed, folder, system = service.session, service.root / FIRST, "xcon"
        _step(service, _end())
        assert service.session is None
    else:
        service, page, folder = _demo_kiosk(tmp_path)
        _works(page, service, 1)
        closed, system = service.kiosk, "kiosk"
        _ended(service, page)
    _settled(service)
    assert (folder / system / "DONE").exists()
    hashed = _as_it_is(folder)
    (opening,) = made
    assert not opening._read.is_set()
    go.set()
    assert opening._read.wait(5.0)
    for _pass in range(5):
        service.step()
    closed._lab_time()
    closed._settle_open()
    assert _as_it_is(folder) == hashed
