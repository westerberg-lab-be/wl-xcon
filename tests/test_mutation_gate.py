"""Which modules a change needs mutated -- and the guard against one escaping.

The gate got cheaper by running less, so what matters is what it still runs. These
test the selection, and above all `undeclared()`: the workflow's hand-maintained
module list had silently omitted three modules, one of them the **welfare-critical**
one, while `docs/CHECKPOINT.md` described "a mutation gate over every module".
"""

from __future__ import annotations

import argparse
import ast
import datetime
import functools
import importlib.util
import json
import os
import random
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

_GATE = Path(__file__).resolve().parents[1] / "tools" / "mutation_gate.py"
_SPEC = importlib.util.spec_from_file_location("wlx_mutation_gate", _GATE)
gate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gate)


# ---------------------------------------------------------------------------
# The guard that made this safe to build at all
# ---------------------------------------------------------------------------


def test_every_module_on_disk_is_declared_or_exempt():
    """The whole reason a selective gate is defensible. A module in neither list is
    ungated, and before this existed three were: `bounds` -- the welfare-critical
    file -- plus `scheduler` and `findings`, none of which the workflow's
    hand-maintained list mentioned. A list you must remember to update is a list
    that is wrong."""
    assert gate.undeclared() == set(), (
        "add these to RETURNS, or to EXEMPT with a reason, in tools/mutation_gate.py"
    )


def test_the_welfare_critical_module_is_gated_not_exempt():
    """Named explicitly so no future tidying can move `bounds` into EXEMPT without a
    test failing. It is the one module CLAUDE.md requires a human to review."""
    assert "bounds" in gate.RETURNS
    assert "bounds" not in gate.EXEMPT


def test_exemptions_carry_a_reason():
    for module, reason in gate.EXEMPT.items():
        assert reason.strip(), f"{module} is exempt without saying why"


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def test_a_changed_module_selects_itself():
    modules, _ = gate.select(["wl_xcon/calibration.py"])
    assert modules == ["calibration"]


def test_a_changed_test_file_selects_the_module_it_covers():
    """Coverage is a property of module and tests together, so editing
    `test_gaze.py` can change whether `gaze.py`'s mutations are caught even though
    `gaze.py` did not move."""
    modules, _ = gate.select(["tests/test_gaze.py"])
    assert modules == ["gaze"]


def test_a_test_file_with_no_module_of_that_name_selects_nothing():
    modules, _ = gate.select(["tests/test_reference_tasks.py"])
    assert modules == []


def test_changes_are_unioned():
    modules, _ = gate.select(
        ["wl_xcon/eye.py", "tests/test_dio.py", "README.md"]
    )
    assert modules == ["dio", "eye"]


def test_documentation_alone_selects_nothing():
    modules, why = gate.select(["docs/CHECKPOINT.md", "README.md"])
    assert modules == []
    assert "changed modules" in why


@pytest.mark.parametrize(
    "path",
    [
        "tests/conftest.py",
        "tests/_zmq_release.py",
        "tests/_frames.py",
        "tests/_builds.py",
        "tools/mutate.py",
        "tools/suite_progress/wlx_suite_progress.py",
        "tools/suite_progress/coverage.ini",
        "pyproject.toml",
        ".github/workflows/ci.yml",
    ],
)
def test_a_structural_change_escalates_to_everything(path):
    """These change what every test sees, so reasoning about a subset is not sound.
    Escalating beats being clever about it."""
    modules, why = gate.select([path])
    assert modules == sorted(gate.RETURNS)
    assert path in why


def test_the_zmq_release_fixture_alone_escalates_though_it_names_no_module():
    """P4d-2b b1, Ruling 19. `tests/_zmq_release.py` is an autouse fixture that holds
    every `ZmqLink` and `ZmqConsole` in `test_serve.py` and `test_cli.py` until
    teardown. Editing it changes object lifetimes in both files, and with them what
    the `link`, `serve` and `cli` sweeps can catch. Its name is not `test_` plus a
    module, so the per-file rule selected nothing for it, and a push that changed
    only that file ran no sweep at all."""
    modules, why = gate.select(["tests/_zmq_release.py"])
    assert modules == sorted(gate.RETURNS)
    assert "tests/_zmq_release.py" in why


def test_a_task_change_escalates_because_tasks_are_test_inputs():
    modules, why = gate.select(["tasks/visual_search.py"])
    assert modules == sorted(gate.RETURNS)
    assert "tasks/" in why


def test_an_undiffable_base_runs_everything_rather_than_guessing():
    """A first push to a branch reports an all-zero `before`. Selecting nothing there
    would be a gate that silently did not run -- this repository's recurring bug."""
    assert gate.changed_files("0000000000000000000000000000000000000000") is None
    assert gate.changed_files("") is None
    assert gate.changed_files(None) is None


# ---------------------------------------------------------------------------
# The flags the sweeps actually get
# ---------------------------------------------------------------------------


def test_the_returns_flag_matches_what_the_module_needs():
    """`[]` for functions returning lists a caller concatenates, so a failure
    localises to the covering test; `None` elsewhere. Carried over from the workflow
    unchanged, and asserted because a wrong flag makes a sweep weaker without making
    it fail."""
    assert gate.RETURNS["check"] == "[]"
    assert gate.RETURNS["calibration"] == "[]"
    assert gate.RETURNS["run"] == "None"
    assert gate.RETURNS["bounds"] == "None"


# ---------------------------------------------------------------------------
# --shard: splitting the full sweep across parallel jobs (2026-09-27, PI "both"),
# by function rather than by module since 2026-09-30 (PI): `serve` alone held a
# shard for 2h42m in run 36737681413, and a module kept whole is a floor no
# number of machines can go under.
# ---------------------------------------------------------------------------

#: The real selection, sharded, is what the full sweep's matrix actually runs -- these
#: tests use it rather than a synthetic list so "every function lands in one shard"
#: means the functions a sweep would really mutate.
_MODULES = sorted(gate.RETURNS)

#: Every count CI or a person could plausibly ask for -- a push runs 12, a branch's sweep 16,
#: the full sweep 54 (24 from 2026-10-22, 36, 42, 45 and 50 before it) -- then one past the
#: work itself (the package held 566 functions on 2026-09-30, 964 on 2026-10-22, 1474 on
#: 2026-11-08).
_COUNTS = [*range(1, 13), 16, 24, 36, 42, 45, 50, 54, 100, 1000]


@functools.cache
def _functions() -> dict[str, list[str]]:
    """The gate's own listing of the real package, read once rather than once per
    shard, which parsed every module thousands of times over.
    `test_the_targets_are_...` pins that this listing is the one `shard_targets`
    reads when it is given none."""
    return {module: gate.module_functions(module) for module in _MODULES}


def _targets() -> list[tuple[str, str]]:
    return gate.shard_targets(_MODULES, _functions())


def _functions_of(plan: list[tuple[str, list[str]]]) -> list[tuple[str, str]]:
    return [(module, name) for module, names in plan for name in names]


def _all_shards(
    modules: list[str], n: int, functions: dict[str, list[str]] | None = None
) -> list[list[tuple[str, str]]]:
    """All `n` shards of `modules`; of the real package's, unless `functions` is given."""
    if functions is None and set(modules) <= set(_MODULES):
        functions = _functions()
    return [
        _functions_of(gate.shard_plan(modules, k, n, functions)) for k in range(1, n + 1)
    ]


def test_the_targets_are_the_modules_by_name_then_mutates_own_listing():
    """The flat list the shards cut: modules by name, and within each exactly what
    `tools/mutate.py --all` would run, in its order -- `_function_names` itself, so
    the gate cannot hand `--only` a name `mutate.py` does not list."""
    listing = gate._load_mutate()._function_names
    expected = [
        (module, name)
        for module in _MODULES
        for name in listing((gate.ROOT / gate.PACKAGE / f"{module}.py").read_text())
    ]
    assert _targets() == expected
    assert gate.shard_targets(list(reversed(_MODULES))) == expected


@pytest.mark.parametrize("n", _COUNTS)
def test_every_function_lands_in_exactly_one_shard(n):
    """Nothing lost, nothing twice, for every shard count -- and in order, since
    the shards are contiguous cuts of one list: laid end to end they are it."""
    shards = _all_shards(_MODULES, n)
    assert len(shards) == n
    assert [target for shard in shards for target in shard] == _targets()


@pytest.mark.parametrize("n", _COUNTS)
def test_shard_sizes_differ_by_at_most_one_and_the_earlier_ones_are_larger(n):
    sizes = [len(shard) for shard in _all_shards(_MODULES, n)]
    assert max(sizes) - min(sizes) <= 1
    # Pairwise rather than `sizes == sorted(...)`: pytest's diff of two thousand-long
    # lists takes two minutes to print when this fails.
    assert all(a >= b for a, b in zip(sizes, sizes[1:])), "a later shard is larger"


def test_shard_sizes_on_a_small_list_are_exactly_as_specified():
    """Ten functions over four shards: 3, 3, 2, 2 -- the extra two to the first
    two shards, never 3, 3, 3, 1."""
    functions = {"a": ["p", "q", "r", "s"], "b": ["t", "u", "v", "w", "x", "y"]}
    sizes = [len(shard) for shard in _all_shards(["a", "b"], 4, functions=functions)]
    assert sizes == [3, 3, 2, 2]


