"""**The kiosk's USB bridge: `dio`'s first hardware form, and the kiosk's pump** (the kiosk plan's
Task 21; its design §5.4a).

A home-cage kiosk's computer has no DIO card. `wl-touchtrain`'s carrier board holds a
microcontroller on USB that strobes our event codes onto the recorder, drives wl-juicer's dose line,
streams the scale's samples and lights the cage's status light. **wl-xcon owns the port.** This
module speaks its protocol, version 1, from `wl-touchtrain`'s interface note alone
(`docs/wl-xcon-interface-note.md` at `7c3e530`, revision 4, read 2026-12-12; "the note" below):
nothing here imports `wl-touchtrain`. The note's two vector files are the conformance test, copied
whole under `tests/fixtures/wl-touchtrain/` and replayed by `tests/test_bridge.py`. **The carrier
board does not exist yet**, so every test runs against a stand-in built from the note
(`tests/_bridge.py`), itself held to the note's policy vectors.

**The parts.**

- `Port`: the one open port. It sends each frame, matches each answer **by its sequence number**,
  keeps the heartbeat, opens and closes the bridge's session, and recovers the link.
- `Card`: `dio.Card`, the sixteen code bits and the strobe.
- `Pump`: `welfare.Pump`. A charged volume becomes a whole number of doses; the bridge carries
  counts only, and the volume of one comes from the session's calibration snapshot.
- `ScaleLog`: the scale's raw samples, one file per lab day.

**What is a fault** (the note §3). Every `Nack`; every frame not answered within the port's
threshold (`ANSWER_S`); a write the port does not take whole; the port gone; heartbeats silent for
1 s; a bridge that says it is disarmed while it should be armed. A fault stands in `Port.fault()`,
which pauses the kiosk (`kiosk.BRIDGE`), until the link is made again from the start and every frame
of that is answered. **Nothing is ever sent again**: a dose sent twice can double a reward, and a
code sent twice puts a duplicate on the record. A late answer is logged, and changes nothing.

**The two threads.** `Port`'s own thread reads the answers, sends the heartbeat and recovers the
link. A trial runs whole inside one `kiosk.Kiosk.step`, so a heartbeat sent from the service's loop
would stop for as long as a trial lasts; this thread is how it is sent from outside the trial loop
(the note §5). It shows that this process is alive, not that its trial loop is. The trial loop's side
is three calls. `fault()`, every frame, hands back a sentence already held, or `None`. `Card.emit`
and `Pump.deliver`, at an event and at a reward, each put one frame into buffers made beforehand and
write it once to a port opened non-blocking; neither waits for its answer. **What both threads
change, they change under one lock**, never held while either waits: the frame being written, what
became of a dose, and a fault begun or ended. **A dose's answer is read at its trial's end** (`Pump.settle`), outside the
frames, where waiting at most the threshold costs no frame.

**No latency is claimed here.** The note promises an answer within 20 ms of the host's write; nobody
has measured that path on a kiosk's computer (XC-692). `ANSWER_S` is an engineering default and
unmeasured, and so is every other time here that is not the note's."""

from __future__ import annotations

import binascii
import errno
import json
import math
import os
import struct
import threading
import time
from array import array
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from wl_xcon import codelog
from wl_xcon.welfare import dose_ml

#: **The protocol version this module speaks** (the note §1): a bridge reporting any other is
#: refused, and sent nothing more.
PROTOCOL = 1
#: The device's node, by the note's udev rule (§1).
DEVICE = Path("/dev/wl-touchtrain-bridge")

# --- the note's own numbers (its "Timing constants" and §4) ------------------------------------
#: A session is disarmed at this long without a heartbeat, and only a close and an open re-arm it.
HEARTBEAT_TIMEOUT_S = 1.0
#: The doses the bridge's queue holds, and the most one `Dose` frame carries; also the depth of
#: wl-juicer's own queue, which the bridge cannot see.
QUEUE = 15
#: One dose's pulse and the least wait after it: 10 ms high, then at least 50 ms low.
PULSE_S = 0.060

# --- ours, each an engineering default, unmeasured ----------------------------------------------
#: **How long an answer may take before it is a fault** (the note §3: "a wl-xcon setting"), in
#: seconds: `wlx taskd --bridge-answer-timeout`. An engineering default, unmeasured (XC-692), and
#: larger than the 20 ms the note promises.
ANSWER_S = 0.1
#: How often the heartbeat is sent until a kiosk gives its own `kiosk.Settings.heartbeat_s`: the
#: note's 250 ms.
HEARTBEAT_S = 0.25
#: How long after a failed recovery the next is tried, in seconds (engineering default, unmeasured).
RETRY_S = 1.0
#: The frames whose answers are awaited at once; a power of two that divides the sequence's 65536.
SLOTS = 1024
#: The doses one trial may hold unsettled; past it a dose is refused, never forgotten.
UNSETTLED = 64
#: The scale samples held until the next boundary writes them: four minutes at the note's 250 a
#: second, so a trial that long loses none. Past it samples are counted lost.
SAMPLES = 60_000
#: The notes held until a boundary writes them.
NOTES = 10_000

# --- the frames (the note §2) --------------------------------------------------------------------
HELLO, SESSION, HEARTBEAT, CODE, DOSE = 0x01, 0x02, 0x03, 0x04, 0x05
ACK, HELLO_ACK, SCALE, STATE, NACK = 0x80, 0x81, 0x82, 0x83, 0x8F
#: Each type's name and its payload's layout, little-endian.
FRAMES = {
    HELLO: ("Hello", struct.Struct("<")), SESSION: ("Session", struct.Struct("<B")),
    HEARTBEAT: ("Heartbeat", struct.Struct("<")), CODE: ("Code", struct.Struct("<H")),
    DOSE: ("Dose", struct.Struct("<B")), ACK: ("Ack", struct.Struct("<HQ")),
    HELLO_ACK: ("HelloAck", struct.Struct("<BIB")), SCALE: ("Scale", struct.Struct("<IiiB")),
    STATE: ("State", struct.Struct("<BB")), NACK: ("Nack", struct.Struct("<HB")),
}
TYPES = {name: kind for kind, (name, _) in FRAMES.items()}
#: `State.flags`, bit 0 first, and `State.light`'s and `Nack.reason`'s values.
FLAGS = ("armed", "session", "hb_ok", "recorder_ok", "witness_fault")
ARMED, WITNESS_FAULT = 1 << 0, 1 << 4
LIGHTS = ("OFF", "GREEN_SLOW", "AMBER_IDLE", "RED_FAST")
REASONS = {1: "BAD_VERSION", 2: "NOT_OPEN", 3: "NOT_ARMED", 4: "K_RANGE", 5: "QUEUE_FULL",
           6: "BAD_ARG"}
#: What each frame sent is called to staff, and what each refusal means.
_CALLED = {HELLO: "its greeting", SESSION: "a session change", HEARTBEAT: "a heartbeat",
           CODE: "an event code", DOSE: "a dose"}
