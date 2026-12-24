# CI time: likely tests first, a cap on machines, quiet nights skipped

**Status: approved by the PI, 2026-11-21** (in the UI). His three answers are in §3 as he gave them, and
they bind. It is built right after the console build merges, as its own small build cut from `main`
(the PI: "Right after the merge"), on the branch `ci-time`.

**Provenance.** The recon was read-only, in the `console-build-2026-11-17` worktree. Nothing in this
design was run locally. Every number below comes from the CI logs cited with it, or is marked as an
estimate. Versions and behavior of coverage.py and GitHub Actions were read from their documentation
on 2026-11-21. Where a fact matters and was not checked against a primary source, it is marked
UNVERIFIED.

## 1. Intent

The mutation check is 99% of CI: 1,396 runner-hours in 7 days. On 2026-11-21 the PI chose three fixes.
This design says how each one is built without making any verdict less strict. A verdict of `caught`
must still mean that a test failed under the mutant and would also have failed in the full suite as it
runs today.

**Amended 2026-11-22** (the whole-build review's I1; the PI, asked in the UI: "Accept, and look for
leaks"). The build guarantees less than the sentence above. A quick catch fails with the mutant and
passes without it, in the same selected order. A test whose catch the full order masks (a test before
it leaves state that hides the mutant) is a leaky test, which the full suite would not flag either,
and through one a quick catch can be a mutant the full suite would call `SURVIVED`. The PI accepted
that and asked to look for leaks: whenever a mutant falls through to the full run, each selected
test's result in the selected run is compared with its result in the full run, and a test whose
results disagree is listed under `QUICK AND FULL DISAGREE`, with a count in the closing tally. It is
a listing, never a verdict change, and it costs no extra run. §6's "the map's accuracy can only change
speed" holds except in that case.

## 2. What the logs say (run 44746169158, 5 of its 36 successful shards: 1, 9, 14, 26, 27)

- **The unmutated runs cost more than expected.** Each shard runs one baseline and one restored suite
  for every module it touches. That is 4-10 runs a job, 641-810 s each, 6,474 passed and 179 skipped.
  It adds up to 0.84-1.88 h a job (mean 1.29 h), about 30% of each job. Fix 1 alone does not touch
  them. Q2 (§3) does.
- **Mutants:** 53-54 a job, mean 137-333 s, median 15-171 s. The slowest are caught by only 1 or 2
  failures, so `--maxfail=3` never trips and they run the whole suite (11-13.5 min). Fix 1 speeds up
  these mutants the most.
- **Wall time:** the jobs already queue. Shards started between 20:10 and 05:41, and the run took
  about 22 h from start to finish.

## 3. The PI's decisions (2026-11-21, in the UI)

Each question changed what gets built. They were put to him in plain terms. His answers, as he gave
them:

- **Q1.** When the quick run catches a mutant, should we re-run those same tests on the unbroken code
  before calling it caught? Without the re-run, a test that fails only when its neighbors are skipped
  would count as a catch for every mutant that selects it. The re-run costs about 10-40 s a mutant,
  roughly 5-20 h a sweep (an estimate). Options: confirm / trust the quick run.
  **The PI: "Confirm each catch".** A selected-run catch is re-run on the unbroken code before it is
  called caught.
- **Q2.** Should each machine run the unbroken suite once, with the coverage run serving as that run,
  plus one restored run at the end, instead of twice for every module it touches? Verdicts are
  unchanged. The estimate is a saving of about 40 h a sweep, about a third of what remains. Options:
  yes in this build / later, as a backlog line.
  **The PI: "In this build".** One unbroken run per job, which doubles as the coverage map, plus one
  restored run, instead of two per module.
- **Q3.** Should a "quiet" night also require wl-xtasks and wl-preproc to be unchanged, since their
  task files and readers feed our tests? Options: our `main` only / all three.
  **The PI: "All three unchanged".** A quiet night is skipped only when our `main`, wl-xtasks and
  wl-preproc are all unchanged since the last fully passing nightly.

## 4. Fix 1: likely tests first (`tools/mutate.py`, its plugin, `tools/mutation_gate.py`)

### 4.1 The map

The map is built once per job, before any mutant. `mutate.py --build-map PATH` runs the whole suite
once under coverage.py:
`python -m coverage run --rcfile=tools/suite_progress/coverage.ini -m pytest <SUITE_ARGV>`.
The run goes through `_run_suite`, so `WLX_SUITE_PROGRESS` is set. The welfare-manifest test needs that
variable to judge a sweep's file by its original text. The rcfile sets:

- `core = ctrace`, written out explicitly. The coverage docs say "the sysmon core does not yet support
  plugins, dynamic contexts..." (config page, read 2026-11-21). ctrace is the default on 3.13, but
  pinning it means a later Python cannot change that.
- `source = wl_xcon`, so only the package is measured.
- `patch = subprocess`, which is new in coverage 7.10.
- `context = ${WLX_COV_CONTEXT-}`. The config page documents this `${VAR-default}` substitution.

The existing progress plugin gets one more duty, inert unless coverage is running. When each test
starts (`pytest_runtest_logstart`), it calls `coverage.Coverage.current().switch_context(nodeid)` and
sets `os.environ["WLX_COV_CONTEXT"] = nodeid`. When the test finishes, it switches back to `""`.

- A test's setup, call and teardown are filed under its pytest node id, parametrization included.
  coverage's own `dynamic_context = test_function` records "a function whose name starts with test",
  not a node id.
- A child Python process started during the test inherits the variable, and `patch = subprocess`
  starts coverage in it (subprocess page, read 2026-11-21). So the child's lines carry the same id, as
  a static context. That the child resolves `${WLX_COV_CONTEXT-}` from its own environment, rather
  than receiving the parent's resolved setting, is UNVERIFIED; §6's test 4 is what settles it, and if
  it does not hold, children go unmapped, which costs only speed.
- Import-time and collection-time code falls in the `""` context.

The data is then combined. For each target, the map holds the union of contexts over the executed
lines of the target's bodies: every definition of the name, from its first body statement to
`end_lineno`, read with `ast` (the `def` and decorator lines run at import). It reads them with
`CoverageData.contexts_by_lineno` (data API, added in 5.0). Only labels that exactly equal a node id
the progress file saw count as tests. Anything else (`""`, a `|`-joined label, a child that lost its
environment) is counted and printed, but selects nothing.

The map is JSON: test ids, per-function test lists, and a hash of every `wl_xcon/` and `tests/` file.
`mutate.py --map PATH` refuses a map whose hash does not match the tree.

**Cost:** one full suite under coverage, about 1.5-3x a plain run, so roughly 17-34 min a job. That
range is UNVERIFIED (the coverage docs give no overhead figure). The map's log line prints its time,
and the first nightly measures it.

### 4.2 Per job (Q2)

The map's run is the job's baseline: it must be green, and the progress plugin must have recorded its
tests, exactly as each module's baseline must be today. The `mutate.py` calls that follow take their
baseline from the map and run no baseline or restored suite of their own. One restored suite runs at
the end of the job. Verdicts are unchanged.

### 4.3 Per mutant, with `--map`

Without `--map`, mutate behaves exactly as today. The gate always passes it when it built a map
(§4.5).

1. INERT and SKIPPED are decided before any suite runs, as today.
2. **No test recorded** (the selection is empty): run the full suite as today, tagged `[full: no test
   in the map]`. This covers code that runs only at import or only in an unmeasured child.
3. **Selected run.** The mutant is on disk with the sentinel, through `_run_suite`, with the same
   `limit` and `--maxfail=3`. The selected test files are positional arguments, so only those are
   collected. The ids go to the plugin in a file named by `WLX_SUITE_SELECT`; the plugin deselects the
   other tests and records how many it found. Node ids can reach 65 KB (XC-331), so they are never put
   on argv. **It counts as a catch only if at least one failure or error is named**, from the summary,
   or from the progress file if the run was killed. An exit code alone is not enough: a usage error
   (4) or "no tests" (5) is a harness fault, not a catch.
4. **Confirm the catch (Q1).** Restore the file, then run the same selected tests unmutated, up to and
   including the last one that failed. If they pass, the verdict is `caught [selected N of 6653]`. If
   they fail, the failure did not need the mutant (an order-dependent test). The mutant then goes to
   step 5, and the test is listed at the end under `SELECTION NOT INDEPENDENT`.
5. **Full run, exactly today's code path and today's verdicts.** This happens if the selected tests
   passed, if they were stopped at the limit before any failure, or if the confirmation failed. It can
   end `caught`, `SURVIVED` or `TIMED OUT`. A selected run never produces a `TIMED OUT` on its own,
   because the full suite might still catch the mutant on the way to the hang.

**Amended 2026-11-22** (the whole-build review's I2 and M3). The selected run and the confirmation are
stopped at `max(SUITE_TIMEOUT_SECONDS, LIMIT_FACTOR x` their tests' share of the map's run`)`, never
over `limit`. The share is the selected tests' own times in the map's run, plus the part of that run
no test held. The full run keeps `limit` (Call 2). Before this, a mutant that hung its own selected
tests waited out the whole limit twice. A selected run stopped before any failure still falls through,
so the shorter limit costs a full run, never a verdict. And a confirmation counts only if it ran every
test that failed in the selected run. §10's "the same limit" is superseded by this.

### 4.4 The verdict line

The verb column is unchanged (`caught` / `SURVIVED` / `TIMED OUT`), so existing readers still parse
it. A tag after the name says where the verdict came from:

- `[selected 41 of 6653]`
- `[full, after 41 selected passed in 6s]`
- `[full: no test in the map]`
- `[full: selected failed unmutated too]`

The tested names follow, as today. A closing tally gives each kind's count and seconds, so the first
nightly measures the fall-through rate. Tests that are not behavioral (for example, ones that read
source) still catch their mutants in the full run, which is why the full run after a survivor is not
optional.

### 4.5 `mutation_gate.run()`

`mutation_gate.run()` builds the map once, then passes `--map` to every `mutate.py` call in the job. It
builds a map only for a shard that holds at least `MAP_FROM = 15` functions. That number is an
estimate of where the map pays for itself: about 25 min against about 100 s saved a mutant. Smaller
shards run exactly as today. This matters for pushes, whose 12 shards are often small. A failed map
build fails the job loudly. The new rcfile goes into `GLOBAL`.

`coverage>=7.10` goes into the `dev` extra. The latest release is 7.17.4, Apache-2.0 (PyPI JSON, read
2026-11-21). It needs an ADR-0004 line: "per-test line contexts, so a mutant runs the tests that reach
it first". No pytest-cov: the switching it would do is the four lines of §4.1.

## 5. Fixes 2 and 3 (`ci.yml`)

- **Cap:** `max-parallel: 8` on `mutation-full` and `4` on `mutation`. The default is "GitHub will
  maximize the number of jobs run in parallel depending on runner availability" (workflow syntax, read
  2026-11-21). GitHub's limit is 20 concurrent jobs on Free, 40 on Pro and 60 on Team (Actions limits
  page, read 2026-11-21). The account's plan is UNVERIFIED: `gh api user` shows none to this token.
  The cap also applies to the pre-merge hand dispatch, since that is the same job.
  **Amended 2026-11-22** (the whole-build review's M9): the jobs run in the `westerberg-lab-be`
  organization, so the limit that matters is that organization's, shared by its repositories, and
  `gh api user` is the wrong probe. A hand dispatch is in no concurrency group, so one during a
  nightly runs 8 + 8 mutation jobs plus up to 4 for a push: 20, Free's whole limit.
- **Skip (Q3), as built 2026-11-21; changed 2026-12-06:** the key is now the checked-out *tree* (not the commit
  SHA) with the two heads, and passes are found through the Actions API (`tools/sweep_passed.py`) from a nightly's
  or a hand dispatch's `mutation-full-passed` job, not a cache; `.github/workflows/ci.yml` says why. What follows
  is the original design.
- **Skip (Q3):** a new job, `nightly-plan` (schedule and dispatch), runs before `mutation-full`. It
  resolves wl-preproc's and wl-xtasks' head SHAs with `git ls-remote` (both repos are public) and
  outputs them. Every shard then checks out those exact SHAs. Today each shard checks out whatever head
  exists when it starts, and with a cap of 8 the last wave starts hours later. On `schedule` only,
  `nightly-plan` does an `actions/cache/restore@v6` (node24, read 2026-11-21) with `lookup-only: true`
  and `continue-on-error: true`, keyed `mutation-full-passed-<sha>-<preproc>-<xtasks>`.
  - `mutation-full` has `needs: nightly-plan` and runs unless that lookup succeeded with a hit.
  - A last job, `mutation-full-passed`, has `needs: [nightly-plan, mutation-full]`. It runs on
    schedule only, and only when every shard succeeded. It saves the key.
  - **It fails closed:** a cache error, an evicted entry (7 days unused) or a new SHA all mean the
    sweep runs. Manual dispatch never looks the key up.
  - A workflow-level `concurrency` group for `schedule` (`cancel-in-progress: false`) queues a nightly
    behind one still running. At about 15 h of wall time under the cap (an estimate), two nightlies
    would otherwise overlap, and neither would see the other's pass.
  - The `test` job still runs every night. It is cheap, and it catches drift in the neighboring
    repositories.

## 6. How soundness is argued and tested

The argument: a `caught` from the selection needs a named test that fails with the mutant and passes
without it, in the same selected order. Every other outcome goes to today's code path. So the map's
accuracy can only change speed. Under Q2, a tree left changed between one module's sweep and the next
is refused by the map's hash, where today the next module's baseline would have gone red.

The tests are end to end on toy suites, in the style of `_toy_mutant`:

1. A selected failure is a catch, and the full suite is never run (counted at `_run_suite`).
2. A mutant that survives the selection, caught by an unselected test, reads `caught [full, after
   ...]`. If nothing catches it, it reads `SURVIVED`.
3. A function with no recorded test goes straight to the full suite.
4. A function reached only through `subprocess.run([sys.executable, "-c", ...])` is mapped to that
   test and caught by the selected run. With the child's environment stripped, it is unmapped and
   still caught by the full run.
5. An order-dependent selected failure: the confirmation fails, and a mutant that the full suite does
   not catch reads `SURVIVED`, never caught. This is the test the whole argument rests on.
6. A selected run killed before any failure goes to the full run. A usage error with no named failure
   is not a catch.
7. A map built from another tree is refused. A real map build records an in-process test by its
   parametrized node id and leaves import-time code with no test.
8. Every suite run (map, selected, confirmation, full) has `WLX_SUITE_PROGRESS` set.
9. `mutation_gate` builds one map per job above `MAP_FROM`, and none below it.
10. `ci.yml` is read for the caps and for the wiring of the skip and the dispatch bypass.

CLAUDE.md requires proving a test can fail, and `tools/` is not in `RETURNS`. So each new test is shown
to fail against a hand-broken copy of the code it checks, and the copy is then thrown away. Nothing
runs `mutate.py` or `mutation_gate.py` on this repository locally.

## 7. Expected saving: an ESTIMATE, not measured (the first nightly measures it)

- **Today:** (1.29 h unmutated + 2.95 h mutants) a job x 36 jobs = **about 153 h a sweep**, from the 5
  sampled shards. 1,909 functions.
- **Fix 1 alone:** each mutant takes S (selected run) + C (confirmation) + f x 700 s (the share f that
  falls through to a full run). With S = C = 20 s and f = 10%, that is 110 s a mutant: 1,909 x 110 s =
  58 h. The unmutated runs stay at 46 h, the maps add 10-20 h and setup adds 4 h, for **about 125 h
  (-18%)**. The range is about 90-170 h for S and C at 10-40 s and f at 5-15%.
- **With Q2, as built** (the map run doubles as the job's baseline, and one restored run a job): the
  unmutated runs drop from 46 h to 7 h, for **about 85 h (-45%)**.
- **Fix 3** removes every unchanged night entirely. **Fix 2** saves nothing in runner-hours. It caps
  the share of the account's runners the check takes, at the cost of wall time: about 125/8 ≈ 16 h a
  sweep, or about 11 h with Q2. A big merge push capped at 4 could take 3 waves of up to 6 h.

## 8. Risks

- f is larger than guessed: the saving shrinks, but no verdict changes.
- Coverage slows tests that wait on the clock, and some suite tests have bounded waits. The map run
  uses `BASELINE_TIMEOUT_SECONDS`. A test that is red only under coverage fails the job loudly, never
  silently.
- Subprocess children that replace their environment go unmapped. That only costs speed.
- Floating pip dependencies are not in the skip key. This is accepted: a dispatch, and the next change
  to `main`, cover it.

## 9. Docs (in the same commits)

- `pitfalls.md`: "A subset is not the suite: a test that passes in file order can fail on its own. A
  selection may decide speed, never a verdict."
- `ci.yml` comments for the caps, the skip and the concurrency group.
- One line in CHECKPOINT's CI row.
- Backlog:
  - **XC-500** narrows to "waits on: the first nightly under selection". Its premise of 10-minute `web`
    mutants mostly goes, so it closes if no shard nears 6 h.
  - **XC-140** gets a note that selection shortens catches that hang late.
  - **XC-275** and **XC-312** do not change.
  - New lines only for what is deferred: the shard count to revisit once measured, `MAP_FROM` to tune,
    and each test that `SELECTION NOT INDEPENDENT` names.

## 10. Calls made without asking

- coverage.py only, no pytest-cov, with `ctrace` pinned. Contexts are switched by our own plugin.
- Children are mapped through an environment-variable static context. Unknown contexts are printed and
  select nothing.
- The selected run gets the same limit and stops at 3 failures.
- The verb column is unchanged, and the source is a tag.
- `MAP_FROM = 15`.
- A map build failure is fatal.
- The neighbor SHAs are pinned for every shard.
- A workflow concurrency group for scheduled runs.
- The cap applies to dispatch.
- `coverage` goes into `dev`.
- No change to the shard count until it is measured.

## 11. Amended 2026-12-07: one map a run, reused by pushes, and a push's own functions (the PI's second CI savings)

The PI chose on 2026-12-07, from tools/ci_usage.py's baseline for 2026-11-29 to 2026-12-06 (2,190 job-hours:
hand-dispatched sweeps 42%, nightly 28%, per-push mutation 27%, tests 2%;
`docs/measurements/github-actions/2026-12-06-ci-usage/`): **reuse a nightly coverage map**, and **a push mutates
only the functions it changed**. Not chosen: pytest-xdist in mutation jobs.

### 11.1 The map, built once a run (`mutation-map`) and read from the Actions cache

Until now each of a sweep's 36 shards built its own map of the same tree (1336-2428 s a shard in sweep
45458320469). A new job, `mutation-map`, builds it once, on the commit and neighbor heads `nightly-plan` pinned,
and saves it under `mutation-map-<tree>-<preproc>-<xtasks>`. It runs on `schedule` and `workflow_dispatch`, a
skipped night included, and looks its key up first, so it builds only when that key is missing.

