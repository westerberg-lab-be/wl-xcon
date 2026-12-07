"""Which modules a change needs mutated -- and the guard against one escaping.

The gate got cheaper by running less, so what matters is what it still runs. These
test the selection, and above all `undeclared()`: the workflow's hand-maintained
module list had silently omitted three modules, one of them the **welfare-critical**
one, while `docs/CHECKPOINT.md` described "a mutation gate over every module".
"""

from __future__ import annotations

import argparse
import ast
import functools
import importlib.util
import os
import random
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

#: The real selection, sharded, is what the nightly matrix actually runs -- these
#: tests use it rather than a synthetic list so "every function lands in one shard"
#: means the functions a sweep would really mutate.
_MODULES = sorted(gate.RETURNS)

#: Every count CI or a person could plausibly ask for -- a push runs 12, the nightly
#: 24 from 2026-10-22 and 36 since 2026-11-09 -- then one past the work itself (the
#: package held 566 functions on 2026-09-30, 964 on 2026-10-22, 1474 on 2026-11-08).
_COUNTS = [*range(1, 13), 24, 36, 100, 1000]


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
# --by-time (XC-500, 2026-12-02): the nightly's chunks hold near-equal measured time,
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


@pytest.mark.parametrize("n", [12, 36, 100])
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
        k for k in range(1, 37)
        if 0 < sum(len(names) for _, names in gate.shard_plan(
            _MODULES, k, 36, _functions(), _weights()
        )) < _MAP_FROM
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["mutation_gate.py", "--all", "--shard", f"{small}/36", "--by-time", "--dry-run"],
    )
    assert gate.main() == 0
    out = capsys.readouterr().out
    assert "(cut by time)" in out and "map: would build for" in out
    assert "map-runs of mutants" in out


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
# --changed-only: pushes and PRs never escalate on GLOBAL; the nightly covers it
# ---------------------------------------------------------------------------


def test_changed_only_does_not_escalate_on_a_global_change_and_says_so():
    modules, why = gate.select(["pyproject.toml"], changed_only=True)
    assert modules == [], "a GLOBAL path must not blow up a push's sweep"
    assert "does not escalate" in why
    assert "nightly" in why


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
    that escalating would have selected everything and that the nightly covers it."""
    modules, why = gate.select(["tasks/visual_search.py"], changed_only=True)
    assert modules == [], "tasks/ must not blow up a push's sweep under --changed-only"
    assert "does not escalate" in why
    assert "nightly" in why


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
    assert "nightly" in why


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
        assert "nightly" in why


# ---------------------------------------------------------------------------
# --shard combined with --changed-only
# ---------------------------------------------------------------------------


def test_shard_combined_with_changed_only_slices_only_the_smaller_selection():
    """The chosen behaviour, and why: `--shard` stays literal -- it always
    partitions the functions of whatever modules were already selected, never
    re-expanding them back to the full `RETURNS` set. The push job pairs
    `--changed-only` with `--shard` (XC-141), so a merge push's selection is cut
    across twelve machines by function, as the nightly's is across thirty-six
    (twelve until 2026-10-22, twenty-four until 2026-11-09)."""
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


@pytest.mark.parametrize(
    ("n", "by_time"), [(12, False), (36, True), (36, False)], ids=["push", "nightly", "by-count-36"]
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
    count and thirty-six the nightly's since 2026-11-09 (twenty-four from
    2026-10-22); `test_each_mutation_job_runs_...` holds the workflow to both. The
    nightly cuts by time (`--by-time`), so every one of its shards builds its map."""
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
    if by_time:
        assert any(0 < size < _MAP_FROM for size in sizes), "no small shard to prove the map"
    restored_calls = sum(command == [*_MUTATE, "--restored"] for command in calls)
    assert restored_calls == len(maps)
    unmapped_module_calls = sum(
        "--build-map" not in command and "--restored" not in command and "--map" not in command
        for command in calls
    )
    assert len(suites) == restored_calls + 2 * unmapped_module_calls


# ---------------------------------------------------------------------------
# The workflow's two matrices (PI, 2026-10-22, "Both": the nightly 24 shards, a
# push still 12; 2026-11-09, "36 jobs, re-run first": the nightly 36). A matrix and its own `--shard K/N` are written apart, so they
# can disagree, and the cheap way is silent: twelve jobs of `K/24` sweep half the
# functions in a run that reads green.
# ---------------------------------------------------------------------------

