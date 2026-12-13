"""The mutation harness's own tests -- specifically, that its new escape hatch is narrow.

`tools/mutate.py` is the gate every other gate is checked by, and it has been wrong
four times, always the same way: quietly examining nothing and reporting success
(trap 7). `_already_inert` is a fifth change of exactly the dangerous shape -- a
category of result that does *not* fail the build -- so the point of this file is not
that it works on the case it was written for, but that it **refuses everything else**.

The detector is unit-tested rather than driven end to end because `mutate` runs the
whole pytest suite, and a test that invoked it from inside pytest would be running
this suite inside itself.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "wlx_mutate", Path(__file__).resolve().parents[1] / "tools" / "mutate.py"
)
mutate_tool = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mutate_tool)
_already_inert = mutate_tool._already_inert
#: Taken before any test replaces it, for `_wrap_suite`, whose `ROOT` is a toy.
_CLEAR_PYCACHE = mutate_tool._clear_pycache


# ---------------------------------------------------------------------------
# What it must accept: bodies no mutation can reach
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "        return None",
        '        """A docstring and nothing else."""',
        "        ...",
        "        pass",
        '        """Docstring, then the same return."""\n        return None',
    ],
    ids=["return-none", "docstring-only", "ellipsis", "pass", "docstring-and-return"],
)
def test_a_body_that_already_returns_immediately_is_inert(body):
    source = f"class W:\n    def display(self, visible, frame) -> None:\n{body}\n"
    assert _already_inert(source, "display", "None")


def test_the_returned_value_has_to_match_not_merely_be_a_return():
    """`return []` under `--returns []` is inert; the same body under `--returns None`
    is a real mutation, because the function stops returning a list."""
    source = "def check(trial):\n        return []\n"
    assert _already_inert(source, "check", "[]")
    assert not _already_inert(source, "check", "None")


# ---------------------------------------------------------------------------
# What it must refuse -- the half that keeps the gate a gate
# ---------------------------------------------------------------------------


def test_a_real_body_is_never_inert():
    source = "def signal(self, frame):\n        return self.tracker.state(frame)\n"
    assert not _already_inert(source, "signal", "None")


def test_a_body_that_returns_late_is_not_inert():
    """Only the FIRST statement matters: a function that does work and then returns
    None is fully neutered by an early return, and that is a real mutation."""
    source = (
        "def display(self, visible, frame) -> None:\n"
        "        self.tracker.accept(self.source.poll(frame))\n"
        "        return None\n"
    )
    assert not _already_inert(source, "display", "None")


def test_one_real_definition_among_inert_ones_makes_the_whole_name_mutable():
    """All definitions of a name are neutered together, so the answer has to be about
    all of them. This is the case that would hide a genuine survivor: two worlds with
    no-op displays and a third that actually does something."""
    source = (
        "class Quiet:\n"
        "    def display(self, visible, frame) -> None:\n"
        "        return None\n"
        "class Scripted:\n"
        "    def display(self, visible, frame) -> None:\n"
        "        return None\n"
        "class Tracked:\n"
        "    def display(self, visible, frame) -> None:\n"
        "        self.tracker.accept(self.source.poll(frame))\n"
    )
    assert not _already_inert(source, "display", "None")


def test_a_name_that_is_not_there_is_not_inert():
    """`found` guards the vacuous case. Without it an empty match would report inert,
    which is the harness's recurring failure exactly: examining nothing, reporting
    that all is well."""
    assert not _already_inert("def other():\n        return None\n", "display", "None")
    assert not _already_inert("", "display", "None")


def test_unparseable_source_is_not_inert():
    assert not _already_inert("def broken(:\n", "broken", "None")


# ---------------------------------------------------------------------------
# The functions this was actually written for
# ---------------------------------------------------------------------------


def test_the_real_no_op_displays_are_inert_and_the_real_one_is_not():
    """Against the shipped source rather than a fixture, so this fails if `run.py`'s
    worlds grow a body -- at which point the exemption must stop applying to them."""
    run_py = (Path(__file__).resolve().parents[1] / "wl_xcon" / "run.py").read_text()
    gaze_py = (Path(__file__).resolve().parents[1] / "wl_xcon" / "gaze.py").read_text()

    assert _already_inert(run_py, "display", "None"), "Quiet/Scripted display are no-ops"
    assert not _already_inert(gaze_py, "display", "None"), "Tracked.display polls gaze"


# ---------------------------------------------------------------------------
# The sixth failure: a mutation that does not parse reports itself as caught
# ---------------------------------------------------------------------------


def _neutered(source: str, function: str, returns: str = "None") -> str:
    """The shipped mutation applied to `source`, without running any suite.

    This calls `_neuter_source` rather than reimplementing it. It used to hold its
    own copy of the substitution, which is a test that can agree with itself while
    disagreeing with the tool -- and the tool is the thing under test."""
    mutated, why = mutate_tool._neuter_source(source, function, returns)
    assert mutated is not None, why
    return mutated


def test_a_one_line_body_is_left_alone_rather_than_made_unparseable():
    """`def f(self) -> None: ...` puts the body on the signature's own line, so
    inserting a statement after it produces a `SyntaxError`. The suite then reports
    **collection errors**, `mutate` reads any non-zero exit as the mutation being
    caught, and a function nothing covers is reported as covered.

    That is the sixth time this harness has been wrong and the second that broke
    toward a false *clean* by way of an invalid mutation rather than an unexamined
    one. It mattered here because the name in question was `deliver` -- the
    welfare-critical path from a task to the pump."""
    source = (
        "class Pump:\n"
        "    def deliver(self, ml: float) -> None: ...\n"
        "\n"
        "class Real:\n"
        "    def deliver(self, ml: float) -> None:\n"
        "        self.log.append(ml)\n"
    )

    mutated = _neutered(source, "deliver")

    ast.parse(mutated)  # the whole point: it still parses
    assert "return None" in mutated, "the real implementation is still neutered"
    assert mutated.count("return None") == 1, "and only that one"


def test_a_trailing_comment_still_does_not_defeat_the_match():
    """The fix must not undo trap 7's: `def __repr__(self) -> str:  # pragma: no cover`
    is what aborted a whole sweep, and a comment is not a body."""
    source = (
        "class W:\n"
        "    def __repr__(self) -> str:  # pragma: no cover\n"
        '        return "W()"\n'
    )

    mutated = _neutered(source, "__repr__")

    ast.parse(mutated)
    assert "return None" in mutated


def test_the_shipped_one_line_stubs_are_the_ones_this_protects():
    """Against the real source, so this fails the day another one appears somewhere
    the exemption has not been thought about."""
    root = Path(__file__).resolve().parents[1] / "wl_xcon"
    for module, name in (("run.py", "happened"), ("welfare.py", "deliver")):
        source = (root / module).read_text()
        assert f"-> None: ...\n" in source or "-> bool: ...\n" in source
        ast.parse(_neutered(source, name))


# ---------------------------------------------------------------------------
# The seventh failure: a signature the pattern could not reach at all
# ---------------------------------------------------------------------------


def _first_statement(source: str, function: str) -> str:
    """`function`'s first real statement, docstring skipped -- which is where a
    mutation has to land. Parsing rather than grepping is the point: a mutation
    inserted into the *signature* is a `SyntaxError`, and that is the shape that
    reported itself as caught for as long as the tool used a regex."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name != function:
            continue
        body = node.body
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            body = body[1:]
        return ast.unparse(body[0]) if body else ""
    raise AssertionError(f"no definition of {function}")


def test_a_default_argument_containing_parens_does_not_hide_the_function():
    """`params: Params = Params()` closes a paren inside the parameter list, so
    `\\([^)]*\\)` ends the signature early and the match fails. This is
    `saccade.detect`, and the gate reported it `SKIPPED  could not find detect`."""
    source = (
        "def detect(\n"
        "    gaze_deg: list[tuple[float, float] | None],\n"
        "    at: list[float],\n"
        "    params: Params = Params(),\n"
        ") -> list[Saccade]:\n"
        '    """Every saccade in a trace."""\n'
        "    return _scan(gaze_deg, at, params)\n"
    )

    mutated = _neutered(source, "detect")

    ast.parse(mutated)
    assert _first_statement(mutated, "detect") == "return None"


def test_a_parenthesised_default_before_an_annotated_one_lands_in_the_body():
    """`calibration.recenter`, and the worse half of the same bug. After the stray
    `)` the scan for a colon finds the one in `why: str`, so the old pattern matched
    **part of the signature** and inserted a statement into the parameter list. The
    suite then reports collection errors and `mutate` reads any non-zero exit as
    caught -- so this function has never once been mutated, and the nightly on `main`
    still prints `caught recenter  2 errors in 0.82s`."""
    source = (
        "class MappingLog:\n"
        "    def recenter(\n"
        "        self,\n"
        "        at: float,\n"
        "        left: tuple[float, float] = (0.0, 0.0),\n"
        '        why: str = "recentered",\n'
        "    ) -> Mapping:\n"
        '        """A single-point offset on the existing map."""\n'
        "        return self._install(at, left, why)\n"
    )

    mutated = _neutered(source, "recenter")

    ast.parse(mutated)
    assert _first_statement(mutated, "recenter") == "return None"


def test_the_shipped_signatures_the_gate_could_not_reach():
    """Against the real modules and with the gate's own `--returns` values, so this
    fails the day either signature moves back out of reach. These two are the whole
    of `MUTATION GATE FAILED: calibration, saccade` (run 34769913502)."""
    root = Path(__file__).resolve().parents[1] / "wl_xcon"
    for module, name, returns in (
        ("calibration.py", "recenter", "[]"),
        ("saccade.py", "detect", "None"),
    ):
        mutated = _neutered((root / module).read_text(), name, returns)
        ast.parse(mutated)
        assert _first_statement(mutated, name) == f"return {returns}", module


def test_a_name_defined_more_than_once_is_mutated_once():
    """Every definition of a name is neutered together, so a name listed twice runs
    an identical sweep twice -- and a sweep is a full suite run. `run.py` alone
    repeats six names."""
    source = (
        "class Quiet:\n"
        "    def satisfied(self, window): ...\n"
        "class Scripted:\n"
        "    def satisfied(self, window): ...\n"
        "def free(window):\n"
        "    return True\n"
    )

    assert mutate_tool._function_names(source) == ["satisfied", "free"]


# ---------------------------------------------------------------------------
# Naming what failed: the 2026-09-25 nightly (run 36115579357) went red because
# the *unmutated* suite reported `1 failed, 673 passed` on 7 of 41 runs, and
# nothing in the log said which test -- `_run_suite` kept pytest's last line and
# threw the rest away. The same flake landing during a mutant run turns a real
# survivor into `caught`, and nothing said that either.
# ---------------------------------------------------------------------------


def test_a_suite_run_names_every_failure_and_error(tmp_path, monkeypatch):
    """`_run_suite` itself, against real pytest rather than a transcript of it -- a
    parser proven against output we wrote down is a proof about our transcript. The
    first version of this test ran pytest with `SUITE_ARGV` directly, and neutering
    `_run_suite` left the whole suite green: the argv and the parser were each
    tested and the function joining them was not. A failing test, an erroring
    fixture, and a passing test that prints a line shaped like a failure."""
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    (tmp_path / "test_sample.py").write_text(
        "import pytest\n"
        "@pytest.fixture\n"
        "def broken():\n"
        "    raise RuntimeError('fixture broke')\n"
        "def test_passes():\n"
        "    print('FAILED test_sample.py::test_passes - printed, not a failure')\n"
        "def test_fails():\n"
        "    assert 1 == 2\n"
        "def test_errors(broken):\n"
        "    pass\n"
    )

    run = mutate_tool._run_suite(tmp_path)
    passed, summary, failures = run.passed, run.summary, run.failures

    assert passed is False
    assert summary.startswith("1 failed, 1 passed, 1 error in "), summary
    assert [line.split(" - ")[0] for line in failures] == [
        "FAILED test_sample.py::test_fails",
        "ERROR test_sample.py::test_errors",
    ], failures
    assert "assert 1 == 2" in failures[0]
    assert "fixture broke" in failures[1]
    # What a real sweep computes from its baseline: the mutants' limit from
    # `seconds`, and the refusal of a blind baseline and each `of N tests` from
    # `started`. Each read wrong would pass every stubbed test (XC-275's review).
    assert run.timed_out is False, run
    assert run.seconds > 0, run
    assert run.started == run.finished == 3, run


def test_a_failure_line_printed_by_a_test_is_not_mistaken_for_one():
    """Only the short summary is read. A test's captured output is echoed in its
    failure section, so a line there that merely looks like a failure must not be
    counted as one."""
    stdout = (
        "F.\n"
        "=================================== FAILURES ===================================\n"
        "__________________________________ test_real ___________________________________\n"
        "----------------------------- Captured stdout call -----------------------------\n"
        "FAILED tests/test_decoy.py::test_decoy - not a real failure\n"
        "=========================== short test summary info ============================\n"
        "FAILED tests/test_a.py::test_real - assert False\n"
        "1 failed, 1 passed in 0.02s\n"
    )

    assert mutate_tool._failures(stdout) == [
        "FAILED tests/test_a.py::test_real - assert False"
    ]


def test_a_red_baseline_names_what_failed(monkeypatch):
    """The exact line that ended the 09-25 sweep, now with the test and its message."""
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    monkeypatch.setattr(
        mutate_tool,
        "_run_suite",
        lambda **_: mutate_tool.SuiteRun(
            False,
            "1 failed, 673 passed in 16.20s",
            ["FAILED tests/test_x.py::test_flaky - AssertionError: never drained"],
        ),
    )
    monkeypatch.setattr("sys.argv", ["mutate.py", "wl_xcon/check.py", "check"])

    with pytest.raises(SystemExit) as raised:
        mutate_tool.main()

    message = str(raised.value)
    assert message.startswith("suite is not green to begin with: 1 failed, 673 passed")
    assert "FAILED tests/test_x.py::test_flaky - AssertionError: never drained" in message