def test_a_shard_is_the_same_whatever_the_input_order_and_whatever_the_process():
    """Each CI job computes only its own `K`, with no shared state, so shard 5 of 12
    on one runner has to be shard 5 of 12 on every other. A fresh interpreter per
    hash seed is what a runner is: an in-process second call cannot see an order
    that comes from iterating a set, and a runner can."""
    shuffled = list(_MODULES)
    random.Random(20260930).shuffle(shuffled)
    assert gate.shard_plan(shuffled, 5, 12) == gate.shard_plan(_MODULES, 5, 12)

    outputs = set()
    for seed in ("0", "1", "2", "3"):
        result = subprocess.run(
            [sys.executable, str(_GATE), "--all", "--shard", "5/12", "--dry-run"],
            cwd=gate.ROOT,
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        assert result.returncode == 0, result.stdout + result.stderr
        outputs.add(result.stdout)
    assert len(outputs) == 1, "shard 5/12 differed between interpreters"
    (output,) = outputs
    for module, names in gate.shard_plan(_MODULES, 5, 12):
        assert f"    {module} ({len(names)}): {', '.join(names)}" in output


def _defined_more_than_once(module: str) -> set[str]:
    """Read here with `ast`, independently of the tool, so the test does not agree
    with the tool by construction."""
    tree = ast.parse((gate.ROOT / gate.PACKAGE / f"{module}.py").read_text())
    names = [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    return {name for name in names if names.count(name) > 1}


def test_a_name_defined_more_than_once_is_one_target_and_never_split(
    tmp_path, monkeypatch
):
    """`mutate()` neuters every definition of a name together, so `publish` in two
    classes is one mutant. Listed twice, it could land in two shards and run twice
    -- or, split, be half of an `--only` in each. Through the gate's real listing,
    on a module written here so the case exists whatever the package looks like."""
    (tmp_path / gate.PACKAGE).mkdir()
    (tmp_path / gate.PACKAGE / "worlds.py").write_text(
        "class Quiet:\n"
        "    def publish(self): ...\n"
        "def first(): ...\n"
        "class Loud:\n"
        "    def publish(self):\n"
        "        return 1\n"
        "def last(): ...\n"
    )
    monkeypatch.setattr(gate, "ROOT", tmp_path)

    assert gate.shard_targets(["worlds"]) == [
        ("worlds", "publish"),
        ("worlds", "first"),
        ("worlds", "last"),
    ]
    for n in range(1, 6):
        seen = [t for shard in _all_shards(["worlds"], n) for t in shard]
        assert seen.count(("worlds", "publish")) == 1, n


def test_no_name_the_package_defines_twice_is_split_or_repeated():
    """The same property on the real package, which has plenty: `link.publish`,
    `run.satisfied`, `serve.__init__`. The first assertion keeps this from passing
    vacuously the day nothing is defined twice."""
    repeated = {(m, name) for m in _MODULES for name in _defined_more_than_once(m)}
    assert len(repeated) > 10, repeated
    for n in range(1, 13):
        seen = [t for shard in _all_shards(_MODULES, n) for t in shard]
        for target in repeated:
            assert seen.count(target) == 1, (n, target)


def test_shards_past_the_function_count_are_the_trailing_ones_and_empty():
    """More shards than work: one function each to the first shards, and the
    extras are the highest-numbered ones, empty."""
    functions = {"a": ["x", "y"], "b": ["z"]}
    plans = [gate.shard_plan(["a", "b"], k, 5, functions=functions) for k in range(1, 6)]
    assert plans == [[("a", ["x"])], [("a", ["y"])], [("b", ["z"])], [], []]


def test_a_module_is_cut_between_shards_and_each_part_listed_under_it():
    """Six functions over three shards: `a` is cut after `q`, and shard 2 holds the
    rest of `a` and the start of `b` -- one `--only` call per module."""
    functions = {"a": ["p", "q", "r"], "b": ["s", "t"], "c": ["u"]}
    assert [gate.shard_plan(["c", "b", "a"], k, 3, functions=functions) for k in (1, 2, 3)] == [
        [("a", ["p", "q"])],
        [("a", ["r"]), ("b", ["s"])],
        [("b", ["t"]), ("c", ["u"])],
    ]


# ---------------------------------------------------------------------------
# --by-time (XC-500, 2026-12-02): a sweep's chunks hold near-equal measured time,
# not near-equal counts, because 57 `check` functions weighed thirty times 57 others
# ---------------------------------------------------------------------------


@functools.cache
def _weights() -> dict[str, float]:
    return gate.load_weights()


@pytest.mark.parametrize("n", _COUNTS)
def test_by_time_every_function_lands_in_exactly_one_shard_in_order(n):
    """The count cut's first property, kept: laid end to end, the shards are the list."""
    shards = [
        _functions_of(gate.shard_plan(_MODULES, k, n, _functions(), _weights()))
        for k in range(1, n + 1)
    ]
    assert [target for shard in shards for target in shard] == _targets()


@pytest.mark.parametrize("n", [12, 54, 100])
def test_by_time_each_shard_is_within_one_functions_weight_of_its_share(n):
    """What the cut is for: no shard holds more than its share and one function's weight,
    where by count `check`'s shards held thirty times what others did."""
    each = dict(zip(_targets(), gate.target_weights(_targets(), _weights())))
    share, heaviest = sum(each.values()) / n, max(each.values())
    for k in range(1, n + 1):
        held = sum(each[target] for target in _functions_of(
            gate.shard_plan(_MODULES, k, n, _functions(), _weights())
        ))
        assert share - heaviest <= held <= share + heaviest, (k, held, share, heaviest)


def test_by_time_cuts_where_the_weight_reaches_each_share_not_the_count():
    """One heavy function is a shard alone; the light ones after it share the other."""
    functions = {"a": ["f", "g"], "b": ["h", "i"]}
    weights = {"a.f": 3.0, "a.g": 1.0, "b.h": 1.0, "b.i": 1.0}
    assert [gate.shard_plan(["b", "a"], k, 2, functions, weights) for k in (1, 2)] == [
        [("a", ["f"])],
        [("a", ["g"]), ("b", ["h", "i"])],
    ]
    # By count the same list is cut in half.
    assert gate.shard_plan(["b", "a"], 1, 2, functions) == [("a", ["f", "g"])]


def test_a_last_function_weighing_nothing_still_lands_in_the_last_shard():
    functions = {"a": ["p", "q", "r"]}
    weights = {"a.p": 1.0, "a.q": 1.0, "a.r": 0.0}
    assert [gate.shard_plan(["a"], k, 2, functions, weights) for k in (1, 2)] == [
        [("a", ["p"])],
        [("a", ["q", "r"])],
    ]


def test_a_function_no_sweep_weighed_takes_its_modules_median_and_a_new_module_all():
    weights = {"a.f": 1.0, "a.g": 3.0, "a.h": 8.0, "b.i": 0.5}
    targets = [("a", "f"), ("a", "new"), ("b", "i"), ("c", "new")]
    assert gate.target_weights(targets, weights) == [1.0, 3.0, 0.5, 2.0]


def test_a_shard_cut_by_nothing_weighed_falls_back_to_counts():
    functions = {"a": ["p", "q", "r", "s"]}
    weights = {"a.p": 0.0, "a.q": 0.0, "a.r": 0.0, "a.s": 0.0}
    assert [gate.shard_plan(["a"], k, 2, functions, weights) for k in (1, 2)] == [
        [("a", ["p", "q"])],
        [("a", ["r", "s"])],
    ]


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf"), "0.5"])
def test_a_weight_that_is_no_finite_number_at_least_zero_is_refused(tmp_path, bad):
    import json

    path = tmp_path / "weights.json"
    path.write_text(json.dumps({"weights": {"a.f": 1.0, "a.g": bad}}))
    with pytest.raises(SystemExit, match="a.g weighs"):
        gate.load_weights(path)


def _weighed(tmp_path, measured: dict, estimated: dict | None) -> Path:
    import json

    path = tmp_path / "weights.json"
    path.write_text(json.dumps({"weights": measured}))
    if estimated is not None:
        (tmp_path / "estimates.json").write_text(json.dumps({"estimates": estimated}))
    return path


def test_the_estimates_beside_the_weights_weigh_what_no_log_timed(tmp_path):
    """A shard cancelled at six hours times nothing after where it stopped; its functions
    are weighed by the estimates beside the weights, not by the median of every weight
    (which put `drawings` at 0.0086 map-runs a function, where it measured 0.11-0.68)."""
    assert gate.load_weights(_weighed(tmp_path, {"a.f": 1.0}, {"a.g": 0.5})) == {
        "a.f": 1.0,
        "a.g": 0.5,
    }
    alone = tmp_path / "alone"
    alone.mkdir()
    assert gate.load_weights(_weighed(alone, {"a.f": 1.0}, None)) == {"a.f": 1.0}


def test_a_function_both_measured_and_estimated_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="a.f measured in weights.json too"):
        gate.load_weights(_weighed(tmp_path, {"a.f": 1.0}, {"a.f": 0.5, "a.g": 0.5}))


@pytest.mark.parametrize("bad", [-1.0, float("nan"), "0.5"])
def test_an_estimate_that_is_no_finite_number_at_least_zero_is_refused(tmp_path, bad):
    with pytest.raises(SystemExit, match="a.g weighs"):
        gate.load_weights(_weighed(tmp_path, {"a.f": 1.0}, {"a.g": bad}))


def test_the_committed_estimates_name_only_functions_the_committed_sweep_never_timed():
    """Each estimate stands for a function the package still has, and none shadows a
    measurement (`load_weights` refuses that; this reads the committed pair)."""
    import json

    estimates = json.loads(gate.SWEEP_WEIGHTS.with_name("estimates.json").read_text())
    measured = json.loads(gate.SWEEP_WEIGHTS.read_text())["weights"]
    names = {f"{module}.{name}" for module, name in _targets()}
    assert set(estimates["estimates"]) <= names - set(measured)


def test_by_time_without_a_shard_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(gate.subprocess, "run", _no_subprocess)
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", "--by-time"])
    with pytest.raises(SystemExit):
        gate.main()
    assert "--by-time cuts --shard's chunks" in capsys.readouterr().err


def test_a_shard_cut_by_time_builds_its_map_under_map_from_and_says_what_it_weighs(
    monkeypatch, capsys
):
    """Its weights were measured under a map, so a shard of a few heavy functions builds
    one rather than running each function's whole suite unmapped."""
    monkeypatch.setattr(gate.subprocess, "run", _no_subprocess)
    small = next(
        k for k in range(1, 43)
        if 0 < sum(len(names) for _, names in gate.shard_plan(
            _MODULES, k, 50, _functions(), _weights()
        )) < _MAP_FROM
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["mutation_gate.py", "--all", "--shard", f"{small}/42", "--by-time", "--dry-run"],
    )
    assert gate.main() == 0
    out = capsys.readouterr().out
    assert "(cut by time)" in out and "map: would build for" in out
    assert "restored-suite runs of mutants" in out


# ---------------------------------------------------------------------------
# --shard: bad values are refused, not guessed at
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["0/6", "7/6", "a/b", "3"])
def test_a_bad_shard_value_is_refused_with_a_message(value):
    with pytest.raises(argparse.ArgumentTypeError) as excinfo:
        gate.parse_shard(value)
    assert value in str(excinfo.value)


def test_a_good_shard_value_parses_to_k_and_n():
    assert gate.parse_shard("3/6") == (3, 6)
    assert gate.parse_shard("1/1") == (1, 1)


# ---------------------------------------------------------------------------
# --changed-only: pushes, PRs and a branch's sweep never escalate; the monthly sweep covers it
# ---------------------------------------------------------------------------


def test_changed_only_does_not_escalate_on_a_global_change_and_says_so():
    modules, why = gate.select(["pyproject.toml"], changed_only=True)
    assert modules == [], "a GLOBAL path must not blow up a push's sweep"
    assert "does not escalate" in why
    assert "monthly full sweep" in why


def test_changed_only_still_selects_the_changed_module_when_nothing_global_moved():
    modules, why = gate.select(["wl_xcon/gaze.py"], changed_only=True)
    assert modules == ["gaze"]


def test_without_changed_only_a_global_change_still_escalates():
    """The contrast that makes --changed-only's own behaviour legible: the ordinary
    selector's GLOBAL handling is unchanged, only a new flag beside it."""
    modules, why = gate.select(["pyproject.toml"])
    assert modules == sorted(gate.RETURNS)
    assert "pyproject.toml" in why


def test_changed_only_does_not_escalate_on_a_tasks_change_and_says_so():
    """The controller's ruling (2026-09-27): `--changed-only` must never escalate
    at all, and `tasks/` is the other path in `select()` that normally does --
    reference tasks are inputs to many tests, same as a GLOBAL file changing what
    every test sees. Treated identically to GLOBAL: select nothing extra, and say
    that escalating would have selected everything and that the monthly sweep covers it."""
    modules, why = gate.select(["tasks/visual_search.py"], changed_only=True)
    assert modules == [], "tasks/ must not blow up a push's sweep under --changed-only"
    assert "does not escalate" in why
    assert "monthly full sweep" in why


@pytest.mark.parametrize(
    "shared", ["tests/conftest.py", "pyproject.toml", "tasks/visual_search.py"]
)
def test_changed_only_still_sweeps_the_modules_a_push_changed_beside_a_shared_file(
    shared,
):
    """"Never escalate" means "add nothing for the shared file", never "sweep
    nothing". Until 2026-09-28 a push that touched `conftest.py` and `serve.py`
    together selected zero modules -- not even `serve` -- because the shared file
    returned an empty selection before the changed modules were looked at (found
    by the b2a plan's pre-flight). The directly changed module and its test file
    must still be swept, and the reason must still say what was not escalated."""
    modules, why = gate.select(
        [shared, "wl_xcon/serve.py", "tests/test_gaze.py"], changed_only=True
    )
    assert modules == ["gaze", "serve"]
    assert "does not escalate" in why
    assert "monthly full sweep" in why


def test_changed_only_names_every_shared_file_that_changed():
    """The log is where a reader learns what this sweep left to the monthly one, so it names
    each shared file, not the first."""
    _, why = gate.select(
        ["pyproject.toml", "tasks/calibration.py", "wl_xcon/gaze.py", "tests/conftest.py"],
        changed_only=True,
    )
    for shared in ("pyproject.toml", "tests/conftest.py", "tasks/calibration.py"):
        assert shared in why, why
    assert "wl_xcon/gaze.py" not in why


def test_every_escalation_path_in_select_is_covered_by_changed_only():
    """`select()` has exactly two ways to escalate to every module: a GLOBAL path,
    and a `tasks/` path. This pins that count so a third escalation path added later
    cannot silently bypass `--changed-only` the way `tasks/` briefly did -- if
    someone adds a new `if ...: return sorted(RETURNS), ...` branch to `select()`
    without also teaching it about `changed_only`, this test will not catch the
    *new* branch by name, but the two branches it already knows about are the
    complete set as of 2026-09-27 (verified by reading `select()`, not guessed)."""
    for changed in (["pyproject.toml"], ["tasks/calibration.py"]):
        modules, why = gate.select(changed, changed_only=True)
        assert modules == []
        assert "does not escalate" in why
        assert "monthly full sweep" in why


# ---------------------------------------------------------------------------
# --shard combined with --changed-only
# ---------------------------------------------------------------------------


def test_shard_combined_with_changed_only_slices_only_the_smaller_selection():
    """The chosen behaviour, and why: `--shard` stays literal -- it always
    partitions the functions of whatever modules were already selected, never
    re-expanding them back to the full `RETURNS` set. The push job pairs
    `--changed-only` with `--shard` (XC-141), so a merge push's selection is cut
    across twelve machines by function, as a branch's sweep is across sixteen."""
    modules, _ = gate.select(
        ["wl_xcon/dio.py", "wl_xcon/eye.py"], changed_only=True
    )
    assert modules == ["dio", "eye"]
    shards = _all_shards(modules, 12)
    flattened = [target for shard in shards for target in shard]
    assert flattened == gate.shard_targets(["dio", "eye"])
    assert {module for module, _ in flattened} == {"dio", "eye"}


# ---------------------------------------------------------------------------
# --shard wired into main()
# ---------------------------------------------------------------------------


def _no_subprocess(*args, **kwargs):
    raise AssertionError(f"a sweep was launched: {args}")


def _spanning_shard(n: int) -> tuple[int, list[tuple[str, list[str]]]]:
    """The first shard of `n` whose chunk covers more than one module."""
    for k in range(1, n + 1):
        plan = gate.shard_plan(_MODULES, k, n, _functions())
        if len(plan) > 1:
            return k, plan
    raise AssertionError(f"no shard of {n} spans two modules")


def test_dry_run_prints_each_module_of_the_shard_and_the_functions_it_would_run(
    monkeypatch, capsys
):
    k, plan = _spanning_shard(12)
    monkeypatch.setattr(gate.subprocess, "run", _no_subprocess)
    monkeypatch.setattr(
        sys, "argv", ["mutation_gate.py", "--all", "--shard", f"{k}/12", "--dry-run"]
    )

    assert gate.main() == 0

    out = capsys.readouterr().out
    assert f"shard {k}/12" in out
    for module, names in plan:
        assert f"    {module} ({len(names)}): {', '.join(names)}" in out
    count = sum(len(names) for _, names in plan)
    assert count >= _MAP_FROM, "a push's shard of the real package is under MAP_FROM"
    assert f"map: would build for {count} function(s) (MAP_FROM = {_MAP_FROM})" in out


# ---------------------------------------------------------------------------
# One map and one restored suite a job (CI-time design §4.2 and §4.5; the PI's Q2,
# "In this build", 2026-11-21): a job of at least MAP_FROM functions builds one map,
# passes it to every module, and runs one restored suite; a smaller one runs exactly
# as it did before the map.
# ---------------------------------------------------------------------------

#: Written out rather than read from the gate, so a test that compares against it
#: does not agree with the gate by construction; the 14 / 15 test pins the two equal.
_MAP_FROM = 15

_MUTATE = [sys.executable, "-u", "tools/mutate.py"]


def _module_command(module: str, names: list[str] | None, mapped: str | None = None):
    """Today's `mutate.py --all` for `module`, with `--map M` just before the path."""
    return [
        *_MUTATE,
        "--all",
        *([] if names is None else ["--only", ",".join(names)]),
        *([] if gate.RETURNS[module] == "[]" else ["--returns", gate.RETURNS[module]]),
        *([] if mapped is None else ["--map", mapped]),
        f"{gate.PACKAGE}/{module}.py",
    ]