- **The sweep's shards** restore that exact key and pass it to the gate as `--map`. When it hashes as the shard's
  tree, its run is the shard's baseline, as the shard's own map's run was (§4.2, Q2), and the shard builds none.
  Its runner differs from the shard's, and the job's restored suite is what still checks this runner's suite green.
- **A push** restores the newest `mutation-map-*` by prefix and passes it as `--reuse-map`. The job runs its own
  plain baseline (`mutate.py --adopt-map`), which writes the map's selections under this tree's hash, then the
  modules with `--map`, then one restored suite, at any count. A push's map is never its baseline, even of the same
  tree: its neighbors are whatever their `main` is at the time.
- **Where it is kept** (Dependency caching reference, docs.github.com, read 2026-12-07): a run can restore caches
  from its own branch or the default branch, and a pull request's also from its base branch, never a sibling's.
  The lookup is the exact key, then prefixes, then `restore-keys`, in the current branch first, then the default
  branch, and of several prefix matches "the most recently created cache". A nightly saves into `main`'s scope,
  which every branch reads. A hand dispatch saves into its branch's, which that branch's later pushes read before
  `main`'s. Unused entries go after 7 days. A cache's contents cannot change, so a key is one tree's map.
- **No map** (a first night not yet run, an eviction, a failed restore or save, an unreadable file): the job is
  exactly what it was before (`MAP_FROM`: a job of 15 or more functions builds its own map, a smaller one runs each
  module bare). **`MAP_FROM` is now only that fallback's threshold.** With a map given, no job builds one, since its
  cost was paid once.

