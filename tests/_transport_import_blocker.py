"""Run in a fresh subprocess by `test_no_transport_leak.py` -- never imported in
this process, and never collected by pytest itself (its name does not match
`test_*.py`).

**What is blocked, and why.** `zmq` and `msgpack` (the console transport, ADR-0003) and
`jwt` and `cryptography` (the `signin` extra: `signin.py` is the only module that imports
PyJWT, and `wlx serve` imports `signin` only when `--https` is given). Each self-check
below must be refused *for its own name*: `import jwt` raises through `cryptography`
too, so a bare "it raised" could not tell a missing `jwt` entry from a present one.

**Why a subprocess at all.** Once `zmq` or `msgpack` has been imported anywhere in a
process, `sys.modules` caches it, and every later `import zmq` returns the cached
module without ever consulting `sys.meta_path` again. By the time this repository's
test suite reaches any single test, `tests/test_link.py` has almost certainly already
imported real `zmq`/`msgpack` (its `ZmqLink`/`ZmqConsole` tests need them), so a
blocker installed in that same process would protect nothing. Only a fresh
interpreter, with the blocker installed before either name is first imported, proves
the property this file exists to prove: that `wl_xcon.link`,
`wl_xcon.taskd`, and (since Task 6's fix round 1 added the module-level
`from wl_xcon import link as _link` that `wlx console`/`wlx run --link` use)
`wl_xcon.cli` do not require a transport dependency to import.

**Why `find_spec`, never `find_module`.** Task 1 of this slice originally shipped a
verification using a `sys.meta_path` finder that defined only `find_module`. Task 1's
own fix round found that hook silently inert on this interpreter (Python 3.13.9):
`importlib`'s finder protocol no longer falls back to the legacy hook, so a
`find_module`-only finder is skipped outright and a real `import zmq` sails straight
through it while the check goes on to report success -- a check that cannot fail,
which is exactly what `CLAUDE.md`'s `tools/mutate.py` rule exists to catch, just
written by hand instead of as a pytest test. This script uses `find_spec`, and proves
the block can fail (`import zmq` and `import msgpack` must each raise) before it
trusts anything the block appears to protect.
"""

from __future__ import annotations

import sys
from pathlib import Path

# This worktree's own source, ahead of anything else on sys.path. R9 (see
# .superpowers/sdd/2026-09-19-p4d1-console-link/progress.md): the shared conda base
# env used to run this suite holds an editable install of wl_xcon pointing at
# the MAIN checkout, not this worktree, so a subprocess given no explicit path would
# silently prove this property of the wrong tree. Computed relative to this file
# rather than hard-coded, so the check is correct regardless of where this worktree
# (or its eventual merge into `main`) happens to live on disk.
_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

for _mod in ("zmq", "msgpack", "jwt", "cryptography"):
    assert _mod not in sys.modules, f"{_mod} already imported before the blocker was installed"


class _Blocker:
    """A meta-path finder that raises for `zmq`, `msgpack`, `jwt` and `cryptography`
    and defers to the next finder for everything else. The raised `ImportError` carries
    `name`, so a caller can tell which module was refused. `find_spec`, never `find_module` -- see the module
    docstring above."""

    blocked = {"zmq", "msgpack", "jwt", "cryptography"}

    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in self.blocked:
            raise ImportError(f"simulated absence: {name} is not installed", name=name)
        return None


sys.meta_path.insert(0, _Blocker())

# Prove the blocker can fail before trusting anything it appears to protect.
_failed_to_block = []
for _mod in ("zmq", "msgpack", "jwt", "cryptography"):
    try:
        __import__(_mod)
    except ImportError as exc:
        # The refusal must be of THIS name. `import jwt` also raises when only
        # `cryptography` is blocked (PyJWT imports it), so a bare "it raised" would
        # pass for `jwt` with `jwt` missing from the blocked set.
        if exc.name != _mod:
            print(f"NOT BLOCKED: import {_mod} raised for {exc.name!r}, not for itself")
            _failed_to_block.append(_mod)
        else:
            print(f"BLOCKED: import {_mod} raised ({exc})")
    else:
        print(f"NOT BLOCKED: import {_mod} succeeded -- the blocker did not engage")
        _failed_to_block.append(_mod)

if _failed_to_block:
    print(
        f"ABORT: blocker did not prove it can fail for {_failed_to_block}; "
        f"not trusting the import checks that would follow"
    )
    sys.exit(1)

