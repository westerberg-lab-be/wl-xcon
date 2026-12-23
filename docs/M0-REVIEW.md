# M0 review packet

> **Signed off 2026-08-31.** Code starts. Also ruled the same day: people arrive with or before
> the animals in January and a tech or student runs the rigs day to day, which sharpens P8 and
> makes operator documentation an M1 deliverable rather than a later one.

**What signing this off means:** the contracts in `docs/design/` and
`docs/superpowers/specs/` are frozen, and code starts. Nothing here asks you to read seventeen
spec files — §3 is the part that needs you, and it is fifteen questions.

**Date:** 2026-08-31. **Specs:** S0–S13 plus the architecture, the spec map and the optics
drawing. **Open items across them:** 76, of which 6 are already answered, 24 are engineering
calls I have made (§4), 18 are blocked on other repositories (§5), 13 are blocked on hardware
that does not exist yet (§6), and **15 need you** (§3) — **ten answered 2026-08-31, five remain** — and four of those five are a vendor email, a January measurement, or commissioning.

---

## 1. The decisions this rests on

Recorded in ADR-0005, ADR-0006, ADR-0007 and the architecture spec §2. In one line each:

wl-xcon is the day-one stack · v1 is the training ladder plus a first 2D monocular
recording task · MonkeyLogic interchangeability at the rig-contract layer only · tasks are
model-authored, so within-trial logic is declarative data · split-screen stereoscope means stereo
is two viewports on one framebuffer · both SpikeGLX and Intan record, either can gate, Intan
always stimulates · stim in three tiers with 1 and 2 in v1 · live parameter control with per-trial
snapshots · taskd and console always separate · lab integration is pull-based.

---

## 2. What has actually been established, that wasn't known on 2026-08-30

Six things that changed the design, all found by reading neighbouring repositories:

1. **The event codec already exists and is frozen** in `wl-preproc`. This project came within one
   spec of building a second one.
2. **`wl-preproc` already reserved `expcontroller/`** for us by name, deliberately outside
   `SYSTEMS`, so we write no `DONE` marker and never block ingest. *(Amended 2026-12-13: we write
   `xcon/DONE` since XC-356, still outside `SYSTEMS`.)*
3. **The calibration model is not ours** — raw vector `CR1 − CR4`, affine or second-order on
   OpenIrisDPI's own basis. Only the procedure is ours.
4. **A ring of calibration targets is degenerate** on the second-order basis. The intuitive
   pattern would have silently foreclosed second-order calibration for every session.
5. **NI-DAQmx does not support Fedora**, the lab standard. The task PC deviates to Ubuntu 24.04.
6. **A slow RHX client halts acquisition** — our control software can destroy the experiment it
   is controlling (P14).

---

## 3. What needs you — fifteen questions

### 3.1 Science (6)

| # | Question | My position |
|---|---|---|
| ~~1~~ | ~~MUA feature definition v0~~ **Answered: both types, selectable per experiment** — envelope on the SpikeGLX path, RHX's own threshold crossings on the Intan path. Band, threshold and window stay per-experiment | ✔ |
| 2 | Are SpikeGLX and Intan features **deliberately matched**, or allowed to differ? | Matched, unless a study never switches source. They compute differently by default — SpikeGLX does CAR server-side, RHX filters on GPU |
| ~~3~~ | ~~Saccade-detection algorithm~~ **Answered: Engbert–Kliegl**, matching their offline suite so disagreement measures staleness rather than algorithm. Parameters from V3(c) | ✔ |
| ~~4~~ | ~~Session duration from first trial or first reward~~ ~~**Answered: chair time, from head-fixation.**~~ **Re-answered 2026-09-19 (PI): out of cage to back in cage, twelve hours** (corrected to eight by the PI on 2026-10-01, the institution's limit; S8 §5.2 item 4) — chair time starts too late, missing transport and chairing. It is still recorded by the two event codes this row asked for, and it bounds nothing. S8 §5.2 item 4 | ✔ |
| ~~5~~ | ~~Default re-queue policy~~ **Answered as recommended:** fixation break re-queued at end of block, wrong choice not, overridable per block | ✔ |
| ~~6~~ | ~~Runaway thresholds~~ **Answered: rate window plus session total, numbers from protocol.** Per-delivery charge bounds already exist, so a count bound gives a session charge ceiling implicitly | ✔ numbers pending protocol |

### 3.2 Rig and animals (5)

| # | Question | Note |
|---|---|---|
| 7 | **Measure IPD per animal** | Sets the whole stereoscope geometry via `a = E(1 + 1/tan θ)` (optics drawing §4; corrected 2026-09-28 from `3.27·E`) |
| ~~8~~ | ~~Chair and head-post clearance~~ **Answered: build to it and find out.** Fallback tabulated if the muzzle fouls it | ✔ |
| 9 | **Photodiode patch placement** confirmed against the real optics | Bottom strip × full width. The stop is **a removable mask at the panel, starting at ±12°** (PI, 2026-09-28; optics drawing §5), so 4.24 cm on the PG32UCDM3 with the screen fixed 57 cm from the eyes (PI, 2026-12-01; 3.22 cm on the PG27UCDM at 50 cm before): 2.25 cm with the mask at the full viewport's ±13.49°, 6.88 cm at the ±10° requirement. **In direct view** (2026-09-28), the same bottom corner, each patch under its sensor's opaque housing; the housings' rectangles are measured at build, and until then direct view refuses to exist (`tasks/rig.py`; direct-view spec §4, §9 item 1) |
| 10 | **Tandem panel: is burn-in protection fully defeatable?** | Disqualifying if not — pixel-shift silently corrupts a calibrated gaze mapping. **More load-bearing now that fixation jitter is rejected**, since mitigation is entirely hardware-side |
| 11 | **Sustained full-field luminance at 100% APL** for that panel | The number that decides how low we sit, and therefore panel lifetime |

### 3.3 Kiosk, protocol, and process (4)

| # | Question | Note |
|---|---|---|
| ~~12~~ | ~~Kiosk fluid against the daily budget~~ **Answered: yes, one daily figure.** wl-works holds the ledger and pushes the day's total in `prepare-session`. *(Superseded 2026-10-11, noted 2026-10-31: wl.works withdrew `prepare-session`; a rig's own page, signed in through wl.works, reads the day's water at the open from wl.works' rig read, its stage 10c-1, designed and not built, and that design names no such read for the kiosk; backlog XC-100, and XC-438 for the kiosk.)* ~~an unknown prior total fails closed~~ — **corrected 2026-09-06: the daily figure is a *floor*, not a budget**, so an unknown prior total leaves the shortfall unreportable and does **not** stop reward | ✔ |
| ~~13~~ | ~~Kiosk supervision~~ **Answered: both readings and an active alert.** The alert must originate at wl.works, because the host that faults cannot initiate a connection | ✔ |
| 14 | **Kiosk recording model** | Recommendation: a lighter record of its own, not the session directory — minting a synthetic session id would create the second identity authority S3 spent its length deleting |
| ~~15~~ | ~~Push the repository~~ **Done 2026-08-31** — created private, `main` pushed and tracking | ✔ |

