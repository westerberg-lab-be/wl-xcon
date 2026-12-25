"""The gaze ingest, against replayed OpenIrisDPI payloads.

Schema verified 2026-09-01 from the client that ships in the OpenIrisDPI repo
(`PythonUDP/openiris_udp_client.py`): send `WAITFORDATA` to UDP 9003, receive JSON
with `Left`/`Right`, each carrying `FrameNumber`, `Pupil.Center.{X,Y}`,
`Pupil.Size.{Width,Height}` and a `CRs` list, of which index 0 is P1 and index 3 is
P4.

Replayed rather than synthetic: S11 §2 asks for it, and a synthetic trace exercises
the parser against exactly the assumptions that wrote it.
"""

import json
import math

import pytest

from wl_xcon.eye import (WHY, EyeReading, Replay, Sample, SourceFacts, Tracker, UdpSource, lost,
                         parse)

PAYLOAD = json.dumps(
    {
        "Left": {
            "FrameNumber": 1200,
            "Pupil": {"Center": {"X": 320.5, "Y": 240.25}, "Size": {"Width": 30.0, "Height": 28.0}},
            "CRs": [
                {"X": 300.0, "Y": 230.0},
                {"X": 0.0, "Y": 0.0},
                {"X": 0.0, "Y": 0.0},
                {"X": 296.0, "Y": 227.0},
            ],
        },
        "Right": {
            "FrameNumber": 1200,
            "Pupil": {"Center": {"X": 640.0, "Y": 241.0}, "Size": {"Width": 31.0, "Height": 29.0}},
            "CRs": [
                {"X": 620.0, "Y": 232.0},
                {"X": 0.0, "Y": 0.0},
                {"X": 0.0, "Y": 0.0},
                {"X": 615.0, "Y": 228.0},
            ],
        },
    }
)


def test_a_payload_parses_into_both_eyes():
    sample = parse(PAYLOAD, at=10.0)

    assert sample.at == 10.0
    assert sample.left.frame == 1200
    assert sample.left.pupil == (320.5, 240.25)
    assert sample.right.pupil == (640.0, 241.0)


def test_the_gaze_signal_is_the_difference_between_the_two_purkinje_images():
    """P1 minus P4 is the whole reason this tracker exists.

    Both images move with the eye *and* with the camera relative to the head, so
    either alone confounds rotation with translation. Their difference cancels
    translation to first order, which is what buys DPI its arcminute precision --
    and taking the pupil centre instead would silently throw that away while still
    producing plausible numbers.
    """
    sample = parse(PAYLOAD, at=0.0)

    assert sample.left.dpi() == pytest.approx((4.0, 3.0))
    assert sample.right.dpi() == pytest.approx((5.0, 4.0))


def test_pupil_area_comes_from_the_ellipse_axes():
    sample = parse(PAYLOAD, at=0.0)

    assert sample.left.pupil_area == pytest.approx(30.0 * 28.0)


