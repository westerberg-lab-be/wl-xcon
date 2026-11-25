# The rig's judge of an unsent draft, made faster -- how long `Session._judge` takes now, on a development machine

> **This is the judge's own time, and a paused pass's work, on a simulator; not a rig measurement.** It
> times `taskd.Session._judge` on a simulator pop-out run, on a development machine, with whatever
> else ran on it. It says nothing about a rig.

**Verdict: `over`.** The judge is about eight times faster than on 2026-11-24 (a median of about
0.044 s a draft never asked before, against 0.39 s), but eight of the ten heaviest drafts' 99th
percentiles are past `taskd.JUDGE_BUDGET_S` (0.05 s, an engineering default), in both setups. By the
rule the PI set on 2026-11-25 ("Make it fast or turn it off": the budget binds the paused pass too),
`Session.JUDGE_WHILE_PAUSED` and `Session.JUDGE_WHILE_RUNNING` are both `False`: the rig judges no
draft, answers every ask `estimate-only`, and the page shows the estimate alone and says so.

**Date:** 2026-11-25, 19:48:21 to 19:48:51 local time (UTC+1), from `summary.txt`.

**Script:** `tools/measure_draft_check.py`, run as
`python3 tools/measure_draft_check.py --out docs/measurements/dev-machine/2026-11-25-draft-check`
from this checkout at `9e2f3d92` (the judge's speed-up committed at `0b99bae8`; the script and its
test uncommitted when it ran, as `summary.txt` lists; its sha256, `d4a09cde...`, is the committed
script's). The script as it ran is `2026-11-25-draft-check/measure_draft_check.py`; every repeat is
`judge.csv`, the layout in force `first.csv`, the paused passes `paused.csv`.

**What changed since 2026-11-24** (`0b99bae8`). A profile of the tool's drafts (cProfile) put most
of the 0.39 s in the color checks' reach probes: `check.reachable_top` realized each
color set afresh (`photometry.realize`, about 480 calls a judge) for each of the pop-out's five
structures, each of the three blocks' and conditions' values, and each draft. The rest was
`check.check` run whole on the same structures at the same values again and again. Both are pure
and read only frozen objects, so each is now asked once and kept, bounded (`check._SHOWN`,
`check._CHECKED`); and the layout at the values in force is made at the run's first boundary
(`first.csv`), so no judge makes it. No judgment moved: the judge's tests, the cross-check against a
real change among them, pass unchanged. (XC-559 had suspected `laid_out` reading unset settings over
their declared ranges; the profile did not bear that out.)

**What was timed.**
- `Session._judge` of each of the heaviest drafts, 50 repeats, interleaved, at the third boundary
  of a run of the wl-xtasks pop-out search (`3de82c2a`, the training plan) on the simulators, with
  the rig's direct view and with its stereoscope (half-IPD 1.6 cm, the tests' stand-in housings).
  **Every repeat is a draft never asked before**: the kept structure checks are forgotten before
  each, since a person's next keystroke is a new draft whose settings pin every structure anew (each
  of the five declares every setting). The reach probes stay kept: every draft here leaves the
  luminances in force, so its probes are those the layout in force asked. Timed by
  `time.perf_counter_ns`, the cyclic collector on. With 50 repeats the 99th percentile (nearest
  rank) is the maximum.
- The layout in force, made at the run's first boundary (`Session._in_force_laid`, the kept checks
  forgotten), 50 times a setup: before trial 0, a cost no judge pays now.
- A paused pass's command latency: paused, a manual reward is queued the moment a pass's drain
  returns and is drained by the next pass; the time from that return to the next drain's start --
  that pass's commands, its frame and `_ends` -- with a new draft judged in that frame (the drafts
  in turn, kept checks forgotten) and without, 50 passes each, interleaved. The simulator's link
  does not wait the pause's housekeeping wait (`taskd.PAUSE_HOUSEKEEPING_S`, 0.5 s on a rig), which
  comes on top.

**Results** (seconds; `summary.txt`'s tables):

| setup | draft | median | p99 | verdict |
|---|---|---|---|---|
| direct | set_size_36_ring_radius_30 | 0.044 | 0.053 | over |
| direct | every_share_30 | 0.046 | 0.050 | over |
| direct | all_12_pairings_distractor_fraction_1 | 0.044 | 0.047 | within |
| direct | fix_hold_drawn_non_aging | 0.043 | 0.054 | over |
| direct | all_four_at_once | 0.022 | 0.026 | within |
| stereoscope | set_size_36_ring_radius_30 | 0.045 | 0.072 | over |
| stereoscope | every_share_30 | 0.047 | 0.111 | over |
| stereoscope | all_12_pairings_distractor_fraction_1 | 0.045 | 0.066 | over |
| stereoscope | fix_hold_drawn_non_aging | 0.044 | 0.060 | over |
| stereoscope | all_four_at_once | 0.022 | 0.062 | over |

The median of all 500 repeats is 0.044 s; 13 of them are past 0.05 s. The medians sit just under
the budget, so the verdict turns on the tail; it is not close enough to call within.

| | direct median | direct p99 | stereoscope median | stereoscope p99 |
|---|---|---|---|---|
| layout in force at the run's first boundary | 0.042 | 0.044 | 0.043 | 0.052 |
| paused pass, a draft judged in it | 0.048 | 0.056 | 0.049 | 0.054 |
| paused pass, none | 0.004 | 0.005 | 0.004 | 0.018 |

A draft judged in a pause adds about 0.04 to 0.05 s to a press's wait there (p99 less p99: 0.051 s
direct, 0.036 s stereoscope). A press drained in a pass is acted on in that pass before any judge,
judging or not (`tests/test_taskd_judge.py`); the judge delays the next pass.

**What is left** (backlog XC-559): `check.check` run whole on each of the five structures at each of
the three blocks' values, every structure declaring every setting, so every new draft checks all
fifteen anew; a profile puts most of the time above in them.

**Host:** macOS-27.2.1-arm64, 14 CPUs, Python 3.13.9. **Load:** the tool waited for a quiet minute,
as Task 5 did: one-minute load average under 4 for six readings 10 s apart and no busy pytest process.
It was 3.86 before and 3.82 after (`summary.txt`), down from about 55 two hours earlier. Other agents'
work was on the machine, and idle pytest shells of other sessions were open.

**Commit and tree:** `9e2f3d92`; `git status --porcelain` is in `summary.txt`.
