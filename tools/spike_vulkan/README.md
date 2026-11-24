# SPIKE S — throwaway. A Rust Vulkan core against the exact drawer (engine spec §10.5)

**Not production code.** It exists to answer one question and produce numbers: can a small Rust
program draw what `wl_xcon/exact.py` defines, through Vulkan on an NVIDIA Linux machine, within one
output level, and does the driver give per-frame presentation timing? What survives into the display
process (engine build E) is written again, test-first, behind the interfaces in
`docs/design/architecture.md`. CI does not build anything here.

Run on the PI's desktop wh-dws0 (RTX 4080 SUPER, driver 615.71.09, Fedora 44) on 2026-10-07, from
`~/wl-spike-s/` there; results and the exact commands are in
`docs/measurements/wh-dws0/2026-10-07-vulkan-spike/` (`REPORT.md` for part 1, `TIMING-REPORT.md` for
part 2).

- `offscreen/` — part 1: a Gabor, two light-sensor patches and both eye viewports of the stereoscope,
  drawn off-screen by a WGSL compute shader (201 + 79 code lines), written as raw f32 luminance.
  Build: `CARGO_HOME=… cargo build --release`; run: `target/release/spike scene.txt out.f32 21`.
- `mac/` — `resolve_scene.py` resolves the scene with `screen.resolve` and writes `scene.txt` for the
  GPU; `compare.py` and `sensitivity.py` compare the GPU's panel with `exact.draw`; `count_lines.py`
  counts code lines. Run with this repository on `PYTHONPATH` (and `tests/` for `_rig`).
- `timing/` — part 2: drives the monitor directly (VK_KHR_display, no compositor) and records each
  frame's present-stage times (VK_EXT_present_timing, hand-written FFI checked at compile time against
  Khronos `vk.xml` by `tools/gen_layout_check.py`). Run from a text console as `RUN-ME.txt` says; it
  refuses cleanly while a desktop holds the display.

Crates: `ash` 0.38.0 and `naga` 30.0.1 (MIT OR Apache-2.0), listed in ADR-0004's inventory; since build
E's Task 3 the display process (`display/gpu/`) uses them too (`naga` 30.0.2, at build time).

**What survived into `display/`** (build E, 2026-11-20 to 2026-11-24, each written again test-first, never
copied as a whole; this folder is kept as the spike's record and is still not built by CI):
- **The approach**: `wl_xcon/exact.py`'s model drawn by one WGSL compute shader compiled by `naga` at build
  time, through `ash` (`display/gpu/`, `shaders/draw.wgsl`), and the output taken through `VK_KHR_display`
  with no compositor (`wlx-display direct`).
- **The hand-written present-timing FFI checked against Khronos `vk.xml` at compile time**: `timing/src/ffi.rs`
  became `display/gpu/src/ffi.rs` (`VK_EXT_present_timing` and `VK_KHR_present_id2`), and
  `timing/tools/gen_layout_check.py` became `display/tools/gen_layout_check.py`, carried over, against a pinned
  `display/khronos/vk.xml` (Vulkan-Docs v1.4.365, ADR-0004); the layout checks it generates are the spike's.
- **Its findings**: a desktop that holds the output refuses `direct` (here, `vkCreateSwapchainKHR`), so the
  proof runs with the desktop logged out, the PI at the text console (`display/RUN-ME.txt`); at most two
  images in flight.
- **Its method for match tests**: the GPU's codes against `exact`'s within one level on every channel, and
  references drawn slightly wrong that must fail (`mac/compare.py` and `mac/sensitivity.py` became
  `tests/_display_match.py` and `tests/test_display_match.py`'s sensitivity tests).
- **Not carried over**: `mac/resolve_scene.py`'s text scene (the rig service now hands the display a msgpack
  layout and per-frame live numbers through shared memory, ADR-0013), the raw f32 output (the display writes
  output codes), and `mac/count_lines.py`.
