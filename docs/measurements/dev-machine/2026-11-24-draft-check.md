# The rig's judge of an unsent draft -- how long `Session._judge` takes, on a development machine

> **This is the judge's own time, not the boundary's; not a rig measurement.** It times
> `taskd.Session._judge` on a simulator pop-out run, on a development machine, with whatever else
> ran on it. It does not time the drain, the frame or the publish around it, and says nothing about
> a rig.

**Verdict: `over`.** Every draft in both setups is over `taskd.JUDGE_BUDGET_S` (0.05 s, an
engineering default) at the 99th percentile, so by the plan's Call 2 rule `Session.JUDGE_WHILE_RUNNING`
stays `False`: a running rig answers `paused-only`, and a paused one judges. The PI's "Between trials
too" (2026-11-24) is applied as the rule it set: judging between trials, if the measurement allows.
It did not.

**Date:** 2026-11-24, 21:56:54 to 21:59:47 local time (UTC+1), from `summary.txt`.

**Script:** `tools/measure_draft_check.py`, run as
`python3 tools/measure_draft_check.py --out docs/measurements/dev-machine/2026-11-24-draft-check`
from this checkout at `e824987a` (the script's own files uncommitted when it ran; its sha256,
`31d7fa09...`, is in `summary.txt` and is the committed script's). The script as it ran is
`2026-11-24-draft-check/measure_draft_check.py`; every repeat is `judge.csv`.

**What was timed:** `Session._judge` of each draft, 50 repeats, interleaved, at the third boundary
of a run of the wl-xtasks pop-out search (`3de82c2a`, the training plan) on the simulators, once
with the rig's direct view and once with its stereoscope (half-IPD 1.6 cm, the tests' stand-in
housings). Timed by `time.perf_counter_ns`; the cyclic collector on. The first repeat of a draft is
kept in the statistics (it fills the layout memo, as a real boundary's first judge does). The
judge's setting was held true for the measuring session only. The drafts: `set_size` 36 with
`ring_radius` 30; every share 30; all 12 pairings with `distractor_fraction` 1.0; `fix_hold` drawn
non-aging 0.75 to 1.25; all four at once.

**Results** (seconds; `summary.txt`'s table):

| setup | draft | median | p99 | max | verdict |
|---|---|---|---|---|---|
| direct | set_size_36_ring_radius_30 | 0.392 | 0.790 | 0.790 | over |
| direct | every_share_30 | 0.395 | 0.417 | 0.417 | over |
| direct | all_12_pairings_distractor_fraction_1 | 0.390 | 0.407 | 0.407 | over |
| direct | fix_hold_drawn_non_aging | 0.391 | 0.402 | 0.402 | over |
| direct | all_four_at_once | 0.137 | 0.148 | 0.148 | over |
| stereoscope | set_size_36_ring_radius_30 | 0.397 | 0.794 | 0.794 | over |
| stereoscope | every_share_30 | 0.398 | 0.412 | 0.412 | over |
| stereoscope | all_12_pairings_distractor_fraction_1 | 0.397 | 0.408 | 0.408 | over |
| stereoscope | fix_hold_drawn_non_aging | 0.394 | 0.404 | 0.404 | over |
| stereoscope | all_four_at_once | 0.140 | 0.145 | 0.145 | over |

**What the rows are.** `judge.csv`'s `refused` column shows that the two drafts holding
`set_size` 36 with `ring_radius` 30 were refused by the judge (so `all_four_at_once`, refused
early, is shorter than the others); the rest were judged to the end. With 50 repeats the 99th percentile (nearest rank) is the maximum.
The 0.79 s p99 of the first row is one slow first repeat.

**Host:** macOS-27.2.1-arm64, 14 CPUs, Python 3.13.9. **The load was not light.** Before this
tool ran, `ps` showed no pytest process; two other sessions started suites while it ran (a
`tests/hardware` run and a wl-preproc suite), and other agents' work was on the machine throughout.
One-minute load average 19.71 before, 17.67 after (`summary.txt`). The verdict is not close
(every p99 at least about three times the budget, the typical draft about eight), but the numbers
themselves carry that load and are an upper bound for this machine, not its quiet speed.

**Commit and tree:** `e824987a`; `git status --porcelain` is in `summary.txt`.
