# Where this build is

**Last updated 2026-12-20**, on the branch `session-manifest`, with `main` merged in after the kiosk's merge, at the
commit this file was committed in (`git log -1 -- docs/CHECKPOINT.md`). **This page is the current state only, and stays one page** (the PI, 2026-11-07). Every earlier
entry, 2026-08-31 to 2026-11-07, is in `docs/CHECKPOINT-history-2026-08-31-to-2026-11-07.md`. A session ends by
updating this page (CLAUDE.md).

## Read this, and no more
1. **This page.**
2. **`docs/backlog.md`**: everything open, one line per item; a decision for the PI is asked, never filed there.
3. **`CLAUDE.md`**: the conventions every session is bound by.
4. **The spec your work names** (`docs/superpowers/specs/2026-08-31-spec-map.md` says which) and architecture.md's
   section for your modules. On this branch: the kiosk design,
   `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md`, and its ledger
   `.superpowers/sdd/2026-12-06-kiosk-several-animals/progress.md` (git-ignored).

## The goal, and the four day-one legs
A real animal's session on a rig, its data read by wl-xpreproc, in January 2027 (hardware is bought at KU Leuven
from then). **Hardware verified: none.** DIO out: `dio.py`'s protocol, `Simulated` and `Absent`, and the kiosk's USB
bridge, never run on a board. Gaze in: UDP ingest, replay, calibration and online saccades, no hardware. Frame on
screen: built (build E), its 120 Hz proof on wh-dws0, to repeat on the PG32UCDM3 (XC-588). Reward out: to a simulated
pump, the day's floor accounted. **The session number** comes from the sync box (wl-sync's `/session` routes; XC-460).

## Where the session manifest branch is
**`session-manifest`: the two files wl-xpreproc takes a session in by** (XC-356, closed; its design
`docs/superpowers/specs/2026-12-13-session-manifest-design.md`; `wl_xcon/handoff.py`). **Built; not reviewed or merged;
it goes in after `kiosk-design`.** `session_manifest.yaml` as a session opens, `xcon/DONE` once it has closed, on the idle
passes; what could not be written is said, and written by the next start or `wlx hand-over FOLDER`. The tests take real
sessions through wl-xpreproc's own watcher (`tests/_pipeline.py`). No welfare-listed item changed. Left: the sync box's own
word in place of the person's tick (XC-740), each rig's name and systems (XC-741), `xeyes` (XC-742), and a kiosk session,
which writes neither file until wl-xpreproc answers (XC-678; the change proposed is the last section of
`docs/pending-wl-preproc-amendments.md`). A demo's own ID, `demo-…`, is refused there: one meant for it is numbered
`YYYY-MM-DD_00` (`wlx demo --session-id`). This branch's `link.SCHEMA` is 30. **`blake3` is a new dependency**: install it
into each environment (`pip install -e .`).

## Where the kiosk branch is
**`kiosk-design`: one kiosk session, several face-identified animals, each in its own lane, and a source of their
water** (the design above, approved 2026-12-06). **Built and reviewed; unmerged.**
- **All 21 tasks are built and reviewed**, and the final whole-branch review (2026-12-12: no Critical finding, four
  Important, ten Minor) is answered: I1 to I4 and M1 to M7 are fixed, its re-review found each addressed, and what was
  put off is XC-698 to XC-704 (**XC-704 is needed before the first real night**). The fixes: who drank a dose outlasts a full disk, "today" on the console is the lab day and not the session, `/health` is
  `down` when a restart cannot rebuild a lane or a kiosk has no pump calibration, and unknown-face pictures go on after
  a restart. `tests/test_kiosk_full_disk.py` plays random kiosk days with the disk refusing writes and holds the pump,
  the ledger, the session log, each `doses.jsonl` and the listing to one another (`WLX_KIOSK_DAYS=200` runs more).
- **The PI approved its welfare-listed code on 2026-12-13**, asked in the UI: the bridge's dose path ("Approve", as
  eight plain points, at `7f320ae8`; its seven `bridge.py` items unchanged since), `dosing.py` joining the list whole
  ("Yes, add dosing.py (Recommended)"), and the write-first rules ("Approve 1-5 (Recommended)"; WEL-31). Every listed
  item on the branch now names his approval, and an `approved` saying `pending` fails the suite and
  `tools/welfare_diff.py` (XC-703, closed). He has said yes to the merge once CI is clean on the final commit, after
  one more mutation sweep there (the second on this branch).
