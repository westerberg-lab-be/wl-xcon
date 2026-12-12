"""The word log: every word the card sent, each with its instant (lab-time spec §3.1, XC-391).

wl-preproc times a session whose sync box failed from this file: "The timed event log holds
every word the card sent, escapes and payload words included, in the order sent, each with its
instant on the anchored clock ... a log of named codes alone cannot be decoded." So the log
reads no framing. An escape, a payload word, a zero and a checksum are each a word, logged as
the card was given it.

**`Timed` wraps the card** (`dio.Card`) and never changes what is sent or when: `emit` calls
the inner card's `emit` first, and only then logs. `reward`, `stim_trigger` and `read` are
forwarded untimed, and any other attribute is the inner card's own (`__getattr__`), so a
test's `session.card.codes` still reads the simulator. The inner card is `Timed.inner`.
`Timed.sent` is the wrapper's own count, the `n` of the next word, and it shadows a
`dio.Simulated`'s `sent`; the two agree when the wrapper was there from the card's first word.

**Inside a trial's frames** `emit` adds exactly this, under the log's lock: two clock reads,
the anchored clock's and the host's `CLOCK_MONOTONIC` (`mono`, below), three stores into arrays
allocated at construction, and one counter increment. No file I/O, no
list growth, no logging. **The inner card's emit runs under that lock too** (the whole-build
review's M2), so two threads' words (`wlx run`'s waiter and its main thread) are logged in the
order the card was given them. **`emit` never waits on the disk**, even while another thread
flushes: a flush holds that lock only to swap the filled arrays for a spare set, also
allocated at construction, and writes outside it; so an emit waits at most on another emit or
on that swap. A word past the capacity is still strobed (the card was called first) and still
takes its `n`; it is only counted, `lost`. **What `emit` added was measured** by
`tools/measure_lab_time.py` (lab-time Task 7), with the inner emit under the lock (M2): a
median of 270 ns on wh-dws0 (`docs/measurements/wh-dws0/2026-12-03-lab-time-2.md`) and 291 ns on
the development Mac (`docs/measurements/dev-machine/2026-12-03-lab-time-2.md`), neither a rig.
The first runs (`docs/measurements/wh-dws0/2026-12-03-lab-time.md` and
`docs/measurements/dev-machine/2026-12-03-lab-time.md`) took the inner emit outside the lock.
**Both were measured before the monotonic read was added** (the kiosk plan's Task 2, 2026-12-06):
what that second read adds is unmeasured until the script runs again (XC-655).

**Each word's monotonic send instant** (`mono`; the kiosk design §5.4a, agreed with
`wl-touchtrain` 2026-12-06, its interface note §6 at `f80f1b9`): the host's `CLOCK_MONOTONIC`
read in the same `emit`, just after the anchored stamp, so on the same side of the inner card's
write for every word, as that note asks ("a fit absorbs a constant offset, but not one that
varies"). A kiosk's touch device stamps its events on that clock (`touch.Evdev` sets it with
`EVIOCSCLOCKID`), so an offline fit of the recorder's strobe stamps against `mono` places each
touch on the recorder's clock from its own kernel stamp. `mono` is read only for a word kept: a
word past the capacity reads neither clock.

**Rows are written at boundaries only**, by `flush(directory, process)`, which appends what
has accrued since the last flush to `directory / WORDS`: one row a kept word, then, when a
word was lost, one overflow row naming the last word kept before the loss. A flush with
nothing new opens no file. Flushes take a lock of their own, so two threads' flushes write in
`n` order. A write that raises loses nothing: the slice it took out is held, in the spare
set, and the next flush writes it first. Meanwhile the log keeps `capacity` more words and
counts the rest lost, so the bound holds. Where a session flushes (`Session._publish`,
`run()`'s `finally`, `Session.end`) is lab-time Task 3's wiring. A write starts on a line of its
own (`append_lines`), so a line a killed process left torn is never joined to the next row.

Rows, keys sorted, one JSON object a line:
- a word: `{"process": int, "n": int, "word": int, "at": float, "mono": float}`. `n` counts
  from 0 within the process over every word sent, a lost one included, so a gap in `n` is itself
  evidence of loss (wl-preproc's W3). `at` is the anchored clock's reading just after the card's
  `emit` returned; its offset from the strobe edge is unmeasured (spec §3.1). `mono` is the
  host's `CLOCK_MONOTONIC`, in seconds, read just after `at` (above); its offset from the strobe
  edge is unmeasured too.
- an overflow: `{"process": int, "lost": int, "after_n": int | null}`, null when no word was
  kept since the last flush. wl-preproc splits the stream there (W4).
"""

