# One kiosk session, several animals (design, 2026-12-06)

- **Status:** approved by the PI, 2026-12-06 ("Approve, write the plan", in the UI). Welfare review (§5.9, plan Task 6) answered by the PI in the UI, 2026-12-06: items 1-5, 7, 8 and 10 approved as written; 6 changed; 9 and 11 join the welfare list; 12 is a dose count.
- **Extends:** S13 (`2026-08-31-S13-kiosk-design.md`). S13 §2-§4 stand: no out-of-cage clock (`CAGE_SIDE`), one welfare module, wl.works polls and alerts. This design answers S13 §5 (recording) for a group cage.
- **Hardware:** `wl-touchtrain` owns it (camera, touch panel, reduced sync module, `wl-juicer` dose and witness lines). Until it exists, everything here runs on simulated inputs.

## 1. Why

The PI, 2026-12-06:
- one prototype kiosk on a standard quad cage housing a social group of rhesus;
- staff start the session;
- **one cage session in which several animals work**, chosen over one session per animal after hearing its cost;
- camera face ID, with no trial until one animal is confirmed;
- the animals on fluid control, with fluid credited per animal.

wl-xcon leads the redesign, because today a session is one animal from open to close. Its welfare account, its record and its task state all assume that.

## 2. What the PI decided (2026-12-06, asked in the UI)

**Animals and their tasks**
- **Who may work:** by default, any face the model recognizes. A setup can restrict the session to named animals. He suggested wl.works for that setup.
- **Each animal's own task:** "when animal a is detected, the kiosk does task x, when animal b is detected, the kiosk does task y". Each animal keeps its own task, stage, staircase level and settings. One animal's progress never moves another's.
- **A standing assignment per animal:**
  - Each animal has a saved kiosk assignment (task, stage, settings). A person approves it once, and only a person changes it.
  - Its lane starts from that assignment and carries on where its last kiosk session ended within it.
  - An animal with no assignment gets no trials.
- **Where the assignment lives:** "build in console with intention to migrate to wl.works".
- **Per animal, mid-session:** staff can change one animal's assignment, from its next trial. They can also pause or stop one animal while the others carry on.

**Who is at the kiosk**
- **No trial until exactly one animal is confirmed.**
- **An unknown or undecided face:** no trial starts. The event is logged with a camera frame for staff.
- **A different animal takes over mid-trial:** the trial is aborted as "animal changed", with no reward. It counts for neither animal.
- **Unsure mid-trial** (two faces, an unknown face, or low confidence, with no other animal confirmed): ignored. The trial carries on for the animal it is bound to, unless a different animal is confirmed.
- **The animal walks away mid-trial:** a short grace, then the trial ends as "left", with no reward. It counts for that animal as left, not as an error.

**Water**
- **Track only:** the system records and shows each animal's water. Supplements and limits stay with staff and the existing fluid-control procedure.
- **Each dose is held to the confirmed animal's own per-dose ceiling.**
- **Received:**
  - A dose counts as received by the animal the camera sees drink it.
  - If no confirmed animal is seen drinking it, it is credited to the animal that earned it. It reaches wl.works as received, marked "credited to earner". wl.works is told of this decision and shows the mark.
- **A dose drunk by an animal other than the one that earned it:** both records hold it. The earner's shows it earned and drunk by the other animal; the drinker's shows it received. Totals never count it twice.

**The session**
- **Length:** staff start it and staff end it. There is no time limit.
- **Unattended for stretches:** problems must reach staff who are away from the console.
- **Past the lab day:** a session may run across days. Each animal's water and trial totals reset at the lab day's boundary and are filed per day.
- **On a fault** (camera down, pump fault, reservoir empty):
  - new trials pause;
  - staff are warned with the reason;
  - the session carries on once the fault is fixed.
- **After a crash or restart:** the same session resumes, with the same number and each animal where it was. Staff get a warning and an alert that it restarted.

**The data**
- **Split per animal:** "split record per animal, but ensure there is information on what was done between trials". If A does some trials, then B does 5, then A comes back, A's record must show that the trials across that time were not continuous.
- **Numbering:** one kiosk session number from the sync box. Each animal's record is filed under its ID inside it. wl.works files one ELN session per animal, linked to the kiosk session. The sync box still holds one open session.

**What staff see**
- each animal's water so far;
- who is at the kiosk now, with the camera image and the face-ID confidence;
- each animal's performance, task and stage;
- unknown faces and swaps.

**How to build it:** lanes per animal (§4, approach A).

**Relayed by `wl-touchtrain`, PI decisions of 2026-12-06** (its D17-D20; confirmed by the PI in the UI, "Yes, all four"):
- **D17 staff-asserted identity:** during face-ID enrollment, a staff member asserts the animal's identity from the tablet console. That assertion gates trials and credits doses, and is recorded as "staff-asserted", not "camera".
- **D18 no animals before this is built:** no cage sessions with animals until this redesign is built; bench work proceeds meanwhile.
- **D19 the kiosk moves between cages,** with enrollment per group.
- **D20:** the ECD approval covers this use.

## 3. Goals, non-goals, anti-goals

**Goals**
- One session in which any number of identified animals each run their own task, under their own welfare account, into their own record.
- Every decision of §2 enforced in code, and tested on simulated faces, touches and animals before any hardware exists.

**Non-goals**
- **Face recognition itself:** the model, its training and enrollment belong to `wl-touchtrain`. wl-xcon consumes an identity stream.
- **A daily water minimum or maximum enforced per animal:** the PI chose track only.
- **Neural recording or eye tracking at the kiosk.**

**Anti-goals.** Each of these would make the design a failure even if it ran:
- a trial, and so a reward, started without exactly one confirmed animal to bind it to;
- one animal's progress, staircase or settings changed by another animal's trials;
- a crash that leaves any animal without a correct record up to the crash;
- a kiosk welfare path weaker than the rig's, or a second copy of it (S13 §4);
- a water figure reaching wl.works without saying how it was attributed;
- a dose counted twice.

## 4. Approaches

- **A. One kiosk session with a lane per animal (chosen by the PI).**
  - **How it works:**
    - The session holds a lane for each animal: its bounds, its `Welfare` (`CAGE_SIDE`), its task, scheduler, levels and values, and its record writer.
    - Face ID picks the lane before each trial.
    - Each lane's record is written live. A lane that resumes after a break writes a gap row first.
  - **Cost:** the session core stops assuming one subject, and most of that code is welfare-listed.
- **B. A supervisor resuming an ordinary one-animal session per animal.** Rejected.
  - Every switch would go through crash-recovery resume, which warns on each resume and talks to the sync box.
  - A busy kiosk switches hundreds of times a day.
- **C. One labeled stream, split per animal at close.** Rejected.
  - A crash or a failed split leaves no per-animal record.
  - Lanes and per-animal welfare are needed during the session anyway.

## 5. The design

### 5.1 Standing assignments

**What an assignment is.** An animal's assignment holds its task, stage and settings, and the start checks a person accepted for it. It is kept with the animal's files on the kiosk host (`subjects/<animal>/kiosk.json`, beside `bounds.py`), in a shape chosen to move to wl.works later.

**Changing it.**
- It is created and changed only on the kiosk's console page.
- Each change is a row in the animal's assignment history, recording who made it, when, and what changed.
- **The pre-flight moves to the assignment.**
  - The checks `preflight.gate` asks a person to acknowledge today are acknowledged when the assignment is approved, by name, as they are at a rig's start today.
  - A lane starts from an approved assignment with no person present.
  - This replaces, for the kiosk only, the rig rule "the trainer picks each day" (2026-11-07) with "the trainer approves a standing assignment".

**Carrying over.** A lane starts where the animal's last kiosk session ended within the same assignment: same stage, staircase level and pool position, recovered from that animal's last kiosk record the way `_WentOn` recovers a resumed run. If the assignment changed since then, the lane starts from the assignment as it now stands.

### 5.2 The kiosk session and its lanes

**Service**
- `Service` gains a kiosk session alongside its one-animal session. It takes one number from the sync box at open and releases it at close, as `_open` and `_end` do today.
- The rules "one open session" and "none while one is stranded" apply to the kiosk session as a whole.

