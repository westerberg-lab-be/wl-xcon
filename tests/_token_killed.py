"""**A token run that dies** (the token design's §10, item T6; the reward structure plan's Task 16,
its Review Focus 4), for `test_token_exchange.py`: run as a program, it opens a session on the
simulators over the folders `test_token_exchange._token_task` made under `ROOT`, plays right trials,
exchanging up to four tokens every third completed trial, and kills itself outright (SIGKILL) at
the step of trial 3's exchange it is told -- or, `between runs`, once a person's stop has ended the
run with its tokens held (XC-823) -- so what the next process finds on the disk is what a killed one
left. Never collected.

    python _token_killed.py ROOT STAGE WALL

`WALL` is the test's own `_sessions.WALL`, the instant its services' wall reads, taken here too: this
process imports the suite's modules afresh, minutes later under a full suite's load, and a record
written later than the wall of the service that resumes it is not resumed.

The pump is the truth: each amount it is told to give is a line of `ROOT/pumped.txt` before anything
else runs, written straight to the file, so it outlives the kill.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

from wl_xcon import hostclock, tokens, welfare

#: Where a kill can fall, in the order trial 3 passes them (`test_token_exchange.STEPS`), and in
#: its frames, as its `Token` fires.
STAGES = ("before the row", "after the row", "after the dose", "after the line", "in the trial",
          "between runs")
#: The trial whose exchange the kill falls in, and what the exchange pays.
TRIAL, EXCHANGE_ML = 3, 0.40


def die() -> None:
    """This process killed here: its thread goes no further, however long the kill takes to land."""
    os.kill(os.getpid(), signal.SIGKILL)
    while True:
        time.sleep(1.0)


class Pump(welfare.Simulated):
    """A pump that writes each amount it gives where a kill cannot reach it."""

    def __init__(self, root: Path) -> None:
        super().__init__()
        self._file = os.open(root / "pumped.txt", os.O_WRONLY | os.O_CREAT | os.O_APPEND)

    def deliver(self, ml: float) -> None:
        os.write(self._file, f"{ml!r}\n".encode())
        super().deliver(ml)


def pumped(root: Path) -> list[float]:
    """What the pump really gave, in order."""
    path = root / "pumped.txt"
    return [float(line) for line in path.read_text().splitlines()] if path.exists() else []


def _armed(stage: str, pump: Pump) -> None:
    """The kill set at `stage` of trial 3's exchange."""
    if stage == "before the row":
        tokens.Bank.spend = lambda *_: die()
    elif stage == "after the row":
        welfare.Rig.exchange = lambda *_: die()
    elif stage == "after the dose":
        deliver = pump.deliver

        def delivered(ml):
            deliver(ml)
            if ml == EXCHANGE_ML:
                die()

        pump.deliver = delivered
    elif stage == "in the trial":
        token = welfare.Rig.token
        fired = [0]

        def fires(rig, count, frame, name=None):
            token(rig, count, frame, name)
            fired[0] += 1
            if fired[0] == TRIAL:
                die()

        welfare.Rig.token = fires


def main(root: Path, stage: str, wall: str) -> None:
    import _sessions

    _sessions.WALL = float(wall)
    from test_start_block import JAKE, UNKNOWN, _open, _start, _step, _trial

    from _token_codes import service as _service

    from wl_xcon.link import Stop

    # This computer's clock, read as synchronized, as `conftest` reads it for the suite's own
    # process.
    hostclock.for_row = lambda kind, read_at: hostclock.Reading("test", True, None, None, read_at)
    hostclock.for_warning = lambda read_at: hostclock.Reading("test", True, None, None, read_at)
    if stage not in STAGES:
        raise SystemExit(f"no stage {stage!r}; one of {STAGES}")
    folders = (root / "subjects", root / "tasks", root / "sessions")
    service = _service(folders)
    _step(service, _open())
    session = service.session
    pump = Pump(root)
    session.pump = session.welfare.pump = pump
    _armed(stage, pump)

    def built(trial, values, index):
        if stage == "after the line" and index == TRIAL:
            die()
        if index == 9:
            service.link.queue(Stop(by=JAKE))
        return _trial("right", values)

    session.world = built
    _step(service, _start(acknowledged=(*UNKNOWN,)))
    if stage == "between runs":
        # **Between runs** (XC-823; the plan's Task 18): the run a person stopped has ended, its
        # tokens held for a pay-out, and the process dies before anyone pays them out.
        die()
    raise SystemExit("the run ended and nothing killed it")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
