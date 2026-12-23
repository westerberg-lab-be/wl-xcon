"""**A kiosk's dose on the disk before its pump is told** (the kiosk design §5.5a; the PI,
2026-12-13, asked in the UI: a killed program or a power cut in the middle of a trial must not lose
the record of water the animal may have drunk).

`Recorded` stands in front of the kiosk's pump, whichever it is (`bridge.Pump`, a simulated one),
and is the only way to it: what charges a dose calls its `deliver`, as it would the pump's. A dose
is **handed over** there, in a trial's frame, and that is all the frame does: a slot made beforehand
is filled and queued, nothing is written and nothing waited for. **A thread of its own then writes
the dose as one line of `<sid>/kiosk/dose_intents.jsonl`, syncs the file, and only then gives it to
the pump**, once. A write or a sync the disk refuses gives nothing (`Unrecorded`). At the trial's
end `settle` waits for that and then for the pump's own answers, and says what became of each dose.

So whenever the process dies, every dose the pump may have been told to give has its line, whole and
synced; a restart reads them back (`read`; `kiosk._Doses`). The converse does not hold: a line may
be of a dose never sent, which a restart counts as charged and never as received.

**On a rig there is none of this**: only `kiosk.Kiosk` builds one.
"""

from __future__ import annotations

import json
import os
import queue
import threading
import weakref
from collections.abc import Callable
from pathlib import Path

from wl_xcon import bridge, codelog

#: **The kiosk's doses as they were about to be given**, in `<sid>/kiosk/`: one JSON line a dose.
INTENTS = "dose_intents.jsonl"
#: How long a trial's end waits for its doses' lines to be on the disk, in seconds, before it
#: withdraws the ones that are not. An engineering default, unmeasured: far longer than a working
#: disk's sync (`tools/measure_dose_record.py` times this computer's), far shorter than an animal's
#: patience.
RECORD_S = 2.0
#: The doses handed over in one trial before a slot is made in the frame, as `kiosk.CHARGE_SLOTS`.
SLOTS = 8

#: What is said of a dose the process's stop cut short where nothing can say whether the pump ran.
CUT_SHORT = "this computer's kiosk program stopped while the dose was being given"

_WAITING, _GIVING, _SENT, _FAILED = range(4)


class Unrecorded(RuntimeError):
    """**A dose not given, since its record was not on the disk**; says why."""


class Handed:
    """**One dose handed over**: its number, its earner as the trial was bound (`(animal, source,
    by)`, or `None` for a press), its count, its mL, the instant it was asked for, the drinker a
    staff assertion had named, the trial it was earned in, and a press's own row. Then what became
    of it."""

    __slots__ = ("dose", "earner", "doses", "ml", "at", "drinker", "trial", "press", "state", "why")

    def __init__(self) -> None:
        self.dose, self.doses, self.ml, self.at = 0, 0, 0.0, 0.0
        self.earner = self.drinker = self.trial = self.press = None
        self.state, self.why = _SENT, None