_REFUSED = {1: "it speaks another version", 2: "no session is open on it",
            3: "its dose line is not armed", 4: "that is not a number of doses it takes",
            5: "its dose queue is full", 6: "it could not be read, or a session was open already"}


#: The system's words for a device that is not there, and ours for one that was.
_ABSENT = (errno.ENOENT, errno.ENODEV, errno.ENXIO, errno.EIO)
_GONE = "its port closed: its cable is out, or it restarted"


class Refused(RuntimeError):
    """**The bridge's port refused**: missing, held by another program, silent, or speaking a
    protocol version this module does not know. The message is a sentence for staff."""


class Failed(RuntimeError):
    """**A dose the bridge did not take, or is not known to have taken.** The message says why, in
    words for staff; the kiosk's fault row and warning quote it."""


class Malformed(ValueError):
    """A frame that does not decode: `kind`, one of the note's seven (§2, "Decoding, in this
    order"), with its `seq` and `type` once its CRC has passed, else `None`."""

    def __init__(self, kind: str, seq: int | None = None, type_: int | None = None) -> None:
        super().__init__(kind)
        self.kind, self.seq, self.type = kind, seq, type_


@dataclass(frozen=True, slots=True)
class Sample:
    """**One scale sample, as the bridge sent it** (the note §7): which run of the scale it belongs
    to (`run`, this port's count of the sessions it opened), its `index` in that run, the raw codes
    of the drip catch (`ch0`) and the mass module (`ch1`), `status`, and `mono`, the monotonic
    instant this computer read it. Raw codes, never grams: a cell's counts per gram are its own
    calibration's, from the session's snapshot, never from the bridge."""

    run: int
    index: int
    ch0: int
    ch1: int
    status: int
    mono: float


def crc16(data) -> int:
    """CRC-16/CCITT-FALSE (the note §2: polynomial 0x1021, initial value 0xFFFF, nothing reflected),
    which the standard library's `binascii.crc_hqx` is at that initial value."""
    return binascii.crc_hqx(data, 0xFFFF)


def _stuff(inner, size: int, wire) -> int:
    """**COBS** of `inner[:size]`, under 254 bytes, into `wire`, with its closing zero; the bytes
    written. Into a buffer the caller made, so a frame sent in a trial builds none."""
    mark, at, index = 0, 1, 0
    while index < size:
        byte = inner[index]
        if byte:
            wire[at] = byte
        else:
            wire[mark] = at - mark
            mark = at
        at += 1
        index += 1
    wire[mark] = at - mark
    wire[at] = 0
    return at + 1


def _unstuffed(frame: bytes) -> bytes:
    """The inner frame of a whole wire frame, its closing zero included; `Malformed("cobs")`."""
    if not frame or frame[-1] != 0 or 0 in frame[:-1]:
        raise Malformed("cobs")
    out, at, end = bytearray(), 0, len(frame) - 1
    while at < end:
        code = frame[at]
        if at + code > end:
            raise Malformed("cobs")
        out += frame[at + 1:at + code]
        at += code
        if code < 0xFF and at < end:
            out.append(0)
    return bytes(out)


def encode(message: dict, seq: int) -> bytes:
    """**A message as the wire carries it** (the note §2), `message` in the vector file's own form:
    `{"type": <name>, <field>: <value>}`. `Port` sends its frames from buffers made beforehand
    (`Port._send`), each held to this one's bytes by a test."""
    name = message["type"]
    if name == "Session":
        fields = (int(message["open"]),)
    elif name == "Code":
        fields = (message["word"],)
    elif name == "Dose":
        fields = (message["k"],)
    elif name == "Ack":
        fields = (message["seq"], message["t_mcu_us"])
    elif name == "HelloAck":
        fields = (message["proto"], message["fw"], message["board_rev"])
    elif name == "Scale":
        fields = (message["index"], message["ch0"], message["ch1"], message["status"])
    elif name == "State":
        fields = (sum(1 << bit for bit, flag in enumerate(FLAGS) if message[flag]),
                  LIGHTS.index(message["light"]))
    elif name == "Nack":
        fields = (message["seq"], next(value for value, reason in REASONS.items()
                                       if reason == message["reason"]))
    else:
        fields = ()
    kind = TYPES[name]
    inner = struct.pack("<BBH", PROTOCOL, kind, seq) + FRAMES[kind][1].pack(*fields)
    inner += struct.pack("<H", crc16(inner))
    wire = bytearray(len(inner) + 2)
    return bytes(wire[:_stuff(inner, len(inner), wire)])


def opened(frame: bytes) -> tuple[int, int, tuple]:
    """**A wire frame's type, sequence number and fields**, its closing zero included; `Malformed`
    for one that does not decode, its checks in the note's order (§2)."""
    inner = _unstuffed(frame)
    if len(inner) < 6:
        raise Malformed("short")
    if crc16(inner[:-2]) != inner[-2] | inner[-1] << 8:
        raise Malformed("crc")
    version, kind, seq = inner[0], inner[1], inner[2] | inner[3] << 8
    if version != PROTOCOL:
        raise Malformed("bad_version", seq, kind)
    known = FRAMES.get(kind)
    if known is None:
        raise Malformed("unknown_type", seq, kind)
    layout, payload = known[1], inner[4:-2]
    if len(payload) != layout.size:
        raise Malformed("bad_length", seq, kind)
    fields = layout.unpack(payload)
    if (kind == SESSION and fields[0] > 1 or kind == DOSE and not 1 <= fields[0] <= QUEUE
            or kind == STATE and (fields[0] >> len(FLAGS) or fields[1] >= len(LIGHTS))
            or kind == NACK and fields[1] not in REASONS):
        raise Malformed("bad_arg", seq, kind)
    return kind, seq, fields


def decode(frame: bytes) -> tuple[dict, int]:
    """`opened`, as the vector file writes a message: `(message, seq)`."""
    kind, seq, fields = opened(frame)
    message: dict = {"type": FRAMES[kind][0]}
    if kind == SESSION:
        message["open"] = bool(fields[0])
    elif kind == CODE:
        message["word"] = fields[0]
    elif kind == DOSE:
        message["k"] = fields[0]
    elif kind == ACK:
        message.update(seq=fields[0], t_mcu_us=fields[1])
    elif kind == HELLO_ACK:
        message.update(proto=fields[0], fw=fields[1], board_rev=fields[2])
    elif kind == SCALE:
        message.update(index=fields[0], ch0=fields[1], ch1=fields[2], status=fields[3])
    elif kind == STATE:
        message.update({flag: bool(fields[0] & 1 << bit) for bit, flag in enumerate(FLAGS)},
                       light=LIGHTS[fields[1]])
    elif kind == NACK:
        message.update(seq=fields[0], reason=REASONS[fields[1]])
    return message, seq


