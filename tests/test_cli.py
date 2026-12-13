"""`wlx`, the guardrail's only invocable form.

The checks existed only inside tests until this existed. A guardrail nobody can run
against a file is a test, not a guardrail -- so its exit codes are the contract, and
these assert them.

**`wlx console` is the reason Task 6 of the p4d1 slice exists.** CLAUDE.md: "a safety
component ships with its consumer, or its absence fails." `ZmqLink`/`ZmqConsole`
(`tests/test_link.py`) proved the transport talks to itself; nothing until this file
proved a person could actually run `wlx run --link` and attach `wlx console` to it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

# Autouse: every `ZmqLink`/`ZmqConsole` built here, `main()`'s own included, has its
# context destroyed at teardown without `close()` (`tests/_zmq_release.py`).
from _ports import endpoints as free_endpoints
from _rig import PATH as RIG_FILE, naming
from _zmq_release import _every_zmq_context_released  # noqa: F401
from _frames import idle
from _calibrations import BACKGROUND, OBSERVER, PRIMARIES
import _sessions
from wl_xcon import cli
from wl_xcon import link as _link
from wl_xcon.actor import Box
from wl_xcon.bounds import Exceeded
from wl_xcon.cli import (
    _RETURN_PROMPT,
    _hours_minutes,
    _load_rig,
    _time_of_day,
    _wall_clock_time,
    main,
    render,
)
from wl_xcon.findings import NOT_RECORDING, SESSION_KINDS, Finding
from wl_xcon.link import (
    SCHEMA,
    Control,
    Counts,
    Drawn,
    ParamRow,
    Performance,
    Preflight,
    PreflightItem,
    Question,
    Refused,
    ScheduledStop,
    SetParameter,
    Staged,
    Stop,
    Stranded,
    Telemetry,
    WarningRow,
    ZmqConsole,
    ZmqLink,
    decode,
    encode,
)
from wl_xcon.warnlist import HEAD_FREE

TASKS = "tasks"
GOOD = f"{TASKS}/fixation_detection.py"
ALLOCATION = f"{TASKS}/allocation.py"
BOUNDS = f"{TASKS}/reference_bounds.py"

#: Every `--set` this fixation task needs to run headless, factored out once
#: rather than repeated in every `run`/console-link test that has to launch one.
_TASK_SETS = [
    "--set", "fix_acquisition=4.0",
    "--set", "fix_hold=0.3",
    "--set", "response_deadline=0.6",
    "--set", "target_hold=0.2",
    "--set", "fix_window=2.0",
    "--set", "target_window=3.0",
    "--set", "target_x=10.0",
]


#: **Ruling 10** (P4d-2a final review): the trials a `wlx run` session in this file
#: may run, per trial it declared plus a flat allowance, before it is failed as one
#: that cannot finish. Measured on this suite, 2026-09-26: no test here runs more
#: than 227 trials, and each runs its declared count except the linked-console one,
#: which declares 5,000 and is stopped by its console after about 200.
TRIALS_PER_DECLARED = 10
TRIAL_ALLOWANCE = 1_000


@pytest.fixture(autouse=True)
def _a_session_that_cannot_finish_fails_instead_of_running_on(monkeypatch):
    """**Ruling 10.** A `wlx run` session here reaches its out-of-cage ceiling only
    in real time, since every welfare duration moved to the wall (P4d-2a spec §10) --
    ten minutes for `tasks/reference_bounds.py`, eight hours for `_far_bounds`. So a
    mutant that stops sessions finishing (`scheduler.record` neutered) left 25 tests
    here running until the mutation harness killed the suite at 300 s, and it read
    `timed out`: the harness noticing, not a test.

    This wraps `taskd.run_trial` and raises once a session has run
    `TRIALS_PER_DECLARED` times its declared trials plus `TRIAL_ALLOWANCE` -- far
    past anything a working one runs here, and about a second of trials for the
    stuck ones. **Scaled to the session rather than one fixed count**: a fixed ten
    thousand cost about 6.5 s per stuck test on this host (a scratch measurement, not
    a claim about this system), and thirty such tests would put the whole mutated
    suite near the harness's limit again. `Session.run` is wrapped only to read how
    many trials the session declared. The anchored clock stays under test, and
    `conftest.py` is untouched, so the mutation gate does not escalate to a full
    sweep for it.
    """
    from wl_xcon import taskd

    real_run, real_trial = taskd.Session.run, taskd.run_trial
    left: list = [None]

    def run(self):
        left[0] = TRIALS_PER_DECLARED * self.spec.trials + TRIAL_ALLOWANCE
        return real_run(self)

    def run_trial(*args, **kwargs):
        if left[0] is not None:
            left[0] -= 1
            if left[0] < 0:
                raise RuntimeError(
                    "this session has run more trials than its budget "
                    "(tests/test_cli.py, Ruling 10): its scheduler is not finishing"
                )
        return real_trial(*args, **kwargs)

    monkeypatch.setattr(taskd.Session, "run", run)
    monkeypatch.setattr(taskd, "run_trial", run_trial)


def test_a_clean_task_exits_zero(capsys):
    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION]) == 0
    assert ("1 warning(s), each accepted only in the session kinds it names: the task loads"
            in capsys.readouterr().out)


@pytest.mark.parametrize("load", ["task", "settings", "bounds"])
def test_a_file_rewritten_in_the_same_second_at_the_same_size_loads_as_rewritten(
        tmp_path, monkeypatch, load):
    """A task (or settings) file is read from its source each time it is loaded, never from a
    bytecode cache: Python's cache trusts the source's size and its modification time in whole
    seconds, so a file rewritten at the same size within the second ran as it was before on Linux
    (CI's run 42473964496, `test_start_block`'s "task edited"). Bytecode writing is on here, as it
    is on a rig, and the rewrite keeps the old size and modification time. Nothing is written
    beside the file either."""
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    if load == "task":
        path = tmp_path / "search.py"
        path.write_text(Path(f"{TASKS}/visual_search.py").read_text())
        before, after = "start=40.0", "start=41.0"
        read = lambda: next(p.start for p in cli._load_task(path).structures["search"].params
                            if p.name == "fix_luminance")
        was, now = 40.0, 41.0
    elif load == "settings":
        path = tmp_path / "settings.py"
        path.write_text("VALUE = 40\n")
        before, after = "40", "41"
        read = lambda: cli._load_named(path, "VALUE")
        was, now = 40, 41
    else:
        # The animal's limits file, welfare-listed `_load_bounds` (the PI, 2026-11-08: "Approve
        # the fix"): a correct trial's reward rewritten, as a script might, at the same size.
        path = tmp_path / "bounds.py"
        path.write_text(Path(f"{TASKS}/reference_bounds.py").read_text())
        before, after = "Ceiling(value=0.05,", "Ceiling(value=0.04,"
        read = lambda: cli._load_bounds(path).ceilings["reward_correct"].value
        was, now = 0.05, 0.04
    assert read() == was
    held = path.stat()
    path.write_text(path.read_text().replace(before, after))
    os.utime(path, ns=(held.st_atime_ns, held.st_mtime_ns))
    assert path.stat().st_size == held.st_size

    assert read() == now
    assert not (tmp_path / "__pycache__").exists()


def test_the_installed_command_can_load_the_test_rig(tmp_path):
    """The in-process suite gets `tasks/` from pytest's `pythonpath`; the installed
    `wlx` does not ship it and a console script does not put the working directory on
    `sys.path`. `-P` reproduces that, so a rig file that imports `tasks` fails here as
    it does at the bench (final review of direct view part 2, item 1)."""
    root = Path(__file__).resolve().parents[1]
    # `wl_xcon` alone on the path, as an installed package is: putting the repository
    # root there would also hand the child `tasks/`, which is what is being tested.
    (tmp_path / "wl_xcon").symlink_to(root / "wl_xcon", target_is_directory=True)
    done = subprocess.run(
        [
            sys.executable,
            "-P",
            "-c",
            "import sys; from wl_xcon.cli import main; sys.exit(main(sys.argv[1:]))",
            "check", GOOD, "--allocation", ALLOCATION, "--rig", RIG_FILE,
        ],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert done.returncode == 0, done.stderr
    assert "1 warning(s), each accepted only in the session kinds it names: the task loads" in done.stdout


def test_a_task_with_a_blocking_finding_exits_one(tmp_path, capsys):
    """Exit status is the contract: whatever loads a task on a rig, or in CI, has
    to be able to refuse it without parsing prose."""
    bad = tmp_path / "bad_task.py"
    bad.write_text(
        "from wl_xcon.task import NO_CHOICE, After, On, Outcome, ReactionTime, State, Task, Trial\n"
        "t = Trial(start='a', states=[\n"
        "    State('a', go=[On(After(1.0), Outcome.CORRECT)]),\n"
        "    State('orphan', go=[On(After(1.0), Outcome.CORRECT)]),\n"
        "    State('trap', go=[On(After(1.0), 'trap')]),\n"
        "])\n"
        "TASK = Task({'t': t}, default='t', choice=NO_CHOICE,\n"
        "            reaction_time=ReactionTime('a', (Outcome.CORRECT,), 'the wait'))\n"
    )

    assert main(["check", str(bad), "--rig", RIG_FILE]) == 1
    out = capsys.readouterr().out
    assert "refused  no-outcome-path" in out
    # Dead code is a review note (XC-352's A7): shown, refusing nothing.
    assert "review   unreachable-state" in out


def test_an_unallocated_code_is_refused_without_an_allocation(capsys):
    """The default allocation has no task events on purpose. A task emitting any
    code fails until a real allocation is loaded, which is correct for a project
    whose whole guardrail is that codes come from elsewhere."""
    assert main(["check", GOOD, "--rig", RIG_FILE]) == 1
    assert "unallocated-code" in capsys.readouterr().out


def test_wlx_check_marks_a_warning_with_the_kinds_it_is_accepted_in(capsys):
    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION, "--view", "direct"]) == 0

    out = capsys.readouterr().out
    assert "calibration: srgb-standard (the sRGB standard, measured by nobody)" in out
    assert "warning  contrast-on-default" in out
    assert "(accepted in training, piloting, recording)" in out


def test_wlx_check_reads_the_task_file_for_a_position_built_from_cos_and_sin(
        tmp_path, capsys):
    """The PI, 2026-10-19: "the load check warns where a task computes a position as e·cosθ
    itself". `wlx check` reads the file it loaded with the parser and says so, a warning in every
    kind, naming the line and `Polar`."""
    source = Path(GOOD).read_text(encoding="utf-8").replace(
        'FIX = Stimulus("fix", at=(0.0, 0.0),', 'FIX = Stimulus("fix", at=(math.cos(0.0) - 1.0, 0.0),')
    path = tmp_path / "computed.py"
    path.write_text("import math\n" + source, encoding="utf-8")

    assert main(["check", str(path), "--rig", RIG_FILE, "--allocation", ALLOCATION,
                 "--view", "direct"]) == 0

    out = capsys.readouterr().out
    assert "warning  computed-position" in out and "Polar(eccentricity, direction)" in out


@pytest.mark.parametrize("kind, code", [("training", 0), ("piloting", 0), ("recording", 1)])
def test_wlx_check_for_a_kind_refuses_a_warning_that_kind_does_not_accept(kind, code, monkeypatch):
    """No finding is accepted in fewer kinds since COL-02's revision (the PI, 2026-10-11), so a
    stand-in is; the reference task checks clean in every kind (below)."""
    monkeypatch.setattr(cli, "check_task", lambda *a, **k: [Finding(
        "color-on-default", "names colors", blocking=False, accepted_in=NOT_RECORDING)])
    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION, "--view", "direct",
                 "--kind", kind]) == code


@pytest.mark.parametrize("kind", ["training", "piloting", "recording"])
def test_wlx_check_passes_the_reference_task_on_the_default_in_every_kind(kind):
    """COL-02, revised (the PI, 2026-10-11, XC-352's A21): a warning in recording too."""
    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION, "--view", "direct",
                 "--kind", kind]) == 0


def test_wlx_check_checks_on_the_default_when_the_record_will_not_load_saying_why(tmp_path, capsys):
    """XC-352's E1 (the PI, 2026-10-11): the default stands in for a record that will not load,
    with a warning saying why, and the task is checked against it."""
    (tmp_path / "cal.json").write_text("{")
    rig = naming(tmp_path / "rig", str(tmp_path / "cal.json"))

    assert main(["check", GOOD, "--rig", str(rig), "--allocation", ALLOCATION, "--view", "direct"]) == 0

    out = capsys.readouterr().out
    assert "calibration: srgb-standard (the sRGB standard, measured by nobody)" in out
    assert "warning  calibration record" in out and "not JSON" in out


def test_wlx_check_and_wlx_run_fall_back_for_a_rig_whose_calibration_is_no_path(tmp_path, capsys):
    """The final review's row 13 (Task 6's minor): a rig whose calibration is no record's path
    (`calibration=3`) still stopped `wlx check` and `wlx run`, while `wlx taskd` ran its sessions
    on the default in its place with E1's warning. The three agree now (the PI, 2026-10-11,
    XC-352's E1: "fall back to the default with a warning"): the warning quotes why, and says the
    default runs until the rig's calibration is repaired."""
    rig = str(naming(tmp_path / "rig", 3))

    assert main(["check", GOOD, "--rig", rig, "--allocation", ALLOCATION, "--view", "direct"]) == 0
    out = capsys.readouterr().out
    assert "calibration: srgb-standard (the sRGB standard, measured by nobody)" in out
    assert "warning  calibration record" in out and "the path of a calibration record" in out
    assert "until the rig's calibration is repaired and read again" in out
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index(RIG_FILE)] = rig

    assert _main_uninterrupted(argv) == 0
    folder = tmp_path / "2027-01-14_01" / "xcon"
    codes = [json.loads(line)["code"] for line in (folder / "warnings.jsonl").read_text().splitlines()]
    assert codes[:2] == ["calibration record", "default calibration"]


def _dated_after_today(tmp_path) -> str:
    """A rig naming a calibration record measured two days from now: its date or the host's
    clock is wrong, a warning every kind accepts since XC-352's E2 (the PI, 2026-10-11), where
    the engine B plan's call 20 had no kind accept it."""
    record = tmp_path / "cal.json"
    record.write_text(json.dumps({
        "id": "rig1", "measured_on": (datetime.now() + timedelta(days=2)).date().isoformat(),
        "observer": OBSERVER, "primaries": PRIMARIES, "background": BACKGROUND,
        "transfer": {c: [[0.0, 0.0], [1.0, 1.0]] for c in ("red", "green", "blue")},
    }))
    return str(naming(tmp_path / "rig", str(record)))


def test_wlx_check_for_a_kind_lists_the_calibrations_own_warnings(capsys):
    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION, "--view", "direct",
                 "--kind", "training"]) == 0

    out = capsys.readouterr().out
    assert "warning  default calibration" in out and "(accepted in training, piloting, recording)" in out
    assert "2 warning(s), each accepted only in the session kinds it names: the task loads" in out


def test_wlx_check_says_no_findings_only_when_it_said_no_warning_either(monkeypatch, capsys):
    """The engine B final review: a task with no findings, checked for a kind on the default
    calibration, said "1 warning(s) ... the task loads" and then "no findings"."""
    monkeypatch.setattr(cli, "check_task", lambda *a, **k: [])
    argv = ["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION, "--view", "direct"]

    assert main([*argv, "--kind", "recording"]) == 0
    out = capsys.readouterr().out
    assert "\n1 warning(s), each accepted only in the session kinds it names: the task loads" in out
    assert "no findings" not in out
    assert main(argv) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "no findings"


@pytest.mark.parametrize("kind", SESSION_KINDS)
def test_wlx_check_for_a_kind_warns_of_a_calibration_dated_after_today(kind, tmp_path, capsys):
    """XC-352's E2 (the PI, 2026-10-11): a warning in every kind, as `wlx run` lists it."""
    assert main(["check", GOOD, "--rig", _dated_after_today(tmp_path), "--allocation", ALLOCATION,
                 "--view", "direct", "--kind", kind]) == 0

    out = capsys.readouterr().out
    assert "warning  calibration age" in out and "check this host's clock" in out


def test_wlx_check_says_a_findings_sentence_through_the_terminal_guard(monkeypatch, capsys):
    """A finding's sentence quotes the task it was found in, so it reaches the terminal as
    `render` sends wire text: through `_printable`."""
    monkeypatch.setattr(cli, "check_task", lambda *a, **k: [Finding(
        "contrast-on-default", "forged\x1b[2J\nrefused  nothing", blocking=False,
        accepted_in=("training",))])

    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION, "--view", "direct"]) == 0

    out = capsys.readouterr().out
    assert "forged\ufffd[2J\ufffdrefused  nothing" in out and "\x1b" not in out


def _either_task(tmp_path, reach: float) -> str:
    """`fixation_detection` declared for either setup, its target reaching `reach`° along each
    axis."""
    text = Path("tasks/fixation_detection.py").read_text(encoding="utf-8")
    written_for = 'view="direct"'
    across = 'Param("target_x", unit="deg", start=10.0)'
    up = 'Param("target_y", unit="deg", start=0.0)'
    assert text.count(written_for) == 1 and text.count(across) == 1 and text.count(up) == 1
    text = text.replace(written_for, 'view="either"').replace(
        across, f'Param("target_x", unit="deg", low={-reach}, high={reach}, start=10.0)'
    ).replace(up, f'Param("target_y", unit="deg", low={-reach}, high={reach}, start=0.0)')
    # One file per reach: two files of the same name, size and second share a bytecode
    # cache entry, and the second would silently load the first's task.
    path = tmp_path / f"either_detection_{abs(reach):g}.py"
    path.write_text(text, encoding="utf-8")
    return str(path)


def _bad_settings(tmp_path) -> Path:
    """A settings file whose object refuses its own value as it is built."""
    bad = tmp_path / "zero.py"
    bad.write_text(
        "from wl_xcon.geometry import SubjectSettings\n"
        "SETTINGS = SubjectSettings(subject='testmonk', half_ipd_cm=0.0)\n",
        encoding="utf-8",
    )
    return bad


def test_wlx_check_says_a_rig_file_of_an_older_shape_in_a_sentence(tmp_path):
    """A rig file written before `half_ipd_range_cm` existed fails as a `TypeError`
    while it runs: a refusal sentence, not a traceback (final review, item 2)."""
    old = tmp_path / "old_rig.py"
    old.write_text("from wl_xcon.geometry import Rig\nRIG = Rig()\n", encoding="utf-8")

    with pytest.raises(SystemExit) as refused:
        main(["check", GOOD, "--rig", str(old), "--allocation", ALLOCATION])

    assert str(refused.value).startswith("refused:")


def test_wlx_check_refuses_a_task_whose_view_it_does_not_know(tmp_path, capsys):
    """No setup is named for such a task, so there is no geometry to loop over. The
    check must still run once without one: dropping that would print "no findings" for
    a task that was never checked (final review, item 3)."""
    text = Path(GOOD).read_text(encoding="utf-8")
    assert text.count('view="direct"') == 1
    sideways = tmp_path / "sideways.py"
    sideways.write_text(text.replace('view="direct"', 'view="sideways"'), encoding="utf-8")

    assert main(["check", str(sideways), "--rig", RIG_FILE, "--allocation", ALLOCATION]) == 1
    out = capsys.readouterr().out
    assert "unknown-view" in out
    assert "no findings" not in out


def test_wlx_check_warns_of_settings_that_a_direct_view_check_ignores(capsys):
    """`--subject-settings` holds the stereoscope's half-IPD. Given with `--view direct` it is
    read by nothing, which a warning says (XC-352's H4; the PI, 2026-10-11), as `wlx run`'s does."""
    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION,
                 "--view", "direct", "--subject-settings", "tasks/reference_subject.py"]) == 0

    out = capsys.readouterr().out
    assert "warning  settings not read" in out and "direct view reads nothing from it" in out


def test_wlx_check_warns_of_a_half_ipd_outside_the_drawn_optics(tmp_path, capsys):
    """XC-352's C7 (the PI, 2026-10-11: "outside the drawn optics, extrapolated"), through `wlx
    check` (Task 7's review, M2: only `wlx run`'s path was tested): settings whose half-IPD is
    outside the 1.5-1.9 cm the stereoscope is drawn for check the task against that animal's
    field, extrapolated, with the warning that says so."""
    wide = tmp_path / "wide.py"
    wide.write_text(
        "from wl_xcon.geometry import SubjectSettings\n"
        "SETTINGS = SubjectSettings(subject='testmonk', half_ipd_cm=2.0)\n",
        encoding="utf-8",
    )

    assert main(["check", _either_task(tmp_path, 10.0), "--rig", RIG_FILE, "--allocation",
                 ALLOCATION, "--view", "stereoscope", "--subject-settings", str(wide)]) == 0

    out = capsys.readouterr().out
    assert "checked against: the stereoscope, half-IPD 2.00 cm" in out
    assert "warning  half-IPD outside the optics" in out and "extrapolated" in out


def test_wlx_check_of_an_either_task_on_an_unmeasured_direct_view_points_at_the_other(tmp_path):
    """The whole check is refused, correctly, since the direct view cannot exist. The
    sentence also says which setup can still be checked (final review, item 7)."""
    with pytest.raises(SystemExit) as refused:
        main(["check", _either_task(tmp_path, 10.0), "--rig", "tasks/rig.py",
              "--allocation", ALLOCATION])

    assert str(refused.value).startswith("refused:")
    assert "--view stereoscope" in str(refused.value)


def test_wlx_run_says_which_setup_it_is_holding_the_session_to(tmp_path, capsys):
    """Without `--link` the setup was shown nowhere on the terminal (final review,
    item 6)."""
    assert main(_run_args(tmp_path, "--out-of-cage-at", _hhmm())) == 0

    assert "  setup: direct view" in capsys.readouterr().out.splitlines()


def test_wlx_run_says_the_calibration_and_every_warning_its_flag_accepts(tmp_path, capsys):
    """The final review's row 16 (Task 6's minor): `wlx run --accept-warnings` said the setup
    alone, so the calibration a session ran on and the warnings the flag accepted were said
    nowhere at the terminal, where XC-353's rule is that a warning is shown whole before it is
    accepted. Each is said, the calibration as `wlx check` says it, and each warning whole, the
    ones `warnings.jsonl` records, in its order."""
    assert main(_run_args(tmp_path, "--out-of-cage-at", _hhmm())) == 0

    out = capsys.readouterr().out.splitlines()
    rows = [json.loads(line) for line in (
        tmp_path / "2027-01-14_01" / "xcon" / "warnings.jsonl").read_text().splitlines()]
    assert "  calibration: srgb-standard (the sRGB standard, measured by nobody)" in out
    assert [line for line in out if line.startswith("  warning accepted: ")] == [
        f"  warning accepted: {row['code']}: {row['detail']}" for row in rows]
    # And no limit with no reason: each bound the reference task keeps is impossible or decided,
    # with its reason (`unexplained-limit`; the console settings plan's Task 5).
    assert [row["code"] for row in rows] == ["default calibration", "contrast-on-default"]


def test_wlx_run_accepts_and_records_a_position_its_task_file_computes_from_cos_and_sin(tmp_path):
    """`wlx run` reads the file it loads as `wlx check` does (the PI, 2026-10-19): a position built
    from `cos` and `sin` is a warning its flag accepts, recorded in `warnings.jsonl` with the
    rest."""
    source = Path("tasks/fixation_detection.py").read_text(encoding="utf-8").replace(
        'FIX = Stimulus("fix", at=(0.0, 0.0),', 'FIX = Stimulus("fix", at=(math.cos(0.0) - 1.0, 0.0),')
    path = tmp_path / "computed.py"
    path.write_text("import math\n" + source, encoding="utf-8")
    argv = [str(path) if a == "tasks/fixation_detection.py" else a
            for a in _run_args(tmp_path, "--out-of-cage-at", _hhmm())]

    assert main(argv) == 0

    rows = [json.loads(line) for line in
            (tmp_path / "2027-01-14_01" / "xcon" / "warnings.jsonl").read_text().splitlines()]
    assert "computed-position" in [row["code"] for row in rows]


def test_wlx_run_says_a_settings_file_that_refuses_itself_in_a_sentence(tmp_path):
    """A settings object refuses bad values as the file builds it: that is a refusal
    sentence, not a traceback, and nothing is recorded."""
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--subject-settings", str(_bad_settings(tmp_path)))
    argv[argv.index("direct")] = "stereoscope"

    with pytest.raises(SystemExit) as refused:
        main(argv)

    assert str(refused.value).startswith("refused:")
    assert "not a half-IPD" in str(refused.value)
    assert not (tmp_path / "2027-01-14_01").exists()


def test_wlx_check_says_a_settings_file_that_refuses_itself_in_a_sentence(tmp_path):
    with pytest.raises(SystemExit) as refused:
        main(["check", GOOD, "--rig", RIG_FILE, "--view", "stereoscope",
              "--subject-settings", str(_bad_settings(tmp_path))])

    assert str(refused.value).startswith("refused:")
    assert "not a half-IPD" in str(refused.value)