_WORKFLOW = gate.ROOT / ".github" / "workflows" / "ci.yml"
_SHARD = "${{ matrix.shard }}"


def _gate_shards(job: str) -> list[tuple[int, int]]:
    """`job`'s matrix as the `(K, N)` each of its entries hands the gate, read the
    way a runner would: the YAML parsed, `${{ matrix.shard }}` replaced by the
    entry, the command split by `shlex`, and its `--shard` parsed by the gate's own
    `parse_shard`. The step's name, which is what a log shows, must say the same."""
    import yaml  # the `contract` extra, which every CI job installs

    spec = yaml.safe_load(_WORKFLOW.read_text())["jobs"][job]
    steps = [step for step in spec["steps"] if "tools/mutation_gate.py" in step.get("run", "")]
    assert len(steps) == 1, steps
    (command,) = [
        line for line in steps[0]["run"].splitlines() if "tools/mutation_gate.py" in line
    ]
    shards = []
    for k in spec["strategy"]["matrix"]["shard"]:
        argv = shlex.split(command.replace(_SHARD, str(k)))
        k_n = gate.parse_shard(argv[argv.index("--shard") + 1])
        assert f"{_SHARD}/{k_n[1]})" in steps[0]["name"], steps[0]["name"]
        shards.append(k_n)
    return shards


@pytest.mark.parametrize(
    ("job", "n"), [("mutation", 12), ("mutation-full", 36)], ids=["push", "nightly"]
)
def test_each_mutation_job_runs_every_shard_of_its_own_count_once(job, n):
    """Each K from 1 to N once, every job of a matrix naming the same N, and that N
    the PI's: 36 for the nightly, whose twelve outgrew GitHub's 360-minute job
    limit (2, 8 and 7 of 12 shards cancelled on 2026-10-20, 21 and 22) and whose
    twenty-four did too (4 of 24 on the pop-out build's sweep, run 42527410991;
    the PI, 2026-11-09: "36 jobs, re-run first"), and 12 for a push ("Push runs
    stay at 12")."""
    assert _gate_shards(job) == [(k, n) for k in range(1, n + 1)]


@pytest.mark.parametrize(("job", "by_time"), [("mutation", False), ("mutation-full", True)])
def test_the_nightly_cuts_by_time_and_a_push_by_count(job, by_time):
    """`--by-time` on the nightly alone, whose shard 4 outgrew six hours by count; a
    push's twelve jobs keep the count cut, unchanged."""
    import yaml

    spec = yaml.safe_load(_WORKFLOW.read_text())["jobs"][job]
    (step,) = [step for step in spec["steps"] if "tools/mutation_gate.py" in step.get("run", "")]
    (command,) = [line for line in step["run"].splitlines() if "tools/mutation_gate.py" in line]
    assert ("--by-time" in shlex.split(command.replace(_SHARD, "1"))) is by_time


#: A job's time, in the model every completed job of sweep 47513514864 fit to within 1.3%
#: (the weights' README): `_JOB_FIXED_S` plus (`_JOB_PER_MAP`, its map and its restored
#: suite, plus its mutants' map-runs) times its map's seconds. `_SLOWEST_MAP_S` is the
#: slowest map of any sweep read, that sweep's shard 3; 2453 s was the slowest before it.
_JOB_FIXED_S = 150
_JOB_PER_MAP = 1.53
_SLOWEST_MAP_S = 2813
#: GitHub cancels a job at six hours; the cut is held two under it, for a slower runner
#: and for weights a newer tree has outgrown (sweep 47513514864's shard 15 was cut at a
#: predicted 3.7 h on such a runner, and needed about 10).
_LONGEST_SHARD_S = 4 * 3600


def test_the_nightlys_heaviest_shard_is_predicted_under_four_hours_on_the_slowest_runner():
    """The committed cut -- the workflow's own shard count, the committed weights and
    estimates -- puts no shard near GitHub's six hours on the slowest runner seen. A shard
    count lowered, or weights retaken that leave 36 shards too few, fails here before a
    nightly runs six hours to say so."""
    (n,) = {n for _, n in _gate_shards("mutation-full")}
    each = dict(zip(_targets(), gate.target_weights(_targets(), _weights())))
    heaviest = max(
        sum(each[target] for target in _functions_of(
            gate.shard_plan(_MODULES, k, n, _functions(), _weights())
        ))
        for k in range(1, n + 1)
    )
    predicted = _JOB_FIXED_S + (_JOB_PER_MAP + heaviest) * _SLOWEST_MAP_S
    assert predicted < _LONGEST_SHARD_S, (n, round(heaviest, 2), round(predicted / 3600, 2))


