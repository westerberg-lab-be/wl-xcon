# Amendments to wl-xlivefeed

Notes for wl-xlivefeed (wl-xonline until 2026-12-25, and in the dated notes below; wl-xeval there is now
wl-xgameover), the live-analysis PC, which reads every trial line wl-xcon writes from the trial stream
(`trialstream`; `SessionRecord.last_line` is the file's line by construction). Written here in wl-xcon, following the
lab's `pending-wl-*-amendments.md` convention; wl-xlivefeed's own asks of wl-xcon are in its
`docs/pending-wl-xcon-amendments.md`. A change that renames or removes a key of the line is told here before it is made
(wl-xlivefeed's plan, Call 1).

**Told, not asked, 2026-12-19, not yet delivered (the reward structure plan's Task 9; XC-451):** four new keys on every
trial line, and later a fifth. Nothing renamed or removed. The first section below.

**Told, not asked, 2026-12-23, not yet delivered (the eye-calibration block's design, §12):** `mapping_version` on every
trial's line, the lines of dots run again in the middle of a task, and two new files. The second section.

**Told, not asked, 2026-12-24, not yet delivered (XC-953):** `rig_rt_s`, the rig's own reaction time, on each trial's
line that has one. The last section of this file.

---

# TOLD, NOT ASKED — the reward structure: four new keys on every trial line (the reward structure plan's Task 9, 2026-12-19; XC-451)

> Written 2026-12-20 from wl-xcon's branch `reward-structure-design` (built through its Task 9, not yet merged to its
> `main`); the design is [`superpowers/specs/2026-12-19-reward-structure-design.md`](superpowers/specs/2026-12-19-reward-structure-design.md)
> §13 and §20, approved by the PI 2026-12-19. Read against wl-xonline's `main` at `96aab81` (2026-12-20):
> `wl_xonline/lines.py` (`USED`, the keys a line must carry) and `tests/test_lines.py`. No key in `USED` is renamed,
> removed or changes meaning, and a line's other keys are passed over, so every line reads as before.

## What changes on our side

Every trial line gains, beside the keys you read:

- **`reward_sizes`**, `"animal"` or `"task"`: whose amounts the task's sizes are.
- **`rewards`**, a list, one map per reward the trial paid, in order (`[]` for none): its `size`, `kind`, `why` (what
  chose it: `default`, `named`, `condition <name>`, `chance 1 in <N>`, `streak of <K>`, `schedule every <N>`,
  `schedule every <T> s`, `schedule list`; later `exchange`), `ml` paid, `uncapped_ml` asked, `exact_ml` after the cap,
  `capped`, `doses`, `form`, `groups`, `gap_s`, `delay_s` and `at`.
- **`task_amounts_changed`**, `true` from the first trial a person's change to a task's own amount applied to; absent
  otherwise.
- **`pour_wait_s`**, how long the trial waited for the previous pour, in seconds: `0.0` when nothing was pouring, null
  on a kiosk lane's line (wl-xcon's plan Task 12, 2026-12-20).
- After the token build, **`tokens`**: the trial's balances and token changes (told before it is written).

**`fluid_ml`, which you read, is unchanged in meaning**: the trial's whole commanded difference, equal to the sum of
its `rewards[].ml`. A live view that groups trials by the size paid, or marks capped trials, can read `rewards`; none
is asked for.

---

# TOLD, NOT ASKED — the eye calibration: `mapping_version`, `interlude` lines and two new files (2026-12-23)

> From wl-xcon's branch `calibration-block`, not yet on its `main`; the design is
> [`superpowers/specs/2026-12-12-eye-calibration-block-design.md`](superpowers/specs/2026-12-12-eye-calibration-block-design.md)
> §6, §9 and §12. The full account of each file is in
> [`pending-wl-preproc-amendments.md`](pending-wl-preproc-amendments.md), "the eye maps a session puts in force".

- **Every trial's line gains `mapping_version`**: the eye map in force as the trial started, `0` while there is none, null
  in a session with no gaze.
- **Lines to leave out of a task's counts.** The dots can be run again in the middle of a task. Each such trial is a line
  with **`interlude`** `"eye_calibration"`, a key no other line has; its `index` is −1, its `block` and `condition` null,
  and every place in the run 0. A live view that counts, or averages over, a run's trials should pass them over; their
  `fluid_ml` is real and counts toward the session's fluid.
- **The session-start block is a run of its own**, its task `gaze_calibration`, code 101.
- **`eye_maps.jsonl` and `eyes_used.jsonl`** are new files in `xcon/`: each map put in force, a shift for drift among
  them, and which eyes each trial used. The map row an earlier session left has `carried` true; an `unused` row puts an
  earlier map back in force. Neither file goes out on the trial stream.

---

# TOLD, NOT ASKED — the rig's own reaction time on a trial's line, `rig_rt_s` (XC-953, 2026-12-24)

> From wl-xcon's branch `popout-scoring`, not yet on its `main`. The PI asked for it on 2026-12-06, so that a live
> panel can show reaction times from the rig's own scoring.

**A line gains `rig_rt_s`, a number of seconds, only where the trial had a reaction time.** No key at all where there
was no go, no response, or a break before the answer: read it as optional, never as 0. Nothing is renamed or removed,
and the envelope's schema stays 1.

- **From and to** what the trial's task declares (`ReactionTime`): from the frame the trial entered the state named to
  the frame it left it for an ending named, the first time it did, **however the trial ended after**, so a wrong answer
  and an abort have one too. In the pop-out search: from the frame of `GO_CUE` (4139) to the frame of `SACCADE_ONSET`
  (4098), the eye found outside the fixation window. The go's change on the screen is drawn on the frame after its code.
- **A catch trial has none**, held or not: the pop-out's definition ends on the search's saccade alone.
- **Not one thing across tasks.** The reference search ends it at a look landing on an object, and a calibration dot's
  runs from the dot to the eye reaching it. Compare within one task.
- **Its clock is the trial's frame count** at the session's frame period: a whole number of frames, no eye tracker's
  timestamp and no photodiode's; a refresh the display missed is not in it.
- **It is the rig's online estimate, and nobody has measured how good it is.** Label it so. The reaction time an
  analysis reports stays wl-xeval's, from the offline saccades.
- A line of dots run again in the middle of a task (`interlude`) carries its own; pass it over as you do that line.

```
{"block": "Crowd", "condition": "crowd", "index": 41, "outcome": "correct", "rig_rt_s": 0.2, "trial_number": 42, …}
```

**And one scoring change to know of** (XC-952, the same branch): the rig now counts a break on a catch trial
(`catch_break`) as a failure in a staircase and in the bars its suggestions stand on, as wl-xeval's `ANSWERED` does. No
line changes shape; `stepped` may be true on such a trial. Since the PI's answer of 2026-12-24 ("Yes, wrong
everywhere") it is also wrong in a block's own percent correct and in the console's right and wrong counts.
