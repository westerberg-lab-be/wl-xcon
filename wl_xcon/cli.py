"""`wlx` — the command line.

`wlx check` is the reason this exists. The load-time checks were reachable only
from tests, which meant the guardrail that refuses a malformed task could not
actually be run against one by a person, in CI, or by whatever tool eventually
loads tasks on a rig. A check nobody can invoke is a test, not a guardrail.
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import sys
import threading
import time
import unicodedata
from contextlib import ExitStack, nullcontext
from datetime import date
from pathlib import Path

from wl_xcon import actor as actors
from wl_xcon import animals as _names
from wl_xcon import handoff
from wl_xcon import hostclock as _hostclock
from wl_xcon import link as _link
from wl_xcon import marks as _marks
from wl_xcon import sizes as _sizes
from wl_xcon import trialstream as _trialstream
from wl_xcon import warnlist
from wl_xcon.marks import TIME_FORMATS as _TIME_FORMATS
from wl_xcon.marks import clock_or_now as _clock_or_now
from wl_xcon.marks import clock_time as _wall_clock_time
from wl_xcon.bounds import Bounds, Exceeded, _finite
from wl_xcon.check import check_task, impossible, in_reach, unplaced, unpooled, unstarted
from wl_xcon.findings import SESSION_KINDS
from wl_xcon.review import position_words
from wl_xcon.review import render_task as render_review
from wl_xcon.codes import PROVISIONAL, Allocation
from wl_xcon.geometry import NOMINAL_HALF_IPD_CM, VIEWS, Geometry, Rig, SubjectSettings
from wl_xcon.library import LoadedTask
from wl_xcon.library import PartFailed as _PartFailed
from wl_xcon.library import library_root as _library_root
from wl_xcon.library import run_scoped as _run_scoped
from wl_xcon.photometry import SRGB, Calibration, read_calibration
from wl_xcon.actor import Actor, Box
from wl_xcon.task import Block, Condition, Task, Trial
from wl_xcon.variation import expanded
from wl_xcon.viewport import viewports as _viewports
from wl_xcon.welfare import Deployment


def checkout_tasks() -> Path:
    """**The checkout's `tasks/` folder**, beside the `wl_xcon` package this `wlx` runs from:
    where a demo's reference animal's files are copied from (`service.demo_folder`; demo mode
    §3.1). Refused, saying why, when there is none -- a `wlx` installed without its repository --
    since the files it holds are not part of the package."""
    tasks = Path(__file__).resolve().parents[1] / "tasks"
    if not tasks.is_dir():
        raise SystemExit(
            f"refused: this wlx runs from {_printable(str(tasks.parent))}, which has no tasks/ "
            f"folder: a demo copies its reference animal's files from the repository's own, so it "
            f"runs from a checkout of wl-xcon"
        )
    return tasks


def _require_file(path: Path | None, name: str) -> None:
    """Say a file named on the command line that is not there in a refusal sentence, never a
    `FileNotFoundError` traceback (XC-145, in part): `name` is the flag, or `task`. Called by
    `main` before it loads what the flag names. **`--bounds` is not among them**: its loader is
    the bounded-config loader, welfare-critical, and how it fails is for the PI's welfare review
    (XC-145's remaining line)."""
    if path is None:
        return
    shown = _printable(str(path))
    if path.is_dir():
        raise SystemExit(f"refused: {name} {shown} is a directory, not a file")
    if not path.exists():
        raise SystemExit(f"refused: {name} {shown}: no such file")
    try:
        with open(path, "rb"):
            pass
    except OSError as why:
        raise SystemExit(f"refused: {name} {shown} cannot be read: {why.strerror}") from why


# --- The trial stream (wl-xlivefeed's plan, Task 3) ------------------------------------------------

#: `--trial-stream-hwm`'s default: lines ZeroMQ holds for one reader that falls behind before it
#: drops newer ones. A choice, unmeasured.
TRIAL_STREAM_HWM = 1000

#: What `--trial-stream` exposes and to whom (the plan's Call 7, as the PI's "Require a key" and
#: the separate-keys ruling of 2026-12-06 replace its "no authentication"), said in both commands'
#: help.
TRIAL_STREAM_HELP = (
    "publish each trial's record line, exactly as trials.jsonl holds it, on a PUB socket of its "
    "own bound at ENDPOINT, tcp:// only: the rig's own address on the lab network, as "
    "tcp://RIG_LAB_ADDRESS:5590, which binds that interface alone; the rig's firewall should let "
    "only the live-analysis PC (wl-xlivefeed) reach the port. Off by default. Read-only: it carries every trial's line, with the animal, the "
    "outcome and the fluid given, and takes nothing back. Only the readers listed in the rig's "
    "key file (--trial-stream-key, required with it) can read it: any other host that reaches "
    "the port, a reader removed from the list among them, gets nothing. It opens no command "
    "socket, and a remote stream never makes --link remote: --link stays loopback unless "
    "--link-allow-remote. A kiosk's service opens none, and says why as it starts: the stream's "
    "messages name no animal, and a kiosk session holds several"
)
TRIAL_STREAM_KEY_HELP = (
    "the rig's key file for --trial-stream, made by `wlx trial-stream-key rig PATH`: the stream's "
    "keypair and the readers it lets in, each added by `wlx trial-stream-key reader`. Read once, "
    "before anything binds, and never printed; a reader is revoked by deleting its line from the "
    "file and starting this command again. Refused inside a git checkout"
)
TRIAL_STREAM_HWM_HELP = (
    "lines held for one --trial-stream reader that falls behind before newer ones are dropped, "
    "never waited for (ZeroMQ's send high-water mark), and on each side of the stream's own "
    "in-process hand-off to its relay, 1 or more; "
    f"{TRIAL_STREAM_HWM} (default, a choice, unmeasured)"
)


def _trial_stream_flags(parser) -> None:
    """`--trial-stream`, `--trial-stream-key` and `--trial-stream-hwm`, alike on `wlx run` and
    `wlx taskd`. Each defaults to `None`, so `_trial_stream_key` can refuse a key or a high-water
    mark given with no stream."""
    parser.add_argument("--trial-stream", default=None, metavar="ENDPOINT",
                        help=TRIAL_STREAM_HELP)
    parser.add_argument("--trial-stream-key", type=Path, default=None, metavar="PATH",
                        help=TRIAL_STREAM_KEY_HELP)
    parser.add_argument("--trial-stream-hwm", type=int, default=None, metavar="N",
                        help=TRIAL_STREAM_HWM_HELP)


def _trial_stream_key(args, link_endpoints) -> "_trialstream.RigKey | None":
    """**The trial stream's flags, refused where they make no sense, and the rig's key read**,
    before anything binds: `None` without `--trial-stream`. Refused (each a sentence, a file named
    by its path and never its contents): `--trial-stream-key` or `--trial-stream-hwm` with no
    stream; an endpoint that is not `tcp://`; one that is also one of `--link`'s (`link_endpoints`;
    a port 0 is never the same port twice, so it is no clash); a high-water mark below 1; no key
    file; and a key file `trialstream.read_rig_key` refuses."""
    endpoint = getattr(args, "trial_stream", None)
    key_file = getattr(args, "trial_stream_key", None)
    hwm = getattr(args, "trial_stream_hwm", None)
    if endpoint is None:
        given = [flag for flag, value in (("--trial-stream-key", key_file),
                                          ("--trial-stream-hwm", hwm)) if value is not None]
        if given:
            raise SystemExit(
                f"refused: {' and '.join(given)} {'is' if len(given) == 1 else 'are'} "
                f"--trial-stream's, and no --trial-stream is given, so nothing would use "
                f"{'it' if len(given) == 1 else 'them'}"
            )
        return None
    shown = _printable(repr(endpoint))
    if not endpoint.startswith("tcp://") or len(endpoint) <= len("tcp://"):
        raise SystemExit(
            f"refused: --trial-stream takes a tcp:// endpoint, the rig's own lab address, as "
            f"tcp://RIG_LAB_ADDRESS:5590, not {shown}: its readers are checked by CURVE, which "
            f"ZeroMQ applies on TCP alone"
        )
    if not endpoint.endswith(":0") and endpoint in [part.strip() for part in link_endpoints]:
        raise SystemExit(
            f"refused: --trial-stream {shown} is also one of --link's endpoints; the trial stream "
            f"binds a socket of its own, on a port of its own, and never shares the link's"
        )
    if hwm is not None and hwm < 1:
        raise SystemExit(
            f"refused: --trial-stream-hwm {hwm} is not a number of lines, 1 or more: 0 is "
            f"ZeroMQ's no limit, every line queued for a reader that has died until TCP gives up "
            f"on it, for hours"
        )
    if key_file is None:
        raise SystemExit(
            "refused: --trial-stream needs --trial-stream-key PATH, the rig's key file, which "
            "lists the readers it lets in; make it with `wlx trial-stream-key rig PATH` and add "
            "each reader with `wlx trial-stream-key reader`"
        )
    try:
        return _trialstream.read_rig_key(key_file)
    except _trialstream.KeyRefused as refused:
        raise SystemExit(f"refused: {_printable(str(refused))}") from refused


def _open_trial_stream(args, key):
    """The stream `_trial_stream_key` cleared: `trialstream.ZmqTrialStream` at `--trial-stream`
    with `key`, or `trialstream.Off()` when `key` is `None`. A bind that fails, a port in use or
    an address this host does not have, is a sentence."""
    if key is None:
        return _trialstream.Off()
    hwm = TRIAL_STREAM_HWM if args.trial_stream_hwm is None else args.trial_stream_hwm
    try:
        return _trialstream.ZmqTrialStream(args.trial_stream, hwm=hwm, key=key,
                                           say=_say_trial_stream)
    except Exception as broken:  # noqa: BLE001 -- said, never a traceback
        raise SystemExit(
            f"refused: the trial stream could not open on {_printable(repr(args.trial_stream))}: "
            f"{_printable(str(broken))}"
        ) from broken


def _say_trial_stream(line: str) -> None:
    """A line of the stream's own (a reader's first admission, its gate stopping; the review of
    2026-12-06, M6), on the command's output, where its started line is: called on the stream's
    gate thread, never on the trial thread."""
    print(f"  {_printable(line)}", flush=True)


def _trial_stream_closing_words(stream) -> str:
    """What the stream did, said as it closes (M6; the re-review of 2026-12-06, R2): the lines
    sent, dropped and failed, so a stream that died early is seen; each reader admitted and how
    often, by name; and how many were refused."""
    lines = (f"{stream.sent} line{'' if stream.sent == 1 else 's'} sent, {stream.dropped} "
             f"dropped, {stream.failed} failed")
    admitted = sorted(dict(stream.admissions).items())
    refused = f"and {stream.refused} were refused"
    if not admitted:
        return f"closed; {lines}; no reader was admitted, {refused}"
    each = [f"{_printable(name)} {count} time{'' if count == 1 else 's'}"
            for name, count in admitted]
    listed = each[0] if len(each) == 1 else ", ".join(each[:-1]) + " and " + each[-1]
    return f"closed; {lines}; admitted {listed}, {refused}"


def _trial_stream_words(stream, key_file) -> str:
    """The started line's words for an open stream: where it publishes, and who may read it."""
    names = ", ".join(_printable(name) for name in stream.readers)
    return (f"publishing each trial's line on {stream.endpoint}, readable only by the readers "
            f"{_printable(str(key_file))} lists: {names}")


def _make_trial_stream_key(args) -> int:
    """`wlx trial-stream-key rig PATH`; `... reader PATH --rig RIG --name NAME`, on the rig;
    `... reader PATH --public-only --rig-public Z85`, on the reader (the review of 2026-12-06,
    M5); `... add --rig RIG --name NAME --public Z85`, on the rig: a key file made, never over
    one, readable by its owner only, or a reader listed; what was done said, a public key among
    it (in single quotes, which Z85 never holds, so it pastes into a shell whole, and as
    `--opt='KEY'`, since a Z85 key may begin with a dash and argparse would read it as an option),
    and never a secret."""
    rig_words = _printable(str(args.rig)) if getattr(args, "rig", None) is not None else ""
    try:
        if args.which == "rig":
            made = _trialstream.make_rig_key(args.path)
            print(f"wlx trial-stream-key: the rig's key written to {_printable(str(args.path))}, "
                  f"listing no reader yet; it stays on the rig. Add each reader with `wlx "
                  f"trial-stream-key reader PATH --rig {_printable(str(args.path))} --name NAME`, "
                  f"or, made on the reader with --public-only, with `wlx trial-stream-key add`. "
                  f"The rig's public key: '{made.public.decode('ascii')}'. On a reader, make its "
                  f"key there: wlx trial-stream-key reader PATH --public-only "
                  f"--rig-public='{made.public.decode('ascii')}'")
            return 0
        if args.which == "add":
            _trialstream.list_reader(args.rig, name=args.name, public=args.public)
            print(f"wlx trial-stream-key: reader {_printable(args.name)} listed in {rig_words} by "
                  f"its public key; it reads once wlx run or wlx taskd starts again with "
                  f"--trial-stream-key {rig_words}")
            return 0
        if args.public_only:
            beside = [flag for flag, value in (("--rig", args.rig), ("--name", args.name))
                      if value is not None]
            if beside:
                raise SystemExit(
                    f"refused: {' and '.join(beside)} cannot be given beside --public-only, which "
                    f"makes the key on the reader and lists nothing; list it on the rig with `wlx "
                    f"trial-stream-key add`")
            if args.rig_public is None:
                raise SystemExit("refused: --public-only needs --rig-public Z85, the rig's public "
                                 "key, as `wlx trial-stream-key rig` printed it")
            made = _trialstream.make_reader_key_alone(args.path, rig_public=args.rig_public)
            public = made.public.decode("ascii")
            print(f"wlx trial-stream-key: this reader's key written to "
                  f"{_printable(str(args.path))}; it stays here. Its public key: '{public}'. On "
                  f"the rig, list it: wlx trial-stream-key add --rig RIG_KEY_FILE --name NAME "
                  f"--public='{public}'")
            return 0
        if args.rig is None or args.name is None or args.rig_public is not None:
            raise SystemExit(
                "refused: a reader's key made on the rig needs --rig and --name (and takes no "
                "--rig-public); one made on the reader itself needs --public-only and "
                "--rig-public")
        _trialstream.make_reader_key(args.path, rig=args.rig, name=args.name)
    except _trialstream.KeyRefused as refused:
        raise SystemExit(f"refused: {_printable(str(refused))}") from refused
    print(f"wlx trial-stream-key: reader {_printable(args.name)}'s key written to "
          f"{_printable(str(args.path))}, and {_printable(args.name)} listed in "
          f"{_printable(str(args.rig))}. Copy the reader's file to that reader alone, then delete "
          f"it here; it reads once wlx run or wlx taskd starts again with --trial-stream-key "
          f"{_printable(str(args.rig))}")
    return 0


def _from_source(path: Path):
    """A fresh module for a Python file, and the file's code **compiled from its source as it is
    now**, for the caller to run in it: never through a bytecode cache. `spec.loader.exec_module`
    reads `__pycache__` whenever its record of the source matches, and that record is the source's
    size and its modification time in whole seconds: a file rewritten at the same size within the
    second it was last loaded runs as it was (CI's run 42473964496: `test_start_block`'s "task
    edited" resumed the unedited task on Linux). It also writes `__pycache__` into the folder a task
    came from, the task library's included. So the source is read and compiled here each time, with
    only the file's own `from __future__` lines. Every file the rig loads is read this way, the
    animal's limits file included (`_load_bounds`; the PI, 2026-11-08: "Approve the fix")."""
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    code = compile(path.read_bytes(), str(path), "exec", dont_inherit=True)
    return module, code


def _load_task_parts(path: Path) -> LoadedTask:
    """Import a task file and return the task object it defines (engine spec §3.5; engine build
    C1), **with the shared parts it imported, each by its version** (the paradigms design §5.4):
    exactly one `Task`, which holds its trial structures and says what its settings mean, what it
    offers to choose and how its reaction time is defined (XC-288 §4). **A file defining trials
    and no task object -- one written before engine build C1 -- is refused, saying how to wrap
    them**, never run as a task that declares nothing about itself (the engine C1 plan's call 2).

    Tasks are plain Python declarations (ADR-0006), so loading one is an import. That is also why
    the checks run *at load*: by the time this returns, the task is a data structure that can be
    inspected rather than a program to be trusted. **Its `parts` imports are this load's own**
    (`library.scoped_import`): each part compiled from its source, once per load, never put in
    `sys.modules`; every other import is the interpreter's. **A part that does not load is one
    sentence**, `"<task file>: part <name> did not load: <Type>: <message>"`, as a `SystemExit`,
    which the pre-flight's task checks item fails with (`preflight.task`).
    """
    loaded: dict[str, str] = {}
    try:
        namespace = _run_scoped(path, _library_root(path), loaded)
    except _PartFailed as failed:
        raise SystemExit(f"{path}: {failed}") from failed
    found = list(namespace.values())
    tasks = [value for value in found if isinstance(value, Task)]
    if len(tasks) != 1:
        trials = sum(isinstance(value, Trial) for value in found)
        why = (
            f": it defines {trials} trial structure(s) and no Task, and since engine build C1 a "
            f"task file wraps its trials in one Task(...) that says what its settings mean and "
            f"how its reaction time is defined (engine spec §3.5; XC-288 §4)"
            if not tasks and trials else ""
        )
        raise SystemExit(f"{path} defines {len(tasks)} task objects; expected exactly 1{why}")
    return LoadedTask(tasks[0], dict(loaded))


def _load_task(path: Path) -> Task:
    """The task `_load_task_parts` loads from `path`, alone: what every caller that does not record
    the parts a task used needs."""
    return _load_task_parts(path).task


def _describe(args) -> int:
    """**`wlx describe LIBRARY [--check] --references BIB [--allocation PATH] [--against INDEX]`**
    (the paradigms design §5.5; its plan's Task 4 and Ruling 10): writes `LIBRARY/tasks/index.json`,
    the index wl.works reads, and says where. What it could not describe (a file that does not
    load, a citation key the references do not hold) is left out of the index and printed, one
    line each, to stderr, and the command exits 1, the index written all the same so the rest of
    it can be read. A library with no `tasks/`, a references file that is not there or not the
    lab's format, an earlier index that is not there or not JSON, are each one sentence.

    **With `--check`** (§5.6; the plan's Task 5), wl-xtasks' CI: it builds the same index in memory,
    **writes nothing**, and prints one line per failure of the library's eight checks
    (`library.check_index`) against the committed index and the earlier one, exiting 1 with any,
    else 0."""
    import json

    from wl_xcon.library import INDEX_PATH, BibMalformed, check_index, describe, write_index

    library = args.library
    if not (library / "tasks").is_dir():
        raise SystemExit(f"refused: {_printable(str(library))} has no tasks/ folder, so it is "
                         f"not a task library")
    _require_file(args.references, "--references")
    _require_file(args.allocation, "--allocation")
    _require_file(args.against, "--against")
    earlier = None
    if args.against is not None:
        try:
            earlier = json.loads(args.against.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as unread:
            raise SystemExit(f"refused: --against {_printable(str(args.against))} is not an "
                             f"index: {unread}") from unread
        if not isinstance(earlier, dict):
            raise SystemExit(f"refused: --against {_printable(str(args.against))} is not an "
                             f"index: it holds no JSON object")
    problems: list[str] = []
    try:
        index = describe(library, references=args.references, allocation=args.allocation,
                         earlier=earlier, problems=problems)
    except BibMalformed as malformed:
        raise SystemExit(f"refused: --references {_printable(str(args.references))}: "
                         f"{malformed}") from malformed
    if args.check:
        committed = library / INDEX_PATH
        try:
            text = committed.read_bytes().decode("utf-8") if committed.is_file() else None
        except (OSError, UnicodeDecodeError):
            # Not the index `describe` writes, which is ASCII: check 1 says so.
            text = ""
        failures = check_index(library, index, text, earlier, problems=problems)
        for line in failures:
            print(_printable(line))
        if failures:
            print(f"{len(failures)} failure(s) of the library's checks: each line above, led by "
                  f"its check's number (the paradigms design §5.6)", file=sys.stderr)
            return 1
        print(f"every check passes: {_printable(str(committed))}")
        return 0
    written = write_index(library, index)
    print(f"wrote {_printable(str(written))}")
    for line in problems:
        print(_printable(line), file=sys.stderr)
    if problems:
        print(f"{len(problems)} thing(s) left out of {INDEX_PATH.as_posix()}: each line above",
              file=sys.stderr)
    return 1 if problems else 0


def _load_allocation(path: Path | None) -> Allocation:  # noqa: C901
    """Load the allocation a task is checked against.

    Separate from the task on purpose: codes are allocated elsewhere and never
    invented in a task (S2 §6.1), so the two arrive by different routes and a task
    cannot smuggle in its own vocabulary.
    """
    if path is None:
        return PROVISIONAL
    module, code = _from_source(path)
    exec(code, vars(module))
    found = vars(module).get("ALLOCATION")
    if not isinstance(found, Allocation):
        raise SystemExit(f"{path} must define ALLOCATION")
    return found


def _load_bounds(path: Path):
    """Load a subject's bounded config. **Welfare-critical input** (S8 §4).

    A separate file from the task and from the allocation, arriving by its own route,
    because a task may name how reward is configured and must never be able to say
    how much it is. A file that does not define `BOUNDS` is refused rather than
    treated as an empty config -- an empty one has no ceilings, and `Welfare` would
    refuse it a moment later anyway with a message about the wrong thing. **Read from its
    source each time** (`_from_source`), never a bytecode cache that could hold the limits
    as they were before a rewrite of the same size within the same second (the PI,
    2026-11-08: "Approve the fix").

    **Then the sizes people added** (reward §8, the PI's item 9): `sizes.ADDED` beside it, **the
    latest row of each name** through `Bounds.add` (the PI's ruling R-E, 2026-12-21: a change on
    the console writes a new row, the latest wins, the history stays). A row it cannot read, a
    name `path` defines too -- in any row -- and a row `add` refuses are each refused with the file
    and the line, never guessed at.
    """
    module, code = _from_source(path)
    exec(code, vars(module))
    found = vars(module).get("BOUNDS")
    if not isinstance(found, Bounds):
        raise SystemExit(f"{path} must define BOUNDS")
    added = path.parent / _sizes.ADDED
    try:
        rows = _sizes.read_added(added)
    except _sizes.Unreadable as unread:
        raise SystemExit(f"refused: {unread}") from None
    own = set(found.ceilings)
    latest = {}
    for line, row in enumerate(rows, start=1):
        if row.name in own:
            raise SystemExit(f"refused: {added}, line {line}: {row.name!r} is in {path} too; a "
                             f"size is in one file, and a person removes the other")
        latest[row.name] = (line, row)
    for line, row in latest.values():
        try:
            found.add(row.name, row.value, row.maximum, row.unit, row.by, row.at)
        except Exceeded as why:
            raise SystemExit(f"refused: {added}, line {line}: {why}") from None
    return found


def _load_named(path: Path, name: str) -> object:
    """Import a settings file and return what it defines as `name`, or `None`. A
    settings object refuses bad values when it is built, which happens inside the
    file, so a `ValueError` from running it is said as a refusal sentence rather than
    left as a traceback. So is a `TypeError`: a file written before a field existed
    fails as a missing argument."""
    module, code = _from_source(path)
    try:
        exec(code, vars(module))
    except (ValueError, TypeError) as refused:
        raise SystemExit(f"refused: {path}: {refused}") from refused
    return vars(module).get(name)


def _load_rig(path: Path) -> Rig:
    """Load a rig's display settings (direct-view spec §2): a Python file defining
    `RIG`, as `tasks/rig.py` does. Refused when it defines none, as a bounded config
    without `BOUNDS` is: a check against no field is a check that did not run."""
    found = _load_named(path, "RIG")
    if not isinstance(found, Rig):
        raise SystemExit(f"{path} must define RIG, a geometry.Rig")
    return found


def _load_calibration(rig: Rig, rig_path) -> Calibration:
    """The color calibration a rig names (engine spec §7.1, §7.6), or the default -- the sRGB
    standard -- when it names none. **A named record that will not load refuses**, with its
    sentence, and so does a field that is no record's path. Its callers put the default in its
    place with a warning saying why (`_calibration_or_default`, `service.Service`; the PI,
    2026-10-11, XC-352's E1), so no session runs on an unmeasured panel its operator believes
    measured."""
    named = rig.calibration
    if named is None:
        return SRGB
    if not isinstance(named, str) or not named.strip():
        raise SystemExit(
            f"refused: {rig_path}: RIG's calibration is the path of a calibration record, or "
            f"None for the default; got {named!r}"
        )
    path = Path(named)
    if not path.is_absolute():
        path = Path(rig_path).parent / path
    try:
        return read_calibration(path)
    except (OSError, ValueError) as refused:
        raise SystemExit(f"refused: the calibration {rig_path} names, {path}: {refused}") from refused


def _calibration_or_default(rig: Rig, rig_path) -> tuple[Calibration, str]:
    """The calibration a rig names, with "" -- or, when it will not load, **the default in its
    place, with why** (the PI, 2026-10-11, XC-352's E1: "fall back to the default with a
    warning"), which `warnlist.of_unloaded` makes the warning a session accepts. `wlx run` and
    `wlx check` read the rig's calibration through this, **for a record and for a field that is
    no record's path alike**, as `wlx taskd` does (`service.Service`; the final review's row 13:
    the field still stopped them, while `wlx taskd` ran on the default)."""
    try:
        return _load_calibration(rig, rig_path), ""
    except SystemExit as refused:
        return SRGB, str(refused.code)


def _calibration_words(calibration: Calibration) -> str:
    """A calibration as `wlx check` and `wlx run` say it: its id, and the sRGB standard's or when
    it was measured."""
    return f"{calibration.id} (" + (
        "the sRGB standard, measured by nobody" if calibration.standard
        else f"measured {calibration.measured_on}") + ")"


def _load_subject_settings(path: Path) -> SubjectSettings:
    """Load one animal's settings (PI, 2026-09-29): a Python file defining `SETTINGS`, whoever
    it names. **Another animal's is a warning, never a refusal** (the PI, 2026-10-11, XC-352's
    C8; `warnlist.of_setup`), which its caller lists."""
    found = _load_named(path, "SETTINGS")
    if not isinstance(found, SubjectSettings):
        raise SystemExit(f"{path} must define SETTINGS, a geometry.SubjectSettings")
    return found


def _setup_words(view: object, half_ipd_cm: object) -> str:
    """A setup in words, for `wlx check`, the terminal console and the page. Takes
    wire values, so anything that is not a finite number is said, not formatted
    (Review Focus 4)."""
    if view == "direct":
        return "direct view"
    if view != "stereoscope":
        return f"an unknown setup ({_printable(str(view))})"
    if half_ipd_cm is None:
        return "the stereoscope, half-IPD not given"
    # `bool` is an `int`, so a wire `true` would otherwise print as "1.00 cm".
    if (
        isinstance(half_ipd_cm, bool)
        or not isinstance(half_ipd_cm, (int, float))
        or not math.isfinite(half_ipd_cm)
    ):
        return "the stereoscope, half-IPD unreadable"
    return f"the stereoscope, half-IPD {half_ipd_cm:.2f} cm"


def _checked_views(task: Task, view: str | None) -> list[str]:
    """The setups `wlx check` holds a task to: the one named, or every one the task allows
    (none, for a task whose `view` is unrecognized). Said once so that `main` can ask whether a
    stereoscope setup is among them before it reads `--subject-settings` (XC-375)."""
    return (
        [view]
        if view is not None
        else {
            "direct": ["direct"],
            "stereoscope": ["stereoscope"],
            "either": ["direct", "stereoscope"],
        }.get(task.view, [])
    )


def _setups(
    task: Task, rig: Rig, view: str | None, settings: SubjectSettings | None
) -> list[Geometry]:
    """The fields `wlx check` holds a task to (direct-view spec §8): the setup named, or
    every setup the task allows. Through the stereoscope, one animal's field when its
    settings are given, and otherwise the fields at **both ends** of the half-IPDs the
    rig is drawn for, so a task that passes, passes for the animals the drawing covers; one outside
    that range runs too, with a warning (XC-352's C7), which only its own settings can check.
    A task whose `view` is unrecognized gets none, and `check` refuses it by name."""
    views = _checked_views(task, view)
    halves = [settings.half_ipd_cm] if settings else list(rig.half_ipd_range_cm)
    geometries: list[Geometry] = []
    for name in views:
        try:
            geometries.extend(
                [rig.direct()]
                if name == "direct"
                else [rig.stereoscope(half) for half in halves]
            )
        except ValueError as refused:
            sentence = f"refused: {refused}"
            if name == "direct" and view is None and len(views) > 1:
                # Failing closed is right; but the other setup can still be checked.
                sentence += (
                    "; the task is also written for the stereoscope, and --view "
                    "stereoscope checks that setup"
                )
            raise SystemExit(sentence) from refused
    return geometries


def _session_geometry(args, rig: Rig) -> tuple[Geometry, list]:
    """The field a `wlx run` session is held to, from `rig` (`--rig`'s, loaded once by the
    caller), `--view` and `--subject-settings` (direct-view spec §3; PI, 2026-09-29), **with the
    warnings its setup runs with** (the PI, 2026-10-11, XC-352's C6, C7, C8 and H4; each refused
    until then): settings direct view ignores, the nominal half-IPD with no settings, another
    animal's, a half-IPD outside the drawn optics. A refusal is a sentence: an unmeasured rig,
    or a half-IPD with no field."""
    if args.view == "direct":
        setup = ([] if args.subject_settings is None
                 else warnlist.of_ignored_settings(args.subject_settings))
        build = rig.direct
    else:
        _require_file(args.subject_settings, "--subject-settings")
        settings = (None if args.subject_settings is None
                    else _load_subject_settings(args.subject_settings))
        half = NOMINAL_HALF_IPD_CM if settings is None else settings.half_ipd_cm
        setup = warnlist.of_setup(rig, args.subject, half, settings, args.subject_settings)

        def build() -> Geometry:
            return rig.stereoscope(half)

    try:
        return build(), setup
    except ValueError as refused:
        raise SystemExit(f"refused: {refused}") from refused


def _seconds_or_none(said: str) -> float:
    """A time in seconds, or `math.inf` for "none", which is no limit (`--eye-lamp-limit`)."""
    return math.inf if said == "none" else float(said)


def _clock(seconds: float) -> str:
    """`seconds` as `H:MM:SS` (or `M:SS` under an hour) -- S9a §4's own chair-time
    example (`1:47 / 4:00`). Formatting, not derivation: every digit comes from
    the one number passed in, read from `Telemetry.chair_seconds` and nowhere
    recomputed -- `render`'s own "nothing here is computed" promise is about a
    second *source* for a number, not about which base a human reads it in. Added
    fix round 1, minor: a raw `28702.8 s` is not a thing to show a person glancing
    at a screen.
    """
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _time_of_day(at: float) -> str | None:
    """A frame's instant as this host's local clock time, `HH:MM:SS`, or `None` when
    there is none to show: not a number, or finite and too far out for
    `time.localtime`, which raises `OverflowError`, `OSError` or `ValueError` for it,
    by platform and by how far (the b2a final review). A frame's field that cannot be
    shown is said to be unknown by `render`, never a crash of the screen."""
    if not math.isfinite(at):
        return None
    try:
        return time.strftime("%H:%M:%S", time.localtime(at))
    except (OverflowError, OSError, ValueError):
        return None


def _hours_minutes(seconds: float) -> str:
    """`seconds` as `N hours M minutes` -- the phrasing the PI asked for.

    Separate from `_clock` and deliberately wordier than it: `_clock`'s `9:15:00`
    is for a figure an operator glances at repeatedly on a running console, and this
    is for the one sentence that has to be *read* once, at session start, so that a
    three-hour typo registers as three hours.
    """
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes = remainder // 60
    return (
        f"{hours} hour{'' if hours == 1 else 's'} "
        f"{minutes} minute{'' if minutes == 1 else 's'}"
    )


def _at_a_terminal() -> bool:
    """Whether there is a person on the other end of `stdin`.

    **`sys.stdin` can be `None`, and that is not the same as a non-tty.** With file
    descriptor 0 closed -- a daemon, a service manager, a `subprocess` given
    `stdin=None` on a detached parent -- Python leaves `sys.stdin` as `None`, and
    `sys.stdin.isatty()` then raises `AttributeError` rather than answering `False`.
    Found by review probing the non-interactive path with a pipe, a here-doc,
    `/dev/null`, `yes c |`, a closed fd 0 and a real pty: only the closed one got
    through, and it got through as a traceback that also defeated
    `--confirm-out-of-cage`, the documented way to run this headless.

    One function rather than the expression twice, because the two call sites have to
    agree: one decides whether to prompt, and the other labels the recorded row.
    """
    return sys.stdin is not None and sys.stdin.isatty()


def _ask(prompt: str) -> str:
    """One line from the person at the terminal, or `""` if there is none.

    A function rather than a bare `input()` so that end-of-input is a *quiet*
    non-answer rather than a traceback: a pipe that closes mid-prompt must land on
    the same path as a person typing nothing, and that path refuses.
    """
    try:
        return input(prompt)
    except EOFError:
        return ""


def _settle_departure(session, args) -> _marks.Departure:
    """Get a person's act on a far-off departure time, before it is marked.

    **Welfare-critical, outside the welfare modules** (`docs/design/architecture.md`):
    the terminal's route into `marks.decide_departure`, which decides -- the same
    function `wlx taskd`'s page goes through (P4d-2b spec §6.2). What stays here is the
    terminal's part: which answer the person gave, and the name and reason an
    amendment carries.

    **PI, 2026-09-20:** *"if a number is input that is more than 30 min from the current
    time, a warning should appear that the experimenter must click through to confirm.
    There should also be an option to update the time if necessary, but a reason should
    be given and the experimenter name logged."*

    - *Amended*: `--amend-out-of-cage-to TIME` with `--amend-reason` and `--as`, asked
      of `marks` before anything else, as it always was.
    - *Inside the band*: `marks` asks nothing; the ordinary session.
    - *Far*: `--confirm-out-of-cage` confirms it, saying whether a terminal was there;
      with no terminal and no flag **it refuses** -- a confirmation nobody made is
      worse than none; at a terminal it asks, and **anything that is not a
      confirmation stops the session**, end-of-input included.

    **A confirmation's `by` is `--as` if it was given and empty otherwise**: the PI asked
    for a name on the amendment, and an interactive `c` has none to record honestly.
    `how` is what carries what a reader of the welfare record needs -- whether a person
    or a flag answered -- since a wrapper with the flag baked in is how this ruling
    would otherwise be defeated in silence.
    """
    at = args.out_of_cage_at
    given = {"by": Box(args.actor or ""), "how": "--out-of-cage-at"}
    if args.amend_out_of_cage_to is not None:
        return _marks.decide_departure(
            session,
            at,
            _marks.Amend(
                at=args.amend_out_of_cage_to,
                reason=args.amend_reason,
                by=Box(args.actor or ""),
                how="--amend-out-of-cage-to",
            ),
            **given,
        )
    try:
        return _marks.decide_departure(session, at, None, **given)
    except _marks.Owed as owed:
        warning = owed.warning

    if args.confirm_out_of_cage:
        print(f"  WARNING: {warning}", file=sys.stderr)
        how = (
            "--confirm-out-of-cage"
            if _at_a_terminal()
            else "--confirm-out-of-cage, with no terminal attached"
        )
        return _marks.decide_departure(
            session, at, _marks.Confirm(by=Box(args.actor or ""), how=how), **given
        )

    if not _at_a_terminal():
        raise SystemExit(
            f"refused: {warning}\n"
            f"  There is no terminal attached, so there is nobody to confirm it and "
            f"a confirmation nobody made is worse than none. Pass "
            f"--confirm-out-of-cage to confirm it explicitly, or "
            f"--amend-out-of-cage-to TIME --amend-reason WHY --as WHO to correct it."
        )

    print(f"  WARNING: {warning}", file=sys.stderr)
    # **Exact words, not a prefix.** This matched `a`-anything as *amend*, so `abort`
    # typed at a prompt that ends "anything else to stop" walked into the amendment
    # flow and was then parsed as a clock time.
    answer = _ask(
        "  type `confirm` to accept this departure time, `amend` to correct it, "
        "or anything else to stop: "
    ).strip().lower()

    if answer in ("a", "amend"):
        amended = _ask(f"  the corrected departure time ({_TIME_FORMATS}): ").strip()
        try:
            amended_at = _wall_clock_time(amended)
        except argparse.ArgumentTypeError as bad:
            raise SystemExit(f"refused: {bad}") from bad
        reason = _ask("  why is it being changed? ")
        by = _ask("  your name, for the record: ")
        return _marks.decide_departure(
            session,
            at,
            _marks.Amend(at=amended_at, reason=reason, by=Box(by), how="amended at the terminal"),
            **given,
        )

    if answer in ("c", "confirm"):
        return _marks.decide_departure(
            session,
            at,
            _marks.Confirm(by=Box(args.actor or ""), how="confirmed at the terminal"),
            **given,
        )

    raise SystemExit(
        "refused: the departure time was not confirmed, so the session did not "
        "start. Nothing about the departure has been recorded, and nothing was "
        "delivered."
    )


#: The return prompt's words, in one place (final review I3). **It asks for the
#: *home* cage**, so it is answered once the animal is in it; it read "returned to
#: cage at", which a person could answer with the animal still in the chair beside
#: the rig -- and a `now` typed then undercounts the interval.
_RETURN_PROMPT = "  returned to its home cage at (HH:MM, or now): "


def _local(at: float) -> str:
    """A wall instant as this host's local date, minute and zone -- `YYYY-MM-DD HH:MM
    (ZONE)`. The zone **at that instant**, not now, for the reason the departure's
    line gives: across a daylight-saving change the label is the information."""
    moment = time.localtime(at)
    return f"{time.strftime('%Y-%m-%d %H:%M', moment)} ({time.strftime('%Z', moment)})"


def _settle_return(session, actor: Actor, attempts: int = 3) -> str | None:
    """Ask the person at the terminal when the animal went back into its cage.

    **Welfare-critical, outside the two welfare modules** (P4d-2a final review I5,
    `docs/design/architecture.md`): it decides which instant closes the out-of-cage
    interval and whether a far one was confirmed by a person.

    **P4d-2a spec §5, amended by §10.** `None` once the return is recorded here,
    and otherwise the reason it was not, for the row. **The rules are
    `marks.take_return`'s**, which `wlx taskd`'s page goes through too (P4d-2b spec
    §6.2): this function holds only the prompting -- the clock above each attempt, the
    time typed, and a person's `confirm` on a far one.

    **The prompt ends, in one of two ways, and the reason names which.**
    End-of-input -- a closed stdin -- ends it at once, since nothing further can
    arrive. Otherwise `attempts` answers that are not an accepted mark end it: a
    prompt that re-asked forever would hang any script, and any test, that answers
    with a fixed string. **An empty line is one of those answers** (PI, 2026-09-26:
    "Count it as an attempt"): it ended the prompt until then, so a stray Enter left
    the interval open for good. A far time gets the departure's confirmation (PI,
    2026-09-20); anything but `confirm` there asks for the time again. **There is no
    amendment**, because nothing has been marked yet that one could replace -- a
    corrected time is simply the time entered.
    """
    for _ in range(attempts):
        # **The clock, and the warning when there is one, above every attempt**
        # (final review I3). Without `--link`, `await_return` publishes into
        # nothing, so this is the only place a terminal-only operator reads the
        # post-loop clock -- or learns it has passed the limit. Both from one wall
        # reading, through the session and `welfare`, never computed here.
        #
        # **`_hours_minutes`, not `_clock`** (residual fix round): this duration sits
        # right above a question asking for an `HH:MM` clock time, and `_clock`'s
        # `9:15` is shaped exactly like one -- a person skimming both lines could
        # take the duration for the answer already given. `_hours_minutes`'s "9
        # hours 15 minutes" cannot be mistaken for a clock reading.
        wall_now = session.wall_now()
        so_far = session.welfare.out_of_cage_seconds(wall_now)
        print(
            f"  out of cage: {_hours_minutes(so_far)} so far, until the return is "
            f"marked"
        )
        warning = session.duration_warning(wall_now)
        if warning is not None:
            print(f"  WARNING: {warning}", file=sys.stderr)
        # Not `_ask`, which reads end-of-input as an empty line: here the two differ.
        try:
            raw = input(_RETURN_PROMPT).strip()
        except EOFError:
            return "end of input at the terminal"
        if not raw:
            print(
                "  nothing was typed; give the time the animal went back into its "
                "home cage, or `now`",
                file=sys.stderr,
            )
            continue
        try:
            at = _clock_or_now(raw, session.wall_now)
        except argparse.ArgumentTypeError as bad:
            print(f"  {bad}", file=sys.stderr)
            continue
        # The decision is `marks.take_return`'s, the page's too (P4d-2b spec §6.2);
        # this prompt is the terminal's one part of it: showing a far return and
        # taking a person's `confirm`.
        try:
            _marks.take_return(session, at, confirmed=False, by=actor, how="terminal")
        except _marks.Owed as owed:
            print(f"  WARNING: {owed.warning}", file=sys.stderr)
            answer = _ask(
                "  type `confirm` to accept this return time, or anything else to "
                "give it again: "
            ).strip().lower()
            if answer not in ("c", "confirm"):
                continue
            try:
                _marks.take_return(session, at, confirmed=True, by=actor, how="terminal")
            except Exceeded as refused:
                print(f"  refused: {refused}", file=sys.stderr)
                continue
        except Exceeded as refused:
            print(f"  refused: {refused}", file=sys.stderr)
            continue
        # **The interval the return closed, made visible** (final review I3), as
        # the departure's is at the start: a return typed in the wrong half of the
        # day is then as legible as a departure typed there. Read from `welfare`.
        print(
            f"  out of cage: the animal was out "
            f"{_hours_minutes(session.welfare.out_of_cage_seconds(session.wall_now()))}"
            f", having left its cage at {_local(session.welfare.left_cage_wall_at)}"
            f" and come back to it at {_local(session.welfare.returned_wall_at)}"
            f", this host's local time"
        )
        return None
    return f"{attempts} answers at the terminal, none of them an accepted return time"


def _close_interval(session, args) -> bool:
    """Take the return at the terminal, or record why nobody could (P4d-2a spec §3,
    §5, amended by §10: the wl-works ELN owns the return, and `wlx run`'s terminal
    prompt is the stand-in until it exists).

    **With no terminal, nothing waits, console attached or not** (Task 8). A linked
    run with no terminal has nobody who could ever answer the prompt -- the ELN's
    return does not reach this box through `link.py`, and the browser console this
    slice once planned to build for the purpose was ruled out with it -- so
    `await_return` is not even started; one `return not recorded (no terminal)` row
    is written at once and `wlx run` exits 0.

    **With a terminal**, `await_return` runs on a background thread, publishing the
    clock, while this thread holds the terminal prompt (`_settle_return`). Returns
    `True` if the operator interrupted, so the caller can exit 130 as `wlx console`
    does.

    **A fault on that background thread is captured and re-raised on this one, never
    retried.** `_wait` below catches whatever `await_return` raises so the thread
    does not simply die with it unseen; this function raises it again, once the
    terminal side has settled, for the same reason `await_return`'s own docstring
    refuses to retry it -- `welfare.returned_to_cage` cannot be called a second time
    without being refused by the mark it already accepted.

    **Does not call `session.end()`** (Task 9 fix round 1). It used to, in its own
    `finally`, but that left `session opened` unclosed on every exit from `main`'s
    run command that happens *before* this function is ever called -- a refused or
    interrupted departure prompt, chiefly. `main` now owns `end()` from an outer
    `finally` that wraps this call along with everything before it, so `session
    ended` is still always the last row a run writes (this function's own writes,
    `returned`/`return not recorded`, all land first, `main`'s `finally` runs only
    once this function has returned or raised past it) -- just from one caller
    higher up than before.
    """
    if session.spec.deployment is Deployment.CAGE_SIDE:
        return False
    if not session.phase:
        session.return_not_recorded("the session did not start")
        return False
    if not _at_a_terminal():
        session.return_not_recorded("no terminal")
        return False
    give_up = threading.Event()
    failure: list[BaseException] = []

    def _wait() -> None:
        try:
            session.await_return(give_up)
        except BaseException as exc:
            failure.append(exc)

    waiter = threading.Thread(target=_wait, daemon=True)
    waiter.start()
    why = None
    interrupted = False
    try:
        # **The prompt waits for the post-loop phase to begin, or for its thread to
        # end** (P4d-2a final review I4), **inside this `try`** (residual fix round:
        # this wait used to sit before the `try`, so a second Ctrl-C landing in it
        # escaped uncaught -- past `give_up.set()` and `return_not_recorded` below --
        # leaving no return row and a traceback). `await_return` releases a head
        # that a fault or Ctrl-C left fixed, and only then moves `phase` on; a
        # return answered before that release lands is refused as an animal home
        # while still in the chair. A person does not type that fast, and a test's
        # answer does. Joined in short steps rather than polled, and bounded by the
        # thread: one that fails first ends the wait.
        while session.phase == "running" and waiter.is_alive():
            waiter.join(0.01)
        why = _settle_return(session, Box(args.actor or ""))
    except KeyboardInterrupt:
        why = "interrupted at the terminal"
        interrupted = True
    except BaseException as failed:
        # The prompt reads `welfare` above every attempt now (final review I3), and a
        # refusal there is a fault, not an interrupt: the row says which.
        why = f"the return prompt failed: {type(failed).__name__}"
        raise
    finally:
        give_up.set()
        waiter.join()
        if session.welfare.returned_wall_at is None:
            if why is None and failure:
                why = f"the post-loop phase failed: {type(failure[0]).__name__}"
            session.return_not_recorded(why or "interrupted at the terminal")
    if failure:
        raise failure[0]
    return interrupted


def _summary(session, census) -> None:
    """What `wlx run` prints about a session whose loop has ended: its outcomes when
    the loop returned them, why it stopped, and the day's fluid.

    `census` is `None` when the loop did not return one -- Ctrl-C (final review I4)
    -- and then only the lines that do not need it are printed. Every figure is read
    from the session and its `welfare`, never recomputed here (`render`'s rule).
    """
    if census is not None:
        total = sum(census.outcomes.values()) or 1
        for outcome, count in census.outcomes.most_common():
            print(f"  {outcome.value:18} {count:6}  {100 * count / total:5.1f}%")
        print(f"  {'hangs':18} {census.hangs:6}")
    print(f"  ended: {session.stopped_because}")
    print(
        f"  fluid: {session.welfare.commanded:.2f} mL commanded over "
        f"{session.welfare.deliveries} deliveries"
    )
    # The number a person acts on: how much of the day's minimum is still owed, to
    # be supplemented after the session (PI, 2026-09-06). `None` means the day cannot
    # be counted, which is a louder result than any number.
    owed = session.welfare.shortfall()
    print(
        "  supplement: UNKNOWN -- the day's prior total was not supplied, "
        "so nothing can say what is still owed"
        if owed is None
        else f"  supplement: {owed:.2f} mL to reach the day's floor"
    )


def _interrupted(session) -> None:
    """The last line of a run Ctrl-C ended, saying whether the return is recorded."""
    print(
        "run: interrupted -- the return to the cage was not recorded"
        if session.welfare.returned_wall_at is None
        else "run: interrupted -- the session stopped at the terminal, and the return "
        "to the cage is recorded",
        file=sys.stderr,
    )


def _value(value: object) -> str:
    """A staged parameter value, to the same 2 decimal places every fluid figure on
    this screen uses.

    Formatting, not derivation -- see `_clock`, same reasoning. The staged line
    printed raw `repr` until 2026-09-19, so a reward volume read `0.15 -> 0.3` two
    lines under `fluid session: 1.25 mL`: the same quantity, the same screen, two
    conventions, and the one that looked like a typo was the welfare-bounded one.

    `None` is `Staged.was` for a parameter the session had no prior value for. It
    prints `unset` rather than `0.00`, for the reason `fluid_today_ml` prints
    `UNKNOWN`: a value nobody has is not a value of zero.

    **Text is printed as it is** (XC-401): a categorical choice's word, or the rig's words for a
    whole position, eccentricity and direction first (`link.Staged`, schema 18), where
    formatting it as a number raised; and **any other value that is no number**, a pair a
    setting not declared a position holds arriving as a list among them, as written (XC-401's
    second fix round).
    """
    if value is None:
        return "unset"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:.2f}"
    return _printable(str(value))


def _shown(value: object, choices=()) -> str:
    """A parameter's value on the terminal: `unset` for `None`, two decimals for a
    number, like every other figure on this screen, and the text of a categorical
    choice. Formatting, not derivation -- see `_value`. **A whole position** (a `task.Polar`, or
    an (x, y) pair of a setting whose `choices` declare it one), eccentricity and direction
    first with its (x, y) beside them, in the review report's words (`review.position_words`;
    the PI, 2026-10-19, "Polar first, x-y allowed"; XC-401): `taskd` says an applied change of
    one this way on the changes feed."""
    if value is None:
        return "unset"
    words = position_words(value, choices)
    if words is not None:
        return words
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:.2f}"
    return str(value)


