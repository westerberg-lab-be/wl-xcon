"""The display on its output (build E's Task 8): the hand-written Vulkan FFI held to the pinned Khronos
`vk.xml`, and `wlx-display list`, `direct`'s refusal of a held output and `direct --dry-run` on the GPU.

- **The FFI** (everywhere): `display/gpu/src/ffi.rs` writes by hand what `ash` 0.38 lacks
  (`VK_EXT_present_timing`, `VK_KHR_present_id2`). `display/gpu/src/layout_check.rs`, generated from
  `display/khronos/vk.xml` by `display/tools/gen_layout_check.py`, holds every struct's layout, every
  value and every command's signature to `vk.xml` at compile time. These tests hold the committed check to
  what the pinned file gives, the pinned file to the sha256 ADR-0004 records, and `ffi.rs` to naming
  nothing the check does not check, read with the generator's own parse of the Rust (never a regex).
- **On the GPU** (`display_gpu`, wh-dws0 under `WLX_REQUIRE_DISPLAY=1`, the PI's desktop running, nothing
  shown on it): `list` names the outputs, their modes and what a surface on them offers without taking
  any; `direct`, while the desktop or the login screen holds the output, is refused with its sentence and
  leaves no region; `direct --dry-run` draws one frame in the output's format, as `offscreen` does, code
  for code; and Step 5's test peer (`tools/display_first_light.py`) streams on `offscreen --paced` and
  reads every report.

**The held-output test runs `direct` only after `loginctl` says a graphical session is the active one
on seat0** (the desktop or the login screen, which hold the output): otherwise it fails without running,
so it never takes a free output and shows nothing on the PI's screen. "Driver timestamps, not light":
nothing here measures timing.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import uuid
from pathlib import Path

import numpy as np
import pytest

import _display_match as match
from _rig import DIRECT, RIG
from wl_xcon import display, look, screen, shm, viewport
from wl_xcon.geometry import Patch
from wl_xcon.photometry import SRGB, Gray, Michelson
from wl_xcon.task import Stimulus, Trial

ROOT = Path(__file__).resolve().parents[1]
VK_XML = ROOT / "display" / "khronos" / "vk.xml"
FFI = ROOT / "display" / "gpu" / "src" / "ffi.rs"
LAYOUT_CHECK = ROOT / "display" / "gpu" / "src" / "layout_check.rs"
GENERATOR = ROOT / "display" / "tools" / "gen_layout_check.py"
ADR_0004 = ROOT / "docs" / "design" / "decisions" / "ADR-0004-license.md"
#: The Khronos tag the pinned `vk.xml` is from (Vulkan-Docs, `xml/vk.xml`).
VK_XML_TAG = "v1.4.365"
#: `list`'s output on wh-dws0, committed with its command (`README.md` beside it).
LIST_JSON = ROOT / "docs" / "measurements" / "wh-dws0" / "2026-11-22-display-list" / "list.json"
#: The host the GPU's tests run on, and its desktop monitor's output there.
HOST, PANEL = "wh-dws0", "Samsung Odyssey G8"
BINARY = ROOT / "display" / "target" / "release" / "wlx-display"
#: How long a `wlx-display` run here may take: `list` and the dry run are quick; a software device
#: is not used for them.
RUN_TIMEOUT_S = 120

gpu = pytest.mark.display_gpu


def _generator():
    """`display/tools/gen_layout_check.py`, loaded by path (it is a build tool, not part of the
    package), its bytecode never written beside it."""
    spec = importlib.util.spec_from_file_location("_gen_layout_check", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# The FFI and its check: everywhere
# ---------------------------------------------------------------------------


def test_layout_check_is_what_the_pinned_vk_xml_gives():
    """The committed `layout_check.rs` is exactly what the generator makes of the pinned `vk.xml`;
    that file's sha256 is the one ADR-0004's line for it records, with its tag and its license; and a
    `vk.xml` with one value changed gives another file, so the comparison can fail."""
    gen = _generator()
    raw = VK_XML.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    text, stypes = gen.generate(raw)
    assert LAYOUT_CHECK.read_text(encoding="utf-8") == text, (
        "display/gpu/src/layout_check.rs is not what display/khronos/vk.xml gives: run "
        "python3 display/tools/gen_layout_check.py display/khronos/vk.xml display/gpu/src/ffi.rs "
        "display/gpu/src/layout_check.rs")
    assert digest in text.splitlines()[1], "the generated file names the vk.xml it came from"
    assert len(stypes) == len(gen.STRUCTS) - 1, "every listed struct but the stage time has an sType"
    lines = [line for line in ADR_0004.read_text(encoding="utf-8").splitlines()
             if "display/khronos/vk.xml" in line]
    assert len(lines) == 1, "ADR-0004 has one inventory line for the pinned vk.xml"
    assert digest in lines[0] and VK_XML_TAG in lines[0], lines[0]
    assert b"SPDX-License-Identifier: Apache-2.0 OR MIT" in raw[:2000]
    assert "Apache-2.0 OR MIT" in lines[0]
    # One value moved: the stage FIRST_PIXEL_OUT's bit.
    wrong = raw.replace(b'bitpos="2" name="VK_PRESENT_STAGE_IMAGE_FIRST_PIXEL_OUT_BIT_EXT"',
                        b'bitpos="3" name="VK_PRESENT_STAGE_IMAGE_FIRST_PIXEL_OUT_BIT_EXT"')
    assert wrong != raw
    assert gen.generate(wrong)[0] != text


def test_the_ffi_names_only_what_the_layout_check_checks():
    """Every `#[repr(C)]` struct, constant and command pointer `ffi.rs` declares is in the
    generator's lists, and every listed one is declared (read with the generator's `rust_items`); the
    parse itself sees through comments and strings, finds what a line-based reading would miss, and
    refuses what it cannot read."""
    gen = _generator()
    source = FFI.read_text(encoding="utf-8")
    items = gen.rust_items(source)
    _, stypes = gen.generate(VK_XML.read_bytes())
    assert gen.unchecked(items, stypes) == []
    assert sorted(items["structs"]) == sorted(s[2:] for s in gen.STRUCTS)
    assert set(gen.CONSTANTS) <= set(items["consts"])
    assert {gen.stype_constant(v) for v in stypes} <= set(items["consts"])
    assert set(gen.EXTENSIONS) <= set(items["consts"])
    assert sorted(items["types"]) == sorted(gen.pfn(c) for c in gen.COMMANDS)
    assert items["command_names"] == gen.COMMANDS

    # An unlisted struct, constant or command pointer added is named.
    added = source + (
        '\n#[derive(Clone, Copy)]\n#[repr(C)]\npub struct PresentWaitExtra { pub s_type: u32 }\n'
        'pub const SOMETHING_NEW: u32 = 7;\n'
        'pub type PfnVkSomethingElse = unsafe extern "system" fn() -> u32;\n')
    said = gen.unchecked(gen.rust_items(added), stypes)
    assert len(said) == 3, said
    assert "PresentWaitExtra" in said[0] and "SOMETHING_NEW" in said[1] and "PfnVkSomethingElse" in said[2]
    # A command name dropped from COMMAND_NAMES is named.
    first = gen.COMMANDS[0]
    assert any("COMMAND_NAMES" in s for s in gen.unchecked(
        gen.rust_items(source.replace(f'c"{first}"', 'c"vkNothing"', 1)), stypes))

    # The parse: what a comment or a string holds is not an item; a struct after them is.
    tricky = (
        '// #[repr(C)] pub struct InAComment {}\n'
        '/* nested /* #[repr(C)] pub struct InABlock {} */ still a comment */\n'
        'pub const TEXT: &str = "#[repr(C)] pub struct InAString {}";\n'
        'pub const RAW: &str = r#"pub const InRaw: u32 = 1; " still"#;\n'
        "pub const CH: char = '}';\n"
        "#[repr(C)]\n#[derive(Debug)]\npub struct Real<'a> { pub p: &'a u8 }\n"
        "#[derive(Debug)]\npub struct NotC { pub x: u32 }\n"
        'impl Real<\'_> { pub const INSIDE: u32 = 1; }\n'
        'pub unsafe extern "C" fn helper() {}\n')
    got = gen.rust_items(tricky)
    assert got["structs"] == ["Real"]
    assert got["other_structs"] == ["NotC"]
    assert got["consts"] == ["TEXT", "RAW", "CH"], "nothing inside an impl, a string or a comment"
    assert got["fns"] == ["helper"]
    for unreadable in ("pub struct Open {", "pub union U { a: u32 }", '"never closed'):
        with pytest.raises(gen.RustSyntax):
            gen.rust_items(unreadable)


# ---------------------------------------------------------------------------
# On the GPU: wh-dws0, nothing shown
# ---------------------------------------------------------------------------


def _run(*args, timeout=RUN_TIMEOUT_S) -> subprocess.CompletedProcess:
    if not BINARY.is_file():
        pytest.fail(f"{BINARY} is not built: run cargo build --release in display/")
    return subprocess.run([str(BINARY), *map(str, args)], capture_output=True, text=True,
                          timeout=timeout)


def _outputs(listed: dict) -> list[tuple[dict, dict]]:
    return [(g, o) for g in listed["gpus"] for o in g["outputs"]]


def _panel(listed: dict) -> tuple[dict, dict]:
    found = [(g, o) for g, o in _outputs(listed) if PANEL in o["name"]]
    assert len(found) == 1, [o["name"] for _, o in _outputs(listed)]
    return found[0]


@gpu
def test_list_reports_outputs_modes_and_formats():
    """`list --json` takes nothing and names every output with its modes (refresh in millihertz) and
    what a surface on it offers: its formats, the one chosen, the present stages, present timing and the
    vblank counter. On wh-dws0: the G8 at 3840 x 2160 with a 120 Hz mode, 10-bit chosen and presented by
    a plain copy, present timing with a first pixel out, as the committed `list.json` says."""
    done = _run("list", "--json")
    assert done.returncode == 0, done.stderr
    listed = json.loads(done.stdout)
    assert listed["taken"] is False
    assert listed["instance_extensions"]["VK_KHR_display"] is True
    for g in listed["gpus"]:
        assert {"VK_EXT_present_timing", "VK_EXT_display_control"} <= set(g["extensions"]), g["name"]
        for o in g["outputs"]:
            assert o["modes"], o["name"]
            for m in o["modes"]:
                assert all(isinstance(m[k], int) and m[k] > 0 for k in ("width", "height", "refresh_mhz"))
            assert o["surface"]["formats"], o["name"]
            assert o["surface"]["chosen_format"] in {f["format"] for f in o["surface"]["formats"]}
    if socket.gethostname().split(".")[0] != HOST:
        return
    g, o = _panel(listed)
    assert g["type"] == "discrete GPU"
    assert o["physical_px"] == [3840, 2160]
    modes = {(m["width"], m["height"], m["refresh_mhz"]) for m in o["modes"]}
    assert (3840, 2160, 120000) in modes
    s = o["surface"]
    assert {"A2B10G10R10_UNORM_PACK32", "B8G8R8A8_UNORM"} <= {f["format"] for f in s["formats"]}
    assert (s["chosen_format"], s["drawer_format"], s["transfer"]) == (
        "A2B10G10R10_UNORM_PACK32", "a2b10g10r10", "copy")
    assert s["present_timing_supported"] and "IMAGE_FIRST_PIXEL_OUT" in s["present_stages"]
    assert s["vblank_counter"] and "FIFO" in s["present_modes"]
    # The committed measurement is what the host says now.
    committed = json.loads(LIST_JSON.read_text(encoding="utf-8"))
    cg, co = _panel(committed)
    assert (co["name"], co["physical_px"], co["modes"]) == (o["name"], o["physical_px"], o["modes"])
    assert co["surface"]["formats"] == s["formats"]
    assert (cg["name"], cg["features"]) == (g["name"], g["features"])


def _seat0_held() -> str:
    """**The graphical session active on seat0**, as `loginctl` says (`id type class service`): the
    desktop or the login screen, which hold the output. Fails the test, before anything is run, where
    seat0 has no active graphical session: then the output may be free, and `direct` would take it."""
    def show(*args) -> dict:
        done = subprocess.run(["loginctl", "show-" + args[0], *args[1:]], capture_output=True,
                              text=True, timeout=10)
        if done.returncode != 0:
            pytest.fail(f"loginctl show-{args[0]} failed ({done.stderr.strip()}): direct not run")
        return dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)

    active = show("seat", "seat0", "-p", "ActiveSession").get("ActiveSession", "")
    if not active:
        pytest.fail("seat0 has no active session, so its output may be free: direct not run")
    s = show("session", active, "-p", "Type", "-p", "Class", "-p", "State", "-p", "Service")
    if s.get("Type") not in ("wayland", "x11") or s.get("State") != "active" or s.get("Class") not in (
            "user", "greeter"):
        pytest.fail(f"seat0's active session {active} is {s}, not a graphical desktop or login screen "
                    f"holding the output: direct not run")
    return f"{active} {s['Type']} {s['Class']} {s.get('Service', '')}"


@gpu
def test_direct_refuses_cleanly_when_the_output_is_held():
    """While the desktop or the login screen holds the output, `direct` is refused with "cannot take
    the display: ...", exits non-zero, and leaves no region (nor the temporary one beside it)."""
    held_by = _seat0_held()
    base = Path("/dev/shm")
    path = base / f"wlx-display-held-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    try:
        done = _run("direct", "--seconds", "1", "--path", path, timeout=60)
        assert done.returncode == 2, (held_by, done.returncode, done.stdout, done.stderr)
        assert "wlx-display: cannot take the display: " in done.stderr, (held_by, done.stderr)
        assert done.stdout.strip() == "", "no run's first line: nothing was started"
        assert not list(base.glob(path.name + "*")), "no region left behind"
    finally:
        for leftover in base.glob(path.name + "*"):
            leftover.unlink(missing_ok=True)


