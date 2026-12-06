#!/usr/bin/env python3
"""Which modules this change needs mutated, and with what flag.

The full sweep re-runs the whole suite once per function -- twenty-nine modules and
566 functions on 2026-09-30 -- and it grows with every module and every test. This
selects the subset a change can actually have affected, so a push pays for what it
touched. **The full sweep still runs nightly** (`.github/workflows/ci.yml`), and
that is not decoration: see "What this can miss", below.

**`--shard K/N` cuts by function, not by module (PI, 2026-09-30).** The selected
modules' functions are one list -- modules by name, each module's functions in
`mutate.py --all`'s own order -- cut into `N` contiguous chunks whose sizes differ by
at most one. Shard `K` runs chunk `K` as one `mutate.py --all --only <its part>` per
module it touches, so a module can be split between two machines. Until then a
module was kept whole and the modules balanced by function count, which left
`serve` (60 functions) alone on one machine for 2h42m of a push's gate (run
36737681413, read 2026-09-30) however many machines there were. See `shard_plan`.

**The nightly cuts by time (`--by-time`, since 2026-12-02; XC-500).** Equal counts
stopped being equal work: build E's sweep 46424030115 gave shard 4 (57 `check`
functions) 10.0 map-runs of mutants and shard 18 (57 functions) 0.3, and its next,
46622835141, cancelled shard 4 at six hours twice. Each function now weighs what its
mutant took in full sweeps' logs (`SWEEP_WEIGHTS`, written by `tools/sweep_weights.py`),
and the same contiguous order is cut where the weight, not the count, reaches each
shard's share. Every by-time shard builds its map, whatever its count (`run`).

**A new module cannot silently escape the gate.** Every file in `wl_xcon/`
must appear in `RETURNS` or in `EXEMPT` with a reason, and this script fails if one
does not. That is the actual hazard here -- `findings.py` was added earlier today and
was never added to the workflow's hand-maintained module list, so it would have gone
ungated indefinitely without anyone noticing. A list you have to remember to update is
a list that is wrong.

**What this can miss, stated rather than implied.** Mutation coverage is a property of
a module *and* the tests that cover it. Selecting on changed files catches the two
common cases -- the module changed, or its own test file changed -- and misses one:
deleting or weakening a test in `test_a.py` that happened to be the only thing
covering a function in `b.py`. Nothing in a diff makes that visible, so the nightly
full sweep is what catches it. Anything structural (`conftest.py` and the shared
test helpers beside it, `mutate.py` and its progress plugin, `pyproject.toml`, `tasks/`) escalates to a full
sweep here rather than being reasoned about, because those change what every test
sees.

**One map and one restored suite a job** (CI-time design §4.2 and §4.5; the PI's Q2,
"In this build", 2026-11-21). A job of at least `MAP_FROM` functions first runs
`mutate.py --build-map`: one unbroken run of the whole suite under coverage, which is the
job's baseline and also records which tests reach each function. Every module's
`mutate.py --all` then takes `--map`, so each mutant runs its likely tests first and no
module runs a baseline or a restored suite of its own, and the job ends with one
`mutate.py --restored`. That is one unbroken run a job, the map, and one restored run,
where there were two a module. What each module's baseline guarded -- that the tree it
sweeps is the green one -- the map's hash now guards: `mutate.py --map` refuses a tree
that no longer hashes as the map's run saw it, so a module left changed by the one
before it stops the next before any mutant. A failed map build fails the job and sweeps
nothing. A smaller job runs exactly as it did before the map, each module with its own
baseline and restored suite (`run`).
"""

from __future__ import annotations

import argparse
import bisect
import functools
import importlib.util
import json
import math
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "wl_xcon"