from __future__ import annotations

import json
import os
import threading
import time
from array import array
from pathlib import Path
from typing import Callable

#: The log's file, in a session's `xcon/` folder.
WORDS = "words.jsonl"

_gettime = time.clock_gettime
_MONOTONIC = time.CLOCK_MONOTONIC


def monotonic() -> float:
    """The host's `CLOCK_MONOTONIC`, in seconds: each word's `mono`, the clock a kiosk's touch
    device stamps its events on (`touch.Evdev`, `EVIOCSCLOCKID`). Read through
    `time.clock_gettime` by the clock's name, the one wl-touchtrain's note §6 agrees on, rather
    than `time.monotonic`, whose clock is the platform's choice."""
    return _gettime(_MONOTONIC)


class Timed:
    """A card that logs each word it sends, with its instant, into arrays of `capacity`.

    `clock` is the session's anchored clock (`Session.wall_now`). `capacity` is the words a
    flush interval can keep; the session sizes it from its longest trial (spec §3.1). `mono` is
    the host's `CLOCK_MONOTONIC` (`monotonic`), read beside each word's anchored stamp; a test
    gives its own.
    """

    def __init__(self, inner, *, clock: Callable[[], float], capacity: int,
                 mono: Callable[[], float] = monotonic) -> None:
        self.inner = inner
        self._clock = clock
        self._mono_clock = mono
        self._capacity = capacity
        # Allocated once, here, and never resized: `emit` stores into the live set by
        # index, and a flush swaps it for the spare set and writes from that.
        self._words = array("H", bytes(2 * capacity))
        self._at = array("d", bytes(8 * capacity))
        self._mono = array("d", bytes(8 * capacity))
        self._spare = [array("H", bytes(2 * capacity)), array("d", bytes(8 * capacity)),
                       array("d", bytes(8 * capacity))]
        self._filled = 0
        #: Words sent past the capacity since the last flush.
        self.lost = 0
        # The `n` of the first word since the last flush.
        self._base = 0
        # Taken by `emit`, and by `flush` only for the swap: a flush on another thread
        # (`wlx run`'s `await_return`) takes each word exactly once, and never makes an
        # `emit` wait on its write.
        self._lock = threading.Lock()
        # Taken by `flush` for all of it, so flushes write one at a time, in `n` order.
        self._flush_lock = threading.Lock()
        # The slice in the spare set whose write has not succeeded yet, and its count of
        # words kept, words lost, first `n` and process. Touched under `_flush_lock` only.
        self._held = False
        self._held_filled = self._held_lost = self._held_base = self._held_process = 0

    @property
    def sent(self) -> int:
        """The `n` of the next word: every word sent so far, a lost one included."""
        return self._base + self._filled + self.lost

    def emit(self, code: int) -> None:
        """Send the word through the inner card, then log it with its instant on the anchored
        clock and then its instant on `CLOCK_MONOTONIC`, all under the log's lock, so words sent
        from two threads are logged in the order they were sent.

        If the inner card raises, the word was not sent, so nothing is logged: the exception
        leaves the lock before the stores."""
        with self._lock:
            self.inner.emit(code)
            filled = self._filled
            if filled < self._capacity:
                self._words[filled] = code
                self._at[filled] = self._clock()
                self._mono[filled] = self._mono_clock()
                self._filled = filled + 1
            else:
                self.lost += 1

    def reward(self, on: bool) -> None:
        self.inner.reward(on)

    def stim_trigger(self) -> None:
        self.inner.stim_trigger()

    def read(self, line: str) -> bool:
        return self.inner.read(line)

    def __getattr__(self, name: str):
        # Only reached for a name `Timed` lacks. Through `__dict__`, so a lookup before
        # `inner` is set (a copy, an unpickling) is an AttributeError, not a recursion.
        try:
            inner = self.__dict__["inner"]
        except KeyError:
            raise AttributeError(name) from None
        return getattr(inner, name)

    def flush(self, directory: Path, process: int) -> int:
        """Append what has accrued since the last flush to `directory / WORDS`, as
        process `process`'s rows, and return how many rows were written.

        A boundary's call, never a frame's. With nothing new it opens no file and makes
        no folder. A slice whose write raised before is written first, as the process it
        was taken for. If a write raises, its slice is held for the next flush, under the
        same `n`, and the error goes on to the caller."""
        directory = Path(directory)
        with self._flush_lock:
            written = self._write_held(directory) if self._held else 0
            with self._lock:
                filled, lost, base = self._filled, self.lost, self._base
                if not filled and not lost:
                    return written
                self._words, self._spare[0] = self._spare[0], self._words
                self._at, self._spare[1] = self._spare[1], self._at
                self._mono, self._spare[2] = self._spare[2], self._mono
                self._filled = 0
                self.lost = 0
                self._base = base + filled + lost
            self._held = True
            self._held_filled, self._held_lost = filled, lost
            self._held_base, self._held_process = base, process
            return written + self._write_held(directory)

    def _write_held(self, directory: Path) -> int:
        """Write the held slice from the spare set; on success it is no longer held."""
        filled, lost, base = self._held_filled, self._held_lost, self._held_base
        process = self._held_process
        words, at, mono = self._spare
        rows = [
            json.dumps(
                {"process": process, "n": base + i, "word": words[i], "at": at[i],
                 "mono": mono[i]},
                sort_keys=True,
            )
            for i in range(filled)
        ]
        if lost:
            # A word is lost only once the live set is full, and only a flush empties
            # it, so the last word kept before the loss is the slice's last.
            after_n = base + filled - 1 if filled else None
            rows.append(json.dumps(
                {"process": process, "lost": lost, "after_n": after_n}, sort_keys=True,
            ))
        _append(directory, "\n".join(rows) + "\n")
        self._held = False
        return len(rows)