def _recorder(commands: list[list[str]], fails=lambda command: False):
    def record(command, cwd):
        assert cwd == gate.ROOT
        commands.append(command)
        return subprocess.CompletedProcess(command, 1 if fails(command) else 0)

    return record


def _recorder_at(commands: list[list[str]], root: Path, fails=lambda command: False):
    """`_recorder` for a gate whose `ROOT` a test moved to `root`."""

    def record(command, cwd):
        assert cwd == root
        commands.append(command)
        return subprocess.CompletedProcess(command, 1 if fails(command) else 0)

    return record


def test_a_shard_of_at_least_map_from_functions_builds_one_map_and_passes_it_to_every_module(
    monkeypatch, capsys
):
    """The commands themselves: one map built, then one `mutate.py --all --only` per
    module in the chunk, in order, with that module's `--returns` exactly as
    `RETURNS` has it and `--map` naming the one map, then one restored suite. The
    map lives in a fresh temporary directory outside the repository, which is gone
    once the gate returns."""
    k, plan = _spanning_shard(12)
    commands: list[list[str]] = []
    monkeypatch.setattr(gate.subprocess, "run", _recorder(commands))
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", "--shard", f"{k}/12"])

    assert gate.main() == 0

    assert commands[0][:4] == [*_MUTATE, "--build-map"] and len(commands[0]) == 5
    mapped = commands[0][4]
    assert commands == [
        [*_MUTATE, "--build-map", mapped],
        *(_module_command(module, names, mapped) for module, names in plan),
        [*_MUTATE, "--restored"],
    ]
    where = Path(mapped)
    assert where.is_absolute()
    assert not where.resolve().is_relative_to(gate.ROOT.resolve()), where
    assert not where.exists() and not where.parent.exists(), "the map's directory was left"
    out = capsys.readouterr().out
    count = sum(len(names) for _, names in plan)
    assert f"map: building for {count} function(s) (MAP_FROM = {_MAP_FROM})" in out
    assert "map: built" not in out, "the gate claimed a map before mutate.py built it"
    assert "mutation gate passed" in out


def _toy_package(tmp_path, monkeypatch, sizes: dict[str, int]) -> None:
    """`wl_xcon/<module>.py` with `sizes[module]` functions each, under a `ROOT` of
    `tmp_path`, as in `test_a_selected_module_with_no_functions_fails_every_shard`."""
    (tmp_path / gate.PACKAGE).mkdir()
    for module, size in sizes.items():
        (tmp_path / gate.PACKAGE / f"{module}.py").write_text(
            "".join(f"def {module}_{i}():\n    return {i}\n" for i in range(size))
        )
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "RETURNS", {module: "None" for module in sizes})
    monkeypatch.setattr(gate, "EXEMPT", {})


@pytest.mark.parametrize("total", [14, 15])
def test_a_shard_under_map_from_runs_exactly_as_before(
    tmp_path, monkeypatch, capsys, total
):
    """Fourteen functions over two whole modules (`--all`, unsharded, so each entry
    is `None` and its functions are counted from the module): the commands are
    exactly the gate's before the map, with no map and no `--restored`, since each
    module still runs its own baseline and restored suite. Fifteen builds the map:
    the count is the job's, across its modules, and the bound is inclusive."""
    assert getattr(gate, "MAP_FROM", None) == _MAP_FROM
    _toy_package(tmp_path, monkeypatch, {"first": 7, "second": total - 7})
    commands: list[list[str]] = []
    monkeypatch.setattr(gate.subprocess, "run", _recorder(commands))
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all"])

    assert gate.main() == 0

    out = capsys.readouterr().out
    if total < _MAP_FROM:
        assert commands == [
            _module_command("first", None),
            _module_command("second", None),
        ]
        assert (
            f"no map: {total} function(s), under MAP_FROM = {_MAP_FROM}; "
            f"each module runs its own baseline and restored suite"
        ) in out
    else:
        assert commands[0][:4] == [*_MUTATE, "--build-map"]
        mapped = commands[0][4]
        assert commands == [
            [*_MUTATE, "--build-map", mapped],
            _module_command("first", None, mapped),
            _module_command("second", None, mapped),
            [*_MUTATE, "--restored"],
        ]
        assert f"map: building for {total} function(s) (MAP_FROM = {_MAP_FROM})" in out


def test_a_failed_map_build_fails_the_job_and_runs_no_mutant(monkeypatch, capsys):
    """Loudly (§4.5): a job whose map could not be built has no baseline, so no
    module is swept, and the gate fails rather than falling back to a sweep the
    map's absence would make slower and the log would not explain."""
    k, _ = _spanning_shard(12)
    commands: list[list[str]] = []
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        _recorder(commands, fails=lambda command: "--build-map" in command),
    )
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", "--shard", f"{k}/12"])

    assert gate.main() == 1

    assert len(commands) == 1 and "--build-map" in commands[0], commands
    out = capsys.readouterr().out
    assert "MAP BUILD FAILED" in out
    assert "\nMUTATION GATE FAILED: map build\n" in out, out
    assert "mutation gate passed" not in out


def test_a_red_restored_suite_fails_the_job(monkeypatch, capsys):
    """Under the map no module runs its own restored suite, so the job's one is the
    only check that the mutants left the tree as they found it."""
    k, _ = _spanning_shard(12)
    commands: list[list[str]] = []
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        _recorder(commands, fails=lambda command: command == [*_MUTATE, "--restored"]),
    )
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", "--shard", f"{k}/12"])

    assert gate.main() == 1

    assert commands[-1] == [*_MUTATE, "--restored"]
    out = capsys.readouterr().out
    assert "MUTATION GATE FAILED: restored suite" in out
    assert "RESTORED SUITE RED: this job's verdicts are void." in out, out
    assert "mutation gate passed" not in out


def test_a_failing_part_fails_the_shard_and_names_its_module(monkeypatch, capsys):
    k, plan = _spanning_shard(12)
    failing = plan[-1][0]
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda command, cwd: subprocess.CompletedProcess(
            command, 1 if command[-1] == f"{gate.PACKAGE}/{failing}.py" else 0
        ),
    )
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", "--shard", f"{k}/12"])

    assert gate.main() == 1

    assert f"MUTATION GATE FAILED: {failing}" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# A map given, not built (the PI's CI savings of 2026-12-07, "Reuse a nightly coverage
# map"): `--map` names the run's own map, whose run is the job's baseline; `--reuse-map`
# another tree's, under this job's own baseline; neither, or a file that cannot be read,
# is the job as before.
# ---------------------------------------------------------------------------


def _mutate_module():
    return gate._load_mutate()


def _saved_map(path: Path, tree: str) -> Path:
    _mutate_module().SuiteMap(
        tree=tree, summary="1 passed in 1s", seconds=1.0, started=1, tests=("t.py::t",),
        functions={}, unmatched=0, took=(1.0,),
    ).save(path)
    return path


def test_given_map_says_own_only_for_map_of_this_tree_and_adopt_for_any_other(tmp_path):
    here = _mutate_module().tree_hash(gate.ROOT)
    this_tree = _saved_map(tmp_path / "this.json", here)
    other_tree = _saved_map(tmp_path / "other.json", "0" * 64)
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not json")

    assert gate.given_map(None, None)[:2] == (gate.NONE, None)
    assert gate.given_map(str(this_tree), None)[:2] == (gate.OWN, this_tree)
    assert gate.given_map(str(other_tree), None)[:2] == (gate.ADOPT, other_tree)
    # A reused map is never the job's baseline, even of this very tree: its run may have
    # seen other neighbors (a push's checkouts are their `main` of the moment).
    assert gate.given_map(None, str(this_tree))[:2] == (gate.ADOPT, this_tree)
    assert gate.given_map(None, str(other_tree))[:2] == (gate.ADOPT, other_tree)
    for absent in (tmp_path / "absent.json", corrupt):
        for own, reuse in ((str(absent), None), (None, str(absent))):
            mode, path, said = gate.given_map(own, reuse)
            assert (mode, path) == (gate.NONE, None), (own, reuse)
            assert "cannot read the map" in said and "runs as without one" in said, said


def _small_shard(tmp_path, monkeypatch) -> None:
    """Three functions over two modules: well under MAP_FROM, so without a map each module
    would run bare, its own baseline and restored suite."""
    _toy_package(tmp_path, monkeypatch, {"first": 2, "second": 1})


def test_a_job_given_its_own_runs_map_builds_none_at_any_count(tmp_path, monkeypatch, capsys):
    """`--map` of this tree: no `--build-map`, every module takes the map, one restored
    suite; under MAP_FROM too, since the map's cost was paid once, in `mutation-map`."""
    _small_shard(tmp_path, monkeypatch)
    given = _saved_map(tmp_path / "given.json", _mutate_module().tree_hash(tmp_path))
    commands: list[list[str]] = []
    monkeypatch.setattr(gate.subprocess, "run", _recorder_at(commands, tmp_path))
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", "--map", str(given)])

    assert gate.main() == 0

    assert commands == [
        _module_command("first", None, str(given)),
        _module_command("second", None, str(given)),
        [*_MUTATE, "--restored"],
    ]
    out = capsys.readouterr().out
    assert "built from this tree" in out and "no map is built here" in out, out
    assert "MAP_FROM" not in out, out


@pytest.mark.parametrize("flag", ["--reuse-map", "--map"])
def test_a_job_given_another_trees_map_runs_its_own_baseline_then_borrows_it(
    tmp_path, monkeypatch, capsys, flag
):
    """`--reuse-map`, or a `--map` of another tree: `mutate.py --adopt-map` first, into a
    fresh directory outside the repository, then every module with the adopted map, then
    one restored suite; the directory is gone once the gate returns."""
    _small_shard(tmp_path, monkeypatch)
    given = _saved_map(tmp_path / "given.json", "0" * 64)
    commands: list[list[str]] = []
    monkeypatch.setattr(gate.subprocess, "run", _recorder_at(commands, tmp_path))
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", flag, str(given)])

    assert gate.main() == 0

    assert commands[0][:5] == [*_MUTATE, "--adopt-map", str(given)] and len(commands[0]) == 6
    adopted = commands[0][5]
    assert commands == [
        [*_MUTATE, "--adopt-map", str(given), adopted],
        _module_command("first", None, adopted),
        _module_command("second", None, adopted),
        [*_MUTATE, "--restored"],
    ]
    where = Path(adopted)
    assert where.is_absolute() and not where.resolve().is_relative_to(tmp_path.resolve())
    assert not where.parent.exists(), "the adopted map's directory was left"
    out = capsys.readouterr().out
    assert "this job runs its own baseline first" in out, out


def test_a_red_baseline_under_a_borrowed_map_fails_the_job_before_any_module(
    tmp_path, monkeypatch, capsys
):
    _small_shard(tmp_path, monkeypatch)
    given = _saved_map(tmp_path / "given.json", "0" * 64)
    commands: list[list[str]] = []
    monkeypatch.setattr(
        gate.subprocess, "run",
        _recorder_at(commands, tmp_path, fails=lambda command: "--adopt-map" in command),
    )
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", "--reuse-map", str(given)])

    assert gate.main() == 1

    assert len(commands) == 1, commands
    out = capsys.readouterr().out
    assert "BASELINE FAILED" in out and "\nMUTATION GATE FAILED: baseline\n" in out, out
    assert "mutation gate passed" not in out


@pytest.mark.parametrize("flag", ["--reuse-map", "--map"])
def test_no_map_to_read_is_the_job_as_before(tmp_path, monkeypatch, capsys, flag):
    """A cache miss leaves no file: the commands are exactly those without the flag."""
    _small_shard(tmp_path, monkeypatch)
    commands: list[list[str]] = []
    monkeypatch.setattr(gate.subprocess, "run", _recorder_at(commands, tmp_path))
    monkeypatch.setattr(
        sys, "argv", ["mutation_gate.py", "--all", flag, str(tmp_path / "absent.json")]
    )

    assert gate.main() == 0

    assert commands == [_module_command("first", None), _module_command("second", None)]
    out = capsys.readouterr().out
    assert "no map to use (cannot read the map" in out, out
    assert f"no map: 3 function(s), under MAP_FROM = {_MAP_FROM}" in out, out


def test_map_and_reuse_map_together_are_refused(monkeypatch, capsys):
    monkeypatch.setattr(gate.subprocess, "run", _no_subprocess)
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", "--map", "a", "--reuse-map", "b"])
    with pytest.raises(SystemExit):
        gate.main()
    assert "not allowed with argument" in capsys.readouterr().err


@pytest.mark.parametrize("given_tree", ["this", "other"])
def test_a_given_map_runs_through_mutate_every_function_once_under_its_selections(
    tmp_path, monkeypatch, given_tree
):
    """Test the path, not the piece: the gate's commands handed to `tools/mutate.py`'s own
    `main()` -- `--adopt-map`'s write and `--map`'s `load_map` and tree hash included --
    with only the suite runs and the neutering stubbed. Every function of the toy package
    is mutated once, each handed exactly the given map's selection for it, and the job
    runs one restored suite, plus one baseline when the map was another tree's."""
    _toy_package(tmp_path, monkeypatch, {"first": 2, "second": 1})
    spec = importlib.util.spec_from_file_location(
        "wlx_mutate_for_given_map", Path(gate.__file__).resolve().parent / "mutate.py"
    )
    mutate_tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mutate_tool)
    monkeypatch.setattr(mutate_tool, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "_load_mutate", lambda: mutate_tool)
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    suites: list[dict] = []
    monkeypatch.setattr(
        mutate_tool, "_run_suite",
        lambda **kw: suites.append(kw) or mutate_tool.SuiteRun(True, "2 passed in 1s", [], started=2),
    )
    tests = ("tests/test_first.py::test_a", "tests/test_second.py::test_b")
    tree = mutate_tool.tree_hash(tmp_path) if given_tree == "this" else "0" * 64
    given = tmp_path.parent / f"{tmp_path.name}-given.json"
    mutate_tool.SuiteMap(
        tree=tree, summary="2 passed in 9s", seconds=9.0, started=2, tests=tests,
        functions={"wl_xcon/first.py": {"first_0": (0,), "first_1": (0, 1)},
                   "wl_xcon/second.py": {"second_0": ()}},
        unmatched=0, took=(4.0, 4.0),
    ).save(given)
    handed: list[tuple[str, object]] = []
    monkeypatch.setattr(
        mutate_tool, "mutate",
        lambda path, name, returns, **kw: handed.append((name, kw.get("selection"))) or (True, "x"),
    )

    def through_mutate(command, cwd):
        assert command[:3] == _MUTATE
        monkeypatch.setattr(sys, "argv", ["mutate.py", *command[3:]])
        return subprocess.CompletedProcess(command, mutate_tool.main())

    monkeypatch.setattr(gate.subprocess, "run", through_mutate)
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", "--map", str(given)])

    assert gate.main() == 0

    assert handed == [
        ("first_0", (tests[0],)), ("first_1", tests), ("second_0", ()),
    ], handed
    baselines = 1 if given_tree == "other" else 0
    assert len(suites) == baselines + 1, suites  # the baseline, if any, and one restored


