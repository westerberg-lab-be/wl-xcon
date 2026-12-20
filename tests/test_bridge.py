"""**The kiosk's USB bridge** (`wl_xcon/bridge.py`; the kiosk plan's Task 21; the design §5.4a): the
first hardware form of `dio`, and the kiosk's pump, whose dose path is welfare-critical (§5.9, item
9).

The carrier board does not exist yet, so the bridge here is a stand-in (`tests/_bridge.py`) built
from `wl-touchtrain`'s interface note alone (`docs/wl-xcon-interface-note.md` at `7c3e530`, SHA-256
`51b70a00...735f`, read 2026-12-12), and held first to the note's own vectors. **They are vendored,
not imported**, as wl-preproc's fixtures are (`tests/test_saccade.py`): byte-identical copies of
`docs/bridge-vectors/` there, each pinned by its SHA-256, so CI needs no `wl-touchtrain` and a copy
that drifts fails.

Then the port against that stand-in, and then the kiosk on it, through `Service.step` on the
simulated cage: what each failure does to the trial, the record and the console."""

from __future__ import annotations

import dataclasses
import errno
import hashlib
import json
import sys
import threading
import time
import tracemalloc
from datetime import date, timedelta
from pathlib import Path

import pytest

import _bridge
import _cage
from _builds import built_on
from _bridge import PATH, Board, Cable, Live, on_cage
# Autouse: a port loop that never waits fails the test at `STALL_S`, never hangs a shard.
from _bridge import stalls_fail_fast  # noqa: F401
from _rig import PATH as RIG_FILE
from _rig import RIG
# Autouse: `wlx taskd --bridge`, run here in this process, builds its `ZmqLink` inside `main()`; its
# context is destroyed at teardown without `close()` (`tests/_zmq_release.py`), so a mutant that
# neuters `link._release` leaves no context for the collector to hang on in a later test (run
# 49119030463: `test_c3_path.py` hung on this file's).
from _zmq_release import _every_zmq_context_released  # noqa: F401
from test_kiosk_binding import _jump, _lanes, _starts
from test_kiosk_doses import _table
from test_kiosk_lanes import _bounds, _rows
from test_kiosk_open import ALLOCATION, _allocation, _block, _kiosk_open, _Kiosked
from test_service import BY, _end, _open, _refused, _step
from wl_xcon import assignment, bridge, cli, codelog, hostclock, kiosk, link, service as services, syncbox, welfare
from wl_xcon.task import After, On, Outcome, Reward, State, Trial

FIXTURES = Path(__file__).parent / "fixtures" / "wl-touchtrain"
#: `wl-touchtrain`'s vector files at `7c3e530`: a published version is never edited there.
SHA256 = {
    "protocol-v1.json": "e4c96e231898e70b1c7cca14a029cb75a48cd0c748a11bf7cb9c1d97a335fc25",
    "policy-v1.json": "e279495b0a56d742c4c78cf6f11e3f1e8e5cb6ba606407629ebbc04240f4427b",
}
PROTOCOL = json.loads((FIXTURES / "protocol-v1.json").read_bytes())
POLICY = json.loads((FIXTURES / "policy-v1.json").read_bytes())
#: The cage's dose, 50 uL, and the answers every frame the port sends may lack.
ML = _cage.ML_PER_DOSE


# --- the note's vectors, in full ------------------------------------------------------------------


def test_the_vectors_are_wl_touchtrains_byte_for_byte():
    for name, digest in SHA256.items():
        assert hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest() == digest, name
    assert (len(PROTOCOL["valid"]), len(PROTOCOL["invalid"])) == (54, 20)
    assert len(POLICY["scenarios"]) == 41
    assert PROTOCOL["protocol_version"] == POLICY["protocol_version"] == bridge.PROTOCOL


def test_every_valid_frame_encodes_and_decodes_as_the_vectors_say():
    for entry in PROTOCOL["valid"]:
        assert bridge.encode(entry["msg"], entry["seq"]).hex() == entry["frame_hex"], entry
        assert bridge.decode(bytes.fromhex(entry["frame_hex"])) == (entry["msg"], entry["seq"]), entry


def test_every_invalid_frame_is_refused_as_its_kind():
    for entry in PROTOCOL["invalid"]:
        with pytest.raises(bridge.Malformed) as refused:
            bridge.decode(bytes.fromhex(entry["frame_hex"]))
        assert refused.value.kind == entry["kind"], entry


@pytest.mark.parametrize("scenario", POLICY["scenarios"], ids=lambda scenario: scenario["name"])
def test_the_stand_in_bridge_does_as_every_policy_scenario_says(scenario):
    """Every output of every tick: the stand-in the port is tested on is the note's bridge, not this
    repository's idea of one."""
    board = Board()
    inputs = {record["i"]: record for record in scenario["inputs"]}
    outputs = {record["i"]: record for record in scenario["outputs"]}
    want = None
    for tick in range(scenario["ticks"]):
        given = inputs.get(tick, {})
        if given.get("reset"):
            board.reset()
        board.witness_high = given.get("witness_high", board.witness_high)
        frame = given.get("frame_hex")
        got = board.tick(None if frame is None else bytes.fromhex(frame),
                         given.get("barcode_edge", False), given.get("adc_drdy", False))
        if tick in outputs:
            want = {name: value for name, value in outputs[tick].items() if name != "i"}
        assert got == want, (scenario["name"], tick, given)


def test_the_notes_constants_are_this_modules():
    said = POLICY["constants"]
    assert bridge.HEARTBEAT_TIMEOUT_S == said["HEARTBEAT_TIMEOUT_US"] / 1e6
    assert bridge.QUEUE == said["DOSE_QUEUE"]
    assert bridge.PULSE_S == pytest.approx((said["DOSE_HIGH_US"] + said["DOSE_LOW_MIN_US"]) / 1e6)
    # Ours, and above the 20 ms the note promises.
    assert bridge.ANSWER_S > 0.020


# --- the port ---------------------------------------------------------------------------------------


def _port(cable: Cable, **given) -> bridge.Port:
    return bridge.Port(PATH, system=cable, clock=cable.clock, wall=lambda: cable.now + 1e9,
                       threaded=False, **given)


def test_a_pump_is_threaded_as_its_port_is():
    """`Pump.threaded` is the port's own `_threaded`, a `bool` either way: what writes each dose down
    first (`dosing.Recorded`) has a thread only where the port has one. A pump saying `None`, which
    reads as unthreaded, would pass every test on an unthreaded port. Neither port is opened."""
    cable = Cable()
    for threaded in (True, False):
        port = bridge.Port(PATH, system=cable, clock=cable.clock, wall=lambda: cable.now + 1e9,
                           threaded=threaded)
        assert bridge.Pump(port).threaded is threaded


def _armed(cable: Cable | None = None, **given):
    """A port open on a bridge, its session open and its pump told a dose is 50 uL."""
    cable = Cable() if cable is None else cable
    cable.run(0.01)
    port = _port(cable, **given).open()
    assert port.session(True) is None
    pump = bridge.Pump(port)
    pump.calibrated(ML, 1)
    return cable, port, pump


def _recovered(port, cable, seconds: float = 5.0) -> None:
    """The kiosk reads the fault, and the port's thread runs until it has made the link again."""
    end = cable.now + seconds
    while port.fault() is not None:
        assert cable.now < end, port.fault()
        if not port.turn():
            cable.run(0.1)


def _turned_until(port, done, turns: int = 10_000) -> None:
    """The port's thread turned until `done()`, at most `turns` passes: a port whose turn does
    nothing fails here rather than hanging the suite (run 49119030463, `bridge.Port.turn`)."""
    for _ in range(turns):
        if done():
            return
        port.turn()
    pytest.fail(f"the port turned {turns} times and its work is still not done")


def _kinds(port, kind: str) -> list[dict]:
    return [row for row in port.notes() if row["kind"] == kind]


def test_an_unknown_protocol_version_is_refused():
    """Protocol 2, or a frame of another version's header: refused in a sentence, the port let go,
    and **nothing sent after the greeting**."""
    cable = Cable(Board(proto=2))
    port = _port(cable)
    with pytest.raises(bridge.Refused, match="speaks protocol version 2, and wl-xcon knows 1"):
        port.open()
    assert [message for _, message in cable.frames] == [{"type": "Hello"}]
    for _ in range(50):
        port.turn()
        cable.run(0.1)
    assert len(cable.frames) == 1 and cable.opens == 1
    # A port told of version 2 takes it.
    assert _port(Cable(Board(proto=2)), versions=frozenset({1, 2})).open().fault() is None

    other = Cable()
    frame = bytes.fromhex(next(entry["frame_hex"] for entry in PROTOCOL["invalid"]
                               if entry["kind"] == "bad_version"))
    other.mute = {"Hello"}
    other.write, write = (lambda fd, data: (other._coming.append((other.now, 0, frame)),
                                            write(fd, data))[1]), other.write
    with pytest.raises(bridge.Refused, match="another protocol version"):
        _port(other).open()


@pytest.mark.parametrize("wrong, said", [("out", "it is not there"),
                                         ("silent", "did not answer its greeting")])
def test_a_port_missing_or_silent_is_refused(wrong, said):
    cable = Cable()
    cable.out = wrong == "out"
    cable.deaf = {"Hello"} if wrong == "silent" else set()
    with pytest.raises(bridge.Refused, match=said) as refused:
        _port(cable).open()
    assert str(PATH) in str(refused.value) and cable._fds == set()


def test_a_new_port_closes_before_its_first_open_and_takes_no_pulse_of_the_last_process():
    """**The note's ruling R62**: the last process left the session open and armed, with 15 pulses
    queued. The new port closes first, so those not started are dropped, and its own dose is the
    only one after; the pulse under way completes."""
    cable, last, pump = _armed()
    pump.deliver(15 * ML)
    last.settle()
    cable.run(0.055)
    # The process dies, and the next opens the port at once.
    port = _port(cable).open()
    sent = [message for _, message in cable.frames]
    assert sent[-3:] == [{"type": "Hello"}, {"type": "Heartbeat"}, {"type": "Session", "open": False}]
    started = len(cable.pulses)
    assert 1 <= started <= 2 and not cable.board.armed
    assert port.session(True) is None and port.fault() is None
    cable.run(0.5)
    assert len(cable.pulses) == started and cable.board.session
    assert all(message["type"] != "Nack" for message in cable.sent("Session"))


