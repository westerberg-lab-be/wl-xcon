# Setting drawings beside the editor (2026-11-20)

Status: **built, 2026-11-24/25, awaiting review** (approved by the PI, 2026-11-20) (in the UI: "C", then his answers to Q1-Q5 and Q1's refinement, "Layout
only"); the rest is marked as our call in §6 and §7. Committed 2026-11-24 on branch `drawings`, cut from `main` at
`293a66e1` (the console build's merge, "Merge first, then drawings"). Line references are to that commit's files;
`popout:` stands for wl-xtasks' `tasks/popout_search.py` at its main, `3de82c2`. This builds on the summary-and-editor
layout ([its design](2026-11-19-params-summary-editor-design.md)). The plan is
`docs/superpowers/plans/2026-11-24-setting-drawings.md`.

## 1. Intent and why

The PI, trying 57c4529 in Safari, 2026-11-20: "do you think we could add a little schematic or graphic next to
the parameter when it is selected below that shows what the parameter does? for instance, the timing ones show a
timeline for a trial and indicate where the parameter selected affects? for colors, it shows the array and
possible array configs given the colors."

Why: "it is primarily for folks to visualize a change before hitting apply. also a useful tool for folks who are
learning to use the system to play with values without hitting apply to understand how it affects the task".

More than one picture: "it may also be appropriate to have more than one schematic for a param. for instance in
a timing one, the timeline is great, but it may also be nice to have eg the non-aging distribution if that
criterion is selected".

On the mock-up (`.superpowers/brainstorm/71253-1795178057/content/preview-playback.html`, "this is looking
good"): "lets make sure that the schematics are clean and polished. i hate unpolished elements."

He picked **"C"**: the page draws the pictures from a description sent once per task, and the words about what a
change would set off come from the rig's own checks, run on the draft. **His Q1 answer adds instant estimate words
before the rig's** (§5.5).

## 2. Goals, non-goals, anti-goals

**Goals.**
1. When a setting is open in a settings tab's editor (`div.editing`, rendered by `_params`, `web.py:2962-2965`), one
   or more small drawings sit beside it and show what the setting does, with its part highlighted.
2. **They redraw from the draft on every keystroke, −/+ press, switch or tick, with nothing sent.** The draft uses the
   page's draft look, and the value in force sits behind it as a quiet outline.
3. **Every unsent draft counts**, so the drawings show what Apply all would send.
4. **The words come in two steps** (Q1, as refined). At once, an **estimate** from the layout alone, computed in the
   page and marked "estimate" (§5.5). Shortly after typing stops, **the rig's own checks run on the draft** and their
   words replace the estimate: what applying it would set off or clear ("windows overlap at 36 discs", "past the
   screen's edge"). Both are previews, never an apply.
5. Every pop-out setting gets at least one drawing (§5.3), except the ceilings.
6. **Polished**: no label overlaps another, leaves its drawing, or is cut. A browser test holds this in Chromium and
   WebKit at 1024, 1280, 1440 and phone width (§5.7).

**Non-goals.** No change to a setting's meaning or limits, to what Apply sends, or to the record. No change to any
welfare-listed item. No drawing for the ceilings. No exact panel image: the demo screen already is that
(`demoscreen.py:1-40`), and these are labeled schematics. No new dependency: inline SVG from the page's own script,
like `_profile` (`web.py:2260-2313`).

**Anti-goals.** **A draft that reads as in force.** The page's draft look (`.line.draft`, `web.py:4648`; `.box.draft`,
`4694`) stays, with "your edit, not sent" and the in-force value beside it. **A second judge.** The rig's words alone
are a verdict; they come from `check` in the rig (S9a §9's rule, `link.py:30`). The one exception is Q1's estimate:
a copy in the page of the layout checks only, held to `check.laid_out` by parity tests, always marked "estimate", and
never a verdict (§5.5). **An average pixels-per-degree.** **Blocking Apply.** Warnings over refusals: a preview never
blocks Apply. **Work in a frame.** The rig answers between trials, at most once per boundary.

## 3. Constraints

**Lab style.** Paper `#FAF8F3`, **navy `#030711`** (the lab's navy since 2026-11-21; the one before it is retired,
wl-style's `BRAND.md` §2), quiet text `#55606F`; hairline `#8894A6` for rules only, never text; teal `#0A6E6B` on paper,
`#12A5A1` on navy; magenta `#C9187B` reserved and unused. **What the page uses today** (`_CSS`, `web.py:4487-4510`):
light `--bg #faf8f3`, `--muted #55606f`, `--accent #0a6e6b`; dark `--accent #12a5a1`; but **`--ink` (light), `--bg`
and `--accent-fg` (dark) still hold the retired navy** (`web.py:4488`, `4503`, `4505`), and `--edge` and `--shadow`
write it as an `rgb()` triple with an alpha (`4489`, `4494`). The drawings use the page's tokens, so this build writes
`#030711` (and `rgb(3 7 17 / …)`) in those places (§6). The drawings' rules use the hairline as a solid color, never a tint. **Type**: Plex Sans, with Plex
Mono for numbers (`FONTS`, `web.py:4429`). Quiet means a quieter color, never opacity. **Safari**: UTF-8 is declared
first (`web.py:8975`), and the script's non-ASCII is written as `\u` escapes. **Every number is a console setting.**
The drawings show only settings, rig numbers and task literals; lane sizes are display choices. **No timing claim
without a measurement.** **Sim first**: simulator-backed tests throughout, and a `taskd` test for the rig side.

## 4. Approaches considered

The notes give only C in full, so A and B are **reconstructed** from the brainstorm. **A (reconstructed): Python draws
on each frame**, as `_profile` does (`web.py:2260`). It shows only what is in force, so a draft would need a round
trip. **B (reconstructed): the console server draws an SVG for each draft**, like `GET /color-preview`
(`color_preview`, `serve.py:893`). Each keystroke waits on a round trip, and the server holds frames, not the task
(`serve.py:7`, "keeps the latest frame"; `_State`, `serve.py:174`). **C (picked): the page draws instantly from a
once-per-task description, and the words come from the rig's checks on the draft**, preceded by the estimate (Q1).

## 5. The design

### 5.1 The once-per-task description

**Where it comes from.** A new pure module, `wl_xcon/drawings.py`, provides `describe(task, viewports) -> dict`.
`taskd` calls it once per run start, between runs, since only `taskd` holds the `Task` and the viewports.

**How it travels.** Either a new telemetry field, `drawings`, on every frame, so a page that joins late has it; or a
key on every frame and the description fetched by key. **Measured first** (`tools/measure_drawings_size.py`), and the
plan writes the rule that picks one. On every frame, `serve` puts it in `<script type="application/json"
id="drawings">`, and its fragment diff (`_send_frame`, `serve.py:2169`) sends it to each browser once per change. The
field takes **the next telemetry schema number at merge (25 if rig-readings has merged)**; main is at 23
(`link.py:300`), and build E also takes one, so it is one past whatever main holds when this merges.

**What it holds**: names and structure, never values. Values come from the frame's rows (in force and waiting) and
from the page's drafts, so one description serves the whole run.

```
{ "version": 1, "key": "<content hash>:<viewport digest>",
  "drawings": { "<setting>": ["timeline", "distribution"], ... },             // kinds, in order (§5.3)
  "timelines": { "<structure>": { "title": "One trial, a correct one",
      "path": [ {"state": "hold_fix", "time": {"kind": "wait|hold|up_to", "setting": "fix_hold",
                 "limit": "fix_hold_limit"}, "marks": ["array on"]} ],
      "branches": [ {"from": "hold_fix", "when": "looks away", "outcome": "fixation break", "then": "timeout"} ],
      "tolerances": {"blink": "blink_grace", "tracker_lost": "tracker_lost_grace"} } },
  "screen": { "viewports": [{"eye": "both", "distance_cm": D, "width_cm": W, "height_cm": H, "ahead_cm": [x, y]}],
      "background": "#000000",
      "stimuli": [ {"name": "fix", "at": [0, 0], "looks": "fix_look", "act_looks": "fix_act_look"},
                   {"name": "search", "at": [0, 0], "array": {"n": "set_size", "radius": "ring_radius",
                    "size": "disc_size", "phase": "array_rotation", "target": 0}} ],
      "windows": [ {"name": "fix", "at": [0, 0], "radius": "fix_window"}, {"of": "search", "scale": "object_window"} ] },
  "looks": { "fix_look": [ {"shape": "disc", "size": "fix_size"}, {"shape": "ring", "outer": "fix_size",
             "inner": "fix_hole"}, {"shape": "square", "size": "fix_size"} ], "fix_act_look": [ ... ] },
  "colors": { "pool": "pairings", "luminance": "color_luminance", "fraction": "distractor_fraction",
              "linear": { "blue": [r, g, b], ... } },               // each hue's linear sRGB at the set's luminance
  "specials": [ {"share": "target_absent_percent", "structure": "target_absent"}, ... ],
  "plan": { "up": ["move_up_bar", "move_up_window"], "back": ["move_back_bar", "move_back_window"],
            "margin": "suggestion_margin", "staircases": [ {"stage": "Fade-in", "setting": "distractor_fraction",
            "floor": "fade_in_floor", "end": 1.0, "step": "fade_in_step", "down": "staircase_down",
            "up": "staircase_up"}, {"stage": "Crowd", "setting": "set_size", "floor": "crowd_floor", "end": 12, ...} ] },
  "estimate": [ {"code": "crowded-array", "subject": "search", "kind": "ring_spacing", ...}, ... ] }   // §5.5
```

**The timeline's path.** `describe` walks from `Trial.start` to the structure's correct outcome (`CORRECT`, or
`CORRECT_REJECT` for a catch). Along the way: `After(P(x))` is a wait of `x`; `Hold(w, P(x))` is a hold of `x`, with
its `After` sibling as the limit; `Entered`, `Exited` and `SaccadeTo` run "up to" the `After` sibling
(popout:630-745: `between`, `await_fix`, `hold_fix`, `delay`, then the search's `go`, `flight`, `on_target`, or the
catch's `go`).

Every other edge is a branch: to the error state that runs `_timeout` (`early`, `wrong`, `astray`, `broke`,
`false_alarm`; popout:285-289), or straight to its outcome (`await_fix`'s `fix_acquisition`, a hold's limit). The walk
reuses `actions_of` (`task.py:1519`) and the guard words `review.render` uses (`_guard_label`, `review.py:82`;
`render`, `review.py:287`). `review._timeline` has no execution order (`review.py:225-272`), so the walk itself is
new. Segments take the plain name of the setting that times them (`ParamRow.label`), so no state needs new words.
**Marks are named from the event codes** (Q3): each `Mark`'s name in `tasks/allocation.py` turned into words,
lowercased with spaces (`ARRAY_ON` → "array on", `GO_CUE` → "go cue"); outcome codes are not drawn as marks, since the
trial's end is labeled by its outcome. No wl-xtasks change.

### 5.2 The drawing kinds

Each drawing has a caption, which adds "your edit, not sent" while a draft stands, and one key line with a word for
every swatch.

1. **Trial timeline** (the mock-up's; Q2, **one correct trial**): a bar in seconds, one segment per path state. A
   fixed wait is solid. An "up to" wait is hatched. A drawn wait is solid to its shortest and lighter to its longest.
   The opened segment is teal and the in-force value a dashed outline. A zero-length state (`go_delay` 0) is a tick,
   labeled in an upper lane. Errors drop below to "timeout 2.00 s". A limit is a tick past its hold, behind an axis
   break when it is far off scale. Variants: **the catch trial, for the catch settings and shares only**, and an
   allowance strip for the graces.
2. **Distribution**, on the drawn side: density and hazard against flat, as `_profile` draws them, but from the draft.
   It uses a JS port of `variation._build` (`variation.py:767-809`), held to `variation.profile` (`:810`) by a parity
   test, and is captioned "the declared distribution, not a measurement" (`_PROFILE_SAID`, `web.py:2257`).
3. **Screen to scale**: the panel in centimeters, as `demoscreen` draws it (its docstring, `demoscreen.py:17-26`).
   Positions use `D·tan` per axis (`cm_of`, `:112`), and objects sit at `on_circle_deg` (`geometry.py:928-958`). Each
   disc, window or ring is a true-angle circle of its own size about its own center (`_circle`, `:127`). Every size is
   drawn at its place, with no average ppd, and the ports are held to Python on a grid. A drawn direction
   (`array_rotation`, popout:947) is a faint band around the ring. A stereoscope shows both eyes.
4. **Fixation close-up**: the hold and act looks side by side, magnified at true angle, with a 1° scale bar.
5. **Color pairings** (the mock-up's): one small array per ticked pairing, captioned "blue among red". Added pairings
   are framed in teal, and removed ones struck through. Swatches are each hue's linear sRGB, scaled by the draft's
   luminance and fraction and then encoded. This is exact up to a flagged gamut clip, and held to
   `photometry.srgb_hex` (`photometry.py:1227`). Saturation (CAM16-UCS, `saturated_xy`, `photometry.py:1098-1120`) is
   asked of the server, as `/color-preview` is (`serve.py:893`). **Drawn in color, marked approximate** (Q4): every
   colored drawing says `COLOR_APPROXIMATE` (`web.py:2314`).
6. **Brightness pair**: the odd disc and a distractor at the draft levels, each with its cd/m².
7. **Shares**: a 10 × 10 grid, each kind with its own fill and pattern. The rest are "normal search" (`NORMAL_REST`,
   `web.py:3624`). **Past 100, the overflow is drawn** (Q5): the 100 cells, then the overflow as outlined cells beyond
   them, with the words of what past 100 means.
8. **Answers counted**: `window` cells with the bar's cell marked ("40 of the last 50") and the margin as a band.
9. **Staircase**: levels from floor to hardest, held to `Steps` (`task.py:2514`) and shown as brightness pairs or tiny
   rings, plus an example walk of the rule, labeled as an example.

### 5.3 Every pop-out setting and its drawing(s)

| Setting (section) | Drawing(s) | Highlighted / note |
|---|---|---|
| `inter_trial`, `fix_acquisition` (Timing) | 1 | the blank before the trial; the "up to" find, its no-fixation branch |
| `fix_hold` | 1, then 2 when drawn | hold segment and drawn range; 2 is the PI's non-aging example |
| `go_delay` | 1 | delay segment; at 0, "array on · go cue" as one tick |
| `response_deadline`, `target_hold` | 1 | "up to" from the go; the hold on the odd disc, then reward |
| `timeout` | 1 | every error branch's blank, together |
| `blink_grace`, `tracker_lost_grace` | 1 (allowance strip) | the gap a grace lets pass |
| `fix_hold_limit`, `target_hold_limit`, `landing_limit` (Timing/bounds) | 1 | the limit tick past its hold or flight |
| `catch_hold_limit` | 1 (catch) | the limit tick past the catch hold |
| any timing setting on its drawn side | 1, then 2 | as `fix_hold` |
| Special trials group (4 shares, `catch_hold`) | 7, then 1 (catch) | the share or catch hold focused |
| `fix_window`, `object_window` (Gaze windows) | 3 | the fixation window; each disc's, at its own radius |
| `fix_look`, `fix_act_look`, `fix_size`, `fix_act_size`, `fix_hole`, `fix_act_hole` (Stimuli/fixation point) | 4, then 3 | the look, size or hole |
| `fix_color`, `fix_act_color`, `fix_saturation`, `fix_act_saturation`, `fix_luminance`, `fix_act_luminance` | 4 | the look's color and cd/m² |
| `disc_size`, `ring_radius` (Stimuli/array) | 3 | disc (windows follow it) or ring distance, dimensioned |
| `set_size`, `array_rotation` | 3 | the ring at the draft count; the direction band or one direction |
| `odd_color`, `distractor_color`, `pairings` (Colors) | 5 | the pairing named; pairings added or taken off |
| `color_luminance`, `distractor_fraction` | 6, then 5 | every color together; the distractors only |
| Move up group, Move back group, `suggestion_margin` (Training/bars) | 8 | that bar over its window; the margin bands |
| Staircase group (Training/staircases) | 9 (rule) | right in a row, wrong in a row |
| `fade_in_step`, `fade_in_floor`, `crowd_step`, `crowd_floor` | 9 (levels) | the stage's step or floor |
| Ceilings (`reward_correct`, `out_of_cage`) | none | welfare-listed; not in this build |

These are all 52 of the pop-out's own settings at wl-xtasks `3de82c2`, its four groups (popout:957-970), and the
two ceilings' rows.

`describe` assigns kinds from structure, not from this table:

| Setting | Kind |
|---|---|
| a wait in seconds | 1 |
| a size or window | 3 |
| a pool | 5 |
| a share | 7 |
| a plan setting | 8 or 9 |

Other tasks therefore need no list. A setting it cannot place says "no drawing for this setting yet", and a test
fails if any pop-out setting does.

### 5.4 How the draft drives a redraw

The `input` listener already calls `refresh(box)` (`web.py:8570-8577`; `refresh`, `6166`), and `draftOf(box)`
(`web.py:6001`) builds the commands Apply would send. The drawing hooks those same calls. It merges the rows in force,
then the staged values, then every box's `draftOf`, and redraws in one `requestAnimationFrame` without a fetch.

The pane sits in `.editing`, outside the boxes. **`patchCards` (`web.py:6628`) keeps it on a frame that changes boxes
in place, but rebuilds the tab around the dirty boxes when a frame lays the boxes out anew** (a setting come or gone,
a section moved), so the pane is drawn again after every `patchCards`, not assumed to survive it. A frame redraws it
only if a value it reads moved. A draft that cannot send is drawn at the value in force, with its refusal words.

### 5.5 Where the words come from: the estimate, then the rig

**The estimate (Q1 as refined, "Layout only").** A JavaScript copy, in the page, of the **layout** checks only: off
screen (`stimulus-off-screen`), crowding (`crowded-array`), gaze windows reaching or overlapping
(`answer-window-reaches-objects`, `overlapping-windows`), touching (`objects-touch`), shares past 100%
(`specials-over-100`). It reads only numbers already in the description (its `estimate` relations) and the merged
values, and is held to Python's `check.laid_out` (`check.py:994-1044`) by parity tests. It is shown at once, **marked
"estimate"**, and says outright that it does not judge whether trials can still be completed or colors shown; only the
rig's words (between trials, or at once while paused) say that. **With nothing to estimate it never says "nothing to
warn of"**: it says what it checked. It compares the draft with the layout in force, as the rig does.

**Endpoint.** `POST /draft-check` takes `{"seq", "changes"}`, every draft's commands as `draftOf` builds them. It
writes nothing, so any page showing the settings may ask, as for `/color-preview` (`serve.py:1997-2000`). It is
sent after typing stops, with one in flight, and a stale answer is dropped.

**In the rig.** `serve` passes it to `taskd` as a new link message, `Judge`. **Not a command.** It has no `by` and is
never recorded, staged, put on the feed, or written to `warnings.jsonl`. **When.** `taskd` answers it at its next
boundary, after that boundary's commands, the newest one per asker. It never runs in a frame and never delays a
command. **What it checks.** The same as a real change: each value alone, its declared range (`_beyond_range`,
`taskd.py:2251`), `_possible` (`taskd.py:2394`), then `check.laid_out` (off screen, crowding, windows reaching discs,
touching, shares past 100, colors out of reach). **Against what.** What every offered change leaves (`Session._ahead`,
`taskd.py:2786`), compared with the layout in force as `_laid_out` does (`taskd.py:2592-2671`). **One refactor.**
`_laid_out` and `_beyond_range` both judge and accept warnings. Their judging becomes a pure function each, and only a
real change accepts. No welfare-listed item changes (`Session.set`, `Session._hold` and `Session._command`'s two
listed parts are bypassed, never edited).

**Answer.** `{"seq", "at_trial", "new", "cleared", "refused"}`, each finding in the rig's words. **Shown as** a gist
(`_gist`, `web.py:2652`), with the whole sentence on a click: "If applied: ⚠ …", "Would clear: …", "The rig would
refuse this: …", or "Nothing new to warn of" (the rig's words alone). **They replace the estimate.** **While
waiting**: "checking… the rig answers between trials", under the estimate. Older words turn quiet, "(before your last
edit)". **Timing.** Paused or idle, the rig answers at its next poll. During a trial, at the trial's end. **Cost.**
`tools/measure_draft_check.py` times the heaviest drafts on the sim, with results in `docs/measurements/`, before the
code that answers during a run is built. If a judge would eat into the gap between trials, the rig answers only while
paused, the page says so, and the estimate stands until then. **The same budget binds the paused pass** (the PI,
2026-11-25, "Make it fast or turn it off"): a judge there lengthens a pause's response to Stop, Resume and a manual
reward just as it lengthens the gap between trials. If a judge would not fit there either, the rig judges no draft
(`estimate-only`) and the page says plainly that the rig's checks of drafts are off for now and only the estimate is
shown. Measured over on 2026-11-25 (`docs/measurements/dev-machine/2026-11-25-draft-check.md`), that is how it
ships until XC-595.

### 5.6 Layout beside the editor

`.editing` becomes a grid: the box at `minmax(300px, 0.9fr)`, the drawings at `minmax(0, 1.3fr)` up to 640 px,
stacked when there are several. The main column is the shell's first (`.shell`, `web.py:4579`: the main column beside
a 250 px column, 200 px below 1100 px). By the CSS's arithmetic, to be checked in the browser, the drawings get about
420, 560 and 640 px at 1024, 1280 and 1440. Below 900 px the shell is one column (`web.py:4581`) and the drawings sit
under the box, tested at 390 × 844.

Each drawing is laid out at its container's real width rather than a scaled viewBox, so text stays 11–12.5 px. A
`ResizeObserver` relays it. A minimum pane height per kind keeps the editor's top still.

### 5.7 Labels that never collide, and the test that holds them

**Placement**, deterministic and greedy:
1. Measure text in the page's fonts (`FONTS`, `_FONT_FACES`, `web.py:4429-4479`) after `document.fonts.ready`, and
   relay on `loadingdone`.
2. Put a label inside its segment if it fits with 4 px to spare.
3. Otherwise put it in the first of three upper or lower lanes where it clears placed labels by 6 px and stays inside,
   on a leader line.
4. If nothing fits, use a numbered marker and put the words in the key. Text is never cut or shrunk.
5. The screen to scale labels only the opened dimension, along the widest gap between discs.
6. Small multiples wrap, each cell as wide as its caption.

**The test.** `test_drawings_never_overlap_or_leave` extends `test_no_text_passes_its_box_at_three_widths`
(`tests/test_page_browser.py:4018`), using the pop-out's own rows (`_popout_session`, `:3845`). **Where it runs:**
`WIDTHS` 1024, 1280 and 1440 by 800 (`:3833`), plus 390 × 844, in Chromium and in WebKit (`WLX_BROWSER=webkit`).
**What it does:** for each summary line on both tabs, it clicks, waits for `data-drawn`, and asserts: no SVG `text` box
overlaps another; each text box is inside its `svg`, inside the pane, inside the editor; no text is under 11 px;
leaders end on their labels; nothing scrolls sideways. **Stress drafts**, each checked the same way: `go_delay` 0 and
3 s; `fix_hold` 0.75–1.25; `timeout` 60; `set_size` 36; `ring_radius` 30; every share 30; 12 pairings; distractors at
100%; `move_up_window` 200; `crowd_step` 1 with floor 1. **Why it is new:** the old test skips SVG (`:3951`).

Alongside it: JS-port parity in both engines, the estimate's among them. A "nothing sent" test: typing posts no
`/commands`. A rig test that a `Judge` changes nothing staged, recorded, fed or in `warnings.jsonl`, and finds what a
real `set` would. The mutation gate on `drawings.py` and the judge, on CI, its output read. WebKit screenshots for the
PI.

## 6. Decided by us (each to be told to the PI in one line)

**Drafts** are teal and dashed, as the page draws them, not amber as in the mock-up. **The in-force value** is a quiet
gray outline. Magenta is unused. **Segments** are named by the settings that time them. **Not in this build:**
Runtime's narrow pinned editor, and the ceilings: they are welfare-listed, so they get a reviewed feature of their own.
**A preview never blocks Apply.** **The timeline** shows one correct trial, and the catch trial only for catch
settings and shares. **The page's retired navy is replaced** by `#030711`, and its `rgb()` triples by `rgb(3 7 17 / …)`
(§3), since the drawings stand on those tokens; the dark theme's other surfaces (`--surface #112037`,
`--surface-2 #152743`) are not the lab's dark-mode steps, and aligning them is a change to the whole console, left to
a backlog line.

## 7. Left to the builder

Field names. Lane, padding and pane sizes. Share fills that are distinct in grayscale. The axis-break threshold and
the hatching. `Judge`'s socket and the quiet interval. **Decided by measurement, by the plan's rules:** the
description on every frame or as a key plus a fetch; whether the rig judges drafts during a run or only while paused.

## 8. The questions asked (the record; answered in §9)

**Q1. The rig gives the words, and during a trial it answers only when the trial ends.** The picture is always
instant; the words can lag by up to a trial while running, and arrive quickly while paused. (a) The rig's own checks,
with "checking… between trials". (b) A copy of the checks on the console computer: instant, but it may disagree with
the rig. (c) Instant "estimate" words, replaced by the rig's. *Recommended (a).*

**Q2. Which trial the timeline shows.** (a) One correct trial, with errors as drops. (b) A correct trial beside an
error trial. (c) Every structure as small rows. *Recommended (a), plus the catch trial for the catch settings.*

**Q3. Plain words for the timeline's marks** ("discs on", "go"). (a) A short `label=` per stimulus in the task file,
which is a wl-xtasks change. (b) Words from the event codes ("array on"). (c) The code names ("search shown").
*Recommended (a), falling back to (b).*

**Q4. Colors are on the sRGB standard, not the rig's measured panel.** (a) Draw in color, marked "approximate". (b)
Draw outlines with names. *Recommended (a).*

**Q5. Shares past 100.** (a) Draw the 100 plus an outlined overflow. (b) Draw the 100 and say the rest in words.
*Recommended (a).*

## 9. The PI's answers, 2026-11-20 (in the UI), folded into §2-§5

- Q1: **"Instant estimate, then rig"** (c, not the recommendation), refined after the builder check to **"Layout
  only"**: the estimate is the layout checks alone, in the page, marked "estimate", saying what it checked and what it
  does not judge (goal 4, §5.5).
- Q2: **"One correct trial"**, errors as drops; the catch settings show the catch trial (§5.2 item 1).
- Q3: **"From the event codes"**, no wl-xtasks change; names from `tasks/allocation.py` turned into words, the
  builder's call (§5.1).
- Q4: **"In color, marked approximate"** (§5.2 item 5).
- Q5: **"Draw the overflow"** (§5.2 item 7).
