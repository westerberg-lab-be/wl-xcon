# S10 — Data outputs and lab integration

- **Status:** proposed, for PI review
- **Date:** 2026-08-31
- **Parent:** `2026-08-31-controller-architecture-design.md` §12; S3 §5

---

## 1. Where our files go

`wl-preproc/contracts/paths.py` is a **frozen interface** and already names us:

```
<root>/<YYYY-MM-DD_NN>/
├── session_manifest.yaml
├── syncbox/  spikeglx/  rhs/  ohdpi/  bcam/     ← SYSTEMS, each with a DONE marker
└── xcon/                                         ← ours (`expcontroller/` until 2026-09-28)
```

**We are deliberately not a `SYSTEMS` member.** Their reasoning: members need a `DONE` marker, an
`AcquisitionSystem` row, and a timebase extractor, and `timebase/extract.py` asserts
`set(EXTRACTORS) == set(SYSTEMS)` — *"an experiment controller's log carries no barcode and needs
no alignment, so adding it there would demand an extractor that cannot exist."*

Two consequences: ~~we write no `DONE` marker and never block session-complete detection~~ *(amended
2026-12-13, XC-356: **we write `xcon/DONE`**, and the manifest's `expects_rig_record: true` makes the
pipeline wait for it, since its amendment 35 of 2026-10-18. We are still not a `SYSTEMS` member and have
no extractor: §3)*; and **our alignment comes entirely from the codes we strobe**, which is why S3 §4's obligation to
mirror every meaningful decision as a code is not optional.

---

## 2. What we write

| Artifact | Contents |
|---|---|
| Event log (JSONL) | Every event: the code word, frame index, monotonic time, and the *meaning* the recorded streams cannot carry |
| Behavioural tables (parquet) | One row per trial [@nwb2026nwb]: outcome, RT, condition, target positions, **the full resolved parameter snapshot**, gaze-mapping version, per-trial gaze staleness (S5), token state, stim deliveries observed |
| Config snapshot | Rig, subject, task and code versions; bounded config in force; optics geometry and both measured optical paths; display mode; `stimulus_calibration_id`; the whole precedence chain, not just the resolved values |
| Parameter-change log | Keyed by the sequence number `PARAM_CHANGE` carries |
| Plot declaration | So the live view reproduces exactly offline (S9 §4) |
| Online calibration map | Per eye, in the form S5 §8 defines |

**Streamed, not accumulated** (S8 §5.2). A crash loses the tail, not the session — the lesson
`wl-sync` learned when its own recorder held a day in memory.

Raw neural data never touches the task PC.

---

## 3. The session manifest

`SessionManifest` carries `session_id`, `subject`, `rig`, `started_at`, `started_at_source`,
`expected_systems`, `acquisition_build_id`, `stimulus_calibration_id`, `notes`.

Two fields are ours by their own definition:

- **`started_at_source: BEHAVIORAL_CONTROL`** — *"The behavioural control system where present;
  the sync box's NTP-stamped start otherwise."* We stamp the session start label when we are
  running.
- **`stimulus_calibration_id`** — a reserved slot S4 §9 now defines.

And one field settles an argument elsewhere: **`subject` is a single string.** A directory
describes one subject, so with two animals a day the session id must change when the subject does
(S3 §2). That is a consequence of their frozen contract, not our preference.