@pytest.mark.parametrize(
    ("n", "by_time"), [(12, True), (54, True), (54, False)], ids=["push", "full", "by-count-54"]
)
def test_the_shard_counts_ci_runs_through_mutate_run_every_function_exactly_once(
    monkeypatch, n, by_time
):
    """Test the path, not the piece. Each shard's real commands are handed to
    `tools/mutate.py`'s own `main()` -- its `--only` parsing and refusal, `--map`'s
    `load_map` and its tree hash, and `--restored`, included -- with only the suite
    runs, the map's coverage run and the neutering stubbed. Across the `n`, every
    function the package has is mutated once, in order. A shard of at least
    `MAP_FROM` functions builds one map, every mutant under it is handed that map's
    selection, and the shard runs one restored suite; a call without a map brackets
    its part with one baseline and one restored suite, as before. Twelve is a push's
    count and 54 the full sweep's; `test_a_push_runs_every_part_...` and
    `test_a_full_sweep_by_hand_...` hold the workflow to both. Both cut by
    time (`--by-time`), so every one of their shards builds its map when given none."""
    spec = importlib.util.spec_from_file_location(
        "wlx_mutate_for_gate_test", gate.ROOT / "tools" / "mutate.py"
    )
    mutate_tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mutate_tool)
    mutated: list[tuple[str, str]] = []
    handed: list[tuple[bool, object]] = []
    suites = []
    maps: list[Path] = []
    calls: list[list[str]] = []
    unset = object()
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    monkeypatch.setattr(
        mutate_tool,
        "_run_suite",
        lambda **_: suites.append(1)
        or mutate_tool.SuiteRun(True, "1 passed in 0.01s", [], started=1),
    )

    def build_map(out, cwd=gate.ROOT):
        # The map's coverage run is the one thing stubbed: a map of this tree that
        # reaches no function, saved where the gate asked, for the real `load_map`.
        maps.append(out)
        made = mutate_tool.SuiteMap(
            tree=mutate_tool.tree_hash(gate.ROOT),
            summary="1 passed in 0.01s",
            seconds=0.01,
            started=1,
            tests=(),
            functions={},
            unmatched=0,
        )
        made.save(out)
        return made

    monkeypatch.setattr(mutate_tool, "build_map", build_map)

    def fake_mutate(path, name, returns, **kwargs):
        mutated.append((path.stem, name))
        handed.append(("--map" in calls[-1], kwargs.get("selection", unset)))
        return True, "1 failed in 0.01s"

    monkeypatch.setattr(mutate_tool, "mutate", fake_mutate)

    def through_mutate(command, cwd):
        assert command[:3] == _MUTATE
        calls.append(command)
        monkeypatch.setattr(sys, "argv", ["mutate.py", *command[3:]])
        return subprocess.CompletedProcess(command, mutate_tool.main())

    monkeypatch.setattr(gate.subprocess, "run", through_mutate)
    for k in range(1, n + 1):
        cut = ["--by-time"] if by_time else []
        monkeypatch.setattr(
            sys, "argv", ["mutation_gate.py", "--all", "--shard", f"{k}/{n}", *cut]
        )
        assert gate.main() == 0, k

    assert mutated == _targets()
    under_map = [selection for mapped, selection in handed if mapped]
    assert under_map, "no mutant ran under a map"
    assert all(selection == () for selection in under_map), set(map(repr, under_map))
    assert all(selection is unset for mapped, selection in handed if not mapped)
    weights = _weights() if by_time else None
    sizes = [
        sum(len(names) for _, names in gate.shard_plan(_MODULES, k, n, _functions(), weights))
        for k in range(1, n + 1)
    ]
    assert len(maps) == sum(size >= (1 if by_time else _MAP_FROM) for size in sizes)
    if n == 54 and by_time:  # a push's 12 parts are all large; only the full sweep has small ones
        assert any(0 < size < _MAP_FROM for size in sizes), "no small shard to prove the map"
    restored_calls = sum(command == [*_MUTATE, "--restored"] for command in calls)
    assert restored_calls == len(maps)
    unmapped_module_calls = sum(
        "--build-map" not in command and "--restored" not in command and "--map" not in command
        for command in calls
    )
    assert len(suites) == restored_calls + 2 * unmapped_module_calls


# ---------------------------------------------------------------------------
# The workflow's parts. A push's matrix and its own `--shard K/N` are written apart, so they can
# disagree, and the cheap way is silent: twelve jobs of `K/24` sweep half the functions in a run
# that reads green. A sweep's come from one step of `nightly-plan`, run here as a runner would.
# ---------------------------------------------------------------------------

_WORKFLOW = gate.ROOT / ".github" / "workflows" / "ci.yml"
_SHARD = "${{ matrix.shard }}"


def _gate_step(job: str) -> tuple[dict, str]:
    """`job`'s one step that runs the gate, and the one line of it that does."""
    (step,) = [s for s in _jobs()[job]["steps"] if "tools/mutation_gate.py" in s.get("run", "")]
    (line,) = [line for line in step["run"].splitlines() if "tools/mutation_gate.py" in line]
    return step, line


def _planned(text: str, plan: dict[str, str]) -> str:
    """`text` with each `${{ needs.nightly-plan.outputs.X }}` replaced, as GitHub does, by the
    `scope` step's output that the job's `outputs:` names for X."""
    outputs = _jobs()["nightly-plan"]["outputs"]

    def value(found):
        assert outputs[found[1]] == f"${{{{ steps.scope.outputs.{found[1]} }}}}", found[1]
        return plan[found[1]]

    return re.sub(r"\$\{\{ needs\.nightly-plan\.outputs\.(\w+) \}\}", value, text)


def _sweep_argvs(plan: dict[str, str]) -> list[list[str]]:
    """The arguments each part of the sweep `plan` describes hands the gate: the matrix read
    from the plan's list, as `fromJSON` does, and the command split by `shlex`."""
    step, line = _gate_step("mutation-full")
    matrix = _jobs()["mutation-full"]["strategy"]["matrix"]
    assert matrix == {"shard": "${{ fromJSON(needs.nightly-plan.outputs.shards) }}"}
    argvs = []
    for k in json.loads(plan["shards"]):
        argv = shlex.split(_planned(line, plan).replace(_SHARD, str(k)))
        assert argv[:2] == ["python", "tools/mutation_gate.py"] and "${{" not in " ".join(argv)
        shard = argv[argv.index("--shard") + 1]
        assert f"shard {shard})" in _planned(step["name"], plan).replace(_SHARD, str(k))
        argvs.append(argv[2:])
    return argvs


def _shards(argvs: list[list[str]]) -> list[tuple[int, int]]:
    return [gate.parse_shard(argv[argv.index("--shard") + 1]) for argv in argvs]


#: The night's own time, from the cron line: the plan asks for the date that long ago.
def _due_minutes() -> int:
    (cron,) = _workflow()[True]["schedule"]  # YAML 1.1 reads the key `on` as true
    minute, hour, *every = cron["cron"].split()
    assert every == ["*", "*", "*"], "one line, every night"
    return int(hour) * 60 + int(minute)


def _scope(
    tmp_path: Path, event: str, scope: str = "", due: str = "", cwd: Path | None = None
) -> tuple[subprocess.CompletedProcess, dict[str, str]]:
    """The plan's `scope` step, run by bash as a runner would, and what it wrote as outputs;
    `date` answers `due` to the one question the step may ask, and fails any other."""
    step = _step(_jobs()["nightly-plan"], id="scope")
    assert step["env"] == {"EVENT": "${{ github.event_name }}", "SCOPE": "${{ inputs.scope }}"}
    assert "${{" not in step["run"]
    bin_dir = tmp_path / "scope-bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "date"
    fake.write_text(
        f"#!/bin/sh\n[ \"$*\" = \"-u -d {_due_minutes()} minutes ago +%u %d\" ] || exit 9\n"
        '[ -n "$DUE" ] || exit 9\necho "$DUE"\n'
    )
    fake.chmod(0o755)
    output = tmp_path / "scope-output"
    output.write_text("")
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "DUE": due,
           "GITHUB_OUTPUT": str(output), "EVENT": event, "SCOPE": scope}
    done = subprocess.run(["bash", "-e", "-c", step["run"]], env=env, cwd=cwd or gate.ROOT,
                          capture_output=True, text=True, timeout=30)
    return done, dict(line.split("=", 1) for line in output.read_text().splitlines())


@pytest.fixture
def full_plan(tmp_path) -> dict[str, str]:
    done, plan = _scope(tmp_path, "workflow_dispatch", "full")
    assert done.returncode == 0, done.stderr
    return plan


def test_a_push_runs_every_part_of_its_twelve_once():
    """Each K from 1 to 12 once, against the one N ("Push runs stay at 12"), cut by time: cut
    by count, 5 of the 12 of push 51588179808 ran into GitHub's 360-minute limit."""
    step, line = _gate_step("mutation")
    argvs = [shlex.split(line.replace(_SHARD, str(k)))
             for k in _jobs()["mutation"]["strategy"]["matrix"]["shard"]]
    assert _shards(argvs) == [(k, 12) for k in range(1, 13)]
    assert f"{_SHARD}/12)" in step["name"]
    assert all("--by-time" in argv for argv in argvs)


def test_a_full_sweep_by_hand_takes_every_function_in_54_parts(full_plan):
    """54 since 2026-12-24: 50, the PI's of the day before, predicted its heaviest part past the
    4 h bound held below."""
    assert full_plan["sweep"] == "true" and full_plan["kind"] == "full"
    argvs = _sweep_argvs(full_plan)
    assert _shards(argvs) == [(k, 54) for k in range(1, 55)]
    for argv in argvs:
        assert "--all" in argv and "--by-time" in argv
        assert "--changed-only" not in argv and "--base" not in argv


def test_a_branchs_dispatch_takes_its_changes_since_main_in_16_parts_from_one_base(tmp_path):
    """The PI, 2026-12-24: "Only changes". The base is the merge-base with `origin/main`, one
    SHA the plan resolves and every part is handed, though `origin/main` moves meanwhile."""
    repo = Path(_scratch_repo(tmp_path)["git_root"])

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo,
                              capture_output=True, text=True, check=True).stdout.strip()

    fork = git("rev-parse", "origin/main")
    tip = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    git("commit", "-q", "--allow-empty", "-m", "main moves on")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("checkout", "-q", "--detach", tip)

    done, plan = _scope(tmp_path, "workflow_dispatch", "branch", cwd=repo)

    assert done.returncode == 0, done.stderr
    assert plan["sweep"] == "true" and plan["kind"] == "branch"
    argvs = _sweep_argvs(plan)
    assert _shards(argvs) == [(k, 16) for k in range(1, 17)]
    for argv in argvs:
        assert argv[argv.index("--base") + 1] == fork
        assert "--changed-only" in argv and "--by-time" in argv and "--all" not in argv


def test_a_branch_dispatch_on_main_fails_and_names_the_full_sweep(tmp_path):
    """Nothing to diff: a green run there would read as a sweep that checked something."""
    repo = Path(_scratch_repo(tmp_path)["git_root"])
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

    done, plan = _scope(tmp_path, "workflow_dispatch", "branch", cwd=repo)

    assert done.returncode != 0 and plan == {}
    assert "already on main" in done.stdout and "scope: full" in done.stdout


@pytest.mark.parametrize("scope", ["", "everything"])
def test_a_dispatch_of_no_known_scope_fails(tmp_path, scope):
    done, plan = _scope(tmp_path, "workflow_dispatch", scope)
    assert done.returncode != 0 and plan == {}


def test_a_dispatch_offers_branch_first_and_full():
    scope = _workflow()[True]["workflow_dispatch"]["inputs"]["scope"]
    assert scope["type"] == "choice" and scope["options"] == ["branch", "full"]
    assert scope["default"] == "branch"


@pytest.mark.parametrize("year", [2027, 2028])
def test_only_the_first_saturdays_night_sweeps_however_late_github_starts_it(tmp_path, year):
    """The PI, 2026-12-24: "full monthly". Every night of a year, started on time and started
    23 h 20 min late (as the night due 2026-12-02 was): the sweep is the first Saturday's and no
    other's, and it is the full one. Every other night plans no sweep."""
    asked = re.search(r"-d '(\d+) minutes ago'", _step(_jobs()["nightly-plan"], id="scope")["run"])
    answers: dict[str, bool] = {}
    swept = {0: [], 1400: []}
    day = datetime.datetime(year, 1, 1)
    while day.year == year:
        for late, nights in swept.items():
            started = day + datetime.timedelta(minutes=_due_minutes() + late)
            due = (started - datetime.timedelta(minutes=int(asked[1]))).strftime("%u %d")
            if due not in answers:
                done, plan = _scope(tmp_path, "schedule", due=due)
                assert done.returncode == 0, done.stderr
                assert plan["sweep"] in ("true", "false")
                assert plan["kind"] == "full" and plan["select"] == "--all"
                answers[due] = plan["sweep"] == "true"
            if answers[due]:
                nights.append(day.date())
        day += datetime.timedelta(days=1)

    first_saturdays = []
    for month in range(1, 13):
        first = datetime.date(year, month, 1)
        first_saturdays.append(first + datetime.timedelta(days=(5 - first.weekday()) % 7))
    assert swept[0] == first_saturdays
    assert swept[1400] == first_saturdays