def test_the_port_sends_the_notes_bytes_from_buffers_made_once():
    """Each frame `_send` builds in its own buffers is the encoder's, byte for byte, zeros in the
    sequence number, the word and the check among them; and sending keeps nothing."""
    cable, port, _ = _armed()
    wrote = []
    write = cable.write
    cable.write = lambda fd, data: (wrote.append(bytes(data)), write(fd, data))[1]
    for word in (0, 1, 0x00FF, 0x0100, 0x1234, 0xFFFF):
        port._head = (port._head | 0xFF) + 1 if word == 1 else port._head
        port._tail = port._head
        seq = port._head & 0xFFFF
        port.word(word)
        assert wrote[-1] == bridge.encode({"type": "Code", "word": word}, seq)
    cable.write = write
    port.turn()
    assert port.fault() is None

    card = bridge.Card(port)

    def words() -> None:
        for word in range(200):
            card.emit(word)
        _turned_until(port, lambda: port._tail >= port._head)
        for kept in (cable.frames, cable.words, cable._asked):  # The stand-in's own records.
            kept.clear()

    # Past one turn of its ring (`bridge.SLOTS`), so every slot has held an instant.
    for _ in range(bridge.SLOTS // 200 + 1):
        words()
    tracemalloc.start()
    try:
        words()
        before = tracemalloc.take_snapshot()
        words()
        after = tracemalloc.take_snapshot()
    finally:
        tracemalloc.stop()
    grown = [stat for stat in after.compare_to(before, "filename")
             if stat.size_diff > 512 and stat.traceback[0].filename == bridge.__file__]
    assert grown == []


def test_reading_the_fault_does_no_io_waits_for_nothing_and_builds_nothing():
    """**What the trial loop reads every frame** (`kiosk._Faults`): `Port.fault` and `Pump.fault`,
    clear and faulted. No system call, no lock taken (held here by another), no time passing, and no
    instruction that builds."""
    cable, port, pump = _armed()
    calls = []
    for name in ("open", "read", "write", "wait", "close"):
        setattr(cable, name, lambda *_, name=name: calls.append(name))
    now = cable.now
    with port._lock:
        for said in (None, "its port closed"):
            port._fault = port._witness = said
            for _ in range(1000):
                assert port.fault() is said and pump.fault() is said
    assert calls == [] and cable.now == now
    assert built_on(port.fault) == built_on(pump.fault) == []


def test_answers_are_matched_by_their_number_in_whatever_order_they_come():
    """The words' answers take 60 ms and a dose's none, so the dose's overtakes them: each is its own
    frame's, and nothing is at fault. Were the order believed, the dose would be a word's."""
    cable, port, pump = _armed()
    cable.slow = {"Code": 0.060}
    port.word(1)
    port.word(2)
    pump.deliver(2 * ML)
    assert pump.settle() == (None,)
    assert port._tail < port._head, "the words' answers were not outstanding"
    for _ in range(3):
        port.turn()
    assert port.fault() is None and port._tail == port._head and cable.words == [1, 2]


def test_an_answer_to_no_frame_sent_is_named_and_answers_nothing():
    """An `Ack` whose number is the dose's plus the ring's 1024 slots lands in the dose's slot, and is
    not the dose's: the dose stays unanswered, so not known given."""
    cable, port, pump = _armed()
    cable.mute = {"Dose"}
    seq = port._head
    pump.deliver(ML)
    cable.send({"type": "Ack", "seq": seq + bridge.SLOTS, "t_mcu_us": 0})
    assert "did not answer a dose" in pump.settle()[0]
    (unasked,) = _kinds(port, "unasked")
    assert unasked["seq"] == seq + bridge.SLOTS


def test_no_dose_is_sent_with_no_session_open():
    """Before the first open and after the close the dose line is off, so a dose raises and no frame
    goes out; and a port let go with a session open closes it first."""
    cable = Cable()
    port = _port(cable).open()
    pump = bridge.Pump(port)
    pump.calibrated(ML, 1)
    for opened in (None, True, False):
        if opened is not None:
            assert port.session(opened) is None
        if not opened:
            with pytest.raises(bridge.Failed, match="no session open"):
                pump.deliver(ML)
    assert cable.sent("Dose") == [] and port.fault() is None
    port.session(True)
    port.close()
    assert cable.sent("Session")[-1] == {"type": "Session", "open": False}
    assert not cable.board.session and cable._fds == set()


def test_a_late_answer_stays_a_fault_and_nothing_is_sent_again():
    """A dose's answer comes 50 ms after the threshold. It was declared missing, so the dose stays
    not known given and the bridge at fault; the log says the answer came late; and the dose is sent
    **once**, through the recovery and after it."""
    cable, port, pump = _armed()
    cable.slow = {"Dose": bridge.ANSWER_S + 0.05}
    pump.deliver(2 * ML)
    assert pump.settle() == (f"it did not answer a dose within {bridge.ANSWER_S:g} s",)
    assert port.fault() == f"it did not answer a dose within {bridge.ANSWER_S:g} s"
    cable.slow = {}
    cable.run(0.06)
    port._poll(0.0)
    (late,) = _kinds(port, "late")
    assert late["after_s"] > bridge.ANSWER_S and late["refused"] is None
    assert port.fault() is not None
    _recovered(port, cable)
    cable.run(1.0)
    assert cable.sent("Dose") == [{"type": "Dose", "k": 2}]


@pytest.mark.parametrize("why", ["refused", "unanswered", "not written", "gone", "never heard"])
def test_every_way_a_dose_fails_is_said_and_puts_the_bridge_at_fault(why):
    """**The coordinator's ruling 2**: a refused or timed-out dose sets `Port.fault`; so does one the
    port does not take, which raises at once. None is known given, and none is sent again."""
    cable, port, pump = _armed()
    if why == "refused":
        cable.board.armed = False
    elif why == "unanswered":
        cable.mute = {"Dose"}
    elif why == "never heard":
        cable.deaf = {"Dose"}
    elif why == "not written":
        cable.full = True
    else:
        cable.unplug()
    if why in ("not written", "gone"):
        with pytest.raises(bridge.Failed):
            pump.deliver(ML)
        assert pump.settle() == ()
    else:
        pump.deliver(ML)
        (said,) = pump.settle()
        assert said is not None and ("not armed" in said if why == "refused"
                                     else "did not answer a dose" in said)
    assert port.fault() is not None
    asked = len(cable.sent("Dose"))
    with pytest.raises(bridge.Failed, match="at fault"):
        pump.deliver(ML)
    cable.mute, cable.deaf, cable.full, cable.out = set(), set(), False, False
    _recovered(port, cable)
    assert len(cable.sent("Dose")) == asked <= 1


def test_the_link_is_made_again_only_once_the_kiosk_has_read_the_fault():
    """A fault that began and was mended between two frames would pause nothing. The link so waits for
    the kiosk to read the fault; with no kiosk open it waits for nobody."""
    cable, port, _ = _armed()
    cable.mute = {"Code"}
    port.word(7)
    cable.run(0.2)
    port.turn(0.0)
    cable.mute = set()
    opens = cable.opens
    for _ in range(20):
        port.turn()
    assert cable.opens == opens and port._fault is not None
    _recovered(port, cable)
    assert cable.opens == opens + 1

    port.session(False)
    cable.unplug()
    port.turn()
    cable.out = False
    for _ in range(30):
        cable.run(0.1)
        port.turn()
    assert port._fault is None


def test_a_silence_of_a_second_is_a_loss_only_a_close_and_an_open_end():
    """**The note §4**: the port's thread held for 1.2 s. The bridge has latched the loss, so a
    heartbeat alone re-arms nothing: the port says so, and recovers with the heartbeat **first**,
    then the close, the open and the heartbeat that arms."""
    cable, port, pump = _armed()
    cable.run(1.2)
    port.turn(0.0)
    assert port.fault() is not None and "dose line" in port.fault()
    assert not cable.board.armed and cable.board.latched
    before = len(cable.frames)
    _recovered(port, cable)
    assert [(message["type"], message.get("open")) for _, message in cable.frames[before:]
            if message["type"] != "Hello"] == [
        ("Heartbeat", None), ("Session", False), ("Session", True), ("Heartbeat", None)]
    assert cable.board.armed
    recovered = [row for row in port.notes() if row["kind"] == "recovered"]
    assert len(recovered) == 1 and "dose line" in recovered[0]["why"]
    pump.deliver(ML)
    assert pump.settle() == (None,)


def test_a_dose_started_before_a_loss_completes_and_the_rest_are_said_to_be_in_doubt():
    """Fifteen doses are taken, and 0.2 s later the computer falls silent until after the bridge's
    1 s. Every pulse had 1 s to go, so all 15 go out and none is in doubt; taken 0.5 s before the
    loss, those not yet started never are, and the log says how many."""
    cable, port, pump = _armed()
    pump.deliver(15 * ML)
    assert pump.settle() == (None,)
    cable.run(1.3)
    port.turn(0.0)
    assert len(cable.pulses) == 15 and _kinds(port, "in_doubt") == []

    cable, port, pump = _armed()
    port.paced(0.9)
    cable.run(0.5)
    pump.deliver(15 * ML)
    assert pump.settle() == (None,)
    cable.run(1.0)
    port.turn(0.0)
    started = len(cable.pulses)
    assert 1 <= started < 15 and not cable.board.high
    (doubt,) = _kinds(port, "in_doubt")
    assert abs(doubt["doses"] - (15 - started)) <= 1


def test_a_close_waits_for_the_doses_the_bridge_has_taken():
    """A kiosk's End right after a dose of five: the close would drop the pulses not yet started, so
    it waits for them, the heartbeat going on."""
    cable, port, pump = _armed()
    pump.deliver(5 * ML)
    assert pump.settle() == (None,)
    assert port.session(False) is None
    assert len(cable.pulses) == 5 and not cable.board.session and not cable.board.armed


def test_an_mcu_reset_is_a_fault_and_the_link_is_made_again():
    cable, port, pump = _armed()
    cable.reset()
    port.turn()
    assert port.fault() is not None
    _recovered(port, cable)
    assert cable.board.armed and port.run == 2
    pump.deliver(ML)
    assert pump.settle() == (None,)


def test_the_bridge_unplugged_is_tried_again_until_it_is_back_and_said_once():
    cable, port, _ = _armed()
    cable.unplug()
    port.turn()
    for _ in range(100):
        port.fault()
        port.turn()
        cable.run(0.1)
    said = [row["why"] for row in _kinds(port, "fault")]
    assert said == ["its port closed: its cable is out, or it restarted",
                    "it is not there: no device is at its port"]
    cable.out = False
    _recovered(port, cable)
    assert cable.board.armed


def test_a_dose_is_a_whole_count_from_the_sessions_calibration_or_is_refused():
    """The bridge carries counts. Every count it takes is found from its volume at an awkward
    calibration, as `welfare.dose_ml` computes it, and reaches the wire as that count; a volume
    between two, past 15, or with no calibration is refused with nothing sent."""
    cable, port, pump = _armed()
    awkward = 3 * 46.7 / 1000.0
    pump.calibrated(awkward, 3)
    for k in (1, 2, 7, 15):
        pump.deliver(welfare.dose_ml(float(k), awkward))
        assert pump.settle() == (None,)
        assert cable.sent("Dose")[-1] == {"type": "Dose", "k": k}
        port._drained_at = cable.now
        cable.run(0.95)
        port._beat_at = cable.now
        cable.board.beat_us = cable.board.ticks * _bridge.TICK_US
    sent = len(cable.sent("Dose"))
    for ml in (awkward * 1.5, welfare.dose_ml(16, awkward), 0.0, 2 * ML):
        with pytest.raises(bridge.Failed, match="not 1 to 15 whole doses"):
            pump.deliver(ml)
    with pytest.raises(bridge.Failed, match="no calibration"):
        bridge.Pump(port).deliver(ML)
    assert len(cable.sent("Dose")) == sent and port.fault() is None


def test_the_pumps_own_queue_is_never_asked_for_more_than_it_holds():
    """**wl-juicer's queue, which the bridge cannot see** (the note §4: "Keep the doses Acked but not
    yet witnessed at 15 or fewer"): at four revolutions a dose takes it 0.85 s by its own design, far
    slower than the bridge's pulses. Ten doses just sent leave room for five, then one more each
    0.85 s; a sixth is refused before it is sent."""
    cable, port, pump = _armed()
    pump.calibrated(ML, 4)
    pump.deliver(10 * ML)
    assert pump.settle() == (None,) and pump.room() == 5
    assert "overfill the pump's queue" in pump.ready(6) and pump.ready(5) is None
    with pytest.raises(bridge.Failed, match="overfill"):
        pump.deliver(6 * ML)
    assert cable.doses() == 10 and port.fault() is None
    end = cable.now + 1.7
    _turned_until(port, lambda: cable.now >= end)
    assert pump.room() == 7


def test_heartbeats_are_sent_outside_the_trial_loop_and_stop_at_close():
    """**In real time, on the port's own thread, over a pseudo-terminal** (`_bridge.Live`): while this
    thread, the trial loop's, sleeps 1.5 s and calls nothing, heartbeats go on and the bridge stays
    armed past its 1 s; every one is sent by the port's thread. After `close` not one more comes."""
    with Live() as live:
        port = bridge.Port(live.path, answer_s=5.0)
        senders, beat = set(), port.heartbeat
        port.heartbeat = lambda: (senders.add(threading.current_thread().name), beat())
        port.open()
        assert port.session(True) is None, port.fault()
        before = len(live.sent("Heartbeat"))
        time.sleep(1.5)
        assert len(live.sent("Heartbeat")) >= before + 2
        assert live.board.armed and port.fault() is None
        assert senders == {"bridge"}
        assert port.session(False) is None
        port.close()
        assert not live.board.session
        ended = len(live.frames)
        time.sleep(0.6)
        assert len(live.frames) == ended
        assert "bridge" not in {thread.name for thread in threading.enumerate()}


def test_the_real_port_gives_a_dose_and_says_when_its_cable_is_out():
    """The real system calls and the real thread: the port opens raw, a dose is taken and goes out as
    its pulses, a second port on the same device is refused while this one holds it, and the cable
    out is a fault."""
    with Live() as live:
        port = bridge.Port(live.path, answer_s=5.0).open()
        try:
            assert port.session(True) is None, port.fault()
            pump = bridge.Pump(port)
            pump.calibrated(ML, 1)
            pump.deliver(3 * ML)
            assert pump.settle() == (None,)
            bridge.Card(port).emit(513)
            limit = time.monotonic() + 10.0
            while (live.pulses < 3 or live.board.word != 513) and time.monotonic() < limit:
                time.sleep(0.01)
            assert live.pulses == 3 and live.board.word == 513
            live.unplug()
            while port.fault() is None and time.monotonic() < limit:
                time.sleep(0.01)
            assert port.fault() is not None
            with pytest.raises(bridge.Failed, match="at fault"):
                pump.deliver(ML)
        finally:
            port.close()


def test_a_thread_that_breaks_is_a_fault_never_a_silence():
    """Anything raised on the port's thread is the bridge's fault, and the link is made again."""
    with Live() as live:
        port = bridge.Port(live.path, answer_s=5.0).open()
        try:
            feed, broke = port._feed, []

            def feeding(data):
                if not broke:
                    broke.append(True)
                    raise RuntimeError("a frame it could not take")
                feed(data)

            port._feed = feeding
            limit = time.monotonic() + 10.0
            said = None
            while said is None and time.monotonic() < limit:
                said = next((row for row in port.notes() if row["kind"] == "fault"), None)
                time.sleep(0.01)
            assert said is not None and "a frame it could not take" in said["why"]
            while port.fault() is not None and time.monotonic() < limit:
                time.sleep(0.01)
            assert port.fault() is None
        finally:
            port.close()


def test_the_card_has_no_line_but_its_words():
    """The dose line is the pump's alone: a reward line raised past `Welfare` is refused."""
    card = bridge.Card(_armed()[1])
    for refused in (lambda: card.reward(True), card.stim_trigger, lambda: card.read(1)):
        with pytest.raises(bridge.Refused):
            refused()


def test_the_ports_clock_is_the_word_logs():
    """`CLOCK_MONOTONIC` for both, so a session's open and a word's send are one clock's instants."""
    made = bridge.Port(PATH)
    assert made._clock is codelog.monotonic


def test_a_heartbeat_that_could_not_keep_the_bridge_armed_is_refused():
    port = _port(Cable())
    for beat, timeout in ((0.0, 1.0), (1.0, 1.0), (0.5, 0.4), (0.5, 1.5)):
        with pytest.raises(ValueError, match="dose line off"):
            port.paced(beat, timeout)
        with pytest.raises(ValueError, match="heartbeat"):
            kiosk.Settings(heartbeat_s=beat, heartbeat_timeout_s=timeout)
    with pytest.raises(ValueError, match="answer timeout"):
        _port(Cable(), answer_s=0.0)


@pytest.mark.parametrize("when", ["as its last frame is answered", "as it is done"])
def test_a_fault_that_comes_as_the_link_is_made_again_is_kept(when):
    """A word the port does not take while the link is being made again, at its last step: the dose
    line is off once more, so the bridge stays at fault until the next recovery. Cleared with the
    old one, no fault would stand, the kiosk would go on, and every dose would be charged and
    refused."""
    cable, port, _ = _armed()
    cable.mute = {"Code"}
    port.word(7)
    cable.run(0.2)
    port.turn(0.0)
    cable.mute = set()
    assert port.fault() is not None
    name = "_beat" if when == "as its last frame is answered" else "_cycle"
    step, refused = getattr(port, name), []

    def then_refused(*given):
        done = step(*given)
        if done and cable.board.armed and not refused:
            refused.append(done)
            cable.full = True
            port.word(9)
            cable.full = False
        return done

    setattr(port, name, then_refused)
    port.turn()
    assert refused == [True] and not port._armed
    assert port.fault() is not None, "the dose line is off and no fault stands"
    _recovered(port, cable)
    assert port._armed and cable.board.armed and port.ready(1) is None


def test_a_fault_is_ended_and_the_dose_line_held_for_on_at_one_instant():
    """The trial loop's word is refused the moment the port's thread lets go of the lock it ended the
    old fault under: the new fault stands."""
    cable, port, _ = _armed()
    cable.mute = {"Code"}
    port.word(7)
    cable.run(0.2)
    port.turn(0.0)
    cable.mute = set()
    assert port.fault() is not None
    lock, refused = port._lock, []

    class Lock:
        def __enter__(self):
            return lock.__enter__()

        def __exit__(self, *raised):
            lock.__exit__(*raised)
            if port._armed and not refused:
                refused.append(True)
                cable.full = True
                port.word(9)
                cable.full = False

    port._lock = Lock()
    port.turn()
    assert refused == [True] and not port._armed and port.fault() is not None


@pytest.mark.parametrize("cut", ["the link not made again", "answers lost", "closed unheard"])
def test_doses_cut_short_are_in_doubt_whatever_disarmed_the_link(cut):
    """The bridge has taken 15 doses when something else fails first, so this side already holds the
    line for off as the bridge, hearing no heartbeat for 1 s, drops the pulses not started. The log
    still says how many: for the recorder's witness line to decide."""
    cable, port, pump = _armed()
    port.paced(0.9)
    cable.run(0.5)
    pump.deliver(15 * ML)
    assert pump.settle() == (None,)
    if cut == "closed unheard":
        # Its every answer lost, and the kiosk ends: nothing will be heard from it again.
        cable.deaf = {"Heartbeat", "Hello", "Session"}
        assert port.session(False) is not None
    else:
        cable.mute = {"Code"}
        port.word(3)
        _turned_until(port, lambda: port._fault is not None)
        port.fault()
        assert not port._armed and len(cable.pulses) < 15
        if cut == "answers lost":
            cable.deaf = {"Heartbeat"}
        cable.mute = {"Hello"}
        for _ in range(12):
            port.turn()
            cable.run(0.1)
        cable.mute, cable.deaf = set(), set()
        _recovered(port, cable)
    cable.run(1.5)
    (doubt,) = _kinds(port, "in_doubt")
    assert 0 < 15 - len(cable.pulses) <= doubt["doses"] <= 15 - len(cable.pulses) + 2


@pytest.mark.parametrize("cut", ["asleep", "switched off"])
def test_doses_cut_short_are_in_doubt_by_whichever_sign_comes(cut):
    """The computer asleep past the bridge's 1 s, the bridge's own word of it lost; and the bridge
    saying its dose line is off while this side, at fault for a word, already held it for that."""
    cable, port, pump = _armed()
    port.paced(0.9)
    cable.run(0.5)
    pump.deliver(15 * ML)
    assert pump.settle() == (None,)
    if cut == "asleep":
        cable.mute = {""}
        cable.run(1.0)
        port.turn(0.0)
    else:
        cable.mute = {"Code"}
        port.word(3)
        cable.run(0.11)
        port.turn(0.0)
        assert port._fault is not None and not port._armed
        cable.board.armed, cable.board.queued = False, 0
        port._stated(0, 0)
    (doubt,) = _kinds(port, "in_doubt")
    assert 0 < 15 - len(cable.pulses) <= doubt["doses"] <= 15 - len(cable.pulses) + 2


def test_a_silence_is_counted_from_when_the_last_heartbeat_answered_was_sent():
    """Not from when its answer was read, and not from one sent since that nobody answered."""
    cable, port, _ = _armed()
    cable.slow = {"Heartbeat": 0.05}
    _turned_until(port, lambda: len(cable.sent("Heartbeat")) >= 5)
    port.turn(0.06)
    sent = [at for at, message in cable.frames if message["type"] == "Heartbeat"]
    assert port._heard_at == pytest.approx(sent[-1], abs=1e-3)
    cable.mute = {"Heartbeat"}
    _turned_until(port, lambda: len(cable.sent("Heartbeat")) >= 6)
    assert port._heard_at == pytest.approx(sent[-1], abs=1e-3) and port._beat_at > sent[-1] + 0.1


def test_a_session_change_the_thread_never_comes_to_is_a_fault():
    """The port's thread held: the kiosk's open comes back in a bounded time, saying so, and the
    bridge is at fault, so no trial starts on a dose line nobody turned on."""
    cable, port, _ = _armed()
    port._thread = object()
    port._told.wait = lambda seconds: cable.run(seconds)
    assert "did not answer" in port.session(True)
    assert "did not answer" in port.fault() and port.ready(1) is not None


def test_a_dose_is_never_taken_on_the_answer_to_the_one_before_it():
    """**The hand-over of a trial's doses between the two threads.** The port's thread is part way
    through the first dose's answer as the trial loop gives up on it and sends the next trial's dose,
    whose own answer never comes. However the two fall, the first answer settles the first dose
    alone: the second is not known given."""
    cable, port, pump = _armed()
    cable.mute = {"Dose"}
    seq = port._head
    pump.deliver(ML)
    clock, inside, go = port._clock, threading.Event(), threading.Event()

    def held() -> float:
        if threading.current_thread() is reader and not inside.is_set():
            inside.set()
            go.wait(0.3)
        return clock()

    reader = threading.Thread(target=lambda: port._answered(seq & 0xFFFF, 0))
    port._clock = held
    reader.start()
    assert inside.wait(5.0)
    first = pump.settle(wait=False)
    pump.deliver(2 * ML)
    go.set()
    reader.join(5.0)
    assert len(first) == 1
    assert pump.settle() == (f"it did not answer a dose within {bridge.ANSWER_S:g} s",)


def test_a_dose_given_up_on_is_answered_late_and_touches_nothing_after_it():
    """The trial loop stops waiting before the threshold: the dose is not known given, is named in
    the log as unanswered, and its answer is logged late when it comes, the next dose untouched."""
    cable, port, pump = _armed()
    cable.slow = {"Dose": 0.05}
    pump.deliver(ML)
    assert pump.settle(wait=False) == ("its answer was never read",)
    assert port.fault() is not None and not port._armed
    rows = port.notes()
    assert [row["arg"] for row in rows if row["kind"] == "unanswered"] == [1]
    cable.run(0.06)
    port._poll(0.0)
    assert len(_kinds(port, "late")) == 1 and pump.settle(wait=False) == ()


# --- the kiosk on the bridge, through Service.step ---------------------------------------------------


def _bridged(tmp_path, script=None, drinks=None, board=None, opened=True, tasks=None, **block):
    """A service on a simulated cage whose card and pump are the bridge, its kiosk open: ab01, at the
    screen from 5 s, and cd02, each right at every trial."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3),
                                 _cage.Animal("cd02", accuracy=1.0, rt_s=0.3)],
                      script or [_cage.arrive(5.0, "ab01")], drinks or {})
    if tasks is not None:
        cage.tasks = tasks
    cable, port = on_cage(cage, board)
    service = _served(cage, port)
    if opened:
        _step(service, _kiosk_open(kiosk=_block(**block)))
        assert service.kiosk is not None
    return cage, service, cable, port


class _Paced(_Kiosked):
    """**`_Kiosked` with the real pump's refusal lifted** (`Service.real_pump_waits_for`; XC-746):
    these tests keep the bridge's dose path under test, which a kiosk runs once wl-touchtrain's
    protocol 2 is built in. The refusal itself is `tests/test_kiosk_real_pump.py`'s."""

    real_pump_waits_for = None


def _served(cage, port):
    service = _Paced(
        cage, rig=RIG, rig_path=RIG_FILE, subjects=cage.subjects, tasks=cage.tasks,
        allocation=_allocation(), allocation_path=ALLOCATION, root=cage.sessions,
        link=link.Simulated(), wall_clock=cage.clock.wall, display=cage.display,
        sync_box=cage.box, identity=cage.identity, panel=cage.panel, reservoir=cage.reservoir,
        bridge=port.open())
    service.dose_calibration = cage.dose_calibration
    return service


def _until(service, cage, done, seconds: float = 20.0):
    end = cage.clock() + seconds
    while not done():
        assert cage.clock() < end, service.kiosk.paused_for
        _step(service)


def _log(cage, service, name=kiosk.BRIDGE_LOG) -> list[dict]:
    path = cage.sessions / service.kiosk.session_id / "kiosk" / name
    return [json.loads(line) for line in path.read_text().splitlines()]


def _paused(service) -> bool:
    return service.kiosk.paused_for is not None


def test_a_dose_is_sent_only_after_welfare_deliver_charges_it(tmp_path):
    """ab01's right trials pay through `Service.step`. As each `Dose` frame reaches the bridge, its
    volume is already charged to ab01's own `Welfare` and to the session's ledger; the doses sent are
    the doses charged, and the pulses out of the board are those. **A charge refused sends nothing.**"""
    cage, service, cable, port = _bridged(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    own, ledger = lane.session.welfare, service.kiosk.ledger
    seen, write = [], cable.write

    def writing(fd, data):
        sent = len(cable.sent("Dose"))
        took = write(fd, data)
        if len(cable.sent("Dose")) > sent:
            seen.append((cable.doses(), own.commanded, ledger.charged_ml()))
        return took

    cable.write = writing
    _until(service, cage, lambda: len(seen) >= 3)
    for doses, commanded, charged in seen:
        assert commanded == pytest.approx(doses * ML) and charged == pytest.approx(doses * ML)
    _step(service)
    cable.run(0.1)
    charged = _rows(cage, "charged")
    assert sum(row["doses"] for row in charged) == cable.doses() == len(cable.pulses)
    assert not any("pump_raised" in row for row in charged) and _rows(cage, "fault") == []

    sent = cable.doses()
    with pytest.raises(kiosk.Unbound):
        service.kiosk.charge(kiosk.Binding("ab01", "camera", None), "reward_correct")
    assert cable.doses() == sent


@pytest.mark.parametrize("failure", ["a word refused", "a word unanswered", "a word not written",
                                     "a heartbeat unanswered", "heartbeats stopped", "unplugged",
                                     "reset"])
def test_a_failed_or_unacknowledged_write_pauses_the_kiosk(tmp_path, failure):
    """**Each is a fault** (the design §5.4a and §5.6), met with ab01's trials running, through
    `Service.step`. The kiosk pauses with a `fault` row by `System("bridge")` and one warning, in
    words, starting with what stopped; no trial starts while it holds; and, the cause gone, the link
    is made again and trials go on by themselves, with no pump wait, no dose having failed."""
    cage, service, cable, port = _bridged(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _until(service, cage, lambda: len(_starts(lane)) >= 2)
    assert not _paused(service)
    paid = len(_rows(cage, "charged"))

    if failure == "a word refused":
        cable.send({"type": "Nack", "seq": port._head & 0xFFFF, "reason": "BAD_ARG"}, 1e9)
        refuse = cable.board.take

        def refusing(rx, now, tx):
            message, seq = bridge.decode(rx)
            if message["type"] != "Code":
                return refuse(rx, now, tx)
            tx.append({"type": "Nack", "seq": seq, "reason": "BAD_ARG"})
            return False

        cable.board.take = refusing
    elif failure == "a word unanswered":
        cable.mute = {"Code"}
    elif failure == "a word not written":
        cable.full = True
    elif failure == "a heartbeat unanswered":
        cable.mute = {"Heartbeat"}
    elif failure == "heartbeats stopped":
        port.heartbeat = lambda: None
    elif failure == "unplugged":
        cable.unplug()
    else:
        cable.reset()
    _until(service, cage, lambda: _rows(cage, "fault") != [])

    fault = _rows(cage, "fault")[-1]
    assert fault["by"] == {"kind": "system", "name": "bridge"}
    assert (fault["source"], fault["pauses"]) == ("bridge", True)
    assert fault["why"].startswith("The USB bridge failed at ") and "--" not in fault["why"]
    assert len(fault["why"]) <= link.NOTE_LIMIT and "retry_at" not in fault
    assert fault["why"] in [control.said for control in service.controls]
    if failure == "heartbeats stopped":
        assert "dose line" in fault["why"]
        del port.heartbeat
    elif failure != "reset":
        # The bridge answers nothing from here: one that answered all but a word would be tried again
        # at each of its recoveries.
        cable.mute = {"Hello", *cable.mute}
        started = len(_starts(lane))
        for _ in range(60):
            _step(service)
        assert _paused(service) and len(_starts(lane)) <= started + 1
        assert [row for row in service.kiosk._devices() if row.name == "USB bridge"][0].state == "fail"

    if failure == "a word refused":
        cable.board.take = refuse
    cable.mute, cable.full, cable.out = set(), False, False
    started = len(_starts(lane))
    _until(service, cage, lambda: not _paused(service) and len(_starts(lane)) > started + 1)
    assert _rows(cage, "fault_cleared")[-1]["source"] == "bridge"
    assert len(_rows(cage, "charged")) > paid and cable.board.armed
    assert "pump" not in [row["source"] for row in _rows(cage, "fault")]


def test_a_trial_in_flight_ends_fault_unpaid_when_the_bridge_is_unplugged(tmp_path):
    cage, service, cable, port = _bridged(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _until(service, cage, lambda: len(_starts(lane)) >= 1)
    at, paid = cage.clock(), len(_rows(cage, "charged"))
    wait = cage.display.wait

    def waiting():
        if cage.clock() > at + 0.2 and not cable.out:
            cable.unplug()
        return wait()

    cage.display.wait = waiting
    _until(service, cage, lambda: cable.out)
    path = lane.session.directory / "trials.jsonl"
    last = json.loads(path.read_text().splitlines()[-1])
    assert last["outcome"] == "fault" and len(_rows(cage, "charged")) == paid
    assert _paused(service) and service.kiosk.paused_for.startswith("The USB bridge failed")
    # The trial's last words reached no recorder, and the bridge's log says which.
    _step(service)
    assert [row["word"] for row in _log(cage, service) if row["kind"] == "unsent"] != []


@pytest.mark.parametrize("failure", ["refused", "unanswered"])
def test_a_dose_the_bridge_did_not_take_is_charged_never_received_and_waits_the_set_time(
        tmp_path, failure):
    """**The coordinator's ruling 2, through `Service.step`**: ab01's right trial pays, and the bridge
    refuses the dose, or its answer never comes. The trial keeps its outcome. The dose is **charged and
    earned, its `charged` row marked `pump_raised`, and never received water** (WEL-30), in the ledger
    and the record, though with the answer lost the water did run. The bridge is at fault and so is the
    pump: the bridge's clears as its link is made again; the pump's holds for the console's whole wait
    (the PI, 2026-12-12: "Always wait the set time"). Then the next dose is sent and given. The failed
    one is never sent again."""
    cage, service, cable, port = _bridged(tmp_path, drinks={1: "ab01", 2: "ab01"},
                                          pump_retry_s=60.0)
    (lane,) = _lanes(service, cage, "ab01")
    if failure == "refused":
        take = cable.board.take

        def refusing(rx, now, tx):
            message, seq = bridge.decode(rx)
            if message["type"] != "Dose":
                return take(rx, now, tx)
            tx.append({"type": "Nack", "seq": seq, "reason": "QUEUE_FULL"})
            return False

        cable.board.take = refusing
        said = "it refused a dose: its dose queue is full"
    else:
        cable.mute = {"Dose"}
        said = "it did not answer a dose within 0.1 s"
    _until(service, cage, lambda: _paused(service))
    assert cable.sent("Dose") == [{"type": "Dose", "k": 1}]
    assert [row["source"] for row in _rows(cage, "fault")] == ["pump", "bridge"]
    pump, link_fault = _rows(cage, "fault")
    assert said in pump["why"] and said in link_fault["why"]
    assert pump["retry_at"] == pytest.approx(pump["at"] + 60.0)
    trials = (lane.session.directory / "trials.jsonl").read_text().splitlines()
    assert json.loads(trials[-1])["outcome"] == "correct"

    if failure == "refused":
        cable.board.take = take
    cable.mute = set()
    for _ in range(400):
        _step(service)
    assert [row["source"] for row in _rows(cage, "fault_cleared")] == ["bridge"]
    assert _paused(service) and port.fault() is None and cable.board.armed
    assert len(cable.sent("Dose")) == 1

    (charged,) = _rows(cage, "charged")
    assert charged["pump_raised"] is True and charged["ml"] == pytest.approx(ML)
    (attributed,) = _rows(cage, "attributed")
    assert attributed["received_by"] == "ab01"
    day = charged["lab_day"]
    figures = service.kiosk.day_figures("ab01", day)
    assert (figures.received_seen_ml, figures.received_credited_ml) == (0.0, 0.0)
    assert figures.pump_raised_ml == pytest.approx(ML) == figures.earned_ml
    assert len(cable.pulses) == (1 if failure == "unanswered" else 0)
    kinds = [row["kind"] for row in _log(cage, service)]
    assert ("unanswered" if failure == "unanswered" else "refused") in kinds

    started = len(_starts(lane))
    # The last second of the wait, still paused; then it is over.
    _jump(cage, cage.clock() + pump["retry_at"] - cage.clock.wall() - 1.0)
    for _ in range(50):
        _step(service)
    assert _paused(service) and cage.clock.wall() < pump["retry_at"] and cable.board.armed
    _until(service, cage, lambda: len(_rows(cage, "charged")) >= 2)
    assert len(_starts(lane)) > started
    assert "pump_raised" not in _rows(cage, "charged")[1]
    assert len(cable.sent("Dose")) >= 2 and cage.clock.wall() >= pump["retry_at"]


def test_a_manual_press_whose_answer_is_lost_is_refused_as_not_known_given(tmp_path):
    """A press of three doses at the spout, its answer lost: the press answers with a fault, the dose
    is charged, marked `pump_raised`, in nobody's received water, and the kiosk pauses for the wait."""
    cage, service, cable, port = _bridged(tmp_path, drinks={1: "cd02"},
                                          script=[_cage.arrive(5000.0, "ab01")])
    _lanes(service, cage, "ab01", "cd02")
    cable.mute = {"Dose"}
    frame = _step(service, link.ManualReward(by=BY))
    assert any("did not answer a dose" in why for why in _refused(frame))
    cable.mute = set()
    for _ in range(100):
        _step(service)
    (charged,) = _rows(cage, "charged")
    assert charged["pump_raised"] is True and charged["doses"] == 3
    assert len(_rows(cage, "manual_reward")) == 1
    assert service.kiosk.day_figures("cd02", charged["lab_day"]).received_seen_ml == 0.0
    assert service.kiosk._pump_retry_at is not None and _paused(service)
    assert cable.sent("Dose") == [{"type": "Dose", "k": 3}]


def _again(cage, port):
    """`wlx taskd` started again on the same cage, its port let go and opened afresh."""
    port.close()
    cable, port = on_cage(cage)
    service = _served(cage, port)
    _step(service)
    return service, cable, port


def _later(cage, cable, port, seconds: float) -> None:
    """`seconds` pass at once, the link kept as it was: the board and the port's heartbeat with
    the cage's clock."""
    _jump(cage, cage.clock() + seconds)
    cable.now = port._beat_at = port._heard_at = cage.clock()
    cable.board.ticks = cable.board.beat_us = 0


def test_each_dose_the_pump_fails_renews_the_wait_and_a_restart_keeps_the_last(tmp_path):
    """**The PI, 2026-12-12: "Always wait the set time"**, from the last dose that failed. A press
    fails; five minutes into its ten-minute wait, the link long made again, staff press once more and
    that fails too. The second is a `fault` row of its own with its own `retry_at`, a warning of its
    own, and the pause's sentence from then; and `wlx taskd` started again waits for the second's
    time, not the first's."""
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(50_000.0, "ab01")],
                                          pump_retry_s=600.0)
    _lanes(service, cage, "ab01", "cd02")
    for press in range(2):
        cable.mute = {"Dose"}
        assert any("did not answer a dose" in why
                   for why in _refused(_step(service, link.ManualReward(by=BY))))
        cable.mute = set()
        for _ in range(200):
            _step(service)
        assert port.fault() is None and _paused(service)
        if press == 0:
            _later(cage, cable, port, 300.0)
            for _ in range(20):
                _step(service)
            assert port.fault() is None and _paused(service)

    first, second = [row for row in _rows(cage, "fault") if row.get("source") == "pump"]
    assert first["retry_at"] == pytest.approx(first["at"] + 600.0)
    assert second["retry_at"] == pytest.approx(second["at"] + 600.0)
    assert second["retry_at"] > first["retry_at"] + 300.0
    kiosk_ = service.kiosk
    assert kiosk_._pump_retry_at == second["retry_at"] and kiosk_.paused_for == second["why"]
    assert second["why"] != first["why"] and len(second["why"]) <= link.NOTE_LIMIT
    warned = [control.said for control in service.controls if control.kind == "warning"]
    assert warned.count(first["why"]) == warned.count(second["why"]) == 1
    # What the next gap says of the break: one pause, with what it last said.
    assert [entry["why"] for entry in kiosk_._faults if "pump" in entry["why"]] == [second["why"]]

    again, _, _ = _again(cage, port)
    assert again.kiosk._pump_retry_at == second["retry_at"]
    assert again.kiosk.paused_for == second["why"]


def _stopping(cable, port, stopped) -> None:
    """The next wait for a dose's answer is cut by `stopped`, once."""
    wait, settle = cable.wait, port.settle

    def settling(*given, **named):
        def cut(fd, seconds):
            cable.wait = wait
            raise stopped

        if port._given and port.settle is settling:
            port.settle, cable.wait = settle, cut
        return settle(*given, **named)

    port.settle = settling


@pytest.mark.parametrize("stopped", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("given", ["a trial", "a press"])
def test_a_stop_while_a_dose_waits_for_its_answer_never_counts_it_received(tmp_path, given, stopped):
    """Ctrl-C, or an exit, as a trial's dose or a press's three wait for the bridge's answer. It is
    not known given, so it is marked before the stop goes on: its `charged` row has `pump_raised`,
    the bridge's log names it, and `wlx taskd` started again has nobody as having received it
    (WEL-30)."""
    press = given == "a press"
    cage, service, cable, port = _bridged(
        tmp_path, drinks={1: "ab01"}, script=[_cage.arrive(5000.0, "ab01")] if press else None)
    _lanes(service, cage, "ab01", "cd02")
    log = cage.sessions / service.kiosk.session_id / "kiosk" / kiosk.BRIDGE_LOG
    cable.mute = {"Dose"}
    _stopping(cable, port, stopped)
    with pytest.raises(stopped):
        if press:
            service.kiosk.manual_reward(BY)
        for _ in range(3000):
            _step(service)
    service.shutdown()
    (charged,) = _rows(cage, "charged")
    assert charged["pump_raised"] is True and charged["doses"] == (3 if press else 1)
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert [row["sent"] for row in rows if row["kind"] == "unanswered"
            and row["sent"] == "Dose"] == ["Dose"]
    again, _, _ = _again(cage, port)
    for animal in ("ab01", "cd02"):
        figures = again.kiosk.day_figures(animal, charged["lab_day"])
        assert (figures.received_seen_ml, figures.received_credited_ml) == (0.0, 0.0)


@pytest.mark.parametrize("cut", ["a trial's, as it is sent", "a press's, as it is sent",
                                 "a trial's, stopped twice", "a press's, stopped twice"])
def test_a_stop_at_any_point_of_a_dose_never_counts_it_received(tmp_path, cut):
    """Charged, then cut short: as the pump is told, or again while the first stop is being taken
    in. Nothing says the pump took it, so it is marked."""
    press, twice = cut.startswith("a press"), cut.endswith("twice")
    cage, service, cable, port = _bridged(
        tmp_path, script=[_cage.arrive(5000.0, "ab01")] if press else None)
    _lanes(service, cage, "ab01", "cd02")
    pump = service.kiosk.pump

    def stop(*_, **__):
        raise KeyboardInterrupt

    if twice:
        pump.settle = stop
    else:
        pump.deliver = stop
    with pytest.raises(KeyboardInterrupt):
        if press:
            service.kiosk.manual_reward(BY)
        for _ in range(3000):
            _step(service)
    assert service.kiosk.ledger.charged_ml() > 0.0
    service.shutdown()
    (charged,) = _rows(cage, "charged")
    assert charged["pump_raised"] is True


def _pays_twice(tmp_path):
    """The cage's task, its right trial paying twice."""
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    text = (_cage.FIXTURES / _cage.TASK).read_text(encoding="utf-8")
    one = 'Reward("reward_correct")'
    assert text.count(one) == 1
    (tasks / _cage.TASK).write_text(text.replace(one, f"{one}, {one}"), encoding="utf-8")
    return tasks


#: Where a stop can fall on a dose, from the press or the trial that asks for it to its row: the
#: functions it goes through, by file.
_ON_THE_WAY = {
    "kiosk.py": {"reward", "charge", "manual_reward", "keep", "_keep_charged", "_not_given", "_settle",
                 "flush", "_charged"},
    "welfare.py": {"deliver_doses", "give", "charged", "pump_raised"},
    "bridge.py": {"deliver", "dose", "settle"},
}


def _cut_at(passed: list, tracer=None):
    """A tracer that stops the process, once, at the first line on a dose's way not in `passed`,
    handing the interpreter back `tracer`, the one it found (coverage's, in a coverage run)."""
    def trace(frame, event, arg):
        code = frame.f_code
        if code.co_name not in _ON_THE_WAY.get(code.co_filename.rsplit("/", 1)[-1], ()):
            return None
        line = (code.co_name, code.co_filename, frame.f_lineno)
        if event == "line" and line not in passed:
            passed.append(line)
            sys.settrace(tracer)
            raise KeyboardInterrupt
        return trace

    return trace


@pytest.mark.parametrize("answers", [True, False])
@pytest.mark.parametrize("given", ["a trial", "a press"])
def test_a_stop_at_any_line_keeps_the_charge_and_begins_the_pumps_wait(tmp_path, given, answers):
    """A stop at each line a dose goes through, from its asking to its row, one at a time. Whatever
    the line: a dose charged has its `charged` row, sent or not, and a press its `manual_reward` row;
    it is received only if the bridge took it; and where it is not known given, `wlx taskd` started
    again is paused for the pump, its retry wait begun, as after any dose that failed. And where the
    bridge's answers are lost, no dose is ever received."""
    press, passed, seen = given == "a press", [], set()
    # Given back at the end, not dropped: coverage's, in a coverage run, which every in-process test
    # after this one is measured by.
    tracer = sys.gettrace()
    for number in range(400):
        folder = tmp_path / str(number)
        folder.mkdir()
        cage, service, cable, port = _bridged(folder, script=[_cage.arrive(5000.0, "ab01")])
        (lane,) = _lanes(service, cage, "ab01")
        held = service.kiosk
        held.bound = kiosk.Binding("ab01", "camera", None)
        # The trial's size table, as its boundary builds it (the reward structure's Task 6).
        lane.session.table = _table(service, lane)
        before = len(passed)
        if not answers:
            cable.mute = {"Dose"}
        sys.settrace(_cut_at(passed, tracer))
        try:
            if press:
                held.manual_reward(BY)
            else:
                # A trial's reward, and what its end does with it (`Kiosk.turn`).
                try:
                    lane.session.rig.reward("reward_correct")
                finally:
                    held._settle()
                    held._charges.flush(held)
        except (KeyboardInterrupt, bridge.Failed):
            pass
        finally:
            sys.settrace(tracer)
        service.shutdown()
        if len(passed) == before:
            break
        charged = {row["dose"]: row for row in _rows(cage, "charged")}
        assert set(charged) == set(held.ledger._charges), passed[-1]
        assert all(row["earned_by"] == (None if press else "ab01") for row in charged.values())
        if press:
            assert len(_rows(cage, "manual_reward")) == len(charged), passed[-1]
        marked = any(row.get("pump_raised") for row in charged.values())
        assert marked or not charged or cable.doses() == (3 if press else 1)
        if not answers:
            assert marked or not charged, passed[-1]
        elif passed[-1][0] in ("reward", "keep") and charged:
            # Cut after the pump had it and before its row: the bridge's answer says it was taken.
            assert not marked, passed[-1]
        seen.add((bool(charged), marked))
        if marked:
            again, _, _ = _again(cage, port)
            (fault,) = [row for row in _rows(cage, "fault") if row.get("source") == "pump"]
            assert again.kiosk._pump_retry_at == fault["retry_at"] > again.kiosk.wall()
            assert again.kiosk.paused_for == fault["why"] and not again.kiosk.ready()
            assert again.kiosk._charges.holds(1) and not again.kiosk._charges.holds(2)
    else:
        raise AssertionError("a dose's way never ended")
    assert len(passed) > 60
    assert seen == {(False, False), (True, True)} | ({(True, False)} if answers else set())


def test_a_press_the_bridge_refuses_at_once_says_why_in_its_pause(tmp_path):
    """The port doesn't take a press's dose: the pause and its `fault` row give the port's own reason,
    as a refused answer's do."""
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(5000.0, "ab01")])
    _lanes(service, cage, "ab01")
    service.kiosk._words.emit = lambda code: None
    cable.full = True
    with pytest.raises(bridge.Failed) as refused:
        service.kiosk.manual_reward(BY)
    cable.full = False
    _step(service)
    (row,) = [row for row in _rows(cage, "fault") if row["source"] == "pump"]
    assert str(refused.value) in row["why"] and row["why"] == service.kiosk._paused["pump"]
    assert [charged["pump_raised"] for charged in _rows(cage, "charged")] == [True]


def test_a_stop_keeps_the_doses_already_known_taken_as_received(tmp_path):
    """ab01's trial pays twice; the bridge has answered the first as the stop comes: the first is
    received, and the second alone is marked."""
    cage, service, cable, port = _bridged(tmp_path, drinks={1: "ab01", 2: "ab01"},
                                          tasks=_pays_twice(tmp_path))
    _lanes(service, cage, "ab01")
    take, taken = cable.board.take, []

    def second_lost(rx, now, tx):
        if bridge.decode(rx)[0]["type"] == "Dose":
            taken.append(now)
            cable.mute = {"Dose"} if len(taken) == 2 else set()
        return take(rx, now, tx)

    cable.board.take = second_lost
    wait, settle, cut = cable.wait, port.settle, []

    def stopping(fd, seconds):
        cable.wait = wait
        raise KeyboardInterrupt

    def settling(*given, **named):
        if port._given and not cut:
            cable.run(0.01)
            port._poll(0.0)
            cut.extend(dose.state for dose in port._doses[:port._given])
            cable.wait = stopping
        return settle(*given, **named)

    port.settle = settling
    with pytest.raises(KeyboardInterrupt):
        for _ in range(3000):
            _step(service)
    assert cut == [bridge._TAKEN, bridge._WAITING]
    service.shutdown()
    assert [row.get("pump_raised") for row in _rows(cage, "charged")] == [None, True]


def test_a_press_while_the_bridge_is_out_is_refused_before_anything_is_charged(tmp_path):
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(5000.0, "ab01")])
    _lanes(service, cage, "ab01", "cd02")
    cable.unplug()
    _step(service)
    with pytest.raises(kiosk.ManualRefused, match="the USB bridge is at fault.*no reward was given"):
        service.kiosk.manual_reward(BY)
    assert _rows(cage, "charged") == [] and service.kiosk.ledger.charged_ml() == 0.0
    assert service.kiosk._pump_retry_at is None


