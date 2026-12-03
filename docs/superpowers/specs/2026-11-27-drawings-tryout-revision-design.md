# The drawings' try-out revision (short design, 2026-11-27)

Status: **built 2026-11-28, awaiting review** (approved by the PI, 2026-11-27, "Go ahead", in the UI; built on `drawings`, with wl-xtasks `drawings-revision`). Builds on the setting drawings (`2026-11-20-setting-drawings-design.md`, built on
`drawings` at `6190af59`) and on wl-xtasks' pop-out search (`tasks/popout_search.py`, main `3de82c2`).

## Why

The PI tried the drawings in Safari on 2026-11-27 and asked for six edits. His words, then his answers in the UI.

1. "Labels like 'hold on the odd disc' are too task specific, and should be more general. e.g. hold target." He
   chose **Rename in the task**.
2. "there is a lot of explanatory text occupying space. reduce or remove to simplify the display. It could be
   interesting to have a toggle near the top that turns on/off explanatory/tutorial text". He chose **Off at
   first**.
3. "I don't understand odd disc direction. it should be target direction for one. How do i set it so that the array
   only occupies a certain config but the target can be in any of the specific positions within that set?"
   (a 4-disc array at either 0/90/180/270 or 45/135/225/315, with the target in any position of the two). He chose
   **Two clear settings**.
4. "can we make the 'moments of the run' box called something else? eg Log? and make it collapsable."
5. "choosing disc color doesnt seem to update the visualization".
6. "if we have distractor brightness, we should also have a target brightness. target/distractor settings should
   always have the equivalent setting for the other." He chose **Base plus two percents**.

## Goals

1. **General names (wl-xtasks).** The pop-out's labels and help say "target" wherever they now say "odd disc" or
   "odd one":
   - Target hold, Target hold limit, Target direction, Target color, Target alone trials, and so on.
   - Setting *names* stay. They are the permanent keys the record and the console use.
   - The timeline names its segments by these labels, as it does today.
2. **Two array settings (wl-xtasks, and wl-xcon where the engine needs it).** "Array layouts" replaces "Odd disc
   direction" (`array_rotation`): a list of ring turns in degrees, one taken each trial (a listed draw, as any
   drawn setting is set). "Target position" is new. It is either "any", meaning each trial the target is placed
   among the ring's positions with equal chance, or one chosen position.
   - Each trial takes a layout, then the target's place within it.
   - The record keeps the trial's layout and the target's position, as it keeps the direction today.
   - The screen drawing shows every layout in the list. The opened setting is lit.
   - The PI's example is layouts 0 and 45 with set size 4 and position "any".
3. **Twin settings (wl-xtasks).** "Color brightness" stays in cd/m², and the target and the distractors each take
   a percent of it: "Target brightness" (new, starting at 100%) and "Distractor brightness" (as now).
   - The rule is the PI's: every target setting has its distractor twin and the reverse.
   - The build checks the pop-out for any other unpaired target or distractor setting, and adds the twin for each
     one it finds.
   - The Fade-in staircase still steps the distractors' percent.
4. **Explanations switch (wl-xcon).** An "Explanations" switch near the top of the console, **off at first**,
   remembered by each browser in guarded storage.
   - Off: each drawing shows its picture, its numbers and the opened setting's label only. Keys, captions'
     explanations, the estimate's "checked" and "limits" lines, and similar tutorial lines are hidden.
   - On: all of it shows.
   - Every drawing's wording is trimmed to the essentials either way.
   - The estimate's own verdict lines ("would warn", "would clear") stay visible with the switch off, still marked
     "estimate".
5. **Log (wl-xcon).** "Moments of this run" is renamed "Log" and becomes collapsible. Its open or closed state is
   remembered per browser as above, open at first.
6. **The color bug (wl-xcon).** Choosing the target or distractor color without applying redraws the pairings, with
   the chosen color's arrays lit as a draft. A browser test reproduces it first, and the fix lands behind that test.

## Non-goals

No change to:
- any welfare-listed item;
- what Apply sends, except the new settings' own values;
- the setting names already in records.

The rig's draft judge stays off (the PI, 2026-11-25).

## Constraints

Every rule of the drawings spec holds:
- polished visuals, with the overlap matrix in both engines;
- no average pixels per degree;
- every number a console setting;
- warnings over refusals;
- US English;
- Safari's UTF-8.

The wl-xtasks change and the wl-xcon change merge together, because main's CI reads wl-xtasks' main. Before
then, the branch's CI reads wl-xtasks' branch of the same name, `drawings` (`.github/workflows/ci.yml`, since
2026-12-03: a branch named like ours, else main). New pop-out
settings are curated with the PI. These are his.

## Left to the builder

The engine's way to draw "any" position when the set size changes by trial or by staircase. Which tutorial lines
hide. The switch's place in the top bar.
