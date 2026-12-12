# Where this build is

**Last updated 2026-12-12**, on the kiosk branch `kiosk-design`, at the commit this file was committed in (`git log -1
-- docs/CHECKPOINT.md`). **This page is the current state only, and stays one page** (the PI, 2026-11-07). Every earlier
entry, 2026-08-31 to 2026-11-07, is in `docs/CHECKPOINT-history-2026-08-31-to-2026-11-07.md`. A session ends by
updating this page (CLAUDE.md).

## Read this, and no more
1. **This page.**
2. **`docs/backlog.md`**: everything open, one line per item; a decision for the PI is asked, never filed there.
3. **`CLAUDE.md`**: the conventions every session is bound by.
4. **The spec your work names** (`docs/superpowers/specs/2026-08-31-spec-map.md` says which) and architecture.md's
   section for your modules. On this branch: the kiosk design,
   `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md`, its plan
   `docs/superpowers/plans/2026-12-06-kiosk-several-animals.md`, and its ledger
   `.superpowers/sdd/2026-12-06-kiosk-several-animals/progress.md` (git-ignored; its rulings move to the backlog
   when the plan finishes).

## The goal, and the four day-one legs
A real animal's session on a rig, its data read by wl-xpreproc, in January 2027 (hardware is bought at KU Leuven
from then). **Hardware verified: none.** DIO out: `dio.py`'s protocol, `Simulated` and `Absent`, and the
kiosk's USB bridge, never run on a board. Gaze in: UDP
ingest, replay, calibration and online saccades, no hardware. Frame on screen: built (build E), its 120 Hz proof on
wh-dws0, to repeat on the PG32UCDM3 (XC-588). Reward out: to a simulated pump, the day's floor accounted. **The
session number** comes from the sync box (wl-sync's `/session` routes; XC-460 built).

## Where the kiosk branch is
**`kiosk-design`: one kiosk session, several face-identified animals, each in its own lane, and a source of their
water** (the design above, approved 2026-12-06). Built, reviewed and unmerged; pushed 2026-12-12 as a backup only.
- **Tasks 1 to 19 are complete**, each behind a full suite and a review (Task 19, `/health`, the restart and the
  listing: commits `42d6b718..f8de684d`, 8593 passed). The PI's welfare items 1 to 12 were approved 2026-12-06, and
  every listed change since names his approval (`tools/welfare_diff.py`).
- **Task 20 is complete** (`9bb6ecd4`, and its three review rounds' fixes, the last in this commit): the kiosk's
  appendix of the lab-host protocol, `docs/ops/lab-host-protocol-kiosk.md` (wl.works' Appendix C; XC-434 closed), and
  the cross-repo asks, written here and **sent by the session coordinating this branch**: wl.works (copy the appendix
  at the merge, XC-677), wl-xpreproc (the kiosk record, XC-678), wl-sync (told, XC-680), wl-touchtrain (what wl-xcon
  consumes, XC-681, a new file; it gates Task 21). wl.works accepted the Task 19 field draft and, on 2026-12-11, row
  7, a kiosk whose water `wlx serve` cannot read (its `119c0a5a`), and row 0 (its `c710b8b8`, without the grace, which
  was added after and accepted by wl.works 2026-12-12, its `1bfbea2a`). **The reviews' fixes**: row 0, `down` for a kiosk open on disk that no frame
  has named for `--stale-after` (XC-679 closed; the grace keeps a `wlx serve` restart beside a healthy kiosk from
  reading `down`), and a kiosk page that cannot be built now gives `/health` its pause, hold, log and lanes live
  (`kiosk.Kiosk.kept_frame`). The wl-xtasks ask for `RESPONSE_TOUCH`'s code (XC-654) and the `RESPONSE_TOUCH`/`mono`
  note to wl-xpreproc go with them.
- **Task 21 is built, reviewed three times and fixed three times, and waits for the PI** (2026-12-12): the USB bridge
  (`wl_xcon/bridge.py`), `dio`'s first hardware form and the kiosk's pump, on wl-touchtrain's note revision 4 (sha256
  `51b70a00…735f`), tested against a stand-in held to the note's vectors; no board exists. **The PI's welfare approval
  of its dose path is pending and nothing merges before it**: its seven `bridge.py` entries in
  `tests/welfare_manifest.json` say so in words, but `tools/welfare_diff.py` reads only their form and won't stop on
  them. For the same review, unlisted: `Kiosk._settle`, `Kiosk._keep_charged`, `Kiosk._room`, the pump's latch on
  every raise (the PI, 2026-12-12: "Always wait the set time"), and `preflight.unmeasured`, whose pump item now passes
  a real pump on its session's calibration record, and asks a person about each thing odd in one, under its own name
  (S9a §10); one over 30 days old only warns, on the kiosk's Warnings tab. **For the PI too**: a kill of `wlx taskd` mid-trial loses that trial's charges (its review's M5), and the
  manifest has no form for an entry not yet approved (M10).
- **Then the final whole-branch review**, then the merge ask. **The merge-time welfare summary** names: `Service._open`
  (the pump retry wait and the manual doses, each approved), `_Charged.reward` (a pump fault pauses the kiosk; not
  listed), and `welfare.py`'s pump-raised change (the PI, 2026-12-11, "Don't count it"). Welfare-file wording left for
  its next approved change: XC-658 and the Task 19 review's m7.
- **`origin/main` is merged in to `a5f1b819`** (2026-12-12: the eye codes, the trial stream, the `testmonk` ID). A
  kiosk lane strobes no eye-calibration code (no eye tracker reads it) and its trials are never on the trial stream
  (its envelope names no animal; XC-690), so a kiosk's service opens no stream and a lane is offered no
  `fixation_settle`; the kiosk's open form never offers `testmonk` and refuses it. This branch's `link.SCHEMA` is 29 over main's 27; its backlog items
  XC-633 and XC-635 to XC-639, whose IDs main had taken, and XC-634, which the unmerged `paradigms` branch holds, are
  now XC-683 to XC-689 (closed items, cited in code; commits before this one use the old IDs).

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
- **The kiosk** (this branch): `kiosk.py`, `identity.py`, `touch.py`, `assignment.py`, the kiosk page (`web.py`),
  `/health`'s kiosk readings and `GET /sessions` (`health.py`, `listing.py`, `wlx serve --kiosk-root`); a session
  folder of `kiosk/` and one `<animal>/xcon/` per animal. Its USB bridge is `bridge.py`
  (`wlx taskd --kiosk --bridge PATH`, refused today for its camera). Identity's hardware form and the panel's mapping
  wait on wl-touchtrain (XC-681).

## What is next
1. **This branch**: Task 21's review, the PI's welfare approval of the bridge's dose path, the final review, the merge.
2. **The merges on `main`**, each on the PI's yes by name after clean CI (`paradigms` among them).
3. **Paused until the pop-out search has run on a rig**: engine builds C4 to C9 and the rig-edit build.

**How the work is run** (the PI, 2026-11-07): a plan is a design and a list of tests, built once; one review of the
whole build, and his welfare review of any welfare-listed change; every merge waits for his yes by name and clean CI.

## Working here
- **Suite**: `WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p
  no:cacheprovider -n auto` (a `wl-preproc` checkout or link at the root, at `d8fe06b` or later, and a `wl-xtasks`
  one, git-ignored at `/wl-xtasks`; wl-sync at the commit `wl-preproc/pyproject.toml` pins). **8601 passed on
  this branch** at `b3a20375`; none skipped.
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
