# wl-xonline: each task's live analyses during a session (design, 2026-12-06)

Status: **approved by the PI, 2026-12-06** ("Approve and create the repo", in the UI): its repository westerberg-lab-be/wl-xonline is created and registered when its plan's first task starts. A new lab package, chosen by the PI on 2026-12-06 ("A separate
online repo", named "wl-xonline"). It sits beside:
- wl-xeval, the offline base analyses (`2026-12-06-base-analyses-design.md`);
- the integration gate (`2026-12-06-integration-gate-design.md`), whose check 10 needs this package;
- the task builder, still to be designed.

## Why

The PI, 2026-12-06: "we should also build in online vs offline analyses. eg ones that run during a session vs.
those that wait until later". Live analyses are their own repository, separate from wl-xeval (after the session)
and from wl-xviz, which is "a visualizer for creating useful renditions of the data for showing to others".

He also set the gate: "having an xpreproc, xeval, and xonline is a gate. the data must be interpretable at these
stages before a new xtask is deployed".

## Goals

1. **Live blocks, chosen per task,** as with wl-xeval's blocks and the task parts. A task's analysis declaration
   (wl-xeval's file beside the task) marks each block *online*, *offline* or *both*.
   - The PI's examples: for the pop-out, "responses for t vs d at each location in the array"; "something like a
     mapping task will have a more robust/fleshed out online analysis", such as a receptive-field map building
     up trial by trial.
   - Live behavior blocks show what the console's trainer panel does not, chosen by the task.
2. **Math shared with wl-xeval.** Where online and offline compute the same thing (a reaction-time distribution,
   a condition-split response), the function lives once, in wl-xeval, and both call it, so live and later
   numbers cannot quietly disagree.
3. **Its own PC** (the PI: "Yes, its own PC"): one live-analysis PC on the rig network, reading over the
   network:
   - the rig's published trial stream: conditions, array layout, target position, outcome, event times;
   - Neuropixels data through SpikeGLX's remote interface;
   - Intan spikes through the RHX spike-output socket;
   - or the feature streams designed for closed-loop control (`neurofeatd`, `rhxfeatd`, architecture.md) once
     they exist.

   The recording PCs only record. Whether one PC serves both setups depends on the network, and is
   procurement's call (the PI's).
4. **Seen in two places** (the PI's picks): a **live-analysis pane on the rig's console page**, beside the
   trainer's panel, and **live on wl.works**, so a session can be watched remotely.
5. **Only show** (the PI: "Only show"): it raises no alerts, and it never stops, changes or steers a session.

## Non-goals

- No closed-loop control. That stays with the feature path built for it.
- No record. Its numbers are a live first look; the record is wl-xpreproc's, and its analysis wl-xeval's.
- No alerts (the PI's choice).
- No presentation renditions. Those are wl-xviz's job.

## Anti-goals

- Anything that makes the rig, its trial loop, or a recording PC wait, drop or slow down.
- Live numbers that disagree with the offline ones for the same computation.

## Constraints

- Python, the lab's conventions and dependency policy.
- No timing claim without a measurement. Any claim about how live a view is needs a measurement first.
- Every block is tested against simulated live streams: the rig's simulated session plus simulated neural
  features. The gate's check 10 runs the same.
- The console pane follows the console's polish rules: no clipped or overlapping text, Safari and WebKit tested.
- Read SpikeGLX's and Intan RHX's own documentation for their network interfaces before specifying against them,
  and cite it with dates.

## Approaches (decided)

| | Where it computes | Trade-off |
|---|---|---|
| **Chosen** | Its own PC on the rig network | Fully separate; nothing it does can slow a trial or a recording; one more machine and program on session day |
| Considered | On a recording PC | Saves a machine; risks dropped samples; unmeasured |
| Considered | Inside the console's server | Nothing extra to start; heavy work beside the rig's console |
| Considered | On wl.works' server | Watchable anywhere; streams neural data off the rig network, and network hiccups blank it |

## Phasing

1. **Live behavior blocks first,** on the trial stream the rig will publish (call 1 below).
2. **Neural blocks** follow once a live neural source exists, whether SpikeGLX or RHX read directly, or the
   feature daemons.

## Decided after the builder check (2026-12-06)

The PI's answer:
- **Every task declares at least one live block** to pass the gate's check 10 ("Yes, at least one").
  - A task without recording has a live behavior block. The builder's agent proposes it.
  - The pop-out's first live block: outcomes by target position and condition, building up during the session.

Calls made here (the PI may overrule):
1. **The rig publishes each trial's record line,** read-only, on its own network-reachable socket. It is separate
   from the console's command socket, which stays loopback-only and is never opened for this.
   - The trial stream, as the design first said, is **not** published today. `link.Telemetry` is a per-boundary
     snapshot of counts and recent outcomes, on a lossy loopback PUB. Each trial's conditions, layout, target
     position and event times exist only in `trials.jsonl`.
   - The new socket is written outside the trial loop (at the boundary, as the record line is), so no trial
     waits on it.
   - This is a small rig change, specified in the plan with its own tests and pinned to the record's existing
     line format.
2. **"Never disagree" means:** where live and offline compute the same quantity, they use the same function, and
   every live number is labeled with its input: the rig's online scoring, a dropped trial, MUA rather than sorted
   units.
   - Check 10 runs live and offline on the same simulated session and asserts equality only where their inputs
     are identical, for example outcome counts by condition and array position.
   - Elsewhere the label is the contract.
3. **wl.works pulls,** as with `GET /health`: lab hosts never push to wl.works (architecture.md).
   - The live PC serves its views read-only, as numbers and small figures, and wl.works fetches them.
   - This is an ask to wl.works, not a build here.
4. **Neural live blocks leave this first plan.**
   - The closed-loop feature contract (`neurofeatd` / `rhxfeatd`) keeps only the newest value, so it cannot build
     a trial-by-trial map.
   - Reading spikes directly from a recording PC puts unmeasured load on it, which the anti-goals forbid.
   - The neural live format is designed with those daemons, behind a measurement of the recording PCs' headroom.
     Check 10 gains its neural part then.
5. **Live eye blocks** (microsaccades, pupil, eye-based reaction time) are out for now. Passing eye samples to
   another PC would add work to the trial loop or put a second client on OpenIris, both unmeasured.

## Left to the builder

- The block interface, shared in shape with wl-xeval's.
- How the rig's trial stream is subscribed to without any change to the rig's hot path. It is a reader of what
  is already published.
- How results reach the console page (a new pane, fed by the console's server) and wl.works.
- Which neural source each block reads.
- The pane's look, shown to the PI before it is built.