def _edge(value: float | None) -> str:
    """One end of a declared range: `open` where the task declared none."""
    return "open" if value is None else f"{value:g}"


def _with_unit(text: str, unit: str) -> str:
    return f"{text} {unit}" if unit else text


def _printable(text: str) -> str:
    """A wire-sourced string, made safe for a terminal: every C0/C1 control
    character (Unicode category `Cc` -- ESC, CR, LF, DEL and the C1 controls
    including CSI, U+009B) and every bidirectional override/isolate character
    (U+202A-U+202E, U+2066-U+2069) is replaced with U+FFFD. `link.py`'s `decode`
    checks a wire string's type and length, never its printability; text off the
    wire must not be able to move the cursor, clear the screen or forge a
    `STOPPED:`/`WARNING:` line on the console that is supposed to show them.

    Compared by code point (`ord`), never by embedding the bidi override/isolate
    characters themselves as literals in this file -- the hazard this function
    keeps off the *terminal* has no place in the *source* either.
    """
    return "".join(
        "\ufffd"
        if unicodedata.category(ch) == "Cc"
        or 0x202A <= ord(ch) <= 0x202E
        or 0x2066 <= ord(ch) <= 0x2069
        else ch
        for ch in text
    )


#: **The test monkey's folder and animal ID**: `service.TEST_MONKEY`, which this module does not
#: import where it loads (`service` imports it); `tests/test_cli.py` holds the two equal.
TEST_MONKEY = "testmonk"