def test_a_red_restore_names_what_failed(monkeypatch, capsys):
    """Five of the seven red suites on 09-25 were restores, not baselines."""
    runs = iter(
        [
            mutate_tool.SuiteRun(True, "674 passed in 16.05s", [], started=674),
            mutate_tool.SuiteRun(
                False,
                "1 failed, 673 passed in 16.26s",
                ["FAILED tests/test_x.py::test_flaky - AssertionError: never drained"],
            ),
        ]
    )
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    monkeypatch.setattr(mutate_tool, "_run_suite", lambda **_: next(runs))
    monkeypatch.setattr(
        mutate_tool, "mutate", lambda path, name, returns, **_: (True, "3 failed, 671 passed")
    )
    monkeypatch.setattr("sys.argv", ["mutate.py", "wl_xcon/check.py", "check"])

    assert mutate_tool.main() == 1

    out = capsys.readouterr().out
    restored = out[out.index("restored:"):]
    assert "FAILED tests/test_x.py::test_flaky - AssertionError: never drained" in restored


def test_a_caught_mutant_says_which_tests_caught_it(monkeypatch, tmp_path):
    """Through `mutate` itself, on a scratch file, with the sentinel and the cache
    sweep pointed away from the real tree. On 09-25 the flake added exactly one
    failure to 24 mutant runs; a mutant nothing really covers would have read
    `1 failed` and been reported caught. Naming the test is what makes that visible."""
    target = tmp_path / "module.py"
    target.write_text("def covered():\n    return [1]\n")
    monkeypatch.setattr(mutate_tool, "SENTINEL", tmp_path / "sentinel.json")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    monkeypatch.setattr(
        mutate_tool,
        "_run_suite",
        lambda **_: mutate_tool.SuiteRun(
            False,
            "2 failed, 672 passed in 16.1s",
            [
                "FAILED tests/test_a.py::test_one - assert [] == [1]",
                "FAILED tests/test_b.py::test_two - AssertionError",
            ],
        ),
    )

    caught, summary = mutate_tool.mutate(target, "covered", "[]")

    assert caught is True
    assert summary == (
        "2 failed, 672 passed in 16.1s  <- tests/test_a.py::test_one, tests/test_b.py::test_two"
    )
    assert target.read_text() == "def covered():\n    return [1]\n"


def test_the_welfare_manifest_reads_the_sentinel_mutate_writes(monkeypatch, tmp_path):
    """The welfare manifest's test judges the file `mutate` holds as the original its sentinel
    saved (`tools/welfare_diff.py`'s `as_reviewed`), so a neutered welfare function is judged by
    the tests of what it does rather than caught by its hash. That rests on the sentinel's format,
    which only this file can see change: `mutate` is driven on a scratch file, and the stub suite
    reads the sentinel exactly as the manifest's test does, mid-run. A key renamed in either file
    and the stub sees the mutation instead of the original."""
    spec = importlib.util.spec_from_file_location(
        "wlx_welfare_diff_for_mutate", Path(__file__).resolve().parents[1] / "tools" / "welfare_diff.py"
    )
    welfare_diff = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(welfare_diff)
    original = "def covered():\n    return [1]\n"
    target = tmp_path / "module.py"
    target.write_text(original)
    monkeypatch.setattr(mutate_tool, "SENTINEL", tmp_path / "sentinel.json")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    seen = []

    def suite(**_):
        held = target.read_text()
        seen.append((held, welfare_diff.as_reviewed(target, held, mutate_tool.SENTINEL, True)))
        return mutate_tool.SuiteRun(True, "3 passed in 0.1s", [])

    monkeypatch.setattr(mutate_tool, "_run_suite", suite)

    caught, summary = mutate_tool.mutate(target, "covered", "[]")

    assert (caught, summary) == (False, "3 passed in 0.1s")
    [(held, judged)] = seen
    assert held != original, "the stub suite never saw the mutation"
    assert judged == original, "the sentinel mutate wrote is not one the welfare manifest reads"
    assert target.read_text() == original
    assert not mutate_tool.SENTINEL.exists()


def test_a_mutant_caught_by_many_tests_names_a_few_and_counts_the_rest():
    failures = [f"FAILED tests/test_a.py::test_{n} - assert False" for n in range(40)]

    assert mutate_tool._caught_by(failures) == (
        "  <- tests/test_a.py::test_0, tests/test_a.py::test_1, "
        "tests/test_a.py::test_2, +37 more"
    )


def test_a_verdict_line_caps_the_length_of_every_test_name_it_prints():
    """XC-331: `tests/test_signin.py` had a bytes parameter that pytest turned into a
    65,537-space test id; the timeout verdict named it twice, the 66 KB line made
    `gh run view --log` drop the rest of the shard's log, and the job read success."""
    huge = "tests/t.py::t[" + " " * 70000 + "]"
    run = mutate_tool.SuiteRun(
        False, "timed out", [f"FAILED {huge}"], timed_out=True, finished=3, running=huge,
        running_for=9.0,
    )

    verdict = mutate_tool._how_far(run, 10) + mutate_tool._caught_by(run.failures)

    assert len(verdict) < 1024
    assert "tests/t.py::t[" in verdict


def test_a_collection_error_is_named_by_its_file():
    """What the four `geometry` entries on 2026-09-20 were caught by: an import at
    module scope in an unrelated test file, not an assertion."""
    failures = ["ERROR tests/test_gaze.py - TypeError: unsupported operand type(s)"]

    assert mutate_tool._caught_by(failures) == "  <- tests/test_gaze.py"


def test_nothing_is_appended_when_nothing_failed():
    assert mutate_tool._caught_by([]) == ""


# ---------------------------------------------------------------------------
# --only: one module's functions split across CI machines (PI, 2026-09-30).
# `tools/mutation_gate.py --shard` hands each machine a contiguous run of
# functions, so a module can be cut between two machines and each calls
# `--all --only <its part>`. The danger is the harness's usual one -- a target
# quietly not run and read as covered -- so a name it cannot find is refused.
# ---------------------------------------------------------------------------

#: `second` is defined twice, as the worlds in `run.py` define `satisfied`.
_ONLY_SOURCE = (
    "def first():\n"
    "    return [1]\n"
    "class A:\n"
    "    def second(self):\n"
    "        return [2]\n"
    "class B:\n"
    "    def second(self):\n"
    "        return [3]\n"
    "def third():\n"
    "    return [4]\n"
)


def _stubbed_sweep(monkeypatch, tmp_path):
    """`main()` with every suite run and every mutant recorded and nothing run.

    Returns the module path and the call log. `_restore_any_interrupted_run` is
    logged too, so a test can tell that a refusal came before *anything* touched
    the tree, not merely before the baseline."""
    target = tmp_path / "module.py"
    target.write_text(_ONLY_SOURCE)
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        mutate_tool, "_restore_any_interrupted_run", lambda: calls.append(("heal",))
    )

    def suite(**_):
        calls.append(("suite",))
        return mutate_tool.SuiteRun(True, "5 passed in 0.01s", [], started=5)

    def mutant(path, name, returns, **_):
        calls.append(("mutate", name))
        return True, "1 failed, 4 passed in 0.01s"

    monkeypatch.setattr(mutate_tool, "_run_suite", suite)
    monkeypatch.setattr(mutate_tool, "mutate", mutant)
    return target, calls


def test_only_restricts_all_to_the_names_given_in_the_files_order(monkeypatch, tmp_path):
    """Given out of order, run in `_function_names`' order -- the order `--all`
    uses, so a function's line in a sharded log sits where a whole sweep puts it."""
    target, calls = _stubbed_sweep(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "sys.argv", ["mutate.py", "--all", "--only", "third,first", str(target)]
    )

    assert mutate_tool.main() == 0

    assert [c[1] for c in calls if c[0] == "mutate"] == ["first", "third"]


def test_only_still_runs_one_baseline_before_and_one_restored_suite_after(
    monkeypatch, tmp_path
):
    """A part of a module is still a sweep: green before it, green after it."""
    target, calls = _stubbed_sweep(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "sys.argv", ["mutate.py", "--all", "--only", "first,third", str(target)]
    )

    mutate_tool.main()

    assert calls == [
        ("heal",),
        ("suite",),
        ("mutate", "first"),
        ("mutate", "third"),
        ("suite",),
    ]


def test_only_a_name_defined_twice_is_one_target(monkeypatch, tmp_path):
    """Every definition of a name is neutered together, so `--only second` is one
    mutant covering both classes, exactly as `--all` runs it."""
    target, calls = _stubbed_sweep(monkeypatch, tmp_path)
    monkeypatch.setattr("sys.argv", ["mutate.py", "--all", "--only", "second", str(target)])

    assert mutate_tool.main() == 0

    assert [c[1] for c in calls if c[0] == "mutate"] == ["second"]


def test_only_refuses_a_name_that_is_not_there_before_any_suite_runs(
    monkeypatch, tmp_path
):
    """Skipping it would be the harness's recurring failure: a target not run, and
    a log that reads as though it had been. Refused by name, before the tree is
    touched at all."""
    target, calls = _stubbed_sweep(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "sys.argv", ["mutate.py", "--all", "--only", "first,renamed", str(target)]
    )

    with pytest.raises(SystemExit) as raised:
        mutate_tool.main()

    assert "renamed" in str(raised.value)
    assert calls == []


def test_only_without_all_is_refused(monkeypatch, tmp_path):
    """`--only` narrows `--all`'s list; beside a single named function it would be
    silently ignored, so it is refused instead."""
    target, calls = _stubbed_sweep(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "sys.argv", ["mutate.py", "--only", "third", str(target), "first"]
    )

    with pytest.raises(SystemExit) as raised:
        mutate_tool.main()

    assert "--all" in str(raised.value)
    assert calls == []


def test_only_naming_nothing_is_refused(monkeypatch, tmp_path):
    """`--only ""` would be a sweep of no functions that reports success."""
    target, calls = _stubbed_sweep(monkeypatch, tmp_path)
    monkeypatch.setattr("sys.argv", ["mutate.py", "--all", "--only", ",", str(target)])

    with pytest.raises(SystemExit) as raised:
        mutate_tool.main()

    assert "--only" in str(raised.value)
    assert calls == []


# ---------------------------------------------------------------------------
# A suite that runs past its limit (XC-275). Until 2026-10-10 a killed suite read
# `caught` with nothing named, whether or not a test had noticed the mutation:
# the harness threw away everything pytest had done before the kill. It now reads
# a progress file the suite writes as it goes (`tools/suite_progress/`), and a
# kill before any test failed is `TIMED OUT` -- not caught, and fatal.
#
# The toy suites below are killed at `_TOY_LIMIT` seconds; their sleeps are
# bounded, so a harness that failed to kill would make a test fail, never hang.
# Plugin autoloading is switched off in them so the child starts in a fraction of
# a second whatever the machine is doing.
# ---------------------------------------------------------------------------

_TOY_LIMIT = 3
_TOY_SLEEP = 20

_FAILS_THEN_SLEEPS = (
    "import time\n"
    "def test_passes():\n"
    "    pass\n"
    "def test_fails():\n"
    "    assert 1 == 2\n"
    "def test_sleeps():\n"
    f"    time.sleep({_TOY_SLEEP})\n"
)

_SLEEPS_FIRST = (
    "import time\n"
    "def test_passes():\n"
    "    pass\n"
    "def test_sleeps():\n"
    f"    time.sleep({_TOY_SLEEP})\n"
    "def test_fails_too_late():\n"
    "    assert 1 == 2\n"
)


def _toy_mutant(monkeypatch, tmp_path, suite_source, calls=None):
    """`mutate` end to end on a scratch module, its suite a toy one in `tmp_path`:
    the real `_run_suite`, the real plugin and the real progress reader, with only
    the directory pytest runs in moved off the repository. Each suite run's keyword
    arguments are appended to `calls`, when given."""
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_toy.py").write_text(suite_source)
    target = tmp_path / "module.py"
    target.write_text("def covered():\n    return [1]\n")
    monkeypatch.setattr(mutate_tool, "SENTINEL", tmp_path / "sentinel.json")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    real = mutate_tool._run_suite

    def run(**kwargs):
        if calls is not None:
            calls.append(kwargs)
        return real(suite, **kwargs)

    monkeypatch.setattr(mutate_tool, "_run_suite", run)
    return target


def test_a_suite_killed_after_a_test_failed_is_caught_naming_it_and_the_one_running(
    monkeypatch, tmp_path
):
    """A test noticed before the limit, so it is a catch -- and the line says which
    test noticed and which was still running when the suite was stopped. Under
    `--maxfail=3` (XC-313, 2026-10-22), which a single failure does not reach."""
    calls = []
    target = _toy_mutant(monkeypatch, tmp_path, _FAILS_THEN_SLEEPS, calls)

    caught, summary = mutate_tool.mutate(
        target, "covered", "[]", limit=_TOY_LIMIT, of=3
    )

    assert calls == [{"timeout": _TOY_LIMIT, "maxfail": 3}], calls
    assert caught is True, summary
    assert summary.startswith(f"timed out after {_TOY_LIMIT}s, 1 failed before it"), summary
    assert "2 of 3 tests done" in summary, summary
    assert "running test_toy.py::test_sleeps for " in summary, summary
    assert summary.endswith("<- test_toy.py::test_fails"), summary
    assert target.read_text() == "def covered():\n    return [1]\n"


def test_a_suite_killed_before_any_test_failed_is_timed_out_naming_the_one_running(
    monkeypatch, tmp_path
):
    """Nothing noticed before the limit. That is the harness noticing, not a test,
    and it is the verdict that used to read `caught`. Under `--maxfail=3` (XC-313,
    2026-10-22): a stop that comes only at a failure cannot rescue a suite that has
    none."""
    calls = []
    target = _toy_mutant(monkeypatch, tmp_path, _SLEEPS_FIRST, calls)

    caught, summary = mutate_tool.mutate(
        target, "covered", "[]", limit=_TOY_LIMIT, of=3
    )

    assert calls == [{"timeout": _TOY_LIMIT, "maxfail": 3}], calls
    assert caught is mutate_tool.TIMED_OUT, summary
    assert summary.startswith(f"timed out after {_TOY_LIMIT}s, no test failed"), summary
    assert "1 of 3 tests done" in summary, summary
    assert "running test_toy.py::test_sleeps for " in summary, summary
    assert "<-" not in summary, summary


def test_a_kill_between_tests_with_no_failure_is_still_timed_out(monkeypatch, tmp_path):
    """A kill can land between two tests -- in a module's teardown, or a session
    that will not exit -- so nothing is running. No test had failed, so it is not a
    catch, whatever was or was not running."""
    target = tmp_path / "module.py"
    target.write_text("def covered():\n    return [1]\n")
    monkeypatch.setattr(mutate_tool, "SENTINEL", tmp_path / "sentinel.json")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    monkeypatch.setattr(
        mutate_tool,
        "_run_suite",
        lambda **_: mutate_tool.SuiteRun(
            False, "timed out after 300s", [], timed_out=True, started=4, finished=4
        ),
    )

    caught, summary = mutate_tool.mutate(target, "covered", "[]", of=10)

    assert caught is mutate_tool.TIMED_OUT, summary
    assert summary == (
        "timed out after 300s, no test failed before it; no test running; 4 of 10 tests done"
    )


