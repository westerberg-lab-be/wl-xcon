# Sweep weights, 2026-12-02

What `tools/mutation_gate.py --by-time` cuts the nightly by (`SWEEP_WEIGHTS`; XC-500).

- **Source:** every `mutation-full` job log of build E's two full sweeps on GitHub's
  `ubuntu-latest`: run 46424030115 on `3d53f9f9` (2026-11-30) and run 46622835141 on
  `060f271f` (2026-12-01; shard 4 cancelled at six hours in both attempts, both logs read).
  2053 functions, 4073 observations; run 46424030115's shard 30 has no map line and gives
  none.
- **Made by:** `python3 tools/sweep_weights.py docs/measurements/github-actions/2026-12-02-sweep-weights <the 73 logs>`,
  the logs as `gh run view RUN --job JOB --log` served them, one directory a run.
- **`observations.tsv`:** each mutant's seconds (from the log line before its verdict to
  its verdict) and its job's map seconds. **`weights.json`:** each function's mean of
  seconds over map seconds, in map-runs.
- **`jobs-<run>.tsv`:** each job's name, conclusion, start and end, from the GitHub API
  (`repos/westerberg-lab-be/wl-xcon/actions/runs/<run>/attempts/1/jobs`). Every job that ran
  to its end took 150 s plus (1.53 + its mutants' map-runs) times its map's seconds, to
  within about 2%; the maps, the same suite in every job, took 1373-2453 s.