### 11.2 Why a stale map can cost time but never a verdict

A quick catch is a test that failed under the mutant and passed in the confirmation, on this tree (§4.3). It does
not matter which map named that test. Every way an older tree's selection can be wrong on this tree runs this
tree's full suite, through the code path a run without a map takes: a test that is gone or renamed (nothing
collected, so no failure is named), one that no longer reaches the function (the selected run passes), and one
that fails on its own (the confirmation fails). A function the map does not know has no selection and goes straight
to the full suite. `tests/test_mutate.py`'s
`test_a_stale_maps_wrong_selection_never_makes_a_catch_and_the_full_suite_decides` runs each of these four end to
end, with nothing else reaching the function (`SURVIVED`) and with an unselected test reaching it (caught, `full`
tag). §1's leaky-test exception is unchanged and no wider: it depends on the selected order, not on which tree
chose the selection.

The adopted map's limits: a mutant's full run is limited to twice this tree's own plain baseline, as without a map.
A selected run's limit is its tests' times in the source map's run, under coverage. A limit too short only sends
the mutant to the full run sooner (§4.3, I2).

### 11.3 What it should save: an ESTIMATE, not measured

- **A sweep** (nightly or dispatch): 35 fewer map builds, about 13-24 job-hours a sweep at that sweep's 1336-2428 s.
  Against about 89 job-hours a sweep in the baseline week (1,531 job-hours of `mutation-full` across 620 shard jobs,
  so about 17 sweeps of 36), that is roughly 15-27%. The `mutation-map` job adds one map and its setup.
