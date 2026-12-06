"""The word log: every word the card sent, with its instant (lab-time spec §3.1).

`codelog.Timed` wraps a card. Its `emit` strobes through the inner card first, then
stores the word and one clock read into arrays allocated at construction; `flush`
writes what has accrued at a boundary. These tests drive `Timed` alone. That every
session gets it, and that each boundary flushes it, is tested through `Session.run`
with the wiring (lab-time Task 3).
"""

from __future__ import annotations

import builtins
import json
import re
import threading
from pathlib import Path

import pytest

from wl_xcon import codelog, dio
from wl_xcon.codelog import WORDS, Timed

P = 3


def _clock(*instants: float):
    """A clock that answers `instants` in order and refuses a read past them."""
    return iter(instants).__next__


def _never():
    raise AssertionError("the clock was read")


def _rows(directory: Path) -> list[dict]:
    """The file's rows, each word's `mono` taken out once it is found to be a float: the tests
    here that predate it hold the rest of a row exactly, and
    `test_each_word_has_its_monotonic_instant_beside_its_stamp` holds `mono` itself."""
    rows = _rows_whole(directory)
    for row in rows:
        if "word" in row:
            assert isinstance(row.pop("mono"), float), row
        else:
            assert "mono" not in row, row
    return rows


def _rows_whole(directory: Path) -> list[dict]:
    return [json.loads(line) for line in (directory / WORDS).read_text().splitlines()]


class _Refusing(dio.Simulated):
    """A simulated card whose `emit` raises on one code: that word was never sent."""

    def emit(self, code: int) -> None:
        if code == 4130:
            raise RuntimeError("the card refused 4130")
        super().emit(code)


class _Recorder:
    """A card that records each call as it was made, and answers `read` with a value the
    wrapper could not have made up."""

    def __init__(self) -> None:
        self.calls: list = []
        self.codes: list = []
        self.answer = object()

    def emit(self, code: int) -> None:
        self.calls.append(("emit", code))

    def reward(self, on):
        self.calls.append(("reward", on))

    def stim_trigger(self):
        self.calls.append(("stim_trigger",))

    def read(self, line):
        self.calls.append(("read", line))
        return self.answer


def test_the_file_name():
    assert WORDS == "words.jsonl"


def test_each_word_has_its_instant(tmp_path):
    """Escapes, payload words, zeros and the checksum are words like any other: the log
    reads no framing, so wl-preproc's decoder sees what the card sent."""
    inner = dio.Simulated()
    instants = (100.25, 100.5, 100.75, 101.0, 101.25, 101.5)
    t = Timed(inner, clock=_clock(*instants), capacity=16)
    checksum = 0x8001 ^ 7 ^ 0 ^ 0
    words = [32, 0x8001, 7, 0, 0, checksum]

    for word in words:
        t.emit(word)

    assert t.sent == 6
    assert t.flush(tmp_path, P) == 6
    assert _rows(tmp_path) == [
        {"process": P, "n": n, "word": word, "at": at}
        for n, (word, at) in enumerate(zip(words, instants))
    ]
    assert inner.codes == words


def test_a_word_that_raised_is_not_logged(tmp_path):
    """The inner card raises before the word is out, so the word was not sent: no row,
    no clock read, no `n`. The next word takes the next `n`."""
    inner = _Refusing()
    t = Timed(inner, clock=_clock(10.0, 11.0), capacity=8)

    t.emit(1)
    with pytest.raises(RuntimeError, match="refused 4130"):
        t.emit(4130)
    t.emit(2)

    assert t.sent == 2
    assert t.flush(tmp_path, P) == 2
    assert _rows(tmp_path) == [
        {"process": P, "n": 0, "word": 1, "at": 10.0},
        {"process": P, "n": 1, "word": 2, "at": 11.0},
    ]
    assert inner.codes == [1, 2]


def test_an_absent_card_refuses_and_nothing_is_logged(tmp_path):
    """`dio.Absent` raises at the first strobe; wrapping it must not make it quiet."""
    t = Timed(dio.Absent(), clock=_never, capacity=8)

    with pytest.raises(RuntimeError, match="no DIO card"):
        t.emit(32)

    assert t.sent == 0
    assert t.flush(tmp_path, P) == 0
    assert not (tmp_path / WORDS).exists()