def test_each_word_is_logged_with_its_monotonic_instant(tmp_path):
    """Every word the bridge strobes is in the kiosk's `words.jsonl`, in order, with `mono`, its send
    instant on the port's monotonic clock, beside its anchored `at`; and each of the bridge's
    sessions' opens is in `bridge.jsonl` with the same two, on the same side of its write (the note
    §7 pairs the scale's samples with the recorder's edges by it)."""
    cage, service, cable, port = _bridged(tmp_path)
    _lanes(service, cage, "ab01")
    # The two lie on one clock on a kiosk, the host's; here the port's is the board's, and the word
    # log is put on it from here.
    before = len(cable.sent("Code"))
    service.kiosk._words._mono_clock = cable.clock
    _until(service, cage, lambda: len(_rows(cage, "charged")) >= 2)
    _step(service)
    cable.run(0.01)
    words = _log(cage, service, codelog.WORDS)
    assert [row["word"] for row in words] == cable.words != []
    sent = [at for at, message in cable.frames if message["type"] == "Code"]
    assert len(words) > before
    assert [row["mono"] for row in words[before:]] == pytest.approx(sent[before:], abs=1e-6)
    assert all(row["at"] > 1e9 for row in words)

    (opened,) = [row for row in _log(cage, service) if row["kind"] == "session" and row["open"]]
    (at,) = [at for at, message in cable.frames if message == {"type": "Session", "open": True}]
    assert opened["mono"] == pytest.approx(at, abs=1e-6)
    assert opened["at"] == pytest.approx(cage.clock.wall_start + at, abs=0.02)
    assert opened["run"] == 1 and opened["answered"] is True and "at_local" in opened
    (hello,) = [row for row in _log(cage, service) if row["kind"] == "opened"]
    assert (hello["serial"], hello["proto"], hello["board_rev"]) == ("TT-0001", 1, 1)