def _animal(folder: str, nickname: str | None, offered: tuple[str, ...] = ()) -> str:
    """How the terminal names an animal, as the page does (`web._animal`; the design §10): its ID
    then its Nickname, `animals.shown`; with its folder too when another `offered` folder gives its
    ID (the rig readings review, I2); the test monkey, `testmonk`, by its ID as any animal (XC-639).
    Wire text, so through `_printable`."""
    return _printable(_names.shown(folder, nickname, offered))


def _moment(at: object) -> str:
    """A wire instant as this host's local date, minute and zone, or `an unknown time`
    for one it cannot show -- never a crash of the screen."""
    try:
        return _local(at)
    except (OverflowError, OSError, ValueError, TypeError):
        return "an unknown time"


def _question_line(question: _link.Question) -> str:
    """The answer a console owes on a far mark, as the page offers it (spec §6.2)."""
    return (
        f"  QUESTION ({_printable(question.mark)}, session "
        f"{_printable(question.session_id)}): {_printable(question.said)} -- answer "
        f"{' or '.join(_printable(answer) for answer in question.answers)}"
    )


def _refusal_lines(refusals: tuple, dropped: int) -> list[str]:
    """The refusal feed's lines, the dropped count above them -- `render`'s own, for a
    session's frame and an idle one alike."""
    if not refusals:
        return ["  refused: none"]
    lines = []
    if dropped:
        lines.append(
            f"  refused: {dropped} earlier refusal(s) NOT SHOWN -- only the most recent "
            f"{len(refusals)} are kept (link.REFUSAL_HISTORY)"
        )
    for refusal in refusals:
        # Nobody (`None`, b2b spec §6) names no one, as a control's line does.
        by = _printable(actors.shown(refusal.by))
        who = f" by {by}" if by else ""
        lines.append(
            f"  refused: {_printable(refusal.name)}{who}: "
            f"{_printable(refusal.why)}"
        )
    return lines


#: What starts the first line of a demo's frame, idle or running (demo mode §3.7, §4.2): the
#: browser console's header tag, said first so it cannot be read past.
DEMO_TAG = "DEMO  "


def _render_idle(frame: _link.Idle) -> str:
    """`wlx taskd` with no session open (P4d-2b spec §6.1): any stranded animal first,
    then a question owed, what a session may be opened with, and the refusals. A demo
    service's says DEMO first (schema 21)."""
    lines = [(DEMO_TAG if frame.demo else "") + "no session open  (wlx taskd, idle)"]
    # Each animal named as the page names it, its ID then its Nickname (`_animal`).
    nicknames = dict(frame.nicknames)
    for found in frame.stranded:
        if found.demo_folder:
            # A stranded demo in a rig's demo folder holds up only another demo (XC-504).
            lines.append(
                f"  STRANDED DEMO: session {_printable(found.session_id)}, in this rig's demo "
                f"folder: its return is not recorded, and no demo opens until it is; a real "
                f"animal's session opens beside it; record its return from the page"
            )
            continue
        if found.left_at is None:
            lines.append(
                f"  STRANDED: session {_printable(found.session_id)}: its welfare record "
                f"cannot be read; no session opens until it is repaired and its "
                f"animal's return recorded"
            )
        else:
            animal = _animal(found.subject, nicknames.get(found.subject), frame.animals)
            lines.append(
                f"  STRANDED: {animal}, session "
                f"{_printable(found.session_id)}, left its cage at {_moment(found.left_at)}, "
                f"this host's local time; its return is not recorded, and no session "
                f"opens until it is resumed or its return recorded; "
                + (
                    "it can be resumed: resume it from the page, or record its return"
                    if found.resumable
                    else f"it cannot be resumed ({_printable(found.why)}): record its return"
                )
            )
    if frame.question is not None:
        lines.append(_question_line(frame.question))
    lines.append(
        f"  animals: "
        f"{', '.join(_animal(a, nicknames.get(a), frame.animals) for a in frame.animals) or 'none'}"
    )
    lines.append(
        f"  tasks offered: {', '.join(_printable(t) for t in frame.offered_tasks) or 'none'}"
    )
    # A chaired session's free head is asked of a chaired open alone: said so, as the page's
    # Warnings tab says it (`web._warning_row`; the engine B final review).
    asked = [
        _printable(w.code) + (" (a chaired session's only)" if w.code == warnlist.HEAD_FREE else "")
        for w in frame.warnings if w.accepted_in
    ]
    lines.append(f"  an open asks to accept: {', '.join(asked) or 'nothing'}")
    for refused in (w for w in frame.warnings if not w.accepted_in):
        # A listing fault is no warning (the second review's Minor 2): said as what it is.
        lines.append(
            f"  warnings could not be listed: {_printable(refused.detail)}"
            if refused.code == warnlist.UNLISTED
            else f"  every run refuses: {_printable(refused.code)}: {_printable(refused.detail)}"
        )
    lines.extend(_refusal_lines(frame.refusals, frame.refusals_dropped))
    return "\n".join(lines)


