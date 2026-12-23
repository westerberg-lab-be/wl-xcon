# Sweep weights, 2026-12-20

What `tools/mutation_gate.py --by-time` cuts the nightly by (`SWEEP_WEIGHTS`), replacing
`../2026-12-06-sweep-weights/`. Closes XC-754 and XC-629.

**Why again.** Sweep 50622833657 (2026-12-20, tree `58e7fb50ca4e`) lost shard 18 to
GitHub's six hours: 227 of its 257 functions judged, the job cancelled at 19:01:35. Its cut
predicted 2.77 map-runs, but the 2026-12-06 weights lacked 643 of the tree's 2847 functions
(the kiosk's among them) and weighed each at its module's median. Six of the 35 shards that
closed also ran past four hours (14 533-16 646 s).

**Why a new unit.** Until now a weight was in *map-runs*: a mutant's seconds over its job's
own `map: ... built in Ns`. Since 2026-12-07 a shard is given its run's map and builds none,
so no shard prints that line (XC-629). Every shard that closes prints its restored suite,
the whole suite run once more on the same runner, at its end. A weight is now in
**restored-suite runs**: a mutant's seconds over its own shard's restored suite, timed
from the gate's `=== restored (--restored) ===` banner to the `restored:` line after it, and
never under the seconds pytest prints on that line (sweep 47513514864's shard 18 has both
lines stamped 03:29:30, its suite 1349.78 s). This is the first of XC-629's two options.

- **Source:** the 36 `mutation-full` job logs of run 50622833657 on GitHub's
  `ubuntu-latest`, fetched one job at a time with
  `gh api repos/westerberg-lab-be/wl-xcon/actions/jobs/<id>/logs`, named
  `sweep-50622833657/s<K>.log`. Each of the 35 closed logs ends its gate step with
  `mutation gate passed: ...`; shard 18's has no closing line. 2817 functions, 2817
  observations, one sweep.
- **Made by:** `python3 tools/sweep_weights.py docs/measurements/github-actions/2026-12-20-sweep-weights <the 36 logs> --jobs jobs-50622833657.tsv`.
- **`observations.tsv`:** each mutant's seconds, its job's restored suite in seconds, and how
  that job was calibrated (`own` or `median`). **`weights.json`:** each function's seconds
  over that restored suite. **`fixed.tsv`:** each closed job's seconds, restored suite, its
  mutants' restored-suite runs, and what is left: job - restored x (1 + runs). These are
  measurements, and only the tool writes them.
- **`jobs-50622833657.tsv`:** each job's name, conclusion, start, end and seconds, from the
  GitHub API (`repos/westerberg-lab-be/wl-xcon/actions/runs/50622833657/jobs`).

## Shard 18's calibration: the median, not its own

Shard 18 printed no restored suite. Its 227 judged mutants are divided by the **median
restored suite of the other 35, 1398.7 s** (their range 1108.1-1829.9 s). Its rows in
`observations.tsv` read `median`, and `weights.json` names its log under
`median_calibrated`. Those 227 weights are measured seconds over a calibration from other
runners: right on a median runner, off by up to 31% on the slowest seen and 21% on the fastest.

## `estimates.json`: an estimate, not a measurement

30 functions have no time of their own: those shard 18 never judged (`kiosk` 20, `levels` 7,
`link` 3). `load_weights` adds them to the measured weights and refuses a name in both. The
rule is the 2026-12-06 README's:

- **Each takes the median of its module's measured functions**: in this sweep where it
  timed any (`kiosk` 0.0232, its 167; `link` 0.0184, its 99), otherwise in the 2026-12-06
  weights (`levels`: all 7 of its functions were in shard 18). Those weights are map-runs,
  so `levels`' median, 0.0071 map-runs, is divided by that sweep's own median restored suite
  in map-runs, 0.4763 (its 35 jobs' restored suite over their own map, read from run
  47513514864's logs): 0.0149.
- **One exception, `kiosk._never`:** it had run 404.7 s (18:54:50 to 19:01:35) when the job
  was cancelled, so it takes 404.7 / 1398.7 = 0.2894, a lower bound and above its module's
  median. **Dropped 2026-12-23**: sweep 50696750799's shard 24 reported it SURVIVED, no change to
  it being observable, and it was folded into `kiosk._no_run`; `estimates.json` now holds 29, and
  the figures on this page are as computed with it.

The 30 weighed 0.89 together. The next full sweep times them all; weighing from it drops this
file.

**Added 2026-12-23 for the rewards build: 207 functions** its tree has and the sweep's had not
(`taskd` 46, `sizes` 43, `tokens` 21, `rewardrules` 15, others). At their modules' medians they
weighed 4.9 together, which is too light to trust: sweep 47539866157 timed 101 functions of the
then new `library.py` well above the median (XC-882, on the `paradigms` branch). So each takes the
larger of its module's **mean** weight here and the mean of every weight, 0.0894: 21.5 together.
With them 42 shards predict 4.07 h for the heaviest on the slowest runner seen, 45 shards 3.91 h;
the PI chose 45 (2026-12-23, asked in the UI, "45 parts"). The next full sweep times them.

## The cut these give

A job takes its fixed part plus (1 + its mutants' restored-suite runs) times its restored
suite, the 1 being the restored suite itself. That is the definition of the fixed part,
read off each closed job in `fixed.tsv`: 54.1-80.3 s (setup, checkout, the gate's own
work). The bound's model takes the largest, rounded up to 90 s, and the slowest restored
suite seen, 1829.9 s (shard 7), rounded up to 1830 s. Everything below is a **prediction**.

- **The tree weighs 254.66 restored-suite runs** (2847 functions, none unweighed).
- **36 shards** (as run 50622833657 ran): a share of 7.07; shards of 6.37-8.08 runs and
  7-237 functions. Heaviest 8.08 (shard 16, 9 `drawings` functions), predicted
  90 + (1 + 8.08) x 1830 = 16 706 s, **4.64 h**. Even the share alone predicts 4.13 h:
  no cut into 36 meets the 4 h bound.
- **42 shards, the PI's choice** (2026-12-21, "42 parts"; to revisit downward once the
  probe lands): a share of 6.06; shards of 5.69-6.48 runs and 6-197 functions. Heaviest
  6.48 (shard 13, 37 `check` functions), predicted 90 + (1 + 6.48) x 1830 = 13 778 s,
  **3.83 h**, on the slowest restored suite seen.
- `tests/test_mutation_gate.py`'s
  `test_the_nightlys_heaviest_shard_is_predicted_under_four_hours_on_the_slowest_runner`
  holds the committed cut, at the workflow's own count, to 4 h, two under GitHub's six.
- **The probe changes these times.** It shortens most catches, unevenly (the CI time
  revision 2 design, §5.5), so the weights are taken again from the first weekly sweep
  under it (XC-844).