def test_a_night_whose_date_cannot_be_read_fails_the_plan(tmp_path):
    """Never a quiet "not Saturday": the month's one full sweep would go missing in green."""
    done, plan = _scope(tmp_path, "schedule", due="")
    assert done.returncode != 0 and plan == {}
    if sys.platform == "linux":  # GNU `date`, as on the runner; BSD's has no such `-d`
        ago = f"{_due_minutes()} minutes ago"
        said = subprocess.run(["date", "-u", "-d", ago, "+%s"], capture_output=True, text=True, check=True)
        wanted = datetime.datetime.now().timestamp() - 60 * _due_minutes()
        assert abs(int(said.stdout) - wanted) < 60


def test_every_changed_function_lands_in_exactly_one_of_a_branchs_16_parts(
    tmp_path, monkeypatch, capsys
):
    """The path, not the piece: the command the workflow gives each part, through `main`, on a
    branch that changed 40 functions of two modules, read under the run's own map. Laid end to
    end the parts are those 40, in order, and the unchanged ones are in none."""
    env = _push_repo(tmp_path, monkeypatch)
    repo = env["repo"]
    monkeypatch.setattr(gate, "RETURNS", {"mod": "None", "other": "None"})
    old = {m: [f"{m}_{i}" for i in range(30)] for m in ("mod", "other")}

    def text(module, changed=()):
        return "".join(f"def {n}():\n    return {int(n in changed)}\n\n\n" for n in old[module])

    env["push"]({f"wl_xcon/{m}.py": text(m) for m in old})
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo, check=True)
    changed = {m: old[m][3:23] for m in old}
    env["push"]({f"wl_xcon/{m}.py": text(m, changed[m]) for m in old} | {"pyproject.toml": "# x\n"})
    record = gate._load_mutate().read_map(env["map"])
    (repo / ".mutation-map").mkdir()
    record._replace(tree=gate._load_mutate().tree_hash(repo)).save(repo / _MAP_PATH)
    monkeypatch.chdir(repo)
    done, plan = _scope(tmp_path, "workflow_dispatch", "branch", cwd=repo)
    assert done.returncode == 0, done.stderr

    # One function thirty times another's weight, so the cut is by time and not by count.
    monkeypatch.setattr(gate, "load_weights", lambda: {"mod.mod_5": 30.0, "other.other_4": 1.0})
    monkeypatch.setattr(gate, "SWEEP_WEIGHTS", repo / "weights.json")  # named in the log
    commands: list[list[str]] = []
    monkeypatch.setattr(gate.subprocess, "run", _git_through(_recorder_at(commands, repo)))
    for argv in _sweep_argvs(plan):
        monkeypatch.setattr(sys, "argv", ["mutation_gate.py", *argv])
        assert gate.main() == 0, argv
    out = capsys.readouterr().out
    assert "pyproject.toml changed; --changed-only does not escalate on it" in out

    ran = [(Path(c[-1]).stem, name) for c in commands if "--all" in c
           for name in c[c.index("--only") + 1].split(",")]
    assert ran == [(m, name) for m in sorted(changed) for name in changed[m]]
    assert not any("--build-map" in c or "--adopt-map" in c for c in commands)


def test_a_branchs_part_without_the_runs_map_fails_rather_than_cut_another_list(
    tmp_path, monkeypatch, capsys
):
    """The map says what a changed test reaches, so a part whose restore missed would select
    whole modules and cut a longer list: its piece of that is not the piece its siblings left
    it. A push's `--reuse-map` keeps its way, one the workflow never pairs with a branch."""
    env = _push_repo(tmp_path, monkeypatch)
    env["push"]({"tests/test_mod.py": _TESTS_BEFORE.replace("assert mod.a() == 1", "assert mod.a()")})
    monkeypatch.setattr(gate.subprocess, "run", _git_through(_no_subprocess))
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--changed-only", "--base", "main",
                                      "--shard", "1/16", "--by-time", "--map", str(tmp_path / "none")])
    assert gate.main() == 1
    assert "MUTATION GATE FAILED: no map" in capsys.readouterr().out


#: A job's time, in the model `tools/sweep_weights.py` reads off each closed job of sweep
#: 50622833657 (`fixed.tsv` in `docs/measurements/github-actions/2026-12-20-sweep-weights/`,
#: its README): `_JOB_FIXED_S` plus (1, its restored suite, plus its mutants' restored-suite
#: runs) times its restored suite's seconds. `_JOB_FIXED_S` is the largest of those 35 jobs'
#: fixed part, 80.3 s (shard 31), rounded up to 10 s; `_SLOWEST_RESTORED_S` the slowest of
#: their restored suites, 1829.9 s (shard 7), rounded up. At 36 shards these weights
#: predicted 4.64 h, and the count has grown with the tree since (the weights' README): 54 from
#: 2026-12-24.
_JOB_FIXED_S = 90
_SLOWEST_RESTORED_S = 1830
#: GitHub cancels a job at six hours; the cut is held two under it, for a slower runner
#: and for weights a newer tree has outgrown (sweep 47513514864's shard 15 was cut at a
#: predicted 3.7 h on such a runner, and needed about 10).
_LONGEST_SHARD_S = 4 * 3600


def test_the_full_sweeps_heaviest_part_is_predicted_under_four_hours_on_the_slowest_runner(full_plan):
    """The committed cut -- the workflow's own shard count, the committed weights and
    estimates -- puts no shard near GitHub's six hours on the slowest runner seen. A shard
    count lowered, or a tree that has outgrown it, fails here before a sweep runs six hours
    to say so."""
    (n,) = {n for _, n in _shards(_sweep_argvs(full_plan))}
    each = dict(zip(_targets(), gate.target_weights(_targets(), _weights())))
    heaviest = max(
        sum(each[target] for target in _functions_of(
            gate.shard_plan(_MODULES, k, n, _functions(), _weights())
        ))
        for k in range(1, n + 1)
    )
    predicted = _JOB_FIXED_S + (1 + heaviest) * _SLOWEST_RESTORED_S
    assert predicted < _LONGEST_SHARD_S, (n, round(heaviest, 2), round(predicted / 3600, 2))


# ---------------------------------------------------------------------------
# The CI-time build's wiring (the PI, 2026-11-21: a cap on mutation jobs at once,
# and a night on which nothing changed skipped; Q3, "All three unchanged"). Each
# piece is a line of YAML that nothing else reads, so a dropped `if` or `needs`
# would be silent: a skip on a dispatch, a pass saved before every shard ran.
# ---------------------------------------------------------------------------

#: wl-preproc by its new name (wl-xsavefile since 2026-12-24): GitHub redirects the old URL, but
#: the workflow names the repository it means.
_NEIGHBORS = {"preproc": "westerberg-lab-be/wl-xsavefile", "xtasks": "westerberg-lab-be/wl-xtasks"}
_KEY = ".mutation-full-passed"


@functools.cache
def _workflow() -> dict:
    import yaml  # the `contract` extra, which every CI job installs

    return yaml.safe_load(_WORKFLOW.read_text())


def _jobs() -> dict:
    return _workflow()["jobs"]


def _step(job: dict, **match) -> dict:
    """The one step of `job` whose keys (or, for `repository`, whose `with`) match."""
    found = [
        step
        for step in job["steps"]
        if all(
            (step.get("with", {}).get(k) if k == "repository" else step.get(k)) == v
            for k, v in match.items()
        )
    ]
    assert len(found) == 1, (match, found)
    return found[0]


def _needs(job: dict) -> list[str]:
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


def test_every_part_starts_at_once_and_under_the_organizations_60(full_plan):
    """GitHub Team runs 60 jobs at once across the organization (2026-12-08). The sweep's cap is
    the full sweep's whole matrix, and a push's its own."""
    jobs = _jobs()
    full, push = jobs["mutation-full"]["strategy"], jobs["mutation"]["strategy"]
    assert full["max-parallel"] == len(json.loads(full_plan["shards"])) == 54 < 60
    assert push["max-parallel"] == 12 == len(push["matrix"]["shard"])


def test_every_nightly_shard_checks_out_the_neighbors_nightly_plan_pinned():
    """With 8 at a time the last wave starts hours after the first, so each shard
    reading the neighbors' heads for itself would sweep different trees in one
    run, and the skip's key would name SHAs some shards never saw."""
    jobs = _jobs()
    plan = jobs["nightly-plan"]
    pins = _step(plan, id="pins")
    # wl-xsavefile's main is read by `pins`; wl-xtasks by the `xtasks` step every job
    # that checks it out runs (its branch named like ours, else its main;
    # `tests/test_ci.py`), whose one SHA `pins` takes and every shard checks out.
    assert (
        "git ls-remote https://github.com/westerberg-lab-be/wl-xsavefile.git refs/heads/main"
        in pins["run"]
    )
    assert "wl-xtasks.git" not in pins["run"]
    assert pins["env"]["XTASKS"] == "${{ steps.xtasks.outputs.sha }}"
    steps = plan["steps"]
    assert steps.index(_step(plan, id="xtasks")) < steps.index(pins)
    for name in _NEIGHBORS:
        assert plan["outputs"][name] == f"${{{{ steps.pins.outputs.{name} }}}}"
    (key_line,) = [line for line in pins["run"].splitlines() if "key=" in line]
    assert "mutation-$KIND-passed-${{ steps.tree.outputs.tree }}-" in key_line
    assert "$preproc" in key_line and "$xtasks" in key_line
    assert plan["outputs"]["key"] == "${{ steps.pins.outputs.key }}"

    full = jobs["mutation-full"]
    assert "nightly-plan" in _needs(full)
    for name, repository in _NEIGHBORS.items():
        checkout = _step(full, repository=repository)
        assert checkout["with"]["ref"] == f"${{{{ needs.nightly-plan.outputs.{name} }}}}"


def _run_pins(tmp_path, heads: dict[str, str], kind: str = "full") -> tuple[subprocess.CompletedProcess, str]:
    """The `pins` step's script, run by bash as a runner would (`bash -e`), with
    `${{ steps.tree.outputs.tree }}` filled in, `heads["xtasks"]` (if any) as the
    SHA the `xtasks` step resolved, in its `XTASKS` env, and a stand-in `git`
    that answers `ls-remote` for wl-xsavefile's main with `heads["preproc"]` (if
    any), and nothing for any other URL."""
    step = _step(_jobs()["nightly-plan"], id="pins")
    assert step["env"] == {"XTASKS": "${{ steps.xtasks.outputs.sha }}",
                           "KIND": "${{ steps.scope.outputs.kind }}"}, step["env"]
    script = step["run"]
    script = script.replace("${{ steps.tree.outputs.tree }}", "a" * 40)
    assert "${{" not in script, script
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    answers = "\n".join(
        f'  "https://github.com/{_NEIGHBORS[name]}.git refs/heads/main") '
        f"printf '%s\\trefs/heads/main\\n' {shlex.quote(sha)} ;;"
        for name, sha in heads.items()
        if name == "preproc"
    )
    fake = bin_dir / "git"
    fake.write_text(
        '#!/bin/sh\n[ "$1" = ls-remote ] || exit 2\ncase "$2 $3" in\n'
        f"{answers}\n  *) exit 0 ;;\nesac\n"
    )
    fake.chmod(0o755)
    output = tmp_path / "github_output"
    output.write_text("")
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           "GITHUB_OUTPUT": str(output), "XTASKS": heads.get("xtasks", ""), "KIND": kind}
    done = subprocess.run(
        ["bash", "-e", "-c", script], env=env, capture_output=True, text=True, timeout=30
    )
    return done, output.read_text()


def test_the_pins_step_outputs_both_heads_and_the_key_and_refuses_anything_else(tmp_path):
    """Two good heads give the three outputs; a head that is not 40 hex
    characters (an empty answer, a moved repository, an error page) fails the
    step and writes nothing, so no shard checks out a guess."""
    preproc, xtasks = "1" * 40, "2" * 40
    done, written = _run_pins(tmp_path, {"preproc": preproc, "xtasks": xtasks})
    assert done.returncode == 0, done.stderr
    assert written.splitlines() == [
        f"preproc={preproc}",
        f"xtasks={xtasks}",
        f"key=mutation-full-passed-{'a' * 40}-{preproc}-{xtasks}",
    ]

    branch = tmp_path / "branch"
    branch.mkdir()
    done, written = _run_pins(branch, {"preproc": preproc, "xtasks": xtasks}, "branch")
    assert done.returncode == 0, done.stderr
    assert written.splitlines()[-1] == f"key=mutation-branch-passed-{'a' * 40}-{preproc}-{xtasks}"

    for heads in (
        {"preproc": preproc},
        {"preproc": preproc, "xtasks": "main"},
        {"xtasks": xtasks},
    ):
        bad = tmp_path / "-".join(f"{k}={v[:4]}" for k, v in heads.items())
        bad.mkdir(parents=True)
        done, written = _run_pins(bad, heads)
        assert done.returncode != 0, heads
        assert written == "", heads


