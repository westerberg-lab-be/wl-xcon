"""**wl-xpreproc's own watcher over a folder of sessions** (XC-356): its `scan_once`, its completeness
rule and its verifier, a kiosk's animals and their day copies among them (XC-678), as they are,
with its database alone stood in for -- dicts, since no test here has a MySQL server. What lands,
what is quarantined and why are what its tables would hold.

Its watcher imports its DataJoint tables as it loads, so they are stood in for while it does, and
nothing of it is left in `sys.modules` for another test to find."""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import os
import sys
import types
from pathlib import Path

import pytest

#: As `tests/test_service.py`'s guard: a missing checkout skips locally and fails in CI.
try:
    from wl_preproc.contracts import done as their_done
    from wl_preproc.contracts import manifest as their_manifest
    from wl_preproc.contracts import paths as their_paths
except ImportError as missing:  # pragma: no cover - exercised by the CI job
    if os.environ.get("WLX_REQUIRE_PREPROC") == "1":
        raise AssertionError(f"WLX_REQUIRE_PREPROC=1 but wl-xpreproc is not importable ({missing}); "
                             f"its watcher taking our sessions is the only check that it can")
    pytest.skip("no wl-xpreproc checkout", allow_module_level=True)

#: The package's real name in this checkout: wl-xpreproc becomes wl-xsavefile, and leaves the old name
#: an alias, under which a stand-in would never be found. The old one goes once its rename is on its main.
_THEIRS = next(name for name in ("wl_xsavefile", "wl_xpreproc") if importlib.util.find_spec(name))

_TABLES = ("core", "ingest", "pipeline", "paramset")
_LOADED = ("landing", "params", "watcher", "without")


def _watcher():
    schema = importlib.import_module(f"{_THEIRS}.schema")
    names = ([f"{_THEIRS}.schema.{name}" for name in _TABLES]
             + [f"{_THEIRS}.ingest.{name}" for name in _LOADED])
    kept = {name: sys.modules.pop(name) for name in names if name in sys.modules}
    had = {name: getattr(schema, name) for name in _TABLES if hasattr(schema, name)}
    try:
        for name in _TABLES:
            stand_in = types.ModuleType(f"{_THEIRS}.schema.{name}")
            stand_in.ContentionExhausted = type("ContentionExhausted", (Exception,), {})
            sys.modules[stand_in.__name__] = stand_in
            setattr(schema, name, stand_in)
        return importlib.import_module(f"{_THEIRS}.ingest.watcher")
    finally:
        for name in names:
            sys.modules.pop(name, None)
        for name in _TABLES:
            if hasattr(schema, name):
                delattr(schema, name)
        sys.modules.update(kept)
        for name, module in had.items():
            setattr(schema, name, module)


@contextlib.contextmanager
def _database_up_to_date():
    """Their pass first asks the database whether it takes every system their code names
    (`schema/systems_enum.py`, since their `63be3133`), importing that module as it asks: stood in
    for during a pass, as the tables are, since there is no database here to be behind."""
    schema = importlib.import_module(f"{_THEIRS}.schema")
    name = f"{_THEIRS}.schema.systems_enum"
    stand_in = types.ModuleType(name)
    stand_in.require_widened = lambda prefix: None
    kept, had = sys.modules.get(name), getattr(schema, "systems_enum", None)
    sys.modules[name] = schema.systems_enum = stand_in
    try:
        yield
    finally:
        del sys.modules[name], schema.systems_enum
        if kept is not None:
            sys.modules[name] = kept
        if had is not None:
            schema.systems_enum = had


class Pipeline:
    """`scan()` passes over `root` once, as their daemon does, and gives each session's outcome by its
    folder's name; `landed` what each landed with, and `quarantined` each refusal's reason."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.watcher = _watcher()
        #: Their kiosk intake's readers (`ingest/kiosk.py`), as their watcher loaded them.
        self.kiosk = sys.modules[f"{_THEIRS}.ingest.kiosk"]
        self.landed: dict[str, dict] = {}
        #: Every session landed, a kiosk animal's day among them: `(manifest, integrity)`.
        self.landings: list[tuple] = []
        self.quarantined: dict[str, tuple[str, dict]] = {}
        self._keys: list = []
        #: Each kiosk animal's days landed, by `(kiosk folder, animal folder)`: their `KioskCopy`.
        self._days: dict[tuple[str, str], set] = {}
        landing = self.watcher.landing
        # The calls of theirs that read or write the database, and nothing else of theirs: four for
        # every session, and a kiosk day's record of where it was copied from (XC-678).
        landing.already_ingested = lambda key, prefix: key in self._keys
        landing.waived_systems = lambda key, prefix: frozenset()
        landing.quarantine = self._quarantine
        landing.land_session = self._land
        landing.record_kiosk_copy = self._copied
        self.watcher._landed_days = lambda kiosk_dir, animal_dir, prefix: set(
            self._days.get((str(kiosk_dir), Path(animal_dir).name), ()))
        # Its own headroom rule is about the pipeline's disk, not this computer's.
        self.watcher.refuses_new_sessions = lambda root: False

    def _quarantine(self, session_dir, *, reason, detail, **_rest) -> None:
        self.quarantined[Path(session_dir).name] = (reason, detail)

    def _copied(self, copy_dir, day_manifest, kiosk_dir, lab_day, **_rest) -> None:
        self._days.setdefault((str(kiosk_dir), day_manifest.animal_folder), set()).add(lab_day)

    def _land(self, layout, manifest, topology, integrity, _digest, **_rest) -> None:
        self._keys.append(self.watcher.landing.manifest_session_key(manifest))
        self.landings.append((manifest, str(integrity)))
        self.landed[manifest.session_id] = {
            "manifest": manifest, "integrity": str(integrity),
            "topology": {name: str(state) for name, state in topology.items()}}

    def scan(self) -> dict[str, str]:
        with _database_up_to_date():
            result = self.watcher.scan_once(self.root)
        assert result.root_error is None
        return {Path(folder).name: str(outcome) for folder, outcome in result.outcomes.items()}


    def scan_paths(self) -> dict[str, str]:
        """`scan`, each outcome by its folder's path under `root`: a kiosk's animal is
        `<sid>/<animal>`, and each day of it copied and landed `kiosk-animals/<animal>/<day>/<sid>`."""
        with _database_up_to_date():
            result = self.watcher.scan_once(self.root)
        assert result.root_error is None
        root = self.root.resolve()
        return {Path(folder).resolve().relative_to(root).as_posix(): str(outcome)
                for folder, outcome in result.outcomes.items()}


def marker(session: Path) -> "their_done.DoneMarker":
    """`xcon/DONE`, read by their model."""
    return their_done.DoneMarker.from_yaml((session / "xcon" / "DONE").read_text(encoding="utf-8"))


def land_system(session: Path, system: str) -> None:
    """One acquisition system's folder, as its own transfer leaves it: a file, and its marker."""
    folder = session / system
    folder.mkdir()
    (folder / "data.bin").write_bytes(b"recorded")
    (folder / "DONE").write_text(
        f"schema_version: 1\nsystem: {system}\ntransfer_finished_at: '2027-01-14T13:00:00+00:00'\n"
        f"files:\n- path: data.bin\n  bytes: 8\n"
        f"  blake3: {their_done.blake3_file(folder / 'data.bin')}\n", encoding="utf-8")