def test_the_scale_stream_is_logged_per_lab_day(tmp_path):
    """The scale runs across local midnight. Every sample is in its own lab day's file, by its
    instant, raw; the two files are one unbroken run of indices; the session log's `scale` rows add
    up to them, by day; and nothing claims grams, no scale calibration being in the snapshot. Then
    samples lost on the wire start a new line and are counted missing."""
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(200_000.0, "ab01")])
    cable.scale = True
    midnight = service.kiosk._day_ends

    def served(until: float) -> None:
        while cage.clock.wall() < until:
            _step(service)

    _jump(cage, midnight - cage.clock.wall() + cage.clock() - 3.0)
    cable.now = port._beat_at = cage.clock()
    cable.board.ticks = 0
    cable.board.beat_us = 0
    served(midnight + 3.0)
    send = cable.send
    cable.send = lambda message, after=0.0: message["type"] == "Scale" or send(message, after)
    served(midnight + 4.0)
    cable.send = send
    served(midnight + 6.0)
    session = service.kiosk.session_id
    _step(service, _end())
    assert service.kiosk is None or service.kiosk.ended

    folder = cage.sessions / session / "kiosk"
    files = sorted(path.name for path in folder.glob("scale-*.jsonl"))
    rows = [json.loads(line) for line in (folder / "session.jsonl").read_text().splitlines()]
    said = [row for row in rows if row["kind"] == "scale"]
    assert len(files) == 2 and sorted({row["file"] for row in said}) == files
    indices, gaps = [], 0
    for name in files:
        chunks = [json.loads(line) for line in (folder / name).read_text().splitlines()]
        for chunk in chunks:
            assert name == f"scale-{chunk['lab_day']}.jsonl"
            assert chunk["lab_day"] == kiosk.lab_day(chunk["at"])
            assert len(chunk["ch0"]) == len(chunk["ch1"]) and set(chunk["ch0"]) == {100}
            assert chunk["opened_mono"] is not None and "grams" not in chunk
            if indices and chunk["first"] != indices[-1] + 1:
                gaps += chunk["first"] - indices[-1] - 1
            indices += range(chunk["first"], chunk["first"] + len(chunk["ch0"]))
        day = [row for row in said if row["file"] == name]
        assert sum(row["samples"] for row in day) == sum(len(chunk["ch0"]) for chunk in chunks)
    assert indices == sorted(set(indices)) and len(indices) > 1000
    assert gaps > 0 and sum(row["missing"] for row in said) == gaps + indices[0]
    assert all(row["lost"] == 0 for row in said)


