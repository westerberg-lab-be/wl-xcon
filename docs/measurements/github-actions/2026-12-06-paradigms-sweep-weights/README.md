# Sweep weights, 2026-12-06, `paradigms`

**Replaced 2026-12-23** by `../2026-12-20-sweep-weights/`, in another unit (the restored-suite
run); kept as the record of what this branch was cut by until then.

What `tools/mutation_gate.py --by-time` cuts the nightly by on `paradigms` (`SWEEP_WEIGHTS`),
replacing `../2026-12-06-sweep-weights/`, the same day's weights from the `drawings` sweep,
which this branch also carries.

**Why again.** Sweep 47539866157 (`paradigms` at `f9be72dd`, 2026-12-05) lost shard 15 to
GitHub's six hours, the third time on a branch. It ran before the drawings weights reached
this branch, so it was cut by the 2026-12-02 weights, which had never timed `drawings` and
weighed each of its 51 functions at the median of every weight, 0.0086 map-runs. That cut
predicted shard 15 at 2.83 map-runs of mutants; these weights put the same 141 functions at
11.68, about 8.3 h on that job's own runner (a 2244 s map).

- **Source:** the `mutation-full` job logs of run 47539866157 on GitHub's `ubuntu-latest`,
  fetched with `gh api repos/westerberg-lab-be/wl-xcon/actions/jobs/<id>/logs` on
  2026-12-06: shards 1-31. 30 ran to their end (shard 16 failed its gate, on
  `library._level_said`, and still timed every function it held); shard 15 was cancelled at
  six hours; shards 32-36 were still running and gave nothing. 1901 functions, 1901
  observations.
- **Made by:** `python3 tools/sweep_weights.py docs/measurements/github-actions/2026-12-06-paradigms-sweep-weights <the 31 logs>`,
  the logs named `sweep-47539866157/s<K>.log`.
- **`observations.tsv`:** each mutant's seconds and its job's map seconds.
  **`weights.json`:** each function's seconds over its job's map seconds, in map-runs.
  Both are measurements, and only the tool writes them.
- **`jobs-47539866157.tsv`:** each job's name, conclusion (or status, for the five still
  running), start and end, from the GitHub API
  (`repos/westerberg-lab-be/wl-xcon/actions/runs/47539866157/jobs`).

## `estimates.json`: an estimate, not a measurement

434 functions have no time of their own in this sweep: the 80 of shard 15 it had not
finished (`drawings` 17 from `_background` on, then `encode` 6, `exact` 24, `eye` 11,
`findings` 4, `gaze` 18), and the 354 of shards 32-36 (`taskd` 40, `variation` 46,
`viewport` 6, `warnlist` 23, `web` 209, `welfare` 30). `load_weights` adds them to the
measured weights and refuses a name in both. The rule, in this order:

- **Measured in the drawings sweep:** 364 functions take the weight run 47513514864
  (`drawings` at `d7b4cddb`, an ancestor of this branch) measured for them, in
  `../2026-12-06-sweep-weights/weights.json`. A map-run is the same suite on the same
  runner, so a function's weight carries across the two branches wherever its tests have
  not grown faster than the suite.
- **`drawings._background`:** it had run 1393 s (11:11:44 to 11:34:57) when shard 15 was
  cancelled, so it takes 1393 / 2244 = 0.6206, a lower bound (the drawings sweep's lower
  bound, 0.6006, was below it). The 16 `drawings` functions after it, which neither sweep
  timed, take the median of the 34 this sweep timed, 0.1148.
- **`web`, 11 functions new on this branch** (the configs and starting values): the median
  of the drawings sweep's 198 `web` functions, 0.0134.
- **`findings.refuses`**, which neither sweep timed: the median of the drawings sweep's 3
  `findings` functions, 0.0251.
- **`encode`, `exact`, `eye`:** neither sweep timed any; each takes its module's median in
  the 2026-12-02 weights (0.1109, 0.0044, 0.0016).

A sweep of this branch that runs to its end times all 434; weighing from it drops this file.

## The cut these give

A job takes 150 s plus (1.53 + its mutants' map-runs) times its map's seconds: every one of
this sweep's 30 completed jobs within 1.2% (the model overestimated 29 of them), its fitted
constant 1.48-1.53, as in the drawings sweep. The maps took 1583-2914 s.

- **The old cut** (2026-12-02 weights, 36 shards): shard 15 predicted at 2.83 map-runs,
  held 11.68 by these weights.
- **The new cut** (these weights and estimates, 36 shards): 103.70 map-runs in all;
  shards of 2.67-3.15 map-runs and 7-204 functions. Heaviest 3.15 (shard 2, `check`),
  predicted 150 + (1.53 + 3.15) x 2914 = 13 776 s, **3.83 h**, on the slowest runner seen
  (2914 s, this sweep's shard 27).
- **36 shards stay.** The bound is 4 h, two under GitHub's six: 36 gives 3.83 h; 30 would
  give 4.27 h and 24 5.00 h. `tests/test_mutation_gate.py`'s
  `test_the_nightlys_heaviest_shard_is_predicted_under_four_hours_on_the_slowest_runner`
  holds the committed cut, at the workflow's own count, to it.
