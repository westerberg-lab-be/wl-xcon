# Where this build is

**Last updated 2026-12-13**, on the branch `paradigms`, which holds the kiosk branch `kiosk-design`, at the commit this file was committed in (`git log -1
-- docs/CHECKPOINT.md`). **This page is the current state only, and stays one page** (the PI, 2026-11-07). Every earlier
entry, 2026-08-31 to 2026-11-07, is in `docs/CHECKPOINT-history-2026-08-31-to-2026-11-07.md`. A session ends by
updating this page (CLAUDE.md).

## Read this, and no more
1. **This page.**
2. **`docs/backlog.md`**: everything open, one line per item; a decision for the PI is asked, never filed there.
3. **`CLAUDE.md`**: the conventions every session is bound by.
4. **The spec your work names** (`docs/superpowers/specs/2026-08-31-spec-map.md` says which) and architecture.md's
   section for your modules. On this branch: the paradigms design,
   `docs/superpowers/specs/2026-12-02-paradigms-design.md` (ledger `.superpowers/sdd/2026-12-02-paradigms/`,
   git-ignored), and the kiosk design, `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md`.

## The goal, and the four day-one legs
A real animal's session on a rig, its data read by wl-xpreproc, in January 2027 (hardware is bought at KU Leuven
from then). **Hardware verified: none.** DIO out: `dio.py`'s protocol, `Simulated` and `Absent`, and the kiosk's USB
bridge, never run on a board. Gaze in: UDP ingest, replay, calibration and online saccades, no hardware. Frame on
screen: built (build E), its 120 Hz proof on wh-dws0, to repeat on the PG32UCDM3 (XC-588). Reward out: to a simulated
pump, the day's floor accounted. **The session number** comes from the sync box (wl-sync's `/session` routes; XC-460).