def test_one_write_of_the_scale_is_split_at_midnight_at_a_gap_and_at_a_new_run(
        tmp_path, monkeypatch):
    """All in one gathering: samples 0 to 99 up to midnight, 100 on after it, 150 to 159 lost, then a
    new run from 0. Each stretch is a line of its own, in its day's file. The second day's write
    fails once: the first day's is not written again, and the second's is kept."""
    now = [0.0]
    port = bridge.Port(PATH, clock=lambda: now[0])
    log = bridge.ScaleLog(tmp_path, port, lambda: 1000.0 + now[0],
                          lambda at: "2027-01-14" if at < 1010.0 else "2027-01-15", 4)
    port.runs = {1: 0.5, 2: 13.0}
    for run, indices, start in ((1, range(200), 9.0), (2, range(60), 13.0)):
        port.run = run
        for index in indices:
            if run == 2 or not 150 <= index < 160:
                now[0] = start + index / 100
                port._sampled((index, 7, 8, 1 if index == 3 else 0))
    append, refused = codelog.append_lines, []

    def once(path, text):
        if path.name == "scale-2027-01-15.jsonl" and not refused:
            refused.append(path)
            raise OSError(errno.ENOSPC, "No space left on device")
        append(path, text)

    monkeypatch.setattr(codelog, "append_lines", once)
    with pytest.raises(OSError):
        log.flush()
    rows = log.flush(final=True)
    lines = {name: [json.loads(line) for line in
                    (tmp_path / f"scale-{name}.jsonl").read_text().splitlines()]
             for name in ("2027-01-14", "2027-01-15")}
    got = {name: [(line["run"], line["first"], len(line["ch0"])) for line in of]
           for name, of in lines.items()}
    assert got == {"2027-01-14": [(1, 0, 100)], "2027-01-15": [(1, 100, 50), (1, 160, 40),
                                                               (2, 0, 60)]}
    assert {line["process"] for of in lines.values() for line in of} == {4}
    assert lines["2027-01-14"][0]["status"] == {"3": 1} and "status" not in lines["2027-01-15"][0]
    assert [line["opened_mono"] for line in lines["2027-01-15"]] == [0.5, 0.5, 13.0]
    assert [(row["lab_day"], row["run"], row["samples"], row["missing"]) for row in rows] == [
        ("2027-01-14", 1, 100, 0), ("2027-01-15", 1, 90, 10), ("2027-01-15", 2, 60, 0)]