def test_a_progress_line_cut_short_by_the_kill_is_dropped_and_only_that_one():
    """The kill can land mid-write. Its last line is dropped; one that does not parse
    anywhere else is a broken plugin, and is not read around."""
    whole = (
        '{"event": "start", "nodeid": "t.py::a", "at": 100.0}\n'
        '{"event": "failed", "nodeid": "t.py::a", "when": "call"}\n'
        '{"event": "finished", "nodeid": "t.py::a"}\n'
        '{"event": "start", "nodeid": "t.py::b", "at": 101.0}\n'
    )

    seen = mutate_tool._read_progress(whole + '{"event": "fin', now=131.0)

    assert seen == mutate_tool.Progress(
        failures=["FAILED t.py::a"], started=2, finished=1, running="t.py::b", running_for=30.0,
        ran=("t.py::a", "t.py::b"),
    )
    with pytest.raises(json.JSONDecodeError):
        mutate_tool._read_progress('{"event": "fin\n' + whole, now=131.0)


def _sweep_one(monkeypatch, tmp_path, runs):
    """`main()` over one scratch function, with each suite run taken from `runs` and
    each call's keyword arguments recorded. `mutate` itself is real."""
    target = tmp_path / "module.py"
    target.write_text("def covered():\n    return [1]\n")
    monkeypatch.setattr(mutate_tool, "SENTINEL", tmp_path / "sentinel.json")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    calls = []
    queue = iter(runs)

    def suite(**kwargs):
        calls.append(kwargs)
        return next(queue)

    monkeypatch.setattr(mutate_tool, "_run_suite", suite)
    monkeypatch.setattr("sys.argv", ["mutate.py", str(target), "covered"])
    return calls


def test_a_mutant_timed_out_before_any_failure_fails_the_run_and_is_named_at_the_end(
    monkeypatch, tmp_path, capsys
):
    """Fatal, like a survivor: a mutant no test was seen to notice is not covered
    until one is. The footer says where to look -- the test that was running, for
    how long, and how far through the baseline's tests the suite had got."""
    _sweep_one(
        monkeypatch,
        tmp_path,
        [
            mutate_tool.SuiteRun(True, "10 passed in 100.0s", [], seconds=100.0, started=10),
            mutate_tool.SuiteRun(
                False,
                "timed out after 300s",
                [],
                timed_out=True,
                started=6,
                finished=5,
                running="tests/test_a.py::test_slow",
                running_for=280.4,
            ),
            mutate_tool.SuiteRun(True, "10 passed in 100.0s", [], seconds=100.0, started=10),
        ],
    )

    assert mutate_tool.main() == 1

    out = capsys.readouterr().out
    assert "  TIMED OUT covered" in out, out
    assert (
        "NOT SETTLED (timed out before any test failed): covered (timed out after "
        "300s, no test failed before it; running tests/test_a.py::test_slow for 280s; "
        "5 of 10 tests done)"
    ) in out, out


def test_a_mutant_timed_out_after_a_failure_does_not_fail_the_run(
    monkeypatch, tmp_path, capsys
):
    """The other side of the same line: a test failed before the kill, so the
    mutant is caught, the run is green, and nothing is left unsettled."""
    _sweep_one(
        monkeypatch,
        tmp_path,
        [
            mutate_tool.SuiteRun(True, "10 passed in 100.0s", [], seconds=100.0, started=10),
            mutate_tool.SuiteRun(
                False,
                "timed out after 300s",
                ["FAILED tests/test_a.py::test_one"],
                timed_out=True,
                started=6,
                finished=5,
                running="tests/test_a.py::test_slow",
                running_for=280.4,
            ),
            mutate_tool.SuiteRun(True, "10 passed in 100.0s", [], seconds=100.0, started=10),
        ],
    )

    assert mutate_tool.main() == 0

    out = capsys.readouterr().out
    assert "  caught    covered" in out, out
    assert "<- tests/test_a.py::test_one" in out, out
    assert "NOT SETTLED" not in out, out


def test_a_verdict_main_does_not_know_is_refused_not_read_as_caught(monkeypatch, tmp_path):
    """Every verdict but True and False is a truthy string. One `main` does not
    know must stop the sweep, never print `caught`."""
    _sweep_one(
        monkeypatch,
        tmp_path,
        [mutate_tool.SuiteRun(True, "10 passed", [], seconds=100.0, started=10)],
    )
    monkeypatch.setattr(
        mutate_tool, "mutate", lambda path, name, returns, **_: ("caught", "1 failed")
    )

    with pytest.raises(ValueError, match="'caught'"):
        mutate_tool.main()


@pytest.mark.parametrize(
    ("baseline_seconds", "limit"),
    [(200.0, 400), (100.0, 300)],
    ids=["twice-the-baseline", "never-under-300"],
)
def test_a_mutants_limit_is_twice_the_baseline_and_never_under_300s(
    monkeypatch, tmp_path, capsys, baseline_seconds, limit
):
    """A fixed 300 s was about eighteen times the suite when it was set and under
    twice it by October, so a machine running slow read "caught" for nothing. The
    unmutated runs get a cap of their own, generous because they cannot be caught."""
    unmutated = mutate_tool.SuiteRun(
        True, "10 passed", [], seconds=baseline_seconds, started=10
    )
    calls = _sweep_one(
        monkeypatch,
        tmp_path,
        [unmutated, mutate_tool.SuiteRun(False, "1 failed", []), unmutated],
    )

    assert mutate_tool.main() == 0

    assert [call["timeout"] for call in calls] == [
        mutate_tool.BASELINE_TIMEOUT_SECONDS,
        limit,
        mutate_tool.BASELINE_TIMEOUT_SECONDS,
    ]
    baseline_line = next(
        line for line in capsys.readouterr().out.splitlines() if line.startswith("baseline:")
    )
    assert f"mutants stopped after {limit}s" in baseline_line, baseline_line


def test_a_baseline_the_progress_plugin_recorded_nothing_of_refuses_the_sweep(
    monkeypatch, tmp_path
):
    """A green baseline with no progress means the plugin is not loading, and every
    timeout after it would be judged with nothing to judge it by -- read as `TIMED
    OUT` at best. Refused before any mutant runs, rather than discovered after."""
    calls = _sweep_one(
        monkeypatch, tmp_path, [mutate_tool.SuiteRun(True, "10 passed", [], seconds=100.0)]
    )

    with pytest.raises(SystemExit) as raised:
        mutate_tool.main()

    assert "progress plugin recorded no test" in str(raised.value)
    assert len(calls) == 1, "no mutant may run after a blind baseline"


def test_the_progress_plugin_writes_only_when_its_variable_names_a_file(tmp_path):
    """Loaded without `WLX_SUITE_PROGRESS` it must change nothing and write nothing;
    loaded with it, it must write -- the second run is what shows the first one
    loaded the plugin at all, rather than passing because it never ran."""
    (tmp_path / "test_toy.py").write_text(
        "def test_passes():\n    pass\n" "def test_fails():\n    assert 1 == 2\n"
    )
    env = {
        key: value for key, value in os.environ.items() if key != mutate_tool.PROGRESS_ENV
    }
    env["PYTHONPATH"] = str(mutate_tool.PROGRESS_PLUGIN_DIR)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    # Else pytest's rewritten bytecode lands in `tmp_path` and reads as a write.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    argv = [
        sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
        "-p", mutate_tool.PROGRESS_PLUGIN,
    ]

    unset = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)

    assert unset.returncode == 1, unset.stdout + unset.stderr  # one test fails; no plugin error
    assert "1 failed, 1 passed" in unset.stdout, unset.stdout
    assert sorted(p.name for p in tmp_path.iterdir()) == ["test_toy.py"]

    progress = tmp_path.parent / f"{tmp_path.name}-progress.jsonl"
    env[mutate_tool.PROGRESS_ENV] = str(progress)
    subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)

    events = [json.loads(line) for line in progress.read_text().splitlines()]
    assert [(e["event"], e["nodeid"]) for e in events] == [
        ("start", "test_toy.py::test_passes"),
        ("finished", "test_toy.py::test_passes"),
        ("start", "test_toy.py::test_fails"),
        ("failed", "test_toy.py::test_fails"),
        ("finished", "test_toy.py::test_fails"),
    ]


# ---------------------------------------------------------------------------
# A mutant's suite stops at its third failure (XC-313; the PI's "Stop at 3
# failures", 2026-10-22, chosen with the nightly's 24 shards). A caught line loses
# the total failed count and keeps its verdict and the tests behind the first three
# failures; the unmutated runs keep the whole suite. `MUTANT_MAXFAIL` says what
# pytest does with the flag, read in its source.
# ---------------------------------------------------------------------------

_UNMUTATED = "def covered():\n    return [1]\n"


def _answered_by(run):
    """`mutate_tool._execute`, the one place a suite's process starts, answered by `run`: a
    stand-in for `subprocess.run` that returns a `CompletedProcess`, so a test reads the
    command pytest is given, and the module as it was on disk while that command ran."""

    def execute(command, *, cwd, env, timeout):
        done = run(command, cwd=cwd, env=env, timeout=timeout, capture_output=True, text=True)
        return mutate_tool.Ended(done.stdout, done.returncode, "")

    return execute


def test_only_a_mutants_suite_is_stopped_at_its_third_failure(monkeypatch, tmp_path, capsys):
    """`--maxfail=3` on the mutant's run and on neither unmutated one. Those two are
    there to show the whole suite passing, and a red one names every test that
    failed -- how the 2026-09-25 flake was found (run 36115579357); stopped, it would
    name three. Read at the subprocess, through `main`, `mutate` and `_run_suite`, so
    what is tested is the command pytest is given, with the module as it was on disk
    while that command ran."""
    target = tmp_path / "module.py"
    target.write_text(_UNMUTATED)
    monkeypatch.setattr(mutate_tool, "SENTINEL", tmp_path / "sentinel.json")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    commands = []

    def run(command, *, env, **_):
        mutated = target.read_text() != _UNMUTATED
        commands.append((mutated, command))
        # What the plugin writes, so the baseline is not refused as blind.
        with open(env[mutate_tool.PROGRESS_ENV], "a", encoding="utf-8") as out:
            out.write(json.dumps({"event": "start", "nodeid": "t.py::a", "at": 0.0}) + "\n")
            out.write(json.dumps({"event": "finished", "nodeid": "t.py::a"}) + "\n")
        stdout = "1 failed in 0.01s\n" if mutated else "1 passed in 0.01s\n"
        return subprocess.CompletedProcess(command, int(mutated), stdout=stdout, stderr="")

    monkeypatch.setattr(mutate_tool, "_execute", _answered_by(run))
    monkeypatch.setattr("sys.argv", ["mutate.py", str(target), "covered"])

    assert mutate_tool.main() == 0

    stops = [
        (mutated, [arg for arg in command if arg.startswith("--maxfail")])
        for mutated, command in commands
    ]
    assert stops == [(False, []), (True, ["--maxfail=3"]), (False, [])], commands
    baseline_line = next(
        line for line in capsys.readouterr().out.splitlines() if line.startswith("baseline:")
    )
    assert "or at 3 failures (--maxfail=3)" in baseline_line, baseline_line


_FAILS_FIVE_TIMES = "def test_passes():\n    pass\n" + "".join(
    f"def test_fails_{n}():\n    assert {n} == 0\n" for n in range(1, 6)
)


def test_a_mutant_stopped_at_its_third_failure_is_caught_naming_those_three(
    monkeypatch, tmp_path
):
    """Real pytest, its stop banner and all. pytest prints the short summary, then
    `!!! stopping after 3 failures !!!`, then the stats line, so the line's summary
    must still be the stats and its names still the short summary's. The fourth
    and fifth failures never run: a line reading `5 failed` or `+2 more` would mean
    the flag never reached pytest."""
    target = _toy_mutant(monkeypatch, tmp_path, _FAILS_FIVE_TIMES)

    caught, summary = mutate_tool.mutate(target, "covered", "[]", limit=60, of=6)

    assert caught is True, summary
    assert summary.startswith("3 failed, 1 passed in "), summary
    assert summary.endswith(
        "  <- test_toy.py::test_fails_1, test_toy.py::test_fails_2, test_toy.py::test_fails_3"
    ), summary
    assert target.read_text() == _UNMUTATED


#: Longer than `_TOY_LIMIT` so a loaded machine cannot reach it before three toy
#: failures; only the broken case waits it out.
_STOP_LIMIT = 15

_FAILS_THRICE_THEN_SLEEPS = (
    "import time\n"
    + "".join(f"def test_fails_{n}():\n    assert {n} == 0\n" for n in range(1, 4))
    + f"def test_sleeps():\n    time.sleep({_TOY_SLEEP})\n"
)


def test_three_failures_before_a_hang_stop_the_suite_there_not_at_the_limit(
    monkeypatch, tmp_path
):
    """Where the stop meets XC-275's limit. Without it this suite runs into the sleep
    and is killed, `timed out after 15s, 3 failed before it`: caught, after a whole
    limit. With it pytest stops at the third failure, never reaches the sleep, and
    the line is a finished run's."""
    target = _toy_mutant(monkeypatch, tmp_path, _FAILS_THRICE_THEN_SLEEPS)

    caught, summary = mutate_tool.mutate(target, "covered", "[]", limit=_STOP_LIMIT, of=4)

    assert caught is True, summary
    assert summary.startswith("3 failed in "), summary
    assert "timed out" not in summary, summary


#: A test file that uses the module under mutation at import, as the three files that
#: build `tests/_calibrations.py`'s spectra do (XC-312): neutered to `return []`,
#: `covered()[0]` raises while pytest collects the file, before any test runs.
_USES_AT_IMPORT = (
    "from toy_target import covered\n"
    "FIRST = covered()[0]\n"
    "def test_uses_it():\n"
    "    assert FIRST == 1\n"
)


