"""`wlx taskd` -- the rig service (P4d-2b spec §6.1).

One process on the rig PC, all day: idle until a console opens a session, then one
animal's session across as many runs as the operator starts, until its return to the cage
is recorded, and then idle again for the next animal. **All of one animal's welfare state
lives in one `taskd.Session`** (PI, 2026-09-29: "One always-on rig service"), which is
the shape S9a §7 drew; nothing carries from one session to the next.

Its commands are the link's -- `OpenSession`, `CheckRun`, `StartRun`, `EndSession` and
`ResumeSession` beside b2a's -- over the socket `wlx run --link` binds. **They are read
once per housekeeping pass while no run is in progress, and at each trial boundary during
one**, never per frame (the b3a-1 plan, decision 18). A run sees the link through `_Routed`:
**an `EndSession` during a run stops it**, and the session ends once the run has
returned; any other of the service's own commands during a run is refused, never kept
for later. **Every run is checked before it starts** (`_start`): its pre-flight taken
again, and S9a §10's rule asked of it -- fail blocks, an unknown proceeds only on a named
acknowledgement written into `runs.jsonl`. **A run's fault is contained** (decision 14):
published, written into its end row, said on stderr, and the session left open between
runs with its animal still out, so the return can be taken.

**After a crash, nothing new opens until the stranded session is ended or resumed** (spec
§6.1; XC-026). On start the service finds every session under `--root` with a departure
and no return (`stranded.find`), and while one exists it opens no session, for that
animal or any other, until an `EndSession` naming it records the return -- **or a
`ResumeSession` naming it resumes that same session from its record** (XC-026,
`_resume`), which is not a new one. A record that cannot carry a resume is refused one,
so its only recovery is its return.

**A confirm or an amend is taken only as the answer to a question this service posed**
(the b3a-1 review's Ruling 1, 2026-09-29; `_unasked`). The PI's rule for a far mark is a
warning the experimenter must click through (2026-09-20), and the wire cannot tell a
click-through from a confirm sent blind in the first request. So a far mark with no
answer puts a `Question` on the frame; an answer is taken while that question is pending,
for its mark, its session and the instant it asked about -- and, for a departure, the
animal, deployment and setup of the open it was asked about; and **the question stays
until it is answered or another replaces it**, so a refused answer -- an amendment with
no reason -- can be corrected and sent again without the warning being lost.

**Every mark is taken on one thread** (the b3a-1 review's Ruling 2): the departure, its
amendment, the head's fixation and release and the return are each taken while a command
is routed, on the thread running `serve`, one command at a time -- which is what lets
`taskd.Session.returned_to_cage` run without the lock it once had.

**Welfare-critical: `Service._open`, `Service._end` (with `Service._unended`, its
refusals before anything is stopped or marked), `Service._close_stranded`,
`Service._start`, `_unasked` and `_folder_name`** (`docs/design/architecture.md`): the
page's route into the two marks, the stranded rule, which answers are taken, the gate a
run passes before it starts, and the rule that keeps a name from any wire or record from
becoming a path out of `--subjects` or `--tasks`. The rest is ordinary.

**The simulators, today**: the card, the pump and the animal are `wlx run`'s, because no
hardware port exists (docs/CHECKPOINT.md: nothing has touched hardware); a rig's own
replace them when they do.

**Demo mode** (its design §3.1-§3.7): a session whose eye is the mouse on its page
(`pointer`), on the simulated card and pump, for the test monkey, `testmonk`, kept apart from
real data by where it is written. **`wlx taskd --demo DIR` is a demo service**: `DIR` made new
(`demo_folder`), holding `testmonk` alone and the folder its sessions go to, every open in it a
demo (`Service._route`), its card and pump the simulators always. **A rig service opens a demo
only with a demo folder of its own** (`--demo-root`; the PI, 2026-11-14, "A demo folder of its
own"), never under `--root`, so a demo never sits among the real sessions and a stranded one
never holds up a real animal's open (`Service._in_demo_root`); **a real session stranded there is
the session it is** (`_demo_folder_split`), holding up every open, and warned of at start. Either
way a demo needs the link's fourth endpoint, where its page's pointer reports arrive; it is never
resumed, only ended; and its pre-flight names the mouse as its gaze and gives each input a key
(`Service._preflight`). **A demo opens only through `Service._open`'s demo path**, its two
changes the PI approved (demo mode §8; 2026-11-07, "Approve both and the design"): a demo for any
animal but `testmonk` is refused before anything is written, and a demo is built on the simulated
card and pump, and on an unmeasured rig the stand-in field, whatever the service was built with. A
demo command reaching `_session_for` by any other path is refused, never quietly a live session.

**A real session's number comes from the sync box** (XC-460; the sync box client's design §3 and
§7, the PI's welfare approval of 2026-12-03): `Service._open` asks `sync_box` for it only after
every refusal it has and the departure's decision, and before the departure is marked, the first
thing written; a box that gives no number refuses the open with nothing written; a typed number is
refused. A resume reads it (`Service._sync_read`): the box naming another session refuses it,
and one that cannot confirm it is a warning (the PI, 2026-12-03). A demo never asks the box.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import errno
import fcntl
import gc
import json
import math
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
import traceback
import uuid
from collections import deque
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import NoReturn, TypeVar

from wl_xcon import animals as _names
from wl_xcon import assignment as _assignment
from wl_xcon import bridge as _bridge
from wl_xcon import calblock
from wl_xcon import cli as _cli
from wl_xcon import eye as _eye
from wl_xcon import display as _display
from wl_xcon import dosing as _dosing
from wl_xcon import handoff
from wl_xcon import hostclock as _hostclock
from wl_xcon import identity as _identity
from wl_xcon import kiosk as _kiosk
from wl_xcon import link as _link
from wl_xcon import marks as _marks
from wl_xcon import pointer
from wl_xcon import preflight as _preflight
from wl_xcon import shm as _shm
from wl_xcon import sizes as _sizes
from wl_xcon import resume as _resume_mod
from wl_xcon import rewardrules as _rules
from wl_xcon import stranded as _stranded
from wl_xcon import syncbox
from wl_xcon import trialstream
from wl_xcon import warnlist
from wl_xcon import eyelamp as _eyelamp
from wl_xcon import xgaze as _xgaze
from wl_xcon import xgazelink as _xgazelink
from wl_xcon.actor import Actor, Box
from wl_xcon.bounds import Bounds, Exceeded
from wl_xcon.cli import (
    _load_allocation,
    _load_bounds,
    _load_calibration,
    _load_rig,
    _load_subject_settings,
    _printable,
)
from wl_xcon.check import in_reach
from wl_xcon.codes import UNNUMBERED, Allocation
from wl_xcon.dio import Simulated as SimulatedCard
from wl_xcon.geometry import NOMINAL_HALF_IPD_CM, Rig, stand_in_housings
from wl_xcon.library import (
    config_for_start, config_version, file_stamp, library_root, offered_configs, offered_title,
)
from wl_xcon.photometry import SRGB, Calibration
from wl_xcon.task import TOKENS_MAX_BALANCE, rewards_of
from wl_xcon.record import XCON_DIRNAME
from wl_xcon.viewport import viewports as _viewports
from wl_xcon.taskd import (
    Demo, RunConfig, RunSpec, Session, SessionSpec, bounds_record, ended_said, record_added_sizes,
    start_rows,
)
from wl_xcon.welfare import OUT_OF_CAGE, Deployment, SessionClock
from wl_xcon.welfare import Simulated as SimulatedPump

#: Seconds between housekeeping passes while no run is in progress: one frame published,
#: the link drained, a mark stamped. The wait ends early when a command or a mark
#: arrives. **A display cadence, not a measurement** -- `await_return`'s own, and well
#: inside `ZmqConsole`'s 5 s receive timeout.
HOUSEKEEPING_S = 1.0

#: **Seconds between readings of the host clock for the open's warning**
#: (`Service._host_clock_reading`; the lab-time spec §4): an engineering default, chosen, not
#: measured. A housekeeping pass that finds the reading held this old starts a new one on a thread
#: of its own (`hostclock.for_warning`: wl-clock, then chrony, bounded by
#: `hostclock.LONGEST_WAIT_S`), so the idle list follows the clock within it and a pass, and no
#: command waits on the read.
HOST_CLOCK_EVERY_S = 60.0

#: The framework events every session here strobes on paths any session can reach:
#: head-fixation at open, its release at the end, an applied setting, and each run's
#: start and end (the b3a-1 plan, decision 12).
FRAMEWORK_CODES = ("HEAD_FIXED", "HEAD_RELEASED", "PARAM_CHANGED", "RUN_START", "RUN_END")

#: **The framework events a kiosk session strobes beyond `FRAMEWORK_CODES`, which its allocation
#: must give** (the kiosk design §5.4; its plan's Task 2): a touch a guard decided on. Checked at
#: a kiosk's open (the kiosk plan's Task 7), refused there naming the ask while no allocation gives
#: it (`codes.UNNUMBERED`); a rig session never strobes it and is never asked for it.
KIOSK_CODES = ("RESPONSE_TOUCH",)

#: **What `wlx taskd --kiosk` waits for**: the kiosk session, its lanes and trials, and its USB
#: bridge (`--bridge`; the kiosk plan's Task 21) are built, but a kiosk opens only on a service given
#: a camera that says who is at it (`Service._open`), and none can be given until
#: `identity.Hardware` is built. The flag so still refuses, naming it, rather than serving a kiosk
#: that could run no trial (`_kiosk_devices`).
KIOSK_WAITS_FOR = f"its camera ({_identity.HARDWARE_WAITS_FOR})"
#: **What a kiosk on its real pump waits for** (XC-746; the PI, 2026-12-19: "Merge, real kiosk pump
#: refuses"). The USB bridge paces a kiosk's doses by a timer: `bridge.Port.ready` counts wl-juicer's
#: queue by its design times (`bridge.Pump.calibrated`), and it can overrun the queue's 15 doses,
#: for which the PI held the kiosk's merge on 2026-12-14, until wl-xarcade's protocol 2 paces each
#: dose by the pump's witness line. Until that is built in, a kiosk session on the bridge, its real
#: pump, is refused as it opens (`REAL_PUMP_REFUSED`, `Service._route`), before its pump is built,
#: the box asked or anything sent to the bridge, and one found open as the service starts restarts
#: held, its dose line never armed (`Service._restart_kiosk`). The simulated kiosk and the demo,
#: whose pumps give nothing, are not refused. XC-746 lifts it.
REAL_PUMP_WAITS_FOR = "wl-xarcade's protocol 2 (witness pacing), backlog item XC-746"
#: **The kiosk open refused on its real pump**, in the page's words (`REAL_PUMP_WAITS_FOR`).
REAL_PUMP_REFUSED = (
    f"a kiosk session does not open on its real pump yet: the USB bridge paces doses by a timer, "
    f"which can overrun the juicer's queue of 15, so the real pump waits for {REAL_PUMP_WAITS_FOR}. "
    f"Nothing was opened, and nothing was sent to the pump")
#: **A demo kiosk animal's bounds** (`demo_kiosk_animals`; the kiosk plan's Task 13): cage-side, a
#: reward a whole number of doses as a kiosk's is (the PI's item 12, 2026-12-06), and the daily
#: floor, no out-of-cage ceiling. **Placeholder numbers, no protocol's**, as the simulated cage's
#: (`tests/_cage.py`): a demo's pump is the simulator, which gives nothing.
DEMO_KIOSK_BOUNDS = '''"""A demo kiosk animal's bounds, written by wlx demo --kiosk: placeholder
numbers, no protocol's. Its pump is the simulator, which gives nothing."""

from wl_xcon.bounds import Bounds, Ceiling, Floor

