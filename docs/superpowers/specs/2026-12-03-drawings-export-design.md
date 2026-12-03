# The drawings export for wl.works (design, 2026-12-03)

Status: **approved by the PI, 2026-12-03 ("Approve it", in the UI); plan next.** Backlog XC-613. Built after the paradigms build
(`2026-12-02-paradigms-design.md`), on top of its `wlx describe` and `tasks/index.json`.
Depends on the setting drawings (`2026-11-20-setting-drawings-design.md`, branch `drawings`) being on main.

## Why

On a task's page, the PI wants wl.works to show what the task looks like: "the specific tasks have drawings in
xcon as to what the task looks like and what the timelines look like. It is probably worth having some drawings
that are taken from xcon" (to wl.works, 2026-12-03). His answers there (wl-works spec
`2026-12-03-paradigm-pages-design.md` §8, answers 19-23):
- all four kinds of drawing;
- **live drawings with the settings**, over the recommendation of fixed pictures;
- **exact images per step** as well;
- the drawing code kept as a **reviewed copy** in wl.works, checked regularly for updates;
- drawings as a **later stage**, wl.works' 18d-3.

wl.works cannot run wl-xcon. It reads `tasks/index.json` from wl-xtasks hourly. So wl-xcon must write everything
the page draws from, as data and files, beside that index.

## Goals

1. **Live-drawing data.** For each task, `tasks/index.json` carries what `wl_xcon/drawings.js` needs, so it can draw
   in a page that is not the console:
   - `drawings.describe(task, viewports, allocation=…, geometry=…)` for the task's setup (rule 4);
   - the reference rig's viewports;
   - the setting rows at the task's own start values, as the console's merged rows hold them
     (`web._drawn_value`, the encoder the console uses).
   Each config carries only its own setting rows, since a description is names and structure, never values.
   - The rows are as they stand at a **plain run's first trial**, never a plan's: shapes are present, so the
     drawn-time and other distribution drawings show. Between-runs rows would hide them.
   - There is **one description per setup the task uses**, at most two (direct and stereoscope). Each config
     names its setup (rule 4).
   - The index also carries what `drawings.js` reads from the console besides the description:
     - the drawing words (`web.DRAWING_WORDS`);
     - the CSS color tokens it draws with (from `web._CSS`);
     - the fixation close-up's swatches (the answers `GET /look-preview` gives) at the task's own values and at
       each config's.
   - The live drawings stay **editable**, as the PI chose ("redraw as a member changes a value"). The swatches
     need wl-xcon's color arithmetic, so they show only at saved values. For a tried value, the close-up says
     "swatch shown at saved values only" (wording left to wl.works).
2. **The drawing code's identity.** The index names the `drawings.js` the data was made for: `DRAWINGS_VERSION`, the
   file's SHA-256 together with the words and tokens in goal 1 (one hash over all three, so a change to any of them
   is seen), and the wl-xcon commit that last changed any of them. It is not HEAD, so an unrelated merge changes
   nothing. wl.works compares these on each read (its §8.2).
3. **Exact images.** The PI chose "a few example trials" (2026-12-03), so the task's own values and each config get
   **three example trials**:
   - Each trial is a real draw by the engine, exactly as a rig would draw it, from a fixed seed per trial (seeds 1, 2
     and 3), so the same code always gives the same pictures.
   - Each is a **correct trial**: the simulated animal answers right, as in `wlx demo`.
   - Each gets **one image per step, a step being each time the screen changes** (e.g. fixate, array on, go, reward).
     The image is the screen at the step's start, drawn by `demoscreen.draw` and `demoscreen.png`, the demo's exact
     drawer, on the reference rig.
   - Catch trials and every other special trial are not pictured. A seed that draws one is skipped, and the next
     seed is taken, so the pictures are always three regular correct trials. The index records the seeds used.
   - An image is the **bare screen**, exactly what the animal sees: no window outlines and no labels. A
     stereoscope image is the whole screen with both eyes' halves, as the panel shows them. The rig and color
     labels are wl.works' caption.
4. **Which setup** (the PI, 2026-12-03, "whichever the config is for"). A task, or a config at its values, is
   **for the stereoscope** when any of these holds:
   - any stimulus or window shows to one eye only (`eye` is `"left"` or `"right"`);
   - any item has a per-eye position (`at_left`/`at_right`);
   - the two eyes' backgrounds differ (`background_left` ≠ `background_right`).
   Otherwise it is **direct**. A setting that decides `eye` is read at the config's values. If only some example
   trials draw a one-eye value, the config is stereoscope.
