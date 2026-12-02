"""The display's mode, the rate a session runs at, and the rig file (build E's Task 7; its design §5.6).

The display reports the output's mode into its region's mode section (`shm.SCHEMA` 2, ADR-0013),
`display.Display.mode()` reads it, and the session's frame period is the reported refresh's: no
240 Hz constant survives in the rig service. The rig file says the mode the panel runs in
(`Rig.refresh_hz`, `bit_depth`, `variable_refresh`, `panel_identity`), which a no-op display runs in
(`display.NoOp.at`) and a reported mode is checked against (`warnlist.of_display`; its own tests are
`tests/test_warnlist.py`'s).

The tests marked `display` need Linux on x86-64 and the built binaries, `display_gpu` a Vulkan
device too (`tests/conftest.py`); the rest run everywhere.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import math
import os
import select
import subprocess
import uuid
from pathlib import Path

import pytest

from _rig import RIG
from wl_xcon import display, shm, warnlist
from wl_xcon.cli import _load_rig
from wl_xcon.geometry import Patch, Rig

ROOT = Path(__file__).resolve().parents[1]

#: The modules no 240 Hz constant may survive in (design §9.1: "no 240 Hz constant survives in the
#: display or the rig service").
RIG_SERVICE = ("service", "taskd", "cli", "display", "shm")

#: A mode a display might report, every field set away from the peer's.
REPORTED = {
    "width_px": 3840, "height_px": 2160, "format": "a2b10g10r10", "bits": 10, "dithered": False,
    "variable_refresh": False, "panel": "AUS PG27UCDM 0123", "present_timing": True,
    "development": False, "output_table": "identity", "gpu": "llvmpipe (LLVM 20.1.2, 256 bits)",
    "driver": "0.0.1 µ",
}


@pytest.fixture
def region_path():
    """A fresh region path, removed afterwards with anything a create left beside it."""
    base = Path("/dev/shm") if Path("/dev/shm").is_dir() else Path(os.environ.get("TMPDIR", "/tmp"))
    path = base / f"wlx-display-mode-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    yield str(path)
    for leftover in base.glob(path.name + "*"):
        leftover.unlink(missing_ok=True)


def _params(refresh_mhz=120_000) -> shm.Params:
    return shm.Params(4096, 8, shm.ring_len_for(refresh_mhz), refresh_mhz)


# --- no constant rate -----------------------------------------------------------------------------


def _rate_literals(tree: ast.AST) -> list[tuple[int, str]]:
    """Every number 240 in code (never in a string), and every `1 / 240`, by the parser."""
    found = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and type(node.value) in (int, float)
                and (node.value == 240 or math.isclose(node.value, 1 / 240))):
            found.append((node.lineno, repr(node.value)))
    return found


def test_no_240_hz_constant_survives_in_the_rig_service():
    """**The session's frame period is its display's** (design §5.6, §9.1): `ast` over the rig
    service's modules finds no number 240, nor 1/240, in code -- a docstring's or a comment's "240
    Hz" is no rate -- and no `FRAME_PERIOD` left in `service`. The rig file's 240 is configuration,
    read through `Rig.refresh_hz`, and is not read here."""
    for name in RIG_SERVICE:
        tree = ast.parse((ROOT / "wl_xcon" / f"{name}.py").read_text(encoding="utf-8"))
        assert _rate_literals(tree) == [], name
    service = ast.parse((ROOT / "wl_xcon" / "service.py").read_text(encoding="utf-8"))
    assigned = {target.id for node in ast.walk(service) if isinstance(node, ast.Assign)
                for target in node.targets if isinstance(target, ast.Name)}
    assert "FRAME_PERIOD" not in assigned
    # The parser's own check can fail: it finds the constant `service.py` held until this build.
    assert sorted(_rate_literals(ast.parse("FRAME_PERIOD = 1 / 240\nRATE = 240.0"))) == [
        (1, "240"), (2, "240.0")]


# --- the rig file's mode --------------------------------------------------------------------------


def test_the_rig_file_says_the_mode_its_panel_runs_in():
    """`tasks/rig.py`: the PG32UCDM3's listed 240 Hz and 10 bits (S0 §5.1), variable refresh off,
    and no panel identity until it is read from the display at bring-up."""
    rig = _load_rig(ROOT / "tasks" / "rig.py")
    assert (rig.refresh_hz, rig.bit_depth, rig.variable_refresh, rig.panel_identity) == (
        240.0, 10, False, None)
    text = (ROOT / "tasks" / "rig.py").read_text(encoding="utf-8")
    assert "NOT YET MEASURED: read from the display at bring-up" in text
    # The defaults are the same, so a rig file written before this build runs as it did.
    bare = Rig(panel_width_cm=58.997, panel_height_cm=33.293, screen_distance_cm=50.0,
               mask_deg=12.0, half_ipd_range_cm=(1.5, 1.9), pixels=(3840, 2160))
    assert (bare.refresh_hz, bare.bit_depth, bare.variable_refresh, bare.panel_identity) == (
        240.0, 10, False, None)


@pytest.mark.parametrize("field, value", [
    ("refresh_hz", 0.0), ("refresh_hz", -120.0), ("refresh_hz", math.nan), ("refresh_hz", math.inf),
    ("refresh_hz", True), ("refresh_hz", "240"), ("refresh_hz", 1e-5),
    ("bit_depth", 0), ("bit_depth", 10.0), ("bit_depth", True),
    ("variable_refresh", None), ("variable_refresh", 0),
    ("panel_identity", ""), ("panel_identity", "  "), ("panel_identity", 7),
])
def test_a_rig_file_whose_mode_is_not_one_is_refused(field, value):
    with pytest.raises(ValueError, match=f"a rig's {field}"):
        dataclasses.replace(RIG, **{field: value})


def test_a_noop_display_runs_in_the_rig_files_mode():
    """`display.NoOp.at(rig)`: the rig file's pixels, refresh (to the millihertz), bit depth,
    variable refresh and identity, and nothing of any display's; its frame period the refresh's."""
    rig = dataclasses.replace(RIG, refresh_hz=119.88, bit_depth=8, variable_refresh=True,
                              panel_identity="AUS PG27UCDM 0123")
    mode = display.NoOp.at(rig).mode()
    assert mode == display.Mode(
        width_px=3840, height_px=2160, refresh_mhz=119_880, format=display.NO_DISPLAY, bits=8,
        dithered=False, variable_refresh=True, panel="AUS PG27UCDM 0123", present_timing=False,
        development=False, output_table=display.NO_DISPLAY, gpu=display.NO_DISPLAY,
        driver=display.NO_DISPLAY)
    assert mode.frame_period == pytest.approx(1 / 119.88, rel=1e-12)
    assert display.NoOp.at(RIG).mode().frame_period == 1 / 240
    # In its own mode it disagrees with its rig file in nothing; it says only its variable refresh.
    assert [e.code for e in warnlist.of_display(mode, rig, demo=True)] == [
        "display-variable-refresh"]
    assert warnlist.of_display(display.NoOp.at(RIG).mode(), RIG, demo=True) == []
    # Outside a demo it shows the animal nothing, and says so (`display-none`).
    assert [e.code for e in warnlist.of_display(display.NoOp.at(RIG).mode(), RIG)] == [
        "display-none"]


# --- the region's mode section (both sides' form, everywhere) ------------------------------------


def test_the_mode_section_follows_the_header_and_the_client_line_follows_it():
    lay = shm.layout(_params())
    assert shm.SCHEMA == 2
    assert lay.mode_offset == shm.HEADER_BYTES and lay.mode_bytes == shm.MODE_BYTES
    assert lay.client_offset == lay.mode_offset + shm.MODE_BYTES
    assert shm.MODE_BYTES % shm.LINE == 0 and shm.MODE_BYTES == 64 + 5 * 256
    assert shm.MODE_TEXTS == ("format", "output_table", "gpu", "driver", "panel")
    assert sorted(shm.PEER_MODE) == sorted(f.name for f in dataclasses.fields(display.Mode)
                                           if f.name != "refresh_mhz")


@pytest.mark.parametrize("mode", [
    REPORTED, shm.PEER_MODE,
    {**REPORTED, "variable_refresh": None, "panel": None, "dithered": True, "bits": 8},
    {**REPORTED, "variable_refresh": True, "development": True, "present_timing": False},
    {**REPORTED, "gpu": "x" * shm.MODE_TEXT_BYTES},
])
def test_a_mode_section_reads_back_as_written(mode):
    data = shm._mode_bytes(mode)
    assert len(data) == shm.MODE_BYTES
    assert shm._mode_of("r", data) == mode


@pytest.mark.parametrize("change, says", [
    ({"gpu": "x" * (shm.MODE_TEXT_BYTES + 1)}, "gpu is 249 bytes.*never cut"),
    ({"format": ""}, "format is a word"),
    ({"panel": ""}, "panel is a word"),
    ({"variable_refresh": 0}, "variable_refresh is True, False or None"),
    ({"bits": -1}, "bits is a whole number"),
    ({"dithered": 1}, "dithered is True or False"),
])
def test_a_mode_that_is_not_one_is_refused_before_it_is_written(change, says):
    with pytest.raises(ValueError, match=says):
        shm._mode_bytes({**REPORTED, **change})


def test_a_mode_section_this_build_did_not_write_is_refused():
    data = bytearray(shm._mode_bytes(REPORTED))
    bad = bytearray(data)
    bad[24:32] = (1 << 3).to_bytes(8, "little")
    with pytest.raises(shm.RegionRefused, match="flags 0x8"):
        shm._mode_of("r", bytes(bad))
    bad = bytearray(data)
    bad[32:40] = (3).to_bytes(8, "little")
    with pytest.raises(shm.RegionRefused, match="variable refresh 3"):
        shm._mode_of("r", bytes(bad))
    bad = bytearray(data)
    bad[64:72] = (0).to_bytes(8, "little")
    with pytest.raises(shm.RegionRefused, match="gives no format"):
        shm._mode_of("r", bytes(bad))
    bad = bytearray(data)
    bad[64:72] = (shm.MODE_TEXT_BYTES + 1).to_bytes(8, "little")
    with pytest.raises(shm.RegionRefused, match="gives its format 249 bytes"):
        shm._mode_of("r", bytes(bad))
    bad = bytearray(data)
    bad[72] = 0xFF
    with pytest.raises(shm.RegionRefused, match="not UTF-8"):
        shm._mode_of("r", bytes(bad))


# --- the region's mode section, both sides (Linux) -----------------------------------------------


@pytest.fixture
def peer(display_binary):
    binary = str(display_binary("wlx-peer"))

    def run(*args, timeout=30):
        done = subprocess.run([binary, *map(str, args)], capture_output=True, text=True,
                              timeout=timeout)
        lines = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
        assert done.returncode == 0, (done.returncode, lines, done.stderr)
        return lines

    return run


def _mode_args(mode: dict) -> list:
    args = []
    for key, value in mode.items():
        flag = "--" + key.replace("_", "-")
        if key == "variable_refresh":
            args += [flag, {True: "on", False: "off", None: "unknown"}[value]]
        elif key == "panel":
            args += [] if value is None else [flag, value]
        elif isinstance(value, bool):
            args += [flag, "true" if value else "false"]
        else:
            args += [flag, value]
    return args


@pytest.mark.display
def test_a_schema_1_region_is_refused_with_a_sentence(region_path):
    """A region of the schema before the mode section is refused, both schemas in the sentence."""
    made = shm.Region.create(region_path, _params())
    made._view[8:12] = (1).to_bytes(4, "little")
    with pytest.raises(shm.RegionRefused, match=r"of schema 1, and this rig service reads schema 2: "
                                                r"the display and the rig service are from "
                                                r"different builds"):
        shm.Region.attach(region_path)
    with pytest.raises(shm.RegionRefused, match="schema 1"):
        display.Display(region_path).mode()
    made.close()


@pytest.mark.display
@pytest.mark.parametrize("mode", [REPORTED, shm.PEER_MODE,
                                  {**REPORTED, "variable_refresh": None, "panel": None,
                                   "dithered": True, "bits": 8, "development": True}])
def test_python_and_rust_read_one_mode_section(peer, region_path, mode):
    """The mode Rust writes Python reads, and the reverse (`wlx-peer create`'s mode, `wlx-peer
    mode`), and `display.Display.mode()` is it, with the header's refresh."""
    p = _params(119_880)
    peer("create", "--path", region_path, "--slot-bytes", p.slot_bytes, "--max-items", p.max_items,
         "--ring-len", p.ring_len, "--refresh-mhz", p.refresh_mhz, *_mode_args(mode))
    region = shm.Region.attach(region_path)
    assert region.mode() == {**mode, "refresh_mhz": 119_880}
    region.close()
    client = display.Display(region_path)
    assert client.mode() == display.Mode(**mode, refresh_mhz=119_880)
    assert client.mode().frame_period == pytest.approx(1 / 119.88, rel=1e-12)
    client.close()
    shm.Region.create(region_path, p, mode).close()
    (read,) = peer("mode", "--path", region_path)
    assert read == {**mode, "refresh_mhz": 119_880}


# --- a live headless display (Linux, a Vulkan device) --------------------------------------------


@pytest.mark.display_gpu
def test_a_live_headless_display_reports_its_mode_and_a_rig_file_that_disagrees_is_warned(
        display_binary, region_path):
    """**`wlx-display offscreen --paced 120`, read through `display.Display.mode()`**: its own
    pixels, the paced rate, the 10-bit format, variable refresh off, no present timing, no panel,
    the output table unchecked, not the development window, the GPU it opened. Against the rig file
    (3840 × 2160 at 240 Hz) that is two mismatches, each naming both, and the warnings a display
    without present timing or a checked table gives; against a rig file in its mode, none."""
    command = [str(display_binary("wlx-display")), "offscreen", "--paced", "120", "--path",
               region_path, "--pixels", "64,36", "--slot-bytes", "65536", "--max-items", "8",
               "--seconds", "20"]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        ready, _, _ = select.select([proc.stdout], [], [], 60)
        line = proc.stdout.readline() if ready else ""
        assert line, "wlx-display offscreen --paced did not start"
        start = json.loads(line)
        client = display.Display(region_path)
        mode = client.mode()
        assert mode == display.Mode(
            width_px=64, height_px=36, refresh_mhz=120_000, format="a2b10g10r10", bits=10,
            dithered=False, variable_refresh=False, panel=None, present_timing=False,
            development=False, output_table="unchecked", gpu=start["device"],
            driver=mode.driver)
        assert "Vulkan" in mode.driver
        assert mode.frame_period == 1 / 120
        client.close()

        found = warnlist.of_display(mode, RIG)
        mismatches = [e.detail for e in found if e.code == warnlist.MODE_MISMATCH]
        assert len(mismatches) == 2
        assert "resolution as 64 × 36 px, and the rig file says 3840 × 2160 px" in mismatches[0]
        assert "refresh as 120 Hz, and the rig file says 240 Hz" in mismatches[1]
        assert [e.code for e in found if e.code != warnlist.MODE_MISMATCH] == [
            warnlist.NO_PRESENT_TIMING, warnlist.OUTPUT_TABLE_UNCHECKED,
            warnlist.TIMING_UNVALIDATED]
        assert start["device"] in found[-1].detail
        agreeing = dataclasses.replace(RIG, pixels=(64, 36), refresh_hz=120.0,
                                       task_patch=Patch("bottom-left", 4, 4),
                                       flip_patch=Patch("bottom-right", 4, 4))
        assert not [e for e in warnlist.of_display(mode, agreeing)
                    if e.code == warnlist.MODE_MISMATCH]
    finally:
        proc.kill()
        proc.communicate()
