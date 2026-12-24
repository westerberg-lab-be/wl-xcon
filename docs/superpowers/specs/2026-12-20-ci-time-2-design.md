# CI time, revision 2: the likely catcher first, the merge sweep on the branch only, lighter push checks

**Amended 2026-12-24 (the PI, in the UI: "Only changes, full monthly").** This replaces two things below. **The full
sweep is monthly, not weekly** (§3's B, §6.5): the first Saturday's night, or by hand with `scope: full`, in 54 parts.
**A branch's sweep never becomes a full one** (§3's "Shared files force a full pre-merge sweep", §6.1's rows for a
shared file, a paired wl-xtasks branch, a lone test helper and a missing base's map): it takes what `--changed-only`
takes on a push, from the merge-base, in 16 parts, and prints which shared files changed. The accepted risk: a test
weakened elsewhere can go unnoticed for up to a month, where §11 says 7 days. An engineering call beside it: a push to
`main` whose changes a sweep already judged mutates nothing.

*Built that day*: `scope`, the base, the two names of passes (§6.3), and the look-ups (`tools/sweep_passed.py`). *Still
to be built*, and still approved: the probe and its record (§5), the split push suite (§7.2), the report job (§8.2) and
the deadline (§8.1); where they say weekly, read monthly. The record's artifact must then outlive 35 days (§5.1). *Not
built, and not needed for the PI's choice*: the base's map (§6.2) and the rules that read it. So a changed line outside
every function, and a test edited until it no longer reaches a function, also wait for the monthly sweep (§6.6).

**Status: APPROVED by the PI, 2026-12-20 ("Approve, plan it").** The PI picked the changes in today's brainstorm, and answered two
follow-up questions the same day (§3). Everything else here is an engineering call by the controller or by this
design, and each one is marked so (§15). The Python version is the lab's ruling of 2026-12-20, 3.13 only (§7.3). Until the PI approves this design, the CI-time design (`2026-11-21-ci-time-design.md`, with its
amendments through §11.6) governs.

**Provenance.** Read-only recon on `main` at `13ac46ba`. The figures in §2 come from the log of sweep 50622833657
(2026-12-20, on the `session-manifest` branch, a hand dispatch). This design's own scratch reading of that log is not
committed, and the log sits in a scratch folder that macOS empties after a few days, so the builder fetches it again
(`gh api repos/westerberg-lab-be/wl-xcon/actions/jobs/<id>/logs`, one job at a time: `gh run view --log` silently
cuts a line over 64 KiB). Facts about GitHub Actions and pytest are cited with the date `ci.yml` read them. A fact
not cited there is marked UNVERIFIED and is checked at build time against its primary source. Nothing was fetched
from the web for this design, and no mutation tool was run.

## 1. Intent

The PI, 2026-12-20: "i think we need to revise the ci plan, it is getting too long". Asked what "too long" meant, he
said all four: the wait before a merge, sweeps cut off at six hours, push checks, and cost in minutes. This design
says how each change is built, what each one checks less, and how each saving is measured before anyone claims a
number.

What does not change: what a verdict means. A `caught` is still a named test that failed under the mutant and passed
without it, in the same order it ran (the CI-time design §1, with the leaky-test exception the PI accepted on
2026-11-22). `MUTANT_MAXFAIL = 3` (XC-313, the PI's "Stop at 3 failures", 2026-10-22) and "Confirm each catch" (Q1,
2026-11-21) stay as they are. B changes *when* a function is swept, not how it is judged.

## 2. What the last sweep's log says (run 50622833657, 2026-12-20)

**Measured**, from the log, not predicted:

- **Wall time.** `nightly-plan` and `mutation-map` started at 12:06 UTC. The map was built in 3,081 s ("9160 tests,
  2846 of 2847 functions reached"). The 36 shards started at 13:01 to 13:28. Thirty-five ended between 15:06 and
  17:38. **Shard 18 was cancelled at 19:01**, six hours after its start, with 227 of its 257 functions judged. Its
  cut predicted 2.77 map-runs. The cut also printed "643 function(s) not in it or its estimates", weighed at their
  module's median: the weights date from 2026-12-06 (XC-754, XC-629).
- **A shard's fixed costs.** Setup before the gate: about a minute (shard 18: job start 13:01, gate 13:02:19). The
  restored suite at a shard's end: 21 to 28 min in the three shards read (1, 5 and 35).
- **The push suite.** The `test` job on 3.12: about 1.5 min of setup, then pytest, `9159 passed, 1 skipped, 143
  deselected ... in 2324.37s (0:38:44)`, one process.
- **The mutants.** 2,808 judged (the brainstorm notes; this design's scratch parse finds 2,811 verdict lines, all
  `caught`). Of those lines, 2,799 were caught by their selected tests and 12 went to the full suite, eleven of them
  at 1,098 to 1,426 s each. Per mutant: median 9.9 s, p90 178 s, max 1,426 s (brainstorm notes). The selected runs'
  own seconds, read off the verdict lines, sum to about 53 h (54.6 test-hours in the brainstorm notes; §5.7's script
  settles which). The modules' closing tallies, which add each catch's confirmation and each run's start-up outside
  pytest's own clock, print 90.3 h for the `selected` kind. Shard 18's last module never printed its tally. The log
  does not split those 40-odd hours between confirmation and start-up.
- **Passing against failing tests.** The brainstorm notes give 434,432 passing test runs against 3,898 failing ones.
  This design's scratch parse of the same log, which reads each verdict line's pytest summary, gives 434,791 passed
  and 7,801 failed or errored. **Two readings of one log disagree on the failing count**, which is one reason A's
  saving is measured by a committed script (§5.7) before any figure is claimed.
- **Where a quick catch's time goes, by how many of its selected tests failed** (scratch parse, verdict-line seconds):

  | Failed in the selected run | Mutants | Passing tests run | Selected-run seconds |
  |---|---:|---:|---:|
  | 3 (stopped by `--maxfail=3`), none passing first | 1,241 | 0 | median 5.6 s each |
  | 3, after passing tests | 1,178 | 208,279 | 31.1 h |
  | 1 or 2 (the whole selection ran) | 369 | 138,118 | 15.0 h |

  Eleven more quick catches name no failure count on their line. A selected run stops early only at its third
  failure, so a reorder alone could not shorten the last row. That is why the PI added the probe (§3).

## 3. The decisions

**The PI's (2026-12-20).** Binding. From the brainstorm:

- **A. Likely catcher first.** Each sweep records which tests caught each function's mutant, and the next sweep runs
  those tests first.
- **B. The merge sweep covers the branch only.** The pre-merge hand sweep takes the functions the branch touched, plus
  those whose tests it changed. The full sweep runs weekly, not nightly.
- **C. Lighter push checks.** One Python version a push, the others nightly.
- **Not D**, a self-hosted runner, on a public repository.

Asked in the UI the same day, after the first draft of this design:

- **The push suite: "Split across 2-4 jobs"**, knowing it uses 2 to 4 of the organization's slots a push (§7).
- **The probe: "Add the probe".** A mutant first runs, alone, the one to three tests that caught its function last
  sweep. A catch there is still confirmed on the unbroken code. Otherwise the usual selected run follows (§5).

**The controller's calls** (brainstorm notes). Engineering calls, not the PI's:

- `MUTANT_MAXFAIL` stays at 3 (the PI's XC-313).
- Nightly means the full test suite on every Python version the list holds. Weekly means the full mutation sweep.
- A's saving is measured, by a script in `tools/` with results under `docs/measurements/`, before any number is
  claimed.
- **The shards are re-timed now (XC-754)**, from sweep 50622833657's measured per-function times, on their own small
  branch, which lands first (§9).
- **A full-scope dispatch on `main` may save the catcher record**, so the first measured weekly sweep does not wait two
  weeks for one, and the record is kept where the cache's 7-day eviction cannot drop it (§5.1).
- **Shared files force a full pre-merge sweep**: `tests/conftest.py` and the rest of `GLOBAL`, `pyproject.toml`,
  `ci.yml`, the mutation tools, and `tasks/` (§6.1).
- **A red weekly sweep is a red run that the next session reads.** No GitHub issue (§8.2).

**The lab's, final on 2026-12-20** (lab rule, wl-orchestrator `fa9f4d2`, relayed by the controller): wl-xcon runs
Python 3.13 only, and PsychoPy is a V1-only tool in its own environment (§7.3).

## 4. The approaches considered

- **A, a per-function record of last sweep's catchers, probed first.** Chosen, with the probe. Variants looked at:
  - *Order only* (the first draft): the recorded catchers moved to the front of the selected run. It could not shorten
    a selected run with fewer than three failures (§2's last row, 15.0 h), since nothing stops it before its end. The
    PI chose the probe instead.
  - *Static, most-specific-first* (XC-557: the tests that reach the fewest functions first). It needs no record and
    helps a function no sweep has judged, but it is a guess where the record is a measurement. It stays open, and
    could later order the selected run that follows a probe that caught nothing.
- **B, a branch-only merge sweep with a weekly full sweep.** Chosen. Its cost is a week, not a night, before a change
  that weakens coverage *outside* the branch's diff is seen (§11). Within B, two ways of knowing what a changed or
  deleted test used to reach:
  - *`main`'s newest nightly map.* No extra job, but it describes `main`'s tip, not the branch's base, and tests
    added to `main` after it are unknown.
  - *A map of the branch's base, built in the sweep.* Chosen. Exact, and it runs beside the tip's map, so it adds
    about one job-hour a branch sweep (the map's 3,081 s, plus setup) but no wall time. A prediction.
- **C, lighter push checks.** One Python version a push, chosen. The PI's answer added the split: the suite across 2
  to 4 jobs (§7). Not chosen: pytest-xdist in the job, which the lab's machines use locally but CI does not install.
- **D, a self-hosted runner.** Declined by the PI. On a public repository a self-hosted runner can be made to run code
  from anyone's pull request (UNVERIFIED here; GitHub's security hardening guide is the primary source). It would also
  be a lab machine to keep up.

## 5. A: the likely catcher first, as a probe

### 5.1 The record

**What it holds.** For each function a full sweep judged, the node ids of the tests that failed in the run that judged
its mutant, in the order they failed: at most three for a run `--maxfail=3` stopped, since `_failed_ids` names a test
once even when it fails in both call and teardown. Full ids, never the `_short` form a verdict line prints (XC-331's
65 KB id). For a quick catch, the selected run's failures. For a probe catch, the probe's. For a catch in the full
run, the full run's. A survivor or a timeout records nothing. Each entry also carries the tree hash it was judged on.

**Its shape.** One JSON file: `tree`, `run_id` and `date` of the sweep that wrote it, and
`functions: {"wl_xcon/<module>.py": {"<function>": ["<node id>", ...]}}`. These are the same module and function keys
as `SuiteMap.functions`, so one name means one thing in both files.

**How it is written.** `mutate.py` gains `--record PATH`. After each verdict it appends one JSON line (module,
function, ids), so a shard cut off mid-run keeps what it had judged. The gate passes `--record` to every module's
call in a job. Each `mutation-full` shard uploads its file as an artifact (`actions/upload-artifact`, `if: always()`).
`sweep-report` (§8.2) downloads every shard's part, merges them over the record the sweep started from (a function
judged now replaces its entry, and any other entry is kept), and keeps the result as below.

**Who writes it: a full sweep on `main`.** The weekly sweep, and a hand dispatch on `main` with `scope: full` (§6.3).
The first such dispatch right after this build merges gives the first weekly sweep a record to probe with. A branch
sweep's parts are not kept: a branch is swept once, and its functions are judged again on `main` within the week.

**Where it is kept: an artifact, not the cache.** The cache removes entries "not been accessed in over 7 days"
(Dependency caching reference, read 2026-12-07, cited in `ci.yml`), and a weekly record read weekly sits on that
boundary. So `sweep-report` uploads the merged record as the artifact `mutation-catchers` with `retention-days: 35`.
The limit on retention for a public repository is UNVERIFIED here, and the builder cites it from GitHub's docs. A new
`tools/catcher_record.py find OWNER/REPO` reads the Actions API with `tools/sweep_passed.py`'s paged reader (and its
`actions: read` token): the newest run of `ci.yml` on `main` with an unexpired artifact of that name. `nightly-plan`
runs it once and outputs the run's id, so every job of a sweep reads the same record. Each gate job then fetches it
with `gh run download <id> -n mutation-catchers` (`continue-on-error: true`). That `gh` is on GitHub's runner image
is UNVERIFIED here. Since the cache is not used, eviction never touches the record, and a merge or a quiet week
cannot age it out.

**Who reads it.** Every gate run that has a map: the weekly sweep's shards, a branch sweep's shards, and a push gate
on `main` or on a pull request. Each passes it to `mutate.py` as `--catchers PATH`.

### 5.2 The steps for one mutant

`S` is the map's selection for the function, in map order. `P` is the record's ids for the function that are in `S`,
in map order: one to three tests, or none.

1. **No `P`** (no record, the function not in it, or none of its ids in `S`): the mutant runs exactly as today. The
   rest of these steps do not happen.
2. **The probe.** The mutant on disk with its sentinel. Only `P` runs, through `_run_suite`, with `--maxfail=3` and
   the selected limit `SuiteMap.selected_limit` computes for `P` (its tests' share of the map's run, never under 300 s,
   never over the full run's limit). A catch needs a named failure, exactly as a selected run's does: an exit code
   alone is not one.
3. **The probe's confirmation**, for a probe that named a failure, or ran away: the file restored, the same tests up to
   and including the last that failed, in the same order, no `--maxfail`, the same limit. Green, having rerun every
   test that failed: **`caught [probe N of M]`**, and nothing else runs for this mutant.
4. **Anything else goes to the usual selected run, then today's path.** That is a probe that passed, that was stopped
   at its limit before any failure, that named no failure, or whose confirmation failed or dropped a test. The
   selected run is `S`, in map order, `P` included: exactly the run a mutant has today, with its own confirmation, and
   the full suite after it as today. A probe whose confirmation failed lists its test under `SELECTION NOT
   INDEPENDENT`, as a selected run's does.

The tag `[probe N of M]` sits beside today's tags. The verb column is unchanged, so every existing reader still parses
the line. The closing tally gains a `probe` kind, with its count and seconds, and two counts: `probes that caught
nothing` (each one an extra run before the usual path) and `recorded catchers not selected`.

**No change to the progress plugin.** `P` runs in map order, which is collection order, as every selected run does
today. The first draft's reordering is not needed, so `wlx_suite_progress.py`, a `GLOBAL` file, is untouched.

### 5.3 Keyed, invalidated, and missing

- **Never refused for a tree.** The map is refused when its tree differs from this one, because its run is a
  baseline. The record is not a baseline: it only picks which of `S` run alone first, so an older tree's record is
  used as it is.
- **An id not in this mutant's `S` is never run.** A test renamed, deleted, re-parametrized, or no longer reaching the
  function is not in `S`, so it is not probed. A record can never add a test to what a mutant runs. Skipped ids are
  counted, never fatal.
- **A function the record does not hold** (new, renamed, a survivor last time, or judged only on a branch) has no
  probe.
- **No record** (none written yet, expired, a failed download, a file that does not parse): no mutant has a probe,
  which is today's run exactly, and the job prints `catchers: none; no probes` once. A record that does not parse is
  not an error, since it can only cost time.
- **The record's tree and run** are printed once a job (`catchers: from tree <12 hex>, run <id>`), so a log says what
  chose its probes.

### 5.4 What the probe can and cannot change

**What a probe catch guarantees** is what a quick catch guarantees, in the probe's order: a named test, from the map's
selection for this function, that failed with the mutant and then passed on the unbroken code, run in the same order
both times. Every outcome that is not such a catch takes the path a mutant takes today, through the same code, to the
same verdicts. So the probe cannot make a survivor, cannot make a `TIMED OUT` (a probe stopped before a failure falls
through), and cannot add a test that the map does not select. `--maxfail=3`, the limits, the confirmation, and the full
run are unchanged.

**What it can change: the leaky-test exception, made sharper.** The CI-time design §1 (the PI's "Accept, and look for
leaks") accepted that a quick catch is confirmed in the selected order, not the full order. A test whose catch the
full order masks (a test before it leaves state that hides the mutant) can be a quick catch of a mutant the full
suite would call a survivor. The probe confirms its catch in a shorter order still: the one to three probed tests and
nothing before them. So **the probe widens that accepted class, in one direction**: a test that catches only when
nothing ran before it. Three things bound it:

- **A probed test is not just any test.** It failed under this function's mutant in last sweep's longer run (the
  selected order, or the full suite). A test that catches only in isolation would not have been recorded, unless it
  failed there too.
- **It is looked for.** `QUICK AND FULL DISAGREE` still compares runs whenever a mutant falls through to the full
  suite. A probe catch skips both later runs, so nothing is compared for it. So the weekly sweep checks a sample: for
  one mutant in twenty with a probe catch, chosen by a hash of the function's name so the choice is deterministic,
  the usual selected run also runs after the confirmed probe. A test that failed in the probe and passed there is
  listed under a new `PROBE AND SELECTED DISAGREE`. It is a listing, never a verdict change, and XC-556 reads it with
  the rest. The one-in-twenty rate is an engineering call, and it costs about one selected run in twenty probe
  catches.
- **A test that fails alone, unmutated**, needs its neighbors' state. Its confirmation fails, so it is listed under
  `SELECTION NOT INDEPENDENT` and the mutant takes the usual path. That is the order-dependent test today's design
  already catches.

**What the probe cannot change:** which tests a mutant may run, the full suite's verdicts, or how a survivor is found.
Under the probe a survivor still runs its probe, the selected run and the full suite, all of which passed.

### 5.5 What it can save: a ceiling, predicted, not measured

From §2's table, assuming every probed test fails again, and that a probe costs what a run that failed its first three
tests cost (median 5.6 s). Neither assumption is measured.

- **Selected runs replaced by a probe:** the 1,178 three-failure mutants that ran passing tests first (31.1 h) and the
  369 one- and two-failure mutants (15.0 h): 46.1 h of selected runs, against about 2.4 h of probes for the same 1,547
  mutants. So at most about 44 h saved.
- **Confirmations:** a probe's confirmation reruns only the probed tests. That is part of the 40-odd hours the
  tallies count beyond the verdict lines (§2). This log cannot say how much of it is confirmation.
- **The 1,241 mutants that already failed their first three tests** gain nothing: the probe is about as long as the
  run it replaces.
- **What the probe costs:** a probe that catches nothing is one extra short run before the usual path. The sampled
  leak check (§5.4) adds one selected run in twenty probe catches.
- **Not touched:** the full runs (5.3 h tallied for 11), the map (3,081 s), each shard's restored suite (21 to 28
  min), setup, and any function with no record.

That is the most A could save, in test time, before misses and runner speed. **No saving is claimed until §5.7's
script has read a weekly sweep under it.**

### 5.6 Its tests (the first of §12's)

- **3a. An order-dependent probed test.** A test that fails alone on the unbroken code: the probe's confirmation
  fails, the test is listed, and the usual selected run follows. When nothing else catches the mutant, it reads
  `SURVIVED`. This is the test the probe's soundness rests on.
- **3b. A recorded catcher that no longer catches.** The probe passes, and the mutant then runs the selected run and
  the full suite exactly as a mutant with no record does: the same verdict, the same tag, and `_run_suite` called once
  more.
- **3c. A recorded id outside `S`** is never run, and is counted.
- **3d. A confirmed probe catch** runs neither the selected run nor the full suite (counted at `_run_suite`), and reads
  `[probe N of M]`.
- **3e. The sampled check.** For a sampled function, the selected run follows the confirmed probe, and a test that
  disagrees is listed under `PROBE AND SELECTED DISAGREE`, with the verdict still the probe's catch.

### 5.7 How the saving is measured

A new script, `tools/catcher_saving.py BEFORE_RUN AFTER_RUN`, reads two sweeps through the jobs API (one job's log at
a time, never `gh run view --log`), with one parser for both, so the two are read alike:

- each verdict line: function, kind (`probe` included), failed, errors, passed, and seconds;
- each module's closing tally;
- each shard's restored-suite seconds, to put runners on one scale (`ci.yml` cites runners up to 1.8 times apart);
- from the AFTER run's parts: for each mutant, whether it had a probe, and whether the probe caught.

It prints, per mutant and in total, normalized by each shard's restored suite: selected and probe seconds, tallied
seconds, passing and failing tests run, and the probe's hit rate. It prints them for every function and again for the
functions whose module file is byte-identical between the two trees (`git diff --quiet TREE1 TREE2 --
wl_xcon/<module>.py`). **It defines what it counts**, so §2's two readings (3,898 against 7,801 failing) are settled
by it, not by either of us. The baseline is sweep 50622833657. The AFTER run is the first weekly full sweep that had a
record. Results go in `docs/measurements/github-actions/<date>-catchers-first/`, with a README saying how they were
made (as `../2026-12-06-ci-usage/` does). A comment, a document or a commit message may claim A's saving only from
that folder.

## 6. B: the merge sweep covers the branch

### 6.1 What a branch's sweep takes

The pre-merge hand dispatch (`gh workflow run ci.yml --ref <branch>`) now sweeps a list of functions the run computes
once, in a new job, `sweep-plan`. **Base** is the merge-base of `origin/main` and the branch tip, pinned by
`nightly-plan` as a SHA so every job reads the same one. The diff is `git diff --no-renames base...tip`, as
`changed_files` reads it today. **The tip's map** is the run's own (`mutation-map`, as today). **The base's map** is
new (§6.2).

| What the branch changed | What is swept |
|---|---|
| **a shared file**: a `GLOBAL` path (`tests/conftest.py`, the shared test helpers `GLOBAL` lists, `pyproject.toml`, `.github/workflows/ci.yml`, `tools/mutate.py`, `tools/mutation_gate.py`, the progress plugin and its `coverage.ini`), or anything under `tasks/` | **the full sweep** (the controller's call, 2026-12-20; it is what `select` does today without `--changed-only`) |
| a wl-xtasks branch named like ours (the `xtasks` step used it) | **the full sweep**: our tests read its tasks, and its changes are in no diff of ours |
| a `wl_xcon/<m>.py` function's lines, on either side | that function (`touched_functions`, both sides, as `narrow` does for a push) |
| a `wl_xcon/<m>.py` line outside every function (a constant, an import, a class attribute) | **the whole module** (closes, for branch sweeps, the gap XC-632 names for pushes) |
| a test, in any `tests/**/test_*.py`, changed or deleted | every function, in **any** module, that the test reached in the base's map, plus what it reaches in the tip's map |
| a whole test file deleted | every test the base's map has in it, as above |
| a test file's lines outside any named test (a helper, a fixture, an import, data) | every test in that file, as above |
| a pre-existing test that reached nothing in the base's map, in a file named for a module (`test_<m>.py`) | the whole module `m` (a test the map cannot see into, such as one that reads source) |
| a test support file under `tests/` not in `GLOBAL` (`_pipeline.py`, `fixtures/...`) | every test in each test file that imports it (by `ast`) or names it in a string constant (by `ast`), as above; **no such file found: the full sweep** |
| a function that lost a covering test that still exists (its id reached it in the base's map and does not in the tip's) | that function |
| a function new on the branch | itself (its lines are changed lines) |
| a source or test file that moved, git cannot diff, or source that does not parse | as `narrow` today: the module whole; for a test file, every function its tests reached on either side |
| a base's map that could not be built | **the full sweep** |

A test new on the branch adds nothing, since a new test can only catch more. The rules read code with `ast` and
diffs with git, never with patterns over text (CLAUDE.md: "A tool that reasons about code asks the parser").

**The plan is printed one function a line**, each with its reason, and ends with a closing line:
`sweep plan: N function(s) in M module(s), base <sha>` or `sweep plan: the full sweep, because <why>`. It writes
`plan.json`, uploaded as an artifact. Every shard downloads it and cuts it by time, 42 ways, with the same weights as
the full sweep (`--targets plan.json --shard K/42 --by-time`), so all 42 shards cut one list. Most shards of a small
branch are empty. An empty shard ends after its setup, about a minute in §2's log, and prints the gate's closing
line.

### 6.2 The base's map

A new job, `mutation-map-base`, runs on `workflow_dispatch` only, beside `mutation-map`. It checks out the base SHA,
with wl-xpreproc's and wl-xtasks' **`main`** as `nightly-plan` pinned them (the base is `main`'s, so its neighbors
are). It runs `mutate.py --build-map --reach-only`, which records reach exactly as a map does but **keeps the map when
the run is red**: it prints the red tests and marks the file `reach_only: true`. `load_map` and `given_map` refuse
such a map as anyone's baseline, so it can only feed the plan. Its cache key is
`mutation-map-reach-<base tree>-<preproc>-<xtasks>`, looked up first. It is built only when missing. It is skipped
when the plan is a full sweep for a reason the diff alone gives (a shared file, a paired wl-xtasks branch).

### 6.3 The workflow, in order

`workflow_dispatch` gains one input, `scope`: `branch` (the default) or `full`. `full` is today's sweep. On `main`, a
full dispatch also writes the catcher record (§5.1). A dispatch on `main` with `scope: branch` has an empty diff, and
its plan says so and suggests `full`.

1. `nightly-plan`: as today, plus `base` (the merge-base SHA), `weekly` (§6.5), `scope`, and the catcher record's run.
2. `mutation-map` (the tip, as today) and, on a branch dispatch, `mutation-map-base`.
3. `sweep-plan` (dispatch, `scope: branch`): the plan, as above.
4. `mutation-full`: 42 shards, `max-parallel: 42`, as today (since `sweep-weights`, §9). On a branch sweep they cut `plan.json`. On the weekly
   sweep or `scope: full`, `--all`, as today.
5. `mutation-full-passed`: named by what passed. A **full** sweep's pass keeps today's name,
   `mutation-full-passed-<tree>-<preproc>-<xtasks>`. A **branch** sweep's pass is named
   `mutation-branch-passed-<tree>-<preproc>-<xtasks>`. `tools/sweep_passed.py` looks for the first name only, so a
   branch's partial sweep can never skip a full one.
6. `sweep-report` (§8.2), on every sweep, whatever the shards' results.

### 6.4 The PI's standing rules, kept

- **One hand sweep per branch, pre-merge** (2026-12-07). Unchanged. It is now the branch's sweep, or the full sweep
  when a shared file changed.
- **No mutation on a branch's pushes** (2026-12-08). Unchanged: the `mutation` job's `if:` is untouched.
- **Superseded pushes cancelled, sweeps never** (2026-12-06). Unchanged: the concurrency group is untouched, and the
  new jobs live inside the dispatch's or the schedule's run.
- **60 jobs org-wide; the sweep 36 and a push 12** (2026-12-08), **the sweep 42 since 2026-12-21** (the PI, "42
  parts", §9). `mutation-full` keeps `max-parallel: 42` and `mutation` 12. The two map jobs and the plan run before the shards, never beside them. The push suite's split adds
  test jobs beside a push's 12 (§7.2 counts them).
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

**What still runs every night:** the `test` job on every version of the list (§7.3), against the neighbors' `main`.
That is how a neighbor's drift reaches our suite within a day. Also `nightly-plan`, and `mutation-map`, which keeps
`main`'s map current for pushes. It builds only when `main`'s tree or a neighbor head changed, and is otherwise a
lookup.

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
- `b.f`'s mutant became uncatchable through a change elsewhere that left its reach intact. A helper's assertion
  loosened in a shared file is not this case: that is a full sweep.

## 7. C: lighter push checks

### 7.1 One Python version a push

On every `push`, `main` included, and on `pull_request`, the `test` job runs one Python version: the **push version**.
On `schedule` and `workflow_dispatch` it runs every version in the list. **The versions are one list**, written once in
the workflow, and the push version is named once beside it. A test holds the push version to being in the list, and
holds the list to appearing once (§12). The mutation jobs keep their own single pin, 3.13, as now.

**Every merge is still tested on every version** before it lands, by the pre-merge dispatch's `test` job. What the
other versions see later is the merge commit's own tree, where it differs from the tip that was swept: within a night.

### 7.2 The push suite, split four ways

**Four jobs** (the PI: "Split across 2-4 jobs"; four is this design's call). The `test` job's matrix becomes
`python × part`, with `part: [1, 2, 3, 4]`, and each part runs `pytest -q <its files>` with the same environment as
today (`WLX_REQUIRE_PREPROC`, `WLX_REQUIRE_XTASKS`, `WLX_REQUIRE_BROWSER`, `WLX_REQUIRE_DISPLAY: protocol`). Setup
(checkouts, pip, Playwright, the `display/` build and its cargo tests) runs in each part: about 1.5 min in §2's log.
The cargo tests run in part 1 only.

**How the split is made.** A new `tools/suite_split.py --part K/4` assigns **whole test files** to parts, never single
tests, so a module's fixtures and its order stay together, as they are in today's one process. It weighs each
`tests/**/test_*.py` file by its measured seconds and assigns them longest first, each to the lightest part so far,
ties broken by path. That is deterministic, so every part computes the same assignment and runs only its own. A file
it has no weight for (new since the weights) is weighed at the median and printed. **No file can be in no part**: the
assignment covers every file pytest would collect under `testpaths = ["tests"]`, and a test (§12) fails if a file is
missing or doubled. The plan prints every part's files and predicted seconds, one file a line.

**How it is kept balanced.** The first weights are the per-test times the coverage map already records (`took`,
summed by file; the map run is under coverage, so they are relative, not absolute), committed as
`docs/measurements/github-actions/<date>-suite-split/files.json` with a README saying how they were made. Each part
writes its own per-file seconds as an artifact (`--durations=0` or a JUnit file, the builder's choice), and
`tools/suite_split.py --weigh RUN` rebuilds the file from a nightly's parts. Each part prints its predicted and
actual seconds. A part more than 25% from its share is the sign to weigh again, as the by-time cut's shards are.

**What it should take: a prediction, not measured.** 2,324 s of pytest over four parts is about 9.7 min each if
perfectly balanced, plus about 1.5 min of setup and each part's own collection. The first push under it measures it.

**The organization's slots** (the 60 of the Team plan, cited in `ci.yml`, read 2026-12-08):

| Run | Jobs at once, today | After this build |
|---|---:|---:|
| A branch's push | 1 test | 4 test |
| A push to `main` | 3 test + up to 12 mutation | 4 test (one version) + up to 12 mutation |
| The nightly's `test` | 3 | 4 (one version) |
| A sweep's shards (weekly or dispatch) | 42 | 42 |

The PI's 42 (36 until 2026-12-21, §9) and 12 are the mutation jobs' caps, and this build does not change them. A
weekly sweep and a branch's push together ask for 42 + 4 = 46 of the 60. With a push to `main` beside them too, 42 +
16 + 4 = 62, two past the 60 (it was 56 at 36 shards); what becomes of jobs past the limit is UNVERIFIED on the Team
plan (`ci.yml`'s `concurrency` comment). A sweep's own `test` parts finish before its shards
start (§2: the map alone took 51 min, and the parts are predicted at about 12 min). As today, a weekly sweep and a
hand dispatch's shards together ask for 84, more than the 60 (`ci.yml`'s `concurrency` comment says what is known of
that).

### 7.3 Which versions: 3.13 only

**The lab's ruling, final on 2026-12-20** (lab rule, wl-orchestrator `fa9f4d2`, relayed by the controller): wl-xcon
runs Python 3.13 only, and PsychoPy is a V1-only tool in its own environment. So **the list is `["3.13"]` and the
push version is 3.13.** Every event runs the same four parts, and the nightly's other versions (3.11 and 3.12) are
dropped. The mutation jobs already pin 3.13.

**The branch `python-313` lands the change itself**: the list, `requires-python`, `wl.yaml`, and whatever else the
ruling moves. This build's C keeps the single-list form (§7.1), so a later version is again one edit to the list and
the push version. Two earlier relays of the ruling (3.12 and 3.13; then 3.13 only, pending a check of PsychoPy) are
in the brainstorm notes and are superseded.

## 8. A shard that would pass six hours: prevented, then reported

GitHub stops a job at 360 minutes when `timeout-minutes` is not set (the `mutation` job's comment, read 2026-09-27).
The four sweeps before this design ended with shards cancelled there (brainstorm notes; XC-754). A cancelled shard
prints no closing line and names nothing it did not judge.

### 8.1 Prevented

- **The cut, re-timed first** (§9): the weights the shards are cut by, taken again from §2's sweep.
- **A deadline the gate keeps itself.** The first step of each mutation job writes the job's start time to
  `GITHUB_ENV`. The gate turns it into a deadline: the job's start plus 360 min, less a reserve for the restored suite
  (0.6 map-runs of the given map's seconds, against the 0.53 the by-time formula uses and the 21 to 28 min §2
  measured), less 15 min. On §2's map that is about 314 min. A prediction, from one log.
- `mutate.py --deadline EPOCH`. Before each mutant: past the deadline, it judges no more, and names each function it
  did not reach as `NOT JUDGED (out of time)`. During a mutant, every suite's timeout is the smaller of its own limit
  and the time left. A run stopped by the deadline **before any failure** is `NOT JUDGED`, never `TIMED OUT`, since
  the limit that stopped it was the job's and not the mutant's. One stopped after a failure is judged as XC-275
  judges any stopped run (a named failure, then the confirmation for a probe or a selected run).
- The gate then runs the restored suite as always, and ends `MUTATION GATE FAILED: out of time, N function(s) not
  judged`, the functions one a line. The job is **red, not cancelled**, and the sweep is not a pass
  (`mutation-full-passed` needs every shard green).

### 8.2 Reported: `sweep-report`

A new job after `mutation-full`, `if: always()` whenever the sweep ran. It downloads each shard's part (the record
lines of §5.1, plus the shard's closing status, its tallies, and its `SELECTION NOT INDEPENDENT`, `QUICK AND FULL
DISAGREE` and `PROBE AND SELECTED DISAGREE` lists), and prints one line a shard: `passed`, `FAILED`, `OUT OF TIME (N
not judged)`, or **`NO CLOSING LINE`** for a shard whose part is missing (cancelled or lost, whatever the reason). For
each of the last kind it lists that shard's planned functions, from the plan, so nothing it held goes unnamed. It
merges and uploads the record (a full sweep on `main` only, §5.1), gives the leak lists once for the run, and on a
branch dispatch names `main`'s last weekly sweep: its run, date and result. It fails when any shard is not `passed`.
Its last line is its closing line: `sweep report: 42 of 42 shards closed, J judged, U not judged: passed` (or
`FAILED`).

**Who is told** (the controller's call, 2026-12-20). A red weekly sweep is a red run, which the next session reads:
the build adds to CHECKPOINT's working rules that a session starts by reading the newest weekly sweep's
`sweep-report`, after the backlog. No GitHub issue is opened. Whether GitHub notifies anyone of a failed scheduled
run, and whom, is UNVERIFIED and is not relied on.

## 9. XC-754 first: the shards re-timed on their own branch

**The controller's call** (2026-12-20). The re-timing is not left for after A. It lands first, as its own small
branch, `sweep-weights`, because this build's own pre-merge sweep changes shared files (`ci.yml`, `tools/mutate.py`,
`tools/mutation_gate.py`) and so is a full sweep (§6.1). Cut by today's weights, shard 18 would be cut off again, and
this build could not show a clean sweep.

**What `sweep-weights` does.** It takes new weights from sweep 50622833657's measured per-function times, so the 643
functions the 2026-12-06 weights lack are weighed by measurement. That needs XC-629's calibration first. Since
2026-12-07 a shard builds no map, so `tools/sweep_weights.py` has no `map: ... built in Ns` line to divide by. The
branch calibrates each shard by its own restored suite instead, which every shard that closed printed. That is the
first of XC-629's two options, and it closes XC-629. Shard 18 printed no restored suite. Its 227 judged functions are
scaled by the median of the other 35 shards' restored suites, and its 30 unjudged functions are estimated by
`estimates.json`'s rule. Both are marked in the weights' README. The 4-hour bound
`tests/test_mutation_gate.py` holds the heaviest predicted shard to stays. Its own pre-merge sweep is a full sweep, and
it is the first test of the new weights. **The shard count moved to 42** (the PI, 2026-12-21, "42 parts"; to revisit
downward once the probe lands): by the new weights the heaviest of 36 shards was predicted at 4.64 h, and even an exact
split at 4.13 h; at 42 the heaviest is predicted at 3.83 h (the weights' README,
`docs/measurements/github-actions/2026-12-20-sweep-weights/`).

**A changes these times again.** The probe shortens most catches, unevenly (§5.5), so the weights are taken once more
from the first weekly sweep under A (XC-844).

**The order of the branches:**

1. **`sweep-weights`** (XC-754, XC-629): its review, its full pre-merge sweep, and the merge on the PI's yes.
2. **This build**, `ci-time-2`, from `main` after that merge: A, B, C, the deadline and the report. Its pre-merge
   sweep is a full sweep, cut by the new weights.
3. **After it merges:** a full-scope dispatch on `main`, which writes the first catcher record (§5.1). Then the first
   weekly sweep probes with it, and is the AFTER run of §5.7 and the source of XC-844's weights.

The Python ruling (§7.3) lands on its own branch, `python-313`, in any order with these.

## 10. What the PI reads at a merge

Today: the sweep's 42 shard logs, each read to its closing line, and their leak lists. After this build, in order:

1. **The plan** (`sweep-plan`'s log): the base, and every function swept and why, one a line, or "the full sweep,
   because ...". This is what was checked. A function absent from it was not.
2. **The report** (`sweep-report`): one line a shard, the leak lists once, and `main`'s last weekly sweep.
3. **Each shard that held a function**, read to its closing line. **The rule stays: a shard is read only if its log
   ends with the gate's closing line** (`mutation gate passed: ...` or `MUTATION GATE FAILED: ...`). An empty shard
   prints the passed line too, with `0 function(s)`. The report's `NO CLOSING LINE` names a shard that cannot be read.
   Every list the gate, the plan and the split print is one item a line, so no line nears the 64 KiB at which `gh run
   view --log` cuts.
4. **The four `test` parts**, each to pytest's last line (`N passed`, none failed), on every version the dispatch ran.
5. **The welfare diff** (`tools/welfare_diff.py`), as today.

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
in §2, one run), plus the time until a session reads it.** Under the nightly it was a day. What does not slip:
anything a branch changed in `wl_xcon/` or in a test, any shared file or `tasks/` (a full sweep), and the suite going
red on any version (the nightly `test` job).

**A, the probe,** checks nothing it does not confirm, but widens one accepted class: a test that catches only with
nothing before it (§5.4). The sampled check looks for it, one probe catch in twenty. More `SELECTION NOT INDEPENDENT`
entries may appear as order-dependent tests run alone. The saving may be below §5.5's ceiling, and a probe that
catches nothing costs a short run.

**C** checks one version, 3.13, on every event (§7.3), so a push is checked as the nightly is. Python 3.11 and 3.12
are no longer checked anywhere, by the lab's ruling. **The split** runs each file in a process with only its part's other
files, where today all files share one process. A test that passes only after some other file's test (state leaking
between files) can fail in a part. That is a real order dependency, and a red push names it. A file left out of every
part would be a silent gap, and §12's test is what rules it out.

**The rules of §6.1 are new code that decides what is checked.** A rule that selects too little reads as a green sweep.
So each rule has a test that fails when the rule is removed (§12), and the plan prints its reasons, so a reader can see
what was left out. The lost-reach rule is new and may be noisy where coverage varies from run to run. The first branch
sweeps' plans show its size (XC-843).

**Deadlines.** §8.1's reserve comes from one log, so a shard can still run past 360 min if one mutant outlasts its
cut-down limit. `sweep-report` names that shard, so it is never silent.

## 12. What the build changes, and its tests

Files (the build, `ci-time-2`; §9 has `sweep-weights`):

- `tools/mutate.py`: `--catchers`, `--record`, `--deadline`; the probe and its tag, tally and sampled check;
  `--build-map --reach-only`; `NOT JUDGED`. `read_map`, `load_map` and `given_map` refuse a `reach_only` map as a
  baseline.
- `tools/mutation_gate.py`: the branch plan (`--branch --base SHA --base-map PATH --map PATH --plan-out PATH`), the
  §6.1 rules beside `narrow`, `--targets PATH`, the deadline, one closing line on every exit path (an empty shard
  included), lists one item a line, and `--record` and `--catchers` passed through.
- `tools/sweep_report.py` (new): merge the parts, write the record, print the report.
- `tools/catcher_record.py` (new): find the newest record's run (§5.1).
- `tools/catcher_saving.py` (new): §5.7.
- `tools/suite_split.py` (new): §7.2, with its first weights under `docs/measurements/github-actions/`.
- `tools/sweep_passed.py`: the window to 8 days.
- `.github/workflows/ci.yml`: `scope`, `base`, `weekly` and the record's run in `nightly-plan`; `mutation-map-base`;
  `sweep-plan`; the shards' `--targets` or `--all`, `--catchers`, `--record` and the start-time step; the pass names;
  `sweep-report`; the `test` job's one list, push version and four parts. Each comment that says "nightly" of the full
  sweep is rewritten to say what is true.
- Untouched: `tools/suite_progress/wlx_suite_progress.py` and its `coverage.ini` (§5.2).
- No new Python dependency. Two GitHub actions newly used, `actions/upload-artifact` and `actions/download-artifact`:
  their current majors, that they run on Node 24 (XC-403), the retention limit, and `gh run download` on the runner
  are read from their primary sources at build time and cited there. UNVERIFIED here.
- Nothing welfare-listed changes. `tools/welfare_diff.py` reads `nothing to read` at every commit.

Tests use toy suites and toy trees in `tmp_path`, as `tests/test_mutate.py` and `tests/test_mutation_gate.py` already
do. **Nothing runs `mutate.py` or `mutation_gate.py` on this repository.**

1. With no record, or one that does not parse, every mutant runs exactly as today (the progress file's start lines and
   `_run_suite`'s call count match a run without `--catchers`).
2. `--record` writes full ids for a probe catch, a quick catch and a full-run catch, and nothing for a survivor, and a
   killed run keeps the lines it wrote.
3. The probe, as §5.6 gives it: 3a (an order-dependent probed test, ending `SURVIVED` when nothing else catches it),
   3b, 3c, 3d and 3e.
4. Each §6.1 row, end to end on a toy repository with two commits and two maps: a deleted test that was a function's
   only cover puts that function in the plan, and the toy sweep of the tip reads `SURVIVED`. Also: a module-level
   change takes the module, a changed helper takes its importers' tests, an unreferenced helper takes the full sweep,
   and each shared file and `tasks/` takes the full sweep.
5. A `reach_only` map built from a red run is written, and is refused as a baseline by `load_map` and `given_map`.
6. The deadline: a toy sweep with a deadline inside its second mutant reads `NOT JUDGED` for the rest, runs the
   restored suite, and ends with the out-of-time closing line. A deadline stop after a failure is judged as a stop
   after a failure.
7. `sweep_report.py`: a missing part reads `NO CLOSING LINE` and lists that shard's planned functions. The merge
   replaces judged entries and keeps the rest. Only a full sweep on `main` uploads the record.
8. `suite_split.py`: every `tests/**/test_*.py` file is in exactly one of the four parts, for the real tree and for a
   toy tree with a new, unweighed file. The assignment is the same however the files are listed.
9. `ci.yml`, read with PyYAML as `tests/test_mutation_gate.py` does today: the version list appears once and holds the
   push version; the matrix per event; four parts; the `weekly` gate on `mutation-full`; `max-parallel` 42 and 12
   unchanged; a branch pass's name that `sweep_passed` cannot match; `sweep-report`'s `always()`; the `mutation` job's
   `if:` unchanged.
10. `catcher_saving.py` on two committed log excerpts gives the counts its README defines.

Each new test is shown to fail against a hand-broken copy of the code it checks, in a scratch copy of the tree, never
in the worktree (CLAUDE.md, "Prove a test can fail"; the CI-time plan's sabotage block). `N failed` on its assertion
counts. `N errors`, a collection error or a `SyntaxError` is the break not landing.

## 13. Docs in the same commits

- `ci.yml`'s comments; `tools/mutation_gate.py`'s docstring ("The full sweep still runs nightly", and "What this can
  miss", which now names the base map and the weekly sweep); `tools/mutate.py`'s docstring, for the record, the probe
  and the deadline.
- The CI-time design: one line at its top pointing here for §11.4's and §11.5's "the nightly", once this is approved.
- `docs/CHECKPOINT.md`'s CI row, and the session-start rule of §8.2.
- `docs/pitfalls.md`: "A branch's sweep is not the full sweep. What it cannot see is in its design's §11, and the
  weekly sweep is the only check of it."
- `docs/measurements/github-actions/<date>-suite-split/` with the first weights, and
  `<date>-catchers-first/` when §5.7 is run.

## 14. Backlog

- **XC-754** is done first, on `sweep-weights` (§9). It closes XC-629 too.
- **XC-557** stays open. It could order the selected run that follows a probe that caught nothing (§4).
- **XC-632** stays open for pushes. Branch sweeps take the module (§6.1).
- New, from XC-840..849: XC-840, a dispatch input to sweep a named list of functions, for an out-of-time shard's
  remainder; XC-841, read A's saving with `tools/catcher_saving.py`; XC-842, read B's and C's job-hours with
  `tools/ci_usage.py` for the four weeks after the merge, against `2026-12-06-ci-usage/`; XC-843, read the lost-reach
  rule's size in the first branch sweeps' plans; XC-844, weigh the shards again from the first weekly sweep under the
  probe.

## 15. Calls made without asking (engineering calls, not the PI's)

From the controller (brainstorm notes, 2026-12-20): `MUTANT_MAXFAIL` stays 3; nightly is the test suite on every
version and weekly the full sweep; A's saving measured before it is claimed; the shards re-timed first, on their own
branch; a full dispatch on `main` may write the catcher record, and the record is kept beyond the cache's eviction;
shared files force a full pre-merge sweep; a red weekly sweep is a red run the next session reads, with no issue.

This design's:

1. The record is an artifact kept 35 days, found by the API, written only by a full sweep on `main`.
2. The probe runs in map order, and the progress plugin is untouched.
3. A probe whose confirmation fails goes to the usual selected run, not straight to the full suite.
4. One probe catch in twenty is checked against the usual selected run (`PROBE AND SELECTED DISAGREE`).
5. A record is never refused for its tree, and a missing one means no probes.
6. The base's map is built in the sweep (`--reach-only`), not borrowed from `main`'s nightly.
7. A module-level change takes the whole module on a branch sweep, and a test with no reach takes its named module.
8. A helper under `tests/` takes its referencing files' tests, or the full sweep when none is found.
9. A paired wl-xtasks branch takes the full sweep.
10. The lost-reach rule (§6.1).
11. One `scope` input on dispatch.
12. 42 shards for a branch sweep, most of them empty, rather than a matrix sized to the plan.
13. The weekly sweep on Wednesday, 03:17 UTC, by a weekday check under the one existing cron line, and
    `sweep_passed`'s window at 8 days.
14. The push suite in four parts, by whole file, weighed longest-first, the cargo tests in part 1.
15. C covers `main`'s pushes and pull requests; the dispatch keeps every version.
16. The deadline's reserve (0.6 map-runs plus 15 min) and `NOT JUDGED` as a verdict distinct from `TIMED OUT`.
17. On `sweep-weights`: each shard calibrated by its own restored suite, and shard 18 by the median of the others'.

## 16. Still open with the PI or the owner

- **The approval of this design.** Nothing else here waits on the PI. The Python version is settled (§7.3) and lands on
  `python-313`.