# ---------------------------------------------------------------------------
# The CI-time build's wiring (the PI, 2026-11-21: a cap on mutation jobs at once,
# and a night on which nothing changed skipped; Q3, "All three unchanged"). Each
# piece is a line of YAML that nothing else reads, so a dropped `if` or `needs`
# would be silent: a skip on a dispatch, a pass saved before every shard ran.
# ---------------------------------------------------------------------------

#: wl-preproc by its new name (wl-xpreproc since 2026-12-06): GitHub redirects the old URL, but
#: the workflow names the repository it means.
_NEIGHBORS = {"preproc": "westerberg-lab-be/wl-xpreproc", "xtasks": "westerberg-lab-be/wl-xtasks"}
_KEY = ".mutation-full-passed"


def _jobs() -> dict:
    import yaml  # the `contract` extra, which every CI job installs

    return yaml.safe_load(_WORKFLOW.read_text())["jobs"]


def _workflow() -> dict:
    import yaml

    return yaml.safe_load(_WORKFLOW.read_text())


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


def test_the_mutation_jobs_are_capped_at_8_nightly_and_4_a_push():
    """The PI's cap (2026-11-21): the check "is holding up other repos on
    occasion". Kept at 8 on 2026-12-06 (20 jobs in progress org-wide, 19 of them
    ours; the aim is less usage, never a higher cap). The sweep's 36 jobs run 8 at
    a time, a push's 12 run 4."""
    jobs = _jobs()
    assert jobs["mutation-full"]["strategy"]["max-parallel"] == 8
    assert jobs["mutation"]["strategy"]["max-parallel"] == 4


def test_every_nightly_shard_checks_out_the_neighbors_nightly_plan_pinned():
    """With 8 at a time the last wave starts hours after the first, so each shard
    reading the neighbors' heads for itself would sweep different trees in one
    run, and the skip's key would name SHAs some shards never saw."""
    jobs = _jobs()
    plan = jobs["nightly-plan"]
    pins = _step(plan, id="pins")
    # wl-xpreproc's main is read by `pins`; wl-xtasks by the `xtasks` step every job
    # that checks it out runs (its branch named like ours, else its main;
    # `tests/test_ci.py`), whose one SHA `pins` takes and every shard checks out.
    assert (
        "git ls-remote https://github.com/westerberg-lab-be/wl-xpreproc.git refs/heads/main"
        in pins["run"]
    )
    assert "wl-xtasks.git" not in pins["run"]
    assert pins["env"]["XTASKS"] == "${{ steps.xtasks.outputs.sha }}"
    steps = plan["steps"]
    assert steps.index(_step(plan, id="xtasks")) < steps.index(pins)
    for name in _NEIGHBORS:
        assert plan["outputs"][name] == f"${{{{ steps.pins.outputs.{name} }}}}"
    (key_line,) = [line for line in pins["run"].splitlines() if "key=" in line]
    assert "mutation-full-passed-${{ steps.tree.outputs.tree }}-" in key_line
    assert "$preproc" in key_line and "$xtasks" in key_line
    assert plan["outputs"]["key"] == "${{ steps.pins.outputs.key }}"

    full = jobs["mutation-full"]
    assert "nightly-plan" in _needs(full)
    for name, repository in _NEIGHBORS.items():
        checkout = _step(full, repository=repository)
        assert checkout["with"]["ref"] == f"${{{{ needs.nightly-plan.outputs.{name} }}}}"


def _run_pins(tmp_path, heads: dict[str, str]) -> tuple[subprocess.CompletedProcess, str]:
    """The `pins` step's script, run by bash as a runner would (`bash -e`), with
    `${{ steps.tree.outputs.tree }}` filled in, `heads["xtasks"]` (if any) as the
    SHA the `xtasks` step resolved, in its `XTASKS` env, and a stand-in `git`
    that answers `ls-remote` for wl-xpreproc's main with `heads["preproc"]` (if
    any), and nothing for any other URL."""
    step = _step(_jobs()["nightly-plan"], id="pins")
    assert step["env"] == {"XTASKS": "${{ steps.xtasks.outputs.sha }}"}, step["env"]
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
           "GITHUB_OUTPUT": str(output), "XTASKS": heads.get("xtasks", "")}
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


