"""**Which wl-xcon made a session** (`wl_xcon.software`; XC-340): what is found of a checkout, what is
not and why, that finding it takes a bounded time and never raises, and that `config.json`, every run's
start row and a kiosk's own log say it."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from test_kiosk_doses import _earn, _lanes, _opened
from test_kiosk_lanes import _rows as _kiosk_rows
from test_kiosk_open import FIRST, _service as _kiosk_service
from test_service import BY, _folders, _made, _open, _run_to_its_end, _runs, _start, _step
from wl_xcon import cli, software
from wl_xcon.link import ResumeSession
from wl_xcon.software import Taken

ROOT = Path(__file__).resolve().parents[1]
KNOWN = Taken("1.0", "a" * 40, True)
OTHER = Taken("1.0", "b" * 40, False)


def _git(root: Path, *asked: str) -> str:
    """git for the test's own repository, with no configuration but its own."""
    env = {**{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t", *asked], cwd=root, env=env, check=True,
        capture_output=True, text=True).stdout.strip()


@pytest.fixture
def checkout(tmp_path):
    """A small committed checkout shaped as this one: the package, what else it runs, and more."""
    root = tmp_path / "checkout"
    for name in ("wl_xcon/__init__.py", "wl_xcon/taskd.py", "wl_xcon/cie/table.csv",
                 "pyproject.toml", "display/src/main.rs", "docs/a.md", "tools/t.py", "tasks/one.py"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("one\n")
    (root / ".gitignore").write_text("__pycache__/\n")
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "one")
    return root


def _fake_git(tmp_path, monkeypatch, script: str) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "git").write_text("#!/bin/sh\n" + script)
    (folder / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


# --- what is found ---------------------------------------------------------------------------------


def test_a_clean_checkout_gives_its_commit_and_true(checkout):
    found = software.read(checkout / "wl_xcon")
    assert found == Taken(software.version(), _git(checkout, "rev-parse", "HEAD"), True, None)
    assert found.version is not None
    assert found.as_record() == {"name": "wl-xcon", "version": found.version,
                                 "commit": found.commit, "clean": True}


@pytest.mark.parametrize("name", ["wl_xcon/taskd.py", "wl_xcon/cie/table.csv", "pyproject.toml",
                                  "display/src/main.rs"])
@pytest.mark.parametrize("how", ["changed", "staged", "deleted"])
def test_a_file_the_program_runs_that_is_not_the_commits_is_not_clean(checkout, name, how):
    if how == "deleted":
        (checkout / name).unlink()
    else:
        (checkout / name).write_text("two\n")
    if how == "staged":
        _git(checkout, "add", ".")
    found = software.read(checkout / "wl_xcon")
    assert (found.commit, found.clean, found.why) == (_git(checkout, "rev-parse", "HEAD"), False,
                                                      None)


def test_a_new_module_in_the_package_is_not_clean(checkout):
    """Python would import it, so the program is not that commit's."""
    (checkout / "wl_xcon" / "new.py").write_text("")
    assert software.read(checkout / "wl_xcon").clean is False


def test_what_the_program_does_not_run_leaves_it_clean(checkout):
    """Documents, tools, tests and tasks changed; sample folders, data in the package and compiled
    files left untracked."""
    for name in ("docs/a.md", "tools/t.py", "tasks/one.py", "sample/run.py", "tests/new.py",
                 "display/notes.txt", "wl_xcon/notes.txt", "wl_xcon/__pycache__/taskd.pyc"):
        (checkout / name).parent.mkdir(parents=True, exist_ok=True)
        (checkout / name).write_text("two\n")
    assert software.read(checkout / "wl_xcon").clean is True


def test_a_repository_that_only_holds_the_package_is_not_its_own(checkout):
    """An installed copy inside some other repository, one that repository keeps a copy of, and one its
    root holds without tracking it: none is that repository's commit."""
    inside, kept = checkout / "venv" / "wl_xcon", checkout / "vendor" / "wl_xcon"
    shutil.copytree(checkout / "wl_xcon", kept)
    _git(checkout, "add", "vendor")
    _git(checkout, "commit", "-q", "-m", "two")
    shutil.copytree(checkout / "wl_xcon", inside)
    (checkout / "other").mkdir()
    (checkout / "other" / "__init__.py").write_text("")
    for package in (inside, kept, checkout / "other"):
        found = software.read(package)
        assert (found.commit, found.clean) == (None, None)
        assert found.why == "it does not run from a git checkout of its own"


def test_the_environments_own_git_variables_are_not_followed(checkout, tmp_path, monkeypatch):
    """`GIT_DIR`, which a git hook sets, would name another repository's commit."""
    other = tmp_path / "another"
    other.mkdir()
    _git(other, "init", "-q")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    assert software.read(checkout / "wl_xcon").clean is True


# --- what cannot be ---------------------------------------------------------------------------------


def test_no_git_at_all_is_not_known(checkout, tmp_path, monkeypatch):
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    found = software.read(checkout / "wl_xcon")
    assert found == Taken(software.version(), None, None, "git is not installed or cannot be run")


def test_no_checkout_is_not_known(tmp_path, monkeypatch):
    (tmp_path / "wl_xcon").mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    found = software.read(tmp_path / "wl_xcon")
    assert (found.commit, found.clean) == (None, None)
    assert found.why == "it does not run from a git checkout git can read"


def test_a_git_that_hangs_is_left_within_the_bound_and_killed(checkout, tmp_path, monkeypatch):
    """It and what it started: nothing is left running."""
    _fake_git(tmp_path, monkeypatch, f"sleep 600 &\necho $! > {tmp_path}/child\nwait\n")
    began = time.monotonic()
    found = software.read(checkout / "wl_xcon", bound_s=1.0)
    assert time.monotonic() - began < 10
    assert found == Taken(software.version(), None, None, "git did not answer in time")
    child = int((tmp_path / "child").read_text())
    for _ in range(100):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the hung git's own child still runs")


def test_a_git_that_answers_nonsense_is_not_known(checkout, tmp_path, monkeypatch):
    _fake_git(tmp_path, monkeypatch, "echo hello\n")
    found = software.read(checkout / "wl_xcon")
    assert (found.commit, found.clean) == (None, None) and found.why


def test_a_commit_found_is_kept_where_the_files_cannot_be_compared(checkout, tmp_path, monkeypatch):
    real = shutil.which("git")
    _fake_git(tmp_path, monkeypatch,
              f'for a in "$@"; do [ "$a" = status ] && exit 128; done\nexec {real} "$@"\n')
    found = software.read(checkout / "wl_xcon")
    assert found.commit == _git(checkout, "rev-parse", "HEAD") and found.clean is None
    assert found.why


def test_a_fault_of_any_kind_is_not_known_and_names_no_path(checkout, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError(f"{checkout} is broken")

    monkeypatch.setattr(software, "_git", broken)
    found = software.read(checkout / "wl_xcon")
    assert found.why == "git could not be asked (RuntimeError)"


def test_an_unreadable_version_is_null_and_said(checkout, monkeypatch):
    def broken(name):
        raise software.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(software.metadata, "version", broken)
    found = software.read(checkout / "wl_xcon")
    assert found.version is None and found.clean is True
    assert found.why == "its installed version cannot be read"


# --- taken once, as the process starts --------------------------------------------------------------


def test_it_is_taken_once_and_of_this_package(monkeypatch):
    asked = []
    monkeypatch.setattr(software, "_taken", None)
    monkeypatch.setattr(software, "read", lambda package: asked.append(package) or KNOWN)
    assert software.taken().commit is None and "never asked" in software.warning()
    assert software.take() == KNOWN and software.take() == KNOWN and software.taken() == KNOWN
    assert asked == [ROOT / "wl_xcon"] and software.warning() is None


def test_wlx_taskd_takes_it_before_its_service_starts(monkeypatch):
    from wl_xcon import service

    seen = []
    monkeypatch.setattr(software, "_taken", None)
    monkeypatch.setattr(software, "read", lambda package: KNOWN)
    monkeypatch.setattr(service, "run", lambda args: seen.append(software.taken()) or 0)
    assert cli.main(["taskd", "--rig", "tasks/rig.py", "--allocation", "tasks/allocation.py",
                     "--subjects", "s", "--tasks", "t", "--root", "r", "--link", "tcp://l,tcp://m"]) == 0
    assert seen == [KNOWN]


def test_wlx_run_takes_it_before_anything_else(monkeypatch):
    monkeypatch.setattr(software, "_taken", None)
    monkeypatch.setattr(software, "read", lambda package: KNOWN)
    with pytest.raises(SystemExit, match="an animal is one folder name"):
        cli.main(["run", "no-such-task.py", "--rig", "tasks/rig.py", "--view", "direct",
                  "--kind", "training", "--allocation", "tasks/allocation.py", "--subject", "../x",
                  "--root", "r", "--session-id", "2027-01-14_03", "--bounds", "b.py",
                  "--out-of-cage-at", "08:00"])
    assert software.taken() == KNOWN


# --- in the record ----------------------------------------------------------------------------------


def _config(root: Path) -> dict:
    return json.loads((root / "2027-01-14_01" / "xcon" / "config.json").read_text())


def _starts(root: Path) -> list[dict]:
    return [row["software"] for row in _runs(root) if row["event"] == "start"]


def _said(service) -> list[str]:
    """The staff warnings about which wl-xcon it is, on the session's feed."""
    return [control[3] for control in service.session.controls
            if "which wl-xcon" in control[3]]


@pytest.mark.parametrize("later", [KNOWN, OTHER], ids=["the same", "another"])
def test_a_session_says_which_wl_xcon_opened_it_and_each_run_which_ran_it(
        tmp_path, monkeypatch, later):
    """`config.json` at the opening, never rewritten by a resume; each run's start row, so a session
    resumed by another version says so on every run after."""
    monkeypatch.setattr(software, "_taken", KNOWN)
    folders = _folders(tmp_path)
    first = _made(folders)
    _step(first, _open())
    _step(first, _start())
    _run_to_its_end(first)
    monkeypatch.setattr(software, "_taken", later)
    second = _made(folders)
    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))
    _step(second, _start())
    _run_to_its_end(second)

    config = _config(folders[2])
    assert config["software"] == KNOWN.as_record()
    assert set(config["software"]) == {"name", "version", "commit", "clean"}
    assert _starts(folders[2]) == [KNOWN.as_record(), later.as_record()]


