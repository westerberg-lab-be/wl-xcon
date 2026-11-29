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

**Inside a trial's frames** `emit` adds exactly this, under the log's one lock:
one clock read, two stores into arrays allocated at construction, and one counter increment.
No file I/O, no list growth, no logging. A word past the capacity is still strobed (the card
was called first) and still takes its `n`; it is only counted, `lost`. What `emit` costs is
not stated until `tools/measure_lab_time.py` (lab-time Task 7) has measured it.

**Rows are written at boundaries only**, by `flush(directory, process)`, which appends what
has accrued since the last flush to `directory / WORDS`: one row a kept word, then, when a
word was lost, one overflow row naming the last word kept before the loss. A flush with
nothing new opens no file. Where a session flushes (`Session._publish`, `run()`'s `finally`,
`Session.end`) is lab-time Task 3's wiring.

Rows, keys sorted, one JSON object a line:
- a word: `{"process": int, "n": int, "word": int, "at": float}`. `n` counts from 0 within the
  process over every word sent, a lost one included, so a gap in `n` is itself evidence of
  loss (wl-preproc's W3). `at` is the clock's reading just after the card's `emit` returned;
  its offset from the strobe edge is unmeasured (spec §3.1).
- an overflow: `{"process": int, "lost": int, "after_n": int | null}`, null when no word was
  kept since the last flush. wl-preproc splits the stream there (W4).
"""

from __future__ import annotations

import json
import threading
from array import array
from pathlib import Path
from typing import Callable

#: The log's file, in a session's `xcon/` folder.
WORDS = "words.jsonl"


class Timed:
    """A card that logs each word it sends, with its instant, into arrays of `capacity`.

    `clock` is the session's anchored clock (`Session.wall_now`). `capacity` is the words a
    flush interval can keep; the session sizes it from its longest trial (spec §3.1).
    """

    def __init__(self, inner, *, clock: Callable[[], float], capacity: int) -> None:
        self.inner = inner
        self._clock = clock
        self._capacity = capacity
        # Allocated once, here, and never resized: `emit` stores into them by index.
        self._words = array("H", bytes(2 * capacity))
        self._at = array("d", bytes(8 * capacity))
        self._filled = 0
        #: Words sent past the capacity since the last flush.
        self.lost = 0
        # The `n` of the first word since the last flush.
        self._base = 0
        # Taken by `emit` and `flush`: a flush on another thread (`wlx run`'s
        # `await_return`) takes each word exactly once, and writes its rows in `n` order.
        self._lock = threading.Lock()

    @property
    def sent(self) -> int:
        """The `n` of the next word: every word sent so far, a lost one included."""
        return self._base + self._filled + self.lost

    @property
    def after_n(self) -> int | None:
        """The `n` of the last word kept before a loss, or None when none was kept since
        the last flush. A word is lost only once the arrays are full, and a flush alone
        empties them, so it is the last word in them."""
        return self._base + self._filled - 1 if self._filled else None

    def emit(self, code: int) -> None:
        """Send the word through the inner card, then log it with its instant.

        If the inner card raises, the word was not sent, so nothing is logged."""
        self.inner.emit(code)
        with self._lock:
            filled = self._filled
            if filled < self._capacity:
                self._words[filled] = code
                self._at[filled] = self._clock()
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
        no folder. If the write raises, nothing is cleared: the words stay for the next
        flush, under the same `n`."""
        with self._lock:
            filled, lost, base = self._filled, self.lost, self._base
            if not filled and not lost:
                return 0
            rows = [
                json.dumps(
                    {"process": process, "n": base + i, "word": self._words[i],
                     "at": self._at[i]},
                    sort_keys=True,
                )
                for i in range(filled)
            ]
            if lost:
                rows.append(json.dumps(
                    {"process": process, "lost": lost, "after_n": self.after_n},
                    sort_keys=True,
                ))
            directory = Path(directory)
            directory.mkdir(parents=True, exist_ok=True)
            with open(directory / WORDS, "a", encoding="utf-8") as out:
                out.write("\n".join(rows) + "\n")
            self._base = base + filled + lost
            self._filled = 0
            self.lost = 0
            return len(rows)
