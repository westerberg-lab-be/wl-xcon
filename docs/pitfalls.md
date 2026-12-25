# Pitfalls and mitigations (risk register)

The failure modes we are explicitly designing against. Each has an owner-trigger:
the moment it becomes someone's active job. Review this file at every milestone gate.

| ID | Risk | Severity | Core mitigation |
|---|---|---|---|
| P1 | Unmeasured timing treated as fact | High | Measurement-first culture; validation protocols; committed per-rig numbers |
| P2 | Framework creep / second-system effect | High | Scope fence in ADR-0001; generality needs a second concrete use |
| P3 | Python runtime nondeterminism (GC, GIL) | Medium | Hot-path discipline; managed GC; RT scheduling; escalate to C only on measurement |
| P4 | Linux graphics stack surprises | Medium | Pinned stack per rig; photodiode re-validation after any change; no screen sharing during recording |
| P5 | SpikeGLX real-time gap (vendor numbers vs our topology) | High | C++ client on loopback; features-not-raw over the wire; measured fallback path |
| P6 | OpenIrisDPI tail latencies (~2% frames >= 10 ms) | **High** | Staleness-aware gaze logic; grace windows; offline reconstruction as truth |
| P7 | Sync debt discovered at analysis time | High | Hardware-truth rule from day one; `wl-sync` owns the fabric; round-trip tests |
| P8 | Codebase drift across AI sessions; bus factor | High | CLAUDE.md conventions; tests as contract; ADRs; human review list |
| P9 | License incompatibility discovered late | Medium | ADR-0004 inventory now; DisplayAdapter seam keeps engine swappable |
| P10 | Hardware bought before Linux drivers verified | **High** | Bench-verify `PCIe-6353` + DAQmx on the exact distro before commissioning |
| P11 | Works in sim, fails on rig | High | Simulators are first-class; identical interfaces sim/hardware; soak tests |
| P12 | Animal time wasted on immature software | **High** | **Bridge removed (D1) — see expanded note for the replacement mitigation** |
| P13 | "Eventually public" hygiene debt | Low | Public-ready from day one: no data, no secrets, clean history, cited facts |
| **P14** | **RHX TCP backpressure halts acquisition** | **High** | Bounded dedicated reader; drop-oldest; budgeted channel/rate; falling-behind is a loud alarm |
| **P15** | **Model-authored tasks are plausibly wrong** | **High** | Declarative within-trial layer; allocated-not-invented codes; simulated sessions; demo mode; review by rendered diagram |
| **P16** | **Live parameter change becomes an undocumented discontinuity** | **High** | Full per-trial parameter snapshot; event-coded changes; atomic ITI application; provenance on every write |
| **P17** | **Our fluid total is a lower bound, not a total** | Medium | Reconcile against the sync box's record of the delivered line, never against commanded — under a floor this is what stops a top-up being asked for fluid already given by hand. That record is a count of reward commands, so it gives fluid commanded, not received; a reservoir reading at session start and end checks what was received (XC-389; corrected 2026-10-18, the PI) |
| **P18** | **Correct graph, wrong experiment** | **High** | Gates must inspect different *objects*, not the same one three ways — see expanded note |
| **P19** | **A colour nobody measured reaches a methods section** | **High** | Device-independent colour only, checked against the rig's calibration; on the default sRGB calibration a warning in every session kind, the record naming the default; isoluminance against a named observer, which the methods section states — see expanded note |
| **P20** | **Generated structure nobody reads** | Medium | Anything a parameter generates — array items, their windows — needs a check, because no author will ever look at it |
| **P21** | **A guardrail nothing calls, behind a comment that went stale** | **High** | A safety component needs a *consumer* in the same commit, and a test that the consumer is on the only path — see expanded note |
| **P22** | **A browser page that can write is a page any site can try to make write** | **High** | Spec §2's four checks on every write, the `Host` check on every request, the rig's own validation behind them — see expanded note |
| **P23** | **A coordinate read as a distance** | Medium | The angles the engine measures between positions are true visual angle, measured where they are, and what is still per axis is named (STE-27); a mean pixels per degree is used by no drawing, window or check by name — see expanded note |
| **P24** | **A condition true as a state begins, read as an edge** | Medium | A guard derived from a signal judged in every state says what holds as its state begins, not only what changed on its frame; a test setup that steers round a behavior asks whether it is meant — see expanded note |
| **P25** | **A range proof that fails closed once its cap goes** | Medium | A check that proved a setting safe from its declared cap is judged at the values the setting can take, not at the cap: remove the cap and the proof refuses (or silently passes) everything; test at the values — see expanded note |
| **P26** | **A page that sends on a timer records half-way values** | Medium | A console control sends nothing until its box's Apply: a value typed or stepped is a draft the box says is *not sent*, and one Apply sends the box's change under one command id, so the record never holds a number a person was still reaching for (the console interface rework, 2026-11-19; the PI: "an apply button in each box") |
| **P27** | **An answer read from absence** | Medium | A page says an outcome only on the rig's word for it -- a refusal carrying the act's command id, the act's id in `Telemetry.withdrawals` -- never because something stopped being on the frame, which a change applied does too; and an act answered *sent* the rig never answers is let go after a bound, saying so. Each end of the withdraw button passed its tests while the run loop read every press after the boundary had applied its change (the console interface rework's whole-build review, C1 and I1): test a two-ended feature through `Session.run` with the press a frame later, as a page makes it |
| **P28** | **A zero wait that lasts a frame** | Medium | A state whose wait is 0 lasted a frame, so the pop-out's array and its go fell a frame apart at `go_delay` 0; a zero wait is now passed on the frame its entering edge is taken (TSK-78) |
| **P29** | **A rule for a stream applied to a coincidence** | Medium | A rule keyed on how close two reports arrive says whether they *are* the regular stream it was made for, not only whether these two came close: a flick's report the frame after a still pointer's was taken as a one-a-frame report, in one frame, a jump no saccade detector confirms -- see expanded note |
| **P30** | **A subset is not the suite** | **High** | A test that passes in file order can fail on its own, and one that fails on its own can pass in file order. A selected catch is confirmed on the unbroken code, so a quick catch fails with the mutant and passes without it, in the same selected order; every other outcome runs the full suite (`tools/mutate.py --map`). That is all it guarantees: a test whose catch the full order masks is a leaky test, which the full suite would not flag either, and through it a quick catch can be a mutant the full suite calls a survivor. The PI accepted that (2026-11-22, "Accept, and look for leaks"): a mutant that falls through has each selected test's two results compared, and a test that disagrees is listed under `QUICK AND FULL DISAGREE`, to fix (XC-556) |
| **P31** | **The last message of a lossy stream, thrown away at the close** | Medium | "Latest wins, the next frame supersedes it" is true of every frame but the last, so the close of a stream says what becomes of what is still queued: `ZmqLink.close` closes its PUB with a bounded linger (`PUBLISH_LINGER_S`), not `linger=0`, so the frame that says how a session ended reaches the console; and a test helper that holds a socket open (a grace) is asked which paths it does not cover -- see expanded note |
| **P32** | **A GPU idle most of each frame is clocked down by its driver, so a short run passes by luck** | **High** | The proof runs at least 60 s with the GPU's graphics clocks locked (`nvidia-smi -lgc`, the PI, 2026-11-24) and samples the P-state and clocks beside the run; a run whose clock left the lock is no proof, whatever its numbers; on the rig the lock is a boot setting (XC-583) -- see expanded note |
| **P33** | **`tracemalloc` on Python 3.14 reads an int freelist as an allocation** | Medium | An allocation test starts tracing before it builds what it measures, warms up traced and collects before each snapshot, and measures with no line tracer set (coverage's C tracer is charged to the traced file); the rig's Python is tested on wh-dws0 until CI has a 3.14 leg (XC-581) -- see expanded note |
| **P34** | **A virtual machine on a loaded Mac is no timing machine** | Medium | OrbStack's Linux checks correctness only; a timing test runs on wh-dws0 (`WLX_DISPLAY_HOST=wh-dws0 tools/display_remote.sh`), and a strict rate test that fails under load is never loosened to pass -- see expanded note |
| **P35** | **An SSH login has no seat's device access** | Medium | A program that takes an output needs the cards' device nodes, which logind grants the seat's own login (an ACL) and not an SSH one; give the user lasting access (the `video` group) before a remote sitting, and on the rig in its boot unit (XC-585) -- see expanded note |
| **P36** | **`pkill -f` over SSH kills its own shell** | Low | A remote `pkill -f PATTERN` matches the remote shell whose command line holds the pattern; kill by a recorded PID, or a pattern that cannot match itself (`[w]lx-display`) -- see expanded note |
| **P37** | **A test's bound inside the code under mutation is mutated with it** | High | `link.Simulated.idle` bounds a paused session nothing can end (`IDLE_LIMIT`), and the scripted links in `tests/test_display_fault.py` count their waits in `idle`: emptying `idle`, or `taskd.Session._hold`, its only caller there, left the paused loop spinning and appending a frame a pass, and three of build E's sweeps lost GitHub's runner with no verdict (2026-11-29 to 2026-12-01). A test's own bound is a convenience; the guarantee is the harness's: every suite run `tools/mutate.py` makes is killed, with everything it started, once its processes hold half the machine's memory, and a mutant's run that ran away is caught, saying so (`MEMORY_FRACTION`) |
| **P38** | **An append after a torn line joins the next row to it** | Medium | A process killed mid-write leaves a JSONL file's last line without a newline, and the next plain append lands on that line, lost inside it; every append to `words.jsonl`, `clock.jsonl`, a kiosk's `session.jsonl` and a record's `trials.jsonl` and `trial_starts.jsonl` starts on a line of its own (`codelog.append_lines`, `record._appending`) |
| **P39** | **A socket's timeout bounds each read, never the whole reply** | Medium | `http.client`'s `timeout` is the socket's (`HTTPConnection.connect` hands it to `socket.create_connection`), which `socket.settimeout` sets "on socket operations", each one (both read in CPython's own source and docstrings, 2026-12-03), so a peer that answers a byte at a time keeps a request waiting however long it drips. The sync box client's first build bounded each read; its drip test (`tests/test_syncbox.py`, a stub sending one byte every 0.02 s against a 0.3 s `reply_s`) saw the answer read whole. A bound promised over an exchange is a deadline over the whole of it (`syncbox._Deadline`, the ruling of 2026-12-03). |
| **P40** | **A message that is not a command, queued with the commands** | Medium | A REQ socket holds each request until the rig acknowledges it at its next boundary, so anything queued ahead of a command on it delays the command a trial; a page's draft to check (`/draft-check`) has its own socket and thread (`serve.Server._drafts`) |
| **P41** | **Text flush with a drawing's side, read as cut** | Medium | A label a pixel or two from the edge of what it sits in reads as cut, though nothing is clipped; a layout test asks for a margin (the harness fails text within 1.5 px of a drawing's side, drawings keep 6 px inside), never mere containment |
| **P42** | **A timing of repeats that measures a cache** | Medium | Once a result is kept, every repeat after the first of the same input reads the keep, so a p99 of fifty repeats is one cold run and forty-nine look-ups; a tool timing something that keeps results forgets the keep before each repeat, or times inputs the keep has never seen |
| **P43** | **A prebuilt exception raised again keeps every raise's traceback** | Medium | Raising one exception instance a second time extends the traceback it already carries rather than replacing it (CPython, run in this session 2026-12-06: an instance raised through one function three times carried 2, then 4, then 6 frames), so an exception built once and raised in every trial it ends -- a kiosk's `run.Interrupted`, prebuilt so ending a trial makes no object of its own -- holds every frame it was ever raised through, and grows for the session. Whatever catches it lets go of it (`run._Loop.frame` sets `__traceback__` to `None`), and a test raises the one instance twice (`tests/test_run.py`). |
| **P44** | **A warning-only check that raises refuses what it was only to warn of** | Medium | What raises inside `taskd.Session._layouts` refuses the change being judged, so a check added there to warn (`layout_also`) refused every change once it met a value it could not read: the finger check told a span from a value by its shape, two numbers, and split a dot placed by one (x, y) setting into two "ends" (the kiosk plan's Task 13b re-review, R1, 2026-12-07). Tell a span from a value by the setting's declared kind (`review.declares_position`, `task.is_point`), and wrap a check that may only warn so its fault becomes a warning saying it could not judge (`preflight.finger_judged`), never a refusal and never silence; test the path with an unrelated change through a lane that holds such a value |
| **P45** | **A row written again after a refused write is written twice, or half of it stays** | Medium | A write the disk refuses can leave the start of its row in the file, and a catch-up that only appends what is owed then glues the whole row to that half or, where the refusal came after the write, writes the row twice; the kiosk's lane record (the plan's Task 15b, 2026-12-09) reads the file's tail and writes only the rows it does not hold, cutting a half that begins the next owed row (`record.unwritten`), which works only because a row carried on the session log is written again byte for byte (`record.line_of`: keys sorted as `SessionRecord` writes them); a reader that needs to know which rows a file holds reads the log's `lane_row` rows after the last `fault_cleared` row for that file, so that row is logged only after every carried row is (`Kiosk._catch_up` runs after `_flush_numbered`, which raises unless they are). Test it with a file holding half a row, and with the twin of a day the disk refused nothing. The tail match is exact only where rows are distinct: an owed row byte-identical to the file's last row from before the fault is taken as held (two like refusals at one boundary), and rows appended by hand in another form (`jq`, unsorted keys) are written again; a per-row sequence number in `lane_row` would make it exact (the Task 15b review's M1). The start row a trial writes before its first strobe has the same limit. If `session.jsonl` also refuses that write, a kill during the trial can give its number out twice; trials stop at that trial's end anyway (the Task 15b re-review's N1) |
| **P46** | **An act on the world recorded after it is done is lost by a stop in between** | High | A kiosk's dose was given in a trial's frame and its row written at the trial's end, so a killed process had watered an animal and no file said so (the final review, M5; the PI, 2026-12-13). Write and sync what is about to be done, do it, then write what became of it; at a restart an act with no outcome is uncertain, never absent (`wl_xcon/dosing.py`). Sync the new file's folders too, or a power cut can lose the file itself. Test it by killing the real process at each step and counting at the pump: on macOS the killed thread runs on for an instant, so the test's kill must not return |
| **P47** | **A relative path after `git -C`** | Low | `git -C DIR` runs as if started in `DIR`, so `-F msg` is read from inside `DIR`; every path a commit chain hands git after `-C` is absolute, or the chain stops after its suites have passed, with nothing committed |
| **P48** | **A fixture given a name, copied by tests** | Medium | Once a task declares a name, a test that writes a variant beside a copy of it writes two files declaring one name, which the rig refuses as a duplicate, as designed; a test that copies a declared task takes the name out (`_sessions.fixture_text`, `_sessions.undeclaring`) or gives the copy its own |
| **P49** | **A parser's read believed without the load** | Medium | A guarantee judged on what the parser reads in a file (a declared name, a code) holds only for files the parser can read, and only while the file loads as what it declares; CI holds the file to it (`describe`'s `leftOut` and check 2), and the rig, which must never run a neighbor file on the thread a Stop waits on, trusts what CI passed |
| **P50** | **A record keyed by a file and by a name** | Low | Rows written before the paradigms build name a task by its path, later ones by its declared name; a resumed session counts an old row as the name its file declares now (read with the parser), and the previous-session lookup finds an old row by file name only, so a renamed file declaring a name other than its old stem, or a task that gained a name other than its stem, splits one task in two |
| **P51** | **A record counted as there because a row names it, before the row is read** | High | A restart that mends the session log from `dose_intents.jsonl` took each dose a `charged` or `attributed` row named as accounted for before it judged whether the row could be read, so a dose the log named only in a damaged `charged` row, or only in an `attributed` row, was skipped and counted toward no limit though its intent held its whole charge (the write-first review, M1, 2026-12-13). A fallback source fills in for every record the primary cannot give, not only for those it never mentions: decide "accounted for" from what was read (`kiosk._Doses`: a `charged` row that reads), and test each way the primary can be damaged with the fallback present |
| **P52** | **A number sent before its record is written is on the wire with no owner after a kill** | Medium | A kiosk block's number goes out with its first trial, and its `numbered` row was written at that trial's end, so a kill in between left a `BLOCK_START` on the card that no record named, and the restart's skip of one number was told to wl-xpreproc as a hole that never reached the wire (the kiosk wire answers' Q3, 2026-12-13). Two restarts in a row were worse: the second counted on from the `numbered` rows alone and could give the first one's skipped number out again. Where a number must leave before its record can be written, a restart names what the last act may have taken (the kiosk: the last trial's start row says whether it opened a block), records what it skipped, and the next restart counts on from those too |
| **P53** | **A time typed from a frozen wall, judged by the host's clock** | Medium | A test that types a time from `_sessions.WALL` (the host clock when the module loaded) hands the code it sends it to that same wall (`wall_clock=lambda: _sessions.WALL`), never the host's clock, whose gap from the wall grows with the suite; and a second test runs it as if the module had loaded long before |

