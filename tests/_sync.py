"""**A sync box for a test's service** (XC-460; the sync box client's plan, Tasks 2 and 3): `box`,
wl-sync's rules in process (`syncbox.Simulated`) minting above the service's own `--root`, which
every test service that is no demo service is built with, so its opens take their number from a
box as a rig's do; and `Raising`, a box a test gives where nothing may ask one.

**A test's box keeps its own clock, on `DAY`** (Task 3), as a real box mints on its own clock and
never on the rig's: so a test's first session is `2027-01-14_01`, the next `_02`, whatever day the
test runs, and no test's number turns over at midnight. A test that moves the day passes a clock.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from pathlib import Path

from wl_xcon import syncbox

#: The day a test's box mints on: the day the tests' session numbers were written for.
DAY = "2027-01-14"


def on_the_day() -> float:
    """Noon of `DAY`, local time: a test box's clock."""
    return datetime.datetime.fromisoformat(f"{DAY}T12:00:00").timestamp()


def number(index: int) -> str:
    """The `index`th number a test's box mints on `DAY`: `number(1)` is `2027-01-14_01`."""
    return f"{DAY}_{index:02d}"


def box(root: Path, wall_clock: Callable[[], float] | None = None, *,
        faults: list | None = None) -> syncbox.Simulated:
    """The simulated box for a service whose `--root` is `root`, minting on `wall_clock`, `DAY`'s
    noon (`on_the_day`) where none is given; `faults` taken in order (`syncbox.FAULTS`)."""
    return syncbox.Simulated(Path(root), on_the_day if wall_clock is None else wall_clock,
                             faults=faults)


class Raising:
    """**A box that raises if asked**: every call fails the test, saying which, and is recorded in
    `asked`. For a path that must never reach the box (a demo, a refused open)."""

    address = "raising"

    def __init__(self) -> None:
        self.asked: list[tuple[str, object]] = []

    def _asked(self, verb: str, argument: object):
        self.asked.append((verb, argument))
        raise AssertionError(
            f"the sync box was asked ({verb} {argument!r}), and nothing here may ask it")

    def open(self, request_id: str):
        return self._asked("open", request_id)

    def close(self, session_id: str):
        return self._asked("close", session_id)

    def current(self):
        return self._asked("current", None)


class Gives:
    """**A box that answers every open with `session_id`**, whatever wl-sync would mint: for the
    numbers the service must refuse whatever the box (a malformed one, one already used), which
    `Simulated` never gives. Records each call in `asked`; a close is answered as closed."""

    address = "gives"

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.asked: list[tuple[str, object]] = []

    def open(self, request_id: str) -> syncbox.Opened:
        self.asked.append(("open", request_id))
        return syncbox.Opened(self.session_id, "2027-01-14T12:00:00+00:00", None)

    def close(self, session_id: str) -> syncbox.Closed:
        self.asked.append(("close", session_id))
        return syncbox.Closed(session_id, None)

    def current(self) -> syncbox.Current:
        self.asked.append(("current", None))
        return syncbox.Current(None, None)
