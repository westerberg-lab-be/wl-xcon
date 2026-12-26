"""Gaze ingest: OpenIrisDPI's UDP protocol, parsed and made stale-aware.

**Protocol verified 2026-09-01** against the client that ships in the OpenIrisDPI
repository (`PythonUDP/openiris_udp_client.py`): send the literal string
`WAITFORDATA` to UDP port 9003 and receive a JSON object with `Left` and `Right`,
each carrying `FrameNumber`, `Pupil.Center.{X,Y}`, `Pupil.Size.{Width,Height}` and a
`CRs` list whose index 0 is the first Purkinje image and index 3 the fourth.

Three things this module exists to get right, none of which is parsing:

**The gaze signal is P1 minus P4.** Both Purkinje images move with the eye and with
the camera relative to the head, so either alone confounds rotation with translation.
Their difference cancels translation to first order, which is the whole of what buys
DPI its arcminute precision. Using the pupil centre would throw that away while still
producing entirely plausible numbers.

**Timestamps are local.** The protocol is poll-based and carries no clock we can
trust, so a sample is stamped when it arrives here. Offline reconstruction against
the camera's shared sync line stays the timing ground truth (S3); this is for the
trial loop, which needs to know how old its information is, not what time it is.

**Staleness has a ceiling and a floor.** P6: ~2% of OpenIrisDPI frames take >= 10 ms,
worst measured ~50 ms. A tracker reporting loss on the first late frame reports loss
constantly; one that never reports it hands the loop a position the eye left long ago.

**Each eye is judged on its own** (the eye-calibration block's design §5; EYE-15's revision of
2026-12-12): an eye's reading is valid or lost, with why (`WHY`) and who said so, and one lost eye
leaves the other in use. Until then one eye's fault made the whole datagram no sample. **Only an
unreadable datagram is no sample**: one that is not JSON, or no JSON object. One that reads is
always a `Sample`, even with both eyes lost, which the tracker counts dropped.

**A tracker's own mark is used as sent** (`_mark`): an eye's `"Validity"`, an object
`{"Valid": bool, "Reason": str, "Method": str}`. Our own tracker's message does not exist yet, so
the form is this build's and `_mark` alone reads it. An eye marked valid is lost only when its
gaze is no number to use.

**Without a mark, as from OpenIris, validity is inferred here, in `parse`, and nowhere later**: an
eye is lost when a part of it is missing, when a number the rule reads is not finite, when its
pupil's width or height is 0, or when a P1 or P4 coordinate is exactly 0. It is wl-preproc's rule
for OpenIris's recordings (`wl_xsavefile.eye.ohdpi`), less its quality figure, which the message
does not carry. The simulated eye and the demo's mouse send P4 and the pupil's center at exact
zeros without a datagram, so a zero rule any further in would lose them always. **Never
"blink"**: OpenIris does not tell a blink from a lost P4. **UNVERIFIED on the live message**: what
OpenIris sends when tracking fails on one eye is not documented in the material read, so the rule
is confirmed at the bench (V3) before this runs on an animal.

**A gaze value that is not finite loses its eye** (the controller's ruling of 2026-11-06, on the
definitions the PI agreed that day in wl-preproc's session: "Lost: no measurement, or none to
trust ... a value that is not a number"): a Purkinje image read as `NaN`, `Infinity` or
`-Infinity`, which Python's `json.loads` accepts as bare tokens, or two images whose difference,
P1 - P4, is not finite though both are numbers (the review of d932cb3, its I3). Judged here, where
the datagram's numbers first become floats and before anything does arithmetic on them, so nothing
downstream (the map, a window's angle, the saccade detector's directions, where an infinity raised
mid-session) ever sees one. The pupil's center, which nothing reads, is not judged.

**`parse` never raises** (the controller's ruling of 2026-11-06, on the same review's I1: nothing
from the tracker may raise mid-trial): a failure to read one eye -- a frame number that is no
integer, an integer too large for a float -- loses that eye, and any failure to read the datagram
-- an integer of more digits than Python reads, nesting too deep to read -- makes it no sample,
counted dropped. `Tracked.display` and `UdpSource.poll` call it every frame, and each of those
raised there, ending the session.
"""

from __future__ import annotations

import json
import math
import socket
import threading
import time
from dataclasses import dataclass, field, replace

#: Verified from the shipped client: base port 9000 plus 3.
PORT = 9003
REQUEST = b"WAITFORDATA"

