# The integration gate: what a task must pass to enter wl-xtasks (short design, 2026-12-06)

Status: **approved by the PI, 2026-12-06** ("Approve it", in the UI). The second of three projects: the base
analyses (the package wl-xeval; its design is `docs/superpowers/specs/2026-12-06-base-analyses-design.md` in
wl-xeval), then this gate, then the task builder.

## Why

The PI, 2026-12-06: a task finished in the builder goes "straight into wl-xtasks", without his review, "but we
should create a specific set of requirements, checks that the task must pass before it can be integrated. eg the
event codes must be correct and already be interpretable for wl-preproc". That gate carries what his review did.
He made the check required on wl-xtasks' main the same day ("Required").

## The design

- **One command** runs every check on a task and reports one line per check: pass, or fail with its reason.
  - wl-xtasks' CI runs it on every proposed change.
  - The check must pass before anything merges into wl-xtasks main (branch protection, the PI's "Required").
  - The task builder shows the same list to a lab member before they submit.
- **The ten checks:**
  1. **It loads,** and the task checks pass (`check`: no impossible trial, no unreachable state, every number a
     setting).
  2. **The library checks pass:** the eight checks of `wlx describe --check`, plus `leftOut` empty.
  3. **Event codes** are allocated in the PI's 100-255 range, unique, and already in wl-preproc's list of codes
     it understands.
  4. **The record round-trips:** simulated sessions of the task (the session fuzzer) are read back by
     wl-preproc's own reader with no problems.
  5. **Welfare:** nothing sets a reward amount, limit or session time outside the bounds (bounded settings
     refused), and no welfare-listed code is touched.
  6. **The rigs:** it fits the reference rig (PG32UCDM3 at 57 cm) in the setups it declares; its colors are
     reachable on the panel; its timings are possible at the panel's refresh.
  7. **The demo** runs end to end with the mouse as the eye.
  8. **Its research record:** the confound review and its references are written into the task's files, and
     every citation key resolves in the reference library.
  9. **Its base analysis:** its wl-xeval declaration loads, and its blocks run on the simulated sessions' output
     without error.
  10. **Its live analysis:** its wl-xonline blocks load and run on the simulated session's live streams (the
      rig's trial stream, and simulated neural features where the task records) without error.

  The PI, 2026-12-06: "having an xpreproc, xeval, and xonline is a gate. the data must be interpretable at these
  stages before a new xtask is deployed". Checks 3-4, 9 and 10 are those three stages: wl-xpreproc reads its
  record, wl-xeval analyzes it afterwards, and wl-xonline analyzes it live.

## Approaches

- **Chosen:** one gate, in wl-xtasks' CI, required.
- **Considered:**
  - checks spread across separate tools, each to be remembered;
  - a gate run only by the builder, which a hand-written task could skip.

## Left to the plan

- Where the command lives. It needs wl-xcon (checks 1-7), wl-xpreproc's reader (checks 3-4), wl-xeval (check 9)
  and wl-xonline (check 10).
- Each check's exact pass rule and time bound.
- How check 6's timings are judged without a measurement claim.
- The order it is built in: after wl-xeval's behavior blocks and wl-xonline's first blocks exist, since checks 9
  and 10 need them.