## Expanded notes

**P1 — Unmeasured timing.** AI-assisted development makes this worse, not better:
generated code radiates plausibility whether or not the rig meets timing. Rule: a
latency/jitter number may only enter docs, papers, or decisions from a measurement
script whose output is committed under `docs/measurements/<rig>/`. Vendor SpikeGLX figures
are loopback + C++ + same-machine; Intan publishes no figure at all; our topology differs
from both. Recorded TTLs are the only ground truth.

**P2 — Framework creep.** The graveyard in `docs/research/landscape.md` is full of general
frameworks that outlived their maintainer's attention. We build the Westerberg-lab
controller for these rigs. An abstraction earns its place only when a second concrete
consumer exists in this lab. Note that gaze-contingent rendering and neural-threshold
gating **already meet that test** and belong in the core vocabulary; a general task DSL
that also targets MATLAB does not, which is why D3 puts interchangeability at the
rig-contract layer instead.

**P3 — Python nondeterminism.** Bounded per-frame work; preallocated buffers;
`gc.disable()` during trials with explicit collection in inter-trial intervals; consider
`gc.freeze()` after startup; SCHED_FIFO + CPU isolation for `taskd`; profile with py-spy
under load. The console is a separate process precisely so no UI or plotting work can
share the hot loop's runtime.

