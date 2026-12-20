"""**Stand-in codes for the four token events** (the reward structure plan's Task 18), for tests.

A task declaring tokens is refused at load while its allocation lacks `TOKEN_GAINED`,
`TOKEN_LOST`, `TOKEN_EXCHANGED` or `HAND_TOKEN` (`check`'s `unallocated-token-code`), and no
allocation gives them yet: their numbers are asked of wl-xtasks (ADR-0007; `codes.UNNUMBERED`).
So a test that runs a token task runs it against `tasks/allocation.py` with these four beside its
own, at numbers no allocation here uses (the provisional numbers stop at 4145; the kiosk tests'
stand-in `RESPONSE_TOUCH` is 4200). **Stand-ins, never a proposal for the real numbers.**

`allocation_file` writes that allocation as a file a session loads (a session reads its allocation
from its path, `SessionSpec.allocation`); `service` is `test_start_block`'s service using it.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "tasks" / "allocation.py"

#: The stand-ins, by number.
STAND_INS = {4210: "TOKEN_GAINED", 4211: "TOKEN_LOST", 4212: "TOKEN_EXCHANGED", 4213: "HAND_TOKEN"}
#: And by name.
CODE = {name: code for code, name in STAND_INS.items()}


def given(allocation):
    """`allocation` with the four stand-ins beside its own task events."""
    return dataclasses.replace(allocation, task_events={**allocation.task_events, **STAND_INS})


def allocation():
    """`tasks/allocation.py`'s allocation with the four stand-ins."""
    from wl_xcon.cli import _load_allocation

    return given(_load_allocation(BASE))


def allocation_file(where: Path) -> Path:
    """Write `allocation()` as an allocation file at `where/token_allocation.py`; returns its path."""
    path = Path(where) / "token_allocation.py"
    path.write_text(
        "import dataclasses\n"
        "from pathlib import Path\n"
        "from wl_xcon.cli import _load_allocation\n"
        f"_BASE = _load_allocation(Path({str(BASE)!r}))\n"
        "ALLOCATION = dataclasses.replace(\n"
        f"    _BASE, task_events={{**_BASE.task_events, **{STAND_INS!r}}})\n")
    return path


def service(folders):
    """`test_start_block._service(folders)` with the stand-ins: its allocation, and its sessions',
    from a file beside the folders."""
    from test_start_block import _service

    from wl_xcon.cli import _load_allocation

    made = _service(folders)
    path = allocation_file(Path(folders[2]).parent)
    made.allocation, made.allocation_path = _load_allocation(path), str(path)
    return made