---

## 4. Engineering calls I have made — overrule any of these

Listed so they are visible rather than buried. None need an answer; all are reversible.

**Task model:** transitions fire in declared order, with an explicit priority field available for
the ambiguous case · `Outcome` is `wl-exptasks`' enum directly, not a task-local alias · the review
artifact has one renderer, callable from the console and from a CLI.

**Platform:** Ubuntu 24.04 LTS on the task PC · PyQtGraph for live plots · `rhxfeatd` and
`neurofeatd` share a **contract, not an implementation** — the two paths differ enough that a
shared base would be a false economy · our synthetic generator feeds `wl-preproc`'s existing
harness rather than a second one.

**Operations:** an *unknown* preflight check blocks like a failed one, and says which it was —
"we could not tell" is not "fine" · a console may attach to a session it did not start,
read-only, until it takes the write lock · behaviour agents model outcome distributions and
reaction times, not realistic gaze traces; replayed recordings cover what a synthetic animal
cannot.

**Data:** the session record is streamed, not accumulated · fluid reconciles against the sync
box's delivered line *(a count of reward commands, so fluid commanded, not received: the PI,
2026-10-18, S8 §5.1; what was received is checked by a reservoir reading at session start and end,
XC-389)*. ~~and reward is refused if the daily total cannot be reconstructed after a
restart~~ — **withdrawn 2026-09-06 by the PI: fluid has a floor, not a ceiling.** Refusing
delivery on an uncountable day would stop paying an animal that is working; the day's
*shortfall* becomes unreportable instead, and a person supplies the figure. The design now
fails closed nowhere on fluid, and that is deliberate rather than an oversight.

---

## 5. Blocked on other repositories

One consolidated handover per repo (spec map §Handovers). **Two of these block real work:**

- **`wl-preproc` — the online-calibration reader.** Without it `CalibrationSource.ONLINE` is
  unavailable for every session, and it is the source they rank *above* carry-forward.
- **`wl-sync` — the session id.** Without it taskd cannot name its own output directory.

The rest are cheap: the `PARAM_CHANGE` escape, the ownership split, the codec as a declared
artifact, a `prepare-session` action (withdrawn by wl.works 2026-10-11, backlog XC-100), and a planned
calibration block per session (withdrawn 2026-10-01, XC-101).

---

## 6. Blocked on hardware that does not exist

Not answerable before January, and **none of them block M0** — they block the measurements that
gate M2 onward: `PCIe-6343` + DAQmx on Ubuntu (V2, V2b) · tracker staleness distribution and the
OpenIris PC tuning (V3) · RHX latency, which has **no published figure anywhere** (V4) · RHX
backpressure margin (V8) · display timing per mode (V1) · panel photometry and ABL interocular
coupling (V9) · audio onset (V7).

**The purchase that unblocks the most, soonest, is the NI cards** — 12–13 weeks, and the
Windows side needs them regardless, so the buy carries no software risk.

---

## 7. What happens on sign-off

In order, and each is testable before the next starts:

1. **Load-time checker and the task schema** — S1 §9's ten checks. Nothing else can be verified
   until a task can be validated.
2. **Simulator harness** — replayed eye data, synthetic behaviour agents, and the golden-file
   round trip through `wl-preproc`'s own `decode_stream`. This is the product's verification
   loop, not a test fixture.
3. **`taskd` skeleton against simulators** — a complete fixation task, headless, deterministic
   over 1,000 trials. Roadmap M1.
4. **Keyboard/mouse demo mode** — the moment a generated task becomes reviewable in thirty
   seconds, which is what makes ADR-0006 safe.

Steps 1, 2 and 4 need no hardware at all.