**Since P4d-2b b2a the frame does one thing for the console** (2026-09-28): it asks the
link's mark socket whether an operator's mark is waiting (`link.ZmqLink.mark_signal`, one
`getsockopt(EVENTS)`), so a mark is stamped in the frame it arrives. It allocates nothing
it keeps; what it costs a frame's CPU is `tools/measure_mark_check.py`'s to say, on the
machine it runs on, and what it does to real frames is V12's, on a rig.

**P4a — Display timing measured off-rig is not evidence.** A display spike on a macOS
laptop showed a thin glfw stack at 36% long frames against PsychoPy's 1.8%, which reads
as a verdict. It was not: the same machine, the same measurement, and the difference was
a missing pipeline drain in the spike's own loop. Fullscreen made it look worse still --
221 Hz on a 120 Hz panel, the signature of vsync not being enforced rather than of speed.
**No display stack is judged anywhere but a rig, under V1, with a photodiode.** Numbers
from a development machine go under `docs/measurements/dev-machine/` and are labelled as
deciding nothing.

**P4 — Graphics stack.** X11-vs-Wayland, compositor bypass, and NVIDIA vsync behavior all
move timing. Pin distro/driver/session type per rig, record it with every measurement, and
re-run V1 after any change [@bridges2020timing; @plant2016reminder]. OLED task displays
additionally need luminance/persistence QA [@abuhaila2025recent; @dimigen2026advantages;
@elze2013evaluation]. **Screen sharing is part of this risk:** VNC/RDP/capture stacks hook
the graphics pipeline on the machine whose whole job is frame-accurate presentation. Remote
work uses a remote *console* (ZMQ telemetry), not remote pixels; remote desktop stays off
during recording, and the flip patch will show it if someone forgets.

**P5 — SpikeGLX gap.** The unmeasured regime (cross-machine, Python) is exactly where naive
designs land. Design pins the fetch client to the acquisition PC (C++, loopback), ships
features not raw data, and keeps the Open Ephys + Falcon path (published median 9.2 ms,
maximum 13 ms, one probe, as read 2026-10-08 [@openephys2026falcon]) as the fallback and
cross-check. *(Corrected 2026-10-08: this said "published 9.241 ms median, 384 ch".)*

**P6 — Tracker stalls.** ~2% of OpenIrisDPI frames >= 10 ms (max ~50 ms) on the authors'
hardware [@ressmeyer2026openirisdpi]. **Raised to High** because the experimental program
depends on saccade-triggered display changes landing inside saccadic suppression
[@ross2001changes; @diamond2000extraretinal] — a budget tighter than anything else in this
project, and one a 50 ms stall destroys outright. Fixation logic uses hold-last with a
staleness ceiling and grace periods; aborts require corroboration. V3 runs on our hardware
before window parameters are frozen, and its result may force a design change rather than a
parameter change.

**P7 — Sync debt.** Retrofit synchronization is how multi-machine rigs quietly ruin datasets.
`wl-sync` owns the fabric; our obligation is to feed it correctly and to delete our own
duplicate concepts rather than maintain a second definition (S3).

**P8 — Drift and bus factor.** Conventions in CLAUDE.md; CI green as merge condition; ADRs
so decisions survive personnel and sessions; welfare-critical modules require human review.
Boring technology choices are a deliberate mitigation here.

**Sharpened 2026-08-31, and the previous mitigation was inadequate.** People arrive with or
before the animals in January, and **a tech or student runs the rigs day to day rather than the
PI**. Every mitigation above protects *developers*; none of them help an operator. So:

- **Operator documentation is an M1 deliverable**, not a later one. Not a design doc — a "how to
  run a session" doc, written for someone who has never read a spec.
- **Every operator-facing string is written as though a stranger reads it.** Preflight failures
  name the fix, abort reasons are self-explanatory, and an error that requires knowing the design
  to interpret is a bug. This costs nothing now and cannot be retrofitted cheaply.
- **The acceptance test moves earlier.** Roadmap M5's gate — a naive operator running a full
  training session without a terminal — is the right test, and with people arriving in January it
  cannot wait until M5 to be attempted for the first time. **Registry over README:** a
package's lifecycle is what `wl-orchestrator` says it is, not what that repo's own README
says — `wl-elab` read as the live ELN in its README while the registry said `deprecated`
(it has since been retired as `example-elab` and left the registry).

**P10 — Hardware before drivers.** **Raised to High.** NI-DAQmx's supported distributions do
not include Fedora, the lab's standard; the task PC therefore deviates to Ubuntu 24.04 LTS,
and `PCIe-6353`-on-Linux remains **UNVERIFIED** until a card runs on a bench; so does nidaqmx's support for Python 3.13 (wl-xcon is 3.13 only since 2026-12-20; no pin names a version), checked when the task PC is installed. Cards are
ordered on lead time regardless (the Windows side is unambiguously supported and D3 needs
it), but commissioning does not proceed on an assumption.

**P12 — Protecting the science, without a bridge.** D1 removed the MonkeyLogic bridge that
was this risk's mitigation, and `wl-exptasks` is empty, so the bridge was never real: switching
to it would have meant writing a task library from scratch under pressure. The replacement
mitigation is staged exposure rather than a fallback system:

1. No animal session on a build that has not passed an overnight synthetic soak (V5).
2. The training ladder runs first and is the lowest-stakes possible proving ground — a
   failure costs a training day, not a recording.
3. Each capability is gated on its own measurement before any experiment depends on it.
4. D3 keeps the swap *possible* — the rig contract is controller-agnostic and the task PC
   dual-boots — so a catastrophic outcome is recoverable in weeks rather than being
   foreclosed. It is insurance, not a plan.