def test_wlx_check_needs_the_rigs_settings(capsys):
    """Check 8 holds a task to the field the rig shows. A check with no field is one
    that did not run, so `--rig` is required rather than defaulted."""
    with pytest.raises(SystemExit) as exited:
        main(["check", GOOD])
    assert exited.value.code == 2
    assert "--rig" in capsys.readouterr().err


def test_wlx_check_holds_an_either_task_to_every_setup(tmp_path, capsys):
    """Without `--view`, every setup the task allows (direct-view spec §8). ±16° fits
    direct view and not the stereoscope's ±12° mask, so an either-task reaching it is
    refused, and one reaching 10° passes both."""
    assert main(["check", _either_task(tmp_path, 16.0), "--rig", RIG_FILE, "--allocation", ALLOCATION]) == 1
    out = capsys.readouterr().out
    assert "checked against: direct view" in out
    assert "stimulus-off-screen" in out and "stereoscope field" in out

    assert main(["check", _either_task(tmp_path, 10.0), "--rig", RIG_FILE, "--allocation", ALLOCATION]) == 0


def test_wlx_check_view_checks_one_setup(tmp_path, capsys):
    wide = _either_task(tmp_path, 16.0)

    assert main(["check", wide, "--rig", RIG_FILE, "--allocation", ALLOCATION, "--view", "direct"]) == 0
    # The task starts at 10°, which the stereoscope's mask shows: only its mismatch is said. The
    # ±16° it reached before the PI took the range away (2026-11-16) is a value it is refused at.
    assert main(["check", wide, "--rig", RIG_FILE, "--allocation", ALLOCATION, "--view",
                 "stereoscope"]) == 1
    assert "stimulus-off-screen" in capsys.readouterr().out
    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION, "--view", "stereoscope"]) == 0
    assert "wrong-setup" in capsys.readouterr().out


def test_wlx_check_on_the_stereoscope_checks_both_ends_of_the_rigs_range(tmp_path, capsys):
    """With no animal named, both ends of the half-IPDs the rig is built for, so a task
    that passes, passes for every animal it could run on."""
    main(["check", _either_task(tmp_path, 10.0), "--rig", RIG_FILE, "--view", "stereoscope"])
    out = capsys.readouterr().out
    assert "checked against: the stereoscope, half-IPD 1.50 cm" in out
    assert "checked against: the stereoscope, half-IPD 1.90 cm" in out

    main(
        [
            "check", _either_task(tmp_path, 10.0), "--rig", RIG_FILE,
            "--view", "stereoscope", "--subject-settings", "tasks/reference_subject.py",
        ]
    )
    out = capsys.readouterr().out
    assert "half-IPD 1.60 cm" in out and "1.50" not in out


def test_wlx_check_refuses_direct_view_on_a_rig_whose_housings_are_unmeasured():
    """Review Focus 2: `tasks/rig.py`'s direct view refuses to exist until the housings
    are measured, and says so as a sentence."""
    with pytest.raises(SystemExit) as exited:
        main(["check", GOOD, "--rig", "tasks/rig.py"])
    assert str(exited.value).startswith("refused: direct view's field excludes")