class System:
    """**The operating system's side of the port**, apart so a test gives a stand-in for it. The
    standard library alone (no serial-port package): the note says the line's coding is ignored, so
    the port needs only to be raw."""

    def open(self, path: Path) -> int:
        """The port's file descriptor: non-blocking, so no write ever waits; raw, so no byte is
        changed; and held by this process alone (`TIOCEXCL`: the note §1, "Only wl-xcon opens the
        port"). `OSError` as the system says it."""
        import fcntl
        import termios
        import tty

        fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            tty.setraw(fd)
            fcntl.ioctl(fd, termios.TIOCEXCL)
            termios.tcflush(fd, termios.TCIFLUSH)
        except termios.error as refused:
            os.close(fd)
            raise OSError(*refused.args) from None
        except BaseException:
            os.close(fd)
            raise
        return fd

    def wait(self, fd: int, seconds: float) -> bool:
        """Whether the port has bytes to read, waiting at most `seconds`."""
        import select

        return bool(select.select([fd], [], [], max(0.0, seconds))[0])

    def read(self, fd: int) -> bytes:
        """The bytes waiting. `b""` is a port that has gone."""
        return os.read(fd, 4096)

    #: One write, never waited on: the bytes the port took.
    write = staticmethod(os.write)

    def close(self, fd: int) -> None:
        """The port let go, its hold on the device first (`TIOCNXCL`): Linux keeps `TIOCEXCL` on a
        terminal for as long as anything has it open, so one left held would refuse the link's own
        next open as busy."""
        import fcntl
        import termios

        try:
            fcntl.ioctl(fd, termios.TIOCNXCL)
        except OSError:
            pass  # Its device is gone, and its hold with it.
        os.close(fd)

    def serial(self, path: Path) -> str | None:
        """**The board's serial number** (the note §1), from the USB device above the port's node in
        `sysfs`, or `None` where there is none to read."""
        node = Path(os.path.realpath(path)).name
        device = Path("/sys/class/tty") / node / "device"
        try:
            return (device.resolve().parent / "serial").read_text(encoding="ascii").strip() or None
        except (OSError, UnicodeDecodeError):
            return None


class _Dose:
    """One dose command not yet settled (`Port.settle`): its count, and how it stands."""

    __slots__ = ("k", "state", "why")

    def __init__(self) -> None:
        self.k, self.state, self.why = 0, 0, ""


#: How a frame, or a dose, stands: its answer awaited, taken, or refused or missing.
_WAITING, _TAKEN, _LOST = 0, 1, 2
#: A frame whose answer was declared missing: one that comes after is late.
_LATE = 0xFF


