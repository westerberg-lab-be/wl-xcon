# Where this build is

**Last updated 2026-11-24, on the branch `build-e`**, at the commit this file was committed in (`git log -1 --
docs/CHECKPOINT.md`). **This page is the current state only, and stays one page** (the PI, 2026-11-07). Earlier
entries, 2026-08-31 to 2026-11-07, are in `docs/CHECKPOINT-history-2026-08-31-to-2026-11-07.md`. **This is build E's
page**: `main` has moved on since this branch was cut (its own CHECKPOINT of 2026-11-21, which this branch does not
have yet); the two are reconciled when `main` is merged into this branch before its push. A session ends by
updating this page (CLAUDE.md).

## Read this, and no more
1. **This page.**
2. **`docs/backlog.md`**: everything open, one line per item; a decision for the PI is asked, never filed there.
3. **`CLAUDE.md`**: the conventions every session is bound by.
4. **Build E's design and plan**: `docs/superpowers/specs/2026-11-20-build-e-display-design.md`,
   `docs/superpowers/plans/2026-11-20-build-e.md`; architecture.md's Components row `wlx-display` and its section
   "The display: direct view, and stereo as viewports"; ADR-0013 (the shared memory).

## The goal, and the four day-one legs
A real animal's session on a rig, its data read by wl-preproc, in January 2027 (hardware is bought at KU Leuven
from then). **Hardware verified: none.**

| Leg | Where it stands |
|---|---|
| DIO out | `dio.py`: the card's protocol, `Simulated` and `Absent` (refuses); no driver until the card is on the bench (pitfall P10). |
| Gaze in | UDP ingest, replay, calibration and online saccade detection (version 11, in step with wl-preproc's), no hardware. |
| Frame on screen | **Built (build E, this branch), and the 120 Hz desktop proof passed on the PI's Samsung G8** at wh-dws0, 2026-11-24, with the GPU's clocks locked (driver timestamps, not light; `docs/measurements/wh-dws0/2026-11-24-display-proof/`). **The fallback without present timing** (`--no-present-timing`) failed at that sitting ("Vulkan refused waiting for a vblank: TIMEOUT"), was fixed (Task 10c: black frames presented before the first vblank wait) and **ran at the second sitting the same day**: every frame at the refresh after its tick, reported with no pass mark (the same folder). The rig's own panel waits for January (XC-564). |
| Reward out | End to end to a simulated pump, the day's total and its floor accounted; no pump calibration until the rig. |

## Build E, the display process: what is built (Tasks 1 to 10b, 18 commits from `08beec89`)
- **`wlx-display`** (`display/`, Rust, Linux only): owns the animal's screen and draws, every refresh, the screen the
  rig service decides, held to `exact` within one 10-bit level on every pixel (`tests/test_display_match.py`: every
  kind, edge, combination, grating, both setups, the pop-out's heaviest screen; the dithered 8-bit path; sensitivity
  tests that must fail). Modes `direct` (`VK_KHR_display`, present timing, the vblank fallback), `window`
  (development, labeled), `offscreen` (`--paced` headless), `list`. A tile no item touches skips the canvas.
- **The hand-off** (ADR-0013): one shared-memory region, the layout on change, live numbers per frame, a futex
  tick, per-refresh reports, the output's mode (`shm.SCHEMA` 2). **The rig side** (`wl_xcon/shm.py`,
  `wl_xcon/display.py`): `Display`, `NoOp`, `Absent`, `Paced`; nothing built on a frame whose screen did not
  change (XC-414 says what still is). **The session runs at the display's reported rate**, checked against the rig
  file (`Rig.refresh_hz`, `bit_depth`, `variable_refresh`, `panel_identity`), a mismatch a warning. The screen
  between trials is a console setting on every task (DISP-35). `link.SCHEMA` 24.
- **The fault path** (Task 9): a display that stalls or dies ends the trial as `FAULT`, the session pauses as the
  rig (`actor.System("display")`, accepted by wl-preproc 2026-11-24), and resumes by itself when the display is back
  at the run's rate. Welfare diff against `89f7b94`: nothing to read (`_hold`, `_ends` unchanged).
- **Python 3.14 and wh-dws0's kernel** fixed two tests' measurement (pitfall P31); CI has no 3.14 leg (XC-558).