def test_a_rig_or_settings_file_that_defines_nothing_is_refused(tmp_path):
    """Review Focus 5."""
    empty = tmp_path / "empty.py"
    empty.write_text("X = 1\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="must define RIG"):
        main(["check", GOOD, "--rig", str(empty)])
    with pytest.raises(SystemExit, match="must define SETTINGS"):
        # Read only where a stereoscope setup is checked (XC-375); GOOD is a direct-view task.
        main(["check", GOOD, "--rig", RIG_FILE, "--view", "stereoscope",
              "--subject-settings", str(empty)])


def test_subject_settings_load_whoever_they_name(tmp_path):
    """XC-352's C8 (the PI, 2026-10-11): another animal's settings are a warning
    (`warnlist.of_setup`), so the loader reads them, naming whose they are."""
    from wl_xcon.cli import _load_subject_settings

    assert _load_subject_settings(Path("tasks/reference_subject.py")).subject == "testmonk"


def test_review_renders_the_artifact(capsys):
    assert main(["review", GOOD, "--allocation", ALLOCATION]) == 0
    out = capsys.readouterr().out
    assert "stateDiagram-v2" in out
    assert "Needs human review" in out
    # What a reviewer confirms, first, then the structure (engine build C1).
    assert "## What a reviewer confirms" in out and "Content: `sha256:" in out
    assert "## Structure `detection`, the default" in out
    assert out.index("## What a reviewer confirms") < out.index("stateDiagram-v2")


def test_a_file_with_no_task_object_says_so(tmp_path):
    empty = tmp_path / "empty.py"
    empty.write_text("x = 1\n")

    with pytest.raises(SystemExit, match="0 task objects"):
        main(["check", str(empty), "--rig", RIG_FILE])


def test_an_allocation_file_must_define_ALLOCATION(tmp_path):
    """Looked up by name because an allocation module naturally imports another --
    `PROVISIONAL` -- so two are visible and picking "the only one" would be picking
    arbitrarily."""
    bad = tmp_path / "alloc.py"
    bad.write_text("from wl_xcon.codes import PROVISIONAL\n")

    with pytest.raises(SystemExit, match="must define ALLOCATION"):
        main(["check", GOOD, "--rig", RIG_FILE, "--allocation", str(bad)])


def test_wlx_run_runs_a_session_and_reports_its_outcomes(tmp_path, capsys):
    """`wlx run` had no test at all until 2026-09-06, which is how a subcommand ends
    up unable to construct the object it exists to construct."""
    exit_code = main(
        [
            "run",
            "tasks/fixation_detection.py",
            *_SETUP,
            "--allocation", "tasks/allocation.py",
            "--bounds", "tasks/reference_bounds.py",
            "--root", str(tmp_path),
            "--session-id", "2027-01-14_01",
            "--subject", "testmonk",
            "--out-of-cage-at", _hhmm(),
            "--delivered-today", "0",
            "--trials", "20",
            "--set", "fix_acquisition=4.0",
            "--set", "fix_hold=0.3",
            "--set", "response_deadline=0.6",
            "--set", "target_hold=0.2",
            "--set", "fix_window=2.0",
            "--set", "target_window=3.0",
            "--set", "target_x=10.0",
        ]
    )

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "correct" in out
    lines = (tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl").read_text().splitlines()
    # `wlx run`'s one run numbers its trials from 1 (XC-155).
    assert [json.loads(line)["trial_number"] for line in lines] == list(range(1, 21))


def test_wlx_run_refuses_a_session_folder_that_already_exists(tmp_path):
    """**A reused `--session-id` is refused, and nothing under it moves** (XC-201).
    `SessionRecord.open` made the folder with `exist_ok`, so a second run appended to
    the first's `.jsonl` records and overwrote its `config.json`. A stranded session
    is resumed or ended from the page, never by running into its folder again."""
    folder = tmp_path / "2027-01-14_01"
    (folder / "xcon").mkdir(parents=True)
    (folder / "xcon" / "trials.jsonl").write_text('{"trial_number": 1}\n')
    (folder / "config.json").write_text("{}")

    def snapshot():
        return {
            str(p.relative_to(tmp_path)): p.stat().st_size
            for p in sorted(tmp_path.rglob("*"))
        }

    before = snapshot()
    with pytest.raises(SystemExit) as refused:
        main(
            [
                "run",
                "tasks/fixation_detection.py",
                *_SETUP,
                "--allocation", "tasks/allocation.py",
                "--bounds", "tasks/reference_bounds.py",
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_01",
                "--subject", "testmonk",
                "--out-of-cage-at", _hhmm(),
                "--delivered-today", "0",
                "--trials", "1",
            ]
        )

    sentence = str(refused.value)
    assert sentence.startswith("refused:")
    assert "2027-01-14_01" in sentence
    assert str(tmp_path) in sentence
    assert "wlx taskd" in sentence
    assert snapshot() == before


def test_wlx_run_refuses_a_session_that_does_not_say_how_long_the_animal_was_out(
    tmp_path, capsys
):
    """**The under-count cannot be reached by omission.** `--out-of-cage-at` has no
    default, for the reason `--as WHO` has none: the session clock reads zero at the
    start, so a mark defaulted to the session's own zero makes out-of-cage time equal
    chair time -- which is precisely what the out-of-cage clock replaced chair time
    to remove. `cli.py` passed a literal `0.0` until a review caught it. A headless
    run states a clock time and means it; nothing arrives there by not typing.

    The flag was `--out-of-cage-ago SECONDS` until 2026-09-20, when the PI replaced
    it with a clock time. That it is still required, and still has no default, is the
    half of the old argument that survived unchanged.

    Asserts on the message rather than on the exit code alone: argparse exits 2 for
    every missing required option, so a bare `SystemExit` would pass with this flag
    deleted."""
    with pytest.raises(SystemExit):
        main(
            [
                "run",
                "tasks/fixation_detection.py",
                *_SETUP,
                "--bounds", "tasks/reference_bounds.py",
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_01",
                "--subject", "testmonk",
                "--trials", "3",
            ]
        )

    assert "--out-of-cage-at" in capsys.readouterr().err


def test_wlx_run_refuses_a_days_prior_total_that_is_not_a_number(tmp_path):
    """**The same command, the same kind of bad value, the same treatment.**

    `--out-of-cage-ago nan` gave a clean `refused:` and `--delivered-today nan`
    (the mark flag was that, and took seconds, until 2026-09-20)
    gave a raw traceback out of `SessionSpec` construction -- two flags of one
    subcommand, one sentence and one stack trace. S9's written-for-a-stranger rule
    is about exactly that. The whole construction is guarded now, so a refusal
    from the day's total, from a config's limit, or from the subject mismatch all
    read the same way."""
    with pytest.raises(SystemExit, match="refused: .*not a real number"):
        main(
            [
                "run",
                "tasks/fixation_detection.py",
                *_SETUP,
                "--allocation", "tasks/allocation.py",
                "--bounds", "tasks/reference_bounds.py",
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_01",
                "--subject", "testmonk",
                "--out-of-cage-at", _hhmm(),
                "--delivered-today", "nan",
                "--trials", "3",
            ]
        )


def test_wlx_run_refuses_a_negative_days_prior_total(tmp_path):
    """`--delivered-today=-1000` asked the operator for 1019.75 mL of supplement."""
    with pytest.raises(SystemExit, match="refused: .*cannot be negative"):
        main(
            [
                "run",
                "tasks/fixation_detection.py",
                *_SETUP,
                "--allocation", "tasks/allocation.py",
                "--bounds", "tasks/reference_bounds.py",
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_01",
                "--subject", "testmonk",
                "--out-of-cage-at", _hhmm(),
                "--delivered-today", "-1000",
                "--trials", "3",
            ]
        )


def test_wlx_run_without_a_bounded_config_refuses(tmp_path, capsys):
    """A session with no ceilings is a session with no limits, and the CLI is where
    a person would most plausibly leave one off."""
    with pytest.raises(SystemExit):
        main(
            [
                "run",
                "tasks/fixation_detection.py",
                *_SETUP,
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_01",
                "--subject", "testmonk",
                "--out-of-cage-at", _hhmm(),
            ]
        )


# ---------------------------------------------------------------------------
# `--link`: `wlx run` opening a console link, and leaving it closed behind it
# ---------------------------------------------------------------------------


def test_wlx_run_without_link_still_runs(tmp_path):
    """`--link` is optional, and its absence must not become a transport
    dependency for the terminal path. Omitted, `Session` keeps its default
    `link.Absent()` and this behaves exactly as it did before `--link` existed --
    a regression this task must not introduce while adding the option."""
    exit_code = main(
        [
            "run", GOOD,
            *_SETUP,
            "--allocation", ALLOCATION,
            "--bounds", BOUNDS,
            "--root", str(tmp_path),
            "--session-id", "2027-01-14_03",
            "--subject", "testmonk",
            "--out-of-cage-at", _hhmm(),
            "--delivered-today", "0",
            "--trials", "5",
            *_TASK_SETS,
        ]
    )

    assert exit_code == 0


def test_wlx_run_refuses_a_malformed_link_value(tmp_path):
    """Fix round 1, minor: `--link`'s parsing used to be `.partition(",")`, which
    on a value with a second comma (`"a,b,c"`) silently took `"b,c"` -- the whole
    remainder -- as the REP endpoint rather than refusing it. Two or three
    comma-separated endpoints (P4d-2b b2a added the third, the mark endpoint) or
    refusal; nothing in between. Raised before any socket is touched, so this needs
    no real endpoint and no cleanup."""
    with pytest.raises(SystemExit, match="PUB,REP or PUB,REP,MARK"):
        main(
            [
                "run", GOOD,
                *_SETUP,
                "--allocation", ALLOCATION,
                "--bounds", BOUNDS,
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_05",
                "--subject", "testmonk",
                "--out-of-cage-at", _hhmm(),
                "--delivered-today", "0",
                "--trials", "5",
                *_TASK_SETS,
                "--link",
                "tcp://127.0.0.1:1,tcp://127.0.0.1:2,tcp://127.0.0.1:3,tcp://127.0.0.1:4",
            ]
        )


def test_wlx_run_binds_the_mark_endpoint_when_link_names_three(tmp_path, monkeypatch):
    """P4d-2b b2a: `--link PUB,REP,MARK` gives the session its mark socket, on the
    third endpoint; two endpoints still give it none, as in b1."""
    built = []

    class _SpyLink(ZmqLink):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr("wl_xcon.link.ZmqLink", _SpyLink)

    for session_id, link in (
        ("2027-01-14_31", "tcp://127.0.0.1:0,tcp://127.0.0.1:0,tcp://127.0.0.1:0"),
        ("2027-01-14_32", "tcp://127.0.0.1:0,tcp://127.0.0.1:0"),
    ):
        exit_code = main(
            [
                "run", GOOD,
                *_SETUP,
                "--allocation", ALLOCATION,
                "--bounds", BOUNDS,
                "--root", str(tmp_path),
                "--session-id", session_id,
                "--subject", "testmonk",
                "--out-of-cage-at", _hhmm(),
                "--delivered-today", "0",
                "--trials", "3",
                *_TASK_SETS,
                "--link", link,
            ]
        )
        assert exit_code == 0

    with_mark, without = built
    assert with_mark.mark_endpoint is not None
    assert with_mark.mark_endpoint.startswith("tcp://127.0.0.1:")
    assert without.mark_endpoint is None


def test_wlx_run_refuses_a_link_bound_where_the_lab_network_can_reach_it(tmp_path):
    """S9a §7 lets `taskd` trust a command's actor outright "because they are the
    same machine and the console *is* the authenticator", and nothing enforced the
    premise: `--link tcp://0.0.0.0:5571,...` bound in silence, after which any host
    on the lab network could move `reward_correct` or issue `Stop` under an invented
    `--as`. Refused unless `--link-allow-remote` says it was meant.

    Asserts on the message, not just the exit: an operator who gets this needs to
    know what to pass instead and that the missing piece is authentication, not a
    firewall. Raised before any socket is bound, so this needs no cleanup."""
    argv = [
        "run", GOOD,
        *_SETUP,
        "--allocation", ALLOCATION,
        "--bounds", BOUNDS,
        "--root", str(tmp_path),
        "--session-id", "2027-01-14_06",
        "--subject", "testmonk",
        "--out-of-cage-at", _hhmm(),
        "--delivered-today", "0",
        "--trials", "5",
        *_TASK_SETS,
        "--link", "tcp://0.0.0.0:5571,tcp://0.0.0.0:5572",
    ]

    with pytest.raises(SystemExit, match="--link-allow-remote") as refused:
        main(argv)

    assert "P4d-3" in str(refused.value), "the refusal must name what is waited on"
    assert "reward volume" in str(refused.value), "it must say what is at stake"


def _help_of(capsys, *argv: str) -> str:
    """What `wlx ARGV --help` prints, its whitespace and line breaks collapsed."""
    with pytest.raises(SystemExit) as shown:
        main([*argv, "--help"])
    assert shown.value.code == 0
    return " ".join(capsys.readouterr().out.split())


def _link_commands() -> dict[str, str]:
    """Every command kind the link accepts, each with the service that acts on it
    (`_COMMAND_EXPOSURE`), whose keys a test in `test_link.py` holds equal to `Command`'s
    own members."""
    import typing

    kinds = [member.KIND for member in typing.get_args(_link.Command)]
    return {kind: _link._COMMAND_EXPOSURE[kind][0] for kind in kinds}


def test_the_link_allow_remote_help_says_every_command_a_host_could_send(capsys):
    """XC-172: `wlx run`'s help listed some of the commands and `wlx taskd`'s named
    opening and ending sessions but not starting runs or acknowledging. Each now names
    every kind the link accepts (read from `Command`, so one added later fails here) --
    `wlx run`'s all of them with the twelve only `wlx taskd` acts on said to be refused by
    a `wlx run` session, and `wlx taskd`'s the same list."""
    run_help = _help_of(capsys, "run")
    taskd_help = _help_of(capsys, "taskd")
    commands = _link_commands()

    assert len(commands) >= 21
    for kind in commands:
        assert f"`{kind}`" in run_help, f"`wlx run --link-allow-remote` does not name {kind!r}"
        assert f"`{kind}`" in taskd_help, f"`wlx taskd --link-allow-remote` does not name {kind!r}"
    assert "a `wlx run` session refuses" in run_help
    assert "the fluid the animal has already had today" in run_help
    assert "the fluid the animal has already had today" in taskd_help
    assert "reward volume" in run_help


def test_wlx_run_with_link_lets_a_real_console_attach(tmp_path, zmq_cleanup):
    """The wiring this task exists for (CLAUDE.md: "a safety component ships with
    its consumer, or its absence fails"). `test_link.py` already proves
    `ZmqLink`/`ZmqConsole` talk to each other directly; nothing before this test
    proved that `wlx run --link` -- through `main()`'s own argument parsing --
    actually attaches a real `ZmqLink` to a running `Session`, or that a console's
    write travels all the way to `parameter_changes.jsonl`.

    **`zmq_cleanup` (now in `conftest.py`, moved there in fix round 1) registers
    `console` below** (and registered a port probe, until 2026-10-01). Fix round 1 found this test reintroduced the 300 s
    mutation hang `test_link.py`'s own `zmq_cleanup` exists to prevent -- that
    fixture was module-local, so this file's sockets were not protected by it. See
    `conftest.py`'s copy for the full mechanism. `main()`'s *own* `ZmqLink`, built
    and closed entirely inside the background thread below, has no handle this test
    could register the same way. This test used to force its collection with a
    `gc.collect()` after the thread joined, on the strength of Task 5's measurement
    that an explicit `gc.collect()` in a bare script was safe. It is not: the link sits
    in a reference cycle through its `Session`, and a collection of that cycle is
    exactly where `link.close`'s mutant deadlocked (2026-09-27). The autouse
    `_every_zmq_context_released` (`tests/_zmq_release.py`) destroys its context at
    teardown instead, without the collector and without `close()`.

    Runs `wlx run` on a background thread (a real `Session.run()`, not a mock) and
    drives a real `ZmqConsole` from the test's own thread -- the same two-sided
    shape as the manual two-terminal drive this task's brief calls for, just
    in-process. Endpoints come from `tests/_ports.py`: free ports below the range the
    operating system assigns from, claimed for this process. They used to come from a
    throwaway `ZmqLink` bound to port 0 and closed at once, a port Linux could hand to
    another socket before `wlx run` bound it again (2026-10-01).

    **Confirms staged-then-applied via telemetry, and only via telemetry.** A
    first draft of this test sent `SetParameter` and read back a single frame just
    to prove the socket was live, trusting a small `--trials` count to end the
    session soon after. That is not safe: `Session.run()` only applies a staged
    change at the *next* pass's top (`_apply_staged()` runs before that pass's own
    `drain()`, `taskd.py`), and if `drain()` happens to pick up the `SetParameter`
    on the session's *literal last* pass -- indistinguishable from any other pass
    to the console, and not improbable when trials are this fast -- the natural
    "every block is finished" stop fires in that same pass, after staging but
    before any later `_apply_staged()` could apply it, and the record never sees
    it. Measured, not theorised: the first draft failed 5/5 runs in isolation
    (`parameter_changes.jsonl` never created) while passing when run after other
    tests in this file had already warmed the same import path -- two timings of
    the same race, not a flake to retry away.

    Fixed two ways, not one: **(a)** wait for a frame that shows `fix_hold` in
    `.staged` and *then* a later frame where it is gone -- proof `_apply_staged()`
    actually ran a pass after staging it, which is what the record depends on --
    rather than trusting that any frame arriving means the write landed; **(b)** the
    session must still be running when the console acts, so the last pass has
    nowhere near enough room to coincide with this command by chance.

    **(b) was a margin, and the margin moved without anyone touching this test**
    (2026-09-26). It was `tasks/reference_bounds.py`'s chair-time ceiling, measured
    at "roughly 1,500" trials. The 2026-09-19 rulings replaced that ceiling with a
    600 s out-of-cage placeholder, and `_hhmm()` starts each run 0-59 s into it, so
    the session ended after about 300 trials and about 0.3 s of wall time -- figures
    from this machine and a scratchpad probe, **not committed under
    `docs/measurements/`, and not a claim about this system**. Started nine minutes
    into that budget, this test failed 5 of 5 on a receive timeout: the session was
    over before the console heard it.

    So the session's length is no longer anybody's ceiling. `_far_bounds` puts the
    out-of-cage limit eight hours away, and **the console ends the session itself**
    with a `Stop` once it has seen the change applied -- which also drives a
    console's `Stop` through a real `wlx run`, the one path the `--stop` tests stub.
    `--trials` now only bounds how long a *broken* run takes to finish on its own.

    **This run ends with no terminal, and never reaches `await_return`** (P4d-2a
    spec §10, Task 8). It used to wait for an `awaiting_return` frame and send the
    console a `ReturnedToCage` to close it -- the PI ruled the wl-works ELN owns the
    return, not a console, so `link.py` carries no such command any more, and
    `wlx run` with no terminal attached (this test's own process, under pytest)
    never starts the post-loop phase at all: `cli._close_interval` records
    `return not recorded (no terminal)` and returns as soon as the stop frame is
    seen. This test keeps its actual point -- a real console attaches, and a real
    write reaches the record -- and stops there.
    """
    pub_endpoint, rep_endpoint = free_endpoints(2)
    far_bounds = _far_bounds(tmp_path)

    result: dict[str, int] = {}

    def _run() -> None:
        result["exit_code"] = main(
            [
                "run", GOOD,
                *_SETUP,
                "--allocation", ALLOCATION,
                "--bounds", far_bounds,
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_04",
                "--subject", "testmonk",
                "--out-of-cage-at", _hhmm(),
                "--delivered-today", "0",
                "--trials", "5000",
                *_TASK_SETS,
                "--link", f"{pub_endpoint},{rep_endpoint}",
            ]
        )

    runner_thread = threading.Thread(target=_run)
    runner_thread.start()
    try:
        with zmq_cleanup(ZmqConsole(pub_endpoint, rep_endpoint)) as console:
            first = console.receive()
            assert first.session_id == "2027-01-14_04"

            console.send(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))

            seen_staged = False
            applied = False
            for _ in range(2000):
                frame = console.receive()
                if "fix_hold" in {s.name for s in frame.staged}:
                    seen_staged = True
                elif seen_staged:
                    applied = True
                    break
                if frame.stopped_because:
                    break  # the session ended -- stop polling either way
            assert seen_staged, "the console's SetParameter was never drained"
            assert applied, "fix_hold was staged but never observed applied"

            console.send(Stop(by=Box("jake")))
            stopped = None
            for _ in range(2000):
                stopped = console.receive().stopped_because
                if stopped:
                    break
            assert stopped == "stopped by jake (box, unverified)", stopped
    finally:
        runner_thread.join(timeout=15)
    assert not runner_thread.is_alive(), "wlx run did not finish on its own"
    assert result["exit_code"] == 0

    changes_path = (
        tmp_path / "2027-01-14_04" / "xcon" / "parameter_changes.jsonl"
    )
    changes = [json.loads(line) for line in changes_path.read_text().splitlines()]
    fix_hold_changes = [c for c in changes if c["name"] == "fix_hold"]
    assert fix_hold_changes, "the console's SetParameter never reached the record"
    assert fix_hold_changes[0]["by"] == {"kind": "box", "name": "jake"}
    assert fix_hold_changes[0]["now"] == 0.4

    # P4d-2a spec §10, Task 8: no terminal, so the interval closes at once rather
    # than waiting on `await_return` for a return nothing here can ever send.
    # Task 9: `session ended` follows it, from `cli.main`'s outer `finally`.
    notes_path = tmp_path / "2027-01-14_04" / "xcon" / "welfare_notes.jsonl"
    notes = [json.loads(line) for line in notes_path.read_text().splitlines()]
    assert notes[-1]["kind"] == "session ended"
    assert notes[-2]["kind"] == "return not recorded"
    assert notes[-2]["reason"] == "no terminal"


def test_wlx_run_with_link_closes_it_when_the_session_ends(tmp_path, monkeypatch):
    """Fix round 1, minor: nothing pinned that `wlx run --link` actually closes
    the link it opens -- the manual two-terminal drive (this task's report)
    checked it by hand with `ps`/`lsof`, which is exactly the "verified only by
    a reviewer's spy" shape this slice has otherwise been careful to avoid
    (`ZmqLink.close()`'s own docstring names this command as what it was
    waiting for).

    Wraps the real `ZmqLink` with a spy that records whether `close()` ran
    while still calling through to it, so this proves the CLI's own `with`
    wiring calls `close()` -- not that `ZmqLink.close()` itself works, which
    `test_link.py` already covers directly.
    """
    closed = []

    class _SpyLink(ZmqLink):
        def close(self) -> None:
            closed.append(True)
            super().close()

    monkeypatch.setattr("wl_xcon.link.ZmqLink", _SpyLink)

    exit_code = main(
        [
            "run", GOOD,
            *_SETUP,
            "--allocation", ALLOCATION,
            "--bounds", BOUNDS,
            "--root", str(tmp_path),
            "--session-id", "2027-01-14_06",
            "--subject", "testmonk",
            "--out-of-cage-at", _hhmm(),
            "--delivered-today", "0",
            "--trials", "5",
            *_TASK_SETS,
            "--link", "tcp://127.0.0.1:0,tcp://127.0.0.1:0",
        ]
    )

    assert exit_code == 0
    assert closed == [True], "wlx run --link must close the link it opens"


# ---------------------------------------------------------------------------
# `render`: what a console shows for one `Telemetry` frame
# ---------------------------------------------------------------------------


def _telemetry(**overrides) -> Telemetry:
    """A minimal telemetry frame for renderer tests.

    `fluid_today_ml`/`shortfall_ml` default to `None` -- the unknown-day case --
    so a test that does not override them still exercises the `UNKNOWN` path
    rather than a coincidentally-zero one. Everything else defaults to empty so a
    test that cares about one pane can override just that field without the
    rendered text growing content nobody asked it to check.

    `out_of_cage_seconds` defaults to a *number* rather than to `None`, unlike the
    two above, because its `None` is the rarer case: it means a cage-side session
    with no duration bound at all, and a default of `None` would make every
    renderer test here quietly exercise a kiosk. `chair_seconds` defaults to a
    number for the same reason, and `deployment` to the kind that has one.
    `in_session_seconds` defaults to a number too, for the same reason -- its
    `None` means a frame from before `open()`, which a live console never shows.

    `duration_warning` defaults to `None` -- the quiet case -- so a test that does
    not ask for the warning does not get a line it never checked.

    Schema 7's fields (P4d-2b b1) default to a configured rig session with nothing
    rewarded and no outcome yet: `last_reward_at` is `None` and `recent_outcomes`
    empty, so a test that does not ask for either sees their *none yet* lines.

    Schema 8's (P4d-2b b2a) default to a running session that is not paused, has
    nothing scheduled and no control yet -- the quiet case, as above. Schema 15's
    `warnings` are empty -- nothing accepted -- for the same reason.

    `schema=SCHEMA`, not a stale literal (fix round 1, I3): `decode` now refuses any
    other value before touching a single other field (`link.SchemaMismatch`), and
    `test_console_renders_a_refusal_that_actually_crossed_the_wire` below sends this
    fixture through a real `encode`/`decode` round trip. `render` itself never reads
    `.schema` -- nothing here is a claim about what schema this renderer targets,
    only that a wire round trip needs a schema `decode` will accept.
    """
    base = Telemetry(
        schema=SCHEMA,
        session_id="2027-01-14_01",
        subject="testmonk",
        trial_index=3,
        block="session",
        stopped_because="",
        stop_kind=None,
        phase="running",
        fluid_session_ml=1.25,
        fluid_today_ml=None,
        shortfall_ml=None,
        out_of_cage_seconds=96.0,
        chair_seconds=42.0,
        in_session_seconds=123.0,
        deployment="rig_fixed",
        duration_warning=None,
        outcomes={},
        hangs=0,
        owed={},
        staged=(),
        refusals=(),
        refusals_dropped=0,
        task="tasks/fixation_detection.py",
        allocation="tasks/allocation.py",
        bounds_config="tasks/reference_bounds.py",
        params=(),
        floor_ml=250.0,
        # Fifteen minutes, chosen so its clock (`15:00`) contains no `0:00`:
        # `test_console_says_a_session_that_has_not_opened_has_no_in_session_clock`
        # refuses `0:00` anywhere on the screen, and `render` prints this limit beside
        # the out-of-cage clock -- `10:00` or `8:00:00` would fail it on a line it is
        # not about. A test about the limit passes its own.
        out_of_cage_limit_s=900.0,
        wall_at=1_700_000_000.0,
        last_reward_at=None,
        recent_outcomes=(),
        paused_at=None,
        scheduled_stop=None,
        controls=(),
        controls_dropped=0,
        view="direct",
        half_ipd_cm=None,  # direct view's, like `paused_at`'s `None`
        run_index=0,
        service=False,
        preflight=None,  # schema 10's, like `paused_at`'s `None`
        question=None,
        offered_tasks=(),
        # Schema 12's, as `_frames.frame()` carries them. `render` reads neither: the
        # terminal console shows the run's `outcomes`, as before (session-levels spec §5).
        performance=Performance(
            session=Counts({"correct": 30, "no_fixation": 10}, 0),
            task=Counts({"correct": 20, "no_fixation": 5}, 0),
            run=Counts({"correct": 12, "no_fixation": 3}, 0),
            block=Counts({"correct": 4, "no_fixation": 1}, 0),
            task_name="fixation_detection",
            runs_of_task=2,
            run_in_session=3,
            block_in_session=27,
            block_type="near",
        ),
        # Schema 24's: out since 96 s before `wall_at`, as `out_of_cage_seconds` says, and no
        # Nickname, the animal named by its ID alone.
        left_cage_at=1_699_999_904.0,
        returned_at=None,
        resumed_at=None,  # schema 13's, like `returned_at`'s `None`: opened here
        session_kind="training",
        nickname=None,
        calibration="srgb-standard",
        warnings=(),
        shortfalls=(),  # schema 16's: nothing forgiven, nothing drummed, a block that can owe,
        drumming=None,  # the training aids off, and no condition's counts; as many trials as
        clearable=True,  # presentations; no rule, and no block past its targets
        clearing=False,
        first_answers=False,
        conditions=(),
        trials=3,
        aids=(),
        rule=None,
        past_targets=False,
        plan=None,
        next_block=None,
        block_left_s=None,
        run_left_s=None,
        trials_to_run=None,
        passed_at=None,
        fell_back=0,
        moments=(),
        eased=(),
    )
    return replace(base, **overrides) if overrides else base


def test_console_renders_a_telemetry_frame_without_inventing_a_number():
    """Every line the console prints names a field of `Telemetry`. An unknown day
    prints UNKNOWN, never 0.0 -- `wlx run` already does this and the two must agree."""
    frame = _telemetry(fluid_today_ml=None, shortfall_ml=None)

    rendered = render(frame)

    assert "supplement: UNKNOWN" in rendered
    assert "0.0" not in rendered.split("supplement:")[1].splitlines()[0]


def test_console_renders_chair_time_as_a_clock_not_a_raw_float():
    """Fix round 1, minor: `chair: 28702.8 s` is not a thing to show a person --
    S9a §4 renders chair time as a clock (`1:47 / 4:00`). `_clock` only formats
    `frame.chair_seconds`; the number itself is still read, not recomputed."""
    frame = _telemetry(chair_seconds=107.0)

    rendered = render(frame)

    assert "chair: 1:47" in rendered
    assert "107.0" not in rendered, "the old raw-seconds float is back"


def test_console_shows_the_clock_that_actually_ends_the_session():
    """PI, 2026-09-19: the session's one duration limit runs out of cage to back in
    cage, and chair time bounds nothing. This screen showed only chair time until
    then, so an operator would have watched a session stop on a clock the console
    had never displayed -- S9's "written for a stranger" failure, with a welfare
    limit on the other end of it. Both are shown, and the one that ends the session
    is first."""
    frame = _telemetry(out_of_cage_seconds=4_007.0, chair_seconds=107.0)

    rendered = render(frame)

    assert "out of cage: 1:06:47" in rendered
    assert "chair: 1:47" in rendered
    assert rendered.index("out of cage:") < rendered.index("chair:")


def test_console_says_a_cage_side_session_has_no_duration_bound():
    """`None` is not zero here either. A cage-side session (S13) has no out-of-cage
    interval at all, and rendering `0:00` would show an operator a clock that has
    not started rather than one that does not exist -- the same confusion
    `fluid today: UNKNOWN` exists to prevent, on the duration path."""
    frame = _telemetry(out_of_cage_seconds=None)

    rendered = render(frame)

    line = [
        text for text in rendered.splitlines() if text.strip().startswith("out of cage")
    ]
    assert line == ["  out of cage: n/a -- cage-side, the animal is home"]
    assert "0:00" not in rendered


def test_console_shows_staged_changes_with_who_staged_them():
    """S9a §8 removed the write lock; staged visibility -- with the actor -- is
    what replaces it. A console that showed only applied values would hide a
    change already accepted and waiting for the next trial boundary from everybody
    who did not stage it themselves."""
    frame = _telemetry(
        staged=(Staged(name="fix_hold", was=0.3, now=0.4, by=Box("jake"), bounded=False),)
    )

    rendered = render(frame)

    assert "fix_hold" in rendered
    assert "jake" in rendered
    assert "0.3" in rendered
    assert "0.4" in rendered
    # Fix round 1, minor: a bare "(task)" tag named the internal field
    # (`Staged.bounded`), not what it means to a reader.
    assert "task parameter" in rendered


def test_console_says_a_staged_hand_back_is_handed_back_never_unset():
    """Schema 19's staged hand-back (a button's or a revert's) has no value to become: the
    console prints it as handed back, to the run's own value where the run takes the setting back,
    never "-> unset"; a revert's value that looks the same by `kind` and `now` stays a value."""
    who = Box("jake")
    rendered = render(_telemetry(staged=(
        Staged("target_x", 12.0, None, who, False, "hand_back", (), True),
        Staged("target_y", 2.0, 0.0, who, False, "revert", (), True),
        Staged("target_z", 2.0, 0.0, who, False, "revert", ()),
    )))

    lines = [text.strip() for text in rendered.splitlines() if "staged:" in text]
    assert [text.split(" by ")[0] for text in lines] == [
        "staged: target_x 12.00 handed back",
        "staged: target_y 2.00 handed back to 0.00",
        "staged: target_z 2.00 -> 0.00",
    ]
    assert "unset" not in rendered


def test_console_labels_a_staged_welfare_ceiling_change_distinctly():
    """The other half of `Staged.bounded` -- a console must not describe a
    welfare-bounded ceiling change (e.g. `reward_correct`) with the same bare
    label as an ordinary task parameter; the two have very different stakes."""
    frame = _telemetry(
        staged=(
            Staged(name="reward_correct", was=0.05, now=0.08, by=Box("jake"), bounded=True),
        )
    )

    rendered = render(frame)

    assert "welfare-bounded ceiling" in rendered
    assert "task parameter" not in rendered


def test_console_says_a_staged_change_of_either_kind_is_still_pending():
    """`staged` means one thing again (PI, 2026-09-19, S9a §8): accepted, validated,
    and **not yet applied**, whichever vocabulary the name belongs to.

    It briefly meant two things. A welfare-bounded value was applied by
    `Session.set` as the command was drained, so the trial running in that same pass
    was already at the new volume, and this screen said `ALREADY IN EFFECT` to keep
    an operator from reading a live change as a queued one. Both now defer to the
    next trial boundary, so a screen still claiming a bounded row is live would be
    the same lie in the other direction -- and the direction that matters, because
    an operator who has just *lowered* a reward volume must not be told it has
    already taken effect when one more trial is still to go out at the old one."""
    bounded = render(
        _telemetry(
            staged=(
                Staged(name="reward_correct", was=0.15, now=0.3, by=Box("jake"), bounded=True),
            )
        )
    )
    ordinary = render(
        _telemetry(
            staged=(Staged(name="fix_hold", was=0.3, now=0.4, by=Box("jake"), bounded=False),)
        )
    )

    assert "ALREADY IN EFFECT" not in bounded, "the old immediate-apply wording is back"
    assert "applies at the next trial" in bounded
    assert "applies at the next trial" in ordinary
    assert "welfare-bounded ceiling" in bounded, "the two are still told apart"
    assert "welfare-bounded ceiling" not in ordinary


def test_console_prints_a_staged_volume_to_the_same_decimals_as_every_other_fluid():
    """Final-review minor: the staged line printed raw `repr`, so a reward volume
    read `0.15 -> 0.3` two lines under `fluid session: 1.25 mL` -- the same quantity,
    the same screen, two conventions, and the one that looked like a typo was the
    welfare-bounded one. `None` is `was` for a parameter with no prior value and
    prints `unset`, not `0.00`, for the reason `fluid_today_ml` prints `UNKNOWN`."""
    rendered = render(
        _telemetry(
            staged=(
                Staged(name="reward_correct", was=0.15, now=0.3, by=Box("jake"), bounded=True),
                Staged(name="fix_hold", was=None, now=0.4, by=Box("jake"), bounded=False),
            )
        )
    )

    assert "0.15 -> 0.30" in rendered, "a volume is still at raw repr"
    assert "-> 0.3 " not in rendered, "the bare 0.3 repr is back"
    assert "unset -> 0.40" in rendered, "an absent prior value must not read as a number"


def test_console_does_not_compute_a_trial_total_that_excludes_hangs():
    """Fix round 1, IMPORTANT 2: `render`'s trials line used to open with
    `sum(frame.outcomes.values())` labelled "attempted" -- a computed total that
    silently excluded hangs, so 5 outcomes plus 2 hangs printed "5 attempted" for
    7 actual trials, directly contradicting this function's own "nothing here is
    computed" promise (S9a §9: the console reads numbers, it does not derive
    them). `outcomes`/`hangs` are read as they are now, with no total claimed."""
    frame = _telemetry(outcomes={"correct": 3, "no_fixation": 2}, hangs=2)

    rendered = render(frame)

    assert "5 attempted" not in rendered, "a computed, hang-excluding total is back"
    assert "correct 3" in rendered
    assert "no_fixation 2" in rendered
    assert "hangs 2" in rendered


def test_console_shows_refusals_so_a_mistyped_write_is_not_silent():
    """A refused command that only exists in a log nobody reads is the failure a
    prior fix round removed from `Session.refusals`/`Telemetry.refusals` (fix round
    1, Ruling R17c); the console has to be the thing that actually surfaces it."""
    frame = _telemetry(
        refusals=(Refused(name="fx_hold", by=Box("jake"), why="not declared"),)
    )

    rendered = render(frame)

    assert "fx_hold" in rendered
    assert "jake" in rendered
    assert "not declared" in rendered


def test_console_renders_a_refusal_that_actually_crossed_the_wire():
    """CLAUDE.md: **test the path, not the piece.** The test above renders a
    `Refused` built in this process, and `tests/test_link.py`'s round-trip proves
    `decode` rebuilds one -- but until this existed, every link in the chain was
    tested while the chain itself was not, which is the exact shape that let `Mark`
    and `Reward` be dropped by the trial loop with every piece green.

    A real console never sees a `Refused` it constructed. It sees bytes, and the
    first thing it does with them is `refusal.name` (`render`, below the refusals
    line). If `decode` ever hands back the plain dicts msgpack gives it -- which
    nothing caught before final review, because the only round-trip in the suite ran
    on an empty `refusals` tuple -- that attribute access is an `AttributeError` on
    the first refusal an operator causes, and the console dies rather than showing
    them their typo."""
    frame = _telemetry(
        refusals=(
            Refused(
                name="reward_correct",
                by=Box("jake"),
                why="'reward_correct' may not exceed 0.4 mL",
            ),
        )
    )

    rendered = render(decode(encode(frame)))

    assert "refused: reward_correct by jake" in rendered
    assert "may not exceed 0.4 mL" in rendered


def test_console_names_no_one_for_a_refusal_from_nobody():
    """b2b spec §6: a refusal with no readable sender carries `None`, and the terminal
    names no one, as it does for a mark's stamp -- never `by :` or `by None`."""
    frame = _telemetry(refusals=(Refused("<transport>", None, "could not decode command"),))

    rendered = render(decode(encode(frame)))

    assert "  refused: <transport>: could not decode command" in rendered.splitlines()


def test_console_says_when_older_refusals_were_dropped():
    """The refusal feed is capped at `link.REFUSAL_HISTORY`, because the peer that
    decides how fast refusals arrive is not the operator. A cap nobody is told about
    is a silent drop with extra steps -- a screen showing fifty refusals and nothing
    about the four hundred before them reads as "fifty things went wrong", which is
    a different session from the one that happened.

    Printed above the rows, not below: a reader scans down, and learning at the
    bottom that everything above was a tail is learning it too late."""
    rendered = render(
        _telemetry(
            refusals=(Refused(name="fx_hold", by=Box("jake"), why="not declared"),),
            refusals_dropped=400,
        )
    )

    first_refusal_line = next(
        line for line in rendered.splitlines() if line.startswith("  refused:")
    )

    assert "400 earlier refusal(s) NOT SHOWN" in first_refusal_line
    assert "fx_hold" in rendered


def test_console_says_nothing_about_dropped_refusals_when_none_were_dropped():
    """The other half: a line that appeared on every ordinary session would be noise,
    and noise is what makes the line above easy to miss on the session that needs
    it."""
    rendered = render(
        _telemetry(
            refusals=(Refused(name="fx_hold", by=Box("jake"), why="not declared"),),
            refusals_dropped=0,
        )
    )

    assert "NOT SHOWN" not in rendered


def test_console_renders_the_stop_reason_when_the_session_has_ended():
    frame = _telemetry(stopped_because="stopped by jake")

    rendered = render(frame)

    assert "stopped by jake" in rendered


# ---------------------------------------------------------------------------
# P4d-2a spec §10 item 3: the in-session clock, and the phase line
# ---------------------------------------------------------------------------


def test_console_shows_the_in_session_clock_as_a_clock_not_a_raw_float():
    """The PI's second clock, apart from out-of-cage. Formatted the same way chair
    time is (`_clock`), because it is a duration a person reads on a screen, not a
    number to do arithmetic on."""
    frame = _telemetry(in_session_seconds=4_007.0)

    rendered = render(frame)

    assert "in session: 1:06:47" in rendered
    assert "4007.0" not in rendered


def test_console_says_a_session_that_has_not_opened_has_no_in_session_clock():
    """`None` is the state before `open()`. Practically never seen on a live frame
    -- a session publishes nothing before `run()`'s own backstop has opened it --
    but `render` must not crash on it, and must not print `0:00`, which would say a
    clock had started that has not."""
    frame = _telemetry(in_session_seconds=None)

    rendered = render(frame)

    line = [
        text for text in rendered.splitlines() if text.strip().startswith("in session")
    ]
    assert line == ["  in session: n/a -- not yet opened"]
    assert "0:00" not in rendered


def test_console_shows_the_phase_with_a_space_not_the_wire_underscore():
    """`Telemetry.phase` is `running`/`awaiting_return`/`closed` on the wire
    (`taskd.Session.phase`); this screen is for a person, not a match against the
    field's own spelling."""
    assert "phase: running" in render(_telemetry(phase="running"))
    assert "phase: awaiting return" in render(_telemetry(phase="awaiting_return"))
    assert "phase: closed" in render(_telemetry(phase="closed"))


def test_the_in_session_clock_has_no_warning_line_of_its_own():
    """P4d-2a spec §10 item 3: it bounds nothing, so unlike out-of-cage it never
    produces a WARNING -- `duration_warning` is `welfare.approaching_limit`'s own
    sentence, about out-of-cage alone, and nothing computes a second one for this
    clock."""
    rendered = render(_telemetry(in_session_seconds=999_999.0, duration_warning=None))

    assert "WARNING" not in rendered


# ---------------------------------------------------------------------------
# `wlx console`: a frame it cannot read (fix round 2, M-a)
# ---------------------------------------------------------------------------

#: A schema-6 frame's own field set (`link.py`'s schema docstring, entry 6) -- no
#: `task`, `allocation`, `bounds_config`, `params`, `floor_ml`, `out_of_cage_limit_s`,
#: `wall_at`, `last_reward_at` or `recent_outcomes`, schema 7's additions. A real
#: schema-6 `wlx run` never sends those.
_SCHEMA_6_PAYLOAD = {
    "schema": 6,
    "session_id": "2027-01-14_08",
    "subject": "testmonk",
    "trial_index": 5,
    "block": "block-1",
    "stopped_because": None,
    "stop_kind": None,
    "phase": "running",
    "fluid_session_ml": 12.5,
    "fluid_today_ml": 12.5,
    "shortfall_ml": 0.0,
    "out_of_cage_seconds": 300.0,
    "chair_seconds": None,
    "in_session_seconds": 300.0,
    "deployment": "cage_side",
    "duration_warning": None,
    "outcomes": {"correct": 3},
    "hangs": 0,
    "owed": {},
    "staged": [],
    "refusals": [],
    "refusals_dropped": 0,
}


def test_console_shows_a_schema_mismatch_as_a_sentence_not_a_traceback(
    zmq_cleanup, capsys
):
    """Fix round 2, M-a. `wlx console` shares `link.decode` with `wlx serve`, but
    its receive loop caught only `TimeoutError` -- a frame `decode` refuses
    (`link.FrameError`; `link.SchemaMismatch` here) crashed it with a raw
    traceback instead of the sentence `wlx serve` already shows for the same
    case (`serve.Server._listen`'s `Hub.reject`).

    A real `ZmqLink`/`ZmqConsole` pair, `wlx console` run through `main()` on a
    background thread, and a genuine schema-6-shaped payload published straight
    onto the PUB socket (`link._pub.send`, bypassing `Telemetry`/`encode`
    entirely: this codebase's `Telemetry` dataclass is schema 7's shape and
    cannot construct a schema-6 one to round-trip). Published repeatedly, like
    `test_serve.py`'s `_until_refused`: a PUB socket drops what it sends before a
    subscription lands, so one send proves nothing.
    """
    import msgpack

    link = zmq_cleanup(
        ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0")
    )
    pub_endpoint, rep_endpoint = link.pub_endpoint, link.rep_endpoint

    result: dict = {}

    def _run_console() -> None:
        result["exit_code"] = main(
            ["console", "--sub", pub_endpoint, "--req", rep_endpoint]
        )

    runner = threading.Thread(target=_run_console, daemon=True)
    runner.start()
    try:
        payload = msgpack.packb(_SCHEMA_6_PAYLOAD, use_bin_type=True)
        for _ in range(250):
            link._pub.send(payload)
            if not runner.is_alive():
                break
            time.sleep(0.02)
    finally:
        runner.join(timeout=10)

    assert not runner.is_alive(), "wlx console never exited on the schema-6 frame"
    captured = capsys.readouterr()
    assert result.get("exit_code") == 1, (
        f"expected 1, got {result.get('exit_code')!r}: {captured.err}"
    )
    assert "console: a telemetry frame carried schema 6" in captured.err
    assert f"this console reads schema {SCHEMA}" in captured.err
    assert "Traceback" not in captured.err


# ---------------------------------------------------------------------------
# `wlx console` and a demo (demo mode §3.7, §3.9; telemetry schema 21)
# ---------------------------------------------------------------------------


def test_render_says_demo_when_the_frame_does():
    """§3.7, §4.2: a demo session's frame and a demo service's idle frame start with DEMO, the
    frame's own `demo`, so a terminal watching one cannot be read as watching an animal; a real
    session's and a rig service's never do."""
    assert render(_telemetry(demo=True)).startswith("DEMO  session 2027-01-14_01  animal ")
    assert render(idle(demo=True)).startswith("DEMO  no session open  (wlx taskd, idle)")
    assert "DEMO" not in render(_telemetry()) and "DEMO" not in render(idle())


def _a_demo_screen() -> Drawn:
    """A demo's screen: its fixation point, as `pointer.Drawing` resolves one."""
    from _rig import DIRECT
    from wl_xcon import screen
    from wl_xcon.photometry import SRGB, Gray
    from wl_xcon.task import Disc, Stimulus, Trial

    shown = {"fix": Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3, color=Gray(40.0)))}
    return Drawn(
        schema=SCHEMA, phase="drawn", session_id="2027-01-14_01", trial=0, frame=1,
        screen=screen.resolve(shown, {}, Trial(start="s", states=[]), DIRECT,
                              frame_period=1 / 240, calibration=SRGB),
        windows=(), outlines=(), viewports=(), housings=(), stand_in=False, mask_deg=None,
        keys=(),
    )