class Port:
    """**The bridge's port** (the module docstring): `path`, refused unless it answers with a
    protocol version in `versions`.

    `open()` makes the link and starts the thread; `close()` ends both. `threaded=False` is a
    test's: nothing runs but what the test calls (`turn`), on the clocks it gives. `clock` is the
    monotonic clock touches and words are stamped on, `CLOCK_MONOTONIC`; `wall` gives a row's `at`."""

    def __init__(self, path: Path, *, versions: frozenset[int] = frozenset({PROTOCOL}),
                 heartbeat_s: float = HEARTBEAT_S, answer_s: float = ANSWER_S, system=None,
                 clock: Callable[[], float] = codelog.monotonic,
                 wall: Callable[[], float] = time.time, threaded: bool = True) -> None:
        if not (math.isfinite(answer_s) and answer_s > 0.0):
            raise ValueError(f"the bridge's answer timeout is seconds above 0, not {answer_s!r}")
        self.path, self.versions, self.answer_s = Path(path), versions, float(answer_s)
        self.paced(heartbeat_s)
        self.wall = wall
        self._system, self._clock = System() if system is None else system, clock
        self._threaded = threaded
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        #: Set by the thread whenever a frame is answered or a request is done.
        self._told = threading.Event()
        #: **What the trial loop and the port's thread both change, changed by one at a time**: a
        #: frame built and written, what became of a dose, and a fault begun or ended.
        self._lock = threading.Lock()
        self._fd = -1
        #: The bridge has said a version this module knows, on the port as it is open now.
        self._usable = False
        self._refused = False
        #: What the bridge said of itself (`HelloAck`), and its board's serial number.
        self.device: dict = {"path": str(self.path), "serial": None, "proto": None, "fw": None,
                             "board_rev": None}
        # **The frame being sent**: buffers made once, with the views each payload's size needs.
        self._inner = bytearray(8)
        self._wire = bytearray(10)
        inner, wire = memoryview(self._inner), memoryview(self._wire)
        self._checked = [inner[:4 + size] for size in range(3)]
        self._framed = [wire[:8 + size] for size in range(3)]
        # **The frames sent and not yet answered**, by sequence number: `_head` counts every frame
        # sent, `_tail` the oldest still awaited.
        self._head = self._tail = 0
        self._kinds = bytearray(SLOTS)
        self._states = bytearray(SLOTS)
        self._seqs = array("H", bytes(2 * SLOTS))
        self._args = array("H", bytes(2 * SLOTS))
        self._sent = array("d", bytes(8 * SLOTS))
        self._due = array("d", bytes(8 * SLOTS))
        self._owner = array("h", [-1] * SLOTS)
        # The doses of the trial in flight (`dose`, `settle`).
        self._doses = [_Dose() for _ in range(UNSETTLED)]
        self._given = 0
        #: When the pulses the bridge has taken are all sent, and when wl-juicer, at its
        #: calibration's revolutions, has drained what it was sent; each a monotonic instant.
        self._pulses_until = self._drained_at = -math.inf
        self._dose_s = 0.0
        self._fault: str | None = None
        #: What the standing fault last said in the log, so a port gone for hours says it once; and
        #: whether the kiosk has read the fault since it began (`fault`, `turn`).
        self._said: str | None = None
        self._read = False
        self._failures = 0
        self._retry_at = -math.inf
        self._witness: str | None = None
        self._flags: int | None = None
        self._beating = False
        #: When the last heartbeat was sent, and when the last the bridge answered was.
        self._beat_at = self._heard_at = -math.inf
        self._armed = False
        self._wanted = False
        self._asks = self._done = 0
        self._buffer = bytearray()
        #: Frames read that did not decode, the first ten since the port was opened named in the log.
        self._malformed = 0
        #: The sessions this port opened, the scale's runs: the last one's number, and the monotonic
        #: instant each one's open was sent.
        self.run = 0
        self.runs: dict[int, float] = {}
        self._sample = struct.Struct("<dIIiiB")
        self._samples = bytearray(self._sample.size * SAMPLES)
        self._sample_head = self._sample_tail = 0
        self.samples_lost = 0
        self._notes: deque = deque(maxlen=NOTES)

    # --- what the kiosk's side calls ------------------------------------------------------------

    def fault(self) -> str | None:
        """**Why the bridge is at fault, or `None`**: read in every frame of a trial, so a reference
        already held, no more -- no I/O, no wait, nothing built. That it was read is kept, since the
        link is not made again before a kiosk has: a fault that began and ended between two frames
        would otherwise pause nothing."""
        fault = self._fault
        if fault is not None:
            self._read = True
        return fault

    def witness(self) -> str | None:
        """What wl-juicer's witness line says is wrong, or `None`: held, as `fault` is."""
        return self._witness

    def paced(self, heartbeat_s: float, timeout_s: float = HEARTBEAT_TIMEOUT_S) -> None:
        """The heartbeat's period, and the silence this side takes for a loss, from the kiosk's
        settings: refused unless the first is inside the second, and the second no longer than the
        1 s after which the bridge disarms."""
        if not 0.0 < heartbeat_s < timeout_s <= HEARTBEAT_TIMEOUT_S:
            raise ValueError(f"the bridge turns its dose line off after {HEARTBEAT_TIMEOUT_S:g} s "
                             f"without a heartbeat, so one every {heartbeat_s!r} s, lost after "
                             f"{timeout_s!r} s, cannot keep it on")
        self.heartbeat_s, self.timeout_s = float(heartbeat_s), float(timeout_s)

    def drained_every(self, dose_s: float) -> None:
        """How long wl-juicer takes over one dose, from the session's calibration (`Pump`)."""
        self._dose_s = float(dose_s)

    def open(self) -> "Port":
        """**The link made, and its thread started**; `Refused`, with nothing left open, when the
        port is missing, the bridge does not answer, or its version is not known."""
        if not self._connect() or not self._cycle("the port was opened"):
            why = self._fault or "it did not answer"
            self._shut()
            raise Refused(f"the kiosk's USB bridge at {self.path} cannot be used: {why}")
        if self._threaded:
            self._thread = threading.Thread(target=self._run, name="bridge", daemon=True)
            self._thread.start()
        return self

    def session(self, open: bool) -> str | None:
        """**The bridge's session opened or closed**, at a kiosk's open and end, never in a trial:
        what stands in the way, or `None` once the bridge has answered every frame of it. An open
        arms the dose line. A close waits for the pulses the bridge has already taken, so a dose it
        acknowledged is not cut. An open that fails is made again as the link recovers; one the
        thread never came to is a fault too, so it is said and made again as any other."""
        self._wanted = open
        self._asks += 1
        if self._thread is None:
            self._asked()
        else:
            limit = self._clock() + QUEUE * PULSE_S + 10 * self.answer_s + RETRY_S
            while self._done != self._asks and self._clock() < limit:
                self._told.wait(self.answer_s)
                self._told.clear()
            if self._done != self._asks:
                self._faulted("it did not answer the session's change in time")
        return self._fault

    def close(self) -> None:
        """**The session closed, the heartbeat stopped and the port let go.** Never raises."""
        thread, self._thread = self._thread, None
        if thread is not None:
            self._stop.set()
            thread.join(QUEUE * PULSE_S + 10 * self.answer_s + RETRY_S)
            if thread.is_alive():
                # It still holds the port; the process's end lets it go, and the bridge, hearing no
                # heartbeat, disarms itself.
                return
        self._wanted = False
        if self._usable:
            self._cycle("the port is closed")
        self._shut()

    def word(self, code: int) -> None:
        """**One event code, sent** (`Card.emit`). A word the port does not take is a fault, and is
        named in the bridge's log, since the recording lacks it; it is **not raised**, since the
        kiosk pauses on the fault and a raise here would stop the animal's lane for the session."""
        if not self._usable or self._send(CODE, code, -1) < 0:
            self._note("unsent", word=code, why=self._fault)

    def ready(self, k: int) -> str | None:
        """**Why `k` doses cannot be given now**, or `None`: asked before a dose is charged where
        the asker can still refuse it (`kiosk.Kiosk.manual_reward`), and again before it is sent."""
        if self._fault is not None:
            return f"the USB bridge is at fault: {self._fault}"
        if not self._armed:
            return "the USB bridge has no session open, so its dose line is off"
        if not 1 <= k <= QUEUE:
            return f"the bridge takes 1 to {QUEUE} doses at once, not {k}"
        if k > self.room():
            return (f"{k} more doses would overfill the pump's queue of {QUEUE}: it is still giving "
                    f"the ones before")
        return None

    def room(self) -> int:
        """**How many doses may be sent now** (the note §4: "Keeping wl-juicer from saturating is
        wl-xcon's pacing"): its queue's 15 less the doses it is still giving, counted by its own
        design's time for one, since the bridge cannot see that queue."""
        owed = self._drained_at - self._clock()
        if owed <= 0.0 or self._dose_s <= 0.0:
            return QUEUE
        return max(0, QUEUE - math.ceil(owed / self._dose_s))

    def dose(self, k: int) -> None:
        """**`k` doses sent to the pump, once** (the note §4). Welfare-critical
        (`docs/design/architecture.md`): called by `Pump.deliver` alone, which `welfare` calls after
        its charge. `Failed`, with nothing sent or nothing known to be taken, when the bridge cannot
        take them now or the port does not take the frame. Its answer is not waited for here, in a
        trial's frame: `settle` reads it at the trial's end."""
        why = self.ready(k)
        if why is not None:
            raise Failed(why)
        if self._given == UNSETTLED:
            raise Failed(f"{UNSETTLED} doses wait for the bridge's answers already")
        dose = self._doses[self._given]
        dose.k, dose.state, dose.why = k, _WAITING, ""
        if self._send(DOSE, k, self._given) < 0:
            raise Failed(self._fault or "the port did not take it")
        self._given += 1
        self._drained_at = max(self._drained_at, self._clock()) + k * self._dose_s

    def settle(self, wait: bool = True) -> tuple[str | None, ...]:
        """**Each dose sent since the last `settle`, in order: `None` once the bridge has taken it,
        or why it is not known to have** -- refused, or unanswered past the threshold.
        Welfare-critical (`docs/design/architecture.md`): what it says was not taken is never counted
        as received water (WEL-30). Waits for the answers still owed, at most the threshold, so it is
        called at a trial's end, never in its frames. **Not `wait`** (a stop that cut the wait short):
        as they stand now.

        **The doses change hands under the lock** the thread settles each answer under: one still
        unanswered here is declared missing, as `_expire` declares it, and its frame with it, so an
        answer that comes after is late, and settles no dose sent since in its place."""
        given = self._given
        if not given:
            return ()
        limit = self._clock() + 3 * self.answer_s
        while wait and any(dose.state == _WAITING for dose in self._doses[:given]):
            if self._thread is None and self._fd >= 0:
                self._poll(self.answer_s)
            elif self._clock() < limit and self._fd >= 0:
                self._told.wait(self.answer_s)
                self._told.clear()
            else:
                break
        unread = []
        with self._lock:
            for count in range(self._tail, self._head):
                slot = count % SLOTS
                if self._kinds[slot] == DOSE:
                    self._kinds[slot], self._states[slot] = _LATE, _LOST
                    unread.append((self._args[slot], self._seqs[slot]))
            said = tuple(None if dose.state == _TAKEN else dose.why or "its answer was never read"
                         for dose in self._doses[:given])
            self._given = 0
        for k, seq in unread:
            self._note("unanswered", sent=FRAMES[DOSE][0], arg=k, seq=seq)
        if unread:
            self._faulted("a dose's answer was never read")
        return said

    def heartbeat(self) -> None:
        """**One heartbeat**, sent every `heartbeat_s` by the port's own thread, never by the trial
        loop. One sent 1 s or more after the last is a loss the bridge has latched (the note §4):
        its dose line is off until the session is closed and opened again."""
        self._unheard()
        now = self._clock()
        if self._armed and now - self._beat_at >= self.timeout_s:
            self._faulted(f"this computer sent it no heartbeat for {self.timeout_s:g} s, after which "
                          f"it turns its dose line off")
        self._beat_at = now
        self._send(HEARTBEAT, 0, -1)

    def scale(self) -> Iterator[Sample]:
        """**The scale samples read since the last call**, oldest first (`ScaleLog`), at a
        boundary."""
        head, unpack = self._sample_head, self._sample.unpack_from
        while self._sample_tail < head:
            mono, run, index, ch0, ch1, status = unpack(
                self._samples, self._sample.size * (self._sample_tail % SAMPLES))
            self._sample_tail += 1
            yield Sample(run, index, ch0, ch1, status, mono)

    def samples_waiting(self) -> int:
        return self._sample_head - self._sample_tail

    def notes(self) -> list[dict]:
        """The rows of the bridge's log since the last call, at a boundary."""
        rows = []
        while self._notes:
            rows.append(self._notes.popleft())
        return rows

    # --- the link, the thread's side ------------------------------------------------------------

    def turn(self, seconds: float | None = None) -> bool:
        """**One pass of the port's thread**: what came read, waiting at most `seconds` (the answer
        threshold), the heartbeat sent if due, an answer past its threshold found missing, a session
        change asked for made, and a link at fault made again. `False` when there is no port to wait
        on."""
        if self._fd >= 0:
            self._poll(self.answer_s if seconds is None else seconds)
        if self._done != self._asks:
            self._asked()
        elif (self._fault is not None and not self._refused and self._clock() >= self._retry_at
              and (self._read or not self._wanted)):
            self._recover()
        return self._fd >= 0

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                waited = self.turn()
            except Exception as broken:  # noqa: BLE001 -- said as a fault, and the link made again
                self._gone(f"its reader failed ({broken})")
                waited = False
            if not waited:
                self._stop.wait(self.answer_s)

    def _asked(self) -> None:
        """A session change asked for (`session`), made; a link at fault is made again for it."""
        asks = self._asks
        done = False
        if self._fault is None:
            done = self._cycle("the kiosk opened" if self._wanted else "the kiosk ended")
        elif not self._refused:
            done = self._recover()
        if not (done or self._wanted):
            # The kiosk ends with nothing more to be heard from it: it stops by itself.
            self._doubted(self._heard_at + HEARTBEAT_TIMEOUT_S)
        self._done = asks
        self._told.set()

    def _recover(self) -> bool:
        """**The link made again from the start** (the note §3 and §4): the port reopened, the
        greeting, the heartbeat, a close, and an open if a kiosk is open. The fault ends only once
        each frame of it is answered (`_cycle`); otherwise it stands, and this is tried again."""
        why = self._fault
        if self._connect() and self._cycle(why or "the link was lost"):
            self._note("recovered", why=why, armed=self._armed)
            return True
        self._retry_at = self._clock() + RETRY_S
        return False

    def _connect(self) -> bool:
        """The port opened and the bridge's version known. What was sent before is answered or
        missing by the time the port is let go."""
        while self._fd >= 0 and self._tail < self._head:
            self._poll(self.answer_s)
        self._shut()
        self._lost_all("the port was closed before its answer came")
        try:
            fd = self._system.open(self.path)
        except OSError as refused:
            self._faulted("it is not there: no device is at its port"
                          if refused.errno in _ABSENT
                          else f"its port cannot be opened ({refused.strerror or refused})")
            return False
        self._buffer.clear()
        self._flags, self._malformed = None, 0
        self.device.update(serial=self._system.serial(self.path), proto=None, fw=None,
                           board_rev=None)
        try:
            # A lone zero, which the bridge passes over without an answer (the note §3: `short`),
            # ends whatever a write cut short left in its buffer.
            self._system.write(fd, b"\0")
        except OSError:
            pass  # The greeting's own write says what is wrong.
        self._fd = fd
        answered = self._command(HELLO, 0)
        proto = self.device["proto"]
        if not answered or proto not in self.versions:
            self._shut()
            if proto is not None:
                known = ", ".join(map(str, sorted(self.versions)))
                self._refused = True
                self._faulted(f"it speaks protocol version {proto}, and wl-xcon knows {known}: "
                              f"update one of them, then start wlx taskd again")
            return False
        self._usable = self._beating = True
        self._note("opened", **self.device)
        return True

    def _cycle(self, why: str) -> bool:
        """**A heartbeat, a close, and, if a kiosk is open, an open and the heartbeat that arms it**
        (the note §4's order), the pulses already taken let finish first: whether every frame, these
        and any sent meanwhile, was answered. **Only then, and at one instant, is the dose line held
        for on and a standing fault ended**: a failure the trial loop meets as this succeeds comes
        before it, and keeps the fault, or after it, and is one."""
        failures, wanted = self._failures, self._wanted
        if not self._beat():
            return False
        while self._fd >= 0 and self._clock() < self._pulses_until:
            self._poll(min(self.answer_s, self._pulses_until - self._clock()))
        self._armed = False
        if not self._session_frame(0, why):
            return False
        self._witness = None
        if wanted:
            self.run += 1
            if not (self._session_frame(1, why) and self._beat()):
                return False
        with self._lock:
            if failures != self._failures:
                return False
            self._armed = wanted
            self._fault = self._said = None
        return True

    def _beat(self) -> bool:
        self._unheard()
        self._beat_at = self._clock()
        return self._command(HEARTBEAT, 0)

    def _session_frame(self, open: int, why: str) -> bool:
        """One `Session` frame, with its row: **its monotonic send instant beside its wall's** (the
        note §7: the open's is what the scale's samples are paired with the recorder's edges by)."""
        slot = self._send(SESSION, open, -1)
        if slot < 0:
            return False
        # As the port took it, the side of the write each word's is stamped on (`codelog.Timed`).
        sent, at = self._clock(), self.wall()
        if open:
            self.runs[self.run] = sent
        answered = self._awaited(slot, SESSION)
        self._note("session", at=at, mono=sent, open=bool(open), run=self.run if open else None,
                   answered=answered, why=why)
        return answered

    def _command(self, kind: int, arg: int) -> bool:
        """One frame sent by the thread, and its answer waited for: whether it was taken."""
        slot = self._send(kind, arg, -1)
        return slot >= 0 and self._awaited(slot, kind)

    def _awaited(self, slot: int, kind: int) -> bool:
        while self._kinds[slot] == kind:
            self._poll(self.answer_s)
        return self._states[slot] == _TAKEN

    def _send(self, kind: int, arg: int, owner: int) -> int:
        """**One frame, written once**, and its place among those awaited; -1, at fault, when the
        port does not take it whole. Built in buffers made beforehand, so a word or a dose in a
        trial's frame makes none. Welfare-critical (`docs/design/architecture.md`): it puts a dose's
        count on the wire, and never twice."""
        inner, wire = self._inner, self._wire
        why = None
        with self._lock:
            fd, slot = self._fd, self._head % SLOTS
            if fd < 0:
                return -1
            full = self._kinds[slot] not in (0, _LATE)
            seq = self._head & 0xFFFF
            inner[0], inner[1], inner[2], inner[3] = PROTOCOL, kind, seq & 0xFF, seq >> 8
            size = 0
            if kind == CODE:
                inner[4], inner[5] = arg & 0xFF, arg >> 8
                size = 2
            elif kind == DOSE or kind == SESSION:
                inner[4] = arg
                size = 1
            check = crc16(self._checked[size])
            inner[4 + size], inner[5 + size] = check & 0xFF, check >> 8
            _stuff(inner, 6 + size, wire)
            # Awaited before it is written: its answer may be read before the write returns.
            if not full:
                now = self._clock()
                self._seqs[slot], self._args[slot], self._owner[slot] = seq, arg, owner
                self._sent[slot], self._due[slot] = now, now + self.answer_s
                self._states[slot], self._kinds[slot] = _WAITING, kind
                self._head += 1
                try:
                    if self._system.write(fd, self._framed[size]) == 8 + size:
                        return slot
                except OSError as refused:
                    why = refused
                self._kinds[slot], self._states[slot] = 0, _LOST
        if full:
            self._faulted(f"{SLOTS} frames wait for its answers")
        elif why is None or why.errno == errno.EAGAIN:
            self._faulted(f"its port did not take {_CALLED[kind]}: its buffer is full")
        elif why.errno in _ABSENT:
            self._faulted(_GONE)
        else:
            self._faulted(f"its port did not take {_CALLED[kind]} ({why.strerror or why})")
        return -1

    def _poll(self, seconds: float, last: bool = False) -> None:
        """What has come, read, waiting at most `seconds`; then the heartbeat, if due, and each
        answer past its threshold."""
        now = self._clock()
        until = now + seconds
        if self._beating:
            until = min(until, self._beat_at + self.heartbeat_s)
        if self._tail < self._head:
            until = min(until, self._due[self._tail % SLOTS])
        try:
            patience = max(0.0, until - now)
            for _ in range(64 if last else 1):
                if not self._system.wait(self._fd, patience):
                    break
                data = self._system.read(self._fd)
                if not data:
                    self._gone(_GONE)
                    return
                self._feed(data)
                patience = 0.0
        except BlockingIOError:
            pass
        except (OSError, ValueError) as broken:
            self._gone(_GONE if getattr(broken, "errno", None) in _ABSENT
                       else f"its port stopped ({getattr(broken, 'strerror', None) or broken})")
            return
        if last:
            return
        now = self._clock()
        if self._beating and now - self._beat_at >= self.heartbeat_s:
            self.heartbeat()
        if self._tail < self._head and self._due[self._tail % SLOTS] <= now:
            # **An answer already here is read before it is called missing**: this thread may have
            # been the late one, with more waiting than one read takes.
            self._poll(0.0, last=True)
        self._expire(now)

    def _feed(self, data: bytes) -> None:
        """Bytes read, cut into frames at each zero, and each frame taken. One that does not decode
        is named in the log: if it was an answer, its silence is the fault."""
        buffer = self._buffer
        buffer += data
        while True:
            end = buffer.find(0)
            if end < 0:
                break
            frame = bytes(buffer[:end + 1])
            del buffer[:end + 1]
            try:
                kind, _, fields = opened(frame)
            except Malformed as broken:
                self._malformed += 1
                if self._malformed <= 10:
                    self._note("malformed", why=broken.kind, frame=frame.hex())
                if broken.kind == "bad_version":
                    self._other_version(broken)
                continue
            if kind == SCALE:
                self._sampled(fields)
            elif kind == ACK:
                self._answered(fields[0], 0)
            elif kind == NACK:
                self._answered(fields[0], fields[1])
            elif kind == STATE:
                self._stated(fields[0], fields[1])
            elif kind == HELLO_ACK:
                self._greeted(fields)
        if len(buffer) > 4096:
            buffer.clear()

    def _greeted(self, fields: tuple) -> None:
        """`HelloAck` carries no sequence number: it answers the one greeting awaited (the note
        §1)."""
        for count in range(self._tail, self._head):
            slot = count % SLOTS
            if self._kinds[slot] == HELLO:
                self.device.update(proto=fields[0], fw=fields[1], board_rev=fields[2])
                self._kinds[slot], self._states[slot] = 0, _TAKEN

    def _other_version(self, broken: Malformed) -> None:
        """A frame of another version's header (the note §1: refuse it too)."""
        for count in range(self._tail, self._head):
            slot = count % SLOTS
            if self._kinds[slot] == HELLO:
                self._kinds[slot], self._states[slot] = 0, _LOST
                self._refused = True
                self._faulted("it speaks another protocol version: update it or wl-xcon, then "
                              "start wlx taskd again")

    def _answered(self, seq: int, reason: int) -> None:
        """**One answer, matched to its frame by its sequence number** (the note §3), whatever came
        before it. Welfare-critical (`docs/design/architecture.md`): it decides whether a dose was
        taken. Only an `Ack` read before the frame is declared missing says so; a refusal is a fault,
        and an answer after that changes nothing but the log."""
        slot = seq % SLOTS
        why = None
        with self._lock:
            kind = self._kinds[slot] if self._seqs[slot] == seq else 0
            now, arg = self._clock(), self._args[slot]
            if kind:
                self._kinds[slot] = 0
            if kind and kind != _LATE:
                owner = self._owner[slot]
                if reason:
                    why = f"it refused {_CALLED[kind]}: {_REFUSED[reason]}"
                    self._states[slot] = _LOST
                    if owner >= 0:
                        dose = self._doses[owner]
                        dose.why, dose.state = why, _LOST
                else:
                    self._states[slot] = _TAKEN
                    if owner >= 0:
                        self._doses[owner].state = _TAKEN
                        self._pulses_until = max(self._pulses_until, now) + arg * PULSE_S
                    elif kind == HEARTBEAT:
                        self._heard_at = self._sent[slot]
        if not kind:
            self._note("unasked", seq=seq, refused=REASONS.get(reason))
            return
        if kind == _LATE:
            self._note("late", seq=seq, refused=REASONS.get(reason), arg=arg,
                       after_s=now - self._sent[slot])
            return
        if why is not None:
            self._note("refused", sent=FRAMES[kind][0], arg=arg, refused=REASONS[reason])
            self._faulted(why)
        self._told.set()

    def _expire(self, now: float) -> None:
        """**Each answer past its threshold, declared missing** (the note §3), in the order sent: a
        fault, and a dose among them not known to have been taken. Welfare-critical
        (`docs/design/architecture.md`)."""
        while self._tail < self._head:
            slot = self._tail % SLOTS
            with self._lock:
                kind = self._kinds[slot]
                if kind and kind != _LATE:
                    if self._due[slot] > now:
                        return
                    why = f"it did not answer {_CALLED[kind]} within {self.answer_s:g} s"
                    self._kinds[slot], self._states[slot] = _LATE, _LOST
                    if self._owner[slot] >= 0:
                        dose = self._doses[self._owner[slot]]
                        dose.why, dose.state = why, _LOST
            if kind and kind != _LATE:
                self._note("unanswered", sent=FRAMES[kind][0], arg=self._args[slot],
                           seq=self._seqs[slot])
                self._faulted(why)
                self._told.set()
            self._tail += 1

    def _lost_all(self, why: str) -> None:
        """Every answer still awaited, lost with the port."""
        for count in range(self._tail, self._head):
            slot = count % SLOTS
            with self._lock:
                kind = self._kinds[slot]
                self._kinds[slot] = 0
                if kind and kind != _LATE:
                    self._states[slot] = _LOST
                    if self._owner[slot] >= 0:
                        dose = self._doses[self._owner[slot]]
                        dose.why, dose.state = why, _LOST
            if kind and kind != _LATE:
                self._note("unanswered", sent=FRAMES[kind][0], arg=self._args[slot],
                           seq=self._seqs[slot])
        self._tail = self._head
        self._told.set()

    def _stated(self, flags: int, light: int) -> None:
        """The bridge's `State`: a row when it changes. Disarmed while it should be armed is a
        heartbeat loss it has latched, or a restart; its witness line stuck is the pump's fault."""
        if flags != self._flags:
            self._note("state", light=LIGHTS[light],
                       **{flag: bool(flags & 1 << bit) for bit, flag in enumerate(FLAGS)})
        self._flags = flags
        if not flags & ARMED:
            self._doubted(min(self._clock(), self._heard_at + HEARTBEAT_TIMEOUT_S))
        if self._armed and not flags & ARMED:
            self._faulted("it turned its dose line off: it missed this computer's heartbeats, or "
                          "it restarted")
        self._witness = ("the pump's witness line stayed on too long: the pump is off, being "
                         "flushed or stuck" if flags & WITNESS_FAULT and self._wanted else None)

    def _sampled(self, fields: tuple) -> None:
        if self._sample_head - self._sample_tail >= SAMPLES:
            self.samples_lost += 1
            return
        self._sample.pack_into(self._samples, self._sample.size * (self._sample_head % SAMPLES),
                               self._clock(), self.run, *fields)
        self._sample_head += 1

    def _unheard(self) -> None:
        """A heartbeat about to be sent 1 s or more after the last the bridge answered: it has turned
        its dose line off since, whether or not this side still held it for on."""
        if self._clock() - self._heard_at >= HEARTBEAT_TIMEOUT_S:
            self._doubted(self._heard_at + HEARTBEAT_TIMEOUT_S)

    def _doubted(self, at: float) -> None:
        """**Doses the bridge had taken and may not have sent** by `at`, when it stopped (the note
        §4: a loss discards the pulses not started). They were acknowledged, so they are recorded as
        given; the log says how many the recorder's witness line must decide (XC-694)."""
        left = self._pulses_until - at
        if left > 0.0:
            self._note("in_doubt", doses=math.ceil(left / PULSE_S))
            self._pulses_until = at

    def _faulted(self, why: str) -> None:
        """**A failure, on either thread**: the dose line held for off, and a fault standing. Under the
        lock, so `_cycle` ends none it has not counted; never called with it held."""
        with self._lock:
            self._armed = False
            self._failures += 1
            said, self._said = self._said, why
            if self._fault is None:
                self._retry_at = self._clock()
                self._read = False
                self._fault = why
        if said != why:
            self._note("fault", why=why)

    def _gone(self, why: str) -> None:
        """The port lost under us."""
        self._doubted(self._clock())
        self._shut()
        self._lost_all(why)
        self._faulted(why)

    def _shut(self) -> None:
        self._usable = self._beating = self._armed = False
        with self._lock:
            fd, self._fd = self._fd, -1
        if fd >= 0:
            try:
                self._system.close(fd)
            except OSError:
                pass

    def _note(self, kind: str, **fields) -> None:
        """One row of the bridge's log, kept for the next boundary."""
        self._notes.append({"kind": kind, "at": self.wall(), "mono": self._clock(), **fields})


