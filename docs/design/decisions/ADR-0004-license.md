# ADR-0004: License for eventual public release

- Status: **Accepted 2026-09-05** — Apache-2.0. Superseded the 2026-08-30 lean toward GPL-3.
- Date: 2026-08-30, decided 2026-09-05

## Context
- PsychoPy is GPL-3: a distributed work importing it must be GPL-compatible; the
  distribution as a whole is effectively GPL-3.
- OpenIris (AGPL-3) and OpenIrisDPI (GPL-3) run as separate processes spoken to over
  a network protocol — no license constraint on our code.
- SpikeGLX SDK: Janelia BSD-3-Clause-style (permissive; redistribution permitted).
- pyzmq (BSD), msgpack (Apache-2.0), NumPy (BSD): permissive.

## Options
(a) GPL-3 for the whole repo — simplest, honest given the PsychoPy import; common in
this niche (pyControl, REC-GUI, Syntalos are GPL). (b) MIT core + isolated GPL
display package — cleaner reuse story, real maintenance cost. (c) Defer engine
coupling via the DisplayAdapter seam and decide at release.

## Current lean (superseded)
(a), unless a concrete reuse scenario needs permissive licensing. Revisit at M7.

## Decision: Apache-2.0

**The lean's own escape clause fired.** It said GPL-3 "unless a concrete reuse
scenario needs permissive licensing", and there is one: **ADR-0007 plans to move
`tasks/` and the event allocation into `wl-exptasks`.** Apache-2.0 code can be taken into
a GPL-3 work but not the reverse, so a GPL-3 core would make that move illegal and
wall this repo off from a stack that is otherwise uniformly Apache-2.0 — `wl-preproc`,
`wl-sync`, `wl-works`, `wl-orchestrator`, `wl-stack`.

**And the premise was false.** The whole case for (a) was "honest given the PsychoPy
import". *There is no PsychoPy import*, and there never has been: not in
`pyproject.toml`, not in the tree, not in 73 commits of history. ADR-0002 is deferred
to V1 and `tools/spike_display.py` exists to ask whether a thin stack can replace
PsychoPy entirely — glfw (zlib) and moderngl (MIT), both permissive. The copyleft
obligation this ADR was reasoning about is not one this project has incurred.

The other constraints in Context are unchanged and none of them forces copyleft:
OpenIris (AGPL-3) and OpenIrisDPI (GPL-3) are separate processes spoken to over UDP,
and every runtime dependency is permissive.

**Apache-2.0 over MIT** for the explicit patent grant, and because it is what the rest
of the family already uses; `wl-sync` is public under it already.

**If ADR-0002 ever chooses PsychoPy** (it is a V1-only comparison tool outside wl-xcon's install since 2026-12-20, ADR-0002 "Amended 2026-12-20", so it is not in the inventory below), the adapter that imports it goes in a *separate*
package under GPL-3, behind the `DisplayAdapter` seam that already exists for this
purpose. That is option (b), taken then rather than now, and the seam is what keeps it
cheap. **The core does not become GPL because a display backend did.**

## Consequences
`LICENSE` is Apache-2.0, matching `wl-preproc` byte for byte. The repository is public
as of 2026-09-05. Dependency additions still require a license entry in the inventory
below (CLAUDE.md policy), and an added dependency under a copyleft license is now a
decision that reopens this ADR rather than a routine addition.

**Amended 2026-09-26: OFL fonts may ship as assets** (PI). The browser console (P4d-2b)
bundles IBM Plex Sans, Plex Sans Condensed, Plex Mono and Newsreader, so the page keeps the
wl-works look without reaching the internet. All four are SIL OFL-1.1, verified against
their primary sources on 2026-09-26. OFL-1.1 is copyleft on the font files themselves
(condition 5), which is why this ADR was reopened. It is not copyleft on software that
bundles them (condition 2), so the code stays Apache-2.0. The rule:
- a font under OFL-1.1 may ship **unmodified** as a served asset;
- each font family's `OFL.txt` ships beside its files;
- each font gets a row in the inventory below;
- a modified font, or any other copyleft asset or dependency, still reopens this ADR.

**Amended 2026-10-10: the CIE's two tables ADR-0012 names may ship unmodified as data** (PI,
engine A2's Q3, 2026-10-08; ADR-0012). Engine build A2 bundles the CIE's 10° cone fundamentals
and its 10° XYZ_F functions, which the CIE licenses CC BY-SA 4.0 (each data set's metadata,
verified 2026-10-09). CC BY-SA is share-alike on the tables and on any table adapted from them;
whether it reaches the code that reads them, which stays Apache-2.0, is a legal reading
(UNVERIFIED; ADR-0012). For these two files:
- each ships **unmodified** as package data, its source's metadata beside it, with a `NOTICE.md`
  giving the attribution;
- each has a row in the inventory below;
- nothing derived from them is written to disk or committed.

Any other CC BY-SA table, a modified one, or any other copyleft asset or dependency, still
reopens this ADR.

**Amended 2026-11-07: the CIE's 2006 2° cone fundamentals** (the pop-out search plan, Task 2;
ADR-0012, amended the same day). `wl_xcon/cie/CIE_lms_cf_2deg.csv`, with its metadata, is the CIE's
own data set, unmodified, CC BY-SA 4.0 as its metadata states (verified 2026-11-07), admitted under
the rule above as the 10° files are, for a color set's macaque luminance; its row is below. It
replaced, before the build merged, a table exported from colour-science whose own license could not
be verified (the PI, 2026-11-07: "Swap before merge").