def test_a_malformed_payload_does_not_reach_the_trial_loop():
    """A dropped or truncated datagram is a stale frame, not a crash.

    UDP loses and truncates packets by design, and a parse error propagating into
    the frame loop would end a session for something the protocol does routinely.
    """
    assert parse("{not json", at=1.0) is None
    assert parse("[1, 2]", at=1.0) is None
    assert parse(PAYLOAD[: len(PAYLOAD) // 2], at=1.0) is None
    assert parse(b"\xff\xfe", at=1.0) is None


def test_a_datagram_that_reads_is_a_sample_whatever_is_missing_from_it():
    """Both eyes lost, not no sample: the record can then say the tracker answered."""
    for payload in ({}, {"Left": {}}, {"Left": None, "Right": 3}):
        sample = parse(json.dumps(payload), at=1.0)
        assert [(eye.valid, eye.why, eye.frame) for eye in (sample.left, sample.right)] \
            == [(False, "missing", -1)] * 2


#: One eye of a datagram, its first and fourth Purkinje images to be filled in, and its frame.
_EYE = ('{"FrameNumber": %s, "Pupil": {"Center": {"X": 1.0, "Y": 2.0}, '
        '"Size": {"Width": 3.0, "Height": 4.0}}, "CRs": [{"X": %s, "Y": %s}, {"X": 0, "Y": 0}, '
        '{"X": 0, "Y": 0}, {"X": %s, "Y": %s}]}')


def _datagram_reading(frame: str = "7", p1x: str = "10.0", p1y: str = "20.0", p4x: str = "30.0",
                      p4y: str = "40.0") -> str:
    """A datagram whose left eye reads the given JSON tokens, its right eye an ordinary one."""
    return '{"Left": %s, "Right": %s}' % (_EYE % (frame, p1x, p1y, p4x, p4y),
                                          _EYE % ("7", "10.0", "20.0", "30.0", "40.0"))


def _left_alone_is_lost(payload: str, why: str) -> None:
    """`payload` is a sample whose left eye is lost for `why`, by this rig's own judgment, and whose
    right reads as ever."""
    sample = parse(payload, at=1.0)

    assert (sample.left.valid, sample.left.why, sample.left.said_by) == (False, why, "inferred")
    assert sample.right.valid is True and sample.right.why == ""
    assert sample.right.dpi() == (-20.0, -20.0)


@pytest.mark.parametrize("token", ["Infinity", "-Infinity", "NaN"])
@pytest.mark.parametrize("where", ["p1x", "p1y", "p4x", "p4y"],
                         ids=["P1 across", "P1 up", "P4 across", "P4 up"])
def test_an_eye_whose_gaze_is_no_finite_number_is_lost_alone(token, where):
    """**A gaze value that is not finite loses its eye** (the controller's ruling of 2026-11-06;
    until 2026-12-12 it lost the whole datagram): a Purkinje image that reads a bare `Infinity`,
    `-Infinity` or `NaN`, which Python's `json.loads` accepts, in any of its four coordinates, so
    nothing after `parse` does arithmetic on it."""
    payload = _datagram_reading(**{where: token})
    assert json.loads(payload), "Python reads the bare token"

    _left_alone_is_lost(payload, "not finite")


def test_an_eye_whose_gaze_difference_overflows_is_lost_alone():
    """**Nor one whose P1 - P4 is not finite** (the review of 498460d and d932cb3, its I3): images
    at 1e308 and -1e308 are numbers, but their difference, the gaze signal, overflows, which parse
    can tell from the floats it has just read."""
    _left_alone_is_lost(_datagram_reading(p1x="1e308", p4x="-1e308"), "not finite")


@pytest.mark.parametrize("payload, loses_the_left", [
    (_datagram_reading(frame="Infinity"), True),
    (_datagram_reading(frame="-Infinity"), True),
    (_datagram_reading(frame="1e400"), True),
    (_datagram_reading(frame="NaN"), True),
    (_datagram_reading(p1x="9" * 309), True),
    (_datagram_reading(p1x="1" * 5000), False),
    ("[" * 65000 + "]" * 65000, False),
], ids=["frame Infinity", "frame -Infinity", "frame 1e400", "frame NaN", "a 309-digit integer",
        "a 5000-digit integer", "65000 nested brackets"])
def test_parse_never_raises(payload, loses_the_left):
    """**No failure to read a datagram raises** (the controller's ruling of 2026-11-06, on the
    review's I1: nothing from the tracker may raise mid-trial). In one eye's part it loses that eye:
    a frame number that is no integer (`int` of an infinity raises `OverflowError`), an integer too
    large for a float (`OverflowError`). In the datagram it makes no sample, counted dropped: an
    integer of more digits than Python reads (`ValueError` inside `json.loads`), nesting too deep to
    read (`RecursionError`). Each raised, and `UdpSource.poll` and `Tracked.display` call `parse`
    every frame, so the session ended mid-trial."""
    if loses_the_left:
        _left_alone_is_lost(payload, "not finite")
        return
    tracker = Tracker()
    tracker.accept(parse(payload, at=1.0))

    assert parse(payload, at=1.0) is None
    assert (tracker.received, tracker.dropped, tracker.latest) == (0, 1, None)


# ---------------------------------------------------------------------------
# Each eye judged on its own (the eye-calibration block's design, section 5)
# ---------------------------------------------------------------------------


def _with_left(change) -> str:
    """`PAYLOAD` with its left eye's part changed in place by `change`."""
    datagram = json.loads(PAYLOAD)
    change(datagram["Left"])
    return json.dumps(datagram)


def _image(index: int, axis: str, value: float):
    return lambda eye: eye["CRs"][index].__setitem__(axis, value)


def _pupil(side: str, value: float):
    return lambda eye: eye["Pupil"]["Size"].__setitem__(side, value)


#: The left eye's faults a datagram without marks can carry, each with the reason it is given.
_FAULTS = [
    ("the part is missing", lambda eye: eye.clear(), "missing"),
    ("no fourth image", lambda eye: eye["CRs"].pop(), "missing"),
    ("no pupil size", lambda eye: eye["Pupil"].pop("Size"), "missing"),
    ("no frame number", lambda eye: eye.pop("FrameNumber"), "missing"),
    ("an image that is no number", _image(0, "X", "here"), "missing"),
    ("P1 X is NaN", _image(0, "X", math.nan), "not finite"),
    ("P4 Y is infinite", _image(3, "Y", math.inf), "not finite"),
    ("the pupil's width is NaN", _pupil("Width", math.nan), "not finite"),
    ("the pupil's width is 0", _pupil("Width", 0), "no pupil"),
    ("the pupil's height is 0", _pupil("Height", 0.0), "no pupil"),
    ("P1 X is 0", _image(0, "X", 0.0), "no P1"),
    ("P1 Y is 0", _image(0, "Y", 0.0), "no P1"),
    ("P4 X is 0", _image(3, "X", 0.0), "no P4"),
    ("P4 Y is 0", _image(3, "Y", 0), "no P4"),
]


@pytest.mark.parametrize("change, why", [fault[1:] for fault in _FAULTS],
                         ids=[fault[0] for fault in _FAULTS])
def test_one_eyes_bad_part_loses_that_eye_alone(change, why):
    """Until 2026-12-12 any of these threw the whole datagram away, or, the zeros, was taken as a
    gaze position."""
    sample = parse(_with_left(change), at=3.0)

    assert (sample.left.valid, sample.left.why, sample.left.said_by) == (False, why, "inferred")
    assert all(math.isnan(v) for v in (*sample.left.p1, *sample.left.p4, *sample.left.dpi()))
    assert sample.right == parse(PAYLOAD, at=3.0).right
    assert sample.right.valid is True and sample.right.dpi() == (5.0, 4.0)
    assert sample.at == 3.0


def test_the_right_eye_is_lost_alone_as_the_left_is():
    datagram = json.loads(PAYLOAD)
    datagram["Right"]["CRs"][3]["X"] = 0.0
    sample = parse(json.dumps(datagram), at=0.0)

    assert (sample.right.valid, sample.right.why) == (False, "no P4")
    assert sample.left.valid is True and sample.left.dpi() == (4.0, 3.0)


def test_no_inferred_reason_is_ever_blink():
    """OpenIris does not tell a blink from a lost P4, so neither does this rig."""
    reasons = {parse(_with_left(change), at=0.0).left.why for _, change, _ in _FAULTS}

    assert reasons == {"missing", "not finite", "no pupil", "no P1", "no P4"}


def test_a_lost_eye_keeps_its_frame_number_where_it_has_one():
    assert parse(_with_left(_image(3, "X", 0.0)), at=0.0).left.frame == 1200
    assert parse(_with_left(lambda eye: eye.pop("Pupil")), at=0.0).left.frame == 1200
    assert parse(_with_left(lambda eye: eye.update(Validity={"Valid": False})),
                 at=0.0).left.frame == 1200


def _marked(mark, change=lambda eye: None) -> str:
    def both(eye):
        eye["Validity"] = mark
        change(eye)

    return _with_left(both)


def test_a_trackers_mark_is_used_as_sent():
    """**Its word over this rig's rule, both ways**: an eye whose numbers are good is lost if it
    says so, and one with P4 at exactly 0, or no pupil, is valid if it says so."""
    blink = parse(_marked({"Valid": False, "Reason": "blink", "Method": "dpi"}), at=0.0)
    assert (blink.left.valid, blink.left.why, blink.left.said_by) == (False, "blink", "tracker")
    assert blink.right.valid is True and blink.right.said_by == "inferred"

    for change in (_image(3, "X", 0.0), _image(0, "Y", 0.0), _pupil("Width", 0.0)):
        good = parse(_marked({"Valid": True, "Reason": "", "Method": "pupil-P1"}, change), at=0.0)
        assert (good.left.valid, good.left.why, good.left.said_by) == (True, "", "tracker")
        assert good.left.method == "pupil-P1"

    gone = parse(_marked({"Valid": False, "Reason": "P4 lost", "Method": "pupil-P1"}), at=0.0)
    assert (gone.left.why, gone.left.method) == ("P4 lost", "pupil-P1")


def test_a_mark_cannot_make_a_gaze_that_is_no_number_valid():
    """Nothing after `parse` may meet an infinity, whoever vouches for it."""
    for change, why in ((_image(0, "X", math.nan), "not finite"),
                        (lambda eye: eye.pop("CRs"), "missing")):
        left = parse(_marked({"Valid": True}, change), at=0.0).left
        assert (left.valid, left.why, left.said_by) == (False, why, "inferred")


@pytest.mark.parametrize("reason", ["lens fell off", "", None, 7, ["blink"]])
def test_a_reason_the_rig_does_not_know_reads_other_loss(reason):
    left = parse(_marked({"Valid": False, "Reason": reason, "Method": "dpi"}), at=0.0).left

    assert (left.valid, left.why, left.said_by) == (False, "other loss", "tracker")


@pytest.mark.parametrize("mark", [{}, {"Valid": "true"}, {"Valid": 1}, {"Reason": "blink"}, "ok",
                                  False], ids=repr)
def test_a_mark_that_does_not_read_loses_the_eye(mark):
    """A tracker that marks its eyes and says something this rig cannot read is not judged valid
    over its head. The exception is `null`, which is no mark."""
    left = parse(_marked(mark), at=0.0).left
    assert (left.valid, left.why) == (False, "other loss")

    assert parse(_marked(None), at=0.0) == parse(PAYLOAD, at=0.0)


def test_a_datagram_with_both_eyes_lost_is_a_sample_and_counts_dropped():
    tracker = Tracker()
    kept = parse(PAYLOAD, at=1.000)
    tracker.accept(kept)
    datagram = json.loads(PAYLOAD)
    for eye in ("Left", "Right"):
        datagram[eye]["CRs"][3] = {"X": 0.0, "Y": 0.0}

    gone = parse(json.dumps(datagram), at=1.004)
    tracker.accept(gone)

    assert isinstance(gone, Sample) and (gone.left.valid, gone.right.valid) == (False, False)
    assert tracker.latest is kept
    assert (tracker.received, tracker.dropped) == (1, 1)


def test_each_eyes_last_valid_reading_is_held_for_the_staleness():
    """The right eye valid at 0 s and lost from 0.004 s on: held until it is 0.05 s old, while the
    left goes on, and the two together are the sample that had both."""
    tracker = Tracker(staleness=0.05)
    first = parse(PAYLOAD, at=0.000)
    tracker.accept(first)
    datagram = json.loads(PAYLOAD)
    datagram["Right"]["CRs"][3]["X"] = 0.0
    for k in range(1, 14):
        tracker.accept(parse(json.dumps(datagram), at=0.004 * k))

    assert tracker.held("right", 0.049) is first.right
    assert tracker.held("right", 0.050) is None
    assert tracker.held("left", 0.053) is tracker.latest.left
    assert tracker.last_both is first
    assert tracker.state(at=0.053) == "ok", "the left eye is tracked"
    assert tracker.state(at=0.052 + 0.051) == "lost"
    assert (tracker.received, tracker.dropped) == (14, 0)


def test_an_eye_never_seen_is_not_held_and_a_name_that_is_no_eye_is_refused():
    tracker = Tracker()
    assert tracker.held("left", 0.0) is None and tracker.held("right", 0.0) is None
    with pytest.raises(ValueError, match="'both' is not an eye"):
        tracker.held("both", 0.0)


def test_zeros_outside_parse_are_a_valid_reading():
    """The simulated eye and the demo's mouse send P4 and the pupil at exact zeros
    (`simeye.Eye.poll`, `pointer.Source.poll`): only a datagram is judged by its zeros."""
    reading = EyeReading(1, (0.0, 0.0), 1.0, (3.0, 2.0), (0.0, 0.0))

    assert reading.valid is True
    assert (reading.why, reading.method, reading.said_by) == ("", "dpi", "inferred")


def test_a_lost_reading_holds_no_number_and_says_why():
    reading = lost("blink", "tracker", frame=9)

    assert (reading.valid, reading.why, reading.said_by, reading.frame) \
        == (False, "blink", "tracker", 9)
    assert all(math.isnan(v) for v in (*reading.p1, *reading.p4, *reading.pupil))
    assert (lost("map").said_by, lost("map").frame) == ("inferred", -1)
    assert WHY == ("", "missing", "not finite", "no pupil", "no P1", "no P4", "blink", "P4 lost",
                   "other loss", "map")


def test_a_source_states_its_facts_or_that_it_does_not():
    """OpenIris's message gives neither its speed nor its optical setup."""
    assert UdpSource().facts == SourceFacts("OpenIris", speed_hz=None, optical_setup=None,
                                            raw_definition="CR1 - CR4", raw_range=None)


@pytest.mark.parametrize("said", ["none", "nothing"])
def test_a_source_that_says_nothing_of_itself_is_still_a_tracker(said):
    """`Newest` over a source whose `facts` is `None`, or missing: a tracker's facts, so the
    session keeps its maps for it rather than fail at its first frame."""
    class Quiet:
        def poll(self, at):
            time.sleep(0.001)

    source = Quiet()
    if said == "none":
        source.facts = None
    newest = Newest(source)
    try:
        assert newest.facts == SourceFacts("tracker")
    finally:
        newest.close()


def test_a_sample_arriving_is_fresh_and_then_goes_stale():
    """Hold-last with a ceiling, which is P6's mitigation made concrete.

    ~2% of OpenIrisDPI frames take >= 10 ms and the worst measured is ~50 ms, so a
    tracker that reported loss on the first late frame would report loss constantly.
    One that never reported it would hand the trial loop a position the eye left
    long ago.
    """
    tracker = Tracker(staleness=0.05)
    tracker.accept(parse(PAYLOAD, at=1.000))

    assert tracker.state(at=1.010) == "ok"
    assert tracker.state(at=1.049) == "ok"
    assert tracker.state(at=1.060) == "lost"


def test_a_tracker_that_has_never_had_a_sample_is_lost_not_centred():
    """The dangerous default. A tracker reporting (0, 0) before its first sample
    puts gaze exactly on a fixation point that nobody is looking at."""
    tracker = Tracker(staleness=0.05)

    assert tracker.state(at=0.0) == "lost"
    assert tracker.latest is None


def test_the_last_good_sample_is_held_through_a_stall():
    tracker = Tracker(staleness=0.05)
    tracker.accept(parse(PAYLOAD, at=1.000))
    tracker.accept(None)

    assert tracker.latest.at == 1.000
    assert tracker.state(at=1.010) == "ok"


def test_replay_hands_back_recorded_payloads_in_order():
    """A replay source is a peer of the real one, so the parser is tested against
    what the tracker actually emitted rather than what we assumed it emits."""
    source = Replay([(0.000, PAYLOAD), (0.002, PAYLOAD)])

    first = source.poll(at=5.0)
    second = source.poll(at=5.002)

    assert isinstance(first, Sample) and isinstance(second, Sample)
    assert source.poll(at=5.004) is None


def test_the_tracker_counts_what_it_lost():
    """A stall census is a rig measurement (V3), and it starts here."""
    tracker = Tracker(staleness=0.05)
    tracker.accept(parse(PAYLOAD, at=1.0))
    tracker.accept(None)
    tracker.accept(None)
    tracker.accept(parse(PAYLOAD, at=1.1))

    assert tracker.received == 2
    assert tracker.dropped == 2


def test_the_client_speaks_the_protocol_over_a_real_socket():
    """A loopback server standing in for OpenIris.

    This is the part of the day-one path that can be built and proven *now*: the
    protocol is exercised over a real datagram socket, so what is left for January is
    a cable and an IP address rather than an integration.

    The server asserts the request string, because sending the wrong one is a failure
    that looks exactly like a tracker that is not running -- and on a rig, with an
    animal in the chair, that is the most expensive hour to spend debugging.
    """
    import socketserver
    import threading

    seen: list[bytes] = []

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            data, sock = self.request
            seen.append(data)
            sock.sendto(PAYLOAD.encode("utf-8"), self.client_address)

    server = socketserver.UDPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        from wl_xcon.eye import REQUEST, UdpSource

        source = UdpSource(host="127.0.0.1", port=server.server_address[1], timeout=1.0)
        source.open()
        try:
            sample = source.poll(at=42.0)
        finally:
            source.close()
    finally:
        server.shutdown()
        server.server_close()

    assert seen == [REQUEST]
    assert sample is not None
    assert sample.at == 42.0
    assert sample.left.dpi() == pytest.approx((4.0, 3.0))


def test_a_tracker_that_does_not_answer_is_a_dropped_frame_not_a_hang():
    """The frame loop must return whether or not the tracker replied.

    A display that stops flipping because the eye tracker went quiet is a worse
    failure than a stale gaze sample: one loses a trial, the other loses the session
    and looks like a crashed rig.
    """
    from wl_xcon.eye import UdpSource

    # Nothing is listening on this port.
    source = UdpSource(host="127.0.0.1", port=9, timeout=0.01)
    source.open()
    try:
        assert source.poll(at=0.0) is None
    finally:
        source.close()


def test_closing_releases_the_socket_and_polling_again_is_refused():
    """A source that says it closed and did not leaks a descriptor per open.

    On a rig that is a session-length leak nobody sees until the process runs out,
    and polling a closed source must fail loudly rather than silently returning no
    gaze -- which reads as an animal not looking.
    """
    from wl_xcon.eye import UdpSource

    source = UdpSource(host="127.0.0.1", port=9, timeout=0.01)
    source.open()
    assert source._socket is not None
    source.close()

    assert source._socket is None
    with pytest.raises(RuntimeError, match="before open"):
        source.poll(at=0.0)


# ---------------------------------------------------------------------------
# A live source: a thread polls it, a frame never waits (the eye-calibration block's Task 9)
# ---------------------------------------------------------------------------

import socket
import threading
import time

from test_gaze import _fitted_mapping, _payload
from tasks.calibration import calibration
from _builds import built_on
from wl_xcon.eye import BadSource, Newest, named, source_address
from wl_xcon.gaze import Tracked
from wl_xcon.run import Recorded, run_trial
from wl_xcon.task import Outcome


def _until(condition, seconds: float = 5.0) -> None:
    """Wait for `condition()` as a test does, never as the code under test does."""
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "gave up waiting"
        time.sleep(0.001)


class _Blocking:
    """A source whose poll blocks until a test lets it go."""

    facts = SourceFacts("blocking")

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.closed = False

    def poll(self, at):
        self.entered.set()
        self.release.wait(10.0)
        return None

    def close(self) -> None:
        self.closed = True


class _Fed:
    """A source that gives what a test queues, one sample a poll, and nothing between."""

    facts = SourceFacts("fed")

    def __init__(self) -> None:
        self.queue: list = []
        self.polled = 0
        self.closed = False

    def poll(self, at):
        self.polled += 1
        return self.queue.pop(0) if self.queue else None

    def close(self) -> None:
        self.closed = True


def _sample(x: float) -> Sample:
    return parse(_payload(x, 0.0, frame=int(x * 100)), 0.0)


def test_a_frame_never_waits_for_the_tracker():
    """The source's poll blocks (one second in the brief; here until released, so no clock decides
    the test): the frame's `poll` returns `None` at once, and a trial played on it ends
    `TRACKER_LOST` with the source still blocked."""
    source = _Blocking()
    newest = Newest(source)
    try:
        _until(source.entered.is_set)
        began = time.monotonic()
        assert newest.poll(0.0) is None
        assert time.monotonic() - began < 0.5, "the frame's poll waited on a source blocked for 10 s"
        values = {"target_x": 6.0, "target_y": -4.0, "cal_window": 2.0, "fix_acquisition": 3.0,
                  "cal_hold": 2.0, "target_size": 0.3, "lost_for": 2.0}
        world = Tracked(Tracker(), _fitted_mapping(), calibration, 0.008, values, source=newest)

        result = run_trial(calibration, world, 0.008, values=values, effects=Recorded())

        assert result.outcome is Outcome.TRACKER_LOST
        assert not source.release.is_set(), "the trial ended while the source was still blocked"
    finally:
        source.release.set()
        newest.close()


def test_only_the_newest_sample_is_kept():
    """Five sent between two polls: the fifth, then `None`; one given is stamped at the frame's
    time, and a sixth is given in its turn."""
    source = _Fed()
    newest = Newest(source)
    try:
        source.queue.extend(_sample(n) for n in range(1, 6))
        _until(lambda: not source.queue)
        _until(lambda: newest.published == 5)

        fifth = newest.poll(12.5)

        assert fifth is not None and fifth.at == 12.5
        assert fifth.left.frame == 500, "the fifth, not one of the four before"
        assert newest.poll(12.6) is None
        source.queue.append(_sample(6))
        _until(lambda: newest.published == 6)
        sixth = newest.poll(12.7)
        assert sixth is not None and sixth.at == 12.7 and sixth is not fifth
        assert (newest.published, newest.taken) == (6, 2)
    finally:
        newest.close()


def test_a_source_that_dies_is_lost_signal_never_an_exception():
    """A poll that raises ends the thread and is kept in `error`; a frame's `poll` gives `None`
    from then on, never the fault, and a trial played on it ends `TRACKER_LOST`."""
    class Dying:
        facts = SourceFacts("dying")

        def __init__(self) -> None:
            self.sent = False

        def poll(self, at):
            if not self.sent:
                self.sent = True
                return _sample(1)
            raise OSError("the cable came out")

    newest = Newest(Dying())
    try:
        _until(lambda: not newest.alive)

        assert isinstance(newest.error, OSError)
        first = newest.poll(0.0)
        assert first is not None, "what it sent before it died is still given, once"
        assert [newest.poll(0.1 * n) for n in range(1, 4)] == [None, None, None]
        values = {"target_x": 6.0, "target_y": -4.0, "cal_window": 2.0, "fix_acquisition": 3.0,
                  "cal_hold": 2.0, "target_size": 0.3, "lost_for": 2.0}
        world = Tracked(Tracker(), _fitted_mapping(), calibration, 0.008, values, source=newest)
        assert run_trial(calibration, world, 0.008, values=values,
                         effects=Recorded()).outcome is Outcome.TRACKER_LOST
    finally:
        newest.close()


def test_close_ends_the_thread_and_frees_the_port():
    """After `close` the thread is over, the source is closed, and the loopback port it listened on
    can be bound again (it could not before); a second `close` is no fault."""
    class Listening:
        facts = SourceFacts("listening")

        def __init__(self) -> None:
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.socket.bind(("127.0.0.1", 0))
            self.socket.settimeout(0.01)
            self.port = self.socket.getsockname()[1]

        def poll(self, at):
            try:
                self.socket.recvfrom(64)
            except OSError:
                pass
            return None

        def close(self) -> None:
            self.socket.close()

    def bind(port: int) -> None:
        taken = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            taken.bind(("127.0.0.1", port))
        finally:
            taken.close()

    source = Listening()
    newest = Newest(source)
    assert newest.alive
    with pytest.raises(OSError):
        bind(source.port)

    newest.close()
    newest.close()

    assert not newest.alive
    bind(source.port)


def test_close_with_a_poll_in_flight_still_closes_the_source(monkeypatch):
    """A source blocked past the join is closed all the same, and the thread ends once it lets go."""
    monkeypatch.setattr(Newest, "JOIN_S", 0.05)
    source = _Blocking()
    newest = Newest(source)
    _until(source.entered.is_set)

    newest.close()

    assert source.closed and newest.alive
    source.release.set()
    _until(lambda: not newest.alive)


@pytest.mark.parametrize("text, said", [
    ("openirs:1.2.3.4", "openirs:1.2.3.4' is not a gaze source; the form is openiris:HOST[:PORT]"),
    ("1.2.3.4", "is not a gaze source"),
    ("openiris:", "names no host"),
    ("openiris:1.2.3.4:70000", "port '70000', which is not a whole number from 1 to 65535"),
    ("openiris:1.2.3.4:0", "port '0'"),
    ("openiris:1.2.3.4:90a", "port '90a'"),
    ("openiris:1.2.3.4:", "port ''"),
])
def test_a_bad_source_name_stops_the_start_with_a_sentence(text, said):
    with pytest.raises(BadSource) as refused:
        named(text)
    assert said in str(refused.value) and str(refused.value).startswith("refused: --eye-source ")


def test_a_source_name_gives_its_host_and_port_9003_by_default():
    assert source_address("openiris:rig-pc") == ("rig-pc", 9003)
    assert source_address("openiris:10.0.0.7:9100") == ("10.0.0.7", 9100)


def test_a_named_source_is_a_live_one_that_closes():
    newest = named("openiris:127.0.0.1:9")
    try:
        assert newest.alive and newest.facts == SourceFacts("OpenIris")
        assert isinstance(newest.source, UdpSource) and newest.source.port == 9
    finally:
        newest.close()
    assert not newest.alive


def test_polling_a_frame_allocates_nothing():
    """`Newest.poll` builds nothing, as `_builds` reads it, on a frame that is given a sample and on
    one that is not (a `Sample` is stamped where it lies, the one write a frame makes to it), and
    gives the very sample its thread made."""
    source = _Fed()
    newest = Newest(source)
    try:
        made = _sample(3)
        source.queue.append(made)
        _until(lambda: newest.published == 1)
        assert built_on(newest.poll, 1.0) == []
        assert newest.taken == 1 and made.at == 1.0
        assert built_on(newest.poll, 1.1) == [] and newest.taken == 1
        source.queue.append(_sample(4))
        _until(lambda: newest.published == 2)
        assert newest.poll(2.0) is not made and newest.taken == 2
    finally:
        newest.close()