**P14 — RHX backpressure.** The RHX user guide (read 2026-08-31): "It is important that the
client application reads the data output quickly, otherwise the memory allocated for data
output will fill up and halt data acquisition." A slow closed-loop client does not drop
samples; it stops the recording. This is a failure mode with no equivalent elsewhere in the
system — **our control software can destroy the experiment it is controlling.** Mitigation:
a dedicated bounded reader that does not share the Python GIL, a hard drop-oldest policy,
deliberately budgeted channel counts and TCP output rates, and "the client fell behind" as
a loud alarm rather than a silent degradation. Headroom is measured under closed-loop load
(V8) before any session depends on it.

**P15 — Model-authored task correctness.** Tasks are primarily written by a model under
experimenter direction (D4), which makes P1 and P8 apply to task code: generated tasks are
syntactically clean, plausibly structured, and confidently wrong in ways that read well.
The human's role is reviewer, so the mitigation is to make review possible rather than to
ask for more care: within-trial logic is inspectable data, event codes are allocated in
`wl-exptasks` and refused if unregistered, welfare parameters are unreachable from the task
file, every task is drivable in keyboard/mouse demo mode in seconds, and thousands of
simulated trials assert termination, reachability and outcome coverage before an animal
sees it. **A task nobody could review from a diagram and a simulation run has failed the
design, not the reviewer.**

**P16 — Parameter change as silent discontinuity.** Live parameter editing is a stated
must-have and is also the most likely way this system quietly damages a dataset: a change
made at trial 300 is invisible at analysis time unless it was recorded. Mitigation: every
trial carries a **complete** resolved parameter snapshot rather than a pointer to "the
config" [@asaad2008flexible]; every change emits an event code so the discontinuity is on
the recording clock;
changes are staged and applied atomically in the ITI so no trial runs on a half-applied
set; and every write records its origin and actor through one validated path.

**P17 — Fluid accounting floor.** The panel's manual reward button bypasses our software
entirely — debounced, monostabled, OR'd with our commanded line, recorded as *delivered*.
Our commanded total is therefore a lower bound on the reward commands the delivered line counts
*(corrected 2026-10-18: this said "a lower bound on fluid delivered"; see below)*. Welfare accounting
reconciles against the sync box's record of the delivered line. Recording commanded and
delivered separately is what makes a hand-delivered reward countable at all, and training
days are exactly when an unlogged one would become a silent confound.

*Corrected 2026-09-06.* This note is titled "accounting floor" and meant it in the sense of a
lower bound on a number. It is now a floor in the other sense too: the daily fluid figure is a
**minimum the animal must reach**, supplemented by hand after the session, and there is no
ceiling on earned reward (PI) [@nc3rs2012refining; @gray2016physiological]. The
reconciliation matters just as much under a floor and in
the same direction — a shortfall computed from what we *commanded* would ask for a top-up the
animal has already had from the panel button.

*Corrected 2026-10-18 (the PI).* The delivered line does not measure fluid. `wl-sync` stated that
day that it is the reward-OR gate's output, the signal sent to the reward driver: "It is not a
measurement of fluid. An unpowered or unplugged driver, an empty reservoir and a blocked line all
still record as delivered." The PI's ruling is that it is **"A count of reward commands"**: "Exact
count of times the pump was told to run, hand rewards included. Multiplied by the pump's
calibration it gives fluid commanded, not fluid received, and the docs say so." So the
reconciliation above counts hand rewards as commands, and it cannot show a pump that did not run
or a line that did not flow. What the animal received is checked by a reservoir reading at session
start and end, in mL from the reservoir's own marks, which the session summary compares with the
commanded total, warning if they disagree and refusing nothing (the PI, the same day; its
threshold set at design from a measured spread; not yet built, XC-389).


**P18 — Correct graph, wrong experiment.** For a long stretch every load-time check
inspected the same object: unreachable-state, unbounded-wait, no-outcome-path and
shadowing are four views of the transition graph. Adding more of them raised the
count without narrowing the residual class, and the residual class was tasks whose
graph is right and whose *experiment* is wrong — nothing modelled what was on the
screen, when, or for how long. The first reference task carried one: `Show` was
scoped to its state, so the fixation point was removed at the exact frame the animal
was asked to hold it. It read correctly, passed all ten checks, and simulated 2,000
trials clean.

The mitigation is not more checks, it is checks over **more objects**: the display
timeline, the photometry, the parameter space, the eye. And it applies to the
simulator equally — a subject that responds to the transition graph alone reproduces
every defect of this kind perfectly, which is why the simulated animal now sees the
screen and will not look at a stimulus that is not there.

**The general form: ask what a gate is looking at, not how many gates there are.**