class Card:
    """**`dio.Card`'s first hardware form** (the module docstring): the sixteen code bits and their
    strobe, through the bridge. The kiosk wraps it in `codelog.Timed`, which logs each word with its
    monotonic send instant. **It has no other line**: the dose line is `Pump`'s alone, so `reward` is
    refused here, and the board has no stimulation line and gives no input to read."""

    def __init__(self, port: Port) -> None:
        self.port = port

    def emit(self, code: int) -> None:
        self.port.word(code)

    def reward(self, on: bool) -> None:
        raise Refused("the kiosk's bridge raises its own reward line with each dose, so nothing "
                      "else may: water is given through the pump, after it is charged")

    def stim_trigger(self) -> None:
        raise Refused("the kiosk's bridge has no stimulation line, so nothing was triggered")

    def read(self, line: int) -> bool:
        raise Refused(f"the kiosk's bridge reports no input line, so line {line} cannot be read")


class Pump:
    """**The kiosk's pump, through the bridge** (`welfare.Pump`; the module docstring).

    `calibrated` gives it the volume of one dose from the session's calibration snapshot; without it
    every dose is refused. `most` is the most doses one reward may be: a lane whose bounds allow more
    is refused as it opens.

    **Its dose time is the kiosk's figure, `0.05 + 0.2 N` s** (`calibrated`, from wl-juicer's kiosk
    note §4), which its `pace_s_per_dose` reports and the kiosk's pour wait uses; the chair rig's is
    `pour.DOSE_BASE_S + pour.DOSE_REVOLUTION_S * N`. Neither is measured (the final review's M-3;
    XC-806)."""

    most = QUEUE

    def __init__(self, port: Port) -> None:
        self.port = port
        self._counts: dict[float, int] = {}

    def calibrated(self, ml_per_dose: float, revolutions: int) -> None:
        """**One dose's volume, and wl-juicer's revolutions for it**, from the session's calibration
        snapshot: the volume of each count the bridge takes, as `welfare.dose_ml` computes it.
        Welfare-critical (`docs/design/architecture.md`): it is what a charged volume becomes a count
        by. And how long wl-juicer takes over a dose by its own design (the note §4: 250 ms at one
        revolution, 850 ms at four; unmeasured here)."""
        self._counts = {dose_ml(k, ml_per_dose): k for k in range(1, QUEUE + 1)}
        self.port.drained_every(0.05 + 0.2 * revolutions)

    def deliver(self, ml: float) -> None:
        """**`ml`, already charged, sent as its whole number of doses** (`Port.dose`).
        Welfare-critical (`docs/design/architecture.md`): `welfare.Welfare.deliver_doses` and
        `welfare.Ledger.give` call it after the charge, and nothing else does. The count is looked up
        among the volumes a whole number of doses makes, so `Failed` is raised, with nothing sent,
        for a volume that is none of them; it is never rounded."""
        k = self._counts.get(ml)
        if k is None:
            raise Failed(f"{ml:g} mL is not 1 to {QUEUE} whole doses of this session's calibration"
                         if self._counts else "the pump has no calibration, so no dose has a volume")
        self.port.dose(k)

    def ready(self, doses: float) -> str | None:
        """Why `doses` cannot be given now, or `None` (`Port.ready`)."""
        return self.port.ready(int(doses))

    def room(self) -> int:
        return self.port.room()

    def pouring_s(self) -> float:
        """**Seconds of pour still owed** (the reward structure's §12, item 11; `pour`): what wl-juicer,
        at the calibration's revolutions, has still to give of what it was sent, by its own design
        times (`Port._drained_at`), since the bridge cannot see its queue; 0.0 once given. Not
        welfare-listed: `pour` decides what is done with it. The pump's witness line (wl-touchtrain's
        protocol 2, XC-746) is what will say it from the pump itself."""
        owed = self.port._drained_at - self.port._clock()
        return owed if owed > 0.0 else 0.0

    @property
    def pace_s_per_dose(self) -> float | None:
        """wl-juicer's design time for one dose at the calibration's revolutions (`calibrated`), or
        `None` before a calibration gives one."""
        return self.port._dose_s or None

    @property
    def threaded(self) -> bool:
        """Whether time passes by itself: what writes each dose down first (`dosing.Recorded`) has a
        thread where the port has one."""
        return self.port._threaded

    def settle(self, wait: bool = True) -> tuple[str | None, ...]:
        """What became of each dose since the last `settle` (`Port.settle`)."""
        return self.port.settle(wait)

    def fault(self) -> str | None:
        """**What the pump's witness line says is wrong, or `None`**: a sentence already held, read
        in every frame. A fault of the bridge's own is the bridge's to say (`Port.fault`)."""
        return self.port.witness()