**Opening a lane.** A lane opens the first time an animal is confirmed in the session. It loads:
- `subjects/<animal>/bounds.py`, with the same `bounds.subject == animal` check that `_build` makes;
- a `Welfare` with `Deployment.CAGE_SIDE`. Its existing refusal of an `out_of_cage` ceiling stands;
- the animal's approved assignment.

A recognized animal with no bounds file or no approved assignment gets no lane and no trials, and staff are warned by name. Its confirmations are still logged.

**What is shared and what each lane owns**
- **Shared:** the card and `codelog.Timed`, the display, the pump, the camera, the touch panel, the host clock and `clock.jsonl`.
- **Each lane owns** everything the trial loop holds per run today: `values`, the scheduler, `Levels`, the climb and the staged edits.

**Choosing whose trial runs.** At each trial boundary the loop asks identity (§5.3) who is confirmed, switches to that animal's lane, applies that lane's staged edits, and runs its next trial. Lanes that are not running keep their state in memory, untouched.

**Per-animal control.** Staff can, without touching the other lanes:
- edit one lane's assignment, which takes effect at its next trial;
- pause one lane: the animal is confirmed but gets no trials, and its arrivals are logged;
- stop one lane for the rest of the session.

Each lane keeps the scheduled stops `_ends` already offers (by clock, trial count or fluid), with no duration bound for `CAGE_SIDE` (S13 §4.0).

### 5.3 Identity: a new input

- **Shape:** an apparatus `Identity` (Protocol) beside the card, pump and sync box, with three forms:
  - `Hardware`: `wl-touchtrain`'s camera stream;
  - `Simulated`: scripted arrivals, departures, swaps, unsure spells and unknown faces;
  - `Absent`: refuses with a reason, never answers "nobody".
- **What it reports,** stamped on the host clock: at most one confirmed animal with its confidence, or nobody, or an unknown face, or several faces. Per dose, it also reports who it saw drink (§5.5).
- **Settings:** the confirmation threshold and the walk-away grace are console settings. Their defaults are engineering defaults until the camera is measured.
- **Two sources (D17):** a confirmation comes from the camera or from a staff member asserting it on the tablet console during enrollment.
  - Either one gates a trial and credits a dose.
  - Every trial and dose row records its `identity_source`: `camera` or `staff_asserted`, the latter with who asserted it.
  - While a staff assertion holds, the camera's answers are logged but do not override it. The assertion ends when the staff member ends it, or when the session's enrollment mode ends (my call).
- **The group (D19):** the kiosk moves between cages. A kiosk session names the cage and group it serves, the face model in use is that group's enrollment, and "any recognized face" means any face enrolled in that group.

**Starting a trial.** A trial starts only when exactly one animal is confirmed, with a lane that may run. If the session is restricted to named animals (§5.8), the animal must be one of them. Starting binds the trial to that lane, and a reward can only be charged to the bound lane's `Welfare`.

**During a trial**
- **A different animal is confirmed:** the trial aborts with outcome `animal_changed`. No reward, and it counts for neither animal.
- **Unsure** (several faces, an unknown face, confidence below the threshold): ignored. The trial runs on for the bound animal.
- **Nobody in view for longer than the grace:** the trial ends with outcome `left`. No reward; counted as left. A touch during the grace counts toward the trial (my call: the grace exists so that a brief loss of the face changes nothing).
- **An unknown face between trials:** no trial starts. A row goes in the session log with a camera frame. Frames are bounded in count and bytes per session.

### 5.4 Touch: a new input

- Touch becomes a `World`, like gaze, answering `task.Touched`. Today only the demo pointer answers it.
- `Hardware` reads the panel through evdev with its kernel timestamps, kept as the touch's own time.
- Each touch a guard decides on strobes `RESPONSE_TOUCH` to the reduced sync module, the only route touch has to the recording clock (S2 §5.1).
  - The code is in S2's vocabulary but not yet in `codes.py`.
  - It is a `TaskEvent` (S2 §5.1), whose numbering ADR-0007 gives to wl-xtasks; the ask goes there, and wl-xpreproc is told (corrected 2026-12-06 from "wl-xpreproc's codec", found while planning).
- `Simulated` and the demo pointer answer the same guard.
- **A touch trial starts with a held touch on a center dot** (the PI, 2026-12-07, asked in the UI while Task 13 was reviewed; built as Task 13b; `docs/references/decisions.md` TSK-84):
  1. "touch starts the trial. A cue appears at center of screen (like fixation dot), monkey must continue to touch the fixation dot until they make their response to the target."
  2. "Yes, dot dims = go (Recommended)."
  3. A finger already resting on the center when the dot appears: "1 [must lift and touch again], and just so its obvious, the size of the fixation dot should be larger than the finger, so the animal can see it disappear."
  - So `Touched` counts only a contact begun since its state began, an edge the touch world keeps, and a touch hold (`HoldTouch`, broken by `Untouched`: a lift or a slide off) is derived by the loop as a gaze hold is. A lift before the go is a fixation break, not scored.
  - A finger slid from the dot onto the target without a lift answers nothing: "No, must lift (Recommended)" (the PI, 2026-12-07, asked in the UI).
  - The finger's width is a kiosk setting, `finger_mm`, a labeled placeholder (15 mm) until the lab measures its animals; a dot not wider than it on the panel, at its own place, is a warning.

### 5.4a The kiosk's DIO: `wl-touchtrain`'s USB bridge

The kiosk host, which has no DIO card, reaches the recorder through a USB microcontroller on the reduced sync module's carrier (`wl-touchtrain`'s spec §6.4-6.5 and §14, approved by the PI on 2026-12-12). The bridge drives:
- the 16 code bits and the strobe;
- `rwd_cmd`;
- the dose line to `wl-juicer`;
- the status light.