def test_the_monthly_sweeps_skip_is_looked_up_on_that_night_only_and_fails_closed():
    """Looked up on the night that would sweep, never on a dispatch, which always sweeps; an
    error in the look-up is not a failed plan (`continue-on-error`) but an empty `hit`, which
    is not `'true'`, so the sweep runs. The key is the checked-out commit's tree, not its SHA
    (2026-12-06). The window reaches last month's first Saturday, 35 days back at most."""
    jobs = _jobs()
    plan = jobs["nightly-plan"]
    assert "github.event_name == 'schedule'" in plan["if"]
    assert "github.event_name == 'workflow_dispatch'" in plan["if"]
    assert plan["permissions"] == {"actions": "read", "contents": "read"}
    tree = _step(plan, id="tree")
    assert "git rev-parse 'HEAD^{tree}'" in tree["run"]
    passed = _step(plan, id="passed")
    assert passed["continue-on-error"] is True
    assert passed["if"] == "github.event_name == 'schedule' && steps.scope.outputs.sweep == 'true'"
    assert passed["env"]["GH_TOKEN"] == "${{ github.token }}"
    call = re.search(r"tools/sweep_passed\.py (.*?)\)\"", passed["run"])[1]
    assert "steps.tree.outputs.tree" in call and "--push" not in call
    assert int(call.split()[-1]) == 36
    assert plan["outputs"]["hit"] == "${{ steps.passed.outputs.hit }}"
    # The plan and each part of a sweep diff against `origin/main`'s history.
    for name in ("nightly-plan", "mutation-full"):
        (own,) = [s for s in jobs[name]["steps"] if s.get("uses", "").startswith("actions/checkout")
                  and "repository" not in s.get("with", {})]
        assert own["with"]["fetch-depth"] == 0, name


def _push_lookup(tmp_path, monkeypatch, answer: str) -> str:
    """What the push gate's look-up step writes to `GITHUB_OUTPUT` when `tools/sweep_passed.py`,
    stood in for, does `answer`; the step must exit 0 either way."""
    step = _step(_jobs()["mutation"], id="passed")
    script = step["run"].replace("${{ github.repository }}", "o/r").replace(
        "${{ github.event.before }}", "b" * 40)
    assert "${{" not in script
    bin_dir = tmp_path / "lookup-bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "python3"
    tree = subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=gate.ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()
    fake.write_text(
        f'#!/bin/sh\n[ "$*" = "tools/sweep_passed.py --push o/r {tree} {"b" * 40}" ] || exit 9\n{answer}\n')
    fake.chmod(0o755)
    output = tmp_path / "lookup-output"
    output.write_text("")
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           "GITHUB_OUTPUT": str(output)}
    done = subprocess.run(["bash", "-e", "-c", script], env=env, cwd=gate.ROOT,
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return output.read_text()


def test_a_push_a_sweep_already_judged_mutates_nothing_and_any_doubt_sweeps(tmp_path, monkeypatch):
    """Since 2026-12-24: a merge's push judged again what its branch's sweep had, and hit
    GitHub's six hours doing it. The look-up is the first step after the checkout it needs, on
    a push alone; only the word `true` from a look-up that exited 0 skips the rest, and every
    later step asks the same question, so none runs half a job."""
    push = _jobs()["mutation"]
    assert push["permissions"] == {"actions": "read", "contents": "read"}
    checkout, look, *rest = push["steps"]
    assert checkout["with"] == {"fetch-depth": 0} and "if" not in checkout
    assert look["id"] == "passed" and look["if"] == "github.event_name == 'push'"
    assert look["continue-on-error"] is True
    assert look["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert rest and all(step.get("if") == "steps.passed.outputs.hit != 'true'" for step in rest)

    assert _push_lookup(tmp_path, monkeypatch, "echo true") == "hit=true\n"
    for doubt in ("exit 0", "exit 1", "echo true; exit 1", "echo maybe"):
        assert _push_lookup(tmp_path, monkeypatch, doubt) == "", doubt


def test_the_pass_is_named_only_after_every_shard_of_a_scheduled_or_dispatched_sweep():
    """A name for a partial sweep would skip the next night on a tree nobody fully
    checked. The job needs every shard (`mutation-full`'s result), runs for a
    dispatch as well as a night, and is named by the plan's key, which says whether it was a
    full sweep or a branch's (`test_the_pins_step_...`)."""
    jobs = _jobs()
    saved = jobs["mutation-full-passed"]
    assert saved["needs"] == ["nightly-plan", "mutation-full"]
    assert "github.event_name == 'schedule'" in saved["if"]
    assert "github.event_name == 'workflow_dispatch'" in saved["if"]
    assert "needs.mutation-full.result == 'success'" in saved["if"]
    assert saved["name"] == "${{ needs.nightly-plan.outputs.key }}"
    assert _KEY not in str(saved)  # nothing is cached: a branch's cache cannot reach main's


def test_pushes_cancel_their_predecessors_and_sweeps_are_never_cancelled():
    """The PI's decision of 2026-12-06: a new push cancels the branch's older run,
    but a scheduled or dispatched sweep waits instead (an event-name group keeps a
    push out of a dispatch's group, and false keeps the next night from killing
    the last)."""
    concurrency = _workflow()["concurrency"]
    assert concurrency["group"] == (
        "${{ github.workflow }}-${{ github.ref }}-${{ github.event_name }}"
    )
    assert concurrency["cancel-in-progress"] == (
        "${{ github.event_name == 'push' || github.event_name == 'pull_request' }}"
    )


def test_the_test_job_still_runs_every_night():
    """The suite on three Pythons is cheap, and on a skipped night it is what still
    sees the neighbors drift. Neither it nor the push gate waits on the plan."""
    jobs = _jobs()
    assert "if" not in jobs["test"]
    assert "needs" not in jobs["test"]
    assert "needs" not in jobs["mutation"]



def _when(condition: str, event: str, ref: str) -> bool:
    """A job's `if:` evaluated for one run, by GitHub's rules for the little it uses here:
    `github.event_name` and `github.ref` against string literals with `==` and `!=`, joined
    by `&&`, `||` and parentheses. Anything else in it is refused, so a condition this
    cannot read fails the test that asks rather than evaluating to a guess."""
    tokens = re.findall(r"\s*(github\.event_name|github\.ref|'[^']*'|==|!=|&&|\|\||\(|\))", condition)
    assert "".join(tokens).replace(" ", "") == condition.replace(" ", ""), condition
    names = {"github.event_name": repr(event), "github.ref": repr(ref)}
    words = {"&&": " and ", "||": " or "}
    python = "".join(names.get(t.strip(), words.get(t.strip(), t)) for t in tokens)
    return bool(eval(python, {"__builtins__": {}}, {}))


_RUNS = [
    # (event, ref, the push gate runs?): the PI, 2026-12-08, "No mutation on branch pushes".
    ("push", "refs/heads/ci-savings-2", False),
    ("push", "refs/heads/main", True),
    ("push", "refs/heads/mainline", False),
    ("pull_request", "refs/pull/7/merge", True),
    ("schedule", "refs/heads/main", False),
    ("workflow_dispatch", "refs/heads/ci-savings-2", False),
    ("workflow_dispatch", "refs/heads/main", False),
]


@pytest.mark.parametrize("event, ref, runs", _RUNS)
def test_a_branchs_push_runs_no_mutation_and_main_and_pull_requests_do(event, ref, runs):
    """The PI, 2026-12-08: a push to any branch but `main` runs the tests alone; a push to
    `main` and a pull request keep their mutation; the monthly sweep and a hand dispatch have
    theirs in `mutation-full`."""
    assert _when(_jobs()["mutation"]["if"], event, ref) is runs


@pytest.mark.parametrize("event, sweep, hit, runs", [
    ("schedule", "true", "", True),
    ("schedule", "true", "true", False),
    ("schedule", "false", "", False),
    ("workflow_dispatch", "true", "", True),
    ("push", "true", "", False),
])
def test_the_sweep_runs_when_the_plan_says_so_and_no_pass_was_found(event, sweep, hit, runs):
    """What the plan decided is what runs: a night with no sweep planned starts no part, and an
    empty `hit` (no pass, or a look-up that failed) does not stop one."""
    condition = _jobs()["mutation-full"]["if"]
    for name, value in (("sweep", sweep), ("hit", hit)):
        assert condition.count(f"needs.nightly-plan.outputs.{name}") == 1
        condition = condition.replace(f"needs.nightly-plan.outputs.{name}", f"'{value}'")
    assert _when(condition, event, "refs/heads/main") is runs


def test_the_if_reader_refuses_what_it_cannot_read():
    with pytest.raises(AssertionError):
        _when("contains(github.ref, 'main')", "push", "refs/heads/main")


_MAP_PATH = ".mutation-map/map.json"
_MAP_KEY = (
    "mutation-map-${{ needs.nightly-plan.outputs.tree }}-${{ needs.nightly-plan.outputs.preproc }}"
    "-${{ needs.nightly-plan.outputs.xtasks }}"
)





def test_the_map_is_built_once_a_sweep_kept_by_tree_and_read_by_every_shard():
    """The PI's "Reuse a nightly coverage map" (2026-12-07), as wired: `mutation-map` runs
    on a nightly and a dispatch, a skipped night included (it needs only the plan), looks
    its key up first and builds and saves only on a miss, under the plan's tree and pins;
    every shard needs it, restores that exact key to the one path, and hands the gate
    `--map`. A shard whose restore errs carries on (`continue-on-error`) to the fallback."""
    jobs = _jobs()
    plan = jobs["nightly-plan"]
    assert plan["outputs"]["tree"] == "${{ steps.tree.outputs.tree }}"

    built = jobs["mutation-map"]
    assert _needs(built) == ["nightly-plan"]
    assert built["if"] == (
        "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'"
    )
    first, *rest = built["steps"]
    assert first["id"] == "have" and first["uses"] == "actions/cache/restore@v6"
    assert first["continue-on-error"] is True
    assert first["with"] == {"path": _MAP_PATH, "key": _MAP_KEY, "lookup-only": True}
    for step in rest:
        assert step.get("if") == "steps.have.outputs.cache-hit != 'true'", step
    build = _step(built, name="Build the map (mutate.py --build-map)")
    assert build["run"] == f"python -u tools/mutate.py --build-map {_MAP_PATH}"
    assert build["env"] == {"WLX_REQUIRE_PREPROC": "1", "WLX_REQUIRE_XTASKS": "1",
                            "WLX_REQUIRE_DISPLAY": "protocol"}
    save = rest[-1]
    assert save["uses"] == "actions/cache/save@v6"
    assert save["with"] == {"path": _MAP_PATH, "key": _MAP_KEY}
    assert rest.index(build) == len(rest) - 2
    for name, repository in _NEIGHBORS.items():
        checkout = _step(built, repository=repository)
        assert checkout["with"]["ref"] == f"${{{{ needs.nightly-plan.outputs.{name} }}}}"

    full = jobs["mutation-full"]
    assert _needs(full) == ["nightly-plan", "mutation-map"]
    restore = _step(full, name="Restore this run's coverage map (mutation-map)")
    assert restore["uses"] == "actions/cache/restore@v6"
    assert restore["continue-on-error"] is True
    assert restore["with"] == {"path": _MAP_PATH, "key": _MAP_KEY}
    steps = full["steps"]
    assert steps.index(restore) == len(steps) - 2
    argv = shlex.split(_gate_step("mutation-full")[1])
    assert argv[argv.index("--map") + 1] == _MAP_PATH and "--reuse-map" not in argv


def test_a_push_reads_the_newest_map_by_prefix_and_runs_its_own_baseline_under_it():
    """A push restores by the prefix alone (its key names nothing ever saved), so the
    newest map in its branch, else `main`'s, is read; and it hands the gate `--reuse-map`,
    never `--map`: a push's neighbors are their `main` of the moment, so another job's run
    is never its baseline. The path is the one the map job saves, which the cache's
    version stamps."""
    push = _jobs()["mutation"]
    restore = _step(push, name="Restore the newest coverage map")
    assert restore["uses"] == "actions/cache/restore@v6"
    assert restore["continue-on-error"] is True
    assert restore["with"]["path"] == _MAP_PATH
    assert restore["with"]["restore-keys"] == "mutation-map-"
    saved = [step["with"]["key"] for job in _jobs().values() for step in job["steps"]
             if step.get("uses", "").startswith("actions/cache/save")]
    assert saved == [_MAP_KEY], saved
    assert restore["with"]["key"] not in saved and _MAP_KEY.startswith("mutation-map-")
    steps = push["steps"]
    assert steps.index(restore) == len(steps) - 2
    argv = shlex.split(_gate_step("mutation")[1])
    assert argv[argv.index("--reuse-map") + 1] == _MAP_PATH and "--map" not in argv
    assert "--changed-only" in argv


def test_main_with_a_shard_past_the_function_count_says_so_and_passes(monkeypatch, capsys):
    n = len(_targets()) + 3
    monkeypatch.setattr(gate.subprocess, "run", _no_subprocess)
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--all", "--shard", f"{n}/{n}"])

    assert gate.main() == 0

    out = capsys.readouterr().out
    assert f"shard {n}/{n} is empty" in out
    assert "nothing to run" in out


def test_a_selected_module_with_no_functions_fails_every_shard(
    tmp_path, monkeypatch, capsys
):
    """Unsharded, `mutate.py --all` refuses a module with nothing to mutate -- and
    one that does not parse lists nothing too. Sharded, such a module has no
    functions to land anywhere, so it would simply vanish from every shard: a
    module in `RETURNS` that no sweep examines, and a green gate. Each shard
    refuses instead, since each computes the whole list."""
    (tmp_path / gate.PACKAGE).mkdir()
    (tmp_path / gate.PACKAGE / "full.py").write_text("def a(): ...\ndef b(): ...\n")
    (tmp_path / gate.PACKAGE / "hollow.py").write_text("LIMIT = 3\n")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "RETURNS", {"full": "None", "hollow": "None"})
    monkeypatch.setattr(gate, "EXEMPT", {})
    monkeypatch.setattr(gate.subprocess, "run", _no_subprocess)

    for k in (1, 2):
        monkeypatch.setattr(
            sys, "argv", ["mutation_gate.py", "--all", "--shard", f"{k}/2", "--dry-run"]
        )
        assert gate.main() == 1, k
        assert "NO FUNCTIONS TO MUTATE: hollow" in capsys.readouterr().out


# --- What a push is compared with (the PI, 2026-12-06: "Pushes sweep only their own change") -------


def _push_step_base(tmp_path, *, before: str, base_ref: str = "") -> str:
    """The `--base` the push gate step hands the gate, running its script as bash in a
    scratch repository with a stand-in `python` that prints its arguments."""
    script = _step(_jobs()["mutation"], name="Mutation gate (changed modules only, function shard ${{ matrix.shard }}/12)")["run"]
    script = (
        script.replace("${{ github.base_ref }}", base_ref)
        .replace("${{ github.event.before }}", before)
        .replace("${{ matrix.shard }}", "1")
    )
    assert "${{" not in script, script
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "python"
    fake.write_text('#!/bin/sh\nwhile [ "$1" != --base ]; do shift; done\necho "$2"\n')
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path / "repo", env=env,
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _scratch_repo(tmp_path) -> dict[str, str]:
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo,
                              capture_output=True, text=True, check=True)
        return done.stdout.strip()

    git("init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a")
    git("add", "."); git("commit", "-qm", "root")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("checkout", "-q", "-b", "branch")
    (repo / "b.txt").write_text("b")
    git("add", "."); git("commit", "-qm", "first push")
    first = git("rev-parse", "HEAD")
    (repo / "c.txt").write_text("c")
    git("add", "."); git("commit", "-qm", "second push")
    git("checkout", "-q", "--detach", "HEAD~1")
    (repo / "d.txt").write_text("d")
    git("add", "."); git("commit", "-qm", "force-pushed over the second")
    return {"first": first, "gone": "f" * 40, "git_root": str(repo)}