#: **How many scale samples wait before a boundary writes them**: one second's at the note's 250.
#: An engineering default, unmeasured.
SCALE_CHUNK = 250
#: How often a run of the scale gets a row in the session log, in seconds of its samples
#: (engineering default, unmeasured); a new lab day, a new run and the kiosk's end each give one too.
SCALE_ROW_S = 60.0


class ScaleLog:
    """**The scale's samples on disk, one file per lab day** (the design §5.4a: "logged ... as
    evidence of water received at the cage, per lab day"): `<sid>/kiosk/scale-YYYY-MM-DD.jsonl`.
    Each line is a stretch of one run with no index missing: its `process` and its `run`, which each
    process numbers from 1, so the two together name it; the monotonic instant that run's open was
    sent (`opened_mono`), the `first` index, the instants its first sample was read
    (`at`, `mono`), and the raw codes `ch0` and `ch1`, with `status` only where one is not 0. **A
    missing index always starts a new line**, so a run that cannot be aligned with the recorder's
    edges (the note §7) shows it.

    A `scale` row in the session log says what each file gained, at most once a minute of samples,
    so the session log, which a restart reads whole, stays small. Written at a boundary, never in a
    trial's frames. A write that fails keeps its lines for the next."""

    def __init__(self, directory: Path, port: Port, wall: Callable[[], float],
                 lab_day: Callable[[float], str], process: int) -> None:
        self.directory, self.port, self.wall, self.lab_day = Path(directory), port, wall, lab_day
        #: This process's number in the kiosk's logs, as the word log's rows carry it.
        self.process = process
        self._owed: list[tuple[str, str]] = []
        self._rows: list[dict] = []
        self._row: dict | None = None
        self._from = 0.0
        self._next: tuple | None = None
        self._lost = port.samples_lost

    def flush(self, final: bool = False) -> list[dict]:
        """The samples waiting, written once there are enough of them (or `final`), and the session
        log's rows now due. `OSError` from the disk."""
        if not self._owed and (final or self.port.samples_waiting() >= SCALE_CHUNK):
            self._gathered()
        while self._owed:
            name, text = self._owed[0]
            codelog.append_lines(self.directory / name, text)
            self._owed.pop(0)
        if final and self._row is not None:
            self._rows.append(self._said())
        rows, self._rows = self._rows, []
        return rows

    def _gathered(self) -> None:
        offset = self.wall() - self.port._clock()
        lines: dict[str, list[str]] = {}
        chunk: dict | None = None

        def ended() -> None:
            if chunk is not None:
                if not chunk["status"]:
                    del chunk["status"]
                lines.setdefault(chunk["lab_day"], []).append(json.dumps(chunk, sort_keys=True))

        day, day_until = None, -math.inf
        for sample in self.port.scale():
            at = sample.mono + offset
            if at >= day_until:
                # The day is asked once a second of samples: local midnight falls on a whole one.
                day, day_until = self.lab_day(at), math.floor(at) + 1.0
            follows = (day, sample.run, sample.index)
            if follows != self._next or chunk is None:
                ended()
                chunk = {"lab_day": day, "process": self.process, "run": sample.run, "opened_mono":
                         self.port.runs.get(sample.run), "first": sample.index, "at": at,
                         "mono": sample.mono, "ch0": [], "ch1": [], "status": {}}
            row = self._row
            if (row is None or row["lab_day"] != day or row["run"] != sample.run
                    or sample.mono - self._from >= SCALE_ROW_S):
                if row is not None:
                    self._rows.append(self._said())
                row = self._row = {"lab_day": day, "file": f"scale-{day}.jsonl",
                                   "process": self.process, "run": sample.run,
                                   "first": sample.index, "last": sample.index, "samples": 0,
                                   "missing": 0, "ch0_first": sample.ch0, "ch0_last": sample.ch0}
                self._from = sample.mono
                expected = (0 if self._next is None or self._next[1] != sample.run
                            else self._next[2])
            else:
                expected = row["last"] + 1
            row["missing"] += max(0, sample.index - expected)
            row["samples"] += 1
            row["last"], row["ch0_last"] = sample.index, sample.ch0
            if sample.status:
                chunk["status"][str(len(chunk["ch0"]))] = sample.status
            chunk["ch0"].append(sample.ch0)
            chunk["ch1"].append(sample.ch1)
            self._next = (day, sample.run, sample.index + 1)
        ended()
        self._owed.extend((f"scale-{day}.jsonl", "\n".join(text) + "\n")
                          for day, text in lines.items())

    def _said(self) -> dict:
        """The stretch's row for the session log, with the samples lost since the last for want of
        room."""
        row, self._row = self._row, None
        lost, self._lost = self.port.samples_lost - self._lost, self.port.samples_lost
        row["lost"] = lost
        return row