BOUNDS = Bounds(
    subject={animal!r},
    ceilings={{"reward_correct": Ceiling(value=1, maximum=3, unit="doses")}},
    minima={{"daily_fluid": Floor(value=250.0, unit="mL")}},
)
'''
#: **A demo kiosk's dose calibration record** (`kiosk.DoseCalibration`), so its lanes run: a
#: placeholder, named as one in its own fields, never a pump's measurement; wl-juicer's nominal
#: 50 uL a dose (its §9) as one revolution of 50 uL.
DEMO_KIOSK_CALIBRATION = {"revolutions_per_dose": 1, "ul_per_revolution": 50.0,
                          "fluid": "none (a demo's simulated pump)", "tube_batch": "none (demo)",
                          "measured_on": "2026-12-07", "measured_by": "nobody (wlx demo placeholder)"}
#: **Who makes and approves a demo kiosk animal's standing assignment** (`assignment.propose`,
#: `approve`, which take a person): the demo itself, a box actor, unverified.
DEMO_KIOSK_BY = Box("wlx demo")
#: **The pre-flight items a demo kiosk's assignments acknowledge**: what a demo on the simulators
#: leaves unknown -- the simulated pump's calibration, an eye tracker nobody reads, and the
#: warnings an open accepts -- as the simulated cage's do.
DEMO_KIOSK_ACKNOWLEDGED = (_preflight.PUMP_CALIBRATION, _preflight.EYE_TRACKER,
                           _preflight.WARNINGS)
#: **What a demo kiosk's touches strobe while no allocation numbers `RESPONSE_TOUCH`** (XC-654):
#: nothing, said once on its feed as it opens (`_open_demo_kiosk`). A demo records to no
#: recorder, and its folder goes when the demo ends.
DEMO_UNSTROBED = ("a demo kiosk's touches strobe nothing: RESPONSE_TOUCH has no number in this "
                  "allocation (asked of wl-xtasks, XC-654), and a demo records to no recorder")


#: **What `wlx taskd` says of a trial stream it was asked for and serves a kiosk** (`_serve`,
#: `_say_started`; the merge of 2026-12-12, and its review's M3): it opens none, since no kiosk
#: lane's trial could go out on it (`trialstream`'s docstring; XC-690), so its port is left to a rig
#: service on the same computer.
KIOSK_UNSTREAMED = ("not opened, since this service runs a kiosk: the stream's messages name a "
                    "session and never an animal, and a kiosk session holds several, so a reader "
                    "would show one animal's trials as another's. Each animal's own record holds its "
                    "trials")


def refuse_kiosk(command: str, waits_for: str) -> NoReturn:
    """**`command` is not built: refused, naming what it waits for**, before anything is loaded,
    bound or made."""
    raise SystemExit(f"refused: {command} is not built yet: it waits for {waits_for}. Nothing was "
                     f"loaded or made")

#: **The four bounds of a real sync box's exchanges** (XC-460; the sync box client's design §5):
#: each as `(flag, args name, syncbox.Http's keyword, default, unit)`. Each default is an
#: engineering default and unmeasured, said so on `wlx taskd`'s startup lines; none is a timing
#: claim. With them an open waits at most 3 x (2 + 10) + 2 x 1 = 38 s for a box that never
#: answers: arithmetic of the settings, not a measurement. The connect timeout bounds the name's
#: lookup as well, one budget across every address it gives (`syncbox.Http._connect`; the
#: whole-build review's I1), so the arithmetic holds for a name as for an IP address.
SYNC_BOUNDS = (
    ("--sync-connect-timeout", "sync_connect_timeout", "connect_s", 2.0, " s"),
    ("--sync-reply-timeout", "sync_reply_timeout", "reply_s", 10.0, " s"),
    ("--sync-attempts", "sync_attempts", "attempts", 3, ""),
    ("--sync-retry-gap", "sync_retry_gap", "gap_s", 1.0, " s"),
)
#: Every flag that names or bounds the sync box, as `(flag, args name)`: what `--demo` refuses.
SYNC_FLAGS = (("--sync-box", "sync_box"), ("--sync-token-file", "sync_token_file")) + tuple(
    (flag, name) for flag, name, *_ in SYNC_BOUNDS)

#: **The stand-in number a real open's session is built on until the box gives its own** (XC-460;
#: the sync box client's plan, call 1): never written, since nothing is written before the
#: departure is marked, and `Service._open` gives the session the box's number before that. No
#: number the box could give (`syncbox.usable` refuses it), so it can never name a session.
PENDING = "pending-sync-box"
#: The name of a session's exchanges with the sync box, one JSON row each, in its `xcon` folder
#: (the design §6; informational, read by no code).
SYNC_ROWS = "sync_box.jsonl"
#: **What a real open with a number is told** (the design §2, welfare item 4): the number is the
#: box's alone.
TYPED_NUMBER = ("the session number comes from the sync box; this open named one, so nothing was "
                "recorded")

#: **What `wlx taskd --display` paces each session on** (build E's Task 7): `noop`, the default, a
#: `display.NoOp` in the rig file's mode (`NoOp.at`), drawing nothing; `process`, the display
#: process's region (`display.Display`), on Linux alone.
DISPLAY_CHOICES = ("noop", "process")


def display_for(choice: str, rig: Rig, system: str | None = None):
    """**The display client `wlx taskd --display choice` runs on**: `display.NoOp.at(rig)` for
    `noop`; for `process`, `display.Display()` at `shm.PATH` on Linux, and **`display.Absent`
    elsewhere**, which refuses every open with its sentence (CLAUDE.md: a missing consumer raises;
    `Service._build`). `system` is `platform.system()`'s, given by a test."""
    import platform

    if choice == "noop":
        return _display.NoOp.at(rig)
    if choice != "process":
        raise SystemExit(f"refused: --display is {' or '.join(DISPLAY_CHOICES)}, not {choice!r}")
    system = platform.system() if system is None else system
    if system != "Linux":
        return _display.Absent(f"the display process runs on Linux only, and this computer runs "
                               f"{system or 'an unknown system'}")
    return _display.Display(_shm.PATH)

#: One folder name (the b3a-1 plan, decision 19): a session id, an animal or a task
#: file, each of which becomes a path. Letters, digits, `_`, `.` and `-`, starting with
#: a letter or digit -- so never `.`, `..`, or anything with a separator.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

#: **The test monkey**, a demo's one animal (demo mode §3.1, §3.7): the subject of the checkout's
#: reference bounded configs, whose files refuse any real animal. Its folder is its animal ID
#: (`animals.animal_id`, `animals.is_id`), so every name a demo sends off the rig is one, and a
#: demo's session can land in wl-xpreproc, whose subject is element-animal's `varchar(8)` (XC-639,
#: 2026-12-09; it was `REFERENCE`, nine capitals, which gave none).
TEST_MONKEY = "testmonk"

#: **Why a stranded demo is offered only *end*** (demo mode §8, Review Focus 7): what its banner
#: and a resume's refusal say. A crashed demo never comes back as a live session.
DEMO_UNRESUMED = "a demo is never resumed, only ended: record its return with End session"

#: **Where a rig service says it runs on this computer** (demo mode §5 item 3; its plan's Task 10,
#: the planner's call): every `wlx taskd` without `--demo` holds a shared `flock` on this file for its
#: life (`run`), and `wlx demo` asks an exclusive one without waiting and is refused while it cannot
#: have it (`demo.run`), since a demo's drawing would share the processor a live session's frames
#: run on; a demo's children hold its exclusive one with it. In the temporary folder, so it is this
#: computer's -- this user's, where the temporary folder is a user's own, as macOS gives one.
#: `WLX_RIG_LOCK` names another file (`rig_lock`), for tests.
RIG_LOCK = Path(tempfile.gettempdir()) / "wlx-taskd.lock"


def rig_lock() -> Path:
    """The rig lock's file: the one `WLX_RIG_LOCK` names, else `RIG_LOCK`."""
    named = os.environ.get("WLX_RIG_LOCK")
    return Path(named) if named else RIG_LOCK


def lock_rig(*, exclusive: bool, wait: bool = False) -> "int | None":
    """**The rig lock taken** (`RIG_LOCK`): shared, as a rig service holds it, or exclusive, as
    `wlx demo` asks it; without waiting, `None` while another holds it the other way, or with
    `wait`, once it can be had. Its open descriptor, which holds it until it is closed and is
    passed to a child that is to hold it too. The file is made if absent, and opened to read
    only, which is all a lock needs, so one user's file serves another's."""
    path = rig_lock()
    try:
        fd = os.open(path, os.O_RDONLY)
    except FileNotFoundError:
        fd = os.open(path, os.O_RDONLY | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
                    | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return fd


def demo_folder(path: Path) -> tuple[Path, Path]:
    """**A demo service's folder** (`wlx taskd --demo DIR`; demo mode §3.1): `path` made new,
    **refused if it exists**, holding a subjects folder with **`testmonk` alone** -- its
    `bounds.py` and `settings.py` copied from the checkout's `tasks/eight_hour_bounds.py` and
    `tasks/reference_subject.py` (the PI, 2026-10-07: "The 8-hour file"; `cli.checkout_tasks`,
    refused with no checkout) -- and an empty folder its sessions go to. Returned as `--subjects`
    and `--root` would be. **Nothing is made before every refusal has passed**, so a refused
    `--demo` leaves nothing behind. A demo service reaches no real animal's files and no rig's
    data: these are the only ones it is given."""
    path = Path(path)
    if path.exists():
        raise SystemExit(
            f"refused: --demo {_printable(str(path))} exists, and a demo's folder is made new, so "
            f"it holds nothing of another's. Nothing was made"
        )
    tasks = _cli.checkout_tasks()
    files = {"bounds.py": tasks / "eight_hour_bounds.py",
             "settings.py": tasks / "reference_subject.py"}
    for source in files.values():
        if not source.is_file():
            raise SystemExit(
                f"refused: {_printable(str(source))} is not there, and a demo's {TEST_MONKEY} is "
                f"written from it. Nothing was made"
            )
    subjects, root = path / "subjects", path / "sessions"
    try:
        (subjects / TEST_MONKEY).mkdir(parents=True)
    except FileExistsError as made:
        raise SystemExit(
            f"refused: --demo {_printable(str(path))} was made by something else as this one made "
            f"it, and a demo's folder is its own"
        ) from made
    for name, source in files.items():
        shutil.copyfile(source, subjects / TEST_MONKEY / name)
    root.mkdir()
    return subjects, root


def demo_kiosk_refused(animals, task: str, tasks: Path) -> str | None:
    """**Why a demo kiosk's animals and task are refused**, or `None`: 1 to 9 distinct animal IDs,
    one a number key (`identity.KEYS_ANIMALS`), none the kiosk's shared folder's name (XC-683)
    nor the test monkey's (`TEST_MONKEY`), whose folder the demo holds already and whose name is an
    animal ID since XC-639; and a task file under `tasks`. Asked by `run` before anything is made, and by
    `demo_kiosk_animals` before it writes."""
    from wl_xcon.assignment import KIOSK_DIRNAME

    animals = tuple(animals)
    if not 1 <= len(animals) <= _identity.KEYS_ANIMALS or len(set(animals)) != len(animals):
        return (f"a demo kiosk has 1 to {_identity.KEYS_ANIMALS} distinct animals, one a number "
                f"key, not {_printable(', '.join(map(str, animals)))}")
    for animal in animals:
        if not _names.is_id(animal) or animal in (KIOSK_DIRNAME, TEST_MONKEY):
            return (f"{_printable(repr(animal))} is not an animal ID a demo kiosk takes: 1 to 8 "
                    f"lowercase letters or digits, and not {KIOSK_DIRNAME!r} or {TEST_MONKEY!r}")
    if not (_folder_name(task) and (Path(tasks) / task).is_file()):
        return (f"the demo kiosk's task {_printable(task)} is not a task file under "
                f"{_printable(str(tasks))}")
    return None


def demo_kiosk_animals(subjects: Path, animals, task: str, tasks: Path) -> Path:
    """**A demo kiosk's animals, each a demo subject** (`wlx taskd --demo DIR --demo-kiosk ...`;
    the kiosk plan's Task 13), in the demo's own `subjects` (`demo_folder`), never a real animal's:
    each animal's `bounds.py` (`DEMO_KIOSK_BOUNDS`) and an approved standing assignment naming
    `task` (`assignment.propose`, `approve`, by `DEMO_KIOSK_BY`, acknowledging
    `DEMO_KIOSK_ACKNOWLEDGED`); and the demo's dose calibration record beside `subjects`
    (`DEMO_KIOSK_CALIBRATION`), whose path is returned, as `wlx taskd` is given one. **Refused
    before anything is written**: 1 to 9 distinct animal IDs, none the test monkey's folder or the
    kiosk's shared one (XC-683), and a task file under `tasks`."""
    from wl_xcon import assignment as _assignment

    refused = demo_kiosk_refused(animals, task, tasks)
    if refused is not None:
        raise SystemExit(f"refused: {refused}. Nothing was written for its animals")
    for animal in animals:
        folder = Path(subjects) / animal
        folder.mkdir()
        (folder / "bounds.py").write_text(DEMO_KIOSK_BOUNDS.format(animal=animal),
                                          encoding="utf-8")
        _assignment.propose(subjects, animal, {"task": task}, DEMO_KIOSK_BY)
        _assignment.approve(subjects, animal, DEMO_KIOSK_ACKNOWLEDGED, DEMO_KIOSK_BY)
    calibration = Path(subjects).parent / _kiosk.DOSE_CALIBRATION
    calibration.write_text(json.dumps(DEMO_KIOSK_CALIBRATION, indent=2), encoding="utf-8")
    return calibration


def demo_kiosk_parts(link, rig: Rig, subjects: Path, animals, task: str, tasks: Path, *,
                     seed: int | None = None, clock: Callable[[], float] = time.monotonic):
    """**What a demo kiosk's service is built with** (the kiosk plan's Task 13), as `_serve` builds
    it: its animals made demo subjects (`demo_kiosk_animals`); the rig with the stand-in housings
    where its own are unmeasured (demo mode §3.6), and whether it was given them; and the
    `Service` keywords -- one `pointer.Source` over `link`'s pointer reports (no noise: a finger
    lands where the hand puts it), the keys over it as the camera (`pointer.Keyed`), the mouse as
    the touch panel on the direct view's one viewport (`pointer.Panel`), the dose calibration
    record, and the source. `clock` stamps a key's reading and a touch, the host's monotonic clock
    by default."""
    calibration = demo_kiosk_animals(subjects, animals, task, tasks)
    stand_in = not rig.housings
    if stand_in:
        rig = dataclasses.replace(rig, housings=stand_in_housings(rig.panel_width_cm))
    source = pointer.Source(link.gaze_into, seed=_fresh_seed() if seed is None else seed,
                            noise_deg=0.0)
    view = pointer.viewport.viewports(rig, rig.direct())[0]
    return rig, stand_in, dict(
        identity=pointer.Keyed(source, tuple(animals), clock=clock),
        panel=pointer.Panel(source, view, clock=clock), dose_calibration=calibration,
        pointer_source=source)


def _within(inner: Path, outer: Path) -> bool:
    """Whether `inner` is `outer` or inside it, both resolved."""
    inner, outer = Path(inner).resolve(), Path(outer).resolve()
    return inner == outer or outer in inner.parents


def _demos_marked(found: list, root: Path) -> list:
    """`found`, the stranded sessions under `root`, **each demo's marked not resumable**, saying
    why (`DEMO_UNRESUMED`), so its banner offers only *end* (demo mode §8): one whose
    `config.json` carries `demo` (`resume.is_demo`). **Here, not in `stranded.find`**, which is
    welfare-listed: as `Service._resume` marks one past its limit. A record whose welfare notes
    cannot be read keeps its own sentence: it is repaired by hand first. **And each marked a
    demo's** (`Stranded.demo`; telemetry schema 24), so `/health` never names its animal or its
    departure (the rig readings design §3)."""
    return [
        dataclasses.replace(entry, resumable=False, why=DEMO_UNRESUMED, demo=True)
        if entry.left_at is not None
        and _resume_mod.is_demo(Path(root) / entry.session_id / XCON_DIRNAME)
        else entry
        for entry in found
    ]


def _not_demos(demo_root: Path) -> list[tuple[str, str]]:
    """**Every session in a rig's demo folder that is no demo**, stranded or not, as `(session id,
    animal)`, in folder order: a folder holding an `xcon` record whose `config.json` does not say
    `demo` for `testmonk` (`resume.is_demo`), the animal its `config.json` names, or `""` when it
    cannot be read. What `wlx taskd` warns of at every start (the build's re-review, N2): a demo
    folder holds demos alone, and a real session left there -- ended, resumed and ended, or
    stranded -- is named each time until it is moved out."""
    found = []
    root = Path(demo_root)
    if not root.is_dir():
        return found
    for record in sorted(root.glob(f"*/{XCON_DIRNAME}")):
        if not record.is_dir():
            continue
        try:
            config = json.loads((record / "config.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            config = None
        subject = config.get("subject") if isinstance(config, dict) else None
        subject = subject if isinstance(subject, str) else ""
        if subject == TEST_MONKEY and _resume_mod.is_demo(record):
            continue
        found.append((record.parent.name, subject))
    return found


def _demo_folder_split(found: list, demo_root: Path) -> tuple[list, list]:
    """`found`, the stranded sessions in a rig's demo folder (`--demo-root`), as **the demos and
    the rest**. A demo is a record whose `config.json` carries `demo` (`resume.is_demo`) **and**
    whose animal is `testmonk`, marked not resumable (`DEMO_UNRESUMED`). **Every other one is the
    real session it is** (the whole-build review's I1, 2026-11-16): a real animal's session left
    in a folder later named as `--demo-root` -- by a typo, last week's root, a sibling rig's share
    -- or a record nobody can read, which fails closed. It is marked as one under `--root` is
    (`_demos_marked`), and `Service` holds it in `stranded`, where it holds up every open. Each demo
    is marked a demo's (`Stranded.demo`; telemetry schema 24), as `_demos_marked` marks one."""
    demos, real = [], []
    for entry in found:
        if (entry.left_at is not None and entry.subject == TEST_MONKEY
                and _resume_mod.is_demo(Path(demo_root) / entry.session_id / XCON_DIRNAME)):
            demos.append(dataclasses.replace(entry, resumable=False, why=DEMO_UNRESUMED, demo=True))
        else:
            real.append(entry)
    return demos, _demos_marked(real, demo_root)


def demo_numbered(name: str) -> bool:
    """**A number a demo may take**: its own, `demo-…`, or the day's `00` (`_demo_number`), and a
    folder name either way; never one a sync box gives. `wlx demo --session-id`'s check (`demo._run`),
    the demo kiosk's (`_open_demo_kiosk`)."""
    return (name.startswith("demo-") or _demo_number(name)) and _folder_name(name)


def _demo_number(name: str) -> bool:
    """**A demo's number meant for the data pipeline** (XC-356, XC-678): a session number the day's
    `00`, which wl-xpreproc takes and the sync box never gives (`syncbox.usable`), so a demo's
    record is never under a number a real session may get. `wlx demo --session-id`'s."""
    return syncbox._parses(name) and name.endswith("_00")


def _folder_name(name: str) -> bool:
    """**Welfare-critical** (fix round 1 of Task 7). Whether `name` is one folder name
    (`_NAME`, and no `..`): the one rule for a session id and an animal arriving over the
    wire, for the animals the idle frame offers, and for a stranded record's animal,
    whose `bounds.py` is code this service runs -- so a name that is not one never
    becomes a path, and nothing outside `--subjects` runs for it."""
    return _NAME.fullmatch(name) is not None and ".." not in name


def _fresh_seed() -> int:
    """A run's seed, drawn here and written into its start row (the b3a-1 plan,
    decision 15), so the run can be replayed."""
    return secrets.randbelow(2**31)


def _sentence(refused: BaseException) -> str:
    """What a refusal says: a `SystemExit`'s message, or the exception's own. **It raises when
    that message's own `str()` does**, so a refusal raised by code the service does not own
    goes through `_sentence_or` instead. Kept as it was because `Service._close_stranded`,
    welfare-critical, says a bounded config's fault and a return's refusal through it: making
    this fault-safe would change that function unreviewed (XC-291 holds both sites)."""
    return str(refused.code if isinstance(refused, SystemExit) else refused)


def _sentence_or(refused: BaseException, failing: str) -> str:
    """`_sentence`, for a refusal raised by code the service runs and does not own -- a task
    file, an animal's `bounds.py` or `settings.py` -- or, when its own `str()` raises,
    `failing` with the refusal said by its type (`_said`), so saying it does not become a fault
    that stops `wlx taskd` (XC-291). **`_said`'s limits are this one's**: a `KeyboardInterrupt`
    goes on, and a `str()` that never returns is not bounded."""
    try:
        return _sentence(refused)
    except KeyboardInterrupt:
        raise
    except BaseException:  # noqa: BLE001 -- see the docstring
        return f"{failing}: {_said(refused)}"


def _type_name(broken: BaseException) -> str:
    """The name `broken`'s class was made with, read through `type`'s own descriptor -- so a
    metaclass that redefines `__name__`, to raise or to give something that is not text, is
    never asked -- and copied out as a plain `str`, since that descriptor will also hold a
    `str` subclass, whose own `__format__` could raise (XC-291's review, M1)."""
    return str.__str__(type.__dict__["__name__"].__get__(type(broken)))



def _shown_by(task, settings: dict) -> tuple:
    """**What the page shows a config's settings by** (`link.ConfigRow.params`; the paradigms
    build's Task 9): for each setting it sets that `task` declares, in its order, the task's label,
    unit, limits (an open or non-finite side `None`), step (`task.step_of`), and whether it is whole
    or a percent -- read from the loaded task the offer is built from (the plan's Ruling 4: it is
    authoritative for the file being run). Read at a pre-flight, never in a trial."""
    from wl_xcon.task import step_of

    def end(value) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value) if math.isfinite(value) else None

    declared = {param.name: param for param in task.params}
    return tuple(
        _link.ConfigSetting(name=name, label=param.label or "", unit=param.unit or "",
                            low=end(param.low), high=end(param.high),
                            step=float(step_of(param)), whole=bool(param.whole),
                            percent=bool(param.percent))
        for name in settings if (param := declared.get(name)) is not None)


def _said(broken: BaseException) -> str:
    """`Type: message` for a fault -- or its type's name alone (`_type_name`) when its own
    `str()` raises, whatever it raises, `SystemExit` included -- so saying a fault does not
    become a second one where code the service does not own can raise it: a pre-flight item
    (`_unfinished`), a build (`Service._built`), a run that did not start (`Service._run`), a
    refusal's own sentence (`_sentence_or`), and `run`'s own fault handler, which must still
    reach the shutdown that records an open session's return as not recorded (XC-291 and its
    review's M1). **Its one limit is chosen**: a `KeyboardInterrupt` raised while the message
    is said goes on, so Ctrl-C still ends `wlx taskd` as this module says it does; and a
    `str()` that never returns is not bounded here.

    **`_fault` beside it is kept as it was**, because `Service._open`, welfare-critical, says a
    listing fault through it: hardening `_fault` would change that function unreviewed, so the
    same edges there go to the PI with XC-298."""
    name = _type_name(broken)
    try:
        return f"{name}: {broken}"
    except KeyboardInterrupt:
        raise
    except BaseException:  # noqa: BLE001 -- see the docstring
        return name


def _fault(broken: BaseException) -> str:
    """`Type: message` for a fault -- or its type's name alone when its own `str()` raises, so
    saying a fault never becomes a second one (`Service._idle_warnings`)."""
    try:
        return f"{type(broken).__name__}: {broken}"
    except Exception:  # noqa: BLE001 -- see the docstring
        return type(broken).__name__


def _box_named(box) -> str:
    """The sync box as a sentence names it: "the simulated sync box", or "the sync box at
    HOST:PORT"."""
    if box.address == "simulated":
        return "the simulated sync box"
    return f"the sync box at {_printable(str(box.address))}"


def _not_opened(why: str, then: str, *, lost: bool = False) -> str:
    """**What an open the sync box gave no number for is told** (the design §6): what happened, that
    the number comes only from the box, that nothing was recorded, and what to do. `lost` when the
    box may have opened a session: the next open asks for it again (the plan's call 2)."""
    again = (", and if the box did open a session, the next open asks for it again and gets it "
             "back" if lost else "")
    return (f"Not opened: {why}. The session number comes only from the sync box, so no session "
            f"opens without it. Nothing was recorded{again}; {then}")


def _missed_close(box, closed: str) -> str:
    """The warning when the box closed `closed` to open this session (the design §3)."""
    return (f"{_box_named(box)} closed session {_printable(closed)} as it opened this one: that "
            f"session's close was missed, so the box went on recording into it until now")


def _local(at: float) -> str:
    """An instant as this host's local date and time, to the second, with its zone."""
    return time.strftime("%Y-%m-%d %H:%M:%S (%Z)", time.localtime(at))


def _unasked(
    question: _link.Question | None,
    mark: str,
    session_id: str,
    text: str | None,
    now: Callable[[], float] | None = None,
    posed_for: tuple = (),
    sent_for: tuple = (),
) -> str | None:
    """**Welfare-critical** (the b3a-1 review's Ruling 1). Why an answer sent with the
    time `text` -- a page's *confirm*, or a departure's *amend* -- is not the answer to
    the question this service posed, or `None` when it is: the question pending, for
    this `mark`, this session, and the instant `text` is read as by the parser
    `marks.page_departure` and `marks.page_return` read it with (`now` for a return,
    which may be typed `now`) -- **and for what the question was posed for**
    (`posed_for`, against the answer's `sent_for`; fix round 1 of Task 7): a departure's
    warning names one animal and was asked about one open, so its animal, deployment and
    setup must be the answer's too. A return's question is bound by its session alone,
    which fixes all three.

    **PI, 2026-09-20:** a far mark is *"a warning ... that the experimenter must click
    through to confirm"*. A console learns of the warning only from the `Question` on a
    frame, and nothing on the wire tells a confirm clicked on it from one sent blind in
    the first request, so an answer is taken only while its question is pending -- and
    only for the instant it asked about, since a confirm of another time, or of another
    session's mark, is a confirm of something no warning was shown for. Refused before
    anything is built or marked."""
    at = None
    if text is not None:
        try:
            at = _marks._page_time(text, now)
        except argparse.ArgumentTypeError as bad:
            return str(bad)
    if question is not None and (question.mark, question.session_id) == (mark, session_id):
        if question.at == at and posed_for == sent_for:
            return None
        if question.at == at:
            return (
                f"the warning shown was for session {session_id}'s {mark} of "
                f"{', '.join(map(repr, posed_for))}, and this {mark} is of "
                f"{', '.join(map(repr, sent_for))}; an answer is taken only for what it "
                f"was asked about, so it is refused and nothing was recorded. Send it "
                f"without an answer, and answer the warning shown for it"
            )
        return (
            f"the warning shown was for session {session_id}'s {mark} at "
            f"{_local(question.at)}, and this {mark} is "
            f"{'given no time' if at is None else 'at ' + _local(at)}; an answer is taken "
            f"only for the time it was asked about, so it is refused and nothing was "
            f"recorded. Send the time without an answer, and answer the warning shown "
            f"for it"
        )
    answer = "a confirmation or an amendment" if mark == "departure" else "a confirmation"
    return (
        f"{answer} answers the warning a far {mark} is shown with, and none is owed for "
        f"session {session_id}'s {mark}, so it is refused and nothing was recorded: the "
        f"warning is one the experimenter clicks through (PI, 2026-09-20). Send the time "
        f"without an answer, and answer the warning if one is shown"
    )


def _added_rows(session) -> tuple:
    """**The sizes people added to the session's animal's limits, to change** (`link.Preflight.
    added`; the PI's ruling R-E, 2026-12-21): each name of `sizes.ADDED` beside its `bounds.py`,
    in the order first added, at the value and maximum its limits hold now. None on a kiosk lane,
    whose page asks nothing (XC-805), and none where the file cannot be read: the session's load
    already refused one it could not (`cli._load_bounds`)."""
    if session.spec.lane is not None or not session.spec.bounds_config:
        return ()
    try:
        rows = _sizes.read_added(Path(session.spec.bounds_config).parent / _sizes.ADDED)
    except (_sizes.Unreadable, OSError):
        return ()
    held = session.welfare.bounds.ceilings
    return tuple(_link.AddedRow(name, held[name].value, held[name].maximum, held[name].unit)
                 for name in _sizes.latest_added(rows) if name in held)


def _size_rows(rewards, table, bounds) -> tuple:
    """**The start page's sizes** (`link.SizeRow`; the reward structure's §5, §7 and §9, its plan's
    Task 13): each declared size, in order, as `table` -- its first trial's, at the run's starting
    values, the default size's own entry -- holds it, with its maximum and unit from the animal's
    limits and, for a linked size, its own value there, which the task does not use."""
    rows = []
    for size in rewards.sizes:
        entry = table.sizes[size.name]
        ceiling = bounds.ceilings[size.name]
        linked = size.base is not None
        rows.append(_link.SizeRow(
            name=size.name, ml=entry.ml, maximum=float(ceiling.maximum), unit=ceiling.unit,
            capped=entry.capped, uncapped_ml=entry.uncapped_ml, doses=entry.doses,
            base=size.base, multiple=None if entry.multiple is None else float(entry.multiple),
            unused=float(ceiling.value) if linked else None))
    return tuple(rows)


def _unfinished(names: tuple[str, ...], broken: BaseException) -> tuple:
    """A fail for each of `names`, the pre-flight items whose check raised `broken`, said
    through `_said`, so one whose own `str()` raises is said by its type (XC-291)."""
    return tuple(
        _link.PreflightItem(
            name,
            _preflight.FAIL,
            f"this item's check did not finish: {_said(broken)}",
        )
        for name in names
    )


def _contained(names: tuple[str, ...], build: Callable[[], object]) -> tuple:
    """The items `build` returns -- one, or a list -- or, if it raises, a fail for each
    of `names` (`Service._preflight`)."""
    try:
        built = build()
    except Exception as broken:  # noqa: BLE001 -- `Service._preflight`'s docstring
        return _unfinished(names, broken)
    return tuple(built) if isinstance(built, list) else (built,)


#: What `Service._built` returns: whatever the build it is given returns.
_Built = TypeVar("_Built")

#: What a resume refused by code it does not own says, when that code's own sentence
#: cannot be said (`_sentence_or`).
_UNRESUMED = "the session could not be resumed"

#: The service's own commands: taken between runs, never handed to a run.
_SERVICE_COMMANDS = (
    _link.OpenSession, _link.CheckRun, _link.StartRun, _link.EndSession, _link.ResumeSession,
    _link.ToLane,
    # The kiosk's own (XC-686; the kiosk plan's Task 18): a staff word on who is at it, and an
    # animal's standing assignment proposed and approved.
    _link.Enroll, _link.AssertAnimal, _link.EndAssertion, _link.EditAssignment,
    _link.ApproveAssignment,
    # A person's acknowledgement of a kiosk's restart (the kiosk plan's Task 19).
    _link.AcknowledgeRestart,
    # A person's answer to the ask for a missing size (the reward structure's §8, item 10): taken
    # between runs by the open session (`taskd.Session._add_size`), through `Service._route`'s
    # hand-off to it, unchanged; refused during a run, as the others here are.
    _link.AddSize,
)
#: **Why a lane command is refused with no kiosk open** (the kiosk plan's Task 9): it names one
#: animal's lane of a kiosk session, and a one-animal session has none.
NO_KIOSK = ("no kiosk session is open, and a lane command is for one animal's lane of a kiosk "
            "session; nothing was done")

#: **The service's commands taken in any phase** (the console settings build's Task 8): never a
#: run's, and never refused for a run in progress -- a new color is saved as its set's proposed
#: file between runs and at a run's boundary alike (`Service._define_color`).
#: **And a person's act on the eye tracker** (`Service._tracker_command`), between trials.
_ANY_PHASE = (_link.DefineColor, _link.TrackerCommand)


class _Routed:
    """The link a service session drains through (the b3a-1 plan, decision 18): the
    service's own link, with the service's commands taken out of what a run sees.

    **An `EndSession` during a run stops it** -- a `Stop` in its place, at the boundary
    that drained it -- and is kept for the service to finish once the run has returned
    (`Service.step`), since `Service._end` is for a session between runs or awaiting
    its return. One `_end` would refuse before anything is marked (`Service._unended`)
    is refused here instead, before anything is stopped. Any other service command
    during a run is refused on the session's feed: a run is in progress. **Everything
    else is the real link's**: `mark_signal` and `idle` are the link's own bound
    methods, so the per-frame mark check is the call V12 measured, with nothing added;
    and so is `gaze_into`, with `gaze_endpoint`, which a demo's mouse reads its page's
    pointer reports through, up to `pointer.DRAIN` a frame (demo mode §3.8).
    `publish`, once per trial boundary and never per frame, is the link's too, and also
    keeps the frame a session closes with for the idle frames that follow
    (`Service.closed`); a demo's world also publishes its screen through it inside a trial, a
    `link.Drawn`, which passes through as it is (demo mode §3.9). **And `publish_gaze`**, where the
    eyes are now, from a frame (`link.GazeNow`; the eye-calibration block's Task 12), the link's own
    bound method."""

    def __init__(self, link, service: "Service") -> None:
        self._link = link
        self._service = service
        self.mark_signal = link.mark_signal
        self.idle = link.idle
        self.gaze_into = link.gaze_into
        # Where the eyes are now, from a frame (the eye-calibration block's Task 12): the real
        # link's own bound method, so the frame's call is that send and nothing more.
        self.publish_gaze = link.publish_gaze

    @property
    def gaze_endpoint(self) -> str | None:
        """The real link's gaze endpoint, or `None` for one with none (the `Link` protocol)."""
        return self._link.gaze_endpoint

    def publish(self, frame) -> None:
        """The real link's `publish`; and a `closed` frame -- the one `Session.close`
        publishes as the return is recorded -- kept as the service's `closed`, since the
        same pass drops the session and every frame after it is idle (the b3a-2 final
        review, I2). Kept here rather than in `Service._end`, which is welfare-critical and
        unchanged, and without a reference to the session, which `_end` collects."""
        self._link.publish(frame)
        if frame.phase == "closed":
            self._service.closed = frame

    @property
    def refused(self):
        return self._link.refused

    @property
    def refused_dropped(self) -> int:
        return self._link.refused_dropped

    def drain(self) -> list:
        """At a trial boundary, or a paused run's housekeeping pass: the commands a run
        takes, with the service's own taken out."""
        service, kept = self._service, []
        for command in self._link.drain():
            if isinstance(command, _link.EndSession) and service._ending is None:
                why = service._unended(command)
                if why is not None:
                    service.session.refuse(command.KIND, command.by, why)
                    continue
                service._ending = command
                kept.append(_link.Stop(by=command.by))
            elif isinstance(command, _link.TrackerCommand):
                # The eye tracker is the service's in any phase, and this is between trials.
                service._tracker_command(command)
            elif isinstance(command, _ANY_PHASE):
                # A new color is the service's in any phase, a run's never (the console settings
                # build's Task 8): saved as its set's proposed file at this boundary, between trials.
                service._define_color(command)
            elif isinstance(command, _link.ToLane):
                # A one-animal session's run has no lanes (the kiosk plan's Task 9).
                service.session.refuse(command.KIND, command.by, NO_KIOSK)
            elif isinstance(command, _SERVICE_COMMANDS):
                service.session.refuse(
                    command.KIND,
                    command.by,
                    "a run is in progress, so this is refused rather than kept for later; "
                    "send it again once the run has ended",
                )
            else:
                kept.append(command)
        return kept


#: Why the head is asked for again after a far departure's question (`Service._tracker_opened`).
HEAD_ASKED_AGAIN = ("The head choice in the form was made before the question about the departure, so it was "
                    "not sent. Look at the head now, and say how it is.")


class Service:
    """`wlx taskd`'s state and loop: the link, the open session if any, the stranded
    sessions, and the question and refusals an idle frame carries.

    **A demo service** (`demo_service`; `wlx taskd --demo`): every open a demo, on the
    simulators, which it is refused anything but. **A rig service's demo folder** (`demo_root`;
    `--demo-root`): where a demo opened here is written, never `root`, neither one holding the
    other. `pace_clock` and `pace_sleep` are each demo run's `pointer.Pace`'s, the wall clock a
    demo's frames wait on, so a test injects both and never sleeps (demo mode §3.5)."""

    #: **What a kiosk on the USB bridge's real pump waits for** (`REAL_PUMP_WAITS_FOR`; XC-746), or
    #: `None` where nothing does: only in the tests of the bridged kiosk (`tests/test_bridge.py`),
    #: which keep under test the dose path the kiosk runs once protocol 2 is built in.
    real_pump_waits_for: str | None = REAL_PUMP_WAITS_FOR

    def __init__(
        self,
        *,
        rig: Rig,
        rig_path: str,
        subjects: Path,
        tasks: Path,
        allocation: Allocation,
        allocation_path: str,
        root: Path,
        link,
        card: Callable[[], object] = SimulatedCard,
        pump: Callable[[], object] = SimulatedPump,
        seed: Callable[[], int] = _fresh_seed,
        wall_clock: Callable[[], float] | None = None,
        demo_service: bool = False,
        demo_root: Path | None = None,
        pace_clock: Callable[[], float] = time.perf_counter,
        pace_sleep: Callable[[float], None] = time.sleep,
        display=None,
        sync_box=syncbox.Absent(),
        identity: _identity.Identity | None = None,
        panel=None,
        dose_calibration: Path | None = None,
        pointer_source: "pointer.Source | None" = None,
        reservoir=None,
        trial_stream=trialstream.Off(),
        bridge: "_bridge.Port | None" = None,
        eye_source: "_eye.Newest | None" = None,
        eye_source_name: str = "",
        eye_tracker: object = None,
        eye_tracker_bounds: dict | None = None,
        kiosk_pictures: Path | None = None,
    ) -> None:
        missing = [
            name for name in FRAMEWORK_CODES if name not in allocation.task_events.values()
        ]
        if missing:
            raise SystemExit(
                f"refused: the allocation "
                f"{allocation_path or '(none given, so the provisional one)'} has no "
                f"{', '.join(missing)} event code; every session wlx taskd runs strobes "
                f"each, so give --allocation with them all"
            )
        if demo_service and (card is not SimulatedCard or pump is not SimulatedPump):
            # Demo mode §3.2: "the day it gains a real one, `--demo` refuses it".
            raise SystemExit(
                "refused: a demo service's card and pump are the simulators, always (demo mode "
                "§3.2): its rewards are counted and never delivered, and its event codes go to no "
                "sync box, and it was given another"
            )
        if bridge is not None:
            # **The USB bridge is a kiosk's card and its pump, both or neither** (`bridge`; the kiosk
            # plan's Task 21): never one beside a simulator, whose doses would be counted and never
            # given, and never a rig's or a demo's.
            if demo_service:
                raise SystemExit("refused: a demo service gives no water and strobes no recorder, so "
                                 "it runs on no USB bridge, and it was given one")
            if card is not SimulatedCard or pump is not SimulatedPump:
                raise SystemExit("refused: the USB bridge is the kiosk's card and its pump, and this "
                                 "service was given another beside it")
            if identity is None or panel is None:
                raise SystemExit("refused: the USB bridge is a kiosk's, and this service was given no "
                                 "camera or no touch panel, so it serves none")
            card, pump = (lambda: _bridge.Card(bridge)), (lambda: _bridge.Pump(bridge))
        if demo_service and not isinstance(sync_box, syncbox.Absent):
            # The sync box client's design §4: "A demo never asks the box", so a demo service names
            # none, as its card and pump are the simulators always.
            raise SystemExit(
                f"refused: a demo service names no sync box: a demo never asks one, its number its "
                f"own, and it was given {_printable(str(sync_box.address))}"
            )
        if demo_service and demo_root is not None:
            raise SystemExit(
                "refused: --demo-root is a rig service's; a demo service's sessions go to its own "
                "folder, so it takes none"
            )
        if demo_root is not None and (_within(demo_root, root) or _within(root, demo_root)):
            # The PI, 2026-11-14 ("A demo folder of its own"): a demo is kept apart from the real
            # sessions by where it is written, so their two folders never share one.
            raise SystemExit(
                f"refused: --demo-root {_printable(str(demo_root))} and --root "
                f"{_printable(str(root))} are one folder, or one holds the other, and a demo is "
                f"kept apart from the real sessions by where it is written; name a folder of its "
                f"own"
            )
        self.rig, self.rig_path = rig, rig_path
        self.subjects, self.tasks, self.root = Path(subjects), Path(tasks), Path(root)
        #: Whether this is a demo service (`wlx taskd --demo`), and a rig service's demo folder,
        #: or `None` for a rig that opens no demo.
        self.demo_service = demo_service
        self.demo_root = None if demo_root is None else Path(demo_root)
        self._pace_clock, self._pace_sleep = pace_clock, pace_sleep
        #: **The display every session here is paced on** (`display.Client`; build E's Task 7):
        #: given, or `display.NoOp.at(rig)`, the rig file's mode, drawing nothing. Its mode is asked
        #: as each session is built (`_build`), and gives that session its frame period.
        self.display = _display.NoOp.at(rig) if display is None else display
        self.allocation, self.allocation_path = allocation, allocation_path
        #: The rig's color calibration (engine spec §7.1, §7.6), loaded once, here -- or **the
        #: default, the sRGB standard, in the place of a calibration the rig names that will not
        #: load**, a record or a field that is no record's path, `calibration_refused` saying why
        #: (the PI, 2026-10-11, XC-352's E1: "fall back to the default with a warning";
        #: `warnlist.of_unloaded`, which an open asks to accept), as `wlx run` and `wlx check`
        #: fall back (`cli._calibration_or_default`). **Which never stops `wlx taskd`** (the
        #: engine B plan, call 19): a stranded session's return is taken only through a running
        #: service.
        self.calibration: Calibration = SRGB
        self.calibration_refused = ""
        try:
            self.calibration = _load_calibration(rig, rig_path)
        except (SystemExit, Exception) as refused:  # noqa: BLE001 -- see the comment above
            self.calibration_refused = (
                _sentence(refused)
                if isinstance(refused, SystemExit)
                else f"refused: the calibration {rig_path} names would not load: "
                f"{type(refused).__name__}: {refused}"
            )
        self.link = link
        #: **Where every session here publishes each trial's record line** (`trialstream`;
        #: wl-xlivefeed's plan, Task 3): `--trial-stream`'s `ZmqTrialStream`, one for the service's
        #: life, so a reader sees every session it holds on one publisher, `seq` unbroken; or
        #: `trialstream.Off()`, publishing nothing. Owned by `_serve`, which closes it; handed to
        #: each session by `_build`, and never to a kiosk's lane (`_lane_session`).
        self.trial_stream = trial_stream
        self._card, self._pump, self._seed = card, pump, seed
        #: **The sync box a real session's number comes from** (XC-460; the sync box client's
        #: design §2): `syncbox.Http`, `syncbox.Simulated`, or `syncbox.Absent`, which refuses every
        #: call, when none is named. Asked only while no session is open here, never in a session,
        #: a run or a trial: once at startup (`_say_started`) and by a real open (`_sync_open`,
        #: since the plan's Task 3), and told of each real session's close once it has closed
        #: (`_ended`, since Task 4), and read by a resume once every refusal it has is passed
        #: (`_sync_read`, since Task 5).
        self.sync_box = sync_box
        #: **The kiosk's camera and touch panel** (the kiosk plan's Task 7): `identity.Identity` and
        #: `touch.Panel` forms, or `None` each for a rig's service, which opens no kiosk
        #: (`_open`). **The kiosk session open**, a `kiosk.Kiosk`, or `None`: one number for the
        #: whole kiosk, and while it is open no other session opens.
        # **A kiosk's identity takes a staff member's word on who is at it** (D17; the Task 18
        # review, I6): wrapped in `identity.Asserted`, which changes nothing until enrollment is
        # turned on, so staff can assert an animal from the kiosk page on real hardware as in the
        # simulator; in early use the one way a seen drink is credited. A demo's keys are not
        # wrapped: they already say who is at the screen.
        if (identity is not None and not isinstance(identity, _identity.Asserted)
                and not isinstance(identity, pointer.Keyed)):
            identity = _identity.Asserted(identity)
        self.identity, self.panel = identity, panel
        #: The sentence the kiosk page last could not be built with, said once (`_kiosk_frame`).
        self._page_broken: str | None = None
        #: **A demo kiosk's mouse** (`wlx taskd --demo DIR --demo-kiosk ...`; the kiosk plan's Task
        #: 13): the page's pointer reports, which its keys (`identity`, a `pointer.Keyed`), its touch
        #: panel (`panel`, a `pointer.Panel`) and each lane's worlds (`_demo_lane_worlds`) read; or
        #: `None`, for every other service. Only a demo service is given one.
        self.pointer_source = pointer_source
        #: **A live gaze source** (`--eye-source`; `eye.Newest`, polled by a thread of its own) and
        #: the name it was given by: every rig session built here reads its gaze (`_live_worlds`),
        #: and its pre-flight says so. `None`, today's, leaves the simulated animal. Never a
        #: demo's (the mouse) or a kiosk lane's (`_lane_session`).
        self.eye_source = eye_source
        self.eye_source_name = eye_source_name
        if eye_source is not None and (demo_service or bridge is not None):
            raise SystemExit("refused: a live eye tracker is a rig service's gaze, and a demo's "
                             "is the mouse and a kiosk's lanes read none, so it was given beside "
                             "one. Nothing was made")
        #: What the eye tracker's own thread reads: the rig's sessions here whose animal's return is not
        #: recorded, each its record's folder (`_tracker_waits`), and where they are.
        self._waiting: dict[str, Path] = {}
        self._rig_root = root
        self._tracker_broken = ""
        if eye_tracker is not None and (demo_service or bridge is not None or identity is not None):
            raise SystemExit("refused: --eye-tracker is a rig service's; a demo lights no lamp and a "
                             "kiosk has no eye tracker. Nothing was made")
        #: Whether this service's rig carries the stand-in housings in the place of unmeasured ones
        #: (demo mode §3.6), as a demo kiosk's does (`_serve`): its drawing says so.
        self.stand_in_housings = False
        if pointer_source is not None and not demo_service:
            raise SystemExit("refused: a demo kiosk's mouse is a demo service's alone (wlx demo "
                             "--kiosk), never a rig's")
        #: **The pump's dose calibration record** a kiosk opens with (`kiosk.Kiosk.calibrate`; the
        #: kiosk plan's Task 11): a file the service is started with, or `None`, and then no kiosk
        #: reward is given. Where it comes from in the end is wl-juicer's calibration (XC-642).
        self.dose_calibration = dose_calibration
        #: **A reading of the kiosk's reservoir** (the kiosk plan's Task 16; the design §5.6: "the
        #: reservoir reading empty" pauses the kiosk): an object whose `empty()` says so, given to
        #: each kiosk this service opens or resumes (`kiosk.Kiosk.reservoir`), or `None`, and then
        #: none is read. Nothing gives one yet: no reservoir is read on any rig (XC-389).
        self.reservoir = reservoir
        #: **The kiosk's USB bridge**, opened before the service is made (`_bridge_opened`), given to
        #: each kiosk it opens or resumes (`kiosk.Kiosk.bridged`), or `None`: the simulators. Its
        #: rows are stamped on this service's wall.
        self.bridge = bridge
        if bridge is not None:
            bridge.wall = self.wall_now
        #: **Where this kiosk's camera program keeps its pictures** (`--kiosk-pictures`; XC-933), whose
        #: logs go into each kiosk session's folder once it has closed (`_hand_over`), or `None`.
        self.kiosk_pictures = kiosk_pictures
        self.kiosk: _kiosk.Kiosk | None = None
        #: **The `request_id` of the last open the box gave no number for** (the plan's call 2, as
        #: the ruling of 2026-12-03 on the whole-build review's I2 amends it): a lost answer, a 500,
        #: or any refusal after them. The next real open sends it again, so a box that did open
        #: gives that session back rather than closing it for a new one; cleared only once an open
        #: succeeds, and forgotten with the process (the box then closes that session at the next
        #: open, warned).
        self._sync_request: str | None = None
        #: Injected by a test; otherwise the service's own anchored wall.
        self.wall_clock = wall_clock
        self._clock = SessionClock()
        self.session: Session | None = None
        #: The stranded sessions under `--root`, each demo's among them offered only *end*, and
        #: after them each real one in the demo folder (`stranded_astray`).
        self.stranded: list = _demos_marked(_stranded.find(self.root), self.root)
        #: **The stranded demos in this rig's demo folder** (`--demo-root`), each offered only
        #: *end*: kept apart from `stranded`, which `_open` refuses every open on, so a crashed
        #: demo never holds up a real animal's open (the PI, 2026-11-14). It holds up another demo
        #: (`_session_for`), as the stranded rule does within a demo's own folder (demo mode §3.2).
        #: **And the real sessions stranded there** (`_demo_folder_split`; the whole-build review's
        #: I1): each is in `stranded` too, so it holds up every open as any stranded session does,
        #: is published as an animal's, and is resumed or ended in its own folder (`_astray`).
        self.stranded_demos: list = []
        self.stranded_astray: list = []
        #: **The kiosk sessions found open as the service starts** (`kiosk.open_kiosks`; the kiosk
        #: plan's Task 12, the design §5.6: "a kiosk session open with no close row is found at
        #: restart"), each resumed in turn by a pass that finds nothing open (`_restart_kiosk`),
        #: before any command it drains: never closed by the start, and never opened beside.
        self.open_kiosks: list[str] = _kiosk.open_kiosks(self.root)
        if self.demo_root is not None:
            self.stranded_demos, self.stranded_astray = _demo_folder_split(
                _stranded.find(self.demo_root), self.demo_root)
            self.stranded.extend(self.stranded_astray)
        #: **The sessions owed the data pipeline's two files** (XC-356; `_hand_over`), a closed one
        #: added as it closes (`_ended`); here, every one a stop, a crash or a failed write left
        #: without either. And the one being written, its folder and its writer.
        self._owed: deque = deque([*handoff.owed(self.root), *handoff.owed(self.demo_root)])
        self._handed: tuple | None = None
        #: The kiosk sessions a process of its own is handing over (`handoff.Apart`).
        self._apart: list[handoff.Apart] = []
        #: A departure, or a stranded session's return, a console owes an answer on:
        #: kept until it is answered or another replaces it (`_unasked`).
        self.question: _link.Question | None = None
        #: What a departure's `question` was posed for -- the animal, deployment and
        #: setup of its open (fix round 1 of Task 7). **Set whenever a departure question
        #: is posed, and read only beside one** (`_open`), so it is never cleared; a
        #: stranded return's question is bound by its session alone.
        self._posed_for: tuple = ()
        #: The service's own refusals while no session is open, capped as a session's.
        self.refusals: list = []
        self.refusals_dropped = 0
        #: **What the service did itself while no session is open** (`Idle.controls`; the console
        #: settings build's Task 8): a new color saved, and how the panel shows its set, for the
        #: changes feed; the last `link.CONTROL_HISTORY`, cleared as a session opens.
        self.controls: list = []
        #: **The last closed session's final frame** (the b3a-2 final review, I2; spec
        #: §6.2: "The session then closes and the page shows its summary"), for the idle
        #: frames until the next session opens (`Idle.closed`). Set as the session
        #: publishes its `closed` frame (`_Routed.publish`), cleared as the next opens
        #: (`_route`).
        self.closed: _link.Telemetry | None = None
        #: The service's runs (the b3a-1 plan, decision 18): a run `_start` accepted
        #: this pass and not started, `(RunSpec, rows, by, accepted)` with `by` an `Actor`
        #: and `accepted` the warnings its start accepted; and an `EndSession` that arrived
        #: during a run (`_Routed`), finished once the run returns (`step`).
        self._starting = None
        self._ending = None
        #: The idle frame's warnings and the calendar day they were listed on (the engine B
        #: plan, call 27), or `None` before the first idle frame.
        self._idle_listed: tuple | None = None
        #: Each offered task file's declared name and title, with its stamp as they were read
        #: (`_titles`).
        self._titles_read: dict[str, tuple] = {}
        #: **The host clock's reading for the open's warning**, and the service's wall it was
        #: taken at (`_host_clock_reading`): the first taken here, as `wlx taskd` starts, where
        #: no command waits on it; each after on `_host_clock_thread`, started by a housekeeping
        #: pass (`_refresh_host_clock`), which replaces the pair whole once it has read.
        now = self.wall_now()
        self._host_clock: tuple = (now, _hostclock.for_warning(now))
        self._host_clock_thread: threading.Thread | None = None
        #: **The eye tracker** (`xgaze.Tracker`; `--eye-tracker`), for this service's life, or `None`
        #: where none is named. Given its wire (`xgaze.named`) and how long it is waited for. **Made last**,
        #: so that a service that cannot be made leaves the eye tracker to `run`, which darkens it.
        self._tracker_waits()
        try:
            with _TRACKER_MADE:
                self.tracker = None if eye_tracker is None else _xgaze.Tracker(
                    eye_tracker, wall=self.wall_now, ended_here=self._ended_here,
                    waiting=lambda: self._waiting, **(eye_tracker_bounds or {}))
        except _eyelamp.TrackerTaken as other:
            raise SystemExit(f"refused: {other}. Only one may use it at a time, so nothing was sent to it "
                             f"and its session stays as it is: stop that one first") from None
        #: **The eye trackers this computer left with a lamp that may still be on**, and that this service
        #: does not use (`xgaze.left_lit`): said on every page until a person says that the lamp is off.
        self._lamps_left = _xgaze.left_lit(None if self.tracker is None else self.tracker.permission.path)

    def wall_now(self) -> float:
        """The service's wall: a test's, or its own `SessionClock`, anchored once."""
        return self.wall_clock() if self.wall_clock is not None else self._clock.now()

    def _today(self) -> date:
        """The service's calendar day, on its own wall: what a calibration's age counts to.
        **This host's local date**, in the zone `wlx taskd` runs in (`date.fromtimestamp`): a
        record's `measured_on` is a date with no zone, written on the rig's own calendar, so
        its age and whether it is dated after today are counted on that calendar, never UTC's
        -- a calibration turns 31 days old at the rig's local midnight."""
        return date.fromtimestamp(self.wall_now())

    def calibration_warnings(self) -> list:
        """The rig's calibration on the warnings list (engine spec §7.1, §7.10): the default,
        a measured one's age past 30 days, one dated after today -- and, while the record the
        rig names will not load, that the default runs in its place, first (XC-352's E1), the
        default's own sentence saying why it stands in (the warnings-over-refusals review's M4)."""
        refused = self.calibration_refused
        unloaded = warnlist.of_unloaded(refused) if refused else []
        return unloaded + warnlist.of_calibration(self.calibration, self._today(),
                                                  unloaded=bool(refused))

    def _host_clock_reading(self) -> _hostclock.Reading:
        """**The host clock's state, for the open's warning** (the lab-time spec §4): the latest
        reading the service holds, **never waiting on one** (the PI's ruling for the drawings,
        2026-11-25: a Stop or a manual reward is never noticeably delayed by background
        checking). Between runs it is at most `HOST_CLOCK_EVERY_S` and a pass old
        (`_refresh_host_clock`); after a long run, the one held until the pass that follows it
        has read again."""
        return self._host_clock[1]

    def _refresh_host_clock(self) -> None:
        """**A new reading started, on a thread of its own, once the one held is
        `HOST_CLOCK_EVERY_S` old** on the service's wall, and none is under way: read through
        `hostclock.for_warning` (wl-clock, chrony, the kernel, then none; it never raises), bounded by
        `hostclock.LONGEST_WAIT_S`, and held once it answers. Called at each housekeeping
        pass's start, so never in a run, and no command waits on it. **A thread that cannot start
        stops nothing**: the reading held stays, and the next pass tries again."""
        now = self.wall_now()
        if now - self._host_clock[0] < HOST_CLOCK_EVERY_S:
            return
        if self._host_clock_thread is not None and self._host_clock_thread.is_alive():
            return

        def read() -> None:
            self._host_clock = (now, _hostclock.for_warning(now))

        self._host_clock_thread = threading.Thread(target=read, name="wlx host clock",
                                                   daemon=True)
        try:
            self._host_clock_thread.start()
        except Exception:  # noqa: BLE001 -- no thread to be had: lab time never stops a step
            self._host_clock_thread = None

    def open_warnings(self, deployment: Deployment) -> list:
        """The warnings an open lists (engine spec §19.3: "at open"): the rig's calibration's,
        a chaired session's free head, and since the lab-time build the host clock not
        confirmed synchronized (`warnlist.of_host_clock`, its spec §4) -- known before any run.
        **Every run's pre-flight lists these too** (`_start`), so a resumed session is asked the
        host clock's with its first run, and any session is asked it again when its state
        changes."""
        return (self.calibration_warnings() + warnlist.of_deployment(deployment)
                + warnlist.of_host_clock(self._host_clock_reading()))

    def _idle_warnings(self) -> tuple:
        """What an idle frame lists, unaccepted: every warning an open can ask for, a chaired
        session's included (`open_warnings`), which the dialog marks as a chaired session's.
        **Listed once per calendar day of the service's wall** (the engine B plan, call 27),
        not on every pass; and a fault listing them is one row saying so, never the end of
        publishing -- an open lists them again itself. Only a listing that succeeds is kept for
        the day: while it faults it is tried again at every pass, so the row goes once it lists.
        The fault is said through `_fault`, so one whose own `str()` raises is said by its type.
        Each row is cut for the frame (`link.WarningRow.of`): a record that will not load is
        quoted, and a fault says anything.

        **Except the host clock's** (the lab-time spec §4): left out of the day's rows and taken
        on every pass from `_host_clock_reading`, so the list follows the clock within
        `HOST_CLOCK_EVERY_S` and a pass, and an open taken from it offers the key the open asks
        for."""
        try:
            today = self._today()
            if self._idle_listed is None or self._idle_listed[0] != today:
                self._idle_listed = (today, self._rows(
                    entry for entry in self.open_warnings(Deployment.RIG_CHAIRED)
                    if entry.code != warnlist.HOST_CLOCK))
            return self._idle_listed[1] + self._rows(
                warnlist.of_host_clock(self._host_clock_reading()))
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            return (_link.WarningRow.of(
                warnlist.UNLISTED,
                f"listing the warnings an open asks to accept raised {_fault(broken)}; an open "
                f"lists them again itself",
                (), None, None,
            ),)

    @staticmethod
    def _rows(entries) -> tuple:
        """`entries` as an idle frame's rows, none accepted yet."""
        return tuple(_link.WarningRow.of(entry.code, entry.detail, entry.accepted_in, None, None)
                     for entry in entries)

    # --- the loop -----------------------------------------------------------------

    def serve(self, stop: threading.Event) -> None:
        """Pass after pass until `stop` is set: `wlx taskd`'s loop, and the one thread
        every mark is taken on. `stop` is read between passes."""
        while not stop.is_set():
            self.step()

    def step(self) -> None:
        """One housekeeping pass: wait for a console (up to `HOUSEKEEPING_S`), stamp a
        mark, take every command waiting, publish one frame -- and then run a run
        accepted in this pass, finishing an `EndSession` that arrived during it. Each pass first
        starts a new reading of the host clock when one is due, on a thread of its own
        (`_refresh_host_clock`).

        **A kiosk serving trials does not wait** (XC-687; the kiosk plan's Task 10): while its next
        boundary binds a trial (`kiosk.Kiosk.ready`), the pass drains the link without waiting, and
        its trials run back to back, each paced by the display as a run's are; an idle kiosk waits
        for a console as the service does, and one waiting for its pump to pour no longer than the
        pour has left (`kiosk.Kiosk.pour_left_s`; the reward structure's §12).

        **A kiosk found open as the service started is resumed first** (`_restart_kiosk`; the kiosk
        plan's Task 12), by a pass that finds no session and no kiosk open, before the commands it
        drains, so nothing opens beside it. **A kiosk's boundary that raises is contained**
        (`_kiosk_fault`; XC-688): never the end of the service's loop.

        **With nothing open, a closed session's files for the data pipeline are written** (XC-356),
        one slice to a pass that took no command (`_hand_over`), the passes then not waiting for a
        console between them; a kiosk's with its camera's logs, by a process of its own."""
        self._refresh_host_clock()
        if self.open_kiosks and self.kiosk is None and self.session is None:
            self._restart_kiosk(self.open_kiosks.pop(0))
        wait = HOUSEKEEPING_S
        try:
            serving = self.kiosk is not None and self.kiosk.ready()
            if serving:
                wait = 0.0
            elif self.kiosk is not None:
                # A kiosk waiting for its pump to pour waits no longer than the pour has left (the
                # reward structure's §12), so its trial starts as the pour ends.
                wait = min(HOUSEKEEPING_S, self.kiosk.pour_left_s())
        except Exception as broken:  # noqa: BLE001 -- contained (XC-688), said by `_kiosk_fault`
            serving = False
            self._kiosk_fault(broken)
        if self.tracker is not None:
            wait = self.tracker.within(wait)
        mark = self.link.idle(0.0 if self._handing() else wait)
        if mark:
            self._mark(mark)
        commands = self.link.drain()
        for command in commands:
            self._routed(command)
        self._tracker_turn()
        self.publish()
        if self.kiosk is not None:
            # A kiosk session's boundary (the kiosk plan's Task 7): no run of `_start`'s is ever
            # accepted beside it (`_route`). **A fault out of it is contained** (XC-688): said, and
            # the kiosk takes its next boundary; a lane whose trial raised is stopped by its turn.
            try:
                self.kiosk.step()
            except Exception as broken:  # noqa: BLE001 -- contained (XC-688)
                self._kiosk_fault(broken)
            finally:
                if self.pointer_source is not None:
                    # **Every trial the boundary ran has ended**, a fault's too (the Task 13
                    # review, I1): a trial runs whole within `Kiosk.step`, and one that raised
                    # never reached its world's `ended`, so its page's keys are read again here.
                    self.pointer_source.trial_over()
            if self.pointer_source is not None and self.kiosk is not None and not serving:
                # **A demo kiosk's field, for its page to point at** (the kiosk plan's Task 13):
                # published each pass that ran no trial, as a demo run's waiting trial publishes
                # it (`pointer.Worlds.waiting`), since its keys act only over the drawing and no
                # trial is drawn until a key says who is there.
                self.link.publish(pointer.Drawing(
                    self.rig, self.rig.direct(), self.calibration,
                    session_id=self.kiosk.session_id,
                    stand_in=self.stand_in_housings).field(self.kiosk.upcoming_index()))
            return
        if self._starting is None:
            if not commands:
                self._apart_heard()
                if self._handing():
                    self._hand_over()
            return
        run, rows, by, accepted = self._starting
        self._starting = None
        self._run(run, rows, by, accepted)
        if self._ending is not None:
            ending, self._ending = self._ending, None
            self._ended(ending)
        self.publish()

    def publish(self) -> None:
        """The open session's frame, or an idle one."""
        tasks = self._tasks()
        if self.session is not None:
            self.session.offered_tasks = tasks
            # Schema 32 (the paradigms build's Task 7, its plan's Ruling 3): each offered file's
            # declared name and title, read with the parser when the file is new or changed.
            self.session.offered_titles = self._titles(tasks)
            self.session.publish()
            return
        animals = self._animals()
        self.link.publish(
            _link.Idle.of(
                wall_at=self.wall_now(),
                # A stranded demo in this rig's demo folder says so (XC-504): it holds up only
                # another demo's open, and a page keeps *new session* live beside it.
                stranded=(*self.stranded, *(dataclasses.replace(found, demo_folder=True)
                                            for found in self.stranded_demos)),
                question=self.question,
                refusals=self.refusals,
                refusals_dropped=self.refusals_dropped,
                link=self.link,
                animals=animals,
                # Schema 24 (the rig readings design §4.2): each offered animal's Nickname, read once
                # per housekeeping pass, a bad file left out (`_nicknames`, which never raises).
                nicknames=self._nicknames(animals),
                offered_tasks=tasks,
                offered_titles=self._titles(tasks),
                closed=self.closed,
                warnings=self._idle_warnings(),
                controls=self.controls,
                # Schema 21 (demo mode §3.7): whether this is a demo service, and whether a demo
                # can open here -- a gaze endpoint, and on a rig service a demo folder of its own.
                demo=self.demo_service,
                gaze=self.link.gaze_endpoint is not None
                and (self.demo_service or self.demo_root is not None),
                # Schema 26 (the sync box client's design §6): which box the number comes from.
                sync_box=self.sync_box.address,
                # Schema 27 (the kiosk plan's Task 7): the kiosk session open, by its number.
                kiosk=None if self.kiosk is None else self.kiosk.session_id,
                # Schema 29 (the kiosk plan's Task 18): what the kiosk page shows, built here, at a
                # housekeeping pass, never in a trial; and whether this service can open a kiosk.
                kiosk_frame=self._kiosk_frame(),
                kiosk_host=self.identity is not None and self.panel is not None
                and not self.demo_service,
                # Schema 30 (XC-356): the systems the New session dialog offers as ticks.
                systems=() if self.demo_service else handoff.ordered(self.rig.systems),
                systems_ticked=() if self.demo_service else self._systems_ticked(),
                # Schema 34: the eye tracker, with no session of ours open there.
                tracker=None if self.tracker is None
                else _link.TrackerFrame(**self.tracker.frame()),
                lamp_left=self.lamp_left,
            )
        )

    def _kiosk_frame(self) -> "_link.KioskFrame | None":
        """**The open kiosk's page** (`kiosk.Kiosk.frame`; the kiosk plan's Task 18), or `None` with
        no kiosk open or a demo's, whose page is the console's demo screen. **A page that cannot be
        built is said once and the last one kept** (`_page_broken`), its pause, hold, log and lanes
        read live (`kiosk.Kiosk.kept_frame`): never the end of a pass, and never a pause, since the
        kiosk's work goes on without its page."""
        kiosk = self.kiosk
        if kiosk is None or self.demo_service:
            return None
        try:
            built = kiosk.frame()
        except Exception as broken:  # noqa: BLE001 -- the page's, contained; said once
            sentence = (f"Kiosk session {kiosk.session_id}'s console page could not be built "
                        f"({_kiosk._cause(broken)}); trials and water go on, and the page shows "
                        f"what it last could")
            if self._page_broken != sentence:
                self._page_broken = sentence
                self._kiosk_warning(sentence)
            # Never the console's page while a kiosk is open (the Task 18 review, M11): the last
            # frame built, or one with nothing read -- with what `/health` reads of it taken live
            # (`kiosk.Kiosk.kept_frame`; the Task 20 review, I3), so a pause, hold, unwritable log
            # or lane fault after the page broke is never answered `ok` from the page before it.
            try:
                return kiosk.kept_frame()
            except Exception:  # noqa: BLE001 -- the page's again: the frame with nothing read
                return kiosk.bare_frame()
        self._page_broken = None
        broken = kiosk.log.memory.broken
        if broken is not None:
            # A row the page could not read (`kiosk._LogMemory.taken`; the Task 18 review, M10),
            # said once.
            kiosk.log.memory.broken = None
            self._kiosk_warning(f"Kiosk session {kiosk.session_id}'s console page is missing a "
                                f"row: {broken}; trials and water go on")
        return built

    def shutdown(self, why: str = "wlx taskd stopped with the session open") -> None:
        """The process is stopping -- Ctrl-C at `wlx taskd`'s terminal, or a fault out of
        its loop (`run`) -- so a session still open is recorded as ended without its
        return, saying `why`, and its clock closed. The next start finds it stranded
        (`stranded.find`), which is what makes it safe to stop rather than wait.

        **A kiosk open is left open, saying so** (XC-688; the kiosk plan's Task 12): a
        `service_stopped` row with `why` (`kiosk.Kiosk.stopped`), never `closed`, so the next start
        finds it (`kiosk.open_kiosks`) and resumes it with its number, as after a crash; the box is
        told nothing, as for a session. A write that fails as it stops is said on stderr."""
        kiosk, self.kiosk = self.kiosk, None
        if kiosk is not None:
            try:
                kiosk.stopped(why, how="wlx taskd")
            except OSError as unwritten:
                # A lane's end row, a kept `charged` row or the `service_stopped` row (`stopped`).
                print(f"wlx taskd: a write to kiosk session {kiosk.session_id}'s folder failed as "
                      f"it stopped ({_said(unwritten)}); the next start resumes it",
                      file=sys.stderr)
        session, self.session = self.session, None
        if session is None:
            if self._apart:
                print("wlx taskd: stopped while a closed kiosk session's camera logs were being "
                      "copied; the copying goes on by itself, or the next start does it again",
                      file=sys.stderr)
            if not self.open_kiosks and (self._handed is not None or self._owed):
                # Nothing is lost: the next start finds them (`handoff.owed`; XC-356).
                print("wlx taskd: stopped before every closed session's files for the data "
                      "pipeline were written; the next start writes them", file=sys.stderr)
            return
        if (
            session.welfare.left_cage_wall_at is not None
            and session.welfare.returned_wall_at is None
        ):
            session.return_not_recorded(why, how="wlx taskd")
        if session.opened_wall_at is not None and session.ended_wall_at is None:
            session.end(how="wlx taskd")

    # --- commands -----------------------------------------------------------------

    def _not_opened_after_all(self, command: _link.OpenSession, unwritten: OSError, feed: tuple,
                              kept: int) -> None:
        """**A kiosk whose pump calibration record could not be kept as it opened is not opened** (the
        final review, M2): without it no dose has a volume, now or after any restart, so no animal
        could get water from it. Its folder is taken back, so no restart, listing or `/health` finds
        it open (`kiosk.Kiosk.taken_back`); the feed is as it was before the open (`feed`), with what
        the open said of the box after its first `kept` warnings, but not that a kiosk is open; the
        open is refused, saying the disk is full where it is; and the
        box is told to close the number, as for any open refused after it gave one (`_sync_release`)
        -- but for a demo's, which no box gave."""
        kiosk, self.kiosk = self.kiosk, None
        refusals, self.refusals_dropped, controls, self.closed = feed
        self.refusals[:] = refusals
        self.controls[:] = controls[:kept] + [
            control for control in controls[kept:]
            if "kiosk is open" not in control.said and "kiosk opened" not in control.said]
        why = ("the disk is full" if unwritten.errno in (errno.ENOSPC, errno.EDQUOT)
               else f"a write to it failed ({_kiosk._cause(unwritten)})")
        said = (f"kiosk session {kiosk.session_id} was not opened: the pump's calibration "
                f"could not be written to its folder, since {why}, and no reward has a volume "
                f"without it")
        try:
            kiosk.taken_back()
        except OSError as left:
            said += (f". Its folder could not be removed ({_kiosk._cause(left)}); remove "
                     f"{kiosk.directory.parent} before wlx taskd starts again, or it is taken for an "
                     f"open session")
        if not self.demo_service:
            said += ". The sync box is told to close the number"
        self._refuse("open", command.by, f"{said}. Make room on the disk, then open again"
                     if unwritten.errno in (errno.ENOSPC, errno.EDQUOT) else f"{said}. Open again "
                     f"once the folder can be written")
        if not self.demo_service:
            self._sync_release(kiosk.session_id, command.by)

    def _route(self, command) -> None:
        if isinstance(command, _link.OpenSession):
            if self.demo_service:
                # **Every open in a demo service is a demo** (demo mode §3.1; the plan's call: one
                # path), whatever the page sent, so `_open`'s demo path takes each.
                command = dataclasses.replace(command, demo=True)
            if self.bridge is not None and command.kiosk is None:
                # The bridge's pump takes a kiosk's whole doses, from its calibration snapshot, and no
                # rig session's mL (`bridge.Pump`), so such a session could give no reward.
                self._refuse("open", command.by, "this computer serves a kiosk, through its USB "
                             "bridge, so it opens kiosk sessions alone; nothing was opened")
                return
            if self.bridge is not None and self.real_pump_waits_for is not None:
                # **A kiosk on its real pump is refused until protocol 2** (XC-746; the PI,
                # 2026-12-19: "Merge, real kiosk pump refuses"): here, before `_open` builds its
                # pump, asks the box or writes anything, so nothing reaches the bridge.
                self._refuse("open", command.by, REAL_PUMP_REFUSED)
                return
            idle = self.session is None and self.kiosk is None
            kept = len(self.controls)
            if self.demo_service and command.kiosk is not None:
                # **A demo kiosk opens by its own path** (the kiosk plan's Task 13; `_open`'s
                # docstring: "the demo-mode kiosk is its own path"), never `_open`'s kiosk open,
                # which asks the box for a real number.
                self._open_demo_kiosk(command)
            else:
                self._open(command)
            if idle and self.kiosk is not None:
                # **What the kiosk opens its lanes with** (the kiosk plan's Task 8): this service's
                # build of a lane's session, its pre-flight and its feed (`_lane_parts`).
                self.kiosk.lanes_from(self._lane_parts())
                # Its reservoir's reading, which pauses it when empty (the kiosk plan's Task 16).
                self.kiosk.reservoir = self.reservoir
                feed = list(self.refusals), self.refusals_dropped, list(self.controls), self.closed
                # As for a session (below), the idle feed starts afresh with a kiosk, keeping only
                # what its open said itself (`_open`): a box's missed close, a row not written.
                self.refusals.clear()
                self.refusals_dropped = 0
                del self.controls[:kept]
                self.closed = None
                # **The pump's calibration record, snapshotted for the kiosk** (the kiosk plan's Task
                # 11; the PI's item 12): read once, as it opens; with none, no dose has a volume and
                # the kiosk says so on the feed, after the feed starts afresh (above).
                try:
                    self.kiosk.calibrate(self.dose_calibration)
                except OSError as unwritten:
                    self._not_opened_after_all(command, unwritten, feed, kept)
                    return
                if self.bridge is not None:
                    # Its USB bridge, once a dose has a volume (the kiosk plan's Task 21).
                    self.kiosk.bridged(self.bridge)
            if idle and self.session is not None:
                # **The idle feed starts afresh with each session** (the b3a-1 final
                # review, Minor 7): its refusals were about the time before this one --
                # "send it again answering confirm" among them -- and shown again once
                # the session closed, they would read as pending. While it is open,
                # refusals go to its own feed (`_refuse`). **And the End tab's summary is
                # replaced by this session's** (the b3a-2 final review, I2).
                self.refusals.clear()
                self.refusals_dropped = 0
                self.controls.clear()
                self.closed = None
        elif isinstance(command, _link.EndSession):
            self._ended(command)
        elif self.kiosk is not None and isinstance(command, _link.ToLane):
            # **A command for one animal's lane** (the kiosk plan's Call 5 and Task 9; the PI's
            # welfare approval of 2026-12-06, items 4 and 5): the kiosk routes it, or refuses it with
            # nothing done.
            try:
                self.kiosk.route(command)
            except _link.CommandRefused as refused:
                self._refuse(refused.name, refused.by, refused.why)
        elif self.kiosk is not None and isinstance(command, _link.ManualReward):
            # **A manual reward is the kiosk's, naming no animal** (the PI's item 6 as he changed it,
            # 2026-12-06): given, charged to the animal seen drinking it, or recorded unattributed;
            # refused with no dose calibration record (`kiosk.Uncalibrated`; the plan's Task 11),
            # past its cap, with no lane's limit to cap it, or with no MANUAL_REWARD code
            # (`kiosk.ManualRefused`; the PI, 2026-12-06: "Animal's reward limit"), nothing given.
            try:
                self.kiosk.manual_reward(command.by)
            except (_kiosk.Uncalibrated, _kiosk.ManualRefused) as refused:
                self._refuse("reward", command.by,
                             f"a kiosk session is open ({self.kiosk.session_id}), and {refused}")
            except Exception as broken:  # noqa: BLE001 -- contained (XC-661), said by `_kiosk_fault`
                # **A press whose pump raises is a fault, contained** (XC-661; the Task 15
                # re-review, R2): said, refused, and the kiosk left to take its next boundary, as a
                # trial's pump fault is (XC-688) -- never the end of `wlx taskd`. A dose the ledger
                # charged keeps its `charged` row (`Kiosk.manual_reward`).
                self._kiosk_fault(broken, "manual reward")
                cause = _kiosk._cause(broken)
                if isinstance(broken, _dosing.Unrecorded):
                    said = (f"was not given: {cause}. It is recorded as charged. Check the disk before "
                            f"pressing again")
                else:
                    said = (f"failed ({cause}): it may not have been given, and a dose charged before "
                            f"the fault is recorded as charged. Check the pump before pressing again")
                self._refuse("reward", command.by, (
                    f"a kiosk session is open ({self.kiosk.session_id}), and its manual reward {said}"))
        elif isinstance(command, (_link.EditAssignment, _link.ApproveAssignment)):
            self._assignment_command(command)
        elif isinstance(command, (_link.Enroll, _link.AssertAnimal, _link.EndAssertion)):
            self._staff_command(command)
        elif isinstance(command, _link.AcknowledgeRestart):
            self._acknowledge_restart(command)
        elif self.kiosk is not None and not isinstance(command, (_link.DefineColor, _link.Judge)):
            # **A kiosk takes a command of one animal's run only naming the animal** (the kiosk
            # plan's Call 5), inside a lane command (above): sent bare, it is refused, nothing done.
            # A draft to judge is no command, and with no session of one animal open it is dropped
            # below, never refused (the merge of the setting drawings).
            # A resume too: no session is resumed beside a kiosk, as none opens beside it
            # (`_open`). **A start or a check, saying where a lane's run comes from** (the design
            # §5.1 and §5.9, item 2): `_start` is never reached in a kiosk.
            why = ("a command for one animal's run must name the animal, inside a lane command "
                   "(`lane`), and this one names none")
            if isinstance(command, _link.ResumeSession):
                why = "no session is resumed beside it"
            if isinstance(command, (_link.StartRun, _link.CheckRun)):
                why = ("a lane starts only from its animal's approved assignment "
                       "(subjects/<animal>/kiosk.json), as its animal is first confirmed, never "
                       "from a console's start")
            self._refuse(
                command.name if isinstance(command, _link.SetParameter) else command.KIND,
                getattr(command, "by", None),
                f"a kiosk session is open ({self.kiosk.session_id}), and {why}; nothing was done",
            )
        elif isinstance(command, _link.CheckRun):
            self._check(command)
        elif isinstance(command, _link.StartRun):
            self._start(command)
        elif isinstance(command, _link.ResumeSession):
            idle = self.session is None
            if idle and self._astray(command.session_id) is not None:
                self._in_its_folder(command, lambda: self._resume(command))
            else:
                self._resume(command)
            if idle and self.session is not None:
                # As for an open: the idle feed and the last summary were about before.
                self.refusals.clear()
                self.refusals_dropped = 0
                self.controls.clear()
                self.closed = None
        elif isinstance(command, _link.DefineColor):
            self._define_color(command)
        elif isinstance(command, _link.ToLane):
            # With no kiosk open (above), a lane command has no lane (the kiosk plan's Task 9).
            self._refuse(command.KIND, command.by, NO_KIOSK)
        elif isinstance(command, _link.Judge):
            # **Not a command** (the setting drawings plan's Call 3): a draft to judge goes to the
            # open session, which answers it on its next frame, and with none open it is dropped,
            # with no refusal row, since nothing was asked of a run and no one sent it.
            if self.session is not None:
                self.session.receive(command)
        elif self.session is not None:
            self.session.receive(command)
        elif isinstance(command, _link.ManualReward):
            # Spec §6.0: with no session open the button flushes the line, counted to no
            # animal -- a slice of its own (XC-158). Until then, refused as a reward.
            self._refuse(
                "reward",
                command.by,
                "no session is open, so no reward was given: a reward with no session "
                "open, which flushes the line, waits on XC-158",
            )
        else:
            self._refuse(
                command.name if isinstance(command, _link.SetParameter) else command.KIND,
                command.by,
                "no session is open, so a command for a run is not applied; open a "
                "session first",
            )

    def _start_from_config(self, command: _link.StartRun) -> None:
        """**A start naming a config** (the paradigms design §5.8; its plan's Task 7): judged by
        the rule the pre-flight's offer is (`library.config_for_start`, `offered_configs`' rule, the
        plan's Ruling 5) and refused with one sentence **before the welfare-listed `_start` is
        reached** where the config would have been left out of the offer -- it does not load,
        belongs to another task, names a setting the task does not declare, one this session's
        bounds cap, or a value outside the task's range; then `_route` and its `_start`, both
        unchanged, and **only if they kept a run to start in this call**, that run's `RunSpec`
        carries the config (`taskd.RunConfig`). `_start` reads no config: the values it judges are
        the start's, and they are the values that run.

        **A start `_start` would refuse whatever its config** -- no session between runs, a run
        already starting, a kiosk open, a task file `_task` would not accept -- is theirs alone,
        which refuse it as today: no config is read for no session or for a file that is not one. **The task is
        loaded here as the pre-flight loads it** (`cli._load_task`; the loaded task's own name is
        authoritative, Ruling 4), so the offer and the start read one name; one that does not load
        refuses the start, saying so, rather than start a run without the config it was picked
        with. Read at a start, between runs; never in a trial."""
        session, name = self.session, command.task
        if (
            session is None
            or session.phase != "between_runs"
            or self._starting is not None
            or not (_folder_name(name) and name.endswith(".py") and (self.tasks / name).is_file())
        ):
            self._route(command)
            return
        path = self.tasks / name
        failing = f"the config {command.config!r} could not be read"
        try:
            config = config_for_start(library_root(path), _cli._load_task(path), command.config,
                                      session.spec.bounds.ceilings)
        except (SystemExit, Exception) as refused:  # noqa: BLE001 -- a task's or a config's file
            said = (_sentence_or(refused, failing) if isinstance(refused, SystemExit)
                    else f"{failing}: {_said(refused)}")
            self._refuse("start", command.by,
                         _link.cut(f"{said}; no run started", _link.NOTE_LIMIT))
            return
        self._route(command)
        if self._starting is None:
            return
        run, *kept = self._starting
        self._starting = (
            dataclasses.replace(run, config=RunConfig(
                name=config.name, version=config_version(config), settings=dict(config.settings),
            )),
            *kept,
        )

    def _define_color(self, command: _link.DefineColor) -> None:
        """**A new color saved as its set's proposed file** (`link.DefineColor`; the console settings
        design's §6; its plan's Task 8; the PI, 2026-11-16: "Saved into a color set file", and for
        this plan "Proposed file first"), in any phase, the service's and never a run's.

        It reads `<--tasks>/../stimuli/<set>.json` -- or the proposal already made of it,
        `stimuli/proposed/<set>.json`, which it extends -- defines the color by its method in that
        set's frame (`colordef.chromaticity`), and writes the set's whole file with the color added
        (`colordef.proposal`) to `stimuli/proposed/<set>.json`, atomically (a temporary file beside
        it, then `os.replace`). **Never the set's own file** (the planner's call, COL-38): XC-150's
        pull is not built, so a file in the checkout is read at the next load whether committed or
        not, and a rig would use a color the PI had not reviewed; he commits it by moving it into
        `stimuli/`. **A new set** (`new_set`) takes `colordef.new_set`'s apex, luminance and, by
        hue angle, its design.

        **Refused, writing nothing**, with the sentence on the feed: a `--tasks` with no `stimuli`
        folder beside it, as wl-xtasks has; a set that is missing, unless new, or that exists, if
        new; a set's name no file can have; and whatever the definition or the proposal refuses (a
        name the set has, a number no color has). **Then said on the changes feed** -- the open
        session's (`Session.say`), or the idle frame's (`controls`): where it was saved, and, as a
        `warning`, how the session's panel shows the set with it, or with no session open the
        rig's (the default where it names none): "adding it desaturates isohue by N% on
        calibration X" (`photometry.realize`). Between trials or between runs, never in a frame."""
        from wl_xcon import colordef
        from wl_xcon.photometry import ColorSet, realize

        by, kind = command.by, command.KIND
        stimuli = self.tasks.parent / "stimuli"
        if not stimuli.is_dir():
            self._refuse(kind, by, (
                f"--tasks {self.tasks} has no stimuli folder beside it, as wl-xtasks has, so "
                f"there is no color set to add {command.name!r} to; nothing was written"))
            return
        try:
            named = colordef.set_name(command.colorset)
        except ValueError as refused:
            self._refuse(kind, by, f"{refused}; nothing was written")
            return
        own, proposed = stimuli / f"{named}.json", stimuli / "proposed" / f"{named}.json"
        if command.new_set and own.exists():
            self._refuse(kind, by, (
                f"color set {named!r} exists already ({own}); a new set takes a name no set has, "
                f"so {command.name!r} was not saved"))
            return
        if not command.new_set and not own.is_file():
            self._refuse(kind, by, (
                f"there is no color set {named!r} under {stimuli}; a color goes into a set that is "
                f"there, or a new one, so {command.name!r} was not saved"))
            return
        numbers = dict(command.numbers)
        try:
            if proposed.is_file():
                within = colordef.frame(ColorSet.load(proposed))
            elif command.new_set:
                within = colordef.new_set(named, command.method, numbers)
            else:
                within = colordef.frame(ColorSet.load(own))
            xy = colordef.chromaticity(within, command.method, numbers)
            data = colordef.proposal(
                within, command.name, xy, method=command.method, numbers=numbers, by=by,
                rig=Path(self.rig_path).stem or "this rig",
                on=date.fromtimestamp(self.wall_now()).isoformat())
            added = ColorSet(**data)
        except (ValueError, OSError) as refused:
            self._refuse(kind, by, f"{command.name!r} was not saved: {refused}")
            return
        try:
            proposed.parent.mkdir(exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=proposed.parent, prefix=f".{named}.",
                                                 suffix=".json")
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as file:
                    file.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temporary, proposed)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except OSError as failed:
            self._refuse(kind, by, f"{command.name!r} was not saved: {proposed} could not be "
                                   f"written ({failed})")
            return
        x, y = added.colors[command.name]
        shown = f"{self.tasks.parent.name}/stimuli/proposed/{named}.json"
        said = [(kind, (
            f"{command.name} ({colordef.SAID[command.method]}: "
            f"{colordef.numbers_words(command.method, numbers)}) at x {x:.5f}, y {y:.5f} saved "
            f"to {shown} for the PI to review and commit; a rig uses it once committed and "
            f"pulled"))]
        calibration = self.calibration if self.session is None else self.session.spec.calibration
        panel = calibration.id or calibration.measured_on
        try:
            before = 0.0 if not within.colors else realize(ColorSet(
                name=within.name, colors=within.colors, apex=within.apex,
                luminance_cd_m2=within.luminance_cd_m2), calibration).desaturation
            after = realize(added, calibration).desaturation
        except ValueError as unshown:
            said.append(("warning", f"adding {command.name} to {named}: {unshown}"))
        else:
            if after > before + colordef.DESATURATED:
                was = f", where without it the set gives up {100 * before:.1f}%" if before else ""
                said.append(("warning", (
                    f"adding {command.name} desaturates {named} by {100 * after:.1f}% on "
                    f"calibration {panel}{was}: every color of the set gives up that share of its "
                    f"distance from the apex so all fit, their luminance held")))
        for row_kind, sentence in said:
            if self.session is not None:
                self.session.say(row_kind, by, sentence)
            else:
                self.controls.append(_link.Control(kind=row_kind, by=by, at=self.wall_now(),
                                                   said=sentence))
                del self.controls[: -_link.CONTROL_HISTORY]

    def _refuse(self, name: str, by: Actor | None, why: str) -> None:
        """Onto the open session's feed, or, with none open, the idle frame's."""
        if self.session is not None:
            self.session.refuse(name, by, why)
            return
        self.refusals.append(_link.Refused(name=name, by=by, why=why))
        if len(self.refusals) > _link.REFUSAL_HISTORY:
            self.refusals_dropped += len(self.refusals) - _link.REFUSAL_HISTORY
            del self.refusals[: -_link.REFUSAL_HISTORY]

    def _demo_stranded(self, session_id: str | None):
        """The stranded demo in this rig's demo folder that `session_id` names, or `None`."""
        return next((found for found in self.stranded_demos if found.session_id == session_id),
                    None)

    def _astray(self, session_id: str | None):
        """The real session stranded in this rig's demo folder that `session_id` names
        (`stranded_astray`), or `None`."""
        return next((found for found in self.stranded_astray if found.session_id == session_id),
                    None)

    def _in_its_folder(self, command, act: Callable[[], None]) -> None:
        """**A real session stranded in the demo folder, resumed or ended where it is**
        (`_route`, with no session open; the whole-build review's I1): `act` -- `_resume`, or
        `_end` and so `_close_stranded`, each by its own rules -- taken with `root` the demo
        folder's (`_in_demo_root`) and `stranded` as it is, which holds it, so its record is read
        and written in its own folder and its entry leaves `stranded` as any one's does. **Refused,
        doing nothing, when a session under `--root` has the same id**, as a demo's End is
        (`_end_stranded_demo`)."""
        found = self._astray(command.session_id)
        if (self.root / command.session_id).exists():
            self._refuse(
                command.KIND, command.by,
                f"session {command.session_id} of {found.subject or 'an unreadable record'} is "
                f"stranded in the demo folder ({self.demo_root}), and a session under --root "
                f"({self.root}) has the same id, so a command naming it could be read as either; "
                f"nothing was done. Move one of the two folders by hand, then restart wlx taskd",
            )
            return
        try:
            self._in_demo_root(act, self.stranded)
        finally:
            # As `act` left it in `stranded`, which only it has the id in: gone once resumed or
            # its return recorded, or marked not resumable in its place (`_resume`).
            now = next((entry for entry in self.stranded
                        if entry.session_id == found.session_id), None)
            at = next(i for i, entry in enumerate(self.stranded_astray) if entry is found)
            if now is None:
                del self.stranded_astray[at]
            else:
                self.stranded_astray[at] = now

    def _end_stranded_demo(self, command: _link.EndSession) -> None:
        """**A stranded demo's End, in this rig's demo folder** (`_route`, with no session open):
        **refused, ending nothing, when a session under `--root` has the same id**, stranded or
        not, so an End can never reach a real animal's record through the demo folder's path,
        nor be read as meaning the other; otherwise taken against the demo folder
        (`_in_demo_root`). The service never gives two folders one id (`_session_for`), so only a
        folder copied or renamed by hand meets the refusal, which says how to undo it."""
        if (self.root / command.session_id).exists():
            self._refuse(
                "end", command.by,
                f"session {command.session_id} is a stranded demo in the demo folder "
                f"({self.demo_root}), and a session under --root ({self.root}) has the same id, so "
                f"an End naming it could be read as either; nothing was ended. Move the demo's "
                f"folder out of {self.demo_root} by hand, then restart wlx taskd",
            )
            return
        self._in_demo_root(lambda: self._end(command), self.stranded_demos)

    def _in_demo_root(self, act: Callable[[], None], stranded: list) -> None:
        """**`act` taken against this rig's demo folder**: `root` is its (`demo_root`) and
        `stranded` the list given while it runs, then `--root`'s again. So a stranded demo's
        return is taken by `_end` and `_close_stranded`, welfare-critical and **unchanged**, by
        the rules and the rows of any stranded session's, written into its own record in the
        demo folder; the question a far return poses stays the service's, for its session.
        Asked by `_end_stranded_demo` with `stranded_demos`, and by `_in_its_folder` with
        `stranded` itself, once no session under `--root` has the id.

        **Nothing else reads either meanwhile.** `wlx taskd` runs one Python thread, the one
        running `serve`, which takes every command and every mark and publishes each frame, one
        after another (`step`); the link is sockets read on that thread, with no thread of its
        own; `wlx serve` and its threads are another process. A Ctrl-C between the two restores
        can leave `stranded` the demo folder's, and its handler (`run`) reads neither before
        `wlx taskd` exits: `shutdown` reads only the open session, and none is open here."""
        root, kept = self.root, self.stranded
        self.root, self.stranded = self.demo_root, stranded
        try:
            act()
        finally:
            self.root, self.stranded = root, kept

    def _mark(self, mark: int) -> None:
        """A mark signal with no run checking for one: stamped into the open session, or
        refused while idle, since it belongs to no session (the b3a-1 plan, decision 16)."""
        if self.session is not None:
            self.session.stamp(mark)
        else:
            self._refuse("mark", None, "no session is open, so the mark was not recorded")

    def _animals(self) -> tuple[str, ...]:
        """The animals a session may be opened for: folders under `--subjects` holding a
        bounded config, **named as an open accepts** (`_folder_name`; fix round 1 of Task
        7), so the idle frame never offers an animal every open would refuse."""
        if not self.subjects.is_dir():
            return ()
        return tuple(
            sorted(
                p.name
                for p in self.subjects.iterdir()
                if _folder_name(p.name) and (p / "bounds.py").is_file()
            )
        )

    def _nicknames(self, animals: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        """`(folder, Nickname)` for each of `animals` whose folder holds a Nickname that is used
        (`animals.read_nickname`; the rig readings design §4.2), in `animals`' order: what the idle
        frame offers beside them. One with none, or with a file not used, is left out, and a bad
        file never stops the listing (`read_nickname` never raises)."""
        found = []
        for animal in animals:
            nickname = _names.read_nickname(self.subjects / animal)
            if nickname.text is not None:
                found.append((animal, nickname.text))
        return tuple(found)

    def _titles(self, tasks: tuple[str, ...]) -> tuple[tuple[str, str, str], ...]:
        """`(file, declared name, title)` for each of `tasks`, in their order
        (`library.offered_title`; the paradigms build's Ruling 3): read with the parser, never
        run, and never raising. **Looked at once per housekeeping pass, parsed only when a file
        is new or its size or time of change is** (`library.file_stamp`): a kiosk serving trials
        takes a pass between every two of them, so a library of any size is not parsed there."""
        kept = self._titles_read
        self._titles_read = {}
        for name in tasks:
            path = self.tasks / name
            stamp = file_stamp(path)
            held = kept.get(name)
            self._titles_read[name] = (held if held is not None and stamp is not None
                                       and held[0] == stamp else (stamp, offered_title(path)))
        return tuple(self._titles_read[name][1] for name in tasks)

    def _tasks(self) -> tuple[str, ...]:
        """The task files a run may use: `*.py` under `--tasks`, **named as a run
        accepts** (`_folder_name`, which also leaves out a `_`-prefixed module), so a
        frame never offers a task every run would refuse (`_task`)."""
        if not self.tasks.is_dir():
            return ()
        return tuple(sorted(p.name for p in self.tasks.glob("*.py") if _folder_name(p.name)))

    # --- opening --------------------------------------------------------------------

    def _session_for(self, command: _link.OpenSession, *, card: Callable[[], object] | None = None,
                     pump: Callable[[], object] | None = None, demo: bool = False) -> Session:
        """The session an `OpenSession` asks for, built and **not opened**: nothing is
        written. Raises `SystemExit`, `ValueError` or `Exceeded` with the sentence a
        refusal says. **Built on the card and the pump `card` and `pump` make**, the service's own
        when `None`; **a demo with `demo`** (demo mode; `_build`).

        **A command whose `demo` is set is refused unless `demo` is given** ("a demo opens only
        through Service._open's demo path"): `_open` decides a demo's apparatus and passes it here
        (demo mode §8, its second change), so a demo never becomes a live session by a path that
        did not. **A demo's session id is free in both of a rig's folders, and on a rig service no
        demo opens while one in its demo folder is stranded** (the stranded rule within a demo's
        own folder, demo mode §3.2).

        **A real open names no number** (XC-460; the sync box client's design §2, welfare item 4):
        its `session_id` must be `""`, a typed one refused (`TYPED_NUMBER`), and it is built on
        `PENDING`, which nothing writes; `_open` gives it the box's number, checked free in both
        folders (`_sync_open`), so an End naming one names one session, before its departure is
        marked."""
        if command.demo and not demo:
            raise ValueError(
                "a demo opens only through Service._open's demo path, and this one did not come "
                "through it, so nothing was recorded"
            )
        if not demo and command.session_id != "":
            raise ValueError(TYPED_NUMBER)
        named = (("session id", command.session_id),) if demo else ()
        for what, name in (*named, ("animal", command.animal)):
            if not _folder_name(name):
                raise ValueError(
                    f"a {what} is one folder name -- letters, digits, '_', '.' and '-', "
                    f"starting with a letter or digit -- and {name!r} is not one"
                )
        # Asked for its refusal alone: a rig service's demo with no demo folder has nowhere to go.
        self._session_root(demo)
        if demo and not self.demo_service and self.stranded_demos:
            names = "; ".join(f"session {found.session_id}" for found in self.stranded_demos)
            raise ValueError(
                f"no demo opens while a demo's return is not recorded: {names}, in "
                f"{self.demo_root}. Record its return with End session, naming its session"
            )
        for folder in self._session_folders() if demo else ():
            if (folder / command.session_id).exists():
                raise ValueError(
                    f"session id {command.session_id!r} is already used under {folder}; "
                    f"every session has its own"
                )
        session, _bounds = self._build(
            session_id=command.session_id if demo else PENDING, animal=command.animal,
            deployment=command.deployment, view=command.view,
            session_kind=command.session_kind,
            delivered_today=command.delivered_today,
            card=self._card if card is None else card,
            pump=self._pump if pump is None else pump,
            demo=demo,
            systems=() if demo else self._systems(command.systems),
        )
        return session

    def _systems_ticked(self) -> tuple[str, ...]:
        """**Which of the rig's systems start ticked** on the New session dialog (XC-356): the rig
        file's `systems_ticked`, of those it has, and never a simulated sync box, which records
        nothing. **The place where the sync box's own word replaces the person's tick** (XC-740): its
        client (`self.sync_box`) can be asked here whether the box is recording."""
        return tuple(name for name in handoff.ordered(self.rig.systems_ticked)
                     if name in self.rig.systems
                     and not (name == "syncbox" and isinstance(self.sync_box, syncbox.Simulated)))

    def _kiosk_systems(self) -> tuple[str, ...]:
        """**The systems a kiosk session lists for the data pipeline** (XC-678; wl-xpreproc's kiosk
        intake §5.4): the sync box, when the rig file ticks it and the box is real, as a rig's New
        session dialog starts it (`_systems_ticked`); nothing else records a kiosk (the kiosk
        design's non-goals), and a demo asks no box."""
        return () if self.demo_service else tuple(
            name for name in self._systems_ticked() if name == "syncbox")

    def _systems(self, ticked: "tuple[str, ...] | None") -> tuple[str, ...]:
        """**The systems a real open lists**: those it ticked, or with none said the rig's own. One
        this rig does not have is refused, since a session listing it would wait for it forever."""
        if ticked is None:
            return self._systems_ticked()
        missing = [name for name in ticked if name not in self.rig.systems]
        if missing:
            raise ValueError(
                f"this rig has no {', '.join(missing)}: its rig file lists "
                f"{', '.join(self.rig.systems) or 'no recording system'}. Reload the page and open "
                f"again, or add it to the rig file's systems")
        return handoff.ordered(ticked)

    def _session_folders(self) -> tuple[Path, ...]:
        """Every folder a session of this service is written in: `--root`, and `--demo-root` where
        there is one."""
        return (self.root,) if self.demo_root is None else (self.root, self.demo_root)

    def _session_root(self, demo: bool) -> Path:
        """**Where a session is written**: `--root`; a demo service's demo there too, its own
        folder's; and **a demo on a rig service in its demo folder** (`--demo-root`), never under
        `--root` (the PI, 2026-11-14, "A demo folder of its own"), refused with none."""
        if not demo or self.demo_service:
            return self.root
        if self.demo_root is None:
            raise ValueError(
                "this rig service names no --demo-root, so a demo has nowhere apart from the real "
                "sessions to go"
            )
        return self.demo_root

    def _build(
        self,
        *,
        session_id: str,
        animal: str,
        deployment: str,
        view: str,
        session_kind: str,
        delivered_today: float | None,
        card: Callable[[], object],
        pump: Callable[[], object],
        demo: bool,
        systems: "tuple[str, ...] | None" = None,
    ) -> tuple[Session, Bounds]:
        """A session for `animal`, built from its files under `--subjects` and **not
        opened**: nothing is written. Returned with the bounds it loaded, which a resume
        compares with its record's (`_resume`). Raises `SystemExit`, `ValueError` or
        `Exceeded` with the sentence a refusal says. **On the card and the pump the factories
        `card` and `pump` make**, which the caller decides (`_session_for`, `_resume`).

        **A demo** (`demo`; demo mode §3.1-§3.7) is refused with no gaze endpoint, the link's
        fourth, since no page could steer it, and is written where `_session_root` says. **In
        direct view on a rig whose housings are unmeasured it takes the stand-ins**
        (`geometry.stand_in_housings`, §3.6), which its record and its drawing say; a session
        that is not a demo never does, and `Rig.direct` refuses it. Its spec carries what it is
        (`taskd.Demo`), and its worlds are the mouse's, made for each run (`_demo_worlds`).

        **The animal is held to `_folder_name` before any path is built** (XC-026): an
        open has already checked it (`_session_for`), and a resume's comes from a record
        -- `config.json`'s subject, which `wlx run --subject` took as any text before XC-161 and a
        hand-edited record can still make anything -- so a
        `../outside` or an absolute path never makes a `bounds.py` outside `--subjects`
        the code that runs, as `_close_stranded` refuses one.

        **Its frame period is the display's** (build E's Task 7; design §5.6): `self.display.mode()`,
        asked here, before anything else is read, so a display that is not there refuses the open
        (and a resume) with "the display process is not running: ..." and nothing written (the
        plan's Call 7); the mode against the rig file's joins the setup's warnings
        (`warnlist.of_display`), asked with the first run's. A display that draws is given the
        session's `display.Setup` (`display.setup_for`): the field's viewports, the calibration, the
        rig file's patches, **drawn at the pixels the display reports** (the PI's decision of
        2026-11-24, "Draw at the display's"): at another resolution than the rig file's, every size
        stays the same in degrees and the patches the same on the panel, and the warning says so."""
        try:
            mode = self.display.mode()
        except (_display.Unwired, _shm.RegionRefused, _shm.Unsupported) as down:
            raise ValueError(f"the display process is not running: {down}") from None
        if demo and self.link.gaze_endpoint is None:
            raise ValueError(
                "this rig service has no gaze endpoint, --link's fourth, so no page could steer a "
                "demo"
            )
        root = self._session_root(demo)
        if not _folder_name(animal):
            raise ValueError(
                f"an animal is one folder name -- letters, digits, '_', '.' and '-', "
                f"starting with a letter or digit -- and {animal!r} is not one"
            )
        folder = self.subjects / animal
        bounds_path = folder / "bounds.py"
        if not bounds_path.is_file():
            raise ValueError(f"there is no animal {animal!r}: {bounds_path} does not exist")
        bounds = _load_bounds(bounds_path)
        if bounds.subject != animal:
            raise ValueError(
                f"{bounds_path} holds {bounds.subject!r}'s bounded config, and this folder "
                f"is {animal!r}'s; ceilings belong to an animal"
            )
        settings_path, setup = None, []
        rig, stand_in = self.rig, False
        if view == "direct":
            if demo and not rig.housings:
                rig, stand_in = dataclasses.replace(
                    rig, housings=stand_in_housings(rig.panel_width_cm)), True
            geometry = rig.direct()
        else:
            # The animal's settings, or the nominal half-IPD with none; another animal's, or a
            # half-IPD outside the drawn optics, as given: each a warning its runs' pre-flights
            # list (the PI, 2026-10-11, XC-352's C6, C7 and C8; each refused here until then).
            found = folder / "settings.py"
            settings = _load_subject_settings(found) if found.is_file() else None
            settings_path = found if settings is not None else None
            half = NOMINAL_HALF_IPD_CM if settings is None else settings.half_ipd_cm
            setup = warnlist.of_setup(self.rig, animal, half, settings, found)
            geometry = self.rig.stereoscope(half)
        setup += warnlist.of_display(mode, self.rig, demo=demo)
        display_setup = None
        if self.display.wants_screens:
            display_setup = _display.setup_for(rig, geometry, self.calibration, mode)
        # **The animal's names** (the rig readings design §4; the PI, 2026-11-21): the Nickname
        # beside its bounds.py, read once here, an open's and a resume's alike, and never a reason
        # to refuse; a folder that gives no animal ID, two that give one, and a Nickname file not
        # used, each a warning its first run's pre-flight asks. Never for a demo or the test
        # monkey, `testmonk`, which is no animal of wl.works'.
        nickname = _names.read_nickname(folder)
        if not demo and animal != TEST_MONKEY:
            try:
                others = self._animals()
            except OSError:
                # A `--subjects` that will not list is no reason to refuse an open it can build.
                others = None
            setup = [*setup, *warnlist.of_animal(animal, others, nickname)]
        record = Demo(stand_in_housings=stand_in) if demo else None
        routed = _Routed(self.link, self)
        session = Session(
            SessionSpec(
                task="",
                allocation=self.allocation_path,
                root=root,
                session_id=session_id,
                subject=animal,
                trials=0,
                frame_period=mode.frame_period,
                seed=0,
                values={},
                bounds=bounds,
                already_delivered_today=delivered_today,
                deployment=Deployment(deployment),
                geometry=geometry,
                session_kind=session_kind,
                calibration=self.calibration,
                bounds_config=str(bounds_path),
                rig_config=self.rig_path,
                subject_settings="" if settings_path is None else str(settings_path),
                setup_warnings=tuple(setup),
                demo=record,
                # The setup's viewports, for the setting drawings' description alone (the setting
                # drawings plan's Task 6): the stand-ins' rig draws the same panel.
                viewports=_viewports(rig, geometry),
                nickname=nickname.text,
                # What the session is handed to the data pipeline with (XC-356), written as it
                # opens; a resume's, `None`, writes nothing: `config.json` stays as it was.
                expected_systems=systems,
                rig_name=self.rig.name,
            ),
            card=card(),
            pump=pump(),
            link=routed,
            trial_stream=self.trial_stream,
            service=True,
            wall_clock=self.wall_clock,
            run_world=None if record is None else self._demo_worlds(
                routed, rig, geometry, session_id, record, mode.frame_period),
            display=self.display,
            display_setup=display_setup,
        )
        if record is None and self.eye_source is not None:
            session.run_world = self._live_worlds(session, self.eye_source)
            if hasattr(self.eye_source.source, "doubted"):
                session.eye_doubts = lambda source=self.eye_source.source: source.doubted
        return session, bounds

    @staticmethod
    def _live_worlds(session: Session, source: "_eye.Newest") -> Callable[[RunSpec], Callable]:
        """**A rig session's worlds on a live gaze source** (`--eye-source`; the eye-calibration
        block's Task 9), made for each run (`Session.run_world`): a trial that asks about gaze is
        `gaze.Tracked`, the rig's gaze world, whose source is `source` (`eye.Newest`, which a frame
        reads without waiting) and which is given the map in force and the eyes in use as a
        simulated session's is; any other trial is the hazard `Subject`, as in `simulate.agent`.
        The worlds carry the source's `facts`, which makes the session one with gaze."""
        from wl_xcon import gaze, simulate

        spec = session.spec

        def run_world(run: RunSpec):
            subject = simulate.Subject(seed=run.seed, hazards=spec.hazards,
                                       engagement=spec.engagement, lapse=spec.lapse)

            def make(trial, values: dict, index: int, *, mapping=None, eyes=None):
                if simulate.gazes(trial):
                    return gaze.Tracked(gaze.Tracker(), mapping, trial, spec.frame_period, values,
                                        source=source, eyes=eyes)
                subject.new_trial()
                simulate.prepare(subject, trial, spec.frame_period, values)
                return subject

            make.facts = source.facts
            return make

        return run_world

    def _open_demo_kiosk(self, command: _link.OpenSession) -> None:
        """**A demo kiosk opened** (`wlx demo --kiosk`; the kiosk plan's Task 13): on a demo service
        given a demo kiosk's mouse (`pointer_source`), its keys and its panel, a kiosk session on
        the simulators -- the card and the pump this service is refused anything but -- in the
        demo's own folder, **numbered by the demo itself, never by a box** (`command.session_id`,
        `demo-YYYYMMDD-HHMMSS` as `wlx demo` names it, or `YYYY-MM-DD_00` as `--session-id` gives one
        for the data pipeline, `_demo_number`; the sync box client's design §4: "a demo never asks
        the box"), and its group and settings the open's block. Its lanes are its
        animals' demo subjects (`demo_kiosk_animals`), each playing the mouse (`_lane_session`).

        **Refused, with nothing written**, as `_open` refuses a kiosk: while a session or a kiosk is
        open, on a service with no demo kiosk's mouse, on another deployment than `cage_side`, with
        a number that is not a demo's or is taken, with a group or settings that cannot be, and
        with its warnings not accepted. **Said as it opens**, on its feed: that its touches strobe
        nothing while no allocation numbers `RESPONSE_TOUCH` (`DEMO_UNSTROBED`)."""
        refused = None
        if self.session is not None or self.kiosk is not None:
            refused = "a session or a kiosk is open here; end it before another opens"
        elif self.pointer_source is None or self.identity is None or self.panel is None:
            refused = ("this demo service serves no kiosk: `wlx demo --kiosk` starts one, its "
                       "animals named as it starts")
        elif command.deployment != Deployment.CAGE_SIDE.value:
            refused = (f"a kiosk session is cage_side, and this open's deployment is "
                       f"{command.deployment!r}")
        elif not demo_numbered(command.session_id):
            refused = (f"a demo kiosk is numbered by the demo, demo-YYYYMMDD-HHMMSS, or "
                       f"YYYY-MM-DD_00 for the data pipeline, a number no box gives, never by a box, "
                       f"and {_printable(repr(command.session_id))} is not such a number")
        elif (self.root / command.session_id).exists():
            refused = f"a session {command.session_id} is already in this demo's folder"
        if refused is None:
            block = command.kiosk
            try:
                group = _identity.Group(block.cage, block.group, frozenset(block.enrolled),
                                        frozenset(block.roster))
                settings = _kiosk.Settings(threshold=block.threshold, grace_s=block.grace_s,
                                           frames=block.frames, frame_bytes=block.frame_bytes,
                                           manual_doses=block.manual_doses,
                                           finger_mm=block.finger_mm,
                                           pump_retry_s=block.pump_retry_s)
            except ValueError as wrong:
                refused = _sentence_or(wrong, "the kiosk's group or settings cannot be")
        if refused is None:
            offered = [entry for entry in self.open_warnings(Deployment.CAGE_SIDE)
                       if command.session_kind in entry.accepted_in]
            unaccepted = warnlist.owed(offered, set(command.accepted))
            if unaccepted:
                refused = (f"a session opens once its warnings are accepted, and these are not, "
                           f"as they read now: {warnlist.sentence(unaccepted)}")
        if refused is not None:
            self._refuse("open", command.by, f"{refused}. Nothing was recorded")
            return
        apparatus = self._built("open", command.by, lambda: (self._card(), self._pump()))
        if apparatus is None:
            return
        card, pump = apparatus
        kiosk = _kiosk.Kiosk(command.session_id, self.root, self.subjects, group, settings,
                             self.identity, self.panel, card, pump, self.display, self.sync_box,
                             wall=self.wall_now)
        try:
            kiosk.open(command.by, session_kind=command.session_kind,
                       accepted=tuple((entry.code, entry.detail) for entry in offered), demo=True)
        except OSError as unwritten:
            self._refuse("open", command.by, (
                f"demo kiosk {command.session_id}'s folder could not be made or its open written "
                f"({_said(unwritten)})"))
            return
        self.question = None
        self.kiosk = kiosk
        if "RESPONSE_TOUCH" not in self.allocation.task_events.values():
            self.controls.append(_link.Control(kind="warning", by=None, at=self.wall_now(),
                                               said=DEMO_UNSTROBED))

    def _lane_parts(self) -> _kiosk.LaneParts:
        """**What the open kiosk opens its lanes with** (`kiosk.LaneParts`; the kiosk plan's Task
        8): this service's tasks folder, its build of a lane's session (`_lane_session`), its
        pre-flight, as a console's start takes it (`_preflight`), its idle feed for a warning, its
        seeds, and the code its allocation gives `MANUAL_REWARD`, or `None` when it gives none
        (looked up, never invented: `codes.Allocation.code_for`; XC-644)."""
        try:
            manual_code = self.allocation.code_for("MANUAL_REWARD")
        except KeyError:
            manual_code = None
        return _kiosk.LaneParts(tasks=self.tasks, session=self._lane_session,
                                preflight=self._preflight, warn=self._kiosk_warning,
                                seed=self._seed, manual_code=manual_code)

    def _assignment_command(self, command) -> None:
        """**An animal's standing assignment proposed or approved from the kiosk page** (XC-686; the
        kiosk plan's Task 18; the design §5.1): an edit of an animal with a lane open is the lane's,
        judged by it and applied from its next trial when it changes its settings alone
        (`kiosk.Kiosk.route`, `_edit`); any other edit is proposed (`assignment.propose`), for its
        next session. An approval is `assignment.approve`'s, acknowledging the items named. **Taken
        with or without a kiosk open**, since an animal with no approved assignment gets no lane;
        refused with the assignment's own sentence, nothing written, while a session of one animal
        is open, which the kiosk's assignments are not."""
        by, animal = command.by, command.animal
        if self.session is not None:
            self._refuse(command.KIND, by, (
                f"a session of one animal is open ({self.session.spec.session_id}), and a kiosk's "
                f"assignments are changed only beside a kiosk or with nothing open; nothing was "
                f"written"))
            return
        kiosk = self.kiosk
        # **Through the lane only while it may still run** (the Task 18 review, I2): an edit for an
        # animal whose lane was stopped for the session is proposed for its next session, as an
        # animal with no lane's is, never refused by a lane that runs no more.
        lane = None if kiosk is None else kiosk.lanes.get(animal)
        if (isinstance(command, _link.EditAssignment) and lane is not None
                and lane.state != _kiosk.STOPPED and kiosk.held is None):
            try:
                kiosk.route(_link.ToLane(animal=animal, command=command))
            except _link.CommandRefused as refused:
                self._refuse(command.KIND, by, refused.why)
            kiosk.page_changed()
            return
        try:
            if isinstance(command, _link.EditAssignment):
                _assignment.propose(self.subjects, animal, command.fields, by, clock=self.wall_now)
            else:
                _assignment.approve(self.subjects, animal, command.acknowledged, by,
                                    clock=self.wall_now)
        except (_assignment.Refused, _assignment.Torn, OSError) as why:
            # In plain words for staff: the kiosk page shows it (the Task 18 re-review, R2).
            self._refuse(command.KIND, by, f"{animal}'s assignment is not changed: "
                                           f"{_kiosk._cause(why)}; "
                                           f"nothing was written")
        if kiosk is not None:
            kiosk.page_changed()

    def _staff_command(self, command) -> None:
        """**A staff member's word on who is at the kiosk** (D17; XC-686; the kiosk plan's Task 18):
        enrollment turned on or off, an animal asserted, an assertion ended, each by the kiosk's
        identity (`identity.Asserted`), which the kiosk logs at its next boundary (`Kiosk._staff`).
        Refused, nothing done: with no kiosk open, a kiosk held after a restart, and an identity
        that takes no staff word."""
        kiosk, by = self.kiosk, command.by
        identity = None if kiosk is None else kiosk.identity
        if kiosk is None:
            self._refuse(command.KIND, by, f"{NO_KIOSK}; nothing was done")
            return
        if kiosk.held is not None:
            self._refuse(command.KIND, by, f"kiosk session {kiosk.session_id} is held, not "
                                           f"resumed: {kiosk.held}; nothing was done")
            return
        if not isinstance(identity, _identity.Asserted):
            self._refuse(command.KIND, by, (
                f"kiosk session {kiosk.session_id}'s identity takes no staff word on who is at the "
                f"kiosk, so nothing was done"))
            return
        try:
            if isinstance(command, _link.Enroll):
                identity.enroll(command.on, by)
            elif isinstance(command, _link.AssertAnimal):
                if kiosk.group is None or not kiosk.group.may_work(command.animal):
                    raise _identity.Refused(
                        f"{command.animal} is not an animal this kiosk's group lets work")
                identity.assert_(command.animal, by)
            else:
                identity.end(by)
        except _identity.Refused as why:
            self._refuse(command.KIND, by, f"{why}; nothing was done")

    def _acknowledge_restart(self, command: _link.AcknowledgeRestart) -> None:
        """**A person acknowledges the open kiosk's restart** (the kiosk plan's Task 19; the field
        draft §1.4): a `restart_acknowledged` row (`kiosk.Kiosk.acknowledge_restart`), after which
        `/health` no longer publishes `restarted_at`. Refused, nothing written: with no kiosk open,
        with no restart waiting, and with a session log that cannot be written."""
        kiosk, by = self.kiosk, command.by
        if kiosk is None:
            self._refuse(command.KIND, by, "no kiosk session is open, so no restart waits to be "
                                           "acknowledged; nothing was done")
            return
        try:
            kiosk.acknowledge_restart(by)
        except ValueError as why:
            self._refuse(command.KIND, by, f"{why}; nothing was done")
        except OSError as unwritten:
            self._refuse(command.KIND, by, (
                f"kiosk session {kiosk.session_id}'s session log could not be written "
                f"({_kiosk._cause(unwritten)}), so its restart is not acknowledged"))

    def _kiosk_warning(self, sentence: str, kind: str = "warning") -> None:
        """A warning on the idle feed, or a note: a kiosk's, as its open's are, or a session's that
        could not be handed to the data pipeline (`_hand_over`)."""
        self.controls.append(_link.Control(kind=kind, by=None, at=self.wall_now(),
                                           said=_link.cut(sentence, _link.NOTE_LIMIT)))
        del self.controls[: -_link.CONTROL_HISTORY]

    def _lane_session(self, kiosk: _kiosk.Kiosk, animal: str, bounds: Bounds, bounds_path: Path,
                      assigned: dict) -> Session:
        """**`animal`'s lane of `kiosk`, built and not opened** (the kiosk plan's Call 1 and Task 8):
        a `taskd.Session` whose `SessionSpec.lane` is the animal, under `bounds` as loaded from
        `bounds_path`, cage-side -- its `Welfare` refusing an `out_of_cage` ceiling -- in the
        kiosk's session folder, its `config.json` holding the assignment as `assigned`; in direct
        view, at the display's frame period, as `_build` builds a rig's; on the kiosk's pump, its
        word log over the shared card, its clock and its trial counter, and an `Inbox` of its own
        for a link. No departure, and no daily figure from wl.works (`None`: a cage-side lane's
        shortfall is unknown, XC-438). **Its trials on no trial stream** (`KIOSK_UNSTREAMED`)."""
        try:
            mode = self.display.mode()
        except (_display.Unwired, _shm.RegionRefused, _shm.Unsupported) as down:
            raise ValueError(f"the display process is not running: {down}") from None
        geometry = self.rig.direct()
        display_setup = None
        if self.display.wants_screens:
            display_setup = _display.setup_for(self.rig, geometry, self.calibration, mode)
        session = Session(
            SessionSpec(
                task="", allocation=self.allocation_path, root=self.root,
                session_id=kiosk.session_id, subject=animal, trials=0,
                frame_period=mode.frame_period, seed=0, values={}, bounds=bounds,
                already_delivered_today=None, deployment=Deployment.CAGE_SIDE,
                geometry=geometry, session_kind=kiosk.session_kind,
                calibration=self.calibration, bounds_config=str(bounds_path),
                rig_config=self.rig_path,
                setup_warnings=tuple(warnlist.of_display(mode, self.rig, demo=False)),
                lane=animal, assignment=assigned,
                # What its manifest says (XC-678): the kiosk's systems, the rig's name, and the
                # kiosk's open as its start.
                expected_systems=self._kiosk_systems(), rig_name=self.rig.name,
                kiosk_opened_at=kiosk.opened_at,
            ),
            pump=kiosk.pump, link=_kiosk.Inbox(), service=True, display=self.display,
            display_setup=display_setup, words=kiosk.words(mode.frame_period),
            anchored=kiosk.anchored, next_index=kiosk.next_index,
            # **Never this service's trial stream** (`KIOSK_UNSTREAMED`): its envelope names no
            # animal, so one animal's trials would be read as another's.
            trial_stream=trialstream.Off(),
        )
        # **The dot a finger rests on, judged again at each change of a value mid-run** (the Task
        # 13b review's M2): against the kiosk's finger width as it is when the change comes, a
        # warning as any layout warning is, never a refusal (`Session._laid_out`); a check that
        # cannot finish says so in a warning of its own and lets the change through
        # (`finger_judged`; the Task 13b re-review's R1).
        distance_cm = geometry.viewing_distance_cm
        session.layout_also = lambda task, values: _preflight.finger_judged(
            task, values, distance_cm, kiosk.settings.finger_mm)
        if self.pointer_source is not None:
            # **A demo kiosk's lane plays the page's mouse** (the kiosk plan's Task 13): its touch
            # world over the mouse as the panel; a real kiosk's lane has none yet (XC-640).
            session.world = self._demo_lane_worlds(kiosk, session, geometry, mode.frame_period)
        return session

    def _demo_lane_worlds(self, kiosk: _kiosk.Kiosk, session: Session, geometry,
                          frame_period: float) -> pointer.KioskWorlds:
        """**A demo kiosk lane's worlds** (`pointer.KioskWorlds`; the kiosk plan's Task 13): the
        touch world over the mouse as the panel (`self.panel`), each trial's windows at its values;
        paced on this service's wall clock (`pace_clock`, `pace_sleep`), as a demo run is; its
        screen drawn with the rig, the field and the calibration and published through the link,
        as a demo's is (`_demo_worlds`); a decided touch strobing `RESPONSE_TOUCH` on the lane's
        card if the allocation numbers it, else nothing (`DEMO_UNSTROBED`)."""
        from wl_xcon import touch as _touch

        try:
            strobe = _touch.response_touch(session.card, self.allocation)
        except _touch.NotAllocated:
            def strobe() -> None:
                return None
        view = pointer.viewport.viewports(self.rig, geometry)[0]
        pace = pointer.Pace(frame_period, clock=self._pace_clock, sleep=self._pace_sleep)
        drawing = pointer.Drawing(self.rig, geometry, self.calibration,
                                  session_id=kiosk.session_id, stand_in=self.stand_in_housings)
        return pointer.KioskWorlds(self.pointer_source, self.panel, view, pace=pace,
                                   strobe=strobe, drawing=drawing, publish=self.link.publish)

    def _demo_worlds(self, routed: _Routed, rig: Rig, geometry, session_id: str,
                     record: Demo, frame_period: float) -> Callable[[RunSpec], Callable]:
        """**A demo session's worlds, made for each run** (`Session.run_world`; demo mode
        §3.3-§3.5, §3.9): `pointer.worlds` over the mouse, `pointer.Source` reading the page's
        pointer reports through the session's link (`routed.gaze_into`), its noise the record's
        drawn from the run's own seed (§14 item 16); a `pointer.Pace` at the session's frame
        period (`frame_period`, its display's) on this service's wall clock (`pace_clock`, `pace_sleep`); and a `pointer.Drawing`
        of the rig, the field (stand-ins and all) and the calibration, published through the
        session's link, as its frames are."""

        def run_world(run: RunSpec):
            source = pointer.Source(routed.gaze_into, seed=run.seed, noise_deg=record.noise_deg)
            pace = pointer.Pace(frame_period, clock=self._pace_clock, sleep=self._pace_sleep)
            drawing = pointer.Drawing(rig, geometry, self.calibration, session_id=session_id,
                                      stand_in=record.stand_in_housings)
            return pointer.worlds(source, pace=pace, drawing=drawing, publish=routed.publish)

        return run_world

    def _built(self, kind: str, by: Actor, build: Callable[[], _Built]) -> _Built | None:
        """What `build` returns -- a session built and not opened, for an open or a
        resume -- or `None`, refused under `kind`, saying why: a `SystemExit`,
        `ValueError`, `TypeError` or `Exceeded` with its own sentence, and anything else
        named, since the animal's files are code and a broken one is never the
        service's end. **The one handler `_open` and `_resume` share** (review fix
        round 1 of XC-026 Task 4), so the two cannot drift. Either one whose own `str()`
        raises is said by its type (`_sentence_or`, `_said`; XC-291), so saying it does not
        stop `wlx taskd`, within `_said`'s limits."""
        failing = "the session could not be built"
        try:
            return build()
        except (SystemExit, ValueError, TypeError, Exceeded) as refused:
            self._refuse(kind, by, _sentence_or(refused, failing))
        except Exception as broken:  # noqa: BLE001 -- the animal's files are code
            self._refuse(kind, by, f"{failing}: {_said(broken)}")
        return None

    def _open(self, command: _link.OpenSession) -> None:
        """**Welfare-critical.** Open a session (P4d-2b spec §6.2): **none while one is
        open, and none for any animal while one is stranded** (§6.1); an answer taken
        only for the question posed (`_unasked`); then the departure through `marks`,
        the terminal's own rules; and **nothing written until it is accepted**, so a
        refused or unanswered departure leaves no folder and its id free (the b3a-1
        plan, decision 11). A far departure with no answer puts the question on the idle
        frame, with a refusal row saying what to send.

        **And its warnings** (engine build B): those the session's kind accepts, accepted on
        the form by their sentences, or the open is refused before anything is marked; since
        XC-352's E1 and E2 (the PI, 2026-10-11) a calibration that will not load, or is dated after
        today, is one of them, accepted in every kind. If the
        warnings cannot be listed, the open goes ahead with none offered, says so on the
        session's feed, and no run starts until they can be (call 31). Each accepted one is
        written once the service holds the session.

        **And a real session's number from the sync box** (XC-460; the sync box client's design §7,
        its welfare items 1 to 4, approved by the PI on 2026-12-03): the box is asked (`_sync_open`)
        only after every refusal above and the departure's decision, a far departure asked and
        answered, and before the departure is marked, the first thing written; a box that gives no
        usable number refuses the open with nothing written; a departure refused after the box gave
        a number is refused as before, and the box told to close that number (`_sync_release`); a
        typed number is refused (`_session_for`), so a far departure's question is bound to the
        animal, deployment and setup it was asked for and no longer to a number. A demo keeps its
        own number and never asks the box.

        **And a kiosk session, one number** (the kiosk plan's Task 7; the design §5.2 and §5.9, item
        1, approved by the PI on 2026-12-06): an open carrying a kiosk block is the whole kiosk's.
        "One open session" and "none while one is stranded" hold for it as a whole: refused while a
        session or a kiosk is open, or an animal is stranded, and while it is open every other open
        is refused. Then refused, before the box is asked and with nothing written, as a demo (the
        demo-mode kiosk is its own path), with a typed number, on another deployment than
        `cage_side`, while the allocation gives no code to a framework event a kiosk strobes
        (`KIOSK_CODES`, naming the ask), on a service with no camera or no touch panel (a rig's),
        with a group or settings that cannot be, and with its warnings not accepted. Then its
        number is the box's, asked exactly as a rig open asks (`_sync_open`), and only then is
        `<sid>/kiosk/` made with `opened` its first row (`kiosk.Kiosk.open`); a folder that cannot
        be made refuses the open and the box is told to close the number (`_sync_release`). No
        departure is marked: none of a kiosk's animals leaves its cage."""
        if self.session is not None:
            self._refuse(
                "open",
                command.by,
                f"a session is open for {self.session.spec.subject!r} "
                f"({self.session.spec.session_id}); end it, with its animal's return, "
                f"before another opens",
            )
            return
        if self.kiosk is not None:
            self._refuse(
                "open", command.by,
                f"a kiosk session is open ({self.kiosk.session_id}); end it before another opens",
            )
            return
        if self.stranded:
            names = "; ".join(
                f"{found.subject or 'an unreadable record'} in session {found.session_id}"
                for found in self.stranded
            )
            self._refuse(
                "open",
                command.by,
                f"no session opens while an animal's return is not recorded: {names}. "
                f"Resume it, or record its return with End session, naming its session",
            )
            return
        if command.kiosk is not None:
            block = command.kiosk
            refused = None
            missing = [name for name in KIOSK_CODES
                       if name not in self.allocation.task_events.values()]
            lacking = [name for name, given in (("camera", self.identity),
                                                ("touch panel", self.panel)) if given is None]
            if command.demo:
                refused = ("a demo kiosk opens through wlx demo --kiosk (the kiosk plan's Task 13), "
                           "never as a kiosk open here")
            elif command.session_id != "":
                refused = TYPED_NUMBER
            elif command.deployment != Deployment.CAGE_SIDE.value:
                refused = (f"a kiosk session is cage_side, and this open's deployment is "
                           f"{command.deployment!r}")
            elif missing:
                asks = "; ".join(f"{name}'s is asked: {UNNUMBERED.get(name, 'of wl-xtasks')}"
                                 for name in missing)
                refused = (f"a kiosk session strobes {', '.join(missing)}, and the allocation "
                           f"{self.allocation_path or '(none given, so the provisional one)'} "
                           f"gives it no code; {asks}")
            elif lacking:
                refused = (f"this service has no {' and no '.join(lacking)}, so it serves no "
                           f"kiosk: a kiosk session opens on the kiosk's own computer")
            if refused is None:
                try:
                    group = _identity.Group(block.cage, block.group, frozenset(block.enrolled),
                                            frozenset(block.roster))
                    settings = _kiosk.Settings(threshold=block.threshold, grace_s=block.grace_s,
                                               frames=block.frames, frame_bytes=block.frame_bytes,
                                               manual_doses=block.manual_doses,
                                               finger_mm=block.finger_mm,
                                               pump_retry_s=block.pump_retry_s)
                except ValueError as wrong:
                    refused = _sentence_or(wrong, "the kiosk's group or settings cannot be")
            unlisted = None
            if refused is None:
                try:
                    listed = self.open_warnings(Deployment.CAGE_SIDE)
                except Exception as broken:  # noqa: BLE001 -- as a rig open's (call 31)
                    listed, unlisted = [], _fault(broken)
                offered = [entry for entry in listed if command.session_kind in entry.accepted_in]
                unaccepted = warnlist.owed(offered, set(command.accepted))
                if unaccepted:
                    refused = (f"a session opens once its warnings are accepted, and these are "
                               f"not, as they read now: {warnlist.sentence(unaccepted)}")
            if refused is not None:
                self._refuse("open", command.by, f"{refused}. Nothing was recorded")
                return
            # **The card and the pump are built before the box is asked** (the Task 7 review's
            # Important finding; item 1's order): a factory that raises refuses the open through
            # the handler a rig open's build uses (`_built`), with no number asked and nothing
            # written.
            apparatus = self._built("open", command.by, lambda: (self._card(), self._pump()))
            if apparatus is None:
                return
            card, pump = apparatus
            opened = self._sync_open(command.by)
            if opened is None:
                return
            number = opened[0].session_id
            kiosk = _kiosk.Kiosk(number, self.root, self.subjects, group, settings, self.identity,
                                 self.panel, card, pump, self.display, self.sync_box,
                                 wall=self.wall_now)
            try:
                kiosk.open(command.by, session_kind=command.session_kind,
                           accepted=tuple((entry.code, entry.detail) for entry in offered))
            except OSError as unwritten:
                self._refuse("open", command.by, (
                    f"kiosk session {number}'s folder could not be made or its open written "
                    f"({_said(unwritten)}); the box is told to close the number"))
                self._sync_release(number, command.by)
                return
            self.question = None
            self.kiosk = kiosk
            said = [] if unlisted is None else [
                f"the warnings an open asks to accept could not be listed ({unlisted}); the kiosk "
                f"opened with none accepted"]
            if opened[0].closed is not None:
                said.append(_missed_close(self.sync_box, opened[0].closed))
            try:
                self._sync_row(kiosk.directory, opened[1])
            except OSError as unwritten:
                said.append(f"the exchange with {_box_named(self.sync_box)} at kiosk session "
                            f"{number}'s open was not written to its {SYNC_ROWS} "
                            f"({_said(unwritten)}). The kiosk is open")
            for sentence in said:
                self.controls.append(_link.Control(kind="warning", by=None, at=self.wall_now(),
                                                   said=sentence))
            return
        # **A demo is for the test monkey alone** (demo mode §8, change 1; the PI, 2026-11-07,
        # "Approve both and the design"): refused before anything is written.
        if command.demo and command.animal != TEST_MONKEY:
            self._refuse(
                "open",
                command.by,
                f"a demo is for the test monkey, {TEST_MONKEY}, alone: nothing simulated may enter "
                "another animal's records. Nothing was recorded",
            )
            return
        # What a departure's question is posed for, beside its session and instant (fix
        # round 1 of Task 7): the animal its warning names, the deployment and the setup.
        asked_about = (command.animal, command.deployment, command.view)
        if command.answer is not None:
            unasked = _unasked(
                self.question, "departure", command.session_id, command.departure,
                posed_for=self._posed_for, sent_for=asked_about,
            )
            if unasked is not None:
                self._refuse("open", command.by, unasked)
                return
        # **A demo on the simulated card and pump, whatever this service was built with** (demo
        # mode §8, change 2; the same approval), and on an unmeasured rig the stand-in field,
        # which `demo=True` gives it in `_build`.
        if command.demo:
            session = self._built("open", command.by, lambda: self._session_for(
                command, card=SimulatedCard, pump=SimulatedPump, demo=True))
        else:
            session = self._built("open", command.by, lambda: self._session_for(command))
        if session is None:
            return
        # **The warnings this open asks to accept** (engine spec §19.3: "Accepted once per
        # session, at open, recorded"): those the session's kind accepts, each by its code and
        # its sentence (the engine B plan, calls 7 and 25), refused before anything is marked
        # or written, as a refused departure is. One no kind accepts is not offered and never
        # refuses an open; since XC-352's E1 and E2 (2026-10-11) none is. This is the open's
        # only new refusal.
        try:
            listed, unlisted = self.open_warnings(Deployment(command.deployment)), None
        except Exception as broken:  # noqa: BLE001 -- the engine B plan, call 31
            # A fault listing them never refuses an open (call 31): nothing is offered, the
            # fault is said on the session's feed once it opens, and every run's pre-flight
            # fails on the same listing until it lists (`_preflight`). Said through `_fault`,
            # so one whose own `str()` raises is said by its type and the open still goes ahead.
            listed, unlisted = [], _fault(broken)
        offered = [entry for entry in listed if command.session_kind in entry.accepted_in]
        unaccepted = warnlist.owed(offered, set(command.accepted))
        if unaccepted:
            self._refuse(
                "open", command.by,
                f"a session opens once its warnings are accepted, and these are not, as they "
                f"read now: {warnlist.sentence(unaccepted)}. Nothing was recorded: send it "
                f"again accepting them",
            )
            return
        try:
            decision = _marks.page_departure(
                session,
                departure=command.departure,
                answer=command.answer,
                amend_to=command.amend_to,
                amend_reason=command.amend_reason,
                by=command.by,
            )
        except _marks.Owed as owed:
            self.question = _link.Question(
                mark="departure",
                session_id=command.session_id,
                at=owed.at,
                said=owed.warning,
                answers=owed.answers,
            )
            self._posed_for = asked_about
            self._refuse(
                "open",
                command.by,
                f"{owed.warning}. Nothing was recorded: send it again answering "
                f"confirm, or amend with the corrected time, a reason and your name",
            )
            return
        except (argparse.ArgumentTypeError, Exceeded) as refused:
            self._refuse("open", command.by, str(refused))
            return
        # **The box's number, asked last** (the sync box client's design §7, items 1 and 2): every
        # refusal above has passed and the departure is decided, and nothing is written yet. A box
        # that gives no usable number refuses the open, saying why, with nothing written.
        opened = None
        if not command.demo:
            opened = self._sync_open(command.by)
            if opened is None:
                return
            session.spec.session_id = opened[0].session_id
        try:
            _marks.depart(session, decision)
        except (argparse.ArgumentTypeError, Exceeded) as refused:
            self._refuse("open", command.by, str(refused))
            if opened is not None:
                # Item 3: refused as before, and the box told to close the number it gave.
                self._sync_release(opened[0].session_id, command.by)
            return
        # Marked: whatever was asked is answered, or moot now a session is open.
        self.question = None
        _marks.record_departure(session, decision)
        session.open(how="wlx taskd")
        if session.spec.deployment is Deployment.RIG_FIXED:
            session.head_fixed(session.wall_now())
        session.offered_tasks = self._tasks()
        self.session = session
        if unlisted is not None:
            self._refuse(
                "open", command.by,
                f"the warnings an open asks to accept could not be listed ({unlisted}); the "
                f"session opened with none accepted, and no run starts until they can be listed",
            )
        # Written once the service holds the session (the engine B plan, call 22). A fault
        # here is not caught, as `record_departure`, `open` and `head_fixed` above are not: it
        # reaches `wlx taskd`'s fault handler, which records a held session's return as not
        # recorded and its end, so the next start finds it stranded.
        session.accept(offered, by=command.by, how="open", run=None)
        if opened is not None:
            # A session the box closed to open this one (the design §3): its close was missed.
            if opened[0].closed is not None:
                session.say("warning", None, _missed_close(self.sync_box, opened[0].closed))
            # The exchange, the session's own row, written once the service holds it (§6). The
            # row is informational: one that cannot be written is a warning, as at a close or a
            # resume, never a fault (XC-592, the PI's welfare approval of 2026-12-03).
            try:
                self._sync_row(session.directory, opened[1])
            except OSError as unwritten:
                session.say("warning", None, (
                    f"the exchange with {_box_named(self.sync_box)} at session "
                    f"{session.spec.session_id}'s open was not written to its {SYNC_ROWS} "
                    f"({_said(unwritten)}). The session is open"))

    def _sync_open(self, by: Actor) -> tuple[syncbox.Opened, dict] | None:
        """**A real open's number, from the sync box** (XC-460; the sync box client's design §3):
        `None` once the open is refused, saying why, nothing written; otherwise the box's answer
        and its `sync_box.jsonl` row, which `_open` writes once it holds the session. Only `_open`
        asks, and only after its refusals, so never while a session is open or stranded here: the
        box would close that session for this one (§1).

        The request is the one an earlier open left (`_sync_request`), so a box that did open gives
        that session back, or a new one; **kept until an open succeeds**, whatever refuses it (the
        ruling of 2026-12-03 on the whole-build review's I2): a refusal says nothing of an earlier
        request's outcome, so a lost open, then a box unreachable, then an open still get the
        lost open's session, and resending a request the box never acted on is harmless. **The number is checked whatever the
        box** (the plan's Global Constraints): `syncbox.usable` (`YYYY-MM-DD_NN`, ASCII digits, a
        real day, index 01 to 99), one folder name (`_folder_name`), and free in every folder this
        service writes a session in; a used one is refused and the box told to close it (*my call*,
        §3), a malformed one refused alone, since no box would take it back."""
        box = self.sync_box
        request = self._sync_request or uuid.uuid4().hex
        self._sync_request = request
        at = self.wall_now()
        try:
            opened = box.open(request)
        except syncbox.Refused as refused:
            # Kept, whatever the refusal: it says nothing of an earlier request's outcome (the
            # ruling of 2026-12-03 on the whole-build review's I2).
            then = ("name the rig's box with wlx taskd --sync-box, then open again"
                    if isinstance(box, syncbox.Absent) else "open again once the box can answer")
            self._refuse("open", by, _not_opened(_printable(refused.sentence), then,
                                                 lost=refused.unknown))
            return None
        self._sync_request = None
        number = opened.session_id
        why = syncbox.usable(number)
        if why is None and not _folder_name(number):
            why = f"{number!r} is not one folder name"
        if why is not None:
            self._refuse("open", by, _not_opened(
                f"{_box_named(box)} gave no usable session number: {_printable(why)}",
                "check the box, whose numbers are YYYY-MM-DD_NN, then open again"))
            return None
        used = next((folder for folder in self._session_folders() if (folder / number).exists()),
                    None)
        if used is not None:
            self._refuse("open", by, _not_opened(
                f"{_box_named(box)} gave session number {number}, which is already used under "
                f"{used}, and every session has its own; the box is told to close it",
                "open again for the box's next number"))
            self._sync_release(number, by)
            return None
        row = {"at": at, "asked": "open", "address": box.address, "request_id": request,
               "answer": {"session_id": number, "opened_at": opened.opened_at,
                          "closed": opened.closed}}
        return opened, row

    def _sync_release(self, number: str, by: Actor | None) -> None:
        """**The box told to close `number`, which no session here will use** (the design §3): one
        already used here, or one whose departure was then refused (welfare item 3). A box that
        cannot be told is said on the feed, never a fault: its next open closes that session, and
        says so (`_missed_close`)."""
        try:
            self.sync_box.close(number)
        except syncbox.Refused as refused:
            self._refuse("open", by, (
                f"{_box_named(self.sync_box)} was not told to close the unused session number "
                f"{number}: {_printable(refused.sentence)}. Its next open closes it"))

    def _sync_row(self, directory: Path, row: dict) -> None:
        """**One exchange with the sync box**, a row of `directory`'s `sync_box.jsonl` (the design
        §6; the plan's call 4): `at`, `asked`, `address`, and where they apply `request_id`,
        `status`, `answer` and `said`. Informational: read by no code here. **Never the token**: no
        row is given it, and a box's words reach a row only through `syncbox`'s sentences, which
        strike it out."""
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / SYNC_ROWS).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")

    def _resume(self, command: _link.ResumeSession) -> None:
        """**Not on the welfare-critical list** (the PI, 2026-10-02: "None of them"), though
        it restores the out-of-cage clock and the fluid; it was reviewed with XC-026's
        welfare summary. A stranded session
        resumed (XC-026 spec §5): refused, saying why, while a session is open, for an id
        not stranded, when its record cannot give what a resume needs or names two
        animals, when its animal's bounds changed since it opened, or when the animal is
        past its out-of-cage limit on the recorded departure -- each **before anything is
        written** (plan ruling 6). Otherwise built as `_open` builds one (`_build`), from
        its record (`resume.read`), and resumed (`Session.resume`). Another session still
        stranded is no bar: each is resumed or ended on its own (spec §5; plan ruling 7).
        **A record it cannot carry is a refusal, never the service's end** (the
        controller's ruling on Task 4): what `stranded.restore` raises is said too, and
        what `Session.resume` refuses before it writes. **One refused for being past its
        limit is then marked not resumable**, with the refusal's sentence, so the page
        offers only *end* (spec §5; fix round 1 of Task 7); a stranded session marked
        not resumable, by this or by `stranded.find`, is refused with what it is marked.
        **One resumed on another calibration, or another half-IPD, than its `config.json`
        names is a warning asked at its first run**, naming both, never a refusal.

        **A demo is never resumed, only ended** (demo mode §8, Review Focus 7): one in this rig's
        demo folder, or any whose `config.json` carries `demo` (`Restoration.demo`), is refused
        and marked so (`DEMO_UNRESUMED`), as `Service` marks each as it finds it, so a crashed demo
        never comes back as a live session.

        **Then the sync box is read** (XC-460; the sync box client's design §3, `_sync_read`),
        after every refusal above and before `Session.resume` writes: the box naming another
        session refuses the resume, nothing written; the box holding none, or not answering, is a
        warning on the resumed session's feed, and the resume goes on (the PI, 2026-12-03: "Carry
        on, with a warning"). The exchange is a row of its `sync_box.jsonl` once it is resumed."""
        if self.session is not None:
            self._refuse(command.KIND, command.by,
                         f"a session is open ({self.session.spec.session_id}); a stranded "
                         f"session is resumed only while none is")
            return
        found = next((s for s in (*self.stranded, *self.stranded_demos)
                      if s.session_id == command.session_id), None)
        if found is None or found.left_at is None:
            self._refuse(command.KIND, command.by,
                         f"no stranded session {command.session_id!r} can be resumed"
                         + ("" if found is None else f": {found.why}"))
            return
        if not found.resumable:
            # What the banner says of it, so the page and the refusal agree: its record
            # cannot carry a resume (`stranded.find`), or its animal is past its limit
            # (below). Neither is taken back while this service runs.
            self._refuse(command.KIND, command.by, found.why)
            return
        directory = self.root / found.session_id / XCON_DIRNAME
        try:
            restoration = _resume_mod.read(directory, found.left_at)
        except _resume_mod.Unresumable as refused:
            # `_sentence`, not `_sentence_or`: `resume.read` raises an `Unresumable` carrying a
            # plain `str` it built itself, which says itself without raising.
            self._refuse(command.KIND, command.by, _sentence(refused))
            return
        if restoration.demo:
            # Marked as `Service` marks each stranded demo it finds, so its banner offers only end,
            # and a demo's (schema 24), so `/health` never names it.
            self.stranded[self.stranded.index(found)] = dataclasses.replace(
                found, resumable=False, why=DEMO_UNRESUMED, demo=True
            )
            self._refuse(command.KIND, command.by, DEMO_UNRESUMED)
            return
        if restoration.subject != found.subject:
            # `_build` loads bounds for `config.json`'s animal, and `stranded.restore`
            # holds them to the departure row's: one record, so one animal.
            self._refuse(command.KIND, command.by,
                         f"session {found.session_id}'s config.json names "
                         f"{restoration.subject!r} and its departure names {found.subject!r}; "
                         f"a record that disagrees with itself is not resumed, so end it instead")
            return
        built = self._built(command.KIND, command.by, lambda: self._build(
            session_id=found.session_id, animal=restoration.subject,
            deployment=restoration.deployment, view=restoration.view,
            session_kind=restoration.session_kind,
            delivered_today=restoration.already_today,
            card=self._card, pump=self._pump, demo=False,
        ))
        if built is None:
            return
        session, bounds = built
        now_bounds = bounds_record(bounds)
        # **A size a person added in this session whose row was written and whose `config.json`
        # was not** (the reward structure's item 10: the process killed between the two,
        # `taskd.Session._add_size`): not a change of limits but the size added, read from its row
        # by `_build`'s `_load_bounds`, so not counted as changed; `config.json` is repaired once
        # the session is resumed, below. An unreadable file is `_build`'s refusal already.
        try:
            unrecorded = _sizes.unrecorded(
                Path(session.spec.bounds_config).parent / _sizes.ADDED,
                restoration.bounds_at_open["ceilings"], found.left_at)
        except (_sizes.Unreadable, OSError):
            unrecorded = ()
        changed = sorted(
            name
            for kind in ("ceilings", "minima")
            for name in set(restoration.bounds_at_open[kind]) | set(now_bounds[kind])
            if restoration.bounds_at_open[kind].get(name) != now_bounds[kind].get(name)
            and not (kind == "ceilings" and name in unrecorded)
        )
        if changed:
            self._refuse(command.KIND, command.by,
                         f"{restoration.subject!r}'s bounds changed since session "
                         f"{found.session_id} opened ({', '.join(changed)}); a session's "
                         f"limits do not change across a restart, so end it instead")
            return
        try:
            # **Against the limit the session had** (the final review's I2): one it lowered
            # is the one `Session.resume` restores, so it is the one this check reads, set
            # through `Bounds.set` on a copy, which holds it under the file's maximum.
            limits = dataclasses.replace(bounds, ceilings=dict(bounds.ceilings))
            if OUT_OF_CAGE in restoration.bounded:
                limits.set(OUT_OF_CAGE, restoration.bounded[OUT_OF_CAGE], by=command.by)
            stop = _stranded.restore(found, limits, directory, self.wall_now).welfare.must_stop(
                self.wall_now()
            )
        except (Exceeded, TypeError, ValueError) as refused:
            # A start row's `out_of_cage` that is no number raises from `Bounds.set`,
            # as `Session.resume`'s own call below is caught: a refusal, never the end
            # of the service. Not coerced in `resume.read`: `float("0.05")` would accept
            # damage that is refused today. Through `_sentence_or` (XC-291's review, M3): the
            # bounds are the animal's `bounds.py`'s, whose own subclass can raise anything.
            self._refuse(command.KIND, command.by, _sentence_or(refused, _UNRESUMED))
            return
        if stop is not None:
            # **The page then asks for the return, and only end is offered** (spec §5;
            # fix round 1 of Task 7): the entry is marked so, with this sentence, and its
            # banner loses *resume session*. Past the limit only ever stays true, so the
            # mark is never wrong. Changed bounds stay a plain refusal: restoring the
            # animal's file makes the session resumable again.
            why = f"{stop}; record its return with End session instead"
            self.stranded[self.stranded.index(found)] = dataclasses.replace(
                found, resumable=False, why=why
            )
            self._refuse(command.KIND, command.by, why)
            return
        # **On another calibration than it opened on** (the warnings-over-refusals review's I2):
        # config.json names the one the session opened with, and this service may run another --
        # the default in the place of a record that no longer loads (XC-352's E1), or a new
        # record. A warning, never a refusal (the PI's rule of 2026-10-11), asked with the
        # resumed session's first run, naming both; each run's start row names the calibration
        # it ran against, and the `session resumed` row the one it now runs on.
        # It compares ids only, so a record measured again under the same id is not noticed (a
        # known limit of this warning).
        if restoration.calibration != session.spec.calibration.id:
            session.spec.setup_warnings += tuple(warnlist.of_changed_calibration(
                restoration.calibration, session.spec.calibration))
        # **On another half-IPD than it opened on** (Task 7's review, I1): its settings file may
        # have been removed, added or changed while `wlx taskd` was down, and `_build` reads the
        # file as it is now. The same warning, asked with its first run. A record with no
        # half-IPD (direct view) has nothing to compare, so adds none; one written before XC-352's
        # C6 has the half-IPD and no nominal flag, and `resume.read` reads it as opened from a file.
        geometry = session.spec.geometry
        if (geometry.view == "stereoscope" and restoration.half_ipd_cm is not None
                and restoration.half_ipd_nominal is not None):
            now_nominal = not session.spec.subject_settings
            if (restoration.half_ipd_cm != geometry.half_ipd_cm
                    or restoration.half_ipd_nominal != now_nominal):
                session.spec.setup_warnings += tuple(warnlist.of_changed_setup(
                    restoration.half_ipd_cm, restoration.half_ipd_nominal,
                    geometry.half_ipd_cm, now_nominal))
        # **The host clock's warning is not added here** (the lab-time spec §4): every run's
        # pre-flight lists `open_warnings`, which holds it, so the first run asks it as it reads
        # then; added here too, that run would ask it twice ("host clock ×2"). A session resumed
        # waiting for its return runs nothing, so it is never asked.
        read = self._sync_read(command, found.session_id)
        if read is None:
            return
        try:
            session.resume(restoration, by=command.by, how="wlx taskd")
        except (Exceeded, TypeError, ValueError) as refused:
            # Its welfare rules refuse a value from the record -- a reward size over its
            # maximum, a negative fluid, a size that is no number -- before its first
            # write (review fix round 1, Important 1). Through `_sentence_or`, as above.
            self._refuse(command.KIND, command.by, _sentence_or(refused, _UNRESUMED))
            return
        if unrecorded:
            # Repaired only once resumed, so a refused resume writes nothing. Not written, the
            # record stays as it was, and the next resume takes the size from its row again.
            try:
                record_added_sizes(directory, {name: bounds.ceilings[name] for name in unrecorded})
            except (OSError, ValueError, KeyError, TypeError):
                pass
        session.offered_tasks = self._tasks()
        self.session = session
        # A return asked about it while it was stranded is moot now, as `_close_stranded`
        # leaves it (the final review's I4); another stranded session's question stays.
        if self.question is not None and self.question.session_id == found.session_id:
            self.question = None
        self.stranded.remove(found)
        self._sync_resumed(session, *read)

    def _sync_read(self, command: _link.ResumeSession,
                   number: str) -> tuple[dict, str | None] | None:
        """**Which session the sync box holds, read before a resume writes** (XC-460; the sync box
        client's design §3): `None` once the resume is refused, saying why, nothing written;
        otherwise the exchange's `sync_box.jsonl` row and the warning its session's feed is given,
        or `None` for none. Asked by `_resume` only after every refusal it has, so a resume refused
        by the rig never reaches the box, and never while a session is open here. A read only: a
        resume never opens or closes a session on the box.

        - **The box names this session**: it goes on recording into the session's folder, so the
          resume carries on, with no warning.
        - **The box names another**: refused, saying which (*my call*, the design's table): resumed,
          this visit's records from the box would land in another visit's folder. A plain refusal,
          never a mark, so the session stays stranded and End session is still offered; a box that
          later names none, or this one, lets it resume.
        - **The box holds none, cannot be asked, or none is named**: the resume carries on with a
          warning that the box cannot confirm it (the PI, 2026-12-03: "Carry on, with a warning").
          The number is already the box's, so nothing is typed. With none open, wl-sync records
          into its unassigned folder (`sessions.unassigned_dir`, wl-sync `d10df6c`), not this
          session's, until the rig's next open."""
        row, warning, another = self._box_holds(number)
        if another is None:
            return row, warning
        self._refuse(command.KIND, command.by, (
            f"{another}, so session {number} is not resumed, and nothing was written. Record its "
            f"animal's return with End session instead"))
        return None

    def _box_holds(self, number: str) -> tuple[dict, str | None, str | None]:
        """**Which session the sync box holds, asked for a resume of session `number`** (`_sync_read`,
        `_restart_kiosk`): the exchange's `sync_box.jsonl` row; the warning a resume carries on
        with, or `None` -- the box holding none, or not answering, or none named; and, when the
        box holds another session, the sentence saying so, or `None`. A read only."""
        box = self.sync_box
        row: dict = {"at": self.wall_now(), "asked": "current", "address": box.address}
        try:
            current = box.current()
        except syncbox.Refused as refused:
            row.update(said=refused.sentence, status=refused.status)
            if isinstance(box, syncbox.Absent):
                return row, (
                    f"no sync box can confirm session {number}: {_printable(refused.sentence)}. "
                    f"The session resumes, and no box records this visit into its folder"), None
            return row, (
                f"{_box_named(box)} cannot confirm session {number}, since it could not be asked "
                f"which session it holds: {_printable(refused.sentence)}. The session resumes, and "
                f"whether the box records this visit into its folder is unknown"), None
        row.update(answer={"session_id": current.session_id, "opened_at": current.opened_at})
        if current.session_id == number:
            return row, None, None
        if current.session_id is None:
            return row, (
                f"{_box_named(box)} cannot confirm session {number}: it holds no open session, so "
                f"for the rest of this visit it records into its unassigned folder, not session "
                f"{number}'s. The session resumes"), None
        return row, None, (
            f"{_box_named(box)} holds session {_printable(current.session_id)}, not {number}: "
            f"resumed, this visit's records from the box would land in another visit's folder")

    def _restart_kiosk(self, number: str) -> None:
        """**A kiosk session found open as the service started, resumed with its number** (the kiosk
        plan's Task 12; the design §5.6 and §5.9, item 3, the PI's welfare approval of 2026-12-06:
        "crash resume, same number, staff alert"), by the first pass that finds nothing open:
        **the box is asked which session it holds** as a rig's resume asks it (`_box_holds`), and
        then the kiosk is resumed from its folder (`kiosk.Kiosk.resume`) with this service's lane
        parts, its apparatus, and the code its allocation gives `SESSION_RESUMED`; the exchange
        one row of its `sync_box.jsonl`, and every warning on the console.

        **Held, not resumed** -- no boundary, no lane, no reward, and nothing else opens until its
        End closes it -- when its pump is the USB bridge's real one, until wl-touchtrain's protocol 2
        is built in (`REAL_PUMP_WAITS_FOR`; XC-746), when the box holds another session, when this
        service has no camera or no touch panel, when its card or pump cannot be built, or when its log cannot give what it
        opened with. **A resume that raises** (its folder cannot be written) leaves it held
        without a row, said on the console, so its End is still asked for."""
        why = []
        if self.bridge is not None and self.real_pump_waits_for is not None:
            # **A kiosk on its real pump restarts held until protocol 2** (XC-746): held, it takes
            # no trial and its bridge's dose line is never armed (`kiosk.Kiosk.bridged`).
            why.append(f"its pump is the real one, through the USB bridge, which waits for "
                       f"{self.real_pump_waits_for}, so it gives no dose")
        lacking = [name for name, given in (("camera", self.identity),
                                            ("touch panel", self.panel)) if given is None]
        if lacking:
            why.append(f"this service has no {' and no '.join(lacking)}, so it serves no kiosk: a "
                       f"kiosk session runs on the kiosk's own computer")
        row, warning, another = self._box_holds(number)
        if another is not None:
            why.append(another)
        card = pump = None
        try:
            card, pump = self._card(), self._pump()
        except Exception as broken:  # noqa: BLE001 -- as `_built` refuses a build that raises
            why.append(f"its card or pump could not be built ({_kiosk._cause(broken)})")
        try:
            code = self.allocation.code_for("SESSION_RESUMED")
        except KeyError:
            code = None
        try:
            kiosk = _kiosk.Kiosk.resume(
                number, self.root, self.subjects, self.identity, self.panel, card, pump,
                self.display, self.sync_box, wall=self.wall_now, parts=self._lane_parts(),
                held="; ".join(why) or None, resumed_code=code)
        except Exception as broken:  # noqa: BLE001 -- said, never the service's end
            kiosk = _kiosk.Kiosk(number, self.root, self.subjects, None, _kiosk.Settings(),
                                 self.identity, self.panel, card, pump, self.display,
                                 self.sync_box, wall=self.wall_now)
            kiosk.held = f"it could not be resumed from its folder ({_kiosk._cause(broken)})"
            kiosk.lanes_from(self._lane_parts())
            self._kiosk_warning(f"kiosk session {number} was open when wlx taskd stopped, and it "
                                f"restarted held, not resumed: {kiosk.held}. End it to close it")
        # Its reservoir's reading, which pauses it when empty (the kiosk plan's Task 16).
        kiosk.reservoir = self.reservoir
        if self.bridge is not None:
            # Its USB bridge, its session opened afresh (the kiosk plan's Task 21).
            kiosk.bridged(self.bridge)
        self.kiosk = kiosk
        if warning is not None:
            self._kiosk_warning(warning)
        try:
            self._sync_row(kiosk.directory, row)
        except OSError as unwritten:
            self._kiosk_warning(
                f"the exchange with {_box_named(self.sync_box)} at kiosk session {number}'s "
                f"restart was not written to its {SYNC_ROWS} ({_kiosk._cause(unwritten)})")

    def _kiosk_fault(self, broken: BaseException, what: str = "boundary") -> None:
        """**A fault out of the open kiosk's boundary, contained** (XC-688), or out of `what` it was
        doing -- a manual reward (XC-661): said on the console and as a `fault` row, once while the
        same one repeats (`kiosk.Kiosk.fault`), and the kiosk left open to take its next boundary.
        **A lane whose trial raised has stopped already, and the warning is its own** (the Task 15
        re-review, R1; `kiosk.Kiosk.lane_fault`): the animal named, its trials and kiosk water
        stopped for the session, and what restores them -- never "still open", and never taken
        for a repeat of another animal's. Never the end of the service's loop."""
        kiosk = self.kiosk
        lane = kiosk.lane_fault
        if lane is not None and lane[0] is broken:
            kiosk.lane_fault = None
            sentence = lane[1]
        else:
            # In plain words for staff, no class name (the Task 18 review, I4).
            sentence = (f"Kiosk session {kiosk.session_id}'s {what} failed "
                        f"({_kiosk._cause(broken)}); the kiosk is still open and takes its next "
                        f"boundary")
        if kiosk.fault(sentence):
            self._kiosk_warning(sentence)

    def _sync_resumed(self, session: Session, row: dict, warning: str | None) -> None:
        """**A resumed session given what `_sync_read` found**: its warning on the session's feed,
        and the exchange one row of its `sync_box.jsonl`, written now that it is resumed. A row
        that cannot be written is a warning too, never a fault: the row is informational."""
        if warning is not None:
            session.say("warning", None, warning)
        try:
            self._sync_row(session.directory, row)
        except OSError as unwritten:
            session.say("warning", None, (
                f"the exchange with {_box_named(self.sync_box)} at session "
                f"{session.spec.session_id}'s resume was not written to its {SYNC_ROWS} "
                f"({_said(unwritten)}). The session resumes"))

    # --- runs -----------------------------------------------------------------------

    def _between_runs(self, kind: str, by: Actor) -> Session | None:
        """The open session, when a run may be checked or started; otherwise refused,
        saying why."""
        if self.session is None:
            self._refuse(kind, by, "no session is open, so no run starts; open a session first")
            return None
        if self.session.phase != "between_runs":
            self._refuse(
                kind, by,
                "the session has ended and waits for its animal's return, so no run starts",
            )
            return None
        if self._starting is not None:
            self._refuse(kind, by, "a run is already starting, so this is refused")
            return None
        return self.session

    def _task(self, name: str, kind: str, by: Actor) -> Path | None:
        """A task file under `--tasks`, named by one file name ending `.py`; refused
        otherwise. **The name is held to `_folder_name` before any path is built**
        (carried from Task 7): it arrives over the wire, and the file it names is code
        the pre-flight and the run load, so a parent reference or an absolute path would
        run a file from outside `--tasks`."""
        if not (_folder_name(name) and name.endswith(".py")):
            self._refuse(
                kind, by,
                f"{name!r} is not a task file under {self.tasks}: a task is named by one "
                f"file name ending .py -- letters, digits, '_', '.' and '-', starting with "
                f"a letter or digit -- so nothing was loaded",
            )
            return None
        path = self.tasks / name
        if not path.is_file():
            self._refuse(
                kind, by, f"{name!r} is not a task file under {self.tasks}, so nothing was loaded"
            )
            return None
        return path

    def _preflight(self, session: Session, task: Path, values: dict,
                   plan: str | None = None, start_block: str | None = None,
                   resumed: bool = False) -> tuple:
        """Spec §6.2's items, taken now, in order -- the out-of-cage item always among
        them, since `preflight.gate` refuses a pre-flight without it.

        **Whatever raises while one item is checked is that item's fail** (the b3a-1
        final review's ruling), under the item's own name, and the other items are
        still taken: a check or a start never ends the service through its pre-flight,
        whatever item a later change adds. The out-of-cage item keeps its name when its
        own check raises, so the gate blocks on its fail, never on its absence.

        **It returns the run's warnings not yet accepted too**, for `_start` to hand to the
        run. **Taken for `plan`**, by its name in the task, or the plain run (engine build C2b):
        a plan the task lacks fails the task checks item, and the starting values cover the
        structures the plan's conditions play, each condition's values held to their ranges.
        **And for the block of it the run starts at** (`start_block`; the pop-out search build's
        Task 6), which fails the task checks item where the run cannot start there; it carries
        what the run's start offers to pick, the animal's previous session's end and what a
        resumed session's run goes on from (`_start_offers`).

        **In a demo** (demo mode §3.4, §3.7): the eye tracker's item names the mouse on its demo
        page as the session's gaze, still an unknown (`preflight.unmeasured`), and one more item
        fails a task waiting on more inputs than a demo has keys, naming them
        (`preflight.demo_inputs`). **A demo kiosk's lane asks that item too** (the Task 13
        re-review's N1): its session carries no demo record, the kiosk's open being the demo's, so
        it is known by playing the page's mouse (`pointer_source`), and its item names the number
        keys as its animals and fails a task waiting on any input.

        **`resumed`**: the pre-flight of a kiosk's lane resumed after a restart, which the date of
        the pump's calibration record its session was running on never shuts
        (`preflight.unmeasured`)."""
        settings = Path(session.spec.subject_settings) if session.spec.subject_settings else None
        demo = session.spec.demo is not None
        demo_lane = session.spec.lane is not None and self.pointer_source is not None
        owed: list = []
        try:
            item, loaded, findings = _preflight.task(
                task, self.allocation, session.spec.geometry, session.spec.calibration,
                deployment=session.spec.deployment, plan=plan, start_block=start_block,
                frame_period=session.spec.frame_period,
                # Its sizes, built against the animal's limits at the session's calibration (the
                # reward structure's §10): a maximum past 15 doses fails this item.
                bounds=session.welfare.bounds, ml_per_dose=session.ml_per_dose(),
            )
            checked = (item,)
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            checked, loaded, findings = _unfinished((_preflight.TASK_CHECKS,), broken), None, []
        # **A starting luminance the panel cannot show its color set at, at the panel's reachable
        # top** (`check.in_reach`; the PI, 2026-11-20, "Start at the brightest it can, warn"):
        # the run's values as `Session.run` starts them, which every item below judges, and each
        # such a warning of the run's, asked with its others. One no value its setting allows
        # shows is left as asked, for the starting values item to refuse; a fault here leaves them
        # all as asked, that item saying what raised.
        reached: list = []
        if loaded is not None and calblock.is_block(loaded):
            # **A calibration block gives each dot's place itself** (`calblock.places`; the block's
            # Task 8), so the pre-flight asks no one to type one.
            values = {**calblock.places(loaded), **values}
        if loaded is not None:
            try:
                used, reached, _ = in_reach(loaded, _preflight.starting(loaded, values),
                                                session.spec.calibration)
                values = {**values, **used}
            except Exception:  # noqa: BLE001 -- see above
                reached = []
        # Starting values outside their declared ranges, checked widened (XC-352's D2): its
        # warnings join the run's, and what breaks the run fails the starting values item.
        beyond = _preflight.beyond(loaded, values, self.allocation, session.spec.geometry,
                                   session.spec.calibration, session.spec.deployment, plan)
        # **And the layout at the run's values** (the console settings design's §4): what blocks
        # fails the starting values item with what `beyond` refuses, and its warnings join the
        # run's, those the load already gives said once.
        beyond += [finding for finding in _preflight.laid_out(
            loaded, values, plan, self.allocation, session.spec.geometry,
            session.spec.calibration, session.spec.deployment,
            frame_period=session.spec.frame_period, fixation_codes=session.spec.lane is None)
            if finding not in findings]
        # **A kiosk lane's held dot no wider than a finger** (the kiosk plan's Task 13b; the PI,
        # 2026-12-07): a warning of the run's, at its starting values, against the kiosk's own
        # finger width, asked with its others; a check that cannot finish says so in a warning of
        # its own, never leaving the dot unsaid (`finger_judged`; the Task 13b re-review's R1).
        if self.kiosk is not None and session.spec.lane is not None and loaded is not None:
            reached = reached + _preflight.finger_judged(
                loaded, _preflight.starting(loaded, values),
                session.spec.geometry.viewing_distance_cm, self.kiosk.settings.finger_mm)

        # **Its sizes, as its first trial's table holds them at its starting values** (the reward
        # structure's §5, §7 and §9; its plan's Task 13): the start page's table, and each cap and
        # each size paying no dose a warning of the run's, asked with its others. None where a
        # size has no maximum (the `reward sizes` item asks for it) or the build refuses (the task
        # checks item says why), and none where it raises: what raised is that item's to say.
        declared, table = None, None
        if loaded is not None:
            try:
                declared = rewards_of(loaded)
                if not _sizes.lacking(declared, session.welfare.bounds):
                    table = _sizes.build(
                        declared, session.reward_settings(_preflight.starting(loaded, values),
                                                          task=loaded),
                        session.welfare.bounds, _rules.Pick(declared.default, _rules.DEFAULT),
                        ml_per_dose=session.ml_per_dose())
            except Exception:  # noqa: BLE001 -- see above
                table = None
        priced = ([] if table is None
                  else warnlist.of_sizes(table, declared, session.welfare.bounds))
        # **A kiosk lane whose largest reward and largest token exchange pass the pump's queue
        # together** (XC-871; the PI's welfare review item 9, 2026-12-21: "Warn when it loads"): a
        # warning of the run's, asked with its others as the lane opens, never a refusal. The
        # exchange entry at the most the run's balance can hold (its starting maximum), the largest
        # an exchange pays. A build that raises here is the run start's own table to refuse, so
        # nothing is warned for it.
        tokens = None if loaded is None else loaded.tokens
        if (table is not None and tokens is not None and self.kiosk is not None
                and session.spec.lane is not None):
            try:
                starting = _preflight.starting(loaded, values)
                most = starting.get(TOKENS_MAX_BALANCE, tokens.max_balance)
                if isinstance(most, float) and most.is_integer():
                    most = int(most)
                if isinstance(most, int) and not isinstance(most, bool) and most >= 1:
                    priced = priced + warnlist.of_exchange_room(
                        _sizes.build(
                            declared, session.reward_settings(starting, task=loaded),
                            session.welfare.bounds,
                            _rules.Pick(declared.default, _rules.DEFAULT),
                            ml_per_dose=session.ml_per_dose(), exchange=tokens.exchange,
                            balances=range(most, most + 1)),
                        _sizes.MOST_DOSES)
            except Exception:  # noqa: BLE001 -- see above
                pass

        def warned():
            try:
                # The setup's warnings too (XC-352's C6-C8): known at the open, asked with the
                # first run's, accepted once a session.
                rig = (self.open_warnings(session.spec.deployment)
                       + list(session.spec.setup_warnings))
            except Exception as broken:  # noqa: BLE001 -- the engine B plan, call 31
                # The rig's warnings could not be listed: the item fails, saying so, until they
                # list -- never a run started without them asked (call 31). Said through
                # `_fault`, so a fault whose own `str()` raises is said by its type, and cut as
                # the item's other sentences are (`preflight.warnings`).
                return _link.PreflightItem(
                    _preflight.WARNINGS, _preflight.FAIL,
                    _link.cut(
                        f"the warnings could not be listed: {_fault(broken)}; no run starts "
                        f"until they can be",
                        _link.NOTE_LIMIT,
                    ),
                )
            item, found = _preflight.warnings(
                rig + warnlist.of_findings(findings + beyond + reached) + priced,
                session.spec.session_kind,
                session.accepted_keys(),
            )
            owed.extend(found)
            return item

        # **The sizes its task pays that the animal's limits lack** (the reward structure's §8, item
        # 10): an item that fails naming them, so the run does not start, and the names the page
        # asks a person for (`link.AddSize`), in the unit this session pays in. With no task
        # loaded, the task checks item has failed already and there is nothing to ask.
        missing: tuple = ()
        if loaded is not None:
            try:
                missing = _sizes.lacking(rewards_of(loaded), session.welfare.bounds)
            except Exception:  # noqa: BLE001 -- the item below says what raised
                missing = ()
        return _link.Preflight(
            task=task.name,
            items=(
                *checked,
                *(() if loaded is None else _contained(
                    (_preflight.REWARD_SIZES,),
                    lambda: _preflight.reward_sizes(loaded, session.welfare.bounds))),
                *_contained((_preflight.WARNINGS,), warned),
                *_contained(
                    (_preflight.STARTING_VALUES,),
                    lambda: _preflight.values(loaded, values, [f for f in beyond if f.blocking],
                                              plan, calibration=session.spec.calibration,
                                              fixation_codes=session.spec.lane is None),
                ),
                *_contained(
                    (_preflight.BOUNDED_CONFIG,)
                    + (() if settings is None else (_preflight.SUBJECT_SETTINGS,)),
                    lambda: _preflight.files(
                        Path(session.spec.bounds_config), session.spec.subject, settings,
                    ),
                ),
                *_contained(
                    (_preflight.OUT_OF_CAGE_MARK,), lambda: _preflight.out_of_cage(session)
                ),
                *_contained(
                    (_preflight.PUMP_CALIBRATION, _preflight.EYE_TRACKER),
                    lambda: _preflight.with_eye_tracker(session.tracker, loaded,
                        _preflight.unmeasured(
                        _dosing.behind(session.pump), demo=demo,
                        calibration=None if session.spec.lane is None or self.kiosk is None
                        else self.kiosk.calibration, today=self._today(), resumed=resumed,
                        eye_source=self.eye_source_name if self.eye_source is not None else "")),
                ),
                *(_contained((_preflight.DEMO_INPUTS,), lambda: _preflight.demo_inputs(
                    loaded, getattr(self.identity, "animals", ())
                    if self.pointer_source is not None else ()))
                  if demo or demo_lane else ()),
            ),
            plan=plan,
            plans=() if loaded is None else tuple(loaded.plans),
            start_block=start_block,
            missing=missing,
            missing_unit=_sizes.ML if session.ml_per_dose() is None else _sizes.DOSES,
            added=_added_rows(session),
            reward_sizes=None if declared is None else declared.kind,
            sizes=() if table is None else _size_rows(declared, table, session.welfare.bounds),
            **self._start_offers(session, task, loaded, values, plan, start_block),
        ), owed

    def _start_offers(self, session: Session, path: Path, loaded, values: dict,
                      plan: str | None, start_block: str | None) -> dict:
        """**What a run's start offers to pick, and what the trainer is shown beside it** (the
        pop-out search build's Task 6; its design §3.5: "the stage, the staircase's starting level
        and the pairings to pick, with yesterday's end shown"), as the pre-flight's fields: the
        plan's stages and the task's pool (`taskd.start_rows`), the animal's previous session's
        end of this plan (`resume.previous`, `taskd.ended_said`) -- shown, never carried (§3.6) --
        and what a resumed session's first run goes on from (`Session.continues`), with the config
        that run recorded (`Session.continues_config`, the paradigms build's Task 8); the previous
        session is looked for in the folder this one is written to, so a demo's is a demo's and a
        real session's never one (demo mode). **And the task's configs** (the paradigms build's
        Task 7; its design §5.8): those in `<library>/tasks/<the loaded task's declared name>/` a
        start may name (`library.offered_configs` with this session's ceilings, the one rule
        `_start_from_config` judges a start by), each a `link.ConfigRow`, and a line for each left
        out. **None of it is an item, so none of it fails a run**: a record that cannot be read is
        said so in `previous`, configs that cannot be listed in `configs_unread`, and a task that
        did not load offers nothing."""
        if loaded is None:
            return {}
        stages, pool = start_rows(loaded, plan, values)
        try:
            # The session's own folder (demo mode): a demo's previous session is a demo's.
            # Found by the task's declared name where its record has one (the paradigms design
            # §5.9), so a task file renamed under one name finds yesterday's run.
            last = _resume_mod.previous(session.spec.root, session.spec.subject,
                                        session.spec.session_id, path.name, plan,
                                        name=loaded.name or None)
            previous = None if last is None else ended_said(loaded, last)
        except Exception as broken:  # noqa: BLE001 -- shown, never a check: see the docstring
            previous = _link.cut(f"the previous session's end could not be read: {_fault(broken)}",
                                 _link.NOTE_LIMIT)
        # **The task's configs** (the paradigms build's Task 7; its design §5.8): those a start
        # may name, by the one rule a start is judged by, and a line for each left out. A fault
        # reading them is a line too: shown, never an item.
        try:
            configs, unread = offered_configs(library_root(path), loaded,
                                              session.spec.bounds.ceilings)
        except Exception as broken:  # noqa: BLE001 -- shown, never a check: see the docstring
            configs, unread = (), (f"the configs could not be read: {_said(broken)}",)
        return {"stages": stages, "pool": pool, "previous": previous,
                "continues": session.continues(loaded, plan, start_block, values),
                # The config that run recorded, for the page to preselect (§5.8's call).
                "continues_config": session.continues_config(loaded, plan, start_block),
                "configs": tuple(
                    _link.ConfigRow(name=c.name, title=c.title, purpose=c.purpose,
                                    version=config_version(c), settings=dict(c.settings),
                                    params=_shown_by(loaded, c.settings))
                    for c in configs),
                "configs_unread": tuple(_link.cut(line, _link.NOTE_LIMIT) for line in unread)}

    def _check(self, command: _link.CheckRun) -> None:
        """Take a run's pre-flight and put it on the frame, starting nothing."""
        session = self._between_runs("check", command.by)
        if session is None:
            return
        task = self._task(command.task, "check", command.by)
        if task is not None:
            session.preflight, _ = self._preflight(session, task, command.values, command.plan,
                                                   command.start_block)

    def _start(self, command: _link.StartRun) -> None:
        """**Welfare-critical.** Accept a run (spec §6.2): the pre-flight **taken now**,
        never trusted from an earlier check, and S9a §10's rule asked of it with the
        items this person acknowledged by name (`preflight.gate`); only then is the run
        kept to start once this pass has published, with a seed drawn for it and the
        pre-flight as its start row records it -- who acknowledged each unknown
        (`preflight.rows`). It plays the plan the start names among its task's (XC-207;
        engine build C2b), which its pre-flight is taken for, or with none the plain run.
        **And at the block of it the start names** (the pop-out search build's Task 6), which its
        pre-flight's task checks fail where the run cannot start there.

        **A run past the out-of-cage limit is refused here, before `RUN_START`**
        (carried from Task 3): `Session.run` refuses none -- `welfare.preflight` checks no
        ceiling -- so it would strobe the start and write its row before `_ends` stopped
        it. The pre-flight's out-of-cage item fails once `welfare.must_stop` fires, and
        a fail blocks whatever is acknowledged.

        **Warnings, once a session** (engine build B): a run's new ones are its `warnings`
        item, a fail when the session's kind does not accept one and otherwise an unknown
        acknowledged by name; the pump calibration and the eye tracker, once acknowledged, are
        carried to the session's later runs while their sentences hold, and each start row
        says who acknowledged them. What a start accepts goes to the run with it, and is
        written as the run starts."""
        session = self._between_runs("start", command.by)
        if session is None:
            return
        task = self._task(command.task, "start", command.by)
        if task is None:
            return
        checked, owed = self._preflight(session, task, command.values, command.plan,
                                        command.start_block)
        session.preflight = checked
        # **Accepted once per session** (engine spec §19.3, §20.1): an unknown item accepted at
        # an earlier run, with the same sentence, counts as acknowledged here, under the name of
        # whoever accepted it. S9a §10's rule is `gate`'s, unchanged.
        carried = session.carried(checked)
        # `gate` is handed what was sent with the carried names added, never a set built from
        # it, so its own refusal of a bare string still applies (the second review's Minor 4).
        acknowledged = command.acknowledged
        if not isinstance(acknowledged, (str, bytes)):
            acknowledged = (*acknowledged, *carried)
        why = _preflight.gate(checked, acknowledged)
        if why is not None:
            self._refuse("start", command.by, why)
            return
        named = set(command.acknowledged)
        # What this start accepts, **handed to the run, which writes it as it starts** (the
        # engine B plan, call 23; `_start` writes nothing): the warnings item's list, when it
        # was acknowledged, and each unknown named here for the first time.
        newly = list(owed) if _preflight.WARNINGS in named else []
        newly += warnlist.of_unknowns(
            item for item in checked.items
            if item.name in named and item.name not in carried and item.name != _preflight.WARNINGS
        )
        self._starting = (
            RunSpec(
                task=str(task),
                trials=command.trials,
                seed=self._seed(),
                values=dict(command.values),
                plan=command.plan,
                start_block=command.start_block,
            ),
            _preflight.rows(checked, command.by, command.acknowledged, carried),
            command.by,
            newly,
        )

    def _run(self, run: RunSpec, rows: list, by: Actor, accepted=()) -> None:
        """The run, to its end. **Its backstop refusals** (`Session.run`'s, for a blocking
        finding, a plan the task lacks or a place with no value, XC-415; and
        `welfare.preflight`'s), raised before it starts, are refusals here.
        **Anything else is a fault, and contained** (the b3a-1 plan, decision 14): one
        raised once the run started -- `Exceeded` from a delivery `welfare` would not
        make among them -- `run()` has published and written into the run's end row;
        the session is back between runs with the animal still out, and the traceback
        goes to this process's stderr; the service goes on, so the return can be taken.
        **One raised before the run started** (fix round 1 of Task 8) -- a task edited to
        fail between its pre-flight and its run -- goes to stderr too, and is a start
        refusal on the feed, so a page shows why no run started. Ctrl-C is not caught:
        `wlx taskd` ends on it. What the start accepted is written by `Session.run` as the run
        starts, inside this containment (the engine B plan, call 23); a fault's sentence is
        cut for the feed (`link.NOTE_LIMIT`), since `Session.accept`'s refusal joins every
        sentence it refuses, and the traceback on stderr keeps every word. A refusal or a
        fault whose own `str()` raises -- a task file's -- is said by its type (`_sentence_or`,
        `_said`; XC-291), so saying it does not stop `wlx taskd`, within `_said`'s limits."""
        session = self.session
        before = session.run_index
        failing = "the run did not start"
        try:
            session.run(run, preflight_rows=rows, by=by, accepted=accepted)
        except (SystemExit, Exception) as ended:  # noqa: BLE001 -- see the docstring
            if session.run_index != before:
                traceback.print_exc(file=sys.stderr)
            elif isinstance(ended, (SystemExit, Exceeded)):
                session.refuse("start", by, _sentence_or(ended, failing))
            else:
                traceback.print_exc(file=sys.stderr)
                session.refuse("start", by, _link.cut(
                    f"{failing}: {_said(ended)}", _link.NOTE_LIMIT,
                ))

    # --- ending ---------------------------------------------------------------------

    def _ended(self, command: _link.EndSession) -> None:
        """**An `EndSession`, then the sync box told of each real session it closed** (XC-460; the
        sync box client's design §3 and §7, welfare item 5): asked by `_route`, and by `step` for an
        End that arrived during a run, once the run has returned. The End is taken as it always was
        -- a stranded demo's in its demo folder (`_end_stranded_demo`), a real session astray there
        in its own (`_in_its_folder`), and every other by `_end`, and so `_close_stranded`, both
        welfare-critical and **unchanged** -- and only once it has returned is the box told.

        **Told only of a session the End closed**: the open one, once `_end` has recorded its
        return and closed it (`self.session` is `None` after); a stranded one, once its return is
        recorded (it has left `stranded`). An End that ends nothing -- refused, a far return's
        question posed, or no return given, so the session waits for its animal -- tells the box
        nothing, and the box keeps the session open, as it does when `wlx taskd` stops (`shutdown`
        tells it nothing). **A demo never tells it** (the design §4): a session whose spec is a
        demo's, on a demo service or a rig's, and a stranded one marked a demo's, in a demo folder
        (`stranded_demos`, never noted here) or under `--root`. Nor does a number the box could not
        have given (`syncbox.usable`), one typed before the box, which no box would take back (as
        `_sync_open` releases none). **The open session is held here by its number and folder
        only**, never the session, so `_end`'s collection of it still frees it.

        **Telling the box never holds up or changes the end** (`_sync_close`): whatever it answers,
        the end has already been recorded, and the box's failure is a warning on the idle feed.
        **The idle frame is published before the box is told**, so the console shows the end while
        the box is asked (the whole-build review's M3)."""
        held = None
        if self.session is not None and self.session.spec.demo is None:
            held = (self.session.spec.session_id, self.session.directory)
        elif self.kiosk is not None:
            # A kiosk session (the kiosk plan's Task 7): its number, and its `kiosk/` folder.
            held = (self.kiosk.session_id, self.kiosk.directory)
        astray = {found.session_id for found in self.stranded_astray}
        stranded = [
            (found.session_id,
             (self.demo_root if found.session_id in astray else self.root)
             / found.session_id / XCON_DIRNAME)
            for found in self.stranded if not found.demo
        ]
        kiosk = self.kiosk
        kiosk_folder = None if kiosk is None else kiosk.directory.parent
        unclosed = self._unclosed()
        try:
            self._end_routed(command)
        except OSError as unwritten:
            if kiosk is None or self.kiosk is not kiosk:
                raise
            # **A kiosk End that cannot write its rows is not ended** (XC-688): it stays open, the
            # box told nothing, and the End can be sent again. **The refusal says what it did end**
            # (the Task 12 re-review 3, N1): a failure at a lane's end row or the `closed` row comes
            # after every lane's run has ended (`Kiosk.end`), so those animals get no more trials,
            # read here from the runs themselves (`Kiosk.parked`), never assumed.
            parked = kiosk.parked()
            ended = sorted(set(kiosk.lanes) - set(parked))
            said = [f"kiosk session {kiosk.session_id} could not be ended, since a write to its "
                    f"folder failed ({_kiosk._cause(unwritten)}), so it is still open"]
            if len(ended) == 1:
                said.append(f"the run of its lane {ended[0]} has ended, so that animal gets no "
                            f"more trials in it")
            elif ended:
                said.append(f"the runs of its lanes {', '.join(ended)} have ended, so those "
                            f"animals get no more trials in it")
            if parked:
                said.append(f"{', '.join(parked)} {'runs' if len(parked) == 1 else 'run'} on")
            # **And what of the animals' water its log does not hold yet** (the final review, I1).
            unwritten_water = kiosk.unwritten()
            if unwritten_water:
                said.append(unwritten_water)
            said.append("send End again once its folder can be written")
            self._refuse("end", command.by, "; ".join(said))
            return
        del kiosk
        if self.session is not None and self.session.phase == "awaiting_return":
            # The animal is on its way out, so no lamp stays lit until its return is recorded.
            self._tracker_close(self.session.spec.session_id, self.session.directory)
        self._tracker_waits()
        closed = []
        if held is not None and self.session is None and self.kiosk is None:
            closed.append(held)
        left = {found.session_id for found in self.stranded}
        for number, directory in closed:
            self._tracker_close(number, directory)
        ended = [entry for entry in stranded if entry[0] not in left]
        closed.extend(ended)
        if self.tracker is not None:
            for number, directory in ended:
                if (directory / _xgaze.ROWS).exists():
                    # One left open there by a crash of ours, and never taken up again.
                    self.tracker.close(number, directory)
        closed = [entry for entry in closed if syncbox.usable(entry[0]) is None]
        if closed:
            # The end is recorded, so the console is shown it now, never held until the box
            # answers, which may take up to its bounds (the whole-build review's M3).
            self.publish()
        for number, directory in closed:
            self._sync_close(number, directory)
        # **Each session this End closed is owed its `xcon/DONE`** (XC-356), a demo's too, written on
        # the idle passes after (`_hand_over`): here, after the record's last row, the box's answer.
        still = self._unclosed()
        self._owed.extend(folder for folder in unclosed if folder not in still)
        if kiosk_folder is not None and self.kiosk is None:
            # **A kiosk session this End closed is owed its files** (XC-678), after the box's answer
            # in its `kiosk/sync_box.jsonl`; and so is every other kiosk session here still owed one,
            # a closed one whose record a lane of this one mended among them (`handoff.behind`).
            theirs = [*self._owed, *(apart.folder for apart in self._apart)]
            self._owed.extend(folder for folder in handoff.owed(self.root)
                              if (folder / handoff.KIOSK).is_dir() and folder not in theirs)
            for apart in self._apart:
                # It may have read an animal's record before a lane of this kiosk mended it.
                apart.again = True

    def _unclosed(self) -> list[Path]:
        """The folder of every session here whose animal's return is not recorded: the open one's
        and each stranded one's, a demo's too, where it is."""
        astray = {found.session_id for found in self.stranded_astray}
        return (
            ([] if self.session is None else [self.session.directory.parent])
            + [(self.demo_root if found.session_id in astray else self.root) / found.session_id
               for found in self.stranded]
            + [self.demo_root / found.session_id for found in self.stranded_demos])

    # --- the data pipeline's two files (XC-356; `handoff`) ---------------------------

    def _routed(self, command) -> None:
        """**A command taken** (`_route`), and **a session it opened or resumed announced** to the
        data pipeline (`_announce`; XC-356). Here, not in `_route`, which is welfare-listed: the
        announcement changes nothing a welfare item decides. **No session is held here** across
        `_route`: an End's collection must free the one it closes (plan decision 17).

        **A start naming a config** goes by `_start_from_config`, which hands it to `_route` itself:
        here for the same reason, so every start, with a config or without, meets `_route`'s guards
        and then `_start`, both welfare-listed and neither knowing of configs."""
        if isinstance(command, _link.TrackerCommand):
            self._tracker_command(command)
            return
        idle = self.session is None
        if isinstance(command, _link.StartRun) and command.config is not None:
            self._start_from_config(command)
        else:
            self._route(command)
        if idle and self.session is not None:
            self._tracker_opened(command)
            self._announce()

    # --- the eye tracker (XC-958; `xgaze`) -------------------------------------------

    def _tracker_opened(self, command) -> None:
        """**The eye tracker told of the session just opened, or taken up again** (its part 7.1), at
        once and once, by the form's own choice: a deployment that says head-fixed is the
        confirmation, and only exactly that one is sent as fixed. **Nothing is sent for a demo, nor
        for a session at a cage**, where no eye tracker is.

        **An open that answers a far departure's question never sends the form's head**: that choice
        was made before the question was read, and may be hours old. The person is asked for the head as
        it is now, whatever did or did not happen in between; and the click is not handed on, so that
        nothing could take it for one of now."""
        session, tracker = self.session, self.tracker
        spec = session.spec
        session.lamp_left = self.lamp_left
        if (tracker is None or spec.demo is not None
                or spec.deployment not in (Deployment.RIG_FIXED, Deployment.RIG_CHAIRED)):
            return
        session.tracker = tracker
        self._tracker_waits()
        if isinstance(command, _link.ResumeSession):
            tracker.resume(spec.session_id, session.directory, spec.subject)
        else:
            asked = command.answer is not None
            tracker.open(spec.session_id, session.directory, spec.subject,
                         _xgaze.FIXED if spec.deployment is Deployment.RIG_FIXED else _xgaze.FREE,
                         command.by, command.where, confirmed=None if asked else command.confirmed,
                         ask=HEAD_ASKED_AGAIN if asked else "")
        self._tracker_turn()

    def _tracker_command(self, command: _link.TrackerCommand) -> None:
        """**A person's act on the eye tracker**, in any phase, between trials; one that cannot be
        done is refused, saying why, and nothing is sent."""
        tracker, by, act = self.tracker, command.by, command.act
        if tracker is not None and (self.session is None or self.session.phase != "running"):
            tracker.between_runs()
        if act == "said_off":
            why = self._lamp_said_off(by)
        elif tracker is None:
            why = _xgaze.NOT_NAMED
        elif act == "released":  # Never refused, whatever is open.
            why = tracker.released(by, command.where)
        elif act == "close_unfinished":  # Of a session that has ended here, whatever is open now.
            why = tracker.close_unfinished(by)
        elif self.session is not None and self.session.tracker is None:
            why = ("this session has no eye tracker: a demo and a session at the cage light no "
                   "lamp, so nothing was sent")
        elif act in (_xgaze.FIXED, _xgaze.FREE):
            why = tracker.say_head(act, by, command.where, command.confirmed)
        elif act in _link.TRACKER_EYES:
            why = tracker.for_an_eye(act, command.eye, by)
        elif act == "without_eyes":
            why = tracker.without_eyes(by, command.where)
        else:
            why = {"check": tracker.start_check, "stop_check": tracker.stop_check,
                   "restart": tracker.restart}[act](by)
        if why is not None:
            self._refuse(command.KIND, by, why)

    @property
    def lamp_left(self) -> str:
        return _xgaze.LEFT_LIT if self._lamps_left else ""

    def _lamp_said_off(self, by: "Actor") -> str | None:
        """**A person says that the lamp which an eye tracker not used here may have left on is off**: that
        ends its warning, once it is written down with their name."""
        if not self._lamps_left:
            return "no eye lamp left on from before is asked about here"
        self._lamps_left = tuple(path for path in self._lamps_left
                                 if not _xgaze.said_off(path, by.name, self.wall_now()))
        if self.session is not None:
            self.session.lamp_left = self.lamp_left
        if self._lamps_left:
            return "that the lamp is off could not be written down, so the warning stays"
        self._tracker_say("note", by, "says that the eye lamp, which may have been left on, is off; its warning is over")
        return None

    def _tracker_turn(self) -> None:
        """**The eye tracker's pass between runs** (`xgaze.Tracker.turn`), and what it has to say, on
        the open session's feed or the idle one. A fault in it is said, never the service's end; its
        lamps are then not known."""
        tracker = self.tracker
        if tracker is None:
            return
        self._tracker_waits()
        try:
            tracker.turn()
        except Exception as broken:  # noqa: BLE001 -- said; the session's own record goes on
            tracker.failed(f"this console's side of it failed ({_fault(broken)})")
            if self._tracker_broken != tracker.silent_why:
                self._tracker_broken = tracker.silent_why
                self._tracker_say("warning", None, f"the eye tracker: {tracker.silent_why}. "
                                                   f"{_xgaze.MAYBE_ON}")
        for kind, by, said in tracker.heard():
            self._tracker_say(kind, by, said)

    def _tracker_say(self, kind: str, by: "Actor | None", said: str) -> None:
        if self.session is not None:
            self.session.say(kind, by, said)
        else:
            self._kiosk_warning(said, kind)

    def _tracker_close(self, number: str, directory: Path) -> None:
        """**The eye tracker's session closed with ours** (7.3 point 2), before anything else is told
        and before the next pass: only one it was told of."""
        if self.tracker is not None and self.tracker.visit is not None \
                and self.tracker.visit.session == number:
            self.tracker.close(number, directory)
            self._tracker_turn()

    def _tracker_waits(self) -> None:
        """**The rig's sessions here whose animal's return is not recorded**, for the eye tracker's own
        thread, which reads them at any time: made anew here, between trials, and never changed."""
        here = [found.session_id for found in self.stranded]
        if self.session is not None and self.session.tracker is not None:
            here.append(self.session.spec.session_id)
        self._waiting = {number: self._rig_root / number / XCON_DIRNAME for number in here
                         if _folder_name(number)}

    def tracker_left(self) -> None:
        """**What whoever stops `wlx taskd` reads of the eye lamp** (`xgaze.Tracker.left`)."""
        said = self.tracker.left() if self.tracker is not None and self.tracker.begun else ""
        if said:
            print(f"taskd: {said}", file=sys.stderr)

    def _ended_here(self, number: str) -> Path | None:
        """The record's folder of session `number` where it is one this rig told the eye tracker of and
        has ended, else `None`: neither the open one nor one stranded."""
        if not _folder_name(number) or number in self._waiting:
            return None
        directory = self._rig_root / number / XCON_DIRNAME
        return directory if (directory / _xgaze.ROWS).is_file() else None

    def _announce(self) -> None:
        """**`session_manifest.yaml`, as soon as a session is open here**, so the data pipeline takes
        its folder for a session; on a resume, only where it is missing. Never a fault, and never a
        change to the open: a file that cannot be written is said on the session's feed."""
        folder = self.session.directory.parent
        try:
            handoff.write_manifest(folder)
        except handoff.Undeclared:
            pass
        except handoff.NotWritten as broken:
            self.session.say("warning", None, handoff.said(folder, broken))

    def _handing(self) -> bool:
        """Whether a session's files are owed and may be written now: only with nothing open, and one
        session at a time, a process of its own past its time (`handoff.APART_S`) not waited for."""
        if self.tracker is not None and self.tracker.holds_files():
            return False  # Its first `close` is out, and its answer belongs in the session's files.
        return (self.session is None and self.kiosk is None and not self.open_kiosks
                and (self._handed is not None or bool(self._owed))
                and all(apart.late for apart in self._apart))

    def _apart_heard(self) -> None:
        """**What the processes handing kiosk sessions over have said since**, on the idle feed
        (`handoff.Apart.heard`), which never waits for them. One that has ended is let go, and **its
        session owed again where a kiosk has ended since it began**: an animal's record it found
        behind may be whole now. Nothing is written twice (`handoff.write`)."""
        for apart in list(self._apart):
            try:
                ended, told = apart.heard()
            except Exception as broken:  # noqa: BLE001 -- a file for later never ends the service
                ended, told = True, [("warning", handoff.said(
                    apart.folder, handoff.NotWritten(_fault(broken))))]
            for kind, sentence in told:
                self._kiosk_warning(sentence, kind)
            if ended:
                self._apart.remove(apart)
                if apart.again:
                    self._owed.append(apart.folder)
                elif apart.behind is not None:
                    self._kiosk_warning(apart.behind)

    def _hand_over(self) -> None:
        """**One slice of the files owed the data pipeline** (`handoff.write`), taken by a pass that
        found nothing open and no command waiting (`step`), so an open waits for one slice at most
        and nothing here is reached in a run. A session that cannot be handed over is said on the
        idle feed and left to the next start or to `wlx hand-over`; its end stands. **A kiosk's whose
        camera's logs are to be copied in is given to a process of its own** (`handoff.Apart`)."""
        if self._handed is None:
            folder = self._owed.popleft()
            if self.kiosk_pictures is not None and handoff.copies(folder):
                try:
                    self._apart.append(handoff.Apart(folder, self.kiosk_pictures, self.wall_now))
                except Exception as broken:  # noqa: BLE001 -- as below
                    self._kiosk_warning(handoff.said(folder, handoff.NotWritten(_fault(broken))))
                return
            self._handed = folder, handoff.write(folder, now=self.wall_now,
                                                 pictures=self.kiosk_pictures)
        folder, writing = self._handed
        try:
            told = next(writing)
            if told is not None:
                self._kiosk_warning(told[1], told[0])
            return
        except (StopIteration, handoff.Undeclared, handoff.StillOpen):
            # Written; or handed to nobody; or stranded, so its banner asks for its return first.
            pass
        except handoff.Behind as late:
            # **A kiosk animal's record behind, waiting for its mend, said** (the review,
            # 2026-12-20): every other file of the session is written.
            self._kiosk_warning(handoff.said_behind(folder, late))
        except handoff.NotWritten as broken:
            self._kiosk_warning(handoff.said(folder, broken), broken.kind)
        except Exception as broken:  # noqa: BLE001 -- a file for later never ends the service
            self._kiosk_warning(handoff.said(folder, handoff.NotWritten(_fault(broken))))
        self._handed = None

    def _end_routed(self, command: _link.EndSession) -> None:
        """The End taken where its session is: a stranded demo's in the demo folder, a real
        session astray there in its own, and every other by `_end` (`_ended`)."""
        if self.session is None and self._demo_stranded(command.session_id) is not None:
            self._end_stranded_demo(command)
        elif self.session is None and self._astray(command.session_id) is not None:
            self._in_its_folder(command, lambda: self._end(command))
        else:
            self._end(command)

    def _sync_close(self, number: str, directory: Path) -> None:
        """**The sync box told that session `number` has closed** (the design §3), once its return
        is recorded and it has closed here (`_ended`); the exchange one row of its
        `sync_box.jsonl`, in `directory`. **Never a fault, and never a change to the end**: a box
        that cannot be told is a warning on the idle feed saying why and that its next open closes
        that session (wl-sync closes an open session for a new one), so until then its recording
        lands in that session's folder; a box that says the session was not open is a note naming
        the one it holds, and nothing is done to that one; a row that cannot be written is said in
        the same way. The token is in none of it: `syncbox`'s sentences strike it out."""
        box = self.sync_box
        at = self.wall_now()
        row: dict = {"at": at, "asked": "close", "address": box.address}
        said: list[tuple[str, str]] = []
        try:
            answer = box.close(number)
        except syncbox.Refused as refused:
            row.update(said=refused.sentence, status=refused.status)
            told = (f"{_box_named(box)} may not have been told" if refused.unknown
                    else "no sync box was told" if isinstance(box, syncbox.Absent)
                    else f"{_box_named(box)} was not told")
            said.append(("warning", (
                f"{told} that session {number} closed: "
                f"{_printable(refused.sentence)}. The session's end stands; the box's next open "
                f"closes {number}, so until then the box goes on recording into its folder")))
        else:
            if answer.already is None:
                row.update(answer={"closed": number})
            else:
                holds = None if answer.already == "none" else answer.already
                row.update(answer={"open": holds, **({"earlier": True} if answer.earlier else {})})
                where = ("no session is open on it" if holds is None
                         else f"session {_printable(holds)} is open on it, and nothing was done to "
                              f"that one")
                if answer.earlier:
                    # The whole-build review's M4: what wl-sync's handover ("Retrying") calls the
                    # expected outcome of a resent close, never a session that "was not open".
                    said.append(("note", (
                        f"{_box_named(box)} had already closed session {number} when told it "
                        f"closed: an earlier try of this close, whose answer was lost, may have "
                        f"closed it; {where}. The session's end stands")))
                else:
                    said.append(("note", (
                        f"{_box_named(box)} says session {number} was not open on it when told it "
                        f"closed: {where}. The session's end stands")))
        try:
            self._sync_row(directory, row)
        except OSError as unwritten:
            said.append(("warning", (
                f"the exchange with {_box_named(box)} at session {number}'s close was not written "
                f"to its {SYNC_ROWS} ({_said(unwritten)}). The session's end stands")))
        for kind, sentence in said:
            self.controls.append(_link.Control(kind=kind, by=None, at=at, said=sentence))
            del self.controls[: -_link.CONTROL_HISTORY]

    def _end(self, command: _link.EndSession) -> None:
        """**Welfare-critical.** End the open session (P4d-2b spec §6.2): refused before
        anything is marked when it names another session or answers a question nobody
        was asked (`_unended`); a run accepted in this pass does not start; then its
        runs end and its head is released (`Session.end_runs`, the b3a-1 plan, decision
        6), then its return is taken through `marks`, the terminal's rules -- or, given
        no return, it waits for one. With none open, the stranded session it names.

        **Never during a run**: one sent then stops the run (`_Routed`) and is finished
        here once the run has returned (`step`), so the session is between runs or
        awaiting its return whenever this runs.

        **And the kiosk session's end** (the kiosk plan's Task 7; the design §5.2 and §5.9, item 1,
        approved by the PI on 2026-12-06): an End naming another session ends nothing; otherwise
        `closed` is written (`kiosk.Kiosk.end`) and the kiosk is no longer open, so `_ended` tells
        the box its number closed. A kiosk has no return to take, so an End carrying a return time
        still ends it, and the idle feed says the time was not recorded."""
        if self.kiosk is not None:
            kiosk = self.kiosk
            if command.session_id not in (None, kiosk.session_id):
                self._refuse("end", command.by, (
                    f"the session open is the kiosk {kiosk.session_id}, not "
                    f"{command.session_id}; nothing was ended"))
                return
            kiosk.end(command.by)
            self.kiosk = None
            if command.returned is not None:
                self.controls.append(_link.Control(kind="note", by=command.by, at=self.wall_now(),
                                                   said=(
                    f"kiosk session {kiosk.session_id} ended; a kiosk session records no return, "
                    f"since none of its animals leaves its cage, so the return time sent with its "
                    f"End ({_printable(command.returned)}) was not recorded")))
                del self.controls[: -_link.CONTROL_HISTORY]
            del kiosk
            gc.collect()
            return
        if self.session is None:
            self._close_stranded(command)
            return
        session = self.session
        unended = self._unended(command)
        if unended is not None:
            self._refuse("end", command.by, unended)
            return
        if self._starting is not None:
            self._starting = None
            self._refuse(
                "start", command.by,
                "the session was ended in the same pass, so the run does not start",
            )
        if session.phase == "between_runs":
            session.end_runs(command.by)
        if command.returned is None:
            return
        try:
            _marks.page_return(
                session, returned=command.returned, confirm=command.confirm, by=command.by
            )
        except _marks.Owed as owed:
            session.question = _link.Question(
                mark="return",
                session_id=session.spec.session_id,
                at=owed.at,
                said=owed.warning,
                answers=owed.answers,
            )
            self._refuse(
                "end",
                command.by,
                f"{owed.warning}. Send it again answering confirm, or with the time "
                f"typed again",
            )
            return
        except (argparse.ArgumentTypeError, Exceeded) as refused:
            self._refuse("end", command.by, str(refused))
            return
        session.close(how="wlx taskd")
        self.session = None
        # The session is a reference cycle (`welfare.Rig`'s docstring): collected here,
        # between sessions, never during a run (the b3a-1 plan, decision 17). **The
        # local goes first**: a collection with it still held frees nothing, and the
        # cycle would wait for an automatic one that could land in the next run.
        del session
        gc.collect()

    def _unended(self, command: _link.EndSession) -> str | None:
        """**Welfare-critical, as `_end`'s first step.** Why an `EndSession` ends nothing
        of the open session, or `None`: it names another session, or it confirms a
        return nobody was asked about (`_unasked`). Asked by `_end`, before anything is
        marked, and by `_Routed` during a run, before anything is stopped -- one rule
        for both, so an End refused before anything is marked never stops this animal's
        run. An End whose return time `_end` refuses later -- one it cannot read, or a
        far one sent unconfirmed, which poses a question -- has stopped the run by then,
        as between runs it has ended them."""
        session = self.session
        if command.session_id not in (None, session.spec.session_id):
            return (
                f"the session open is {session.spec.session_id}, not "
                f"{command.session_id}; nothing was ended"
            )
        if command.confirm is not False:
            return _unasked(
                session.question, "return", session.spec.session_id, command.returned,
                session.wall_now,
            )
        return None

    def _close_stranded(self, command: _link.EndSession) -> None:
        """**Welfare-critical.** A stranded session's return (spec §6.1), checked against
        its recorded departure under `welfare`'s rules (`stranded.restore`), written into
        its own record; a confirm taken only for the question posed (`_unasked`).
        Refused while its record cannot be read or its animal's bounded config is gone
        or will not load -- each with what to do."""
        found = next(
            (s for s in self.stranded if s.session_id == command.session_id), None
        )
        if found is None:
            self._refuse(
                "end",
                command.by,
                "no session is open"
                + (
                    f", and no stranded session is {command.session_id!r}"
                    if command.session_id
                    else "; to record a stranded animal's return, name its session"
                )
                + "; nothing was ended",
            )
            return
        if command.returned is None:
            self._refuse(
                "end", command.by,
                f"give the time {found.subject or 'the animal'} went back into its home cage",
            )
            return
        if command.confirm is not False:
            unasked = _unasked(
                self.question, "return", found.session_id, command.returned, self.wall_now
            )
            if unasked is not None:
                self._refuse("end", command.by, unasked)
                return
        bounds = None
        if found.left_at is not None:
            # **Before any path is built** (fix round 1 of Task 7): the subject is the
            # record's, and `wlx run --subject` takes any text, so `../outside` or an
            # absolute path would make a `bounds.py` outside `--subjects` the code that
            # runs next. An open's own rule, `_folder_name`, applies to it.
            if not _folder_name(found.subject):
                self._refuse(
                    "end",
                    command.by,
                    f"session {found.session_id}'s record names no animal folder: its "
                    f"animal is {found.subject!r}, which is not one folder name under "
                    f"--subjects, so no bounded config is loaded for it and no return can "
                    f"be checked. Repair the record by hand -- the departure row's "
                    f"subject is the animal's folder name -- then restart wlx taskd",
                )
                return
            bounds_path = self.subjects / found.subject / "bounds.py"
            if not bounds_path.is_file():
                self._refuse(
                    "end",
                    command.by,
                    f"{found.subject!r}'s bounded config ({bounds_path}) is needed to "
                    f"check its return against its departure, and it does not exist; "
                    f"restore it",
                )
                return
            try:
                bounds = _load_bounds(bounds_path)
            except (SystemExit, Exception) as broken:  # noqa: BLE001 -- the animal's files are code
                self._refuse(
                    "end",
                    command.by,
                    f"{found.subject!r}'s bounded config ({bounds_path}) is needed to "
                    f"check its return against its departure, and it would not load "
                    f"({type(broken).__name__}: {_sentence(broken)}); repair it",
                )
                return
        try:
            restored = _stranded.restore(
                found, bounds, self.root / found.session_id / XCON_DIRNAME, self.wall_now
            )
            _marks.page_return(
                restored,
                returned=command.returned,
                confirm=command.confirm,
                by=command.by,
                how="the page, after a restart",
            )
        except _marks.Owed as owed:
            self.question = _link.Question(
                mark="return", session_id=found.session_id, at=owed.at,
                said=owed.warning, answers=owed.answers,
            )
            self._refuse(
                "end", command.by,
                f"{owed.warning}. Send it again answering confirm, or with the time typed again",
            )
            return
        except (argparse.ArgumentTypeError, Exceeded) as refused:
            self._refuse("end", command.by, _sentence(refused))
            return
        if self.question is not None and self.question.session_id == found.session_id:
            self.question = None
        self.stranded.remove(found)


def run(args) -> int:
    """`wlx taskd`: load the rig and the allocation, bind the link, and serve until
    interrupted.

    **`--demo DIR`, a demo service** (demo mode §3.1): `--subjects`, `--root` and `--demo-root`
    refused beside it and `--link`'s four endpoints required, each before anything is made; then
    `DIR` made (`demo_folder`) and the four bound endpoints printed on one line, `wlx taskd: --link
    PUB,REP,MARK,GAZE`, flushed, for the process that started it to read (`wlx demo`). Without it,
    `--subjects` and `--root` are required, and **`--demo-root DIR`** names where a demo opened
    here goes, made if absent once the service has taken it. **A rig service holds the rig lock,
    shared, for its life** (`RIG_LOCK`; demo mode's Task 10), taken once its refusals are past and
    before its link binds; while `wlx demo` holds it, it says so and waits for the demo to end.
    **The sync box's flags are refused first where they make no sense** (`_sync_refused`; XC-460):
    any beside `--demo`, a real box without its token file, and the rest. **`--kiosk` asks its USB
    bridge first** (`--bridge`; `_bridge_opened`), refused when its port is missing or its version not
    known, and is then refused for the camera it waits for (`_kiosk_devices`, `KIOSK_WAITS_FOR`),
    before anything else is loaded. **The trial stream's flags are refused, and the rig's key read,
    before the lock is taken or anything binds** (`cli._trial_stream_key`; wl-xlivefeed's plan, Task
    3); the stream itself is opened after the link (`_serve`), so a link refused binds no stream.

    **No start that names an eye tracker fails with a lamp left lit** (XC-958): whatever ends it before
    the service's first pass, but a person's Ctrl-C, the eye tracker is told that the head is free
    (`_go_dark`), since nobody can be asked on a page that is not there; and so it is where the start
    waits, for a demo to end or for longer than the lamp may stay lit with nobody asked, **counted from
    the first start on, whichever starts came between** (`_lamp_time`). **It is told again until it
    confirms**: beside a start that hangs or waits, which goes on as soon as it can; and by one that
    failed, which ends after that, or with a Ctrl-C, or, where no terminal shows it, after `UNSEEN_S`, with
    the exit code `UNCONFIRMED` (`_darkened`)."""
    args.start = start = _Start()
    left = _lamp_time(args)
    late = threading.Timer(left, lambda: start.tracker is None and _go_dark(args))
    late.daemon = True
    if left < math.inf:
        late.start()
    try:
        return _begin(args)
    except KeyboardInterrupt:
        raise
    except BaseException as why:
        late.cancel()
        if _darkened(args, late, why):
            raise
        raise SystemExit(UNCONFIRMED) from why
    finally:
        late.cancel()
        start.over.set()


@dataclasses.dataclass
class _Start:
    """How far a start has come: the service's `xgaze.Tracker`, once it is made (`args.start`)."""

    tracker: "_xgaze.Tracker | None" = None
    #: What darkens while the start waits for a demo to end.
    waiting: threading.Thread | None = None
    #: The program, or this start of it, has ended: nothing darkens for it any more.
    over: threading.Event = dataclasses.field(default_factory=threading.Event)
    #: The eye tracker was told that the head is free, and has not confirmed it (`_go_dark`).
    owed: bool = False


class _Making:
    """**Held while an eye tracker is being taken**, so that a start that goes on after all waits for its
    own darkening (`_go_dark`, on another thread) instead of taking it for another `wlx taskd`; and
    `wanted`, which tells that darkening to let go at once: the service's own tracker goes on with it."""

    def __init__(self) -> None:
        self.lock, self.wanted = threading.Lock(), False

    def __enter__(self) -> None:
        self.wanted = True
        self.lock.acquire()

    def __exit__(self, *_fault) -> None:
        self.wanted = False
        self.lock.release()


_TRACKER_MADE = _Making()

#: How long a start that failed goes on telling an eye tracker that does not confirm, where no terminal
#: shows that it does (a service, a log): an engineering default. The next start tells it again.
UNSEEN_S = 60.0
#: The exit code of one that ended so: the eye lamp may still be on.
UNCONFIRMED = 4

#: What a person at the terminal reads while the eye tracker has not confirmed; and how to go on.
_LAMP_OWED = "The eye lamp may still be on, and the eye tracker does not confirm that it is off."
_NOT_KEPT = ("But the disk has not taken that yet: if it never does, the next start asks about the lamp, or tells "
             "the eye tracker again.")
_PULL = "If the lamp is on: pull the eye box's plug. To work without the eye tracker:"
_GO_ON = f"{_PULL} press Ctrl-C, then start without --eye-tracker."


def _seen() -> bool:
    """Whether a terminal shows what this program says."""
    try:
        return sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


def _darkened(args, late: threading.Thread, why: BaseException) -> bool:
    """**A start that failed sees to the lamp before it ends** (`run`): what darkens already is waited for,
    then `_go_dark`. Whether it may end as it failed: not where it stopped by itself, after `UNSEEN_S` with
    no terminal, and the eye tracker had not confirmed. The last word on the disk stays "not confirmed"."""
    start = args.start
    unseen = None if _seen() else time.monotonic() + UNSEEN_S

    def wait(thread: threading.Thread) -> None:
        while thread.is_alive():
            thread.join(0.05)
            if unseen is not None and time.monotonic() >= unseen:
                start.over.set()
                return thread.join(2 * _eyelamp.REPEAT_S)  # Its last word is given time to reach the disk.

    thread = late
    try:
        for thread in [late] + ([] if start.waiting is None else [start.waiting]):
            if thread.is_alive():  # It has the tracker's lock.
                _tell(f"wlx taskd did not start: {_why_not(why)}")
                wait(thread)
        if (start.tracker is None or not start.tracker.begun) and not start.over.is_set():
            thread = threading.Thread(target=_go_dark, args=(args, "did not start", why), daemon=True,
                                      name="wlx failed start darkens")
            thread.start()
            wait(thread)
    except KeyboardInterrupt:  # What ended the start is raised all the same.
        start.over.set()
        if thread.is_alive():
            thread.join(2 * _eyelamp.REPEAT_S)
        return True
    if not start.over.is_set() or not (start.owed or thread.is_alive()):
        return True
    _tell(f"{_LAMP_OWED} Not tried any more after {UNSEEN_S:g} s, and wlx taskd ends (exit code {UNCONFIRMED}); its "
          f"next start with the eye tracker tells it again. {_PULL} start without --eye-tracker.")
    return False


def _why_not(why: BaseException) -> str:
    """What ended a start, as it would be read: a refusal is a sentence already."""
    return str(why) if isinstance(why, SystemExit) else _said(why)


def _tell(said: str) -> None:
    """One line on this terminal, if there still is one: what darkens never ends for the lack of it."""
    try:
        print(f"taskd: {said}", file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


def _lamp_time(args) -> float:
    """**How long this start may go on before it darkens what our last word left lit** (`xgaze.time_left`),
    `math.inf` for ever: no limit is set, no eye tracker is named, or the one named is not to be told
    (`_go_dark`). A limit that is no time is refused later on, which darkens too."""
    limit = getattr(args, "eye_lamp_limit", None) or _eyelamp.UNASKED_S
    if getattr(args, "eye_tracker", None) is None or not limit > 0:
        return math.inf
    try:
        return _xgaze.time_left(_xgaze.named(args.eye_tracker), limit)
    except (_eyelamp.TrackerTaken, _xgaze.Unwired):
        return math.inf
    except Exception:  # noqa: BLE001 -- no telling, so no time is left
        return 0.0


def _go_dark(args, how: str = "has not started yet", failed: BaseException | None = None) -> None:
    """**The eye tracker told that the head is free, by a start that cannot ask anybody** (`run`), **again
    and again until it confirms that the eye lamp is off** (`eyelamp.Gate.goes_on`), or this start is over,
    or the service itself takes the tracker, which goes on with it. Said on this terminal once, and once
    more if it is confirmed late; `failed`: what ended the start, said if it is not confirmed yet. Nothing is sent
    where another `wlx taskd` uses it, whose session it is, nor to one that cannot be reached by its name,
    nor where this computer's own last word left no lamp lit (`eyelamp.Gate.no_start`): what is lit then
    may be another computer's."""
    if getattr(args, "eye_tracker", None) is None:
        return
    start, late = args.start, False
    over, then = start.over, "" if failed is None else f" Why it did not start: {_why_not(failed)}"

    def stop() -> bool:
        return _TRACKER_MADE.wanted or over.is_set()

    while True:
        with _TRACKER_MADE.lock:
            if stop():
                return
            tracker = None
            try:
                tracker = _xgaze.Tracker(_xgaze.named(args.eye_tracker), wall=time.time)
                off = tracker.no_start(stop)
                if off is False and not stop():
                    if not late:
                        _tell(f"wlx taskd {how}, so the eye tracker was told that the head is free. "
                              f"{_LAMP_OWED} Trying again every second. {_GO_ON}{then}")
                    late = start.owed = True
                    off = tracker.goes_on(stop)
                if off:
                    start.owed = False
                    said = ("the eye tracker has confirmed it now. The eye lamp is off." if late else
                            f"wlx taskd {how}, so the eye tracker was told that the head is free. "
                            f"The eye lamp is off.")
                    # Said with the word that says so on the disk: what ends then leaves nothing in doubt.
                    _tell(said if tracker.kept(stop) or stop() else f"{said} {_NOT_KEPT}")
                return
            except (_eyelamp.TrackerTaken, _xgaze.Unwired):
                return
            except Exception as broken:  # noqa: BLE001 -- tried again: the start's own fault is what is raised
                if not late:
                    _tell(f"the eye tracker could not be told that the head is free ({_fault(broken)}). "
                          f"{_LAMP_OWED} Trying again. {_GO_ON}{then}")
                late = start.owed = True
            finally:
                if tracker is not None:
                    tracker.gone()
                    with contextlib.suppress(Exception):  # Nothing of it reaches the tracker late.
                        tracker.wire.renew()
        over.wait(_eyelamp.DARK_AGAIN_S)


def _begin(args) -> int:
    """`run`'s own, once it is seen to that no start leaves a lamp lit."""
    # A missing rig or allocation is a sentence here, as in `check` and `run` (XC-145).
    # `--subjects` and `--tasks` are held to being folders in `_run`; `--bounds` is
    # not a flag of this command (its animals' own are loaded by `Service._open`).
    _cli._require_file(args.rig, "--rig")
    _cli._require_file(args.allocation, "--allocation")
    _bridge_refused(args)
    if args.kiosk:
        port = None if getattr(args, "bridge", None) is None else _bridge_opened(args)
        with contextlib.ExitStack() as held:
            if port is not None:
                held.callback(port.close)
            devices = _kiosk_devices(args)
            if port is None:
                raise SystemExit("refused: --kiosk names no USB bridge (--bridge PATH), through which "
                                 "it strobes its events and gives water. Nothing was loaded or made")
            return _run(args, {**devices, "bridge": port,
                               "kiosk_pictures": getattr(args, "kiosk_pictures", None)})
    return _run(args)


def _kiosk_devices(args) -> dict:
    """**A kiosk computer's camera and touch panel, as `Service` takes them** (`identity`, `panel`).
    Refused today (`refuse_kiosk`, `KIOSK_WAITS_FOR`): no camera form can be built until
    `identity.Hardware` is, and the flags naming the panel and the dose calibration come with it."""
    refuse_kiosk("wlx taskd --kiosk", KIOSK_WAITS_FOR)


#: The USB bridge's flags and the camera's pictures', as `(flag, args name)`: a kiosk's alone.
BRIDGE_FLAGS = (("--bridge", "bridge"), ("--bridge-answer-timeout", "bridge_answer_timeout"),
                ("--kiosk-pictures", "kiosk_pictures"))


def _bridge_refused(args) -> None:
    """**The USB bridge's flags, refused where they make no sense**, before anything is made: either
    without `--kiosk`, a timeout with no bridge to time, and one that is no number of seconds."""
    given = [flag for flag, name in BRIDGE_FLAGS if getattr(args, name, None) is not None]
    if given and not args.kiosk:
        raise SystemExit(f"refused: {' and '.join(given)} {'is' if len(given) == 1 else 'are'} a "
                         f"kiosk's, beside --kiosk alone. Nothing was made")
    timeout = getattr(args, "bridge_answer_timeout", None)
    if timeout is None:
        return
    if getattr(args, "bridge", None) is None:
        raise SystemExit("refused: --bridge-answer-timeout bounds a USB bridge's answers, and no "
                         "--bridge is named. Nothing was made")
    if not math.isfinite(timeout) or timeout <= 0.0:
        raise SystemExit(f"refused: --bridge-answer-timeout {timeout:g} is not a number of seconds "
                         f"above 0. Nothing was made")


def _bridge_opened(args) -> _bridge.Port:
    """**The USB bridge `--bridge` names, open and its heartbeat running** (`bridge.Port`), said on
    one line; refused in a sentence when its port is missing, it does not answer, or it speaks a
    protocol version wl-xcon does not know."""
    given = getattr(args, "bridge_answer_timeout", None)
    try:
        port = _bridge.Port(args.bridge,
                            answer_s=_bridge.ANSWER_S if given is None else given).open()
    except _bridge.Refused as refused:
        raise SystemExit(f"refused: {_printable(str(refused))}. Nothing was loaded or made") from None
    device = port.device
    print(f"wlx taskd: USB bridge at {_printable(str(port.path))}: board "
          f"{_printable(str(device['serial'] or 'of unknown serial number'))}, revision "
          f"{device['board_rev']}, firmware {device['fw']}, protocol {device['proto']}; an answer "
          f"later than {port.answer_s:g} s is a fault"
          + (" (default, unmeasured)" if given is None else ""), flush=True)
    return port


def _run(args, kiosk_parts: dict | None = None) -> int:
    """`run`'s own, a kiosk's devices and its open bridge in `kiosk_parts`."""
    demo_kiosk = getattr(args, "demo_kiosk", None)
    kiosk_task = getattr(args, "demo_kiosk_task", None)
    if (demo_kiosk is not None or kiosk_task is not None) and args.demo is None:
        raise SystemExit("refused: --demo-kiosk and --demo-kiosk-task are a demo kiosk's, beside "
                         "--demo alone (wlx demo --kiosk starts one). Nothing was made")
    if (demo_kiosk is None) != (kiosk_task is None):
        raise SystemExit("refused: a demo kiosk names its animals (--demo-kiosk) and their task "
                         "(--demo-kiosk-task), both or neither. Nothing was made")
    if demo_kiosk is not None:
        refused = demo_kiosk_refused(demo_kiosk, kiosk_task, args.tasks)
        if refused is not None:
            raise SystemExit(f"refused: {refused}. Nothing was made")
    eye_name = getattr(args, "eye_source", None)
    if eye_name is not None:
        # **A source's name is read before anything is made** (`eye.source_address`); a demo's gaze
        # is the mouse and a kiosk's lanes read none, so beside either it is refused.
        if args.demo is not None or kiosk_parts or demo_kiosk is not None:
            raise SystemExit("refused: --eye-source is a rig service's gaze; a demo's is the mouse "
                             "and a kiosk's lanes read none. Nothing was made")
        try:
            _eye.source_address(eye_name)
        except _eye.BadSource as bad:
            raise SystemExit(f"{bad}. Nothing was made") from None
    _tracker_refused(args, beside=args.demo is not None or bool(kiosk_parts)
                     or demo_kiosk is not None)
    rig = _load_rig(args.rig)
    allocation = _load_allocation(args.allocation)
    demo = args.demo
    _sync_refused(args)
    if demo is not None:
        beside = [flag for flag, given in (("--subjects", args.subjects), ("--root", args.root),
                                           ("--demo-root", args.demo_root)) if given is not None]
        if beside:
            raise SystemExit(
                f"refused: --demo makes its own folder, holding the reference animal alone, so "
                f"{' and '.join(beside)} cannot be given beside it: a demo service reaches no real "
                f"animal's files and no rig's data. Nothing was made"
            )
    else:
        missing = [flag for flag, given in (("--subjects", args.subjects), ("--root", args.root))
                   if given is None]
        if missing:
            raise SystemExit(
                f"refused: {' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} "
                f"required, but beside --demo, which makes its own"
            )
    for flag, folder in (() if demo is not None else (("--subjects", args.subjects),)) + (
            ("--tasks", args.tasks),):
        if not folder.is_dir():
            raise SystemExit(f"refused: {flag} {folder} is not a folder")
    parts = args.link.split(",")
    if len(parts) not in (2, 3, 4):
        raise SystemExit(
            f"--link expects PUB,REP, PUB,REP,MARK or PUB,REP,MARK,GAZE (two to four "
            f"comma-separated endpoints), got {args.link!r}"
        )
    if demo is not None and len(parts) != 4:
        raise SystemExit(
            "refused: --demo needs --link's four endpoints, PUB,REP,MARK,GAZE: the fourth is "
            "where its page's pointer reports arrive, so with none no page could steer it. "
            "Nothing was made"
        )
    # **The trial stream's flags, and the rig's key read, before anything is made or bound**
    # (wl-xlivefeed's plan, Task 3): a key that will not read is a sentence naming its file now.
    stream_key = _cli._trial_stream_key(args, parts)
    if demo is not None:
        return _serve(args, rig, allocation, parts, stream_key)
    # **A rig service holds the rig lock for its life** (`RIG_LOCK`; demo mode §5 item 3), shared,
    # so `wlx demo` is refused beside it; while a demo holds it, this one says so and waits for the
    # demo to end rather than serving beside it, since its frames would share the processor.
    held = lock_rig(exclusive=False)
    if held is None:
        print(
            f"wlx taskd: a demo runs on this computer (wlx demo holds {rig_lock()}); this rig "
            f"service starts once it ends -- Ctrl-C at the demo's terminal ends it",
            file=sys.stderr, flush=True,
        )
        # For as long as it waits nobody can be asked how the head is. Beside it, once the first try is over.
        args.start.waiting = threading.Thread(target=_go_dark, args=(args,), daemon=True,
                                              name="wlx start darkens")
        args.start.waiting.start()
        args.start.waiting.join(_eyelamp.NO_START_S + _eyelamp.REPEAT_S)
        try:
            held = lock_rig(exclusive=False, wait=True)
        except KeyboardInterrupt:
            print("taskd: interrupted", file=sys.stderr)
            return 130
    try:
        return _serve(args, rig, allocation, parts, stream_key, kiosk_parts)
    finally:
        os.close(held)


def _tracker_refused(args, beside: bool) -> None:
    """**`--eye-tracker`'s refusals, before anything is made**: beside a demo or a kiosk, an address,
    which cannot be reached yet (`xgaze.named`), and a wait that is no time."""
    named = getattr(args, "eye_tracker", None)
    waits = [(flag, getattr(args, name, None)) for flag, name in (
        ("--eye-tracker-state-timeout", "eye_tracker_state_timeout"),
        ("--eye-tracker-reply-timeout", "eye_tracker_reply_timeout"),
        ("--eye-lamp-limit", "eye_lamp_limit"))]
    if named is None:
        for flag, value in waits:
            if value is not None:
                raise SystemExit(f"refused: {flag} is given with no --eye-tracker. Nothing was made")
        return
    if beside:
        raise SystemExit("refused: --eye-tracker is a rig service's; a demo lights no lamp and a "
                         "kiosk has no eye tracker. Nothing was made")
    try:
        _xgaze.named(named)
    except _xgaze.Unwired as unwired:
        raise SystemExit(f"refused: {unwired}. Nothing was made") from None
    for flag, value in waits:
        unlimited = flag == "--eye-lamp-limit" and value == math.inf
        if value is not None and not (math.isfinite(value) and value > 0 or unlimited):
            raise SystemExit(f"refused: {flag} is a time in seconds, above 0"
                             + (", or none" if flag == "--eye-lamp-limit" else "") + ". Nothing was made")


def _say_started(service: Service, link, demo, defaulted: tuple = (),
                 stream_file=None, unstreamed: bool = False) -> None:
    """**`wlx taskd`'s startup lines**, each flushed (the whole-build review's M6): where it
    publishes, its demo folder, its trial stream, or why a kiosk's service opened none of the one it
    was asked for (`unstreamed`), the sync box (`_say_sync_box`, the bounds in `defaulted` labeled),
    each stranded session, each record in the demo folder that is no demo (its re-review, N2) and
    a refused calibration. Said inside `_serve`'s `try` (XC-512): the
    first line is the one a supervisor or a test waits for, and a Ctrl-C taken while the rest are
    said -- the demo folder read for them -- is an interrupt like any, not an uncaught
    `KeyboardInterrupt`."""
    if demo is not None:
        print(
            f"wlx taskd: --link {link.pub_endpoint},{link.rep_endpoint},"
            f"{link.mark_endpoint},{link.gaze_endpoint}",
            flush=True,
        )
    else:
        # Each startup line flushed (the whole-build review's M6), as a demo service's is: a
        # terminal or a supervisor reading the service's output sees them as it starts.
        print(
            f"wlx taskd: publishing on {link.pub_endpoint}, commands on "
            f"{link.rep_endpoint}"
            + (f", marks on {link.mark_endpoint}" if link.mark_endpoint else "")
            + (f", pointer reports on {link.gaze_endpoint}" if link.gaze_endpoint else ""),
            flush=True,
        )
        if service.demo_root is not None:
            print(f"  demos: written under {service.demo_root}, apart from --root",
                  flush=True)
    if not isinstance(service.trial_stream, trialstream.Off):
        # After the first line, which a demo's starter reads alone (`wlx demo`).
        print(f"  trial stream: {_cli._trial_stream_words(service.trial_stream, stream_file)}",
              flush=True)
    elif unstreamed:
        print(f"  trial stream: {KIOSK_UNSTREAMED}", flush=True)
    _say_sync_box(service, defaulted)
    if service.lamp_left:
        print(f"taskd: {service.lamp_left} {_xgaze.LEFT_DO}", file=sys.stderr, flush=True)
    if service.tracker is not None:
        print(f"  eye tracker: {service.tracker.wire.address}"
              + (", which lights no lamp and watches none"
                 if service.tracker.wire.address == "simulated" else ""), flush=True)
        limit = service.tracker.permission.unasked_s
        print("  eye lamp: after a restart of wlx taskd it may stay on "
              + ("until somebody says how the head is, with no limit" if math.isinf(limit) else
                 f"for {limit:g} s with nobody saying that the head is still fixed"), flush=True)
    for found in service.stranded:
        print(
            f"  stranded: session {found.session_id} "
            f"({found.subject or 'record unreadable'}); no session opens until its "
            f"return is recorded",
            flush=True,
        )
    held = {found.session_id: found for found in service.stranded_astray}
    for session_id, subject in ([] if service.demo_root is None
                                else _not_demos(service.demo_root)):
        # **Warned, never refused** (the whole-build review's I1; the PI's warnings over
        # refusals, 2026-10-11), **every start, stranded or not** (its re-review, N2): the
        # service starts, holding a stranded one as the session it is.
        found = held.get(session_id)
        animal = (found.subject if found is not None else subject) or "record unreadable"
        then = ("It is held as the stranded session it is; once its return is recorded, move "
                "it out" if found is not None else "Move it out")
        print(
            f"  warning: the demo folder {service.demo_root} holds session {session_id} "
            f"({animal}), which is no demo: a demo is testmonk's, its config.json saying "
            f"demo, and a demo folder holds demos alone. Its folder is "
            f"{service.demo_root / session_id}. {then} of {service.demo_root}, or name "
            f"another folder as --demo-root",
            flush=True,
        )
    for found in service.stranded_demos:
        print(
            f"  stranded demo: session {found.session_id} in the demo folder; no demo opens "
            f"until its return is recorded, and it holds up no other session",
            flush=True,
        )
    if service.calibration_refused:
        # Said where the operator started it (the second review's Minor 12), whole: the
        # open's warning quotes it cut (XC-352's E1). Through `_printable`, as the console
        # prints it: the sentence quotes the record's path and what its loader said.
        print(
            f"  calibration: {_printable(service.calibration_refused)}; sessions run on the "
            f"default calibration, the sRGB standard, with a warning, until the record is "
            f"repaired and wlx taskd started again",
            flush=True,
        )


def _say_sync_box(service: Service, defaulted: tuple) -> None:
    """**The sync box on `wlx taskd`'s startup lines** (XC-460; the sync box client's design §3,
    §5): which box, a real one's token file (its path, never its contents) and its four bounds,
    "(default, unmeasured)" beside each flag in `defaulted`; then **one `GET /session`**, its answer
    said. **Never a refusal**: a box that cannot be asked is a warning line and the service serves,
    so a stranded session's return can still be recorded. A session the box holds that is not
    stranded here is warned of: its close was missed, and the next open closes it (§3). A demo
    service and a rig naming no box ask nothing."""
    box = service.sync_box
    if service.demo_service:
        print("  sync box: none; a demo never asks one, its number its own", flush=True)
        return
    if isinstance(box, syncbox.Absent):
        print("  sync box: none named (--sync-box), so every real session's open is refused: a "
              "session's number comes only from the box", flush=True)
        return
    address = _printable(str(box.address))
    if isinstance(box, syncbox.Simulated):
        print("  sync box: simulated, in this process (--sync-box simulated): numbers minted one "
              "above this rig's own folders, for tests and development; no real box is asked",
              flush=True)
    elif isinstance(box, syncbox.Http):
        print(f"  sync box: {address}, its token read from {_printable(str(box.token_file))} at "
              f"each open and close", flush=True)
        print("  sync box settings: " + ", ".join(
            f"{flag} {getattr(box, keyword):g}{unit}"
            + (" (default, unmeasured)" if flag in defaulted else "")
            for flag, _, keyword, _, unit in SYNC_BOUNDS), flush=True)
    else:
        print(f"  sync box: {address}", flush=True)
    try:
        current = box.current()
    except syncbox.Refused as refused:
        print(f"  warning: the sync box at {address} could not be asked which session is open: "
              f"{_printable(refused.sentence)}; wlx taskd serves on, and each open asks the box "
              f"again", flush=True)
        return
    if current.session_id is None:
        print("  sync box: no session open on it", flush=True)
        return
    held = _printable(current.session_id)
    since = f" (opened {_printable(str(current.opened_at))})" if current.opened_at else ""
    if any(found.session_id == current.session_id for found in service.stranded):
        print(f"  sync box: session {held} open on it{since}, the session stranded here",
              flush=True)
    else:
        print(f"  warning: the sync box at {address} holds session {held} open{since}, which this "
              f"rig has no stranded session for: its close was missed, and the next open here "
              f"closes it", flush=True)


def _host_port(text: str) -> tuple[str, int] | None:
    """`HOST:PORT` as `(host, port)`, the host bracketed for IPv6 or not, the port ASCII digits 1
    to 65535; `None` for anything else, a host no resolver takes among it (the whole-build review's
    M1: one the IDNA codec refuses, as a label over 63 characters or an empty one, which the
    resolver would raise as no `OSError`)."""
    host, colon, port = text.rpartition(":")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if (not colon or not host or not port.isascii() or not port.isdigit()
            or not 0 < int(port) < 65536
            or any(ch.isspace() or not ch.isprintable() for ch in host)):
        return None
    try:
        host.encode("idna")
    except UnicodeError:
        return None
    return host, int(port)


def _sync_given(args) -> list[str]:
    """The sync box's flags given on `args`, in `SYNC_FLAGS`' order."""
    return [flag for flag, name in SYNC_FLAGS if getattr(args, name, None) is not None]


def _sync_refused(args) -> None:
    """**The sync box's flags, refused where they make no sense** (XC-460; the sync box client's
    design §4, §5), each before anything is made: any beside `--demo` (a demo never asks a box);
    `--sync-box` neither `HOST:PORT` nor `simulated`; a real box without `--sync-token-file`; a
    token file beside `simulated` or no box; a bound beside no real box, which would bound nothing
    (my call); and a bound that is no bound -- a timeout not above 0, a gap below 0, either not
    finite, fewer than one attempt. **And `simulated` beside a kiosk's USB bridge** (the sync box
    client's design §4: "The day `wlx taskd` gains a real card or pump, `simulated` is refused
    beside it"): real words and real water never run on a number no box holds. A rig's own card,
    which waits on XC-063, is to be refused here too (XC-627)."""
    given = _sync_given(args)
    if args.demo is not None:
        if given:
            raise SystemExit(
                f"refused: {' and '.join(given)} cannot be given beside --demo: a demo never asks "
                f"a sync box, its number its own (demo-YYYYMMDD-HHMMSS). Nothing was made"
            )
        return
    named = getattr(args, "sync_box", None)
    simulated = named == "simulated"
    if simulated and getattr(args, "bridge", None) is not None:
        raise SystemExit("refused: --sync-box simulated gives a session's number from this process, "
                         "and --bridge strobes real events and gives real water, so a kiosk on it "
                         "takes its numbers from a real box (--sync-box HOST:PORT)")
    if named is not None and not simulated and _host_port(named) is None:
        raise SystemExit(
            f"refused: --sync-box takes HOST:PORT, a port 1 to 65535, or simulated, not "
            f"{_printable(repr(named))}; HOST is a name whose every label is 1 to 63 characters, "
            f"or an IP address, best, since it needs no lookup"
        )
    real = named is not None and not simulated
    elsewhere = ("--sync-box simulated answers in this process" if simulated
                 else "no --sync-box is named")
    if getattr(args, "sync_token_file", None) is not None and not real:
        raise SystemExit(
            f"refused: --sync-token-file is a real box's, and {elsewhere}, so nothing would "
            f"read it"
        )
    if real and getattr(args, "sync_token_file", None) is None:
        raise SystemExit(
            f"refused: --sync-box {_printable(named)} is a real box, and its token file is "
            f"required: --sync-token-file PATH, a copy of the box's own"
        )
    for flag, name, _, _, _ in SYNC_BOUNDS:
        value = getattr(args, name, None)
        if value is None:
            continue
        if not real:
            raise SystemExit(f"refused: {flag} bounds a real box's exchanges, and {elsewhere}, so "
                             f"it would bound nothing")
        if name == "sync_attempts":
            if value < 1:
                raise SystemExit(f"refused: {flag} {value} is not a whole number, 1 or more")
        elif not math.isfinite(value) or (value < 0 if name == "sync_retry_gap" else value <= 0):
            needs = "0 or above" if name == "sync_retry_gap" else "above 0"
            raise SystemExit(f"refused: {flag} {value:g} is not a number of seconds, {needs}")


def _sync_box(args, root: Path, wall_clock: Callable[[], float]):
    """**The box `args` name**, its flags past `_sync_refused`: `syncbox.Http` with each bound
    given or its default (`SYNC_BOUNDS`), `syncbox.Simulated` minting above `root` on `wall_clock`,
    or `syncbox.Absent`."""
    named = getattr(args, "sync_box", None)
    if named is None:
        return syncbox.Absent()
    if named == "simulated":
        return syncbox.Simulated(root, wall_clock)
    host, port = _host_port(named)
    bounds = {keyword: default if getattr(args, name, None) is None else getattr(args, name)
              for _, name, keyword, default, _ in SYNC_BOUNDS}
    return syncbox.Http(host, port, args.sync_token_file, **bounds)


def _serve(args, rig: Rig, allocation: Allocation, parts: list, stream_key=None,
           kiosk_parts: dict | None = None) -> int:
    """`run`'s own, once its refusals are past and, for a rig service, the rig lock is held: the
    link bound, then the trial stream with `stream_key` (`trialstream.Off()` without one), so a
    link refused binds no stream; the service built, and served until interrupted, the stream
    closed with the link. **A kiosk's service opens no stream** (`KIOSK_UNSTREAMED`; the merge
    review's M3), and says so where it was asked for one."""
    demo = args.demo
    unstreamed = stream_key is not None and (
        bool(kiosk_parts) or getattr(args, "demo_kiosk", None) is not None)
    if unstreamed:
        stream_key = None
    pub, rep, *more = parts
    try:
        link = _link.ZmqLink(
            pub, rep, more[0] if more else None, more[1] if len(more) > 1 else None,
            allow_remote=args.link_allow_remote,
        )
    except _link.RemoteBindRefused as refused:
        raise SystemExit(str(refused)) from refused
    with link, contextlib.ExitStack() as held:
        stream = held.enter_context(_cli._open_trial_stream(args, stream_key))
        if stream_key is not None:
            # Registered after the stream, so said before it closes (the review of 2026-12-06, M6).
            held.callback(lambda: print(
                f"  trial stream: {_cli._trial_stream_closing_words(stream)}", flush=True))
        subjects, root = (args.subjects, args.root) if demo is None else demo_folder(demo)
        eye_name = getattr(args, "eye_source", None)
        # **Closed as the service ends**, its thread joined and its socket freed (`eye.Newest`).
        eye_source = None if eye_name is None else held.enter_context(
            contextlib.closing(_eye.named(eye_name)))
        # The simulated box reads the service's own wall (`Service.wall_now`), bound once it exists.
        service = None
        box = _sync_box(args, root, lambda: service.wall_now())
        kiosk_parts = kiosk_parts or {}
        tracker = getattr(args, "eye_tracker", None)
        tracker = None if tracker is None else _xgaze.named(tracker)
        stand_in = False
        if getattr(args, "demo_kiosk", None) is not None:
            # **A demo kiosk's service** (the kiosk plan's Task 13): its animals demo subjects in
            # the demo's folder, the page's mouse its keys and its touch panel, in direct view on
            # the stand-in housings where the rig's are unmeasured (demo mode §3.6).
            rig, stand_in, kiosk_parts = demo_kiosk_parts(
                link, rig, subjects, args.demo_kiosk, args.demo_kiosk_task, args.tasks)
        service = Service(
            rig=rig,
            rig_path=str(args.rig),
            subjects=subjects,
            tasks=args.tasks,
            allocation=allocation,
            allocation_path=str(args.allocation) if args.allocation else "",
            root=root,
            link=link,
            demo_service=demo is not None,
            demo_root=args.demo_root,
            display=display_for(getattr(args, "display", "noop"), rig),
            sync_box=box,
            **kiosk_parts,
            trial_stream=stream,
            eye_source=eye_source,
            eye_source_name=eye_name or "",
            eye_tracker=tracker,
            eye_tracker_bounds={keyword: value for keyword, value in (
                ("state_s", getattr(args, "eye_tracker_state_timeout", None)),
                ("reply_s", getattr(args, "eye_tracker_reply_timeout", None)),
                ("unasked_s", getattr(args, "eye_lamp_limit", None))) if value is not None},
        )
        service.stand_in_housings = stand_in
        args.start.tracker = service.tracker
        if service.tracker is not None:
            held.callback(service.tracker.gone)
            # *The head is released* and End, heard on a thread of their own, in a trial too.
            held.enter_context(contextlib.closing(
                _xgazelink.Listener(service.tracker, link.rep_endpoint)))
        if args.demo_root is not None:
            try:
                args.demo_root.mkdir(parents=True, exist_ok=True)
            except OSError as why:
                raise SystemExit(
                    f"refused: --demo-root {_printable(str(args.demo_root))} cannot be made a "
                    f"folder: {why.strerror}"
                ) from why
        try:
            _say_started(service, link, demo, defaulted=tuple(
                flag for flag, name, *_ in SYNC_BOUNDS if getattr(args, name, None) is None),
                stream_file=getattr(args, "trial_stream_key", None), unstreamed=unstreamed)
            service.serve(threading.Event())
        except KeyboardInterrupt:
            open_session = service.session is not None
            service.shutdown()
            service.tracker_left()
            print(
                "taskd: interrupted -- the session was open, and the return to the cage "
                "was not recorded; the next start finds it stranded"
                if open_session
                else "taskd: interrupted",
                file=sys.stderr,
            )
            return 130
        except BaseException as fault:
            # **Any other way out says why too** (fix round 1 of Task 7): a fault with a
            # session open is recorded as the reason its return was not, then goes on to
            # the caller unchanged. A kill (SIGTERM, SIGKILL) writes nothing, and the
            # missing row is the signal, as for `wlx run`. **Said through `_said`**
            # (XC-291): a fault whose own `str()` raised here, before `shutdown` was called,
            # skipped the rows that make the next start find the session stranded.
            # **A kiosk open is shut down too** (the final review, M3), so the water rows a full disk
            # left kept are written and its log says why it stopped (`kiosk.Kiosk.stopped`).
            in_session, kiosk = service.session is not None, service.kiosk
            if in_session or kiosk is not None:
                service.shutdown(
                    f"wlx taskd stopped on a fault with the session open: {_said(fault)}"
                )
                left = ("the session was open, and the return to the cage was not recorded; the "
                        "next start finds it stranded" if in_session else
                        f"kiosk session {kiosk.session_id} was open; the next start resumes it")
                print(f"taskd: stopped by {_type_name(fault)} -- {left}", file=sys.stderr)
            service.tracker_left()
            raise
    return 0