def test_a_scale_file_that_cannot_be_written_stops_nothing_and_loses_nothing(tmp_path, monkeypatch):
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(5000.0, "ab01")])
    cable.scale = True
    append = codelog.append_lines

    def refusing(path, text):
        if path.name.startswith("scale-"):
            raise OSError(errno.ENOSPC, "No space left on device")
        append(path, text)

    monkeypatch.setattr(codelog, "append_lines", refusing)
    for _ in range(400):
        _step(service)
    warned = [control.said for control in service.controls if "scale samples" in control.said]
    assert len(warned) == 1 and not _paused(service)
    monkeypatch.setattr(codelog, "append_lines", append)
    for _ in range(200):
        _step(service)
    service.kiosk._flush_bridge(final=True)
    (path,) = (cage.sessions / service.kiosk.session_id / "kiosk").glob("scale-*.jsonl")
    chunks = [json.loads(line) for line in path.read_text().splitlines()]
    assert chunks[0]["first"] == 0
    assert sum(len(chunk["ch0"]) for chunk in chunks) == chunks[-1]["first"] + len(chunks[-1]["ch0"])


def test_the_bridges_session_closes_before_the_boxs_and_a_restart_opens_its_own(tmp_path):
    """The End closes the bridge's session, its dose line off, before the sync box is told (the note
    §5); `wlx taskd` stopping closes it too; and the kiosk resumed opens one afresh."""
    cage, service, cable, port = _bridged(tmp_path)
    _lanes(service, cage, "ab01")
    assert cable.board.armed
    service.shutdown()
    assert not cable.board.session and not cable.board.armed
    port.close()

    cable2, port2 = on_cage(cage)
    again = _served(cage, port2)
    _step(again)
    assert again.kiosk is not None and again.kiosk.held is None and cable2.board.armed
    closing = cage.box.close
    told = []
    cage.box.close = lambda *args, **kw: (told.append(cable2.board.session), closing(*args, **kw))[1]
    _step(again, _end())
    assert told == [False]


def test_the_scales_runs_are_told_apart_across_a_restart(tmp_path):
    """Each process numbers its bridge's sessions from 1, so a run is named by its process too, the
    number the word log and the clock log give it: in the scale's lines, the session log's `scale`
    rows and the bridge's log, which joins a run to the instant its open was sent."""
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(5000.0, "ab01")])
    session = service.kiosk.session_id
    for process in range(2):
        cable.scale = True
        for _ in range(100):
            _step(service)
        service.shutdown()
        if process == 0:
            service, cable, port = _again(cage, port)
    folder = cage.sessions / session / "kiosk"

    def rows(name: str) -> list[dict]:
        return [json.loads(line) for line in (folder / name).read_text().splitlines()]

    runs = {(0, 1), (1, 1)}
    (scale,) = folder.glob("scale-*.jsonl")
    chunks = rows(scale.name)
    assert {(chunk["process"], chunk["run"]) for chunk in chunks} == runs
    assert {(row["process"], row["run"]) for row in rows("session.jsonl")
            if row["kind"] == "scale"} == runs
    opens = {(row["process"], row["run"]): row["mono"] for row in rows(kiosk.BRIDGE_LOG)
             if row["kind"] == "session" and row["open"]}
    assert set(opens) == runs and opens[0, 1] != opens[1, 1]
    assert all(chunk["opened_mono"] == opens[chunk["process"], chunk["run"]] for chunk in chunks)
    assert {row["process"] for row in rows(hostclock.CLOCK)} == {0, 1}


def test_a_kiosk_runs_on_its_bridge_with_the_ports_own_thread(tmp_path):
    """**The whole path with nothing stood in but the board**: `Service.step` on this thread, the
    port's thread and its system calls on the other, over a pseudo-terminal. ab01's trials pay, each
    dose is answered and settled at its trial's end, credited to ab01, and the board gives exactly
    the doses charged. No time is asserted."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3),
                                 _cage.Animal("cd02")], [_cage.arrive(5.0, "ab01")],
                      {dose: "ab01" for dose in range(1, 40)})
    with Live() as live:
        # A threshold no loaded machine reaches: what is tested is the hand-over, not how long.
        port = bridge.Port(live.path, answer_s=10.0)
        service = _served(cage, port)
        # **This host's time passes between passes** (the reward structure's §12): each trial now
        # waits for the pump to finish pouring, timed by the port on this host's clock, so a pass
        # waits a moment of it, as a console's wait would, rather than outrun it on the cage's.
        idle = service.link.idle
        service.link.idle = lambda timeout: (time.sleep(0.001), idle(timeout))[1]
        try:
            _step(service, _kiosk_open(kiosk=_block()))
            assert port._thread.is_alive() and port.fault() is None
            (lane,) = _lanes(service, cage, "ab01")
            end = time.monotonic() + 120.0
            while len(_rows(cage, "charged")) < 4:
                assert time.monotonic() < end, service.kiosk.paused_for
                _step(service)
            _step(service)
            service.shutdown()
        finally:
            port.close()
        charged = _rows(cage, "charged")
        pulses = live.pulses
    assert len(_starts(lane)) >= len(charged) >= 4 and _rows(cage, "fault") == []
    assert not any("pump_raised" in row for row in charged)
    assert pulses == sum(row["doses"] for row in charged)
    attributed = {row["dose"]: row["received_by"] for row in _rows(cage, "attributed")}
    assert {attributed[row["dose"]] for row in charged[:4]} == {"ab01"}


def test_a_lane_whose_bounds_allow_more_than_the_bridge_takes_is_refused(tmp_path):
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(5000.0, "ab01")])
    _bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=16, unit="doses")')
    _bounds(cage, "cd02", '"reward_correct": Ceiling(value=1, maximum=15, unit="doses")')
    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is None
    assert service.kiosk.open_lane("cd02", cage.clock.wall()) is not None
    (refused,) = _rows(cage, "lane_refused")
    assert "allows 16 doses in one reward, and the kiosk's pump takes at most 15 at once" in \
        refused["why"]


def test_no_trial_starts_while_the_pumps_queue_has_no_room_for_its_reward(tmp_path):
    """The pump still giving 15 doses: ab01 at the screen gets no trial whose dose it would drop, the
    kiosk not paused, and trials go on once it has given them all (the reward structure's §12: every
    trial starts with the queue empty), its passes taken at once meanwhile, each paced by the
    display's refresh."""
    cage, service, cable, port = _bridged(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _until(service, cage, lambda: len(_starts(lane)) >= 1)
    started = len(_starts(lane))
    port._drained_at = cable.now + 15 * port._dose_s
    assert service.kiosk.pump.room() == 0
    _step(service)
    assert len(_starts(lane)) == started and not _paused(service) and service.kiosk.ready()
    _until(service, cage, lambda: len(_starts(lane)) > started)
    assert service.kiosk.pump.room() >= 1


def test_no_trial_starts_while_the_pump_has_no_room_for_all_it_could_pay(tmp_path):
    """ab01's trial can pay twice, eight doses each time it is told to, so sixteen: more than the
    pump's queue of 15 holds. It starts only once the pump has given every dose before it, and staff
    are told so once. At seven doses a reward it would need room for fourteen, not seven; since the
    reward structure's §12 every trial waits for the pump to finish whatever room it has, so one
    dose still pouring holds it either way."""
    cage, service, cable, port = _bridged(tmp_path, tasks=_pays_twice(tmp_path),
                                          script=[_cage.arrive(5000.0, "ab01")])
    _bounds(cage, "ab01", '"reward_correct": Ceiling(value=7, maximum=8, unit="doses")')
    (lane,) = _lanes(service, cage, "ab01")
    room = service.kiosk._room

    def giving(doses: int) -> None:
        port._drained_at = cable.now + doses * port._dose_s

    for left, starts in ((2, False), (1, False), (0, True)):
        giving(left)
        assert port.room() == 15 - left and room("ab01") is starts, left
    assert not [said for said in _warned(service) if "ab01" in said and "pump" in said]
    lane.session.welfare.bounds.set("reward_correct", 8, BY)
    for left, starts in ((1, False), (0, True), (0, True)):
        giving(left)
        assert room("ab01") is starts, left
    (said,) = [said for said in _warned(service) if "ab01" in said and "pump" in said]
    assert "16 doses in one trial" in said and len(said) <= link.NOTE_LIMIT


def _pays_on_entry(tmp_path):
    """The cage's task, its right trial paying as it enters a state of its own, half a tenth of a
    second before it ends."""
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    text = (_cage.FIXTURES / _cage.TASK).read_text(encoding="utf-8")
    for was, now in (
            ('On(Touched("target"), Outcome.CORRECT, do=[Reward("reward_correct")]),',
             'On(Touched("target"), "paid"),'),
            ('        State(\n            "go",',
             '        State("paid", enter=[Reward("reward_correct")],\n'
             '              go=[On(After(0.05), Outcome.CORRECT)]),\n'
             '        State(\n            "go",'),
            ("to=(Outcome.CORRECT, Outcome.WRONG_TARGET)", 'to=("paid", Outcome.WRONG_TARGET)')):
        assert text.count(was) == 1, was
        text = text.replace(was, now)
    (tasks / _cage.TASK).write_text(text, encoding="utf-8")
    return tasks


def test_a_reward_paid_on_entering_a_state_waits_for_the_pumps_room_too(tmp_path):
    """ab01's right trial pays as it enters a state, not on a transition. With the pump still giving
    what it was sent no trial starts until it has given it all (the reward structure's §12), and
    every dose charged is taken."""
    cage, service, cable, port = _bridged(tmp_path, tasks=_pays_on_entry(tmp_path))
    (lane,) = _lanes(service, cage, "ab01")
    _until(service, cage, lambda: len(_rows(cage, "charged")) >= 1)
    turn, rooms = service.kiosk.turn, []
    service.kiosk.turn = lambda *given: rooms.append(port.room()) or turn(*given)
    # A full queue, longer than a trial takes, so a trial started at once would be refused its dose.
    port._dose_s = 1.0
    port._drained_at = cable.now + 15 * 1.0
    _until(service, cage, lambda: len(_rows(cage, "charged")) >= 3, seconds=60.0)
    assert rooms and set(rooms) == {15}
    assert not _paused(service) and not any(
        row.get("pump_raised") for row in _rows(cage, "charged"))


@pytest.mark.parametrize("was, now, room, starts", [(1, 3, 1, False), (1, 3, 3, False),
                                                    (3, 1, 1, False), (1, 3, 15, True),
                                                    (3, 1, 15, True)])
def test_the_room_is_asked_for_at_the_reward_the_next_trial_pays(tmp_path, was, now, room, starts):
    """ab01's reward changed from the console applies as its next trial begins, so that trial's room
    is asked for at the new value. Since the reward structure's §12 no trial starts while the pump
    is still giving anything, whatever room it has, so a trial starts only once it has given every
    dose, and pays the new value. No dose is refused."""
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(5.0, "ab01")])
    _bounds(cage, "ab01", f'"reward_correct": Ceiling(value={was}, maximum=4, unit="doses")')
    (lane,) = _lanes(service, cage, "ab01")
    _until(service, cage, lambda: len(_rows(cage, "charged")) >= 1)
    service.kiosk.route(link.ToLane("ab01", link.SetParameter("reward_correct", now, BY)))
    started = len(_starts(lane))
    port._dose_s = 100.0
    port._drained_at = cable.now + (15 - room) * 100.0 - 1.0
    assert port.room() == room and service.kiosk._room("ab01") is starts
    for _ in range(3):
        _step(service)
    assert (len(_starts(lane)) > started) is starts and not _paused(service)
    if not starts:
        port._drained_at = cable.now
        _until(service, cage, lambda: len(_starts(lane)) > started)
    _until(service, cage, lambda: _rows(cage, "charged")[-1]["doses"] == now)
    assert not any(row.get("pump_raised") for row in _rows(cage, "charged"))


