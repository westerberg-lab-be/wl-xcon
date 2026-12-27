"""**wl-xgaze's live samples, read** (`xgazelive`; XC-971), held to its own examples
(`tests/fixtures/xgaze-live-v1`, copied byte for byte from its `tests/golden/live-v1` at `f3cba6b`, the same at `2419076`), and
the way of an eye's `pulse_mark` to the trial's line."""

from __future__ import annotations

import json
import math
import socket
import struct
import time
from pathlib import Path

import pytest

from wl_xcon import eye, xgazelive
from wl_xcon.xgazelive import BadMessage, LiveSource, read, use_of

GOLDEN = Path(__file__).parent / "fixtures" / "xgaze-live-v1"
NAMES = sorted(path.stem for path in GOLDEN.glob("*.bin"))


def golden(name):
    return (GOLDEN / f"{name}.bin").read_bytes(), json.loads((GOLDEN / f"{name}.json").read_text())


def near(one, other):
    return all(a == pytest.approx(b, abs=1e-3) for a, b in zip(one, other))


@pytest.mark.parametrize("name", NAMES)
def test_every_one_of_their_examples_reads_as_its_words_say(name):
    payload, said = golden(name)
    found = read(payload)
    assert [one.pulse for one in found] == [one["pulse"] for one in said["samples"]] and found
    for one, sample in zip(found, said["samples"]):
        assert one.run == said["run"]
        for index, which in enumerate(("left", "right")):
            got, theirs = getattr(one, which), sample[which]
            use = use_of(sample["flags"], theirs.get("pulse_mark", 0))
            assert got.valid == (theirs["fine_mark"] == 0 and use != "no"), (name, which)
            assert one.doubted[index] == (got.valid and use == "mark")
            assert got.why in eye.WHY and bool(got.why) != got.valid
            assert got.said_by == ("tracker" if theirs["said_by"] == 1 else "inferred")
            if got.valid:
                assert near(got.dpi(), theirs["fine"]) and near(got.p1, theirs["p1"])


def test_their_examples_have_every_word_of_the_mark():
    assert len(NAMES) >= 11
    assert read(golden("pulse_in_doubt_left")[0])[0].doubted == (True, False)
    assert read(golden("pulse_certain_both")[0])[0].doubted == (False, False)
    assert not read(golden("clock_unknown")[0])[0].left.valid, "bit 1 off and no mark: not used"
    (one,) = read(golden("pulse_in_doubt_beside_no_image")[0])
    assert sorted((one.left.why, one.right.why)) == ["", "missing"] and sum(one.doubted) == 1


@pytest.mark.parametrize("flags, mark, use", [
    (2, 0, "use"), (3, 1, "use"), (2, 2, "use"), (0, 1, "use"), (0, 2, "mark"), (1, 2, "mark"),
    (0, 0, "no"), (4, 0, "no"), (0, 3, "no"), (0, 255, "no")])
def test_the_mark_is_read_by_their_table(flags, mark, use):
    assert use_of(flags, mark) == use


def changed(payload, at, form, value):
    raw = bytearray(payload)
    struct.pack_into(form, raw, at, value)
    return bytes(raw)


@pytest.mark.parametrize("at, form, value", [
    (0, "<B", 0), (4, "<H", 2), (6, "<B", 0), (6, "<B", 2), (6, "<B", 6), (7, "<B", 3), (48 + 22, "<B", 3),
    (72, "<B", 8), (72, "<B", 3), (73, "<B", 1), (74, "<B", 0), (75, "<B", 0), (76, "<f", math.nan),
    (76, "<f", math.inf), (92, "<f", 1.5), (92, "<f", -0.1), (116, "<f", math.inf)])
def test_a_message_that_is_not_whole_is_refused_whole(at, form, value):
    payload = golden("one_good")[0]
    read(payload)
    with pytest.raises(BadMessage):
        read(changed(payload, at, form, value))