## What waits for the PI, and what is next
1. **The sitting at wh-dws0: done, 2026-11-24, remotely** (its files in `.superpowers/sdd/2026-11-20-build-e/sitting-2026-11-24/`,
   git-ignored; the measurement, `docs/measurements/wh-dws0/2026-11-24-display-proof/`, committed). He stopped the login screen, gave the SSH user the cards' device access
   (pitfall P33) and locked the clocks (`sudo nvidia-smi -lgc 2715,2715`, "Lock the clocks", pitfall P30); then over
   SSH, **first light** with present timing: no frame late, every frame at the next refresh; **the desktop proof**
   (`tools/display_proof.sh`, present timing): **PASS**, the clocks HELD at the lock. The pass mark (design §9.1,
   amended 2026-11-24): at least 7200 frames (60 s at 120 Hz), none late, every frame reported and shown at the
   refresh after its tick, each frame's work inside 4.17 ms at least 99.9% of the time, the graphics clock inside the
   lock in every sample. **The second sitting, done the same day** (16:43 UTC, remote): the fallback without present
   timing ran (first light 1201 refreshes, none late, every one at N+1; 60 s of the pop-out, 7294 frames, none late,
   every one at N+1, the clocks held; reported, no pass mark). Its files are in the same measurement folder.
2. **The whole-build review: done** (APPROVE WITH FIXES), **and its fix wave** (the ledger's `fix-report.md`): a
   layout the display refuses now faults its trial (`display.Refused`); a frame never taken is counted (`missed_*`);
   **a session draws at the resolution its display reports** (the PI, 2026-11-24, "Draw at the display's"); a run
   does not start on a display at another rate than the session's; a restart between trials is said. Then **his
   welfare review**: ten numbered items, drafted in Task 9's report, to be written for him as
   `.superpowers/sdd/2026-11-20-build-e/welfare-summary.md` (Step 3), XC-559's docstring among them.
3. **The merge**: `main` merged in, the push, clean CI read shard by shard (XC-572), his "merge" by name.

## What waits for January (the rig)
The boot unit (XC-563); the proof on the PG27UCDM at 240 Hz (XC-564); the panel's care features (XC-565); its
output path and formats (XC-566); the RTX 5070 Ti's present timing on Ubuntu 24.04 (XC-567); the clock lock at boot
(XC-561) and its warning (XC-562); the card's output table (XC-557); the window run once (XC-570). V1, the
photodiode's timing, needs the NI card (XC-069).

## Where the branches are (as last read, 2026-11-24)
- **`main` is `293a66e1`**, the console build's merge (2026-11-21); the repositories are in `westerberg-lab-be`.
- **`build-e`** (this worktree, `.claude/worktrees/build-e`): from `console-build-2026-11-17` at `08beec89`, which
  `main` has since merged; **not pushed**. Its ledger: `.superpowers/sdd/2026-11-20-build-e/` (git-ignored:
  `progress.md`, a report per task, `gpu-draw-investigation.md`).
- **Numbers this branch took that others may also take**: pitfalls P30 to P34 (`nightly-flakes` and `ci-time` each
  take P30 at their merge), backlog XC-557 to XC-579, `link.SCHEMA` 24 (`rig-readings` too; the second to merge
  renumbers).
- **wh-dws0** holds the build's own folder `~/wl-build-e/` (wl-xcon, wl-preproc `d8fe06b`, wl-xtasks `3de82c2`, a
  Python 3.14.8 venv); nothing is installed as a service; off-screen tests over SSH only while his desktop or login
  screen is up.

## Working here
- **Mac suite**: `WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 python -m
  pytest -q -p no:cacheprovider -n auto` (wl-preproc at `d8fe06b` or later, wl-xtasks at `/wl-xtasks`); the
  display's Linux tests are deselected there. **Linux**: `WLX_DISPLAY_HOST=wh-dws0 tools/display_remote.sh`
  (cargo, then the `display` and `display_gpu` tests under `WLX_REQUIRE_DISPLAY=1`); never while seat0 is at a
  text console, and never on OrbStack for timing (pitfall P32). **Cargo**: `cd display && cargo test --locked`.
  **6875 passed on the Mac** (179 display tests deselected there, need Linux); **179 passed, 2 skipped on wh-dws0**
  at the whole-build review's fix wave (the 2 skips are module-level, no `signin` extra).
- **CI**: each push sweeps the changed modules with mutants, the nightly all, in 36 shards; read every shard's log
  to its closing line. **The welfare diff**: `tools/welfare_diff.py 89f7b94 HEAD`, at every commit of this build.
- **How the work is run** (the PI, 2026-11-07): a plan is a design and a list of tests, built once; one review of
  the whole build, his welfare review of any welfare-listed change; every merge waits for his yes and clean CI.