def _collection_mutant(monkeypatch, tmp_path, files):
    """`mutate` end to end, as `_toy_mutant`, on a module that `files` test files
    import -- it sits beside them, where pytest's default import mode finds it."""
    suite = tmp_path / "suite"
    suite.mkdir()
    for n in range(1, files + 1):
        (suite / f"test_uses_{n}.py").write_text(_USES_AT_IMPORT)
    target = suite / "toy_target.py"
    target.write_text(_UNMUTATED)
    monkeypatch.setattr(mutate_tool, "SENTINEL", tmp_path / "sentinel.json")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    real = mutate_tool._run_suite
    monkeypatch.setattr(mutate_tool, "_run_suite", lambda **kwargs: real(suite, **kwargs))
    return target


@pytest.mark.parametrize(
    "files", [5, 3], ids=["stopped-at-the-next-file", "third-error-in-the-last-file"]
)
def test_a_mutant_failing_only_at_collection_is_caught_naming_at_most_three_files(
    monkeypatch, tmp_path, files
):
    """XC-312's class under the stop: every failure is a collection error and no test
    runs. With files left to collect, the third error stops collection at the next one
    (exit 1); when the third is the last file there is no next one, and pytest exits 2,
    `Interrupted: 3 errors during collection`, both banners above its stats line. Each
    must read caught, `3 errors`, naming the three files -- and five files without the
    stop would read `5 errors ... +2 more`."""
    target = _collection_mutant(monkeypatch, tmp_path, files)
    unmutated = mutate_tool._run_suite(timeout=60)
    # The errors below are the mutation's: unmutated, every file imports and passes.
    assert unmutated.passed and unmutated.summary.startswith(f"{files} passed"), unmutated

    caught, summary = mutate_tool.mutate(target, "covered", "[]", limit=60)

    assert caught is True, summary
    assert summary.startswith("3 errors in "), summary
    assert summary.endswith("  <- test_uses_1.py, test_uses_2.py, test_uses_3.py"), summary
    assert target.read_text() == _UNMUTATED


# ---------------------------------------------------------------------------
# The map (CI-time design §4.1, approved by the PI 2026-11-21): one run of the
# suite under coverage, each test's lines filed under its node id, so a mutant
# can run the tests that reach it first. Driven end to end on a toy tree that
# mirrors the repository's layout (`wl_xcon/`, `tests/`; Call 10), so the shipped
# rcfile and `tree_hash` run unchanged. Never against this repository.
# ---------------------------------------------------------------------------

_TOY_MODULE = (
    "def reached():\n"
    "    return 1\n"
    "\n"
    "\n"
    "def at_import():\n"
    "    return 2\n"
    "\n"
    "\n"
    "AT_IMPORT = at_import()\n"
    "\n"
    "\n"
    "def never_called():\n"
    "    return 3\n"
    "\n"
    "\n"
    "def in_child():\n"
    "    return 4\n"
    "\n"
    "\n"
    "def in_child_stripped():\n"
    "    return 5\n"
)

_TOY_TESTS = (
    "import os\n"
    "import subprocess\n"
    "import sys\n"
    "\n"
    "import pytest\n"
    "\n"
    "import wl_xcon.toy as toy\n"
    "\n"
    "\n"
    "@pytest.mark.parametrize('n', [1, 2])\n"
    "def test_reached(n):\n"
    "    assert toy.reached() == 1\n"
)

#: The in-process toy, and two tests that each start a child Python: one inheriting the
#: environment, one replacing it. The child imports `wl_xcon.toy`, so under it
#: `at_import` really does run inside a test: these are kept out of the in-process toy.
_TOY_CHILD_TESTS = _TOY_TESTS + (
    "\n"
    "\n"
    "def test_child():\n"
    "    subprocess.run(\n"
    "        [sys.executable, '-c', 'import wl_xcon.toy as t; t.in_child()'], check=True\n"
    "    )\n"
    "\n"
    "\n"
    "def test_child_stripped():\n"
    "    subprocess.run(\n"
    "        [sys.executable, '-c', 'import wl_xcon.toy as t; t.in_child_stripped()'],\n"
    "        check=True,\n"
    "        env={'PATH': os.environ['PATH']},\n"
    "    )\n"
)

_TOY_IDS = ("tests/test_toy.py::test_reached[1]", "tests/test_toy.py::test_reached[2]")


def _toy_tree(tmp_path, tests_source=_TOY_TESTS) -> Path:
    """A tree shaped like this repository: `wl_xcon/toy.py` and `tests/test_toy.py`."""
    tree = tmp_path / "tree"
    (tree / "wl_xcon").mkdir(parents=True)
    (tree / "tests").mkdir()
    (tree / "wl_xcon" / "__init__.py").write_text("")
    (tree / "wl_xcon" / "toy.py").write_text(_TOY_MODULE)
    (tree / "tests" / "test_toy.py").write_text(tests_source)
    return tree


@pytest.fixture
def map_env(monkeypatch):
    """What every map test needs: coverage importable (skipped without it only off CI;
    in CI it must run), plugin autoload off so the toy's pytest starts fast, and the
    pycache sweep kept off the real tree while this suite runs it."""
    if importlib.util.find_spec("coverage") is None and not os.environ.get("CI"):
        pytest.skip('coverage is not installed: pip install "coverage>=7.10"')
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)


def _plugin():
    spec = importlib.util.spec_from_file_location(
        "wlx_suite_progress_for_test",
        mutate_tool.PROGRESS_PLUGIN_DIR / f"{mutate_tool.PROGRESS_PLUGIN}.py",
    )
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    return plugin


def test_the_plugins_variable_names_are_the_ones_mutate_sets():
    """`mutate.py` loads by path and cannot import the plugin, so each spells them."""
    plugin = _plugin()
    assert (plugin.ENV, plugin.CONTEXT_ENV, plugin.SELECT_ENV) == (
        mutate_tool.PROGRESS_ENV,
        mutate_tool.CONTEXT_ENV,
        mutate_tool.SELECT_ENV,
    )


def test_the_coverage_rcfile_pins_what_the_design_says():
    import configparser

    rc = configparser.RawConfigParser()
    assert rc.read(mutate_tool.COVERAGE_RC) == [str(mutate_tool.COVERAGE_RC)]
    run = rc["run"]
    assert run["core"] == "ctrace"
    assert run["source"] == "wl_xcon"
    assert run["patch"] == "subprocess"
    assert run["context"] == "${WLX_COV_CONTEXT-}"


def test_a_map_records_an_in_process_test_by_its_parametrized_node_id(
    map_env, tmp_path, capsys
):
    """The id with its parameters, never the bare function name: a selection hands
    pytest ids, and `test_reached` alone would collect nothing. Code that runs at import
    falls under `""`, which is not a test, and a function nothing calls has none."""
    tree = _toy_tree(tmp_path)
    out = tmp_path / "map.json"

    m = mutate_tool.build_map(out, tree)

    assert m.tests_for("wl_xcon/toy.py", "reached") == _TOY_IDS, m
    assert m.tests_for("wl_xcon/toy.py", "at_import") == (), m
    assert m.tests_for("wl_xcon/toy.py", "never_called") == (), m
    assert m.tests == _TOY_IDS, m
    assert m.started == len(m.tests) == len(_TOY_IDS), m
    assert m.summary.startswith(f"{len(_TOY_IDS)} passed"), m
    assert mutate_tool.load_map(out, tree) == m
    line = capsys.readouterr().out
    assert line.startswith(f"map: {len(_TOY_IDS)} tests, 1 of 5 functions reached by a test"), line


def test_a_map_records_a_test_whose_child_process_reaches_the_function(map_env, tmp_path):
    """A child Python files its lines under the test that started it, and one that
    replaced its environment is unmapped (it costs only speed). **This is the guard on
    the one coverage internal the plugin relies on** (`_measure_children_by_their_own_
    context`): coverage 7.17.4 hands a child the parent's context already filled in, and
    the plugin points the child at the rcfile instead (the coordinator's ruling,
    2026-11-21). An upgrade that changes that fails here, not quietly in the map."""
    tree = _toy_tree(tmp_path, _TOY_CHILD_TESTS)

    m = mutate_tool.build_map(tmp_path / "map.json", tree)

    assert m.tests_for("wl_xcon/toy.py", "in_child") == ("tests/test_toy.py::test_child",), m
    assert m.tests_for("wl_xcon/toy.py", "in_child_stripped") == (), m


def test_a_map_from_another_tree_is_refused(map_env, tmp_path):
    """Under Q2 no module has its own baseline, so a map is only as good as the tree
    it was built from. What a test can import or read changes the hash; a file outside
    `wl_xcon/` and `tests/`, or bytecode, does not."""
    tree = _toy_tree(tmp_path)
    out = tmp_path / "map.json"
    mutate_tool.build_map(out, tree)

    for edited in ("tests/test_toy.py", "wl_xcon/toy.py"):
        path = tree / edited
        original = path.read_text()
        path.write_text(original + "# edited\n")
        with pytest.raises(SystemExit, match="rebuild it with --build-map"):
            mutate_tool.load_map(out, tree)
        path.write_text(original)
        mutate_tool.load_map(out, tree)

    (tree / "README.md").write_text("not a test input\n")
    (tree / "tests" / "__pycache__").mkdir(exist_ok=True)
    (tree / "tests" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    mutate_tool.load_map(out, tree)


def test_a_missing_or_corrupt_map_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="cannot read the map"):
        mutate_tool.load_map(tmp_path / "absent.json", tmp_path)
    (tmp_path / "corrupt.json").write_text("{not json")
    with pytest.raises(SystemExit, match="cannot read the map"):
        mutate_tool.load_map(tmp_path / "corrupt.json", tmp_path)


def test_a_map_records_each_tests_own_time_and_refuses_times_that_do_not_match(
    map_env, tmp_path
):
    """The whole-build review's I2: a selection's limit is its tests' share of the map's
    run, so the map keeps each test's time, start to teardown, in `tests` order, from
    the progress file's `start` and `finished` lines; a map whose times are not one a
    test is refused, as a corrupt map is."""
    tree = _toy_tree(
        tmp_path,
        _TOY_TESTS + "\n\ndef test_slow():\n    import time\n    time.sleep(0.5)\n",
    )
    out = tmp_path / "map.json"

    m = mutate_tool.build_map(out, tree)

    assert len(m.took) == len(m.tests) == 3, m
    slow = m.tests.index("tests/test_toy.py::test_slow")
    assert 0.5 <= m.took[slow] < m.seconds, m.took
    assert all(0.0 <= seconds < 0.5 for n, seconds in enumerate(m.took) if n != slow), m.took
    assert mutate_tool.load_map(out, tree).took == m.took
    record = json.loads(out.read_text())
    record["took"] = record["took"][:-1]
    out.write_text(json.dumps(record))
    with pytest.raises(SystemExit, match="cannot read the map .*2 test times for 3 tests"):
        mutate_tool.load_map(out, tree)


def test_a_selected_limit_is_its_tests_share_never_under_the_floor_nor_over_the_full_limit():
    """`SuiteMap.selected_limit`: `LIMIT_FACTOR` x (the run's time no test held + the
    selected tests' own times), at least `SUITE_TIMEOUT_SECONDS`, at most `limit`."""
    made = mutate_tool.SuiteMap(
        tree="", summary="", seconds=1000.0, started=3, tests=("a", "b", "c"),
        functions={"m.py": {"quick": (0,), "slow": (2,), "all": (0, 1, 2), "none": ()}},
        unmatched=0, took=(10.0, 90.0, 400.0),
    )
    limit = mutate_tool._mutant_limit(made.seconds)

    assert limit == 2000.0
    # 500 s that no test held, start-up and collection, is paid by every selection.
    assert made.selected_limit("m.py", "slow", limit) == 2 * (500.0 + 400.0)
    assert made.selected_limit("m.py", "quick", limit) == 2 * (500.0 + 10.0)
    assert made.selected_limit("m.py", "all", limit) == limit
    assert made.selected_limit("m.py", "all", 1500.0) == 1500.0
    small = made._replace(seconds=20.0, took=(1.0, 1.0, 1.0))
    assert small.selected_limit("m.py", "quick", 300.0) == mutate_tool.SUITE_TIMEOUT_SECONDS


def test_a_suite_red_under_coverage_refuses_the_map(map_env, tmp_path):
    """Review Focus 5. The map's run is the job's baseline, so a test that passes
    plainly and fails under the tracer refuses the map by name, and none is written."""
    tree = _toy_tree(
        tmp_path, "import sys\n\n\ndef test_untraced():\n    assert sys.gettrace() is None\n"
    )
    out = tmp_path / "map.json"
    plain = mutate_tool._run_suite(tree, timeout=60)
    assert plain.passed, plain

    with pytest.raises(SystemExit) as raised:
        mutate_tool.build_map(out, tree)

    message = str(raised.value)
    assert message.startswith("suite is not green to begin with:"), message
    assert "tests/test_toy.py::test_untraced" in message, message
    assert not out.exists()


def test_a_map_built_inside_a_measured_suite_starts_clean(map_env, monkeypatch, tmp_path):
    """Review Focus 1. The nightly's map run executes this file, whose tests build toy
    maps: a coverage run inside a coverage run. Every variable a measured test sees is
    set here as the outer run sets it, and the inner map must be the one a clean build
    makes. The ones coverage starts a child through are `COVERAGE_PROCESS_START` and
    `COVERAGE_PROCESS_CONFIG` (coverage 7.17.4, `control.py:process_startup`, lines
    1490-1491, and its `a1_coverage.pth`, read 2026-11-21); `COVERAGE_FILE` is where the
    outer run's data goes (`config.py:713`); `WLX_COV_CONTEXT` is the outer test's id.
    The toy includes the child tests, so a child of the nested run is checked as well."""
    from coverage import Coverage

    tree = _toy_tree(tmp_path, _TOY_CHILD_TESTS)
    clean = mutate_tool.build_map(tmp_path / "clean.json", tree)
    outer = tmp_path / "outer.coverage"
    monkeypatch.setenv(mutate_tool.CONTEXT_ENV, "outer.py::test_outer")
    monkeypatch.setenv("COVERAGE_FILE", str(outer))
    monkeypatch.setenv("COVERAGE_PROCESS_START", str(mutate_tool.COVERAGE_RC))
    # What `patch = subprocess` would leave for a child: the outer run's config,
    # serialized with its context filled in (`patch.py:118`). Constructed, never started.
    monkeypatch.setenv(
        "COVERAGE_PROCESS_CONFIG", Coverage(config_file=str(mutate_tool.COVERAGE_RC)).config.serialize()
    )

    m = mutate_tool.build_map(tmp_path / "nested.json", tree)

    def timeless(made):
        return made._replace(seconds=0.0, summary=made.summary.split(" in ")[0], took=())

    assert timeless(m) == timeless(clean), (m, clean)
    assert m.tests_for("wl_xcon/toy.py", "in_child") == ("tests/test_toy.py::test_child",), m
    assert "outer.py::test_outer" not in m.tests
    assert not outer.exists()