5. **The reference rig.** The images and live drawings name the rig they assume: main's PG32UCDM3 at 57 cm, in the
   stated setup, and say "colors illustrative unless calibrated" (wl.works' label). Images are drawn at a preview
   width through `viewport.preview`, never drawn full and then scaled. The width is a builder's call, settled by
   the measurement in goal 7.
6. **Where the images live** (the PI, 2026-12-03, "In wl-xtasks, beside the index").
   - They are written under `tasks/drawings/` in wl-xtasks, beside `tasks/index.json`. The index lists each image's
     path, SHA-256, trial seed, step name and setup.
   - **Produced and committed by GitHub, automatically** (the PI, 2026-12-03, "Automatically, always current").
     A Mac's drawer is not guaranteed bit-identical to Linux, so images are never made by hand.
     - wl-xtasks' workflow regenerates the index's drawing parts and the images on Linux. It runs:
       - on each push to wl-xtasks' main;
       - when wl-xcon's main changes; triggered from wl-xcon's CI after a merge, or by a schedule if that trigger
         is not possible (the builder checks).
     - When anything differs, the workflow commits the result to wl-xtasks' main as a labeled bot commit
       ("Redraw wl.works' pictures for wl-xcon <commit>"). It never edits anything else.
   - On a pull request or a branch, the check compares and reports what would change; it does not fail the
     author for a difference only wl-xcon caused.
   - Superseded images stay in git history; nothing is purged (wl.works' §8.3).
7. **Measured before promised.** Before anything is told to wl.works or merged, measure on the current library:
   - the count of images;
   - the bytes per image and in total;
   - the repository growth per typical task change;
   - `wlx describe`'s added time.
   Commit the measurement under `docs/measurements/`. If the growth is large (say more than a few MB a year at the
   lab's pace of change), stop and bring the PI the separate-branch option below.

## Non-goals

- No change to the console's drawings or to what Apply sends.
- No rig checks or verdicts in wl.works. Its page shows none (§8.1).
- No Python port of `drawings.js`.
- No headless browser in the export: the live drawings are drawn by wl.works, and the images by Python.
- No change to any welfare-listed item.

## Anti-goals

- An image that differs from what a rig would show at those values.
- A hand-edited image or index entry.
- A number stated about size or time without the measurement.

## Constraints

Every drawings-spec rule holds:
- no average pixels per degree;
- US English;
- UTF-8 first;
- polished visuals: an image's labels never overlap or cut.

The paradigms build's checks on `tasks/index.json` hold. The images' determinism holds on the platform CI runs on,
Linux. Whether the macOS drawer is bit-identical is measured, not assumed. If it is not, CI on Linux is the
reference, and the local `--check` says so.

## Approaches (decided)

| | Where the images live | Trade-off |
|---|---|---|
| **Chosen** | Committed in wl-xtasks beside the index; CI checks them | Simplest, never drifts, history keeps old images. The repository grows; goal 7 measures it first. |
| Considered | A separate wl-xtasks branch holding only the current set | Small history, but old images are lost unless wl.works copies them. The fallback if goal 7's growth is large. |
| Considered | A GitHub release per change | Nothing in git, but releases accumulate, and it works unlike the index. |

Also asked and decided:
- who updates the images: GitHub, automatically, over deliberate version bumps (2026-12-03);
- which trial: a few real example trials, over one fixed draw or middle values;
- which setup: whichever the config is for, over both setups or direct only.

## Left to the builder

- The image width.
- How "a step" is found from the trial structure and the simulated run (each change of shown screen).
- The index field names, following the paradigms index's camelCase.
- How seeds map to the engine's random stream, so that seed n is the same trial on every machine.
- Calls made in this design (the PI may overrule):
  - three trials;
  - seeds 1-3;
  - no special trials pictured, the next seed taken;
  - a config is stereoscope if any of its example trials draws a one-eye value;
  - rows at a plain run's first trial;
  - one description per setup used;
  - swatches at saved values only;
  - bare-screen images;
  - the identity is the commit that last changed the drawing code, words or tokens.
- The reference rig follows `wlx demo`: stand-in housings for direct viewing, and REFERENCE's half-IPD for the
  stereoscope.
- The layout estimate is left out of the export, because wl.works shows no verdicts.