- **A push**: a job of 15 or more functions trades its map (about one map-run) for a plain baseline (about 0.53, the
  restored suite's share in `tools/mutation_gate.py`'s by-time formula). A smaller job loses one baseline and one
  restored suite for each module beyond its first, and each mutant runs its selected tests before any full suite
  (about 22 min a full run on a runner). Not estimated as a total: its mix of shard sizes is not measured.
- How to read the real effect: `docs/measurements/github-actions/2026-12-07-ci-savings-2/README.md`.

### 11.4 A push mutates the functions it changed

Until now, under `--changed-only` a push mutated every function of each module whose source or own test file it
changed. Now `narrow` (`tools/mutation_gate.py`) cuts each such module down:

- **A changed `wl_xcon/<module>.py`**: the functions whose lines the push's diff touched. The diff is
  `git diff -U0 base...HEAD`, from the merge-base, as `changed_files` reads it. The definitions come from `ast`,
  never a pattern. A definition's lines run from its first decorator to its `end_lineno`, nested functions and
  methods included. Both sides are read: lines added or changed against the file now, and lines removed or changed
  against the file at the merge-base, so a change that only deletes lines inside a function still names it. A
  change outside every function (an import, a constant, a class attribute) names none. A deleted function is not
  there to mutate.
- **A changed `tests/test_<module>.py`**: the functions of that module the reused map says the touched tests
  reached, and every function of the module the map does not list. "Touched" means top-level `test*` functions and
  `Test*` classes whose lines changed on either side, so a deleted or weakened test still has its functions
  mutated, as the whole-module rule did. The functions the map does not list were added since its tree, so a
  weakened test may have been their only cover. A test this push adds, absent from the file before it, adds
  nothing, since a new test can only catch more.
