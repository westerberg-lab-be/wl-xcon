"""**wl-xpreproc's own watcher over a folder of sessions** (XC-356): its `scan_once`, its completeness
rule and its verifier, as they are, with its database alone stood in for -- two dicts, since no
test here has a MySQL server. What lands, what is quarantined and why are what its tables would
hold.

Its watcher imports its DataJoint tables as it loads, so they are stood in for while it does, and
nothing of it is left in `sys.modules` for another test to find."""

from __future__ import annotations

import importlib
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

_TABLES = ("core", "ingest", "pipeline", "paramset")
_LOADED = ("landing", "params", "watcher", "without")


def _watcher():
    schema = importlib.import_module("wl_xpreproc.schema")
    names = ([f"wl_xpreproc.schema.{name}" for name in _TABLES]
             + [f"wl_xpreproc.ingest.{name}" for name in _LOADED])
    kept = {name: sys.modules.pop(name) for name in names if name in sys.modules}
    had = {name: getattr(schema, name) for name in _TABLES if hasattr(schema, name)}
    try:
        for name in _TABLES:
            stand_in = types.ModuleType(f"wl_xpreproc.schema.{name}")
            stand_in.ContentionExhausted = type("ContentionExhausted", (Exception,), {})
            sys.modules[stand_in.__name__] = stand_in
            setattr(schema, name, stand_in)
        return importlib.import_module("wl_xpreproc.ingest.watcher")
    finally:
        for name in names:
            sys.modules.pop(name, None)
        for name in _TABLES:
            if hasattr(schema, name):
                delattr(schema, name)
        sys.modules.update(kept)
        for name, module in had.items():
            setattr(schema, name, module)


class Pipeline:
    """`scan()` passes over `root` once, as their daemon does, and gives each session's outcome by its
    folder's name; `landed` what each landed with, and `quarantined` each refusal's reason."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.watcher = _watcher()
        self.landed: dict[str, dict] = {}
        self.quarantined: dict[str, tuple[str, dict]] = {}
        self._keys: list = []
        landing = self.watcher.landing
        # The four calls of theirs that read or write the database, and nothing else of theirs.
        landing.already_ingested = lambda key, prefix: key in self._keys
        landing.waived_systems = lambda key, prefix: frozenset()
        landing.quarantine = self._quarantine
        landing.land_session = self._land
        # Its own headroom rule is about the pipeline's disk, not this computer's.
        self.watcher.refuses_new_sessions = lambda root: False

    def _quarantine(self, session_dir, *, reason, detail, **_rest) -> None:
        self.quarantined[Path(session_dir).name] = (reason, detail)

    def _land(self, layout, manifest, topology, integrity, _digest, **_rest) -> None:
        self._keys.append(self.watcher.landing.manifest_session_key(manifest))
        self.landed[manifest.session_id] = {
            "manifest": manifest, "integrity": str(integrity),
            "topology": {name: str(state) for name, state in topology.items()}}

    def scan(self) -> dict[str, str]:
        result = self.watcher.scan_once(self.root)
        assert result.root_error is None
        return {Path(folder).name: str(outcome) for folder, outcome in result.outcomes.items()}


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