def test_a_task_setting_named_as_a_reward_changes_no_room(tmp_path, monkeypatch):
    """What is staged under a reward's name counts only where it is the reward's own value: a task's
    setting may have the same name, and a hand-back of one is staged as words."""
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(5000.0, "ab01")])
    (lane,) = _lanes(service, cage, "ab01")
    row = ("reward_correct", 2.0, "its draw", BY, False, "hand_back", (), True, "", None, ())
    monkeypatch.setattr(type(lane.session), "staged", property(lambda session: (row,)))
    assert service.kiosk._pays("ab01") == 1


def _warned(service) -> list[str]:
    return [control.said for control in service.controls if control.kind == "warning"]


def test_the_most_a_trial_can_pay_is_its_dearest_way_through():
    """Counted over the trial's states: the dearest way through it, not the sum of every reward it
    names nor the largest alone; a loop that pays nothing adds nothing; and a loop that pays has no
    most."""
    def edge(to, *refs, after=1.0):
        return On(After(after), to, do=[Reward(ref) for ref in refs])

    doses = {"reward_correct": 3, "jackpot": 8, "small": 1}
    ends = Outcome.CORRECT

    def most(*states, **enter):
        return kiosk._most_paid(Trial(start="a", states=[
            State(name, enter=[Reward(ref) for ref in enter.get(name, ())], go=go)
            for name, go in states]), doses)

    assert most(("a", [edge(ends)])) == 0
    assert most(("a", [edge(ends, "reward_correct"), edge(ends, "jackpot")])) == 8
    assert most(("a", [edge("b", "reward_correct")]),
                ("b", [edge(ends, "small", "small"), edge(ends)])) == 5
    assert most(("a", [edge("b"), edge(ends)]), ("b", [edge("a"), edge(ends, "jackpot")])) == 8
    assert most(("a", [edge("b")]), ("b", [edge("a", "small"), edge(ends)])) == float("inf")
    # Paid on entering a state, the start among them, as on a transition; and a loop through a state
    # that pays on entry has no most.
    assert most(("a", [edge(ends)]), a=["jackpot"]) == 8
    assert most(("a", [edge("b", "small"), edge(ends, "reward_correct")]), ("b", [edge(ends)]),
                b=["reward_correct"]) == 4
    assert most(("a", [edge("b")]), ("b", [edge("a"), edge(ends)]), b=["small"]) == float("inf")
    assert most(("a", [edge("b")]), ("b", [edge("a"), edge(ends)]), a=["small"]) == float("inf")
    # A state no trial reaches pays nobody.
    assert most(("a", [edge(ends)]), ("z", [edge(ends, "jackpot")])) == 0
    # A reward in mL, or in no bounds, is none of the pump's doses.
    assert most(("a", [edge(ends, "elsewhere")])) == 0


def test_the_pumps_witness_line_pauses_the_kiosk_while_it_is_wrong(tmp_path):
    """wl-juicer's witness stuck high in a session (off, being flushed, or jammed): the pump's own
    reading, so the kiosk pauses for the pump, with no wait, and goes on when it clears."""
    cage, service, cable, port = _bridged(tmp_path)
    _lanes(service, cage, "ab01")
    cable.board.witness_high = True
    _until(service, cage, lambda: _paused(service))
    (fault,) = _rows(cage, "fault")
    assert fault["source"] == "pump" and "witness line" in fault["why"] and "retry_at" not in fault
    cable.board.witness_high = False
    _until(service, cage, lambda: not _paused(service))
    assert port.fault() is None


def test_the_kiosks_settings_pace_the_bridges_heartbeat(tmp_path):
    """`kiosk.Settings.heartbeat_s` and its timeout are the port's, from the kiosk's open."""
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(5000.0, "ab01")])
    port.session(False)
    service.kiosk.settings = dataclasses.replace(service.kiosk.settings, heartbeat_s=0.1,
                                                 heartbeat_timeout_s=0.6)
    service.kiosk.bridged(port)
    assert (port.heartbeat_s, port.timeout_s) == (0.1, 0.6)
    start, before = cable.now, len(cable.sent("Heartbeat"))
    while cable.now < start + 2.0:
        _step(service)
    assert len(cable.sent("Heartbeat")) - before == pytest.approx(20, abs=2)


@pytest.mark.parametrize("when", ["open", "closed", "stopped"])
def test_a_bridge_that_does_not_take_the_sessions_open_or_close_is_said(tmp_path, when):
    """The bridge answers no `Session` frame. As the kiosk opens, staff are told its dose line is
    off, and no trial starts; as it ends, or `wlx taskd` stops, they are told its dose line turns
    itself off, and the session log holds it in a `fault` row by the bridge that pauses nothing."""
    cage, service, cable, port = _bridged(tmp_path, opened=False)
    if when == "open":
        cable.mute = {"Session", "Hello"}
    _step(service, _kiosk_open(kiosk=_block()))
    session = service.kiosk.session_id
    if when == "open":
        said = [said for said in _warned(service) if "did not take the session's opening" in said]
        for _ in range(50):
            _step(service)
        assert _paused(service) and not cable.board.armed
        assert "dose line is off" in said[0]
    else:
        cable.mute = {"Session", "Hello"}
        if when == "closed":
            _step(service, _end())
        else:
            service.shutdown()
        said = [said for said in _warned(service) if "did not take the session's close" in said]
        rows = _rows(cage, "fault")
        assert [(row["by"]["name"], row["source"], row["why"]) for row in rows] == [
            ("bridge", "bridge", said[0])] and "pauses" not in rows[0]
        assert "turns itself off" in said[0]
    assert len(said) == 1 and session in said[0] and len(said[0]) <= link.NOTE_LIMIT


def _recorded(cage, days_ago: int, **fields) -> str:
    """The cage's calibration record as measured `days_ago` days before its today on the rig's
    calendar (`date.fromtimestamp`), with `fields` changed; its date."""
    record = json.loads(cage.dose_calibration.read_text())
    today = date.fromtimestamp(cage.clock.wall())
    record.update(fields, measured_on=(today - timedelta(days=days_ago)).isoformat())
    cage.dose_calibration.write_text(json.dumps(record))
    return record["measured_on"]


def _standing(service) -> list[tuple[str, str]]:
    """The warnings the kiosk page shows as the kiosk's own, in force now."""
    frame = service.kiosk.frame()
    return [(row.code, row.detail) for row in frame.warnings if row.animal == link.KIOSK_ITSELF]


def _two(tmp_path, days_ago: int, **fields):
    """A bridged kiosk of ab01, at the screen from 5 s, and cd02, each right at every trial, opened
    on a record measured `days_ago` days before; with the record's date."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3),
                                 _cage.Animal("cd02", accuracy=1.0, rt_s=0.3)],
                      [_cage.arrive(5.0, "ab01")])
    measured = _recorded(cage, days_ago, **fields)
    cable, port = on_cage(cage)
    service = _served(cage, port)
    _step(service, _kiosk_open(kiosk=_block()))
    return cage, service, cable, port, measured


def test_an_old_calibration_record_warns_and_every_lane_opens(tmp_path):
    """The PI's rule for the display's calibration, the pump's too: 31 days old, the record warns and
    shuts nothing, since a lane kept shut could cost an animal its water. Nobody acknowledged it and
    both lanes open; the page's warnings say how old it is, why that matters and what to do; ab01
    is paid. At 30 days it says nothing."""
    cage, service, cable, port, measured = _two(tmp_path, 31)
    _lanes(service, cage, "ab01", "cd02")
    assert _rows(cage, "lane_refused") == []
    ((code, said),) = _standing(service)
    assert code == "pump calibration age"
    assert f"The pump's calibration record is 31 days old (measured on {measured})" in said
    assert "A pump's tube gives less as it wears" in said
    assert "Measure the pump's dose again" in said and "with the new record" in said
    assert "--" not in said and len(said) <= link.NOTE_LIMIT
    _until(service, cage, lambda: _rows(cage, "charged"))

    ordinary = _two(tmp_path / "ordinary", 30)
    assert _standing(ordinary[1]) == []


def test_the_records_age_is_counted_on_this_computers_calendar(tmp_path, monkeypatch):
    """As the display calibration's (`service.Service._today`), never on the lab day doses are kept
    by: where it is already the next day, a record 30 days old on the lab's calendar is 31 here."""
    cage, service, *_ = _two(tmp_path, 30)
    wall = cage.clock.wall()
    with monkeypatch.context() as zoned:
        zoned.setenv("TZ", "Pacific/Kiritimati")
        time.tzset()
        try:
            here = date.fromtimestamp(wall)
            assert here.isoformat() > welfare.lab_day(wall)
            service.kiosk.calibration = dataclasses.replace(
                service.kiosk.calibration, measured_on=(here - timedelta(days=31)).isoformat())
            service.kiosk.page_changed()
            ((_, said),) = _standing(service)
        finally:
            zoned.undo()
            time.tzset()
    assert "is 31 days old" in said


def test_the_kiosks_own_warning_comes_first_and_a_kiosk_with_no_record_has_none(tmp_path):
    """The page's list is cut at its limit, and what is cut is never the kiosk's own; and with no
    record the page is still built, with nothing said of one."""
    cage, service, *_ = _two(tmp_path, 31)
    opened = service.kiosk
    opened._lane_warnings = lambda: tuple(
        link.KioskWarning("ab01", f"code {at}", "said") for at in range(link.KIOSK_LIST_LIMIT))
    opened.page_changed()
    shown = opened.frame().warnings
    assert len(shown) == link.KIOSK_LIST_LIMIT and shown[0].animal == link.KIOSK_ITSELF
    assert link.KIOSK_ITSELF not in {row.animal for row in shown[1:]}
    opened.calibration = None
    opened.page_changed()
    assert _standing(service) == []