PIXELS = (384, 216)
PATCH_PX = 6
FRAME_PERIOD = 1 / 120


def _dry_scene(frame: int) -> bytes:
    """A ring, a Gaussian grating drifting and a flat over the gray, with both patches: a frame of
    many codes."""
    setup = display.Setup(viewports=viewport.viewports(RIG, DIRECT, pixels=PIXELS), calibration=SRGB,
                          task_patch=Patch("bottom-left", PATCH_PX, PATCH_PX),
                          flip_patch=Patch("bottom-right", PATCH_PX, PATCH_PX), pixels=PIXELS)
    grating = look.SineGrating(sf=1.5, phase=30.0, tf=4.0, contrast=Michelson(0.6), mean=Gray(40.0))
    stimuli = [
        Stimulus("ring", at=(3.0, 1.0), looks=look.Look(shape=look.Ring(inner=1.0, outer=3.0),
                                                        fill=look.Flat(color=Gray(70.0)))),
        Stimulus("grating", at=(-6.0, -2.0), looks=look.Look(
            shape=look.Circle(size=4.0), fill=grating,
            edge=look.GaussianEdge(sigma=0.8, applies="contrast"), orientation=37.0)),
        Stimulus("flat", at=(10.0, 4.0), looks=look.Look(shape=look.Rect(width=3.0, height=2.0),
                                                         fill=look.Flat(color=Gray(5.0)))),
    ]
    shown = screen.resolve({s.name: s for s in stimuli}, {}, Trial(start="s", states=[],
                           background=Gray(20.0)), DIRECT, frame_period=FRAME_PERIOD, frame=frame,
                           calibration=SRGB)
    return display.offscreen_input(setup, shown, frame, FRAME_PERIOD)