def test_a_push_is_compared_with_the_branch_before_it_and_the_fallbacks_with_main(tmp_path):
    ids = _scratch_repo(tmp_path)
    assert _push_step_base(tmp_path, before=ids["first"]) == ids["first"]
    for before in ("0" * 40, ids["gone"], ""):
        assert _push_step_base(tmp_path, before=before) == "origin/main", before
    assert _push_step_base(tmp_path, before=ids["first"], base_ref="develop") == "origin/develop"


def test_the_gate_diffs_from_the_merge_base_so_a_force_push_selects_its_own_change(tmp_path):
    """`before` still in the repository but no longer an ancestor of the new tip (a force
    push): `before...HEAD` is the files changed since the two parted, here the replaced
    commit's `d.txt` and not the other side's `c.txt`."""
    ids = _scratch_repo(tmp_path)
    repo = tmp_path / "repo"
    c_commit = subprocess.run(["git", "rev-parse", "branch"], cwd=repo, capture_output=True,
                              text=True, check=True).stdout.strip()
    old_root = gate.ROOT
    gate.ROOT = repo
    try:
        assert gate.changed_files(c_commit) == ["d.txt"]
        assert gate.changed_files(ids["first"]) == ["d.txt"]
    finally:
        gate.ROOT = old_root


# --- Python 3.13 only (the lab owner's ruling, 2026-12-20) --------------------------------------------


def test_the_test_job_runs_python_313_alone_on_every_event():
    """The `test` job's matrix is the one literal ["3.13"], whatever the event or ref: the
    branch-push shortcut (3.12 alone) and the 3.11 to 3.13 range are gone. A matrix that
    reads a context again would need this test to evaluate it, so it is refused here."""
    assert _jobs()["test"]["strategy"]["matrix"]["python"] == ["3.13"]


def test_pyproject_and_the_manifest_say_python_313_or_later():
    import tomllib

    import yaml

    root = gate.ROOT
    assert tomllib.loads((root / "pyproject.toml").read_text())["project"]["requires-python"] == ">=3.13"
    third = yaml.safe_load((root / "wl.yaml").read_text())["third_party"]
    assert [d["constraint"] for d in third if d["name"] == "python"] == [">=3.13"]


# --- A push mutates the functions it changed (the PI, 2026-12-07) -----------------------------------

_BEFORE = (
    "LIMIT = 3\n"                      # 1
    "\n"                               # 2
    "\n"                               # 3
    "def kept():\n"                    # 4
    "    return 1\n"                   # 5
    "\n"                               # 6
    "\n"                               # 7
    "@decorate(2)\n"                   # 8
    "def decorated():\n"               # 9
    "    return 2\n"                   # 10
    "\n"                               # 11
    "\n"                               # 12
    "def outer():\n"                   # 13
    "    def inner():\n"               # 14
    "        return 3\n"               # 15
    "    return inner\n"               # 16
    "\n"                               # 17
    "\n"                               # 18
    "class Thing:\n"                   # 19
    "    size = 4\n"                   # 20
    "\n"                               # 21
    "    def method(self):\n"          # 22
    "        x = 5\n"                  # 23
    "        return x\n"               # 24
    "\n"                               # 25
    "\n"                               # 26
    "def doomed():\n"                  # 27
    "    return 6\n"                   # 28
)


def _hunks(old: str | None, new: str, tmp_path) -> list:
    """The `-U0` hunks git itself gives between `old` and `new`."""
    a, b = tmp_path / "a.py", tmp_path / "b.py"
    a.write_text(old or "")
    b.write_text(new)
    done = subprocess.run(["git", "diff", "--no-index", "-U0", "--no-color", str(a), str(b)],
                          capture_output=True, text=True)
    assert done.returncode in (0, 1), done.stderr
    return gate.parse_hunks(done.stdout)


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (lambda s: s.replace("    return 1\n", "    return 10\n"), ["kept"]),
        (lambda s: s.replace("@decorate(2)", "@decorate(20)"), ["decorated"]),
        (lambda s: s.replace("def kept():", "def kept(n=1):"), ["kept"]),
        (lambda s: s.replace("        return 3\n", "        return 30\n"), ["outer", "inner"]),
        (lambda s: s.replace("        x = 5\n", ""), ["method"]),
        (lambda s: s.replace("    size = 4\n", "    size = 40\n"), []),
        (lambda s: s.replace("LIMIT = 3", "LIMIT = 30"), []),
        (lambda s: s.replace("def doomed():\n    return 6\n", ""), []),
        (lambda s: s + "\n\ndef fresh():\n    return 7\n", ["fresh"]),
        (lambda s: s.replace("    return 1\n", "    # one\n    return 1\n"), ["kept"]),
    ],
    ids=["body", "decorator", "signature", "nested", "deleted-line-in-a-method",
         "class-attribute", "module-constant", "deleted-function", "new-function", "comment-inside"],
)
def test_a_push_names_each_function_whose_lines_it_touched_by_the_parser(
    tmp_path, edit, expected
):
    """`touched_functions`, with git's own hunks: a definition's lines run from its first
    decorator to its end, on both sides of the diff, so a line only deleted still names its
    function; a line outside every function names none; a deleted function is not there to
    mutate; and the order is `mutate.py --all`'s."""
    after = edit(_BEFORE)
    assert after != _BEFORE
    assert gate.touched_functions(_BEFORE, after, _hunks(_BEFORE, after, tmp_path)) == expected


def test_a_new_file_names_all_its_functions_and_an_unparseable_one_raises(tmp_path):
    assert gate.touched_functions(None, _BEFORE, _hunks(None, _BEFORE, tmp_path)) == [
        "kept", "decorated", "outer", "inner", "method", "doomed"
    ]
    broken = _BEFORE.replace("def kept():", "def kept(:")
    with pytest.raises(SyntaxError):
        gate.touched_functions(_BEFORE, broken, _hunks(_BEFORE, broken, tmp_path))


def test_a_name_defined_twice_and_touched_once_is_named_once(tmp_path):
    before = "class A:\n    def run(self):\n        return 1\n\n\nclass B:\n    def run(self):\n        return 2\n"
    after = before.replace("return 2", "return 20")
    assert gate.touched_functions(before, after, _hunks(before, after, tmp_path)) == ["run"]


_TESTS_BEFORE = (
    "import pytest\n"                  # 1
    "\n"                               # 2
    "from wl_xcon import mod\n"        # 3
    "\n"                               # 4
    "\n"                               # 5
    "def _helper():\n"                 # 6
    "    return 1\n"                   # 7
    "\n"                               # 8
    "\n"                               # 9
    "@pytest.fixture\n"                # 10
    "def frame():\n"                   # 11
    "    return 2\n"                   # 12
    "\n"                               # 13
    "\n"                               # 14
    "def test_a():\n"                  # 15
    "    assert mod.a() == 1\n"        # 16
    "\n"                               # 17
    "\n"                               # 18
    "@pytest.mark.parametrize('n', [1])\n"  # 19
    "def test_b(n):\n"                 # 20
    "    assert mod.b() == n\n"        # 21
    "\n"                               # 22
    "\n"                               # 23
    "class TestC:\n"                   # 24
    "    def test_c(self):\n"          # 25
    "        assert mod.c()\n"         # 26
    "\n"                               # 27
    "\n"                               # 28
    'EXPECTED = """\n'                 # 29: test data, not code: the review's I2
    "line one\n"                       # 30
    "\n"                               # 31
    "# not a comment\n"                # 32
    '"""\n'                            # 33
)


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (lambda s: s.replace("    assert mod.a() == 1\n", "    assert mod.a()\n"), {"test_a"}),
        (lambda s: s.replace("[1])", "[1, 2])"), {"test_b"}),
        (lambda s: s.replace("        assert mod.c()\n", "        pass\n"), {"TestC"}),
        (lambda s: s.replace("def test_a():\n    assert mod.a() == 1\n\n\n", ""), {"test_a"}),
        (lambda s: s + "\n\ndef test_new():\n    assert mod.d()\n", {"test_new"}),
        (lambda s: s.replace("\n\ndef test_a", "\n\n# about a\ndef test_a"), set()),
        (lambda s: s.replace("    return 1\n", "    return 10\n"), None),
        (lambda s: s.replace("    return 2\n", "    return 20\n"), None),
        (lambda s: s.replace("from wl_xcon import mod\n", "from wl_xcon import mod, other\n"), None),
        (lambda s: s.replace("line one\n\n", "line one\n"), None),
        (lambda s: s.replace("# not a comment", "# changed"), None),
        (lambda s: s.replace("\n\nEXPECTED", "\n\n\nEXPECTED"), set()),
    ],
    ids=["a-test-body", "a-parametrize", "a-test-class", "a-deleted-test", "a-new-test",
         "a-comment-between", "a-helper", "a-fixture", "an-import",
         "a-blank-line-inside-a-string", "a-comment-like-line-inside-a-string",
         "a-blank-line-between-statements"],
)
def test_a_test_file_change_names_its_tests_or_says_it_cannot(tmp_path, edit, expected):
    """`touched_tests`: the top-level tests whose lines changed on either side, a deleted
    one by its old name; `None` (the whole module, as before) when code outside every test
    changed, a helper, a fixture, an import or test data, which can reach tests it does not
    name. A line inside a string is the string's, never a blank line or a comment: the
    parser says where each statement runs (the review's I2); only a line between statements
    is passed over."""
    after = edit(_TESTS_BEFORE)
    assert after != _TESTS_BEFORE
    assert gate.touched_tests(_TESTS_BEFORE, after, _hunks(_TESTS_BEFORE, after, tmp_path)) == expected


def test_the_map_names_what_the_changed_tests_reached_in_their_own_module_only():
    suite_map = gate._load_mutate().SuiteMap(
        tree="", summary="", seconds=1.0, started=5,
        tests=("tests/test_mod.py::test_a", "tests/test_mod.py::test_b[1]",
               "tests/test_mod.py::TestC::test_c", "tests/test_other.py::test_a",
               "tests/test_mod.py::test_ab"),
        functions={"wl_xcon/mod.py": {"a": (0,), "b": (1,), "c": (2,), "d": (3,), "ab": (4,),
                                      "none": ()},
                   "wl_xcon/other.py": {"o": (0,)}},
        unmatched=0, took=(0.2,) * 5,
    )
    assert gate.reached(suite_map, "mod", "tests/test_mod.py", {"test_a"}) == {"a"}
    assert gate.reached(suite_map, "mod", "tests/test_mod.py", {"test_b", "TestC"}) == {"b", "c"}
    assert gate.reached(suite_map, "mod", "tests/test_mod.py", {"test_new"}) == set()


def _push_repo(tmp_path, monkeypatch) -> dict:
    """A scratch repository shaped as this one, `ROOT` moved there: `wl_xcon/mod.py` with
    four functions, its test file with three tests, committed as `main`; the caller edits and
    commits a push on `branch`. A map of `main`'s tree says test_a reaches a, test_b b and
    test_c c and ab."""
    repo = tmp_path / "repo"
    (repo / gate.PACKAGE).mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / gate.PACKAGE / "mod.py").write_text(
        "LIMIT = 1\n\n\ndef a():\n    return 1\n\n\ndef b():\n    return 2\n\n\n"
        "def c():\n    return 3\n\n\ndef ab():\n    return a() + b()\n"
    )
    (repo / "tests" / "test_mod.py").write_text(_TESTS_BEFORE)

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-qm", "main")
    git("checkout", "-q", "-b", "branch")
    monkeypatch.setattr(gate, "ROOT", repo)
    monkeypatch.setattr(gate, "RETURNS", {"mod": "None"})
    monkeypatch.setattr(gate, "EXEMPT", {"__init__": "x"})
    suite_map = gate._load_mutate().SuiteMap(
        tree="0" * 64, summary="3 passed", seconds=1.0, started=3,
        tests=("tests/test_mod.py::test_a", "tests/test_mod.py::test_b[1]",
               "tests/test_mod.py::TestC::test_c"),
        functions={"wl_xcon/mod.py": {"a": (0,), "b": (1,), "c": (2,), "ab": (2,)}},
        unmatched=0, took=(0.1, 0.1, 0.1),
    )
    path = tmp_path / "map.json"
    suite_map.save(path)

    def push(edits: dict[str, str], moves: dict[str, str] | None = None):
        for old, new in (moves or {}).items():
            git("mv", old, new)
        for name, text in edits.items():
            (repo / name).write_text(text)
        git("add", "-A")
        git("commit", "-qm", "push")
        return git("rev-parse", "HEAD")

    return {"push": push, "map": path, "repo": repo,
            "mod": (repo / gate.PACKAGE / "mod.py").read_text()}