**The copyright holder is Jacob A. Westerberg**, decided 2026-09-05 and applied
across the family in the same pass: `wl-expcontroller`, `wl-preproc`, `wl-sync`,
`wl-stack`, `wl-expviz`, `wl-shook`, `wl-style`, `wl-orchestrator`. Every one shipped
the Apache-2.0 appendix with its placeholder unfilled, so none of them asserted an
owner at all. The year is 2026, which is the first commit year in all ten repositories
that carry a licence.

Two are deliberately not done and are not oversights. **`wl-works`** is owned by
another worker including its remote, so its licence line is theirs to fill.
**`wl-trajectortree`** had eighteen modified files in its working tree; a licence
change does not belong in the middle of someone's uncommitted work.

## Dependency inventory

Maintained per CLAUDE.md's dependency policy: a new dependency needs a one-line
justification and a license entry here.

| Dependency | License | Why |
|---|---|---|
| `pydantic` >= 2 | MIT | Bounded configuration and session-snapshot validation |
| `numpy` >= 1.24 | BSD-3-Clause | Least squares for the gaze calibration fit, and the SVD behind its conditioning gate. The gate is `wl-preproc`'s and is computed with numpy on their side; agreeing with their numerics on a refusal threshold is worth more than saving the dependency. Applying a fitted map in the trial loop is plain float arithmetic (`calibration.Mapping.degrees_of`). *Amended 2026-10-10 (engine build A2):* no longer fitting only -- the exact drawer (`exact` and its `viewport`, engine build A1) computes with it, and so does `cones`, which `photometry` imports as it builds `SRGB` at module load, so `check`, `taskd` and the CLI import numpy too |
| `blake3` >= 1.0, < 2 | CC0-1.0 OR Apache-2.0 (the installed package's own `METADATA`, `License-Expression`, 1.0.12, with its `licenses/LICENSE` beside it, read 2026-12-13); taken under Apache-2.0, permissive | The checksum of each record file in `xcon/DONE` (XC-356), which wl-xpreproc's verifier computes again with the same package at the same pin (its `pyproject.toml`, read at `2bf19f91`); Python's `hashlib` has no BLAKE3. Imported only as a `DONE` is written (`wl_xcon/handoff.py`), so a rig without it still runs sessions and says so |
| `pytest` >= 8 (dev) | MIT | Test runner |
| `coverage` >= 7.10 (dev) | Apache-2.0 (pypi.org/pypi/coverage/json `.info.license`, 7.17.4, read 2026-11-21; `.info.license_expression` is null there, and the wheel's `METADATA` reads `License: Apache-2.0`) | Per-test line contexts, so a mutant runs the tests that reach it first (`tools/mutate.py --build-map`). Never installed on a rig. No pytest-cov: our progress plugin switches the contexts. It relies on one coverage internal: a child gets the parent's config already filled in through `COVERAGE_PROCESS_CONFIG`, so `tools/suite_progress/wlx_suite_progress.py` swaps that for `COVERAGE_PROCESS_START` (coverage 7.17.4's `patch.py:118` and `control.py:1490-1497`, read 2026-11-21), and `tests/test_mutate.py`'s `test_a_map_records_a_test_whose_child_process_reaches_the_function` fails if an upgrade changes it |
| `pyyaml` >= 6 (contract extra) | MIT | Only so `wl-preproc`'s own `eye/xcon.py` (`eye/expcontroller.py` until 2026-09-28) can be imported by the contract tests, which read YAML. Never installed on a rig, and deliberately not `pip install -e ./wl-preproc`, which would pull DataJoint, Kilosort and SpikeInterface |
| `pandas` >= 2 (contract extra) | BSD-3-Clause (pypi.org/pypi/pandas/json `.info.license_expression`, 3.1.2, read 2026-12-23) | Only so wl-xpreproc's own watcher (`ingest/watcher.py`) can be imported by the tests that hand it a session: since its `63be3133` it imports the eye readers, `eye/ohdpi.py` among them, which import pandas. The bound is theirs. Never installed on a rig |
| `wl-sync` (CI only, at wl-preproc's own pin) | Apache-2.0 (`LICENSE` at the root of the wl-sync repository, read 2026-11-06) | Installed in CI only, never by our `pyproject.toml` and never on a rig, and only because `wl-preproc`'s readers (`contracts`, `events`) import `wl_sync` at module level (since 2026-08) and our tests import such a reader (since engine build C3's `tests/test_c3_path.py` and `tests/test_change_log.py`). The workflow (`.github/workflows/ci.yml`, the step after each wl-preproc checkout) reads the commit pin from wl-preproc's own `pyproject.toml` at run time and fails if there is none, so our CI never tests against a wl-sync that wl-preproc does not. Same reason and same limit as `pyyaml` above: not `pip install -e ./wl-preproc` |
| `pyzmq` >= 26.4 (console extra) | BSD-3-Clause (pypi.org/pypi/pyzmq/json `.info.license_expression`, verified 2026-09-19) | ADR-0003's control/telemetry transport (ZeroMQ PUB/SUB + REQ/REP), accepted 2026-08-31. Extra, not core: a terminal-only rig needs neither this nor msgpack. **Floor raised from 26 to 26.4 on 2026-09-27** (P4d-2b b2a): the mark signal is read with `Socket.recv_into`, added in 26.4 (pyzmq 27.2.0's `zmq/backend/cython/_zmq.py`, `.. versionadded:: 26.4`, read 2026-09-27). Same package, same license; no new dependency. **CURVE, from 2026-12-06** (wl-xonline's Task 2, the PI's "Require a key"): the trial stream (`wl_xcon/trialstream.py`) is readable only with its key, a CURVE keypair, so it uses the libsodium pyzmq's wheels have bundled since 22.0 (pyzmq's changelog, read 2026-12-06), ISC (libsodium's own `LICENSE`, read 2026-12-06), permissive. Same package; no new dependency |
| `msgpack` >= 1 (console extra) | Apache-2.0 (pypi.org/pypi/msgpack/json `.info.license_expression`, verified 2026-09-19) | ADR-0003's wire format for control/telemetry messages, accepted 2026-08-31. Same extra as pyzmq; the two ship together |
| IBM Plex Sans (font, bundled unmodified as woff2 in `wl_xcon/fonts/ibm-plex-sans/`) | OFL-1.1, Reserved Font Name "Plex" (`LICENSE.txt` at the root of github.com/IBM/plex and in the release zip, byte-identical, verified 2026-09-26) | The console page's body text in the wl-works typography, served by `wlx serve` so the page never reaches the internet (P4d-2b spec §4.2, PI 2026-09-26). From the `@ibm/plex-sans@1.1.0` release, 400, 500 and 600; never subset or converted, which would make a Modified Version that could not be called Plex |
| IBM Plex Sans Condensed (font, bundled unmodified as woff2 in `wl_xcon/fonts/ibm-plex-sans-condensed/`) | OFL-1.1, Reserved Font Name "Plex" (as IBM Plex Sans, verified 2026-09-26) | The console page's labels and headings. From the `@ibm/plex-sans-condensed@2.0.0` release, 400, 600 and 700; never subset or converted |
| IBM Plex Mono (font, bundled unmodified as woff2 in `wl_xcon/fonts/ibm-plex-mono/`) | OFL-1.1, Reserved Font Name "Plex" (as IBM Plex Sans, verified 2026-09-26) | The console page's numbers and paths. From the `@ibm/plex-mono@2.5.0` release, 400, 500 and 600; never subset or converted |
| Newsreader (font, bundled unmodified as woff2 in `wl_xcon/fonts/newsreader/`) | OFL-1.1 (`OFL.txt` at productiontype/Newsreader `cfcb4f7`, byte-identical to google/fonts `ofl/newsreader/OFL.txt`, verified 2026-09-26) | The wl.works logo's face on the console page: 700 upright and italic, from the 72pt optical-size cut, the size the logo's text is set at |
| CIE 2006 LMS cone fundamentals, 10° (data, bundled unmodified as `wl_xcon/cie/CIE_lms_cf_10deg.csv` with its metadata JSON) | CC BY-SA 4.0 (the data set's metadata `rightsList`, DOI 10.25039/CIE.DS.nxsqeri8, verified 2026-10-09) | The lab observer every cone color converts through (engine build A2; PI, A2 Q3; ADR-0012). Never modified; read only when its sha256 is the CIE's |
| CIE cone-fundamental-based tristimulus values XYZ_F,10 (data, `wl_xcon/cie/CIE_cfb_stv_10deg.csv` with its metadata JSON) | CC BY-SA 4.0 (its metadata, DOI 10.25039/CIE.DS.dm6qiig7, verified 2026-10-09) | What a test holds the CIE's LMS-to-XYZ_F,10 matrix to (A2 Q2); never read at runtime |
| CIE 2006 LMS cone fundamentals, 2° (data, bundled unmodified as `wl_xcon/cie/CIE_lms_cf_2deg.csv` with its metadata JSON) | CC BY-SA 4.0 (the data set's metadata `rightsList`, DOI 10.25039/CIE.DS.tijidesg, verified 2026-11-07) | Macaque luminance, L + M at L:M 1, for color sets (the pop-out search plan, Task 2; COL-37; ADR-0012, amended 2026-11-07): Stockman and Sharpe's 2° fundamentals, the ones wl-style's isohue set was computed with. Never modified; read only when its sha256 is the CIE's |
| `pyjwt[crypto]` >= 2.10.1 (signin extra) | MIT (pypi.org/pypi/pyjwt/json `.info.license_expression`, 2.15.1, verified 2026-10-02) | Verifies a wl.works access token offline on the rig: RS256 against wl.works' published keys, audience, issuer and expiry (P4d-2b b2b spec §5). 2.10.1 is the floor because 2.10.0 compared a string issuer as a substring (read from its wheel, 2026-10-02) |
| `cryptography` (via `pyjwt[crypto]`) | Apache-2.0 OR BSD-3-Clause (pypi.org/pypi/cryptography/json `.info.license_expression`, 50.0.2, verified 2026-10-02) | PyJWT's RSA backend; also generates the tests' throwaway keys and certificates |
| `playwright` >= 1.63 (browser extra, tests only) | Apache-2.0 (pypi.org/pypi/playwright/json `.info.license_expression`, 1.63.0, verified 2026-10-02) | Drives the console page's script in headless Chromium (b2b spec §8, XC-186). Never installed on a rig |
| `ash` 0.38.0+1.3.281 (Rust crate; `display/`, build E: `wlx_gpu` and through it `wlx-display`, the display process on a rig; also `tools/spike_vulkan/`) | MIT OR Apache-2.0 (the crate's own `Cargo.toml` in the cargo registry, 0.38.0+1.3.281, with `LICENSE-MIT` and `LICENSE-APACHE` beside it, verified 2026-11-21; first read for spike S, 2026-10-07) | The display process's Vulkan bindings (design §5.4, §8: "ash lacks present-timing bindings; the spike's hand-written, `vk.xml`-checked FFI is the precedent"): the device, the drawer's compute pipeline, its 10-bit image and the readback. The ash-rs project's thin, generated bindings, the spike's (it matched `exact.draw`), loading the system's Vulkan loader at run time. It brings `libloading` 0.8.9 (ISC) and through it `cfg-if` 1.0.5 (MIT OR Apache-2.0), each read from its own `Cargo.toml` in the cargo registry with its license file beside it, 2026-11-21 (`windows-link` 0.2.1, MIT OR Apache-2.0, is Windows-only and never built here); none is copyleft (`cargo tree -e normal,build -p wlx_gpu`, macOS and Linux x86-64, 2026-11-21). *Amended 2026-11-24 (build E, Task 8):* `wlx-display` now names it directly as well (`direct`'s device features and swapchain), the same version, so nothing new is built |
| `naga` 30.0.2 (Rust crate, `wgsl-in`, `spv-out`; `display/`, build E: a **build dependency** of `wlx_gpu`, so it runs when the display is built and is no part of the program on a rig; 30.0.1 in `tools/spike_vulkan/offscreen/`) | MIT OR Apache-2.0 (the crate's own `Cargo.toml` in the cargo registry, 30.0.2, with `LICENSE.MIT` and `LICENSE.APACHE` beside it, verified 2026-11-21; 30.0.1 for spike S, 2026-10-07) | Compiles the drawer's WGSL (`display/gpu/shaders/draw.wgsl`) to SPIR-V in `build.rs`, and refuses a shader that does not validate, so a shader error fails the build rather than the session. The wgpu project's shader translator, the spike's. Its build brings, each read from its own `Cargo.toml` in the cargo registry 2026-11-21 (`cargo metadata`, `cargo tree -e normal,build -p wlx_gpu`): `naga-types`, `arrayvec`, `bitflags`, `half`, `hashbrown`, `indexmap`, `log`, `num-traits`, `once_cell`, `thiserror` and `thiserror-impl` 2.0.21, `unicode-width`, `syn` 2.0.119 and 3.0.10, `proc-macro2`, `quote` (each MIT OR Apache-2.0), `bit-set`, `bit-vec`, `equivalent`, `autocfg` (Apache-2.0 OR MIT), `rustc-hash` 1.1.0 ("Apache-2.0/MIT"), `codespan-reporting` 0.13.1 (Apache-2.0), `spirv` 0.4.0+sdk-1.4.341.0 (Apache-2.0, its `Cargo.toml`'s field; the published crate carries no license file), `foldhash` 0.2.0 (Zlib), `libm` 0.2.16 (MIT), `cfg_aliases` 0.2.2 (MIT), `zerocopy` and `zerocopy-derive` 0.8.64 (BSD-2-Clause OR Apache-2.0 OR MIT) and `unicode-ident` 1.0.27 ((MIT OR Apache-2.0) AND Unicode-3.0). `Cargo.lock` also lists `crunchy` 0.2.4 (MIT, its `Cargo.toml`, 2026-11-21), `half`'s dependency only when compiling for a SPIR-V target, so never built here (`cargo tree -i crunchy --target all`). All permissive; none copyleft |
| `libc` 0.2.191 (Rust crate; `display/`, build E: `wlx_shm` and through it `wlx-peer`) | MIT OR Apache-2.0 (the crate's own `Cargo.toml` in the cargo registry, 0.2.191, with `LICENSE-MIT` and `LICENSE-APACHE` beside it, verified 2026-11-21) | The display's shared-memory region (ADR-0013): `mmap`, `rename` and the tick's futex (`SYS_futex`, `FUTEX_WAKE`, `FUTEX_WAIT`), which the standard library does not expose. The rust-lang project's own bindings; it has no dependencies of its own (`cargo tree` in `display/`, on macOS and on Linux x86-64, 2026-11-21), so it brings no transitive license. *Amended 2026-11-24 (build E, Task 8):* `wlx-display` now names it directly as well (`direct`'s signal handlers and `_exit`), the same version |
| `serde` 1.0.229 (Rust crate; `display/`, build E: `wlx_scene` and through it `wlx-peer`) | MIT OR Apache-2.0 (the crate's own `Cargo.toml` in the cargo registry, 1.0.229, with `LICENSE-MIT` and `LICENSE-APACHE` beside it, verified 2026-11-21) | The data model `rmp-serde` decodes the layout message into (`wlx_scene::Value`, a hand-written visitor: no `derive` feature). The standard Rust serialization framework. It brings `serde_core` 1.0.229 (MIT OR Apache-2.0, its own `Cargo.toml`, verified 2026-11-21). `Cargo.lock` also lists `serde_derive` 1.0.229, `syn` 3.0.10, `proc-macro2` 1.0.107, `quote` 1.0.47 (each MIT OR Apache-2.0) and `unicode-ident` 1.0.27 ((MIT OR Apache-2.0) AND Unicode-3.0), all read with `cargo info` 2026-11-21: `serde_core` names `serde_derive` under `[target."cfg(any())".dependencies]`, a target nothing matches, to hold the two to one version, so `serde_derive` is never downloaded or built (`cargo tree -e normal,build`, 2026-11-21). *Amended 2026-11-21 (build E, Task 3):* `syn` 3.0.10, `proc-macro2`, `quote` and `unicode-ident` are now built, for `naga`'s build (its line) |
| `rmp-serde` 1.3.1 (Rust crate; `display/`, build E: `wlx_scene`) | MIT (the crate's own `Cargo.toml` in the cargo registry, 1.3.1, with `LICENSE` beside it, verified 2026-11-21) | Reads msgpack, the form the rig service's layout message is written in (`wl_xcon/display.py`, with Python's `msgpack`, ADR-0003), into serde's data model. The msgpack-rust project's own serde binding. It brings `rmp` 0.8.15 (MIT), `num-traits` 0.2.19 (MIT OR Apache-2.0) and, as `num-traits`' build dependency, `autocfg` 1.5.1 (Apache-2.0 OR MIT), each read from its own `Cargo.toml` in the cargo registry with its license files beside it, 2026-11-21; none is copyleft (`cargo tree -e normal,build` in `display/`, 2026-11-21) |
| `winit` 0.30.13 (Rust crate, `default-features = false`, features `rwh_06` and `x11`; `display/`, build E: a **Linux-only** dependency of `wlx-display`, for `wlx-display window`) | Apache-2.0 (the crate's own `Cargo.toml` in the cargo registry, 0.30.13, with `LICENSE` beside it, an Apache License 2.0 text, read 2026-11-24) | The development window (design §5.1: `window`, labeled on screen "development: not timing-valid", never timing-valid): an X11 window, its event loop pumped by hand once a refresh, and its native handles for a Vulkan xlib surface. The rust-windowing project's window library, the one wgpu and most of the Rust graphics ecosystem use. X11 only, so a Wayland desktop runs it through XWayland; the `wayland` features would add about 20 crates more. It loads the system's `libX11` and `libxkbcommon` at run time (`x11-dl`, `xkbcommon-dl`), which a desktop host has and a rig running only `direct` never loads. On Linux x86-64 it brings 27 crates (`cargo tree --target x86_64-unknown-linux-gnu -e normal,build -p wlx-display`, 2026-11-24), each license read from its own `Cargo.toml` in the cargo registry with its license files beside it, 2026-11-24: `as-raw-xcb-connection` 1.0.1, `percent-encoding` 2.3.2, `pkg-config` 0.3.34, `smol_str` 0.2.2, `thiserror` and `thiserror-impl` 1.0.69, `x11rb` and `x11rb-protocol` 0.13.2 (MIT OR Apache-2.0); `pin-project-lite` 0.2.18, `polling` 3.11.0 (Apache-2.0 OR MIT); `bytemuck` 1.25.2 (Zlib OR Apache-2.0 OR MIT); `cursor-icon` 1.2.0, `raw-window-handle` 0.6.2, `xkeysym` 0.2.1 (MIT OR Apache-2.0 OR Zlib); `dpi` 0.1.2 (Apache-2.0 AND MIT: winit's own, with `libm`'s MIT text for the code it took from there); `rustix` 0.38.44 and 1.1.6, `linux-raw-sys` 0.4.15 and 0.12.1 (Apache-2.0 WITH LLVM-exception OR Apache-2.0 OR MIT); `gethostname` 1.1.0 (Apache-2.0); `calloop` 0.13.0, `dlib` 0.5.3, `slab` 0.4.12, `tracing` 0.1.44, `tracing-core` 0.1.36, `x11-dl` 2.21.0, `xkbcommon-dl` 0.4.2 (MIT). `Cargo.lock` lists about 100 more for winit's other platforms (Android, Apple, Windows, the web, Redox), never built for Linux; on macOS winit is not built at all. All permissive; none copyleft |
| Khronos `vk.xml` (data, bundled unmodified as `display/khronos/vk.xml`; build E, Task 8) | Apache-2.0 OR MIT (the file's own header: "Copyright 2015-2026 The Khronos Group Inc.", `SPDX-License-Identifier: Apache-2.0 OR MIT`, read 2026-11-24) | The Vulkan registry the hand-written present-timing FFI (`display/gpu/src/ffi.rs`) is checked against: `display/tools/gen_layout_check.py` reads it and writes `display/gpu/src/layout_check.rs`, compile-time assertions of every struct's layout, every value and every command's signature, so a mismatch fails the build (`tests/test_display_ffi.py`). Read only by that tool; never part of the program. From the KhronosGroup/Vulkan-Docs repository at tag `v1.4.365`, `xml/vk.xml` (VK_HEADER_VERSION 365), sha256 `4ab953836756807a93cee72bc3c63554826b445af43003e0d7d7e876818428ca`; the Vulkan-Headers `v1.4.365` `registry/vk.xml` is byte-identical. Spike S's copy, also header 365, had another sha256 (`e0af1941…`); the checks generated from the two are the same line for line apart from the hash they name |
