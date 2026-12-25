"""**Which wl-xcon this process is running** (XC-340): its version, its commit, and whether its own files
are exactly that commit's, for the record (`config.json` and every run's start row; a kiosk's `opened`
and `restarted` rows). A task's content hash names what the task declares, never the program that ran
it.

- **Taken once, as the process starts** (`take`, from `wlx taskd` and `wlx run`), since the code in
  memory is that of the start: a checkout pulled under a running service changes neither. An opening
  reads what was taken (`taken`), so it runs no program and waits on nothing, and no trial comes near
  it.
- **It never fails**: what cannot be known is None, with one sentence of why for staff (`Taken.why`),
  which names no path. A process that never asked says so the same way.
- **Four fields and no more**, published as written by wl-xsavefile: no path, branch, computer or
  person. It reads a null `commit`, or a `clean` that is not true, as "exact program not known".
- **`clean`** is about what this program runs (`OWN`): the package, its `pyproject.toml` and the display's
  source. A change to a tracked file of these, or an untracked file in the package that Python could
  import, makes it False; untracked data, and anything in `docs/`, `tests/`, `tools/` or `tasks/`, does
  not (a task is recorded by its own content). Whether the display's built program is of this commit is
  not known from here.
- **git is asked, never the network**, all of it within `BOUND_S` seconds.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from importlib import metadata
from pathlib import Path
from typing import NamedTuple

NAME = "wl-xcon"
#: The longest every question to git may take together, in seconds: a git that hangs delays the
#: program's start by this and an opening by nothing.
BOUND_S = 5.0
#: What this program runs, from the checkout's root (the module docstring).
PACKAGE = "wl_xcon"
OWN = (PACKAGE, "pyproject.toml", "display")
#: The endings of a file Python could import from the package's folder.
IMPORTED = (".py", ".pyc", ".so")

_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class Taken(NamedTuple):
    """What was found: the record's fields but its `name`, and `why` where one is not known."""

    version: "str | None"
    commit: "str | None"
    clean: "bool | None"
    why: "str | None" = None

    def as_record(self) -> dict:
        """The record's `software`, exactly these four fields."""
        return {"name": NAME, "version": self.version, "commit": self.commit, "clean": self.clean}


class _Unknown(Exception):
    """Why something could not be found, as a sentence's end that names no path."""


_NEVER = Taken(None, None, None, "it was never asked as this program started")
_taken: "Taken | None" = None


def take() -> Taken:
    """What this process runs, found now and kept: a second call finds nothing again."""
    global _taken
    if _taken is None:
        _taken = read(Path(__file__).resolve().parent)
    return _taken


def taken() -> Taken:
    """What `take` found, at no cost; nothing known where this process never asked."""
    return _NEVER if _taken is None else _taken


def warning() -> "str | None":
    """The one sentence staff are shown as a session opens or resumes, or None where all is known."""
    why = taken().why
    return None if why is None else (
        f"this session's record cannot say exactly which wl-xcon made it: {why}; nothing else is "
        f"affected")


def version() -> "str | None":
    """This package's version as installed, or None where it is run from a tree that is not."""
    try:
        return metadata.version(NAME)
    except Exception:  # noqa: BLE001 -- unreadable metadata is an unknown version, never a raise
        return None


def read(package: Path, *, bound_s: "float | None" = None) -> Taken:
    """`Taken` for the package folder `package`, never raising, within `bound_s` seconds (`BOUND_S`)."""
    until = time.monotonic() + (BOUND_S if bound_s is None else bound_s)
    known = version()
    whys = [] if known is not None else ["its installed version cannot be read"]
    commit = clean = None
    try:
        commit = _commit(package, until)
        clean = _clean(package.parent, until)
    except _Unknown as unknown:
        whys.append(str(unknown))
    except Exception as failed:  # noqa: BLE001 -- never the start's end; its text may hold a path
        whys.append(f"git could not be asked ({type(failed).__name__})")
    return Taken(known, commit, clean, " and ".join(whys) or None)


def _commit(package: Path, until: float) -> str:
    """The commit of the checkout whose root holds `package`. A repository that only happens to be
    around it, as an installed package's may be, is not its own."""
    root = package.parent
    said = _git(root, until, "rev-parse", "--show-toplevel", "HEAD").rstrip("\n").rsplit("\n", 1)
    if (len(said) != 2 or not _COMMIT.fullmatch(said[1]) or not os.path.samefile(said[0], root)
            or not _git(root, until, "ls-tree", "--name-only", "HEAD", "--",
                        f"{package.name}/__init__.py")):
        raise _Unknown("it does not run from a git checkout of its own")
    return said[1]


def _clean(root: Path, until: float) -> bool:
    """Whether the program's own files at `root` are its commit's (the module docstring)."""
    said = _git(root, until, "status", "--porcelain=v1", "-z", "--no-renames",
                "--untracked-files=all", "--", *OWN)
    for entry in filter(None, said.split("\0")):
        state, name = entry[:2], entry[3:]
        if state != "??" or (name.startswith(f"{PACKAGE}/") and name.endswith(IMPORTED)):
            return False
    return True


def _git(root: Path, until: float, *asked: str) -> str:
    """git's answer at `root`, with the network, prompts, its index lock and its file-watching daemon
    off, and no `GIT_` variable of this process's. **Nothing it started is left**: it runs in a group of
    its own, killed at `until`."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(LC_ALL="C", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    try:
        child = subprocess.Popen(["git", "-c", "core.fsmonitor=false", *asked], cwd=root, env=env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        raise _Unknown("git is not installed or cannot be run") from None
    try:
        said, _ = child.communicate(timeout=max(0.0, until - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise _Unknown("git did not answer in time") from None
    finally:
        if child.returncode is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                child.kill()
            child.stdout.close()
            try:
                child.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass                          # stuck in the kernel: left to end by itself
    if child.returncode != 0:
        raise _Unknown("it does not run from a git checkout git can read")
    return said.decode("utf-8", "surrogateescape")
