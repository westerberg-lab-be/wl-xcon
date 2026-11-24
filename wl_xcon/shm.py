"""The rig service's side of the display's shared-memory region (ADR-0013).

The display process (`display/`, `wlx-display`) makes the region at `PATH` and refreshes; the rig
service maps it with `Region.attach`, publishes a layout into one of two slots when the screen's layout
changes (`publish_layout`), writes each frame's number and live numbers into the seqlock block
(`live`, `write_frame`), waits on the display's tick (`wait_tick`), reads back what each refresh showed
(`read_reports`) and watches the heartbeat (`heartbeat_ns`). `display/shm/` (`wlx_shm`) is the other
side, and `tests/test_display_region.py` holds the two to one layout through the test peer `wlx-peer`.

**Linux on x86-64 only.** Python has no atomics, so this writer relies on x86-64's total store order.
**Every word the protocol orders** -- a frame block's sequence and head, a layout slot's generation and
length -- **is one aligned 8-byte store** through a `memoryview` cast (one `mov`), and
another core sees those in program order. **The bulk copies between them are not word stores**: a
layout's bytes into its slot (`publish_layout`) and the live numbers into the frame block
(`write_frame`) are each one `memoryview` assignment, a `memcpy`, which glibc may do with vector stores
or a fast string store (`rep movsb`), whose stores within the one copy may complete out of order. The
protocol holds because each copy sits between discrete 8-byte stores of the sequence (or the slot's
generation): the reader takes nothing until the store after the copy, and checks the one before it
again. That is the pattern Intel's manual gives for fast string stores, a discrete semaphore written
after the string operation (Intel SDM Vol. 3, "Fast-String Operation and Out-of-Order Stores"; cited
from the whole-build review of 2026-11-24, UNVERIFIED against the current manual). ADR-0013; the plan's
Call 1. On any other platform or architecture `Region.attach` and `Region.create` refuse with
`Unsupported`. The module
itself imports everywhere: its layout arithmetic is platform-neutral, and `wl_xcon/display.py`'s no-op
display runs on every computer.

**One client at a time**: `attach` takes an exclusive, non-blocking `flock` and writes its process id
into the region's client line; a second client is refused with a sentence naming the holder.

**The mode section** (`SCHEMA` 2; build E's Task 7): the display writes the output's mode into the
region before renaming it into place (`wlx_shm::Mode`), and `attach` reads it back and holds it to
this build's form (`Region.mode`, what `display.Display.mode()` reads). A region of `SCHEMA` 1 has
none, and is refused with both schemas in the sentence.

**Per frame** (`write_frame`, `wait_tick`) nothing is kept: every buffer is made at `attach`, the live
numbers are staged in `live()`, preallocated, and copied into the block in one `memoryview` assignment.
"""

from __future__ import annotations

import ctypes
import dataclasses
import errno
import fcntl
import mmap
import os
import platform
import stat
import time
from dataclasses import dataclass

import numpy as np

MAGIC = b"WLXDISP\0"
SCHEMA = 2
PATH = "/dev/shm/wlx-display"

#: Each item's live numbers, in order, f64 each: the `screen.Item` fields that change frame to frame
#: (`at_left`, `at_right`, `orientation`, `opacity`) and a `ResolvedGrating`'s `phase`. `wlx_shm`'s
#: `LIVE_FIELDS` is the same list.
LIVE_FIELDS: tuple[str, ...] = (
    "at_left_x", "at_left_y", "at_right_x", "at_right_y", "orientation", "opacity", "phase")

HEADER_BYTES = 256
#: Every section starts on its own cache line.
LINE = 64
#: The region's size is a whole number of pages.
PAGE = 4096
#: One report: its sequence and seven numbers.
REPORT_BYTES = 64
#: The seconds of refreshes the report ring holds (ADR-0013, the builder's choice): the rig service
#: reads it between frames, and 4 s leaves room for a between-trials pause not yet measured.
RING_SECONDS = 4