def test_wlx_console_skips_a_drawn_but_counts_it_alive(zmq_cleanup, capsys):
    """§3.9 (§14 item 11): `wlx console` shows sessions, not screens, so a `Drawn` is never
    printed -- and it is alive all the same: a demo drawing its screen and nothing else for 6 s
    does not end the watch at the console's 5 s receive timeout. Then the session's stop is printed,
    once, and the watch ends as for any session. A real `ZmqLink` and `wlx console` through `main()`
    on a thread, as `test_console_shows_a_schema_mismatch_as_a_sentence_not_a_traceback` runs it."""
    link = zmq_cleanup(
        ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0")
    )
    result: dict = {}

    def _run_console() -> None:
        result["exit_code"] = main(["console", "--sub", link.pub_endpoint, "--req",
                                    link.rep_endpoint])

    runner = threading.Thread(target=_run_console, daemon=True)
    drawn = _a_demo_screen()
    stopped = _telemetry(demo=True, stopped_because="stopped by jake", stop_kind="operator")
    runner.start()
    try:
        started = time.monotonic()
        while time.monotonic() - started < 6.0 and runner.is_alive():
            link.publish(drawn)
            time.sleep(0.1)
        watched_past_the_timeout = runner.is_alive()
        for _ in range(250):
            link.publish(stopped)
            if not runner.is_alive():
                break
            time.sleep(0.02)
    finally:
        runner.join(timeout=10)

    captured = capsys.readouterr()
    assert watched_past_the_timeout, f"the watch ended while only Drawns arrived: {captured.err}"
    assert not runner.is_alive(), "wlx console never exited on the session's stop"
    assert result.get("exit_code") == 0, captured.err
    assert captured.out.startswith("DEMO  session 2027-01-14_01")
    assert captured.out.count("animal testmonk  ") == 1, captured.out


# ---------------------------------------------------------------------------
# `wlx console`: the actor requirement on a write (S9a §6)
# ---------------------------------------------------------------------------


def test_console_requires_an_actor_for_a_write(capsys):
    """S9a §6: every welfare-affecting action records its actor. A write with no
    `--as` is refused at the CLI rather than defaulting to a name.

    **Asserts the message, not only the exit code -- and that distinction is
    load-bearing, measured by hand-mutating the gate to `if False:`.** With the
    gate bypassed, `main()` still returned 1 here on both tests in this group --
    every one of them, `assert code == 1` alone included -- but only because
    `ZmqConsole.receive()` then ran into its own 5 s timeout against these
    unreachable endpoints (`console: no telemetry received...`) and *that* path
    also returns 1. `code == 1` cannot tell the two apart; the stderr text can,
    and this is the fix from that finding, not a hypothetical.
    """
    code = main(["console", "--sub", "tcp://127.0.0.1:1", "--req",
                 "tcp://127.0.0.1:2", "--set", "fix_hold=0.4"])

    assert code == 1
    err = capsys.readouterr().err
    assert "--as" in err and "actor" in err, (
        f"refused for the wrong reason -- expected the actor gate's own "
        f"message, not a socket timeout against an unreachable endpoint: {err!r}"
    )


def test_console_requires_an_actor_to_stop_too(capsys):
    """The same S9a §6 requirement as `--set`, for the other write this
    subcommand can make -- `Stop` is as welfare-affecting as a parameter change,
    ending a session that may still owe an animal reward. See
    `test_console_requires_an_actor_for_a_write` for why this checks the
    message rather than only the exit code."""
    code = main(["console", "--sub", "tcp://127.0.0.1:1", "--req",
                 "tcp://127.0.0.1:2", "--stop"])

    assert code == 1
    err = capsys.readouterr().err
    assert "--as" in err and "actor" in err, (
        f"refused for the wrong reason -- expected the actor gate's own "
        f"message, not a socket timeout against an unreachable endpoint: {err!r}"
    )


def test_console_with_no_write_needs_no_actor(monkeypatch):
    """Watching a session is not a welfare-affecting action, so a plain `wlx
    console --sub ... --req ...` with no `--set`/`--stop` must not be refused for
    lacking `--as` -- only a write carries that requirement (S9a §6).

    Stubs `link.ZmqConsole` rather than opening a real socket: the property under
    test is that `main()` reaches the point of constructing a console at all --
    proven by `calls`, below -- not any real transport behavior, which
    `test_link.py` already covers.
    """
    calls = []

    class _StubConsole:
        def __init__(self, sub: str, req: str) -> None:
            calls.append((sub, req))

        def __enter__(self) -> "_StubConsole":
            return self

        def __exit__(self, *exc_info: object) -> None:
            return None

        def send(self, command: object) -> None:
            raise AssertionError("nothing was staged, so nothing should be sent")

        def receive(self) -> None:
            raise TimeoutError("stub console: nothing to receive")

    monkeypatch.setattr("wl_xcon.link.ZmqConsole", _StubConsole)

    code = main(["console", "--sub", "tcp://127.0.0.1:1", "--req", "tcp://127.0.0.1:2"])

    assert calls == [("tcp://127.0.0.1:1", "tcp://127.0.0.1:2")], (
        "the actor gate must not have fired -- it would have returned before "
        "ever constructing a console"
    )
    # Refused here by the stub's TimeoutError (no real session to watch), not by
    # the actor gate -- which is exactly the distinction `calls` above proves.
    assert code == 1


def test_console_refuses_a_non_numeric_set_value(capsys):
    """`SetParameter.value` is a `float` (`link.py`); a console that let a
    non-numeric value through would hand `Session.set` something it never
    promised to carry.

    Checks the message, not only the exit code, for the same reason as
    `test_console_requires_an_actor_for_a_write`: these endpoints are
    unreachable, so a bypassed check here would *also* return 1, later, from
    `ZmqConsole.receive()`'s own timeout -- `code == 1` alone cannot tell a
    refused value from a silently-accepted one that simply never got a reply.
    """
    code = main(["console", "--sub", "tcp://127.0.0.1:1", "--req",
                 "tcp://127.0.0.1:2", "--as", "jake", "--set", "fix_hold=not-a-number"])

    assert code == 1
    err = capsys.readouterr().err
    assert "not-a-number" in err and "NAME=VALUE" in err, (
        f"refused for the wrong reason -- expected the --set parsing message, "
        f"not a socket timeout against an unreachable endpoint: {err!r}"
    )


def test_console_refuses_a_set_with_no_parameter_name(capsys):
    """Final-review minor: `--set` split on `partition("=")` and checked only the
    value, so `--set =0.5` built a `SetParameter(name="", value=0.5)` and **sent**
    it, to be refused by the session over a socket. `--link` had already been
    hardened against exactly this shape of unchecked split and this had not; the
    rule was applied in one place and not the other.

    A console that can see it has nonsense should say so where the person who typed
    it is looking, not spend a round trip to be told by a machine with an animal in
    the chair on it. Checks the message rather than only the exit code, for the same
    reason as the tests above: these endpoints are unreachable, so a bypassed check
    would also return 1, later, from a socket timeout."""
    code = main(["console", "--sub", "tcp://127.0.0.1:1", "--req",
                 "tcp://127.0.0.1:2", "--as", "jake", "--set", "=0.5"])

    assert code == 1
    err = capsys.readouterr().err
    assert "name is required" in err, (
        f"refused for the wrong reason -- expected the empty-name message, not a "
        f"socket timeout against an unreachable endpoint: {err!r}"
    )


def test_console_reports_an_interrupted_watch_as_interrupted(monkeypatch, capsys):
    """Final-review minor: `KeyboardInterrupt` fell through to `return 0`, so a
    watch somebody walked away from and an operator who saw a session stop cleanly
    left an identical trace. 130 is the shell's own SIGINT convention (128 + 2), so
    a wrapper reading only the exit code can tell them apart, and the stderr line
    says the session is still running -- because it is: nothing in this subcommand
    stops a session except `--stop`."""

    class _StubConsole:
        def __init__(self, sub: str, req: str) -> None:
            pass

        def __enter__(self) -> "_StubConsole":
            return self

        def __exit__(self, *exc_info: object) -> None:
            return None

        def receive(self) -> None:
            raise KeyboardInterrupt

    monkeypatch.setattr("wl_xcon.link.ZmqConsole", _StubConsole)

    code = _main_uninterrupted(
        ["console", "--sub", "tcp://127.0.0.1:1", "--req", "tcp://127.0.0.1:2"]
    )

    assert code == 130, "an abandoned watch is indistinguishable from a clean stop"
    assert "interrupted" in capsys.readouterr().err


def test_wlx_run_refuses_a_set_with_no_parameter_name(tmp_path):
    """The same unchecked split as `wlx console --set`, one subcommand over. Quieter
    and no better: an empty name lands in `spec.values`, is written into the
    session's parameter snapshot, and matches no `Param` any task declares -- a row
    in the record that means nothing. Refused in both places rather than only where
    a reviewer happened to look."""
    with pytest.raises(SystemExit, match="name before the"):
        main(
            [
                "run", GOOD,
                *_SETUP,
                "--allocation", ALLOCATION,
                "--bounds", BOUNDS,
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_07",
                "--subject", "testmonk",
                "--out-of-cage-at", _hhmm(),
                "--delivered-today", "0",
                "--trials", "5",
                "--set", "=0.5",
            ]
        )


def test_console_reports_a_second_commands_timeout_cleanly(monkeypatch, capsys):
    """Fix round 1, IMPORTANT 1: `console.send()` sat outside the `try` that
    catches `TimeoutError` (`cli.py`). `ZmqConsole.send()`'s own docstring says a
    second `send()` reads the *previous* command's reply first, and raises
    `TimeoutError` -- exactly like `receive()` -- if a gone or too-slow session
    never answers it. `--set X --stop`, this subcommand's own advertised usage,
    sends two commands, so this was not a hypothetical: every test before this one
    sent at most one command and so never exercised a second `send()` at all.

    Stubs `ZmqConsole` so the *second* `send()` raises `TimeoutError` directly,
    rather than waiting out a real 5 s `RCVTIMEO` against an unreachable endpoint --
    the property under test is `main()`'s own exception handling around `send()`,
    which `test_link.py` has no reason to cover.
    """
    calls = []

    class _StubConsole:
        def __init__(self, sub: str, req: str) -> None:
            pass

        def __enter__(self) -> "_StubConsole":
            return self

        def __exit__(self, *exc_info: object) -> None:
            return None

        def send(self, command: object) -> None:
            calls.append(command)
            if len(calls) >= 2:
                raise TimeoutError(
                    "no reply to the previous command within the console's "
                    "receive timeout; refusing to send another command until "
                    "this socket is healthy again"
                )

        def receive(self) -> None:
            raise AssertionError("the receive loop must never be reached here")

    monkeypatch.setattr("wl_xcon.link.ZmqConsole", _StubConsole)

    code = main(
        [
            "console", "--sub", "tcp://127.0.0.1:1", "--req", "tcp://127.0.0.1:2",
            "--as", "jake", "--set", "fix_hold=0.4", "--stop",
        ]
    )

    assert len(calls) == 2, "both commands should have been attempted"
    # Who sent them: the terminal's `--as` is a box name, an actor, never a bare string
    # (b2b spec §6; `to_map` refuses a string, so a bare one would die on the wire).
    assert calls == [
        _link.SetParameter(name="fix_hold", value=0.4, by=Box("jake")),
        _link.Stop(by=Box("jake")),
    ]
    assert code == 1
    err = capsys.readouterr().err
    assert "console:" in err, f"expected the one-line console: ... message, got: {err!r}"
    assert "Traceback" not in err


# ---------------------------------------------------------------------------
# The out-of-cage mark as a clock time, and the third deployment kind
# ---------------------------------------------------------------------------


def _hhmm() -> str:
    """This host's local clock, to the minute -- what an operator would type.

    Truncating to the minute puts it between 0 and 60 seconds in the past, which is
    inside every ceiling these tests use and never in the future.
    """
    return time.strftime("%H:%M")


#: **The interval a `_hhmm()` departure opens reads 0 or 1 minute, and both are right.**
#: The departure is truncated to the minute, so it is up to 60 s in the past, and a test
#: that crosses a minute boundary between typing it and reading the interval sees one
#: whole minute. An exact "0 minutes" failed the b1 branch's CI mutation sweep on its
#: *restored* run (run `36309285075`, 2026-09-27: departure 10:37, return 10:38) -- a
#: flake, not a survivor, and likely the one behind the unexplained 2026-09-25 nightly.
_UNDER_TWO_MINUTES = r"0 hours (?:0 minutes|1 minute)\b"


def test_wlx_run_takes_the_departure_as_a_clock_time(tmp_path, capsys):
    """**PI, 2026-09-20: a clock time is what an operator reads.** `--out-of-cage-ago
    SECONDS` is gone rather than aliased -- an operator who types the old flag gets an
    argparse error, not a number interpreted in a base nobody meant."""
    exit_code = main(
        [
            "run",
            "tasks/fixation_detection.py",
            *_SETUP,
            "--allocation", "tasks/allocation.py",
            "--bounds", "tasks/reference_bounds.py",
            "--root", str(tmp_path),
            "--session-id", "2027-01-14_01",
            "--subject", "testmonk",
            "--out-of-cage-at", _hhmm(),
            "--delivered-today", "0",
            "--trials", "5",
            "--set", "fix_acquisition=4.0",
            "--set", "fix_hold=0.3",
            "--set", "response_deadline=0.6",
            "--set", "target_hold=0.2",
            "--set", "fix_window=2.0",
            "--set", "target_window=3.0",
            "--set", "target_x=10.0",
        ]
    )

    assert exit_code == 0
    assert "--out-of-cage-ago" not in capsys.readouterr().out


def test_wlx_run_prints_how_long_the_animal_has_been_out(tmp_path, capsys):
    """**The visibility the PI asked for in exchange for the guard he gave up.**

    A clock time cannot be refused for being implausible the way a 1.7e9-second
    interval could, and `15:45` typed for `18:45` is three hours of slack that lands
    inside an eight-hour ceiling. So the computed interval is printed where an
    operator sees it as the session starts -- a three-hour error is then legible
    rather than silent."""
    main(
        [
            "run",
            "tasks/fixation_detection.py",
            *_SETUP,
            "--allocation", "tasks/allocation.py",
            "--bounds", "tasks/reference_bounds.py",
            "--root", str(tmp_path),
            "--session-id", "2027-01-14_01",
            "--subject", "testmonk",
            "--out-of-cage-at", _hhmm(),
            "--delivered-today", "0",
            "--trials", "2",
            "--set", "fix_acquisition=4.0",
            "--set", "fix_hold=0.3",
            "--set", "response_deadline=0.6",
            "--set", "target_hold=0.2",
            "--set", "fix_window=2.0",
            "--set", "target_window=3.0",
            "--set", "target_x=10.0",
        ]
    )

    out = capsys.readouterr().out
    assert re.search("the animal has been out " + _UNDER_TWO_MINUTES, out), out
    assert "local time" in out, "the zone the clock time was read in is stated"


def test_the_visible_interval_reads_a_three_hour_typo_as_three_hours():
    """**The mitigation Ruling 1 traded a guard for, tested at the size it exists
    for.** `15:45` typed for `18:45` is three hours, it sits comfortably inside an
    eight-hour ceiling, and no refusal will ever catch it -- this line is the whole
    of what does. Its only test asserted `0 hours 0 minutes`, which is the one value
    that would also be produced by a function that had stopped working.

    `_hours_minutes` is pure, so testing three hours needs no session and no invented
    bounded config -- the reason given for not doing this the first time was wrong.
    """
    assert _hours_minutes(3 * 3_600.0) == "3 hours 0 minutes"
    assert _hours_minutes(3 * 3_600.0 + 15 * 60.0) == "3 hours 15 minutes"


def test_the_visible_interval_says_one_hour_rather_than_one_hours():
    """A person reads this sentence once, at the moment it matters most."""
    assert _hours_minutes(3_660.0) == "1 hour 1 minute"


def test_the_visible_interval_never_reads_a_negative_duration():
    """`welfare` refuses a backwards interval before this is ever called, so the
    clamp is a second line rather than the only one -- but a formatter that printed
    `-1 hours -53 minutes` would make a refused state look like a report."""
    assert _hours_minutes(-400.0) == "0 hours 0 minutes"


def test_wlx_run_refuses_a_departure_in_the_future(tmp_path):
    """The first of the two guards that replace the wall-clock catch. A bare time is
    today's date on this host and is never rolled back to yesterday, so `23:59` typed
    in the morning is refused rather than silently becoming a departure twenty-three
    hours ago."""
    tomorrow = datetime.now().astimezone() + timedelta(hours=2)

    with pytest.raises(SystemExit, match="refused: .*in the future"):
        main(
            [
                "run",
                "tasks/fixation_detection.py",
                *_SETUP,
                "--allocation", "tasks/allocation.py",
                "--bounds", "tasks/reference_bounds.py",
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_01",
                "--subject", "testmonk",
                "--out-of-cage-at", tomorrow.isoformat(timespec="minutes"),
                "--delivered-today", "0",
                "--trials", "2",
            ]
        )


def test_wlx_run_refuses_a_departure_longer_ago_than_the_ceiling(tmp_path):
    """The second. `tasks/reference_bounds.py`'s placeholder ceiling is ten minutes,
    so an hour ago is outside it -- which is the same refusal a real eight-hour
    config gives a departure typed a day early."""
    an_hour_ago = datetime.now().astimezone() - timedelta(hours=1)

    with pytest.raises(SystemExit, match="refused: .*against a ceiling of"):
        main(
            [
                "run",
                "tasks/fixation_detection.py",
                *_SETUP,
                "--allocation", "tasks/allocation.py",
                "--bounds", "tasks/reference_bounds.py",
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_01",
                "--subject", "testmonk",
                "--out-of-cage-at", an_hour_ago.isoformat(timespec="minutes"),
                "--delivered-today", "0",
                "--trials", "2",
            ]
        )


def test_wlx_run_refuses_a_departure_that_is_not_a_time(tmp_path, capsys):
    """**The surface an operator actually touches**, which is where the worst defect
    of this whole branch got furthest.

    `--out-of-cage-ago` was `type=float` and argparse happily parsed `nan`. Every
    guard on the mark was an ordered comparison and NaN is `False` against all of
    them, so this exact command line ran a full session with its duration limit
    switched off:

        --out-of-cage-ago 0    -> ended: out_of_cage: 601 s against a ceiling of 600
        --out-of-cage-ago nan  -> ended: every block is finished
                                  400 trials, ~760 session-seconds, 13.55 mL

    A reward-delivering session to completion, unbounded, with a summary that read
    entirely normally. **A clock time closes that at the parser rather than at the
    guard** -- `datetime` accepts no spelling of `nan`, and nothing this flag can
    produce is non-finite -- and the message names what to type instead.
    `welfare._finite` still stands behind it for every other caller, which
    `test_welfare.py` covers. Asserted here rather than only there because the unit
    test would have passed while the old command line still worked: the parser is
    part of the path."""
    with pytest.raises(SystemExit):
        main(
            [
                "run",
                "tasks/fixation_detection.py",
                *_SETUP,
                "--bounds", "tasks/reference_bounds.py",
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_01",
                "--subject", "testmonk",
                "--out-of-cage-at", "nan",
                "--trials", "2",
            ]
        )

    assert "HH:MM" in capsys.readouterr().err


def test_wlx_run_can_run_a_chaired_session_with_no_head_fixation(tmp_path, capsys):
    """**Head-fixation is a property of the deployment** (PI, 2026-09-20). A chaired
    session runs, is bounded by the same out-of-cage clock, and emits no
    `HEAD_FIXED`/`HEAD_RELEASED` -- because it has none to record. The reference task
    needs a fixed head (the PI, 2026-10-11), so it runs the task's head-free copy."""
    exit_code = main(
        [
            "run",
            str(_sessions.head_free_task(tmp_path / "task")),
            *_SETUP,
            "--allocation", "tasks/allocation.py",
            "--bounds", "tasks/reference_bounds.py",
            "--root", str(tmp_path),
            "--session-id", "2027-01-14_01",
            "--subject", "testmonk",
            "--out-of-cage-at", _hhmm(),
            "--deployment", "rig-chaired",
            "--delivered-today", "0",
            "--trials", "5",
            "--set", "fix_acquisition=4.0",
            "--set", "fix_hold=0.3",
            "--set", "response_deadline=0.6",
            "--set", "target_hold=0.2",
            "--set", "fix_window=2.0",
            "--set", "target_window=3.0",
            "--set", "target_x=10.0",
        ]
    )

    assert exit_code == 0
    out = capsys.readouterr().out
    # `wlx run` is headless -- `render` is the console's, and `test_taskd.py` is
    # where the absent 4128/4129 are asserted, because that is where the card is.
    # What this proves is that the session ran at all: before 2026-09-20 preflight
    # refused every rig session with no head-fixation mark.
    assert "ended:" in out
    # No chair time is said. The warnings the flag accepts are (the final review's row 16),
    # among them the head-free one, "a chaired session's head is free".
    assert not [line for line in out.splitlines() if line.strip().startswith("chair")]


def test_the_console_reports_a_chaired_sessions_chair_time_as_unmeasured(tmp_path):
    """**Not applicable must be distinguishable from zero on the console too.**
    A chaired animal is restrained, so `chair: 0:00` would be a claim that nothing
    measured -- the trap this repository has a scar from."""
    frame = _telemetry(chair_seconds=None, deployment="rig_chaired")

    rendered = render(frame)

    line = [t for t in rendered.splitlines() if t.strip().startswith("chair:")]
    assert len(line) == 1
    assert "n/a" in line[0]
    assert "UNMEASURED" in line[0], "the word that separates absent from zero"
    assert "0:00" not in line[0]


def test_the_console_says_a_cage_side_session_has_no_restraint_at_all(tmp_path):
    """The other `None`, and a different fact about an animal: cage-side it was never
    restrained, rather than restrained and unmarked."""
    frame = _telemetry(
        chair_seconds=None, out_of_cage_seconds=None, deployment="cage_side"
    )

    line = [
        t for t in render(frame).splitlines() if t.strip().startswith("chair:")
    ]
    assert len(line) == 1
    assert "the animal is home" in line[0]


def test_the_console_still_shows_a_head_fixed_sessions_chair_clock():
    """The kind that has the marks keeps the number, formatted as a clock."""
    frame = _telemetry(chair_seconds=107.0, deployment="rig_fixed")

    assert "chair: 1:47" in render(frame)


def test_the_console_names_the_deployment_it_is_watching():
    """Read, not derived. Two kinds share one `None` for chair time, and `render`
    promises to name a field per line rather than infer one."""
    assert "deployment: rig_chaired" in render(_telemetry(deployment="rig_chaired"))


def test_the_console_warns_as_the_out_of_cage_limit_approaches():
    """**PI, 2026-09-20.** The console showed the clock and nothing drew attention as
    it ran out, so a session ended as an interruption rather than as a deadline an
    operator had been working towards. The warning is high on the screen, beside the
    stop reason, because that is where a person looks when something is wrong."""
    frame = _telemetry(duration_warning="out_of_cage: subject 'A' has 900 s left")

    rendered = render(frame)

    assert "WARNING: out_of_cage: subject 'A' has 900 s left" in rendered
    assert rendered.index("WARNING:") < rendered.index("fluid session:")


def test_the_console_is_quiet_when_there_is_nothing_to_warn_about():
    """A warning line that is always present is a line nobody reads."""
    assert "WARNING" not in render(_telemetry(duration_warning=None))


# ---------------------------------------------------------------------------
# `render` and schema 7 (P4d-2b b1)
# ---------------------------------------------------------------------------


def test_console_names_the_task_allocation_and_bounded_config():
    rendered = render(_telemetry())

    assert (
        "  task: tasks/fixation_detection.py  allocation: tasks/allocation.py"
        "  bounds: tasks/reference_bounds.py"
    ) in rendered.splitlines()


def test_console_names_an_absent_allocation_and_bounded_config():
    """An empty allocation is the provisional one and an empty bounds path means
    nobody named the file: both said, never printed as nothing."""
    rendered = render(_telemetry(allocation="", bounds_config=""))

    assert "allocation: PROVISIONAL (none given)" in rendered
    assert "bounds: not given" in rendered


def test_console_reads_fluid_today_against_the_days_floor():
    known = render(_telemetry(fluid_today_ml=61.25)).splitlines()
    unknown = render(_telemetry(fluid_today_ml=None))

    assert "  fluid today: 61.25 mL of a 250.00 mL floor" in known
    assert "fluid today: UNKNOWN" in unknown
    assert "(floor 250.00 mL)" in unknown


def test_console_reads_the_out_of_cage_clock_against_its_limit():
    rendered = render(_telemetry(out_of_cage_seconds=96.0, out_of_cage_limit_s=600.0))

    assert "  out of cage: 1:36 of 10:00" in rendered.splitlines()


def test_console_says_no_reward_yet_rather_than_a_time():
    assert "  last reward: none yet" in render(
        _telemetry(last_reward_at=None)
    ).splitlines()


def test_console_prints_the_last_rewards_clock_time():
    at = 1_700_000_000.0
    expected = time.strftime("%H:%M:%S", time.localtime(at))

    assert f"  last reward: at {expected}" in render(
        _telemetry(last_reward_at=at)
    ).splitlines()


@pytest.mark.parametrize("at", [float("nan"), float("inf"), float("-inf")])
def test_console_says_a_reward_instant_that_is_not_a_number_is_unknown(at):
    """m1: `welfare.deliver` stores a `wall_now` that is not a number rather than
    refusing it, since it bounds nothing (its docstring), so a frame can carry one.
    `time.localtime` raised on it, and the whole screen went with it."""
    assert "  last reward: unknown" in render(_telemetry(last_reward_at=at)).splitlines()


