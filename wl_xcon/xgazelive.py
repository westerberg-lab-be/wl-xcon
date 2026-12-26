"""**wl-xgaze's live samples, read** (XC-971; its format version 1, `docs/contracts/live-sample.md` at its
`f3cba6b`, read 2026-12-25): both eyes at each image pulse, with a mark for each eye on whether it is
certain which pulse its picture belongs to (`pulse_mark`; the PI, 2026-12-25: a trial goes on, is scored,
and is marked).

**No session reads this yet**: `--eye-source` refuses it by name until wl-xgaze's commands of its part 7
are built (`eye.source_address`). It is built so that the mark's way to the trial's line can be held to
their own examples: `LiveSource` polled by `eye.Newest`'s thread, never by a frame.

A message is taken whole or refused whole, as theirs is. Standard library only."""

from __future__ import annotations

import math
import socket
import struct
from dataclasses import dataclass

from .eye import EyeReading, Sample, SourceFacts, lost

MAGIC, VERSION = b"XEYE", 1
_HEADER = struct.Struct("<4sHBB3HHIIH2x2fIq")
_SAMPLE = struct.Struct("<QqIHBB")
_EYE = struct.Struct("<4B4f2f4f2fB3x")
_SAMPLE_BYTES = _SAMPLE.size + 2 * _EYE.size
#: The most samples in a message; and the most messages taken at one poll, so that a flood cannot keep the
#: thread (an engineering default).
MOST, AT_ONCE = 5, 32
#: The flag that every pulse in the sample is certain and its clock trusted.
CLOCK_SURE = 2
CERTAIN, IN_DOUBT = 1, 2
#: Their mark of an eye's fine signal, as `eye.WHY` says it. A pupil lost beside a good fine signal loses
#: nothing here.
_WHY = {1: "blink", 2: "no P1", 3: "P4 lost", 4: "no pupil", 5: "other loss", 6: "other loss",
        7: "missing"}


#: The marks that concern the whole eye.
_WHOLE = (1, 2, 5, 7)


class BadMessage(ValueError):
    """Not one whole message of this format."""


@dataclass(frozen=True, slots=True)
class Pulse:
    """One image pulse: both eyes as they may be used, and which of them are used with their pulse in
    doubt."""

    run: int
    pulse: int
    left: EyeReading
    right: EyeReading
    doubted: tuple[bool, bool]


def use_of(flags: int, mark: int) -> str:
    """**What an eye's `pulse_mark` allows** (their table "How it is read"): `use` it, `mark` it as used in
    doubt, or `no`."""
    if flags & CLOCK_SURE or mark == CERTAIN:
        return "use"
    return "mark" if mark == IN_DOUBT else "no"


def _eye(payload: bytes, at: int, pulse: int, flags: int) -> tuple[EyeReading, bool]:
    values = _EYE.unpack_from(payload, at)
    (fine, coarse, said_by, lamp, fx, fy, cx, cy, sure, coarse_sure, _, _, _, _, x, y, mark) = values
    if fine > 7 or coarse > 7 or said_by not in (1, 2) or lamp == 0 or said_by == 2 and 1 in (fine, coarse):
        raise BadMessage("a mark, or who said it, is none of the format's")
    if any(map(math.isinf, values)) or not (0.0 <= sure <= 1.0 and 0.0 <= coarse_sure <= 1.0):
        raise BadMessage("a number is outside its limits")
    for signal, numbers in ((fine, (fx, fy)), (coarse, (cx, cy))):
        if [math.isfinite(one) for one in numbers] != [signal == 0] * 2:
            raise BadMessage("an eye's mark and its numbers disagree")
        if signal in _WHOLE and (0 in (fine, coarse) or math.isfinite(x) or math.isfinite(y)):
            raise BadMessage("a mark of the whole eye stands beside a position")
    said, frame = "tracker" if said_by == 1 else "inferred", pulse & 0x7FFFFFFFFFFFFFFF
    if fine:
        return lost(_WHY[fine], said, frame), False
    use = use_of(flags, mark)
    if use == "no":
        return lost("other loss", said, frame), False
    pupil = (x + cx, y + cy) if coarse == 0 else (math.nan, math.nan)
    return EyeReading(frame, pupil, math.nan, (x, y), (x - fx, y - fy), said_by=said), use == "mark"


def read(payload: bytes) -> list[Pulse]:
    """A message's pulses, newest first; `BadMessage` where it is not one whole message."""
    if len(payload) < _HEADER.size:
        raise BadMessage("shorter than a header")
    magic, version, count, tracker, *_ = header = _HEADER.unpack_from(payload)
    if magic != MAGIC or version != VERSION or not 1 <= count <= MOST or tracker not in (1, 2):
        raise BadMessage("not this format")
    if len(payload) != _HEADER.size + count * _SAMPLE_BYTES:
        raise BadMessage("its length is not its count's")
    found, before = [], None
    for index in range(count):
        at = _HEADER.size + index * _SAMPLE_BYTES
        pulse, _mid, _error, _gap, barcode, flags = _SAMPLE.unpack_from(payload, at)
        if barcode > 2 or before is not None and pulse >= before:
            raise BadMessage("its samples are not newest first")
        before = pulse
        left, left_doubted = _eye(payload, at + _SAMPLE.size, pulse, flags)
        right, right_doubted = _eye(payload, at + _SAMPLE.size + _EYE.size, pulse, flags)
        found.append(Pulse(header[9], pulse, left, right, (left_doubted, right_doubted)))
    return found


class LiveSource:
    """**The samples as they come to a port of this computer**, for `eye.Newest`'s thread. `poll` takes
    all that is there and gives the newest; **`doubted` counts each eye's pulses that were used in
    doubt**, those that no frame ever saw too. The numbers only rise, and one thread writes them, so a
    trial compares them at its start and its end with no lock."""

    #: How long one poll waits, so that the thread can end.
    WAIT_S = 0.05

    def __init__(self, port: int, host: str = "127.0.0.1"):
        self.facts = SourceFacts("wl-xgaze")
        self.doubted = (0, 0)
        #: Messages that could not be read.
        self.refused = 0
        #: The newest run and pulse taken; and the run before it, of which nothing more is.
        self._last: tuple[int, int] | None = None
        self._over: int | None = None
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.bind((host, port))
        self.port = self._socket.getsockname()[1]

    def poll(self, at: float) -> Sample | None:
        newest = None
        self._socket.settimeout(self.WAIT_S)
        for _ in range(AT_ONCE):
            try:
                payload = self._socket.recv(2048)
            except OSError:
                break
            self._socket.settimeout(0.0)
            try:
                pulses = read(payload)
            except BadMessage:
                self.refused += 1
                continue
            for one in reversed(pulses):  # The oldest first: up to four came before, in case one was lost.
                last = self._last
                if one.run == self._over or last is not None and last[0] == one.run and one.pulse <= last[1]:
                    continue
                if last is not None and last[0] != one.run:
                    self._over = last[0]
                self._last = one.run, one.pulse
                self.doubted = tuple(n + d for n, d in zip(self.doubted, one.doubted))
                newest = one
        return None if newest is None else Sample(at, newest.left, newest.right)

    def close(self) -> None:
        self._socket.close()