def _plugin_env(tmp_path):
    """An environment for a toy pytest with only the plugin: nothing a measured outer
    run set, so these read the same under the nightly's map run as anywhere else."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("COVERAGE_")
        and key not in (mutate_tool.PROGRESS_ENV, mutate_tool.CONTEXT_ENV, mutate_tool.SELECT_ENV)
    }
    env["PYTHONPATH"] = str(mutate_tool.PROGRESS_PLUGIN_DIR)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


_PLUGIN_ARGV = [
    sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
    "-p", mutate_tool.PROGRESS_PLUGIN,
]


def test_the_progress_plugin_deselects_to_the_ids_its_file_names_and_records_how_many(
    tmp_path,
):
    """The selected run's ids arrive by file (§4.3): only those start, the rest are
    deselected, and one line says how many were wanted and how many were found -- an id
    not collected is counted, never fatal (Review Focus 3)."""
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_toy.py").write_text(
        "def test_a():\n    pass\n" "def test_b():\n    pass\n" "def test_c():\n    pass\n"
    )
    env = _plugin_env(tmp_path)
    progress = tmp_path / "progress.jsonl"
    env[mutate_tool.PROGRESS_ENV] = str(progress)
    chosen = tmp_path / "select.json"
    chosen.write_text(
        json.dumps(["test_toy.py::test_c", "test_toy.py::test_a", "test_toy.py::test_gone"])
    )
    env[mutate_tool.SELECT_ENV] = str(chosen)

    picked = subprocess.run(
        _PLUGIN_ARGV, cwd=suite, env=env, capture_output=True, text=True, timeout=60
    )

    assert picked.returncode == 0, picked.stdout + picked.stderr
    assert "2 passed, 1 deselected" in picked.stdout, picked.stdout
    events = [json.loads(line) for line in progress.read_text().splitlines()]
    assert [e["nodeid"] for e in events if e["event"] == "start"] == [
        "test_toy.py::test_a",
        "test_toy.py::test_c",
    ]
    assert [e for e in events if e["event"] == "selected"] == [
        {"event": "selected", "wanted": 3, "found": 2}
    ]
    seen = mutate_tool._read_progress(progress.read_text(), now=0.0)
    assert (seen.wanted, seen.selected) == (3, 2), seen

    progress.unlink()
    del env[mutate_tool.SELECT_ENV]
    subprocess.run(_PLUGIN_ARGV, cwd=suite, env=env, capture_output=True, text=True, timeout=60)
    events = [json.loads(line) for line in progress.read_text().splitlines()]
    assert [e["nodeid"] for e in events if e["event"] == "start"] == [
        "test_toy.py::test_a",
        "test_toy.py::test_b",
        "test_toy.py::test_c",
    ]
    assert not [e for e in events if e["event"] == "selected"]


def test_the_plugin_sets_no_context_without_coverage(tmp_path):
    """Inert unless coverage is running: a suite merely loading the plugin must not see
    a context variable appear. The progress file shows the plugin did load."""
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_toy.py").write_text(
        "import os\n"
        "def test_no_context():\n"
        "    assert 'WLX_COV_CONTEXT' not in os.environ\n"
        "    assert 'COVERAGE_PROCESS_START' not in os.environ\n"
    )
    env = _plugin_env(tmp_path)
    progress = tmp_path / "progress.jsonl"
    env[mutate_tool.PROGRESS_ENV] = str(progress)

    run = subprocess.run(_PLUGIN_ARGV, cwd=suite, env=env, capture_output=True, text=True, timeout=60)

    assert run.returncode == 0, run.stdout + run.stderr
    assert "1 passed" in run.stdout, run.stdout
    assert '"start"' in progress.read_text()


# ---------------------------------------------------------------------------
# A mutant's likely tests first, each catch confirmed (CI-time design §4.3-4.4 and
# §6; the PI's Q1 "Confirm each catch" and Q2 "In this build", 2026-11-21). A
# selected catch fails with the mutant and passes without it, in the same selected
# order, and every other outcome runs the full suite as `mutate` without a map runs
# it. A leaky test whose catch the full order masks is the one way that can differ
# from the full suite (the PI accepted it, and asked to look for leaks, 2026-11-22). Driven end to end on toy suites, the real `_run_suite`, plugin and
# progress reader, with only the directory moved off the repository.
# ---------------------------------------------------------------------------

#: Reaches `covered` and fails under the mutation.
_REACHES = (
    "from toy_target import covered\n"
    "def test_uses():\n"
    "    assert covered() == [1]\n"
)
#: Never reaches anything: passes mutated or not.
_BYSTANDER = "def test_bystander():\n    pass\n"


class _Selected(NamedTuple):
    target: Path
    calls: list
    runs: list


def _toy_selected(monkeypatch, tmp_path, files: dict[str, str]) -> _Selected:
    """`mutate` and `main` end to end on a toy suite, as `_collection_mutant`: the
    target `toy_target.py` sits beside the test files `files` names, and `_run_suite`
    runs in the toy dir, each call's keyword arguments appended to `calls` and its
    `SuiteRun` to `runs`. `ROOT` is the toy dir, so `main`'s hash and relative path
    resolve there."""
    suite = tmp_path / "suite"
    suite.mkdir()
    for name, source in files.items():
        (suite / name).write_text(source)
    target = suite / "toy_target.py"
    target.write_text(_UNMUTATED)
    return _wrap_suite(monkeypatch, tmp_path, suite, target)


#: The one modification time every write of a `_wrap_suite` target carries.
_PINNED_MTIME = 1_700_000_000


def _wrap_suite(monkeypatch, tmp_path, suite: Path, target: Path) -> _Selected:
    """`ROOT` moved to the toy `suite`, `_run_suite` recorded, and the toy's bytecode
    cleared by the real `_clear_pycache`, which now sweeps only the toy.

    **The real sweep, because a no-op one let mutants run each other's bytecode.** A
    `.pyc` is reused while its source's size and modification time, in whole seconds,
    match (`importlib._bootstrap_external._validate_timestamp_pyc`). Every mutant of a
    module inserts the same `return ...` line, so all are one size; under `--all`, with
    no sweep, a mutant written in the same second as the one before it, whose `.pyc` was
    still on disk, ran that one's code. `test_a_function_reached_only_in_a_child_...`
    failed so in 5 of about 31 CI shards (run 45355914942, 2026-11-24): `in_child`'s
    selected run executed `at_import`'s mutant, passed, and the full run caught
    `at_import` instead. A runner fast enough fit four suite runs in that second. The
    Mac's full suite, under `-n auto`, never failed it, though the test alone failed
    there in 9 of 20 runs. `PYTHONDONTWRITEBYTECODE` did not prevent it (13 of 20 with it set): the
    child that replaces its environment drops the variable and writes the `.pyc` that
    the next mutant's run then reads. That stale bytecode is the whole reason
    `mutate.py` exists (its docstring), and the test had turned its cure off.

    **So every toy process writes bytecode, as on CI, and every write of `target`
    carries `_PINNED_MTIME`**: each run is the fastest runner's worst case, every time.
    With the sweep the verdicts cannot depend on the clock, and without it they are
    wrong on every machine, not one run in six."""
    monkeypatch.setattr(mutate_tool, "SENTINEL", tmp_path / "sentinel.json")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", _CLEAR_PYCACHE)
    monkeypatch.setattr(mutate_tool, "ROOT", suite)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    hold, release = mutate_tool._hold, mutate_tool._release

    def held(path, original, mutated):
        hold(path, original, mutated)
        os.utime(path, (_PINNED_MTIME, _PINNED_MTIME))

    def released(path, original):
        release(path, original)
        os.utime(path, (_PINNED_MTIME, _PINNED_MTIME))

    monkeypatch.setattr(mutate_tool, "_hold", held)
    monkeypatch.setattr(mutate_tool, "_release", released)
    os.utime(target, (_PINNED_MTIME, _PINNED_MTIME))
    real = mutate_tool._run_suite
    calls: list = []
    runs: list = []

    def run(**kwargs):
        calls.append(kwargs)
        kwargs.pop("cwd", None)
        made = real(suite, **kwargs)
        runs.append(made)
        return made

    monkeypatch.setattr(mutate_tool, "_run_suite", run)
    return _Selected(target, calls, runs)


def _hand_map(root: Path, functions: dict[str, dict[str, tuple[str, ...]]], *,
              tests: tuple[str, ...], seconds: float = 1.0,
              took: tuple[float, ...] | None = None) -> Path:
    """A `SuiteMap` saved by hand for `root`'s tree, mapping each function to `tests`'
    ids given; written outside `root` so it is no input to the hash. Each test's time
    is `took`'s, or by default an equal part of `seconds`."""
    out = root.parent / "map.json"
    if took is None:
        took = tuple(seconds / len(tests) for _ in tests)
    mutate_tool.SuiteMap(
        tree=mutate_tool.tree_hash(root),
        summary=f"{len(tests)} passed in {seconds}s",
        seconds=seconds,
        started=len(tests),
        tests=tests,
        functions={
            module: {name: tuple(tests.index(t) for t in ids) for name, ids in names.items()}
            for module, names in functions.items()
        },
        unmatched=0,
        took=took,
    ).save(out)
    return out


def _main(monkeypatch, *argv: str) -> int:
    monkeypatch.setattr("sys.argv", ["mutate.py", *argv])
    return mutate_tool.main()


def _verdict_line(out: str, name: str) -> str:
    return next(line for line in out.splitlines() if line[12:].split(" ", 1)[0] == name)


def test_a_selected_failure_is_caught_without_the_full_suite(monkeypatch, tmp_path):
    """§6's test 1. The selected run fails naming its test, the confirmation passes on
    the unbroken code, and the full suite never runs: two calls, counted at
    `_run_suite`."""
    toy = _toy_selected(
        monkeypatch, tmp_path, {"test_reaches.py": _REACHES, "test_other.py": _BYSTANDER}
    )
    chosen = "test_reaches.py::test_uses"

    caught, text = mutate_tool.mutate(
        toy.target, "covered", "[]", limit=60, of=2, selection=(chosen,)
    )

    assert toy.calls == [
        {"timeout": 60, "maxfail": 3, "paths": ["test_reaches.py"], "select": [chosen]},
        {"timeout": 60, "paths": ["test_reaches.py"], "select": [chosen]},
    ], toy.calls
    assert caught is True, text
    assert text.startswith("[selected 1 of 2] 1 failed"), text
    assert text.endswith(f"<- {chosen}"), text
    assert toy.runs[1].passed and toy.runs[1].ran == (chosen,), toy.runs[1]
    assert toy.target.read_text() == _UNMUTATED
    assert not mutate_tool.SENTINEL.exists()


@pytest.mark.parametrize(
    ("unselected", "verdict"),
    [(_REACHES, True), (_BYSTANDER.replace("bystander", "also_bystander"), False)],
    ids=["an-unselected-test-catches", "nothing-catches"],
)
def test_a_mutant_the_selection_misses_goes_to_the_full_suite(
    monkeypatch, tmp_path, unselected, verdict
):
    """§6's test 2. The selected tests pass under the mutant, so the full suite runs
    as a run without a map does: caught there by an unselected test, it reads caught
    with the selection's tag; caught by nothing, it is a survivor. (Two runs: no
    confirmation follows a selection that caught nothing.)"""
    toy = _toy_selected(
        monkeypatch, tmp_path, {"test_a_other.py": _BYSTANDER, "test_b_unselected.py": unselected}
    )

    caught, text = mutate_tool.mutate(
        toy.target, "covered", "[]", limit=60, of=2,
        selection=("test_a_other.py::test_bystander",),
    )

    assert caught is verdict, text
    assert text.startswith("[full, after 1 selected passed in "), text
    assert len(toy.calls) == 2, toy.calls
    assert toy.calls[-1] == {"timeout": 60, "maxfail": 3}, toy.calls
    if verdict:
        assert text.endswith("<- test_b_unselected.py::test_uses"), text
    assert toy.target.read_text() == _UNMUTATED


def test_a_function_with_no_test_in_the_map_runs_the_full_suite_at_once(
    monkeypatch, tmp_path
):
    """§6's test 3: nothing to select, so no selected run of nothing first."""
    toy = _toy_selected(monkeypatch, tmp_path, {"test_reaches.py": _REACHES})

    caught, text = mutate_tool.mutate(toy.target, "covered", "[]", limit=60, of=1, selection=())

    assert toy.calls == [{"timeout": 60, "maxfail": 3}], toy.calls
    assert caught is True, text
    assert text.startswith("[full: no test in the map] 1 failed"), text


#: Every function of `_TOY_MODULE` caught by some test, two of them only from a child:
#: one inheriting the environment (mapped), one replacing it (unmapped).
_TOY_ALL_CAUGHT_TESTS = (
    "import os\n"
    "import subprocess\n"
    "import sys\n"
    "\n"
    "import wl_xcon.toy as toy\n"
    "\n"
    "\n"
    "def test_reached():\n"
    "    assert toy.reached() == 1\n"
    "\n"
    "\n"
    "def test_at_import():\n"
    "    assert toy.AT_IMPORT == 2\n"
    "\n"
    "\n"
    "def test_never_called():\n"
    "    assert toy.never_called() == 3\n"
    "\n"
    "\n"
    "def test_child():\n"
    "    subprocess.run(\n"
    "        [sys.executable, '-c', 'import wl_xcon.toy as t; assert t.in_child() == 4'],\n"
    "        check=True,\n"
    "    )\n"
    "\n"
    "\n"
    "def test_child_stripped():\n"
    "    subprocess.run(\n"
    "        [sys.executable, '-c',\n"
    "         'import wl_xcon.toy as t; assert t.in_child_stripped() == 5'],\n"
    "        check=True,\n"
    "        env={'PATH': os.environ['PATH']},\n"
    "    )\n"
)