def test_console_lists_every_parameter_with_its_range_or_its_ceiling():
    rendered = render(
        _telemetry(
            params=(
                ParamRow("fix_hold", "s", 0.1, 1.0, 0.3, False),
                ParamRow("reward_correct", "mL", 0.0, 10.0, 0.05, True),
                ParamRow("target_appearance", "", None, None, None, False),
                ParamRow("fix_window", "deg", None, 5.0, 2.0, False),
            )
        )
    ).splitlines()

    assert "  param: fix_hold 0.30 s (range 0.1 to 1 s)" in rendered
    assert "  param: reward_correct 0.05 mL (welfare ceiling 10.00 mL)" in rendered
    assert "  param: target_appearance unset (no declared range)" in rendered
    assert "  param: fix_window 2.00 deg (range open to 5 deg)" in rendered


def test_console_shows_a_setting_holding_a_position_eccentricity_and_direction_first():
    """XC-401: `wlx console`'s parameter line shows a setting whose value is a whole position in
    the rig's words, eccentricity and direction first with its (x, y) beside them, its unit in
    them; and a staged change carrying the words of a position, or a word, prints it, where
    `_value` formatted every staged value as a number."""
    rendered = render(_telemetry(
        params=(ParamRow("target_pos", "deg", None, None, None, False,
                         "27.236° at 45° · (x, y) (20, 20)"),),
        staged=(Staged(name="target_pos", was="8° at 0° · (x, y) (8, 0)",
                       now="8° at 45° · (x, y) (5.675, 5.675)", by=Box("jake"), bounded=False),),
    )).splitlines()

    assert "  param: target_pos 27.236° at 45° · (x, y) (20, 20) (no declared range)" in rendered
    assert any(line.startswith("  staged: target_pos 8° at 0° · (x, y) (8, 0) -> "
                               "8° at 45° · (x, y) (5.675, 5.675) by jake") for line in rendered)


def test_console_shows_a_setting_holding_a_look_in_the_rigs_words():
    """XC-420 closed: a setting whose value is a look travels as the rig's words, `value` null
    (`ParamRow.words`), and `wlx console`'s parameter line prints the words, never *unset*."""
    rendered = render(_telemetry(params=(
        ParamRow("distractor_appearance", "appearance", None, None, None, False,
                 words="Disc: color isohue red"),),
    )).splitlines()

    assert ("  param: distractor_appearance Disc: color isohue red (no declared range)"
            in rendered)


def test_console_shows_a_staged_value_that_is_no_number_or_word_as_written():
    """XC-401's second fix round: a staged value that is neither a number nor a word -- a pair a
    setting not declared a position holds, arriving as a list -- is printed as written, where
    formatting it as a number raised and `wlx console` showed nothing."""
    rendered = render(_telemetry(staged=(
        Staged(name="span", was=[0.3, 0.6], now=[0.4, 0.6], by=Box("jake"), bounded=False),),
    )).splitlines()

    assert any(line.startswith("  staged: span [0.3, 0.6] -> [0.4, 0.6] by jake")
               for line in rendered)


def test_console_lists_the_recent_outcomes_oldest_first():
    assert "  recent (oldest first): correct hang no_fixation" in render(
        _telemetry(recent_outcomes=("correct", "hang", "no_fixation"))
    ).splitlines()
    assert "  recent: none yet" in render(_telemetry()).splitlines()


# ---------------------------------------------------------------------------
# A departure far from now: the confirmation, and the amendment
# ---------------------------------------------------------------------------
#
# **PI, 2026-09-20:** *"if a number is input that is more than 30 min from the
# current time, a warning should appear that the experimenter must click through to
# confirm. There should also be an option to update the time if necessary, but a
# reason should be given and the experimenter name logged."*
#
# **`tasks/reference_bounds.py` cannot reach this band**, and that is worth knowing
# before reading these tests rather than after: its `out_of_cage` ceiling is a
# deliberately implausible ten minutes, so anything more than thirty minutes ago is
# refused outright by the ceiling long before a confirmation is offered. Every test
# here therefore writes its own bounded config with an eight-hour ceiling -- the
# institutional figure S8 5.2 item 4 states -- which is also the only shape in
# which the confirmation band exists at all.

_FAR_BOUNDS = '''\
"""A bounded config for the confirmation band: a real eight-hour ceiling.

`tasks/reference_bounds.py`'s ten minutes is a placeholder by design, and it is
shorter than the thirty-minute confirmation threshold, so the band between them is
empty there. This is a test fixture and never leaves the suite.
"""

from wl_xcon.bounds import Bounds, Ceiling, Floor

BOUNDS = Bounds(
    subject="testmonk",
    ceilings={
        "reward_correct": Ceiling(value=0.05, maximum=10.0, unit="mL"),
        "out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s"),
    },
    minima={"daily_fluid": Floor(value=20.0, unit="mL")},
)
'''


def _far_bounds(tmp_path) -> str:
    path = tmp_path / "far_bounds.py"
    path.write_text(_FAR_BOUNDS, encoding="utf-8")
    return str(path)


def _hours_ago(hours: float) -> str:
    """A clock time `hours` in the past, with its date, as an operator would type it
    for an overnight or early-morning departure."""
    when = datetime.now().astimezone() - timedelta(hours=hours)
    return when.isoformat(timespec="minutes")


#: What every `wlx run` here runs in: the stand-in rig's direct view, which the
#: reference tasks are written for.
_SETUP = ("--rig", RIG_FILE, "--view", "direct", "--kind", "training", "--accept-warnings")


def _run_args(tmp_path, *extra: str) -> list:
    return [
        "run",
        "tasks/fixation_detection.py",
        *_SETUP,
        "--allocation", "tasks/allocation.py",
        "--bounds", _far_bounds(tmp_path),
        "--root", str(tmp_path),
        "--session-id", "2027-01-14_01",
        "--subject", "testmonk",
        "--delivered-today", "0",
        "--trials", "2",
        *_TASK_SETS,
        *extra,
    ]


def test_wlx_run_runs_at_the_rig_files_refresh(tmp_path, monkeypatch):
    """`wlx run`'s `1 / 240` is gone (build E's Task 7): its session runs at the rig file's refresh,
    on a no-op display in the rig file's mode (`display.NoOp.at`). A rig file at 120 Hz: the
    session's frame period 1/120, its display's mode 120 Hz, and its trials' times in it."""
    from wl_xcon import display, taskd

    rig = tmp_path / "rig120.py"
    rig.write_text("from dataclasses import replace\nfrom _rig import RIG as _STAND_IN\n"
                   "RIG = replace(_STAND_IN, refresh_hz=120.0)\n", encoding="utf-8")
    seen = []
    real = taskd.Session.run

    def run(self):
        seen.append((self.spec.frame_period, self.display.mode()))
        return real(self)

    monkeypatch.setattr(taskd.Session, "run", run)
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index("--rig") + 1] = str(rig)
    assert _main_uninterrupted(argv) == 0
    ((period, mode),) = seen
    assert period == 1 / 120 and mode.refresh_mhz == 120_000
    assert mode == display.NoOp.at(_load_rig(rig)).mode()


def test_wlx_run_requires_the_setup(tmp_path, capsys):
    """Direct-view spec §3: the operator chooses at session start, and there is no
    default."""
    argv = [a for a in _run_args(tmp_path, "--out-of-cage-at", _hhmm()) if a not in ("--view", "direct")]
    with pytest.raises(SystemExit) as exited:
        main(argv)
    assert exited.value.code == 2
    assert "--view" in capsys.readouterr().err


def test_wlx_run_requires_what_the_session_is_for(tmp_path, capsys):
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    at = argv.index("--kind")
    with pytest.raises(SystemExit) as exited:
        main(argv[:at] + argv[at + 2:])
    assert exited.value.code == 2
    assert "--kind" in capsys.readouterr().err


def test_wlx_run_records_what_the_session_is_for(tmp_path):
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index("--kind") + 1] = "piloting"

    assert _main_uninterrupted(argv) == 0

    config = json.loads((tmp_path / "2027-01-14_01" / "xcon" / "config.json").read_text())
    assert config["session_kind"] == "piloting"


def test_wlx_run_refuses_a_task_the_other_setups_field_cannot_show_before_anything_is_recorded(
    tmp_path,
):
    """Review Focus 1, revised by XC-352's A12 (the PI, 2026-10-11; the final review's M1): a
    task written for the other setup is a warning, and one the chosen setup's field cannot show
    is refused, before the session opens -- so no departure is marked for a session that cannot
    run, and no session directory exists."""
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index("direct")] = "stereoscope"
    argv += ["--subject-settings", "tasks/reference_subject.py"]
    text = Path("tasks/fixation_detection.py").read_text(encoding="utf-8")
    old = 'Param("target_x", unit="deg", start=10.0)'
    assert text.count(old) == 1
    far = tmp_path / "far_detection.py"
    far.write_text(text.replace(old, 'Param("target_x", unit="deg", start=16.0)'), encoding="utf-8")
    argv[1] = str(far)
    argv[argv.index("target_x=10.0")] = "target_x=16.0"

    with pytest.raises(SystemExit) as refused:
        main(argv)

    # The setups' mismatch is a warning (XC-352's A12); the reference task starting at ±16°,
    # beyond the stereoscope's ±12° mask, still refuses, before anything is recorded (the range
    # that reached 16° is gone, so the task that starts there stands for it: an open side is held
    # at its start at load).
    assert "stimulus-off-screen" in str(refused.value) and "wrong-setup" not in str(refused.value)
    assert not (tmp_path / "2027-01-14_01").exists()


def test_wlx_run_runs_the_reference_task_in_a_chaired_session_once_its_head_warning_is_accepted(
    tmp_path,
):
    """Engine spec §20.1 (XC-277): the reference task needs a fixed head (the PI, 2026-10-11; the
    engine C1 plan's Appendix B, item 31), and in a chaired session that is a warning, not a
    refusal (the PI, 2026-10-11: "warnings are more appropriate most of the time"). Unaccepted it
    is listed, saying why, before anything is recorded, as every warning `wlx run` meets is;
    accepted, the session runs and `warnings.jsonl` records it."""
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--deployment", "rig-chaired")

    with pytest.raises(SystemExit) as unaccepted:
        main([a for a in argv if a != "--accept-warnings"])
    said = str(unaccepted.value)
    assert not (tmp_path / "2027-01-14_01").exists()
    assert main(argv) == 0

    assert "its warnings are" in said and "head-not-fixed" in said and "no head tracking" in said
    rows = [json.loads(line) for line in
            (tmp_path / "2027-01-14_01" / "xcon" / "warnings.jsonl").read_text().splitlines()]
    (head,) = [row for row in rows if row["code"] == "head-not-fixed"]
    assert head["how"] == "--accept-warnings" and "rig_chaired" in head["detail"]


def test_wlx_check_holds_the_task_object_to_its_declarations(tmp_path, capsys):
    """`wlx check` is the guardrail a person runs (this file's docstring): a setting with no meaning
    is refused there too."""
    text = Path("tasks/fixation_detection.py").read_text()
    was = '        Param("fix_hold", unit="s", low=0.0, high=10.0, start=0.3, why=HOLD_WHY_10),\n'
    assert text.count(was) == 1
    unexplained = tmp_path / "unexplained.py"
    unexplained.write_text(text.replace(
        was, was + '        Param("cue_delay", unit="s", low=0.0, high=1.0, start=0.2),\n'))

    assert main(["check", str(unexplained), "--rig", RIG_FILE, "--allocation", ALLOCATION]) == 1
    assert "undeclared-meaning" in capsys.readouterr().out


def test_wlx_run_refuses_a_calibration_its_bounds_file_cannot_pay_before_anything_is_recorded(
    tmp_path, monkeypatch
):
    """The Task 7 review's I2: `wlx run` takes no pre-flight, so a calibration on a bounds file
    without `reward_calibration` (`_FAR_BOUNDS`, as every animal's file was) is refused before its
    session opens, with the `reward entries` item's sentence naming the file and the line to add,
    half its `reward_correct` with the same maximum -- never a `KeyError` at its first hold. The
    detection task, paying through `reward_correct`, is not refused by it."""
    bounds = _far_bounds(tmp_path)
    argv = ["run", "tasks/calibration.py", *_SETUP, "--allocation", "tasks/allocation.py",
            "--bounds", bounds, "--root", str(tmp_path), "--session-id", "2027-01-14_01",
            "--subject", "testmonk", "--delivered-today", "0", "--trials", "2",
            "--set", "target_x=0", "--set", "target_y=0", "--out-of-cage-at", _hhmm()]

    with pytest.raises(SystemExit) as refused:
        main(argv)

    said = str(refused.value)
    assert said.startswith("task refused, session not started, nothing recorded: ")
    assert "'reward_calibration'" in said and bounds in said
    assert '"reward_calibration": Ceiling(value=0.025, maximum=10, unit="mL"),' in said
    assert not (tmp_path / "2027-01-14_01").exists() and not (tmp_path / "sessions").exists()


def test_wlx_run_refuses_a_task_its_kind_does_not_accept_before_anything_is_recorded(
    tmp_path, monkeypatch
):
    """A stand-in finding: none is accepted in fewer kinds since COL-02's revision (2026-10-11)."""
    monkeypatch.setattr(cli, "check_task", lambda *a, **k: [Finding(
        "color-on-default", "names colors", blocking=False, accepted_in=NOT_RECORDING)])
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index("--kind") + 1] = "recording"

    with pytest.raises(SystemExit) as refused:
        main(argv)

    assert "task refused, session not started, nothing recorded" in str(refused.value)
    assert "color-on-default" in str(refused.value)
    assert not (tmp_path / "2027-01-14_01").exists()


def test_wlx_run_runs_on_the_default_when_the_record_will_not_load_once_that_is_accepted(tmp_path):
    """XC-352's E1 (the PI, 2026-10-11): the default stands in, with a warning saying why, which
    the flag accepts; the session's config.json names the default."""
    (tmp_path / "cal.json").write_text("{")
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index(RIG_FILE)] = str(naming(tmp_path / "rig", str(tmp_path / "cal.json")))

    assert _main_uninterrupted(argv) == 0

    folder = tmp_path / "2027-01-14_01" / "xcon"
    assert json.loads((folder / "config.json").read_text())["calibration"]["id"] == "srgb-standard"
    codes = [json.loads(line)["code"] for line in (folder / "warnings.jsonl").read_text().splitlines()]
    assert codes[:2] == ["calibration record", "default calibration"]


def test_wlx_run_runs_its_rig_file_once(tmp_path):
    """The engine B final review: `wlx run` ran the rig file twice, once for the setup and
    once for the calibration. One load gives both."""
    ran = tmp_path / "ran.txt"
    rig = tmp_path / "rig" / "rig.py"
    rig.parent.mkdir()
    rig.write_text(
        "from pathlib import Path\n"
        f"with Path({str(ran)!r}).open('a', encoding='utf-8') as ran:\n"
        "    ran.write('ran\\n')\n"
        "from _rig import RIG\n",
        encoding="utf-8",
    )
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index(RIG_FILE)] = str(rig)

    assert main(argv) == 0
    assert ran.read_text(encoding="utf-8").splitlines() == ["ran"]


def _animal_bounds(folder: Path, subject: str) -> str:
    """`_FAR_BOUNDS` for `subject`, written as `folder`'s bounds.py: an animal folder's layout."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "bounds.py"
    path.write_text(_FAR_BOUNDS.replace('subject="testmonk"', f'subject="{subject}"'),
                    encoding="utf-8")
    return str(path)


def _as_animal(argv: list, bounds: str, subject: str) -> list:
    argv = list(argv)
    argv[argv.index("--bounds") + 1] = bounds
    argv[argv.index("--subject") + 1] = subject
    return argv


def test_wlx_run_lists_a_bad_id_with_its_warnings(tmp_path):
    """The rig readings design §4: `wlx run --subject ZiggyStardust` gives no animal ID, which is a
    warning among the rest, never a refusal: without `--accept-warnings` the session does not start
    and nothing is recorded, saying `animal ID`; with it the session runs, and `warnings.jsonl`
    records it. `wlx run` has no `--subjects`, so it never says `animal ID shared`."""
    bounds = _animal_bounds(tmp_path / "subjects" / "ZiggyStardust", "ZiggyStardust")
    argv = _as_animal(_run_args(tmp_path, "--out-of-cage-at", _hhmm()), bounds, "ZiggyStardust")

    with pytest.raises(SystemExit) as refused:
        main([a for a in argv if a != "--accept-warnings"])
    said = str(refused.value)
    assert not (tmp_path / "2027-01-14_01").exists()
    assert main(argv) == 0

    assert "its warnings are" in said and "animal ID: the folder 'ZiggyStardust'" in said
    rows = [json.loads(line) for line in
            (tmp_path / "2027-01-14_01" / "xcon" / "warnings.jsonl").read_text().splitlines()]
    (row,) = [r for r in rows if r["code"] == "animal ID"]
    assert row["how"] == "--accept-warnings" and "subject_unrepresentable" in row["detail"]
    assert "animal ID shared" not in {r["code"] for r in rows}


def _spec_of(monkeypatch) -> list:
    """Every `SessionSpec` a `Session` is built with, from here on."""
    from wl_xcon import taskd

    specs: list = []
    built = taskd.Session.__init__

    def keeping(self, spec, *args, **kwargs):
        specs.append(spec)
        built(self, spec, *args, **kwargs)

    monkeypatch.setattr(taskd.Session, "__init__", keeping)
    return specs


def test_wlx_run_reads_the_nickname_beside_bounds_named_as_its_subject(tmp_path, monkeypatch):
    """`--bounds subjects/Ziggy/bounds.py --subject Ziggy` is an animal folder's layout, and the
    session's Nickname is that folder's `nickname.txt`; a `--bounds` in a folder named otherwise
    has none, whatever file sits beside it."""
    specs = _spec_of(monkeypatch)
    ziggy = tmp_path / "subjects" / "Ziggy"
    bounds = _animal_bounds(ziggy, "Ziggy")
    (ziggy / "nickname.txt").write_text("Ziggy Stardust\n", encoding="utf-8")
    elsewhere = tmp_path / "subjects" / "Other"
    other = _animal_bounds(elsewhere, "Ziggy")
    (elsewhere / "nickname.txt").write_text("Not Ziggy", encoding="utf-8")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()

    assert main(_as_animal(_run_args(tmp_path / "a", "--out-of-cage-at", _hhmm()), bounds,
                           "Ziggy")) == 0
    assert main(_as_animal(_run_args(tmp_path / "b", "--out-of-cage-at", _hhmm()), other,
                           "Ziggy")) == 0

    assert [spec.nickname for spec in specs] == ["Ziggy Stardust", None]
    warned = tmp_path / "a" / "2027-01-14_01" / "xcon" / "warnings.jsonl"
    codes = {json.loads(line)["code"] for line in warned.read_text().splitlines()}
    assert not codes & {"animal ID", "nickname not used"}, "ziggy is an ID; its Nickname is used"


def test_wlx_run_lists_its_warnings_and_starts_only_once_they_are_accepted(tmp_path):
    argv = [a for a in _run_args(tmp_path, "--out-of-cage-at", _hhmm()) if a != "--accept-warnings"]

    with pytest.raises(SystemExit) as refused:
        main(argv)

    assert "default calibration" in str(refused.value) and "--accept-warnings" in str(refused.value)
    assert not (tmp_path / "2027-01-14_01").exists()


def test_wlx_run_runs_on_a_calibration_dated_after_today_once_its_warning_is_accepted(tmp_path):
    """XC-352's E2 (the PI, 2026-10-11): a warning, listed and accepted by the flag; without the
    flag nothing is recorded."""
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index(RIG_FILE)] = _dated_after_today(tmp_path)
    unflagged = [a for a in argv if a != "--accept-warnings"]

    with pytest.raises(SystemExit) as refused:
        main(unflagged)
    assert "calibration age" in str(refused.value) and "--accept-warnings" in str(refused.value)
    assert not (tmp_path / "2027-01-14_01").exists()

    assert _main_uninterrupted(argv) == 0
    rows = (tmp_path / "2027-01-14_01" / "xcon" / "warnings.jsonl").read_text()
    assert '"code": "calibration age"' in rows


def test_wlx_run_records_the_warnings_its_flag_accepted(tmp_path):
    assert main(_run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--as", "jake")) == 0

    rows = [json.loads(line) for line in
            (tmp_path / "2027-01-14_01" / "xcon" / "warnings.jsonl").read_text().splitlines()]
    assert [(r["code"], r["how"], r["by"]) for r in rows] == [
        ("default calibration", "--accept-warnings", {"kind": "box", "name": "jake"}),
        ("contrast-on-default", "--accept-warnings", {"kind": "box", "name": "jake"})]
    assert {(r["how"], r["by"]["name"]) for r in rows} == {("--accept-warnings", "jake")}


def test_wlx_run_accepts_its_warnings_before_the_departure_is_marked(tmp_path, monkeypatch):
    """The plan review's minor: what the flag accepted is written first, inside the `try` whose
    `finally` ends the session. A write that fails there leaves no departure on record, so no
    return is owed for an animal this session never marked out of its cage."""
    def full(*args, **kwargs):
        raise OSError("no space left on the device")

    monkeypatch.setattr("wl_xcon.record.SessionRecord.warning", full)

    with pytest.raises(OSError, match="no space left"):
        main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert _kinds(tmp_path) == ["session opened", "session ended"]


def test_wlx_run_says_a_refused_tasks_findings_through_the_terminal_guard(tmp_path, monkeypatch):
    """The refusal before anything is recorded quotes the task too."""
    monkeypatch.setattr(cli, "check_task", lambda *a, **k: [
        Finding("bad\x9bcode", "forged\x1b[2J\nSTOPPED: forged")])

    with pytest.raises(SystemExit) as refused:
        main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert "\n  bad\ufffdcode: forged\ufffd[2J\ufffdSTOPPED: forged" in str(refused.value)
    assert "\x1b" not in str(refused.value) and "\x9b" not in str(refused.value)


def test_wlx_run_says_its_warnings_through_the_terminal_guard(tmp_path, monkeypatch):
    """Its refusal quotes the task's warnings, so it reaches the terminal through
    `_printable`, as `wlx check`'s lines do."""
    monkeypatch.setattr(cli, "check_task", lambda *a, **k: [Finding(
        "contrast-on-default", "forged\x1b[2J", blocking=False, accepted_in=("training",))])
    argv = [a for a in _run_args(tmp_path, "--out-of-cage-at", _hhmm()) if a != "--accept-warnings"]

    with pytest.raises(SystemExit) as refused:
        main(argv)

    assert "contrast-on-default: forged\ufffd[2J" in str(refused.value)
    assert "\x1b" not in str(refused.value)


def _warned(tmp_path) -> list[str]:
    path = tmp_path / "2027-01-14_01" / "xcon" / "warnings.jsonl"
    return [json.loads(line)["code"] for line in path.read_text().splitlines()]


def test_wlx_run_in_the_stereoscope_without_settings_runs_on_the_nominal_half_ipd(tmp_path):
    """XC-352's C6 (the PI, 2026-10-11): a warning, accepted by the flag; the record says the
    half-IPD was nominal."""
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index("tasks/fixation_detection.py")] = _either_task(tmp_path, 10.0)
    argv[argv.index("direct")] = "stereoscope"

    assert _main_uninterrupted(argv) == 0

    assert "nominal half-IPD" in _warned(tmp_path)
    setup = json.loads((tmp_path / "2027-01-14_01" / "xcon" / "config.json").read_text())["setup"]
    assert (setup["half_ipd_cm"], setup["half_ipd_nominal"]) == (1.6, True)


def test_wlx_run_warns_of_subject_settings_in_direct_view_and_records_none(tmp_path):
    """XC-352's H4: direct view reads nothing from them, which a warning says; the record names
    no settings file, since none was read."""
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--subject-settings", "tasks/reference_subject.py")

    assert _main_uninterrupted(argv) == 0

    assert "settings not read" in _warned(tmp_path)
    config = json.loads((tmp_path / "2027-01-14_01" / "xcon" / "config.json").read_text())
    assert config["versions"]["subject_settings"] == ""


def test_wlx_run_runs_on_another_animals_settings_with_a_warning(tmp_path):
    """XC-352's C8 (the PI, 2026-10-11), through `wlx run`: built for the half-IPD those settings
    give (1.7 cm, not the nominal 1.6), which the record names (Task 7's review, M1)."""
    other = tmp_path / "b.py"
    other.write_text(
        "from wl_xcon.geometry import SubjectSettings\n"
        "SETTINGS = SubjectSettings(subject='B', half_ipd_cm=1.7)\n",
        encoding="utf-8",
    )
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--subject-settings", str(other))
    argv[argv.index("tasks/fixation_detection.py")] = _either_task(tmp_path, 10.0)
    argv[argv.index("direct")] = "stereoscope"

    assert _main_uninterrupted(argv) == 0

    assert "another animal's settings" in _warned(tmp_path)
    setup = json.loads((tmp_path / "2027-01-14_01" / "xcon" / "config.json").read_text())["setup"]
    assert (setup["half_ipd_cm"], setup["half_ipd_nominal"]) == (1.7, False)