import wl_xcon.link as _link  # noqa: E402
import wl_xcon.taskd as _taskd  # noqa: E402
# Task 6's fix round 1: `cli.py` now does `from wl_xcon import link as
# _link` at module level (`wlx console`, `wlx run --link` need `link.Telemetry`/
# `ZmqLink`/etc. by name). `wlx run` with no `--link` is exactly "a rig operator
# running wlx run from a terminal" this module's own docstring names -- if that
# import ever stopped being lazy inside `link.py` itself, this is the file that
# would first drag `zmq`/`msgpack` in behind it, and this check would miss that
# regression entirely if `cli` were never added here.
import wl_xcon.cli as _cli  # noqa: E402
# P4d-2b b1 and b2b: the browser console's three modules. `serve` reaches `zmq` only
# through `link.ZmqConsole`, inside its telemetry thread, and reaches `jwt` only through
# `signin`, which it imports only when `--https` is given; so importing it -- or `web`
# and `health`, which it renders with -- must acquire no transport and no sign-in library.
import wl_xcon.health as _health  # noqa: E402
import wl_xcon.serve as _serve  # noqa: E402
import wl_xcon.web as _web  # noqa: E402
# Build E: the display's shared-memory region, which the rig service maps every session. It moves
# the screen through `mmap`, `flock` and a futex, and must import with neither transport, on every
# computer (it refuses to open a region off Linux x86-64, but importing it is not opening one).
import wl_xcon.shm as _shm  # noqa: E402
# Build E's Task 2: what crosses to the display. It packs the layout message with msgpack, imported
# inside the functions that pack, so the rig service imports it without the console extra.
import wl_xcon.display as _display  # noqa: E402
# wl-xlivefeed's Task 2: the trial stream, which `taskd` holds as `Off` in every session. It imports
# `zmq` only inside `ZmqTrialStream` and the key's functions, so the rig without the console extra
# imports it, and its `Off` offers nothing.
import wl_xcon.trialstream as _trialstream  # noqa: E402

# Not just "it imported" -- imported from THIS worktree, not a stale editable-install
# target (R9 again). A path from outside _REPO_ROOT would mean this whole script
# proved the property of a different tree. `Path.is_relative_to`, not
# `str.startswith` -- fix round 1, minor: a sibling checkout named e.g.
# "p4d1-console-link-old" would satisfy a bare string prefix match without
# actually being inside this worktree.
for _name, _mod in (
    ("link", _link),
    ("taskd", _taskd),
    ("cli", _cli),
    ("health", _health),
    ("serve", _serve),
    ("web", _web),
    ("shm", _shm),
    ("display", _display),
    ("trialstream", _trialstream),
):
    _resolved = Path(_mod.__file__).resolve()
    if not _resolved.is_relative_to(_REPO_ROOT):
        print(f"ABORT: wl_xcon.{_name} imported from outside this worktree: {_resolved}")
        sys.exit(1)

print(f"PASS: wl_xcon.link imported ({_link.__file__})")
print(f"PASS: wl_xcon.taskd imported ({_taskd.__file__})")
print(f"PASS: wl_xcon.cli imported ({_cli.__file__})")
print(f"PASS: wl_xcon.health imported ({_health.__file__})")
print(f"PASS: wl_xcon.serve imported ({_serve.__file__})")
print(f"PASS: wl_xcon.web imported ({_web.__file__})")
print(f"PASS: wl_xcon.shm imported ({_shm.__file__})")
print(f"PASS: wl_xcon.display imported ({_display.__file__})")
print(f"PASS: wl_xcon.trialstream imported ({_trialstream.__file__})")
_off = _trialstream.Off()
_framed = _trialstream.frames("{}", publisher="0" * 16, seq=0, session="s", task="t", run=0,
                              demo=False)
if _off.offer("{}", session="s", task="t", run=0, demo=False) is not None or _off.endpoint:
    print("ABORT: trialstream.Off offered something")
    sys.exit(1)
for _mod in ("zmq", "msgpack"):
    if _mod in sys.modules:
        print(f"ABORT: {_mod} was imported by trialstream.Off or frames")
        sys.exit(1)
print(f"PASS: trialstream.Off offered nothing and frames made {len(_framed)} parts, "
      f"with no transport")

# Build E's Task 6: and the client runs with neither. A trial paced on the no-op display, through
# `display.Paced` and a `screen.Resolver`, and a shared-memory `Display` made (it attaches only when
# asked, and only on Linux): nothing the trial loop's display path touches needs a transport.
from wl_xcon import screen as _screen  # noqa: E402
from wl_xcon.run import Quiet as _Quiet, run_trial as _run_trial  # noqa: E402
from wl_xcon.task import After as _After, On as _On, Outcome as _Outcome  # noqa: E402
from wl_xcon.task import State as _State, Trial as _Trial  # noqa: E402

_trial = _Trial(start="s", states=[_State("s", go=[_On(_After(0.05), _Outcome.CORRECT)])])
_noop = _display.NoOp.at_period(1 / 240)
_paced = _display.Paced(_Quiet(), _noop, _screen.Resolver(_trial, None, None, 1 / 240))
_result = _run_trial(_trial, _paced, 1 / 240)
_paced.ended()
_display.Display(_shm.PATH)
for _mod in ("zmq", "msgpack"):
    if _mod in sys.modules:
        print(f"ABORT: {_mod} was imported by the display's client path")
        sys.exit(1)
print(f"PASS: a trial paced on display.NoOp ran to {_result.outcome.value} in {_result.frames} "
      f"frames, and display.Display was made, with no transport")