> **Settled 2026-10-11 and built 2026-12-13** (XC-356; [the session manifest's
> design](2026-12-13-session-manifest-design.md)): **wl-xcon writes it**, as each session the rig runs opens, and
> `xcon/DONE` once the session has closed. `expected_systems` is the New session dialog's ticks, from the rig file's
> own list. A kiosk session writes one manifest for each animal that had a lane, in its own folder, and a `DONE` for
> each animal and one for `kiosk/` (XC-678, 2026-12-20, as wl-xpreproc's kiosk intake design asks). The rest of this
> section is kept as it was written.

**Who writes the manifest is deliberately not ours to decide** (PI, 2026-08-31) and is raised in
the `wl-preproc` handover. It sits at the directory root rather than under `xcon/`, and
this package is deliberately kept outside `SYSTEMS`, so a file written by us at the root would cut
across that separation.

**We design to supply our two fields by any of the three routes** — writing the manifest, handing
them to ingest, or handing them to wl.works at session start — so the decision costs us nothing
whichever way it goes. What we will not do is assume.

---

## 4. The lab-host endpoint

We implement `wl-preproc`'s existing lab-host protocol rather than inventing a second one: same
transport, bearer token, `GET /health`, `POST /jobs`, same status codes and timing constants.
**wl-works' contract tests already run against a fake implementation of it.** *(Corrected 2026-11-07: wl.works wrote on 2026-08-31, in its handover `HANDOVER-wl-expcontroller.md` lines 53-59 (read at wl-works commit `b090176`, `origin/main`), that this is "not true of this repository — there are no such tests": its lab-host client does not exist, only two seeded capability rows with no code behind them, and "nothing here is frozen by an implementation, so the shape is still free". The sentence above is kept as it was written.)*

| Direction | Carries | Mechanism |
|---|---|---|
| ELN → rig | subject, probe serials, `insertion_number`, `trajectory_id`, planned task, session intent | `prepare-session` action |
| rig → wl-works, live | session, subject, task, state, trial counts, fluid against ceiling, preflight result | **readings on `GET /health`** |
| rig → ELN, finished | trials run, performance by condition, ~~fluid delivered~~ fluid commanded *(corrected 2026-10-18, the PI: "Say 'fluid commanded'", S8 §5.1; asked of wl-works, XC-390)*, versions, parameter-change log, abort census | **a file in the session directory**, ingested by `wl-preproc` |

> **Added 2026-10-18 (the PI; [S8 §5.1](2026-08-31-S8-session-management-design.md#51-fluid-is-reconciled-not-tallied), XC-390).**
> The finished row's fluid figure is the session's commanded total, labeled "fluid commanded", and it
> is never an ELN water entry: an ELN water entry is water the animal **received**, whoever writes it,
> with commanded shown beside it and never summed in. Until the reservoir reading (XC-389) exists,
> nothing files water automatically and the experimenter types what was received; once it exists, the
> reservoir drop is filed as the water entry. These are wl-works' four recommendations, to each of
> which the PI answered **"Agree"**; kiosks follow the same rule.

> **The ELN → rig row superseded 2026-10-11 by wl.works** (noted 2026-10-31). wl.works withdrew the
> `prepare-session` action and sends a rig no action and no data; the row's plan fields and probes were
> withdrawn on 2026-10-01. What the rig wants at a session's open is read by its own page, signed in through
> wl.works, from wl.works' rig read (its stage 10c-1, designed, not built): the animal's permanent id and rig
> name, its newest weight with its date, its water state, the day's water, its open rig visit and the people
> list (wl.works' lab-host spec,
> `docs/superpowers/specs/2026-10-11-what-wl-works-gives-a-lab-host-and-a-workstation-design.md` in wl-works, §2).
> Backlog XC-100.

The split follows their own rules: new observables become *readings* rather than endpoints, and
result upload is declined because *"wl.works pulls; this host never pushes."*

**No welfare-affecting action is ever published through this protocol.** wl-works' permission
model is flat by design; on a rig the worst case is fluid, stimulation, or a session started on
an animal nobody is standing next to.

---

## 5. What we ask of other repos

All four amendment documents in this repo converge here:

| Repo | Ask |
|---|---|
| `wl-sync` | Session id readable by a rig host; a subject change mints `_02` |
| `wl-preproc` | `PARAM_CHANGE` escape; ownership split recorded; codec declared as an artifact; **online-calibration reader**; per-trial gaze staleness in `EyeQuality` |
| `wl-works` | Host list as configuration; `prepare-session` *(withdrawn by wl.works 2026-10-11, §4's note)*; a **planned calibration block per session** (withdrawn 2026-10-01, XC-101) |

Two of these block real things rather than tidying: without the calibration reader
`CalibrationSource.ONLINE` is unavailable for every session under ADR-0005, and without the
session id we cannot name our own output directory.

---

## 6. Open items

| # | Item | Blocks |
|---|---|---|
| 1 | ~~Who writes `session_manifest.yaml`~~ wl-xcon (§3, 2026-12-13) | directory assembly |
| 2 | Behavioural table schema, column by column | analysis contracts |
| 3 | Where image sets and their versions live on disk | S4 §6 |
| 4 | How a kiosk session, of several animals, enters this pipeline (XC-678; settled 2026-12-20: one manifest per animal, wl-xpreproc's kiosk intake design) | S13 |