**P19 — A colour nobody measured.** RGB is a set of instructions to one panel, so a
colour written in a task file is a different stimulus on every monitor and describes
nothing reproducible in a methods section. The specific damage is quiet: a monitor
asked for a colour outside its gamut [@brainard1996cone, p. 572] clips, and a clipped
colour has neither the requested chromaticity nor the requested luminance — so an
isoluminant pair stops being isoluminant and a chromatic experiment's control condition
becomes a luminance manipulation, in a task that runs and looks convincing. Mitigation:
colour is specified in CIE xyY or DKL cone contrast [@cie2018colorimetry;
@derrington1984chromatic] and checked against the session's calibration: the measured
record the rig names or, when it names none, **the default, the sRGB standard, measured by
nobody** (engine spec §7.1; engine build B, 2026-10-08). On the default a task that names
a colour or lets a setting change a light loads with a warning a person accepts and the
record keeps, **in a recording session too**, the session's `config.json` naming the
default (the PI, 2026-10-11, XC-352's A21, revising his rulings of 2026-10-07 and 2026-10-08,
which refused it in recording; engine spec §7.2); isoluminance on the default is a warning in
every session that the colours are only nominally isoluminant (XC-352's A19; §7.3). Since
engine build A2 any other cone color converts on the default through the CIE's matrix, a use
outside its definition that the warning names (A2's Q2), and on a measured calibration through
its primaries' measured spectra; a cone color on a black background is refused. **A light the
panel cannot make is a warning naming the light it shows** (the PI, 2026-10-11, XC-352's A20):
the clipping this pitfall is about is no longer silent, and the exact drawer clips it
(`exact.output_levels`) and gives the light shown (`exact.shown`); recording that light per
frame waits on the display process and the screen log (engine builds E and F). A measured
calibration is taken with a **spectroradiometer** (engine spec §12 item 1), written as one JSON
record (ADR-0011).

**Whose luminous efficiency is still the risk.** Isoluminance is defined against a
named observer, the CIE 10° standard observer's cone-based V_F,10 (PI, 2026-10-08, A2's
Q5), and a per-animal measured null was declined (PI, 2026-10-07). Equiluminant for that
observer need not be equiluminant for the animal: macaque red-green equiluminance points
differ from humans', consistent with L:M cone ratios near 1:1 against 2:1
[@dobkins2000comparison]; macaque flicker detection thresholds lie on a plane that differs
from the formal definition of luminance [@horwitz2015what]; monkeys are more sensitive than
humans to 15 Hz red-green isoluminant modulation in a way optics do not explain
[@lindbloombrown2014spectral]; and if "human and monkey cone fundamentals are indeed
substantially different", then "a stimulus that is equiluminant for a human may possess
luminance contrast for a monkey" [@conway2014color, section "MT"]. So **a methods section
states that its isoluminance is the standard observer's**, and a result that rests on it
says so (`docs/references/decisions.md`, COL-03 and COL-17).

*As of 2026-10-08 no calibration for our panels exists*: every session runs on the
default with its warning, and no lab task records on it until build J measures the panel.
*Reworded 2026-10-08 for engine build B (XC-285): until then this note said colour was
refused without a measured calibration, that chromatic tasks waited on a photometer, and
that a human V(lambda) made a stimulus "isoluminant for nobody in the room".*
*Reworded 2026-10-10 for engine build A2: until then this note said every DKL color was refused on the default until build A2.*

**P20 — Generated structure nobody reads.** The point of `Array` and `ObjectWindows` is
that set size is a value, so the individual objects and their windows are never written
down and never read. That removes the author's eye from exactly the structure most
likely to be wrong: `tasks/visual_search.py` shipped allowing twelve objects on a 3°
ring with 4° windows — adjacent centres 1.55° apart with 8° of summed window, so a
saccade to one distractor would have been scored against another. It passed every
check that existed when it was committed, and the defect was found only when the
crowding check was written a day later.

Mitigation: anything a parameter generates gets a check reasoning over the declared
ranges, not the current values. *Since the PI's rulings on XC-352 (2026-10-11)* the crowding
check, like the overlapping-windows one, is a warning a person accepts with its reason rather
than a refusal ("the experimenter needs free control most of the time"); the check still runs
on every load, and a value a console sends outside the declared range is checked again with the
range widened to it, and refused if it newly crowds the array (`check.BREAKS_A_RUN`) -- or, a set
size past its highest, if its objects would be drawn on one another, whatever the task was
accepted with: the run builds every object and its window before a trial's first frame, so a
set size far past its range stalls it (`check._overlapping_objects`; the build's final review,
I1, 2026-10-14). The rule generalises — **when a feature exists to stop a human writing
something out, it also stops a human reviewing it.**
*Renamed 2026-10-11: `ObjectWindows` was `ItemWindows`, and an array's objects its items (the PI,
confirming engine build C1's plan's Appendix B: "i prefer object to item").*
*Added 2026-10-27 (XC-402):* an `Update` generates an array too, since an array's windows follow
an `Update` that changes it, and it was the instance this time: an `Update`'s array escaped the
target and crowding checks, which read only a `Show`'s, so an `Update` with its target outside its
objects loaded and then raised at a trial's start. Both now read every array a `Show` or an
`Update` gives (`task.array_actions`), and so, since XC-411, do the check that every window a
task names is declared and the review report's windows table: an object only an `Update`'s array
has was refused as undeclared, and the table counted only a `Show`'s objects.

**P21 — A guardrail nothing calls, behind a comment that went stale.** Two instances,
found together on 2026-09-06 and both a week old.

`bounds.check_delivery` — the welfare-critical ceiling on fluid delivery — was called
by nothing outside its own tests. `run.py` resolved a `Reward` action into nothing at
all, its comment saying `Mark` and `Reward` "belong to the I/O layer, which has no
simulator yet". `dio.Simulated` had existed for five days by then. So the M1 gate ran
a thousand trials, scored them correct, **strobed no event codes and delivered no
reward**, and every test passed. A session that emits no codes cannot be aligned to
any recording; an animal that is not paid cannot say so. Both failures are invisible
in every artifact the session produces.

`scheduler.py` was the same shape without the animal: mutation-clean, handling blocks,
quotas, requeue and criterion transitions, and `taskd.py` never imported it. Nothing
advanced past the first block, because nothing ever ran a second one.

The mechanism is worth naming, because it is not carelessness. Both components were
written correctly, tested thoroughly, and left unwired **on purpose**, with a comment
saying why. A comment saying "X does not exist yet" is a claim about the rest of the
repository, and it is the only kind of claim nothing in a test suite can check — so it
goes stale in silence while reading exactly as it did when it was true.

Mitigation, and it is a rule about commits rather than about code:

- **A safety component ships with its consumer**, in the same commit. If the consumer
  cannot exist yet, the component's absence must *fail* rather than be noted: `run.py`
  now refuses a `Mark` or `Reward` it has nowhere to send, and `welfare.Absent` and
  `dio.Absent` refuse rather than quietly doing nothing.
- **Test the path, not the piece.** `test_a_session_delivers_reward_and_the_ceiling_is_asked_every_time`
  asserts the whole chain — task action, effects port, ceiling, pump — because every
  link of it was individually tested while the chain was broken.
- **A "not yet" comment is a dated claim.** Write what it is waiting for by name, so
  the next reader can check it in one grep rather than believing it.

Same family as trap 7's mutation harness and trap 18's ungated modules: the question
is never whether a guardrail passes, it is whether anything reaches it.

*And the harness said the same thing about itself.* Wiring the reward path meant
mutation-testing `welfare.py`, and the sweep reported every `deliver` caught — from a
`SyntaxError`, because the `Pump` protocol's one-line body cannot have a statement
inserted after it and every definition of a name is neutered together. So the
welfare-critical route from a task to the pump was reported covered without one test
being consulted. Read a gate's *output*, not its exit code.

**P22 — A browser page that can write.** P4d-2b b2a put controls on a page served to the
lab network, and a page that can post a command is a page another site can try to make
post one: a cross-site form or `fetch` from a tab open in the rig PC's browser, or a
hostile name rebound to the box's address (DNS rebinding), whose requests then look
same-origin to the browser. Mitigation, all of it tested (`tests/test_serve.py`): a write
is accepted only from a loopback peer, with a `Host` naming loopback, the page's own
`Origin`, and `Content-Type: application/json` — which a cross-site request cannot send
without a preflight this server never approves (spec §2); **every** request, reads
included, is answered only when its `Host` names this console, so a rebound name gets a
421 and no page (spec §5.3); and behind both, `taskd` validates every command as it
decodes it (M8) and `bounds` holds every ceiling whoever asks. The actor recorded from the
box is the box's map (`{"kind": "box", "name": …}`), shown as `NAME (box, unverified)`, because a forgeable name that looks verified is worse
than none (S9a §6). Signed-in writes from other machines are b2b's, and bring their own
token checks.

**P23 — A coordinate read as a distance.** Positions are degrees mapped to the panel by
`D · tan` per axis (STE-01), which makes them coordinates: off the axes a per-axis degree is
not a degree of visual angle. Until 2026-10-19 the gaze window tested `hypot(x - cx, y - cy)`
in those coordinates, so a 2° window at (20°, 0°) was 1.879° tall and one at (20°, 20°) 2.013°
wide across the diagonal, and the load checks that compare how far apart windows can come with
their radii measured the same way. Nothing looked wrong: at the center, where tests put their
windows, every window was as declared. The same error is common elsewhere as one pixels per
degree for the whole screen (the PI, 2026-10-19: "In other experimental control software
packages, we use a set ppd for the entire monitor"). Mitigation (the PI, 2026-10-19; STE-27):
the angles the engine measures between positions -- gaze to a window's center, window to
window, an array's neighbors, how far calibration targets reach -- are the angles between their
directions, where they are (`geometry.separation_deg`, and `least_separation_deg` built on it),
an array is a true circle about its own direction (STE-28, `ring_spacing_deg`), and the screen
center's scale is retired (STE-06); since XC-399 each trial's line gives every shown stimulus's
true eccentricity and direction beside its (x, y), so an analysis need not take `√(x² + y²)`
(REC-26); and since 2026-11-06 saccade detection and size, with wl-preproc (EYE-19, XC-398).
**Still per axis**, each for a reason STE-27 names: the calibration's RMS residual, disparity (azimuth
longitude, STE-07), the two eyes' mean, check 8's field test, and the stereoscope's gaze frame
(XC-005). `Geometry.pixels_per_degree` stays a reported mean, and a test that asks the parser
fails if anything else in `wl_xcon/` names it -- **by name only**: a `getattr` by string,
`vars(type(g))`, or the mean recomputed inline gets past it, and `tasks/` is not scanned. The
tests place gaze from directions, never from per-axis degrees, so they cannot agree with
per-axis arithmetic by construction. **The same error in a task file** is a
position computed as `(e·cos θ, e·sin θ)`, which is per axis too: 7.975° out for 8° at 45°. Since
2026-10-19 positions are written as `Polar(eccentricity, direction)` by default and converted
exactly (STE-29), and the load check reads the task file with the parser and warns of `cos` or
`sin` in a position (`computed-position`): written there, through a name the file assigns at its
top level, or among a position setting's choices. It does not see a position a function returns
or one built in another module.

**P24 — A condition true as a state begins, read as an edge.** The trial loop judges window
membership on every frame, for every window any state asks about, whatever state the trial is in,
and `Entered` was an edge against the frame before. So an eye that came to rest in a window during
one state was invisible to a later state's `Entered` on it: in the pop-out search an eye at the
center through the blank before the fixation point waited for it to leave and come back, or ran out
as `NO_FIXATION`, and a slow simulated eye's one no response made each of the 532 trials after it
`NO_FIXATION` with the eye on the point it was waiting for (EYE-30's census). The PI found it
trying demo mode with the mouse (2026-11-16). Nothing in the suite had seen it: no test had an eye
already inside a window as a later state asked `Entered` of it (the suite passed unchanged with the
rule changed), and the two scripted pointers of demo mode's tests rested away from the fixation
point until it was drawn, "since a pointer already on the point as it appears never enters its
window" -- the defect written down in a harness as a fact about the world, and steered round.
Mitigation: `Entered` fires on a state's first judged frame on being inside (EYE-30), and a test
whose setup avoids a behavior says why, so a reader can ask whether the behavior is meant.

**P25 — A range proof that fails closed once its cap goes.** Several load checks proved a task safe by
reading a setting's declared bounds, as if the highest a value could be were its cap. The console settings
build removed the caps the PI never set (hard only where impossible), and each such check then either refused
every task, or, written to pass on no bound, passed quietly: the pop-out search and the reference tasks loaded
with `unexplained-limit` warnings, `bad-plan` and `bad-staircase` refused a bar or a window whose setting had an
open side (XC-519), and a live color_luminance past the panel's saturation went unwarned, its code not among
the layout's (the whole-build review's I2, closed as XC-518). A floor taken away goes the same way: a gaze
window's radius lost its 0.5° lowest, and nothing else said that 0 is no radius, so 0 or -2 typed live was taken
silently and every trial after it no fixation (I1, now `bad-window-radius`). Mitigation: judge a layout at the
values a setting can take (`laid_out`, `check.LAYOUT`), where an open side is held at its start; give every
value that cannot be a structure check of its own rather than leaving it to a bound; and test it at the values
with the cap or the floor removed, not with it in place.

**P28 — A zero wait that lasts a frame.** The trial loop took one edge a frame, so a state whose wait was 0
lasted a frame: with `go_delay` at 0 the pop-out's array appeared on one frame and the fixation point's change to its
act look (the go) came on the next, though the PI had asked for one (the revision design §3 item 5). TSK-78 now
takes a zero wait's edge on the frame that enters the state, so the array and the go share a frame, and a reaction
time measured from the go is not a frame short or long by construction. A one-frame gap this was once thought to
leave beside `Exited`'s edge against the frame before was probed with the rig's tracked gaze world on 2026-11-19
and is not there: an eye leaving on any frame about the hold's end is scored, a fixation break then the answer
(`tests/test_popout_revision.py`, `test_an_eye_leaving_on_any_frame_about_the_holds_end_is_scored_by_an_edge`).
Mitigation: the loop's rule is pinned (`tests/test_run.py`, TSK-78's section, and
`test_exited_at_a_states_start_is_still_an_edge_against_the_frame_before`; `tests/test_popout_revision.py`,
`test_leaving_on_the_frame_the_delay_ends_is_early`). A wait of 0 is a state that should judge no frame of its own;
test it on the frame it is entered, not the one after.