def test_overflow_counts_and_takes_n(tmp_path):
    """A word past the capacity is still strobed and still takes its `n`; it is counted
    lost, and the flush says so after the words it kept (spec §3.1)."""
    inner = dio.Simulated()
    t = Timed(inner, clock=_clock(1.0, 2.0, 3.0, 9.0), capacity=3)

    for word in (11, 12, 13, 14, 15):
        t.emit(word)

    assert inner.codes == [11, 12, 13, 14, 15]
    assert t.sent == 5
    assert t.lost == 2
    assert t.flush(tmp_path, P) == 4
    assert _rows(tmp_path) == [
        {"process": P, "n": 0, "word": 11, "at": 1.0},
        {"process": P, "n": 1, "word": 12, "at": 2.0},
        {"process": P, "n": 2, "word": 13, "at": 3.0},
        {"process": P, "lost": 2, "after_n": 2},
    ]
    assert t.lost == 0, "counted since the last flush"

    t.emit(16)
    assert t.flush(tmp_path, P) == 1
    assert _rows(tmp_path)[-1] == {"process": P, "n": 5, "word": 16, "at": 9.0}


def test_overflow_with_nothing_kept_names_no_word(tmp_path):
    """With nothing kept since the last flush, `after_n` is null."""
    inner = dio.Simulated()
    t = Timed(inner, clock=_never, capacity=0)

    t.emit(21)
    t.emit(22)

    assert inner.codes == [21, 22]
    assert t.flush(tmp_path, P) == 1
    assert _rows(tmp_path) == [{"process": P, "lost": 2, "after_n": None}]
    assert (tmp_path / WORDS).read_text() == '{"after_n": null, "lost": 2, "process": 3}\n'

    t.emit(23)
    assert t.sent == 3
    assert t.flush(tmp_path, P) == 1
    assert _rows(tmp_path)[-1] == {"process": P, "lost": 1, "after_n": None}


def test_a_later_overflow_names_the_last_word_kept_since_the_flush(tmp_path):
    t = Timed(dio.Simulated(), clock=_clock(1.0, 2.0, 3.0, 4.0), capacity=2)

    for word in (1, 2, 3):
        t.emit(word)
    t.flush(tmp_path, P)
    for word in (4, 5, 6, 7):
        t.emit(word)
    assert t.flush(tmp_path, P) == 3

    assert _rows(tmp_path)[-3:] == [
        {"process": P, "n": 3, "word": 4, "at": 3.0},
        {"process": P, "n": 4, "word": 5, "at": 4.0},
        {"process": P, "lost": 2, "after_n": 4},
    ]


def test_a_flush_with_nothing_opens_no_file(tmp_path, monkeypatch):
    """A flush runs at every boundary, most with no word since the last: it must not
    touch the disk then, not even to make the folder."""
    t = Timed(dio.Simulated(), clock=_clock(1.0), capacity=4)
    empty = tmp_path / "never" / "made"

    def refuse(*args, **kwargs):
        raise AssertionError("a file was opened")

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", refuse)
        assert t.flush(empty, P) == 0
    assert not empty.parent.exists()

    t.emit(5)
    assert t.flush(tmp_path, P) == 1
    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", refuse)
        assert t.flush(tmp_path, P) == 0, "nothing new since the last flush"


def test_forwarding():
    """`reward`, `stim_trigger` and `read` reach the inner card unchanged and untimed, and
    any other attribute is the inner card's own."""
    inner = _Recorder()
    t = Timed(inner, clock=_never, capacity=4)

    assert t.reward(True) is None
    assert t.stim_trigger() is None
    assert t.read("x") is inner.answer

    assert inner.calls == [("reward", True), ("stim_trigger",), ("read", "x")]
    assert t.sent == 0
    assert t.codes is inner.codes
    assert t.inner is inner
    with pytest.raises(AttributeError):
        t.not_on_the_card


def test_a_simulated_card_reads_through_the_wrapper():
    inner = dio.Simulated(inputs={"task_patch": True})
    t = Timed(inner, clock=_clock(1.0), capacity=4)

    assert t.read("task_patch") is True
    with pytest.raises(KeyError):
        t.read("x")
    t.emit(9)
    assert t.log is inner.log
    assert t.log == [("word", 9 << dio.FIRST_EVENT_LINE), ("strobe", True), ("strobe", False)]