def test_an_opening_asks_git_nothing(tmp_path, monkeypatch):
    """Taken at the process's start: an opening, a run and a resume wait on no program."""
    def asked(*args, **kwargs):
        raise AssertionError("git asked after the start")

    monkeypatch.setattr(software, "_git", asked)
    monkeypatch.setattr(software, "_taken", None)
    folders = _folders(tmp_path)
    service = _made(folders)
    _step(service, _open())
    _step(service, _start())
    _run_to_its_end(service)
    assert _starts(folders[2]) == [{"name": "wl-xcon", "version": None, "commit": None,
                                    "clean": None}]


def test_one_warning_where_it_is_not_known_and_none_where_it_is(tmp_path, monkeypatch):
    """At the opening, and again at a resume, whose process is another; never once a run."""
    folders = _folders(tmp_path)
    monkeypatch.setattr(software, "_taken", Taken("1.0", None, None, "git did not answer in time"))
    first = _made(folders)
    _step(first, _open())
    _step(first, _start())
    _run_to_its_end(first)
    (said,) = _said(first)
    assert "git did not answer in time" in said
    second = _made(folders)
    _step(second, ResumeSession(by=BY, session_id="2027-01-14_01"))
    assert len(_said(second)) == 1
    monkeypatch.setattr(software, "_taken", OTHER)
    third = _made(folders)
    _step(third, ResumeSession(by=BY, session_id="2027-01-14_01"))
    assert _said(third) == [], "known, if not clean, is no warning"