class Recorded:
    """**The kiosk's pump, each dose on the disk first** (the module docstring). `fill` fills a
    `Handed` with the dose just charged, or raises: a dose no ledger charged has no line and is not
    given. `row` makes its line's fields, off the frame. Everything else asked of the pump is the
    pump's own answer.

    **The thread is the pump's own to refuse** (`threaded` false, as `bridge.Port`'s is in a test
    that moves the clock by hand): each step is then taken in the call, in the same order."""

    def __init__(self, pump, path: Path, fill: Callable[[Handed, float], None],
                 row: Callable[[Handed], dict]) -> None:
        self.pump = pump
        self.path = Path(path)
        self._fill, self._row = fill, row
        self._ready = getattr(pump, "ready", None)
        self._settles = getattr(pump, "settle", None)
        self._threaded = getattr(pump, "threaded", True)
        self._handed = [Handed() for _ in range(SLOTS)]
        self._count = 0
        self._open = False
        #: **The first dose of this trial known not to be given**, as an exception, until `settle`
        #: takes
        #: it: what the trial's frames end it on (`kiosk._Faults`), one attribute read.
        self.failed: BaseException | None = None
        #: Held while a dose is given to the pump, and while `settle` withdraws one, so a dose is
        #: either
        #: sent or withdrawn. Never taken in a frame.
        self._changed = threading.Condition()
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()

    def __getattr__(self, name: str):
        if name == "pump":  # not built yet
            raise AttributeError(name)
        return getattr(self.pump, name)

    def begin(self) -> None:
        """**The file made, and it and its folders synced**, before any dose: a synced line in a
        file
        whose folder's entry a power cut loses would be lost with it. Then the thread. `OSError`
        from the
        disk."""
        with self.path.open("a", encoding="utf-8") as out:
            os.fsync(out.fileno())
        for folder in self.path.parents[:3]:
            _synced(folder)
        self._open = True
        if self._threaded:
            threading.Thread(target=_work, args=(weakref.ref(self), self._jobs),
                             name="dose records", daemon=True).start()
            # A kiosk let go without its `close` lets its thread go too.
            weakref.finalize(self, self._jobs.put, None)

    def deliver(self, ml: float) -> None:
        """**`ml`, already charged, handed over** (`welfare.Pump`): in a trial's frame, so it writes
        nothing and waits for nothing. Refused at once, and never recorded, where the pump can
        already
        say it is not ready."""
        if not self._open:
            raise Unrecorded("its record is not open")
        if self._count == len(self._handed):
            self._handed.append(Handed())
        handed = self._handed[self._count]
        self._fill(handed, ml)
        why = None if self._ready is None else self._ready(handed.doses)
        if why is not None:
            raise bridge.Failed(why)
        handed.state, handed.why = _WAITING, None
        self._count += 1
        if self._threaded:
            self._jobs.put(handed)
            return
        self._take(handed)
        if handed.state == _FAILED:
            self._count -= 1
            self.failed = None
            raise handed.why

    def _take(self, handed: Handed) -> None:
        """**One dose recorded, then sent** (the module docstring), in this order and no other."""
        try:
            codelog.append_lines(self.path, json.dumps(self._row(handed), sort_keys=True) + "\n")
            _synced(self.path)
        except Exception as refused:  # noqa: BLE001 -- whatever refused the line, nothing is given
            why: BaseException | None = Unrecorded(
                f"its record could not be written to this computer's disk: "
                f"{getattr(refused, 'strerror', None) or refused}")
        else:
            why = None
        with self._changed:
            if handed.state != _WAITING:
                return  # withdrawn meanwhile: never sent
            if why is None:
                handed.state = _GIVING
                try:
                    self.pump.deliver(handed.ml)
                except Exception as failed:  # noqa: BLE001 -- the pump's, said by `settle`
                    why = failed
            handed.state, handed.why = (_SENT, None) if why is None else (_FAILED, why)
            if why is not None and self.failed is None:
                self.failed = why
            self._changed.notify_all()

    def settle(self, wait: bool = True) -> dict[int, object]:
        """**What became of each dose handed over since the last `settle`**, by its number: `None`
        for
        one the pump took, else why it is not known to have. Waits, so it is called at a trial's end
        or a
        press's: for each dose's record and its send, `RECORD_S` at most, then for the pump's own
        answers
        (`bridge.Port.settle`). **Not `wait`** (a stop that cut the wait short): as they stand now.

        **A dose still not sent is withdrawn**, and never is. A stop that cuts this short too loses
        nothing: the next call answers for the same doses."""
        handed = self._handed[:self._count]
        if not handed:
            return {}
        with self._changed:
            if wait and self._threaded:
                self._changed.wait_for(
                    lambda: all(one.state != _WAITING for one in handed), RECORD_S)
            for one in handed:
                if one.state == _WAITING:
                    one.state = _FAILED
                    one.why = Unrecorded(
                        f"its record was not on this computer's disk within {RECORD_S:g} s" if wait
                        else "the kiosk's program stopped before its record was on the disk")
                elif one.state == _GIVING:
                    # Without a thread, a stop raised inside the pump's own call: it may have run.
                    one.state, one.why = _FAILED, bridge.Failed(CUT_SHORT)
        sent = [one for one in handed if one.state == _SENT]
        said: tuple = (None,) * len(sent)
        if sent and self._settles is not None:
            said = self._settles(wait)
        answers = {one.dose: one.why for one in handed if one.state == _FAILED}
        for index, one in enumerate(sent):
            answers[one.dose] = (said[index] if index < len(said)
                                 else "the bridge did not say it took a dose")
        # New slots for the withdrawn: the thread may hold one still, and must never find another
        # dose
        # in it.
        for index, one in enumerate(handed):
            if isinstance(one.why, Unrecorded):
                self._handed[index] = Handed()
        self._count, self.failed = 0, None
        return answers

    def sync(self, path: Path) -> None:
        """**`path` synced, off the frame and not waited for**: the session log, as a boundary
        leaves it."""
        if self._threaded:
            self._jobs.put(path)
        else:
            _tried(path)

    def close(self) -> None:
        """No dose after this."""
        self._open = False
        if self._threaded:
            self._jobs.put(None)


def behind(pump):
    """The pump itself, where `pump` is a kiosk's `Recorded`: what it is, for a pre-flight."""
    return pump.pump if isinstance(pump, Recorded) else pump


def _work(ref: "weakref.ref[Recorded]", jobs: queue.SimpleQueue) -> None:
    """`Recorded`'s thread: each job in turn, until `None`. Holds the pump only while it works."""
    while (job := jobs.get()) is not None:
        if isinstance(job, Path):
            _tried(job)
            continue
        recorded = ref()
        if recorded is None:
            return
        recorded._take(job)
        del recorded, job


def _synced(path: Path) -> None:
    """`path`'s bytes, or a folder's entries, on the disk before this returns. `OSError` from the
    disk."""
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def keep(path: Path) -> None:
    """**A file just made, and its place in its folder, synced**, waiting for it: what a kiosk
    cannot be resumed without, as it opens."""
    _tried(path)
    _tried(path.parent)


def _tried(path: Path) -> None:
    try:
        _synced(path)
    except OSError:
        pass  # What it holds was written; a disk that is failing refuses the next dose, which is said.


def read(path: Path) -> list[tuple[int, dict]]:
    """**The doses the file holds, each with its line's number**; a line a kill tore is passed over,
    since its dose was never sent. None where there is no file: a kiosk of before it. Raises
    `OSError` or `ValueError` for one that cannot be read."""
    if not path.exists():
        return []
    found = []
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            found.append((number, row))
    return found