def test_a_record_passing_thirty_days_in_a_session_warns_then_and_a_newer_one_clears_it(tmp_path):
    """The record is 30 days old as the kiosk opens and 31 the next day, the same session still open:
    the warning comes by itself, once on the page however long it stands, and no lane is touched. The
    next kiosk session opens on a newer record, and the warning is gone with the old one."""
    cage, service, cable, port, _ = _two(tmp_path, 30)
    lanes = _lanes(service, cage, "ab01", "cd02")
    _step(service)
    assert _standing(service) == []
    for days in (31, 32):
        _later(cage, cable, port, 86_400.0)
        for _ in range(3):
            _step(service)
        ((code, said),) = _standing(service)
        assert code == "pump calibration age" and f"is {days} days old" in said
    assert [service.kiosk.lanes[lane.animal] for lane in lanes] == list(lanes)
    _step(service, _end())
    assert service.kiosk is None
    _recorded(cage, 0)
    _step(service, _kiosk_open(kiosk=_block()))
    assert service.kiosk is not None and _standing(service) == []


def test_a_lane_resumes_whatever_the_date_of_the_record_its_session_was_running_on(tmp_path):
    """**A resumed lane is never shut by its own session's record's date**, judged as the kiosk opened.
    Measured today, then a restart finds the clock set back two days: ab01's lane resumes, nothing is
    refused, and the page says this computer's clock may be wrong. cd02, whose lane had not opened, is
    asked the date as on any open. The clock put right, the warning goes by itself."""
    cage, service, cable, port, measured = _two(tmp_path, 0)
    _lanes(service, cage, "ab01")
    service.shutdown()
    cage.clock.wall_start -= 2 * 86_400.0
    service, cable, port = _again(cage, port)
    _lanes(service, cage, "ab01")
    assert _rows(cage, "lane_refused") == []
    ((code, said),) = _standing(service)
    assert code == "pump calibration age"
    assert f"dated {measured}" in said and "this computer's clock may be wrong" in said
    assert "--" not in said and len(said) <= link.NOTE_LIMIT
    assert service.kiosk.open_lane("cd02", cage.clock.wall()) is None
    (refused,) = _rows(cage, "lane_refused")
    assert refused["animal"] == "cd02" and "dated after today" in refused["why"]
    cage.clock.wall_start += 2 * 86_400.0
    _step(service)
    assert _standing(service) == []


def test_a_lane_resumes_on_a_record_that_passed_thirty_days_while_the_program_was_down(tmp_path):
    """30 days old at the stop and 31 at the restart: the lane resumes, and the page warns."""
    cage, service, cable, port, _ = _two(tmp_path, 30)
    _lanes(service, cage, "ab01")
    assert _standing(service) == []
    service.shutdown()
    cage.clock.wall_start += 86_400.0
    service, cable, port = _again(cage, port)
    _lanes(service, cage, "ab01", "cd02")
    assert _rows(cage, "lane_refused") == []
    ((code, said),) = _standing(service)
    assert code == "pump calibration age" and "is 31 days old" in said


def test_a_lane_is_not_opened_on_an_odd_calibration_record_nobody_acknowledged(tmp_path):
    """The session's record gives 120 µL a turn. Both animals' assignments were approved naming the
    pump's calibration, which says nothing of what is odd in a record, so neither gets a lane until a
    person is asked: ab01's refusal names what is odd. cd02's is approved again with that name, and
    cd02 works, the record's oddity in what its run was started accepting."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01"), _cage.Animal("cd02")],
                      [_cage.arrive(5000.0, "ab01")])
    measured = _recorded(cage, 4, ul_per_revolution=120.0)
    assert "pump calibration" in _cage.ACKNOWLEDGED
    _, port = on_cage(cage)
    service = _served(cage, port)
    _step(service, _kiosk_open(kiosk=_block()))
    name = f"pump calibration of {measured} at 120 µL a turn: odd volume"
    for animal in ("ab01", "cd02"):
        assert service.kiosk.open_lane(animal, cage.clock.wall()) is None
    for refused in _rows(cage, "lane_refused"):
        assert name in refused["why"]
    assignment.approve(cage.subjects, "cd02", [*_cage.ACKNOWLEDGED, name], _cage.STAFF,
                       clock=cage.clock.wall)
    (lane,) = _lanes(service, cage, "cd02")
    run = json.loads((lane.session.directory / "runs.jsonl").read_text().splitlines()[0])
    assert "one turn of the pump gives 120 µL" in json.dumps(run, ensure_ascii=False)


def test_a_held_kiosk_arms_no_dose_line(tmp_path):
    """A kiosk restarted held gives no reward, so its bridge's session stays closed."""
    cage, service, cable, port = _bridged(tmp_path, script=[_cage.arrive(5000.0, "ab01")])
    port.session(False)
    service.kiosk.held = "its calibration record cannot be read"
    service.kiosk.bridged(port)
    assert not cable.board.session and not cable.board.armed
    with pytest.raises(bridge.Failed):
        service.kiosk.pump.pump.deliver(ML)


def test_a_kiosk_computers_service_opens_no_rig_session(tmp_path):
    cage, service, cable, port = _bridged(tmp_path, opened=False)
    frame = _step(service, _open())
    assert any("it opens kiosk sessions alone" in why for why in _refused(frame))
    assert service.session is None and cable.sent("Session") == [{"type": "Session", "open": False}]


def test_a_service_takes_the_bridge_as_its_card_and_its_pump_or_not_at_all(tmp_path):
    cage, service, cable, port = _bridged(tmp_path)
    assert isinstance(service.kiosk.card, bridge.Card)
    assert isinstance(service.kiosk.pump.pump, bridge.Pump)
    given = dict(rig=RIG, rig_path=RIG_FILE, subjects=cage.subjects, tasks=cage.tasks,
                 allocation=_allocation(), allocation_path=ALLOCATION, root=cage.root / "other",
                 link=link.Simulated(), bridge=port)
    for beside, said in (({}, "no camera or no touch panel"),
                         ({"identity": cage.identity, "panel": cage.panel,
                           "pump": lambda: cage.pump}, "given another beside it"),
                         ({"demo_service": True, "sync_box": syncbox.Absent()}, "demo service")):
        with pytest.raises(SystemExit, match=said):
            services.Service(**given, **beside)


# --- wlx taskd --------------------------------------------------------------------------------------


def _taskd(tmp_path, *given) -> list[str]:
    for name in ("subjects", "root"):
        (tmp_path / name).mkdir(exist_ok=True)
    return ["taskd", "--kiosk", "--rig", str(RIG_FILE), "--subjects", str(tmp_path / "subjects"),
            "--root", str(tmp_path / "root"), "--tasks", "tests/fixtures", "--allocation",
            str(ALLOCATION), "--link", "tcp://127.0.0.1:*,tcp://127.0.0.1:*", *map(str, given)]


def test_wlx_taskd_refuses_a_bridge_that_is_missing_or_of_an_unknown_version(tmp_path):
    """Refused in one sentence, before the rig is loaded or anything is made."""
    with pytest.raises(SystemExit) as refused:
        cli.main(_taskd(tmp_path, "--bridge", tmp_path / "no-such-port"))
    said = str(refused.value)
    assert said.startswith("refused: the kiosk's USB bridge at ") and "it is not there" in said
    assert str(tmp_path / "no-such-port") in said

    with Live(Board(proto=2)) as live, pytest.raises(SystemExit) as refused:
        cli.main(_taskd(tmp_path, "--bridge", live.path, "--bridge-answer-timeout", 5))
    said = str(refused.value)
    assert "speaks protocol version 2, and wl-xcon knows 1" in said
    assert list((tmp_path / "root").iterdir()) == []


@pytest.mark.parametrize("given, said", [
    (("--bridge-answer-timeout", "0.2"), "no --bridge is named"),
    (("--bridge", "/dev/x", "--bridge-answer-timeout", "0"), "not a number of seconds above 0"),
    (("--bridge", "/dev/x", "--bridge-answer-timeout", "nan"), "not a number of seconds above 0"),
])
def test_the_bridges_flags_are_refused_where_they_make_no_sense(tmp_path, given, said):
    with pytest.raises(SystemExit, match=said):
        cli.main(_taskd(tmp_path, *given))
    beside = [arg for arg in _taskd(tmp_path, "--bridge", "/dev/x") if arg != "--kiosk"]
    with pytest.raises(SystemExit, match="beside --kiosk alone"):
        cli.main(beside)


def test_wlx_taskd_asks_its_bridge_then_is_refused_for_its_camera(tmp_path, capsys):
    """Today's whole path: the bridge answers, its board said with the threshold labeled unmeasured,
    and the kiosk is refused for the camera it waits for, the port let go."""
    with Live() as live:
        with pytest.raises(SystemExit, match="is not built yet: it waits for its camera"):
            cli.main(_taskd(tmp_path, "--bridge", live.path, "--bridge-answer-timeout", 5))
        said = capsys.readouterr().out
        assert "USB bridge at" in said and "protocol 1" in said and "unmeasured" not in said
        assert "bridge" not in {thread.name for thread in threading.enumerate()}
        bridge.Port(live.path, answer_s=5.0).open().close()


def test_wlx_taskd_serves_a_kiosk_on_its_bridge_once_it_is_given_a_camera(tmp_path, monkeypatch):
    """**The consumer, from its flags** (`Service.bridge`): given a camera and a panel, as it will be
    once one is built (`service._kiosk_devices`), `wlx taskd --kiosk --bridge PATH` serves with the
    bridge as its kiosk's card and pump, its heartbeat running, and lets the port go as it stops."""
    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal("ab01")], [])
    monkeypatch.setattr(services, "_kiosk_devices",
                        lambda args: {"identity": cage.identity, "panel": cage.panel})
    served = []

    def serve(self, until):
        served.append(self)
        assert self.bridge.fault() is None
        assert isinstance(self._card(), bridge.Card) and isinstance(self._pump(), bridge.Pump)
        assert self.bridge.wall == self.wall_now
        raise KeyboardInterrupt

    monkeypatch.setattr(services.Service, "serve", serve)
    with Live() as live:
        assert cli.main(_taskd(tmp_path, "--bridge", live.path, "--bridge-answer-timeout", 5)) == 130
        assert len(served) == 1
        assert "bridge" not in {thread.name for thread in threading.enumerate()}
        with pytest.raises(SystemExit, match="simulated"):
            cli.main(_taskd(tmp_path, "--bridge", live.path, "--bridge-answer-timeout", 5,
                            "--sync-box", "simulated"))
    with pytest.raises(SystemExit, match="names no USB bridge"):
        cli.main(_taskd(tmp_path))


def test_every_answer_still_awaited_when_the_port_goes_is_lost_with_it_and_says_why():
    """**`_lost_all`**: a dose sent and not yet answered as the cable comes out is settled lost, with
    the reason the port was lost -- not left waiting to be called unread at the next settle -- and
    its frame is logged as unanswered, so it is never counted as water given."""
    cable, port, pump = _armed()
    cable.mute = {"Dose"}
    pump.deliver(ML)
    cable.unplug()
    for _ in range(5):
        port.turn(0.0)
        cable.run(0.01)

    (said,) = pump.settle(wait=False)

    assert said is not None and "never read" not in said, said
    assert port.fault() is not None
    assert [row["sent"] for row in _kinds(port, "unanswered")] == ["Dose"]
    assert port._tail == port._head, "no answer is still awaited"


def test_a_system_reads_a_boards_serial_from_the_usb_device_above_its_node(tmp_path, monkeypatch):
    """**`System.serial`**: the node's `device` link in sysfs leads to the USB interface, and its
    parent holds `serial`; the text is stripped. Where there is no such file, or it is empty or not
    ASCII, there is none to read: `None`."""
    real = Path
    tty = tmp_path / "sys" / "class" / "tty"
    usb = tmp_path / "usb" / "1-1"
    (usb / "1-1:1.0").mkdir(parents=True)
    (tty / "ttyACM7").mkdir(parents=True)
    (tty / "ttyACM7" / "device").symlink_to(usb / "1-1:1.0")
    (tty / "ttyACM8").mkdir(parents=True)
    (tty / "ttyACM8" / "device").symlink_to(usb / "1-1:1.0")
    node = tmp_path / "dev" / "ttyACM7"
    node.parent.mkdir()
    node.touch()

    def sysfs(*parts):
        made = real(*parts)
        return real(tmp_path, *made.parts[1:]) if str(made).startswith("/sys/") else made

    monkeypatch.setattr(bridge, "Path", sysfs)
    system = bridge.System()
    assert system.serial(node) is None, "no serial file"
    (usb / "serial").write_text("TT-0007\n", encoding="ascii")
    assert system.serial(node) == "TT-0007"
    (usb / "serial").write_text("\n", encoding="ascii")
    assert system.serial(node) is None, "an empty serial is none"
    (usb / "serial").write_bytes(b"\xff\xfe")
    assert system.serial(node) is None, "a serial that is not ASCII is none"
    assert system.serial(tmp_path / "dev" / "ttyACM9") is None, "no node in sysfs"