def test_wlx_run_refuses_direct_view_on_a_rig_whose_housings_are_unmeasured(tmp_path):
    """Review Focus 2, through `wlx run`."""
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index(RIG_FILE)] = "tasks/rig.py"

    with pytest.raises(SystemExit) as refused:
        main(argv)
    assert str(refused.value).startswith("refused: direct view's field excludes")
    assert not (tmp_path / "2027-01-14_01").exists()


def test_wlx_run_runs_an_either_task_in_the_stereoscope_and_records_it(tmp_path):
    """The whole path in the other setup: an either-task that fits the mask, the
    reference animal's half-IPD, and the record saying so."""
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--subject-settings", "tasks/reference_subject.py")
    argv[argv.index("tasks/fixation_detection.py")] = _either_task(tmp_path, 10.0)
    argv[argv.index("direct")] = "stereoscope"

    assert _main_uninterrupted(argv) == 0

    config = json.loads((tmp_path / "2027-01-14_01" / "xcon" / "config.json").read_text())
    assert config["setup"]["view"] == "stereoscope"
    assert config["setup"]["half_ipd_cm"] == 1.6
    assert config["versions"]["rig"] == RIG_FILE
    assert config["versions"]["subject_settings"] == "tasks/reference_subject.py"


def _notes(tmp_path) -> list:
    path = tmp_path / "2027-01-14_01" / "xcon" / "welfare_notes.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def _main_uninterrupted(argv: list) -> int:
    """`main(argv)`, with an escaping `KeyboardInterrupt` turned into a failure.

    **A `KeyboardInterrupt` that escapes a test ends the whole pytest run**, not the
    test: pytest treats it as the person at the terminal stopping everything (final
    review M3). So every test here that drives Ctrl-C through `main` calls it through
    this, and a regression that lets the interrupt out fails that one test instead of
    aborting the suite around it."""
    try:
        return main(argv)
    except KeyboardInterrupt:
        pytest.fail("KeyboardInterrupt escaped main(): Ctrl-C must end the run cleanly")


def test_a_far_departure_is_refused_when_nobody_can_be_asked(tmp_path):
    """**The non-interactive path must not proceed in silence.**

    `wlx run` is a command line that may have no terminal behind it -- a wrapper, a
    scheduler, or `console`'s `labhost` surface (not a process of its own). A
    confirmation nobody made is worse than no confirmation, because the record then
    says a person saw a five-hour departure and nobody did. So it refuses, and the
    message names the flag that is the honest way to say it out loud."""
    with pytest.raises(SystemExit) as refused:
        main(_run_args(tmp_path, "--out-of-cage-at", _hours_ago(5)))

    assert "--confirm-out-of-cage" in str(refused.value)
    assert "no terminal" in str(refused.value)


def test_the_flag_is_the_non_interactive_confirmation_and_says_so(tmp_path):
    """An explicit flag is a deliberate statement, so it is accepted -- and it is
    recorded as having come from a flag rather than from a person at a terminal,
    because a wrapper with it baked in is exactly how the ruling would be defeated
    quietly."""
    exit_code = main(
        _run_args(
            tmp_path, "--out-of-cage-at", _hours_ago(5), "--confirm-out-of-cage"
        )
    )

    assert exit_code == 0
    rows = _notes(tmp_path)
    assert [row["kind"] for row in rows] == [
        "session opened", "departure", "departure confirmed",
        "return not recorded", "session ended",
    ]
    assert rows[2]["how"] == "--confirm-out-of-cage, with no terminal attached"
    # b2b spec §6: a confirmation given without `--as` is a blank box name, the one
    # place one is allowed; the process's own rows name nobody, as null (Ruling 4).
    assert [row["by"] for row in rows[1:3]] == [{"kind": "box", "name": ""}] * 2
    assert [rows[i]["by"] for i in (0, 3, 4)] == [None, None, None]


def test_a_near_departure_asks_nothing_and_writes_no_confirmation(tmp_path):
    """The ordinary session is untouched: no prompt, no flag needed, no confirmation
    or amendment row. A confirmation that appeared every session would be clicked
    past every session. (P4d-2a: `left_cage` now writes its own `departure` row
    unconditionally, and nobody is here to take the return either, so the run still
    ends with a `return not recorded` row -- neither is what this test is about.)"""
    assert main(_run_args(tmp_path, "--out-of-cage-at", _hhmm())) == 0
    assert _kinds(tmp_path) == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    # b2b spec §6: a departure given at the terminal without `--as` is a blank box name.
    (departure,) = [row for row in _notes(tmp_path) if row["kind"] == "departure"]
    assert departure["by"] == {"kind": "box", "name": ""}


def test_an_interactive_run_asks_and_a_person_can_confirm(tmp_path, monkeypatch):
    """With a terminal, it asks. The answer is a person's act, which is the whole
    content of the ruling."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "confirm")

    exit_code = main(_run_args(tmp_path, "--out-of-cage-at", _hours_ago(5)))

    assert exit_code == 0
    rows = _notes(tmp_path)
    # P4d-2a: the return prompt asks too, at the terminal this test also fakes --
    # and its fixed `"confirm"` answer is not a clock time three times running.
    assert [row["kind"] for row in rows] == [
        "session opened", "departure", "departure confirmed",
        "return not recorded", "session ended",
    ]
    assert rows[2]["how"] == "confirmed at the terminal"
    assert rows[2]["by"] == {"kind": "box", "name": ""}, "confirmed at the terminal without --as"


def test_an_interactive_run_stops_when_the_person_does_not_confirm(
    tmp_path, monkeypatch
):
    """Anything that is not a confirmation is a refusal, including end-of-input. A
    prompt whose default is "proceed" is the silent path wearing a question mark."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "")

    with pytest.raises(SystemExit) as refused:
        main(_run_args(tmp_path, "--out-of-cage-at", _hours_ago(5)))

    assert "not confirmed" in str(refused.value)
    # Task 9 fix round 1: `session.open()` runs right after the `Session` is
    # built, ahead of this prompt -- an administrative timestamp, not a welfare
    # mark, so it survives the refusal even though the departure itself does not.
    # `main`'s outer `finally` closes it too, on this path as on every other, so
    # `session ended` follows it rather than leaving the clock open.
    assert _kinds(tmp_path) == ["session opened", "session ended"]


def test_an_interrupted_departure_prompt_exits_130_with_the_clock_closed(
    tmp_path, monkeypatch
):
    """Task 9 fix round 1. `_settle_departure`'s interactive prompts run through
    `_ask`, which turns end-of-input into a quiet `""` but leaves
    `KeyboardInterrupt` to propagate -- before this fix it escaped `main`
    altogether as a raw `KeyboardInterrupt` (a traceback, and no `session ended`
    for the `session opened` row already on record), unlike the return prompt,
    which `_close_interval` already turns into exit 130. Ctrl-C here now does the
    same: exit 130, no departure mark, and the in-session clock still closed."""

    def interrupt(_prompt=""):
        raise KeyboardInterrupt

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", interrupt)

    exit_code = _main_uninterrupted(
        _run_args(tmp_path, "--out-of-cage-at", _hours_ago(5))
    )

    assert exit_code == 130
    assert _kinds(tmp_path) == ["session opened", "session ended"]


def test_an_interactive_run_can_amend_the_time_with_a_reason_and_a_name(
    tmp_path, monkeypatch
):
    """**The option the PI asked for beside the confirmation.** The amended time is
    what the session is bounded by, and the row says who changed it and why."""
    answers = iter(
        ["amend", _hours_ago(0.2), "typed 08:45 for 18:45", "jake", "now"]
    )
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    exit_code = main(_run_args(tmp_path, "--out-of-cage-at", _hours_ago(5)))

    assert exit_code == 0
    rows = _notes(tmp_path)
    # P4d-2a: the return prompt asks too, at the same terminal, and this run's last
    # answer -- "now" -- takes it.
    assert [row["kind"] for row in rows] == [
        "session opened", "departure", "departure amended", "returned",
        "session ended",
    ]
    assert rows[2]["reason"] == "typed 08:45 for 18:45"
    assert rows[2]["by"] == {"kind": "box", "name": "jake"}
    assert rows[2]["was"] != rows[2]["now"]


