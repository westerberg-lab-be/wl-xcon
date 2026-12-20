# CI time, revision 2: the likely catcher first, the merge sweep on the branch only, one Python a push

**Status: proposed, 2026-12-20. Not approved.** The three changes are the PI's picks in today's brainstorm (§3). Everything
else here is an engineering call by the controller or by this design, and each one is marked so (§15). The questions
only the PI can answer are in §16. Until he approves it, the CI-time design
(`2026-11-21-ci-time-design.md`, with its amendments through §11.6) governs.

**Provenance.** Read-only recon on `main` at `13ac46ba`. The figures in §2 come from the log of sweep 50622833657
(2026-12-20, on the `session-manifest` branch, a hand dispatch). This design's own scratch reading of that log is not
committed, and the log sits in a scratch folder that macOS empties after a few days, so the builder fetches it again
(`gh api repos/westerberg-lab-be/wl-xcon/actions/jobs/<id>/logs`, one job at a time: `gh run view --log` silently
cuts a line over 64 KiB). Facts about GitHub Actions and pytest are cited with the date `ci.yml` read them. A fact
not cited there is marked UNVERIFIED and is checked at build time against its primary source. Nothing was fetched
from the web for this design, and no mutation tool was run.

## 1. Intent

The PI, 2026-12-20: "i think we need to revise the ci plan, it is getting too long". Asked what "too long" meant, he
said all four: the wait before a merge, sweeps cut off at six hours, push checks, and cost in minutes. He picked three
changes (§3). This design says how each one is built, what each one checks less, and how each saving is measured
before anyone claims a number.

