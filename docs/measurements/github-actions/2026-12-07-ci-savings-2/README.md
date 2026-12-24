# Reading the second CI savings (2026-12-07)

No numbers yet: this says how to measure the PI's second savings (one coverage map a run, reused by pushes;
a push mutates only the functions it changed; since 2026-12-08, no mutation on a branch's pushes) once they are merged. The baseline it is read
against is `../2026-12-06-ci-usage/` (2026-11-29 to 2026-12-06: 2,190 job-hours; `mutation-full` on
`workflow_dispatch` 917.3 h in 368 jobs and on `schedule` 613.9 h in 252, `mutation` on `push` 585.4 h in 428).
The savings' estimates are the CI-time design's §11.3. Every figure there is an estimate until this is run.

## The run

Eight UTC days that start the day after the merge, so no run in the window predates it:

    python3 tools/ci_usage.py westerberg-lab-be/wl-xcon SINCE UNTIL --markdown

Commit the table as a dated folder beside this one, saying how it was made (as `../2026-12-06-ci-usage/` does).

## What to compare

Totals move with how much work the lab did, so compare per unit as well as in total:

- **Per sweep.** A sweep is 36 shard jobs. Hours of `mutation-full` divided by (its jobs / 36), for `schedule` and
  for `workflow_dispatch`, against the baseline's 613.9 / (252 / 36) ≈ 88 h and 917.3 / (368 / 36) ≈ 90 h. Add each
  event's new `mutation-map` row to its sweeps. That is the whole cost of the map. Its jobs count the sweeps that
  found no map already kept. A quiet night's `mutation-map` is a lookup and costs seconds.
- **Per push job.** `push` / `mutation` hours divided by its jobs, against 585.4 / 428 ≈ 1.37 h. Empty shards
  count too, in both windows. Since 2026-12-08 (the PI: "No mutation on branch pushes") only pushes to `main` run
  this job, so its total falls by the branch pushes' share as well; the per-job figure compares the narrowing,
  the total compares both. `ci_usage.py` groups by event, not branch, so read which pushes were `main`'s from
  the runs' `head_branch` if the split matters. `pull_request` / `mutation` rows still mutate on a branch.
- **The share** of each event, as in the baseline's second table.
- **Wall time, not hours.** Since 2026-12-08 the sweep runs all 36 shards at once and a push's gate its 12 (the
  PI, "Sweep 36, push 12", on the Team plan's 60 concurrent jobs). That changes no job-hours; read it instead as a
  sweep's span, from its `mutation-map` job's start to its last shard's end, in the run's jobs
  (`gh run view <id> --json jobs`), against the CI-time design §11.6's estimate (the slowest shard, predicted at
  3.69 h, plus the map). A shard whose start lags the others' is one that waited for a runner.

## What to check in the logs (a shard's log to its closing line)

- A sweep's shard should print `map: .mutation-map/map.json, built from this tree (...) by this run's map job` and
  no `map: building for`. A `building for` line is a shard that found no map and fell back. Count those.
- A push's job should print `this job runs its own baseline first` and then `map: adopted from tree ...`. A
  `no map to use` line is a push that found none.
- Each module's closing tally (`selected: N in Ss`, `full, after selected: ...`) gives the fall-through rate.
  Under a reused map it shows how stale the selections were: more `full, after selected` is time, not verdicts.
- A push's log lists, under `each module's functions`, each selected module as `N of M function(s)`, `the
  whole module`, or `nothing`, and why. Summing N over a week's pushes, against M, gives how much the
  function-level cut took off. The baseline week had no such line: every selected module was swept whole.
  `the whole module` lines are where the cut could not say, and their reasons show which rule to look at.