def test_a_function_reached_only_in_a_child_is_caught_by_the_selected_run_and_unmapped_still_by_the_full_one(
    map_env, monkeypatch, tmp_path, capsys
):
    """§6's test 4, through `main` with a map `build_map` made of the same toy tree. A
    child that kept its environment filed its lines under its test, which the
    selection then runs; one that replaced it went unmapped, and the full suite still
    catches its function."""
    tree = _toy_tree(tmp_path, _TOY_ALL_CAUGHT_TESTS)
    out = tmp_path / "map.json"
    mutate_tool.build_map(out, tree)
    _wrap_suite(monkeypatch, tmp_path, tree, tree / "wl_xcon" / "toy.py")
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)

    assert _main(monkeypatch, "--all", "--map", str(out), "wl_xcon/toy.py") == 0

    printed = capsys.readouterr().out
    assert "  caught    in_child " in printed, printed
    assert "[selected 1 of 5]" in _verdict_line(printed, "in_child"), printed
    assert "[full: no test in the map]" in _verdict_line(printed, "in_child_stripped"), printed
    assert _verdict_line(printed, "in_child_stripped").startswith("  caught    "), printed
    assert (tree / "wl_xcon" / "toy.py").read_text() == _TOY_MODULE


_ORDER_STATE = "READY = False\n"
_ORDER_TESTS = (
    "import state\n"
    "def test_sets():\n"
    "    state.READY = True\n"
    "def test_needs():\n"
    "    assert state.READY\n"
)


@pytest.mark.parametrize(
    ("reaching", "verb", "status"),
    [({}, "SURVIVED", 1), ({"test_reaches.py": _REACHES}, "caught", 0)],
    ids=["nothing-else-reaches-it", "an-unselected-test-reaches-it"],
)
def test_an_order_dependent_selected_failure_is_never_a_catch(
    monkeypatch, tmp_path, capsys, reaching, verb, status
):
    """§6's test 5, the one the whole argument rests on. `test_needs` passes in file
    order, after `test_sets`, and fails on its own; a map that wrongly selects it for
    `covered`, which it never reaches, sees it fail under the mutant. The
    confirmation sees it fail unmutated too, so it is no catch: the full suite
    decides, and a mutant nothing reaches survives."""
    toy = _toy_selected(
        monkeypatch, tmp_path, {"state.py": _ORDER_STATE, "test_order.py": _ORDER_TESTS, **reaching}
    )
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    out = _hand_map(
        toy.target.parent,
        {"toy_target.py": {"covered": ("test_order.py::test_needs",)}},
        tests=("test_order.py::test_sets", "test_order.py::test_needs"),
    )

    assert _main(monkeypatch, "--map", str(out), "toy_target.py", "covered") == status

    printed = capsys.readouterr().out
    line = _verdict_line(printed, "covered")
    assert line.startswith(f"  {verb:9} covered "), printed
    assert "[full: selected failed unmutated too]" in line, printed
    assert "SELECTION NOT INDEPENDENT: covered (test_order.py::test_needs)" in printed, printed
    assert ("NOT COVERED: covered" in printed) is (verb == "SURVIVED"), printed
    assert [len(call.get("select", ())) for call in toy.calls] == [1, 1, 0], toy.calls


def test_a_selected_run_stopped_before_any_failure_goes_to_the_full_suite(
    monkeypatch, tmp_path
):
    """§6's test 6, its first half. The selected test outlasts the limit with nothing
    failed: not a catch, and never `TIMED OUT` on its own -- the full suite, whose
    first file catches the mutant before it reaches the same sleep, decides."""
    toy = _toy_selected(
        monkeypatch,
        tmp_path,
        {
            "test_a_catches.py": _REACHES,
            "test_z_sleeps.py": f"import time\ndef test_sleeps():\n    time.sleep({_TOY_SLEEP})\n",
        },
    )

    caught, text = mutate_tool.mutate(
        toy.target, "covered", "[]", limit=_TOY_LIMIT, of=2,
        selection=("test_z_sleeps.py::test_sleeps",),
    )

    assert caught is not mutate_tool.TIMED_OUT, text
    assert caught is True, text
    assert text.startswith("[full, after 1 selected timed out in "), text
    assert "<- test_a_catches.py::test_uses" in text, text
    assert len(toy.calls) == 2, toy.calls


@pytest.mark.parametrize("catcher", [True, False], ids=["an-unselected-catcher", "no-catcher"])
@pytest.mark.parametrize(
    ("chosen", "code"),
    [("test_gone.py::test_x", 4), ("{file}::test_absent", 5)],
    ids=["an-id-in-a-missing-file", "an-id-absent-from-its-file"],
)
def test_a_selected_run_that_names_no_failure_is_not_a_catch(
    monkeypatch, tmp_path, catcher, chosen, code
):
    """§6's test 6, its second half. A selected run can end non-zero with no test
    failing: a usage error (exit 4, a file not found) or nothing collected (exit 5).
    That is the harness, not a test noticing, so the full suite decides, with no
    confirmation of a catch there never was."""
    holder = "test_reaches.py" if catcher else "test_other.py"
    toy = _toy_selected(
        monkeypatch, tmp_path, {holder: _REACHES if catcher else _BYSTANDER}
    )
    chosen = chosen.format(file=holder)

    caught, text = mutate_tool.mutate(
        toy.target, "covered", "[]", limit=60, of=1, selection=(chosen,)
    )

    picked = toy.runs[0]
    assert (picked.returncode, picked.failures) == (code, []), picked
    if code == 5:
        assert picked.selected == 0, picked
    assert caught is catcher, text
    assert text.startswith(f"[full, after 0 selected ended with no test named (exit {code}) in "), text
    assert len(toy.calls) == 2 and toy.calls[-1] == {"timeout": 60, "maxfail": 3}, toy.calls


def test_every_suite_run_of_a_selected_mutant_carries_the_progress_file_and_the_sentinel_only_while_mutated(
    monkeypatch, tmp_path
):
    """§6's test 8, read at the subprocess as `test_only_a_mutants_suite_is_stopped_at_
    its_third_failure` reads it. The selected run and the confirmation both fail, so
    three commands run: selected, confirmation, full. Each carries the progress file;
    only the first two a selection; the module is mutated, with its sentinel on disk,
    exactly through the first and the third; and no id is ever on argv."""
    target = tmp_path / "module.py"
    target.write_text(_UNMUTATED)
    monkeypatch.setattr(mutate_tool, "SENTINEL", tmp_path / "sentinel.json")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    chosen = "t.py::a"
    seen = []

    def run(command, *, env, **_):
        seen.append(
            (
                target.read_text() != _UNMUTATED,
                mutate_tool.SENTINEL.exists(),
                mutate_tool.PROGRESS_ENV in env,
                mutate_tool.SELECT_ENV in env,
                command,
            )
        )
        with open(env[mutate_tool.PROGRESS_ENV], "a", encoding="utf-8") as out:
            if mutate_tool.SELECT_ENV in env:
                out.write(json.dumps({"event": "selected", "wanted": 1, "found": 1}) + "\n")
            out.write(json.dumps({"event": "start", "nodeid": chosen, "at": 0.0}) + "\n")
            out.write(json.dumps({"event": "failed", "nodeid": chosen, "when": "call"}) + "\n")
            out.write(json.dumps({"event": "finished", "nodeid": chosen}) + "\n")
        stdout = (
            "=========================== short test summary info ============================\n"
            f"FAILED {chosen} - assert False\n"
            "1 failed in 0.01s\n"
        )
        return subprocess.CompletedProcess(command, 1, stdout=stdout, stderr="")

    monkeypatch.setattr(mutate_tool, "_execute", _answered_by(run))
    tally = mutate_tool.Tally()

    caught, text = mutate_tool.mutate(
        target, "covered", "[]", limit=60, of=1, selection=(chosen,), tally=tally
    )

    assert [entry[:2] for entry in seen] == [(True, True), (False, False), (True, True)], seen
    assert all(entry[2] for entry in seen), seen
    assert [entry[3] for entry in seen] == [True, True, False], seen
    assert not any(chosen in arg for entry in seen for arg in entry[4]), seen
    assert caught is True and text.startswith("[full: selected failed unmutated too] "), text
    assert tally.not_independent == [f"covered ({chosen})"], tally.not_independent
    assert target.read_text() == _UNMUTATED
    assert not mutate_tool.SENTINEL.exists()


def test_a_65_kb_id_reaches_the_plugin_by_file_not_argv(monkeypatch, tmp_path):
    """Review Focus 2. XC-331's bytes parameter made a 65,537-character id; selected
    for a mutant, it goes to the plugin in the select file, is collected and run, and
    no argument pytest is given carries it.

    The id is given with `ids=`, not left to pytest: from pytest 9.2.0 an auto-generated
    id for a str or bytes value over 100 characters is the argument's name and index
    (`blob0`), under the `parametrize_long_str_id_strategy` ini option, default `short`
    (`_pytest/python.py`, `_apply_long_str_strategy`, read in 9.2.0 on 2026-11-24;
    9.0.2 through 9.1.1 keep the value). An explicit id is kept whole in 9.2.0, so the
    65 KB id this test needs exists on every pytest it runs under."""
    toy = _toy_selected(
        monkeypatch,
        tmp_path,
        {
            "test_big.py": (
                "import pytest\n"
                "from toy_target import covered\n"
                f"@pytest.mark.parametrize('blob', [None], ids=['x' * {65537}])\n"
                "def test_big(blob):\n"
                "    assert covered() == [1]\n"
            )
        },
    )
    big = f"test_big.py::test_big[{'x' * 65537}]"
    argv = []
    real_execute = mutate_tool._execute

    def recording(command, **kwargs):
        argv.append(list(command))
        return real_execute(command, **kwargs)

    monkeypatch.setattr(mutate_tool, "_execute", recording)

    caught, text = mutate_tool.mutate(toy.target, "covered", "[]", limit=60, of=1, selection=(big,))

    picked = toy.runs[0]
    assert picked.selected == 1 and picked.ran == (big,), (
        picked.wanted, picked.selected, len(picked.ran), picked.summary
    )
    assert caught is True, text[:400]
    assert len(text) < 1024
    assert len(argv) == 2, argv
    assert max(len(arg) for command in argv for arg in command) < 4096


def test_a_selected_id_not_collected_is_counted_never_fatal(monkeypatch, tmp_path, capsys):
    """Review Focus 3. One of two ids is not collected (renamed since the map, or an id
    that differs between runs): the run is judged on the one that is, and the other is
    counted in the tally."""
    toy = _toy_selected(monkeypatch, tmp_path, {"test_reaches.py": _REACHES})
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    ids = ("test_reaches.py::test_uses", "test_reaches.py::test_renamed")
    out = _hand_map(toy.target.parent, {"toy_target.py": {"covered": ids}}, tests=ids)

    assert _main(monkeypatch, "--map", str(out), "toy_target.py", "covered") == 0

    picked = toy.runs[0]
    assert (picked.wanted, picked.selected, picked.ran) == (2, 1, ids[:1]), picked
    printed = capsys.readouterr().out
    assert "[selected 1 of 2]" in _verdict_line(printed, "covered"), printed
    assert "  selected ids not collected: 1" in printed.splitlines(), printed


@pytest.mark.parametrize(
    "spoil", ["edit-a-package-file", "missing-map", "map-not-json"]
)
def test_a_tree_changed_since_the_map_is_refused_before_any_mutant(
    monkeypatch, tmp_path, spoil
):
    """Review Focus 4. Under Q2 no module has its own baseline, so a tree changed
    since the map -- an edit, or a mutation the heal declined to restore -- or a map
    file missing or corrupt is refused before any suite runs, never swept."""
    tree = _toy_tree(tmp_path)
    out = _hand_map(tree, {"wl_xcon/toy.py": {"reached": _TOY_IDS}}, tests=_TOY_IDS)
    toy = _wrap_suite(monkeypatch, tmp_path, tree, tree / "wl_xcon" / "toy.py")
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    if spoil == "edit-a-package-file":
        (tree / "wl_xcon" / "toy.py").write_text(_TOY_MODULE + "# edited\n")
    elif spoil == "missing-map":
        out.unlink()
    else:
        out.write_text("{not json")

    with pytest.raises(SystemExit, match="rebuild it with --build-map|cannot read the map"):
        _main(monkeypatch, "--map", str(out), "wl_xcon/toy.py", "reached")

    assert toy.calls == []


_THREE_KINDS = (
    "def covered():\n"
    "    return [1]\n"
    "def untested():\n"
    "    return [2]\n"
    "def missed():\n"
    "    return [3]\n"
)


def test_with_a_map_main_runs_no_baseline_and_no_restored_suite_and_tallies_each_kind(
    monkeypatch, tmp_path, capsys
):
    """Q2: the map's run is this call's baseline and the caller runs the one restored
    suite, so only the mutants' runs happen -- two for a selected catch, one for a
    function with no test, two for one the selection misses. The limit is the map's
    run's (Call 2), and the tally counts each kind."""
    toy = _toy_selected(
        monkeypatch,
        tmp_path,
        {
            "test_reaches.py": _REACHES,
            "test_other.py": _BYSTANDER,
            "test_rest.py": (
                "from toy_target import untested, missed\n"
                "def test_untested():\n    assert untested() == [2]\n"
                "def test_missed():\n    assert missed() == [3]\n"
            ),
        },
    )
    toy.target.write_text(_THREE_KINDS)
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    tests = (
        "test_other.py::test_bystander",
        "test_reaches.py::test_uses",
        "test_rest.py::test_untested",
        "test_rest.py::test_missed",
    )
    out = _hand_map(
        toy.target.parent,
        {"toy_target.py": {"covered": (tests[1],), "missed": (tests[0],)}},
        tests=tests,
        seconds=100.0,
    )

    assert _main(monkeypatch, "--all", "--map", str(out), "toy_target.py") == 0

    assert [sorted(call) for call in toy.calls] == [
        ["maxfail", "paths", "select", "timeout"],
        ["paths", "select", "timeout"],
        ["maxfail", "timeout"],
        ["maxfail", "paths", "select", "timeout"],
        ["maxfail", "timeout"],
    ], toy.calls
    assert {call["timeout"] for call in toy.calls} == {300}, toy.calls
    printed = capsys.readouterr().out
    baseline = next(line for line in printed.splitlines() if line.startswith("baseline:"))
    assert "(the map's run, under coverage, 100s)" in baseline, baseline
    assert "mutants stopped after 300s" in baseline, baseline
    assert "restored: left to the caller (--map)" in printed, printed
    lines = printed.splitlines()
    for kind in ("selected: 1 in ", "full: no test in the map: 1 in ", "full, after selected: 1 in "):
        assert any(line.startswith(f"  {kind}") and line.endswith("s") for line in lines), printed
    assert "  full: selected failed unmutated too: 0 in 0s" in lines, printed
    assert "SELECTION NOT INDEPENDENT" not in printed, printed