@gpu
def test_direct_and_offscreen_draw_the_same_codes(tmp_path):
    """`direct --dry-run` draws one frame, copies it into an image of the format the output presents
    in (the copy direct records for each refresh), reads it back and writes it as `offscreen` does,
    taking nothing: its codes are `offscreen`'s in that format, code for code, at two frames of a
    drifting grating and two refreshes of the patches."""
    for frame, refresh in ((0, 0), (7, 3)):
        source, out = tmp_path / f"in-{frame}.msgpack", tmp_path / f"dry-{frame}.u16"
        data = _dry_scene(frame)
        source.write_bytes(data)
        done = _run("direct", "--dry-run", "--input", source, "--out", out, "--refresh", refresh)
        assert done.returncode == 0, done.stderr
        dry = json.loads(done.stdout.strip().splitlines()[-1])
        assert dry["taken"] is False and dry["pixels"] == list(PIXELS)
        assert dry["frame"] == frame and dry["refresh"] == refresh
        codes = np.frombuffer(out.read_bytes(), dtype="<u2").reshape(PIXELS[1], PIXELS[0], 3)
        offscreen, info = match.offscreen(data, refresh=refresh, extra=("--format", dry["drawer"]))
        assert info["bits"] == dry["bits"]
        assert codes.tobytes() == offscreen.tobytes(), (
            f"frame {frame}: {int((codes != offscreen).any(axis=2).sum())} pixels differ")
        assert len(np.unique(codes.reshape(-1, 3), axis=0)) > 10, "a scene, not a flat image"
        if socket.gethostname().split(".")[0] == HOST:
            assert (dry["format"], dry["drawer"], dry["transfer"], dry["bits"]) == (
                "A2B10G10R10_UNORM_PACK32", "a2b10g10r10", "copy", 10), dry
            assert PANEL in dry["output"] and dry["mode"] == [3840, 2160, 120000], dry