def test_the_departure_row_says_who_gave_it_and_how(tmp_path, monkeypatch):
    """**Final review M5.** The `departure` row read `by=""` and `how="terminal"`
    whatever happened: with `--as jake` and no terminal attached at all, it named
    nobody and a terminal nobody sat at. It now carries what `_settle_departure`
    knew -- the flag the time came from and `--as`, or the person who amended it at
    the terminal and that they did."""
    assert main(_run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--as", "jake")) == 0
    departure = next(row for row in _notes(tmp_path) if row["kind"] == "departure")
    assert (departure["by"], departure["how"]) == ({"kind": "box", "name": "jake"}, "--out-of-cage-at")

    amended = tmp_path / "amended"
    amended.mkdir()
    answers = iter(["amend", _hours_ago(0.2), "typed 08:45 for 18:45", "sam", "now"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    assert main(_run_args(amended, "--out-of-cage-at", _hours_ago(5))) == 0
    departure = next(row for row in _notes(amended) if row["kind"] == "departure")
    assert (departure["by"], departure["how"]) == ({"kind": "box", "name": "sam"}, "amended at the terminal")


def test_an_amendment_can_be_made_without_a_terminal_too(tmp_path):
    """Same three things, stated as flags. The interactive prompt is a way of
    supplying them, not a second rule about what an amendment is."""
    exit_code = main(
        _run_args(
            tmp_path,
            "--out-of-cage-at", _hours_ago(5),
            "--amend-out-of-cage-to", _hhmm(),
            "--amend-reason", "wl-works pushed the wrong departure",
            "--as", "jake",
        )
    )

    assert exit_code == 0
    rows = _notes(tmp_path)
    # P4d-2a: no terminal and no console attached, so nobody can take the return
    # either -- that is a `return not recorded` row, not a second rule about what an
    # amendment is.
    assert [row["kind"] for row in rows] == [
        "session opened", "departure", "departure amended",
        "return not recorded", "session ended",
    ]
    assert rows[2]["how"] == "--amend-out-of-cage-to"
    assert "local" in rows[2]["now_local"]


def test_an_amendment_with_no_reason_is_refused(tmp_path):
    """No default and no blank: the reason is the row's whole reason for existing."""
    with pytest.raises(SystemExit, match="refused: .*no reason"):
        main(
            _run_args(
                tmp_path,
                "--out-of-cage-at", _hours_ago(5),
                "--amend-out-of-cage-to", _hhmm(),
                "--as", "jake",
            )
        )


def test_an_amendment_with_no_actor_is_refused(tmp_path):
    """`--as WHO` is required here for the reason it is required for a console
    write: an anonymous change to a welfare clock is worse than none."""
    with pytest.raises(SystemExit, match="refused: .*nobody"):
        main(
            _run_args(
                tmp_path,
                "--out-of-cage-at", _hours_ago(5),
                "--amend-out-of-cage-to", _hhmm(),
                "--amend-reason", "typed 08:45 for 18:45",
            )
        )


def test_a_refused_amendment_still_opens_and_closes_the_clock(tmp_path):
    """Task 9 fix round 1. `welfare.amend_mark` raises inside `_settle_departure`,
    before `session.left_cage` is ever reached -- the same `SystemExit`-via-
    `Exceeded` shape as `test_an_amendment_with_no_reason_is_refused` above, pinned
    separately here because the point of this test is what happens to the
    in-session clock, not the amendment refusal itself. `session.open()` has
    already run by the time `amend_mark` refuses, and `main`'s outer `finally`
    -- which wraps this whole exception, not only `_close_interval` -- still ends
    it: no departure mark, no trial, no fluid, but `session opened` and
    `session ended` both land."""
    with pytest.raises(SystemExit, match="refused: .*no reason"):
        main(
            _run_args(
                tmp_path,
                "--out-of-cage-at", _hours_ago(5),
                "--amend-out-of-cage-to", _hhmm(),
                "--as", "jake",
            )
        )

    assert _kinds(tmp_path) == ["session opened", "session ended"]


def test_an_amended_time_still_meets_every_refusal_the_original_would(tmp_path):
    """An amendment is not an override. The amended value goes through `left_cage`
    exactly as the original does, so a "correction" into the future is refused."""
    tomorrow = (datetime.now().astimezone() + timedelta(hours=2)).isoformat(
        timespec="minutes"
    )

    with pytest.raises(SystemExit, match="refused: .*in the future"):
        main(
            _run_args(
                tmp_path,
                "--out-of-cage-at", _hours_ago(5),
                "--amend-out-of-cage-to", tomorrow,
                "--amend-reason", "typed 08:45 for 18:45",
                "--as", "jake",
            )
        )


def test_a_departure_past_the_ceiling_is_still_refused_without_a_prompt(
    tmp_path, monkeypatch
):
    """**The band has two edges and only one of them asks.** Past the ceiling the
    session is refused outright, with no confirmation offered -- offering one would
    teach an operator that the prompt is what stands between them and a run."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr(
        "builtins.input",
        lambda _prompt="": pytest.fail("a session past its ceiling asks nobody"),
    )

    with pytest.raises(SystemExit, match="refused: .*against a ceiling of"):
        main(_run_args(tmp_path, "--out-of-cage-at", _hours_ago(9)))


def test_the_dst_gap_is_closed_as_a_ruling_and_the_description_is_kept():
    """**Ruling 2, PI 2026-09-20: closed, not fixed.** *"the dst switches happen in
    the night, when no experiments occur."* So the spring-forward hour that resolves
    `02:30` to `03:30` cannot arise, and the arithmetic is left as it is.

    **The description has to survive the dismissal.** It was dismissed because of a
    fact about when experiments happen, not because of anything about the
    arithmetic -- so if night sessions ever start, whoever reads this must find what
    would happen rather than a note saying it was considered and closed.
    """
    doc = _wall_clock_time.__doc__

    assert "no experiments occur" in doc, "the PI's reason, in his own words"
    assert "night session" in doc, "the condition the dismissal rests on"
    assert "03:30" in doc, "what the skipped hour still resolves to, kept"
    assert "out up to an hour" in doc, "and which direction that is wrong in"


def test_a_closed_stdin_is_not_a_terminal_and_the_flag_still_works(
    tmp_path, monkeypatch
):
    """**fd 0 closed makes `sys.stdin` `None`, not a non-tty.**

    Found by review probing the non-interactive path with a pipe, a here-doc,
    `/dev/null`, `yes c |`, a closed fd 0 and a real pty. Only the closed one got
    through, and it got through as an `AttributeError` rather than a sentence -- so
    it failed safe (no session, no row) while defeating `--confirm-out-of-cage`,
    which is the documented way to run this headless. A traceback here also breaks
    the rule the same diff states forty lines down: every welfare refusal on this
    path is a message, not a stack trace.
    """
    monkeypatch.setattr("sys.stdin", None)

    exit_code = main(
        _run_args(
            tmp_path, "--out-of-cage-at", _hours_ago(5), "--confirm-out-of-cage"
        )
    )

    assert exit_code == 0
    rows = _notes(tmp_path)
    # P4d-2a: with `sys.stdin` `None` there is no terminal for the return either, so
    # this closed-stdin run still ends with a `return not recorded` row.
    assert [row["kind"] for row in rows] == [
        "session opened", "departure", "departure confirmed",
        "return not recorded", "session ended",
    ]
    assert rows[2]["how"] == "--confirm-out-of-cage, with no terminal attached"


def test_a_closed_stdin_refuses_with_a_sentence_rather_than_a_traceback(
    tmp_path, monkeypatch
):
    """The other half: with no flag and no stdin at all, the refusal is the ordinary
    non-interactive one, naming what to pass."""
    monkeypatch.setattr("sys.stdin", None)

    with pytest.raises(SystemExit) as refused:
        main(_run_args(tmp_path, "--out-of-cage-at", _hours_ago(5)))

    assert "--confirm-out-of-cage" in str(refused.value)
    assert "no terminal" in str(refused.value)


def test_abort_at_the_prompt_stops_rather_than_starting_an_amendment(
    tmp_path, monkeypatch
):
    """The prompt said "anything else to stop" and matched `a`-anything as *amend*,
    so `abort` walked into the amendment flow. It still ended in a refusal -- the
    reason and the name would have been blank -- but a prompt that lies about what a
    word does is the kind of thing an operator learns once and remembers wrong."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "abort")

    with pytest.raises(SystemExit) as refused:
        main(_run_args(tmp_path, "--out-of-cage-at", _hours_ago(5)))

    assert "not confirmed" in str(refused.value)
    # Task 9 fix round 1: `session.open()` runs ahead of this prompt, so its
    # administrative row survives the refusal even though the departure itself
    # does not, and `main`'s outer `finally` closes it too.
    assert _kinds(tmp_path) == ["session opened", "session ended"]


def test_the_shipped_reference_config_cannot_reach_the_confirmation_band(tmp_path):
    """**Stated in `--confirm-out-of-cage`'s help, and checked here rather than
    believed.**

    `tasks/reference_bounds.py`'s `out_of_cage` ceiling is a deliberately implausible
    ten minutes -- **shorter than `welfare.CONFIRM_MARK_WITHIN`, which is thirty** --
    so a departure far enough to need confirming is refused by the ceiling before any
    confirmation is offered. Correct on both sides: the threshold is the PI's number
    and is deliberately not derived from the ceiling. The consequence, which review
    found, is that nothing that ships could dry-run the one welfare interaction an
    operator is asked to perform.
    """
    with pytest.raises(SystemExit, match="refused: .*against a ceiling of"):
        main(
            [
                "run",
                "tasks/fixation_detection.py",
                *_SETUP,
                "--allocation", "tasks/allocation.py",
                "--bounds", "tasks/reference_bounds.py",
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_01",
                "--subject", "testmonk",
                "--out-of-cage-at", _hours_ago(5),
                "--delivered-today", "0",
                "--trials", "2",
            ]
        )


def test_the_eight_hour_reference_config_can(tmp_path):
    """The other half, and the reason `tasks/eight_hour_bounds.py` exists: the same
    command against a config carrying the real institutional ceiling reaches the
    confirmation instead of the ceiling refusal. Both guards of
    `tasks/reference_bounds.py` still apply to it -- subject `testmonk`, and every
    fluid number still an implausible placeholder."""
    with pytest.raises(SystemExit) as refused:
        main(
            [
                "run",
                "tasks/fixation_detection.py",
                *_SETUP,
                "--allocation", "tasks/allocation.py",
                "--bounds", "tasks/eight_hour_bounds.py",
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_01",
                "--subject", "testmonk",
                "--out-of-cage-at", _hours_ago(5),
                "--delivered-today", "0",
                "--trials", "2",
            ]
        )

    assert "Confirm it, or amend it" in str(refused.value)
    assert "--confirm-out-of-cage" in str(refused.value)


def test_the_eight_hour_reference_config_runs_a_session_when_confirmed(
    tmp_path, capsys
):
    """And it is a config a session actually runs under, not only one that refuses --
    the dry run the help text points an operator at has to end somewhere."""
    exit_code = main(
        [
            "run",
            "tasks/fixation_detection.py",
            *_SETUP,
            "--allocation", "tasks/allocation.py",
            "--bounds", "tasks/eight_hour_bounds.py",
            "--root", str(tmp_path),
            "--session-id", "2027-01-14_01",
            "--subject", "testmonk",
            "--out-of-cage-at", _hours_ago(5),
            "--confirm-out-of-cage",
            "--delivered-today", "0",
            "--trials", "3",
            *_TASK_SETS,
        ]
    )

    assert exit_code == 0
    assert "the animal has been out 5 hours" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# P4d-2a: the return to the cage
# ---------------------------------------------------------------------------


def _kinds(tmp_path) -> list[str]:
    return [row["kind"] for row in _notes(tmp_path)]


def test_a_headless_run_records_that_nobody_could_mark_the_return(tmp_path):
    """P4d-2a spec §10, Task 8: the reason is `no terminal` now, whether or not a
    link is attached -- there is no console route left for it to distinguish."""
    exit_code = main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert exit_code == 0
    rows = _notes(tmp_path)
    assert [row["kind"] for row in rows] == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    assert rows[-2]["reason"] == "no terminal"
    # Task 9 fix round 1: the process opens and ends the session, not a person
    # at a prompt -- `how` says so on both rows, following
    # `return_not_recorded`'s own `"wlx run"` precedent.
    assert rows[0]["how"] == "wlx run"
    assert rows[-1]["how"] == "wlx run"


def test_a_linked_headless_run_never_calls_await_return(tmp_path, monkeypatch):
    """P4d-2a spec §10, Task 8: a linked run with no terminal has nobody who could
    ever answer for the return -- the wl-works ELN's return does not reach this box
    through `link.py`, and the browser console this slice once planned to build for
    the purpose was ruled out with it. `cli._close_interval` must not even start the
    post-loop phase in that case, not merely fail to be told about a return once it
    has: `Session.await_return` is monkeypatched to record every call, and none is
    made."""
    calls: list = []

    def _tracked(self, give_up, heartbeat=1.0):
        calls.append(True)

    monkeypatch.setattr("wl_xcon.taskd.Session.await_return", _tracked)

    exit_code = main(
        [
            "run", GOOD,
            *_SETUP,
            "--allocation", ALLOCATION,
            "--bounds", BOUNDS,
            "--root", str(tmp_path),
            "--session-id", "2027-01-14_01",
            "--subject", "testmonk",
            "--out-of-cage-at", _hhmm(),
            "--delivered-today", "0",
            "--trials", "5",
            *_TASK_SETS,
            "--link", "tcp://127.0.0.1:0,tcp://127.0.0.1:0",
        ]
    )

    assert exit_code == 0
    assert calls == [], "await_return must not run at all with no terminal"
    rows = _notes(tmp_path)
    assert [r["kind"] for r in rows] == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    assert rows[-2]["reason"] == "no terminal"


def test_a_run_at_a_terminal_takes_the_return(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "now")

    exit_code = main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert exit_code == 0
    assert _kinds(tmp_path) == [
        "session opened", "departure", "returned", "session ended",
    ]
    assert _notes(tmp_path)[-2]["how"] == "terminal"


def test_a_head_fixed_run_whose_frames_outran_the_wall_takes_the_return(
    tmp_path, monkeypatch
):
    """**The slice's main path with default flags** (P4d-2a spec §10, found by Task
    6's implementer). `wlx run` defaults to `rig-fixed`, and the simulator does not
    wait for the frames it counts: two hundred trials put at least a hundred seconds
    of inter-trial interval alone (`iti` = 0.5 s) on the frame clock, however little
    wall time they took. While welfare counted in the frame base, that lead refused
    the first post-loop frame -- chair time longer than out-of-cage -- and refused the
    return typed `now` as before the head release, so this run faulted after its loop.
    Every welfare duration is on the wall clock since, and the frames' lead is
    nothing welfare can see."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "now")
    # **Pinned, not assumed** (Task 7 fix round 1, Minor 3): this test is about the
    # default kind, so it records what the parser actually gave `--deployment` and
    # fails if the default ever stops being `rig-fixed`.
    parsed: list = []
    real_parse_args = argparse.ArgumentParser.parse_args

    def recording_parse_args(parser, *args, **kwargs):
        namespace = real_parse_args(parser, *args, **kwargs)
        parsed.append(namespace)
        return namespace

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", recording_parse_args)

    exit_code = main(
        _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--trials", "200")
    )

    assert [namespace.deployment for namespace in parsed] == ["rig-fixed"]
    assert exit_code == 0
    assert _kinds(tmp_path) == [
        "session opened", "departure", "returned", "session ended",
    ]
    trials = tmp_path / "2027-01-14_01" / "xcon" / "trials.jsonl"
    assert len(trials.read_text().splitlines()) == 200, "the loop ran every trial"


@pytest.mark.parametrize("step", [120.0, -120.0], ids=["host-ahead", "host-behind"])
def test_the_return_prompt_reads_now_on_the_sessions_clock(tmp_path, monkeypatch, step):
    """**Task 7 fix round 1, Important.** `now` at the return prompt is compared with
    marks taken on the session's anchored wall (`Session.wall_now`, Ruling 8): the
    loop-end release, and the wall `returned_to_cage` reads. Read from `time.time()`
    instead, it lands wherever the host clock has been moved to since the session
    began -- ahead, and it is refused as in the future; behind, and as before the
    release. The host clock is stepped two minutes either way at the prompt, after
    the session was created and its anchor taken; `now` is taken either way."""
    real_time = time.time
    offset = [0.0]
    monkeypatch.setattr(time, "time", lambda: real_time() + offset[0])

    def answer(_prompt=""):
        offset[0] = step
        return "now"

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", answer)

    exit_code = main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert exit_code == 0
    assert _kinds(tmp_path) == [
        "session opened", "departure", "returned", "session ended",
    ]


def test_a_far_return_is_confirmed_at_the_terminal(tmp_path, monkeypatch):
    """**`rig-chaired`, because a far return is only possible without a release
    after it.** `wlx run` releases a `rig-fixed` head at the loop's end, a moment
    ago, and a return an hour ago would put the animal home while still in the
    chair -- `welfare` refuses that before any confirmation is asked, and rightly.
    A chaired session has no head-fixation marks, so the confirmation is what this
    reaches; and the reference task needs a fixed head (the PI, 2026-10-11), so it runs the
    task's head-free copy."""
    answers = iter([_hours_ago(1), "confirm"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    argv = _run_args(
        tmp_path,
        "--out-of-cage-at", _hours_ago(2),
        "--confirm-out-of-cage",
        "--deployment", "rig-chaired",
    )
    argv[argv.index("tasks/fixation_detection.py")] = str(
        _sessions.head_free_task(tmp_path / "task"))

    exit_code = main(argv)

    assert exit_code == 0
    assert _kinds(tmp_path) == [
        "session opened", "departure", "departure confirmed", "returned",
        "return confirmed", "session ended",
    ]


def test_a_return_before_the_departure_is_refused_and_asked_again(tmp_path, monkeypatch):
    """Review Focus 3: the wrong half of the day, typed at the prompt."""
    answers = iter([_hours_ago(3), "confirm", "now"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    exit_code = main(
        _run_args(
            tmp_path,
            "--out-of-cage-at", _hours_ago(2),
            "--confirm-out-of-cage",
        )
    )

    assert exit_code == 0
    assert _kinds(tmp_path) == [
        "session opened", "departure", "departure confirmed", "returned",
        "session ended",
    ]


def test_three_answers_that_are_not_a_time_end_the_prompt_and_say_so(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "confirm")

    exit_code = main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert exit_code == 0
    assert _kinds(tmp_path) == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    assert _notes(tmp_path)[-2]["reason"] == (
        "3 answers at the terminal, none of them an accepted return time"
    )


def test_an_interrupted_return_prompt_is_recorded_and_exits_130(
    tmp_path, monkeypatch, capsys
):
    """Review Focus 1. **And the last line says the return was not recorded**: the
    CI mutation gate on the final review's fix round found `cli._interrupted`
    surviving, since no test read the line an interrupted run ends on."""

    def interrupt(_prompt=""):
        raise KeyboardInterrupt

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", interrupt)

    exit_code = _main_uninterrupted(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert exit_code == 130
    assert _kinds(tmp_path) == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    assert _notes(tmp_path)[-2]["reason"] == "interrupted at the terminal"
    assert capsys.readouterr().err.rstrip().endswith(
        "run: interrupted -- the return to the cage was not recorded"
    )


def test_ctrl_c_in_the_loop_still_takes_the_return_then_says_why_it_stopped(
    tmp_path, monkeypatch, capsys
):
    """**P4d-2a final review I4.** Ctrl-C during the trial loop reached the return
    prompt with no stop reason, and then escaped `main` as a traceback, after the
    return and with no summary. The animal must still go home -- and a `rig-fixed`
    head, left fixed by the interrupt, is released as the post-loop phase begins --
    so the return prompt comes first; then the summary names the stop, and `wlx run`
    exits 130 as the return prompt's own Ctrl-C does."""
    from wl_xcon import taskd

    real, calls = taskd.run_trial, [0]

    def run_trial(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 2:
            raise KeyboardInterrupt
        return real(*args, **kwargs)

    def answer(_prompt=""):
        print("<<the return prompt>>")
        return "now"

    monkeypatch.setattr(taskd, "run_trial", run_trial)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", answer)

    exit_code = _main_uninterrupted(
        _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--trials", "5")
    )

    assert exit_code == 130
    assert _kinds(tmp_path) == [
        "session opened", "departure", "returned", "session ended",
    ]
    captured = capsys.readouterr()
    out = captured.out
    assert "ended: interrupted at the terminal" in out
    assert out.index("<<the return prompt>>") < out.index("ended: interrupted")
    # The last line says the return *was* recorded -- the other half of
    # `cli._interrupted`, which the CI mutation gate found untested.
    assert captured.err.rstrip().endswith(
        "run: interrupted -- the session stopped at the terminal, and the return "
        "to the cage is recorded"
    )


def test_a_second_ctrl_c_during_the_post_loop_wait_is_recorded_and_exits_130(
    tmp_path, monkeypatch
):
    """**Residual fix round, Ruling 14.** `_close_interval`'s wait for the post-loop
    phase to begin -- the loop just above `_settle_return` -- used to sit before the
    `try:` that catches `KeyboardInterrupt`. A second Ctrl-C landing there escaped
    uncaught: past `give_up.set()` and `session.return_not_recorded`, leaving
    `['session opened', 'departure', 'session ended']` and a traceback, instead of a
    `return not recorded` row and a clean 130. The wait now runs inside the `try`,
    so this second Ctrl-C takes the same path the return prompt's own Ctrl-C already
    did.

    **Deterministic, not timer-based** (Ruling 14). Two earlier versions raced real
    time: one landed a real interrupt a fixed delay ahead of a slowed
    `head_released`, which could resolve inside `Thread.start()` itself on a slow
    host; the next dropped the delay and just monkeypatched `Thread.join` to raise
    on its first `timeout=0.01` call (the wait loop's own call, and the only one in
    this codebase with that exact timeout) -- but measured here, `await_return`'s
    background thread runs far enough on its own scheduling slice, before the main
    thread's `waiter.start()` even returns, to release the head and move `phase` off
    `"running"` before the wait loop's first check, every time: the loop then runs
    zero iterations and never calls `join(0.01)` at all, silently passing for the
    wrong reason. **A `threading.Event` closes that gap without any clock**:
    `head_released` blocks on it before doing anything, so `phase` provably cannot
    leave `"running"` until the gate opens, and the gate only opens from inside the
    `join(0.01)` patch below -- so the wait loop's first check is guaranteed to find
    `phase == "running"` and a live thread, call `join(0.01)`, and hit the patch,
    whatever the host's scheduling looks like."""
    from wl_xcon import taskd

    real_run_trial, calls = taskd.run_trial, [0]

    def run_trial(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 2:
            raise KeyboardInterrupt  # the operator's first Ctrl-C, in the loop
        return real_run_trial(*args, **kwargs)

    # Blocks `await_return`'s background thread before it can release the head and
    # move `phase` off "running" -- opened only once the main thread's wait loop has
    # proven it observed `phase == "running"` (below), never on a timer.
    gate = threading.Event()
    real_head_released = taskd.Session.head_released

    def gated_head_released(self, at):
        gate.wait()
        return real_head_released(self, at)

    real_join = threading.Thread.join
    fired: list = []

    def join_raises_once(self, timeout=None):
        if timeout == 0.01 and not fired:
            fired.append(True)
            gate.set()  # let the background thread finish cleanly once released
            raise KeyboardInterrupt  # the operator's second Ctrl-C, mid-wait
        return real_join(self, timeout)

    monkeypatch.setattr(taskd, "run_trial", run_trial)
    monkeypatch.setattr(taskd.Session, "head_released", gated_head_released)
    monkeypatch.setattr(threading.Thread, "join", join_raises_once)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    # Never reached if the fix holds: the second Ctrl-C ends the wait before
    # `_settle_return` ever calls `input()`.
    monkeypatch.setattr("builtins.input", lambda _prompt="": "now")

    exit_code = _main_uninterrupted(
        _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--trials", "5")
    )

    assert fired, "join(0.01) was never called -- the wait loop ran zero iterations"
    assert exit_code == 130
    assert _kinds(tmp_path) == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    assert _notes(tmp_path)[-2]["reason"] == "interrupted at the terminal"


def test_a_fault_during_the_loop_prints_the_stop_reason_before_the_return_prompt(
    tmp_path, monkeypatch, capsys
):
    """**Residual fix round, Ruling 13.** A fault that ended the loop used to reach
    the return prompt with nothing on screen about why the session had stopped --
    an operator typing a return time had no way to know a pump fault had just
    happened. `main`'s `except BaseException` branch now prints `ended: <reason>`
    before `_close_interval`, so the reason is visible before the prompt is even
    shown. **Not the fluid or supplement lines** (decided, not asked): after a pump
    fault, `welfare.deliver` has already counted the failed delivery as `commanded`,
    so a supplement figure printed here would count a delivery that never
    happened."""
    from wl_xcon import taskd

    real_run_trial, calls = taskd.run_trial, [0]

    def run_trial(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 2:
            raise OSError("the pump did not answer")
        return real_run_trial(*args, **kwargs)

    def answer(_prompt=""):
        print("<<the return prompt>>")
        return "now"

    monkeypatch.setattr(taskd, "run_trial", run_trial)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", answer)

    with pytest.raises(OSError, match="the pump did not answer"):
        main(_run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--trials", "5"))

    assert _kinds(tmp_path) == [
        "session opened", "departure", "returned", "session ended",
    ]
    out = capsys.readouterr().out
    assert "ended: fault, session aborted: OSError: the pump did not answer" in out
    assert "fluid:" not in out
    assert "supplement:" not in out
    assert out.index("ended:") < out.index("<<the return prompt>>")


# --- final review M1, M2: after the departure mark and before the loop ---------


def _card_fails_at_head_fixation(monkeypatch, raising: BaseException) -> None:
    """The simulated card raises on its first strobe, which in `wlx run` is
    `HEAD_FIXED`: the departure is already marked, and the loop has not begun."""
    from wl_xcon import dio

    def emit(self, code: int) -> None:
        raise raising

    monkeypatch.setattr(dio.Simulated, "emit", emit)


def test_a_fault_after_the_departure_and_before_the_loop_still_leaves_a_return_row(
    tmp_path, monkeypatch
):
    """**Final review M1.** A card that fails at head-fixation left `session opened`,
    `departure`, `session ended` -- an interval opened with nothing said about why it
    was never closed. Everything after the departure mark now reaches
    `_close_interval`, whose not-started branch says so, before the fault goes on."""
    _card_fails_at_head_fixation(monkeypatch, OSError("the card did not answer"))

    with pytest.raises(OSError, match="did not answer"):
        main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert _kinds(tmp_path) == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    assert _notes(tmp_path)[-2]["reason"] == "the session did not start"


def test_ctrl_c_after_the_departure_mark_does_not_say_it_was_not_recorded(
    tmp_path, monkeypatch, capsys
):
    """**Final review M1**, its second half. Ctrl-C at head-fixation printed "the
    departure was not recorded" -- after it had been. It now takes the same path as
    a fault there: the return row says the session did not start, and the run exits
    130 saying the return was not recorded, which is true."""
    _card_fails_at_head_fixation(monkeypatch, KeyboardInterrupt())

    exit_code = _main_uninterrupted(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert exit_code == 130
    err = capsys.readouterr().err
    assert "the departure was not recorded" not in err
    assert err.rstrip().endswith(
        "run: interrupted -- the return to the cage was not recorded"
    )
    assert _kinds(tmp_path) == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    assert _notes(tmp_path)[-2]["reason"] == "the session did not start"


def test_a_task_refused_by_its_checks_records_that_the_session_did_not_start(
    tmp_path, monkeypatch
):
    """**Final review M2**: `_close_interval`'s not-started branch had no test. A task
    with a blocking finding is refused by `run()` before its first trial, after the
    departure is marked, and the return row says why the interval stays open.

    Since direct view part 2 `wlx run` refuses such a task earlier still, before
    anything is recorded (`test_wlx_run_refuses_a_task_written_for_the_other_setup_
    before_anything_is_recorded`). `run()`'s own check is the backstop for a caller
    that is not this command, and this reaches it by silencing the command's."""
    monkeypatch.setattr(cli, "check_task", lambda *args, **kwargs: [])
    bad = tmp_path / "bad_task.py"
    bad.write_text(
        "from wl_xcon.task import NO_CHOICE, After, On, Outcome, ReactionTime, State, Task, Trial\n"
        "t = Trial(start='a', states=[\n"
        "    State('a', go=[On(After(1.0), Outcome.CORRECT)]),\n"
        "    State('orphan', go=[On(After(1.0), Outcome.CORRECT)]),\n"
        "    State('trap', go=[On(After(1.0), 'trap')]),\n"
        "])\n"
        "TASK = Task({'t': t}, default='t', choice=NO_CHOICE,\n"
        "            reaction_time=ReactionTime('a', (Outcome.CORRECT,), 'the wait'))\n"
    )
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[1] = str(bad)

    with pytest.raises(SystemExit, match="task refused"):
        main(argv)

    assert _kinds(tmp_path) == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    assert _notes(tmp_path)[-2]["reason"] == "the session did not start"


# --- final review I3: what a terminal-only operator sees around the return ----


def _prompted(monkeypatch, answers: list) -> list:
    """A terminal that gives `answers` in turn, printing a marker to stdout at each
    prompt so a test can see what came before it. Returns the prompts shown."""
    shown: list = []
    remaining = iter(answers)

    def answer(prompt=""):
        shown.append(prompt)
        print(f"<<prompt {len(shown)}>>")
        return next(remaining)

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", answer)
    return shown


def test_the_stop_reason_and_the_supplement_come_before_the_return_prompt(
    tmp_path, monkeypatch, capsys
):
    """**Final review I3.** The `ended:`, `fluid:` and `supplement:` lines printed only
    after the return was typed, so an operator who wanted the supplement had to
    answer the prompt first -- an invitation to type `now` while the animal was still
    in the chair. They print as the loop ends, as they did before P4d-2a."""
    _prompted(monkeypatch, ["now"])

    assert main(_run_args(tmp_path, "--out-of-cage-at", _hhmm())) == 0

    out = capsys.readouterr().out
    for line in ("ended: every block is finished", "fluid:", "supplement:"):
        assert out.index(line) < out.index("<<prompt 1>>"), line


def test_each_attempt_at_the_return_shows_the_clock_and_the_warning(
    tmp_path, monkeypatch, capsys
):
    """**Final review I3.** With no `--link`, `await_return` publishes into nothing, so
    the post-loop out-of-cage clock and its warning (spec §7 item 2) reached nobody at
    a terminal-only rig. Each attempt at the prompt now shows both, read from
    `welfare` through the session. `--warn-within` wider than the ceiling keeps the
    warning on for the whole session (`welfare.WARN_WITHIN_DEFAULT`'s docstring)."""
    _prompted(monkeypatch, ["half past", "now"])

    exit_code = main(
        _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--warn-within", "86400")
    )

    assert exit_code == 0
    captured = capsys.readouterr()
    before_first, _, rest = captured.out.partition("<<prompt 1>>")
    before_second = rest.partition("<<prompt 2>>")[0]
    for shown in (before_first, before_second):
        assert "out of cage: " in shown and " so far" in shown
    assert captured.err.count("WARNING: out_of_cage: subject 'testmonk' has ") == 2


def test_the_closed_interval_is_printed_once_the_return_is_taken(
    tmp_path, monkeypatch, capsys
):
    """**Final review I3**, mirroring the departure's line: once the return is
    recorded the operator reads the interval it closed -- when the animal left, when
    it came back, and for how long -- so a return typed in the wrong half of the day
    is as legible as a departure typed there."""
    departure = _hhmm()
    _prompted(monkeypatch, ["now"])

    assert main(_run_args(tmp_path, "--out-of-cage-at", departure)) == 0

    after = capsys.readouterr().out.partition("<<prompt 1>>")[2]
    assert re.search("the animal was out " + _UNDER_TWO_MINUTES, after), after
    assert f" {departure} (" in after, "the departure's clock time"
    assert "this host's local time" in after


def test_the_return_prompt_asks_for_the_home_cage_in_one_constant(
    tmp_path, monkeypatch
):
    """**Final review I3.** The prompt is answered once the animal is in its home
    cage, and says so; it read "returned to cage at", which a person could answer
    while the animal was still in the chair beside the rig. The text lives in one
    constant, and this is the test that holds the terminal to it."""
    shown = _prompted(monkeypatch, ["now"])

    assert main(_run_args(tmp_path, "--out-of-cage-at", _hhmm())) == 0

    assert shown == [_RETURN_PROMPT]
    assert "home cage" in _RETURN_PROMPT


def test_a_failure_in_the_post_loop_phase_is_raised_not_swallowed(tmp_path, monkeypatch):
    """Ruling B (Task 6 review). `_close_interval`'s background thread runs
    `await_return` wrapped in a helper that catches whatever it raises instead of
    letting the thread die with it unseen. This proves the exception still reaches
    the caller -- on the main thread, once the terminal side is done -- rather than
    being swallowed: the terminal's own `returned` mark must not be lost along with
    the fault that came after it.
    """

    def _boom(self, give_up, heartbeat=1.0):
        raise RuntimeError("publish failed")

    monkeypatch.setattr("wl_xcon.taskd.Session.await_return", _boom)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "now")

    with pytest.raises(RuntimeError, match="publish failed"):
        main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    # `session.end()` still runs, in `cli.main`'s outer `finally` (Task 9 fix
    # round 1), even though the fault `_close_interval` re-raises propagates past
    # it -- so `session ended` is the last row, after the terminal's own
    # `returned` mark that the fault must not be allowed to erase.
    assert _kinds(tmp_path)[-2:] == ["returned", "session ended"]


def test_wlx_run_rejects_await_return_for(tmp_path):
    """P4d-2a spec §10, Task 8: `--await-return-for` existed only for a linked run
    with no terminal to wait on a console's mark -- the PI ruled the wl-works ELN
    owns the return, not a console, so there is nothing left for the flag to do and
    it is removed outright. Argparse refuses the unrecognized flag itself (exit 2),
    the same as any other unknown option."""
    with pytest.raises(SystemExit) as excinfo:
        main(
            _run_args(
                tmp_path, "--out-of-cage-at", _hhmm(), "--await-return-for", "5"
            )
        )

    assert excinfo.value.code == 2


# ---------------------------------------------------------------------------
# Task 6 review, fix round 1
# ---------------------------------------------------------------------------


def test_an_empty_line_at_the_return_prompt_is_one_of_the_three_attempts(
    tmp_path, monkeypatch
):
    """**Final review M4, PI 2026-09-26: "Count it as an attempt."** An empty line
    ended the prompt at once, so a stray Enter -- the easiest key to press by
    accident -- left the interval open for good. It is one of the three attempts
    now, and the prompt asks again."""
    asked = []

    def answer(prompt=""):
        asked.append(prompt)
        return ""

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", answer)

    exit_code = main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert exit_code == 0
    assert asked == [_RETURN_PROMPT] * 3, "three empty lines are three attempts"
    assert _kinds(tmp_path) == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    assert _notes(tmp_path)[-2]["reason"] == (
        "3 answers at the terminal, none of them an accepted return time"
    )


def test_an_empty_line_then_a_time_takes_the_return(tmp_path, monkeypatch):
    """The point of counting it rather than ending on it: the next answer lands."""
    answers = iter(["", "now"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    assert main(_run_args(tmp_path, "--out-of-cage-at", _hhmm())) == 0
    assert _kinds(tmp_path) == [
        "session opened", "departure", "returned", "session ended",
    ]


def test_end_of_input_at_the_return_prompt_ends_it_and_says_so(tmp_path, monkeypatch):
    """**Final review M4.** End-of-input -- a closed stdin -- is the one answer that
    ends the prompt before three: nothing further can arrive, and a script whose
    input ran out must not be asked twice more. The reason names it, apart from
    three answers that were not a time."""
    asked = []

    def closed(prompt=""):
        asked.append(prompt)
        raise EOFError

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", closed)

    exit_code = main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert exit_code == 0
    assert asked == [_RETURN_PROMPT], "nothing more can arrive, so nothing more is asked"
    assert _kinds(tmp_path) == [
        "session opened", "departure", "return not recorded", "session ended",
    ]
    assert _notes(tmp_path)[-2]["reason"] == "end of input at the terminal"


def test_wlx_run_records_which_bounded_config_it_ran_under(tmp_path):
    """P4d-2b spec §3: the console's Setup pane names the bounded config, read from
    the same place the record keeps it."""
    exit_code = main(
        [
            "run", GOOD,
            *_SETUP,
            "--allocation", ALLOCATION,
            "--bounds", BOUNDS,
            "--root", str(tmp_path),
            "--session-id", "2027-01-14_09",
            "--subject", "testmonk",
            "--out-of-cage-at", _hhmm(),
            "--delivered-today", "0",
            "--trials", "2",
            *_TASK_SETS,
        ]
    )

    assert exit_code == 0
    config = json.loads(
        (tmp_path / "2027-01-14_09" / "xcon" / "config.json").read_text()
    )
    assert config["versions"]["bounds"] == BOUNDS


# ---------------------------------------------------------------------------
# `render` and schema 8 (P4d-2b b2a): every new field has a line
# ---------------------------------------------------------------------------


def test_the_terminal_console_shows_the_setup_all_session():
    assert "setup: direct view" in render(_telemetry(view="direct", half_ipd_cm=None))
    assert "setup: the stereoscope, half-IPD 1.60 cm" in render(
        _telemetry(view="stereoscope", half_ipd_cm=1.6)
    )


def test_a_setup_that_is_not_a_number_on_the_wire_is_said_not_shown():
    """Review Focus 4: a half-IPD a peer sent as a string, NaN, infinity or a boolean
    (an `int` subclass, so `true` would otherwise read as 1.00 cm) is said to be
    unreadable, and the frame still renders."""
    for bad in ("1.6", float("nan"), float("inf"), True):
        shown = render(_telemetry(view="stereoscope", half_ipd_cm=bad))
        assert "half-IPD unreadable" in shown


def test_console_says_when_nothing_is_paused_scheduled_or_controlled():
    rendered = render(_telemetry()).splitlines()

    assert "  paused: no" in rendered
    assert "  scheduled stop: none" in rendered
    assert "  controls: none" in rendered


def test_console_names_a_pause_by_its_clock_time():
    at = 1_700_000_000.0
    expected = time.strftime("%H:%M:%S", time.localtime(at))

    assert f"  paused: since {expected}" in render(_telemetry(paused_at=at)).splitlines()


@pytest.mark.parametrize("at", [float("nan"), float("inf")])
def test_console_says_a_pause_instant_that_is_not_a_number_is_unknown(at):
    assert "  paused: since an unknown time" in render(
        _telemetry(paused_at=at)
    ).splitlines()


@pytest.mark.parametrize("at", [1e20, 1e18, -1e18], ids=["past-time_t", "1e18", "-1e18"])
def test_console_says_a_finite_instant_this_host_cannot_show_is_unknown(at):
    """The b2a final review: only NaN and inf were guarded, and a finite instant
    `time.localtime` cannot convert -- `OverflowError` for 1e20 and `OSError` for
    +-1e18 on this macOS host, 2026-09-28 -- raised out of `render`, and `wlx
    console` with it. Both instants are on the wire."""
    rendered = render(_telemetry(paused_at=at, last_reward_at=at)).splitlines()

    assert "  paused: since an unknown time" in rendered
    assert "  last reward: unknown" in rendered


def test_console_names_the_scheduled_stop_and_who_set_it():
    rendered = render(
        _telemetry(
            scheduled_stop=ScheduledStop("trials", 48.0, Box("jake"), "after trial 48")
        )
    ).splitlines()

    assert "  scheduled stop: after trial 48, set by jake (box, unverified)" in rendered


def test_console_lists_control_events_and_counts_what_fell_off_before_them():
    rendered = render(
        _telemetry(
            controls=(
                Control("mark", None, 1_700_000_001.0, "mark 1 stamped in trial 3, frame 10"),
                Control("note", Box("jake"), 1_700_000_002.0, 'mark 1: "bubble"'),
            ),
            controls_dropped=4,
        )
    ).splitlines()

    dropped = rendered.index(
        "  control: 4 earlier control event(s) NOT SHOWN -- only the most recent 2 are "
        "kept (link.CONTROL_HISTORY)"
    )
    stamp = rendered.index("  control: mark: mark 1 stamped in trial 3, frame 10")
    note = rendered.index('  control: note by jake (box, unverified): mark 1: "bubble"')
    assert dropped < stamp < note


def test_console_lists_control_events_without_a_dropped_notice_when_none_fell_off():
    """XC-132. The empty feed and the dropped-count case were covered; not a feed with
    controls and `controls_dropped == 0`, which must show every control and no
    "NOT SHOWN" line, nor "controls: none"."""
    rendered = render(
        _telemetry(
            controls=(
                Control("mark", None, 1_700_000_001.0, "mark 1 stamped in trial 3, frame 10"),
                Control("note", Box("jake"), 1_700_000_002.0, 'mark 1: "bubble"'),
            ),
            controls_dropped=0,
        )
    ).splitlines()

    assert "  control: mark: mark 1 stamped in trial 3, frame 10" in rendered
    assert '  control: note by jake (box, unverified): mark 1: "bubble"' in rendered
    assert not any("NOT SHOWN" in line for line in rendered)
    assert "  controls: none" not in rendered


def test_console_strips_control_characters_from_wire_text():
    """Fix round 1: wire text (a control's `said`/`by`, a refusal's `why`, and every
    other field `render` reads off the frame) must not be able to move the cursor,
    clear the screen or forge a `STOPPED:`/`WARNING:` line on the operator's
    terminal. `link.py`'s `decode` checks type and length, never printability."""
    rendered = render(
        _telemetry(
            controls=(
                Control(
                    "mark",
                    Box("\x1b]0;x\x07"),
                    1_700_000_001.0,
                    "\x1b[2J\x1b[H\nSTOPPED: forged",
                ),
            ),
            refusals=(Refused("reward_correct", Box("jake"), "exceeds ceiling\x1b[31m"),),
            # A position's words, and a staged one's (schema 18, XC-401; the fix round's M4).
            params=(ParamRow("pos", "deg", None, None, None, False,
                             "8° at 45°\x1b[2J\nSTOPPED: forged"),),
            staged=(Staged(name="pos", was="8° at 0°\x1b[31m", now="8° at 45°\x9b2J",
                           by=Box("jake"), bounded=False),),
        )
    )
    lines = rendered.splitlines()

    assert "\x1b" not in rendered and "\x9b" not in rendered
    assert "\x07" not in rendered
    assert not any(line.startswith("STOPPED:") for line in lines)

    control_lines = [line for line in lines if line.startswith("  control: mark")]
    assert len(control_lines) == 1
    assert "forged" in control_lines[0]

    # A pre-existing field (a refusal's `why`) is covered too, not only this task's
    # new ones -- the replacement character shows sanitizing actually ran here.
    refused_line = next(line for line in lines if line.startswith("  refused:"))
    assert "\ufffd" in refused_line
    assert "  param: pos 8° at 45°\ufffd[2J\ufffdSTOPPED: forged (no declared range)" in lines


def test_the_terminal_console_says_no_session_is_open_and_what_is_stranded():
    shown = render(
        idle(
            stranded=(Stranded("2027-01-13_01", "B\x1b[2J", 1_700_000_000.0), Stranded("2027-01-13_02", "", None)),
            refusals=(Refused("open", Box("jake"), "no session opens while <b>"),),
        )
    )

    assert shown.splitlines()[0] == "no session open  (wlx taskd, idle)"
    assert "STRANDED: b\ufffd[2j, session 2027-01-13_01, left its cage at" in shown
    assert "session 2027-01-13_02: its welfare record cannot be read" in shown
    assert "animals: a, b" in shown and "tasks offered: fixation_detection.py" in shown
    assert "refused: open by jake (box, unverified): no session opens while <b>" in shown


def test_wlx_console_names_the_animal_by_its_id_and_nickname():
    """The rig readings design §4.2 and §10 ("the terminal console names the animal as the page
    does"): the stranded line, the animals line and a session's first line name the animal by its
    ID, then its Nickname in parentheses, or the ID alone; a Nickname is wire text, so through
    `_printable` as every other."""
    shown = render(idle(
        animals=("Ziggy", "nala"), nicknames=(("Ziggy", "Ziggy Stardust"),),
        stranded=(Stranded("2027-01-13_01", "Ziggy", 1_700_000_000.0),)))
    assert "  STRANDED: ziggy (Ziggy Stardust), session 2027-01-13_01, left its cage at" in shown
    assert "  animals: ziggy (Ziggy Stardust), nala" in shown.splitlines()
    running = render(_telemetry(subject="Ziggy", nickname="Ziggy Stardust"))
    assert running.startswith("session 2027-01-14_01  animal ziggy (Ziggy Stardust)  trial ")
    assert render(_telemetry(subject="Ziggy")).startswith("session 2027-01-14_01  animal ziggy  trial ")
    forged = render(idle(
        animals=("Ziggy",), nicknames=(("Ziggy", "Zi\x1b[2J\nSTOPPED: forged"),),
        stranded=(Stranded("2027-01-13_01", "Ziggy", 1_700_000_000.0),)))
    assert "\x1b" not in forged
    assert not any(line.startswith("STOPPED:") for line in forged.splitlines())
    assert "  animals: ziggy (Zi\ufffd[2J\ufffdSTOPPED: forged)" in forged.splitlines()
    assert "STRANDED: ziggy (Zi\ufffd[2J\ufffdSTOPPED: forged), session" in forged
    assert "animal ziggy (\ufffd)" in render(_telemetry(subject="Ziggy", nickname="\x9b"))
    # Two folders giving one ID are each named with the folder too (the rig readings review, I2),
    # the frame holding the listing a case-sensitive host gives, Task 1's stand-in; and the test
    # monkey by its ID, which is its folder's spelling, `service.TEST_MONKEY` (XC-639).
    shared = render(idle(animals=("Ab1", "ab1", "Ziggy"), nicknames=(("ab1", "Abby"),),
                         stranded=(Stranded("2027-01-13_01", "Ab1", 1_700_000_000.0),)))
    assert "  animals: ab1 (folder Ab1), ab1 (Abby) · folder ab1, ziggy" in shared.splitlines()
    assert "  STRANDED: ab1 (folder Ab1), session 2027-01-13_01, left its cage at" in shared
    assert render(_telemetry(subject="testmonk", demo=True)).startswith(
        "DEMO  session 2027-01-14_01  animal testmonk  trial ")
    assert "  animals: testmonk" in render(idle(demo=True, animals=("testmonk",))).splitlines()
    from wl_xcon import service as _service
    assert cli.TEST_MONKEY == _service.TEST_MONKEY


def test_the_terminal_console_reads_an_idle_frame_carrying_a_closed_summary():
    """Schema 11 (the b3a-2 final review, I2): the idle frame may carry the last closed
    session's summary for the page's End tab; the terminal reads the frame as before and
    need not show it."""
    closed = _telemetry(phase="closed", service=True, stop_kind="operator", stopped_because="done")

    assert render(idle(closed=closed)) == render(idle())


@pytest.mark.parametrize("unshowable", [1e20, float("nan")])
def test_a_stranded_animals_departure_is_shown_as_this_hosts_time_or_said_unknown(unshowable):
    """The departure a person reads to find the stranded animal's return is the recorded
    instant, as this host's local date, minute and zone (`cli._local`); an instant this
    host cannot show is said to be unknown, and the screen goes on (Task 10's sweep:
    `_moment` survived, since the test above reads only up to "left its cage at")."""
    left_at = 1_700_000_000.0
    shown = render(
        idle(stranded=(Stranded("2027-01-13_01", "B", left_at), Stranded("2027-01-13_02", "C", unshowable)))
    ).splitlines()

    assert f"left its cage at {cli._local(left_at)}, this host's local time" in shown[1]
    assert "c, session 2027-01-13_02, left its cage at an unknown time, this host's" in shown[2]


def test_the_terminal_console_strips_control_characters_from_an_idle_frames_text():
    """Every wire string on the idle screen, schema 15's warning rows among them: a code an open
    asks to accept, the code and the sentence of one no kind accepts, and a listing fault's
    sentence -- each with its own control character, so dropping `_printable` from any one
    leaves one on the screen, and a newline in a sentence adds a line."""
    shown = render(
        idle(
            question=Question("departure", "2027-01-14_01", 1.0, "far\x1b[2J", ("confirm", "am\rend")),
            refusals=(Refused("open\x1b", Box("ja\nke"), "why\x07"),),
            warnings=(
                WarningRow("default\x0bcalibration", "the standard's", SESSION_KINDS, None, None),
                WarningRow("calibration\x0crecord", "refused\x1b[2J\nSTOPPED: forged", (), None, None),
                WarningRow("warnings", "listing raised\x08 X\nSTOPPED: forged", (), None, None),
            ),
        )
    )

    assert not {"\x1b", "\r", "\x07", "\x0b", "\x0c", "\x08"} & set(shown)
    assert "\nSTOPPED: forged" not in shown
    # the header, the question, the animals and tasks, what an open asks to accept (schema
    # 15), the one every run refuses, the listing fault, and the refusal
    assert len(shown.splitlines()) == 1 + 1 + 2 + 1 + 1 + 1 + 1


def test_the_console_says_what_the_session_is_for_its_calibration_and_what_it_accepted():
    row = WarningRow("default calibration", "the sRGB standard's", SESSION_KINDS, Box("jake"), 1.0)

    shown = render(_telemetry(warnings=(row,)))

    assert "  for: training" in shown and "  color calibration: srgb-standard" in shown
    assert "  warnings accepted: default calibration" in shown
    # A session given none, which since XC-352's E1 neither `wlx taskd` nor `wlx run` is: the
    # default stands in for a calibration that will not load (the final review, row 17).
    assert "  color calibration: NONE LOADED -- no run starts without one" in render(
        _telemetry(calibration=None))
    assert "  an open asks to accept: default calibration" in render(idle())


def test_the_console_says_a_free_head_is_asked_of_a_chaired_open_only():
    """The engine B final review: the idle line listed the free head among what an open asks
    to accept without saying that only a chaired open asks it, as the page's Warnings tab
    does."""
    head_free = WarningRow(HEAD_FREE, "the head is free", SESSION_KINDS, None, None)

    shown = render(idle(warnings=idle().warnings + (head_free,)))

    assert "  an open asks to accept: default calibration, head free (a chaired session's only)\n" in shown


def test_the_console_prints_a_warnings_wire_text_safely():
    """`render`'s rule (cli.py, "Every wire-sourced string is run through `_printable`"):
    the review's minor ruling on the draft's new lines."""
    row = WarningRow("bad\x1b[2Jcode", "x", ("training",), None, None)

    shown = render(
        _telemetry(session_kind="train\x1b[2Jing", calibration="srgb\x1b[2J\nSTOPPED: forged",
                   warnings=(row,))
    )

    assert "\x1b" not in shown and "bad\ufffd[2Jcode" in shown
    assert "\nSTOPPED: forged" not in shown
    assert "  color calibration: srgb\ufffd[2J\ufffdSTOPPED: forged" in shown


def test_the_console_says_a_listing_fault_as_one_and_not_as_a_warning():
    """The second review's Minor 2: the idle frame's fault row has no kinds, and is not a
    warning every run refuses."""
    fault = WarningRow(
        "warnings", "listing the warnings an open asks to accept raised X: x\x1b[2J\nSTOPPED: forged",
        (), None, None,
    )

    shown = render(idle(warnings=(fault,)))

    (line,) = [line for line in shown.splitlines() if "could not be listed" in line]
    assert line.startswith("  warnings could not be listed: listing the warnings an open asks")
    assert "\x1b" not in line and line.endswith("X: x\ufffd[2J\ufffdSTOPPED: forged")
    assert "\nSTOPPED: forged" not in shown
    assert "every run refuses" not in shown


def test_the_console_says_a_warning_no_kind_accepts_as_one_every_run_refuses():
    """Call 21: a warning no kind accepts is listed on the idle frame as one, so nothing is asked
    of an open and every run's pre-flight fails on it. The rig lists none since XC-352's E1 and
    E2 (the PI, 2026-10-11), which made a record that will not load, call 21's case, a warning
    every kind accepts: the row is a stand-in."""
    unloaded = WarningRow("calibration record", "refused: the record is not JSON", (), None, None)

    shown = render(idle(warnings=(unloaded,)))

    assert "  every run refuses: calibration record: refused: the record is not JSON" in shown
    assert "  an open asks to accept: nothing" in shown


def test_the_terminal_console_counts_runs_from_1():
    """`run_index` counts from 0 on the wire; a person reads the session's first run as
    run 1, as the browser console's header and strip do (session-levels spec §3)."""
    shown = render(_telemetry(run_index=0))

    assert "  run: 1" in shown
    assert "  run: 0" not in shown


def test_the_terminal_console_shows_a_session_between_runs_honestly():
    shown = render(
        _telemetry(
            phase="between_runs", service=True, run_index=None, block=None, task=None,
            preflight=Preflight("fixation_detection.py", (PreflightItem("pump calibration", "unknown", "not measured (V10)"),)),
            question=Question("return", "2027-01-14_01", 1.0, "the return is far", ("confirm", "re-type")),
        )
    )

    assert "block none yet" in shown and "task: no run yet" in shown
    assert "phase: between runs" in shown and "run: none yet" in shown
    assert "runs: opened, run and ended from a console (wlx taskd)" in shown
    assert "pre-flight (fixation_detection.py): pump calibration unknown: not measured (V10)" in shown
    assert "QUESTION (return, session 2027-01-14_01): the return is far -- answer confirm or re-type" in shown


def test_wlx_console_keeps_watching_a_service_past_a_runs_end(monkeypatch, capsys):
    """The b3a-1 plan, decision 9: a service's run stop is not the last frame, so the
    watch goes on -- through between runs and idle -- until the operator interrupts."""
    frames = iter(
        [
            _telemetry(service=True, stop_kind="completed", stopped_because="every block is finished"),
            _telemetry(service=True, phase="between_runs", stop_kind="completed", stopped_because="every block is finished"),
            idle(),
        ]
    )

    class _Console:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def send(self, command):
            return None

        def receive(self):
            try:
                return next(frames)
            except StopIteration:
                raise KeyboardInterrupt from None

    monkeypatch.setattr(_link, "ZmqConsole", _Console)

    assert main(["console", "--sub", "tcp://127.0.0.1:1", "--req", "tcp://127.0.0.1:2"]) == 130
    out = capsys.readouterr().out
    assert "phase: between runs" in out and "no session open" in out


def test_the_terminal_console_says_a_stranded_session_can_be_resumed_or_why_not():
    shown = render(
        idle(
            stranded=(
                Stranded("2027-01-13_01", "B", 1_700_000_000.0, resumable=True),
                Stranded("2027-01-13_02", "C", 1_700_000_000.0, False, "no fluid\x1b[2J record"),
            )
        )
    )

    assert "session 2027-01-13_01, left its cage at" in shown
    assert "it can be resumed: resume it from the page, or record its return" in shown
    assert "it cannot be resumed (no fluid\ufffd[2J record): record its return" in shown
    assert "\x1b" not in shown


def test_the_terminal_console_says_a_rigs_stranded_demo_holds_up_only_demos():
    """XC-504: a stranded demo in a rig's demo folder (`Stranded.demo_folder`) holds up only
    another demo, and `wlx console` says so, as the page does; one under `--root` still holds up
    every open."""
    demo = Stranded("demo-\x1b[2J1", "testmonk", 1_700_000_000.0, False, "a demo",
                    demo_folder=True)
    shown = render(idle(stranded=(demo,)))

    assert "STRANDED DEMO: session demo-\ufffd[2J1, in this rig's demo folder" in shown
    assert "no demo opens until it is; a real animal's session opens beside it" in shown
    assert "no session opens" not in shown and "\x1b" not in shown
    held = render(idle(stranded=(Stranded("demo-1", "testmonk", 1_700_000_000.0),)))
    assert "no session opens until it is resumed or its return recorded" in held


def test_the_terminal_console_says_a_session_was_resumed_and_when():
    at = 1_700_000_000.0

    shown = render(_telemetry(resumed_at=at))

    assert f"resumed after its process stopped, at {_time_of_day(at)[:5]}" in shown
    assert "resumed after" not in render(_telemetry())


def test_render_keeps_a_box_name_typed_like_a_members_a_box_name():
    """b2b Review Focus 2: the suffix is the actor's own, so a typed name cannot drop it."""
    frame = _telemetry(
        controls=(Control("pause", Box("Jake Westerberg (wl.works)"), 1_700_000_000.0, "paused"),)
    )

    assert "by Jake Westerberg (wl.works) (box, unverified)" in render(frame)


def test_wlx_run_plays_the_plan_it_names_and_its_start_row_says_which(tmp_path):
    """Engine build C2b: `wlx run --plan NAME` runs one of the task's plans by its name; its start
    row names it, and the plain run's trial count is not the plan's."""
    planned = _sessions.planned_task(tmp_path, (
        '{"short": Plan([Block("near", [Condition("near", {"target_x": 5.0}, target=2)])])}'))
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--plan", "short")
    argv[argv.index("tasks/fixation_detection.py")] = str(planned)

    assert _main_uninterrupted(argv) == 0

    rows = (tmp_path / "2027-01-14_01" / "xcon" / "runs.jsonl").read_text().splitlines()
    start = json.loads(rows[0])
    assert (start["plan"], start["trials"], start["blocks"]) == ("short", None, ["near"])


def test_wlx_run_refuses_a_plan_its_task_does_not_declare_before_anything_is_recorded(tmp_path):
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--plan", "nope")

    with pytest.raises(SystemExit, match="the task declares no plan nope; its plans are none"):
        main(argv)

    assert not (tmp_path / "2027-01-14_01").exists()


# --- a missing file named on the command line is a sentence (XC-145, in part) -------------------
# `--bounds` is left out on purpose: its loader is the bounded-config loader, welfare-critical,
# and how it fails needs the PI's welfare review (XC-145's remaining line).


def _wlx(*argv: str):
    """`wlx` as a person runs it: its exit status and its streams, which a traceback would fill."""
    root = Path(__file__).resolve().parents[1]
    return subprocess.run(
        [sys.executable, "-m", "wl_xcon.cli", *argv],
        cwd=root, capture_output=True, text=True, timeout=120,
    )


def _check_args(*swap: tuple[str, str]) -> list:
    """`wlx check`'s arguments with each named option (or `task`) pointed at a path."""
    argv = ["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION,
            "--view", "stereoscope", "--subject-settings", "tasks/reference_subject.py"]
    for flag, path in swap:
        if flag == "task":
            argv[1] = path
        else:
            argv[argv.index(flag) + 1] = path
    return argv


@pytest.mark.parametrize("flag", ["task", "--rig", "--allocation", "--subject-settings"])
def test_wlx_check_says_a_missing_file_in_a_sentence(tmp_path, flag):
    missing = str(tmp_path / "missing.py")
    with pytest.raises(SystemExit) as refused:
        main(_check_args((flag, missing)))

    said = str(refused.value)
    assert isinstance(refused.value.code, str), "a refusal sentence, not a FileNotFoundError"
    assert missing in said and ("task" if flag == "task" else flag) in said


@pytest.mark.parametrize("flag", ["task", "--rig", "--allocation", "--subject-settings"])
def test_wlx_run_says_a_missing_file_in_a_sentence_and_records_nothing(tmp_path, flag):
    missing = str(tmp_path / "missing.py")
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm(), "--subject-settings",
                     "tasks/reference_subject.py")
    argv[argv.index("direct")] = "stereoscope"
    if flag == "task":
        argv[1] = missing
    else:
        argv[argv.index(flag) + 1] = missing

    with pytest.raises(SystemExit) as refused:
        main(argv)

    said = str(refused.value)
    assert isinstance(refused.value.code, str), "a refusal sentence, not a FileNotFoundError"
    assert missing in said and ("task" if flag == "task" else flag) in said
    assert not (tmp_path / "2027-01-14_01").exists()


def test_wlx_review_says_a_missing_task_or_allocation_in_a_sentence(tmp_path):
    missing = str(tmp_path / "missing.py")
    for argv, flag in ((["review", missing], "task"),
                       (["review", GOOD, "--allocation", missing], "--allocation")):
        with pytest.raises(SystemExit) as refused:
            main(argv)
        assert isinstance(refused.value.code, str) and missing in str(refused.value)
        assert flag in str(refused.value)


def test_a_missing_file_exits_one_with_no_traceback(tmp_path):
    done = _wlx(*_check_args(("--rig", str(tmp_path / "missing.py"))))

    assert done.returncode == 1, done.stderr
    assert "Traceback" not in done.stderr and "missing.py" in done.stderr


def test_a_wlx_run_in_its_own_process_lists_the_host_clock(tmp_path):
    """**The suite's seam reaches a child** (the lab-time plan's Call 4): `tests/conftest.py` sets
    `WLX_HOST_CLOCK=unread` for subprocesses, so a `wlx run` started as a person starts it reads
    nothing on any host and lists the host clock's warning (spec §4), which `--accept-warnings`
    accepts, shows whole and records. The session runs."""
    from wl_xcon import hostclock, warnlist

    (entry,) = warnlist.of_host_clock(hostclock.unread(0.0))

    done = _wlx(*_run_args(tmp_path, "--out-of-cage-at", _hhmm()))

    assert done.returncode == 0, done.stderr
    assert f"  warning accepted: host clock: {entry.detail}" in done.stdout.splitlines()
    rows = [json.loads(line) for line in
            (tmp_path / "2027-01-14_01" / "xcon" / "warnings.jsonl").read_text().splitlines()]
    assert [r["how"] for r in rows if r["code"] == "host clock"] == ["--accept-warnings"]


# --- `wlx run --subject` is held to the rule `wlx taskd` holds an animal to (XC-161) ------------


@pytest.mark.parametrize("subject", ["has space", "../outside", "a/b", ".hidden", "x" * 65, ""])
def test_wlx_run_refuses_a_subject_wlx_taskd_would_refuse_before_writing(tmp_path, subject):
    from wl_xcon import service

    assert not service._folder_name(subject), "the same rule, by calling it"
    argv = _run_args(tmp_path, "--out-of-cage-at", _hhmm())
    argv[argv.index("--subject") + 1] = subject

    with pytest.raises(SystemExit) as refused:
        main(argv)

    said = str(refused.value)
    assert isinstance(refused.value.code, str)
    assert "one folder name" in said and repr(subject) in said
    assert not (tmp_path / "2027-01-14_01").exists()


def test_wlx_run_takes_the_rule_from_wlx_taskd_not_a_copy(tmp_path, monkeypatch):
    """Whatever `service._folder_name` says, `wlx run` follows: a stand-in that refuses the
    reference subject refuses it here, so no second rule can drift from the first."""
    from wl_xcon import service

    monkeypatch.setattr(service, "_folder_name", lambda name: False)
    with pytest.raises(SystemExit, match="one folder name"):
        main(_run_args(tmp_path, "--out-of-cage-at", _hhmm()))


# --- wlx check reads --subject-settings only for a stereoscope setup (XC-375) -------------------


def _tripwire_settings(tmp_path) -> tuple[Path, Path]:
    """A settings file that cannot load, and the marker it writes if anything runs it: a check
    that reads it leaves the marker and is refused, one that does not leaves neither."""
    marker = tmp_path / "read.marker"
    path = tmp_path / "tripwire.py"
    path.write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('read')\n"
        "from wl_xcon.geometry import SubjectSettings\n"
        "SETTINGS = SubjectSettings(subject='testmonk', half_ipd_cm=0.0)\n",
        encoding="utf-8",
    )
    return path, marker


def test_wlx_check_direct_view_does_not_read_the_subject_settings(tmp_path, capsys):
    """`wlx run` never reads F in direct view and warns it ignores it (XC-352's H4); `wlx check`
    did read it, and was refused when it did not load."""
    settings, marker = _tripwire_settings(tmp_path)

    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION,
                 "--view", "direct", "--subject-settings", str(settings)]) == 0

    out = capsys.readouterr().out
    assert not marker.exists(), "the file was run"
    assert "warning  settings not read" in out and "direct view reads nothing from it" in out


def test_wlx_check_of_a_direct_task_does_not_read_the_subject_settings_either(tmp_path, capsys):
    """With no `--view`, a task written for direct view is checked in direct view only, so the
    stereoscope's settings are not read for it."""
    settings, marker = _tripwire_settings(tmp_path)

    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION,
                 "--subject-settings", str(settings)]) == 0

    assert not marker.exists()
    assert "direct view reads nothing from it" in capsys.readouterr().out


def test_wlx_check_reads_the_subject_settings_when_a_stereoscope_setup_is_checked(tmp_path):
    for argv in (
        ["--view", "stereoscope"],
        [],  # an `either` task is checked through the stereoscope too
    ):
        settings, marker = _tripwire_settings(tmp_path)
        task = _either_task(tmp_path, 10.0) if not argv else GOOD
        with pytest.raises(SystemExit) as refused:
            main(["check", task, "--rig", RIG_FILE, "--allocation", ALLOCATION, *argv,
                  "--subject-settings", str(settings)])

        assert "not a half-IPD" in str(refused.value)
        assert marker.exists(), "the file was not run"
        marker.unlink()


def test_wlx_check_does_not_refuse_a_missing_subject_settings_file_it_does_not_read(tmp_path):
    assert main(["check", GOOD, "--rig", RIG_FILE, "--allocation", ALLOCATION,
                 "--view", "direct", "--subject-settings", str(tmp_path / "missing.py")]) == 0


def test_a_directory_or_an_unreadable_file_is_said_for_what_it_is(tmp_path):
    """XC-145 (fix round 1, M1): not 'no such file', and not a PermissionError traceback."""
    folder = tmp_path / "folder.py"
    folder.mkdir()
    with pytest.raises(SystemExit) as refused:
        main(_check_args(("--rig", str(folder))))
    assert "is a directory" in refused.value.code and "--rig" in refused.value.code

    locked = tmp_path / "locked.py"
    locked.write_text("X = 1\n", encoding="utf-8")
    locked.chmod(0)
    try:
        if os.access(locked, os.R_OK):
            pytest.skip("this account reads a mode-000 file (root)")
        with pytest.raises(SystemExit) as refused:
            main(_check_args(("task", str(locked))))
    finally:
        locked.chmod(0o600)
    assert "cannot be read" in refused.value.code and "task" in refused.value.code