def render(frame: _link.Telemetry | _link.Idle) -> str:
    """One screen's worth of a `Telemetry` frame -- S9a §4's panes this slice has
    data for: fluid, chair, trials by outcome, what is still owed, staged changes
    and refusals. `wlx console`'s only view of a running session.

    **`in session` and `phase` (P4d-2a spec §10 item 3).** The in-session clock is
    the PI's second one, apart from out-of-cage and bounding nothing -- it has no
    limit to warn about, unlike the line above it -- and `phase` names where in the
    session's life this frame was taken: `running`, `awaiting return` (a rig
    session's post-loop clock, still open), or `closed` (the return recorded).

    **Every line names a field of `Telemetry`; nothing here is computed.** That is
    the same discipline `Telemetry.of` itself follows (S9a §9, `link.py`), one hop
    further out: a renderer that summed or derived a number instead of printing the
    field would be a second implementation that could quietly disagree with the
    record the moment the two drifted apart.

    **Unknown prints `UNKNOWN`, never `0.0`.** `fluid_today_ml`/`shortfall_ml` are
    `None` exactly when `welfare.shortfall()` refused to guess (see `link.py`'s
    module docstring), and `wlx run` already renders that refusal as `UNKNOWN`
    rather than a confident zero. This must agree with it -- a console and a
    headless run disagreeing about whether a day is known would be the same
    failure surfacing twice, differently.

    **An absent number says which absence it is, and never prints as zero.**
    `chair_seconds` is `None` for the two deployment kinds that take no
    head-fixation marks (PI, 2026-09-20), and the two have different reasons: a
    cage-side animal is never restrained, and a chaired one is restrained and
    unmarked. Rendering either as `0:00` would report a measurement nothing took,
    which on the restraint clock is the same failure `fluid today: UNKNOWN` exists
    to prevent on the fluid one. `deployment` is on the frame so this line can name
    the reason rather than infer it from which fields came through empty.

    **The two fluid lines are the condition of a welfare ruling, not a readout.**
    A reward volume of zero is *allowed* -- pausing reward without ending a session
    -- and the PI allowed it on 2026-09-20 **because it is visible**: `fluid
    session: 0.00 mL` is how an operator sees that a correctly-working animal is
    being paid nothing, and `supplement:` keeps reporting the whole floor as owed so
    it is topped up afterwards. **A change that stopped showing either would turn a
    permitted operation into a silent one** -- a welfare regression reached by
    simplifying a console pane, which is exactly why this sentence is here and not
    only in S8 §5.2c.

    **And a session at `0.00 mL` may be working as designed** (PI, 2026-09-20): a
    trial may have a reward period paying an on-screen *token* rather than fluid,
    converting to fluid later. So this line is not a fault indicator, and `supplement`
    is what still says what the animal is owed. Nothing in the task vocabulary models
    that token yet -- S8 §5.3.

    **Staged changes are shown with who staged them, and so are refusals.** S9a §8
    removed the write lock; staged visibility -- to every console, not only the one
    that staged it -- is what replaces it, so a change already accepted must be
    visible. Refusals are the audit trail for a write that did *not* happen: a
    person who mistyped a parameter name needs to see that on screen, not only in a
    log nobody is watching.

    **A capped refusal feed says so.** `Telemetry.refusals` keeps only the most
    recent `link.REFUSAL_HISTORY`, because a peer this end does not control decides
    how fast they arrive. `refusals_dropped` is printed above the rows rather than
    below them -- a reader scans down, and learning at the bottom that the fifty
    lines above were the tail of four hundred is learning it too late.

    **A staged row says which vocabulary the name belongs to, and that it applies at
    the next trial** (PI, 2026-09-19). Both kinds defer: `Session._apply_staged`
    writes an ordinary task parameter into `spec.values` and a welfare-bounded one
    onto its ceiling, in the same pass, and the trial running now uses the old value
    either way. The two are still named apart because the stakes are -- a reward
    volume and a fixation hold are not the same row to read past.

    This screen briefly said `ALREADY IN EFFECT` of a bounded row, and that was
    true when it was written: `Session.set` moved the ceiling as the command was
    drained. Saying it now would be the same lie in the more dangerous direction --
    an operator who has just *lowered* a reward volume, told it has taken effect
    while one more trial is still to go out at the old one. `taskd.Session.set` and
    `bounds.Bounds.validate` carry the behaviour and why it changed.

    **A volume is printed to 2 decimal places, like every other fluid figure on this
    screen.** `reward_correct` appears on the staged line, and printing it at raw
    `repr` while the fluid lines above use `:.2f` puts `0.15 -> 0.3` and `0.30 mL` on
    the same screen for the same quantity.

    **Schema 7 adds the configuration and the limits** (P4d-2b b1): which task,
    allocation and bounded config; fluid today against the day's floor; the
    out-of-cage clock against the ceiling it is stopped on; the instant the last
    reward was commanded, kept once the pump returned; the parameter rows; and the
    last outcomes. Each absence is a word --
    *PROVISIONAL*, *not given*, *none yet*, *unset*, *open* -- never a zero.

    **Schema 8 adds the controls** (P4d-2b b2a): whether the session is paused and
    since when, the scheduled stop and who set it -- in the rig's own words -- and
    the recent control events, each with who sent it, below the staged rows. A capped
    feed says so above its rows, as the refusal feed does. Absences are words again:
    *no*, *none*.

    **Every wire-sourced string is run through `_printable` before it reaches this
    screen** (fix round 1, IMPORTANT). `link.py`'s `decode` checks a string's type
    and length, never its printability, and a box-local peer's mark note, `by`,
    refusal reason or any other free text is echoed here verbatim otherwise. Left
    unescaped, a control character can move the terminal's cursor or clear its
    screen, and an embedded newline can forge a line of this function's own output
    -- including a `STOPPED:` or `WARNING:` line nothing actually raised. Numbers
    this function formats itself, and the lines and labels it composes itself, need
    no such treatment; only text read off `frame` (or an object reached from it)
    does.

    **Schema 10 adds runs and the service** (P4d-2b b3a): the run, whether `wlx taskd`
    holds the session, the pre-flight of the run about to start, and a question owed; an
    `Idle` frame is `_render_idle`'s.

    **Schema 15 adds what the session is for, its calibration and its accepted warnings**
    (engine build B); an idle frame's warnings are those an open asks to accept, one no kind
    accepts is said as what every run refuses, and a row saying they could not be listed is
    said as that.

    **Schema 21 says DEMO** (demo mode §3.7, §4.2): a demo session's frame, and a demo service's
    idle one, start with it, the frame's own `demo` field, never inferred from its animal or its
    session's name. A `Drawn`, the demo's screen, is no frame for this screen: `wlx console` skips
    it before it reaches here.
    """
    if isinstance(frame, _link.Idle):
        return _render_idle(frame)
    lines = [
        (DEMO_TAG if frame.demo else "")
        + f"session {_printable(frame.session_id)}  "
        f"animal {_animal(frame.subject, frame.nickname)}  "
        f"trial {frame.trial_index}  "
        f"block {'none yet' if frame.block is None else _printable(frame.block)}",
    ]
    # Named rather than derived. Two of the three kinds answer `None` for chair time
    # for different reasons, and a console that worked out which from the pattern of
    # `None`s would be computing -- see this function's second paragraph.
    lines.append(f"  deployment: {_printable(frame.deployment)}")
    # Schema 15 (engine build B): what the session is for, its calibration, and the
    # warnings it accepted -- wire text, so each through `_printable`. No calibration is a
    # session given none, which since XC-352's E1 neither `wlx taskd` nor `wlx run` is:
    # `Session.run` refuses to start a run without one.
    lines.append(f"  for: {_printable(frame.session_kind)}")
    lines.append(
        "  color calibration: "
        + ("NONE LOADED -- no run starts without one" if frame.calibration is None
           else _printable(frame.calibration))
    )
    lines.append(
        "  warnings accepted: "
        + (", ".join(_printable(w.code) for w in frame.warnings) or "none")
    )
    resumed = None if frame.resumed_at is None else _time_of_day(frame.resumed_at)
    if frame.resumed_at is not None:
        lines.append(
            "  resumed after its process stopped, at "
            f"{'an unknown time' if resumed is None else resumed[:5]}"
        )
    # Direct-view spec §3: the setup, shown for the whole session. Words from the
    # frame's own fields, never inferred.
    lines.append(f"  setup: {_setup_words(frame.view, frame.half_ipd_cm)}")
    # P4d-2b spec §3: S9a §3's configuration information. Named, never guessed: an
    # empty allocation is the provisional one (`_load_allocation`), and an empty
    # bounds path means the caller built `Bounds` in code.
    lines.append(
        f"  task: {'no run yet' if frame.task is None else _printable(frame.task)}"
        f"  allocation: {_printable(frame.allocation) or 'PROVISIONAL (none given)'}"
        f"  bounds: {_printable(frame.bounds_config) or 'not given'}"
    )
    # **The PI's second clock, apart from out-of-cage** (P4d-2a spec §10 item 3):
    # "only shown and recorded", never a bound, so it has no WARNING line of its
    # own the way out-of-cage does. `None` before `open()` -- practically never on
    # a live frame, since a session publishes nothing before it has run `open()`
    # itself -- prints `n/a` for the reason every other absent clock here does:
    # `0:00` would say a clock had started that has not.
    lines.append(
        "  in session: n/a -- not yet opened"
        if frame.in_session_seconds is None
        else f"  in session: {_clock(frame.in_session_seconds)}"
    )
    # `running`/`awaiting_return`/`closed` (`taskd.Session.phase`) spelled with a
    # space rather than the internal underscore -- this line is for a person, not
    # a match against the field's own wire spelling.
    lines.append(f"  phase: {_printable(frame.phase).replace('_', ' ')}")
    # Schema 10 (P4d-2b b3a): which run, and whether a service holds the session. The
    # run counts from 1 for a person, as the browser console's strip and header give it
    # (session-levels spec §3); `run_index` counts from 0, as the record's `run` does.
    lines.append("  run: none yet" if frame.run_index is None else f"  run: {frame.run_index + 1}")
    if frame.service:
        lines.append("  runs: opened, run and ended from a console (wlx taskd)")
    if frame.offered_tasks:
        lines.append(
            f"  tasks offered: {', '.join(_printable(t) for t in frame.offered_tasks)}"
        )
    # Schema 8 (P4d-2b b2a). The pause's instant as a clock time on this host, like
    # the last reward's; one this host cannot show is `unknown`, never a crash.
    paused_at = None if frame.paused_at is None else _time_of_day(frame.paused_at)
    if frame.paused_at is None:
        lines.append("  paused: no")
    elif paused_at is None:
        lines.append("  paused: since an unknown time")
    else:
        lines.append(f"  paused: since {paused_at}")
    # The rig's own words for it, never recomposed here from `kind` and `target`.
    lines.append(
        "  scheduled stop: none"
        if frame.scheduled_stop is None
        else f"  scheduled stop: {_printable(frame.scheduled_stop.said)}, set by "
        f"{_printable(actors.shown(frame.scheduled_stop.by))}"
    )
    if frame.stopped_because:
        lines.append(f"  STOPPED: {_printable(frame.stopped_because)}")
    # Beside the stop reason and above everything else, because that is where a
    # person looks when something is wrong. The session's own sentence, read from
    # `welfare.approaching_limit` and not rebuilt here (PI, 2026-09-20).
    if frame.duration_warning:
        lines.append(f"  WARNING: {_printable(frame.duration_warning)}")
    if frame.question is not None:
        lines.append(_question_line(frame.question))

    lines.append(f"  fluid session: {frame.fluid_session_ml:.2f} mL")
    lines.append(
        f"  fluid today: UNKNOWN -- the day's prior total was not supplied "
        f"(floor {frame.floor_ml:.2f} mL)"
        if frame.fluid_today_ml is None
        else f"  fluid today: {frame.fluid_today_ml:.2f} mL of a "
        f"{frame.floor_ml:.2f} mL floor"
    )
    # Matches `wlx run`'s own wording (below) exactly -- see this function's
    # docstring for why the two must agree.
    lines.append(
        "  supplement: UNKNOWN -- the day's prior total was not supplied, so "
        "nothing can say what is still owed"
        if frame.shortfall_ml is None
        else f"  supplement: {frame.shortfall_ml:.2f} mL to reach the day's floor"
    )
    # The out-of-cage line is first because it is the one that ends the session
    # (PI, 2026-09-19). Chair time is below it and bounds nothing; showing only
    # chair time, as this screen did until then, meant an operator watched a
    # session stop on a clock the console had never displayed.
    if frame.out_of_cage_seconds is None:
        lines.append("  out of cage: n/a -- cage-side, the animal is home")
    elif frame.out_of_cage_limit_s is None:
        lines.append(f"  out of cage: {_clock(frame.out_of_cage_seconds)}")
    else:
        # Against the ceiling's value, the number the session is stopped on (schema 7).
        lines.append(
            f"  out of cage: {_clock(frame.out_of_cage_seconds)} of "
            f"{_clock(frame.out_of_cage_limit_s)}"
        )
    # **Absent is not zero, and the two absences are not each other** (PI,
    # 2026-09-20). `chair: 0:00` on a chaired-but-unfixed session would tell an
    # operator a restrained animal had been restrained for no time at all -- a
    # welfare quantity reported as a measured zero by something that measured
    # nothing, which is `shortfall()` answering `0` for an unmeasured day in another
    # costume. So the word UNMEASURED appears, and the cage-side case gets its own
    # sentence because "never restrained" and "restrained and unmarked" are
    # different facts about an animal.
    if frame.chair_seconds is not None:
        lines.append(f"  chair: {_clock(frame.chair_seconds)}")
    elif frame.deployment == Deployment.CAGE_SIDE.value:
        lines.append("  chair: n/a -- cage-side, the animal is home and unrestrained")
    else:
        lines.append(
            "  chair: n/a -- this deployment takes no head-fixation marks, so "
            "restraint is UNMEASURED here, not zero; the animal is in a chair"
        )

    # Fix round 1, IMPORTANT 2: this used to open with `sum(frame.outcomes.values())
    # attempted`, a computed total that also silently excluded hangs (5 outcomes
    # plus 2 hangs printed "5 attempted" when 7 trials ran) -- both a wrong number
    # and a direct contradiction of this function's own "nothing here is computed"
    # promise a few lines up. `frame.outcomes` and `frame.hangs` are read as they
    # are, with no total claimed; a reader who wants one can add what is on screen.
    by_outcome = ", ".join(
        f"{_printable(name)} {count}" for name, count in frame.outcomes.items()
    )
    lines.append(f"  trials: {by_outcome or 'none yet'}, hangs {frame.hangs}")

    # When the last reward was commanded, kept once the pump returned, as a clock time
    # on this host (P4d-2b spec §4.1). None yet is said, never printed as a time; an
    # instant that is not a number -- `welfare.deliver` stores one rather than refusing
    # it, since it bounds nothing -- is `unknown`, where `time.localtime` raised (m1),
    # and so is a finite one too far out for it (the b2a final review).
    rewarded_at = (
        None if frame.last_reward_at is None else _time_of_day(frame.last_reward_at)
    )
    if frame.last_reward_at is None:
        lines.append("  last reward: none yet")
    elif rewarded_at is None:
        lines.append("  last reward: unknown")
    else:
        lines.append(f"  last reward: at {rewarded_at}")
    for row in frame.params:
        # `name` and `unit` are always text; `value` is a number for most rows but a
        # categorical choice's own text for others (`ParamRow.value: float | str |
        # None`) -- only the string case is wire text `_shown` would otherwise pass
        # through untouched.
        name = _printable(row.name)
        unit = _printable(row.unit)
        value = _printable(row.value) if isinstance(row.value, str) else row.value
        # A whole position in the rig's words, eccentricity and direction first, its unit in
        # them (`ParamRow.position`, schema 18; XC-401): the line `wlx console` already has,
        # though it shows none of schema 16's, 17's and 19's additions (XC-387).
        # And a look or a color in the rig's words (`ParamRow.words`, schema 22; XC-420).
        shown = (
            _printable(row.position) if row.position is not None
            else _printable(row.words) if row.words is not None
            else _with_unit(_shown(value), unit)
        )
        if row.bounded:
            limit = f"(welfare ceiling {_with_unit(_shown(row.high), unit)})"
        elif row.low is None and row.high is None:
            limit = "(no declared range)"
        else:
            limit = (
                f"(range {_edge(row.low)} to "
                f"{_with_unit(_edge(row.high), unit)})"
            )
        lines.append(f"  param: {name} {shown} {limit}")
    lines.append(
        f"  recent (oldest first): "
        f"{' '.join(_printable(outcome) for outcome in frame.recent_outcomes)}"
        if frame.recent_outcomes
        else "  recent: none yet"
    )

    still_owed = ", ".join(
        f"{_printable(name)} {count}" for name, count in frame.owed.items()
    )
    lines.append(f"  still owed: {still_owed or 'none'}")

    if frame.preflight is not None:
        for item in frame.preflight.items:
            lines.append(
                f"  pre-flight ({_printable(frame.preflight.task)}): "
                f"{_printable(item.name)} {_printable(item.result)}: {_printable(item.said)}"
            )
    if frame.staged:
        for change in frame.staged:
            # Fix round 1, minor: a bare "(task)"/"(bounded)" tag names an
            # internal field, not what it means to whoever is reading the
            # screen -- spelled out instead. Both clauses end the same way
            # because both rows now land at the same moment (PI, 2026-09-19);
            # what differs is which limit the value was checked against. See
            # this function's docstring and `taskd.Session.set`.
            kind = (
                "welfare-bounded ceiling, applies at the next trial"
                if change.bounded
                else "task parameter, applies at the next trial"
            )
            # A hand-back (a button's or a revert's, schema 19) has no value to become: it is
            # handed back, to the run's own where the run takes the setting back.
            becomes = (
                ("handed back" if change.now is None else f"handed back to {_value(change.now)}")
                if change.hands_back else f"-> {_value(change.now)}"
            )
            lines.append(
                f"  staged: {_printable(change.name)} {_value(change.was)} {becomes} "
                f"by {_printable(actors.shown(change.by))} ({kind})"
            )
    else:
        lines.append("  staged: none")

    # The changes feed's control events (schema 8), oldest first like the refusals
    # below, the count of what fell off the cap before them for the same reason. A
    # mark's stamp has no sender -- it arrives with the note -- and says so by
    # naming none.
    if frame.controls:
        if frame.controls_dropped:
            lines.append(
                f"  control: {frame.controls_dropped} earlier control event(s) NOT "
                f"SHOWN -- only the most recent {len(frame.controls)} are kept "
                f"(link.CONTROL_HISTORY)"
            )
        for control in frame.controls:
            by = _printable(actors.shown(control.by))
            who = f" by {by}" if by else ""
            lines.append(
                f"  control: {_printable(control.kind)}{who}: "
                f"{_printable(control.said)}"
            )
    else:
        lines.append("  controls: none")

    lines.extend(_refusal_lines(frame.refusals, frame.refusals_dropped))

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wlx")
    sub = parser.add_subparsers(dest="command", required=True)
    checker = sub.add_parser("check", help="run the load-time checks on a task file")
    checker.add_argument("task", type=Path)
    checker.add_argument("--allocation", type=Path, default=None)
    checker.add_argument(
        "--rig",
        type=Path,
        required=True,
        metavar="PATH",
        help="the rig's display settings: a Python file defining RIG, as tasks/rig.py "
        "does. Required: check 8 holds a task to the field the rig shows, and a check "
        "with no field is one that did not run",
    )
    checker.add_argument(
        "--view",
        choices=VIEWS,
        default=None,
        help="check against this setup only; omitted, against every setup the task "
        "allows (direct-view spec §8)",
    )
    checker.add_argument(
        "--subject-settings",
        type=Path,
        default=None,
        metavar="PATH",
        help="one animal's settings, a Python file defining SETTINGS: the stereoscope "
        "is then checked at that animal's half-IPD, rather than at both ends of the "
        "rig's range",
    )
    checker.add_argument(
        "--kind",
        dest="session_kind",
        choices=SESSION_KINDS,
        default=None,
        help="check as a session of this kind would: a warning it does not accept is refused, "
        "the rig's calibration's own among them (a calibration dated after today is refused in "
        "every kind, as wlx run refuses it). Omitted, each of the task's warnings is listed "
        "with the session kinds it is accepted in",
    )

    reviewer = sub.add_parser(
        "review", help="render the artifact a task is approved from"
    )
    reviewer.add_argument("task", type=Path)
    reviewer.add_argument("--allocation", type=Path, default=None)

    describer = sub.add_parser(
        "describe",
        help="write a task library's index, tasks/index.json, which wl.works reads",
    )
    describer.add_argument("library", type=Path,
                           help="the library's root: the folder holding tasks/, as wl-xtasks")
    describer.add_argument(
        "--check", action="store_true",
        help="write nothing; run the library's eight checks against the committed index and "
        "the earlier one, one line per failure, exiting 1 with any",
    )
    describer.add_argument(
        "--references", type=Path, required=True, metavar="BIB",
        help="the reference library citation keys resolve from: wl-xcon's "
        "docs/references/library.bib",
    )
    describer.add_argument(
        "--allocation", type=Path, default=None, metavar="PATH",
        help="the event-code allocation each task is reviewed against; omitted, the "
        "provisional one, as wlx review's",
    )
    describer.add_argument(
        "--against", type=Path, default=None, metavar="INDEX",
        help="the index this one follows, whose retired names it carries and whose names now "
        "gone it retires; omitted, a first index, nothing retired",
    )

    runner = sub.add_parser("run", help="run a session headless against simulators")
    runner.add_argument("task", type=Path)
    runner.add_argument("--allocation", type=Path, default=None)
    runner.add_argument("--root", type=Path, required=True)
    runner.add_argument("--session-id", required=True)
    runner.add_argument("--subject", required=True)
    runner.add_argument("--trials", type=int, default=1000,
                        help="the plain run's length; a run of a plan (--plan) has its plan's")
    runner.add_argument(
        "--plan",
        default=None,
        metavar="NAME",
        help="run one of the task's plans by its name (engine spec §13.1); without it the plain "
        "run of --trials trials",
    )
    runner.add_argument(
        "--start-block",
        default=None,
        metavar="NAME",
        help="start the plan (--plan) at its block of this name; without it at its first",
    )
    runner.add_argument(
        "--seed",
        type=int,
        default=None,
        help="the run's seed, which decides its draws, its order and the simulated animal; "
        "omitted, a fresh one is drawn, said and recorded (TSK-06)",
    )
    runner.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    runner.add_argument(
        "--bounds",
        type=Path,
        required=True,
        help="the subject's bounded config: a Python file defining BOUNDS",
    )
    runner.add_argument(
        "--rig",
        type=Path,
        required=True,
        metavar="PATH",
        help="the rig's display settings: a Python file defining RIG, as tasks/rig.py "
        "does. Required, as --bounds is: the session's field is built from it",
    )
    runner.add_argument(
        "--view",
        choices=VIEWS,
        required=True,
        help="which setup this session runs in. **Required, with no default** "
        "(direct-view spec §3): nothing senses which is in place, so the operator "
        "says, the choice is shown all session, and a task written for the other "
        "setup is refused before anything is recorded",
    )
    runner.add_argument(
        "--kind",
        dest="session_kind",
        choices=SESSION_KINDS,
        required=True,
        help="what this session is for: training, piloting or recording (engine spec §19.1). "
        "**Required, with no default**: which of its warnings refuse it depends on it",
    )
    runner.add_argument(
        "--accept-warnings",
        action="store_true",
        help="accept every warning this session lists, recorded as accepted by this flag under "
        "--as's name, if given, as --confirm-out-of-cage records its confirmation (engine spec "
        "§19.3). "
        "Refused without it while the list is not empty; and a warning the session's kind does "
        "not accept is refused with it",
    )
    runner.add_argument(
        "--subject-settings",
        type=Path,
        default=None,
        metavar="PATH",
        help="this animal's settings: a Python file defining SETTINGS, for --subject "
        "(PI, 2026-09-29). Through the stereoscope it gives the animal's half-IPD; omitted, "
        "the nominal half-IPD is used and a warning says so. Direct view reads nothing from it "
        "and warns that it is ignored (XC-352's C6, C7, C8 and H4)",
    )
    runner.add_argument(
        "--out-of-cage-at",
        type=_wall_clock_time,
        required=True,
        metavar="TIME",
        help=f"the clock time this subject came out of its home cage: {_TIME_FORMATS}. "
        "A bare time is TODAY's date in THIS HOST's local timezone, never yesterday's "
        "-- give the date too for an overnight departure. **Required, with no "
        "default**, for the reason `--as WHO` is: the session's one welfare limit "
        "runs out of cage to back in cage (S8 5.2), and a default would make it equal "
        "chair time, which is the under-count that limit replaced chair time to "
        "remove. Refused if it is in the future or longer ago than the subject's "
        "out_of_cage ceiling. The session prints the resulting interval as it starts, "
        "because a plausible typo -- 15:45 for 18:45 -- is inside an eight-hour "
        "ceiling and nothing else would catch it",
    )
    runner.add_argument(
        "--confirm-out-of-cage",
        action="store_true",
        help="confirm, without being asked, a departure more than "
        "welfare.CONFIRM_MARK_WITHIN (1800 s) before now. **The honest "
        "non-interactive path** (PI, 2026-09-20): with no terminal attached there is "
        "nobody to click through the warning, and a run that proceeded anyway would "
        "record a confirmation nobody made, which is worse than none. It is written "
        "into welfare_notes.jsonl as having come from this flag rather than from a "
        "person, so a wrapper with it baked in is visible months later. Ignored when "
        "the departure is recent enough to need no confirmation. **No config that "
        "ships with this repository can reach the band at all**: "
        "tasks/reference_bounds.py's out_of_cage ceiling is a deliberately "
        "implausible ten minutes, shorter than the threshold, so a far departure is "
        "refused by the ceiling before a confirmation is ever offered -- "
        "tasks/eight_hour_bounds.py is a second reference config, with the real "
        "institutional figure, that this path can be dry-run against",
    )
    runner.add_argument(
        "--amend-out-of-cage-to",
        type=_wall_clock_time,
        default=None,
        metavar="TIME",
        help="replace --out-of-cage-at with this time, recording the change. "
        "Requires --amend-reason and --as, both with no default (PI, 2026-09-20: a "
        "reason is given and the experimenter name logged). The amended value meets "
        "every refusal the original would -- it is a correction, not an override",
    )
    runner.add_argument(
        "--amend-reason",
        default="",
        metavar="WHY",
        help="why the departure time is being amended. Required by "
        "--amend-out-of-cage-to; a blank one is refused rather than recorded, "
        "because a row saying a welfare clock moved and not why answers nothing",
    )
    runner.add_argument(
        "--as",
        dest="actor",
        default="",
        metavar="WHO",
        help="the experimenter amending the departure time. Required by "
        "--amend-out-of-cage-to, for the reason `wlx console --as` is required by a "
        "write: an anonymous change to the clock a session is bounded by is worse "
        "than none. It also names who accepted the session's warnings with "
        "--accept-warnings; omitted, they are recorded with no name",
    )
    runner.add_argument(
        "--deployment",
        choices=("rig-fixed", "rig-chaired"),
        default="rig-fixed",
        help="which kind of session this is (welfare.Deployment). `rig-fixed` is the "
        "animal chaired and head-fixed; `rig-chaired` is chaired and unfixed, which "
        "takes no head-fixation marks and therefore reports restraint time as ABSENT "
        "rather than as zero. Both are bounded by the same out-of-cage clock. "
        "Defaulted -- unlike --out-of-cage-at -- because omission lands on the "
        "stricter kind, which requires a mark the other does not. `cage-side` is not "
        "offered: there is no kiosk host to run one on (S13 §6 item 2), and a "
        "cage-side bounded config would be refused by this one anyway",
    )
    runner.add_argument(
        "--warn-within",
        type=float,
        default=None,
        metavar="SECONDS",
        help="how close to the out-of-cage ceiling the session starts warning (PI, "
        "2026-09-20), so a block can be finished deliberately rather than cut "
        "mid-sequence. Omitted uses welfare.WARN_WITHIN_DEFAULT, which is 1800 -- the "
        "PI's own starting value, accepted 2026-09-20, and still derived from no "
        "measurement of this system. Zero switches the warning off",
    )
    runner.add_argument(
        "--delivered-today",
        type=float,
        default=None,
        help="mL already delivered to this subject today, from wl-works. Omitted "
        "means unknown, and the day's shortfall is then unreportable -- reward is "
        "still delivered, because the daily figure is a floor and not a ceiling",
    )
    runner.add_argument(
        "--link",
        default=None,
        metavar="PUB,REP[,MARK]",
        help="open a console link on endpoints THIS SESSION binds: first the "
        "PUB endpoint it publishes telemetry on, then the REP endpoint it "
        "receives commands on, and optionally a third, the MARK endpoint an "
        "operator's mark signal arrives on, e.g. "
        "tcp://127.0.0.1:5571,tcp://127.0.0.1:5572,tcp://127.0.0.1:5573. A "
        "console attaches from the other side: `wlx console --sub` takes the "
        "first and `--req` the second, and `wlx serve --link` takes the same "
        "value as given here. Without MARK the session takes no marks. Loopback "
        "only unless --link-allow-remote is also given. Omitted, the session runs "
        "with no console attached -- exactly as it did before this option "
        "existed, and with no transport dependency acquired",
    )
    runner.add_argument(
        "--link-allow-remote",
        action="store_true",
        help="permit --link to bind an endpoint other hosts can reach (0.0.0.0, a "
        "LAN address, a wildcard). Refused by default: the console link has no "
        "authentication yet, so `--as WHO` is whatever the sender typed, and any "
        "host that can reach the REP port can, under an invented name, send every "
        "command the link accepts: `set` (change a setting, a reward volume among "
        "them), `stop`, `pause`, `resume`, `reward` (a manual reward, "
        "while paused), `tokens` (tokens given or taken, at the next trial), `pay_out` (the "
        "tokens held paid out as fluid), `schedule` and `cancel` (a scheduled stop), `mark` (a mark's "
        "note), `clear`, `drum`, `training`, `shaping`, `next_block`, `back_block`, `decline`, "
        "`eye` (the eye-calibration block's: a dot skipped or repeated, the block ended, a map's "
        "kind, a poor result's choice, or one of its settings), "
        "`hand_back`, `range`, `form`, `color`, `choice` (one of a setting's choices, by its "
        "words), `apply_many` (several settings together), "
        "`withdraw` (a waiting change taken back), `judge` (whether a draft would warn or be "
        "refused, changing nothing) and `revert` (the run's counts, blocks, "
        "settings and draws), and the "
        "fifteen only `wlx taskd` acts on, which a `wlx run` session refuses: `open` (open "
        "a session, recording the departure time and the fluid the animal has already "
        "had today, and accepting warnings), `check`, `start` (start a run, "
        "acknowledging unknown pre-flight items), `add_size` (a reward size the animal's "
        "limits lack, its starting value and maximum, saved beside its limits between runs), "
        "`end` (end a session, recording the "
        "return time), `resume_session`, `lane` (one animal's lane of a kiosk session sent "
        "any of the run's commands above but `reward`), the kiosk's `enroll`, `assert_animal` "
        "and `end_assertion` (a staff word on which animal is at it, crediting its trials and "
        "doses), `edit_assignment` and `approve_assignment` (an animal's standing kiosk "
        "assignment, a reward among its settings), `acknowledge_restart` (a kiosk's restart "
        "acknowledged, so the lab host is no longer told of it), `tracker` (that the animal's "
        "head is fixed, which lights the lamp at its eye, or that it is released), and "
        "`define_color` (write a "
        "new color as a color set's proposed file beside the tasks folder); "
        "any host that can reach the MARK port can put marks on the record. S9a §6 "
        "designs the real thing and it is P4d-3's; this flag does not make a remote "
        "bind safe, only deliberate",
    )
    _trial_stream_flags(runner)

    console_parser = sub.add_parser(
        "console", help="attach to a running session's link and watch it"
    )
    # `--link PUB,REP` names the SESSION's sockets and `--sub`/`--req` name this
    # CONSOLE's, so the endpoints cross over: `--sub` takes the session's PUB and
    # `--req` takes its REP. Both spellings are the right ones for the process being
    # configured -- renaming either would make that process's own flag describe
    # somebody else's socket -- so the help says the pairing outright instead.
    console_parser.add_argument(
        "--sub",
        required=True,
        metavar="SESSION_PUB",
        help="where to SUBscribe for telemetry: the session's PUB endpoint, i.e. "
        "the FIRST of the two given to `wlx run --link PUB,REP`",
    )
    console_parser.add_argument(
        "--req",
        required=True,
        metavar="SESSION_REP",
        help="where to send commands: the session's REP endpoint, i.e. the SECOND "
        "of the two given to `wlx run --link PUB,REP`",
    )
    console_parser.add_argument(
        "--as",
        dest="actor",
        default=None,
        metavar="WHO",
        help="the operator's name. Required by --set/--stop (S9a §6): every "
        "welfare-affecting action records its actor, and a write given with no "
        "--as is refused here rather than defaulting to a name -- a forgeable or "
        "invented actor is worse than none",
    )
    console_parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="stage a parameter change, applied at the session's next trial "
        "boundary; may be given more than once. VALUE must be numeric -- "
        "SetParameter carries a float, and this console will not guess what a "
        "non-numeric value meant",
    )
    console_parser.add_argument(
        "--stop",
        action="store_true",
        help="end the session at its next trial boundary",
    )

    server_parser = sub.add_parser(
        "serve",
        help="serve a running session's browser console, and /health",
    )
    server_parser.add_argument(
        "--link",
        required=True,
        metavar="PUB,REP[,MARK[,GAZE]]",
        help="the session's endpoints, exactly as given to `wlx run --link` or `wlx taskd "
        "--link`. Telemetry is read from the first, commands are sent to the second, an "
        "operator's mark signal to the third, and a demo's pointer reports, the page's "
        "POST /gaze, to the fourth; without the third the page's mark control is grayed, "
        "and without the fourth no demo is steered from this page",
    )
    server_parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="NAME",
        help="a name this box is reached by, to answer to (P4d-2b spec §5.3); may be "
        "given more than once. Every request's Host must name this console -- "
        "loopback, this box's own host names and addresses, or a name given here -- "
        "or it is refused with a 421, against DNS rebinding",
    )
    server_parser.add_argument(
        "--http",
        required=True,
        metavar="HOST:PORT",
        help="where to serve the page and /health: 127.0.0.1:8080 for this box only, "
        "or 0.0.0.0:8080 to let the lab network read it (P4d-2b spec §2: reads are "
        "open to the LAN). An IPv4 address or a name",
    )
    server_parser.add_argument(
        "--health-token-file",
        required=True,
        type=Path,
        metavar="PATH",
        help="a file holding the bearer token wl-works sends to GET /health, on one "
        "line. Refused if it is inside this repository: a token there is one `git "
        "add` from public",
    )
    server_parser.add_argument(
        "--stale-after",
        type=float,
        default=None,
        metavar="SECONDS",
        help="how long without a frame, while one is due, before the page greys and "
        "/health says degraded. Omitted uses 30, a display choice (P4d-2b spec §3), "
        "not a measurement",
    )
    server_parser.add_argument(
        "--https",
        metavar="HOST:PORT",
        help="also serve the rig's page over https here, for people signed in to "
        "wl.works (b2b spec §3). Needs the five flags below as well",
    )
    server_parser.add_argument(
        "--tls-cert", type=Path, metavar="PATH",
        help="the https page's certificate chain, PEM",
    )
    server_parser.add_argument(
        "--tls-key", type=Path, metavar="PATH",
        help="the https page's private key, PEM. Keep it outside this repository",
    )
    server_parser.add_argument(
        "--rig-page",
        metavar="NAME=URL",
        help="this rig's entry in wl.works' RIG_PAGES, copied verbatim",
    )
    server_parser.add_argument(
        "--wl-works-issuer",
        metavar="URL",
        help="wl.works' issuer address: https://wl.works/api/auth for the lab",
    )
    server_parser.add_argument(
        "--wl-works-cache",
        type=Path,
        metavar="PATH",
        help="where to keep wl.works' discovery document and keys, so the rig can check "
        "sign-ins while wl.works is unreachable",
    )
    server_parser.add_argument(
        "--kiosk-root",
        type=Path,
        default=None,
        metavar="DIR",
        help="a kiosk host's: the folder wlx taskd keeps its sessions in (its --root). Given, "
        "GET /sessions lists the kiosk sessions there for wl.works, behind the /health token, "
        "and /health reads an open kiosk's water from them; omitted, as on a rig, GET /sessions "
        "is 404",
    )

    service_parser = sub.add_parser(
        "taskd",
        help="run the rig service: one animal's session at a time, opened, run and "
        "ended from a console (P4d-2b spec §6)",
    )
    service_parser.add_argument(
        "--rig", type=Path, required=True, metavar="PATH",
        help="the rig's display settings: a Python file defining RIG, as tasks/rig.py does",
    )
    service_parser.add_argument(
        "--subjects", type=Path, default=None, metavar="DIR",
        help="one folder per animal, named for it, holding bounds.py (defining BOUNDS, "
        "whose subject must be the folder's name) and, for the stereoscope, "
        "settings.py (defining SETTINGS). Required, but beside --demo, which refuses it",
    )
    service_parser.add_argument(
        "--tasks", type=Path, required=True, metavar="DIR",
        help="the folder of task files a run may use",
    )
    service_parser.add_argument(
        "--eye-source", default=None, metavar="openiris:HOST[:PORT]",
        help="a live eye tracker for the session's gaze, polled by a thread of its own so no frame "
        "waits on it (port 9003 by default). Omitted, the session's gaze is the simulated animal's. "
        "A demo's is the mouse, so it refuses this",
    )
    service_parser.add_argument(
        "--eye-tracker", default=None, metavar="simulated|HOST:PORT",
        help="the eye tracker whose session opens and closes with ours, and which lights the lamp at "
        "the animal's eye for a head said to be fixed. simulated is a stand-in with no lamp behind "
        "it; an address is refused until the tracker's commands are built (XC-971). Omitted, this "
        "console lights and watches no lamp. Refused beside a demo and a kiosk",
    )
    service_parser.add_argument(
        "--eye-tracker-state-timeout", type=float, default=None, metavar="S",
        help="seconds to wait for the eye tracker's word on how it stands (default 2, the "
        "contract's)",
    )
    service_parser.add_argument(
        "--eye-tracker-reply-timeout", type=float, default=None, metavar="S",
        help="seconds to wait for the eye tracker's answer to any other command (default 10, "
        "an engineering default, unmeasured)",
    )
    service_parser.add_argument(
        "--eye-lamp-limit", type=_seconds_or_none, default=None, metavar="S|none",
        help="after a restart of wlx taskd in a head-fixed session: the seconds for which the lamp at the "
        "animal's eye may stay on with nobody saying that the head is still fixed (default 600, a "
        "proposal); none for no limit, where it stays on until somebody says. A person is asked either "
        "way, and no trial reads the eyes before the answer",
    )
    service_parser.add_argument(
        "--allocation", type=Path, default=None,
        help="the event-code allocation. It must carry HEAD_FIXED, HEAD_RELEASED, "
        "PARAM_CHANGED, RUN_START and RUN_END, which every session here strobes, so the "
        "provisional one used when this is omitted is refused",
    )
    service_parser.add_argument(
        "--root", type=Path, default=None,
        help="where session folders go, and where a session left without its animal's "
        "return is looked for at start. Required, but beside --demo, which refuses it",
    )
    service_parser.add_argument(
        "--demo", type=Path, default=None, metavar="DIR",
        help="a demo service (demo mode): make DIR, refused if it exists, holding the test "
        "monkey, testmonk, alone, from the checkout's tasks/eight_hour_bounds.py and "
        "tasks/reference_subject.py, and the folder its sessions go to; every session is a demo, "
        "the mouse on its page as its eye, on the simulated card and pump. Refuses --subjects, "
        "--root and --demo-root, needs --link's four endpoints, and prints them on one line, "
        "`wlx taskd: --link PUB,REP,MARK,GAZE`",
    )
    service_parser.add_argument(
        "--demo-root", type=Path, default=None, metavar="DIR",
        help="where a demo opened on this rig is written, never under --root, and where one "
        "left without its return is looked for at start (made if absent; neither inside --root "
        "nor holding it). A rig service without it opens no demo; a demo also needs --link's "
        "fourth endpoint. Refused beside --demo",
    )
    service_parser.add_argument(
        "--display", choices=("noop", "process"), default="noop",
        help="what each session's frames are paced on (build E): noop, the default, a display "
        "that shows every frame on time and draws nothing, in the mode --rig names (its "
        "refresh_hz is the sessions' rate); process, the display process's region, "
        "/dev/shm/wlx-display, whose reported mode is the sessions' rate and is checked against "
        "--rig, a mismatch a warning. The display process runs on Linux only: elsewhere, and "
        "wherever it is not running, process refuses every open, saying so",
    )
    # **The sync box** (XC-460; the sync box client's design §5): a real session's number comes only
    # from it. Each bound defaults to `None` here, so the service can say which it defaulted
    # (`service.SYNC_BOUNDS`, "(default, unmeasured)"). Refused beside --demo (§4).
    service_parser.add_argument(
        "--sync-box", default=None, metavar="HOST:PORT|simulated",
        help="the sync box a real session's number comes from (wl-sync's endpoint, best by its IP "
        "address, which needs no name lookup, or by name, as wl-rig-sync0.local:8740), or simulated, wl-sync's rules in this process for tests and "
        "development. Without it every real open is refused, since no number can come from a box; "
        "a demo never asks one. Refused beside --demo",
    )
    service_parser.add_argument(
        "--sync-token-file", type=Path, default=None, metavar="PATH",
        help="the file holding the box's bearer token, a copy of the box's own, read at every open "
        "and close so fixing it needs no restart, and never printed. Required beside HOST:PORT, "
        "refused beside simulated",
    )
    service_parser.add_argument(
        "--sync-connect-timeout", type=float, default=None, metavar="S",
        help="seconds to wait for the box's connection, each try, its name's lookup and every "
        "address the name gives included (default 2, unmeasured)",
    )
    service_parser.add_argument(
        "--sync-reply-timeout", type=float, default=None, metavar="S",
        help="seconds to wait for the box's whole answer once connected, each try: a deadline, not "
        "a limit on each read (default 10, above the box's own 5 s wait; unmeasured)",
    )
    service_parser.add_argument(
        "--sync-attempts", type=int, default=None, metavar="N",
        help="tries in all on no answer, a 503 or a 500, each with the same request "
        "(default 3, unmeasured)",
    )
    service_parser.add_argument(
        "--sync-retry-gap", type=float, default=None, metavar="S",
        help="seconds between tries (default 1, as wl-sync's MATLAB client; unmeasured)",
    )
    service_parser.add_argument(
        "--kiosk", action="store_true",
        help="serve a kiosk: one home-cage session in which several face-identified animals each "
        "run their own task (the kiosk design, 2026-12-06), on the USB bridge --bridge names. Not "
        "built yet: its camera is not, so it is refused, naming it, before anything is loaded, once "
        "its bridge has answered",
    )
    service_parser.add_argument(
        "--bridge", type=Path, default=None, metavar="PATH",
        help="the kiosk's USB bridge, which strobes its events and gives its water: its device node, "
        "/dev/wl-xarcade-bridge by wl-xarcade's udev rule. Refused when no device answers "
        "there or it speaks a protocol version wl-xcon does not know. Beside --kiosk alone",
    )
    service_parser.add_argument(
        "--bridge-answer-timeout", type=float, default=None, metavar="S",
        help="seconds the bridge may take to answer anything sent to it before the kiosk pauses on a "
        "fault (default 0.1, unmeasured; the bridge's own promise is 0.02)",
    )
    service_parser.add_argument(
        "--kiosk-pictures", type=Path, default=None, metavar="DIR",
        help="where the kiosk's camera program keeps its pictures (its settings' pictures.folder, "
        "/var/lib/wl-kiosk/pictures as wl-xarcade installs it): the logs of the pictures taken in a "
        "kiosk session are copied into its folder once it has closed. Beside --kiosk alone",
    )
    service_parser.add_argument(
        "--demo-kiosk", nargs="+", default=None, metavar="ANIMAL",
        help="with --demo alone: a demo kiosk's service (`wlx demo --kiosk` starts it), these "
        "animals each a demo subject in the demo's folder, the keys 1 to 9 choosing who is at the "
        "screen and the page's mouse its touch panel; its task is --demo-kiosk-task",
    )
    service_parser.add_argument(
        "--demo-kiosk-task", default=None, metavar="NAME",
        help="the task file under --tasks each demo kiosk animal's standing assignment names",
    )
    service_parser.add_argument(
        "--link", required=True, metavar="PUB,REP[,MARK[,GAZE]]",
        help="the endpoints this service binds, as `wlx run --link` takes them; `wlx "
        "serve --link` takes the same value. Loopback only unless --link-allow-remote. The "
        "fourth, GAZE, is where a demo's page's pointer reports arrive, always loopback",
    )
    service_parser.add_argument(
        "--link-allow-remote", action="store_true",
        help="permit --link to bind an endpoint other hosts can reach. The link has no "
        "authentication yet, so any host that can reach the REP port can, under an "
        "invented name, send every command it accepts: here `open` (open a session, "
        "recording the departure time and the fluid the animal has already had today, "
        "and accepting warnings), `check`, `start` (start a run, acknowledging unknown "
        "pre-flight items), `add_size` (a reward size the animal's limits lack, its starting "
        "value and maximum, saved beside its limits between runs), `end` (end a session, "
        "recording the return time), "
        "`resume_session`, `lane` (one animal's lane of a kiosk session sent a command for its "
        "run), the kiosk's `enroll`, `assert_animal` and `end_assertion` (a staff word on which "
        "animal is at it, crediting its trials and doses), `edit_assignment` and "
        "`approve_assignment` (an animal's standing kiosk assignment, a reward among its "
        "settings), `acknowledge_restart` (a kiosk's restart acknowledged, so the lab host is no "
        "longer told of it), `tracker` (that the animal's head is fixed, which lights the lamp at "
        "its eye, or that it is released), and `define_color` (write a new color as a color set's proposed "
        "file beside the tasks folder), and `wlx run`'s as well: `set` (a reward volume among the "
        "settings), `stop` and `pause` (of the run), `resume`, `reward` (a manual "
        "reward, also while the animal's return is awaited), `tokens` (also between runs, for "
        "the next), `pay_out` (also the tokens a run held), `schedule`, `cancel`, "
        "`mark`, `clear`, `drum`, `training`, `shaping`, `next_block`, `back_block`, `decline`, "
        "`eye`, `hand_back`, `range`, `form`, `color`, `choice`, `apply_many`, `withdraw`, `judge` and "
        "`revert`; "
        "see `wlx run "
        "--link-allow-remote` for the rest of what it exposes",
    )
    _trial_stream_flags(service_parser)

    keys_help = (
        "make a key file for --trial-stream: the rig's, or one reader's, which the rig's then "
        "lists. Only the readers the rig's key lists can read the stream"
    )
    keys_parser = sub.add_parser("trial-stream-key", help=keys_help, description=keys_help)
    keys_made = keys_parser.add_subparsers(dest="which", required=True)
    rig_key_help = ("the rig's key: the stream's keypair and an empty list of readers, for "
                    "--trial-stream-key. It stays on the rig")
    rig_key_parser = keys_made.add_parser("rig", help=rig_key_help, description=rig_key_help)
    rig_key_parser.add_argument(
        "path", type=Path, metavar="PATH",
        help="where to write it, readable by its owner only; never over a file that exists, and "
        "never inside a git checkout",
    )
    reader_key_help = (
        "one reader's key (the live-analysis PC's): its own keypair and the rig's public key. "
        "With --rig and --name, made on the rig and the reader listed in the rig's key under "
        "NAME: copy it to that reader alone. With --public-only and --rig-public, made on the "
        "reader itself, its secret never leaving it, and its public key printed for `wlx "
        "trial-stream-key add` on the rig; revoke it by deleting its line from the rig's key and "
        "starting wlx run or wlx taskd again"
    )
    reader_key_parser = keys_made.add_parser("reader", help=reader_key_help,
                                             description=reader_key_help)
    reader_key_parser.add_argument(
        "path", type=Path, metavar="PATH",
        help="where to write the reader's key, readable by its owner only; never over a file "
        "that exists, and never inside a git checkout",
    )
    reader_key_parser.add_argument(
        "--rig", type=Path, default=None, metavar="PATH",
        help="the rig's key file, which the reader is added to (on the rig)",
    )
    reader_key_parser.add_argument(
        "--name", default=None, metavar="NAME",
        help="the reader's name in the rig's list: letters, digits, '_', '.' and '-', starting "
        "with a letter or digit, at most 64, as live-pc",
    )
    reader_key_parser.add_argument(
        "--public-only", action="store_true",
        help="make the key here, on the reader, and list nothing: print only its public key, for "
        "the rig's `wlx trial-stream-key add`. Needs --rig-public",
    )
    reader_key_parser.add_argument(
        "--rig-public", default=None, metavar="Z85",
        help="the rig's public key, as `wlx trial-stream-key rig` printed it, for --public-only; "
        "give it as --rig-public=KEY, since a key may begin with a dash",
    )
    add_key_help = (
        "list a reader by its public key alone, as `wlx trial-stream-key reader --public-only` "
        "printed it on the reader: its secret never comes to the rig"
    )
    add_key_parser = keys_made.add_parser("add", help=add_key_help, description=add_key_help)
    add_key_parser.add_argument("--rig", type=Path, required=True, metavar="PATH",
                                help="the rig's key file, which the reader is added to")
    add_key_parser.add_argument(
        "--name", required=True, metavar="NAME",
        help="the reader's name in the rig's list: letters, digits, '_', '.' and '-', starting "
        "with a letter or digit, at most 64, as live-pc",
    )
    add_key_parser.add_argument("--public", required=True, metavar="Z85",
                                help="the reader's public key, 40 characters of Z85; give it as "
                                "--public=KEY, since a key may begin with a dash")

    demo_parser = sub.add_parser(
        "demo",
        help="play a task with the mouse as the eye: a private rig service and its page, a "
        "session for the test monkey, testmonk, and a run, opened in the browser (demo mode §5)",
    )
    demo_parser.add_argument(
        "task", metavar="TASK",
        help="a task's name in --tasks (with or without .py), or a path to a task file, whose "
        "folder is then the demo's --tasks: wl-xtasks/tasks/popout_search.py, its colors read "
        "beside it",
    )
    demo_parser.add_argument(
        "--tasks", type=Path, default=None, metavar="DIR",
        help="the folder of task files the demo's rig service may use; omitted, this checkout's "
        "tasks/",
    )
    demo_parser.add_argument(
        "--rig", type=Path, default=None, metavar="PATH",
        help="the rig's display settings, a Python file defining RIG; omitted, this checkout's "
        "tasks/rig.py. Where its light sensors' housings are unmeasured, the demo's direct view "
        "takes the stand-ins",
    )
    demo_parser.add_argument(
        "--allocation", type=Path, default=None, metavar="PATH",
        help="the event-code allocation; omitted, this checkout's tasks/allocation.py",
    )
    demo_parser.add_argument(
        "--view", choices=VIEWS, default="direct",
        help="the setup the session runs in; direct view by default",
    )
    demo_parser.add_argument(
        "--chaired", action="store_true",
        help="a chaired session, the head not fixed (rig_chaired), which a task that needs a fixed "
        "head runs with the head-not-fixed warning; head-fixed by default",
    )
    demo_parser.add_argument(
        "--kind", dest="session_kind", choices=SESSION_KINDS, default="training",
        help="what the session is for, which decides the warnings it accepts; training by default",
    )
    demo_parser.add_argument(
        "--plan", default=None, metavar="NAME",
        help="run one of the task's plans by its name; without it the plain run of --trials trials",
    )
    demo_parser.add_argument(
        "--start-block", default=None, metavar="NAME",
        help="start the plan (--plan) at its block of this name; without it at its first",
    )
    demo_parser.add_argument(
        "--set", action="append", default=[], metavar="NAME=VALUE",
        help="a task setting's value for the run, over its own start, as `wlx run` takes it; may "
        "be given more than once. Every setting stays changeable on the page as the run goes",
    )
    demo_parser.add_argument(
        "--trials", type=int, default=1000,
        help="the plain run's length, the page's own default; a run of a plan has its plan's",
    )
    demo_parser.add_argument(
        "--as", dest="actor", default=None, metavar="WHO",
        help="the person playing, recorded as a box actor on everything the demo sends; omitted, "
        "this computer's login name",
    )
    demo_parser.add_argument(
        "--keep", type=Path, default=None, metavar="DIR",
        help="when the demo ends, first copy the session's folder to DIR, which must not exist "
        "(refused at the start if it does); without it the demo leaves nothing behind",
    )
    demo_parser.add_argument(
        "--kiosk", nargs="+", default=None, metavar="ANIMAL",
        help="a demo kiosk: these animals (1 to 9 animal IDs) at one screen, each running TASK "
        "from a standing assignment made for the demo, the number keys choosing who is there "
        "(1 the first) and the mouse as the touch panel, its button the finger",
    )
    demo_parser.add_argument(
        "--no-browser", action="store_true",
        help="print the demo screen's address rather than opening the default browser on it",
    )

    demo_parser.add_argument(
        "--session-id", default=None, metavar="ID",
        help="the demo session's number, or the demo kiosk's; omitted, demo-YYYYMMDD-HHMMSS. The "
        "data pipeline takes a demo in only under a session number, YYYY-MM-DD_NN: give today's with "
        "00, which the sync box never gives (a demo kiosk takes no other), and --keep a folder of "
        "that name",
    )

    hand_help = (
        "write the two files the data pipeline waits for in a closed session's folder, "
        "session_manifest.yaml and xcon/DONE, where wlx taskd could not"
    )
    hand_parser = sub.add_parser("hand-over", help=hand_help, description=(
        f"{hand_help}. wlx taskd writes both itself, the second once a session has closed, and "
        f"tries again as it starts, so this is for a session whose console said it could not, "
        f"once what stopped it is put right."))
    hand_parser.add_argument("session", metavar="FOLDER",
                             help="the session's folder, the one that holds xcon/")
    hand_parser.add_argument(
        "--again", action="store_true",
        help="write xcon/DONE again over the one there, after a file of the record was repaired by "
        "hand; a session the pipeline took in before stays as it took it",
    )
    hand_parser.add_argument(
        "--kiosk-pictures", type=Path, default=None, metavar="DIR",
        help="a kiosk session's: where its camera program keeps its pictures, as wlx taskd is given "
        "it, whose logs are copied in before kiosk/DONE is first written; without it none is",
    )

    args = parser.parse_args(argv)

    if args.command == "hand-over":
        return handoff.command(args)

    if args.command == "trial-stream-key":
        return _make_trial_stream_key(args)

    if args.command == "demo":
        # Imported here, as `serve` and `taskd` are: no other subcommand starts children.
        from wl_xcon import demo as _demo

        return _demo.run(args)

    if args.command == "serve":
        # Imported here, the way `--link` builds its `ZmqLink` inside `run`: no other
        # subcommand loads a web server.
        from wl_xcon import serve as _serve

        return _serve.run(args)

    if args.command == "taskd":
        # Imported here, as `serve` is: no other subcommand loads the service.
        from wl_xcon import service as _service
        from wl_xcon import software as _software

        # Which wl-xcon this is, before anything can change under it (XC-340).
        _software.take()
        # A missing rig or allocation is a sentence here, as in `check` and `run` (XC-145).
        # `--subjects` and `--tasks` are held to being folders in `service.run`; `--bounds` is
        # not a flag of this command (its animals' own are loaded by `Service._open`).
        _require_file(args.rig, "--rig")
        _require_file(args.allocation, "--allocation")
        return _service.run(args)

    if args.command == "run":
        from wl_xcon import software as _software
        from wl_xcon.dio import Simulated as SimulatedCard
        from wl_xcon.taskd import Session, SessionSpec
        from wl_xcon.welfare import (
            WARN_WITHIN_DEFAULT,
            Simulated as SimulatedPump,
        )

        # Which wl-xcon this is, before anything can change under it (XC-340).
        _software.take()
        # **The animal is one folder name, as `wlx taskd` holds it to** (XC-161): a session left
        # stranded under a name `service._folder_name` refuses blocks every `wlx taskd` open
        # until its record is edited by hand. The rule is that function, called, never a copy
        # (XC-196 may tighten it); refused before anything is written, the rig loaded or the
        # departure asked about. Imported here as `serve` and `taskd` are: `service` imports this
        # module.
        from wl_xcon import service as _service

        if not _service._folder_name(args.subject):
            raise SystemExit(
                f"refused: an animal is one folder name -- letters, digits, '_', '.' and '-', "
                f"starting with a letter or digit -- and {_printable(repr(args.subject))} is not "
                f"one, so --subject {_printable(repr(args.subject))} is refused as `wlx taskd` "
                f"would refuse it; nothing recorded"
            )
        # **The trial stream's flags, and the rig's key read, before anything is loaded, written
        # or bound** (wl-xlivefeed's plan, Task 3): a key that will not read is a sentence naming the
        # file now, never a session that starts and then cannot publish.
        stream_key = _trial_stream_key(
            args, [] if args.link is None else args.link.split(","))

        # `--deployment` arrives as a hyphenated word because that is how a flag
        # reads; the enum's own value is the underscored one that goes on the wire.
        deployment = Deployment(args.deployment.replace("-", "_"))

        # The rig file is run once (the engine B final review): its geometry and its color
        # calibration both come from this one load.
        _require_file(args.rig, "--rig")
        rig = _load_rig(args.rig)
        # **The display this run's frames are paced on** (build E's Task 7): a no-op display in the
        # mode the rig file says its panel runs in, so the session runs at the rig's refresh.
        from wl_xcon import display as _display

        noop = _display.NoOp.at(rig)
        geometry, setup = _session_geometry(args, rig)
        # **Refused before anything is recorded** (direct-view spec §3, plan decision
        # 7): a task written for the other setup, or one the chosen field cannot show,
        # stops here -- before the session opens and before the departure is asked
        # about. `Session.run()` checks again, as the backstop for a caller that is
        # not this command.
        # The rig's color calibration (engine spec §7.1): the default in the place of a record
        # that will not load, with a warning saying why (XC-352's E1), accepted below.
        calibration, unloaded = _calibration_or_default(rig, args.rig)
        # The task object, held to its declarations and, since engine build C1, to the session's
        # deployment: a task that needs a fixed head is a warning in any session not declared
        # head-fixed (`RIG_FIXED`; XC-277; the PI, 2026-10-11), accepted with the others below.
        _require_file(args.task, "task")
        _require_file(args.allocation, "--allocation")
        task = _load_task(args.task)
        findings = check_task(
            task,
            _load_allocation(args.allocation),
            geometry=geometry,
            calibration=calibration,
            deployment=deployment,
            source=args.task,
        )
        # By the session's kind (engine spec §19.2): a warning its kind does not accept
        # refuses here too.
        refusals = [finding for finding in findings if finding.refuses(args.session_kind)]
        if refusals:
            raise SystemExit(
                "task refused, session not started, nothing recorded:\n"
                + "\n".join(f"  {_printable(f.code)}: {_printable(f.detail)}" for f in refusals)
            )
        # The plan named, refused here too, before the session opens (engine build C2b).
        if args.plan is not None and args.plan not in task.plans:
            raise SystemExit(
                f"task refused, session not started, nothing recorded: the task declares no plan "
                f"{_printable(args.plan)}; its plans are "
                + (", ".join(_printable(name) for name in task.plans) or "none")
            )
        # **And the block it starts at** (`--start-block`; the pop-out search build's Task 6),
        # refused here, before the session opens and its departure is marked, as the plan is.
        started = unstarted(task, args.plan, args.start_block)
        if started is not None:
            raise SystemExit(
                f"task refused, session not started, nothing recorded: {_printable(started)}")

        values: dict[str, object] = {}
        for assignment in args.set:
            name, sep, raw = assignment.partition("=")
            # The same unchecked split `wlx console --set` had, one subcommand over
            # -- refused here too rather than only where a reviewer happened to look.
            # An empty name here is quieter and no better: it lands in `spec.values`,
            # gets written into the session's own parameter snapshot, and matches no
            # `Param` any task declares, so it is a row in the record that means
            # nothing.
            if not sep or not name:
                raise SystemExit(
                    f"--set expects NAME=VALUE with a parameter name before the "
                    f"'=', got {assignment!r}"
                )
            try:
                values[name] = float(raw)
            except ValueError:
                values[name] = raw

        # **A value its setting cannot hold, refused before the session opens** (the re-review of
        # the C3 plan's Task 19, out-of-scope 2): a word for a number died with a `TypeError` in the
        # first trial, after the departure was marked, a `nan` or an infinity ran with a timeout
        # that never elapses, and a word or number outside a setting's choices was recorded as
        # given. Judged as `Session.set` judges a live value -- a choice of the setting's, else a
        # number, not a `bool`, and `bounds._finite` -- so the two paths say alike.
        for name, value in values.items():
            declared = next((p for p in task.params if p.name == name), None)
            if declared is None:
                continue
            if declared.choices:
                # A setting of choices takes one of them, as `Session.set` holds a live value: a
                # word or a number outside them was recorded as given, and faulted a renderer
                # after the departure (`NotYetDrawable`).
                if value not in declared.choices:
                    raise SystemExit(
                        f"task refused, session not started, nothing recorded: --set "
                        f"{_printable(repr(name))} may only be one of "
                        f"{_printable(str(declared.choices))}; {_printable(repr(value))} is not")
                continue
            try:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise Exceeded(f"{name!r} takes a number ({declared.unit}); {value!r} is not "
                                   f"one")
                _finite(f"{name!r}", value)
            except Exceeded as refused:
                raise SystemExit(
                    f"task refused, session not started, nothing recorded: --set "
                    f"{_printable(str(refused))}"
                ) from refused

        # **A starting luminance the panel cannot show its color set at starts at the panel's
        # reachable top** (`check.in_reach`; the PI, 2026-11-20, "Start at the brightest it
        # can, warn"), its warning among the session's below, which `--accept-warnings` accepts;
        # `Session.run` starts at the same value. One no value its setting allows shows is refused
        # below, before the session opens.
        reached, lowered, unreachable = in_reach(
            task, {**{p.name: p.start for p in task.params if p.start is not None}, **values},
            calibration)
        values.update(reached)

        # **A place with no value, refused before the session opens** (XC-415; the PI,
        # 2026-10-30, "Refuse to start"; the review of its fix, I2): a setting placing a window, a
        # stimulus, an update or an array's objects, or sizing a window, that neither the task's
        # starting values, `--set` nor the plan's condition playing it gives a value
        # (`check.unplaced`), over the blocks the plan plays, each factorial expanded, as
        # `Session.run` reads them. Refused by `Session.run` instead, it came after the departure
        # was marked, and the session was left stranded, `wlx taskd` opening none under this root
        # until it was ended. `Session.run` refuses it too, as the backstop for its other callers.
        unset = unplaced(
            task,
            {**{p.name: p.start for p in task.params if p.start is not None}, **values},
            None if args.plan is None else [expanded(b) for b in task.plans[args.plan].blocks],
        )
        # And a pool naming no pairing (`check.unpooled`; the pop-out search build's Task 5),
        # whose trials would have nothing to draw, refused here for the same reason.
        unset += unpooled(
            task, {**{p.name: p.start for p in task.params if p.start is not None}, **values})
        # And a luminance the panel cannot show a color set at, at any value its setting allows
        # (`check.in_reach`; XC-494). Each named by its setting (the re-review's N4), as the
        # pre-flight names it.
        unset += [(name, f"{name!r}: {said}") for name, said in unreachable]
        if unset:
            raise SystemExit(
                "task refused, session not started, nothing recorded: "
                + "; ".join(_printable(said) for _, said in unset)
            )

        # **No trial no animal can get right, at the run's own values, refused before the session
        # opens** (engine build C3's spec §9; the C3 plan's Task 19 review, Important 2), as the
        # place with no value above and for the same reason: `Session.run`'s backstop refuses it
        # too, but after the departure was marked, which left the session stranded. Judged as the
        # pre-flight judges it (`cued=True`), over the blocks the run plays, each factorial
        # expanded, or the plain run's one block; the cued array's warning is no refusal.
        no_answer = [finding for finding in impossible(
            task,
            [Block("session", [Condition("session", {}, target=1)])] if args.plan is None
            else [expanded(b) for b in task.plans[args.plan].blocks],
            {**{p.name: p.start for p in task.params if p.start is not None}, **values},
            cued=True)
            if finding.refuses(args.session_kind)]
        if no_answer:
            raise SystemExit(
                "task refused, session not started: its starting values leave trials no animal "
                "can get right:\n"
                + "\n".join(f"  {_printable(f.code)}: {_printable(f.detail)}" for f in no_answer)
            )

        # **The animal's names** (the rig readings design §4; the PI, 2026-11-21): its Nickname
        # beside `--bounds` when that file's folder is named as `--subject`, the animal folder's
        # layout, and otherwise none; a subject that gives no animal ID, or a Nickname file not
        # used, a warning among the rest. `wlx run` has no `--subjects`, so no `animal ID shared`;
        # and none for the test monkey, `testmonk`.
        bounds_folder = Path(args.bounds).parent
        nickname = (_names.read_nickname(bounds_folder) if bounds_folder.name == args.subject
                    else _names.Nickname(None, None))
        named = ([] if args.subject == _service.TEST_MONKEY
                 else warnlist.of_animal(args.subject, None, nickname))
        # **The warnings this session runs with** (engine spec §19.2-19.3): the calibration's,
        # the deployment's, the host clock's when it is not confirmed synchronized (the lab-time
        # spec §4, read once here through `hostclock.for_warning`) and the task's. `wlx run` takes
        # no pre-flight (XC-159), so none of today's unknowns is among them. A task warning its
        # kind does not accept was refused above, and one of the rig's would be here (since
        # XC-352's E1 and E2, 2026-10-11, none is); the rest are accepted by the flag, or the
        # session does not start. Said through `_printable`: a task's warning quotes the task.
        warnings = (
            (warnlist.of_unloaded(unloaded) if unloaded else [])
            + warnlist.of_calibration(calibration, date.fromtimestamp(time.time()),
                                      unloaded=bool(unloaded))
            + warnlist.of_deployment(deployment)
            + warnlist.of_host_clock(_hostclock.for_warning(time.time()))
            + setup
            + named
            + warnlist.of_findings(findings)
            + warnlist.of_findings(lowered)
        )
        outside = warnlist.refused(warnings, args.session_kind)
        if outside:
            raise SystemExit(
                f"session not started, nothing recorded: a {args.session_kind} session does not "
                f"accept {_printable(warnlist.sentence(outside))}"
            )
        if warnings and not args.accept_warnings:
            raise SystemExit(
                "session not started, nothing recorded: its warnings are "
                + _printable(warnlist.sentence(warnings))
                + ". Pass --accept-warnings to accept them for this session; they are recorded "
                "under --as's name, if given"
            )

        # Once the check passes, one line, before the link and the `Session`; not beside
        # `out of cage:`, which sits inside the welfare path. Without `--link` this is the
        # only place the setup is said here.
        print(f"  setup: {_setup_words(geometry.view, geometry.half_ipd_cm)}")
        # The calibration, as `wlx check` says it, and each warning the flag accepts, whole
        # (the final review's row 16; XC-353: a warning is shown whole before it is accepted),
        # through `_printable`: a task's warning quotes the task.
        print(f"  calibration: {_printable(_calibration_words(calibration))}")
        for entry in warnings:
            print(f"  warning accepted: {_printable(entry.code)}: {_printable(entry.detail)}")
        # **A fresh seed when none is given** (TSK-06, the PI, 2026-10-07: "a fresh seed per run,
        # recorded"; engine build C3's call 23): drawn as `wlx taskd`'s service draws one,
        # recorded on the run's start row and said here, once. Every run given none had seed 1.
        seed = _service._fresh_seed() if args.seed is None else args.seed
        print(f"  seed: {seed} ({'given' if args.seed is not None else 'drawn fresh'})")

        # **A session id is used once** (XC-201). `SessionRecord.open` makes the
        # folder with `exist_ok`, so running into an existing one appended to its
        # records and overwrote its `config.json`: two sessions in one folder. Checked
        # before the link binds and before anything writes. A stranded session is
        # resumed or ended from the page, which is `wlx taskd`'s path, not this one's.
        if (args.root / args.session_id).exists():
            raise SystemExit(
                f"refused: session id {args.session_id!r} is already used under {args.root}; "
                f"every session has its own. A stranded session is resumed or ended from the "
                f"page (wlx taskd), never by running into its folder again (XC-201)"
            )

        # `--link` is the only thing in this command that can reach `zmq`; built
        # here, not at module level, so `wlx run` with no `--link` never acquires
        # the transport dependency (S9a §5's argument for the display layer,
        # holding identically here -- see `link.encode`'s docstring). A plain
        # `nullcontext(None)` when it is omitted keeps `Session`'s own default
        # (`link.Absent()`) untouched, so behavior with no `--link` is unchanged.
        if args.link is not None:
            # Fix round 1, minor: `.partition(",")` on a value with a second
            # comma (`"a,b,c"`) silently took everything after the first comma
            # -- `"b,c"` -- as one endpoint, rather than refusing it. `.split`
            # plus an exact length check refuses anything that is not exactly
            # two comma-separated parts.
            #
            # P4d-2b b2a: a third endpoint, the mark socket, is optional, so a
            # `--link PUB,REP` written for b1 runs as it did.
            link_parts = args.link.split(",")
            if len(link_parts) not in (2, 3):
                raise SystemExit(
                    f"--link expects PUB,REP or PUB,REP,MARK (two or three "
                    f"comma-separated endpoints), got {args.link!r}"
                )
            pub_endpoint, rep_endpoint, *mark = link_parts
            # Refused rather than bound when an endpoint is reachable from another
            # host, unless --link-allow-remote says otherwise -- see
            # `ZmqLink.__init__`. Converted to `SystemExit` here so an operator gets
            # the sentence and not a traceback; the message is the one the link
            # wrote, which names what to pass instead.
            try:
                link_cm = _link.ZmqLink(
                    pub_endpoint,
                    rep_endpoint,
                    mark[0] if mark else None,
                    allow_remote=args.link_allow_remote,
                )
            except _link.RemoteBindRefused as refused:
                raise SystemExit(str(refused)) from refused
        else:
            link_cm = nullcontext(None)

        # A context manager, not a bare try/finally: `ZmqLink.close()`'s own
        # docstring names this command as the thing its "nothing calls close() in
        # production yet" was waiting for. `with` is what makes that no longer
        # true, on every exit from this block -- normal return or an exception
        # from `session.run()` alike.
        # **The trial stream, after the link** (wl-xlivefeed's plan, Task 3): so a link refused
        # (a remote bind) refuses before the stream binds anything, and the stream, a PUB of its
        # own, is closed on every way out of the block, as the link is.
        with ExitStack() as held:
            opened_link = held.enter_context(link_cm)
            stream = held.enter_context(_open_trial_stream(args, stream_key))
            if stream_key is not None:
                # Registered after the stream, so said before it closes (M6).
                held.callback(lambda: print(
                    f"  trial stream: {_trial_stream_closing_words(stream)}", flush=True))
            session_kwargs: dict[str, object] = {}
            if opened_link is not None:
                session_kwargs["link"] = opened_link
            if stream_key is not None:
                session_kwargs["trial_stream"] = stream
                print(f"  trial stream: {_trial_stream_words(stream, args.trial_stream_key)}")
            # **Every welfare refusal on this path is a message, not a traceback.**
            # `--out-of-cage-ago` was wrapped and `--delivered-today` was not, so
            # the same bad value on two flags of the same subcommand gave a
            # sentence on one and a stack trace on the other. S9's "written for a
            # stranger" rule is about exactly that. The whole construction is
            # inside the guard because the refusal can come from any of three
            # places -- `Welfare.__post_init__` on the day's total, `Bounds`
            # rejecting a config's limit, or the subject mismatch -- and a person
            # reading the message does not care which. This guard is only about
            # building the `Session`: nothing here has opened its clock yet, so
            # there is nothing for a `finally` to close if it raises.
            try:
                session = Session(
                    SessionSpec(
                        task=str(args.task),
                        allocation=str(args.allocation) if args.allocation else "",
                        root=args.root,
                        session_id=args.session_id,
                        subject=args.subject,
                        trials=args.trials,
                        plan=args.plan,
                        start_block=args.start_block,
                        # The rig file's refresh (build E's Task 7): its no-op display's mode,
                        # the one the session's frames are paced on (`display=` below).
                        frame_period=noop.mode().frame_period,
                        seed=seed,
                        values=values,
                        bounds=_load_bounds(args.bounds),
                        already_delivered_today=args.delivered_today,
                        # A simulated rig run, so the rig's limits apply -- which of
                        # the two rig kinds is `--deployment`'s to say since
                        # 2026-09-20 (PI). There is still no flag for the cage-side
                        # deployment because there is no kiosk to run one on: S13 is
                        # a proposed spec, and `wl-xarcade` owns the hardware
                        # (S13 §6 item 2).
                        deployment=deployment,
                        geometry=geometry,
                        session_kind=args.session_kind,
                        calibration=calibration,
                        rig_config=str(args.rig),
                        # The setup's viewports, for the setting drawings' description alone.
                        viewports=_viewports(rig, geometry),
                        # None read in direct view, whatever was given (XC-352's H4).
                        subject_settings=(
                            "" if args.subject_settings is None or args.view == "direct"
                            else str(args.subject_settings)
                        ),
                        warn_within=(
                            WARN_WITHIN_DEFAULT
                            if args.warn_within is None
                            else args.warn_within
                        ),
                        # Which bounded config, as the operator named it: recorded in
                        # the config snapshot and published to consoles (P4d-2b §3).
                        bounds_config=str(args.bounds),
                        nickname=nickname.text,
                    ),
                    # Simulators, because that is what this subcommand is for.
                    # The refusing implementations are the defaults everywhere
                    # else, and a headless run that silently used a real card
                    # would be the worse surprise.
                    card=SimulatedCard(),
                    pump=SimulatedPump(),
                    display=noop,
                    **session_kwargs,
                )
            except Exceeded as refused:
                raise SystemExit(f"refused: {refused}") from refused
            # **A size the task pays that the animal's limits lack** (the reward structure's §8,
            # item 10; its plan's Call 7): `wlx run` has no console to ask on, so it refuses here,
            # before the session's clock starts and its departure is asked about, with the
            # pre-flight item's sentence. Imported here: `preflight` imports this module.
            from wl_xcon.preflight import PASS, reward_sizes
            asked = reward_sizes(task, session.spec.bounds, where=str(args.bounds))
            if asked.result != PASS:
                raise SystemExit(
                    f"task refused, session not started, nothing recorded: {_printable(asked.said)}")

            # **Guarantees `session.end()` on every exit from here on** (Task 9 fix
            # round 1). Before this, `session.end()` ran only inside
            # `_close_interval`'s own `finally`, reached solely from the
            # `try: census = session.run() finally: ...` below -- so a refused
            # departure (`_settle_departure`'s "not confirmed", or an `Exceeded`
            # from `left_cage`/`amend_mark`) or a `KeyboardInterrupt` at either
            # prompt propagated past this whole function with `session opened` on
            # record and nothing to close it. Everything from here to this
            # command's two `return`s now runs inside one `try`, so every exit --
            # a refusal, an interrupt, a fault `_close_interval` re-raises, or a
            # clean finish -- reaches the `finally` below exactly once.
            # `_close_interval` no longer calls `session.end()` itself; this is
            # the one caller left, which is also why `how="wlx run"` is passed
            # here rather than left at `end()`'s own `"terminal"` default -- the
            # process opens and ends the session, not a person at a prompt.
            #
            # **The session's own clock starts before the departure is even asked
            # about** (P4d-2a spec §10 item 3): `session opened` is the first row
            # this run writes, ahead of `departure` and ahead of anything
            # `_settle_departure` below can still refuse over. It is an
            # administrative timestamp, not a welfare mark: an unconfirmed
            # departure still declines to start the session in every way that
            # matters -- no departure mark, no trial, no fluid -- this row aside,
            # which is why `_settle_departure`'s own refusal says "nothing about
            # the departure" rather than claiming nothing at all was recorded.
            # `Session.run()` would open the clock anyway if nothing had by then,
            # which is the backstop for a direct API user, not the reason `open()`
            # is called here.
            session.open(how="wlx run")
            try:
                # What the flag accepted (the engine B plan, call 13), recorded first: nothing
                # has been marked yet, and a fault here ends the session through the `finally`.
                session.accept(warnings, by=Box(args.actor or ""), how="--accept-warnings", run=None)
                # On a rig both of these are a person's marks -- out-of-cage the
                # wl-works ELN's once it exists (P4d-2a spec §10) -- and the
                # difference is the whole reason S8 makes them explicit. Here the
                # out-of-cage one comes from `--out-of-cage-at`, which has no
                # default: a headless run states the departure as a clock time and
                # means it, rather than arriving at the session's own zero by
                # omission and quietly reporting chair time as time out of the cage.
                # Head-fixation is marked at the wall instant it is taken -- the
                # base every welfare duration is read in since P4d-2a (spec §10),
                # where it was the frame clock's zero before -- and only for the
                # kind that has it, since `welfare.head_fixed` refuses the other.
                # **A departure far from now is a person's to confirm or amend**
                # (PI, 2026-09-20), and that happens before the mark: `left_cage`
                # refuses a second one, so an amendment made afterwards would have
                # nowhere to go. The row is written after the mark is accepted, so a
                # "correction" the ceiling refuses leaves no record of a change that
                # did not happen.
                marked_then_interrupted = False
                try:
                    departure = _settle_departure(session, args)
                    # **Welfare-critical, this one line** (`docs/design/architecture.md`):
                    # the departure marked as `marks` decided it, `confirmed=` included,
                    # which `welfare._refuse_unconfirmed` trusts. It was
                    # `session.left_cage(at=departure, confirmed=note is not None, ...)`
                    # until b3a, and the decision it carried is `marks`' now.
                    _marks.depart(session, departure)
                except Exceeded as refused:
                    raise SystemExit(f"refused: {refused}") from refused
                except KeyboardInterrupt:
                    # **The departure prompt's own Ctrl-C** (Task 9 fix round 1).
                    # `_settle_departure`'s interactive prompts run through `_ask`,
                    # which turns end-of-input into a quiet `""` but leaves
                    # `KeyboardInterrupt` to propagate. Caught here, so Ctrl-C at
                    # either prompt leaves the terminal the same way. **Said only if
                    # it is true** (final review M1): an interrupt that lands inside
                    # `left_cage` after `welfare` took the mark takes the path below.
                    if session.welfare.left_cage_wall_at is None:
                        print(
                            "run: interrupted -- the departure was not recorded",
                            file=sys.stderr,
                        )
                        return 130
                    marked_then_interrupted = True

                # **From the departure mark on, every way out reaches
                # `_close_interval`** (final review M1). A card that failed at
                # head-fixation, or Ctrl-C there, left `departure` on record and no
                # return row at all; now a fault or a refusal before the first
                # trial takes the not-started branch, which says so, and goes on,
                # and Ctrl-C at any point from here takes the interrupted path.
                # `_close_interval` is reached on every way out of `session.run()`
                # too -- a normal end, Ctrl-C, a fault -- so the interval is never
                # left open with nothing said about why (P4d-2a spec §3, §5, amended
                # by §10: the terminal, and only the terminal, until the wl-works
                # ELN exists).
                census = None
                try:
                    if not marked_then_interrupted:
                        try:
                            # The row is written after the mark is accepted, so a
                            # "correction" the ceiling refuses leaves no record of a
                            # change that did not happen.
                            _marks.record_departure(session, departure)
                            # Head-fixation is marked at the wall instant it is taken,
                            # and only for the kind that has it, since
                            # `welfare.head_fixed` refuses the other.
                            if deployment is Deployment.RIG_FIXED:
                                session.head_fixed(at=session.wall_now())
                        except Exceeded as refused:
                            raise SystemExit(f"refused: {refused}") from refused

                        # **The consequence of a clock time, made visible** (PI,
                        # 2026-09-20). He accepted losing the automatic wall-clock
                        # refusal on the condition that a mistyped hour is legible
                        # rather than silent: `15:45` for `18:45` sits comfortably
                        # inside an eight-hour ceiling, and nothing else on this path
                        # would remark on it. Read from `welfare`, never recomputed
                        # here -- `render`'s rule, on the headless path.
                        #
                        # **`departure`, not `args.out_of_cage_at`**: an amended time
                        # is what the session is bounded by, so it is what this line
                        # must show. Read at the wall, as every welfare duration is
                        # (P4d-2a spec §10).
                        so_far = session.welfare.out_of_cage_seconds(
                            session.wall_now()
                        )
                        print(
                            f"  out of cage: the animal has been out "
                            f"{_hours_minutes(so_far)}, having left its cage at "
                            f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(departure.at))}"
                            # The zone **at the departure**, not at now. A session
                            # started just after a daylight-saving change would
                            # otherwise label a departure made before it with the
                            # zone that is current now -- and that is precisely the
                            # one hour a year when the label carries information.
                            f" ({time.strftime('%Z', time.localtime(departure.at))}"
                            f", this host's local time)"
                        )
                        census = session.run()
                except KeyboardInterrupt:
                    # **Ctrl-C after the departure mark** (final review I4, M1).
                    # During the loop, `run()` has named it an operator's stop and
                    # published it; before it, nothing ran. Either way the animal is
                    # out of its cage, so the return is taken below.
                    census = None
                except BaseException:
                    # A fault, or a refusal before the first trial: the return is
                    # still taken at the terminal, or its absence recorded, before
                    # the exception goes on -- on a rig there is still a head to
                    # release and a clock to publish.
                    #
                    # **The stop reason prints first** (residual fix round, Ruling
                    # 13): an operator typing a return time is entitled to know why
                    # the session stopped before being asked for it. **Not the rest
                    # of `_summary`**: `welfare.deliver` counts a delivery as
                    # `commanded` before `pump.deliver` runs it, so after a pump
                    # fault the fluid and supplement figures would count the very
                    # delivery that failed.
                    print(f"  ended: {session.stopped_because}")
                    _close_interval(session, args)
                    raise
                if census is None:
                    # The return first, then the summary: Ctrl-C was the operator
                    # stopping the session, and the animal going home is what is left
                    # to do. Exit 130, as Ctrl-C at the return prompt exits.
                    _close_interval(session, args)
                    if session.phase:
                        _summary(session, None)
                    _interrupted(session)
                    return 130
                # **The summary first, then the return** (final review I3): the stop
                # reason and the supplement are what an operator needs while the
                # animal is still out, and the return is typed once it is home. In a
                # `try`, so a summary that fails to print still reaches the return.
                try:
                    _summary(session, census)
                finally:
                    interrupted = _close_interval(session, args)
                if interrupted:
                    _interrupted(session)
                    return 130
                return 1 if census.hangs else 0
            finally:
                if session.opened_wall_at is not None and session.ended_wall_at is None:
                    session.end(how="wlx run")

    if args.command == "console":
        wants_write = bool(args.set) or args.stop
        if wants_write and not args.actor:
            print(
                "refused: --set/--stop changes a running session, and every "
                "welfare-affecting action must record its actor (S9a §6) -- pass "
                "--as <who>. A write with no actor is refused here rather than "
                "defaulting to a name, because a forgeable or invented actor is "
                "worse than none.",
                file=sys.stderr,
            )
            return 1

        commands: list[_link.Command] = []
        for assignment in args.set:
            name, sep, raw = assignment.partition("=")
            # Final-review minor: the name was never checked, so `--set =0.5` built a
            # `SetParameter(name="", ...)` and sent it, to be refused by the session
            # over a socket. `--link` was hardened against exactly this shape of
            # unchecked split and this was not. A console that can tell it has
            # nonsense should say so here, where the person who typed it is looking,
            # rather than spending a round trip to be told by a machine with an
            # animal in a chair on it.
            if not sep or not name:
                print(
                    f"refused: --set {assignment!r} is not NAME=VALUE -- a parameter "
                    f"name is required before the '='",
                    file=sys.stderr,
                )
                return 1
            try:
                value = float(raw)
            except ValueError:
                print(
                    f"refused: --set {assignment!r} is not NAME=VALUE with a "
                    f"numeric VALUE",
                    file=sys.stderr,
                )
                return 1
            commands.append(_link.SetParameter(name=name, value=value, by=Box(args.actor)))
        if args.stop:
            commands.append(_link.Stop(by=Box(args.actor)))

        with _link.ZmqConsole(args.sub, args.req) as console:
            # `send()` is inside this same `try` -- fix round 1, IMPORTANT 1: a
            # second `send()` reads the *previous* command's reply first
            # (`ZmqConsole.send`'s own docstring) and raises `TimeoutError`,
            # exactly like `receive()`, if a gone or too-slow session never
            # answers. `--set X --stop` -- this subcommand's own advertised
            # usage two paragraphs up -- sends two commands, so a raw traceback
            # from an uncaught `send()` was not a hypothetical: nothing before
            # this exercised a second command, because every earlier test sent
            # at most one.
            try:
                for command in commands:
                    console.send(command)
                # Watches until the session says it has stopped, or the
                # operator interrupts -- "the console prints frames as trials
                # run" is a live view, not a one-shot query. `stopped_because`
                # is the session's own last word (`taskd.Session.run`'s
                # `publish()` fires it on every stop path), so waiting for it
                # rather than for `receive()` to time out is what lets this
                # exit on a natural end instead of after 5 idle seconds.
                while True:
                    frame = console.receive()
                    if isinstance(frame, (_link.Drawn, _link.GazeNow)):
                        # A demo's screen (demo mode §3.9), or where the eyes are now (the
                        # eye-calibration block's Task 12): not a frame this console shows, and
                        # alive all the same -- it ended this receive's wait, so a demo that is
                        # only drawing never reads as a session gone quiet.
                        continue
                    print(render(frame))
                    print()
                    # A session's stop ends the watch -- unless `wlx taskd` sent it,
                    # whose stream goes on between runs and while idle (the b3a-1
                    # plan, decision 9): watched until Ctrl-C.
                    if (
                        isinstance(frame, _link.Telemetry)
                        and not frame.service
                        and frame.stopped_because
                    ):
                        break
            except KeyboardInterrupt:
                # Final-review minor: this used to fall through to `return 0`, so a
                # watch somebody walked away from and an operator who saw the
                # session stop cleanly left the same trace. 130 is the shell's own
                # convention for SIGINT (128 + 2), so a wrapper that only reads the
                # exit code can still tell them apart -- and the line says which,
                # for a person reading a terminal rather than a status.
                print(
                    "console: interrupted -- the session is still running; "
                    "nothing here stops it (use --stop for that)",
                    file=sys.stderr,
                )
                return 130
            except TimeoutError as exc:
                print(f"console: {exc}", file=sys.stderr)
                return 1
            except _link.FrameError as exc:
                # Fix round 2, M-a: before this, a frame `decode` could not use --
                # a mismatched schema (`_link.SchemaMismatch`) or one that did not
                # decode at all -- crashed this loop with a traceback instead of
                # the sentence `wlx serve` already shows for the same case
                # (`serve.Server._listen`'s `Hub.reject`).
                print(f"console: {exc}", file=sys.stderr)
                return 1
        return 0

    if args.command == "review":
        _require_file(args.task, "task")
        _require_file(args.allocation, "--allocation")
        allocation = _load_allocation(args.allocation)
        print(render_review(_load_task(args.task), allocation.task_events))
        return 0

    if args.command == "describe":
        return _describe(args)

    _require_file(args.task, "task")
    _require_file(args.allocation, "--allocation")
    _require_file(args.rig, "--rig")
    task = _load_task(args.task)
    allocation = _load_allocation(args.allocation)
    rig = _load_rig(args.rig)
    # The default in the place of a record that will not load, said below (XC-352's E1).
    calibration, unloaded = _calibration_or_default(rig, args.rig)
    # **Read only when a stereoscope setup is checked** (XC-375): direct view reads nothing from
    # it, and `wlx run` does not read it there either.
    reads_settings = "stereoscope" in _checked_views(task, args.view)
    if reads_settings:
        _require_file(args.subject_settings, "--subject-settings")
    settings = (
        _load_subject_settings(args.subject_settings)
        if args.subject_settings is not None and reads_settings
        else None
    )
    geometries = _setups(task, rig, args.view, settings)
    # The settings' own warnings (XC-352's C7 and H4): ignored in direct view; a half-IPD
    # outside the drawn optics, through the stereoscope. A check names no animal, so whose
    # settings they are is the session's to warn of.
    setup = (
        warnlist.of_setup(rig, settings.subject, settings.half_ipd_cm, settings,
                          args.subject_settings)
        if settings is not None
        else warnlist.of_ignored_settings(args.subject_settings)
        if args.subject_settings is not None and geometries
        else []
    )
    for geometry in geometries:
        print(f"checked against: {_setup_words(geometry.view, geometry.half_ipd_cm)}")
    print(f"calibration: {_calibration_words(calibration)}")
    # One list across the setups, each finding once: most findings are the task's own
    # and read the same in every setup, while check 8's name the field they failed in.
    findings: list = []
    for geometry in geometries or [None]:
        for finding in check_task(task, allocation, geometry=geometry, calibration=calibration,
                                  source=args.task):
            if finding not in findings:
                findings.append(finding)
    # **The calibration's own warnings first**, as `wlx run` lists them: a record that will not
    # load, always, since the task was checked against the default in its place (XC-352's E1);
    # and with a kind, the calibration's age or the default (without one there is no session to
    # judge them for). The deployment's are `wlx run`'s: a check names none.
    rig_warnings = (warnlist.of_unloaded(unloaded) if unloaded else []) + (
        [] if args.session_kind is None
        else warnlist.of_calibration(calibration, date.fromtimestamp(time.time()),
                                     unloaded=bool(unloaded))
    ) + setup
    outside = (
        [] if args.session_kind is None else warnlist.refused(rig_warnings, args.session_kind)
    )
    # Each sentence through `_printable`: a finding quotes the task it was found in.
    for entry in rig_warnings:
        marker = "refused " if entry in outside else "warning "
        print(f"{marker} {_printable(entry.code):28} {_printable(entry.detail)} "
              f"(accepted in {', '.join(entry.accepted_in) or 'no session kind'})")
    for finding in findings:
        marker = (
            "refused " if finding.refuses(args.session_kind)
            else "warning " if finding.is_warning
            else "review  "
        )
        kinds = f" (accepted in {', '.join(finding.accepted_in)})" if finding.is_warning else ""
        print(f"{marker} {_printable(finding.code):28} {_printable(finding.detail)}{kinds}")

    refusing = outside + [f for f in findings if f.refuses(args.session_kind)]
    if refusing:
        print(
            f"\n{len(refusing)} blocking finding(s): task refused"
            + ("" if args.session_kind is None else f" in a {args.session_kind} session")
        )
        return 1
    warned = rig_warnings + [f for f in findings if f.is_warning]
    notes = [f for f in findings if not f.is_warning]
    if warned:
        # The engine B plan, call 29.
        print(f"\n{len(warned)} warning(s), each accepted only in the session kinds it names: "
              f"the task loads")
    if notes:
        print(f"\n{len(notes)} non-blocking finding(s): task needs human review")
    # Neither the task's findings nor the calibration's own warnings (the engine B final
    # review): a check that has just said a warning is not one with nothing to say.
    if not findings and not warned:
        print("no findings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