def _append(directory: Path, text: str) -> None:
    """The one write, a seam the tests block or fail."""
    directory.mkdir(parents=True, exist_ok=True)
    append_lines(directory / WORDS, text)


def append_lines(path: Path, text: str) -> None:
    """Append `text`, whole lines, to `path`, **starting on a line of its own**: a file whose
    last line a killed process left torn (no newline) gets one first, so the torn line stays one
    line a reader skips (lab-time spec §3.2) and the rows after it are not glued onto it
    (`docs/pitfalls.md` P38). Used by this log and by `hostclock.write_row`'s `clock.jsonl`.

    **A write that fails part way is taken back** (the whole-build review's M1): a disk that
    fills or errs mid-write (ENOSPC, EIO) can leave complete rows on disk, and the caller writes
    the same rows again at its next try (`Timed.flush` holds its slice), so the file is cut back
    to where this write began before the error goes on, and no `(process, n)` is ever written
    twice. Unbuffered, so what reached the file is what the cut takes back. A cut that fails too
    leaves what was written, said by the write's own error."""
    data = memoryview(text.encode("utf-8"))
    with open(path, "a+b", buffering=0) as out:
        start = out.seek(0, os.SEEK_END)
        if start:
            out.seek(-1, os.SEEK_END)
            if out.read(1) != b"\n":
                data = memoryview(b"\n" + bytes(data))
        try:
            while data:
                data = data[out.write(data):]
        except BaseException:
            try:
                out.truncate(start)
            except OSError:                   # the write's own error says more
                pass
            raise