def test_a_cut_message_and_one_out_of_order_are_refused():
    payload = golden("five_good")[0]
    for cut in (payload[:-1], payload + b"\0", payload[:20], b""):
        with pytest.raises(BadMessage):
            read(cut)
    first, second = payload[48:184], payload[184:320]
    with pytest.raises(BadMessage):
        read(payload[:48] + second + first + payload[320:])


class Sender:
    """The tracker's side of the wire: `pulse_in_doubt_left`, or `pulse_certain_both`, under any number."""

    def __init__(self, port):
        self.port, self.socket = port, socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send(self, pulse, doubted=False, run=7):
        payload = golden("pulse_in_doubt_left" if doubted else "pulse_certain_both")[0]
        payload = changed(changed(payload, 48, "<Q", pulse), 20, "<I", run)
        self.socket.sendto(payload, ("127.0.0.1", self.port))


@pytest.fixture
def wire():
    source = LiveSource(0)
    yield source, Sender(source.port)
    source.close()


def test_a_poll_gives_the_newest_and_counts_the_doubt_of_those_it_passed_over(wire):
    source, sender = wire
    for pulse in range(5):
        sender.send(100 + pulse, doubted=pulse == 2)
    sample = source.poll(1.5)
    assert sample.at == 1.5 and sample.left.frame == 104 and source.doubted == (1, 0)
    assert source.poll(1.6) is None


def test_a_sample_counts_once_and_one_of_an_older_run_never(wire):
    source, sender = wire
    for pulse, run in ((100, 7), (100, 7), (99, 7), (3, 8), (101, 7), (4, 8)):
        sender.send(pulse, doubted=True, run=run)
    source._socket.sendto(b"nonsense", ("127.0.0.1", source.port))
    assert source.poll(0.0).left.frame == 4 and source.doubted == (3, 0) and source.refused == 1


def test_no_poll_waits_long_nor_takes_a_flood(wire):
    source, sender = wire
    for pulse in range(xgazelive.AT_ONCE + 5):
        sender.send(pulse + 1)
    assert source.poll(0.0).left.frame == xgazelive.AT_ONCE
    source.poll(0.0)
    began = time.monotonic()
    assert source.poll(0.0) is None and time.monotonic() - began < 1


def test_a_source_that_is_closed_lets_go_of_its_port():
    source = LiveSource(0)
    source.close()
    LiveSource(source.port).close()


def test_no_session_reads_them_by_name_yet():
    with pytest.raises(eye.BadSource, match="XC-971"):
        eye.named("xgaze:47001")


def test_a_trials_line_says_whose_pulses_were_in_doubt_in_it_and_no_others(tmp_path):
    """Through `wlx taskd`: the samples come by their own wire, on `eye.Newest`'s thread."""
    from test_service import TASK, VALUES, BY, _folders, _made, _open, _start, _step

    source = LiveSource(0)
    newest, sender = eye.Newest(source), Sender(source.port)
    try:
        service = _made(_folders(tmp_path), eye_source=newest, eye_source_name="test")
        _step(service, _open())
        session, played, pulse = service.session, [], [10]

        def heard(doubted):
            pulse[0] += 1
            want = source.doubted[0] + 1 if doubted else None
            sender.send(pulse[0], doubted)
            until = time.monotonic() + 5
            while time.monotonic() < until and (
                    source.doubted[0] != want if doubted else source._last != (7, pulse[0])):
                time.sleep(0.001)

        real = session.run_world

        def worlds(run):
            made = real(run)

            def make(trial, values, index, **more):
                heard(True)  # Before the trial: none of it is its own.
                world = made(trial, values, index, **more)
                display, first = world.display, [True]

                def shown(*args, **named):
                    if first and index == 1:
                        first.clear()
                        heard(True)
                    return display(*args, **named)

                world.display = shown
                played.append(index)
                return world

            make.facts = made.facts
            return make

        session.run_world = worlds
        _step(service, _start(trials=3))
        lines = [json.loads(line) for line in (session.directory / "trials.jsonl").read_text().splitlines()]
        lines = [line for line in lines if "outcome" in line]
        assert played[:3] == [0, 1, 2]
        assert [line.get("eyes_in_doubt") for line in lines] == [None, ["left"], None]
    finally:
        newest.close()