#: Module -> what a neutered body returns, which decides how sharp the answer is.
#: `[]` for modules whose functions return lists that callers concatenate: it fails
#: exactly the tests covering that function, so "1 failed" localises the coverage.
#: `None` breaks the concatenation and fails everything at once -- still proof the
#: function is load-bearing, but no longer proof any single test isolates it.
#: See `mutate.mutate`'s docstring; these values are the ones the workflow used
#: when the list lived in YAML.
RETURNS: dict[str, str] = {
    "actor": "None",
    "animals": "None",
    "signin": "None",
    "screen": "None",
    "exact": "None",
    "check": "[]",
    "findings": "None",
    "encode": "[]",
    "calibration": "[]",
    "gaze": "[]",
    "saccade": "None",
    "run": "None",
    "simulate": "None",
    "simeye": "None",
    "pointer": "None",
    "demoscreen": "None",
    "demo": "None",
    "review": "None",
    "record": "None",
    "geometry": "None",
    "task": "None",
    "codes": "None",
    "components": "None",
    "cli": "None",
    "marks": "None",
    "preflight": "None",
    "service": "None",
    "stranded": "None",
    "taskd": "None",
    "photometry": "None",
    "eye": "None",
    "dio": "None",
    "bounds": "None",
    "welfare": "None",
    "scheduler": "None",
    "link": "None",
    "health": "None",
    "web": "None",
    "serve": "None",
    "levels": "None",
    "resume": "None",
    "viewport": "None",
    "warnlist": "None",
    "hostclock": "None",
    "codelog": "None",
    "cones": "None",
    "cam16": "None",
    "colordef": "None",
    "declarations": "None",
    "variation": "None",
    "drawings": "None",
    # Build E: the display's shared-memory region (ADR-0013). Its tests need Linux and the built
    # display/ binaries, so the mutation jobs build them and set WLX_REQUIRE_DISPLAY=protocol.
    "shm": "None",
    # Build E: what crosses to the display (the layout message, the setup, the live numbers). Its
    # Rust reader's tests are `display` tests; its own run everywhere.
    "display": "None",
    # The paradigms build: the name rule, the paradigm, config and designing declarations, the
    # versions and the parser's read of declared literals.
    "library": "None",
}

#: Modules with nothing to neuter, and why. An entry here is a claim someone made,
#: which is the point: the alternative is a module quietly absent from both lists.
EXEMPT: dict[str, str] = {
    "__init__": "package marker",
    "look": "dataclass definitions only; no functions to neuter",
}

#: Changes that alter what every test sees, so reasoning about a subset is not
#: sound. Escalate rather than be clever.
GLOBAL = (
    "tests/conftest.py",
    # An autouse fixture: it changes object lifetimes in test_serve.py and test_cli.py.
    "tests/_zmq_release.py",
    # The one frame test_health.py, test_web.py and test_serve.py build their cases on.
    "tests/_frames.py",
    # What test_gaze.py and test_saccade.py read a frame's builds with (XC-413, XC-414): the hot-path
    # tests see only what it counts.
    "tests/_builds.py",
    "tools/mutate.py",
    # Loaded into every suite `mutate.py` runs; it decides what a stopped suite read.
    "tools/suite_progress/wlx_suite_progress.py",
    # The map's coverage configuration (`mutate.py --build-map`): it decides which tests a
    # mutant runs first, so a change to it changes every module's selected runs.
    "tools/suite_progress/coverage.ini",
    "tools/mutation_gate.py",
    "pyproject.toml",
    ".github/workflows/ci.yml",
)

#: A job of at least this many functions builds a map (`run`); a smaller one runs as it
#: did before the map. **An estimate, not a measurement** (CI-time design §4.5): the
#: map is one suite under coverage, about 25 min, against about 100 s it saves a
#: mutant, so it pays from roughly 15 functions. The first nightly under the CI-time
#: build measures both sides, and this is tuned from what it reads.
MAP_FROM = 15

#: **What `--by-time` cuts by** (XC-500): each function's mutant measured in *map-runs*,
#: its seconds in a full sweep's log over the seconds that shard's map took, so a function
#: weighs the same whichever of GitHub's runners measured it. `tools/sweep_weights.py`
#: writes it from full sweeps' logs; refreshing it means a new dated file and this line.
#: An `estimates.json` beside it weighs what no log timed (`load_weights`). Since
#: 2026-12-06: sweep 47513514864, whose shard 15 hit six hours on `drawings`, a module
#: the 2026-12-02 weights had never timed and so weighed at the median of every weight,
#: 0.0086 map-runs, where its functions measured 0.11-0.68. On `paradigms`, sweep
#: 47539866157, whose shard 15 hit six hours on `drawings` the same way: this branch's
#: own weights, the drawings sweep's measurements standing in for what it never timed.
SWEEP_WEIGHTS = (
    ROOT
    / "docs"
    / "measurements"
    / "github-actions"
    / "2026-12-06-paradigms-sweep-weights"
    / "weights.json"
)


