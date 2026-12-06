# Base analyses: every task's own first look at a session (design, 2026-12-06)

Status: **approved by the PI, 2026-12-06** ("Approve it", in the UI); the package is **`wl-xeval`** (his pick), its
repository created under westerberg-lab-be and registered in wl-orchestrator on his "Yes, create it". The first of three projects the PI set out on 2026-12-06, in
this order: the base analyses, then the integration gate, then the task builder. Written in wl-xcon's design
folder until the new package exists; it moves there with its first commit.

## Why

The PI, 2026-12-06: a task is not finished without "a 'base' set of analyses, behavioral and neural if present,
incorporated into the task design so that once preproc has run, the xtasks specific base analysis can be auto
run". The base set must be "at least enough to (1) understand what the monkey is doing and how well and whether
it is in line with the task objectives and (2) to ensure that you can rapidly eval the neural data to ensure it
is high quality session to session". It is also the ninth check of the coming integration gate. With that
gate, a task built in the builder enters wl-xtasks without the PI's review, so its analysis must exist and run.

## Goals

1. **Shared analysis blocks** in a new Python package. The PI chose "a new package, run after wl-preproc" and
   Python. Its name is `wl-xeval` (the PI, 2026-12-06), beside wl-xcon, wl-xtasks, wl-xviz and wl-xpreproc.
   - Blocks are modular and shared across tasks, as task parts are.
   - Each task picks the blocks it includes. The PI: "much like the task code itself, many of the base analyses
     can be built modularly and shared across tasks and tasks can select which base analyses it should
     include".
2. **A task declares its analyses and its expectations.** A wl-xtasks task names its blocks, with their
   settings, and states what "in line with the task's objectives" looks like (the PI, "Yes, declared in the
   task").
   - Every threshold is a setting, the PI's rule that every number is adjustable.
   - Each expectation carries its literature citation, by key from the reference library.
3. **The base set**, from the PI's answers for the pop-out (2026-12-06). These are the first blocks:
   - **Behavior summary:** percent correct, error types (wrong target, fixation break, no fixation), trials per
     stage, over the session and by block.
   - **Reaction times:** saccade latency by set size, stage and target color, as distributions, not only means.
   - **Staircase and training:** the staircase's path and where it settled, the stage reached, and the
     comparison with the animal's previous sessions.
   - **Session statistics:** total trials, session length, rewards and the like.
   - **Eye dynamics by trial type:** microsaccades and pupil.
   - **History on the task:** performance since the animal's first session on it, across days, weeks, months
     and years, with training steps marked.
   - **Neural basics**, when recordings exist:
     - responses aligned to array onset and to the saccade;
     - target in versus distractor in, for each site;
     - per-unit response profiles and rasters.
   - **Neural quality:**
     - unit yield and isolation;
     - signal and noise;
     - stability over the session;
     - responsiveness;
     - waveforms;
     - the unit quality metrics of Siegle et al. 2021 [@siegle2021survey], its Extended Data (ISI violations,
       presence ratio, amplitude cutoff, isolation distance and the rest).
     - Each is compared with recent sessions on the same probe.
4. **Run after wl-preproc.** When wl-preproc finishes a session, the runner runs the session's task's blocks and
   writes a **report folder beside the session's NWB** (the PI's pick of approach 1):
   - each block's numbers (JSON) and figures;
   - each expectation marked met or not met.
5. **What people see on wl.works** (the PI's picks):
   - a **session report** page;
   - a **per-animal history page** for each task (day, week, month or year views, with training steps
     marked);
   - **flags** when a session departs from the animal's recent pattern, on wl.works and optionally by
     email.

## Non-goals

- No task-specific scientific analysis. Base means enough for (1) and (2), nothing more.
- No change to wl-preproc's processing. Analyses read what it writes.
- No live view during a session. That is wl-xviz's job.
- No DataJoint tables for results (approach 2, not chosen). The existing database may be read, for example to
  list an animal's sessions.

## Anti-goals

- A failing analysis that blocks or alters preprocessing or the record.
- A met / not met verdict on an expectation nobody can see the basis of.
- A flag that cries wolf so often it is ignored.

## Constraints

- Python, the lab's dependency policy, and a license entry per new dependency.
- Read wl-preproc's NWB and its listing through its own published readers, not by guessing the file layout.
  Read its source before specifying against it.
- No timing or size claims without a measurement.
- Citations by key from wl-xcon's `docs/references/library.bib`.
- US English. Polished figures in the lab's style (wl-style's figure series and colors).
- Every block is tested against simulated sessions, the session fuzzer's and the reference sessions
  wl-preproc already reads, and can be shown to fail.