What does not change: what a verdict means. A `caught` is still a named test that failed under the mutant and passed
without it, in the same order (the CI-time design §1, with the leaky-test exception the PI accepted on 2026-11-22).
`MUTANT_MAXFAIL = 3` (XC-313, the PI's "Stop at 3 failures", 2026-10-22) and "Confirm each catch" (Q1, 2026-11-21)
stay as they are. B changes *when* a function is swept, not how it is judged.

## 2. What the last sweep's log says (run 50622833657, 2026-12-20)

**Measured**, from the log, not predicted:

- **Wall time.** `nightly-plan` and `mutation-map` started at 12:06 UTC. The map was built in 3,081 s ("9160 tests,
  2846 of 2847 functions reached"). The 36 shards started at 13:01 to 13:28. Thirty-five ended between 15:06 and
  17:38. **Shard 18 was cancelled at 19:01**, six hours after its start, with 227 of its 257 functions judged. Its
  cut predicted 2.77 map-runs. The cut also printed "643 function(s) not in it or its estimates", weighed at their
  module's median: the weights date from 2026-12-06 (XC-754, XC-629).
- **A shard's fixed costs.** Setup before the gate: about a minute (shard 18: job start 13:01, gate 13:02:19). The
  restored suite at a shard's end: 21 to 28 min in the three shards read (1, 5 and 35).
- **The mutants.** 2,808 judged (the brainstorm notes; this design's scratch parse finds 2,811 verdict lines, all
  `caught`). Of those lines, 2,799 were caught by their selected tests and 12 went to the full suite, eleven of them at
  1,098 to 1,426 s each.
  Per mutant: median 9.9 s, p90 178 s, max 1,426 s (brainstorm notes). The selected runs' own seconds, read off the
  verdict lines, sum to about 53 h (54.6 test-hours in the brainstorm notes; §5.6's script settles which). The modules' closing tallies, which add each catch's confirmation and each run's start-up outside
  pytest's own clock, print 90.3 h for the `selected` kind. Shard 18's last module never printed its tally. The log
  does not split those 40-odd hours between confirmation and start-up.
- **Passing against failing tests.** The brainstorm notes give 434,432 passing test runs against 3,898 failing ones.
  This design's scratch parse of the same log, which reads each verdict line's pytest summary, gives 434,791 passed
  and 7,801 failed or errored. **Two readings of one log disagree on the failing count**, which is one reason A's
  saving is measured by a committed script (§5.6) before any figure is claimed.
- **Where a quick catch's time goes, by how many of its selected tests failed** (scratch parse, verdict-line seconds):

  | Failed in the selected run | Mutants | Passing tests run | Selected-run seconds |
  |---|---:|---:|---:|
  | 3 (stopped by `--maxfail=3`), none passing first | 1,241 | 0 | median 5.6 s each |
  | 3, after passing tests | 1,178 | 208,279 | 31.1 h |
  | 1 or 2 (the whole selection ran) | 369 | 138,118 | 15.0 h |

  Eleven more quick catches name no failure count on their line.

  **This table sets A's ceiling (§5.5).** A run stops early only at its third failure. A mutant whose selection holds
  one or two catching tests runs every selected test whatever their order.

## 3. The decisions

**The PI's (2026-12-20, in the brainstorm).** Binding:

- **A. Likely catcher first.** Each sweep records which tests caught each function's mutant. The next sweep runs those
  tests first.
- **B. The merge sweep covers the branch only.** The pre-merge hand sweep takes the functions the branch touched, plus
  those whose tests it changed. The full sweep runs weekly, not nightly.
- **C. Lighter push checks.** One Python version a push, the others nightly.
- **Not D**, a self-hosted runner, on a public repository.

**The controller's calls, stated in the brainstorm notes.** Engineering calls, not the PI's:

- `MUTANT_MAXFAIL` stays at 3 (the PI's XC-313).
- Nightly means the full test suite on every Python version. Weekly means the full mutation sweep.
- A's saving is measured, by a script in `tools/` with results under `docs/measurements/`, before any number is
  claimed.

Every other call in this design is this design's, listed in §15.

## 4. The approaches considered

- **A, a per-function record of last sweep's catchers, run first.** Chosen. It changes only order, so it cannot
  change a verdict (§5.4), and the confirmation shrinks with it. Its limit (§2's table): it cannot shorten a selected
  run that never reaches three failures. Two variants were looked at and not taken:
  - *Static, most-specific-first* (XC-557: tests that reach the fewest functions first). It needs no record and helps
    a function no sweep has judged. It is a guess where A is a measurement, so it stays the open item it is and could
    later order the tests A leaves in map order.
  - *A probe stage*: run the recorded catchers alone first, and only if none fails run the rest. That would shorten
    the one- and two-failure mutants too (15.0 h of selected runs in §2). It is no longer only a change of order,
    since the selection stops once the probe's catch is confirmed. So it is left for the PI (§16, question 2).
- **B, a branch-only merge sweep with a weekly full sweep.** Chosen. Its cost is a week, not a night, before a change
  that weakens coverage *outside* the branch's diff is seen (§11). Within B, two ways of knowing what a changed or
  deleted test used to reach:
  - *`main`'s newest nightly map.* No extra job, but it describes `main`'s tip, not the branch's base, and tests
    added to `main` after it are unknown.
  - *A map of the branch's base, built in the sweep.* Chosen. Exact, and it runs beside the tip's map, so it adds
    about one job-hour a branch sweep (the map's 3,081 s, plus setup) but no wall time. A prediction.
- **C, one Python a push.** Chosen. Which one is in §7.
- **D, a self-hosted runner.** Declined by the PI. On a public repository a self-hosted runner can be made to run code
  from anyone's pull request (UNVERIFIED here; GitHub's security hardening guide is the primary source). It would also
  be a lab machine to keep up, and a monitor of its own.

## 5. A: the likely catcher first

### 5.1 The record

**What it holds.** For each function a sweep judged, the node ids of the tests that failed in the run that judged its
mutant, in the order they failed. Full ids, never the `_short` form a verdict line prints (XC-331's 65 KB id). For a
quick catch, that is the selected run's failures (`_failed_ids(picked)`). For a catch in the full run, the full run's
failures. A survivor or a timeout records nothing. Each entry also carries the tree hash it was judged on.

**Its shape.** One JSON file: `tree`, `run_id` and `date` of the sweep that wrote it, and
`functions: {"wl_xcon/<module>.py": {"<function>": ["<node id>", ...]}}`. That is the same module and function keys
as `SuiteMap.functions`, so one name means one thing in both files.

**How it is written.** `mutate.py` gains `--record PATH`. After each verdict it appends one JSON line (module,
function, ids), so a shard cut off mid-run keeps what it had judged. The gate passes `--record` to every module's
call in a job. Each `mutation-full` shard uploads its file as an artifact (`actions/upload-artifact`, `if: always()`).
A new job, `sweep-report` (§8.2), downloads every shard's part after the sweep, merges them over the record the sweep
started from (a function judged now replaces its entry, and any other entry is kept), and saves the merged record
in the Actions cache under `mutation-catchers-<tree>-<preproc>-<xtasks>`.

**Where it lives, and why the cache.** It is kept as the map is, in the Actions cache (the CI-time design §11.1's
call). The per-shard artifacts only carry the parts to the job that merges them. The cache's rules are cited in
`ci.yml` (Dependency caching reference, read 2026-12-07): a run reads its own branch's scope and then the default
branch's, a prefix match returns "the most recently created cache", an entry is immutable, and entries "not been
accessed in over 7 days" are removed. **Only the weekly full sweep saves a record**, into `main`'s scope, where every
branch can read it. A branch sweep's catchers are dropped after its run, since no later run could read that branch's
scope except its own, and a branch is swept once.

**Who reads it.** Every gate run that has a map: the weekly sweep's shards, a branch sweep's shards, and a push
gate's on `main` and on a pull request. Each restores the newest `mutation-catchers-` entry by prefix
(`actions/cache/restore`, `continue-on-error: true`) and passes it as `--catchers PATH`.

### 5.2 The order

For a mutant of `module.function` whose selection is `S`, in map order (today's order):

1. the record's ids for that function that are in `S`, in the order the record gives them; then
2. the rest of `S`, in map order.

Nothing else moves. The record's tests are at most a handful per function (the run stops at three failures; a test
failing in both call and teardown is still one id). So at most a few tests jump ahead of their file's neighbors.

**pytest runs what it is given in that order.** Today the progress plugin keeps the selected tests in collection
order, and `mutate._selected_files` passes the files in map order, so the two agree. Under A the plugin sorts the kept
items by their position in the `WLX_SUITE_SELECT` list. With no record that list is in map order, so the run is
exactly today's. Its `pytest_collection_modifyitems` is marked to run after `tests/conftest.py`'s, which only filters
(the display marks) and keeps order. That a plugin may reorder `items` in place, and that pytest runs them in list
order, is UNVERIFIED as documentation here: the builder cites the hook's reference text at the installed pytest's
version, as `MUTANT_MAXFAIL`'s comment cites pytest 9.1.1's source.

**The confirmation runs in the same order.** It is the selected run's tests "up to and including the last one that
failed" (`_up_to_last_failure`), in the order they ran, and the plugin keeps that order. So a catch is still
confirmed in the order it was made. Under A that list is usually the recorded catchers alone, which is where most of
A's saving is predicted (§5.5).

### 5.3 Keyed, invalidated, and missing

- **Never refused for a tree.** The map is refused when its tree differs from this one, because its run is a
  baseline. The record is not a baseline. It only orders tests, so an older tree's record is used as it is.
- **An id not in this mutant's selection is skipped.** A test renamed, deleted, re-parametrized, or no longer reaching
  the function is not in `S`, so it is not run. A record can never add a test to a selection. Skipped ids are counted
  in the tally (`recorded catchers not selected: N`), never fatal.
- **A function the record does not hold** (new, renamed, or a survivor last time) keeps map order.
- **No record** (none saved yet, evicted after 7 days unread, a failed restore, a file that does not parse): every
  mutant keeps map order, which is today's run exactly, and the job prints `catchers: none; map order` once. A
  record that does not parse is not an error, since it can only cost time.
- **The tree it came from** is printed once a job (`catchers: from tree <12 hex>, run <id>`), so a log says what
  ordered it.

### 5.4 Why order cannot change a verdict

A quick catch still needs a named test that fails with the mutant and passes on the unbroken code in the same order
(§5.2). Every other outcome still runs the full suite through today's code path. The selection is the map's, the
limits are the map's (`SuiteMap.selected_limit`), and `--maxfail=3` is unchanged. **What does change is which tests
ran before a catcher**, and that is the one way order matters:

- A catcher at the front that fails only *because* it runs first (order-dependent) fails again in the confirmation,
  in the same order. The mutant then goes to the full suite and the test is listed under `SELECTION NOT INDEPENDENT`,
  exactly as today.
- A leaky test whose catch the full order would mask (the CI-time design §1, the PI's "Accept, and look for leaks")
  can catch at the front where it did not in map order. It is the same accepted exception, and no wider, since the
  map order it replaces was not the full order either. `QUICK AND FULL DISAGREE` still lists it whenever such a mutant
  falls through.

**What to watch.** More `SELECTION NOT INDEPENDENT` entries after A would be tests that need their file's earlier
tests to pass. Each is a test to fix (XC-556's reading), not a reason to drop A.

### 5.5 What it can save: a ceiling, predicted, not measured

From §2's table, assuming every recorded catcher fails again and runs as fast as a run that failed its first three
tests (median 5.6 s). Neither assumption is measured.

- **Selected runs that reach three failures after passing tests:** 1,178 mutants and 31.1 h. With their catchers
  first they would stop after three tests: at most about 29 h saved (31.1 h less 1,178 runs of 5.6 s).
- **Confirmations:** every catch's confirmation runs to the last failure, so catchers first make it about as short as
  the catchers. That is part of the 40-odd hours the tallies count beyond the verdict lines (§2). This log cannot say
  how much of it is confirmation.
- **Not touched by A:** the 369 one- and two-failure mutants' selected runs (15.0 h), the full runs (5.3 h tallied
  for 11), the map (3,081 s), each shard's restored suite (21 to 28 min), setup, and any function with no record.

That is the most A could save, in test time, before runner speed and recording misses. **No saving is claimed until
§5.6's script has read a weekly sweep under A.**

### 5.6 How the saving is measured

A new script, `tools/catcher_saving.py BEFORE_RUN AFTER_RUN`, reads two sweeps through the jobs API (one job's log at
a time, never `gh run view --log`), with one parser for both, so the two are read alike:

- each verdict line: function, kind, failed, errors, passed, and seconds;
- each module's closing tally (`selected: N in Ss`, and the rest);
- each shard's restored-suite seconds, to put runners on one scale (`ci.yml` cites runners up to 1.8 times apart);
- from the AFTER run's record parts: for each mutant, whether it had a record, how many recorded ids were in its
  selection, and whether they failed again (the hit rate).

It prints, per mutant and in total, normalized by each shard's restored suite: selected-run seconds, tallied
`selected` seconds (selected plus confirmation), and passing and failing tests run. It prints these for every
function and again for the functions whose module file is byte-identical between the two trees (`git diff --quiet
TREE1 TREE2 -- wl_xcon/<module>.py`). **It defines what it counts**, so §2's two readings (3,898 against 7,801
failing) are settled by it, not by either of us. The baseline is sweep 50622833657. The first weekly full sweep under
A is the AFTER run. Results go in `docs/measurements/github-actions/<date>-catchers-first/`, with a README saying how
they were made (as `../2026-12-06-ci-usage/` does). A comment, a document or a commit message may claim A's saving
only from that folder.

## 6. B: the merge sweep covers the branch

### 6.1 What a branch's sweep takes

The pre-merge hand dispatch (`gh workflow run ci.yml --ref <branch>`) now sweeps a list of functions the run computes
once, in a new job, `sweep-plan`. **Base** is the merge-base of `origin/main` and the branch tip, pinned by
`nightly-plan` as a SHA so every job reads the same one. The diff is `git diff --no-renames base...tip`, as
`changed_files` reads it today. **The tip's map** is the run's own (`mutation-map`, as today). **The base's map** is
new (§6.2).

| What the branch changed | What is swept |
|---|---|
| a `wl_xcon/<m>.py` function's lines, on either side | that function (`touched_functions`, both sides, as `narrow` does for a push) |
| a `wl_xcon/<m>.py` line outside every function (a constant, an import, a class attribute) | **the whole module** (closes, for branch sweeps, the gap XC-632 names for pushes) |
| a test, in any `tests/**/test_*.py`, changed or deleted | every function, in **any** module, that the test reached in the base's map, plus what it reaches in the tip's map |
| a whole test file deleted | every test the base's map has in it, as above |
| a test file's lines outside any named test (a helper, a fixture, an import, data) | every test in that file, as above |
| a pre-existing test that reached nothing in the base's map, in a file named for a module (`test_<m>.py`) | the whole module `m` (a test the map cannot see into, such as one that reads source) |
| a test support file under `tests/` not in `GLOBAL` (`_pipeline.py`, `fixtures/...`) | every test in each test file that imports it (by `ast`) or names it in a string constant (by `ast`), as above; **no such file found: the full sweep** |
| a function that lost a covering test that still exists (its id reached it in the base's map and does not in the tip's) | that function |
| a function new on the branch | itself (its lines are changed lines) |
| a `GLOBAL` path, or anything under `tasks/` | **the full sweep**, as `select` does today without `--changed-only` |
| a wl-xtasks branch named like ours (the `xtasks` step used it) | **the full sweep**: our tests read its tasks, and its changes are in no diff of ours |
| a source or test file that moved, git cannot diff, or source that does not parse | as `narrow` today: the module whole; for a test file, every function its tests reached on either side |
| a base's map that could not be built | **the full sweep** |

A test new on the branch adds nothing, since a new test can only catch more. The rules read code with `ast` and
diffs with git, never with patterns over text (CLAUDE.md: "A tool that reasons about code asks the parser").

**The plan is printed one function a line**, each with its reason, and ends with a closing line:
`sweep plan: N function(s) in M module(s), base <sha>` or `sweep plan: the full sweep, because <why>`. It writes
`plan.json`, uploaded as an artifact. Every shard downloads it and cuts it by time, 36 ways, with the same weights as
the full sweep (`--targets plan.json --shard K/36 --by-time`), so all 36 shards cut one list. Most shards of a small
branch are empty. An empty shard ends after its setup, about a minute in §2's log, and prints the gate's closing
line.

### 6.2 The base's map

A new job, `mutation-map-base`, runs on `workflow_dispatch` only, beside `mutation-map`. It checks out the base SHA,
with wl-xpreproc's and wl-xtasks' **`main`** as `nightly-plan` pinned them (the base is `main`'s, so its neighbors
are). It runs `mutate.py --build-map --reach-only`, which records reach exactly as a map does but **keeps the map when
the run is red**: it prints the red tests and marks the file `reach_only: true`. `load_map` and `given_map` refuse
such a map as anyone's baseline, so it can only feed the plan. Its cache key is
`mutation-map-reach-<base tree>-<preproc>-<xtasks>`, looked up first. It is built only when missing.

### 6.3 The workflow, in order

`workflow_dispatch` gains one input, `scope`: `branch` (the default) or `full`. `full` is today's sweep, for a person
who wants one (on `main`, after a neighbor's big change). A dispatch on `main` with `scope: branch` has an empty diff,
and its plan says so and suggests `full`.

1. `nightly-plan`: as today, plus `base` (the merge-base SHA), `weekly` (§6.5) and `scope`.
2. `mutation-map` (the tip, as today) and, on a dispatch, `mutation-map-base`.
3. `sweep-plan` (dispatch, `scope: branch`): the plan, as above.
4. `mutation-full`: 36 shards, `max-parallel: 36`, as today. On a branch sweep they cut `plan.json`. On the weekly
   sweep or `scope: full`, `--all`, as today.
5. `mutation-full-passed`: renamed by what passed. A **full** sweep's pass keeps today's name,
   `mutation-full-passed-<tree>-<preproc>-<xtasks>`. A **branch** sweep's pass is named
   `mutation-branch-passed-<tree>-<preproc>-<xtasks>`. `tools/sweep_passed.py` looks for the first name only, so a
   branch's partial sweep can never skip a full one.
6. `sweep-report` (§8.2), on every sweep, whatever the shards' results.

### 6.4 The PI's standing rules, kept

- **One hand sweep per branch, pre-merge** (2026-12-07). Unchanged. It is now the branch's sweep, and a person can still
  ask for `scope: full`.
- **No mutation on a branch's pushes** (2026-12-08). Unchanged: the `mutation` job's `if:` is untouched.
- **Superseded pushes cancelled, sweeps never** (2026-12-06). Unchanged: the concurrency group is untouched, and the
  new jobs live inside the dispatch's or the schedule's run.
- **60 jobs org-wide; the sweep 36 and a push 12** (2026-12-08). Unchanged: `mutation-full` keeps `max-parallel: 36`
  and `mutation` 12. The two map jobs and the plan run before the shards, never beside them.
- **Push each branch once, right before its merge ask, and read the sweep before asking** (2026-12-08). Unchanged.

### 6.5 The weekly full sweep

**Wednesday, 03:17 UTC.** An engineering call. One cron line stays (`17 3 * * *`), so there is still one scheduled run
a night and the `schedule` concurrency group still holds at most one. `nightly-plan` outputs `weekly=true` when
`date -u +%u` is 3. Then, and only then, `mutation-full` runs on `schedule`, still skipped if a full sweep already
passed this tree with these neighbor heads (`tools/sweep_passed.py`, its window raised from 7 days to 8 so last week's
pass is still in it). Why Wednesday: on `main`, commits since 2026-11-01 fell least on Tuesday (52) and Wednesday (50)
and most on Saturday (165) (`git log --format=%ad --date=format:%a main`, read 2026-12-20). That is a proxy for merges
and hand dispatches competing for the org's 60 slots, not a measurement of them. Mid-week also leaves working days to
act on a red result. At 03:17 UTC the run starts at 04:17 in Leuven, where the lab is from January 2027.

**What still runs every night:** the `test` job on 3.11, 3.12 and 3.13 (C), against the neighbors' `main`. That is
how a neighbor's drift reaches our suite within a day. Also `nightly-plan`, and `mutation-map`, which keeps `main`'s
map current for pushes. It builds only when `main`'s tree or a neighbor head changed, and otherwise is a lookup.

### 6.6 "A deleted test was the only cover": how it is still caught, and how fast

The case the nightly existed for (`ci.yml`'s schedule comment): a test deleted or weakened in `test_a.py` that was the
only thing covering a function in `b.py`. **It is caught at the branch's own pre-merge sweep, before the merge, as it
is today.** The deleted test is a touched test on the base side. The base's map says it reached `b.f`, so `b.f` is in
the plan. On the tip nothing else catches the mutant, so it reads `SURVIVED`, and the sweep is red before the PI is
asked. The same holds for a test file deleted whole, and for a weakened test whose lines changed.

**It is caught only at the weekly sweep, up to 7 days after the merge plus the sweep's own wall time, when** the base's
map cannot see the cover:

- the deleted test reached `b.f` only through a child process that lost its environment (the map counts such labels;
  §2's map had 1);
- the test asserted on `b.f` without running it (one that reads source), in a file not named for `b`;
- `b.f`'s mutant became uncatchable through a change elsewhere that left its reach intact (a helper's assertion
  loosened in a `GLOBAL` file is not this case: that is a full sweep).

## 7. C: one Python a push

The `test` job's matrix becomes `["3.12"]` on every `push`, `main` included, and on `pull_request`. It stays
`["3.11", "3.12", "3.13"]` on `schedule` and `workflow_dispatch`.

**Why 3.12**, from the matrix's own comments: it is the version a branch push already runs alone since the PI's
2026-12-06 ruling ("the middle one"). It is also the highest PsychoPy supports ("2026.2.3 declares <3.13"), so it is
the newest Python a rig with the display layer could run. 3.11 is the floor (`requires-python = ">=3.11"`), and 3.13
is in the matrix to catch the core taking a display dependency ("If a 3.13 job ever fails on an import, something has
leaked through DisplayAdapter"). That guard moves to the nightly and to the pre-merge dispatch. Ubuntu 24.04, the
task PC's system (architecture.md), shipping Python 3.12 is UNVERIFIED here and is not part of the reason.

**What it changes, plainly.** A branch's pushes already ran one version, so C changes only pushes to `main` and pull
requests: two fewer test jobs each, and two of the org's 60 slots free sooner. **It does not shorten a push.** The
three versions run in parallel, and a push's length is the one test job's: 38 min 44 s of pytest on 3.12 in §2's
run (`9159 passed ... in 2324.37s`), plus about 1.5 min of setup. What would shorten that job is not one of the PI's
picks, so it is a question (§16, question 1).

**Every merge is still tested on all three** before it lands, by the pre-merge dispatch's `test` job. What 3.11 and
3.13 see later is the merge commit's own tree, when it differs from the tip that was swept: within a night.

## 8. A shard that would pass six hours: prevented, then reported

GitHub stops a job at 360 minutes when `timeout-minutes` is not set (the `mutation` job's comment, read 2026-09-27).
The four sweeps before this design ended with shards cancelled there (brainstorm notes; XC-754). A cancelled shard
prints no closing line and names nothing it did not judge.

### 8.1 Prevented: a deadline the gate keeps itself

- The workflow's first step in each mutation job writes the job's start time to `GITHUB_ENV`. The gate turns it into
  a **deadline**: the job's start plus 360 min, less a reserve for the restored suite (0.6 map-runs of the given map's
  seconds, against the 0.53 the by-time formula uses and the 21 to 28 min §2 measured), less 15 min. On §2's map that
  is about 314 min. A prediction, from one log.
- `mutate.py --deadline EPOCH`. Before each mutant: past the deadline, it judges no more, and names each function it
  did not reach as `NOT JUDGED (out of time)`. During a mutant, every suite's timeout is the smaller of its own limit
  and the time left. A run stopped by the deadline **before any failure** is `NOT JUDGED`, never `TIMED OUT`, since
  the limit that stopped it was the job's and not the mutant's. One stopped after a failure is judged as XC-275
  judges any stopped run (a named failure, then the confirmation for a selected run).
- The gate then runs the restored suite as always, and ends `MUTATION GATE FAILED: out of time, N function(s) not
  judged`, the functions one a line. The job is **red, not cancelled**, and the sweep is not a pass
  (`mutation-full-passed` needs every shard green).
- Still prevented at the source: the cut by time, and re-weighing after A (§9).

### 8.2 Reported: `sweep-report`

A new job after `mutation-full`, `if: always()` whenever the sweep ran. It downloads each shard's part (the record of
§5.1, plus the shard's closing status, its tallies, and its `SELECTION NOT INDEPENDENT` and `QUICK AND FULL DISAGREE`
lists), and prints one line a shard: `passed`, `FAILED`, `OUT OF TIME (N not judged)`, or **`NO CLOSING LINE`** for a
shard whose part is missing (cancelled or lost, whatever the reason). For each of the last kind it lists that shard's
planned functions, from the plan, so nothing it held goes unnamed. It merges and saves the record (weekly only), gives
the leak lists once for the run, and on a dispatch names `main`'s last weekly sweep: its run, date and result. It
fails when any shard is not `passed`. Its last line is its closing line: `sweep report: 36 of 36 shards closed,
J judged, U not judged: passed` (or `FAILED`).

**Who is told.** The run ends red with a job that names what was lost. That GitHub then notifies someone of a failed
scheduled run, and whom, is UNVERIFIED. So, by default, the build adds to CHECKPOINT's working rules that a session
starts by reading the newest weekly sweep's `sweep-report`, as it reads the backlog. Whether the PI wants more than
that is §16, question 4.

## 9. XC-754: still needed, after A, and after XC-629

A and B do not make re-timing unnecessary:

- **The weekly sweep is still every function** (2,847 on §2's tree) in 36 shards, so its balance is still the
  weights'. Shard 18 failed on weights that did not know 643 functions, not on the work as a whole: the other 35
  shards ended by 17:38.
- **A changes each mutant's time unevenly**, most for three-failure mutants and confirmations, and not at all for the
  one- and two-failure ones. Weights taken before A would mis-cut sweeps after it.
- **The weights cannot be refreshed today** (XC-629): `tools/sweep_weights.py` divides by a shard's own map time, and
  shards given the run's map build none.

So XC-754 waits on XC-629's calibration and on the first weekly sweep under A, and is done from that sweep. Until
then §8 is what keeps an overrun from being silent. A branch sweep is rarely near the limit (it is usually small), but
a branch sweep escalated to the full sweep (§6.1) is a full sweep and is cut by the same weights.

## 10. What the PI reads at a merge

Today: the sweep's 36 shard logs, each read to its closing line, and their leak lists. After this build, in order:

1. **The plan** (`sweep-plan`'s log): the base, and every function swept and why, one a line, or "the full sweep,
   because ...". This is what was checked. A function absent from it was not.
2. **The report** (`sweep-report`): one line a shard, the leak lists once, and `main`'s last weekly sweep.
3. **Each shard that held a function**, read to its closing line. **The rule stays: a shard is read only if its log
   ends with the gate's closing line** (`mutation gate passed: ...` or `MUTATION GATE FAILED: ...`). An empty shard
   prints the passed line too, with `0 function(s)`. The report's `NO CLOSING LINE` names a shard that cannot be read.
   Every list the gate prints is one item a line, so no line nears the 64 KiB at which `gh run view --log` cuts.
4. **The welfare diff** (`tools/welfare_diff.py`), as today.

## 11. Risks, and what is checked less

**B checks less between weekly sweeps, and this is the whole of it.** On `main`, a function the branch did not touch
and whose tests it did not change can lose its catching test through:

- a change elsewhere that leaves its reach intact but stops its result mattering (a caller now ignores it);
- a change in wl-xtasks or wl-xpreproc's `main` (not a paired branch, which takes the full sweep) that our tests read;
- a floating pip dependency, or the Rust toolchain (XC-579);
- two branches each swept against its own base, whose combination on `main` is only swept in the merge push's narrowed
  gate;
- §6.6's three cases.

Each slips **until the next weekly sweep: at most 7 days after it reaches `main`, plus that sweep's wall time (about 7 h
in §2, one run), plus the time until someone reads it.** Under the nightly it was a day. What does not slip: anything a
branch changed in `wl_xcon/` or in a test, anything in `GLOBAL` or `tasks/` (a full sweep), and the suite going red on
any Python (the nightly `test` job).

**A** checks nothing less (order only, §5.4). Its risks: more `SELECTION NOT INDEPENDENT` entries, as order-dependent
tests meet a new order, and a saving below §5.5's ceiling.

**C** checks 3.11 and 3.13 on a merge commit up to a night later than today. Every branch tip is checked on all three
before its merge.

**The rules of §6.1 are new code that decides what is checked.** A wrong rule that selects too little reads as a green
sweep. So each rule is a test that fails when the rule is removed (§12), and the plan prints its reasons, so a reader
can see what was left out. The lost-reach rule is new and may be noisy where coverage varies from run to run. The
first branch sweeps' plans show its size (XC-843).

**Deadlines.** §8.1's reserve comes from one log, so a shard can still run past 360 min if one mutant outlasts its
cut-down limit. `sweep-report` names that shard, so it is never silent.

## 12. What the build changes, and its tests

Files:

- `tools/mutate.py`: `--catchers`, `--record`, `--deadline`; `--build-map --reach-only`; `NOT JUDGED`; the tally's
  `recorded catchers not selected`. `read_map`, `load_map` and `given_map` refuse a `reach_only` map as a baseline.
- `tools/suite_progress/wlx_suite_progress.py`: keep the listed order (§5.2).
- `tools/mutation_gate.py`: the branch plan (`--branch --base SHA --base-map PATH --map PATH --plan-out PATH`), the
  §6.1 rules beside `narrow`, `--targets PATH`, the deadline, one closing line on every exit path (an empty shard
  included), lists one item a line, and `--record` and `--catchers` passed through.
- `tools/sweep_report.py` (new): merge the parts, write the record, print the report.
- `tools/catcher_saving.py` (new): §5.6.
- `tools/sweep_passed.py`: the window to 8 days.
- `.github/workflows/ci.yml`: `scope`, `base` and `weekly` in `nightly-plan`; `mutation-map-base`; `sweep-plan`;
  the shards' `--targets` or `--all`, `--catchers`, `--record` and the start-time step; the pass names; `sweep-report`;
  the `test` matrix (C). Each comment that says "nightly" of the full sweep is rewritten to say what is true.
- No new Python dependency. Two GitHub actions newly used, `actions/upload-artifact` and `actions/download-artifact`:
  their current majors, that they run on Node 24 (XC-403), and that `download-artifact` reads a run's own artifacts by
  name, are read from their `action.yml` and README at build time and cited there. UNVERIFIED here.
- Nothing welfare-listed changes. `tools/welfare_diff.py` reads `nothing to read` at every commit.

Tests, toy suites and toy trees in `tmp_path` as `tests/test_mutate.py` and `tests/test_mutation_gate.py` already
do. **Nothing runs `mutate.py` or `mutation_gate.py` on this repository.**

1. With a record, a mutant's selected run starts with the recorded catchers, and the confirmation runs them in the
   same order. With no record, or one that does not parse, the run's order is exactly the map's (asserted by the
   progress file's start lines).
2. A recorded id not in the selection is never run, is counted, and adds no test (the run's `selected` count is
   unchanged).
3. An order-dependent catcher at the front: the confirmation fails, the full suite decides, and the test is listed.
   The mutant reads `SURVIVED` when nothing else catches it. This is the test A's soundness rests on.
4. `--record` writes full ids for a quick catch and for a full-run catch, and nothing for a survivor, and a killed run
   keeps the lines it wrote.
5. Each §6.1 row, end to end on a toy repository with two commits and two maps: a deleted test that was a function's
   only cover puts that function in the plan, and the toy sweep of the tip reads `SURVIVED`. Also, a module-level
   change takes the module, a changed helper takes its importers' tests, an unreferenced helper takes the full sweep,
   and a `GLOBAL` path takes the full sweep.
6. A `reach_only` map built from a red run is written, and is refused as a baseline by `load_map` and `given_map`.
7. The deadline: a toy sweep with a deadline inside its second mutant reads `NOT JUDGED` for the rest, runs the
   restored suite, and ends with the out-of-time closing line. A deadline stop after a failure is judged as a stop
   after a failure.
8. `sweep_report.py`: a missing part reads `NO CLOSING LINE` and lists that shard's planned functions. The merge
   replaces judged entries and keeps the rest.
9. `ci.yml`, read with PyYAML as `tests/test_mutation_gate.py` does today: the `test` matrix per event (C); the
   `weekly` gate on `mutation-full`; `max-parallel` 36 and 12 unchanged; a branch pass's name that `sweep_passed`
   cannot match; `sweep-report`'s `always()`; the `mutation` job's `if:` unchanged.
10. `catcher_saving.py` on two committed log excerpts gives the counts its README defines.

Each new test is shown to fail against a hand-broken copy of the code it checks, in a scratch copy of the tree, never
in the worktree (CLAUDE.md, "Prove a test can fail"; the CI-time plan's sabotage block). `N failed` on its assertion
counts. `N errors`, a collection error or a `SyntaxError` is the break not landing. Then CI's own sweep of the
branch, which under B is the branch's plan, checks the new tools' functions as it checks any.

## 13. Docs in the same commits

- `ci.yml`'s comments; `tools/mutation_gate.py`'s docstring ("The full sweep still runs nightly", and "What this can
  miss", which now names the base map and the weekly sweep); `tools/mutate.py`'s docstring, for the record and the
  deadline.
- The CI-time design: one line at its top pointing here for §11.4's and §11.5's "the nightly", once this is approved.
- `docs/CHECKPOINT.md`'s CI row, and the session-start rule of §8.2.
- `docs/pitfalls.md`: "A branch's sweep is not the full sweep. What it cannot see is in its design's §11, and the
  weekly sweep is the only check of it."
- `docs/measurements/github-actions/<date>-catchers-first/`, when §5.6 is run.

## 14. Backlog

- **XC-754** waits on XC-629 and the first weekly sweep under A (§9).
- **XC-557** stays open. It could order what A leaves in map order (§4).
- **XC-632** stays open for pushes. Branch sweeps take the module (§6.1).
- New, from XC-840..849: XC-840, a dispatch input to sweep a named list of functions, for an out-of-time shard's
  remainder; XC-841, read A's saving with `tools/catcher_saving.py` from the first weekly sweep under it; XC-842, read
  B's and C's job-hours with `tools/ci_usage.py` for the four weeks after the merge, against
  `2026-12-06-ci-usage/`; XC-843, read the lost-reach rule's size in the first branch sweeps' plans.

## 15. Calls made without asking (engineering calls, not the PI's)

From the controller (the brainstorm notes): `MUTANT_MAXFAIL` stays 3; nightly is the test suite on all Pythons and
weekly the full sweep; A's saving measured before it is claimed.

This design's:

1. The record is kept in the Actions cache, saved by the weekly full sweep only, and carried from shards by artifacts.
2. Catchers go first in recorded order, and the rest stays in map order. The plugin sorts by listed order.
3. A record is never refused for its tree, and a missing one is today's order.
4. The base's map is built in the sweep (`--reach-only`), not borrowed from `main`'s nightly.
5. A module-level change takes the whole module on a branch sweep, and a test with no reach takes its named module.
6. A helper under `tests/` takes its referencing files' tests, or the full sweep when none is found.
7. A paired wl-xtasks branch takes the full sweep.
8. The lost-reach rule (§6.1).
9. One `scope` input on dispatch; `full` stays available by hand.
10. 36 shards for a branch sweep, most of them empty, rather than a matrix sized to the plan.
11. The weekly sweep on Wednesday, 03:17 UTC, by a weekday check under the one existing cron line, and
    `sweep_passed`'s window at 8 days.
12. C covers `main`'s pushes and pull requests; the dispatch keeps all three Pythons.
13. The deadline's reserve (0.6 map-runs plus 15 min) and `NOT JUDGED` as a verdict distinct from `TIMED OUT`.
14. `sweep-report` fails the run for any shard not `passed`, and a session reads the newest weekly report at its
    start.

## 16. For the PI, not decided here

Asked in the UI, one at a time, most important first:

1. **The push checks.** C does not shorten a push: a branch push already ran one Python, and its 39 minutes is the
   suite run on one core. Running it on the runner's cores (pytest-xdist, as the lab's own machines do) or across two
   to four jobs would. Is either wanted?
2. **The probe stage (§4).** Run last sweep's catching tests alone first, and the rest only if none fails? It would also
   cut the 15 h of one- and two-failure mutants in §2, but the selection then stops early, which is more than a change
   of order.
3. **A branch that changes a shared file** (`conftest.py`, `pyproject.toml`, `ci.yml`, the mutation tools) or a task
   still gets the full sweep before its merge. Keep that, or sweep only its own functions and leave the rest to the
   weekly?
4. **A red weekly sweep.** Is a red run plus the next session reading it enough, or should CI also open a GitHub
   issue, which emails him?