## Where this branch is
**`paradigms`: every task declares its name, title, designer, paradigm and code; configs; the library's index**
(`library.py`, ADR-0014). Built and reviewed 2026-12-05, swept clean (47539866157, on `f9be72dd`), **unmerged**.
- **`kiosk-design` (`7f320ae8`, with `main` `a5f1b819`) was merged in on 2026-12-13**, so this branch follows the kiosk
  into `main`. What the merge joined (`tests/test_kiosk_paradigms.py`): a lane's run is named, coded and recorded as
  a rig's; a lane going on from its animal's last session opens (it raised); the kiosk's page names tasks by title; its
  kept pre-flight follows the library; the trial stream names the declared task. **Next: its push CI, one hand sweep
  (the joins and the kiosk's modules are new to its sweep), and the merge ask, after the kiosk's.**
- **Numbers taken at the merge**: `link.SCHEMA` is 30 (the kiosk's 28 and 29 over main's 27). This branch's pitfalls
  P42-P46 are P46-P50, and its XC-628 to XC-634 are XC-705 to XC-711; commits before the merge use the old numbers, and
  so does `popout-analysis`, which is built on it. XC-720 to XC-729 are `calibration-block`'s.
- **wl-xtasks `paradigms` (`3fb594e`) merges right after ours**, with one commit first: its `tasks/index.json` written
  again by the merged `wlx describe` (a settings row and two outcomes this merge brought). Then its index check is made
  required on its `main` (the PI, 2026-12-06), and XC-705, XC-618 and XC-619 follow.
- **Codes**: a task's is the literal `code=` in its file in wl-xtasks, the next free of 100-255, held by `wlx describe
  --check`; the pop-out has 100, and 101 is free.

## Where the kiosk is
**`kiosk-design`: one kiosk session, several face-identified animals, each in its own lane, and a source of their
water** (the design above, approved 2026-12-06). **Built and reviewed; unmerged.**
- **All 21 tasks are built and reviewed**, and the final whole-branch review (2026-12-12: no Critical finding, four
  Important, ten Minor) is answered: I1 to I4 and M1 to M7 are fixed, its re-review found each addressed, and what was
  put off is XC-698 to XC-704 (**XC-704 is needed before the first real night**). The fixes: who drank a dose outlasts a full disk, "today" on the console is the lab day and not the session, `/health` is
  `down` when a restart cannot rebuild a lane or a kiosk has no pump calibration, and unknown-face pictures go on after
  a restart. `tests/test_kiosk_full_disk.py` plays random kiosk days with the disk refusing writes and holds the pump,
  the ledger, the session log, each `doses.jsonl` and the listing to one another (`WLX_KIOSK_DAYS=200` runs more).
- **It waits for the PI's welfare approval of the bridge's dose path, and nothing merges before it.** Its seven
  `bridge.py` entries in `tests/welfare_manifest.json` say so in words only: neither the suite nor
  `tools/welfare_diff.py` stops on them (XC-703). The summary to approve from is "For the PI" in the final review
  (`final-review.md` beside the ledger). Every other listed change on the branch names his approval.
- **The merge-time welfare summary** names: `Service._open` (the pump retry wait and the manual doses, each approved),
  `_Charged.reward` (a pump fault pauses the kiosk; not listed), and `welfare.py`'s pump-raised change (the PI,
  2026-12-11, "Don't count it"). Welfare-file wording left for its next approved change: XC-658 and the Task 19 review's
  m7.
- **At the merge**: wl.works copies `docs/ops/lab-host-protocol-kiosk.md` as its Appendix C (XC-677), and is told first
  of the two causes of `down` added 2026-12-12 (its rows 5a and 6). The other asks are XC-654, XC-678, XC-680 and XC-681.
- **`origin/main` is merged in to `a5f1b819`** (2026-12-12). Its `link.SCHEMA` is 29 over main's 27. Its backlog items
  XC-633 to XC-639 are now XC-683 to XC-689 (commits before that merge use the old IDs).

## What exists
- **Tasks**: the task object and its load check (`task.py`, `check.py`), engine builds A1 to C3; five reference
  tasks in `tasks/` are engine fixtures, each declaring its stem as its name; real tasks come from wl-xtasks, written with the PI. **The first real task,
  the pop-out search**, is wl-xtasks' `tasks/popout_search.py` (its main, `64929fe`), tested here by path
  (`tests/test_popout_search.py`, `tests/test_popout_paradigm.py`); its design `docs/superpowers/specs/2026-11-07-popout-search-design.md`. Two facts
  a session gets wrong: a crashed session's first run goes on from the run its process stopped in
  (`Session._going_on`), the previous session's end only *shown* at a start; a value held at a staircase's hardest
  level counts toward moving up.
- **Running**: the trial loop, daemon and CLI (`run.py`, `taskd.py`, `cli.py`); the simulated animal and eye.
- **The console**: a page on the LAN (`serve.py`, `web.py`, `link.py`), writes from the box only; wl.works sign-in
  waits on the rig's https page (XC-151, XC-152).
- **Demo mode** (`wlx demo <task>`; XC-013): the mouse as the eye (`pointer.py`), the exact drawer's frames on the
  page (`demoscreen.py`), and a demo from a live rig's page. Open: XC-506 (fidelity), XC-509 (the rig lock on macOS),
  XC-515 (Ctrl-C raised where it lands in `wlx taskd` and `wlx serve`).
- **Welfare** (`bounds.py`, `welfare.py`, `marks.py`, `stranded.py` and the functions architecture.md lists, held to
  `tests/welfare_manifest.json`): one limit, out of the cage to back in, eight hours (the institution's); the day's
  fluid is a floor; each delivery's size is a ceiling; a task names how reward is configured, never how much. **The
  record**: the session folder `xcon/` that wl-preproc reads (`record.py`).
- **The kiosk** (`kiosk-design`): `kiosk.py`, `identity.py`, `touch.py`, `assignment.py`, `bridge.py`, the kiosk page
  (`web.py`), `/health`'s kiosk readings and `GET /sessions` (`health.py`, `listing.py`, `wlx serve --kiosk-root`); a
  session folder of `kiosk/` and one `<animal>/xcon/` per animal. A lane strobes no eye-calibration code and its trials
  are not on the trial stream (XC-690). `wlx taskd --kiosk --bridge PATH` is refused today for its camera: identity's
  hardware form and the panel's mapping wait on wl-touchtrain (XC-681).

## What is next
1. **The kiosk**: the PI's welfare approval of the seven `bridge.*` items, then its merge ask.
2. **This branch**, then wl-xtasks' `paradigms`, then the other merges on `main`, each on the PI's yes by name after
   clean CI.
3. **Paused until the pop-out search has run on a rig**: engine builds C4 to C9 and the rig-edit build.

**How the work is run** (the PI, 2026-11-07): a plan is a design and a list of tests, built once; one review of the
whole build, and his welfare review of any welfare-listed change; every merge waits for his yes by name and clean CI.

## Working here
- **Suite**: `WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p
  no:cacheprovider -n auto` (a `wl-preproc` checkout or link at the root, at `d8fe06b` or later, and a `wl-xtasks`
  one, git-ignored at `/wl-xtasks`; wl-sync at the commit `wl-preproc/pyproject.toml` pins). **9162 passed on this
  branch** at this commit; none skipped. Its `wl-xtasks` is wl-xtasks' `paradigms`.
- **CI**: a branch's pushes run the suite on Python 3.12 alone and no mutation (the PI, 2026-12-08); `main`, the nightly,
  a dispatch and a pull request run 3.11 to 3.13. Each push to `main` and each pull request sweeps with mutants only
  what its diff touched (`tools/mutation_gate.py`'s `narrow`), in 12 shards; the nightly sweeps all, in 36, skipping a
  tree already swept (`tools/sweep_passed.py`). A branch's whole range is swept once by hand before its merge
  (`gh workflow run ci.yml --ref <branch>`). One coverage map a run, kept in the Actions cache (`tools/mutate.py --map`;
  the CI-time design §11). Read every shard's log to its closing line, and its `SELECTION NOT INDEPENDENT` and
  `QUICK AND FULL DISAGREE` lists; the run's summary can be wrong. Where the job-hours go: `tools/ci_usage.py`
  (`docs/measurements/github-actions/`).
- **The neighbors** are read weekly, by their handover files (the PI, 2026-11-07): wl-preproc, wl-sync, wl-works,
  wl-xtasks. Last read: 2026-11-07, by the audit; wl-preproc's again at `d8fe06b`, 2026-11-14. Open asks of each:
  `docs/pending-*-amendments.md`.
- **The welfare diff**: `tools/welfare_diff.py BASE HEAD`, item by item (`SAME`/`DIFFERS`), at every merge. **The
  session fuzzer**: `tools/fuzz_sessions.py`, read back by wl-preproc; `tests/test_fuzz_sessions.py` runs a little.