def declared_modules() -> set[str]:
    return {p.stem for p in (ROOT / PACKAGE).glob("*.py")}


def undeclared() -> set[str]:
    """Modules on disk that neither list mentions. Always an error."""
    return declared_modules() - set(RETURNS) - set(EXEMPT)


def select(changed: list[str], *, changed_only: bool = False) -> tuple[list[str], str]:
    """(modules to mutate, why). Pure, so the reasoning is testable.

    `changed_only=True` is what `--changed-only` passes -- a push or pull request.
    A full sweep is now roughly six hours (2026-09-27; see docs/CHECKPOINT.md's CI
    row), so a push runs only what its own diff can have affected and **never
    escalates at all** (the controller's ruling, 2026-09-27, on the PI's intent:
    "the full check nightly only"); the sharded nightly `--all` sweep covers every
    escalation case instead.

    There are exactly two ways below that this function would otherwise escalate
    to every module -- a GLOBAL path, and a `tasks/` path, since reference tasks
    are inputs to many tests just as a GLOBAL file changes what every test sees --
    and `changed_only` is checked in both, not in one and forgotten in the other.
    Each says, when it would have escalated, that it did not and that the nightly
    sweep covers it, so the log does not read like a full check that happened to
    select nothing. **Not escalating adds nothing; it never removes anything**: the
    modules the change touched directly, and their own test files, are still swept
    beside a shared path (2026-09-28 -- until then a shared path returned an empty
    selection early, so a push touching `conftest.py` and `serve.py` swept neither).
    **If a third escalation path is ever added here, it must get
    the same `if changed_only` treatment**, or `--changed-only` silently stops
    meaning "never escalates" for that one path -- `tests/test_mutation_gate.py`'s
    `test_every_escalation_path_in_select_is_covered_by_changed_only` is what would
    need a new case added alongside the new path.
    """
    # Under --changed-only a shared path adds nothing -- but it never *removes*
    # anything either: the modules the change touched directly are still swept below
    # (fix of 2026-09-28; until then a shared path returned an empty selection early,
    # so a push touching `conftest.py` and `serve.py` swept neither).
    not_escalated = ""
    if any(path in GLOBAL for path in changed):
        hit = next(path for path in changed if path in GLOBAL)
        if not changed_only:
            return sorted(RETURNS), f"{hit} changed; it alters what every test sees"
        not_escalated = (
            f"{hit} changed; --changed-only does not escalate on it -- "
            f"the nightly full sweep covers it"
        )
    elif any(path.startswith("tasks/") for path in changed):
        if not changed_only:
            return sorted(RETURNS), "tasks/ changed; reference tasks are inputs to many tests"
        not_escalated = (
            "tasks/ changed; --changed-only does not escalate on it -- "
            "the nightly full sweep covers it"
        )

    chosen: set[str] = set()
    for path in changed:
        if path.startswith(f"{PACKAGE}/") and path.endswith(".py"):
            stem = Path(path).stem
            if stem in RETURNS:
                chosen.add(stem)
        elif path.startswith("tests/test_") and path.endswith(".py"):
            # `tests/test_gaze.py` covers `wl_xcon/gaze.py`. A test file with
            # no module of that name -- `test_reference_tasks.py` -- selects nothing,
            # and the nightly is what covers the gap that leaves.
            stem = Path(path).stem[len("test_") :]
            if stem in RETURNS:
                chosen.add(stem)
    if not_escalated:
        return sorted(chosen), f"{not_escalated}; swept: changed modules and their own test files"
    return sorted(chosen), "changed modules and their own test files"


