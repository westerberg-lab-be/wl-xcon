# Sweep weights, 2026-12-06

What `tools/mutation_gate.py --by-time` cuts the nightly by (`SWEEP_WEIGHTS`), replacing
`../2026-12-02-sweep-weights/`.

**Why again.** Sweep 47513514864 (`drawings` at `d7b4cddb`, 2026-12-05) lost shard 15 to
GitHub's six hours, as had the sweep before it. The 2026-12-02 weights had never timed
`drawings`, so the gate weighed each of its 51 functions at the median of every weight,
0.0086 map-runs; the 34 it reached took 0.113-0.685 each (7.25 together), four of them
running the full suite after their selected tests passed. That cut predicted shard 15 at
2.76 map-runs of mutants; these weights put the same 126 functions at 11.71, about
7.9 h on that job's own runner (a 2138 s map).

- **Source:** the 36 `mutation-full` job logs of run 47513514864 on GitHub's
  `ubuntu-latest`, fetched with `gh api repos/westerberg-lab-be/wl-xcon/actions/jobs/<id>/logs`.
  2145 functions, 2145 observations, one sweep. 35 jobs ran to their end; shard 15 was
  cancelled at six hours.
- **Made by:** `python3 tools/sweep_weights.py docs/measurements/github-actions/2026-12-06-sweep-weights <the 36 logs>`,
  the logs named `sweep-47513514864/s<K>.log`.
- **`observations.tsv`:** each mutant's seconds and its job's map seconds.
  **`weights.json`:** each function's seconds over its job's map seconds, in map-runs.
  Both are measurements, and only the tool writes them.
- **`jobs-47513514864.tsv`:** each job's name, conclusion, start and end, from the GitHub
  API (`repos/westerberg-lab-be/wl-xcon/actions/runs/47513514864/jobs`).

## `estimates.json`: an estimate, not a measurement

59 functions have no time of their own: the 17 `drawings` functions shard 15 had not
finished and the 42 after them in its cut (`encode` 6, `exact` 24, `eye` 11, `findings` 1).
`load_weights` adds them to the measured weights and refuses a name in both. The rule:

- **Each takes the median of its module's measured functions**: in this sweep where it
  timed any (`drawings` 0.1167, its 34 in shard 15; `findings` 0.0251, its 3 in shard 16),
  otherwise in the 2026-12-02 weights (`encode` 0.1109, `exact` 0.0044, `eye` 0.0016:
  every one of their functions was in shard 15).
- **One exception, `drawings._background`:** it had run 1284 s (02:35:07 to 02:56:31)
  when the job was cancelled, so it takes 1284 / 2138 = 0.6006, a lower bound and above
  its module's median.

The next full sweep times all 59; weighing from it drops this file.

## The cut these give

A job takes 150 s plus (1.53 + its mutants' map-runs) times its map's seconds: every one
of this sweep's 35 completed jobs within 1.3% (the model overestimated 34 of them), its
fitted constant 1.48-1.53. The maps, the same suite in every job, took 1595-2813 s.

- **The old cut** (2026-12-02 weights, 36 shards): heaviest 3.11 map-runs, predicted
  150 + (1.53 + 3.11) x 2453 = 11 525 s, 3.2 h, on the slowest runner then seen. Its shard
  15 in fact held 11.71 by these weights.
- **The new cut** (these weights and estimates, 36 shards): 97.78 map-runs in all, a
  share of 2.72; shards of 2.49-3.14 map-runs and 7-171 functions. Heaviest 3.14 (shard
  16), predicted 150 + (1.53 + 3.14) x 2813 = 13 275 s, **3.69 h**, on the slowest runner
  seen (2813 s, this sweep's shard 3).
- **36 shards stay.** The bound is 4 h, two under GitHub's six: 36 gives 3.69 h; 30 would
  give 3.97 h and 24 4.61 h. `tests/test_mutation_gate.py`'s
  `test_the_nightlys_heaviest_shard_is_predicted_under_four_hours_on_the_slowest_runner`
  holds the committed cut, at the workflow's own count, to it.
