# Where this build is

**Last updated 2026-12-06**, at the commit this file was committed in (`git log -1 -- docs/CHECKPOINT.md`). **This page
is the current state only, and stays one page** (the PI, 2026-11-07, after a whole-project audit). Every earlier
entry, 2026-08-31 to 2026-11-07, is in `docs/CHECKPOINT-history-2026-08-31-to-2026-11-07.md`, unchanged: read one
there only when this page or a backlog line sends you to it. A session ends by updating this page (CLAUDE.md).

## Read this, and no more
1. **This page.**
2. **`docs/backlog.md`**: everything open, one line per item; a decision for the PI is asked, never filed there.
3. **`CLAUDE.md`**: the conventions every session is bound by.
4. **The spec your work names** (`docs/superpowers/specs/2026-08-31-spec-map.md` says which) and architecture.md's section for your modules.

## The goal, and the four day-one legs
A real animal's session on a rig, its data read by wl-preproc, in January 2027 (hardware is bought at KU Leuven
from then). **Hardware verified: none.**

| Leg | Where it stands |
|---|---|
| DIO out | `dio.py`: the card's protocol, `Simulated` and `Absent` (refuses); no driver until the card is on the bench (pitfall P10). |
| Gaze in | UDP ingest, replay, calibration and online saccade detection (version 11, in step with wl-preproc's), no hardware. |
| Frame on screen | **Built (build E, merged 2026-12-03)**: the display process (`display/`, Rust + Vulkan; `wlx display`), its 120 Hz proof passed on wh-dws0's G8 with the GPU clocks locked (`docs/measurements/wh-dws0/2026-11-24-display-proof/`); to repeat on the PG32UCDM3 at purchase (XC-588). |
| Reward out | End to end to a simulated pump, the day's total and its floor accounted; no pump calibration until the rig. |

**The session number** comes from the sync box (wl-sync's `/session` routes, since 2026-10-19); the PI, 2026-11-07:
if the box cannot be reached the rig refuses to open and says why. Its client is XC-460; until then the operator's.

## Where the branches are
**The repositories moved** to the `westerberg-lab-be` organization on 2026-11-21 (`f637bc99`; old URLs redirect).
- **`main` is the January branch's merge** (this page's commit), on the PI's "Approve and merge" (2026-12-06), his
  welfare review of the built `Service._open`. XC-460: a real session's number comes only from the sync box (wl-sync's
  `/session`), asked inside `_open` after every refusal and before the first write; no number, no open, nothing
  written; the box told of an end after it closes; a resume reads the box (same session fine, another refused, none
  or unreachable carries on with a warning, his choice); bounded waits, the lookup included (I1); the demo never asks
  a box. XC-475: `pool-swaps-at-two-objects`, a warning at the run's values (his "Check the actual settings, warn").
  XC-592: an unwritten `sync_box.jsonl` row at the open is a warning. Welfare: `Service._open` DIFFERS, approved
  2026-12-03 (items 1-5, XC-592) and its built code 2026-12-06. Evidence: full sweep 47509040783 and push 47509041146
  on `a6e52de8`, every shard read to its close, clean; `link.SCHEMA` 26. Follow-ups: XC-626, XC-627.
  Before it, **the Zotero sync's merge** (`2891818b`), on the PI's "Merge it" (2026-12-05): `library.bib`
  copied one way into the lab's Zotero group (6787402) by `tools/zotero_sync.py` and `.github/workflows/zotero.yml`,
  never deleting, matching by key then DOI; published keys permanent (`docs/references/published-keys.txt`, ADR-0010
  amended; a new entry's key joins the list in the same commit). Design `docs/superpowers/specs/2026-12-03-zotero-sync-design.md`;
  whole-build review and re-review, all fixed; push CI 47128641542 and 47130250597 clean (no module in the gate's
  scope; 65 hand-breaks caught). **Off until the PI** (1) creates the environment `zotero` limited to `main`, (2) a
  Zotero key with write access to group 6787402, (3) its secret `ZOTERO_API_KEY`, and (4) runs the button unticked
  (a dry run) before ticking `write` (`docs/references/README.md`, "Switching it on").
  Before it, **lab time's merge** (`7c0845b6`), on the PI's "Merge it" (2026-12-03): XC-391, XC-392 and
  XC-393. Every word sent to the card is timed into `xcon/words.jsonl` (`codelog.Timed`; emit allocation-free, a
  flush outside the emit lock); each process writes `xcon/clock.jsonl` (open, pairs at boundaries 60 s or more
  apart, close; a pair's `sync` from chrony's held reading at most 120 s old, else the kernel's `maxerror`, its
  `offset` null); `hostclock` reads chrony and the kernel, and an open warns `host clock` whenever the clock is not
  confirmed synchronized (read on a background thread, so a reward never waits on it). All five chrony facts are
  measured on wh-dws0 (`docs/measurements/wh-dws0/2026-12-03-*`; the sign by a deliberate clock step the PI ran).
  Welfare: only `welfare.py`'s approved docstring (the PI, 2026-11-20). Evidence: push CI 47096003172 (879db2d6, 7
  modules, 432 functions swept, no survivor), 47114459087 and 47118349290, every job read to its close; told to
  wl-preproc (pair-row meanings) and wl.works. Follow-up: XC-625.
  Before it, **build E's merge** (`b71281be`), on the PI's "Merge it" (2026-12-03): the display process, its
  fault path (a dead display pauses the session as the rig, `{"kind":"system","name":"display"}`, and resumes it; the
  PI's ten welfare items approved 2026-11-24, the `_hold` docstring corrected), telemetry schema 25, the mutation
  harness's memory cap (a runaway mutant is caught, P37) and the nightly cut by measured time (XC-500 closed). Evidence:
  full sweep 46907918253 on `6d69d3bb`, 36 of 36 jobs read clean (1.8-3.1 h each); push CI clean; wh-dws0's display
  tests 179 passed; welfare diff: only `taskd.Session._hold` DIFFERS, approved.
  Before it, **the 32-inch display's merge** (`13822ba5`, "Merge it", 2026-12-02): the rig
  display is the ASUS PG32UCDM3 (31.5" tandem QD-OLED, DP 2.1a UHBR20) at 57 cm in both setups (the PI, "32 aus",
  "57 cm"); S0, the decisions, the optics drawing, the direct-view geometry and `tasks/rig.py` follow; open at
  acceptance: 10-bit, whether pixel shift, the proximity sensor and pixel cleaning can be turned off, the stereoscope's
  194 x 172 mm mirror (XC-588: repeat the 120 Hz proof on it). Push CI 46781778058 on `11ade420` clean.
  Before it, **the ring-light and stranded-line merge** (`02ad4b34`, "Merge it", 2026-12-02):
  a ring or bar drawn in a color set's light writes `light_xy` and `light_xyz_cd_m2` (XC-565); `/health`'s stranded
  line names the animal's ID, keeps `REFERENCE` for the demo monkey and marks every demo (XC-564). Push CI
  46767150789 on `9a6c1c42` clean.
  Before it, **light-xyz's merge** (`d05b736e`, "Merge it now", 2026-11-29): every trial line's
  `stimuli[]` and `objects[]` entry writing `light_xy` also writes `light_xyz_cd_m2`, the CIE XYZ the rig drew it with
  (XC-562, wl-preproc's ask; a ring's light since XC-565). Push CI 46269179805 on `6ecfdff7` clean.
  Before it, **rig readings' merge** (`c418b8db`, "Merge it", 2026-11-29): each animal has an ID
  (at most 8 lowercase, element-animal's `subject`) and a Nickname; the New session dialog offers animals as radios;
  `/health` publishes the session, ID, kind, task and `out_since` for wl.works (telemetry schema 24). The PI approved
  `out_since` as built (welfare item 1, 2026-11-29). Evidence: push CI 46157643501 on `365bf3ea`, tests and its 12
  mutation jobs read clean; welfare diff against `89f7b94`: nothing to read. Follow-up: XC-564 (the stranded line).
  Before it, **nightly-flakes' merge** (`17ebe56b`, 2026-11-28): `ZmqLink.close`
  closes its PUB with a bounded linger, so a session's last frame reaches the console (pitfall P31; the other sockets
  are XC-561). Evidence: push CI 46137007646 on `b9951ab7`, tests and its 12 mutation jobs read clean; welfare diff
  against `89f7b94`: nothing to read.
  Before it, **xc505-warning's merge** (`40a24d4a`, "Merge it", 2026-11-28): the warning that
  an answer can come inside the saccade detector's first frames (XC-505; `answer-inside-saccade-warmup`), its two
  follow-ups XC-559 and XC-560. Evidence: push CI 45975481312 on `516d6c96`, tests on 3.11-3.13 and its 12
  mutation jobs read to their closing lines, all clean; welfare diff against `89f7b94`: nothing to read.
  Before it, **the CI-time build's merge** (`93b4cb05`, the PI's "Merge once quick CI passes", 2026-11-25). The mutation gate builds one coverage map per job of 15 functions or more, runs each mutant's likely
  tests first (each quick catch confirmed unmutated), caps the sweep at 8 machines, and skips a quiet night
  (`nightly-plan`). Evidence: full sweep 45458320469 on `bb70e7b2` read to every shard's closing line: 35 of 36
  clean, maps 1336-2428 s, shards median 112 min and at most 221; shard 35 found `web._rest_said` and `web._rest`
  (console-build functions) checked only by browser tests, which the sweep skips; pinned by two `test_web` tests
  (`0315b21b`), each hand-broken in a scratch copy and caught; push CI on `0315b21b` clean. Welfare diff against
  `89f7b94`: nothing to read. Before it: the console build (`293a66e1`, 2026-11-21).
  **wl-xtasks' main is `3de82c2`**; **wl-preproc's is `b75cc85`** (it accepts build E's `system` actor and counts
  the rig's pauses apart, `training_records.system_pauses`).
- **Built, unmerged, local, off `ab623dd3`** (reviewed and approved 2026-12-08; merges on the PI's yes by name):
  - **`eye-codes`** (2026-12-08, the PI's "Yes, build it next"; off `ab623dd3`; design
    `docs/superpowers/specs/2026-12-08-eye-calibration-codes-design.md`): the trial loop strobes, for every
    task, wl-preproc's `TARGET_POSITION` (role 0, the fixation point's place), `FIXATION_ACQUIRED` (256) once a
    fixation hold has run the settle, a console setting on every task that fixates (`fixation_settle`, from 50 ms,
    unmeasured: XC-633; one not shorter than the hold is a warning), and `FIXATION_END` (257) as it completes,
    so wl-xpreproc can calibrate a session's eye from the stream. No welfare item changes; no wl-xtasks branch. Open with the PI: a calibration epoch or block (what the animal sees), and whether
    sessions write an online map.
- **Designed and planned, not built: `calibration-block`** (2026-12-12): the eye calibration at session start, drift, and
  reruns, on the PI's "Yes, plan and build it". Design `docs/superpowers/specs/2026-12-12-eye-calibration-block-design.md`,
  plan `docs/superpowers/plans/2026-12-12-eye-calibration-block.md`: Tasks 1 to 5 may start now, Task 6 waits for
  `kiosk-design`'s merge, Task 13 for `paradigms`. With the PI before its merge: three welfare items (the plan's W1 to W3).