**P29 — A rule for a stream applied to a coincidence.** Demo mode eases each pointer report's move over the
time since the report before, and `pointer.EASE_SLACK_S` more, so a hand's move reaches the saccade detector
as motion; a report the frame after the last was taken exactly, for a page reporting one a frame. The page
reports a still pointer every 100 ms and a moving one at most once an animation frame, so a report a frame
after the last was never that stream: it was a flick made just after the page's still report, the two
reaching the rig a frame apart. Taken in its one frame, the 8° flick was a jump the detector never confirmed
(under its six samples outside the threshold), the pop-out's `flight` saw no landing, and its 0.3 s landing
bound ended a look at the odd disc as `astray`, an abort, with the eye in the target's window
(`tests/test_page_browser.py::test_the_popout_played_with_the_mouse_is_correct`, about one full-suite run in
several from 2026-11-16 to 2026-11-19). It looked like a test that load breaks, and load only made the
coincidence likelier: the suite slowed the test's sight of the report it times its flick from, moving the
flick onto the page's next still report; flicked the moment a report went, on a quiet machine, some runs
aborted, every one with the two reports a frame apart. A hand flicks whenever it flicks. Probed by recording
the rig's frames, each report the rig took and each the server forwarded beside the suite's load (the
session's own record says only `abort`). Mitigation: a report is taken exactly only in a stream of one a
frame since the eye was found (`pointer.Source._adopt`); `tests/test_pointer.py`'s
`test_a_flick_reported_the_frame_after_a_still_pointers_report_is_still_a_saccade`. When a test flakes only
under load, read what the system saw on the failing frame before deciding the test is what is wrong.

**P31 — The last message of a lossy stream, thrown away at the close.** Telemetry is lossy by
design (S9a §9): `ZmqLink.publish` never blocks, and a frame lost costs nothing because the next
boundary's supersedes it. The last frame a session publishes has no next: it is the one that says
how the session ended. `wlx run` closes its link right after it, and the PUB socket was closed with
`linger=0`, which discards whatever libzmq's I/O thread has not yet written to the connection
("Pending messages shall be discarded immediately", zmq_setsockopt(3), `ZMQ_LINGER`, read
2026-11-20). On a loaded runner, where that thread had not run in time, the console was left
holding a frame of a session still running, for one that had ended on its out-of-cage limit or a
scheduled stop: main's nightly CI failed so on four nights (2026-11-17 to 2026-11-20, run
`44731148524` the last), in `wlx serve`'s end-to-end tests of the limit and of a clock-time stop,
each saying "wlx run had ended, exit code 0" with `stop_kind` `None` on the console. Reproduced in
six two-CPU Linux containers on one loaded development host: 7 of 960 runs of those tests (the
limit 4 of 240, a fluid-total stop 2, a clock-time stop 1, a trial-count stop none), and none of
1,920 with the fix below. **The pattern named the cause before any probe did**: a session stopped by a command just before its close never
lost the frame, because XC-429's reply grace (`REPLY_GRACE_S`) held every socket open, the PUB too,
for 100 ms after the last reply; only the endings no command precedes lost it. So the grace had
been masking this in every operator-stop test, and the tests that could see it were the ones that
flaked. Mitigation: `close` closes the PUB with a linger bounded by `PUBLISH_LINGER_S` (the
finalizer keeps `linger=0`, since it may run in the cyclic collector), and
`test_the_frames_published_just_before_close_reach_the_console` publishes a burst and closes at
once, twenty rounds over: with the linger undone it failed in all 30 of its runs in those
containers, by its 17th round at the latest, and with it passed 300 of 300. **What the
linger does not do**, read in libzmq 4.3.5's `src/session_base.cpp`: it holds the connection until
the socket's queue has been taken by the connection's engine, not until the engine has written it,
so a console so far behind that the connection's buffers are full still loses the tail (an unrecorded probe, not in `tools/`,
with the console's socket made to hold one message lost the last of 160 frames of 64 KB with a 10 s
linger). A console that reads keeps up; the record, not the console, is the session's truth.