#: **The mode section** (ADR-0013, `SCHEMA` 2), right after the header: a line of numbers, then five
#: texts of `MODE_TEXT_STRIDE` bytes each, their length (u64) and up to `MODE_TEXT_BYTES` of UTF-8.
#: `wlx_shm`'s `MODE_BYTES` and `mode` are the same.
MODE_TEXT_STRIDE = 256
MODE_TEXT_BYTES = MODE_TEXT_STRIDE - 8
MODE_BYTES = 64 + 5 * MODE_TEXT_STRIDE
# The mode section's fields: byte offsets inside it.
_M_WIDTH_PX, _M_HEIGHT_PX, _M_BITS, _M_FLAGS, _M_VARIABLE_REFRESH, _M_TEXTS = 0, 8, 16, 24, 32, 64
#: The texts' order (`wlx_shm::mode::TEXT_ORDER`); the panel's length 0 is no identity reported.
MODE_TEXTS = ("format", "output_table", "gpu", "driver", "panel")
_M_DITHERED, _M_PRESENT_TIMING, _M_DEVELOPMENT = 1 << 0, 1 << 1, 1 << 2
_M_FLAGS_KNOWN = _M_DITHERED | _M_PRESENT_TIMING | _M_DEVELOPMENT
#: Variable refresh, as the section says it: off, on, not known.
_M_VRR = {0: False, 1: True, 2: None}

#: **What a region made by a test peer says of its mode** (`Region.create`'s default, as
#: `wlx_shm::Mode::unreported`): nothing reported, `"unreported"` for each text. Every field of
#: `display.Mode` but the refresh, which is the header's.
PEER_MODE = {
    "width_px": 0, "height_px": 0, "format": "unreported", "bits": 0, "dithered": False,
    "variable_refresh": None, "panel": None, "present_timing": False, "development": False,
    "output_table": "unreported", "gpu": "unreported", "driver": "unreported",
}

#: The report flags' bits (`wlx_shm::flags` has the same).
LATE = 1 << 0  #: the frame block was not new in time, so the previous content repeated
NO_TIMING = 1 << 1  #: no first-pixel time (no `VK_EXT_present_timing`)
FLIP = 1 << 2  #: the flip patch's state at this refresh
TASK = 1 << 3  #: the task patch's state at this refresh
IDLE = 1 << 4  #: the rig service was not streaming (between trials, paused)
QUIET = 1 << 5  #: the rig service had gone quiet, so the background was shown
#: the report's generation's layout was refused (it did not decode, or the drawer would not pack it),
#: so the refresh was drawn black; the display's sentence is on its stderr (build E's whole-build
#: review, I1): `display.Display.wait` faults the trial on it
REFUSED = 1 << 6

# The header's fields: byte offsets.
_H_MAGIC, _H_SCHEMA, _H_HEADER_BYTES, _H_REGION_BYTES, _H_INSTANCE = 0, 8, 12, 16, 24
_H_SLOT_BYTES, _H_MAX_ITEMS, _H_LIVE_FIELDS, _H_RING_LEN, _H_REFRESH_MHZ = 32, 40, 48, 56, 64
#: The header's section offsets, in its order, by `Layout` field.
_H_OFFSETS = (
    (72, "client_offset"), (80, "slot0_offset"), (88, "slot1_offset"), (96, "frame_offset"),
    (104, "live_offset"), (112, "tick_offset"), (120, "heartbeat_offset"), (128, "reports_offset"),
    (136, "report_entries_offset"), (144, "mode_offset"))

# The futex, x86-64 Linux: `SYS_futex` and `FUTEX_WAIT`, shared (no `FUTEX_PRIVATE_FLAG`), since the
# waker is another process.
_SYS_FUTEX = 202
_FUTEX_WAIT = 0


#: What a futex wait may end with besides a wake: the word already moved, a signal, the timeout.
_WOKEN = frozenset((errno.EAGAIN, errno.EINTR, errno.ETIMEDOUT))


def _tick_failed(err: int) -> None:
    """`wait_tick`'s refusal of a futex error, its sentence built as it is raised, so a frame's
    wait builds nothing (build E's Task 6)."""
    raise OSError(err, f"waiting on the display's tick: {os.strerror(err)}")


class Unsupported(RuntimeError):
    """This computer cannot hold the region: not Linux, or not x86-64."""


class RegionRefused(RuntimeError):
    """The region is missing, not this build's, not the rig user's alone, or held by another client."""


class TooLarge(ValueError):
    """A layout larger than its slot."""


def _check_platform() -> None:
    system, machine = platform.system(), platform.machine()
    if system != "Linux" or machine.lower() not in ("x86_64", "amd64"):
        raise Unsupported(
            f"the display's shared-memory region runs only on Linux on x86-64, as the rig and wh-dws0 "
            f"do: its Python writer relies on x86-64's store order (ADR-0013), and this computer is "
            f"{system or 'an unknown system'} on {machine or 'an unknown processor'}")