- **Built, unmerged, local, each already up to date with `293a66e1`** (merged 2026-11-24, each behind a full suite;
  ledgers in each worktree's `.superpowers/sdd/`). Each merges this main in, is pushed for CI, and merges on the PI's
  yes by name:
  - **`drawings`** (the setting drawings; spec `docs/superpowers/specs/2026-11-20-setting-drawings-design.md` and
    plan on the branch): 15 tasks built, whole-build review APPROVE WITH FIXES, its fix wave running (the PI
    2026-11-25: the rig's draft check is made fast or turned off, never delaying a Stop or reward while paused).
  - **Numbers taken twice**: main now holds `link.SCHEMA` 26, so drawings takes 27 and paradigms 28 at their merges; pitfall and
    backlog numbers likewise renumber past what main holds.

## What exists
- **Tasks**: the task object and its load check (`task.py`, `check.py`), engine builds A1 to C3; five reference
  tasks in `tasks/` are engine fixtures; real tasks come from wl-xtasks, written with the PI. **The first real task,
  the pop-out search**, is wl-xtasks' `tasks/popout_search.py` (its main, `64929fe`), tested here by path
  (`tests/test_popout_search.py`); its design `docs/superpowers/specs/2026-11-07-popout-search-design.md`. Two facts
  a session gets wrong: a crashed session's first run goes on from the run its process stopped in
  (`Session._going_on`), the previous session's end only *shown* at a start; a value held at a staircase's hardest
  level counts toward moving up.
- **Running**: the trial loop, daemon and CLI (`run.py`, `taskd.py`, `cli.py`); the simulated animal and eye.
- **The console**: a page on the LAN (`serve.py`, `web.py`, `link.py`), writes from the box only; wl.works sign-in
  waits on the rig's https page (XC-151, XC-152).
- **Demo mode** (`wlx demo <task>`; XC-013): the mouse as the eye (`pointer.py`), the exact drawer's frames on the
  page (`demoscreen.py`), `POST /gaze`, `wlx taskd --demo`, `wlx demo` (`demo.py`), and a demo from a live rig's page
  (`--demo-root`, `--link`'s fourth endpoint). Open: XC-506 (fidelity), XC-509 (the rig lock on macOS), XC-515
  (Ctrl-C raised where it lands in `wlx taskd` and `wlx serve`; `wlx demo` counts it, `demo.py`'s docstring).
- **Welfare** (`bounds.py`, `welfare.py`, `marks.py`, `stranded.py` and the functions architecture.md lists, held to
  `tests/welfare_manifest.json`): one limit, out of the cage to back in, eight hours (the institution's); the day's
  fluid is a floor; each delivery's size is a ceiling; a task names how reward is configured, never how much. **The
  record**: the session folder `xcon/` that wl-preproc reads (`record.py`).

## What is next (the PI, 2026-11-07 to 2026-12-03)
In order:
1. **The merges**, each on his yes by name after clean CI: `drawings` (its full sweep's findings pinned and swept
   again), then `paradigms`.
2. **Paradigms above tasks**: being built on `paradigms` (Tasks 0-10 done 2026-12-03/04, on top of drawings and
   lab time); then the drawings export for wl.works (XC-613 on that branch; design and plan approved).
3. **The XC-505 warning**'s follow-ups, if any.
4. **Side work on the January path**: the operator's guide (XC-014), the default limits file (XC-459, a welfare
   design with the PI), wl-preproc's C3 fixture (XC-510).
5. **Paused until the pop-out search has run on a rig**: engine builds C4 to C9 and the rig-edit build.


**How the work is run** (the PI, 2026-11-07): a plan is a design and a list of tests, built once; one review of the
whole build, and his welfare review of any welfare-listed change; side work only on the January path; a rare edge case
is settled from his stated principles and told to him in one line; every merge waits for his yes by name and clean CI.

## Working here
- **Suite**: `WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p
  no:cacheprovider -n auto` (a `wl-preproc` checkout or link at the root, at `d8fe06b` or later, and a `wl-xtasks`
  one, git-ignored at `/wl-xtasks`; wl-sync at the commit `wl-preproc/pyproject.toml` pins). **6717 passed on
  `main`**; none skipped.
- **CI**: a branch's pushes run the suite on Python 3.12 alone; `main`, the nightly, a dispatch and a pull request on 3.11,
  3.12 and 3.13 (the PI, 2026-12-06). A branch's pushes run no mutation (the PI, 2026-12-08: "No mutation on branch pushes"); its mutants are swept by its hand dispatch before its merge and then the nightly. Each push to `main` and each pull request sweeps with mutants only the functions its diff touched and, for a changed test file, those its touched
  tests reached by the map and those the map does not list, a whole module where it cannot say or a file moved (`tools/mutation_gate.py`'s `narrow`, the PI 2026-12-07; only that push's own change, against the
  branch tip before it, or the merge-base with `main` on a first or forced push; the branch's whole range is swept once by hand before its merge), the nightly all, in 36 shards,
  all 36 at once and a push's gate its 12 (the PI, 2026-12-08: "Sweep 36, push 12", when the organization moved to GitHub Team's 60 concurrent jobs from Free's 20; until then 8 and 4; a push cancels its branch's older run, a sweep is never cancelled), skipping a night when a full sweep (the nightly's or a branch's hand dispatch) has already passed the same
  *tree* of `main` with the same wl-preproc and wl-xtasks heads (`nightly-plan`, found through the Actions API by
  `tools/sweep_passed.py`; a merge equal to the swept branch tip counts, one after `main` moved on does not).
  **One coverage map a run** (the PI, 2026-12-07): a sweep's `mutation-map` job builds it once and keeps it in the
  Actions cache; its shards take it as their baseline (`--map`), and a push borrows the newest one, `main`'s or its
  branch's, under its own plain baseline (`--reuse-map`, `mutate.py --adopt-map`; a stale map costs time, never a
  verdict, CI-time design §11). With no map to read, a job of 15 functions or more builds its own as before. Each
  mutant runs its mapped tests before the full suite (each quick catch confirmed unmutated) and the job one restored suite at its end; its tally, `SELECTION NOT INDEPENDENT`
  and `QUICK AND FULL DISAGREE` lists say how each verdict was reached (`tools/mutate.py --map`). A big branch runs
  the sweep by hand before its merge (`gh workflow run ci.yml --ref <branch>`). Read every shard's log to its closing
  line; the run's summary can be wrong. Where the job-hours go: `tools/ci_usage.py` (baseline of
  2026-11-29 to 2026-12-06: `docs/measurements/github-actions/2026-12-06-ci-usage/`; how to read the 2026-12-07 savings
  against it: `docs/measurements/github-actions/2026-12-07-ci-savings-2/`).
- **The neighbors** are read weekly, by their handover files (the PI, 2026-11-07): wl-preproc, wl-sync, wl-works,
  wl-xtasks. Last read: 2026-11-07, by the audit; wl-preproc answered XC-491 and XC-502 on 2026-11-14 and its
  handover was read at `d8fe06b`. Open asks of each: `docs/pending-*-amendments.md`.
- **The welfare diff**: `tools/welfare_diff.py BASE HEAD`, item by item (`SAME`/`DIFFERS`), at every merge. **The
  session fuzzer**: `tools/fuzz_sessions.py`, read back by wl-preproc; `tests/test_fuzz_sessions.py` runs a little.