**P32 — A GPU idle most of each frame is clocked down by its driver, so a short run passes by luck.** Build E's
headless rehearsals of the desktop proof on wh-dws0 (RTX 4080 SUPER, driver 615.71.09; Task 10, 2026-11-24) led
to an investigation (off-screen, the clocks unlocked, read-only `nvidia-smi` samples beside each run; committed in
`docs/measurements/wh-dws0/2026-11-24-gpu-clocks/`, whose README quotes each finding below from its file). In it,
three 1200-refresh runs at 120 Hz, nothing changed between them, had 97.776%, 91.501% and 87.609% of frames' work
inside 4.17 ms (r1, r2a, r2b), against the proof's 99.9%. At 120 Hz our drawer leaves the GPU idle most of each
frame: in r1 the NVIDIA driver stepped it from P0 down through P3 to P5 within 9 s, and a 60 s run (r4) drew most
of its refreshes in P8; the draw lengthened as the clock fell (r1: its time against 1/clock, Pearson r 0.931); and
r2b, started straight after r2a, read P8 before its start, so a warm GPU did not carry over to the next run. A run
that short ends partway down the slope, and how much of it falls after the descent decides its result. At 500 Hz
the GPU held P0 for the whole 25 s run (r3). No run measured was as long as a session, which lasts hours.
Mitigation (the PI, 2026-11-24, in the UI): **"Lock the clocks"** -- the graphics clock is locked with
`nvidia-smi -lgc` for the proof and for sessions (root; it lasts until a reboot or `-rgc`; on wh-dws0 typed at the
sitting, `display/RUN-ME.txt`; on the rig a boot setting, XC-583), and **"At least 60 seconds"** -- the proof runs
at least 60 s (7200 refreshes at 120 Hz), its pass mark unchanged; the proof samples the P-state and the clocks
beside the run (`tools/display_proof.py`'s `clocks.csv`) and a run whose graphics clock left the lock in any sample
is "not a valid proof, whatever its numbers". At the PI's sitting of 2026-11-24 the proof on `direct` passed with
the lock held in every sample, while the P-state and the memory clock still moved (its `clocks.csv`, in
`docs/measurements/wh-dws0/2026-11-24-display-proof/`): the lock holds the graphics clock only. Nothing tells a session the lock is
off yet (XC-584). A timing run on a
GPU is as long as the thing it stands for, or it samples the driver's mood, not the program.

**P33 — `tracemalloc` on Python 3.14 reads an int freelist as an allocation.** Build E's display client is held
allocation-free per frame by `tracemalloc` peaks (`tests/test_display_client.py`'s `_peaks`). The test passed on the
Mac's 3.13 and failed on wh-dws0's 3.14.8 (Fedora 44's), one 32-byte block kept, though
nothing was allocated per frame. Since 3.14 small ints come from a freelist (CPython v3.14.0's
`Objects/longobject.c`, `_Py_FREELIST_POP`, read 2026-11-22), and `tracemalloc` retraces a reused block only if it
already traced it (`Python/tracemalloc.c`): a counter made before tracing started is handed on untraced and reads as
new at the second snapshot, and a freed int waiting in the freelist is counted where it was last used (Task 7c).
Mitigation: the measurement, not the code, was fixed -- tracing starts before anything measured is built, 600
traced warm-up frames, `gc.collect()` before each snapshot; sabotages that keep one int a frame still fail on both
3.13 and 3.14. **What the measure holds is nothing kept and a bounded peak**, not "no allocation": an allocation
made and freed inside one frame, in C, is seen neither by the peaks nor by `built_on` (the peak over 2000 frames is
the peak over 200 either way); the hot-path rule's "no allocation" is held as far as that. The same run found a second difference, in the kernel, not Python: on wh-dws0 a killed process with
many threads (numpy's) released its `flock` only after it was reaped (by how long, not measured), so a test that
attached the moment `wait()` returned was refused; the test now retries for up to 2 s, only on that refusal. CI runs 3.13 alone (2026-12-20; it ran 3.11 to 3.13 before), so only `tools/display_remote.sh` on wh-dws0 catches a regression of either until CI has a 3.14 leg
(XC-581). Test on every interpreter and kernel the rig may run, not only the one on the desk; which Python the rig
runs is chosen at its bring-up (the task PC is to run Ubuntu 24.04, architecture.md's Platform, with the lab's code on Python 3.13 in its own environment beside the system 3.12; nidaqmx's support for 3.13 is UNVERIFIED and is checked at that install).
A third, in the measure's own surroundings: under the mutation gate's map (a coverage run,
`core = ctrace`) the display test kept `count=153 (+2)` in `display.py` on two of the 36 map runs of build E's sweep
(2026-11-29). Coverage's C tracer files each line it first sees in a test's context in its own data, and `tracemalloc`
charges that to the Python frame executing, the traced line's file, so no filter by file sets it apart: a line a
frame first reaches inside the measured windows reads as kept (on the display, where the paced peer's timing decides
when a late refresh first comes; at will on the no-op display, with `NoOp.late_at` inside the window: `(+2)`). Mitigation: `_peaks` sets the tracer aside
(`sys.settrace(None)`) for the measured windows and puts it back after, the warm-up still traced for the map, and
`test_a_late_refresh_first_met_inside_the_measure_keeps_nothing` makes the case every map run.

**P34 — A virtual machine on a loaded Mac is no timing machine.** Build E's Linux tests ran first on an OrbStack
machine on the Mac (amd64 under Rosetta, lavapipe's software Vulkan), standing in for wh-dws0 while the PI's desktop
was off limits. Its correctness results held up (every GPU match later passed on NVIDIA too), but its strict 240 Hz
pacing tests failed whenever other programs loaded the Mac (Tasks 5 to 7b: one late frame of hundreds, a missed
tick), passed on a rerun at a lower load with the tests unchanged, and a session's chain was rerun up to six times
waiting for a quiet machine. Mitigation: the build's ruling of 2026-11-21 -- the Linux step runs on wh-dws0
(`WLX_DISPLAY_HOST=wh-dws0 tools/display_remote.sh`, the PI's leave of that day for off-screen tests over SSH), and
Orb is used for correctness only; no timing result from it is stated anywhere, and a strict rate test that fails
under load is never loosened to pass: the 500 Hz stretch alone is reported, not failed, by the design's own rule.
When a timing test fails only under load, move it to a machine that is not shared before deciding the test or the
code is what is wrong.

**P35 — An SSH login has no seat's device access.** `wlx-display direct` takes an output through
`VK_KHR_display`, which opens the cards' device nodes (`/dev/dri/card*`). On Fedora, logind gives those to the
login that holds the seat, by an ACL on each node (the uaccess tag), not to an SSH login. At the PI's remote sitting
on wh-dws0 (2026-11-24, the build's ledger) the first `direct` run, the login screen already stopped, was refused with
the same sentence as a held output ("cannot take the display: vkCreateSwapchainKHR: ERROR_INITIALIZATION_FAILED;
another program ... probably holds it"), so it read as the wrong cause (XC-575). He gave the SSH user an ACL on the
cards (`setfacl`), and after one run taking the output had reset one card's ACL, so the next run was refused again;
he added the user to the `video` group for the sitting instead. The mechanism by which the ACL was reset is
UNVERIFIED (logind's, presumably, as the seat changed hands). Mitigation: a remote sitting gives the user lasting
access (the `video` group) before it starts, and the rig's boot unit runs `wlx-display` as a user that has it
(XC-585). A refusal that names one cause where two give the same error sends the reader to the wrong one.

**P36 — `pkill -f` over SSH kills its own shell.** At the same sitting a cleanup of the
proof's leftover processes ran as `ssh wh-dws0 'pkill -f PATTERN'`: `-f` matches the whole command line, and the remote shell running that
command line holds the pattern, so it killed its own shell and the cleanup had to be redone (the build's ledger).
It is the same trap as waiting with `until ! pgrep -f X`, which never ends because the waiter matches itself.
Mitigation: kill the PID a tool recorded when it started a process, or write the pattern so that it cannot match
itself (`pkill -f '[w]lx-display'`), and check with `ps` afterwards.

**P38 — An append after a torn line joins the next row to it.** A process killed while writing a JSONL row
leaves its last line without a newline, and the next process's plain `open(..., "a")` write then lands on that
same line: its first row is lost inside the torn one, and a reader that skips the line skips both (the lab-time
build's Task 4, found while writing `test_a_torn_line_never_refuses_a_resume`). Mitigation: every append to
`words.jsonl` and `clock.jsonl` goes through `codelog.append_lines`, which writes a newline first when the file's
last byte is not one, so the torn line stays one line and the rows after it are whole; so, since the kiosk plan's
Task 14, does a kiosk's `session.jsonl` (`kiosk.SessionLog.row`), and so do `record.py`'s `trials.jsonl` and
`trial_starts.jsonl` (`record._appending`), a lane's resume passing a torn line over with a warning
(`resume.lane_rows`, the one reader of a lane's trial files for its resume, the next session's carry and the kiosk's counts), the resume ending the torn line on disk at once, since a lane that runs no further trial would otherwise leave it the last line, for every reader to see as the line a resume already passed over (the kiosk plan's Task 14 re-review, R1; the next session's carry reads past a torn last line too, with a warning naming it), where a rig's still fails closed. `record.py`'s other appenders do not:
`welfare_notes.jsonl` is read by `stranded.find`, which fails closed on a torn line by design, so a person
repairs that file before its session is resumed.

**P40 — A message that is not a command, queued with the commands.** The setting drawings' `Judge` (a page's
unsent draft, checked by the rig and writing nothing) travels on the rig's command socket, and the plan's
brief had `wlx serve` deliver it on the command thread, "like any command". That thread owns one ZeroMQ REQ
socket, which holds each request until the rig acknowledges it, and the rig acknowledges only when it drains,
at its next trial boundary; its drain reads what is waiting and stops (`link.ZmqLink.drain`). A draft asked
during a trial therefore held every command queued behind it until that boundary, and the command sent the
moment the draft was acknowledged arrived after the drain had ended: an Apply all pressed while the page's ask
was out went a trial late, which the design's §5.5 forbids ("never delays a command"). Every link was tested
alone and passed. Found by asking what the socket does with two requests, not by a failing test. Mitigation:
drafts go on a draft thread with a REQ socket of its own to the same endpoint (`serve.Server._drafts`), so a
draft and a command waiting at once are read by the same drain;
`tests/test_serve.py::test_a_draft_waiting_for_the_rig_never_holds_a_command` fails on the shared thread
(`assert ['Judge'] == ['Judge', 'Pause']`). Before putting a new message on an existing channel, ask what it
waits for there, and what waits behind it.

**P41 — Text flush with a drawing's side, read as cut.** The setting drawings' first check of the timeline passed:
every label's box lay inside the drawing's. At 1024 px the PI-facing screenshot still showed "Hold on the odd disc"
and "flat" touching the right edge, which reads as cut text whether or not a pixel is lost. Containment is the wrong
test: a box inside by 0 to 1 px is contained and looks clipped. Mitigation: the drawings keep 6 px inside their
sides and the browser harness fails any text within 1.5 px of a drawing's side (Task 8's fix, `3a23f668`), for
every kind. A test of how text sits in a frame asks for a margin, and is found by looking at the picture, since
the containment check was green.

**P42 — A timing of repeats that measures a cache.** The setting drawings' fix wave made the rig's judge of a draft
fast by keeping what the layout checks had asked (`check._CHECKED`, `check._SHOWN`). Timed as before, fifty repeats
of each draft, its median looked well inside the budget: every repeat after the first read the keep. A person's next
keystroke is a new draft that pins every structure anew, so the honest figure is a draft never asked before, about
0.044 s (`docs/measurements/dev-machine/2026-11-25-draft-check/`), its tail over the budget. Mitigation: `tools/measure_draft_check.py` forgets the kept checks before each
repeat and says so in its summary. Before trusting a repeat-timing of code that keeps results, ask which repeats a
real user's input would make cold.

**P47 — A relative path after `git -C`.** The paradigms build's commit chain ran both suites (about 35 minutes), then
`git -C $X commit -F $L/msg-xtasks-T11.txt` with `$L` relative to wl-xcon's worktree. `git -C` runs as if started in
`$X`, the wl-xtasks worktree, so git looked for the message there, found none, and the chain stopped: the wl-xtasks
files staged, nothing committed in either repository (Task 11, 2026-12-05). Committing outside the chain then broke the
rule that a commit stands behind its own suite. Mitigation: every path a chain hands git after `-C` is absolute
(`L=$PWD/.superpowers/...`, or the absolute path written out), the form every later task of that build used.

**P48 — A fixture given a name, copied by tests.** The paradigms build's Task 10 gave wl-xcon's five reference tasks
their declared names (`name="<stem>"`). Twenty tests in `test_service` and `test_taskd` failed at once: each wrote a
variant of `fixation_detection.py` beside a copy of it, so two files declared `fixation_detection`, and the rig
refused the duplicate, the design working as intended (2026-12-03). A declared name belongs to one file in a
library; a test that makes a second file from a fixture must decide what that file is called. Mitigation: the
variants are written undeclared, as they were before, through one helper (`_sessions.fixture_text(stem)`, the
fixture's text with its `name` taken out, and `_sessions.undeclaring` for any keyword), and a test that needs a
second declared task gives it its own name. Before giving fixtures an identity, grep the tests that copy them.

**P49 — A parser's read believed without the load.** The paradigms build judged duplicate names and
codes by the parser's read of each file (`library.declared`), never running it, which is what keeps the
rig's offer cheap. The whole-build review (2026-12-05) found two files the parser reads wrong: a task built
in a helper (`TASK = build("one", 100)`), which makes no `Task(...)` call the parser sees, and
`dataclasses.replace(Task(name="two"), name="one")`, which the parser reads as `two`. Both load as `one`,
so CI passed a library holding two tasks named `one` and the rig started either. Mitigation, in CI only:
`describe` loads every `tasks/*.py` and puts one that loads as a task without a literal call in `leftOut`;
check 2 holds the parser's name, code, home and also-in (and a title it reads) to the load. The rig still
reads its neighbors with the parser and never runs them (§5.2, §5.7): a fix wave that made it load them put
every neighbor's code, unbounded, on the thread a manual reward and a Stop wait on, and was reverted
(the re-review, 2026-12-05). A guarantee that rests on reading code without running it states what it
assumes of the code, and a check that may run the code (CI) holds the code to it.

**P50 — A record keyed by a file and by a name.** A start row written before the paradigms build names its
task by the path it was given, a later one by the declared name (§5.9). A resumed session counts an old
row as the name its file declares now, read with the parser and never run (`resume._counted_as`:
`stranded.find` reads the record at every `wlx taskd` start), so one task declaring a name other than its
stem stays one task across the upgrade. What is left: an old row whose file has since been renamed, or
whose task is named other than by its literal (which CI refuses), is counted by its old stem, and the previous-session lookup (`resume._of`) finds an old row by its file name
and a new one by its declared name, never by the other (Review Focus 3), so a task that gained a name
other than its stem, or a renamed file under such a name, reads as two. No task does either today: each
declares its stem. Give a task its stem as its name (XC-711).

**P53 — A time typed from a frozen wall, judged by the host's clock.** `tests/_sessions.py` types the times a person
would type (`typed`, a departure a minute ago) from `WALL`, the host clock when the module loaded at a worker's
start. The pop-out's page-start test sent one to a `Service` reading the host's own clock. Locally it passed; in CI's
37-minute suite the test ran more than 30 minutes after its worker loaded the module, so the departure lay beyond
`welfare.CONFIRM_MARK_WITHIN` (1800 s), and the open was owed a confirmation and refused, correctly (run
47098768724, 2026-12-03; fixed on the drawings branch, `6de45232`, merged into paradigms). Nothing in the product was
wrong: the test compared two clocks that part further the longer the suite runs, so it failed only late in a long
run, and passed whenever it was run to look at it. Mitigation: a service a typed time is sent to reads the same wall
(`wall_clock=lambda: _sessions.WALL`, as `_sessions`' own builders do), and
`tests/test_popout_search.py::test_the_page_starts_the_popout_however_long_ago_its_typed_times_were_anchored` runs the
path with the module as if loaded 31 minutes earlier. A test that fails only late in a full suite: ask which of its
times were taken when, and on which clock.

**P54 — A state asked after a message left, and answered before it was taken.** A release sends "free" to the eye tracker
from one thread while the session's own thread asks for its `state`. An answer from before the release was dropped by
comparing the last message *sent* at its asking; but a `state` asked between the sending and the taking passed that check
and still said "fixed", so the session was closed there as one that held another head than was said, once in ten runs of
`test_released_in_a_run_goes_dark_and_no_eyes_trial_starts_after` under load (2026-12-25; the lamp was dark each time).
The test was right and its flake was the finding. Mitigation: a message that is over counts as one more change
(`xgaze.Tracker.darken` marks `last_sent` again with its answer), so whatever was asked while it was out is asked again;
`tests/test_xgaze.py::test_a_state_asked_just_before_the_release_was_taken_closes_no_session`. With two threads asking one
device, "asked after it was sent" is not "asked after it was done".