#: Under the mutant, waits for `covered` to come back, bounded so a harness that failed
#: to kill would make the test fail, never hang: XC-140's class, a mutant that hangs the
#: very tests the map selects for it.
_HANGS_WHEN_MUTATED = (
    "import time\n"
    "from toy_target import covered\n"
    "def test_waits():\n"
    f"    end = time.monotonic() + {_TOY_SLEEP}\n"
    "    while covered() != [1] and time.monotonic() < end:\n"
    "        time.sleep(0.05)\n"
    "    assert covered() == [1]\n"
)


@pytest.mark.parametrize("catcher", [True, False], ids=["an-unselected-catcher", "no-catcher"])
def test_a_selected_hang_falls_through_at_the_scaled_limit_and_the_full_run_judges(
    monkeypatch, tmp_path, catcher
):
    """The whole-build review's I2. The selected test hangs under the mutant, so the
    selected run stops at its own limit, the selection's share, not the full run's; it
    names no failure, so it falls through, and the full run, at the whole limit, gives
    today's verdict: caught by the unselected test before the same hang, or, with
    none, `TIMED OUT` -- from the full run, never from the selection."""
    files = {"test_z_waits.py": _HANGS_WHEN_MUTATED}
    if catcher:
        files["test_a_catches.py"] = _REACHES
    toy = _toy_selected(monkeypatch, tmp_path, files)
    quick, whole = _TOY_LIMIT, 2 * _TOY_LIMIT

    caught, text = mutate_tool.mutate(
        toy.target, "covered", "[]", limit=whole, of=len(files),
        selection=("test_z_waits.py::test_waits",), selected_limit=quick,
    )

    assert [call["timeout"] for call in toy.calls] == [quick, whole], toy.calls
    assert "select" in toy.calls[0] and "select" not in toy.calls[1], toy.calls
    picked, final = toy.runs
    assert picked.timed_out and picked.seconds < whole, picked
    assert text.startswith(f"[full, after 1 selected timed out in {quick}s] "), text
    assert final.timed_out, final
    if catcher:
        assert caught is True, text
        assert f"timed out after {whole}s, 1 failed before it" in text, text
        assert text.endswith("<- test_a_catches.py::test_uses"), text
    else:
        assert caught is mutate_tool.TIMED_OUT, text
        assert f"timed out after {whole}s, no test failed before it" in text, text
    assert toy.target.read_text() == _UNMUTATED


def test_main_gives_each_selected_run_its_tests_share_and_each_full_run_the_whole_limit(
    monkeypatch, tmp_path, capsys
):
    """Through `main`: the map's run took 1000 s, 800 of them in its two tests, so the
    full run's limit is 2000 s and a selection of the 100-s test gets 2 x (200 + 100)."""
    toy = _toy_selected(
        monkeypatch, tmp_path, {"test_other.py": _BYSTANDER, "test_reaches.py": _REACHES}
    )
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    tests = ("test_other.py::test_bystander", "test_reaches.py::test_uses")
    out = _hand_map(
        toy.target.parent, {"toy_target.py": {"covered": tests[:1]}},
        tests=tests, seconds=1000.0, took=(100.0, 700.0),
    )

    assert _main(monkeypatch, "--map", str(out), "toy_target.py", "covered") == 0

    assert [(call["timeout"], "select" in call) for call in toy.calls] == [
        (600.0, True), (2000.0, False)
    ], toy.calls
    printed = capsys.readouterr().out
    assert "mutants stopped after 2000s" in printed, printed
    assert "its tests' share of the map's run, never under 300s" in printed, printed


#: Two leaks, each the other's mirror, neither reaching `covered`: `test_needs` passes
#: only after `test_sets` (it fails selected alone), and `test_clean` fails only after
#: `test_spoils` (it passes selected alone). The third is the first with XC-331's 65 KB
#: id on it, given with `ids=` because pytest 9.2.0 shortens an auto-generated one (see
#: `test_a_65_kb_id_reaches_the_plugin_by_file_not_argv`).
_BIG = "x" * 65537
_LEAKS = {
    "failed-alone-passed-in-order": {"state.py": _ORDER_STATE, "test_order.py": _ORDER_TESTS},
    "passed-alone-failed-in-order": {
        "state.py": "SPOILED = False\n",
        "test_spoiled.py": (
            "import state\n"
            "def test_spoils():\n"
            "    state.SPOILED = True\n"
            "def test_clean():\n"
            "    assert not state.SPOILED\n"
        ),
    },
    "a-65-kb-id": {
        "state.py": _ORDER_STATE,
        "test_big.py": (
            "import pytest\n"
            "import state\n"
            "def test_sets():\n"
            "    state.READY = True\n"
            f"@pytest.mark.parametrize('blob', [None], ids=['x' * {len(_BIG)}])\n"
            "def test_needs(blob):\n"
            "    assert state.READY\n"
        ),
    },
}


@pytest.mark.parametrize(
    ("case", "order", "results", "verb"),
    [
        ("failed-alone-passed-in-order",
         ("test_order.py::test_sets", "test_order.py::test_needs"),
         "selected: failed, full: passed", "SURVIVED"),
        ("passed-alone-failed-in-order",
         ("test_spoiled.py::test_spoils", "test_spoiled.py::test_clean"),
         "selected: passed, full: failed", "caught"),
        ("a-65-kb-id",
         ("test_big.py::test_sets", f"test_big.py::test_needs[{_BIG}]"),
         "selected: failed, full: passed", "SURVIVED"),
    ],
    ids=list(_LEAKS),
)
def test_a_selected_test_the_full_run_contradicts_is_listed_and_the_verdict_is_the_full_runs(
    monkeypatch, tmp_path, capsys, case, order, results, verb
):
    """Looking for leaks (the PI, 2026-11-22, "Accept, and look for leaks"). A mutant
    that falls through to the full run has each selected test's result compared across
    the two runs, both mutated: one that disagrees depends on what ran before it, and
    is listed under `QUICK AND FULL DISAGREE` and counted in the tally. It changes no
    verdict: the full run's stands, a survivor where nothing fails in the full order,
    caught where the leak makes a test fail there. The list keeps a 65 KB id short
    (XC-331)."""
    toy = _toy_selected(monkeypatch, tmp_path, _LEAKS[case])
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    selected = order[1]
    out = _hand_map(toy.target.parent, {"toy_target.py": {"covered": (selected,)}}, tests=order)

    status = _main(monkeypatch, "--map", str(out), "toy_target.py", "covered")

    printed = capsys.readouterr().out
    assert status == (0 if verb == "caught" else 1), printed[-3000:]
    assert _verdict_line(printed, "covered").startswith(f"  {verb:9} covered "), printed[-3000:]
    assert "select" not in toy.calls[-1], toy.calls
    listed = next(
        (row for row in printed.splitlines() if row.startswith("QUICK AND FULL DISAGREE: ")), None
    )
    assert listed is not None, printed[-3000:]
    assert listed == (
        f"QUICK AND FULL DISAGREE: {mutate_tool._short(selected)} ({results}; mutating covered)"
    ), listed[:400]
    assert len(listed) < 1024, len(listed)
    assert "  quick and full disagree: 1" in printed.splitlines(), printed[-3000:]


@pytest.mark.parametrize(
    ("files", "selected"),
    [
        ({"test_a_other.py": _BYSTANDER, "test_b_reaches.py": _REACHES},
         "test_a_other.py::test_bystander"),
        ({"test_broken.py": "def test_broken():\n    assert False\n"},
         "test_broken.py::test_broken"),
    ],
    ids=["passed-both-ways", "failed-both-ways"],
)
def test_a_selected_test_with_the_same_result_both_ways_is_not_listed(
    monkeypatch, tmp_path, capsys, files, selected
):
    """The other half: a mutant that falls through with each selected test giving the
    same result in both runs -- passed, or failed in each (a broken test, so the
    confirmation fails too) -- lists nothing, and the tally counts none."""
    toy = _toy_selected(monkeypatch, tmp_path, files)
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    order = tuple(
        f"{name}::{line[4:].split('(')[0]}"
        for name, source in sorted(files.items())
        for line in source.splitlines()
        if line.startswith("def test_")
    )
    out = _hand_map(toy.target.parent, {"toy_target.py": {"covered": (selected,)}}, tests=order)

    assert _main(monkeypatch, "--map", str(out), "toy_target.py", "covered") == 0

    printed = capsys.readouterr().out
    assert len(toy.calls) >= 2 and "select" not in toy.calls[-1], toy.calls
    assert "QUICK AND FULL DISAGREE" not in printed, printed
    assert "  quick and full disagree: 0" in printed.splitlines(), printed


#: An id that differs between collections, as a non-deterministic parameter would: each
#: collection counts itself in `count.txt` beside the test, so the map's run named
#: `[run0]`, the mutant's selected run collects `[run0]` too, and the confirmation finds
#: `[run1]`, not the id it was given.
_SHIFTING = (
    "from pathlib import Path\n"
    "import pytest\n"
    "from toy_target import covered\n"
    "_SEEN = Path(__file__).with_name('count.txt')\n"
    "_N = int(_SEEN.read_text()) if _SEEN.exists() else 0\n"
    "_SEEN.write_text(str(_N + 1))\n"
    "@pytest.mark.parametrize('n', [_N], ids=[f'run{_N}'])\n"
    "def test_shifts(n):\n"
    "    assert covered() == [1]\n"
)


@pytest.mark.parametrize("neighbor", [True, False], ids=["green-without-it", "collects-nothing"])
def test_a_confirmation_that_did_not_rerun_the_failed_test_is_not_a_catch(
    monkeypatch, tmp_path, neighbor
):
    """The whole-build review's M3. The selected run's failing test is not collected by
    the confirmation, so the confirmation asked it nothing: green on a neighbor alone,
    or nothing collected (exit 5). Neither confirms; the full run decides, and the
    test is listed as not run unmutated."""
    files = {"test_shifts.py": _SHIFTING}
    if neighbor:
        files["test_a_passes.py"] = "def test_passes():\n    pass\n"
    toy = _toy_selected(monkeypatch, tmp_path, files)
    shifting = "test_shifts.py::test_shifts[run0]"
    selection = (("test_a_passes.py::test_passes",) if neighbor else ()) + (shifting,)
    tally = mutate_tool.Tally()

    caught, text = mutate_tool.mutate(
        toy.target, "covered", "[]", limit=60, of=len(selection),
        selection=selection, tally=tally,
    )

    assert len(toy.runs) == 3, (caught, text, toy.calls)
    picked, confirm, final = toy.runs
    assert shifting in picked.ran and picked.failures, picked
    assert shifting not in confirm.ran, confirm
    assert confirm.passed is neighbor and confirm.returncode == (0 if neighbor else 5), confirm
    assert "select" not in toy.calls[2], toy.calls
    assert caught is True and "<- test_shifts.py::test_shifts[run2]" in text, text
    if neighbor:
        assert text.startswith("[full: selected failure not rerun unmutated] "), text
        assert tally.not_independent == [f"covered ({shifting} not run unmutated)"], tally
    else:
        assert tally.not_independent == [f"covered ({shifting} not run unmutated, exit 5)"], tally
    assert tally.count[mutate_tool.SELECTED] == 0, tally.count
    assert tally.count[mutate_tool.FULL_NOT_INDEPENDENT] == 1, tally.count


@pytest.mark.parametrize("green", [True, False], ids=["green", "red"])
def test_restored_runs_one_unmutated_suite_and_fails_on_red(monkeypatch, capsys, green):
    """`--restored`: the one restored suite a job runs after its last module (Q2)."""
    calls = []
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: calls.append("heal"))

    def suite(**kwargs):
        calls.append(kwargs)
        if green:
            return mutate_tool.SuiteRun(True, "10 passed in 1.0s", [], started=10)
        return mutate_tool.SuiteRun(
            False, "1 failed, 9 passed in 1.0s", ["FAILED tests/test_x.py::test_y - boom"]
        )

    monkeypatch.setattr(mutate_tool, "_run_suite", suite)

    assert _main(monkeypatch, "--restored") == (0 if green else 1)

    assert calls[0] == "heal" and len(calls) == 2, calls
    assert calls[1]["timeout"] == mutate_tool.BASELINE_TIMEOUT_SECONDS, calls
    printed = capsys.readouterr().out
    assert "restored: 10 passed" in printed if green else "restored: 1 failed" in printed, printed
    if not green:
        assert "FAILED tests/test_x.py::test_y - boom" in printed, printed


# ---------------------------------------------------------------------------
# A suite that runs away (build E's lost runners, 2026-11-29 to 2026-12-01; `MEMORY_FRACTION`).
# Two mutants held a simulated session paused with nothing to end it, its loop appending a
# frame each pass, and the runner died before the time limit, with no verdict. A run is now
# killed, with everything it started, once its processes hold the cap together, and a mutant's
# run that ran away is caught, saying so. These toys run under `_TOY_CAP`; each hoard stops by
# itself at `_HOARD_CHUNKS` x 4 MB, so a harness that failed to stop one fails its test, as a
# survivor, and never takes the machine.
# ---------------------------------------------------------------------------

_TOY_CAP = 160 * 2**20
_TOY_SAMPLE = 0.1
_HOARD_CHUNKS = 120

_HOARD = (
    "import time\n"
    "def hoard():\n"
    "    kept = []\n"
    f"    for _ in range({_HOARD_CHUNKS}):\n"
    "        kept.append(b'x' * (4 << 20))\n"
    "        time.sleep(0.03)\n"
)

#: Hoards only under the mutation, in pytest's own process.
_HOARDS = (
    "from toy_target import covered\n"
    + _HOARD
    + "def test_hoards():\n"
    "    if covered() != [1]:\n"
    "        hoard()\n"
)

#: Hoards only under the mutation, in a child it starts in a session of its own, so neither
#: pytest's process nor its process group holds the memory; the child then holds it for 30 s,
#: so a child the harness left running is still there to be seen.
_CHILD_HOARDS = (
    "import subprocess, sys\n"
    "from toy_target import covered\n"
    f"HOARD = {_HOARD + 'hoard()' + chr(10) + 'time.sleep(30)' + chr(10)!r}\n"
    "def test_child_hoards():\n"
    "    if covered() == [1]:\n"
    "        return\n"
    "    child = subprocess.Popen([sys.executable, '-c', HOARD], start_new_session=True)\n"
    "    open('child.pid', 'w').write(str(child.pid))\n"
    "    child.wait(timeout=20)\n"
)


