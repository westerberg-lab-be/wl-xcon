"""The eye tracker's side of a test (XC-958): `wlx taskd` killed, in one process."""

from __future__ import annotations


def killed(tracker) -> None:
    """`tracker`'s program gone at once: nothing more is sent or written, and its lock is free."""
    tracker.keeper.gone()
    tracker.beside.gone()
    if tracker._alone is not None:
        tracker._alone.close()