@gpu
def test_the_first_light_peer_streams_and_reads_every_report(tmp_path):
    """`tools/display_first_light.py`, Step 5's test peer, on `offscreen --paced` at 120 Hz for longer
    than the report ring holds (4 s): it attaches, streams a frame at each tick, copies every report as
    it goes (none lost), finds every frame it wrote in time shown at the next refresh, and leaves the
    first pixel out unknown where the display had no present timing (all of them, headless)."""
    path = Path("/dev/shm") / f"wlx-display-first-light-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    display_proc = subprocess.Popen(
        [str(BINARY), "offscreen", "--paced", "120", "--path", str(path), "--pixels", "64,36",
         "--seconds", "7.5"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        out = tmp_path / "first-light"
        done = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "display_first_light.py"), "--out", str(out), "--path",
             str(path), "--seconds", "5", "--patch-px", "4", "--wait-s", "30"],
            capture_output=True, text=True, timeout=120, cwd=ROOT)
        assert done.returncode == 0, done.stderr
        summary = json.loads(done.stdout.strip().splitlines()[-1])
        assert summary == json.loads((out / "summary.json").read_text())
        assert summary["refresh_mhz"] == 120000 and summary["mode"]["width_px"] == 64
        assert summary["ticks_answered"] >= 550, summary
        assert summary["reports_lost"] == 0 and summary["reports_read"] > 480, "more than one ring, all read"
        assert summary["written_in_time"] >= 0.95 * summary["ticks_answered"], summary
        assert summary["on_time_unanswered"] == 0 and summary["on_time_not_shown_next_count"] == 0, summary
        assert summary["refresh_after_tick"] == {"1": summary["reports_read"]}, "each report names the next refresh"
        assert summary["first_pixels_known"] == 0 and summary["no_timing"] == summary["reports_read"]
        assert summary["first_pixel_gap_ns"]["n"] == 0
        assert summary["idle"] >= 1, "the frame block written idle at the end"
        with open(out / "reports.csv") as f:
            rows = list(csv.reader(f))
        assert rows[0] == list(shm.ReportBuffer.COLUMNS) and len(rows) == summary["reports_read"] + 1
        assert {row[4] for row in rows[1:]} == {""}, "an unknown first pixel is written blank, never 0"
        ticks = [int(row[1]) for row in rows[1:]]
        assert ticks == sorted(ticks) and len(set(ticks)) == len(ticks), "each report once, in order"
        with open(out / "peer.csv") as f:
            assert sum(1 for _ in f) == summary["ticks_answered"] + 1
    finally:
        display_proc.kill()
        display_proc.communicate()
        for leftover in Path("/dev/shm").glob(path.name + "*"):
            leftover.unlink(missing_ok=True)