#: Indices into `CRs`. Named, because `CRs[3]` at a call site is a magic number in
#: the one calculation that must not be wrong.
_P1 = 0
_P4 = 3


#: **Why an eye is lost**, `""` for one that is not. `"blink"` and `"P4 lost"` are a tracker's to
#: say and never inferred; a tracker's reason outside this list reads `"other loss"`; `"map"` is
#: the gaze world's, for a reading its map takes past a float's range (`gaze.Tracked`).
WHY = ("", "missing", "not finite", "no pupil", "no P1", "no P4", "blink", "P4 lost", "other loss",
       "map")

#: A lost eye's images and pupil: no number, so one read by mistake can pass for no position.
_NOWHERE = (math.nan, math.nan)


@dataclass(frozen=True, slots=True)
class EyeReading:
    """One eye, in camera pixels, valid or lost. Nothing here is in degrees yet.

    **Valid unless said otherwise**, whatever its numbers: only `parse` infers a loss (the module
    docstring)."""

    #: The camera's frame number, -1 where it was not read.
    frame: int
    pupil: tuple[float, float]
    pupil_area: float
    p1: tuple[float, float]
    p4: tuple[float, float]
    valid: bool = True
    #: Why it is lost, one of `WHY`; `""` while valid.
    why: str = ""
    #: How the tracker found the eye, in its own word; `"dpi"`, P1 minus P4, where it sends none.
    method: str = "dpi"
    #: Who judged it: `"tracker"`, by its mark, or `"inferred"`, by this rig.
    said_by: str = "inferred"

    def dpi(self) -> tuple[float, float]:
        """The dual-Purkinje difference: the translation-cancelled gaze signal."""
        return (self.dpi_x(), self.dpi_y())

    def dpi_x(self) -> float:
        """`dpi`'s horizontal component, P1 minus P4, without the pair: what the trial loop's map
        conversion reads every frame (`gaze.Tracked.gaze`, XC-414)."""
        return self.p1[0] - self.p4[0]

    def dpi_y(self) -> float:
        """`dpi`'s vertical component, P1 minus P4, without the pair."""
        return self.p1[1] - self.p4[1]


def lost(why: str, said_by: str = "inferred", frame: int = -1) -> EyeReading:
    """An eye with no reading to use, and why (`WHY`): its images no numbers."""
    return EyeReading(frame, _NOWHERE, math.nan, _NOWHERE, _NOWHERE, False, why, "dpi", said_by)


@dataclass(frozen=True, slots=True)
class SourceFacts:
    """**What a gaze source says of itself**, saved with every map made on it: a map belongs to the
    tracker, the speed and the optical setup it was made on. `None` is "not stated"."""

    name: str
    #: Images a second.
    speed_hz: float | None = None
    #: The id of its cameras' and lights' arrangement, which changes when one of them moves.
    optical_setup: str | None = None
    #: What its raw signal is. `CR1 - CR4`, P1 minus P4, is all wl-preproc accepts.
    raw_definition: str = "CR1 - CR4"
    #: The least and greatest raw value it can send, on either axis.
    raw_range: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True)
class Sample:
    """A binocular reading, each eye valid or lost, stamped when it arrived here."""

    at: float
    left: EyeReading
    right: EyeReading


def _mark(struct: dict) -> tuple[bool, str, str] | None:
    """**The tracker's own word on one eye**: valid or not, why not, and its method; or `None` where
    it sent none, as OpenIris never does. The one reader of `"Validity"` (the module docstring). A
    mark that does not say valid or not in a JSON boolean is one this rig cannot read, so the eye
    is lost rather than judged over the tracker's head."""
    mark = struct.get("Validity")
    if mark is None:
        return None
    if not isinstance(mark, dict):
        return (False, "other loss", "dpi")
    method = mark.get("Method")
    if not isinstance(method, str):
        method = "dpi"
    valid = mark.get("Valid")
    if valid is True:
        return (True, "", method)
    why = mark.get("Reason")
    if valid is not False or not why or why not in WHY:
        why = "other loss"
    return (False, why, method)