**wl-xcon's side, accepted 2026-12-06 subject to the PI's approval of that spec:**
- **wl-xcon owns the USB port** as the first hardware form of `dio.Card`, built against `wl-touchtrain`'s published interface note. Nothing imports `wl-touchtrain`.
- **The note is versioned.** wl-xcon refuses a bridge whose protocol version it does not know.
- **Every word's send instant** is already logged by `codelog.Timed`, allocation-free. It must be stamped on the clock evdev reports touches in, or that clock's reading must be logged beside it, so the offline host-to-recorder fit can place touches. Agreed with `wl-touchtrain` 2026-12-06: both sides use `CLOCK_MONOTONIC`. wl-xcon sets the touch device's evdev clock with `EVIOCSCLOCKID(CLOCK_MONOTONIC)` and logs each word's monotonic send instant beside its anchored wall-clock stamp.
- **The dose command** goes through `Welfare.deliver` before the bridge sends `dose(k)`, as the pump does today. The bridge's dose path is the kiosk's `Pump` form and is welfare-listed (§5.9).
- **Volume per dose** (agreed with `wl-touchtrain` 2026-12-06, from its reading of wl-juicer's spec §2.2.1 and §9): a dose's volume is revolutions per dose (a wl-juicer DIP setting it announces on the witness line) × a gravimetric µL per revolution calibrated per fluid and tube batch, nominally 50 µL, drifting down with tube wear. Both come from the session snapshot's calibration record, never the bridge, which carries counts only. `wl-touchtrain` suggests a kiosk reward be set as a whole number of doses, its volume derived as k × the calibrated µL; **Ruled by the PI 2026-12-06 (§5.9 item 12):** a kiosk reward setting is a whole number of doses, with its volume in mL shown beside it from the calibration record.
- **Heartbeat and session state:** the service sends the heartbeat and session-open state that drive the cage's status light, from outside the trial loop. Proposed period 250 ms and timeout 1 s, to be confirmed in `wl-touchtrain`'s firmware plan. If heartbeats stop for the timeout, the MCU drops the dose enable and sends no dose until a fresh session-open; doses already queued in `wl-juicer` may complete and are witnessed.
- **A failed or unacknowledged write** is a fault (§5.6). The kiosk pauses; it never carries on silently.
- **The scale-sample stream** (the drip catch) is logged in the session log as evidence of water received at the cage, per lab day.
- **No latency is claimed** for the USB path until a `tools/` script measures it (XC-692).

**How it is built** (the plan's Task 21, 2026-12-12; `wl_xcon/bridge.py`). It speaks protocol version 1 from the interface note's revision 4 (sha256 `51b70a00…735f`), and its tests replay both of the note's vector files. The carrier board doesn't exist yet, so nothing has run on hardware. **The PI's welfare approval of the dose path's code is pending, and it is not to merge before it.**
- **The port has its own thread.** The thread reads the answers, sends the heartbeat and remakes the link. A trial runs whole inside one service step, so a heartbeat sent from the service's loop would stop for as long as a trial lasts. The heartbeat therefore shows that the process is alive, not that its trial loop is (XC-695).
- **Answers are matched by sequence number**, in whatever order they come. Each must come within a threshold, `--bridge-answer-timeout`, 0.1 s to start: an engineering default, unmeasured.
- **Nothing is sent twice.** A dose sent again could double a reward. A late answer is logged and changes nothing.
- **A dose's answer is read at its trial's end**, outside the frames. A dose refused or never answered is then treated as a pump that raised: charged, earned, marked `pump_raised`, and never received water, even where the water did run and only the answer was lost. A dose a stop of the process cut short (Ctrl-C) is taken if the bridge's answer says so, and is otherwise such a dose too.
- **Pacing.** `wl-juicer` queues 15 doses and drops the rest, and the bridge cannot see that queue. No trial starts while the queue has no room for everything that trial could pay: the dearest way through its task's states, with the rewards paid on entering a state and as the trial starts as well as those on a transition (`run.payments`, which reads them off the loop that pays them). They are taken at the values that trial will play with, so a reward staff changed since the last trial counts at its new value. The queue's room is counted by `wl-juicer`'s own design times, which nobody has measured. A trial that could pay more than 15 doses, or could pay again and again, starts only once the queue is empty, and staff are warned once. A dose past the queue's room is then refused and recorded as not received, never dropped without a word. A lane whose bounds allow more than 15 doses in one reward is refused as it opens.
- **A manual press is refused before anything is charged** while the bridge is at fault, or the queue has no room.
- **The pump calibration's pre-flight item passes on the session's calibration record**, and fails without one, for this pump as for any real one (S9a §10's rule, revisited for the first real driver; also awaiting the PI). **An odd record asks a person**: one dated after today, or more than 2 times off `wl-juicer`'s nominal 50 µL a turn of its pump, is an unknown. The turn is compared, not the dose, since a pump set to one to four turns a dose is an ordinary one. Each thing odd is an item of its own, named for it with the record's date and volume per turn, so a lane opens on it only where its assignment's approval names that: an approval given while the record was ordinary, or for another record or oddity, doesn't cover it, and the approval page asks. **An old record only warns**: past 30 days the item still passes and every lane opens, since a lane kept shut could cost an animal its water, and the page's Warnings tab says how old the record is, that a pump's tube gives less as it wears, and to measure the dose again and open the next kiosk session with the new record. The warning comes on the day the record passes 30 days, in an open session too, with no restart, and goes once a session runs on a newer record. A demo kiosk's record is a placeholder nobody measured, so it is never judged by its date. **A lane resumed after a restart is never shut by the date of the record its session was already running on**, which was judged as the kiosk opened: a date after today then warns that this computer's clock may be wrong, and the lane resumes. The 30 days and the factor of 2 are starting guesses, unmeasured (XC-697).
- **A bridge that doesn't take the session's opening or closing is said** on the console. A close not taken is a `fault` row too, one that pauses nothing: the dose line turns itself off 1 s after the last heartbeat it heard.
- **The flags**: `wlx taskd --kiosk --bridge PATH`. A port that is missing or silent, or a version wl-xcon doesn't know, is refused in one sentence before anything is loaded. `--kiosk` is then still refused for its camera (`identity.Hardware`). `--sync-box simulated` is refused beside a bridge.
- **The real pump waits for wl-touchtrain's protocol 2** (the PI, 2026-12-19: "Merge, real kiosk pump refuses"; XC-746). The pacing above counts wl-juicer's queue by its design times, a timer, which can overrun the queue's 15 doses; the PI held the merge for it on 2026-12-14. Protocol 2 paces each dose by the pump's witness line. Until it is built in, a kiosk session on the bridge is refused as it opens, in a sentence naming protocol 2 and XC-746, before its pump is built, the sync box is asked or anything is sent to the bridge. A kiosk found open as such a service starts restarts held, its dose line never armed (`service.REAL_PUMP_WAITS_FOR`). The simulated kiosk and the demo kiosk are not refused. Welfare-listed (§5.9, item 14; PI 2026-12-19).

### 5.4b The camera's picture logs

`wl-xarcade`'s `kiosk-camera` logs every picture it takes, one file a run (its `docs/picture-log-note.md`, format 1, read at `840d79f`). wl-xpreproc joins each picture to the edge its exposure made on the recorder. So each kiosk session's folder gets a copy of the logs of its own time (XC-933, agreed with both on 2026-12-23; `wl_xcon/picturelog.py`). The pictures stay out.

- **When:** after the `closed` row and before `kiosk/DONE` (`handoff.write_kiosk`). A close that a restart or `wlx hand-over` finishes does the same.
- **By a process of its own** (`handoff.Apart`), which the service starts with nothing open and never waits for. So a pictures disk that is slow, or never answers, holds up no End, open, trial or start of the service. It runs at the lowest priority for the processor (`nice` 19), and for the disk where Linux's `ionice` is there, and each 4 MB is on the disk before the next is read. **Not measured:** what it costs a session opened meanwhile, on Linux, on a kiosk's disks. That is to be measured on the rig before a kiosk with an animal uses this (XC-937). A disk scheduler that knows no priorities ignores the second.
- **One writer at a time.** Whoever writes to a closed kiosk session, the service, its process or `wlx hand-over`, holds a lock on its `kiosk/` folder (`handoff._alone`), which the system frees when that process ends, however it ends. Any other leaves the session alone and says so. A `DONE` that is there is never written again, but by a person's `--again`.
- **What the console says:** one line as the copying begins; one if anything went wrong; and one if it has not finished in 15 minutes (`APART_S`). It is then left to go on. **A disk that never answers withholds that session's `kiosk/DONE`**, accepted as it is: the process holds the session's lock, and a next start with `--kiosk-pictures` begins the same again. So that last line says what to do: restart the computer and, before `wlx taskd` is started again, run `wlx hand-over` without `--kiosk-pictures`, which hands the session over without the logs not yet copied. A start that finds an earlier one's copying still going says so in a note, and asks for nothing.
- **An animal whose record was behind, and which a later kiosk's lane mends while this process runs,** gets its `xcon/DONE` all the same: each kiosk End has the session looked at again once the process has ended.
- **After a stop in mid-copy,** half copies are removed, a run copied already is left, and one that was not, for room or any other reason, is tried again. That is only until `kiosk/DONE` is written, straight after the copying.
- **Where from:** `wlx taskd --kiosk --kiosk-pictures DIR`, the program's own `pictures.folder`. `wlx hand-over` takes the flag too.
- **Which:** each `<UTC day>/<run>.csv` whose run overlaps the session, within 60 s. A run with no stop line counts as going on, until the next run starts, since the program takes one run at a time: a run a power cut ended last week is not copied into every session after it. A run of the computer's present boot is placed by `CLOCK_MONOTONIC`, whatever date it is named under, so every log's first line is looked at; any other by UTC. One named under another date that cannot be opened is named in a row of the folder's, since nobody knows whether it was in the session. The camera ends a run that is 24 h old once nobody was seen for 60 s, and starts another: both are copied, as any two are. **Missed, with no row:** a run of an earlier boot under a wrong date, and any run where the computer's date was set right between the session and a hand-over by another start of the service (XC-936).
- **What:** `kiosk/pictures/<run>.csv`, the file up to its last whole line as it stood when its copy began.
- **The row:** `picture_log` in `session.jsonl`, one for each run, written after the `closed` row; where a run has two, from a close that was finished later, the last holds. It holds `file` (or null), `run`, `format`, `boot_id`, `start` and `stop` (each `mono_ns` and `utc_ns`, or null), `still_going` (the log has no stop line, and no more than that: `stop` is then null, with no guessed end; null itself where the log could not be opened), `rows`, `copied` (`mono_ns`, `utc_ns` and the `boot_id` that `mono_ns` belongs to, or null) and `problem` (or null). A folder that was not given or cannot be read is a row whose `run` is null; a later hand-over that finds this no longer so writes one whose `run` and `problem` are both null, which takes back those before it.
- **Nothing wrong with them holds back the `DONE`.** A log that cannot be read, is no plain file or meets a full disk gets its row and no copy, never half of one. One that grew shorter while it was copied is said not to be whole. The console says once that some are missing, but not where no folder was given.
- **The bound:** 300 s for a session's logs (`WORK_S`), at most 60 of them to search (`SEARCH_S`), chosen from their [measured size](../../measurements/dev-machine/2026-12-23-picture-log-size.md): about 5 GB for a camera left on for 30 days. A copy it cuts ends at a whole line, and its row says so. A copy that would leave less than 1 GiB free on the sessions' disk is not made, since the next session's doses need the room to be recorded. All are engineering defaults.
- **Not covered:** a run cut off before its first picture leaves no file, and nothing here names it (XC-934).

### 5.5 Reward and water

**Charging a dose.** A dose is charged to the bound lane's `Welfare` before the pump runs, as `Welfare.deliver` does today.

**The per-dose ceiling.** It is the animal's own `Ceiling.maximum`, held where it is held today: when a value is set (`Bounds.validate`/`set`, through `Session.set`, `link._setting` and `_apply_staged`), against that lane's bounds. A console edit to one animal's reward is checked against that animal's bounds only.

**Who drank it.** `Identity` reports, for each dose, the animal seen at the spout during and after it, or nobody.
- Whether that comes from the kiosk camera's view of the spout, a separate spout camera, or a lick sensor with face ID is `wl-touchtrain`'s to say. wl-xcon consumes one answer per dose.
- Each dose row records:
  - `earned_by`;
  - `received_by`;
  - `basis`: `seen_drinking`, or `credited_to_earner` when nobody was seen.

**Where the dose is recorded.**
- **It goes in both records when they differ.**
  - The earner's record holds the dose as earned and drunk by the other animal.
  - The drinker's record holds it as received.
- **A drinker with no lane** (no bounds file or no assignment) still gets its received rows, in its own folder under the session.
- **Counting.** Totals count received water from the received side only and earned water from the earned side only, so no dose is counted twice. A test holds this.

**Each animal's daily figures.** Each animal has:
- received while seen;
- received as credited to the earner;
- earned;
- its floor, as the target beside them.

All reset at the lab day's boundary (local lab time). No limit acts on them: the PI chose track only.

**A dose the pump raised on is not received water** (the PI, 2026-12-11, asked in the UI: "Don't count it"; decisions WEL-30). It stays charged, earned and in the day's commanded total, and is listed apart as `pump_raised` beside the animal that drank it, never in either received figure: in the ledger (`Ledger.pump_raised`, `DayFigures.pump_raised_ml`), on the console's row and in the listing alike. The PI's answer is the welfare approval of that change to `welfare.py`.

**What reaches wl.works.** Received water goes to wl.works as received, each entry carrying its `basis`. wl.works is told of the PI's decision on `credited_to_earner` when the listing is built (told 2026-12-11, the plan's Task 20). Since the plan's Task 19 it is the listing, `GET /sessions` (§5.8), which wl.works files from; it counts a dose only once its `charged` and its `attributed` rows are both on disk, so a received total never falls.

**The reservoir.** It is shared. Reconciliation (commanded, delivered, the reservoir's drop: XC-384, XC-389) runs for the session as a whole, per lab day. Per-animal figures come only from the attribution above.

**Earlier water that day.** The kiosk has no read of it (XC-438). Until it does, each animal's day counts as uncountable, as S13 §4 rules: `shortfall()` answers `None`.

### 5.5a A dose is on the disk before the pump is told

**The rule** (the PI, 2026-12-13, asked in the UI): a killed program or a power cut in the middle of a trial must not lose the record of water the animal may have drunk. Until then a trial's dose rows were written at its end, so a kill lost them.

**How it is counted is the PI's too** (2026-12-13, asked in the UI, once it was built: "Approve 1-5 (Recommended)"; WEL-31): 1) every kiosk dose written to its own record and synced before the pump is told (dosing.py); 2) an uncertain dose counts toward every limit, never as received; 3) a record that cannot be saved gives no dose, plus a wl.works alert after the merge; 4) an unreadable past-dose record restarts the kiosk held (no lane, no manual press, pump off) until End, a later readable restart resumes; 5) a dose the log names only in a damaged row counted by rule 2. On a disk full or failing he chose "Also alert wl.works": "no record, no water" stays, and a stopped kiosk alerts wl.works, built after the merge with the daily-minimum warning job (XC-744). `dosing.py` is welfare-listed whole (§5.9, item 13).

**The steps of one dose**, earned or pressed (`dosing.Recorded`, which stands in front of the kiosk's pump, whichever pump it is):
1. **Charged**, in the frame, in memory (`Welfare.deliver_doses`, `Ledger.give`), as before.
2. **Handed over**, in the same frame: the dose's number, earner, count, mL, instant, trial and any drinker a staff assertion names go into a slot made beforehand. A pump that can already say it is not ready refuses here, as before. The frame waits for nothing.
3. **Recorded**: a thread of its own writes the dose as one line of `kiosk/dose_intents.jsonl` and syncs the file.
4. **Sent** to the pump, once, only after the sync. If the write or the sync fails, nothing is sent: no water is given, staff are told the disk refused the dose, and the dose is treated as one the pump failed (charged, never received, the retry wait).
5. **Settled** at the trial's end, or before the press returns: the kiosk waits for step 4 and then for the pump's answer. A dose still not recorded after `dosing.RECORD_S` is withdrawn and can't be sent later.
6. **Filed**: its `charged` row, then its `attributed` row, in `session.jsonl`, as before. The session log is then synced by the same thread, outside every frame.

**What a restart does.** A dose in `dose_intents.jsonl` with no `charged` row of its own in `session.jsonl` that can be read is **uncertain**: one the log names nowhere, or only in a damaged `charged` row, or only in an `attributed` row (the write-first review, M1, 2026-12-13; the PI's rule 5, the same day). A dose is accounted for only by a `charged` row that reads. The restart writes its `charged` row with the saved instant, trial and earner, `pump_raised: true` and `uncertain: true`. So it counts against every limit and as earned, and never as received (the PI's rule 2). It is credited to the drinker a staff assertion had named, else to its earner with the basis `credited_to_earner`: named as the one who earned it, not as seen drinking. The camera is asked who drank only after a trial, so it can't have said so before a stop inside one. A press's `manual_reward` row is written again too.

| Killed, or power lost | Did the pump run? | What the restart finds |
|---|---|---|
| after the charge, before the line is whole | no | nothing, or a torn line, which is passed over: no dose |
| the line whole, before the sync | no | after a kill, the line: uncertain. After a power cut, the line or nothing |
| after the sync, before the send | no | the line: uncertain |
| after the send, before the pump's answer | perhaps | the line: uncertain |
| after the answer, before the `charged` row is whole | yes | the line: uncertain, since the answer was only in memory |
| after the `charged` row, before the `attributed` row | yes | both: one dose, with its outcome, credited as before |
| after both rows | yes | both: one dose, complete |
| while the disk refuses the `charged` row, kept for later | yes | the line: uncertain |
| during the restart, between any two of its writes | as above | the same dose again, once: whichever rows are missing |
| by a power cut that also loses the session log's last rows | as above | the line: uncertain, for each dose whose rows were lost |

**One dose, never two.** A dose is its number. The restart adds a `charged` row only for a number no readable `charged` row of the session log holds, and the dose counter starts above every number in either file. **A `dose_intents.jsonl` that cannot be read back holds the kiosk** (the write-first review, M2, 2026-12-13; the PI's rule 4, the same day, WEL-31): with one file unread, no number above the log's is known to be free, so the held kiosk gives no dose, earned or pressed, and staff are told its water may be too low. Its End closes it; a later restart that reads the file resumes it.

**Where the uncertain water is shown.** The console's row, beside received: `uncertain 0.09 mL`, kept apart from `pump raised`. The session log: each `charged` row, and the `restarted` row's `uncertain`, one entry a dose with its number, its earner and its mL. The listing: `uncertain` per animal and day, a part of `pump_raised`. `/health`'s water line.

**What else changed with it.**
- **A full or failing disk now means no water** (the PI's rule 3, 2026-12-13, and his "Also alert wl.works": XC-744). The dose's record can't be written, so the dose isn't given, the kiosk pauses as for a pump that failed, and its page says the disk refused the dose. It tries again after the pump's wait, at a cost of one charged dose per wait.
- **The answer to a dose comes later than the frame** for any pump, not only the bridge: a pump that raises ends the trial in a following frame, or is found at the trial's end.
- **No wait for the pump is started by a kill.** A dose a kill left uncertain doesn't say the pump failed, so the kiosk resumes as after any restart. Ctrl-C with a dose unanswered still begins with the pump's wait (WEL-28).
- **Each dose's row is written once by a process**, even when Ctrl-C falls between a row's write and the program's knowing of it: the file is asked whether it holds the row.
- What the step costs on one computer, which isn't a kiosk's, is in [`docs/measurements/dev-machine/2026-12-13-dose-record.md`](../../measurements/dev-machine/2026-12-13-dose-record.md). A kiosk's own computer has not been measured (XC-705).

**Not covered.** A disk that says it has synced and hasn't. On macOS, `fsync` doesn't reach past the drive's own cache; a kiosk's computer runs Linux.

### 5.6 Faults, restarts and alerts

**Faults.**
- **What pauses the kiosk:** the camera stopping, `Identity` going absent, a pump fault, the reservoir reading empty, the touch panel stopping, or the USB bridge at fault (`bridge.Port.fault`; the plan's Task 21): a frame it refused or didn't answer, a write its port didn't take, its port gone, or its heartbeats lost. The bridge's pause ends once its link is made again and every frame of that is answered.
- **While paused:** no new trial starts, and the screen shows its between-trials look. A running trial ends without reward and is recorded as `fault`.
- **Coming back:** the kiosk resumes by itself when the fault clears.
- Each pause and resume is a session-log row with its reason.

How it is built (the plan's Task 16, `kiosk._Faults`):
- **Where each fault is read.** Every source is read at every boundary, and in every frame of a trial by the trial's watch. The watch ends the trial on the first frame a fault shows, before the frame is drawn or a guard is judged, so the reward it would have earned is never asked.
- **What counts as a fault.**
  - Identity is faulted when its `alive()` or its reading raises (`identity.Absent`). The pause holds until a reading succeeds.
  - The camera and the touch panel are faulted when their `alive()` is false.
  - The pump is faulted when it raises giving a charged dose, when a charged dose's own record can't be put on the disk (§5.5a; the sentence then blames the disk, "A dose was not given", never the pump), or when a pump that has a `fault()` reading says so. The bridge's witness line is that reading.
  - **A pump that failed a dose is retried after a set wait** (the PI, 2026-12-10, asked in the UI: "Retry after a set time"; decisions WEL-28), **one that reads clear included** (the PI, 2026-12-12: "Always wait the set time"). A pause opened by a pump that raised holds for the console's wait, `pump_retry_s`: ten minutes to start, at least a minute, set at the kiosk's open (`link.KioskOpen.pump_retry_s`, which `Service._open` passes to the kiosk with the PI's approval, asked in the UI on 2026-12-10: "Approve"). Then trials resume and the next dose tests the pump. If it fails again, the kiosk pauses again and staff are warned again. A dose that fails while the wait runs, a manual press's, begins the wait again: a `fault` row of its own, with its own `retry_at`, and a warning. A dead pump so costs one charged, recorded and undelivered dose per wait. A pump faulted only by its `fault()` reading, with no dose failed, resumes when that reading says it is clear. The wait goes on across a restart, never longer than one wait from the restart, so a clock set back between the two processes cannot stretch it.
  - The reservoir is faulted when the service's reading of it says empty. No rig reads one yet (XC-389), so until one is given this fault is never read.
- **Rows.** Each pause is a `fault` row, and its end a `fault_cleared` row. Each is named by the source's own system actor (`System("camera")` and so on), and carries `source` and `pauses: true`. They never carry `animal` or `file`, which an animal's own record's fault rows carry. Each is also a console warning. The sentence starts with what stopped and why, and fits the console's limit whole.
- **A pump that raises giving a charged dose pauses the kiosk**, a trial's or a manual press's. It no longer stops that animal's lane, since the pump is every lane's. The dose stays charged (§5.5), its `charged` row marked `pump_raised: true` so a reconciliation can tell it from water given, and the trial keeps the outcome its reward was for. A dose the process was stopped in the middle of, with nothing saying the pump took it, is kept the same way: its `fault` row is written as the process stops, so the restart begins paused, its wait counted from the stop.
- **Staff can still act during a pause.** These are the builder's calls, not rulings.
  - A manual reward is still given. While identity is gone or the camera is stopped, it is capped as for nobody seen. While the reservoir reads empty, staff are warned the animal may have got less.
  - While identity is gone, who drank a dose is not asked until it answers again.
  - A lane a person paused stays paused after the kiosk resumes.
- **A restart keeps an open pause.** The pause stays open across the restart, and the first boundary clears it or keeps it, writing no second `fault` row. The restart's console warning says first what the kiosk is paused for.
- **An End during a pause** leaves its `fault` row with no `fault_cleared`: the `closed` row ends it.
- **Each lane's gap rows** list each pause with when it began (`at`) and, once it cleared, when it ended (`until`).

**Restarts.** A kiosk session open with no close row is found at restart. It resumes:
- with the same session number, through the existing resume path, which asks the sync box;
- with each lane rebuilt from its own record, the way `_WentOn` rebuilds a run;
- with a `restarted` row in the session log, and in every lane's record as a gap row.

**Alerts** (the plan's Task 19; its field draft, which wl.works accepted on 2026-12-11).
- `/health` answers `down`, first match wins: quiet past its stale wait, held after a restart, a pause open, a pause opened and cleared since the previous answer (for that one answer, so a camera that flaps faster than wl.works polls still alerts once), the session log unwritable, no pump calibration at the open kiosk (added 2026-12-12, wl.works to be told), a lane a fault stopped or, added the same day, one that ran before a restart and could not be rebuilt after it (shown as its animal next arrives, and by neither's acknowledgement cleared), or, wl-xcon's own row after those, its water unread because `wlx serve` was started without `--kiosk-root` or given a folder with no log of the open session (accepted by wl.works 2026-12-11; its `state` says which, and no `subjects` is sent: every animal working there would otherwise be filed as not watered while `/health` read `ok`). Before `/health` has answered for a session, a pause is new against the count in the first frame of it `wlx serve` received (0 for a session opened while it ran), and an answer's count is kept only once the answer is sent. It answers `degraded` for a refused frame, a restart no person has acknowledged that resumed (wl.works' answer 3: no alert), or an animal's own file behind; otherwise `ok`. A missing reconciliation figure is never any of them. wl.works polls and alerts the animals' people on `down` (XC-104).
- **A restart is published until a person acknowledges it** on the kiosk page: `restarted_at`, the latest `restarted` row's instant, featured while `degraded`, until a `restart_acknowledged` row (`link.AcknowledgeRestart`; `Kiosk.acknowledge_restart`) covers it. It is read from the log, so a process restarted again still holds it.
- The kiosk never calls out (S13 §4.1).
- S13's residual stands: an unreachable kiosk looks idle, since wl.works alerts only on an answer of `down`. A local indicator at the cage is `wl-touchtrain`'s to consider. A `wlx serve` restarted while `wlx taskd` sends nothing answers `down` when its `--kiosk-root` holds a kiosk session open on disk that no frame has named for the stale wait (the appendix's verdict row 0, accepted by wl.works, its stale wait added after and accepted by wl.works 2026-12-12; XC-679, closed 2026-12-11). The kiosk's appendix lists what it cannot report.

### 5.7 The record

**Folders.** One kiosk session folder, `<session_id>/`, holds:
- **`kiosk/`:** the shared files.
  - `words.jsonl` and `clock.jsonl`;
  - `session.jsonl`, the session log: identity changes, unknown faces with their frame files, swaps, faults and pauses, what each of the scale's files gained (`scale` rows), lanes opened, paused and stopped (a `lane_stopped` row a fault wrote carries `fault: true`), assignment edits, restarts and their acknowledgements (`restart_acknowledged`, naming who and the restart it covers; the plan's Task 19), lab-day boundaries, and each run's and block's number on the card and each end word's place (`numbered` and `ended` rows; below).
  - `pictures/`, the camera's logs of its pictures, copied in after the close, each with a `picture_log` row (§5.4b);
  - `dose_intents.jsonl`, each dose as it was about to be given, synced before the pump is told (§5.5a);
  - on a kiosk that runs on the USB bridge (the plan's Task 21), `bridge.jsonl`, its own log: what the board said of itself, each of its sessions' opens and closes with `mono`, its `CLOCK_MONOTONIC` send instant, beside its anchored `at`, each fault and recovery, and each word or answer that went missing; and `scale-YYYY-MM-DD.jsonl`, the scale's raw samples, one file per lab day, each line a stretch of one run with no index missing. A run is named by its `process` and its `run` together, since each process of `wlx taskd` numbers its runs from 1. Grams are not computed, since no scale calibration is in the snapshot (XC-693).
- **`<animal>/xcon/`:** one folder per animal that worked or drank, shaped like an ordinary one-animal record:
  - `config.json`, with that animal as `subject` and its assignment as it stood;
  - `trials.jsonl`;
  - `welfare_notes.jsonl`;
  - the animal's dose rows, `doses.jsonl`: a `charged` row in its earner's record, an `attributed` row in the earner's and in the drinker's (built in the plan's Task 15).
  - a lane's `trial_starts.jsonl` rows carry the trial's start instant and lab day (`at`, `at_local`, `lab_day`; the plan's Task 19), which the listing's first and last activity read; a rig's rows are unchanged.

**Trial numbers.** Trial numbers are unique across the whole kiosk session, from one counter. That keeps the event-code recording joinable to each animal's trials, since codes carry no subject. Each trial row also carries the animal's own count (`trial_in_animal`).

**Runs and blocks on the shared card** (XC-685; the kiosk wire answers, 2026-12-13, for wl-xpreproc's kiosk intake). Each lane's run stays open on the card across other animals' trials, and its blocks with it, so several lanes' runs and blocks are open at once.
- **Starts.** A run's and a block's numbers on the card come from one counter each for the whole kiosk; each lane's record keeps its own. A `numbered` row maps the two: `animal`, `level` (`run` or `block`), `own`, `wire`.
- **Ends.** `BLOCK_END` and `RUN_END` carry no number, and a lane's end can fall after any other animal's trial. So **each end word has an `ended` row**: `animal` (the lane), `level`, `own` and `wire` (the run or block it ends, as its `numbered` row maps it), `word` (3 or 4), and the word's place in `kiosk/words.jsonl`, `process` and `n`. Whatever ends it: a person's Stop, the run's own end at its animal's next turn, a plan's block advance, a person's next or back, training's shaping step, the kiosk's End, and Ctrl-C at `wlx taskd`. The row is kept and written at the next boundary, never between one run's end words. The allocation's own `RUN_END` (4136), where it has one, follows the marker at the next `n` and has no row.
- **The End and Ctrl-C close every lane still running on the card** (`Session.close_run` with `ends`; `Turn.END`), as a person's Stop closes one: `BLOCK_END` if a block is open, then `RUN_END`, each with its row, and the run's end row says `strobed`. A lane whose own trial Ctrl-C falls in ends as on a rig, with none: its run's last word is the trial's (XC-743).
- **A restart skips one number at each level** and records them on its `restarted` row (`skipped`, `{"run": n, "block": n}`). The next restart counts on from them as from `numbered` rows. A run's number is written before it goes out, so a skipped run number never reaches the card. A block's goes out with its first trial and its row only at that trial's end, so a kill between the two leaves a `BLOCK_START` on the card with no row. **The restart then names it**: where the last trial any lane started opened a block that no `numbered` row maps, it writes that block's `numbered` row with the skipped number, `by` the restart (`taskd`) and the `trial` it framed, before its `restarted` row. Every other skipped number is a hole. A process killed or cut off writes no end for its runs: each animal's next run starts with a new `RUN_START`.

**Gap rows.** When a lane runs a trial after any break, it first writes a `gap` row into that animal's `trials.jsonl`. The row records:
- when the break began and ended;
- other animals' trials in it, as counts by animal;
- idle time with nobody confirmed;
- faults and pauses;
- restarts;
- lab-day boundaries crossed.

The PI's case reads in A's record as a gap with "B: 5 trials".

**After a crash.** Every lane's files are complete to the last written row, because they are written live. A kiosk session writes no departure row, so `stranded.find` does not find it. The open-without-close rule (§5.6) is its signal.

**When an animal's `doses.jsonl` cannot be written** (the PI, 2026-12-09, asked in the UI: "Warn loudly, keep going (Recommended)"):
- Trials and water go on for every animal. The file is a copy of rows the session log holds, so stopping protects no record and would cut the animals' water.
- Staff get a console warning naming the animal and the file, and the session log a `fault` row; once a write succeeds again, a `fault_cleared` row.
- The rows are kept and written at the next boundary that can, in order; other animals' rows are written past them.
- A restart rebuilds the file from the session log, and never comes back held over it. An End is never refused over it; it says which animal's file it leaves behind.
- A failed write of `session.jsonl` itself still stops trials, as before: it is the record a restart rebuilds from.

**When a lane's own record cannot be written** (the PI, 2026-12-09, asked in the UI: "Keep going, rebuild later"; the plan's Task 15b). This covers every file of `<animal>/xcon/` but `doses.jsonl`: `trials.jsonl` with its gap rows, `trial_starts.jsonl`, `runs.jsonl`, `welfare_notes.jsonl`, `config.json`, `controls.jsonl`, `parameter_changes.jsonl`, `warnings.jsonl` and `refusals.jsonl` (`record.LANE_FILES`).
- The animal goes on working and drinking, and so do the others. The row the file refused, and every later row of that file, is carried on `session.jsonl` as a `lane_row` row (the animal, the file, the row as the file holds it), written at the boundary, never in a trial's frames. A trial's start row and its gap row are written to the log at once, before the trial's first strobe, since its number goes out with that strobe: a process killed in the trial must not let the restart give the number out again. If the log also refuses that write at the trial's start, a kill in the trial can still give the number out twice. Trials stop at that trial's end anyway, as they do whenever `session.jsonl` refuses a write.
- Staff are warned once, loudly, on the console: the animal and that it goes on first, then the file and what becomes of its rows, then the cause and the path, so a cut warning loses only the path. The session log gets a `fault` row naming the animal and the file.
- At the first boundary the file takes rows again, it is given every row it owes, in order, each once, a half-written row cut first; then a `fault_cleared` row. The log holds each `lane_row` row before the `fault_cleared` row that covers it.
- **The reader's rule** (`record.whole_lines`): a file's rows are the lines of the file that are rows, then the session log's `lane_row` rows for that animal and file after the last `fault_cleared` for it, less those the file already ends with (`record.unwritten`). This counts each row once whether or not the file was mended since, by its own session or by a later one, since a mend writes exactly those rows, in order, at the file's end. It is exact where a file's rows are distinct, as in `trials.jsonl`, `trial_starts.jsonl` and `runs.jsonl`, each of whose rows names a trial or an instant; in the others, two byte-identical rows in a row cannot be told from one row held twice.
- A restart writes each file back from the session log, in order, before the lane is rebuilt, so the trial counter, gap rows and stage carry come out as if no write had failed. A file that still refuses them keeps them owed: the lane is rebuilt from the file and the carried rows together, and the animal goes on.
- An End is never refused over it. It writes what it can, and gives one warning for each animal behind, the animal first: each file and the rows it lacks, then where the rows are, never cut at the console's limit. The `closed` row lists them (`behind`). **The closed session is made whole when that animal's next kiosk lane opens**: the stage carry (`assignment.carried`) first writes that record's files from that session's log, then reads them; a file that still refuses is read with the carried rows, and the session log keeps them all. The new session's log gets a `mended` row for it: the closed session, the animal, and the rows written to each file. The closed session's log is never written again.
- A rig is unchanged: its session has no keeper, so a refused write still ends its run.
- A failed write of `session.jsonl` itself still stops trials: it is what every lane's record is rebuilt from.

**A dose charged is a dose recorded** (the Task 15 review, I1): the ledger charges a dose before the pump runs, so a pump that raises leaves it charged, and its `charged` row is written all the same, at the trial's end or, for a manual press, at once or at the next boundary that can. So is a dose a stop of the process (Ctrl-C) fell in the middle of, wherever it fell after the charge, with a press's `manual_reward` row. A process killed outright, or given a second Ctrl-C while it is already stopping, writes none of these rows, and the restart writes them from the dose's own record, made before the pump was told (§5.5a; the PI, 2026-12-13).

**Who drank a dose is kept the same way** (the final review, I1, 2026-12-12). An `attributed` row the disk refuses is kept, in order, with the instant it was known, and written at the next boundary that can, at an End, or as the process stops; the page shows the dose meanwhile, and the warning for a dose nobody was seen to drink is given once, when it is known. An End tries what is owed first, and one the disk refuses names the doses not yet written. A dose whose own row in the session log is damaged is warned about at a restart by its line (M1). Where `dose_intents.jsonl` holds it, it is counted from there as uncertain (§5.5a; the write-first review, M1); where it does not, it is skipped and counted nowhere, and the kiosk resumes without it. A kiosk whose calibration record cannot be kept as it opens is not opened, its folder taken back and the box told (M2).

### 5.8 The console and wl.works

**The console page in kiosk mode**
- **At the kiosk now:** the confirmed animal, its confidence, and a low-rate camera image.
- **Animals:** one row per animal. Each row shows today's received water (seen, and credited to the earner), earned water, the floor, trials and percent correct, task and stage, its state (running, paused or stopped) and when it was last seen.
- **Unknown faces and swaps:** counts and a list, each with its frame.
- **Assignments:** each animal's standing assignment, its approval and pre-flight, and its history.

Mock-ups go to the PI before the build, per the polish rule.

**As built (the plan's Task 18, 2026-12-10; the look the PI approved that day).** `wlx serve` shows the kiosk's page at `/` while `wlx taskd` publishes a kiosk (`Idle.kiosk_frame`, wire schema 29), and its open form on a service with a camera and a panel and none open (`Idle.kiosk_host`); a page whose stream says the kind changed loads again (`web.page_kind`). The service builds the frame at housekeeping, outside every trial (`Kiosk.frame`): it is rebuilt when the session log is written, once a second otherwise; the camera image is taken from `Identity.frame()` every 2 s, at most 256 KiB, a PGM shown as a PNG; the animals' own files are read again every 5 s, offsets kept, so a day's trials and percent correct are counted from each lane's trial lines by `lab_day`. Beyond the four sections above it has:
- **Rows, one per animal**, its water the received figure against its floor (seen, and credited to the earner, in two fills), each row with *pause*, *resume* and *stop* for that animal's lane alone (`ToLane`), a stop confirmed first.
- **Today is the lab day, not the session** (the final review, I2, 2026-12-12): each animal's water and trials, the commanded water and the two dose lists count every kiosk session of the day on this host. The earlier ones are read from their logs once, as the kiosk opens or resumes (`kiosk._Earlier`), never in a trial's frames. One that cannot be read, or not in full, is said in a band and beside each animal's water ("an earlier session today could not be read"), never taken as 0. A lane's trial stop and water stop count its own session, as before, and so do the session's reconciliation and the listing.
- **A Warnings tab**: the kiosk's own warnings in force now, while there is one (its pump calibration record's age or date, §5.4a), each lane's accepted run warnings from its `warnings.jsonl`, named by animal, `dot-under-finger` among them, and the service's warnings and refusals.
- **The kiosk's own state**: devices, the pause's source, how long it has held and since when, and each animal file that is behind (`fault` rows naming an animal and a file, until its `fault_cleared`), as a band and on that animal's row.
- **Staff identity**: enrollment on and off, a staff assertion and its end. The service wraps any kiosk identity in `identity.Asserted` as it is built, so a real camera takes staff word as the simulator's does (D17); a demo's keys are not wrapped. Each kiosk's log holds only its own assertions: a kiosk starts reading the wrapper's changes where they stand at its open, and opens with enrollment off, logged as its own first `assertion` row where it was on.
- **Each task by its title and declared name** (2026-12-13, with the paradigms build), in each animal's row and in the assignment's task choice, as the rig's picker names it; an assignment holds the task's file name, as before, and names no config (XC-712).
- **Assignments**: a first assignment is created on the page, naming its task, and any field changed after -- task, plan, stage, a plain run's length, a setting's value -- each change a new version waiting for approval. An edit for an animal whose lane was stopped is proposed for its next session. An unapproved version shows its pre-flight as its lane's start would take it (`Kiosk._preview`, at housekeeping, on a session built and never opened, at the stage the animal's last kiosk record carries it to, read and never written): each item by name with its sentence, the run's warnings each by code, and a box for each unknown item; approving acknowledges what is ticked, by name, and approving with an unknown item unticked first warns, naming each, that its lane will be refused at its start. The preview is kept while its version, its bounds and task files, the library beside the task (2026-12-13: its neighbors, configs, paradigms and parts) and the calibration stand, and taken again when a command changes a file the page reads. A lane's open takes its own pre-flight again, and its gate refuses an unknown item not acknowledged; the page then shows that approved version's pre-flight again, marked *refused at its start*, with its approve button, so staff acknowledge the new item with no edit, and the re-approval is a history row of the same version.
- **Its sentences for staff are prose**: what stopped first, then when (a clock time), why, what the pause does and until when; durations with units ("7 min 08 s"); no exception's class name, no ASCII "--", a capital first (`kiosk._paused_sentence`, `kiosk._cause`, which the service's kiosk routes word their refusals with; and `web._prose` for sentences other parts write, which strips every exception class wl-xcon defines by name); a refused command is named in words ("refused · assignment edit").
- **Dark by default, with a switch** (`wlx.theme` in the browser), the lab's dark surfaces exactly; while paused the whole bar is solid #B3261E with "trials resume in 7 min 08 s" its largest text; while a fault pauses the kiosk or a restart holds it, a red border around the whole page.

**The open form.** Each `KioskOpen` setting is a box in the console's settings-box pattern (`kiosk.SETTING_FORMS`): threshold, grace, manual doses (whole, from 1, three to start), finger width (blank by default: its 15 mm start, `touch.FINGER_MM`, is a placeholder no one measured, and the box says so), the pump retry wait (warned above 15 minutes, never refused: the PI, 2026-12-10, WEL-29), and the unknown-face frames and their size. The roster is empty by default: any enrolled face may work. **The test monkey, `testmonk`, is neither filled in nor listed, and the page sends no open naming it** (2026-12-12): its folder sits among the animals' and its name is an animal ID, so a kiosk opened with it would report its water to wl.works as an animal's. The page alone holds this: a command from elsewhere is judged by `Service._open` as before.

**The data pipeline takes a kiosk session in an animal at a time** (2026-12-20, XC-678; wl-xpreproc's kiosk intake
design §5, items 1, 2 and 4): each animal that had a lane gets its own `session_manifest.yaml` in its folder, under
the kiosk's one number, its start the kiosk's open; each animal's `xcon/DONE`, a drinker's too, and one `kiosk/DONE`
follow the close, and an animal whose record is behind gets its `DONE` once a later lane mends it
([the design](2026-12-13-session-manifest-design.md)). The open form no longer says it cannot.

**Not on the page yet.** A lane's setting is changed only by an assignment edit, judged whole by the lane at its boundary (`Kiosk._edit`); there is no per-lane live setting box, so no lane-level *Judge* (XC-665). The signed-in page shows the kiosk but sends no command, and `wlx serve` refuses one sent from it (XC-666). The editor changes one setting per version, and settings too long to show whole are not edited on the page (XC-667). The bar has no *mark*, *Explanations* switch or *session* menu of the approved look (XC-669). The page's build at a boundary grows with the session (XC-668).

**What wl.works reads** (the plan's Task 19; its field draft, `.superpowers/sdd/2026-12-06-kiosk-several-animals/task-19-field-draft.md`, accepted by wl.works as a whole on 2026-12-11, with yes to its five questions).
- `/health` carries the kiosk as readings, `HealthResponse` taking no new field: `session`, `kind` (`kiosk`), `cage`, `group`, `subjects` (each animal-day not yet closed), `subject` (the animal at the kiosk), `state`, `paused_since`, `resumes_at` and `restarted_at` are read by key; each open animal-day's `water:<id>:<day>` and today's `unattributed` are for display only. A rig's `/health` is unchanged byte for byte.
- `GET /sessions?since=&limit=` (`wl_xcon/listing.py`, served by `wlx serve --kiosk-root`, behind `/health`'s token) lists each kiosk session in wl-xpreproc's `{"cursor", "sessions"}` paging, listed again whenever a figure in it changes: a `subjects` entry per (animal, lab day) with received water by mark (`seen_drinking`, `credited_to_earner`), each with its doses, its staff-asserted part and its as-of, who asserted (a member's display name never sent), `pump_raised`, `earned`, `day_closed` and `pending_rewards`; and a `days` entry per lab day with commanded water, the part the pump raised on, the unattributed count, and the delivered and reservoir figures `null` with `not_measured` naming them (XC-384, XC-389), never a fault. A day is closed once it has passed for the session and every dose charged on it has its `attributed` row. Demo sessions are never listed; a rig's console answers `404`.
- wl.works files one ELN session per (kiosk session, animal, lab day), from the listing alone.

**The roster.** A setup naming the allowed animals is a console setting at start, empty by default (any recognized face). It is meant to move to wl.works with the assignments.

**The protocol appendix.** The kiosk's appendix to the lab-host protocol is [`docs/ops/lab-host-protocol-kiosk.md`](../../ops/lab-host-protocol-kiosk.md) (the plan's Task 20, 2026-12-11), for wl.works to copy as its Appendix C at this branch's merge: the readings and their absence rules, the verdict table with wl-xcon's water-unread row (accepted by wl.works 2026-12-11), the listing's fields, how `unattributed` and `pump_raised_ml` overlap, and what the kiosk cannot report.

### 5.9 Welfare-listed changes

These are listed for the PI's review as numbered items when the plan exists. None is made without his named approval.
1. **`Service._open` and `_end`:** a kiosk session, one number.
2. **`Service._start` and `preflight.gate`:** the pre-flight acknowledged on a standing assignment, not at each start, for the kiosk only.
3. **`_unended`, `_close_stranded` and `stranded.py`:** the open-without-close signal for cage-side sessions, and resuming rather than closing.
4. **`link._setting` and `taskd.Session.set`:** edits addressed to a lane, checked against that lane's bounds.
5. **`taskd.Session._ends`:** per lane, with per-lane pause and stop.
6. **`taskd.Session._manual_reward`:** ~~a manual reward names its animal~~. **Changed by the PI 2026-12-06:** a manual reward is charged to whichever animal the camera sees at the spout, not to a named target. When the camera sees none, or cannot tell which, the dose is still given and is recorded unattributed (`received_by` empty, `basis` `unattributed`), and the staff view lists it so someone can assign it later.
7. **The wire's refusal of `cage_side`** (`link.py`), lifted for the kiosk only.
8. **`welfare.py`:** the `earned_by` / `received_by` / `basis` attribution, and daily figures that reset at the lab day.
9. **The bridge's dose path** (§5.4a): the kiosk's `Pump` form, sending `dose(k)` only after `Welfare.deliver`. **Joins the welfare list** (PI 2026-12-06). **Its code approved** (PI 2026-12-13, asked in the UI: "Approve", as eight plain points, at `7f320ae8`).
10. **Staff-asserted identity crediting doses** (§5.3, D17).
11. **`kiosk.bind` and `kiosk.Kiosk.charge`:** no reward without exactly one bound animal, and a dose charged only to the bound lane's `Welfare`. **Join the welfare list** (PI 2026-12-06).
12. **A kiosk reward is a whole number of doses** (§5.4a), its mL shown from the calibration record (PI 2026-12-06).
13. **`dosing.py`, the dose on the disk before the pump is told** (§5.5a). **Joins the welfare list, whole** (PI 2026-12-13, asked in the UI: "Yes, add dosing.py (Recommended)"), its rules approved the same day ("Approve 1-5 (Recommended)", §5.5a).
14. **`Service._route` and `Service._restart_kiosk`: the real pump waits for wl-touchtrain's protocol 2** (§5.4a; XC-746): a kiosk open on the USB bridge refused before anything reaches it, and one found open on it at a restart held, its dose line never switched on. **Approved, and both join the welfare list** (PI 2026-12-19, asked in the UI: "Approve"; and "Yes, list both"). It lifts with XC-746: the commit that builds protocol 2 in deletes the two checks.

Item 7's `link._command_from` stays off the list (PI 2026-12-06). Items 9 and 11 enter `tests/welfare_manifest.json` in the commits that create them, each naming this approval; item 13 entered it with item 9's approval of its code, 2026-12-13. Item 14's two functions entered it on the PI's approval of 2026-12-19.

## 6. Constraints

- **Welfare-listed code** changes only with the PI's named approval (§5.9).
- **No animals at the kiosk until this is built** (D18).
- **Sim first:** every piece ships with a simulated-cage test, with scripted animals arriving, leaving, swapping, unsure spells, unknown faces and shared drinking, before any hardware.
- **Hot path:** no allocation or I/O per frame. Lane switches happen only at trial boundaries.
- **No timing claim** for face ID, touch or the grace until a `tools/` measurement exists.
- **Cross-repo**, each asked when its piece is built:
  - **wl-xsync:** session routes unchanged; the reduced module serves the same routes.
  - **wl-xpreproc:** must accept a kiosk session folder with per-animal records and no acquisition systems (S13 §5, candidate 3).
  - **wl.works:** the `subjects` listing per lab day, `basis` on water, and later the assignments and the roster.
  - **wl-touchtrain:** the identity stream with per-dose drinking, the panel, the frame-time line, the dose and witness lines.

## 7. Build order

1. **Identity input** (Simulated, Absent; the Hardware interface only).
2. **Touch input** (Simulated and demo; evdev Hardware behind the interface).
3. **Standing assignments and lanes,** the welfare-reviewed core:
   - assignments with their history and pre-flight;
   - the kiosk session and per-lane bounds, `Welfare` and task state;
   - trial binding, swaps, walk-away, unsure and unknown faces;
   - per-lane pause and stop.
4. **The record and water:** per-animal folders, the session log, gap rows, dose attribution in both records, lab-day totals, and restart and resume.
5. **The console kiosk page, `/health` and the listing,** with the PI shown the look first.
6. **The cross-repo asks and the protocol appendix,** as each piece needs them.

A demo-mode kiosk, with the mouse as touch and keys choosing the confirmed animal, comes with build 3, so the PI can try it before any hardware.

## 8. Left to the builder

- Lane storage and switching mechanics.
- Exact row schemas: the gap row, the session log, the dose attribution, the assignment and its history.
- Frame storage bounds.
- Telemetry's shape for lanes.
- How `Simulated` identity scripts a cage.
- Test fixtures for many animals.
- Whether trial numbers restart at a lab-day boundary (they must stay unique within the session).