def test_two_flushes_append_and_continue_n(tmp_path):
    folder = tmp_path / "session" / "xcon"
    t = Timed(dio.Simulated(), clock=_clock(1.0, 2.0, 3.0, 4.0, 5.0), capacity=4,
              mono=_clock(0.5, 0.75, 1.0, 1.25, 1.5))

    t.emit(40)
    t.emit(41)
    assert t.flush(folder, P) == 2
    first = (folder / WORDS).read_text()
    for word in (42, 43, 44):
        t.emit(word)
    assert t.flush(folder, P) == 3

    text = (folder / WORDS).read_text()
    assert text.startswith(first), "appended, not rewritten"
    assert text.endswith("\n") and len(text.splitlines()) == 5
    assert [row["n"] for row in _rows(folder)] == [0, 1, 2, 3, 4]
    assert [row["word"] for row in _rows(folder)] == [40, 41, 42, 43, 44]
    assert [row["at"] for row in _rows(folder)] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert text.splitlines()[0] == '{"at": 1.0, "mono": 0.5, "n": 0, "process": 3, "word": 40}'


def test_a_flush_whose_write_fails_keeps_its_words(tmp_path, monkeypatch):
    """A write that raises loses nothing: the words stay for the next flush, which writes
    them under their own `n`."""
    t = Timed(dio.Simulated(), clock=_clock(1.0, 2.0), capacity=4)
    t.emit(50)

    def full(*args, **kwargs):
        raise OSError("no space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", full)
        with pytest.raises(OSError):
            t.flush(tmp_path, P)
    t.emit(51)

    assert t.flush(tmp_path, P) == 2
    assert [(row["n"], row["word"]) for row in _rows(tmp_path)] == [(0, 50), (1, 51)]


def test_a_flush_and_emits_on_two_threads_lose_and_repeat_nothing(tmp_path):
    """The log's one lock: a flush on another thread takes each word once. Driven by an
    event, no sleeps: the second thread flushes while the first is between words."""
    t = Timed(dio.Simulated(), clock=_clock(*[float(i) for i in range(6)]), capacity=8)
    halfway, flushed = threading.Event(), threading.Event()

    def other():
        halfway.wait()
        t.flush(tmp_path, P)
        flushed.set()

    thread = threading.Thread(target=other)
    thread.start()
    for word in (1, 2, 3):
        t.emit(word)
    halfway.set()
    flushed.wait()
    for word in (4, 5, 6):
        t.emit(word)
    t.flush(tmp_path, P)
    thread.join()

    assert [(row["n"], row["word"]) for row in _rows(tmp_path)] == [
        (0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6)
    ]


def _held(snapshot_before, snapshot_after) -> list:
    return [
        stat
        for stat in snapshot_after.compare_to(snapshot_before, "filename")
        if stat.size_diff > 0 and stat.traceback[0].filename == codelog.__file__
    ]


class _Quiet:
    """A card that does nothing, so what is allocated is the wrapper's alone."""

    def emit(self, code: int) -> None:
        pass


def test_emit_allocates_nothing_but_the_clocks_float():
    """Hot-path discipline (CLAUDE.md, plan's Global Constraints): `emit` keeps nothing it
    allocates over 1,000 words, kept or lost, and its arrays never grow. The clock is
    `float`'s own read of one value, so the float it returns is the clock's and is held by
    nothing once stored. What `emit` costs in time is `tools/measure_lab_time.py`'s to say
    (lab-time Task 7), not this test's.

    The counter is an int past CPython's cached small ones, so each increment replaces one
    int with another. One word is sent inside the trace before the first snapshot, so both
    snapshots hold the counter's one traced int and compare like with like."""
    import tracemalloc

    value = 1234.5
    clock = value.__float__
    for capacity in (2_000, 0):
        t = Timed(_Quiet(), clock=clock, capacity=capacity)
        for _ in range(300):
            t.emit(7)
        words, instants = t._words.buffer_info(), t._at.buffer_info()
        tracemalloc.start()
        try:
            t.emit(7)
            before = tracemalloc.take_snapshot()
            for _ in range(1_000):
                t.emit(7)
            after = tracemalloc.take_snapshot()
        finally:
            tracemalloc.stop()

        assert _held(before, after) == [], capacity
        assert (t._words.buffer_info(), t._at.buffer_info()) == (words, instants)
        assert t.sent == 1_301
        assert (t.lost, t._filled) == ((0, 1_301) if capacity else (1_301, 0))


