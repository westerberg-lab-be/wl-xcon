"""**A sync box for a test's service** (XC-460; the sync box client's plan, Task 2): `box`,
wl-sync's rules in process (`syncbox.Simulated`) minting above the service's own `--root`, on the
test's wall, which every test service that is no demo service is built with, so its opens take
their number from a box as a rig's do; and `Raising`, a box a test gives where nothing may ask one.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from wl_xcon import syncbox


def box(root: Path, wall_clock: Callable[[], float], *, faults: list | None = None
        ) -> syncbox.Simulated:
    """The simulated box for a service whose `--root` is `root` and whose wall is `wall_clock`
    (the service's own, so the box mints on the day the service reads); `faults` taken in order
    (`syncbox.FAULTS`)."""
    return syncbox.Simulated(Path(root), wall_clock, faults=faults)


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