def test_a_kiosk_and_its_lanes_say_it_and_its_restart_says_its_own(tmp_path, monkeypatch):
    """The kiosk's `opened` row and each lane's `config.json` and start rows; after a restart by
    another version, its `restarted` row and the lane's next start row."""
    monkeypatch.setattr(software, "_taken", KNOWN)
    cage, service = _opened(tmp_path, {1: "ab01"})
    (lane,) = _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    xcon = lane.session.directory
    (opened,) = _kiosk_rows(cage, "opened")
    assert opened["software"] == KNOWN.as_record()
    assert json.loads((xcon / "config.json").read_text())["software"] == KNOWN.as_record()

    monkeypatch.setattr(software, "_taken", OTHER)
    again = _kiosk_service(cage)
    again.identity = cage.asserted
    _step(again)
    assert again.kiosk.session_id == FIRST
    _lanes(again, cage, "ab01")
    (restarted,) = _kiosk_rows(cage, "restarted")
    assert restarted["software"] == OTHER.as_record()
    starts = [json.loads(line) for line in (xcon / "runs.jsonl").read_text().splitlines()]
    assert [row["software"] for row in starts if row["event"] == "start"] == [
        KNOWN.as_record(), OTHER.as_record()]
    assert json.loads((xcon / "config.json").read_text())["software"] == KNOWN.as_record()


def test_a_kiosk_warns_once_for_all_its_lanes(tmp_path, monkeypatch):
    monkeypatch.setattr(software, "_taken", Taken("1.0", None, None, "git did not answer in time"))
    cage, service = _opened(tmp_path, {1: "ab01"})
    lanes = _lanes(service, cage, "ab01", "cd02")
    warned = [control.said for control in service.controls if "which wl-xcon" in control.said]
    assert len(warned) == 1
    for lane in lanes:
        assert not [row for row in lane.session._controls if "which wl-xcon" in row[3]]
    again = _kiosk_service(cage)
    again.identity = cage.asserted
    _step(again)
    assert len([c for c in again.controls if "which wl-xcon" in c.said]) == 1