- **The whole module, as before**, wherever this cannot say: no readable map for a test-file change; a touched
  test the file had before this push that the map does not know (added on the branch since the map's tree, by an
  earlier push, so what it reached is unknown); a test-file change inside any other top-level statement (a helper,
  a fixture, an import, test data in a string; only lines between statements, by `ast`'s spans, are passed over);
  a file git cannot diff; source that does not parse (`mutate.py --all` then refuses it, as it did); or a source or
  test file that moved. `changed_files` reads the diff without git's rename detection, so a move lists both
  paths and selects both modules, and `moved_files` names them, so neither is cut to functions (the review's Minor 4).
- **Amended the same day** (the whole-build review's I1 and I2). The first version treated every test the map did
  not know as new. On a branch's second and later pushes, which diff from the previous tip against `main`'s map,
  that let a push weaken a test added earlier in the branch with nothing mutated. It also passed over blank and
  `#` lines by their text, so a change inside a module-level string of test data read as no change.
- **Nothing**, with a line saying so, for a module whose change touched no function and whose changed tests reached
  none.

**The escalation rules are unchanged, and here is what they do now.** Under `--changed-only` (every push and pull
request) a GLOBAL path or a `tasks/` path still never escalates. It adds nothing, removes nothing, and prints that
it did not escalate. The functions the push touched are still swept beside it. An undiffable base (`cannot diff
against ...; not guessing`) still sweeps every module whole, though the workflow hands the gate `origin/main`
instead of such a base. The undeclared-module refusal still runs before anything is selected. Without
`--changed-only` (a hand `--base` run), selection and escalation are by whole module exactly as before. The
nightly and a hand dispatch (`--all`) sweep everything. **What a push no longer checks**, the branch's one full
sweep before its merge and the nightly do: a function whose behavior a push changed only through a constant, an
import or a class attribute outside it, and, as before, a module whose covering tests live in a file not named for
it.

### 11.5 Amended 2026-12-08: no mutation on a branch's pushes

The PI answered three questions on 2026-12-08, asked in the UI: **"Land CI savings 2 next"** (this branch merges
ahead of the others), **"No mutation on branch pushes"**, and **"Fewer pushes from me"** (the agents push less
often). Since then the per-push gate (`mutation`) runs only on a push to `main` and on a pull request; a push to any
other branch runs the `test` job alone. A branch's mutants are swept by its one hand-dispatched full sweep before
its merge (`workflow_dispatch`), then by the push to `main` its merge makes and by the nightly. A branch with a pull
request open still mutates on each push, as a `pull_request` run. `tests/test_mutation_gate.py` evaluates the job's
`if:` for each kind of run. §11.4's narrowing still applies to the runs that keep the gate. What it saves is not estimated: per-push mutation was 27% of the baseline week's job-hours, but
how much of it was branch pushes rather than `main` and pull requests is not separated in that table
(`docs/measurements/github-actions/2026-12-07-ci-savings-2/README.md` says how to read it).

### 11.6 Amended 2026-12-08: the Team plan, the sweep 36 at once and a push 12

The organization moved from GitHub Free to GitHub Team (`gh api orgs/westerberg-lab-be` reads plan `team`,
2026-12-08). GitHub's limits page gives a standard GitHub-hosted runner 20 total concurrent jobs on Free and 60 on
Team ("Job concurrency limits for GitHub-hosted runners", docs.github.com/en/actions/reference/limits, read
2026-12-08). The PI chose **"Sweep 36, push 12"** the same day, asked in the UI: `mutation-full` runs at
`max-parallel: 36` and `mutation` at `max-parallel: 12`, each its whole matrix. §5's cap of 8 and 4, kept on
2026-12-06 at Free's 20, is the history this replaces. Job-hours do not change with it, only wall time: a sweep
should take about its slowest shard (predicted at 3.69 h by the by-time cut) plus the map job, an estimate, not
measured. A sweep alone takes 36 of the 60 slots; a nightly, a dispatch and a push together ask for 84. The limits
page does not say what happens past the limit for concurrency, and its general rule is cancellation "unless
otherwise stated"; at Free's 20 on 2026-12-06 the jobs past it waited. UNVERIFIED on Team.

**Calls made without asking.** The map is kept in the Actions cache, not as an artifact, so one mechanism serves
the run's shards and later pushes. A shard takes its run's map as its baseline. A push always runs its own. A failed
map build fails the run (its shards are skipped), as a failed map build failed every shard before. The by-time
weights can no longer be refreshed from shard logs that build no map (XC-629). A test file's change is pinned to
the tests it touched through the reused map, and a change it cannot pin takes the whole module, as before.
