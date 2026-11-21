"""The rig service's side of the display's shared-memory region (ADR-0013).

The display process (`display/`, `wlx-display`) makes the region at `PATH` and refreshes; the rig
service maps it with `Region.attach`, publishes a layout into one of two slots when the screen's layout
changes (`publish_layout`), writes each frame's number and live numbers into the seqlock block
(`live`, `write_frame`), waits on the display's tick (`wait_tick`), reads back what each refresh showed
(`read_reports`) and watches the heartbeat (`heartbeat_ns`). `display/shm/` (`wlx_shm`) is the other
side, and `tests/test_display_region.py` holds the two to one layout through the test peer `wlx-peer`.

**Linux on x86-64 only.** Python has no atomics, so this writer relies on x86-64's total store order:
it writes only aligned 8-byte words through `memoryview` casts (one `mov` each) and copies the live
numbers inside the seqlock, and another core sees those stores in program order, which is all the
seqlock and the generation publish need from the writer (ADR-0013; the plan's Call 1). On any other
platform or architecture `Region.attach` and `Region.create` refuse with `Unsupported`. The module
itself imports everywhere: its layout arithmetic is platform-neutral, and `wl_xcon/display.py`'s no-op
display runs on every computer.

**One client at a time**: `attach` takes an exclusive, non-blocking `flock` and writes its process id
into the region's client line; a second client is refused with a sentence naming the holder.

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
SCHEMA = 1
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

#: The report flags' bits (`wlx_shm::flags` has the same).
LATE = 1 << 0  #: the frame block was not new in time, so the previous content repeated
NO_TIMING = 1 << 1  #: no first-pixel time (no `VK_EXT_present_timing`)
FLIP = 1 << 2  #: the flip patch's state at this refresh
TASK = 1 << 3  #: the task patch's state at this refresh
IDLE = 1 << 4  #: the rig service was not streaming (between trials, paused)
QUIET = 1 << 5  #: the rig service had gone quiet, so the background was shown

# The header's fields: byte offsets.
_H_MAGIC, _H_SCHEMA, _H_HEADER_BYTES, _H_REGION_BYTES, _H_INSTANCE = 0, 8, 12, 16, 24
_H_SLOT_BYTES, _H_MAX_ITEMS, _H_LIVE_FIELDS, _H_RING_LEN, _H_REFRESH_MHZ = 32, 40, 48, 56, 64
#: The header's section offsets, in its order, by `Layout` field.
_H_OFFSETS = (
    (72, "client_offset"), (80, "slot0_offset"), (88, "slot1_offset"), (96, "frame_offset"),
    (104, "live_offset"), (112, "tick_offset"), (120, "heartbeat_offset"), (128, "reports_offset"),
    (136, "report_entries_offset"))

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
    client_offset = HEADER_BYTES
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
        ring_len=params.ring_len, refresh_mhz=params.refresh_mhz, client_offset=client_offset,
        slot_head_bytes=slot_head_bytes, slot_stride=slot_stride, slot0_offset=slot0_offset,
        slot1_offset=slot1_offset, frame_offset=frame_offset, frame_head_bytes=frame_head_bytes,
        frame_bytes=frame_bytes, live_offset=live_offset, tick_offset=tick_offset,
        heartbeat_offset=heartbeat_offset, reports_offset=reports_offset,
        report_entries_offset=report_entries_offset, report_bytes=REPORT_BYTES)


class ReportBuffer:
    """Reports read back from the ring, into columns made once (`Region.read_reports`)."""

    LATE, NO_TIMING, FLIP, TASK, IDLE, QUIET = LATE, NO_TIMING, FLIP, TASK, IDLE, QUIET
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


class Region:
    """A mapped region. Make one with `attach` (the rig service) or `create` (tests, in the
    display's place)."""

    def __init__(self, path: str, fd: int, mm: mmap.mmap, lay: Layout, client: bool):
        self.path = path
        self.layout = lay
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
            lay = cls._check(path, fd)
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
        region = cls(path, fd, mm, lay, client=True)
        region._client_word[0] = os.getpid()
        return region

    @staticmethod
    def _check(path: str, fd: int) -> Layout:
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
        return lay

    @classmethod
    def create(cls, path: str, params: Params) -> Region:
        """Makes a region at `path` as the display does (tests, and peers that play the display's
        part): mode 0600, under a temporary name renamed into place, replacing one already there
        with a new instance. Holds no client lock."""
        _check_platform()
        lay = layout(params)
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
        return cls(path, fd, mm, lay, client=False)

    # ---- what it says -------------------------------------------------------------------------

    @property
    def instance(self) -> int:
        """New each time the display makes the region; this mapping's, whatever is at the path now."""
        return self._head[_H_INSTANCE // 8]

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
    "FLIP", "IDLE", "LATE", "LIVE_FIELDS", "MAGIC", "NO_TIMING", "PATH", "QUIET", "SCHEMA", "TASK",
    "Layout", "Params", "Region", "RegionRefused", "ReportBuffer", "TooLarge", "Unsupported",
    "instance_at", "layout", "ring_len_for",
]