@dataclass(frozen=True, slots=True)
class Params:
    """What a region is computed from."""

    slot_bytes: int
    max_items: int
    ring_len: int
    refresh_mhz: int

    def __post_init__(self):
        for f in dataclasses.fields(self):
            value = getattr(self, f.name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{f.name} must be a positive whole number, and it is {value!r}")
            if value > 1 << 40:
                raise ValueError(f"{f.name} is {value}, which would make a region past 2^40 bytes")


def ring_len_for(refresh_mhz: int) -> int:
    """The ring's length at a refresh rate in millihertz: `RING_SECONDS` of refreshes, rounded up."""
    return max(1, -(-refresh_mhz * RING_SECONDS // 1000))


def _up(n: int, to: int) -> int:
    return -(-n // to) * to


@dataclass(frozen=True, slots=True)
class Layout:
    """Every offset and size in the region; `wlx_shm::Layout::of` computes the same."""

    schema: int
    header_bytes: int
    region_bytes: int
    slot_bytes: int
    max_items: int
    live_fields: int
    ring_len: int
    refresh_mhz: int
    mode_offset: int
    mode_bytes: int
    client_offset: int
    slot_head_bytes: int
    slot_stride: int
    slot0_offset: int
    slot1_offset: int
    frame_offset: int
    frame_head_bytes: int
    frame_bytes: int
    live_offset: int
    tick_offset: int
    heartbeat_offset: int
    reports_offset: int
    report_entries_offset: int
    report_bytes: int

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)

    def params(self) -> Params:
        return Params(self.slot_bytes, self.max_items, self.ring_len, self.refresh_mhz)

    def slot_offset(self, generation: int) -> int:
        """Generation `g` lives in slot `(g - 1) mod 2`."""
        return self.slot0_offset if (generation - 1) % 2 == 0 else self.slot1_offset


def layout(params: Params) -> Layout:
    live_fields = len(LIVE_FIELDS)
    mode_offset = HEADER_BYTES
    client_offset = mode_offset + MODE_BYTES
    slot_head_bytes = LINE
    slot_stride = slot_head_bytes + _up(params.slot_bytes, LINE)
    slot0_offset = client_offset + LINE
    slot1_offset = slot0_offset + slot_stride
    frame_offset = slot1_offset + slot_stride
    frame_head_bytes = LINE
    frame_bytes = frame_head_bytes + _up(params.max_items * live_fields * 8, LINE)
    live_offset = frame_offset + frame_head_bytes
    tick_offset = frame_offset + frame_bytes
    heartbeat_offset = tick_offset + LINE
    reports_offset = heartbeat_offset + LINE
    report_entries_offset = reports_offset + LINE
    end = report_entries_offset + params.ring_len * REPORT_BYTES
    return Layout(
        schema=SCHEMA, header_bytes=HEADER_BYTES, region_bytes=_up(end, PAGE),
        slot_bytes=params.slot_bytes, max_items=params.max_items, live_fields=live_fields,
        ring_len=params.ring_len, refresh_mhz=params.refresh_mhz, mode_offset=mode_offset,
        mode_bytes=MODE_BYTES, client_offset=client_offset,
        slot_head_bytes=slot_head_bytes, slot_stride=slot_stride, slot0_offset=slot0_offset,
        slot1_offset=slot1_offset, frame_offset=frame_offset, frame_head_bytes=frame_head_bytes,
        frame_bytes=frame_bytes, live_offset=live_offset, tick_offset=tick_offset,
        heartbeat_offset=heartbeat_offset, reports_offset=reports_offset,
        report_entries_offset=report_entries_offset, report_bytes=REPORT_BYTES)


#: **A report's first-pixel-out time that is not yet known** (ADR-0013, amended 2026-11-24): `direct`
#: pushes each report before the next tick and writes the driver's time into it a few refreshes later,
#: so a report read before then holds 0 there, as does every report under `NO_TIMING`. Never a time.
FIRST_PIXEL_UNKNOWN = 0


class ReportBuffer:
    """Reports read back from the ring, into columns made once (`Region.read_reports`).

    **`first_pixel_ns` is 0 where the time is not yet known** (`FIRST_PIXEL_UNKNOWN`): the display
    writes a report's first pixel out after the report, a few refreshes on, so the last few reports a
    trial's end reads may have none, and a report read is not read again. `first_pixel_known()` says
    which rows have one; a reader takes a time only from those."""

    LATE, NO_TIMING, FLIP, TASK, IDLE, QUIET, REFUSED = (
        LATE, NO_TIMING, FLIP, TASK, IDLE, QUIET, REFUSED)
    COLUMNS = ("refresh", "tick", "frame", "generation", "first_pixel_ns", "gpu_ns", "flags")

    def __init__(self, capacity: int):
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity <= 0:
            raise ValueError(f"a report buffer holds a positive number of reports, not {capacity!r}")
        self.capacity = capacity
        self.refresh = np.zeros(capacity, dtype=np.int64)
        self.tick = np.zeros(capacity, dtype=np.int64)
        self.frame = np.zeros(capacity, dtype=np.int64)
        self.generation = np.zeros(capacity, dtype=np.int64)
        self.first_pixel_ns = np.zeros(capacity, dtype=np.int64)
        self.gpu_ns = np.zeros(capacity, dtype=np.int64)
        self.flags = np.zeros(capacity, dtype=np.int64)
        self._columns = (self.refresh, self.tick, self.frame, self.generation, self.first_pixel_ns,
                         self.gpu_ns, self.flags)
        #: Rows filled by the last read.
        self.count = 0
        #: Reports the last read found overwritten before it reached them.
        self.lost = 0

    def first_pixel_known(self) -> np.ndarray:
        """**Which of the last read's rows carry a first-pixel-out time**: `True` where
        `first_pixel_ns` is one, `False` where it is `FIRST_PIXEL_UNKNOWN` (not yet arrived, or never
        under `NO_TIMING`). A new array of `count` booleans: between trials, never in a frame."""
        return self.first_pixel_ns[:self.count] != FIRST_PIXEL_UNKNOWN


def _describe(pid: int) -> str:
    """`process <pid> (<its command line>)`, as far as `/proc` says."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            argv = f.read().split(b"\0")
        command = " ".join(a.decode(errors="replace") for a in argv if a)[:160]
    except OSError:
        command = ""
    return f"process {pid} ({command})" if command else f"process {pid}"


def instance_at(path: str) -> int | None:
    """**The instance of the region at `path` now**, or `None` where there is none (no file, or no
    region's magic at its start): read from the file, never from a mapping, so a client tells a
    restarted display's region from the one it maps (ADR-0013, crash and restart). One open and
    one read; between trials, never in a frame."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        head = os.pread(fd, _H_INSTANCE + 8, 0)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(head) < _H_INSTANCE + 8 or head[:8] != MAGIC:
        return None
    return int.from_bytes(head[_H_INSTANCE:_H_INSTANCE + 8], "little")


def _mode_bytes(mode: dict) -> bytes:
    """`mode` (every `PEER_MODE` key, nothing else) as the mode section holds it; refused with a
    sentence where a field is not one (a text empty, or longer than `MODE_TEXT_BYTES`: never cut)."""
    if not isinstance(mode, dict) or sorted(mode) != sorted(PEER_MODE):
        raise ValueError(f"a region's mode gives {', '.join(sorted(PEER_MODE))}, not {mode!r}")
    out = bytearray(MODE_BYTES)
    for at, name in ((_M_WIDTH_PX, "width_px"), (_M_HEIGHT_PX, "height_px"), (_M_BITS, "bits")):
        value = mode[name]
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 1 << 63:
            raise ValueError(f"a mode's {name} is a whole number, 0 or above, not {value!r}")
        out[at:at + 8] = value.to_bytes(8, "little")
    flags = 0
    for bit, name in ((_M_DITHERED, "dithered"), (_M_PRESENT_TIMING, "present_timing"),
                      (_M_DEVELOPMENT, "development")):
        if not isinstance(mode[name], bool):
            raise ValueError(f"a mode's {name} is True or False, not {mode[name]!r}")
        flags |= bit if mode[name] else 0
    out[_M_FLAGS:_M_FLAGS + 8] = flags.to_bytes(8, "little")
    said = mode["variable_refresh"]
    if said is None:
        vrr = 2
    elif isinstance(said, bool):
        vrr = 1 if said else 0
    else:
        raise ValueError(f"a mode's variable_refresh is True, False or None, not {said!r}")
    out[_M_VARIABLE_REFRESH:_M_VARIABLE_REFRESH + 8] = vrr.to_bytes(8, "little")
    for i, name in enumerate(MODE_TEXTS):
        text = mode[name]
        if name == "panel" and text is None:
            text = ""
        elif not (isinstance(text, str) and text):
            raise ValueError(f"a mode's {name} is a word, not {text!r}")
        data = text.encode("utf-8")
        if len(data) > MODE_TEXT_BYTES:
            raise ValueError(f"a mode's {name} is {len(data)} bytes, and the region's mode section "
                             f"holds {MODE_TEXT_BYTES}: it is refused, never cut")
        at = _M_TEXTS + i * MODE_TEXT_STRIDE
        out[at:at + 8] = len(data).to_bytes(8, "little")
        out[at + 8:at + 8 + len(data)] = data
    return bytes(out)


def _mode_of(path: str, data: bytes) -> dict:
    """The mode section `data` as `PEER_MODE`'s keys; `RegionRefused` with a sentence where it is not
    one this build writes."""
    word = lambda at: int.from_bytes(data[at:at + 8], "little")  # noqa: E731
    flags = word(_M_FLAGS)
    if flags & ~_M_FLAGS_KNOWN:
        raise RegionRefused(f"the display region {path}'s mode carries flags {flags:#x}, and this "
                            f"rig service knows {_M_FLAGS_KNOWN:#x}")
    vrr = word(_M_VARIABLE_REFRESH)
    if vrr not in _M_VRR:
        raise RegionRefused(f"the display region {path}'s mode says variable refresh {vrr}, which is "
                            f"none of 0 (off), 1 (on) and 2 (unknown)")
    mode = {"width_px": word(_M_WIDTH_PX), "height_px": word(_M_HEIGHT_PX), "bits": word(_M_BITS),
            "dithered": bool(flags & _M_DITHERED), "variable_refresh": _M_VRR[vrr],
            "present_timing": bool(flags & _M_PRESENT_TIMING),
            "development": bool(flags & _M_DEVELOPMENT)}
    for i, name in enumerate(MODE_TEXTS):
        at = _M_TEXTS + i * MODE_TEXT_STRIDE
        n = word(at)
        if n > MODE_TEXT_BYTES:
            raise RegionRefused(f"the display region {path}'s mode gives its {name} {n} bytes, and a "
                                f"text holds {MODE_TEXT_BYTES}")
        try:
            text = data[at + 8:at + 8 + n].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RegionRefused(f"the display region {path}'s mode gives its {name} in bytes that "
                                f"are not UTF-8: {exc}") from None
        if not text and name != "panel":
            raise RegionRefused(f"the display region {path}'s mode gives no {name}: a mode's {name} "
                                f"is a word")
        mode[name] = (text or None) if name == "panel" else text
    return mode


class Region:
    """A mapped region. Make one with `attach` (the rig service) or `create` (tests, in the
    display's place)."""

    def __init__(self, path: str, fd: int, mm: mmap.mmap, lay: Layout, client: bool, mode: dict):
        self.path = path
        self.layout = lay
        #: The mode the display made the region for (`PEER_MODE`'s keys), read once at attach.
        self._mode = mode
        self._fd = fd
        self._mm = mm
        self._client = client
        self._closed = False
        view = memoryview(mm)
        self._view = view
        #: The header, as 8-byte words.
        self._head = view[:HEADER_BYTES].cast("Q")
        self._client_word = view[lay.client_offset:lay.client_offset + 8].cast("Q")
        self._slot_head = tuple(view[o:o + lay.slot_head_bytes].cast("Q")
                                for o in (lay.slot0_offset, lay.slot1_offset))
        self._slot_data = tuple(view[o + lay.slot_head_bytes:o + lay.slot_head_bytes + lay.slot_bytes]
                                for o in (lay.slot0_offset, lay.slot1_offset))
        self._frame = view[lay.frame_offset:lay.frame_offset + lay.frame_head_bytes].cast("Q")
        n = lay.max_items * lay.live_fields
        self._live_dst = view[lay.live_offset:lay.live_offset + 8 * n].cast("d")
        self._live = memoryview(bytearray(8 * n)).cast("d")
        #: The whole of the live numbers, as a slice made once: `write_frame` copies through it, so
        #: a frame builds no slice on Python 3.11, where `[:]` is `BUILD_SLICE` (build E's Task 6).
        self._all = slice(None)
        self._tick = view[lay.tick_offset:lay.tick_offset + LINE].cast("Q")
        self._tick32 = view[lay.tick_offset:lay.tick_offset + 4].cast("I")
        self._beat = view[lay.heartbeat_offset:lay.heartbeat_offset + 8].cast("Q")
        self._written = view[lay.reports_offset:lay.reports_offset + 8].cast("Q")
        self._entries = view[lay.report_entries_offset:
                             lay.report_entries_offset + lay.ring_len * REPORT_BYTES].cast("Q")
        # A client that died inside the block left the sequence odd: start from the even above it.
        seq = self._frame[0]
        self._seq = seq + (seq & 1)
        self._generation = max(self._slot_head[0][0], self._slot_head[1][0])
        # The futex: the tick word's address, and a timespec made once.
        self._anchor = ctypes.c_char.from_buffer(mm, lay.tick_offset)
        self._timespec = (ctypes.c_long * 2)()
        libc = ctypes.CDLL(None, use_errno=True)
        self._syscall = libc.syscall
        self._syscall.restype = ctypes.c_long
        self._syscall.argtypes = (ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_uint,
                                  ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint)
        self._tick_address = ctypes.addressof(self._anchor)

    # ---- making and opening -------------------------------------------------------------------

    @classmethod
    def attach(cls, path: str = PATH) -> Region:
        """Maps the display's region as its one client: refuses one that is missing, not this
        build's, not the rig user's alone, or held by another client, each with its sentence."""
        _check_platform()
        try:
            fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        except FileNotFoundError:
            raise RegionRefused(
                f"there is no display region at {path}: the display process is not running, or has "
                f"not made its region yet") from None
        try:
            lay, mode = cls._check(path, fd)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                holder = int.from_bytes(os.pread(fd, 8, lay.client_offset), "little")
                who = _describe(holder) if holder else "a process that has not said which it is"
                raise RegionRefused(
                    f"the display region {path} is held by another client, {who}: the display takes "
                    f"one rig service at a time, so this one is refused and that one is untouched"
                ) from None
            mm = mmap.mmap(fd, lay.region_bytes, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        except BaseException:
            os.close(fd)
            raise
        region = cls(path, fd, mm, lay, client=True, mode=mode)
        region._client_word[0] = os.getpid()
        return region

    @staticmethod
    def _check(path: str, fd: int) -> tuple[Layout, dict]:
        st = os.fstat(fd)
        if st.st_uid != os.geteuid():
            raise RegionRefused(
                f"the display region {path} belongs to user {st.st_uid}, and this process runs as "
                f"{os.geteuid()}: the region is the rig user's alone")
        mode = stat.S_IMODE(st.st_mode)
        if mode & 0o077:
            raise RegionRefused(
                f"the display region {path} is open to others (mode {mode:04o}): the region is the rig "
                f"user's alone (0600)")
        head = os.pread(fd, HEADER_BYTES, 0)
        if len(head) < HEADER_BYTES or head[:8] != MAGIC:
            raise RegionRefused(f"{path} is not a display region (no {MAGIC!r} at its start)")
        word = lambda at: int.from_bytes(head[at:at + 8], "little")  # noqa: E731
        schema = int.from_bytes(head[_H_SCHEMA:_H_SCHEMA + 4], "little")
        if schema != SCHEMA:
            raise RegionRefused(
                f"the display region {path} is of schema {schema}, and this rig service reads schema "
                f"{SCHEMA}: the display and the rig service are from different builds")
        try:
            params = Params(word(_H_SLOT_BYTES), word(_H_MAX_ITEMS), word(_H_RING_LEN),
                            word(_H_REFRESH_MHZ))
        except ValueError as exc:
            raise RegionRefused(f"the display region {path}'s header is not one: {exc}") from None
        lay = layout(params)
        if word(_H_LIVE_FIELDS) != lay.live_fields:
            raise RegionRefused(
                f"the display region {path} carries {word(_H_LIVE_FIELDS)} live numbers per item, and "
                f"this rig service writes {lay.live_fields}")
        if word(_H_REGION_BYTES) != lay.region_bytes or st.st_size != lay.region_bytes:
            raise RegionRefused(
                f"the display region {path} is {st.st_size} bytes and says {word(_H_REGION_BYTES)}, "
                f"and its parameters make {lay.region_bytes}")
        for at, name in _H_OFFSETS:
            if word(at) != getattr(lay, name):
                raise RegionRefused(
                    f"the display region {path}'s header puts its {name} at {word(at)}, and its "
                    f"parameters at {getattr(lay, name)}")
        return lay, _mode_of(path, os.pread(fd, MODE_BYTES, lay.mode_offset))

    @classmethod
    def create(cls, path: str, params: Params, mode: dict | None = None) -> Region:
        """Makes a region at `path` as the display does (tests, and peers that play the display's
        part): mode 0600, under a temporary name renamed into place, replacing one already there
        with a new instance, **its mode section holding `mode`** (`PEER_MODE`'s keys; `None`:
        `PEER_MODE`), written before the rename. Holds no client lock."""
        _check_platform()
        lay = layout(params)
        mode = dict(PEER_MODE) if mode is None else dict(mode)
        mode_data = _mode_bytes(mode)
        instance = max(time.time_ns(), 1)
        try:
            with open(path, "rb") as f:
                old = f.read(32)
            if old[:8] == MAGIC:
                instance = max(instance, int.from_bytes(old[_H_INSTANCE:_H_INSTANCE + 8], "little") + 1)
        except OSError:
            pass
        tmp = f"{path}.new-{os.getpid()}"
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.ftruncate(fd, lay.region_bytes)
            mm = mmap.mmap(fd, lay.region_bytes, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
            mm[lay.mode_offset:lay.mode_offset + MODE_BYTES] = mode_data
            head = memoryview(mm)[:HEADER_BYTES]
            words = head.cast("Q")
            head[_H_SCHEMA:_H_SCHEMA + 4] = SCHEMA.to_bytes(4, "little")
            head[_H_HEADER_BYTES:_H_HEADER_BYTES + 4] = HEADER_BYTES.to_bytes(4, "little")
            for at, value in ((_H_REGION_BYTES, lay.region_bytes), (_H_INSTANCE, instance),
                              (_H_SLOT_BYTES, lay.slot_bytes), (_H_MAX_ITEMS, lay.max_items),
                              (_H_LIVE_FIELDS, lay.live_fields), (_H_RING_LEN, lay.ring_len),
                              (_H_REFRESH_MHZ, lay.refresh_mhz)):
                words[at // 8] = value
            for at, name in _H_OFFSETS:
                words[at // 8] = getattr(lay, name)
            words[_H_MAGIC // 8] = int.from_bytes(MAGIC, "little")  # last: a region with it is whole
            words.release()
            head.release()
            os.rename(tmp, path)
        except BaseException:
            os.close(fd)
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            raise
        return cls(path, fd, mm, lay, client=False, mode=mode)

    # ---- what it says -------------------------------------------------------------------------

    @property
    def instance(self) -> int:
        """New each time the display makes the region; this mapping's, whatever is at the path now."""
        return self._head[_H_INSTANCE // 8]

    def mode(self) -> dict:
        """**The output's mode as the display made the region for it** (the mode section, read at
        attach): `PEER_MODE`'s keys, and `refresh_mhz`, the header's (`display.Display.mode()`
        makes a `display.Mode` of it). A new dict each call; between trials, never in a frame."""
        return {**self._mode, "refresh_mhz": self.layout.refresh_mhz}

    @property
    def generation(self) -> int:
        """The last layout generation published (0 before any)."""
        return self._generation

    def heartbeat_ns(self) -> int:
        """The display's CLOCK_MONOTONIC nanoseconds at its last refresh (0 before any)."""
        return self._beat[0]

    def tick(self) -> int:
        """The refresh count the display last posted."""
        return self._tick[1]

    # ---- the layout slots ---------------------------------------------------------------------

    def publish_layout(self, data: bytes) -> int:
        """Fills the slot the display is not reading, then release-stores its generation (a plain
        aligned store, ordered after the data's by x86-64's store order); returns the generation."""
        n = len(data)
        if n > self.layout.slot_bytes:
            raise TooLarge(
                f"the layout is {n} bytes and the display's layout slot holds "
                f"{self.layout.slot_bytes}: it is refused whole, never cut")
        generation = self._generation + 1
        slot = (generation - 1) % 2
        head = self._slot_head[slot]
        head[0] = 0
        self._slot_data[slot][:n] = data
        head[1] = n
        head[0] = generation
        self._generation = generation
        return generation

    # ---- the frame block ----------------------------------------------------------------------

    def live(self) -> memoryview:
        """The live numbers to write with the next frame: f64, `max_items × len(LIVE_FIELDS)`, item
        by item in `LIVE_FIELDS`' order. Made once; `write_frame` copies it into the block."""
        return self._live

    def write_frame(self, frame: int, generation: int, streaming: bool) -> None:
        """One frame into the seqlock block: the sequence odd, the head and the live numbers, the
        sequence even."""
        f = self._frame
        seq = self._seq
        f[0] = seq + 1
        f[1] = frame
        f[2] = generation
        f[3] = 1 if streaming else 0
        self._live_dst[self._all] = self._live
        f[0] = seq + 2
        self._seq = seq + 2

    # ---- the tick -----------------------------------------------------------------------------

    def wait_tick(self, after: int, timeout_s: float) -> int:
        """Sleeps on the display's futex until its tick count passes `after`; the count, or `-1` at
        `timeout_s`."""
        deadline = time.monotonic() + timeout_s
        tick, word = self._tick, self._tick32
        ts = self._timespec
        while True:
            seen = word[0]
            count = tick[1]
            if count > after:
                return count
            left = deadline - time.monotonic()
            if left <= 0:
                return -1
            ts[0] = int(left)
            ts[1] = int((left - int(left)) * 1e9)
            if self._syscall(_SYS_FUTEX, self._tick_address, _FUTEX_WAIT, seen, ts, None, 0) != 0:
                err = ctypes.get_errno()
                if err not in _WOKEN:
                    _tick_failed(err)

    # ---- the report ring ----------------------------------------------------------------------

    def reports_written(self) -> int:
        """How many reports the display has pushed into this region (`wlx_shm`'s
        `reports_written`): the cursor a reader that wants only what comes next starts from."""
        return self._written[0]

    def newest_report_frame(self) -> int:
        """The frame number the newest report says its refresh showed, or `-1` before any report
        (build E's Task 6: `display.Display.wait` asks it after each tick, to tell whether the frame
        it wrote has been taken). Two words read; nothing made but the number."""
        written = self._written[0]
        if written == 0:
            return -1
        return self._entries[((written - 1) % self.layout.ring_len) * 8 + 3]

    def newest_refused(self, generation: int) -> bool:
        """**Whether the newest report says the display refused `generation`'s layout**: drew that
        refresh black for it, flagged `REFUSED` (build E's whole-build review, I1;
        `display.Display.wait` asks it when the frame it wrote was not taken). False before any
        report, and for a refusal of another generation (an older layout the display has not yet
        moved on from). Three words read; nothing made but the answer."""
        written = self._written[0]
        if written == 0:
            return False
        base = ((written - 1) % self.layout.ring_len) * 8
        entries = self._entries
        return bool(entries[base + 7] & REFUSED) and entries[base + 4] == generation

    def read_reports(self, since: int, into: ReportBuffer) -> int:
        """Copies the reports after the first `since` into `into` (as many as it holds), keeping an
        entry only if its sequence reads the same before and after the copy; a report overwritten
        before it was reached is counted in `into.lost`, never read as an old one. Returns the
        cursor to pass next time."""
        written = self._written[0]
        ring = self.layout.ring_len
        lost = 0
        if written - since > ring:
            lost = written - ring - since
            since = written - ring
        stop = min(written, since + into.capacity)
        entries = self._entries
        columns = into._columns
        rows = 0
        for n in range(since, stop):
            base = (n % ring) * 8
            if entries[base] != n + 1:
                lost += 1
                continue
            for c in range(7):
                columns[c][rows] = entries[base + 1 + c]
            if entries[base] != n + 1:
                lost += 1
                continue
            rows += 1
        into.count = rows
        into.lost = lost
        return stop

    # ---- closing ------------------------------------------------------------------------------

    def close(self) -> None:
        """Unmaps the region and closes it, which drops the client lock."""
        if self._closed:
            return
        self._closed = True
        if self._client:
            self._client_word[0] = 0
        del self._anchor
        for view in (self._head, self._client_word, *self._slot_head, *self._slot_data, self._frame,
                     self._live_dst, self._tick, self._tick32, self._beat, self._written,
                     self._entries, self._view):
            view.release()
        self._mm.close()
        os.close(self._fd)

    def __enter__(self) -> Region:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self):
        if not getattr(self, "_closed", True):
            self.close()


__all__ = [
    "FIRST_PIXEL_UNKNOWN", "FLIP", "IDLE", "LATE", "LIVE_FIELDS", "MAGIC", "MODE_BYTES", "MODE_TEXT_BYTES", "MODE_TEXTS",
    "NO_TIMING", "PATH", "PEER_MODE", "QUIET", "REFUSED", "SCHEMA", "TASK",
    "Layout", "Params", "Region", "RegionRefused", "ReportBuffer", "TooLarge", "Unsupported",
    "instance_at", "layout", "ring_len_for",
]