- **Every dose is on the disk before the pump is told** (2026-12-13, the PI's one change before the merge; the design
  §5.5a, WEL-31): `dosing.py` stands in front of the kiosk's pump, and a restart finds each dose a kill or a power cut
  left without an outcome and files it as uncertain, charged and not received. `dosing.py` is welfare-listed whole.
  `tests/test_kiosk_write_first.py` kills the real process at each step. Its cost on a kiosk's computer is unmeasured
  (XC-705).
  A dose is accounted for at a restart only by a `charged` row that reads, so one the log names only in a damaged row
  is uncertain too; and an unreadable `dose_intents.jsonl` holds the kiosk, so no dose number is given twice (the
  write-first review's M1 and M2).
- **Every run and block end on the kiosk's shared card has an `ended` row** in `kiosk/session.jsonl` naming its
  lane and its place in `words.jsonl`; the End and Ctrl-C close every running lane on the card; a restart records the
  numbers it skips and names the block a kill cut short (the kiosk wire answers, for wl-xpreproc's kiosk intake; the
  design §5.7, `tests/test_kiosk_wire_ends.py`). wl-xpreproc is to be told the row shapes (pending amendments page).
- **A kiosk on its real pump is refused until wl-touchtrain's protocol 2 is built in** (the PI, 2026-12-19: "Merge,
  real kiosk pump refuses"; XC-746): a kiosk open on the USB bridge is refused before anything reaches it, and one found
  open restarts held (`service.REAL_PUMP_WAITS_FOR`); the simulated kiosk and the demo run as before. The PI
  approved it 2026-12-19 ("Approve"), and `Service._route` and `Service._restart_kiosk` are welfare-listed ("Yes, list
  both").
- **The merge-time welfare summary** names: `Service._open` (the pump retry wait and the manual doses, each approved),
  `_Charged.reward` (a pump fault pauses the kiosk; not listed), and `welfare.py`'s pump-raised change (the PI,
  2026-12-11, "Don't count it"). Welfare-file wording left for its next approved change: XC-658 and the Task 19 review's
  m7.
- **At the merge**: wl.works copies `docs/ops/lab-host-protocol-kiosk.md` as its Appendix C (XC-677), and is told first
  of the two causes of `down` added 2026-12-12 (its rows 5a and 6). The other asks are XC-654, XC-678, XC-680 and XC-681.
- **`origin/main` is merged in to `a5f1b819`** (2026-12-12). This branch's `link.SCHEMA` is 29 over main's 27. Its
  backlog items XC-633 to XC-639 are now XC-683 to XC-689 (commits before that merge use the old IDs).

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
  page (`demoscreen.py`), and a demo from a live rig's page. Open: XC-506 (fidelity), XC-509 (the rig lock on macOS),
  XC-515 (Ctrl-C raised where it lands in `wlx taskd` and `wlx serve`).
- **Welfare** (`bounds.py`, `welfare.py`, `marks.py`, `stranded.py` and the functions architecture.md lists, held to
  `tests/welfare_manifest.json`): one limit, out of the cage to back in, eight hours (the institution's); the day's
  fluid is a floor; each delivery's size is a ceiling; a task names how reward is configured, never how much. **The
  record**: the session folder `xcon/` that wl-preproc reads (`record.py`), and the two files that hand it over
  (`handoff.py`).
- **The kiosk** (on `main`): `kiosk.py`, `identity.py`, `touch.py`, `assignment.py`, `bridge.py`, `dosing.py`, the kiosk page
  (`web.py`), `/health`'s kiosk readings and `GET /sessions` (`health.py`, `listing.py`, `wlx serve --kiosk-root`); a
  session folder of `kiosk/` and one `<animal>/xcon/` per animal. A lane strobes no eye-calibration code and its trials
  are not on the trial stream (XC-690). `wlx taskd --kiosk --bridge PATH` is refused today for its camera: identity's
  hardware form and the panel's mapping wait on wl-touchtrain (XC-681).

## What is next
1. **This branch** (`session-manifest`): push once, the mutation sweep on the final commit, then the merge on the PI's
   yes once CI is clean. After the kiosk's merge: the daily-minimum warning and the stopped-kiosk wl.works alert (XC-744).
2. **The other merges on `main`**, each on the PI's yes by name after clean CI (`paradigms` among them).
3. **Paused until the pop-out search has run on a rig**: engine builds C4 to C9 and the rig-edit build.

**How the work is run** (the PI, 2026-11-07): a plan is a design and a list of tests, built once; one review of the
whole build, and his welfare review of any welfare-listed change; every merge waits for his yes by name and clean CI.

## Working here
- **Suite**: `WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p
  no:cacheprovider -n auto` (a `wl-preproc` checkout or link at the root, at `d8fe06b` or later, and a `wl-xtasks`
  one, git-ignored at `/wl-xtasks`; wl-sync at the commit `wl-preproc/pyproject.toml` pins). **9004 passed on this
  branch** at this commit; none skipped.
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
