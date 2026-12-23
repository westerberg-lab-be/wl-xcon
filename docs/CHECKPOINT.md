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
from then). **No NI card has been ordered** (PI, 2026-12-23).
NI quotes 8 to 9 weeks for the task card, the PCIe-6353, so no rig can run a task before about early March, and 12 to
13 for the signal card. **Hardware verified: none.** DIO out: `dio.py`'s protocol, `Simulated` and `Absent`, and the kiosk's USB
bridge, never run on a board. Gaze in: UDP ingest, replay, calibration and online saccades, no hardware. Frame on
screen: built (build E), its 120 Hz proof on wh-dws0, to repeat on the PG32UCDM3 (XC-588). Reward out: to a simulated
pump, the day's floor accounted. **The session number** comes from the sync box (wl-sync's `/session` routes; XC-460).

## Where the session manifest branch is
**`session-manifest`: the files wl-xpreproc takes a session in by** (XC-356 and, for a kiosk, XC-678, both closed; the
design `docs/superpowers/specs/2026-12-13-session-manifest-design.md`; `wl_xcon/handoff.py`). **Built; not reviewed or
merged.** A rig session: `session_manifest.yaml` as it opens, `xcon/DONE` once it has closed, on the idle passes; what
could not be written is said, and written by the next start or `wlx hand-over FOLDER`. **A kiosk session** (2026-12-20,
the PI's yes 2026-12-19; wl-xpreproc's kiosk intake design §5, items 1, 2 and 4): a manifest for each animal that had
a lane, in its own folder, under the kiosk's one number, its start the kiosk's open; after the close, each animal's
`xcon/DONE` (a drinker's too) and one `kiosk/DONE`; an animal whose record is behind waits for its next lane's mend.
`wlx demo --kiosk … --session-id YYYY-MM-DD_00` gives a demo kiosk a number the pipeline takes, and a rig demo takes no
number a box could give. The branch review's four defects (2026-12-20) are fixed: a dose record a restart mended is
handed over, an animal held back is said on the feed, every file but SQLite is listed (a link refused, our own
power-cut leftover removed and said), and `wlx hand-over` reports each animal's new `DONE`. The tests take real
and kiosk sessions through wl-xpreproc's own watcher, kiosk intake and drinker rule (`tests/_pipeline.py`,
`tests/test_handoff.py`). **No welfare-listed item changed**: the merge of `main` made `Service._route` (listed
2026-12-19) differ, since this branch had put the manifest's announcement in it; `_route` is main's again, byte for byte,
and the announcement is in `Service._routed`. Left: the sync box's own word in place of the person's tick (XC-740),
each rig's name and systems (XC-741), `xeyes` (XC-742), the agent's SQLite at a kiosk (XC-791), a drinker by an empty roster (XC-790, asked of wl-xpreproc in
`docs/pending-wl-preproc-amendments.md`'s last section), and declaring a kiosk shortfall final (XC-660). This
branch's `link.SCHEMA` is 30. **`blake3` is a new dependency**: install it into each environment (`pip install -e .`).

## The kiosk (on `main` since 2026-12-19)
One kiosk session, several face-identified animals, each in its own lane, and a source of their water (the kiosk
design, `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md`). Every dose is on the disk before the
pump is told (`dosing.py`, welfare-listed whole); a kiosk on its real pump is refused until wl-xarcade's protocol 2
is built in (XC-746). **XC-704 is needed before the first real night.** Open with other repositories: XC-677 (wl.works'
Appendix C), XC-680 (wl-sync), XC-681 (wl-xarcade).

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
  hardware form and the panel's mapping wait on wl-xarcade (XC-681).

## What is next
1. **This branch** (`session-manifest`): its review, then push once, the mutation sweep on the final commit, and the
   merge on the PI's yes once CI is clean; wl-xpreproc is told its last section of the pending amendments then. Next:
   the daily-minimum warning and the stopped-kiosk wl.works alert (XC-744).
2. **The other merges on `main`**, each on the PI's yes by name after clean CI (`paradigms` among them).
3. **Paused until the pop-out search has run on a rig**: engine builds C4 to C9 and the rig-edit build.

**How the work is run** (the PI, 2026-11-07): a plan is a design and a list of tests, built once; one review of the
whole build, and his welfare review of any welfare-listed change; every merge waits for his yes by name and clean CI.

## Working here
- **Suite**: `WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p
  no:cacheprovider -n auto` (a `wl-preproc` checkout or link at the root, at `d8fe06b` or later, and a `wl-xtasks`
  one, git-ignored at `/wl-xtasks`; wl-sync at the commit `wl-preproc/pyproject.toml` pins). **9124 passed on this
  branch** at this commit, 179 display tests deselected off Linux; none skipped. Under `-n auto` a browser
  test now and then times out on a busy machine and passes alone.
- **CI**: a branch's pushes run the suite on Python 3.12 alone and no mutation (the PI, 2026-12-08); `main`, the nightly,
  a dispatch and a pull request run 3.11 to 3.13. Each push to `main` and each pull request sweeps with mutants only
  what its diff touched (`tools/mutation_gate.py`'s `narrow`), in 12 shards; the nightly sweeps all, in 42 (the PI, 2026-12-21; 36 before), skipping a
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
