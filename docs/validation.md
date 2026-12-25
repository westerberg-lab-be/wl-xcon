# Validation protocols

Rules: every protocol is a script (lands in tools/ once code exists) plus a written
procedure here; results are committed under docs/measurements/<rig>/<date>/ together
with the rig config snapshot (OS, driver, session type, monitor, SpikeGLX version).
A number without a committed artifact does not exist (pitfalls P1).

## V1 — Display timing (photodiode)
Photodiode on a corner patch driven by known flip sequences; recorded in NIDQ analog.
Report: onset lag (constant), onset variability (SD), duration error, dropped frames
over >= 2 h under task-like load. Run at rig acceptance and after ANY graphics
change (P4).

> **Amended 2026-10-18: the top patch's sensor** (wl-sync's reply to XC-328,
> [its answers](pending-wl-sync-amendments.md#answered-2026-10-18--wl-syncs-reply-at-9e60ed6)).
> The scan delay that engine spec §6.5 asks of V1 needs a sensor at the top of the screen as well
> as the bottom, and there is no third photodiode channel. `A_PD1` and `A_PD2` are identical copper,
> so **keep `A_PD1`'s sensor on the bottom patch and move `A_PD2`'s to the top strip for the run**
> (4.24 cm on the PG32UCDM3 at 57 cm, and dark in the stereoscope too). While it is there the flip patch is no frame clock,
> so that run's dropped frames are not counted from it. **Compare the two edges at the same
> fraction of each channel's own peak**: a display transition is slow, so a comparator edge moves
> with its threshold, and unequal fractions bias top minus bottom. Either set both thresholds to
> the same fraction of each channel's measured peak, or take a fixed-fraction crossing offline
> from the analog copies the recording NI scans at 50 kS/s (40 kHz until 2026-12-19). The patches are drawn by our display;
> V1's other changes are listed in engine spec §22.

## V2 — Host output latency (TTL loopback)
taskd asserts a TTL on software events; line looped into NIDQ. Report: distribution
of software-decision-to-edge latency under idle and loaded conditions; compare
against pyControl-sidecar option if tail is unacceptable.

## V2b — Digital-input read latency
New (2026-08-31). Both photodiode comparators and the chair-motion trigger arrive as
NI digital inputs, and state progression may be gated on them. Drive a known edge into
the task PC's DI; report the distribution from physical edge to the state transition
that consumes it, using change detection on P0 rather than polling, under idle and
task-like load. Sets whether photodiode-gated progression is usable inside a frame.

## V3 — Eye loop
(a) Stall census: poll OpenIrisDPI at target rate for >= 1 h; report inter-sample and
staleness distributions (expect ~2% >= 10 ms per the paper; verify on our hardware).
(b) End-to-end: artificial eye step (or replayed saccade) -> gaze-window decision ->
display change measured by photodiode. Report full distribution, not just medians.

## V4 — Neural closed loop (bench), both paths
Signal generator into a probe in saline (or OneBox AI passthrough where appropriate);
the feature client computes features; taskd threshold decision -> stim TTL; TTL recorded
in the same run (method mirrors the Open Ephys Falcon Output test). Report: end-to-end
distribution vs channel count, probes, and low-latency-mode setting; CPU headroom on the
acquisition host.

Run for **both** sources, since they are architecturally different and only one has any
published number at all:
- **SpikeGLX path** — `neurofeatd`, C++, loopback on the acquisition PC. Compare against
  the Open Ephys + Falcon fallback on the same bench.
- **Intan RHX path** — `rhxfeatd` on the Spike Output socket. **No vendor latency figure
  exists**; the RHX guide names the sources (USB to host, TCP to client) and stops. This
  measurement is the first number anyone will have for it, so report the full distribution
  and the conditions in detail.

Additionally report the local-stimulation case specifically: with RHS amp-settle engaged
and our blanking window applied, how long after a stimulus the feature source is usable
again.

## V5 — Soak
Overnight (>= 12 h) synthetic session on the full rig stack: memory ceiling, GC
pauses (instrumented), drops, reconnect events (SpikeGLX handle keepalive), log
integrity. Precondition for any animal session on a new build (P12).

## V6 — Sync reconstruction round-trip
Synthetic multi-stream session with known ground truth -> reconstruction scripts ->
exact recovery of every event on the SpikeGLX clock. Runs in CI once code exists.

## V7 — Audio onset timing
New (2026-08-31). Auditory stimuli and auditory performance feedback are first-class in
this program, and audio onset on Linux has worse jitter and less visibility than video.
Tap the audio output electrically into a misc analog BNC recorded by NI; drive known
onset sequences. Report: constant lag, onset variability, and the distribution of
command-to-sound latency under task-like load. Re-run after any audio stack change, the
same rule V1 applies to graphics (P4).

> **Amended 2026-10-18: the tap is `A_MISC3`** (wl-sync's reply to XC-089, its breakout spec §12
> item 12; [its answers](pending-wl-sync-amendments.md#answered-2026-10-18--wl-syncs-reply-at-9e60ed6)).
> It reaches the recording NI as AI15 and **the task PC's own card as AI8**, the card whose
> analog outputs play the sound (engine spec §9.1), so command to tap can be timed on that card's
> one clock. Its range is ±5 V at ÷1 and ±10 V at ÷2 and it clips beyond, so where the tap is
> taken matters: a line-level tap fits, a power amplifier's speaker terminals may not. **Where it
> is taken is the PI's to decide at rig build** (2026-10-18, "Decide at rig build"). It has no anti-alias filter: onset timing is unaffected, but a
> spectrum taken from the tap would alias at the recording NI's scan (50 kS/s since 2026-12-19, 40 kHz when this was written).

> **Amended 2026-10-18, later: the rig side of V7 is drawn** (wl-sync `0683ad6`, XC-327;
> [our reading](pending-wl-sync-amendments.md#answered-2026-10-18-later--xc-327-is-drawn-wl-sync-0683ad6)). The
> sound leaves the task PC card's AO 0 and AO 1 at **J57, a dual BNC on wl-sync's back face** (each through
> 100 Ω; shells on AO GND only), and the analog output starts on the task patch's edge, taken from **PFI 7**, a
> buffered copy of `PD1_COMP` (P0.27 unchanged). V7 drives the engine's real path, so the run needs the engine to
> honor two rules, or it measures a configuration the sessions will not use: PFI 7 is never an output and never
> routed to a counter, and the amplitude stays inside the amplifier's input range. **V7 also measures the start
> trigger's contribution**; no latency figure for it exists in wl-sync's documents or ours.

## V8 — RHX backpressure headroom
New (2026-08-31). The RHX guide states that a client failing to read data output quickly
enough will fill the output buffer and **halt data acquisition** (P14). Run the closed-loop
client under progressively increasing channel count and TCP output rate until it falls
behind. Report: the margin between the operating point and the failure point, the behaviour
at the boundary, and confirmation that falling behind raises a loud alarm rather than
degrading silently. A session configuration whose margin has not been measured does not run.

## V9 — Display geometry and per-half photometry (split-screen stereoscope)
New (2026-08-31). Each eye's folded optical path length, viewport center and deg/pixel are
**measured, not derived** from the monitor's physical distance. Separately photometer the
left and right halves of the panel: on a split screen, left-right luminance or chromatic
nonuniformity is by construction an interocular mismatch that biases binocular combination
and would hide inside a panel that looks uniform. Report both halves' luminance and
chromaticity across the used area, and the vergence alignment residual after the
Nonius/vernier procedure.

**The full panel acceptance test is S0 §5.4** and is written to run before a panel is
committed to, not after. Its six criteria, two of which are disqualifying: burn-in
protection fully defeatable (pixel-shift silently translates the image and can walk the
photodiode patch off its sensor); ABL characterised **as an interocular coupling** by
sweeping fill factor in one viewport while photometering the other; per-half uniformity;
per-unit gamma, additivity and channel independence; photodiode-measured pixel response
and onset **in every display mode the rig will use**; and sustained full-field luminance
at 100% APL. Re-run in full on any panel change, including between units of one model --
the JOV study this derives from states performance "cannot be assumed or guaranteed"
across identical models.

**Direct view** (added 2026-09-28, `2026-09-28-direct-view-design.md` §7):
1. Measure `Z` at setup. Re-check it in the regular rig checks against the stop.
2. Confirm from the animal's eye position that neither patch is visible: the housings cover
   the flicker.
3. Confirm the camera and light see the eye past the screen housing's bottom edge, with the
   paper's 35°/25° layout, and past the muzzle, the juice spout and the chair front.
4. Insert the stereoscope, and confirm that both lines are still clear and that the patches
   are dark to both eyes through the mask.

V1 (display timing, above) already runs in every mode the rig uses (S0 §5.3); nothing about
it changes in direct view. Luminance uniformity and ABL are the panel acceptance test (S0
§5.4 criteria 2-3), folded into V9 above — in direct view they are characterised across the
whole panel, as a within-image nonlinearity rather than interocular coupling (corrected
2026-09-28; the finding wrongly attributed them to V1).

## V10 — Pump calibration (millilitres per second of open time)
New (2026-09-06). **Nothing in this repository converts a reward volume into a solenoid
open time**, and until this is measured the real pump driver is deliberately not written
(`welfare.Pump` takes millilitres; the drive that opens copper is P7's).

The pulse width is genuinely ours to choose: `wl-sync`'s board one-shots the **manual**
button at ~199 ms and passes our commanded line (`RWD_CMD`, active-HIGH) straight through
the reward-OR gate untouched (their `hardware/README.md`, 2026-08-15 panel-instrumentation
entry). So there is no fixed quantum to discover, only a rate to measure.

Procedure: with the line and spout as the rig will run them, command a fixed open time and
collect the delivery into a tared vessel over **N ≥ 50 repeats**, by gravimetry (1 mL of
water ≈ 1 g) rather than by eye. Repeat across the open times a session actually uses, and
across reservoir levels from full to near-empty, because head pressure changes the rate and
a session drains the reservoir as it runs.

Report: millilitres per second and its variability; linearity against open time (a fixed
per-delivery dead time shows up as a non-zero intercept); the drift across reservoir level;
and the smallest open time that still delivers a repeatable drop. Re-run after any change to
the pump, the tubing, the spout or the reservoir geometry.

**Welfare-relevant, so the number is a committed artifact and not a note.** Every reward
volume in a bounded config is expressed in millilitres, and this measurement is the only
thing that makes those numbers mean anything at the animal's mouth.

## V11 — Replica pane over the LAN, in a browser (console)
New (2026-09-19). **ADR-0008 makes no claim that a browser can carry S9a §2's experimenter
replica**, and this is the measurement that decides it. Trial-rate plots are not in
question; the replica is, because it redraws the animal's screen with gaze, windows and
disparity on top at display rate, and PyQtGraph was chosen for exactly that.

**Measurable now, with no rig.** Nothing here needs a panel, a card or a tracker: the point
is the transport and the browser, not the stimulus.

Procedure: publish synthetic gaze samples and stimulus state from a host on the lab network
at the display rates a rig will run (**120 Hz, and 60 Hz**), consume them in a browser on a
second machine over the LAN, and render the S9a §4 replica pane. Run for **≥ 10 minutes**
per rate, which is a block rather than a demo, and repeat on the hardware an operator will
actually use — including the lowest-powered one, since "it was smooth on the dev laptop" is
not a finding about the lab.

Report: end-to-end latency from publish to paint (median and the upper tail, not the mean —
a replica that is usually current and occasionally seconds stale is worse than one that is
evenly late, because nobody can learn to trust it); dropped and coalesced samples; whether
the browser keeps up while the same page draws the trial-rate plots beside it; and CPU on
the control box, since that box is also running `taskd`.

**What the answer decides.** If the replica holds, the console is one surface and the Qt
stack is never added. If it does not, the fallback is a native path for *that pane only*,
not a second whole console — and the kiosk is unaffected regardless, because it has one
screen and no mirrors, so the animal's display is the thing itself rather than a replica
of it.

## V12 — Console controls in the frame loop (P4d-2b b2a)
New (2026-09-27). Slice b2a puts one call inside every frame: `link.ZmqLink.mark_signal`,
the check for an operator's mark, handed to `run.run_trial` as its `each_frame` hook, so a
mark is stamped and its `OPERATOR_MARK` code strobed in the frame it reaches the rig (P4d-2b
spec §5.0: marks must be instant). `tools/measure_mark_check.py` measures what the check
costs the CPU per frame on the machine it runs on, and its first result is committed under
`docs/measurements/dev-machine/`. That is **not a frame-timing measurement**: those frames
are not paced. The spec's rule stands: **if the check measurably disturbs frames, it goes
back to the PI before b2a ships** — and only a rig can say whether it does.

Procedure, on the rig, with V1's photodiode and NIDQ capture:

1. **Frame timing with the check.** Run V1's flip sequence as a session three ways — no
   mark endpoint (`wlx run --link PUB,REP`), the mark endpoint bound and idle
   (`--link PUB,REP,MARK`, `wlx serve` attached), and marks arriving about once a second
   from the console — for ≥ 10 minutes each. Report the frame-interval distribution and
   the dropped frames of each, side by side.
2. **The mark lands in its frame.** For each mark in (1), the `OPERATOR_MARK` edge on the
   NIDQ lies inside the frame the session record's stamp names (`controls.jsonl`: its
   `trial_index` and `frame`), against the photodiode's frame boundaries.
3. **A pause shows the background.** Pause from the console mid-block: the photodiode
   patch and the panel show the task's background with nothing drawn on it until the
   resume, and the `PAUSE` and `RESUME` edges bracket that stretch on the NIDQ.

Re-run after any change to the frame loop, the link, or the display stack (P4).