@pytest.fixture
def capped(monkeypatch):
    """The toy cap, read every `_TOY_SAMPLE` seconds."""
    monkeypatch.setattr(mutate_tool, "_memory_cap", lambda: _TOY_CAP)
    monkeypatch.setattr(mutate_tool, "SAMPLE_SECONDS", _TOY_SAMPLE)


def _gone(pid: int, within: float = 10.0) -> bool:
    """Whether process `pid` has ended (and been reaped) within `within` seconds."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


def test_a_mutant_whose_suite_runs_away_is_caught_saying_so_long_before_its_limit(
    monkeypatch, tmp_path, capped
):
    """The full run (no map): killed at the cap, not the limit, and caught, naming the test it
    was running -- the line `main` prints as `caught`."""
    toy = _toy_selected(monkeypatch, tmp_path, {"test_hoards.py": _HOARDS})

    caught, text = mutate_tool.mutate(toy.target, "covered", "[]", limit=60, of=1)

    assert toy.calls == [{"timeout": 60, "maxfail": 3}], toy.calls
    assert caught is True, text
    assert text.startswith("the suite failed: the mutant ran away -- ran away after "), text
    assert f"over its cap of {_TOY_CAP // 2**20} MB" in text, text
    assert "running test_hoards.py::test_hoards for " in text, text
    (run,) = toy.runs
    assert run.ran_away and not run.timed_out and not run.passed, run
    assert run.peak > _TOY_CAP, run
    assert run.seconds < 30, run
    assert toy.target.read_text() == _UNMUTATED
    assert not mutate_tool.SENTINEL.exists()


def test_a_selected_run_that_runs_away_is_confirmed_unmutated_and_caught(
    monkeypatch, tmp_path, capped
):
    """Under `--map`: the selected run runs away, its test, run again unmutated, passes under the
    same cap, and the verdict is the selection's, with no full run."""
    toy = _toy_selected(
        monkeypatch, tmp_path, {"test_hoards.py": _HOARDS, "test_other.py": _BYSTANDER}
    )
    chosen = "test_hoards.py::test_hoards"

    caught, text = mutate_tool.mutate(
        toy.target, "covered", "[]", limit=60, of=2, selection=(chosen,)
    )

    assert caught is True, text
    assert text.startswith("[selected 1 of 2] the suite failed: the mutant ran away"), text
    assert len(toy.calls) == 2, toy.calls
    picked, confirm = toy.runs
    assert picked.ran_away and confirm.passed and confirm.ran == (chosen,), toy.runs
    assert toy.target.read_text() == _UNMUTATED


def test_a_runaway_is_summed_over_every_process_the_suite_started_and_all_are_killed(
    monkeypatch, tmp_path, capped
):
    """The memory is a child's, in a session of its own: counted with pytest's, and the child
    killed with it, though neither pytest's process group nor a kill of pytest reaches it."""
    toy = _toy_selected(monkeypatch, tmp_path, {"test_child.py": _CHILD_HOARDS})

    caught, text = mutate_tool.mutate(toy.target, "covered", "[]", limit=60, of=1)

    assert caught is True, text
    assert "ran away" in text and "2 process(es)" in text, text
    child = int((toy.target.parent / "child.pid").read_text())
    assert _gone(child), f"the hoarding child {child} outlived its suite"


def test_a_suite_stopped_at_its_limit_leaves_nothing_it_started_running(monkeypatch, tmp_path):
    """A timeout used to kill pytest alone (`subprocess.run`'s), and a child it started -- a
    display process, a browser -- ran on after it. Now the whole family goes."""
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_child.py").write_text(
        "import subprocess, sys, time\n"
        "def test_child_sleeps():\n"
        "    child = subprocess.Popen(\n"
        f"        [sys.executable, '-c', 'import time; time.sleep({3 * _TOY_SLEEP})'],\n"
        "        start_new_session=True)\n"
        "    open('child.pid', 'w').write(str(child.pid))\n"
        f"    time.sleep({_TOY_SLEEP})\n"
    )
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")

    run = mutate_tool._run_suite(suite, timeout=_TOY_LIMIT)

    assert run.timed_out and not run.ran_away, run
    child = int((suite / "child.pid").read_text())
    assert _gone(child), f"the child {child} outlived its suite's timeout"


def test_the_baseline_line_prints_its_peak_beside_the_cap(monkeypatch, tmp_path, capsys):
    """How far the unmutated suite runs below the cap is measured on every sweep's machine:
    the baseline's line says what its run held at most, and the cap."""
    target = tmp_path / "module.py"
    target.write_text(_UNMUTATED)
    monkeypatch.setattr(mutate_tool, "SENTINEL", tmp_path / "sentinel.json")
    monkeypatch.setattr(mutate_tool, "_clear_pycache", lambda: None)
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    monkeypatch.setattr(mutate_tool, "_memory_cap", lambda: 8192 * 2**20)

    def suite(**kwargs):
        mutated = target.read_text() != _UNMUTATED
        return mutate_tool.SuiteRun(
            not mutated, "1 failed in 0.1s" if mutated else "1 passed in 0.1s", [], started=1,
            peak=3679 * 2**20,
        )

    monkeypatch.setattr(mutate_tool, "_run_suite", suite)

    assert _main(monkeypatch, str(target), "covered") == 0

    baseline = next(
        line for line in capsys.readouterr().out.splitlines() if line.startswith("baseline:")
    )
    assert "1 passed in 0.1s; at most 3679 MB resident, of a 8192 MB cap" in baseline, baseline


# ---------------------------------------------------------------------------
# A map from another tree (the PI's CI savings of 2026-12-07, "Reuse a nightly coverage
# map"): `--adopt-map` runs this tree's own baseline and borrows only the selections. **A
# stale map must never cause a wrong caught; it can only cost time.** Driven end to end on
# toy suites, as above: the map is written by hand for an older tree, adopted for this one,
# and swept through `main`.
# ---------------------------------------------------------------------------


def _stale(out: Path) -> Path:
    """`out`, a map `_hand_map` wrote for this tree, made a map of another (older) tree."""
    record = json.loads(out.read_text())
    record["tree"] = "0" * 64
    out.write_text(json.dumps(record))
    return out


def test_an_adopted_map_takes_this_trees_hash_and_baseline_and_keeps_the_selections(
    monkeypatch, tmp_path, capsys
):
    """`adopt_map`: one plain suite of this tree (no coverage, no selection), and the map
    written as one of this tree, its run's summary, seconds and count, the source's tests,
    selections and test times, and the source's tree named as where they came from; the
    real `load_map` then accepts it here, which it refused before."""
    toy = _toy_selected(
        monkeypatch, tmp_path, {"test_reaches.py": _REACHES, "test_other.py": _BYSTANDER}
    )
    suite = toy.target.parent
    old = _stale(_hand_map(
        suite, {"toy_target.py": {"covered": ("test_reaches.py::test_uses",)}},
        tests=("test_gone.py::test_was", "test_reaches.py::test_uses"), took=(7.0, 9.0),
    ))
    with pytest.raises(SystemExit, match="rebuild it with --build-map"):
        mutate_tool.load_map(old, suite)
    out = tmp_path / "adopted.json"

    made = mutate_tool.adopt_map(old, out, suite)

    assert toy.calls == [{"timeout": mutate_tool.BASELINE_TIMEOUT_SECONDS}], toy.calls
    (baseline,) = toy.runs
    assert made == mutate_tool.load_map(out, suite)
    assert made.tree == mutate_tool.tree_hash(suite) and made.adopted == "0" * 64, made
    assert (made.summary, made.seconds, made.started) == (
        baseline.summary, baseline.seconds, baseline.started
    ), made
    assert made.started == 2 and made.summary.startswith("2 passed"), made
    assert made.tests == ("test_gone.py::test_was", "test_reaches.py::test_uses")
    assert made.took == (7.0, 9.0)
    assert made.tests_for("toy_target.py", "covered") == ("test_reaches.py::test_uses",)
    assert capsys.readouterr().out.startswith(f"map: adopted from tree {'0' * 12} (2 tests ")
    # Adopting an adopted map names the tree the selections came from, not the one between.
    again = mutate_tool.adopt_map(out, tmp_path / "again.json", suite)
    assert again.adopted == "0" * 64, again


def test_a_red_tree_refuses_to_adopt_a_map_and_writes_none(monkeypatch, tmp_path):
    """The adopted map's baseline is this tree's own run, so it is held to a baseline's
    rules: red, it is refused naming the test, and nothing is written."""
    toy = _toy_selected(
        monkeypatch, tmp_path, {"test_red.py": "def test_red():\n    assert False\n"}
    )
    old = _stale(_hand_map(toy.target.parent, {}, tests=("test_red.py::test_red",)))
    out = tmp_path / "adopted.json"

    with pytest.raises(SystemExit, match="(?s)suite is not green to begin with:.*test_red"):
        mutate_tool.adopt_map(old, out, toy.target.parent)

    assert not out.exists()


#: What an older tree's map can say of `covered` that is wrong on this tree: each names
#: tests as that tree had them, and this tree's files are what the sweep finds.
_STALE_SELECTIONS = {
    # The selected test's file is gone from this tree.
    "file-gone": (
        {"test_other.py": _BYSTANDER},
        ("test_gone.py::test_uses",),
        ("test_gone.py::test_uses",),
    ),
    # The file is here, the test was renamed: nothing by that id is collected.
    "test-renamed": (
        {"test_kept.py": _BYSTANDER},
        ("test_kept.py::test_uses",),
        ("test_kept.py::test_uses",),
    ),
    # The test is here and no longer reaches `covered`: it passes under the mutant.
    "no-longer-reaches": (
        {"test_kept.py": _BYSTANDER},
        ("test_kept.py::test_bystander",),
        ("test_kept.py::test_bystander",),
    ),
    # The test is here and fails on its own, unmutated, in its selected order.
    "fails-on-its-own": (
        {"state.py": _ORDER_STATE, "test_order.py": _ORDER_TESTS},
        ("test_order.py::test_needs",),
        ("test_order.py::test_sets", "test_order.py::test_needs"),
    ),
}


@pytest.mark.parametrize(
    ("reaching", "verb", "status"),
    [({}, "SURVIVED", 1), ({"test_reaches.py": _REACHES}, "caught", 0)],
    ids=["nothing-on-this-tree-reaches-it", "an-unselected-test-reaches-it"],
)
@pytest.mark.parametrize("stale", list(_STALE_SELECTIONS))
def test_a_stale_maps_wrong_selection_never_makes_a_catch_and_the_full_suite_decides(
    monkeypatch, tmp_path, capsys, stale, reaching, verb, status
):
    """**The proof the PI asked for.** A map of an older tree selects, for `covered`, a
    test that on this tree is gone, renamed, no longer reaching it, or failing on its own.
    Adopted (this tree's baseline green) and swept through `main`, the verdict is the full
    suite's on this tree in every case: `SURVIVED` when nothing on this tree catches the
    mutant -- never `caught` -- and caught with a `full` tag when a test the stale map did
    not select catches it. The selection cost a run, and decided nothing."""
    files, selected, tests = _STALE_SELECTIONS[stale]
    toy = _toy_selected(monkeypatch, tmp_path, {**files, **reaching})
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    old = _stale(_hand_map(
        toy.target.parent, {"toy_target.py": {"covered": selected}}, tests=tests
    ))
    adopted = tmp_path / "adopted.json"
    mutate_tool.adopt_map(old, adopted, toy.target.parent)

    assert _main(monkeypatch, "--map", str(adopted), "toy_target.py", "covered") == status

    printed = capsys.readouterr().out
    line = _verdict_line(printed, "covered")
    assert line.startswith(f"  {verb:9} covered "), printed
    assert "[selected " not in line, line
    assert "[full" in line, line
    assert ("NOT COVERED: covered" in printed) is (verb == "SURVIVED"), printed
    if reaching:
        assert line.endswith("<- test_reaches.py::test_uses"), line
    # The last run was the full suite, as a run without a map has it.
    assert toy.calls[-1] == {"timeout": mutate_tool._mutant_limit(toy.runs[0].seconds),
                             "maxfail": 3}, toy.calls
    assert toy.target.read_text() == _UNMUTATED


def test_a_stale_map_that_still_names_the_right_test_catches_without_the_full_suite(
    monkeypatch, tmp_path, capsys
):
    """What reuse is for: an older tree's map whose test still reaches the function catches
    its mutant in the selected run, confirmed unmutated, and the full suite never runs --
    three runs in all (this tree's baseline, the selected run, its confirmation). The
    baseline line says the run was this tree's and where the selections came from."""
    toy = _toy_selected(
        monkeypatch, tmp_path, {"test_reaches.py": _REACHES, "test_other.py": _BYSTANDER}
    )
    monkeypatch.setattr(mutate_tool, "_restore_any_interrupted_run", lambda: None)
    chosen = "test_reaches.py::test_uses"
    old = _stale(_hand_map(toy.target.parent, {"toy_target.py": {"covered": (chosen,)}},
                           tests=(chosen,)))
    adopted = tmp_path / "adopted.json"
    mutate_tool.adopt_map(old, adopted, toy.target.parent)

    assert _main(monkeypatch, "--map", str(adopted), "toy_target.py", "covered") == 0

    printed = capsys.readouterr().out
    assert "[selected 1 of 2]" in _verdict_line(printed, "covered"), printed
    assert [len(call.get("select", ())) for call in toy.calls] == [0, 1, 1], toy.calls
    baseline = next(line for line in printed.splitlines() if line.startswith("baseline:"))
    assert f"(this tree's own run, " in baseline, baseline
    assert f"selections from the map of tree {'0' * 12})" in baseline, baseline


def test_adopt_map_takes_nothing_else(monkeypatch, tmp_path):
    for extra in (["--all"], ["wl_xcon/toy.py"], ["--map", "m.json"], ["--build-map", "b.json"]):
        with pytest.raises(SystemExit, match="--adopt-map runs a baseline and writes a map"):
            _main(monkeypatch, "--adopt-map", "a.json", "b.json", *extra)
    with pytest.raises(SystemExit, match="--restored runs the unmutated suite alone"):
        _main(monkeypatch, "--restored", "--adopt-map", "a.json", "b.json")