@functools.cache
def _load_mutate():
    """`tools/mutate.py`, loaded by path: this directory is not a package.

    The gate reads `_function_names` from it rather than keeping a copy. The names
    a shard hands `mutate.py --only` must be names `mutate.py --all` lists, or
    `--only` refuses them; one listing cannot disagree with itself, and a copy is a
    test that can agree with itself while disagreeing with the tool.
    """
    spec = importlib.util.spec_from_file_location(
        "wlx_mutate_listing", Path(__file__).resolve().parent / "mutate.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def module_functions(module: str) -> list[str]:
    """What `tools/mutate.py --all wl_xcon/<module>.py` would mutate, in its order.

    `mutate._function_names` itself: every `def`, module-level or a method, read
    with `ast` and never a pattern (CLAUDE.md: "a tool that reasons about code asks
    the parser"), and **each name once** -- `mutate()` neuters every definition of
    a name together, so `publish` in three classes is one target. That is what
    keeps a shard boundary from splitting one name between two machines.
    """
    source = (ROOT / PACKAGE / f"{module}.py").read_text()
    return _load_mutate()._function_names(source)


def shard_targets(
    modules: list[str], functions: dict[str, list[str]] | None = None
) -> list[tuple[str, str]]:
    """Every `(module, function)` a sweep of `modules` mutates, in one fixed order:
    modules by name, and each module's functions as `module_functions` lists them.

    Sorted here rather than trusted from the caller, so the order -- and with it
    every shard -- depends only on which modules were selected. `functions`, when
    given, is used instead of reading `wl_xcon/*.py`, which is what lets a test
    prove the chunking without depending on the package's current shape.
    """
    if functions is None:
        functions = {module: module_functions(module) for module in modules}
    return [(module, name) for module in sorted(modules) for name in functions[module]]


def _chunk(total: int, k: int, n: int) -> tuple[int, int]:
    """`[start, end)` of the `k`-th (1-based) of `n` contiguous chunks of `total`.

    Sizes differ by at most one, and the first `total % n` chunks take the extra
    one each; with `n > total` the last `n - total` chunks are empty.
    """
    size, extra = divmod(total, n)
    start = (k - 1) * size + min(k - 1, extra)
    return start, start + size + (1 if k <= extra else 0)


def shard_plan(
    modules: list[str],
    k: int,
    n: int,
    functions: dict[str, list[str]] | None = None,
    weights: dict[str, float] | None = None,
) -> list[tuple[str, list[str]]]:
    """Shard `k` of `n`: `[(module, [function, ...]), ...]`, in `shard_targets` order.

    Given `weights` (`load_weights`; `--by-time`), the chunks hold near-equal weight
    instead of near-equal counts (`_weighted_chunk`), in the same order and as contiguous.

    **Split by function, not by module (PI, 2026-09-30; the module docstring says
    why).** A module is cut wherever its chunk ends, and each machine runs
    `mutate.py --all --only` on its part of each module it touches.

    The flat target list is cut into `n` contiguous chunks whose sizes differ by at
    most one (`_chunk`). Contiguous rather than dealt round-robin so a shard spans
    few modules: each module it touches costs one `mutate.py` call, and in a job
    under `MAP_FROM` (`run`) one baseline and one restored suite too. A name is
    one target however many times it is defined (`module_functions`), so no
    boundary can fall inside it. Nothing here depends
    on the order modules were given or on anything but the inputs, so every CI job
    computes the same shards while seeing only its own `k`.
    """
    targets = shard_targets(modules, functions)
    if weights is None:
        start, end = _chunk(len(targets), k, n)
    else:
        start, end = _weighted_chunk(target_weights(targets, weights), k, n)
    plan: list[tuple[str, list[str]]] = []
    for module, name in targets[start:end]:
        if plan and plan[-1][0] == module:
            plan[-1][1].append(name)
        else:
            plan.append((module, [name]))
    return plan


def load_weights(path: Path = SWEEP_WEIGHTS) -> dict[str, float]:
    """`{"module.function": map-runs}` from `path` (`SWEEP_WEIGHTS`), refusing a weight that
    is negative or not a finite number: either would bend every boundary after it.

    With the `estimates.json` beside `path`, if there is one: the weights a person set for
    functions no log timed (a job cancelled before them), each with the rule it came from
    in that folder's README. A name both measured and estimated is refused rather than one
    silently chosen: the estimate is stale, and which one the cut used would not show."""
    weights = json.loads(path.read_text(encoding="utf-8"))["weights"]
    beside = path.with_name("estimates.json")
    if beside.exists():
        estimates = json.loads(beside.read_text(encoding="utf-8"))["estimates"]
        both = sorted(set(weights) & set(estimates))
        if both:
            raise SystemExit(
                f"{beside}: {', '.join(both)} measured in {path.name} too; drop the estimate"
            )
        weights = {**weights, **estimates}
    for name, weight in weights.items():
        if not isinstance(weight, (int, float)) or not math.isfinite(weight) or weight < 0:
            raise SystemExit(f"{path}: {name} weighs {weight!r}, not a finite number >= 0")
    return {name: float(weight) for name, weight in weights.items()}


def target_weights(targets: list[tuple[str, str]], weights: dict[str, float]) -> list[float]:
    """Each target's weight, in order: its own; for a function no sweep has weighed yet,
    its module's median; for a module none has, the median of every weight."""
    by_module: dict[str, list[float]] = {}
    for name, weight in weights.items():
        by_module.setdefault(name.split(".", 1)[0], []).append(weight)
    medians = {module: statistics.median(each) for module, each in by_module.items()}
    overall = statistics.median(weights.values()) if weights else 1.0
    return [
        weights.get(f"{module}.{name}", medians.get(module, overall))
        for module, name in targets
    ]


def _weighted_chunk(weights: list[float], k: int, n: int) -> tuple[int, int]:
    """`[start, end)` of the `k`-th (1-based) of `n` contiguous chunks of near-equal weight.

    A target belongs to the chunk its weight's midpoint falls in, the whole weight cut at
    `n` equal marks, so no chunk is more than one target's weight off its share. Every
    target lands in exactly one chunk, in order. Weighing nothing, it is `_chunk`.
    """
    total = sum(weights)
    if total <= 0:
        return _chunk(len(weights), k, n)
    middles = []
    before = 0.0
    for weight in weights:
        middles.append(before + weight / 2)
        before += weight

    def mark(j: int) -> int:
        return len(weights) if j >= n else bisect.bisect_left(middles, j * total / n)

    return mark(k - 1), mark(k)


def parse_shard(value: str) -> tuple[int, int]:
    """Parse `"K/N"` for `--shard`, refusing with a reason rather than a guess.

    `argparse`'s default message for a bad `type=` value is "invalid parse_shard
    value", which does not say what is wrong. `"0/6"` (K below 1), `"7/6"` (K above
    N), `"a/b"` (not integers) and `"3"` (no `/` at all) each get their own
    sentence, naming the value it was given.
    """
    parts = value.split("/")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise argparse.ArgumentTypeError(
            f"--shard wants K/N as two positive integers (e.g. 1/12), got {value!r}"
        )
    k, n = int(parts[0]), int(parts[1])
    if n < 1:
        raise argparse.ArgumentTypeError(f"--shard's N must be at least 1, got {value!r}")
    if k < 1 or k > n:
        raise argparse.ArgumentTypeError(
            f"--shard's K must be between 1 and N ({n}), got {value!r}"
        )
    return k, n


def changed_files(base: str | None) -> list[str] | None:
    """Paths changed since `base`, or `None` when that cannot be determined."""
    if not base or set(base) == {"0"}:
        return None
    result = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        cwd=ROOT, capture_output=True, text=True,
    )
    if result.returncode != 0:
        return None
    return [line for line in result.stdout.splitlines() if line]