#: How long a test's blocked write waits for its release before it gives up. A bound
#: against a hang, not a timing claim: a passing run never reaches it.
_GIVE_UP_S = 5.0


class _Blocking:
    """A write seam whose first call waits for `release`, recording whether it came."""

    def __init__(self, real) -> None:
        self.real = real
        self.entered, self.release = threading.Event(), threading.Event()
        self.released: bool | None = None
        self.calls = 0

    def __call__(self, directory, text):
        self.calls += 1
        if self.calls == 1:
            self.entered.set()
            self.released = self.release.wait(_GIVE_UP_S)
        self.real(directory, text)


def test_an_emit_during_a_blocked_flush_returns_at_once(tmp_path, monkeypatch):
    """A word sent while another thread flushes must never wait on the disk (the
    coordinator's ruling, 2026-11-29): the flush holds the log's lock only to swap the
    filled buffers out, and writes outside it. The write here waits until this thread's
    `emit` has returned; were `emit` waiting on the write, the write would give up first."""
    blocking = _Blocking(codelog._append)
    monkeypatch.setattr(codelog, "_append", blocking)
    t = Timed(dio.Simulated(), clock=_clock(1.0, 2.0), capacity=4)
    t.emit(60)

    flusher = threading.Thread(target=t.flush, args=(tmp_path, P))
    flusher.start()
    assert blocking.entered.wait(_GIVE_UP_S)
    t.emit(61)
    blocking.release.set()
    flusher.join()

    assert blocking.released is True, "the emit waited on the flush's write"
    assert t.flush(tmp_path, P) == 1
    assert [(row["n"], row["word"]) for row in _rows(tmp_path)] == [(0, 60), (1, 61)]


def test_two_concurrent_flushes_write_in_n_order(tmp_path, monkeypatch):
    """The first flush's write is blocked; words are sent, and a second thread flushes.
    The second must not write until the first has, so the file stays in `n` order."""
    blocking = _Blocking(codelog._append)
    monkeypatch.setattr(codelog, "_append", blocking)
    t = Timed(dio.Simulated(), clock=_clock(*[float(i) for i in range(6)]), capacity=4)
    for word in (1, 2, 3):
        t.emit(word)

    first = threading.Thread(target=t.flush, args=(tmp_path, P))
    first.start()
    assert blocking.entered.wait(_GIVE_UP_S)
    for word in (4, 5, 6):
        t.emit(word)
    second = threading.Thread(target=t.flush, args=(tmp_path, P))
    second.start()
    # Long enough for an unordered second flush to write; an ordered one is still waiting.
    second.join(0.5)
    blocking.release.set()
    first.join()
    second.join()

    assert blocking.released is True
    assert [(row["n"], row["word"]) for row in _rows(tmp_path)] == [
        (0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6)
    ]


def test_a_failed_write_keeps_its_words_for_the_next_flush(tmp_path, monkeypatch):
    """The slice a failed write took out is kept and written first by the next flush,
    under its own `n`; words sent meanwhile follow it, and the bound holds: with the
    slice held, the log keeps `capacity` more words and counts the rest lost."""
    real = codelog._append
    t = Timed(dio.Simulated(), clock=_clock(1.0, 2.0, 3.0, 4.0), capacity=2)
    t.emit(70)
    t.emit(71)
    buffers = sorted(b.buffer_info() for b in (t._words, t._at, *t._spare))

    def full(directory, text):
        raise OSError("no space left on device")

    monkeypatch.setattr(codelog, "_append", full)
    with pytest.raises(OSError):
        t.flush(tmp_path, P)
    with pytest.raises(OSError):
        t.flush(tmp_path, P)
    for word in (72, 73, 74):
        t.emit(word)
    assert t.sent == 5 and t.lost == 1
    monkeypatch.setattr(codelog, "_append", real)

    assert t.flush(tmp_path, P) == 5
    assert _rows(tmp_path) == [
        {"process": P, "n": 0, "word": 70, "at": 1.0},
        {"process": P, "n": 1, "word": 71, "at": 2.0},
        {"process": P, "n": 2, "word": 72, "at": 3.0},
        {"process": P, "n": 3, "word": 73, "at": 4.0},
        {"process": P, "lost": 1, "after_n": 3},
    ]
    assert sorted(b.buffer_info() for b in (t._words, t._at, *t._spare)) == buffers
    assert t.flush(tmp_path, P) == 0