## Approaches (decided)

| | Results kept as | Trade-off |
|---|---|---|
| **Chosen** | A report folder per session: JSON numbers and figures beside the NWB; history and flags built from those files | Simple, inspectable, testable, easy for wl.works to read; history reads many small files (fine at our scale) |
| Considered | DataJoint tables, filled automatically | History and flags are natural queries; figures still need files; DataJoint is mid-migration (wl-preproc's notes) |
| Considered | One notebook per block, rendered to HTML | Readable by scientists; hard to test and to flag from |

## Decided after the builder check (2026-12-06)

The PI's answers:
- **Saccades:** wl-preproc's offline detection defines reaction time and microsaccades alike ("Offline for
  everything"). The report notes where an offline RT disagrees with how the rig scored the trial, so the reader
  can see it.
- **Receptive fields:** "target in versus distractor in" uses a receptive-field mapping run in the same session.
  If none was run, that block says so and is skipped, and the rest of the report runs.
- **Neural comparisons:** a session is compared with recent sessions of the **same animal in the same brain
  area**, whatever the probe.

Calls made here (the PI may overrule):
1. **Read wl-preproc's numbers, never recompute them.**
   - wl-preproc's own design already plans unit quality metrics (its §6.5, `spikeinterface.qualitymetrics`; a
     `QualityMetrics` table exists), per-session summaries (§6.7: yield, drift, noise, a behavior summary) and a
     `behaviour` job wl.works requests (§11.4, Plan 18b).
   - The base analyses read and compare those numbers and add only what wl-preproc does not compute.
   - The behaviour job and this package are coordinated with wl-preproc, so the work is not built twice.
2. **wl.works triggers the run,** after wl-preproc finishes. wl-preproc never starts work itself; wl.works is the
   control plane.
3. **Behavior first, neural second.**
   - wl-preproc's files hold no neural data yet: spike sorting waits on the compute machine, and its
     `nwb-session` layout is published as "planned".
   - The behavior blocks ship first. The neural blocks follow when that data and a reader exist.
   - We ask wl-preproc for a published reader and for test files built from wl-xcon's fuzzed sessions.
4. **The unit of analysis is each task within a session,** since one session can run several tasks.
   - Only wl-preproc's canonical files are analyzed.
   - Reports live in their own tree keyed by each file's identifier, not beside the file, because published
     files move between storage shares.
5. **A task's analysis declaration is its own file beside the task,** as configs are.
   - It is outside the task's content hash, so a threshold change is not a new task version.
   - Each declaration is versioned, and each report records the version it used.
   - Thresholds are analysis settings, changed afterwards with the analysis re-run, not console settings during
     a session. History can be re-run under the current declaration on request.
6. **An expectation may rest on the PI's own rule rather than a paper,** for example the pop-out's "80% of the
   last 50 trials". It is recorded as his decision, as `docs/references/decisions.md` already allows. The
   pop-out's expectations are proposed to him for approval in the plan.
7. **Flags compare with the animal's recent sessions in the same area,** over a window and threshold that are
   settings per block. That keeps an acute probe moved between areas from crying wolf.

## Left to the builder (to settle in the plan)

- The block interface: what a block receives (the session's NWB, its task's declaration, the animal's past
  report folders) and returns (numbers, figures, verdicts).
- The report tree's layout and its JSON schema, published for wl.works, which asks wl.works to read it.
- Email for flags: whether, to whom, and through what. It is optional and off by default.

## Open for the PI

- Nothing open in the design. The pop-out's expectation values are proposed to him in the plan.