def _frame_of(struct: dict) -> int:
    """A lost eye's frame number, or -1 where it has none that reads."""
    try:
        return int(struct["FrameNumber"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return -1


def _eye(struct: object) -> EyeReading:
    """One eye of a datagram: its reading, or `lost` with why.

    Strict rather than forgiving: a partially parsed eye would flow into a gaze
    window as a confident position derived from missing data.
    """
    if not isinstance(struct, dict):
        return lost("missing")
    mark = _mark(struct)
    if mark is not None and not mark[0]:
        return replace(lost(mark[1], "tracker", _frame_of(struct)), method=mark[2])
    try:
        pupil = struct["Pupil"]
        center = pupil["Center"]
        size = pupil["Size"]
        crs = struct["CRs"]
        p1 = (float(crs[_P1]["X"]), float(crs[_P1]["Y"]))
        p4 = (float(crs[_P4]["X"]), float(crs[_P4]["Y"]))
        width = float(size["Width"])
        height = float(size["Height"])
        at = (float(center["X"]), float(center["Y"]))
        number = struct["FrameNumber"]
        if isinstance(number, float) and not math.isfinite(number):
            return lost("not finite")
        frame = int(number)
    except OverflowError:
        # An integer too large for a float.
        return lost("not finite", frame=_frame_of(struct))
    except (KeyError, TypeError, ValueError, IndexError):
        return lost("missing", frame=_frame_of(struct))
    if not (math.isfinite(p1[0] - p4[0]) and math.isfinite(p1[1] - p4[1])):
        # The gaze signal not finite (the module docstring): so whenever either image's coordinate
        # is not, since an infinity or a NaN in a difference leaves one there, and when two finite
        # images are too far apart for their difference. A tracker's mark cannot make it usable.
        return lost("not finite", frame=frame)
    if mark is None:
        why = _inferred(p1, p4, width, height)
        if why:
            return lost(why, frame=frame)
    return EyeReading(
        frame=frame,
        pupil=at,
        pupil_area=width * height,
        p1=p1,
        p4=p4,
        method="dpi" if mark is None else mark[2],
        said_by="inferred" if mark is None else "tracker",
    )


def _inferred(p1: tuple[float, float], p4: tuple[float, float], width: float,
              height: float) -> str:
    """**Why an unmarked eye is lost**, or `""`: the rule the module docstring states, for an eye
    whose gaze signal is finite."""
    if not (math.isfinite(width) and math.isfinite(height)):
        return "not finite"
    if width == 0.0 or height == 0.0:
        return "no pupil"
    if p1[0] == 0.0 or p1[1] == 0.0:
        return "no P1"
    if p4[0] == 0.0 or p4[1] == 0.0:
        return "no P4"
    return ""


def parse(payload: str | bytes, at: float) -> Sample | None:
    """A datagram into a sample, each eye valid or `lost`, or `None` if it was not one.

    **Never raises.** UDP truncates and loses packets by design, and a parse error
    reaching the frame loop would end a session for something the protocol does
    routinely. A bad datagram is a dropped frame, which the staleness policy already
    knows how to survive. **Whatever fails in reading it** (the module docstring): every
    exception, not the ones foreseen, since each one not foreseen raised mid-trial.
    """
    try:
        return _parsed(payload, at)
    except Exception:  # noqa: BLE001 -- any failure to read a datagram makes it no sample
        return None


def _parsed(payload: str | bytes, at: float) -> Sample | None:
    """`parse`'s reading, which may raise on a datagram it cannot read."""
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8")
    struct = json.loads(payload)
    if not isinstance(struct, dict):
        return None
    return Sample(at=at, left=_eye(struct.get("Left")), right=_eye(struct.get("Right")))


@dataclass
class Tracker:
    """The latest gaze, and how old it is.

    Hold-last with a ceiling. The loop asks `state` rather than reading `latest`
    directly, so "is this information still worth acting on" is decided in one place
    -- the same reasoning that keeps `Entered`, `Exited` and `Hold` in the trial loop
    rather than in each world.
    """

    #: How long a sample stays actionable. Default 50 ms: the OpenIrisDPI paper's
    #: reported worst frame time, a placeholder until V3(a), so an ordinary stall is
    #: survived and a real dropout is not.
    staleness: float = 0.05
    #: The newest sample with an eye to use, the other perhaps lost.
    latest: Sample | None = None
    #: **How many polls gave a sample with an eye to use**, which became `latest`.
    received: int = 0
    #: **How many polls gave none**: no datagram, one `parse` could not read, or one with both eyes
    #: lost, by `parse` or by their maps (`gaze.Tracked.display`): `latest` is held through it
    #: under `staleness`.
    dropped: int = 0
    #: **The newest sample whose left eye is valid, whose right is, and whose both are**: an eye is
    #: held from its own last reading, and the two together from the last sample that had both.
    last_left: Sample | None = None
    last_right: Sample | None = None
    last_both: Sample | None = None

    def accept(self, sample: Sample | None) -> None:
        if sample is None or not (sample.left.valid or sample.right.valid):
            self.dropped += 1
            return
        self.received += 1
        self.latest = sample
        if sample.left.valid:
            self.last_left = sample
            if sample.right.valid:
                self.last_both = sample
        if sample.right.valid:
            self.last_right = sample

    def fresh(self, sample: Sample | None, at: float) -> bool:
        """Whether `sample` may still be acted on at `at`: younger than `staleness`."""
        return sample is not None and (at - sample.at) < self.staleness

    def held(self, which: str, at: float) -> EyeReading | None:
        """That eye's last valid reading while it is younger than `staleness`, else `None`."""
        if which == "left":
            return self.last_left.left if self.fresh(self.last_left, at) else None
        if which == "right":
            return self.last_right.right if self.fresh(self.last_right, at) else None
        raise ValueError(f"{which!r} is not an eye; expected 'left' or 'right'")

    def state(self, at: float) -> str:
        """`"ok"` while either eye is tracked, else `"lost"`.

        Lost before the first sample, never centred: a tracker reporting (0, 0) at
        startup puts gaze exactly on a fixation point nobody is looking at, and the
        trial would score a hold against an empty chair.
        """
        return "ok" if self.fresh(self.latest, at) else "lost"


@dataclass
class Replay:
    """Recorded payloads, played back as a peer of the real socket.

    S11 §2 asks for replayed recordings rather than synthetic traces, and the reason
    is this module: a synthetic trace exercises the parser against exactly the
    assumptions that wrote it, so it can only confirm them.
    """

    payloads: list[tuple[float, str]]
    _index: int = field(default=0, repr=False)

    def poll(self, at: float) -> Sample | None:
        if self._index >= len(self.payloads):
            return None
        _offset, payload = self.payloads[self._index]
        self._index += 1
        return parse(payload, at)


@dataclass
class UdpSource:
    """The real tracker. Poll-based, so this asks and waits rather than listening.

    A timeout rather than a blocking read: the frame loop must return whether or not
    the tracker answered, because a display that stops flipping because the eye
    tracker went quiet is a worse failure than a stale gaze sample.
    """

    host: str = "127.0.0.1"
    port: int = PORT
    timeout: float = 0.002
    _socket: socket.socket | None = field(default=None, repr=False)
    #: OpenIris's message states neither its speed nor its optical setup.
    facts: SourceFacts = SourceFacts("OpenIris")

    def open(self) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.settimeout(self.timeout)

    def close(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    def poll(self, at: float) -> Sample | None:
        if self._socket is None:
            raise RuntimeError("UdpSource.poll before open()")
        try:
            self._socket.sendto(REQUEST, (self.host, self.port))
            payload, _ = self._socket.recvfrom(65535)
        except (OSError, socket.timeout):
            return None
        return parse(payload, at)


class BadSource(ValueError):
    """A gaze source's name that cannot be read (`named`): its message is the sentence the start
    stops with."""


#: What a source's name looks like, said in every refusal of one.
SOURCE_FORM = "openiris:HOST[:PORT]"


class Newest:
    """**A thread that polls a gaze source and keeps its newest sample**, so a frame never waits on
    the tracker (the eye-calibration block's design §5; its plan's Task 9).

    A source's `poll` may wait: `UdpSource` asks and waits up to its timeout, and a stalled one
    waits as long as it likes. In a frame that would be the display not flipping because the eye
    tracker went quiet, so this thread does all the waiting and a frame only reads what it left.

    **`poll(at)` is what a frame calls, in place of the source's.** It never waits, locks or raises,
    and allocates nothing: it gives the newest sample **once**, stamped `at` (the frame's time, the
    clock `gaze.Tracked` judges staleness on, never the thread's), and `None` until a newer one has
    come, which the tracker holds through under its staleness. A sample the thread has published is
    the frame's alone from then on, so stamping it in place is the one write to it, made once
    (`object.__setattr__`, since a `Sample` is frozen: a copy would be an allocation a frame
    makes). Five samples between two polls give the fifth, then `None`: the first four are never
    shown, which is the point of "newest". One published between two trials is given on the next
    trial's first frame as that frame's, so it can be older than it says, by no more than the
    tracker went without a newer one; the next sample, or the staleness limit, corrects it.

    **A source that fails is a lost signal, never an exception** in a frame: its error ends the
    thread, `error` says what it was, and `poll` gives `None` from then on, which the trial ends
    `TRACKER_LOST` under its own tolerance.

    `close()` ends the thread and closes the source. **The interface is this small on purpose**
    (the PI, 2026-12-13: the trial loop will move to a compiled engine one day): this is the model
    of that engine's eye input, one writer, one reader, the newest value and nothing else.

    `facts` is what the source says of itself (`SourceFacts`), a session's `eye_facts`."""

    #: How long the thread rests after a poll that gave nothing, seconds, so a source that
    #: answers at once with nothing (a replay at its end) is not spun on.
    IDLE_S = 0.0005
    #: How long `close` waits for the thread, seconds, for a source whose poll is blocked.
    JOIN_S = 2.0

    def __init__(self, source, facts: SourceFacts | None = None, *,
                 clock=time.perf_counter, idle_s: float | None = None) -> None:
        self.source = source
        # A source that says nothing of itself, or says `None`, is still a tracker with gaze.
        self.facts = facts or getattr(source, "facts", None) or SourceFacts("tracker")
        #: The error that ended the thread, or `None` while it runs or was closed.
        self.error: BaseException | None = None
        #: How many samples the thread has published, and how many a frame has taken.
        self.published = 0
        self.taken = 0
        self._clock = clock
        self._idle = self.IDLE_S if idle_s is None else idle_s
        self._newest: Sample | None = None
        self._given: Sample | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="eye-poll", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        source = self.source
        stop = self._stop
        try:
            while not stop.is_set():
                sample = source.poll(self._clock())
                if sample is None:
                    stop.wait(self._idle)
                    continue
                self._newest = sample
                self.published += 1
        except BaseException as fault:  # noqa: BLE001 -- nothing a source does may reach a frame
            self.error = fault

    @property
    def alive(self) -> bool:
        """Whether the thread is still polling."""
        return self._thread.is_alive()

    def poll(self, at: float) -> Sample | None:
        """The newest sample not yet given, stamped `at`, else `None`. Never waits (a frame)."""
        sample = self._newest
        if sample is None or sample is self._given:
            return None
        self._given = sample
        self.taken += 1
        object.__setattr__(sample, "at", at)
        return sample

    def close(self) -> None:
        """End the thread, then close the source (freeing its port). Once or again."""
        self._stop.set()
        self._thread.join(self.JOIN_S)
        closer = getattr(self.source, "close", None)
        if closer is not None:
            closer()


def source_address(text: str) -> tuple[str, int]:
    """**The host and port a gaze source's name gives**, `openiris:HOST[:PORT]` (port 9003 by
    default), checked and nothing opened. A name that cannot be read is `BadSource`, whose message
    is the sentence to stop the start with: the kind (`openiris` is the only one), a host with no
    space or slash in it, a port from 1 to 65535."""
    kind, colon, rest = text.partition(":")
    if kind == "xgaze":
        raise BadSource(
            f"refused: --eye-source {text!r}: wl-xgaze's samples are not read in a session yet. They are "
            f"once its commands for the eye lamp are built and reached (XC-971)")
    if not colon or kind != "openiris":
        raise BadSource(
            f"refused: --eye-source {text!r} is not a gaze source; the form is {SOURCE_FORM}, "
            f"and openiris is the only kind")
    host, colon, port_text = rest.partition(":")
    if not host or any(c.isspace() or c in "/\\@" for c in host):
        raise BadSource(
            f"refused: --eye-source {text!r} names no host the form {SOURCE_FORM} can read")
    port = PORT
    if colon:
        if not (port_text.isascii() and port_text.isdigit()) or not 1 <= int(port_text) <= 65535:
            raise BadSource(
                f"refused: --eye-source {text!r} gives the port {port_text!r}, which is not a whole "
                f"number from 1 to 65535")
        port = int(port_text)
    return host, port


def named(text: str) -> Newest:
    """**A gaze source from its name on the command line** (`source_address`), opened and polled
    by a thread (`Newest`)."""
    host, port = source_address(text)
    source = UdpSource(host=host, port=port)
    source.open()
    return Newest(source, source.facts)