def function_count(plan: list[tuple[str, list[str] | None]]) -> int:
    """How many functions `plan` mutates: an entry's `--only` part, or the whole
    module's listing (`module_functions`) when its entry is `None`."""
    return sum(
        len(only) if only is not None else len(module_functions(module))
        for module, only in plan
    )


def _way(count: int, *, dry: bool = False, map_from: int = MAP_FROM) -> str:
    """The line saying whether a job of `count` functions builds a map: printed before
    the build, so it says `building`, and `mutate.py --build-map` then prints its own
    `map:` line with what it built and its time; a dry run says `would build`. A shard cut
    by time builds one at any count (`map_from` 1; `run` says why)."""
    if count >= map_from:
        verb = "would build" if dry else "building"
        why = f"MAP_FROM = {MAP_FROM}" if map_from == MAP_FROM else "cut by time"
        return f"map: {verb} for {count} function(s) ({why})"
    return (
        f"no map: {count} function(s), under MAP_FROM = {MAP_FROM}; "
        f"each module runs its own baseline and restored suite"
    )


def run(plan: list[tuple[str, list[str] | None]], *, map_from: int = MAP_FROM) -> int:
    """One `mutate.py --all` per module, in order: the whole module when its entry
    is `None`, and `--only` its part of the module when a shard cut it.

    From `MAP_FROM` functions, the job's one map comes first (`--build-map`) and
    every module is passed it (`--map`), then one `--restored` suite closes the job
    (the module docstring says why). The map sits in a fresh temporary directory,
    outside the repository so it is no part of the tree it describes, and is removed
    however the job ends. A map that cannot be built fails the job before any
    module runs. Under `MAP_FROM` the commands are exactly those before the map.

    `map_from` is 1 for a shard cut by time (`--by-time`): such a cut can make a shard of a
    few heavy functions, each weighed running its mapped selection, and unmapped each would
    run the whole suite instead.
    """
    count = function_count(plan)
    print(f"\n{_way(count, map_from=map_from)}", flush=True)
    if count < map_from:
        return _sweep(plan, None)
    scratch = tempfile.mkdtemp(prefix="wlx-mutation-map-")
    try:
        return _sweep(plan, str(Path(scratch) / "map.json"))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _sweep(plan: list[tuple[str, list[str] | None]], mapped: str | None) -> int:
    """`run`'s commands, with the map at `mapped`, or none when it is `None`."""
    # -u: each verdict line leaves when it is reached, so CI timestamps it truthfully
    # and a cancelled job loses no verdict it already reached (XC-331).
    mutate = [sys.executable, "-u", "tools/mutate.py"]
    if mapped is not None:
        command = [*mutate, "--build-map", mapped]
        print(f"\n=== map ({' '.join(command[3:])}) ===", flush=True)
        code = subprocess.run(command, cwd=ROOT).returncode
        if code != 0:
            print(
                f"\nMAP BUILD FAILED: mutate.py --build-map exited {code}; the job has "
                f"no baseline, so no module was swept"
            )
            # The gate's own banner too, so a reader grepping a shard for it finds this one.
            print("\nMUTATION GATE FAILED: map build")
            return 1
    failures = []
    for module, only in plan:
        command = [*mutate, "--all"]
        if only is not None:
            command += ["--only", ",".join(only)]
        if RETURNS[module] != "[]":
            command += ["--returns", RETURNS[module]]
        if mapped is not None:
            command += ["--map", mapped]
        command.append(f"{PACKAGE}/{module}.py")
        print(f"\n=== {module} ({' '.join(command[3:])}) ===", flush=True)
        if subprocess.run(command, cwd=ROOT).returncode != 0:
            failures.append(module)
    if mapped is not None:
        # The job's one restored suite: under the map no module ran its own.
        command = [*mutate, "--restored"]
        print(f"\n=== restored ({' '.join(command[3:])}) ===", flush=True)
        if subprocess.run(command, cwd=ROOT).returncode != 0:
            failures.append("restored suite")
            # The review's M4. The map's run, under coverage, was this job's only
            # baseline, so a test red only without coverage (a race the tracer's slowdown
            # hides) went red unseen in every mutant that selected it, and read caught.
            print(
                "\nRESTORED SUITE RED: this job's verdicts are void. No plain suite ran "
                "before its mutants (the map's run, under coverage, was the baseline), so "
                "a catch above may be a test red without any mutant."
            )
    if failures:
        print(f"\nMUTATION GATE FAILED: {', '.join(failures)}")
        return 1
    print(f"\nmutation gate passed: {len(plan)} module(s)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--all", action="store_true", help="every module (the nightly, and workflow_dispatch)"
    )
    parser.add_argument("--base", help="git ref to diff against")
    parser.add_argument(
        "--changed-only",
        action="store_true",
        help=(
            "only modules whose own source or test file changed; never escalates on "
            "GLOBAL (pushes and pull requests -- the nightly --all sweep covers the "
            "rest)"
        ),
    )
    parser.add_argument(
        "--shard",
        type=parse_shard,
        metavar="K/N",
        help=(
            "run only the K-th of N contiguous, near-equal chunks of the selected "
            "modules' functions, a module cut wherever its chunk ends (see "
            "shard_plan)"
        ),
    )
    parser.add_argument(
        "--by-time",
        action="store_true",
        help=(
            "with --shard: chunks of near-equal measured time, not count (SWEEP_WEIGHTS; "
            "the nightly), each building its map"
        ),
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.by_time and not args.shard:
        parser.error("--by-time cuts --shard's chunks; give --shard K/N as well")

    missing = undeclared()
    if missing:
        # Loud and fatal on purpose. A module absent from both lists is ungated, and
        # nothing else in this repository would ever say so. This guard fires before
        # --all, --changed-only or --shard are even looked at, so no mode can skip it.
        print(
            f"UNDECLARED MODULE(S): {', '.join(sorted(missing))}\n"
            f"Add each to RETURNS in tools/mutation_gate.py, or to EXEMPT with a "
            f"reason. A module in neither list is silently ungated."
        )
        return 1

    if args.all:
        modules, why = sorted(RETURNS), "--all"
    else:
        changed = changed_files(args.base)
        if changed is None:
            modules, why = sorted(RETURNS), f"cannot diff against {args.base!r}; not guessing"
        else:
            modules, why = select(changed, changed_only=args.changed_only)

    print(f"mutation gate: {len(modules)} module(s) -- {why}")
    print(f"  selected: {', '.join(modules) if modules else '(none)'}")

    # --shard is literal: it cuts the functions of whatever `modules` already is,
    # never re-expanding it. `ci.yml` pairs it with `--all` (the nightly) and with
    # `--changed-only` (a push); a small selection cut twelve ways is mostly empty
    # shards, and an empty shard passes at once.
    plan: list[tuple[str, list[str] | None]] = [(module, None) for module in modules]
    if args.shard and modules:
        k, n = args.shard
        functions = {module: module_functions(module) for module in modules}
        hollow = [module for module in modules if not functions[module]]
        if hollow:
            # Unsharded, `mutate.py --all` refuses a module it finds nothing in. A
            # module with no targets lands in no chunk, so sharded it would vanish
            # from every shard and the gate would pass having never examined it.
            # Every shard computes the whole list, so every shard refuses.
            print(
                f"NO FUNCTIONS TO MUTATE: {', '.join(hollow)}\n"
                f"`mutate.py --all` would refuse each one (no `def`, or source that "
                f"does not parse). Fix it, or move it to EXEMPT with a reason."
            )
            return 1
        targets = shard_targets(modules, functions)
        total = len(targets)
        weights = load_weights() if args.by_time else None
        chosen = shard_plan(modules, k, n, functions, weights)
        count = sum(len(names) for _, names in chosen)
        print(
            f"  shard {k}/{n}: {count} of {total} function(s), in {len(chosen)} "
            f"module(s) -- contiguous by module name, then by function"
        )
        if weights is not None:
            # What the cut expects, so a log can be held to it: each map-run is this job's
            # own map's seconds (`SWEEP_WEIGHTS`).
            each = dict(zip(targets, target_weights(targets, weights)))
            mine = sum(each[(module, name)] for module, names in chosen for name in names)
            unweighed = sum(f"{module}.{name}" not in weights for module, name in targets)
            print(
                f"  cut by time: {mine:.2f} of {sum(each.values()):.2f} map-runs of mutants "
                f"({SWEEP_WEIGHTS.relative_to(ROOT)}); {unweighed} function(s) not in it "
                f"or its estimates weighed at their module's median"
            )
        for module, names in chosen:
            print(f"    {module} ({len(names)}): {', '.join(names)}")
        if not chosen:
            print(
                f"  shard {k}/{n} is empty: {n} shard(s) requested for {total} "
                f"function(s); nothing to run"
            )
            return 0
        plan = chosen

    if not modules:
        print("  nothing this change could have affected; the nightly sweep covers the rest")
        return 0
    map_from = 1 if args.by_time else MAP_FROM
    if args.dry_run:
        # `run`'s own line, so a dry run says whether the job would build a map.
        print(f"  {_way(function_count(plan), dry=True, map_from=map_from)}")
        return 0
    return run(plan, map_from=map_from)


if __name__ == "__main__":
    raise SystemExit(main())
