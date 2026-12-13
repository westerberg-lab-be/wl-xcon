"""**A kiosk that dies** (the kiosk design §5.5a), for `test_kiosk_write_first.py`: run as a
program, it opens or restarts a kiosk on the simulated cage under `root`, gives doses, and kills
itself outright (SIGKILL) at the step it is told, so what the next process finds on the disk is what
a killed one left. Never collected.

    python _kiosk_killed.py ROOT open|restart earned|press STAGE

The pump is the truth: each dose it is told to give is a line of `ROOT/pumped.txt` before anything
else runs, written straight to the file, so it outlives the kill. The dose the kill falls on is the
second one (`STAGES`), the first being whole on the disk by then; a restart's stages fall on its own
writes.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

import _cage
from wl_xcon import codelog, hostclock, kiosk, link, welfare

ANIMALS = ("ab01", "cd02")
#: Where a kill can fall, in the order a dose passes them, and whether the pump has run by then.
STAGES = {
    "charged": False, "before the line": False, "half the line": False, "before the sync": False,
    "before the send": False, "sent": True, "answered": True, "half the charged row": True,
    "before the attributed row": True, "half the attributed row": True, "filed": True,
}
#: Where a kill can fall in the restart that finds an uncertain dose.
RESTARTS = ("half the charged row", "before the attributed row", "half the attributed row", "filed")


def die() -> None:
    """This process killed here: its thread goes no further, however long the kill takes to land."""
    os.kill(os.getpid(), signal.SIGKILL)
    while True:
        time.sleep(1.0)


class Pump(welfare.Simulated):
    """A pump that writes each dose it gives where a kill cannot reach it."""

    def __init__(self, root: Path) -> None:
        super().__init__()
        self._file = os.open(root / "pumped.txt", os.O_WRONLY | os.O_CREAT | os.O_APPEND)
        self.given = len((root / "pumped.txt").read_text().splitlines())

    def deliver(self, ml: float) -> None:
        os.write(self._file, f"{ml!r}\n".encode())
        self.given += 1
        super().deliver(ml)


def pumped(root: Path) -> list[float]:
    """What the pump really gave, in order."""
    return [float(line) for line in (root / "pumped.txt").read_text().splitlines()]


def on(root: Path, *, wall: float = _cage.WALL, again: bool = False):
    """The cage and its service on `root`, at wall instant `wall`; `again`, its files there
    already."""
    from test_kiosk_open import _service

    cage = _cage.Cage(root, [_cage.Animal(animal, bounds=not again, assignment=not again)
                             for animal in ANIMALS], [], {1: "cd02"}, wall_start=wall)
    cage.pump = Pump(root)
    service = _service(cage)
    service.identity = cage.asserted
    return cage, service


def _half(path: Path, text: str) -> None:
    with open(path, "ab", buffering=0) as out:
        out.write(text.encode()[:len(text) // 2])
    die()


def _armed(cage, stage: str, dose: int) -> None:
    """The kill set at `stage` of dose `dose`."""
    append, sync = codelog.append_lines, os.fsync
    intents = "dose_intents.jsonl"
    written = [False]

    def of(text: str, kind: str) -> bool:
        return f'"kind": "{kind}"' in text and f'"dose": {dose},' in text

    def append_lines(path, text):
        path = Path(path)
        if path.name == intents and f'"dose": {dose},' in text:
            if stage == "before the line":
                die()
            if stage == "half the line":
                _half(path, text)
            written[0] = True
        if path.name == "session.jsonl":
            if stage == "half the charged row" and of(text, "charged"):
                _half(path, text)
            if stage == "before the attributed row" and of(text, "attributed"):
                die()
            if stage == "half the attributed row" and of(text, "attributed"):
                _half(path, text)
        append(path, text)
        if stage == "filed" and path.name == "session.jsonl" and of(text, "attributed"):
            die()

    def fsync(handle):
        if stage == "before the sync" and written[0]:
            die()
        sync(handle)

    codelog.append_lines, os.fsync = append_lines, fsync
    deliver = Pump.deliver

    def delivered(pump, ml):
        if pump.given + 1 == dose and stage == "before the send":
            die()
        deliver(pump, ml)
        if pump.given == dose and stage == "sent":
            die()

    Pump.deliver = delivered
    if stage == "charged":
        charged = welfare.Ledger.charged

        def charge(ledger, number, *args, **kwargs):
            charged(ledger, number, *args, **kwargs)
            if number == dose:
                die()

        welfare.Ledger.charged = charge
    if stage == "answered":
        settle = kiosk.Kiosk._settle

        def settled(kept):
            had = dose in kept._given
            settle(kept)
            if had:
                die()

        kiosk.Kiosk._settle = settled


def main(root: Path, what: str, kind: str, stage: str) -> None:
    from test_kiosk_controls import _scripted
    from test_kiosk_doses import _boundary, _earn
    from test_kiosk_open import _block, _kiosk_open
    from test_service import BY, _step

    # This computer's clock, read as synchronized, as `conftest` reads it for the suite's own
    # process.
    hostclock.for_row = lambda kind, read_at: hostclock.Reading("test", True, None, None, read_at)
    hostclock.for_warning = lambda read_at: hostclock.Reading("test", True, None, None, read_at)
    root.mkdir(exist_ok=True)
    again = what == "restart"
    cage, service = on(root, wall=_cage.WALL + (600.0 if again else 0.0), again=again)
    if stage in STAGES:
        _armed(cage, stage, 2)
    if again:
        _step(service)
        return
    _step(service, _kiosk_open(kiosk=_block(manual_doses=3)))
    assert service.kiosk is not None, service.refusals
    _scripted(service, {animal: "target" for animal in ANIMALS})
    for animal in ANIMALS:
        assert service.kiosk.open_lane(animal, cage.clock.wall()) is not None
    _earn(service, "ab01")
    _boundary(service)
    cage.clock.advance(5.0)
    if kind == "press":
        _step(service, link.ManualReward(by=BY))
    else:
        _earn(service, "ab01")
    # Nobody was seen drinking it: its drinker is known only as the kiosk's End makes it known.
    service.kiosk._attribute(final=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]), *sys.argv[2:])