class _HalfWritten:
    """A file that takes the first half of a write and then fails, as a disk that fills
    (ENOSPC) or errs (EIO) mid-write leaves one: everything else is the real file's."""

    def __init__(self, real) -> None:
        self._real = real

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return self._real.__exit__(*exc)

    def write(self, data: bytes) -> int:
        self._real.write(data[: len(data) // 2])
        raise OSError(28, "No space left on device")

    def __getattr__(self, name: str):
        return getattr(self._real, name)


def test_a_partly_written_flush_leaves_nothing_and_is_written_once(tmp_path, monkeypatch):
    """**The whole-build review's M1.** A write that fails partway leaves complete rows on
    disk unless they are taken back: `append_lines` cuts the file back to where the write
    began and re-raises, so the slice the log holds is written whole at the next flush and
    every `(process, n)` appears once (wl-preproc's amendment 73: `n` is contiguous)."""
    t = Timed(dio.Simulated(), clock=_clock(*[float(i) for i in range(1, 20)]), capacity=16)
    t.emit(60)
    assert t.flush(tmp_path, P) == 1
    before = (tmp_path / WORDS).read_bytes()
    for word in range(61, 69):
        t.emit(word)

    real_open = builtins.open
    monkeypatch.setattr(codelog, "open",
                        lambda *args, **kwargs: _HalfWritten(real_open(*args, **kwargs)),
                        raising=False)
    with pytest.raises(OSError, match="No space"):
        t.flush(tmp_path, P)
    assert (tmp_path / WORDS).read_bytes() == before, "the half written is taken back"
    monkeypatch.undo()

    assert t.flush(tmp_path, P) == 8
    rows = _rows(tmp_path)
    assert [row["n"] for row in rows] == list(range(9)), "each n once, in order"
    assert [row["word"] for row in rows] == list(range(60, 69))


class _Holding(dio.Simulated):
    """A card that, sending `HELD`, records it and then waits on `go` before returning."""

    HELD = 101

    def __init__(self) -> None:
        super().__init__()
        self.inside, self.go = threading.Event(), threading.Event()

    def emit(self, code: int) -> None:
        super().emit(code)
        if code == self.HELD:
            self.inside.set()
            assert self.go.wait(5.0), "the test never let the card return"


def test_two_threads_words_are_logged_in_the_order_they_were_sent(tmp_path):
    """**The whole-build review's M2.** One thread's word is inside the card while a second
    thread sends another: the second waits for the first, so the log's order is the card's
    (the note's "in the order sent"), never the other way round."""
    card = _Holding()
    t = Timed(card, clock=_clock(1.0, 2.0), capacity=4)
    first = threading.Thread(target=t.emit, args=(_Holding.HELD,))
    first.start()
    assert card.inside.wait(5.0)
    second = threading.Thread(target=t.emit, args=(102,))
    second.start()
    second.join(0.2)
    card.go.set()
    first.join(5.0)
    second.join(5.0)
    t.flush(tmp_path, P)
    assert card.codes == [_Holding.HELD, 102]
    assert [row["word"] for row in _rows(tmp_path)] == card.codes, "logged as sent"


def test_the_module_cites_its_measurements_not_a_wait():
    """**The whole-build review's M3.** `emit`'s cost has been measured (lab-time Task 7), so the
    module says what was measured and where, not that it waits on a measurement, and each
    measurement it cites is in the repo."""
    doc = codelog.__doc__
    assert "not stated until" not in doc
    root = Path(codelog.__file__).resolve().parents[1]
    cited = re.findall(r"docs/measurements/[\w./-]+\.md", " ".join(doc.split()))
    assert {"docs/measurements/wh-dws0/2026-12-03-lab-time.md",
            "docs/measurements/dev-machine/2026-12-03-lab-time.md"} <= set(cited)
    for path in cited:
        assert (root / path).is_file(), path


def test_each_word_has_its_monotonic_instant_beside_its_stamp(tmp_path):
    """**Each word's `CLOCK_MONOTONIC` send instant** (the kiosk design §5.4a; agreed with
    wl-touchtrain 2026-12-06, its interface note §6 at `f80f1b9`): read once in the same `emit`,
    after the anchored stamp and after the card's own emit, so on the same side of the write for
    every word, and written once per word, beside `at`, never on an overflow row. The clocks here
    answer only the reads they are given (`_clock`), so a second read in one emit, or one for a
    word that was not sent or not kept, fails. Unset, it is the host's `CLOCK_MONOTONIC` itself."""
    order: list = []

    class _Ordered(dio.Simulated):
        def emit(self, code: int) -> None:
            order.append(("emit", code))
            super().emit(code)

    anchored, mono = _clock(10.0, 10.5, 11.0, 12.0), _clock(3.0, 3.25, 3.25, 4.0)

    def stamp():
        order.append("at")
        return anchored()

    def instant():
        order.append("mono")
        return mono()

    t = Timed(_Ordered(), clock=stamp, capacity=4, mono=instant)
    for word in (1, 2, 3, 4):
        t.emit(word)
    assert order == [step for word in (1, 2, 3, 4) for step in (("emit", word), "at", "mono")]
    t.emit(5)                      # past the capacity: strobed, lost, neither clock read
    assert t.flush(tmp_path, P) == 5

    rows = _rows_whole(tmp_path)
    words = [row for row in rows if "word" in row]
    assert [(row["word"], row["at"], row["mono"]) for row in words] == [
        (1, 10.0, 3.0), (2, 10.5, 3.25), (3, 11.0, 3.25), (4, 12.0, 4.0)]
    assert all(sorted(row) == ["at", "mono", "n", "process", "word"] for row in words)
    instants = [row["mono"] for row in words]
    assert instants == sorted(instants), "non-decreasing"
    assert rows[-1] == {"process": P, "lost": 1, "after_n": 3}

    refusing = Timed(_Refusing(), clock=_never, capacity=4, mono=_never)
    with pytest.raises(RuntimeError, match="refused 4130"):
        refusing.emit(4130)        # not sent, so neither instant is read

    import time

    host = Timed(dio.Simulated(), clock=_clock(1.0), capacity=1)
    before = time.clock_gettime(time.CLOCK_MONOTONIC)
    host.emit(9)
    after = time.clock_gettime(time.CLOCK_MONOTONIC)
    assert host.flush(tmp_path / "host", P) == 1
    (row,) = _rows_whole(tmp_path / "host")
    assert before <= row["mono"] <= after
    assert codelog.Timed.__init__.__kwdefaults__["mono"] is codelog.monotonic


def test_emit_still_allocates_nothing():
    """Hot-path discipline, with `mono` (the kiosk plan's Global Constraints): 1,000 words, kept
    or lost, keep nothing `emit` allocates, and none of its three arrays grows or moves; through
    each clock read once per kept word, both of them `float`'s own read of one value, and through
    the host's `CLOCK_MONOTONIC` itself, whose float is held by nothing once stored."""
    import tracemalloc

    value = 1234.5
    for mono in (value.__float__, codelog.monotonic):
        for capacity in (2_000, 0):
            t = Timed(_Quiet(), clock=value.__float__, capacity=capacity, mono=mono)
            for _ in range(300):
                t.emit(7)
            arrays = (t._words.buffer_info(), t._at.buffer_info(), t._mono.buffer_info())
            tracemalloc.start()
            try:
                t.emit(7)
                before = tracemalloc.take_snapshot()
                for _ in range(1_000):
                    t.emit(7)
                after = tracemalloc.take_snapshot()
            finally:
                tracemalloc.stop()

            assert _held(before, after) == [], (mono, capacity)
            assert (t._words.buffer_info(), t._at.buffer_info(),
                    t._mono.buffer_info()) == arrays
            assert (t.lost, t._filled) == ((0, 1_301) if capacity else (1_301, 0))