def test_a_quiet_night_is_looked_up_on_a_schedule_only_and_fails_closed():
    """Looked up on `schedule` alone, so a hand dispatch always sweeps; and an
    error in the lookup is not a failed plan (`continue-on-error`) but an empty
    `hit`, which is not `'true'`, so the sweep runs. The key is the tree of the
    checked-out commit, not its SHA (2026-12-06), so a merge equal to a swept
    branch tip counts."""
    jobs = _jobs()
    plan = jobs["nightly-plan"]
    assert "github.event_name == 'schedule'" in plan["if"]
    assert "github.event_name == 'workflow_dispatch'" in plan["if"]
    assert plan["permissions"] == {"actions": "read", "contents": "read"}
    tree = _step(plan, id="tree")
    assert "git rev-parse 'HEAD^{tree}'" in tree["run"]
    passed = _step(plan, id="passed")
    assert passed["continue-on-error"] is True
    assert passed["if"] == "github.event_name == 'schedule'"
    assert passed["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert "tools/sweep_passed.py" in passed["run"]
    assert "steps.tree.outputs.tree" in passed["run"]
    assert plan["outputs"]["hit"] == "${{ steps.passed.outputs.hit }}"

    full = jobs["mutation-full"]
    assert "needs.nightly-plan.outputs.hit != 'true'" in full["if"]
    assert "github.event_name == 'schedule'" in full["if"]
    assert "github.event_name == 'workflow_dispatch'" in full["if"]


def test_the_pass_is_named_only_after_every_shard_of_a_scheduled_or_dispatched_sweep():
    """A name for a partial sweep would skip the next night on a tree nobody fully
    checked. The job needs every shard (`mutation-full`'s result), runs for a
    dispatch as well as a night (a branch's pre-merge sweep is what the nightly
    after its merge finds), and is named by the key the lookup searches for."""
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
    push out of a dispatch's group, and false keeps the next nightly from killing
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


# --- One Python on a branch's pushes (the PI, 2026-12-06: less CI usage) ------------------------------


def _test_matrix_pythons(event: str, ref: str) -> list[str]:
    """The `test` job's Python versions for one event and ref: the matrix's `fromJSON`
    expression evaluated with the two contexts it reads. `&&` and `||` return an
    operand, as Python's `and` and `or` do, so the translation keeps its meaning."""
    import json

    expr = _jobs()["test"]["strategy"]["matrix"]["python"]
    assert isinstance(expr, str), expr
    prefix, suffix = "${{ fromJSON(", ") }}"
    assert expr.startswith(prefix) and expr.endswith(suffix), expr
    inner = expr[len(prefix):-len(suffix)]
    tree = ast.parse(
        inner.replace("&&", " and ").replace("||", " or ")
        .replace("github.event_name", repr(event)).replace("github.ref", repr(ref)),
        mode="eval",
    )
    names = [n for n in ast.walk(tree) if isinstance(n, (ast.Name, ast.Call, ast.Attribute))]
    assert not names, ast.dump(tree)  # only literals, comparisons and and/or are left
    return json.loads(eval(compile(tree, "<matrix>", "eval"), {"__builtins__": {}}))


def test_a_branch_push_tests_the_middle_python_and_everything_else_all_three():
    """A push to a branch other than `main` runs the middle Python alone; `main`'s
    pushes, the nightly, a dispatch and a pull request run all three ends of the
    supported range (the matrix's comment says why 3.13 is kept)."""
    every = ["3.11", "3.12", "3.13"]
    assert _test_matrix_pythons("push", "refs/heads/ci-queue") == ["3.12"]
    assert _test_matrix_pythons("push", "refs/heads/main") == every
    for event, ref in (("schedule", "refs/heads/main"), ("workflow_dispatch", "refs/heads/ci-queue"),
                       ("pull_request", "refs/pull/7/merge")):
        assert _test_matrix_pythons(event, ref) == every, event