def _git_through(fake):
    """`fake` for every command but git's, which runs for real: the gate diffs the scratch
    repository with the same `subprocess.run` that launches its sweeps."""
    real = subprocess.run

    def run(command, *args, **kwargs):
        if command[0] == "git":
            return real(command, *args, **kwargs)
        return fake(command, *args, **kwargs)

    return run


def _narrowed(env, base="main"):
    changed = gate.changed_files(base)
    modules, _ = gate.select(changed, changed_only=True)
    return gate.narrow(modules, changed, base, gate._load_mutate().read_map(env["map"]),
                       gate.moved_files(base))


def test_a_push_of_one_function_mutates_that_function_alone(tmp_path, monkeypatch):
    env = _push_repo(tmp_path, monkeypatch)
    env["push"]({"wl_xcon/mod.py": env["mod"].replace("return 3", "return 30")})

    plan, why = _narrowed(env)

    assert plan == {"mod": ["c"]}
    assert why == ["mod: 1 of 4 function(s) -- c"]


def test_a_push_of_a_test_mutates_what_the_map_says_that_test_reached(tmp_path, monkeypatch):
    """A weakened test still has the functions it guarded mutated: `TestC` reached `c` and
    `ab`. A source change beside it adds its own function."""
    env = _push_repo(tmp_path, monkeypatch)
    env["push"]({
        "tests/test_mod.py": _TESTS_BEFORE.replace("        assert mod.c()\n", "        pass\n"),
        "wl_xcon/mod.py": env["mod"].replace("return 1\n", "return 10\n"),
    })

    plan, _ = _narrowed(env)

    assert plan == {"mod": ["a", "c", "ab"]}


@pytest.mark.parametrize(
    ("edits", "because"),
    [
        ({"tests/test_mod.py": _TESTS_BEFORE.replace("    return 1\n", "    return 10\n")},
         "tests/test_mod.py changed outside any test it could name"),
        ({"wl_xcon/mod.py": "def a(:\n"}, "wl_xcon/mod.py does not parse"),
    ],
    ids=["a-helper", "unparseable-source"],
)
def test_what_a_push_cannot_pin_to_functions_mutates_the_whole_module(
    tmp_path, monkeypatch, edits, because
):
    env = _push_repo(tmp_path, monkeypatch)
    env["push"](edits)

    plan, why = _narrowed(env)

    assert plan == {"mod": None}
    assert because in why[0], why


def test_a_test_change_without_a_map_mutates_the_whole_module(tmp_path, monkeypatch):
    env = _push_repo(tmp_path, monkeypatch)
    env["push"]({"tests/test_mod.py": _TESTS_BEFORE.replace("[1])", "[1, 2])")})
    changed = gate.changed_files("main")

    plan, why = gate.narrow(["mod"], changed, "main", None)

    assert plan == {"mod": None}
    assert "there is no map" in why[0], why


def test_a_push_touching_no_function_mutates_nothing_and_says_so(tmp_path, monkeypatch):
    env = _push_repo(tmp_path, monkeypatch)
    env["push"]({"wl_xcon/mod.py": env["mod"].replace("LIMIT = 1", "LIMIT = 2")})

    plan, why = _narrowed(env)

    assert plan == {}
    assert why == ["mod: nothing -- no function's lines changed and no changed test reached one"]


def test_a_push_sweeps_its_functions_through_main_sharded_and_a_global_change_still_adds_nothing(
    tmp_path, monkeypatch, capsys
):
    """The path, not the piece: `main --changed-only --base main --shard K/2 --reuse-map`
    cuts only the push's two functions, one a shard, `--only` naming each, beside a GLOBAL
    path that, as before, does not escalate and says so."""
    env = _push_repo(tmp_path, monkeypatch)
    (env["repo"] / "pyproject.toml").write_text("# changed\n")
    env["push"]({"wl_xcon/mod.py": env["mod"].replace("return 2\n", "return 20\n")
                 .replace("return a() + b()", "return b() + a()")})
    seen = []
    for k in (1, 2):
        commands: list[list[str]] = []
        monkeypatch.setattr(gate.subprocess, "run", _git_through(_recorder_at(commands, env["repo"])))
        monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--changed-only", "--base", "main",
                                          "--shard", f"{k}/2", "--reuse-map", str(env["map"])])
        assert gate.main() == 0, k
        seen += [c for c in commands if "--all" in c]
        out = capsys.readouterr().out
        assert "pyproject.toml changed; --changed-only does not escalate on it" in out, out
        assert "mod: 2 of 4 function(s) -- b, ab" in out, out
        assert f"shard {k}/2: 1 of 2 function(s)" in out, out
    assert [c[c.index("--only") + 1] for c in seen] == ["b", "ab"], seen


def test_without_changed_only_a_changed_module_is_still_swept_whole(tmp_path, monkeypatch, capsys):
    """Function-level selection is a push's (`--changed-only`); a diff without it selects
    and escalates by module exactly as before."""
    env = _push_repo(tmp_path, monkeypatch)
    env["push"]({"wl_xcon/mod.py": env["mod"].replace("return 3", "return 30")})
    monkeypatch.setattr(gate.subprocess, "run", _git_through(_no_subprocess))
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--base", "main", "--dry-run"])

    assert gate.main() == 0

    out = capsys.readouterr().out
    assert "function(s) --" not in out, out
    assert "map: would build" not in out and "no map: 4 function(s)" in out, out


def test_a_later_push_changing_a_test_the_map_does_not_know_mutates_the_whole_module(
    tmp_path, monkeypatch
):
    """The review's I1. A branch's first push adds `test_new`; its second, diffed from the
    first's tip as a push is, weakens it. `main`'s map has never seen `test_new`, so what it
    reached is unknown: the whole module, never `nothing`."""
    env = _push_repo(tmp_path, monkeypatch)
    added = _TESTS_BEFORE + "\n\ndef test_new():\n    assert mod.c() == 3\n"
    first = env["push"]({"tests/test_mod.py": added})
    env["push"]({"tests/test_mod.py": added.replace("assert mod.c() == 3", "assert mod.c()")})

    plan, why = _narrowed(env, base=first)

    assert plan == {"mod": None}, why
    assert "test_new changed, and the map does not know it, so it cannot say what it reached" in why[0], why


def test_a_test_new_in_this_push_alone_still_adds_nothing(tmp_path, monkeypatch):
    """The other side of I1: a test absent from the file before this push is new, and a new
    test can only catch more, so it widens nothing."""
    env = _push_repo(tmp_path, monkeypatch)
    env["push"]({"tests/test_mod.py": _TESTS_BEFORE + "\n\ndef test_new():\n    assert mod.c()\n"})

    plan, why = _narrowed(env)

    assert plan == {}, why


def _own_map(env, tests: tuple[str, ...], reach: dict[str, tuple[int, ...]]) -> None:
    """The map replaced by one of the branch's own tip, as `mutation-map` builds in its sweep."""
    record = gate._load_mutate().read_map(env["map"])
    record._replace(
        tests=tests, took=(0.1,) * len(tests), functions={"wl_xcon/mod.py": reach}, started=len(tests)
    ).save(env["map"])


def test_a_new_test_adds_nothing_even_where_the_branchs_own_map_knows_it(tmp_path, monkeypatch):
    """A branch's sweep reads its own tip's map, which holds the tests the branch added; each
    would otherwise bring in everything it reaches, changed or not."""
    env = _push_repo(tmp_path, monkeypatch)
    env["push"]({"tests/test_mod.py": _TESTS_BEFORE + "\n\ndef test_new():\n    assert mod.c()\n"})
    _own_map(env, ("tests/test_mod.py::test_a", "tests/test_mod.py::test_b[1]",
                   "tests/test_mod.py::TestC::test_c", "tests/test_mod.py::test_new"),
             {"a": (0,), "b": (1,), "c": (2, 3), "ab": (2,)})

    plan, why = _narrowed(env)

    assert plan == {}, why


def test_a_deleted_test_takes_the_whole_module_under_the_branchs_own_map(tmp_path, monkeypatch):
    """The tip's map cannot say what a deleted test reached, so its module is swept whole."""
    env = _push_repo(tmp_path, monkeypatch)
    before = _TESTS_BEFORE + "\n\ndef test_gone():\n    assert mod.c()\n"
    first = env["push"]({"tests/test_mod.py": before})
    env["push"]({"tests/test_mod.py": _TESTS_BEFORE})
    _own_map(env, ("tests/test_mod.py::test_a", "tests/test_mod.py::test_b[1]",
                   "tests/test_mod.py::TestC::test_c"), {"a": (0,), "b": (1,), "c": (2,), "ab": (2,)})

    plan, why = _narrowed(env, base=first)

    assert plan == {"mod": None}, why


def test_a_changed_test_file_also_mutates_every_function_the_map_does_not_list(
    tmp_path, monkeypatch
):
    """The review's I1, its second case. A first push adds `fresh` to the module; a second
    weakens `test_a`. The map is `main`'s, where `fresh` does not exist, so its reach says
    nothing of `fresh`: it is mutated beside `a`, which `test_a` reached."""
    env = _push_repo(tmp_path, monkeypatch)
    first = env["push"]({"wl_xcon/mod.py": env["mod"] + "\n\ndef fresh():\n    return 9\n"})
    env["push"]({"tests/test_mod.py": _TESTS_BEFORE.replace("assert mod.a() == 1", "assert mod.a()")})

    plan, why = _narrowed(env, base=first)

    assert plan == {"mod": ["a", "fresh"]}, why


def _with_other(env, monkeypatch):
    """A second module, `other`, declared, on disk and known to the map (one test of
    `test_mod.py` reached its one function), so nothing about it is new to the map."""
    monkeypatch.setattr(gate, "RETURNS", {"mod": "None", "other": "None"})
    record = gate._load_mutate().read_map(env["map"])
    record._replace(
        functions={**record.functions, "wl_xcon/other.py": {"o": (0,)}}
    ).save(env["map"])
    return "def o():\n    return 0\n"


def test_a_moved_test_file_sweeps_both_its_modules_whole(tmp_path, monkeypatch):
    """The review's Minor 4. `tests/test_mod.py` moved to `tests/test_other.py`: git's rename
    detection listed only the new path, so `mod` lost its tests unselected, and `other`'s
    tests were all unknown to the map, so `other` read `nothing`. Both are swept whole."""
    env = _push_repo(tmp_path, monkeypatch)
    other = _with_other(env, monkeypatch)
    env["push"]({"wl_xcon/other.py": other})
    first = env["push"]({}, moves={"tests/test_mod.py": "tests/test_other.py"})

    assert gate.changed_files(first + "~1") == ["tests/test_mod.py", "tests/test_other.py"]
    assert gate.moved_files(first + "~1") == {"tests/test_mod.py", "tests/test_other.py"}
    plan, why = _narrowed(env, base=first + "~1")

    assert plan == {"mod": None, "other": None}, why
    assert all(line.endswith("moved") for line in why), why


def test_a_moved_and_edited_source_file_sweeps_its_module_whole(tmp_path, monkeypatch):
    """A module's source moved (and edited a little, as a move often is): never cut to the
    functions a line diff would name across the move."""
    env = _push_repo(tmp_path, monkeypatch)
    _with_other(env, monkeypatch)
    monkeypatch.setattr(gate, "RETURNS", {"other": "None"})
    env["push"]({"wl_xcon/other.py": env["mod"].replace("return 3", "return 30")},
                moves={"wl_xcon/mod.py": "wl_xcon/other.py"})

    plan, why = _narrowed(env)

    assert plan == {"other": None}, why
    assert why == ["other: the whole module, 4 function(s) -- wl_xcon/other.py moved"]


def test_when_git_cannot_say_what_moved_every_module_is_whole(tmp_path, monkeypatch):
    env = _push_repo(tmp_path, monkeypatch)
    env["push"]({"wl_xcon/mod.py": env["mod"].replace("return 3", "return 30")})
    changed = gate.changed_files("main")

    plan, why = gate.narrow(["mod"], changed, "main", None, None)

    assert plan == {"mod": None}
    assert "git cannot say which files moved" in why[0], why


def test_main_sweeps_a_moved_files_modules_whole(tmp_path, monkeypatch, capsys):
    """The path, not the piece: `main --changed-only` on a push that moved a test file lists
    both its modules whole, saying they moved."""
    env = _push_repo(tmp_path, monkeypatch)
    env["push"]({"wl_xcon/other.py": _with_other(env, monkeypatch)})
    first = env["push"]({}, moves={"tests/test_mod.py": "tests/test_other.py"})
    monkeypatch.setattr(gate, "EXEMPT", {"__init__": "x"})
    monkeypatch.setattr(gate.subprocess, "run", _git_through(_no_subprocess))
    monkeypatch.setattr(sys, "argv", ["mutation_gate.py", "--changed-only", "--base", first + "~1",
                                      "--reuse-map", str(env["map"]), "--dry-run"])

    assert gate.main() == 0

    out = capsys.readouterr().out
    assert "mod: the whole module, 4 function(s) -- tests/test_mod.py moved" in out, out
    assert "other: the whole module, 1 function(s) -- tests/test_other.py moved" in out, out


def test_a_test_file_whose_old_side_does_not_parse_takes_the_whole_module(tmp_path, monkeypatch):
    """`touched_tests` says `None` for a side that does not parse; the map check after it
    must not parse that side again and raise."""
    env = _push_repo(tmp_path, monkeypatch)
    broken = env["push"]({"tests/test_mod.py": "def test_a(:\n"})
    env["push"]({"tests/test_mod.py": "def test_a():\n    pass\n"})

    plan, why = _narrowed(env, base=broken)

    assert plan == {"mod": None}, why
    assert "changed outside any test it could name" in why[0], why
